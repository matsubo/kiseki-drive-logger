# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Exercise receiver wire input, instrument state and SQLite without opening a radio."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest

from glt import simulate
from glt.recording import RecordingError, inspect_session, read_samples
from glt.ui import Client
from glt.ui_model import Display
from test_receiver_ipc import bench_fixture


class SimulationTest(unittest.TestCase):
    def test_loss_fallback_reconnect_and_no_invented_zero(self):
        run = simulate.Simulation('both')
        start = run.advance(0)
        self.assertEqual(start['source'], 'SIM')
        self.assertEqual(start['values']['gps_kmh'], 0)
        self.assertEqual(start['motion'], 'stationary')
        self.assertFalse(start['recording'])
        self.assertFalse(start['parked'])
        actual = Display(bench=True)
        actual.update(start, 0)
        self.assertEqual(actual.badge, 'OFFLINE')
        active = run.advance(5000)
        self.assertGreater(active['values']['speed_kmh'], 0)
        self.assertEqual(active['values']['speed_kmh'], active['values']['gps_kmh'])
        self.assertGreater(active['values']['rpm'], 1000)
        self.assertIsNotNone(active['values']['volts'])
        self.assertEqual(run.advance(5000)['gps_received'], 126)
        masked = run.advance(8000)
        self.assertEqual(masked['reasons']['gps_kmh'], 'no_fix')
        self.assertIsNotNone(masked['values']['accel_z_g'])
        self.assertGreater(masked['values']['obd_kmh'], 0)
        self.assertEqual(masked['values']['speed_kmh'], masked['values']['obd_kmh'])
        missing = run.advance(10000)
        self.assertIsNone(missing['values']['accel_z_g'])
        self.assertEqual(missing['reasons']['gps_kmh'], 'disconnected')
        self.assertIsNotNone(run.advance(12000)['values']['gps_kmh'])
        gps_only = run.advance(14000)
        self.assertIsNone(gps_only['values']['rpm'])
        self.assertGreater(gps_only['values']['speed_kmh'], 0)
        gone = run.advance(16000)
        self.assertTrue(gone['stale'])
        self.assertEqual(gone['motion'], 'unknown')
        self.assertTrue(all(v is None for v in gone['values'].values()))
        recovered = run.advance(19500)
        self.assertIsNotNone(recovered['values']['rpm'])
        self.assertIsNotNone(recovered['values']['gps_kmh'])
        with self.assertRaises(ValueError):
            run.advance(0)

    def test_single_sources_have_independent_gauges(self):
        for selected in ('gps', 'obd'):
            snap = simulate.Simulation(selected).advance(5000)
            values = snap['values']
            self.assertGreater(values['speed_kmh'], 0)
            self.assertIs(values['gps_kmh'] is None, selected == 'obd')
            self.assertIs(values['rpm'] is None, selected == 'gps')
            self.assertIs(values['accel_z_g'] is None, selected == 'obd')

    def record(self, seconds, rate):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        result = StringIO()
        with redirect_stdout(result):
            code = simulate.main(['--headless', '--seconds', str(seconds), '--record-dir', str(root),
                                  '--gps-hz', rate])
        self.assertEqual(code, 0)
        path, = root.glob('*.sqlite3')
        summary = json.loads(result.getvalue())
        self.assertEqual(summary['source'], 'SIM')
        self.assertEqual(summary['gps_received'], {1: 25, 20: 400}[seconds])
        info = inspect_session(path)
        self.assertEqual((info['origin'], info['state'], info['laps']), ('synthetic', 'closed', []))
        self.assertEqual(info['counts'].get('input_gaps', 0), 0)
        with self.assertRaises(RecordingError):
            inspect_session(path, origin='bench')
        rows = list(read_samples(path, include_missing=True))
        self.assertEqual(sum(r.channel == 'speed_kmh' and r.device_id == 'gps' and r.value is not None
                             for r in rows), summary['gps_selected'])
        return rows

    def test_storage_does_not_thin_display_or_obd(self):
        for rate, count in (('1', 1), ('5', 5), ('10', 10), ('25', 25), ('MAX', 25), ('OFF', 0)):
            with self.subTest(rate=rate):
                rows = self.record(1, rate)
                self.assertEqual(sum(r.channel == 'satellites' for r in rows), count)
                self.assertEqual(sum(r.channel == 'accel_z_g' for r in rows), count)
                self.assertEqual([r.rx_ns for r in rows if r.channel == 'rpm'],
                                 [0, 300_000_000, 600_000_000, 900_000_000])
                if rate == 'OFF':
                    self.assertFalse(any(r.device_id == 'gps' for r in rows))

    def test_no_fix_is_null_and_reconnection_starts_fresh_epochs(self):
        rows = self.record(20, '1')
        gps = [r for r in rows if r.device_id == 'gps' and r.channel == 'speed_kmh']
        self.assertEqual([r.epoch for r in gps if r.seq == 1], [1, 2, 3])
        self.assertEqual(sum(r.value is None and r.quality == 'no_fix' for r in gps), 50)
        self.assertFalse(any(10_000_000_000 <= r.rx_ns < 12_000_000_000 for r in gps))
        self.assertEqual({r.epoch for r in rows if r.device_id == 'obd'}, {1, 2})


class StationLifetimeTest(unittest.TestCase):
    def test_refuse_a_replacement_receiver_even_at_the_same_path(self):
        with TemporaryDirectory() as root:
            runtime = Path(root).resolve()
            with bench_fixture(runtime):
                plain = Client(runtime, bench=True)
                plain.refresh()
                revision = plain.view.state['revision']
            with bench_fixture(runtime):
                pinned = Client(runtime, bench=True, station_revision=revision)
                pinned.refresh()
                self.assertTrue(pinned.view.exit)
                self.assertFalse(pinned.view.state)

    def test_station_loss_closes_display_even_if_receiver_still_responds(self):
        first, second = socket.socketpair()
        with first, second, TemporaryDirectory() as root:
            runtime = Path(root).resolve()
            with bench_fixture(runtime):
                client = Client(runtime, bench=True, station_fd=first.fileno())
                client.refresh()
                self.assertTrue(client.view.state)
                second.close()
                client.refresh()
                self.assertFalse(client.view.state)
                self.assertTrue(client.view.exit)
