# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Display-only readouts: time-averaged values for gauges, quantized and held values for text.

Recording, lap timing, ghost, shift light and warnings keep using the raw Telemetry. So does the
tachometer: rpm is not a channel here, its bar and number show each OBD reading from the next frame.
"""
from collections import deque
from dataclasses import dataclass
from itertools import chain, islice
from typing import Optional

from dm_model import Telemetry


TEXT_PERIOD_S = 0.1  # numeric text changes at most 10 times per second


@dataclass(frozen=True)
class Channel:
    window_s: Optional[float]  # None: derived from averaged inputs
    step: float                # displayed quantum, in Telemetry units
    margin: float              # hysteresis beyond half a step


FAST, SLOW, GNSS = 0.1, 1.0, 0.5
CHANNELS = {
    # Driver inputs and vehicle motion: 100 ms keeps gauges responsive.
    'speed_gnss':   Channel(FAST, 1, .5),
    'speed_obd':    Channel(FAST, 1, .5),
    'map_kpa':      Channel(FAST, 1, .5),
    'throttle_pct': Channel(FAST, 1, .5),
    'lat_g':        Channel(FAST, .01, .01),  # IMU vibration: one and a half steps
    'lon_g':        Channel(FAST, .01, .01),
    'vert_g':       Channel(FAST, .01, .01),
    # Polled about once a second by OBD (baro every 5 s) and physically slow.
    'coolant_c':    Channel(SLOW, 1, .5),
    'oil_c':        Channel(SLOW, 1, .5),
    'intake_c':     Channel(SLOW, 1, .5),
    'voltage_v':    Channel(SLOW, .1, .05),
    'baro_kpa':     Channel(SLOW, .1, .05),
    'rate_hz':      Channel(SLOW, 1, .5),
    # Receiver quality estimates: informative, not instantaneous.
    'hacc_m':       Channel(GNSS, .1, .05),
    'sacc_kmh':     Channel(GNSS, .1, .05),
    'pdop':         Channel(GNSS, .1, .05),
    'altitude_m':   Channel(GNSS, 1, .5),
    # Telemetry properties, evaluated on the averaged inputs.
    'speed':        Channel(None, 1, .5),
    'boost_bar':    Channel(None, .01, .01),  # MAP is whole kPa: ignore a one-count flip
    'total_g':      Channel(None, .01, .01),
}
DERIVED = {'speed': {'speed_gnss', 'speed_obd'}, 'boost_bar': {'map_kpa', 'baro_kpa'},
           'total_g': {'lat_g', 'lon_g'}}


class Average:
    """Time-weighted mean over the last `window` seconds.

    Each sample stands for the signal from its own time until the next sample, but never
    for longer than one window, so a reading from before a gap does not leak into the
    first readings after it. Weighting by sample time, not by count, makes the result
    independent of frame rate, irregular arrival and repeated values. With nothing
    received for a whole window the latest reading stays: SensorHub's watchdog clears
    a lost source, and no value is ever extrapolated.
    """
    __slots__ = ('window', 'samples')

    def __init__(self, window):
        self.window = window
        self.samples = deque()

    @property
    def latest(self):
        return self.samples[-1][1] if self.samples else None

    def add(self, stamp, value):
        samples = self.samples
        if value is None:
            samples.clear()
            return
        if samples and stamp < samples[-1][0]:
            stamp = samples[-1][0]
        samples.append((stamp, value))
        self._drop(stamp - self.window)

    def _drop(self, start):
        samples = self.samples
        while len(samples) > 1 and samples[1][0] <= start:
            samples.popleft()

    def value(self, now):
        samples = self.samples
        if not samples:
            return None
        window = self.window
        end = max(now, samples[-1][0])
        start = end - window
        self._drop(start)
        total = span = 0.0
        for (stamp, value), (following, _) in zip(samples, chain(islice(samples, 1, None), ((end, None),))):
            held = min(following, stamp + window) - max(stamp, start)
            if held > 0:
                total += value * held
                span += held
        return total / span if span > 0 else samples[-1][1]


class Hold:
    """Quantized text value that changes only beyond a hysteresis band and at most every TEXT_PERIOD_S. Back to zero it
    goes as soon as zero is nearest: a speed never comes from the other side, and would stay at 1 km/h in a parked car."""
    __slots__ = ('step', 'margin', 'value', 'at')

    def __init__(self, step, margin):
        self.step, self.margin = step, margin
        self.value = self.at = None

    def update(self, value, now):
        if value is None:
            self.value = None
        elif self.value is None or now - self.at >= TEXT_PERIOD_S and (
                abs(value - self.value) > self.step / 2 + self.margin or self.value and abs(value) < self.step / 2):
            # + 0.0 turns -0.0 into 0.0, so a level G reads +0.00 instead of alternating signs.
            self.value = round(value / self.step) * self.step + 0.0
            self.at = now
        return self.value


class View:
    """Telemetry look-alike: smoothed channels, every other attribute from the raw telemetry."""

    def __init__(self, raw):
        self._raw = raw

    def __getattr__(self, name):
        return getattr(self._raw, name)


class Readouts:
    def __init__(self, tm):
        self._averages = {name: Average(c.window_s) for name, c in CHANNELS.items() if c.window_s}
        self._holds = {name: Hold(c.step, c.margin) for name, c in CHANNELS.items()}
        self.gauge, self.shown = View(tm), View(tm)
        self._source = None

    def add(self, stamp, data):
        """Feed one sensor sample with the time it was measured."""
        for key, value in data.items():
            average = self._averages.get(key)
            if average is not None:
                average.add(stamp, value)

    def refresh(self, tm, now):
        """Once per frame: `gauge` for bars and needles, `shown` for numbers."""
        gauge, shown = self.gauge, self.shown
        gauge._raw = shown._raw = tm
        restarted = set()
        if tm.speed_source != self._source:
            # GNSS and OBD speed are different readings: show the switch at once.
            self._source = tm.speed_source
            restarted.add('speed')
        for name, average in self._averages.items():
            raw = getattr(tm, name)
            if raw is None:
                average.add(now, None)
            elif average.latest != raw:
                # Set outside the sensor stream: start over from the current value.
                average.add(now, None)
                average.add(now, raw)
                restarted.add(name)
            setattr(gauge, name, average.value(now))
        for name in DERIVED:
            # Reuse Telemetry's own source selection and formulas on the averaged inputs.
            setattr(gauge, name, getattr(Telemetry, name).fget(gauge))
        for name, hold in self._holds.items():
            if name in restarted or DERIVED.get(name, set()) & restarted:
                hold.value = None
            setattr(shown, name, hold.update(getattr(gauge, name), now))
