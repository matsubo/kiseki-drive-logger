# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
# Makes all pictures of the app for the site again: uv run --script site/shots.py
# /// script
# requires-python = "==3.14.*"
# dependencies = ["pygame-ce==2.5.8", "resvg-py==0.6.0", "bleak==3.1.0", "dbus-fast==5.2.0"]
# ///
"""The app itself runs here, without a window, and is driven through a month that never was: its own drawing code, recorder,
lap timer and statistics get what a made-up car sends, by a clock of their own. The drives, the circuit, the times and the
names are invented; the car's place is in the open Pacific. Nothing reaches a network or a device.

The same pictures come out each time, in src/assets/screens or, to look at them first, in the folder given as an argument. From them
cards.py makes those for links, in public/og.
"""
from bisect import bisect_right
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import math
import os
from pathlib import Path
from random import Random
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import cards
import fonts

SITE = Path(__file__).resolve().parent
ROOT = SITE.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else SITE / 'src/assets/screens'

# The Japanese face of ROCKNIX, which the repository does not hold.
JAPANESE = fonts.fetched('https://github.com/notofonts/noto-cjk/raw/Sans2.004/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf',
                         '2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b')
os.environ |= {'TZ': 'Asia/Tokyo', 'SDL_VIDEODRIVER': 'dummy', 'SDL_AUDIODRIVER': 'dummy'}
time.tzset()
sys.path[:0] = [str(ROOT / 'rocknix'), str(ROOT / 'src'), str(ROOT / 'tests')]
import netguard  # noqa: E402 - from here on nothing reaches the network.

netguard.install()

import pygame as pg  # noqa: E402

import dm_core  # noqa: E402
import drive_mode_ui  # noqa: E402
from dm_cameras import CameraAlerts  # noqa: E402
from dm_live import RECORD_RATES, SensorHub  # noqa: E402
from dm_model import Course  # noqa: E402
import dm_pids  # noqa: E402
from dm_qr import encode  # noqa: E402
from dm_recording import COLUMNS  # noqa: E402
from dm_stats import Found, Run, day_of  # noqa: E402
from dm_summary import figures  # noqa: E402
import dm_update_panel  # noqa: E402
from dm_vehicle import VEHICLE  # noqa: E402
from dm_version import CHANGES  # noqa: E402
from dm_web_api import LINK_URI, Target  # noqa: E402
from drive_mode_ui import DRIVES, GNSS, HISTORY, SETTINGS, STATS, DriveModeUI  # noqa: E402

JAPAN = timezone(timedelta(hours=9))
GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc).timestamp() - 18  # Leap seconds.
HOME = 30.0, 155.0  # Nowhere: the open Pacific.
G = 9.80665
MASS, DRAG, ROLLING = 1080, .38, .013  # The car with its driver: kg, N per (m/s)², share of the weight.
AXLE = [ratio * VEHICLE.final for ratio in VEHICLE.ratios]
WHEEL_M = 1.905  # Round the tyre, 195/45R17.
SUPPORT = {'rpm': True, 'map_kpa': True, 'speed_obd': True, 'throttle_pct': True, 'coolant_c': True, 'intake_c': True,
           'voltage_v': True, 'baro_kpa': True, 'oil_c': False}  # As the ZC33S: no oil temperature.
PIDS = '01 03 04 05 06 07 0B 0C 0D 0E 0F 10 11 1C 1F 21 23 2E 2F 31 33 34 3C 41 42 43 44 45 46 47 49 4A 4C 51'


class Clock:
    """The time of this world: the wall's (UTC, s) and the one that never jumps."""

    def __init__(self):
        self.now, self.up = datetime(2026, 11, 28, 9, 12, tzinfo=JAPAN).timestamp(), 1000.0

    def pass_(self, seconds):
        self.now += seconds
        self.up += seconds

    def to(self, *when):
        self.pass_(datetime(*when, tzinfo=JAPAN).timestamp() - self.now)


clock = Clock()


class Datetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(clock.now, tz)


def own_time():
    """Every module of the app tells the time of this world. (The standard library, bound to its own, still waits by ours.)"""
    wall, steady = time.time, time.monotonic
    for module in list(sys.modules.values()):
        if not str(getattr(module, '__file__', '')).startswith((str(ROOT / 'rocknix'), str(ROOT / 'src'))):
            continue
        for name, value in list(vars(module).items()):
            if value is wall:
                setattr(module, name, lambda: clock.now)
            elif value is steady or name == '_elapsed' and module.__name__ != 'dm_display':
                setattr(module, name, lambda: clock.up)
            elif value is datetime and module.__name__.startswith('dm_web'):
                setattr(module, name, Datetime)
    time.time, time.monotonic = lambda: clock.now, lambda: clock.up


# ---------------------------------------------------------------- the car ----


