# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline public-road instruments, in a fictional local east/north metre grid."""

from collections import deque
from math import hypot, isfinite, sin, sqrt

from .street import Trip, demo_vehicle


_WINDOW_M = 25


class Profile:
    """Track a forward traverse by horizontal station, not wheel or 3D distance.

    The simulated receiver requires a 3D fix with <=5 m horizontal uncertainty.
    A discontinuity discards the slope window, not previously observed totals.
    """
    def __init__(self):
        self._window = deque()
        self._previous_ms = None
        self._distance = self._up = self._down = 0.0

    def update(self, t_ms, station_m, altitude_m, *, fix, accuracy_m):
        window = self._window
        grade = None
        valid = (fix == 3 and all(type(x) in (float, int) and isfinite(x)
                                  for x in (station_m, altitude_m, accuracy_m))
                 and 0 <= accuracy_m <= 5 and station_m >= 0)
        if not valid:
            window.clear()
            station_m = altitude_m = None
        else:
            if window and (not 0 < t_ms - self._previous_ms <= 250 or station_m <= window[-1][0]):
                window.clear()
            if window:
                previous, height = window[-1]
                self._distance += station_m - previous
                self._up += max(0, altitude_m - height)
                self._down += max(0, height - altitude_m)
            window.append((station_m, altitude_m))
            self._previous_ms = t_ms
            target = station_m - _WINDOW_M
            # Retain the pair bracketing the exact start of the trailing span.
            while len(window) > 1 and window[1][0] <= target:
                window.popleft()
            if window[0][0] <= target:
                (a, low), (b, high) = window[0], window[1]
                start = low + (high - low) * (target - a) / (b - a)
                grade = 100 * (altitude_m - start) / _WINDOW_M
        return {"route_m": station_m, "altitude_m": altitude_m, "grade_pct": grade,
                "observed_m": self._distance, "ascent_m": self._up, "descent_m": self._down}


def _line(valley):
    # Cubic handles and endpoints in two fictional local metre grids.
    bends = ((50, 0, 142, 108, 195, 79), (257, 44, 266, 11, 336, 11),
             (524, 11, 490, 167, 411, 167), (295, 167, 276, 117, 187, 117),
             (79, 117, 11, 146, 11, 224), (11, 282, 110, 273, 166, 235),
             (293, 148, 305, 293, 402, 264), (456, 248, 473, 202, 528, 202),
             (618, 202, 556, 328, 442, 339), (367, 346, 279, 305, 211, 350)) if valley else (
             (60, 0, 52, 53, 130, 53), (193, 53, 185, 12, 272, 12),
             (327, 12, 320, 48, 373, 48), (419, 48, 429, 110, 360, 110),
             (284, 110, 285, 78, 240, 78), (186, 78, 178, 125, 85, 125),
             (22, 125, 29, 189, 92, 189), (175, 189, 215, 135, 270, 135),
             (326, 135, 325, 184, 391, 184), (422, 184, 482, 146, 500, 212),
             (516, 270, 444, 274, 397, 253), (368, 240, 339, 231, 296, 251),
             (207, 294, 186, 225, 137, 225), (78, 225, 56, 297, 129, 302),
             (202, 307, 229, 342, 303, 319), (365, 300, 397, 330, 470, 350))
    points = [(0, 0, 0, 365 if valley else 712)]
    for ax, ay, bx, by, cx, cy in bends:
        _, x0, y0, _ = points[-1]
        for i in range(1, 33):
            v = i / 32
            u = 1 - v
            x = u**3 * x0 + 3*u*u*v * ax + 3*u*v*v * bx + v**3 * cx
            y = u**3 * y0 + 3*u*u*v * ay + 3*u*v*v * by + v**3 * cy
            s, px, py, _ = points[-1]
            s += hypot(x - px, y - py)
            height = (365 - 0.011 * s - 24 * sin(s / 380) - 3 * sin(s / 84) if valley
                      else 712 + 0.012 * s + 23 * sin(s / 325) + 4 * sin(s / 100))
            points.append((s, x, y, height))
    return points


