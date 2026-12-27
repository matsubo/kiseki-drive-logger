# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Prepare or verify reviewed wheels offline. Never install, run or authorize them."""

import argparse
import base64
import csv
from email.parser import BytesParser
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

from ._recording_db import RecordingError, _directory_lock
from .backup import _exists, _file, _new, _payload, _private, _publish


_TARGETS = {'developer': {'glt-telemetry'}, 'rocknix': {'glt-telemetry', 'pygame-ce', 'dbus-fast'}}
_ROOTS = {'glt-telemetry': 'glt', 'pygame-ce': 'pygame', 'dbus-fast': 'dbus_fast'}
_WHEEL = re.compile(r'(glt_telemetry|pygame_ce|dbus_fast)-(\d+\.\d+\.\d+(?:\.dev\d+)?)-([a-z0-9_.-]+)\.whl')
_PIN = re.compile('[0-9a-f]{64}')
_MANIFEST = 'manifest.json'
_LIMIT = 128 * 1024 * 1024
# pygame-ce 2.5.6 ships generated HTML/JS and two logo ZIPs. Pin the entire
# sorted, LF-separated path inventory instead of admitting arbitrary archives.
_PYGAME_DOCS = '118c2a2f5e6341da370381446dab33a78dc3d8b564e865941ea0fa5323cbb492'
_PYGAME_ASSETS = {
    'pygame/examples/README.rst', 'pygame/examples/data/house_lo.opus', 'pygame/examples/data/house_lo.wv',
    'pygame/examples/data/magenta.lbm', 'pygame/examples/data/purple.qoi', 'pygame/examples/data/tomato.xcf',
    'pygame/tests/fixtures/fonts/PyGameMono.sfd',
}
# Do not derive the allowlist from a checkout or an untrusted wheel.
_GLT = {module + '.py' for module in """
__init__ __main__ _demo _device _drive _pair_drive _position_export _receiver_bluez _receiver_ipc _receiver_storage _receiver_wire
_recording_db _timing advice analysis backup bench bundle circuit coach comparison core dashboard display_idle
export goals history intake intake_formats intake_report intake_store ipc lap_session legacy library
measurement receivers recording replay sensors settings simulate station street touge transfer ui ui_model ui_sdl workbench
""".split()} | set("""
_report.html _dashboard.html _live.html _intake.html _garage.js _track.js _touge.js _history.js
_courses.js _workbench.js _session.js
""".split())


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _tags(tag, pure):
    if pure:
        _check(tag == 'py3-none-any', 'GLT must be pure Python')
        return {tag}
    prefix = 'cp314-cp314-'
    platforms = tag.removeprefix(prefix).split('.')
    _check(tag.startswith(prefix) and len(platforms) == len(set(platforms)) and
           all(re.fullmatch(r'manylinux(?:2014|_2_[1-9][0-9])_aarch64', p) for p in platforms),
           'expected CPython 3.14 manylinux aarch64')
    return {prefix + p for p in platforms}


def _one(message, key):
    fields = message.get_all(key, [])
    _check(len(fields) == 1 and isinstance(fields[0], str), 'missing or ambiguous wheel metadata')
    return fields[0]


