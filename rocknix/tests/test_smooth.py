# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Display smoothing: averaged gauges, calm numbers, untouched recording and decisions."""
from datetime import datetime, timedelta, timezone
import itertools
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import pygame as pg

from dm_live import GPS_EMPTY, OBD_EMPTY
from dm_model import Telemetry
from dm_racebox import _Decoder
from dm_smooth import TEXT_PERIOD_S, Average, Readouts
from drive_mode_ui import DriveModeUI, MODES
from test_racebox import MOVING, SAMPLE


def feed(readouts, tm, stamp, **values):
    """What SensorHub.apply does for one sample."""
    for key, value in values.items():
        setattr(tm, key, value)
    readouts.add(stamp, values)


class AverageTests(unittest.TestCase):
    def test_irregular_samples_are_weighted_by_time_not_count(self):
        average = Average(.1)
        for stamp, value in ((0, 10), (.03, 20), (.05, 20), (.1, 40)):
            average.add(stamp, value)
        # 10 holds .02–.03, 20 holds .03–.10 (the repeat changes nothing), 40 holds .10–.12.
        self.assertAlmostEqual(average.value(.12), (10*.01 + 20*.07 + 40*.02) / .1)

    def test_result_does_not_depend_on_frame_rate(self):
        stamps = [0.0]
        for gap in itertools.cycle((.031, .047, .012, .09)):
            stamps.append(stamps[-1] + gap)
            if stamps[-1] > 2:
                break
        signal = [(t, 3000 + 400 * ((i * 7) % 5)) for i, t in enumerate(stamps)]

        def run(fps):
            average, pending, seen = Average(.1), list(signal), {}
            for frame in range(int(2 * fps) + 1):
                now = frame / fps
                while pending and pending[0][0] <= now:
                    average.add(*pending.pop(0))
                seen[round(now, 6)] = average.value(now)
            return seen

        slow, fast = run(30), run(120)
        for now, value in slow.items():
            self.assertAlmostEqual(fast[now], value, places=9)

    def test_gap_drops_stale_samples_and_never_extrapolates(self):
        average = Average(.1)
        for i in range(26):
            average.add(i * .04, 0.0)
        self.assertEqual(average.value(3), 0)  # nothing new: latest reading, not a guess
        self.assertEqual(len(average.samples), 1)
        average.add(5, 100.0)
        # The reading before the 4 s gap must not drag the first new reading down.
        self.assertEqual(average.value(5.05), 100)
        average.add(5.15, 200.0)
        # 100 stands for one window at most (5.00–5.10); 5.10–5.15 is unknown, not invented.
        self.assertAlmostEqual(average.value(5.17), (100*.03 + 200*.02) / .05)

    def test_missing_value_clears_history(self):
        average = Average(1)
        average.add(0, 90.0)
        average.add(.5, None)
        self.assertIsNone(average.value(.6))
        average.add(.7, 80.0)
        self.assertEqual(average.value(.8), 80)


