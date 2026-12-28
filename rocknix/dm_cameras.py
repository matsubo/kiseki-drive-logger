# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline speed-camera proximity alerts: the bundled OpenStreetMap extract, and our own list beside it."""

import json
import math
from bisect import bisect_left, bisect_right
from operator import itemgetter
from pathlib import Path


_METRES_PER_DEGREE = 111195
_OUTER_M = 2000
_REARM_M = _OUTER_M + 100  # don't start again on GNSS jitter across the outer radius
_SITE_M = 15  # adjacent devices can swap nearest on a single GNSS fix
_SAME_M = 150  # A camera this near one of an earlier list, on the same carriageway, is that one.
# A warning starts at 10 km/h within 30° of the heading and 2000 m; once shown it holds down to
# 5 km/h, out to 40° and 2100 m, so crawling or GNSS jitter near a limit does not toggle it.
_START_KMH, _HOLD_KMH = 10, 5
_START_DEG, _HOLD_DEG = 30, 40
_LAT_BAND = _REARM_M / _METRES_PER_DEGREE
CAUTION_KMH = 5  # Within this much of the camera's limit the band and the speed turn red.
# Speeding counts only for a camera within this far of the line we drive along: the 30° cone at
# 2000 m also takes in roads beside ours, whose cameras keep the plain band and beeps.
ON_PATH_M = 50
STEADY_M = 50  # From here until the camera is passed: a continuous tone, the screen and band held lit.
_STEADY_LEAVE_M = 60  # Once held, GNSS noise must carry the camera past this before it lets go.
_NEAR_M = 100  # From here on the screen flashes and the speaker beeps at their fastest.
# WCAG 2.3.1 caps whole-screen changes at three a second. The faster strobe lights only the band
# and a thin border (STROBE_AREA of the screen at most), well under a quarter of the view.
SCREEN_MAX_HZ = 3
_FLASH_SLOW_S = 2.0  # One whole-screen flash every two seconds when the warning starts.
STROBE_MAX_HZ = 8
STROBE_AREA = .15
_STROBE_FROM_M, _STROBE_SLOW_HZ, _STROBE_FAST_M = 300, 3, 60
_BEEP_FROM_M, _BEEP_SLOW_S, _BEEP_FAST_S = 1000, 2.0, .25
_COMPASS = {name: i * 22.5 for i, name in enumerate(
    "N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split()
)}


def _directions(tag) -> tuple[float, ...]:
    """Absolute vehicle headings, not the direction the lens faces."""
    if tag is None:
        return ()
    bearings = []
    for value in str(tag).upper().split(";"):
        value = value.strip().removesuffix("°")
        try:
            bearing = _COMPASS[value] if value in _COMPASS else float(value)
        except ValueError:
            return ()
        if not math.isfinite(bearing):
            return ()
        bearings.append(bearing % 360)
    return tuple(bearings)


def _angle(a: float, b: float) -> float:
    return abs((a - b + 180) % 360 - 180)


def _ramp(metres: float, near: float, far: float, at_near: float, at_far: float) -> float:
    """at_near within `near` metres, at_far from `far` on, linear in between."""
    t = min(1.0, max(0.0, (metres - near) / (far - near)))
    return at_near + t * (at_far - at_near)


def flash_period(metres: float) -> float:
    """Seconds per whole-screen flash: 2 s at the alert radius, shortening to 1/3 s within 100 m."""
    return _ramp(metres, _NEAR_M, _OUTER_M, 1 / SCREEN_MAX_HZ, _FLASH_SLOW_S)


def strobe_hz(metres: float) -> float | None:
    """Band and border flashes a second: none beyond 300 m, then 3 rising to 8 within 60 m."""
    if metres > _STROBE_FROM_M:
        return None
    return _ramp(metres, _STROBE_FAST_M, _STROBE_FROM_M, STROBE_MAX_HZ, _STROBE_SLOW_HZ)


def beep_interval(metres: float) -> float | None:
    """Seconds between beeps: none beyond 1000 m, then 2 s shortening to 0.25 s within 100 m."""
    if metres > _BEEP_FROM_M:
        return None
    return _ramp(metres, _NEAR_M, _BEEP_FROM_M, _BEEP_FAST_S, _BEEP_SLOW_S)


def _steady(metres: float | None, held: bool) -> bool:
    """Within 50 m, or still within 60 m of a camera already held steady."""
    return metres is not None and metres <= (_STEADY_LEAVE_M if held else STEADY_M)


def speeding(speed_kmh: float | None, limit: int | None) -> str | None:
    """'over' above the camera's limit, 'caution' within 5 km/h below it; None without a limit or a speed."""
    if limit is None or speed_kmh is None:
        return None
    if speed_kmh > limit:
        return 'over'
    return 'caution' if speed_kmh >= limit - CAUTION_KMH else None


