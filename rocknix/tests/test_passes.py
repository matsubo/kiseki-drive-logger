# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pygame

from dm_core import T
from dm_model import Course, load_courses
from dm_timing import project_pass
from drive_mode_ui import DriveModeUI


class PassTests(unittest.TestCase):
    def test_switchback_picks_nearest_leg_without_closing_the_road(self):
        route = Course(dict(id='bend', name='Bend', kind='touge', points=[
            (35, 139), (35, 139.01), (35.00015, 139.01), (35.00015, 139.001),
            (35.002, 139.001), (35.002, 139)]))
        # Both legs are in range, but are separated by more than a kilometre of travel.
        a = project_pass(route, 35.00001, 139.003)
        b = project_pass(route, 35.00014, 139.003)
        self.assertAlmostEqual(a, 274, delta=1)
        self.assertAlmostEqual(b, 1567, delta=2)
        self.assertIsNone(project_pass(route, 35.001, 139))

    def test_bundled_passes_project_both_directions_and_never_wrap(self):
        passes = [c for c in load_courses() if c.kind == 'touge']
        self.assertTrue({'hakone-main', 'izu-link'} <= {c.id for c in passes})
        self.assertTrue(any('秋名' in c.name for c in passes))
        for c in passes:
            with self.subTest(route=c.id):
                self.assertTrue(c.public_road)
                self.assertFalse(c.closed)
                loop = c.id == 'jingu-gaien'  # Its line ends where it began, and says which way round.
                self.assertEqual(c.xy[0] == c.xy[-1], loop)
                self.assertEqual(len(c.endpoints), 1 if loop else 2)
                self.assertTrue(all(c.endpoints))
                for actual, end in zip(c.point_at(c.length_m+5), c.xy[-1]):
                    self.assertAlmostEqual(actual, end)
                for fraction in (0, .3, .8, .999 if loop else 1, .5):
                    s = c.length_m*fraction
                    self.assertAlmostEqual(project_pass(c, *c.latlon_at(s)), s, places=3)


class PassSelectorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(pygame.quit)
        self.config = Path(temp.name)
        self.ui = self.open_selector()

    def open_selector(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.config)
        ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(delattr, ui, 'display')
        self.addCleanup(ui.hub.close)
        self.addCleanup(ui.history.close)
        for button in ('R1', 'R1'):
            ui.act(button)
        self.assertEqual((ui.mode.key, ui.panel.key), ('touge', 'course'))
        return ui

    def test_passenger_can_select_in_motion_and_see_current_fix_without_replacing_circuit(self):
        ui = self.ui
        second = ui.routes('touge')[1]
        timer, log = ui.timer, ui.hub.log
        ui.tm.fix, ui.tm.speed_gnss, ui.tm.speed_obd = '3D', 31, 32
        ui.tm.lat, ui.tm.lon = second.latlon_at(100)
        ui.act('DOWN')
        ui.act('A')
        self.assertIs(ui.course['touge'], second)
        self.assertAlmostEqual(ui.progress['touge'], 100, places=3)
        self.assertIs(ui.timer, timer)
        self.assertIs(ui.hub.log, log)
        self.assertFalse(ui.ghost.loaded)
        ui.act('R2')
        ui.tm.lat, ui.tm.lon = second.latlon_at(300)
        ui._fix(1)
        ui.act('L2')
        self.assertAlmostEqual(ui.progress['touge'], 300, places=3)
        ui.tm.fix = 'NO FIX'
        ui._fix(2)
        self.assertIsNone(ui.progress['touge'])

    def test_winter_closure_is_visible_on_the_route_preview(self):
        ui = self.ui
        ui.hub.log.folder, ui.hub.log.enabled = self.config, True
        for route in ui.routes('touge'):
            if '塩那' in route.name:
                break
            ui.act('DOWN')
        else:
            self.fail('Missing seasonal route 塩那')
        self.assertIn('冬期閉鎖', route.restriction)
        self.assertIn('日中', route.restriction)
        ui.render()
        preview = ui.screen.subsurface((374, 99, 248, 192))
        warning = pygame.mask.from_threshold(preview, T.warn, (1, 1, 1))
        self.assertGreater(warning.count(), 0)

    def test_scroll_to_last_route_and_restore_by_id_after_reordering(self):
        ui = self.ui
        routes = ui.routes('touge')
        ui.tm.speed_obd = 45
        for _ in range(1, len(routes)):
            ui.act('DOWN')
            ui.render()
        ui.act('A')
        self.assertIs(ui.course['touge'], routes[-1])
        with patch('drive_mode_ui.load_courses', return_value=ui.routes('circuit') + [*routes[1:], routes[0]]):
            reopened = self.open_selector()
        self.assertEqual(reopened.course['touge'].id, routes[-1].id)
        self.assertEqual(reopened.routes('touge')[reopened.course_cursor['touge']].id, routes[-1].id)
        self.assertEqual(reopened.timer.course.id, ui.timer.course.id)
