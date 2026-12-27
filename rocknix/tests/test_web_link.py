# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Linking the standard way (RFC 8628) and the tokens that come of it, against a Web that keeps the RFCs' rules."""
from datetime import datetime, timedelta, timezone
from email.message import Message
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import secrets
import tempfile
from threading import Barrier, Event, Thread
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs
from uuid import uuid4

import pygame as pg

import dm_qr
from dm_display import Display
from dm_web import WebPanel
from dm_web_api import CLIENT_ID, CROWDED, SCOPES, URI, Device, Target, WebError, wider
from dm_web_auto import AutoSender
from dm_web_credential import NAME, Credential
from dm_web_display import SEEN_BY
from test_web_auto import FakeDevice, HEADER, ROWS

CODE = 'BCDF-GHJK'
CAPS = {'version': 1, 'scope': 'sessions:write', 'schemas': ['glt.device-recording/1'], 'sync': 'manual',
        'visibility': 'private', 'preview': False, 'passenger': True, 'sync_modes': ['manual', 'automatic'],
        'replace_schema': 'kiseki.replace/1', 'authorization': ['rfc8628']}


def pair():
    return 'kat_' + secrets.token_urlsafe(32), 'krt_' + secrets.token_urlsafe(32)


class Web:
    """One account and one link, as KISEKI Web answers. `script`: what comes in place of the next answers of a path."""

    def __init__(self):
        self.caps, self.calls, self.script = dict(CAPS), [], {}
        self.older_polls = []
        self.polls = []  # 'authorization_pending', 'slow_down', ... before the tokens.
        self.access = self.refresh = self.spent = None
        self.spare = False  # The spent refresh token still counts: nobody has used what came for it.
        self.handle, self.vehicle, self.visibility = 'driver', str(uuid4()), 'followers'
        self.expires = datetime.now(timezone.utc) + timedelta(days=90)
        self.revoked, self.received = [], []
        self.lose = set()  # Paths whose next answer is lost on its way back.

    def tokens(self):
        self.access, self.refresh = pair()
        self.expires += timedelta(days=2)
        return 200, {'access_token': self.access, 'refresh_token': self.refresh, 'token_type': 'Bearer',
                     'expires_in': 3600, 'scope': SCOPES}

    def end(self):
        self.access = self.refresh = self.spent = None

    def oauth(self, path, fields):
        assert fields['client_id'] == CLIENT_ID
        if path == 'device_authorization':
            self.asked = fields
            return 200, {'device_code': 'd' * 43, 'user_code': CODE, 'expires_in': 300, 'interval': 5,
                         'verification_uri': 'https://kiseki.teraren.com/device',
                         'verification_uri_complete': 'https://kiseki.teraren.com/device?user_code=' + CODE}
        if path == 'revoke':
            self.revoked.append(fields['token'])
            if fields['token'] in (self.refresh, self.spent):
                self.end()
            return 200, None
        if fields['grant_type'] == 'refresh_token':
            token = fields['refresh_token']
            if token == self.refresh:
                self.spent, self.spare = token, True
                return self.tokens()
            if token == self.spent and self.spare:
                return self.tokens()
            self.end()
            return 400, {'error': 'invalid_grant', 'error_description': 'x'}
        if self.polls:
            return 400, {'error': self.polls.pop(0)}
        return self.tokens()

    def older(self, path, asked):
        assert asked['operator'] == 'passenger'
        if path == 'code':
            self.key = asked['installation_key']
            return 200, {'device_code': 'd' * 43, 'user_code': 'ABCD-2345', 'verification_uri': URI, 'expires_in': 300,
                         'interval': 5}
        assert (asked['installation_key'], asked['device_code']) == (self.key, 'd' * 43)
        if self.older_polls:
            slow = self.older_polls.pop(0)
            return 400, {'error': slow, 'interval': 10 if slow == 'slow_down' else 5}
        self.access = secrets.token_urlsafe(32)
        soon = datetime.now(timezone.utc) + timedelta(minutes=5)
        return 200, {'access_token': self.access, 'token_type': 'Bearer', 'scope': 'sessions:write',
                     'activate_before': soon.isoformat()}

    def answer(self, method, path, body, headers):
        self.calls.append(path)
        if self.script.get(path):
            return self.script[path].pop(0)
        if path.startswith('/oauth/'):
            assert 'Authorization' not in headers
            return self.oauth(path[7:], {key: value for key, (value,) in parse_qs(body.decode()).items()})
        path = path.removeprefix('/api/device/')
        if path == 'capabilities':
            return 200, self.caps
        if path in ('code', 'token'):  # The way of 0.8.3 and before.
            return self.older(path, json.loads(body))
        if self.access is None or headers['Authorization'] != 'Bearer ' + self.access:
            return 401, {'error': 'invalid_token'}
        self.spare = False
        if path == 'activate':
            told = {'handle': self.handle, 'vehicle_id': self.vehicle, 'scope': 'sessions:write', 'expires_at': self.expires.isoformat()}
            if 'visibility' in json.loads(body).get('accepts', []):
                told['visibility'] = self.visibility
            return 200, told
        sent = json.loads(b''.join(body))
        self.received.append(sent)
        shown = f'visibility:{self.visibility}' in sent.get('accepts', [])
        return 200, {'id': str(uuid4()), 'duplicate': False, 'visibility': self.visibility if shown else 'private', 'pb_eligible': False}

    def connection(self, host, *, timeout, context):
        assert host == 'kiseki.teraren.com' and context.check_hostname
        return Connection(self)


