# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import json
from math import hypot
import unittest

from glt.touge import Profile, demo_route


class ProfileTests(unittest.TestCase):
    def test_grade_uses_exact_trailing_horizontal_span_including_interpolated_start(self):
        profile = Profile()
        for t, s, h in ((0, 0, 200), (100, 8, 204), (200, 18, 204), (300, 24, 204)):
            self.assertIsNone(profile.update(t, s, h, fix=3, accuracy_m=1)["grade_pct"])
        up = profile.update(400, 28, 204, fix=3, accuracy_m=1)
        self.assertAlmostEqual(up["grade_pct"], 10)  # 201.5 m at station 3; 2.5 m rise / 25 m
        down = profile.update(500, 33, 202, fix=3, accuracy_m=1)
        self.assertAlmostEqual(down["grade_pct"], -8)
        self.assertEqual((down["ascent_m"], down["descent_m"], down["observed_m"]), (4, 2, 33))

    def test_no_hold_or_integration_across_untrusted_or_missing_fixes(self):
        for fix, accuracy, height in ((0, 1, 820), (2, 1, 820), (3, None, 820), (3, 50, 820),
                                      (3, 1, float("nan")), (3, 1, None)):
            with self.subTest(fix=fix, accuracy=accuracy, height=height):
                p = Profile()
                p.update(0, 100, 700, fix=3, accuracy_m=1)
                p.update(100, 105, 701, fix=3, accuracy_m=1)
                lost = p.update(200, 110, height, fix=fix, accuracy_m=accuracy)
                self.assertIsNone(lost["altitude_m"])
                self.assertIsNone(lost["route_m"])
                back = p.update(300, 130, 714, fix=3, accuracy_m=1)
                self.assertEqual((back["ascent_m"], back["descent_m"], back["observed_m"]), (1, 0, 5))
                self.assertIsNone(back["grade_pct"])
                self.assertIsNone(p.update(400, 152, 715, fix=3, accuracy_m=1)["grade_pct"])
                self.assertEqual(p.update(500, 155, 716, fix=3, accuracy_m=1)["grade_pct"], 8)

    def test_gap_stationary_and_backwards_progress_do_not_add_climb(self):
        p = Profile()
        for t, station, height in ((0, 10, 600), (100, 10, 601), (200, 8, 602), (900, 44, 604)):
            row = p.update(t, station, height, fix=3, accuracy_m=1)
            self.assertIsNone(row["grade_pct"])
            self.assertEqual((row["ascent_m"], row["descent_m"], row["observed_m"]), (0, 0, 0))


class MountainDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = demo_route()
        cls.frames = cls.route["frames"]

    def test_open_route_uses_horizontal_arc_length_not_chords_or_elevation(self):
        path = self.route["line"]
        dist = 0
        for a, b in zip(path, path[1:]):
            dist += hypot(b[1] - a[1], b[2] - a[2])
            self.assertAlmostEqual(dist, b[0], delta=0.05)
        self.assertAlmostEqual(dist, self.route["length_m"], delta=0.05)
        chord = hypot(path[-1][1] - path[0][1], path[-1][2] - path[0][2])
        self.assertGreater(chord, 100)
        self.assertGreater(dist, 2 * chord)
        self.assertLess(dist - self.frames[-1]["route_m"], 2)
        self.assertEqual(self.frames[0]["route_m"], 0)

    def test_signed_grade_and_cumulative_elevation_match_observed_fixes(self):
        climb = descent = seen = 0
        for a, b in zip(self.frames, self.frames[1:]):
            if a["route_m"] is None or b["route_m"] is None:
                continue
            dh = b["altitude_m"] - a["altitude_m"]
            ds = b["route_m"] - a["route_m"]
            seen += ds
            climb += max(dh, 0)
            descent += max(-dh, 0)
            self.assertAlmostEqual((b["speed_kmh"] + a["speed_kmh"]) / 72, ds, delta=0.01)
        last = self.frames[-1]
        self.assertAlmostEqual(last["ascent_m"], climb, delta=0.02)
        self.assertAlmostEqual(last["descent_m"], descent, delta=0.02)
        self.assertAlmostEqual(last["observed_m"], seen, delta=0.01)
        grades = [f["grade_pct"] for f in self.frames if f["grade_pct"] is not None]
        self.assertLess(min(grades), -3)
        self.assertGreater(max(grades), 4)
        self.assertLess(max(map(abs, grades)), 15)

    def test_loss_clears_marker_and_grade_but_obd_and_imu_remain(self):
        frames = self.frames
        last = frames[419]
        self.assertIsNotNone(last["grade_pct"])
        for f in frames[420:450]:
            self.assertEqual(f["fix"], 0)
            for key in ("route_m", "x_m", "y_m", "altitude_m", "grade_pct", "accuracy_m", "satellites"):
                self.assertIsNone(f[key], key)
            for key in ("speed_kmh", "rpm", "lat_g", "lon_g"):
                self.assertIsNotNone(f[key], key)
        back = frames[450]
        self.assertEqual(back["fix"], 3)
        for key in ("ascent_m", "descent_m", "observed_m"):
            self.assertEqual(last[key], back[key])
        self.assertGreater(back["route_m"], last["route_m"])
        first = next(i for i in range(450, len(frames)) if frames[i]["grade_pct"] is not None)
        self.assertLess(frames[first - 1]["route_m"] - back["route_m"], 25)
        self.assertGreaterEqual(frames[first]["route_m"] - back["route_m"], 25)

    def test_valley_has_its_own_route_and_grade_not_just_a_renamed_guide(self):
        valley = demo_route("valley")
        self.assertNotEqual(valley["length_m"], self.route["length_m"])
        self.assertNotEqual(valley["name"], self.route["name"])
        frames = valley["frames"]
        first = next(f for f in frames if f["grade_pct"] is not None)
        self.assertLess(first["grade_pct"], 0)
        self.assertGreater(max(f["grade_pct"] or 0 for f in frames), 0)
        self.assertLess(valley["length_m"] - frames[-1]["route_m"], 2)
        self.assertLess(frames[-1]["observed_m"], frames[-1]["route_m"])
        self.assertEqual(len(frames), frames[-1]["t_ms"] // 100 + 1)
        for f in frames:
            self.assertFalse(f.keys() & {"lap", "delta_ms", "best_ms", "ghost", "lat_deg", "lon_deg"})
        with self.assertRaises(ValueError):
            demo_route("unknown")

    def test_synthetic_replay_is_deterministic_and_public_road_only(self):
        self.assertEqual(self.route, demo_route())
        json.dumps(self.route, allow_nan=False)
        for i, frame in enumerate(self.frames):
            self.assertEqual(frame["t_ms"], i * 100)
            self.assertEqual(frame.keys(), self.frames[0].keys())
            self.assertTrue(10 < frame["speed_kmh"] < 60)
            self.assertLess(abs(frame["lat_g"]), 0.5)
            self.assertLess(abs(frame["lon_g"]), 0.4)
            self.assertFalse(frame.keys() & {"lap", "delta_ms", "best_ms", "ghost", "lat_deg", "lon_deg"})
