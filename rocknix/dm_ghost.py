# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One operator-approved circuit and time curve, held only for the authorized slot."""
from bisect import bisect_right
from datetime import datetime, timezone
from functools import cache
import math
import re
import time
import unicodedata

from dm_model import Course, load_courses
from dm_timing import Centreline


# The curve is measured on the metre grid of dm_model.Course. kiseki.ghost/1 used another grid and
# listed no overpasses: its delta would be wrong here, so it is refused.
SCHEMA = 'kiseki.ghost/2'
_FIELDS = {'schema', 'course_id', 'revision', 'label', 'points_e7', 'crossings', 'curve_ms',
           'valid_from', 'valid_until'}
_RESERVED = ('touge', 'toge', 'gaien', '神宮外苑', '峠', '公道', 'street', 'highway', 'public', 'pass',
             'hakonemain', 'izulink')
# Retain the original Gaien, Hakone and Izu exclusion zones as well as the route checks.
_ROAD_M = 25
_PUBLIC = ((356740000, 1397150000, 356810000, 1397220000),
           (351840000, 1390500000, 352450000, 1391390000),
           (351670000, 1390270000, 351780000, 1390360000))
_WEEK_MS = 604_800_000
_MAX_GAP = .25
# As KISEKI Web measures the reference lap.
_CORRIDOR_M = 15
_MAX_M_S = 110
_SLACK_M = 4  # Positioning error on top of the distance covered at the speed limit.
_STALE = 'GPS 更新待ち'
_INVALID = '比較中止・次の通過待ち'
_EXPIRED = '期限切れ・再取得してください'


def _require(ok):
    if not ok:
        raise ValueError('Invalid circuit grant')


def _cross(a, b, c):
    return (b[0]-a[0]) * (c[1]-a[1]) - (b[1]-a[1]) * (c[0]-a[0])


def _intersect(a, b, c, d):
    for i in (0, 1):
        if max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i]):
            return False
    return _cross(a, b, c) * _cross(a, b, d) <= 0 and _cross(c, d, a) * _cross(c, d, b) <= 0


