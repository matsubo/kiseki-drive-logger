# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Read one closed RaceBox/OBD pair. Only the fully reviewed bytes may leave the device."""
from collections import Counter
from contextlib import ExitStack, contextmanager
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
import re
import stat
from uuid import UUID


SCHEMA = 'glt.device-recording/1'  # As dm_web_v2.SCHEMA. A Web that lists the name below is sent that (Device.send).
NAME = 'kiseki.recording/1'
SUMMARY_SCHEMA = 'kiseki.drive-summary/1'
_NAME = re.compile(r'racebox-[0-9]{8}-[0-9]{6}-[a-z0-9_]{8}\.csv')
_PRIMARY = ('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,heading_deg,'
            'hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc').split(',')
# Recordings from before the GPS UTC column: the same columns without gps_utc (read as empty).
_PRIMARY_NO_UTC = _PRIMARY[:-1]
# From 0.7.6 the RaceBox's raw fix bytes follow (dm_recording.COLUMNS): read past, never sent.
RAW_FIX = ['fix_status', 'fix_flags', 'coord_flags']
_OBD = 'received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v'.split(',')
_FIX = (2, 'gps-1', 'fix', 'D')
_SPEED = (7, 'gps-1', 'speed_kmh', 'km/h')
_FRAME = (_FIX, (3, 'gps-1', 'satellites', 'count'), _SPEED,
          (11, 'imu-1', 'lon_g', 'g'), (12, 'imu-1', 'lat_g', 'g'), (13, 'imu-1', 'vert_g', 'g'),
          (14, 'imu-1', 'roll_dps', 'deg/s'), (15, 'imu-1', 'pitch_dps', 'deg/s'), (16, 'imu-1', 'yaw_dps', 'deg/s'))
_POSITION = ((4, 'gps-1', 'lat_deg', 'deg'), (5, 'gps-1', 'lon_deg', 'deg'))
_PID = {1: 'rpm', 2: 'km/h', 3: '°C', 4: '°C', 7: '°C', 8: '%'}
_WEEK = 604_800_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass
class Range:
    source: str
    channel: str
    unit: str
    first: int
    last: int
    count: int = 0
    missing: int = 0


@dataclass
class Review:
    body: bytes
    ranges: list[Range]
    stride: int
    utc_count: int

    schema = SCHEMA

    @property
    def size(self):
        return len(self.body)


@dataclass
class SummaryReview:
    body: bytes
    summary: dict


def _stamp(text):
    value = datetime.fromisoformat(text)
    if value.utcoffset() != timedelta(0):
        raise ValueError('Expected UTC')
    ns = (value - _EPOCH) // timedelta(microseconds=1) * 1000
    if not 0 <= ns < 2**63:
        raise ValueError('Invalid time')
    return ns


def _value(name, text):
    if name == 'fix':
        return {'NO FIX': 0, '2D': 2, '3D': 3}[text]
    if not text:
        return None
    number = float(text)
    if (not -2**53 < number < 2**53 or (name in ('speed_kmh', 'rpm') and number < 0)
            or (name == 'satellites' and not (0 <= number <= 999 and number.is_integer()))
            or (name == 'lat_deg' and not -90 <= number <= 90)
            or (name == 'lon_deg' and not -180 <= number < 180)):
        raise ValueError('Invalid measurement')
    return number


def _rows(file, columns, stop):
    file.seek(0)
    reader = csv.reader(file, strict=True)
    header = next(reader, None)
    missing = 1 if columns is _PRIMARY and header == _PRIMARY_NO_UTC else 0
    extra = len(RAW_FIX) if columns is _PRIMARY and header == _PRIMARY + RAW_FIX else 0
    if header != columns and not missing and not extra:
        raise ValueError('Unexpected columns')
    width = len(columns) - missing + extra
    for row in reader:
        if stop.is_set():
            raise InterruptedError
        if len(row) != width:
            raise ValueError('Invalid row')
        if missing:
            row.append('')  # No GPS UTC recorded.
        if extra:
            del row[-extra:]  # Diagnostics for the card only.
        yield row


