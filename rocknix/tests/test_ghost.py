# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from random import Random
import unittest

from dm_ghost import Ghost
from dm_model import Course, Telemetry


EPOCH = 1_800_000_000
POINTS = [[0, 0], [0, 5000], [0, 10000], [5000, 10000], [10000, 10000],
          [10000, 5000], [10000, 0], [5000, 0]]
# The bundled circuits as KISEKI Web serves them, with the distance of each point along its lap.
LAYOUTS = {row['id']: row for row in json.loads(
    (Path(__file__).parent / 'fixtures/web-layouts.json').read_text(encoding='utf-8'))['layouts']}
OVERPASSES = 'suzuka', 'spa-nishiura', 'central'


def ring_curve():
    """Arrival at each percent of POINTS, two seconds a side: a degree of latitude is shorter here."""
    sides = 111.32, 110.54, 111.32, 110.54
    curve = []
    for percent in range(100):
        left, i = sum(sides) * percent / 100, 0
        while left >= sides[i]:
            left -= sides[i]
            i += 1
        curve.append(round((i + left / sides[i]) * 2000))
    return [*curve, 8000]


def grant(**changes):
    return dict(schema='kiseki.ghost/2', course_id='test-track', label='Test track', revision=1,
                valid_from=EPOCH - 1, valid_until=EPOCH + 60, points_e7=POINTS, crossings=[],
                curve_ms=ring_curve()) | changes


def layout(key, **changes):
    return grant(points_e7=LAYOUTS[key]['points_e7'], crossings=LAYOUTS[key]['crossings'], **changes)


