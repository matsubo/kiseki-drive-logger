# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Course geometry, live telemetry, gear estimation and lap timing."""

import bisect
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from typing import List, Optional, Tuple

from dm_core import HERE
import dm_data
from dm_vehicle import VEHICLE



# --------------------------------------------------------------- courses ----


class Course:
    def __init__(self, d: dict) -> None:
        self.id: str = d["id"]
        self.name: str = d.get("name_ja", d["name"])
        self.kind: str = d["kind"]
        self.note: str = d.get("note", "")
        self.prefecture: str = d.get("prefecture", "")
        self.public_road: bool = d.get("public_road", False)
        self.start_estimated: bool = d.get("start_estimated", False)
        self.sectors_estimated: bool = d.get("sectors_estimated", False)
        self.own: bool = d.get("own", False)  # 自分のコース (dm_own), not a bundled one.
        self.direction: str = d.get("direction", "")
        self.length_m: Optional[float] = d.get("length_m")
        self.sectors_m: List[float] = d.get("sectors_m", [])
        self.latlon: List[Tuple[float, float]] = [tuple(p) for p in d.get("points", [])]
        self.closed = self.kind == 'circuit'
        if not self.closed:
            self.road = d.get("road", "")
            self.restriction = d.get("restriction", "")
            self.endpoints = [label.strip() for label in self.note.split('→')]
        self.xy: List[Tuple[float, float]] = []
        self.cum: List[float] = []
        if self.latlon:
            self.lat0 = sum(p[0] for p in self.latlon) / len(self.latlon)
            self.lon0 = sum(p[1] for p in self.latlon) / len(self.latlon)
            self.kx = 111320 * math.cos(math.radians(self.lat0))
            self.xy = [self.local_point(*p) for p in self.latlon]
            closed = self.xy + [self.xy[0]] if self.closed else self.xy
            self.cum = [0.0]
            for (x0, y0), (x1, y1) in zip(closed, closed[1:]):
                self.cum.append(self.cum[-1] + math.hypot(x1 - x0, y1 - y0))
            self.length_m = self.cum[-1]

    def local_point(self, lat, lon):
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * 110540

    def _seg(self, s: float) -> Tuple[int, float]:
        s = s % self.cum[-1] if self.closed else min(self.length_m, max(0, s))
        i = min(bisect.bisect_right(self.cum, s) - 1, len(self.cum) - 2)
        seg_len = self.cum[i + 1] - self.cum[i]
        return i, (s - self.cum[i]) / seg_len if seg_len else 0.0

    def point_at(self, s: float) -> Tuple[float, float]:
        i, t = self._seg(s)
        (x0, y0), (x1, y1) = self.xy[i], self.xy[(i + 1) % len(self.xy)]
        return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t

    def latlon_at(self, s: float) -> Tuple[float, float]:
        i, t = self._seg(s)
        (a0, o0), (a1, o1) = self.latlon[i], self.latlon[(i + 1) % len(self.latlon)]
        return a0 + (a1 - a0) * t, o0 + (o1 - o0) * t

    def heading_at(self, s: float) -> float:
        """Compass heading in degrees (0 = north, clockwise)."""
        (x0, y0), (x1, y1) = self.point_at(s - 4), self.point_at(s + 4)
        return math.degrees(math.atan2(x1 - x0, y1 - y0)) % 360


@cache
def _bundled() -> Tuple[Course, ...]:
    roads = dm_data.current(dm_data.STORE, "roads")
    if roads.unread:
        raise roads.unread[0][1]
    rows = [*json.loads((HERE / "courses.json").read_text())["courses"], *roads.content[0]]
    return tuple(Course(d) for d in rows)


def load_courses() -> List[Course]:
    """The closed courses (courses.json), then the public roads (dm_data). Read once: nothing changes them."""
    return list(_bundled())


# -------------------------------------------------------------- gearing ----

def tire_circumference(size: str) -> float:
    """Outer circumference in metres from a size such as 195/45R17."""
    width, rest = size.split("/")
    aspect, rim = rest.split("R")
    diameter_mm = float(rim) * 25.4 + 2 * float(width) * float(aspect) / 100
    return math.pi * diameter_mm / 1000


@dataclass
class GearSetup:
    ratios: Tuple[float, ...] = VEHICLE.ratios
    final: float = VEHICLE.final
    tire: str = VEHICLE.tires[0]
    calib: float = 1.000
    tolerance: float = 0.06
    min_speed_kmh: float = 5.0
    hold_s: float = 0.15
    shift_rpm: int = VEHICLE.shift_rpm
    redline_rpm: int = VEHICLE.redline_rpm

    @property
    def circumference(self) -> float:
        return tire_circumference(self.tire)

    def overall_ratio(self, rpm: float, speed_kmh: float) -> float:
        """Gearbox ratio implied by rpm and road speed, after the calibration factor."""
        return rpm * self.circumference * 60 / (speed_kmh * 1000 * self.final) * self.calib


