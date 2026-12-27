# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Local GNSS timing along each circuit's ordered centreline."""

from bisect import bisect_right
import math

from dm_model import Course, LapTimer


def project_pass(course, lat, lon):
    """Nearest point on the open road. Never connect the two ends of the pass."""
    if lat is None or lon is None:
        return None
    x, y = course.local_point(lat, lon)
    radius = 25
    nearest, best_sq = None, radius ** 2
    i = 0
    while i + 1 < len(course.xy):
        x0, y0 = course.xy[i]
        start = course.cum[i]
        i += 1
        length = course.cum[i] - start
        # Even a straight road cannot reach the fix's corridor any sooner.
        # Skip distant vertices, but consider both legs of a nearby hairpin.
        gap = math.hypot(x-x0, y-y0) - radius
        if gap > length:
            i = bisect_right(course.cum, start + gap, i+1) - 1
            continue
        if not length:
            continue
        x1, y1 = course.xy[i]
        dx, dy = x1-x0, y1-y0
        fraction = min(1, max(0, ((x-x0)*dx + (y-y0)*dy) / (length*length)))
        error = (x-x0-fraction*dx)**2 + (y-y0-fraction*dy)**2
        if error < best_sq:
            nearest, best_sq = start + fraction*length, error
    return nearest


class Centreline:
    """The edges of a closed course on its metre grid, to find where along the lap a fix is."""
    JITTER_M = 8.0

    def __init__(self, course: Course) -> None:
        # Use the same local metre grid and cumulative lengths as Course.point_at.
        self.length = course.length_m
        self.cum = course.cum
        self.segments = []
        for i, (x, y) in enumerate(course.xy):
            x1, y1 = course.xy[(i + 1) % len(course.xy)]
            size = course.cum[i + 1] - course.cum[i]
            self.segments.append((x, y, (x1 - x) / size, (y1 - y) / size, size, course.cum[i]))

    def project(self, x: float, y: float, corridor: float, prev: float | None = None,
                advance: float = 0.0) -> tuple[float, float] | None:
        """Distance along the lap and distance from the line, or None outside the corridor.

        With the previous fix's distance along the lap, only the road up to `advance` metres
        ahead of it counts.
        """
        nearest = None
        best_sq = corridor ** 2
        # Around an overpass, the closest road in 2D may be half a lap away.
        # Search only reachable segments, plus enough margin to detect overshoot.
        count = len(self.segments)
        first, stop = 0, count
        if prev is not None:
            low = prev - self.JITTER_M - corridor
            high = prev + advance + corridor
            first = bisect_right(self.cum, low % self.length) - 1
            stop = bisect_right(self.cum, high % self.length)
            if low < 0 or high >= self.length:
                stop += count
        for i in range(first, stop):
            x0, y0, ux, uy, size, start = self.segments[i % count]
            dx, dy = x - x0, y - y0
            along = max(0.0, min(size, dx * ux + dy * uy))
            ex, ey = dx - along * ux, dy - along * uy
            error_sq = ex * ex + ey * ey
            if error_sq < best_sq:
                nearest = start + along
                best_sq = error_sq
        return None if nearest is None else (nearest % self.length, math.sqrt(best_sq))


class PositionTimer:
    """The only way from a position to a LapTimer. It takes no public road, whatever the course's data say."""
    # Allow for lane position and GNSS error, without snapping neighbouring roads.
    CORRIDOR_M = 12.0
    MAX_GAP_S = 1.5
    MAX_SPEED_MPS = 100.0

    def __init__(self, course: Course, timer: LapTimer) -> None:
        self.timer = timer
        self.approach = None
        self.line = None
        if course.public_road or not course.closed or not course.xy:
            return

        self.line = Centreline(course)
        self.length = course.length_m
        self.kx = course.kx
        radius = max(math.hypot(x, y) for x, y in course.xy)
        self.range_sq = (radius + self.CORRIDOR_M) ** 2

    def _project(self, lat: float, lon: float, advance: float) -> float | None:
        x, y = self.timer.course.local_point(lat, lon)
        if x * x + y * y > self.range_sq:
            return None
        found = self.line.project(x, y, self.CORRIDOR_M, self.timer.last_s, advance)
        return None if found is None else found[0]

    def _forward_pass(self, lat: float, lon: float, s: float) -> bool:
        if self.approach is None:
            return False
        # Heading over the approach, not one noisy GNSS step: within 45° of the straight.
        lat0, lon0, remaining = self.approach
        travel = math.hypot((lon - lon0) * self.kx, (lat - lat0) * 110540)
        return travel <= math.sqrt(2) * (remaining + s)

    def update(self, lat: float | None, lon: float | None, now: float, fix_ok: bool,
               speed_kmh: float | None = None) -> float | None:
        """Consume one timestamped fix; return map progress, or None outside the course."""
        s = None
        dt = now - self.timer.now
        if self.timer.last_s is not None and not 0 < dt <= self.MAX_GAP_S:
            self.approach = None
            self.timer.update(0, now, False)
        if fix_ok and lat is not None and lon is not None and self.line:
            # Bound distance by receiver speed with room for hard braking
            # (2 g over the interval) and a few metres of positioning error.
            limit = self.MAX_SPEED_MPS
            if speed_kmh is not None:
                limit = min(limit, speed_kmh / 3.6 + 10 * dt)
            advance = limit * dt + 4
            s = self._project(lat, lon, advance)
        if s is None:
            self.approach = None
            self.timer.update(0, now, False)
            return None

        prev = self.timer.last_s
        if prev is not None:
            half = self.length / 2
            step = (s - prev + half) % self.length - half
            # Compare against the furthest forward fix, not the sum of noisy steps.
            plausible = -Centreline.JITTER_M <= step <= advance
            crossing = step > 0 and s < prev
            if not plausible or (crossing and not self._forward_pass(lat, lon, s)):
                self.timer.update(0, now, False)
            elif step <= 0:
                self.timer.update(prev, now, True)
                return s
            if not plausible or crossing:
                self.approach = None

        # Require an observed approach: jitter astride the line cannot start a lap.
        if self.length - 100 <= s <= self.length - Centreline.JITTER_M:
            self.approach = lat, lon, self.length - s
        self.timer.update(s, now, True)
        return s