def torque_most(rpm):
    """Nm, about as a small turbo engine gives it."""
    points = (0, 60), (1000, 110), (1800, 185), (2500, 230), (3500, 230), (5500, 180), (6500, 135), (9000, 60)
    for (a, x), (b, y) in zip(points, points[1:]):
        if rpm <= b:
            return x + (y - x) * (rpm - a) / (b - a)
    return 60


class Car:
    """What the sensors say of a car that moves as it is told: `move` for a time step."""

    def __init__(self, ambient, seed):
        self.random = Random(seed)
        self.v = self.a = self.lateral = 0.0
        self.lat, self.lon, self.heading = *HOME, 20.0
        self.ambient, self.coolant, self.intake = ambient, ambient + 12.0, ambient + 6.0
        self.hottest = 88.0  # The thermostat holds it there on the road.
        self.gear, self.rpm, self.boost, self.throttle, self.shifted = 1, 780.0, -.62, 0.0, 9.0
        self.up, self.down = 2200, 1300  # rpm at which this driver changes gear.
        self.volts, self.load, self.jitter = 14.1, 20.0, [0.0] * 4
        self.altitude, self.ran, self.fuel = 24.0, 0.0, 71.0

    def turns(self, gear, v=None):
        return (self.v if v is None else v) / WHEEL_M * AXLE[gear - 1] * 60

    def move(self, dt, v, lateral=0.0, at=None):
        """v (m/s), the G to the right, and the place (lat, lon, heading) where a course gives it."""
        r = self.random
        fresh = min(1, dt / .25)
        self.jitter = [x + (r.gauss(0, 1) - x) * fresh for x in self.jitter]
        self.a, self.v, self.ran = (v - self.v) / dt, v, self.ran + dt
        self.lateral = lateral
        if at:
            self.lat, self.lon, self.heading = at
        else:
            self.heading = (self.heading + math.degrees(lateral * G / max(v, 3) * dt if v > 1 else 0)) % 360
            self.lat += v * dt * math.cos(math.radians(self.heading)) / 110540
            self.lon += v * dt * math.sin(math.radians(self.heading)) / 111320 / math.cos(math.radians(self.lat))
        self.altitude += v * dt * .004 * math.sin(self.ran / 90)
        # The engine: the gear by its speed, then what it must give for this acceleration.
        self.shifted += dt
        if self.shifted > .7 and self.gear < 6 and self.turns(self.gear) > self.up:
            self.gear, self.shifted = self.gear + 1, 0.0
        while self.gear > 1 and self.turns(self.gear) < self.down and self.turns(self.gear - 1) < self.up * .97:
            self.gear -= 1
        if v < 1:
            self.gear = 1
        geared = self.turns(self.gear)
        slipping = self.gear == 1 and geared < 1500 and self.a > .2
        self.rpm = max(780 + 6 * self.jitter[0], 1500 + 40 * self.jitter[0] if slipping else geared)
        force = MASS * (self.a + (ROLLING * G if v > .3 else 0)) + DRAG * v * v
        torque = force * WHEEL_M / (2 * math.pi) / AXLE[self.gear - 1] / .9 if v > .3 else 8
        share = max(0.0, min(1.0, torque / torque_most(self.rpm)))
        wanted = -.7 if force < -200 else -.62 + 1.05 * min(1, torque / 135) if torque < 135 else .43 + .5 * min(
            1, (torque - 135) / 95)
        self.boost += (wanted - self.boost) * min(1, dt / .35)
        pressed = 0.0 if force < -200 else 100 * min(1, .13 + .87 * share ** 1.2) if v > .3 else 4.0
        self.throttle += (pressed - self.throttle) * min(1, dt / .15)
        self.load += (min(100, 18 + 82 * share) - self.load) * min(1, dt / .3)
        warm = self.hottest + 1.2 * math.sin(self.ran / 47)
        self.coolant += (warm - self.coolant) * dt / (190 if self.coolant < 80 else 60)
        hot = self.ambient + (10 if v > 8 else 21) + 9 * max(0, self.boost)
        self.intake += (hot - self.intake) * dt / 70
        self.volts += (14.15 - .25 * (v < 1) + .06 * self.jitter[1] - self.volts) * min(1, dt / 4)
        self.fuel -= self.rpm * self.load * dt * 2e-8

    @property
    def gps(self):
        stamp = datetime.fromtimestamp(round(clock.now, 3), timezone.utc)
        still = self.v < .3
        shake = .003 if still else .012 + .0006 * self.v
        lon_g = .031 + max(-1.1, min(.6, self.a / G)) + shake * self.jitter[2]  # The box sits a little askew.
        return dict.fromkeys(COLUMNS.values()) | dict(
            racebox_connected=True, itow_ms=round((clock.now - GPS_EPOCH) * 1000) % 604_800_000, fix='3D',
            sats=17, lat=self.lat, lon=self.lon, altitude_m=self.altitude, heading=self.heading,
            speed_gnss=max(0.0, self.v * 3.6 + (.12 if still else .06) * abs(self.jitter[3])), hacc_m=.42, sacc_kmh=.2,
            pdop=1.1, rate_hz=25.0, lon_g=lon_g, lat_g=self.lateral - .012 + shake * self.jitter[3], vert_g=1 + shake * self.jitter[0],
            roll_dps=0.0, pitch_dps=0.0, yaw_dps=0.0 if still else math.degrees(self.lateral * G / max(3, self.v)),
            utc=stamp, fix_status=3, fix_flags=1, coord_flags=0)

    @property
    def obd(self):
        return dict(obd_connected=True, obd_multi=True, obd_support=SUPPORT, baro_estimated=False, oil_c=None,
                    rpm=round(self.rpm * 4) / 4, speed_obd=float(round(self.v * 3.6)), coolant_c=float(round(self.coolant)),
                    intake_c=float(round(self.intake)), voltage_v=round(self.volts, 2), baro_kpa=101.0,
                    map_kpa=float(round(101 + 100 * self.boost)), throttle_pct=round(self.throttle, 1))

    @property
    def more(self):
        air = self.rpm * (101 + 100 * self.boost) * 1.37 / 2 / 60 * .0119 * .88
        return dict(load_pct=round(self.load, 1), timing_deg=round(32 - .24 * self.load, 1), maf_gps=round(air, 2),
                    rail_gauge_kpa=round(4000 + 110 * self.load, -1), throttle_rel_pct=round(self.throttle * .8, 1),
                    throttle_b_pct=round(14 + self.throttle * .8, 1), pedal_d_pct=round(15 + self.throttle * .6, 1),
                    pedal_e_pct=round(8 + self.throttle * .3, 1), throttle_command_pct=round(self.throttle * .9, 1),
                    stft_pct=round(1.4 * self.jitter[1], 2), ltft_pct=-1.56, equivalence_ratio=1.0, purge_pct=22.4,
                    ambient_c=round(self.ambient), fuel_level_pct=round(self.fuel, 1), engine_run_s=round(self.ran),
                    catalyst_b1s1_c=round(420 + 2.6 * self.load, 1), mil_distance_km=0, clear_distance_km=6184,
                    fuel_system1=2, dtc_stored='none', monitors='00070000')


