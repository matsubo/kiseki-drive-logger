# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pygame

from dm_core import T, fmt, fmt_laptime
from dm_ghost import _intersect
from dm_model import load_courses
from drive_mode_ui import MODES, DriveModeUI


# Where each facility's own drawing puts the timing line, as a point on the road, and the compass
# heading of a car crossing it. Found on aerial photographs; Motegi publishes the coordinate
# (docs/research/jp-circuits.md).
TIMING_LINES = {
    'tokachi': (42.6306593, 143.2925054, 90), 'tokachi-clubman': (42.6306593, 143.2925054, 90),
    'tsukuba-tc2000': (36.1501515, 139.9195238, 15), 'tsukuba-tc1000': (36.1510009, 139.9248752, 198),
    'motegi': (36.53298, 140.22673, 330), 'sodegaura': (35.3949081, 140.0880627, 33),
    'fuji': (35.3721534, 138.9270393, 51), 'suzuka': (34.8450121, 136.5386132, 143),
    'suzuka-south': (34.84321, 136.5284045, 234), 'okayama': (34.9143039, 134.218981, 0),
    'autopolis': (33.0387155, 130.9732462, 118)}


class CourseDataTests(unittest.TestCase):
    def test_laps_start_where_the_facility_draws_its_timing_line(self):
        courses = {course.id: course for course in load_courses()}
        for key, (lat, lon, heading) in TIMING_LINES.items():
            with self.subTest(course=key):
                course = courses[key]
                (x, y), (x0, y0) = course.local_point(lat, lon), course.xy[0]
                way = math.radians(course.heading_at(0))
                self.assertAlmostEqual((x-x0) * math.sin(way) + (y-y0) * math.cos(way), 0, delta=1)
                self.assertLess(math.hypot(x-x0, y-y0), 3)
                self.assertLess(abs((course.heading_at(0) - heading + 180) % 360 - 180), 10)
                self.assertTrue(course.start_estimated)  # Read off a drawing and a photograph, not surveyed.

    def test_stored_lengths_sectors_and_roads_are_consistent(self):
        stored = json.loads((Path(__file__).parents[1] / 'courses.json').read_text(encoding='utf-8'))['courses']
        overpasses = {}
        for row, course in zip(stored, load_courses()):
            with self.subTest(course=course.id):
                self.assertEqual(row['id'], course.id)
                self.assertAlmostEqual(row['length_m'], course.length_m, delta=.06)
                self.assertTrue(course.sectors_estimated)
                for i, border in enumerate(course.sectors_m, 1):
                    self.assertAlmostEqual(border, course.length_m * i / 3, delta=.1)
                sizes = [b - a for a, b in zip(course.cum, course.cum[1:])]
                self.assertGreater(min(sizes), 1)
                self.assertLess(max(sizes), 55.1)
                line = [(round(lat * 1e7), round(lon * 1e7)) for lat, lon in course.latlon]
                count = len(line)
                overpasses[course.id] = sum(
                    _intersect(line[i], line[(i+1) % count], line[j], line[j+1])
                    for i in range(count) for j in range(i == count-1, i-1))
        self.assertEqual({key for key, met in overpasses.items() if met}, {'suzuka', 'spa-nishiura', 'central'})
        self.assertEqual(max(overpasses.values()), 1)


class CircuitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name)
        self.addCleanup(pygame.quit)
        self.ui = self.open_ui()
        self.ui.act('R1')
        for _ in range(4):
            self.ui.act('R2')
        self.assertEqual((self.ui.mode.key, self.ui.panel.key), ('circuit', 'course'))

    def open_ui(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.config)
        ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(delattr, ui, 'display')
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.hub.close)
        return ui

    def test_passenger_can_select_during_motion_and_restore_by_id_after_reorder(self):
        ui = self.ui
        ui.tm.fix, ui.tm.speed_gnss, ui.tm.speed_obd = '3D', 84, 82
        for key in ('R1', 'DOWN', 'A', 'L1'):  # 峠 opens on its map.
            ui.act(key)
        self.assertEqual(ui.course['touge'].id, 'izu-link')
        initial, log = ui.timer, ui.hub.log
        ui.act('UP')
        last = ui.routes('circuit')[-1]
        self.assertIsNot(last, initial.course)
        self.assertIs(ui.timer, initial)
        self.assertIs(ui.hub.log, log)
        ui.act('A')
        self.assertIsNot(ui.hub.log, log)
        self.assertIs(ui.timer.course, last)
        self.assertIs(ui.hub.log.course, last)
        self.assertEqual(json.loads(ui.config.read_text())['routes'], {'touge': 'izu-link', 'circuit': last.id})
        routes = load_courses()
        with patch('drive_mode_ui.load_courses', return_value=routes[1:] + routes[:1]):
            reopened = self.open_ui()
        self.assertEqual(reopened.timer.course.id, last.id)
        self.assertEqual(reopened.course['touge'].id, 'izu-link')
        self.assertIs(reopened.routes('circuit')[reopened.course_cursor['circuit']], reopened.timer.course)

    def fix(self, course, distance, when, hacc=1):
        ui = self.ui
        lat, lon = course.latlon_at(distance)
        ui.hub.samples.put((when, dict(racebox_connected=True, fix='3D', hacc_m=hacc, lat=lat, lon=lon), None))
        ui.hub.apply(ui.tm, ui.estimator, when, ui._fix)

    def lap(self, when, speed=60, metres=None):
        """From before the line round to it again, or `metres` past it."""
        course = self.ui.timer.course
        for s in range(-21, (int(course.length_m) if metres is None else metres) + 6, 5):
            self.fix(course, s, when + s / speed)

    def test_the_days_best_and_delta_go_on_into_the_next_heat_until_x(self):
        ui, folder = self.ui, self.config / 'card' / 'drive-logs'
        folder.parent.mkdir()
        day = [1_798_000_000.0]
        self.enterContext(patch('drive_mode_ui.destination', return_value=(folder, None)))
        self.enterContext(patch.object(DriveModeUI, 'utc_now', property(lambda ui: day[0])))
        ui.hub.start()
        ui._change_log(0, True)
        self.lap(100)
        best = ui.timer.best
        self.assertIsNotNone(best)
        ui._change_log(0, False)
        self.assertEqual((ui.timer.lap_no, ui.timer.last, ui.timer.best), (0, None, best))
        day[0] += 1200
        ui._change_log(0, True)
        self.lap(5000, 50, 500)
        self.assertGreater(ui.timer.delta(), 0)  # In the first lap of the second heat.
        ui._enter(1, 0)
        ui.act('X')
        self.assertEqual((ui.timer.best, ui.timer.best_trace), (None, []))
        self.lap(6000)
        ui._change_log(0, False)
        self.assertIsNotNone(ui.timer.best)
        day[0] += 86400
        ui._change_log(0, True)
        self.assertIsNone(ui.timer.best)  # Another day.
        self.lap(9000)
        ui._enter(1, 4)
        ui.act('DOWN')
        ui.act('A')
        self.assertIsNone(ui.timer.best)  # Another course.

    def test_the_lap_just_done_is_the_largest_for_5_seconds_and_then_delta(self):
        ui, clock = self.ui, [500.0]
        self.enterContext(patch('drive_mode_ui.time.monotonic', lambda: clock[0]))
        ui._enter(1, 0)

        def sizes():
            """{number: its height} as drawn, the largest first."""
            with patch.object(ui.display.face, 'number', wraps=ui.display.face.number) as number:
                ui.render()
            drawn = {str(call.args[0]): call.args[3] for call in number.call_args_list}
            return dict(sorted(drawn.items(), key=lambda item: -item[1]))

        self.lap(100, 60)
        first = ui.timer.last.time
        self.assertEqual(list(sizes().items())[0], (fmt_laptime(first), 87))
        self.assertIsNone(ui.timer.gap)  # Nothing to compare the first one with.
        clock[0] += 5.1
        self.assertEqual(list(sizes().values())[0], 87)
        self.assertNotIn(fmt_laptime(first), sizes())
        for speed, now in ((50, 1000), (70, 2000)):
            ui._next_heat()
            self.lap(now, speed)
            gap = ui.timer.last.time - first
            self.assertAlmostEqual(ui.timer.gap, gap)  # A new best, too, against the one before it.
            (one, one_size), (two, two_size), *_ = sizes().items()
            self.assertEqual((one, two), (fmt_laptime(ui.timer.last.time), f'{gap:+.2f}'))
            self.assertGreaterEqual(two_size, 50)
            clock[0] += 5.1
            (one, one_size), *rest = sizes().items()
            self.assertEqual((one, one_size), (fmt(ui.timer.delta(), '+.2f'), 87))
            self.assertLess(dict(rest)[fmt_laptime(ui.timer.elapsed)], 50)
            clock[0] += 100

    def test_the_edges_are_the_shift_light_on_the_lap_timer_and_the_gear(self):
        ui = self.ui
        ui.warn = {'oil': 140, 'coolant': 120}
        ui.hub.log.folder = self.config  # No band, no flash.

        def lit(mode, panel, rpm):
            ui._enter(mode, [p.key for p in MODES[mode].panels].index(panel))
            ui.tm.rpm = rpm
            ui.render()
            edges = {ui.screen.get_at((x, y))[:3] for x in (1, 8, 631, 638) for y in (60, 240, 420)}
            self.assertEqual(len(edges), 1)
            return edges == {T.crit}

        at = ui.setup.shift_rpm
        for mode, panel, rpm, light in ((1, 'lap', at - 1, False), (1, 'lap', at - .5, True), (1, 'gear', at + 300, True),
                                        (1, 'gear', None, False), (1, 'g', at + 300, False), (0, 'gear', at + 300, False)):
            with self.subTest(mode=mode, panel=panel, rpm=rpm):
                self.assertEqual(lit(mode, panel, rpm), light)

    def test_the_edges_do_not_flicker_at_the_limit(self):
        ui = self.ui
        ui.hub.log.folder = self.config
        at = ui.setup.shift_rpm

        def lit(rpm, panel=0):
            ui._enter(1, panel)
            ui.tm.rpm = rpm
            ui.render()
            return ui.screen.get_at((1, 240))[:3] == T.crit

        for rpm, light in ((at - 50, False), (at, True), (at - 20, True), (at + 10, True), (at - 99, True), (at - 100, False),
                           (at - 50, False), (at, True), (None, False), (at - 50, False)):
            with self.subTest(rpm=rpm):
                self.assertEqual(lit(rpm), light)
        self.assertTrue(lit(at))
        self.assertTrue(lit(at - 50, 1))  # The same light on the gear.
        self.assertFalse(lit(at - 50, 2))
        self.assertFalse(lit(at - 50, 0))  # It was out in between.

    def test_a_lap_that_does_not_count_is_not_shown_large(self):
        ui = self.ui
        ui._enter(1, 0)
        course = ui.timer.course
        for s in range(-21, int(course.length_m) + 6, 5):
            self.fix(course, s, 100 + s / 60, 9 if 500 < s < 520 else 1)
        self.assertIsNone(ui.timer.last.time)
        with patch.object(ui.display.face, 'number', wraps=ui.display.face.number) as number:
            ui.render()
        self.assertEqual([call.args[0] for call in number.call_args_list if call.args[3] == 87], ['--'])

    def test_missing_or_low_accuracy_cannot_bridge_timing_line(self):
        ui = self.ui
        for i, hacc in enumerate((None, 2.6)):
            with self.subTest(hacc=hacc):
                for j, distance in enumerate((-12, -2, 8)):
                    self.fix(ui.timer.course, distance, i * 5 + j, hacc if j == 1 else 1)
                self.assertIsNone(ui.timer.elapsed)

    def test_receiver_speed_disagrees_with_a_jump_over_the_line(self):
        ui = self.ui
        ui.tm.speed_gnss = 2
        self.fix(ui.timer.course, -10, 1)
        self.fix(ui.timer.course, 2, 1.4)
        self.assertIsNone(ui.timer.elapsed)

    def test_native_replay_start_splits_and_finish_on_each_selected_course(self):
        ui = self.ui
        circuits = ui.routes('circuit')
        self.assertFalse(any(c.public_road for c in circuits))
        for course in circuits:
            with self.subTest(course=course.id):
                ui.act('A')
                self.assertIs(ui.timer.course, course)
                speed = 60
                for s in range(17, -22, -5):
                    self.fix(course, s, (17-s)/speed)
                self.assertIsNone(ui.timer.elapsed)
                for s in range(-21, int(course.length_m)+6, 5):
                    self.fix(course, s, 10 + s/speed)
                self.assertEqual(ui.timer.lap_no, 2)
                lap = ui.timer.last
                self.assertAlmostEqual(lap.time, course.length_m/speed, places=5)
                first, second = course.sectors_m
                self.assertEqual(len(lap.sectors), 3)
                for seconds, metres in zip(lap.sectors, (first, second-first, course.length_m-second)):
                    self.assertAlmostEqual(seconds, metres/speed, places=5)
                ui.act('DOWN')
