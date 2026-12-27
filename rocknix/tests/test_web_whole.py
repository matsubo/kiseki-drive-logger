# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""What 0.8.5 sends besides the rows of a run (fuel, the ID of the drive, the raw files), and the owner's order for a lost
handheld, against a Web that keeps the rules of kiseki.attachments/1."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import dm_lost
import dm_pids
import drive_mode_ui
from dm_recording import SessionLog
from dm_sessions import SessionBrowser, additions, auto_exclusion, has_more, latest_receipt, mark_sent, whole_runs
from dm_web import WebPanel
from dm_web_api import Device, Target
from dm_web_auto import FORMATS, PERIOD, TERMS_RETRY, AutoSender
from dm_web_credential import Credential, note_account
from dm_web_files import ATTEMPTS, DAY, KEEP_DAYS, NAME, Network, network
from dm_web_v2 import CAR, RAW_PIDS, prepare_v2
from test_web_auto import link
from test_web_link import CAPS, Connection, Web
from test_web_v2 import decode, stamp, streams, write_recording


BLOCK = 65536
FUEL_NAMES = ['fuel_rate_lph', 'maf_gps', 'equivalence_ratio', 'stft_pct', 'ltft_pct', 'fuel_level_pct']
NAMES = ['.csv', '.obd.csv', '.gzero.csv', '.mode.csv', '.fuel.csv', '.obdmode.csv', '.laps.csv', '.drag.csv']
WHOLE = CAPS | {
    'schemas': ['glt.device-recording/1', 'glt.device-recording/2'], 'encodings': ['gzip'], 'parts_schema': 'kiseki.parts/1',
    'max_request_bytes': 8388608, 'max_decoded_bytes': 16777216, 'max_values': 6_000_000, 'drive_ids': True,
    'lost_devices': True, 'more_channels': {'obd': [*FUEL_NAMES, 'something_new']},
    'attachments': {'schema': 'kiseki.attachments/1', 'names': NAMES, 'block_bytes': BLOCK, 'max_file_bytes': 268435456}}
HOME, PHONE = Network('a' * 32, False), Network('b' * 32, True)
FUEL = 'received_utc,supported_pids,fuel_rate_lph,maf_gps,equivalence_ratio,stft_pct,ltft_pct,fuel_level_pct\n'


def write_fuel(path, rows=30, extra=''):
    text = FUEL + stamp(50) + ',01-20:FFFFFFFF,,,,,,\n' + stamp(60) + ',,9.99,,,,,\n'  # Before the first sample.
    for i in range(rows):
        text += f'{stamp(500 + i * 60)},,{(155 + i) / 100},,,,,\n' if i % 3 else f'{stamp(500 + i * 60)},,,,,,,{40 + i / 7}\n'
    path.with_suffix('.fuel.csv').write_text(text + extra)