def _near_segment(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length_sq = dx*dx + dy*dy
    t = (p[0]-a[0])*dx + (p[1]-a[1])*dy
    if t <= 0:
        return math.dist(p, a) <= _ROAD_M
    if t >= length_sq:
        return math.dist(p, b) <= _ROAD_M
    return _cross(a, b, p)**2 <= _ROAD_M**2 * length_sq


def _public_roads(courses):
    roads = []
    for road in courses:
        if not road.public_road and road.kind != 'touge':
            continue
        south = north = road.lat0
        west = east = road.lon0
        for lat, lon in road.latlon:
            south, north = min(south, lat), max(north, lat)
            west, east = min(west, lon), max(east, lon)
        dy, dx = _ROAD_M / 110540, _ROAD_M / road.kx
        roads.append((road, (south-dy, west-dx, north+dy, east+dx)))
    return roads


@cache
def _bundled_roads():
    return _public_roads(load_courses())


def _overlaps_public(roads, points):
    """Check the grant once, including sparse segments that cross between vertices."""
    lat, lon = zip(*points)
    south, west, north, east = min(lat), min(lon), max(lat), max(lon)
    for s, w, n, e in _PUBLIC:
        if north >= s and east >= w and south <= n and west <= e:
            return True
    south, west, north, east = south/1e7, west/1e7, north/1e7, east/1e7
    for road, (s, w, n, e) in roads:
        if north < s or east < w or south > n or west > e:
            continue
        xy = [road.local_point(y/1e7, x/1e7) for y, x in points]
        for i in range(0 if road.closed else 1, len(road.xy)):
            a, b = road.xy[i-1], road.xy[i]
            left, right = min(a[0], b[0])-_ROAD_M, max(a[0], b[0])+_ROAD_M
            bottom, top = min(a[1], b[1])-_ROAD_M, max(a[1], b[1])+_ROAD_M
            for j, d in enumerate(xy):
                c = xy[j-1]
                if (c[0] < left and d[0] < left or c[0] > right and d[0] > right or
                        c[1] < bottom and d[1] < bottom or c[1] > top and d[1] > top):
                    continue
                if (_intersect(a, b, c, d) or _near_segment(a, c, d) or _near_segment(b, c, d)
                        or _near_segment(c, a, b) or _near_segment(d, a, b)):
                    return True
    return False


def _circuit(points, crossings, roads):
    """The granted line as a course, once it is a plain loop that meets itself only at the listed overpasses."""
    _require(isinstance(points, list) and 8 <= len(points) <= 160)
    for point in points:
        _require(isinstance(point, list) and len(point) == 2 and all(type(x) is int for x in point)
                 and abs(point[0]) <= 850000000 and -1800000000 <= point[1] < 1800000000)
    _require(len(set(map(tuple, points))) == len(points))
    _require(isinstance(crossings, list) and all(isinstance(pair, list) and all(type(i) is int for i in pair)
                                                 for pair in crossings))
    count = len(points)
    met = []
    for i, a in enumerate(points):
        before, b = points[i-1], points[(i+1) % count]
        if not _cross(before, a, b):
            _require(sum((before[k]-a[k]) * (b[k]-a[k]) for k in (0, 1)) < 0)
        # Edge i goes from point i to the next. The last one closes the loop, so edge 0 is its neighbour.
        met += [[j, i] for j in range(1 if i == count-1 else 0, i-1) if _intersect(a, b, points[j], points[j+1])]
    _require(sorted(crossings) == sorted(met))
    course = Course(dict(id='ghost', name='ghost', kind='circuit', points=[(a / 1e7, b / 1e7) for a, b in points]))
    _require(all(b - a >= 1 for a, b in zip(course.cum, course.cum[1:])))
    _require(100 <= course.length_m <= 30000)
    _require(not _overlaps_public(roads, points))
    return course


class Ghost:
    def __init__(self, clock=time.time, monotonic=time.monotonic, *, courses=None):
        self.clock, self.monotonic = clock, monotonic
        self._roads = _bundled_roads() if courses is None else _public_roads(courses)
        self.clear()

    def forbids(self, points):
        """Whether a closed line of [lat, lon] × 10^7 meets a public road that is known here."""
        return _overlaps_public(self._roads, points)

    @property
    def loaded(self):
        return self.course is not None

    def _reset(self, status):
        self.status = status
        self._last = self._start = None
        self.current = self.reference = self.delta = self.elapsed = None
        self.confirming = False

    def pause(self):
        self.active = False
        self._reset(_STALE if self.loaded else 'Web で取得してください')

    def clear(self):
        self.course = self._line = self._curve = None
        self.name = ''
        self.revision = self.valid_from = self.expires_at = self.duration_ms = None
        self.pause()

    def stage(self, payload):
        """Replace the previous slot, but never arm it as a side effect of a download."""
        self.clear()
        _require(type(payload) is dict and payload.keys() == _FIELDS and payload['schema'] == SCHEMA)
        key, label, revision = payload['course_id'], payload['label'], payload['revision']
        _require(isinstance(key, str) and re.fullmatch('[a-z0-9-]{1,48}', key))
        _require(all(key != road.id for road, _ in self._roads))
        _require(isinstance(label, str) and 1 <= len(label) <= 48 and label.isprintable() and label.strip())
        _require(type(revision) is int and 1 <= revision <= 2147483647)
        for text in (key, label):
            normalized = ''.join(c for c in unicodedata.normalize('NFKC', text).lower() if c.isalnum())
            _require(not any(word in normalized for word in _RESERVED))
        curve = payload['curve_ms']
        _require(isinstance(curve, list) and len(curve) == 101 and all(type(t) is int for t in curve)
                 and curve[0] == 0 and curve[-1] <= 1800000 and all(a < b for a, b in zip(curve, curve[1:])))
        start, end = payload['valid_from'], payload['valid_until']
        now = self.clock()
        _require(type(start) is int and type(end) is int and 0 < end-start <= 86400 and 0 < end-now <= 86400)
        self._deadline = self.monotonic() + (end - now)
        self.course = _circuit(payload['points_e7'], payload['crossings'], self._roads)
        self._line = Centreline(self.course)
        self.name, self.revision = label, revision
        self.valid_from, self.expires_at = start, end
        self._curve, self.duration_ms = tuple(curve), curve[-1]
        self.pause()
        self.tick()

    def tick(self):
        if not self.loaded:
            return False
        now, mono = self.clock(), self.monotonic()
        if now >= self.expires_at or mono >= self._deadline:
            self.clear()
            self.status = _EXPIRED
            return False
        if now < self.valid_from:
            self.active = False
            self._reset('ヒートの開始待ち')
            return False
        if self._last and mono - self._last[0] > _MAX_GAP:
            self._reset(_STALE)
        return True

    def cancel_confirmation(self):
        self.confirming = False
        self.status = '閉鎖走行の確認待ち'

    def confirm(self):
        if self.active or not self.tick() or not self._last:
            return
        if self.confirming:
            self.active, self.confirming = True, False
            self.status = '計測線の通過待ち'
        else:
            self.confirming = True
            self.status = '現地の閉鎖走行を確認'

    def fix(self, tm, received):
        if not self.tick():
            return
        if (not tm.racebox_connected or not tm.gnss_fix or tm.lat is None or tm.lon is None
                or not -90 <= tm.lat <= 90 or not -180 <= tm.lon <= 180
                or not 0 <= self.monotonic() - received <= _MAX_GAP):
            self._reset(_STALE)
            return
        utc, tow = tm.utc, tm.itow_ms
        timestamp = utc.timestamp() if isinstance(utc, datetime) and utc.tzinfo is timezone.utc else None
        if timestamp is not None and timestamp >= self.expires_at:
            self.clear()
            self.status = _EXPIRED
            return
        if (timestamp is None or timestamp < self.valid_from or abs(timestamp-self.clock()) > 2
                or type(tow) is not int or not 0 <= tow < _WEEK_MS):
            self._reset('GPS 時刻を確認')
            return
        stamp = round(timestamp * 1000)
        xy = self.course.local_point(tm.lat, tm.lon)
        previous = self._last
        found = None
        if previous and previous[5] <= _CORRIDOR_M and 0 < stamp - previous[1] <= 250:
            reach = _MAX_M_S * (stamp - previous[1]) / 1000 + _SLACK_M
            found = self._line.project(*xy, _CORRIDOR_M, previous[4], reach)
        # Off the reachable road: how far from the whole lap, or a jump to another part of it.
        distance, lateral = found or self._line.project(*xy, math.inf)
        if lateral > 1000:
            self.active = False
            self._reset('コース付近で確認してください')
            return
        self._last = received, stamp, tow, xy, distance, lateral
        if not self.active:
            if not self.confirming:
                self.status = '閉鎖走行の確認待ち'
            return
        if lateral > _CORRIDOR_M:
            self._reset('コース進入待ち')
            return
        if previous is None or previous[5] > _CORRIDOR_M:
            self.status = '計測線の通過待ち'
            return
        rx, last, old_tow, last_xy, progress, _ = previous
        dt = stamp - last
        advance = (distance-progress) % self.course.length_m
        if (not 0 < dt <= 250 or not 0 <= received-rx <= _MAX_GAP or (tow-old_tow) % _WEEK_MS != dt
                or max(advance, math.dist(xy, last_xy)) > _MAX_M_S * dt / 1000):
            self._reset(_INVALID)
            return
        if distance < progress and advance > 0:
            self._start = stamp - dt * distance / advance
        if self._start is None:
            return
        self.current = xy
        elapsed = stamp - self._start
        index = 100 * distance / self.course.length_m
        i = min(99, int(index))
        curve = self._curve
        target = curve[i] + (curve[i+1]-curve[i]) * (index-i)
        self.elapsed, self.delta = elapsed / 1000, (elapsed-target) / 1000
        self.status = '比較中'
        if elapsed >= self.duration_ms:
            self.reference = self.course.xy[0]
        else:
            j = bisect_right(curve, elapsed) - 1
            fraction = (elapsed-curve[j]) / (curve[j+1]-curve[j])
            self.reference = self.course.point_at((j+fraction) / 100 * self.course.length_m)