def road(random, kmh, minutes):
    """An ordinary drive: (m/s, G to the right) a step, over streets with bends and traffic lights. Give it `dt`."""
    v, a, lateral = 0.0, 0.0, 0.0
    dt = yield
    left = minutes * 60
    while left > 0:
        for _ in range(random.randint(1, 3)):
            pace, length = random.uniform(.78, .97) * kmh / 3.6, random.uniform(260, 700)
            bend, run = random.uniform(-.17, .17), random.uniform(60, 120)
            start = random.uniform(80, length - 80)
            stop = _ == 0 and random.random() < .6
            while length > (1.0 if stop else 0):
                wanted = min(1.9, max(-1.5, (pace - v) * .6))
                if stop and v * v / 2 / 1.35 >= length - 2:
                    wanted = -v * v / 2 / max(.6, length)
                a += (wanted - a) * min(1, dt / .5)
                v = max(.9 if stop else 0.0, v + a * dt)
                target = bend if start - run < length < start else 0.0
                lateral += (target * (v * 3.6 / 50) ** 2 - lateral) * min(1, dt / .9)
                length, left = length - v * dt, left - dt
                dt = yield v, lateral
            if stop:
                v = a = lateral = 0.0
                rest = random.uniform(14, 48)
                while rest > 0:
                    rest, left = rest - dt, left - dt
                    dt = yield 0.0, 0.0
    while v > 0:
        v = v - 1.3 * dt if v > 1 else 0.0
        dt = yield v, 0.0
    while True:
        dt = yield 0.0, 0.0


# ------------------------------------------------------------ the circuit ----


# A closed course that nobody built (m east and north of its line), clockwise.
CORNERS = [(0, 0), (190, 6), (380, 4), (520, -22), (590, -92), (566, -176), (478, -204), (392, -176), (308, -194), (276, -268),
           (330, -340), (420, -392), (424, -478), (340, -524), (222, -498), (150, -420), (76, -344), (-24, -330), (-120, -372),
           (-222, -352), (-272, -262), (-246, -156), (-196, -60), (-110, -8)]


