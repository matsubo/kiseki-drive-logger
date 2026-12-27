# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Opt-in stopped bench. Aggregate-only unless an isolated destination is approved."""

import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import sys
import time
from uuid import uuid4

from ._receiver_bluez import Device, open_link
from ._receiver_wire import MAPS, PIDS, UNITS, OBDLink, RaceBox
from .ipc import CoreError
from .recording import Recorder, RecordingError, Sample
from .sensors import GPS, OBD, Reading


_NS = 1_000_000_000
_RETRIES = (.5, 1, 2, 4, 8)
_PRESET = {1: 'ECO', 5: 'NORMAL', 10: 'SPORT', 25: 'CIRCUIT', 'MAX': 'MAX', 'OFF': 'OFF'}


class Receiver:
    """One local, synchronous decoder per source; emit each scalar to the same writer."""

    def __init__(self, device_id, kind, emit=None):
        if kind not in ('GPS', 'OBD'):
            raise ValueError('unknown source')
        self.device_id, self.kind, self.emit = device_id, kind, emit
        self.sensor = self.decoder = None
        self._latest = {}
        self.epoch = self.seq = self.attempts = self.connections = self.valid = self.frames = 0
        self.errors = Counter()
        self.channels = Counter()
        self._lost = self._last_rx = self._min_interval = self._max_interval = None
        self._recovery = []
        self._reconnected = []
        self._first = []

    def connected(self, rx_ns):
        if self.sensor is not None:
            raise ValueError('already connected')
        self.epoch += 1
        self.connections += 1
        self.seq = 0
        self._tick = self._last_rx = None
        self._latest.clear()
        self._start = rx_ns
        self._fresh = False
        if self._lost is not None:
            self._reconnected.append((rx_ns - self._lost) / 1e6)
        if self.kind == 'GPS':
            self.decoder, self.sensor = RaceBox(), GPS(rx_ns)
        else:
            self.decoder, self.sensor = OBDLink(), OBD(rx_ns)

    def lost(self, rx_ns, *, timed_out=False):
        if self.sensor is None:
            return
        if self.kind == 'GPS':
            self.errors.update(self.decoder.errors)
        elif self.decoder.pending:
            reason = 'no_ecu' if timed_out else 'disconnected'
            self._accept(self.decoder.finish(rx_ns, reason), rx_ns)
        if self._lost is None:
            self._lost = rx_ns
        self.sensor = self.decoder = None
        self._latest.clear()

    def latest(self, channel, now):
        reading = self._latest.get(channel)
        if self.sensor and reading and 0 <= now - reading.rx_ns <= reading.max_age_ns:
            return reading.value
        return None

    def request(self, pid, request_ns):
        if self.kind != 'OBD' or self.sensor is None:
            raise ValueError('no polling source')
        return self.decoder.begin(pid, request_ns)

    def feed(self, chunk, rx_ns):
        """Feed bytes at their final-fragment receipt time. Return a completed OBD response, if any."""
        if self.sensor is None or rx_ns < (self._last_rx if self._last_rx is not None else self._start):
            raise ValueError('invalid connection or clock')
        if self.kind == 'OBD':
            frame = self.decoder.feed(chunk, rx_ns)
            if frame:
                self._accept(frame, rx_ns)
            return frame
        for frame in self.decoder.feed(chunk):
            self._accept(frame, rx_ns)

    def _gps(self, frame, rx_ns):
        fields = frame.values
        tick = fields['itow_ms']
        t_ns = rx_ns
        if self._tick is not None and tick is not None:
            step = (tick - self._tick) % 604800000
            if not step and self.sensor.fix and not frame.error:
                self.errors['duplicate'] += 1
                return False
            if step:
                t_ns = self._t_ns + step * 1000000
        if self._last_rx is not None and (t_ns < self._t_ns or abs(t_ns - rx_ns) > 3 * _NS):
            self.errors['clock_reset'] += 1
            self.epoch += 1
            self.seq = 0
            t_ns = rx_ns
        self._tick, self._t_ns, frame.t_ns = tick, t_ns, t_ns
        ok = not frame.error
        since = self.sensor.since_ns if self.sensor.fix is ok else rx_ns
        speed = fields['speed_kmh']
        self.sensor = GPS(since, ok, None if speed is None else Reading(speed, rx_ns, _NS))
        for key in ('accel_x_g', 'accel_y_g', 'accel_z_g', 'gyro_x_dps', 'gyro_y_dps', 'gyro_z_dps',
                    'satellites', 'fix', 'fix_flags', 'h_acc_m', 'pdop'):
            self._latest[key] = Reading(fields[key], rx_ns, _NS)
        return True

    def _obd(self, frame, rx_ns):
        if frame.error == 'no_ecu':
            self._latest.clear()
            self.sensor = OBD(rx_ns, False)
            return
        old = self.sensor if self.sensor.ecu_responding else OBD(rx_ns)
        values = frame.values

        def update(key, previous):
            if key not in values:
                return previous
            return None if values[key] is None else Reading(values[key], rx_ns, 2 * _NS)

        self.sensor = OBD(old.since_ns, True if not frame.error else old.ecu_responding,
                          update('speed_kmh', old.speed), update('rpm', old.rpm))
        for key, value in values.items():
            if key in ('coolant_c', 'oil_c', 'ecu_v', 'intake_c', 'baro_kpa'):
                lifetime = 10 * _NS
            elif key in ('map_kpa', 'throttle_pct', 'pedal_pct', 'fuel_lph'):
                lifetime = 2 * _NS
            else:
                continue
            if value is None:
                self._latest.pop(key, None)
            else:
                self._latest[key] = Reading(value, rx_ns, lifetime)

    def _accept(self, frame, rx_ns):
        if self.kind == 'GPS':
            if not self._gps(frame, rx_ns):
                return
            valid = frame.values['lat_deg'] is not None and frame.values['speed_kmh'] is not None
        else:
            self._obd(frame, rx_ns)
            valid = not frame.error and frame.supported is None
        if self._last_rx is not None:
            gap = rx_ns - self._last_rx
            if self._min_interval is None or gap < self._min_interval:
                self._min_interval = gap
            if self._max_interval is None or gap > self._max_interval:
                self._max_interval = gap
        self._last_rx = rx_ns
        self.frames += 1
        self.seq += 1
        if frame.error:
            self.errors[frame.error] += 1
        if valid:
            self.valid += 1
            if not self._fresh:
                self._fresh = True
                self._first.append((rx_ns - self._start) / 1e6)
                if self._lost is not None:
                    self._recovery.append((rx_ns - self._lost) / 1e6)
                    self._lost = None
        for key, value in frame.values.items():
            if value is not None:
                self.channels[key] += 1
            if self.emit is not None:
                self.emit(Sample(self.device_id, self.epoch, self.seq, frame.t_ns, rx_ns, key,
                                 UNITS[key], value, frame.missing.get(key, 'valid'), frame.utc_ns))

    def summary(self, elapsed_ns):
        errors = self.errors.copy()
        if isinstance(self.decoder, RaceBox):
            errors.update(self.decoder.errors)
        return {'kind': self.kind, 'attempts': self.attempts, 'connections': self.connections,
                'frames': self.frames, 'valid': self.valid, 'errors': dict(errors),
                'first_valid_ms': self._first, 'reconnect_ms': self._reconnected, 'recovery_ms': self._recovery,
                'interval_ms': [None if n is None else n / 1e6 for n in (self._min_interval, self._max_interval)],
                'hz': {key: round(n * _NS / elapsed_ns, 3) for key, n in self.channels.items()} if elapsed_ns else {}}


