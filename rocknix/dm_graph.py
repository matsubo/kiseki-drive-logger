# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The last quarter of an hour of the live readings, for the graph panel, in memory of a fixed size.

Fed with every sample as the gauges get it, recording or not. Only what a sample measured counts: a
reading the screen merely holds until the next reply adds nothing, and where readings stopped coming
the line breaks. Nothing is joined across a gap and nothing is made up.
"""
from array import array
from dataclasses import dataclass
from math import inf

import dm_pids


SPANS = (30, 60, 300, 900)  # Seconds shown.
# Columns a span is kept in, each with its lowest and highest reading: at most two points a column.
BUCKETS = 125


@dataclass(frozen=True)
class Channel:
    label: str
    kind: str      # How Display writes it, in the units chosen.
    field: str     # The OBD reading it needs, or '' (RaceBox).
    span: int      # Shown until the owner picks another: a minute, or 15 for what changes slowly.
    gap_s: float   # Readings further apart than this are not joined: as long as a gauge holds one.
    low: float     # The scale always spans low to high, and grows by `step` with the readings.
    high: float
    step: float


CHANNELS = {  # By Telemetry name, in the order offered.
    'boost_bar': Channel('ブースト', 'pressure', 'map_kpa', 60, 1.5, -1, 1, .5),
    'coolant_c': Channel('水温', 'temp', 'coolant_c', 900, 7, 60, 110, 10),
    'oil_c': Channel('油温', 'temp', 'oil_c', 900, 7, 60, 120, 10),
    'intake_c': Channel('吸気温', 'temp', 'intake_c', 900, 16, 0, 60, 10),
    'rpm': Channel('回転数', 'rpm', 'rpm', 60, .75, 0, 7000, 1000),
    'speed': Channel('車速', 'speed', '', 60, 1.5, 0, 100, 50),
    'lon_g': Channel('前後 G', 'g', '', 60, .5, -1, 1, .5),
    'lat_g': Channel('左右 G', 'g', '', 60, .5, -1, 1, .5),
    'voltage_v': Channel('電圧', 'volt', 'voltage_v', 900, 16, 11, 15, 1),
}
# What the car may give beside the gauges (dm_pids), offered once it did. Codes and constants make no line.
_TRIMS = -25, 25, 25
_SCALES = {'%': (0, 100, 50), 'deg': (-10, 40, 10), 'g/s': (0, 100, 50), 'L/h': (0, 20, 10), 'V': (0, 1, .5),
           '1': (.5, 1.5, .5)}  # By unit. Others: around what was read (step 0).


def _extra(name, value, every):
    if value.unit == '°C':
        scale = (0, 800, 200) if value.group == dm_pids.EXHAUST else (0, 100, 50)
    elif name.startswith(('stft', 'ltft', 'egr_error')) or name.endswith('_trim_pct'):
        scale = _TRIMS
    else:
        scale = _SCALES.get(value.unit, (0, 0, 0)) if name != 'gear_ratio' else (0, 5, 1)
    return Channel(value.label, 'temp' if value.unit == '°C' else '', name, 900 if every > 1 else 60,
                   900 if every > 30 else 75 if every > 1 else 5, *scale)


EXTRAS = {part.name: _extra(part.name, dm_pids.VALUES[part.name], every)
          for pid, every in sorted(dm_pids.EVERY.items(), key=lambda item: item[0])
          for part in dm_pids.PARTS.get(pid, ()) if every and dm_pids.VALUES[part.name].unit != 'code'}
ALL = CHANNELS | EXTRAS
# Each driving mode's six until the owner picks others, the first three those of 0.9.0 and older. ZC33S has no oil
# temperature over OBD.
LANES = {mode: tuple((key, CHANNELS[key].span) for key in keys) for mode, keys in (
    ('street', ('coolant_c', 'intake_c', 'boost_bar', 'rpm', 'speed', 'voltage_v')),
    ('circuit', ('speed', 'rpm', 'coolant_c', 'boost_bar', 'lat_g', 'lon_g')),
    ('touge', ('boost_bar', 'coolant_c', 'lat_g', 'lon_g', 'rpm', 'speed')),
    ('drag', ('speed', 'boost_bar', 'rpm', 'lon_g', 'coolant_c', 'intake_c')))}


class _Ring:
    """One span's columns. Column i holds the readings of [i, i + 1) × width seconds."""
    __slots__ = ('width', 'head', 'low', 'high', 'cut')

    def __init__(self, span):
        self.width = span / BUCKETS
        self.head = None  # The newest column.
        self.low, self.high = array('d', [inf]) * BUCKETS, array('d', [-inf]) * BUCKETS
        # 1: not joined to the line before it. 2: a gap lies inside it, joined to nothing on either side.
        self.cut = bytearray(BUCKETS)

    def advance(self, now):
        """Up to the column of `now`, the ones in between empty."""
        i = int(now / self.width)
        if self.head is None:
            self.head = i
        for new in range(max(self.head, i - BUCKETS) + 1, i + 1):
            k = new % BUCKETS
            self.low[k], self.high[k], self.cut[k] = inf, -inf, 0
        self.head = max(self.head, i)

    def add(self, at, value, joined):
        self.advance(at)
        i = int(at / self.width)
        if i <= self.head - BUCKETS:
            return  # Older than the span.
        k = i % BUCKETS
        if not joined:
            self.cut[k] = 1 if self.low[k] == inf else 2
        if value < self.low[k]:
            self.low[k] = value
        if value > self.high[k]:
            self.high[k] = value


