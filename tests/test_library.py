# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.library import _rename_exclusive
from glt.recording import Recorder, Sample, inspect_session, read_samples


class LibraryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.root = self.work / "library"
        self.root.mkdir(mode=0o700)

    def run_glt(self, name, *args, fail=False):
        proc = subprocess.run([sys.executable, "-B", "-m", "glt." + name, *args], text=True,
                              timeout=8, capture_output=True)
        self.assertEqual(proc.returncode, 2 if fail else 0, proc.stderr)
        if fail:
            self.assertNotIn("Traceback", proc.stderr)
            self.assertNotIn(str(self.work), proc.stdout + proc.stderr)
            self.assertEqual(proc.stdout, "")
        return proc.stdout.strip()

    def cli(self, *args, root=None, fail=False):
        output = self.run_glt("library", "--root", root or self.root, *args, fail=fail)
        self.assertNotIn(str(self.root), output)
        self.assertNotIn("private-vehicle", output)
        self.assertNotIn("private-sensor", output)
        self.assertNotIn("35.123456", output)
        if not fail:
            return json.loads(output)

    def saved(self, name="run", root=None):
        with Recorder(root or self.root, name, vehicle_id="private-vehicle", setup_revision=1,
                      devices={"private-sensor": "GPS"}, mode="CIRCUIT") as rec:
            rec.start_lap(1, start_ns=0, epoch=1)
            rec.append(Sample("private-sensor", 1, 1, 1, 1, "lat_deg", "deg", 35.123456))
            rec.append(Sample("private-sensor", 1, 2, 2, 2, "lat_deg", "deg", None, "no_fix"))
            rec.finish_lap(end_ns=3)
        return rec.path

    def test_real_analysis_protect_read_export_trash_restore_roundtrip(self):
        path = Path(self.run_glt("analysis", "--demo", "--record-dir", self.root,
                                 "--output", self.root / "demo.html"))
        identity, contents = path.stat().st_ino, path.read_bytes()
        listing = self.cli("list")
        row, = listing["sessions"]
        self.assertEqual(row, self.cli("inspect", path.stem))
        self.assertEqual((row["id"], row["state"], row["size_bytes"]), (path.stem, "active", len(contents)))
        self.assertEqual(row["counts"]["laps"], 2)
        self.assertEqual(row["best"], {"lap": 3, "duration_ns": 70_415_000_000})
        old_tokens = set()
        for action, state, parent in (("protect", "protected", self.root / ".glt-protected"),
                                      ("unprotect", "active", self.root),
                                      ("trash", "trash", self.root / ".glt-trash"),
                                      ("restore", "active", self.root)):
            with self.subTest(action=action):
                old_tokens.add(row["token"])
                self.cli(action, path.stem, "--confirm", row["token"])
                row = self.cli("inspect", path.stem)
                self.assertNotIn(row["token"], old_tokens)
                self.assertEqual(row["state"], state)
                location = parent / path.name
                self.assertEqual((location.stat().st_ino, location.read_bytes()), (identity, contents))
                self.assertEqual(path.exists(), state == "active")
                self.assertEqual(parent.stat().st_mode & 0o777, 0o700)
                if state == "protected":
                    self.cli("trash", path.stem, "--confirm", row["token"], fail=True)
                    self.assertEqual(inspect_session(location)["state"], "closed")
                    self.run_glt("export", "--session", location, "--consent", "--output", self.work / "out",
                                 "--formats", "json", "--best")
                    self.assertTrue((self.work / "out" / "session.json").is_file())
                if state == "trash":
                    self.assertIsNone(row["best"])
                    self.cli("protect", path.stem, "--confirm", row["token"], fail=True)
        self.assertEqual(list(self.root.glob("*.sqlite3")), [path])
        self.assertEqual(row["best"]["lap"], 3)

    def test_selection_is_specific_to_id_and_full_inventory(self):
        file = self.saved()
        row = self.cli("inspect", "run")
        self.assertIsNone(row["best"])  # timed, but no confirmed closed-course profile
        self.assertEqual(row["counts"], {"samples": 1, "missing": 1, "laps": 1})
        self.cli("trash", "run", fail=True)
        self.cli("trash", "run", "--confirm", "wrong", fail=True)
        self.saved("other")
        self.cli("trash", "run", "--confirm", row["token"], fail=True)
        token = self.cli("inspect", "run")["token"]
        self.cli("trash", "other", "--confirm", token, fail=True)
        for bad_id in ("../run", "run.sqlite3", "./run", str(file), "RUN"):
            self.cli("protect", bad_id, "--confirm", token, fail=True)
        with closing(sqlite3.connect(file)) as db, db:
            db.execute("UPDATE sample SET raw=12.375 WHERE raw IS NOT NULL")
        self.cli("trash", "run", "--confirm", token, fail=True)
        self.assertEqual(next(read_samples(file)).value, 12.375)
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_cooperating_reader_and_writer_locks_also_cover_protected_sessions(self):
        file = self.saved()
        token = self.cli("inspect", "run")["token"]
        with closing(read_samples(file)) as reader:
            next(reader)
            self.cli("trash", "run", "--confirm", token, fail=True)
        self.cli("protect", "run", "--confirm", token)
        protected = self.root / ".glt-protected" / file.name
        token = self.cli("inspect", "run")["token"]
        with closing(read_samples(protected)) as reader:
            next(reader)
            self.cli("unprotect", "run", "--confirm", token, fail=True)
        with Recorder(self.root, "live", vehicle_id="vehicle", devices={"gps": "GPS"}, setup_revision=1):
            self.cli("list", fail=True)
            self.cli("unprotect", "run", "--confirm", token, fail=True)
        self.assertTrue(protected.is_file())

    def test_interrupted_or_uncheckpointed_session_is_never_recovered_by_filer(self):
        file = self.saved()
        with closing(sqlite3.connect(file)) as db, db:
            db.execute("UPDATE session SET state='recording', reason=NULL")
        before = file.read_bytes()
        report = self.cli("list")
        self.assertTrue(report["issues"])
        self.cli("protect", "run", "--confirm", "0" * 64, fail=True)
        self.assertEqual(file.read_bytes(), before)
        self.assertEqual(inspect_session(file)["state"], "recording")
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                path = self.saved(suffix[1:])
                sidecar = path.with_name(path.name + suffix)
                sidecar.touch(mode=0o600)
                sidecar.write_bytes(b"private-sensor")
                self.cli("inspect", path.stem, fail=True)
                self.assertEqual(sidecar.read_bytes(), b"private-sensor")
                self.assertTrue(path.is_file())

    def test_unknown_data_corruption_and_aliases_are_isolated(self):
        good = self.saved()
        token = self.cli("inspect", "run")["token"]
        foreign = self.root / "private-sensor.txt"
        foreign.write_bytes(b"file")
        corrupt = self.root / "bad.sqlite3"
        corrupt.touch(mode=0o600)
        corrupt.write_bytes(b"not sqlite")
        external = self.work / "external"
        external.mkdir(mode=0o700)
        other = self.saved("other", external)
        (self.root / "link.sqlite3").symlink_to(other)
        (self.root / "alias.sqlite3").hardlink_to(other)
        nested = self.root / "unrelated"
        nested.mkdir(mode=0o700)
        self.saved("unindexed", nested)
        report = self.cli("list")
        self.assertEqual([row["id"] for row in report["sessions"]], ["run"])
        self.assertTrue(report["issues"])
        self.cli("trash", "run", "--confirm", token, fail=True)
        self.assertTrue(good.is_file())
        self.assertEqual((corrupt.read_bytes(), foreign.read_bytes()), (b"not sqlite", b"file"))
        self.assertEqual(other.stat().st_nlink, 2)
        self.assertFalse((self.root / ".glt-trash").exists())
        current = self.cli("inspect", "run")["token"]
        self.cli("trash", "run", "--confirm", current)
        self.assertTrue((self.root / ".glt-trash" / good.name).is_file())
        self.assertEqual((corrupt.read_bytes(), foreign.read_bytes()), (b"not sqlite", b"file"))
        self.assertTrue((self.root / "link.sqlite3").is_symlink())
        self.assertEqual(other.stat().st_nlink, 2)

    def test_restore_only_trash_and_never_unrelated_files(self):
        good = self.saved()
        token = self.cli("inspect", "run")["token"]
        self.cli("restore", "run", "--confirm", token, fail=True)
        self.cli("trash", "run", "--confirm", token)
        trash = self.root / ".glt-trash"
        item = trash / "unrelated.sqlite3"
        item.touch(mode=0o600)
        item.write_bytes(b"unrelated")
        token = self.cli("inspect", "run")["token"]
        self.cli("restore", "unrelated", "--confirm", token, fail=True)
        self.cli("restore", "run", "--confirm", token)
        self.assertEqual(item.read_bytes(), b"unrelated")
        self.assertTrue(good.is_file())

    def test_no_state_bypass_or_displacement_of_occupied_target(self):
        file = self.saved()
        alias = self.work / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.cli("list", root=alias, fail=True)
        token = self.cli("inspect", "run")["token"]
        self.cli("trash", "run", "--confirm", token)
        folder = self.root / ".glt-trash"
        token = self.cli("inspect", "run")["token"]
        self.cli("list", root=folder, fail=True)
        old = (folder / file.name).read_bytes()
        self.saved("run")
        replacement = file.stat().st_ino
        self.cli("restore", "run", "--confirm", token, fail=True)
        self.assertEqual(file.stat().st_ino, replacement)
        self.assertEqual((folder / file.name).read_bytes(), old)
        self.assertTrue(self.cli("list")["issues"])

    def test_exclusive_move_will_not_replace_target_arriving_after_inventory_check(self):
        source = self.saved()
        target = self.work / source.name
        target.write_bytes(b"do not replace")
        before = source.read_bytes()
        src, dst = os.open(self.root, os.O_RDONLY), os.open(self.work, os.O_RDONLY)
        try:
            with self.assertRaises(FileExistsError):
                _rename_exclusive(src, dst, source.name)
        finally:
            os.close(src)
            os.close(dst)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(target.read_bytes(), b"do not replace")

    def test_orphan_destination_sidecar_blocks_restore_until_removed(self):
        path = self.saved()
        self.cli("trash", "run", "--confirm", self.cli("inspect", "run")["token"])
        journal = path.with_name(path.name + "-journal")
        journal.touch(mode=0o600)
        journal.write_bytes(b"unrelated")
        self.cli("inspect", "run", fail=True)
        self.assertTrue(self.cli("list")["issues"])
        self.assertTrue((self.root / ".glt-trash" / path.name).is_file())
        self.assertEqual(journal.read_bytes(), b"unrelated")

    def test_state_directory_symlink_or_readonly_root_cannot_redirect_move(self):
        file = self.saved()
        token = self.cli("inspect", "run")["token"]
        self.root.chmod(0o500)
        try:
            self.cli("protect", "run", "--confirm", token, fail=True)
        finally:
            self.root.chmod(0o700)
        outside = self.work / "outside"
        outside.mkdir(mode=0o700)
        (self.root / ".glt-protected").symlink_to(outside, target_is_directory=True)
        self.cli("protect", "run", "--confirm", token, fail=True)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertTrue(file.is_file())
