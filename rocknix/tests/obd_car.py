# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""A car behind an OBDLink MX+ (ELM327 / STN) on a clock of its own, for dm_obd._poll and dm_obd.receive."""
import io
from contextlib import redirect_stdout
from unittest.mock import patch

import dm_obd
from dm_extras import Past
from test_obd import FakeStop


# Data bytes of each PID's answer: made up. ZC33S is known for the first eight; the rest is what it might have.
GAUGES = {0x0C: '2581', 0x0B: 'C8', 0x0D: '46', 0x11: '99', 0x05: '82', 0x0F: '4A', 0x42: '3746', 0x33: '61'}
FUEL = {0x5E: '00C8', 0x10: '0BB8', 0x44: '7333', 0x06: '82', 0x07: '7A', 0x2F: '80'}
LIKELY = GAUGES | FUEL | {
    0x01: '00076500', 0x03: '0200', 0x04: '5A', 0x0E: '94', 0x13: '03', 0x15: '5A80', 0x1C: '0A', 0x1F: '0E10', 0x21: '0000',
    0x23: '0BB8', 0x2E: '33', 0x30: '14', 0x31: '03E8', 0x34: '80008000', 0x3C: '1770', 0x41: '00076500', 0x43: '0066',
    0x45: '26', 0x46: '3C', 0x47: '4D', 0x49: '40', 0x4A: '20', 0x4C: '26', 0x4D: '0000', 0x4E: '0190', 0x51: '01'}
# Every PID with a name, and some without, up to the last page.
ALL = LIKELY | {pid: '80' * length for pid, length in (
    *((pid, 1) for pid in (0x08, 0x09, 0x0A, 0x12, 0x1D, 0x1E, 0x2C, 0x2D, 0x48, 0x4B, 0x52, 0x5A, 0x5B, 0x5C, 0x5F, 0x61,
                           0x62, 0x8D, 0x8E)),
    *((pid, 2) for pid in (0x02, 0x14, *range(0x16, 0x1C), 0x22, 0x32, 0x3D, 0x3E, 0x3F, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58,
                           0x59, 0x5D, 0x63, 0x65, 0x9E, 0xA2, 0xC7)),
    *((pid, 4) for pid in (*range(0x24, 0x2C), *range(0x35, 0x3C), 0x9D, 0xA4, 0xA6)), (0x64, 5), (0x66, 5), (0x67, 3),
    (0x68, 7), (0x70, 10), (0x72, 5), (0x77, 5), (0x78, 9), (0x79, 9), (0x7F, 13), (0x83, 9), (0x8C, 17), (0x81, 41))} \
    | {0x4F: '00000000', 0x50: '00000000'}
SERVICES = {'03': ['4300'], '07': ['47010301'], '0A': ['4A00'], '0900': ['490050400000'],
            '0904': ['490401' + b'39910-99X00'.ljust(16, b'\0').hex()],
            '090A': ['490A01' + b'ECM\0-EngineControl'.ljust(20, b'\0').hex()]}


