# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Local synthetic sector comparisons. No inference, external clients or sending."""

import argparse
from itertools import pairwise
import json
import os
from pathlib import Path
import sys

from ._timing import display_ms
from .analysis import demo_laps
from .lap_session import load_laps
from .recording import RecordingError


_GATES = (0, 600, 1200, 1800)  # Closed glt.synthetic-pair/1 centerline, metres.
_QUESTIONS = {
    "difference": "Compare the two synthetic laps over the same sector using only these aggregates. "
                  "Separate observed speed minima, calculated differences and unknowns. Do not infer causes.",
    "limits": "Using only these two synthetic same-sector aggregates, what can and cannot be concluded? "
              "Separate observations, calculations and unknowns. Do not infer causes.",
}


def _spans(lap):
    """Require uninterrupted progress and speed throughout each compared span."""
    speed = lap.channels.get("speed_kmh")
    if speed is None or lap.time_at(0) != 0 or lap.time_at(_GATES[-1]) != lap.duration_ns:
        return {}
    progress = lap.progress()
    runs = list(speed.plot(lap.duration_ns))
    times = [lap.time_at(m) for m in _GATES]
    spans = {}
    for sector, (start, end) in enumerate(pairwise(times), 1):
        if start is None or end is None or start >= end:
            continue
        if not any(line[0].t_ns <= start and end <= line[-1].t_ns for line in progress):
            continue
        run = next((r for r in runs if r[0].t_ns <= start and end <= r[-1].t_ns), None)
        if run is None:
            continue
        point = min((p for p in run if start <= p.t_ns <= end), key=lambda p: p.value, default=None)
        if point is None or point.value < 0:
            continue
        spans[sector] = {
            "lap": lap.number, "lap_duration_ns": lap.duration_ns, "start_ns": start, "end_ns": end,
            "duration_ms": display_ms(end - start), "minimum_ns": point.t_ns, "minimum_kmh": point.value,
        }
    return spans


def findings(laps):
    """Resolve only the supplied pair. References never leave this archive."""
    latest, prior = laps
    if latest.number == prior.number or not all(lap.synthetic is True for lap in laps):
        return []
    a, b = _spans(latest), _spans(prior)
    rows = []
    for primary, other in ((a, b), (b, a)):
        for sector, p in primary.items():
            if sector not in other:
                continue
            q = other[sector]
            delta_ns = (p["end_ns"] - p["start_ns"]) - (q["end_ns"] - q["start_ns"])
            rows.append({
                "revision": 1, "channel": "speed_kmh", "sector": sector,
                "bounds_m": [_GATES[sector-1], _GATES[sector]], "selected": p, "reference": q,
                "delta_ns": delta_ns, "delta_ms": display_ms(delta_ns),
            })
    return rows


def handoff(laps, *, lap=None, sector=1, question="difference"):
    """Whitelist aggregate scalars; no archive labels, source keys or graph references."""
    number = laps[0].number if lap is None else lap
    row = next((r for r in findings(laps) if r["selected"]["lap"] == number and r["sector"] == sector), None)
    if row is None or question not in _QUESTIONS:
        raise ValueError("selected comparison unavailable")
    aggregates = {}
    for alias in ("selected", "reference"):
        span = row[alias]
        aggregates[alias] = {"duration_s": (span["end_ns"] - span["start_ns"]) / 1e9,
                             "minimum_speed_kmh": round(span["minimum_kmh"], 3)}
    aggregates["selected_minus_reference"] = {
        "duration_s": row["delta_ns"] / 1e9,
        "minimum_speed_kmh": round(aggregates["selected"]["minimum_speed_kmh"] -
                                   aggregates["reference"]["minimum_speed_kmh"], 3),
    }
    return {"question": _QUESTIONS[question], "aggregates": aggregates}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true")
    source.add_argument("--session", type=Path, help="closed synthetic pair only")
    parser.add_argument("--lap", type=int, help="selected lap number (default: latest)")
    parser.add_argument("--sector", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--question", choices=_QUESTIONS, default="difference")
    parser.add_argument("--output", type=Path, help="new local file for manual Claude Code input")
    parser.add_argument("--consent", action="store_true", help="allow this file creation only")
    args = parser.parse_args()
    if args.consent != (args.output is not None):
        parser.error("--output and --consent must be used together")
    try:
        laps = demo_laps() if args.demo else load_laps(args.session)
        packet = handoff(laps, lap=args.lap, sector=args.sector, question=args.question)
        text = json.dumps(packet, allow_nan=False, indent=2) + "\n"
    except (ValueError, RecordingError, OSError):
        parser.error("a closed synthetic pair and comparable selected lap and sector are required")
    print("Manual Claude Code input only; not sent. Using Claude Code may send data externally.", file=sys.stderr)
    if args.output is None:
        sys.stdout.write(text)
        return
    try:
        with open(args.output, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
            out.write(text)
    except OSError:
        parser.error("cannot create private handoff; use a new local file")


if __name__ == "__main__":
    main()
