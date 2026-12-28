# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""New releases from a site on this machine, signed with keys made here: taken, or refused in words."""
import errno
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import warnings
import zipfile

import dm_data
import dm_device
import dm_install
from dm_release import APP, NONE, Home, Package
import dm_update
import dm_update_panel
from dm_update import Refused, Site, Updates
from drive_mode_ui import DriveModeUI
from layout import Texts, opened


OPENSSL = shutil.which('openssl', path='/opt/homebrew/opt/openssl@3/bin:/usr/bin')
RUNNING = 'a' * 64
IDENTITY = 'ROCKNIX', '20261201', 'Anbernic RG40XX H', 'aarch64'


def package(files, extra=None, mode=0o100644):
    """The ZIP of a release with these files, and `extra` beside them."""
    out = io.BytesIO()
    manifest = ''.join(f'{sha(data)}  {name}\n' for name, data in files.items()).encode()
    entries = {f'kiseki/{name}': data for name, data in files.items()} | {
        'kiseki/files.sha256': manifest, 'kiseki/port.json': b'{}', 'KISEKI.sh': b'entry'} | (extra or {})
    with warnings.catch_warnings(action='ignore'), zipfile.ZipFile(out, 'w') as zipped:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (mode if extra and name in extra else 0o100644) << 16
            zipped.writestr(info, data)
            if extra and extra.get('twice') == data:
                zipped.writestr(info, data)
    return out.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        world = self.server.world
        world.asked.append((self.path, dict(self.headers)))
        if self.path in world.answers:
            code, headers = world.answers[self.path]
            self.send_response(code)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header('Content-Length', '0')
            return self.end_headers()
        data = world.files.get(self.path)
        if data is None:
            return self.send_error(world.absent)
        start = int(self.headers.get('Range', 'bytes=0-')[6:-1]) if world.ranges else 0
        if start >= len(data):
            return self.send_error(416)
        self.send_response(206 if start else 200)
        self.send_header('Content-Length', str(len(data) - start))
        if start:
            self.send_header('Content-Range', f'bytes {start}-{len(data) - 1}/{len(data)}')
        self.end_headers()
        end = len(data)
        if self.path.startswith('/v1/files/') and world.cut:
            end, world.cut = world.cut, None
        self.wfile.write(data[start:end])

    def log_message(self, *args):
        pass


class World(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.files, self.asked, self.cut, self.ranges, self.absent = {}, [], None, True, 404
        self.answers = {}  # Path: another status than 200, and headers.
        site = self.serve(self)
        for name in ('usual', 'spare', 'foreign'):
            subprocess.run([OPENSSL, 'genpkey', '-algorithm', 'ed25519', '-out', self.root / name], check=True)
            subprocess.run([OPENSSL, 'pkey', '-in', self.root / name, '-pubout', '-out', self.root / f'{name}.pem'], check=True)
        for owner, name, value in ((dm_update, 'SITE', site), (dm_update, 'STABLE', site + 'v1/stable.json'), (dm_data, 'MASTER', site),
                                   (dm_update, 'KEYS', (self.root / 'usual.pem', self.root / 'spare.pem')),
                                   (dm_update, 'DIGEST', RUNNING), (dm_update_panel, 'DIGEST', RUNNING), (dm_update, 'VERSION', '0.9.0'), (dm_update, 'SERIAL', 5), (dm_update, 'AGAIN_SIGNED', 0),
                                   (dm_device, 'OPENSSL', OPENSSL)):
            self.enterContext(patch.object(owner, name, value))
        self.enterContext(patch.object(dm_device, 'identity', lambda: IDENTITY))
        self.home = Home(self.root / 'kiseki')
        self.home.folder.mkdir(mode=0o700)
        self.release(RUNNING)
        self.home.save(now=RUNNING)
        self.runtime = b'an image' * 100
        self.app = self.package()

    def serve(self, world):
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.world = world
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}/'

    def another_host(self):
        """(its address, what it is asked): it has all that the site has."""
        other = SimpleNamespace(files=self.files, asked=[], cut=None, ranges=True, absent=404, answers={})
        return self.serve(other), other.asked

    def release(self, digest):
        for name in APP:
            path = self.home.releases / digest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'running')

    def package(self, **more):
        target = dict(zip(('os', 'os_from', 'device', 'cpu'), ('ROCKNIX', 20261201, *IDENTITY[2:])))
        return package({name: b'new' for name in APP} | {
            'runtime': f'{sha(self.runtime)} 800'.encode(), 'targets.json': json.dumps([target]).encode()} | more)

    def publish(self, key='usual', app=None, runtime=None, **changes):
        """The site as the publisher writes it; `changes` to the description, before it is signed."""
        parts = {}
        for kind, data in (('app', app or self.app), ('runtime', runtime or self.runtime)):
            self.files[f'/v1/files/{sha(data)}'] = data
            parts[kind] = {'sha256': sha(data), 'size': len(data), 'url': f'files/{sha(data)}'}
        try:
            parts['app']['name'] = Package(io.BytesIO(app or self.app)).name
        except ValueError:
            pass  # One that no publisher would sign.
        target = dict(zip(('os', 'os_from', 'device', 'cpu'), ('ROCKNIX', 20261201, *IDENTITY[2:])), parts=parts)
        target |= changes.pop('target', {})
        raw = json.dumps({'format': 1, 'serial': 6, 'version': '0.9.1', 'min_version': '0.9.0', 'targets': [target],
                          'notes': {'ja': ['一', '二', '三'], 'en': []}} | changes).encode()
        plain = self.root / 'plain'
        plain.write_bytes(raw)
        subprocess.run([OPENSSL, 'pkeyutl', '-sign', '-inkey', self.root / key, '-rawin', '-in', plain, '-out',
                        self.root / 'signature'], check=True)
        self.files |= {'/v1/stable.json': raw, '/v1/stable.json.sig': (self.root / 'signature').read_bytes()}

    def take(self, floor=5):
        site = Site(self.home)
        offer = site.offer(floor)
        site.fetch(offer)
        return offer


