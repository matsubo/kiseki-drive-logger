# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline goal comparisons use only private disposable synthetic recordings."""

from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.analysis import Series, demo_laps
from glt.goals import compare, record_demo, save_aim
from glt.lap_session import _record_pair, record_demo as ordinary_pair
from glt.recording import RecordingError, inspect_session


class GoalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.a = record_demo(cls.root)
        cls.aim = cls.root / 'consistency.json'
        save_aim(cls.a, 1, cls.aim)
        cls.b = record_demo(cls.root, after=cls.a, aim=cls.aim, change='tyres')

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()

    def command(self, *args, expected=0):
        proc = subprocess.run([sys.executable, '-m', 'glt.goals', *args], capture_output=True,
                              text=True, umask=0o002)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)
        if expected:
            self.assertFalse(proc.stdout)
        return proc.stderr if expected else proc.stdout.strip()

    def test_persisted_aim_recomputes_both_sector_spans_with_no_database_writes(self):
        files = [self.a, self.b, self.aim]
        before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in files]
        result = compare(self.a, self.b, self.aim)
        self.assertEqual(before, [(p.stat().st_mtime_ns, p.read_bytes()) for p in files])
        self.assertEqual(self.aim.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(str(self.root), self.aim.read_text())
        self.assertEqual(result['change'], 'tyres')
        self.assertEqual(result['observation'], 'narrower')
        self.assertEqual(result['before']['spread_ns'], 1_469_765_414)
        self.assertEqual([p['duration_ns'] for p in result['before']['spans']], [22_051_558_785, 23_521_324_199])
        for path, row in ((self.a, result['before']), (self.b, result['after'])):
            self.assertEqual(row['revision'], 1)
            self.assertEqual(row['bounds_m'], [0, 600])
            self.assertEqual([p['lap'] for p in row['spans']], [3, 4])
            # Independent check: exact gate samples in each newly recorded stream.
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
                values = db.execute("SELECT f.t_ns-l.start_ns FROM frame f JOIN sample s ON s.frame=f.id "
                                    "JOIN channel c ON c.id=s.channel JOIN lap l ON f.t_ns BETWEEN l.start_ns AND l.end_ns "
                                    "WHERE c.key='distance_m' AND s.raw=600 ORDER BY f.t_ns").fetchall()
            self.assertEqual([v[0] for v in values], [p['end_ns'] for p in row['spans']])
            self.assertEqual(abs(values[1][0] - values[0][0]), row['spread_ns'])
        self.assertEqual(result['delta_ns'], result['after']['spread_ns'] - 1_469_765_414)

    def test_changed_or_unknown_surface_blocks_like_for_like_assessment(self):
        for surface in ('wet', 'unknown'):
            b = record_demo(self.folder, after=self.a, aim=self.aim, change='damping', surface=surface)
            result = compare(self.a, b, self.aim)
            self.assertEqual(result['observation'], 'not_assessed')
            self.assertEqual(result['after']['surface'], surface)
            self.assertIsInstance(result['delta_ns'], int)

    def test_copy_self_unlinked_lookalike_or_missing_provenance_cannot_be_the_next_session(self):
        another = record_demo(self.folder)
        renamed = self.folder / 'copy.sqlite3'
        shutil.copy(self.a, renamed)
        for candidate in (self.a, renamed, another, ordinary_pair(self.folder)):
            with self.subTest(candidate=candidate.name), self.assertRaises((ValueError, RecordingError)):
                compare(self.a, candidate, self.aim)
        with self.assertRaises(ValueError):
            compare(another, self.b, self.aim)
        other_aim = self.folder / 'other.json'
        save_aim(self.a, 2, other_aim)
        with self.assertRaises(ValueError):
            compare(self.a, self.b, other_aim)

    def test_saved_aim_cannot_claim_other_evidence_or_unknown_revision(self):
        path = self.folder / 'changed.json'
        path.touch(mode=0o600)
        original = json.loads(self.aim.read_text())
        for change in ({'schema': 'glt.goal/9'}, {'sector': True}, {'sector': 2}, {'approved': True},
                       {'before': original['before'] | {'spread_ns': 1}}):
            with self.subTest(change=change):
                path.write_text(json.dumps(original | change))
                with self.assertRaises(ValueError):
                    compare(self.a, self.b, path)
        path.write_text(self.aim.read_text().replace('"sector":', '"sector":1,"sector":'))
        with self.assertRaises(ValueError):
            compare(self.a, self.b, path)

    def test_old_source_is_never_used_as_a_cached_result_after_deletion_or_revision(self):
        a = Path(shutil.copy(self.a, self.folder))
        with closing(sqlite3.connect(a)) as db, db:
            db.execute('UPDATE sample SET raw=raw+1 WHERE rowid=1')
        with self.assertRaises((ValueError, RecordingError)):
            compare(a, self.b, self.aim)
        a.unlink()
        message = self.command('compare', '--before', a, '--after', self.b, '--aim', self.aim, expected=2)
        self.assertNotIn(a.name, message)
        trash = self.folder / '.glt-trash'
        trash.mkdir(mode=0o700)
        for path in (self.a, self.b):
            trashed = Path(shutil.copy(path, trash))
            with self.assertRaises((ValueError, RecordingError)):
                compare(trashed if path == self.a else self.a, trashed if path == self.b else self.b, self.aim)

    def test_wrong_driver_profile_car_and_setup_are_not_comparable(self):
        orig = inspect_session(self.b)['snapshot']
        for change in ({'vehicle_id': 'other'}, {'analysis_profile': None}, {'setup_revision': 20},
                       {'goal_context': orig['goal_context'] | {'operator': 'other'}},
                       {'goal_context': orig['goal_context'] | {'schema': 'glt.goal-context/2'}}):
            b = Path(shutil.copy(self.b, self.folder))
            with closing(sqlite3.connect(b)) as db, db:
                db.execute('UPDATE session SET snapshot=?', (json.dumps(orig | change),))
            with self.subTest(change=change), self.assertRaises((RecordingError, ValueError)):
                compare(self.a, b, self.aim)

    def test_bad_sector_quality_is_not_filled_from_the_other_sector_or_generator(self):
        laps = demo_laps()
        speed = laps[0].channels['speed_kmh']
        points = list(speed.samples)
        points[20] = replace(points[20], value=None, quality='lost')
        laps[0].channels['speed_kmh'] = Series(points, speed.max_gap_ns)
        context = inspect_session(self.b)['snapshot']['goal_context']
        b = _record_pair(self.folder, laps, setup_revision=2, goal_context=context)
        with self.assertRaisesRegex(ValueError, 'sector unavailable'):
            compare(self.a, b, self.aim)
        output = self.folder / 'bad.json'
        self.command('save', '--session', b, '--sector', '1', '--output', output, expected=2)
        self.assertFalse(output.exists())

    def test_private_aim_is_exclusive_and_never_read_through_a_link(self):
        output = self.folder / 'goal.json'
        output.touch(mode=0o600)
        output.write_text('private')
        self.command('save', '--session', self.a, '--sector', '1', '--output', output, expected=2)
        self.assertEqual(output.read_text(), 'private')
        output.write_bytes(self.aim.read_bytes())
        output.chmod(0o644)
        link = self.folder / 'link.json'
        link.symlink_to(self.aim)
        for path in (output, link):
            self.command('compare', '--before', self.a, '--after', self.b, '--aim', path, expected=2)
        for args in (('--change', 'tyres'), ('--after', self.a, '--aim', self.aim),
                     ('--after', self.a, '--change', 'tyres'), ('--after', self.a, '--aim', self.aim, '--change', 'custom')):
            self.command('demo', '--record-dir', self.folder, *args, expected=2)
        self.assertEqual(set(self.folder.iterdir()), {output, link})

    def test_end_to_end_cli_reopens_aim_for_final_sector(self):
        a = Path(self.command('demo', '--record-dir', self.folder))
        aim = self.folder / 'aim.json'
        text = self.command('save', '--session', a, '--sector', '3', '--output', aim)
        self.assertIn('S3', text)
        self.assertEqual(aim.stat().st_mode & 0o777, 0o600)
        b = Path(self.command('demo', '--record-dir', self.folder, '--after', a, '--aim', aim, '--change', 'tyres'))
        self.assertNotEqual(a, b)
        text = self.command('compare', '--before', a, '--after', b, '--aim', aim)
        for label in ('S3', 'L3', 'L4', 'tyres', 'spread', 'B - A', 'UNKNOWN', 'cause'):
            self.assertIn(label, text)
        self.assertIn('B - A -0.753692509 s', text)
        self.assertNotIn('improved', text)
        self.assertEqual(set(self.folder.iterdir()), {a, aim, b})
