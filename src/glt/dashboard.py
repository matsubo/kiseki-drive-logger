# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Create an offline dashboard from synthetic replay, lap history and parked setup."""

import argparse
from importlib.resources import files
import json
import os
from pathlib import Path

from . import circuit, history, settings, street, touge
from .lap_session import load_laps
from .recording import RecordingError


_STEP_MS = 100


def _columns(frames):
    # One key per series, not per sample. Time is implicit on the shared replay clock.
    if not frames or any(f["t_ms"] != i * _STEP_MS for i, f in enumerate(frames)):
        raise ValueError("expected contiguous 10 Hz frames from time zero")
    return {k: [f[k] for f in frames] for k in frames[0] if k != "t_ms"}


def _street_payload():
    # Let Trip handle source loss, integrals and estimates. Store each differing
    # series only once. Without OBD, no displayed metric depends on the vehicle.
    base = _columns(street.demo_frames())
    profiles, changes, refs = {"both": {}}, [], {}
    for name, gps, obd, confirmed in (
        ("gps", True, False, True),
        ("off", False, False, True),
        ("obd", False, True, True),
        ("both_unknown", True, True, False),
        ("obd_unknown", False, True, False),
    ):
        columns = _columns(street.demo_frames(gps=gps, obd=obd, confirmed=confirmed))
        profiles[name] = {}
        for key, values in columns.items():
            if values == base[key]:
                continue
            identity = (type(values[0]), tuple(values))
            if identity not in refs:
                refs[identity] = len(changes)
                changes.append(values)
            profiles[name][key] = refs[identity]
    car = street.demo_vehicle()
    defaults = {"shift": car.shift_rpm, **settings.DISPLAY_DEFAULTS}
    for key, rule in (("coolant", car.coolant), ("oil", car.oil)):
        defaults[key] = [rule.high_c, rule.clear_c, rule.hold_ms]
    return {"street": base, "profiles": profiles, "changes": changes, "defaults": defaults,
            "units": settings.UNITS, "rates": settings.RATES, "limits": settings.LIMITS}


def _chart_storage(lap):
    """Count embedded plot readings, excluding the separate distance projection."""
    series = lap["channels"].values()
    return {
        "points": sum(len(run) for channel in series for run in channel["runs"]),
        "missing_ns": sum(lap["duration_ns"] - channel["stats"]["valid_ns"] for channel in series),
    }


def archive_payload(laps=None) -> dict:
    """Use the same chart, finding and coverage data for either viewer."""
    saved = history.demo_archive(laps)
    saved["storage"] = [_chart_storage(lap) for lap in saved["laps"]]
    return saved


def render_dashboard(*, workbench: bool = False, runtime: bool = False,
                     archive: Path | None = None, consent: bool = False) -> str:
    """Render an inert offline file or the local launcher's same-origin client."""
    if workbench and archive is not None:
        raise ValueError("workbench sessions must be selected in Library")
    if (archive is not None) != consent:
        raise ValueError("a saved pair and export consent must be supplied together")
    saved = archive_payload(load_laps(archive) if archive is not None else None)
    routes = [touge.demo_route(key) for key in ("ridge", "valley")]
    for route in routes:
        route["frames"] = _columns(route["frames"])
    payload = {"step_ms": _STEP_MS, **_street_payload(), "routes": routes, "archive": saved,
               "circuit": _columns(circuit.demo_frames()), "track": circuit.demo_track()}
    if workbench and runtime:
        payload["runtime"] = True
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    resources = files("glt")
    template = resources.joinpath("_dashboard.html").read_text(encoding="utf-8")
    for name in ("garage", "track", "touge", "history", "courses", "session"):
        script = resources.joinpath(f"_{name}.js").read_text(encoding="utf-8")
        template = template.replace(f"__{name.upper()}_SCRIPT__", script)
    client = resources.joinpath("_workbench.js").read_text(encoding="utf-8") if workbench else "null"
    template = template.replace("__WORKBENCH_SCRIPT__", client)
    template = template.replace("__CONNECTIONS__", "connect-src 'self'; " if workbench else "")
    return template.replace("__DEMO_DATA__", data)


def write_dashboard(path: str | Path, *, archive: Path | None = None, consent: bool = False):
    """Export synthetic data only. A qualified saved pair replaces just HISTORY."""
    html = render_dashboard(archive=archive, consent=consent)
    with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
        output.write(html)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--demo", required=True, action="store_true", help="use synthetic instrument data")
    parser.add_argument("--archive", type=Path, metavar="PATH", help="load a closed synthetic lap pair in HISTORY")
    parser.add_argument("--consent", action="store_true", help="allow embedding this pair's chart data in the HTML")
    parser.add_argument("--output", required=True, type=Path, help="new local HTML file")
    args = parser.parse_args()
    if args.output.suffix.lower() not in (".html", ".htm") or not args.output.parent.is_dir():
        parser.error("choose an HTML file in an existing directory")
    try:
        write_dashboard(args.output, archive=args.archive, consent=args.consent)
    except (RecordingError, ValueError):
        parser.error("use --archive PATH and --consent together with a closed, qualified synthetic lap pair")
    except FileExistsError:
        parser.error("output already exists; choose a new path")
    except OSError:
        parser.error("cannot create output file")


if __name__ == "__main__":
    main()