class Fetching(World):
    def test_a_signed_release_comes_onto_the_card_by_either_key_and_says_nothing_of_the_handheld(self):
        for key in ('usual', 'spare'):
            with self.subTest(key):
                self.publish(key)
                offer = self.take()
                self.assertEqual((offer.version, offer.notes, offer.app), ('0.9.1', ('一', '二', '三'), Package(io.BytesIO(self.app)).name))
                self.assertTrue(self.home.whole(offer.app))
                self.assertEqual(self.home.state.now, RUNNING)  # Until it has started.
                shutil.rmtree(self.home.releases / offer.app)
                self.assertEqual(list((self.home.folder / 'download').iterdir()), [])
        for _, headers in self.asked:
            self.assertEqual({name.lower() for name in headers} - {'range'},
                             {'host', 'user-agent', 'accept-encoding', 'connection'})
            self.assertEqual(headers['User-Agent'], 'kiseki-linux')

    def test_a_broken_off_download_goes_on_where_it_was(self):
        for ranges in (True, False):  # Without: the whole file again.
            with self.subTest(ranges=ranges):
                self.setUp()
                self.ranges = ranges
                self.publish()
                self.cut = 100
                with self.assertRaisesRegex(Refused, dm_update.NETWORK):
                    self.take()
                self.asked.clear()
                self.assertTrue(self.home.whole(self.take().app))
                self.assertIn('bytes=100-', [headers.get('Range') for _, headers in self.asked])

    def test_the_runtime_is_received_only_when_it_changes(self):
        self.publish()
        first = self.take().app
        self.home.save(now=first)
        self.app = self.package(LICENSE=b'other')
        self.publish(serial=7)
        self.asked.clear()
        self.take()
        self.assertEqual([path for path, _ in self.asked if 'files' in path], [f'/v1/files/{sha(self.app)}'])

    def test_what_is_in_use_and_the_way_back_to_before_the_starter_are_never_tidied_away(self):
        for age, digest in enumerate(digit * 64 for digit in 'bcdef'):
            self.release(digest)
            os.utime(self.home.releases / digest, (1000 - age, 1000 - age))
        (self.home.folder / 'current').symlink_to('releases/' + 'f' * 64)
        self.home.save(before='e' * 64)
        self.home.tidy()
        self.assertEqual({path.name[0] for path in self.home.releases.iterdir()}, set('aebf'))

    def test_what_is_not_right_is_refused_in_words_and_changes_nothing(self):
        app = sha(self.app)
        whole = {name: b'new' for name in APP}
        bad = {'up': package(whole, {'kiseki/../../x': b''}), 'root': package(whole, {'/x': b''}),
               'elsewhere': package(whole, {'x': b''}), 'link': package(whole, {'kiseki/x': b'/etc'}, 0o120777),
               'beside the list': package(whole, {'kiseki/x': b''}), 'below a file': package(whole, {'kiseki/start.sh/x': b''}),
               'backslash': package(whole, {'kiseki/..\\x': b''}), 'twice': package(whole, {'twice': b'x', 'kiseki/x': b'x'}),
               'too large': package(whole | {'zeros': b'\0' * (51 << 20)})}

        def altered():
            self.publish()
            self.files['/v1/stable.json'] = self.files['/v1/stable.json'].replace(b'0.9.1', b'0.9.2')

        def site(path, data):
            def change():
                self.publish()
                self.files[path] = data
            return change

        def gone():
            self.publish()
            self.files.clear()

        cases = {
            'another key': (lambda: self.publish('foreign'), dm_update.SIGNATURE),
            'altered after signing': (altered, dm_update.SIGNATURE),
            'an old number': (lambda: self.publish(serial=4), dm_update.OLDER),
            'another handheld': (lambda: self.publish(target={'device': 'Other'}), dm_update.DEVICE),
            'an older system': (lambda: self.publish(target={'os_from': 20270101}), dm_update.SYSTEM),
            'a step missed': (lambda: self.publish(min_version='0.9.1'), dm_update.TOO_OLD),
            'another form': (lambda: self.publish(format=2), dm_update.TOO_OLD),
            'no parts': (lambda: self.publish(target={'parts': {}}), dm_update.CONTENTS),
            'cut short at the site': (site(f'/v1/files/{app}', self.app[:-9]), dm_update.DAMAGED),
            'other bytes': (site(f'/v1/files/{app}', b'x' * len(self.app)), dm_update.DAMAGED),
            'signed, but cut short': (lambda: self.publish(app=self.app[:-40]), dm_update.DAMAGED),
            'signed, but not a release': (lambda: self.publish(app=package({'x': b''})), dm_update.CONTENTS),
            'another runtime': (lambda: self.publish(app=self.package(runtime=b'f' * 64 + b' 1')), dm_update.CONTENTS),
            'nothing there': (gone, dm_update.NETWORK),
        } | {f'a bad name: {name}': (lambda data=data: self.publish(app=data), dm_update.CONTENTS) for name, data in bad.items()}
        for name, (publish, words) in cases.items():
            with self.subTest(name):
                self.files.clear()
                publish()
                with self.assertRaises(Refused) as refused:
                    self.take()
                self.assertEqual(str(refused.exception), words)
                self.assertEqual((self.home.state.now, self.home.state.trial), (RUNNING, NONE))
                self.assertEqual([path.name for path in self.home.releases.iterdir()], [RUNNING])
                self.assertFalse((self.root / 'x').exists())

    def test_a_full_card_is_said_before_and_during(self):
        self.publish()
        with patch.object(dm_update.shutil, 'disk_usage', return_value=SimpleNamespace(free=199_999_999)), \
                self.assertRaisesRegex(Refused, dm_update.SPACE):
            self.take()
        with patch('dm_release.Path.write_bytes', side_effect=OSError(errno.ENOSPC, 'full')), \
                self.assertRaisesRegex(Refused, dm_update.SPACE):
            Site(self.home).receive(dm_update.read_offer(self.files['/v1/stable.json'], IDENTITY, 5).parts, {sha(self.runtime)})
        self.assertEqual([path.name for path in self.home.releases.iterdir()], [RUNNING])

    def test_a_site_that_is_away_is_no_news(self):
        """Its server restarts at night: what was known stays, nobody is bothered, and it is asked again soon."""
        config = self.root / 'config'
        config.mkdir()
        self.publish()
        updates = Updates(config, self.home.folder)
        updates._work('ask', threading.Event())
        self.files.clear()
        for self.absent in (502, 503, 530):
            updates._due, updates.free = 0.0, True
            quit_ = threading.Timer(1.5, updates.close)
            quit_.start()
            updates._run()
            quit_.join()
            self.assertEqual((updates.offer.version, updates.state, updates.trouble), ('0.9.1', 'idle', ''))
            self.assertTrue(0 < updates._due - time.monotonic() <= dm_update.PAUSES[2])  # It did ask.
            updates._quit.clear()

    def test_another_host_hears_nothing_of_the_handheld(self):
        self.publish()
        elsewhere, asked = self.another_host()
        part = next(path for path in self.files if path.startswith('/v1/files/'))
        for path in ('/v1/stable.json', '/v1/stable.json.sig', part):
            for code in (301, 302, 303, 307, 308):
                with self.subTest(path=path, code=code):
                    self.answers = {path: (code, {'Location': elsewhere.rstrip('/') + path})}
                    with self.assertRaisesRegex(Refused, dm_update.NETWORK):
                        self.take()
        self.assertEqual(asked, [])

    def test_on_its_own_host_the_site_may_move_a_file(self):
        self.publish()
        part = next(path for path in self.files if path.startswith('/v1/files/'))
        self.files['/v1/moved'] = self.files.pop(part)
        self.answers = {part: (302, {'Location': '/v1/moved'})}
        self.assertEqual(self.take().version, '0.9.1')

    def test_a_number_once_seen_is_never_gone_below(self):
        """An old description, rightly signed, put back by whoever has the site."""
        config = self.root / 'config'
        config.mkdir()
        self.publish(serial=9)
        updates = Updates(config, self.home.folder)
        updates._work('ask', threading.Event())
        self.assertEqual(updates.offer.version, '0.9.1')
        self.publish(serial=8)
        with self.assertRaisesRegex(Refused, dm_update.OLDER):
            Updates(config, self.home.folder)._work('ask', threading.Event())