class Trace:
    """One channel over every span."""
    __slots__ = ('gap_s', 'at', 'value', '_rings')

    def __init__(self, gap_s):
        self.gap_s = gap_s
        self.at = None  # The last reading's time, or None: the next one starts a line.
        self.value = None  # The last one added.
        self._rings = {span: _Ring(span) for span in SPANS}

    @property
    def nbytes(self):
        return sum(len(r.low) * r.low.itemsize + len(r.high) * r.high.itemsize + len(r.cut)
                   for r in self._rings.values())

    def add(self, at, value):
        joined = self.at is not None and abs(at - self.at) <= self.gap_s
        self.at, self.value = at if self.at is None else max(at, self.at), value
        for ring in self._rings.values():
            ring.add(at, value, joined)

    def extent(self, span, now):
        """(lowest, highest) reading within the span, or None."""
        ring = self._rings[span]
        ring.advance(now)
        low = min(ring.low)
        return None if low == inf else (low, max(ring.high))

    def runs(self, span, now):
        """The lines within the span: lists of (column, value), column 0 the oldest and BUCKETS - 1 now."""
        ring = self._rings[span]
        ring.advance(now)
        lows, highs, cut = ring.low, ring.high, ring.cut
        runs, last, k = [], None, ring.head % BUCKETS
        for column in range(BUCKETS):
            k += 1
            if k >= BUCKETS:
                k = 0
            low, high = lows[k], highs[k]
            if low > high:
                continue  # Nothing measured in it.
            if cut[k] == 2:
                runs += [[(column, value)] for value in {low, high}]
                last = None
                continue
            if last is None or cut[k]:
                run = []
                runs.append(run)
            elif abs(last - high) < abs(last - low):
                low, high = high, low  # On from the nearer end, so a slope stays a slope.
            run.append((column, low))
            if high != low:
                run.append((column, high))
            last = high
        return runs


class Traces:
    """Every channel's trace, and which of them the car answers."""

    def __init__(self):
        self._traces = {key: Trace(channel.gap_s) for key, channel in CHANNELS.items()}
        # {reading: whether the car has it}, once a bitmap has said so: kept through a drop, and through a
        # reconnect whose bitmap did not come.
        self._support = {}
        self._said = None  # The connection's own, already in it.
        self._speed_source = ''
        self._may = None  # The extras the car may give, by the PIDs it listed last. None: not known.

    def absent(self, key):
        """The car is known not to answer this reading: it is no gap, and there will never be a line."""
        if key in EXTRAS:
            return self._may is not None and key not in self._may and key not in self._traces
        return self._support.get(CHANNELS[key].field) is False

    def gives(self, field):
        """Whether the car has said that it answers this gauge's reading."""
        return self._support.get(field) is True

    @property
    def extras(self):
        """Those the car has given, in the order offered."""
        return [key for key in EXTRAS if key in self._traces]

    def add_car(self, at, values):
        """What the car gave beside the gauges (dm_pids)."""
        if dm_pids.SUPPORTED in values:
            self._may = dm_pids.names(values[dm_pids.SUPPORTED])
        for key, value in values.items():
            if key in EXTRAS:
                trace = self._traces.get(key)
                if trace is None:
                    trace = self._traces[key] = Trace(EXTRAS[key].gap_s)
                trace.add(at, value)

    def latest(self, key, now):
        """One of the extras now, or None once it is older than its line would bridge."""
        trace = self._traces.get(key)
        return trace.value if trace is not None and trace.at is not None and now - trace.at <= trace.gap_s else None

    def add(self, at, tm, source):
        """A sample just applied to `tm`: 'racebox', the OBD reading it measured, or None (no reply)."""
        if tm.obd_support is not self._said:
            self._said = tm.obd_support
            self._support.update(tm.obd_support or {})
        if source == 'racebox':
            if not tm.racebox_connected:
                return
            if tm.lon_g is not None and tm.lat_g is not None:
                self._traces['lon_g'].add(at, tm.lon_g)
                self._traces['lat_g'].add(at, tm.lat_g)
            if tm.speed_source == 'GNSS':
                self._speed(at, tm)
        elif source == 'speed_obd':
            if tm.speed_source == 'OBD':
                self._speed(at, tm)
        else:
            key = 'boost_bar' if source == 'map_kpa' else source
            if key in CHANNELS and (value := getattr(tm, key)) is not None:
                self._traces[key].add(at, value)

    def rezeroed(self):
        """The G zero moved: what follows is measured from another one, a line of its own."""
        self._traces['lon_g'].at = self._traces['lat_g'].at = None

    def _speed(self, at, tm):
        trace = self._traces['speed']
        if tm.speed_source != self._speed_source:
            self._speed_source, trace.at = tm.speed_source, None  # Another instrument: another line.
        trace.add(at, tm.speed)

    def extent(self, key, span, now):
        return self._traces[key].extent(span, now) if key in self._traces else None

    def runs(self, key, span, now):
        return self._traces[key].runs(span, now)