def _pid(row):
    # The legacy logger writes one observed PID per line. Other cells are not missing samples.
    i, = (i for i in range(1, len(row)) if row[i])
    return i


# BLE buffering and outages shift receipt time by seconds, never by this much.
_CLOCK_STEP_MS = 30_000
# iTOW a little back between rows received at least this far apart: the RaceBox restarted (the starter
# motor cut its power) before its first time fix, and counts from power-on again.
_RESTART_NS = 1_000_000_000
# Up to this far apart the new clock must also be a count from power-on, up to this (ms): at the slowest
# recording rate two rows swapped by hand are a second apart.
_ROW_NS, _POWER_ON_MS = 1_500_000_000, 60_000
# Rows this far apart are joined by none: the summary, the statistics and the Web join up to 2 s.
_BREAK_NS = 2_000_000_001
# Up to 0.7.4 rows were stamped with the wall clock, which a time sync can set back while recording.
# A receipt time up to this much before the previous one is held at the previous one; a larger
# step back is left for the reader to refuse.
_SET_BACK_NS = 1_000_000_000


def _held(previous, ns):
    return previous if previous is not None and 0 < previous - ns <= _SET_BACK_NS else ns


def obd_rows(obd, stop):
    """(receipt ns, row) of each OBD row, a small step back held (see _SET_BACK_NS)."""
    rx = None
    for row in _rows(obd, _OBD, stop):
        rx = _held(rx, _stamp(row[0]))
        yield rx, row


class GpsClock:
    """Keep receipt time distinct from the iTOW measurement clock across GPS week boundaries.

    Before its first time fix the RaceBox counts iTOW from power-on, so the first fix and a
    RaceBox restart move iTOW to another clock (days apart, or backwards). Bridge such a
    step with the receipt interval so the measurement clock stays monotonic and real-time.
    A small backwards iTOW step is a restart as well, a break that nothing is joined across; between
    rows received together it is reordered or corrupt data, not a new clock. So is a step a little ahead
    where all of the new clock fits in the time nothing was received, and far less than that passed on it:
    unless it is the usual step, a row the radio held back.
    """

    def __init__(self):
        self._tow = self._rx = self._t = None
        self._step = None  # The last step of iTOW (ms)
        self._first = None  # iTOW as the clock in use began: above the last one once a GPS week has ended.

    def add(self, rx, tow):
        """(receipt ns, measurement ns) of the next row, received at `rx` with iTOW `tow` (ms)."""
        rx = _held(self._rx, rx)
        if not 0 <= tow < _WEEK:
            raise ValueError('Invalid iTOW')
        if self._tow is None:
            t, self._first = rx, tow
        else:
            step, received = (tow - self._tow) % _WEEK, rx - self._rx
            delta = step * 1_000_000
            if step > _WEEK // 2 and _WEEK - step <= _CLOCK_STEP_MS:
                if received < _RESTART_NS or received <= _ROW_NS and tow > _POWER_ON_MS:
                    raise ValueError('Regressed iTOW')
                delta = max(received, _BREAK_NS)
                self._first = tow
            elif (self._first <= self._tow <= tow <= received // 1_000_000 and received - delta >= _RESTART_NS
                  and step != self._step):
                delta, self._first = max(received, _BREAK_NS), tow
            elif abs(delta - received) > _CLOCK_STEP_MS * 1_000_000:
                delta, self._first = max(received, 0), tow
            t, self._step = self._t + delta, step
        self._tow, self._rx, self._t = tow, rx, t
        return rx, t


def gps_rows(primary, stop):
    """(receipt ns, measurement ns, row) of each GPS row (see GpsClock)."""
    clock = GpsClock()
    for row in _rows(primary, _PRIMARY, stop):
        yield *clock.add(_stamp(row[0]), int(row[1])), row


