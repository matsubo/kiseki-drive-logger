# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Independent expectations for the relative Q87 worksheet, never release evidence."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from glt.measurement import assess


FIXTURE = Path(__file__).parent / 'fixtures' / 'q87-synthetic.json'


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.sheet = json.loads(FIXTURE.read_text())

    def rows(self, item):
        return [trial['data'] for trial in self.sheet['trials'] if trial['item'] == item]

    def item(self, name):
        return assess(self.sheet)['items'][name]

    def test_startup_needs_both_inputs_ui_compares_the_same_window(self):
        cold, warm = self.item('startup')['trials']
        self.assertEqual((cold['boot'], cold['ready_s'], cold['fix_wait_s'], cold['storage_check_s']),
                         ('cold', 3.5, 3, 1))
        self.assertEqual((warm['boot'], warm['ready_s']), ('restart', 1.5))
        ui = self.item('ui')['trials'][0]
        self.assertEqual((ui['record']['fps'], ui['web']['fps'], ui['fps_change']), (30, 20, -10))
        self.assertEqual(ui['record']['latencies_ms'], [20, 10])
        self.assertEqual(ui['web']['latencies_ms'], [40, None])
        self.assertEqual(ui['web']['not_shown'], 1)
        self.rows('startup')[0]['fix_ms'] = None
        self.assertIsNone(self.item('startup')['trials'][0]['ready_s'])

    def test_ui_requires_real_distinct_frames_and_causal_button_times(self):
        record = self.rows('ui')[0]['record']
        original = deepcopy(record)
        for values in ({'frames_ms': [30, 30, 80]}, {'buttons': [[80, 0]]},
                       {'buttons': [[1, 3]]}, {'frames_ms': [30, 60, 100]}):
            record.update(original | values)
            with self.assertRaises(ValueError):
                assess(self.sheet)

    def test_timing_uses_independent_intervals_only_for_the_same_valid_lap(self):
        timing = self.item('timing')
        self.assertEqual([t['error_ms'] for t in timing['trials']], [-3, 5])
        self.assertEqual([t['absolute_ms'] for t in timing['trials']], [3, 5])
        self.assertEqual(timing['spread_ms'], 8)
        ref = self.rows('timing')[1]['reference']
        for key, bad in [('run', 'B'), ('line', 2), ('direction', 'cw'), ('lap', 99), ('valid', False), ('closed', False)]:
            with self.subTest(key=key):
                original, ref[key] = ref[key], bad
                result = self.item('timing')
                self.assertEqual(result['measured'], 1)
                self.assertEqual(len(result['excluded']), 1)
                self.assertIsNone(result['spread_ms'])
                ref[key] = original

    def test_loss_uses_sequences_not_counts_and_preserves_holes(self):
        lost = self.item('loss')['trials'][0]
        self.assertEqual((lost['selected'], lost['lost'], lost['loss_ms']), (5, 1, 40))
        stream = self.rows('loss')[0]
        stream['input'] = ['save', 'save', 'save', 'gap', 'invalid', 'thinned', 'off', 'save', 'save']
        stream['reread'] = [1, 4, 6, 8, 8]
        result = self.item('loss')['trials'][0]
        self.assertEqual((result['lost'], result['loss_ms'], result['unexpected'], result['duplicates']), (3, 120, 2, 1))
        self.assertEqual(result['runs_ms'], [80, 40])
        self.assertEqual([result[key] for key in ('gap', 'invalid', 'thinned', 'off')], [1] * 4)
        self.assertIn('unexplained_loss', assess(self.sheet)['blockers'])

    def test_no_selected_frames_is_not_a_loss_free_recording(self):
        self.rows('loss')[0].update(input=['gap', 'off', 'invalid'], reread=[])
        result = self.item('loss')
        self.assertEqual(result['status'], 'unmeasured')
        self.assertIsNone(result['excluded'][0]['loss_rate'])
        self.assertEqual(result['excluded'][0]['reason'], 'no_selected_frames')

    def test_timing_repetitions_do_not_pool_different_gate_definitions(self):
        for side in self.rows('timing')[1].values():
            side['line'] = 2
        self.assertIsNone(self.item('timing')['spread_ms'])

    def test_reconnect_includes_timeouts_and_ignores_cached_or_invalid_values(self):
        result = self.item('reconnect')
        self.assertEqual((result['successes'], result['attempts'], result['rate']), (2, 3, 2/3))
        self.assertEqual([r['fresh_s'] for r in result['trials']], [0.25, 1, None])
        data = self.rows('reconnect')[0]
        data['samples_ms'] = [[50, 200, True], [200, 250, False], [250, 900, True], [1001, 1001, True]]
        self.assertEqual(self.item('reconnect')['successes'], 1)
        data.update(link_ms=None, samples_ms=[])
        self.assertIsNone(self.item('reconnect')['trials'][0]['link_s'])
        self.assertEqual(self.item('reconnect')['attempts'], 3)

    def test_recovery_detects_damaged_commits_and_lap_left_valid(self):
        normal, cut = self.item('recovery')['trials']
        self.assertEqual((normal['mode'], normal['lost']), ('shutdown', 0))
        self.assertEqual((cut['mode'], cut['read_s'], cut['committed'], cut['last_reread'], cut['loss_ms']),
                         ('cut', 1.25, 3, 3, 80))
        self.assertNotIn('unexplained_loss', cut['alerts'])
        self.rows('recovery')[1].update(reread=[1, 2, 3, 5])
        self.assertIn('unexplained_loss', self.item('recovery')['trials'][1]['alerts'])
        self.rows('recovery')[1].update(reread=[1, 3], lap_after='COMPLETE')
        reasons = assess(self.sheet)['blockers']
        self.assertIn('committed_loss', reasons)
        self.assertIn('unfinished_lap_not_invalidated', reasons)
        self.rows('recovery')[1].update(read_ms=None, reread=[], lap_after=None)
        self.assertIsNone(self.item('recovery')['trials'][1]['lost'])
        self.assertIn('recovery_unreadable', assess(self.sheet)['blockers'])

    def test_battery_keeps_conditions_and_does_not_pool_unmatched_runs(self):
        trial = self.item('battery')['trials'][0]
        self.assertEqual((trial['minutes'], trial['drop_points'], trial['brightness_pct']), (90, 25, 60))
        self.rows('battery')[0]['end_pct'] = 100
        with self.assertRaises(ValueError):
            assess(self.sheet)

    def test_evidence_rejects_equal_numbers_from_wrong_lap_and_reports_each_mismatch(self):
        ai = self.item('evidence')
        self.assertEqual((ai['matches'], ai['targets'], ai['rate'], ai['errors']), (1, 2, .5, {'lap': 1}))
        self.rows('evidence')[0]['cited'].update(run='B', calculation=2, sector=2, value_ms=10)
        ai = self.item('evidence')
        self.assertEqual(ai['matches'], 0)
        self.assertEqual(ai['errors'], {'lap': 1, 'run': 1, 'calculation': 1, 'sector': 1, 'value_ms': 1})
        self.rows('evidence')[0]['cited'] = None
        self.assertEqual(self.item('evidence')['errors'], {'lap': 1, 'missing': 1})

    def test_no_trials_is_unknown_not_success_or_zero_percent(self):
        self.sheet['trials'] = []
        report = assess(self.sheet)
        for key in ('reconnect', 'evidence'):
            self.assertIsNone(report['items'][key]['rate'])
        self.assertEqual(len(report['items']), 8)
        self.assertTrue(all(item['status'] == 'unmeasured' for item in report['items'].values()))
        self.assertEqual(report['missing_issues'], [1, 2, 3, 4])

    def test_input_class_or_incident_claims_cannot_grant_approval(self):
        for phase in ('synthetic', 'preliminary', 'acceptance'):
            self.sheet['phase'] = phase
            report = assess(self.sheet)
            self.assertEqual(report['phase'], phase)
            self.assertEqual(report['decision'], 'HOLD')
            self.assertIn('thresholds_unapproved', report['blockers'])
            self.assertIn('hardware_evidence_unverified', report['blockers'])
            self.assertTrue(all(item['threshold'] == 'unknown' for item in report['items'].values()))
        for reason in ('original_damaged', 'unexplained_loss', 'mistiming', 'unauthorized_send', 'public_road_timing'):
            self.sheet['incidents'] = [{'issue': 3, 'reason': reason}]
            self.assertIn(reason, assess(self.sheet)['blockers'])

    def test_strict_input_rejects_mixed_phases_pass_flags_and_private_text(self):
        for extra in ({'phase': 'preliminary'}, {'pass': True}, {'approved': True}, {'notes': 'private'}):
            self.sheet['trials'][0].update(extra)
            with self.assertRaises(ValueError):
                assess(self.sheet)
            self.sheet['trials'][0].pop(next(iter(extra)))
        self.sheet['trials'][0]['data']['fix_ms'] = [0, 1742000000000]
        with self.assertRaises(ValueError):
            assess(self.sheet)
        self.sheet['trials'][0]['data']['fix_ms'] = [500, 3500]
        self.sheet['trials'].append(deepcopy(self.sheet['trials'][0]))
        with self.assertRaises(ValueError):
            assess(self.sheet)

    def test_cli_emits_only_report_and_rejects_bad_json_without_echoing_paths(self):
        cmd = [sys.executable, '-m', 'glt.measurement']
        result = subprocess.run([*cmd, FIXTURE], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), assess(self.sheet))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'PRIVATE.json'
            valid = json.dumps(self.sheet)
            for bad in ('{"schema":"PRIVATE"}', valid.replace('"phase":', '"phase":"acceptance","phase":'),
                        '{"x":NaN}', '[]',
                        json.dumps(self.sheet | {'thresholds': [True]*8}),
                        json.dumps(self.sheet | {'product_revision': True})):
                path.write_text(bad)
                result = subprocess.run([*cmd, path], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertNotIn('PRIVATE', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                self.assertEqual(path.read_text(), bad)