class GhostTests(unittest.TestCase):
    def setUp(self):
        self.ms = self.offset = 0
        self.tm = Telemetry(racebox_connected=True, fix='3D', speed_gnss=0)
        self.g = Ghost(clock=lambda: EPOCH + self.ms / 1000 + self.offset,
                       monotonic=lambda: self.ms / 1000)
        self.g.stage(grant())

    def sample(self, lat, lon, dt=100, *, speed=50, tow_offset=0, utc_offset=0):
        self.ms += dt
        self.tm.lat, self.tm.lon = lat / 1e7, lon / 1e7
        self.tm.speed_gnss = speed
        self.tm.itow_ms = (604799850 + self.ms + tow_offset) % 604800000
        self.tm.utc = datetime.fromtimestamp(EPOCH + self.ms / 1000 + utc_offset, timezone.utc)
        self.g.fix(self.tm, self.ms / 1000)

    def arm(self, lat=500, lon=0):
        self.sample(lat, lon, speed=0)
        self.g.confirm()
        self.assertTrue(self.g.confirming)
        self.assertFalse(self.g.active)
        self.g.confirm()
        self.assertTrue(self.g.active)

    def test_week_rollover_crossing_and_both_interpolations(self):
        self.arm()
        self.sample(0, 500, 200)
        self.assertAlmostEqual(self.g.elapsed, .1, delta=.001)
        self.assertAlmostEqual(self.g.delta, 0, delta=.001)
        self.sample(0, 1000, 200)
        self.assertAlmostEqual(self.g.delta, .1, delta=.001)
        x, y = self.g.course.xy[0]
        self.assertAlmostEqual(self.g.current[0] - x, 11.132)
        self.assertAlmostEqual(self.g.reference[0] - x, 16.698, delta=.02)
        self.assertAlmostEqual(self.g.reference[1], y)

    def test_full_directed_lap_resets_at_next_start_and_not_on_touch_or_reverse(self):
        self.arm()
        for i in range(81):
            segment, step = divmod(i, 10)
            a, b = POINTS[segment % 8], POINTS[(segment+1) % 8]
            self.sample(*(start + (end-start) * step // 10 for start, end in zip(a, b)))
            self.assertAlmostEqual(self.g.elapsed, (i % 80) / 10)
            self.assertAlmostEqual(self.g.delta, 0, delta=.002)
        self.sample(500, 0)
        self.assertIsNone(self.g.delta)
        self.sample(0, 0)
        self.assertIsNone(self.g.delta)

    def test_clock_jump_and_sensor_loss_discard_visible_comparison(self):
        self.arm()
        self.sample(0, 0)
        self.sample(0, 500, utc_offset=-.1)
        self.assertIsNone(self.g.reference)
        self.assertIsNone(self.g.delta)
        self.sample(500, 0)
        self.sample(0, 0)
        self.assertIsNotNone(self.g.delta)
        self.tm.racebox_connected = False
        self.sample(0, 500)
        self.assertIsNone(self.g.current)
        self.assertIsNone(self.g.elapsed)
        self.tm.racebox_connected = True
        self.sample(0, 1000)
        self.assertIsNone(self.g.delta)

    def test_gnss_expiry_with_wall_clock_behind_discards_entire_slot(self):
        self.g.stage(grant(valid_until=EPOCH+1))
        self.arm()
        self.sample(0, 0)
        self.sample(0, 500, utc_offset=.7)
        self.assertFalse(self.g.loaded)
        self.assertFalse(self.g.active)
        self.assertIsNone(self.g.reference)

    def test_ahead_signed_delta_and_ghost_waits_at_finish_without_extrapolation(self):
        self.arm()
        self.sample(0, 0)
        self.sample(0, 750)
        self.assertAlmostEqual(self.g.delta, -.05, delta=.001)
        for _ in range(40):
            self.sample(0, 750, 200, speed=0)
        self.assertEqual(self.g.reference, self.g.course.xy[0])
        self.assertAlmostEqual(self.g.elapsed, 8.1)
        self.assertAlmostEqual(self.g.delta, 7.95, delta=.001)

    def test_moving_passenger_can_arm_only_with_verified_time_proximity_and_consent(self):
        self.sample(300000, 0, speed=0)
        self.g.confirm()
        self.assertFalse(self.g.confirming)
        self.sample(-40000, 0, speed=0, utc_offset=-4)
        self.g.confirm()
        self.assertFalse(self.g.confirming)
        self.tm.speed_obd = 55
        self.sample(-40000, 0)
        self.g.confirm()
        self.assertTrue(self.g.confirming)
        self.sample(500, 0)
        self.sample(0, 0)
        self.assertFalse(self.g.active)
        self.assertIsNone(self.g.delta)
        self.g.confirm()
        self.assertTrue(self.g.active)
        self.sample(0, 500)
        self.assertIsNone(self.g.elapsed)
        self.sample(0, 0)
        self.sample(500, 0)
        self.sample(0, 500, 200)
        self.assertAlmostEqual(self.g.elapsed, .1, delta=.001)

    def test_bad_chain_never_bridges_to_next_fix(self):
        for lat, lon, dt, offset in ((0, 0, 100, 0), (0, 750, 251, 0), (0, 9000, 40, 0),
                                     (-3000, 500, 100, 0), (0, 750, 100, -100)):
            with self.subTest(lat=lat, lon=lon, dt=dt, offset=offset):
                self.g.stage(grant())
                self.arm()
                self.sample(0, 500, 200)
                self.assertIsNotNone(self.g.delta)
                self.sample(lat, lon, dt, tow_offset=offset)
                self.assertIsNone(self.g.elapsed)
                self.assertIsNone(self.g.reference)
                self.assertIsNone(self.g.current)
                self.sample(0, 1000)
                self.assertIsNone(self.g.delta)

    def test_stale_clock_and_no_fix_reset_even_when_no_new_position_arrives(self):
        self.arm()
        self.sample(0, 0)
        self.ms += 251
        self.g.tick()
        self.assertIsNone(self.g.current)
        self.assertIsNone(self.g.delta)
        self.sample(0, 500)
        self.assertIsNone(self.g.elapsed)
        self.tm.fix = 'NO FIX'
        self.sample(0, 900)
        self.assertIsNone(self.g.current)
        self.assertIsNone(self.g.reference)

    def test_slot_start_end_rollback_and_revocation(self):
        self.g.stage(grant(valid_from=EPOCH+2, valid_until=EPOCH+3))
        self.sample(500, 0, speed=0)
        self.g.confirm()
        self.assertFalse(self.g.confirming)
        self.ms = 2000
        self.arm()
        self.offset = -1
        self.ms = 3000
        self.g.tick()
        self.assertFalse(self.g.loaded)
        self.assertIsNone(self.g.course)
        self.g.stage(grant())
        self.g.clear()
        self.assertFalse(self.g.loaded)
        self.assertFalse(self.g.active)
        self.assertFalse(self.g.name)

    def test_open_road_veto_checks_segments_and_corridor_not_the_whole_area(self):
        # The open road crosses a long circuit edge, away from the supplied
        # vertices. The U also surrounds a separate track without touching it.
        road = Course(dict(id='ridge', name='Ridge', kind='touge', public_road=True,
                           points=[[.00025, -.002], [.00025, .002], [.005, .002], [.005, -.002]]))
        ghost = Ghost(clock=lambda: EPOCH, courses=[road])
        for fields in (dict(course_id='ridge', points_e7=[[a+25000, b] for a, b in POINTS]),
                       dict(points_e7=POINTS), dict(points_e7=[[a+4500, b] for a, b in POINTS])):
            with self.assertRaises(ValueError):
                ghost.stage(grant(**fields))
        # Safely inside the bounds, spanning the imaginary closing edge.
        ghost.stage(grant(points_e7=[[a+25000, b-25000] for a, b in POINTS]))
        self.assertTrue(ghost.loaded)

    def test_bundled_public_roads_are_excluded_but_no_distinct_circuit_is(self):
        from dm_ghost import _overlaps_public, _public_roads
        from dm_model import load_courses
        routes = load_courses()
        roads = _public_roads(routes)
        for route in routes:
            with self.subTest(route=route.id):
                line = [(round(lat*1e7), round(lon*1e7)) for lat, lon in route.latlon]
                public = route.public_road or route.kind == 'touge'
                self.assertEqual(_overlaps_public(roads, line), public)
                if public:
                    lat, lon = line[len(line)//2]
                    with self.assertRaises(ValueError):
                        self.g.stage(grant(points_e7=[[lat+a, lon+b] for a, b in POINTS]))

    def test_schema_and_reserved_geometry_fail_closed(self):
        for values in (dict(extra=True), dict(label='公道'), dict(course_id='to-u-ge'), dict(course_id='jingu-gaien'),
                       dict(course_id='hakone-main'), dict(label='a\nb'), dict(revision=True), dict(revision=2**31),
                       dict(valid_until=EPOCH), dict(valid_until=EPOCH+86401), dict(valid_from=EPOCH-86400),
                       dict(points_e7=POINTS[:-1]), dict(points_e7=POINTS[::-1]+[POINTS[0]]),
                       dict(points_e7=POINTS[:2]+POINTS[4:6]+POINTS[2:4]+POINTS[6:]),
                       dict(points_e7=[[356760000+a,1397160000+b] for a,b in POINTS]),
                       dict(curve_ms=[0]*101), dict(curve_ms=list(range(100))), dict(curve_ms=list(range(100))+[1800001])):
            with self.subTest(fields=values.keys()), self.assertRaises(ValueError):
                self.g.stage(grant(**values))
            self.assertFalse(self.g.loaded)

    def test_lap_distances_are_those_of_the_web(self):
        self.assertEqual(len(LAYOUTS), 17)
        for key, row in LAYOUTS.items():
            with self.subTest(layout=key):
                self.g.stage(layout(key))
                course = self.g.course
                self.assertEqual(len(course.xy), len(row['starts']))
                for here, web in zip(course.cum, [*row['starts'], row['length']], strict=True):
                    self.assertAlmostEqual(here, web, delta=.1)
                for (lat, lon), web in zip(row['points_e7'], row['starts']):
                    self.assertAlmostEqual(math.dist(course.point_at(web), course.local_point(lat/1e7, lon/1e7)),
                                           0, delta=.1)

    def test_only_the_overpasses_listed_are_accepted(self):
        for key in OVERPASSES:
            pair, = LAYOUTS[key]['crossings']
            i, j = pair
            for crossings in ([], [[j, i]], [pair, pair], [[i+1, j]], [pair, [0, 5]], [[float(i), j]], [[i, j, 0]],
                              [[i]], [i, j], {}, None, '[]'):
                with self.subTest(layout=key, crossings=crossings), self.assertRaises(ValueError):
                    self.g.stage(layout(key) | dict(crossings=crossings))
                self.assertFalse(self.g.loaded)
        for crossings in ([[0, 5]], [[False, 5]]):
            with self.subTest(crossings=crossings), self.assertRaises(ValueError):
                self.g.stage(grant(crossings=crossings))

    def test_nested_overpasses_are_accepted_in_any_order(self):
        # The Web lists them by the later edge.
        points = [[42500, 40000], [32500, 40000], [47500, 25000], [42500, 15000], [35000, 12500],
                  [47500, 5000], [2500, 7500], [47500, 0], [7500, 15000]]
        for crossings in ([[5, 7], [1, 8]], [[1, 8], [5, 7]]):
            with self.subTest(crossings=crossings):
                self.g.stage(grant(points_e7=points, crossings=crossings))
                self.assertTrue(self.g.loaded)
        for crossings in ([[5, 7]], [[5, 7], [1, 8], [5, 7]], [[7, 5], [1, 8]]):
            with self.subTest(crossings=crossings), self.assertRaises(ValueError):
                self.g.stage(grant(points_e7=points, crossings=crossings))

    def test_the_old_schema_measured_on_another_grid_is_never_compared(self):
        old = grant(schema='kiseki.ghost/1')
        with self.assertRaises(ValueError):
            self.g.stage(old)
        del old['crossings']
        for schema in ('kiseki.ghost/1', 'kiseki.ghost/2'):
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                self.g.stage(old | dict(schema=schema))
            self.assertFalse(self.g.loaded)

    def drive(self, course, metres, noise, step=4):
        """Constant 40 m/s in 100 ms steps from 60 m before the line; yields the distance of each fix."""
        for i in range(int((metres + 60) / step)):
            s = i * step - 60
            lat, lon = course.latlon_at(s)
            dx, dy = noise(s)
            self.sample((lat + dy / 110540) * 1e7, (lon + dx / course.kx) * 1e7, speed=144)
            if not i:
                self.g.confirm()
                self.g.confirm()
                self.assertTrue(self.g.active)
            yield s

    def test_delta_stays_continuous_over_an_overpass(self):
        # The reference drove at 40 m/s too, so the delta is only the positioning error along the lap.
        for key in OVERPASSES:
            row = LAYOUTS[key]
            course = Course(dict(id=key, name=key, kind='circuit',
                                 points=[(a / 1e7, b / 1e7) for a, b in row['points_e7']]))
            grid = layout(key, valid_until=EPOCH + 3600,
                          curve_ms=[round(course.length_m * i / 4) for i in range(101)])
            roads = self.passes(course, *row['crossings'][0])
            for name, noise in (('exact', lambda s: (0, 0)), ('drifting', self.drift()),
                                ('nearer the other road', lambda s: self.pull(course, roads, s))):
                with self.subTest(layout=key, noise=name):
                    self.setUp()
                    self.g.stage(grid)
                    near, before = 0, None
                    for s in self.drive(course, 1.2 * course.length_m, noise):
                        if s <= 0:
                            continue
                        self.assertEqual(self.g.status, '比較中', s)
                        self.assertAlmostEqual(self.g.delta, 0, delta=.3)
                        if before is not None and s % course.length_m > 4:
                            self.assertAlmostEqual(self.g.delta, before, delta=.2)
                        before = self.g.delta
                        near += any(abs(s - at) < 20 for at, _ in roads)
                    self.assertGreaterEqual(near, 18)

    @staticmethod
    def passes(course, i, j):
        """The distance of each pass over the crossing, and the direction of the other road there."""
        (x, y), (u, v), (a, b), (c, d) = (course.xy[k % len(course.xy)] for k in (i, i + 1, j, j + 1))
        cross = (u-x) * (d-b) - (v-y) * (c-a)
        f = ((a-x) * (d-b) - (b-y) * (c-a)) / cross
        g = ((a-x) * (v-y) - (b-y) * (u-x)) / cross
        one, two = course.cum[i+1] - course.cum[i], course.cum[j+1] - course.cum[j]
        return ((course.cum[i] + f*one, ((c-a)/two, (d-b)/two)), (course.cum[j] + g*two, ((u-x)/one, (v-y)/one)))

    @staticmethod
    def pull(course, roads, s):
        """Positioning error that puts a fix within 5 m of the crossing exactly on the other road."""
        for at, (ux, uy) in roads:
            if abs(s - at) <= 5:
                x, y = course.point_at(at)
                px, py = course.point_at(s)
                along = (px-x)*ux + (py-y)*uy
                return x + along*ux - px, y + along*uy - py
        return 0, 0

    @staticmethod
    def drift():
        """GNSS error wandering over 5 s, sigma 2 m."""
        rng = Random(1)
        rho = math.exp(-.1 / 5)
        kick = 2 * math.sqrt(1 - rho*rho)
        error = [rng.gauss(0, 2), rng.gauss(0, 2)]

        def noise(_s):
            error[:] = [rho*e + rng.gauss(0, kick) for e in error]
            return error
        return noise