def _metadata(archive, info, name, version, tags):
    def parse(file):
        _check(archive.getinfo(file).file_size <= 1024 * 1024, 'metadata too large')
        message = BytesParser().parsebytes(archive.read(file), headersonly=True)
        _check(not message.defects, 'invalid headers')
        return message

    meta = parse(info + '/METADATA')
    wheel = parse(info + '/WHEEL')
    pure = name == 'glt-telemetry'
    _check(_one(meta, 'Name').lower().replace('_', '-') == name and _one(meta, 'Version') == version
           and _one(meta, 'Metadata-Version') in ('2.1', '2.2', '2.3', '2.4', '2.5')
           and _one(wheel, 'Wheel-Version') == '1.0'
           and _one(wheel, 'Root-Is-Purelib') == str(pure).lower()
           and sorted(wheel.get_all('Tag', [])) == sorted(tags), 'filename and metadata disagree')
    python = _one(meta, 'Requires-Python')
    minimum = re.fullmatch(r'>=3\.(\d{1,2})(?:\.0)?(?:,\s*<4(?:\.0)?)?', python)
    _check(minimum and int(minimum[1]) <= (11 if pure else 14), 'unsupported Python requirement')
    # This is deliberately not a dependency resolver. Only the reviewed no-extras
    # profile is supported. Unknown markers and new active dependencies fail shut.
    _check('Requires' not in meta and 'Requires-External' not in meta, 'unexpected dependency')
    for requirement in meta.get_all('Requires-Dist', []):
        _, _, marker = str(requirement).partition(';')
        optional = re.fullmatch(r'''extra\s*==\s*['"][a-zA-Z0-9_.-]+['"]''', marker.strip())
        older = re.fullmatch(r'''python_version\s*<\s*['"]3\.(\d{1,2})['"]''', marker.strip())
        _check(optional or (older and int(older[1]) <= (11 if pure else 14)), 'unreviewed dependency')
    return python


def _allowed(path, info, root):
    directory, _, relative = path.partition('/')
    if directory == info:
        return (relative in ('METADATA', 'WHEEL', 'RECORD', 'top_level.txt', 'LICENSE', 'LICENSE.txt',
                             'entry_points.txt', 'sboms/auditwheel.cdx.json')
                or re.fullmatch(r'licenses/(?:[a-zA-Z0-9_-]+/)*(?:LICENSE|COPYING|NOTICE)[\w.-]*', relative))
    if root == 'glt':
        return directory == root and relative in _GLT
    if root == 'pygame' and path in _PYGAME_ASSETS:
        return True
    if directory == info.removesuffix('.dist-info') + '.data':
        return root == 'pygame' and relative.startswith('headers/') and relative.endswith('.h')
    if directory not in (root, info.split('-')[0] + '.libs'):
        return False
    return re.search(r'\.(?:so(?:\.\d+)*|py|pyi|pyx|pxd|typed|h|c|txt|ttf|otf|bdf|png|jpe?g|bmp|gif|ico|'
                     r'webp|svg|tga|wav|ogg|mp3|mid|flac|mod|xm|xpm|fnt|pal|xbm|pcx|tif|pnm|pbm|ppm|pgm)$', relative, re.I)


def _members(archive, info, root):
    entries = archive.infolist()
    _check(len(entries) <= 8192 and sum(e.file_size for e in entries) <= 2 * _LIMIT, 'wheel too large')
    files, dirs, seen, docs = {}, set(), set(), []
    for entry in entries:
        path = entry.filename.removesuffix('/')
        parts = path.split('/')
        kind = stat.S_IFMT(entry.external_attr >> 16)
        _check(entry.filename == entry.orig_filename and path.casefold() not in seen and
               all(re.fullmatch(r'[A-Za-z0-9_][a-zA-Z0-9_.+ -]*', p) and not p.endswith(('.', ' ')) for p in parts)
               and kind in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG)
               and entry.compress_type in (ZIP_DEFLATED, ZIP_STORED) and not entry.flag_bits & 1,
               'unsafe or duplicate wheel member')
        seen.add(path.casefold())
        if entry.is_dir():
            _check(entry.file_size == 0, 'unexpected directory payload')
            continue
        if root == 'pygame' and path.startswith('pygame/docs/generated/'):
            docs.append(path)
        else:
            _check(_allowed(path, info, root), 'unexpected wheel member')
        files[path] = entry
        dirs.update('/'.join(parts[:i]).casefold() for i in range(1, len(parts)))
    if docs:
        index = '\n'.join(sorted(docs)).encode('ascii')
        _check(hashlib.sha256(index).hexdigest() == _PYGAME_DOCS, 'unexpected pygame documentation inventory')
    if root == 'glt':
        _check('glt/__main__.py' in files, 'missing GLT entry point')
    _check(not any(path.casefold() in dirs for path in files) and
           {root + '/__init__.py', info + '/METADATA', info + '/WHEEL', info + '/RECORD'} <= files.keys(),
           'wheel incomplete or colliding')
    return files