class Connection:
    def __init__(self, web):
        self.web, self.sock, self.length = web, self, 0

    def connect(self):
        pass

    def settimeout(self, seconds):
        self.timeout = seconds

    def request(self, method, path, body=None, headers=None):
        self.path = path
        self.answered = self.web.answer(method, path, body, headers)
        if isinstance(self.answered, Exception):
            raise self.answered

    def getresponse(self):
        if self.path in self.web.lose:
            self.web.lose.discard(self.path)
            raise TimeoutError
        self.status, data = self.answered
        self.data = b'' if data is None else json.dumps(data).encode()
        self.headers = Message()
        self.headers['Content-Type'] = 'application/json'
        self.headers['Retry-After'] = '7'
        return self

    def read(self, size):
        return self.data[:size]

    def close(self):
        pass


class Clock:
    """monotonic() that moves on only while the app waits; also its stop flag."""

    def __init__(self):
        self.now, self.waits, self.stop_after = 0, [], None

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds
        return self.is_set()

    def is_set(self):
        return self.stop_after is not None and len(self.waits) >= self.stop_after


class LinkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.web, self.clock, self.shown = Web(), Clock(), []
        self.enterContext(patch('dm_web_api.HTTPSConnection', side_effect=self.web.connection))
        self.enterContext(patch('dm_web_api.monotonic', lambda: self.clock.now))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.device, self.credential = Device(), Credential(self.root)
        self.credential.create()

    def link(self):
        target = self.device.link(self.credential, self.clock, lambda *shown: self.shown.append(shown))
        self.credential.remember(target)
        return target

    def stored(self):
        credential = Credential(self.root)
        return credential if credential.load() else None

    def due(self):
        """An hour later, for every copy of the file."""
        data = json.loads((self.root / NAME).read_text())
        (self.root / NAME).write_text(json.dumps(data | {'renew': 0}))
        self.credential.load()

    def send(self, target, device=None):
        return (device or self.device).send(self.credential, target, b'{"consent":true,"session":{}}', self.clock, consent=True)

    def test_a_code_and_its_address_are_shown_and_the_tokens_kept(self):
        self.web.polls = ['authorization_pending', 'slow_down', 'authorization_pending']
        target = self.link()
        self.assertEqual(self.shown, [(CODE, 300, 'https://kiseki.teraren.com/device?user_code=' + CODE)])
        self.assertEqual(self.clock.waits, [5, 5, 10, 10])
        self.assertEqual(self.web.asked['installation_key'], self.credential.key)
        self.assertEqual((target.handle, target.vehicle, target.visibility), ('driver', self.web.vehicle, 'private'))
        stored = self.stored()
        self.assertEqual((stored.token, stored.refresh, stored.target.handle), (self.web.access, self.web.refresh, 'driver'))
        self.assertEqual(os.stat(self.root / NAME).st_mode & 0o777, 0o600)
        self.assertNotIn(self.web.refresh, repr(stored) + str(stored))
        self.assertNotIn('/api/device/code', self.web.calls)

    def test_lost_answers_slow_the_polling_and_the_limit_is_kept(self):
        self.web.script['/oauth/token'] = [TimeoutError(), (429, {'error': 'temporarily_unavailable'})]
        self.link()
        self.assertEqual(self.clock.waits, [5, 10, 10])
        self.credential.save(None)
        self.clock.waits.clear()
        self.web.lose = {'/oauth/token'}  # Allowed, but the tokens never came: the Web gives others.
        self.link()
        self.assertEqual(self.clock.waits, [5, 10])
        self.assertEqual(self.stored().token, self.web.access)

    def test_denied_expired_and_nonsense_leave_no_link(self):
        for answers, words in ((['access_denied'], '許可されません'), (['expired_token'], '期限'), (['invalid_grant'], '無効'),
                               (['authorization_pending'] * 99, '期限')):
            self.web.polls = list(answers)
            with self.subTest(answers=answers[0]), self.assertRaisesRegex(WebError, words):
                self.link()
            self.assertIsNone(self.stored().token)
        good = self.web.oauth('device_authorization', {'client_id': CLIENT_ID})[1]
        for changed in ({'verification_uri': 'https://evil.invalid/device'}, {'user_code': 'AAAA-0000'}, {'expires_in': '300'},
                        {'verification_uri_complete': 'https://evil.invalid/'}, {'interval': 0}, {'device_code': 'x'}):
            self.web.script['/oauth/device_authorization'] = [(200, good | changed)]
            self.shown.clear()
            with self.subTest(changed=changed), self.assertRaises(WebError):
                self.link()
            self.assertEqual(self.shown, [])

    def test_an_older_web_links_as_before(self):
        del self.web.caps['authorization']
        self.web.older_polls = ['authorization_pending', 'slow_down']
        target = self.link()
        self.assertEqual(self.shown, [('ABCD-2345', 300)])  # No address: the older screen, without a QR code.
        self.assertEqual(self.clock.waits, [5, 5, 10])
        self.assertEqual(self.web.calls, ['/api/device/capabilities', '/api/device/code', *['/api/device/token'] * 3,
                                          '/api/device/activate'])
        self.assertEqual((target.handle, target.vehicle), ('driver', self.web.vehicle))
        self.assertEqual((self.stored().token, self.stored().refresh), (self.web.access, None))
        self.send(target)
        self.assertEqual(len(self.web.received), 1)

    def test_a_link_of_before_goes_on_and_is_not_moved(self):
        token = secrets.token_urlsafe(32)
        self.credential.save(token)
        self.web.access = token
        target = self.link()
        self.assertEqual(target.handle, 'driver')
        self.assertFalse([path for path in self.web.calls if path.startswith('/oauth')])
        self.assertEqual(json.loads((self.root / NAME).read_text())['v'], 2)

    def test_b_after_the_owner_allowed_it_gives_the_link_back(self):
        self.clock.stop_after = 1
        with self.assertRaises(InterruptedError):
            self.link()
        self.assertEqual(self.web.revoked, [])  # Nothing was issued yet.
        self.clock.stop_after = None
        keep = Credential.keep

        def stopped(credential, *tokens, **new):
            self.clock.stop_after = 0
            return keep(credential, *tokens, **new)

        with patch.object(Credential, 'keep', stopped), self.assertRaises(InterruptedError):
            self.link()
        self.assertEqual(len(self.web.revoked), 1)
        self.assertIsNone(self.stored().token)

    def test_tokens_are_renewed_before_they_end_or_when_the_web_says_so(self):
        target = self.link()
        first = self.credential.refresh
        self.send(target)
        self.assertEqual(self.credential.refresh, first)
        self.due()
        self.send(target)
        second = self.credential.refresh
        self.assertNotEqual(second, first)
        self.web.access = 'ended early'
        self.send(target)
        self.assertNotEqual(self.credential.refresh, second)
        self.assertEqual(self.stored().refresh, self.web.refresh)
        # The end of the link moved on with it, for the warning before it.
        self.assertGreater(self.stored().target.expires, target.expires)

    def test_a_lost_renewal_is_asked_for_again_with_the_same_token(self):
        target = self.link()
        first = self.credential.refresh
        self.due()
        self.web.lose = {'/oauth/token'}
        with self.assertRaises(TimeoutError):
            self.device.recheck(self.credential, target, self.clock)
        self.assertEqual((self.credential.refresh, self.stored().refresh), (first, first))
        self.device.recheck(self.credential, target, self.clock)
        self.assertEqual(self.stored().refresh, self.web.refresh)

    def test_replies_lost_one_after_another_do_not_end_the_link(self):
        target = self.link()
        self.due()
        for _ in range(3):
            self.web.lose = {'/oauth/token'}
            with self.assertRaises((WebError, OSError)):
                self.send(target)
        self.send(target)
        self.assertEqual((len(self.web.received), self.stored().token), (1, self.web.access))

    def test_a_limit_on_new_codes_is_said_and_waited_for(self):
        limited = (429, {'error': 'temporarily_unavailable'})
        self.web.script['/oauth/device_authorization'] = [limited] * 2
        self.link()
        self.assertEqual(self.shown, [(None, 7), (None, 14),
                                      (CODE, 314, 'https://kiseki.teraren.com/device?user_code=' + CODE)])
        self.assertEqual(self.clock.waits, [7, 7, 5])
        self.credential.save(None)
        self.web.script['/oauth/device_authorization'] = [limited] * 9
        with self.assertRaisesRegex(WebError, '何度も'):
            self.link()
        self.assertEqual(self.web.calls.count('/oauth/device_authorization'), 3 + 5)
        self.web.script['/oauth/device_authorization'] = [limited]
        self.clock.now += 60
        self.clock.stop_after = len(self.clock.waits) + 1
        with self.assertRaises(InterruptedError):  # B while it waits.
            self.link()

    def test_a_card_that_cannot_store_the_new_tokens_never_uses_them(self):
        target = self.link()
        first = self.credential.refresh
        self.due()
        with patch('dm_web_credential.write_private', side_effect=OSError(28, 'ENOSPC')), self.assertRaisesRegex(WebError, '保存'):
            self.device.recheck(self.credential, target, self.clock)
        self.assertEqual(self.credential.refresh, first)
        self.device.recheck(self.credential, target, self.clock)  # Space again: the spare try.

    def test_only_invalid_grant_forgets_the_link(self):
        target = self.link()
        for answer in ((400, {'error': 'invalid_request'}), (404, {}), (503, {}), (401, {'error': 'invalid_client'}),
                       (429, {'error': 'temporarily_unavailable'}), (500, {})):
            self.due()
            self.web.script['/oauth/token'] = [answer]
            with self.subTest(answer=answer), self.assertRaises(WebError) as refused:
                self.device.recheck(self.credential, target, self.clock)
            self.assertIn(refused.exception.reason, ('server', 'limited'))
            self.assertEqual(self.stored().refresh, self.web.refresh)
            self.clock.now += 10
        for description, reason in (('vehicle_changed', 'vehicle'), ('x', 'auth')):
            target = self.link()
            self.due()
            self.web.script['/oauth/token'] = [(400, {'error': 'invalid_grant', 'error_description': description})]
            with self.assertRaises(WebError) as refused:
                self.device.recheck(self.credential, target, self.clock)
            self.assertEqual((refused.exception.reason, self.stored().token), (reason, None))
            self.assertTrue(self.device.ghost_invalidated.is_set())

    def test_a_copied_token_ends_the_link(self):
        target = self.link()
        self.due()
        thief = Web.oauth(self.web, 'token', {'client_id': CLIENT_ID, 'grant_type': 'refresh_token', 'refresh_token': self.credential.refresh})[1]
        self.web.answer('POST', '/api/device/activate', b'{}', {'Authorization': 'Bearer ' + thief['access_token']})
        with self.assertRaises(WebError) as refused:
            self.device.recheck(self.credential, target, self.clock)
        self.assertEqual((refused.exception.reason, self.web.access), ('auth', None))

    def test_the_panel_and_the_unattended_worker_renew_once_between_them(self):
        target = self.link()
        self.due()
        copies, barrier, errors = [Credential(self.root) for _ in range(5)], Barrier(5), []

        def use(copy):
            copy.load()
            device = Device()
            device.probe(Event())
            barrier.wait()
            try:
                device.recheck(copy, target, Event())
            except Exception as exc:  # noqa: BLE001 - told below
                errors.append(exc)

        threads = [Thread(target=use, args=(copy,)) for copy in copies]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((errors, self.web.calls.count('/oauth/token')), ([], 2))  # Linking, then one renewal.
        self.assertEqual({copy.refresh for copy in copies}, {self.web.refresh})
        # A copy from before the renewal, noting its target, brings no spent token back.
        self.credential.remember(target)
        self.assertEqual(self.stored().refresh, self.web.refresh)

    def test_a_file_replaced_while_it_is_opened_is_read_anew(self):
        self.link()
        before, opening = self.stored(), os.open

        def replaced(path, *args, **kwargs):
            fd = opening(path, *args, **kwargs)
            if path == before.path:
                opened.stop()
                before.remember(before.target)  # Another worker's write, just now.
            return fd

        opened = patch('dm_web_credential.os.open', replaced)
        opened.start()
        self.assertTrue(Credential(self.root).load())

    def test_an_erase_during_a_renewal_stays_an_erase(self):
        target = self.link()
        self.due()
        keep = Credential.keep

        def erased(credential, *tokens, **new):
            Credential(self.root).delete()
            return keep(credential, *tokens, **new)

        with patch.object(Credential, 'keep', erased), self.assertRaises(WebError):
            self.device.recheck(self.credential, target, self.clock)
        self.assertFalse((self.root / NAME).exists())
        self.assertIsNone(self.web.access)

    def test_the_people_named_go_with_the_run_and_a_change_stops_it(self):
        self.web.caps['visibilities'] = ['private', 'followers', 'public']
        target = self.link()
        self.assertEqual(self.send(target)['visibility'], 'followers')
        self.assertEqual(self.web.received[-1]['accepts'], ['recording_exists', 'visibility:followers'])
        self.web.visibility = 'public'
        with self.assertRaises(WebError) as refused:
            self.send(target)
        self.assertEqual((refused.exception.reason, len(self.web.received)), ('visibility', 1))
        self.assertTrue(self.stored().token)
        self.web.visibility = 'friends'
        with self.assertRaises(WebError):
            self.link()

    def test_a_web_that_does_not_say_who_sees_a_run_is_not_asked(self):
        target = self.link()
        self.assertEqual((target.visibility, self.device.visibility), ('private', None))
        self.send(target)
        self.assertEqual(self.web.received[-1]['accepts'], ['recording_exists'])

    @classmethod
    def setUpClass(cls):
        pg.init()

    def panel(self):
        self.enterContext(patch('dm_web_api.monotonic', time.monotonic))
        panel = WebPanel(self.root)
        self.addCleanup(panel.auto.close)
        panel.open()
        return panel

    def finish(self, panel):
        panel.worker.join(10)
        panel.update(None)

    def test_erasing_the_link_ends_it_on_the_web_too_if_it_can(self):
        for reachable in (True, False):
            self.credential.create()
            self.link()
            refresh, panel = self.web.refresh, self.panel()
            panel.act('X')
            self.assertTrue(panel.renews)
            panel.confirm_at = -9
            if not reachable:
                self.web.script['/oauth/revoke'] = [OSError()]
            panel.act('Y')
            self.finish(panel)
            with self.subTest(reachable=reachable):
                self.assertEqual(panel.message, '連携を解除し、本体からも消去しました' if reachable else '本体の連携情報を消去しました')
                self.assertEqual(refresh in self.web.revoked, reachable)
                self.assertFalse((self.root / NAME).exists())

    def test_every_screen_says_who_will_see_the_run_and_fits(self):
        display = Display(pg.Surface((640, 480)))
        panel = self.panel()
        self.credential.keep(*pair(), 3600, new=True)
        panel.session = self.root / 'racebox-20000101-000000-abcd1234.csv'
        for visibility, words in SEEN_BY.items():
            panel.device.visibility = visibility
            panel.target = Target('d' * 26, str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90), visibility)
            panel.renews, panel.summary = True, True
            panel.auto_choice = 'full'
            panel.receipt = {'id': str(uuid4()), 'duplicate': False, 'visibility': visibility}
            panel.code, panel.deadline, panel.qr = 'WWWW-WWWW', time.monotonic() + 299, dm_qr.encode('https://kiseki.teraren.com/device?user_code=WWWW-WWWW')
            for screen, said in (('linked', words), ('confirm', words), ('auto_confirm', words), ('code', '同じコード'),
                                 ('done', '公開範囲：' + words), ('reset', '解除'), ('working', CROWDED),
                                 ('error', CROWDED)):
                panel.screen, texts = screen, []
                panel.crowded, panel.busy_until = True, time.monotonic() + 59
                panel.message = CROWDED if screen == 'error' else 'link'
                real = display.text

                def text(x, y, string, face='label', color=None, align='left', **more):
                    width = getattr(display.f, face).size(string)[0]
                    left = x - width / 2 if align == 'center' else x - width if align == 'right' else x
                    self.assertTrue(-1 <= left and left + width <= 641, (screen, string, left, width))
                    texts.append(string)
                    return real(x, y, string, face, *(() if color is None else (color,)), *(() if align == 'left' else (align,)), **more)

                with patch.object(display, 'text', text):
                    panel.draw(display)
                with self.subTest(visibility=visibility, screen=screen):
                    self.assertIn(said, ''.join(texts))
        self.assertTrue(panel.qr_image)
        with patch('dm_web_display._qr', side_effect=AssertionError):
            panel.screen = 'code'
            panel.draw(display)  # Drawn once for each code.
        panel._notice('code', ('BBBB-BBBB', time.monotonic() + 299, panel.qr))
        self.assertIsNone(panel.qr_image)


