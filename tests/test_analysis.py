# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.analysis import Lap, Sample, Series, compare_at_distance, demo_laps, write_report


MS = 1_000_000
SECOND = 1000 * MS


def series(*points, gap=250, discrete=False):
    return Series([Sample(t * MS, value) for t, value in points], gap * MS, discrete=discrete)


class SeriesTests(unittest.TestCase):
    def test_irregular_trapezoids_exclude_the_gap_but_keep_extrema(self):
        speed = series((0, 80), (40, 82), (90, 85), (200, 84), (500, 90))
        stats = speed.stats(600 * MS)
        self.assertEqual((stats.minimum, stats.maximum), (80, 90))
        self.assertAlmostEqual(stats.average, 83.55)
        self.assertEqual(stats.valid_ns, 200 * MS)
        self.assertAlmostEqual(stats.coverage, 1 / 3)
        self.assertIsNone(speed.value_at(300 * MS))
        self.assertEqual(speed.value_at(65 * MS), 82)
        self.assertEqual(speed.value_at(65 * MS + 1), 85)
        self.assertIsNone(speed.value_at(501 * MS))

    def test_missing_single_and_unconnected_observations_are_distinct(self):
        for samples, low, high, coverage in (
            ((), None, None, None), (((500, 0),), 0, 0, 0),
            (((1, 3), (800, 8)), 3, 8, 0), (((-100, 9), (1100, 8)), None, None, None),
        ):
            with self.subTest(samples=samples):
                s = series(*samples).stats(SECOND)
                self.assertEqual((s.minimum, s.maximum, s.average, s.coverage), (low, high, None, coverage))

    def test_bracketing_samples_clip_integrals_not_raw_lap_extrema(self):
        speed = series((-50, 0), (50, 10), (150, 20), (250, 30))
        s = speed.stats(200 * MS)
        self.assertEqual((s.minimum, s.maximum, s.average, s.valid_ns), (10, 20, 15, 200 * MS))
        partial = series((50, 10), (150, 20)).stats(200 * MS)
        self.assertEqual((partial.average, partial.valid_ns), (15, 100 * MS))

    def test_source_epoch_invalid_or_missing_points_break_only_their_line(self):
        for change in ({"source": "OBD"}, {"epoch": 2}, {"quality": "stale"}, {"value": None}):
            mid = {"value": 200, **change}
            s = Series([Sample(0, 3), Sample(10, **mid), Sample(20, 7)], 30)
            self.assertIsNone(s.value_at(8))
            self.assertIsNone(s.value_at(11))
            self.assertIsNone(s.stats(20).average)
            self.assertTrue(all(len(run) == 1 for run in s.plot(20, 1)))

    def test_discrete_hold_and_timed_gear_shares(self):
        gear = series((0, 1), (50, 2), (200, 3), (500, 4), gap=200, discrete=True)
        self.assertEqual(gear.value_at(199 * MS), 2)
        self.assertIsNone(gear.value_at(350 * MS))
        stats = gear.stats(600 * MS)
        self.assertIsNone(stats.average)
        self.assertEqual(stats.shares, {1: .25, 2: .75})
        self.assertEqual(stats.maximum, 4)

    def test_decimation_keeps_order_extremes_and_separate_singletons(self):
        values = [0, 9, 1, -7, 1, 2, None, 4]
        s = series(*enumerate(values))
        self.assertEqual([[p.value for p in run] for run in s.plot(10 * MS, 1)], [[0, 9, -7, 2], [4]])
        self.assertEqual(s.value_at(2 * MS), 1)

    def test_malformed_clock_and_nonfinite_readings_are_rejected(self):
        for args in (([Sample(1, 0)], 0), ([Sample(2, 0), Sample(1, 2)], 1),
                     ([Sample(0, float("nan"))], 10), ([Sample(0, False)], 1)):
            with self.assertRaises(ValueError):
                Series(*args)