class GearEstimator:
    """Ratio match with a hold time; keeps the last gear while the ratio fits no gear (clutch, shifting)."""

    def __init__(self, setup: GearSetup) -> None:
        self.setup = setup
        self.gear = 0  # 0 = N
        self.pending: Optional[int] = None
        self.pending_since = 0.0
        self.ratio: Optional[float] = None
        self.error: Optional[float] = None

    def update(self, rpm: Optional[float], speed_kmh: Optional[float], now: float) -> int:
        su = self.setup
        candidate: Optional[int]
        if rpm is None or speed_kmh is None:
            self.pending = self.ratio = self.error = None
            self.gear = 0
            return 0
        if speed_kmh < su.min_speed_kmh:
            candidate, self.ratio, self.error = 0, None, None
        else:
            self.ratio = su.overall_ratio(rpm, speed_kmh)
            g = min(range(len(su.ratios)), key=lambda i: abs(self.ratio / su.ratios[i] - 1))
            self.error = self.ratio / su.ratios[g] - 1
            candidate = g + 1 if abs(self.error) <= su.tolerance else None
        if candidate is None or candidate == self.gear:
            self.pending = None
            return self.gear
        if candidate != self.pending:
            self.pending, self.pending_since = candidate, now
        elif now - self.pending_since >= su.hold_s:
            self.gear, self.pending = candidate, None
        return self.gear


# ------------------------------------------------------------ telemetry ----


def _max(peak, value):
    if value is None:
        return peak
    return value if peak is None else max(peak, value)


@dataclass
class Telemetry:
    # None = no data from the sensor (shown as "--"), never a made-up number
    rpm: Optional[float] = None
    speed_obd: Optional[float] = None
    coolant_c: Optional[float] = None
    oil_c: Optional[float] = None
    intake_c: Optional[float] = None
    voltage_v: Optional[float] = None
    map_kpa: Optional[float] = None
    baro_kpa: Optional[float] = None
    baro_estimated: bool = False
    throttle_pct: Optional[float] = None

    speed_gnss: Optional[float] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    heading: Optional[float] = None
    altitude_m: Optional[float] = None
    sats: Optional[int] = None
    fix: str = "NO FIX"
    hacc_m: Optional[float] = None
    sacc_kmh: Optional[float] = None  # receiver speed accuracy estimate (1 sigma)
    pdop: Optional[float] = None
    rate_hz: Optional[float] = None
    lat_g: Optional[float] = None  # + = accelerating to the right (right-hand turn)
    lon_g: Optional[float] = None  # + = accelerating
    vert_g: Optional[float] = None
    itow_ms: Optional[int] = None
    utc: Optional[datetime] = None
    roll_dps: Optional[float] = None
    pitch_dps: Optional[float] = None
    yaw_dps: Optional[float] = None
    # The RaceBox's raw fix bytes, recorded as received (`fix` is decoded from them).
    fix_status: Optional[int] = None
    fix_flags: Optional[int] = None
    coord_flags: Optional[int] = None

    gear: int = 0
    obd_connected: bool = False
    obd_multi: Optional[bool] = None  # rpm, MAP, speed and throttle read in one request
    obd_support: Optional[dict] = None  # {reading: whether the car has it}, those its bitmaps told of.
    racebox_connected: bool = False

    peak_rpm: Optional[float] = None
    peak_speed: Optional[float] = None
    peak_boost: Optional[float] = None
    peak_oil_c: Optional[float] = None
    peak_coolant_c: Optional[float] = None
    peak_intake_c: Optional[float] = None
    peak_lat_right: float = 0.0
    peak_lat_left: float = 0.0
    peak_accel: float = 0.0
    peak_brake: float = 0.0
    peak_total: float = 0.0
    g_trail: List[Tuple[float, float]] = field(default_factory=list)

    @property
    def gnss_fix(self) -> bool:
        return self.fix in ("2D", "3D")

    @property
    def lap_fix(self) -> bool:
        return self.gnss_fix and self.hacc_m is not None and 0 <= self.hacc_m <= 2.5

    @property
    def speed(self) -> Optional[float]:
        return self.speed_gnss if self.gnss_fix and self.speed_gnss is not None else self.speed_obd

    @property
    def speed_source(self) -> str:
        return "GNSS" if self.gnss_fix and self.speed_gnss is not None else ("OBD" if self.speed_obd is not None else "")

    @property
    def boost_bar(self) -> Optional[float]:
        if self.map_kpa is None or self.baro_kpa is None:
            return None
        return (self.map_kpa - self.baro_kpa) / 100

    @property
    def total_g(self) -> Optional[float]:
        if self.lat_g is None or self.lon_g is None:
            return None
        return math.hypot(self.lat_g, self.lon_g)

    def update_peaks(self, sample_g=True) -> None:
        self.peak_rpm = _max(self.peak_rpm, self.rpm)
        self.peak_speed = _max(self.peak_speed, self.speed)
        self.peak_boost = _max(self.peak_boost, self.boost_bar)
        self.peak_oil_c = _max(self.peak_oil_c, self.oil_c)
        self.peak_coolant_c = _max(self.peak_coolant_c, self.coolant_c)
        self.peak_intake_c = _max(self.peak_intake_c, self.intake_c)
        if not sample_g:
            return
        if self.lat_g is not None:
            self.peak_lat_right = max(self.peak_lat_right, self.lat_g)
            self.peak_lat_left = max(self.peak_lat_left, -self.lat_g)
        if self.lon_g is not None:
            self.peak_accel = max(self.peak_accel, self.lon_g)
            self.peak_brake = max(self.peak_brake, -self.lon_g)
        total = self.total_g
        if total is not None:
            self.peak_total = max(self.peak_total, total)
            self.g_trail.append((self.lat_g, self.lon_g))
            del self.g_trail[:-45]

    def reset_peaks(self) -> None:
        self.peak_rpm, self.peak_speed, self.peak_boost = self.rpm, self.speed, self.boost_bar
        self.peak_oil_c, self.peak_coolant_c, self.peak_intake_c = self.oil_c, self.coolant_c, self.intake_c
        self.peak_lat_right = self.peak_lat_left = self.peak_accel = self.peak_brake = self.peak_total = 0.0