class Blink:
    """Lit for the first half of each period, from the frame it starts.

    Blinks start at least a period apart, and never more than max_hz a second, on the monotonic
    clock: a warning that comes and goes with GNSS jitter cannot blink faster, and a blink cut short
    by the warning ending never resumes.
    """

    def __init__(self, max_hz: float) -> None:
        self.on = False
        self._gap = 1 / max_hz
        self._start = -math.inf

    def update(self, period: float | None, now: float) -> bool:
        """Whether this frame is lit. period: seconds per blink, 0 for steady, None for dark."""
        if period is None:
            self.on = False
        elif self.on:
            self.on = period == 0 or now - self._start < period / 2
        elif now - self._start >= max(period, self._gap):
            self.on, self._start = True, now
        return self.on

    def restart(self) -> None:
        """Dark, and free to light on the next update: for a caller that enforces the gap itself."""
        self.on, self._start = False, -math.inf


class CameraLights:
    """What the screen does while a camera warning lasts, frame by frame.

    The whole screen inverts, faster the nearer the camera (over the limit it turns red instead, three
    times a second). From 300 m the band and a border strobe faster. Within 50 m all is held lit.
    """

    def __init__(self) -> None:
        self._screen = Blink(SCREEN_MAX_HZ)
        self._strobe = Blink(STROBE_MAX_HZ)
        self._tint = self._steady = False

    def update(self, metres: float | None, over: bool, now: float) -> tuple[str | None, bool | None]:
        """(whole screen: 'invert', 'tint' or None; band and border: True lit, False dimmed, None plain).

        metres: the warning's distance, None without one. over: above the camera's limit.
        """
        self._steady = _steady(metres, self._steady)
        if metres is None:
            self._screen.update(None, now)
            self._strobe.update(None, now)
            return None, None
        if over != self._tint:
            self._tint = over
            self._screen.on = False  # A different change: the next waits for its turn like any other.
        if over:
            screen, hz = 1 / SCREEN_MAX_HZ, STROBE_MAX_HZ
        elif self._steady:
            screen, hz = 0, math.inf
        else:
            screen, hz = flash_period(metres), strobe_hz(metres)
        lit = self._screen.update(screen, now)
        band = self._strobe.update(None if hz is None else 1 / hz, now)
        return ('tint' if over else 'invert') if lit else None, None if hz is None else band

    def denied(self) -> None:
        """The screen held back this frame's change (another flash began too recently): start it
        afresh when allowed, whole, instead of running on out of step with what is shown."""
        self._screen.restart()


class CameraBeeps:
    """Parking-sensor sounds while a camera warning lasts: what to start on each frame.

    A double beep when the warning starts; from 1000 m a beep every 2 s, quickening to every 0.25 s
    within 100 m; within 50 m a continuous tone. Over the limit a continuous two-tone alarm, at any
    distance. A continuous sound stops on the frame it no longer applies.
    """

    def __init__(self) -> None:
        self.loop = None  # 'tone' or 'alarm' while it plays.
        self._sounding = False  # Something started since the last stop.
        self._due = False  # A warning started: its double beep, on the next frame.
        self._last = -math.inf  # When the last beep started.
        self._steady = False  # Within 50 m (and not yet past 60 m again).

    def start(self) -> None:
        self._due = True

    def update(self, metres: float | None, over: bool, now: float) -> str | None:
        """'double', 'beep', 'tone', 'alarm' or 'stop' to start on this frame, or None.

        metres: the warning's distance, None without one (or with the sound off). over: above the limit.
        """
        self._steady = _steady(metres, self._steady)
        if metres is None:
            sounding = self._sounding
            self._due = self._sounding = False
            self.loop = None
            return 'stop' if sounding else None  # Passed, ended or silenced: at once.
        loop = 'alarm' if over else 'tone' if self._steady else None
        if loop:
            self._due = False
            if loop == self.loop:
                return None
            self.loop, self._sounding = loop, True
            return loop
        sound = None
        if self._due:
            sound = 'double'
        else:
            interval = beep_interval(metres)
            if interval is not None and now - self._last >= interval:
                sound = 'beep'
        if sound:
            self._due, self._last, self.loop, self._sounding = False, now, None, True
            return sound
        if self.loop:
            self.loop = None  # Back under the limit, or out past 50 m: the continuous sound ends now.
            return 'stop'
        return None


def _removed(path: Path) -> set[str]:
    """The OpenStreetMap nodes of the cameras that a source reports as taken down."""
    with path.open(encoding="utf-8") as f:
        return {site["osm"] for site in json.load(f)["removed"]}


