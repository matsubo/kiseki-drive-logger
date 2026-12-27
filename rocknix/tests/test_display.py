# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Headless rendering through the same controller and telemetry model as the handheld."""
from collections import Counter
import os
import random
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pygame as pg

from drive_mode_ui import GNSS, HISTORY, SETTINGS, DriveModeUI, MODES
from dm_cameras import STROBE_AREA
from dm_coach import COVERAGE, goal_lines, review
from dm_core import T, Icon, mix
from dm_display import _BAND_Y, _TINT, _inverted
from dm_recording import COLUMNS, _elapsed
from dm_version import NOTES
from dm_sessions import Session
from layout import japanese, opened
from glt.ui_sdl import ACCENTS, AMBER, BAD, BLUE, INK, LIME, PAPER, Instruments


setUpModule = japanese
# Center of the record indicator: the top right corner of every screen.
RECORD = (614, 22)
VIOLET = ACCENTS['HISTORY']
INVERSE = lambda rgb: tuple(255 - c for c in rgb)
DIM = mix(T.crit, T.bg, .35)  # A camera band (and border) in the strobe's dark half.
# Words the glossary of KISEKI Web avoids (or 送信 replaces), on any screen.
AVOIDED = ('セッション', 'SESSION', '走行枠', '1 枠', 'IMU', '転送')


class DisplayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root)
        self.ui.notice = None  # The words at the start are test_open's.
        opened(self, self.ui)
        self.addCleanup(self.ui.history.close)
        self.flash = self.enterContext(patch('dm_display._inverted', return_value=False))
        self.ui.toast = ('', 0)
        self.log = self.ui.hub.log
        self.log.folder = self.root
        self.log.enabled = True

    def draw(self):
        self.ui.render()

    def pixels(self, rect):
        return pg.image.tobytes(self.ui.screen.subsurface(rect), 'RGB')

    def supply(self, name, capacity, kind='Battery', status='Discharging'):
        path = self.root / name
        path.mkdir()
        (path / 'type').write_text(kind + '\n')
        (path / 'capacity').write_text(str(capacity) + '\n')
        (path / 'status').write_text(status + '\n')
        return path

    def test_battery_has_one_proportional_fill_and_no_label(self):
        path = self.supply('battery', 100)
        self.log.enabled = False  # Else the recording's time is beside it.
        with patch('dm_power.POWER_SUPPLY', self.root), patch('dm_display.time') as clock:
            for i, pct in enumerate((0, 1, 10, 11, 20, 21, 50, 56, 99, 100)):
                with self.subTest(pct=pct):
                    (path / 'capacity').write_text(f'{pct}\n')
                    clock.monotonic.return_value = i * 10
                    self.draw()
                    color = T.crit if pct <= 10 else T.warn if pct <= 20 else T.accent
                    row = [self.ui.screen.get_at((x, 22))[:3] for x in range(576, 593)]
                    # Allow one antialiased edge pixel, but no internal divisions.
                    width = 17 * pct / 100
                    for x, pixel in enumerate(row):
                        if x + 1 <= width:
                            self.assertEqual(pixel, color)
                        elif x >= width:
                            self.assertEqual(pixel, T.bg)
                    if pct:
                        self.assertNotEqual(row[0], T.bg)
                    if pct < 100:
                        self.assertNotEqual(row[-1], color)
                    # Half the 0.5.0 size, and no label on either side; the storage light stands apart from it.
                    self.assertEqual(self.pixels((574, 5, 26, 10)), bytes(T.bg) * (26*10))
                    self.assertEqual(self.pixels((574, 29, 26, 10)), bytes(T.bg) * (26*10))
                    self.assertEqual(self.pixels((530, 5, 17, 33)), bytes(T.bg) * (17*33))
                    self.assertEqual(self.pixels((569, 5, 4, 33)), bytes(T.bg) * (4*33))
                    self.assertEqual(self.pixels((598, 5, 7, 33)), bytes(T.bg) * (7*33))

    def test_charging_bolt_overlays_fill_and_is_shared_by_web(self):
        path = self.supply('battery', 0)
        with patch('dm_power.POWER_SUPPLY', self.root), patch('dm_display.time') as clock:
            for i, pct in enumerate((0, 7, 50, 100)):
                with self.subTest(pct=pct):
                    (path / 'capacity').write_text(str(pct))
                    (path / 'status').write_text('Discharging')
                    clock.monotonic.return_value = 20*i
                    self.draw()
                    bolt = (580, 16, 9, 12)
                    self.assertNotIn(bytes(T.text), self.pixels(bolt))
                    left, right = (290, 5, 280, 33), (600, 5, 40, 33)
                    sensors, recorder = self.pixels(left), self.pixels(right)
                    (path / 'status').write_text('Charging')
                    clock.monotonic.return_value += 10
                    self.draw()
                    self.assertIn(bytes(T.text), self.pixels(bolt))
                    self.assertEqual(self.pixels(left), sensors)
                    self.assertEqual(self.pixels(right), recorder)
            full = self.pixels((574, 16, 23, 12))
            self.ui._web()
            self.draw()
            self.assertEqual(self.pixels((574, 16, 23, 12)), full)

    def test_battery_cache_refreshes_charging_and_drops_invalid_or_missing_data(self):
        self.supply('axp20x-usb', 100, 'USB', 'Charging')
        peripheral = self.supply('headphones', 75)
        (peripheral / 'scope').write_text('Device\n')
        with patch('dm_power.POWER_SUPPLY', self.root), patch('dm_display.time') as clock:
            def read_at(now):
                clock.monotonic.return_value = now
                self.draw()
                return self.pixels((570, 5, 30, 33))

            absent = read_at(0)
            path = self.supply('battery', 91, status='Charging')
            self.assertTrue(absent == read_at(9.99))
            charging = read_at(10)
            self.assertTrue(charging != absent)
            (path / 'status').write_text('Not charging\n')
            self.assertTrue(charging == read_at(19.99))
            self.assertTrue(charging != read_at(20))
            for i, bad in enumerate(('-1', '101', 'nan', '4.1', '', '9_0', '0%'), 3):
                (path / 'capacity').write_text(bad)
                self.assertTrue(absent == read_at(10*i))
            (path / 'capacity').write_text('0')
            self.assertTrue(absent != read_at(100))
            (path / 'capacity').unlink()
            self.assertTrue(absent == read_at(110))
            path.rename(self.root / 'removed')
            self.supply('BAT0', 47)
            self.assertTrue(absent != read_at(120))

    def assert_number(self, value, x, y, height, color=PAPER):
        # Compare only the readout against an independent KISEKI digit strip.
        # A correctly coloured label around a blank gauge must not pass.
        width = round(len(value) * height * .72) + 4
        strip = pg.Surface((width, height))
        strip.fill(INK)
        Instruments(strip).number(value, width // 2, height // 2, height, color)
        actual = self.pixels((x - width // 2, y - height // 2, width, height))
        self.assertTrue(actual == pg.image.tobytes(strip, 'RGB'), f'expected {value} at {x},{y}')

    def test_a_one_takes_a_narrow_cell_so_118_reads_as_one_number(self):
        # A 1 lights only its two right-hand segments: in a full cell, 118 read 「1 18」.
        surface = pg.Surface((640, 100))
        face = Instruments(surface)
        ink = pg.Color(INK)

        def spans(value):
            """Inked column runs of `value` centred at x 320, 80 px high."""
            surface.fill(ink)
            face.number(value, 320, 50, 80)
            columns = [x for x in range(640) if any(surface.get_at((x, y)) != ink for y in range(10, 91, 2))]
            runs = []
            for x in columns:
                if runs and x == runs[-1][1] + 1:
                    runs[-1][1] = x
                else:
                    runs.append([x, x])
            return runs

        for value in ('118', '61', '0:41.20', '111'):
            with self.subTest(value):
                runs = spans(value)
                gaps = [b[0] - a[1] for a, b in zip(runs, runs[1:])]
                self.assertLessEqual(max(gaps), .2 * 80, gaps)
        # The number keeps its right edge as its figures change: 118 → 128 does not shift sideways.
        self.assertEqual(spans('118')[-1][1], spans('128')[-1][1])
        self.assertLess(spans('118')[-1][1] - spans('118')[0][0], spans('128')[-1][1] - spans('128')[0][0])

    def test_a_number_looks_the_same_wherever_it_is_centred(self):
        # Halves round up, not to even: a 1's shift must not move by a pixel with the centre's parity.
        surface = pg.Surface((200, 40))
        face = Instruments(surface)

        def strip(x):
            surface.fill(INK)
            face.number('116', x, 20, 34)
            return pg.image.tobytes(surface.subsurface((x - 60, 0, 120, 40)), 'RGB')

        self.assertTrue(strip(100) == strip(101))

    def test_tachometer_bar_fills_its_last_segment_in_proportion(self):
        # 125 rpm segments: the bar must move within one, not jump a whole segment at its start.
        surface = pg.Surface((640, 120))
        face = Instruments(surface)

        def lit(rpm):
            surface.fill(INK)
            face.revs(rpm, 6000, False, 108, 33, LIME)
            return pg.mask.from_threshold(surface, LIME, (1, 1, 1, 255)).count()

        counts = [lit(rpm) for rpm in range(3000, 3126, 25)]
        self.assertEqual(counts, sorted(set(counts)))  # every 25 rpm shows, the bar never steps back
        self.assertEqual(lit(3000.75), counts[0])  # nothing lit past the reading's 24 full segments
        self.assertEqual(lit(None), lit(0))
        self.assertEqual(lit(0), 0)

    def test_watchdog_erases_stale_speed_gear_temperature_and_recording(self):
        ui = self.ui
        self.draw()
        self.assert_number('--', 205, 220, 137)
        offline = self.pixels((0, 0, 640, 391))
        self.log.path = self.root / 'session.csv'
        self.log.obd = self.root / 'session.obd.csv'
        sample = dict(obd_connected=True, speed_obd=73, rpm=5171, coolant_c=107, oil_c=104, voltage_v=14.1)
        ui.hub.samples.put((1, sample, None))
        ui.hub.samples.put((1.5, sample, None))
        ui.hub.apply(ui.tm, ui.estimator, 1.5, ui._fix)
        self.draw()
        self.assert_number('73', 205, 220, 137)
        self.assert_number('2', 524, 225, 113, LIME)
        self.assertEqual(self.indicator(), ('ring', T.crit))  # Writing OBD alone: no position.
        ui.hub.apply(ui.tm, ui.estimator, 4, ui._fix)
        self.draw()
        self.assertTrue(offline == self.pixels((0, 0, 640, 391)))

    def test_gps_speed_precedes_obd_and_real_zero_is_not_missing(self):
        t = self.ui.tm
        t.racebox_connected = t.obd_connected = True
        t.fix, t.speed_gnss, t.speed_obd = '3D', 0, 100
        self.draw()
        self.assert_number('0', 205, 220, 137)
        t.fix = 'NO FIX'
        self.ui.units['speed'] = 'mph'
        self.draw()
        self.assert_number('62', 205, 220, 137)

    def indicator(self):
        """The record indicator (16 × 16, top right) as 'dot', 'ring', 'pause', 'square' in a color, or None."""
        s, (x, y) = self.ui.screen, RECORD
        box = self.pixels((x - 8, y - 8, 16, 16))
        if box == bytes(T.bg) * 256:
            return None
        center, top, bar = s.get_at((x, y))[:3], s.get_at((x, y - 6))[:3], s.get_at((x - 4, y))[:3]
        if center != T.bg:
            return 'dot' if s.get_at((x - 6, y - 6))[:3] == T.bg else 'square', center
        if top != T.bg and bar == T.bg:
            return 'ring', top
        if bar != T.bg and top == T.bg:
            return 'pause', bar
        return 'unknown', center

    def test_record_indicator_follows_the_record_row_and_blinks_once_a_second(self):
        ui, t = self.ui, self.ui.tm
        cases = (
            # folder, enabled, error, GPS (with a fix), OBD -> 記録 row, indicator, blinking (writing)
            (self.root, True, False, '3D', False, '記録中・GPS 5 Hz', ('dot', T.crit), True),
            # Written without a position (no fix, or OBD alone): a ring, still blinking.
            (self.root, True, False, 'NO FIX', False, '記録中・GPS 測位なし', ('ring', T.crit), True),
            (self.root, True, False, None, True, '記録中・OBD', ('ring', T.crit), True),
            (self.root, True, False, None, False, '入力待ち', ('ring', T.crit), False),  # On, nothing to write yet.
            (self.root, False, False, '3D', False, '記録停止中', ('square', T.warn), False),
            (None, True, False, '3D', False, 'カード未検出・記録停止', ('square', T.crit), False),
            (self.root, True, True, '3D', False, '記録エラー・カードを確認', ('square', T.crit), False),
            # Paused, whatever is connected or wrong with the card.
            (self.root, True, False, '3D', True, '一時停止中', ('pause', T.pause), False),
            (self.root, True, True, None, False, '一時停止中', ('pause', T.pause), False),
        )
        with patch('dm_display._inverted', _inverted), patch('dm_display.time') as clock:
            for folder, enabled, error, gps, obd, status, shown, blinks in cases:
                with self.subTest(status=status):
                    self.log.folder, self.log.enabled, self.log.error = folder, enabled, error
                    ui.open.paused, ui.open._last = status == '一時停止中', _elapsed()
                    t.racebox_connected, t.obd_connected, t.fix = gps is not None, obd, gps or 'NO FIX'
                    self.log.path = self.root / 'session.csv' if gps else None
                    self.log.obd = self.root / 'session.obd.csv' if obd else None
                    self.assertEqual(ui.storage_status, status)
                    phases = []
                    for now in (1000.0, 1000.49, 1000.5, 1000.99, 1001.0):
                        clock.monotonic.return_value = now
                        self.draw()
                        phases.append(self.indicator())
                    if blinks:  # 0.5 s on, 0.5 s off, from the monotonic clock.
                        self.assertEqual(phases, [shown, shown, None, None, shown])
                    elif (folder is None or error) and not ui.open.paused:  # The whole screen inverts in the other half.
                        self.assertEqual(phases[:2] + phases[4:], [shown] * 3)
                    else:
                        self.assertEqual(phases, [shown] * 5)

    def test_record_indicator_and_battery_sit_in_the_same_place_on_every_screen(self):
        ui = self.ui
        self.supply('battery', 57)
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        self.log.path = self.root / 'session.csv'
        screens = {}
        with patch('dm_power.POWER_SUPPLY', self.root), patch('dm_display.time') as clock:
            clock.monotonic.return_value = 1000
            for name, enter in (('dashboard', lambda: ui._enter(0, 1)), ('navigator', lambda: setattr(ui, 'menu_open', True)),
                                ('settings', lambda: ui._enter(SETTINGS, 0)),
                                ('history', lambda: ui._enter(HISTORY)), ('web', ui._web)):
                enter()
                self.draw()
                screens[name] = self.pixels((570, 8, 54, 28))
                self.assertEqual(self.indicator(), ('dot', T.crit), name)
        self.assertEqual(len(set(screens.values())), 1, 'battery and indicator must not move between screens')
        ui.web.close()

    def test_the_hold_result_is_shown_on_the_kiseki_web_list_too(self):
        ui = self.ui
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            box = real(display, x, y, string, *args, **kwargs)
            drawn.append((string, box))
            return box

        ui._web()
        self.assertTrue(ui.web.settled)  # The list: where the hold records.
        with patch.object(type(ui.display), 'text', text), patch('time.monotonic', return_value=50.0):
            ui.toast = ('記録を終了しました', 51.5)
            self.draw()
            shown = [box for string, box in drawn if string == '記録を終了しました']
            keys = [string for string, box in drawn if box.centery > 440]
            self.assertEqual(len(shown), 1)
            self.assertTrue(shown[0].centery > 437 and 0 <= shown[0].left and shown[0].right <= 640)
            self.assertEqual(keys, ['記録を終了しました'])  # In place of the key bar, as on other screens.
            drawn.clear()
            ui.toast = ('記録を終了しました', 49.0)  # Over: the keys come back.
            self.draw()
            self.assertNotIn('記録を終了しました', [string for string, _ in drawn])
        ui.web.close()

    def test_l2_r2_hold_fills_a_ring_or_bar_in_the_key_bar_and_its_hint_fits_the_footer(self):
        ui = self.ui
        hold, above = (0, 436, 640, 44), (0, 0, 640, 433)  # The key bar; all it may not touch.
        gear = next(i for i, p in enumerate(MODES[0].panels) if p.key == 'gear')
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            box = real(display, x, y, string, *args, **kwargs)
            drawn.append((string, box))
            return box

        def frame():
            drawn.clear()
            self.draw()
            footer = [box.right for _, box in drawn if box.centery > 440]
            self.assertLessEqual(max(footer, default=0), 624)
            return [string for string, _ in drawn], self.pixels(hold), self.pixels(above)

        with patch.object(type(ui.display), 'text', text), patch('time.monotonic', return_value=50.0):
            for enter in (lambda: ui._enter(0, gear), lambda: ui._enter(0, 1), ui._web,
                          lambda: setattr(ui, 'menu_open', True)):
                enter()
                strings, idle, panel = frame()
                ui.chord_at = 49.75
                held, quarter, covered = frame()
                ui.chord_at = 48.25
                late, three, _ = frame()
                self.assertEqual(len({idle, quarter, three}), 3)  # A bar that fills as the seconds pass.
                self.assertTrue(panel == covered)  # In the key bar's place: no title or gauge hidden.
                self.assertEqual([s for s in map(str, held) if '一時停止' in s and s not in strings], ['1 秒で一時停止'])
                self.assertIn('離すと一時停止', late)
                self.assertIn('押し続けると終了', late)
                ui.chord_at = None
                self.assertTrue(frame()[1] == idle)  # Gone when the hold ends.
            ui.menu_open = False
            ui.web.close()
            ui._enter(0, gear)
            strings, _, _ = frame()
            self.assertIn(('L2+R2', '一時停止'), list(zip(strings, strings[1:])))  # Room for it here.
            self.log.enabled = False
            ui.chord_at = 49.5
            held, _, _ = frame()
            self.assertEqual(held.count('記録開始'), 1)  # The ring's. The band says how to start instead.
            self.assertEqual([s for s in held if 'L2+R2' in str(s)], ['記録していません    L2+R2 を 1 秒押すと記録開始'])
            ui.quitting = 49.0  # Behind a question neither the hint nor the ring shows.
            held, _, _ = frame()
            self.assertNotIn('L2+R2', held)
            self.assertNotIn('記録開始', held)

    def test_no_offline_word_and_the_sensor_marks_read_gps_obd_g(self):
        drawn = []
        # Instruments.text(value, x, y, ...) and Display.text(x, y, string, ...).
        for cls, at in ((Instruments, 0), (type(self.ui.display), 2)):
            real = cls.text

            def record(face, *args, real=real, at=at, **kwargs):
                drawn.append(str(args[at]))
                return real(face, *args, **kwargs)

            self.enterContext(patch.object(cls, 'text', record))
        self.log.path = self.root / 'session.csv'  # Recording on, no sensor connected: was 'OFFLINE'.
        self.draw()
        self.ui.history.folder = self.root
        self.ui._enter(HISTORY)
        self.draw()
        self.assertTrue({'GPS', 'OBD', 'G'} <= set(drawn))  # The G sensor's mark (was IMU).
        self.assertFalse({'OFFLINE', 'REC', 'LIVE', 'PAUSED', 'NO SD', 'SD ERR', 'IMU'} & set(drawn))
        self.ui._enter(SETTINGS, next(i for i, p in enumerate(MODES[SETTINGS].panels) if p.key == 'devices'))
        drawn.clear()
        self.draw()
        self.assertIn('BLE / GNSS + G', drawn)  # 接続機器, before a RaceBox is registered.
        self.assertFalse([text for text in drawn if 'IMU' in text])

    def test_screens_use_the_glossary_words(self):
        # Glossary of KISEKI Web: a drive is a 走行記録 (or 走行), never a セッション; a closed-course
        # slot is a ヒート, never a 走行枠 or 枠; the G sensor is G, never IMU; anything sent is 送信.
        ui, drawn = self.ui, []
        for cls, at in ((Instruments, 0), (type(ui.display), 2)):
            real = cls.text

            def record(face, *args, real=real, at=at, **kwargs):
                drawn.append(str(args[at]))
                return real(face, *args, **kwargs)

            self.enterContext(patch.object(cls, 'text', record))
        ui.history.folder = self.root
        ui._enter(HISTORY)
        self.draw()  # Empty.
        path = self.root / 'racebox-20261003-151423-1234abcd.csv'
        path.write_text('x')
        path.with_suffix('.closed').write_text('0' * 32)
        ui._enter(HISTORY)
        self.draw()  # The list.
        with patch('dm_sessions.monotonic', side_effect=(100, 101)):
            ui.act('X')
            ui.act('Y')
        self.draw()  # Deleted.
        ui._enter(SETTINGS, ui._settings_panel('record'))
        self.draw()
        g = self.ghost()
        g.confirming = True
        self.draw()
        g.loaded = False
        self.draw()
        for line in drawn:
            for word in AVOIDED:
                self.assertNotIn(word, line)
        self.assertIn('HISTORY', drawn)
        self.assertIn('走行記録はありません', drawn)
        self.assertIn('走行記録を削除しました', drawn)
        self.assertIn('このヒートなら A で開始', drawn)

    def test_camera_requires_a_fix_and_warning_does_not_obscure_speed(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.camera = (108, 50, False, 0)
        self.assertTrue(self.camera_frame(1000)[1])
        self.assertFalse(self.camera_frame(1000.2)[1])  # The flash's normal half.
        self.assert_number('42', 205, 220, 137)
        band = (0, 436, 640, 44)
        alert = self.pixels(band)
        ui.tm.fix = 'NO FIX'
        self.camera_frame(1000.4)
        normal = self.pixels(band)
        self.assertNotEqual(alert, normal)
        ui.camera = None
        self.camera_frame(1000.6)
        self.assertTrue(normal == self.pixels(band))

    def camera_frame(self, at):
        """The whole STREET screen at monotonic time `at`, and whether it is inverted."""
        with patch('dm_display.time.monotonic', return_value=at):
            self.draw()
        return self.pixels((0, 0, 640, 480)), self.screen_state() == 'invert'

    def screen_state(self):
        """'invert', 'tint' (red) or None, from a corner the panel, band and border leave empty."""
        red = pg.Surface((1, 1))
        red.fill(T.crit)
        red.set_alpha(_TINT)
        tinted = pg.Surface((1, 1))
        tinted.fill(T.bg)
        tinted.blit(red, (0, 0))
        pixel = self.ui.screen.get_at((14, 440))[:3]
        states = {T.bg: None, INVERSE(T.bg): 'invert', tuple(tinted.get_at((0, 0)))[:3]: 'tint'}
        return states.get(pixel, 'unknown')

    def border_state(self):
        """'lit', 'dim' or None: the strobe's border, inverted or not."""
        pixel = self.ui.screen.get_at((5, 240))[:3]
        states = {T.crit: 'lit', DIM: 'dim', T.bg: None}
        return {**states, **{INVERSE(color): state for color, state in states.items()}}.get(pixel, 'unknown')

    @staticmethod
    def contrast(a, b):
        def luminance(rgb):
            c = [v / 255 for v in rgb]
            c = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c]
            return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + .05) / (low + .05)

    def band_colors(self):
        """The dashboard band's two commonest colours: its ground and its text."""
        data = self.pixels((66, 445, 400, 26))  # 「オービス   150 m   /   制限 60 km/h」
        return tuple(tuple(color) for color, _ in Counter(data[i:i+3] for i in range(0, len(data), 3)).most_common(2))

    def test_street_camera_inverts_the_whole_screen_faster_as_it_nears(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.camera = (450, 60, False, 0)  # Amber band, a 0.64 s period.
        lit, inverted = self.camera_frame(1000)
        self.assertTrue(inverted)  # The cycle starts with the warning.
        normal, inverted = self.camera_frame(1000.5)
        self.assertFalse(inverted)
        self.assertTrue(lit == bytes(255 - b for b in normal))  # Everything, the band included.
        self.assertTrue(self.camera_frame(1000.85)[1])
        for at, metres, back in ((1010, 450, False), (1020, 150, True)):  # 150 m: a 0.38 s period.
            with self.subTest(metres=metres):
                ui.camera = None
                self.assertFalse(self.camera_frame(at - 1)[1])
                ui.camera = (metres, 60, False, 0)
                self.assertTrue(self.camera_frame(at)[1])
                self.assertEqual(self.camera_frame(at + .25)[1], not back)

    def test_camera_band_stays_readable_in_every_phase(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        for at, metres in ((2000, 450), (2010, 150), (2020, 30)):  # Amber; red strobing; red held.
            seen, inks = set(), {}
            for i in range(30):
                with self.subTest(metres=metres, frame=i):
                    ui.camera = (metres, 60, False, 0)
                    inverted = self.camera_frame(at + i / 30)[1]
                    border = self.border_state()
                    seen.add((inverted, border))
                    ground, ink = self.band_colors()
                    inks.setdefault(inverted, set()).add(ink)
                    # The strobe's dark half dims only the ground, keeping 3:1 for the 21 px text.
                    self.assertGreaterEqual(self.contrast(ground, ink), 3 if border == 'dim' else 4.5)
            expected = {450: {(True, None), (False, None)}, 30: {(True, 'lit')},
                        150: {(True, 'lit'), (True, 'dim'), (False, 'lit'), (False, 'dim')}}[metres]
            self.assertEqual(seen, expected)
            self.assertEqual({len(ink) for ink in inks.values()}, {1})  # The text never flips with the strobe.

    def test_camera_flash_stops_at_once_and_only_on_street_with_the_setting_on(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.camera = (300, 60, False, 0)
        self.assertTrue(self.camera_frame(1000)[1])
        ui.camera = None  # Passed, or the warning ended.
        self.assertFalse(self.camera_frame(1000.03)[1])
        self.assertIsNone(self.border_state())
        ui.camera = (300, 60, False, 0)
        self.assertFalse(self.camera_frame(1000.06)[1])  # Not again inside the same period.
        self.assertTrue(self.camera_frame(1001)[1])
        cases = (
            ('setting off', lambda: setattr(ui, 'camera_flash', False)),
            ('navigator', lambda: setattr(ui, 'menu_open', True)),
            ('circuit', lambda: ui._enter(1, 0)),
            ('settings', lambda: ui._enter(SETTINGS, ui._settings_panel('vehicle'))),
            ('no fix', lambda: setattr(ui.tm, 'fix', 'NO FIX')),
        )
        for i, (name, change) in enumerate(cases):
            for speed in (42, 75):  # Over the limit, no red either.
                with self.subTest(name, speed=speed):
                    ui.camera_flash, ui.menu_open, ui.tm.fix, ui.tm.oil_c = True, False, '3D', None
                    ui.tm.speed_gnss = speed
                    ui._enter(0, 1)
                    change()
                    for later in (0, .1, .5):
                        ui.camera = (300 if speed == 42 else 30, 60, False, 0)
                        self.camera_frame(1010 + 10 * i + speed + later)
                        self.assertNotIn(self.screen_state(), ('invert', 'tint'))
                        if name == 'setting off':
                            self.assertIsNone(self.border_state())

    def test_within_50_m_all_holds_lit_and_passing_ends_sound_and_light_on_the_next_frame(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        with patch.object(ui.speaker, 'play') as play:
            for i in range(60):
                ui.camera = (max(0, 50 - i), 60, False, 0)
                self.assertTrue(self.camera_frame(3000 + i / 30)[1])  # Steady: 「点灯」, not faster flashing.
                self.assertEqual(self.border_state(), 'lit')
            self.assertEqual([call.args for call in play.call_args_list], [('tone',)])  # Continuous.
            ui.camera = None  # Passed.
            self.assertFalse(self.camera_frame(3002)[1])
            self.assertIsNone(self.border_state())
            self.assertEqual(play.call_args.args, ('stop',))

    def test_strobe_lights_only_the_band_and_a_border(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.camera = (200, 60, False, 0)  # Screen: 0.42 s a flash. Band and border: 5 a second.
        lit, inverted = self.camera_frame(3000)
        self.assertEqual((inverted, self.border_state()), (True, 'lit'))
        dim, inverted = self.camera_frame(3000.1)
        self.assertEqual((inverted, self.border_state()), (True, 'dim'))
        changed = sum(lit[i:i+3] != dim[i:i+3] for i in range(0, len(lit), 3))
        self.assertGreater(changed, .08 * 640 * 480)
        self.assertLessEqual(changed, STROBE_AREA * 640 * 480)

    def test_whole_screen_at_most_three_times_a_second_and_the_strobe_at_most_eight(self):
        # No card (or a card error) flashes every 0.5 s; a camera warning that comes and goes, or a speed
        # back and forth across the limit, must not hand over early. 60 frames a second: twice the app's.
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        self.log.folder = None
        self.enterContext(patch('dm_display._inverted', _inverted))
        rng = random.Random(5)
        scenarios = {
            'held at 60 m': lambda i: (60, 42),
            'ends once, mid-flash': lambda i: (60, 42) if i < 3 else None,
            'every other frame': lambda i: (60, 42) if i % 2 == 0 else None,
            'random dropouts': lambda i: None if rng.random() < .4 else (rng.choice((30, 60, 150, 400)), 42),
            'over the limit now and then': lambda i: (rng.choice((30, 150, 900)), rng.choice((42, 42, 75))),
        }
        for n, (name, warning) in enumerate(scenarios.items()):
            with self.subTest(name):
                starts, strobes, previous = [], [], (None, None)
                self.log.folder = self.root  # The card goes as each begins: its flash lasts 10 s.
                ui.camera = None
                self.camera_frame(1999 + 100 * n)
                self.log.folder = None
                for i in range(180):
                    shown = warning(i)
                    ui.camera = None if shown is None else (shown[0], 60, False, 0)
                    ui.tm.speed_gnss = 42 if shown is None else shown[1]
                    now = 2000 + 100 * n + i / 60
                    self.camera_frame(now)
                    state = self.screen_state(), self.border_state()
                    self.assertNotIn('unknown', state)
                    if state[0] and state[0] != previous[0]:
                        starts.append(now)
                    if state[1] == 'lit' and previous[1] != 'lit':
                        strobes.append(now)
                    previous = state
                self.assertGreaterEqual(len(starts), 4)
                for a, b in zip(starts, starts[3:]):
                    self.assertGreaterEqual(b - a, 1 - 1e-6)  # At most three starts in any second.
                for a, b in zip(strobes, strobes[8:]):
                    self.assertGreaterEqual(b - a, 1 - 1e-6)  # At most eight in any second.

    def test_red_pulses_keep_their_length_after_a_no_card_inversion(self):
        # The limit crossed while the no-card flash holds the 1/3 s gate: the red waits for the gate,
        # then pulses whole (1/6 s) instead of in slivers.
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 75
        self.log.folder = None
        self.enterContext(patch('dm_display._inverted', _inverted))
        for n, offset in enumerate((.17, .2, .25, .3, .33)):
            with self.subTest(offset=offset):
                ui.camera, runs, previous = None, [], None
                begin = 3000.5 + 10 * n  # A no-card inversion begins here.
                for i in range(150):
                    now = begin + i / 60
                    if now >= begin + offset:
                        ui.camera = (900, 60, False, 0)
                    self.camera_frame(now)
                    state = self.screen_state()
                    if state == 'tint':
                        runs[-1:] = [runs[-1] + 1] if previous == 'tint' else [*runs[-1:], 1]
                    previous = state
                self.assertGreaterEqual(len(runs), 4)
                self.assertGreaterEqual(min(runs[:-1]), 9)  # 1/6 s at 60 frames a second, give or take one.

    def test_near_the_limit_red_and_over_it_slow_down_with_the_excess(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            drawn.append(string)
            return real(display, x, y, string, *args, **kwargs)

        self.enterContext(patch.object(type(ui.display), 'text', text))
        band = (596, 446, 4, 4)
        for n, (speed, limit, ground, excess) in enumerate((
                (54, 60, T.warn, None), (55, 60, T.crit, None), (60, 60, T.crit, None), (75, 60, DIM, '+15'),
                (130, None, T.warn, None))):  # Without a known limit, no speeding at all.
            with self.subTest(speed=speed, limit=limit), patch.object(ui.speaker, 'play') as play:
                ui.tm.speed_gnss, ui.camera = speed, (1500, limit, False, 0)
                drawn.clear()
                self.camera_frame(4000 + 10 * n)
                self.assertEqual(self.screen_state(), 'tint' if excess else 'invert')
                self.assertEqual(('減速' in drawn), excess is not None)
                self.assertEqual(('alarm',) in [call.args for call in play.call_args_list], excess is not None)
                self.camera_frame(4000 + 10 * n + .9)  # Back from the flash or the red.
                self.assertIsNone(self.screen_state())
                self.assertEqual(self.pixels(band), bytes(ground) * 16)  # Over: the strobe's dark half.
                self.assert_number(str(speed), 205, 220, 137, PAPER if ground == T.warn else BAD)
                if excess:
                    self.assert_number(excess, 486, 278, 54, BAD)  # In place of the gear.

    def test_over_the_limit_the_slow_down_card_stays_readable_under_the_red(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 75
        ui.camera = (900, 60, False, 0)
        card = (402, 126, 216, 100)  # 減速
        tinted = self.camera_frame(5000)
        self.assertEqual(self.screen_state(), 'tint')
        speed = self.pixels((110, 152, 190, 136))  # The speed, in red: still readable on the red.
        counts = Counter(speed[i:i+3] for i in range(0, len(speed), 3)).most_common(2)
        self.assertGreaterEqual(self.contrast(*(tuple(color) for color, _ in counts)), 4.5)
        red = self.pixels(card)
        self.camera_frame(5000.2)
        self.assertIsNone(self.screen_state())
        self.assertTrue(red == self.pixels(card))
        counts = Counter(red[i:i+3] for i in range(0, len(red), 3)).most_common(2)
        self.assertGreaterEqual(self.contrast(*(tuple(color) for color, _ in counts)), 4.5)
        self.assertTrue(tinted[0] != self.pixels((0, 0, 640, 480)))  # Everything else turned red.

    def test_missing_card_or_stopped_recording_stays_on_the_dashboard(self):
        band, ground = (0, 436, 640, 44), (320, 441)
        self.draw()
        recording = self.pixels(band)
        self.assertEqual(self.ui.screen.get_at(ground), pg.Color(INK))  # The keys.
        self.log.folder, self.log.enabled = None, False
        self.draw()
        self.assertEqual(self.ui.screen.get_at(ground), pg.Color(BAD))
        missing = self.pixels(band)
        self.log.folder = self.root
        self.draw()
        self.assertEqual(self.ui.screen.get_at(ground), pg.Color(T.warn))  # Stopped: amber.
        self.assertTrue(len({recording, missing, self.pixels(band)}) == 3)

    def test_every_band_takes_the_key_bar_and_leaves_the_panel_whole(self):
        # One place on every panel: the lap counter, a title or the dashboard's status strip stay seen.
        ui = self.ui
        ui.tm.obd_connected, ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, True, '3D', 42
        ui.tm.oil_c, keys = 110, (0, 436, 640, 44)
        for mode, panel in ((0, 'boost'), (0, 'dash'), (0, 'g'), (1, 'lap'), (3, 'drag')):
            with self.subTest(panel):
                ui._enter(mode, [p.key for p in MODES[mode].panels].index(panel))
                ui.warn['oil'] = 130
                self.draw()
                panel_only, key_bar = self.pixels((0, 0, 640, 433)), self.pixels(keys)
                ui.warn['oil'] = 110
                self.draw()
                above = (0, 0, 640, 340 if panel == 'dash' else 433)  # The dashboard's oil turns red itself.
                self.assertTrue(self.pixels(above) == bytes(panel_only[:640 * above[3] * 3]))
                self.assertNotEqual(key_bar, self.pixels(keys))
                self.assertEqual(ui.screen.get_at((320, 441)), pg.Color(BAD))  # 温度警告, red.

    def test_band_priority_is_camera_then_red_recording_then_temperature_then_amber(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.tm.oil_c = ui.warn['oil'] + 3
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            drawn.append(str(string))
            return real(display, x, y, string, *args, **kwargs)

        def band():
            drawn.clear()
            self.camera_frame(at[0])
            at[0] += 10
            return next((s for s in drawn if s.startswith(('オービス', '記録', '温度', 'GPS'))), None)

        at = [6000]
        self.enterContext(patch.object(type(ui.display), 'text', text))
        self.log.enabled = False
        ui.camera = (150, 60, False, 0)
        self.assertTrue(band().startswith('オービス'))
        self.assertEqual(self.screen_state(), 'invert')  # Its flash too: heat never holds it back.
        ui.tm.speed_gnss = 75
        band()
        self.assertEqual(self.screen_state(), 'tint')
        self.assertIn('減速', drawn)
        ui.camera = None
        self.assertTrue(band().startswith('温度警告'))  # Over an amber notice: stopped by the owner...
        self.log.error, self.log.trouble = True, 'stalled'
        self.assertTrue(band().startswith('温度警告'))  # ...or a card catching up.
        self.log.trouble = 'full'
        self.assertTrue(band().startswith('記録エラー'))  # A red recording problem comes first.
        self.log.error, self.log.trouble, self.log.folder = False, None, None
        band()
        self.assertIn('TF2 なし・記録停止    カードを確認：設定 → 記録先', drawn)
        self.assertNotIn('温度警告', ' '.join(drawn))
        self.log.folder, self.log.enabled = self.root, True
        self.assertTrue(band().startswith('温度警告'))
        ui.tm.oil_c = None
        self.log.enabled = False
        self.assertTrue(band().startswith('記録していません'))

    def test_the_dashboard_shows_a_hot_oil_or_coolant_reading_in_red(self):
        # Behind a camera's or a recording's band, the reading itself still says so.
        ui = self.ui
        ui.tm.obd_connected = True
        ui.tm.oil_c, ui.tm.coolant_c = ui.warn['oil'] + 1, 80
        self.draw()
        self.assert_number(str(ui.warn['oil'] + 1), 356, 361, 34, BAD)
        self.assert_number('80', 151, 361, 34)
        ui.tm.oil_c, ui.tm.coolant_c = 90, ui.warn['coolant']
        self.draw()
        self.assert_number('90', 356, 361, 34)
        self.assert_number(str(ui.warn['coolant']), 151, 361, 34, BAD)

    def test_a_temperature_warning_ends_only_2_degrees_below_its_threshold(self):
        # Oil wandering 114↔115 °C must not flash the band on and off.
        ui = self.ui
        limit = ui.warn['oil']
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        ui.row['vehicle'] = [i.key for i in ui.settings_items()].index('oil')
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            drawn.append(str(string))
            return real(display, x, y, string, *args, **kwargs)

        self.enterContext(patch.object(type(ui.display), 'text', text))
        for oil, shown in ((limit - 1, False), (limit, True), (limit - 1, True), (limit - 1.9, True),
                           (limit - 2, False), (limit - 1, False), (limit, True), (None, False)):
            with self.subTest(oil=oil):
                ui.tm.oil_c = oil
                ui._enter(0, 1)
                self.draw()
                self.assertEqual(ui.screen.get_at((320, 441)) == pg.Color(BAD), shown)
                ui._enter(SETTINGS, ui._settings_panel('vehicle'))
                drawn.clear()
                self.draw()
                self.assertEqual(drawn.count('HIGH'), shown)  # 車両・表示 agrees with the band.

    def test_a_toast_lasts_by_the_app_clock_alone(self):
        # The toast's end is set on the app's clock; the screen must read the same one.
        ui = self.ui
        ui.tm.oil_c = ui.warn['oil']
        self.enterContext(patch('drive_mode_ui.time')).monotonic.return_value = 100
        ui.toast = ('Y で接続機器を登録', 105)
        for display_clock in (50, 200):
            with self.subTest(display_clock=display_clock), patch('dm_display.time.monotonic', return_value=display_clock):
                self.draw()
                self.assertEqual(ui.screen.get_at((320, 441)), pg.Color(INK))  # The toast, not the band.

    def test_a_toast_answers_a_button_over_any_band_but_the_camera(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.tm.oil_c = ui.warn['oil']
        ui.act('X')  # ピークをクリア
        self.draw()
        self.assertEqual(ui.screen.get_at((320, 441)), pg.Color(INK))
        ui.camera, ui.camera_flash = (450, 60, False, 0), False
        self.draw()
        self.assertEqual(ui.screen.get_at((320, 441)), pg.Color(T.warn))  # The camera's band, at 450 m.

    def test_stopped_recording_band_does_not_hide_history_header_or_web_status(self):
        self.activity()
        header = (0, 45, 640, 41)
        self.draw()
        recording = self.pixels(header)
        self.log.enabled = False
        self.draw()
        self.assertTrue(recording == self.pixels(header))
        self.assertEqual(self.ui.screen.get_at((320, 441)), pg.Color(INK))  # The keys that send it, no band.

    def test_unsavable_recording_inverts_the_whole_screen_every_half_second(self):
        def frame(inverted):
            self.flash.return_value = inverted
            self.draw()
            return self.pixels((0, 0, 640, 480))

        self.assertTrue(frame(False) == frame(True))
        self.log.folder, self.log.enabled = None, False
        lit = frame(False)
        self.assertTrue(frame(True) == bytes(255 - b for b in lit))
        self.log.folder, self.log.error = self.root, True
        self.assertTrue(frame(True) != frame(False))
        self.log.error, self.log.enabled = False, False
        self.assertTrue(frame(True) == frame(False))
        self.log.folder = None
        self.ui.act('Y')
        self.assertTrue(frame(True) == frame(False))

    def band_text(self):
        """The band's words in the frame drawn now (or None), drawing it."""
        drawn, real = [], type(self.ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            if y >= _BAND_Y:
                drawn.append(str(string))
            return real(display, x, y, string, *args, **kwargs)

        with patch.object(type(self.ui.display), 'text', text):
            self.draw()
        if self.ui.screen.get_at((320, 441)) == pg.Color(INK):
            return None  # The keys.
        return next(s for s in drawn if len(s) > 1)  # After the icon.

    def test_card_trouble_says_what_the_recorder_does_and_chimes_for_each(self):
        ui = self.ui
        play = self.enterContext(patch.object(ui.speaker, 'play'))
        self.log.error = True
        for trouble, words in (('stalled', '記録エラー・カードの書き込みが遅れています'),
                               ('failed', '記録エラー・カードを確認（書ければ自動で再開）'),
                               ('full', '記録エラー・カードの空きが不足'),
                               ('halted', '記録エラー・記録を開始し直してください')):
            with self.subTest(trouble):
                self.log.trouble = trouble
                self.assertEqual(self.band_text(), words)
                # Catching up is a notice; the rest have stopped the file.
                self.assertEqual(ui.screen.get_at((320, 441))[:3], pg.Color(AMBER if trouble == 'stalled' else BAD)[:3])
                self.assertEqual(play.call_args.args, ('chime',))
                play.reset_mock()
                self.band_text()
                play.assert_not_called()  # Once for each.

    def test_an_unnamed_card_trouble_still_has_words_in_either_band(self):
        # The recorder's names may grow: an error without a known one never ends the frame.
        self.log.error, self.log.trouble = True, 'unknown'
        for name in ('recording', 'recording_notice'):
            with self.subTest(name):
                band = getattr(self.ui.display, '_band_' + name)(self.ui, None)
                self.assertEqual(band.title, '記録エラー・記録停止    カードを確認：設定 → 記録先')

    def test_a_receiver_reconnecting_shows_after_recording_and_heat(self):
        ui = self.ui
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        self.log.path = self.root / 'session.csv'
        link = ui.hub.link
        link['racebox'] = link['obd'] = 'connected'
        self.assertIsNone(self.band_text())  # Both up once in this run.
        for gps, obd, words in (('connected', 'reconnecting', 'OBD 再接続中'),  # OBD alone, GPS fine.
                                ('reconnecting', 'connected', 'GPS 再接続中'),
                                ('reconnecting', 'reconnecting', 'GPS・OBD 再接続中'),
                                ('connected', 'connected', None), ('connecting', 'unregistered', None)):
            with self.subTest(words):
                link['racebox'], link['obd'] = gps, obd
                self.assertEqual(self.band_text(), words)
        link['obd'] = 'reconnecting'
        ui.tm.oil_c = ui.warn['oil']
        self.assertTrue(self.band_text().startswith('温度警告'))
        ui.tm.oil_c = None
        self.log.enabled = False
        self.assertTrue(self.band_text().startswith('記録していません'))

    def test_a_receiver_never_up_in_this_run_is_news_only_on_the_move_and_never_over_history(self):
        # Registered receivers switched off (the handheld at home): reconnecting from the start.
        ui, link = self.ui, self.ui.hub.link
        link['racebox'] = link['obd'] = 'reconnecting'
        ui.tm.obd_connected, ui.tm.speed_obd = False, None
        self.assertIsNone(self.band_text())  # Parked.
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 40  # Moving: the GPS came, then...
        link['racebox'] = 'connected'
        self.band_text()
        link['racebox'] = 'reconnecting'
        ui.tm.racebox_connected, ui.tm.fix = False, 'NO FIX'
        ui.tm.obd_connected, ui.tm.speed_obd = True, 0  # ...went, parked: GPS was up in this run.
        self.assertEqual(self.band_text(), 'GPS 再接続中')
        ui.tm.speed_obd = 40
        self.assertEqual(self.band_text(), 'GPS・OBD 再接続中')  # On the move, OBD too.
        ui._enter(HISTORY)
        self.assertIsNone(self.band_text())  # Never over the keys that send a run.

    def test_web_link_expiry_shows_only_parked_or_in_the_navigator_and_last(self):
        ui = self.ui
        days = [3]
        self.enterContext(patch.object(type(ui.auto), 'link_days', property(lambda auto: days[0])))
        ui.tm.obd_connected, ui.tm.speed_obd = True, 0
        self.assertEqual(self.band_text(), 'Web 連携の期限まで あと 3 日')
        days[0] = 0
        self.assertEqual(self.band_text(), 'Web 連携の期限切れ')
        ui.tm.speed_obd = 40  # Driving: not worth a look now.
        self.assertIsNone(self.band_text())
        ui.act('SELECT')
        self.assertEqual(self.band_text(), 'Web 連携の期限切れ')
        ui.act('SELECT')
        ui.tm.speed_obd = 0
        ui.hub.link['obd'] = 'connected'
        self.band_text()
        ui.hub.link['obd'] = 'reconnecting'
        self.assertEqual(self.band_text(), 'OBD 再接続中')
        days[0] = None
        ui.hub.link['obd'] = 'connected'
        self.assertIsNone(self.band_text())

    def test_losing_gps_or_every_input_while_recording_shows_a_band_and_chimes_once(self):
        ui, t = self.ui, self.ui.tm
        clock = [100.0]
        self.enterContext(patch('drive_mode_ui.time')).monotonic.side_effect = lambda: clock[0]
        play = self.enterContext(patch.object(ui.speaker, 'play'))
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            drawn.append(str(string))
            return real(display, x, y, string, *args, **kwargs)

        self.enterContext(patch.object(type(ui.display), 'text', text))

        def band(at):
            clock[0] = at
            drawn.clear()
            self.draw()
            return next((s for s in drawn if s.startswith('GPS')), None)

        def chimes():
            return [call.args for call in play.call_args_list].count(('chime',))

        def inputs(gps, obd, fix='3D'):
            t.racebox_connected, t.obd_connected, t.fix = gps, obd, fix if gps else 'NO FIX'
            self.log.path = self.root / 'session.csv' if gps else None
            self.log.obd = self.root / 'session.obd.csv' if obd else None

        # On and parked with OBD alone, never a position yet (RaceBox still connecting): no alarm.
        ui.hub.addresses['racebox'] = 'AA:BB:CC:DD:EE:01'
        inputs(False, True)
        t.speed_obd = 0
        self.assertIsNone(band(100))
        self.assertIsNone(band(120))
        t.speed_obd = 40  # Driving without a position: the drive will be missing from the map.
        self.assertIsNone(band(121))
        self.assertEqual(band(126.1), 'GPS が切れています（記録は続行）')
        inputs(True, True)
        self.assertIsNone(band(130))
        self.assertEqual(chimes(), 1)
        inputs(False, True)  # Lost in a tunnel, OBD still writing.
        self.assertIsNone(band(130.1))
        self.assertIsNone(band(135))  # Not for a few seconds' gap.
        self.assertEqual(band(135.2), 'GPS が切れています（記録は続行）')
        self.assertEqual(ui.screen.get_at((320, 441)), pg.Color(T.warn))
        self.assertEqual(band(160), 'GPS が切れています（記録は続行）')
        self.assertEqual(chimes(), 2)  # Once for each loss, not every frame.
        inputs(True, True, 'NO FIX')  # Back, but without a position yet.
        self.assertEqual(band(161), 'GPS 測位なし（記録は続行）')
        self.assertEqual(chimes(), 2)
        inputs(False, False)  # Nothing at all: worse, but the same episode, no second chime.
        self.assertEqual(band(162), 'GPS・OBD が切れています（記録できていません）')
        self.assertEqual(ui.screen.get_at((320, 441)), pg.Color(BAD))
        self.assertEqual(chimes(), 2)
        self.log.enabled = False  # Stopped by the owner: its own band, no chime.
        self.assertIsNone(band(163))
        self.assertEqual(chimes(), 2)

    def drive(self, setup, seconds, racebox=True):
        """Frames every 0.2 s for `seconds`, setup(tm, t) before each: (chimes, problems seen)."""
        ui = self.ui
        if racebox:
            ui.hub.addresses['racebox'] = 'AA:BB:CC:DD:EE:01'
        self.log.path = self.root / 'session.csv'
        self.log.obd = self.root / 'session.obd.csv'
        clock = [1000.0]
        self.enterContext(patch('drive_mode_ui.time')).monotonic.side_effect = lambda: clock[0]
        play = self.enterContext(patch.object(ui.speaker, 'play'))
        seen = set()
        for step in range(int(seconds * 5)):
            clock[0] += .2
            setup(ui.tm, step / 5)
            ui.render()
            seen.add(ui.recording_problem)
        return [call.args for call in play.call_args_list].count(('chime',)), seen

    @staticmethod
    def stop_and_go(t):
        return 0 if t % 45 < 15 else 40  # 15 s at a light, 30 s moving.

    def test_without_a_position_from_the_start_stop_and_go_chimes_once(self):
        def setup(tm, t):  # RaceBox connected all along, never a fix.
            tm.obd_connected, tm.speed_obd, tm.racebox_connected, tm.fix = True, self.stop_and_go(t), True, 'NO FIX'

        chimes, seen = self.drive(setup, 600)
        self.assertEqual((chimes, 'position' in seen), (1, True))
        self.assertEqual(self.ui.recording_problem, 'position')  # Still shown at the last light.

    def chimed_at(self, mode, setup, seconds):
        """Seconds into a drive in `mode` when it chimed, and when the yellow band was up."""
        self.setUp()
        ui, chimes, bands, clock = self.ui, [], [], [1000.0]
        ui._enter(mode)
        ui.hub.addresses['racebox'] = 'AA:BB:CC:DD:EE:01'
        self.log.path, self.log.obd = self.root / 'session.csv', self.root / 'session.obd.csv'
        ui.tm.obd_connected, ui.tm.speed_obd = True, 80
        with patch('drive_mode_ui.time') as time_, patch.object(ui.speaker, 'play') as play:
            time_.monotonic.side_effect = lambda: clock[0]
            play.side_effect = lambda sound: chimes.append(clock[0] - 1000) if sound == 'chime' else None
            for step in range(seconds * 5):
                clock[0] = 1000 + step / 5
                setup(ui.tm, step / 5)
                ui.render()
                if ui.recording_problem == 'position':
                    bands.append(step / 5)
        return [round(at) for at in chimes], bands

    def test_a_tunnel_in_street_shows_the_band_and_chimes_only_after_three_minutes(self):
        def tunnels(length):  # From 10 s on, every 400 s, the RaceBox connected all along.
            def setup(tm, t):
                tm.racebox_connected = True
                tm.fix = 'NO FIX' if t >= 10 and (t - 10) % 400 < length else '3D'
            return setup

        chimes, bands = self.chimed_at(0, tunnels(170), 1600)
        self.assertEqual(chimes, [])
        self.assertAlmostEqual(bands[0], 15, delta=.5)  # The band is as it was.
        chimes, _ = self.chimed_at(0, tunnels(300), 800)
        self.assertEqual(chimes, [190, 590])  # Once in each long one.
        for mode in (1, 2, 3):
            chimes, _ = self.chimed_at(mode, tunnels(60), 420)
            self.assertEqual(chimes, [15, 415], MODES[mode].key)

    def test_a_lost_link_to_the_racebox_chimes_as_ever_in_a_tunnel_too(self):
        def lost(*spans):  # In a tunnel from 10 s on, without a link in each span.
            def setup(tm, t):
                tm.racebox_connected = not any(a <= t < b for a, b in spans)
                tm.fix = '3D' if t < 10 else 'NO FIX'
            return setup

        self.assertEqual(self.chimed_at(0, lost((10, 60)), 120)[0], [15])
        self.assertEqual(self.chimed_at(0, lost((40, 60)), 120)[0], [45])
        self.assertEqual(self.chimed_at(0, lost((40, 43), (70, 74)), 120)[0], [])  # Links of a few seconds.
        # One episode: not again when the link is back, nor three minutes into the tunnel.
        self.assertEqual(self.chimed_at(0, lost((40, 60), (90, 100)), 300)[0], [45])

    def test_without_a_registered_racebox_obd_alone_is_no_position_problem(self):
        def setup(tm, t):
            tm.obd_connected, tm.speed_obd, tm.racebox_connected, tm.fix = True, self.stop_and_go(t), False, 'NO FIX'

        self.assertEqual(self.drive(setup, 600, racebox=False), (0, {None}))

    def test_flipping_between_no_position_and_no_input_is_one_episode(self):
        def flapping(tm, t):  # A fix for 10 s, then the RaceBox link comes and goes every 8 s.
            tm.obd_connected, tm.speed_obd = False, None
            tm.racebox_connected = t < 10 or int(t // 8) % 2 == 0
            tm.fix = '3D' if t < 10 else 'NO FIX'

        def stalling(tm, t):  # RaceBox gone after 10 s; OBD stalls 2 s in every 10.
            tm.racebox_connected, tm.fix = t < 10, '3D' if t < 10 else 'NO FIX'
            tm.obd_connected, tm.speed_obd = not (t > 10 and t % 10 < 2), 60

        for name, setup in (('flapping', flapping), ('stalling', stalling)):
            with self.subTest(name):
                self.setUp()
                chimes, seen = self.drive(setup, 120)
                self.assertEqual(chimes, 1)
                self.assertTrue({'position', 'nothing'} <= seen, seen)

    def test_the_recording_chime_waits_for_a_camera_warning_to_end(self):
        ui, t = self.ui, self.ui.tm
        clock = [100.0]
        self.enterContext(patch('drive_mode_ui.time')).monotonic.side_effect = lambda: clock[0]
        play = self.enterContext(patch.object(ui.speaker, 'play'))
        t.racebox_connected, t.fix, t.speed_gnss = True, '3D', 42
        self.log.path = self.root / 'session.csv'
        ui.camera = (150, 60, False, 0)
        self.draw()
        self.log.folder = None  # The card goes while the camera beeps: it must not cut them off.
        for at in (101, 102, 103):
            clock[0] = at
            self.draw()
        self.assertNotIn(('chime',), [call.args for call in play.call_args_list])
        ui.camera = None
        clock[0] = 104
        self.draw()
        self.assertEqual(play.call_args.args, ('chime',))

    def test_unsavable_recording_flashes_10_s_then_a_band_says_how_to_fix_it(self):
        ui = self.ui
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            drawn.append(str(string))
            return real(display, x, y, string, *args, **kwargs)

        self.enterContext(patch.object(type(ui.display), 'text', text))
        self.flash.return_value = True  # Every frame in the flash's inverted half.
        for base, name, lose in ((7000, 'no card', lambda: setattr(self.log, 'folder', None)),
                                 (8000, 'card error', lambda: setattr(self.log, 'error', True))):
            with self.subTest(name):
                self.log.folder, self.log.error, self.log.enabled = self.root, False, True
                self.camera_frame(base)
                lose()
                self.log.enabled = False
                for at, inverted in ((.1, True), (5, True), (9.9, True), (10.1, False), (100, False)):
                    drawn.clear()
                    self.assertEqual(self.camera_frame(base + at)[1], inverted, at)
                    band = next(s for s in drawn if 'カードを確認：' in s)
                    red = pg.Color(BAD)[:3]
                    self.assertEqual(ui.screen.get_at((320, 441))[:3], INVERSE(red) if inverted else red)
                self.assertEqual(band, {'no card': 'TF2 なし・記録停止    カードを確認：設定 → 記録先',
                                        'card error': '記録エラー・記録停止    カードを確認：設定 → 記録先'}[name])
        self.log.folder, self.log.error = self.root, False
        self.camera_frame(9000)
        self.log.folder = None  # Lost again: another 10 s.
        self.assertTrue(self.camera_frame(9001)[1])

    def test_flash_phase_alternates_every_half_second(self):
        with patch('dm_display.time.monotonic', side_effect=(10.2, 10.7, 11.2)):
            self.assertEqual([_inverted(), _inverted(), _inverted()], [False, True, False])

    def test_circuit_loss_of_fix_clears_live_lap_and_marker(self):
        ui = self.ui
        ui.act('R1')
        self.draw()
        face = (0, 92, 640, 296)
        waiting = self.pixels(face)
        self.assertEqual(ui.screen.get_at((4, 4)), pg.Color(BLUE))
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.hacc_m = True, '3D', 1
        for distance, stamp in ((-2, 1), (2, 1.4), (202, 21.4)):
            ui.timer.update(distance, stamp, True)
        ui.progress['circuit'] = 202
        self.draw()
        self.assertNotEqual(waiting, self.pixels(face))
        ui.tm.fix = 'NO FIX'
        self.draw()
        self.assertTrue(waiting == self.pixels(face))

    def test_last_settings_row_and_storage_selection_are_visible_above_footer(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        self.draw()
        rows = (13, 380, 370, 40)
        first = self.pixels(rows)
        ui.act('UP')  # Wraps to レッドライン, the 13th row, which scrolls into view.
        self.assertEqual(ui.settings_item.key, 'redline_rpm')
        self.draw()
        self.assertNotEqual(first, self.pixels(rows))
        ui.act('L2')
        ui.act('L2')
        ui.act('L2')
        self.assertEqual((ui.panel.key, ui.settings_item.key), ('record', 'storage'))
        self.draw()
        selection = (15, 96, 600, 110)
        before = self.pixels(selection)
        ui.act('RIGHT')
        self.draw()
        self.assertNotEqual(before, self.pixels(selection))
        self.assertEqual(ui.storage_index, 0)

    def test_long_setting_label_stays_clear_of_its_value(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        ui.row['vehicle'] = [item.key for item in ui.settings_items()].index('camera_flash')
        arrows, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            box = real(display, x, y, string, *args, **kwargs)
            if string == Icon.LEFT:
                arrows.append(box)
            return box

        with patch.object(type(ui.display), 'text', text):
            self.draw()
        (arrow,) = arrows  # 「‹ オン ›」 after 「オービス接近時の画面点滅」 on the focused row.
        gap = (arrow.left - 8, arrow.top, 8, arrow.height)
        self.assertTrue(self.pixels(gap) == bytes(T.warn) * (8 * arrow.height))

    def test_record_rate_rows_show_the_hour_on_card_and_warn_below_10_hz_on_circuit(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('record'))
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            box = real(display, x, y, string, *args, **kwargs)
            drawn.append((string, box))
            return box

        with patch.object(type(ui.display), 'text', text):
            for row, mode in enumerate(('street', 'circuit', 'touge', 'drag'), 2):
                ui.row['record'] = row
                self.assertEqual(ui.settings_item.key, 'rate_' + mode)
                for hz, mb in ((1, 1), (5, 5), (10, 10), (25, 26)):
                    with self.subTest(mode=mode, hz=hz):
                        ui.record_hz[mode] = hz
                        drawn.clear()
                        self.draw()
                        hint = [(string, box) for string, box in drawn if 380 < box.centery < 433]
                        self.assertEqual(len(hint), 2)  # Under the six rows, above the key bar.
                        self.assertIn(f'1 時間で約 {mb} MB（GPS・G）', hint[0][0])
                        self.assertEqual('精度が下がります' in hint[1][0], mode == 'circuit' and hz < 10)
                        for _, box in hint:
                            self.assertLessEqual(box.right, 620)

    def test_version_notes_fit_one_line_each_above_the_footer(self):
        self.assertLessEqual(len(NOTES), 5)
        for note in NOTES:
            self.assertLessEqual(self.ui.display.f.jp.size(note)[0], 620 - 22, note)

    def test_navigator_replaces_web_sheet_and_cancel_restores_it(self):
        ui = self.ui
        ui._enter(SETTINGS, next(i for i, p in enumerate(MODES[SETTINGS].panels) if p.key == 'web'))
        ui.render()
        area = (0, 0, 640, 480)
        root = self.pixels(area)
        ui.act('SELECT')
        ui.render()
        self.assertTrue(root != self.pixels(area))
        ui.act('B')
        ui.render()
        self.assertTrue(root == self.pixels(area))
        ui.web.close()

    def test_turning_auto_send_off_is_written_durably(self):
        import json
        import stat

        ui = self.ui
        ui.auto.enable('position')
        ui.update()
        synced, real = [], os.fsync

        def record(fd):
            synced.append('folder' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
            real(fd)

        ui.auto.disable()  # Off must survive a power cut right after (0.5.0 deleted its key durably).
        with patch('os.fsync', record):
            ui.update()
        self.assertEqual(json.loads(ui.config.read_text())['web_auto'], 'off')
        self.assertEqual(synced, ['file', 'folder'])

    def test_who_auto_send_may_show_runs_to_survives_a_restart(self):
        import json

        ui = self.ui
        ui.auto.enable('position', visibility='followers')
        ui.update()
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            again = DriveModeUI(windowed=True, config_dir=self.root)
        opened(self, again)
        self.addCleanup(again.history.close)
        self.assertEqual((again.auto.choice, again.auto.visibility), ('position', 'followers'))
        ui.auto.disable()
        ui.update()
        self.assertNotIn('web_visibility', json.loads(ui.config.read_text()))

    def test_auto_send_choice_persists_and_history_shows_progress_and_receipts(self):
        from datetime import datetime, timedelta, timezone
        import json
        import secrets
        from uuid import uuid4
        from dm_web_api import Target

        ui = self.ui
        path = self.root / 'racebox-20000102-000000-abcd1234.csv'
        path.write_text('x')
        path.with_suffix('.closed').write_text(uuid4().hex)
        gone = self.root / 'racebox-20000101-000000-abcd1234.csv'
        gone.write_text('x')
        gone.with_suffix('.closed').write_text(uuid4().hex)
        gone.with_suffix('.noauto').write_text('gone')
        target = Target('driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        from dm_web_credential import Credential
        credential = Credential(ui.web.folder)
        credential.create()
        credential.save(secrets.token_urlsafe(32))
        credential.remember(target)
        ui.auto.enable('position')
        ui.update()
        self.assertEqual(json.loads(ui.config.read_text())['web_auto'], 'position')
        self.assertFalse(ui.auto.changed)
        ui.history.folder = self.root
        ui._enter(HISTORY)
        self.assertEqual(ui.history.selected.upload, 'unsent')
        area = (0, 400, 640, 30)
        ui.render()
        idle = self.pixels(area)
        ui.auto.state = 'stopped'
        ui.auto.reason = 'Web で規約に同意してください'
        ui.render()
        self.assertTrue(idle != self.pixels(area))
        ui.auto.receipts.put((path, 'detail', {'kind': 'detail', 'id': 'a', 'schema': 'glt.device-recording/2',
                                               'position': True, 'utc': True, 'stride': 1}))
        ui.update()
        self.assertEqual(ui.history.selected.upload, 'detail')
        ui._web()
        for screen in ('root', 'auto'):
            ui.web.screen = screen
            ui.render()
        ui.web.close()
        restored = DriveModeUI.__new__(DriveModeUI)
        restored.config, restored.units, restored.warn = ui.config, {}, {}
        restored.courses, restored.course, restored.auto_choice, restored.record_hz = {}, {}, 'off', {}
        restored.graph = {}
        restored._load()
        self.assertEqual(restored.auto_choice, 'position')

    def test_history_y_syncs_now_only_while_auto_send_is_on(self):
        from uuid import uuid4
        ui = self.ui
        path = self.root / 'racebox-20000102-000000-abcd1234.csv'
        path.write_text('x')
        path.with_suffix('.closed').write_text(uuid4().hex)
        ui.history.folder = self.root
        ui._enter(HISTORY)
        area = (0, 400, 640, 30)
        ui.render()
        self.assertEqual(ui.history.view, 'list')
        texts = []
        real = ui.display.text
        with patch.object(ui.display, 'text', side_effect=lambda *a, **k: texts.append(a[2]) or real(*a, **k)):
            ui.render()
        self.assertIn('自動送信をオンにすると同期できます', texts)
        ui.act('Y')  # Off: Y keeps opening the settings as everywhere else.
        self.assertEqual(ui.mode.key, 'settings')
        self.assertFalse(ui.auto.rushing)
        ui._enter(HISTORY)
        ui.auto.choice = 'position'
        ui.render()
        before = self.pixels(area)
        ui.act('Y')
        self.assertEqual((ui.panel.key, ui.history.view), ('history', 'list'))
        self.assertTrue(ui.auto.rushing)
        ui.act('Y')  # Repeated presses are ignored until the pass has run.
        self.assertEqual(ui.panel.key, 'history')
        ui.render()
        self.assertTrue(before != self.pixels(area))  # 「同期を開始します」 replaces the idle status.

    def test_history_marks_a_recovered_recording(self):
        from uuid import uuid4
        ui = self.ui
        for stamp, recovered in (('20000101-000000', True), ('20000102-000000', False)):
            path = self.root / f'racebox-{stamp}-abcd1234.csv'
            path.write_text('x')
            path.with_suffix('.closed').write_text(uuid4().hex)
            if recovered:
                path.with_suffix('.recovered').write_text('{"recovered": true, "end_utc": null}')
        ui.history.folder = self.root
        ui._enter(HISTORY)
        texts = []
        real = ui.display.text
        with patch.object(ui.display, 'text', side_effect=lambda *a, **k: texts.append(a[2]) or real(*a, **k)):
            ui.render()
        self.assertEqual(texts.count('復元した走行'), 1)

    def test_peaks_remain_identifiable_when_warning_occupies_status_strip(self):
        ui = self.ui
        ui.tm.obd_connected = True
        ui.tm.oil_c = ui.warn['oil']
        ui.tm.speed_obd = 25
        ui.tm.update_peaks()
        ui.render()
        header = (125, 0, 155, 42)
        current = self.pixels(header)
        ui.act('A')
        ui.render()
        self.assertTrue(current != self.pixels(header))
        self.assert_number('25', 205, 220, 137)

    def test_max_view_is_framed_labelled_and_returns_to_live_after_10_s(self):
        ui = self.ui
        clock = [500.0]
        self.enterContext(patch('drive_mode_ui.time')).monotonic.side_effect = lambda: clock[0]
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            if y < 43:  # The header.
                drawn.append(str(string))
            return real(display, x, y, string, *args, **kwargs)

        self.enterContext(patch.object(type(ui.display), 'text', text))
        ui.tm.obd_connected, ui.tm.speed_obd = True, 25
        ui.tm.update_peaks()
        for panel in ('boost', 'dash', 'shift', 'g'):
            with self.subTest(panel):
                ui._enter(0, [p.key for p in MODES[0].panels].index(panel))
                clock[0] += 100
                drawn.clear()
                self.draw()
                self.assertEqual(ui.screen.get_at((3, 240)), pg.Color(INK))
                self.assertNotIn('最大値', drawn)
                ui.act('A')
                for later in (0, 9.9):
                    clock[0] += later
                    drawn.clear()
                    self.draw()
                    self.assertTrue(ui.show_max)
                    self.assertEqual(ui.screen.get_at((3, 240)), pg.Color(T.warn))  # A frame round it all.
                    self.assertIn('最大値', drawn)  # In the header, in place of the panel's name.
                clock[0] += .2
                self.draw()
                self.assertFalse(ui.show_max)  # 10 s on: back to the live readings by itself.
                self.assertEqual(ui.screen.get_at((3, 240)), pg.Color(INK))

    def test_max_view_lights_the_shift_light_from_the_live_rpm_only(self):
        ui = self.ui
        ui.tm.obd_connected = True
        ui.tm.rpm = 7000.0
        ui.tm.update_peaks()
        ui.tm.rpm = 3000.0  # Peak over the shift point, now well under it.
        face = ui.display.face
        with patch.object(face, 'dashboard', wraps=face.dashboard) as dashboard:
            ui._enter(0, 1)
            ui.act('A')
            self.draw()
        self.assertEqual((dashboard.call_args.kwargs['rpm'], dashboard.call_args.kwargs['shift']), (7000, False))
        with patch.object(face, 'revs', wraps=face.revs) as revs:
            ui._enter(0, 2)
            ui.act('A')
            self.draw()
        self.assertEqual((revs.call_args.args[0], revs.call_args.args[2]), (7000, False))
        ui.tm.rpm = 6500.0
        with patch.object(face, 'revs', wraps=face.revs) as revs:
            self.draw()
        self.assertTrue(revs.call_args.args[2])

    def activity(self, laps=()):
        ui = self.ui
        ui.act('R1')
        ui.act('A')
        h = ui.history
        path = self.root / 'racebox-20261003-151423-1234abcd.csv'
        h.entries = [Session(path, {'csv': path, 'closed': path.with_suffix('.closed')},
                             1024, laps, min((row[1] for row in laps), default=None))]
        h.view = 'detail'
        h.summary = dict(duration_ms=2_000_000, observed_ms=1_500_000, moving_ms=1_340_000,
                         distance_m=18_320, speed_source='gps', coolant_max_c=95, oil_max_c=103)
        return h

    def test_lapless_drive_shows_measured_distance_and_speed_coverage(self):
        h = self.activity()
        self.draw()
        self.assert_number('18.32', 115, 164, 52, VIOLET)
        self.assertEqual(self.ui.screen.get_at((463, 270)), pg.Color(VIOLET))
        self.assertNotEqual(self.ui.screen.get_at((477, 270)), pg.Color(VIOLET))
        h.summary['observed_ms'] = 2_000_000
        self.draw()
        self.assertEqual(self.ui.screen.get_at((600, 270)), pg.Color(VIOLET))

    def test_missing_activity_measurements_are_not_stationary_or_cold(self):
        h = self.activity()
        h.summary.update(distance_m=None, moving_ms=None, coolant_max_c=None,
                         oil_max_c=None, speed_source=None, observed_ms=0)
        self.draw()
        self.assert_number('--', 115, 164, 52)
        times, temps = (433, 133, 187, 68), (20, 305, 600, 86)
        no_motion, no_temperatures = self.pixels(times), self.pixels(temps)
        h.summary.update(distance_m=0, moving_ms=0, coolant_max_c=0, oil_max_c=0,
                         speed_source='obd', observed_ms=2_000_000)
        self.draw()
        self.assert_number('0', 115, 164, 52, VIOLET)
        self.assertTrue(no_motion != self.pixels(times))
        self.assertTrue(no_temperatures != self.pixels(temps))

    def test_lap_scroll_preserves_summary_and_reaches_last_lap(self):
        h = self.activity([(n, 85+n, 25, 30, 30+n) for n in range(1, 6)])
        self.draw()
        stats, bottom_lap = (20, 90, 600, 130), (20, 352, 600, 40)
        summary, before = self.pixels(stats), self.pixels(bottom_lap)
        self.ui.act('DOWN')
        self.draw()
        self.assertTrue(before != self.pixels(bottom_lap))
        self.assertTrue(summary == self.pixels(stats))
        h.summary['distance_m'] = 12_345
        self.draw()
        self.assertTrue(summary != self.pixels(stats))

    def test_street_history_renders_completed_obd_summary_after_loading(self):
        ui = self.ui
        ui.history.folder = self.root
        session = self.root / 'racebox-20261003-151423-1234abcd.csv'
        session.write_text('received_utc,' + ','.join(COLUMNS) + '\n')
        session.with_suffix('.closed').write_text('c0da2bd220704c2085388faf223c96de')
        session.with_suffix('.obd.csv').write_text(
            'received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v\n'
            '2026-10-03T15:14:23Z,,36,,,,,,,\n'
            '2026-10-03T15:14:25Z,,36,,,,,,,\n')
        for button in ('SELECT', *('DOWN',) * 4, 'A', 'A'):  # The menu's fifth row, then the run.
            ui.act(button)
        ui.render()
        loading = self.pixels((20, 96, 600, 287))
        ui.history.summary_job.join(2)
        ui.history.poll()
        ui.render()
        self.assertTrue(loading != self.pixels((20, 96, 600, 287)))
        self.assert_number('20', 115, 164, 52, VIOLET)
        ui.units['speed'] = 'mph'
        ui.render()
        self.assert_number('66', 115, 164, 52, VIOLET)

    def test_claude_confirmation_shows_only_the_reviewed_aggregate(self):
        h = self.activity()
        h.view = 'send'
        h.lines = review(h.summary, [], COVERAGE).text.splitlines()
        self.draw()
        sheet = (0, 44, 640, 389)
        preview = self.pixels(sheet)
        h.selected.path = self.root / 'racebox-20250501-100000-dcba4321.csv'
        h.summary['distance_m'] = 333
        self.draw()
        self.assertTrue(preview == self.pixels(sheet), 'confirmation leaked a session identifier or unrelated value')
        h.summary['oil_max_c'] += 1
        h.lines = review(h.summary, [], COVERAGE).text.splitlines()
        self.draw()
        self.assertTrue(preview != self.pixels(sheet), 'a changed aggregate was not visible before consent')

    def test_goal_scroll_and_vehicle_confirmation_replace_previous_review(self):
        h = self.activity()
        h.view = 'goal'
        prior = dict(h.summary, observed_ms=1_300_000)
        diff = COVERAGE.comparison(prior, h.summary)
        h.lines = goal_lines(COVERAGE, h.summary, diff, None)
        self.draw()
        body = (20, 119, 600, 277)
        comparison = self.pixels(body)
        prior['speed_source'] = 'obd'
        h.lines = goal_lines(COVERAGE, h.summary, COVERAGE.comparison(prior, h.summary), None)
        self.draw()
        self.assertTrue(comparison != self.pixels(body))
        h.lines = goal_lines(COVERAGE, h.summary, [], None)
        self.draw()
        self.assertTrue(comparison != self.pixels(body))
        h.view = 'vehicle'
        h.lines = ['直前の完了記録と同じ車ですか？', '同じ車のときだけ前回と比較します']
        self.draw()
        vehicle = self.pixels(body)
        self.assertTrue(comparison != vehicle)
        h.view = 'advice'
        h.lines = [f'観察 {n}' for n in range(10)]
        self.draw()
        first = self.pixels(body)
        h.offset = 1
        self.draw()
        self.assertTrue(first != self.pixels(body))

    def ghost(self):
        ui = self.ui
        panel = next(i for i, p in enumerate(MODES[1].panels) if p.key == 'ghost')
        ui._enter(1, panel)
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        ui.ghost = SimpleNamespace(
            loaded=True, active=True, confirming=False, status='比較中', name='検証コース',
            valid_from=1735689600, expires_at=1735693200, revision=2, duration_ms=90_000,
            course=SimpleNamespace(xy=[(0, 0), (100, 0), (100, 100), (0, 100)]),
            current=(0, 50), reference=(100, 50), delta=-0.42, elapsed=37.55)
        return ui.ghost

    def test_ghost_same_point_time_is_signed_and_positions_move_independently(self):
        g = self.ghost()
        self.draw()
        self.assert_number('-0.42', 161, 174, 68, LIME)
        current, reference = (341, 201, 63, 44), (536, 201, 63, 44)
        car, other = self.pixels(current), self.pixels(reference)
        g.current, g.delta = (0, 80), 0.73
        self.draw()
        self.assert_number('+0.73', 161, 174, 68, BAD)
        self.assertTrue(car != self.pixels(current))
        self.assertTrue(other == self.pixels(reference))
        g.reference = (100, 80)
        self.draw()
        self.assertTrue(other != self.pixels(reference))

    def test_ghost_marker_stays_on_map_and_reference_finish_is_explicit(self):
        g = self.ghost()
        # A 100 m perimeter and a GPS fix at the edge of the accepted 15 m corridor.
        g.course.xy = [(0, 0), (25, 0), (25, 25), (0, 25)]
        g.current, g.reference = (12, 40), (0, 0)
        self.draw()
        area = (320, 96, 300, 254)
        legend = (460, 355, 160, 38)
        before = self.pixels(legend)
        live = self.pixels(area)
        g.current = (12, -15)
        g.elapsed = 90
        self.draw()
        self.assertTrue(live != self.pixels(area))
        self.assertTrue(before != self.pixels(legend))

    def test_ghost_confirmation_requires_a_visible_distinct_consent_step(self):
        g = self.ghost()
        g.current = g.reference = g.elapsed = g.delta = None
        g.active = False
        g.status = '閉鎖走行の確認待ち'
        self.draw()
        message, keys = (0, 96, 315, 252), (15, 434, 610, 46)
        before, controls = self.pixels(message), self.pixels(keys)
        g.confirming = True
        self.draw()
        self.assertTrue(before != self.pixels(message))
        self.assertTrue(controls != self.pixels(keys))
        g.confirming = False
        self.draw()
        self.assertTrue(before == self.pixels(message))
        self.assertTrue(controls == self.pixels(keys))

    def test_ghost_loss_removes_both_markers_and_expiry_erases_the_course(self):
        g = self.ghost()
        self.draw()
        area = (320, 96, 300, 254)
        live = self.pixels(area)
        self.ui.tm.racebox_connected = False
        self.draw()
        self.assert_number('--', 161, 174, 68)
        held = self.pixels(area)
        self.assertTrue(held != live)
        self.ui.tm.racebox_connected = True
        self.ui.tm.fix = 'NO FIX'
        self.draw()
        self.assertTrue(held == self.pixels(area))
        g.current = g.reference = g.elapsed = g.delta = None
        self.draw()
        self.assertTrue(held == self.pixels(area))
        g.loaded = g.active = False
        g.course = None
        g.status = '期限切れ・再取得してください'
        self.draw()
        self.assertTrue(held != self.pixels(area))
        expired = self.pixels((0, 44, 640, 389))
        g.name = '別のコース'
        self.draw()
        self.assertTrue(expired == self.pixels((0, 44, 640, 389)))

    def test_upload_hint_is_only_available_for_cleanly_closed_sessions(self):
        ui = self.ui
        ui.history.folder = self.root
        session = self.root / 'racebox-20261003-151423-1234abcd.csv'
        session.touch()
        ui.act('R1')
        ui.act('A')
        ui.act('A')
        self.draw()
        footer = (0, 435, 640, 45)
        incomplete = self.pixels(footer)
        ui.act('B')
        ui.act('B')
        session.with_suffix('.closed').touch()
        ui.act('A')
        ui.act('A')
        self.draw()
        self.assertNotEqual(incomplete, self.pixels(footer))

    def test_gps_and_imu_availability_are_independent_without_a_fix(self):
        t = self.ui.tm
        self.draw()
        gps, imu = (287, 9, 54, 25), (402, 9, 54, 25)
        gps_off, imu_off = self.pixels(gps), self.pixels(imu)
        t.racebox_connected = True
        t.lat_g, t.lon_g = 0.1, -0.4
        self.draw()
        searching, imu_live = self.pixels(gps), self.pixels(imu)
        self.assertNotEqual(imu_off, imu_live)
        t.fix = '3D'
        self.draw()
        self.assertEqual(len({gps_off, searching, self.pixels(gps)}), 3)
        self.assertEqual(imu_live, self.pixels(imu))

    def test_secondary_gauges_expire_but_labeled_peaks_are_retained(self):
        ui = self.ui
        ui.hub.samples.put((1, dict(obd_connected=True, speed_obd=73, rpm=5171, map_kpa=140,
                                    baro_kpa=100, intake_c=32, throttle_pct=56), None))
        ui.hub.samples.put((1.2, dict(racebox_connected=True, fix='3D', speed_gnss=73, sats=14,
                                      lat=35.68, lon=139.7, heading=40, lat_g=0.25, lon_g=-0.75), None))
        ui.hub.apply(ui.tm, ui.estimator, 1.2, ui._fix)

        pressure = (40, 245, 305, 65)

        def faces():
            # Boost pressure, shift RPM, engaged gear, compass, G point and trail.
            readings = []
            for mode, panel, rect in ((0, 'boost', pressure), (0, 'shift', (22, 232, 375, 120)),
                                      (0, 'gear', (30, 109, 260, 200)), (GNSS, 'gnss', (20, 100, 297, 307)),
                                      (1, 'g', (40, 110, 285, 305))):
                ui._enter(mode, next(i for i, p in enumerate(MODES[mode].panels) if p.key == panel))
                ui.render()
                readings.append(self.pixels(rect))
            return readings

        live = faces()
        ui.hub.apply(ui.tm, ui.estimator, 3, ui._fix)
        expired = faces()
        self.assertTrue(all(a != b for a, b in zip(live, expired)))
        ui._enter(0, 0)
        ui.act('A')
        ui.render()
        self.assertTrue(self.pixels(pressure) == live[0])
        ui.act('X')
        ui.render()
        self.assertTrue(self.pixels(pressure) == expired[0])

    def test_unit_and_warning_changes_affect_live_readouts(self):
        ui = self.ui
        ui.tm.obd_connected = True
        ui.tm.speed_obd, ui.tm.oil_c = 0, 115
        ui.warn['oil'] = 115
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        ui.render()
        preview = (398, 98, 220, 175)
        metric = self.pixels(preview)
        for button in ('RIGHT', 'DOWN', 'RIGHT'):
            ui.act(button)
        ui.render()
        self.assertTrue(metric != self.pixels(preview))
        ui.act('DOWN')
        ui.act('DOWN')
        self.assertEqual(ui.settings_item.key, 'oil')
        ui.render()
        threshold = (401, 103, 218, 135)
        warning = self.pixels(threshold)
        ui.act('RIGHT')
        ui.render()
        self.assertTrue(warning != self.pixels(threshold))
        ui.act('B')
        ui.tm.speed_obd = 100
        ui.render()
        self.assert_number('62', 205, 220, 137)
        self.assert_number('239', 356, 361, 34, BAD)  # 115 °C: still warning, 1 °C under the new 116.

    def test_route_preview_cannot_show_vehicle_on_a_different_pass(self):
        ui = self.ui
        ui._enter(2, 0)
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        ui.progress['touge'] = 180
        ui.render()
        region = (347, 105, 276, 315)
        first = self.pixels(region)
        ui.act('DOWN')
        ui.render()
        other = self.pixels(region)
        self.assertTrue(first != other)
        ui.progress['touge'] = 250
        ui.render()
        self.assertTrue(other == self.pixels(region))
        ui.act('UP')
        ui.render()
        self.assertTrue(first != self.pixels(region))

    def test_pairing_list_scrolls_to_the_selected_address_and_back(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('devices'))
        ui.render()
        area = (16, 100, 607, 321)
        devices = self.pixels(area)
        ui.hub.found = [('obd', f'01:02:03:04:05:{i:02X}') for i in range(5)]
        ui.act('UP')
        ui.render()
        last = self.pixels(area)
        ui.act('DOWN')
        ui.render()
        self.assertTrue(last != self.pixels(area))
        ui.act('B')
        ui.render()
        self.assertTrue(devices == self.pixels(area))
