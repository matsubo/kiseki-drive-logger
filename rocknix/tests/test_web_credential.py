# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The KISEKI Web credential is one plain owner-only file since 0.6.0, and the 0.5.0 migration."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import tempfile
import threading
import unittest
from uuid import uuid4

from dm_web_api import Target
from dm_web_credential import NAME, Credential
from dm_web_legacy import AutoKey, forget_autosend, migrate, pending
from dm_web_lockcode import LockCode


# Written by the 0.5.0 code at fc67a5f: a linked handheld (installation key + bearer, encrypted
# under the generated code below, indexes into U D L R A X Y R1) and its auto-send key
# ('position'), the files a 0.5.0 owner has on TF1 today.
FIXTURES = Path(__file__).parent / 'fixtures'
LEGACY, LEGACY_AUTO = FIXTURES / 'web.grant-0.5.0', FIXTURES / 'web.autosend-0.5.0'
LEGACY_CODE = bytes(i % 8 for i in range(20))


class CredentialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / NAME
        self.target = Target('driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))

    def test_plain_owner_only_file_round_trips_and_never_shows_secrets(self):
        credential = Credential(self.root)
        self.assertFalse(credential.load())
        credential.create()
        token = secrets.token_urlsafe(32)
        credential.save(token)
        credential.remember(self.target)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [NAME])  # No temp file left.
        data = json.loads(self.path.read_text())
        self.assertEqual(data['token'], token)
        again = Credential(self.root)
        self.assertTrue(again.load())
        self.assertEqual((again.key, again.token, again.target), (credential.key, token, self.target))
        self.assertNotIn(token, repr(again) + str(again))
        self.assertNotIn(again.key, repr(again))

    def test_unsafe_or_malformed_files_are_not_used(self):
        credential = Credential(self.root)
        credential.create()
        good = self.path.read_bytes()
        os.chmod(self.path, 0o644)
        self.assertFalse(Credential(self.root).load())
        os.chmod(self.path, 0o600)
        for bad in (b'{}', b'[', good.replace(b'"v": 2', b'"v": 3'), b'{"v":2,"key":"short","token":null,'
                    b'"handle":null,"vehicle":null,"expires":null}'):
            self.path.write_bytes(bad)
            self.assertFalse(Credential(self.root).load())
        self.path.unlink()
        self.path.symlink_to(self.root / 'elsewhere')
        self.assertFalse(Credential(self.root).load())

    def test_a_dropped_token_only_clears_the_token_that_failed(self):
        first, second = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        panel = Credential(self.root)
        panel.create()
        panel.save(first)
        panel.remember(self.target)
        worker = Credential(self.root)
        worker.load()
        panel.save(second)  # Relinked meanwhile.
        worker.save(None)   # A 401 for the old bearer must not erase the new link.
        current = Credential(self.root)
        current.load()
        self.assertEqual(current.token, second)
        panel.save(None)
        current.load()
        self.assertIsNone(current.token)
        self.assertIsNone(current.target)
        self.assertEqual(current.key, panel.key)  # The installation key survives for relinking.

    def test_cancelled_write_leaves_the_previous_file(self):
        credential = Credential(self.root)
        credential.create()
        before = self.path.read_bytes()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            credential.save(secrets.token_urlsafe(32), stop)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [NAME])

    def test_an_erased_link_is_never_written_back_by_a_late_worker(self):
        # A worker that loaded the link before 連携情報を消去 may still drop its bearer (401) or note
        # its target: neither brings the erased file back.
        credential = Credential(self.root)
        credential.create()
        credential.save(secrets.token_urlsafe(32))
        late = Credential(self.root)
        late.load()
        credential.delete()
        late.save(None)
        late.remember(self.target)
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_owner_only_temp_files_left_by_an_interrupted_write_are_removed_at_start(self):
        from dm_web_credential import clean_temp
        credential = Credential(self.root)
        credential.create()
        stale = self.root / f'.{NAME}-{secrets.token_hex(8)}'
        stale.write_bytes(b'{"half": ')
        os.chmod(stale, 0o600)
        others = [self.root / f'.{NAME}-notours', self.root / 'web.features', self.root / f'.web.features-{"a" * 16}']
        for other in others:
            other.write_bytes(b'x')
        linked = self.root / f'.{NAME}-{"b" * 16}'
        linked.symlink_to(self.root / 'web.features')
        clean_temp(self.root)
        self.assertFalse(stale.exists())
        self.assertTrue(self.path.exists() and all(other.exists() for other in others) and linked.is_symlink())

    def test_delete_erases_the_file(self):
        credential = Credential(self.root)
        credential.create()
        credential.delete()
        self.assertFalse(self.path.exists())
        credential.delete()  # Already gone: fine.

    def test_a_0_5_0_link_migrates_once_with_its_code_keeping_token_and_target(self):
        shutil.copyfile(LEGACY, self.path)
        shutil.copyfile(LEGACY_AUTO, self.root / 'web.autosend')
        os.chmod(self.path, 0o600)
        os.chmod(self.root / 'web.autosend', 0o600)
        auto = AutoKey(self.root)
        self.assertTrue(auto.load())
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        self.assertTrue(pending(self.root))
        self.assertFalse(Credential(self.root).load())
        for wrong in (LEGACY_CODE[::-1], LEGACY_CODE[:-1] + b'\x00', LEGACY_CODE[:19]):
            with self.assertRaises(ValueError):
                migrate(self.root, wrong)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)  # Nothing destroyed.
        migrate(self.root, LEGACY_CODE)
        self.assertFalse(pending(self.root))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [NAME])  # Vault replaced, autosend merged.
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        credential = Credential(self.root)
        self.assertTrue(credential.load())
        self.assertEqual(credential.token, auto.token)
        self.assertEqual(credential.target, Target(auto.handle, auto.vehicle, auto.expires))
        self.assertFalse(LockCode(self.root).set)  # No lock code after migration.

    def test_migration_without_auto_send_keeps_the_link_and_waits_for_its_target(self):
        shutil.copyfile(LEGACY, self.path)
        migrate(self.root, LEGACY_CODE)
        credential = Credential(self.root)
        self.assertTrue(credential.load())
        self.assertTrue(credential.key and credential.token)
        self.assertIsNone(credential.target)

    def test_leftover_auto_send_key_goes_only_when_nothing_waits_for_migration(self):
        shutil.copyfile(LEGACY_AUTO, self.root / 'web.autosend')
        shutil.copyfile(LEGACY, self.path)
        forget_autosend(self.root)
        self.assertTrue((self.root / 'web.autosend').exists())
        migrate(self.root, LEGACY_CODE)
        shutil.copyfile(LEGACY_AUTO, self.root / 'web.autosend')
        forget_autosend(self.root)
        self.assertFalse((self.root / 'web.autosend').exists())


if __name__ == '__main__':
    unittest.main()
