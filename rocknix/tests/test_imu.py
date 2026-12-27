# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from itertools import count
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pygame

from dm_imu import CAPTURE_S, Capture, Leveling
from drive_mode_ui import MODES, SETTINGS, DriveModeUI

# Parked RaceBox on the RG40XX H bench, 2026-12-18: nose down and rolled.
TILTED = (-.29, -.13, .94)


def frame(ax, ay, az, **extra):
    return dict(racebox_connected=True, fix='NO FIX', sats=0, lon_g=ax, lat_g=ay, vert_g=az,
                roll_dps=0., pitch_dps=0., yaw_dps=0., **extra)


class LevelingTests(unittest.TestCase):
    def test_parked_gravity_becomes_straight_down_and_lengths_are_kept(self):
        level = Leveling(TILTED)
        out = level.apply(frame(*TILTED))
        norm = math.dist((0, 0, 0), TILTED)
        self.assertAlmostEqual(out['lon_g'], 0, places=9)
        self.assertAlmostEqual(out['lat_g'], 0, places=9)
        self.assertAlmostEqual(out['vert_g'], norm, places=9)
        braking = frame(TILTED[0] - .5, *TILTED[1:])
        leveled = level.apply(braking)
        self.assertAlmostEqual(math.dist((0, 0, 0), [leveled[k] for k in ('lon_g', 'lat_g', 'vert_g')]),
                               math.dist((0, 0, 0), [braking[k] for k in ('lon_g', 'lat_g', 'vert_g')]))
        self.assertLess(leveled['lon_g'], -.45)
        self.assertEqual(braking['lon_g'], TILTED[0] - .5)

    def test_mounts_that_cannot_be_leveled_are_rejected(self):
        for gravity in ((0, 0, .5), (.8, 0, .6), (0, 0, -1)):
            with self.subTest(gravity=gravity), self.assertRaises(ValueError):
                Leveling(gravity)

    def test_capture_requires_enough_still_samples(self):
        capture = Capture(0)
        for _ in range(9):
            capture.add(frame(*TILTED))
        self.assertRaises(ValueError, capture.result)
        for i in range(20):
            capture.add(frame(TILTED[0] + (.1 if i % 2 else -.1), *TILTED[1:]))
        self.assertRaises(ValueError, capture.result)
        self.assertFalse(capture.done(CAPTURE_S - .01))
        self.assertTrue(capture.done(CAPTURE_S))


class ZeroPanelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(pygame.quit)
        self.ui = self.open()

    def open(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.root)
        ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(delattr, ui, 'display')
        self.addCleanup(ui.history.close)
        settings = len(MODES) - 1
        ui._enter(settings, next(i for i, p in enumerate(MODES[settings].panels) if p.key == 'devices'))
        ui.act('DOWN')  # 接続機器 → G センサーのゼロ点
        return ui

    def feed(self, now, *vector):
        self.ui.hub.emit(frame(*vector))
        with patch('drive_mode_ui.time.monotonic', return_value=now):
            self.ui.update()

    def test_parked_zero_levels_display_persists_and_can_be_cleared(self):
        ui = self.ui
        self.feed(0, *TILTED)
        self.assertAlmostEqual(ui.tm.lon_g, TILTED[0])
        with patch('drive_mode_ui.time.monotonic', return_value=0):
            ui.act('A')
        for i in range(1, 30):
            self.feed(i * CAPTURE_S / 25, *TILTED)
        self.assertIsNone(ui.hub.capture)
        self.assertIsNotNone(ui.hub.leveling)
        self.assertAlmostEqual(ui.tm.lon_g, 0, places=6)
        self.assertAlmostEqual(ui.tm.lat_g, 0, places=6)
        saved = json.loads((self.root / 'settings.json').read_text())
        self.assertEqual(saved['imu']['gravity'], list(TILTED))

        reopened = self.open()
        self.assertEqual(reopened.hub.leveling.gravity, ui.hub.leveling.gravity)
        with patch('drive_mode_ui.time.monotonic', side_effect=count(100)):
            ui.act('X')
            self.assertIsNotNone(ui.hub.leveling)  # Releasing asks first.
            ui.act('Y')
        self.assertIsNone(ui.hub.leveling)
        self.assertNotIn('gravity', json.loads((self.root / 'settings.json').read_text())['imu'])

    def test_g_panel_x_zeroes_when_parked_and_only_clears_peaks_when_moving(self):
        modes = [i for i, m in enumerate(MODES) if any(p.key == 'g' for p in m.panels)]
        self.assertEqual([MODES[i].key for i in modes], ['street', 'circuit', 'touge', 'drag'])
        for mode in modes:
            with self.subTest(mode=MODES[mode].key):
                (self.root / 'settings.json').unlink(missing_ok=True)
                self.ui = ui = self.open()
                ui._enter(mode, next(i for i, p in enumerate(MODES[mode].panels) if p.key == 'g'))
                self.feed(0, *TILTED)
                with patch('drive_mode_ui.time.monotonic', return_value=0):
                    ui.act('X')
                self.assertIsNotNone(ui.hub.capture)
                self.assertIn('測定中', ui.toast[0])
                for i in range(1, 30):
                    self.feed(i * CAPTURE_S / 25, *TILTED)
                self.assertIsNotNone(ui.hub.leveling)
                self.assertAlmostEqual(ui.tm.lon_g, 0, places=6)
                self.assertEqual(ui.toast[0], 'ゼロ点を設定しました')

                gravity = ui.hub.leveling.gravity
                ui.tm.speed_obd = 40.0
                self.assertFalse(ui.can_zero)
                ui.tm.peak_brake = .8
                ui.act('X')
                self.assertIsNone(ui.hub.capture)
                self.assertEqual(ui.hub.leveling.gravity, gravity)
                self.assertEqual(ui.tm.peak_brake, 0)

    def test_at_1_hz_the_g_panel_lap_and_drag_timing_still_get_every_sample(self):
        ui = self.ui
        ui.hub.log.enabled = True
        recorded = ui.hub.log.append = MagicMock()
        for second, key in enumerate(('street', 'circuit', 'drag'), 1):
            with self.subTest(mode=key):
                idx = next(i for i, m in enumerate(MODES) if m.key == key)
                ui.record_hz[key] = 1
                ui._enter(idx, next(i for i, p in enumerate(MODES[idx].panels) if p.key == 'g'))
                self.assertEqual(ui.hub.record_hz, 1)
                recorded.reset_mock()
                with patch.object(ui.position, 'update', wraps=ui.position.update) as lap, \
                        patch.object(ui.drag, 'update', wraps=ui.drag.update) as drag:
                    for i, lat in enumerate((.10, .25, .40, .55)):  # 25 Hz, well inside one recorded second.
                        ui.hub.emit(frame(TILTED[0], lat, TILTED[2], itow_ms=second * 1000 + i * 40))
                        with patch('drive_mode_ui.time.monotonic', return_value=second + i * .04):
                            ui.update()
                        self.assertAlmostEqual(ui.tm.lat_g, lat)
                self.assertEqual(recorded.call_count, 1)
                self.assertEqual(lap.call_count, 4)
                self.assertEqual(drag.call_count, 4 if key == 'drag' else 0)

    def test_zero_needs_a_connected_racebox_and_still_mount(self):
        ui = self.ui
        ui.act('A')
        self.assertIsNone(ui.hub.capture)
        self.feed(0, *TILTED)
        with patch('drive_mode_ui.time.monotonic', return_value=0):
            ui.act('A')
        for i in range(1, 30):
            self.feed(i * CAPTURE_S / 25, TILTED[0] + (.2 if i % 2 else 0), *TILTED[1:])
        self.assertIsNone(ui.hub.leveling)
        self.assertIn('揺れています', ui.zero_message)
