# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Real station, receiver, Unix IPC and writer; synthetic radio and no display hardware."""

from contextlib import asynccontextmanager, nullcontext
import json
from pathlib import Path
from select import select
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt._receiver_ipc import bench_status
from glt.recording import inspect_session, read_samples
from test_receiver_ipc import bench_fixture
from test_receivers import packet


def _offline(root, action):
    """Install only in the test's child interpreters, before either entry point runs."""
    from glt import _receiver_ipc, _receiver_storage, receivers, ui

    @asynccontextmanager
    async def local(device):
        sock, peer = socket.socketpair()
        with sock, peer:
            sock.setblocking(False)
            peer.sendall(packet())
            yield sock

    def storage(config):
        path = Path(root) / 'storage'
        info = path.stat()
        return nullcontext((path, (info.st_dev, info.st_ino), lambda: None))

    def screen(parser, client, *, fullscreen, snapshot):
        client.refresh()
        state = client.view.state
        print(state['source'], state['recording'], state['gps_hz'], fullscreen, flush=True)
        if action == 'fail':
            parser.exit(1)
        if action != 'close':
            if not select([client.station_fd], [], [], 4)[0]:
                parser.exit(1)
            client.refresh()
            if not client.view.exit or client.view.state:
                parser.exit(1)
            print('closed', flush=True)

    _receiver_ipc._require_tmpfs = lambda runtime, fd: None
    _receiver_storage.approved_directory = storage
    receivers.open_link = local
    ui._display = screen


def _run():
    from glt import station
    root, action = sys.argv[1:3]
    station._CHILD = f'from test_station import _offline; _offline({root!r}, {action!r}); ' + station._CHILD
    if action == 'wrong':
        def wrong_revision(*args, **kwargs):
            return dict(bench_status(*args, **kwargs), revision='not-the-child')
        station.bench_status = wrong_revision
    raise SystemExit(station.main(sys.argv[3:]))


class StationTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir(mode=0o700)
        self.storage = self.root / 'storage'
        self.storage.mkdir(mode=0o700)
        config = self.root / 'private device file'
        config.write_text('{"devices":[{"id":"private","kind":"GPS","address":"02:00:00:00:00:01"}]}')
        config.chmod(0o600)
        self.args = ['--stopped', '--allowlist', str(config), '--runtime', str(self.runtime), '--seconds', '3']

    def start(self, action, *extra):
        command = [sys.executable, '-B', '-c', 'from test_station import _run; _run()',
                   str(self.root), action, *self.args, *extra]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(proc.__exit__, None, None, None)
        self.addCleanup(proc.kill)
        return proc

    def finish(self, proc, expected):
        out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, expected, err)
        self.assertNotIn('private', out + err)
        return out

    def test_opt_in_runtime_duration_and_recording_gate_both_processes(self):
        original = self.args
        for args in (original[1:], original[:3] + original[5:], original[:-1] + ['601'],
                     original + ['--gps-hz', '5'], original + ['--snapshot', 'private']):
            with self.subTest(args=args):
                self.args = args
                self.assertEqual(self.finish(self.start('close'), 2), '')
                self.assertEqual(list(self.storage.iterdir()), [])
                self.assertEqual(list(self.runtime.iterdir()), [])

    def test_existing_bench_remains_untouched_and_does_not_start_screen(self):
        with bench_fixture(self.runtime):
            revision = bench_status(self.runtime)['revision']
            self.assertEqual(self.finish(self.start('close'), 2), '')
            self.assertEqual(bench_status(self.runtime)['revision'], revision)

    def test_mismatched_readiness_cannot_start_screen(self):
        self.assertEqual(self.finish(self.start('wrong'), 2), '')
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_receiver_completion_closes_screen_and_keeps_aggregate_only(self):
        self.args[-1] = '1'
        out = self.finish(self.start('wait'), 0).splitlines()
        self.assertEqual(out[0], 'BENCH False 0 False')
        self.assertIn('closed', out)
        summary, = [json.loads(line) for line in out if line.startswith('{')]
        self.assertEqual(summary['sources'][0]['valid'], 1)
        self.assertEqual(list(self.storage.iterdir()), [])
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_window_close_and_failed_ui_both_stop_receiver(self):
        for action, expected in [('close', 130), ('fail', 2)]:
            with self.subTest(action=action):
                out = self.finish(self.start(action), expected)
                self.assertEqual(out.strip(), 'BENCH False 0 False')
                self.assertEqual(list(self.runtime.iterdir()), [])

    def test_parent_termination_and_loss_close_screen_and_finish_isolated_writer(self):
        for forced in (False, True):
            with self.subTest(forced=forced):
                proc = self.start('wait', '--record', '--gps-hz', '5', '--fullscreen')
                self.assertTrue(select([proc.stdout], [], [], 3)[0])
                self.assertEqual(proc.stdout.readline().strip(), 'BENCH True 5 True')
                if forced:
                    proc.kill()
                else:
                    proc.terminate()
                self.assertEqual(self.finish(proc, -9 if forced else 130).strip(), 'closed')
                self.assertEqual(list(self.runtime.iterdir()), [])
                files = list(self.storage.glob('*.sqlite3'))
                self.assertEqual(len(files), 2 if forced else 1)
                for path in files:
                    self.assertEqual(inspect_session(path, origin='bench')['state'], 'closed')
                    speeds = [s.value for s in read_samples(path, origin='bench') if s.channel == 'speed_kmh']
                    self.assertEqual(speeds, [9])
