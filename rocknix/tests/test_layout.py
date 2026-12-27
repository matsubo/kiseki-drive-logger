# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Every drive, history and settings screen, in each state that changes its text: no text off the
640 × 480 screen, over other text, or squeezed past reading. (The Web panel: test_web_panel.)"""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pygame as pg

from dm_open import MAX_GAP_S
from dm_recording import _elapsed
from drive_mode_ui import DRIVES, GNSS, HISTORY, SETTINGS, STATS, DriveModeUI, MODES, PEAK_PANELS
from dm_core import fmt_laptime
from dm_graph import CHANNELS, Trace
from dm_imu import Capture
from dm_model import Lap
from dm_stats import UNITS, Found, Run, day_of
from dm_web_api import Device, WebError
from layout import Texts


ACTIVE = 'racebox-20261220-101500-abcd1234'
SUMMARY = dict(duration_ms=3_512_000, observed_ms=3_300_000, moving_ms=2_950_000, distance_m=148_320,
               speed_source='gps', coolant_max_c=95, oil_max_c=108)


class LayoutTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'devices.json').write_text(json.dumps({'racebox': 'AA:BB:CC:DD:EE:01', 'obd': 'AA:BB:CC:DD:EE:02'}))
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root)
        self.ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pg.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        self.enterContext(patch('dm_display._inverted', return_value=False))
        self.texts = self.enterContext(Texts())
        self.found = []
        self.logs = self.root / 'logs'
        self.logs.mkdir()
        log = self.ui.hub.log
        log.folder, log.enabled, log.path = self.logs, True, self.logs / f'{ACTIVE}.csv'
        self.ui.history.folder = self.logs
        self.ui.warn = {'oil': 140, 'coolant': 120}  # Above the readings: the key bar shows.
        self.live()

    def live(self, gps=True, obd=True):
        """Every reading at its widest: three-figure speeds and temperatures, long numbers."""
        t = self.ui.tm
        t.racebox_connected, t.obd_connected = gps, obd
        t.fix = '3D' if gps else 'NO FIX'
        t.sats, t.hacc_m, t.sacc_kmh, t.pdop, t.rate_hz = 17, 0.6, 0.3, 1.1, 25.0
        t.heading, t.altitude_m, t.speed_gnss = 90.0, 1120.0, 188.0
        t.lat_g, t.lon_g, t.vert_g = -1.32, -1.18, 1.0
        t.itow_ms, t.utc = 100000, datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
        t.g_trail[:] = [(0.02 * i, -0.012 * i) for i in range(16)]
        t.peak_lat_right, t.peak_lat_left, t.peak_accel, t.peak_brake, t.peak_total = 1.71, 1.64, .88, 1.32, 1.93
        if obd:
            t.speed_obd, t.rpm = 188.0, 7188.0
            t.coolant_c, t.oil_c, t.intake_c, t.voltage_v = 108.0, 118.0, 61.0, 14.1
            t.map_kpa, t.baro_kpa, t.throttle_pct = 240.0, 101.0, 100.0
            t.peak_rpm, t.peak_speed, t.peak_boost = 7188.0, 188.0, 1.82
            t.peak_oil_c, t.peak_coolant_c = 118.0, 108.0
        else:
            t.speed_obd = t.rpm = t.coolant_c = t.oil_c = t.intake_c = t.voltage_v = None
            t.map_kpa = t.baro_kpa = t.throttle_pct = None
        t.gear = 6 if obd else 0
        if not gps:
            t.speed_gnss = t.hacc_m = t.sats = None

    def shot(self, name):
        self.texts.clear()
        self.ui.render()
        self.found += [f'{name}: {fault}' for fault in self.texts.faults()]

    def tearDown(self):
        self.assertEqual(self.found, [], "\n".join(self.found))

    def test_every_drive_panel_with_and_without_readings_peaks_bands_and_overlays(self):
        ui = self.ui
        for m, mode in enumerate(MODES[:SETTINGS]):
            for p, panel in enumerate(mode.panels):
                if panel.key in ('history', 'web', 'ghost'):
                    continue  # Below, and the Web panel in test_web_panel.
                ui._enter(m, p)
                name = f'{mode.key}/{panel.key}'
                for gps, obd in ((True, True), (False, True), (True, False), (False, False)):
                    self.live(gps, obd)
                    self.shot(f'{name} gps={gps} obd={obd}')
                self.live()
                if panel.key in PEAK_PANELS:
                    ui.act('A')
                    self.shot(f'{name} max')
                    ui.show_max = False
                ui.say('記録エラー・カードを確認')
                self.shot(f'{name} toast')
                ui.toast = ('', 0)
                ui.warn = {'oil': 100, 'coolant': 100}
                self.shot(f'{name} temperature band')
                ui.warn = {'oil': 140, 'coolant': 120}
                ui.hot.clear()
                if mode.key == 'street':
                    ui.camera = (1850, 100, False, 0)
                    ui.tm.speed_gnss = 188.0
                    self.shot(f'{name} camera band over the limit')
                    ui.camera = None
                ui.hub.log.enabled = False
                self.shot(f'{name} recording stopped')
                ui.hub.log.folder = None
                self.shot(f'{name} no card')
                ui.hub.log.folder, ui.hub.log.enabled = self.logs, True
                for trouble in ('stalled', 'failed', 'full', 'halted'):
                    ui.hub.log.error, ui.hub.log.trouble = True, trouble
                    self.shot(f'{name} card {trouble}')
                ui.hub.log.error, ui.hub.log.trouble = False, None
                ui.hub.link.update(racebox='reconnecting', obd='reconnecting')
                self.shot(f'{name} reconnecting')
                ui.hub.link.update(racebox='connected', obd='connected')
                with patch.object(type(ui.auto), 'link_days', property(lambda auto: 7)):
                    ui.tm.speed_gnss = ui.tm.speed_obd = 0
                    self.shot(f'{name} link expiry')
                    self.live()
                for held in (.5, 2):
                    ui.chord_at = time.monotonic() - held
                    self.shot(f'{name} L2+R2 held {held} s')
                ui.chord_at = None
                self.paused(name)
        ui.quitting = 0
        self.shot('quit')
        ui.open.id, ui.open.paused, ui.open._last = 'a' * 32, True, _elapsed()
        self.shot('quit from a pause')
        ui.quitting = None
        for enter in (lambda: ui._enter(SETTINGS, 0), lambda: ui._enter(HISTORY), lambda: setattr(ui, 'menu_open', True)):
            enter()
            self.shot(f'paused in {ui.panel.key}')
            self.assertIn('一時停止中', [string for string, *_ in self.texts.boxes])
        ui.menu_open = False

    def paused(self, name):
        """A pause as it begins, near its end, without its card, driven in, and with L2+R2 held."""
        ui, now = self.ui, _elapsed()
        ui.open.id, ui.open.paused, ui.open._last = 'a' * 32, True, now
        self.shot(f'{name} paused')
        self.assertIn('一時停止中', [string for string, *_ in self.texts.boxes], name)
        ui.open._last = now - MAX_GAP_S + 700
        self.shot(f'{name} pause nearly over')
        ui.open._last = now
        ui.hub.log.folder = None
        self.shot(f'{name} paused without a card')
        ui.hub.log.folder = self.logs
        ui._moving_at = -math.inf
        ui.unrecorded_ok = True
        self.shot(f'{name} driving paused')
        ui._moving_at, ui.unrecorded_ok = None, False
        for held in (.5, 2):
            ui.chord_at = time.monotonic() - held
            self.shot(f'{name} paused, L2+R2 held {held} s')
        ui.chord_at = None
        ui.open.id, ui.open.paused = None, False

    def test_places_over_street_with_a_camera_ahead(self):
        ui = self.ui
        self.sessions()
        ui._enter(0)
        for place in (HISTORY, GNSS):
            ui._enter(place)
            for warning in ((1850, 100, False, 0), (30, 100, False, 0)):
                ui.camera = warning
                self.shot(f'{MODES[place].key} camera {warning[0]} m over the limit')
            ui.camera = None

    def test_graph_lines_in_every_unit_an_absent_reading_and_the_list(self):
        ui = self.ui
        ui._enter(0, [p.key for p in DRIVES[0].panels].index('graph'))
        now, extremes = time.monotonic(), ((7188.0, 240.0, 188.0, -1.32), (650.0, 21.0, 0.0, 1.71))
        for i in range(60):
            t, (t.rpm, t.map_kpa, t.speed_gnss, t.lat_g) = ui.tm, extremes[i % 2]
            for source in ('racebox', 'rpm', 'map_kpa', 'coolant_c', 'oil_c', 'intake_c', 'voltage_v'):
                ui.traces.add(now - 30 + i / 2, t, source)
        channels = list(CHANNELS)
        for units in ({}, {'speed': 'mph', 'temp': '°F', 'pressure': 'psi'}, {'pressure': 'kPa'}):
            ui.units.update(units)
            for first in range(0, len(channels), 3):
                six = (channels + channels)[first:first + 6]
                ui.graph['street'] = [[key, span] for key, span in zip(six, (900, 300, 60) * 2)]
                self.shot(f'graph {six} {units}')
            ui.act('A')
            self.shot(f'graph list {units}')
            ui.act('B')
        ui.tm.obd_support = {'oil_c': False}
        ui.traces.add(now, ui.tm, 'rpm')
        ui.graph['street'] = [['oil_c', 900], ['intake_c', 900], ['boost_bar', 60]] * 2
        ui.traces._traces.update({key: Trace(1) for key in channels})  # Nothing received of any.
        self.shot('graph absent')

    def test_every_button_on_every_screen_draws_whole(self):
        ui = self.ui
        self.sessions()
        today = day_of(time.time())
        self.statistics(Run(today, 60_000), Run(today - 400, 7_200_000, 104_000, 6_500_000, 118.2), Run(today, pending=True))
        buttons = ('A', 'B', 'X', 'Y', 'L1', 'R1', 'L2', 'R2', 'UP', 'DOWN', 'LEFT', 'RIGHT', 'SELECT', 'START')
        # Drawing after each press is the point: no search, pairing, sending or card change is started.
        self.enterContext(patch.object(ui.hub, 'act'))
        self.enterContext(patch.object(ui, '_change_log', return_value=True))
        self.enterContext(patch.object(ui.web, '_run'))
        for m, mode in enumerate(MODES):
            for p, panel in enumerate(mode.panels):
                for button in buttons:
                    for menu in (False, True):
                        session = self.logs / 'racebox-20261220-083012-1a2b3c4d.csv' if panel.key == 'web' else None
                        ui._enter(m, p, session)
                        ui.toast, ui.quitting = ('', 0), None
                        if menu:
                            ui.act('SELECT')
                        ui.act(button)
                        ui.toast = ('', 0)
                        self.shot(f'{mode.key}/{panel.key} {"menu " if menu else ""}{button}')
        ui.quitting = None

    def test_navigator_every_mode_and_panel_column(self):
        ui = self.ui
        ui.act('SELECT')
        self.sessions()
        for cursor in range(len(MODES)):
            ui.menu_cursor, ui.menu_panel = cursor, None
            self.shot(f'navigator {MODES[cursor].key}')
            if cursor < len(DRIVES):
                ui.menu_panel = len(MODES[cursor].panels) - 1
                self.shot(f'navigator {MODES[cursor].key} panels')

    def test_lap_drag_and_ghost(self):
        ui = self.ui
        ui._enter(1, 0)
        t = ui.timer
        t.laps = [Lap(1, 62.418, [20.11, 21.30, 21.01]), Lap(2, 61.905, [19.98, 21.02, 20.91])]
        t.lap_no, t.now, t.lap_start, t.valid = 13, 1000.0, 958.8, True
        t.sector_idx, t.cur_sectors, t.sector_start = 1, [20.05], 978.85
        self.shot('lap timing')
        t.valid = False
        self.shot('lap invalid')
        ui._enter(3, 0)
        for state in ('wait', 'ready', 'run'):
            ui.drag.state = state
            self.shot(f'drag {state}')
        ui._enter(1, [p.key for p in MODES[1].panels].index('ghost'))
        self.shot('ghost empty')
        ui.ghost = SimpleNamespace(
            loaded=True, active=True, confirming=False, status='比較中', name='富士スピードウェイ 本コース 12/20 午前 A',
            valid_from=1735689600, expires_at=1735693200, revision=12, duration_ms=90_000,
            course=SimpleNamespace(xy=[(0, 0), (100, 0), (100, 100), (0, 100)]),
            current=(0, 50), reference=(100, 50), delta=-10.42, elapsed=97.55,
            pause=lambda: None, tick=lambda: None, clear=lambda: None)
        self.shot('ghost live')
        ui.ghost.confirming = True
        self.shot('ghost confirming')

    def test_ghost_received_and_refused_by_an_older_web(self):
        ui = self.ui
        ui._web(item='ghost')
        web = ui.web
        with self.assertRaises(WebError) as refused:
            Device().fetch_ghost(None, None, None)  # Nothing announced kiseki.ghost/2.
        web.screen, web.message = 'error', str(refused.exception)
        self.shot('web ghost refused')
        drawn = [string for string, *_ in self.texts.boxes]
        self.assertIn(web.message, drawn)
        self.assertFalse([string for string in drawn if '再送' in string or 'やり直して' in string])  # No retry helps.
        web.ghost = SimpleNamespace(
            loaded=True, name='富士スピードウェイ 本コース 12/20 午前 A', duration_ms=90_000,
            valid_from=1735689600, expires_at=1735693200, tick=lambda: None, clear=lambda: None)
        web.screen, web.message = 'ghost', ''
        self.shot('web ghost received')

    def sessions(self):
        def run(stem, size, *, closed=True, laps=None, recovered=False, sent=False):
            (self.logs / f'{stem}.csv').write_bytes(b'x' * size)
            (self.logs / f'{stem}.obd.csv').write_bytes(b'x' * (size // 4))
            if closed:
                (self.logs / f'{stem}.closed').write_text('0' * 32)
            if laps:
                (self.logs / f'{stem}.laps.csv').write_text(
                    'lap,time_s,s1,s2,s3\n' + '\n'.join(f'{i},{61 + i / 10:.3f},20.11,21.30,{19.59 + i / 10:.2f}'
                                                       for i in range(1, laps + 1)) + '\n')
            if recovered:
                (self.logs / f'{stem}.recovered').write_text('')
            if sent:  # Received without position: 送り直し can add it.
                (self.logs / f'{stem}.web.jsonl').write_text(json.dumps(
                    {'id': '0195a1b2-0000-7000-8000-000000000001', 'duplicate': False,
                     'sent_utc': '2026-12-19T09:00:00Z', 'kind': 'detail', 'schema': 'glt.device-recording/1',
                     'position': False, 'utc': False, 'stride': 5}) + '\n')

        run(ACTIVE, 380_000, closed=False, laps=6)
        run('racebox-20261220-083012-1a2b3c4d', 1_900_000)
        run('racebox-20261218-090000-aa11bb22', 28_850_000, laps=12, sent=True)
        for beside in ('advice.txt', 'goal.json', 'vbo'):
            (self.logs / f'racebox-20261218-090000-aa11bb22.{beside}').write_text('')
        run('racebox-20261217-201100-ee55ff66', 3_300_000, recovered=True)
        self.ui.stats.collector.found = Found(tuple(
            (self.logs / f'{stem}.csv', Run(0, 35_999_000, 1_234_560, 35_000_000, 188.0))
            for stem in ('racebox-20261220-083012-1a2b3c4d', 'racebox-20261217-201100-ee55ff66')))

    def statistics(self, *runs):
        self.ui.stats.collector.found = Found(tuple((Path(f'{i}.csv'), run) for i, run in enumerate(runs)))
        self.ui.stats._view = None

    def test_statistics_at_their_longest_with_values_missing_and_work_left(self):
        ui = self.ui
        today = day_of(time.time())
        year = Run(today, 1_834 * 3_600_000 + 59 * 60_000, 98_765_432, 1_834 * 3_600_000, 288.8)
        cases = {'none': (), 'parked': (Run(today, 45_000, 0, 0, 0.0),), 'short': (Run(today, 45_000, 950, 40_000, 88.8),),
                 'year': (year, year), 'missing': (year, *[Run(today)] * 120), 'no values': (Run(today, 60_000),),
                 'pending': (year, Run(today - 800), *[Run(today, pending=True)] * 1200)}
        ui._enter(HISTORY, STATS)
        for units in ('km/h', 'mph'):
            ui.units['speed'] = units
            for name, runs in cases.items():
                for unit in UNITS:
                    ui.stats.unit, ui.stats.day = unit, None
                    self.statistics(*runs)
                    self.shot(f'statistics {name} {unit} {units}')
                    ui.stats.day = day_of(datetime(2026, 12, 29, tzinfo=timezone.utc).timestamp()) - 28 * 365
                    self.shot(f'statistics {name} {unit} {units} long ago')
        ui.stats.unit, ui.stats.day = 'day', None
        self.statistics(*cases['pending'])
        ui.hub.log.enabled = True  # Its path is set: writing.
        self.shot('statistics waiting for the recording')
        ui.hub.log.enabled = False
        self.shot('statistics waiting for a send')
        ui.stats.collector.allowed = True
        self.shot('statistics being added up')
        ui.stats.collector.found, ui.stats._view = None, None
        self.shot('statistics not read yet')

    def test_history_list_details_and_reviews(self):
        ui, h = self.ui, self.ui.history
        ui._enter(HISTORY)
        self.shot('history empty')
        self.sessions()
        ui._enter(HISTORY)
        h.resend = True  # The Web takes 送り直し.
        for i in range(len(h.entries)):
            h.index = i
            self.shot(f'history list {i}')
        for i, entry in enumerate(h.entries):
            h.cancel_summary()
            h.index, h.view, h.offset = i, 'detail', 0
            h.summary = SUMMARY if 'closed' in entry.parts else None
            self.shot(f'history detail {entry.path.stem}')
            if entry.laps:
                drawn = [string for string, *_ in self.texts.boxes]
                self.assertEqual((drawn.count('理論'), fmt_laptime(entry.theoretical) in drawn), (1, True))
            if len(entry.laps) > 4:
                h.offset = len(entry.laps) - 4
                self.shot(f'history detail {entry.path.stem} last laps')
        h.index = 1
        for view in ('delete', 'finish'):
            h.view = view
            self.shot(f'history {view}')
        h.view, h.lines, h.offset = 'send', [f'項目 {i}：値 {i * 1.5:.1f}' for i in range(14)], 0
        self.shot('history send review')
        h.view = 'advice'
        self.shot('history advice')
        h.view = 'analyzing'
        self.shot('history analyzing')
        h.view, h.lines = 'vehicle', ['前回：2026/12/18 09:00  ZC33S', '同じ車ですか？']
        self.shot('history vehicle')
        h.view, h.lines = 'goal', ['ブレーキを遅らせる', '最大減速 G を上げる', '今回  最大減速 0.82 G',
                                   '前回  2026/12/18', '0.78 G', '0.82 G', '+0.04 G', '同じ車・同じ条件でのみ比較']
        self.shot('history goal')


    def test_without_oil_temperature_in_every_unit(self):
        ui = self.ui
        ui._no_oil(True)
        for units in ({}, {'speed': 'mph', 'temp': '°F', 'pressure': 'psi'}):
            ui.units.update(units)
            ui._enter(0, 1)
            for obd in (True, False):
                self.live(obd=obd)
                self.shot(f'dash without oil {units} obd={obd}')
            self.live()
            ui.act('A')
            self.shot(f'dash without oil {units} max')
            ui._enter(SETTINGS, ui._settings_panel('vehicle'))
            for row in range(len(ui.settings_items())):
                ui.row['vehicle'] = row
                self.shot(f'vehicle without oil {units} {ui.settings_item.key}')

    def test_every_settings_row(self):
        ui = self.ui
        settings = len(MODES) - 1
        for group in ('record', 'devices', 'vehicle', 'info'):
            ui._enter(settings, ui._settings_panel(group))
            for row in range(len(ui.settings_items())):
                ui.row[group] = row
                self.shot(f'settings {group} {ui.settings_items()[row].key}')
        ui._enter(settings, ui._settings_panel('devices'))
        ui.hub.leveling = SimpleNamespace(pitch_deg=-12.4, roll_deg=-10.8, heading_deg=-179.6, gravity=(0, 0, 1))
        for auto in (True, False):
            ui.zero_auto = auto
            for at in (None, time.time(), time.time() - 5 * 86400):
                ui.zero_at = at
                for stops in (1, 5):
                    ui.zero.stops.extend([(0, 0, 1)] * stops)
                    for row in (0, 1, 2):
                        ui.row['devices'] = row
                        self.shot(f'devices zeroed auto={auto} at={at} stops={stops} row={row}')
                    ui.zero.stops.clear()
                ui._enter(0, [p.key for p in DRIVES[0].panels].index('g'))
                self.shot(f'g panel zeroed auto={auto} at={at}')
                ui._enter(settings, ui._settings_panel('devices'))
        ui.hub.capture = Capture(0)
        ui.zero_message = '測定中…  動かさないでください'
        self.shot('devices measuring')
        ui.hub.capture, ui.zero_message = None, ''
        ui.hub.found, ui.hub.selection = [('racebox', 'AA:BB:CC:DD:EE:01'), ('obd', 'AA:BB:CC:DD:EE:02')], 1
        self.shot('devices found')
        ui.hub.found = []
        for confirm in ('unpair', 'unzero', 'unzero_auto'):
            ui.confirm = confirm
            self.shot(f'devices confirm {confirm}')
        ui.confirm = None
