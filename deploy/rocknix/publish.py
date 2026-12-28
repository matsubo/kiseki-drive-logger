# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Make a release: check its ZIP, sign its description, write the files that release.py offers.

    P="uv run --no-project --python 3.14.11 python -B deploy/rocknix/publish.py"
    $P keys FOLDER                  once: both signing keys
    $P check app.zip                the look for secrets and personal data

Refused: one line on standard error, and it ends with 1.
"""
import argparse
import ast
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from urllib.request import Request, urlopen

from deploy import HERE, build
import dm_device
from dm_release import Package, named_runtime, require, sha256
import dm_update
from dm_version import serial


ROOT = HERE.parents[1]
TARGETS, VERSION = 'deploy/rocknix/targets.json', 'rocknix/dm_version.py'
SECRETS = ('kiseki-linux-release.pem', 'kiseki-linux-spare.pem')
PUBLIC = ('update-1.pem', 'update-2.pem')
MIN_VERSION = '0.9.0'  # The oldest app that can take what is published now.
# Public places, reviewed as such: circuits, passes, and the speed cameras of OpenStreetMap and of our own list.
PLACES = ('rocknix/courses.json', 'rocknix/passes.json', 'rocknix/cameras.json', 'rocknix/cameras-own.json',
          'rocknix/cameras-removed.json')
# Public like any OAuth client ID: the app's own at KISEKI Web (dm_web_api). Then the services of Bluetooth itself, and
# those of the RaceBox (Nordic UART).
PUBLIC_IDS = re.compile(rb'f0b6d3a2-5c1e-4c58-9a57-2d7c1f6a8e31|0000[0-9a-f]{4}-0000-1000-8000-00805f9b34fb|'
                        rb'6e40000[1-3]-b5a3-f393-e0a9-e50e24dcca9e', re.IGNORECASE)
# What no archive may hold, by name. A finding is told by its file and this name, never by its text.
PRIVATE = {
    'private key': rb'-----BEGIN [A-Z ]*PRIVATE KEY-----',
    'token': rb'\b(?:kat|krt)_[A-Za-z0-9_-]{43}\b|\bgh[pousr]_[A-Za-z0-9]{36}\b|\bsk-ant-[A-Za-z0-9_-]{20}',
    'folder of a person': rb'/(?:Users|home)/[A-Za-z0-9_.-]+',
    'mail address': rb'\b[\w.+-]+@[\w-]+\.(?:[\w-]+\.)*[a-z]{2,}\b',
    'network address': rb'\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))'
                       rb'(?:\.\d{1,3}){2}\b',
    'Bluetooth address': rb'\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b',
    'account or run ID': rb'\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b|\bDriver-[0-9A-Za-z]{4,}\b',
    'position': rb'\b(?:2[4-9]|3\d|4[0-5])\.\d{4,}\D{1,12}1(?:2[2-9]|[34]\d|5[0-3])\.\d{4,}',
    'car': rb'\b[A-Z]{2}\d{2}[A-Z]-\d{6}\b|\b(?=[A-HJ-NPR-Z0-9]*\d)(?=[A-HJ-NPR-Z0-9]*[A-Z])[A-HJ-NPR-Z0-9]{11}\d{6}\b',
}


def openssl():
    found = shutil.which('openssl', path='/opt/homebrew/opt/openssl@3/bin:/usr/bin')
    require(found, 'OpenSSL 3 is needed')
    return found


def make_keys(folder, public=ROOT / 'rocknix'):
    """Both private keys, for their owner only, and their public halves for the app. Shows none of them."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not any((folder / name).exists() for name in SECRETS), 'There are keys already: nothing written')
    before = os.umask(0o077)
    try:
        for name in SECRETS:
            subprocess.run([openssl(), 'genpkey', '-algorithm', 'ed25519', '-out', folder / name], check=True)
    finally:
        os.umask(before)
    for name, half in zip(SECRETS, PUBLIC):
        subprocess.run([openssl(), 'pkey', '-in', folder / name, '-pubout', '-out', public / half], check=True)
    return [folder / name for name in SECRETS], [public / name for name in PUBLIC]


def private_data(files):
    """'<file>: <what>' for each private thing in {name: bytes}."""
    found = []
    for name, data in files.items():
        if name.endswith(('.ttf', '.png')):
            continue
        data = PUBLIC_IDS.sub(b'', data)
        found += [f'{name}: {what}' for what, pattern in PRIVATE.items()
                  if not (what == 'position' and name in PLACES) and re.search(pattern, data)]
    return found


def about_of(text):
    """VERSION and CHANGES of a dm_version.py, read and never run."""
    found = {node.targets[0].id: node.value for node in ast.parse(text).body
             if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
    version, changes = ast.literal_eval(found['VERSION']), ast.literal_eval(found['CHANGES'])
    require(changes[0][0] == version, f'CHANGES does not begin with {version}')
    return SimpleNamespace(version=version, changes=changes, serial=serial(version))


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name)
    temporary.write_bytes(data)
    temporary.replace(path)


def sources_in(package):
    """The archives with the source of what is under the LGPL in the runtime of a release (sources.json), checked as a list."""
    found = json.loads(package.read('sources.json')) if 'sources.json' in package.files else []
    for one in found:
        require(re.fullmatch(r'[0-9a-f]{64}\.tar\.(gz|bz2|xz)', one['file']) and re.fullmatch(r'[\w.-]+', one['as'])
                and type(one['size']) is int and 0 < one['size'] <= dm_update.LARGEST, 'sources.json names no such archive')
    return found


