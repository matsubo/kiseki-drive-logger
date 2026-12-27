# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Single-owner synthetic drive. Input, motion and display precede recording policy."""

from collections import OrderedDict
from dataclasses import replace
import math
import os
from pathlib import Path
import re
import secrets

from .ipc import CoreError, VERSION, _private
from .recording import Recorder, RecordingError, Sample
from .street import demo_vehicle


TICK = 40_000_000
_FRESH = 250_000_000
_RATES = {1: 'ECO', 5: 'NORMAL', 10: 'SPORT', 25: 'CIRCUIT', 'MAX': 'MAX', 'OFF': 'OFF'}
_DEFAULTS = {'STREET': 1, 'TOUGE': 10, 'CIRCUIT': 25}
_CAR = demo_vehicle()
_OBD = ('rpm', 'coolant_c', 'oil_c', 'volts')
_KEYS = ('speed_kmh', 'gps_kmh', 'obd_kmh', *_OBD, 'gear')


def _garage():
    def limits(rule):
        return [rule.high_c, rule.clear_c, rule.hold_ms]
    return {'confirmed': True, 'shift': _CAR.shift_rpm, 'coolant': limits(_CAR.coolant),
            'oil': limits(_CAR.oil), 'gps': 0, 'obd': 1, 'paired': [0, 1], 'radio': True}