async def _gps(sock, source, now):
    loop = asyncio.get_running_loop()
    while True:
        before = source.frames
        async with asyncio.timeout(3):
            while source.frames == before:
                data = await loop.sock_recv(sock, 1024)
                if not data:
                    raise ConnectionError('closed')
                source.feed(data, now())


async def _poll(sock, source, now):
    loop = asyncio.get_running_loop()

    async def query(pid):
        async with asyncio.timeout(3):
            await loop.sock_sendall(sock, source.request(pid, now()))
            while True:
                data = await loop.sock_recv(sock, 1024)
                if not data:
                    raise ConnectionError('closed')
                frame = source.feed(data, now())
                if frame:
                    break
        await asyncio.sleep(.1)
        return frame

    while True:
        supported = set()
        for base in MAPS:
            if base and base not in supported:
                break
            ack = await query(base)
            if ack.supported is None:
                break
            supported.update(ack.supported)
        # Never combine duplicate wideband encodings or poll data outside the bitmap.
        chosen = {}
        for pid, (name, *_) in PIDS.items():
            if pid in supported:
                chosen.setdefault(name, pid)
        if chosen:
            break
        await asyncio.sleep(1)
    fast = [pid for pid in (12, 13) if pid in supported]
    slow = [pid for pid in chosen.values() if pid not in fast]
    while fast or slow:
        batch = fast.copy()
        if slow:
            batch.append(slow[0])
            slow.append(slow.pop(0))
        for pid in batch:
            frame = await query(pid)
            if frame.error == 'unsupported':
                (fast if pid in fast else slow).remove(pid)
            elif frame.error:
                await asyncio.sleep(1)
    raise ConnectionError('no supported channels')