def _detail_layout(primary, obd, fields, stop):
    # Two bounded-memory passes. Retain both endpoints of every channel even for long runs.
    counts = Counter()
    first = []
    for file, columns in ((primary, _PRIMARY), (obd, _OBD)):
        if file is None:
            continue
        for index, row in enumerate(_rows(file, columns, stop)):
            if not index:
                first.append(_stamp(row[0]))
            counts[0 if file is primary else _pid(row)] += 1
    total = counts[0] * len(fields) + sum(counts[i] for i in _PID)
    if not total:
        raise ValueError('No measurements')
    # Reserve space for the endpoints, the envelope and worst-case serialized numbers.
    return min(first), counts, (total + 31999) // 32000


def _encode(primary, obd, session_id, position, utc, stop, *, start_s=None, speed=False):
    if start_s is None:
        fields = _FRAME + _POSITION if position else _FRAME
        base, counts, stride = _detail_layout(primary, obd, fields, stop)
    else:
        # The same recording clock as detail, not a new recording starting at zero.
        first_obd = next(_rows(obd, _OBD, stop), None) if obd is not None else None
        fields = (_FIX, *_POSITION)
        if speed:
            fields += (_SPEED,)
        stride = 1
        frames = 0
    output = BytesIO()
    output.write(b'{"consent":true,"session_id":"' + session_id.encode() + b'","session":{')
    output.write(b'"schema":"' + SCHEMA.encode() + b'","origin":"measured","state":"closed","samples":[')
    stats = {}
    utc_count = 0

    def emit(device, channel, unit, seq, t, rx, stamp, value):
        nonlocal utc_count
        if not 0 <= t < 2**53 or not 0 <= rx < 2**53:
            raise ValueError('Invalid relative clock')
        key = device, channel
        if key not in stats:
            stats[key] = Range(device, channel, unit, t, t)
        item = stats[key]
        if t < item.last:
            raise ValueError('Regressed measurement time')
        item.last = t
        item.count += 1
        item.missing += value is None
        utc_count += stamp is not None
        sample = dict(device=device, epoch=0, seq=seq, t_ns=t, rx_ns=rx, gps_utc_ns=stamp,
                      channel=channel, unit=unit, value=value, quality='missing' if value is None else 'valid')
        output.write(json.dumps(sample, separators=(',', ':'), allow_nan=False).encode())
        output.write(b',')
        if output.tell() + 2 + len(b'"operator":"passenger",') > 8 * 1024**2:
            raise ValueError('Request too large')

    for seq, (rx, t, row) in enumerate(gps_rows(primary, stop), 1):
        if start_s is not None:
            if seq == 1:
                base = min(t, _stamp(first_obd[0])) if first_obd else t
                start = t + start_s * 1_000_000_000
            if t < start:
                continue
            if t >= start + 300_000_000_000 or frames >= 8000:
                break
            frames += 1
        elif (seq - 1) % stride and seq != counts[0]:
            continue
        rx, t = rx - base, t - base
        stamp = _stamp(row[17]) if utc and row[17] else None
        for i, device, channel, unit in fields:
            emit(device, channel, unit, seq, t, rx, stamp if device == 'gps-1' else None, _value(channel, row[i]))

    if start_s is not None:
        if frames < 2:
            raise ValueError('No contiguous GPS window')
    elif obd is not None:
        seen = Counter()
        for rx, row in obd_rows(obd, stop):
            i = _pid(row)
            if i not in _PID:
                continue
            seen[i] += 1
            if (seen[i] - 1) % stride and seen[i] != counts[i]:
                continue
            # Legacy OBD has no independent measurement timestamp. Disclose this proxy in review.
            rx -= base
            emit('obd-1', _OBD[i], _PID[i], seen[i], rx, rx, None, _value(_OBD[i], row[i]))
    output.seek(-1, os.SEEK_CUR)
    output.write(b']}}')
    return Review(output.getvalue(), list(stats.values()), stride, utc_count)


