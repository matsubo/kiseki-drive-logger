# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Export one concluded synthetic session locally. No upload or input modification."""

import argparse
from collections import Counter
from contextlib import ExitStack
import csv
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from . import _position_export as maps
from .recording import Recorder, RecordingError, Sample, inspect_session, read_samples


_MS = 1_000_000
_DEFAULT = {"vbo", "gpx"}
_MAPS = _DEFAULT | {"kml", "kmz"}
_FORMATS = _MAPS | {"csv", "json", "zip"}
_FIELDS = ("device", "epoch", "seq", "t_ns", "rx_ns", "gps_utc_ns", "channel", "unit", "value", "quality")
_LAP_FIELDS = ("no", "status", "reason", "epoch", "start_ns", "end_ns", "elapsed_ns")


def _demo(directory):
    # Two deliberately timed laps, crossing UTC midnight at t=80 ms. Values
    # are fabricated WGS84 observations, never projected from the XY fixture.
    with Recorder(directory, "demo", vehicle_id="virtual", setup_revision=1, mode="CIRCUIT",
                  devices={"receiver": "GPS", "adapter": "OBD"}) as rec:
        for number, ticks in ((1, range(4)), (2, range(4, 7))):
            rec.start_lap(number, epoch=1, start_ns=ticks.start * 40 * _MS)
            for i in ticks:
                t = i * 40 * _MS
                rx = 10_000 * _MS + i * 10 * _MS
                utc = 946771199_920_000_000 + t
                for channel, unit, value in (("lat_deg", "deg", -1.25), ("lon_deg", "deg", 2.5 + i * 0.000004),
                                             ("fix", "D", 3), ("satellites", "count", 10),
                                             ("speed_kmh", "km/h", 36 + i), ("heading_deg", "deg", 90),
                                             ("alt_msl_m", "m", -2 + i)):
                    rec.append(Sample("receiver", 1, i + 1, t, rx, channel, unit, value, gps_utc_ns=utc))
                rec.append(Sample("adapter", 1, i + 1, t, rx, "rpm", "rpm", 1200 + i))
            rec.finish_lap(end_ns=t)
    return rec.path


def _bounds(pair):
    start, end = pair
    if not 0 <= start < end:
        raise ValueError("invalid time range")
    return start * _MS, end * _MS


def _checked_laps(info):
    if info["origin"] != "synthetic" or (info["state"], info["reason"]) not in (
            ("closed", "normal"), ("closed", "power_loss"), ("recovered", "interrupted")):
        raise ValueError("not a concluded synthetic recording")
    for lap in info["laps"]:
        a, b = lap.get("start_ns"), lap.get("end_ns")
        complete = lap["status"] == "COMPLETE" and lap["reason"] is None
        interrupted = lap["status"] == "INVALID" and lap["reason"] == info["reason"]
        if (lap["no"] <= 0 or not (complete or interrupted)
                or (a is not None and not all(type(x) is int and x >= 0 for x in (lap.get("epoch"), a)))
                or (b is not None and (not complete or type(b) is not int or b <= a))
                or (complete and a is not None and b is None)):
            raise ValueError("invalid recorded lap")
        yield lap, a, b, complete and b is not None


def _select(path, args, exclusions):
    info = inspect_session(path)
    start, end = _bounds(args.range_ms) if args.range_ms else (0, 2**63)
    epoch = None
    laps = []
    for lap, a, b, timed in _checked_laps(info):
        if args.lap is not None:
            if not timed or lap["no"] != args.lap:
                continue
            # A requested lap defines the sample slice even when redaction
            # prevents disclosure of its full duration.
            epoch, start, end = lap["epoch"], a, b + 1
        if timed:
            if not start <= a <= b < end or any(a < hi and lo <= b for lo, hi in exclusions):
                continue
        elif args.range_ms or exclusions or args.best:
            continue
        laps.append({**lap, "elapsed_ns": b - a if timed else None})
    if (args.lap is not None and epoch is None) or (args.best and not laps):
        raise ValueError("no eligible recorded lap")
    if args.best:
        chosen = min(laps, key=lambda lap: lap["elapsed_ns"])
        laps = [chosen]
        epoch, start, end = chosen["epoch"], chosen["start_ns"], chosen["end_ns"] + 1
    rows = [r for r in read_samples(path, include_missing=True)
            if (epoch is None or r.epoch == epoch) and start <= r.t_ns < end
            and not any(lo <= r.t_ns < hi for lo, hi in exclusions)]
    return info["snapshot"], rows, laps


def _scalars(rows, devices):
    # Only label devices visible in this selection. Never serialize the snapshot,
    # original identifiers, excluded intervals, or the source's aggregate counts.
    labels = {}
    for r in rows:
        if r.device_id not in labels:
            labels[r.device_id] = f"{devices[r.device_id].lower()}-{len(labels) + 1}"
        yield {"device": labels[r.device_id], "epoch": r.epoch, "seq": r.seq, "t_ns": r.t_ns,
               "rx_ns": r.rx_ns, "gps_utc_ns": r.gps_utc_ns, "channel": r.channel,
               "unit": r.unit, "value": r.value, "quality": r.quality}


def _csv(fields, rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        if any(isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) for v in row.values()):
            raise ValueError("unsafe spreadsheet field")
        writer.writerow(row)
    return output.getvalue().encode()


def _json(data):
    return json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()


def _archive(members):
    # ZipInfo defaults to a fixed timestamp, not the source file's mtime.
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, body in members.items():
            entry = ZipInfo(name)
            entry.external_attr = 0o600 << 16
            archive.writestr(entry, body, compress_type=ZIP_DEFLATED)
    return buffer.getvalue()


