# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.message import Message
from http.client import IncompleteRead, RemoteDisconnected
import io
import gzip
import json
from pathlib import Path
import tempfile
from threading import Event
import time
import secrets
import ssl
import unittest
from unittest.mock import patch
from uuid import uuid4

from dm_ghost import Ghost
from dm_sessions import UploadState
from dm_web_api import Device, Exists, WebError, announced_values, replace_supported, set_flow
from dm_web_v2 import prepare_v2
from test_ghost import EPOCH, LAYOUTS, layout
from test_web_v2 import write_recording


class Reply:
    def __init__(self, data, status=200):
        self.status = status
        self.data = json.dumps(data).encode()
        self.length = 0
        self.headers = Message()
        self.headers['Content-Type'] = 'application/json'
        self.headers['Retry-After'] = '21'

    def read(self, size):
        return self.data[:size]


class Clock:
    def __init__(self):
        self.now = 0
        self.stop = False

    def wait(self, seconds):
        if not self.stop:
            self.now += seconds
        return self.stop

    def is_set(self):
        return self.stop


class Credentials:
    def __init__(self):
        self.key = secrets.token_urlsafe(32)
        self.token = None

    def save(self, token):
        self.token = token


# A Web on the grid of dm_model.Course. `ghost_schema` stays for the apps before it.
GHOST_CAPS = dict(ghost_schema='kiseki.ghost/1', ghost_schemas=['kiseki.ghost/1', 'kiseki.ghost/2'])


