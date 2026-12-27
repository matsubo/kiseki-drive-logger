# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from threading import Event
from uuid import uuid4

from dm_web_recording import prepare
from dm_web_v2 import MAX_REQUEST_BYTES, SCHEMA, TooLong, _command, encode, prepare_v2


HEADER = ('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,heading_deg,'
          'hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n')
OBD_HEADER = 'received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v\n'
POSITION = {'lat_deg', 'lon_deg', 'alt_msl_m', 'heading_deg', 'hacc_m', 'pdop'}
# What the scale table allows (Web: device2._DECIMAL / _BINARY).
SCALES = {1, 0.1, 0.01, 0.001, 0.0001, 1e-05, 1e-06, 1e-07, 1e-08, 1e-09}


def stamp(ms):
    return f'2000-01-02T00:{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}000Z'


def utc(ms):
    return f'2000-01-02 00:{ms // 60000:02}:{ms // 1000 % 60:02}.{ms % 1000:03}000+00:00'


def write_recording(root, rows=60, obd=True):
    """A synthetic 25 Hz run: values as the recorder writes them (Python reprs), including speeds
    and throttle with more than nine decimals, a fix lost for a while and every OBD PID."""
    path = root / 'racebox-20000101-235959-x9h6f3g2.csv'
    lines = [HEADER]
    for i in range(rows):
        ms = 100 + i * 40
        fix = 'NO FIX' if 10 <= i < 14 else '3D'
        valid = fix == '3D'
        speed = (12345 + i * 7) * 0.0036
        cells = [stamp(ms + 3), str(1000 + i * 40), fix, str(9 + i % 3),
                 repr((351234567 + i * 31) / 10_000_000) if valid else '',
                 repr((1397654321 - i * 43) / 10_000_000) if valid else '',
                 repr((45120 + i) / 1000) if valid else '', repr(speed) if valid else '',
                 repr((35990000 + i * 1000) % 36000000 / 100_000) if valid else '',
                 repr((1500 + i) / 1000) if valid else '', repr((120 + i % 5) / 100) if valid else '',
                 repr((i * 7 % 400 - 200) / 1000), repr(-0.016), repr(1.02), repr(i / 100), repr(-i / 100),
                 repr(0.0), utc(ms) if valid else '']
        lines.append(','.join(cells) + '\n')
    path.write_text(''.join(lines))
    if obd:
        names = OBD_HEADER.strip().split(',')
        rows_obd = [OBD_HEADER]
        for i in range(rows):
            ms = 120 + i * 40
            pid = 1 + i % 9
            value = {1: (3000 + i * 9) / 4, 2: i % 50, 3: 88 + i // 30, 4: '', 5: 101, 6: 100 + i % 80,
                     7: 30, 8: (77 + i) * 100 / 255, 9: (13800 + i) / 1000}[pid]
            if value == '':
                continue
            cells = [''] * len(names)
            cells[0], cells[pid] = stamp(ms), repr(value) if isinstance(value, float) else str(value)
            rows_obd.append(','.join(cells) + '\n')
        path.with_suffix('.obd.csv').write_text(''.join(rows_obd))
    path.with_suffix('.closed').write_text(uuid4().hex)
    return path


def undelta(items):
    out, total = [], 0
    for step in items:
        if step is None:
            out.append(None)
        else:
            total += step
            out.append(total)
    return out


def decode(body):
    return json.loads(gzip.decompress(body))


