# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""統計: totals for a day, week, month and year over the recordings on the cards, and the one under way.

Times are Japan's unless said otherwise. The recordings are written by the app's own recorder."""
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
import io
import json
import math
import os
from pathlib import Path
import random
import subprocess
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import dm_stats
import dm_summary
from dm_core import T
from dm_live import GPS_EMPTY, OBD_EMPTY, SensorHub
from dm_recording import COLUMNS, GPS_ROW_VALUES, SessionLog
from dm_sessions import _FILE, unsent
from dm_stats import CACHE, UNITS, Run, Stats, Totals, bounds, day_of, title
from dm_summary import Figures, compute, figures
from test_navigation import RUNS, Buttons


JST = timezone(timedelta(hours=9))


def at(text):
    """Seconds (UTC) of a time in Japan: '2026-12-24 10:15'."""
    return datetime.fromisoformat(text).replace(tzinfo=JST).timestamp()


def on(text):
    return date.fromisoformat(text).toordinal()


def frame(tow, speed, utc=None, fix='3D'):
    values = dict.fromkeys(COLUMNS.values()) | dict(
        racebox_connected=True, itow_ms=tow, fix=fix, sats=11, utc=utc, lon_g=0.0, lat_g=0.0, vert_g=1.0,
        roll_dps=0.0, pitch_dps=0.0, yaw_dps=0.0, fix_status=3, fix_flags=1, coord_flags=0)
    if fix != 'NO FIX':
        values.update(lat=35.0, lon=139.0, speed_gnss=speed, altitude_m=30.0, heading=90.0, hacc_m=.5, pdop=1.0)
    return values


class PeriodTests(unittest.TestCase):
    def test_a_day_changes_at_midnight_in_japan(self):
        for text, day in (('2026-12-23 23:59:59', '2026-12-23'), ('2026-12-24 00:00:00', '2026-12-24')):
            self.assertEqual(day_of(at(text)), on(day))
        self.assertEqual(day_of(datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc).timestamp()), on('2026-12-24'))

    def test_weeks_begin_on_monday_and_months_and_years_end_where_they_end(self):
        for unit, day, first, last, words in (
                ('day', '2026-12-24', '2026-12-24', '2026-12-24', '2026年12月24日（木）'),
                ('week', '2026-12-21', '2026-12-21', '2026-12-27', '2026年12月21日〜27日'),
                ('week', '2026-12-27', '2026-12-21', '2026-12-27', '2026年12月21日〜27日'),
                ('week', '2026-12-28', '2026-12-28', '2027-01-03', '2026年12月28日〜2027年1月3日'),
                ('week', '2026-10-01', '2026-09-28', '2026-10-04', '2026年9月28日〜10月4日'),
                ('month', '2026-12-31', '2026-12-01', '2026-12-31', '2026年12月'),
                ('month', '2028-02-29', '2028-02-01', '2028-02-29', '2028年2月'),
                ('month', '2026-04-30', '2026-04-01', '2026-04-30', '2026年4月'),
                ('year', '2026-12-31', '2026-01-01', '2026-12-31', '2026年'),
                ('year', '2028-06-01', '2028-01-01', '2028-12-31', '2028年')):
            with self.subTest(unit=unit, day=day):
                start, end = bounds(unit, on(day))
                self.assertEqual((start, end), (on(first), on(last) + 1))
                self.assertEqual(title(unit, start, end), words)

    def test_runs_and_the_days_with_a_drive_are_counted(self):
        totals = Totals()
        totals.add(Run(1, 3_600_000, 100_000, 3_600_000, 131.2))
        totals.add(Run(1, 600_000, 1_000, 360_000, 24.0))
        totals.add(Run(3, pending=True))
        self.assertEqual((totals.runs, len(totals.days), totals.distance_m, totals.moving_ms, totals.duration_ms),
                         (3, 2, 101_000, 3_960_000, 4_200_000))

    def test_a_missing_value_is_left_out_of_its_own_figure_and_counted_and_never_a_zero(self):
        totals = Totals()
        self.assertEqual((totals.distance_m, totals.moving_ms), (None, None))
        totals.add(Run(1, 60_000))  # No speed recorded.
        totals.add(Run(1))  # Not readable.
        self.assertEqual((totals.distance_m, totals.moving_ms), (None, None))
        totals.add(Run(1, 60_000, 500, 60_000))
        totals.add(Run(1, 60_000, 0, 0, 0.0))  # Parked: a real zero.
        self.assertEqual((totals.runs, totals.distance_m, totals.duration_ms), (4, 500, 180_000))
        self.assertEqual((totals.no_distance, totals.no_duration), (2, 1))


class Cards(unittest.TestCase):
    """Two cards of recordings and a settings folder."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config, self.logs, self.other = (self.root / name for name in ('config', 'tf2', 'tf1'))
        for folder in (self.config, self.logs, self.other):
            folder.mkdir()
        self.clock = 0.0
        self.enterContext(patch('dm_recording.time', lambda: self.clock))
        self.enterContext(patch('dm_recording._elapsed', lambda: self.clock))

    def record(self, start, *speeds, folder=None, step=1.0, gps_clock=None):
        """A closed recording begun at `start` (Japan): a GPS row a `step`, None without a fix."""
        self.clock = at(start)
        log = SessionLog(folder or self.logs)
        log.start()
        for i, speed in enumerate(speeds):
            self.clock = at(start) + i * step
            utc = gps_clock and datetime.fromtimestamp(at(gps_clock) + i * step, timezone.utc)
            log.append(frame(round(i * step * 1000), speed, utc, 'NO FIX' if speed is None else '3D'))
        log.close()
        return log.path

    def stats(self):
        """統計 as after a restart, its thread not running: step() does a pass."""
        stats = Stats(self.config, lambda: [(self.logs, None), (self.other, None)])
        stats.collector.allowed = True
        return stats

    def totals(self, stats, unit, now, day=None):
        stats.unit, stats.day = unit, day and on(day)
        stats._view = None
        return stats.view(at(now)).totals

    @property
    def cache(self):
        return self.config / CACHE