# ------------------------------------------------------------ lap timer ----


@dataclass
class Lap:
    number: int
    time: Optional[float]  # None = invalid (fix lost)
    sectors: List[Optional[float]]


class LapTimer:
    """Time forward samples of course distance, either cumulative or wrapped at the line."""

    def __init__(self, course: Course) -> None:
        self.course = course
        self.bounds = list(course.sectors_m) + [course.length_m]
        self.reset()

    def reset(self) -> None:
        self.earlier: List[Lap] = []  # The timed laps of the heats before.
        self.best_trace: List[Tuple[float, float]] = []
        self._begin()

    def next_heat(self) -> None:
        """The laps count anew; the best so far and its line stay to compare with."""
        self.earlier += [lap for lap in self.laps if lap.time is not None]
        self._begin()

    def _begin(self) -> None:
        self.laps: List[Lap] = []
        self.lap_no = 0  # 0 = out lap, timing starts at the first line crossing
        self.lap_start = None
        self.sector_start = None
        self.sector_idx = 0
        self.cur_sectors: List[Optional[float]] = []
        self.valid = True
        self.trace: List[Tuple[float, float]] = []
        self.last_s = None
        self.now = 0.0

    @property
    def best(self) -> Optional[Lap]:
        timed = self.earlier + [lap for lap in self.laps if lap.time is not None]
        return min(timed, key=lambda lap: lap.time) if timed else None

    @property
    def last(self) -> Optional[Lap]:
        return self.laps[-1] if self.laps else None

    @property
    def gap(self) -> Optional[float]:
        """The last lap's time less the best one before it."""
        if self.last is None or self.last.time is None:
            return None
        before = [lap.time for lap in self.earlier + self.laps[:-1] if lap.time is not None]
        return self.last.time - min(before) if before else None

    def best_sector(self, i: int) -> Optional[float]:
        times = [lap.sectors[i] for lap in self.earlier + self.laps if lap.time is not None and lap.sectors[i] is not None]
        return min(times) if times else None

    @property
    def elapsed(self) -> Optional[float]:
        return None if self.lap_start is None or not self.valid else self.now - self.lap_start

    def delta(self) -> Optional[float]:
        if not self.best_trace or not self.trace or not self.valid:
            return None
        d = self.trace[-1][0]
        i = bisect.bisect_left(self.best_trace, (d,))
        if i == 0 or i >= len(self.best_trace):
            return None
        (d0, t0), (d1, t1) = self.best_trace[i - 1], self.best_trace[i]
        tb = t0 + (t1 - t0) * (d - d0) / ((d1 - d0) or 1)
        return self.elapsed - tb

    def update(self, s_total: float, now: float, fix_ok: bool) -> None:
        prev, dt = self.last_s, now - self.now
        self.now = now
        if not fix_ok:
            self.last_s = None  # never interpolate across missing fixes
            if self.lap_start is not None:
                self.valid = False
                self.trace.clear()
            return
        length = self.course.length_m
        d = self.last_s = s_total % length
        if prev is None:
            return
        if prev - d > length / 2:
            self._cross_line(now - dt * d / (length - prev + d))
        if self.lap_start is None or not self.valid:
            return
        while self.sector_idx < len(self.bounds) - 1 and d >= self.bounds[self.sector_idx]:
            split = now - dt * (d - self.bounds[self.sector_idx]) / (d - prev)
            self.cur_sectors.append(split - self.sector_start)
            self.sector_start = split
            self.sector_idx += 1
        if d > self.trace[-1][0]:
            self.trace.append((d, now - self.lap_start))

    def _cross_line(self, now: float) -> None:
        if self.lap_start is not None:
            sectors = self.cur_sectors + [now - self.sector_start] if self.valid else [None] * len(self.bounds)
            lap = Lap(self.lap_no, now - self.lap_start if self.valid else None, sectors)
            best = self.best
            self.laps.append(lap)
            if lap.time is not None and (best is None or lap.time < best.time):
                self.best_trace = self.trace
                self.best_trace.append((self.course.length_m, lap.time))
        self.lap_no += 1
        self.lap_start = self.sector_start = now
        self.sector_idx = 0
        self.cur_sectors = []
        self.valid = True
        self.trace = [(0.0, 0.0)]
