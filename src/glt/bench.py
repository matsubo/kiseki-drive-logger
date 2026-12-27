# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Small offline comparison, not a device or real-time throughput test.

Each stage has a fresh process. Input, drawing and subscriber cadence use
virtual time. Elapsed, CPU, append latency, peak RSS and recovery are measured
on the host. No display, network, hardware or existing library is used.
"""

from collections import Counter, deque
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

from .recording import Recorder, RecordingError, Sample, inspect_session, read_samples, recover
from .sensors import GPS, OBD, Reading, status


_PERIOD = 40_000_000
_CUT = 85  # ten ticks after the commit of ticks 1..75
_EXIT = 23


class Discrepancy(RuntimeError):
    """Fixed reason only; do not publish paths, identifiers or raw reports."""


def _reference(ticks):
    # Hand-derived 10 Hz window starts at 25 Hz, repeated every second.
    return {
        "speed_kmh": [n for n in range(1, ticks + 1) if n not in (7, 15)],
        "rpm": [n for n in range(1, ticks + 1) if n % 25 in (1, 4, 6, 9, 11, 14, 16, 19, 21, 24)],
        "coolant_c": list(range(1, ticks + 1, 25)),
        "lon_g": [],
    }


def _expected_counts(ticks):
    selected = sum(map(len, _reference(ticks).values()))
    # The missing speed packet and the duplicate cancel in the received total.
    return {"received": 4 * ticks, "input_gaps": 1, "duplicate": 1, "missing": 1,
            "off": ticks, "selected": selected, "thinned": 3 * ticks - selected - 2}


def check_sequences(rows, ticks):
    """Compare every scalar, not just totals or the final sequence."""
    expected = _reference(ticks)
    saved = {key: [] for key in expected}
    gaps = []
    for row in rows:
        device = "gps" if row.channel == "speed_kmh" else "obd"
        if row.channel not in saved or row.device_id != device or row.t_ns != (row.seq - 1) * _PERIOD:
            raise Discrepancy("source_or_clock")
        if row.value is None:
            gaps.append((row.channel, row.seq, row.quality))
        else:
            saved[row.channel].append(row.seq)
    if saved != expected or gaps != [("speed_kmh", 15, "no_fix")]:
        raise Discrepancy("sequence")
    return {key: values[-1] if values else None for key, values in saved.items()}


def _draw(pixels, state):
    # Rasterize speed and RPM bars on a reusable 320x180 monochrome surface.
    for top, value, scale in ((36, state.speed.value, 150), (108, state.rpm.value, 8000)):
        width = int(320 * (value or 0) / scale)
        line = bytes([200]) * width + bytes(320 - width)
        for y in range(top, top + 36):
            pixels[320 * y:320 * (y + 1)] = line


def _workload(rec, load, ticks):
    pixels = bytearray(320 * 180) if load != "recording" else None
    mailbox = deque(maxlen=1) if load == "combined" else None
    counts = Counter()
    draws = replaced = consumed = last_consumed = peak = 0
    last_t = None

    def submit(row):
        nonlocal peak, last_t
        before = perf_counter_ns()
        decision = rec.append(row)
        peak = max(peak, perf_counter_ns() - before)
        counts["received"] += 1
        counts[decision] += 1
        if decision == "selected":
            last_t = row.t_ns

    for n in range(1, ticks + 1):
        t = (n - 1) * _PERIOD
        gps = None if n == 7 else GPS(0, n != 15, Reading(40 + n % 70, t, _PERIOD))
        obd = OBD(0, True, rpm=Reading(1500 + n * 20, t, _PERIOD))
        state = status(t, gps=gps, obd=obd)
        if gps is None:
            counts["input_gaps"] += 1
        else:
            speed = Sample("gps", 1, n, t, t, "speed_kmh", "km/h", state.speed.value,
                           state.gps_speed.reason or "valid")
            submit(speed)
            if n == 12:
                submit(speed)
        submit(Sample("gps", 1, n, t, t, "lon_g", "g", 0.1))
        submit(Sample("obd", 1, n, t, t, "rpm", "rpm", state.rpm.value))
        submit(Sample("obd", 1, n, t, t, "coolant_c", "°C", 80))
        if pixels is not None:
            while draws < n * 30 // 25:
                _draw(pixels, state)
                draws += 1
        if mailbox is not None:
            # The virtual subscriber drains once per 400 ms for two seconds,
            # then stops. Publishing replaces the slot and never waits for it.
            replaced += bool(mailbox)
            mailbox.append((n, state))
            if n <= 50 and n % 10 == 0:
                last_consumed, latest = mailbox.pop()
                json.dumps({"speed": latest.speed.display, "rpm": latest.rpm.display})
                consumed += 1
    web = None if mailbox is None else {"consumed": consumed, "last_consumed_seq": last_consumed,
                                       "replaced": replaced, "pending": len(mailbox), "latest_seq": mailbox[0][0]}
    return {"counts": counts, "max_append_ns": peak, "draws": draws, "web": web, "last_t": last_t}


def _worker():
    root, load, count = sys.argv[1:]
    ticks = int(count)
    start, cpu = perf_counter_ns(), process_time_ns()
    with Recorder(Path(root), "run", vehicle_id="car", devices={"gps": "GPS", "obd": "OBD"},
                  mode="CIRCUIT", setup_revision=1, rates={("obd", "rpm"): 10, ("gps", "lon_g"): "OFF"}) as rec:
        rec.start_lap(1)
        result = _workload(rec, load, ticks)
        if ticks != _CUT:
            rec.finish_lap()
            rec.close()
        result.update(elapsed_ns=perf_counter_ns() - start, cpu_ns=process_time_ns() - cpu,
                      peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                      * (1 if sys.platform == "darwin" else 1024), last_commit=rec.last_committed_seq)
        print(json.dumps(result), flush=True)
        if ticks == _CUT:
            os._exit(_EXIT)  # No context manager cleanup or final commit.


def _case(load, interrupted):
    ticks = _CUT if interrupted else 100
    through = 75 if interrupted else ticks
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        proc = subprocess.run([sys.executable, "-B", "-c", "from glt.bench import _worker; _worker()",
                               root, load, str(ticks)], capture_output=True, timeout=8)
        if proc.returncode != (_EXIT if interrupted else 0):
            raise Discrepancy("worker_exit")
        result = json.loads(proc.stdout)
        counts = result.pop("counts")
        path = root / "run.sqlite3"
        recovery_ns = None
        if interrupted:
            start = perf_counter_ns()
            info = recover(path)
            recovery_ns = perf_counter_ns() - start
            if info["state"] != "recovered" or recover(path) != info:
                raise Discrepancy("recovery")
        else:
            info = inspect_session(path)
        rows = list(read_samples(path, include_missing=True))
    if counts != _expected_counts(ticks) or info["counts"] != _expected_counts(through):
        raise Discrepancy("accounting")
    last_seq = check_sequences(rows, through)
    if ({s["channel"]: s["last_committed_seq"] for s in info["streams"]} != last_seq
            or info["last_committed_seq"] != through or result.pop("last_commit") != through):
        raise Discrepancy("commit_marker")
    lap = "INVALID" if interrupted else "COMPLETE"
    if [r["status"] for r in info["laps"]] != [lap]:
        raise Discrepancy("lap")
    persisted = sum(row.value is not None for row in rows)
    loss_ms = (result.pop("last_t") - rows[-1].t_ns) // 1_000_000
    return {"load": load, "interrupted": interrupted, "virtual_ms": ticks * _PERIOD // 1_000_000,
            **counts, "persisted": persisted,
            "lost": counts["selected"] - persisted, "loss_ms": loss_ms, "last_seq": last_seq,
            "lap": lap, "recovery_ns": recovery_ns, **result}


def _gps_rates():
    rates = {}
    with TemporaryDirectory() as tmp:
        for mode, hz in (("STREET", 1), ("TOUGE", 10), ("CIRCUIT", 25)):
            with Recorder(Path(tmp).resolve(), mode, vehicle_id="car", devices={"gps": "GPS"},
                          setup_revision=1, mode=mode) as rec:
                for i in range(25):
                    t = i * _PERIOD
                    rec.append(Sample("gps", 1, i + 1, t, t, "speed_kmh", "km/h", i))
            windows = [row.t_ns * hz // 1_000_000_000 for row in read_samples(rec.path)]
            if windows != list(range(hz)):
                raise Discrepancy("gps_windows")
            rates[mode] = len(windows)
    return rates


def main():
    try:
        report = {"schema": "glt.synthetic-bench/1", "origin": "synthetic", "virtual_input_hz": 25,
                  "device_results": None, "battery": None, "free_ram": None, "gps_hz": _gps_rates(),
                  "workload": {"mode": "CIRCUIT", "rpm_hz": 10, "lon_g": "OFF", "draw_hz": 30,
                               "subscriber_period_ms": 400, "subscriber_stop_ms": 2000},
                  "cases": [_case(load, interrupted) for interrupted in (False, True)
                            for load in ("recording", "drawing", "combined")
                            if not (interrupted and load == "drawing")]}
    except (Discrepancy, RecordingError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        print(json.dumps({"error": "benchmark_unavailable"}))
        return 1
    print(json.dumps(report, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