def smooth(corners, spacing):
    """The closed Catmull-Rom line through them, in even steps."""
    fine = []
    for i in range(len(corners)):
        p0, p1, p2, p3 = (corners[(i + k) % len(corners)] for k in (-1, 0, 1, 2))
        for step in range(60):
            t = step / 60
            fine.append(tuple(.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3)
                              for a, b, c, d in zip(p0, p1, p2, p3)))
    at = [0.0]
    for a, b in zip(fine, fine[1:] + fine[:1]):
        at.append(at[-1] + math.dist(a, b))
    count, points = round(at[-1] / spacing), []
    for k in range(count):
        s = at[-1] * k / count
        i = bisect_right(at, s) - 1
        a, b = fine[i], fine[(i + 1) % len(fine)]
        t = (s - at[i]) / (at[i + 1] - at[i])
        points.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return points


def degrees_e7(xy, lat=HOME[0] + .5, lon=HOME[1]):
    return [[round((lat + y / 110540) * 1e7), round((lon + x / 111320 / math.cos(math.radians(lat))) * 1e7)] for x, y in xy]


LINE = degrees_e7(smooth(CORNERS, 12))
TRACK = Course({'id': 'line', 'name': 'line', 'kind': 'circuit', 'points': [(a / 1e7, b / 1e7) for a, b in LINE]})
OWN = {'state': 'made-up', 'courses': [{'id': '6f1d0c1e-0000-4000-8000-000000000001', 'name': '見本サーキット', 'revision': 1,
                                        'direction': 'cw', 'points_e7': LINE, 'length_m': TRACK.length_m}]}


class Lapping:
    """The speed along TRACK that grip and engine allow, and a lap's own share of it."""
    STEP = 4

    def __init__(self):
        n = self.n = round(TRACK.length_m / self.STEP)
        self.step = TRACK.length_m / n
        heads = [math.radians(TRACK.heading_at(i * self.step)) for i in range(n)]
        bends = [((heads[(i + 3) % n] - heads[i - 3] + math.pi) % (2 * math.pi) - math.pi) / (6 * self.step) for i in range(n)]
        self.bends = [sum(bends[(i + k) % n] for k in range(-3, 4)) / 7 for i in range(n)]
        v = [min(55.0, math.sqrt(.88 * G / max(1e-4, abs(bend)))) for bend in self.bends]
        for _ in range(2):
            for i in range(n):
                pull = min(.38 * G, 76_000 / max(9, v[i - 1]) / MASS) - DRAG * v[i - 1] ** 2 / MASS
                v[i] = min(v[i], math.sqrt(v[i - 1] ** 2 + 2 * pull * self.step))
            for i in reversed(range(n)):
                v[i] = min(v[i], math.sqrt(v[(i + 1) % n] ** 2 + 2 * .78 * G * self.step))
        self.v = [sum(v[(i + k) % n] for k in range(-3, 4)) / 7 for i in range(n)]

    def at(self, values, s):
        i, t = divmod(s / self.step, 1)
        i = int(i) % self.n
        return values[i] + (values[(i + 1) % self.n] - values[i]) * t


def share_of(pace, wave):
    return lambda s: pace * (1 + .006 * math.sin(2 * math.pi * s / TRACK.length_m * 2 + wave))


# ---------------------------------------------------------------- the app ----


