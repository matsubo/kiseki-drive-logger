# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""KISEKI Web Device API v1. A grant belongs to one interactive preview run."""

from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException, IncompleteRead
import json
import re
import secrets
import time
from uuid import UUID


SCHEMA = 'glt.device-recording/1'
_SCOPE = 'sessions:write'
_SECRET = re.compile('[a-zA-Z0-9_-]{43}')
_LOST = (OSError, IncompleteRead)


class TransferError(Exception):
    """Only locally authored, safe-to-display messages."""


class _Limited(TransferError):
    def __init__(self, seconds):
        super().__init__(f'Rate limited. Wait {seconds} s before trying again.')
        self.seconds = seconds


def _require(condition):
    if not condition:
        raise TransferError('Unexpected Device API response. Check the link and history in Web.')


def _uuid(value):
    return isinstance(value, str) and str(UUID(value)) == value


def _future(value):
    instant = datetime.fromisoformat(value)
    _require(instant.tzinfo is not None and instant > datetime.now(UTC))
    return instant


def _object(fields):
    data = dict(fields)
    _require(len(data) == len(fields))
    return data


class Preview:
    def __init__(self, origin):
        match = re.fullmatch(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})', origin)
        if not match or int(match[1]) > 65535:
            raise TransferError('Use only the local preview: http://127.0.0.1:PORT')
        self.origin, self.port = origin, int(match[1])
        self.key = secrets.token_urlsafe(32)
        self.token = None

    def _request(self, endpoint, body=None, *, timeout=10):
        # Never consult browser cookies, environment proxies, DNS names or a redirect target.
        headers = {'Content-Type': 'application/json'}
        if endpoint in ('activate', 'sessions'):
            headers['Authorization'] = 'Bearer ' + self.token
        if isinstance(body, dict):
            body = json.dumps(body, allow_nan=False).encode()
        conn = HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        try:
            conn.request('GET' if body is None else 'POST', '/api/device/' + endpoint, body, headers)
            with conn.getresponse() as response:
                if response.status == 429:
                    delay = response.getheader('Retry-After', '')
                    _require(re.fullmatch('[0-9]{1,6}', delay))
                    raise _Limited(int(delay))
                if response.status not in (200, 400):
                    message = {401: 'Link expired or revoked. Check Web.', 403: 'Permission denied.',
                               409: 'Link or recording conflict. Check devices and history in Web.',
                               410: 'Recording deleted. Do not retry.'}
                    raise TransferError(message.get(response.status, f'Device API refused (HTTP {response.status}).'))
                _require(response.headers.get_content_type() == 'application/json')
                payload = response.read(8193)
                _require(len(payload) <= 8192)
                if response.length:
                    raise IncompleteRead(payload)
                result = json.loads(payload, object_pairs_hook=_object)
                _require(isinstance(result, dict))
                if response.status == 400:
                    if endpoint == 'token' and result.get('error') in ('authorization_pending', 'slow_down'):
                        return result
                    raise TransferError('Request denied, cancelled, expired or invalid.')
                _require('error' not in result)
                return result
        finally:
            conn.close()

    def _activate(self, timeout=10):
        link = self._request('activate', {'stopped': True}, timeout=timeout)
        handle = link['handle']
        _require(link['scope'] == _SCOPE and isinstance(handle, str) and 0 < len(handle) <= 150
                 and handle.isprintable() and handle.strip() == handle)
        _require(_uuid(link['vehicle_id']))
        return handle, link['vehicle_id'], _future(link['expires_at'])

    def _poll(self, proof, deadline, interval):
        self.token = None
        while time.monotonic() + interval < deadline:
            time.sleep(interval)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                if self.token is None:
                    reply = self._request('token', {**proof, 'stopped': True}, timeout=min(10, remaining))
                    if 'error' in reply:
                        _require(type(reply['interval']) is int and reply['interval'] >= 5)
                        interval = max(reply['interval'], interval + (5 if reply['error'] == 'slow_down' else 0))
                        continue
                    _require(reply['scope'] == _SCOPE and reply['token_type'] == 'Bearer'
                             and _SECRET.fullmatch(reply['access_token']))
                    before = _future(reply['activate_before'])
                    self.token = reply['access_token']
                remaining = min(deadline - time.monotonic(), (before - datetime.now(UTC)).total_seconds())
                if remaining <= 0:
                    break
                # Once Web activates the grant, its expiry supersedes the code deadline.
                return self._activate(timeout=min(10, remaining))
            except _Limited as exc:
                interval = max(interval, exc.seconds)
            except _LOST:
                interval *= 2
        raise TransferError('Pairing timed out. Start again while stopped.')

    def pair(self):
        caps = self._request('capabilities')
        _require(type(caps['version']) is int and caps['version'] == 1 and caps['preview'] is True
                 and caps['sync'] == 'manual' and caps['visibility'] == 'private'
                 and caps['scope'] == _SCOPE and isinstance(caps['schemas'], list)
                 and all(isinstance(item, str) for item in caps['schemas']) and SCHEMA in caps['schemas'])
        start = time.monotonic()
        challenge = self._request('code', {'installation_key': self.key, 'name': 'キセキアプリ',
                                           'model': 'KISEKI App SIM', 'scope': _SCOPE, 'stopped': True})
        _require(_SECRET.fullmatch(challenge['device_code']))
        proof = {'installation_key': self.key, 'device_code': challenge['device_code']}
        link = None
        try:
            _require(challenge['verification_uri'] == self.origin + '/#devices'
                     and re.fullmatch('[A-HJ-KM-NP-Z2-9]{4}-[A-HJ-KM-NP-Z2-9]{4}', challenge['user_code'])
                     and type(challenge['expires_in']) is int and challenge['expires_in'] == 300
                     and type(challenge['interval']) is int and challenge['interval'] >= 5)
            print('While stopped only. Ctrl+C cancels. Approve in Web:', challenge['verification_uri'])
            print('Code:', challenge['user_code'], '(300 s)', end='', flush=True)
            link = self._poll(proof, start + 300, challenge['interval'])
            return link
        finally:
            print('\r\033[2K', end='', flush=True)
            if link is None:
                try:
                    self._request('cancel', proof)
                except (TransferError, OSError, HTTPException, ValueError, RecursionError):
                    print('Cancellation unconfirmed. Check devices in Web and revoke any active link.')

    def send(self, link, payload):
        # Recheck after human review (including every retry), before disclosing any observations.
        _require(link[2] > datetime.now(UTC) and self._activate() == link)
        try:
            receipt = self._request('sessions', payload)
        except _LOST:
            return None  # Commit is uncertain; only the operator may resubmit these exact bytes.
        _require(receipt.keys() == {'id', 'duplicate', 'visibility', 'pb_eligible'}
                 and receipt['visibility'] == 'private' and receipt['pb_eligible'] is False
                 and type(receipt['duplicate']) is bool and _uuid(receipt['id']))
        return receipt