def demo_samples(tick, delay, config):
    """25 Hz time slots: 8 s stationary, 10 s driving, 2 s lost. Never fill skipped slots."""
    slot = tick - delay
    if slot < 0 or not config['radio']:
        return
    phase = slot % 500
    if phase >= 450:
        return
    speed = 0 if phase < 200 else 30 + (phase - 200) * 0.2
    ns = tick * TICK
    if config['gps'] != -1:
        gps = 'gps1' if config['gps'] == 0 else 'gps2'
        yield Sample(gps, 1, slot + 1, ns, ns, 'speed_kmh', 'km/h', round(speed, 1))
    if config['obd'] in (1, 3):  # Device 4 simulates a link with no ECU.
        obd = 'obd1' if config['obd'] == 1 else 'obd2'
        rpm = round(speed * 1000 * _CAR.final_drive * _CAR.ratios[1] / (60 * _CAR.circumference_m))
        for key, unit, value in (('speed_kmh', 'km/h', round(speed)), ('rpm', 'rpm', max(820, rpm)),
                                 ('coolant_c', '°C', 91 + phase // 25), ('oil_c', '°C', 104), ('volts', 'V', 14.1)):
            yield Sample(obd, 1, slot + 1, ns, ns, key, unit, value)


def _usable(sample, now):
    value = sample.value
    return (sample.quality == 'valid' and type(value) in (int, float) and math.isfinite(value)
            and 0 <= now - sample.rx_ns <= _FRESH
            and (sample.channel not in ('speed_kmh', 'rpm', 'volts') or value >= 0))


class _Inputs:
    """Retain one reading per channel; no route, history or derived trip totals."""

    def __init__(self, confirmed):
        self.confirmed = confirmed
        self.latest = {}
        self.values = dict.fromkeys(_KEYS)
        self.motion = 'unknown'
        self.ever_live = self.initial_setup = False
        self.last_speed = self.slow_since = self.gear_since = self.gear = None

    def update(self, now, samples, devices):
        for sample in samples:
            name = sample.channel
            if name == 'speed_kmh':
                name = 'gps_kmh' if devices[sample.device_id] == 'GPS' else 'obd_kmh'
            if name not in _OBD and name not in ('gps_kmh', 'obd_kmh'):
                continue
            old = self.latest.get(name)
            if old is None or (sample.epoch, sample.seq) > (old.epoch, old.seq):
                self.latest[name] = sample
        for name, sample in self.latest.items():
            self.values[name] = sample.value if _usable(sample, now) else None
        gps, obd = self.values['gps_kmh'], self.values['obd_kmh']
        speed = self.values['speed_kmh'] = gps if gps is not None else obd
        if speed is None:
            self.motion = 'unknown'
            self.last_speed = self.slow_since = self.gear = self.values['gear'] = None
            return
        self.ever_live = True
        newest = max(self.latest[k].rx_ns for k in ('gps_kmh', 'obd_kmh') if self.values[k] is not None)
        if self.last_speed is None or newest - self.last_speed > _FRESH:
            self.slow_since = self.gear = None
        self.last_speed = newest
        if speed >= 5 or (obd is not None and obd >= 5):
            self.motion, self.slow_since = 'moving', None
        else:
            if self.slow_since is None:
                self.slow_since = newest
            self.motion = 'parked' if newest - self.slow_since >= 3_000_000_000 else 'stationary'
        gear = _CAR.candidate(speed, self.values['rpm']) if self.confirmed else None
        if gear != self.gear:
            self.gear, self.gear_since = gear, newest
        self.values['gear'] = gear if gear and newest - self.gear_since >= 150_000_000 else None


class Drive:
    def __init__(self, root, *, mode='STREET', gps_hz=None, config=None, setup_revision=1):
        self.root = Path(root).absolute()
        self.config = config if config is not None else _garage()
        self.setup_revision = setup_revision
        self.devices = {}
        if self.config['gps'] != -1:
            self.devices['gps1' if self.config['gps'] == 0 else 'gps2'] = 'GPS'
        if self.config['obd'] != -1:
            self.devices['obd1' if self.config['obd'] == 1 else 'obd2'] = 'OBD'
        self.inputs = _Inputs(self.config['confirmed'])
        self.mode = mode
        if gps_hz is None:
            gps_hz = self.config.get('gps_hz')
        self.rate = _DEFAULTS[mode] if gps_hz is None else gps_hz
        self.revision = secrets.token_hex(16)
        self._requests = OrderedDict()
        self.now = self.seq = self.gps_received = self.gps_selected = 0
        self.stopped = self.privacy = False
        self.writer = self.last_committed = self.storage_error = self._fd = self._identity = None
        try:
            self._verify_storage()
        except RecordingError as exc:
            self.storage_error = exc.reason

    def _verify_storage(self):
        try:
            if any(p.casefold() in ('.glt-trash', '.glt-protected') for p in self.root.parts):
                raise RecordingError('mismatch')
            identity = _private(self.root)
            if self._fd is None:
                self._fd = os.open(self.root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
                info = os.fstat(self._fd)
                self._identity = info.st_dev, info.st_ino
            if identity != self._identity:
                raise RecordingError('mismatch')
        except FileNotFoundError as exc:
            raise RecordingError('missing') from exc
        except (CoreError, OSError) as exc:
            raise RecordingError('mismatch') from exc

    def _end(self, error=None):
        writer, self.writer = self.writer, None
        if writer is not None:
            try:
                if error is None:
                    self._verify_storage()
                    writer.close()
            except RecordingError as exc:
                error = exc
            self.last_committed = writer.last_committed_seq
            if error is not None:
                # Release the writer without a final commit to a lost or replaced directory.
                writer.__exit__(type(error), error, error.__traceback__)
        if error is not None:
            self.storage_error = error.reason
        self.revision = secrets.token_hex(16)

    def close(self):
        if self.writer:
            self._end()
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def advance(self, now, samples):
        self.seq += 1
        self.now = now
        samples = tuple(samples)
        self.inputs.update(now, samples, self.devices)
        if self.privacy or self.stopped or self.storage_error:
            return
        try:
            self._verify_storage()
            if self.writer is None:
                # Decide once for this instant, not in device order: an OBD
                # trigger must still count a simultaneous GPS input set to OFF.
                if not any(_usable(s, now) and (self.devices[s.device_id] != 'GPS' or self.rate != 'OFF')
                           for s in samples):
                    return
                self.writer = Recorder(self.root, secrets.token_hex(16), mode=self.mode,
                                       vehicle_id='demo-zc33s' if self.config['confirmed'] else 'unknown',
                                       devices=self.devices, preset=_RATES[self.rate],
                                       setup_revision=self.setup_revision, setup_config=self.config,
                                       root_identity=self._identity)
                self.origin = min(min(s.rx_ns, s.t_ns) for s in samples)
                self.gps_received = self.gps_selected = 0
                self.last_committed = None
                self.revision = secrets.token_hex(16)
            for s in samples:
                local = s if not self.origin else replace(s, t_ns=s.t_ns - self.origin, rx_ns=s.rx_ns - self.origin)
                if s.quality == 'valid' and not _usable(s, now):
                    local = replace(local, value=None, quality='invalid')
                decision = self.writer.append(local)
                if self.devices[s.device_id] == 'GPS' and s.channel == 'speed_kmh':
                    self.gps_received += 1
                    self.gps_selected += decision == 'selected'
            self.writer.tick(now - self.origin)
            self.last_committed = self.writer.last_committed_seq
        except RecordingError as exc:
            self._end(exc)

    def snapshot(self, public=False):
        inp = self.inputs
        motion = 'unknown' if public and self.privacy else inp.motion
        parked = motion == 'parked'
        reason = ('privacy' if self.privacy else 'storage' if self.storage_error else
                  'stopped' if self.stopped else 'waiting' if not self.writer else None)
        view = dict(version=VERSION, source='DEMO', seq=self.seq, t_ms=self.now // 1_000_000,
                    mode=self.mode, gps_hz={'MAX': 25, 'OFF': 0}.get(self.rate, self.rate),
                    motion=motion, parked=parked, stale=self.privacy or motion == 'unknown',
                    privacy=self.privacy, recording=self.writer is not None, reason=reason,
                    values=dict.fromkeys(_KEYS) if self.privacy else inp.values.copy())
        if not public:
            view.update(revision=self.revision, preset=_RATES[self.rate], storage_error=self.storage_error,
                        session_id=self.writer.path.stem if self.writer else None,
                        can_confirm=not inp.ever_live and not inp.initial_setup,
                        setup_allowed=parked or (not inp.ever_live and inp.initial_setup),
                        vehicle_confirmed=inp.confirmed, shift_rpm=self.config['shift'] if inp.confirmed else None,
                        gps_received=0 if self.privacy else self.gps_received,
                        gps_selected=0 if self.privacy else self.gps_selected,
                        last_committed_seq=None if self.privacy else self.last_committed)
        return view

    def control(self, action, revision, *, request_id=None, confirm=False, gps_hz=None):
        if request_id is None:
            request_id = secrets.token_hex(16)
        if (not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', request_id)
                or not isinstance(revision, str) or not isinstance(action, str) or type(confirm) is not bool
                or (action == 'rate' and (type(gps_hz) not in (int, str) or gps_hz not in _RATES))
                or (action != 'rate' and gps_hz is not None)):
            raise CoreError('invalid')
        signature = action, revision, confirm, gps_hz
        if request_id in self._requests:
            previous, error = self._requests[request_id]
            if previous != signature:
                raise CoreError('conflict')
            if error:
                raise CoreError(error)
            return self.snapshot()  # Never replay telemetry captured before a privacy change.
        if revision != self.revision:
            raise CoreError('conflict')
        if len(self._requests) == 128:
            self._requests.popitem(last=False)
        try:
            self._apply(action, confirm, gps_hz)
        except CoreError as exc:
            self._requests[request_id] = signature, exc.reason
            raise
        self._requests[request_id] = signature, None
        self.revision = secrets.token_hex(16)
        return self.snapshot()

    def _apply(self, action, confirm, gps_hz):
        if action in ('privacy', 'stop', 'confirm-parked') and not confirm:
            raise CoreError('confirm')
        if action == 'confirm-parked':
            if self.inputs.ever_live:
                raise CoreError('not_parked')
            self.inputs.initial_setup = True
        elif action in ('stop', 'privacy'):
            self._end()
            self.stopped = True
            if action == 'privacy':
                self.privacy = True
        elif action in ('rate', 'resume'):
            if self.inputs.motion != 'parked':
                raise CoreError('not_parked')
            if action == 'rate':
                if not self.stopped or self.privacy or self.storage_error:
                    raise CoreError('not_stopped')
                self.rate = gps_hz
            else:
                if not self.stopped and not self.storage_error:
                    raise CoreError('not_stopped')
                try:
                    self._verify_storage()
                except RecordingError as exc:
                    raise CoreError('storage') from exc
                self.storage_error = None
                if self.privacy:
                    # Even the response to resume must not expose a private reading.
                    self.inputs = _Inputs(self.config['confirmed'])
                    self.inputs.ever_live = True
                self.privacy = self.stopped = False
        else:
            raise CoreError('invalid')
