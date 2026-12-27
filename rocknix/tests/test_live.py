# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import asyncio
from contextlib import redirect_stdout
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import dm_live
from dm_live import GPS_EMPTY, OBD_EMPTY, SensorHub, device_list
from dm_model import GearSetup, GearEstimator, Telemetry, load_courses
from dm_timing import project_pass


class LiveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hub = SensorHub(Path(directory.name))
        self.tm = Telemetry()
        self.est = GearEstimator(GearSetup())

    def sample(self, when, **values):
        self.hub.samples.put((when, values, None))
        self.hub.apply(self.tm, self.est, when, lambda _: None)

    def test_no_fix_reverts_to_obd_and_no_stale_gear_after_disconnect(self):
        self.sample(10, obd_connected=True, speed_obd=76, rpm=3000)
        self.sample(10.2, racebox_connected=True, speed_gnss=75.4, fix='3D')
        self.assertEqual((self.tm.gear, self.tm.speed_source), (4, 'GNSS'))
        self.sample(10.3, racebox_connected=True, fix='NO FIX', speed_gnss=None)
        self.assertEqual((self.tm.speed, self.tm.speed_source), (76, 'OBD'))
        self.hub.apply(self.tm, self.est, 13, lambda _: None)
        self.assertIsNone(self.tm.speed)
        self.assertIsNone(self.tm.rpm)
        self.assertIsNone(self.est.ratio)
        self.assertEqual(self.tm.gear, 0)
        self.assertFalse(self.tm.g_trail)
        self.assertFalse(self.tm.racebox_connected or self.tm.obd_connected)

    def test_each_fix_processed_once_and_timeout_invalidates_timing(self):
        ticks = []
        for i in range(3):
            self.hub.samples.put((i/25, dict(racebox_connected=True, fix='3D', lat=35, lon=139, lat_g=.3, lon_g=.4), None))
        for now in (.1, .2, 2, 3):
            self.hub.apply(self.tm, self.est, now, lambda t: ticks.append((t, self.tm.fix)))
        self.assertEqual(ticks, [(0, '3D'), (.04, '3D'), (.08, '3D'), (2, 'NO FIX')])
        self.assertEqual(self.tm.peak_total, .5)
        self.assertIsNone(self.tm.total_g)
        self.assertFalse(self.tm.g_trail)

    def test_ble_batch_uses_receiver_intervals_for_timing(self):
        ticks = []
        for hz in (None, 25, 25):
            self.hub.samples.put((1, dict(racebox_connected=True, fix='3D', rate_hz=hz), None))
        self.hub.apply(self.tm, self.est, 1.1, ticks.append)
        self.assertEqual(ticks, [1, 1.04, 1.08])

    def test_discovery_rejects_unrelated_devices_and_commands(self):
        rows = device_list('Device 11:22:33:AA:BB:CC OBDLink MX+\nDevice 00:11:22:33:44:55 CIDOO\nDevice 11:22:33:44:55:66 RaceBox Micro 1234\nDevice $BAD OBDLink MX+')
        self.assertEqual(rows, [('obd', '11:22:33:AA:BB:CC'), ('racebox', '11:22:33:44:55:66')])

    def test_rejected_pairing_preserves_racebox_and_allows_retry(self):
        mx = ('obd', '11:22:33:AA:BB:CC')
        self.hub.addresses['racebox'] = '00:11:22:33:44:55'
        self.hub.found = [mx]
        with patch('dm_live._call', return_value=''), patch(
                'dm_live._pair_mx', side_effect=ConnectionError('org.bluez.Error.AuthenticationRejected')):
            self.hub._discover(mx)
        self.hub.apply(self.tm, self.est, 1, lambda _: None)
        self.assertEqual(self.hub.addresses, {'racebox': '00:11:22:33:44:55'})
        self.assertIn('拒否', self.hub.message)
        self.assertEqual(self.hub.found, [mx])
        self.hub.act('B')
        self.assertFalse(self.hub.found)

    def test_pair_timeout_does_not_save_unconfirmed_device(self):
        mx = ('obd', '11:22:33:AA:BB:CC')
        with patch('dm_live._call', return_value=''), patch('dm_live._pair_mx', side_effect=TimeoutError):
            self.hub._discover(mx)
        self.hub.apply(self.tm, self.est, 1, lambda _: None)
        self.assertIn('タイムアウト', self.hub.message)
        self.assertFalse(self.hub.addresses)
        self.assertFalse(self.hub.file.exists())

    def test_existing_bond_needs_no_new_button_press(self):
        mx = ('obd', '11:22:33:AA:BB:CC')
        with patch('dm_live._call', return_value=f'Device {mx[1]} OBDLink MX+'), patch.object(self.hub, '_connect'):
            self.hub._discover(mx)
            self.hub.apply(self.tm, self.est, 1, lambda _: None)
        reopened = SensorHub(self.hub.file.parent)
        self.assertEqual(reopened.addresses, {'obd': mx[1]})

    def test_receiver_states_have_stable_names(self):
        self.hub.addresses['obd'] = '00:11:22:33:44:55'
        self.assertEqual(self.hub.link, {'obd': 'unregistered', 'racebox': 'unregistered'})
        with patch.object(dm_live.threading, 'Thread'):
            self.hub._connect('obd', '00:11:22:33:44:55')
        self.assertEqual(self.hub.link['obd'], 'connecting')
        self.sample(1, obd_connected=True, rpm=900)
        self.assertEqual(self.hub.link['obd'], 'connected')
        self.hub.apply(self.tm, self.est, 3, lambda _: None)  # Silent for longer than 1.5 s.
        self.assertEqual(self.hub.link['obd'], 'reconnecting')
        self.sample(4, **OBD_EMPTY)
        self.assertEqual(self.hub.link['obd'], 'reconnecting')
        self.hub._forget('obd')
        self.assertEqual(self.hub.link['obd'], 'unregistered')

    def test_link_changes_go_to_the_log_with_why_and_how_long_it_was_down(self):
        # app.log (KISEKI.sh stamps each line): what happened to a receiver on the road, afterwards.
        hub, out = self.hub, io.StringIO()
        hub.addresses['racebox'] = 'AA:BB:CC:DD:EE:01'
        with redirect_stdout(out):
            with patch.object(dm_live.threading, 'Thread'), patch('dm_live.monotonic', return_value=0):
                hub._connect('racebox', 'AA:BB:CC:DD:EE:01')
            self.sample(2.5, racebox_connected=True, fix='3D')
            self.sample(3, racebox_connected=True, fix='3D')
            hub.apply(self.tm, self.est, 5, lambda _: None)  # Silent: the stream went stale.
            hub.apply(self.tm, self.est, 6, lambda _: None)
            self.sample(9, racebox_connected=True, fix='3D')
            self.sample(10, **GPS_EMPTY)  # The worker saw it go.
        self.assertEqual(out.getvalue().splitlines(), [
            'RaceBox link: connecting', 'RaceBox link: connected after 2.5 s',
            'RaceBox link: lost (no data for 2.0 s)', 'RaceBox link: connected after 4.0 s',
            'RaceBox link: lost (disconnected)'])

    def test_a_repeated_error_is_summed_up_when_the_link_comes_back(self):
        hub, out = self.hub, io.StringIO()
        hub.addresses['obd'] = '00:11:22:33:44:55'
        clock = iter([0, 5, 10, 15])
        hub._repeats = dm_live._Repeats(clock=lambda: next(clock), wall=lambda: 0)
        with redirect_stdout(out):
            with patch.object(dm_live.threading, 'Thread'), patch('dm_live.monotonic', return_value=0):
                hub._connect('obd', '00:11:22:33:44:55')
            for _ in range(4):
                hub._repeats.say('obd', 'OBDLink: ConnectionError')
            self.sample(20, obd_connected=True, rpm=900)
        self.assertEqual(out.getvalue().splitlines(), [
            'OBDLink link: connecting', 'OBDLink: ConnectionError',
            f'OBDLink: ConnectionError repeated 3 more times since {dm_live._clock_time(0)}',
            'OBDLink link: connected after 20.0 s'])

    def test_a_link_that_never_came_up_is_logged_as_a_failed_connect(self):
        hub, out = self.hub, io.StringIO()
        hub.addresses['obd'] = '00:11:22:33:44:55'
        with redirect_stdout(out):
            with patch.object(dm_live.threading, 'Thread'), patch('dm_live.monotonic', return_value=0):
                hub._connect('obd', '00:11:22:33:44:55')
            self.sample(9, **OBD_EMPTY)  # The worker gave up on this attempt (the MX+ switched off).
            self.sample(20, obd_connected=True, rpm=900)
            self.sample(30, **OBD_EMPTY)
        self.assertEqual(out.getvalue().splitlines(), [
            'OBDLink link: connecting', 'OBDLink link: connect failed (after 9.0 s)',
            'OBDLink link: connected after 11.0 s', 'OBDLink link: lost (disconnected)'])

    def test_wifi_state_changes_go_to_the_log_read_every_5_s(self):
        state = Path(self.hub.file.parent) / 'operstate'
        out = io.StringIO()
        with patch('dm_live.WIFI', state), redirect_stdout(out):
            for at, value in ((0, 'up'), (1, 'down'), (5, 'down'), (9, 'up'), (10, 'up'), (15, None)):
                if value is None:
                    state.unlink()
                else:
                    state.write_text(value + '\n')
                self.hub.apply(self.tm, self.est, at, lambda _: None)
        self.assertEqual(out.getvalue().splitlines(), ['Wi-Fi: up', 'Wi-Fi: down', 'Wi-Fi: up', 'Wi-Fi: unknown'])

    def test_pass_is_not_a_closed_loop(self):
        for course in load_courses():
            if course.kind == 'touge':
                self.assertGreater(course.length_m, 1000)
                end = 0 if course.latlon[-1] == course.latlon[0] else course.length_m  # Jingu Gaien is a loop.
                self.assertAlmostEqual(project_pass(course, *course.latlon[-1]), end, places=3)
                self.assertIsNone(project_pass(course, 35, 139))
                self.assertAlmostEqual(course.point_at(course.length_m)[0], course.xy[-1][0])