def canonical(part):
    return json.dumps(part, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def streams(session):
    """(device, channel) -> (seq list, t list, utc list, exact decimals)"""
    def clock(item):
        size = len(item['t_ns'])
        t = undelta(item['t_ns'])
        rx = t if item['rx_ns'] is None else undelta(item['rx_ns'])
        stamps = [None] * size if item['gps_utc_ns'] is None else undelta(item['gps_utc_ns'])
        return list(range(item['seq0'], item['seq0'] + size)), t, rx, stamps

    receivers = {item['device']: item for item in session['streams'] if 'columns' in item and 't_ns' in item}
    found = {}
    for item in session['streams']:
        if 'frame_of' in item:
            seq, t, rx, _ = clock(receivers[item['frame_of']])
            stamps = [None] * len(t)
        else:
            seq, t, rx, stamps = clock(item)
        columns = item.get('columns') or {item['channel']: item}
        for name, column in columns.items():
            scale = Decimal(repr(column['scale']))
            values = [None if v is None else Decimal(v) * scale for v in undelta(column['v'])]
            found[item['device'], name] = seq, t, rx, stamps, values, column['scale'], column['unit']
    return found


class EncoderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = write_recording(self.root)

    def v2(self, position=True, utc=True, **limits):
        return prepare_v2(self.root, self.path, position, utc, Event(), **limits)

    def test_every_row_and_channel_matches_v1_at_its_seq_and_time(self):
        prepared = self.v2()
        self.assertFalse(prepared.parts)
        session = decode(prepared.body(0, {'consent': True}))['session']
        self.assertEqual((session['schema'], session['origin'], session['state'], session['include']),
                         (SCHEMA, 'measured', 'closed', {'position': True, 'utc': True}))
        found = streams(session)
        self.assertEqual({channel for _, channel in found} - {'fix', 'satellites'}, {
            'lat_deg', 'lon_deg', 'alt_msl_m', 'speed_kmh', 'heading_deg', 'hacc_m', 'pdop', 'lon_g', 'lat_g',
            'vert_g', 'roll_dps', 'pitch_dps', 'yaw_dps', 'rpm', 'coolant_c', 'baro_kpa', 'map_kpa', 'intake_c',
            'throttle_pct', 'voltage_v'})
        self.assertEqual(len(found['gps-1', 'speed_kmh'][0]), 60)  # Every row: nothing thinned.
        self.assertEqual(found['obd-1', 'voltage_v'][2], found['obd-1', 'voltage_v'][1])  # rx_ns null
        v1 = json.loads(prepare(self.root, self.path, True, True, Event()).body)['session']['samples']
        self.assertGreater(len(v1), 600)
        checked = rounded = 0
        for sample in v1:
            seq, t, rx, stamps, values, scale, unit = found[sample['device'], sample['channel']]
            i = seq.index(sample['seq'])
            self.assertEqual((t[i], rx[i], stamps[i], unit), (sample['t_ns'], sample['rx_ns'], sample['gps_utc_ns'],
                                                               sample['unit']))
            if sample['value'] is None:
                self.assertIsNone(values[i])
                continue
            # The Web's rule: v1's decimal (its repr), rounded half-even to the column's decimals.
            old = Decimal(repr(sample['value']))
            places = -Decimal(repr(scale)).as_tuple().exponent if scale != 1 else 0
            self.assertEqual(values[i], old.quantize(Decimal(1).scaleb(-places), ROUND_HALF_EVEN))
            rounded += values[i] != old
            checked += 1
        self.assertGreater(checked, 600)
        self.assertGreater(rounded, 10)  # GPS speed and throttle reprs longer than nine decimals.

    def test_exact_decimals_use_the_fewest_places_and_only_allowed_scales(self):
        found = streams(decode(self.v2().body(0, {}))['session'])
        scales = {channel: scale for (device, channel), (*_, scale, _unit) in found.items() if device != 'obd-1'}
        scales |= {channel: scale for (device, channel), (*_, scale, _unit) in found.items()
                   if device == 'obd-1' and channel != 'speed_kmh'}
        self.assertEqual({k: scales[k] for k in ('fix', 'satellites', 'lat_deg', 'alt_msl_m', 'heading_deg',
                                                 'pdop', 'lon_g', 'rpm', 'baro_kpa', 'voltage_v')},
                         {'fix': 1, 'satellites': 1, 'lat_deg': 1e-07, 'alt_msl_m': 0.001, 'heading_deg': 0.01,
                          'pdop': 0.01, 'lon_g': 0.001, 'rpm': 0.01, 'baro_kpa': 1, 'voltage_v': 0.001})
        self.assertEqual(scales['speed_kmh'], 1e-09)
        self.assertTrue(set(scales.values()) <= SCALES)
        fix = found['gps-1', 'fix'][4]
        self.assertEqual(fix[9:15], [3, 0, 0, 0, 0, 3])
        self.assertEqual(found['gps-1', 'lat_deg'][4][10:14], [None] * 4)

    def test_scales_are_written_as_the_contract_lists_them(self):
        from dm_web_v2 import _SCALES
        self.assertEqual([json.dumps(scale) for scale in _SCALES],
                         ['1', '0.1', '0.01', '0.001', '0.0001', '1e-05', '1e-06', '1e-07', '1e-08', '1e-09'])

    def test_position_and_utc_only_as_included(self):
        session = decode(self.v2(position=False, utc=False).body(0, {}))['session']
        self.assertEqual(session['include'], {'position': False, 'utc': False})
        found = streams(session)
        self.assertFalse({channel for _, channel in found} & POSITION)
        self.assertTrue(all(stamp is None for item in found.values() for stamp in item[3]))
        session = decode(self.v2(position=True, utc=False).body(0, {}))['session']
        self.assertTrue(POSITION <= {channel for _, channel in streams(session)})
        self.assertIsNone(session['streams'][0]['gps_utc_ns'])

    def test_body_is_one_gzip_member_with_the_envelope_and_canonical_session(self):
        prepared = self.v2()
        fields = {'operator': 'passenger', 'consent': True, 'session_id': self.path.with_suffix('.closed').read_text()}
        body = prepared.body(0, fields)
        self.assertEqual(body[:2], b'\x1f\x8b')
        plain = gzip.decompress(body)
        data = json.loads(plain)
        self.assertEqual({k: v for k, v in data.items() if k != 'session'}, fields)
        self.assertIn(canonical(data['session']), plain)
        self.assertEqual(prepared.body(0, fields), body)  # Deterministic: a lost reply is resent unchanged.
        self.assertEqual(prepared.session_id, fields['session_id'])
        self.assertLessEqual(len(body), prepared.size + 200)

    def test_parts_split_by_time_continue_and_hash_as_the_web_checks(self):
        self.path = write_recording(self.root, rows=2000)
        whole = streams(decode(self.v2().body(0, {}))['session'])
        prepared = self.v2(max_request_bytes=2200)
        self.assertTrue(prepared.parts)
        self.assertGreaterEqual(prepared.count, 3)
        parts = [decode(prepared.body(i, {'index': i}))['part'] for i in range(prepared.count)]
        for i, part in enumerate(parts):
            self.assertLessEqual(len(prepared.body(i, {'index': i, 'sha256': prepared.sha256})), 2200)
            self.assertEqual({k: v for k, v in part.items() if k != 'streams'},
                             {k: v for k, v in parts[0].items() if k != 'streams'})
        self.assertEqual(prepared.sha256, hashlib.sha256(b''.join(canonical(p) for p in parts)).hexdigest())
        joined = {}
        for part in parts:
            for key, (seq, t, rx, stamps, values, scale, unit) in streams(part).items():
                if key in joined:
                    before = joined[key]
                    self.assertEqual(seq[0], before[0][-1] + 1)
                    self.assertGreaterEqual(t[0], before[1][-1])
                    self.assertEqual(scale, before[5])
                    joined[key] = tuple(a + b for a, b in zip(before[:5], (seq, t, rx, stamps, values))) + (scale, unit)
                else:
                    joined[key] = seq, t, rx, stamps, values, scale, unit
        self.assertEqual(joined, whole)

    def test_parts_also_keep_each_inflated_body_under_the_decoded_limit_with_room(self):
        self.path = write_recording(self.root, rows=2000)
        whole = self.v2()
        limit = whole.decoded // 2 + 2000  # The gzip body fits one request easily; inflated, it does not.
        prepared = self.v2(max_decoded_bytes=limit)
        self.assertTrue(prepared.parts)
        fields = {'operator': 'passenger', 'consent': True, 'session_id': prepared.session_id, 'upload_id': str(uuid4()),
                  'index': 63, 'count': 64, 'sha256': prepared.sha256, 'accepts': ['recording_exists'],
                  'replace': str(uuid4())}
        for i in range(prepared.count):
            self.assertLessEqual(len(gzip.decompress(prepared.body(i, fields))), limit * 0.95)

    def test_out_of_range_or_changed_recordings_are_not_encoded(self):
        text = self.path.read_text().splitlines(keepends=True)
        cells = text[1].split(',')
        cells[8] = '360.0'
        self.path.write_text(text[0] + ','.join(cells) + ''.join(text[2:]))
        with self.assertRaises(ValueError):
            self.v2()

    def test_mode_hints_from_the_recording(self):
        self.path.with_suffix('.mode.csv').write_text(
            'received_utc,mode,course\n'
            f'{stamp(100)},circuit,tsukuba-tc2000\n{stamp(900)},circuit,tsukuba-tc2000\n{stamp(1500)},street,\n')
        session = decode(self.v2().body(0, {}))['session']
        # The first row arrives 103 ms in: hints share the recording clock, never before its start.
        self.assertEqual(session['hints'], {'mode': [['circuit', 0], ['street', 1_397_000_000]],
                                            'course': {'id': 'tsukuba-tc2000'}})
        self.assertEqual(self.v2().hints, session['hints'])  # Shown on the review screens.
        # Without location the course (where the run was) stays on the handheld; the mode goes.
        hidden = self.v2(position=False)
        self.assertEqual(decode(hidden.body(0, {}))['session']['hints'],
                         {'mode': [['circuit', 0], ['street', 1_397_000_000]]})
        self.assertNotIn(b'tsukuba', gzip.decompress(hidden.body(0, {})))
        self.path.with_suffix('.mode.csv').write_text('received_utc,mode,course\nbroken')
        self.assertNotIn('hints', decode(self.v2().body(0, {}))['session'])

    def test_the_g_zero_and_what_the_car_gave_beside_the_run_are_not_sent(self):
        from dm_web_recording import prepare_summary

        def bodies():
            return (gzip.decompress(self.v2().body(0, {})), prepare(self.root, self.path, True, True, Event()).body,
                    prepare_summary(self.root, self.path, Event()).body)

        before = bodies()
        self.path.with_suffix('.gzero.csv').write_text(
            f'received_utc,zero,pitch_deg,roll_deg,heading_deg\n{stamp(100)},auto,12.34,-5.67,89.01\n')
        self.path.with_suffix('.fuel.csv').write_text(
            f'received_utc,supported_pids,fuel_rate_lph\n{stamp(100)},0C 5E,\n{stamp(200)},,987.654\n')
        self.path.with_suffix('.car.csv').write_text(
            f'received_utc,raw,supported_pids,fuel_rate_lph\n{stamp(100)},0951:01,0C 5E\n{stamp(200)},015E:4D27,,987.654\n')
        after = bodies()
        self.assertEqual([len(body) for body in after], [len(body) for body in before])
        for body in after:
            for text in (b'gzero', b'pitch_deg', b'12.34', b'89.01', b'fuel_rate', b'supported', b'987.654', b'4D27'):
                self.assertNotIn(text, body)

    def test_more_values_than_the_web_takes_is_refused_not_thinned(self):
        found = streams(decode(self.v2().body(0, {}))['session'])
        values = sum(len(item[0]) for item in found.values())  # As the Web counts: every channel's rows.
        self.assertEqual(self.v2(max_values=values).rows, 60)
        with self.assertRaises(TooLong) as caught:
            self.v2(max_values=values // 4)
        # How long a run recorded like this one can be: the limit's share of its values, of its length.
        span = 2.377 / 3600  # From the first GPS row to the last OBD row, 17 ms after the last GPS row.
        self.assertAlmostEqual(caught.exception.hours, values // 4 / values * span, places=9)
        self.assertNotIn('4時間', str(caught.exception))
        self.assertEqual(str(caught.exception), '長すぎて詳細では送れません（約 0.0 時間まで）')

    def set_back(self, row, ms):
        """From the row'th data row on, the receipt times of both files `ms` earlier, as a time sync while
        recording left them (0.7.4 and earlier stamped rows with the wall clock)."""
        for name in (self.path, self.path.with_suffix('.obd.csv')):
            lines = name.read_text().splitlines(keepends=True)
            for i in range(row + 1, len(lines)):
                cell, rest = lines[i].split(',', 1)
                moved = datetime.fromisoformat(cell) - timedelta(milliseconds=ms)
                lines[i] = moved.strftime('%Y-%m-%dT%H:%M:%S.%fZ') + ',' + rest
            name.write_text(''.join(lines))

    def test_a_clock_set_back_by_up_to_a_second_is_held_at_the_previous_receipt(self):
        self.set_back(30, 1000)
        found = streams(decode(self.v2().body(0, {}))['session'])
        self.assertEqual(len(found['gps-1', 'speed_kmh'][0]), 60)  # Every row still sent.
        for _, t, rx, *_ in found.values():
            self.assertEqual(t, sorted(t))
            self.assertEqual(rx, sorted(rx))
        prepare(self.root, self.path, True, True, Event())  # v1 too.
        from dm_summary import compute
        self.assertEqual(compute(self.root, self.path, Event())['duration_ms'], 59 * 40)  # By the receiver's clock.

    def test_a_clock_set_back_by_more_than_a_second_is_still_refused(self):
        self.set_back(30, 1100)  # 1.06 s before the row it follows.
        with self.assertRaisesRegex(ValueError, 'Regressed'):
            self.v2()

    def test_obd_only_and_gps_only_recordings(self):
        self.path.with_suffix('.obd.csv').unlink()
        found = streams(decode(self.v2().body(0, {}))['session'])
        self.assertFalse(any(device == 'obd-1' for device, _ in found))


class SubprocessTest(unittest.TestCase):
    """The encode runs in its own niced process: the app's threads (recorder, BLE, drawing) keep the GIL."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = write_recording(self.root, rows=2000)

    def leftovers(self):
        return sorted(p.name for p in self.root.iterdir() if p.name.startswith('.'))

    def test_the_same_bodies_as_in_process_from_a_niced_process(self):
        for limit in (MAX_REQUEST_BYTES, 2200):
            inline = prepare_v2(self.root, self.path, True, False, Event(), max_request_bytes=limit)
            apart = encode(self.root, self.path, True, False, Event(), max_request_bytes=limit)
            self.assertEqual((apart.count, apart.sha256, apart.rows, apart.utc_count, apart.include, apart.decoded),
                             (inline.count, inline.sha256, inline.rows, inline.utc_count, inline.include, inline.decoded))
            self.assertEqual(apart.ranges, inline.ranges)
            fields = {'consent': True, 'session_id': inline.session_id}
            self.assertEqual([apart.body(i, fields) for i in range(apart.count)],
                             [inline.body(i, fields) for i in range(inline.count)])
            self.assertGreaterEqual(apart.niceness, 10)
        self.assertEqual(self.leftovers(), [])

    def test_encoding_says_how_far_it_is_from_reading_to_the_last_value(self):
        # 0.7.9 showed 「1 / 17 件」 for 35 s with nothing moving.
        (self.root / 'long').mkdir()
        path = write_recording(self.root / 'long', rows=12000)
        reported = []
        inline = prepare_v2(path.parent, path, True, True, Event(), progress=reported.append)
        self.assertEqual(reported, sorted(reported))
        self.assertTrue(any(0 < f < .7 for f in reported))  # While reading the rows,
        self.assertEqual(reported[-1], 1.0)  # and to the last value serialized.
        seen = []
        apart = encode(path.parent, path, True, True, Event(), progress=seen.append)
        self.assertTrue(seen and all(0 < f <= 1 for f in seen))  # From the child, about four a second.
        fields = {'consent': True, 'session_id': inline.session_id}
        self.assertEqual(apart.body(0, fields), inline.body(0, fields))

    def test_only_short_cell_texts_are_kept_parsed(self):
        # Kept by count: 4096 long numerals would hold far more memory than the values they stand for.
        from dm_web_v2 import _Column
        column = _Column('speed_kmh', 'km/h')
        for text in ('12.5', '12.' + '5' * 80, '12.5'):
            column.add(text)
        self.assertEqual(list(column.seen), ['12.5'])
        self.assertEqual(len(column.data), 3)

    def test_a_running_encoder_gives_way_when_a_recording_starts(self):
        from dm_web_v2 import give_way
        (self.root / 'long').mkdir()
        path = write_recording(self.root / 'long', rows=30000)
        prepared = encode(path.parent, path, True, True, Event(), niceness=0, progress=lambda f: give_way())
        self.assertEqual(prepared.niceness, 10)

    def test_parked_the_encoder_runs_at_the_apps_own_priority(self):
        # Nothing to protect while no recording runs: the owner waited 35 s on the H700 at nice 10.
        prepared = encode(self.root, self.path, True, False, Event(), niceness=0)
        self.assertEqual(prepared.niceness, os.nice(0))

    def test_cells_parsed_once_give_the_same_body_however_few_are_kept(self):
        inline = prepare_v2(self.root, self.path, True, True, Event())
        with patch('dm_web_v2._SEEN', 3):  # Forgotten and parsed again every few cells.
            forgetful = prepare_v2(self.root, self.path, True, True, Event())
        fields = {'consent': True, 'session_id': inline.session_id}
        self.assertEqual(forgetful.body(0, fields), inline.body(0, fields))

    def test_nothing_is_written_to_the_recording_card(self):
        # A card that cannot be written still sends; an earlier build's leftovers for any run go.
        stale = self.root / '.racebox-19990101-000000-old00000.v2-0123456789abcdef'
        stale.write_bytes(b'x' * 1000)
        self.root.chmod(0o500)
        self.addCleanup(self.root.chmod, 0o700)
        before = sorted(p.name for p in self.root.iterdir())
        prepared = encode(self.root, self.path, True, True, Event())
        self.assertEqual(prepared.rows, 2000)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), before)  # Read-only: not even cleaned.
        self.root.chmod(0o700)
        encode(self.root, self.path, True, True, Event())
        self.assertEqual(self.leftovers(), [])

    def test_errors_keep_their_kind_and_leave_nothing_behind(self):
        with self.assertRaises(TooLong) as caught:
            encode(self.root, self.path, True, True, Event(), max_values=10)
        inline = prepare_v2
        with self.assertRaises(TooLong) as there:
            inline(self.root, self.path, True, True, Event(), max_values=10)
        self.assertEqual(str(caught.exception), str(there.exception))  # The figure comes back from the encoder.
        self.path.write_text('received_utc,something_else\n')
        with self.assertRaises(ValueError):
            encode(self.root, self.path, True, True, Event())
        with self.assertRaises(FileNotFoundError):
            encode(self.root, self.root / 'racebox-20000101-000000-gone0000.csv', True, True, Event())
        self.assertEqual(self.leftovers(), [])

    def test_an_unreadable_report_is_a_passing_error_not_bad_data(self):
        # The interpreter itself can exit 2 (it does on a fatal error): never mark the run unsendable.
        junk = [sys.executable, '-c', 'import sys; sys.stderr.write("Fatal Python error\\n"); sys.exit(2)']
        with patch('dm_web_v2._command', return_value=junk), self.assertRaises(OSError) as caught:
            encode(self.root, self.path, True, True, Event())
        self.assertNotIsInstance(caught.exception, (ValueError, FileNotFoundError))

    def test_the_child_starts_like_the_app_and_cannot_be_dumped(self):
        command = _command(['a'])
        self.assertEqual(command[1:6], ['-B', '-P', '-s', '-S', '-c'])
        prepared = encode(self.root, self.path, False, False, Event())
        if sys.platform == 'linux':
            self.assertEqual(prepared.dumpable, 0)  # PR_SET_DUMPABLE 0, as drive_mode_ui does.

    def test_a_stop_ends_the_process_at_once(self):
        long = write_recording(self.root, rows=60000)
        stop, spawned, real = Event(), [], subprocess.Popen

        def spawn(*args, **kwargs):
            spawned.append(real(*args, **kwargs))
            return spawned[-1]

        timer = threading.Timer(.3, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with patch('dm_web_v2.subprocess.Popen', side_effect=spawn), self.assertRaises(InterruptedError):
            encode(self.root, long, True, True, stop)
        process, = spawned
        self.assertIsNotNone(process.poll())  # Killed and reaped, never left running.
        self.assertEqual(self.leftovers(), [])


class OlderLayoutTest(unittest.TestCase):
    """Recordings from before the GPS UTC column (17 columns, no gps_utc) are read by mapping their columns."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        path = write_recording(self.root, rows=40)
        lines = path.read_text().splitlines(keepends=True)
        path.write_text(lines[0].replace(',gps_utc', '') + ''.join(l.rsplit(',', 1)[0] + '\n' for l in lines[1:]))
        self.path = path

    def test_every_row_is_sent_without_utc(self):
        prepared = prepare_v2(self.root, self.path, True, True, Event())
        found = streams(decode(prepared.body(0, {}))['session'])
        self.assertEqual((prepared.rows, prepared.utc_count), (40, 0))
        self.assertEqual(len(found['gps-1', 'lat_deg'][0]), 40)
        self.assertTrue(all(stamp is None for stamp in found['gps-1', 'speed_kmh'][3]))
        v1 = json.loads(prepare(self.root, self.path, True, False, Event()).body)['session']['samples']
        self.assertEqual(len([s for s in v1 if s['channel'] == 'speed_kmh' and s['device'] == 'gps-1']), 40)

    def test_its_summary_is_computed_for_the_history(self):
        from dm_summary import compute
        summary = compute(self.root, self.path, Event())
        self.assertGreater(summary['observed_ms'], 0)

    def test_a_row_of_another_width_is_still_refused(self):
        with self.path.open('a') as out:
            out.write('2000-01-02T00:01:00.000000Z,1,3D\n')
        with self.assertRaises(ValueError):
            prepare_v2(self.root, self.path, True, True, Event())


class RawFixColumnsTest(unittest.TestCase):
    """0.7.6 adds the RaceBox's raw fix status and flags as trailing columns: kept on the card, never sent."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = write_recording(self.root, rows=40)
        self.plain = self.root / 'plain'
        self.plain.mkdir()
        self.plain_path = self.plain / self.path.name
        for part in self.root.glob(self.path.stem + '.*'):
            (self.plain / part.name).write_bytes(part.read_bytes())
        lines = self.path.read_text().splitlines(keepends=True)
        self.path.write_text(lines[0].replace('\n', ',fix_status,fix_flags,coord_flags\n')
                             + ''.join(l.replace('\n', ',3,33,0\n') for l in lines[1:]))

    def test_they_are_read_and_left_out_of_every_upload(self):
        raw = prepare_v2(self.root, self.path, True, True, Event())
        plain = prepare_v2(self.plain, self.plain_path, True, True, Event())
        self.assertEqual(decode(raw.body(0, {}))['session'], decode(plain.body(0, {}))['session'])
        v1 = prepare(self.root, self.path, True, True, Event()).body
        self.assertEqual(json.loads(v1)['session'], json.loads(prepare(self.plain, self.plain_path, True, True,
                                                                       Event()).body)['session'])
        self.assertNotIn(b'fix_flags', v1)
        from dm_summary import compute
        self.assertEqual(compute(self.root, self.path, Event()), compute(self.plain, self.plain_path, Event()))

    def test_a_row_of_another_width_is_still_refused(self):
        with self.path.open('a') as out:
            out.write('2000-01-02T00:01:00.000000Z,1,3D\n')
        with self.assertRaises(ValueError):
            prepare_v2(self.root, self.path, True, True, Event())


if __name__ == '__main__':
    unittest.main()
