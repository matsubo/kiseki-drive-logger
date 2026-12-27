# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Synthetic, local-only tests for the acquisition service and its two clients."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import select
import selectors
import signal
import socket
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import types
import unittest

from glt import ipc, settings
from glt.core import Drive, _Reader, _Server, demo_samples
from glt.ipc import CoreError
from glt.recording import Sample, inspect_session, read_samples, recover


MS = 1_000_000
# A shared CI runner can be many times slower than a desktop: every wait on the core below is this
# many times what a desktop needs, so a timeout means the core stopped answering, not a busy runner.
SLOW = float(os.environ.get('KISEKI_TEST_SLOWDOWN', '5'))
IPC_S = 0.5 * SLOW  # The clients' own default is 0.5 s.


def status(runtime, *, timeout=IPC_S, **kwargs):
    return ipc.status(runtime, timeout=timeout, **kwargs)


def control(runtime, action, revision, *, timeout=IPC_S, **kwargs):
    return ipc.control(runtime, action, revision, timeout=timeout, **kwargs)


def speed(ms, gps=None, obd=None):
    return tuple(Sample(device, 1, ms + 1, ms * MS, ms * MS, 'speed_kmh', 'km/h', value)
                 for device, value in [('gps1', gps), ('obd1', obd)] if value is not None)


class StalledServerTests(unittest.TestCase):
    """The core held up past a client's 0.4 s (a slow write, a busy machine) still answers a complete
    request it has, rather than dropping that client as a slow peer."""

    def reply(self, sent=b'', waiting=False):
        ours, peer = socket.socketpair()
        self.addCleanup(peer.close)
        ours.setblocking(False)
        drive = types.SimpleNamespace(seq=7, snapshot=lambda public: {'version': ipc.VERSION, 'seq': 7})
        server = _Server(selectors.DefaultSelector(), drive)
        self.addCleanup(server.close)
        client = _Reader(False, 0, waiting=waiting)  # Its 0.4 s ran out while the core was held up.
        server.poll.register(ours, selectors.EVENT_READ, client)
        server.clients[ours] = client
        peer.sendall(sent)
        with redirect_stdout(io.StringIO()):
            server.run(lambda tick: server.stop())  # One tick.
        peer.settimeout(1)
        return peer.recv(4096)

    def test_a_client_waiting_for_the_next_tick_gets_it(self):
        self.assertEqual(json.loads(self.reply(waiting=True))['seq'], 7)

    def test_a_request_that_came_in_meanwhile_is_answered(self):
        self.assertEqual(json.loads(self.reply(b'{"version":1,"action":"status"}\n'))['seq'], 7)

    def test_a_slow_peer_is_still_dropped(self):
        self.assertEqual(self.reply(b'{'), b'')


class CoreTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        self.runtime, self.root = base / 'run', base / 'logs'
        self.runtime.mkdir(mode=0o700)
        self.root.mkdir(mode=0o700)

    def drive(self, **kwargs):
        d = Drive(self.root, **kwargs)
        self.addCleanup(d.close)
        return d

    def command(self, d, action, **extra):
        return d.control(action, d.snapshot()['revision'], **extra)

    def test_stationary_proof_is_continuous_and_first_setup_is_not_a_resume_bypass(self):
        d = self.drive()
        d.advance(0, ())
        self.assertFalse(d.snapshot()['setup_allowed'])
        self.assertTrue(self.command(d, 'confirm-parked', confirm=True)['setup_allowed'])
        self.command(d, 'stop', confirm=True)
        with self.assertRaisesRegex(CoreError, 'not_parked'):
            self.command(d, 'resume')
        d.advance(100 * MS, speed(100, 0, 5))
        self.assertEqual(d.snapshot()['motion'], 'moving')
        d.advance(400 * MS, ())
        self.assertTrue(d.snapshot()['stale'])
        self.assertFalse(d.snapshot()['setup_allowed'])
        with self.assertRaisesRegex(CoreError, 'not_parked'):
            self.command(d, 'confirm-parked', confirm=True)
        for ms in range(500, 3500, 100):
            d.advance(ms * MS, speed(ms, 4.99))
        self.assertFalse(d.snapshot()['parked'])
        d.advance(3500 * MS, speed(3500, 4.99))
        self.assertTrue(d.snapshot()['parked'])
        d.advance(4000 * MS, speed(4000, 0))  # gap with no intervening timer tick
        self.assertFalse(d.snapshot()['parked'])
        d.advance(4100 * MS, speed(4100, 5, 0))
        self.assertEqual(d.snapshot()['motion'], 'moving')
        d.advance(4500 * MS, speed(4500, obd=32))
        self.assertEqual(d.snapshot()['values']['speed_kmh'], 32)
        self.assertIsNone(d.snapshot()['values']['gps_kmh'])

    def test_initial_missing_frames_make_no_db_then_record_first_valid_sample(self):
        d = self.drive()
        missing = Sample('gps1', 1, 1, 0, 0, 'speed_kmh', 'km/h', 90, 'no_fix')
        d.advance(0, (missing,))
        d.advance(10 * MS, speed(10, -1))
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertIsNone(d.snapshot()['values']['speed_kmh'])
        d.advance(40 * MS, speed(40, 34))
        snap = d.snapshot()
        self.assertTrue(snap['recording'])
        d.close()
        path = self.root / (snap['session_id'] + '.sqlite3')
        self.assertEqual([(s.seq, s.value) for s in read_samples(path)], [(41, 34)])
        self.assertEqual(inspect_session(path)['state'], 'closed')

    def test_same_ingress_yields_observable_rates_and_off_never_persists_gps(self):
        for mode, override, selected in [('STREET', None, 1), ('TOUGE', None, 10), ('CIRCUIT', None, 25),
                                          ('STREET', 5, 5), ('STREET', 'MAX', 25), ('TOUGE', 'OFF', 0)]:
            with self.subTest(mode=mode, override=override):
                d = self.drive(mode=mode, gps_hz=override)
                for tick in range(25):
                    d.advance(tick * 40 * MS, demo_samples(tick, 0, d.config))
                view = d.snapshot()
                self.assertEqual((view['gps_received'], view['gps_selected']), (25, selected))
                self.assertEqual(view['values']['gps_kmh'], 0)
                d.close()
                path = self.root / (view['session_id'] + '.sqlite3')
                trace = [s for s in read_samples(path, include_missing=True) if s.device_id == 'gps1']
                self.assertEqual(len(trace), selected)
                self.assertEqual(inspect_session(path)['snapshot']['mode'], mode)

    def test_privacy_even_moving_masks_every_value_and_resumes_only_to_a_new_file(self):
        d = self.drive()
        d.advance(0, speed(0, 48, 48))
        before = d.snapshot()
        with self.assertRaisesRegex(CoreError, 'confirm'):
            self.command(d, 'privacy')
        private = self.command(d, 'privacy', confirm=True, request_id='tap')
        self.assertFalse(private['recording'])
        self.assertTrue(private['privacy'])
        self.assertTrue(all(v is None for v in private['values'].values()))
        d.advance(100 * MS, speed(100, 91))
        self.assertEqual(d.snapshot(public=True)['motion'], 'unknown')
        with self.assertRaisesRegex(CoreError, 'not_parked'):
            self.command(d, 'resume')
        for ms in range(200, 3300, 100):
            d.advance(ms * MS, speed(ms, 0, 0))
        self.assertTrue(d.snapshot()['parked'])
        self.assertFalse(d.snapshot(public=True)['parked'])
        resumed = self.command(d, 'resume')
        self.assertTrue(all(v is None for v in resumed['values'].values()))
        self.assertTrue(all(v is None for v in d.snapshot(public=True)['values'].values()))
        d.advance(3300 * MS, speed(3300, 2))
        after = d.snapshot()
        self.assertNotEqual(after['session_id'], before['session_id'])
        self.assertTrue(after['recording'])
        d.control('privacy', before['revision'], request_id='tap', confirm=True)
        self.assertFalse(d.snapshot()['privacy'])
        with self.assertRaisesRegex(CoreError, 'conflict'):
            d.control('stop', before['revision'], request_id='tap', confirm=True)
        with self.assertRaisesRegex(CoreError, 'conflict'):
            d.control('stop', before['revision'], confirm=True)
        d.close()
        self.assertEqual(sorted(s.value for p in self.root.glob('*.sqlite3') for s in read_samples(p)), [2, 48, 48])

    def test_parked_rate_change_requires_manual_stop_and_freezes_each_snapshot(self):
        d = self.drive()
        for ms in range(0, 3100, 100):
            d.advance(ms * MS, speed(ms, 0))
        first = d.snapshot()['session_id']
        with self.assertRaisesRegex(CoreError, 'not_stopped'):
            self.command(d, 'rate', gps_hz=10)
        stopped = self.command(d, 'stop', confirm=True)
        self.assertEqual(stopped['reason'], 'stopped')
        for invalid in (True, 0, '5', 7, 10.0):
            with self.assertRaisesRegex(CoreError, 'invalid'):
                self.command(d, 'rate', gps_hz=invalid)
        updated = self.command(d, 'rate', gps_hz=10)
        self.assertEqual(updated['gps_hz'], 10)
        self.command(d, 'resume')
        d.advance(3100 * MS, speed(3100, 10))
        second = d.snapshot()['session_id']
        self.command(d, 'stop', confirm=True)
        with self.assertRaisesRegex(CoreError, 'not_parked'):
            self.command(d, 'rate', gps_hz=25)
        self.assertNotEqual(first, second)
        snapshots = [inspect_session(self.root / (sid + '.sqlite3'))['snapshot'] for sid in (first, second)]
        self.assertEqual([s['preset'] for s in snapshots], ['ECO', 'SPORT'])
        self.assertEqual(snapshots[0]['setup_config']['shift'], 5600)

    def test_unavailable_speed_or_signal_gap_cannot_unlock_initial_setup(self):
        d = self.drive()
        d.advance(0, speed(0, 0))
        d.advance(260 * MS, ())
        self.assertFalse(d.snapshot()['can_confirm'])
        with self.assertRaisesRegex(CoreError, 'not_parked'):
            self.command(d, 'confirm-parked', confirm=True)
        self.assertFalse(d.snapshot()['setup_allowed'])

    def test_storage_failure_leaves_gear_and_other_channels_live_until_individually_stale(self):
        self.root.chmod(0o755)
        d = self.drive()
        for tick in range(200, 206):
            d.advance(tick * 40 * MS, demo_samples(tick, 0, d.config))
        view = d.snapshot()
        self.assertEqual(view['reason'], 'storage')
        self.assertEqual(view['values']['gear'], 2)
        self.assertEqual(view['values']['speed_kmh'], 31)
        self.assertEqual(view['shift_rpm'], 5600)
        d.advance(8500 * MS, (Sample('obd1', 1, 230, 8500 * MS, 8500 * MS, 'coolant_c', '°C', 89),))
        self.assertTrue(d.snapshot()['stale'])
        self.assertIsNone(d.snapshot()['values']['gear'])
        self.assertEqual(d.snapshot()['values']['coolant_c'], 89)
        self.assertFalse(any(self.root.iterdir()))

    def test_saved_gps_choice_overrides_mode_but_not_explicit_launch_choice(self):
        config = self.drive().config
        saved = config | {'gps_hz': 'OFF'}
        self.assertEqual(self.drive(config=saved, mode='CIRCUIT').snapshot()['preset'], 'OFF')
        self.assertEqual(self.drive(config=saved, gps_hz=5).snapshot()['preset'], 'NORMAL')
        self.assertEqual(self.drive(config=config | {'gps_hz': None}, mode='TOUGE').snapshot()['gps_hz'], 10)

    def test_only_suppressed_source_never_creates_empty_db_or_stops_display(self):
        d = self.drive(gps_hz='OFF')
        d.advance(0, speed(0, 55))
        self.assertFalse(d.snapshot()['recording'])
        self.assertEqual(d.snapshot()['values']['gps_kmh'], 55)
        self.assertFalse(any(self.root.iterdir()))

    def test_missing_or_replaced_library_never_redirects_or_restarts_automatically(self):
        self.root.rmdir()
        d = self.drive()
        d.advance(0, speed(0, 11))
        self.assertEqual(d.snapshot()['reason'], 'storage')
        self.assertEqual(d.snapshot()['values']['speed_kmh'], 11)
        self.root.mkdir(mode=0o700)
        for ms in range(100, 3200, 100):
            d.advance(ms * MS, speed(ms, 0))
        self.assertFalse(d.snapshot()['recording'])
        self.command(d, 'resume')
        d.advance(3200 * MS, speed(3200, 30))
        self.assertTrue(d.snapshot()['recording'])
        self.root.rename(self.root.with_name('original'))
        self.root.mkdir(mode=0o700)
        d.advance(3300 * MS, speed(3300, 45))
        self.assertEqual(d.snapshot()['reason'], 'storage')
        self.assertFalse(d.snapshot()['recording'])
        self.assertEqual(d.snapshot()['values']['speed_kmh'], 45)
        for ms in range(3400, 6500, 100):
            d.advance(ms * MS, speed(ms, 0))
        with self.assertRaisesRegex(CoreError, 'storage'):
            self.command(d, 'resume')
        self.assertFalse(list(self.root.iterdir()))

    def launch(self, *args, delay=0):
        cmd = [sys.executable, '-B', '-m', 'glt.core', '--demo', '--runtime', self.runtime,
               '--root', self.root, '--start-delay-ms', str(delay), *args]
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.finish, process)
        self.assertTrue(select.select([process.stdout], [], [], 6 * SLOW)[0])
        if process.stdout.readline().strip() != 'READY':
            self.fail(process.communicate(timeout=2 * SLOW)[1])
        return process

    def finish(self, process):
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            _, err = process.communicate(timeout=5 * SLOW)
            self.assertEqual(process.returncode, 0, err)

    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', '-m', 'glt', '--runtime', self.runtime,
                                 '--timeout', str(IPC_S), *args],
                                timeout=4 * SLOW, text=True, capture_output=True, check=True)
        return json.loads(result.stdout)

    def test_replay_pair_private_ipc_first_lap_then_privacy_stops_and_redacts(self):
        process = self.launch('--replay-pair')
        view = self.cli('status')
        deadline = time.monotonic() + 4 * SLOW
        while not view['recording'] and time.monotonic() < deadline:
            view = status(self.runtime, after=view['seq'])
        self.assertTrue(view['replay_pair'])
        self.assertEqual((view['mode'], view['preset']), ('CIRCUIT', 'MAX'))
        self.assertEqual((view['timing']['lap'], view['timing']['state']), (3, 'running'))
        self.assertIsNone(view['timing']['delta_ns'])
        self.assertGreater(view['values']['speed_kmh'], 0)
        public = self.cli('status', '--public')
        self.assertIsNone(public['gps_hz'])
        self.assertEqual((public['source'], public['mode']), ('DEMO', 'CIRCUIT'))
        for private_key in ('timing', 'replay_pair', 'session_id', 'revision', 'gps_selected'):
            self.assertNotIn(private_key, public)
        self.assertNotIn('distance_m', public['values'])
        self.assertNotIn('lat_g', public['values'])
        private = self.cli('privacy', '--revision', view['revision'], '--confirm')
        self.assertTrue(private['replay_pair'])
        self.assertFalse(private['recording'])
        for snap in (private, self.cli('status'), self.cli('status', '--public')):
            self.assertNotIn('timing', snap)
            self.assertTrue(all(v is None for v in snap['values'].values()))
            self.assertIsNone(snap.get('session_id'))
        self.finish(process)
        path, = self.root.iterdir()
        self.assertEqual(inspect_session(path)['laps'][0]['status'], 'INVALID')

    def test_replay_pair_refuses_ordinary_source_and_settings_overrides(self):
        for extra in (['--mode', 'STREET'], ['--gps-hz', '10'], ['--settings-root', self.root],
                      ['--start-delay-ms', '2000'], ['--replay-speed', '50']):
            proc = subprocess.run([sys.executable, '-B', '-m', 'glt.core', '--demo', '--replay-pair',
                                   '--runtime', self.runtime, '--root', self.root, *extra],
                                  capture_output=True, timeout=3 * SLOW)
            self.assertEqual(proc.returncode, 2)
        self.assertFalse(any(self.root.iterdir()))

    def test_process_cli_and_reader_restart_keep_writer_and_reject_public_commands(self):
        p = self.launch('--mode', 'CIRCUIT')
        for name in ('core.sock', 'live.sock'):
            self.assertEqual(stat.S_IMODE((self.runtime / name).stat().st_mode), 0o600)
        first = self.cli('status')
        self.assertTrue(first['recording'])
        with socket.socket(socket.AF_UNIX) as slow:
            slow.connect(str(self.runtime / 'live.sock'))
            slow.sendall(b'{')
            with socket.socket(socket.AF_UNIX) as forged:
                forged.settimeout(SLOW)
                forged.connect(str(self.runtime / 'live.sock'))
                forged.sendall(b'{"version":1,"action":"stop","confirm":true}\n')
                self.assertEqual(json.loads(forged.recv(4096))['error'], 'forbidden')
            public = status(self.runtime, public=True, after=first['seq'])
            self.assertNotIn('revision', public)
            self.assertNotIn('session_id', public)
            second = self.cli('status')
            self.assertGreater(second['gps_selected'], first['gps_selected'])
            self.assertEqual(first['session_id'], second['session_id'])
            self.assertEqual(first['revision'], second['revision'])
        out = self.cli('privacy', '--revision', second['revision'], '--confirm')
        self.assertTrue(out['privacy'])
        self.assertTrue(all(v is None for v in status(self.runtime, public=True)['values'].values()))
        self.finish(p)
        self.assertFalse(any(self.runtime.iterdir()))
        with self.assertRaisesRegex(CoreError, 'unavailable'):
            status(self.runtime)
        path = self.root / (first['session_id'] + '.sqlite3')
        self.assertEqual(inspect_session(path)['state'], 'closed')
        self.assertGreaterEqual(len(list(read_samples(path))), second['gps_selected'])

    def test_client_timeouts_never_fall_back_to_prior_snapshot(self):
        process = self.launch()
        self.assertTrue(status(self.runtime, public=True)['recording'])
        process.send_signal(signal.SIGSTOP)
        try:
            os.waitpid(process.pid, os.WUNTRACED)
            for public in (False, True):
                with self.assertRaisesRegex(CoreError, 'timeout'):
                    status(self.runtime, public=public, timeout=0.05)
        finally:
            process.send_signal(signal.SIGCONT)
        self.assertTrue(status(self.runtime)['recording'])

    def test_bench_client_never_falls_back_to_demo_or_overrides_control_address(self):
        self.launch()
        with self.assertRaisesRegex(CoreError, 'unavailable'):
            ipc._call(self.runtime, True, 0.5, {'action': 'status'}, socket_name='bench.sock')
        for public, name, action in ((True, 'core.sock', 'status'), (True, '../run/live.sock', 'status'),
                                     (False, 'bench.sock', 'status'), (True, 'bench.sock', 'stop')):
            with self.subTest(name=name, action=action), self.assertRaisesRegex(CoreError, 'forbidden'):
                ipc._call(self.runtime, public, 0.5, {'action': action}, socket_name=name)
        self.assertTrue(status(self.runtime)['recording'])

    def test_invalid_protocol_and_duplicate_fields_cannot_stop_recording(self):
        self.launch()
        for wire, error in [(b'{"version":2,"action":"stop"}\n', 'version'),
                            (b'{"version":1,"action":"stop","action":"status"}\n', 'invalid'),
                            (b'{"version":1,"action":"privacy","confirm":true}\n', 'invalid'),
                            (b'{"version":1,"action":"status","after":true}\n', 'invalid')]:
            with self.subTest(wire=wire), socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(SLOW)
                sock.connect(str(self.runtime / 'core.sock'))
                sock.sendall(wire)
                self.assertEqual(json.loads(sock.recv(4096))['error'], error)
        self.assertTrue(status(self.runtime)['recording'])

    def test_refuses_socket_alias_without_unlinking_another_process_file(self):
        marker = self.root / 'existing'
        marker.write_bytes(b'keep')
        alias = self.runtime / 'core.sock'
        alias.symlink_to(marker)
        proc = subprocess.run([sys.executable, '-B', '-m', 'glt.core', '--demo', '--runtime', self.runtime,
                               '--root', self.root], capture_output=True, timeout=3 * SLOW)
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(alias.is_symlink())
        self.assertEqual(marker.read_bytes(), b'keep')

    def test_process_keeps_gauges_without_usable_storage_and_never_falls_back(self):
        self.root.rmdir()
        self.launch()
        initial = self.cli('status')
        self.assertEqual(initial['reason'], 'storage')
        self.assertEqual(initial['storage_error'], 'missing')
        self.assertIsNone(initial['session_id'])
        self.assertFalse(initial['recording'])
        self.assertGreater(initial['values']['rpm'], 0)
        self.root.mkdir(mode=0o700)
        later = status(self.runtime, after=initial['seq'])
        self.assertEqual(later['reason'], 'storage')
        self.assertFalse(list(self.runtime.parent.rglob('*.sqlite3')))

    def test_parked_cli_rate_change_uses_new_recording_not_an_old_selection(self):
        process = self.launch('--gps-hz', 'MAX')
        state = status(self.runtime)
        deadline = time.monotonic() + 5 * SLOW
        while not state['parked'] and time.monotonic() < deadline:
            state = status(self.runtime, after=state['seq'])
        self.assertTrue(state['parked'])
        self.assertEqual(state['gps_selected'], state['gps_received'])
        old = state['session_id']
        stopped = self.cli('stop', '--confirm', '--revision', state['revision'])
        choice = self.cli('rate', '--revision', stopped['revision'], '--gps-hz', 'OFF')
        self.assertEqual(choice['gps_hz'], 0)
        self.assertEqual(choice['preset'], 'OFF')
        resumed = self.cli('resume', '--revision', choice['revision'])
        fresh = status(self.runtime, after=resumed['seq'])
        self.assertTrue(fresh['recording'])
        self.assertNotEqual(old, fresh['session_id'])
        self.assertGreater(fresh['gps_received'], 0)
        self.assertEqual(fresh['gps_selected'], 0)
        self.finish(process)
        trace = list(read_samples(self.root / (fresh['session_id'] + '.sqlite3')))
        self.assertEqual({item.device_id for item in trace}, {'obd1'})
        self.assertEqual(inspect_session(self.root / (old + '.sqlite3'))['snapshot']['preset'], 'MAX')

    def test_setup_confirmation_never_reaches_public_and_old_controls_die_on_restart(self):
        p = self.launch(delay=5000)
        first = status(self.runtime)
        self.assertFalse(first['recording'])
        self.assertTrue(first['can_confirm'])
        updated = control(self.runtime, 'confirm-parked', first['revision'], confirm=True)
        self.assertTrue(updated['setup_allowed'])
        self.assertFalse(updated['parked'])
        self.assertNotIn('setup_allowed', status(self.runtime, public=True))
        self.assertFalse(any(self.root.iterdir()))
        self.finish(p)
        self.launch(delay=5000)
        with self.assertRaisesRegex(CoreError, 'conflict'):
            control(self.runtime, 'stop', updated['revision'], confirm=True)

    def test_killed_core_keeps_checkpoint_and_new_writer_never_appends_to_it(self):
        p = self.launch()
        before = status(self.runtime)
        deadline = time.monotonic() + 5 * SLOW
        while before['last_committed_seq'] is None and time.monotonic() < deadline:
            before = status(self.runtime, after=before['seq'])
        self.assertIsNotNone(before['last_committed_seq'])
        p.kill()
        p.communicate(timeout=4 * SLOW)
        path = self.root / (before['session_id'] + '.sqlite3')
        info = recover(path)
        self.assertEqual(info['reason'], 'interrupted')
        self.assertEqual(info['last_committed_seq'], before['last_committed_seq'])
        old = path.read_bytes()
        new = self.launch()
        self.assertNotEqual(status(self.runtime)['session_id'], before['session_id'])
        self.finish(new)
        self.assertEqual(path.read_bytes(), old)

    def test_private_storage_only_and_config_is_frozen_at_start(self):
        cfg = dict(confirmed=False, shift=6400, coolant=[110, 102, 500], oil=[130, 114, 1500],
                   gps=0, obd=1, radio=True, paired=[0, 1])
        current = settings.save(self.root, '0', cfg)
        self.launch('--settings-root', self.root, delay=5000)
        settings.save(self.root, current['revision'], cfg | {'confirmed': True})
        self.assertFalse(status(self.runtime)['vehicle_confirmed'])
        self.assertIsNone(status(self.runtime)['shift_rpm'])
        self.runtime.chmod(0o755)
        with self.assertRaisesRegex(CoreError, 'unavailable'):
            status(self.runtime)
