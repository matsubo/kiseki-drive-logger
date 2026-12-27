# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Drive the production pair clock deterministically; never accelerate CLI playback."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt._pair_drive import PairDrive
from glt.analysis import demo_laps
from glt.ipc import CoreError
from glt.lap_session import load_laps, record_demo
from glt.library import _survey
from glt.recording import inspect_session, read_samples, recover


SECOND = 1_000_000_000


class PairDriveTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / 'recordings'
        self.root.mkdir(mode=0o700)
        self.d = PairDrive(self.root)
        self.addCleanup(self.d.close)
        self.four, self.three = demo_laps()
        self.start4 = 2 * SECOND + self.three.duration_ns
        self.finish = self.start4 + self.four.duration_ns

    def at(self, ns):
        self.d.advance(ns)
        return self.d.snapshot()

    def test_observed_clock_no_nearest_future_fix_and_pinned_previous_plan(self):
        waiting = self.at(SECOND - 1)
        self.assertEqual(waiting['timing']['state'], 'waiting')
        self.assertIsNone(waiting['timing']['lap'])
        self.assertFalse(waiting['recording'])
        self.assertFalse(any(self.root.iterdir()))
        speed = self.three.channels['speed_kmh'].samples
        first = self.at(SECOND + speed[1].t_ns - 1)
        self.assertEqual(first['gps_received'], 1)
        self.assertEqual(first['values']['speed_kmh'], speed[0].value)
        self.assertEqual(first['timing']['elapsed_ns'], 0)
        self.assertEqual(first['timing']['lap'], 3)
        for field in ('previous_ns', 'best_ns', 'predicted_ns', 'delta_ns'):
            self.assertIsNone(first['timing'][field])
        split = self.three.time_at(600)
        self.assertIsNone(self.at(SECOND + split - 1)['timing']['split_ns'])
        self.assertEqual(self.at(SECOND + split)['timing']['splits_ns'], [split, None, None])
        hold = self.at(self.start4 - 1)
        self.assertTrue(hold['recording'])
        self.assertTrue(hold['stale'])
        self.assertIsNone(hold['values']['gear'])
        self.assertEqual(hold['timing']['state'], 'hold')
        self.assertEqual(hold['timing']['lap'], 3)
        self.assertEqual(hold['timing']['previous_ns'], self.three.duration_ns)
        self.assertEqual(hold['timing']['best_ns'], self.three.duration_ns)
        self.assertEqual(hold['timing']['split_ns'], self.three.duration_ns)
        self.assertEqual(hold['timing']['splits_ns'], [self.three.time_at(d) for d in (600, 1200, 1800)])
        self.assertIsNone(hold['timing']['predicted_ns'])
        self.assertIsNone(hold['timing']['delta_ns'])
        fresh = self.at(self.start4)
        self.assertEqual(fresh['timing']['splits_ns'], [None] * 3)
        self.assertEqual((fresh['timing']['lap'], fresh['timing']['elapsed_ns']), (4, 0))
        self.assertEqual(fresh['timing']['delta_ns'], 0)
        self.assertFalse(fresh['stale'])
        now = self.four.time_at(900)
        at = self.at(self.start4 + now)
        timing = at['timing']
        self.assertEqual((timing['state'], timing['lap'], timing['distance_m']), ('running', 4, 900))
        self.assertEqual((timing['split'], timing['split_ns']), (1, self.four.time_at(600)))
        self.assertEqual(timing['elapsed_ns'], now)
        self.assertEqual(timing['previous_ns'], self.three.duration_ns)
        self.assertEqual(timing['best_ns'], self.three.duration_ns)
        delta = now - self.three.time_at(900)
        self.assertEqual((timing['delta_ns'], timing['predicted_ns']), (delta, self.three.duration_ns + delta))
        for key in ('speed_kmh', 'rpm', 'gear', 'coolant_c', 'lat_g', 'lon_g'):
            self.assertEqual(at['values'][key], self.four.channels[key].value_at(now))
        with self.assertRaises(ValueError):
            self.d.advance(self.start4)
        almost = self.at(self.finish - 1)
        self.assertTrue(almost['recording'])
        self.assertEqual(almost['timing']['split'], 2)
        self.assertLess(almost['timing']['elapsed_ns'], self.four.duration_ns)

    def test_full_replay_is_one_ordinary_pair_readable_by_library_analysis_and_local_coach(self):
        for ns in range(0, self.finish, 171_000_000):
            self.d.advance(ns)
        view = self.at(self.finish)
        self.assertFalse(view['recording'])
        self.assertEqual(view['reason'], 'stopped')
        self.assertEqual(view['timing']['state'], 'complete')
        self.assertEqual(view['timing']['splits_ns'], [self.four.time_at(m) for m in (600, 1200, 1800)])
        self.assertEqual(view['timing']['predicted_ns'], self.four.duration_ns)
        self.assertEqual(view['timing']['previous_ns'], self.three.duration_ns)
        self.assertEqual(view['timing']['best_ns'], self.three.duration_ns)
        self.assertEqual(view['timing']['delta_ns'], self.four.duration_ns - self.three.duration_ns)
        after = self.at(self.finish + SECOND)
        self.assertEqual(after['timing'], view['timing'])
        self.assertTrue(after['stale'])
        self.assertTrue(all(x is None for x in after['values'].values()))
        self.assertNotIn('timing', self.d.snapshot(public=True))
        self.assertNotIn('replay_pair', self.d.snapshot(public=True))
        path, = self.root.iterdir()
        self.assertEqual(view['session_id'], path.stem)
        info = inspect_session(path)
        self.assertEqual([lap['no'] for lap in info['laps']], [3, 4])
        self.assertEqual(view['gps_received'], view['gps_selected'])
        self.assertEqual(view['gps_selected'], info['last_committed_seq'])
        self.assertEqual(view['last_committed_seq'], info['last_committed_seq'])
        self.assertEqual([lap.duration_ns for lap in load_laps(path)], [self.four.duration_ns, self.three.duration_ns])
        ordinary = record_demo(self.base)
        self.assertEqual(inspect_session(ordinary)['laps'], info['laps'])
        for a, b in zip(read_samples(ordinary, include_missing=True), read_samples(path, include_missing=True), strict=True):
            self.assertEqual(a, b)
        row, = _survey(self.root, None)[0]['sessions']
        self.assertEqual(row['best'], {'lap': 3, 'duration_ns': self.three.duration_ns})
        output = self.base / 'pair.html'
        for module, args in (('analysis', ['--output', output]),
                             ('coach', ['--lap', '4', '--sector', '2', '--question', 'difference'])):
            result = subprocess.run([sys.executable, '-B', '-m', 'glt.' + module, '--session', path, *args],
                                    capture_output=True, text=True, timeout=6, check=True)
        self.assertTrue(output.is_file())
        self.assertIn('Local preview, not sent. Lap 4 vs 3', result.stdout)

    def test_no_resume_stop_invalidates_current_lap_without_persisting_future_data(self):
        stamp = self.start4 + self.four.time_at(720)
        view = self.at(stamp)
        self.assertIsNone(view['values']['boost_bar'])
        for action, fields in [('resume', {}), ('rate', {'gps_hz': 1}), ('confirm-parked', {'confirm': True})]:
            with self.assertRaises(CoreError):
                self.d.control(action, view['revision'], **fields)
        stopped = self.d.control('stop', view['revision'], confirm=True)
        self.assertFalse(stopped['recording'])
        self.assertEqual(stopped['timing']['state'], 'invalid')
        self.assertIsNone(stopped['timing']['predicted_ns'])
        self.assertEqual(self.at(self.finish)['timing']['state'], 'invalid')
        path, = self.root.iterdir()
        self.assertEqual(max(s.t_ns for s in read_samples(path)), stamp)
        self.assertEqual([lap['status'] for lap in inspect_session(path)['laps']], ['COMPLETE', 'INVALID'])
        with self.assertRaises(ValueError):
            load_laps(path)
        self.assertIsNone(_survey(self.root, None)[0]['sessions'][0]['best'])

    def test_stop_between_passes_preserves_only_the_first_completed_lap(self):
        view = self.at(self.start4 - 1)
        self.d.control('stop', view['revision'], confirm=True)
        later = self.at(self.finish)
        self.assertFalse(later['recording'])
        self.assertEqual(later['timing']['state'], 'invalid')
        path, = self.root.iterdir()
        lap, = inspect_session(path)['laps']
        self.assertEqual((lap['status'], lap['end_ns']), ('COMPLETE', self.three.duration_ns + SECOND))
        with self.assertRaises(ValueError):
            load_laps(path)

    def test_replaced_storage_invalidates_timing_and_cannot_redirect_or_promote_recovery(self):
        view = self.at(3 * SECOND)
        old = self.base / 'previous'
        self.root.rename(old)
        self.root.mkdir(mode=0o700)
        failed = self.at(self.finish)
        self.assertEqual((failed['reason'], failed['timing']['state']), ('storage', 'invalid'))
        self.assertIsNone(failed['timing']['delta_ns'])
        self.assertEqual(failed['last_committed_seq'], view['last_committed_seq'])
        self.assertIsNotNone(failed['values']['speed_kmh'])
        self.assertFalse(any(self.root.iterdir()))
        path = old / (view['session_id'] + '.sqlite3')
        self.assertEqual(recover(path)['laps'][0]['status'], 'INVALID')
        with self.assertRaises(ValueError):
            load_laps(path)
