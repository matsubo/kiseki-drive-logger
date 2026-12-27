# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The left menu's destinations: four driving modes, then 走行履歴, 衛星状態 and 設定 on their own."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pygame as pg

from dm_core import T
from dm_stats import Found, Run
from drive_mode_ui import DRIVES, GNSS, HISTORY, MODES, SETTINGS, DriveModeUI
from layout import Texts, opened


RUNS = ('racebox-20261220-165734-aa11bb22', 'racebox-20261223-083012-1a2b3c4d')


class Buttons(unittest.TestCase):
    """The app on a card with two saved runs, driven with buttons only."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ui = self.open()
        self.logs = self.root / 'logs'
        self.logs.mkdir()
        for stem in RUNS:
            (self.logs / f'{stem}.csv').write_text('x')
            (self.logs / f'{stem}.closed').write_text('0' * 32)
        log = self.ui.hub.log
        log.folder, log.enabled = self.logs, False
        self.ui.history.folder = self.logs

    def open(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.root)
        opened(self, ui)
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.web.close)
        return ui

    @property
    def at(self):
        return self.ui.mode.key, self.ui.panel.key

    def press(self, *buttons):
        for button in buttons:
            self.ui.act(button)

    def go(self, mode, panel=None):
        """From the menu with buttons only, to a destination and one of a driving mode's panels."""
        ui = self.ui
        if not ui.menu_open:
            ui.act('SELECT')
        self.assertTrue(ui.menu_open)
        while MODES[ui.menu_cursor].key != mode:
            ui.act('DOWN')
        if panel is not None:
            ui.act('RIGHT')
            while MODES[ui.menu_cursor].panels[ui.menu_panel].key != panel:
                ui.act('DOWN')
        ui.act('A')

    def drawn(self):
        with Texts() as texts:
            self.ui.render()
            return [string for string, *_ in texts.boxes]