class CollectorTests(Cards):
    def test_runs_land_in_the_day_week_month_and_year_they_started(self):
        for start in ('2026-12-31 23:59:58', '2027-01-01 00:00:00', '2027-01-03 23:59:59', '2027-01-04 00:00:00',
                      '2026-01-01 00:00:00'):
            self.record(start, 36, 36, 36, 36)  # The first goes on past midnight, and year's end.
        self.record('2026-12-30 12:00:00', 36, 36, 36, 36, folder=self.other)
        stats = self.stats()
        stats.collector.step()
        for unit, day, runs in (('day', '2026-12-31', 1), ('day', '2027-01-01', 1), ('day', '2027-01-02', 0),
                                ('week', '2026-12-31', 4), ('week', '2027-01-04', 1),
                                ('month', '2026-12-31', 2), ('month', '2027-01-01', 3),
                                ('year', '2026-06-01', 3), ('year', '2027-01-01', 3)):
            with self.subTest(unit=unit, day=day):
                totals = self.totals(stats, unit, '2027-01-04 12:00', day)
                self.assertEqual((totals.runs, totals.distance_m, totals.pending),
                                 (runs, 30 * runs if runs else None, 0))

    def test_the_figures_are_those_of_the_run_details(self):
        path = self.record('2026-12-24 08:00', *(30 + 7.3 * (i % 9) for i in range(200)), step=.2)
        self.record('2026-12-24 09:00', None, None, None)
        stats = self.stats()
        stats.collector.step()
        totals, details = self.totals(stats, 'day', '2026-12-24 12:00'), compute(self.logs, path, Event())
        self.assertEqual((totals.distance_m, totals.moving_ms), (details['distance_m'], details['moving_ms']))
        self.assertEqual(totals.duration_ms, details['duration_ms'] + 2000)
        self.assertEqual((totals.runs, totals.no_distance, totals.no_duration), (2, 1, 0))

    def test_a_six_hour_drive_in_several_recordings_adds_up(self):
        for hour in range(6):
            self.record(f'2026-12-24 {8 + hour:02}:00', *[72] * 31, step=2.0)
        stats = self.stats()
        stats.collector.step()
        totals = self.totals(stats, 'day', '2026-12-24 20:00')
        self.assertEqual((totals.runs, totals.distance_m, totals.moving_ms), (6, 6 * 1200, 6 * 60_000))

    def test_the_gps_clock_dates_a_run_the_handheld_dated_wrongly(self):
        self.record('2026-12-20 23:00', 36, 36, 36, gps_clock='2026-12-24 07:00')
        stats = self.stats()
        stats.collector.step()
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').runs, 1)

    def test_each_recording_is_added_up_once(self):
        self.record('2026-12-24 08:00', 36, 36, 36)
        self.stats().collector.step()
        with patch('dm_stats.subprocess.Popen') as child:
            for stats in (self.stats(), self.stats()):
                stats.collector.step()
                stats.collector.step()
                self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 20)
            child.assert_not_called()

    def test_a_changed_recording_is_added_up_again_and_a_deleted_one_is_gone_from_the_cache_too(self):
        first = self.record('2026-12-24 08:00', 36, 36, 36)
        second = self.record('2026-12-24 09:00', 36, 36, 36)
        stats = self.stats()
        stats.collector.step()
        first.write_text('\n'.join(first.read_text().splitlines()[:3]) + '\n')
        second.unlink()
        for now in (stats, self.stats()):
            now.collector.step()
            totals = self.totals(now, 'day', '2026-12-24 12:00')
            self.assertEqual((totals.runs, totals.distance_m, totals.pending), (1, 10, 0))
        self.assertNotIn(second.stem, self.cache.read_text())

    def test_a_card_taken_out_keeps_what_is_known_of_it(self):
        self.record('2026-12-24 08:00', 36, 36, 36, folder=self.other)
        stats = self.stats()
        stats.collector.step()
        away = self.other.rename(self.root / 'away')
        stats.collector.step()
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').runs, 0)
        away.rename(self.other)
        with patch('dm_stats.subprocess.Popen') as child:
            stats.collector.step()
            child.assert_not_called()
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 20)

    def test_a_lost_or_damaged_cache_is_made_again(self):
        path = self.record('2026-12-24 08:00', 36, 36, 36)
        self.stats().collector.step()
        whole = self.cache.read_text()
        kept = json.loads(whole)
        entry = kept['runs'][str(self.logs)][path.stem]
        broken = [None, b'', whole[:-20].encode(), b'\xff\x00garbage', b'[]', b'{"rules":1,"runs":[]}', b'[' * 100_000,
                  json.dumps(kept | {'rules': 0}).encode()]
        for value in ([entry[0]], [entry[0], [1, 2]], [entry[0], [1, 'x', 2, 3, 4]], [entry[0], [1, 2, -5, 3, 4]],
                      [entry[0], [1, 2, None, 3, 4]], [entry[0], [1, 2, 3, 4, 900]], [entry[0], [1, 2, 3, 4, float('nan')]],
                      'text', 7):
            kept['runs'][str(self.logs)][path.stem] = value
            broken.append(json.dumps(kept).encode())
        for content in broken:
            with self.subTest(content=content and content[:60]):
                self.cache.unlink(missing_ok=True)
                if content is not None:
                    self.cache.write_bytes(content)
                stats = self.stats()
                stats.collector.step()
                self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 20)
                self.assertEqual(self.cache.read_text(), whole)

    def test_absurd_numbers_in_the_cache_are_not_believed(self):
        path = self.record('2026-12-24 08:00', 36, 36, 36)
        self.stats().collector.step()
        whole = json.loads(self.cache.read_text())
        start = whole['runs'][str(self.logs)][path.stem][1][0]
        for figures_ in ([start, 10**400, 20, 2000, None], [start, 2000, 10**400, 2000, None],
                         [start, 2000, 20, 10**400, None], [start, 32 * 86_400_000, 20, 2000, None]):
            whole['runs'][str(self.logs)][path.stem][1] = figures_
            self.cache.write_text(json.dumps(whole))
            stats = self.stats()
            stats.collector.step()
            self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 20)

    def test_a_recording_its_process_dies_on_is_passed_over_and_the_others_added_up(self):
        for hour in range(8, 13):
            self.record(f'2026-12-24 {hour:02}:00', 36, 36, 36)
        stats, spawned, bad, popen = self.stats(), [], [], subprocess.Popen

        def dying(command, **kwargs):
            '''A child that ends without a word at the third of the five.'''
            paths = [part for part in command if part.endswith('.csv')]
            bad.extend(paths[2:3] if len(paths) == 5 else ())
            spawned.append(len(paths))
            whole = command[:-len(paths)]
            return popen(whole + (paths[:2] if bad[0] in paths else paths), **kwargs)

        with patch('dm_stats.subprocess.Popen', dying), patch('builtins.print'):
            for _ in range(5):
                stats.collector._wake.clear()
                stats.collector.step()
                if not stats.collector._wake.is_set():
                    break
        self.assertEqual(spawned, [5, 2])
        totals = self.totals(stats, 'day', '2026-12-24 20:00')
        self.assertEqual((totals.runs, totals.distance_m, totals.pending, totals.no_distance), (5, 80, 0, 1))

    def test_a_process_that_never_works_is_not_started_over_and_over(self):
        for hour in (8, 9, 10):
            self.record(f'2026-12-24 {hour:02}:00', 36, 36, 36)
        stats, popen = self.stats(), subprocess.Popen
        with patch('dm_stats.subprocess.Popen', lambda command, **kwargs: popen(['true'], **kwargs)), \
                patch('builtins.print'):
            stats.collector._wake.clear()
            stats.collector.step()
        self.assertFalse(stats.collector._wake.is_set())

    def test_many_recordings_go_a_few_at_a_time(self):
        for hour in range(8, 13):
            self.record(f'2026-12-24 {hour:02}:00', 36, 36, 36)
        stats = self.stats()
        with patch('dm_stats._BATCH', 2), patch('dm_stats.subprocess.Popen', side_effect=subprocess.Popen) as child:
            for runs in (3, 1, 0):
                stats.collector._wake.clear()
                stats.collector.step()
                self.assertEqual(self.totals(stats, 'day', '2026-12-24 20:00').pending, runs)
                self.assertEqual(stats.collector._wake.is_set(), runs > 0)
        self.assertEqual(child.call_count, 3)

    def test_a_recording_the_card_does_not_give_is_left_until_the_next_start(self):
        path = self.record('2026-12-24 08:00', 36, 36, 36)
        path.chmod(0)
        stats = self.stats()
        with patch('dm_stats.subprocess.Popen', side_effect=subprocess.Popen) as child, patch('builtins.print') as said:
            for _ in range(3):
                stats.collector.step()
        self.assertEqual((child.call_count, said.call_count), (1, 1))
        totals = self.totals(stats, 'day', '2026-12-24 12:00')
        self.assertEqual((totals.runs, totals.pending, totals.no_distance), (1, 0, 1))
        path.chmod(0o600)
        again = self.stats()
        again.collector.step()
        self.assertEqual(self.totals(again, 'day', '2026-12-24 12:00').distance_m, 20)

    def test_the_process_gives_way_and_refuses_a_recording_that_changed_as_it_read(self):
        path = self.record('2026-12-24 08:00', 36, 36, 36)
        for change, key in ((False, 'figures'), (True, 'error')):
            out, real, seen = io.StringIO(), dm_summary.sizes_of, []

            def sizes(at_):
                seen.append(real(at_))
                return seen[0] | {'csv': (1, 1)} if change and len(seen) > 1 else seen[0]

            with patch('dm_summary.sizes_of', sizes), patch('dm_summary.os.nice') as nice, \
                    patch('dm_summary.sys.platform', 'test'), redirect_stdout(out):
                self.assertEqual(dm_summary._main(str(path)), 0)
            nice.assert_called_once_with(19)
            reply = json.loads(out.getvalue())
            self.assertEqual(bool(reply.get(key)), True)
            self.assertEqual('error' in reply, change)

    def test_a_power_cut_while_writing_leaves_the_last_whole_cache(self):
        self.record('2026-12-24 08:00', 36, 36, 36)
        self.stats().collector.step()
        before = self.cache.read_bytes()
        self.record('2026-12-24 09:00', 36, 36, 36)
        with patch('dm_stats.os.replace', side_effect=OSError), patch('builtins.print'):
            self.stats().collector.step()
        self.assertEqual(self.cache.read_bytes(), before)
        stats = self.stats()
        stats.collector.step()
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 40)

    def test_the_cache_is_the_owners_alone_and_neither_a_recording_nor_sent(self):
        self.record('2026-12-24 08:00', 36, 36, 36)
        before = {path.name for path in self.logs.iterdir()}
        self.stats().collector.step()
        self.assertEqual({path.name for path in self.logs.iterdir()}, before)  # Nothing beside the recordings.
        self.assertEqual([path.name for path in self.config.iterdir()], [CACHE])
        self.assertEqual(self.cache.stat().st_mode & 0o077, 0)
        self.assertIsNone(_FILE.fullmatch(CACHE))
        self.assertEqual(unsent(self.config), [])

    def test_open_empty_and_unreadable_recordings_are_counted_without_values(self):
        self.record('2026-12-24 08:00', 36, 36, 36)
        crashed = self.record('2026-12-24 09:00', 36, 36, 36)
        crashed.with_suffix('.closed').unlink()
        damaged = self.record('2026-12-24 10:00', 36, 36, 36)
        damaged.write_text('not a recording\n')
        stats = self.stats()
        stats.collector.step()
        totals = self.totals(stats, 'day', '2026-12-24 12:00')
        self.assertEqual((totals.runs, totals.distance_m, totals.no_distance, totals.no_duration, totals.pending),
                         (3, 20, 2, 2, 0))
        crashed.with_suffix('.closed').write_text(uuid4().hex)  # Recovery closed it.
        stats.collector.step()
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 40)

    def test_nothing_is_added_up_while_not_allowed_and_it_says_how_much_is_left(self):
        for hour in (8, 9, 10):
            self.record(f'2026-12-24 {hour:02}:00', 36, 36, 36)
        stats = self.stats()
        self.assertTrue(stats.view(at('2026-12-24 12:00')).loading)
        stats.collector.allowed = False
        with patch('dm_stats.subprocess.Popen') as child:
            stats.collector.step()
            child.assert_not_called()
        totals = self.totals(stats, 'day', '2026-12-24 12:00')
        self.assertEqual((totals.runs, totals.pending, totals.distance_m), (3, 3, None))

    def test_a_recording_that_starts_stops_the_work_at_once_and_it_goes_on_after(self):
        big = self.record('2026-12-24 08:00', 36, 36, 36)
        header, *rows = big.read_text().splitlines()
        with big.open('w') as out:  # Two hours at 25 Hz: seconds of work.
            out.write(header + '\n')
            start = at('2026-12-24 08:00')
            for i in range(180_000):
                stamp = datetime.fromtimestamp(start + i * .04, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')
                out.write(','.join((stamp, str(i * 40), *rows[0].split(',')[2:])) + '\n')
        stats, children = self.stats(), []
        stats.collector.allowed = False
        popen = subprocess.Popen

        def spawn(*args, **kwargs):
            children.append(popen(*args, **kwargs))
            return children[-1]

        def until(ready):
            deadline = time.monotonic() + 60
            while not ready():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.005)

        log = SessionLog(self.logs)
        with patch('dm_stats.subprocess.Popen', spawn):
            stats.collector.start()
            self.addCleanup(stats.collector.close)
            stats.update(log, False)
            until(lambda: children)
            stats.update(log, True)
            began = time.monotonic()
            until(lambda: children[0].returncode is not None)
            self.assertLess(time.monotonic() - began, 1)
            self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').pending, 1)
            time.sleep(.2)
            self.assertEqual(len(children), 1)  # Nothing more of it while recording.
            stats.update(log, False)
            until(lambda: not self.totals(stats, 'day', '2026-12-24 12:00').pending)
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 12:00').distance_m, 72_000)