class _Stop:
    """A worker's stop event that records each wait and is set after `after` of them."""

    def __init__(self, after):
        self.after, self.waits, self.flag = after, [], False

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True

    def wait(self, seconds):
        self.waits.append(seconds)
        self.flag = len(self.waits) >= self.after
        return self.flag


class WorkerTests(unittest.TestCase):
    """A receiver's worker outlives any error: logged by type, tried again later and later, shown as reconnecting."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hub = SensorHub(Path(directory.name))
        self.tm, self.est = Telemetry(), GearEstimator(GearSetup())

    def run_worker(self, kind, stop):
        out = io.StringIO()
        self.hub.addresses[kind] = '00:11:22:33:44:55'
        with redirect_stdout(out):
            self.hub._run(kind, '00:11:22:33:44:55', stop)  # Returns once stopped, never on an error.
        self.hub.apply(self.tm, self.est, 1, lambda _: None)
        return out.getvalue().splitlines()

    def test_an_unexpected_obd_error_is_retried_later_each_time(self):
        def session(address, emit, stop, multi, note=None, off=None, past=None):
            emit(dict(OBD_EMPTY, obd_connected=True, rpm=900))
            raise ValueError('secret reply')

        stop = _Stop(after=6)
        with patch.object(dm_live, '_obd_session', session):
            lines = self.run_worker('obd', stop)
        self.assertEqual(stop.waits, [5, 10, 20, 40, 60, 60])
        self.assertEqual(lines[0], 'OBDLink: unexpected ValueError, again in 5 s')
        self.assertNotIn('secret', '\n'.join(lines))
        self.assertEqual((self.hub.state['obd'], self.hub.link['obd']), ('再接続待ち', 'reconnecting'))
        self.assertFalse(self.tm.obd_connected)

    def test_an_expected_obd_failure_keeps_the_short_wait(self):
        def session(address, emit, stop, multi, note=None, off=None, past=None):
            raise ConnectionError('RFCOMM in use')

        stop = _Stop(after=3)
        with patch.object(dm_live, '_obd_session', session):
            lines = self.run_worker('obd', stop)
        self.assertEqual(stop.waits, [5, 5, 5])
        self.assertEqual(lines[0], 'OBDLink: ConnectionError')

    @staticmethod
    def ble_modules():
        """Stand-ins for bleak's and dbus-fast's error modules (not installed for tests)."""
        errors = {'bleak': types.ModuleType('bleak'), 'bleak.exc': types.ModuleType('bleak.exc'),
                  'dbus_fast': types.ModuleType('dbus_fast'), 'dbus_fast.errors': types.ModuleType('dbus_fast.errors')}
        errors['bleak.exc'].BleakError = type('BleakError', (Exception,), {})
        errors['dbus_fast.errors'].DBusError = type('DBusError', (Exception,), {})
        return errors

    def test_a_cancelled_ble_connection_outside_a_stop_is_a_receiver_error(self):
        # bleak can end a connection attempt with asyncio.CancelledError (a BaseException) on its own.
        async def receive(address, received):
            raise asyncio.CancelledError

        stop = _Stop(after=2)
        with patch.dict(sys.modules, self.ble_modules()), patch('dm_racebox.receive', receive):
            lines = self.run_worker('racebox', stop)
        self.assertEqual(stop.waits, [5, 10])
        self.assertEqual(lines[0], 'RaceBox: unexpected CancelledError, again in 5 s')
        self.assertRegex(lines[1], r'^RaceBox: unexpected CancelledError repeated 1 more time since \d\d:\d\d:\d\d$')

    def test_stopping_mid_connection_ends_the_worker_quietly(self):
        stop = _Stop(after=99)

        async def receive(address, received):
            stop.set()  # The app is closing while bleak connects.
            await asyncio.sleep(10)

        with patch.dict(sys.modules, self.ble_modules()), patch('dm_racebox.receive', receive):
            self.assertEqual(self.run_worker('racebox', stop), [])

    def test_a_sensor_left_off_logs_its_error_once_then_a_summary_every_30_min(self):
        # Parked with the MX+ off: a failed attempt every 5 s once filled the 1 MiB app.log in two days.
        def session(address, emit, stop, multi, note=None, off=None, past=None):
            raise ConnectionError('Host is down')

        clock = iter(range(0, 100_000, 5))
        self.hub._repeats = dm_live._Repeats(clock=lambda: next(clock), wall=lambda: 0)
        stop = _Stop(after=400)  # 400 attempts, 5 s apart: 33 minutes.
        with patch.object(dm_live, '_obd_session', session):
            lines = self.run_worker('obd', stop)
        since = dm_live._clock_time(0)
        self.assertEqual(lines, ['OBDLink: ConnectionError',
                                 f'OBDLink: ConnectionError repeated 360 more times since {since}',
                                 f'OBDLink: ConnectionError repeated 39 more times since {since}'])  # At the stop.

    def test_a_new_error_ends_the_repeats_of_the_last_one(self):
        out = io.StringIO()
        clock = iter(range(0, 100, 5))
        repeats = dm_live._Repeats(clock=lambda: next(clock), wall=lambda: 0)
        with redirect_stdout(out):
            for line in ['RaceBox: unexpected EOFError, again in 5 s', 'RaceBox: unexpected EOFError, again in 10 s',
                         'RaceBox: BleakError', 'RaceBox: BleakError', 'RaceBox: BleakError']:
                repeats.say('racebox', line)
            repeats.done('racebox')
            repeats.done('racebox')
        since = dm_live._clock_time(0)
        self.assertEqual(out.getvalue().splitlines(), [
            'RaceBox: unexpected EOFError, again in 5 s',
            f'RaceBox: unexpected EOFError repeated 1 more time since {since}',
            'RaceBox: BleakError', f'RaceBox: BleakError repeated 2 more times since {since}'])

    def test_stopped_mid_connection_its_repeats_are_written_and_forgotten(self):
        # Quitting with the RaceBox absent kept the count; registered again, its error went unsaid.
        errors = self.ble_modules()
        stop, attempts = _Stop(after=99), []

        async def receive(address, received):
            attempts.append(1)
            if len(attempts) < 3:
                received(dict(GPS_EMPTY))  # Streamed a moment: tried again at once, not after 3 s.
                raise errors['bleak.exc'].BleakError('lost')
            stop.set()  # The app quits (or the receiver is forgotten) while bleak connects.
            await asyncio.sleep(10)

        self.hub._repeats = dm_live._Repeats(clock=lambda: 0, wall=lambda: 0)
        with patch.dict(sys.modules, errors), patch('dm_racebox.receive', receive):
            lines = self.run_worker('racebox', stop)
        self.assertEqual(lines, ['RaceBox: BleakError',
                                 f'RaceBox: BleakError repeated 1 more time since {dm_live._clock_time(0)}'])
        out = io.StringIO()
        with redirect_stdout(out):
            self.hub._repeats.say('racebox', 'RaceBox: BleakError')  # Registered again: said afresh.
        self.assertEqual(out.getvalue(), 'RaceBox: BleakError\n')

    def test_a_ble_loop_that_dies_is_started_again(self):
        # dbus-fast raises EOFError when the system bus drops; bleak does not catch it.
        errors = self.ble_modules()

        async def receive(address, received):
            received(dict(GPS_EMPTY, racebox_connected=True, fix='3D'))
            raise EOFError

        stop = _Stop(after=2)
        with patch.dict(sys.modules, errors), patch('dm_racebox.receive', receive):
            lines = self.run_worker('racebox', stop)
        self.assertEqual(stop.waits, [5, 10])
        self.assertEqual(lines[0], 'RaceBox: unexpected EOFError, again in 5 s')
        self.assertRegex(lines[1], r'^RaceBox: unexpected EOFError repeated 1 more time since \d\d:\d\d:\d\d$')
        self.assertEqual((self.hub.state['racebox'], self.hub.link['racebox']), ('再接続待ち', 'reconnecting'))
        self.assertFalse(self.tm.racebox_connected)
