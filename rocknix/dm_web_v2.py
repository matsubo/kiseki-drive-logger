# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""kiseki.recording/2 (glt.device-recording/2 before): every row and channel of one closed recording, as gzip JSON of integer deltas.

Same clocks, sequence numbers and origin as v1, so a run received thinned (v1) can be replaced by
this full-rate one. A value is an integer × 10^-k: v1's decimal for the same cell (the float's
repr), rounded half-even where it needs more than nine decimals.

Memory: one pass over each CSV into integer columns (8 bytes a value, about 26 MB for two hours at
25 Hz). The JSON text is produced and compressed in chunks; only the compressed body is kept.

The app calls encode(): the work runs in its own process at nice 10, so the recorder, Bluetooth and
drawing threads never wait for the GIL behind it. The result comes back through a pipe (in memory,
about 12 MB at the Web's limit of 6,000,000 values), never through the recording card.
"""
from array import array
from bisect import bisect_left
import csv
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import sys
import threading
import time
import zlib

import dm_pids
from dm_web_recording import _OBD, _PRIMARY, Range, _held, _pid, _rows, _stamp, closed_recording, gps_rows, obd_rows


# What a receipt on the card says, whichever name was sent: earlier versions of the app read it.
SCHEMA = 'glt.device-recording/2'
# What a Web that lists it is sent instead.
NAME = 'kiseki.recording/2'
PARTS_SCHEMA = 'kiseki.parts/1'
MAX_REQUEST_BYTES = 8 * 1024**2
MAX_DECODED_BYTES = 64 * 1024**2
MAX_PARTS = 64
NULL = -2**63
_PLACES = 9
_ROUND = Decimal(1).scaleb(-_PLACES)
_POW = tuple(10**i for i in range(_PLACES + 1))
# `scale` by decimals, as written in the contract's table (literals: no reliance on pow being exact).
_SCALES = (1, 0.1, 0.01, 0.001, 0.0001, 1e-05, 1e-06, 1e-07, 1e-08, 1e-09)
_LIMIT = 9 * 10**9  # Any recorded quantity is far below; keeps value × 10^9 inside 64 bits.
# Room for the outer fields (operator, consent, session_id, replace, accepts, part numbers).
_ENVELOPE = 1024
_CHUNK = 8192
# (CSV column, channel, unit) of the receiver; the position columns only when included.
_GPS = ((2, 'fix', 'D'), (3, 'satellites', 'count'), (7, 'speed_kmh', 'km/h'))
_GPS_POSITION = ((4, 'lat_deg', 'deg'), (5, 'lon_deg', 'deg'), (6, 'alt_msl_m', 'm'), (8, 'heading_deg', 'deg'),
                 (9, 'hacc_m', 'm'), (10, 'pdop', '1'))
_IMU = ((11, 'lon_g', 'g'), (12, 'lat_g', 'g'), (13, 'vert_g', 'g'), (14, 'roll_dps', 'deg/s'),
        (15, 'pitch_dps', 'deg/s'), (16, 'yaw_dps', 'deg/s'))
_OBD_UNITS = {'rpm': 'rpm', 'speed_kmh': 'km/h', 'coolant_c': '°C', 'oil_c': '°C', 'baro_kpa': 'kPa',
              'map_kpa': 'kPa', 'intake_c': '°C', 'throttle_pct': '%', 'voltage_v': 'V'}
# What the car gave besides the gauges' values, noted beside the run: `.car.csv`, up to 0.8.3 `.fuel.csv`. `more` (below)
# names what of it the Web takes: channels of dm_pids.UNITS, RAW_PIDS (also what the app has no name for, as its bytes),
# and CAR (what is no number: trouble codes, readiness, calibrations).
BESIDE = '.car.csv', '.fuel.csv'
RAW_PIDS, CAR = 'raw_pids', 'kiseki.car/1'
_CODES = {'dtc_stored': 'stored', 'dtc_pending': 'pending', 'dtc_permanent': 'permanent'}
_READINESS = {'monitors': '01', 'monitors_cycle': '41'}
_CAR_ENTRIES = 256  # Of a kind, as the Web takes them.
_FIX = {'NO FIX': 0, '2D': 2, '3D': 3}
_NONNEGATIVE = frozenset(('speed_kmh', 'rpm', 'hacc_m', 'pdop', 'map_kpa', 'baro_kpa'))
# Parsed cell texts kept per column (see _Column), each at most _SEEN_TEXT characters (a recorded
# value is under 25): a few hundred kB a column at most, whatever the file holds.
_SEEN, _SEEN_TEXT = 4096, 64
_MODES = frozenset(('street', 'circuit', 'touge', 'drag'))
TOO_LONG = '長すぎて詳細では送れません'


class TooLong(ValueError):
    """More values than the Web takes in one recording (max_values): never thinned to fit, kept unsent.

    hours: how long a recording like this one (its values a second) may be, when known: said, to a tenth.
    """

    def __init__(self, hours=None):
        self.hours = hours
        super().__init__(TOO_LONG if hours is None else f'{TOO_LONG}（約 {math.floor(hours * 10) / 10:.1f} 時間まで）')


class _Column:
    """One channel's values, × 10^9 until the column's decimals are known.

    A cell's text is parsed once while it recurs: G, rates, accuracy and speed repeat a few thousand
    texts over a run (the parse was most of the encoding time). At most _SEEN short texts are kept.
    """
    __slots__ = ('name', 'unit', 'data', 'places', 'integer', 'bytes', 'seen')

    def __init__(self, name, unit):
        self.name, self.unit = name, unit
        self.data = array('q')
        self.places = 0
        self.bytes = unit.startswith('bytes/')  # A PID without a name: up to six bytes as one number.
        self.integer = self.bytes or name in ('fix', 'satellites')
        self.seen = {}

    def add(self, text):
        parsed = self.seen.get(text)
        if parsed is None:
            if not text:
                parsed = NULL, 0
            elif self.integer:
                parsed = int(text) if self.bytes else _FIX[text] if self.name == 'fix' else _count(text), 0
            else:
                parsed = _fixed(self.name, text)
            if len(text) <= _SEEN_TEXT:
                if len(self.seen) >= _SEEN:
                    self.seen.clear()
                self.seen[text] = parsed
        value, places = parsed
        self.data.append(value)
        if places > self.places:
            self.places = places

    @property
    def divisor(self):
        return 1 if self.integer else _POW[_PLACES - self.places]

    @property
    def scale(self):
        return 1 if self.integer else _SCALES[self.places]


def _count(text):
    number = float(text)
    if not (0 <= number <= 999 and number.is_integer()):
        raise ValueError('Invalid measurement')
    return int(number)


def _fixed(name, text):
    """(value × 10^9, decimals) of the decimal v1 sends for this cell: repr(float(text))."""
    number = float(text)
    if (not -_LIMIT < number < _LIMIT or (name in _NONNEGATIVE and number < 0)
            or (name == 'lat_deg' and not -90 <= number <= 90)
            or (name == 'lon_deg' and not -180 <= number < 180)
            or (name == 'heading_deg' and not 0 <= number < 360)):
        raise ValueError('Invalid measurement')
    text = repr(number)
    if 'e' not in text:
        whole, _, fraction = text.partition('.')
        if fraction == '0':
            return int(whole) * _POW[_PLACES], 0
        places = len(fraction)
        if places <= _PLACES:
            return int(whole + fraction) * _POW[_PLACES - places], places
    exact = Decimal(text)
    return int(exact.quantize(_ROUND, ROUND_HALF_EVEN).scaleb(_PLACES)), min(_PLACES, max(0, -exact.as_tuple().exponent))


class _Clock:
    __slots__ = ('device', 't', 'rx', 'utc')

    def __init__(self, device, utc):
        self.device = device
        self.t, self.rx = array('q'), array('q')
        self.utc = array('q') if utc else None


@dataclass
class _Data:
    gps: _Clock | None
    gps_columns: list
    imu_columns: list
    obd: dict  # channel -> (_Clock, _Column)


def _check_clock(t, rx, last):
    if not 0 <= t < 2**53 or not 0 <= rx < 2**53:
        raise ValueError('Invalid relative clock')
    if t < last:
        raise ValueError('Regressed measurement time')


# Encoding progress for the screen: reading the CSVs is about this much of the time, serializing and
# compressing the rest (measured on a 104,000-row run).
_READING = .7
# Rows between progress reports while reading.
_EVERY = 4096


class _Meter:
    """Values serialized so far, reported as encoding progress after the reading."""
    __slots__ = ('report', 'total', 'done')

    def __init__(self, report, total):
        self.report, self.total, self.done = report, max(1, total), 0

    def __call__(self, values):
        self.done += values
        self.report(_READING + (1 - _READING) * min(1, self.done / self.total))


def _read(primary, obd, position, utc, stop, report=None):
    """report(fraction): how much of the files is read, by bytes (0 to _READING)."""
    size = os.fstat(primary.fileno()).st_size + (os.fstat(obd.fileno()).st_size if obd is not None else 0)

    def read(file, before=0):
        if report is not None:
            report(_READING * (before + file.buffer.tell()) / max(1, size))

    first = next(_rows(primary, _PRIMARY, stop), None)
    first_obd = next(_rows(obd, _OBD, stop), None) if obd is not None else None
    starts = [_stamp(row[0]) for row in (first, first_obd) if row is not None]
    if not starts:
        raise ValueError('No measurements')
    base = min(starts)
    gps = None
    fields = _GPS + _GPS_POSITION if position else _GPS
    gps_columns = [(i, _Column(name, unit)) for i, name, unit in fields]
    imu_columns = [(i, _Column(name, unit)) for i, name, unit in _IMU]
    if first is not None:
        gps = _Clock('gps-1', utc)
        last = 0
        adds = [(i, column.add) for i, column in gps_columns + imu_columns]
        for rx, t, row in gps_rows(primary, stop):
            rx, t = rx - base, t - base
            _check_clock(t, rx, last)
            last = t
            gps.t.append(t)
            gps.rx.append(rx)
            if utc:
                gps.utc.append(_stamp(row[17]) if row[17] else NULL)
            for i, add in adds:
                add(row[i])
            if not len(gps.t) % _EVERY:
                read(primary)
    channels = {}
    if obd is not None:
        before, count = os.fstat(primary.fileno()).st_size, 0
        for t, row in obd_rows(obd, stop):
            count += 1
            if not count % _EVERY:
                read(obd, before)
            name = _OBD[_pid(row)]
            if name not in channels:
                channels[name] = _Clock('obd-1', False), _Column(name, _OBD_UNITS[name])
            clock, column = channels[name]
            t -= base
            _check_clock(t, t, clock.t[-1] if clock.t else 0)
            clock.t.append(t)
            column.add(row[_OBD.index(name)])
    if gps is None and not channels:
        raise ValueError('No measurements')
    return base, _Data(gps, [c for _, c in gps_columns], [c for _, c in imu_columns],
                       {name: channels[name] for name in _OBD if name in channels})


def _beside(path, base, wanted, stop):
    """({channel: (_Clock, _Column)}, the CAR document or None) of what is `wanted` of the readings beside the run, on its
    clock. The run never fails or waits for them: any doubt about the file, none."""
    channels, texts, columns, units = {}, {}, [], dm_pids.UNITS
    nameless = RAW_PIDS in wanted
    known = {f'01{pid:02X}' for pid in dm_pids.PARTS}  # Tokens of `raw` whose values have columns.

    def add(name, unit, t, cell):
        if name not in channels:
            channels[name] = _Clock('obd-1', False), _Column(name, unit)
        clock, column = channels[name]
        _check_clock(t, t, clock.t[-1] if clock.t else 0)
        column.add(cell)
        clock.t.append(t)

    try:
        with _open_beside(path) as source:
            reader = csv.reader(source, strict=True)
            header = next(reader)
            if header[0] != 'received_utc':
                return {}, None
            columns = [(i, name, units[name]) for i, name in enumerate(header) if name in wanted and name in units]
            kept = [(i, name) for i, name in enumerate(header) if name in dm_pids.TEXTS] if CAR in wanted else []
            raw = header.index('raw') if nameless and 'raw' in header else None
            short = 'raw' in header  # Its rows leave out the blank cells at the end; those of `.fuel.csv` never.
            before = 0
            for row in reader:
                if stop.is_set():
                    break
                width = len(row)
                if width != len(header) and not (short and 1 < width < len(header)):
                    return {}, None
                stamp = _held(before, _stamp(row[0]))  # Up to 0.8.4 the first may lie just behind the second.
                if stamp < before:
                    raise ValueError('Regressed time')
                before, t = stamp, stamp - base
                for i, name in kept:
                    if i >= width:
                        break
                    if row[i] and (name not in texts or texts[name][-1][1] != row[i]):
                        texts.setdefault(name, []).append((max(0, t), row[i]))
                if t < 0:
                    continue  # Before the run's first sample.
                for i, name, unit in columns:
                    if i >= width:
                        break
                    if row[i]:
                        add(name, unit, t, row[i])
                if raw is not None:
                    for token in row[raw].split():
                        if token[:4] not in known:
                            for (name, unit), number in dm_pids.undecoded(token).items():
                                add(name, unit, t, str(number))
    except (OSError, ValueError, OverflowError, IndexError, csv.Error, StopIteration):
        return {}, None
    if stop.is_set():
        raise InterruptedError
    return {name: channels[name] for name in sorted(channels)}, _car(texts)


def _open_beside(path):
    for suffix in BESIDE:
        with suppress(FileNotFoundError):
            return open(path.with_suffix(suffix), encoding='ascii', newline='',
                        opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK))
    raise FileNotFoundError


def _car(texts):
    """The CAR document: which PIDs the car has, its trouble codes, readiness and programs, when each was read or changed.
    Which ECU said it is not noted."""
    listed = {pid for _, text in texts.get(dm_pids.SUPPORTED, ()) for pid in text.split() if re.fullmatch('[0-9A-F]{2}', pid)}
    codes = [{'t_ns': t, 'status': status, 'ecu': None, 'codes': [] if text == 'none' else text.split()}
             for name, status in _CODES.items() for t, text in texts.get(name, ())]
    readiness = [{'t_ns': t, 'pid': pid, 'ecu': None, 'bytes': text}
                 for name, pid in _READINESS.items() for t, text in texts.get(name, ())]
    programs, names = ([text.split() for _, text in texts.get(name, ()) if text != 'none']
                       for name in ('calibration_ids', 'ecu_names'))
    car = {'supported': sorted(listed),
           'codes': sorted(codes, key=lambda entry: entry['t_ns'])[:_CAR_ENTRIES],
           'readiness': sorted(readiness, key=lambda entry: entry['t_ns'])[:_CAR_ENTRIES],
           'ids': [{'ecu': None, 'calibration_ids': programs[-1] if programs else [], 'cvns': [],
                    'name': ' '.join(names[-1]) if names else None}] if programs or names else []}
    car = {key: value for key, value in car.items() if value}
    return car | {'schema': CAR} if car else None


def _hints(path, base, position):
    """Mode changes the recorder noted (`.mode.csv`), on the recording clock. Optional: any doubt, none.

    The course says where the run was: only with location.
    """
    try:
        with open(path.with_suffix('.mode.csv'), encoding='ascii', newline='') as source:
            reader = csv.reader(source, strict=True)
            if next(reader, None) != ['received_utc', 'mode', 'course']:
                return None
            modes, course = [], None
            for stamp, mode, route in reader:
                if mode not in _MODES or len(route) > 48 or (route and not route.replace('-', '').isalnum()):
                    return None
                if not modes or modes[-1][0] != mode:
                    modes.append([mode, max(0, _stamp(stamp) - base)])
                course = course or route or None
    except (OSError, ValueError, csv.Error, UnicodeDecodeError):
        return None
    if not modes or len(modes) > 1000:
        return None
    hints = {'mode': modes}
    if course and position:
        hints['course'] = {'id': course}
    return hints


def _numbers(data, start, stop, divisor=1, meter=None):
    """The JSON array of one column's slice: the first value, then differences; empty is null."""
    yield '['
    previous = 0
    for low in range(start, stop, _CHUNK):
        if meter is not None:
            meter(min(stop, low + _CHUNK) - low)
        out = []
        append = out.append
        for value in data[low:min(stop, low + _CHUNK)]:
            if value == NULL:
                append('null')
            else:
                if divisor != 1:
                    value //= divisor
                append(str(value - previous))
                previous = value
        if low != start:
            yield ','
        yield ','.join(out)
    yield ']'


def _column(column, start, stop, meter):
    yield '{"scale":' + json.dumps(column.scale) + ',"unit":' + json.dumps(column.unit, ensure_ascii=False) + ',"v":'
    yield from _numbers(column.data, start, stop, column.divisor, meter)
    yield '}'


def _columns(columns, start, stop, meter):
    yield '{'
    for i, column in enumerate(sorted(columns, key=lambda c: c.name)):
        yield (',' if i else '') + json.dumps(column.name) + ':'
        yield from _column(column, start, stop, meter)
    yield '}'


def _clock(clock, start, stop, meter, column=None):
    """The clock keys in canonical order; an OBD stream's scale sorts between rx_ns and seq0."""
    yield ',"epoch":0,"gps_utc_ns":'
    if clock.utc is None:
        yield 'null'
    else:
        yield from _numbers(clock.utc, start, stop, meter=meter)
    yield ',"rx_ns":'
    if column is None:
        yield from _numbers(clock.rx, start, stop, meter=meter)
    else:
        yield 'null,"scale":' + json.dumps(column.scale)  # OBD: received when measured.
    yield f',"seq0":{start + 1},"t_ns":'
    yield from _numbers(clock.t, start, stop, meter=meter)


def _session(data, envelope, cut, meter=None):
    """Canonical JSON (sorted keys, compact) of the session, or of one part: GPS rows [g0, g1) and
    each OBD channel's rows inside the same time span. meter(values): each slice serialized."""
    yield envelope[:-1] + ',"streams":['
    first = True
    gps = data.gps
    g0, g1 = cut['gps-1'] if gps is not None else (0, 0)
    if g1 > g0:
        yield '{"columns":'
        yield from _columns(data.gps_columns, g0, g1, meter)
        yield ',"device":"gps-1"'
        yield from _clock(gps, g0, g1, meter)
        yield '},{"columns":'
        yield from _columns(data.imu_columns, g0, g1, meter)
        yield ',"device":"imu-1","epoch":0,"frame_of":"gps-1"}'
        first = False
    for name, (clock, column) in data.obd.items():
        o0, o1 = cut[name]
        if o1 <= o0:
            continue  # No reading of this channel in this part.
        yield ('' if first else ',') + '{"channel":' + json.dumps(name) + ',"device":"obd-1"'
        first = False
        yield from _clock(clock, o0, o1, meter, column)
        yield ',"unit":' + json.dumps(column.unit, ensure_ascii=False) + ',"v":'
        yield from _numbers(column.data, o0, o1, column.divisor, meter)
        yield '}'
    yield ']}'


def _cuts(data, count):
    """count time-ordered spans covering every row once: GPS rows split evenly, OBD by the same times."""
    gps = data.gps
    if gps is not None and len(gps.t) >= count:
        times = [gps.t[len(gps.t) * j // count] for j in range(1, count)]
    else:
        every = [c.t for c, _ in data.obd.values()] + ([gps.t] if gps is not None else [])
        low, high = min(t[0] for t in every), max(t[-1] for t in every)
        times = [low + (high - low) * j // count for j in range(1, count)]
    streams = {name: clock.t for name, (clock, _) in data.obd.items()}
    if gps is not None:
        streams['gps-1'] = gps.t
    cuts = []
    for j in range(count):
        cut = {}
        for name, t in streams.items():
            start = 0 if j == 0 else bisect_left(t, times[j - 1])
            stop = len(t) if j == count - 1 else bisect_left(t, times[j])
            cut[name] = start, stop
        cuts.append(cut)
    return cuts


def _deflate(prefix, chunks, stop, digest=None):
    """Raw deflate of prefix + chunks ending on a byte boundary (no final block), its CRC-32 and length."""
    deflater = zlib.compressobj(6, zlib.DEFLATED, -15)
    out = [deflater.compress(prefix)]
    crc, size = zlib.crc32(prefix), len(prefix)
    for text in chunks:
        if stop.is_set():
            raise InterruptedError
        chunk = text.encode()
        crc = zlib.crc32(chunk, crc)
        size += len(chunk)
        if digest is not None:
            digest.update(chunk)
        out.append(deflater.compress(chunk))
    out.append(deflater.flush(zlib.Z_FULL_FLUSH))
    return b''.join(out), crc, size


_GZIP = b'\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff'


@dataclass
class Prepared:
    """A v2 recording ready to send: one request, or `count` parts (kiseki.parts/1)."""
    session_id: str
    include: dict
    ranges: list
    rows: int
    utc_count: int
    pieces: list  # (raw deflate of '{"session":…' or '{"part":…', CRC-32, length) per request
    sha256: str | None
    decoded: int  # JSON bytes of the whole session
    hints: dict | None = None  # As sent: shown on the review screens.
    more: list = field(default_factory=list)  # The channels in it from beside the run.
    niceness: int = 0  # Of the process that encoded it,
    dumpable: int | None = None  # and whether it could be dumped (Linux).

    schema = SCHEMA
    stride = 1

    @property
    def parts(self):
        return self.sha256 is not None

    @property
    def count(self):
        return len(self.pieces)

    @property
    def size(self):
        return sum(len(piece[0]) for piece in self.pieces) + len(_GZIP) + 8

    def body(self, index, fields):
        """The gzip request body: piece `index` closed with the outer fields (one gzip member)."""
        piece, crc, size = self.pieces[index]
        tail = json.dumps(fields, separators=(',', ':'), allow_nan=False).encode()
        tail = b',' + tail[1:] if fields else b'}'
        deflater = zlib.compressobj(6, zlib.DEFLATED, -15)
        end = deflater.compress(tail) + deflater.flush()
        crc, size = zlib.crc32(tail, crc), size + len(tail)
        return b''.join((_GZIP, piece, end, struct.pack('<II', crc, size & 0xffffffff)))


def _span(data):
    """ns from the first measurement to the last, GPS and OBD."""
    clocks = ([data.gps.t] if data.gps is not None else []) + [clock.t for clock, _ in data.obd.values()]
    return max(t[-1] for t in clocks) - min(t[0] for t in clocks)


def _values(data):
    rows = len(data.gps.t) if data.gps is not None else 0
    return rows * (len(data.gps_columns) + len(data.imu_columns)) + sum(len(c.t) for c, _ in data.obd.values())


def _ranges(data):
    ranges = []

    def add(device, clock, column):
        values = column.data
        ranges.append(Range(device, column.name, column.unit, clock.t[0], clock.t[-1], len(values),
                            values.count(NULL)))

    if data.gps is not None:
        for column in data.gps_columns:
            add('gps-1', data.gps, column)
        for column in data.imu_columns:
            add('imu-1', data.gps, column)
    for clock, column in data.obd.values():
        add('obd-1', clock, column)
    return ranges


def prepare_v2(directory, path, position, utc, stop, *, max_request_bytes=MAX_REQUEST_BYTES,
               max_decoded_bytes=MAX_DECODED_BYTES, max_values=None, more=(), schema=SCHEMA, progress=None):
    """max_values: the Web's limit on values in one recording (as it counts: every channel's rows).
    more: what the Web takes of what is beside the run (see BESIDE); its values are left out where the run would not
    fit with them.

    progress(fraction): how far the encoding is, 0 to 1, as it goes (often: the caller paces it).
    """
    if type(position) is not bool or type(utc) is not bool:
        raise ValueError('Choose location and date explicitly')
    with closed_recording(directory, path) as (primary, obd, session_id):
        base, data = _read(primary, obd, position, utc, stop, progress)
    values = _values(data)
    others, car = _beside(path, base, more, stop) if more else ({}, None)
    extra = sum(len(clock.t) for clock, _ in others.values())
    if max_values is None or values + extra <= max_values:
        data.obd |= others
        values += extra
    else:
        others = {}

    def meter():
        if progress is None:
            return None
        gps = data.gps
        clocks = (len(gps.t) * (3 if gps.utc is not None else 2) if gps is not None else 0)
        return _Meter(progress, values + clocks + sum(len(clock.t) for clock, _ in data.obd.values()))

    if max_values is not None and values > max_values:
        raise TooLong(max_values / values * _span(data) / 3.6e12)
    session = {'include': {'position': position, 'utc': utc}, 'origin': 'measured', 'schema': schema,
               'state': 'closed'}
    if car:
        session['car'] = car
    hints = _hints(path, base, position)
    if hints:
        session['hints'] = hints
    envelope = json.dumps(session, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    whole = _cuts(data, 1)[0]
    piece = _deflate(b'{"session":', _session(data, envelope, whole, meter()), stop)
    decoded = piece[2] - len(b'{"session":')
    gps = data.gps
    rows = len(gps.t) if gps is not None else 0
    utc_count = len(gps.utc) - gps.utc.count(NULL) if gps is not None and gps.utc is not None else 0
    common = dict(session_id=session_id, include=session['include'], ranges=_ranges(data), rows=rows,
                  utc_count=utc_count, decoded=decoded, hints=hints, more=[*others])
    budget = max_request_bytes - _ENVELOPE
    # The Web also bounds the inflated body (max_decoded_bytes): split by that too, with a 1/16 margin.
    inflated = max_decoded_bytes - max(_ENVELOPE, max_decoded_bytes // 16)
    compressed = len(piece[0]) + len(_GZIP) + 8
    if compressed <= budget and piece[2] <= inflated:
        return Prepared(pieces=[piece], sha256=None, **common)
    del piece
    # A quarter to spare: a part's streams compress a little worse than the whole.
    count = max(2, -(-compressed * 5 // (budget * 4)), -(-decoded * 5 // (inflated * 4)))
    while count <= MAX_PARTS:
        digest = hashlib.sha256()
        counted = meter()
        pieces = [_deflate(b'{"part":', _session(data, envelope, cut, counted), stop, digest)
                  for cut in _cuts(data, count)]
        if all(len(p[0]) + len(_GZIP) + 8 <= budget and p[2] <= inflated for p in pieces):
            return Prepared(pieces=pieces, sha256=digest.hexdigest(), **common)
        largest, widest = max(len(p[0]) for p in pieces), max(p[2] for p in pieces)
        count = max(count + 1, -(-count * largest * 5 // (budget * 4)), -(-count * widest * 5 // (inflated * 4)))
    raise ValueError('Request too large')


# Exit status 2 and one JSON line on stderr: the error, by kind, for the caller to raise again.
_KINDS = {'TooLong': TooLong, 'ValueError': ValueError, 'FileNotFoundError': FileNotFoundError, 'OSError': OSError}
# The result travels through a pipe, never the recording card: about 2 bytes a value, so 6,000,000
# values (max_values) come to about 12 MB. Anything far beyond is not a result.
_OUTPUT_LIMIT = 64 * 1024**2
# The child's progress lines on stderr ({"progress":0.421}), at most every _PACE seconds, before any report.
_PROGRESS = b'{"progress":'
_PACE = .25


def _write(prepared, out):
    """Header line (metadata) then the raw deflate pieces."""
    header = {key: value for key, value in asdict(prepared).items() if key != 'pieces'}
    header['pieces'] = [[len(piece), crc, size] for piece, crc, size in prepared.pieces]
    header['niceness'] = os.nice(0)
    header['dumpable'] = _prctl(3) if sys.platform == 'linux' else None  # PR_GET_DUMPABLE
    out.write(json.dumps(header).encode() + b'\n')
    for piece, _, _ in prepared.pieces:
        out.write(piece)
    out.flush()


def _read_result(data):
    end = data.index(b'\n')
    header = json.loads(data[:end])
    pieces, at = [], end + 1
    for length, crc, size in header.pop('pieces'):
        pieces.append((data[at:at + length], crc, size))
        at += length
    if at != len(data):
        raise OSError('incomplete encoder output')
    header['ranges'] = [Range(**item) for item in header['ranges']]
    return Prepared(pieces=pieces, **header)


class _Orphan:
    """The child's stop flag: the app went away (this process was re-parented)."""

    def __init__(self):
        self.parent, self.count = os.getppid(), 0

    def is_set(self):
        self.count += 1
        return not self.count % 4096 and os.getppid() != self.parent


def _clean(directory):
    """Files an earlier 0.7 build left beside runs while encoding (any run). A read-only card keeps them."""
    for stale in directory.glob('.racebox-*.v2-*'):
        with suppress(OSError):
            stale.unlink()


# The latest result, kept until its send is settled: a retry after an unconfirmed or busy reply sends
# the same body (the Web answers duplicate) without encoding again. At most one, about 12 MB.
_kept = None
_kept_lock = threading.Lock()
# Encoder children running now: a recording starting makes them give way (give_way).
_running = set()
_running_lock = threading.Lock()


def give_way():
    """A recording started (or waits for its first sample): every running encoder child to nice 10."""
    with _running_lock:
        for process in _running:
            with suppress(OSError):  # Ended meanwhile.
                os.setpriority(os.PRIO_PROCESS, process.pid, max(10, os.getpriority(os.PRIO_PROCESS, process.pid)))


def _version(path):
    versions = []
    for suffix in ('.csv', '.obd.csv', '.closed', '.mode.csv', *BESIDE):
        try:
            info = os.stat(path.with_suffix(suffix), follow_symlinks=False)
        except FileNotFoundError:
            versions.append(None)
        else:
            versions.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    return tuple(versions)


def settled(prepared):
    """Its send is over (received or refused for good): drop the kept result."""
    global _kept
    with _kept_lock:
        if _kept is not None and _kept[1] is prepared:
            _kept = None


def encode(directory, path, position, utc, stop, *, max_request_bytes=MAX_REQUEST_BYTES,
           max_decoded_bytes=MAX_DECODED_BYTES, max_values=None, more=(), schema=SCHEMA, niceness=10, progress=None):
    """prepare_v2 in its own process at `niceness` (10 by default: while recording or driving, the
    app comes first), its result through a pipe. `stop` ends it at once.

    The same run with the same options and unchanged files gives the kept result until settled().
    progress(fraction): the child's progress, 0 to 1, about four times a second.
    """
    global _kept
    directory, path = Path(directory), Path(path)
    _clean(directory)
    key = (str(directory), path.name, position, utc, max_request_bytes, max_decoded_bytes, max_values, tuple(more),
           schema, _version(path))
    with _kept_lock:
        if _kept is not None and _kept[0] == key:
            return _kept[1]
    prepared = _encode(directory, path, position, utc, stop, max_request_bytes, max_decoded_bytes, max_values, more,
                       schema, niceness, progress)
    with _kept_lock:
        _kept = key, prepared
    return prepared


def _encode(directory, path, position, utc, stop, max_request_bytes, max_decoded_bytes, max_values, more, schema,
            niceness, progress):
    arguments = [str(directory), path.name, str(int(position)), str(int(utc)), str(max_request_bytes),
                 str(max_decoded_bytes), str(max_values or 0), ','.join(more), schema, str(int(niceness))]
    process = subprocess.Popen(_command(arguments), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    with _running_lock:
        _running.add(process)
    errors = bytearray()  # stderr: progress lines while it runs, then a failure's report.

    def read_errors():
        """What stderr has now; progress lines go to `progress`, the rest stays for the report."""
        block = os.read(process.stderr.fileno(), 4096)
        errors.extend(block)
        while b'\n' in errors:
            line, _, rest = errors.partition(b'\n')
            if not line.startswith(_PROGRESS):
                break
            errors[:] = rest
            if progress is not None:
                with suppress(ValueError):
                    progress(min(1.0, max(0.0, float(line[len(_PROGRESS):].rstrip(b'}')))))
        del errors[:-4096]
        return block

    try:
        chunks, size, fd, err = [], 0, process.stdout.fileno(), process.stderr.fileno()
        open_err = True
        while True:
            ready, _, _ = select.select([fd, err] if open_err else [fd], [], [], .1)
            if stop.is_set():
                raise InterruptedError
            if err in ready:
                open_err = bool(read_errors())
            if fd not in ready:
                continue
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > _OUTPUT_LIMIT:
                raise OSError('encoder output too large')
        process.wait()
        while open_err and read_errors():
            pass
        report = bytes(errors)
        if process.returncode == 2:
            try:
                error = json.loads(report.splitlines()[-1])
                kind = _KINDS[error['kind']]
            except (IndexError, ValueError, KeyError, TypeError):
                # Not the encoder's report (the interpreter failed): passing, never bad data.
                raise OSError('encoder failed') from None
            if kind is TooLong:
                hours = error.get('hours')
                raise TooLong(hours if type(hours) is float and hours >= 0 else None)
            raise kind(error.get('errno') or 0, error['kind'])
        if process.returncode:
            raise OSError(f'encoder exited with {process.returncode}')
        return _read_result(b''.join(chunks))
    finally:
        with _running_lock:
            _running.discard(process)
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        process.stderr.close()


def _command(arguments, module='dm_web_v2'):
    """`module`'s _main in a child, as the launcher starts the app: no script directory, user site or
    site packages."""
    boot = (f'import sys; sys.path.insert(0, {str(Path(__file__).resolve().parent)!r}); '
            f'from {module} import _main; sys.exit(_main(*sys.argv[1:]))')
    return [sys.executable, '-B', '-P', '-s', '-S', '-c', boot, *arguments]


def _prctl(option, value=0):
    import ctypes
    return ctypes.CDLL(None).prctl(option, value, 0, 0, 0)


def _main(directory, name, position, utc, max_request, max_decoded, max_values, more, schema, niceness):
    # Like drive_mode_ui: ROCKNIX pipes core dumps to a handler; this process holds the whole run.
    if sys.platform == 'linux' and _prctl(4):  # PR_SET_DUMPABLE 0
        sys.stderr.write(json.dumps({'kind': 'OSError', 'errno': None}) + '\n')
        return 2
    os.nice(int(niceness))
    directory = Path(directory)
    said = [0.0]

    def progress(fraction):
        now = time.monotonic()
        if now - said[0] >= _PACE:
            said[0] = now
            sys.stderr.write(f'{_PROGRESS.decode()}{fraction:.3f}}}\n')
            sys.stderr.flush()

    try:
        prepared = prepare_v2(directory, directory / name, position == '1', utc == '1', _Orphan(),
                              max_request_bytes=int(max_request), max_decoded_bytes=int(max_decoded),
                              max_values=int(max_values) or None, more=tuple(filter(None, more.split(','))), schema=schema,
                              progress=progress)
    except InterruptedError:
        return 1
    except TooLong as exc:
        sys.stderr.write(json.dumps({'kind': 'TooLong', 'hours': exc.hours}) + '\n')
        return 2
    except FileNotFoundError as exc:
        kind, number = 'FileNotFoundError', exc.errno
    except OSError as exc:
        kind, number = 'OSError', exc.errno
    except (ValueError, KeyError, IndexError, csv.Error, OverflowError, UnicodeDecodeError):
        kind, number = 'ValueError', None
    else:
        try:
            _write(prepared, sys.stdout.buffer)
        except BrokenPipeError:
            return 1  # The app stopped reading.
        return 0
    sys.stderr.write(json.dumps({'kind': kind, 'errno': number}) + '\n')  # Never the message: it may hold data.
    return 2


