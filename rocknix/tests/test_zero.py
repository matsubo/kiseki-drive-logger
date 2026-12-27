# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The G zero kept by itself: one measurement a stop, the median of five, and which way is forward."""
import json
import math
import os
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import pygame as pg

from dm_core import fmt
from dm_imu import ACCEL, STOPS, AutoZero, Leveling
from drive_mode_ui import DRIVES, SETTINGS, DriveModeUI
from layout import Texts, opened


def tilted(forward_deg, right_deg=0.0):
    """Gravity as a RaceBox leaning by these angles measures it, 1 G long."""
    x, y = math.tan(math.radians(forward_deg)), math.tan(math.radians(right_deg))
    norm = math.sqrt(x*x + y*y + 1)
    return x / norm, y / norm, 1 / norm


def angle(a, b):
    return math.degrees(math.acos(min(1, sum(x * y for x, y in zip(a, b)) / math.hypot(*a) / math.hypot(*b))))


class Drive:
    """RaceBox samples at 25 Hz from a box in a fixed attitude, into one AutoZero."""

    def __init__(self, zero, mount=(0.0, 0.0, 1.0), turned=0, noise=.004):
        self.zero, self.mount, self.turned, self.noise = zero, mount, turned, noise
        self.t, self.v, self.rng = 1000.0, 0.0, random.Random(4)

    def sample(self, lon=0.0, lat=0.0, yaw=0.0, shake=0.0, fix='3D', obd=None, slope=0.0):
        """One sample: lon and lat in the car's axes; the box lies `turned`° clockwise from forward."""
        self.t += .04
        self.v += lon * 9.80665 * 3.6 * .04
        angle_ = math.radians(self.turned)
        x = lon * math.cos(angle_) + lat * math.sin(angle_) + slope
        y = -lon * math.sin(angle_) + lat * math.cos(angle_)
        # Small tilts: the car's G adds to what gravity shows in the leaning box.
        raw = [self.mount[0] + x, self.mount[1] + y, self.mount[2]]
        raw = [value + self.rng.gauss(0, self.noise + shake) for value in raw]
        data = dict(racebox_connected=True, fix=fix, speed_gnss=max(0.0, self.v) if fix != 'NO FIX' else None,
                    itow_ms=round(self.t * 1000), roll_dps=0.0, pitch_dps=0.0, yaw_dps=yaw, **dict(zip(ACCEL, raw)))
        return self.zero.add(self.t, data, obd)

    def run(self, seconds, **values):
        return [change for _ in range(round(seconds * 25)) for change in [self.sample(**values)] if change]

    def go_and_stop(self, seconds=6, lon=.2, stop=4, **values):
        """Off, along, to a stop, and `stop` s there. What changed in all."""
        changes = self.run(seconds / 2, lon=lon) + self.run(seconds / 2, lon=-lon)
        self.v = 0.0
        return changes + self.run(stop, **values)