class LiveTests(Cards):
    def setUp(self):
        super().setUp()
        self.clock = at('2026-12-24 08:00')
        self.hub = SensorHub(self.config, self.logs)
        self.live = self.stats()
        self.hub.recorded = self.live.recorded

    def begin(self, **kwargs):
        self.hub.log = SessionLog(self.logs, **kwargs)
        self.hub._started = True
        self.hub.log.start()

    def drive(self, seconds, seed=1, hz=25):
        """GPS with losses of fix, pauses and spikes, OBD readings between, at jittery times."""
        chance = random.Random(seed)
        tow, speed = 1000, 50.0
        for i in range(seconds * 25):
            self.clock += .04 + chance.uniform(-.002, .002)
            tow += 40
            if chance.random() < .003:
                gap = chance.choice((.5, 1.9, 2.1, 7))
                self.clock, tow = self.clock + gap, tow + round(gap * 1000)
            speed = max(0.0, min(180.0, speed + chance.uniform(-3, 3)))
            shown = 260.0 if chance.random() < .002 else speed
            utc = None if i < 40 else datetime.fromtimestamp(self.clock, timezone.utc).replace(microsecond=0)
            self.hub.emit(frame(tow, shown, utc, 'NO FIX' if chance.random() < .01 else '3D'))
            field = chance.choice(('rpm', 'speed_obd', 'coolant_c', 'map_kpa'))
            value = {'rpm': 3000.25, 'speed_obd': round(speed), 'coolant_c': 88, 'map_kpa': 101}[field]
            self.hub.emit(dict(OBD_EMPTY, obd_connected=True, obd_multi=True) | {field: value}, field)

    def closed(self):
        return {path.with_suffix('.csv'): figures(self.logs, path.with_suffix('.csv'), Event())
                for path in self.logs.glob('*.closed')}

    def test_the_live_totals_are_those_of_the_file_at_every_recording_rate(self):
        for hz in (1, 5, 10, 25):
            with self.subTest(hz=hz):
                self.hub.record_hz = hz
                self.begin()
                self.drive(60, seed=hz)
                self.live.update(self.hub.log, True)
                one, = [live for live in self.live._live if live.log is self.hub.log]
                self.hub.log.close()
                self.assertEqual(one.figures, self.closed()[one.path])
                self.assertIsNotNone(one.figures.max_speed_kmh)
        self.assertEqual(len({one.path for one in self.live._live}), 4)

    def test_a_racebox_restarted_at_engine_start_agrees_too(self):
        self.begin()
        for tow, gap in ((17_800, .2), (18_000, .2), (5_960, 14.4), (6_160, .2), (6_360, .2), (4_000, 1.2), (4_200, .2)):
            self.clock += gap
            self.hub.emit(frame(tow, 72.0))
        self.live.update(self.hub.log, True)
        one, = self.live._live
        self.assertEqual((one.figures.moving_ms, one.figures.distance_m), (800, 16))  # 0.2, 0.4 and 0.2 s.
        self.hub.log.close()
        self.assertEqual(one.figures, self.closed()[one.path])

    def test_obd_alone_and_an_unreadable_value_agree_too(self):
        self.begin()
        for i in range(50):
            self.clock += .5
            self.hub.emit(dict(OBD_EMPTY, obd_connected=True, speed_obd=40 + i % 7), 'speed_obd')
        self.live.update(self.hub.log, True)
        one = self.live._live[0]
        self.assertGreater(one.figures.distance_m, 100)
        before = one.figures
        self.hub.log.close()
        self.assertEqual(before, self.closed()[one.path])
        self.begin()
        for speed in (60, 700, 60):  # The summary refuses it, and so does the live total.
            self.clock += 1
            self.hub.emit(frame(round(self.clock) % 1000 * 1000, speed))
        self.live.update(self.hub.log, True)
        self.assertIsNone(self.live._live[1].figures)
        self.hub.log.close()
        with self.assertRaises(ValueError):
            figures(self.logs, self.live._live[1].path, Event())

    def test_a_recording_that_goes_on_in_new_files_adds_up_live_and_after(self):
        self.begin(max_values=5000)
        self.drive(60)
        self.live.update(self.hub.log, True)
        view = self.live.view(self.clock)
        self.assertGreater(view.totals.runs, 4)
        self.assertTrue(view.live)
        self.hub.log.close()
        files = self.closed()
        self.assertEqual({one.path: one.figures for one in self.live._live}, files)
        self.assertEqual(view.totals.distance_m, sum(found.distance_m for found in files.values()))
        self.assertEqual(view.totals.moving_ms, sum(found.moving_ms for found in files.values()))
        # Seen on the card before they were taken over: never counted twice.
        self.live.collector.allowed = False
        self.live.collector.step()
        again = self.totals(self.live, 'day', '2026-12-24 08:05')
        self.assertEqual((again.runs, again.distance_m), (view.totals.runs, view.totals.distance_m))

    def test_a_file_filled_to_the_last_value_goes_on_in_a_new_one_only_with_the_next_row(self):
        self.begin(max_values=4 * GPS_ROW_VALUES)
        for i, files in ((4, 1), (5, 2)):
            while self.clock < at('2026-12-24 08:00') + i:
                self.clock += 1
                self.hub.emit(frame(round(self.clock) % 1000 * 1000, 36.0))
            self.live.update(self.hub.log, True)
            self.assertEqual(len(self.live._live), files)
        self.hub.log.close()
        self.assertEqual({one.path: one.figures for one in self.live._live}, self.closed())

    def test_a_recording_that_did_not_close_is_not_taken_over(self):
        self.begin()
        self.drive(5)
        self.live.update(self.hub.log, True)
        self.hub.replace_log(self.logs, None, None, False)
        path = self.live._live[0].path
        path.with_suffix('.closed').unlink()  # As if the card had refused it.
        self.live.update(self.hub.log, False)
        self.live.collector.step()
        self.assertEqual(self.live.collector._kept.get(str(self.logs), {}), {})

    def test_a_closed_recording_is_kept_from_the_live_totals_without_reading_it_again(self):
        self.begin()
        self.drive(20)
        self.live.update(self.hub.log, True)
        shown = self.live.view(self.clock).totals
        self.hub.replace_log(self.logs, None, None, False)
        with patch('dm_stats.subprocess.Popen') as child:
            self.live.update(self.hub.log, False)
            self.assertEqual(self.totals(self.live, 'day', '2026-12-24 09:00').distance_m, shown.distance_m)
            self.live.collector.step()
            self.live.update(self.hub.log, False)
            self.assertEqual(self.live._live, [])
            for stats in (self.live, self.stats()):
                stats.collector.step()
                after = self.totals(stats, 'day', '2026-12-24 09:00')
                self.assertEqual(vars(after), vars(shown))
            child.assert_not_called()

    def test_quitting_while_recording_keeps_its_totals(self):
        self.begin()
        self.drive(20)
        self.hub.close()  # As run() ends: the recorder first, then the statistics.
        self.live.close()
        found, = self.closed().values()
        stats = self.stats()
        with patch('dm_stats.subprocess.Popen') as child:
            stats.collector.step()
            child.assert_not_called()
        self.assertEqual(self.totals(stats, 'day', '2026-12-24 09:00').distance_m, found.distance_m)

    def test_after_card_trouble_the_files_are_added_up_and_not_what_was_shown(self):
        answering, fsync = Event(), os.fsync
        with patch('dm_recording.os.fsync', lambda fd: (answering.wait(20), fsync(fd))), patch('builtins.print'):
            self.begin()
            log, self.hub.log._pending.maxsize = self.hub.log, 200
            self.drive(10)  # More than the queue holds, the card silent.
            self.assertTrue(log.error)
            answering.set()
            deadline = time.monotonic() + 10
            while not log.resumes and time.monotonic() < deadline:
                time.sleep(.01)
            self.drive(5, seed=2)
            log.close()
        self.live.update(self.hub.log, True)
        self.assertEqual({one.path: one.figures for one in self.live._live}, self.closed())  # The new file apart.
        self.hub.log = SessionLog(self.logs, enabled=False)
        self.live.update(self.hub.log, True)
        self.live.collector.allowed = False
        self.live.collector.step()
        self.live.update(self.hub.log, True)
        self.assertEqual(self.totals(self.live, 'day', '2026-12-24 09:00').pending, 2)

    def test_a_run_from_before_midnight_is_yesterdays_while_it_goes_on(self):
        self.clock = at('2026-12-23 23:59:50')
        self.begin()
        self.drive(30)
        self.assertGreater(self.clock, at('2026-12-24 00:00'))
        self.live.update(self.hub.log, True)
        self.assertEqual(self.live.view(self.clock).totals.runs, 0)
        self.live.step(-1, self.clock)
        self.assertEqual(self.live.view(self.clock).totals.runs, 1)
        self.live.step(1, self.clock)
        self.assertIsNone(self.live.day)
        self.hub.log.close()

    def test_the_numbers_change_once_a_second_at_most(self):
        self.begin()
        self.drive(5)
        now = [100.0]
        with patch('dm_stats.monotonic', lambda: now[0]), patch.object(Stats, '_made', autospec=True,
                                                                       side_effect=Stats._made) as made:
            for _ in range(61):
                self.live.update(self.hub.log, True)
                self.live.view(self.clock)
                now[0] += 1 / 30
            self.assertIn(made.call_count, (2, 3))
        self.hub.log.close()

    def test_a_sample_under_way_as_the_statistics_are_switched_off_harms_no_receiver(self):
        reads = [self.live.recorded]

        class SwitchedOff(SensorHub):  # By the screen's thread, between two looks of the receiver's.
            recorded = property(lambda self: reads.pop() if reads else None, lambda self, queue: None)

        hub = SwitchedOff(self.config, self.logs)
        hub.log.start()
        hub.emit(frame(1000, 50.0))
        hub.log.close()
        self.assertEqual(self.live.recorded.qsize(), 1)

    def test_samples_that_are_not_recorded_are_not_counted(self):
        self.hub.log = SessionLog(self.logs, enabled=False)
        self.drive(5)
        self.hub.emit(GPS_EMPTY)
        self.live.update(self.hub.log, False)
        self.assertEqual(self.live.view(self.clock).totals.runs, 0)