def bring(source, one):
    """The bytes of one of them: out of the checkout, from our own site once it is there (GitHub does not promise the same bytes
    for ever), or from where it was published first. OSError if it did not arrive: worth another try."""
    def right(data):
        return len(data) == one['size'] and hashlib.sha256(data).hexdigest() == one['file'][:64]

    if 'path' in one:
        require(re.fullmatch(r'[\w-][\w.-]*', one['path']), 'sources.json names no file beside it')
        data = (source / 'deploy/rocknix' / one['path']).read_bytes()
    else:
        require(one['url'].startswith('https://'), 'sources.json names no address with https')
        with contextlib.suppress(OSError):
            data = received(f'{dm_update.SITE}v1/files/{one["file"]}', one['size'])
            if right(data):
                return data
        data = received(one['url'], one['size'])
    require(right(data), f'{one["as"]} is not the pinned archive')
    return data


def received(url, size):
    with urlopen(Request(url, headers={'User-Agent': 'kiseki-linux'}), timeout=60) as answer:
        data = answer.read(size + 1)
    if len(data) < size:
        raise OSError(f'{url} was cut short')
    return data


def described(out, folder, data, key, keys):
    """v1/stable.json with its signature, checked as a handheld reads it, with the public `keys` (their contents)."""
    raw, plain, signature = (json.dumps(data, ensure_ascii=False, indent=1) + '\n').encode(), folder / 'plain', folder / 'signature'
    plain.write_bytes(raw)
    subprocess.run([openssl(), 'pkeyutl', '-sign', '-inkey', key, '-rawin', '-in', plain, '-out', signature], check=True)
    require(len(set(keys)) == len(PUBLIC), 'The release holds no two public keys: it could never be updated')
    checks = [folder / name for name in PUBLIC]
    for path, half in zip(checks, keys):
        path.write_bytes(half)
    dm_update.signed(folder, raw, signature.read_bytes(), checks)
    for target in data['targets']:
        dm_update.read_offer(raw, (target['os'], str(target['os_from']), target['device'], target['cpu']), data['serial'])
    put(out / 'v1/stable.json.sig', signature.read_bytes())
    put(out / 'v1/stable.json', raw)
    return ['v1/stable.json.sig', 'v1/stable.json']


def halves(package):
    """The public keys in a release, with which it checks the next one."""
    return [package.read('rocknix/' + name) for name in PUBLIC if 'rocknix/' + name in package.files]


def release(archive, source, runtime, key, out, last=None):
    """The files of a new release in the folder `out`: their names in the order of the upload, the signed description last.
    `source`: the tree that the ZIP is made of. `last`: what is described on the site now."""
    dm_device.OPENSSL = openssl()
    with tempfile.TemporaryDirectory() as folder, archive.open('rb') as stream:
        folder, package = Path(folder).resolve(), Package(stream)
        files, archives = {name: package.read(name) for name in package.files}, sources_in(package)
        found = private_data(files)
        require(not found, 'Private data in the archive: ' + '; '.join(found))
        about = about_of(files[VERSION].decode())
        require(not last or about.serial > last['serial'], f'{last and last["version"]} is published: the version has to be higher')
        parts, paths = {'app': {'name': package.name, 'url': f'files/{sha256(archive)}.zip'}}, {'app': archive}
        if 'runtime' in files:
            named = named_runtime(files['runtime'])[0]
            require(runtime and sha256(runtime) == named, f'This release runs on the runtime {named}: give its image')
            parts['runtime'], paths['runtime'] = {'url': f'files/{named}.squashfs'}, runtime
        order = []
        for one in archives:  # Before the image that needs them. Like all of v1/files they stay for good.
            order.append(f'v1/files/{one["file"]}')
            put(out / order[-1], bring(source, one))
        for kind, part in parts.items():
            part |= {'sha256': sha256(paths[kind]), 'size': paths[kind].stat().st_size}
            order.append('v1/' + part['url'])
            put(out / order[-1], paths[kind].read_bytes())
        change = about.changes[0]
        data = {'format': dm_update.FORMAT, 'serial': about.serial, 'version': about.version, 'date': change[1],
                'min_version': MIN_VERSION, 'notes': {'ja': change[2][:3], 'en': change[3][:3]},
                'targets': [{**target, 'parts': parts} for target in json.loads((source / TARGETS).read_text())]}
        return order + described(out, folder, data, key, halves(package))


def again(old, serial, package, key, out):
    """The release `package` that the description `old` names, offered under the number after `serial`."""
    dm_device.OPENSSL = openssl()
    require((serial + 1) % 100, 'No number is left before the next version')
    with tempfile.TemporaryDirectory() as folder:
        return described(out, Path(folder).resolve(), {**json.loads(old), 'serial': serial + 1}, key, halves(package))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('keys').add_argument('folder', type=Path)
    actions.add_parser('check').add_argument('archives', type=Path, nargs='+')
    args = parser.parse_args()
    try:
        if args.action == 'keys':
            secret, public = make_keys(args.folder.expanduser())
            print('Private, never to be copied into Git:', *secret, 'Public, to be committed:', *public, sep='\n  ')
        else:
            for path in args.archives:
                package = Package(path.open('rb'))
                found = private_data({name: package.read(name) for name in package.files})
                require(not found, f'{path.name}: ' + '; '.join(found))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f'Refused: {type(exc).__name__}: {exc}'.replace('\n', ' '))


if __name__ == '__main__':
    main()