class AutoVisibilityTests(unittest.TestCase):
    def test_it_stops_when_more_people_would_see_the_runs_than_agreed_to(self):
        for agreed, told, sent in (('private', None, 1), ('private', 'private', 1), ('private', 'followers', 0), ('followers', 'followers', 1),
                                   ('followers', 'public', 0), ('public', 'private', 1)):
            with self.subTest(agreed=agreed, told=told), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                credential = Credential(root)
                credential.create()
                credential.save(secrets.token_urlsafe(32))
                credential.remember(Target('driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=9)))
                run = root / 'racebox-20000102-000000-abcd1234.csv'
                run.write_text(HEADER + ROWS)
                run.with_suffix('.closed').write_text(uuid4().hex)
                device = FakeDevice()
                device.visibility = told
                auto = AutoSender(root, device, grace=0)
                auto.cards = lambda: []
                auto.enable('detail', visibility=agreed)
                auto.changed = False
                auto.update(None, root, None, None)
                auto.step()
                self.assertEqual((len(device.sent), auto.on), (sent, bool(sent)))
                if not sent:
                    self.assertEqual((auto.visibility, auto.changed), ('private', True))
                    self.assertIn('公開範囲が広がりました', auto.status[0])

    def test_wider(self):
        self.assertTrue(wider('public', 'followers') and wider('followers', 'private'))
        self.assertFalse(wider('private', 'private') or wider('followers', 'public'))


class QrTests(unittest.TestCase):
    # Made by the `qrcode` package (version 4, level L, bytes) and read back by ZXing: one hexadecimal number a row.
    ROWS = (
        '1fc99b67f 1053edb41 175f9945d 174eee45d 1750d435d 105acbd41 1fd55557f 1949b00 1a6428976 14b669d49 '
        '166c1ec59 7b064bd3 97113bc9 bf2b57f 1d61396ba 2a1d8c3a 1d52f3d51 110420b0c 27888d6b 1096bb968 '
        '1f5f5798a d03b38c5 1acbe35e9 f3795f4b 10e270ff0 16fb31d 1fd2c1952 10420fd10 1745a3df1 1759f8e74 '
        '1747543bd 10515ab00 1fdc39952').split()

    def test_the_pattern_is_that_of_another_encoder(self):
        rows = dm_qr.encode('https://kiseki.teraren.com/device?user_code=BCDF-GHJK')
        self.assertEqual([f"{int(''.join('01'[dark] for dark in row), 2):x}" for row in rows], self.ROWS)

    def test_a_longer_text_is_refused_not_cut(self):
        self.assertEqual(len(dm_qr.encode('x' * dm_qr.MAX_BYTES)), dm_qr.SIZE)
        with self.assertRaises(ValueError):
            dm_qr.encode('x' * (dm_qr.MAX_BYTES + 1))


if __name__ == '__main__':
    unittest.main()
