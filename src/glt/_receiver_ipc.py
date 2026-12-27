# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Read-only native bench snapshots. No browser listener, control path or recording access."""

import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import selectors
import stat
import sys
from time import monotonic_ns

from . import ipc
from ._recording_db import _directory_lock
from .sensors import status


_SOCKET = 'bench.sock'
_IMU = ('accel_x_g', 'accel_y_g', 'accel_z_g', 'gyro_x_dps', 'gyro_y_dps', 'gyro_z_dps')
_GPS = _IMU + ('satellites', 'fix', 'fix_flags', 'h_acc_m', 'pdop')
_OBD = ('coolant_c', 'oil_c', 'ecu_v', 'intake_c', 'map_kpa', 'baro_kpa', 'throttle_pct', 'pedal_pct', 'fuel_lph')


def bench_status(runtime, *, timeout=.2):
    view = ipc._call(runtime, True, timeout, {'action': 'status'}, socket_name=_SOCKET)
    if view.get('source') != 'BENCH':
        raise ipc.CoreError('source')
    return view


def tmpfs_mount(table, runtime, mount_id, device):
    rows = [fields for line in table.splitlines() if len(fields := line.split()) >= 10 and fields[2] == device]
    if len(rows) != 1:
        return False
    row = rows[0]
    point = Path(row[4])
    return (row[0] == str(mount_id) and row[3] == '/' and point != Path('/') and point in runtime.parents
            and row[-4:-2] == ['-', 'tmpfs'] and 'rw' in row[5].split(',') and 'rw' in row[-1].split(','))


def _require_tmpfs(runtime, fd):
    # Verify the *opened* directory, not just its pathname or a /run prefix.
    if sys.platform != 'linux' or os.geteuid() == 0:
        raise ipc.CoreError('unavailable')
    for parent in runtime.parents:
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022):
            raise ipc.CoreError('unavailable')
    number = os.fstat(fd).st_dev
    fdinfo = Path(f'/proc/self/fdinfo/{fd}').read_text().splitlines()
    mount_id = next((line.split()[-1] for line in fdinfo if line.startswith('mnt_id:')), None)
    if not tmpfs_mount(Path('/proc/self/mountinfo').read_text(), runtime, mount_id,
                       f'{os.major(number)}:{os.minor(number)}'):
        raise ipc.CoreError('unavailable')


@contextmanager
def listener(runtime):
    from .core import _listen

    identity = ipc._private(runtime)
    with _directory_lock(runtime, writable=True) as (fd, actual):
        if identity != actual or any(name != _SOCKET for name in os.listdir(fd)):
            raise ipc.CoreError('unavailable')
        _require_tmpfs(runtime, fd)
        with _listen(runtime / _SOCKET) as sock:
            yield sock


class BenchView:
    """Take a fresh allowlisted projection on demand; never serialize a sensor or Sample."""

    def __init__(self, sources, now, capture=None):
        self.gps = [s for s in sources if s.kind == 'GPS']
        self.obd = next((s for s in sources if s.kind == 'OBD'), None)
        self.now, self.capture = now, capture
        self.revision = secrets.token_hex(16)

    @property
    def seq(self):
        return self.now() // 40_000_000

    def _select_gps(self, now):
        # Keep all GPS and IMU channels together, including during fix acquisition.
        connected = fresh = None
        for source in self.gps:
            if source.sensor is None:
                continue
            if status(now, gps=source.sensor).gps_speed.value is not None:
                return source
            if fresh is None and (source.latest('fix', now) is not None or source.latest('accel_x_g', now) is not None):
                fresh = source
            if connected is None:
                connected = source
        return fresh or connected

    def snapshot(self, public):
        now = self.now()
        gps = self._select_gps(now)
        obd = self.obd
        state = status(now, gps=gps.sensor if gps else None, obd=obd.sensor if obd else None)
        speeds = {'gps_kmh': state.gps_speed, 'obd_kmh': state.obd_speed, 'rpm': state.rpm}
        values = {key: reading.value for key, reading in speeds.items()}
        values.update(speed_kmh=state.speed.value, gear=None)
        for key in _GPS:
            values[key] = gps.latest(key, now) if gps else None
        for key in _OBD:
            values['volts' if key == 'ecu_v' else key] = obd.latest(key, now) if obd else None
        pressure, ambient = values['map_kpa'], values['baro_kpa']
        values['boost_bar'] = ((pressure - ambient) / 100
                               if pressure is not None and ambient is not None and ambient > 0 else None)
        motion = {True: 'stationary', False: 'moving', None: 'unknown'}[state.stopped]
        capture = self.capture
        error = capture is not None and capture.failed
        rate = capture.rate if capture else 'OFF'
        preset = {1: 'ECO', 5: 'NORMAL', 10: 'SPORT', 25: 'CIRCUIT'}.get(rate, rate)
        return dict(version=ipc.VERSION, source='BENCH', seq=now // 40_000_000, t_ms=now // 1_000_000,
                    revision=self.revision, mode='BENCH', privacy=False, motion=motion, parked=False,
                    stale=motion == 'unknown', values=values, reasons={k: v.reason for k, v in speeds.items()},
                    recording=capture is not None and not error, reason='storage' if error else None if capture else 'stopped',
                    storage_error='unavailable' if error else None, can_confirm=False, setup_allowed=False,
                    vehicle_confirmed=False, shift_rpm=None, session_id=None, last_committed_seq=None,
                    gps_hz={'OFF': 0, 'MAX': 25}.get(rate, rate), preset=preset,
                    gps_received=sum(s.frames for s in self.gps), gps_selected=capture.selected if capture else 0)


class Publisher:
    """Reuse the bounded core server with only its read-only dispatch route registered."""

    def __init__(self, sock, view):
        from .core import _Server

        self.sock, self.view = sock, view
        self.poll = selectors.DefaultSelector()
        self.server = _Server(self.poll, view)

    def __enter__(self):
        self.poll.register(self.sock, selectors.EVENT_READ)
        return self

    def __exit__(self, *exc):
        self.server.close()
        self.poll.close()

    def pump(self, timeout):
        for key, _ in self.poll.select(timeout):
            if key.fileobj is self.sock:
                self.server._accept(self.sock, True)
            else:
                self.server._read(key.fileobj, key.data)
        now = monotonic_ns()
        for sock, client in tuple(self.server.clients.items()):
            if now >= client.deadline:
                self.server._drop(sock)
            elif client.waiting:
                self.server._reply(sock, self.view.snapshot(True))

    async def run(self):
        with self:
            while True:
                self.pump(0)
                await asyncio.sleep(.01)
