# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import csv
from itertools import count
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dm_recording import SessionLog
from dm_racebox import _Decoder
from dm_sessions import Session, SessionBrowser, UploadState, additions, mark_sent, received_runs
from dm_model import Lap, load_courses
from test_racebox import SAMPLE, MOVING


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.enterContext(patch('dm_sessions.monotonic', side_effect=count(0, 10)))  # Past the confirm guard.
        self.course = next(c for c in load_courses() if c.id == 'tsukuba-tc1000')
        self.log = SessionLog(self.folder, self.course)
        self.log.start()
        self.addCleanup(self.log.close)
        self.first, self.next = _Decoder().feed(SAMPLE + MOVING)

    def test_vbo_gps_time_coordinates_acceleration_and_timing_lines(self):
        for frame in (self.first, self.first, self.next):
            self.log.append(frame)
        self.log.close()
        path, = self.folder.glob('*.vbo')
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        text = path.read_text()
        self.assertIn('10/01/2022 at 08:51:08', text)
        header, rows = text.split('[data]\n')
        start, s1, s2 = [l.split() for l in header.splitlines() if l.startswith(('Start ', 'Split '))]
        for line, distance in zip((start, s1, s2), (0, *self.course.sectors_m)):
            lon1, lat1, lon2, lat2 = map(float, line[1:5])
            lat, lon = self.course.latlon_at(distance)
            self.assertAlmostEqual((lat1+lat2)/120, lat, places=6)
            self.assertAlmostEqual(-(lon1+lon2)/120, lon, places=6)
        names = header.split('[column names]\n')[1].split()
        a, b = [dict(zip(names, row.split(), strict=True)) for row in rows.splitlines()]
        self.assertEqual([a['time'], b['time']], ['085108.240', '085108.280'])
        self.assertAlmostEqual(float(a['long']) / -60, 23.2887238)
        self.assertAlmostEqual(float(b['lat']) / 60, -41.1234567)
        self.assertAlmostEqual(float(b['long']) / -60, -125.1234567)
        self.assertEqual([float(b[k]) for k in ('velocity', 'height', 'longacc', 'latacc')], [90, -12.345, .234, -.567])

    def test_invalid_fix_or_clock_only_writes_raw_data(self):
        for values in ({'fix': 'NO FIX', 'lat': None}, {'utc': None}, {'fix': '2D', 'altitude_m': None}):
            self.log.append(dict(self.first, **values))
        self.log.close()
        self.assertFalse(list(self.folder.glob('*.vbo')))
        with self.log.path.open() as f:
            self.assertEqual([r['fix'] for r in csv.DictReader(f)], ['NO FIX', '3D', '2D'])

    def test_midnight_parts_and_laps_delete_as_one_session_only_after_confirmation(self):
        midnight = datetime(2026, 12, 16, tzinfo=timezone.utc)
        for t in (midnight - timedelta(milliseconds=40), midnight):
            self.log.append(dict(self.first, utc=t))
        self.log.lap(Lap(1, 91.37, [30, 31, 30.37]))
        self.log.lap(Lap(2, None, [None, None, None]))
        self.log.close()
        self.assertEqual(len(list(self.folder.glob('*.vbo'))), 2)
        legacy = self.folder / 'racebox-20250101-090000-abcd_123.csv'
        legacy.write_text('received_utc,itow_ms\n')
        other = self.folder / 'unrelated.csv'
        other.write_text('keep')
        link = self.folder / 'racebox-20270101-100000-abcdefgh.csv'
        link.symlink_to(other)
        browser = SessionBrowser(self.folder)
        browser.open(self.log.path)
        self.assertEqual(len(browser.entries), 2)
        self.assertEqual(browser.selected.best, 91.37)
        self.assertIsNone(browser.selected.laps[1][1])
        browser.act('X', self.log.path)
        browser.act('A', self.log.path)
        self.assertTrue(self.log.path.exists())
        browser.open(None)
        browser.act('X', None)
        browser.act('B', None)
        self.assertTrue(self.log.path.exists())
        browser.act('X', None)
        browser.act('DOWN', None)
        browser.linked = True
        browser.act('Y', None)
        self.assertTrue(browser.warned and self.log.path.exists())  # The Web does not have it: Y once more.
        browser.act('Y', None)
        self.assertEqual(set(self.folder.iterdir()), {legacy, other, link})
        browser.act('X', None)
        browser.act('Y', None)
        browser.act('Y', None)
        self.assertEqual(set(self.folder.iterdir()), {other, link})
        self.assertIsNone(browser.selected)

    def test_the_fastest_sectors_and_the_theoretical_best_come_from_whole_laps_alone(self):
        def run(*rows):
            path = Path('racebox-20260307-101500-abcd1234.csv')
            return Session(path, {'csv': path}, 0, [list(row) for row in rows], None)

        session = run((1, 84.47, 30.1, 31.0, 23.37), (2, None, None, None, None), (3, 79.436, 28.36, 29.44, 21.636),
                      (4, 79.426, 28.41, 29.04, 21.976), (5, 78.9, 28.2, 29.0, 2.1))  # The last one cut off by a power cut.
        self.assertEqual(session.fastest, (28.36, 29.04, 21.636))
        self.assertAlmostEqual(session.theoretical, 79.036)
        for nothing in ((), ((1, None, None, None, None),), ((1, 40.0),),
                        ((1, 84.0, 42.0, 42.0), (2, 90.0, 30.0, 30.0, 30.0)), ((1, 84.0, 42.0, 42.0), (2, 90.0, 30.0, 30.0, 31.0))):
            self.assertEqual((run(*nothing).fastest, run(*nothing).theoretical), ((), None))

    def test_a_run_opens_with_its_best_lap_in_view(self):
        for best, offset in ((0, 0), (3, 0), (5, 2), (8, 5)):
            path = self.folder / f'racebox-2026030{best}-101500-abcd1234.csv'
            path.write_text('x')
            path.with_suffix('.laps.csv').write_text('lap,time_s,sector_1_s\n' + ''.join(
                f'{i + 1},{80 - (i == best)},{80 - (i == best)}\n' for i in range(9)))
            browser = SessionBrowser(self.folder)
            self.addCleanup(browser.close)
            browser.open(None)
            browser.act('A', None)
            self.assertEqual((browser.view, browser.offset), ('detail', offset))
            browser._back()  # From one of its questions.
            self.assertEqual(browser.offset, offset)
            path.unlink()

    def test_receipt_hard_link_cannot_modify_another_file(self):
        self.log.append(self.first)
        self.log.close()
        other = self.folder / 'unrelated'
        other.write_text('keep')
        self.log.path.with_suffix('.web.jsonl').hardlink_to(other)
        with self.assertRaises(OSError):
            mark_sent(self.folder, self.log.path, 'excerpt', {'id': 'a', 'duplicate': False})
        self.assertEqual(other.read_text(), 'keep')

    def test_upload_status_follows_receipts_and_is_deleted_with_the_session(self):
        self.log.append(self.first)
        self.log.close()
        crashed = self.folder / 'racebox-20250101-090000-abcd_123.csv'
        crashed.write_text('received_utc,itow_ms\n')
        browser = SessionBrowser(self.folder)

        def states():
            browser.open(None)
            return {s.path: s.upload for s in browser.entries}

        self.assertEqual(states(), {self.log.path: 'unsent', crashed: 'open'})
        receipt = self.log.path.with_suffix('.web.jsonl')
        receipt.write_text('not json\n[]\n')
        self.assertEqual(states()[self.log.path], 'unsent')
        mark_sent(self.folder, self.log.path, 'summary', {'id': 'a', 'duplicate': False})
        self.assertEqual(states()[self.log.path], 'summary')
        mark_sent(self.folder, self.log.path, 'detail', {'id': 'a', 'duplicate': True})
        self.assertEqual(states()[self.log.path], 'partial')  # As received before 0.7: scope unknown.
        mark_sent(self.folder, self.log.path, 'detail', {'id': 'a', 'duplicate': False},
                  schema='glt.device-recording/2', position=True, utc=True, stride=1, replaced=True)
        self.assertEqual(states()[self.log.path], 'detail')
        browser.index = next(i for i, s in enumerate(browser.entries) if s.path == self.log.path)
        browser.act('X', None)
        browser.act('Y', None)
        self.assertFalse(receipt.exists())