class ReadoutTests(unittest.TestCase):
    def setUp(self):
        self.tm = Telemetry(obd_connected=True, racebox_connected=True, fix='3D')
        self.readouts = Readouts(self.tm)

    def frame(self, now):
        self.readouts.refresh(self.tm, now)
        return self.readouts.shown, self.readouts.gauge

    def test_missing_source_shows_none_at_once_and_returns_without_old_samples(self):
        for i in range(10):
            feed(self.readouts, self.tm, i * .1, coolant_c=float(80 + i % 2))
        shown, gauge = self.frame(1)
        self.assertIsNotNone(shown.coolant_c)
        self.tm.coolant_c = None  # SensorHub watchdog
        shown, gauge = self.frame(1.01)
        self.assertIsNone(shown.coolant_c)
        self.assertIsNone(gauge.coolant_c)
        feed(self.readouts, self.tm, 1.02, coolant_c=95.0)
        shown, gauge = self.frame(1.03)
        self.assertEqual((shown.coolant_c, gauge.coolant_c), (95, 95))

    def test_boundary_jitter_does_not_toggle_digits(self):
        changes = {'speed': set(), 'lat_g': set(), 'coolant_c': set()}
        for i in range(250):  # 10 s at 25 Hz around rounding boundaries
            now = i * .04
            odd = i % 2
            feed(self.readouts, self.tm, now, speed_gnss=100.4 + .2 * odd, lat_g=-.004 + .008 * odd)
            if i % 25 == 0:
                feed(self.readouts, self.tm, now, coolant_c=89.0 + (i // 25) % 2)
            shown, _ = self.frame(now + .01)
            for name, seen in changes.items():
                seen.add(getattr(shown, name))
        self.assertEqual({name: len(seen) for name, seen in changes.items()},
                         {'speed': 1, 'lat_g': 1, 'coolant_c': 1})
        self.assertEqual(format(*changes['lat_g'], '+.2f'), '+0.00')  # never a '-0.00' / '+0.00' flip

    def test_rpm_shows_each_reading_at_once_unaveraged_and_unrounded(self):
        # The tachometer has no averaging, quantum, hysteresis or text period: each OBD
        # reading, at about 12 Hz, is the bar and the number from the next frame on.
        for i, rpm in enumerate((3025.25, 3045.5, 3031.75, 6400.0, 812.25)):
            now = i * .084
            feed(self.readouts, self.tm, now, rpm=rpm)
            shown, gauge = self.frame(now + .001)
            self.assertEqual((shown.rpm, gauge.rpm), (rpm, rpm))
        self.tm.rpm = None  # SensorHub watchdog
        shown, gauge = self.frame(1)
        self.assertEqual((shown.rpm, gauge.rpm), (None, None))

    def test_numbers_change_at_most_ten_times_a_second_while_gauges_follow(self):
        shown_at, gauges = [], set()
        last = None
        for i in range(121):  # 60 fps, a 100 km/h/s sweep for 2 s
            now = i / 60
            if i % 2 == 0:
                feed(self.readouts, self.tm, now, speed_gnss=100 * now, rpm=1000 + 2500 * now)
            shown, gauge = self.frame(now)
            gauges.add(gauge.speed)
            if shown.speed != last:
                shown_at.append(now)
                last = shown.speed
        gaps = [b - a for a, b in zip(shown_at, shown_at[1:])]
        self.assertGreaterEqual(min(gaps), TEXT_PERIOD_S - 1e-9)
        self.assertLessEqual(len(shown_at), 21)
        self.assertGreater(len(shown_at), 15)  # still tracks the sweep
        self.assertGreater(len(gauges), 55)

    def test_the_speed_comes_to_zero_after_a_gentle_stop_and_a_parked_receivers_noise_does_not_wake_it(self):
        shown, now = [], 0.0
        # From 3 km/h down to .2 at .8 km/h a second, then parked with .05 to .7 km/h of GPS noise.
        speeds = [3 - .032 * i for i in range(88)] + [.05 + .65 * (i * 7 % 13) / 12 for i in range(750)]
        for speed in speeds:
            now += .04
            feed(self.readouts, self.tm, now, speed_gnss=speed)
            value = self.frame(now + .01)[0].speed
            if not shown or shown[-1] != value:
                shown.append(value)
        self.assertEqual(shown, [3, 2, 1, 0])
        for i in range(50):  # Off again.
            now += .04
            feed(self.readouts, self.tm, now, speed_gnss=.1 * i)
            value = self.frame(now + .01)[0].speed
            if shown[-1] != value:
                shown.append(value)
        self.assertEqual(shown[:6], [3, 2, 1, 0, 1, 2])

    def test_steady_rise_is_shown_in_steps_of_one_quantum(self):
        values = []
        for i in range(100):
            now = i * .04
            feed(self.readouts, self.tm, now, speed_gnss=50 + now)
            shown, _ = self.frame(now)
            if not values or values[-1] != shown.speed:
                values.append(shown.speed)
        self.assertEqual(values, [float(v) for v in range(50, 50 + len(values))])

    def test_derived_values_use_averaged_inputs_and_the_raw_source_choice(self):
        feed(self.readouts, self.tm, 0, map_kpa=150.0, baro_kpa=100.0, speed_obd=80.0, speed_gnss=None)
        feed(self.readouts, self.tm, .05, map_kpa=160.0)
        _, gauge = self.frame(.1)
        self.assertAlmostEqual(gauge.boost_bar, .55)
        self.assertEqual((gauge.speed, gauge.speed_source), (80, 'OBD'))
        feed(self.readouts, self.tm, .11, speed_gnss=60.0)
        shown, gauge = self.frame(.12)
        self.assertEqual((shown.speed, gauge.speed_source), (60, 'GNSS'))


class DisplayTests(unittest.TestCase):
    """The pygame client: what the driver sees versus what decides and records."""

    def open_ui(self, root):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=root)
        ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(delattr, ui, 'display')
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.hub.close)
        return ui

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.addCleanup(pg.quit)
        self.clock = 100.0
        patcher = patch('drive_mode_ui.time')
        self.addCleanup(patcher.stop)
        patcher.start().monotonic.side_effect = lambda: self.clock

    def stream(self, ui, rows):
        for stamp, values in rows:
            ui.hub.samples.put((stamp, values, None))
        ui.hub.apply(ui.tm, ui.estimator, self.clock, ui._fix)

    def test_shift_light_and_temperature_warning_follow_raw_values(self):
        ui = self.open_ui(self.root)
        ui.hub.log.folder, ui.hub.log.enabled = self.root, True  # Recording: its band would come first.
        ui.toast = ('', 0)  # The start-up hint (Y で接続機器を登録) would hold the key bar for 5 s.
        rpm = [(self.clock - 1 + i * .04, dict(OBD_EMPTY, obd_connected=True, rpm=5000.0, oil_c=100.0))
               for i in range(25)]
        rpm.append((self.clock, dict(OBD_EMPTY, obd_connected=True, rpm=6600.0, oil_c=131.0)))
        self.stream(ui, rpm)
        self.clock += .01
        dashboard = patch.object(ui.display.face, 'dashboard', wraps=ui.display.face.dashboard)
        with dashboard as face, patch.object(ui.display, 'text', wraps=ui.display.text) as text:
            ui.render()
        drawn = face.call_args.kwargs
        self.assertTrue(drawn['shift'])
        self.assertEqual((drawn['rpm'], drawn['tach']), (6600, 6600))  # the latest reading, unaveraged
        banner = [c.args[2] for c in text.call_args_list if '温度警告' in str(c.args[2])]
        self.assertEqual(banner, ['温度警告    油温 131°C'])  # raw 131 although the average is below
        self.assertEqual(ui.readouts.shown.oil_c, 100)
        ui._enter(0, 2)  # shift panel
        with patch.object(ui.display.face, 'revs', wraps=ui.display.face.revs) as revs:
            ui.render()
        level, threshold, up = revs.call_args.args[:3]
        self.assertTrue(up)
        self.assertEqual(level, 6600)

    def test_every_rpm_number_is_the_nearest_whole_rpm_not_a_coarser_step(self):
        ui = self.open_ui(self.root)
        # The ECU sends quarter rpm: only the fraction is rounded, a half upward (not to even).
        for rpm, shown, hidden in ((3399.25, '3399', '3400'), (3398.5, '3399', '3398'),
                                   (3399.75, '3400', '3399'), (3412.0, '3412', '3400')):
            self.clock += 1
            self.stream(ui, [(self.clock, dict(OBD_EMPTY, obd_connected=True, rpm=rpm))])
            with patch.object(ui.display.face, 'text', wraps=ui.display.face.text) as small, \
                    patch.object(ui.display.face, 'number', wraps=ui.display.face.number) as large, \
                    patch.object(ui.display, 'text', wraps=ui.display.text) as side:
                for panel, name in ((1, 'dash'), (2, 'shift'), (4, 'gear')):
                    ui._enter(0, panel)
                    ui.render()
                    texts = ({str(c.args[0]) for c in small.call_args_list + large.call_args_list}
                             | {str(c.args[2]) for c in side.call_args_list})
                    with self.subTest(rpm=rpm, panel=name):
                        self.assertIn(shown, texts)
                        self.assertNotIn(hidden, texts)
                    for mock in (small, large, side):
                        mock.reset_mock()

    def test_shift_light_agrees_with_the_number_shown(self):
        ui = self.open_ui(self.root)
        for rpm, shown, lit in ((5999.25, '5999', False), (5999.5, '6000', True), (5999.75, '6000', True)):
            self.clock += 1
            self.stream(ui, [(self.clock, dict(OBD_EMPTY, obd_connected=True, rpm=rpm))])
            with self.subTest(rpm=rpm):
                ui._enter(0, 1)
                with patch.object(ui.display.face, 'dashboard', wraps=ui.display.face.dashboard) as face:
                    ui.render()
                self.assertEqual(face.call_args.kwargs['shift'], lit)
                ui._enter(0, 2)
                with patch.object(ui.display.face, 'revs', wraps=ui.display.face.revs) as revs, \
                        patch.object(ui.display.face, 'number', wraps=ui.display.face.number) as number:
                    ui.render()
                self.assertEqual(revs.call_args.args[2], lit)
                self.assertIn(shown, [c.args[0] for c in number.call_args_list])

    def test_gear_panel_rpm_stays_out_of_the_text_cache(self):
        # About nine new readings a second would fill the 320-entry cache and clear it every half minute.
        ui = self.open_ui(self.root)
        ui._enter(0, 4)
        for i in range(30):
            self.clock += .1
            self.stream(ui, [(self.clock, dict(OBD_EMPTY, obd_connected=True, rpm=2000.0 + 7 * i))])
            ui.render()
        cached = {text for _, text, _ in ui.display.textures.cache}
        self.assertFalse({str(2000 + 7 * i) for i in range(30)} & cached)

    def test_devices_screen_says_how_obd_is_read(self):
        ui = self.open_ui(self.root)
        settings = [mode.key for mode in MODES].index('settings')
        for multi, status in ((True, 'まとめて取得中'), (False, '1 項目ずつ取得中')):
            self.clock += 1
            self.stream(ui, [(self.clock, dict(OBD_EMPTY, obd_connected=True, obd_multi=multi, rpm=900.0))])
            ui._enter(settings, 1)
            with patch.object(ui.display, 'text', wraps=ui.display.text) as text:
                ui.render()
            with self.subTest(multi=multi):
                self.assertIn(status, [c.args[2] for c in text.call_args_list])

    def drive(self, smoothing):
        """Replay RaceBox fixtures and one timed lap of Tsukuba TC1000 through the live client."""
        root = self.root / ('smooth' if smoothing else 'raw')
        root.mkdir()
        self.clock = 100.0
        ui = self.open_ui(root)
        if not smoothing:
            ui.hub.readouts = None
        ui._enter(1, [panel.key for panel in MODES[1].panels].index('course'))
        for key in ('DOWN', 'A'):
            ui.act(key)
        course = ui.timer.course
        self.assertEqual(course.id, 'tsukuba-tc1000')
        ui.hub.start()
        ui.hub.replace_log(root / 'logs', None, course, True)
        ui._enter(1, 0)
        ticks = []
        on_fix = ui._fix
        ui._fix = lambda when: (ticks.append(when), on_fix(when))
        received = itertools.count(0, .1)  # Seconds since the recording's first sample (dm_recording._elapsed).
        decoder = _Decoder()
        frames = list(decoder.feed(SAMPLE + MOVING))
        utc = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
        for i, distance in enumerate(range(-30, int(course.length_m) + 31, 3)):
            lat, lon = course.latlon_at(distance)
            frames.append(dict(GPS_EMPTY, racebox_connected=True, fix='3D', sats=21, rate_hz=10.0,
                               itow_ms=i * 100, utc=utc + timedelta(milliseconds=100 * i),
                               lat=lat, lon=lon, heading=course.heading_at(distance) % 360,
                               altitude_m=30.0, hacc_m=.5 + .01 * (i % 7), sacc_kmh=.3, pdop=1.1,
                               speed_gnss=108 + .4 * (i % 3), lat_g=.01 * (i % 9) - .04,
                               lon_g=-.02 + .01 * (i % 5), vert_g=1.0, roll_dps=0.0, pitch_dps=0.0, yaw_dps=1.5))
        with patch('dm_recording.time', return_value=1_800_000_000), \
                patch('dm_recording._elapsed', side_effect=lambda: next(received)), \
                patch('dm_live.monotonic', side_effect=lambda: self.clock):
            for i, frame in enumerate(frames):
                self.clock += .1
                ui.hub.emit(frame)
                measured = ('rpm', 'map_kpa', 'oil_c')[i % 3]
                ui.hub.emit(dict(OBD_EMPTY, obd_connected=True, rpm=6000 + 10.0 * (i % 4), map_kpa=180.0,
                                 baro_kpa=100.0, oil_c=110.0 + i % 2), measured)
                ui.update()
                ui.render()
                while ui.hub.log._pending.qsize() > 100:  # a real card sees 25 Hz, not a burst
                    time.sleep(.001)
            ui.hub.close()
        self.assertFalse(ui.hub.log.error)
        files = {path.name.split('-', 4)[-1].split('.', 1)[-1]: path.read_bytes()
                 for path in (root / 'logs').iterdir() if path.suffix != '.closed'}
        laps = [(lap.number, lap.time, lap.sectors) for lap in ui.timer.laps]
        return files, laps, ticks, frames

    def test_recordings_lap_timing_and_samples_are_unchanged_by_smoothing(self):
        smooth = self.drive(True)
        raw = self.drive(False)
        files, laps, ticks, frames = smooth
        # The fixture frames carry an earlier date, so the lap starts a dated VBO.
        self.assertEqual(sorted(files), ['20261219.vbo', 'csv', 'laps.csv', 'mode.csv', 'obd.csv', 'vbo'])
        self.assertEqual(len(laps), 1)
        self.assertEqual(files, raw[0])
        self.assertEqual(laps, raw[1])
        self.assertEqual(ticks, raw[2])
        self.assertEqual(frames, raw[3])  # display smoothing never edits a sample in place


if __name__ == '__main__':
    unittest.main()
