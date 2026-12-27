# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt import settings


def garage(**changes):
    return {"confirmed": True, "shift": 5600, "coolant": [105, 100, 1500],
            "oil": [125, 118, 2000], "gps": 0, "obd": 1, "radio": True,
            "paired": [0, 1]} | changes


class SettingsTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()
        self.root = self.work / "library"
        self.root.mkdir(mode=0o700)
        self.file = self.root / ".glt-settings.json"

    def test_missing_is_read_only_and_restart_keeps_settings_not_links(self):
        initial = settings.load(self.root)
        self.assertEqual(initial, {"revision": "0", "config": None})
        self.assertEqual(list(self.root.iterdir()), [])
        cfg = garage(confirmed=False, shift=8000, coolant=[1, 0, 0], oil=[160, 159, 10000],
                     gps=2, obd=4, radio=False, paired=[0, 1, 2, 4])
        written = settings.save(self.root, initial["revision"], cfg)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(list(self.root.iterdir()), [self.file])
        self.assertNotEqual(written["revision"], "0")
        self.assertEqual(written["config"], cfg)
        cfg["coolant"][0] = 42
        self.assertEqual(settings.load(str(self.root))["config"]["coolant"], [1, 0, 0])
        updated = garage(gps=-1, obd=-1, shift=1000, paired=[0, 1, 2, 4])
        result = settings.save(self.root, written["revision"], updated)
        self.assertNotEqual(written["revision"], result["revision"])
        self.assertEqual(settings.load(self.root)["config"], updated)

    def test_v1_is_read_without_upgrade_until_explicit_v2_save(self):
        original = garage(gps=2, radio=False, paired=[0, 1, 2])
        first = settings.save(self.root, "0", original)
        prior = self.file.read_bytes()
        self.assertEqual(settings.load(self.root), first)
        self.assertEqual(self.file.read_bytes(), prior)
        latest = original | settings.DISPLAY_DEFAULTS | {"speed": "mph", "temperature": "F",
                                                         "gps_hz": 25, "rpm_hz": "OFF"}
        second = settings.save(self.root, first["revision"], latest)
        self.assertEqual(json.loads(self.file.read_bytes())["version"], 2)
        self.assertEqual(settings.load(self.root)["config"], latest)
        self.assertEqual(latest["coolant"], [105, 100, 1500])
        # A v1 client cannot silently discard newer preferences.
        with self.assertRaises(settings.SettingsError):
            settings.save(self.root, second["revision"], original)
        self.assertEqual(settings.load(self.root), second)

    def test_v2_rejects_incomplete_limits_transient_state_and_illegal_rates(self):
        valid = garage() | settings.DISPLAY_DEFAULTS
        second = settings.save(self.root, "0", valid)
        for change in ({"speed": "m/s"}, {"paired": [0, 2]}, {"boost": [110, 120, 0]},
                       {"voltage": [127, 125, 500]}, {"voltage": [100, 140, True]},
                       {"gps_hz": True}, {"gps_hz": 1.0}, {"rpm_hz": -1}, {"auto_gps": "auto"},
                       {"auto_obd": 0}, {"connected": [1]}, {"temp_hz": []}):
            with self.subTest(change=change), self.assertRaises(settings.SettingsError):
                settings.save(self.root, second["revision"], valid | change)
        partial = valid.copy()
        del partial["boost"]
        with self.assertRaises(settings.SettingsError):
            settings.save(self.root, second["revision"], partial)
        self.assertEqual(settings.load(self.root), second)
        encoded = json.loads(self.file.read_bytes())
        self.file.write_text(json.dumps(encoded | {"version": 1}))
        self.assert_unavailable(self.root)

    def test_noop_does_not_invalidate_library_action_or_replace_file(self):
        saved = settings.save(self.root, "0", garage())
        stamp = self.file.stat().st_ino, self.file.stat().st_ctime_ns, self.root.stat().st_mtime_ns
        self.assertEqual(settings.save(self.root, saved["revision"], garage()), saved)
        self.assertEqual((self.file.stat().st_ino, self.file.stat().st_ctime_ns,
                          self.root.stat().st_mtime_ns), stamp)

    def test_stale_tab_cannot_overwrite_even_after_undo(self):
        first = settings.save(self.root, "0", garage())
        second = settings.save(self.root, first["revision"], garage(radio=False))
        third = settings.save(self.root, second["revision"], garage())
        for revision in ("0", first["revision"], second["revision"]):
            with self.subTest(revision=revision), self.assertRaises(settings.SettingsError) as exc:
                settings.save(self.root, revision, garage(shift=4900))
            self.assertEqual(exc.exception.reason, "conflict")
        self.assertEqual(settings.load(self.root), third)

    def test_invalid_or_transient_fields_never_replace_committed_preferences(self):
        saved = settings.save(self.root, "0", garage())
        invalid = [None, [], {}, {k: v for k, v in garage().items() if k != "confirmed"}]
        for key, values in {
            "confirmed": [0, "true"], "radio": [1, None], "linked": [True], "consent": [False],
            "shift": [900, 8001, 5550, 5000.0, "5000", True],
            "coolant": [[100, 100, 0], [100, 101, 0], [120, -1, 0], [161, 150, 0], [2, True, 0]],
            "oil": [None, [130, 90], [130, 90, 0, 1], [130, 90, -500], [130, 90, 10500], [130, 90, 50]],
            "gps": [False, 1, 2, -2, 0.0], "obd": [0, 2, 4, "1"],
            "paired": [None, [0], [0, 1, 1], [0, 1, 5], [0, 1, 3, 2], [False, 1], [0, 1, 2.0]],
        }.items():
            invalid.extend(garage(**{key: value}) for value in values)
        for config in invalid:
            with self.subTest(config=config), self.assertRaises(settings.SettingsError) as exc:
                settings.save(self.root, saved["revision"], config)
            self.assertEqual(exc.exception.reason, "invalid")
        self.assertEqual(settings.load(self.root), saved)

    def assert_unavailable(self, root, **kwargs):
        for operation, args in ((settings.load, ()), (settings.save, ("0", garage()))):
            with self.assertRaises(settings.SettingsError) as exc:
                operation(root, *args, **kwargs)
            self.assertEqual(exc.exception.reason, "unavailable")
            self.assertNotIn(str(root), str(exc.exception))

    def test_corrupt_duplicate_future_or_unknown_documents_are_not_reset(self):
        settings.save(self.root, "0", garage())
        doc = json.loads(self.file.read_bytes())
        for bad in (b"", b"\xff", b"{", b"[]", b"[" * 1500 + b"]" * 1500, b" " * 65536,
                    json.dumps(doc | {"version": 2}).encode(), json.dumps(doc | {"version": True}).encode(),
                    json.dumps(doc | {"extra": 1}).encode(), json.dumps(doc | {"config": garage(gps=1)}).encode(),
                    json.dumps(doc).replace('"radio": true', '"radio": false, "radio": true').encode()):
            with self.subTest(size=len(bad)):
                self.file.write_bytes(bad)
                self.assert_unavailable(self.root)
                self.assertEqual(self.file.read_bytes(), bad)

    def test_nonprivate_file_link_or_special_entry_is_never_followed_or_replaced(self):
        settings.save(self.root, "0", garage())
        other = self.work / "outside"
        self.file.rename(other)
        original = other.read_bytes()
        self.file.symlink_to(other)
        self.assert_unavailable(self.root)
        self.assertTrue(self.file.is_symlink())
        self.file.unlink()
        self.file.hardlink_to(other)
        self.assert_unavailable(self.root)
        self.assertEqual(self.file.stat().st_nlink, 2)
        self.file.unlink()
        os.mkfifo(self.file, 0o600)
        self.assert_unavailable(self.root)
        self.assertTrue(self.file.is_fifo())
        self.file.unlink()
        self.assertEqual(other.read_bytes(), original)
        other.rename(self.file)
        self.file.chmod(0o644)
        self.assert_unavailable(self.root)
        self.assertEqual(self.file.read_bytes(), original)

    def test_aliased_open_or_replaced_root_is_not_used(self):
        pinned = self.root.stat().st_dev, self.root.stat().st_ino
        alias = self.work / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.assert_unavailable(alias)
        self.root.chmod(0o755)
        self.assert_unavailable(self.root)
        self.root.chmod(0o700)
        settings.save(self.root, "0", garage(), root_identity=pinned)
        self.root.rename(self.work / "original")
        self.root.mkdir(mode=0o700)
        self.assert_unavailable(self.root, root_identity=pinned)
        self.assertFalse(self.file.exists())

    def test_respects_active_session_lock_and_readers(self):
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_SH)
        self.assertIsNone(settings.load(self.root)["config"])
        with self.assertRaises(settings.SettingsError) as exc:
            settings.save(self.root, "0", garage())
        self.assertEqual(exc.exception.reason, "unavailable")
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.assert_unavailable(self.root)
        self.assertFalse(self.file.exists())

    def test_restrictive_umask_cannot_leave_unreadable_settings(self):
        script = """
import os, sys, json
from glt import settings
os.umask(0o777)
settings.save(sys.argv[1], '0', json.loads(sys.argv[2]))
"""
        subprocess.run([sys.executable, "-B", "-c", script, self.root, json.dumps(garage())],
                       timeout=5, check=True)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(settings.load(self.root)["config"], garage())

    def test_wrong_case_settings_name_is_never_adopted_on_case_insensitive_volumes(self):
        initial = settings.save(self.root, "0", garage())
        other = self.root / self.file.name.upper()
        self.file.rename(other)
        original = other.read_bytes()
        if self.file.exists():
            self.assert_unavailable(self.root)
        else:
            self.assertIsNone(settings.load(self.root)["config"])
            with self.assertRaises(settings.SettingsError) as exc:
                settings.save(self.root, initial["revision"], garage(shift=5100))
            self.assertEqual(exc.exception.reason, "conflict")
        self.assertEqual(other.read_bytes(), original)

    def test_interrupted_write_keeps_previous_file_and_no_staging_file(self):
        committed = settings.save(self.root, "0", garage())
        # Simulate a short write on a real file without changing limits in the test runner.
        child = """
import resource, signal, sys
from glt import settings
state = settings.load(sys.argv[1])
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (8, 8))
try:
    settings.save(sys.argv[1], state['revision'], state['config'] | {'radio': False})
except settings.SettingsError as exc:
    sys.exit(0 if exc.reason == 'unavailable' else 2)
sys.exit(1)
"""
        subprocess.run([sys.executable, "-B", "-c", child, self.root], timeout=5, check=True)
        self.assertEqual(settings.load(self.root), committed)
        self.assertEqual(list(self.root.iterdir()), [self.file])