def _read(path: Path, silent: set[str]) -> list[tuple]:
    with path.open(encoding="utf-8") as f:
        cameras = json.load(f)["cameras"]
    rows = []
    for c in cameras:
        # In a tunnel there is no fix to warn by, and a car on the road above it must not be warned.
        if c.get("osm") in silent or c.get("in_tunnel"):
            continue
        lat, lon, limit = c["lat"], c["lon"], c.get("maxspeed")
        if not (math.isfinite(lat) and math.isfinite(lon) and (limit is None or isinstance(limit, int))):
            raise ValueError("not a camera")
        rows.append((lat, lon, _directions(c.get("direction")), limit))
    return rows


def _same(a, b) -> bool:
    """Two rows within 150 m for the same carriageway; without a heading on either side it may be."""
    north = (a[0] - b[0]) * _METRES_PER_DEGREE
    if abs(north) > _SAME_M:
        return False
    east = (a[1] - b[1]) * _METRES_PER_DEGREE * math.cos(math.radians(a[0]))
    return math.hypot(north, east) <= _SAME_M and (
        not a[2] or not b[2] or any(_angle(x, y) <= 45 for x in a[2] for y in b[2]))


class CameraAlerts:
    def __init__(self, *paths: Path, removed: Path | None = None) -> None:
        """paths: lists of cameras, joined here only. What an earlier list has is left out of a later one.
        removed: the list of cameras taken down, which stay silent.

        A list that is gone or broken is left out as a whole, and told in `unread` (its name, the error).
        Without the list of the removed ones every camera warns; `removed_error` tells why.
        """
        rows = []
        self.unread: list[tuple[str, Exception]] = []
        self.removed_error: Exception | None = None
        silent: set[str] = set()
        if removed:
            try:
                silent = _removed(removed)
            except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
                self.removed_error = error
        for path in paths:
            try:
                new = _read(path, silent)
            except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
                self.unread.append((path.name, error))
                continue
            rows += [row for row in new if not any(_same(row, other) for other in rows)]
        self._rows = sorted(rows, key=itemgetter(0))
        self.count = len(self._rows)
        self._warned: set[int] = set()
        self._shown: int | None = None

    def end_hold(self) -> None:
        """Updates skipped (no fix, not STREET): a later warning starts afresh at 10 km/h."""
        self._shown = None

    def update(self, lat: float | None, lon: float | None, heading: float | None,
               speed_kmh: float | None) -> tuple[int, int | None, bool, int] | None:
        """Return (metres, limit in km/h, warning starts, metres aside of our heading line) for the
        nearest camera ahead."""
        shown, self._shown = self._shown, None
        if lat is None or lon is None or heading is None or speed_kmh is None or speed_kmh < (
                _START_KMH if shown is None else _HOLD_KMH):
            return None

        # Only examine the narrow latitude strip around the fix, not the whole country.
        start = bisect_left(self._rows, (lat - _LAT_BAND,))
        end = bisect_right(self._rows, (lat + _LAT_BAND, math.inf))
        if start == end:
            self._warned.clear()
            return None
        east_scale = _METRES_PER_DEGREE * math.cos(math.radians(lat))
        nearest = None
        best = math.inf
        previous = self._warned
        if previous:
            self._warned = set()
        for i in range(start, end):
            clat, clon, directions, _ = self._rows[i]
            east = (clon - lon) * east_scale
            if abs(east) > _REARM_M:
                continue
            north = (clat - lat) * _METRES_PER_DEGREE
            distance = math.hypot(east, north)
            if distance > _REARM_M:
                continue
            angle = _angle(math.degrees(math.atan2(east, north)), heading)
            # Keep the start latch through bends until clearly behind or out of range.
            if i in previous and (angle <= 90 or distance < 10):
                self._warned.add(i)
            held = i == shown
            if not 0 < distance <= (_REARM_M if held else _OUTER_M) or distance >= best:
                continue
            if angle > (_HOLD_DEG if held else _START_DEG) or not held and speed_kmh < _START_KMH:
                continue
            if directions and not any(_angle(d, heading) <= 45 for d in directions):
                continue
            nearest, best, aside = i, distance, distance * math.sin(math.radians(angle))

        if nearest is None:
            return None
        self._shown = nearest
        first = nearest not in self._warned
        if first:
            # A different device at the same site still gets its own distance
            # and limit, but the approach does not start again.
            clat, clon, _, _ = self._rows[nearest]
            for i in self._warned:
                other_lat, other_lon, _, _ = self._rows[i]
                if math.hypot((other_lat - clat) * _METRES_PER_DEGREE,
                              (other_lon - clon) * east_scale) <= _SITE_M:
                    first = False
                    break
            self._warned.add(nearest)
        return round(best), self._rows[nearest][3], first, round(aside)