class ResendTests(unittest.TestCase):
    V1 = {'kind': 'detail', 'id': 'a', 'schema': 'glt.device-recording/1', 'position': False, 'utc': False, 'stride': 8}
    V2 = {'kind': 'detail', 'id': 'a', 'schema': 'glt.device-recording/2', 'position': True, 'utc': True, 'stride': 1}

    def test_resend_adds_only_what_the_web_does_not_hold(self):
        self.assertEqual(additions(None, True, True, True), ())
        self.assertEqual(additions(self.V1, True, True, True), ('position', 'utc', 'channels'))
        self.assertEqual(additions(self.V1, False, False, False), ())  # A v1 resend with nothing new.
        self.assertEqual(additions(dict(self.V1, position=True), True, False, False), ())
        self.assertEqual(additions(self.V2, True, True, True), ())
        self.assertEqual(additions(dict(self.V2, utc=False), True, True, True), ('utc',))
        # Lines before 0.7 and runs found on the Web from an earlier link hold no scope: everything may be missing.
        for old in ({'kind': 'detail', 'id': 'a'}, {'kind': 'exists', 'id': 'a'}):
            self.assertEqual(additions(old, True, True, True), ('position', 'utc', 'channels'))
        self.assertEqual(additions({'kind': 'summary', 'id': 'a', 'schema': 'kiseki.drive-summary/1'}, False, False, False),
                         ('detail',))
        self.assertEqual(additions({'kind': 'excerpt', 'id': 'a'}, False, False, True), ('whole', 'channels'))

    def test_partly_received_shows_only_where_the_web_can_take_more(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / 'racebox-20000101-000000-abcd1234.csv'
            path.write_text('received_utc,itow_ms\n')
            path.with_suffix('.closed').write_text('x')
            mark_sent(folder, path, 'detail', {'id': 'a', 'duplicate': False})
            browser = SessionBrowser(folder)
            browser.open(None)
            self.assertEqual(browser.label(browser.selected), 'detail')  # A Web without 送り直し.
            browser.resend = True
            self.assertEqual(browser.label(browser.selected), 'partial')

    def test_received_runs_and_resume_state_live_beside_the_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            runs = [folder / f'racebox-2000010{i}-000000-abcd1234.csv' for i in (1, 2, 3)]
            for path in runs:
                path.write_text('received_utc,itow_ms\n')
                path.with_suffix('.closed').write_text('x')
            mark_sent(folder, runs[2], 'detail', {'id': 'c', 'duplicate': False},
                      **{k: v for k, v in self.V2.items() if k not in ('kind', 'id')})
            mark_sent(folder, runs[0], 'summary', {'id': 'a', 'duplicate': False})
            self.assertEqual([(p, r['id']) for p, r in received_runs(folder)], [(runs[0], 'a'), (runs[2], 'c')])
            self.assertEqual(received_runs(folder, active=runs[0])[0][0], runs[2])
            state = UploadState(folder, runs[1])
            self.assertIsNone(state.load())
            state.save({'upload_id': 'u', 'received': [0, 2]})
            self.assertEqual(state.load(), {'upload_id': 'u', 'received': [0, 2]})
            self.assertEqual(runs[1].with_suffix('.upload.json').stat().st_mode & 0o077, 0)
            browser = SessionBrowser(folder)
            browser.open(None)
            self.assertIn('upload.json', next(s for s in browser.entries if s.path == runs[1]).parts)  # Deleted with it.
            state.clear()
            self.assertIsNone(state.load())
            self.assertEqual(sorted(f.name for f in folder.iterdir() if f.name.startswith('.')), [])
