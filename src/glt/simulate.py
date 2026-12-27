# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Run a repeating synthetic RaceBox + OBDLink wire scenario, never Bluetooth or bench IPC."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import struct
import sys
from time import monotonic_ns
from uuid import uuid4

from ._receiver_ipc import BenchView
from .receivers import Receiver, _capture_options, _PRESET
from .recording import Recorder, RecordingError
from .ui import Client, _display


_MS = 1_000_000
_SOURCES = {'gps': {'gps': 'GPS'}, 'obd': {'obd': 'OBD'}, 'both': {'gps': 'GPS', 'obd': 'OBD'}}
# Same fast/slow order as receivers._poll after PID discovery. Simulated RTT is fixed.
_POLL = tuple(pid for slow in (5, 11, 15, 17, 51, 66, 73, 92, 94) for pid in (12, 13, slow))


def _packet(ms, speed, fixed):
    # An invented bench trajectory. No UTC/date validity or real route is claimed.
    data = bytearray(88)
    data[:6] = b'\xb5\x62\xff\x01\x50\x00'
    struct.pack_into('<I', data, 6, ms)
    struct.pack_into('<4B', data, 26, 3 if fixed else 0, int(fixed), 0, 16 if fixed else 3)
    struct.pack_into('<2Ii', data, 46, 450, 800, speed)
    struct.pack_into('<HBB', data, 70, 115, 0, 126)
    struct.pack_into('<6h', data, 74, 0 if not speed else (320 if ms % 20000 < 10000 else -320),
                     120 if speed else 0, 995, 0, 0, 250 if speed else 0)
    a = b = 0
    for n in memoryview(data)[2:86]:
        a += n
        b += a
    data[86], data[87] = a & 255, b & 255
    return data


def _reply(pid, speed):
    if pid == 12:
        value = round(850 + speed * .18) * 4
    elif pid == 13:
        value = round(speed * .0036)
    else:
        value = {5: 131, 11: 165 if speed else 42, 15: 72, 17: 143 if speed else 12, 51: 101,
                 66: 14100, 73: 135 if speed else 0, 92: 144, 94: 148 if speed else 16}[pid]
    width = 4 if pid in (12, 66, 94) else 2
    return f'41{pid:02X}{value:0{width}X}\r>'.encode('ascii')


class Simulation:
    """Advance on a virtual clock independently of SDL wakeups and GPS storage limits."""

    def __init__(self, source, writer=None, rate=1):
        self.writer = writer
        self.rate, self.selected, self.failed = rate, 0, False
        self.now = -1
        self.next_ms = 0
        receivers = {key: Receiver(key, kind, self._save if writer else None)
                     for key, kind in _SOURCES[source].items()}
        self.gps, self.obd = receivers.get('gps'), receivers.get('obd')
        self.view = BenchView(list(receivers.values()), lambda: self.now * _MS, self if writer else None)

    def _save(self, sample):
        decision = self.writer.append(sample)
        if decision == 'selected' and sample.device_id == 'gps' and sample.channel == 'speed_kmh':
            self.selected += 1

    def _step(self, ms):
        phase, rx = ms % 20000, ms * _MS
        # Zero, then an 8 s ramp to 90 km/h and back. No input is distinct from zero.
        speed = max(0, round((8000 - abs(phase - 10000)) * 3.125))
        if self.gps and ms % 40 == 0:
            if 10000 <= phase < 12000 or 16000 <= phase < 18000:
                self.gps.lost(rx)
            else:
                if self.gps.sensor is None:
                    self.gps.connected(rx)
                raw = _packet(ms, speed, not 8000 <= phase < 10000)
                self.gps.feed(raw[:20], rx)
                self.gps.feed(raw[20:], rx)
        if self.obd and ms % 100 == 0:
            if 14000 <= phase < 18000:
                self.obd.lost(rx)
            else:
                if self.obd.sensor is None:
                    self.obd.connected(rx)
                pid = _POLL[self.obd.seq % len(_POLL)]
                self.obd.request(pid, max(self.obd.sensor.since_ns, rx - 10 * _MS))
                self.obd.feed(_reply(pid, speed), rx)
        if self.writer:
            self.writer.tick(rx)

    def advance(self, ms):
        if ms < self.now:
            raise ValueError('clock regression')
        while self.next_ms <= ms:
            self._step(self.next_ms)
            self.next_ms += 20
        self.now = ms
        state = self.view.snapshot(True)
        state.update(source='SIM', mode='SIM')
        if self.writer:
            state['last_committed_seq'] = self.writer.last_committed_seq
        return state


class _Screen(Client):
    def __init__(self, run, duration):
        super().__init__(None, bench=True)
        self.view.source = 'SIM'
        self.run, self.duration = run, duration
        self.start = None

    def refresh(self, request=None):
        now = monotonic_ns()
        if self.start is None:
            self.start = now
        elapsed = (now - self.start) // _MS
        self.view.update(self.run.advance(min(elapsed, self.duration - 1)), now / 1e9)
        self.next_poll = now / 1e9 + .04
        self.view.exit = elapsed >= self.duration


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--source', choices=_SOURCES, default='both')
    parser.add_argument('--seconds', type=int, default=20, help='1–600, repeats every 20 s')
    parser.add_argument('--record-dir', type=Path, help='existing private folder for a new synthetic SQLite session')
    parser.add_argument('--gps-hz', choices=tuple(map(str, _PRESET)), help='GPS storage only (default: 1)')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--fullscreen', action='store_true')
    output.add_argument('--headless', action='store_true', help='advance virtual time without sleeping or SDL')
    args = parser.parse_args(argv)
    if not 1 <= args.seconds <= 600:
        parser.error('expected 1–600 seconds')
    if args.gps_hz and (not args.record_dir or args.source == 'obd'):
        parser.error('--gps-hz requires GPS input and --record-dir')
    rate = args.gps_hz or ('OFF' if args.source == 'obd' else '1')
    rate = int(rate) if rate.isdecimal() else rate
    try:
        with ExitStack() as stack:
            writer = None
            if args.record_dir:
                writer = stack.enter_context(Recorder(
                    args.record_dir, 'sim-' + uuid4().hex, vehicle_id='virtual-car', origin='synthetic',
                    **_capture_options(_SOURCES[args.source], rate)))
            run = Simulation(args.source, writer, rate)
            duration = args.seconds * 1000
            if not args.headless:
                _display(parser, _Screen(run, duration), fullscreen=args.fullscreen)
            state = run.advance(duration - 1 if args.headless else max(0, run.now))
    except RecordingError as exc:
        print('SIM recording stopped: ' + exc.reason, file=sys.stderr)
        return 2
    print(json.dumps(dict(source='SIM', gps_received=state['gps_received'], gps_selected=run.selected,
                          obd_received=run.obd.frames if run.obd else 0,
                          session=writer.path.name if writer else None)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