class NavigationTests(Buttons):
    def test_the_menu_lists_driving_modes_with_instruments_only_then_three_places(self):
        self.assertEqual([m.label for m in MODES],
                         ['ストリート', 'サーキット', '峠', 'ドラッグ', '走行履歴', '衛星状態', '設定'])
        self.assertEqual([m.key for m in DRIVES], ['street', 'circuit', 'touge', 'drag'])
        for mode in DRIVES:
            self.assertFalse({'history', 'gnss', 'record', 'devices', 'web'} & {p.key for p in mode.panels})
        self.assertEqual(DRIVES[2].panels[0].key, 'course')  # 峠 opens on its map.
        self.assertEqual([p.key for p in MODES[-1].panels], ['record', 'devices', 'web', 'vehicle', 'info'])

    def test_a_place_has_no_panels_to_choose_and_says_what_is_there(self):
        ui = self.ui
        ui.act('SELECT')
        for key, words in (('history', '2 件'), ('gnss', 'NO FIX'), ('settings', '接続機器')):
            while MODES[ui.menu_cursor].key != key:
                ui.act('DOWN')
            with self.subTest(key):
                for button in ('RIGHT', 'R2', 'L2'):
                    ui.act(button)
                    self.assertIsNone(ui.menu_panel)
                self.assertIn(words, ' '.join(self.drawn()))
        self.assertTrue(ui.menu_open)

    def test_the_menu_shows_how_many_runs_there_are_and_the_newest(self):
        ui = self.ui
        ui.act('SELECT')
        ui.menu_cursor = [m.key for m in MODES].index('history')
        self.assertIn('2 件   /   最新  12/23  08:30', self.drawn())
        with patch('drive_mode_ui.count_runs') as count:
            self.drawn()
            count.assert_not_called()  # The card is read once for each opening, not every frame.
        ui.act('SELECT')
        for stem in RUNS:
            (self.logs / f'{stem}.csv').unlink()
        ui.act('SELECT')
        ui.menu_cursor = [m.key for m in MODES].index('history')
        self.assertIn('0 件', self.drawn())

    def test_b_returns_to_the_screen_a_place_was_opened_from_with_its_panel(self):
        for mode, panel in (('street', 'boost'), ('circuit', 'ghost'), ('touge', 'g'), ('drag', 'drag')):
            for place in ('history', 'gnss', 'settings'):
                with self.subTest(mode=mode, place=place):
                    self.go(mode, panel)
                    self.go(place)
                    self.assertEqual(self.at[0], place)
                    self.press('B')
                    self.assertEqual(self.at, (mode, panel))
        self.go('circuit', 'lap')
        self.press('A')
        self.assertEqual(self.at, ('history', 'history'))
        self.press('B')
        self.assertEqual(self.at, ('circuit', 'lap'))
        self.go('circuit', 'ghost')
        self.press('A')  # Web 取込
        self.assertEqual((*self.at, self.ui.web.items[self.ui.web.cursor]), ('settings', 'web', 'ghost'))
        self.press('B')
        self.assertEqual(self.at, ('circuit', 'ghost'))

    def test_a_place_opened_from_a_place_goes_back_one_at_a_time_and_never_round_in_circles(self):
        self.go('drag', 'g')
        self.go('gnss')
        self.press('Y')
        self.assertEqual(self.at[0], 'settings')
        self.press('B')
        self.assertEqual(self.at[0], 'gnss')
        self.press('Y')
        self.go('gnss')  # 衛星状態 again, from the settings opened over it.
        self.press('B')
        self.assertEqual(self.at, ('drag', 'g'))
        self.go('history')
        self.go('settings')
        self.press('Y')
        self.assertEqual(self.at[0], 'history')
        self.press('B')
        self.assertEqual(self.at, ('drag', 'g'))

    def test_l1_r1_move_between_the_four_driving_modes_and_do_nothing_in_a_place(self):
        ui = self.ui
        seen = [ui.mode.key]
        for _ in range(6):
            ui.act('R1')
            seen.append(ui.mode.key)
        self.assertEqual(seen, ['street', 'circuit', 'touge', 'drag', 'drag', 'drag', 'drag'])
        for place in ('history', 'gnss', 'settings'):
            self.go(place)
            before = self.at
            for button in ('L1', 'R1'):
                ui.act(button)
                self.assertEqual(self.at, before)
            if place != 'settings':  # L2 and R2 move between its groups, and 走行履歴's list and statistics.
                for button in ('LEFT', 'RIGHT') + (('L2', 'R2') if place == 'gnss' else ()):
                    ui.act(button)
                    self.assertEqual(self.at, before)
            ui.act('B')
        ui.act('SELECT')
        ui.act('DOWN')  # 走行履歴 highlighted: L1 opens the driving mode above it, R1 has none below.
        ui.act('R1')
        self.assertTrue(ui.menu_open)
        ui.act('L1')
        self.assertEqual((ui.menu_open, ui.mode.key), (False, 'drag'))

    def test_sending_a_run_opens_inside_the_history_and_b_or_y_returns_to_that_run(self):
        ui = self.ui
        self.go('circuit', 'g')
        self.go('history')
        self.press('DOWN', 'A')  # The older run's detail.
        path = ui.history.selected.path
        self.assertEqual(path.stem, RUNS[0])
        for back in ('B', 'Y'):
            self.press('Y')
            self.assertEqual((*self.at, ui.web.session), ('history', 'web', path))
            for button in ('L1', 'R1', 'L2', 'R2', 'LEFT', 'RIGHT'):
                ui.act(button)
            self.assertEqual((*self.at, ui.web.session), ('history', 'web', path))
            self.press(back)
            self.assertEqual((*self.at, ui.history.view, ui.history.selected.path), ('history', 'history', 'detail', path))
        self.press('B', 'B')
        self.assertEqual(self.at, ('circuit', 'g'))
        self.assertIsNone(ui.web_session)

    def test_settings_open_with_y_from_anywhere_and_no_shoulder_leads_there(self):
        ui = self.ui
        for mode in DRIVES:
            self.go(mode.key)
            self.press('Y')
            self.assertEqual(self.at[0], 'settings')
            self.press('R2')
            self.assertEqual(self.at[0], 'settings')
            self.press('L2', 'Y')
            self.assertEqual(ui.mode, mode)

    def test_a_place_that_keeps_failing_gives_way_to_the_driving_panels(self):
        ui = self.ui
        self.go('circuit', 'gear')
        self.go('gnss')
        with patch('drive_mode_ui.time.monotonic', return_value=100.0):
            ui._retry = 99.5, 1  # Y on the minimal screen half a second ago, and it failed again.
            self.assertTrue(ui._next_panel())
        self.assertEqual(self.at, ('circuit', 'gear'))


