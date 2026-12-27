# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Lap-start selection and same-centerline predictions for synthetic laps only.

Use begin(current, history) once at the start, then plan.at(current, metres).
Pass the current RUNNING prefix (or a completed lap for offline inspection).
The caller provides one adopted calculation per historical lap. No PB writes.
"""

import argparse
from dataclasses import dataclass, field, replace
from itertools import pairwise
import json
from math import isfinite

from .analysis import Lap, Series, compare_at_distance, demo_laps
from .replay import closed_use_verified


_BASELINES = ("session", "historical", "previous", "theoretical", "selected")


@dataclass(frozen=True, order=True, slots=True)
class LapRef:
    session_id: str
    revision: int
    run_id: str
    number: int


@dataclass(frozen=True, slots=True)
class LapRecord:
    """An analysis lap and its frozen glt.synthetic/1 session/layout/run metadata.

    start_ns is on a common virtual timeline across sessions, not a device tick.
    day is the driving day assigned at session start, not the lap's UTC date.
    Layout additionally supplies timing_revision, centerline_revision and ordered
    sector_ends_m including the finish. Only COMPLETE laps can be references.
    """
    lap: Lap
    envelope: dict
    start_ns: int
    day: str | None
    status: str

    @property
    def ref(self):
        session = self.envelope["session"]
        return LapRef(session["id"], session["revision"], self.envelope["run"]["id"], self.lap.number)


def _known(value):
    return isinstance(value, str) and value.strip().lower() not in ("", "unknown")


def _scope(record):
    data = record.envelope
    if (data.get("schema") != "glt.synthetic/1" or record.lap.synthetic is not True
            or type(record.start_ns) is not int or record.start_ns < 0):
        return None
    session, layout, run = (data.get(k) for k in ("session", "layout", "run"))
    if not all(isinstance(part, dict) for part in (session, layout, run)):
        return None
    identity = (session.get("driver_id"), session.get("vehicle_id"), layout.get("course_id"),
                layout.get("id"), layout.get("direction"), run.get("algorithm"))
    revisions = (layout.get("revision"), layout.get("timing_revision"), layout.get("centerline_revision"))
    if (session.get("origin") != "synthetic" or not all(map(_known, (*identity, session.get("id"), run.get("id"))))
            or not all(type(r) is int and r > 0 for r in (*revisions, session.get("revision")))
            or not closed_use_verified(session, layout)):
        return None
    ends = layout.get("sector_ends_m")
    if not isinstance(ends, (list, tuple)) or not ends:
        return None
    previous = 0
    for end in ends:
        if type(end) not in (int, float) or not previous < end < float("inf"):
            return None
        previous = end
    return identity, revisions, tuple(ends)


@dataclass(frozen=True, slots=True)
class Best:
    source: LapRef
    elapsed_ns: int


@dataclass(frozen=True, slots=True)
class Bests:
    session: Best | None = None
    day: Best | None = None
    historical: Best | None = None


@dataclass(frozen=True, slots=True)
class Sector:
    source: LapRef
    end_m: float
    elapsed_ns: int
    _start_ns: int = field(repr=False)
    _curve: Lap = field(repr=False)


@dataclass(frozen=True, slots=True)
class Estimate:
    current_ns: int
    reference_ns: int
    delta_ns: int
    predicted_ns: int


@dataclass(frozen=True, slots=True)
class Comparison:
    baseline: str
    bests: Bests
    sectors: tuple[Sector, ...]
    _target: tuple | None = field(repr=False)

    @property
    def total_ns(self):
        return sum(s.elapsed_ns for s in self.sectors) if self.sectors else None

    def at(self, current: LapRecord, distance_m: float) -> Estimate | None:
        """Use only the pinned source of this sector. Missing evidence means no prediction."""
        if (not self.sectors or current.status not in ("RUNNING", "COMPLETE")
                or type(distance_m) not in (int, float) or not 0 <= distance_m <= self.sectors[-1].end_m):
            return None
        scope = _scope(current)
        if not scope or (current.ref, current.start_ns, current.day, scope) != self._target:
            return None
        prefix = 0
        for sector in self.sectors:
            if distance_m <= sector.end_m:
                match = compare_at_distance(current.lap, sector._curve, distance_m)
                if match is None:
                    return None
                reference = prefix + match.reference_ns - sector._start_ns
                delta = match.current_ns - reference
                return Estimate(match.current_ns, reference, delta, self.total_ns + delta)
            prefix += sector.elapsed_ns


def _history(current, history, scope):
    for past in history:
        if (past.status != "COMPLETE" or _scope(past) != scope
                or past.start_ns + past.lap.duration_ns > current.start_ns):
            continue
        if past.ref.session_id == current.ref.session_id and (
                past.ref.number >= current.ref.number or past.ref.run_id != current.ref.run_id
                or past.ref.revision != current.ref.revision):
            continue
        times = tuple(past.lap.time_at(m) for m in (0, *scope[2]))
        if (times[0] == 0 and times[-1] == past.lap.duration_ns and None not in times
                and all(a < b for a, b in pairwise(times))):
            yield past, times


def begin(current: LapRecord, history, *, baseline="session", selected: LapRef | None = None) -> Comparison:
    """Freeze Q11's reference and Q15's three separate bests as of this start."""
    if baseline not in _BASELINES or (baseline == "selected") != (selected is not None):
        raise ValueError("choose a baseline; only selected requires a lap reference")
    scope = _scope(current)
    if not scope or current.status not in ("RUNNING", "COMPLETE"):
        return Comparison(baseline, Bests(), (), None)
    target = current.ref, current.start_ns, current.day, scope
    candidates = sorted(_history(current, history, scope),
                        key=lambda row: (row[0].lap.duration_ns, row[0].start_ns, row[0].ref))
    session = next((row for row in candidates if row[0].ref.session_id == current.ref.session_id), None)
    day = next((row for row in candidates if _known(current.day) and row[0].day == current.day), None)
    historical = candidates[0] if candidates else None

    def best(row):
        return Best(row[0].ref, row[0].lap.duration_ns) if row else None

    bests = Bests(best(session), best(day), best(historical))
    if baseline == "previous":
        selected = replace(current.ref, number=current.ref.number - 1)
    if baseline in ("previous", "selected"):
        choice = next((row for row in candidates if row[0].ref == selected), None)
    else:
        choice = session if baseline == "session" else historical

    sectors, curves = [], {}
    if choice:
        for i, end in enumerate(scope[2]):
            if baseline == "theoretical":
                choice = min(candidates, key=lambda row: row[1][i + 1] - row[1][i])
            source, times = choice
            if source.ref not in curves:
                # Keep only the distance series, not mutable channel mappings or all history.
                distance = source.lap.channels["distance_m"]
                frozen = Series(distance.samples, distance.max_gap_ns)
                curves[source.ref] = replace(source.lap, channels={"distance_m": frozen})
            sectors.append(Sector(source.ref, end, times[i+1] - times[i], times[i], curves[source.ref]))
    return Comparison(baseline, bests, tuple(sectors), target)


def demo_records():
    """The report's synthetic pair, with the same explicitly closed 1,800 m course."""
    current, previous = demo_laps()
    envelope = {
        "schema": "glt.synthetic/1",
        "session": {
            "id": "demo", "revision": 1, "origin": "synthetic", "driver_id": "virtual-driver",
            "vehicle_id": "virtual-car", "mode": "CIRCUIT",
            "closed_use": {"confirmed_stopped": True, "position_matched": True,
                           "course_id": "virtual", "layout_id": "loop-1800", "revision": 1, "direction": "CCW"},
        },
        "layout": {"course_id": "virtual", "id": "loop-1800", "direction": "CCW", "revision": 1,
                   "approved_closed": True, "timing_revision": 1, "centerline_revision": 1,
                   "sector_ends_m": [600, 1200, 1800]},
        "run": {"id": "synthetic-pair", "algorithm": "glt.synthetic-pair/1"},
    }
    prior = LapRecord(previous, envelope, 0, "demo-day", "COMPLETE")
    return LapRecord(current, envelope, previous.duration_ns, "demo-day", "COMPLETE"), [prior]