class World:
    """The app in its folder, with what the car says; `shoot` keeps a picture of its screen."""

    def __init__(self, root):
        self.root, self.logs, self.config = root, root / 'card/drive-logs', root / 'config'
        self.logs.parent.mkdir()
        self.config.mkdir()
        # Made-up addresses, of the range that no maker has.
        (self.config / 'devices.json').write_text(json.dumps({'racebox': '02:00:00:00:00:01', 'obd': '02:00:00:00:00:02'}))
        (self.config / 'settings.json').write_text(json.dumps({'web_auto': 'full', 'record_hz': {'street': 5}}))
        (self.config / 'web.courses').write_text(json.dumps(OWN))
        (self.config / 'web.courses').chmod(0o600)
        self.count, self.car = 0, None
        self.start()

    def start(self):
        ui = self.ui = DriveModeUI(windowed=True, config_dir=self.config)
        ui.speaker.play = lambda sound: None
        ui.auto.clock = ui.ghost.monotonic = lambda: clock.up
        ui.ghost.clock = lambda: clock.now
        ui.hub.start()
        ui.course['circuit'] = ui.routes('circuit')[0]
        ui.course_cursor['circuit'] = 0
        ui._time_course()

    def leave(self):
        """Its end without a word, as when the power goes. The next start goes on."""
        ui = self.ui
        ui.hub.close()
        ui.open.refresh(ui.hub.log.last_at, ui.true_utc)
        ui.open.save()
        ui.history.close()

    def settle(self):
        """The recorder's thread has written everything: its clock is ours."""
        log = self.ui.hub.log
        while log._pending.qsize() and log._worker.is_alive():
            time.sleep(0)

    def tell(self, dt):
        """What the car's sensors say now, and the app's frame."""
        clock.pass_(dt)
        ui, car, self.count = self.ui, self.car, self.count + 1

        def every(seconds):
            return self.count % max(1, round(seconds / dt)) == 0

        ui.hub.emit(car.gps)
        if every(.12):
            for name in ('rpm', 'map_kpa', 'speed_obd', 'throttle_pct'):
                ui.hub.emit(car.obd, name)
        if every(1):
            for name in ('coolant_c', 'intake_c', 'voltage_v', 'baro_kpa'):
                ui.hub.emit(car.obd, name)
        if every(.5):
            known = {} if 'supported_pids' in ui.hub.car else {'supported_pids': PIDS}
            ui.hub.note_car(known | car.more, '')
        ui.watch._seen[ui.storage_index] = clock.up, 'ok', None
        if not self.count % 20:
            self.settle()
        ui.update()

    def render(self):
        """A frame as the owner sees it once he has read what came up."""
        ui = self.ui
        ui.watch._seen[ui.storage_index] = clock.up, 'ok', None
        ui.render()

    def shoot(self, name, quiet=True):
        ui = self.ui
        if quiet:
            ui.notice, ui.toast = None, ('', 0)
        self.render()
        pg.image.save(ui.screen, str(OUT / f'{name}.png'))

    def drive(self, way, seconds, dt, until=None):
        """Along a road(), with a frame now and then."""
        for _ in range(round(seconds / dt)):
            self.car.move(dt, *way.send(dt))
            self.tell(dt)
            if not self.count % max(1, round(1 / dt)):
                self.render()
            if until and until():
                return
        if until:
            raise SystemExit(f'Not reached: {self.ui.panel.key}')

    def stand(self, seconds=1.0, dt=.04):
        for _ in range(round(seconds / dt)):
            self.car.move(dt, 0.0)
            self.tell(dt)
            if not self.count % 5:
                self.render()

    def brake(self):
        while self.car.v > 0:
            self.car.move(.04, self.car.v - .06 if self.car.v > 1 else 0.0)
            self.tell(.04)
            self.render()

    def go(self, mode, panel):
        """To a driving mode's panel by its keys."""
        index = [m.key for m in DRIVES].index(mode)
        self.ui._enter(index, [p.key for p in DRIVES[index].panels].index(panel))

    def setting(self, group, item=None):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel(group))
        if item:
            ui.row[group] = [i.key for i in ui.settings_items(group)].index(item)

    def record(self):
        self.ui._hold_record()

    def end(self):
        self.ui._hold_end()
        self.settle()
        self.ui.notice = None


# ------------------------------------------------------------ a day of laps ----


def drags(w):
    """Two starts on the closed straight, and the braking after them."""
    car = w.car = Car(13, 3)
    car.up, car.down, car.coolant, car.intake = 6050, 2600, 84.0, 22.0
    w.go('drag', 'drag')
    w.record()
    for grip, power in ((.57, 80_000), (.54, 84_000)):
        w.stand(4)
        v = gone = 0.0
        dt = .04
        while gone < 415:
            pull = min(grip * G, power / max(6, v) / MASS) - DRAG * v * v / MASS
            if car.shifted < .24 and car.gear > 1:
                pull = -.3  # The clutch.
            v += pull * dt * min(1, .5 + v)
            gone += v * dt
            car.move(dt, v)
            w.tell(dt)
        while v > 0:
            v = max(0.0, v - .97 * G * dt)
            car.move(dt, v)
            w.tell(dt)
    w.stand(2)
    w.shoot('drag')
    w.end()


