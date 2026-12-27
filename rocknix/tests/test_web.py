# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import json
import secrets
import tempfile
import unittest
from pathlib import Path
from threading import Event
from uuid import uuid4

from dm_web_recording import closed_recording, excerpt_duration, gps_rows, prepare, prepare_excerpt, prepare_summary
from dm_web_v2 import prepare_v2


class RecordingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / 'racebox-20000101-235959-x9h6f3g2.csv'
        self.marker = self.path.with_suffix('.closed')
        self.marker.write_text(uuid4().hex)
        self.obd = self.path.with_suffix('.obd.csv')
        self.header = ('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,'
                       'heading_deg,hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n')
        self.row = ('2000-01-02T00:00:00.100000Z,604799990,3D,10,-1.25,2.5,1.0,0,90,1,1,'
                    '0.22,-0.16,1,0,0,0,2000-01-01 23:59:59.990000+00:00\n')
        self.path.write_text(self.header + self.row +
                             '2000-01-02T00:00:00.110000Z,30,NO FIX,0,,,,,,,1,0,0,1,0,0,0,\n')
        self.obd.write_text('received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v\n'
                            '2000-01-02T00:00:00.120000Z,750,,,,,,,,\n'
                            '2000-01-02T00:00:00.130000Z,,0,,,,,,,\n')

    def prepare(self, position=False, utc=False):
        return prepare(self.root, self.path, position, utc, Event())

    def test_relative_clocks_and_sparse_obd(self):
        review = self.prepare()
        self.assertEqual(review.body, self.prepare().body)
        body = json.loads(review.body)
        self.assertEqual(body['session_id'], self.marker.read_text())
        self.assertNotIn(b'racebox', review.body)
        self.assertEqual(body['session']['origin'], 'measured')
        rows = body['session']['samples']
        self.assertTrue(all(r['gps_utc_ns'] is None and r['channel'] not in ('lat_deg', 'lon_deg') for r in rows))
        speeds = [r for r in rows if r['device'] == 'gps-1' and r['channel'] == 'speed_kmh']
        self.assertEqual([(r['t_ns'], r['rx_ns'], r['value'], r['quality']) for r in speeds],
                         [(0, 0, 0, 'valid'), (40_000_000, 10_000_000, None, 'missing')])
        self.assertEqual([(r['channel'], r['value'], r['t_ns']) for r in rows if r['device'] == 'obd-1'],
                         [('rpm', 750, 20_000_000), ('speed_kmh', 0, 30_000_000)])

    def test_independent_location_and_date_permissions(self):
        self.obd.unlink()
        location = json.loads(self.prepare(position=True).body)['session']['samples']
        self.assertEqual([r['value'] for r in location if r['channel'] == 'lat_deg'], [-1.25, None])
        self.assertTrue(all(r['gps_utc_ns'] is None for r in location))
        dates = json.loads(self.prepare(utc=True).body)['session']['samples']
        self.assertEqual(dates[0]['gps_utc_ns'], 946771199990000000)
        self.assertFalse(any(r['channel'] in ('lat_deg', 'lon_deg') for r in dates))
        self.assertEqual(self.marker.read_text(), json.loads(self.prepare(True, True).body)['session_id'])

    def test_racebox_clock_steps_are_bridged_by_receipt_time(self):
        # Power-on clock, first time fix (days ahead), then a RaceBox restart (iTOW back near 0).
        self.obd.unlink()
        rows = [('00.000', 1176800), ('00.040', 1176840), ('00.080', 449410877), ('00.120', 449410917),
                ('07.920', 5600), ('07.960', 5640)]
        self.path.write_text(self.header + ''.join(
            f'2000-01-02T00:00:{rx}000Z,{tow},NO FIX,0,,,,,,,1,0,0,1,0,0,0,\n' for rx, tow in rows))
        with closed_recording(self.root, self.path) as (primary, obd, session):
            times = [t for _, t, _ in gps_rows(primary, Event())]
        self.assertEqual([t - times[0] for t in times],
                         [0, 40_000_000, 80_000_000, 120_000_000, 7_920_000_000, 7_960_000_000])
        samples = json.loads(self.prepare().body)['session']['samples']
        self.assertEqual(max(s['t_ns'] for s in samples), 7_960_000_000)

    def restarted(self, gap_s, before=18000, after=5960, speed='72'):
        """Two rows, the RaceBox restarted (its clock back, received gap_s later), two rows more."""
        self.obd.unlink(missing_ok=True)
        rows = [(1.0, before - 200), (1.2, before), (1.2 + gap_s, after), (1.4 + gap_s, after + 200)]
        self.path.write_text(self.header + ''.join(
            f'2000-01-02T00:00:{rx:09.6f}Z,{tow},3D,9,1,2,3,{speed},0,1,1,0,0,1,0,0,0,\n' for rx, tow in rows))

    def test_a_racebox_restarted_before_its_time_fix_is_a_break_not_an_unreadable_run(self):
        # The starter motor cuts its power a few seconds after ignition: its power-on clock starts over.
        self.restarted(14.4)
        with closed_recording(self.root, self.path) as (primary, _, _session):
            times = [t for _, t, _ in gps_rows(primary, Event())]
        self.assertEqual([t - times[0] for t in times], [0, 200_000_000, 14_600_000_000, 14_800_000_000])
        self.assertEqual(max(s['t_ns'] for s in json.loads(self.prepare().body)['session']['samples']), 14_800_000_000)
        sent = prepare_v2(self.root, self.path, True, True, Event())
        self.assertEqual(sent.rows, 4)
        summary = prepare_summary(self.root, self.path, Event()).summary
        self.assertEqual((summary['duration_ms'], summary['observed_ms'], summary['distance_m']), (14_800, 400, 8))

    def test_nothing_is_joined_across_a_restart_however_short(self):
        for gap in (1.0, 1.5, 2.0, 2.5):  # The app and the Web join rows up to 2 s apart.
            with self.subTest(gap=gap):
                self.restarted(gap)
                with closed_recording(self.root, self.path) as (primary, _, _session):
                    times = [t for _, t, _ in gps_rows(primary, Event())]
                self.assertGreater(times[2] - times[1], 2_000_000_000)
                self.assertLess(times[2] - times[1] - max(2_000_000_000, gap * 1e9), 1e6)
                self.assertEqual(times[3] - times[2], 200_000_000)
                self.assertEqual(prepare_summary(self.root, self.path, Event()).summary['observed_ms'], 400)

    def test_a_restart_whose_clock_lands_a_little_ahead_is_a_break_as_well(self):
        for before, after, gap, step in ((5000, 5540, 7.0, 7e9), (1000, 1600, 1.9, 2e9 + 1), (3000, 3000, 4.0, 4e9)):
            with self.subTest(before=before, after=after, gap=gap):
                self.restarted(gap, before, after)
                with closed_recording(self.root, self.path) as (primary, _, _session):
                    times = [t for _, t, _ in gps_rows(primary, Event())]
                self.assertEqual([b - a for a, b in zip(times, times[1:])], [200_000_000, step, 200_000_000])
                summary = prepare_summary(self.root, self.path, Event()).summary
                self.assertEqual((summary['observed_ms'], summary['distance_m']), (400, 8))
                self.assertEqual(prepare_v2(self.root, self.path, True, True, Event()).rows, 4)

    def test_rows_that_came_late_together_keep_the_clock_they_were_measured_by(self):
        # A radio that stalled: the box went on, and its rows come at once.
        for before, after, gap in ((60_000, 60_200, 3.0), (450_000_000, 450_000_200, 6.0), (4000, 9000, 5.1),
                                   (2000, 2200, 3.0),  # Just after power-on: the next row as if nothing had been.
                                   (604_799_900, 100, 3.0)):  # Across the end of the GPS week.
            with self.subTest(before=before, after=after, gap=gap):
                self.restarted(gap, before, after)
                with closed_recording(self.root, self.path) as (primary, _, _session):
                    times = [t for _, t, _ in gps_rows(primary, Event())]
                self.assertEqual(times[2] - times[1], (after - before) % 604_800_000 * 1_000_000)

    def test_a_clock_that_steps_back_between_rows_received_together_is_still_refused(self):
        # With a time fix, not even a second apart: two rows of a recording at 1 Hz, swapped.
        for gap, clock in ((0, {}), (.04, {}), (.9, {}), (1.0, dict(before=450_000_000, after=449_999_000)),
                           (1.4, dict(before=450_000_000, after=449_999_000))):
            with self.subTest(gap=gap, **clock):
                self.restarted(gap, **clock)
                for read in (lambda: self.prepare(), lambda: prepare_summary(self.root, self.path, Event()),
                             lambda: prepare_v2(self.root, self.path, True, True, Event())):
                    with self.assertRaisesRegex(ValueError, 'Regressed iTOW'):
                        read()

    def test_obd_only_and_empty(self):
        self.path.write_text(self.header)
        samples = json.loads(self.prepare().body)['session']['samples']
        self.assertEqual([s['t_ns'] for s in samples], [0, 10_000_000])
        self.obd.unlink()
        with self.assertRaises(ValueError):
            self.prepare()

    def test_shared_snapshot_detects_replaced_marker_and_keeps_clocks_distinct(self):
        with self.assertRaisesRegex(ValueError, 'Recording changed'):
            with closed_recording(self.root, self.path) as (primary, obd, session):
                self.assertEqual(session, self.marker.read_text())
                first, second = gps_rows(primary, Event())
                self.assertEqual(second[0] - first[0], 10_000_000)
                self.assertEqual(second[1] - first[1], 40_000_000)
                self.marker.unlink()
                self.marker.write_text(uuid4().hex)

    def test_summary_exact_private_envelope_and_unmodified_replay_key(self):
        self.obd.write_text(self.obd.read_text() + '2000-01-02T00:00:00.140000Z,,,81,,,,,,\n')
        review = prepare_summary(self.root, self.path, Event())
        self.assertEqual(review.body, prepare_summary(self.root, self.path, Event()).body)
        body = json.loads(review.body)
        self.assertEqual(body['session_id'], json.loads(self.prepare().body)['session_id'])
        self.assertEqual(body, {'session_id': self.marker.read_text(), 'consent': True,
                                'session': {'schema': 'kiseki.drive-summary/1', 'origin': 'measured',
                                            'state': 'closed', 'summary': review.summary}})
        self.assertEqual(set(review.summary), {'duration_ms', 'observed_ms', 'moving_ms', 'distance_m',
                                               'speed_source', 'coolant_max_c', 'oil_max_c'})
        self.assertEqual(review.summary['coolant_max_c'], 81)
        self.assertIsNone(review.summary['oil_max_c'])
        self.assertNotIn(b'2000-01', review.body)
        self.marker.unlink()
        with self.assertRaises((ValueError, OSError)):
            prepare_summary(self.root, self.path, Event())

    def test_summary_rejects_extra_or_impossible_values_instead_of_sending_detail(self):
        from unittest.mock import patch

        data = dict(duration_ms=100, observed_ms=100, moving_ms=0, distance_m=0, speed_source='gps',
                    coolant_max_c=None, oil_max_c=None)
        for change in ({'lat_deg': 1}, {'coolant_max_c': True}, {'distance_m': 17},
                       {'duration_ms': 99}, {'speed_source': None}, {'moving_ms': -1},
                       {'observed_ms': 0, 'moving_ms': None, 'distance_m': None, 'speed_source': None}):
            with patch('dm_summary.compute_closed', return_value={**data, **change}):
                with self.assertRaises(ValueError):
                    prepare_summary(self.root, self.path, Event())

    def test_no_open_malformed_external_or_symlinked_sessions(self):
        for text in ('', 'a' * 32, uuid4().hex + 'bad'):
            self.marker.write_text(text)
            with self.assertRaises(ValueError):
                self.prepare()
        self.marker.unlink()
        with self.assertRaises((ValueError, OSError)):
            self.prepare()
        self.marker.write_text(uuid4().hex)
        with self.assertRaises(ValueError):
            prepare(self.root.parent, self.path, False, False, Event())
        for path in (self.path, self.obd, self.marker):
            target = path.rename(self.root / 'other')
            path.symlink_to(target)
            with self.assertRaises((ValueError, OSError)):
                self.prepare()
            path.unlink()
            target.rename(path)
        self.obd.write_text(self.obd.read_text().replace('750', 'nan'))
        with self.assertRaises(ValueError):
            self.prepare()

    def test_long_recording_is_bounded_and_preserves_last_point(self):
        with self.path.open('w') as f:
            f.write(self.header)
            for i in range(5000):
                f.write(self.row.replace('604799990', str(i * 40)))
        review = self.prepare()
        self.assertLessEqual(len(review.body), 8 * 1024 * 1024)
        self.assertGreater(review.stride, 1)
        samples = json.loads(review.body)['session']['samples']
        speed = [r['t_ns'] for r in samples if r['device'] == 'gps-1' and r['channel'] == 'speed_kmh']
        self.assertEqual((speed[0], speed[-1]), (0, 199_960_000_000))
        self.assertIn('rpm', {r['channel'] for r in samples})


    def long_gps(self, count, step_ms):
        from datetime import datetime, timedelta, timezone

        start = datetime(2000, 1, 2, tzinfo=timezone.utc)
        with self.path.open('w') as f:
            f.write(self.header)
            for n in range(count):
                t = start + timedelta(milliseconds=n * step_ms)
                rx = t + timedelta(milliseconds=n % 2)
                f.write(f'{rx.isoformat()},{n * step_ms},3D,10,-1.25,2.5,1,20,90,1,1,0,0,1,0,0,0,{t.isoformat()}\n')

    def test_contiguous_window_excludes_other_channels_and_preserves_original_times(self):
        self.long_gps(9020, 40)
        self.assertEqual(excerpt_duration(self.root, self.path, Event()), 360)
        result = prepare_excerpt(self.root, self.path, Event(), start_s=60, position=True, speed=True, utc=True)
        self.assertLessEqual(len(result.body), 8 * 1024**2)
        body = json.loads(result.body)
        self.assertEqual(body['session_id'], self.marker.read_text())
        samples = body['session']['samples']
        self.assertEqual({r['channel'] for r in samples}, {'fix', 'lat_deg', 'lon_deg', 'speed_kmh'})
        self.assertTrue(all(r['device'] == 'gps-1' for r in samples))
        fixes = [r for r in samples if r['channel'] == 'fix']
        self.assertEqual([r['seq'] for r in fixes], list(range(1501, 9001)))
        self.assertEqual((fixes[1]['t_ns'], fixes[1]['rx_ns']), (60_040_000_000, 60_041_000_000))
        self.assertEqual(fixes[1]['gps_utc_ns'], 946771260040000000)
        tail = prepare_excerpt(self.root, self.path, Event(), start_s=360, position=True)
        self.assertEqual([r.count for r in tail.ranges], [20, 20, 20])
        self.assertTrue(all(r['gps_utc_ns'] is None for r in json.loads(tail.body)['session']['samples']))
        with self.assertRaises(ValueError):
            prepare_excerpt(self.root, self.path, Event(), start_s=361, position=True)

    def test_frame_cap_does_not_skip_to_last_frame(self):
        self.long_gps(8200, 20)
        result = prepare_excerpt(self.root, self.path, Event(), position=True)
        self.assertEqual([r.count for r in result.ranges], [8000, 8000, 8000])
        self.assertEqual(json.loads(result.body)['session']['samples'][-1]['seq'], 8000)

    def test_excerpt_requires_location_and_retains_missing_fixes(self):
        with self.assertRaises(ValueError):
            prepare_excerpt(self.root, self.path, Event(), utc=True)
        review = prepare_excerpt(self.root, self.path, Event(), position=True)
        rows = json.loads(review.body)['session']['samples']
        self.assertEqual([(r['channel'], r['value'], r['quality']) for r in rows if r['seq'] == 2],
                         [('fix', 0, 'valid'), ('lat_deg', None, 'missing'), ('lon_deg', None, 'missing')])
        self.path.write_text(self.header + self.row)
        with self.assertRaises(ValueError):
            prepare_excerpt(self.root, self.path, Event(), position=True)
        stop = Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            prepare_excerpt(self.root, self.path, stop, position=True)
