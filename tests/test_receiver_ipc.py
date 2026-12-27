# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Private, local sockets and artificial wire bytes only. Never connects to BlueZ."""

import asyncio
from contextlib import asynccontextmanager, contextmanager, ExitStack, nullcontext
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from glt import ipc
from glt._receiver_ipc import BenchView, Publisher, bench_status, listener, tmpfs_mount
from glt.receivers import Receiver, _Capture, _run, _supervise
from glt._receiver_bluez import Device
from glt.recording import read_samples
from test_receivers import packet


@contextmanager
def bench_fixture(runtime):
    """Use the real Unix IPC endpoints, replacing only the host-specific tmpfs attestation."""
    gps, obd = Receiver('private-g', 'GPS'), Receiver('private-o', 'OBD')
    clock = [0]
    view = BenchView([gps, obd], lambda: clock[0])
    done = threading.Event()
    with ExitStack() as stack:
        with patch('glt._receiver_ipc._require_tmpfs', return_value=None):
            sock = stack.enter_context(listener(runtime))
        server = stack.enter_context(Publisher(sock, view))

        def serve():
            while not done.is_set():
                server.pump(.01)

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            yield gps, obd, clock
        finally:
            done.set()
            thread.join(1)
            if thread.is_alive():
                raise RuntimeError('IPC failed to stop')


class BenchIpcTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir(mode=0o700)

    def test_unknown_zero_stale_no_fix_reconnect_and_disconnect(self):
        with bench_fixture(self.runtime) as (gps, obd, clock):
            def read():
                return bench_status(self.runtime)
            first = read()
            self.assertEqual(first['source'], 'BENCH')
            self.assertEqual(first['motion'], 'unknown')
            self.assertIsNone(first['values']['speed_kmh'])
            self.assertEqual(first['reasons']['gps_kmh'], 'disconnected')
            gps.connected(0)
            obd.connected(0)
            self.assertEqual(read()['reasons']['gps_kmh'], 'not_received')
            gps.feed(packet(speed=0), 0)
            obd.request(12, 0)
            obd.feed(b'410C1AF8>', 0)
            obd.request(5, 0)
            obd.feed(b'410564>', 0)
            snap = read()
            self.assertEqual(snap['motion'], 'stationary')
            self.assertFalse(snap['parked'])
            self.assertEqual([snap['values'][k] for k in ('gps_kmh', 'rpm', 'coolant_c', 'gyro_y_dps')],
                             [0, 1726, 60, -2.01])
            self.assertIsNone(snap['values']['gear'])
            for key in ('private-g', 'private-o', 'lat_deg', 'lon_deg', 'utc', '1735689599'):
                self.assertNotIn(key, str(snap))
            clock[0] = 11_000_000_000
            stale = read()
            self.assertTrue(stale['stale'])
            self.assertEqual(stale['reasons']['gps_kmh'], 'stale')
            self.assertEqual(stale['reasons']['rpm'], 'stale')
            self.assertGreater(stale['t_ms'], snap['t_ms'])
            self.assertTrue(all(v is None for v in stale['values'].values()))
            gps.feed(packet(12000, fix=0), clock[0])
            obd.request(13, clock[0])
            obd.feed(b'NO DATA>', clock[0])
            missing = read()
            self.assertEqual(missing['reasons']['gps_kmh'], 'no_fix')
            self.assertEqual(missing['reasons']['obd_kmh'], 'no_ecu')
            self.assertEqual(missing['values']['accel_x_g'], -.352)
            gps.lost(clock[0])
            obd.lost(clock[0])
            self.assertTrue(all(v is None for v in read()['values'].values()))
            gps.connected(clock[0])
            self.assertIsNone(read()['values']['speed_kmh'])
            gps.feed(packet(), clock[0])
            self.assertEqual(read()['values']['speed_kmh'], 9)
        self.assertEqual(list(self.runtime.iterdir()), [])
        with self.assertRaises(ipc.CoreError):
            bench_status(self.runtime)

    def test_active_receiver_publishes_wire_speed_to_native_client_and_clears_on_shutdown(self):
        from glt.ui import Client

        @asynccontextmanager
        async def local(device):
            sock, peer = socket.socketpair()
            with sock, peer:
                sock.setblocking(False)
                peer.sendall(packet(speed=5000))
                yield sock

        native = Client(self.runtime, bench=True)

        async def exchange(sock):
            gps = Receiver('a', 'GPS')
            task = asyncio.create_task(_run([Device('a', 'GPS', '02:00:00:00:00:01')], [gps], 5, None, sock))
            try:
                await asyncio.to_thread(native.refresh)
                self.assertEqual(native.view.values['speed_kmh'], 18)
                self.assertEqual(native.view.actions, [])
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        with (patch('glt._receiver_ipc._require_tmpfs'), patch('glt.receivers.open_link', local),
              listener(self.runtime) as sock):
            asyncio.run(exchange(sock))
        native.refresh()
        self.assertEqual(native.view.values, {})
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_foreign_runtime_control_and_browser_connections_are_never_served(self):
        with bench_fixture(self.runtime):
            with self.assertRaises(ipc.CoreError):
                ipc.status(self.runtime, public=True)
            with self.assertRaises(ipc.CoreError):
                ipc.control(self.runtime, 'stop', 'bench')
            with socket.socket(socket.AF_UNIX) as caller:
                caller.settimeout(.5)
                caller.connect(str(self.runtime / 'bench.sock'))
                caller.sendall(b'{"version":1,"action":"stop"}\n')
                self.assertEqual(ipc._decode(caller.recv(4096))['error'], 'forbidden')
            self.assertFalse(bench_status(self.runtime)['recording'])
        with patch('glt._receiver_ipc._require_tmpfs'):
            (self.runtime / 'core.sock').touch()
            with self.assertRaises(ipc.CoreError), listener(self.runtime):
                self.fail('shared runtime')
            self.assertFalse((self.runtime / 'bench.sock').exists())
        with patch('glt.ipc._call', return_value={'source': 'DEMO'}):
            with self.assertRaises(ipc.CoreError):
                bench_status(self.runtime)

    def test_parent_loss_stops_active_receiver_without_waiting_for_serial_timeout(self):
        stopped = []
        read_fd, write_fd = os.pipe()

        @asynccontextmanager
        async def local(device):
            sock, peer = socket.socketpair()
            with sock, peer:
                sock.setblocking(False)
                os.close(write_fd)
                try:
                    yield sock
                finally:
                    stopped.append(True)

        async def run():
            with patch('glt.receivers.open_link', local):
                await asyncio.wait_for(_run([Device('gps', 'GPS', '02:00:00:00:00:01')],
                                            [Receiver('gps', 'GPS')], 60, None, parent_fd=read_fd), .5)

        try:
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(run())
        finally:
            os.close(read_fd)
        self.assertEqual(stopped, [True])

    def test_dead_supervisor_cannot_start_radio_and_completed_child_is_reaped(self):
        read_fd, write_fd = os.pipe()
        os.close(write_fd)
        try:
            with (patch('glt.receivers.open_link', side_effect=AssertionError('must not connect')),
                  self.assertRaises(asyncio.CancelledError)):
                asyncio.run(_run([Device('gps', 'GPS', '02:00:00:00:00:01')],
                                 [Receiver('gps', 'GPS')], 1, None, parent_fd=read_fd))
        finally:
            os.close(read_fd)

        read_fd, write_fd = os.pipe()

        def child(lifetime):
            os.write(write_fd, str(os.getpid()).encode())
            return 17

        try:
            self.assertEqual(_supervise(child), 17)
            pid = int(os.read(read_fd, 64))
            with self.assertRaises(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_stale_socket_is_replaced_but_unrelated_file_is_not_deleted(self):
        path = self.runtime / 'bench.sock'
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(path))
            path.chmod(0o600)
        with bench_fixture(self.runtime):
            self.assertEqual(bench_status(self.runtime)['source'], 'BENCH')
        self.assertFalse(path.exists())
        path.write_text('private')
        with self.assertRaises(ipc.CoreError), bench_fixture(self.runtime):
            self.fail('regular file removed')
        self.assertEqual(path.read_text(), 'private')

    def test_tmpfs_mount_must_be_unique_and_not_a_subtree_or_root(self):
        line = '42 3 0:12 / /run rw - tmpfs tmpfs rw'
        root = Path('/run/user/1000/bench')
        self.assertTrue(tmpfs_mount(line, root, 42, '0:12'))
        for table in (line.replace('tmpfs', 'ext4'), line.replace('/ /run', '/sub /run'),
                      line.replace('/run', '/'), line + '\n43 3 0:12 / /alias rw - tmpfs tmpfs rw',
                      line.replace('/run', '/run/other'), line.replace('42', '92')):
            self.assertFalse(tmpfs_mount(table, root, 42, '0:12'))

    def test_full_input_reaches_native_view_at_every_saved_gps_rate(self):
        for rate, count in ((1, 1), (5, 5), (10, 10), (25, 25), ('MAX', 25), ('OFF', 0)):
            root = self.root / str(rate)
            root.mkdir(mode=0o700)
            info = root.stat()
            approved = nullcontext((root, (info.st_dev, info.st_ino), lambda: None))
            with (self.subTest(rate=rate), patch('glt._receiver_storage.approved_directory', return_value=approved),
                  ExitStack() as stack):
                capture = _Capture(stack, None, [Device('a', 'GPS', '02:00:00:00:00:01')], rate)
                gps = Receiver('a', 'GPS', capture.append)
                gps.connected(0)
                for i in range(25):
                    gps.feed(packet(1000 + i * 40, speed=i * 1000), i * 40_000_000)
                view = BenchView([gps], lambda: 960_000_000, capture).snapshot(True)
                self.assertAlmostEqual(view['values']['speed_kmh'], 86.4)
                self.assertEqual((view['gps_received'], view['gps_selected']), (25, count))
            db, = root.glob('*.sqlite3')
            saved = list(read_samples(db, origin='bench', include_missing=True))
            self.assertEqual(sum(s.channel == 'speed_kmh' for s in saved), count)
            if rate == 'OFF':
                self.assertEqual(saved, [])