def laps(w):
    lapping, length, dt = Lapping(), TRACK.length_m, .04
    car = w.car = Car(14, 5)
    car.up, car.down, car.coolant, car.intake = 6050, 3900, 86.0, 21.0
    ui = w.ui
    w.go('circuit', 'lap')
    s, lap = length - 420, 0
    paces = [.90, .955, .968, .975, .980, .989, .992, .982, .985]
    waves = [0, 1.0, 4.4, 2.6, 5.4, 1.4, 3.1, .4, 2.2]
    reference = share_of(.957, 2.0)
    curve, seconds = [], 0.0
    for i in range(101):
        curve.append(round(seconds * 1000))
        for k in range(20):
            here = (i + k / 20) / 100 * length
            seconds += length / 2000 / (lapping.at(lapping.v, here % length) * reference(here))

    def place():
        lat, lon = TRACK.latlon_at(s)
        car.lat, car.lon, car.heading = lat, lon, TRACK.heading_at(s)
        return lat, lon, car.heading

    place()
    car.move(dt, 0.0, 0.0, place())
    w.record()
    for _ in range(100):
        car.move(dt, 0.0, 0.0, place())
        w.tell(dt)
    w.go('circuit', 'course')
    ui.course_cursor['circuit'] = [course.id for course in ui.routes('circuit')].index('fuji')
    w.shoot('course')
    w.go('circuit', 'lap')
    pictures = {  # (lap, where on it): what is taken there
        (5, .565): 'lap', (5, .72): 'gear', (5, .80): 'g', (6, .64): 'ghost', (8, .87): 'graph-heat'}
    screens = {(5, .60): ('circuit', 'gear'), (5, .73): ('circuit', 'g'), (5, .90): ('circuit', 'ghost'),
               (6, .67): ('circuit', 'graph')}
    done = set()
    v = 0.0
    while lap < 9:
        share = share_of(paces[min(lap, 8)], waves[min(lap, 8)])
        wanted = lapping.at(lapping.v, s) * share(s)
        v = min(wanted, v + .4 * G * dt)
        s += v * dt
        if s >= length:
            s, lap = s - length, lap + 1
            car.hottest = 88 + 2.4 * max(0, lap - 1)
        car.move(dt, v, v * v * lapping.at(lapping.bends, s) / G, place())
        w.tell(dt)
        if not w.count % 10:
            w.render()
        for (when, where), target in screens.items():
            if (when, where) not in done and lap == when and s >= where * length:
                done.add((when, where))
                w.go(*target)
                if target[1] == 'ghost':
                    ui.ghost.stage(dict(schema='kiseki.ghost/2', course_id='sample-circuit', label='見本サーキット  3 組目', revision=2,
                                        valid_from=int(clock.now) // 1800 * 1800, valid_until=int(clock.now) // 1800 * 1800 + 3600,
                                        points_e7=degrees_e7(smooth(CORNERS, length / 150)), crossings=[], curve_ms=curve))
        if ui.panel.key == 'ghost' and lap == 5 and s > .93 * length and not ui.ghost.active:
            ui.act('A')  # Shown, then confirmed, before the line.
        for (when, where), name in pictures.items():
            if (when, where) not in done and lap == when and s >= where * length:
                done.add((when, where))
                w.shoot(name)
    print(f'{length:.0f} m,', ', '.join(f'{one.time:.2f}' for one in ui.timer.laps))
    while v > 0:
        v = max(0.0, v - 2.5 * dt)
        s += v * dt
        car.move(dt, v, 0.0, place())
        w.tell(dt)
    w.end()


# -------------------------------------------------------- a month of drives ----


# Each a drive of the made-up month: day, hour, minute, for how long, and what the road allows (km/h).
DRIVES_BEFORE = ((2, 7, 42, 26, 50), (5, 10, 15, 44, 60), (6, 16, 5, 31, 50), (9, 7, 40, 27, 50), (12, 13, 20, 52, 60),
                 (13, 9, 30, 38, 50), (16, 18, 25, 24, 40), (19, 11, 10, 47, 60), (20, 15, 45, 33, 50), (23, 9, 5, 58, 60))


def month(w):
    for number, (day, hour, minute, minutes, limit) in enumerate(DRIVES_BEFORE):
        clock.to(2026, 12, day, hour, minute)
        w.go('street', 'dash')
        car = w.car = Car(9, 20 + number)
        way = road(Random(40 + number), limit, minutes)
        next(way)
        car.move(.5, 0.0)
        w.tell(.5)
        w.record()
        w.drive(way, minutes * 60 + 90, .5)
        w.end()


def interrupted(w):
    """The drive of the 25th, cut off on the way: the app goes on by itself."""
    clock.to(2026, 12, 25, 18, 31)
    w.go('street', 'dash')
    w.car = Car(7, 31)
    way = road(Random(52), 50, 40)
    next(way)
    w.car.move(.2, 0.0)
    w.tell(.2)
    w.record()
    w.drive(way, 660, .2)
    w.leave()
    clock.pass_(21)
    w.start()
    w.render()
    w.drive(way, 5, .2)
    w.shoot('resumed', quiet=False)
    w.drive(way, 1500, .2)
    w.end()
    # The goal for the next drive: how much of it has a speed.
    ui = w.ui
    ui._enter(HISTORY)
    look(w, 0)
    ui.act('RIGHT')
    ui.act('A')
    assert ui.history.message == '次回目標を保存しました', ui.history.message
    ui.act('B')
    ui.act('B')


def look(w, index):
    """A run's details, once its numbers are there."""
    ui = w.ui
    ui._coach_gate()
    ui.history.detail(index, ui.hub.log.path)
    if ui.history.summary_job:
        ui.history.summary_job.join()
    ui.history.poll()


def sent(w):
    """KISEKI Web has them all, but for the newest."""
    entries = w.ui.history.entries
    for entry in entries[1:]:
        entry.uploads = frozenset({'detail'})