async def receive(device, source, now):
    """A failure in one link never cancels the others. Cancellation is an explicit stop."""
    if source.kind != device.kind or source.device_id != device.id:
        raise ValueError('mismatched receiver')
    for delay in (0, *_RETRIES):
        if delay:
            await asyncio.sleep(delay)
        source.attempts += 1
        try:
            async with open_link(device) as sock:
                source.connected(now())
                try:
                    driver = _gps if device.kind == 'GPS' else _poll
                    await driver(sock, source, now)
                except OSError as exc:
                    source.lost(now(), timed_out=isinstance(exc, TimeoutError))
                    raise
        except PermissionError:
            source.errors['unapproved'] += 1
            return
        except TimeoutError:
            source.errors['timeout'] += 1
        except OSError:
            source.errors['connection'] += 1
        else:
            return
        finally:
            # End-of-run cancellation drops incomplete data, not a fabricated no-ECU reading.
            if source.sensor is not None:
                if source.kind == 'GPS':
                    source.errors.update(source.decoder.errors)
                source.sensor = source.decoder = None


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError('duplicate keys')
    return result


def _allowlist(stack, path):
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError('expected absolute private file')
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    file = stack.enter_context(os.fdopen(fd, 'rb'))
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077
            or info.st_uid != os.geteuid() or not 0 < info.st_size <= 16384):
        raise ValueError('private allowlist required')
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    config = json.loads(file.read(16385), object_pairs_hook=_unique)
    if not isinstance(config, dict) or config.keys() - {'devices', 'storage'}:
        raise ValueError('unexpected configuration')
    entries = config.get('devices')
    if not isinstance(entries, list) or not 1 <= len(entries) <= 32:
        raise ValueError('invalid device count')
    devices = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('invalid device')
        kind = entry.get('kind')
        keys = {'id', 'kind', 'address'}
        if kind == 'OBD':
            keys.add('channel')
            channel = entry.get('channel')
            if type(channel) is not int or not 1 <= channel <= 30:
                raise ValueError('invalid RFCOMM channel')
        if (kind not in ('GPS', 'OBD') or entry.keys() != keys
                or not isinstance(entry['id'], str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', entry['id'])
                or not isinstance(entry['address'], str) or not re.fullmatch('(?:[0-9A-F]{2}:){5}[0-9A-F]{2}', entry['address'])
                or any(d.id == entry['id'] or d.address == entry['address'] or d.kind == kind == 'OBD' for d in devices)):
            raise ValueError('unapproved configuration')
        devices.append(Device(**entry))
    return devices, config.get('storage')


def _capture_options(kinds, rate):
    # The GPS limit must not thin ECU responses, including the low-rate STREET defaults.
    rates = {(device, channel): 'MAX' for device, kind in kinds.items() if kind == 'OBD'
             for channel in ('rpm', 'coolant_c', 'intake_c', 'oil_c')}
    return dict(devices=kinds, setup_revision=1, rates=rates, preset=_PRESET[rate])


class _Capture:
    """Stop only the writer on removal/I/O failure. Never reopen it during this run."""

    def __init__(self, stack, storage, devices, rate='MAX'):
        from ._receiver_storage import approved_directory

        self._files = stack.enter_context(ExitStack())
        directory, identity, self._check = self._files.enter_context(approved_directory(storage))
        kinds = {device.id: device.kind for device in devices}
        self.rate, self.selected = rate, 0
        self._gps = {key for key, kind in kinds.items() if kind == 'GPS'}
        self._writer = self._files.enter_context(Recorder(
            directory, uuid4().hex, origin='bench', root_identity=identity,
            vehicle_id='unknown', **_capture_options(kinds, rate)))
        self.failed = False
        self._next_check = _NS

    def _stop(self, exc):
        self.failed = True
        self._files.__exit__(type(exc), exc, exc.__traceback__)

    def append(self, sample):
        if not self.failed:
            try:
                decision = self._writer.append(sample)
                if decision == 'selected' and sample.channel == 'speed_kmh' and sample.device_id in self._gps:
                    self.selected += 1
            except RecordingError as exc:
                self._stop(exc)

    def tick(self, rx_ns):
        if self.failed:
            return
        try:
            if rx_ns >= self._next_check:
                self._check()
                self._next_check = rx_ns + _NS
            self._writer.tick(rx_ns)
        except (ValueError, OSError, RecordingError) as exc:
            self._stop(exc)


async def _run(devices, sources, seconds, writer, sock=None, parent_fd=None, station_fd=None):
    start = time.monotonic_ns()

    def now():
        return time.monotonic_ns() - start

    loop = asyncio.get_running_loop()
    owner = asyncio.current_task()

    parents = [fd for fd in (parent_fd, station_fd) if fd is not None]
    if parents and select.select(parents, [], [], 0)[0]:
        raise asyncio.CancelledError
    tasks = []
    try:
        for fd in parents:
            loop.add_reader(fd, owner.cancel)
        if sock is not None:
            from ._receiver_ipc import BenchView, Publisher
            view = BenchView(sources, now, writer)
            if station_fd is not None:
                token = view.revision.encode('ascii')
                if os.write(station_fd, token) != len(token):
                    raise ConnectionError('station handshake')
            tasks.append(asyncio.create_task(Publisher(sock, view).run()))
        tasks.extend(asyncio.create_task(receive(d, s, now)) for d, s in zip(devices, sources))
        while tasks and now() < seconds * _NS:
            done, tasks = await asyncio.wait(tasks, timeout=min(.25, max(0, seconds - now() / _NS)),
                                             return_when=asyncio.FIRST_COMPLETED)
            if done:
                await asyncio.gather(*done)
            if writer:
                writer.tick(now())
    finally:
        for fd in parents:
            loop.remove_reader(fd)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    return now()


def _supervise(run):
    """Only the supervisor can unlink the tmpfs listener. Never relax Landlock for cleanup."""
    read_fd, write_fd = os.pipe()
    parent = os.getpid()
    pid = os.fork()
    if not pid:
        os.close(write_fd)
        code = 2
        try:
            if os.getppid() == parent:
                code = run(read_fd)
        finally:
            os._exit(code)  # Do not unwind the inherited listener context.
    os.close(read_fd)
    with os.fdopen(write_fd, 'wb', buffering=0) as lifetime, ExitStack() as signals:
        def stop(*_):
            lifetime.close()

        for sig in (signal.SIGINT, signal.SIGTERM):
            signals.callback(signal.signal, sig, signal.signal(sig, stop))
        _, status_code = os.waitpid(pid, 0)
        return os.WEXITSTATUS(status_code) if os.WIFEXITED(status_code) else 2


def _execute(args, devices, storage, sock, parent_fd=None, station_fd=None):
    try:
        with ExitStack() as stack:
            parents = [fd for fd in (parent_fd, station_fd) if fd is not None]
            if parents and select.select(parents, [], [], 0)[0]:
                return 130
            rate = args.gps_hz or 'MAX'
            if rate.isdecimal():
                rate = int(rate)
            writer = _Capture(stack, storage, devices, rate) if args.record else None
            sources = [Receiver(d.id, d.kind, writer.append if writer else None) for d in devices]
            try:
                elapsed = asyncio.run(_run(devices, sources, args.seconds, writer, sock, parent_fd, station_fd))
            except (KeyboardInterrupt, asyncio.CancelledError):
                return 130
        print(json.dumps({'sources': [s.summary(elapsed) for s in sources]}), flush=True)
        if writer and writer.failed:
            return 2
        return 0 if all(s.valid for s in sources) else 1
    except (ValueError, OSError, RuntimeError, ImportError, RecordingError, CoreError):
        return 2


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('invalid arguments')


def _parser(*, station=False):
    parser = _Parser(prog='python -m glt.station' if station else 'python -m glt.receivers', allow_abbrev=False)
    parser.add_argument('--stopped', required=True, action='store_true')
    parser.add_argument('--allowlist', required=True, type=Path)
    parser.add_argument('--seconds', required=True, type=int)
    parser.add_argument('--record', action='store_true')
    parser.add_argument('--runtime', type=Path, required=station,
                        help='dedicated private tmpfs directory for read-only native IPC')
    parser.add_argument('--gps-hz', choices=tuple(map(str, _PRESET)), help='GPS recording only')
    return parser


def main(argv=None, *, station_fd=None):
    try:
        args = _parser(station=station_fd is not None).parse_args(argv)
        if not 1 <= args.seconds <= 600 or (args.gps_hz and not args.record):
            raise ValueError('invalid duration or rate')
        with ExitStack() as stack:
            devices, storage = _allowlist(stack, args.allowlist)
            sock = None
            if args.runtime:
                from ._receiver_ipc import listener
                sock = stack.enter_context(listener(args.runtime))
            if args.record and sock:
                result = _supervise(lambda fd: _execute(args, devices, storage, sock, fd, station_fd))
            else:
                if sock:
                    previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
                    stack.callback(signal.signal, signal.SIGTERM, previous)
                result = _execute(args, devices, storage, sock, station_fd=station_fd)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, RuntimeError, ImportError, RecordingError, CoreError):
        result = 2
    if result == 2:
        print('Bench unavailable: check approval, Linux adapter, runtime and isolated storage.', file=sys.stderr)
    return result


if __name__ == '__main__':
    raise SystemExit(main())
