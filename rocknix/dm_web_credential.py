# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""KISEKI Web credential: one plain, owner-only file on TF1 (since 0.6.0, no encryption).

The drive logs on the cards are not encrypted either, and the bearer can only upload to the
owner's private history and fetch their ghost slot and, if they allow it, their own courses.
The remedy for a lost handheld is
解除 in 連携の一覧 of the Web. The file is protected by its permissions (0600, owner only).
Manual sends, ghost receive and auto-send all use it. Never print, log or draw its contents.

`v` 2 is a link of the older way: one bearer until the link ends. `v` 3 is one of the standard way (RFC 8628): `token` is
the access token, `refresh` works once and brings the next pair, `renew` is when to use it. An app before that reads a
`v` 3 file as not linked.
"""
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
from threading import Lock
from time import time

from dm_web_api import Target


NAME, ACCOUNT = 'web.grant', 'web.account'
_SECRET = re.compile('[a-zA-Z0-9_-]{43}')
_TOKEN, _REFRESH = re.compile('kat_[a-zA-Z0-9_-]{43}'), re.compile('krt_[a-zA-Z0-9_-]{43}')
_FIELDS = {'v', 'key', 'token', 'handle', 'vehicle', 'expires'}
_RENEWED = _FIELDS | {'refresh', 'renew'}
RENEW_EARLY = 120  # Seconds before the access token ends.
_WRITE = Lock()  # The Web panel and the auto-send worker share the file.


def sync_folder(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_private(path, body, stop=None):
    """Owner-only (0600) atomic replace: a temp file, fsync, rename, directory fsync."""
    folder = path.parent
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = folder / f'.{path.name}-{secrets.token_hex(8)}'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out:
            os.fchmod(fd, 0o600)  # Independent of the process umask.
            out.write(body)
            out.flush()
            os.fsync(fd)
        if stop is not None and stop.is_set():
            raise InterruptedError  # Cancelled before it took effect.
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    sync_folder(folder)


def _account(handle):
    return hashlib.sha256(b'KISEKI-ACCOUNT-1:' + handle.encode()).hexdigest().encode()


def another_account(folder, handle):
    """Whether the handheld was last linked to somebody else than `handle` (as far as is known)."""
    return read_private(folder / ACCOUNT) not in (None, _account(handle))


def note_account(folder, handle, new=True):
    """Whose handheld it is: only a hash, which stays when the link is erased. not new: unless it is noted already."""
    before = read_private(folder / ACCOUNT)
    if before is None or new and before != _account(handle):
        with suppress(OSError):
            write_private(folder / ACCOUNT, _account(handle))


def clean_temp(folder):
    """At start, before any writer: remove web.grant temp files an interrupted write left (owner-only)."""
    pattern = re.compile(re.escape(f'.{NAME}-') + '[0-9a-f]{16}')
    try:
        names = [name for name in os.listdir(folder) if pattern.fullmatch(name)]
    except OSError:
        return
    for name in names:
        path = folder / name
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600:
                path.unlink()
        except OSError:
            continue


def read_private(path, limit=1024, strict=False):
    """Bytes of an owner-only regular file (at most `limit`), or None if missing, unsafe or larger.

    strict: an error that says nothing about the file (EMFILE, EIO...) is raised, not None.
    """
    for _ in range(20):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as exc:
            if strict and exc.errno not in (errno.ENOENT, errno.ELOOP):  # Missing, or a symlink.
                raise
            return None
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if not info.st_nlink:
                continue  # Replaced by another worker since it was opened: the new one, or none if it was deleted.
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid()
                    or info.st_nlink != 1):
                return None
            raw = stream.read(limit + 1)
        return raw if len(raw) <= limit else None
    if strict:
        raise OSError(errno.EBUSY, 'replaced again and again')
    return None


def _read(path, strict=False):
    """The file's JSON object, or None for anything missing, unsafe or malformed."""
    raw = read_private(path, strict=strict)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or (data.get('v'), data.keys()) not in ((2, _FIELDS), (3, _RENEWED)):
        return None
    key, token, handle, vehicle, expires = (data[k] for k in ('key', 'token', 'handle', 'vehicle', 'expires'))
    if not isinstance(key, str) or not _SECRET.fullmatch(key):
        return None
    if data['v'] == 3:
        if not (isinstance(token, str) and _TOKEN.fullmatch(token) and isinstance(data['refresh'], str)
                and _REFRESH.fullmatch(data['refresh']) and type(data['renew']) is int):
            return None
    elif not (token is None or isinstance(token, str) and _SECRET.fullmatch(token)):
        return None
    if handle is None:
        if (vehicle, expires) != (None, None):
            return None
    else:
        try:
            stamp = datetime.fromisoformat(expires)
        except (TypeError, ValueError):
            return None
        if (not isinstance(handle, str) or not 0 < len(handle) <= 26 or not isinstance(vehicle, str)
                or stamp.tzinfo is None):
            return None
        data['expires'] = stamp
    return data