class WholeWeb(Web):
    """And the raw files, held block by block."""

    def __init__(self):
        super().__init__()
        self.caps, self.access = dict(WHOLE), 'kat_' + secrets.token_urlsafe(32)
        self.runs, self.files, self.uploads, self.refuse, self.wiped = {}, {}, {}, {}, []
        self.blocks = 0
        self.lost = None

    def answer(self, method, path, body, headers):
        name = path.removeprefix('/api/device/')
        if name in self.refuse:
            self.calls.append(path)
            return self.refuse[name]
        if name == 'lost':
            self.wiped.append((headers['Authorization'].removeprefix('Bearer '), json.loads(body)))
            return 200, {'ok': True}
        if self.lost is not None and 'Authorization' in headers:
            self.calls.append(path)
            return 401, {'error': 'device_lost', 'wipe': self.lost}
        if name == 'sessions':
            assert headers['Content-Encoding'] == 'gzip'
            sent = decode(b''.join(body))
            self.calls.append(path)
            if {s.get('channel') for s in sent['session']['streams']} & self.runs.get('refused', set()):
                return 400, {'error': 'invalid_recording'}
            self.received.append(sent)
            self.runs[sent['session_id']] = str(uuid4())
            return 200, {'id': self.runs[sent['session_id']], 'duplicate': False, 'visibility': 'private', 'pb_eligible': False}
        if name == 'attachments':
            return self.declare(path, json.loads(body))
        if name.startswith('attachments/'):
            _, upload, index = name.split('/')
            member = b''.join(body)
            assert headers['Content-Type'] == 'application/gzip' and len(member) == int(headers['Content-Length'])
            self.calls.append('block')
            self.blocks += 1
            key, size, digest, held = self.uploads[upload]
            assert int(index) not in held, 'sent twice'
            held[int(index)] = gzip.decompress(member)
            count = max(1, -(-size // BLOCK))
            if len(held) < count:
                return 202, {'received': sorted(held), 'complete': False}
            whole = b''.join(held[i] for i in range(count))
            assert (len(whole), hashlib.sha256(whole).hexdigest()) == (size, digest)
            self.files[key + (digest,)] = whole
            return 200, {'received': sorted(held), 'complete': True}
        return super().answer(method, path, body, headers)

    def declare(self, path, asked):
        self.calls.append(path)
        assert (asked['operator'], asked['consent']) == ('automatic', 'standing')
        self.declared = asked
        run = asked['session_id']
        if run not in self.runs:
            return 404, {'error': 'run_not_found'}
        answers = []
        for file in asked['files']:
            key, blocks = (run, file['name']), max(1, -(-file['size'] // BLOCK))
            if key + (file['sha256'],) in self.files:
                answers.append({'name': file['name'], 'blocks': blocks, 'received': [], 'complete': True})
                continue
            upload = next((u for u, (k, _, digest, _) in self.uploads.items() if k == key and digest == file['sha256']), None)
            if upload is None:
                upload = str(uuid4())
                self.uploads[upload] = key, file['size'], file['sha256'], {}
            answers.append({'name': file['name'], 'upload': upload, 'blocks': blocks,
                            'received': sorted(self.uploads[upload][3]), 'complete': False})
        return 200, {'id': self.runs[run], 'block_bytes': BLOCK, 'files': answers}


class FuelEncoderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = write_recording(self.root)

    def v2(self, more=tuple(FUEL_NAMES), **limits):
        return prepare_v2(self.root, self.path, True, True, Event(), more=more, **limits)

    def test_readings_go_as_channels_on_the_clock_of_the_run(self):
        plain = streams(decode(self.v2(()).body(0, {}))['session'])
        write_fuel(self.path)
        prepared = self.v2()
        self.assertEqual(prepared.more, ['fuel_level_pct', 'fuel_rate_lph'])
        found = streams(decode(prepared.body(0, {}))['session'])
        rate, level = found.pop(('obd-1', 'fuel_rate_lph')), found.pop(('obd-1', 'fuel_level_pct'))
        self.assertEqual(found, plain)  # The rest as ever.
        first = found['gps-1', 'fix'][2][0]  # The first GPS row, received at 103 ms, begins the clock.
        self.assertEqual(first, 0)
        self.assertEqual(rate[1][:2], [457_000_000, 517_000_000])  # The reading before that row is left out.
        self.assertEqual((float(rate[4][0]), rate[5], rate[6]), (1.56, .01, 'L/h'))
        self.assertEqual((level[0][:2], level[6]), ([1, 2], '%'))
        self.assertEqual({item.channel for item in prepared.ranges} & set(FUEL_NAMES), {'fuel_rate_lph', 'fuel_level_pct'})

    def test_only_what_the_web_takes_and_only_if_it_fits(self):
        write_fuel(self.path)
        self.assertEqual(self.v2(('fuel_level_pct', 'maf_gps')).more, ['fuel_level_pct'])
        self.assertEqual(self.v2(()).more, [])
        rows = sum(item.count for item in self.v2(()).ranges)
        self.assertEqual(self.v2(max_values=rows).more, [])  # The run itself goes.
        self.assertEqual(len(self.v2(max_values=rows + 30).more), 2)

    def test_a_damaged_file_never_holds_up_the_run(self):
        for extra in (stamp(9000) + ',,1.2\n', stamp(9000) + ',,x,,,,,\n', stamp(9000) + ',,nan,,,,,\n', 'x,,1,,,,,\n',
                      stamp(400) + ',,1,,,,,\n', '\0\0\0'):
            with self.subTest(extra=extra):
                write_fuel(self.path, extra=extra)
                self.assertEqual(self.v2().more, [])
        self.path.with_suffix('.fuel.csv').unlink()
        self.path.with_suffix('.fuel.csv').symlink_to('/etc/hosts')
        self.assertEqual(self.v2().more, [])

    def test_a_row_a_moment_later_than_the_next_costs_nothing(self):  # Written up to 0.8.4 after card trouble.
        write_fuel(self.path)
        times = lambda: streams(decode(self.v2().body(0, {}))['session'])['obd-1', 'fuel_rate_lph'][1]
        whole, file = times(), self.path.with_suffix('.fuel.csv')
        file.write_text(file.read_text().replace(stamp(560), stamp(623)))
        self.assertEqual(whole[:2], [457_000_000, 517_000_000])
        self.assertEqual(times(), [520_000_000, 520_000_000, *whole[2:]])

    def write_car(self, extra=''):
        header = ['received_utc', *dm_pids.COLUMNS]

        def row(ms, raw='', **values):
            return ','.join([stamp(ms), *map(str, dm_pids.row(values, raw))]) + '\n'

        self.path.with_suffix('.car.csv').write_text(
            ','.join(header) + '\n'
            + row(90, '03:0143010301', supported_pids='01 04 0C 2F 41-60?', dtc_stored='P0301', dtc_pending='none',
                  monitors='81076504', calibration_ids='AB12-3 CD_4', ecu_names='ECM', obd_standard=1)
            + ''.join(row(500 + 60 * i, f'0104:5A 010E:80 01BC:0102030405060708', load_pct=35.3, timing_deg=-i / 2) for i in range(20))
            + row(1800, dtc_stored='P0301 P0420', monitors='81076504') + extra)
        # What was noted by an app put back to 0.8.3 is not looked at.
        write_fuel(self.path)

    def test_everything_else_of_the_car_goes_as_the_web_takes_it(self):
        self.write_car()
        found = streams(decode(self.v2(('load_pct', 'timing_deg', 'fuel_rate_lph')).body(0, {}))['session'])
        self.assertEqual({name for device, name in found if device == 'obd-1'} & {*dm_pids.UNITS} - {*dm_pids.GAUGES},
                         {'load_pct', 'timing_deg'})
        self.assertEqual([float(v) for v in found['obd-1', 'timing_deg'][4][:3]], [0, -.5, -1])
        prepared = self.v2((*dm_pids.UNITS, RAW_PIDS, CAR))
        session = decode(prepared.body(0, {}))['session']
        found = streams(session)
        self.assertEqual(found['obd-1', 'pid_bc'][4][0], 0x010203040506)
        self.assertEqual((found['obd-1', 'pid_bc_6'][4][0], found['obd-1', 'pid_bc_6'][6]), (0x0708, 'bytes/2'))
        self.assertEqual(session['car'], {
            'schema': 'kiseki.car/1', 'supported': ['01', '04', '0C', '2F'],
            'codes': [{'t_ns': 0, 'status': 'stored', 'ecu': None, 'codes': ['P0301']},
                      {'t_ns': 0, 'status': 'pending', 'ecu': None, 'codes': []},
                      {'t_ns': 1_697_000_000, 'status': 'stored', 'ecu': None, 'codes': ['P0301', 'P0420']}],
            'readiness': [{'t_ns': 0, 'pid': '01', 'ecu': None, 'bytes': '81076504'}],
            'ids': [{'ecu': None, 'calibration_ids': ['AB12-3', 'CD_4'], 'cvns': [], 'name': 'ECM'}]})
        self.assertTrue(has_more(self.path))
        parts = self.v2((*dm_pids.UNITS, RAW_PIDS, CAR), max_decoded_bytes=8000)
        self.assertTrue(parts.parts)
        self.assertEqual({json.dumps(decode(parts.body(i, {}))['part']['car']) for i in range(parts.count)},
                         {json.dumps(session['car'])})

    def test_parts_cut_the_readings_at_the_same_times(self):
        self.path = write_recording(self.root, rows=600)
        write_fuel(self.path)
        prepared = self.v2(max_decoded_bytes=20000)
        self.assertTrue(prepared.parts)
        seen = []
        for i in range(prepared.count):
            found = streams(decode(prepared.body(i, {}))['part'])
            if ('obd-1', 'fuel_rate_lph') in found:
                seen += found['obd-1', 'fuel_rate_lph'][0]
        self.assertEqual(seen, list(range(1, 21)))


class Handheld(unittest.TestCase):
    """The auto-send worker with the real Device."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config, self.logs = Path(folder.name) / 'config', Path(folder.name) / 'logs'
        self.logs.mkdir()
        self.web, self.now, self.wall = WholeWeb(), 0, time.time()
        self.enterContext(patch('dm_web_api.HTTPSConnection', side_effect=self.web.connection))
        self.net = self.enterContext(patch('dm_web_files.network', return_value=HOME))
        self.enterContext(patch('dm_web.network', self.net))
        self.enterContext(patch('dm_lost.SETTLE', 0))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.target = Target('driver', self.web.vehicle, self.web.expires)
        self.web.access = secrets.token_urlsafe(32)
        self.auto = self.start()
        link(self.config, self.web.access, self.target)
        self.auto.enable('full')
        self.auto.files.choose(told=True)
        self.auto._wake.clear()

    def start(self):
        auto = AutoSender(self.config, clock=lambda: self.now, grace=0, wall=lambda: self.wall)
        self.addCleanup(auto.close)
        auto.cards = lambda: []
        auto.update(None, self.logs, None, None)
        return auto

    def run_(self, fuel=True, session=True, **kwargs):
        path = write_recording(self.logs, **kwargs)
        if fuel:
            write_fuel(path)
        path.with_suffix('.gzero.csv').write_text('received_utc,zero,pitch_deg,roll_deg,heading_deg\n')
        if session:
            path.with_suffix('.session').write_text('5' * 32)
        return path

    def steps(self, count=10):
        for _ in range(count):
            self.now += max(0, delay := self.auto.step())
            self.auto._wake.clear()
        return delay

    def lines(self, path):
        return [json.loads(line) for line in path.with_suffix('.web.jsonl').read_text().splitlines()]


class SendingTests(Handheld):
    def test_a_run_goes_with_its_fuel_and_drive_then_its_files_byte_for_byte_once(self):
        path = self.run_(rows=4000)
        self.auto.step()
        sent, = self.web.received
        self.assertEqual(sent['drive_id'], '5' * 32)
        self.assertNotIn('drive_id', sent['session'])
        self.assertEqual(self.lines(path)[0]['more'], ['fuel_level_pct', 'fuel_rate_lph'])
        self.assertFalse(self.web.uploads)  # The run first.
        self.assertEqual(self.steps(), PERIOD)
        names = {name: data for (_, name, _), data in self.web.files.items()}
        self.assertEqual(names, {suffix: path.with_suffix(suffix).read_bytes()
                                 for suffix in ('.csv', '.obd.csv', '.fuel.csv', '.gzero.csv')})
        self.assertEqual(self.web.declared['drive_id'], '5' * 32)
        self.assertGreater(self.web.blocks, 5)
        self.assertEqual(self.lines(path)[1]['state'], 'complete')
        self.assertEqual(latest_receipt(self.logs, path)['kind'], 'detail')  # Still what 0.8.3 reads.
        calls = len(self.web.calls)
        self.auto = self.start()  # The app again.
        self.auto.choice = 'full'
        self.auto._ask_at = 1e9
        self.steps()
        self.assertEqual(len(self.web.calls), calls)

    def test_a_block_whose_answer_is_lost_or_a_restart_costs_no_block_twice(self):
        path = self.run_(rows=4000)
        self.auto.step()
        send, failures = self.auto.device.send_block, iter([None, OSError, None, None, OSError])

        def flaky(*args):
            result = send(*args)
            if error := next(failures, None):
                raise error  # The Web has it (it refuses a block twice, see WholeWeb).
            return result

        self.auto.device.send_block = flaky
        self.steps(30)
        self.assertEqual(self.lines(path)[-1]['state'], 'complete')
        self.assertEqual(self.web.files[self.web.declared['session_id'], '.csv',
                                        hashlib.sha256(path.read_bytes()).hexdigest()], path.read_bytes())

    def test_files_wait_for_the_recorder_the_network_and_newer_runs(self):
        path = self.run_(rows=4000)
        self.auto.step()
        self.auto.update(None, self.logs, None, None, recording=True)
        self.steps(3)
        self.assertFalse(self.web.uploads)
        self.auto.update(None, self.logs, None, None, recording=False)
        for net in (None, PHONE):  # Offline, or by the phone.
            self.net.return_value = net
            self.steps(3)
            self.assertFalse(self.web.uploads)
        self.net.return_value = HOME
        send = self.auto.device.send_block

        def then_records(*args):
            self.auto.recording = True
            return send(*args)

        self.auto.device.send_block = then_records
        self.auto.step()
        self.assertEqual(self.web.blocks, 1)  # The recorder came on: no second block.
        self.auto.device.send_block, self.auto.recording = send, False
        self.steps()
        self.assertEqual(self.lines(path)[-1]['state'], 'complete')

    def test_only_runs_sent_with_place_and_date_and_not_left_out(self):
        path = self.run_()
        self.auto.enable('position')
        self.assertFalse(self.auto.files.on)  # Place without date: the files would tell it.
        self.steps()
        self.assertFalse(self.web.uploads)
        self.assertEqual(whole_runs(self.logs), [])
        path.with_suffix('.web.jsonl').unlink()
        self.auto.enable('full')
        self.auto.step()
        path.with_suffix('.noauto').write_text('')
        self.steps()
        self.assertFalse(self.web.uploads)

    def test_refusals_of_the_files_touch_neither_the_runs_nor_the_link(self):
        for error, status in (('attachments_full', 403), ('v2_not_enabled', 403), ('run_not_found', 404), ('oops', 500),
                              ('recording_deleted', 410)):
            with self.subTest(error=error):
                for file in self.logs.iterdir():
                    file.unlink()
                self.auto.files.restart()
                self.auto.files._skipped.clear()
                path = self.run_()
                self.web.refuse = {'attachments': (status, {'error': error})}
                self.steps(4 * ATTEMPTS)
                self.assertTrue(path.with_suffix('.web.jsonl').exists())
                self.assertEqual((self.auto.choice, self.auto.state), ('full', 'idle'))
                self.assertTrue(self.auto.device.supports_v2)
                self.assertEqual(Credential(self.config).load(), True)
                self.assertLessEqual(self.web.calls.count('/api/device/attachments'), ATTEMPTS)
                self.web.calls.clear()
        self.assertEqual(self.lines(path)[-1]['state'], 'gone')

    def test_new_terms_that_hold_up_only_the_files_are_said_and_asked_for_every_10_minutes(self):
        path = self.run_()
        self.auto.step()
        self.web.refuse['attachments'] = 403, {'error': 'terms_required'}
        said = ('Web で規約に同意してください（同意後に自動で再開）', True)
        for _ in range(2):
            self.assertEqual(self.auto.step(), PERIOD)
            asked = len(self.web.calls)
            for _ in range(TERMS_RETRY // PERIOD - 1):  # The worker goes round as ever, and leaves the Web alone.
                self.now += PERIOD
                self.assertEqual((self.auto.step(), self.auto.status), (PERIOD, said))
            self.assertEqual(len(self.web.calls), asked)
            self.now += PERIOD
        self.web.refuse.clear()  # Accepted meanwhile.
        self.steps()
        self.assertEqual(self.lines(path)[-1]['state'], 'complete')
        self.assertEqual(self.auto.status, ('自動送信 待機中', False))

    def test_the_word_about_the_terms_goes_with_its_reason(self):
        for reason in ('accepted', 'deleted'):
            with self.subTest(reason=reason):
                path = self.run_(rows=4000)
                self.auto.step()
                self.web.refuse['attachments'] = 403, {'error': 'terms_required'}
                self.auto.step()
                self.assertIn('同意', self.auto.status[0])
                self.auto.result = '同期 送信 0 件・失敗 1 件', True
                self.assertEqual(self.auto.status, self.auto.result)  # Trouble with a run comes first.
                self.auto.result = '', False
                self.now += TERMS_RETRY
                if reason == 'accepted':
                    self.web.refuse.clear()
                    said, one = [], self.auto.files._one
                    with patch.object(self.auto.files, '_one', lambda *args: (said.append(self.auto.status[0]), one(*args))):
                        self.auto.step()
                    self.assertTrue(said)
                    self.assertNotIn('同意', said[0])  # Also while they are on their way.
                    self.steps()
                for part in self.logs.glob(path.stem + '*'):
                    part.unlink()
                if reason == 'deleted':
                    self.auto.files.look()
                    self.auto.step()
                self.assertEqual(self.auto.status, ('自動送信 待機中', False))

    def test_while_the_files_wait_for_the_terms_a_new_run_and_the_order_to_delete_do_not(self):
        self.run_()
        self.auto.step()
        self.web.refuse['attachments'] = 403, {'error': 'terms_required'}
        self.auto.step()
        self.assertEqual(self.auto.state, 'idle')
        with tempfile.TemporaryDirectory() as other:
            for part in write_recording(Path(other), rows=80).parent.iterdir():
                part.rename(self.logs / part.name.replace('235959-x9h6f3g2', '235959-y8g5e2f1'))
        self.auto.step()
        self.assertEqual(len(self.web.received), 2)
        self.auto.web_opened()
        self.web.refuse.clear()
        calls = len(self.web.calls)
        self.auto.step()
        self.assertGreater(len(self.web.calls), calls)  # At once, not after the ten minutes.

    def test_an_older_web_gets_what_it_knows_and_no_more(self):
        for key in ('drive_ids', 'more_channels', 'attachments', 'lost_devices'):
            del self.web.caps[key]
        path = self.run_()
        self.steps()
        sent, = self.web.received
        self.assertEqual(sent.keys(), {'session', 'consent', 'session_id', 'accepts', 'operator'})
        self.assertFalse({s.get('channel') for s in sent['session']['streams']} & set(FUEL_NAMES))
        self.assertNotIn('more', self.lines(path)[0])
        self.assertNotIn('/api/device/attachments', self.web.calls)

    def test_a_web_that_refuses_the_fuel_it_announced_gets_the_run_without_once(self):
        self.web.runs['refused'] = {'fuel_rate_lph'}
        path = self.run_()
        self.auto.step()
        self.assertEqual(self.web.calls.count('/api/device/sessions'), 2)
        self.assertFalse({s.get('channel') for s in self.web.received[0]['session']['streams']} & set(FUEL_NAMES))
        self.assertFalse(auto_exclusion(path))
        self.assertNotIn('more', self.lines(path)[0])

    def test_what_an_older_app_left_out_can_be_added_later(self):
        path = self.run_()
        write_receipt = {'schema': 'glt.device-recording/2', 'position': True, 'utc': True, 'stride': 1}  # As 0.8.3 writes it.
        mark_sent(self.logs, path, 'detail', {'id': str(uuid4()), 'duplicate': False}, **write_receipt)
        browser = SessionBrowser(self.logs)
        browser.resend = browser.more = True
        browser.open(None)
        self.assertEqual((browser.label(browser.selected), additions(browser.selected.receipt, True, True, True, True)),
                         ('partial', ('more',)))
        browser.more = False  # A Web that does not take it.
        browser.open(None)
        self.assertEqual(browser.label(browser.selected), 'detail')

    def test_runs_are_deleted_here_only_long_after_the_web_confirms_every_file_again(self):
        path = self.run_()
        self.steps()
        self.assertEqual(self.lines(path)[-1]['whole'], True)
        os.utime(path.with_suffix('.closed'), (1e9, 1e9))  # An old drive, saved on the Web just now.
        self.auto.files.choose(delete=True)
        self.steps()
        self.assertTrue(path.exists())
        self.auto.files.choose(delete=False)
        self.wall += (KEEP_DAYS + 1) * DAY
        self.auto.files.look()
        self.steps()
        self.assertTrue(path.exists())  # He did not ask for it.
        self.auto.files.choose(delete=True)
        self.web.files.popitem()
        self.steps(3)
        self.assertTrue(path.exists())  # The Web does not have all of it any more.
        self.auto.files._skipped.clear()
        other = self.web.runs.copy()
        self.web.runs.clear()  # Deleted on the Web.
        self.auto.files.look()
        self.steps(3)
        self.assertTrue(path.exists())
        self.web.runs = other
        for upload, (key, _, digest, held) in self.web.uploads.items():
            self.web.files[key + (digest,)] = b''.join(held[i] for i in sorted(held))
        self.auto.files._skipped.clear()
        self.auto.files.look()
        self.steps(3)
        self.assertEqual(list(self.logs.iterdir()), [])

    def test_nothing_goes_before_he_was_told_nor_where_he_turned_it_off(self):
        self.auto.files.choose(told=False)
        path = self.run_()
        self.steps()
        self.assertEqual((self.lines(path)[-1]['kind'], self.web.uploads, self.auto.files.untold), ('detail', {}, True))
        self.auto.files.choose(told=True, off=True)
        self.steps()
        self.assertEqual((self.web.uploads, self.auto.files.on, self.auto.files.untold), ({}, False, False))
        self.auto.files.choose(off=False)
        self.steps()
        self.assertEqual(self.lines(path)[-1]['state'], 'complete')

    def test_a_phones_tether_is_used_where_he_says_so(self):
        path = self.run_()
        self.net.return_value = PHONE
        self.steps()
        self.assertFalse(self.web.uploads)
        self.auto.files.choose(networks=[PHONE.mark])
        self.net.return_value = Network('c' * 32, True)
        self.steps()
        self.assertFalse(self.web.uploads)
        self.net.return_value = PHONE
        self.steps()
        self.assertEqual(self.lines(path)[-1]['state'], 'complete')

    def test_his_choices_outlast_the_app_and_the_auto_send(self):
        self.auto.files.choose(off=True, delete=True, networks=[PHONE.mark])
        self.auto.disable()
        files = self.start().files
        self.assertEqual((files.off, files.delete, files.networks, files.told), (True, True, (PHONE.mark,), True))
        for junk in ('', '[]', '{"off": 1, "networks": 5}', '{"networks": [5]}', '[' * 4000):
            (self.config / NAME).write_text(junk)
            files = self.start().files
            self.assertEqual((files.off, files.delete, files.networks, files.told), (False, False, (), False))


class NetworkTests(unittest.TestCase):
    def test_it_is_known_by_the_gateway(self):
        with tempfile.TemporaryDirectory() as folder:
            route, arp = Path(folder) / 'route', Path(folder) / 'arp'
            route.write_text('Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n'
                             'wlan0 00000000 0101A8C0 0003 0 0 600 00000000 0 0 0\n'
                             'wlan0 0001A8C0 00000000 0001 0 0 600 00FFFFFF 0 0 0\n')
            table = 'IP address HW type Flags HW address Mask Device\n192.168.1.1 0x1 0x{} {} * wlan0\n'
            with patch('dm_web_files._ROUTES', route), patch('dm_web_files._NEIGHBOURS', arp):
                self.assertIsNone(network())
                arp.write_text(table.format(2, '00:00:5e:00:53:0a'))
                home = network()
                self.assertRegex(home.mark, '^[0-9a-f]{32}$')
                self.assertFalse(home.phone)
                arp.write_text(table.format(2, '06:00:5E:00:53:0b'))  # An address made up, as phones do.
                self.assertTrue(network().phone)
                self.assertNotEqual(network().mark, home.mark)
                arp.write_text(table.format(0, '00:00:00:00:00:00'))
                self.assertIsNone(network())
                route.write_text(route.read_text().replace('0101A8C0', '010A14AC'))  # An iPhone's 172.20.10.1.
                arp.write_text(table.format(2, '00:00:5e:00:53:0a').replace('192.168.1.1', '172.20.10.1'))
                self.assertTrue(network().phone)
                route.write_text('Iface\n')
                self.assertIsNone(network())


class LostTests(Handheld):
    def test_the_order_ends_the_link_and_deletes_what_was_recorded_then_tells_the_web(self):
        path, token = self.run_(), self.web.access
        self.steps()
        active = self.logs / 'racebox-20260101-000000-abcdefgh.csv'
        active.write_text('received_utc\n')
        self.auto.disable()  # Whoever has it turned auto-send off: the Web is still asked now and then.
        self.auto.update(None, self.logs, None, active)
        self.web.lost, self.now = True, 1e6
        self.assertEqual(self.auto.step(), PERIOD)
        self.assertEqual(list(self.logs.iterdir()), [active])
        self.assertFalse(path.exists())
        self.assertEqual(self.web.wiped, [(token, {'operator': 'automatic', 'wiped': True, 'runs': 1})])
        credential = Credential(self.config)
        credential.load()
        self.assertIsNone(credential.token)
        self.assertFalse(dm_lost.pending(self.config))
        self.assertEqual(self.auto.status, ('Web で「なくした」にされた本体です', True))

    def test_without_that_choice_only_the_link_ends(self):
        path = self.run_()
        self.web.lost = False
        self.steps(3)
        self.assertTrue(path.exists())
        self.assertFalse(dm_lost.pending(self.config) or self.web.wiped or self.auto.on)

    def test_a_power_cut_or_no_network_goes_on_with_the_runs_of_the_order_only(self):
        first = self.run_()
        self.web.lost = True
        with patch('dm_lost.wipe_runs', side_effect=OSError), patch.object(self.auto.device, 'report_wiped'):
            self.steps(2)
        self.assertTrue(first.exists() and dm_lost.pending(self.config))
        later = self.logs / 'racebox-20260101-000000-abcdefgh.csv'
        later.write_text('received_utc\n')  # The owner has it back and drives.
        self.auto = self.start()
        with patch.object(self.auto.device, 'report_wiped', side_effect=OSError):
            self.steps(2)
        self.assertTrue(dm_lost.pending(self.config))
        self.steps(2)
        self.assertEqual(list(self.logs.iterdir()), [later])
        self.assertEqual(self.web.wiped[0][1]['runs'], 1)
        self.assertFalse(dm_lost.pending(self.config))

    def test_everything_recorded_goes_also_pieces_and_from_a_card_that_fails_at_first(self):
        whole = self.run_()
        for suffix in ('.vbo', '.car.csv', '.session'):  # Without its rows; it tells the place all the same.
            (self.logs / f'racebox-20260101-000000-abcdefgh{suffix}').write_text('35.0')
        left = self.logs / f'.{whole.stem}.v2-1a2b.part'
        left.write_text('35.0')
        other = self.logs / 'notes.txt'
        other.write_text('mine')
        self.web.lost, stems = True, dm_lost.stems
        with patch('dm_lost.stems', side_effect=OSError(5, 'I/O error')):
            self.steps(2)
        self.assertTrue(whole.exists() and dm_lost.pending(self.config))
        self.assertFalse(self.web.wiped)
        later = self.logs / 'racebox-20260102-000000-abcdefgh.csv'
        later.write_text('received_utc\n')
        os.utime(later, (time.time() + 60,) * 2)  # Recorded after the order, before the card could be listed.
        with patch('dm_lost.stems', stems):
            self.steps(2)
        self.assertEqual({*self.logs.iterdir()}, {other, later})
        self.assertEqual([body['runs'] for _, body in self.web.wiped], [1])

    def test_a_recording_that_begins_while_the_card_is_listed_stays(self):
        path, begun = self.run_(), self.logs / 'racebox-20260101-000000-abcdefgh.csv'

        def begins(_):
            self.auto.update(None, self.logs, None, begun)

        begun.write_text('received_utc\n')  # Its file is there; the UI says so a frame later.
        self.web.lost = True
        with patch('dm_lost.sleep', begins):
            self.steps(2)
        self.assertEqual((path.exists(), begun.exists()), (False, True))

    def test_the_same_order_again_wipes_nothing_more(self):
        self.run_()
        self.web.lost = True
        copy = Credential(self.config)
        copy.load()  # The panel's, in the middle of something.
        self.steps(2)
        self.assertEqual(list(self.logs.iterdir()), [])
        later = self.run_()
        self.auto._ordered(copy, True)
        self.steps(2)
        self.assertTrue(later.exists())
        self.assertFalse(dm_lost.pending(self.config))

    def test_nothing_but_the_webs_own_words_wipes(self):
        path = self.run_()
        for answer in ({'error': 'invalid_token'}, {'error': 'invalid_token', 'wipe': True}, {'error': 'device_lost', 'wipe': 'yes'}):
            link(self.config, self.web.access, self.target)
            self.auto.enable('full')
            self.web.refuse = {'activate': (401, answer)}
            self.steps(2)
            self.assertTrue(path.exists())
            self.assertFalse(dm_lost.pending(self.config))


class AccountTests(Handheld):
    def panel(self):
        panel = WebPanel(self.config)
        self.addCleanup(panel.auto.close)
        self.addCleanup(panel.close)
        panel.auto.cards = lambda: [(self.logs, None)]
        return panel

    def test_a_link_to_another_account_leaves_the_earlier_runs_out(self):
        path = self.run_()
        panel = self.panel()
        for handle, left in (('driver', None), ('finder', 'owner')):
            panel.open()
            self.web.handle = handle
            panel.select('link')
            panel.act('A')
            panel.worker.join(5)
            panel.update(None)
            self.assertEqual(panel.screen, 'linked')
            self.assertEqual(auto_exclusion(path), left)
            self.assertEqual(panel.others, 1 if left else 0)
            panel.close()

    def test_the_files_go_with_date_and_place_and_may_be_turned_off(self):
        panel = self.panel()
        files = panel.auto.files
        panel.open()
        panel.select('auto')
        panel.act('A')
        panel.act('X')
        self.assertIn('詳細＋位置＋日時', panel.message)
        while FORMATS[panel.auto_cursor] != 'full':
            panel.act('DOWN')
        panel.act('A')
        panel.worker.join(5)
        panel.update(None)
        self.assertEqual((panel.screen, panel.files_said), ('auto_confirm', True))
        panel.confirm_at = time.monotonic() - 1
        panel.act('A')
        panel.worker.join(5)
        panel.update(None)
        self.assertEqual((panel.screen, files.on, files.told, files.delete), ('auto_done', True, True, False))
        panel.act('A')
        self.net.return_value = PHONE
        panel.select('auto')
        panel.act('A')
        panel.act('X')
        self.assertEqual((panel.screen, panel.tethered), ('files', True))
        panel.act('X')
        self.assertEqual((panel.tethered, files.networks), (False, (PHONE.mark,)))
        panel.act('Y')
        self.assertTrue(files.delete)
        panel.act('A')
        self.assertEqual((panel.screen, files.on), ('files', False))
        panel.act('A')
        self.assertTrue(files.on)


class NoticeTests(unittest.TestCase):
    def test_an_update_says_once_that_the_files_go_before_they_do(self):
        with tempfile.TemporaryDirectory() as folder, patch('drive_mode_ui.destination', return_value=(None, None)):
            ui = drive_mode_ui.DriveModeUI(windowed=True, config_dir=Path(folder) / 'config')
            self.addCleanup(ui.hub.close)
            self.addCleanup(ui.history.close)
            files = ui.auto.files
            ui.notice, ui.auto.choice, files.untold = None, 'full', True
            ui.hub.log.enabled = True
            ui._auto_sync()
            self.assertIsNone(ui.notice)  # Not while he records.
            ui.hub.log.enabled = False
            ui._auto_sync()
            self.assertIn('記録ファイルもそのまま Web に保存します', ui.notice.detail)
            ui.render()
            self.assertFalse(files.told)
            ui.notice_until = 0
            ui.render()
            self.assertEqual((files.told, files.untold, ui.notice), (True, False, None))
            ui._auto_sync()
            self.assertIsNone(ui.notice)


class RecordingTests(unittest.TestCase):
    def test_the_cars_other_readings_count_towards_the_length_of_a_file(self):
        """However dense they are, the file with them stays within what the Web takes."""
        from test_racebox import SAMPLE
        from dm_racebox import _Decoder
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            log = SessionLog(folder, max_values=600)
            log.start()
            frame = next(_Decoder().feed(SAMPLE))
            for _ in range(60):
                log.append(frame)
                log.car({'fuel_rate_lph': 1.5, 'fuel_level_pct': 40}, '015E:001E 012F:66 01BC:0102030405060708')
            log.close()
            paths = [p for p in folder.glob('*.csv') if p.name.count('.') == 1]
            self.assertGreater(len(paths), 2)
            for path in paths:
                values = sum(len(path.with_suffix(s).read_text().splitlines()[1:]) * n for s, n in (('.csv', 15), ('.car.csv', 4)))
                self.assertLessEqual(values, 600)


if __name__ == '__main__':
    unittest.main()
