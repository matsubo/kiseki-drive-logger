# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Read-only virtual playback of the R0 synthetic session envelope."""

import argparse
import json
from pathlib import Path

from ._timing import Timing


MS = 1_000_000


def _positive(value):
    return type(value) is int and value > 0


def _validate(record):
    session, layout, run = record["session"], record["layout"], record["run"]
    if record["schema"] != "glt.synthetic/1" or session["origin"] != "synthetic":
        raise ValueError("expected a glt.synthetic/1 fixture")
    if (run["algorithm"] != "directed-gates/1" or layout["coordinates"] != "local-east-north-mm"
            or layout["positive_side"] != "right"):
        raise ValueError("unsupported calculation or coordinates")
    for obj, keys in ((session, ("id", "driver_id", "vehicle_id", "owner_id", "custodian_id")),
                      (layout, ("course_id", "id", "direction")), (run, ("id",))):
        if not all(isinstance(obj[k], str) and obj[k] for k in keys):
            raise ValueError("incomplete provenance")
    if not all(map(_positive, (session["revision"], session["setup_revision"], layout["revision"],
                               run["policy_revision"], run["min_lap_ns"], run["rearm_mm"]))):
        raise ValueError("invalid revision or timing policy")
    if not isinstance(run["devices"], dict) or not run["devices"]:
        raise ValueError("missing GPS policy")
    for policy in run["devices"].values():
        if not _positive(policy["max_gap_ns"]) or not _positive(policy["max_speed_mm_s"]):
            raise ValueError("invalid GPS policy")
    previous_time = 0
    for kind, rows in (("gates", layout["gates"]), ("frames", record["frames"])):
        if not isinstance(rows, list) or not rows:
            raise ValueError("missing gates or frames")
        ids = set()
        for row in rows:
            if not isinstance(row["id"], str) or not row["id"] or row["id"] in ids:
                raise ValueError("invalid or duplicate reference")
            ids.add(row["id"])
            if kind == "frames":
                if type(row["t_ns"]) is not int or row["t_ns"] < previous_time:
                    raise ValueError("invalid sample timeline")
                previous_time = row["t_ns"]


def closed_use_verified(session, layout):
    use = session.get("closed_use")
    return (session.get("mode") == "CIRCUIT" and layout.get("approved_closed") is True
            and isinstance(use, dict) and use.get("confirmed_stopped") is True
            and use.get("position_matched") is True and use.get("course_id") == layout["course_id"]
            and use.get("layout_id") == layout["id"]
            and type(use.get("revision")) is int and use["revision"] == layout["revision"]
            and use.get("direction") == layout["direction"])


def replay(record, *, mode="REPLAY", speed=1, seek_ms=(), advance_ms=None, share_summary=False):
    """Seek on the recorded sample timeline, then advance by virtual playback time.

    t_ns is a global, nondecreasing virtual timeline even across clock epochs.
    With no positioning controls, play to the final sample. A rewind rebuilds
    the prefix, including the last usable point and each gate's rearm state.
    """
    if mode not in ("DEMO", "REPLAY") or not _positive(speed):
        raise ValueError("use DEMO or REPLAY with a positive integer speed")
    try:
        _validate(record)
        session, layout, run, frames = (record[k] for k in ("session", "layout", "run", "frames"))
        timing = Timing(layout, run)
    except (KeyError, TypeError) as exc:
        raise ValueError("malformed synthetic session") from exc
    allowed = closed_use_verified(session, layout)
    if not allowed:
        timing.exclude(frames[0], "unverified_closed_use")

    index = position = 0
    start = frames[0]["t_ns"]
    end = frames[-1]["t_ns"] - start

    def seek(target):
        nonlocal timing, index, position
        if not 0 <= target <= end:
            raise ValueError("seek outside recorded timeline")
        if allowed:
            if target < position:
                timing = Timing(layout, run)
                index = 0
            while index < len(frames) and frames[index]["t_ns"] <= start + target:
                timing.feed(frames[index])
                index += 1
        position = target

    for ms in seek_ms:
        seek(ms * MS)
    if advance_ms is not None:
        if advance_ms < 0:
            raise ValueError("negative advance")
        seek(min(end, position + advance_ms * MS * speed))
    elif not seek_ms:
        seek(end)

    completed = sum(lap["status"] == "COMPLETE" for lap in timing.laps)
    if share_summary:
        # Local preview only. Never project a field list or permissions from the file.
        return {"schema": "glt.synthetic-summary/1", "completed_laps": completed,
                "invalid_laps": sum(lap["status"] == "INVALID" for lap in timing.laps)}
    state = "RUNNING" if timing.active else "OUT"
    return {
        "schema": "glt.synthetic-result/1", "mode": mode, "origin": session["origin"],
        "session_id": session["id"], "revision": session["revision"], "run_id": run["id"],
        "algorithm": run["algorithm"], "policy_revision": run["policy_revision"],
        "course_id": layout["course_id"], "layout_id": layout["id"],
        "layout_revision": layout["revision"], "direction": layout["direction"],
        "speed": speed, "position_ns": position, "pb_eligible": False,
        "crossing_count": len(timing.crossings), "crossings": timing.crossings,
        "lap_state": state if allowed else "WITHHELD", "completed_laps": completed,
        "laps": timing.laps, "exclusions": timing.exclusions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--mode", type=str.upper, choices=("DEMO", "REPLAY"), default="REPLAY")
    parser.add_argument("--speed", type=int, default=1, help="positive virtual playback multiplier")
    parser.add_argument("--seek-ms", type=int, action="append", default=[],
                        help="absolute sample offset in ms; repeat to rewind")
    parser.add_argument("--advance-ms", type=int, help="advance this many virtual ms at --speed")
    parser.add_argument("--share-summary", action="store_true", help="preview only aggregate counts offline")
    args = parser.parse_args()
    try:
        with args.fixture.open(encoding="utf-8") as source:
            record = json.load(source)
        result = replay(record, mode=args.mode, speed=args.speed, seek_ms=args.seek_ms,
                        advance_ms=args.advance_ms, share_summary=args.share_summary)
    except OSError:
        parser.error("cannot read synthetic fixture")
    except (json.JSONDecodeError, UnicodeError):
        parser.error("expected UTF-8 JSON")
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
