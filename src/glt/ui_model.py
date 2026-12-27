# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Local view state only. The core owns every capture and vehicle decision."""

from collections import deque

from ._timing import display_ms


PAGES = {
    'STREET': ('Dashboard', 'Tachometer', 'Gear', 'Engine'),
    'CIRCUIT': ('Telemetry', 'Session'),
    'TOUGE': ('Speed sources', 'Dashboard'),
    'HISTORY': ('Signal history', 'Storage'),
    'DEVICES': ('Overview', 'Speed sources'),
    'SETTINGS': ('Recording', 'Vehicle'),
}
BENCH_PAGES = {
    'STREET': ('Dashboard', 'Tachometer', 'Engine'),
    'DEVICES': ('Overview', 'Sources', 'IMU', 'Satellites', 'Storage'),
}
PAIR_PAGES = {
    **PAGES,
    'CIRCUIT': ('Lap Timer', 'Sector', 'Telemetry', 'G-Force', 'Engine data', 'Session'),
}
RATES = (1, 5, 10, 25, 'MAX', 'OFF')
HOLD = .8
WINDOW_MS = 12_000
_OBD = ('obd_kmh', 'rpm', 'coolant_c', 'oil_c', 'volts')
_BENCH_OBD = _OBD + ('intake_c', 'map_kpa', 'baro_kpa', 'throttle_pct', 'pedal_pct', 'fuel_lph')


def lap_time(ns):
    ms = display_ms(ns)
    if ms is None:
        return '--'
    return f'{ms // 60000}:{ms // 1000 % 60:02}.{ms % 1000:03}'


def delta_time(ns):
    ms = display_ms(ns)
    if ms is None:
        return '--'
    return f'{ms / 1000:+.3f}' if ms else '0.000'


