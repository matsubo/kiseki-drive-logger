# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline STREET metrics. Feed fresh, synchronized values, not cached display readings.

A Trip owns one clock epoch, vehicle and calibration. Supply None for stale or
unsupported inputs and reset before a clock/vehicle change. No device or storage I/O.
"""

from dataclasses import dataclass
from math import isfinite, sin


def _number(value, minimum=None):
    if type(value) in (int, float) and isfinite(value) and (minimum is None or value >= minimum):
        return value
    return None


def _positive(value):
    return _number(value) is not None and value > 0


@dataclass(frozen=True, slots=True)
class WarningRule:
    high_c: float
    clear_c: float | None = None
    hold_ms: int = 0
    repeat_ms: int | None = None

    def __post_init__(self):
        if (_number(self.high_c) is None or type(self.hold_ms) is not int or self.hold_ms < 0
                or (self.clear_c is not None and (_number(self.clear_c) is None or self.clear_c > self.high_c))
                or (self.repeat_ms is not None and (type(self.repeat_ms) is not int or self.repeat_ms <= 0))):
            raise ValueError("invalid warning limits")


@dataclass(frozen=True, slots=True)
class Vehicle:
    """ZC33S 6MT nominal gearing; tire, fuel, price and warnings are per vehicle."""
    confirmed: bool = False
    transmission: str = "MT"
    ratios: tuple[float, ...] = (3.615, 2.047, 1.518, 1.156, 0.918, 0.794)
    final_drive: float = 3.944
    circumference_m: float = 1.910
    tire_factor: float = 1.0
    shift_rpm: int | None = None
    price_yen_l: float | None = None
    fuel_factor: float = 1.0
    stoich_afr: float | None = None
    density_g_l: float | None = None
    coolant: WarningRule | None = None
    oil: WarningRule | None = None

    def __post_init__(self):
        if (not self.ratios or not all(_positive(x) for x in self.ratios)
                or not all(_positive(x) for x in (self.final_drive, self.circumference_m, self.tire_factor, self.fuel_factor))
                or any(x is not None and not _positive(x) for x in (self.shift_rpm, self.stoich_afr, self.density_g_l))
                or (self.price_yen_l is not None and _number(self.price_yen_l, 0) is None)):
            raise ValueError("invalid vehicle calibration")

    def candidate(self, speed, rpm):
        if (self.confirmed is not True or self.transmission != "MT" or speed is None or speed < 5 or not rpm):
            return None
        observed = rpm * self.circumference_m * self.tire_factor * 60 / (speed * 1000 * self.final_drive)
        match = None
        for gear, ratio in enumerate(self.ratios, 1):
            if 0.94 * ratio <= observed <= 1.06 * ratio:
                if match is not None:
                    return None
                match = gear
        return match


@dataclass(slots=True)
class _Alarm:
    label: str
    rule: WarningRule | None
    since: int | None = None
    notified: int | None = None
    active: bool = False

    def update(self, t, value, gap):
        rule = self.rule
        if rule is None:
            return
        if gap or value is None:
            self.since, self.active = None, False
        if value is None:
            return
        clear = rule.high_c if rule.clear_c is None else rule.clear_c
        if value <= clear:
            self.since, self.notified, self.active = None, None, False
        elif value > rule.high_c:
            if self.since is None:
                self.since = t
            self.active = t - self.since >= rule.hold_ms
        elif not self.active:
            self.since = None

    def due(self, t):
        return self.active and (self.notified is None or
                                (self.rule.repeat_ms is not None and t - self.notified >= self.rule.repeat_ms))


@dataclass(frozen=True, slots=True)
class Section:
    distance_km: float
    moving_s: float


class Trip:
    """Display metrics and independent notification pulses for one offline trip.

    Speed/flow integrals stay independent. A gap breaks the affected interval,
    never the entire trip. Only uninterrupted zero speed
    for 3 s closes a moving section; this is not a parking interlock.
    """
    def __init__(self, vehicle: Vehicle | None = None, *, max_gap_ms=250):
        if type(max_gap_ms) is not int or max_gap_ms <= 0:
            raise ValueError("expected a positive sample gap")
        self.vehicle = vehicle if vehicle and vehicle.confirmed is True else None
        self.max_gap_ms = max_gap_ms
        self.reset()

    def reset(self):
        self._t = self._gps = self._obd = self._flow = self._source = None
        self._gear = self._gear_since = None
        self._distance = self._fuel = self._peak = None
        self._flow_est = self._fuel_total_est = self._peak_est = False
        self._common_km = self._common_l = 0.0
        self._moving = self._stopped = self._missing = 0
        self._section = None
        self._stop_since = None
        self.completed: list[Section] = []
        car = self.vehicle
        self._coolant = _Alarm("COOLANT HOT", car and car.coolant)
        self._oil = _Alarm("OIL HOT", car and car.oil)
        self.notification = None

    def _integrate(self, t, dt, gps, obd, flow, fuel_est, gap):
        # A continuous OBD pair can cover GNSS loss/reacquisition. Never
        # integrate the speed from one source against the other endpoint.
        if gps is not None and self._gps is not None:
            previous, speed = self._gps, gps
        else:
            previous, speed = self._obd, obd
        self._gps, self._obd = gps, obd
        if (gps is not None or obd is not None) and self._distance is None:
            self._distance = 0.0
        if flow is not None and self._fuel is None:
            self._fuel = 0.0
        speed_ok = not gap and speed is not None and previous is not None
        flow_ok = not gap and flow is not None and self._flow is not None
        # Trapezoidal integration, converting ms to h and dividing by two.
        if flow_ok:
            liters = (self._flow + flow) * dt / 7_200_000
            self._fuel += liters
            self._fuel_total_est |= self._flow_est or fuel_est
        self._flow, self._flow_est = flow, fuel_est
        if not speed_ok:
            self._missing += dt
            self._section = self._stop_since = None
            return
        km = (previous + speed) * dt / 7_200_000
        self._distance += km
        if flow_ok:
            self._common_km += km
            self._common_l += liters
        if previous or speed:
            if self._section is None:
                self._section = self._distance - km, self._moving
            self._moving += dt
            self._stop_since = t if speed == 0 else None
        else:
            self._stopped += dt
            if self._section is not None and t - self._stop_since >= 3000:
                start_km, start_ms = self._section
                self.completed.append(Section(self._distance - start_km, (self._moving - start_ms) / 1000))
                self._section = None

    def update(self, t_ms: int, *, gps_kmh=None, fix=None, satellites=None, accuracy_m=None,
               obd_kmh=None, rpm=None, slipping=False, shifting=False, aligned=True,
               map_kpa=None, ambient_kpa=None, key_on_kpa=None, fuel_lph=None,
               maf_g_s=None, lambda_ratio=None, coolant_c=None, oil_c=None, intake_c=None,
               volts=None, lat_g=None, lon_g=None) -> dict:
        """Consume a fresh snapshot. key_on_kpa is same-start engine-off MAP only.

        MAF requires explicit lambda and fuel properties. notification is one
        due alert per sample, distinct from the persistent display warning.
        """
        if type(t_ms) is not int or t_ms < 0 or (self._t is not None and t_ms <= self._t):
            raise ValueError("expected increasing nonnegative milliseconds; reset for a new clock")
        dt = 0 if self._t is None else t_ms - self._t
        gap = dt > self.max_gap_ms
        car = self.vehicle
        fix = fix if type(fix) is int and 0 <= fix <= 3 else None
        locked = fix in (2, 3)
        gps = _number(gps_kmh, 0) if locked else None
        obd = _number(obd_kmh, 0)
        speed = gps if gps is not None else obd
        source = "gps" if gps is not None else "obd"
        switched = source != self._source
        conflict = gps is not None and obd is not None and (gps == 0) != (obd == 0)
        rpm = _number(rpm, 0)
        candidate = None
        if car and not conflict and slipping is False and shifting is False and aligned is True:
            candidate = car.candidate(speed, rpm)
        if gap or switched or candidate != self._gear:
            self._gear, self._gear_since = candidate, t_ms
        gear = candidate if candidate and t_ms - self._gear_since >= 150 else None

        pressure = _number(map_kpa, 0)
        ambient = ambient_kpa if _positive(ambient_kpa) else None
        boost_est = pressure is not None and ambient is None and car is not None
        if boost_est:
            ambient = key_on_kpa if _positive(key_on_kpa) else 101.3
        boost = (pressure - ambient) / 100 if pressure is not None and ambient is not None else None
        if boost is not None and (self._peak is None or boost > self._peak):
            self._peak, self._peak_est = boost, boost_est

        flow = _number(fuel_lph, 0)
        fuel_est = False
        if (flow is None and car and car.stoich_afr and car.density_g_l
                and _number(maf_g_s, 0) is not None and _positive(lambda_ratio)):
            flow = maf_g_s * 3600 / (lambda_ratio * car.stoich_afr * car.density_g_l)
            fuel_est = True
        if flow is not None and car:
            flow *= car.fuel_factor
        coherent_speed = speed if not conflict else None
        if conflict:
            gps = obd = None
        self._integrate(t_ms, dt, gps, obd, flow, fuel_est, gap)
        self._t, self._source = t_ms, source
        cost = None
        if car and car.price_yen_l is not None and self._fuel is not None:
            cost = self._fuel * car.price_yen_l

        coolant, oil = _number(coolant_c), _number(oil_c)
        self._coolant.update(t_ms, coolant, gap)
        self._oil.update(t_ms, oil, gap)
        warning = self.notification = None
        for alarm in (self._coolant, self._oil):
            if alarm.active and warning is None:
                warning = alarm.label
            if alarm.due(t_ms):
                alarm.notified = t_ms
                self.notification = alarm.label
                break

        return {"t_ms": t_ms, "speed_kmh": speed, "rpm": rpm, "gear": gear,
                "shift_rpm": car.shift_rpm if car and car.transmission == "MT" else None,
                "boost_bar": boost, "boost_est": boost_est, "ambient_kpa": ambient,
                "peak_bar": self._peak, "peak_est": self._peak_est,
                "saturated": pressure is not None and pressure >= 254,
                "coolant_c": coolant, "oil_c": oil, "intake_c": _number(intake_c), "volts": _number(volts, 0),
                "lat_g": _number(lat_g), "lon_g": _number(lon_g), "fix": fix,
                "satellites": satellites if type(satellites) is int and satellites >= 0 else None,
                "accuracy_m": _number(accuracy_m, 0) if locked else None,
                "instant_kml": coherent_speed / flow if coherent_speed and flow else None,
                "average_kml": self._common_km / self._common_l if self._common_l else None,
                "fuel_lph": flow, "fuel_est": fuel_est, "fuel_total_est": self._fuel_total_est,
                "fuel_l": self._fuel, "cost_yen": cost,
                "distance_km": self._distance, "moving_s": self._moving / 1000 if self._distance is not None else None,
                "stopped_s": self._stopped / 1000 if self._distance is not None else None,
                "missing_s": self._missing / 1000, "sections": len(self.completed), "warning": warning}


def demo_vehicle() -> Vehicle:
    """Shared synthetic calibration for the demo generator and dashboard."""
    return Vehicle(confirmed=True, shift_rpm=5600, price_yen_l=178, stoich_afr=14.7, density_g_l=745,
                   coolant=WarningRule(105, clear_c=100, hold_ms=1500, repeat_ms=5000),
                   oil=WarningRule(125, clear_c=118, hold_ms=2000))


def demo_frames(*, gps=True, obd=True, confirmed=True) -> list[dict]:
    """80 seconds of fabricated 10 Hz inputs, independent of LIVE and recording.

    The source vehicle always drives the same course. Only a confirmed vehicle
    with OBD supplies calibration to the dashboard's Trip.
    """
    car = demo_vehicle()
    trip = Trip(car if confirmed and obd else None)
    frames = []
    # (seconds, km/h, engaged gear) at successive changes of motion.
    stages = [(0, 84, 4), (6, 98, 5), (13, 96, 5), (18, 74, 4), (23, 46, 3), (27, 20, 2),
              (30, 0, 1), (37, 0, 1), (42, 35, 2), (47, 64, 2), (52, 84, 3), (54, 86, 4), (60, 82, 4),
              (68, 72, 4), (75, 88, 5), (80, 84, 5)]
    for (start, a, gear), (end, b, _) in zip(stages, stages[1:]):
        accel = (b - a) / (end - start)
        for tick in range(start * 10, end * 10):
            t = tick / 10
            speed = a + (t - start) * accel
            inputs = {}
            if gps:
                # The receiver's IMU remains available during loss of fix.
                inputs.update(lat_g=0.31 * sin(t / 1.3) if speed else 0, lon_g=accel / (3.6 * 9.81))
                if 14 <= t < 16:
                    inputs["fix"] = 0
                else:
                    inputs.update(fix=3, gps_kmh=speed, satellites=round(17 + 3 * sin(t / 3)),
                                  accuracy_m=0.35 + 0.09 * sin(t))
            if obd:
                rpm = speed * 1000 * car.final_drive * car.ratios[gear - 1] / (60 * car.circumference_m)
                rpm = max(820 + 16 * sin(t * 2), rpm * (1.035 + 0.008 * sin(t)))
                pressure = 34 if not speed else max(29, 109 + accel * 27 + 12 * sin(t * 1.3))
                flow = 0.85 if not speed else rpm * pressure / 49_000
                hot = max(0, 1 - abs(t - 62) / 10)
                inputs.update(obd_kmh=round(speed), rpm=round(rpm), map_kpa=min(255, pressure),
                              ambient_kpa=None if 8 <= t < 14 else 100.7,
                              coolant_c=91 + 20 * hot + 1.5 * sin(t / 3),
                              oil_c=97 + 11 * hot + 4 * sin(t / 11), intake_c=33 + 4 * sin(t / 4),
                              volts=14.1 + 0.17 * sin(t * 2))
                if 47 <= t < 54:
                    inputs.update(maf_g_s=flow * car.stoich_afr * car.density_g_l / 3600, lambda_ratio=1)
                else:
                    inputs["fuel_lph"] = flow
            frame = trip.update(tick * 100, **inputs)
            for key, value in frame.items():
                if type(value) is float:
                    frame[key] = round(value, 5 if key == "fuel_l" else 3)
            frames.append(frame)
    return frames
