# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.library import _survey
from glt.recording import Recorder, Sample, inspect_session, read_samples


class BackupTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root, self.backup, self.target = (self.base / n for n in ('source', 'backups', 'target'))
        for folder in (self.root, self.backup, self.target):
            folder.mkdir(mode=0o700)

    def record(self, root=None, value=35.123456, *, origin='synthetic'):
        with Recorder(root or self.root, 'run', vehicle_id='private-vehicle', setup_revision=1,
                      devices={'private-source': 'GPS'}, mode='CIRCUIT', origin=origin) as rec:
            rec.append(Sample('private-source', 1, 1, 10, 20, 'lat_deg', 'deg', value, gps_utc_ns=100))
            rec.append(Sample('private-source', 1, 1, 10, 20, 'fix', 'code', 3, gps_utc_ns=100))
            rec.append(Sample('private-source', 1, 2, 30, 40, 'lat_deg', 'deg', None, 'no_fix'))
        return rec.path

    def run_module(self, module, *args, fail=False):
        proc = subprocess.run([sys.executable, '-B', '-m', 'glt.' + module, *args],
                              capture_output=True, text=True, timeout=8)
        self.assertEqual(proc.returncode, 2 if fail else 0, proc.stderr)
        if fail:
            self.assertEqual(proc.stdout, '')
            self.assertNotIn('Traceback', proc.stderr)
        if module == 'backup':
            for secret in (str(self.base), 'private-vehicle', 'private-source', '35.123456'):
                self.assertNotIn(secret, proc.stdout + proc.stderr)
            if not fail:
                return json.loads(proc.stdout)
        return proc.stdout.strip()

    def selection(self, name='run', root=None):
        return _survey(root or self.root, name)[0]['sessions'][0]

    def cli(self, action, token=None, *, name='run', root=None, backup=None, fail=False):
        args = ['--backup', backup or self.backup, action, name]
        if action != 'verify' or root is not None:
            args.extend(['--root', root or (self.root if action == 'save' else self.target)])
        if token is not None:
            args.extend(['--confirm', token])
        return self.run_module('backup', *args, fail=fail)

    def saved(self):
        self.cli('save', self.selection()['token'])
        return self.cli('verify')['token']

    def test_real_pair_preserves_protection_laps_and_content_not_library_artifacts(self):
        file = Path(self.run_module('analysis', '--demo', '--record-dir', self.root,
                                    '--output', self.root / 'demo.html'))
        before = file.read_bytes()
        name = file.stem
        self.run_module('library', '--root', self.root, 'protect', name,
                        '--confirm', self.selection(name)['token'])
        for item in ('.glt-settings.json', 'queue.json', 'consent', 'key'):
            (self.root / item).write_bytes(b'never copied')
            (self.target / item).write_bytes(b'do not replace')
        chosen = self.selection(name)
        result = self.cli('save', chosen['token'], name=name)
        self.assertEqual(result['status'], 'saved')
        self.assertEqual(result['sha256'], hashlib.sha256(before).hexdigest())
        self.assertEqual(self.cli('save', chosen['token'], name=name)['status'], 'unchanged')
        package, = self.backup.iterdir()
        self.assertEqual(package.stat().st_mode & 0o777, 0o700)
        self.assertEqual({p.name for p in package.iterdir()}, {'manifest.json', file.name})
        for path in package.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        manifest = json.loads((package / 'manifest.json').read_bytes())
        self.assertEqual((manifest['id'], manifest['state'], manifest['sha256']),
                         (name, 'protected', result['sha256']))
        checked = self.cli('verify', name=name)
        self.assertEqual(checked['status'], 'verified')
        self.cli('restore', name=name, fail=True)
        restored = self.cli('restore', checked['token'], name=name)
        self.assertEqual((restored['status'], restored['state']), ('restored', 'protected'))
        self.assertEqual(self.selection(name, self.target)['best'], chosen['best'])
        copy = self.target / '.glt-protected' / file.name
        self.assertEqual(copy.read_bytes(), before)
        identity = copy.stat().st_ino
        self.assertEqual(self.cli('restore', checked['token'], name=name)['status'], 'unchanged')
        self.assertEqual(copy.stat().st_ino, identity)
        self.assertEqual((self.root / '.glt-protected' / file.name).read_bytes(), before)
        self.assertFalse((self.target / file.name).exists())
        for item in ('.glt-settings.json', 'queue.json', 'consent', 'key'):
            self.assertEqual((self.target / item).read_bytes(), b'do not replace')

    def test_stale_choices_aliases_busy_writer_and_ineligible_origins(self):
        source = self.record()
        token = self.selection()['token']
        self.cli('save', fail=True)
        self.cli('save', token, name='../run', fail=True)
        self.cli('save', token, backup=self.root, fail=True)
        nested = self.root / 'nested'
        nested.mkdir(mode=0o700)
        self.cli('save', token, fail=True)
        token = self.selection()['token']
        self.cli('save', token, backup=nested, fail=True)
        self.cli('save', token, backup=self.base / 'missing', fail=True)
        alias = self.base / 'alias'
        alias.symlink_to(self.backup, target_is_directory=True)
        self.cli('save', token, backup=alias, fail=True)
        self.backup.chmod(0o755)
        self.cli('save', token, fail=True)
        self.backup.chmod(0o700)
        with closing(read_samples(source)) as reader:
            next(reader)
            self.cli('save', token, fail=True)
        with Recorder(self.root, 'busy', vehicle_id='car', setup_revision=1, devices={'gps': 'GPS'}):
            self.cli('save', token, fail=True)
        for ext in ('-journal', '-wal', '-shm'):
            sidecar = self.root / (source.name + ext)
            sidecar.write_bytes(b'pending')
            self.cli('save', token, fail=True)
            sidecar.unlink()
        self.run_module('library', '--root', self.root, 'trash', 'run', '--confirm', self.selection()['token'])
        self.cli('save', self.selection()['token'], fail=True)
        self.record(self.target, origin='bench')
        self.cli('save', token, root=self.target, fail=True)
        self.assertEqual(list(self.backup.iterdir()), [])

    def test_changed_package_stale_manifest_aliases_extra_files_and_wrong_db(self):
        self.record()
        token = self.saved()
        package, = self.backup.iterdir()
        manifest = package / 'manifest.json'
        database = package / 'run.sqlite3'
        raw = manifest.read_bytes()
        manifest.write_bytes(raw.replace(b'active', b'protected'))
        self.cli('verify', fail=True)
        self.cli('restore', token, fail=True)
        manifest.write_bytes(raw)
        self.cli('restore', token, fail=True)  # same bytes, stale physical selection
        token = self.cli('verify')['token']
        for name in ('run.sqlite3-wal', 'run.sqlite3-shm', 'run.sqlite3-journal', 'queue.json'):
            extra = package / name
            extra.write_bytes(b'unexpected')
            self.cli('verify', fail=True)
            extra.unlink()
        for path in (manifest, database):
            original = self.base / path.name
            path.rename(original)
            path.symlink_to(original)
            self.cli('verify', fail=True)
            path.unlink()
            os.link(original, path)
            self.cli('verify', fail=True)
            path.unlink()
            original.rename(path)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE sample SET raw=11 WHERE raw IS NOT NULL")
        self.cli('verify', fail=True)
        self.cli('restore', token, fail=True)
        self.cli('save', self.selection()['token'], fail=True)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_recomputed_hashes_do_not_make_a_wrong_identity_recording_or_bench_eligible(self):
        self.record()
        self.saved()
        package, = self.backup.iterdir()
        manifest = package / 'manifest.json'
        database = package / 'run.sqlite3'
        original = database.read_bytes()
        for change in ("UPDATE session SET id='other'", "UPDATE session SET state='recording',reason=NULL",
                       "UPDATE device SET kind='IMU'", 'bench'):
            if change == 'bench':
                database.write_bytes(self.record(self.target, origin='bench').read_bytes())
            else:
                database.write_bytes(original)
                with closing(sqlite3.connect(database)) as db, db:
                    db.execute(change)
            # Simulate a packaging mistake with a self-consistent checksum.
            fields = json.loads(manifest.read_bytes())
            fields.pop('manifest_sha256')
            fields['sha256'] = hashlib.sha256(database.read_bytes()).hexdigest()
            fields['size_bytes'] = database.stat().st_size
            content = json.dumps(fields, sort_keys=True, separators=(',', ':')).encode()
            fields['manifest_sha256'] = hashlib.sha256(content).hexdigest()
            manifest.write_text(json.dumps(fields, sort_keys=True, separators=(',', ':')) + '\n')
            with self.subTest(change=change):
                self.cli('verify', fail=True)

    def test_current_protection_and_trash_decisions_are_not_undone_by_restore(self):
        self.record()
        token = self.saved()
        self.cli('restore', token)
        for action, state in (('protect', 'protected'), ('unprotect', 'active'), ('trash', 'trash')):
            self.run_module('library', '--root', self.target, action, 'run',
                            '--confirm', self.selection(root=self.target)['token'])
            if state != 'active':
                self.cli('restore', token, fail=True)
                self.assertEqual(self.selection(root=self.target)['state'], state)
                self.assertFalse((self.target / 'run.sqlite3').exists())

    def test_conflicting_or_unsafe_destinations_never_replace_an_existing_object(self):
        source = self.record()
        token = self.saved()
        self.cli('restore', token, root=self.backup, fail=True)
        self.cli('restore', token, root=self.base / 'missing', fail=True)
        with Recorder(self.target, 'busy', vehicle_id='car', setup_revision=1, devices={'gps': 'GPS'}):
            self.cli('restore', token, fail=True)
        for folder in (self.target, self.target / '.glt-protected', self.target / '.glt-trash'):
            folder.mkdir(mode=0o700, exist_ok=True)
            for ext in ('-journal', '-shm', '-wal', ''):
                conflict = folder / ('RUN.sqlite3' + ext)
                conflict.write_bytes(b'untouched')
                self.cli('restore', token, fail=True)
                self.assertEqual(conflict.read_bytes(), b'untouched')
                conflict.unlink()
        alias = self.target / source.name
        alias.symlink_to(source)
        self.cli('restore', token, fail=True)
        self.assertTrue(alias.is_symlink())
        alias.unlink()
        other = self.record(self.target, value=12.5)
        before = other.read_bytes()
        self.cli('restore', token, fail=True)
        self.cli('save', self.selection(root=self.target)['token'], root=self.target, fail=True)
        self.assertEqual(other.read_bytes(), before)
        self.assertEqual(self.cli('verify')['token'], token)

    def test_interrupted_transfers_never_publish_a_partial_session_and_can_retry(self):
        file = self.record()
        for action, root, token in [('save', self.root, self.selection()['token']), ('restore', self.target, None)]:
            if token is None:
                token = self.cli('verify')['token']
            # Actual short transfer: terminate inside write(2) before the DB finishes.
            child = ('import resource, signal; from glt.backup import main; '
                     'resource.setrlimit(resource.RLIMIT_CORE,(0,0)); '
                     'signal.signal(signal.SIGXFSZ,signal.SIG_DFL); '
                     'resource.setrlimit(resource.RLIMIT_FSIZE,(4096,4096)); main()')
            proc = subprocess.run([sys.executable, '-B', '-c', child, '--root', root, '--backup', self.backup,
                                   action, 'run', '--confirm', token], capture_output=True, timeout=6)
            self.assertEqual(proc.returncode, -signal.SIGXFSZ, proc.stderr)
            self.assertEqual(proc.stdout, b'')
            if action == 'save':
                self.cli('verify', fail=True)
            else:
                self.assertEqual(_survey(self.target, None)[0]['sessions'], [])
            self.cli(action, token)
        target = self.target / file.name
        self.assertEqual(inspect_session(target), inspect_session(file))
        self.assertEqual(list(read_samples(target, include_missing=True)), list(read_samples(file, include_missing=True)))
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