def _records(archive, files, info, root):
    record = info + '/RECORD'
    _check(files[record].file_size <= 4 * 1024 * 1024, 'RECORD too large')
    rows = csv.reader(io.StringIO(archive.read(record).decode('utf-8')), strict=True)
    native = False
    for path, expected, size in rows:
        entry = files.pop(path, None)
        _check(entry is not None, 'unknown or duplicate RECORD entry')
        if path == record:
            _check(not expected and not size, 'invalid RECORD self-reference')
            continue
        with archive.open(entry) as member:
            header = member.read(64)
            shared = re.search(r'\.so(?:\.\d+)*$', path)
            if shared or header.startswith(b'\x7fELF'):
                _check(root != 'glt' and shared and len(header) == 64 and header[:7] == b'\x7fELF\x02\x01\x01'
                       and header[16:20] == b'\x03\x00\xb7\x00', 'expected AArch64 ELF shared library')
                if '.cpython-' in path:
                    _check(path.endswith('.cpython-314-aarch64-linux-gnu.so'), 'extension ABI mismatch')
                    native |= path.startswith(root + '/')
            digest = hashlib.sha256(header)
            while chunk := member.read(256 * 1024):
                digest.update(chunk)
        encoded = base64.urlsafe_b64encode(digest.digest()).decode().rstrip('=')
        _check(size == str(entry.file_size) and expected == 'sha256=' + encoded, 'RECORD mismatch')
    _check(not files and (root == 'glt' or native), 'incomplete RECORD or absent native extension')


def _inspect(path, pin):
    match = _WHEEL.fullmatch(path.name)
    _check(match and _PIN.fullmatch(pin), 'invalid wheel name or SHA-256')
    distribution, version, tag = match.groups()
    name = distribution.replace('_', '-')
    info = f'{distribution}-{version}.dist-info'
    tags = _tags(tag, name == 'glt-telemetry')
    before = _file(path)
    _check(0 < before[4] <= _LIMIT and _payload(path)['sha256'] == pin, 'wheel hash or size mismatch')
    with ZipFile(path) as archive:
        files = _members(archive, info, _ROOTS[name])
        python = _metadata(archive, info, name, version, tags)
        _records(archive, files, info, _ROOTS[name])
    _check(_file(path) == before, 'wheel changed')
    return dict(name=name, version=version, filename=path.name, tag=tag, requires_python=python,
                sha256=pin, size_bytes=before[4])