class Data(World):
    """Cameras and roads come by the same worker, after the same question, for the next start (dm_data)."""

    def setUp(self):
        super().setUp()
        self.publish()
        self.offer()
        config = self.root / 'config'
        config.mkdir()
        self.updates = Updates(config, self.home.folder)
        self.addCleanup(self.updates.close)

    def offer(self, own=None):
        """On KISEKI Web: what this release has, and one camera more of our own."""
        kinds = {kind: dm_data.released(kind) for kind in dm_data.SETS}
        own = own or json.loads(kinds['cameras'].files['cameras-own'])
        own['features'].append(own['features'][0] | {'id': 'new', 'geometry': {'type': 'Point', 'coordinates': [141, 38]}})
        raw = json.dumps(own).encode()
        self.files['/api/v1/cameras/own'] = raw
        lines = [{'id': name, 'url': dm_data.MASTER + 'api/v1/' + name, 'version': version, 'bytes': 9, 'count': 9, 'updated_on': time.strftime('%Y-%m-%d')}
                 for found in kinds.values() for name, version in found.versions.items() if name != 'cameras-own']
        lines.append({'id': 'cameras-own', 'url': dm_data.MASTER + 'api/v1/cameras/own', 'version': sha(raw), 'bytes': len(raw),
                      'count': len(own['features']), 'updated_on': time.strftime('%Y-%m-%d')})
        self.files['/api/v1/data'] = json.dumps({'datasets': lines}).encode()

    def day(self, until, seconds=10):
        """The worker till `until()`."""
        self.updates._due = 0.0
        worker = threading.Thread(target=self.updates._run)
        worker.start()
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            time.sleep(.01)
        self.updates.close()
        worker.join()
        self.updates._quit.clear()
        self.assertTrue(until())

    @property
    def places(self):
        return len(dm_data.current(self.root / 'config/data', 'cameras').places)

    def test_they_are_asked_for_once_a_day_and_the_question_tells_nothing_of_him(self):
        had = self.places
        self.updates.free = True
        self.day(lambda: self.updates.kept('data'))
        self.assertEqual(self.places, had + 1)
        self.assertGreater(self.updates._due - time.monotonic(), dm_update.DAILY - 60)
        asked = [(path, headers) for path, headers in self.asked if path.startswith('/api')]
        self.assertEqual([path for path, _ in asked], ['/api/v1/data', '/api/v1/cameras/own'])
        for _, headers in asked:
            self.assertEqual(headers.pop('Host'), dm_data.MASTER.split('/')[2])
            self.assertEqual(headers, {'User-Agent': 'kiseki-linux', 'Accept-Encoding': 'identity', 'Connection': 'close'})

    def test_never_while_he_records_or_drives_but_then_as_soon_as_he_has_parked(self):
        had, real = self.places, dm_data.get

        def drives_off(opened, url, *rest, **headers):
            self.updates.free = False
            self.updates.hush()
            return real(opened, url, *rest, **headers)

        self.updates.free = True
        with patch.object(dm_data, 'get', drives_off):
            self.day(lambda: not self.updates.free and self.updates._due == 0.0)
        self.assertEqual((self.places, self.updates.kept('data')), (had, None))
        self.updates.free = True
        self.day(lambda: self.updates.kept('data'))
        self.assertEqual(self.places, had + 1)

    def test_what_he_asks_for_himself_goes_first(self):
        real = dm_data.get

        def pressed(opened, url, *rest, **headers):
            with patch.object(dm_data, 'get', real):
                if not self.updates._job:
                    self.updates.ask()
            return real(opened, url, *rest, **headers)

        self.updates.free = True
        with patch.object(dm_data, 'get', pressed):
            self.day(lambda: sum(path == '/v1/stable.json' for path, _ in self.asked) >= 2)

    def pause(self):
        """Minutes till it asks again by itself, after it has asked."""
        self.updates.free, real, waits = True, self.updates._later, []

        def later(least):
            real(least)
            waits.append(round((self.updates._due - time.monotonic()) / 60))

        with patch.object(self.updates, '_later', later):
            self.day(lambda: waits)
        self.assertEqual(len(waits), 1)
        return waits[0]

    def test_a_site_in_trouble_is_asked_again_a_few_times_a_day_and_the_screen_says_nothing(self):
        day = 24 * 60
        for path in ('/api/v1/data', '/v1/stable.json'):
            with self.subTest(path=path):
                self.answers = {path: (503, {})}
                self.assertEqual([self.pause() for _ in range(7)], [1, 5, 30, 120, 360, day, 1])
                self.updates._failures = 0
        self.assertEqual((self.updates.state, self.updates.trouble, self.updates.offer.version), ('idle', '', '0.9.1'))

    def test_what_asking_again_does_not_cure_waits_for_the_next_day(self):
        elsewhere, asked = self.another_host()
        for path in ('/api/v1/data', '/api/v1/cameras/own', '/v1/stable.json'):
            for code, headers, minutes in ((404, {}, 1440), (410, {}, 1440), (403, {}, 1440), (302, {'Location': elsewhere + 'x'}, 1440),
                                           (429, {'Retry-After': '5400'}, 90), (429, {'Retry-After': '999999'}, 1440)):
                with self.subTest(path=path, code=code, headers=headers):
                    self.updates._failures, self.answers = 0, {path: (code, headers)}
                    self.assertEqual(self.pause(), minutes)
        self.assertEqual(asked, [])
        self.answers = {}
        self.updates.free = True
        self.day(lambda: self.updates.kept('data'))  # Nothing of it was noted: it comes the day after.

    def test_an_app_that_does_not_update_itself_asks_for_no_data(self):
        with patch.object(dm_update, 'DIGEST', None):
            updates = Updates(self.root / 'config', self.home.folder)
        updates.free = True
        updates.start()
        self.assertIsNone(updates._thread)
        self.assertEqual(self.asked, [])


