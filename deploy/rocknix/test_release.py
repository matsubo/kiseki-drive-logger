# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""release.py and deploy/site/pull.py together: from a tree and keys made here, by a GitHub that is a folder, to the real web server
with its own nginx.conf."""
import base64
from functools import partial
from http.client import IncompleteRead
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from threading import Thread
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import publish
from publish import dm_update
from test_publish import ROOT, Tree

sys.path.insert(0, str(ROOT / 'deploy/site'))
import pull  # noqa: E402

IMAGE = 'nginxinc/nginx-unprivileged:1.30.6-alpine@sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03'
GH = f'''#!{sys.executable}
import json, os, shutil, sys
from pathlib import Path
if sys.argv[1] == 'api':
    sys.exit(print(os.environ['NEWEST']))
what, tag, *rest = sys.argv[2:]
home, names = Path(os.environ['GITHUB_FOLDER']), [one for one in rest if one.startswith('/')]
if what != 'create' and not (home / tag).is_dir():
    sys.exit('release not found')
if what == 'view':
    found = {{one.name for one in (home / tag).iterdir()}}
    print(json.dumps({{'isDraft': '.draft' in found, 'assets': [{{'name': one}} for one in found - {{'.draft'}}]}}))
elif what == 'delete':
    shutil.rmtree(home / tag)
elif what == 'download':
    sys.stdout.buffer.write((home / tag / rest[1]).read_bytes())
elif what == 'delete-asset':
    (home / tag / rest[0]).unlink()
else:
    (home / tag).mkdir(exist_ok=what == 'upload')
    lost = [name for name in names if os.environ.get('LOST') and name.endswith(os.environ['LOST'])]
    for name in {{*names}} - {{*lost}}:  # Side by side: one that fails stops no other.
        shutil.copy(name, home / tag)
    sys.exit(bool(lost))
'''


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def packed(files, **changed):
    """A .tar.gz of {name: bytes}; `changed`: the fields of its last member."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            for field, value in (changed if name == list(files)[-1] else {}).items():
                setattr(info, field, value)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def site(word):
    return {name: f'<title>{word}</title>'.encode() if name.endswith('html') else word.encode()
            for name in ('index.html', 'en/index.html', '404.html', 'llms.txt', 'index.md')}


