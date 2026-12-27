# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline comparison of already-confirmed laps. No hardware, history or PB access.

Times are integer ns relative to the start gate. Pass bracketing samples for
boundary integration, not wall-clock times. distance_m must be a projection on
the same versioned course centerline in both laps, never odometer distance.
"""

import argparse
from bisect import bisect_left
from dataclasses import asdict, dataclass
from importlib.resources import files
from itertools import groupby, pairwise
import json
from math import isfinite
from operator import attrgetter
import os
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Sample:
    t_ns: int
    value: float | None
    source: str = "recorded"
    epoch: int = 0
    quality: str = "valid"


@dataclass(frozen=True, slots=True)
class Stats:
    minimum: float | None
    average: float | None
    maximum: float | None
    valid_ns: int
    coverage: float | None
    shares: dict[int, float]


class Series:
    """A single recorded channel; breaks are explicit and never filled."""

    def __init__(self, samples, max_gap_ns: int, *, discrete=False):
        if type(max_gap_ns) is not int or max_gap_ns <= 0:
            raise ValueError("expected a positive maximum gap")
        self.samples = tuple(samples)
        self.max_gap_ns = max_gap_ns
        self.discrete = discrete
        self._runs = []
        self._progress_index = None
        previous = None
        for p in self.samples:
            if type(p.t_ns) is not int or (previous and p.t_ns < previous.t_ns):
                raise ValueError("expected ordered, lap-relative nanoseconds")
            if p.value is not None and (type(p.value) not in (float, int) or not isfinite(p.value)):
                raise ValueError("expected a finite reading or None")
            if p.value is not None and p.quality == "valid":
                if (not previous or previous.value is None or previous.quality != "valid"
                        or p.source != previous.source or p.epoch != previous.epoch
                        or not 0 < p.t_ns - previous.t_ns <= max_gap_ns):
                    self._runs.append([])
                self._runs[-1].append(p)
            previous = p

    def value_at(self, t_ns: int):
        """Actual nearest observation; earlier on ties, previous only for gear."""
        run_index = bisect_left(self._runs, t_ns, key=lambda run: run[-1].t_ns)
        if run_index == len(self._runs):
            return None
        run = self._runs[run_index]
        if t_ns < run[0].t_ns:
            return None
        i = bisect_left(run, t_ns, key=attrgetter("t_ns"))
        if run[i].t_ns == t_ns:
            return run[i].value
        a, b = run[i - 1], run[i]
        return a.value if self.discrete or t_ns - a.t_ns <= b.t_ns - t_ns else b.value

    def stats(self, duration_ns: int) -> Stats:
        """Extrema of observations; integrate only covered parts of valid pairs."""
        if duration_ns <= 0:
            raise ValueError("expected a positive lap duration")
        count = valid = 0
        low = high = None
        area = 0.0
        held = {}
        for run in self._runs:
            for p in run:
                if 0 <= p.t_ns <= duration_ns:
                    count += 1
                    low = p.value if low is None else min(low, p.value)
                    high = p.value if high is None else max(high, p.value)
            for a, b in pairwise(run):
                left, right = max(0, a.t_ns), min(duration_ns, b.t_ns)
                width = right - left
                if width <= 0:
                    continue
                valid += width
                if self.discrete:
                    held[a.value] = held.get(a.value, 0) + width
                else:
                    # Mean of the clipped linear segment = height at its midpoint.
                    fraction = (left + right - 2 * a.t_ns) / (2 * (b.t_ns - a.t_ns))
                    area += width * (a.value + fraction * (b.value - a.value))
        if not count:
            return Stats(None, None, None, 0, None, {})
        average = area / valid if not self.discrete and count >= 2 and valid else None
        return Stats(low, average, high, valid, valid / duration_ns,
                     {gear: ns / valid for gear, ns in held.items()})

    def plot(self, duration_ns: int, columns: int | None = None):
        """In-lap segments. Keep first, minimum, maximum and last per column."""
        for run in self._runs:
            points = (p for p in run if 0 <= p.t_ns <= duration_ns)
            if columns is None or self.discrete:
                line = list(points)
            else:
                line = []
                for _, group in groupby(points, lambda p: min(columns - 1, p.t_ns * columns // duration_ns)):
                    bucket = list(group)
                    extrema = {0, len(bucket) - 1, min(range(len(bucket)), key=lambda i: bucket[i].value),
                               max(range(len(bucket)), key=lambda i: bucket[i].value)}
                    line.extend(bucket[i] for i in sorted(extrema))
            if line:
                yield line


@dataclass(frozen=True, slots=True)
class Lap:
    number: int
    duration_ns: int
    channels: dict[str, Series]
    synthetic: bool = False

    def __post_init__(self):
        if type(self.number) is not int or self.number <= 0 or type(self.duration_ns) is not int or not 0 < self.duration_ns < 2**53:
            raise ValueError("invalid lap number or duration")
        if "gear" in self.channels and not self.channels["gear"].discrete:
            raise ValueError("gear requires discrete=True")

    def progress(self):
        """Return only unambiguous, strictly increasing centerline progress."""
        distance = self.channels.get("distance_m")
        if not distance:
            return []
        lines = list(distance.plot(self.duration_ns))
        points = (p for line in lines for p in line)
        if any(a.value >= b.value for a, b in pairwise(points)):
            return []
        return lines

    def _bracket(self, x, key):
        # Keep one clipped index on the series, not on the mutable channel mapping.
        distance = self.channels.get("distance_m")
        if distance is None:
            return None
        index = distance._progress_index
        if index is None or index[0] != self.duration_ns:
            index = distance._progress_index = (self.duration_ns, self.progress())
        lines = index[1]
        i = bisect_left(lines, x, key=lambda line: key(line[-1]))
        if i == len(lines) or not key(lines[i][0]) <= x:
            return None
        line = lines[i]
        j = bisect_left(line, x, key=key)
        b = line[j]
        if key(b) == x:
            return b, b, 0
        a = line[j - 1]
        return a, b, (x - key(a)) / (key(b) - key(a))

    def time_at(self, distance_m: float) -> int | None:
        segment = self._bracket(distance_m, attrgetter("value"))
        if segment:
            a, b, fraction = segment
            return a.t_ns + round(fraction * (b.t_ns - a.t_ns))

    def distance_at(self, t_ns: int) -> float | None:
        """Project lap time onto the same centerline segments as time_at()."""
        segment = self._bracket(t_ns, attrgetter("t_ns"))
        if segment:
            a, b, fraction = segment
            return a.value + fraction * (b.value - a.value)


@dataclass(frozen=True, slots=True)
class Match:
    current_ns: int
    reference_ns: int

    @property
    def delta_ns(self):
        return self.current_ns - self.reference_ns


def compare_at_distance(current: Lap, reference: Lap, distance_m: float) -> Match | None:
    a, b = current.time_at(distance_m), reference.time_at(distance_m)
    return None if a is None or b is None else Match(a, b)


def _demo_lap(number, duration, variant):
    from ._demo import CHANNELS, MAX_GAP_NS, traces

    values = {}
    for t, row in traces(duration, variant):
        for key, value in row.items():
            quality = "missing" if value is None else "valid"
            values.setdefault(key, []).append(Sample(t, value, CHANNELS[key][0], quality=quality))
    channels = {key: Series(points, MAX_GAP_NS, discrete=key == "gear")
                for key, points in values.items()}
    return Lap(number, duration, channels, synthetic=True)


def demo_laps() -> tuple[Lap, Lap]:
    """A deterministic pair on the same synthetic 1,800 m centerline."""
    return _demo_lap(4, 72_840_000_000, 0), _demo_lap(3, 70_415_000_000, 1)


_CHANNELS = ("speed_kmh", "rpm", "gear", "boost_bar", "pedal_pct", "throttle_pct",
             "lon_g", "lat_g", "combined_g", "coolant_c", "oil_c", "intake_c")


def _pairs(lines):
    return [[[p.t_ns, p.value] for p in line] for line in lines]


def _payload(lap):
    channels = {}
    for key in _CHANNELS:
        s = lap.channels.get(key)
        if s is None:
            continue
        channel = {"runs": _pairs(s.plot(lap.duration_ns)), "stats": asdict(s.stats(lap.duration_ns))}
        if not s.discrete and len(s.samples) > 4096:
            channel["plot"] = _pairs(s.plot(lap.duration_ns, 1024))
        channels[key] = channel
    return {"number": lap.number, "duration_ns": lap.duration_ns, "synthetic": lap.synthetic,
            "progress": _pairs(lap.progress()), "channels": channels}


def write_report(path: str | Path, lap: Lap, reference: Lap | None = None):
    """Create one private HTML file. No source names, UTC, coordinates or history."""
    laps = [_payload(lap)]
    if reference is not None:
        laps.append(_payload(reference))
    data = json.dumps({"laps": laps}, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    template = files("glt").joinpath("_report.html").read_text(encoding="utf-8")
    with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        output.write(template.replace("__LAP_DATA__", data))


def main():
    parser = argparse.ArgumentParser(description="Create a standalone offline lap comparison", allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="use two synthetic laps")
    source.add_argument("--session", type=Path, help="read an existing GLT synthetic lap pair")
    parser.add_argument("--record-dir", type=Path, help="record --demo in an existing private directory first")
    parser.add_argument("--output", required=True, type=Path, help="new local HTML file")
    args = parser.parse_args()
    if args.record_dir and not args.demo:
        parser.error("--record-dir requires --demo")
    if os.path.lexists(args.output):
        parser.error("output already exists; choose a new path")
    if args.output.suffix.lower() not in (".html", ".htm") or not args.output.parent.is_dir():
        parser.error("choose an HTML file in an existing directory")
    if args.session or args.record_dir:
        from .lap_session import load_laps, record_demo
        from .recording import RecordingError

        try:
            path = args.session
            if args.record_dir:
                path = record_demo(args.record_dir)
                print(path)
            laps = load_laps(path)
        except RecordingError as exc:
            parser.error(f"session unavailable: {exc.reason}")
        except ValueError:
            parser.error("expected a closed, qualified GLT synthetic lap pair")
    else:
        laps = demo_laps()
    try:
        write_report(args.output, *laps)
    except FileExistsError:
        parser.error("output already exists; choose a new path")
    except OSError:
        parser.error("cannot create output file")


if __name__ == "__main__":
    main()
