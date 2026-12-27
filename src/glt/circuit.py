# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Ten-Hz offline CIRCUIT demo. No device, history store or wall clock."""

from bisect import bisect_right
from dataclasses import replace
from itertools import accumulate
from math import dist

from ._timing import display_ms
from .comparison import begin, demo_records


_MS = 1_000_000
_CARD_NS = 5000 * _MS


def _sector_comparison(record, history, completed):
    reference = begin(record, history, baseline="theoretical").sectors
    if not reference:
        return [None] * 3, [None] * 3
    bests = [display_ms(s.elapsed_ns) for s in reference]
    deltas = [display_ms(s.elapsed_ns - ref.elapsed_ns) for s, ref in zip(completed, reference, strict=True)]
    return bests, deltas


def _reading(lap, name, elapsed, digits=None):
    series = lap.channels.get(name)
    value = series.value_at(elapsed) if series else None
    return value if value is None or digits is None else round(value, digits)


def _instruments(lap, elapsed):
    return {
        "speed_kmh": _reading(lap, "speed_kmh", elapsed, 1),
        **{name: _reading(lap, name, elapsed) for name in (
            "rpm", "gear", "lat_g", "lon_g", "coolant_c", "oil_c", "intake_c", "throttle_pct",
        )},
    }


def _following(record):
    lap = record.lap
    return replace(record, lap=replace(lap, number=lap.number + 1),
                   start_ns=record.start_ns + lap.duration_ns, status="RUNNING")


def frames(current, history):
    """Play a confirmed three-sector synthetic lap, then repeat up to six seconds.

    On rollover the card holds the finished splits and their original references.
    All other live fields immediately use the new lap and its new pinned comparison.
    """
    lap = current.lap
    finish = lap.duration_ns
    following = _following(current)
    updated = [*history, current]
    completed = begin(following, updated, baseline="previous").sectors
    if len(completed) != 3:
        raise ValueError("expected a confirmed synthetic lap with three timed sectors")
    ends = list(accumulate(s.elapsed_ns for s in completed))
    splits = [display_ms(s.elapsed_ns) for s in completed]
    original_bests, original_deltas = _sector_comparison(current, history, completed)
    plan = begin(current, history)
    previous_ms = display_ms(begin(current, history, baseline="previous").total_ns)
    session = plan.bests.session
    improved = session is None or finish < session.elapsed_ns

    rows = []
    stop_ns = finish + min(finish, _CARD_NS + 1000 * _MS)
    step = 100 * _MS
    for record, start, stop in ((current, 0, finish), (following, finish, stop_ns)):
        if start:
            plan = begin(following, updated)
            session = plan.bests.session
            previous_ms = display_ms(finish)
            bests, deltas = _sector_comparison(following, updated, completed)
        else:
            bests, deltas = original_bests, original_deltas
        # Only the session comparison has a single, confirmed lap to replay.
        reference = next(r.lap for r in updated if r.ref == session.source) if session else None
        for tick in range(len(rows) * step, stop, step):
            elapsed = tick - start
            card = start != 0 and elapsed < _CARD_NS
            distance = lap.distance_at(elapsed)
            other = reference.distance_at(min(elapsed, reference.duration_ns)) if reference else None
            estimate = plan.at(record, distance) if distance is not None else None
            passed = bisect_right(ends, elapsed)
            rows.append({
                "t_ms": display_ms(tick), "lap": record.lap.number, "elapsed_ms": display_ms(elapsed),
                "previous_ms": previous_ms, "best_ms": display_ms(session.elapsed_ns) if session else None,
                "delta_ms": display_ms(estimate.delta_ns) if estimate else None,
                "predicted_ms": display_ms(estimate.predicted_ns) if estimate else None,
                "distance_m": round(distance, 6) if distance is not None else None,
                "reference_distance_m": round(other, 6) if other is not None else None,
                "sector": passed + 1,
                "splits_ms": splits.copy() if card else splits[:passed] + [None] * (3 - passed),
                "sector_bests_ms": (original_bests if card else bests).copy(),
                "sector_deltas_ms": original_deltas.copy() if card else deltas[:passed] + [None] * (3 - passed),
                "finish_ms": display_ms(finish) if card else None, "finish_best": card and improved,
                **_instruments(lap, elapsed),
            })
    return rows