class StopTests(unittest.TestCase):
    def test_a_stop_of_three_seconds_sets_the_zero_once(self):
        zero = AutoZero()
        drive = Drive(zero, tilted(8, -3))
        drive.v = 40
        drive.run(2)
        drive.v = .4
        self.assertEqual(drive.run(2.8), [])
        self.assertIsNone(zero.leveling)
        self.assertEqual(drive.run(.4), ['first'])
        self.assertLess(angle(zero.leveling.gravity, tilted(8, -3)), .2)
        self.assertEqual(drive.run(120), [])  # The same stop, however long.
        self.assertEqual(len(zero.stops), 1)
        drive.v = 3.0  # Creeping forward in a queue is not another stop.
        drive.run(2)
        drive.v = 0.0
        self.assertEqual(drive.run(10), [])
        self.assertEqual(drive.go_and_stop(), ['stop'])

    def test_nothing_is_measured_moving_shaking_turning_or_without_a_speed(self):
        for name, v, values in (('moving', 1.0, {}), ('shaking', 0, {'shake': .05}), ('turning', 0, {'yaw': 4.0}),
                                ('no speed', 0, {'fix': 'NO FIX'}), ('obd says moving', 0, {'obd': 12.0})):
            with self.subTest(name):
                zero = AutoZero()
                drive = Drive(zero)
                drive.v = v
                self.assertEqual(drive.run(20, **values), [])
                self.assertIsNone(zero.leveling)
        zero = AutoZero()
        self.assertEqual(Drive(zero).run(5, fix='NO FIX', obd=0.0), ['first'])  # In a tunnel: OBD's.
        zero = AutoZero()
        drive = Drive(zero)
        drive.run(5, shake=.05)  # Doors, passengers: again as soon as it is still.
        self.assertEqual(drive.run(6.5), ['first'])

    def test_a_break_in_the_samples_starts_the_three_seconds_again(self):
        zero = AutoZero()
        drive = Drive(zero)
        for _ in range(5):
            self.assertEqual(drive.run(2), [])
            drive.t += 1
        self.assertEqual(drive.run(3.2), ['first'])

    def test_one_stop_on_a_hill_does_not_move_the_zero(self):
        zero = AutoZero()
        drive = Drive(zero, tilted(5))
        for _ in range(4):
            drive.go_and_stop()
        level = zero.leveling.gravity
        self.assertEqual(drive.go_and_stop(slope=.12), ['stop'])  # 12 %.
        self.assertLess(angle(zero.leveling.gravity, level), .3)
        self.assertEqual(len(zero.stops), STOPS)
        drive.go_and_stop()
        self.assertLess(angle(zero.leveling.gravity, tilted(5)), .3)

    def test_a_moved_mount_is_taken_over_at_the_third_stop_and_two_are_not_enough(self):
        zero = AutoZero()
        drive = Drive(zero, tilted(0))
        for _ in range(6):
            drive.go_and_stop()
        drive.mount = tilted(15)
        self.assertEqual(drive.go_and_stop(), ['stop'])
        self.assertEqual(drive.go_and_stop(), ['stop'])
        self.assertLess(angle(zero.leveling.gravity, tilted(0)), 1)
        self.assertEqual(drive.go_and_stop(), ['shift'])
        self.assertLess(angle(zero.leveling.gravity, tilted(15)), .5)
        self.assertEqual(len(zero.stops), 3)  # The old attitude's are gone.

    def test_a_speed_that_jumps_while_parked_does_not_count_the_stop_again(self):
        for name, spike, obd in (('three samples', 3, None), ('three samples, OBD at 0', 3, 0.0),
                                 ('three seconds, OBD at 0', 75, 0.0)):
            with self.subTest(name):
                zero = AutoZero()
                drive = Drive(zero, tilted(5))
                for _ in range(4):
                    drive.go_and_stop()
                level = zero.leveling.gravity
                self.assertEqual(drive.go_and_stop(slope=.1, obd=obd), ['stop'])
                for _ in range(4):  # Four times more on this hill, if each jump began another stop.
                    drive.v = 6.0
                    drive.run(spike / 25, slope=.1, obd=obd)
                    drive.v = 0.0
                    self.assertEqual(drive.run(5, slope=.1, obd=obd), [])
                self.assertLess(angle(zero.leveling.gravity, level), .3)
                self.assertEqual(drive.go_and_stop(), ['stop'])

    def test_a_second_of_moving_by_every_speed_there_is_makes_the_next_stop_count(self):
        for name, values in (('GPS', {}), ('GPS and OBD', {'obd': 6.0}), ('OBD', {'obd': 6.0, 'fix': 'NO FIX'})):
            with self.subTest(name):
                zero = AutoZero([tilted(0)], Leveling(tilted(0)))
                drive = Drive(zero)
                drive.v = 6.0
                drive.run(1.2, **values)
                drive.v = 0.0
                self.assertEqual(drive.run(4, **values | ({'obd': 0.0} if 'obd' in values else {})), ['stop'])

    def test_small_drift_follows_the_median(self):
        zero = AutoZero()
        drive = Drive(zero)
        for step in range(12):
            drive.mount = tilted(step * .5)
            drive.go_and_stop()
        self.assertAlmostEqual(angle(zero.leveling.gravity, tilted(4.5)), 0, delta=.3)  # The middle of the last five.

    def test_a_box_on_its_side_is_never_a_zero(self):
        zero = AutoZero()
        self.assertEqual(Drive(zero, (1.0, 0.0, 0.05)).run(30), [])
        self.assertIsNone(zero.leveling)

    def test_stops_that_agree_on_nothing_never_end_the_app(self):
        zero = AutoZero()
        drive = Drive(zero)
        for mount in (tilted(44), tilted(-44), tilted(0, 44), tilted(0, -44), tilted(44, 5), tilted(-44, -5)):
            drive.mount = mount
            drive.go_and_stop()
        self.assertIsNotNone(zero.leveling)

    def test_a_kept_zero_waits_for_a_drive_before_it_counts_a_stop(self):
        # Parked on the same slope at home, the app opened three times: one place, not three stops.
        zero = AutoZero([tilted(2)], Leveling(tilted(2)))
        drive = Drive(zero, tilted(7))
        self.assertEqual(drive.run(20), [])
        self.assertEqual(drive.go_and_stop(), ['stop'])
        self.assertEqual(len(zero.stops), 2)


