# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from dataclasses import replace
import json
from itertools import pairwise
from math import hypot
import unittest

from glt.advice import findings
from glt.analysis import Sample, Series
from glt.circuit import demo_frames, demo_track, frames
from glt.comparison import begin, demo_records


MS = 1_000_000


class CircuitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.timeline = demo_frames()

    def test_frames_are_json_safe_on_one_uninterrupted_10_hz_clock(self):
        required = {"t_ms", "lap", "elapsed_ms", "previous_ms", "best_ms", "delta_ms", "predicted_ms",
                    "distance_m", "sector", "splits_ms", "sector_bests_ms", "finish_ms", "finish_best",
                    "sector_deltas_ms", "reference_distance_m", "speed_kmh", "rpm", "gear",
                    "lat_g", "lon_g", "coolant_c", "oil_c", "intake_c", "throttle_pct",
                    "fix", "satellites", "accuracy_m"}
        for i, row in enumerate(self.timeline):
            self.assertEqual(row.keys(), required)
            self.assertEqual(row["t_ms"], i * 100)
            self.assertIn(row["sector"], (1, 2, 3))
            self.assertEqual(len(row["splits_ms"]), 3)
            self.assertEqual(len(row["sector_bests_ms"]), 3)
            self.assertIs(type(row["finish_best"]), bool)
        encoded = json.dumps(self.timeline, allow_nan=False)
        self.assertEqual(json.loads(encoded)[0]["previous_ms"], 70415)

    def test_observed_instruments_and_demonstration_receiver_fail_independently(self):
        current, _ = demo_records()
        for index in (0, 230, 630, 730):
            frame = self.timeline[index]
            for key in ("lat_g", "lon_g", "coolant_c", "oil_c", "intake_c", "throttle_pct"):
                series = current.lap.channels[key]
                self.assertEqual(frame[key], series.value_at(frame["elapsed_ms"] * MS))
        imu_gap = next(row for row in self.timeline if row["lat_g"] is None)
        self.assertIsNone(imu_gap["lon_g"])
        self.assertIsNotNone(imu_gap["gear"])
        for status in (0, None):
            gap = next(row for row in self.timeline if row["fix"] == status)
            self.assertIsNone(gap["accuracy_m"])
            self.assertIsNotNone(gap["speed_kmh"])
            self.assertIsNotNone(gap["delta_ms"])  # not the timing receiver
        self.assertIsNone(gap["satellites"])

    def test_stint_approach_uses_prior_trace_and_known_bests_before_the_timed_lap(self):
        stint = demo_track()["stint"]
        current, (prior,) = demo_records()
        approach = stint["approach"]
        self.assertGreater(len(approach), 0)
        for i, row in enumerate(approach):
            t = prior.lap.duration_ns - (len(approach) - i) * 100 * MS
            self.assertAlmostEqual(row["distance_m"], prior.lap.distance_at(t), places=5)
            self.assertEqual(row["gear"], prior.lap.channels["gear"].value_at(t))
        self.assertLess(approach[-1]["distance_m"], 1800)
        self.assertEqual(stint["day_ms"], prior.lap.duration_ns // MS)
        self.assertEqual(stint["historical_ms"], prior.lap.duration_ns // MS)
        self.assertEqual(stint["timed_ms"], current.lap.duration_ns // MS)

    def test_off_grid_finish_rolls_timer_forward_during_exact_five_second_card(self):
        before, after = self.timeline[728:730]
        self.assertEqual((before["t_ms"], before["lap"], before["elapsed_ms"]), (72800, 4, 72800))
        self.assertEqual((before["previous_ms"], before["best_ms"], before["finish_ms"]), (70415, 70415, None))
        self.assertEqual((after["t_ms"], after["lap"], after["elapsed_ms"]), (72900, 5, 60))
        self.assertEqual((after["previous_ms"], after["best_ms"]), (72840, 70415))
        visible = [f for f in self.timeline if f["finish_ms"] is not None]
        self.assertEqual([f["t_ms"] for f in visible], list(range(72900, 77900, 100)))
        self.assertTrue(all(f["finish_ms"] == 72840 and not f["finish_best"] for f in visible))
        self.assertEqual(self.timeline[779]["elapsed_ms"], 5060)
        self.assertIsNone(self.timeline[779]["finish_ms"])

    def test_full_splits_and_old_sector_bests_hold_until_finish_card_expires(self):
        current, history = demo_records()
        split1, split2 = (current.lap.time_at(x) for x in (600, 1200))
        first, second = ((ns + 100 * MS - 1) // (100 * MS) for ns in (split1, split2))
        self.assertEqual(self.timeline[first - 1]["splits_ms"], [None, None, None])
        self.assertEqual(self.timeline[first]["splits_ms"], [round(split1 / MS), None, None])
        self.assertEqual(self.timeline[first]["sector"], 2)
        splits = [round(ns / MS) for ns in (split1, split2 - split1, current.lap.duration_ns - split2)]
        self.assertEqual(self.timeline[second]["splits_ms"], [*splits[:2], None])
        self.assertEqual(self.timeline[second]["sector"], 3)
        self.assertEqual(self.timeline[729]["sector"], 1)
        self.assertEqual(self.timeline[729]["splits_ms"], splits)
        self.assertEqual(self.timeline[778]["splits_ms"], splits)
        self.assertEqual(self.timeline[779]["splits_ms"], [None, None, None])
        previous = history[0].lap
        a, b = previous.time_at(600), previous.time_at(1200)
        self.assertEqual(self.timeline[0]["sector_bests_ms"],
                         [round(ns / MS) for ns in (a, b - a, previous.duration_ns - b)])
        self.assertEqual(self.timeline[778]["sector_bests_ms"], self.timeline[0]["sector_bests_ms"])
        following = replace(current, lap=replace(current.lap, number=5), status="RUNNING",
                            start_ns=current.start_ns + current.lap.duration_ns)
        bests = begin(following, [*history, current], baseline="theoretical").sectors
        self.assertEqual(self.timeline[779]["sector_bests_ms"], [round(s.elapsed_ns / MS) for s in bests])

    def test_sector_deltas_match_reports_only_after_each_crossing_and_on_result(self):
        current, (prior,) = demo_records()
        sectors = findings((current.lap, prior.lap))[:3]
        expected = [s["delta_ms"] for s in sectors]
        self.assertEqual(expected[0], 1470)
        for row in self.timeline:
            if row["finish_ms"] is not None:
                visible = expected
            elif row["lap"] == current.lap.number:
                visible = [d if row["elapsed_ms"] * MS >= s["selected"]["end_ns"] else None
                           for s, d in zip(sectors, expected, strict=True)]
            else:
                visible = [None] * 3
            self.assertEqual(row["sector_deltas_ms"], visible, row["t_ms"])

    def test_signed_half_millisecond_ties_round_once_to_even_on_both_screens(self):
        def timed(record, half_ms):
            stamps = [t * (MS // 2) for t in half_ms]
            distance = Series([Sample(t, 600*i) for i, t in enumerate(stamps)], 2000*MS)
            speed = Series([Sample(t, 80) for t in stamps], 2000*MS)
            lap = replace(record.lap, duration_ns=stamps[-1], channels={"distance_m": distance, "speed_kmh": speed})
            return replace(record, lap=lap)

        current, (prior,) = demo_records()
        current = timed(current, [0, 2001, 3998, 6003])
        prior = timed(prior, [0, 2000, 4000, 6000])
        results = findings((current.lap, prior.lap))
        self.assertEqual([r["delta_ms"] for r in results], [0, -2, 2, 0, 2, -2])
        card = next(row for row in frames(current, [prior]) if row["finish_ms"] is not None)
        self.assertEqual(card["sector_deltas_ms"], [0, -2, 2])
        self.assertEqual(card["splits_ms"], [r["selected"]["duration_ms"] for r in results[:3]])

    def test_actual_same_point_estimate_and_observed_values_not_elapsed_ratio(self):
        current, history = demo_records()
        plan = begin(current, history)
        for index in (0, 71, 239, 415, 702, 728):
            row = self.timeline[index]
            match = plan.at(current, row["distance_m"])
            self.assertEqual(row["delta_ms"], round(match.delta_ns / MS))
            self.assertEqual(row["predicted_ms"], round(match.predicted_ns / MS))
            self.assertAlmostEqual(match.current_ns / MS, row["elapsed_ms"], delta=.05)
            for name in ("rpm", "gear", "speed_kmh"):
                observed = current.lap.channels[name].value_at(row["elapsed_ms"] * MS)
                self.assertAlmostEqual(row[name], observed, delta=.051)

    def test_map_uses_equal_elapsed_not_elapsed_ratio_then_pins_and_resets(self):
        _, (best,) = demo_records()
        for index in (0, 177, 645, 704, 729, 742):
            row = self.timeline[index]
            elapsed = row["elapsed_ms"] * MS
            self.assertAlmostEqual(row["reference_distance_m"], best.lap.distance_at(elapsed), places=5)
            self.assertAlmostEqual(best.lap.time_at(row["reference_distance_m"]), elapsed, delta=100)
        self.assertLess(self.timeline[704]["reference_distance_m"], 1800)
        self.assertEqual(self.timeline[705]["reference_distance_m"], 1800)
        self.assertEqual(self.timeline[728]["reference_distance_m"], 1800)
        self.assertLess(self.timeline[729]["reference_distance_m"], 5)

    def test_only_actual_improvement_marks_the_finish(self):
        slower, (faster,) = demo_records()
        winner = replace(slower, lap=replace(faster.lap, number=4), start_ns=slower.lap.duration_ns)
        prior = replace(faster, lap=replace(slower.lap, number=3))
        rows = frames(winner, [prior])
        self.assertEqual(rows[704]["best_ms"], 72840)
        self.assertTrue(rows[705]["finish_best"])
        self.assertEqual(rows[705]["sector_bests_ms"], rows[704]["sector_bests_ms"])
        self.assertNotEqual(rows[755]["sector_bests_ms"], rows[704]["sector_bests_ms"])
        self.assertEqual(rows[705]["best_ms"], 70415)
        self.assertFalse(rows[755]["finish_best"])
        self.assertAlmostEqual(rows[755]["reference_distance_m"], rows[755]["distance_m"])

    def test_short_demo_has_no_out_of_lap_frames_and_no_baseline_until_rollover(self):
        current, _ = demo_records()
        duration = 5500 * MS
        distance = Series([Sample(0, 0), Sample(duration, 1800)], duration)
        lap = replace(current.lap, duration_ns=duration, channels={"distance_m": distance})
        rows = frames(replace(current, lap=lap), [])
        self.assertIsNone(rows[54]["delta_ms"])
        self.assertIsNone(rows[54]["best_ms"])
        self.assertIsNone(rows[54]["reference_distance_m"])
        self.assertEqual(rows[54]["sector_deltas_ms"], [None, None, None])
        self.assertEqual(rows[55]["sector_deltas_ms"], [None, None, None])
        self.assertEqual((rows[55]["elapsed_ms"], rows[55]["finish_ms"]), (0, 5500))
        self.assertEqual(rows[55]["predicted_ms"], 5500)
        self.assertIsNone(rows[105]["finish_ms"])
        self.assertEqual(rows[105]["sector_deltas_ms"], [0, 0, None])
        self.assertEqual((rows[-1]["sector"], rows[-1]["elapsed_ms"]), (3, 5400))

    def test_telemetry_and_progress_gaps_are_independent_and_no_gear_is_guessed(self):
        for missing in ("current", "reference"):
            current, history = demo_records()
            lap = current.lap if missing == "current" else history[0].lap
            distance = lap.channels["distance_m"]
            lap.channels["distance_m"] = Series(
                [replace(p, value=None) if 0 < p.t_ns < 500 * MS else p for p in distance.samples],
                distance.max_gap_ns)
            del current.lap.channels["gear"]
            del current.lap.channels["oil_c"]
            current.lap.channels["lat_g"] = Series([Sample(0, .5), Sample(100 * MS, None)], 200 * MS)
            current.lap.channels["rpm"] = Series([Sample(0, 5800), Sample(100 * MS, 5900, quality="lost")], 200 * MS)
            rows = frames(current, history)
            self.assertIsNone(rows[1]["delta_ms"])
            self.assertIsNone(rows[1]["predicted_ms"])
            self.assertEqual(rows[1]["distance_m"] is None, missing == "current")
            self.assertEqual(rows[1]["reference_distance_m"] is None, missing == "reference")
            self.assertIsNotNone(rows[10]["reference_distance_m"])
            self.assertIsNotNone(rows[1]["speed_kmh"])
            self.assertIsNone(rows[1]["gear"])
            self.assertIsNone(rows[1]["oil_c"])
            self.assertIsNone(rows[1]["lat_g"])
            self.assertIsNotNone(rows[1]["lon_g"])
            self.assertIsNone(rows[1]["rpm"])
            self.assertIsNotNone(rows[10]["delta_ms"])


class TrackTests(unittest.TestCase):
    def test_closed_ccw_course_stations_are_measured_along_the_schematic(self):
        track = demo_track()
        line = track["line"]
        self.assertEqual(track["length_m"], 1800)
        self.assertEqual(track["gates_m"], [0, 600, 1200])
        self.assertEqual(line[0][0], 0)
        self.assertEqual(line[-1][0], 1800)
        self.assertEqual(line[0][1:], line[-1][1:])
        twice_area = 0
        for (s, x, y), (t, u, v) in pairwise(line):
            self.assertGreater(t, s)
            self.assertAlmostEqual(t - s, hypot(u - x, v - y), delta=.003)
            twice_area += x * v - u * y
        self.assertGreater(twice_area, 0)

    def test_history_is_keyed_to_completed_laps_and_real_speed_observations(self):
        track = json.loads(json.dumps(demo_track(), allow_nan=False))
        current, (prior,) = demo_records()
        timeline = demo_frames()
        for frame, visible in ((timeline[0], [3]), (timeline[728], [3]),
                               (timeline[729], [3, 4]), (timeline[10], [3])):
            self.assertEqual([row["lap"] for row in track["laps"] if row["lap"] < frame["lap"]], visible)
        for row, lap in zip(track["laps"], [prior.lap, current.lap], strict=True):
            self.assertEqual(row["duration_ms"] * MS, lap.duration_ns)
            splits = [lap.time_at(m) for m in [0, 600, 1200, 1800]]
            self.assertEqual(row["splits_ms"], [round((b - a) / MS) for a, b in pairwise(splits)])
            speed = lap.channels["speed_kmh"]
            stats = speed.stats(lap.duration_ns)
            self.assertEqual(row["stats_kmh"], {"min": round(stats.minimum, 1),
                                                "avg": round(stats.average, 1),
                                                "max": round(stats.maximum, 1)})
            self.assertEqual(row["speed"][0][0], [0, speed.value_at(0)])
            self.assertEqual(row["speed"][-1][-1], [row["duration_ms"], speed.value_at(lap.duration_ns)])