class Installing(World):
    """The first start from PORTS, with the ZIP unzipped by hand or by PortMaster (dm_install)."""

    def unzipped(self, version='0.9.0'):
        self.app = self.package(**{'rocknix/dm_version.py': f"# The app's.\nVERSION = '{version}'\n".encode()})
        ports = self.root / 'ports'
        shutil.rmtree(ports, ignore_errors=True)
        zipfile.ZipFile(io.BytesIO(self.app)).extractall(ports)
        (ports / 'kiseki/port.json').write_text('{"changed": "by PortMaster"}')
        return ports / 'kiseki', Package(io.BytesIO(self.app)).name

    def install(self, folder, serial=5, identity=IDENTITY):
        with patch.object(dm_install, 'SITE', dm_update.SITE), patch.object(dm_install, 'SERIAL', serial), \
                patch.object(dm_device, 'identity', lambda: identity):
            dm_install.install(folder, self.home.folder)

    def test_the_first_start_a_newer_one_by_hand_and_an_older_one_that_changes_nothing(self):
        shutil.rmtree(self.home.folder)
        folder, first = self.unzipped()
        with self.assertRaisesRegex(Refused, dm_update.NETWORK):  # The runtime is neither here nor there.
            self.install(folder)
        self.assertFalse((self.home.folder / 'start.sh').exists())
        for by_hand in (True, False):
            with self.subTest(by_hand=by_hand):
                shutil.rmtree(self.home.folder)
                if by_hand:
                    (folder / 'by-hand.squashfs').write_bytes(self.runtime)
                else:
                    (folder / 'by-hand.squashfs').unlink()
                    self.files[f'/v1/files/{sha(self.runtime)}.squashfs'] = self.runtime
                self.install(folder)
                self.assertEqual((self.home.state.now, self.home.whole(first)), (first, True))
                self.assertEqual((self.home.folder / 'start.sh').read_bytes(), b'new')
        folder, second = self.unzipped('0.9.1')
        self.install(folder, dm_install.serial('0.9.1'))
        self.assertEqual((self.home.state.now, self.home.state.trial), (first, second))  # The starter tries it.
        self.home.save(now=second, before=first, trial=NONE)
        folder, _ = self.unzipped('0.9.0')  # PortMaster installs its older one again.
        self.install(folder, dm_install.serial('0.9.0'))
        self.assertEqual((self.home.state.now, self.home.state.trial), (second, NONE))

    def test_another_handheld_or_an_older_system_gets_nothing(self):
        shutil.rmtree(self.home.folder)
        folder, _ = self.unzipped()
        for identity, words in ((('ROCKNIX', '20261130', *IDENTITY[2:]), dm_update.SYSTEM), (('ROCKNIX', '20261201', 'other', 'aarch64'), dm_update.DEVICE)):
            with self.assertRaisesRegex(Refused, words):
                self.install(folder, identity=identity)
        self.assertFalse(self.home.folder.exists())

    def test_a_copy_with_a_damaged_file_is_refused(self):
        shutil.rmtree(self.home.folder)
        folder, _ = self.unzipped()
        (folder / 'rocknix/drive_mode_ui.py').write_bytes(b'ne')
        with self.assertRaisesRegex(ValueError, 'differs'):
            self.install(folder)
        self.assertIsNone(self.home.state)