@unittest.skipUnless(shutil.which('docker'), 'needs Docker')
class Offering(Tree):
    def setUp(self):
        super().setUp()
        publish.dm_device.OPENSSL = publish.openssl()
        self.github, self.data, tools = self.root / 'github', self.root / 'data', self.root / 'tools'
        for folder in (self.github, self.data, tools):
            folder.mkdir()
        (tools / 'gh').write_text(GH)
        (tools / 'gh').chmod(0o755)
        self.path = f'{tools}:{os.environ["PATH"]}'
        self.image = self.root / 'image'
        self.image.write_bytes(b'an image' * 9)
        folder = self.repo / 'deploy/rocknix'
        (folder / 'runtime').write_text(f'{publish.sha256(self.image)} 72\n')
        self.source = json.loads((folder / 'sources.json').read_text())[1]
        (folder / 'sources.json').write_text(json.dumps([self.source]))
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Quiet, directory=self.github))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        nginx = subprocess.run([
            'docker', 'run', '-d', '--read-only', '--tmpfs', '/tmp', '--cap-drop', 'ALL', '--user', f'{os.getuid()}:{os.getgid()}',
            '-p', '127.0.0.1::8080', '-p', '127.0.0.1::8081', '-v', f'{self.data}:/data:ro', '-v', f'{ROOT}/deploy/site/nginx.conf:/etc/nginx/nginx.conf:ro',
            '--entrypoint', 'nginx', IMAGE, '-g', 'daemon off;'], check=True, capture_output=True, text=True).stdout.strip()
        self.addCleanup(subprocess.run, ['docker', 'rm', '-f', nginx], check=True, capture_output=True)
        self.site, self.watch = (f'http://127.0.0.1:{subprocess.run(["docker", "port", nginx, port], check=True, capture_output=True, text=True).stdout.rpartition(":")[2].strip()}/'
                                 for port in ('8080', '8081'))
        for name, value in dict(FROM=f'http://127.0.0.1:{server.server_port}/', SITE=self.site, DATA=self.data, KEYS=self.repo / 'rocknix', SHOWN=0).items():
            self.enterContext(patch.object(pull, name, value))
        self.enterContext(patch('builtins.print'))
        end = time.monotonic() + 20
        while self.get('')[0] != 404:
            self.assertLess(time.monotonic(), end)
            time.sleep(.2)

    def get(self, name, base=None, **headers):
        try:
            with urlopen(Request((base or self.site) + name, headers=headers), timeout=5) as reply:
                return reply.status, reply.read()
        except HTTPError as error:
            with error:
                return error.code, error.read()
        except OSError:
            return None, b''

    def release(self, *args, wrong=None, **env):
        done = subprocess.run([sys.executable, '-B', self.repo / 'deploy/rocknix/release.py', *args], capture_output=True, text=True, env={
            **os.environ, 'PATH': self.path, 'GITHUB_FOLDER': str(self.github), 'GITHUB_SHA': 'tip', 'NEWEST': 'tip', 'GH_REPO': 'some/one', 'SITE': self.site,
            'SHOWN': '0', 'UPDATE_KEY': self.keys[0].read_text(), **env})
        self.assertEqual(done.returncode, 1 if wrong else 0, done.stderr)
        self.assertIn(wrong or '', done.stderr)
        return done.stdout

    def pages(self, word, data=None, **how):
        archive = self.root / 'pages.tar.gz'
        archive.write_bytes(data or packed(site(word)))
        return self.release('pages', archive, **how)

    def pull(self, *wrong):
        """One look. `wrong`: a word of each thing that fails."""
        said = pull.look()
        self.assertEqual(len(said), len(wrong), said)
        for one, word in zip(said, wrong):
            self.assertIn(word, one)

    @property
    def live(self):
        """(version, number, the app's SHA-256) of what handhelds are told, as they check it."""
        status, raw = self.get('v1/stable.json')
        if status == 404:
            return None
        dm_update.signed(self.root, raw, self.get('v1/stable.json.sig')[1], [self.repo / 'rocknix/update-1.pem'])
        told = json.loads(raw)
        return told['version'], told['serial'], told['targets'][0]['parts']['app']['sha256']

    def rewrite(self, name, **changes):
        path = self.github / 'live' / name
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def test_versions_pages_and_the_way_back(self):
        self.pull()  # GitHub has nothing yet.
        self.assertIsNone(self.live)
        first = self.build('1.0.0')
        self.assertEqual(self.release('new'), '1.0.0\n')
        self.release('app', first, self.image)
        self.assertEqual(self.release('new'), '')
        self.pages('one')
        self.release('shown', wrong='404')
        self.pull()
        one = '1.0.0', 100000000, publish.sha256(first)
        self.assertEqual((self.live, self.get('')[1], self.get('nothing')), (one, site('one')['index.html'], (404, site('one')['404.html'])))
        self.release('shown')
        files = self.data / 'www/v1/files'
        self.assertEqual({path.name for path in files.iterdir()}, {f'{one[2]}.zip', f'{publish.sha256(self.image)}.squashfs', self.source['file']})
        self.assertEqual(self.get(f'v1/files/{one[2]}.zip', Range='bytes=0-3'), (206, b'PK\x03\x04'))
        self.assertEqual(self.get('pulled', self.watch)[0], 200)
        self.assertEqual(self.get('data', self.watch)[0], 404)

        for version in ('1.0.0', '0.9.9'):  # Equal and lower.
            self.release('app', self.build(version), self.image, wrong='has to be higher')
        second = self.build('1.0.1', dm_other='')
        self.release('app', second, self.image)
        self.pages('two')
        self.pull()
        self.assertEqual((self.live, self.get('llms.txt')[1]), (('1.0.1', 100000100, publish.sha256(second)), b'two'))
        self.release('back', '1.0.0')
        self.pages('one')  # Back on purpose: under a new number.
        self.pull()
        self.assertEqual((self.live, self.get('')[1]), (('1.0.0', 100000101, one[2]), site('one')['index.html']))
        self.assertEqual(self.release('new'), '')  # What was taken back does not come again by itself.
        self.release('back', '1.0.9', wrong='never published')

    def test_what_is_not_ours_older_or_something_else_changes_nothing(self):
        self.release('app', self.build('1.0.0'), self.image)
        self.pages('one')
        old = {name: (self.github / 'live' / name).read_bytes() for name in ('app.json', 'pages.json')}
        self.release('app', self.build('1.0.1'), self.image)
        self.pages('two')
        self.pull()
        new = {name: (self.github / 'live' / name).read_bytes() for name in old}
        before = self.live

        def offer(**files):
            for name, data in new.items():
                (self.github / 'live' / name).write_bytes(files.get(name[:-5], data))

        def still(*wrong):
            self.pull(*wrong)
            self.assertEqual((self.live, self.get('')[1]), (before, site('two')['index.html']))

        offer(**{name[:-5]: data for name, data in old.items()})  # Replayed.
        still('not higher', 'lower than')
        offer(app=new['pages.json'], pages=new['app.json'])  # Signed by us, and for something else.
        still('no version', 'no pages')
        offer(app=b'', pages=b'x' * (pull.LONGEST + 1))
        still('JSON', 'too long')
        (self.github / 'live').rename(self.github / 'gone')
        (self.data / 'pulled').unlink()
        still('gone from GitHub', 'gone from GitHub')  # Made private, renamed, deleted: a day of it raises the alarm.
        self.assertFalse((self.data / 'pulled').exists())
        (self.github / 'gone').rename(self.github / 'live')
        offer()
        for name in new:
            text = base64.b64decode(json.loads(new[name])['signed'])
            self.rewrite(name, signed=base64.b64encode(text.replace(b'"number": ', b'"number": 9').replace(b'"serial": ', b'"serial": 9')).decode())
        still('no key of ours', 'no key of ours')
        with patch.object(pull, 'FROM', 'http://127.0.0.1:9/'):  # GitHub is away.
            still('refused', 'refused')
        offer()
        still()
        # A handheld that gets a text for the pages, whose signature is ours, takes it for nothing.
        with self.assertRaises(dm_update.Refused):
            dm_update.read_offer(base64.b64decode(json.loads(new['pages.json'])['signed']), ('ROCKNIX', '20270101', 'Anbernic RG40XX H', 'aarch64'), 0)

    def test_what_does_not_show_from_outside(self):
        self.release('app', self.build('1.0.0'), self.image)
        self.pages('one')
        self.pull()
        before = self.live
        self.release('app', self.build('1.0.1'), self.image)
        self.pages('two')
        with patch.object(pull, 'SITE', 'http://127.0.0.1:9/'):
            self.pull('not to be seen')  # Its files are not, so nobody hears of the version. The pages that go with it wait.
        self.assertEqual((self.live, self.get('')[1]), (before, site('one')['index.html']))
        self.pull()
        self.assertEqual((self.live[0], self.get('')[1]), ('1.0.1', site('two')['index.html']))
        self.pages('three')
        with patch.object(pull, 'SITE', 'http://127.0.0.1:9/'):
            self.pull('not to be seen')
        self.assertEqual(self.get('')[1], site('two')['index.html'])
        self.pull('did not show')  # Once is enough.
        self.pages('four')
        self.pull()
        self.assertEqual(self.get('')[1], site('four')['index.html'])
        self.assertEqual(len(list((self.data / 'pages').iterdir())), 3)  # These, the ones before, and the link.

    def test_an_outside_that_answers_strangely_is_no_yes(self):
        self.pages('one')
        real = pull.ask

        def odd(what):
            def ask(url, *args, **headers):
                reply = real(url, *args, **headers)
                if url.startswith(self.site):
                    if what == 'no date':
                        del reply.headers['Last-Modified']
                    else:
                        reply.read = Mock(side_effect=IncompleteRead(b''))
                return reply
            return patch.object(pull, 'ask', ask)
        for what in ('no date', 'cut'):
            with odd(what):  # The first pages of all: there is nothing to go back to, and nobody says that all is well.
                self.pull('not to be seen')
                self.pull('not to be seen')
            self.assertFalse((self.data / 'pulled').exists())
        self.pull()
        for number, what in enumerate(('no date', 'cut')):
            self.pages(f'new {number}')
            with odd(what):
                self.pull('not to be seen')
            self.assertEqual(self.get('')[1], site('one')['index.html'])
            self.pull('did not show')

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'finds the file that is written in /proc')
    def test_a_full_disk_leaves_a_pair_that_fits_and_the_loop_alive(self):
        self.release('app', self.build('1.0.0'), self.image)
        self.pull()
        before = self.live
        self.release('app', self.build('1.0.1'), self.image)
        real, full = os.fsync, []

        def fsync(fd):
            name = os.readlink(f'/proc/self/fd/{fd}')
            if name.endswith(full[0]):
                raise OSError(28, 'No space left on device')
            real(fd)
        with patch.object(pull.os, 'fsync', fsync):
            for name in ('.stable.json', '.stable.json.sig'):
                full[:] = [name]
                self.pull('No space')
                self.assertEqual(self.live, before)  # It checks the signature.
            full[:] = ['.pulled']
            self.pull('No space')
        self.assertEqual(self.live[0], '1.0.1')

    def test_what_was_cut_off_at_github_is_mended_by_another_run(self):
        first = self.build('1.0.0')
        (self.github / 'v1.0.0').mkdir()
        (self.github / 'v1.0.0/.draft').touch()  # A release whose files were still going up.
        self.release('app', first, self.image)
        self.assertFalse((self.github / 'v1.0.0/.draft').exists())
        self.pages('one', wrong='CalledProcessError', LOST='.tar.gz')
        self.assertEqual({path.name for path in (self.github / 'live').iterdir()}, {'app.json'})  # Nothing names what is not there.
        self.pages('one')
        self.pull()
        self.pages('two')
        archive, = (path for path in (self.github / 'live').glob('*.tar.gz') if path.name[:64] not in {one.name for one in (self.data / 'pages').iterdir()})
        archive.unlink()
        self.pull('404')
        self.pages('two')
        self.pull()
        self.assertEqual(self.get('')[1], site('two')['index.html'])
        self.assertIn('main has moved on', self.pages('one', NEWEST='another'))  # An old run, started again.
        self.pull()
        self.assertEqual(self.get('')[1], site('two')['index.html'])
        (self.github / 'live/app.json').unlink()  # Deleted, and the new one never came.
        self.pull('gone from GitHub')
        self.release('app', self.build('0.9.9'), self.image, wrong='has to be higher')  # The site itself says what is out.
        self.release('back', '1.0.0')
        self.pull()
        self.assertEqual(self.live[:2], ('1.0.0', 100000001))

    def test_archives_that_reach_out_or_are_too_much(self):
        self.pages('one')
        self.pull()
        whole = site('two')
        for data, wrong in ((packed(whole | {'../x': b'x'}), 'outside'), (packed(whole | {'/x': b'x'}), 'outside'), (packed(whole | {'a//b': b'x'}), 'outside'),
                            (packed(whole | {'x': b''}, type=tarfile.SYMTYPE, linkname='/etc/passwd'), 'neither'),
                            (packed(whole | {'x': b''}, type=tarfile.LNKTYPE, linkname='index.html'), 'neither'),
                            (packed(whole | {'x': b''}, type=tarfile.FIFOTYPE), 'neither'),
                            (packed(whole | {'index.html': b'x', './index.html': b'x'}), 'Exists'),
                            (packed({'index.html': b'x'}), 'not complete'), (packed(whole)[:150], 'EOF'), (b'x' * 99, 'gzip')):
            with self.subTest(wrong):
                self.pages('', data)
                self.pull(wrong)
        with patch.object(pull, 'MOST', 4):
            self.pages('five')
            self.pull('too many')
        with patch.object(pull, 'LARGEST', 200):
            self.pages('six', packed(site('six') | {'zeros.txt': bytes(300)}))
            self.pull('too large')
        self.assertEqual(self.get('')[1], site('one')['index.html'])
        self.assertEqual({path.name for path in self.root.iterdir()} & {'x'}, set())
        self.assertEqual(len(list((self.data / 'pages').iterdir())), 2)


if __name__ == '__main__':
    unittest.main()
