# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Read one explicitly selected legacy session; never infer closed use or PBs.

From the checkout: PYTHONPATH=src python3 -m glt.legacy --consent tests/fixtures/legacy/racebox-demo.*
Only the CLI summary is redacted. Keep replay() rows local and private.
"""

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Point:
    gps_utc: datetime | None
    lat_deg: float | None
    lon_deg: float | None
    speed_kmh: float | None


@dataclass(frozen=True, slots=True)
class CsvPoint(Point):
    received_utc: datetime | None
    itow_ms: int | None
    fix: str


@dataclass(frozen=True, slots=True)
class Comparison:
    csv: CsvPoint | None
    vbo: Point | None
    reason: str


@dataclass(frozen=True, slots=True)
class Lap:
    number: int
    time_s: float | None
    sectors_s: tuple[float | None, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class Obd:
    received_utc: datetime | None
    values: dict[str, float]
    reason = "obd"


@dataclass(frozen=True, slots=True)
class Attachment:
    reason: str


class _FormatError(ValueError):
    """Fixed diagnostic safe to print; parser and OS exceptions may contain input."""


def _utc(text: str) -> datetime | None:
    if not text:
        return None
    stamp = datetime.fromisoformat(text)
    if stamp.utcoffset() != timedelta(0):
        raise _FormatError("expected UTC")
    return stamp


def _number(text: str) -> float | None:
    if not text:
        return None
    value = float(text)
    if not math.isfinite(value):
        raise _FormatError("nonfinite value")
    return value


def _rows(path: Path, required: set[str]) -> Iterator[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        names = reader.fieldnames or []
        if not required.issubset(names) or len(set(names)) != len(names):
            raise _FormatError("invalid CSV columns")
        for row in reader:
            if None in row or None in row.values():
                raise _FormatError("invalid CSV width")
            yield row


def _gps(path: Path) -> Iterator[CsvPoint]:
    columns = {"gps_utc", "received_utc", "fix", "itow_ms", "lat_deg", "lon_deg", "speed_kmh"}
    for row in _rows(path, columns):
        lat, lon = _number(row["lat_deg"]), _number(row["lon_deg"])
        if (lat is not None and abs(lat) > 90) or (lon is not None and abs(lon) > 180):
            raise _FormatError("invalid CSV position")
        yield CsvPoint(_utc(row["gps_utc"]), lat, lon, _number(row["speed_kmh"]),
                       _utc(row["received_utc"]), int(row["itow_ms"]) if row["itow_ms"] else None,
                       row["fix"])


def _vbo(paths: list[Path]) -> Iterator[Point]:
    for path in paths:
        with path.open(encoding="ascii") as stream:
            created = datetime.strptime(stream.readline().strip(), "File created on %d/%m/%Y at %H:%M:%S")
            if len(path.suffixes) == 2 and path.suffixes[0] != created.strftime(".%Y%m%d"):
                raise _FormatError("vbo_date_mismatch")
            columns = []
            for line in stream:
                if line.strip() == "[column names]":
                    columns = stream.readline().split()
                elif line.strip() == "[data]":
                    break
            else:
                raise _FormatError("missing VBO data section")
            if columns[:5] != ["sats", "time", "lat", "long", "velocity"]:
                raise _FormatError("invalid VBO columns")
            for line in stream:
                parts = line.split()
                if not parts:
                    continue
                if len(parts) != len(columns) or not re.fullmatch(r"[0-9]{6}\.[0-9]{3}", parts[1]):
                    raise _FormatError("invalid VBO row")
                stamp = datetime.combine(created.date(), time.fromisoformat(parts[1]), UTC)
                lat, lon = float(parts[2]) / 60, -float(parts[3]) / 60
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise _FormatError("invalid VBO position")
                yield Point(stamp, lat, lon, _number(parts[4]))


def _compare(path: Path, vbo_paths: list[Path]) -> Iterator[Comparison]:
    # Only strictly increasing 3D fixes with UTC were exported. Merge by GPS
    # time, not ordinal, so a missing point cannot offset the rest of the file.
    points = _vbo(vbo_paths)
    vbo = next(points, None)
    last = None
    for sample in _gps(path):
        stamp = sample.gps_utc
        if sample.fix != "3D":
            yield Comparison(sample, None, "not_3d" if sample.fix == "2D" else "no_fix")
        elif stamp is None:
            yield Comparison(sample, None, "missing_gps_utc")
        elif sample.lat_deg is None or sample.lon_deg is None:
            yield Comparison(sample, None, "missing_position")
        elif sample.speed_kmh is None:
            yield Comparison(sample, None, "missing_speed")
        elif last is not None and stamp <= last:
            yield Comparison(sample, None, "non_increasing_gps_utc")
        else:
            last = stamp
            # VBO truncates time to milliseconds and rounds minutes to 6 places.
            key = stamp.replace(microsecond=stamp.microsecond // 1000 * 1000)
            while vbo is not None and vbo.gps_utc < key:
                yield Comparison(None, vbo, "unmatched_vbo_time")
                vbo = next(points, None)
            if vbo is None or vbo.gps_utc != key:
                yield Comparison(sample, None, "missing_vbo_time" if vbo_paths else "csv_only")
                continue
            if (round(sample.lat_deg * 60, 6) / 60 != vbo.lat_deg or
                    round(-sample.lon_deg * 60, 6) / -60 != vbo.lon_deg):
                reason = "position_mismatch"
            elif round(sample.speed_kmh, 3) != vbo.speed_kmh:
                reason = "speed_mismatch"
            else:
                reason = "matched"
            yield Comparison(sample, vbo, reason)
            vbo = next(points, None)
    while vbo is not None:
        yield Comparison(None, vbo, "unmatched_vbo_time")
        vbo = next(points, None)


def _laps(path: Path) -> Iterator[Lap]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, strict=True)
        names = next(rows, [])
        # The final sector ends at the finish, even on a course without splits.
        if (len(names) < 3 or names[:2] != ["lap", "time_s"] or
                any(name != f"sector_{i}_s" for i, name in enumerate(names[2:], 1))):
            raise _FormatError("invalid lap columns")
        for row in rows:
            if not row:
                continue
            if len(row) != len(names):
                raise _FormatError("invalid lap width")
            elapsed = _number(row[1])
            sectors = tuple(_number(v) for v in row[2:])
            valid = elapsed is not None and elapsed > 0 and all(t is not None and t > 0 for t in sectors)
            yield Lap(int(row[0]), elapsed, sectors, "reference_lap" if valid else "invalid_lap")


_NAME = re.compile(r"(racebox-[^.]+)\.(csv|(?:[0-9]{8}\.)?vbo|laps\.csv|obd\.csv|advice\.txt)")


def replay(paths: Iterable[Path], *, consent: bool = False) -> Iterator[Comparison | Obd | Lap | Attachment]:
    """Stream CSV/VBO comparisons, then sparse OBD and reference laps, not a fused clock."""
    if consent is not True:
        raise PermissionError("explicit consent required")
    files = {}
    session = None
    for path in paths:
        match = _NAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            raise _FormatError("expected regular legacy files")
        stem, kind = match.groups()
        if kind in files or (session is not None and session != path.parent / stem):
            raise _FormatError("expected one session without duplicates")
        session = path.parent / stem
        files[kind] = path
    if not files:
        raise _FormatError("no input")
    if "csv" not in files:
        for kind in files:
            yield Attachment("orphan_" + ("vbo" if kind.endswith("vbo") else kind.split(".")[0]))
        return

    vbo_keys = sorted((k for k in files if k.endswith("vbo")), key=lambda k: (k != "vbo", k))
    yield from _compare(files["csv"], [files[k] for k in vbo_keys])
    if "obd.csv" in files:
        for row in _rows(files["obd.csv"], {"received_utc"}):
            received = _utc(row.pop("received_utc"))
            yield Obd(received, {k: _number(v) for k, v in row.items() if v})
    if "laps.csv" in files:
        yield from _laps(files["laps.csv"])
    if "advice.txt" in files:
        yield Attachment("advice")  # Never read free text.


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--consent", action="store_true", help="confirm permission to read these files")
    parser.add_argument("files", type=Path, nargs="*")
    try:
        args, unknown = parser.parse_known_args(argv)
    except argparse.ArgumentError:
        parser.print_usage(sys.stderr)
        return 2
    if unknown or not args.consent or not args.files:
        parser.print_usage(sys.stderr)
        print("Provide --consent and the files for one authorized session.", file=sys.stderr)
        return 2
    counts = Counter()
    first = last = None
    try:
        for row in replay(args.files, consent=args.consent):
            counts[row.reason] += 1
            if isinstance(row, Comparison) and row.reason in ("matched", "csv_only"):
                first = first or row.csv
                last = row.csv
    except _FormatError as exc:
        print(exc, file=sys.stderr)
        return 2
    except (OSError, ValueError, csv.Error):
        print("Cannot read session. Check file names, columns, UTC dates and values.", file=sys.stderr)
        return 2
    summary = {"counts": counts}
    if first is not None:
        summary["gps_span_us"] = (last.gps_utc - first.gps_utc) // timedelta(microseconds=1)
        if first.received_utc is not None and last.received_utc is not None:
            summary["received_span_us"] = (last.received_utc - first.received_utc) // timedelta(microseconds=1)
    print(json.dumps(summary, sort_keys=True))
    return int(any(reason.startswith("orphan_") or reason.endswith(("_mismatch", "_vbo_time"))
                   for reason in counts))


if __name__ == "__main__":
    sys.exit(main())
