# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Deliberate local backup of a single concluded synthetic v2 session."""

import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from ._recording_db import RecordingError, _check_space, _directory_lock, _identity, storage_errors
from .library import _FOLDERS, _SUFFIX, _inventory, _locked, _rename_exclusive, _stamp, _summary, _survey
from .recording import _ID


_BUNDLE = '.glt-backup'
_PARTIAL = '.glt-partial-'
_MANIFEST = 'manifest.json'


def _require(condition, reason='mismatch'):
    if not condition:
        raise RecordingError(reason)


def _private(folder):
    identity = _identity(folder, directory=True)
    _require(stat.S_IMODE(folder.stat().st_mode) == 0o700)
    return identity


def _root(folder):
    for part in folder.parts:
        key = part.casefold()
        _require(key not in _FOLDERS.values() and not key.endswith(_BUNDLE) and not key.startswith(_PARTIAL))
    return _private(folder)


def _file(path):
    _identity(path)
    info = path.lstat()
    _require(stat.S_IMODE(info.st_mode) == 0o600)
    return _stamp(info)


@contextmanager
def _new(path):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        yield stream
        stream.flush()
        os.fsync(fd)


def _payload(source, copy_to=None):
    """Hash the same bytes that cross the file boundary. Never follow aliases."""
    before = _file(source)
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        _require(_stamp(os.fstat(stream.fileno())) == before, 'changed')
        if copy_to is None:
            digest = hashlib.file_digest(stream, 'sha256')
        else:
            digest = hashlib.sha256()
            buffer = memoryview(bytearray(min(before[4], 256 * 1024)))
            with _new(copy_to) as dest:
                while n := stream.readinto(buffer):
                    block = buffer[:n]
                    digest.update(block)
                    dest.write(block)
        _require(_file(source) == before, 'changed')
    return {'sha256': digest.hexdigest(), 'size_bytes': before[4]}


def _manifest(record):
    def encode(fields):
        return json.dumps(fields, sort_keys=True, separators=(',', ':')).encode('ascii')

    fields = {'schema': 'glt.local-backup/1', 'recording_schema': 2, **record}
    fields['manifest_sha256'] = hashlib.sha256(encode(fields)).hexdigest()
    return encode(fields) + b'\n'


def _bundle_stamp(folder, name):
    _private(folder)
    _require(set(os.listdir(folder)) == {name, _MANIFEST}, 'conflict')
    return _stamp(folder.stat()), _file(folder / name), _file(folder / _MANIFEST)


def _verified(folder, session_id):
    name = session_id + _SUFFIX
    with _directory_lock(folder, writable=False):
        before = _bundle_stamp(folder, name)
        # No path or command is taken from a manifest. Only the two canonical
        # representations of this exact payload are accepted, not arbitrary JSON.
        with (folder / _MANIFEST).open('rb') as src:
            stored = src.read(1024)
        payload = _payload(folder / name)
        for state in ('active', 'protected'):
            record = {'id': session_id, 'state': state, **payload}
            if stored == _manifest(record):
                break
        else:
            raise RecordingError('corrupt')
        _summary(folder / name, state)
        _require(before == _bundle_stamp(folder, name), 'changed')
        identity = _private(folder.parent), before
        token = hashlib.sha256(stored + repr(identity).encode('ascii')).hexdigest()
        return record, token, before


def _exists(fd, name):
    matches = [entry for entry in os.listdir(fd) if entry.casefold() == name.casefold()]
    _require(not matches or matches == [name], 'conflict')
    return bool(matches)


def _publish(stage, dest_fd, name):
    # fsync both the prepared data and the directories involved in the move.
    with _directory_lock(stage, writable=True) as (fd, _):
        _check_space(dest_fd)
        os.fsync(fd)
        _rename_exclusive(fd, dest_fd, name)
        os.fsync(dest_fd)
        os.fsync(fd)


