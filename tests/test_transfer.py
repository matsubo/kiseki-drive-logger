# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Exercise the standalone CLI against an isolated loopback Device API peer."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

from glt import transfer
from glt.recording import Recorder, Sample, recover


class Terminal(StringIO):
    def isatty(self):
        return True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        endpoint = self.path.removeprefix('/api/device/')
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        test = self.server.test
        test.requests.append((endpoint, self.headers.get('Authorization'), raw))
        status, payload = test.responses[endpoint].pop(0)
        if status is None:  # Disconnect after receiving the whole request.
            return
        self.send_response(status)
        if status == 307:
            self.send_header('Location', test.origin + '/api/device/sessions')
        if status == 429:
            self.send_header('Retry-After', '17')
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())

    do_POST = do_GET


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        with Recorder(self.root, 'private-name', vehicle_id='private-car', setup_revision=1,
                      devices={'serial': 'GPS', 'adapter': 'OBD'}, mode='CIRCUIT') as rec:
            for epoch, seq, t, rpm in [(1, 2, 0, 900), (1, 5, 80_000_000, None), (2, 1, 0, 0)]:
                utc = 946771199_960_000_000 + t
                rec.append(Sample('adapter', epoch, seq, t, t + 10, 'rpm', 'rpm', rpm, gps_utc_ns=utc))
                rec.append(Sample('serial', epoch, seq, t, t + 10, 'lat_deg', 'deg', 1.2345, gps_utc_ns=utc))
                rec.append(Sample('serial', epoch, seq, t, t + 10, 'accel_x_g', 'g', 0, gps_utc_ns=utc))
        self.path = rec.path
        server = HTTPServer(('127.0.0.1', 0), Handler)
        server.test = self
        self.origin = 'http://127.0.0.1:%d' % server.server_port
        self.requests = []
        self.token = secrets.token_urlsafe(32)
        self.proof = secrets.token_urlsafe(32)
        self.link = {'handle': 'demo', 'vehicle_id': str(uuid4()), 'scope': 'sessions:write',
                     'expires_at': (datetime.now(UTC) + timedelta(days=90)).isoformat()}
        self.receipt = {'id': str(uuid4()), 'visibility': 'private', 'pb_eligible': False, 'duplicate': False}
        self.caps = {'version': 1, 'schemas': ['glt.device-recording/1'], 'sync': 'manual',
                     'scope': 'sessions:write', 'visibility': 'private', 'preview': True}
        self.challenge = {'device_code': self.proof, 'user_code': 'ABCD-EFGH', 'interval': 5,
                          'verification_uri': self.origin + '/#devices', 'expires_in': 300}
        self.responses = {
            'capabilities': [(200, self.caps)], 'code': [(200, self.challenge)],
            'token': [(200, {'access_token': self.token, 'token_type': 'Bearer', 'scope': 'sessions:write',
                             'activate_before': (datetime.now(UTC) + timedelta(seconds=300)).isoformat()})],
            'activate': [(200, self.link)] * 4, 'cancel': [(200, {'ok': True})],
            'sessions': [(200, self.receipt)],
        }
        thread = Thread(target=server.serve_forever, args=(.005,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.delays = []

    def cli(self, *channels, answers='SEND\n', origin=None, wait=None):
        args = ['--session', str(self.path), '--origin', origin or self.origin, '--stopped', '--channels',
                *(channels or ['obd-1.rpm'])]
        out = Terminal()
        with redirect_stdout(out), redirect_stderr(out), patch('sys.stdin', Terminal(answers)), \
                patch('glt._device.time.sleep', side_effect=wait or self.delays.append):
            result = transfer.main(args)
        self.output = out.getvalue()
        self.assertFalse(self.token in self.output or self.proof in self.output)
        self.assertNotIn('private-name', self.output)
        return result

    def uploads(self):
        return [raw for endpoint, _, raw in self.requests if endpoint == 'sessions']

    def test_private_transfer_preserves_loss_and_suppresses_utc_and_identifiers(self):
        self.assertEqual(self.cli(), 0)
        raw, = self.uploads()
        for field in (b'serial', b'adapter', b'private-', b'lat_deg', b'9467711'):
            self.assertNotIn(field, raw)
        body = json.loads(raw)
        self.assertEqual(body.keys(), {'stopped', 'consent', 'session_id', 'session'})
        self.assertIs(body['stopped'], True)
        self.assertIs(body['consent'], True)
        self.assertRegex(body['session_id'], r'^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$')
        self.assertEqual(body['session'], {'origin': 'synthetic', 'state': 'closed',
            'schema': 'glt.device-recording/1', 'samples': [
                dict(device='obd-1', channel='rpm', unit='rpm', gps_utc_ns=None, epoch=epoch, seq=seq,
                     t_ns=t, rx_ns=t + 10, value=value, quality=quality)
                for epoch, seq, t, value, quality in [(1, 2, 0, 900, 'valid'),
                    (1, 5, 80_000_000, None, 'missing'), (2, 1, 0, 0, 'valid')]]})
        for field in (self.receipt['id'], self.link['vehicle_id'], 'demo', 'obd-1.rpm', 'accel_x_g', '80000000'):
            self.assertIn(field, self.output)
        for endpoint, auth, _ in self.requests:
            self.assertTrue(auth == ('Bearer ' + self.token if endpoint in ('activate', 'sessions') else None))

    def test_gps_and_date_require_separate_confirmations(self):
        self.assertEqual(self.cli('gps-1.lat_deg', '--include-utc', answers='GPS\nUTC\nSEND\n'), 0)
        samples = json.loads(self.uploads()[0])['session']['samples']
        self.assertEqual([s['gps_utc_ns'] for s in samples],
                         [946771199960000000, 946771200040000000, 946771199960000000])
        self.assertEqual({s['device'] for s in samples}, {'gps-1'})

    def test_gps_without_confirmation_never_uploads(self):
        self.cli('gps-1.lat_deg', answers='SEND\n')
        self.assertFalse(self.uploads())

    def test_date_without_confirmation_never_uploads(self):
        self.cli('obd-1.rpm', '--include-utc', answers='SEND\n')
        self.assertFalse(self.uploads())

    def test_unavailable_selection_is_not_silently_trimmed(self):
        for key in ('gps-1.accel_x_g', 'gps-1.lon_deg', 'obd-2.rpm'):
            self.assertNotEqual(self.cli('obd-1.rpm', key), 0)
        self.assertFalse(self.requests)

    def test_real_and_recovered_sources_fail_before_pairing(self):
        with Recorder(self.root, 'real', vehicle_id='car', setup_revision=1,
                      origin='bench', devices={'a': 'OBD'}) as rec:
            rec.append(Sample('a', 0, 1, 0, 0, 'rpm', 'rpm', 1))
        self.path = rec.path
        self.assertNotEqual(self.cli(), 0)
        with self.assertRaises(InterruptedError):
            with Recorder(self.root, 'broken', vehicle_id='car', setup_revision=1, devices={'a': 'OBD'}) as rec:
                rec.append(Sample('a', 0, 1, 0, 0, 'rpm', 'rpm', 1))
                rec.flush()
                raise InterruptedError
        self.path = rec.path
        self.assertNotEqual(self.cli(), 0)
        recover(rec.path)
        self.assertNotEqual(self.cli(), 0)
        self.assertFalse(self.requests)

    def test_only_literal_preview_origin_without_userinfo_or_path(self):
        for origin in ('http://example.org', 'https://example.org', 'http://localhost:8000',
                       self.origin + '/', self.origin + '?secret', self.origin + '#frag',
                       self.origin + '@example.org', 'http://127.0.0.1:65536'):
            self.assertNotEqual(self.cli(origin=origin), 0)
        self.assertFalse(self.requests)

    def test_redirect_never_followed(self):
        self.responses['activate'] = [(307, self.link)]
        self.assertNotEqual(self.cli(), 0)
        self.assertFalse(self.uploads())

    def test_must_be_preview(self):
        self.caps['preview'] = False
        self.assertNotEqual(self.cli(), 0)
        self.assertEqual([r[0] for r in self.requests], ['capabilities'])

    def test_interrupt_cancels_with_original_proof(self):
        self.assertNotEqual(self.cli(wait=KeyboardInterrupt), 0)
        self.assertEqual([r[0] for r in self.requests], ['capabilities', 'code', 'cancel'])
        original = json.loads(self.requests[1][2])['installation_key']
        self.assertTrue(json.loads(self.requests[-1][2]) == {'device_code': self.proof, 'installation_key': original})

    def test_expiry_stops_polling_before_exchange(self):
        clock = [1]
        with patch('glt._device.time.monotonic', side_effect=lambda: clock[0]):
            self.assertNotEqual(self.cli(wait=lambda _: clock.append(clock.pop() + 301)), 0)
        self.assertNotIn('token', [r[0] for r in self.requests])

    def test_in_time_activation_survives_delayed_response(self):
        def clock():
            paths = [r[0] for r in self.requests]
            if 'activate' in paths:
                return 301  # Server accepted; response arrived after the code deadline.
            return 299 if 'token' in paths else 0

        with patch('glt._device.time.monotonic', side_effect=clock):
            self.assertEqual(self.cli(), 0)
        self.assertEqual([r[0] for r in self.requests],
                         ['capabilities', 'code', 'token', 'activate', 'activate', 'sessions'])
        self.assertIn(self.receipt['id'], self.output)

    def test_poll_backoff_and_lost_receipt_retry_with_unchanged_grant(self):
        self.responses['token'][:0] = [(400, {'error': 'authorization_pending', 'interval': 5}),
                                       (400, {'error': 'slow_down', 'interval': 10}),
                                       (429, {'error': 'rate_limited'}), (None, {})]
        self.responses['sessions'] = [(None, {}), (200, dict(self.receipt, duplicate=True))]
        self.assertEqual(self.cli(answers='SEND\nSEND\n'), 0)
        self.assertEqual(self.delays[:3], [5, 5, 10])
        self.assertGreaterEqual(self.delays[3], 17)
        self.assertGreater(self.delays[4], self.delays[3])
        first, second = self.uploads()
        self.assertEqual(first, second)
        self.assertIn('duplicate', self.output)
        requests = [r[0] for r in self.requests]
        self.assertIn('activate', requests[requests.index('sessions') + 1:-1])
        self.assertEqual(requests.count('code'), 1)

    def test_revoked_during_review_never_sends_recording(self):
        self.responses['activate'][1] = (401, {'error': 'invalid_token'})
        self.assertNotEqual(self.cli(), 0)
        self.assertFalse(self.uploads())

    def test_reject_public_receipt_and_never_echo_remote_messages(self):
        self.receipt.update(visibility='public', message='sensitive-response')
        self.assertNotEqual(self.cli(), 0)
        self.assertNotIn(self.receipt['id'], self.output)
        self.assertNotIn('sensitive-response', self.output)

    def test_additional_advertised_schemas_do_not_change_v1_payload(self):
        self.caps['schemas'].insert(0, 'glt.device-recording/2')
        self.assertEqual(self.cli(), 0)
        self.assertEqual(json.loads(self.uploads()[0])['session']['schema'], 'glt.device-recording/1')

    def test_schema_substring_is_not_a_supported_schema_list(self):
        self.caps['schemas'] = 'glt.device-recording/1'
        self.assertNotEqual(self.cli(), 0)
        self.assertEqual([r[0] for r in self.requests], ['capabilities'])

    def test_malformed_vehicle_uuid_cannot_authorize_transfer(self):
        self.link['vehicle_id'] = {}
        self.assertNotEqual(self.cli(), 0)
        self.assertFalse(self.uploads())

    def test_ambiguous_code_character_is_not_displayed(self):
        self.challenge['user_code'] = 'ABCD-EFGI'
        self.assertNotEqual(self.cli(), 0)
        self.assertNotIn('ABCD-EFGI', self.output)
        self.assertFalse(self.uploads())

    def test_malformed_receipt_id_is_not_displayed_as_success(self):
        self.receipt['id'] = 12
        self.assertNotEqual(self.cli(), 0)
        self.assertNotIn('Private receipt', self.output)

    def test_invalid_pairing_destination_cancels_without_displaying_code(self):
        self.challenge['verification_uri'] = 'https://example.org/#devices'
        self.assertNotEqual(self.cli(), 0)
        self.assertNotIn(self.challenge['user_code'], self.output)
        self.assertEqual([r[0] for r in self.requests], ['capabilities', 'code', 'cancel'])

    def test_expired_offer_is_not_activated(self):
        self.responses['token'][0][1]['activate_before'] = '2001-01-01T00:00:00Z'
        self.assertNotEqual(self.cli(), 0)
        self.assertNotIn('activate', [r[0] for r in self.requests])

    def test_disabled_or_noninteractive_terminal_cannot_start_pairing(self):
        args = ['--session', str(self.path), '--origin', self.origin, '--channels', 'obd-1.rpm']
        with redirect_stdout(Terminal()), redirect_stderr(Terminal()), patch('sys.stdin', Terminal('SEND\n')):
            self.assertNotEqual(transfer.main(args), 0)
            with patch('sys.stdin', StringIO('SEND\n')):
                self.assertNotEqual(transfer.main([*args, '--stopped']), 0)
        self.assertFalse(self.requests)

    def test_invalid_first_channel_group_is_not_overwritten(self):
        self.assertNotEqual(self.cli('obd-1.unknown', '--channels', 'obd-1.rpm'), 0)
        self.assertFalse(self.requests)

    def test_oversize_request_refused_before_code_issuance(self):
        with patch('glt.transfer._LIMIT', 550):
            self.assertNotEqual(self.cli(), 0)
        self.assertFalse(self.requests)

    def test_list_keeps_unsupported_data_local(self):
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(transfer.main(['--session', str(self.path), '--list']), 0)
        self.assertIn('obd-1.rpm', out.getvalue())
        self.assertIn('gps-1.accel_x_g', out.getvalue())
        self.assertNotIn('1.2345', out.getvalue())
        self.assertFalse(self.requests)

    def test_refusal_does_not_upload(self):
        self.cli(answers='no\n')
        self.assertFalse(self.uploads())