class Display:
    """Consume complete snapshots; presses can return one revision-bound IPC request."""

    def __init__(self, *, bench=False):
        self.bench = bench
        self.source = 'BENCH' if bench else 'DEMO'
        self.panels = BENCH_PAGES if bench else PAGES
        self.modes = tuple(self.panels)
        self.mode = self.modes[0]
        self.pages = dict.fromkeys(self.modes, 0)
        self.dialog = None
        self.held = None
        self.exit = False
        self.pad = False
        self.trace = deque(maxlen=128)
        self.cursor = None
        self.heartbeat = None
        self.state = {}
        self.error = 'connecting'
        self.rejection = ''

    @property
    def page(self):
        return self.panels[self.mode][self.pages[self.mode]]

    @property
    def pair(self):
        return self.panels is PAIR_PAGES

    @property
    def timing(self):
        timing = self.state.get('timing')
        if self.pair and not self.state.get('privacy') and timing and timing['source'] == 'synthetic-pair':
            return timing
        return {}

    @property
    def values(self):
        return {} if self.state.get('privacy') else self.state.get('values', {})

    @property
    def gps_fix(self):
        values = self.values
        fix, flags = values.get('fix'), values.get('fix_flags')
        if fix is None or flags is None:
            return '--'
        return '3D FIX' if fix == 3 and flags & 1 else 'NO FIX'

    @property
    def threshold(self):
        if not self.bench and self.state.get('vehicle_confirmed') and not self.state.get('privacy'):
            return self.state.get('shift_rpm')

    @property
    def gear(self):
        if not self.bench and self.state.get('vehicle_confirmed') and not self.state.get('stale'):
            return self.values.get('gear')

    @property
    def shift(self):
        rpm = self.values.get('rpm')
        return rpm is not None and self.threshold is not None and rpm >= self.threshold

    def sensor(self, name):
        if not self.state:
            return 'OFFLINE'
        if self.state.get('privacy'):
            return 'PRIVATE'
        if name == 'IMU':
            if not (self.bench or self.pair):
                return 'N/A'
            channels = ('accel_x_g', 'accel_y_g', 'accel_z_g') if self.bench else ('lat_g', 'lon_g')
        elif name == 'GPS':
            channels = ('gps_kmh',)
        else:
            channels = _BENCH_OBD if self.bench else _OBD
        values = self.values
        if any(values.get(c) is not None for c in channels):
            return 'LIVE'
        reason = self.state.get('reasons', {}).get(channels[0])
        return reason.upper().replace('_', ' ') if reason else 'NO DATA'

    @property
    def badge(self):
        if not self.state:
            return 'OFFLINE'
        if self.state.get('privacy'):
            return 'PRIVATE'
        if self.state.get('reason') == 'storage':
            return 'SD ERR'
        if self.state['recording']:
            return 'REC'
        if self.bench:
            return 'VIEW'
        if self.timing.get('state') == 'complete':
            return 'FINISH'
        return 'WAIT' if self.state['reason'] == 'waiting' else 'STOPPED'

    @property
    def notice(self):
        s = self.state
        if not s:
            peer = 'RECEIVER' if self.bench else 'CORE'
            return f'{peer} {self.error.upper()}  /  RETRYING'
        if self.badge == 'SD ERR':
            return 'STORAGE  /  ' + (s.get('storage_error') or 'unavailable').upper().replace('_', ' ')
        if self.rejection:
            if self.rejection in ('timeout', 'unavailable'):
                return 'NO ACKNOWLEDGEMENT  /  CHECK CURRENT STATUS'
            return 'REFUSED  /  ' + self.rejection.upper().replace('_', ' ')
        if s['privacy']:
            return 'PRIVATE  /  CAPTURE AND TELEMETRY OFF'
        if self.bench:
            signal = 'SPEED UNAVAILABLE' if s['stale'] else s['motion'].upper()
            logging = f'GPS LOG {s["preset"]}' if s['recording'] else 'NOT RECORDING'
            return f'{signal}  /  {logging}'
        if self.pair:
            stage = self.timing.get('state', 'unavailable').upper()
            return f'SYNTHETIC PAIR  /  {stage}  /  GPS {s["preset"]}'
        if s['can_confirm']:
            return 'NO SPEED YET  /  X  CONFIRM PARKED FOR SETUP'
        if s['stale']:
            return 'SPEED UNAVAILABLE  /  ' + ('SETUP UNLOCKED' if s['setup_allowed'] else 'SETUP LOCKED')
        return f"{s['motion'].upper()}  /  {s['mode']}  /  GPS {s['preset']}  {s['gps_hz']} Hz"

    @property
    def actions(self):
        s = self.state
        actions = []
        if self.bench:
            return actions
        if not self.pair and s.get('can_confirm') and not s.get('privacy'):
            actions.append('confirm-parked')
        if s.get('recording'):
            actions.append('stop')
        if not self.pair and s.get('parked') and s.get('reason') in ('stopped', 'privacy', 'storage'):
            actions.append('resume')
        if s and not s['privacy']:
            actions.append('privacy')
        return actions

    @property
    def rate_editable(self):
        return not (self.bench or self.pair) and self.state.get('parked') and self.state.get('reason') == 'stopped'

    def cancel(self):
        self.held = self.dialog = self.cursor = None
        self.rejection = ''

    def disconnect(self, reason):
        self.state = {}
        self.error = reason
        self.trace.clear()
        self.cursor = None
        if self.dialog not in ('navigator', 'app'):
            self.cancel()

    def update(self, state, now):
        if state.get('source') != self.source:
            self.disconnect('wrong source')
            return
        pair = state.get('replay_pair') is True
        if not self.bench and self.pair != pair:
            self.cancel()
            self.panels = PAIR_PAGES if pair else PAGES
            self.mode = 'CIRCUIT' if pair else 'STREET'
            self.pages = dict.fromkeys(self.modes, 0)
            self.trace.clear()
        # A responsive socket serving the same frozen sample is not a live core.
        key = state['revision'], state['t_ms']
        if self.heartbeat != key:
            self.heartbeat, self.received = key, now
        elif now - self.received >= .5:
            self.disconnect('stale')
            return
        previous = self.state
        old_actions = self.actions if self.dialog == 'actions' else None
        self.state = state
        if self.dialog in ('actions', 'privacy', 'stop', 'rate'):
            if (previous['revision'] != state['revision']
                    or (self.dialog == 'rate' and not self.rate_editable)
                    or (self.dialog == 'actions' and old_actions != self.actions)
                    or (self.dialog in ('privacy', 'stop') and self.dialog not in self.actions)):
                self.cancel()
        if self.bench:
            return  # The parked receiver is strictly current-readings-only.
        if previous.get('revision') != state['revision'] or state['privacy']:
            self.trace.clear()
            self.cursor = None
        if not state['privacy']:
            t = state['t_ms']
            if not self.trace or self.trace[-1]['t_ms'] < t:
                self.trace.append(state)
            while self.trace and self.trace[0]['t_ms'] < t - WINDOW_MS:
                self.trace.popleft()
            if self.cursor is not None and self.cursor < self.trace[0]['t_ms']:
                self.cursor = None

    def _request(self, action, **options):
        self.cancel()
        return action, self.state['revision'], options

    def release(self, key):
        if key == 'a':
            self.held = None

    def tick(self, now):
        if self.state and now - self.received >= .5:
            self.disconnect('stale')
        if self.held is not None and now - self.held >= HOLD:
            return self._request(self.dialog, confirm=True)

    def press(self, key, now):
        self.rejection = ''
        if key == 'b':
            self.cancel()
            return
        step = {'left': -1, 'right': 1}.get(key, 0)
        mode_step = {'l1': -1, 'r1': 1}.get(key, 0)
        vertical = {'up': -1, 'down': 1}.get(key, 0)
        if self.dialog == 'app':
            self.exit = key == 'a'
        elif self.dialog == 'navigator':
            if key == 'a':
                self.mode = self.browse
                self.pages[self.mode] = self.choice
                self.cancel()
            elif mode_step or vertical:
                self.browse = self.modes[(self.modes.index(self.browse) + mode_step + vertical) % len(self.modes)]
                self.choice = self.pages[self.browse]
            elif step:
                self.choice = (self.choice + step) % len(self.panels[self.browse])
        elif self.dialog == 'actions':
            if key == 'a':
                action = self.actions[self.choice]
                if action == 'resume':
                    return self._request(action)
                if action == 'confirm-parked':
                    return self._request(action, confirm=True)
                self.dialog = action
            elif vertical:
                self.choice = (self.choice + vertical) % len(self.actions)
        elif self.dialog in ('stop', 'privacy'):
            if key == 'a' and self.held is None:
                self.held = now
        elif self.dialog == 'rate':
            if key == 'a':
                return self._request('rate', gps_hz=RATES[self.choice])
            if step:
                self.choice = (self.choice + step) % len(RATES)
        elif mode_step or step:
            self.cursor = None
            self.mode = self.modes[(self.modes.index(self.mode) + mode_step) % len(self.modes)]
            self.pages[self.mode] = (self.pages[self.mode] + step) % len(self.panels[self.mode])
        elif key == 'select':
            self.dialog, self.browse, self.choice = 'navigator', self.mode, self.pages[self.mode]
        elif key == 'start':
            self.dialog = 'app'
        elif key == 'x' and self.actions:
            self.dialog, self.choice = 'actions', 0
        elif key == 'y' and 'privacy' in self.actions:
            self.dialog = 'privacy'
        elif key == 'a' and self.page == 'Recording' and self.rate_editable:
            self.dialog = 'rate'
            preset = self.state['preset']
            self.choice = RATES.index(preset if preset in ('MAX', 'OFF') else self.state['gps_hz'])
        elif key in ('earlier', 'later') and self.page == 'Signal history' and self.trace:
            t = self.cursor if self.cursor is not None else self.trace[-1]['t_ms']
            target = t + (-500 if key == 'earlier' else 500)
            self.cursor = None if target >= self.trace[-1]['t_ms'] else max(self.trace[0]['t_ms'], target)