class Harness(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.vault = Credentials()
        self.device = Device()
        self.secret = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        self.caps = dict(version=1, scope='sessions:write', schemas=['glt.device-recording/1'],
                         sync='manual', visibility='private', preview=False, passenger=True)
        self.marker = {'operator': 'passenger'}
        self.accepts = {}  # What `activate` and `ghost` say this app understands.
        self.code = dict(verification_uri='https://kiseki.teraren.com/#devices', user_code='TEST-WEB2',
                         device_code=secrets.token_urlsafe(32), interval=5, expires_in=300)
        self.offer = dict(access_token=self.secret, token_type='Bearer', scope='sessions:write',
                          activate_before=(now + timedelta(seconds=300)).isoformat())
        self.target = dict(handle='driver', vehicle_id=str(uuid4()), scope='sessions:write',
                           expires_at=(now + timedelta(days=90)).isoformat())
        self.steps = []
        self.timeouts = []
        self.bodies = []
        self.displayed = []
        self.calls = []
        self.enterContext(patch('dm_web_api.monotonic', lambda: self.clock.now))
        conn = self.enterContext(patch('dm_web_api.HTTPSConnection', side_effect=self.connect))
        self.connection = conn.return_value
        self.connection.request.side_effect = self.request

    def connect(self, host, *, timeout, context):
        self.timeouts.append(timeout)
        self.assertEqual(host, 'kiseki.teraren.com')
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        return self.connection

    def request(self, method, path, body, headers):
        self.calls.append((path, self.clock.now))
        expected, response = self.steps.pop(0)
        self.assertEqual(path, '/api/device/' + expected)
        self.assertEqual(method, 'GET' if expected == 'capabilities' else 'POST')
        if expected in ('activate', 'sessions', 'sessions/parts', 'ghost'):
            self.assertEqual(headers['Authorization'], 'Bearer ' + self.secret)
        else:
            self.assertNotIn('Authorization', headers)
        if expected in ('code', 'token', 'cancel'):
            self.assertEqual(json.loads(body)['installation_key'], self.vault.key)
        if expected in ('token', 'cancel'):
            self.assertEqual(json.loads(body)['device_code'], self.code['device_code'])
        if expected in ('sessions', 'sessions/parts'):
            body = b''.join(body)
            self.assertEqual(len(body), int(headers['Content-Length']))
            if headers.get('Content-Encoding') == 'gzip':
                self.assertLessEqual(len(body), self.device.max_request_bytes)
                body = gzip.decompress(body)
            self.uploaded = body
            self.bodies.append(json.loads(body))
        if expected == 'cancel':
            self.assertEqual(set(json.loads(body)), {'installation_key', 'device_code'})
        elif expected != 'capabilities':
            posted = json.loads(body)
            self.assertEqual({key: posted[key] for key in ('operator', 'stopped') if key in posted}, self.marker)
            if expected in ('activate', 'ghost'):
                self.assertEqual(posted, self.marker | self.accepts)
        if isinstance(response, Exception):
            raise response
        self.connection.getresponse.return_value = response

    def pair(self):
        return self.device.link(self.vault, self.clock, lambda *args: self.displayed.append(args))


class DeviceTest(Harness):
    def test_legacy_requires_recent_measured_zero_and_renegotiates_after_reconnect(self):
        self.vault.token = self.secret
        legacy = self.caps.copy()
        del legacy['passenger']
        self.steps = [('capabilities', Reply(self.caps)), ('activate', Reply(self.target))]
        self.device.update_speed(80)
        self.pair()
        for speed in (None, 0.02, 50, False, float('nan')):
            self.device.update_speed(speed)
            self.steps = [('capabilities', Reply(legacy))]
            with self.assertRaisesRegex(WebError, '助手席'):
                self.pair()
            self.assertEqual(self.calls[-1][0], '/api/device/capabilities')
        self.device.update_speed(0)
        self.clock.now += 1
        self.steps = [('capabilities', Reply(legacy))]
        with self.assertRaisesRegex(WebError, '助手席'):
            self.pair()
        self.marker = {'stopped': True}
        self.device.update_speed(0.0)
        self.accepts = {'accepts': ['kiseki.ghost/2']}
        self.steps = [('capabilities', Reply(dict(legacy, **GHOST_CAPS))),
                      ('activate', Reply(self.target)), ('activate', Reply(self.target)), ('ghost', Reply({'ghost': None}))]
        target = self.pair()
        self.assertIsNone(self.device.fetch_ghost(self.vault, target, self.clock))
        self.device.update_speed(None)
        with self.assertRaisesRegex(WebError, '助手席'):
            self.device.send(self.vault, target, b'{"session":{}}', self.clock, consent=True)
        self.device.update_speed(0)
        receipt = dict(id=str(uuid4()), duplicate=False, visibility='private', pb_eligible=False)
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(receipt))]
        self.device.send(self.vault, target, b'{"session":{}}', self.clock, consent=True)
        self.assertEqual(json.loads(self.uploaded), {'session': {}, 'stopped': True})
        self.marker, self.accepts = {'operator': 'passenger'}, {}
        self.device.update_speed(None)
        self.steps = [('capabilities', Reply(self.caps)), ('activate', Reply(self.target))]
        self.assertEqual(self.pair(), target)

    def test_invalid_passenger_capability_never_downgrades_or_activates(self):
        self.vault.token = self.secret
        self.device.update_speed(0)
        for value in (1, 'true', None):
            self.steps = [('capabilities', Reply(dict(self.caps, passenger=value)))]
            with self.assertRaises(WebError):
                self.pair()
            self.assertEqual(self.calls[-1][0], '/api/device/capabilities')

    def test_legacy_rechecks_speed_after_connect_and_while_polling_but_allows_cancel(self):
        self.marker = {'stopped': True}
        caps = dict(self.caps, passenger=False)
        self.device.update_speed(0)
        self.steps = [('capabilities', Reply(caps))]

        def connected():
            if self.calls:
                self.device.update_speed(1)

        self.connection.connect.side_effect = connected
        with self.assertRaisesRegex(WebError, '助手席'):
            self.pair()
        self.assertEqual(len(self.calls), 1)
        self.connection.connect.side_effect = None
        self.device.update_speed(0)
        self.steps = [('capabilities', Reply(caps)), ('code', Reply(self.code)), ('cancel', Reply({'ok': True}))]
        with self.assertRaisesRegex(WebError, '助手席'):
            self.device.link(self.vault, self.clock, lambda *_: self.device.update_speed(None))
        self.assertEqual(self.calls[-1][0], '/api/device/cancel')
        self.assertNotIn('/api/device/token', [path for path, _ in self.calls])

    def test_poll_backoff_activation_and_no_automatic_upload(self):
        self.steps = [('capabilities', Reply(self.caps)), ('code', Reply(self.code)),
                      ('token', Reply(dict(error='authorization_pending', interval=5), 400)),
                      ('token', Reply(dict(error='slow_down', interval=10), 400)),
                      ('token', TimeoutError()), ('token', Reply({}, 429)), ('token', Reply(self.offer)),
                      ('activate', ConnectionError()), ('activate', Reply(self.target))]
        target = self.pair()
        self.assertEqual([t for p, t in self.calls if p.endswith('/token')], [5, 10, 20, 40, 61])
        self.assertEqual([t for p, t in self.calls if p.endswith('/activate')], [61, 103])
        self.assertEqual(self.vault.token, self.secret)
        self.assertEqual(target.vehicle, self.target['vehicle_id'])
        self.assertEqual(self.displayed, [('TEST-WEB2', 300)])
        with self.assertRaises(WebError):
            self.device.send(self.vault, target, b'{}', self.clock, consent=False)
        self.steps = [('activate', Reply(self.target)), ('sessions', TimeoutError())]
        with self.assertRaises(WebError):
            self.device.send(self.vault, target, b'{"session":{}}', self.clock, consent=True)
        self.assertEqual(self.calls[-1][0], '/api/device/sessions')

    def test_summary_capability_must_match_each_connection_and_rejection_never_retries(self):
        self.vault.token = self.secret
        for schema, supported in (('kiseki.drive-summary/1', True), (None, False),
                                  ('kiseki.drive-summary/2', False)):
            caps = dict(self.caps, summary_schema=schema) if schema else self.caps
            self.steps = [('capabilities', Reply(caps)), ('activate', Reply(self.target))]
            target = self.pair()
            self.assertIs(self.device.supports_summary, supported)
            if supported:
                self.steps = [('activate', Reply(self.target)), ('sessions', Reply({'error': 'invalid_recording'}, 400))]
                with self.assertRaises(WebError):
                    self.device.send(self.vault, target, b'{"session":{"schema":"kiseki.drive-summary/1"}}',
                                     self.clock, consent=True)
        self.assertEqual([p for p, _ in self.calls].count('/api/device/sessions'), 1)

    def test_upload_unchanged_bytes_and_require_a_whole_receipt(self):
        self.vault.token = self.secret
        self.steps = [('capabilities', Reply(self.caps)), ('activate', Reply(self.target))]
        target = self.pair()
        payload = b'{"samples":[' + b'1,' * 20000 + b'2]}'
        receipt = dict(id=str(uuid4()), duplicate=True, visibility='private', pb_eligible=False)
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(receipt))]
        accepted = self.device.send(self.vault, target, payload, self.clock, consent=True)
        self.assertEqual(self.uploaded, b'{"operator":"passenger",' + payload[1:])
        self.assertTrue(accepted['duplicate'])
        for bad in (Reply(dict(receipt, visibility='everyone')), Reply(dict(receipt, pb_eligible=True)), Reply({}, 409), Reply({}, 410)):
            self.steps = [('activate', Reply(self.target)), ('sessions', bad)]
            with self.assertRaises(WebError):
                self.device.send(self.vault, target, payload, self.clock, consent=True)
        for visibility in ('private', 'followers', 'public'):  # A retry tells how the run is by now.
            self.steps = [('activate', Reply(self.target)), ('sessions', Reply(dict(receipt, visibility=visibility)))]
            self.assertEqual(self.device.send(self.vault, target, payload, self.clock, consent=True)['visibility'], visibility)

    def test_stop_before_activation_cancels_offer_and_drops_invalidated_token(self):
        def save(token):
            self.vault.token = token
            self.clock.stop = True

        self.vault.save = save
        self.steps = [('capabilities', Reply(self.caps)), ('code', Reply(self.code)),
                      ('token', Reply(self.offer)), ('cancel', Reply({'ok': True}))]
        with self.assertRaises(InterruptedError):
            self.pair()
        self.assertEqual(self.calls[-1][0], '/api/device/cancel')
        self.assertIsNone(self.vault.token)

    def test_preview_redirects_and_invalid_origin_are_rejected(self):
        for caps in (Reply(dict(self.caps, preview=True)), Reply({}, 302), Reply({}, 307), Reply({}, 308)):
            self.steps = [('capabilities', caps)]
            with self.assertRaises(WebError):
                self.pair()
        self.steps = [('capabilities', Reply(self.caps)),
                      ('code', Reply(dict(self.code, verification_uri='https://example.org/'))), ('cancel', Reply({}))]
        with self.assertRaises(WebError):
            self.pair()
        self.assertEqual(self.calls[-1][0], '/api/device/cancel')
        self.assertFalse(self.displayed)

    def test_cancel_while_waiting_and_expiry(self):
        for cancel in (True, False):
            self.steps = [('capabilities', Reply(self.caps)), ('code', Reply(dict(self.code, interval=301))),
                          ('cancel', Reply({'ok': True}))]
            with self.assertRaises((WebError, InterruptedError)):
                self.device.link(self.vault, self.clock, lambda *_: setattr(self.clock, 'stop', cancel))
            self.assertEqual(self.calls[-1][0], '/api/device/cancel')
            self.clock.stop = False
        self.assertEqual(self.clock.now, 300)

    def test_manual_ghost_fetch_requires_capability_and_bound_target(self):
        self.device.update_speed(82)
        self.vault.token = self.secret
        self.steps = [('capabilities', Reply(self.caps)), ('activate', Reply(self.target))]
        target = self.pair()
        with self.assertRaises(WebError):
            self.device.fetch_ghost(self.vault, target, self.clock)
        self.accepts = {'accepts': ['kiseki.ghost/2']}
        self.steps = [('capabilities', Reply(dict(self.caps, **GHOST_CAPS))), ('activate', Reply(self.target))]
        target = self.pair()
        self.steps = [('activate', Reply(dict(self.target, vehicle_id=str(uuid4()))))]
        with self.assertRaises(WebError):
            self.device.fetch_ghost(self.vault, target, self.clock)
        self.assertNotIn('/api/device/ghost', [p for p, _ in self.calls])
        self.steps = [('activate', Reply(self.target)), ('ghost', Reply({'ghost': None}))]
        self.assertIsNone(self.device.fetch_ghost(self.vault, target, self.clock))
        self.steps = [('activate', Reply(self.target)), ('ghost', Reply({'ghost': layout('suzuka')}))]
        ghost = Ghost(clock=lambda: EPOCH)
        ghost.stage(self.device.fetch_ghost(self.vault, target, self.clock))
        self.assertAlmostEqual(ghost.course.length_m, LAYOUTS['suzuka']['length'], delta=.1)

    def test_older_web_is_neither_asked_for_a_ghost_nor_sent_the_new_field(self):
        # It rejects unknown fields, and its curve was measured on another grid.
        self.vault.token = self.secret
        for offered in (dict(ghost_schemas=None), dict(ghost_schemas=['kiseki.ghost/1']),
                        dict(ghost_schemas='kiseki.ghost/2'), {}):
            with self.subTest(offered=offered):
                # Also after a newer Web: what one offered must not outlive its capabilities.
                self.accepts = {'accepts': ['kiseki.ghost/2']}
                self.steps = [('capabilities', Reply(dict(self.caps, **GHOST_CAPS))), ('activate', Reply(self.target))]
                self.pair()
                self.accepts = {}
                self.device.ghost_invalidated.clear()
                caps = dict(self.caps, ghost_schema='kiseki.ghost/1', **offered)
                self.steps = [('capabilities', Reply(caps)), ('activate', Reply(self.target))]
                target = self.pair()
                self.assertTrue(self.device.ghost_invalidated.is_set())
                with self.assertRaisesRegex(WebError, 'Web の更新'):
                    self.device.fetch_ghost(self.vault, target, self.clock)
                self.assertNotIn('/api/device/ghost', [path for path, _ in self.calls])

    def test_ghost_refuses_wrong_envelope_grant_overrun_and_revocation(self):
        self.vault.token = self.secret
        self.accepts = {'accepts': ['kiseki.ghost/2']}
        self.steps = [('capabilities', Reply(dict(self.caps, **GHOST_CAPS))), ('activate', Reply(self.target))]
        target = self.pair()
        for reply in (Reply({'ghost': None, 'extra': 1}), Reply({'ghost': []}),
                      Reply({'ghost': {'valid_until': int(target.expires.timestamp()) + 1}}),
                      Reply({'ghost': None}, 302), Reply({}, 401)):
            self.steps = [('activate', Reply(self.target)), ('ghost', reply)]
            with self.assertRaises(WebError):
                self.device.fetch_ghost(self.vault, target, self.clock)
        self.assertIsNone(self.vault.token)
        self.assertTrue(self.device.ghost_invalidated.is_set())

    def test_manual_requests_never_use_the_automatic_declaration(self):
        self.vault.token = self.secret
        caps = dict(self.caps, sync_modes=['manual', 'automatic'])
        self.steps = [('capabilities', Reply(caps)), ('activate', Reply(self.target))]
        target = self.pair()
        self.assertTrue(self.device.supports_auto)
        receipt = dict(id=str(uuid4()), duplicate=False, visibility='private', pb_eligible=False)
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(receipt))]
        self.device.send(self.vault, target, b'{"consent":true,"session":{}}', self.clock, consent=True)
        self.assertEqual(json.loads(self.uploaded), {'operator': 'passenger', 'consent': True, 'session': {}})
        for modes in (None, 'automatic', ['manual']):
            self.steps = [('capabilities', Reply(dict(self.caps, sync_modes=modes))), ('activate', Reply(self.target))]
            self.pair()
            self.assertFalse(self.device.supports_auto)
        with self.assertRaises(WebError):
            self.device.send(self.vault, target, b'{}', self.clock, consent='standing')

    def test_automatic_device_swaps_in_standing_consent_and_refuses_other_bodies(self):
        auto = Device(automatic=True)
        auto._passenger = True
        with self.assertRaises(WebError):
            auto.send(self.vault, None, b'{}', self.clock, consent=True)
        self.vault.token = self.secret
        self.marker = {'operator': 'automatic'}
        with patch.object(Device, '_recheck'):
            with self.assertRaises(WebError):  # Not the reviewed {"consent":true,... bytes.
                auto.send(self.vault, None, b'{"session":{}}', self.clock, consent='standing')

    def test_recheck_revocation_and_target_change_block_upload(self):
        self.vault.token = self.secret
        self.steps = [('capabilities', Reply(self.caps)), ('activate', Reply(self.target)),
                      ('activate', Reply(dict(self.target, vehicle_id=str(uuid4())))), ('activate', Reply({}, 401))]
        target = self.pair()
        for _ in range(2):
            with self.assertRaises(WebError):
                self.device.send(self.vault, target, b'{}', self.clock, consent=True)
        self.assertIsNone(self.vault.token)
        self.assertNotIn('/api/device/sessions', [p for p, _ in self.calls])

    def test_every_link_check_is_logged_with_its_flow_and_how_it_ended(self):
        # As 0.7.8 shipped, a resend whose link check met new terms to accept left nothing in app.log.
        self.vault.token = self.secret
        self.steps = [('capabilities', Reply(self.caps)), ('activate', Reply(self.target)),
                      ('activate', Reply(dict(self.target, vehicle_id=str(uuid4())))),
                      ('activate', Reply({'error': 'terms_required', 'message': '<server text>'}, 403))]
        set_flow('resend')  # Named by the worker that started it (this thread).
        self.addCleanup(set_flow, None)
        out = io.StringIO()
        with redirect_stdout(out):
            target = self.pair()
            for _ in range(2):
                with self.assertRaises(WebError):
                    self.device.recheck(self.vault, target, self.clock)
            with self.assertRaises(WebError):
                self.device.recheck(self.vault, replace(target, expires=datetime.now(timezone.utc)), self.clock)
        self.assertEqual(out.getvalue().splitlines(), [
            'Web link check (resend): ok',
            'Web link check (resend): ok', 'Web link check (resend): moved (vehicle)',
            'Web link check (resend): refused HTTP 403 terms_required (terms)',
            'Web link check (resend): expired'])