def _save(root, session_id, token, backup, fd, identity):
    listing, generation = _survey(root, session_id)
    row, = listing['sessions']
    state = row['state']
    _require(row['token'] == token and state in ('active', 'protected'), 'stale')
    bundle = session_id + _BUNDLE
    name = session_id + _SUFFIX
    source = root / _FOLDERS[state] / name
    with _locked(root, writable=True) as handles:
        _require(_inventory(root, handles) == generation, 'changed')
        _private(source.parent)
        record = {'id': session_id, 'state': state}
        if _exists(fd, bundle):
            record.update(_payload(source))
            _require(record == _verified(backup / bundle, session_id)[0], 'conflict')
            _require(_inventory(root, handles) == generation and _private(backup) == identity, 'changed')
            return {'status': 'unchanged', **record}
        _check_space(fd)
        with TemporaryDirectory(prefix=_PARTIAL, dir=backup) as temp:
            folder = Path(temp) / bundle
            folder.mkdir(mode=0o700)
            record.update(_payload(source, folder / name))
            with _new(folder / _MANIFEST) as manifest:
                manifest.write(_manifest(record))
            with _directory_lock(folder, writable=True) as (prepared, _):
                os.fsync(prepared)
            _require(_verified(folder, session_id)[0] == record, 'corrupt')
            _require(_inventory(root, handles) == generation and _private(backup) == identity, 'changed')
            _require(not _exists(fd, bundle), 'conflict')
            _publish(Path(temp), fd, bundle)
        return {'status': 'saved', **record}


def _present(root, handles, name, state):
    expected = name.casefold()
    related = {expected + ext for ext in ('', '-wal', '-shm', '-journal')}
    found = []
    for location, item in _inventory(root, handles):
        if location == 'active' and item.casefold() in _FOLDERS.values() and item:
            _require(item in _FOLDERS.values() and item in (_FOLDERS[s] for s in handles), 'conflict')
        if item.casefold() in related:
            found.append((location, item))
    _require(not found or found == [(state, name)], 'conflict')
    return bool(found)


def _restore(root, root_identity, backup, identity, record, before):
    state, session_id = record['state'], record['id']
    folder = backup / (session_id + _BUNDLE)
    name = session_id + _SUFFIX
    dest = root / _FOLDERS[state]
    with _locked(root, writable=True) as handles, ExitStack() as stack:
        _require(_private(root) == root_identity, 'changed')
        if _present(root, handles, name, state):
            _private(dest)
            _require(_payload(dest / name)['sha256'] == record['sha256'], 'conflict')
            _require(_private(backup) == identity and before == _bundle_stamp(folder, name), 'changed')
            return {'status': 'unchanged', **record}
        _check_space(handles['active'])
        if state not in handles:
            os.mkdir(_FOLDERS[state], mode=0o700, dir_fd=handles['active'])
            os.fsync(handles['active'])
            handles[state], _ = stack.enter_context(_directory_lock(dest, writable=True))
        _private(dest)
        with TemporaryDirectory(prefix=_PARTIAL, dir=dest) as temp:
            stage = Path(temp)
            copied = _payload(folder / name, stage / name)
            _require(copied['sha256'] == record['sha256'] and _payload(stage / name) == copied, 'corrupt')
            _summary(stage / name, state)
            _require(_private(backup) == identity and before == _bundle_stamp(folder, name), 'changed')
            _require(not _present(root, handles, name, state), 'changed')
            _publish(stage, handles[state], name)
        return {'status': 'restored', **record}


def _run(action, session_id, token, backup, root):
    identity = _root(backup)
    if root is not None:
        root_identity = _root(root)
        _require(root_identity != identity and root not in backup.parents and backup not in root.parents)
    with _directory_lock(backup, writable=action == 'save') as (fd, current):
        _require(current == identity, 'changed')
        if action == 'save':
            return _save(root, session_id, token, backup, fd, identity)
        bundle = session_id + _BUNDLE
        _require(_exists(fd, bundle), 'missing')
        record, expected, before = _verified(backup / bundle, session_id)
        _require(_private(backup) == identity, 'changed')
        if action == 'verify':
            return {'status': 'verified', 'token': expected, **record}
        _require(token == expected, 'stale')
        return _restore(root, root_identity, backup, identity, record, before)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    parser.add_argument('action', choices=('save', 'verify', 'restore'))
    parser.add_argument('session_id')
    parser.add_argument('--backup', required=True, type=Path, help='existing private local backup directory')
    parser.add_argument('--root', type=Path, help='existing separate private demo library (save/restore)')
    parser.add_argument('--confirm', help='current library token for save, verify token for restore')
    try:
        args, extra = parser.parse_known_args(argv)
        verify = args.action == 'verify'
        if (extra or not _ID.fullmatch(args.session_id) or (args.root is None) != verify
                or (args.confirm is None) != verify):
            parser.error('specify an ID; --root and --confirm are required only for save and restore')
        with storage_errors():
            result = _run(args.action, args.session_id, args.confirm, args.backup.absolute(),
                          args.root.absolute() if args.root is not None else None)
    except RecordingError as exc:
        parser.error(f'{exc.reason}: check private directories, close sessions and reselect or verify')
    except (argparse.ArgumentError, ValueError, OSError):
        parser.error('invalid selection or unavailable session')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