def demo_frames() -> list[dict]:
    """Lap 4 versus 3, including the lap 5 rollover on a continuous 100 ms grid."""
    rows = frames(*demo_records())
    # An independent test receiver, not the centerline/timing source. Never
    # derive a position or speed from these scripted quality changes.
    signal = iter(((0, 3, 18, .36), (12000, 3, 12, .88), (19000, 0, 3, None),
                   (22000, 3, 15, .47), (40000, None, None, None),
                   (43000, 3, 11, 1.05), (51000, 3, 17, .42)))
    next_change = next(signal)
    for row in rows:
        if next_change and row["t_ms"] >= next_change[0]:
            _, fix, satellites, accuracy = next_change
            next_change = next(signal, None)
        row.update(fix=fix, satellites=satellites, accuracy_m=accuracy)
        if 30000 <= row["t_ms"] < 32000:  # display-only IMU dropout in the demo
            row["lat_g"] = row["lon_g"] = None
    return rows


def _stint(current, history):
    # The final five seconds of the preceding trace form the approach to S/F.
    # Use it as an earlier run, not an already completed lap in a new slot.
    prior = history[-1].lap
    bests = begin(current, history).bests
    approach = [{"distance_m": round(prior.distance_at(t), 6), **_instruments(prior, t)}
                for t in range(prior.duration_ns - _CARD_NS, prior.duration_ns, 100 * _MS)]
    return {
        "approach": approach, "timed_ms": display_ms(current.lap.duration_ns),
        "day_ms": display_ms(bests.day.elapsed_ns), "historical_ms": display_ms(bests.historical.elapsed_ns),
    }


def _course(length_m):
    """Round the corners of a fictional CCW route, then station the drawn polyline."""
    start = (200, 0)
    corners = [start, (380, 0), (380, 85), (264, 96), (270, 143), (353, 184),
               (282, 248), (210, 242), (174, 151), (103, 224), (37, 197),
               (0, 111), (49, 51), (111, 119), (150, 90), (85, 0), start]
    line = [(0, *start)]

    def append(point):
        s, x, y = line[-1]
        line.append((s + dist((x, y), point), *point))

    for a, b, c in zip(corners, corners[1:], corners[2:]):
        # Quadratic fillets use a third of each adjoining straight.
        for i in range(13):
            t = i / 12
            append(tuple(y + ((x - y) * (1 - t)**2 + (z - y) * t**2) / 3
                         for x, y, z in zip(a, b, c)))
    append(start)
    scale = length_m / line[-1][0]
    return [[round(v * scale, 4) for v in row] for row in line]


def _summary(record):
    lap = record.lap
    sectors = begin(_following(record), [record], baseline="previous").sectors
    if not sectors:
        raise ValueError("expected a completed, eligible demo lap")
    speed = lap.channels["speed_kmh"]
    stats = speed.stats(lap.duration_ns)
    return {
        "lap": lap.number, "duration_ms": display_ms(lap.duration_ns),
        "splits_ms": [display_ms(s.elapsed_ns) for s in sectors],
        "stats_kmh": {name: None if value is None else round(value, 1) for name, value in
                      (("min", stats.minimum), ("avg", stats.average), ("max", stats.maximum))},
        "speed": [[[p.t_ns / _MS, p.value] for p in run] for run in speed.plot(lap.duration_ns)],
    }


def demo_track() -> dict:
    """Unfold each summary only after its lap number is below the running one."""
    current, history = demo_records()
    ends = current.envelope["layout"]["sector_ends_m"]
    return {
        "length_m": ends[-1], "gates_m": [0, *ends[:-1]], "line": _course(ends[-1]),
        "laps": [_summary(record) for record in (*history, current)],
        "stint": _stint(current, history),
    }
