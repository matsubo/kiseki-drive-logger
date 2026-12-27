# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Bring to the web server what GitHub offers: new versions of the app and new pages. It runs beside nginx, in its pod.

    python pull.py            looks every two minutes, for good
    python pull.py late URL   ends with 1 if the last look that went well, told at URL, was more than a day ago

release.py offers both in the GitHub release `live`: app.json and pages.json, each a signed text with its signature. Nothing is
taken that one of the two public keys here has not signed, nor a number that is not higher than the last. Whatever fails, GitHub
being away too, leaves everything as it is. It needs no login, and nothing of what it brings is ever run.

    /data/www/v1       what handhelds read. Files first, seen from outside; then the description, its signature before it
    /data/pages/<SHA-256>, now   the pages, unpacked, and the link to those that are shown
    /data/pages.number  the highest number of pages that was ever tried. /data/pages.seen: which were seen from outside
    /data/pulled       when all went well last
    /data/stop         made by hand (touch): nothing is brought until it is gone
"""
import base64
from email.utils import parsedate_to_datetime
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

FROM = os.environ.get('FROM', 'https://github.com/matsubo/kiseki-linux/releases/download/')
SITE = os.environ.get('SITE', 'https://kiseki-linux.teraren.com/')
DATA, KEYS = Path(os.environ.get('DATA', '/data')), Path(os.environ.get('KEYS', '/etc/kiseki'))
EVERY, SHOWN = 120, int(os.environ.get('SHOWN', '120'))  # Seconds between two looks; that the site may take to show what is new.
DAY = 86400
LONGEST, LARGEST, MOST = 1 << 17, 64 << 20, 3000  # Bytes of a signed text; of an archive, packed or not; files in one.
FILE = re.compile(r'([0-9a-f]{64})\.(?:zip|squashfs|tar\.(?:gz|bz2|xz))')
NEEDED = {'index.html', 'en/index.html', '404.html', 'llms.txt'}


class Refused(ValueError):
    """What is offered is not taken."""


def require(ok, why):
    if not ok:
        raise Refused(why)


def ask(url, method='GET', **headers):
    return urlopen(Request(url, method=method, headers={'User-Agent': 'kiseki-pull', **headers}), timeout=30)


def put(*files):
    """Each (path, data) whole or not at all, also when the power goes. All of them are on the disk before the first gets its name."""
    ready = []
    for path, data in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        ready.append((path.with_name(f'.{path.name}'), path))
        with ready[-1][0].open('wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    for temporary, path in ready:
        temporary.replace(path)


def read(path):
    return path.read_bytes() if path.exists() else None


def whole(path, digest):
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == digest


def fetch(address, path, size=None):
    """The file named by its SHA-256, from a release at GitHub, unless it is there."""
    digest = FILE.fullmatch(path.name)[1]
    if whole(path, digest):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary, done = path.with_name(f'.{path.name}'), 0
    try:
        with ask(f'{FROM}{address}/{path.name}') as reply, temporary.open('wb') as out:
            while block := reply.read(1 << 16):
                done += len(block)
                require(done <= (size or LARGEST), f'{path.name} is larger than told')
                out.write(block)
            out.flush()
            os.fsync(out.fileno())
        require(whole(temporary, digest) and size in (None, done), f'{path.name} is not what its name says')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def signed(name, before):
    """What is offered under this name: (the signed text, its signature, the release that holds its files). None if nothing ever was;
    once there was something (`before`), nothing is a fault."""
    try:
        with ask(f'{FROM}live/{name}') as reply:
            data = reply.read(LONGEST + 1)
    except HTTPError as error:
        with error:
            if error.code != 404:
                raise
        require(not before, f'{name} is gone from GitHub')  # For a moment while it is replaced. Or for good.
        return None
    require(len(data) <= LONGEST, f'{name} is too long')
    offer = json.loads(data)
    text, signature = (base64.b64decode(offer[part], validate=True) for part in ('signed', 'signature'))
    folder = DATA / 'check'
    folder.mkdir(exist_ok=True)
    for path, part in ((folder / 'text', text), (folder / 'signature', signature)):
        path.write_bytes(part)
    require(any(subprocess.run(['openssl', 'pkeyutl', '-verify', '-pubin', '-inkey', key, '-rawin', '-in', folder / 'text', '-sigfile',
                                folder / 'signature'], capture_output=True, timeout=20).returncode == 0 for key in sorted(KEYS.glob('*.pem'))),
            f'{name}: no key of ours signed it')
    return text, signature, offer['release']


def seen(what, check):
    """Until `check` finds it from outside, for SHOWN seconds at most."""
    end = time.monotonic() + SHOWN
    while True:
        try:
            if check():
                return
            why = 'something else'
        except (OSError, HTTPException, ValueError, TypeError) as error:
            why = f'{type(error).__name__}: {error}'
        require(time.monotonic() < end, f'{what} is not to be seen from outside: {why}')
        time.sleep(5)


def in_parts(name, size):
    """A download can go on where it broke off."""
    with ask(f'{SITE}{name}', Range=f'bytes={size - 9}-') as reply:
        return reply.status == 206 and reply.headers['Content-Range'] == f'bytes {size - 9}-{size - 1}/{size}' and len(reply.read(10)) == 9


def number_now():
    now = read(DATA / 'www/v1/stable.json')
    return json.loads(now)['serial'] if now else 0


def app():
    """A new version, or an old one offered again under a higher number."""
    v1 = DATA / 'www/v1'
    offer = signed('app.json', read(v1 / 'stable.json'))
    if not offer:
        return
    text, signature, release = offer
    if text == read(v1 / 'stable.json'):
        if signature != read(v1 / 'stable.json.sig'):
            put((v1 / 'stable.json.sig', signature))
        return
    told = json.loads(text)
    require(told['format'] == 1 and type(told['serial']) is int, 'app.json describes no version of the app')
    require(told['serial'] > number_now(), f'app.json: number {told["serial"]} is not higher than what is out')
    require(re.fullmatch(r'v\d+\.\d+\.\d+', release), 'app.json names no release')
    parts = {}
    for target in told['targets']:
        for kind, part in target['parts'].items():
            name = part['url'].removeprefix('files/')
            require((found := FILE.fullmatch(name)) and found[1] == part['sha256'], 'app.json names a file wrongly')
            parts[name] = kind, part['size']
    files = v1 / 'files'
    for name, (kind, size) in parts.items():
        if kind == 'app':  # In it stands which archives of source belong to its runtime. They go first.
            fetch(release, files / name, size)
            with zipfile.ZipFile(files / name) as package:
                sources = json.loads(package.read('kiseki/sources.json')) if 'kiseki/sources.json' in package.namelist() else []
            for source in sources:
                require(FILE.fullmatch(source['file']), 'sources.json names a file wrongly')
                fetch(release, files / source['file'], source['size'])
    for name, (_, size) in parts.items():
        fetch(release, files / name, size)
        seen(f'/v1/files/{name}', lambda name=name, size=size: in_parts(f'v1/files/{name}', size))
    # Whoever sees the description can get all of it by now. So it never has to be taken back, which would show handhelds a lower number.
    put((v1 / 'stable.json.sig', signature), (v1 / 'stable.json', text))
    print(f'{told["version"]} is out, as number {told["serial"]}', flush=True)

    def description():
        with ask(f'{SITE}v1/stable.json') as reply:
            return reply.read(LONGEST) == text
    seen('/v1/stable.json', description)


def unpack(archive, folder, number):
    """Files and folders only, below `folder`, not too many nor too large, all dated `number`: ETag and Last-Modified come from that."""
    count = size = 0
    with tarfile.open(archive, 'r:gz') as packed:
        for member in packed:
            count, size = count + 1, size + member.size
            require(count <= MOST and size <= LARGEST, 'The pages are too many or too large')
            name = member.name.removeprefix('./').removesuffix('/')
            if member.isdir() and name in ('', '.'):
                continue
            require(member.isfile() or member.isdir(), 'The pages hold what is neither file nor folder')
            require(name.isprintable() and '\\' not in name and all(part not in ('', '.', '..') for part in name.split('/')),
                    'The pages hold a file outside their folder')
            path = folder / name
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as out:
                shutil.copyfileobj(packed.extractfile(member), out)
            os.utime(path, (number, number))
    require(all((folder / name).is_file() for name in NEEDED), 'The pages are not complete')


def show(name):
    """The link `now` leads to these pages, from one moment to the next."""
    link = DATA / 'pages/.now'
    link.unlink(missing_ok=True)
    link.symlink_to(name)
    link.replace(DATA / 'pages/now')


def looks_right(folder):
    """Each page is there, and has the date of these. Its words are not compared: what stands before the server may add to a page. The plain texts are."""
    number = int((folder / 'index.html').stat().st_mtime)
    for path in sorted(folder.rglob('*')):
        name = path.relative_to(folder).as_posix()
        if name == '404.html' or path.suffix not in ('.html', '.md', '.txt', '.xml'):
            continue
        with ask(SITE + name.removesuffix('index.html')) as reply:
            data = reply.read(LARGEST)
            if path.suffix != '.html' and data != path.read_bytes():
                return False
            if path.suffix == '.html' and parsedate_to_datetime(reply.headers['Last-Modified']).timestamp() != number:
                return False
    try:
        ask(f'{SITE}no-such-page').close()
    except HTTPError as error:
        with error:
            return error.code == 404
    return False


def pages():
    home = DATA / 'pages'
    before = os.readlink(home / 'now') if (home / 'now').is_symlink() else None
    offer = signed('pages.json', before)
    if not offer:
        return
    told = json.loads(offer[0])
    require(told['format'] == 'pages' and type(told['number']) is int and re.fullmatch('[0-9a-f]{64}', told['sha256']),
            'pages.json describes no pages')
    digest, number, seen_file = told['sha256'], told['number'], DATA / 'pages.seen'
    tried = int(read(DATA / 'pages.number') or 0)
    if before == digest:
        if number > tried:
            put((DATA / 'pages.number', str(number).encode()))
        if read(seen_file) != digest.encode():  # The first ones of all, or it was cut off while it looked: there was no way back.
            seen('What is shown', lambda: looks_right(home / digest))
            put((seen_file, digest.encode()))
        return
    require(number > tried, f'pages.json: number {number} did not show, or is lower than what was')
    if told['app'] > number_now():
        return  # They lead to files of a version that is not out yet.
    archive, new = DATA / 'check' / f'{digest}.tar.gz', home / f'.{digest}'
    fetch('live', archive, told['size'])
    try:
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(parents=True)
        unpack(archive, new, number)
        shutil.rmtree(home / digest, ignore_errors=True)
        new.rename(home / digest)
    finally:
        archive.unlink()
        shutil.rmtree(new, ignore_errors=True)
    show(digest)
    try:
        put((DATA / 'pages.number', str(number).encode()))
        seen('What is new', lambda: looks_right(home / digest))
        put((seen_file, digest.encode()))
    except Exception:
        if before:
            show(before)
        raise
    print(f'New pages, number {number}', flush=True)
    for old in home.iterdir():
        if old.name not in ('now', digest, before):
            shutil.rmtree(old)


def look():
    """Each by itself: pages that fail hold up no version, nor the other way round. What is wrong, or nothing."""
    wrong = []

    def well():
        if not wrong:
            put((DATA / 'pulled', str(int(time.time())).encode()))
    for bring in (app, pages, well):
        try:
            bring()
        except Exception as error:  # noqa: BLE001 - whatever GitHub, the disk or the network come up with, the next look comes.
            wrong.append(f'{bring.__name__}: {type(error).__name__}: {error}')
    return wrong


def main():
    if sys.argv[1:2] == ['late']:
        for seconds in (1, 5, 30, 0):  # A new pod is let through only some moments after its start.
            try:
                with urlopen(sys.argv[2], timeout=30) as reply:
                    ago = time.time() - int(reply.read(20))
                break
            except OSError as error:
                if not seconds:
                    sys.exit(f'The site does not answer: {error}')
                time.sleep(seconds)
        print(f'All went well {ago / 3600:.1f} hours ago')
        return ago > DAY
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # The first process of a container dies of no signal by itself.
    said = None
    while True:
        wrong = ['stopped by hand'] if (DATA / 'stop').exists() else look()
        if wrong != said:
            print(*wrong or ['All is well'], sep='\n', flush=True)
            said = wrong
        time.sleep(EVERY)


if __name__ == '__main__':
    sys.exit(main())