def add_up(w):
    """統計, from the files."""
    ui, runs = w.ui, []
    for path in sorted(w.logs.glob('racebox-????????-??????-????????.csv')):
        if path != ui.hub.log.path:
            found = figures(w.logs, path, threading.Event())
            runs.append((path, Run.of(day_of(found.start_ns / 1e9), found)))
    ui.stats.collector.found = Found(tuple(runs))
    ui.stats._live = [live for live in ui.stats._live if live.log is ui.hub.log]


def linked(ui):
    panel = ui.web
    panel.saved = panel.linked = panel.renews = panel.tells_lost = True
    panel.target = Target('sample-driver', str(UUID(int=0x5A3D1E70_0000_4000_8000_00000000002A)),
                          datetime.fromtimestamp(clock.now, timezone.utc) + timedelta(days=90))
    panel.device.supports_summary = panel.device.supports_v2 = panel.device.supports_auto = True
    return panel


def today(w):
    """The 26th: the screens of the road, and with the car parked all the rest."""
    clock.to(2026, 12, 26, 9, 48)
    ui, car = w.ui, Car(8, 9)
    w.car = car
    w.go('street', 'dash')
    way = road(Random(77), 50, 200)
    next(way)
    w.stand(4)
    ui.notice = None
    w.record()
    w.render()
    w.stand(1)
    w.shoot('started', quiet=False)
    ui.notice = None
    w.drive(way, 1330, .1)

    def cruising(low, high, gear=None, boost=None):
        def reached():
            return (low <= car.v * 3.6 <= high and (gear is None or car.gear == gear) and car.shifted > 1.2
                    and (boost is None or car.boost >= boost))
        return reached

    def at(name, panel, until):
        w.go('street', panel)
        w.drive(way, 900, .04, until)
        w.shoot(name)

    at('graph', 'graph', cruising(44, 49, 4))
    at('dash', 'dash', cruising(45, 48, 4))
    at('boost', 'boost', cruising(24, 46, None, .15))
    ui.act('A')
    w.shoot('peak')
    ui.act('A')
    # A camera that is not there, ahead on this road.
    w.go('street', 'dash')
    w.drive(way, 900, .04, lambda: 43 <= car.v * 3.6 <= 47 and abs(car.lateral) < .004 and car.shifted > 2)
    ahead = 640 / 110540
    head = math.radians(car.heading)
    file = w.root / 'cameras.json'
    file.write_text(json.dumps({'cameras': [{'lat': car.lat + ahead * math.cos(head), 'maxspeed': 60,
                                             'lon': car.lon + ahead * math.sin(head) / math.cos(math.radians(car.lat))}]}))
    real, ui.cameras = ui.cameras, CameraAlerts(file)
    speed = car.v
    while ui.camera is None or ui.camera[0] > 420:
        car.move(.04, speed + .1 * math.sin(car.ran))
        w.tell(.04)
        w.render()
    while ui.display._screen is not None:  # The half second in which the picture is not inverted.
        car.move(.04, speed)
        w.tell(.04)
        w.render()
    w.shoot('camera')
    ui.cameras = real
    # Off at a green light, up to what the road allows, in the lowest gear.
    w.go('street', 'shift')
    w.brake()
    w.stand(8)
    car.up = 6400
    while car.rpm < 6020:
        car.move(.04, car.v + .1)
        w.tell(.04)
        w.render()
    w.shoot('shift')
    car.up = 2200
    w.brake()
    w.stand(6)
    parked(w)