@contextmanager
def closed_recording(directory, path):
    """Bind every computation to the same verified files and single stable recording ID."""
    if not directory or path.parent != directory or not _NAME.fullmatch(path.name):
        raise ValueError('Select a local session')
    names = (path.name, path.with_suffix('.obd.csv').name, path.with_suffix('.closed').name)
    with ExitStack() as stack:
        folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, folder)
        versions = {}

        def version(st):
            return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

        def read(name):
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            file = stack.enter_context(os.fdopen(fd, encoding='ascii', newline=''))
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('Expected regular recording')
            versions[name] = version(info)
            return file

        marker = read(names[2]).read(34).removesuffix('\n')
        if not re.fullmatch('[a-f0-9]{32}', marker) or UUID(hex=marker).version != 4:
            raise ValueError('Missing close marker')
        primary = read(names[0])
        try:
            obd = read(names[1])
        except FileNotFoundError:
            obd = None
        yield primary, obd, marker
        for name in names:
            try:
                current = version(os.stat(name, dir_fd=folder, follow_symlinks=False))
            except FileNotFoundError:
                current = None
            if current != versions.get(name):
                raise ValueError('Recording changed')


def prepare(directory, path, position, utc, stop):
    with closed_recording(directory, path) as (primary, obd, session_id):
        return _encode(primary, obd, session_id, position, utc, stop)


def excerpt_duration(directory, path, stop):
    """Latest selectable whole second from the first GPS frame, leaving at least two frames."""
    with closed_recording(directory, path) as (primary, _, _id):
        first = last = previous = None
        for _, t, _row in gps_rows(primary, stop):
            if first is None:
                first = t
            previous, last = last, t
        if previous is None:
            raise ValueError('Too few GPS frames')
        return (previous - first) // 1_000_000_000


def prepare_excerpt(directory, path, stop, *, start_s=0, position=False, utc=False, speed=False):
    if (position is not True or type(utc) is not bool or type(speed) is not bool
            or type(start_s) is not int or start_s < 0):
        raise ValueError('Choose a GPS window and explicitly allow location')
    with closed_recording(directory, path) as (primary, obd, session_id):
        return _encode(primary, obd, session_id, position, utc, stop, start_s=start_s, speed=speed)


def _check_summary(summary):
    # Never forward new local-only statistics without reviewing their privacy implications.
    if summary.keys() != {'duration_ms', 'observed_ms', 'moving_ms', 'distance_m', 'speed_source',
                          'coolant_max_c', 'oil_max_c'}:
        raise ValueError('Unexpected summary fields')

    def integer(value, low, high):
        return type(value) is int and low <= value <= high

    duration, observed = summary['duration_ms'], summary['observed_ms']
    if not integer(duration, 0, 2_678_400_000) or not integer(observed, 0, duration):
        raise ValueError('Invalid duration')
    temps = summary['coolant_max_c'], summary['oil_max_c']
    if any(t is not None and not integer(t, -40, 215) for t in temps):
        raise ValueError('Invalid temperature')
    source, moving, distance = summary['speed_source'], summary['moving_ms'], summary['distance_m']
    if observed:
        if (source not in ('gps', 'obd') or not integer(moving, 0, observed)
                or not integer(distance, 0, observed * 15 // 100 + 1)):
            raise ValueError('Invalid speed summary')
    elif (source, moving, distance) != (None, None, None) or temps == (None, None):
        raise ValueError('No usable observations')


def prepare_summary(directory, path, stop):
    from dm_summary import compute_closed

    with closed_recording(directory, path) as (primary, obd, session_id):
        summary = compute_closed(primary, obd, stop)
    _check_summary(summary)
    session = dict(schema=SUMMARY_SCHEMA, origin='measured', state='closed', summary=summary)
    body = dict(consent=True, session_id=session_id, session=session)
    return SummaryReview(json.dumps(body, separators=(',', ':'), allow_nan=False).encode(), summary)
