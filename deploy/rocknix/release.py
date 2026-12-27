# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offer the app and the pages to the site, as files of GitHub releases. Run by .github/workflows/release.yml (docs/release.md).

    release.py new                 the version of this checkout, if it is higher than the one that is offered
    release.py app ZIP IMAGE       a new version: the release vX.Y.Z with all of its files, then `live` names it
    release.py back VERSION        VERSION is offered again, under a higher number
    release.py pages ARCHIVE       new pages of the site (.tar.gz)
    release.py told FILE           writes the description that is offered, for the pages; nothing if there is none
    release.py shown               waits until the site shows what `live` names; needs no key

The site's own pull.py looks into the release `live` every two minutes. Environment: GH_REPO and GH_TOKEN for gh, GITHUB_SHA; for app, back and
pages also UPDATE_KEY, the private key (PEM).
"""
import argparse
import base64
from email.utils import parsedate_to_datetime
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import publish
from publish import Package, dm_update, require

SITE = os.environ.get('SITE', dm_update.SITE)
SHOWN = int(os.environ.get('SHOWN', '900'))  # Seconds that the site may take to fetch and show what is offered.
STABLE, SIGNATURE = 'stable.json', 'stable.json.sig'
WRONG = OSError, ValueError, KeyError, dm_update.Refused, subprocess.CalledProcessError


def gh(*args):
    return subprocess.run(['gh', 'release', *map(str, args)], check=True, stdout=subprocess.PIPE).stdout


def assets(tag):
    """The names of the files of a release, None without such a release."""
    done = subprocess.run(['gh', 'release', 'view', tag, '--json', 'assets,isDraft'], capture_output=True, text=True)
    if done.returncode:
        require('not found' in done.stderr, f'GitHub does not say what {tag} holds: {done.stderr.strip()}')
        return None
    found = json.loads(done.stdout)
    if found['isDraft']:  # It was cut off while its files went up, and nobody can see it. It starts anew.
        gh('delete', tag, '--yes')
        return None
    return {one['name'] for one in found['assets']}


def held(tag, name):
    """A file of a release, None if there is none."""
    if name not in (assets(tag) or ()):
        return None
    return gh('download', tag, '--pattern', name, '--output', '-')


def published(folder):
    """What the site itself shows, if `live` has lost its app.json (gh deletes a file before it uploads the new one)."""
    try:
        text, signature = (get(f'v1/{name}')[0] for name in (STABLE, SIGNATURE))
    except HTTPError as error:
        with error:
            require(error.code == 404, f'The site does not say what is out: {error}')
        return None, None
    dm_update.signed(folder, text, signature)
    return text, f'v{json.loads(text)["version"]}'


def offered(folder, name):
    """(signed text, release) that `live` names. The text has to be one of ours."""
    data = held('live', name)
    if data is None:
        return published(folder) if name == 'app.json' else (None, None)
    offer = json.loads(data)
    text = base64.b64decode(offer['signed'])
    dm_update.signed(folder, text, base64.b64decode(offer['signature']))
    return text, offer['release']


def offer(folder, name, text, signature, release, *files):
    if assets('live') is None:
        gh('create', 'live', '--latest=false', '--prerelease', '--title', 'What the site shows now', '--notes',
           'Not a version. The site fetches from here: signed, and replaced with every change.', '--target', os.environ['GITHUB_SHA'])
    path = folder / name
    path.write_text(json.dumps({'signed': base64.b64encode(text).decode(), 'signature': base64.b64encode(signature).decode(), 'release': release}))
    for group in (files, [path]):  # gh sends the files of one call side by side. What names the others goes after them.
        if group:
            gh('upload', 'live', *group, '--clobber')


def package_of(text, release):
    """The ZIP that a description names."""
    part = json.loads(text)['targets'][0]['parts']['app']
    data = held(release, part['url'].removeprefix('files/'))
    require(data and hashlib.sha256(data).hexdigest() == part['sha256'], f'{release} does not hold its app')
    return data


def app(archive, image, key, folder):
    out = folder / 'out'
    before, release = offered(folder, 'app.json')
    names = publish.release(archive, publish.ROOT, image, key, out, before and json.loads(before))
    text, signature = (out / 'v1' / STABLE).read_bytes(), (out / 'v1' / SIGNATURE).read_bytes()
    told = json.loads(text)
    if before:  # The handhelds out there check with the keys of the release that they run.
        old = folder / 'before.zip'
        old.write_bytes(package_of(before, release))
        keys = [folder / name for name in publish.PUBLIC]
        with old.open('rb') as stream:
            for path, half in zip(keys, publish.halves(Package(stream))):
                path.write_bytes(half)
        dm_update.signed(folder, text, signature, keys)
    tag, named = f'v{told["version"]}', out / f'kiseki-{told["version"]}.zip'
    shutil.copyfile(archive, named)
    files = [named, *(out / name for name in names)]
    if assets(tag) is None:
        gh('create', tag, *files, '--title', told['version'], '--target', os.environ['GITHUB_SHA'], '--notes',
           '\n'.join(f'- {line}' for language in ('en', 'ja') for line in told['notes'][language]) + f'\n\n{SITE}')
    else:  # It was cut off before `live` named it.
        gh('upload', tag, *files, '--clobber')
    offer(folder, 'app.json', text, signature, tag)
    print(f'{told["version"]} is offered, as number {told["serial"]}')


def back(version, key, folder):
    now, _ = offered(folder, 'app.json')
    tag = f'v{version}'
    old, signature = held(tag, STABLE), held(tag, SIGNATURE)
    require(now and old and signature, f'{version} was never published here')
    dm_update.signed(folder, old, signature)
    archive = folder / 'old.zip'
    archive.write_bytes(package_of(old, tag))
    with archive.open('rb') as stream:
        publish.again(old, json.loads(now)['serial'], Package(stream), key, folder / 'again')
    text, signature = ((folder / 'again/v1' / name).read_bytes() for name in (STABLE, SIGNATURE))
    offer(folder, 'app.json', text, signature, tag)
    print(f'{version} is offered again, as number {json.loads(text)["serial"]}')


def pages(archive, key, folder):
    """Its text says what it is: `format` is no number, so that no handheld and no part of pull.py takes it for a version of the app."""
    newest = subprocess.run(['gh', 'api', f'repos/{os.environ["GH_REPO"]}/commits/main', '--jq', '.sha'], check=True, capture_output=True, text=True).stdout.strip()
    if newest != os.environ['GITHUB_SHA']:  # An old run that somebody started again. The number would make its pages the newest.
        print('Not offered: main has moved on, and the run of its newest commit offers its pages')
        return
    (before, _), (now, _) = offered(folder, 'pages.json'), offered(folder, 'app.json')
    digest, before = publish.sha256(archive), before and json.loads(before)
    named = folder / f'{digest}.tar.gz'
    shutil.copyfile(archive, named)
    if before and before['sha256'] == digest:
        if named.name not in assets('live'):  # It did not get there the last time.
            gh('upload', 'live', named, '--clobber')
        print('These pages are offered already')
        return
    number = max(int(time.time()), before['number'] + 1 if before else 0)
    text = json.dumps({'format': 'pages', 'number': number, 'sha256': digest, 'size': archive.stat().st_size,
                       'app': json.loads(now)['serial'] if now else 0}).encode()
    plain, signature = folder / 'plain', folder / 'signature'
    plain.write_bytes(text)
    subprocess.run([publish.openssl(), 'pkeyutl', '-sign', '-inkey', key, '-rawin', '-in', plain, '-out', signature], check=True)
    dm_update.signed(folder, text, signature.read_bytes())
    offer(folder, 'pages.json', text, signature.read_bytes(), 'live', named)
    for name in assets('live') - {'app.json', 'pages.json', named.name, before and f'{before["sha256"]}.tar.gz'}:
        gh('delete-asset', 'live', name, '--yes')
    print(f'New pages are offered, number {number}')


def get(name):
    """(what the site shows there, its date)"""
    with urlopen(Request(SITE + name, headers={'User-Agent': 'kiseki-linux'}), timeout=30) as reply:
        return reply.read(), int(parsedate_to_datetime(reply.headers['Last-Modified']).timestamp())


def shown(folder):
    """Until the site shows all that is offered: the description to the letter, the pages by their date, which is their number."""
    (text, _), (new, _) = offered(folder, 'app.json'), offered(folder, 'pages.json')
    end = time.monotonic() + SHOWN
    while True:
        try:
            require(not text or get('v1/stable.json')[0] == text, 'The site does not show the version that is offered')
            require(not new or get('')[1] >= json.loads(new)['number'], 'The site does not show the pages that are offered')
            print('The site shows all of it')
            return
        except (OSError, HTTPException, ValueError, TypeError):
            if time.monotonic() > end:
                raise
        time.sleep(10)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest='action', required=True)
    for name, *files in (('new',), ('app', 'archive', 'image'), ('back', 'version'), ('pages', 'archive'), ('told', 'file'), ('shown',)):
        action = actions.add_parser(name)
        for file in files:
            action.add_argument(file, type=str if file == 'version' else Path)
    args = parser.parse_args()
    publish.dm_device.OPENSSL = publish.openssl()
    secret = os.environ.pop('UPDATE_KEY', '')  # No program that is started here gets to see it.
    with tempfile.TemporaryDirectory(dir=os.environ.get('RUNNER_TEMP')) as folder:  # For its owner only.
        folder = Path(folder).resolve()
        key = folder / 'key.pem'
        key.touch(0o600)
        key.write_text(secret.strip() + '\n')
        try:
            if args.action == 'new':
                about, (now, _) = publish.about_of((publish.ROOT / publish.VERSION).read_text()), offered(folder, 'app.json')
                if not now or about.serial > json.loads(now)['serial']:
                    print(about.version)
            elif args.action == 'app':
                app(args.archive, args.image, key, folder)
            elif args.action == 'back':
                back(args.version, key, folder)
            elif args.action == 'pages':
                pages(args.archive, key, folder)
            elif args.action == 'told':
                if now := offered(folder, 'app.json')[0]:
                    args.file.write_bytes(now)
            else:
                shown(folder)
        except WRONG as why:
            raise SystemExit(f'Refused: {type(why).__name__}: {why}'.replace('\n', ' '))


if __name__ == '__main__':
    sys.exit(main())