class Panel(World):
    """The screen, over the real worker and the site above."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(dm_device, 'HOME', self.home.folder))
        self.battery = self.enterContext(patch('dm_update_panel.handheld_battery', return_value=(80, False)))
        config = self.root / 'config'
        config.mkdir()
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = ui = DriveModeUI(windowed=True, config_dir=config)
        opened(self, ui)
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.web.close)
        self.panel = ui.updater
        ui.notice = None
        self.panel.work.start()
        self.addCleanup(self.panel.work.close)
        self.enterContext(patch('dm_update_panel.CONFIRM_DELAY', 0))

    def open(self):
        self.ui.open_info()
        self.ui.row['info'] = 2

    def frames(self, until):
        deadline = time.monotonic() + 10
        while not until():
            self.assertLess(time.monotonic(), deadline)
            self.ui.update()
            self.ui.render()
            time.sleep(.01)

    def test_from_the_question_to_the_starter(self):
        ui, work = self.ui, self.panel.work
        self.publish()
        self.open()
        ui.act('A')  # Ask now.
        self.frames(lambda: not work.working)
        self.assertEqual(work.offer.version, '0.9.1')
        ui.act('A')
        self.assertEqual(self.panel.question, 'update')
        ui.act('B')
        self.assertFalse(work.working)
        ui.act('A')
        ui.act('A')
        self.frames(lambda: not ui.running)
        state = self.home.state
        self.assertEqual((state.now, state.trial, state.left), (RUNNING, Package(io.BytesIO(self.app)).name, 2))

    def test_the_starter_hears_of_the_first_frame_and_a_recording_ends_a_question(self):
        self.ui.render()
        self.panel.drawn()
        self.assertEqual((self.home.folder / 'started').read_text(), RUNNING + '\n')
        asked, go_on = threading.Event(), threading.Event()
        self.publish()

        def slow(site, url):
            asked.set()
            go_on.wait(10)
            return self.files[url.removeprefix(dm_update.SITE.rstrip('/'))]

        with patch.object(Site, '_short', autospec=True, side_effect=slow) as short:
            for by_itself in (False, True):
                with self.subTest(by_itself=by_itself):
                    work = self.panel.work
                    asked.clear(), go_on.clear(), short.reset_mock()
                    if by_itself:
                        work._due = 0
                        work._wake.set()
                    else:
                        work.ask()
                    self.frames(asked.is_set)
                    self.ui.open.id = 'a' * 32
                    self.ui.update()
                    go_on.set()
                    time.sleep(.2)
                    self.assertEqual((short.call_count, work.state, work.offer), (1, 'idle', None))  # Not the signature too.
                    self.ui.open.id = None
                    work.free, work._due = False, time.monotonic() + 60

    def test_it_is_refused_while_anything_else_needs_the_handheld(self):
        ui, work = self.ui, self.panel.work
        self.publish()
        self.open()
        work._work('ask', threading.Event())

        def recording(on):
            ui.open.id = 'a' * 32 if on else None

        def paused(on):
            recording(on)
            ui.open.paused = on

        def sending(on):
            ui.auto.state = 'sending' if on else 'idle'

        def moving(on):
            ui.tm.obd_connected, ui.tm.speed_obd = on, 3.0 if on else None
            self.panel.tick()
            self.panel._moved_at = self.panel._moved_at if on else None

        def low(on):
            self.battery.return_value = (29 if on else 80), False

        for hold, words in ((recording, '記録を終えてから'), (paused, '記録を終えてから'), (sending, '送信が終わるまで'),
                            (moving, '停車してから'), (low, '充電してから')):
            with self.subTest(hold.__name__):
                hold(True)
                ui.act('A')
                self.assertIsNone(self.panel.question)
                self.assertTrue(work.trouble.startswith(words), work.trouble)
                hold(False)
                ui.act('A')
                self.assertEqual(self.panel.question, 'update')
                hold(True)  # Between the question and the answer.
                ui.act('A')
                self.assertFalse(work.working)
                hold(False)

    def test_every_state_fits_the_screen(self):
        ui, panel, work = self.ui, self.panel, self.panel.work
        texts = self.enterContext(Texts())
        found = []

        def shot(name):
            texts.clear()
            ui.render()
            found.extend(f'{name}: {fault}' for fault in texts.faults())

        self.open()
        shot('not asked')
        for state in ('asking', 'idle'):
            work.state, work.asked = state, True
            shot(state)
        self.publish(version='0.10.12', notes={'ja': ['変わったことの長い一行です' * 2] * 3, 'en': []})
        work._work('ask', threading.Event())
        for words in (value for name, value in vars(dm_update).items() if name.isupper() and isinstance(value, str)
                      and value[0] > '~'):
            work.trouble = words
            shot(words)
        with patch.object(Home, 'before', return_value=RUNNING):
            for panel.question in (None, 'update', 'back'):
                shot(panel.question)
        panel.question = None
        work.state = 'receiving'
        for work.received in ((0, 0), (12_300_000, 25_800_000), (5, 5)):
            shot('receiving')
        work.state = 'idle'
        for how in ('ok', 'failed', 'hung'):
            panel.ended = how, RUNNING
            shot(how)
        panel.ended = None
        ui._enter(0)
        ui.toast, work.free = ('', 0), True
        with patch.object(DriveModeUI, 'card_bad', False), patch.object(ui.hub.log, 'folder', self.root):
            panel._announce(time.monotonic(), True)
            shot('the notice')
        self.assertTrue(panel.announcing)
        self.assertIn('アプリの新しい版があります（設定 → 情報）', [string for string, *_ in texts.boxes])
        panel.leaving = True
        shot('leaving')
        self.assertEqual(found, [], '\n'.join(found))


if __name__ == '__main__':
    unittest.main()
