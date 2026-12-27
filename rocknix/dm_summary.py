# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Local activity totals, computed before sampling or export. No positions."""
from contextlib import suppress
import csv
import json
import math
import os
from pathlib import Path
import sys
from threading import Event
from typing import NamedTuple

from dm_web_recording import closed_recording, gps_rows, obd_rows, _OBD, _pid, _stamp, _value


_MAX_DURATION_NS = 31 * 86400 * 1_000_000_000
_SPEED = _OBD.index('speed_kmh')


def _ms(ns):
    return (ns + 500_000) // 1_000_000


class _Speed:
    def __init__(self):
        self.previous = None
        self.observed = self.moving = 0
        self.integral = 0.0
        self.peak = None  # The highest median of three consecutive readings, as on the Web: never one spike.
        self._before = None  # The reading before the previous one, while the two are consecutive.

    def add(self, t, speed):
        if speed is None:
            self.previous = None
            return
        if not 0 <= speed <= 540:
            raise ValueError('Invalid speed')
        before, self._before = self._before, None
        if self.previous is not None:
            last, old = self.previous
            dt = t - last
            if 0 < dt <= 2_000_000_000:
                mean = (old + speed) / 2
                self.observed += dt
                self.integral += mean * dt
                if mean >= 5:
                    self.moving += dt
                if before is not None:
                    middle = sorted((before, old, speed))[1]
                    if self.peak is None or middle > self.peak:
                        self.peak = middle
                self._before = old
        self.previous = t, speed


class Figures(NamedTuple):
    """What the statistics (dm_stats) take of one recording. The numbers are its summary's."""
    start_ns: int  # UTC
    duration_ms: int
    distance_m: int | None
    moving_ms: int | None
    max_speed_kmh: float | None


class Drive:
    """One recording's totals, a row at a time: a closed one's (compute_closed), or the one under way as
    its rows are queued (dm_stats). GPS and OBD rows each in their own order, mixed in any. A row that
    raises ValueError makes the recording unreadable, there as here."""

    def __init__(self):
        self.first = self.last = None
        self._gps, self._car = _Speed(), _Speed()
        self._peaks = {'coolant_c': None, 'oil_c': None}
        self._rx = self._t = self._obd = None
        self._utc = None  # GPS UTC minus the measurement clock, from the first row that has both.

    def _span(self, t):
        if self.first is None:
            self.first = self.last = t
        elif t < self.first:
            self.first = t
        elif t > self.last:
            self.last = t

    def gps(self, rx, t, fix, speed, utc):
        """A GPS row: its receipt and measurement times (GpsClock) and its cells as recorded."""
        if self._t is not None and (rx < self._rx or t < self._t):
            raise ValueError('Regressed GPS clock')
        self._rx, self._t = rx, t
        self._span(t)
        if self._utc is None and utc:
            with suppress(ValueError):  # Unreadable: the next one, or the handheld's clock.
                self._utc = _stamp(utc) - t
        if fix not in ('NO FIX', '2D', '3D'):
            raise ValueError('Invalid GPS fix')
        self._gps.add(t, None if fix == 'NO FIX' else _value('speed_kmh', speed))

    def obd(self, t, i, value):
        """An OBD row: its receipt time and its one reading, cell i of _OBD."""
        if self._obd is not None and t < self._obd:
            raise ValueError('Regressed OBD clock')
        self._obd = t
        self._span(t)
        field = _OBD[i]
        value = _value(field, value)
        if i == _SPEED:
            self._car.add(t, value)
        elif field in self._peaks:
            if not -40 <= value <= 215:
                raise ValueError('Invalid temperature')
            if self._peaks[field] is None or value > self._peaks[field]:
                self._peaks[field] = value

    def _source(self):
        """(name, speeds): one source for the entire activity. Never add OBD to a GPS gap."""
        if self.first is None or self.last - self.first > _MAX_DURATION_NS:
            raise ValueError('Empty or overlong drive')
        return ('gps', self._gps) if self._gps.observed else ('obd', self._car)

    def summary(self):
        """The run details' numbers and what a summary sends: nothing may be added to it."""
        source, speeds = self._source()
        observed = _ms(speeds.observed)
        peaks = {name: value if value is None else int(value + math.copysign(.5, value))
                 for name, value in self._peaks.items()}
        return dict(duration_ms=_ms(self.last - self.first), observed_ms=observed,
                    moving_ms=_ms(speeds.moving) if observed else None,
                    distance_m=math.floor(speeds.integral / 3_600_000_000 + .5) if observed else None,
                    speed_source=source if observed else None,
                    coolant_max_c=peaks['coolant_c'], oil_max_c=peaks['oil_c'])

    def figures(self):
        summary, (_, speeds) = self.summary(), self._source()
        peak = speeds.peak if summary['observed_ms'] else None
        return Figures(self.first + (self._utc or 0), summary['duration_ms'], summary['distance_m'],
                       summary['moving_ms'], None if peak is None else round(peak, 1))


def _read(primary, obd, stop: Event) -> Drive:
    """Consume both streams once inside the caller's validated closed_recording context."""
    drive = Drive()
    for rx, t, row in gps_rows(primary, stop):
        drive.gps(rx, t, row[2], row[7], row[17])
    if obd is not None:
        for t, row in obd_rows(obd, stop):
            i = _pid(row)
            drive.obd(t, i, row[i])
    return drive


def compute_closed(primary, obd, stop: Event) -> dict:
    return _read(primary, obd, stop).summary()


def compute(directory: Path, path: Path, stop: Event) -> dict:
    with closed_recording(directory, path) as (primary, obd, _):
        return compute_closed(primary, obd, stop)


def figures(directory: Path, path: Path, stop: Event) -> Figures:
    with closed_recording(directory, path) as (primary, obd, _):
        return _read(primary, obd, stop).figures()


def sizes_of(path):
    """{'csv': (size, time), 'obd.csv': ...} of a recording's files, those there are."""
    sizes = {}
    for kind in ('csv', 'obd.csv'):
        try:
            info = os.stat(path.with_suffix('.' + kind), follow_symlinks=False)
        except FileNotFoundError:
            continue
        sizes[kind] = info.st_size, info.st_mtime_ns
    return sizes


def version_of(sizes):
    """[size, time] of a recording's .csv and .obd.csv: another when either changes."""
    return [*(sizes.get('csv') or (None, None)), *(sizes.get('obd.csv') or (None, None))]


def _main(*paths):
    """dm_stats' child process: the figures of each recording, one line of JSON as each is done."""
    from dm_web_v2 import _Orphan, _prctl

    # As dm_web_v2: ROCKNIX pipes core dumps to a handler, and this process reads whole recordings.
    if sys.platform == 'linux' and _prctl(4):  # PR_SET_DUMPABLE 0
        return 2
    os.nice(19)
    stop = _Orphan()
    for path in map(Path, paths):
        reply = {'path': str(path), 'version': None}
        try:
            sizes = sizes_of(path)
            if 'csv' in sizes:
                reply['version'] = version_of(sizes)
                reply['figures'] = figures(path.parent, path, stop)
                if sizes_of(path) != sizes:
                    raise OSError('changed')
        except InterruptedError:
            return 1
        except OSError as exc:
            reply['error'] = type(exc).__name__
        except (ValueError, KeyError, IndexError, csv.Error, OverflowError):
            reply['figures'] = None  # Not readable, whenever: empty, cut short or changed by hand.
        sys.stdout.write(json.dumps(reply) + '\n')
        sys.stdout.flush()
    return 0
