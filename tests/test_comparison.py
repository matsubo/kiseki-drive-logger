# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from dataclasses import replace
import json
import subprocess
import sys
import unittest

from glt.analysis import Lap, Sample, Series
from glt.comparison import LapRecord, begin


NS = 1_000_000_000


def record(no, split=20, total=60, *, start=0, session="track", day="A", status="COMPLETE"):
    # One 100 m sector and one 200 m sector, not two equal fractions of a lap.
    envelope = {
        "schema": "glt.synthetic/1",
        "session": {
            "id": session, "revision": 1, "origin": "synthetic", "driver_id": "driver",
            "vehicle_id": "car", "mode": "CIRCUIT",
            "closed_use": {"confirmed_stopped": True, "position_matched": True, "course_id": "course",
                           "layout_id": "short", "revision": 1, "direction": "CW"},
        },
        "layout": {
            "course_id": "course", "id": "short", "direction": "CW", "revision": 1,
            "timing_revision": 2, "centerline_revision": 4, "approved_closed": True,
            "sector_ends_m": [100, 300],
        },
        "run": {"id": "timing-v1", "algorithm": "directed-gates/1"},
    }
    progress = Series((Sample(0, 0), Sample(split * NS, 100), Sample(total * NS, 300)), 100 * NS)
    lap = Lap(no, total * NS, {"distance_m": progress}, synthetic=True)
    return LapRecord(lap, envelope, start * NS, day, status)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.current = record(4, 19, 61, start=1000, status="RUNNING")
        self.session = record(1, 20, 60, start=500)
        self.previous = record(3, 24, 62, start=800)
        self.today = record(1, 22, 59, start=250, session="earlier")
        self.historical = record(1, 21, 57, day="B", session="old")
        self.history = [self.today, self.session, self.historical, self.previous]

    def test_default_bests_and_independent_predictive_example(self):
        plan = begin(self.current, self.history)
        self.assertEqual(plan.bests.session.source, self.session.ref)
        self.assertEqual(plan.bests.day.source, self.today.ref)
        self.assertEqual(plan.bests.historical.source, self.historical.ref)
        result = plan.at(self.current, 100)
        self.assertEqual((result.current_ns, result.reference_ns), (19 * NS, 20 * NS))
        self.assertEqual((result.delta_ns, result.predicted_ns), (-NS, 59 * NS))
        self.assertEqual(plan.at(self.current, 300).predicted_ns, 61 * NS)

    def test_other_modes_and_revision_specific_past_lap(self):
        for mode, choice in (("historical", self.historical), ("previous", self.previous),
                             ("selected", self.today)):
            with self.subTest(mode=mode):
                selected = choice.ref if mode == "selected" else None
                plan = begin(self.current, self.history, baseline=mode, selected=selected)
                self.assertEqual(plan.total_ns, choice.lap.duration_ns)
                self.assertTrue(all(s.source == choice.ref for s in plan.sectors))
        stale = replace(self.today.ref, run_id="recomputed")
        self.assertIsNone(begin(self.current, self.history, baseline="selected", selected=stale).total_ns)

    def test_theoretical_uses_each_winning_sector_and_its_own_clock(self):
        plan = begin(self.current, self.history, baseline="theoretical")
        # 20s from this session + 36s from the historical lap.
        self.assertEqual([(s.source, s.elapsed_ns) for s in plan.sectors],
                         [(self.session.ref, 20 * NS), (self.historical.ref, 36 * NS)])
        self.assertEqual(plan.total_ns, 56 * NS)
        self.assertEqual(plan.at(self.current, 100).reference_ns, 20 * NS)
        mid = plan.at(self.current, 200)
        self.assertEqual((mid.current_ns, mid.reference_ns), (40 * NS, 38 * NS))
        self.assertEqual((mid.delta_ns, mid.predicted_ns), (2 * NS, 58 * NS))

    def test_missing_or_invalid_previous_never_uses_an_older_lap(self):
        for status in ("IN", "PIT", "OUT", "INVALID", "OPEN", "RUNNING"):
            with self.subTest(status=status):
                bad = replace(self.previous, status=status)
                plan = begin(self.current, [self.session, bad], baseline="previous")
                self.assertIsNone(plan.at(self.current, 100))
                self.assertIsNone(begin(self.current, [bad]).bests.historical)
        self.assertIsNone(begin(self.current, [self.session], baseline="previous").total_ns)

    def test_current_identity_and_both_closed_use_checks_are_required(self):
        for target in ("current", "history"):
            for group, change in (("session", {"driver_id": "unknown"}), ("session", {"vehicle_id": ""}),
                                  ("session", {"origin": "ghost"}), ("session", {"mode": "TOUGE"}),
                                  ("session", {"closed_use": None}), ("layout", {"approved_closed": False}),
                                  ("closed_use", {"confirmed_stopped": False}),
                                  ("closed_use", {"position_matched": False}),
                                  ("closed_use", {"course_id": "elsewhere"})):
                with self.subTest(target=target, change=change):
                    current, past = record(2, start=100), record(1)
                    data = (current if target == "current" else past).envelope
                    (data["session"]["closed_use"] if group == "closed_use" else data[group]).update(change)
                    self.assertIsNone(begin(current, [past]).bests.historical)
        live = replace(self.session, lap=replace(self.session.lap, synthetic=False))
        self.assertIsNone(begin(self.current, [live]).total_ns)
        self.assertIsNone(begin(replace(self.current, status="PIT"), [self.session]).total_ns)

    def test_matching_names_or_course_are_not_enough(self):
        for key, value in (("driver_id", "another"), ("vehicle_id", "another"), ("course_id", "other"),
                           ("id", "long"), ("direction", "CCW"), ("revision", 3), ("timing_revision", 5),
                           ("centerline_revision", 5), ("sector_ends_m", [90, 300])):
            with self.subTest(key=key):
                past = record(1)
                session = past.envelope["session"]
                if key in ("vehicle_id", "driver_id"):
                    session[key] = value
                else:
                    past.envelope["layout"][key] = value
                    if key in ("course_id", "id", "direction", "revision"):
                        session["closed_use"]["layout_id" if key == "id" else key] = value
                self.assertIsNone(begin(self.current, [past]).bests.historical)

    def test_start_freezes_history_and_curve_excluding_future_or_unfinished_results(self):
        future = record(5, 10, 48, start=1100)
        not_finished = record(2, 12, 50, start=990)
        history = [future, not_finished, self.session, replace(self.current, status="COMPLETE")]
        plan = begin(self.current, history)
        history.append(record(2, 11, 49, start=700))
        self.session.lap.channels.clear()
        self.assertEqual(plan.total_ns, 60 * NS)
        self.assertEqual(plan.at(self.current, 100).delta_ns, -NS)
        self.assertIsNone(plan.at(replace(self.current, status="INVALID"), 100))
        self.assertIsNone(plan.at(future, 100))

    def test_live_prefix_never_uses_an_unobserved_finish_and_next_start_reselects(self):
        start = replace(self.current, lap=Lap(4, 1, {}, synthetic=True))
        plan = begin(start, self.history)
        self.assertIsNone(plan.at(start, 100))
        prefix = Lap(4, 19 * NS, {"distance_m": Series([Sample(0, 0), Sample(19 * NS, 100)], 20 * NS)},
                     synthetic=True)
        running = replace(start, lap=prefix)
        self.assertEqual(plan.at(running, 100).predicted_ns, 59 * NS)
        self.assertIsNone(plan.at(running, 101))
        finish = record(4, 19, 58, start=1000)
        self.assertEqual(plan.at(finish, 300).delta_ns, -2 * NS)
        next_lap = record(5, start=1058, status="RUNNING")
        refreshed = begin(next_lap, [*self.history, finish])
        self.assertEqual(refreshed.bests.session.source, finish.ref)
        self.assertEqual(plan.bests.session.source, self.session.ref)

    def test_never_interpolate_extrapolate_or_substitute_across_a_missing_span(self):
        for where in ("reference", "current"):
            current, past = record(2, start=100), record(1)
            target = past if where == "reference" else current
            target.lap.channels["distance_m"] = Series(
                (Sample(0, 0), Sample(20 * NS, 100), Sample(25 * NS, None),
                 Sample(50 * NS, 250), Sample(60 * NS, 300)), 60 * NS)
            plan = begin(current, [past])
            self.assertIsNone(plan.at(current, 125))
            self.assertIsNotNone(plan.at(current, 275))
            self.assertIsNone(plan.at(current, -1))
            self.assertIsNone(plan.at(current, 301))


