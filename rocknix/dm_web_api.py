# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Production-only Device API. Calls run on the Web panel's single worker, never the SDL thread."""
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection, IncompleteRead
import json
import os
from pathlib import Path
import re
import secrets
import ssl
from threading import Event, Lock, local
from time import monotonic, time
from urllib.parse import urlencode
from uuid import UUID, uuid4

from dm_ghost import SCHEMA as GHOST_SCHEMA
from dm_web_recording import NAME, SCHEMA, SUMMARY_SCHEMA
from dm_pids import UNITS
from dm_version import VERSION
from dm_web_v2 import CAR, NAME as NAME_V2, PARTS_SCHEMA, RAW_PIDS, SCHEMA as SCHEMA_V2


HOST = 'kiseki.teraren.com'
URI = 'https://' + HOST + '/#devices'
LOST = 'Web で「なくした」にされた本体です'
LEGACY_REQUIRED = 'この Web は助手席からの操作に未対応です'
GHOST_REQUIRED = 'ゴーストの受信は Web の更新をお待ちください'
_SCOPE = 'sessions:write'
_SECRET = re.compile('[a-zA-Z0-9_-]{43}')
# A Web that announces `authorization: ["rfc8628"]` links by the standard way: a code (and QR code) for /device, an access
# token for an hour, and a refresh token that works once and brings the next pair. Any other Web links as before, and a
# link made that way goes on until it ends.
CLIENT_ID = 'f0b6d3a2-5c1e-4c58-9a57-2d7c1f6a8e31'  # This app, at the Web. Public: it proves nothing by itself.
LINK_URI = 'https://' + HOST + '/device'
# Not `courses:read`: the owner allows that on the Web whether or not it is asked for here, and versions up to 0.8.6, which an
# update may be put back to, take no other scopes in a reply than these two.
SCOPES = 'sessions:write ghosts:read'
_DEVICE_CODE = 'urn:ietf:params:oauth:grant-type:device_code'
_ACCESS, _REFRESH = re.compile('kat_[a-zA-Z0-9_-]{43}'), re.compile('krt_[a-zA-Z0-9_-]{43}')
_USER_CODE = re.compile('[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}')
# The Web may wait 20 s for its database before it renews. A renewal it did carry out has to be asked for again.
RENEW_TIMEOUT = 60
# One at a time, whichever worker's: the second finds the new tokens in the file.
_RENEWING = Lock()
# Who sees a run, as the Web names it, from the fewest people to the most.
VISIBILITIES = ('private', 'followers', 'public')
VISIBILITY_CHANGED = 'Web の公開範囲の既定が変わりました。もう一度確認してください'


def wider(visibility, than):
    """Whether more people see a run with `visibility`."""
    return VISIBILITIES.index(visibility) > VISIBILITIES.index(than)


class WebError(Exception):
    """Only fixed local messages belong on screen. Never display a server body or exception.

    `reason` is a fixed local category for unattended callers, never a server string. A refusal
    carries its HTTP `status` and the Web's error `code` (see _code) for the app log.
    """

    def __init__(self, message, reason=None, *, status=None, code=None):
        super().__init__(message)
        self.reason, self.status, self.code = reason, status, code


def _unconfirmed(exc):
    """Whether the Web took an upload is not known: the connection failed ('connection'), or its answer
    made no sense."""
    return WebError('受領は未確認です。Web の履歴を確認',
                    'connection' if isinstance(exc, (OSError, HTTPException)) else 'unconfirmed')


class _Refusal(Exception):
    """An OAuth error (RFC 6749, 5.2; RFC 8628, 3.5): the Web's code and description, never for the screen."""

    def __init__(self, status, data):
        super().__init__()
        self.status, self.code, self.description = status, data.get('error'), data.get('error_description')
        interval = data.get('interval')
        self.interval = interval if type(interval) is int and 0 < interval <= 300 else 0
        self.wipe = data.get('wipe') is True


class _Stale(Exception):
    """401 for a token that can be renewed."""


class _Limited(WebError):
    def __init__(self, message):
        super().__init__(message, 'limited')


