# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import math
import unittest

from dm_model import Course, LapTimer, load_courses
from dm_timing import PositionTimer


def oval():
    """A closed course that nobody built, 1.38 km clockwise, from the middle of its long west side to the north-north-west."""
    turn, points = math.radians(-22), []
    for i in range(64):
        t = 2 * math.pi * i / 64
        along, across = 292.66 * math.sin(t), -131.2 * math.cos(t)
        x = across * math.cos(turn) + along * math.sin(turn)
        y = along * math.cos(turn) - across * math.sin(turn)
        points.append((30 + y / 110540, 155 + x / 111320 / math.cos(math.radians(30))))
    return Course(dict(id='oval', name='Oval', kind='circuit', points=points, sectors_m=[460, 920]))


LOOP = oval()


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.timer = LapTimer(LOOP)

    def test_distance_timer_interpolates_between_samples(self):
        for s in (-8, 2, 457, 467, 913, 923, LOOP.length_m - 5, LOOP.length_m + 5):
            self.timer.update(s, 100 + s / 10, True)
        self.assertAlmostEqual(self.timer.elapsed, 0.5)
        self.assertAlmostEqual(self.timer.last.time, LOOP.length_m / 10)
        self.assertAlmostEqual(self.timer.best_sector(0), 46)
        self.assertAlmostEqual(self.timer.best_sector(1), 46)


