# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One bounded request per local connection; clients never cache a former view."""

import json
import os
from pathlib import Path
import secrets
import socket
import stat
import struct
import sys
from time import monotonic


VERSION = 1
_LIMIT = 4096


class CoreError(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _peer(sock):
    if sys.platform == 'linux':
        _, uid, _ = struct.unpack('iII', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    elif sys.platform == 'darwin':
        # Darwin LOCAL_PEERCRED returns xucred { uint32_t version; uid_t uid; ... }.
        cred = sock.getsockopt(0, socket.LOCAL_PEERCRED, 128)
        if len(cred) < 8 or struct.unpack_from('I', cred)[0] != 0:
            raise CoreError('forbidden')
        uid = struct.unpack_from('I', cred, 4)[0]
    else:
        raise CoreError('forbidden')
    if uid != os.geteuid():
        raise CoreError('forbidden')


def _private(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700
            or info.st_uid != os.geteuid() or path.resolve(strict=True) != path or path == path.parent):
        raise CoreError('unavailable')
    return info.st_dev, info.st_ino


def _socket_id(path):
    info = path.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_nlink != 1):
        raise CoreError('unavailable')
    return info.st_dev, info.st_ino


def _encode(obj):
    return json.dumps(obj, allow_nan=False, separators=(',', ':')).encode() + b'\n'


def _fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise CoreError('invalid')
    return obj


def _decode(raw):
    if len(raw) > _LIMIT or not raw.endswith(b'\n') or raw.count(b'\n') != 1:
        raise CoreError('invalid')
    try:
        obj = json.loads(raw.decode('utf-8'), object_pairs_hook=_fields)
    except (ValueError, RecursionError) as exc:
        raise CoreError('invalid') from exc
    if not isinstance(obj, dict):
        raise CoreError('invalid')
    if type(obj.get('version')) is not int or obj['version'] != VERSION:
        raise CoreError('version')
    return obj


def _call(runtime, public, timeout, request, *, socket_name=None):
    if socket_name is None:
        socket_name = 'live.sock' if public else 'core.sock'
    elif socket_name != 'bench.sock' or public is not True or request.get('action') != 'status':
        raise CoreError('forbidden')
    path = Path(runtime).absolute()
    address = path / socket_name
    deadline = monotonic() + timeout
    try:
        _private(path)
        identity = _socket_id(address)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(timeout)
            sock.connect(str(address))
            _peer(sock)
            if identity != _socket_id(address):
                raise CoreError('unavailable')
            sock.sendall(_encode({'version': VERSION, **request}))
            raw = bytearray()
            while b'\n' not in raw:
                left = deadline - monotonic()
                if left <= 0:
                    raise CoreError('timeout')
                sock.settimeout(left)
                block = sock.recv(_LIMIT + 1 - len(raw))
                if not block:
                    raise CoreError('unavailable')
                raw.extend(block)
                if len(raw) > _LIMIT:
                    raise CoreError('invalid')
    except TimeoutError as exc:
        raise CoreError('timeout') from exc
    except OSError as exc:
        raise CoreError('unavailable') from exc
    response = _decode(raw)
    if 'error' in response:
        raise CoreError(response['error'])
    return response


def status(runtime, *, public=False, timeout=0.5, after=None):
    """Return the latest snapshot. With after=seq, wait if still on that tick."""
    request = {'action': 'status'}
    if after is not None:
        request['after'] = after
    return _call(runtime, public, timeout, request)


def control(runtime, action, revision, *, request_id=None, confirm=False, gps_hz=None, timeout=0.5):
    """Use the revision seen by the operator. Reuse the ID only for an identical retry."""
    request = {'action': action, 'revision': revision, 'confirm': confirm,
               'request_id': secrets.token_hex(16) if request_id is None else request_id}
    if gps_hz is not None:
        request['gps_hz'] = gps_hz
    return _call(runtime, False, timeout, request)
