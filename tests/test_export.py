# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import closing
import csv
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from glt.lap_session import record_demo
from glt.recording import Recorder, Sample


MS = 1_000_000
UTC = 946684800_000_000_000


def gps(rec, seq, *, epoch=1, t_ms=None, source="receiver", fix=3, utc=UTC, omit=(), lat=1.5, lon=-2.5):
    t = (seq * 40 if t_ms is None else t_ms) * MS
    for channel, unit, value in (("lat_deg", "deg", lat), ("lon_deg", "deg", lon), ("fix", "D", fix),
                                 ("satellites", "count", 8), ("speed_kmh", "km/h", 0),
                                 ("heading_deg", "deg", 270), ("alt_msl_m", "m", -7)):
        if channel not in omit:
            rec.append(Sample(source, epoch, seq, t, t + 123, channel, unit, value,
                              gps_utc_ns=None if utc is None else utc + t))


class ExportTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "export"

    def cli(self, *args, path=None, fail=False):
        source = ["--demo"] if path is None else ["--session", path, "--consent"]
        proc = subprocess.run([sys.executable, "-B", "-m", "glt.export", *source, "--output", self.out, *args],
                              text=True, capture_output=True, timeout=8)
        self.assertEqual(proc.returncode, 2 if fail else 0, proc.stderr)
        self.assertNotIn(str(self.root), proc.stdout + proc.stderr)
        if fail:
            return proc.stderr
        return json.loads(proc.stdout)

    def writer(self, name="private-session"):
        return Recorder(self.root, name, vehicle_id="private-car", setup_revision=1,
                        devices={"receiver": "GPS", "second": "GPS", "adapter": "OBD"}, mode="CIRCUIT")

    def test_default_cli_splits_vbo_at_gps_midnight_not_receipt_time(self):
        self.cli()
        self.assertEqual(sorted(p.suffix for p in self.out.iterdir()), [".gpx", ".vbo", ".vbo"])
        first, second = [p.read_text() for p in sorted(self.out.glob("*.vbo"))]
        self.assertIn("01/01/2000", first)
        self.assertIn("02/01/2000", second)
        rows = first.split("[data]\n")[1].splitlines()
        self.assertEqual([r.split()[1] for r in rows], ["235959.920", "235959.960"])
        self.assertEqual(list(map(float, rows[0].split()[2:])), [-75, -150, 36, 90, -2])
        self.assertEqual(second.split("[data]\n")[1].split()[1], "000000.000")
        root = ET.parse(self.out / "track.gpx").getroot()
        self.assertEqual((root.tag, root.get("version")), ("{http://www.topografix.com/GPX/1/1}gpx", "1.1"))
        points = root.findall(".//{*}trkpt")
        self.assertEqual((float(points[0].get("lat")), float(points[0].get("lon"))), (-1.25, 2.5))
        self.assertEqual(points[2].findtext("{*}time"), "2000-01-02T00:00:00.000000000Z")
        self.assertEqual(float(points[0].findtext("{*}ele")), -2)

    def test_position_breaks_on_fix_source_epoch_clock_and_sequence_gaps(self):
        with self.writer() as rec:
            gps(rec, 1)
            gps(rec, 2)
            gps(rec, 3, fix=0)
            gps(rec, 4, fix=2)
            gps(rec, 6)
            gps(rec, 7, utc=UTC - 500 * MS)
            gps(rec, 8, source="second")
            gps(rec, 9, source="second", epoch=2)
            gps(rec, 10, source="second", epoch=2, t_ms=4000)
        self.cli("--formats", "all", path=rec.path)
        segments = ET.parse(self.out / "track.gpx").findall(".//{*}trkseg")
        self.assertEqual([len(seg) for seg in segments], [2, 1, 1, 1, 1, 1, 1])
        kml = ET.parse(self.out / "track.kml")
        self.assertEqual(len(kml.findall(".//{*}LineString")), 1)
        self.assertEqual(len(kml.findall(".//{*}Point")), 6)
        coords = kml.findtext(".//{*}coordinates").split()[0]
        self.assertEqual(list(map(float, coords.split(","))), [-2.5, 1.5, -7])
        parts = sorted(self.out.glob("*.vbo"))
        self.assertEqual(len(parts), 6)
        self.assertEqual(list(map(float, parts[0].read_text().split("[data]\n")[1].splitlines()[0].split()[2:])),
                         [90, 150, 0, 270, -7])

    def test_unpaired_or_inconsistent_positions_and_unknown_utc(self):
        with self.writer() as rec:
            gps(rec, 1, omit=("lat_deg",))
            gps(rec, 1, source="second", omit=("lon_deg",))
            gps(rec, 2, omit=("lon_deg",))
            gps(rec, 3, omit=("lat_deg",))
            gps(rec, 4, lat=91)
            gps(rec, 5, utc=None)
        report = self.cli(path=rec.path)
        self.assertIn("vbo", report["skipped"])
        self.assertEqual(list(self.out.glob("*.vbo")), [])
        point, = ET.parse(self.out / "track.gpx").findall(".//{*}trkpt")
        self.assertIsNone(point.find("{*}time"))

    def test_redaction_cuts_tracks_and_removes_every_stream_before_aggregation(self):
        with self.writer() as rec:
            rec.start_lap(1, epoch=1, start_ns=40 * MS)
            for n in range(1, 6):
                gps(rec, n, lat=12.3456789 if n == 3 else 1.5)
                t = n * 40 * MS
                rec.append(Sample("adapter", 1, n, t, t + 400, "rpm", "rpm", 76543 if n == 3 else 900))
            rec.finish_lap(end_ns=200 * MS)
        before = (rec.path.stat().st_mtime_ns, rec.path.read_bytes())
        self.cli("--formats", "all", "--exclude-ms", "120", "160", path=rec.path)
        self.assertEqual((rec.path.stat().st_mtime_ns, rec.path.read_bytes()), before)
        self.assertEqual([len(s) for s in ET.parse(self.out / "track.gpx").findall(".//{*}trkseg")], [2, 2])
        self.assertEqual(len(list(self.out.glob("*.vbo"))), 2)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        for path in self.out.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            if path.suffix in (".zip", ".kmz"):
                continue
            for private in ("12.3456789", "740.740734", "76543", "private-session", "private-car", "receiver", "adapter"):
                self.assertNotIn(private, path.read_text())
        with ZipFile(self.out / "track.kmz") as kmz:
            self.assertEqual(kmz.namelist(), ["doc.kml"])
            self.assertEqual(kmz.read("doc.kml"), (self.out / "track.kml").read_bytes())
        with ZipFile(self.out / "bundle.zip") as bundle:
            self.assertIsNone(bundle.testzip())
            self.assertNotIn("private", bundle.read("manifest.json").decode())
            for path in self.out.iterdir():
                if path.suffix != ".zip":
                    self.assertEqual(bundle.read("session-1/" + path.name), path.read_bytes())
        result = json.loads((self.out / "session.json").read_text())
        self.assertEqual(result["schema"], "glt.export/1")
        self.assertEqual(result["counts"]["rpm"], 4)
        self.assertEqual(result["laps"], [])
        self.assertEqual(len(result["samples"]), 32)
        self.assertEqual({s["seq"] for s in result["samples"]}, {1, 2, 4, 5})
        rows = list(csv.DictReader(io.StringIO((self.out / "samples.csv").read_text())))
        self.assertEqual(len(rows), 32)
        self.assertEqual({r["quality"] for r in rows}, {"valid"})
        self.assertEqual([r["unit"] for r in rows if r["channel"] == "rpm"], ["rpm"] * 4)
        self.assertEqual(list(csv.DictReader(io.StringIO((self.out / "laps.csv").read_text()))), [])

    def test_even_a_hidden_interval_between_fixes_splits_both_maps(self):
        self.cli("--exclude-ms", "92", "95", "--formats", "kml,gpx")
        self.assertEqual([len(s) for s in ET.parse(self.out / "track.gpx").findall(".//{*}trkseg")], [3, 4])
        self.assertEqual(len(ET.parse(self.out / "track.kml").findall(".//{*}LineString")), 2)

    def test_lap_best_and_half_open_ranges_do_not_expose_other_laps(self):
        for name, scope, times, laps in (("lap", ["--lap", "1"], [0, 40, 80, 120], [1]),
                                         ("best", ["--best"], [160, 200, 240], [2]),
                                         ("slice", ["--range-ms", "40", "120"], [40, 80], [])):
            with self.subTest(name=name):
                self.out = self.root / name
                self.cli("--formats", "json", *scope)
                result = json.loads((self.out / "session.json").read_text())
                self.assertEqual(sorted({r["t_ns"] // MS for r in result["samples"]}), times)
                self.assertEqual([lap["no"] for lap in result["laps"]], laps)

    def test_redacting_a_selected_lap_removes_its_duration_not_the_visible_samples(self):
        self.cli("--lap", "1", "--formats", "json", "--exclude-ms", "40", "80", "--exclude-ms", "120", "140")
        result = json.loads((self.out / "session.json").read_text())
        self.assertEqual(result["laps"], [])
        self.assertEqual({r["t_ns"] for r in result["samples"]}, {0, 80 * MS})
        self.out = self.root / "empty"
        report = self.cli("--formats", "all", "--exclude-ms", "0", "241")
        self.assertEqual(report["files"], [])
        self.assertFalse(self.out.exists())

    def test_missing_vbo_columns_do_not_borrow_from_another_device(self):
        with self.writer() as rec:
            gps(rec, 1)
            gps(rec, 2, omit=("speed_kmh",))
            rec.append(Sample("adapter", 1, 2, 80 * MS, 80 * MS + 123, "speed_kmh", "km/h", 32))
            gps(rec, 3)
        self.cli(path=rec.path)
        self.assertEqual(len(ET.parse(self.out / "track.gpx").findall(".//{*}trkpt")), 3)
        parts = sorted(self.out.glob("*.vbo"))
        self.assertEqual([p.read_text().split("[data]\n")[1].split()[1] for p in parts],
                         ["000000.040", "000000.120"])

    def test_obd_only_and_synthetic_centerline_do_not_make_map_positions(self):
        with self.writer() as rec:
            rec.append(Sample("adapter", 1, 1, 0, 99, "rpm", "rpm", 0))
            rec.append(Sample("adapter", 1, 2, 1, 100, "rpm", "rpm", None, "stale"))
        report = self.cli("--formats", "all", path=rec.path)
        self.assertEqual(set(report["skipped"]), {"vbo", "gpx", "kml", "kmz"})
        self.assertEqual({p.name for p in self.out.iterdir()}, {"samples.csv", "laps.csv", "session.json", "bundle.zip"})
        zero, gap = json.loads((self.out / "session.json").read_text())["samples"]
        self.assertEqual((zero["value"], gap["value"], gap["quality"]), (0, None, "stale"))
        self.assertIsNone(zero["gps_utc_ns"])
        self.out = self.root / "centerline"
        report = self.cli("--formats", "vbo", "gpx", "csv", "--best", path=record_demo(self.root))
        self.assertEqual(set(report["skipped"]), {"vbo", "gpx"})
        lap, = csv.DictReader(io.StringIO((self.out / "laps.csv").read_text()))
        self.assertEqual((lap["no"], lap["elapsed_ns"]), ("3", "70415000000"))

    def test_corrupt_session_fails_closed_before_filtering_or_creating_files(self):
        faults = (
            ("snapshot", {"devices": None}),
            ("snapshot", {"devices": {"receiver": "untrusted"}}),
            ("snapshot", {"setup_revision": "private-data"}),
            ("snapshot", {"vehicle_id": None}),
            ("snapshot", {"rates": [["receiver", "lat_deg", -1]]}),
            ("device.name", "unregistered"),
            ("sample.raw", "private-data"),
            ("sample.raw", float("inf")),
            ("frame.t_ns", "private-data"),
            ("frame.rx_ns", -1),
            ("frame.gps_utc_ns", 1.5),
            ("channel.unit", b"private-data"),
        )
        for i, (field, value) in enumerate(faults):
            with self.subTest(field=field, value=value):
                with self.writer(f"corrupt-{i}") as rec:
                    gps(rec, 1)
                with closing(sqlite3.connect(rec.path)) as db, db:
                    if field == "snapshot":
                        snapshot = json.loads(db.execute("SELECT snapshot FROM session").fetchone()[0])
                        snapshot.update(value)
                        db.execute("UPDATE session SET snapshot=?", (json.dumps(snapshot),))
                    else:
                        table, column = field.split(".")
                        db.execute(f"UPDATE {table} SET {column}=? WHERE rowid=1", (value,))
                message = self.cli("--formats", "all", path=rec.path, fail=True)
                self.assertIn("cannot export", message)
                self.assertNotIn("private-data", message)
                self.assertNotIn("Traceback", message)
                self.assertFalse(self.out.exists())

    def test_reject_corrupt_lap_metadata_even_for_whole_session(self):
        with self.writer() as rec:
            rec.start_lap(1, start_ns=0, epoch=1)
            gps(rec, 1)
            rec.finish_lap(end_ns=40 * MS)
        with closing(sqlite3.connect(rec.path)) as db, db:
            db.execute("UPDATE lap SET end_ns='private-data'")
        message = self.cli("--formats", "json", path=rec.path, fail=True)
        self.assertIn("cannot export", message)
        self.assertNotIn("private-data", message)
        self.assertFalse(self.out.exists())

    def test_refuse_missing_consent_live_writer_existing_target_and_bad_scope(self):
        with self.writer() as rec:
            gps(rec, 1)
            self.cli(path=rec.path, fail=True)
        proc = subprocess.run([sys.executable, "-B", "-m", "glt.export", "--session", rec.path,
                               "--output", self.out], capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn(str(rec.path), proc.stderr)
        self.cli("--lap", "1", path=rec.path, fail=True)
        self.cli("--exclude-ms", "20", "20", fail=True)
        self.cli("--formats", "bad", fail=True)
        self.assertFalse(self.out.exists())
        self.out.mkdir(mode=0o700)
        existing = self.out / "track.gpx"
        existing.write_bytes(b"keep")
        self.cli(fail=True)
        self.assertEqual(existing.read_bytes(), b"keep")
        self.out = self.root / "link"
        self.out.symlink_to(existing.parent, target_is_directory=True)
        self.cli(fail=True)
        self.assertTrue(self.out.is_symlink())