def parked(w):
    ui, car = w.ui, w.car
    w.go('street', 'dash')
    w.stand(1)
    ui.chord_at = clock.up - 1.7  # L2 and R2 held for so long.
    w.shoot('hold')
    ui.chord_at = None
    ui._hold_record()
    w.shoot('paused', quiet=False)
    ui.notice = None
    clock.pass_(3)
    ui._hold_record()
    ui.notice = None
    w.stand(4)

    ui.menu_open, ui.menu_cursor, ui.menu_panel = True, 1, None
    ui.panel_idx['circuit'] = 0
    w.shoot('menu')
    ui.menu_open = False
    ui._enter([m.key for m in DRIVES].index('touge'), 0)
    routes = ui.routes('touge')
    ui.course_cursor['touge'] = [route.id for route in routes].index('tsubaki')
    ui.act('A')
    ui.progress['touge'] = ui.course['touge'].length_m * .42
    w.shoot('touge')
    w.go('street', 'graph')
    ui.act('A')
    ui.graph_pick = 9
    w.stand(1)
    w.shoot('graph-pick')
    ui.act('B')
    ui._enter(GNSS)
    w.stand(1)
    w.shoot('satellites')

    add_up(w)
    ui._enter(HISTORY)
    sent(w)
    lapped = next(i for i, entry in enumerate(ui.history.entries) if entry.best is not None)
    ui.history.index = lapped
    ui.auto.waiting = 0
    w.shoot('history')
    look(w, lapped)
    w.shoot('run-laps')
    ui.act('B')
    look(w, next(i for i, entry in enumerate(ui.history.entries) if '20261212' in entry.path.stem))
    w.shoot('run')
    ui.act('B')
    ui._enter(HISTORY, STATS)
    ui.stats.select('month', ui.utc_now)
    w.shoot('statistics')

    w.setting('record', 'rate_street')
    w.shoot('settings-recording')
    w.setting('devices', 'scan')
    w.shoot('settings-devices')
    ui.car_list = 0
    w.shoot('car-data')
    ui.car_list = None
    w.setting('vehicle', 'shift_rpm')
    w.shoot('settings-vehicle')
    w.setting('info', 'guide')
    w.shoot('guide')
    ui._enter(SETTINGS, ui._settings_panel('web'))
    panel = linked(ui)
    ui.auto.choice = 'off'  # As before the first link.
    panel.code, panel.deadline = 'SMPL-DRVR', clock.up + 286
    panel.qr, panel.screen = encode(f'{LINK_URI}?user_code={panel.code}'), 'code'
    w.shoot('web-link')
    ui.auto.choice, ui.auto.quick = 'full', True
    panel._reset()
    linked(ui)
    panel.screen, panel.auto_cursor = 'auto', 4
    w.shoot('web-auto')

    w.end()
    ui._enter(HISTORY)
    sent(w)
    path = ui.history.entries[0].path
    look(w, 0)
    ui.act('RIGHT')
    assert ui.history.view == 'vehicle', ui.history.view
    ui.act('A')
    w.shoot('goal')
    ui.act('B')
    ui._enter(HISTORY, 1, path)
    panel = linked(ui)
    panel.summary, panel.position, panel.utc, panel.screen = False, True, False, 'options'
    w.shoot('web-send')

    # The version before, with what the newest one brings.
    ui._enter(SETTINGS, ui._settings_panel('info'))
    work = ui.updater.work
    work.able, work.asked, work.size = True, True, 2_100_000
    work.home = SimpleNamespace(before=lambda: 'before')
    version, _, notes, _ = CHANGES[0]
    work.offer = SimpleNamespace(version=version, notes=notes[:3], app='new')
    ui.row['info'] = 2
    with patch.object(dm_update_panel, 'VERSION', CHANGES[1][0]):
        w.shoot('update')
    work.offer = None

    # Off again without a recording.
    way = road(Random(6), 50, 10)
    next(way)
    w.go('street', 'dash')
    w.drive(way, 60, .1, lambda: ui.notice is not None and ui.notice.title == '記録していません' and car.v * 3.6 > 30)
    w.shoot('forgotten', quiet=False)


def count():
    """The numbers that the home page names, from the app itself."""
    return {'hz': max(RECORD_RATES), 'readings': sum(value.unit != 'code' for value in dm_pids.VALUES.values())}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'numbers.json').write_text(json.dumps(count(), indent=2) + '\n')
    for old in OUT.glob('*.png'):
        old.unlink()
    for name in 'install', 'network':  # What KISEKI.sh in PORTS shows before the app runs.
        (OUT / f'start-{name}.png').write_bytes((ROOT / f'rocknix/splash-{name}.png').read_bytes())
    noto = '/usr/share/fonts/truetype/noto-cjk/NotoSansCJKsc-Regular.otf'
    own_time()
    said, names = io.StringIO(), Random(1)
    with (tempfile.TemporaryDirectory() as folder,
          patch.object(dm_core, 'Path', lambda path: JAPANESE if path == noto else Path(path)),
          patch('dm_display._inverted', return_value=False), patch('dm_display.handheld_battery', return_value=(82, False)),
          patch('dm_update_panel.handheld_battery', return_value=(82, False)),
          patch('dm_recording.secrets', SimpleNamespace(token_hex=lambda size: names.randbytes(size).hex())),
          patch.object(SensorHub, '_connect', lambda hub, kind, address: None)):
        root = Path(folder)
        with patch.object(drive_mode_ui, 'destination', lambda index: (root / 'card/drive-logs', None)):
            try:
                with redirect_stdout(said):
                    w = World(root)
                drags(w)
                clock.to(2026, 11, 28, 10, 41)
                laps(w)
                month(w)
                interrupted(w)
                today(w)
            finally:
                w.ui.hub.close()
                w.ui.history.close()
                vars(w.ui).pop('display', None)
    cards.draw(OUT, OUT / 'og' if len(sys.argv) > 1 else SITE / 'public/og')
    pg.quit()
    print(len(list(OUT.glob('*.png'))), 'pictures in', OUT)


if __name__ == '__main__':
    main()
