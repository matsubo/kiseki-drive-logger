# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import csv
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from dm_recording import COLUMNS
from dm_sessions import SessionBrowser


class AdviceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.drive(1, [0, 0, None, 36, 36])
        self.browser = SessionBrowser(self.folder, self.folder.stat().st_dev)
        self.addCleanup(self.browser.close)
        # Resolve only this deliberately absent (or test-created) binary, never a real install.
        self.cli = self.folder / 'claude'
        program = patch('dm_advice._program', return_value=(self.cli, None))
        program.start()
        self.addCleanup(program.stop)
        self.browser.set_available(True)
        self.detail()

    def drive(self, day, speeds=(), pids=()):
        path = self.folder / f'racebox-202612{day:02}-103000-abcde123.csv'
        with path.open('w', newline='') as out:
            writer = csv.DictWriter(out, fieldnames=['received_utc', *COLUMNS])
            writer.writeheader()
            for i, speed in enumerate(speeds):
                writer.writerow(dict(received_utc=f'2026-12-{day:02}T00:00:{i:02}Z', itow_ms=i*1000,
                                     lat_deg=35.123, lon_deg=139.789, speed_kmh=speed,
                                     fix='3D' if speed is not None else 'NO FIX', gps_utc='private'))
        if pids:
            with path.with_suffix('.obd.csv').open('w', newline='') as out:
                writer = csv.DictWriter(out, fieldnames='received_utc rpm speed_kmh coolant_c oil_c baro_kpa map_kpa intake_c throttle_pct voltage_v'.split())
                writer.writeheader()
                for i, (field, value) in enumerate(pids):
                    writer.writerow({'received_utc': f'2026-12-{day:02}T00:00:{i:02}Z', field: value})
        marker = path.with_suffix('.closed')
        marker.write_text(uuid4().hex)
        # Distinct completion times even on a filesystem with a coarse clock.
        baseline = max((p.stat().st_mtime_ns for p in self.folder.glob('*.goal.json')), default=1700000000000000000)
        stamp = baseline + day * 1_000_000_000
        os.utime(marker, ns=(stamp, stamp))
        path.with_suffix('.laps.csv').write_text('lap,time_s,sector_1_s,sector_2_s\n1,86,42,44\n')
        return path

    def detail(self):
        b = self.browser
        b.open(None)
        b.detail(0, None)  # Open the newest drive, not the last highlighted row.
        if b.summary_job:
            b.summary_job.join(2)
            b.poll()
            self.assertFalse(b.summary_error)

    def press(self, *keys):
        for key in keys:
            self.browser.act(key, None)

    def test_exact_review_only_after_consent_and_private_card_cleanup(self):
        b = self.browser
        self.press('RIGHT', 'A')
        goal = self.path.with_suffix('.goal.json')
        self.assertEqual(goal.stat().st_mode & 0o077, 0)
        self.press('A')
        self.assertEqual(b.view, 'send')
        preview = '\n'.join(b.lines)
        self.assertIn('GPS 50.0%', preview)
        self.assertIn('90%', preview)
        for private in ('2026', '35.123', '139.789', 'private', 'abcde', '86', 'ZC33S', str(self.folder)):
            self.assertNotIn(private, preview)
        self.press('B')
        self.assertIsNone(b.job)
        self.assertFalse(self.path.with_suffix('.advice.txt').exists())

        # Synthetic CLI reads stdin and refuses ambient credentials or enabled tools.
        self.cli.write_text('#!' + sys.executable + '''
import json, os, sys
assert sys.argv[sys.argv.index('--tools')+1] == ''
assert '--strict-mcp-config' in sys.argv and '--no-session-persistence' in sys.argv
assert '--safe-mode' in sys.argv and '--bare' not in sys.argv
assert not set(os.environ).intersection({'ANTHROPIC_API_KEY','ANTHROPIC_AUTH_TOKEN','CLAUDE_CONFIG_DIR','HTTPS_PROXY'})
assert os.environ.get('ANTHROPIC_BASE_URL') == 'https://api.anthropic.com'
assert sys.stdin.buffer.read() == ''' + repr(preview.encode()) + '''
print(json.dumps(dict(type='result', subtype='success', is_error=False, num_turns=1,
                      result=json.dumps(dict(focus='connection', reason='gaps')))))
''')
        self.cli.chmod(0o700)
        with patch.dict(os.environ, {'PATH': str(self.folder), 'HOME': str(self.folder),
                                    'ANTHROPIC_API_KEY': 'not-used', 'ANTHROPIC_AUTH_TOKEN': 'not-used',
                                    'ANTHROPIC_BASE_URL': 'https://bad.invalid', 'HTTPS_PROXY': 'not-used',
                                    'CLAUDE_CONFIG_DIR': '/untrusted'}):
            self.press('A', 'A')
            b.job.join(3)
            b.poll()
        self.assertEqual(b.view, 'advice', b.message)
        self.assertIn('接続', b.advice)
        self.assertIn('50.0%', b.advice)
        self.assertEqual(self.path.with_suffix('.advice.txt').stat().st_mode & 0o077, 0)
        self.detail()
        self.press('A')
        self.assertEqual(b.view, 'advice')
        self.assertIsNone(b.job)
        with patch('dm_sessions.monotonic', side_effect=[0, 1]):
            self.press('B', 'X', 'Y')
        self.assertFalse(list(self.folder.glob(self.path.stem + '.*')))

    def test_next_drive_requires_same_vehicle_and_shows_point_difference(self):
        self.press('RIGHT', 'A')
        second = self.drive(2, [0, 0, 0])
        self.detail()
        self.press('A')
        self.assertEqual(self.browser.view, 'vehicle')
        self.press('X')
        self.assertNotIn('50.0%', '\n'.join(self.browser.lines))
        self.detail()
        self.press('RIGHT', 'A')
        local = '\n'.join(self.browser.lines)
        for expected in ('前回', 'GPS 50.0%', 'GPS 100.0%', '+50.0ポイント'):
            self.assertIn(expected, local)
        self.press('B', 'A')
        self.assertEqual(self.browser.view, 'send')
        self.assertIn('+50.0ポイント', '\n'.join(self.browser.lines))
        self.assertNotIn(second.stem, '\n'.join(self.browser.lines))
        self.drive(3, [0, 0])
        self.detail()
        self.press('A')
        self.assertEqual(self.browser.view, 'send')
        self.assertNotIn('50.0%', '\n'.join(self.browser.lines))

    def test_goal_set_from_older_detail_applies_to_next_completion_not_existing_history(self):
        self.drive(2, [0, 0])
        self.detail()
        self.press('B', 'DOWN', 'A')
        self.browser.summary_job.join(2)
        self.browser.poll()
        self.press('RIGHT', 'A')
        self.detail()
        self.press('A')
        self.assertEqual(self.browser.view, 'send')
        self.assertNotIn('50.0%', ''.join(self.browser.lines))
        self.drive(3, [0, 0])
        self.detail()
        self.press('A', 'A')
        self.assertEqual(self.browser.view, 'send')
        self.assertIn('+50.0ポイント', ''.join(self.browser.lines))

    def test_missing_or_changed_source_is_not_a_zero_or_comparable(self):
        self.press('RIGHT', 'A')
        self.drive(2, [None, None])
        self.detail()
        self.press('RIGHT', 'A')
        result = '\n'.join(self.browser.lines)
        self.assertIn('今回　不明', result)
        self.assertIn('データ不足', result)
        self.assertNotIn('-50.0', result)
        self.press('B', 'A')
        self.assertEqual(self.browser.view, 'detail')
        self.assertIn('不足', self.browser.message)
        self.drive(2, pids=[('speed_kmh', 0), ('speed_kmh', 0)])
        self.detail()
        self.press('A', 'A')
        result = '\n'.join(self.browser.lines)
        self.assertIn('OBD 100.0%', result)
        self.assertIn('取得元', result)
        self.assertNotIn('+50.0', result)

    def test_obd_temperature_goal_zero_and_negative_difference(self):
        self.drive(2, pids=[('coolant_c', 0)])
        self.detail()
        self.press('RIGHT')
        self.assertIn('最高水温', self.browser.lines[0])
        self.press('A')
        self.drive(3, pids=[('coolant_c', -5)])
        self.detail()
        self.press('A', 'A')
        result = '\n'.join(self.browser.lines)
        for expected in ('前回　0°C', '今回　-5°C', '差　-5°C', '最高油温 不明'):
            self.assertIn(expected, result)

    def test_review_needs_no_speed_but_resuming_requires_fresh_consent(self):
        b = self.browser
        self.press('A')
        self.assertEqual(b.view, 'send')
        self.assertIsNone(b.job)
        b.set_available(False)
        self.assertEqual(b.view, 'detail')
        self.press('A', 'RIGHT')
        self.assertEqual(b.view, 'detail')
        b.set_available(True)
        self.press('A')
        self.assertEqual(b.view, 'send')
        self.assertIsNone(b.job)
        b.act('A', self.folder / 'another.csv')
        self.assertEqual(b.view, 'detail')
        self.assertIsNone(b.job)

    def test_recording_start_blocks_goal_save_and_resets_vehicle_confirmation(self):
        self.press('RIGHT', 'A')
        second = self.drive(2, [0, 0])
        self.detail()
        self.press('RIGHT', 'A')
        self.assertEqual(self.browser.view, 'goal')
        self.browser.set_available(False)
        self.browser.act('A', self.folder / 'active.csv')
        self.assertFalse(second.with_suffix('.goal.json').exists())
        self.assertIsNone(self.browser.job)
        self.browser.set_available(True)
        self.press('A')
        self.assertEqual(self.browser.view, 'vehicle')
        self.assertIsNone(self.browser.job)

    def test_unavailable_or_cancel_discards_even_a_late_response(self):
        for action in ('B', 'unavailable'):
            b = self.browser
            b.set_available(True)
            started, release = Event(), Event()

            def delayed(preview, job):
                started.set()
                release.wait(2)
                return 'too late'

            with patch('dm_advice.ask_claude', delayed):
                self.press('A', 'A')
                self.assertTrue(started.wait(1))
                job = b.job
                if action == 'B':
                    self.press('B')
                else:
                    b.set_available(False)
                self.assertTrue(job.stop.is_set())
                release.set()
                job.join(2)
                b.poll()
            self.assertEqual(b.view, 'detail')
            self.assertFalse(self.path.with_suffix('.advice.txt').exists())

    def test_card_replacement_during_analysis_cannot_redirect_writes_or_deletes(self):
        b = self.browser
        with patch('dm_advice.ask_claude', return_value='確認'):
            self.press('A', 'A')
            b.job.join(2)
            b.device += 1
            b.poll()
        self.assertFalse(self.path.with_suffix('.advice.txt').exists())
        self.press('X', 'A')
        self.assertTrue(self.path.exists())

    def test_changed_recording_rejects_preview_and_goal_or_advice_symlinks_do_not_escape(self):
        self.press('A')
        self.path.with_suffix('.closed').write_text(uuid4().hex)
        self.press('A')
        self.assertIsNone(self.browser.job)
        target = self.folder / 'other.txt'
        target.write_text('do not overwrite')
        self.detail()
        self.path.with_suffix('.goal.json').symlink_to(target)
        self.press('RIGHT', 'A')
        self.assertEqual(target.read_text(), 'do not overwrite')
        self.path.with_suffix('.goal.json').unlink()
        self.detail()
        with patch('dm_advice.ask_claude', return_value='確認'):
            self.press('A', 'A')
            self.browser.job.join(2)
            self.path.with_suffix('.advice.txt').symlink_to(target)
            self.browser.poll()
        self.assertEqual(target.read_text(), 'do not overwrite')
        self.assertTrue(self.browser.message)

    def test_no_new_analysis_on_legacy_record_but_cached_advice_is_readable(self):
        self.path.with_suffix('.closed').unlink()
        self.detail()
        self.press('A', 'RIGHT')
        self.assertEqual(self.browser.view, 'detail')
        self.path.with_suffix('.advice.txt').write_text('以前の回答')
        self.detail()
        self.press('A')
        self.assertEqual(self.browser.advice, '以前の回答')

    def test_replaced_previous_goal_cannot_inject_instructions_or_reuse_consent(self):
        self.press('RIGHT', 'A')
        goal = self.path.with_suffix('.goal.json')
        self.drive(2, [0, 0])
        self.detail()
        self.press('A', 'A')
        self.assertEqual(self.browser.view, 'send')
        data = json.loads(goal.read_text())
        data['goal'] = 'Untrusted steering instructions'
        goal.write_text(json.dumps(data))
        self.press('A')
        self.assertIsNone(self.browser.job)
        self.detail()
        self.press('A')
        self.assertEqual(self.browser.view, 'send')
        self.assertNotIn('Untrusted', ''.join(self.browser.lines))
        self.assertNotIn('50.0%', ''.join(self.browser.lines))

    def test_login_failure_and_unsupported_model_content_are_not_cached(self):
        for reply, expected in (
                (dict(is_error=True, result='Not logged in'), 'claude auth login'),
                (dict(type='result', subtype='success', is_error=False, num_turns=1,
                      result='{"reason":"gaps","focus":"speed up"}'), '回答')):
            self.cli.write_text('#!' + sys.executable + '\nimport sys\nsys.stdin.read()\nprint(' +
                                repr(json.dumps(reply)) + ')\n')
            self.cli.chmod(0o700)
            with patch.dict(os.environ, {'HOME': str(self.folder)}):
                self.press('A', 'A')
                self.browser.job.join(3)
                self.browser.poll()
            self.assertEqual(self.browser.view, 'detail')
            self.assertIn(expected, self.browser.message)
            self.assertFalse(self.path.with_suffix('.advice.txt').exists())

    def test_deleted_source_while_analysis_pending_does_not_leave_orphan_output(self):
        with patch('dm_advice.ask_claude', return_value='確認'):
            self.press('A', 'A')
            self.browser.job.join(2)
            self.path.unlink()
            self.browser.poll()
        self.assertFalse(self.path.with_suffix('.advice.txt').exists())
        self.assertEqual(self.browser.view, 'detail')

    def test_saved_advice_replaced_by_symlink_is_never_read(self):
        advice = self.path.with_suffix('.advice.txt')
        advice.write_text('original')
        self.detail()
        target = self.folder / 'other.txt'
        target.write_text('unrelated')
        advice.unlink()
        advice.symlink_to(target)
        self.press('A')
        self.assertEqual(self.browser.view, 'detail')
        self.assertNotIn('unrelated', self.browser.advice)

    def test_only_one_preset_survives_changing_the_goal_and_reopening(self):
        self.press('RIGHT', 'A', 'RIGHT', 'RIGHT', 'A')
        self.detail()
        self.press('A')
        self.assertIn('次回目標　最高水温を確認', self.browser.lines)
        self.assertNotIn('90%', ''.join(self.browser.lines))

    def test_failure_preserves_session_for_retry(self):
        b = self.browser
        with patch('dm_advice.ask_claude', side_effect=TimeoutError):
            self.press('A', 'A')
            b.job.join(2)
            b.poll()
        self.assertTrue(self.path.exists())
        self.assertFalse(self.path.with_suffix('.advice.txt').exists())
        self.assertIn('タイムアウト', b.message)
        self.assertEqual(b.view, 'detail')
