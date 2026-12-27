# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from collections import deque
from contextlib import redirect_stdout
import csv
import io
from datetime import datetime, timedelta
from fractions import Fraction as F
import os
from queue import Empty
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import dm_obd
from dm_live import GPS_EMPTY, OBD_EMPTY, SensorHub
from dm_racebox import _Decoder
from dm_recording import ZERO, SessionLog
from dm_sessions import SessionBrowser
from test_obd import REPLIES
from test_racebox import SAMPLE, MOVING


class RecordingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'logs'

    def test_records_sensor_samples_not_render_frames_or_disconnects(self):
        hub = SensorHub(self.root, self.folder)
        hub.start()
        self.addCleanup(hub.close)
        no_fix = bytearray(SAMPLE)
        no_fix[26] = 0
        no_fix[-2:] = bytes.fromhex('0327')
        decoder = _Decoder()
        for frame in decoder.feed(no_fix + MOVING):
            hub.emit(frame)
        hub.emit(GPS_EMPTY)
        hub.emit({'obd_connected': True, 'rpm': 1200}, 'rpm')
        hub.emit(next(_Decoder().feed(SAMPLE)))
        hub.close()
        file = hub.log.path
        with file.with_suffix('.obd.csv').open(newline='') as source:
            row, = csv.DictReader(source)
        self.assertEqual(row['rpm'], '1200')
        with file.open(newline='') as source:
            first, second, third = csv.DictReader(source)
        self.assertEqual((first['fix'], first['lat_deg'], first['lon_deg'], first['speed_kmh']), ('NO FIX', '', '', ''))
        self.assertEqual([float(first[k]) for k in ('ax_g', 'ay_g', 'az_g')], [-.003, .113, .974])
        self.assertEqual([float(first[k]) for k in ('roll_dps', 'pitch_dps', 'yaw_dps')], [-2.09, .86, -.04])
        self.assertEqual(int(second['itow_ms']) - int(first['itow_ms']), 40)
        self.assertEqual(float(second['speed_kmh']), 90)
        self.assertEqual(float(third['lat_deg']), 42.6719035)
        self.assertTrue(first['received_utc'].endswith('Z'))
        self.assertEqual(file.stat().st_mode & 0o077, 0)

    def test_queue_rides_out_a_minute_of_card_stall_at_multi_pid_rates(self):
        # Multi-PID OBD writes four rows a request (up to 100/s) beside 25 GPS rows a second.
        log = SessionLog(self.folder)  # writer not started: the card is stalled
        for i in range(60 * (100 + 25)):
            log.append({'obd_connected': True, 'rpm': 1000.0 + i}, 'rpm')
        self.assertFalse(log.error)
        self.assertTrue(log.enabled)

    def test_obd_without_gps_records_only_fresh_responses_and_keeps_repeated_zeros(self):
        hub = SensorHub(self.root, self.folder)
        hub.start()
        self.addCleanup(hub.close)
        stop = threading.Event()
        replies = {**REPLIES, '010C': b'410C0000', '0133': b'NO DATA', '015C': b'NO DATA'}

        def ask(cmd, timeout=1):
            if cmd.startswith('0142'):
                stop.set()
            return replies[cmd[:4]]

        for _ in range(2):
            stop.clear()
            dm_obd._poll(ask, hub.emit, stop)
            hub.emit(OBD_EMPTY)
        self.assertTrue(hub.split_log(None))
        hub.emit(dict(obd_connected=True, speed_obd=43), 'speed_obd')
        hub.close()
        browser = SessionBrowser(self.folder)
        browser.open(hub.log.path)
        current, previous = browser.entries
        self.assertIn('OBD', previous.formats)
        marker = previous.path.with_suffix('.closed')
        self.assertRegex(marker.read_text(), r'^[a-f0-9]{32}$')
        self.assertEqual(previous.parts['obd.csv'].stat().st_mode & 0o777, 0o600)
        with previous.parts['obd.csv'].open(newline='') as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            self.assertTrue(row.pop('received_utc').endswith('Z'))
            self.assertEqual(sum(bool(v) for v in row.values()), 1)
            self.assertEqual((row['baro_kpa'], row['oil_c']), ('', ''))
        for key, value in [('rpm', 0), ('speed_kmh', 70), ('coolant_c', 90), ('intake_c', 34),
                           ('map_kpa', 200), ('throttle_pct', 60), ('voltage_v', 14.15)]:
            self.assertEqual([float(r[key]) for r in rows if r[key]], [value, value])
        with current.parts['obd.csv'].open(newline='') as f:
            row, = csv.DictReader(f)
        self.assertEqual(row['speed_kmh'], '43')
        # The adapter answered only rpm to the multi-PID probe: single PIDs, noted once per recording.
        with previous.parts['obdmode.csv'].open(newline='') as f:
            mode, = csv.DictReader(f)
        self.assertTrue(mode.pop('received_utc').endswith('Z'))
        self.assertEqual(mode, {'obd_mode': 'single'})
        self.assertNotIn('obdmode.csv', current.parts)  # that reading said nothing about the mode
        with patch('dm_sessions.monotonic', side_effect=[0, 1]):
            for button in ('DOWN', 'X', 'Y'):
                browser.act(button, hub.log.path)
        self.assertFalse(previous.parts['obd.csv'].exists())
        self.assertFalse(previous.parts['obdmode.csv'].exists())
        self.assertFalse(marker.exists())
        self.assertTrue(current.parts['obd.csv'].exists())

    def test_the_raw_fix_bytes_are_kept_so_a_dropped_flag_tells_from_a_lost_fix(self):
        from dm_web_recording import _PRIMARY, RAW_FIX
        log = SessionLog(self.folder)
        log.start()
        no_fix = bytearray(SAMPLE)
        no_fix[26] = 0  # Fix status: none.
        no_fix[-2:] = bytes.fromhex('0327')
        for frame in _Decoder().feed(no_fix + MOVING):
            log.append(frame)
        log.close()
        with log.path.open(newline='') as source:
            header = next(csv.reader(source))
        self.assertEqual(header, _PRIMARY + RAW_FIX)  # Trailing: the readers send what they always did.
        with log.path.open(newline='') as source:
            rows = list(csv.DictReader(source))
        self.assertEqual([(r['fix'], r['fix_status'], r['fix_flags'], r['coord_flags']) for r in rows],
                         [('NO FIX', '0', '1', '0'), ('3D', '3', '33', '0')])

    def test_obd_mode_changes_are_noted_beside_the_run(self):
        log = SessionLog(self.folder)
        log.start()
        for multi in (True, True, False, False, True):
            log.append({'obd_connected': True, 'rpm': 900.0, 'obd_multi': multi}, 'rpm')
        log.close()
        with log.path.with_suffix('.obdmode.csv').open(newline='') as f:
            self.assertEqual([row['obd_mode'] for row in csv.DictReader(f)], ['multi', 'single', 'multi'])

    def test_mode_changes_are_noted_beside_the_run_for_upload_hints(self):
        log = SessionLog(self.folder)
        log.start()
        log.hint = ('circuit', 'tsukuba-tc2000')
        log.append(next(_Decoder().feed(SAMPLE)))
        log.append(next(_Decoder().feed(MOVING)))
        log.hint = ('street', '')
        log.append(next(_Decoder().feed(MOVING)))
        log.close()
        with log.path.with_suffix('.mode.csv').open(newline='') as source:
            rows = list(csv.reader(source))
        self.assertEqual([row[1:] for row in rows], [['mode', 'course'], ['circuit', 'tsukuba-tc2000'], ['street', '']])
        with log.path.open(newline='') as source:
            first = next(csv.DictReader(source))
        self.assertEqual(rows[1][0], first['received_utc'])  # The time of the sample it came with.
        browser = SessionBrowser(self.folder)
        browser.open(None)
        self.assertIn('mode.csv', browser.selected.parts)  # Deleted with the run.

    def test_starts_only_on_data_and_never_truncates_an_earlier_run(self):
        log = SessionLog(self.folder)
        log.start()
        log.close()
        self.assertFalse(self.folder.exists())
        for payload in (SAMPLE, MOVING):
            log = SessionLog(self.folder)
            log.start()
            log.append(next(_Decoder().feed(payload)))
            log.close()
        speeds = []
        for path in self.folder.glob('*.csv'):
            with path.open() as source:
                speeds.append(float(next(csv.DictReader(source))['speed_kmh']))
        self.assertEqual(sorted(speeds), [.126, 90])

    def recorded(self, hub):
        """The itow_ms of every GPS row in the hub's one session file."""
        hub.close()
        self.assertEqual([path for path in self.folder.glob('*.csv') if len(path.suffixes) == 1], [hub.log.path])
        with hub.log.path.open() as source:
            return [int(r['itow_ms']) for r in csv.DictReader(source)]

    def test_each_rate_is_exact_from_jittery_25_hz_across_the_week_rollover(self):
        """4 s of 25 Hz, ±3 ms of receiver jitter, the GPS week ending after 2 s. Holding the last
        recorded time 1000 / Hz ms apart would keep about 33 rows at 10 Hz (8.3 Hz), not 40."""
        frame, = _Decoder().feed(SAMPLE)
        jitter = (0, 3, -2, 1, -3, 2)
        tows = [(604798010 + 40 * i + jitter[i % 6]) % 604800000 for i in range(100)]
        for hz in (1, 5, 10, 25):
            with self.subTest(hz=hz):
                for path in self.folder.glob('*'):
                    path.unlink()
                hub = SensorHub(self.root, self.folder)
                hub.record_hz = hz
                hub.start()
                for tow in tows:
                    hub.emit(dict(frame, itow_ms=tow))
                    hub.emit(dict(obd_connected=True, rpm=900), 'rpm')
                kept = self.recorded(hub)
                self.assertEqual(len(kept), 4 * hz)
                self.assertEqual(kept[0], tows[0])
                for second in (604798, 604799, 0, 1):  # Each second of receiver time holds exactly hz rows.
                    self.assertEqual(sum(t // 1000 == second for t in kept), hz)
                with hub.log.path.with_suffix('.obd.csv').open() as source:
                    self.assertEqual(len(list(csv.DictReader(source))), 100)  # OBD is never thinned.
                self.assertEqual(hub.samples.qsize(), 200)  # Nor is the display and timing feed.

    def test_rate_change_applies_at_once_in_the_same_session_file(self):
        hub = SensorHub(self.root, self.folder)
        hub.start()
        frame, = _Decoder().feed(SAMPLE)
        tow = 10_000
        for hz, seconds in ((25, 1), (1, 2), (10, 1), (5, 1), (25, 1)):
            hub.record_hz = hz
            for _ in range(25 * seconds):
                hub.emit(dict(frame, itow_ms=tow))
                tow += 40
        kept = self.recorded(hub)
        self.assertEqual(len(kept), 25 + 2 + 10 + 5 + 25)
        self.assertEqual(kept[25:27], [11_000, 12_000])  # 1 Hz from the next second on, no extra row.
        self.assertEqual(kept[27:29], [13_000, 13_120])

    def test_wrong_device_or_symlink_never_receives_a_recording(self):
        for folder, device in ((self.folder, self.root.stat().st_dev + 1), (self.root / 'link', None)):
            if device is None:
                folder.symlink_to(self.root, target_is_directory=True)
            log = SessionLog(folder, device=device)
            log.start()
            log.append(next(_Decoder().feed(SAMPLE)))
            log.close()
            self.assertTrue(log.error)
            self.assertIsNone(log.path)
        self.assertFalse(self.folder.exists())
        self.assertFalse(list(self.root.glob('*.csv')))

    def test_row_times_never_go_back_or_jump_when_the_wall_clock_is_set(self):
        """A time sync while recording: back 5 s, then 120 days on (a clock that started unset)."""
        log = SessionLog(self.folder)
        log.start()
        log.hint = ('street', '')
        frame = next(_Decoder().feed(MOVING))
        start = 1.8e9
        with patch('dm_recording.time', side_effect=[start, start - 5, start + 120 * 86400, start - 1]):
            for _ in range(3):
                log.append(frame)
            log.append({'obd_connected': True, 'rpm': 900.0, 'obd_multi': True}, 'rpm')
        log.close()
        stamps = []
        for suffix in ('.csv', '.obd.csv', '.mode.csv', '.obdmode.csv'):
            with log.path.with_suffix(suffix).open(newline='') as source:
                stamps += [datetime.fromisoformat(row['received_utc']).timestamp() for row in csv.DictReader(source)]
        gps, obd = stamps[:3], stamps[3]
        self.assertEqual(gps, sorted(gps))
        self.assertLessEqual(gps[-1], obd)
        self.assertLess(obd - start, 5)  # Counted on from the first sample's wall clock, not reread.
        self.assertGreaterEqual(min(stamps), start)
        self.assertEqual(log.path.name[8:23], datetime.fromtimestamp(start).strftime('%Y%m%d-%H%M%S'))

    def test_any_writer_failure_shows_as_a_recording_error_with_its_type_only(self):
        frame = next(_Decoder().feed(MOVING))
        for error, row, logged, trouble in (
                (None, dict(frame, sats=None), 'TypeError', 'halted'),  # No VBO row can hold it.
                (OSError(5, 'Input/output error', 'racebox-20261220.csv'), frame, 'OSError', 'failed')):
            with self.subTest(logged), patch('dm_recording.os.fsync', side_effect=error):
                log = SessionLog(self.folder)
                log.start()
                out = io.StringIO()
                with redirect_stdout(out):
                    log.append(row)
                    deadline = time.monotonic() + 5
                    while not log.error and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertEqual((log.error, log.trouble), (True, trouble))  # 記録エラー, not 記録中 over nothing.
                    log.close()
                self.assertEqual(out.getvalue(), f'Recording stopped: {logged}\n')

    def test_write_failure_does_not_stop_live_telemetry(self):
        with patch('dm_recording.os.fsync', side_effect=OSError('storage disconnected')):
            hub = SensorHub(self.root, self.folder)
            hub.start()
            hub.emit(next(_Decoder().feed(MOVING)))
            hub.close()
        self.assertTrue(hub.log.error)
        self.assertFalse(hub.log.path.with_suffix('.closed').exists())
        self.assertEqual(hub.samples.get_nowait()[1]['speed_gnss'], 90)


class TroubleTests(unittest.TestCase):
    """Card trouble mid-recording: the recording goes on by itself in a new file once the card takes writes."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'logs'
        self.frame = next(_Decoder().feed(MOVING))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))

    @staticmethod
    def rows(path, suffix='.csv'):
        with path.with_suffix(suffix).open(newline='') as source:
            return list(csv.reader(source))[1:]

    def until(self, condition):
        deadline = time.monotonic() + 10
        while not condition() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(condition())

    def test_after_a_stall_the_queued_rows_are_kept_and_recording_goes_on_in_a_new_file(self):
        answering, fsync = threading.Event(), os.fsync
        with patch('dm_recording.os.fsync', lambda fd: (answering.wait(10), fsync(fd))):
            log = SessionLog(self.folder)
            log.hint = ('circuit', 'tsukuba-tc2000')
            log.start()
            log.append(self.frame)
            self.until(lambda: log.path is not None)  # The writer holds the first, waiting on the card.
            for _ in range(log._pending.maxsize + 10):  # A minute of samples and more, the card silent.
                log.append(self.frame)
            self.assertEqual((log.error, log.trouble, log.enabled), (True, 'stalled', True))
            first = log.path
            answering.set()
            self.until(lambda: log.resumes == 1)
            self.assertEqual((log.error, log.trouble), (False, None))
            for _ in range(3):
                log.append(self.frame)
            log.close()
        self.assertTrue(first.with_suffix('.closed').exists())  # Every queued row in, closed as a stop would.
        self.assertEqual(len(self.rows(first)), log._pending.maxsize)
        self.assertNotEqual(log.path, first)
        self.assertTrue(log.path.with_suffix('.closed').exists())
        self.assertEqual(len(self.rows(log.path)), 3)
        self.assertEqual([row[1:] for row in self.rows(log.path, '.mode.csv')], [['circuit', 'tsukuba-tc2000']])
        self.assertIn('Recording resumed in a new file\n', self.out.getvalue())

    def test_after_a_write_failure_recording_goes_on_in_a_new_file_once_the_card_takes_writes(self):
        failing, fsync = [True], os.fsync

        def flaky(fd):
            if failing[0]:
                raise OSError(5, 'Input/output error')
            fsync(fd)

        with patch('dm_recording.os.fsync', flaky), patch('dm_recording.RESUME_S', .05):
            log = SessionLog(self.folder)
            log.start()
            log.append(self.frame)
            self.until(lambda: log.trouble == 'failed')
            first = log.path
            self.assertTrue(log.error and log.enabled)
            log.append(self.frame)  # Dropped: nowhere to write it.
            time.sleep(.3)  # Checked again and again: still failing.
            self.assertEqual(log.resumes, 0)
            failing[0] = False
            self.until(lambda: log.resumes == 1)
            for _ in range(2):
                log.append(self.frame)
            log.close()
        self.assertFalse(first.with_suffix('.closed').exists())  # Left for recovery to close.
        self.assertNotEqual(log.path, first)
        self.assertEqual(len(self.rows(log.path)), 2)
        self.assertTrue(log.path.with_suffix('.closed').exists())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir() if p.name.startswith('.')), [])

    def test_a_mode_change_while_the_card_fails_is_noted_in_the_file_that_follows(self):
        failing, fsync = [True], os.fsync

        def flaky(fd):
            if failing[0]:
                raise OSError(5, 'Input/output error')
            fsync(fd)

        obd = {'obd_connected': True, 'rpm': 900.0, 'obd_multi': True}
        with patch('dm_recording.os.fsync', flaky), patch('dm_recording.RESUME_S', .05):
            log = SessionLog(self.folder)
            log.hint = ('street', '')
            log.start()
            log.append(self.frame)
            self.until(lambda: log.trouble == 'failed')
            log.hint = ('circuit', 'tsukuba-tc2000')  # Chosen during the outage...
            log.append(self.frame)
            obd['obd_multi'] = False
            log.append(obd, 'rpm')  # ...and OBD falls back to one PID: both rows dropped.
            failing[0] = False
            self.until(lambda: log.resumes == 1)
            log.append(self.frame)
            log.append(obd, 'rpm')
            log.close()
        self.assertEqual([row[1:] for row in self.rows(log.path, '.mode.csv')][-1], ['circuit', 'tsukuba-tc2000'])
        self.assertEqual([row[1] for row in self.rows(log.path, '.obdmode.csv')][-1], 'single')

    def test_a_full_card_gets_no_new_file_until_it_has_room(self):
        free = [0]
        real = os.fstatvfs

        def room(fd):
            stats = real(fd)
            return type('S', (), {'f_bavail': free[0], 'f_frsize': stats.f_frsize})

        with patch('dm_recording.os.fstatvfs', room), patch('dm_recording.RESUME_S', .05):
            log = SessionLog(self.folder)
            log.start()
            log.append(self.frame)
            self.until(lambda: log.trouble == 'full')
            time.sleep(.3)
            self.assertFalse(self.folder.exists() and any(self.folder.glob('*.csv')))
            free[0] = 10**9
            self.until(lambda: log.resumes == 1)
            log.append(self.frame)
            log.close()
        path, = self.folder.glob('*.csv')
        self.assertEqual(len(self.rows(path)), 1)


class LongRunTests(unittest.TestCase):
    """A run longer than the Web takes in one recording goes on in a new file, never one too long to send."""

    def test_a_run_is_split_before_the_webs_value_limit_and_every_part_can_be_sent(self):
        from dm_web_v2 import TooLong, prepare_v2

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        frame = next(_Decoder().feed(MOVING))
        limit = 15 * 20 + 10  # 20 GPS rows with location, 10 OBD readings: as the Web counts them.
        log = SessionLog(folder, max_values=limit)
        log.hint = ('circuit', 'tsukuba-tc2000')
        log.start()
        for i in range(70):
            log.append(dict(frame, itow_ms=frame['itow_ms'] + 40 * i, utc=frame['utc'] + timedelta(milliseconds=40 * i)))
            log.append({'obd_connected': True, 'rpm': 3000.0 + i, 'obd_multi': True}, 'rpm')
        log.close()
        parts = sorted(folder.glob('*.closed'))
        self.assertGreater(len(parts), 2)
        rows = 0
        for closed in parts:
            path = closed.with_suffix('.csv')
            prepared = prepare_v2(folder, path, True, True, threading.Event(), max_values=limit)  # Never TooLong.
            rows += prepared.rows
            with path.with_suffix('.mode.csv').open(newline='') as source:
                self.assertEqual(list(csv.reader(source))[1][1:], ['circuit', 'tsukuba-tc2000'])  # Same mode.
            with path.with_suffix('.obdmode.csv').open(newline='') as source:
                self.assertEqual(list(csv.reader(source))[1][1:], ['multi'])
        self.assertEqual(rows, 70)  # Nothing lost at a split.
        full = max((closed.with_suffix('.csv') for closed in parts), key=lambda path: path.stat().st_size)
        with self.assertRaises(TooLong):  # Filled up to the limit, not split early.
            prepare_v2(folder, full, True, True, threading.Event(), max_values=limit - 15)


class CommitTests(unittest.TestCase):
    """When the writer makes the card commit its files (fsync). A power cut loses what came after."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'logs'
        self.frame = next(_Decoder().feed(MOVING))

    def drive(self, seconds, results=(), battery=80, pause=(0, 0)):
        """GPS at 25 Hz and OBD at 5 Hz, none during `pause` (start, end), through the real writer on
        an exact clock that the queue advances as it would: to each item's arrival, or by a timeout
        that runs out first. `results` are (t, suffix) laps or drag runs. Returns the commit times."""
        def sample(t, data, measured=None):
            return t, (1.8e9 + float(t), data, measured)

        gps = [sample(F(i, 25), dict(self.frame, utc=self.frame['utc'] + timedelta(seconds=i / 25)))
               for i in range(seconds * 25)]
        obd = [sample(F(i, 5), {'rpm': 2000}, 'rpm') for i in range(seconds * 5)]
        done = [(t, (None, (suffix, None, ('2026-12-24T00:00:00.000000Z', 'auto', 1.0, 2.0, 3.0)) if suffix == ZERO
                     else (suffix, ('lap', 'time_s'), [(1, 83.2)]), None)) for t, suffix in results]
        feed = deque(sorted((e for e in gps + obd + done if not pause[0] <= e[0] < pause[1]), key=lambda e: e[0]))
        now, commits = [F(0)], []

        def arrive(timeout=None):
            if not feed:
                return None  # Stop.
            if timeout is not None and feed[0][0] > now[0] + timeout:
                now[0] += timeout
                raise Empty
            now[0], item = feed.popleft()
            return item

        log = SessionLog(self.folder)
        log._has_samples = True
        log._pending.get = arrive
        with patch('dm_recording.monotonic', lambda: now[0]), \
                patch('dm_recording.os.fsync', side_effect=lambda fd: commits.append(now[0])), \
                patch('dm_power.handheld_battery', return_value=(battery, False)):
            log._write()
        self.assertFalse(log.error)
        return sorted(set(commits)), log

    def test_a_steady_drive_commits_every_five_seconds(self):
        commits, _ = self.drive(30)
        self.assertEqual(commits, [0, 5, 10, 15, 20, 25, F(749, 25)])  # The last one is the stop.

    def test_a_pause_in_the_data_commits_on_time_once_not_again_at_the_next_sample(self):
        commits, _ = self.drive(10, pause=(F(499, 100), F(52, 10)))
        self.assertEqual(commits, [0, 5, F(249, 25)])

    def test_a_lap_or_drag_result_is_committed_at_once(self):
        for suffix in ('.laps.csv', '.drag.csv'):
            with self.subTest(suffix):
                commits, log = self.drive(10, results=[(F(73, 10), suffix)])
                self.assertIn(F(73, 10), commits)
                self.assertTrue(log.path.with_suffix(suffix).exists())

    def test_a_change_of_the_g_zero_waits_for_the_next_commit(self):
        commits, log = self.drive(10, results=[(F(73, 10), ZERO), (F(74, 10), ZERO)])
        self.assertEqual(commits, [0, 5, F(249, 25)])  # As without it: no card write of its own.
        self.assertEqual(len(log.path.with_suffix(ZERO).read_text().splitlines()), 3)

    def test_near_an_empty_battery_commits_every_second(self):
        commits, _ = self.drive(5, battery=5)
        self.assertEqual(commits, [0, 1, 2, 3, 4, F(124, 25)])
        for level in (6, None):
            with self.subTest(level):
                self.assertEqual(self.drive(5, battery=level)[0], [0, F(124, 25)])


class ZeroNoteTests(unittest.TestCase):
    """The G zero beside the run (`.gzero.csv`): a row for each change, and never the recording's trouble."""

    ZERO, OTHER = ('auto', 1.2, -.4, 0.0), ('manual', 1.2, -.4, 30.5)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / 'logs'
        self.frame = next(_Decoder().feed(MOVING))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))

    @staticmethod
    def rows(path, suffix='.gzero.csv'):
        with path.with_suffix(suffix).open(newline='') as source:
            return list(csv.reader(source))

    def record(self, zeros, folder=None, **options):
        """One run: a GPS and an OBD sample under each zero in turn."""
        log = SessionLog(folder or self.folder, **options)
        log.hint = ('street', '')
        log.start()
        for i, zero in enumerate(zeros):
            log.zero = zero
            log.append(dict(self.frame, itow_ms=1000 + 40 * i, utc=self.frame['utc'] + timedelta(milliseconds=40 * i)))
            log.append({'obd_connected': True, 'rpm': 900.0 + i, 'obd_multi': True}, 'rpm')
        log.close()
        return log

    def test_a_row_for_each_change_at_the_time_of_the_sample_it_came_with(self):
        log = self.record([self.ZERO, self.ZERO, self.OTHER, self.OTHER, None, None, self.ZERO])
        header, *rows = self.rows(log.path)
        self.assertEqual(header, ['received_utc', 'zero', 'pitch_deg', 'roll_deg', 'heading_deg'])
        self.assertEqual([row[1:] for row in rows], [['auto', '1.2', '-0.4', '0.0'], ['manual', '1.2', '-0.4', '30.5'],
                                                     ['', '', '', ''], ['auto', '1.2', '-0.4', '0.0']])
        gps = [row[0] for row in self.rows(log.path, '.csv')[1:]]
        self.assertEqual([row[0] for row in rows], [gps[0], gps[2], gps[4], gps[6]])
        self.assertEqual(log.path.with_suffix('.gzero.csv').stat().st_mode & 0o777, 0o600)

    def test_without_a_zero_there_is_no_file(self):
        log = self.record([None, None])
        self.assertFalse(log.path.with_suffix('.gzero.csv').exists())

    def test_every_other_file_is_the_same_byte_for_byte(self):
        files = {}
        for name, zeros in (('with', [self.ZERO, self.OTHER, None]), ('without', [None] * 3)):
            folder = self.folder.parent / name
            with patch('dm_recording.time', return_value=1.8e9), patch('dm_recording._elapsed', side_effect=range(99)):
                self.record(zeros, folder)
            files[name] = {p.name.split('.', 1)[1]: p.read_bytes() for p in folder.iterdir()
                           if p.suffix != '.closed'}
        zero = files['with'].pop('gzero.csv')
        self.assertTrue(zero)
        self.assertEqual(files['with'], files['without'])

    def test_its_write_failing_costs_the_recording_nothing(self):
        real = {name: getattr(os, name) for name in ('open', 'write', 'fsync')}
        aside = set()

        def opened(name, *args, **kwargs):
            if failing == 'open' and str(name).endswith('.gzero.csv'):
                raise OSError(28, 'No space left on device')
            fd = real['open'](name, *args, **kwargs)
            (aside.add if str(name).endswith('.gzero.csv') else aside.discard)(fd)
            return fd

        def wrote(fd, data):
            if failing == 'write' and fd in aside:
                real['write'](fd, data[:9])
                raise OSError(5, 'Input/output error')
            return real['write'](fd, data[:9] if failing == 'short' and fd in aside else data)

        def synced(fd):
            if failing == 'fsync' and fd in aside:
                raise OSError(5, 'Input/output error')
            return real['fsync'](fd)

        with patch('dm_recording.os.open', opened), patch('dm_recording.os.write', wrote), \
                patch('dm_recording.os.fsync', synced):
            for failing in ('open', 'write', 'short', 'fsync'):
                with self.subTest(failing):
                    aside.clear()
                    log = self.record([self.ZERO, self.OTHER])
                    self.assertEqual((log.error, log.trouble, log.resumes), (False, None, 0))
                    self.assertEqual(len(self.rows(log.path, '.csv')), 3)
                    self.assertEqual(len(self.rows(log.path, '.obd.csv')), 3)
                    self.assertTrue(log.path.with_suffix('.closed').exists())
                    self.assertFalse(log.path.with_suffix('.gzero.csv').exists())  # No torn piece either.
                    self.assertIn('G zero not noted: OSError\n', self.out.getvalue())
                    self.assertNotIn('Recording stopped', self.out.getvalue())

    def test_a_card_that_is_behind_gets_the_samples_first(self):
        answering, fsync = threading.Event(), os.fsync
        with patch('dm_recording.os.fsync', lambda fd: (answering.wait(10), fsync(fd))):
            log = SessionLog(self.folder)
            log.start()
            log.append(self.frame)
            while log.path is None:
                time.sleep(.01)
            for _ in range(log._pending.maxsize - log._pending.qsize() - 1):
                log.append(self.frame)
            queued = log._pending.qsize()
            log.zero = self.ZERO
            log.append(self.frame)  # The last free place is a sample's.
            self.assertEqual((log._pending.qsize(), log.error), (queued + 1, False))
            answering.set()
            while log._pending.qsize() > 100:
                time.sleep(.01)
            log.append(self.frame)  # Noted now, with the first sample that finds room.
            log.close()
        self.assertFalse(log.error)
        self.assertEqual([row[1:] for row in self.rows(log.path)[1:]], [['auto', '1.2', '-0.4', '0.0']])

    def test_a_run_going_on_in_a_new_file_starts_it_with_the_zero_in_use(self):
        log = self.record([self.ZERO] * 4 + [self.OTHER] * 4, max_values=2 * 16)
        runs = sorted(self.folder.glob('*.closed'))
        self.assertGreater(len(runs), 2)
        for closed in runs:
            first = self.rows(closed)[1]
            self.assertEqual(first[0], self.rows(closed, '.csv')[1][0])
            self.assertIn(first[1], ('auto', 'manual'))
        self.assertEqual(self.rows(log.path)[-1][1:], ['manual', '1.2', '-0.4', '30.5'])

    def test_it_is_part_of_its_run_and_never_a_run(self):
        from dm_sessions import count_runs, received_runs, unsent

        log = self.record([self.ZERO])
        aside = log.path.with_suffix('.gzero.csv')
        stray = self.folder / 'racebox-20260101-000000-abcd1234.gzero.csv'  # Its run was deleted by 0.7.11.
        stray.write_bytes(aside.read_bytes())
        self.assertEqual(count_runs(self.folder), (1, log.path.stem))
        self.assertEqual(unsent(self.folder), [log.path])
        self.assertEqual(received_runs(self.folder), [])
        browser = SessionBrowser(self.folder)
        browser.open(None)
        session, = browser.entries
        self.assertEqual((session.path, session.parts['gzero.csv'], session.laps), (log.path, aside, []))
        self.assertEqual(session.size, sum(p.stat().st_size for p in self.folder.glob(log.path.stem + '.*')))
        with patch('dm_sessions.monotonic', side_effect=[0, 1]):
            for button in ('X', 'Y'):
                browser.act(button, None)
        self.assertEqual(list(self.folder.iterdir()), [stray])  # Deleted with the run, all of it.