class ComparisonCommandTests(unittest.TestCase):
    def command(self, *args, expected=0):
        result = subprocess.run([sys.executable, "-m", "glt.comparison", "--demo", *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected == 0:
            return json.loads(result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_demo_uses_same_projected_point_as_the_analysis_report(self):
        result = self.command("--distance-m", "900")
        self.assertEqual(result["baseline"], "session")
        self.assertEqual(result["origin"], "synthetic")
        self.assertEqual(result["current_s"], 37.676209944)
        self.assertEqual(result["reference_s"], 36.665330083)
        self.assertEqual(result["delta_s"], 1.010879861)
        self.assertEqual(result["predicted_s"], 71.425879861)
        self.assertFalse(result["pb_eligible"])

    def test_manual_choice_is_explicit_and_day_is_only_a_record(self):
        self.command("--baseline", "day", expected=2)
        self.command("--baseline", "selected", expected=2)
        self.command("--distance-m", "nan", expected=2)
        result = self.command("--baseline", "selected", "--lap", "3", "--distance-m", "1800")
        self.assertEqual(result["predicted_s"], 72.84)
        self.assertEqual(result["bests"]["day"]["lap"], 3)
        self.assertIsNone(self.command("--baseline", "selected", "--lap", "4")["delta_s"])
        self.assertIsNone(self.command("--distance-m", "1801")["predicted_s"])
