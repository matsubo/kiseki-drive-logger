# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Directed finite gates and closed-loop timing on synthetic local XY samples."""

from datetime import UTC, datetime
from fractions import Fraction


NS = 1_000_000_000


def display_ms(ns: int | None) -> int | None:
    """Round signed nanoseconds once, to nearest millisecond with ties to even."""
    return None if ns is None else round(ns, -6) // 1_000_000


def point(value):
    return (isinstance(value, list) and len(value) == 2
            and all(type(v) is int and -(2**63) <= v < 2**63 for v in value))


def _utc(ns):
    seconds, nanos = divmod(ns, NS)
    date = datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%S")
    return f"{date}.{nanos:09d}Z" if nanos % 1_000_000 else f"{date}.{nanos // 1_000_000:03d}Z"


def _counter(value):
    return type(value) is int and 0 <= value < 2**63


def _sample_error(frame):
    if frame.get("quality") != "valid":
        return "bad_quality"
    if frame.get("utc_source") != "GPS" or not _counter(frame.get("gps_utc_ns")):
        return "no_gps_time"
    if not point(frame.get("xy_mm")):
        return "missing_position"
    if not isinstance(frame.get("device_id"), str) or not frame["device_id"]:
        return "missing_source"
    if not _counter(frame.get("epoch")) or not _counter(frame.get("seq")):
        return "missing_source"
    if not _counter(frame.get("rx_ns")):
        return "missing_receipt"


def _interval_error(a, b, policy):
    if a["epoch"] != b["epoch"]:
        return "epoch_change"
    if b["seq"] != a["seq"] + 1:
        return "sequence_gap"
    dt = b["gps_utc_ns"] - a["gps_utc_ns"]
    elapsed = b["t_ns"] - a["t_ns"]
    if min(dt, elapsed) <= 0:
        return "invalid_interval"
    if max(dt, elapsed) > policy["max_gap_ns"]:
        return "gap"
    dx = b["xy_mm"][0] - a["xy_mm"][0]
    dy = b["xy_mm"][1] - a["xy_mm"][1]
    if (dx * dx + dy * dy) * NS**2 > (dt * policy["max_speed_mm_s"])**2:
        return "speed"


class Gate:
    def __init__(self, spec, rearm_mm):
        self.id = spec["id"]
        start, end = spec["from"], spec["to"]
        if not point(start) or not point(end) or start == end:
            raise ValueError("invalid gate endpoints")
        self.x, self.y = start
        self.dx, self.dy = end[0] - self.x, end[1] - self.y
        self.length2 = self.dx**2 + self.dy**2
        self.rearm2 = rearm_mm**2 * self.length2
        self.armed = True

    def _side(self, p):
        # Signed right-hand distance times gate length; no square root or epsilon.
        return (p[0] - self.x) * self.dy - (p[1] - self.y) * self.dx

    def intersect(self, a, b):
        d0, d1 = self._side(a), self._side(b)
        if not self.armed:
            # The first fix after a break may already be well behind the line.
            behind = min(d0, d1)
            self.armed = behind < 0 and behind**2 >= self.rearm2
            if not self.armed:
                return None
        if (d0 < 0) == (d1 < 0):
            return None
        u = Fraction(-d0, d1 - d0)
        x = a[0] + u * (b[0] - a[0])
        y = a[1] + u * (b[1] - a[1])
        along = (x - self.x) * self.dx + (y - self.y) * self.dy
        if not 0 <= along <= self.length2:
            return (u, "outside_gate", None) if d0 < 0 else None
        if d0 >= 0:
            return u, "reverse", None
        self.armed = False
        return u, None, [float(x), float(y)]


class Timing:
    def __init__(self, layout, run):
        self.run = run
        self.gates = [Gate(spec, run["rearm_mm"]) for spec in layout["gates"]]
        self.previous = None
        self.receipts = {}
        self.crossings = []
        self.exclusions = []
        self.laps = []
        self.active = None

    def exclude(self, frame, reason, gate=None):
        event = {"frame": frame["id"], "reason": reason}
        if gate is not None:
            event["gate"] = gate
        self.exclusions.append(event)
        if self.active is not None and reason != "outside_gate":
            self.active.update(status="INVALID", reason=reason)
            self.active = None

    def feed(self, b):
        a = self.previous
        reason = _sample_error(b)
        if not reason and b["rx_ns"] < self.receipts.get(b["epoch"], -1):
            reason = "receipt_regression"
        if reason:
            self.exclude(b, reason)
            self.previous = None
            return
        self.receipts[b["epoch"]] = b["rx_ns"]
        policy = self.run["devices"].get(b["device_id"])
        self.previous = b if policy else None
        if a is not None and a["device_id"] != b["device_id"]:
            self.exclude(b, "source_change")
            return
        if not policy:
            self.exclude(b, "unknown_device")
            return
        if a is None:
            return
        reason = _interval_error(a, b, policy)
        if reason:
            self.exclude(b, reason)
            return

        hits = []
        for index, gate in enumerate(self.gates):
            hit = gate.intersect(a["xy_mm"], b["xy_mm"])
            if hit is not None:
                u, reason, xy = hit
                hits.append((u, index, reason, xy))
        for u, index, reason, xy in sorted(hits):
            gate = self.gates[index].id
            if reason:
                self.exclude(b, reason, gate)
                continue
            utc = a["gps_utc_ns"] + round(u * (b["gps_utc_ns"] - a["gps_utc_ns"]))
            self.crossings.append({
                "id": len(self.crossings) + 1, "gate": gate, "frames": [a["id"], b["id"]],
                "utc_ns": utc, "utc": _utc(utc), "u": float(u), "xy_mm": xy, "quality": "valid",
            })
            self._cross(index, utc, b)

    def _cross(self, index, utc, frame):
        number = len(self.crossings)
        lap = self.active
        if lap is not None:
            sector = len(lap["sectors"]) + 1
            elapsed = utc - self.crossings[lap["start_crossing"] - 1]["utc_ns"]
            previous = self.crossings[-2]
            if index != sector % len(self.gates):
                self.exclude(frame, "gate_order")
            elif utc <= previous["utc_ns"]:
                self.exclude(frame, "invalid_interval")
            elif index == 0 and elapsed < self.run["min_lap_ns"]:
                self.exclude(frame, "short_lap")
            else:
                lap["sectors"].append({"no": sector, "start_crossing": number - 1,
                                       "end_crossing": number, "elapsed_ns": utc - previous["utc_ns"]})
                if index == 0:
                    lap.update(status="COMPLETE", elapsed_ns=elapsed, end_crossing=number)
        if index == 0:
            self.active = {"no": len(self.laps) + 1, "status": "RUNNING", "start_crossing": number,
                           "elapsed_ns": None, "sectors": []}
            self.laps.append(self.active)