class HeadingTests(unittest.TestCase):
    """Which way the box's nose points, from the changes of GPS speed: clockwise from the car's forward."""

    def drive(self, turned, mount=(0.0, 0.0, 1.0), rounds=6, **values):
        zero = AutoZero()
        drive = Drive(zero, mount, turned, noise=.02)
        drive.run(4)
        changes = []
        for _ in range(rounds):
            changes += drive.run(6, lon=.2, **values)
            changes += drive.run(3, **values)
            changes += drive.run(6, lon=-.2, **values)
        return zero, drive, changes

    def test_a_turned_box_shows_the_cars_own_axes(self):
        for turned in (0, 5, 30, 90, -90, 180):
            with self.subTest(turned=turned):
                zero, _, changes = self.drive(turned)
                self.assertEqual(bool(changes), abs(turned) >= 5)
                heading = zero.leveling.heading_deg
                self.assertAlmostEqual((heading - turned + 180) % 360 - 180, 0, delta=3)

    def test_a_box_turned_right_reads_braking_and_a_right_hand_turn_as_themselves(self):
        # By hand, not with this file's own rotation: the box's nose (its forward axis) points to the
        # car's right, so its right side points backwards. Speeding up pushes along its left (-lat_g);
        # a right-hand turn along its nose (+lon_g).
        level = Leveling((0.0, 0.0, 1.0), 90)
        speeding_up = level.apply(dict(lon_g=0.0, lat_g=-.3, vert_g=1.0))
        self.assertAlmostEqual(speeding_up['lon_g'], .3)
        self.assertAlmostEqual(speeding_up['lat_g'], 0)
        turning = level.apply(dict(lon_g=.5, lat_g=0.0, vert_g=1.0))
        self.assertAlmostEqual(turning['lat_g'], .5)
        self.assertAlmostEqual(turning['lon_g'], 0)
        zero, _, _ = self.drive(90)  # And that is the heading learned for it.
        self.assertAlmostEqual(zero.leveling.heading_deg, 90, delta=3)

    def test_a_tilted_and_turned_box_reads_both_right(self):
        zero, drive, _ = self.drive(40, tilted(6, 3))
        self.assertAlmostEqual(zero.leveling.heading_deg, 40, delta=4)
        data = dict(zip(ACCEL, (tilted(6, 3)[0] - .4 * math.cos(math.radians(40)),
                                tilted(6, 3)[1] + .4 * math.sin(math.radians(40)), tilted(6, 3)[2])))
        out = zero.leveling.apply(data)  # Braking at 0.4 G.
        self.assertAlmostEqual(out['lon_g'], -.4, delta=.05)
        self.assertAlmostEqual(out['lat_g'], 0, delta=.05)

    def test_a_cambered_road_or_a_slightly_wrong_zero_does_not_turn_it(self):
        zero, _, changes = self.drive(0, lat=.03)
        self.assertEqual((changes, zero.leveling.heading_deg), ([], 0))

    @staticmethod
    def motorway(drive, speeding_up, braking, rounds=10):
        """Between about 100 and 120 km/h, the lateral G of the bend in each phase, the yaw rate it takes."""
        changes = []
        for _ in range(rounds):
            for lon, bend in ((.12, speeding_up), (-.12, braking)):
                for _ in range(100):
                    yaw = math.degrees(bend * 9.80665 / (drive.v / 3.6))
                    changes.append(drive.sample(lon=lon, lat=bend, yaw=yaw))
        return {change for change in changes if change}

    def test_gentle_motorway_bends_never_turn_it(self):
        # Speeding up out of right-hand bends and braking straight, or into left-hand ones: 1.5 to 3°/s.
        for speeding_up, braking in ((.14, 0), (.14, -.14), (.06, -.06), (0, .1)):
            with self.subTest(speeding_up=speeding_up, braking=braking):
                zero = AutoZero([tilted(0)], Leveling(tilted(0)))
                drive = Drive(zero, noise=.02)
                drive.v = 100.0
                self.assertEqual(self.motorway(drive, speeding_up, braking), set())
                self.assertEqual(zero.leveling.heading_deg, 0)

    def test_a_turned_box_is_still_learned_on_the_motorways_straights(self):
        zero = AutoZero([tilted(0)], Leveling(tilted(0)))
        drive = Drive(zero, turned=30, noise=.02)
        drive.v = 100.0
        for _ in range(4):
            self.motorway(drive, .14, -.14, rounds=2)
            self.motorway(drive, 0, 0, rounds=2)
        self.assertAlmostEqual(zero.leveling.heading_deg, 30, delta=3)

    def test_nothing_is_learned_from_too_little_or_without_braking_in_turns_or_without_gps_speed(self):
        zero, _, changes = self.drive(30, rounds=1)
        self.assertEqual(changes, [])
        self.assertEqual(self.drive(30, yaw=8.0)[2], [])
        self.assertEqual(self.drive(30, fix='NO FIX', obd=30.0)[2], [])
        zero = AutoZero()
        drive = Drive(zero, turned=30)
        drive.run(4)
        self.assertEqual(drive.run(40, lon=.1), [])  # Only ever speeding up: camber cannot be told apart.

    def test_readings_that_do_not_fit_the_speed_are_not_believed(self):
        """A loose box: pushed sideways at random, or far more or less than the car's own G."""
        for name, share, sideways in (('sideways', 1, lambda rng, push: rng.uniform(-.4, .4)),
                                      ('too much', 2, lambda rng, push: -1.5 * push),
                                      ('too little', .3, lambda rng, push: -.25 * push)):
            with self.subTest(name):
                zero = AutoZero([tilted(0)], Leveling(tilted(0)))
                drive, rng = Drive(zero), random.Random(9)
                for _ in range(8):
                    for push in (.2, -.2):
                        side = sideways(rng, push)
                        for _ in range(100):
                            drive.sample(lon=push * share, lat=side)
                            drive.v += push * (1 - share) * 9.80665 * 3.6 * .04  # The GPS speed by `push`.
                signs = [window[0] > 0 for window in zero._windows]
                self.assertGreaterEqual(min(signs.count(True), signs.count(False)), 5)  # Enough to go by.
                self.assertEqual(zero.leveling.heading_deg, 0)

    def back_out(self, push, seconds):
        """A box that points forward, `push` G backwards and to a stop again, many times."""
        zero = AutoZero([tilted(0)], Leveling(tilted(0)))
        drive, fastest = Drive(zero), 0
        for _ in range(30):
            for lon in (-push, push):
                for _ in range(round(seconds * 25)):
                    drive.sample(lon=lon)
                    drive.v -= 2 * lon * 9.80665 * 3.6 * .04  # Backwards: the speed rises as it is pushed back.
                    fastest = max(fastest, drive.v)
            drive.v = 0.0
        return zero, fastest

    def test_backing_out_of_a_space_never_turns_the_box_round(self):
        # GPS speed has no sign: it rises while the box is pushed backwards.
        zero, fastest = self.back_out(.12, 2)
        self.assertLess(fastest, 10)
        self.assertEqual((zero.leveling.heading_deg, len(zero._windows)), (0, 0))

    def test_only_above_15_km_h_is_the_speed_taken_as_forward(self):
        zero, fastest = self.back_out(.12, 3.5)
        self.assertAlmostEqual(fastest, 14.8, delta=.2)
        self.assertEqual((zero.leveling.heading_deg, len(zero._windows)), (0, 0))
        zero, fastest = self.back_out(.12, 8)  # The limit: nobody backs up at 30 km/h.
        self.assertGreater(fastest, 30)
        self.assertAlmostEqual(abs(zero.leveling.heading_deg), 180, delta=3)

    def test_a_box_turned_on_the_dash_is_followed(self):
        zero, drive, _ = self.drive(0)
        drive.turned = 90
        for _ in range(8):
            drive.run(6, lon=.2)
            drive.run(6, lon=-.2)
        self.assertAlmostEqual(zero.leveling.heading_deg, 90, delta=4)