def _manifest(target, rows, dbus_version):
    versions = {row['name']: row['version'] for row in rows}
    _check(len(rows) == len(versions) and versions.keys() == _TARGETS[target], 'incorrect wheel set')
    if target == 'rocknix':
        _check(versions['pygame-ce'] == '2.5.6' and versions['dbus-fast'] == dbus_version
               and '.dev' not in dbus_version and int(dbus_version.split('.')[0]) >= 5,
               'reviewed native versions required')
    else:
        _check(dbus_version is None, 'no native wheels for developer rehearsal')
    doc = dict(schema='glt.offline-release/1', target=target, wheels=sorted(rows, key=lambda row: row['name']))
    return (json.dumps(doc, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')


def _summary(target, digest):
    return dict(target=target, manifest_sha256=digest, decision='HOLD',
                pending=['approval', 'measurements', 'target_runtime', 'free_space', 'backup_restore', 'rollback'])


def verify(bundle: Path, target: str, sha256: str):
    """Trust the supplied manifest pin, not any hash asserted by a directory."""
    bundle = bundle.absolute()
    _check(target in _TARGETS and _PIN.fullmatch(sha256), 'invalid target or pin')
    _private(bundle)
    with _directory_lock(bundle, writable=False):
        manifest = bundle / _MANIFEST
        before = _file(manifest)
        _check(before[4] <= 8192, 'manifest too large')
        with manifest.open('rb') as stream:
            raw = stream.read(8193)
        _check(hashlib.sha256(raw).hexdigest() == sha256, 'manifest pin mismatch')
        doc = json.loads(raw.decode())
        _check(doc['target'] == target and len(doc['wheels']) == len(_TARGETS[target]), 'wrong target')
        pins = {row['filename']: row['sha256'] for row in doc['wheels']}
        names = set(os.listdir(bundle))
        _check(names == pins.keys() | {_MANIFEST} and all(_WHEEL.fullmatch(n) for n in pins), 'unexpected contents')
        stamps = {name: _file(bundle / name) for name in pins}
        stamps[_MANIFEST] = before
        rows = [_inspect(bundle / name, pin) for name, pin in pins.items()]
        dbus = next((row['version'] for row in rows if row['name'] == 'dbus-fast'), None)
        _check(_manifest(target, rows, dbus) == raw and names == set(os.listdir(bundle))
               and all(_file(bundle / name) == stamp for name, stamp in stamps.items()), 'manifest mismatch')
    return _summary(target, sha256)


def build(output: Path, target: str, wheels, *, dbus_version=None):
    """Publish only explicitly reviewed wheel bytes and a canonical manifest."""
    output = output.absolute()
    _check(target in _TARGETS and len(wheels) == len(_TARGETS[target]), 'incorrect wheel count')
    _check(re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,63}', output.name), 'unsafe destination name')
    _private(output.parent)
    with _directory_lock(output.parent, writable=True) as (fd, _):
        _check(not _exists(fd, output.name), 'destination exists')
        with TemporaryDirectory(dir=output.parent, prefix='.glt-stage-') as tmp:
            folder = Path(tmp) / output.name
            folder.mkdir(mode=0o700)
            rows = []
            for source, pin in wheels:
                path = Path(source).absolute()
                _check(_WHEEL.fullmatch(path.name) and path.resolve(strict=True) == path, 'unsafe wheel path')
                _check(not (folder / path.name).exists(), 'duplicate filename')
                row = _inspect(path, pin)
                _check(_payload(path, folder / path.name)['sha256'] == pin, 'source changed')
                rows.append(row)
            raw = _manifest(target, rows, dbus_version)
            with _new(folder / _MANIFEST) as stream:
                stream.write(raw)
            digest = hashlib.sha256(raw).hexdigest()
            result = verify(folder, target, digest)
            with _directory_lock(folder, writable=True) as (prepared, _):
                os.fsync(prepared)
            _publish(Path(tmp), fd, output.name)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest='action', required=True)
    create = actions.add_parser('build', allow_abbrev=False)
    create.add_argument('--output', type=Path, required=True)
    create.add_argument('--wheel', nargs=2, action='append', required=True, metavar=('PATH', 'SHA256'))
    create.add_argument('--dbus-version')
    check = actions.add_parser('verify', allow_abbrev=False)
    check.add_argument('--bundle', type=Path, required=True)
    check.add_argument('--sha256', required=True)
    for action in (create, check):
        action.add_argument('--target', choices=_TARGETS, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'build':
            result = build(args.output, args.target, args.wheel, dbus_version=args.dbus_version)
        else:
            result = verify(args.bundle, args.target, args.sha256)
    except (OSError, RecordingError, ValueError, KeyError, TypeError, RecursionError, BadZipFile, csv.Error,
            zlib.error, NotImplementedError, EOFError):
        parser.error('bundle rejected: check private paths, reviewed hashes, target, dependencies and wheel contents')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
