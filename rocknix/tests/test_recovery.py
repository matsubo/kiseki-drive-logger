# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Recordings left without .closed (app quit, crash or sleep while recording) are finalized on startup."""
from datetime import datetime, timedelta, timezone
import errno
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import UUID

import dm_recording
import dm_recovery
from dm_recovery import QUIET, recover
from dm_sessions import SessionBrowser, unsent
from dm_web_recording import closed_recording


HEADER = ('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,heading_deg,hacc_m,pdop,'
          'ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\r\n')
ROW = '2026-12-19T{}Z,30,3D,9,35.1,139.2,0,50,0,1,1,0,0,1,0,0,0,2026-12-19 00:00:00.030000+00:00\r\n'
OBD = 'received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v\n'


def vbo(rows, course=None):
    """A VBO as the recorder writes it: its header section, then `rows` data rows (CRLF, like the file)."""
    utc = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    out = io.StringIO(newline='\r\n')
    dm_recording._vbo_header(out, utc, course)
    for i in range(rows):
        dm_recording._vbo_row(out, {
            'sats': 11, 'utc': utc + timedelta(seconds=i / 25), 'lat': 35.1, 'lon': 139.2, 'speed_gnss': 50.5,
            'heading': 271.25, 'altitude_m': 12.3, 'lon_g': .1, 'lat_g': -.2, 'vert_g': .98,
            'roll_dps': 1.5, 'pitch_dps': -.4, 'yaw_dps': 3.2})
    return out.getvalue().encode('ascii')


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = time.time() + 3600  # Every file is older than the quiet period.

    def session(self, stamp, csv, obd=None):
        path = self.root / f'racebox-{stamp}-abcd1234.csv'
        path.write_bytes(csv.encode() if isinstance(csv, str) else csv)
        if obd is not None:
            path.with_suffix('.obd.csv').write_text(obd)
        return path

    def test_a_torn_unclosed_recording_is_trimmed_closed_and_marked_recovered(self):
        full = HEADER + ROW.format('00:00:00.100000') + ROW.format('10:02:29.100000')
        path = self.session('20261219-000000', full + '2026-12-19T10:02:30.1', OBD +
                            '2026-12-19T09:30:00.120000Z,2100,0,85,,,,,,\n2026-12-19T10:0')
        recovered = recover(self.root, now=lambda: self.now)
        self.assertEqual(recovered, ([path], []))
        self.assertEqual(path.read_bytes().decode(), full)  # Only the torn tail goes.
        self.assertTrue(path.with_suffix('.obd.csv').read_text().endswith('85,,,,,,\n'))
        marker = path.with_suffix('.closed').read_text()
        self.assertEqual(UUID(hex=marker).version, 4)  # The same close marker as a normal stop.
        end = datetime(2026, 12, 19, 10, 2, 29, 100000, tzinfo=timezone.utc)
        self.assertEqual(json.loads(path.with_suffix('.recovered').read_text()),
                         {'recovered': True, 'end_utc': '2026-12-19T10:02:29.100000Z'})
        self.assertEqual(path.with_suffix('.closed').stat().st_mtime, end.timestamp())
        self.assertEqual(unsent(self.root), [path])  # Auto-send and 今すぐ同期 pick it up.
        with closed_recording(self.root, path) as (_, _, session_id):
            self.assertEqual(session_id, marker)
        browser = SessionBrowser(self.root)
        browser.open(None)
        session = browser.entries[0]
        self.assertTrue(session.recovered)
        self.assertEqual(session.upload, 'unsent')
        self.assertEqual(recover(self.root, now=lambda: self.now), ([], []))  # Once.

    def test_what_is_noted_beside_a_run_is_trimmed_but_never_dates_it_or_holds_it_up(self):
        header = 'received_utc,zero,pitch_deg,roll_deg,heading_deg\n'
        row = '2026-12-20T03:00:00.000000Z,auto,1.2,-0.4,0.0\n'
        cases = {'torn': (header + row + '2026-12-20T03:0', header + row), 'zeroed': (header + row + '\0' * 900, header + row),
                 'whole': (header + row, header + row), 'only half a header': ('received_', ''),
                 'not ours': ('x' * 5000, 'x' * 5000), 'empty': ('', '')}
        for i, (name, (written, kept)) in enumerate(cases.items()):
            with self.subTest(name):
                path = self.session(f'20261220-02022{i}', HEADER + ROW.format('02:02:30.000000'))
                path.with_suffix('.gzero.csv').write_text(written)
                for suffix in ('.fuel.csv', '.car.csv'):
                    path.with_suffix(suffix).write_text(written)
                self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
                self.assertEqual(path.with_suffix('.gzero.csv').read_text(), kept)
                for suffix in ('.fuel.csv', '.car.csv'):
                    self.assertEqual(path.with_suffix(suffix).read_text(), kept)
                self.assertEqual(json.loads(path.with_suffix('.recovered').read_text())['end_utc'],
                                 '2026-12-19T02:02:30.000000Z')
                self.assertTrue(path.with_suffix('.closed').exists())
        # Only what the car gave leaves the blank end of a row out.
        path = self.session('20261220-020240', HEADER + ROW.format('02:02:30.000000'))
        for suffix in ('.car.csv', '.gzero.csv'):
            path.with_suffix(suffix).write_text(header + row[:33] + '\n' + '2026-12-20T03:0')
        recover(self.root, now=lambda: self.now)
        self.assertEqual(path.with_suffix('.car.csv').read_text(), header + row[:33] + '\n')
        self.assertEqual(path.with_suffix('.gzero.csv').read_text(), header)
        with patch('dm_recovery.os.ftruncate', side_effect=OSError(errno.EIO, 'I/O')):
            path = self.session('20261221-020229', HEADER + ROW.format('02:02:30.000000'))
            path.with_suffix('.gzero.csv').write_text(header + row + '2026')
            self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
        (self.root / 'racebox-20261222-020229-abcd1234.gzero.csv').write_text(header + row)  # Without its run.
        self.assertEqual(recover(self.root, now=lambda: self.now), ([], []))
        self.assertFalse(list(self.root.glob('racebox-20261222-*.closed')))

    def test_the_end_time_is_the_last_row_of_either_file(self):
        path = self.session('20261220-020229', HEADER + ROW.format('02:02:30.000000'),
                            OBD + '2026-12-20T02:31:00.000000Z,2100,0,85,,,,,,\n')
        recover(self.root, now=lambda: self.now)
        self.assertEqual(json.loads(path.with_suffix('.recovered').read_text())['end_utc'],
                         '2026-12-20T02:31:00.000000Z')

    def test_zero_filled_tail_after_power_loss_is_trimmed_too(self):
        good = HEADER + ROW.format('00:00:00.100000')
        path = self.session('20261219-000000', good.encode() + b'2026-12-19T00:00:01' + b'\0' * 4096)
        recover(self.root, now=lambda: self.now)
        self.assertEqual(path.read_bytes().decode(), good)

    def test_an_empty_recording_is_kept_but_marked_unsendable(self):
        path = self.session('20261219-000000', HEADER[:20])  # Torn header, no rows.
        recover(self.root, now=lambda: self.now)
        self.assertTrue(path.exists() and path.with_suffix('.closed').exists())
        self.assertEqual(path.with_suffix('.noauto').read_text(), 'empty')
        self.assertEqual(json.loads(path.with_suffix('.recovered').read_text()),
                         {'recovered': True, 'end_utc': None})
        self.assertEqual(unsent(self.root), [])
        browser = SessionBrowser(self.root)
        browser.open(None)
        self.assertEqual((browser.entries[0].upload, browser.entries[0].blocked),
                         ('blocked', '記録された行がありません'))

    def test_the_active_or_a_recently_written_recording_is_never_touched(self):
        active = self.session('20261219-000000', HEADER + '2026-12-19T00:0')
        recent = self.session('20261219-010000', HEADER + ROW.format('01:00:00.000000') + '2026')
        before = {p: p.read_bytes() for p in (active, recent)}
        self.assertEqual(recover(self.root, active=lambda: active, now=lambda: recent.stat().st_mtime + QUIET - 1),
                         ([], []))
        self.assertEqual({p: p.read_bytes() for p in (active, recent)}, before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), sorted(p.name for p in before))
        self.assertEqual(recover(self.root, active=lambda: active, now=lambda: self.now), ([recent], []))
        self.assertEqual(active.read_bytes(), before[active])
        self.assertFalse(active.with_suffix('.closed').exists())

    def test_a_recording_skipped_as_too_recent_is_reported_for_another_pass(self):
        active = self.session('20261219-000000', HEADER + '2026-12-19T00:0')
        recent = self.session('20261219-010000', HEADER + ROW.format('01:00:00.000000') + '2026')
        waiting = []
        recover(self.root, active=lambda: active, now=lambda: recent.stat().st_mtime + QUIET - 1, fresh=waiting)
        self.assertEqual(waiting, [recent])  # Never the active one: it is not abandoned.
        waiting = []
        recover(self.root, active=lambda: active, now=lambda: self.now, fresh=waiting)
        self.assertEqual(waiting, [])

    def test_closed_recordings_are_left_alone(self):
        path = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000') + 'torn')
        path.with_suffix('.closed').write_text('0' * 32)
        self.assertEqual(recover(self.root, now=lambda: self.now), ([], []))
        self.assertTrue(path.read_text().endswith('torn'))
        self.assertTrue(re.fullmatch('0{32}', path.with_suffix('.closed').read_text()))


    def test_a_torn_row_with_a_lone_carriage_return_is_cut_like_any_other(self):
        good = HEADER + ROW.format('00:00:00.100000')
        path = self.session('20261219-000000', good + '2026-12-19T00:00:01.000000Z,3\r0,3D\r\n' + '2026-12-1')
        self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
        self.assertEqual(path.read_bytes().decode(), good)
        self.assertEqual(json.loads(path.with_suffix('.recovered').read_text())['end_utc'],
                         '2026-12-19T00:00:00.100000Z')

    def test_one_unrecoverable_recording_never_holds_up_the_others(self):
        broken = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000') + 'torn')
        unsafe = self.session('20261219-010000', HEADER + ROW.format('01:00:00.100000') + 'torn')
        os.link(unsafe, self.root / 'elsewhere.csv')  # Two names: never written through.
        later = self.session('20261219-020000', HEADER + ROW.format('02:00:00.100000') + 'torn')
        trim = dm_recovery._trim

        def failing(name, fd):
            if name.startswith(broken.stem):
                raise OSError(errno.EIO, 'Input/output error')
            return trim(name, fd)

        with patch('dm_recovery._trim', failing), patch('sys.stderr') as stderr:
            self.assertEqual(recover(self.root, now=lambda: self.now), ([later], [broken, unsafe]))
        self.assertEqual(later.read_bytes().decode(), HEADER + ROW.format('02:00:00.100000'))
        for path in (broken, unsafe):
            self.assertFalse(path.with_suffix('.closed').exists())  # Left as it was, tried again next start.
        logged = ''.join(str(call.args) for call in stderr.write.call_args_list)
        self.assertIn('OSError', logged)
        self.assertNotIn('20261219', logged)  # The type only.

    def test_the_active_recording_is_read_again_for_every_recording(self):
        first = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000') + 'torn')
        second = self.session('20261219-010000', HEADER + ROW.format('01:00:00.100000') + 'torn')
        before = second.read_bytes()
        active = [None]
        trim = dm_recovery._trim

        def starts(name, fd):
            active[0] = second  # A recording starts on this card meanwhile (and the clock stepped).
            return trim(name, fd)

        with patch('dm_recovery._trim', starts):
            self.assertEqual(recover(self.root, active=lambda: active[0], now=lambda: self.now), ([first], []))
        self.assertEqual(second.read_bytes(), before)
        self.assertFalse(second.with_suffix('.closed').exists())

    def test_a_recording_stopped_normally_meanwhile_is_left_alone(self):
        first = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000') + 'torn')
        second = self.session('20261219-010000', HEADER + ROW.format('01:00:00.100000'))
        trim = dm_recovery._trim

        def stops(name, fd):
            second.with_suffix('.closed').write_text('0' * 32)  # Its recording ended normally meanwhile.
            return trim(name, fd)

        with patch('dm_recovery._trim', stops):
            self.assertEqual(recover(self.root, now=lambda: self.now), ([first], []))
        self.assertFalse(second.with_suffix('.recovered').exists())
        self.assertEqual(second.with_suffix('.closed').read_text(), '0' * 32)

    def test_a_closed_mark_that_is_not_a_file_is_reported_and_nothing_is_touched(self):
        path = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000') + 'torn')
        before = path.read_bytes()
        target = self.root.parent / f'{self.root.name}-elsewhere'
        target.write_text('0' * 32)
        self.addCleanup(target.unlink)
        path.with_suffix('.closed').symlink_to(target)
        with patch('sys.stderr'):
            self.assertEqual(recover(self.root, now=lambda: self.now), ([], [path]))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), sorted([path.name, path.with_suffix('.closed').name]))

    def test_a_file_without_a_header_line_is_left_as_it_is_and_reported(self):
        odd = (b'x' * 5000 + b'\n' + ROW.format('00:00:00.100000').encode() * 1000)
        path = self.session('20261219-000000', odd)
        with patch('sys.stderr'):
            self.assertEqual(recover(self.root, now=lambda: self.now), ([], [path]))
        self.assertEqual(path.read_bytes(), odd)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [path.name])
        path.write_bytes(b'\0' * 32768)  # Zero-filled by a power cut: nothing to lose.
        self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
        self.assertEqual(path.with_suffix('.noauto').read_text(), 'empty')

    def test_a_torn_vbo_tail_is_cut_back_to_its_last_complete_row(self):
        good = vbo(3)
        row = good.splitlines(keepends=True)[-1]
        for name, written, kept in (('torn row', good + row[:17], good),
                                    ('zero fill', good + row[:9] + b'\0' * 8192, good),
                                    ('interleaved', good + b'\0' * 30 + row[20:] + row[:25], good),
                                    ('garbage rows', good + b'011 x y\r\n' * 3000, good),
                                    ('no complete row', vbo(0) + row[:30], vbo(0))):
            with self.subTest(name):
                for path in self.root.iterdir():
                    path.unlink()
                path = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000'))
                first, dated = path.with_suffix('.vbo'), path.with_suffix('.20261220.vbo')
                first.write_bytes(good)  # Complete: closed at the date change.
                dated.write_bytes(written)
                self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
                self.assertEqual(first.read_bytes(), good)
                self.assertEqual(dated.read_bytes(), kept)

    def test_a_vbo_without_its_whole_header_section_is_left_as_it_is(self):
        header = vbo(0)
        for name, content in (('torn header', header[:-12]), ('zero filled', b'\0' * 4096),
                              ('no column names', header.replace(b'[column names]', b'[columns]') + vbo(2)[len(header):])):
            with self.subTest(name):
                for path in self.root.iterdir():
                    path.unlink()
                path = self.session('20261219-000000', HEADER + ROW.format('00:00:00.100000'))
                path.with_suffix('.vbo').write_bytes(content)
                self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
                self.assertEqual(path.with_suffix('.vbo').read_bytes(), content)

    def test_a_long_unparseable_tail_falls_back_to_the_last_good_row(self):
        good = HEADER + ROW.format('00:00:00.100000') + ROW.format('00:00:01.100000')
        for name, tail in (('garbage rows', b'2026-12-19T00:00:0x,1,2\r\n' * 4000),
                           ('zero fill', b'2026-12-19T00:00:02' + b'\0' * (200 * 1024)),
                           ('one long line', b'x' * (100 * 1024) + b'\n')):
            with self.subTest(name):
                for path in self.root.iterdir():
                    path.unlink()
                path = self.session('20261219-000000', good.encode() + tail)
                self.assertEqual(recover(self.root, now=lambda: self.now), ([path], []))
                self.assertEqual(path.read_bytes().decode(), good)
                self.assertFalse(path.with_suffix('.noauto').exists())
                self.assertEqual(json.loads(path.with_suffix('.recovered').read_text())['end_utc'],
                                 '2026-12-19T00:00:01.100000Z')


if __name__ == '__main__':
    unittest.main()