def main():
    parser = argparse.ArgumentParser(description="Offline synthetic lap comparison; no PB updates")
    parser.add_argument("--demo", required=True, action="store_true")
    parser.add_argument("--baseline", choices=_BASELINES, default="session")
    parser.add_argument("--lap", type=int, help="past demo lap number, only with --baseline selected")
    parser.add_argument("--distance-m", type=float, default=900, help="centerline position in metres")
    args = parser.parse_args()
    if not isfinite(args.distance_m):
        parser.error("distance must be finite")
    if (args.baseline == "selected") != (args.lap is not None):
        parser.error("--baseline selected and --lap must be used together")
    current, history = demo_records()
    selected = replace(current.ref, number=args.lap) if args.lap is not None else None
    plan = begin(current, history, baseline=args.baseline, selected=selected)
    estimate = plan.at(current, args.distance_m)

    def summary(best):
        return {"lap": best.source.number, "elapsed_s": best.elapsed_ns / 1e9} if best else None

    print(json.dumps({
        "origin": "synthetic", "pb_eligible": False, "baseline": plan.baseline, "distance_m": args.distance_m,
        "bests": {k: summary(getattr(plan.bests, k)) for k in ("session", "day", "historical")},
        "sectors": [{**summary(s), "end_m": s.end_m} for s in plan.sectors],
        "reference_total_s": plan.total_ns / 1e9 if plan.total_ns else None,
        "current_s": estimate.current_ns / 1e9 if estimate else None,
        "reference_s": estimate.reference_ns / 1e9 if estimate else None,
        "delta_s": estimate.delta_ns / 1e9 if estimate else None,
        "predicted_s": estimate.predicted_ns / 1e9 if estimate else None,
    }, indent=2))


if __name__ == "__main__":
    main()
