# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from glt.analysis import Lap, Sample, Series
from glt.history import demo_archive
from glt.lap_session import load_laps, record_demo


MS = 1_000_000


class ArchiveTests(unittest.TestCase):
    def test_complete_demo_is_independent_of_the_running_replay(self):
        archive = demo_archive()
        self.assertFalse(archive["logged"])
        latest, prior = archive["laps"]
        self.assertEqual([prior["number"], latest["number"]], [3, 4])
        for lap in (latest, prior):
            self.assertEqual(lap["progress"][0][0], [0, 0])
            self.assertEqual(lap["progress"][-1][-1], [lap["duration_ns"], 1800])
        self.assertLess(prior["duration_ns"], latest["duration_ns"])
        first, second = latest["channels"]["boost_bar"]["runs"]
        self.assertLess(first[-1][0], second[0][0])
        self.assertLess(latest["channels"]["boost_bar"]["stats"]["coverage"], 1)
        self.assertEqual(prior["channels"]["boost_bar"]["stats"]["coverage"], 1)

    def test_reopened_session_keeps_discrete_shares_and_strips_identifiers(self):
        with TemporaryDirectory() as directory:
            path = record_demo(Path(directory).resolve())
            pair = load_laps(path)
            encoded = json.dumps(demo_archive(pair), allow_nan=False)
        self.assertNotIn(path.stem, encoded)
        self.assertNotIn("virtual-car", encoded)
        archive = json.loads(encoded)
        self.assertTrue(archive["logged"])
        for row, lap in zip(archive["laps"], pair, strict=True):
            gear = row["channels"]["gear"]["stats"]
            self.assertIsNone(gear["average"])
            self.assertAlmostEqual(sum(gear["shares"].values()), 1)
            self.assertEqual(row["channels"]["speed_kmh"]["stats"]["average"],
                             lap.channels["speed_kmh"].stats(lap.duration_ns).average)

    def test_supplied_pair_preserves_observations_and_lap_local_weighting(self):
        samples = [Sample(t * MS, v, source="private-device")
                   for t, v in ((0, 80), (40, 82), (90, 85), (200, 84), (500, 90))]
        latest = Lap(28, 600 * MS, {"speed_kmh": Series(samples, 250 * MS)}, synthetic=True)
        prior = Lap(27, 540 * MS, {"speed_kmh": Series([Sample(0, 42)], MS)}, synthetic=True)
        encoded = json.dumps(demo_archive((latest, prior)), allow_nan=False)
        self.assertNotIn("private-device", encoded)
        a, b = json.loads(encoded)["laps"]
        self.assertEqual((a["number"], b["number"]), (28, 27))
        speed = a["channels"]["speed_kmh"]
        self.assertEqual(speed["runs"][-1], [[500 * MS, 90]])
        stats = speed["stats"]
        self.assertEqual((stats["minimum"], stats["average"], stats["maximum"], stats["valid_ns"]),
                         (80, 83.55, 90, 200 * MS))
        self.assertIsNone(b["channels"]["speed_kmh"]["stats"]["average"])
        for origin in (False, "false"):
            with self.assertRaises(ValueError):
                demo_archive((latest, replace(prior, synthetic=origin)))
        with self.assertRaises(ValueError):
            demo_archive(())
