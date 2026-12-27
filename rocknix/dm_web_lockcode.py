# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Optional KISEKI Web lock code (opt-in, default 未設定).

Only a salted scrypt hash is stored (web.lock, 0600). When set, it is asked for only before
a change that sends more, sends to someone new, or loses the link or recordings (see `riskier`). Never for other
changes toward safety, and never at all while unset.
"""
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets

from dm_web_credential import read_private, write_private


NAME = 'web.lock'
# Byte values of a code are indexes into these. 0.5.0 codes used the first eight.
CODE_KEYS = ('UP', 'DOWN', 'LEFT', 'RIGHT', 'A', 'X', 'Y', 'R1', 'L2', 'R2')
CODE_MIN, CODE_MAX = 6, 20
# Wrong codes in a row before entry pauses, and for how long (seconds).
TRIES, PAUSE = 5, 30
_HEX = re.compile('[0-9a-f]{64}')
# Auto-send formats by how much they send.
_MORE = {'off': 0, 'summary': 1, 'detail': 2, 'position': 3, 'full': 4}


def riskier(change, before, after):
    """True when a change sends more, sends somewhere new, or loses something. The only rule for asking the code.

    auto:    auto-send format, 'off' < 'summary' < 'detail' < 'position' < 'full'
    link:    after = a new pairing (a new 連携コード), which may attach the handheld to another
             account or vehicle, whether a link exists or was just erased. Confirming the
             current link (activate, before = linked) is not a change.
    exclude: one run's 自動送信しない flag; True -> False lets it leave the handheld.
    files:   the raw files of the runs go to the Web as well, or are deleted here afterwards.
    erase:   before = linked. Without the link the owner can no longer reach a lost handheld (dm_lost). A link that
             he ended on the Web is gone here too, and needs no code to be erased.
    Anything else (unpairing, receiving a ghost) is not.
    """
    if change == 'auto':
        return _MORE[after] > _MORE[before]
    if change == 'link':
        return bool(after)
    if change == 'exclude':
        return bool(before) and not after
    if change == 'files':
        return bool(after) and not before
    if change == 'erase':
        return bool(before)
    return False


def valid(code):
    return CODE_MIN <= len(code) <= CODE_MAX and max(code) < len(CODE_KEYS)


def weak(code):
    """Allowed, but easy to guess: warned on screen and accepted only with Y."""
    return len(code) < 10 or len(set(code)) <= 2


def _hash(code, salt):
    return hashlib.scrypt(code, salt=b'KISEKI-LOCK-1:' + salt, n=32768, r=8, p=1, dklen=32,
                          maxmem=64 * 1024**2)


class LockCode:
    def __init__(self, folder: Path):
        self.path = folder / NAME

    def _load(self):
        raw = read_private(self.path)
        try:
            data = json.loads(raw) if raw is not None else None
        except (ValueError, RecursionError):
            return None
        if (not isinstance(data, dict) or data.keys() != {'v', 'salt', 'hash'} or data['v'] != 1
                or not all(isinstance(data[k], str) and _HEX.fullmatch(data[k]) for k in ('salt', 'hash'))):
            return None
        return bytes.fromhex(data['salt']), bytes.fromhex(data['hash'])

    @property
    def set(self):
        return self._load() is not None

    def verify(self, code):
        stored = self._load()
        if stored is None or not valid(code):
            return False
        salt, digest = stored
        return hmac.compare_digest(_hash(code, salt), digest)

    def store(self, code):
        if not valid(code):
            raise ValueError('Invalid code')
        salt = secrets.token_bytes(32)
        write_private(self.path, json.dumps({'v': 1, 'salt': salt.hex(),
                                             'hash': _hash(code, salt).hex()}).encode())

    def clear(self):
        self.path.unlink(missing_ok=True)