class ZeroModeTests(unittest.TestCase):
    """設定 › 接続機器 › G センサーのゼロ点, through the app."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = 1000.0
        self.enterContext(patch('time.monotonic', side_effect=lambda: self.now))
        self.enterContext(patch('dm_live.monotonic', side_effect=lambda: self.now))
        self.wall = self.enterContext(patch('drive_mode_ui.time.time', return_value=1_800_000_000))
        self.ui = self.open()

    def open(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.root)
        ui.notice = None  # The words at the start are test_open's.
        opened(self, ui)
        self.addCleanup(ui.history.close)
        ui.toast = ('', 0)
        ui.hub.log.folder, ui.hub.log.enabled = self.root, True
        return ui

    def zero_row(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('devices'))
        ui.row['devices'] = 1
        self.assertEqual(ui.settings_item.key, 'zero')

    def feed(self, seconds, speed, gravity):
        for _ in range(round(seconds * 25)):
            self.now += .04
            self.ui.hub.emit(dict(racebox_connected=True, fix='3D', sats=17, speed_gnss=speed, rate_hz=25.0,
                                  itow_ms=round(self.now * 1000), roll_dps=0.0, pitch_dps=0.0, yaw_dps=0.0,
                                  **dict(zip(ACCEL, gravity))))
            self.ui.update()

    def stop(self, gravity):
        self.feed(2, 40.0, gravity)
        self.feed(3.5, 0.0, gravity)

    def saved(self):
        return json.loads((self.root / 'settings.json').read_text())['imu']

    def drawn(self):
        with Texts() as texts:
            self.ui.render()
            return [string for string, *_ in texts.boxes]

    def test_a_box_that_stands_level_is_never_at_minus_zero(self):
        ui = self.ui
        for x, y, words in ((-.0002, .0002, '前後 0.0°   左右 0.0°'), (-.02, .02, '前後 -1.1°   左右 +1.1°')):
            ui.hub.leveling = Leveling((x, y, 1.0))
            ui._enter(SETTINGS, ui._settings_panel('devices'))
            self.assertTrue(any(words in string for string in self.drawn()), self.drawn())
        for value, spec, signed, text in ((-.04, '+.1f', False, '+0.0'), (-.3, '.0f', True, '+0'), (-.4, '.0f', False, '0'),
                                          (-.0004, '+.1%', False, '+0.0%'), (-.004, '+.2f', False, '+0.00'),
                                          (-.006, '+.2f', False, '-0.01'), (12.34, '.1f', False, '12.3'), (17, 'd', False, '17'),
                                          (17, '.0f', False, '17')):
            self.assertEqual(fmt(value, spec, signed), text)

    def test_it_starts_automatic_and_a_stop_levels_the_g_shown(self):
        ui = self.ui
        self.assertTrue(ui.zero_auto)
        self.stop(tilted(10))
        self.assertAlmostEqual(ui.tm.lon_g, 0, places=3)
        self.assertEqual(self.saved()['zero'], 'auto')
        self.assertEqual(len(self.saved()['stops']), 1)
        ui.tm.peak_brake = .8
        self.stop(tilted(10.5))
        self.assertGreater(ui.tm.peak_brake, .7)  # A correction keeps the peaks.
        ui = self.ui = self.open()
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10.25, delta=.05)
        self.stop(tilted(11))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10.5, delta=.05)  # The median over the restart.

    def test_the_first_zero_and_a_moved_mount_clear_the_peaks_measured_before(self):
        ui = self.ui
        self.feed(1, 40.0, tilted(12))
        self.assertGreater(ui.tm.peak_accel, .15)  # The mount's own lean, not the car.
        self.feed(3.5, 0.0, tilted(12))
        self.assertLess(ui.tm.peak_accel, .01)
        runs = [{round(v, 1) for _, v in run} for run in ui.traces.runs('lon_g', 60, self.now)]
        self.assertEqual((runs[0], runs[-1]), ({.2}, {0.0}))  # Nor joined in the graph.

    def test_manual_never_corrects_and_a_works_as_before(self):
        ui = self.ui
        self.zero_row()
        self.assertEqual((ui.settings_item.value, ui.settings_item.change), ('自動', True))
        ui.act('RIGHT')
        self.assertEqual((ui.settings_item.value, self.saved()), ('手動', {'zero': 'manual'}))
        self.stop(tilted(10))
        self.assertIsNone(ui.hub.leveling)
        ui.act('A')
        self.feed(2.5, 0.0, tilted(10))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10, delta=.05)
        for _ in range(6):
            self.stop(tilted(3))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10, delta=.05)
        ui = self.ui = self.open()
        self.assertFalse(ui.zero_auto)
        self.stop(tilted(3))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10, delta=.05)

    def test_switching_starts_from_the_value_in_use_and_freezes_it(self):
        ui = self.ui
        self.stop(tilted(10))
        self.zero_row()
        ui.act('LEFT')
        self.assertFalse(ui.zero_auto)
        self.stop(tilted(4))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10, delta=.05)
        ui.act('RIGHT')
        self.assertTrue(ui.zero_auto)
        self.feed(5, 0.0, tilted(4))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 10, delta=.05)  # From the next stop on.
        self.stop(tilted(4))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 7, delta=.1)

    def test_a_in_automatic_starts_from_that_value(self):
        ui = self.ui
        for _ in range(5):
            self.stop(tilted(2))
        self.zero_row()
        ui.act('A')
        self.feed(2.5, 0.0, tilted(12))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 12, delta=.05)
        self.assertEqual(len(self.saved()['stops']), 1)
        self.feed(10, 0.0, tilted(12))
        self.assertEqual(len(ui.zero.stops), 1)  # This stop has given its value.
        self.stop(tilted(13))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 12.5, delta=.05)

    def test_x_forgets_the_zero_and_the_stops_and_waits_for_the_next_stop(self):
        ui = self.ui
        for _ in range(3):
            self.stop(tilted(10))
        self.zero_row()
        ui.act('X')
        self.assertIn('最近の停車の記録も消し、次の停車から測り直します', self.drawn())
        self.now += 1
        ui.act('Y')
        self.assertIsNone(ui.hub.leveling)
        self.assertEqual(self.saved(), {'zero': 'auto'})
        self.feed(10, 0.0, tilted(10))
        self.assertIsNone(ui.hub.leveling)
        self.stop(tilted(10))
        self.assertEqual(len(ui.zero.stops), 1)

    def test_a_zero_from_0_7_11_goes_on_automatically_from_its_value(self):
        self.ui.config.write_text(json.dumps({'imu': {'gravity': list(tilted(6))}}))
        ui = self.ui = self.open()
        self.assertTrue(ui.zero_auto)
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 6, delta=.01)
        self.assertEqual(ui.hub.leveling.heading_deg, 0)
        self.assertIn('ゼロ点：自動（保存した値）', self.g_panel())
        self.stop(tilted(8))
        self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 7, delta=.05)

    def test_unreadable_zero_settings_never_stop_the_app(self):
        good = list(tilted(6))
        for imu, auto, pitch in (({'zero': 'often', 'gravity': good}, True, 6), ({'zero': 'manual'}, False, None),
                                 ({'zero': 'manual', 'gravity': good, 'heading': 'x', 'stops': 5}, False, 6),
                                 ({'gravity': good, 'stops': [good, [1, 2], good]}, True, 6),
                                 ({'gravity': good, 'heading': float('nan'), 'at': 'noon'}, True, 6),
                                 ({'gravity': good, 'stops': [good] * 40}, True, 6),
                                 ({'gravity': [0, 0, -1], 'stops': [good]}, True, None), ([], True, None)):
            with self.subTest(imu=imu):
                self.ui.config.write_text(json.dumps({'imu': imu}))
                ui = self.ui = self.open()
                self.assertEqual(ui.zero_auto, auto)
                self.assertEqual(ui.hub.leveling and round(ui.hub.leveling.pitch_deg), pitch)
                self.assertLessEqual(len(ui.zero.stops), STOPS)
                self.stop(tilted(6))
                self.drawn()

    def test_a_time_no_clock_shows_is_not_taken_from_the_settings(self):
        good = list(tilted(6))
        for at in (1e20, -1e20, 1e300, -5, 0, 10**400, True, None):
            with self.subTest(at=at):
                self.ui.config.write_text(json.dumps({'imu': {'gravity': good, 'at': at}}))
                ui = self.ui = self.open()
                self.assertIn('ゼロ点：自動（保存した値）', self.g_panel())
                ui._enter(SETTINGS, ui._settings_panel('devices'))
                self.assertTrue(any(text.startswith('ゼロ点  自動') for text in self.drawn()))
                self.assertAlmostEqual(ui.hub.leveling.pitch_deg, 6, delta=.01)  # The zero itself is good.

    def g_panel(self):
        self.ui._enter(0, [p.key for p in DRIVES[0].panels].index('g'))
        return self.drawn()

    def test_the_g_panel_and_the_devices_say_the_mode_and_when(self):
        ui = self.ui
        self.wall.return_value = 1_800_000_000
        clock = __import__('time').strftime('%H:%M', __import__('time').localtime(1_800_000_000))
        self.assertIn('ゼロ点：自動（停車待ち）', self.g_panel())
        self.stop(tilted(10))
        self.assertIn(f'ゼロ点：自動（{clock}）', self.g_panel())
        self.zero_row()
        self.assertIn(f'ゼロ点  自動   /   {clock} に合わせた値。停車のたびに直します', self.drawn())
        self.stop(tilted(10))
        self.assertIn(f'ゼロ点  自動   /   {clock} に合わせた（停車 2 回の中央値）', self.drawn())
        ui.act('RIGHT')
        self.assertIn(f'ゼロ点  手動   /   {clock} に合わせた値を使用中', self.drawn())
        self.assertIn(f'ゼロ点：手動（{clock}）', self.g_panel())
        self.wall.return_value = 1_800_000_000 + 3 * 86400
        self.assertRegex(' '.join(self.g_panel()), r'ゼロ点：手動（\d\d/\d\d \d\d:\d\d）')
        ui.hub.leveling = None
        self.assertIn('ゼロ点：手動（未設定）', self.g_panel())

    def test_the_recording_notes_each_zero_the_screen_used(self):
        ui = self.ui
        log = ui.hub.log
        self.stop(tilted(10))
        self.assertEqual(log.zero, ('auto', 10.0, 0.0, 0.0))
        ui.hub.leveling = Leveling(tilted(10), -40.123)
        ui.update()
        self.assertEqual(log.zero, ('auto', 10.0, 0.0, -40.12))
        self.zero_row()
        ui.act('RIGHT')
        ui.update()
        self.assertEqual(log.zero[0], 'manual')
        ui.act('X')
        self.now += 1
        ui.act('Y')
        ui.update()
        self.assertIsNone(log.zero)

    def test_raw_g_in_the_recording_is_the_same_whatever_the_zero(self):
        import csv

        from dm_recording import COLUMNS

        rows = {}
        for auto in (True, False):
            self.ui.config.unlink(missing_ok=True)
            ui = self.ui = self.open()
            ui.zero_auto = auto
            ui.hub.auto_zero = ui.zero if auto else None
            folder = self.root / str(auto)
            ui.hub.start()
            ui.hub.replace_log(folder, None, None, True)
            empty = dict.fromkeys(COLUMNS.values())
            for i in range(200):
                self.now += .04
                ui.hub.emit(dict(empty, racebox_connected=True, fix='NO FIX', rate_hz=25.0, itow_ms=i * 200,
                                 roll_dps=0.0, pitch_dps=0.0, yaw_dps=0.0, **dict(zip(ACCEL, tilted(10)))))
                ui.tm.speed_obd = 0.0
                ui.update()
            ui.hub.close()
            self.assertEqual(ui.hub.leveling is not None, auto)
            with ui.hub.log.path.open(newline='') as source:
                rows[auto] = [(r['ax_g'], r['ay_g'], r['az_g']) for r in csv.DictReader(source)]
        self.assertEqual(rows[True], rows[False])
        self.assertEqual(set(rows[True]), {tuple(map(str, tilted(10)))})


if __name__ == '__main__':
    unittest.main()
