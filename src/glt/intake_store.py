# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One explicitly selected input and a private, cooperating local intake directory."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat

from ._recording_db import RecordingError, _directory_lock, _identity


MAX_BYTES = 32 * 1024 * 1024
_SCHEMA = (
    'CREATE TABLE artifact (owner TEXT NOT NULL, session TEXT NOT NULL, revision INTEGER NOT NULL, '
    'digest TEXT NOT NULL, seal BLOB NOT NULL, body BLOB NOT NULL, '
    'PRIMARY KEY(owner,session,revision), UNIQUE(owner,digest))'
)


class Conflict(ValueError):
    """A session or digest is already bound to different content or attribution."""


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def read_source(path: Path) -> bytes:
    path = path.absolute()
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or path.resolve(strict=True) != path
            or not 0 < before.st_size <= MAX_BYTES):
        raise ValueError('expected one regular file')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        expected = _stamp(before)
        if _stamp(os.fstat(stream.fileno())) != expected:
            raise ValueError('source changed')
        data = stream.read(before.st_size)
        if (len(data) != before.st_size or _stamp(os.fstat(stream.fileno())) != expected
                or _stamp(path.lstat()) != expected or path.resolve(strict=True) != path):
            raise ValueError('source changed')
        return data


@contextmanager
def _store(root, *, write):
    root = root.absolute()
    path = root / 'intake.db'
    try:
        with _directory_lock(root, writable=write) as (fd, directory):
            if (os.fstat(fd).st_mode & 0o077 or
                    any(os.path.lexists(str(path) + ext) for ext in ('-journal', '-wal', '-shm'))):
                raise ValueError('expected a private directory without sidecars')
            new = write and not os.path.lexists(path)
            if new:
                os.close(os.open(path.name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                                 0o600, dir_fd=fd))
            identity = _identity(path, writable=write)
            if path.lstat().st_mode & 0o077:
                raise ValueError('private file required')
            mode = 'rw' if write else 'ro&immutable=1'
            with closing(sqlite3.connect(f'{path.as_uri()}?mode={mode}', uri=True, timeout=0)) as db:
                db.execute('PRAGMA trusted_schema=OFF')
                db.execute('PRAGMA temp_store=MEMORY')
                if new:
                    db.execute(_SCHEMA)
                elif db.execute('SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL').fetchall() != [(_SCHEMA,)]:
                    raise ValueError('unrecognized intake store')
                with db:
                    yield db
                    if _identity(root, directory=True) != directory or _identity(path) != identity:
                        raise ValueError('store changed')
    except (RecordingError, sqlite3.Error) as exc:
        raise ValueError('private store unavailable') from exc


def _key(target):
    return target.owner_id, target.session_id, target.revision


def store(root, target, artifact):
    body = json.dumps(artifact, allow_nan=False, separators=(',', ':'), sort_keys=True).encode()
    seal = hashlib.sha256(body).digest()
    digest = artifact['source_sha256']
    with _store(root, write=True) as db:
        row = db.execute('SELECT seal,body FROM artifact WHERE owner=? AND '
                         '((session=? AND revision=?) OR digest=?)', (*_key(target), digest)).fetchone()
        if row is not None:
            if row != (seal, body):
                raise Conflict('different recording or attribution')
            return 'duplicate'
        db.execute('INSERT INTO artifact VALUES (?,?,?,?,?,?)', (*_key(target), digest, seal, body))
        return 'accepted'


def load(root, target):
    with _store(root, write=False) as db:
        row = db.execute('SELECT seal,body FROM artifact WHERE owner=? AND session=? AND revision=?',
                         _key(target)).fetchone()
    if not row or not isinstance(row[1], bytes) or hashlib.sha256(row[1]).digest() != row[0]:
        raise ValueError('private recording unavailable')
    return json.loads(row[1])