class RunListTests(Buttons):
    """What a row of 走行履歴 says of a run."""

    def add(self, stem, *figures, laps=''):
        path = self.logs / f'{stem}.csv'
        path.write_text('x')
        path.with_suffix('.closed').write_text('0' * 32)
        if laps:
            path.with_suffix('.laps.csv').write_text('lap,time_s,sector_1_s\n' + laps)
        return path, Run(0, *figures)

    def publish(self, *runs):
        self.ui.stats.collector.found = Found(runs)

    def test_a_run_without_laps_says_how_far_and_how_long(self):
        self.publish(self.add('racebox-20261224-101500-aa11bb22', 4_200_000, 42_310, 3_900_000, 88.0),
                     self.add('racebox-20261224-091500-aa11bb22', 1_300_000, 18_320, 1_200_000, 150.0, laps='1,84.47,84.47\n'),
                     self.add('racebox-20261224-081500-aa11bb22', 600_000, 9_000, 590_000, 90.0, laps='1,,\n'))
        self.go('history')
        drawn = self.drawn()
        for text in ('42.3 km・1時間10分', '1:24.47', '9.00 km・10分'):  # No lap of the last one counts.
            self.assertIn(text, drawn)
        self.assertFalse(any('-:--' in text or ' MB' in text or ' B' in text or 'CSV' in text or '88' in text for text in drawn), drawn)
        self.press('A')
        drawn = self.drawn()
        self.assertTrue(any('CSV' in text and '33 B' in text for text in drawn), drawn)
        self.press('B')
        self.ui.units['speed'] = 'mph'
        self.assertIn('26.3 mi・1時間10分', self.drawn())

    def test_what_is_not_known_yet_or_never_will_be(self):
        self.publish(self.add('racebox-20261224-101500-aa11bb22', 45_000),
                     (self.add('racebox-20261224-091500-aa11bb22')[0], Run(0, pending=True)),
                     self.add('racebox-20261224-081500-aa11bb22'))
        self.go('history')
        drawn = self.drawn()
        self.assertIn('45秒', drawn)
        self.assertEqual((drawn.count('集計中'), drawn.count('--')), (1, 2))  # One is in no statistics.

    def test_hundreds_of_runs_scroll_without_a_look_at_the_card(self):
        runs = [self.add(f'racebox-2026{month:02}{day:02}-101500-aa11bb22', 4_200_000, 42_310, 3_900_000, 88.0)
                for month in range(1, 13) for day in range(1, 29)]
        self.publish(*runs)
        self.ui.stats.collector._wake.clear()
        self.go('history')
        self.assertTrue(self.ui.stats.collector._wake.is_set())  # The cards are read again, on its own thread.
        self.ui.render()
        with patch('os.open', side_effect=AssertionError), patch('os.stat', side_effect=AssertionError):
            for _ in range(20):
                self.press('DOWN')
                self.assertGreater(self.drawn().count('42.3 km・1時間10分'), 1)


