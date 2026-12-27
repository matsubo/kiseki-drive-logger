# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import redirect_stdout
from dataclasses import asdict, replace
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt import export


FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'intake-racechrono-v3.csv.txt'
MS = 1_000_000


def chart_data(path):
    payload = path.read_text().split('<script type="application/json" id="payload">', 1)[1].split('</script>', 1)[0]
    return json.loads(payload)['panels']


class IntakeCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.root = self.work / 'private'
        self.root.mkdir(mode=0o700)
        self.source = self.work / 'sensitive-name.csv'
        self.source.write_bytes(FIXTURE.read_bytes())


class IntakeTest(IntakeCase):
    def cli(self, *options, expected=0):
        proc = subprocess.run([sys.executable, '-B', '-m', 'glt.intake', '--root', self.root,
                               '--owner', 'member-44', '--vehicle', 'vehicle-12', '--session', 'private-34',
                               *options], text=True, capture_output=True, timeout=5)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        for private in (str(self.work), 'sensitive-name', 'member-44', 'vehicle-12', 'private-34',
                        'Fabricated', '946771', '-1.25', 'Traceback'):
            self.assertNotIn(private, proc.stdout + proc.stderr)
        return json.loads(proc.stdout) if not expected else proc.stderr

    def test_cli_does_not_mutate_search_or_disclose_sources_and_replays_without_source(self):
        self.source.chmod(0o400)
        before = self.source.stat().st_mtime_ns, self.source.read_bytes()
        (self.work / 'sibling.csv').write_text('not telemetry')
        first = self.cli('--consent', '--file', self.source)
        self.assertEqual(first['status'], 'accepted')
        self.assertEqual(first['channels']['speed_kmh'], {'valid': 4, 'missing': 1})
        self.assertEqual((self.source.stat().st_mtime_ns, self.source.read_bytes()), before)
        self.source.rename(self.work / 'renamed.csv')
        self.assertEqual(self.cli('--consent', '--file', self.work / 'renamed.csv')['status'], 'duplicate')
        self.assertEqual(self.cli('--consent', '--replay')['channels'], first['channels'])
        gap = self.cli('--consent', '--replay', '--epoch', '0', '--at-ms', '300')
        self.assertEqual(gap['available_channels'], [])
        at_zero = self.cli('--consent', '--replay', '--epoch', '0', '--at-ms', '40')
        self.assertIn('speed_kmh', at_zero['available_channels'])
        self.assertNotIn('rpm', at_zero['available_channels'])
        for artifact in self.root.iterdir():
            self.assertEqual(artifact.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(b'Fabricated', artifact.read_bytes())

    def test_offline_chart_requires_own_consent_and_exposes_only_relative_nonlocation_traces(self):
        chart = self.work / 'review.html'
        self.cli('--consent', '--file', self.source)
        self.cli('--consent', '--replay', '--output', chart, expected=2)
        self.cli('--export-consent', '--replay', '--output', chart, expected=2)
        self.assertFalse(chart.exists())
        args = ('--consent', '--export-consent', '--replay', '--output', chart)
        self.cli(*args)
        self.assertEqual(chart.stat().st_mode & 0o777, 0o600)
        page = chart.read_text()
        for sensitive in (str(self.work), 'private-34', 'vehicle-12', 'member-44', 'sensitive-name',
                          'gps-100', 'obd-300', '946771', '-1.25', '2.500004', 'Fabricated'):
            self.assertNotIn(sensitive, page)
        panel, = chart_data(chart)
        self.assertEqual(panel['duration_ns'], 680*MS)
        speed, rpm = panel['channels']
        self.assertEqual([speed['key'], rpm['key']], ['speed_kmh', 'rpm'])
        self.assertEqual(speed['runs'], [[[0, 36], [40*MS, 0]], [[640*MS, 43.2]], [[680*MS, 46.8]]])
        self.assertEqual(speed['stats']['average'], 18)
        self.assertAlmostEqual(speed['stats']['coverage'], 40/680)
        self.assertIsNone(rpm['stats']['average'])
        self.cli(*args, expected=2)
        self.assertEqual(chart.read_text(), page)
        alias = self.work / 'alias'
        alias.symlink_to(self.root)
        self.cli(*args[:-1], alias / 'unsafe.html', expected=2)
        self.assertFalse((self.root / 'unsafe.html').exists())

    def test_private_export_keeps_five_metric_values_not_hidden_channels_or_device_clocks(self):
        template = {'device': 'obd-17', 'epoch': 85, 'seq': 1, 't_ns': 112233445566,
                    'rx_ns': 123456789, 'gps_utc_ns': None, 'quality': 'valid'}
        traces = [('speed_kmh', 'km/h', 35), ('gear', 'gear', 2), ('rpm', 'rpm', 1234),
                  ('coolant_c', '°C', 80), ('throttle_pct', '%', 10)]
        rows = [{**template, 'channel': key, 'unit': unit, 'value': value} for key, unit, value in traces]
        rows.append({**template, 'channel': 'boost_bar', 'unit': 'bar', 'value': None, 'quality': 'missing'})
        rows += [{**s, 'seq': 2, 't_ns': s['t_ns'] + 120*MS} for s in rows]
        document = {'schema': 'glt.export/1', 'origin': 'synthetic', 'samples': rows}
        self.source.write_text(json.dumps(document))
        self.cli('--consent', '--file', self.source)
        chart = self.work / 'review.html'
        self.cli('--consent', '--export-consent', '--replay', '--output', chart)
        panel, = chart_data(chart)
        self.assertEqual(panel['duration_ns'], 120*MS)
        self.assertEqual({s['key']: s['stats']['minimum'] for s in panel['channels']},
                         {key: v for key, _, v in traces})
        for private in ('112233445566', '123456789', 'obd-17'):
            self.assertNotIn(private, chart.read_text())

    def test_reset_clock_never_splices_independent_traces_or_creates_fake_time(self):
        header = 'device,epoch,seq,t_ns,rx_ns,gps_utc_ns,channel,unit,value,quality\n'
        self.source.write_text(header + 'obd-1,1,1,0,1,,rpm,rpm,1000,valid\n'
                               'obd-1,1,2,50000000,2,,rpm,rpm,2000,valid\n'
                               'obd-1,2,1,0,1,,rpm,rpm,3000,valid\n')
        self.cli('--consent', '--file', self.source)
        chart = self.work / 'reset.html'
        self.cli('--consent', '--export-consent', '--replay', '--output', chart)
        first, second = chart_data(chart)
        self.assertEqual(first['duration_ns'], 50*MS)
        self.assertEqual(second['duration_ns'], 0)
        self.assertEqual(second['channels'][0]['runs'], [[[0, 3000]]])
        self.assertIsNone(second['channels'][0]['stats']['coverage'])

    def test_cli_denies_missing_consent_bad_paths_and_invalid_private_data_without_echo(self):
        self.cli('--file', self.source, expected=2)
        self.cli('--consent', '--file', self.source, '--sensitive-name', expected=2)
        self.cli('--consent', '--file', self.source, '--revision', 'sensitive-name', expected=2)
        self.source.write_text('This is private: sensitive-name')
        self.cli('--consent', '--file', self.source, expected=2)
        self.assertEqual(list(self.root.iterdir()), [])


class ProtocolTest(IntakeCase):
    def setUp(self):
        super().setUp()
        from glt import intake
        self.api = intake
        self.target = intake.Target('member', 'test-run', 'car', driver_id='driver', vehicle_owner_id='garage',
                                    course_zone='America/Los_Angeles')
        self.user = intake.Grant('user', 'member', 'car', frozenset({'user:import', 'user:read'}))
        self.device = intake.Grant('device', 'member', 'car', frozenset({'device:submit'}))

    def receive(self, body, grant=None, target=None, **kwargs):
        return self.api.receive(self.root, grant or self.user, target or self.target, body, consent=True, **kwargs)

    def replay(self, target=None, grant=None):
        return self.api.open_private(self.root, grant or self.user, target or self.target, consent=True)

    def exported(self):
        folder = self.work / 'exported'
        with redirect_stdout(io.StringIO()):
            export.main(['--demo', '--formats', 'json', 'csv', '--output', str(folder)])
        return folder

    def device_body(self, rows):
        return json.dumps({'schema': 'glt.device-recording/1', 'state': 'closed', 'origin': 'measured',
                           'session': asdict(self.target), 'samples': rows}).encode()

    def test_racechrono_timestamp_is_not_gps_or_receipt_and_fragments_break_coverage(self):
        report = self.api.import_file(self.root, self.user, self.target, self.source, consent=True)
        record = self.replay()
        self.assertEqual(record['session'], asdict(self.target))
        self.assertEqual(record['course_date'], '2000-01-01')
        self.assertEqual((record['origin'], record['format']), ('file', 'racechrono.csv/3'))
        self.assertEqual(record['visibility'], 'private')
        self.assertFalse(record['pb_eligible'])
        self.assertFalse(record['competition_eligible'])
        for reason in ('missing', 'epoch_change', 'gap', 'unverified_closed_use', 'no_gps_time', 'missing_receipt'):
            self.assertIn(reason, report['exclusions'])
        speeds = [s for s in record['samples'] if s['channel'] == 'speed_kmh']
        self.assertEqual([s['value'] for s in speeds], [36, 0, None, 43.2, 46.8])
        self.assertEqual([s['t_ns'] for s in speeds], [0, 40*MS, 80*MS, 640*MS, 680*MS])
        self.assertEqual(speeds[-1]['elapsed_ns'], 0)
        self.assertEqual(speeds[1]['source_utc_ns'], 946771200_000_000_001)
        self.assertIsNone(speeds[1]['gps_utc_ns'])
        self.assertIsNone(speeds[1]['rx_ns'])
        self.assertEqual((speeds[0]['source_value'], speeds[0]['source_unit']), (10, 'm/s'))
        series = self.api.series(record, 'gps-100', 'speed_kmh', epoch=0)
        self.assertEqual(series.stats(680*MS).valid_ns, 40*MS)
        self.assertIsNone(series.value_at(300*MS))
        self.assertEqual(series.value_at(40*MS), 0)

    def test_import_keeps_mph_and_rejects_bad_fragment_clock_and_ambiguous_absolute_time(self):
        raw = FIXTURE.read_bytes().replace(b'm/s,m/s', b'mph,m/s')
        self.receive(raw)
        record = self.replay()
        speed = next(row for row in record['samples'] if row['channel'] == 'speed_kmh')
        self.assertEqual((speed['source_unit'], speed['source_value'], speed['value']), ('mph', 10, 16.09344))
        self.assertEqual(record['range'], 'detail')
        for bad in (raw.replace(b'0.080,', b'0.001,'), raw.replace(b'946771200.040000001', b'1.4e9'),
                    raw.replace(b'946771200.640000001', b'946771200.010000001')):
            with self.assertRaises(ValueError):
                self.receive(bad, target=replace(self.target, session_id='other'))

    def test_invalid_fix_excludes_matching_position_but_not_another_receiver(self):
        rows = json.loads((self.exported() / 'session.json').read_bytes())['samples']
        bad = next(row for row in rows if row['channel'] == 'fix' and row['seq'] == 2)
        second = [{**row, 'device': 'gps-2'} for row in rows if row['device'] == 'gps-1']
        bad['value'] = 0
        self.receive(self.device_body(rows + second), self.device)
        record = self.replay()
        self.assertIsNone(self.api.series(record, 'gps-1', 'lat_deg', epoch=1).value_at(40*MS))
        self.assertEqual(self.api.series(record, 'gps-2', 'lat_deg', epoch=1).value_at(40*MS), -1.25)

    def test_private_read_and_export_permissions_are_not_interchangeable(self):
        self.receive(FIXTURE.read_bytes())
        chart = self.work / 'private.html'
        exporter = replace(self.user, scopes=frozenset({'user:export', 'user:read'}))
        for grant, consent in ((self.user, True), (self.device, True), (exporter, False),
                               (replace(exporter, scopes=frozenset({'user:export'})), True)):
            with self.assertRaises(PermissionError):
                self.api.export_review(self.root, grant, self.target, chart, consent=True, export_consent=consent)
            self.assertFalse(chart.exists())
        self.api.export_review(self.root, exporter, self.target, chart, consent=True, export_consent=True)
        self.assertEqual(chart_data(chart)[0]['duration_ns'], 680*MS)

    def test_tampered_artifact_and_database_aliases_not_replayed(self):
        self.receive(FIXTURE.read_bytes())
        archive, = self.root.iterdir()
        original = archive.read_bytes()
        changed = original.replace(b'946771200000000001', b'946771200000000002')
        self.assertNotEqual(changed, original)
        archive.write_bytes(changed)
        with self.assertRaises(ValueError):
            self.replay()
        archive.write_bytes(original)
        (self.work / 'other').hardlink_to(archive)
        with self.assertRaises(ValueError):
            self.replay()

    def test_export_round_trip_preserves_all_three_clocks_and_excludes_claimed_laps(self):
        folder = self.exported()
        for suffix, filename in [('json', 'session.json'), ('csv', 'samples.csv')]:
            target = replace(self.target, session_id=suffix)
            self.receive((folder / filename).read_bytes(), target=target)
            record = self.replay(target)
            self.assertEqual(record['source_origin'], 'synthetic' if suffix == 'json' else 'unknown')
            self.assertNotIn('laps', record)
            points = [r for r in record['samples'] if r['channel'] == 'lat_deg']
            self.assertEqual([(r['t_ns'], r['rx_ns'], r['gps_utc_ns']) for r in points[:3]],
                             [(0, 10_000*MS, 946771199_920_000_000), (40*MS, 10_010*MS, 946771199_960_000_000),
                              (80*MS, 10_020*MS, 946771200_000_000_000)])
            self.assertEqual(self.api.series(record, 'gps-1', 'speed_kmh', epoch=1).value_at(40*MS), 37)

    def test_device_scope_is_not_a_user_import_or_replay_and_claims_cannot_grant_access(self):
        data = json.loads((self.exported() / 'session.json').read_bytes())
        rows = data['samples']
        body = self.device_body(rows)
        for grant, payload in [(self.user, body), (self.device, FIXTURE.read_bytes()),
                               (replace(self.device, api='user'), FIXTURE.read_bytes()),
                               (replace(self.user, api='device'), body),
                               (replace(self.user, scopes=frozenset({'user:read'})), FIXTURE.read_bytes()),
                               (replace(self.user, owner_id='other'), FIXTURE.read_bytes()),
                               (replace(self.user, vehicle_id='other'), FIXTURE.read_bytes())]:
            with self.assertRaises(PermissionError):
                self.receive(payload, grant)
        for altered in ({'state': 'recording'}, {'session': {**asdict(self.target), 'owner_id': 'other'}},
                        {'origin': 'official'}):
            with self.assertRaises((PermissionError, ValueError)):
                self.receive(json.dumps({**json.loads(body), **altered}).encode(), self.device)
        self.receive(body, self.device)
        self.assertEqual(self.replay()['origin'], 'device')
        for grant in (self.device, replace(self.user, owner_id='other'), replace(self.user, scopes=frozenset())):
            with self.assertRaises(PermissionError):
                self.replay(grant=grant)
        with self.assertRaises(PermissionError):
            self.api.import_file(self.root, self.device, self.target, self.source, consent=True)

    def test_receipt_and_gps_discontinuities_break_series_without_inventing_coverage(self):
        rows = [s for s in json.loads((self.exported() / 'session.json').read_bytes())['samples']
                if s['channel'] == 'speed_kmh']
        rows[1]['seq'] += 1
        for s in rows[2:]:
            s['seq'] += 1
        rows[2]['rx_ns'] = 1
        rows[3]['gps_utc_ns'] = rows[2]['gps_utc_ns']
        rows[4]['gps_utc_ns'] = None
        rows[5].update(value=None, quality='dropout')
        report = self.receive(self.device_body(rows), self.device)
        for reason in ('sequence_gap', 'receipt_regression', 'invalid_interval', 'no_gps_time', 'missing'):
            self.assertIn(reason, report['exclusions'])
        self.assertIsNone(self.api.series(self.replay(), 'gps-1', 'speed_kmh', epoch=1).value_at(20*MS))
        self.assertEqual(self.api.series(self.replay(), 'gps-1', 'speed_kmh', epoch=1).stats(240*MS).valid_ns, 0)

    def test_wrong_versions_ambiguous_sources_and_bad_units_never_publish(self):
        raw = FIXTURE.read_bytes()
        for old, new in [(b'Format,3', b'Format,2'), (b'unix time', b'ms'), (b'deg,deg', b'deg,rad'),
                         (b'm/s,m/s', b'knots,m/s'), (b',calc,', b',100: gps,'), (b'-1.25', b'91'),
                         (b'-1.25', b'nan'), (b'946771200.040000001', b'946771199'), (b',10,88,', b',10,')]:
            with self.subTest(replacement=new), self.assertRaises(ValueError):
                self.receive(raw.replace(old, new))
        with self.assertRaises(ValueError):
            self.receive(raw, schema='glt.intake/2')
        data = json.loads((self.exported() / 'session.json').read_bytes())
        for changes in ({'unit': 'rad'}, {'rx_ns': False}, {'gps_utc_ns': -1}, {'value': 100},
                        {'value': None}, {'device': 'obd-1'}, {'quality': 'missing'}):
            with self.assertRaises(ValueError):
                self.receive(json.dumps({**data, 'samples': [{**data['samples'][0], **changes}]}).encode())
        with self.assertRaises(ValueError):
            self.receive(json.dumps({**data, 'samples': data['samples'] * 2}).encode())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_dedup_is_owner_bound_and_conflicts_never_overwrite(self):
        raw = FIXTURE.read_bytes()
        self.assertEqual(self.receive(raw)['status'], 'accepted')
        self.assertEqual(self.receive(raw)['status'], 'duplicate')
        before = self.replay()
        for body, target in [(raw.replace(b',10,88,', b',11,88,'), self.target),
                             (raw, replace(self.target, driver_id='other'))]:
            with self.assertRaises(self.api.Conflict):
                self.receive(body, target=target)
        self.assertEqual(self.replay(), before)
        other = replace(self.target, owner_id='another')
        grant = replace(self.user, owner_id='another')
        self.assertEqual(self.receive(raw, grant, other)['status'], 'accepted')
        self.assertEqual(self.replay(other, grant)['session']['owner_id'], 'another')

    def test_consent_symlink_fifo_hard_link_and_open_directory_fail_closed(self):
        with self.assertRaises(PermissionError):
            self.api.import_file(self.root, self.user, self.target, self.source, consent=1)
        link = self.work / 'alias'
        link.symlink_to(self.root)
        missing = self.work / 'missing'
        for root in (link, missing):
            with self.assertRaises((ValueError, OSError)):
                self.api.import_file(root, self.user, self.target, self.source, consent=True)
        self.assertFalse(missing.exists())
        self.root.chmod(0o755)
        with self.assertRaises((ValueError, OSError)):
            self.receive(FIXTURE.read_bytes())
        self.root.chmod(0o700)
        fifo = self.work / 'fifo'
        os.mkfifo(fifo)
        source_link = self.work / 'link'
        source_link.symlink_to(self.source)
        hard = self.work / 'hard'
        hard.hardlink_to(self.source)
        for source in (source_link, hard, fifo, self.work):
            with self.assertRaises((OSError, ValueError)):
                self.api.import_file(self.root, self.user, self.target, source, consent=True)
        self.assertEqual(list(self.root.iterdir()), [])
