# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import json
from pathlib import Path
import subprocess
import sys
import unittest

from glt.replay import replay


FIXTURES = Path(__file__).parent / "fixtures"
MIDNIGHT = FIXTURES / "midnight-gate.json"
LAP = FIXTURES / "closed-lap.json"


class ReplayCommandTests(unittest.TestCase):
    def replay(self, path, *args):
        proc = subprocess.run(
            [sys.executable, "-m", "glt.replay", path, *args],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_midnight_is_one_start_not_a_finish(self):
        # D=2024-12-31. -250 to +750 mm: 1/4 of 40 ms = 10 ms, not 1/4 of 10 ms RX.
        report = self.replay(MIDNIGHT)
        self.assertEqual(report["crossing_count"], 1)
        crossing, = report["crossings"]
        self.assertEqual(crossing["frames"], ["A", "B"])
        self.assertEqual(crossing["xy_mm"], [0, 0])
        self.assertEqual(crossing["u"], 0.25)
        self.assertEqual(crossing["utc_ns"], 1735689600000000000)
        self.assertEqual(crossing["utc"], "2025-01-01T00:00:00.000Z")
        self.assertEqual(report["lap_state"], "RUNNING")
        self.assertEqual(report["completed_laps"], 0)
        self.assertEqual(report["exclusions"], [])

    def test_closed_lap_has_two_sectors_and_a_shared_finish_start(self):
        # A-B at .50s; C-D at 2.25s; E-F at 4.50s. Hand-timed 1.75 + 2.25 = 4s.
        report = self.replay(LAP)
        self.assertEqual([c["gate"] for c in report["crossings"]], ["start", "split", "start"])
        self.assertEqual(report["completed_laps"], 1)
        first, second = report["laps"]
        self.assertEqual(first["elapsed_ns"], 4000000000)
        self.assertEqual([s["elapsed_ns"] for s in first["sectors"]], [1750000000, 2250000000])
        self.assertEqual(first["end_crossing"], second["start_crossing"])
        self.assertEqual(second["status"], "RUNNING")
        self.assertFalse(report["pb_eligible"])

    def test_fast_forward_then_rewind_rebuilds_a_prefix(self):
        before = self.replay(MIDNIGHT, "--mode", "DEMO", "--speed", "4", "--advance-ms", "9")
        self.assertEqual((before["lap_state"], before["crossing_count"]), ("OUT", 0))
        replay = self.replay(MIDNIGHT, "--seek-ms", "40", "--seek-ms", "0", "--advance-ms", "40")
        demo = self.replay(MIDNIGHT, "--mode", "DEMO", "--speed", "4", "--advance-ms", "10")
        self.assertEqual((demo["mode"], replay["mode"]), ("DEMO", "REPLAY"))
        for key in ("crossings", "laps", "exclusions", "lap_state"):
            self.assertEqual(demo[key], replay[key])
        self.assertEqual(replay["crossing_count"], 1)

    def test_modes_open_no_network_devices_or_writable_files(self):
        # Run the audit hook only inside a child so it cannot affect other tests.
        script = """
import os, sys
from glt.replay import main

def guard(event, args):
    if event == 'open':
        path, _, flags = args
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC) or str(path).startswith('/dev/'):
            raise AssertionError('unexpected write or device')
    if event.startswith(('socket.', 'sqlite3.', 'subprocess.')):
        raise AssertionError(event)

sys.addaudithook(guard)
main()
"""
        for mode in ("DEMO", "REPLAY"):
            proc = subprocess.run([sys.executable, "-B", "-c", script, MIDNIGHT, "--mode", mode],
                                  text=True, capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["crossing_count"], 1)

    def test_summary_preview_only_exposes_aggregate_counts(self):
        self.assertEqual(self.replay(LAP, "--share-summary"),
                         {"schema": "glt.synthetic-summary/1", "completed_laps": 1, "invalid_laps": 0})


def fixture(path=MIDNIGHT):
    return json.loads(path.read_text(encoding="utf-8"))


class TimingTests(unittest.TestCase):
    def test_gate_is_finite_and_directional(self):
        for a, b, reason in (
            ([250, 0], [-750, 0], "reverse"),
            ([-250, 1001], [750, 1001], "outside_gate"),
            ([-250, -1001], [750, -1001], "outside_gate"),
        ):
            with self.subTest(a=a):
                data = fixture()
                data["frames"][0]["xy_mm"], data["frames"][1]["xy_mm"] = a, b
                report = replay(data)
                self.assertEqual(report["crossings"], [])
                self.assertEqual(report["exclusions"][0]["reason"], reason)

    def test_gate_checks_the_intersection_not_the_sample_positions(self):
        data = fixture()
        data["frames"][0]["xy_mm"] = [-250, 1250]
        data["frames"][1]["xy_mm"] = [750, 250]
        self.assertEqual(replay(data)["crossings"][0]["xy_mm"], [0, 1000])

    def test_one_nanosecond_survives_a_large_epoch(self):
        data = fixture()
        for frame in data["frames"]:
            frame["gps_utc_ns"] += 1
            frame["rx_ns"] = 11100000000  # batched receipt
        self.assertEqual(replay(data)["crossings"][0]["utc_ns"], 1735689600000000001)

    def test_touch_then_jitter_does_not_count_twice(self):
        data = fixture()
        a, b = data["frames"]
        b["xy_mm"] = [0, 0]
        for i, x in enumerate((-1, 1), 3):
            data["frames"].append(dict(b, id=str(i), seq=i, xy_mm=[x, 0],
                                       t_ns=(i - 1) * 40000000, rx_ns=b["rx_ns"] + i * 40000000,
                                       gps_utc_ns=a["gps_utc_ns"] + (i - 1) * 40000000))
        report = replay(data)
        self.assertEqual(report["crossing_count"], 1)
        self.assertEqual(report["completed_laps"], 0)

    def test_only_explicit_matching_closed_use_allows_timing(self):
        for change in ({"confirmed_stopped": "true"}, {"position_matched": False},
                       {"revision": 2}, {"direction": "CW"}, {"layout_id": "other"}):
            with self.subTest(change=change):
                data = fixture()
                data["session"]["closed_use"].update(change)
                self.assertEqual(replay(data)["lap_state"], "WITHHELD")
        for key, value in (("mode", "TOUGE"), ("closed_use", None)):
            data = fixture()
            data["session"][key] = value
            self.assertEqual(replay(data)["laps"], [])
        data = fixture()
        data["layout"]["approved_closed"] = False
        self.assertEqual(replay(data)["crossings"], [])

    def test_course_confirmation_cannot_be_reused_for_a_different_course(self):
        for path in (MIDNIGHT, LAP):
            data = fixture(path)
            confirmation = data["session"]["closed_use"]
            confirmation.pop("course_id")
            self.assertEqual(replay(data)["lap_state"], "WITHHELD")
            confirmation["course_id"] = "other"
            report = replay(data)
            self.assertEqual(report["crossings"], [])
            self.assertEqual(report["laps"], [])
            self.assertEqual(report["exclusions"][0]["reason"], "unverified_closed_use")
            confirmation["course_id"] = "virtual"
            self.assertEqual(replay(data)["course_id"], "virtual")
        data = fixture()
        data["session"]["closed_use"]["course_id"] = data["layout"]["course_id"] = ""
        with self.assertRaises(ValueError):
            replay(data)

    def test_must_observe_second_sample_before_reporting_a_crossing(self):
        for target in (10, 39):
            report = replay(fixture(), seek_ms=(40, target))
            self.assertEqual((report["crossings"], report["laps"]), ([], []))

    def test_decreasing_virtual_time_is_rejected_even_past_seek_target_or_new_epoch(self):
        data = fixture(LAP)
        data["frames"][-1].update(t_ns=2000000000, epoch=2)
        with self.assertRaisesRegex(ValueError, "timeline"):
            replay(data, seek_ms=(1000,))

    def test_receipt_regression_cannot_seed_next_crossing(self):
        data = fixture(LAP)
        data["frames"][4]["rx_ns"] = 13000000000  # D was received at 13.5s.
        report = replay(data)
        self.assertEqual(report["crossing_count"], 2)
        self.assertEqual(report["laps"][0]["reason"], "receipt_regression")
        self.assertEqual(report["lap_state"], "OUT")
        data["frames"][4]["epoch"] = data["frames"][5]["epoch"] = 2
        report = replay(data)
        self.assertEqual(report["laps"][0]["reason"], "epoch_change")
        self.assertEqual(report["crossing_count"], 3)

    def test_coordinates_must_be_bounded_integers_for_both_points_and_gates(self):
        for bad in (2**63, -(2**63) - 1, 10**400, True, 1.5):
            with self.subTest(value=bad):
                data = fixture()
                data["frames"][0]["xy_mm"][1] = bad
                result = replay(data)
                self.assertEqual(result["crossings"], [])
                self.assertEqual(result["exclusions"][0]["reason"], "missing_position")
                data = fixture()
                data["layout"]["gates"][0]["from"][1] = bad
                with self.assertRaisesRegex(ValueError, "gate endpoints"):
                    replay(data)

    def test_bad_pairs_are_not_crossings(self):
        for change, reason in (
            ({"epoch": 2}, "epoch_change"),
            ({"rx_ns": 10099999999}, "receipt_regression"),
            ({"device_id": "another"}, "source_change"),
            ({"seq": 3}, "sequence_gap"),
            ({"gps_utc_ns": 1735689599990000000}, "invalid_interval"),
            ({"gps_utc_ns": 1735689599989999999}, "invalid_interval"),
            ({"gps_utc_ns": 1735689600070000001}, "gap"),
            ({"utc_source": "host"}, "no_gps_time"),
            ({"quality": "no_fix"}, "bad_quality"),
            ({"xy_mm": None}, "missing_position"),
            ({"xy_mm": [None, 0]}, "missing_position"),
            ({"xy_mm": [2200, 0]}, "speed"),
        ):
            with self.subTest(change=change):
                data = fixture()
                data["frames"][1].update(change)
                report = replay(data)
                self.assertEqual(report["crossings"], [])
                self.assertEqual(report["exclusions"][0]["reason"], reason)

    def test_policy_is_per_record_not_a_universal_speed_or_gap_limit(self):
        data = fixture()
        data["frames"][1]["xy_mm"] = [1750, 0]  # 50 m/s
        self.assertEqual(replay(data)["crossing_count"], 1)
        data["run"]["devices"]["virtual-gps"]["max_gap_ns"] = 39000000
        self.assertEqual(replay(data)["crossing_count"], 0)

    def test_unusable_middle_sample_does_not_bridge_neighboring_points(self):
        data = fixture()
        a, b = data["frames"]
        b["seq"] = 3
        data["frames"].insert(1, dict(a, id="bad", seq=2, t_ns=20000000,
                                      gps_utc_ns=1735689600010000000, xy_mm=None))
        self.assertEqual(replay(data)["crossings"], [])

    def test_broken_lap_is_excluded_and_timing_restarts_at_next_start(self):
        for change, reason in (
            ({"device_id": "another"}, "source_change"),
            ({"epoch": 2}, "epoch_change"),
            ({"quality": "lost"}, "bad_quality"),
            ({"gps_utc_ns": None}, "no_gps_time"),
            ({"gps_utc_ns": 1735689601000000000}, "invalid_interval"),
            ({"xy_mm": None}, "missing_position"),
        ):
            with self.subTest(change=change):
                data = fixture(LAP)
                data["frames"][2].update(change)
                report = replay(data)
                invalid, recovered = report["laps"]
                self.assertEqual((invalid["status"], invalid["reason"]), ("INVALID", reason))
                self.assertIsNone(invalid["elapsed_ns"])
                self.assertEqual(recovered["status"], "RUNNING")
                self.assertEqual(report["completed_laps"], 0)

    def test_first_recovered_pair_may_rearm_and_start_a_new_lap(self):
        data = fixture(LAP)
        data["frames"][3]["quality"] = "lost"
        report = replay(data)
        self.assertEqual(report["lap_state"], "RUNNING")
        self.assertEqual(report["crossings"][-1]["frames"], ["E", "F"])
        self.assertEqual(report["completed_laps"], 0)

    def test_unusable_clock_source_fields_cannot_form_a_pair(self):
        for field, value in (("epoch", -1), ("seq", -1), ("rx_ns", -1),
                             ("gps_utc_ns", 2**64), ("device_id", ["virtual-gps"])):
            with self.subTest(field=field):
                data = fixture()
                for i, frame in enumerate(data["frames"]):
                    if field == "gps_utc_ns":
                        frame[field] += value
                    else:
                        frame[field] = value + i if field == "seq" else value
                report = replay(data)
                self.assertEqual(report["crossing_count"], 0)
                self.assertNotEqual(report["exclusions"], [])

    def test_skipped_sector_and_shortcut_cannot_finish(self):
        data = fixture(LAP)
        data["frames"][2]["xy_mm"][1] = 5000
        data["frames"][3]["xy_mm"][1] = 5000
        self.assertEqual(replay(data)["laps"][0]["reason"], "gate_order")
        data = fixture(LAP)
        data["run"]["min_lap_ns"] = 4000000001
        self.assertEqual(replay(data)["laps"][0]["reason"], "short_lap")

    def test_rewind_removes_future_sectors_and_invalidations(self):
        data = fixture(LAP)
        data["frames"][4]["quality"] = "lost"
        report = replay(data, seek_ms=(5000, 2000))
        self.assertEqual(report["exclusions"], [])
        self.assertEqual(report["laps"][0]["sectors"], [])
        self.assertEqual(report["lap_state"], "RUNNING")

    def test_no_mutation_or_saved_permission_and_no_implicit_live_input(self):
        data = fixture()
        data["session"]["saved_permissions"] = {"share": ["driver_id", "frames"]}
        original = json.dumps(data)
        self.assertEqual(replay(data, share_summary=True),
                         {"schema": "glt.synthetic-summary/1", "completed_laps": 0, "invalid_laps": 0})
        self.assertEqual(json.dumps(data), original)
        data["session"]["origin"] = "live"
        with self.assertRaises(ValueError):
            replay(data)

    def test_refuse_unknown_meanings_and_invalid_controls(self):
        for key, changed in (("schema", "other"), ("layout", {"positive_side": "left"}),
                             ("run", {"algorithm": "unknown"})):
            data = fixture()
            if key == "schema":
                data[key] = changed
            else:
                data[key].update(changed)
            with self.assertRaises(ValueError):
                replay(data)
        for args in ({"speed": 0}, {"mode": "LIVE"}, {"seek_ms": (-1,)}, {"advance_ms": -1}):
            with self.assertRaises(ValueError):
                replay(fixture(), **args)
