# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt import bench
from glt.recording import Sample


class BenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            proc = subprocess.run([sys.executable, "-B", "-m", "glt.bench"], text=True,
                                  env=dict(os.environ, TMPDIR=tmp), capture_output=True, timeout=12)
            cls.leftovers = list(Path(tmp).iterdir())
            cls.stderr = proc.stderr
            if proc.returncode != 0:
                raise AssertionError((proc.returncode, proc.stdout, proc.stderr))
            cls.report = json.loads(proc.stdout)
            cls.cases = {(r["load"], r["interrupted"]): r for r in cls.report["cases"]}

    def test_clean_modes_and_the_same_four_seconds_across_loads(self):
        self.assertEqual(self.report["gps_hz"], {"STREET": 1, "TOUGE": 10, "CIRCUIT": 25})
        for load in ("recording", "drawing", "combined"):
            case = self.cases[load, False]
            # 100 ticks x 4 channels, one omitted and one duplicate. Of 400
            # inputs, 98 speeds, 40 RPM and 4 coolant values should survive.
            self.assertEqual((case["received"], case["input_gaps"], case["duplicate"], case["missing"]),
                             (400, 1, 1, 1))
            self.assertEqual((case["thinned"], case["off"], case["selected"], case["persisted"]),
                             (156, 100, 142, 142))
            self.assertEqual((case["lost"], case["loss_ms"]), (0, 0))
            self.assertEqual(case["last_seq"], {"speed_kmh": 100, "rpm": 99, "coolant_c": 76, "lon_g": None})
            self.assertEqual(case["draws"], 0 if load == "recording" else 120)
            for measurement in ("elapsed_ns", "cpu_ns", "peak_rss_bytes", "max_append_ns"):
                self.assertGreater(case[measurement], 0)

    def test_latest_only_replaces_updates_while_reader_slows_then_stops(self):
        self.assertIsNone(self.cases["drawing", False]["web"])
        for interrupted, ticks in ((False, 100), (True, 85)):
            web = self.cases["combined", interrupted]["web"]
            self.assertEqual((web["consumed"], web["last_consumed_seq"]), (5, 50))
            self.assertEqual((web["replaced"], web["pending"], web["latest_seq"]), (ticks - 6, 1, ticks))

    def test_abrupt_exit_loses_only_uncommitted_tail_under_both_loads(self):
        for load in ("recording", "combined"):
            case = self.cases[load, True]
            # Kill after 85 ticks. Through tick 75: 73 speeds + 30 RPM + 3 coolant.
            self.assertEqual((case["received"], case["selected"], case["persisted"]), (340, 121, 106))
            self.assertEqual((case["lost"], case["loss_ms"]), (15, 400))
            self.assertEqual(case["last_seq"], {"speed_kmh": 75, "rpm": 74, "coolant_c": 51, "lon_g": None})
            self.assertEqual(case["lap"], "INVALID")
            self.assertGreater(case["recovery_ns"], 0)

    def test_no_files_or_identifiers_escape_and_no_hardware_claims(self):
        self.assertEqual(self.leftovers, [])
        self.assertEqual(self.stderr, "")
        self.assertEqual(self.report["origin"], "synthetic")
        self.assertIsNone(self.report["battery"])
        self.assertIsNone(self.report["device_results"])
        for private in (".sqlite", "session_id", "device_id", "vehicle_id", "gps_utc", str(Path.cwd())):
            self.assertNotIn(private, json.dumps(self.report))

    def test_equal_counts_and_final_sequence_do_not_hide_substituted_samples(self):
        # Tick 7 is absent. Restoring that speed instead of tick 8 must fail
        # even though totals and the final sequence all still agree.
        rows = []
        for n in range(1, 26):
            t = (n - 1) * 40_000_000
            if n != 8:
                rows.append(Sample("gps", 1, n, t, t, "speed_kmh", "km/h",
                                   None if n == 15 else 50, "no_fix" if n == 15 else "valid"))
            if n in (1, 4, 6, 9, 11, 14, 16, 19, 21, 24):
                rows.append(Sample("obd", 1, n, t, t, "rpm", "rpm", 2000))
            if n == 1:
                rows.append(Sample("obd", 1, n, t, t, "coolant_c", "°C", 80))
        with self.assertRaisesRegex(bench.Discrepancy, "sequence"):
            bench.check_sequences(rows, 25)