class PositionTests(unittest.TestCase):
    def setUp(self):
        self.timer = LapTimer(LOOP)
        self.position = PositionTimer(LOOP, self.timer)

    def sample(self, metres, now):
        return self.position.update(*LOOP.latlon_at(metres), now, True)

    def test_clockwise_lap_splits_and_delta_at_finish(self):
        for s in range(-11, 1385, 7):
            self.assertAlmostEqual(self.sample(s, 10 + s / 10), s % LOOP.length_m, places=5)
        self.assertEqual(self.timer.lap_no, 2)
        self.assertAlmostEqual(self.timer.best.time, LOOP.length_m / 10)
        self.assertAlmostEqual(self.timer.best_sector(2), (LOOP.length_m - 920) / 10)
        self.assertAlmostEqual(self.timer.delta(), 0)
        self.sample(8, self.timer.lap_start + 1.3)
        self.assertAlmostEqual(self.timer.delta(), 0.5)

    def test_parallel_road_and_reverse_pass_do_not_start(self):
        for s in range(-30, 31, 5):
            lat, lon = LOOP.latlon_at(s)
            self.assertIsNone(self.position.update(lat, lon + 0.0003, 10 + s / 10, True))
        for s in range(30, -31, -5):
            self.sample(s, 20 - s / 10)
        self.assertIsNone(self.timer.elapsed)

    def test_cutting_across_the_start_straight_is_not_a_forward_pass(self):
        # Move mainly across the road, staying inside its edges at both fixes.
        for i, (s, side) in enumerate(((-10, 1), (-4, 0), (2, -1))):
            lat, lon = LOOP.latlon_at(s)
            self.position.update(lat + side * 0.000034, lon + side * 0.000102, i, True)
        self.assertEqual(self.timer.lap_no, 0)

    def test_crossing_branches_follow_distance_progress_not_the_nearest_road(self):
        # Diagonals crossing at the origin, the timing line midway down the west side.
        course = Course(dict(id='eight', name='Eight', kind='circuit', sectors_m=[300, 600],
                             points=[(0, -.001), (-.001, -.001), (.001, .001),
                                     (-.001, .001), (.001, -.001)]))
        timer = LapTimer(course)
        position = PositionTimer(course, timer)
        for i in (1, 3):
            crossing = (course.cum[i] + course.cum[i+1]) / 2
            s = -25
            timer.reset()
            while s < crossing - 12:
                position.update(*course.latlon_at(s), 1 + s/50, True)
                s += 10
            # GPS noise puts this fix closer to the *other* branch.
            other = (course.cum[4-i] + course.cum[5-i]) / 2
            projected = position.update(*course.latlon_at(other + 3), 1 + crossing/50, True)
            self.assertIsNotNone(projected)
            self.assertAlmostEqual(projected, crossing, delta=.1)
            self.assertAlmostEqual(timer.elapsed, crossing/50)
            position.update(*course.latlon_at(other + 30), 1 + (crossing + 30)/50, True)
            self.assertFalse(timer.valid)

    def test_pass_is_not_a_timing_course(self):
        road = next(c for c in load_courses() if c.kind == 'touge')
        position = PositionTimer(road, LapTimer(road))
        self.assertIsNone(position.update(*road.latlon[0], 1, True))

    def test_jitter_on_either_side_never_creates_a_lap(self):
        for i, s in enumerate((-1, 1, -2, 2, -1, 0)):
            self.sample(s, i / 10)
        self.assertEqual(self.timer.lap_no, 0)
        for i, s in enumerate((-15, -5, 1, -1, 2, -2, 3)):
            self.sample(s, 10 + i / 2)
        self.assertEqual(self.timer.lap_no, 1)
        self.assertTrue(self.timer.valid)
        self.assertIsNone(self.timer.last)

    def test_teleport_and_gap_across_start_do_not_start_clock(self):
        for i, (before, after, dt) in enumerate(((-150, 5, 0.2), (-10, 3, 5))):
            self.sample(before, i * 10)
            self.sample(after, i * 10 + dt)
            self.assertIsNone(self.timer.elapsed)

    def test_dropout_never_replaces_a_valid_best_and_recovery_starts_clean(self):
        for s in range(-10, 1501, 10):
            self.sample(s, 1 + s / 10)
        best = self.timer.best
        self.assertIsNotNone(self.timer.delta())
        self.assertIsNone(self.position.update(None, None, 151.1, False))
        self.assertFalse(self.timer.valid)
        self.assertIsNone(self.timer.delta())
        for s in range(1510, 2790, 10):
            self.sample(s, 151 + (s - 1500) / 12)
        self.assertIsNone(self.timer.last.time)
        self.assertIs(self.timer.best, best)
        self.assertAlmostEqual(self.timer.best_sector(0), 46)
        self.assertEqual(self.timer.lap_no, 3)
        self.assertTrue(self.timer.valid)
        self.assertLess(self.timer.delta(), 0)

    def test_another_heat_counts_anew_against_the_best_so_far_until_it_is_reset(self):
        length = LOOP.length_m
        for s in range(-10, round(length) + 11, 10):
            self.sample(s, 1 + s / 10)
        best = self.timer.best
        self.timer.next_heat()
        self.position = PositionTimer(LOOP, self.timer)
        self.assertEqual((self.timer.lap_no, self.timer.laps, self.timer.last, self.timer.elapsed), (0, [], None, None))
        for s in range(-10, 501, 10):
            self.sample(s, 1000 + s / 8)
        self.assertAlmostEqual(self.timer.delta(), 500 / 8 - 500 / 10, places=5)  # From its first lap on.
        for s in range(510, round(length) + 11, 10):
            self.sample(s, 1000 + s / 8)
        self.assertEqual(self.timer.last.number, 1)
        self.assertIs(self.timer.best, best)  # The slower lap takes neither the best nor its line.
        self.assertAlmostEqual(self.timer.best_sector(0), 46)
        for s in range(round(length) + 20, round(2 * length) + 11, 10):
            self.sample(s, 1000 + length / 8 + (s - length) / 12)
        self.assertIs(self.timer.best, self.timer.last)
        self.timer.reset()
        self.assertEqual((self.timer.best, self.timer.best_trace, self.timer.best_sector(0)), (None, [], None))

    def test_invalid_fix_cannot_bridge_start_even_with_coordinates(self):
        self.sample(-12, 0)
        self.assertIsNone(self.position.update(*LOOP.latlon_at(-4), 0.8, False))
        self.sample(2, 1.4)
        self.assertIsNone(self.timer.elapsed)

    def test_gap_departure_or_sustained_reverse_invalidates_current_lap(self):
        for failure in ('gap', 'departure', 'reverse', 'missing longitude'):
            with self.subTest(failure=failure):
                self.setUp()
                for s in range(-10, 41, 5):
                    self.sample(s, 1 + s / 10)
                self.assertIsNotNone(self.timer.elapsed)
                if failure == 'gap':
                    self.sample(45, 9)
                elif failure == 'departure':
                    self.position.update(30.0, 155.0, 5.1, True)  # Its middle.
                elif failure == 'reverse':
                    for i in range(1, 15):
                        self.sample(40 - i, 5 + i / 10)
                else:
                    self.position.update(30.0, None, 5.1, True)
                self.assertFalse(self.timer.valid)
                self.assertIsNone(self.timer.elapsed)


if __name__ == '__main__':
    unittest.main()
