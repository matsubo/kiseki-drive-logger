# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline speed and RPM status. All times use one monotonic clock, in ns.

A missing input means disconnected. On connection, fix reacquisition or ECU
recovery, start a new interval (since_ns); old readings cannot carry over.
None for fix/ecu_responding means no answer yet, not a negative answer.
"""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class Reading:
    value: float
    rx_ns: int
    max_age_ns: int


@dataclass(frozen=True, slots=True)
class GPS:
    since_ns: int
    fix: bool | None = None
    speed: Reading | None = None  # km/h


@dataclass(frozen=True, slots=True)
class OBD:
    since_ns: int
    ecu_responding: bool | None = None
    speed: Reading | None = None  # km/h
    rpm: Reading | None = None


@dataclass(frozen=True, slots=True)
class Value:
    source: str
    value: float | None
    reason: str | None = None

    @property
    def display(self) -> str:
        return "--" if self.value is None else f"{self.value:g}"


@dataclass(frozen=True, slots=True)
class Status:
    gps_speed: Value
    obd_speed: Value
    rpm: Value

    @property
    def speed(self) -> Value:
        """Prefer GPS for display; keep each channel's own reason when both fail."""
        if self.gps_speed.reason == "disconnected" and self.obd_speed.reason != "disconnected":
            return self.obd_speed
        if self.gps_speed.value is None and self.obd_speed.value is not None:
            return self.obd_speed
        return self.gps_speed

    @property
    def stopped(self) -> bool | None:
        """Instantaneous evidence only; absent or conflicting evidence is unknown."""
        gps, obd = self.gps_speed.value, self.obd_speed.value
        if gps is None:
            return None if obd is None else obd == 0
        if obd is not None and (gps == 0) != (obd == 0):
            return None
        return gps == 0


def _valid_ns(value: int) -> bool:
    return type(value) is int and value >= 0


def _channel(now_ns: int, device: GPS | OBD, sample: Reading | None) -> Value:
    if isinstance(device, GPS):
        source, ready, failure = "gps", device.fix, "no_fix"
    else:
        source, ready, failure = "obd", device.ecu_responding, "no_ecu"
    if ready is False:
        return Value(source, None, failure)
    if ready is None or sample is None:
        return Value(source, None, "not_received")
    if (ready is not True or not _valid_ns(now_ns) or not _valid_ns(device.since_ns)
            or not _valid_ns(sample.rx_ns) or not _valid_ns(sample.max_age_ns)
            or device.since_ns > now_ns or sample.rx_ns > now_ns):
        return Value(source, None, "invalid")
    if sample.rx_ns < device.since_ns:
        return Value(source, None, "not_received")
    if type(sample.value) not in (int, float) or not isfinite(sample.value) or sample.value < 0:
        return Value(source, None, "invalid")
    if now_ns - sample.rx_ns > sample.max_age_ns:
        return Value(source, None, "stale")
    return Value(source, sample.value)


def status(now_ns: int, *, gps: GPS | None = None, obd: OBD | None = None) -> Status:
    """Evaluate one snapshot without connecting, polling or retaining any state."""
    gps_speed = _channel(now_ns, gps, gps.speed) if gps else Value("gps", None, "disconnected")
    if obd is None:
        offline = Value("obd", None, "disconnected")
        return Status(gps_speed, offline, offline)
    return Status(gps_speed, _channel(now_ns, obd, obd.speed), _channel(now_ns, obd, obd.rpm))
