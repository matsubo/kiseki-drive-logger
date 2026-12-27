# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Loopback HTTP against the DEMO processes. Never include launch links in failures."""

from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.parse import urlsplit

from glt import library, settings, workbench
from glt.recording import Recorder, Sample


CONFIG = {'confirmed': True, 'shift': 6000, 'coolant': [105, 100, 1000], 'oil': [120, 115, 1500],
          'gps': 0, 'obd': 1, 'paired': [0, 1], 'radio': True}


class NotParked(Exception):
    pass


def deny_write():
    raise NotParked


class LiveTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.runtime, self.library, self.dashboard = [base / name for name in ('run', 'rec', 'dash')]
        for directory in (self.runtime, self.library, self.dashboard):
            directory.mkdir(mode=0o700)

    def launch(self, module, root, *options, pass_fds=()):
        proc = subprocess.Popen([sys.executable, '-B', '-m', module, '--demo', '--runtime', self.runtime,
                                 '--root', root, *options], pass_fds=pass_fds, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        self.addCleanup(self.stop, proc)
        self.assertTrue(select.select([proc.stdout], [], [], 5)[0], 'startup timeout')
        return proc

    def stop(self, proc):
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=5)
        self.assertFalse(bool(out or err), 'unexpected process output')
        self.assertEqual(proc.returncode, 0)

    def core(self, *args):
        proc = self.launch('glt.core', self.library, '--start-delay-ms', '0', *args)
        self.assertTrue(proc.stdout.readline().strip() == b'READY', 'core failed to start')
        return proc

    def web(self, *args):
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, 'rb') as reader:
            try:
                proc = self.launch('glt.workbench', self.dashboard, '--links-fd', str(write_fd), *args,
                                   pass_fds=(write_fd,))
            finally:
                os.close(write_fd)
            notice = proc.stdout.readline()
            self.assertTrue(str(proc.pid).encode() in notice and b'#' not in notice, 'missing private launcher')
            links = [urlsplit(reader.readline().strip().decode()) for _ in range(3)]
        self.origin = 'http://' + links[0].netloc
        self.port = links[0].port
        self.assertTrue(all(link.scheme == 'http' and link.hostname == '127.0.0.1' and link.port == self.port
                            and not link.query and len(link.fragment) >= 32 for link in links))
        self.assertTrue([link.path for link in links] == ['/', '/live', '/live'])
        self.assertTrue(len({link.fragment for link in links}) == 3)
        self.editor, self.admin, self.pit = (link.fragment for link in links)
        return proc

    def request(self, key, expected, *, path='/live', payload=None, headers=None, duplicate=False, method='POST'):
        fields = {'Content-Type': 'application/json', 'Origin': self.origin, 'X-GLT-Key': key}
        fields.update(headers or {})
        body = json.dumps(payload if payload is not None else {'action': 'status'}).encode() if method == 'POST' else b''
        with closing(http.client.HTTPConnection('127.0.0.1', self.port, timeout=2)) as conn:
            conn.putrequest(method, path, skip_host='Host' in fields)
            for name, value in fields.items():
                if value is not None:
                    conn.putheader(name, value)
            if duplicate:
                conn.putheader('X-GLT-Key', self.admin)
            conn.putheader('Content-Length', str(len(body)))
            conn.endheaders(body)
            response = conn.getresponse()
            raw = response.read()
        self.assertEqual(response.status, expected)
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        self.assertEqual(response.getheader('X-Frame-Options'), 'DENY')
        self.assertIn("frame-ancestors 'none'", response.getheader('Content-Security-Policy'))
        self.assertIsNone(response.getheader('Access-Control-Allow-Origin'))
        self.assertFalse(any(token.encode() in raw for token in (self.editor, self.admin, self.pit)))
        if method == 'GET' and expected == 200:
            self.assertIn('text/html', response.getheader('Content-Type'))
            return
        result = json.loads(raw)
        if expected != 200:
            self.assertEqual(set(result), {'error'})
        return result

    def test_noninteractive_startup_never_writes_credentials_to_logs_or_regular_files(self):
        target = self.dashboard / 'capture'
        with target.open('wb') as output:
            for options in ([], ['--links-fd', '1'], ['--links-fd', str(output.fileno())]):
                proc = subprocess.run([sys.executable, '-B', '-m', 'glt.workbench', '--demo', '--runtime', self.runtime,
                                       '--root', self.dashboard, *options], pass_fds=(output.fileno(),),
                                      stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(bool(proc.stdout) or b'#' in proc.stderr)
        self.assertFalse(target.stat().st_size)

    def test_private_runtime_cannot_be_replaced_or_shared_with_editor(self):
        for directory in (self.dashboard, self.runtime):
            self.runtime.chmod(0o755)
            read_fd, write_fd = os.pipe()
            with os.fdopen(read_fd, 'rb') as reader, os.fdopen(write_fd, 'wb') as writer:
                proc = subprocess.run([sys.executable, '-B', '-m', 'glt.workbench', '--demo', '--runtime', directory,
                                       '--root', self.dashboard, '--links-fd', str(write_fd)], pass_fds=(write_fd,),
                                      stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
                writer.close()
                self.assertEqual(proc.returncode, 2)
                self.assertFalse(bool(reader.read() or proc.stdout) or b'#' in proc.stderr)
        self.runtime.chmod(0o700)
        self.web()
        self.runtime.rename(self.runtime.with_name('original'))
        self.runtime.mkdir(mode=0o700)
        self.core()
        self.request(self.pit, 503)

    def test_rejects_cross_origin_escalation_and_alternative_transports_before_ipc(self):
        self.web()
        self.request(None, 200, method='GET')
        for key in (None, self.editor, 'invalid'):
            self.request(key, 403)
        self.request(self.pit, 403, duplicate=True)
        for headers in ({'Host': 'localhost'}, {'Origin': None}, {'Origin': 'null'}, {'Origin': 'https://example.invalid'},
                        {'Sec-Fetch-Site': 'cross-site'}, {'Upgrade': 'websocket'}):
            self.request(self.pit, 403, headers=headers)
        for target in ('/live?role=admin', '//live', '/live/', '/%6cive', '/live/status'):
            self.request(self.pit, 404, path=target)
        for key in (self.admin, self.pit):
            for action in ('list', 'open', 'settings', 'save', 'trash', 'capture', 'export', 'privacy'):
                self.request(key, 403, path='/api', payload={'action': action})
                self.request(key, 400, payload={'action': action})
            self.request(key, 400, payload={'action': 'status', 'role': 'admin'})
        self.request(self.editor, 503, path='/api', payload={'action': 'list'})
        self.request(self.pit, 503)

    def test_each_revocation_interrupts_only_its_own_polling_role(self):
        self.core()
        web = self.web()
        # Leave a POST in progress while another tab successfully reads a frame.
        with closing(http.client.HTTPConnection('127.0.0.1', self.port, timeout=2)) as slow:
            body = b'{"action":"status"}'
            slow.putrequest('POST', '/live')
            slow.putheader('Origin', self.origin)
            slow.putheader('X-GLT-Key', self.pit)
            slow.putheader('Content-Type', 'application/json')
            slow.putheader('Content-Length', str(len(body)))
            slow.endheaders(body[:-1])
            self.assertEqual(self.request(self.pit, 200)['role'], 'PIT')
            web.send_signal(signal.SIGUSR1)
            self.request(self.pit, 403)
            slow.send(body[-1:])
            response = slow.getresponse()
            self.assertEqual(response.status, 403)
            self.assertEqual(json.loads(response.read()), {'error': 'forbidden'})
        self.request(self.admin, 423)
        web.send_signal(signal.SIGUSR2)
        self.request(self.admin, 403)
        self.request(self.editor, 423, path='/api', payload={'action': 'settings'})
        self.request(self.pit, 403)

    def test_display_expiry_cannot_be_extended_by_polling(self):
        self.web('--live-seconds', '1')
        self.request(self.pit, 503)
        time.sleep(1.05)
        self.request(self.pit, 403)
        self.request(self.admin, 403)

    def test_gps_storage_selections_keep_live_input_and_obd_recording(self):
        self.web()
        for choice, hz in [('OFF', 0), ('1', 1), ('5', 5), ('10', 10), ('25', 25), ('MAX', 25)]:
            with self.subTest(rate=choice):
                core = self.core('--gps-hz', choice)
                frame = self.request(self.pit, 200)
                self.assertEqual(frame['gps_hz'], hz)
                self.assertIs(frame['recording'], True)
                self.assertIsNotNone(frame['values']['gps_kmh'])
                self.assertGreater(frame['values']['rpm'], 0)
                core.send_signal(signal.SIGINT)
                core.wait(timeout=5)

    def test_replay_pair_displays_variable_cadence_without_private_timing_or_editor_access(self):
        from glt.ipc import control, status

        self.web()
        self.core('--replay-pair')
        access = {'action': 'access'}
        self.request(self.editor, 503, path='/api', payload=access)
        self.assertEqual(self.request(self.pit, 503), {'error': 'waiting'})
        deadline = time.monotonic() + 3
        state = status(self.runtime, public=True)
        while state['stale'] and time.monotonic() < deadline:
            state = status(self.runtime, public=True, after=state['seq'])
        frame = self.request(self.pit, 200)
        self.assertEqual(set(frame), {'role', 'source', 'motion', 'recording', 'reason', 'mode', 'gps_hz',
                                      'seq', 't_ms', 'values'})
        self.assertEqual((frame['mode'], frame['motion'], frame['gps_hz']), ('CIRCUIT', 'moving', None))
        self.assertTrue(frame['recording'])
        self.assertGreater(frame['values']['gps_kmh'], 0)
        self.assertIsNone(frame['values']['obd_kmh'])
        self.assertIsNone(frame['values']['volts'])
        self.request(self.admin, 423)
        self.request(self.editor, 423, path='/api', payload=access)
        control(self.runtime, 'privacy', status(self.runtime)['revision'], confirm=True)
        self.assertEqual(self.request(self.pit, 423), {'error': 'privacy'})

    def test_denied_setting_commit_removes_staging_file_and_leaves_saved_version_intact(self):
        original = settings.save(self.dashboard, '0', CONFIG)
        entries = set(self.dashboard.iterdir())
        revision = original['revision']
        with self.assertRaises(NotParked):
            settings.save(self.dashboard, revision, dict(CONFIG, shift=6100), before_commit=deny_write)
        self.assertEqual(set(self.dashboard.iterdir()), entries)
        self.assertEqual(settings.load(self.dashboard), original)
        self.assertEqual(settings.save(self.dashboard, revision, CONFIG, before_commit=deny_write), original)

    def test_motion_during_inventory_or_destination_setup_never_moves_session(self):
        with Recorder(self.dashboard, 'run', devices={'gps': 'GPS'}, vehicle_id='demo', setup_revision=1) as rec:
            rec.append(Sample('gps', 0, 0, 0, 0, 'speed_kmh', 'km/h', 10))
        source = rec.path
        before = source.stat().st_ino
        dest = self.dashboard / '.glt-protected'
        view, entries = library._survey(self.dashboard, 'run')
        row, = view['sessions']
        args = (self.dashboard, 'protect', row, row['token'], entries)
        with self.assertRaises(NotParked):
            library._move(*args, before_commit=deny_write)
        self.assertFalse(dest.exists())

        def parked_until_destination_exists():
            if dest.is_dir():
                raise NotParked

        with self.assertRaises(NotParked):
            library._move(*args, before_commit=parked_until_destination_exists)
        self.assertEqual(source.stat().st_ino, before)
        self.assertFalse((dest / source.name).exists())

    def test_committed_changes_are_acknowledged_even_when_the_following_read_is_locked(self):
        with Recorder(self.dashboard, 'run', devices={'gps': 'GPS'}, vehicle_id='demo', setup_revision=1) as rec:
            rec.append(Sample('gps', 0, 0, 0, 0, 'speed_kmh', 'km/h', 10))
        stat = self.dashboard.stat()
        identity = stat.st_dev, stat.st_ino
        config = {'action': 'save', 'revision': '0', 'config': CONFIG}

        def until_saved():
            if (self.dashboard / '.glt-settings.json').exists():
                raise NotParked

        saved = json.loads(workbench._editor_payload(self.dashboard, identity, config, until_saved))
        self.assertEqual(saved, settings.load(self.dashboard))
        with self.assertRaises(NotParked):
            workbench._editor_payload(self.dashboard, identity, {'action': 'settings'}, until_saved)

        row, = library._survey(self.dashboard, 'run')[0]['sessions']
        move = {'action': 'protect', 'id': row['id'], 'token': row['token']}

        def until_moved():
            if not rec.path.exists():
                raise NotParked

        moved = json.loads(workbench._editor_payload(self.dashboard, identity, move, until_moved))
        self.assertEqual(moved, {'id': 'run', 'state': 'protected'})
        self.assertTrue((self.dashboard / '.glt-protected' / rec.path.name).exists())
        with self.assertRaises(NotParked):
            workbench._editor_payload(self.dashboard, identity, {'action': 'list'}, until_moved)

    def test_motion_blocks_editor_and_admin_view_privacy_then_disconnect_hide_every_sample(self):
        from glt.ipc import control, status

        core = self.core()
        self.web()
        request = {'action': 'settings'}
        access = {'action': 'access'}
        self.request(None, 200, method='GET', path='/')
        self.request(self.editor, 423, path='/api', payload=access)
        self.request(self.editor, 423, path='/api', payload=request)
        for state in ('parked', 'moving'):
            deadline = time.monotonic() + 7
            while time.monotonic() < deadline:
                frame = self.request(self.pit, 200)
                if frame['motion'] == state:
                    break
                time.sleep(0.1)
            self.assertEqual(frame['motion'], state)
            self.assertEqual(set(frame), {'role', 'source', 'motion', 'recording', 'reason', 'mode', 'gps_hz',
                                          'seq', 't_ms', 'values'})
            self.assertEqual(set(frame['values']), {'speed_kmh', 'gps_kmh', 'obd_kmh', 'rpm', 'coolant_c', 'oil_c', 'volts'})
            self.assertEqual(frame['source'], 'DEMO')
            if state == 'parked':
                self.assertEqual(self.request(self.admin, 200)['role'], 'ADMIN')
                self.assertEqual(self.request(self.editor, 200, path='/api', payload=access), {'parked': True})
                self.request(self.pit, 403, path='/api', payload=access)
                self.assertEqual(self.request(self.editor, 200, path='/api', payload=request)['revision'], '0')
        self.assertGreater(frame['values']['speed_kmh'], 0)
        self.request(self.editor, 423, path='/api', payload=access)
        self.request(self.admin, 423)
        self.request(self.editor, 423, path='/api', payload=request)
        self.request(self.editor, 423, path='/api', payload={'action': 'save', 'revision': '0', 'config': CONFIG})
        self.assertFalse(list(self.dashboard.iterdir()))
        control(self.runtime, 'privacy', status(self.runtime)['revision'], confirm=True)
        self.assertEqual(self.request(self.editor, 423, path='/api', payload=access), {'error': 'privacy'})
        for key in (self.pit, self.admin):
            self.assertEqual(self.request(key, 423), {'error': 'privacy'})
        self.request(self.editor, 423, path='/api', payload=request)
        core.send_signal(signal.SIGINT)
        core.wait(timeout=5)
        self.request(self.pit, 503)
        self.request(self.editor, 503, path='/api', payload=request)
        self.request(self.editor, 503, path='/api', payload=access)
