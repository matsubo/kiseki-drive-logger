# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.analysis import compare_at_distance, demo_laps, write_report
from glt.lap_session import _bounds, load_laps, record_demo
from glt.recording import Recorder, RecordingError, inspect_session, read_samples


class SessionCommandTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "private"
        self.folder.mkdir(mode=0o700)
        self.output = self.root / "report.html"

    def cli(self, *args, output=None, expected=0):
        result = subprocess.run([sys.executable, "-m", "glt.analysis", *args,
                                 "--output", output or self.output],
                                capture_output=True, text=True, umask=0o022)
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout.strip()

    def test_direct_demo_creates_private_report(self):
        self.cli("--demo")
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

    def test_record_then_reopen_is_byte_identical_and_read_only(self):
        path = Path(self.cli("--demo", "--record-dir", self.folder))
        self.assertEqual(list(self.folder.iterdir()), [path])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(inspect_session(path)["laps"]), 2)
        before = path.stat().st_mtime_ns, path.read_bytes()
        again = self.root / "again.html"
        self.cli("--session", path, output=again)
        self.assertEqual(again.read_bytes(), self.output.read_bytes())
        self.assertEqual(again.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.folder.iterdir()), [path])
        self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), before)
        self.cli("--session", path, output=path, expected=2)
        self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), before)

    def test_all_channels_and_lap_clocks_round_trip_through_max_recording(self):
        path = record_demo(self.folder)
        self.assertNotEqual(path, record_demo(self.folder))
        expected, restored = demo_laps(), load_laps(path)
        info = inspect_session(path)
        self.assertEqual(info["counts"].get("thinned", 0), 0)
        observations = sum(len(series.samples) for lap in expected for series in lap.channels.values())
        self.assertEqual(info["counts"]["received"], observations)
        self.assertTrue(any(p.value is None for p in read_samples(path, include_missing=True)))
        for direct, saved in zip(expected, restored, strict=True):
            self.assertEqual((saved.number, saved.duration_ns), (direct.number, direct.duration_ns))
            self.assertEqual(saved.channels.keys(), direct.channels.keys())
            self.assertEqual(len(saved.channels), 13)
            for name, series in direct.channels.items():
                read = saved.channels[name]
                self.assertEqual(read.samples, series.samples, name)
                self.assertEqual(read.stats(saved.duration_ns), series.stats(direct.duration_ns), name)
            self.assertTrue(saved.channels["gear"].discrete)
            self.assertIsNone(saved.channels["gear"].stats(saved.duration_ns).average)
        self.assertEqual(compare_at_distance(*restored, 900), compare_at_distance(*expected, 900))
        self.assertIsNone(restored[0].channels["boost_bar"].value_at(30_824_000_000))

    def test_session_report_follows_saved_measurements_and_quality_not_the_generator(self):
        path = record_demo(self.folder)
        # Independent variation in this private synthetic fixture, preserving row counts.
        db = sqlite3.connect(path)
        with db:
            db.execute("UPDATE sample SET raw=159.125 WHERE rowid=(SELECT MAX(s.rowid) "
                       "FROM sample s JOIN channel c ON s.channel=c.id WHERE c.key='speed_kmh')")
            db.execute("UPDATE sample SET flags='lost' WHERE flags='missing'")
        db.close()
        before = path.read_bytes()
        current, ref = load_laps(path)
        self.assertEqual(current.channels["speed_kmh"].stats(current.duration_ns).maximum, 159.125)
        self.assertIn("lost", {p.quality for p in current.channels["boost_bar"].samples})
        expected = self.root / "expected.html"
        write_report(expected, current, ref)
        self.cli("--session", path)
        self.assertEqual(self.output.read_bytes(), expected.read_bytes())
        self.assertEqual(path.read_bytes(), before)

    def test_unfinished_interrupted_or_invalid_laps_never_become_a_pair(self):
        with Recorder(self.folder, "cut", vehicle_id="car", devices={"gps": "GPS"},
                      setup_revision=1, mode="CIRCUIT", analysis_profile="glt.synthetic-pair/1") as recorder:
            recorder.start_lap(1, epoch=1, start_ns=100)
            recorder.finish_lap(end_ns=200)
            recorder.start_lap(2, epoch=1, start_ns=300)
            with self.assertRaises(RecordingError):
                load_laps(recorder.path)
        self.cli("--session", recorder.path, expected=2)
        self.assertFalse(self.output.exists())
        path = record_demo(self.folder)
        for state, reason in (("recording", None), ("recovered", "interrupted")):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE session SET state=?, reason=?", (state, reason))
            self.cli("--session", path, expected=2)
            self.assertFalse(self.output.exists())
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE session SET state='closed', reason='normal'")
            db.execute("UPDATE lap SET status='INVALID', reason='interrupted' WHERE no=4")
        self.cli("--session", path, expected=2)
        self.assertFalse(self.output.exists())

    def test_profile_must_confirm_the_same_centerline_and_unthinned_capture(self):
        path = record_demo(self.folder)
        snapshot = inspect_session(path)["snapshot"]
        for change in ({"analysis_profile": None}, {"analysis_profile": "another"},
                       {"mode": "STREET"}, {"rates": []}):
            with self.subTest(change=change):
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("UPDATE session SET snapshot=?", (json.dumps({**snapshot, **change}),))
                with self.assertRaises((ValueError, RecordingError)):
                    load_laps(path)

    def test_truncated_qualified_snapshots_are_rejected_without_outputs(self):
        path = record_demo(self.folder)
        info = inspect_session(path)
        snapshot = info["snapshot"]
        for key in ("devices", "mode", "rates"):
            truncated = snapshot.copy()
            del truncated[key]
            with self.subTest(key=key):
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("UPDATE session SET snapshot=?", (json.dumps(truncated),))
                before = path.read_bytes()
                self.cli("--session", path, expected=2)
                self.assertFalse(self.output.exists())
                self.assertEqual(list(self.folder.iterdir()), [path])
                self.assertEqual(path.read_bytes(), before)
                # Exercise the profile boundary independently of SQLite schema checks.
                with self.assertRaises(ValueError):
                    _bounds({**info, "snapshot": truncated})

    def test_untrusted_storage_values_never_reach_html(self):
        path = record_demo(self.folder)
        for table, column, value in (("frame", "t_ns", "not a clock"), ("device", "name", b"gps"),
                                     ("sample", "raw", "</script><script>alert(1)</script>"),
                                     ("sample", "raw", float("inf"))):
            with self.subTest(column=column, value=value):
                with closing(sqlite3.connect(path)) as db, db:
                    original, = db.execute(f"SELECT {column} FROM {table} WHERE rowid=1").fetchone()
                    db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=1", (value,))
                self.cli("--session", path, expected=2)
                self.assertFalse(self.output.exists())
                self.assertEqual(list(self.folder.iterdir()), [path])
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=1", (original,))

    def test_deleting_a_gap_marker_cannot_join_a_missing_interval(self):
        path = record_demo(self.folder)
        db = sqlite3.connect(path)
        with db:
            db.execute("DELETE FROM sample WHERE rowid=(SELECT MIN(rowid) FROM sample WHERE raw IS NULL)")
        db.close()
        with self.assertRaises((ValueError, RecordingError)):
            load_laps(path)

    def test_mismatched_clock_device_or_units_are_not_mixed(self):
        path = record_demo(self.folder)
        for table, column, bad in (("channel", "unit", "mph"), ("frame", "epoch", 8), ("device", "name", "alternate")):
            with closing(sqlite3.connect(path)) as db, db:
                original, = db.execute(f"SELECT {column} FROM {table} WHERE rowid=1").fetchone()
                db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=1", (bad,))
            with self.assertRaises((ValueError, RecordingError)):
                load_laps(path)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=1", (original,))

    def test_bad_source_options_or_existing_output_do_not_create_sessions(self):
        for args in (("--record-dir", self.folder), ("--session", "missing.sqlite3", "--demo"),
                     ("--session", "missing.sqlite3", "--record-dir", self.folder),
                     ("--demo", "--record-dir", self.folder / "absent")):
            with self.subTest(args=args):
                self.cli(*args, expected=2)
                self.assertFalse(self.output.exists())
        self.output.write_text("private", encoding="utf-8")
        self.cli("--demo", "--record-dir", self.folder, expected=2)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "private")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_reject_foreign_and_unqualified_sessions_without_modifying_them(self):
        bad = self.folder / "foreign.sqlite3"
        bad.touch(mode=0o600, exist_ok=False)
        bad.write_bytes(b"not a GLT recording")
        with self.assertRaises(RecordingError) as error:
            load_laps(bad)
        self.assertEqual(error.exception.reason, "corrupt")
        with Recorder(self.folder, "unqualified", vehicle_id="car", devices={"gps": "GPS"},
                      setup_revision=1, mode="CIRCUIT") as recorder:
            recorder.start_lap(1)
            recorder.finish_lap()
        for path in (bad, recorder.path):
            before = path.stat().st_mtime_ns, path.read_bytes()
            self.cli("--session", path, expected=2)
            self.assertFalse(self.output.exists())
            self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), before)