class ScreenTests(Buttons):
    """統計 in 走行履歴, driven with buttons."""

    def setUp(self):
        super().setUp()
        self.now = at('2026-12-24 12:00')
        self.enterContext(patch('drive_mode_ui.time.time', lambda: self.now))
        day = on('2026-12-24')
        self.found = [(Path('a.csv'), Run(day, 3_600_000, 41_500, 2_490_000, 97.4)),
                      (Path('b.csv'), Run(day - 1, 60_000)),
                      (Path('c.csv'), Run(day - 40, 7_200_000, 100_000, 6_000_000, 118.0))]
        self.publish()

    def publish(self):
        stats = self.ui.stats
        stats.collector.found = dm_stats.Found(tuple(self.found), stats.collector._taken)
        stats._view = None

    def test_l2_and_r2_go_through_the_list_and_the_periods_with_a_stop_at_each_end(self):
        self.go('history')
        self.assertEqual(self.at, ('history', 'history'))
        seen = []
        for _ in range(6):
            self.press('R2')
            seen.append((self.at[1], self.ui.stats.unit))
        self.assertEqual(seen, [('stats', 'day'), ('stats', 'week'), ('stats', 'month'), ('stats', 'year'),
                                ('stats', 'year'), ('stats', 'year')])
        self.press(*['L2'] * 6)
        self.assertEqual(self.at, ('history', 'history'))
        for label in ('一覧', '今日', '週', '月', '年'):
            self.assertIn(label, self.drawn())

    def test_the_list_keeps_its_own_buttons(self):
        self.go('history')
        self.press('DOWN', 'A')
        self.assertEqual(self.ui.history.view, 'detail')
        self.press('R2')
        self.assertEqual((self.at, self.ui.history.view), (('history', 'history'), 'detail'))

    def test_today_in_numbers(self):
        self.go('history')
        self.press('R2')
        drawn = self.drawn()
        for text in ('2026年12月24日（木）', '41.5', '41:30', '走行数  /  件', '走った日  /  日', '経過時間  1:00:00'):
            self.assertIn(text, drawn)
        self.assertTrue(any('この本体' in text for text in drawn))
        self.assertFalse(any('除く' in text or '集計中' in text for text in drawn))

    def test_left_and_right_go_through_the_periods_as_far_as_there_are_runs(self):
        self.go('history')
        self.press('R2', 'RIGHT')
        self.assertIn('2026年12月24日（木）', self.drawn())
        self.press('LEFT')
        drawn = self.drawn()
        self.assertIn('2026年12月23日（水）', drawn)
        self.assertEqual(drawn.count('値のない 1 件を除く'), 1)
        self.assertEqual(drawn.count('--'), 2)
        self.assertNotIn('0', drawn)
        self.press('LEFT')
        self.assertIn('走行なし', self.drawn())
        self.press('R2')  # The week around it,
        self.assertIn('2026年12月21日〜27日', self.drawn())
        self.press('R2', 'LEFT', 'LEFT')
        self.assertIn('2026年11月', self.drawn())  # with nothing before 14 November.
        self.assertIn('100.0', self.drawn())
        self.press('L2')
        self.assertIn('2026年10月26日〜11月1日', self.drawn())
        self.press('L2')
        self.assertIn('2026年12月24日（木）', self.drawn())  # 今日 is always today.

    def test_a_period_goes_on_with_the_clock(self):
        self.go('history')
        self.press('R2')
        self.now = at('2026-12-25 00:00:01')
        self.ui.stats._view = None
        self.assertIn('2026年12月25日（金）', self.drawn())
        self.assertIn('走行なし', self.drawn())

    def test_the_gps_clock_is_todays_where_the_handhelds_is_behind(self):
        self.now = at('2026-12-01 12:00')
        self.ui.tm.utc = datetime(2026, 12, 24, 3, 0, tzinfo=timezone.utc)
        self.go('history')
        self.press('R2')
        self.assertIn('2026年12月24日（木）', self.drawn())

    def test_the_gps_time_goes_on_after_the_racebox_is_off(self):
        self.now = at('2026-12-01 12:00')
        ui, elapsed = self.ui, [500.0]
        with patch('drive_mode_ui._elapsed', lambda: elapsed[0]):
            ui.tm.utc = datetime(2026, 12, 24, 14, 59, tzinfo=timezone.utc)
            ui.update()
            ui.tm.utc = None
            ui.update()
            self.go('history')
            self.press('R2')
            self.assertIn('2026年12月24日（木）', self.drawn())
            elapsed[0] += 120  # Past midnight, by it.
            ui.stats._view = None
            self.assertIn('2026年12月25日（金）', self.drawn())

    def test_with_the_handhelds_clock_behind_the_runs_after_it_can_still_be_reached(self):
        self.now = at('2026-12-22 12:00')  # Runs of the 23rd and 24th by the GPS, and no RaceBox since.
        self.go('history')
        self.press('R2')
        self.assertIn('2026年12月22日（火）', self.drawn())
        for title_ in ('2026年12月23日（水）', '2026年12月24日（木）', '2026年12月24日（木）'):
            self.press('RIGHT')
            self.assertIn(title_, self.drawn())
        self.assertIn('41.5', self.drawn())
        self.assertFalse(self.ui.stats.view(self.now).later)
        self.press('LEFT', 'LEFT')
        self.assertIsNone(self.ui.stats.day)  # Today again, which moves on with the clock.
        self.assertTrue(self.ui.stats.view(self.now).later)
        self.press('R2')
        self.assertIn('2026年12月21日〜27日', self.drawn())
        self.assertFalse(self.ui.stats.view(self.now).later)

    def test_a_recording_warning_is_shown_in_the_statistics_and_not_over_the_lists_keys(self):
        ui, log = self.ui, self.ui.hub.log
        ui.auto.expires = datetime.now(timezone.utc) + timedelta(days=2, hours=1)
        self.go('history')

        def shown():
            ui.render()
            band = ui.display._band(ui, None)
            return band and band.title

        def reset():
            log.enabled, log.error, log.trouble, log.folder = True, False, None, self.logs
            ui.hub.link.update(obd=None)
            ui.linked.clear()

        troubles = {
            'カードを確認': lambda: (setattr(log, 'error', True), setattr(log, 'trouble', 'failed')),
            '空きが不足': lambda: (setattr(log, 'error', True), setattr(log, 'trouble', 'full')),
            '遅れています': lambda: (setattr(log, 'error', True), setattr(log, 'trouble', 'stalled')),
            'なし・記録停止': lambda: setattr(log, 'folder', None),
            'あと 3 日': lambda: None,
        }
        for words, trouble in troubles.items():
            with self.subTest(words):
                reset()
                trouble()
                self.assertIsNone(shown())
                self.press('R2')
                self.assertIn(words, shown() or '')
                self.press('L2')

    def test_parked_neither_no_recording_nor_a_receiver_that_is_off_hides_the_keys(self):
        ui = self.ui
        ui.hub.link.update(obd='reconnecting')
        ui.linked.add('obd')
        self.go('history')
        for _ in UNITS:
            self.press('R2')
            drawn = self.drawn()
            for text in ('期間', '戻る', '設定'):
                self.assertIn(text, drawn)
            self.assertFalse(any('記録していません' in text or '再接続中' in text for text in drawn))
        ui.unrecorded_ok, ui._moving_at = True, -math.inf  # Off again, for long enough.
        ui.tm.fix, ui.tm.speed_gnss = '3D', 40.0
        self.assertTrue(any('記録していません' in text for text in self.drawn()))
        self.assertEqual(ui.display._band(ui, None).color, T.crit)
        ui.hub.log.enabled = True
        self.assertIn('OBD 再接続中', self.drawn())

    def test_the_list_says_how_to_record_with_auto_send_on_too(self):
        for choice in ('off', 'position'):
            for enabled in (False, True):
                self.ui.auto.choice, self.ui.hub.log.enabled = choice, enabled
                self.go('history')
                drawn = self.drawn()
                for text in ('L2/R2', '統計', '詳細', '削除', 'L2+R2', '一時停止' if enabled else '記録開始'):
                    self.assertIn(text, drawn)
                self.assertEqual('今すぐ同期' in drawn, choice != 'off')

    def test_opening_it_reads_the_cards_again(self):
        self.go('history')
        self.ui.stats.collector._wake.clear()
        self.press('R2')
        self.assertTrue(self.ui.stats.collector._wake.is_set())

    def test_the_app_adds_up_older_runs_and_keeps_the_one_open_as_it_quits(self):
        ui = self.ui
        ui.stats.collector.found = None
        ui.stats.collector.cards = lambda: [(self.logs, None)]
        self.now = at('2026-12-24 12:00')
        for stem in RUNS:
            (self.logs / f'{stem}.csv').unlink()
            (self.logs / f'{stem}.closed').unlink()
        deadline = time.monotonic() + 20

        def frames(guard):
            ui._add_up()
            if ui.stats.collector.found is not None or time.monotonic() > deadline:
                if ui.hub.log.path is None:
                    ui.hub.replace_log(self.logs, None, None, True)
                    for i in range(100):
                        self.now += .04
                        ui.hub.emit(frame(i * 40, 90.0))
                    return
                ui.running = False

        with patch('dm_recording.time', lambda: self.now), patch('dm_recording._elapsed', lambda: self.now), \
                patch.object(ui, '_frame', frames), patch('pygame.display.flip'):
            ui.run()
        self.assertLess(time.monotonic(), deadline)
        kept = json.loads((self.root / CACHE).read_text())['runs'][str(self.logs)]
        path = ui.hub.log.path
        self.assertEqual(kept[path.stem][1], list(figures(self.logs, path, Event())))

    def test_what_is_still_added_up_is_said_with_the_numbers_so_far(self):
        self.found.append((Path('d.csv'), Run(on('2026-12-24'), pending=True)))
        self.publish()
        self.go('history')
        self.press('R2')
        drawn = self.drawn()
        self.assertTrue(any(text.startswith('集計中 1 / 2') for text in drawn))
        self.assertIn('41.5', drawn)
        self.found[0] = (Path('a.csv'), Run(on('2026-12-24'), 60_000, 500, 60_000))
        self.found.append((Path('e.csv'), Run(on('2026-12-24'), 60_000)))
        self.publish()
        drawn = self.drawn()
        self.assertTrue(any('集計中 2 / 3・値のない 1 件を除く' in text for text in drawn))
        self.ui.stats.collector.found = None
        self.ui.stats._view = None
        self.assertIn('集計中', self.drawn())

    def test_b_goes_back_to_where_it_was_opened_from_and_settings_comes_back_to_it(self):
        self.go('circuit', 'g')
        self.go('history')
        self.press('R2', 'R2', 'Y')
        self.assertEqual(self.at[0], 'settings')
        self.press('B')
        self.assertEqual((self.at, self.ui.stats.unit), (('history', 'stats'), 'week'))
        self.press('B')
        self.assertEqual(self.at, ('circuit', 'g'))
        self.go('history')
        self.assertEqual(self.at, ('history', 'history'))

    def test_units_follow_the_settings(self):
        self.ui.units['speed'] = 'mph'
        self.go('history')
        self.press('R2')
        drawn = self.drawn()
        for text in ('25.8', '距離  /  mi'):
            self.assertIn(text, drawn)

    def test_the_run_under_way_is_in_today_and_says_so(self):
        ui = self.ui
        ui.hub.replace_log(self.logs, None, None, True)
        with patch('dm_recording.time', lambda: self.now), patch('dm_recording._elapsed', lambda: self.now):
            for i in range(200):
                self.now += .04
                ui.hub.emit(frame(i * 40, 90.0))
            ui.update()
        self.go('history')
        self.press('R2')
        ui.stats._view = None
        drawn = self.drawn()
        self.assertIn('41.7', drawn)  # 41.5 km and 199 m.
        self.assertEqual(drawn[drawn.index('走行数  /  件') + 1], '2')
        self.assertTrue(any('記録中の走行を含む' in text for text in drawn))
        self.press('LEFT')
        self.assertFalse(any('記録中の走行を含む' in text for text in self.drawn()))

    def test_nothing_is_added_up_while_recording_or_sending(self):
        ui = self.ui
        ui.update()
        self.assertTrue(ui.stats.collector.allowed)
        ui.auto.state = 'sending'
        ui.update()
        self.assertFalse(ui.stats.collector.allowed)
        ui.auto.state = 'idle'
        with patch.object(type(ui.web), 'occupied', True):
            ui.update()
            self.assertFalse(ui.stats.collector.allowed)
        ui.hub.log.enabled, ui.hub.log.path = True, self.logs / 'racebox-20261224-120000-abcd1234.csv'
        ui.update()
        self.assertFalse(ui.stats.collector.allowed)
        ui.hub.log.path = None  # On, and waiting for its first sample.
        ui.update()
        self.assertTrue(ui.stats.collector.allowed)

    def test_no_period_says_how_fast_and_none_of_its_numbers_is_a_feat(self):
        self.found += [(Path('d.csv'), Run(on('2026-12-02'), 60_000, 1_000, 60_000, 60.0)),
                       (Path('e.csv'), Run(on('2026-12-02'), 60_000, 1_000, 60_000, 60.0))]
        self.publish()
        self.go('history')
        for _ in UNITS:
            self.press('R2')
            self.assertFalse(any('速度' in text or 'km/h' in text for text in self.drawn()))
        self.press('L2')  # The month: a.csv, b.csv, d.csv and e.csv, on three days.
        with patch.object(type(self.ui.display.face), 'number', autospec=True,
                          side_effect=type(self.ui.display.face).number) as number:
            self.ui.render()
        numbers = [(str(call.args[1]), call.args[5]) for call in number.call_args_list]
        self.assertEqual([value for value, _ in numbers], ['43.5', '43:30', '4', '3'])
        self.assertEqual(len({color for _, color in numbers}), 1)


if __name__ == '__main__':
    unittest.main()
