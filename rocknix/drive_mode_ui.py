#!/usr/bin/env python3
# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""KISEKI live instruments for the RG40XX H on ROCKNIX."""
import sys

if __name__ == '__main__':
    # Errors reach stderr (KISEKI.sh's log on TF1) as types and places, never messages.
    import dm_fault
    dm_fault.install()
    # The opening image goes up first: the imports and init below take seconds on the H700.
    from dm_splash import Splash
    SPLASH = Splash(windowed='--window' in sys.argv[1:])

import argparse
import csv
import math
import os
import signal
import json
import time
from dataclasses import dataclass, replace
from pathlib import Path

import pygame
from pygame._sdl2 import controller

from glt.display_idle import Inhibitor
from dm_card import CardWatch, DiskLight
import dm_fault
from dm_core import HERE, H, W, UNIT_CHOICES, T, Icon, conv_temp, fmt_drive
from dm_display import LIST_ROWS, Display
from dm_drag import DragMeter
from dm_imu import CAPTURE_S, STOPS, AutoZero, Capture, Leveling
from dm_cameras import ON_PATH_M, CameraAlerts, CameraBeeps, speeding
from dm_ghost import Ghost
from dm_graph import ALL, CHANNELS, LANES, SPANS, Traces
from dm_live import RECORD_RATES, SensorHub
import dm_open
import dm_pids
from dm_open import CHORD_HOLD_S, END_HOLD_S, PAUSE_ENDS_S, OpenSession
from dm_smooth import Readouts
from dm_sessions import CONFIRM_DELAY, SessionBrowser, count_runs
from dm_sound import Speaker
from dm_stats import UNITS, Stats, day_of
from dm_timing import PositionTimer, project_pass
from dm_model import GearEstimator, GearSetup, LapTimer, Telemetry, load_courses
from dm_obd import FIELDS as OBD_FIELDS
from dm_own import OwnCourses, place
from dm_storage import destination
import dm_update_panel
from dm_web import WebPanel
from dm_recording import MAX_VALUES, _directory, _elapsed, write_session
from dm_web_api import VISIBILITIES, announced_more, announced_values, replace_supported
from dm_web_auto import FORMATS as AUTO_FORMATS
from dm_vehicle import VEHICLE


@dataclass(frozen=True)
class Panel:
    key: str
    label: str
    title: str
    icon: str


@dataclass(frozen=True)
class Item:
    """One settings row. ←→ changes a value, A runs the item's action, X releases (confirmed)."""
    key: str
    label: str
    value: str = ''
    change: bool = False
    a: str = ''
    x: str = ''


@dataclass(frozen=True)
class Notice:
    """Large words over any screen, for `seconds` from when they first show. `key`: what B does then, on a driving screen,
    or a line more."""
    title: str
    detail: str
    color: tuple
    seconds: float = 2
    sound: str = ''
    key: str = ''


WAITING = Notice('記録を待っています', 'カードがありません', T.crit, 10, 'chime')
ENDING = Notice('一時停止中です', 'まもなく 3 時間です。再開しなければ記録を終了します', T.pause, 20, 'chime')


@dataclass(frozen=True)
class Mode:
    key: str
    label: str
    icon: str
    color: tuple
    panels: tuple[Panel, ...]
    about: tuple[str, ...] = ()  # A place on its own: what the menu says of it, in place of its panels.


GEAR = Panel('gear', 'ギアポジション', 'GEAR', Icon.GEAR)
FORCE = Panel('g', '前後・左右 G', 'G-FORCE', Icon.G)
COURSE = Panel('course', 'コース選択', 'COURSE', Icon.MAP)
GRAPH = Panel('graph', 'グラフ', 'GRAPH', Icon.GRAPH)
# The driving modes hold instruments only (L2/R2 between them, L1/R1 between modes).
DRIVES = (
    Mode('street', 'ストリート', Icon.STREET, T.accent, (
        Panel('boost', 'ブースト計', 'BOOST', Icon.BOOST),
        Panel('dash', '速度・タコメーター', 'DRIVE', Icon.DASH),
        Panel('shift', 'シフトインジケーター', 'SHIFT', Icon.RPM), FORCE, GEAR, GRAPH)),
    Mode('circuit', 'サーキット', Icon.CIRCUIT, T.cold, (
        Panel('lap', 'ラップタイマー', 'LAP TIMER', Icon.TIMER), GEAR, FORCE,
        Panel('ghost', 'ゴースト', 'GHOST', Icon.TIMER), COURSE, GRAPH)),
    Mode('touge', '峠', Icon.TOUGE, T.touge, (COURSE, FORCE, GRAPH)),
    Mode('drag', 'ドラッグ', Icon.DASH, T.drag, (
        Panel('drag', '発進加速・ブレーキ', 'DRAG', Icon.TIMER), FORCE, GRAPH)),
)
# The left menu: the driving modes, then the places on their own. A place opens over any screen and B
# goes back to it (DriveModeUI.trail); what the car is doing stays with the last driving mode.
MODES = DRIVES + (
    # The header's face has no kana: English. Panel 1 is a run's sending, opened with Y on its detail;
    # panel 2 (STATS) the statistics, beside the list: L2/R2 between 一覧, 今日, 週, 月 and 年.
    Mode('history', '走行履歴', Icon.LIST, T.best, (
        Panel('history', '走行履歴', 'RUNS', Icon.LIST), Panel('web', 'Web 送信', 'WEB', Icon.LINK),
        Panel('stats', '統計', 'STATS', Icon.GRAPH)),
        ('記録した走行の一覧と詳細', '統計・送信・目標・前回比・削除もここで')),
    Mode('gnss', '衛星状態', Icon.GNSS, T.ok, (Panel('gnss', 'GPS 衛星状態', 'SATELLITES', Icon.GNSS),),
         ('ラップ計測に使える精度か', '衛星の数・水平精度・更新頻度など')),
    # Groups by intent, most frequent first. L2/R2 between groups, ↑↓ items, ←→ values,
    # A the item's action, X its release (always confirmed), B / Y back to where it was opened.
    Mode('settings', '設定', Icon.SETTINGS, T.warn, (
        Panel('record', '記録', 'RECORDING', Icon.LIST),
        Panel('devices', '接続機器', 'DEVICES', Icon.LINK),
        Panel('web', 'KISEKI Web', 'WEB', Icon.LINK),
        Panel('vehicle', '車両・表示', 'VEHICLE', Icon.TIRE),
        Panel('info', '情報', 'INFO', Icon.INFO)),
        ('設定だけを並べた画面', '記録・接続機器・KISEKI Web・車両・情報')),
)
HISTORY, GNSS, SETTINGS = range(len(DRIVES), len(MODES))
STATS = 2  # Of 走行履歴's panels.
# GPS and G recording rate (Hz) per drive mode, until the owner picks another under 記録.
# Settings from 0.7.2 and older have none: ストリート moves from its fixed 1 Hz to 5 Hz.
RECORD_HZ = {'street': 5, 'circuit': 25, 'touge': 25, 'drag': 25}
PEAK_PANELS = ('boost', 'dash', 'shift', 'g')
GEAR_FIELDS = ('tire', 'calib', 'tolerance', 'min_speed_kmh', 'shift_rpm', 'redline_rpm')
# L2 and R2 held together for CHORD_HOLD_S start the recording. While it is on they pause it, and go on from a
# pause, as they are let go after that long; held for END_HOLD_S they end it. A release shorter than RELEASE_S is a
# button that bounces: the hold goes on. A lone L2 or R2 acts on release, or after CHORD_WINDOW_S without the other;
# a chord begun sooner drops it.
RELEASE_S = .1
CHORD_WINDOW_S = .15
# History views where the chord may record: never in a confirmation, a consent or a goal choice.
CHORD_HISTORY = ('list', 'detail', 'advice')
# A temperature warning starts at its threshold and ends only this far (°C) below it: oil wandering
# 114↔115 °C must not flash the band on and off.
HEAT_CLEAR_C = 2
# It sounds as it starts, and again each time it is this much (°C) hotter.
HEAT_STEP_C = 5
# Recording on, but its position (or every input) gone this long (s): a band, and a chime once. Not
# for a gap of a few seconds, nor before there was a position (or an input) unless already moving.
LOSS_GRACE_S = 5
# ストリート passes tunnels: while the RaceBox is connected and merely without a fix, the band says so and
# the chime waits this long (s).
TUNNEL_S = 180
LOST = ('position', 'nothing')  # Recording without a position, or without any input.
# A: peaks in place of the live readings, for this long (s) at most. Left on, they pass for now.
MAX_VIEW_S = 10
# Y on the minimal screen: a panel that fails within this long (s) gives way to the next one.
RETRY_S = 1
# From the line on the lap just done is the largest on the lap timer, for this long (s).
LAP_SHOWN_S = 5
# After card trouble the recorder goes on in a new file by itself (dm_recording): said for this long.
# What the car is read for beside the gauges, where it is not all of it (SensorHub.extras_state).
_CAR = {'reduced': '一部を減らし中', 'paused': '休止中', 'over': '停止中', 'file': '計器だけ'}
RESUMED, RESUMED_S = '記録を新しいファイルで再開しました', 10
HOW_TO_START = 'L2+R2 を 1 秒押すと記録開始'
# Once, before the first of them goes, where auto-send was turned on by a version that did not say so.
FILES_NOTICE = Notice('記録ファイルも保存', '記録ファイルもそのまま Web に保存します', T.cold, 12,
                      key='やめるには 設定 → KISEKI Web → 自動送信')
# Driving at MOVING_KMH for MOVING_S with nothing recorded: a warning, again every REMIND_S, until he starts or
# says B for this drive. A drive is over after PARKED_S without moving. The same in a pause; but one he makes while
# driving is meant: the first warning then comes after REMIND_S.
MOVING_KMH, MOVING_S, REMIND_S, PARKED_S = 10, 10, 60, 600
DRIFT_KMH = 30  # From here on the car moves by the GPS, whatever an OBD that answers 0 says.
# OpenStreetMap's, which goes before our own.
CAMERA_LISTS = [HERE / 'cameras.json', HERE / 'cameras-own.json']
REMOVED_CAMERAS = HERE / 'cameras-removed.json'  # In the first list, but taken down: no warning.
# A circuit whose line passes this close (m) to the car is where it is: from its paddock, too.
HERE_M = 300
# While a recording waits for its card, or its clock is in doubt (dm_open): looked at this often (s).
LOOK_S = 5
# When a G zero was measured, as the settings may say it: from 2020 on.
ZERO_SINCE = 1_577_836_800