class ComparisonTests(unittest.TestCase):
    def test_equal_progress_uses_both_original_clocks_not_lap_ratios(self):
        current = Lap(2, 61 * SECOND, {"distance_m": series((0, 0), (18000, 90), (20000, 110),
                                                           (61000, 400), gap=50000)})
        reference = Lap(1, 60 * SECOND, {"distance_m": series((0, 0), (20000, 100),
                                                             (60000, 400), gap=50000)})
        match = compare_at_distance(current, reference, 100)
        self.assertEqual((match.current_ns, match.reference_ns, match.delta_ns),
                         (19 * SECOND, 20 * SECOND, -SECOND))
        self.assertIsNone(compare_at_distance(current, reference, 401))

    def test_comparison_never_invents_progress_in_gaps_or_reverse_segments(self):
        usable = Lap(1, SECOND, {"distance_m": series((0, 0), (1000, 100), gap=1000)})
        for bad in (series((0, 0), (1000, 100)), series((0, 0), (100, 80), (200, 40), (300, 100)),
                    series((0, 0), (100, None), (200, 100))):
            self.assertIsNone(compare_at_distance(usable, Lap(2, SECOND, {"distance_m": bad}), 50))
        self.assertIsNone(compare_at_distance(usable, Lap(2, SECOND, {}), 50))

    def test_distance_and_time_share_the_same_gaps_and_follow_series_replacement(self):
        lap = Lap(2, SECOND, {"distance_m": series((0, 0), (100, 10), (250, None), (400, 80), (600, 100))})
        for t_ms, m in ((0, 0), (30, 3), (100, 10), (400, 80), (510, 91), (600, 100)):
            self.assertEqual(lap.distance_at(t_ms * MS), m)
            self.assertEqual(lap.time_at(m), t_ms * MS)
        for t_ms, m in ((-1, -1), (200, 20), (601, 101)):
            self.assertIsNone(lap.distance_at(t_ms * MS))
            self.assertIsNone(lap.time_at(m))

        lap.channels["distance_m"] = series((0, 0), (100, 20), (300, 30))
        self.assertEqual(lap.time_at(10), 50 * MS)
        self.assertEqual(lap.distance_at(50 * MS), 10)
        shorter = Lap(3, 150 * MS, lap.channels)
        self.assertIsNone(shorter.time_at(30))
        self.assertEqual(lap.time_at(30), 300 * MS)
        del lap.channels["distance_m"]
        self.assertIsNone(lap.distance_at(50 * MS))
        self.assertIsNone(lap.time_at(10))

    def test_synthetic_comparison_has_genuine_delta_and_different_finish_times(self):
        current, ref = demo_laps()
        self.assertGreater(current.duration_ns, ref.duration_ns)
        self.assertIsNone(ref.channels["speed_kmh"].value_at(current.duration_ns))
        start = compare_at_distance(current, ref, 0)
        self.assertEqual(start.delta_ns, 0)
        at = compare_at_distance(current, ref, 500)
        self.assertNotEqual(at.delta_ns, 0)


class PayloadReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.data = None
        self.in_data = False

    def handle_starttag(self, tag, attrs):
        self.in_data = tag == "script" and dict(attrs).get("type") == "application/json"

    def handle_data(self, data):
        if self.in_data:
            self.data = json.loads(data)
            self.in_data = False


class ReportCommandTests(unittest.TestCase):
    def test_only_relative_series_and_own_statistics_are_exported(self):
        private = "unknown</script><script>alert(1)</script>"
        throttle = Series([Sample(0, 10, private), Sample(50, 30, private)], 60)
        lap = Lap(7, 100, {"throttle_pct": throttle})
        ref = Lap(6, 50, {"throttle_pct": Series([Sample(0, 80), Sample(50, 100)], 60)})
        with TemporaryDirectory() as folder:
            filename = Path(folder) / "report.html"
            write_report(filename, lap, ref)
            text = filename.read_text(encoding="utf-8")
        self.assertNotIn(private, text)
        reader = PayloadReader()
        reader.feed(text)
        a, b = reader.data["laps"]
        self.assertNotIn("pedal_pct", a["channels"])
        self.assertEqual(a["channels"]["throttle_pct"]["stats"]["average"], 20)
        self.assertEqual(b["channels"]["throttle_pct"]["stats"]["average"], 90)
        self.assertEqual(b["duration_ns"], 50)

    def test_explicit_demo_output_is_an_exclusive_local_file(self):
        with TemporaryDirectory() as folder:
            report = Path(folder) / "laps.html"
            cmd = [sys.executable, "-m", "glt.analysis", "--demo", "--output", report]
            first = subprocess.run(cmd, text=True, capture_output=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertGreater(report.stat().st_size, 0)
            report.write_text("keep me", encoding="utf-8")
            for args in (cmd, cmd[:-2], [*cmd[:3], *cmd[4:]]):
                result = subprocess.run(args, text=True, capture_output=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(report.read_text(encoding="utf-8"), "keep me")
