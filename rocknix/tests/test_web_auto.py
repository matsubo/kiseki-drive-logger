# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import redirect_stdout
import csv
from datetime import datetime, timedelta, timezone
import gzip
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from dm_sessions import SessionBrowser, exclude_auto, mark_sent, unsent
from dm_web import WebPanel
from dm_web_api import Device, Exists, Target, WebError
from dm_web_auto import (CIRCUIT_GRACE, FORMATS, FIRST_RETRY, GRACE, MAPLESS, MAPLESS_NOTE, MAX_RETRY, PERIOD, RUN_ATTEMPTS, TERMS_RETRY,
                         UNRECOVERED, AutoSender)
from dm_web_display import draw
from dm_web_credential import Credential
from dm_web_legacy import AutoKey

AUTO_FORMATS = FORMATS[1:]
from test_web_api import Reply


HEADER = ('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,heading_deg,'
          'hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n')
ROWS = ('2000-01-02T00:00:00.100000Z,30,3D,9,35.1,139.2,0,50,0,1,1,0,0,1,0,0,0,2000-01-02 00:00:00.030000+00:00\n'
        '2000-01-02T00:00:01.100000Z,1030,3D,9,35.2,139.3,0,60,0,1,1,0,0,1,0,0,0,2000-01-02 00:00:01.030000+00:00\n')
OBD = ('received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v\n'
       '2000-01-02T00:00:00.120000Z,,,90,,,,,,\n')


def receipt():
    return dict(id=str(uuid4()), duplicate=False, visibility='private', pb_eligible=False)


FIXTURES = Path(__file__).parent / 'fixtures'


def link(config, token, target):
    """A linked handheld: the one Web credential with its bearer and approved target."""
    credential = Credential(config)
    if not credential.load():
        credential.create()
    credential.save(token)
    credential.remember(target)
    return credential


OLD_NAMES = 'glt.device-recording/1', 'glt.device-recording/2'
NEW_NAMES = 'kiseki.recording/1', 'kiseki.recording/2'


class FakeDevice:
    """The Device surface used by the worker. Outcomes: None accepts, an exception fails."""

    def __init__(self):
        self.sent, self.outcomes = [], []
        self.supports_summary = self.supports_auto = True
        self.supports_v2 = self.supports_replace = False
        self.visibility = self.files = self.on_lost = None
        self.more = ()
        self.max_request_bytes, self.max_decoded_bytes, self.max_values = 8388608, 67108864, None
        self.names = OLD_NAMES
        self.uploads = []
        self.retry_at = self.busy_at = self.probes = 0
        self.delay = 0
        self.probe_error = None
        self.failing = {}  # session_id -> exception raised on every attempt
        self.recheck_error = self.on_send = None
        self.rechecks = 0

    def update_speed(self, speed):
        pass

    def refuse_names(self):
        before, self.names = self.names, OLD_NAMES
        return before != self.names

    def probe(self, stop):
        self.probes += 1
        if self.probe_error is not None:
            raise self.probe_error

    def recheck(self, key, target, stop):
        self.rechecks += 1
        if self.recheck_error is not None:
            raise self.recheck_error

    def send(self, key, target, body, stop, *, consent, recheck=True, replace=None, drive_id=None, sent=None):
        assert consent == 'standing' and recheck is False and replace is None  # The worker rechecks itself.
        if self.on_send:
            self.on_send()
        if self.delay:
            stop.wait(self.delay)
        self.sent.append((json.loads(body), target, key.token))
        if json.loads(body)['session_id'] in self.failing:
            raise self.failing[json.loads(body)['session_id']]
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        return receipt()

    def upload(self, key, target, prepared, stop, *, consent, recheck=True, replace=None, drive_id=None, resume=None, sent=None):
        assert consent == 'standing' and recheck is False and replace is None and resume is not None
        self.uploads.append(prepared)
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            if getattr(outcome, 'reason', None) == 'v2_not_enabled':
                self.supports_v2 = False  # As Device does: v1 from here on.
            raise outcome
        return receipt()


class AutoTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name) / 'config'
        self.logs = Path(folder.name) / 'logs'
        self.logs.mkdir()
        self.now = 0
        self.device = FakeDevice()
        self.auto = AutoSender(self.config, self.device, clock=lambda: self.now, grace=0)
        self.addCleanup(self.auto.close)
        self.token = secrets.token_urlsafe(32)
        self.target = Target('driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))

    def recording(self, stamp, closed=True):
        path = self.logs / f'racebox-{stamp}-abcd1234.csv'
        path.write_text(HEADER + ROWS)
        path.with_suffix('.obd.csv').write_text(OBD)
        if closed:
            path.with_suffix('.closed').write_text(uuid4().hex)
        return path

    def enable(self, choice='detail', active=None):
        link(self.config, self.token, self.target)
        self.auto.enable(choice)
        self.auto.update(None, self.logs, None, active)

    def test_off_sends_nothing_and_keeps_the_link(self):
        self.recording('20000102-000000')
        self.auto.update(None, self.logs, None, None)
        link(self.config, self.token, self.target)
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertFalse(self.device.sent or self.device.probes)
        self.assertTrue(Credential(self.config).load())
        self.assertEqual(self.auto.status, ('', False))

    def test_each_format_sends_exactly_the_permitted_fields(self):
        for choice in AUTO_FORMATS:
            with self.subTest(choice=choice):
                for path in self.logs.iterdir():
                    path.unlink()
                path = self.recording('20000102-000000')
                self.device.sent.clear()
                self.enable(choice)
                self.auto.step()
                (body, target, token), = self.device.sent
                self.assertEqual((target, token), (self.target, self.token))
                self.assertIs(body['consent'], True)  # The reviewed bytes; Device swaps in standing consent.
                self.assertEqual(body['session_id'], path.with_suffix('.closed').read_text())
                session = body['session']
                kind = json.loads(path.with_suffix('.web.jsonl').read_text())
                # What the Web now holds, for 詳細で送り直す (thinned v1 here: no v2 on this Web).
                held = ({'schema': 'kiseki.drive-summary/1'} if choice == 'summary' else
                        {'schema': 'glt.device-recording/1', 'position': choice != 'detail', 'utc': choice == 'full',
                         'stride': 1})
                self.assertEqual({k: v for k, v in kind.items() if k not in ('id', 'duplicate', 'sent_utc')},
                                 {'kind': 'summary' if choice == 'summary' else 'detail', **held})
                if choice == 'summary':
                    self.assertEqual(session['schema'], 'kiseki.drive-summary/1')
                    self.assertNotIn('samples', session)
                    self.assertEqual(kind['kind'], 'summary')
                    continue
                self.assertEqual(kind['kind'], 'detail')
                channels = {s['channel'] for s in session['samples']}
                stamps = [s['gps_utc_ns'] for s in session['samples'] if s['gps_utc_ns'] is not None]
                self.assertEqual('lat_deg' in channels and 'lon_deg' in channels, choice in ('position', 'full'))
                self.assertEqual(bool(stamps), choice == 'full')

    def test_only_closed_unsent_inactive_sessions_oldest_first(self):
        newest = self.recording('20000103-000000')
        oldest = self.recording('20000101-000000')
        middle = self.recording('20000102-000000')
        self.recording('20000104-000000', closed=False)
        sent = self.recording('20000100-000000')
        sent.with_suffix('.web.jsonl').write_text('{"kind":"excerpt"}\n')
        self.enable('detail', active=middle)
        self.auto.step()
        ids = [body['session_id'] for body, _, _ in self.device.sent]
        self.assertEqual(ids, [p.with_suffix('.closed').read_text() for p in (oldest, newest)])
        self.assertEqual(unsent(self.logs, None, middle), [])
        self.assertEqual(unsent(self.logs), [middle])

    def test_a_web_refusing_v2_to_this_owner_gets_the_same_run_in_v1_and_auto_send_stays_on(self):
        path = self.recording('20000102-000000')
        self.enable('position')
        self.device.supports_v2 = True
        self.device.outcomes = [WebError('x', 'v2_not_enabled')]
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertEqual(len(self.device.uploads), 1)
        (body, _, _), = self.device.sent  # The same pass, v1.
        self.assertEqual(body['session_id'], path.with_suffix('.closed').read_text())
        self.assertEqual(json.loads(path.with_suffix('.web.jsonl').read_text())['schema'], 'glt.device-recording/1')
        self.assertEqual((self.auto.choice, self.auto.state), ('position', 'idle'))
        self.assertFalse(path.with_suffix('.noauto').exists())

    def test_no_network_backs_off_exponentially_then_succeeds(self):
        path = self.recording('20000102-000000')
        self.enable()
        self.device.outcomes = [OSError(), WebError('x', 'server'), WebError('x', 'limited'), None]
        delays = [self.auto.step() for _ in range(3)]
        self.assertEqual(delays, [FIRST_RETRY, FIRST_RETRY * 2, FIRST_RETRY * 4])
        self.assertEqual(self.auto.state, 'waiting')
        self.assertFalse(path.with_suffix('.web.jsonl').exists())
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertEqual(self.auto.status, ('自動送信 待機中', False))
        self.assertTrue(path.with_suffix('.web.jsonl').exists())
        self.assertEqual(self.auto.receipts.get_nowait()[:2], (path, 'detail'))
        self.recording('20000103-000000')
        self.device.outcomes = [OSError()] * 20
        self.assertEqual(max(self.auto.step() for _ in range(20)), MAX_RETRY)

    def relaunch(self):
        self.auto = AutoSender(self.config, self.device, clock=lambda: self.now, grace=0)
        self.addCleanup(self.auto.close)
        self.auto.choice = 'detail'
        self.auto.update(None, self.logs, None, None)

    def sent_ids(self):
        return [body['session_id'] for body, _, _ in self.device.sent]

    def test_web_rejections_are_remembered_across_launches_and_never_reformatted(self):
        for reason, label in (('gone', 'Web で削除済み'), ('too_large', '送信サイズの上限を超えています'),
                              ('conflict', 'Web に別の内容で受領済み'), ('invalid', 'Web が記録を受け付けません')):
            with self.subTest(reason=reason):
                for path in self.logs.iterdir():
                    path.unlink()
                first = self.recording('20000101-000000')
                second = self.recording('20000102-000000')
                self.device.sent.clear()
                self.enable()
                self.device.outcomes = [WebError('x', reason)]
                self.auto.step()
                self.assertEqual(len(self.device.sent), 2)
                self.assertFalse(first.with_suffix('.web.jsonl').exists())
                self.assertTrue(second.with_suffix('.web.jsonl').exists())
                self.assertIn('送れない走行 1 件', self.auto.status[0])
                self.relaunch()
                self.auto.step()
                self.assertEqual(len(self.device.sent), 2)
                browser = SessionBrowser(self.logs)
                browser.open(None)
                row = next(s for s in browser.entries if s.path == first)
                self.assertEqual((row.upload, row.blocked), ('blocked', label))

    def test_unreadable_run_is_marked_and_newer_runs_still_go(self):
        bad = self.recording('20000101-000000')
        bad.write_text(HEADER + ROWS.replace('3D', 'XX', 1))  # Unknown fix text: KeyError while parsing.
        looped = self.recording('20000102-000000')
        looped.with_suffix('.obd.csv').unlink()
        looped.with_suffix('.obd.csv').symlink_to(looped.with_suffix('.obd.csv').name)  # ELOOP
        good = self.recording('20000103-000000')
        self.enable()
        self.auto.step()
        self.assertEqual(self.sent_ids(), [good.with_suffix('.closed').read_text()])
        for path in (bad, looped):
            self.assertEqual(path.with_suffix('.noauto').read_text(), 'data')
        self.assertEqual(self.auto.state, 'idle')

    def test_missing_card_during_preparation_pauses_without_marking(self):
        path = self.recording('20000101-000000')
        self.enable()
        with patch('dm_web_auto.prepare', side_effect=OSError(5, 'EIO')), \
                patch('dm_web_auto.card_ready', return_value=False):
            self.assertEqual(self.auto.step(), PERIOD)  # Looked at again next pass.
        self.assertFalse(path.with_suffix('.noauto').exists())
        self.assertEqual(self.auto.state, 'idle')

    def test_one_run_failing_on_the_server_does_not_block_newer_runs(self):
        stuck = self.recording('20000101-000000')
        newer = self.recording('20000102-000000')
        self.enable()
        self.device.failing[stuck.with_suffix('.closed').read_text()] = WebError('HTTP 500', 'server')
        delays = [self.auto.step() for _ in range(4)]
        self.assertEqual(delays[:3], [FIRST_RETRY, FIRST_RETRY * 2, FIRST_RETRY * 4])
        self.assertTrue(newer.with_suffix('.web.jsonl').exists())
        self.assertFalse(stuck.with_suffix('.noauto').exists())  # Only for this app run.
        self.relaunch()
        self.device.failing.clear()
        self.auto.step()
        self.assertTrue(stuck.with_suffix('.web.jsonl').exists())

    def test_received_run_whose_receipt_failed_is_not_uploaded_again_next_launch(self):
        path = self.recording('20000101-000000')
        self.enable()
        with patch('dm_web_auto.mark_sent', side_effect=OSError(28, 'ENOSPC')):
            self.auto.step()
        self.assertEqual(len(self.device.sent), 1)
        self.assertFalse(path.with_suffix('.web.jsonl').exists())
        self.relaunch()
        self.auto.step()
        self.assertEqual(len(self.device.sent), 1)
        self.assertEqual(json.loads(path.with_suffix('.web.jsonl').read_text())['kind'], 'detail')

    def test_fatal_reasons_stop_for_the_run_with_a_fixed_message(self):
        for reason, message in (('quota', 'Web の保存容量が上限です'), ('forbidden', 'Web 連携を確認してください'),
                                ('vehicle', '車両が変更されました。Web で再連携してください')):
            with self.subTest(reason=reason):
                self.recording('20000102-000000')
                self.enable()
                self.device.sent.clear()
                self.device.outcomes = [WebError('server text', reason)]
                self.auto.step()
                self.assertEqual(self.auto.status, ('自動送信 停止  ' + message, True))
                self.auto.step()
                self.assertEqual(len(self.device.sent), 1)

    def test_terms_to_accept_keep_auto_send_on_and_try_again_every_10_minutes(self):
        # Accepting the Web's new terms is the owner's step in a browser: once done, sending resumes
        # by itself, never only after the app is started again.
        path = self.recording('20000102-000000')
        self.enable()
        self.device.outcomes = [WebError('server text', 'terms')] * 2
        for _ in range(2):
            self.assertEqual(self.auto.step(), TERMS_RETRY)
            self.assertTrue(self.auto.on)
            self.assertEqual(self.auto.status, ('Web で規約に同意してください（同意後に自動で再開）', True))
            self.now += TERMS_RETRY
        self.assertEqual(self.auto.step(), PERIOD)  # Accepted meanwhile.
        self.assertTrue(path.with_suffix('.web.jsonl').exists())
        self.assertEqual(self.auto.status, ('自動送信 待機中', False))

    def test_opening_kiseki_web_tries_again_at_once_after_terms(self):
        path = self.recording('20000102-000000')
        self.enable()
        self.device.outcomes = [WebError('server text', 'terms')]
        panel = WebPanel(self.config)
        self.addCleanup(panel.close)
        panel.auto = self.auto
        self.auto.start()
        deadline = time.monotonic() + 5
        while self.auto.status[0] != 'Web で規約に同意してください（同意後に自動で再開）':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        panel.open()  # The owner opens KISEKI Web, often right after accepting.
        while not path.with_suffix('.web.jsonl').exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        self.assertEqual(len(self.device.sent), 2)

    def test_every_stop_that_makes_the_link_unusable_turns_auto_send_off(self):
        self.recording('20000102-000000')
        for reason, kept in (('forbidden', False), ('link', False), ('expired', False), ('vehicle', False),
                             ('auth', False), ('quota', True)):
            with self.subTest(reason=reason):
                self.enable()
                self.device.outcomes = [WebError('server text', reason)]
                self.auto.step()
                self.assertEqual(self.auto.state, 'stopped')
                self.assertEqual(self.auto.on, kept)

    def test_link_lost_by_auto_send_drops_the_armed_ghost_and_panel_link(self):
        from dm_ghost import Ghost
        from test_ghost import EPOCH, grant

        panel = WebPanel(self.config)
        self.addCleanup(panel.close)
        panel.ghost = Ghost(clock=lambda: EPOCH)
        panel.ghost.stage(grant())
        panel.open()
        panel.target, panel.screen = self.target, 'linked'
        panel.auto.device.ghost_invalidated.set()
        panel.update(None)
        self.assertFalse(panel.ghost.loaded)
        self.assertIsNone(panel.target)
        self.assertEqual(panel.screen, 'root')
        self.assertFalse(panel.auto.device.ghost_invalidated.is_set())

    def test_run_deleted_during_upload_leaves_no_orphan_receipt(self):
        path = self.recording('20000101-000000')
        self.enable()
        real = self.device.send

        def deleted_meanwhile(*args, **kwargs):
            receipt = real(*args, **kwargs)
            for part in self.logs.iterdir():
                part.unlink()
            return receipt

        self.device.send = deleted_meanwhile
        self.auto.step()
        self.assertEqual(list(self.logs.iterdir()), [])
        self.assertFalse((self.config / 'web.autosend-receipts').exists())
        with self.assertRaises(FileNotFoundError):
            mark_sent(self.logs, path, 'detail', receipt())
        self.assertEqual(list(self.logs.iterdir()), [])

    def test_cancelled_enable_keeps_the_setting(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            self.auto.enable('full', stop)
        self.assertEqual((self.auto.choice, self.auto.changed), ('off', False))
        panel = WebPanel(self.config)
        self.addCleanup(panel.close)
        gate, entered = threading.Event(), threading.Event()
        real = AutoSender.enable

        def slow(auto, *args):
            entered.set()
            gate.wait(2)
            return real(auto, *args)

        panel.open()
        panel.auto_choice, panel.target, panel.screen = 'position', self.target, 'auto_confirm'
        with patch('dm_web.AutoSender.enable', slow):
            panel.act('A')
            self.assertTrue(entered.wait(2))
            panel.act('B')
            gate.set()
            panel.worker.join(3)
        self.assertEqual((panel.auto.choice, panel.auto.changed), ('off', False))

    def card(self, name):
        root = self.logs.parent / name
        root.mkdir()
        return root

    def run_on(self, root, stamp):
        path = root / f'racebox-{stamp}-abcd1234.csv'
        path.write_text(HEADER + ROWS)
        path.with_suffix('.closed').write_text(uuid4().hex)
        return path

    def test_both_cards_are_scanned_and_merged_oldest_first(self):
        tf1, tf2 = self.card('tf1'), self.card('tf2')
        runs = [self.run_on(tf2, '20000101-000000'), self.run_on(tf1, '20000102-000000'),
                self.run_on(tf2, '20000103-000000')]
        active = self.run_on(tf1, '20000104-000000')
        excluded = self.run_on(tf1, '20000100-000000')
        exclude_auto(tf1, excluded, True)
        self.auto.cards = lambda: [(tf1, None), (tf2, None)]
        self.enable(active=active)
        self.auto.update(None, tf1, None, active)
        self.auto.step()
        self.assertEqual(self.sent_ids(), [p.with_suffix('.closed').read_text() for p in runs])
        for path in runs:
            self.assertTrue(path.with_suffix('.web.jsonl').exists())
        self.assertEqual(self.auto.runs(), [])

    def test_a_card_vanishing_mid_scan_pauses_only_its_runs(self):
        tf1, tf2 = self.card('tf1'), self.card('tf2')
        lost = self.run_on(tf2, '20000101-000000')
        also_lost = self.run_on(tf2, '20000102-000000')
        kept = self.run_on(tf1, '20000103-000000')
        self.auto.cards = lambda: [(tf1, None), (tf2, None)]
        self.enable()
        self.auto.update(None, tf1, None, None)
        import dm_web_auto
        real = dm_web_auto.prepare

        def pulled(folder, path, *args):
            if folder == tf2:
                for part in tf2.iterdir():
                    part.rename(self.logs / part.name)  # Keep the files: the card, not the run, is gone.
                tf2.rmdir()
                raise OSError(5, 'EIO')
            return real(folder, path, *args)

        with patch('dm_web_auto.prepare', pulled):
            self.assertEqual(self.auto.step(), PERIOD)
        self.assertEqual(self.sent_ids(), [kept.with_suffix('.closed').read_text()])
        self.assertEqual(self.auto.state, 'idle')
        self.assertFalse(any(p.suffix == '.noauto' for p in self.logs.iterdir()))
        tf2.mkdir()
        for name in (lost.name, also_lost.name):
            for part in self.logs.glob(Path(name).stem + '.*'):
                part.rename(tf2 / part.name)
        self.auto.step()
        self.assertTrue(lost.with_suffix('.web.jsonl').exists() and also_lost.with_suffix('.web.jsonl').exists())

    def test_a_missing_card_is_skipped_without_pausing_the_other(self):
        tf1 = self.card('tf1')
        path = self.run_on(tf1, '20000101-000000')
        self.auto.cards = lambda: [(self.logs.parent / 'gone', None), (tf1, None)]
        self.enable()
        self.auto.update(None, None, None, None)
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertTrue(path.with_suffix('.web.jsonl').exists())

    def key(self):
        key = Credential(self.config)
        self.assertTrue(key.load())
        return key

    def test_stopping_during_encoding_never_blocks_a_good_run(self):
        path = self.recording('20000101-000000')
        self.enable()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            self.auto._upload(self.key(), self.target, self.logs, None, path, 'detail', stop)
        import dm_web_auto
        real = dm_web_auto.prepare
        for failure in (InterruptedError, OSError(5, 'EIO'), ValueError('Recording changed')):
            with self.subTest(failure=failure):
                def switched(*args):
                    real(*args)
                    self.auto.enable('position')  # Sets the in-flight stop.
                    raise failure

                with patch('dm_web_auto.prepare', switched):
                    self.assertEqual(self.auto.step(), 0)
                self.assertFalse(path.with_suffix('.noauto').exists())
                self.assertEqual(self.auto._failures, 0)
        self.assertEqual([run[0] for run in self.auto.runs()], [path])
        self.auto.step()
        self.assertTrue(path.with_suffix('.web.jsonl').exists())

    def delete(self, path):
        for part in self.logs.glob(path.stem + '.*'):
            part.unlink()

    def test_a_run_deleted_mid_upload_gets_no_stray_mark(self):
        path = self.recording('20000101-000000')
        self.enable()
        import dm_web_auto
        real = dm_web_auto.prepare

        def deleted(*args):
            real(*args)
            self.delete(path)
            raise ValueError('Recording changed')

        with patch('dm_web_auto.prepare', deleted):
            self.auto.step()
        self.assertEqual(list(self.logs.iterdir()), [])
        path = self.recording('20000102-000000')
        self.device.on_send = lambda: self.delete(path)
        self.device.outcomes = [WebError('x', 'gone')]
        self.auto.step()
        self.assertEqual(list(self.logs.iterdir()), [])

    def test_transient_read_errors_retry_instead_of_blocking(self):
        stuck = self.recording('20000101-000000')
        newer = self.recording('20000102-000000')
        self.enable()
        import dm_web_auto
        real = dm_web_auto.prepare
        for code in (5, 24, 23, 11):  # EIO, EMFILE, ENFILE, EAGAIN
            with self.subTest(errno=code):
                def flaky(folder, path, *args):
                    if path == stuck:
                        raise OSError(code, 'transient')
                    return real(folder, path, *args)

                self.relaunch()
                self.auto.choice = 'detail'
                with patch('dm_web_auto.prepare', flaky):
                    self.assertEqual(self.auto.step(), FIRST_RETRY)
                self.assertEqual(self.auto.state, 'waiting')
                self.assertFalse(stuck.with_suffix('.noauto').exists())
        with patch('dm_web_auto.prepare', flaky):
            self.auto.step()
            self.auto.step()  # Third attempt: skipped for this app run only.
            self.auto.step()
        self.assertTrue(newer.with_suffix('.web.jsonl').exists())
        self.assertFalse(stuck.with_suffix('.noauto').exists())

    def test_the_owners_mark_is_never_replaced_by_a_reason(self):
        path = self.recording('20000101-000000')
        self.enable()
        self.device.on_send = lambda: exclude_auto(self.logs, path, True)  # Owner acts mid-upload.
        self.device.outcomes = [WebError('x', 'gone')]
        self.auto.step()
        self.assertEqual(path.with_suffix('.noauto').read_text(), '')
        browser = SessionBrowser(self.logs)
        browser.open(None)
        self.assertEqual(browser.selected.upload, 'manual')

    def test_link_check_errors_are_never_blamed_on_the_run(self):
        path = self.recording('20000101-000000')
        self.enable()
        for error in (WebError('申請または記録が無効です', 'invalid'), WebError('x', 'conflict'),
                      WebError('x', 'server'), KeyError('handle')):
            with self.subTest(error=error):
                self.device.recheck_error = error
                self.assertGreaterEqual(self.auto.step(), FIRST_RETRY)
                self.assertFalse(path.with_suffix('.noauto').exists())
                self.assertNotIn(path, self.auto.skipped)
                self.assertEqual(self.auto._errors, {})
        self.assertFalse(self.device.sent)
        self.device.recheck_error = None
        self.auto.step()
        self.assertTrue(path.with_suffix('.web.jsonl').exists())

    def test_summary_needs_web_support_and_never_falls_back_to_detail(self):
        self.recording('20000102-000000')
        self.device.supports_summary = False
        self.enable('summary')
        self.auto.step()
        self.assertFalse(self.device.sent)
        self.assertEqual(self.auto.status[0], '自動送信 停止  Web が要約に未対応です')

    def test_an_unlinked_or_unsafe_credential_stops_with_a_link_message(self):
        self.enable('full')
        path = self.config / 'web.grant'
        os.chmod(path, 0o644)
        self.recording('20000102-000000')
        self.auto.step()
        self.assertFalse(self.device.sent)
        self.assertEqual(self.auto.status[0], '自動送信 停止  Web と連携してください')
        self.assertFalse(self.auto.on)  # Consent belongs to the link: enabled again only on the confirmation screen.
        self.assertFalse((self.config / 'web.autosend').exists())

    def test_a_bearer_dropped_elsewhere_turns_auto_send_off_before_any_new_pairing(self):
        self.recording('20000101-000000')
        self.enable('position')
        self.auto.changed = False
        credential = Credential(self.config)
        credential.load()
        credential.save(None)  # A 401 on a manual send or ghost receive.
        self.auto.step()
        self.assertEqual((self.auto.on, self.auto.changed), (False, True))
        link(self.config, secrets.token_urlsafe(32), self.target)  # Paired again, maybe to another account.
        self.auto.step()
        self.assertFalse(self.device.sent)

    def test_a_0_5_0_setting_whose_key_is_gone_turns_off(self):
        # 0.5.0 showed 「自動送信の再設定が必要です」 and kept the setting: after migrating and
        # 連携先の確認 it would have sent under a consent given for another link.
        self.config.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES / 'web.grant-0.5.0', self.config / 'web.grant')
        os.chmod(self.config / 'web.grant', 0o600)
        self.recording('20000101-000000')
        self.auto.choice = 'position'
        self.auto.update(None, self.logs, None, None)
        self.auto.step()
        self.assertFalse(self.device.sent)
        self.assertEqual((self.auto.on, self.auto.changed), (False, True))

    def test_erasing_the_link_turns_auto_send_off(self):
        panel = WebPanel(self.config)
        self.addCleanup(panel.close)
        link(self.config, self.token, self.target)
        panel.auto.enable('detail')
        panel.open()
        with patch('dm_web.monotonic', side_effect=[100, 101]):
            panel.act('X')
            panel.act('Y')
        panel.worker.join(3)
        panel.update(None)
        self.assertEqual(panel.message, '本体の連携情報を消去しました')
        self.assertFalse((self.config / 'web.grant').exists())
        self.assertFalse(panel.auto.on)
        self.assertTrue(panel.auto.changed)

    def test_never_sends_the_recording_in_progress(self):
        active = self.recording('20000102-000000')
        self.enable(active=active)
        self.auto.step()
        self.assertFalse(self.device.sent)
        self.auto.update(None, self.logs, None, None)
        self.auto.step()
        self.assertEqual(len(self.device.sent), 1)

    def test_the_worker_recovers_abandoned_recordings_once_it_knows_the_active_one(self):
        abandoned = self.recording('20000101-000000', closed=False)
        abandoned.write_text(HEADER + ROWS + '2000-01-02T00:00:02.1')  # Torn by the crash.
        active = self.recording('20000102-000000', closed=False)
        for path in (abandoned, active, abandoned.with_suffix('.obd.csv'), active.with_suffix('.obd.csv')):
            os.utime(path, (1, 1))  # Quiet for long enough.
        self.auto.cards = lambda: []
        self.auto.start()
        time.sleep(.2)
        self.assertFalse(abandoned.with_suffix('.closed').exists())  # Not before the UI said what records.
        self.auto.update(None, self.logs, None, active)
        deadline = time.monotonic() + 3
        while not abandoned.with_suffix('.closed').exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.auto.close()
        self.assertTrue(abandoned.with_suffix('.recovered').exists())
        self.assertEqual(abandoned.read_text(), HEADER + ROWS)
        self.assertFalse(active.with_suffix('.closed').exists())

    def test_a_recording_too_recent_at_start_is_recovered_on_a_later_pass(self):
        # The app started again within QUIET of a crash (KISEKI.sh relaunches it in seconds).
        from dm_web_auto import RECOVER_AGAIN
        from dm_recovery import QUIET
        self.assertGreater(RECOVER_AGAIN, QUIET)
        abandoned = self.recording('20000101-000000', closed=False)
        abandoned.write_text(HEADER + ROWS + '2000-01-02T00:00:02.1')  # Torn by the crash, a moment ago.
        self.auto.cards = lambda: []
        self.auto.update(None, self.logs, None, None)
        self.auto.start()
        time.sleep(.3)
        self.assertFalse(abandoned.with_suffix('.closed').exists())  # Maybe still being written.
        for path in (abandoned, abandoned.with_suffix('.obd.csv')):
            os.utime(path, (time.time() - QUIET - 1,) * 2)  # As when RECOVER_AGAIN has passed.
        self.now += RECOVER_AGAIN - 1
        self.auto.kick()
        time.sleep(.3)
        self.assertFalse(abandoned.with_suffix('.closed').exists())  # Not before RECOVER_AGAIN.
        self.now += 1
        self.auto.kick()
        deadline = time.monotonic() + 3
        while not abandoned.with_suffix('.closed').exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.auto.close()
        self.assertTrue(abandoned.with_suffix('.recovered').exists())
        self.assertEqual(abandoned.read_text(), HEADER + ROWS)

    def test_a_recording_left_by_a_writer_failure_is_recovered_once_quiet(self):
        from dm_web_auto import RECOVER_AGAIN
        self.auto.cards = lambda: []
        self.auto.update(None, self.logs, None, None)
        self.auto.start()
        time.sleep(.3)
        abandoned = self.recording('20000101-000000', closed=False)
        for path in (abandoned, abandoned.with_suffix('.obd.csv')):
            os.utime(path, (1, 1))
        self.auto.recover_soon()  # The recorder went on in a new file after card trouble.
        self.now += RECOVER_AGAIN
        self.auto.kick()
        deadline = time.monotonic() + 3
        while not abandoned.with_suffix('.closed').exists() and time.monotonic() < deadline:
            time.sleep(.02)
        self.auto.close()
        self.assertTrue(abandoned.with_suffix('.recovered').exists())

    def test_until_migrated_auto_send_keeps_using_the_0_5_0_key(self):
        self.config.mkdir(parents=True, exist_ok=True)
        for name in ('web.grant', 'web.autosend'):
            shutil.copyfile(FIXTURES / f'{name}-0.5.0', self.config / name)
            os.chmod(self.config / name, 0o600)
        legacy = AutoKey(self.config)
        self.assertTrue(legacy.load())
        self.recording('20000101-000000')
        self.auto.choice = 'position'  # The format the 0.5.0 owner consented to.
        self.auto.update(None, self.logs, None, None)
        self.auto.step()
        self.assertEqual([(token, target.vehicle) for _, target, token in self.device.sent],
                         [(legacy.token, legacy.vehicle)])
        self.recording('20000102-000000')
        self.auto.choice = 'full'  # Never in a format that key was not enabled for.
        self.auto.step()
        self.assertEqual(len(self.device.sent), 1)
        self.assertEqual(self.auto.status[0], '自動送信 停止  Web と連携してください')
        self.assertFalse(self.auto.on)

    def test_sync_now_sends_every_closed_run_at_once_in_the_auto_format(self):
        self.auto.grace = GRACE
        self.assertFalse(self.auto.sync_now())  # Off: nothing to trigger.
        old = self.recording('20000101-000000')
        new = self.recording('20000102-000000')
        excluded = self.recording('20000103-000000')
        excluded.with_suffix('.noauto').write_text('owner')
        active = self.recording('20000104-000000', closed=False)
        self.enable('position', active=active)
        self.auto.step()
        self.assertFalse(self.device.sent)  # Within the grace period.
        self.assertTrue(self.auto.sync_now())
        self.assertFalse(self.auto.sync_now())  # A second press is ignored until it has run.
        progress = []
        self.device.on_send = lambda: progress.append(self.auto.status)
        self.auto.step()
        # Oldest first, nothing excluded or still recording, in the configured format (with position).
        self.assertEqual([self.auto.receipts.get_nowait()[:2] for _ in range(2)], [(old, 'detail'), (new, 'detail')])
        self.assertEqual(len(self.device.sent), 2)
        self.assertTrue(all('lat_deg' in {x['channel'] for x in body['session']['samples']}
                            for body, _, _ in self.device.sent))
        self.assertEqual(progress, [('同期中 1/2', False), ('同期中 2/2', False)])
        self.assertEqual(self.auto.status, ('同期 送信 2 件・失敗 0 件', False))
        self.assertEqual(self.auto.choice, 'position')  # The setting itself is unchanged.
        self.assertTrue(self.auto.sync_now())  # Ready again once finished.
        self.auto.step()
        self.assertEqual(self.auto.status, ('同期 未送信の走行はありません', False))

    def test_sync_now_reports_failures_with_a_reason(self):
        self.auto.grace = GRACE
        self.recording('20000101-000000')
        self.recording('20000102-000000')
        self.enable()
        self.device.outcomes = [None, WebError('server text', 'too_large')]
        self.auto.sync_now()
        self.auto.step()
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 1 件（送信サイズの上限を超えています）', True))
        for path in self.logs.iterdir():
            path.unlink()
        self.recording('20000103-000000')
        self.device.outcomes = [OSError()]
        self.auto.sync_now()
        self.auto.step()
        self.assertEqual(self.auto.status, ('同期 送信 0 件・失敗 1 件（通信待ち）', True))

    def test_sync_now_result_is_not_replaced_by_a_press_during_the_card_scan(self):
        self.auto.grace = GRACE
        self.recording('20000101-000000')
        self.enable()
        scan, pressed = self.auto.runs, []

        def scanning():
            if not pressed:
                pressed.append(self.auto.sync_now())  # Pressed again while the cards are scanned.
            return scan()

        self.auto.runs = scanning
        self.assertTrue(self.auto.sync_now())
        self.auto.step()
        self.assertEqual(pressed, [False])
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))
        self.auto.step()  # The next regular pass.
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))

    def test_sync_now_counts_only_runs_that_failed(self):
        self.auto.grace = GRACE
        self.recording('20000101-000000')
        excluded = self.recording('20000102-000000')
        held = self.recording('20000103-000000')
        self.enable()
        self.auto.update(None, self.logs, None, None, held)  # Open in the Web panel for a manual send.
        self.device.on_send = lambda: exclude_auto(self.logs, excluded, True)  # The owner, meanwhile.
        self.auto.sync_now()
        self.auto.step()
        self.assertEqual(len(self.device.sent), 1)
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))

    def test_sync_pressed_during_a_pass_that_fails_runs_at_once(self):
        self.recording('20000101-000000')
        self.auto = AutoSender(self.config, self.device, grace=0)
        self.addCleanup(self.auto.close)
        self.enable()
        self.auto.cards = lambda: []
        presses = []
        self.device.on_send = lambda: presses or presses.append(self.auto.sync_now())
        self.device.outcomes = [OSError()]  # The pass fails: a 30 s backoff.
        self.auto.start()
        deadline = time.monotonic() + 3
        while self.auto.status[0] != '同期 送信 1 件・失敗 0 件' and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(presses, [True])
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))
        self.assertEqual(len(self.device.sent), 2)

    def test_sync_waits_out_the_webs_retry_after_and_says_so(self):
        self.recording('20000101-000000')
        self.enable()
        self.device.retry_at = time.monotonic() + 42
        self.assertTrue(self.auto.sync_now())
        self.assertEqual(self.auto.status, ('同期 42 秒後に開始（通信制限中）', False))
        self.assertGreater(self.auto.step(), 40)
        self.assertFalse(self.device.sent)
        self.assertFalse(self.auto.sync_now())  # Still queued.
        self.device.retry_at = 0
        self.auto.step()
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))

    def test_turning_auto_send_off_during_a_sync_leaves_no_result_line(self):
        self.auto.grace = GRACE
        self.recording('20000101-000000')
        self.recording('20000102-000000')
        self.enable()
        self.device.on_send = self.auto.disable  # Off (or the link erased) while it sends.
        self.auto.sync_now()
        self.auto.step()
        self.assertEqual(self.auto.status, ('', False))

    def test_a_sync_that_turns_auto_send_off_keeps_its_summary(self):
        self.auto.grace = GRACE
        self.recording('20000101-000000')
        self.recording('20000102-000000')
        for reason, why in (('auth', 'Web 連携を確認してください'), ('auto_disabled', 'Web で自動送信が停止されています')):
            with self.subTest(reason=reason):
                self.enable()
                for path in self.logs.glob('*.web.jsonl'):
                    path.unlink()  # Both unsent again.
                self.device.outcomes = [None, WebError('x', reason)]
                self.auto.sync_now()
                self.auto.step()
                self.assertFalse(self.auto.on)
                self.assertEqual(self.auto.status, (f'同期 送信 1 件・失敗 1 件（{why}）', True))

    def test_only_a_missing_or_invalid_credential_turns_auto_send_off(self):
        self.recording('20000101-000000')
        self.enable()
        for errno_ in (24, 5):  # EMFILE, EIO opening web.grant: TF1 trouble, not the link.
            with self.subTest(errno=errno_), patch('dm_web_credential.os.open', side_effect=OSError(errno_, 'x')):
                self.auto.step()
                self.assertTrue(self.auto.on)
                self.assertNotEqual(self.auto.state, 'stopped')
        self.assertFalse(self.device.sent)
        (self.config / 'web.grant').write_text('{}')  # Not a credential.
        self.auto.state, self.auto._next = 'idle', 0
        self.auto.step()
        self.assertFalse(self.auto.on)

    def test_grace_period_starts_when_a_run_is_first_seen(self):
        self.auto.grace = GRACE
        first = self.recording('20000101-000000')
        self.enable()
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertFalse(self.device.sent)
        self.assertEqual(self.auto.status[0], '自動送信 待機中  /  終了後 10 分待ち 1 件')
        self.now = GRACE - 30
        second = self.recording('20000102-000000')
        self.assertEqual(self.auto.step(), 30)
        self.now = GRACE
        self.auto.step()
        self.assertEqual([body['session_id'] for body, _, _ in self.device.sent],
                         [first.with_suffix('.closed').read_text()])
        self.assertEqual(self.auto.waiting, 1)
        self.now = 2 * GRACE - 30
        self.auto.step()
        self.assertTrue(second.with_suffix('.web.jsonl').exists())

    def test_grace_period_counts_from_when_the_run_closed(self):
        # Home, Wi-Fi, power off soon after: a run that closed long before this app run is sent at once.
        self.auto.grace = GRACE
        wall = time.time()
        self.auto.wall = lambda: wall
        long_ago, lately, ahead = (self.recording(f'2000010{i}-000000') for i in (1, 2, 3))
        for path, closed in ((long_ago, wall - 3600), (lately, wall - GRACE + 100), (ahead, wall + 3600)):
            os.utime(path.with_suffix('.closed'), (closed, closed))
        self.enable()
        self.auto.step()
        self.assertEqual([body['session_id'] for body, _, _ in self.device.sent],
                         [long_ago.with_suffix('.closed').read_text()])
        self.assertEqual(self.auto.waiting, 2)
        wall += 100
        self.now += 100
        self.auto.step()
        self.assertTrue(lately.with_suffix('.web.jsonl').exists())
        # A mark dated after now: the wall clock is behind, so the grace counts from when this app run saw it.
        self.assertFalse(ahead.with_suffix('.web.jsonl').exists())
        self.now += GRACE - 100
        self.auto.step()
        self.assertTrue(ahead.with_suffix('.web.jsonl').exists())

    def ended(self, stamp, *modes):
        """A run that ended now, after these driving modes."""
        path = self.recording(stamp)
        if modes:
            path.with_suffix('.mode.csv').write_text('received_utc,mode,course\n' + ''.join(
                f'2000-01-01T00:00:0{i}.000000Z,{mode},\n' for i, mode in enumerate(modes)))
        os.utime(path.with_suffix('.closed'), (self.wall, self.wall))
        return path

    def later(self, seconds, speed=0.0, **more):
        """So long after, with the car as the UI says it is on every frame."""
        self.wall += seconds
        self.now += seconds
        self.auto.update(speed, self.logs, None, None, **more)
        return self.auto.step()

    def circuit(self):
        self.auto.grace, self.wall = GRACE, 1_798_000_000.0
        self.auto.wall = lambda: self.wall

    def test_a_circuit_run_goes_after_a_minute_and_the_others_after_ten(self):
        self.circuit()
        circuit, street, home, old = (self.ended('20000101-000000', 'street', 'circuit'), self.ended('20000102-000000', 'street'),
                                      self.ended('20000103-000000', 'circuit', 'street'), self.ended('20000104-000000'))
        self.enable()
        self.assertEqual(self.later(0), PERIOD)
        self.assertEqual(self.auto.status[0], '自動送信 待機中  /  終了後 1〜10 分待ち 4 件')
        self.later(CIRCUIT_GRACE - 1)
        self.assertFalse(self.device.sent)
        self.later(1)
        self.assertEqual([body['session_id'] for body, _, _ in self.device.sent], [circuit.with_suffix('.closed').read_text()])
        self.assertEqual(self.auto.status[0], '自動送信 待機中  /  終了後 10 分待ち 3 件')
        self.later(GRACE - CIRCUIT_GRACE)
        for path in (street, home, old):
            self.assertTrue(path.with_suffix('.web.jsonl').exists())

    def test_a_circuit_run_waits_for_the_car_to_stand_and_for_the_next_recording_to_end(self):
        self.circuit()
        run = self.ended('20000101-000000', 'circuit')
        self.enable()
        self.assertEqual(self.later(0), CIRCUIT_GRACE)
        self.assertEqual(self.auto.status[0], '自動送信 待機中  /  終了後 1 分待ち 1 件')
        for busy in (dict(speed=30.0), dict(recording=True), dict(drive='a' * 32),
                     dict(speed=None)):  # No receiver says how fast it is: not known to stand.
            self.later(CIRCUIT_GRACE, **busy)
            self.assertFalse(self.device.sent, busy)
            self.assertEqual(self.auto.status[0], '自動送信 待機中  /  終了後 10 分待ち 1 件')
        self.auto._wake.clear()
        self.auto.update(0.0, self.logs, None, None)
        self.assertTrue(self.auto.interrupted)  # It stands now: looked at at once, not at the next pass.
        self.auto.step()
        self.assertTrue(run.with_suffix('.web.jsonl').exists())
        self.auto.step()
        self.auto._wake.clear()
        self.auto.update(30.0, self.logs, None, None)
        self.auto.update(0.0, self.logs, None, None)
        self.assertFalse(self.auto.interrupted)  # Nothing waits for that any more.

    def test_each_circuit_run_is_looked_at_again_before_it_goes(self):
        off = {'driving off': lambda run: self.auto.update(30.0, self.logs, None, None),
               'no speed any more': lambda run: self.auto.update(None, self.logs, None, None),
               'another recording': lambda run: self.auto.update(0.0, self.logs, None, None, recording=True),
               'a screen that stands still': lambda run: setattr(self, 'now', self.now + 60),
               'left out': lambda run: exclude_auto(self.logs, run, True)}
        for name, happens in off.items():
            for at in ('sent', 'prepared'):
                with self.subTest(name, at=at):
                    for path in self.logs.iterdir():
                        path.unlink()
                    self.device.sent.clear()
                    self.auto._seen.clear()
                    self.circuit()
                    first, second = self.ended('20000101-000000', 'circuit'), self.ended('20000102-000000', 'circuit')
                    self.enable()
                    self.later(0)
                    import dm_web_auto
                    real = dm_web_auto.prepare

                    def prepared(folder, path, *args):
                        body = real(folder, path, *args)
                        if at == 'prepared' and path == second:
                            happens(second)
                        return body

                    self.device.on_send = (lambda: happens(second)) if at == 'sent' else None
                    with patch('dm_web_auto.prepare', prepared):
                        self.later(CIRCUIT_GRACE)
                    self.device.on_send = None
                    self.assertTrue(first.with_suffix('.web.jsonl').exists())
                    self.assertFalse(second.with_suffix('.web.jsonl').exists())
                    self.assertEqual(self.auto.state, 'idle')
                    self.later(GRACE, 30.0)
                    self.assertEqual(second.with_suffix('.web.jsonl').exists(), name != 'left out')

    def test_who_agreed_to_ten_minutes_keeps_them_until_he_chooses_the_minute(self):
        self.circuit()
        run = self.ended('20000101-000000', 'circuit')
        link(self.config, self.token, self.target)
        self.auto.choice = 'detail'  # From the settings of an older version: agreed before there was the minute.
        self.later(0)
        self.later(CIRCUIT_GRACE)
        self.assertFalse(self.device.sent)
        self.assertEqual(self.auto.status[0], '自動送信 待機中  /  終了後 10 分待ち 1 件')
        self.auto.hurry(True)
        self.assertTrue(self.auto.changed and self.auto.interrupted)
        self.later(1)
        self.assertTrue(run.with_suffix('.web.jsonl').exists())
        self.auto.disable()
        self.assertFalse(self.auto.quick)
        self.auto.enable('detail')  # The consent of now says it.
        self.assertTrue(self.auto.quick)

    def test_a_circuit_run_can_be_left_out_within_its_minute(self):
        self.circuit()
        run = self.ended('20000101-000000', 'circuit')
        self.enable()
        self.later(0)
        self.later(CIRCUIT_GRACE - 5)
        exclude_auto(self.logs, run, True)
        self.later(GRACE)
        self.assertFalse(self.device.sent)

    def test_the_link_expiring_within_a_week_is_known_ahead_on_or_off(self):
        from dm_web_auto import EXPIRY_WARN_DAYS
        self.assertEqual(EXPIRY_WARN_DAYS, 7)
        for days, shown in ((30, None), (EXPIRY_WARN_DAYS, EXPIRY_WARN_DAYS), (4.5, 5), (.1, 1)):
            with self.subTest(days=days):
                expires = datetime.now(timezone.utc) + timedelta(days=days, minutes=-1)
                link(self.config, self.token, Target('driver', str(uuid4()), expires))
                self.auto.step()  # Off: nothing is sent, the link is still read.
                self.assertEqual(self.auto.link_days, shown)
        credential = Credential(self.config)
        credential.load()
        credential.save(None)  # The link dropped (a 401).
        self.auto.step()
        self.assertIsNone(self.auto.link_days)

    def test_excluded_run_is_never_auto_sent_and_its_mark_goes_with_the_session(self):
        excluded = self.recording('20000101-000000')
        other = self.recording('20000102-000000')
        exclude_auto(self.logs, excluded, True)
        exclude_auto(self.logs, excluded, True)
        self.enable()
        self.auto.step()
        self.assertEqual([body['session_id'] for body, _, _ in self.device.sent],
                         [other.with_suffix('.closed').read_text()])
        browser = SessionBrowser(self.logs)
        browser.open(None)
        row = next(s for s in browser.entries if s.path == excluded)
        self.assertEqual(row.upload, 'manual')
        browser.index = browser.entries.index(row)
        browser._delete(None)
        self.assertEqual(sorted(p.name for p in self.logs.iterdir() if p.stem.startswith(excluded.stem)), [])
        exclude_auto(self.logs, other, False)

    def test_rechecks_right_before_sending_against_manual_action(self):
        path = self.recording('20000101-000000')
        self.enable()
        self.auto.update(None, self.logs, None, None, held=path)
        self.auto.step()
        self.assertFalse(self.device.sent)
        self.auto.update(None, self.logs, None, None)
        import dm_web_auto
        real = dm_web_auto.prepare

        def meanwhile(*args):
            review = real(*args)
            path.with_suffix('.web.jsonl').write_text('{"kind":"summary"}\n')  # A manual send landed.
            return review

        with patch('dm_web_auto.prepare', meanwhile):
            self.auto.step()
        self.assertFalse(self.device.sent)
        self.assertEqual(path.with_suffix('.web.jsonl').read_text(), '{"kind":"summary"}\n')
        exclude_auto(self.logs, path, True)
        path.with_suffix('.web.jsonl').unlink()
        with patch('dm_web_auto.prepare', side_effect=AssertionError):
            self.auto.step()
        self.assertFalse(self.device.sent)

    def test_mapless_formats_are_called_out_and_location_is_preselected(self):
        panel = WebPanel(self.config)
        self.addCleanup(panel.close)
        panel.open()
        panel.act('DOWN')
        panel.act('A')
        self.assertEqual((panel.screen, panel.auto_cursor), ('auto', 3))  # 詳細＋位置
        panel.target, panel.auto_count, panel.screen = self.target, 2, 'auto_confirm'
        for choice in AUTO_FORMATS:
            with self.subTest(choice=choice):
                panel.auto_choice = choice
                display = MagicMock()
                draw(display, panel)
                texts = [call.args[2] for call in display.text.call_args_list]
                self.assertEqual(MAPLESS_NOTE in texts, choice in MAPLESS)

    def test_history_run_can_be_excluded_without_a_link(self):
        path = self.recording('20000101-000000')
        panel = WebPanel(self.config)
        self.addCleanup(panel.close)
        panel.open(path, recordings_dir=self.logs)
        panel.act('DOWN')
        for expected in (True, False):
            panel.act('A')
            self.assertEqual(panel.screen, 'exclude')
            panel.act('A')
            panel.worker.join(3)
            panel.update(None)
            self.assertEqual(path.with_suffix('.noauto').exists(), expected)
            self.assertEqual(panel.excluded, 'owner' if expected else None)
        self.assertFalse(panel.linked)  # Excluding needs no link.
        path.with_suffix('.noauto').write_text('too_large')
        panel.open(path, recordings_dir=self.logs)
        self.assertEqual(panel.excluded, 'too_large')
        display = MagicMock()
        panel.screen = 'exclude'
        draw(display, panel)
        self.assertIn('自動送信不可  /  送信サイズの上限を超えています', [c.args[2] for c in display.text.call_args_list])
        panel.screen = 'root'
        panel.select('exclude')
        panel.act('A')
        panel.act('A')  # Owner may retry it: clears the mark.
        panel.worker.join(3)
        panel.update(None)
        self.assertFalse(path.with_suffix('.noauto').exists())

    def test_malformed_replies_and_key_io_errors_retry_instead_of_killing_the_worker(self):
        self.recording('20000101-000000')
        self.enable()
        for error in (AttributeError("'int' object has no attribute 'replace'"), TypeError(), ValueError()):
            with self.subTest(error=type(error).__name__):
                self.device.probe_error = error
                self.assertGreaterEqual(self.auto.step(), FIRST_RETRY)
                self.assertEqual(self.auto.state, 'waiting')
        self.device.probe_error = None
        with patch('dm_web_auto.Credential.load', side_effect=OSError(5, 'EIO')):
            self.assertGreaterEqual(self.auto.step(), FIRST_RETRY)
        self.assertEqual(self.auto.state, 'waiting')

    def test_unexpected_error_is_logged_without_secrets_and_shown(self):
        self.recording('20000101-000000')
        self.auto = AutoSender(self.config, self.device, grace=0)
        self.addCleanup(self.auto.close)
        self.enable()
        self.device.probe_error = RuntimeError(self.token)
        with patch('sys.stderr') as stderr:
            self.auto.start()
            deadline = time.monotonic() + 2
            while self.auto.state != 'waiting' and time.monotonic() < deadline:
                time.sleep(.01)
        self.assertEqual(self.auto.status, ('自動送信 エラー・自動で再試行', True))
        self.assertTrue(self.auto._thread.is_alive())
        logged = ''.join(str(call.args) for call in stderr.write.call_args_list)
        self.assertIn('RuntimeError', logged)
        self.assertNotIn(self.token, logged)

    def test_recovery_problems_never_stop_the_worker_and_are_shown(self):
        self.recording('20000101-000000')
        self.auto = AutoSender(self.config, self.device, grace=0)
        self.addCleanup(self.auto.close)
        self.enable()
        self.auto.cards = lambda: []
        with patch('dm_web_auto.recover', side_effect=csv.Error('new-line character seen')), \
                patch('sys.stderr') as stderr:
            self.auto.start()
            deadline = time.monotonic() + 2
            while not self.auto.receipts.qsize() and time.monotonic() < deadline:
                time.sleep(.01)
        self.assertEqual(len(self.device.sent), 1)  # Auto-send goes on.
        self.assertTrue(self.auto._thread.is_alive())
        self.assertIn('Error', ''.join(str(call.args) for call in stderr.write.call_args_list))
        self.assertEqual(self.auto.status, (UNRECOVERED, True))
        self.auto.disable()
        self.assertEqual(self.auto.status, (UNRECOVERED, True))  # Shown while off too.

    def test_recordings_that_could_not_be_recovered_are_shown(self):
        self.auto.update(None, self.logs, None, None)
        self.auto.cards = lambda: []
        with patch('dm_web_auto.recover', return_value=([], [self.logs / 'racebox-20000101-000000-abcd1234.csv'])):
            self.auto._recover()
        self.assertEqual(self.auto.status, (UNRECOVERED, True))
        with patch('dm_web_auto.recover', return_value=([], [])):
            self.auto._recover()
        self.assertEqual(self.auto.status, ('', False))

    def test_a_recording_starting_makes_running_encoders_give_way_once(self):
        with patch('dm_web_auto.give_way') as give_way:
            for recording in (False, True, True, False, True):
                self.auto.update(None, self.logs, None, None, recording=recording)  # Waiting for a sample too.
        self.assertEqual(give_way.call_count, 2)
        self.assertTrue(self.auto.recording)

    def test_interrupted_upload_is_not_a_failure(self):
        self.recording('20000101-000000')
        self.enable()

        def interrupted(key, target, body, stop, *, consent, recheck, replace=None, drive_id=None, sent=None):
            self.auto.enable('position')  # Sets the in-flight stop.
            raise WebError('受領は未確認', 'unconfirmed')

        self.device.send = interrupted
        self.assertEqual(self.auto.step(), 0)
        self.assertEqual((self.auto.state, self.auto._failures), ('idle', 0))

    def test_worker_honours_backoff_and_never_blocks_the_frame(self):
        self.recording('20000101-000000')
        self.recording('20000102-000000')
        self.auto = AutoSender(self.config, self.device, grace=0)
        self.addCleanup(self.auto.close)
        self.device.delay = .3
        self.enable()
        self.auto.start()
        slowest = 0
        seen = set()
        deadline = time.monotonic() + 3
        while len(self.device.sent) < 2 and time.monotonic() < deadline:
            start = time.perf_counter()
            self.auto.update(None, self.logs, None, None)
            seen.add(self.auto.status[0])
            slowest = max(slowest, time.perf_counter() - start)
            time.sleep(1 / 30)
        self.assertEqual(len(self.device.sent), 2)
        self.assertLess(slowest, .01)
        self.assertIn('自動送信 送信中  残り 2 件', seen)
        self.recording('20000103-000000')
        self.device.delay = 0
        self.device.outcomes = [OSError()] * 5
        self.auto.kick()
        time.sleep(.2)
        for _ in range(5):
            self.auto.kick()  # A closing session must not shorten the backoff.
            time.sleep(.05)
        self.assertEqual(len(self.device.sent), 3)
        self.assertEqual(self.auto.state, 'waiting')


    def test_a_web_with_v2_gets_every_row_and_channel_in_the_chosen_scope(self):
        self.device.supports_v2 = True
        for choice in ('detail', 'position', 'full'):
            with self.subTest(choice=choice):
                for path in self.logs.iterdir():
                    path.unlink()
                path = self.recording('20000102-000000')
                self.device.uploads.clear()
                self.enable(choice)
                self.auto.step()
                prepared, = self.device.uploads
                self.assertFalse(self.device.sent)  # Never thinned v1 when the Web takes v2.
                self.assertGreaterEqual(prepared.niceness, 10)  # Encoded in its own niced process.
                self.assertEqual((prepared.rows, prepared.include), (2, {'position': choice != 'detail',
                                                                         'utc': choice == 'full'}))
                line = json.loads(path.with_suffix('.web.jsonl').read_text())
                self.assertEqual({k: line[k] for k in ('kind', 'schema', 'position', 'utc', 'stride')},
                                 {'kind': 'detail', 'schema': 'glt.device-recording/2', 'position': choice != 'detail',
                                  'utc': choice == 'full', 'stride': 1})

    def test_a_run_the_web_already_holds_is_marked_received_never_replaced(self):
        path = self.recording('20000101-000000')
        self.enable()
        existing = str(uuid4())
        self.device.outcomes = [Exists(existing)]
        self.assertEqual(self.auto.step(), PERIOD)
        line = json.loads(path.with_suffix('.web.jsonl').read_text())
        self.assertEqual((line['kind'], line['id']), ('exists', existing))
        self.assertFalse(path.with_suffix('.noauto').exists())
        self.auto.step()
        self.assertEqual(len(self.device.sent), 1)  # Sent once; 詳細で送り直す is the owner's (manual) choice.
        browser = SessionBrowser(self.logs)
        browser.open(None)
        self.assertEqual(browser.selected.upload, 'partial')

    def test_a_run_too_long_for_full_detail_stays_unsent(self):
        path = self.recording('20000101-000000')
        self.device.supports_v2, self.device.max_values = True, 10
        self.enable()
        self.auto.step()
        self.assertFalse(self.device.uploads or self.device.sent)
        self.assertEqual(path.with_suffix('.noauto').read_text(), 'too_long')
        browser = SessionBrowser(self.logs)
        browser.open(None)
        self.assertEqual(browser.selected.blocked, '長すぎて詳細では送れません')


    def test_an_older_web_put_back_gets_the_run_under_the_old_name(self):
        self.device.supports_v2, self.device.names = True, NEW_NAMES
        path = self.recording('20260102-000000')
        self.device.outcomes = [WebError('申請または記録が無効です', 'invalid')]
        self.enable('detail')
        self.auto.step()
        sent = [json.loads(gzip.decompress(prepared.body(0, {})))['session'] for prepared in self.device.uploads]
        self.assertEqual([session.pop('schema') for session in sent], [NEW_NAMES[1], OLD_NAMES[1]])
        self.assertEqual(sent[0], sent[1])
        self.assertFalse(path.with_suffix('.noauto').exists())
        # The card says what every version of the app knows.
        self.assertEqual(json.loads(path.with_suffix('.web.jsonl').read_text().splitlines()[-1])['schema'], OLD_NAMES[1])

    def test_an_unconfirmed_send_is_retried_later_with_the_same_body(self):
        # A long run's registration can outlast the reply: never re-encode it for the retry, and the
        # Web recognises the same body (duplicate). Three in a row: newer runs go first this app run.
        path = self.recording('20000101-000000')
        self.device.supports_v2 = True
        self.enable()
        unconfirmed = WebError('受領は未確認です。Web の履歴を確認', 'unconfirmed')
        self.device.outcomes = [unconfirmed, None]
        with patch('dm_web_v2.subprocess.Popen', wraps=subprocess.Popen) as spawned:
            self.assertEqual(self.auto.step(), FIRST_RETRY)
            self.assertEqual((self.auto.state, self.auto.reason), ('waiting', '通信待ち'))
            self.now += FIRST_RETRY
            self.assertEqual(self.auto.step(), PERIOD)
        self.assertEqual(spawned.call_count, 1)
        self.assertIs(self.device.uploads[0], self.device.uploads[1])
        self.assertTrue(path.with_suffix('.web.jsonl').exists())
        newer = self.recording('20000102-000000')
        self.device.outcomes = [unconfirmed] * 3
        for _ in range(3):
            self.now += MAX_RETRY
            self.auto.step()
        self.assertIn(newer, self.auto.skipped)
        self.assertFalse(newer.with_suffix('.noauto').exists())

    def test_a_connection_that_fails_is_never_the_recordings_fault(self):
        path = self.recording('20000101-000000')
        self.enable()
        lost = [WebError('受領は未確認です。Web の履歴を確認', 'connection'),
                *(WebError('接続できませんでした', 'server', status=status) for status in (502, 503, 504))]
        delays = []
        for i in range(8):  # A phone link through a morning of tunnels.
            self.device.outcomes = [lost[i % len(lost)]]
            delays.append(self.auto.step())
            self.now += delays[-1]
        self.assertEqual(delays, [30, 60, 120, 240, 480, 600, 600, 600])  # Growing, never given up.
        self.assertEqual((self.auto.skipped, self.auto._errors, self.auto.status),
                         (set(), {}, ('自動送信 通信待ち・自動で再試行', False)))
        self.assertEqual(self.auto.step(), PERIOD)  # A good link: sent at once.
        self.assertTrue(path.with_suffix('.web.jsonl').exists())

    def test_a_run_whose_upload_keeps_dropping_lets_the_others_go_first(self):
        long, short = self.recording('20000101-000000'), self.recording('20000102-000000')
        self.enable()
        self.device.failing[long.with_suffix('.closed').read_text()] = WebError('x', 'connection')
        for _ in range(RUN_ATTEMPTS):
            self.assertFalse(short.with_suffix('.web.jsonl').exists())
            self.now += self.auto.step()
        self.now += self.auto.step()
        self.assertTrue(short.with_suffix('.web.jsonl').exists())
        self.assertEqual(self.auto.skipped, set())
        self.device.failing.clear()
        self.auto.step()
        self.assertTrue(long.with_suffix('.web.jsonl').exists())

    def test_a_run_cut_off_a_dozen_times_is_tried_once_an_hour_and_holds_up_no_other(self):
        long = self.recording('20000101-000000')
        self.enable()
        self.device.failing[long.with_suffix('.closed').read_text()] = WebError('x', 'connection')
        tries = 0
        while self.now < 6 * 3600:  # Up to 8 MB each time, over a phone.
            before = self.auto._drops.get(long, 0)
            self.now += self.auto.step()
            tries += self.auto._drops[long] - before
        self.assertTrue(12 + 4 <= tries <= 12 + 5, tries)
        self.assertIn('1 時間ごとに再試行 1 件', self.auto.status[0])
        self.assertEqual((self.auto.status[1], self.auto.waiting, self.auto.skipped), (False, 0, set()))
        short = self.recording('20000102-000000')
        self.assertLessEqual(self.auto.step(), PERIOD)
        self.assertTrue(short.with_suffix('.web.jsonl').exists())
        self.device.failing.clear()
        self.assertTrue(self.auto.sync_now())  # The owner does not wait for the hour.
        self.auto.step()
        self.assertTrue(long.with_suffix('.web.jsonl').exists())
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))

    def test_a_run_tried_once_an_hour_is_sent_then_by_itself(self):
        path = self.recording('20000101-000000')
        self.enable()
        self.device.failing[path.with_suffix('.closed').read_text()] = WebError('x', 'connection')
        while self.auto._drops.get(path, 0) < 12:
            self.now += self.auto.step()
        self.device.failing.clear()
        dropped = self.now
        while not path.with_suffix('.web.jsonl').exists():
            self.now += self.auto.step()
            self.assertLess(self.now, dropped + 4000)
        self.assertGreater(self.now, dropped + 2900)
        self.assertNotIn('再試行', self.auto.status[0])

    def test_sync_now_takes_up_the_runs_given_up_on_and_never_calls_them_sent(self):
        path = self.recording('20000101-000000')
        self.enable()
        for _ in range(RUN_ATTEMPTS):  # The Web answers, with an error for this run.
            self.device.outcomes = [WebError('x', 'server', status=500)]
            self.now += self.auto.step()
        self.assertEqual(self.auto.skipped, {path})
        self.assertTrue(self.auto.sync_now())
        self.device.outcomes = [WebError('x', 'server', status=500)]
        self.auto.step()
        self.assertEqual(self.auto.status, ('同期 送信 0 件・失敗 1 件（通信待ち）', True))
        self.assertTrue(self.auto.sync_now())
        self.auto.step()
        self.assertEqual(self.auto.status, ('同期 送信 1 件・失敗 0 件', False))
        self.assertTrue(path.with_suffix('.web.jsonl').exists())

    def test_a_busy_web_is_waited_for_as_asked_and_never_counted(self):
        path = self.recording('20000101-000000')
        self.device.supports_v2 = True
        self.enable()
        self.device.outcomes = [WebError('Web が混み合っています。自動で再試行', 'busy', status=503)]
        self.device.busy_at = time.monotonic() + 42
        delay = self.auto.step()
        self.assertTrue(40 <= delay <= 42)
        self.assertEqual((self.auto._failures, self.auto.status),
                         (0, ('自動送信 Web が混み合っています・自動で再試行', True)))
        self.assertNotIn(path, self.auto._errors)
        self.assertNotIn(path, self.auto._drops)
        self.device.busy_at = 0
        self.now += 42
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertIs(self.device.uploads[0], self.device.uploads[1])  # Not encoded again.


    def test_runs_0_6_could_not_read_go_back_to_auto_send_once_readable(self):
        # 0.6 marked runs from before the GPS UTC column .noauto 'data'; 0.7 reads them.
        older = self.recording('20000101-000000')
        lines = older.read_text().splitlines(keepends=True)
        older.write_text(lines[0].replace(',gps_utc', '') + ''.join(l.rsplit(',', 1)[0] + '\n' for l in lines[1:]))
        broken, owner = self.recording('20000102-000000'), self.recording('20000103-000000')
        broken.write_text('received_utc,something\n')
        for path, mark in ((older, 'data'), (broken, 'data'), (owner, '')):
            path.with_suffix('.noauto').write_text(mark)
        self.enable()
        self.auto._recover()
        self.assertFalse(older.with_suffix('.noauto').exists())
        self.assertEqual(broken.with_suffix('.noauto').read_text(), 'data')  # Still unreadable.
        self.assertEqual(owner.with_suffix('.noauto').read_text(), '')  # The owner's choice stays.
        self.auto.step()
        self.assertTrue(older.with_suffix('.web.jsonl').exists())

    def test_runs_0_7_6_recorded_and_0_7_5_marked_go_back_to_auto_send(self):
        # Rolled back to 0.7.5, auto-send marked 0.7.6 recordings (three raw fix columns) 'data'.
        newer = self.recording('20000101-000000')
        lines = newer.read_text().splitlines(keepends=True)
        newer.write_text(lines[0].replace('\n', ',fix_status,fix_flags,coord_flags\n')
                         + ''.join(l.replace('\n', ',3,33,0\n') for l in lines[1:]))
        newer.with_suffix('.noauto').write_text('data')
        self.enable()
        self.auto._recover()
        self.assertFalse(newer.with_suffix('.noauto').exists())
        self.auto.step()
        self.assertTrue(newer.with_suffix('.web.jsonl').exists())

    def test_clearing_0_6_marks_never_follows_links_or_waits_on_a_fifo(self):
        # The card is not trusted: a mark or a recording that is a symlink or a FIFO stays as it is,
        # and the start never blocks on one (as auto_exclusion reads marks).
        older = self.recording('20000101-000000')
        lines = older.read_text().splitlines(keepends=True)
        layout = lines[0].replace(',gps_utc', '') + ''.join(l.rsplit(',', 1)[0] + '\n' for l in lines[1:])
        older.write_text(layout)
        elsewhere = Path(tempfile.mkdtemp(dir=self.logs.parent))
        (elsewhere / 'mark').write_text('data')
        (elsewhere / 'run.csv').write_text(layout)
        linked_mark, linked_run, fifo_mark, fifo_run = (self.recording(f'2000010{d}-000000') for d in (2, 3, 4, 5))
        linked_mark.write_text(layout)
        linked_mark.with_suffix('.noauto').symlink_to(elsewhere / 'mark')
        linked_run.unlink()
        linked_run.symlink_to(elsewhere / 'run.csv')
        linked_run.with_suffix('.noauto').write_text('data')
        fifo_mark.write_text(layout)
        os.mkfifo(fifo_mark.with_suffix('.noauto'))
        fifo_run.unlink()
        os.mkfifo(fifo_run)
        fifo_run.with_suffix('.noauto').write_text('data')
        older.with_suffix('.noauto').write_text('data')
        self.enable()
        done = threading.Event()
        threading.Thread(target=lambda: (self.auto._recover(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(5), 'the start waited on a FIFO')
        self.assertFalse(older.with_suffix('.noauto').exists())  # The real one is still cleared.
        self.assertTrue(linked_mark.with_suffix('.noauto').is_symlink())
        self.assertEqual(linked_run.with_suffix('.noauto').read_text(), 'data')
        self.assertTrue(stat.S_ISFIFO(os.lstat(fifo_mark.with_suffix('.noauto')).st_mode))
        self.assertEqual(fifo_run.with_suffix('.noauto').read_text(), 'data')


class DeviceAutoTests(unittest.TestCase):
    """The real Device API client against a fake HTTPS server."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name) / 'config'
        self.logs = Path(folder.name)
        self.path = self.logs / 'racebox-20000102-000000-abcd1234.csv'
        self.path.write_text(HEADER + ROWS)
        self.path.with_suffix('.closed').write_text(uuid4().hex)
        self.token = secrets.token_urlsafe(32)
        self.vehicle = str(uuid4())
        expires = datetime.now(timezone.utc) + timedelta(days=90)
        self.target = Target('driver', self.vehicle, expires)
        self.activated = dict(handle='driver', vehicle_id=self.vehicle, scope='sessions:write',
                              expires_at=expires.isoformat())
        self.caps = Reply(dict(version=1, scope='sessions:write', schemas=['glt.device-recording/1'],
                               sync='manual', sync_modes=['manual', 'automatic'], visibility='private',
                               preview=False, passenger=True))
        self.old_caps = Reply(dict(version=1, scope='sessions:write', schemas=['glt.device-recording/1'],
                                   sync='manual', visibility='private', preview=False, passenger=True))
        self.posted = []
        self.steps = []
        connection = MagicMock()
        connection.request.side_effect = self.request
        self.enterContext(patch('dm_web_api.HTTPSConnection', return_value=connection))
        self.connection = connection
        link(self.config, self.token, self.target)
        self.auto = AutoSender(self.config, grace=0)
        self.addCleanup(self.auto.close)
        self.auto.enable('detail')
        self.auto.update(None, self.logs, None, None)

    def request(self, method, path, body, headers):
        expected, response = self.steps.pop(0)
        self.assertEqual(path, '/api/device/' + expected)
        if expected != 'capabilities':
            self.assertEqual(headers['Authorization'], 'Bearer ' + self.token)
            raw = body if isinstance(body, bytes) else b''.join(body)
            if expected == 'sessions':
                self.assertEqual(len(raw), int(headers['Content-Length']))
            posted = json.loads(raw)
            self.posted.append((expected, posted))
            if expected == 'activate':
                self.assertEqual(posted, {'operator': 'automatic'})
            else:
                self.assertEqual({k: posted[k] for k in ('operator', 'consent')},
                                 {'operator': 'automatic', 'consent': 'standing'})
                self.assertEqual(posted.keys(), {'operator', 'consent', 'session_id', 'session'})
        self.connection.getresponse.return_value = response

    def assert_off(self, message):
        self.assertEqual(self.auto.status, ('自動送信 停止  ' + message, True))
        self.assertFalse(self.auto.on)
        self.assertTrue(self.auto.changed)

    def token_kept(self):
        stored = Credential(self.config)
        self.assertTrue(stored.load())
        return stored.token == self.token

    def test_old_server_without_sync_modes_gets_nothing_and_auto_turns_off(self):
        self.steps = [('capabilities', self.old_caps)]
        self.auto.step()
        self.assertFalse(self.steps)
        self.assertFalse(self.posted)
        self.assert_off('この Web は自動送信に未対応')

    def test_auto_disabled_on_the_web_turns_auto_off_but_keeps_the_link(self):
        for steps in ([('activate', Reply({'error': 'auto_disabled'}, 403))],
                      [('activate', Reply(self.activated)), ('sessions', Reply({'error': 'auto_disabled'}, 403))]):
            with self.subTest(at=steps[-1][0]):
                self.auto.enable('detail')
                self.steps = [('capabilities', self.caps)] + steps
                self.auto.step()
                self.assert_off('Web で自動送信が停止されています')
                self.assertTrue(self.token_kept())  # Manual sends and ghost keep working.
                self.assertFalse(self.auto.device.ghost_invalidated.is_set())
                self.assertFalse(self.path.with_suffix('.web.jsonl').exists())

    def test_changed_vehicle_on_the_web_is_a_dead_link(self):
        self.steps = [('capabilities', self.caps), ('activate', Reply(self.activated)),
                      ('sessions', Reply({'error': 'vehicle_changed'}, 401))]
        self.auto.step()
        self.assertEqual(self.auto.status, ('自動送信 停止  車両が変更されました。Web で再連携してください', True))
        self.assertFalse(self.token_kept())  # The 401 dropped the bearer: link again.
        self.assertFalse(self.auto.on)
        self.assertTrue(self.auto.device.ghost_invalidated.is_set())

    def test_consent_mismatch_is_reported_as_a_bug_and_stops(self):
        self.steps = [('capabilities', self.caps), ('activate', Reply(self.activated)),
                      ('sessions', Reply({'error': 'consent_required'}, 403))]
        self.auto.step()
        self.assertEqual(self.auto.status, ('自動送信 停止  送信方式が Web と合いません。アプリを更新してください', True))
        self.assertTrue(self.token_kept())

    def test_revoked_link_drops_the_bearer_and_turns_auto_send_off(self):
        self.steps = [('capabilities', self.caps), ('activate', Reply({'error': 'invalid_token'}, 401))]
        self.auto.step()
        self.assertFalse(self.token_kept())
        self.assertFalse(self.auto.on)
        self.assertEqual(self.auto.status, ('自動送信 停止  Web 連携を確認してください', True))
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertFalse(self.steps)
        self.assertFalse(self.path.with_suffix('.web.jsonl').exists())

    def test_auto_send_link_checks_are_logged_as_auto_send(self):
        self.auto.enable('detail')
        self.steps = [('capabilities', self.caps), ('activate', Reply(self.activated)),
                      ('sessions', Reply({'error': 'terms_required'}, 403))]
        out = io.StringIO()
        with redirect_stdout(out):
            self.auto.step()
        self.assertEqual(out.getvalue().splitlines(), ['Web link check (auto-send): ok'])

    def test_terms_wait_and_quota_stops_with_message_and_keep_the_key(self):
        for code, status in (('terms_required', ('Web で規約に同意してください（同意後に自動で再開）', True)),
                             ('quota_exceeded', ('自動送信 停止  Web の保存容量が上限です', True))):
            with self.subTest(code=code):
                self.auto.enable('detail')
                self.steps = [('capabilities', self.caps), ('activate', Reply(self.activated)),
                              ('sessions', Reply({'error': code, 'message': '<server text>'}, 403))]
                self.auto.step()
                self.assertEqual(self.auto.status, status)
                self.assertTrue(self.auto.on)
                self.assertTrue(self.token_kept())
                self.assertFalse(self.path.with_suffix('.web.jsonl').exists())

    def test_changed_vehicle_stops_before_sending(self):
        self.steps = [('capabilities', self.caps), ('activate', Reply(dict(self.activated, vehicle_id=str(uuid4()))))]
        self.auto.step()
        self.assertEqual(self.auto.status[0], '自動送信 停止  車両が変更されました。Web で再連携してください')

    def test_device_send_lets_interruption_through(self):
        stop = threading.Event()
        self.steps = [('activate', Reply(self.activated))]
        self.connection.request.side_effect = None
        device = Device()
        device._passenger = True
        with patch.object(Device, '_recheck'), patch.object(Device, '_request', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                device.send(Credential(self.config), self.target, b'{}', stop, consent=True)

    def test_activate_rejection_pauses_the_queue_and_marks_nothing(self):
        self.steps = [('capabilities', self.caps), ('activate', Reply({'error': 'not_stopped'}, 400))]
        self.assertGreaterEqual(self.auto.step(), FIRST_RETRY)
        self.assertFalse(self.path.with_suffix('.noauto').exists())
        self.assertEqual(self.auto.state, 'waiting')

    def test_accepted_upload_writes_the_manual_receipt(self):
        self.steps = [('capabilities', self.caps), ('activate', Reply(self.activated)), ('sessions', Reply(receipt()))]
        self.auto.step()
        self.assertFalse(self.steps)
        browser = SessionBrowser(self.logs)
        browser.open(None)
        # Thinned v1 (no glt.device-recording/2 on this Web): received, and 詳細で送り直す can add more.
        self.assertEqual(browser.selected.upload, 'partial')
        self.assertEqual({k: browser.selected.receipt[k] for k in ('schema', 'position', 'utc', 'stride')},
                         {'schema': 'glt.device-recording/1', 'position': False, 'utc': False, 'stride': 1})