class LastDriveTests(Buttons):
    """N5: rate, camera alerts and drag timing follow the last driving mode, whatever screen is open."""

    def places(self):
        """Each screen over the driving mode, entered with buttons; back on the driving mode after each."""
        ui = self.ui
        for name, enter in (('history', lambda: self.go('history')), ('gnss', lambda: self.go('gnss')),
                            ('settings', lambda: self.press('Y')),
                            ('settings web', lambda: ui._web()),
                            ('send', lambda: (self.go('history'), self.press('A', 'Y')))):
            enter()
            with self.subTest(name):
                yield name
            while ui.mode not in DRIVES:
                ui.act('B')

    def fix(self, when=1):
        self.ui._fix(when)

    def test_camera_sound_goes_on_in_every_place_and_only_from_street(self):
        ui = self.ui
        tm = ui.tm
        tm.racebox_connected, tm.fix, tm.speed_gnss = True, '3D', 42
        tm.lat, tm.lon, tm.heading = 35, 139, 0
        with patch.object(ui.cameras, 'update', return_value=(30, 60, False, 0)) as update:
            for name in self.places():
                update.reset_mock()
                self.fix()
                update.assert_called_once()
                self.assertEqual(ui.camera_warning, (30, 60, None))
                with patch.object(ui.speaker, 'play') as play:
                    ui.beeps.__init__()
                    ui.render()
                self.assertIn(('tone',), [c.args for c in play.call_args_list], name)
            self.go('circuit')
            for name in self.places():
                update.reset_mock()
                self.fix()
                update.assert_not_called()
                self.assertIsNone(ui.camera_warning)

    def test_settings_and_sending_play_the_alert_without_covering_or_flashing_the_screen(self):
        ui = self.ui
        tm = ui.tm
        tm.racebox_connected, tm.fix, tm.speed_gnss = True, '3D', 75  # Over the limit: the strongest effect.
        full = {'gnss': True, 'history': True, 'settings': False, 'settings web': False, 'send': False}
        self.enterContext(patch('dm_display._inverted', return_value=False))
        for i, name in enumerate(self.places()):
            shots = []
            for camera in (None, (30, 60, False, 0)):
                ui.camera = camera
                ui.toast = ('', 0)
                with patch('dm_display.time.monotonic', return_value=1000 + 10 * i), \
                        patch('dm_web_display.monotonic', return_value=1000 + 10 * i):
                    ui.render()
                shots.append(pg.image.tobytes(ui.screen, 'RGB'))
            self.assertEqual(shots[0] != shots[1], full[name], name)
            ui.camera = None

    def test_drag_timing_goes_on_in_every_place_and_restarts_only_from_another_driving_mode(self):
        ui = self.ui
        self.go('drag')
        run = ui.drag.run = object()
        with patch.object(ui.drag, 'update') as update, patch.object(ui.drag, 'reset') as reset:
            for _ in self.places():
                update.reset_mock()
                self.fix()
                update.assert_called_once()
            reset.assert_not_called()
            self.assertIs(ui.drag.run, run)
            self.go('street')
            update.reset_mock()
            self.fix()
            update.assert_not_called()
            self.go('settings')
            self.go('drag')
            reset.assert_called_once_with()
        ui.drag.run = None

    def test_the_recording_rate_and_mode_hint_stay_with_the_last_driving_mode(self):
        ui = self.ui
        ui.record_hz.update(street=1, touge=10)
        self.go('touge')
        for _ in self.places():
            ui.update()
            self.assertEqual((ui.hub.record_hz, ui.hub.log.hint[0]), (10, 'touge'))
        self.go('street')
        self.assertEqual(ui.hub.record_hz, 1)

    def test_the_place_on_a_pass_is_current_the_moment_its_map_is_back(self):
        ui = self.ui
        self.go('touge', 'course')
        pass_ = ui.course['touge']
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        for _, metres in zip(self.places(), (100, 300, 500, 700, 900)):
            ui.tm.lat, ui.tm.lon = pass_.latlon_at(metres)
            self.fix()
            while ui.mode not in DRIVES:
                ui.act('B')
            self.assertAlmostEqual(ui.progress['touge'], metres, delta=5)


class PageDotTests(Buttons):
    """N7: the panels of the driving mode as dots on the footer's line, the shown one larger."""

    def dots(self):
        """[(colour, large)] of the dots on the line under the panel, left to right."""
        s, found = self.ui.screen, []
        for x in range(320 - 5 * 20, 320 + 5 * 20 + 1, 10):
            color = s.get_at((x, 433))[:3]
            if color not in (T.line, T.bg) and s.get_at((x + 9, 433))[:3] != color:
                found.append((x, color, s.get_at((x, 428))[:3] == color))
        return found

    def test_every_driving_panel_shows_which_one_it_is(self):
        ui = self.ui
        ui.toast = ('', 0)
        for m, mode in enumerate(DRIVES):
            count = len(mode.panels)
            for p, panel in enumerate(mode.panels):
                ui._enter(m, p)
                ui.render()
                left = 320 - (count - 1) * 10
                with self.subTest(mode=mode.key, panel=panel.key):
                    self.assertEqual(self.dots(), [
                        (left + 20 * i, tuple(mode.color) if i == p else T.dim, i == p) for i in range(count)])

    def test_the_dots_stay_with_a_message_the_peaks_and_a_band(self):
        ui = self.ui
        ui._enter(0, 0)
        ui.toast = ('', 0)
        ui.render()
        dots = self.dots()
        ui.say('ピークをクリア')
        ui.render()
        self.assertEqual(self.dots(), dots)
        ui.toast = ('', 0)
        ui.act('A')
        self.assertTrue(ui.show_max)
        ui.render()
        self.assertEqual(self.dots(), dots)
        ui.hub.log.enabled = False  # 記録していません: the amber band under the line.
        ui.render()
        self.assertEqual(self.dots(), dots)

    def test_no_dots_in_the_menu_the_places_or_a_question(self):
        ui = self.ui
        for name, enter in (('menu', lambda: ui.act('SELECT')), ('history', lambda: ui._enter(HISTORY)),
                            ('gnss', lambda: ui._enter(GNSS)), ('settings', lambda: ui._enter(SETTINGS)),
                            ('web', ui._web), ('quit', lambda: (ui._enter(0), ui.act('START')))):
            enter()
            ui.toast = ('', 0)
            ui.render()
            with self.subTest(name):
                self.assertEqual(self.dots(), [])
        ui.quitting = None

    def test_the_page_number_is_gone(self):
        for m, mode in enumerate(MODES):
            for p in range(len(mode.panels)):
                self.ui._enter(m, p)
                self.assertFalse([s for s in self.drawn() if s == f'{p + 1} / {len(mode.panels)}'], mode.key)


