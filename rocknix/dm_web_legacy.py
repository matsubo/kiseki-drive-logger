# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Migration from 0.5.0: the Web credential encrypted under the generated 20-input code.

Read-only. The only place the old OpenSSL AES-256-GCM vault and the separate auto-send key
(web.autosend) are understood. Nothing here writes the old formats.
"""
import ctypes as c
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from dm_web_api import Target
from dm_web_credential import NAME, Credential


MAGIC = b'KISEKI-WEB-1'
_SECRET = re.compile(rb'[a-zA-Z0-9_-]{43}')
AUTO_FORMATS = ('summary', 'detail', 'position', 'full')
_AUTO_KEYS = {'v', 'format', 'handle', 'vehicle', 'expires', 'token'}
CODE_LENGTH = 20  # Indexes into U D L R A X Y R1.


def _gcm(key, nonce, data, tag=None):
    """OpenSSL EVP's default 12-byte GCM IV and full 16-byte authentication tag."""
    lib = c.CDLL('/opt/homebrew/opt/openssl@3/lib/libcrypto.3.dylib' if sys.platform == 'darwin'
                 else 'libcrypto.so.3')
    ptr, integer = c.c_void_p, c.c_int
    lib.EVP_CIPHER_CTX_new.restype = lib.EVP_aes_256_gcm.restype = ptr
    lib.EVP_CIPHER_CTX_free.argtypes = [ptr]
    lib.EVP_CIPHER_CTX_free.restype = None
    lib.EVP_CipherInit_ex.argtypes = [ptr, ptr, ptr, ptr, ptr, integer]
    lib.EVP_CipherUpdate.argtypes = [ptr, ptr, c.POINTER(integer), ptr, integer]
    lib.EVP_CipherFinal_ex.argtypes = [ptr, ptr, c.POINTER(integer)]
    lib.EVP_CIPHER_CTX_ctrl.argtypes = [ptr, integer, integer, ptr]
    ctx = lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise OSError('EVP context unavailable')

    def check(ok):
        if ok != 1:
            raise ValueError('Vault authentication failed')

    try:
        out = c.create_string_buffer(len(data) + 16)
        n, last = integer(), integer()
        check(lib.EVP_CipherInit_ex(ctx, lib.EVP_aes_256_gcm(), None, key, nonce, int(tag is None)))
        check(lib.EVP_CipherUpdate(ctx, out, c.byref(n), data, len(data)))
        if tag is not None:
            check(lib.EVP_CIPHER_CTX_ctrl(ctx, 0x11, 16, tag))  # EVP_CTRL_GCM_SET_TAG
        check(lib.EVP_CipherFinal_ex(ctx, c.byref(out, n.value), c.byref(last)))
        result = out.raw[:n.value + last.value]
        if tag is not None:
            return result
        mac = c.create_string_buffer(16)
        check(lib.EVP_CIPHER_CTX_ctrl(ctx, 0x10, 16, mac))  # EVP_CTRL_GCM_GET_TAG
        return result + mac.raw
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


def pending(folder: Path):
    """True while a 0.5.0 encrypted credential waits for its code."""
    try:
        fd = os.open(folder / NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    with os.fdopen(fd, 'rb') as stream:
        return stream.read(len(MAGIC)) == MAGIC


def _open(path, code):
    """(installation key, bearer or None). ValueError for a wrong code or an unreadable file."""
    if len(code) != CODE_LENGTH or max(code) > 7:
        raise ValueError('Invalid combination')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('Invalid vault')
        record = stream.read(256)
    body = record[len(MAGIC):]
    if not record.startswith(MAGIC) or len(body) not in (16 + 12 + 43 + 16, 16 + 12 + 86 + 16):
        raise ValueError('Invalid vault')
    derived = hashlib.scrypt(code, salt=MAGIC + b':kiseki.teraren.com:' + body[:16],
                             n=65536, r=8, p=2, dklen=32, maxmem=96 * 1024**2)
    raw = _gcm(derived, body[16:28], body[28:-16], body[-16:])
    if not _SECRET.fullmatch(raw[:43]) or (raw[43:] and not _SECRET.fullmatch(raw[43:])):
        raise ValueError('Invalid vault')
    return raw[:43].decode(), raw[43:].decode() or None


class AutoKey:
    """The 0.5.0 send-only copy of the bearer. Auto-send keeps using it until migration."""

    NAME = 'web.autosend'

    def __init__(self, folder: Path):
        self.path = folder / self.NAME
        self.token = self.handle = self.vehicle = self.expires = self.format = None

    def __repr__(self):
        return f'AutoKey({self.format})'

    def load(self):
        """True for a well-formed, owner-only key. Anything else is unusable, never repaired."""
        self.token = None
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return False
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid()
                    or info.st_nlink != 1):
                return False
            raw = stream.read(1025)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.keys() != _AUTO_KEYS or data['v'] != 1:
                return False
            token, handle, vehicle = data['token'], data['handle'], data['vehicle']
            expires = datetime.fromisoformat(data['expires'])
        except (ValueError, TypeError, RecursionError):
            return False
        if (len(raw) > 1024 or data['format'] not in AUTO_FORMATS or not isinstance(token, str)
                or not _SECRET.fullmatch(token.encode()) or not isinstance(handle, str)
                or not 0 < len(handle) <= 26 or not isinstance(vehicle, str) or expires.tzinfo is None):
            return False
        self.handle, self.vehicle, self.expires, self.format = handle, vehicle, expires, data['format']
        self.token = token
        return True

    def save(self, token):
        """Device API hook: a 401 drops the bearer."""
        if token is not None:
            raise ValueError('An auto-send key cannot be replaced')
        self.delete()

    def delete(self):
        self.token = None
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def migrate(folder: Path, code: bytes):
    """Decrypt the 0.5.0 credential once and store it plainly. ValueError leaves everything as it was.

    The plain file replaces the vault atomically, only after it is durably written. The link
    target comes from the auto-send key when there is one (it holds the confirmed account,
    vehicle and expiry); otherwise the next 連携先の確認 fills it in.
    Returns (credential, the auto-send format that key was enabled for, or 'off' without one).
    """
    key, token = _open(folder / NAME, code)
    auto = AutoKey(folder)
    credential = Credential(folder)
    credential.key, credential.token = key, token
    consented = 'off'
    if token and auto.load() and auto.token == token:
        credential.target = Target(auto.handle, auto.vehicle, auto.expires)
        consented = auto.format
    credential.store()
    auto.delete()
    return credential, consented


def forget_autosend(folder: Path):
    """After migration (or with no 0.5.0 vault left) the separate auto-send key has no use."""
    if not pending(folder):
        AutoKey(folder).delete()