class DriveModeUI:
    storage_choices = ('TF2  拡張カード', 'TF1  システムカード')
    TRIGGERS = {pygame.CONTROLLER_AXIS_TRIGGERLEFT: 'L2', pygame.CONTROLLER_AXIS_TRIGGERRIGHT: 'R2'}
    PAD_BUTTONS = {
        pygame.CONTROLLER_BUTTON_A: 'A', pygame.CONTROLLER_BUTTON_B: 'B',
        pygame.CONTROLLER_BUTTON_X: 'X', pygame.CONTROLLER_BUTTON_Y: 'Y',
        pygame.CONTROLLER_BUTTON_LEFTSHOULDER: 'L1', pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: 'R1',
        pygame.CONTROLLER_BUTTON_DPAD_UP: 'UP', pygame.CONTROLLER_BUTTON_DPAD_DOWN: 'DOWN',
        pygame.CONTROLLER_BUTTON_DPAD_LEFT: 'LEFT', pygame.CONTROLLER_BUTTON_DPAD_RIGHT: 'RIGHT',
        pygame.CONTROLLER_BUTTON_START: 'START', pygame.CONTROLLER_BUTTON_BACK: 'SELECT',
    }
    KEYS = {
        pygame.K_UP: 'UP', pygame.K_DOWN: 'DOWN', pygame.K_LEFT: 'LEFT', pygame.K_RIGHT: 'RIGHT',
        pygame.K_RETURN: 'A', pygame.K_BACKSPACE: 'B', pygame.K_x: 'X', pygame.K_y: 'Y',
        pygame.K_w: 'L2', pygame.K_e: 'R2', pygame.K_TAB: 'SELECT', pygame.K_ESCAPE: 'START', pygame.K_q: 'START',
    }

    def __init__(self, windowed: bool = False, config_dir: Path | None = None, splash=None):
        if config_dir is None:
            config_dir = Path(os.environ.get('KISEKI_CONFIG_DIR') or '/storage/.config/kiseki')
        pygame.init()
        controller.init()
        self.pads = {}
        self.held_triggers = set()
        self.pending = None  # (L2 or R2, deadline): a lone trigger, until it is known not to begin a chord.
        self.chord_at = None  # When L2 and R2 were both down, while that hold can still act on the recording.
        self._chord_till = 0.0  # When both were last seen down in it.
        self._chord_loose = None  # When one was let go: for RELEASE_S the hold may still go on.
        self._chord_from = None  # self.phase as it began.
        self.chord_spent = False  # The hold acted or was cut off: no other until both are released.
        self.stick_key = None
        self.stick_repeat = 0
        for i in range(controller.get_count()):
            self._open_pad(i)
        # The opening image stays in the window until run() flips the first full frame over it.
        self.splash = splash
        if splash is None:
            self.screen = pygame.display.set_mode((W, H), 0 if windowed else pygame.FULLSCREEN)
            pygame.display.set_caption('KISEKI')
            pygame.mouse.set_visible(False)
        else:
            self.screen = splash.screen
            splash.pump()
        self.display = Display(self.screen)
        self.running = True
        self.mode_idx = self.last_drive = 0
        self.trail = []  # The places open over the driving mode, by index in MODES, the shown one last.
        self.panel_idx = {m.key: int(m.key == 'street') for m in MODES}
        self.menu_open = False
        self._runs = None  # (runs on the card, the newest's date) for the menu, read once an opening.
        self.menu_cursor = 0
        self.menu_panel = None
        self.show_max = False
        self.max_at = 0  # When A turned show_max on.
        self.toast = ('', 0)
        self.units = {name: choices[0] for name, choices in UNIT_CHOICES.items()}
        self.warn = {'oil': VEHICLE.oil_warning_c, 'coolant': VEHICLE.coolant_warning_c}
        self.hot = set()  # Keys of self.warn now warning: see _heat.
        self._heat_next = {}  # Key: the temperature at which its warning sounds next, until it is over.
        self._heat_due = False  # A warning is to sound.
        self.heat_sound = True  # 車両・表示: whether they do.
        self.no_oil = False  # The car said it has no oil temperature: nothing on screen names it. See _no_oil.
        # The recording's trouble while it lasts: 'nocard', 'error' or the writer's (writer_state),
        # 'position' or 'nothing'. See _watch.
        self.recording_problem = None
        self._lost_at = None  # When the position (or every input) went, while still gone.
        self._lost_shown = False  # recording_problem said so: kept through stops until it is back.
        self._linked_at = -math.inf  # When the RaceBox was last connected.
        self._had_fix = self._had_input = False
        self._chimed = None  # The problem the chime last sounded for, until it clears.
        self.linked = set()  # Receivers ('racebox', 'obd') connected at some point in this run.
        self._retry = None  # (when, panels tried) after Y on the minimal screen: see _next_panel.
        self.camera_flash = True  # 車両・表示: invert the screen while a camera warning lasts.
        self.fuel_data = True  # 接続機器: read all the car gives over OBD, not the gauges alone. Named as in 0.8.2.
        self.car_list = None  # 接続機器: the first row shown of what the car gives, while its list is open.
        self.camera_sound = True  # 車両・表示: beep while a camera warning lasts.
        self.setup = GearSetup()
        # 記録 opens on 記録先, where A only applies a pending card change.
        self.row = {'record': 1, 'devices': 0, 'vehicle': 0, 'info': 0}
        self.confirm = None
        self.confirm_at = 0
        self.quitting = None  # When START asked 「KISEKI を終了しますか？」 (monotonic), until answered.
        self.stop_window = (0, 0)  # A second A inside it stops the recording.
        self.config = config_dir / 'settings.json'
        self.courses = {'circuit': [], 'touge': []}
        courses = load_courses()
        if splash is not None:
            splash.pump()
        for route in courses:
            self.courses[route.kind].append(route)
        self.course = {kind: routes[0] for kind, routes in self.courses.items()}
        self.here = None  # The circuit that the car was at as コース選択 opened.
        self.ghost = Ghost(courses=courses)
        self.own = OwnCourses(config_dir, self.ghost.forbids)
        self._own = self.own.courses  # As far as they are in the list of circuits.
        self.courses['circuit'][:0] = self._own
        self.storage_index = 0
        # The G zero: kept by itself (自動) or set with A alone (手動); see 接続機器.
        self.zero_auto = True
        self.zero = AutoZero()
        self.zero_at = None  # When it last took a measured value (wall clock), if known.
        self.zero_message = ''
        self.auto_choice, self.auto_visibility = 'off', 'private'
        self.auto_quick = False  # AutoSender.quick
        self.web_manual = None  # WebPanel.manual
        self.record_hz = dict(RECORD_HZ)
        # グラフ: each driving mode's six lines ([reading, span]), the one ↑↓ chose, and the row in the
        # list of readings while A has it open.
        self.graph = {mode: [list(lane) for lane in lanes] for mode, lanes in LANES.items()}
        self.graph_lane, self.graph_pick = 0, None
        self._load()
        self.storage_cursor = self.storage_index
        self.course_cursor = {k: self.routes(k).index(c) for k, c in self.course.items()}
        self.tm = Telemetry()
        self.estimator = GearEstimator(self.setup)
        self.timer = LapTimer(self.course['circuit'])
        folder, device = destination(self.storage_index)
        # He starts and stops a recording, nothing else does: stopped, unless one he started was cut off.
        self.open = OpenSession(config_dir)
        restored = self.open.restore()
        self.hub = SensorHub(config_dir, folder, device=device, max_values=announced_values(config_dir) or MAX_VALUES,
                             enabled=self.open.id is not None, session=self.open.id, paused=self.open.paused)
        self.notice = (Notice('一時停止中です', '前回の続きです。再開は L2+R2 を 1 秒', T.pause, 8, 'low') if self.open.paused else
                       Notice('記録を続けています', '前回の続きです。終了は L2+R2 を 3 秒', T.ok, 6, 'beep') if self.open.id else
                       Notice('記録していません', HOW_TO_START, T.warn, 6))
        if self.open.id and not self.open.paused and folder is None:
            self.notice = WAITING
        self._ending = False  # That the pause ends it soon was said.
        self._lap_cut = False  # Some of the lap under way was driven in a pause.
        self._lap_day = None  # The day (dm_stats.day_of) of the newest lap,
        self._lap_at = -math.inf  # and when it was done.
        self._card_went = False  # The card was seen to be missing, while stopped.
        self._waited = self.notice is WAITING  # For its card: said once rows are written again.
        self._warned = False  # That the note cannot be written.
        if restored == 'unreadable':
            self.notice = Notice('記録していません', '前回の記録を続けられません。L2+R2 で開始', T.crit, 8, 'chime')
        if restored == 'old':
            self.notice = Notice('記録していません', '3 時間以上たったため、前回の記録は終わりです', T.warn, 8)
        self.notice_until = None  # Once it was drawn.
        self._looked_at = -math.inf  # See LOOK_S.
        self._fixed = None  # The true time by the GPS, with a fix, minus _elapsed().
        self._synchronised = False
        self._moved = False  # In this run of the app.
        self._moving_at = self._still_at = None  # Since when, for the warning that nothing is recorded.
        self._reminded_at, self.unrecorded_ok = -math.inf, False
        self.hub.leveling = self.zero.leveling
        self.hub.auto_zero = self.zero if self.zero_auto else None
        self.hub.extras_wanted = self.fuel_data
        self.readouts = self.hub.readouts = Readouts(self.tm)
        self.traces = self.hub.traces = Traces()
        self._apply_rate()
        self.hub.log.course = self.timer.course
        self.history = SessionBrowser(folder, device)
        self.watch = CardWatch(lambda index: destination(index))
        self.watch.choose(self.storage_index)
        self.disk, self.working = DiskLight(), None  # Its disk is being written ('write') or read ('read').
        self.web = WebPanel(config_dir)
        self.web.manual = self.web_manual
        self.auto = self.web.auto
        self.auto.choice, self.auto.visibility, self.auto.quick = self.auto_choice, self.auto_visibility, self.auto_quick
        self.auto.own = self.own
        self.stats = Stats(config_dir, self.auto.roots)
        self.hub.recorded = self.stats.recorded
        self.gps_clock = None  # The GPS time minus _elapsed(), once received.
        self.web.ghost = self.ghost
        self.web_session = None
        self.suspended = False
        self.cameras = CameraAlerts(*CAMERA_LISTS, removed=REMOVED_CAMERAS)
        self.untold = None  # Words for when the notice of the start is gone.
        for name, error in self.cameras.unread:
            print(f'Cameras: {name} cannot be read ({dm_fault.where(error)}); {self.cameras.count} places', flush=True)
        if self.cameras.removed_error:
            print(f'Cameras: {REMOVED_CAMERAS.name} cannot be read ({dm_fault.where(self.cameras.removed_error)}); '
                  'removed ones warn too', flush=True)
        if self.cameras.unread:
            self.untold = Notice('一覧を読めません', 'オービスの通知は一部だけ。入れ直しで直ります'
                                 if self.cameras.count else 'オービスの通知は出ません。入れ直しで直ります', T.warn, 8)
        self.camera = None
        self.beeps = CameraBeeps()
        self.speaker = Speaker()
        self.progress = dict.fromkeys(self.course)
        self.position = PositionTimer(self.timer.course, self.timer)
        self.calibrate = False
        self.steady = None
        self.drag = DragMeter()
        self._load_drag_bests(folder)
        self.updater = dm_update_panel.UpdatePanel(self, config_dir)
        self.faults = dm_fault.Faults()
        self._resumes = (self.hub.log, self.hub.log.resumes)  # The log and the new files it started.
        if not self.hub.addresses:
            self.panel_idx['settings'] = self._settings_panel('devices')
            self.toast = ('Y で接続機器を登録', time.monotonic() + 5)

    def _open_pad(self, idx):
        if controller.is_controller(idx):
            pad = controller.Controller(idx)
            self.pads[pad.id] = pad

    @property
    def mode(self):
        return MODES[self.mode_idx]

    @property
    def drive(self):
        """The driving mode chosen last: the recording rate, camera alerts and drag timing follow it,
        whatever screen is open."""
        return DRIVES[self.last_drive]

    @property
    def panel(self):
        return self.mode.panels[self.panel_idx[self.mode.key]]

    @property
    def runs(self):
        """(runs on the recording card, the newest's name or None), as the menu was opened."""
        if self._runs is None:
            self._runs = count_runs(self.history.folder, self.history.device)
        return self._runs

    def routes(self, kind):
        return self.courses[kind]

    def say(self, text):
        self.toast = (text, time.monotonic() + 1.5)

    @property
    def toast_shown(self):
        """The toast is up: by the clock that set it, wherever it is drawn."""
        return time.monotonic() < self.toast[1]

    def _load(self):
        try:
            saved = json.loads(self.config.read_text())
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self.say('設定を読み込めません')
            return
        if not isinstance(saved, dict):
            return
        units = saved.get('units')
        if isinstance(units, dict):
            for key, choices in UNIT_CHOICES.items():
                if units.get(key) in choices:
                    self.units[key] = units[key]
        warnings = saved.get('warnings')
        if isinstance(warnings, dict):
            for key, maximum in (('oil', 140), ('coolant', 120)):
                value = warnings.get(key)
                if isinstance(value, int) and 90 <= value <= maximum:
                    self.warn[key] = value
        for key in ('camera_flash', 'camera_sound', 'heat_sound', 'fuel_data'):
            if isinstance(saved.get(key), bool):
                setattr(self, key, saved[key])
        gear = saved.get('gear')
        if isinstance(gear, dict) and gear.get('tire') in VEHICLE.tires:
            if all(isinstance(gear.get(k), (int, float)) for k in GEAR_FIELDS[1:]) and (
                    .85 <= gear['calib'] <= 1.15 and .03 <= gear['tolerance'] <= .1 and
                    2 <= gear['min_speed_kmh'] <= 15 and 4000 <= gear['shift_rpm'] <= gear['redline_rpm'] <= 7500):
                self.setup = GearSetup(**{k: gear[k] for k in GEAR_FIELDS})
        routes = saved.get('routes')
        if isinstance(routes, dict):
            for kind in self.course:
                chosen = routes.get(kind)
                if isinstance(chosen, str):  # The timing line of an own one may have moved since.
                    self.course[kind] = next((c for c in self.routes(kind) if place(c.id) == place(chosen)), self.course[kind])
        if saved.get('storage') == 'TF1':
            self.storage_index = 1
        if saved.get('web_auto') in AUTO_FORMATS:
            self.auto_choice = saved['web_auto']
            self.auto_quick = self.auto_choice != 'off' and saved.get('web_auto_circuit') is True
        manual = saved.get('web_manual')
        if isinstance(manual, dict):
            chosen = tuple(manual.get(key) for key in ('summary', 'position', 'utc'))
            if all(isinstance(value, bool) for value in chosen) and not (chosen[0] and any(chosen[1:])):
                self.web_manual = chosen
        if saved.get('web_visibility') in VISIBILITIES:
            self.auto_visibility = saved['web_visibility']
        rates = saved.get('record_hz')
        if isinstance(rates, dict):
            for key, hz in rates.items():
                if key in self.record_hz and type(hz) is int and hz in RECORD_RATES:
                    self.record_hz[key] = hz
        graph = saved.get('graph')
        if isinstance(graph, dict):
            for mode, lanes in graph.items():
                if mode in self.graph and isinstance(lanes, list) and len(lanes) in (3, len(self.graph[mode])) and all(
                        isinstance(lane, list) and len(lane) == 2 and isinstance(lane[0], str) and lane[0] in ALL
                        and type(lane[1]) is int and lane[1] in SPANS for lane in lanes):
                    if len(lanes) == 3:  # 0.9.0 and older. The new defaults follow, for one already there an old one.
                        shown, first = {key for key, _ in lanes}, self.graph[mode]
                        lanes += [lane for lane in first[3:] + first[:3] if lane[0] not in shown][:3]
                    self.graph[mode] = lanes
        imu = saved.get('imu')
        if isinstance(imu, dict):
            self._load_zero(imu)

    def _load_zero(self, imu):
        """Settings from 0.7.11 and older hold a value set with A, or none: 自動 goes on from it."""
        def number(value):
            return type(value) in (int, float) and -1e10 < value < 1e10  # No NaN, no overflow in what uses it.

        def vector(value):
            return isinstance(value, list) and len(value) == 3 and all(map(number, value))

        self.zero_auto = imu.get('zero') != 'manual'
        if not vector(imu.get('gravity')):
            return
        try:
            level = Leveling(imu['gravity'], imu['heading'] if number(imu.get('heading')) else 0.0)
        except ValueError:
            self.say('G センサーのゼロ点を読み込めません')
            return
        stops = imu.get('stops')
        if not (isinstance(stops, list) and 0 < len(stops) <= STOPS and all(map(vector, stops))):
            stops = [level.gravity]
        self.zero = AutoZero(stops, level)
        at = imu.get('at')
        self.zero_at = at if number(at) and at >= ZERO_SINCE else None

    def _save(self, durable=False):
        """settings.json. durable: the file and its folder are synced (turning auto-send off)."""
        data = {'storage': 'TF1' if self.storage_index else 'TF2', 'units': self.units, 'warnings': self.warn,
                'camera_flash': self.camera_flash, 'camera_sound': self.camera_sound, 'heat_sound': self.heat_sound,
                'fuel_data': self.fuel_data,
                'gear': {k: getattr(self.setup, k) for k in GEAR_FIELDS},
                'routes': {k: c.id for k, c in self.course.items()}, 'web_auto': self.auto.choice,
                'record_hz': self.record_hz, 'graph': self.graph}
        if self.auto.visibility != 'private':
            data['web_visibility'] = self.auto.visibility
        if self.auto.quick:
            data['web_auto_circuit'] = True
        if self.web.manual is not None:
            data['web_manual'] = dict(zip(('summary', 'position', 'utc'), self.web.manual))
        data['imu'] = imu = {'zero': 'auto' if self.zero_auto else 'manual'}
        level = self.hub.leveling
        if level is not None:
            imu.update(gravity=list(level.gravity), heading=level.heading_deg, stops=list(map(list, self.zero.stops)))
            if self.zero_at is not None:
                imu['at'] = self.zero_at
        tmp = self.config.with_suffix('.tmp')
        try:
            self.config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with open(tmp, 'w', encoding='utf-8') as out:
                out.write(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
                if durable:
                    out.flush()
                    os.fsync(out.fileno())
            tmp.replace(self.config)
            if durable:
                folder = os.open(self.config.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(folder)
                finally:
                    os.close(folder)
        except OSError:
            self.say('保存できませんでした')

    @property
    def record_state(self):
        """'paused', 'error', 'nocard', 'stopped', 'gps', 'obd' (writing) or 'waiting' (on, nothing to write yet).

        The 記録 row and the record indicator at the top of every screen both show this.
        """
        log = self.hub.log
        if self.open.paused:
            return 'paused'
        if log.error:
            return 'error'
        if not log.folder:
            return 'nocard'
        if not log.enabled:
            return 'stopped'
        if self.card_bad:
            return 'error'  # The recorder has not met it yet: rows no longer reach the card.
        if self.tm.racebox_connected and log.path:
            return 'gps'
        if self.tm.obd_connected and log.obd:
            return 'obd'
        return 'waiting'

    @property
    def writer_state(self):
        """The recorder by stable name: None, the trouble that set record_state 'error' ('stalled',
        'failed', 'full' or 'halted': see SessionLog.trouble), or 'resumed' (a new file after trouble,
        for RESUMED_S)."""
        log = self.hub.log
        if log.trouble:
            return log.trouble
        if log.resumed_at is not None and time.monotonic() - log.resumed_at < RESUMED_S:
            return 'resumed'
        return None

    def _resumed(self):
        log = self.hub.log
        if self._resumes[0] is log and self._resumes[1] != log.resumes:
            if not self.open.paused:
                self.toast = (RESUMED, time.monotonic() + RESUMED_S)
            self.auto.recover_soon()  # A file a failure left behind is closed once quiet.
        self._resumes = log, log.resumes

    @property
    def writing(self):
        """A session file is open: quitting stops and saves it."""
        log = self.hub.log
        return log.enabled and bool(log.path or log.obd)

    @property
    def card(self):
        """Whether the place chosen can take a recording: 'ok', None while that is not known, or what is wrong, by the
        recorder's own word (SessionLog.trouble) or, where it has none, by a look at the card (dm_card.BAD)."""
        log = self.hub.log
        if log.folder is None:
            return 'missing'
        if log.error:
            return log.trouble or 'failed'
        found = self.watch.now[0]
        if found not in ('ok', None):
            found = self.watch.since(log.since)[0]  # A look from before the card was there says nothing of it now.
        return 'stalled' if found in ('ok', None) and log.late else found

    @property
    def card_bad(self):
        return self.card not in ('ok', None)

    @property
    def storage_status(self):
        state = self.record_state
        if state == 'gps':
            return f'記録中・GPS {self.hub.record_hz} Hz' if self.tm.gnss_fix else '記録中・GPS 測位なし'
        waiting = self.open.id is not None
        return {'error': '記録エラー・カードを確認', 'nocard': 'カード待ち' if waiting else 'カード未検出・記録停止', 'stopped': '記録停止中',
                'obd': '記録中・OBD', 'waiting': '入力待ち', 'paused': '一時停止中'}[state]

    @property
    def record_on(self):
        """A recording he can end: under way, paused, or waiting for its card."""
        log = self.hub.log
        return log.enabled or self.open.paused or self.open.id is not None and log.folder is None

    @property
    def phase(self):
        """'stopped', 'recording' or 'paused': what L2+R2 start from."""
        return 'paused' if self.open.paused else 'recording' if self.record_on else 'stopped'

    def _apply_rate(self):
        """Recording follows the last drive mode chosen, not the screen (settings keep it), at once."""
        self.hub.record_hz = self.record_hz[self.drive.key]

    def tell(self, *args, **kwargs):
        self.notice, self.notice_until = Notice(*args, **kwargs), None

    @property
    def notice_shown(self):
        return self.notice is not None and (self.notice_until is None or time.monotonic() < self.notice_until)

    def _change_log(self, index, enabled):
        """He starts or stops the recording, or (`enabled`, while it is on) changes its card."""
        opened = self.open
        folder, device = destination(index) if enabled else (self.hub.log.folder, self.hub.log.device)
        going_on, writing = opened.id is not None, self.hub.log.enabled
        if enabled and folder is not None:
            session = opened.id or opened.begin(self.true_utc)
            saved = self.hub.replace_log(folder, device, self.timer.course, True, session, opened.paused)
            opened.save()  # The recording first, then its note.
            self.unrecorded_ok, self._reminded_at = False, -math.inf
            if not going_on:
                self.tell('記録を開始しました', '一時停止は L2+R2 を 1 秒、終了は 3 秒', T.ok, sound='beep')
            elif not writing and not opened.paused:  # The recorder had given up.
                self.tell('記録を続けています', '新しいファイルに書いています', T.ok, sound='beep')
        else:
            driven = self._driven() if going_on else ''
            if not enabled:
                opened.end()  # First: cut off from here on, it is not taken up again.
            saved = self.hub.replace_log(folder, device, self.timer.course, enabled)
            if not enabled and going_on:
                done = driven + '保存しました' if folder is not None else 'カードを待つのをやめました'
                self.tell('記録を終了しました', done if saved else '記録エラー・カードを確認', T.warn, sound='double')
        self.history.folder, self.history.device = folder, device
        self._coach_gate()
        self._next_heat()
        if not saved:
            self.say('記録エラー・カードを確認')
        return saved

    def _metres(self):
        """How far the recording went, over the runs of the app, or None where that is not known."""
        here = self.stats.metres(self.open.id)
        return None if here is None or self.open.before is None else self.open.before + here

    def _driven(self):
        """How far and how long, for the end of a recording: '33.7 km・1時間4分　', or '' where that is not known."""
        self._statistics(lambda: self.stats.update(self.hub.log, True))
        metres = self._metres()
        if not metres:
            return ''
        # Before a start of the app it is as last noted, up to a minute before that.
        return ('約 ' if self.open.before else '') + fmt_drive(round(metres), self.open.seconds, self.units['speed']) + '　'

    def _next_heat(self):
        """The laps count anew. The day's best on this course stays, with DELTA against it, until X."""
        if self._lap_day == day_of(self.utc_now):
            self.timer.next_heat()
        else:
            self.timer.reset()
        self.position = PositionTimer(self.timer.course, self.timer)

    @property
    def lap_done(self):
        """The lap timer shows the lap just done, not the one under way."""
        last = self.timer.last
        return last is not None and last.time is not None and time.monotonic() - self._lap_at < LAP_SHOWN_S

    def _pause(self):
        """Nothing is written from here until he goes on, whatever is received."""
        self.hub.pause(True)  # First; then its note.
        self.open.pause(True, None if self.open.doubt else self.true_utc)
        now = time.monotonic()
        self.unrecorded_ok, self._ending, self._lap_cut = False, False, True
        self._moving_at = None
        self._reminded_at = now if self.car_kmh >= MOVING_KMH else -math.inf
        self.tell('一時停止しました', '再開は L2+R2 を 1 秒。3 時間たつと終了します', T.pause, 3, 'low')

    def _go_on(self):
        """From a pause, in the same file."""
        opened, log = self.open, self.hub.log
        opened.pause(False, None if opened.doubt else self.true_utc)
        self.unrecorded_ok, self._reminded_at = False, -math.inf
        self.drag.reset()  # A run begun in the pause is no part of it.
        if log.folder is None:
            self.notice, self.notice_until, self._waited = WAITING, None, True
        elif not log.enabled:  # The recorder had given up.
            self._change_log(self.storage_index, True)
        else:
            self.hub.pause(False)
            if self.card_bad:
                self.tell('記録できていません', 'カードを確認：設定 → 記録先', T.crit, 6, 'chime')
            else:
                self.tell('記録を再開しました', '一時停止は L2+R2 を 1 秒、終了は 3 秒', T.ok, sound='beep')

    def _rest(self, now, utc):
        """Every frame of a pause. MAX_GAP_S after he made it the recording is over, as if he had been away."""
        opened = self.open
        opened.rest(utc)
        left = opened.pause_left
        if left <= 0:
            self._change_log(self.storage_index, False)
            self.unrecorded_ok, self._reminded_at = False, now  # His B was for the pause.
            self.tell('記録を終了しました', '一時停止のまま 3 時間たったため、終了しました', T.warn, 10, 'chime')
        elif left <= PAUSE_ENDS_S and not self._ending:
            self._ending = True
            self.notice, self.notice_until = ENDING, None

    def _quit(self):
        self.speaker.play('stop')  # Saving can take a while: no alarm or tone through it.
        if self.writing or self.open.id is not None:
            self._change_log(self.storage_index, False)  # As the 記録 row stops it: .closed, then exit.
        self.running = False

    def _record(self, key):
        enabled = self.record_on
        if key == 'logging' and self.open.paused:
            self._go_on()
        elif key == 'logging' and enabled:
            # A habitual A A must not end the drive: the second A counts only 0.5-3 s later.
            start, end = self.stop_window
            now = time.monotonic()
            if start <= now < end:
                self.stop_window = (0, 0)
                self._change_log(self.storage_index, False)
            elif now >= end:
                self.stop_window = (now + CONFIRM_DELAY, now + 3)
        elif key == 'logging':
            self._change_log(self.storage_index, True)
        elif enabled and self.storage_index == self.storage_cursor:
            return
        elif enabled and destination(self.storage_cursor)[0] is None:
            self.storage_cursor = self.storage_index  # The recording is not given up for a card that is not there.
            self.say('カードがありません。記録先はそのままです')
        else:
            if enabled:
                self._change_log(self.storage_cursor, True)
            else:  # Only chosen: he starts the recording.
                folder, device = destination(self.storage_cursor)
                self.hub.replace_log(folder, device, self.timer.course, False)
                self.history.folder, self.history.device = folder, device
            self.storage_index = self.storage_cursor
            self.say('記録先を選びました' if self.hub.log.folder else self.storage_status)
            self._save()

    @property
    def chord_ready(self):
        """L2+R2 may record here: not behind a question, in code entry, or in Web pairing and consent."""
        if self.quitting is not None or self.updater.leaving:
            return False
        if self.menu_open:
            return True
        key = self.panel.key
        if key == 'web':
            return self.web.settled
        if key == 'history':
            return self.history.view in CHORD_HISTORY
        if key == 'ghost':
            return not self.ghost.confirming
        return not (self.confirm or self.updater.question)

    @property
    def chord_action(self):
        """What holding L2+R2 for a second does on this screen ('記録開始', '一時停止' or '記録再開'), or None."""
        if not self.chord_ready:
            return None
        return {'stopped': '記録開始', 'recording': '一時停止', 'paused': '記録再開'}[self.phase]

    @property
    def chord_progress(self):
        """How far the L2+R2 hold is, 0 to 1, or None: to the start, or while the recording is on to its end."""
        if self.chord_at is None:
            return None
        whole = CHORD_HOLD_S if self.phase == 'stopped' else END_HOLD_S
        return min(1.0, (time.monotonic() - self.chord_at) / whole)

    def _hold_record(self):
        """L2+R2 for a second: it starts, pauses or goes on."""
        self.stop_window = (0, 0)
        if self.phase == 'recording':
            self._pause()
        elif self.phase == 'paused':
            self._go_on()
        else:
            if self._change_log(self.storage_index, True) and not self.hub.log.enabled:
                self.say(self.storage_status)  # No card.
            self._reread()

    def _hold_end(self):
        """L2+R2 for END_HOLD_S: the 記録 row's end, without its second A. The hold is the guard."""
        self.stop_window = (0, 0)
        self._change_log(self.storage_index, False)
        self._reread()

    def _reread(self):
        if not self.menu_open and self.panel.key == 'history':
            # The list was read with the old recording open: read it again, on the same run.
            h = self.history
            path, view = h.selected and h.selected.path, h.view
            h.open(self.hub.log.path)
            for i, entry in enumerate(h.entries):
                if entry.path == path:
                    h.index = i
                    if view != 'list':
                        h.detail(i, self.hub.log.path)
                    break

    def _load_drag_bests(self, folder):
        """Today's bests survive an app restart; older days do not compete."""
        if folder is None:
            return
        today = time.strftime('racebox-%Y%m%d-')
        try:
            for path in folder.glob(today + '*.drag.csv'):
                with path.open(newline='') as stream:
                    self.drag.load_bests(csv.DictReader(stream))
        except (OSError, ValueError, csv.Error):
            self.say('ドラッグのベストを読み込めません')

    def _enter(self, idx, panel=None, session=None):
        self.confirm = None
        self.stop_window = (0, 0)
        if self.panel.key == 'ghost':
            self.ghost.pause()
        if not self.menu_open and self.panel.key == 'web':
            self.web.close()
        if self.panel.key == 'history':
            self.history.cancel_summary()
        self.menu_open = self.show_max = False
        self.graph_pick = self.car_list = None
        self.mode_idx = idx
        if panel is not None or idx == HISTORY:
            self.panel_idx[self.mode.key] = panel or 0
        if idx < len(DRIVES):
            if self.mode.key == 'drag' and self.drive.key != 'drag':
                # A run only counts from a stop observed in this mode.
                self.drag.reset()
            self.trail.clear()
            self.last_drive = idx
            self._apply_rate()
        elif idx in self.trail:
            del self.trail[self.trail.index(idx) + 1:]  # Back to it, never round in circles.
        else:
            self.trail.append(idx)
        self.web_session = session
        if self.panel.key == 'web':
            self.web.open(session, recordings_dir=self.hub.log.folder)
        elif self.panel.key == 'record':
            self.storage_cursor = self.storage_index
        elif self.panel.key == 'info' and (self.updater.ended or self.updater.work.offer):
            self.row['info'] = [item.key for item in self.settings_items()].index(dm_update_panel.KEY)
        elif self.mode.key == 'touge' and self.panel.key == 'course':
            self._locate_pass()
        elif self.panel.key == 'course':
            self._locate_circuit()
        elif self.panel.key == 'history':
            self.history.resend = replace_supported(self.config.parent)
            self.history.more = announced_more(self.config.parent)
            self.history.linked = self.web.linked
            self.history.open(self.hub.log.path)
            self.stats.collector.look()  # How far each went.
        elif self.panel.key == 'stats':
            self.stats.open()

    def _back(self):
        """From a place to the screen it was opened from, on the panel shown then."""
        self.trail.pop()
        back = self.trail[-1] if self.trail else self.last_drive
        self._enter(back, STATS if back == HISTORY and self.panel_idx['history'] == STATS else None)

    @property
    def utc_now(self):
        """The time (UTC, s) by the GPS, and on from its last: the handheld's own clock may be behind."""
        if self.tm.utc:
            return self.tm.utc.timestamp()
        return time.time() if self.gps_clock is None else self.gps_clock + _elapsed()

    @property
    def history_tab(self):
        """Which of 一覧 (0), 今日, 週, 月 and 年 is shown."""
        return 1 + UNITS.index(self.stats.unit) if self.panel.key == 'stats' else 0

    def _history_tabs(self, button):
        tab = self.history_tab
        target = self._shoulder_target(tab, button, 1 + len(UNITS))
        if target == tab:
            return
        if target:
            self.stats.select(UNITS[target - 1], self.utc_now)
        if not (tab and target):  # Between the list and the statistics.
            self._enter(HISTORY, STATS if target else 0)

    @staticmethod
    def _settings_panel(key):
        return next(i for i, item in enumerate(MODES[SETTINGS].panels) if item.key == key)

    def open_info(self):
        self._enter(SETTINGS, self._settings_panel('info'))

    def _web(self, item=None):
        self._enter(SETTINGS, self._settings_panel('web'))
        if item is not None:
            self.web.select(item)

    def _sent(self):
        """From a run's sending back to its detail."""
        path = self.web_session
        self._enter(HISTORY)
        for i, entry in enumerate(self.history.entries):
            if entry.path == path:
                self.history.detail(i, self.hub.log.path)
                break

    def _coach_gate(self):
        self.history.set_available(not self.suspended and not self.hub.log.enabled)

    def _history(self, button):
        self._coach_gate()
        h = self.history
        if button == 'B' and h.view == 'list':
            self._back()
        elif button == 'Y' and h.view == 'list':
            self.auto.sync_now()  # 「今すぐ同期」: repeated presses are ignored until it has run.
        elif button == 'Y' and h.view == 'detail':
            selected = h.selected
            if selected.path == self.hub.log.path or 'closed' not in selected.parts:
                h.message = '正常に終了した記録のみ送信できます'
            else:
                self._enter(HISTORY, 1, selected.path)
        elif h.act(button, self.hub.log.path):
            finished = self.hub.log.path
            saved = self._change_log(self.storage_index, False)
            h.open(self.hub.log.path)
            for i, entry in enumerate(h.entries):
                if entry.path == finished:
                    h.detail(i, self.hub.log.path)
                    break
            h.message = '記録を終了しました' if saved else '記録エラー・カードを確認'

    @staticmethod
    def _shoulder_target(current, button, count):
        # Physical end stops let a driver find a page by counting presses back.
        return min(current + 1, count - 1) if button in ('R1', 'R2') else max(current - 1, 0)

    def _menu(self, button):
        if button == 'B':
            if self.menu_panel is None:
                self.menu_open = False
                if self.panel.key == 'web':
                    self.web.open(self.web_session, recordings_dir=self.hub.log.folder)
            else:
                self.menu_panel = None
            return
        mode = MODES[self.menu_cursor]
        place = self.menu_cursor >= len(DRIVES)
        if place and button in ('L2', 'R2', 'LEFT', 'RIGHT'):
            return  # Panels are the driving modes' alone.
        if button in ('L2', 'R2'):
            current = self.panel_idx[mode.key] if self.menu_panel is None else self.menu_panel
            self.menu_panel = self._shoulder_target(current, button, len(mode.panels))
        elif button == 'A':
            self._enter(self.menu_cursor, self.menu_panel)
        elif button == 'LEFT':
            self.menu_panel = None
        elif button == 'RIGHT' and self.menu_panel is None:
            self.menu_panel = 0
        elif button in ('UP', 'DOWN'):
            step = 1 if button == 'DOWN' else -1
            if self.menu_panel is None:
                self.menu_cursor = (self.menu_cursor + step) % len(MODES)
            else:
                self.menu_panel = (self.menu_panel + step) % len(mode.panels)

    @property
    def speed_kmh(self):
        gps = self.tm.speed_gnss if self.tm.gnss_fix else None
        obd = self.tm.speed_obd
        if gps is None or obd is None:
            return obd if gps is None else gps
        return max(gps, obd)

    @property
    def on_drive(self):
        """A driving mode's panel is on the screen."""
        return self.mode_idx < len(DRIVES) and not self.menu_open

    @property
    def car_kmh(self):
        """Whether the car moves, and how fast: by OBD while it answers, since the GPS drifts beside a standing
        car, but never at DRIFT_KMH. 0 where neither says."""
        obd, gps = self.tm.speed_obd, self.tm.speed_gnss if self.tm.gnss_fix else None
        return gps or 0 if obd is None or obd < 1 and (gps or 0) >= DRIFT_KMH else obd

    @property
    def measuring(self):
        speed = self.speed_kmh
        return (speed is not None and speed >= 5) or (
            self.tm.gnss_fix and self.timer.elapsed is not None and speed is not None and speed > 1)

    def act(self, button):
        if self.updater.leaving:
            return
        self.toast = ('', 0)
        if (button == 'B' and self.quitting is None and self.notice_until is not None and self.notice_shown
                and self.notice.key.startswith('B') and self.on_drive):
            self.unrecorded_ok, self.notice = True, None
            return
        if button in ('A', 'B', 'Y', 'SELECT', 'L1', 'R1', 'L2', 'R2'):
            # Don't carry a held direction into a new screen or edit its first value.
            self.stick_repeat = math.inf
        if self.quitting is not None:
            # A quits, B or START again cancels, after the same 0.5 s guard as every confirmation.
            # Nothing else acts behind the question. (The window close and SIGTERM never ask.)
            if time.monotonic() - self.quitting >= CONFIRM_DELAY:
                if button == 'A':
                    self._quit()
                elif button in ('B', 'START'):
                    self.quitting = None
        elif button == 'START':
            self.quitting = time.monotonic()
        elif not self.menu_open and self.panel.key == 'web' and self.web.act(button):
            return
        elif not self.menu_open and self.panel.key == 'history' and (
                self.history.view in ('delete', 'send', 'finish', 'vehicle', 'goal', 'analyzing') or
                button in ('A', 'X', 'UP', 'DOWN', 'B') or
                (button in ('Y', 'LEFT', 'RIGHT') and self.history.view == 'detail') or
                (button == 'Y' and self.history.view == 'list' and self.auto.on)):
            self._history(button)
        elif not self.menu_open and self.panel.key == 'ghost' and (
                button in ('A', 'X') or (button == 'B' and self.ghost.confirming)):
            if button == 'X':
                self.ghost.clear()
            elif button == 'B':
                self.ghost.cancel_confirmation()
            elif self.ghost.loaded:
                self.ghost.confirm()
            else:
                self._web(item='ghost')
        elif button in ('L1', 'R1'):
            # The driving modes alone, with a stop at each end; in the menu, from the highlighted row.
            current = self.menu_cursor if self.menu_open else self.mode_idx
            if current < len(DRIVES):
                target = self._shoulder_target(current, button, len(DRIVES))
            else:
                target = len(DRIVES) - 1 if self.menu_open and button == 'L1' else current
            if target != current:
                self._enter(target)
        elif button == 'SELECT':
            if self.menu_open:
                self.menu_panel = None
                self._menu('B')
            else:
                if self.panel.key == 'web':
                    self.web.close()
                elif self.panel.key == 'ghost':
                    self.ghost.pause()
                self.menu_open = True
                self.graph_pick = self.car_list = None
                self.menu_cursor, self.menu_panel = self.mode_idx, None
                self._runs = None
        elif self.menu_open:
            self._menu(button)
        elif self.panel.key in self.row and self._settings(button):
            return
        elif self.panel.key == 'graph' and self._graph(button):
            return
        elif self.mode_idx == HISTORY and self.panel.key == 'web':
            if button in ('B', 'Y'):
                self._sent()
        elif self.mode_idx == HISTORY and button in ('L2', 'R2') and self.history.view == 'list':
            self._history_tabs(button)
        elif self.panel.key == 'stats' and button in ('LEFT', 'RIGHT'):
            self.stats.step(1 if button == 'RIGHT' else -1, self.utc_now)
        elif button == 'B' and self.mode_idx >= len(DRIVES):
            self._back()
        elif button == 'Y':
            if self.mode_idx == SETTINGS:
                self._back()
            else:
                self._enter(SETTINGS)
        elif button == 'B':
            self.act('SELECT')
        elif self.mode_idx in (HISTORY, GNSS):
            return  # Nothing else to switch.
        elif button in ('L2', 'R2'):
            current = self.panel_idx[self.mode.key]
            target = self._shoulder_target(current, button, len(self.mode.panels))
            if target != current:
                self._enter(self.mode_idx, target)
        elif self.mode.key == 'settings':
            return  # ←→ change values here; groups move only with L2/R2.
        elif button in ('LEFT', 'RIGHT'):
            step = 1 if button == 'RIGHT' else -1
            self._enter(self.mode_idx, (self.panel_idx[self.mode.key] + step) % len(self.mode.panels))
        elif self.panel.key == 'course':
            kind = self.mode.key
            routes = self.routes(kind)
            if button in ('UP', 'DOWN'):
                self.course_cursor[kind] = (self.course_cursor[kind] + (1 if button == 'DOWN' else -1)) % len(routes)
            elif button == 'A':
                message = 'コースを選択しました'
                self.course[kind] = routes[self.course_cursor[kind]]
                if kind == 'touge':
                    self._locate_pass()
                elif self.timer.course is not self.course[kind] and not self._time_course():
                    message = '記録エラー・カードを確認'
                self.say(message)
                self._save()
        elif self.panel.key == 'lap' and button == 'A':
            self._enter(HISTORY)
        elif self.panel.key == 'lap' and button == 'X':
            self.timer.reset()
            self.position = PositionTimer(self.timer.course, self.timer)
            self.say('計測リセット')
        elif self.panel.key == 'drag' and button == 'X':
            self.drag.reset()
            self.say('計測リセット')
        elif self.panel.key == 'g' and button == 'X' and (self.hub.capture is not None or self.can_zero):
            # One press while parked: level the mount (which also clears peaks).
            self._zero('A')
        elif self.panel.key in PEAK_PANELS:
            if button == 'A':
                self.show_max, self.max_at = not self.show_max, time.monotonic()
            elif button == 'X':
                self.tm.reset_peaks()
                self.say('ピークをクリア')

    @property
    def graph_choices(self):
        """The readings to choose from: not those the car is known not to answer."""
        return [key for key in CHANNELS if not self.traces.absent(key)] + self.traces.extras

    def _graph(self, button):
        """グラフ: ↑↓ the line, ←→ its span, A the list of readings for it. True when consumed."""
        lane = self.graph[self.mode.key][self.graph_lane]
        step = 1 if button in ('DOWN', 'RIGHT') else -1
        if self.graph_pick is not None:
            choices = self.graph_choices
            if button in ('UP', 'DOWN'):
                self.graph_pick = (self.graph_pick + step) % len(choices)
            elif button in ('LEFT', 'RIGHT'):
                self.graph_pick = max(0, min(len(choices) - 1, self.graph_pick + LIST_ROWS * step))
            elif button in ('A', 'B'):
                if button == 'A':
                    key = choices[min(self.graph_pick, len(choices) - 1)]
                    if key != lane[0]:
                        lane[:] = key, ALL[key].span
                        self._save()
                self.graph_pick = None
            return button not in ('L2', 'R2', 'Y')
        if button in ('UP', 'DOWN'):
            self.graph_lane = (self.graph_lane + step) % len(self.graph[self.mode.key])
        elif button in ('LEFT', 'RIGHT'):
            span = SPANS[max(0, min(len(SPANS) - 1, SPANS.index(lane[1]) + step))]
            if span != lane[1]:
                lane[1] = span
                self._save()
        elif button == 'A':
            choices = self.graph_choices
            self.graph_pick = choices.index(lane[0]) if lane[0] in choices else 0
        else:
            return False
        return True

    def settings_items(self, group=None):
        """Rows of a settings group, the open one unless named (Web draws its own)."""
        group = group or self.panel.key
        if group == 'record':
            enabled = self.record_on
            apply = self.storage_cursor != self.storage_index or self.hub.log.folder is None
            stop = ('再開' if self.open.paused else
                    'もう一度 A で記録を終了' if time.monotonic() < self.stop_window[1] else '終了')
            return [Item('logging', '記録', self.storage_status, a=stop if enabled else '開始'),
                    Item('storage', '記録先', self.storage_choices[self.storage_cursor], True,
                         a='適用' if apply else ''),
                    *(Item('rate_' + m.key, f'記録の頻度（{m.label}）', f'{self.record_hz[m.key]} Hz', True)
                      for m in MODES if m.key in self.record_hz)]
        if group == 'devices':
            hub, registered = self.hub, len(self.hub.addresses)
            capture, level = hub.capture is not None, hub.leveling is not None
            return [Item('scan', '機器の検索・登録', f'{registered} 台登録済み' if registered else '未登録',
                         a='' if hub.busy else '検索', x='全解除' if registered and not hub.busy else ''),
                    Item('zero', 'G センサーのゼロ点', '測定中' if capture else '自動' if self.zero_auto else '手動',
                         not capture, a='' if capture else '今すぐ設定', x='中止' if capture else '解除' if level else ''),
                    Item('car', f'車のデータ（{words}）' if (words := _CAR.get(hub.extras_state) or (
                        f'{self.car_count} 項目' if self.fuel_data and self.car_count else '')) else '車のデータ',
                         '全部（標準）' if self.fuel_data else '計器だけ', True, a='一覧' if self.car_count else '')]
        if group == 'info':
            a, x = self.updater.actions()
            return [Item('guide', '操作ガイド'), Item('version', 'バージョン'),
                    Item(dm_update_panel.KEY, 'アプリの更新', a=a, x=x)]
        s, u = self.setup, self.units['temp']
        return [Item('speed', '速度の単位', self.units['speed'], True),
                Item('temp', '温度の単位', u, True),
                Item('pressure', '過給圧の単位', self.units['pressure'], True),
                *(() if self.no_oil else
                  (Item('oil', '油温の警告', f'{conv_temp(self.warn["oil"], u):.0f} {u}', True),)),
                Item('coolant', '水温の警告', f'{conv_temp(self.warn["coolant"], u):.0f} {u}', True),
                Item('heat_sound', '温度の警告音', 'オン' if self.heat_sound else 'オフ', True),
                Item('camera_flash', 'オービス接近時の画面点滅', 'オン' if self.camera_flash else 'オフ', True),
                Item('camera_sound', 'オービスの警告音', 'オン' if self.camera_sound else 'オフ', True),
                Item('tire', 'タイヤ', s.tire, True),
                Item('calib', '外周補正', f'{s.calib:.3f}', True, a='学習中止' if self.calibrate else '補正学習'),
                Item('tolerance', '許容誤差', f'±{s.tolerance:.0%}', True),
                Item('min_speed_kmh', '最低車速', f'{s.min_speed_kmh:.0f} km/h', True),
                Item('shift_rpm', 'シフト灯', f'{s.shift_rpm} rpm', True),
                Item('redline_rpm', 'レッドライン', f'{s.redline_rpm} rpm', True)]

    @property
    def car_count(self):
        """How many rows car_rows has."""
        return sum(map(self.traces.gives, OBD_FIELDS)) + len(self.hub.car)

    @property
    def car_rows(self):
        """(group, label, value, unit) of all that this car gives over OBD, the gauges' own first in each group."""
        rows = {group: [] for group in dm_pids.GROUPS}
        for name in dm_pids.GAUGES:
            field = 'speed_obd' if name == 'speed_kmh' else name
            if self.traces.gives(field):
                about, value = dm_pids.VALUES[name], getattr(self.tm, field)
                shown = ('--', about.unit) if value is None else dm_pids.shown(name, value)
                rows[about.group].append((about.group, about.label, *shown))
        car, unnamed, read = self.hub.car, [], self.hub.extras_state in ('all', 'reduced')
        for name in dm_pids.COLUMNS:
            if name in car and name in dm_pids.VALUES:
                about = dm_pids.VALUES[name]
                value, unit = dm_pids.shown(name, car[name][0])
                rows[about.group].append((about.group, about.label, value if read else '--', unit))
        rows['車'] = [('車', label, *dm_pids.shown(name, car[name][0]))
                     for name, label in dm_pids.TEXTS.items() if name in car]
        for name, (value, _) in car.items():
            if name.startswith('pid_'):  # Without a name here: its bytes.
                pid, _, at = name.removeprefix('pid_').partition('_')
                unnamed.append(('その他', f'PID {pid.upper()}' + (f'（{int(at) + 1} バイト目から）' if at else ''), value, ''))
        return [row for group in rows.values() for row in group] + sorted(unnamed)

    def _car_list(self, button):
        """接続機器 > 車のデータ: ↑↓ by row, ←→ by page, A or B back. True when consumed."""
        if button in ('A', 'B'):
            self.car_list = None
        elif button in ('UP', 'DOWN', 'LEFT', 'RIGHT'):
            step = (1 if button in ('DOWN', 'RIGHT') else -1) * (LIST_ROWS if button in ('LEFT', 'RIGHT') else 1)
            self.car_list = max(0, min(self.car_count - LIST_ROWS, self.car_list + step))
        elif button in ('L2', 'R2', 'Y'):
            self.car_list = None
            return False
        return True

    def _no_oil(self, absent):
        """The car said whether it has oil temperature: 油温の警告 leaves or returns, the chosen row staying
        chosen. Its threshold is kept, for a car that has it."""
        row = self.row['vehicle']
        chosen = self.settings_items('vehicle')[row].key
        self.no_oil = absent
        keys = [item.key for item in self.settings_items('vehicle')]
        if chosen in keys:
            self.row['vehicle'] = keys.index(chosen)
        else:  # The row itself went: the next is in its place, and a direction held there is not for it.
            self.stick_repeat = math.inf

    @property
    def settings_item(self):
        return self.settings_items()[self.row[self.panel.key]]

    def _settings(self, button):
        """The settings navigation model, shared by every group but Web. True when consumed."""
        group, hub = self.panel.key, self.hub
        armed, self.stop_window = self.stop_window, (0, 0)
        if self.confirm:
            if time.monotonic() - self.confirm_at < CONFIRM_DELAY:
                return True  # A habitual second press lands here and is dropped.
            if button == 'Y':
                hub.act('X') if self.confirm == 'unpair' else self._zero('X')
            self.confirm = None
            return button not in ('L2', 'R2')
        if group == 'devices' and hub.found and button in ('UP', 'DOWN', 'A', 'B', 'X'):
            hub.act(button)
            return True
        if group == 'devices' and self.car_list is not None:
            return self._car_list(button)
        if self.settings_item.key == dm_update_panel.KEY and self.updater.act(button):
            return True
        if button in ('UP', 'DOWN'):
            self.row[group] = (self.row[group] + (1 if button == 'DOWN' else -1)) % len(self.settings_items())
        elif button in ('LEFT', 'RIGHT'):
            if self.settings_item.change:
                self._change(self.settings_item.key, 1 if button == 'RIGHT' else -1)
        elif button == 'A':
            if self.settings_item.key == 'logging':
                self.stop_window = armed
            if self.settings_item.a:
                self._run_item(self.settings_item.key)
        elif button == 'X':
            item = self.settings_item
            if item.x == '中止':
                self._zero('X')
            elif item.x:
                self.confirm = ('unpair' if item.key == 'scan' else 'unzero_auto' if self.zero_auto else 'unzero')
                self.confirm_at = time.monotonic()
        else:
            return False
        return True

    def _run_item(self, key):
        if key in ('logging', 'storage'):
            self._record(key)
        elif key == 'scan':
            self.hub.act('A')
        elif key == 'zero':
            self._zero('A')
        elif key == 'car':
            self.car_list = 0
        elif key == 'calib':
            self.calibrate = not self.calibrate
            self.steady = None
            self.say('定速走行で自動学習します' if self.calibrate else '学習を中止しました')

    def _change(self, key, step):
        if key == 'storage':
            self.storage_cursor = (self.storage_cursor + step) % len(self.storage_choices)
            return  # Changing the card ends the session: only A applies it.
        s = self.setup
        if key.startswith('rate_'):
            mode = key.removeprefix('rate_')
            i = RECORD_RATES.index(self.record_hz[mode]) + step
            self.record_hz[mode] = RECORD_RATES[max(0, min(len(RECORD_RATES) - 1, i))]
            self._apply_rate()  # Into the open session file: rows carry their own time.
        elif key == 'zero':
            # 自動 starts from the value in use, 手動 keeps it.
            self.zero_auto = not self.zero_auto
            self.zero_message = ''
            if self.zero_auto:
                self.zero.start(self.hub.leveling)
            self.hub.auto_zero = self.zero if self.zero_auto else None
        elif key in UNIT_CHOICES:
            choices = UNIT_CHOICES[key]
            self.units[key] = choices[(choices.index(self.units[key]) + step) % len(choices)]
        elif key in self.warn:
            self.warn[key] = max(90, min(140 if key == 'oil' else 120, self.warn[key] + step))
        elif key == 'car':
            # From the next request on, on the same connection.
            self.hub.extras_wanted = self.fuel_data = not self.fuel_data
            self._save(durable=not self.fuel_data)  # A power cut must not turn it back on.
            return
        elif key == 'camera_flash':
            self.camera_flash = not self.camera_flash
        elif key in ('camera_sound', 'heat_sound'):
            on = not getattr(self, key)
            setattr(self, key, on)
            if on and not self.speaker.ready:
                self.say('警告音を出せません')  # No sample to hear: say why.
            elif on:  # At the system volume: set it now, not at the first warning.
                self.speaker.play('beep' if key == 'camera_sound' else 'heat')
        elif key == 'tire':
            s.tire = VEHICLE.tires[(VEHICLE.tires.index(s.tire) + step) % len(VEHICLE.tires)]
        else:
            low, high, increment = {'calib': (0.85, 1.15, .001), 'tolerance': (.03, .10, .01),
                                    'min_speed_kmh': (2, 15, 1), 'shift_rpm': (4000, s.redline_rpm, 100),
                                    'redline_rpm': (s.shift_rpm, 7500, 100)}[key]
            setattr(s, key, round(max(low, min(high, getattr(s, key) + step * increment)), 3))
        self._save()

    def _sticks(self):
        # Sample both axes together. SDL sends separate events even for a diagonal.
        direction = None
        strength = 0
        for pad in self.pads.values():
            for x_axis, y_axis in ((pygame.CONTROLLER_AXIS_LEFTX, pygame.CONTROLLER_AXIS_LEFTY),
                                   (pygame.CONTROLLER_AXIS_RIGHTX, pygame.CONTROLLER_AXIS_RIGHTY)):
                x, y = pad.get_axis(x_axis), pad.get_axis(y_axis)
                for value, key in ((x, 'LEFT' if x < 0 else 'RIGHT'), (y, 'UP' if y < 0 else 'DOWN')):
                    # A lower release threshold and a bias for the held direction
                    # prevent jitter around neutral and near 45 degrees.
                    held = key == self.stick_key
                    score = abs(value) + (4500 if held else 0)
                    if abs(value) >= (10000 if held else 16500) and score > strength:
                        direction, strength = key, score
        if not direction:
            self.stick_key = None
            return
        now = time.monotonic()
        if direction != self.stick_key:
            self.stick_key = direction
            self.stick_repeat = now + .42
        elif not self.web.entering and now >= self.stick_repeat:
            self.stick_repeat = now + .16
        else:
            return
        self._flush()
        self.act(direction)

    def _flush(self):
        """Act on a waiting lone trigger now: before any other input, so the order holds."""
        if self.pending:
            button, self.pending = self.pending[0], None
            self.act(button)

    @property
    def _held(self):
        return {self.TRIGGERS[axis] for _, axis in self.held_triggers}

    def _trigger_down(self, button, now):
        if not self.chord_ready:
            self.act(button)  # Code entry and questions take each trigger at once, as ever.
        elif len(self._held) == 2:
            self.pending = None  # The chord, never the press that began it.
            if self.chord_at is not None:
                if self._chord_loose is None:
                    return  # The same trigger of another pad.
                if now - self._chord_loose < RELEASE_S and now - self._chord_till < 2 * RELEASE_S:
                    self._chord_loose = None  # It bounced.
                    return
                self._let_go()  # Off for longer, or for who knows how long in a slow frame.
            if not self.chord_spent:
                self.chord_at = self._chord_till = now
                self._chord_loose, self._chord_from = None, self.phase
        else:
            self._flush()
            self.pending = button, now + CHORD_WINDOW_S

    def _trigger_up(self, button, now):
        held = self._held
        if self.pending and self.pending[0] == button and button not in held:
            self._flush()
        if len(held) < 2 and self.chord_at is not None and self._chord_loose is None:
            self._chord_loose = now
        if not held:
            self.chord_spent = False

    def _let_go(self):
        """The hold is over: a second of it pauses or goes on. Less does nothing, and it may be pressed again."""
        # As long as both were seen down: a slow frame makes no hold longer than it was.
        acts = (self.phase == self._chord_from != 'stopped'
                and self._chord_till - self.chord_at >= CHORD_HOLD_S)
        self.chord_at, self.chord_spent = None, acts and bool(self._held)
        if acts:
            self._hold_record()

    def _chord(self, now):
        if self.pending and now >= self.pending[1]:
            self._flush()
        if self.chord_at is None:
            return
        begun = self._chord_from
        if not self.chord_ready or self.phase != begun:
            act = None  # A question or entry came up, or the pause was over: the hold ends.
        elif self._chord_loose is not None:
            if now - self._chord_loose < RELEASE_S:
                return
            self._let_go()
            return
        else:
            self._chord_till = now
            if now - self.chord_at < (CHORD_HOLD_S if begun == 'stopped' else END_HOLD_S):
                return
            act = self._hold_record if begun == 'stopped' else self._hold_end
        self.chord_at, self.chord_spent = None, bool(self._held)
        if act is not None:
            act()

    def process_events(self):
        now = time.monotonic()
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                self.running = False
            elif ev.type == pygame.WINDOWFOCUSLOST:
                self.suspended = True
                self.ghost.pause()
                self._coach_gate()
                self.web.close()
                # Releases go unseen until focus returns: a stale one would turn a lone press into a chord.
                self.held_triggers.clear()
                self.pending = self.chord_at = None
                self.chord_spent = False
            elif ev.type == pygame.WINDOWFOCUSGAINED:
                if self.suspended and not self.menu_open and self.panel.key == 'web':
                    self.web.open(self.web_session, recordings_dir=self.hub.log.folder)
                self.suspended = False
            elif ev.type == pygame.CONTROLLERDEVICEADDED:
                self._open_pad(ev.device_index)
            elif ev.type == pygame.CONTROLLERDEVICEREMOVED:
                self.pads.pop(ev.instance_id, None)
                for axis in self.TRIGGERS:
                    self.held_triggers.discard((ev.instance_id, axis))
                self.pending = self.chord_at = None  # A vanished pad's press neither acts nor records.
                self.chord_spent = bool(self.held_triggers)
            elif self.suspended:
                continue
            elif ev.type == pygame.CONTROLLERAXISMOTION and ev.axis in self.TRIGGERS:
                # H700 maps the physical L2/R2 buttons to SDL trigger axes.
                key = ev.instance_id, ev.axis
                if ev.value <= 8000 and key in self.held_triggers:
                    self.held_triggers.discard(key)
                    self._trigger_up(self.TRIGGERS[ev.axis], now)
                elif ev.value >= 16000 and key not in self.held_triggers:
                    self.held_triggers.add(key)
                    self._trigger_down(self.TRIGGERS[ev.axis], now)
            elif ev.type == pygame.CONTROLLERBUTTONDOWN and ev.button in self.PAD_BUTTONS:
                self._flush()
                self.act(self.PAD_BUTTONS[ev.button])
            elif ev.type == pygame.KEYDOWN and ev.key in self.KEYS:
                self._flush()
                self.act(self.KEYS[ev.key])
        if not self.suspended:
            self._chord(now)
            self._sticks()

    def _locate_pass(self):
        tm = self.tm
        self.progress['touge'] = project_pass(self.course['touge'], tm.lat, tm.lon) if tm.gnss_fix else None

    def _time_course(self):
        """The laps start anew, on the circuit chosen now. False: the recording has trouble."""
        self.progress['circuit'] = None
        self.timer = LapTimer(self.course['circuit'])
        self.position = PositionTimer(self.timer.course, self.timer)
        return self.hub.split_log(self.timer.course)

    def _locate_circuit(self):
        """コース選択 opens on the circuit where the car is, unless the one chosen is there as well: layouts share roads."""
        tm, near = self.tm, []
        self.here = None
        if not tm.gnss_fix or tm.lat is None or tm.lon is None:
            return
        for course in self.routes('circuit'):
            x, y = course.local_point(tm.lat, tm.lon)
            if math.hypot(x, y) <= course.length_m / 2 + HERE_M:  # Else no part of a closed line can be near.
                near.append((min(math.hypot(x - a, y - b) for a, b in course.xy), course))
        metres, nearest = min(near, key=lambda found: found[0], default=(math.inf, None))
        chosen = next((distance for distance, course in near if course is self.course['circuit']), math.inf)
        if min(metres, chosen) <= HERE_M:
            self.here = self.course['circuit'] if chosen <= HERE_M else nearest
            self.course_cursor['circuit'] = self.routes('circuit').index(self.here)

    def _take_courses(self):
        """The owner's own courses as they are on the Web now (dm_own), parked and with no recording open. One whose line did
        not move stays the one that is timed, with its laps; laps by an old line meet none by the new one."""
        if self.own.courses is self._own or not (self.auto.parked or self.own.erased):
            return
        self._own = self.own.courses
        routes, chosen = self.routes('circuit'), self.course['circuit']
        cursor = routes[self.course_cursor['circuit']]
        held = {course.id: course for course in routes if course.own}
        for course in self._own:
            if course.id in held:
                held[course.id].name = course.name
        routes[:] = [*(held.get(course.id, course) for course in self._own), *(course for course in routes if not course.own)]
        self.here = None

        def now(course):
            return next((other for other in routes if place(other.id) == place(course.id)), None)

        self.course['circuit'] = now(chosen) or next(course for course in routes if not course.own)
        self.course_cursor['circuit'] = routes.index(now(cursor) or self.course['circuit'])
        if self.course['circuit'] is chosen:
            return
        self._time_course()
        self._save()
        if now(chosen):
            self.tell('計測線が変わりました', '新しい計測線で計ります。前のタイムとは比べません', T.cold, 8)
        else:
            self.tell('コースがありません', '自分のコースがなくなりました。選び直してください', T.warn, 8)

    def _fix(self, when):
        tm = self.tm
        if self.panel.key == 'ghost' and not self.menu_open and not self.suspended:
            self.ghost.fix(tm, self.hub.seen['racebox'])
        previous, began = self.timer.last, self.timer.lap_start
        self.progress['circuit'] = self.position.update(tm.lat, tm.lon, when, tm.lap_fix, tm.speed_gnss)
        if self.timer.last is not previous:
            self._lap_day, self._lap_at = day_of(self.utc_now), time.monotonic()
            if not self._lap_cut:
                self.hub.log.lap(self.timer.last)  # A lap with a pause in it is timed, and no part of the recording.
        self._lap_cut = self.open.paused or self._lap_cut and self.timer.lap_start == began
        if self.mode.key == 'touge' and self.panel.key == 'course':
            self._locate_pass()  # Shown there alone, and located again as it opens.
        if self.drive.key == 'drag':
            self.drag.update(tm.itow_ms, tm.speed_gnss if tm.gnss_fix else None, tm.hacc_m, tm.altitude_m)
            for run in self.drag.finished:
                self.hub.log.drag(run)
            self.drag.finished.clear()
        self.camera = None
        if self.drive.key == 'street' and tm.gnss_fix:
            self.camera = self.cameras.update(tm.lat, tm.lon, tm.heading, tm.speed_gnss)
            if self.camera and self.camera[2]:
                self.beeps.start()
        else:
            self.cameras.end_hold()

    def _learn(self, now):
        # Only learn from a stable, engaged gear.
        t, e, s = self.tm, self.estimator, self.setup
        if not t.gear or not e.ratio or e.pending or (t.speed or 0) < 25 or abs(e.error) > s.tolerance:
            self.steady = None
            return
        if (not self.steady or self.steady[0] != t.gear or abs(self.steady[1] - t.speed) > 1.5
                or abs(self.steady[2] / e.ratio - 1) > .01):
            self.steady = t.gear, t.speed, e.ratio, now
        elif now - self.steady[3] >= 3:
            s.calib = round(s.calib * s.ratios[t.gear - 1] / e.ratio, 3)
            self.calibrate = False
            self.say(f'{t.gear}速で補正しました')
            self._save()

    @property
    def can_zero(self):
        return self.tm.racebox_connected and (self.speed_kmh or 0) < 1

    def _note(self, message):
        self.zero_message = message
        if self.panel.key == 'g':
            self.toast = (message, time.monotonic() + CAPTURE_S + 1)

    def _zero(self, button):
        hub, t = self.hub, self.tm
        if button == 'X' and hub.capture is not None:
            hub.capture = None  # Cancel only: the previous zero stays.
            self._note('測定を中止しました')
        elif button == 'X':
            if hub.leveling is not None:
                hub.leveling = self.zero_at = None
                self.zero.clear()
                self._zeroed('ゼロ点を解除しました')
        elif hub.capture is not None:
            return
        elif not t.racebox_connected:
            self._note('RaceBox が接続されていません')
        elif (self.speed_kmh or 0) >= 1:
            self._note('停車してから操作してください')
        else:
            hub.capture = Capture(time.monotonic())
            self._note('測定中…  動かさないでください')

    def _zeroed(self, message):
        self._forget_g()
        self._note(message)
        self._save()

    def _forget_g(self):
        """Peaks and trail measured from another zero; the graph's lines start anew."""
        t = self.tm
        self.traces.rezeroed()
        t.g_trail.clear()
        t.peak_lat_right = t.peak_lat_left = t.peak_accel = t.peak_brake = t.peak_total = 0.0

    def _zero_kept(self, changes):
        """The automatic zero changed something in this frame: keep it, without a word on screen."""
        if changes & {'first', 'shift', 'turned'}:
            self._forget_g()
        if changes & {'first', 'shift', 'stop'}:
            self.zero_at = int(time.time())
        changes.clear()
        self._save()

    @property
    def zero_when(self):
        """When the zero in use was measured: 10:42, or 12/23 10:42 on another day. '' if not known."""
        if self.zero_at is None:
            return ''
        at, today = time.localtime(self.zero_at), time.localtime(time.time())
        return time.strftime('%H:%M' if at[:3] == today[:3] else '%m/%d %H:%M', at)

    @property
    def true_utc(self):
        """The time (UTC, s) if it is known to be right: by the GPS with a fix, or a synchronised clock."""
        if self._fixed is not None:
            return self._fixed + _elapsed()
        return time.time() if self._synchronised else None

    def _keep_open(self, now):
        """The recording he started goes on: its note kept fresh, its card found again, its doubt settled."""
        opened, hub = self.open, self.hub
        if self.tm.utc and self.tm.gnss_fix:
            self._fixed = self.tm.utc.timestamp() - _elapsed()
        self._moved |= self.car_kmh > (1 if self.tm.speed_obd is None else 0)
        look = now - self._looked_at >= LOOK_S
        if look:
            self._looked_at = now
            self._synchronised = self._synchronised or dm_open.synchronised()
        log = hub.log
        writing = (log.enabled and not opened.paused and not self.card_bad and log.last_at is not None
                   and _elapsed() - log.last_at < 2)
        opened.count(writing)
        if self.notice is None and opened.failed is not self._warned:
            self._warned = opened.failed
            if self._warned:  # TF1, not the recording.
                self.tell('一時停止中です' if opened.paused else '記録しています' if opened.id else '記録を終了しました',
                          '再起動すると、記録中に戻ることがあります' if opened.paused else '再起動すると記録は続きません' if opened.id else
                          '再起動すると記録が続きます', T.warn, 8, 'chime')
        if opened.id is None:
            self._card_back(look)
            return
        if self._waited and writing and (log.path or log.obd):
            self._waited = False
            self.tell('記録を続けています', 'カードが見つかりました', T.ok, 6, 'beep')
        if look:
            opened.metres = self._metres()
        utc = self.true_utc
        settled = opened.settle(utc)
        if settled == 'old':
            self._another(utc)
        elif opened.paused:
            self._rest(now, utc)
        else:
            opened.refresh(log.last_at, None if opened.doubt else utc)
        if opened.id is None:
            return
        if look and hub.log.folder is None and (card := destination(self.storage_index))[0] is not None:
            hub.replace_log(*card, self.timer.course, True, opened.id, opened.paused)
            self.history.folder, self.history.device = card
            self._waited = not opened.paused

    def _card_back(self, look):
        """Stopped: a card put in, or back, is the one that history and sending look at from here on. Nothing starts."""
        log = self.hub.log
        found, device = self.watch.since(log.since)  # An older look is of the card before: each card is read once.
        self._card_went |= found == 'missing'
        if not (look if log.folder is None else found == 'ok' and (self._card_went or device != log.device)):
            return
        folder, device = destination(self.storage_index)
        if folder is None:
            return
        self._card_went = False
        self.hub.replace_log(folder, device, self.timer.course, False)  # Its band goes.
        self.history.folder, self.history.device = folder, device
        self._runs = None
        if self.panel.key == 'history':
            self.history.open(None)  # It may be another card: no question about a run of the last one stays open.
        self.auto.recover_soon()  # What was left open on it, and what was not sent yet.

    def _another(self, utc):
        """More than 3 hours lay before this start after all: what was recorded since is a session of its own. It
        goes on if we have driven, for he counts on it; parked, it stops as if it had never started."""
        opened, log, paused = self.open, self.hub.log, self.open.paused
        driving = self._moved and log.last_at is not None
        opened.begin(utc)
        opened.before = None  # How far it went since then is not known apart.
        session = opened.id
        if driving:
            self.hub.replace_log(log.folder, log.device, self.timer.course, True, session, paused)
            opened.pause(paused, utc)
            self.tell('別の記録で続けます', '前回から 3 時間以上。終了は L2+R2 を 3 秒', T.warn, 10, 'chime')
        else:
            opened.end()
            self.hub.replace_log(log.folder, log.device, self.timer.course, False)
            self.tell('記録していません', '前回から 3 時間以上たったため、終了しました', T.crit, 10, 'chime')
        for _, path in log.files:
            try:
                with _directory(log.folder, log.device) as fd:
                    write_session(path, session, fd)
            except OSError as exc:
                print('Session not noted:', type(exc).__name__, flush=True)

    def _remind(self, now):
        """Driving with nothing recorded: stopped, or paused."""
        speed, paused = self.car_kmh, self.open.paused
        self._moving_at = (self._moving_at or now) if speed >= MOVING_KMH and (
            paused or not self.hub.log.enabled) else None
        self._still_at = (self._still_at or now) if speed < 1 else None
        if self._still_at is not None and now - self._still_at >= PARKED_S:
            self.unrecorded_ok = False  # Another drive from here.
        if (self.unrecorded and not self.unrecorded_ok and now - self._reminded_at >= REMIND_S
                and self.chord_ready and self.camera_warning is None):
            self._reminded_at = now
            card = self.card_bad
            if paused:
                self.tell('一時停止のままです', '記録していません。再開は L2+R2 を 1 秒', T.crit, 6, 'chime',
                          'B  この走行では知らせない')
                return
            self.tell('記録を待っています' if card and self.open.id else '記録していません',
                      'カードを確認：設定 → 記録先' if card else HOW_TO_START, T.crit, 6, 'chime', 'B  この走行では知らせない')

    @property
    def unrecorded(self):
        """Driving, for MOVING_S by now, and nothing is recorded."""
        return self._moving_at is not None and time.monotonic() - self._moving_at >= MOVING_S

    def update(self):
        now = time.monotonic()
        self.hub.apply(self.tm, self.estimator, now, self._fix)
        self._keep_open(now)
        if self.traces.absent('oil_c') is not self.no_oil:
            self._no_oil(not self.no_oil)
        self._resumed()
        self._coach_gate()
        capture = self.hub.capture
        if capture is not None and ((self.speed_kmh or 0) >= 1 or not self.tm.racebox_connected):
            self.hub.capture = None
            self._note('中止しました。停車し RaceBox の接続を確認してください')
        elif capture is not None and capture.done(now):
            self.hub.capture = None
            try:
                level = capture.result()
            except ValueError as exc:
                self._note(str(exc))
            else:
                if self.hub.leveling is not None:  # The box points where it did.
                    level = Leveling(level.gravity, self.hub.leveling.heading_deg)
                self.hub.leveling = level
                self.zero.start(level)
                self.zero_at = int(time.time())
                self._zeroed('ゼロ点を設定しました')
        if self.hub.zero_changes:
            self._zero_kept(self.hub.zero_changes)
        self.history.poll()
        self.ghost.tick()
        self.web.update(self.speed_kmh)
        self._auto_sync()
        self.updater.tick()
        self._add_up()
        if self.calibrate:
            self._learn(now)

    def _add_up(self):
        """統計: the samples just recorded; older recordings only while none is written and nothing is sent."""
        if self.tm.utc:
            self.gps_clock = self.tm.utc.timestamp() - _elapsed()
        busy = self.writing or self.auto.state == 'sending' or self.web.occupied
        self._statistics(lambda: self.stats.update(self.hub.log, busy))

    def _statistics(self, work):
        """Whatever goes wrong in them costs neither the screen nor the buttons, nor memory: said once, and
        what is recorded from then on is added up from its files alone."""
        try:
            work()
        except Exception as exc:  # noqa: BLE001
            if self.hub.recorded is not None:
                print(f'Statistics: {dm_fault.where(exc)}; recordings only once closed', flush=True)
            self.hub.recorded = None
            self.stats.forget_live()

    def _auto_sync(self):
        auto, log = self.auto, self.hub.log
        drive = self.drive.key
        log.hint = drive, self.course[drive].id if drive in self.course else ''  # Upload hints (v2).
        level = self.hub.leveling
        log.zero = level and ('auto' if self.zero_auto else 'manual', *level.angles)
        # A run brought from history to the Web panel is the owner's to send.
        auto.update(self.speed_kmh, log.folder, log.device, log.path, self.web_session, recording=log.enabled,
                    drive=self.open.id)
        if auto.changed:
            auto.changed = False
            self._save(durable=not auto.on)  # A power cut must not turn it back on.
        if self.web.changed:
            self.web.changed = False
            self._save()
        self._take_courses()
        if (auto.files.untold and self.notice is None and not log.enabled and (self.speed_kmh or 0) < 5
                and self.panel.key != 'web'):
            self.notice, self.notice_until = FILES_NOTICE, None
        while not auto.receipts.empty():
            path, kind, receipt = auto.receipts.get_nowait()
            for entry in self.history.entries:
                if entry.path == path:
                    entry.uploads |= {kind}
                    entry.receipt = receipt

    @property
    def camera_warning(self):
        """(metres, limit, speeding) while a camera warning lasts, else None. On every screen over
        ストリート: the sound plays on all of them, the screen shows it where Display.draw lets it.

        speeding: 'over' or 'caution' (see dm_cameras.speeding) for the speed on screen (GNSS, or OBD
        while the receiver reports none) against the camera's limit; None below it, without a limit,
        or for a camera more than ON_PATH_M beside the line we drive along (a road alongside).
        """
        if self.drive.key != 'street' or not self.tm.gnss_fix or not self.camera:
            return None
        metres, limit, _, aside = self.camera
        return metres, limit, speeding(self.readouts.shown.speed, limit) if aside <= ON_PATH_M else None

    def _heat(self):
        """Start each temperature warning at its threshold, end it HEAT_CLEAR_C below (raw readings)."""
        for key, value in (('oil', self.tm.oil_c), ('coolant', self.tm.coolant_c)):
            if value is None:
                self.hot.discard(key)  # Not over: as hot when OBD is back, it says nothing new.
            elif value >= self.warn[key]:
                self.hot.add(key)
                due = self._heat_next.setdefault(key, self.warn[key])
                if value >= due:
                    self._heat_next[key] = due + HEAT_STEP_C * ((value - due) // HEAT_STEP_C + 1)
                    self._heat_due = self.heat_sound
            elif value <= self.warn[key] - HEAT_CLEAR_C:
                self.hot.discard(key)
                self._heat_next.pop(key, None)
        self._heat_due &= bool(self.hot)

    def _watch(self, now):
        """Set recording_problem: 'error' or 'nocard' at once; 'position' (written without one, with a
        RaceBox registered) or 'nothing' (no input at all) once lasting LOSS_GRACE_S after there was
        one, or while moving. Once shown, it stays until the position or input is back (not at a stop)."""
        state, t = self.record_state, self.tm
        self.linked |= {kind for kind, link in self.hub.link.items() if link == 'connected'}
        if t.racebox_connected:
            self._linked_at = now
        self._had_fix |= t.gnss_fix
        self._had_input |= t.racebox_connected or t.obd_connected
        problem = state if state == 'nocard' else None
        if state == 'error':  # One name for what a look finds first and the recorder then: one chime.
            card = self.card
            problem = card if card in ('stalled', 'full', 'halted') else 'failed'
        racebox = t.racebox_connected or 'racebox' in self.hub.addresses  # Else OBD alone is the plan.
        if (state in ('gps', 'obd') and not t.gnss_fix and racebox
                and (self._had_fix or self._lost_shown or (self.speed_kmh or 0) >= 5)):
            problem = 'position'
        elif state == 'waiting' and self._had_input:
            problem = 'nothing'
        if problem in LOST:
            if self._lost_at is None:
                self._lost_at = now
            if now - self._lost_at < LOSS_GRACE_S:
                problem = None
            else:
                self._lost_shown = True
        else:
            self._lost_at, self._lost_shown = None, False
        self.recording_problem = problem

    def render(self):
        now = time.monotonic()
        if self.show_max and now - self.max_at >= MAX_VIEW_S:
            self.show_max = False
        self.readouts.refresh(self.tm, now)
        self._heat()
        self._watch(now)
        self._remind(now)
        # Sound first, from the same warning as the screen: SDL mixes it on its own thread.
        warning = self.camera_warning if self.camera_sound else None
        sound = self.beeps.update(warning and warning[0], warning is not None and warning[2] == 'over', now)
        if sound:
            self.speaker.play(sound)
        # One trouble per chime: losing the position, then every input (or back), is one episode.
        trouble = 'lost' if self.recording_problem in LOST else self.recording_problem
        if (trouble == 'lost' and self._chimed != 'lost' and self.drive.key == 'street'
                and now - self._linked_at < LOSS_GRACE_S and now - self._lost_at < TUNNEL_S):
            trouble = None  # A tunnel, so far.
        if trouble != self._chimed and (trouble is None or warning is None):
            # Once for each new trouble; never over a camera's sounds, which it would cut off.
            self._chimed = trouble
            if trouble:
                self.speaker.play('chime')
        if self._heat_due and warning is None and not self.speaker.busy:
            self._heat_due = False
            self.speaker.play('heat')
        # Drawn, and heard, from the first frame on that nothing more urgent holds.
        if self.notice is None and self.untold:
            self.notice, self.notice_until, self.untold = self.untold, None, None
        notice = self.notice
        free = self.quitting is None and self.chord_at is None and self.camera_warning is None
        if notice is not None:
            if self.notice_until is None and free:
                self.notice_until = now + notice.seconds
                # The chime tells of trouble; the others answer him, as far as sounds are on.
                if notice.sound and (notice.sound == 'chime' or self.camera_sound):
                    self.speaker.play(notice.sound)
            elif self.notice_until is not None and now >= self.notice_until:
                self.notice = None
                if notice is FILES_NOTICE:
                    self.auto.files.choose(told=True)  # Only now do they go.
        self.watch.choose(self.storage_index)
        self.working = self.disk.update(self.watch.now[1] if self.card == 'ok' else None, now)
        self.display.draw(self, MODES, PEAK_PANELS)
        if self.notice_shown and free:
            self.display.tell(replace(self.notice, key='') if self.notice.key.startswith('B') and not self.on_drive else
                              self.notice)

    def _frame(self, guard):
        self.update()
        guard.set_active(self.measuring or self.notice is ENDING)  # Lit, if he is near.
        self.process_events()
        self.render()

    def _fallback(self, guard):
        """The minimal screen after repeated frame failures (dm_fault). The receivers and the recording
        run on their own threads; this keeps their samples drained. START then A quits, Y retries."""
        now = time.monotonic()
        hub = self.hub
        try:
            hub.apply(self.tm, self.estimator, now, lambda _when: None)
        except Exception:  # noqa: BLE001 - the queue must not grow while the screen is down.
            while not hub.samples.empty():
                hub.samples.get()
        self._add_up()
        try:
            self._keep_open(now)
        except Exception as exc:  # noqa: BLE001 - as above.
            print(f'Session: {dm_fault.where(exc)}', flush=True)
        guard.set_active(hub.log.enabled or self.measuring)
        for ev in pygame.event.get():
            button = None
            if ev.type == pygame.QUIT:
                self.running = False
            elif ev.type == pygame.CONTROLLERDEVICEADDED:
                self._open_pad(ev.device_index)
            elif ev.type == pygame.CONTROLLERDEVICEREMOVED:
                self.pads.pop(ev.instance_id, None)
            elif ev.type == pygame.CONTROLLERBUTTONDOWN:
                button = self.PAD_BUTTONS.get(ev.button)
            elif ev.type == pygame.KEYDOWN:
                button = self.KEYS.get(ev.key)
            if self.quitting is not None:
                if button == 'A' and now - self.quitting >= CONFIRM_DELAY:
                    self.quitting = None
                    try:
                        self._quit()
                    finally:
                        self.running = False  # run() closes the recording either way (.closed).
                elif button in ('B', 'START'):
                    self.quitting = None
            elif button == 'START':
                self.quitting = now
            elif button == 'Y':
                # Back on the mode's first panel: the one that kept failing may fail again at once.
                self.faults.reset()
                self.beeps = CameraBeeps()  # Its tone was stopped: a camera still ahead starts afresh.
                self._enter(self.mode_idx, 0)
                self._retry = now, 1
        try:
            status = self.storage_status
        except Exception:  # noqa: BLE001 - the state line is a nicety; the screen must still come up.
            status = ''
        try:
            fonts = self.display.f.jp, self.display.f.jp
        except Exception:  # noqa: BLE001 - no app fonts: the English fallback.
            fonts = None
        dm_fault.draw(self.screen, fonts, status, self.faults.last, self.quitting is not None,
                      self.phase == 'recording')

    def _next_panel(self):
        """After Y on the minimal screen: a panel failing within RETRY_S gives way to the next, once
        round the mode; a place gives way to the driving mode under it. True when it did."""
        now, retry = time.monotonic(), self._retry
        self._retry = None
        place = self.mode_idx >= len(DRIVES)
        if retry is None or now - retry[0] >= RETRY_S or (not place and retry[1] >= len(self.mode.panels)):
            return False
        try:
            if place:
                self._enter(self.last_drive)
            else:
                self._enter(self.mode_idx, (self.panel_idx[self.mode.key] + 1) % len(self.mode.panels))
        except Exception:  # noqa: BLE001 - leaving it failed too: counted as the frame's fault.
            return False
        self._retry = now, 1 if place else retry[1] + 1
        return True

    def run(self):
        clock = pygame.time.Clock()
        try:
            self.hub.start()
            self.auto.start()
            self.watch.start()
            self.stats.collector.start()
            self.updater.work.start()
            with Inhibitor() as guard:
                while self.running:
                    clock.tick(30)
                    try:
                        if self.faults.safe:
                            self._fallback(guard)
                        else:
                            self._frame(guard)
                    except Exception as exc:  # noqa: BLE001 - a screen's fault never ends the app or the recording.
                        if self._next_panel():
                            continue
                        self.faults.failed(exc, time.monotonic())
                        if self.faults.safe:
                            self.speaker.play('stop')  # No camera warning there: no tone left looping.
                        continue  # Never show a half-drawn frame.
                    if self.splash is not None:
                        self.splash.close()
                        self.splash = None
                    pygame.display.flip()
                    self.updater.drawn()
            self.updater.end()
        finally:
            self.speaker.play('stop')  # Before the joins below, which can take seconds.
            self.watch.close()
            self.auto.close()
            self.ghost.clear()
            self.web.close()
            self.hub.close()
            if self.open.id is not None:  # Not stopped by him: a deploy, or the system. The next run goes on.
                self.open.refresh(self.hub.log.last_at, self.true_utc)
                self.open.save()
            self._statistics(self.stats.close)  # After the recorder: the recording it just closed is taken over.
            self.history.close()
            pygame.quit()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--window', action='store_true', help='640x480 desktop window')
    args = parser.parse_args()
    if sys.platform == 'linux':
        # ROCKNIX pipes core dumps to a handler even with RLIMIT_CORE=0.
        # Don't expose the Web credential, GPS tracks or device addresses.
        import ctypes
        if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0):  # PR_SET_DUMPABLE
            raise SystemExit('Cannot disable process dumps')
    SPLASH.pump()
    ui = DriveModeUI(windowed=args.window, splash=SPLASH)
    signal.signal(signal.SIGTERM, lambda *_: setattr(ui, 'running', False))
    ui.run()