BUSY = 'Web が混み合っています。自動で再試行'
CROWDED = '短い間に連携が何度も求められています'
CODE_TRIES = 5
# The raw files of a run, as they are (dm_web_files).
FILES_SCHEMA = 'kiseki.attachments/1'
# The owner's own courses (dm_own), and the most bytes of an answer with them: 20 courses of 7 km take a third of it.
COURSES_SCHEMA, COURSES_LARGEST = 'kiseki.own-courses/1', 1 << 20
# By this the Web knows which orders for a lost handheld the app carries out (dm_lost): from 0.8.5 on.
_AGENT = {'User-Agent': f'KISEKI/{VERSION}'}
_UUID = re.compile('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def _uploads(endpoint):
    """Registering a long v2 run takes the Web seconds: uploads wait longer than other requests."""
    return endpoint in ('sessions', 'sessions/parts') or endpoint.startswith('attachments/')


UPLOAD_TIMEOUT = 120
# A block of an upload over a slow phone link. Connecting, and every other request, gets 10 s.
SEND_TIMEOUT = 60


class _Busy(WebError):
    """503 busy: the Web is registering another large upload. Retry the same body after Retry-After."""

    def __init__(self):
        super().__init__(BUSY, 'busy')


class Exists(WebError):
    """409 recording_exists: the Web already holds this run (from an earlier link). `id` is its record."""

    def __init__(self, recording_id):
        super().__init__('Web に受領済みの走行です。「詳細で送り直す」で置き換えられます', 'exists')
        self.id = recording_id


class _Gzip:
    """A request body built per request from the declaration: `build(fields)` returns gzip bytes."""

    def __init__(self, build):
        self.build = build


class _Block(bytes):
    """A request body that goes as it is: one gzip member of a raw file."""


# 403 v2_not_enabled: the Web announces glt.device-recording/2 to every handheld but takes it (and
# kiseki.parts/1, and any gzip body) only from the owners it allows, refusing before reading the body.
# Nothing was stored and the link is fine: the same run goes in v1, and this Device sends v1 from here on.
V2_REFUSED = 'v2_not_enabled'
# 403 error codes with a fixed local meaning. Any other 403 is a missing permission.
_FORBIDDEN = {V2_REFUSED: ('Web が全行の送信を未許可。再送すると間引いて作ります', V2_REFUSED),
              'terms_required': ('Web で新しい規約に同意するまで送信できません', 'terms'),
              'quota_exceeded': ('Web の保存容量が上限です', 'quota'),
              'attachments_full': ('記録ファイル用の Web の空きがありません', 'files_full'),
              'auto_disabled': ('Web で自動送信が停止されています', 'auto_disabled'),
              'consent_required': ('送信方式が Web と合いません。アプリを更新してください', 'consent'),
              'replace_manual_only': ('送り直しは手動の送信でだけできます', 'replace')}
# Nothing to replace under this link (another account or vehicle since): the item that works.
SEND_ANEW = '「この走行を新しく送信」で送れます'
# 409 recording_conflict: the Web holds this run with other content. Says all the owner needs (no
# check-and-retry advice beside it on screen).
CONFLICT = 'Web に別の内容で保存済み。送り直しは「詳細で送り直す」'
# Error codes of 404, 409 and 413 with a fixed local meaning (kiseki.replace/1, kiseki.parts/1).
_REJECTED = {'replace_downgrade': ('詳細を要約だけに置き換えることはできません', 'replace'),
             'replace_vehicle': (f'別の車両の走行です。{SEND_ANEW}', 'replace'),
             'replace_certified': ('認定済みの走行は置き換えられません', 'replace'),
             'replace_not_found': (f'Web にありません。{SEND_ANEW}', 'replace'),
             'recording_conflict': (CONFLICT, 'conflict'),
             'part_conflict': ('分割送信をやり直します', 'restart'),
             'upload_mismatch': ('分割送信をやり直します', 'restart'),
             'upload_not_found': ('分割送信をやり直します', 'restart'),  # Parts expired on the Web.
             'run_not_found': ('Web にこの走行がありません', 'no_run'),
             'recording_too_large': ('送信サイズの上限を超えています', 'too_large')}
# 409 replace_mismatch: why the Web could not confirm the new recording holds the old one.
MISMATCH = {'channel_missing': '前に送った項目が足りません',
            'span': '前に送った記録の範囲を含んでいません',
            'value_mismatch': '前に送った値と一致しません',
            'too_little_overlap': '前に送った記録との共通部分が少なすぎます',
            'nothing_added': '前に送った内容から増えるものがありません',
            'rows_missing': '前に送った標本が足りません'}
# A refusal of the completed parts: the Web dropped them, so the next try starts afresh.
# (A full quota keeps them: after freeing space only the last part goes again.)
_DROPPED = ('restart', 'invalid', 'replace', 'conflict', 'gone', 'too_large', V2_REFUSED)
REPLACE_SCHEMA = 'kiseki.replace/1'
ACCEPTS = ['recording_exists']
# Parts are held on the Web for 24 hours; start afresh well before.
PARTS_HOLD = 23 * 3600
# Every reviewed body (detail, excerpt, summary) starts with the per-run consent.
_MANUAL_CONSENT = b'{"consent":true,'
_OLD_NAME, _NEW_NAME = (f'"schema":"{name}"'.encode() for name in (SCHEMA, NAME))
_AUTOMATIC = b'{"operator":"automatic","consent":"standing",'


FEATURES = 'web.features'


def _features(folder):
    try:
        with open(Path(folder) / FEATURES, encoding='utf-8') as source:
            features = json.loads(source.read(4096))
    except (OSError, ValueError):
        return {}
    return features if isinstance(features, dict) else {}


# Recordings split at what the Web announces, but never into files smaller than this (3 to 4 minutes
# of 25 Hz GPS and G with OBD).
MIN_SPLIT_VALUES = 100_000


def replace_supported(folder):
    """Whether the Web last seen takes 詳細で送り直す (kiseki.replace/1). Unknown: no."""
    return _features(folder).get('replace') is True


def announced_values(folder):
    """The values the Web last seen takes in one recording (max_values), or None when not announced.

    At least MIN_SPLIT_VALUES: a wrongly small figure must not split a recording every few rows."""
    values = _features(folder).get('max_values')
    return max(values, MIN_SPLIT_VALUES) if type(values) is int and values > 0 else None


def announced_more(folder):
    """Whether the Web last seen takes more channels of the car with a run."""
    return _features(folder).get('more') is True


def tells_lost(folder):
    """Whether the Web last seen lets the owner mark this handheld as lost (dm_lost)."""
    return _features(folder).get('lost') is True


def announced_courses(folder):
    """Whether the Web last seen gives a handheld its owner's own courses (dm_own)."""
    return _features(folder).get('courses') is True


def _remember(path, features):
    """Owner-only, replaced whole; only when it changed. Card trouble only loses the hint."""
    try:
        with open(path, encoding='utf-8') as source:
            if json.loads(source.read(4096)) == features:
                return
    except (OSError, ValueError):
        pass
    temporary = path.with_name(f'.{path.name}-{secrets.token_hex(8)}')
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(json.dumps(features))
        os.replace(temporary, path)
    except OSError:
        with suppress(OSError):
            os.unlink(temporary)


@dataclass(frozen=True)
class Target:
    handle: str
    vehicle: str
    expires: datetime
    visibility: str = 'private'  # Who will see the runs sent from now on: the account's default on the Web.


def _require(ok):
    if not ok:
        raise WebError('Web の応答を確認できません', 'protocol')


def _future(value):
    stamp = datetime.fromisoformat(value)
    _require(stamp.tzinfo is not None and stamp > datetime.now(timezone.utc))
    return stamp


def _object(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _check(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError


def _error_body(response):
    """A small JSON error body, only to pick a local message (never shown)."""
    try:
        if response.headers.get_content_type() != 'application/json':
            return {}
        data = json.loads(response.read(8193)[:8192])
    except (OSError, HTTPException, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


_flow = local()


def set_flow(name):
    """Name the Web flow this thread works for (send, resend, bulk resend, auto-send, ...) in its log lines."""
    _flow.name = name


def describe(exc):
    """How a Web request ended, for app.log: the refusal's HTTP status and the Web's code, never server text."""
    if isinstance(exc, Exists):
        return f'exists {exc.id}'
    if isinstance(exc, InterruptedError):
        return 'cancelled'
    if isinstance(exc, WebError) and exc.status is not None:
        return f'refused HTTP {exc.status} {exc.code or "-"} ({exc.reason})'
    if isinstance(exc, WebError):
        return f'failed ({exc.reason})' if exc.reason else 'failed'
    return f'failed {type(exc).__name__}'


def _checked(outcome):
    """One app.log line per link check (activate), named by the flow that started it."""
    print(f'Web link check ({getattr(_flow, "name", None) or "web"}): {outcome}', flush=True)


_IDENTIFIER = re.compile('[a-z0-9_]{1,40}')


def _code(error, reason=None):
    """The Web's error code and its reason ('replace_mismatch/rows_missing') for the app log: only
    as the Web's fixed identifiers, never other server text."""
    if not (isinstance(error, str) and _IDENTIFIER.fullmatch(error)):
        return None
    return error + ('/' + reason if isinstance(reason, str) and _IDENTIFIER.fullmatch(reason) else '')


def _receipt(data, replace=None):
    keys = {'id', 'duplicate', 'visibility', 'pb_eligible'}
    _require(isinstance(data, dict) and data.keys() == (keys | {'replaced'} if replace else keys)
             and data['visibility'] in VISIBILITIES and data['pb_eligible'] is False
             and type(data['duplicate']) is bool and str(UUID(data['id'])) == data['id']
             and (replace is None or (data['replaced'] is True and data['id'] == replace)))
    return data


class Device:
    def __init__(self, automatic=False, features=None):
        # Automatic: unattended uploads under the owner's standing consent (sync_modes
        # "automatic"); never the passenger or stopped declaration of a person operating.
        self.automatic = automatic
        self.features = features  # Where to note what the Web offers (the history reads it).
        self.retry_at = 0  # 429: no request until then.
        self.busy_at = 0  # 503 busy: no upload until then; the link check, ghost and the rest go on.
        self._passenger = None
        self._zero_until = 0
        self.supports_summary = self.supports_ghost = self.supports_auto = False
        # glt.device-recording/2, kiseki.parts/1 and kiseki.replace/1, each as announced.
        self.supports_v2 = self.supports_parts = self.supports_replace = False
        self.max_request_bytes = self.max_decoded_bytes = self.max_values = None
        self.supports_codes = self.supports_visibility = False  # Links by the standard way; tells who sees a run.
        self.visibility = None  # The account's default as the last link check told it; None: a Web that does not say.
        self.v2_refused = False  # 403 v2_not_enabled: v1 only for the rest of the app run, whatever is announced.
        self.more = ()  # What it takes of the car beyond the gauges' values (dm_web_v2.BESIDE), and whether it refused that.
        self.more_refused = False
        self.names, self.names_refused = (SCHEMA, SCHEMA_V2), False  # What the Web calls v1 and v2 of a recording.
        self.supports_drive_ids = self.supports_lost = self.supports_courses = False
        self.files = None  # What it says of raw files: {'names', 'block', 'largest'}.
        self.on_lost = None  # on_lost(credential, wipe): the owner marked this handheld as lost on the Web.
        # Auth failures can arrive after navigation discarded the worker's result.
        self.ghost_invalidated = Event()
        self._context = None

    def update_speed(self, speed_kmh):
        # The UI supplies only fresh measurements. A stalled UI must not leave
        # an old zero available to the background thread during a long poll.
        self._zero_until = monotonic() + 0.5 if type(speed_kmh) in (int, float) and speed_kmh == 0 else 0

    def _check_operator(self):
        if self.automatic:
            return  # Nobody is operating: no passenger or stopped claim to check.
        _require(self._passenger is not None)
        if not self._passenger and monotonic() >= self._zero_until:
            raise WebError(LEGACY_REQUIRED, 'operator')

    def _marker(self):
        if self.automatic:
            return {'operator': 'automatic'}
        return {'operator': 'passenger'} if self._passenger else {'stopped': True}

    def _extras(self, replace, drive_id=None):
        """`accepts` and `replace` only for a Web that announced them; an older one rejects unknown keys."""
        accepts = list(ACCEPTS) if self.supports_replace else []
        if self.visibility is not None and replace is None:
            # Whom the screen named: the Web shows the run to them only while that is still the default.
            accepts.append('visibility:' + self.visibility)
        extras = {'accepts': accepts} if accepts else {}
        if drive_id is not None and self.supports_drive_ids:
            extras['drive_id'] = drive_id  # Which files were one drive (dm_sessions.drive_id).
        if replace is not None:
            _require(self.supports_replace and not self.automatic)
            extras['replace'] = replace
        return extras

    def _chunks(self, prefix, payload, skip, stop, sent=None):
        """sent(bytes): each block as it goes, for the screen's progress."""
        # Insert the transport marker without copying or reserializing the reviewed session.
        _check(stop)
        self._check_operator()
        yield prefix
        view = memoryview(payload)
        for start in range(skip, len(view), 32768):
            _check(stop)
            self._check_operator()
            block = view[start:start + 32768]
            yield block
            if sent is not None:
                sent(len(block))

    def _connection(self, timeout):
        if self._context is None:
            # PROTOCOL_TLS_CLIENT requires certificate + hostname verification. No keylog env hook.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs()
            self._context = context
        return HTTPSConnection(HOST, timeout=timeout, context=self._context)

    def _limited(self, response):
        value = response.headers.get('Retry-After', '')
        self.retry_at = monotonic() + (max(1, int(value)) if re.fullmatch('[0-9]{1,6}', value) else 60)
        return _Limited('通信制限中です')

    def _oauth(self, endpoint, fields, stop, deadline=None):
        """A form to /oauth/<endpoint>. _Refusal: the Web said no, with its code."""
        _check(stop)
        if stop is not None and monotonic() < self.retry_at:
            raise _Limited('通信制限中です')
        timeout = 10 if deadline is None else min(10, deadline - monotonic())
        if timeout <= 0:
            raise WebError('連携コードの期限が切れました')
        conn = self._connection(timeout)
        try:
            conn.connect()
            _check(stop)
            conn.request('POST', '/oauth/' + endpoint, urlencode({'client_id': CLIENT_ID, **fields}).encode(),
                         {'Content-Type': 'application/x-www-form-urlencoded', **_AGENT})
            conn.sock.settimeout(RENEW_TIMEOUT)
            response = conn.getresponse()
            if response.status == 429:
                raise self._limited(response)
            if response.status not in (200, 400, 401):
                raise WebError(f'接続できませんでした  HTTP {response.status}', 'server', status=response.status)
            if response.status == 200 and endpoint == 'revoke':
                return {}
            _require(response.headers.get_content_type() == 'application/json')
            payload = response.read(8193)
            _require(len(payload) <= 8192)
            if response.length:
                raise IncompleteRead(payload)
            data = json.loads(payload, object_pairs_hook=_object)
            _require(isinstance(data, dict))
            if response.status != 200:
                raise _Refusal(response.status, data)
            return data
        finally:
            conn.close()

    @staticmethod
    def _tokens(reply):
        """(access token, refresh token, seconds the first lasts) of a token reply."""
        _require(reply['token_type'] == 'Bearer' and isinstance(reply['scope'], str)
                 and set(SCOPES.split()) <= set(reply['scope'].split())
                 and _ACCESS.fullmatch(reply['access_token']) and _REFRESH.fullmatch(reply['refresh_token'])
                 and type(reply['expires_in']) is int and reply['expires_in'] > 0)
        return reply['access_token'], reply['refresh_token'], reply['expires_in']

    def _renew(self, credential, stop, stale=False):
        """The next pair of tokens, on the card before either is used. stale: the Web refused the access token."""
        with _RENEWING:
            if credential.follow() or not (stale or credential.due):
                return  # Renewed, or linked anew, by the other worker meanwhile.
            spent = credential.refresh
            if spent is None:
                raise WebError('連携が無効です。連携し直してください', 'auth')
            try:
                tokens = self._tokens(self._oauth('token', {'grant_type': 'refresh_token', 'refresh_token': spent}, stop))
            except _Refusal as exc:
                _checked(f'renewal refused HTTP {exc.status} {_code(exc.code) or "-"}')
                if exc.code != 'invalid_grant':
                    # An older Web put back, or this way of linking switched off: the tokens are still good.
                    raise WebError('Web がこの連携に対応していません。Web の更新をお待ちください', 'server',
                                   status=exc.status, code=_code(exc.code)) from None
                self.ghost_invalidated.set()
                if exc.description == 'device_lost':
                    self._lost(credential, exc.wipe)
                credential.save(None)
                if exc.description == 'vehicle_changed':
                    raise WebError('車両が変更されました。Web で再連携してください', 'vehicle') from None
                raise WebError('連携が無効です。連携し直してください', 'auth') from None
            try:
                kept = credential.keep(*tokens)
            except OSError:
                # Not used, so that the card's refresh token is taken again.
                raise WebError('連携情報を保存できません') from None
            _checked('renewed')
            if not kept:
                self._give_back(tokens[1])  # Erased while the Web replied.
                raise WebError('連携が無効です。連携し直してください', 'auth')

    def _lost(self, credential, wipe):
        """The Web answers this link with the owner's word that the handheld is lost (over TLS, for this token alone)."""
        _checked('marked as lost' + (', to be wiped' if wipe else ''))
        if self.on_lost is not None:
            self.on_lost(credential, wipe)
        self.ghost_invalidated.set()
        credential.save(None)
        raise WebError(LOST, 'lost', status=401, code='device_lost')

    def _give_back(self, refresh):
        """End a link on the Web (RFC 7009), if it can be reached. Whether it was."""
        try:
            self._oauth('revoke', {'token': refresh}, None)
        except (_Refusal, WebError, OSError, HTTPException, ValueError, RecursionError):
            return False
        return True

    def unlink(self, refresh):
        """端末からの解除, after the card has forgotten the link."""
        ended = self._give_back(refresh)
        _checked('ended by the owner' if ended else 'could not be ended on the Web')
        return ended

    def _request(self, endpoint, stop, body=None, *, credential=None, deadline=None, sent=None):
        renewable = getattr(credential, 'refresh', None) is not None
        if renewable and credential.due:
            self._renew(credential, stop)
        try:
            return self._exchange(endpoint, stop, body, credential=credential, deadline=deadline, sent=sent,
                                  renewable=renewable)
        except _Stale:
            self._renew(credential, stop, stale=True)
        return self._exchange(endpoint, stop, body, credential=credential, deadline=deadline, sent=sent)

    def _exchange(self, endpoint, stop, body=None, *, credential=None, deadline=None, sent=None, renewable=False):
        _check(stop)
        if stop is not None and monotonic() < self.retry_at:
            raise _Limited('通信制限中です')
        if stop is not None and _uploads(endpoint) and monotonic() < self.busy_at:
            raise _Busy
        headers = {'Content-Type': 'application/json', **_AGENT}
        if credential is not None:
            _require(credential.token and (_SECRET.fullmatch(credential.token) or _ACCESS.fullmatch(credential.token)))
            headers['Authorization'] = 'Bearer ' + credential.token
        protected = body is not None and endpoint != 'cancel'
        if protected:
            self._check_operator()
            marker = self._marker()
            if isinstance(body, _Block):
                headers |= {'Content-Type': 'application/gzip', 'Content-Length': str(len(body))}
                body = self._chunks(b'', body, 0, stop, sent)
            elif isinstance(body, dict):
                body = body | marker
            elif isinstance(body, _Gzip):
                data = body.build(marker)
                _require(len(data) <= self.max_request_bytes)
                headers['Content-Encoding'] = 'gzip'
                headers['Content-Length'] = str(len(data))
                body = self._chunks(b'', data, 0, stop, sent)
            else:
                body, extras = body
                extras = json.dumps(extras, separators=(',', ':')).encode()[1:-1] + b',' if extras else b''
                if self.automatic:
                    # Standing consent replaces the per-run consent; the rest is sent as reviewed.
                    _require(body.startswith(_MANUAL_CONSENT))
                    prefix, skip = _AUTOMATIC + extras, len(_MANUAL_CONSENT)
                else:
                    prefix, skip = json.dumps(marker, separators=(',', ':')).encode()[:-1] + b',' + extras, 1
                length = len(prefix) + len(body) - skip
                _require(length <= 8 * 1024**2)
                headers['Content-Length'] = str(length)
                body = self._chunks(prefix, body, skip, stop, sent)
        if isinstance(body, dict):
            body = json.dumps(body, allow_nan=False).encode()
        timeout = 10 if deadline is None else min(10, deadline - monotonic())
        if timeout <= 0:
            raise WebError('連携コードの期限が切れました')
        conn = self._connection(timeout)
        status, error = None, {}  # A refusal's, for the app log.
        try:
            conn.connect()
            _check(stop)
            if deadline is not None and monotonic() >= deadline:
                raise WebError('連携コードの期限が切れました')
            if protected:
                self._check_operator()
            if _uploads(endpoint):
                conn.sock.settimeout(SEND_TIMEOUT)
            conn.request('GET' if body is None else 'POST', '/api/device/' + endpoint, body, headers)
            if _uploads(endpoint):
                conn.sock.settimeout(UPLOAD_TIMEOUT)  # Only the reply: the Web registers a large run.
            response = conn.getresponse()
            status = response.status
            if status == 429:
                raise self._limited(response)
            if status == 503 and _uploads(endpoint) and (error := _error_body(response)).get('error') == 'busy':
                value = response.headers.get('Retry-After', '')
                wait = max(1, int(value)) if re.fullmatch('[0-9]{1,6}', value) else 60
                self.busy_at = monotonic() + min(wait, 300)  # At most five minutes.
                raise _Busy
            if status == 401 and credential is not None:
                code = (error := _error_body(response)).get('error')
                if renewable and code not in ('vehicle_changed', 'device_lost'):
                    raise _Stale
                if code == 'device_lost':
                    self._lost(credential, error.get('wipe') is True)
                self.ghost_invalidated.set()
                credential.save(None)
                if code == 'vehicle_changed':
                    raise WebError('車両が変更されました。Web で再連携してください', 'vehicle')
                raise WebError('連携が無効です。連携し直してください' if self.supports_codes else
                               '連携が無効です。Web で解除後に再連携', 'auth')
            if status == 403:
                code = (error := _error_body(response)).get('error')
                if code == V2_REFUSED and endpoint.startswith('attachments'):
                    self.files = None  # Not for this owner; his runs go as before.
                elif code == V2_REFUSED:
                    self.v2_refused = True
                    self.supports_v2 = self.supports_parts = False
                raise WebError(*_FORBIDDEN.get(code, ('権限がありません', 'forbidden')))
            if status not in (200, 400) and not (status == 202 and endpoint != 'sessions' and _uploads(endpoint)):
                if status == 409 and endpoint == 'code':
                    raise WebError('Web の「連携の一覧」で旧連携を解除してください', 'conflict')
                error = _error_body(response)  # Logged for any status; acted on only for these.
                data = error if status in (404, 409, 413) else {}
                code = data.get('error')
                if status == 409 and code == 'recording_exists':
                    _require(data.get('replace') == 'available' and isinstance(data.get('id'), str)
                             and str(UUID(data['id'])) == data['id'])
                    raise Exists(data['id'])
                if status == 409 and code == 'replace_mismatch':
                    raise WebError(MISMATCH.get(data.get('reason'), '前に送った記録と照合できません'), 'replace')
                if code in _REJECTED:
                    raise WebError(*_REJECTED[code])
                message, reason = {409: ('走行または車両が競合しています', 'conflict'),
                                   410: ('Web で削除された走行です。置き換えも再送もできません', 'gone'),
                                   413: ('送信サイズの上限を超えています', 'too_large')
                                   }.get(status, (f'接続できませんでした  HTTP {status}', 'server'))
                raise WebError(message, reason)
            _require(response.headers.get_content_type() == 'application/json')
            largest = COURSES_LARGEST if endpoint == 'courses' else 8192
            payload = response.read(largest + 1)
            _require(len(payload) <= largest)
            if response.length:
                raise IncompleteRead(payload)
            data = json.loads(payload, object_pairs_hook=_object)
            _require(isinstance(data, dict))
            if status == 400:
                error, reason = data, data.get('error')
                if endpoint == 'token' and reason in ('authorization_pending', 'slow_down'):
                    return data
                if reason == 'access_denied':
                    raise WebError('Web で拒否または取り消されました', 'auth')
                if reason == 'expired_token':
                    raise WebError('連携コードの期限が切れました')
                if reason in ('upload_digest_mismatch', 'attachment_digest_mismatch'):
                    raise WebError('分割送信をやり直します', 'restart')
                raise WebError('申請または記録が無効です', 'invalid')
            _require('error' not in data)
            return data
        except WebError as exc:
            if status not in (None, 200, 202) and exc.status is None:
                exc.status, exc.code = status, _code(error.get('error'), error.get('reason'))
            raise
        finally:
            conn.close()

    def _ghosts(self):
        """Which ghost this app reads: the Web keeps it with the link. An older one rejects unknown keys."""
        return {'accepts': [GHOST_SCHEMA]} if self.supports_ghost else {}

    def _activate(self, credential, stop, deadline=None):
        body = self._ghosts()
        if self.supports_visibility:
            body = {'accepts': [*body.get('accepts', []), 'visibility']}
        try:
            result = self._request('activate', stop, body, credential=credential, deadline=deadline)
            handle, vehicle = result['handle'], result['vehicle_id']
            _require(result['scope'] == _SCOPE and isinstance(handle, str) and 0 < len(handle) <= 26
                     and handle.isprintable() and handle.strip() == handle and str(UUID(vehicle)) == vehicle)
            visibility = result.get('visibility') if self.supports_visibility else None
            _require(visibility is None or visibility in VISIBILITIES)
            target = Target(handle, vehicle, _future(result['expires_at']), visibility or 'private')
        except Exception as exc:
            _checked(describe(exc))
            raise
        _checked('ok')
        self.visibility = visibility
        if getattr(credential, 'refresh', None) is not None:
            with suppress(OSError):
                credential.extend(target)  # Each renewal moves the end of the link on.
        return target

    def probe(self, stop):
        """Negotiate the operator declaration and optional schemas for this connection."""
        self._passenger = None
        self.supports_summary = self.supports_ghost = self.supports_auto = False
        self.supports_v2 = self.supports_parts = self.supports_replace = False
        self.supports_codes = self.supports_visibility = self.supports_drive_ids = self.supports_lost = False
        self.supports_courses = False
        self.visibility = self.files = None
        self.more = ()
        self.max_request_bytes = self.max_decoded_bytes = self.max_values = None
        caps = self._request('capabilities', stop)
        _require(type(caps['version']) is int and caps['version'] == 1 and caps['preview'] is False
                 and caps['visibility'] == 'private' and caps['sync'] == 'manual' and caps['scope'] == _SCOPE
                 and isinstance(caps['schemas'], list) and SCHEMA in caps['schemas'])
        self.names = tuple(new if new in caps['schemas'] and not self.names_refused else old
                           for old, new in ((SCHEMA, NAME), (SCHEMA_V2, NAME_V2)))
        passenger = caps.get('passenger', False)
        _require(type(passenger) is bool)
        self._passenger = passenger
        self.supports_summary = caps.get('summary_schema') == SUMMARY_SCHEMA
        # `ghost_schema` alone is a Web before kiseki.ghost/2, whose curve this app cannot use.
        ghosts = caps.get('ghost_schemas')
        self.supports_ghost = isinstance(ghosts, list) and GHOST_SCHEMA in ghosts
        ways, seen_by = caps.get('authorization'), caps.get('visibilities')
        self.supports_codes = isinstance(ways, list) and 'rfc8628' in ways
        self.supports_visibility = isinstance(seen_by, list) and set(VISIBILITIES) <= set(map(str, seen_by))
        modes = caps.get('sync_modes')
        self.supports_auto = isinstance(modes, list) and 'automatic' in modes
        self.supports_replace = caps.get('replace_schema') == REPLACE_SCHEMA
        limit, decoded, encodings = caps.get('max_request_bytes'), caps.get('max_decoded_bytes'), caps.get('encodings')
        if (not self.v2_refused and SCHEMA_V2 in caps['schemas'] and isinstance(encodings, list)
                and 'gzip' in encodings and type(limit) is int and 64 * 1024 <= limit
                and type(decoded) is int and decoded >= limit):
            self.supports_v2 = True
            self.max_request_bytes, self.max_decoded_bytes = limit, decoded
            self.supports_parts = caps.get('parts_schema') == PARTS_SCHEMA
            values = caps.get('max_values')
            self.max_values = values if type(values) is int and values > 0 else None
            more = caps.get('more_channels')
            more = more.get('obd') if isinstance(more, dict) else None
            if not self.more_refused:
                # With `raw_pids` it keeps channels that its own table does not have, too.
                nameless = caps.get('raw_pids') is True
                more = UNITS if nameless else more if isinstance(more, list) else ()
                self.more = (*(name for name in UNITS if name in more), *((RAW_PIDS,) if nameless else ()),
                             *((CAR,) if caps.get('car_schema') == CAR else ()))
            self.files = self._raw_files(caps.get('attachments'))
        self.supports_drive_ids = caps.get('drive_ids') is True
        self.supports_lost = caps.get('lost_devices') is True
        self.supports_courses = caps.get('own_courses_schema') == COURSES_SCHEMA
        if self.features is not None:
            _remember(Path(self.features), {'replace': self.supports_replace, 'v2': self.supports_v2,
                                            'max_values': self.max_values, 'more': bool(self.more),
                                            'files': self.files is not None, 'lost': self.supports_lost,
                                            'courses': self.supports_courses})

    @staticmethod
    def _raw_files(said):
        """What the Web says of kiseki.attachments/1, or None where it is not as this app knows it."""
        if not isinstance(said, dict) or said.get('schema') != FILES_SCHEMA:
            return None
        names, block, largest = said.get('names'), said.get('block_bytes'), said.get('max_file_bytes')
        if not (isinstance(names, list) and type(block) is int and 65536 <= block <= 16 * 1024**2
                and type(largest) is int and largest > 0):
            return None
        return {'names': [name for name in names if isinstance(name, str)], 'block': block, 'largest': largest}

    def refuse_more(self):
        """It would not take a run with the channels it had announced: none for the rest of the app run."""
        self.more, self.more_refused = (), True

    def refuse_names(self):
        """It would not take a run under the new name of its format, perhaps because an older Web was put back since it listed
        that: the old names for the rest of the app run. Whether that changes anything."""
        before, self.names, self.names_refused = self.names, (SCHEMA, SCHEMA_V2), True
        return before != self.names

    def declare_files(self, credential, session_id, drive_id, files, stop):
        """[(upload or None once it holds the file, blocks, those it holds)] for `files` [(name, size, sha256)], in order."""
        body = {'consent': 'standing' if self.automatic else True, 'session_id': session_id,
                'files': [{'name': name, 'size': size, 'sha256': digest} for name, size, digest in files]}
        if drive_id is not None and self.supports_drive_ids:
            body['drive_id'] = drive_id
        reply = self._request('attachments', stop, body, credential=credential)
        _require(isinstance(reply.get('files'), list) and len(reply['files']) == len(files))
        found = []
        for (name, size, _), entry in zip(files, reply['files']):
            _require(isinstance(entry, dict) and entry.get('name') == name and type(entry.get('complete')) is bool)
            count = max(1, -(-size // self.files['block']))
            if entry['complete']:
                found.append((None, count, set()))
                continue
            _require(isinstance(entry.get('upload'), str) and _UUID.fullmatch(entry['upload'])
                     and entry.get('blocks') == count)
            found.append((entry['upload'], count, self._held(entry, count)))
        return found

    @staticmethod
    def _held(reply, count):
        received = reply.get('received')
        _require(isinstance(received, list) and all(type(i) is int and 0 <= i < count for i in received))
        return set(received)

    def send_block(self, credential, upload, index, count, member, stop):
        """One block of a raw file. (complete, the blocks it holds)."""
        reply = self._request(f'attachments/{upload}/{index}', stop, _Block(member), credential=credential)
        _require(type(reply.get('complete')) is bool)
        return reply['complete'], self._held(reply, count)

    def report_wiped(self, credential, runs):
        """The owner's order was carried out: the token of the ended link still says whose it was."""
        self._request('lost', None, {'wiped': True, 'runs': runs}, credential=credential)

    def check_automatic(self, credential, target, stop):
        """Before enabling auto-send: the active link is unchanged and the Web allows it."""
        self.automatic = True
        try:
            current = self._activate(credential, stop)
        finally:
            self.automatic = False
        if self._moved(credential, current, target) or current.visibility != target.visibility:
            _checked('moved (link)')
            raise WebError('連携先または期限を再確認してください', 'link')

    def link(self, credential, stop, show_code):
        self.probe(stop)
        if not self.supports_ghost or not credential.token:
            self.ghost_invalidated.set()
        if credential.token:
            return self._activate(credential, stop)
        if self.supports_codes:
            return self._link_by_code(credential, stop, show_code)
        deadline = monotonic() + 300
        challenge = self._request('code', stop, {'installation_key': credential.key, 'name': 'KISEKI',
                                                  'model': 'RG40XX H', 'scope': _SCOPE})
        _require(_SECRET.fullmatch(challenge['device_code']))
        proof = {'device_code': challenge['device_code'], 'installation_key': credential.key}
        active = False
        try:
            _check(stop)
            _require(challenge['verification_uri'] == URI and type(challenge['expires_in']) is int
                     and challenge['expires_in'] == 300 and type(challenge['interval']) is int
                     and challenge['interval'] >= 5 and re.fullmatch('[A-HJ-KM-NP-Z2-9]{4}-[A-HJ-KM-NP-Z2-9]{4}',
                                                                    challenge['user_code']))
            show_code(challenge['user_code'], deadline)
            interval = challenge['interval']
            while monotonic() < deadline:
                if stop.wait(min(interval, deadline - monotonic())):
                    raise InterruptedError
                if monotonic() >= deadline:
                    break
                try:
                    if not credential.token:
                        reply = self._request('token', stop, proof, deadline=deadline)
                        _check(stop)
                        if 'error' in reply:
                            _require(type(reply['interval']) is int and reply['interval'] >= 5)
                            interval = max(reply['interval'], interval + (5 if reply['error'] == 'slow_down' else 0))
                            continue
                        _require(reply['scope'] == _SCOPE and reply['token_type'] == 'Bearer'
                                 and _SECRET.fullmatch(reply['access_token']))
                        remaining = (_future(reply['activate_before']) - datetime.now(timezone.utc)).total_seconds()
                        deadline = min(deadline, monotonic() + remaining)
                        # Crash-safe handoff: even if the activation reply is lost, the same
                        # bearer is durable and activate is idempotent. No proof is persisted.
                        try:
                            credential.save(reply['access_token'])
                        except OSError:
                            raise WebError('連携情報を保存できません') from None
                    target = self._activate(credential, stop, deadline)
                    active = True
                    return target
                except _Limited:
                    interval = max(interval, self.retry_at - monotonic())
                except ssl.SSLError:
                    raise
                except (OSError, IncompleteRead):
                    _check(stop)
                    interval *= 2
            raise WebError('連携コードの期限が切れました')
        finally:
            if not active:
                try:
                    cancelled = self._request('cancel', None, proof)
                    if cancelled.get('ok') is True and credential.token:
                        credential.save(None)
                except (WebError, OSError, HTTPException, ValueError, TypeError, RecursionError):
                    # It may already be active. Never delete a possibly confirmed bearer here.
                    pass

    def _link_by_code(self, credential, stop, show_code):
        """RFC 8628. show_code(code, deadline, address for the QR code); (None, when) while the Web limits new codes."""
        for left in reversed(range(CODE_TRIES)):
            began = monotonic()
            try:
                asked = self._oauth('device_authorization', {
                    'scope': SCOPES, 'device_name': 'KISEKI', 'device_model': 'RG40XX H',
                    'installation_key': credential.key}, stop)
                break
            except _Refusal as exc:
                raise WebError('Web が連携を受け付けません。Web の更新をお待ちください', 'server', status=exc.status,
                               code=_code(exc.code)) from None
            except _Limited:
                if not left:
                    raise WebError(CROWDED, 'limited') from None
                show_code(None, self.retry_at)
                if stop.wait(max(1, self.retry_at - monotonic())):
                    raise InterruptedError
        code, lasts, interval = asked['user_code'], asked['expires_in'], asked.get('interval', 5)
        _require(_SECRET.fullmatch(asked['device_code']) and _USER_CODE.fullmatch(code)
                 and asked['verification_uri'] == LINK_URI
                 and asked['verification_uri_complete'] == f'{LINK_URI}?user_code={code}'
                 and type(lasts) is int and 60 <= lasts <= 1800 and type(interval) is int and 1 <= interval <= 60)
        deadline = began + lasts
        show_code(code, deadline, asked['verification_uri_complete'])
        while True:
            if stop.wait(max(0, min(interval, deadline - monotonic()))):
                raise InterruptedError
            if monotonic() >= deadline:
                raise WebError('連携コードの期限が切れました')
            try:
                tokens = self._tokens(self._oauth('token', {'grant_type': _DEVICE_CODE,
                                                            'device_code': asked['device_code']}, stop, deadline))
                break
            except _Refusal as exc:
                if exc.code in ('authorization_pending', 'slow_down'):
                    interval = max(exc.interval, interval + (5 if exc.code == 'slow_down' else 0))
                    continue
                if exc.code == 'access_denied':
                    raise WebError('Web で許可されませんでした', 'auth') from None
                raise WebError('連携コードの期限が切れました' if exc.code == 'expired_token' else
                               '申請または記録が無効です', 'invalid') from None
            except _Limited:
                interval = max(interval, self.retry_at - monotonic())
            except ssl.SSLError:
                raise
            except (OSError, IncompleteRead):
                _check(stop)
                interval *= 2  # The reply may have been lost: the Web gives the tokens again until they are used.
        # On the card before they are used: from here on the link stands, whatever becomes of the replies.
        try:
            kept = credential.keep(*tokens, new=True)
        except OSError:
            self._give_back(tokens[1])
            raise WebError('連携情報を保存できません') from None
        while True:
            if stop.is_set() or not kept:
                self._give_back(credential.refresh or tokens[1])
                credential.save(None)
                raise InterruptedError
            try:
                return self._activate(credential, stop)
            except ssl.SSLError:
                raise
            except (_Limited, OSError, IncompleteRead):
                if monotonic() + interval >= deadline and not stop.is_set():
                    raise
                stop.wait(max(interval, self.retry_at - monotonic()))

    @staticmethod
    def _moved(credential, current, target):
        """Another account or vehicle than was confirmed. The end of a link that is renewed moves on by itself."""
        return ((current.handle, current.vehicle) != (target.handle, target.vehicle)
                or getattr(credential, 'refresh', None) is None and current.expires != target.expires)

    def recheck(self, credential, target, stop):
        """The link still points at the confirmed account and vehicle (activate), and the runs go to the people named."""
        return self._recheck(credential, target, stop)

    def _recheck(self, credential, target, stop):
        current = None if target.expires <= datetime.now(timezone.utc) else self._activate(credential, stop)
        if current is not None and not self._moved(credential, current, target):
            if not self.automatic and current.visibility != target.visibility:
                _checked('visibility changed')
                raise WebError(VISIBILITY_CHANGED, 'visibility')  # Automatic: against the standing consent (dm_web_auto).
            return current
        self.ghost_invalidated.set()
        reason = 'expired' if current is None else 'vehicle' if current.vehicle != target.vehicle else 'link'
        _checked('expired' if current is None else f'moved ({reason})')
        raise WebError('連携先または期限を再確認してください', reason)

    def fetch_ghost(self, credential, target, stop):
        """Return an untrusted slot for Ghost.stage on the UI thread, never a live target."""
        if not self.supports_ghost:
            raise WebError(GHOST_REQUIRED)
        target = self._recheck(credential, target, stop)
        result = self._request('ghost', stop, self._ghosts(), credential=credential)
        _check(stop)
        _require(result.keys() == {'ghost'})
        slot = result['ghost']
        if slot is not None:
            _require(isinstance(slot, dict) and type(slot.get('valid_until')) is int
                     and slot['valid_until'] <= target.expires.timestamp())
        return slot

    def fetch_courses(self, credential, state, stop):
        """The owner's own courses for this handheld (OwnCourses.take), or that they are still those of `state`."""
        return self._request('courses', stop, {'state': state}, credential=credential)

    def _consent(self, consent):
        if (consent != 'standing') if self.automatic else (consent is not True):
            raise WebError('連携と送信の同意を再確認してください')

    def send(self, credential, target, body, stop, *, consent, recheck=True, replace=None, drive_id=None, sent=None):
        """A reviewed v1 or summary body. recheck=False only for a caller that has just called recheck() itself.

        replace: the Web's ID of this run, received earlier, to replace (manual only).
        """
        self._consent(consent)
        if recheck:
            self._recheck(credential, target, stop)
        named = body.replace(_OLD_NAME, _NEW_NAME, 1) if self.names[0] == NAME else body
        try:
            receipt = self._request('sessions', stop, (named, self._extras(replace, drive_id)), credential=credential,
                                    sent=sent)
        except WebError as exc:
            if exc.reason != 'invalid' or named == body or not self.refuse_names():
                raise
            return self.send(credential, target, body, stop, consent=consent, recheck=False, replace=replace,
                             drive_id=drive_id, sent=sent)
        except InterruptedError:
            raise  # Cancelled by the caller, not a lost receipt.
        except (OSError, HTTPException, ValueError, RecursionError) as exc:
            raise _unconfirmed(exc) from None
        return _receipt(receipt, replace)

    def upload(self, credential, target, prepared, stop, *, consent, recheck=True, replace=None, drive_id=None,
               resume=None, sent=None):
        """A prepared glt.device-recording/2 run (dm_web_v2.Prepared) in one request or in parts.

        resume: where the parts sent so far are kept (load/save/clear), so a failure or a restart
        sends only the rest. Without kiseki.parts/1 a run too large for one request is not sent.
        sent(bytes): each block of the body as it goes.
        """
        self._consent(consent)
        _require(self.supports_v2)
        if recheck:
            self._recheck(credential, target, stop)
        fields = {'consent': consent, 'session_id': prepared.session_id} | self._extras(replace, drive_id)
        try:
            if prepared.parts:
                if not self.supports_parts:
                    raise WebError('送信サイズの上限を超えています', 'too_large')
                receipt = self._parts(credential, prepared, stop, fields, resume, sent)
            else:
                receipt = self._request('sessions', stop, _Gzip(lambda marker: prepared.body(0, marker | fields)),
                                        credential=credential, sent=sent)
        except InterruptedError:
            raise
        except (OSError, HTTPException, ValueError, RecursionError) as exc:
            raise _unconfirmed(exc) from None
        return _receipt(receipt, replace)

    def _parts(self, credential, prepared, stop, fields, resume, sent):
        same = {'count': prepared.count, 'sha256': prepared.sha256, 'automatic': self.automatic,
                'replace': fields.get('replace'), 'drive_id': fields.get('drive_id')}
        state = resume.load() if resume is not None else None
        restarted = False
        while True:
            if (not isinstance(state, dict) or any(state.get(k) != v for k, v in same.items())
                    or not isinstance(state.get('created'), int) or time() - state['created'] > PARTS_HOLD):
                state = same | {'upload_id': str(uuid4()), 'received': [], 'created': int(time())}
                if resume is not None:
                    resume.save(state)
            try:
                return self._send_parts(credential, prepared, stop, fields, state, resume, sent)
            except WebError as exc:
                if exc.reason in _DROPPED and resume is not None:
                    resume.clear()  # The Web dropped these parts (or they never matched).
                if exc.reason != 'restart' or restarted:
                    raise
                restarted, state = True, None

    def _send_parts(self, credential, prepared, stop, fields, state, resume, sent):
        count = prepared.count
        part_fields = {'upload_id': state['upload_id'], 'count': count, 'sha256': prepared.sha256}
        for _ in range(3):
            # Everything the Web confirmed is skipped; if it holds them all, the last one asks again.
            missing = [i for i in range(count) if i not in state['received']] or [count - 1]
            for index in missing:
                while True:
                    try:
                        reply = self._request('sessions/parts', stop, _Gzip(
                            lambda marker, i=index: prepared.body(i, marker | fields | part_fields | {'index': i})),
                            credential=credential, sent=sent)
                        break
                    except (_Limited, _Busy) as exc:
                        # 30 uploads a minute, or the Web busy registering another upload: wait as asked
                        # (Retry-After), then go on with this part.
                        until = self.busy_at if isinstance(exc, _Busy) else self.retry_at
                        if stop.wait(max(1, until - monotonic())):
                            raise InterruptedError from None
                if 'complete' not in reply:
                    if resume is not None:
                        resume.clear()
                    return reply
                received = reply['received']
                _require(reply.keys() == {'upload_id', 'received', 'complete'} and reply['complete'] is False
                         and reply['upload_id'] == state['upload_id'] and isinstance(received, list)
                         and all(type(i) is int and 0 <= i < count for i in received) and index in received)
                state['received'] = sorted(set(received))
                if resume is not None:
                    resume.save(state)
        raise WebError('受領は未確認です。Web の履歴を確認', 'unconfirmed')