def _motion(points):
    # Signed curvature of the consecutive local triangles, positive left.
    curvature = [0.0]
    for i in range(1, len(points) - 1):
        a, x, y, _ = points[i - 1]
        b, u, v, _ = points[i]
        c, m, n, _ = points[i + 1]
        cross = (u - x) * (n - v) - (v - y) * (m - u)
        curvature.append(2 * cross / ((b - a) * (c - b) * hypot(m - x, n - y)))
    curvature.append(0.0)
    # Fictional driver slows before the bends. Bound lateral acceleration to
    # about 2.4 m/s² and ease into/out of each curve at no more than 1.6 m/s².
    speeds = [sqrt(2.4 / max(abs(k), 2.4 / 15**2)) for k in curvature]
    for indices in (range(1, len(points)), range(len(points) - 2, -1, -1)):
        for i in indices:
            j = i - indices.step
            ds = abs(points[i][0] - points[j][0])
            speeds[i] = min(speeds[i], sqrt(speeds[j]**2 + 3.2 * ds))

    tick = 0
    start = 0.0
    for i in range(len(points) - 1):
        a, x, y, h = points[i]
        b, u, v, z = points[i + 1]
        initial, final = speeds[i], speeds[i + 1]
        duration = 2 * (b - a) / (initial + final)
        acceleration = (final - initial) / duration
        while tick / 10 < start + duration:
            dt = tick / 10 - start
            speed = initial + acceleration * dt
            s = a + dt * (initial + speed) / 2
            f = (s - a) / (b - a)
            k = curvature[i] + f * (curvature[i + 1] - curvature[i])
            yield (tick * 100, s, x + f * (u - x), y + f * (v - y), h + f * (z - h),
                   speed * 3.6, k * speed**2 / 9.81, acceleration / 9.81)
            tick += 1
        start += duration


def demo_route(route="ridge") -> dict:
    """Return the route guide and a separate 10 Hz synthetic observation stream."""
    if route not in ("ridge", "valley"):
        raise ValueError("unknown demo route")
    points = _line(route == "valley")
    car = demo_vehicle()
    trip, profile = Trip(car), Profile()
    frames = []
    gear = 4
    for ms, s, x, y, height, speed, lateral, forward in _motion(points):
        t = ms / 1000
        locked = not 42 <= t < 45
        fix = 3 if locked else 0
        accuracy = 0.6 + 0.2 * sin(t / 4) if locked else None
        if speed < 29:
            gear = 2
        elif speed > 48:
            gear = 4
        elif 33 < speed < 44:
            gear = 3
        rpm = speed * 1000 * car.final_drive * car.ratios[gear - 1] / (60 * car.circumference_m)
        readings = trip.update(ms, fix=fix, accuracy_m=accuracy, gps_kmh=speed if locked else None,
                               satellites=round(16 + 3 * sin(t / 9)) if locked else None,
                               obd_kmh=round(speed), rpm=round(rpm), lat_g=lateral, lon_g=forward,
                               coolant_c=90 + 2 * sin(t / 7), oil_c=96 + 5 * sin(t / 25),
                               intake_c=30 + 2 * sin(t / 8), map_kpa=98 + 320 * forward, ambient_kpa=93)
        frame = {key: readings[key] for key in ("t_ms", "speed_kmh", "fix", "accuracy_m", "satellites",
                                                "rpm", "gear", "lat_g", "lon_g", "coolant_c", "oil_c",
                                                "intake_c", "boost_bar", "warning")}
        frame.update(profile.update(ms, s, height, fix=fix, accuracy_m=accuracy))
        frame["x_m"], frame["y_m"] = (x, y) if frame["route_m"] is not None else (None, None)
        for key, value in frame.items():
            if type(value) is float:
                frame[key] = round(value, 3)
        frames.append(frame)
    line = [[round(n, 3) for n in point] for point in points]
    return {"name": "CINDER RIDGE" if route == "ridge" else "CEDAR VALLEY",
            "line": line, "length_m": line[-1][0],
            "grade_window_m": _WINDOW_M, "frames": frames}