class Car:
    """`pids`: {PID: data in hex}; `others`: the same of more ECUs, which answer the same requests; `silent`: PIDs it lists and
    never answers; `most`: PIDs it takes in a request; `lost`: bitmaps that do not come; `hangs(cmd)`: no prompt at
    all; `iso`: one PID a request, slowly, four data bytes a message. `step` (s): what the radio adds. It stands still for
    the first `parked` seconds. `radio`: a random.Random for an adapter over a radio like the owner's: replies of several
    frames only without a count, then waiting for more, and times that vary and drift."""

    def __init__(self, pids=LIKELY, others=(), silent=(), most=6, lost=(), hangs=lambda cmd: False, iso=False, step=0,
                 services=SERVICES, parked=100, radio=None):
        self.ecus = [{pid: bytes.fromhex(data) for pid, data in ecu.items()} for ecu in (pids, *others)]
        self.silent, self.most, self.lost, self.hangs, self.iso, self.step = silent, most, lost, hangs, iso, step
        self.services, self.parked, self.radio, self.drift = services, parked, radio, 0.0
        self.now, self.frames, self.asked, self.notes, self.rows, self.at = 0.0, 0, [], [], [], []
        self.change = lambda cmd, reply, seconds: None  # (reply, seconds) in their place, or None.
        self.past, self.keep = Past(), True

    def __call__(self, cmd, timeout=1):
        if self.keep:
            self.asked.append((self.now, cmd))
        if self.hangs(cmd):
            self.now += timeout
            raise TimeoutError(f'No OBDLink prompt after {cmd}')
        reply, seconds = self.answer(cmd)
        reply, seconds = self.change(cmd, reply, seconds) or (reply, seconds)
        self.now += seconds
        if self.now > self.until:
            self.stop.set()
        return reply

    def messages(self, cmd):
        body = cmd.split()[0]
        if body[:2] != '01':
            return [bytes.fromhex(m) for m in self.services.get(body, ())]
        pids = list(bytes.fromhex(body)[1:])
        found = []
        for ecu in self.ecus:
            if pids[0] % 32 == 0:
                base = pids[0]
                mask = sum(1 << (base + 32 - pid) for pid in ecu if base < pid <= base + 32)
                if base not in self.lost and (mask or max(ecu) > base):
                    found.append(bytes((0x41, base)) + (mask | (max(ecu) > base + 32)).to_bytes(4))
                continue
            ecu = ecu | {0x0D: b'\0'} if 0x0D in ecu and self.now < self.parked else ecu
            have = [pid for pid in pids if pid in ecu and pid not in self.silent]
            if have and len(pids) <= (1 if self.iso else self.most):
                found.append(b'\x41' + b''.join(bytes((pid,)) + ecu[pid] for pid in have))
        return found

    def answer(self, cmd):
        """(the adapter's text, seconds)"""
        found = self.messages(cmd)
        self.frames += 1
        if not found:
            return b'NO DATA', .2 + self.step
        if cmd.endswith(' 1'):
            found = found[:1]
        counted = self.radio and cmd.endswith(' 1')
        lines, frames = [], 0
        for message in found:
            data = message.hex().upper()
            if len(message) <= 7 or self.iso:
                lines.append(' '.join(data[i:i + 2] for i in range(0, len(data), 2)))
                frames += 1
                continue
            parts = [data[:12], *(data[i:i + 14] for i in range(12, len(data), 14))][:1 if counted else None]
            lines += [f'{len(message):03X}', *(f'{i % 16:X}: {part}' for i, part in enumerate(parts))]
            frames += len(parts)
            self.frames += 1  # The adapter's flow control.
        self.frames += frames
        # As measured on the MX+: 42 ms for a frame, 50 for two. Without a count it waits for more.
        seconds = .12 if self.iso else .042 + .008 * (frames > 1) + .003 * max(0, frames - 2)
        if cmd[:2] != '01':
            seconds += .2
        if self.radio:
            self.drift = .98 * self.drift + self.radio.gauss(0, .001)
            seconds = (.05 if counted else .08) + self.drift + self.radio.gauss(0, .01) + (self.radio.random() < .01) * .1
            seconds = max(.02, seconds + (cmd[:2] != '01') * .2)
        return '\r'.join(lines).encode(), seconds + self.step

    def poll(self, seconds=60, multi=True, note=True, off=None):
        """Readings a second of each gauge."""
        self.until, self.stop = self.now + seconds, FakeStop(self.advance)
        self.out = io.StringIO()
        readings, start = {}, self.now

        def emit(row, measured):
            if self.keep:
                self.rows.append((measured, row))
                self.at.append((self.now, measured))
            if measured:
                readings[measured] = readings.get(measured, 0) + 1

        with patch.object(dm_obd, 'monotonic', lambda: self.now), redirect_stdout(self.out):
            noted = (lambda *n: self.notes.append((self.now, *n))) if note is True else note or None
            dm_obd._poll(self, emit, self.stop, multi, noted, off if callable(off) else lambda: off, self.past)
        return {name: count / (self.now - start) for name, count in readings.items()}

    def advance(self, seconds):
        self.now += seconds

    def hz(self, name, start, end):
        return sum(field == name and start <= at < end for at, field in self.at) / (end - start)

    def requests_hz(self, start, end):
        return sum(start <= at < end for at, _ in self.asked) / (end - start)

    @property
    def ways(self):
        return [line for line in self.out.getvalue().splitlines() if line.startswith('OBD extras: ')]

    def noted(self, column, since=0):
        return [values[column] for at, values, _ in self.notes if column in values and at >= since]