class Credential:
    """The installation key, the bearer and the confirmed link target. Each user loads its own copy."""

    def __init__(self, folder: Path):
        self.path = folder / NAME
        self.key = self.token = self.target = None
        self.refresh, self.renew_at = None, 0

    def __repr__(self):
        return 'Credential(linked)' if self.token else 'Credential()'

    def load(self, strict=False):
        """False when missing, unsafe or malformed. strict: other I/O errors raise (see read_private)."""
        data = _read(self.path, strict)
        if data is None:
            self.key = self.token = self.target = self.refresh = None
            return False
        self.key = data['key']
        self._hold(data)
        self.target = Target(data['handle'], data['vehicle'], data['expires']) if data['handle'] else None
        return True

    def _hold(self, data):
        self.token, self.refresh, self.renew_at = data['token'], data.get('refresh'), data.get('renew', 0)

    @property
    def due(self):
        """Whether the access token is about to end. By the wall clock: if that is wrong, the Web's 401 says it too."""
        return self.refresh is not None and time() >= self.renew_at

    def follow(self):
        """Take over the tokens another worker wrote meanwhile. Whether there were any; none are held after an erase."""
        data = _read(self.path)
        if data is None or data['key'] != self.key:
            self.token = self.refresh = None
            return False
        if data['token'] == self.token:
            return False
        self._hold(data)
        return self.token is not None

    def keep(self, token, refresh, lasts, new=False):
        """A pair of tokens from the Web, durable before either is used. new: of a new link, whose target is not known.

        False when this installation was erased meanwhile: nothing is written back."""
        with _WRITE:
            current = _read(self.path)
            if current is None or current['key'] != self.key:
                return False
            before = self.token, self.refresh, self.renew_at, self.target
            self.token, self.refresh, self.renew_at = token, refresh, int(time()) + max(lasts - RENEW_EARLY, lasts // 2)
            if new:
                self.target = None
            try:
                self._write()
            except BaseException:
                self.token, self.refresh, self.renew_at, self.target = before
                raise
        return True

    def extend(self, target):
        """When a renewed link now ends, for the warning before it does. Never writes tokens other than the file's."""
        with _WRITE:
            data = _read(self.path)
            if data is None or data.get('refresh') != self.refresh or data['handle'] is None:
                return
            if (data['handle'], data['vehicle']) != (target.handle, target.vehicle) or (
                    abs((target.expires - data['expires']).total_seconds()) < 86400):
                return  # Another account or vehicle is the panel's to confirm.
            self.target = replace(target, visibility='private')
            self._write()

    def create(self):
        """A new installation: a random key the Web pairs with, no bearer yet."""
        self.key, self.token, self.target = secrets.token_urlsafe(32), None, None
        self.refresh, self.renew_at = None, 0
        with _WRITE:
            self._write()

    def save(self, token, stop=None):
        """Device API hook. None drops the bearer, but only if the file still holds the one that failed."""
        with _WRITE:
            if token is None:
                current = _read(self.path)
                if current is None or current['token'] not in (None, self.token):
                    # Erased meanwhile (nothing to drop), or relinked meanwhile (keep the newer link).
                    self.token = self.target = self.refresh = None
                    return
            self.token, self.target, self.refresh = token, None, None
            self._write(stop)

    def store(self):
        """Write key, bearer and target as they are (migration)."""
        with _WRITE:
            self._write()

    def remember(self, target):
        """The account and vehicle the owner approved, for the auto-send worker's link check.

        Never brings back a link erased since this copy was loaded."""
        with _WRITE:
            self.target = target
            current = _read(self.path)
            if current is not None:
                if self.refresh is not None and current['key'] == self.key and current['token'] is not None:
                    self._hold(current)  # Renewed meanwhile: a spent refresh token must never come back.
                self._write()

    def delete(self):
        self.key = self.token = self.target = self.refresh = None
        with _WRITE:
            try:
                self.path.unlink()
            except FileNotFoundError:
                return
            sync_folder(self.path.parent)

    def _write(self, stop=None):
        target = self.target
        renewed = {} if self.refresh is None else {'refresh': self.refresh, 'renew': self.renew_at}
        write_private(self.path, json.dumps({
            'v': 3 if renewed else 2, 'key': self.key, 'token': self.token, **renewed, 'handle': target and target.handle,
            'vehicle': target and target.vehicle, 'expires': target and target.expires.isoformat()}).encode(), stop)