class SettingsTabTests(Buttons):
    """N6: the groups of 設定 as tabs in place of the title, KISEKI Web's first screen included."""

    LABELS = ['記録', '接続機器', 'KISEKI Web', '車両・表示', '情報']

    def tab_row(self):
        with Texts() as texts:
            self.ui.render()
            return [string for string, box, _ in texts.boxes if 50 <= box.centery <= 84]

    def test_each_group_shows_the_five_tabs_with_its_own_lit(self):
        ui = self.ui
        ui.act('Y')
        for _ in range(5):
            ui.act('L2')
        for i, label in enumerate(self.LABELS):
            with self.subTest(label):
                self.assertEqual(self.tab_row(), self.LABELS)
                lit = [tuple(ui.screen.get_at((30 + 121 * k, 56))[:3]) == T.warn for k in range(5)]
                self.assertEqual(lit, [k == i for k in range(5)])
            ui.act('R2')

    def test_a_screen_inside_kiseki_web_and_a_runs_sending_keep_their_own_title(self):
        ui = self.ui
        ui._web()
        ui.web.select('code')
        ui.act('A')
        self.assertTrue(ui.web.entering)
        self.assertNotIn('接続機器', self.tab_row())
        self.assertIn('ロックコードを決める', self.tab_row())
        self.press('B')
        self.go('history')
        self.press('A', 'Y')
        self.assertEqual(self.at, ('history', 'web'))
        self.assertIn('Web 連携・送信', self.tab_row())
        self.assertNotIn('接続機器', self.tab_row())


class OldSettingsTests(Buttons):
    def test_settings_from_0_7_11_open_as_they_were(self):
        saved = {'storage': 'TF1', 'units': {'speed': 'mph', 'temp': '°F', 'pressure': 'psi'},
                 'warnings': {'oil': 120, 'coolant': 100}, 'camera_flash': False, 'camera_sound': False,
                 'gear': {'tire': '205/45R17', 'calib': 1.01, 'tolerance': .05, 'min_speed_kmh': 6,
                          'shift_rpm': 5800, 'redline_rpm': 6400},
                 'routes': {'circuit': 'tsukuba-tc1000'}, 'web_auto': 'off',
                 'record_hz': {'street': 10, 'circuit': 25, 'touge': 5, 'drag': 25},
                 'imu': {'gravity': [.02, -.01, 1.0]}}
        self.ui.config.write_text(json.dumps(saved))
        ui = self.open()
        self.assertEqual((ui.storage_index, ui.units, ui.warn), (1, saved['units'], saved['warnings']))
        self.assertEqual((ui.camera_flash, ui.camera_sound, ui.setup.tire), (False, False, '205/45R17'))
        self.assertEqual((ui.record_hz, ui.course['circuit'].id), (saved['record_hz'], 'tsukuba-tc1000'))
        self.assertEqual(ui.hub.leveling.gravity, (.02, -.01, 1.0))
        self.assertEqual((ui.mode.key, ui.panel.key), ('street', 'dash'))
        self.assertEqual(ui.toast[0], 'Y で接続機器を登録')


class HeaderColorTests(Buttons):
    def test_each_place_has_its_own_colour(self):
        self.assertEqual([m.color for m in MODES[len(DRIVES):]], [T.best, T.ok, T.warn])
        for mode in MODES:
            self.go(mode.key)
            self.ui.render()
            self.assertEqual(self.ui.screen.get_at((4, 4))[:3], tuple(mode.color))


if __name__ == '__main__':
    unittest.main()