V2_CAPS = dict(schemas=['glt.device-recording/1', 'glt.device-recording/2'], encodings=['gzip'],
               max_request_bytes=8388608, max_decoded_bytes=67108864, parts_schema='kiseki.parts/1',
               replace_schema='kiseki.replace/1', max_values=6000000)


class UploadV2Test(Harness):
    """glt.device-recording/2, kiseki.parts/1 and kiseki.replace/1 against the documented replies."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = write_recording(self.root, rows=2000)
        self.vault.token = self.secret
        self.receipt = dict(id=str(uuid4()), duplicate=False, visibility='private', pb_eligible=False)

    def linked(self, caps=V2_CAPS):
        self.steps = [('capabilities', Reply(dict(self.caps, **caps))), ('activate', Reply(self.target))]
        return self.pair()

    def prepared(self, limit=None):
        options = {'max_request_bytes': limit} if limit else {}
        return prepare_v2(self.root, self.path, True, True, Event(), **options)

    def test_capabilities_choose_v2_only_as_announced(self):
        self.linked()
        device = self.device
        self.assertEqual((device.supports_v2, device.supports_parts, device.supports_replace, device.max_request_bytes,
                          device.max_values), (True, True, True, 8388608, 6000000))
        for caps in ({}, dict(V2_CAPS, encodings=['br']), dict(V2_CAPS, max_request_bytes='8 MiB'),
                     dict(V2_CAPS, schemas=['glt.device-recording/1'])):
            self.linked(caps)
            self.assertFalse(device.supports_v2)
        self.assertTrue(device.supports_replace)
        # A Web before kiseki.replace/1 (0.5/0.6 era) never sees `accepts`: it would reject the request.
        target = self.linked({})
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(self.receipt))]
        device.send(self.vault, target, b'{"consent":true,"session":{}}', self.clock, consent=True)
        self.assertEqual(json.loads(self.uploaded), {'operator': 'passenger', 'consent': True, 'session': {}})
        with self.assertRaises(WebError):
            device.upload(self.vault, target, self.prepared(), self.clock, consent=True)

    def test_what_the_web_offers_is_remembered_for_the_history(self):
        features = self.root / 'web.features'
        self.device = Device(features=features)
        self.assertFalse(replace_supported(self.root))
        self.linked()
        self.assertTrue(replace_supported(self.root))
        self.assertEqual(features.stat().st_mode & 0o077, 0)
        self.assertEqual(announced_values(self.root), 6000000)  # Where the recorder splits long runs.
        self.linked({})  # A Web without kiseki.replace/1.
        self.assertFalse(replace_supported(self.root))
        self.assertIsNone(announced_values(self.root))
        self.device = Device(features=features)
        self.linked(dict(V2_CAPS, max_values=12))  # Wrongly small: the recorder must not split every row.
        self.assertEqual(announced_values(self.root), 100_000)

    def test_one_gzip_request_with_the_declaration_and_accepts(self):
        target = self.linked()
        prepared = self.prepared()
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(self.receipt))]
        self.assertEqual(self.device.upload(self.vault, target, prepared, self.clock, consent=True), self.receipt)
        body = self.bodies[-1]
        self.assertEqual({k: v for k, v in body.items() if k != 'session'},
                         {'operator': 'passenger', 'consent': True, 'session_id': prepared.session_id,
                          'accepts': ['recording_exists']})
        self.assertEqual(body['session']['schema'], 'glt.device-recording/2')

    def test_the_new_names_go_only_to_a_web_that_lists_them_until_it_refuses_one(self):
        old = V2_CAPS['schemas']
        new = ['kiseki.recording/1', 'kiseki.recording/2']
        v1 = b'{"consent":true,"session_id":"a","session":{"schema":"glt.device-recording/1","samples":["glt.device-recording/1"]}}'
        for listed, names in ((old, old), (old + new, new), (old + new[:1], [new[0], old[1]])):
            target = self.linked(dict(V2_CAPS, schemas=listed))
            self.assertEqual(self.device.names, tuple(names))
            self.steps = [('activate', Reply(self.target)), ('sessions', Reply(self.receipt))]
            self.device.send(self.vault, target, v1, self.clock, consent=True)
            self.assertEqual(self.bodies[-1]['session'], {'schema': names[0], 'samples': [old[0]]})
        target = self.linked(dict(V2_CAPS, schemas=old + new))
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply({'error': 'invalid_recording'}, 400)),
                      ('sessions', Reply(self.receipt))]
        self.device.send(self.vault, target, v1, self.clock, consent=True)
        self.assertEqual([body['session']['schema'] for body in self.bodies[-2:]], [new[0], old[0]])
        self.linked(dict(V2_CAPS, schemas=old + new))
        self.assertEqual(self.device.names, tuple(old))
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply({'error': 'invalid_recording'}, 400))]
        with self.assertRaises(WebError):
            self.device.send(self.vault, target, v1, self.clock, consent=True)

    def test_replace_is_sent_only_by_hand_and_its_receipt_says_replaced(self):
        target = self.linked()
        old = str(uuid4())
        replaced = dict(self.receipt, id=old, replaced=True)
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(replaced))]
        self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True, replace=old)
        self.assertEqual(self.bodies[-1]['replace'], old)
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(replaced))]
        self.device.send(self.vault, target, b'{"consent":true,"session":{}}', self.clock, consent=True, replace=old)
        self.assertEqual(json.loads(self.uploaded), {'operator': 'passenger', 'accepts': ['recording_exists'],
                                                     'replace': old, 'consent': True, 'session': {}})
        for reply in (self.receipt, dict(replaced, id=str(uuid4()))):  # Must come back as the same run, replaced.
            self.steps = [('activate', Reply(self.target)), ('sessions', Reply(reply))]
            with self.assertRaises(WebError):
                self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True, replace=old)
        auto = Device(automatic=True)
        auto._passenger, auto.supports_replace, auto.supports_v2 = True, True, True
        with patch.object(Device, '_recheck'), self.assertRaises(WebError):
            auto.upload(self.vault, target, self.prepared(), self.clock, consent='standing', replace=old)

    def test_an_owner_not_allowed_v2_is_sent_v1_and_keeps_the_link(self):
        # 403 v2_not_enabled: the Web announces v2 to every handheld but takes it only from allowed owners.
        target = self.linked()
        prepared = self.prepared()
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply({'error': 'v2_not_enabled'}, 403))]
        with self.assertRaises(WebError) as caught:
            self.device.upload(self.vault, target, prepared, self.clock, consent=True)
        self.assertEqual(caught.exception.reason, 'v2_not_enabled')
        self.assertNotIn('権限', str(caught.exception))
        self.assertEqual(self.vault.token, self.secret)  # The link is fine.
        self.assertFalse(self.device.supports_v2)
        self.linked()  # Announced again on the next connection: still v1 from this handheld.
        self.assertFalse(self.device.supports_v2)
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(self.receipt))]
        self.device.send(self.vault, target, b'{"consent":true,"session":{}}', self.clock, consent=True)
        self.assertNotIn('Content-Encoding', self.connection.request.call_args.args[3])

    def test_every_documented_refusal_has_a_plain_message(self):
        target = self.linked()
        prepared = self.prepared()
        existing = str(uuid4())
        cases = [
            (Reply({'error': 'recording_exists', 'id': existing, 'replace': 'available'}, 409), Exists, 'exists'),
            (Reply({'error': 'replace_mismatch', 'reason': 'nothing_added'}, 409), '増えるものがありません', 'replace'),
            (Reply({'error': 'replace_mismatch', 'reason': 'span'}, 409), '範囲を含んでいません', 'replace'),
            (Reply({'error': 'replace_mismatch', 'reason': 'value_mismatch'}, 409), '値と一致しません', 'replace'),
            (Reply({'error': 'replace_mismatch', 'reason': 'channel_missing'}, 409), '項目が足りません', 'replace'),
            (Reply({'error': 'replace_mismatch', 'reason': 'too_little_overlap'}, 409), '共通部分が少なすぎます', 'replace'),
            (Reply({'error': 'replace_mismatch', 'reason': 'rows_missing'}, 409), '標本が足りません', 'replace'),
            (Reply({'error': 'recording_too_large'}, 413), '上限', 'too_large'),
            (Reply({'error': 'replace_downgrade'}, 409), '要約だけに', 'replace'),
            (Reply({'error': 'replace_vehicle'}, 409), '別の車両の走行です。「この走行を新しく送信」で送れます', 'replace'),
            (Reply({'error': 'replace_certified'}, 409), '認定済み', 'replace'),
            (Reply({'error': 'replace_not_found'}, 404), 'Web にありません。「この走行を新しく送信」で送れます', 'replace'),
            (Reply({'error': 'recording_conflict'}, 409), 'Web に別の内容で保存済み。送り直しは「詳細で送り直す」',
             'conflict'),
            (Reply({'error': 'recording_deleted'}, 410), 'Web で削除された走行です。置き換えも再送もできません', 'gone'),
            (Reply({'error': 'replace_manual_only'}, 403), '手動', 'replace'),
            (Reply({'error': 'quota_exceeded'}, 403), '保存容量', 'quota'),
            (Reply({'error': 'terms_required'}, 403), '新しい規約に同意するまで送信できません', 'terms'),
            (Reply({'error': 'too_large'}, 413), '上限', 'too_large'),
            (Reply({'error': 'invalid_request'}, 400), '無効', 'invalid'),
        ]
        for reply, expected, reason in cases:
            with self.subTest(reason=reason, expected=expected):
                self.steps = [('activate', Reply(self.target)), ('sessions', reply)]
                with self.assertRaises(WebError) as caught:
                    self.device.upload(self.vault, target, prepared, self.clock, consent=True, replace=existing)
                self.assertEqual(caught.exception.reason, reason)
                if expected is Exists:
                    self.assertEqual(caught.exception.id, existing)
                else:
                    self.assertIn(expected, str(caught.exception))

    def test_a_refusal_keeps_its_http_status_and_error_code_for_the_log(self):
        # Codes only as the Web's fixed identifiers: anything else (server text) is never kept.
        target = self.linked()
        prepared = self.prepared()
        cases = [
            (Reply({'error': 'replace_mismatch', 'reason': 'rows_missing'}, 409), 409, 'replace_mismatch/rows_missing'),
            (Reply({'error': 'replace_mismatch', 'reason': 'Rows <b>gone</b>'}, 409), 409, 'replace_mismatch'),
            (Reply({'error': 'quota_exceeded'}, 403), 403, 'quota_exceeded'),
            (Reply({'error': 'recording_deleted'}, 410), 410, 'recording_deleted'),
            (Reply({'error': 'invalid_request'}, 400), 400, 'invalid_request'),
            (Reply({'error': 'Bearer abc.def secret'}, 409), 409, None),
            (Reply({}, 500), 500, None),
        ]
        for reply, status, code in cases:
            with self.subTest(status=status, code=code):
                self.steps = [('activate', Reply(self.target)), ('sessions', reply)]
                with self.assertRaises(WebError) as caught:
                    self.device.upload(self.vault, target, prepared, self.clock, consent=True, replace=str(uuid4()))
                self.assertEqual((caught.exception.status, caught.exception.code), (status, code))

    def test_an_upload_says_how_much_of_it_has_gone(self):
        target = self.linked()
        prepared = self.prepared()
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(self.receipt))]
        sent = []
        self.device.upload(self.vault, target, prepared, self.clock, consent=True, sent=sent.append)
        length = int(self.connection.request.call_args.args[3]['Content-Length'])
        self.assertEqual(sum(sent), length)

    def test_parts_resume_after_a_failure_with_the_same_upload(self):
        target = self.linked(dict(V2_CAPS, max_request_bytes=65536))
        prepared = self.prepared(2200)
        self.device.max_request_bytes = 2200
        count = prepared.count
        self.assertGreaterEqual(count, 3)
        state = UploadState(self.root, self.path)

        def progress(*received):
            return Reply({'upload_id': self.bodies[-1]['upload_id'], 'received': list(received), 'complete': False}, 202)

        replies = iter([lambda: progress(0), TimeoutError()])
        self.steps = [('activate', Reply(self.target))] + [('sessions/parts', None)] * 2
        self.connection.request.side_effect = lambda *args: self.part(args, replies)
        with self.assertRaisesRegex(WebError, '未確認'):
            self.device.upload(self.vault, target, prepared, self.clock, consent=True, resume=state)
        first = self.bodies[0]
        self.assertEqual({k: first[k] for k in ('index', 'count', 'sha256')}, {'index': 0, 'count': count,
                                                                                'sha256': prepared.sha256})
        self.assertEqual(state.load()['received'], [0])
        # After a restart: a new Device, the same card. Only the parts the Web lacks, under the same upload_id.
        self.device = Device()
        target = self.linked(dict(V2_CAPS, max_request_bytes=65536))
        self.device.max_request_bytes = 2200
        sent = len(self.bodies)
        later = [lambda i=i: progress(*range(i + 1)) for i in range(1, count - 1)] + [lambda: Reply(self.receipt)]
        replies = iter(later)
        self.steps = [('activate', Reply(self.target))] + [('sessions/parts', None)] * (count - 1)
        self.assertEqual(self.device.upload(self.vault, target, prepared, self.clock, consent=True, resume=state),
                         self.receipt)
        resumed = self.bodies[sent:]
        self.assertEqual([b['index'] for b in resumed], list(range(1, count)))
        self.assertEqual({b['upload_id'] for b in resumed}, {first['upload_id']})
        self.assertIsNone(state.load())

    def test_a_mismatched_upload_starts_once_more_with_a_new_id(self):
        target = self.linked(dict(V2_CAPS, max_request_bytes=65536))
        prepared = self.prepared(2200)
        self.device.max_request_bytes = 2200
        state = UploadState(self.root, self.path)
        state.save({'upload_id': str(uuid4()), 'received': [], 'created': 0})  # Older than 23 hours: unused.
        replies = iter([lambda: Reply({'error': 'upload_mismatch'}, 409)]
                       + [lambda i=i: Reply({'upload_id': self.bodies[-1]['upload_id'], 'received': list(range(i + 1)),
                                             'complete': False}, 202) for i in range(prepared.count - 1)]
                       + [lambda: Reply(self.receipt)])
        self.steps = [('activate', Reply(self.target))] + [('sessions/parts', None)] * (prepared.count + 1)
        self.connection.request.side_effect = lambda *args: self.part(args, replies)
        self.device.upload(self.vault, target, prepared, self.clock, consent=True, resume=state)
        ids = [b['upload_id'] for b in self.bodies]
        self.assertNotEqual(ids[0], ids[1])
        self.assertEqual(len(set(ids[1:])), 1)

    def test_the_last_part_refused_drops_the_resume_but_a_full_quota_keeps_it(self):
        target = self.linked(dict(V2_CAPS, max_request_bytes=65536))
        prepared = self.prepared(2200)
        self.device.max_request_bytes = 2200
        count = prepared.count
        state = UploadState(self.root, self.path)

        def accepted(i):
            return lambda: Reply({'upload_id': self.bodies[-1]['upload_id'], 'received': list(range(i + 1)),
                                  'complete': False}, 202)

        # Quota on the last part: the Web keeps the others; after freeing space only the last goes again.
        replies = iter([accepted(i) for i in range(count - 1)] + [lambda: Reply({'error': 'quota_exceeded'}, 403)])
        self.steps = [('activate', Reply(self.target))] + [('sessions/parts', None)] * count
        self.connection.request.side_effect = lambda *args: self.part(args, replies)
        with self.assertRaisesRegex(WebError, '保存容量'):
            self.device.upload(self.vault, target, prepared, self.clock, consent=True, resume=state)
        self.assertEqual(state.load()['received'], list(range(count - 1)))
        sent = len(self.bodies)
        replies = iter([lambda: Reply({'error': 'replace_mismatch', 'reason': 'rows_missing'}, 409)])
        self.steps = [('activate', Reply(self.target)), ('sessions/parts', None)]
        with self.assertRaisesRegex(WebError, '標本が足りません'):
            self.device.upload(self.vault, target, prepared, self.clock, consent=True, resume=state)
        self.assertEqual([b['index'] for b in self.bodies[sent:]], [count - 1])
        self.assertIsNone(state.load())  # The Web dropped the parts: the next try starts afresh.

    def test_parts_expired_on_the_web_start_once_more(self):
        target = self.linked(dict(V2_CAPS, max_request_bytes=65536))
        prepared = self.prepared(2200)
        self.device.max_request_bytes = 2200
        state = UploadState(self.root, self.path)
        state.save({'upload_id': str(uuid4()), 'received': list(range(prepared.count - 1)), 'created': int(time.time()),
                    'count': prepared.count, 'sha256': prepared.sha256, 'automatic': False, 'replace': None})
        replies = iter([lambda: Reply({'error': 'upload_not_found'}, 404)]
                       + [lambda i=i: Reply({'upload_id': self.bodies[-1]['upload_id'], 'received': list(range(i + 1)),
                                             'complete': False}, 202) for i in range(prepared.count - 1)]
                       + [lambda: Reply(self.receipt)])
        self.steps = [('activate', Reply(self.target))] + [('sessions/parts', None)] * (prepared.count + 1)
        self.connection.request.side_effect = lambda *args: self.part(args, replies)
        self.assertEqual(self.device.upload(self.vault, target, prepared, self.clock, consent=True, resume=state),
                         self.receipt)
        self.assertEqual([b['index'] for b in self.bodies], [prepared.count - 1, *range(prepared.count)])
        self.assertNotEqual(self.bodies[0]['upload_id'], self.bodies[1]['upload_id'])

    def test_uploads_wait_for_the_web_to_register_and_other_requests_do_not(self):
        # Connecting gives up after 10 s. A block of an upload may take a slow phone link 60 s, and the
        # reply to it 120 s.
        target = self.linked()
        self.steps = [('activate', Reply(self.target)), ('sessions', Reply(self.receipt))]
        self.timeouts.clear()
        self.connection.reset_mock(return_value=False, side_effect=False)
        self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True)
        self.assertEqual(self.timeouts, [10, 10])
        steps = [(name, call.args[0] if name != 'getresponse' else None) for name, call in
                 ((c[0], c) for c in self.connection.mock_calls) if name in ('request', 'sock.settimeout', 'getresponse')]
        self.assertEqual(steps, [('request', 'POST'), ('getresponse', None),
                                 ('sock.settimeout', 60), ('request', 'POST'),
                                 ('sock.settimeout', 120), ('getresponse', None)])

    def test_a_lost_connection_is_told_from_an_answer_that_makes_no_sense(self):
        target = self.linked()
        for failure, reason in ((TimeoutError(), 'connection'), (ConnectionResetError(), 'connection'),
                                (BrokenPipeError(), 'connection'), (ssl.SSLError('eof'), 'connection'),
                                (RemoteDisconnected(), 'connection'), (IncompleteRead(b''), 'connection'),
                                (Reply({'nonsense': 1}), 'protocol'), (Reply({}, 502), 'server')):
            for send in (lambda: self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True),
                         lambda: self.device.send(self.vault, target, b'{"session":{}}', self.clock, consent=True)):
                with self.subTest(failure=failure):
                    self.steps = [('activate', Reply(self.target)), ('sessions', failure)]
                    with self.assertRaises(WebError) as caught:
                        send()
                    self.assertEqual(caught.exception.reason, reason)
                    if reason == 'connection':
                        self.assertEqual(str(caught.exception), '受領は未確認です。Web の履歴を確認')

    def test_a_busy_web_is_waited_for_as_it_asks_and_never_counted(self):
        target = self.linked()
        busy = Reply({'error': 'busy'}, 503)
        self.steps = [('activate', Reply(self.target)), ('sessions', busy)]
        with self.assertRaises(WebError) as caught:
            self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True)
        self.assertEqual((caught.exception.reason, str(caught.exception)),
                         ('busy', 'Web が混み合っています。自動で再試行'))
        self.assertEqual((self.device.busy_at, self.device.retry_at), (self.clock.now + 21, 0))  # Retry-After
        # Until then only uploads wait: the link check goes out, the upload is not sent again.
        self.steps = [('activate', Reply(self.target))]
        self.calls.clear()
        with self.assertRaises(WebError) as caught:
            self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True)
        self.assertEqual(caught.exception.reason, 'busy')
        self.assertEqual([path for path, _ in self.calls], ['/api/device/activate'])
        slow = Reply({'error': 'busy'}, 503)
        slow.headers.replace_header('Retry-After', '3600')
        self.clock.now = self.device.busy_at
        self.steps = [('activate', Reply(self.target)), ('sessions', slow)]
        with self.assertRaises(WebError):
            self.device.upload(self.vault, target, self.prepared(), self.clock, consent=True)
        self.assertEqual(self.device.busy_at, self.clock.now + 300)  # At most five minutes.

    def test_a_busy_web_mid_parts_is_waited_for_and_the_same_part_sent_again(self):
        target = self.linked(dict(V2_CAPS, max_request_bytes=65536))
        prepared = self.prepared(2200)
        self.device.max_request_bytes = 2200
        replies = iter([lambda: Reply({'upload_id': self.bodies[-1]['upload_id'], 'received': [0], 'complete': False},
                                      202), lambda: Reply({'error': 'busy'}, 503)]
                       + [lambda i=i: Reply({'upload_id': self.bodies[-1]['upload_id'], 'received': list(range(i + 1)),
                                             'complete': False}, 202) for i in range(1, prepared.count - 1)]
                       + [lambda: Reply(self.receipt)])
        self.steps = [('activate', Reply(self.target))] + [('sessions/parts', None)] * (prepared.count + 1)
        self.connection.request.side_effect = lambda *args: self.part(args, replies)
        start = self.clock.now
        self.device.upload(self.vault, target, prepared, self.clock, consent=True)
        self.assertEqual([b['index'] for b in self.bodies], [0, 1, *range(1, prepared.count)])
        self.assertGreaterEqual(self.clock.now - start, 21)

    def part(self, args, replies):
        """Like request(), with each part's reply decided after the part is seen."""
        self.request(*args)
        if args[1] == '/api/device/sessions/parts':
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            self.connection.getresponse.return_value = reply()