def _convert(formats, snapshot, rows, laps, exclusions, max_gap_ns):
    files, skipped = {}, {}
    if not rows:
        return files, {fmt: "no_retained_samples" for fmt in formats}
    devices = snapshot["devices"]
    if formats & _MAPS:
        groups = maps.segments(maps.positions(rows, devices), exclusions, max_gap_ns)
        if not groups:
            skipped.update({fmt: "no_valid_position" for fmt in formats & _MAPS})
        else:
            if "vbo" in formats:
                for i, run in enumerate(maps.vbo_runs(groups), 1):
                    files[f"part-{i:03}.vbo"] = maps.vbo(run)
                if not files:
                    skipped["vbo"] = "no_complete_3d_utc_frame"
            if "gpx" in formats:
                files["track.gpx"] = maps.gpx(groups)
            if formats & {"kml", "kmz"}:
                xml = maps.kml(groups)
                if "kml" in formats:
                    files["track.kml"] = xml
                if "kmz" in formats:
                    files["track.kmz"] = _archive({"doc.kml": xml})
    if "csv" in formats:
        files["samples.csv"] = _csv(_FIELDS, _scalars(rows, devices))
        files["laps.csv"] = _csv(_LAP_FIELDS, laps)
    if "json" in formats:
        files["session.json"] = _json({"schema": "glt.export/1", "origin": "synthetic",
                                      "setup_revision": snapshot["setup_revision"],
                                      "counts": Counter(r.channel for r in rows if r.value is not None),
                                      "samples": list(_scalars(rows, devices)), "laps": laps})
    if "zip" in formats:
        if files:
            members = {"session-1/" + name: data for name, data in files.items()}
            members["manifest.json"] = _json({"schema": "glt.bundle/1", "origin": "synthetic", "files": list(members)})
            files["bundle.zip"] = _archive(members)
        else:
            skipped["zip"] = "no_eligible_files"
    return files, skipped


def _verify(path, expected):
    data = path.read_bytes()
    if data != expected:
        raise ValueError("readback mismatch")
    if path.suffix in (".zip", ".kmz"):
        with ZipFile(io.BytesIO(data)) as archive:
            if archive.testzip() is not None:
                raise ValueError("bad archive")
    elif path.suffix in (".kml", ".gpx"):
        ET.fromstring(data)
    elif path.suffix == ".json":
        json.loads(data)
    elif path.suffix == ".csv":
        rows = csv.reader(io.StringIO(data.decode()), strict=True)
        width = len(next(rows))
        if any(len(row) != width for row in rows):
            raise ValueError("invalid CSV")
    elif path.suffix == ".vbo":
        rows = data.decode("ascii").split("[data]\r\n")[1].splitlines()
        if not rows or any(len(row.split()) != 7 for row in rows):
            raise ValueError("invalid VBO")


def _publish(folder, files):
    # Reserve the new name without replacing even an empty existing directory.
    with ExitStack() as cleanup:
        folder.mkdir(mode=0o700)
        cleanup.callback(folder.rmdir)
        for name, data in files.items():
            path = folder / name
            with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as dest:
                cleanup.callback(path.unlink)
                dest.write(data)
            _verify(path, data)
        cleanup.pop_all()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true", help="record a private synthetic midnight example")
    source.add_argument("--session", type=Path, help="existing concluded synthetic SQLite session")
    parser.add_argument("--consent", action="store_true", help="authorize local export of this session")
    parser.add_argument("--output", required=True, type=Path, help="new private directory")
    parser.add_argument("--formats", nargs="+", default=["vbo", "gpx"], help="vbo gpx kml kmz csv json zip, or all")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--lap", type=int, help="complete timed lap number")
    scope.add_argument("--best", action="store_true", help="shortest eligible retained lap, never a PB")
    scope.add_argument("--range-ms", nargs=2, type=int, metavar=("START", "END"), help="[start,end) on sample clock")
    parser.add_argument("--exclude-ms", action="append", nargs=2, type=int, default=[], metavar=("START", "END"),
                        help="hide [start,end) on every device; repeatable")
    parser.add_argument("--max-gap-ms", type=int, default=250, help="split position tracks above this gap (default 250)")
    try:
        args, unknown = parser.parse_known_args(argv)
        if unknown or (args.session and not args.consent):
            parser.error("select --demo or give --session with explicit --consent")
        formats = {fmt.lower() for option in args.formats for fmt in option.split(",")}
        if formats == {"all"}:
            formats = _FORMATS
        elif formats == {"zip"}:
            formats |= _DEFAULT
        if not formats <= _FORMATS or args.max_gap_ms <= 0:
            parser.error("invalid formats or position gap")
        folder = args.output.absolute()
        if os.path.lexists(folder) or folder.parent.resolve(strict=True) != folder.parent:
            parser.error("choose a new folder in an existing directory without symlinks")
        exclusions = [_bounds(pair) for pair in args.exclude_ms]
        with ExitStack() as stack:
            path = args.session or _demo(Path(stack.enter_context(TemporaryDirectory())).resolve())
            snapshot, rows, laps = _select(path, args, exclusions)
        files, skipped = _convert(formats, snapshot, rows, laps, exclusions, args.max_gap_ms * _MS)
        if files:
            _publish(folder, files)
    except (argparse.ArgumentError, ValueError, OSError, RecordingError, BadZipFile, ET.ParseError, csv.Error):
        parser.error("cannot export; check the session, selected interval, formats and destination")
    print(json.dumps({"files": list(files), "skipped": skipped, "samples": len(rows), "laps": len(laps)}, sort_keys=True))


if __name__ == "__main__":
    main()
