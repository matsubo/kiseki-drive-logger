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

from glt.recording import (
    Recorder, RecordingError, Sample, gps_samples, inspect_session, read_samples, recover,
)
from glt.sensors import GPS, Reading, status


NS = 1_000_000_000
MIDNIGHT = Path(__file__).parent / "fixtures" / "midnight-gate.json"


def speed(seq, *, device="gps", t=None, epoch=1, value=50, quality="valid"):
    t = (seq - 1) * 40_000_000 if t is None else t
    return Sample(device, epoch, seq, t, t + 100, "speed_kmh", "km/h", value, quality)


def private_file(path, contents):
    # Reach the identity/content checks even when the host umask allows group writes.
    path.touch(mode=0o600, exist_ok=False)
    path.write_bytes(contents)


class RecordingTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def writer(self, name="run", **options):
        devices = options.pop("devices", {"gps": "GPS", "obd": "OBD"})
        return Recorder(self.root, name, devices=devices, vehicle_id="car-a", setup_revision=3, **options)

    def test_midnight_keeps_both_clocks_first_frame_and_frozen_settings(self):
        fixture = json.loads(MIDNIGHT.read_text())
        devices = {"virtual-gps": "GPS"}
        with self.writer(mode="CIRCUIT", devices=devices) as rec:
            devices.clear()
            for frame in fixture["frames"]:
                for sample in gps_samples(frame):
                    self.assertEqual(rec.append(sample), "selected")
            self.assertIsNone(rec.last_committed_seq)
        session = inspect_session(rec.path)
        self.assertEqual((session["origin"], session["state"], session["last_committed_seq"]),
                         ("synthetic", "closed", 2))
        snapshot = session["snapshot"]
        self.assertEqual((snapshot["vehicle_id"], snapshot["setup_revision"], snapshot["devices"]),
                         ("car-a", 3, {"virtual-gps": "GPS"}))
        a, y1, b, y2 = read_samples(rec.path)
        self.assertEqual(a, Sample("virtual-gps", 1, 1, 0, 10_100_000_000, "x_mm", "mm", -250,
                                   "valid", 1735689599990000000))
        self.assertEqual((b.value, y1.value, y2.value), (750, 0, 0))
        self.assertEqual((b.t_ns - a.t_ns, b.gps_utc_ns - a.gps_utc_ns, b.rx_ns - a.rx_ns),
                         (40_000_000, 40_000_000, 10_000_000))
        self.assertEqual(recover(rec.path), session)

    def test_shared_frame_across_flushes_keeps_typed_values_flags_and_order(self):
        rows = [speed(1), speed(1, device="obd"),
                Sample("gps", 1, 1, 0, 100, "heading_deg", "deg", 0.0),
                Sample("gps", 1, 1, 0, 100, "satellites", "count", None, "lost")]
        with self.writer(mode="CIRCUIT", rates={("gps", "lon_g"): "OFF"}) as rec:
            for row in rows:
                rec.append(row)
                rec.flush()
            rec.append(Sample("gps", 1, 1, 0, 100, "lon_g", "g", 2.25))
        saved = list(read_samples(rec.path, include_missing=True))
        self.assertEqual(saved, rows)
        self.assertIs(type(saved[0].value), int)
        self.assertIs(type(saved[2].value), float)
        with closing(sqlite3.connect(rec.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(*) FROM frame").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(*) FROM channel WHERE key='lon_g'").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT count(DISTINCT frame) FROM sample WHERE frame IN "
                                        "(SELECT id FROM frame WHERE device=1)").fetchone(), (1,))
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_inconsistent_frame_metadata_fails_batch_without_replacing_previous_commit(self):
        for field, t, rx, utc in (("capture", 1, 100, None), ("receipt", 0, 200, None), ("utc", 0, 100, 42)):
            rec = self.writer(field)
            rec.append(speed(1))
            rec.flush()
            with self.assertRaisesRegex(RecordingError, "mismatch"):
                rec.append(Sample("gps", 1, 1, t, rx, "heading_deg", "deg", 90, gps_utc_ns=utc))
                rec.flush()
            self.assertEqual(rec.last_committed_seq, 1)
            with self.assertRaises(RecordingError):
                rec.flush()
            recover(rec.path)
            self.assertEqual(list(read_samples(rec.path)), [speed(1)])

    def test_cross_device_link_and_changed_channel_metadata_are_rejected(self):
        for name, sql in (("cross", "UPDATE sample SET channel=2 WHERE frame=1"),
                          ("unit", "UPDATE channel SET unit='mph' WHERE id=1"),
                          ("device", "UPDATE device SET kind='IMU' WHERE id=1")):
            with self.writer(name) as rec:
                rec.append(speed(1))
                rec.append(Sample("obd", 1, 1, 0, 100, "rpm", "rpm", 900))
            with closing(sqlite3.connect(rec.path)) as db, db:
                db.execute(sql)
            with self.assertRaisesRegex(RecordingError, "corrupt"):
                inspect_session(rec.path)
            with self.assertRaises(RecordingError):
                recover(rec.path)

    def test_bench_origin_is_explicit_noncompetitive_and_obd_sequences_are_sparse(self):
        with self.assertRaises(ValueError):
            self.writer("profile", mode="CIRCUIT", origin="bench", analysis_profile="glt.synthetic-pair/1")
        with self.writer(origin="bench", mode="CIRCUIT") as rec:
            with self.assertRaises(ValueError):
                rec.start_lap(1)
            for seq, channel in enumerate(("rpm", "map_kpa", "rpm"), 1):
                rec.append(Sample("obd", 1, seq, seq, seq, channel, "rpm" if channel == "rpm" else "kPa", 80))
            rec.append(Sample("obd", 1, 3, 3, 3, "request_ns", "ns", 1))
        for operation in (inspect_session, recover, lambda p: list(read_samples(p))):
            with self.assertRaises(RecordingError):
                operation(rec.path)
        info = inspect_session(rec.path, origin="bench")
        self.assertEqual(info["origin"], "bench")
        self.assertEqual(info["counts"].get("input_gaps", 0), 0)
        self.assertEqual([r.seq for r in read_samples(rec.path, origin="bench")], [1, 2, 3, 3])
        self.assertEqual(recover(rec.path, origin="bench"), info)
        listing = subprocess.run([sys.executable, "-m", "glt.library", "--root", self.root, "list"],
                                 text=True, capture_output=True, check=True, timeout=5)
        self.assertEqual(json.loads(listing.stdout)["sessions"], [])
        output = self.root / "bench-export"
        result = subprocess.run([sys.executable, "-m", "glt.export", "--session", rec.path, "--consent",
                                 "--output", output, "--formats", "all"], text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(output.exists())

    def test_explicit_v1_copy_preserves_samples_laps_streams_and_original(self):
        from glt._recording_db import _V1_SCHEMA
        old = self.root / "old.sqlite3"
        old.touch(mode=0o600)
        dest = self.root / "new"
        dest.mkdir(mode=0o700)
        snapshot = {"vehicle_id": "car", "setup_revision": 1, "devices": {"gps": "GPS"}, "mode": "STREET",
                    "analysis_profile": None, "preset": None, "rates": []}
        counts = {"received": 3, "selected": 1, "thinned": 1, "missing": 1}
        streams = [{"device_id": "gps", "channel": "speed_kmh", "unit": "km/h", "counts": counts,
                    "last_committed_seq": 1, "last_committed_epoch": 1}]
        with closing(sqlite3.connect(old)) as db, db:
            db.execute("PRAGMA application_id=0x474c5453")
            db.execute("PRAGMA user_version=1")
            db.execute("PRAGMA journal_mode=WAL")
            for sql in _V1_SCHEMA:
                db.execute(sql)
            db.execute("INSERT INTO session VALUES('old','synthetic','closed','normal',?,?,?,1)",
                       (json.dumps(snapshot), json.dumps(counts), json.dumps(streams)))
            db.execute("INSERT INTO mode VALUES(0,'STREET')")
            db.execute("INSERT INTO mode VALUES(1000000000,'CIRCUIT')")
            db.execute("INSERT INTO lap VALUES(1,'COMPLETE',NULL,1,1000000000,1100000000)")
            db.execute("INSERT INTO sample VALUES('gps',1,1,0,100,'speed_kmh','km/h',50,'valid',123)")
            db.execute("INSERT INTO sample VALUES('gps',1,3,80000000,80000100,'speed_kmh','km/h',NULL,'lost',NULL)")
        original = old.read_bytes(), old.stat().st_mtime_ns
        for operation in (inspect_session, recover):
            with self.assertRaisesRegex(RecordingError, "unsupported"):
                operation(old)
        cmd = [sys.executable, "-m", "glt.recording", "migrate", "--source", old, "--output", dest]
        wal = old.with_name(old.name + "-wal")
        private_file(wal, b"pending")
        refused = subprocess.run([*cmd, "--consent"], capture_output=True, timeout=6)
        self.assertEqual(refused.returncode, 2)
        self.assertEqual(wal.read_bytes(), b"pending")
        self.assertEqual(list(dest.iterdir()), [])
        wal.unlink()
        for consent, code in (([], 2), (["--consent"], 0), (["--consent"], 2)):
            proc = subprocess.run([*cmd, *consent], text=True, capture_output=True, timeout=6)
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertNotIn(str(old), proc.stdout + proc.stderr)
            self.assertEqual((old.read_bytes(), old.stat().st_mtime_ns), original)
            if not consent:
                self.assertEqual(list(dest.iterdir()), [])
        new = dest / old.name
        info = inspect_session(new)
        self.assertEqual((info["snapshot"], info["counts"], info["streams"]), (snapshot, counts, streams))
        self.assertEqual(info["modes"], [[0, "STREET"], [1000000000, "CIRCUIT"]])
        self.assertEqual(info["laps"][0]["end_ns"], 1100000000)
        self.assertEqual(list(read_samples(new, include_missing=True)), [
            Sample("gps", 1, 1, 0, 100, "speed_kmh", "km/h", 50, gps_utc_ns=123),
            Sample("gps", 1, 3, 80000000, 80000100, "speed_kmh", "km/h", None, "lost")])
        # A scalar file can contain incompatible timestamps under one sequence.
        # It has no lossless v2 representation, so no partial DB may be published.
        with closing(sqlite3.connect(old)) as db, db:
            db.execute("INSERT INTO sample VALUES('gps',1,1,0,200,'heading_deg','deg',90,'valid',123)")
            db.execute("UPDATE session SET last_committed_seq=1, counts=?", (json.dumps({"selected": 2}),))
        conflicted = old.read_bytes()
        invalid = self.root / "invalid"
        invalid.mkdir(mode=0o700)
        proc = subprocess.run([*cmd[:-1], invalid, "--consent"], capture_output=True, timeout=6)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(list(invalid.iterdir()), [])
        self.assertEqual(old.read_bytes(), conflicted)

    def test_only_qualified_synthetic_pairs_can_freeze_a_strict_goal_context(self):
        previous = "pair-" + "a" * 32
        context = {"schema": "glt.goal-context/1", "operator": "virtual-driver", "previous": previous,
                   "change": "tyres", "surface": "dry", "aim_sha256": "b" * 64}
        pair = dict(mode="CIRCUIT", analysis_profile="glt.synthetic-pair/1")
        with self.assertRaises(ValueError):
            self.writer(goal_context=context)
        with self.assertRaises(ValueError):
            self.writer(origin="bench", goal_context=context)
        for bad in ({"schema": "unknown"}, {"operator": "other"}, {"previous": "../unsafe"},
                    {"change": "other"}, {"surface": "other"}, {"secret": "hidden"}, {"aim_sha256": None},
                    {"aim_sha256": "C" * 64}, {"previous": None, "aim_sha256": None}, {"previous": "ordinary"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.writer(**pair, goal_context={**context, **bad})
        with self.assertRaises(ValueError):
            self.writer(previous, **pair, goal_context=context)
        initial = {**context, "change": "none", "previous": None, "aim_sha256": None}
        with self.writer("first", **pair, goal_context=initial) as first:
            first.append(speed(1))
        self.assertEqual(inspect_session(first.path)["snapshot"]["goal_context"], initial)
        with self.writer(**pair, goal_context=context) as rec:
            context["surface"] = "wet"
        frozen = inspect_session(rec.path)["snapshot"]["goal_context"]
        self.assertEqual((frozen["previous"], frozen["surface"]), (previous, "dry"))
        with closing(sqlite3.connect(rec.path)) as db, db:
            snapshot = json.loads(db.execute("SELECT snapshot FROM session").fetchone()[0])
            snapshot["goal_context"]["previous"] = "run"
            db.execute("UPDATE session SET snapshot=?", (json.dumps(snapshot),))
        with self.assertRaisesRegex(RecordingError, "corrupt"):
            inspect_session(rec.path)

    def test_interrupted_session_with_invalid_frame_clock_is_not_recovered(self):
        with self.writer() as rec:
            rec.append(speed(1))
        with closing(sqlite3.connect(rec.path)) as db, db:
            db.execute("UPDATE session SET state='recording', reason=NULL")
            db.execute("UPDATE frame SET t_ns='broken'")
        with self.assertRaisesRegex(RecordingError, "corrupt"):
            recover(rec.path)
        with closing(sqlite3.connect(rec.path)) as db:
            self.assertEqual(db.execute("SELECT state FROM session").fetchone(), ("recording",))

    def test_pinned_root_and_frozen_garage_config(self):
        config = {"confirmed": True, "shift": 5700, "coolant": [110, 100, 1000], "oil": [120, 115, 1000],
                  "gps": 0, "obd": 1, "paired": [0, 1], "radio": True}
        identity = self.root.stat().st_dev, self.root.stat().st_ino
        with self.assertRaises(RecordingError):
            self.writer(root_identity=(identity[0], identity[1] + 1))
        self.assertFalse((self.root / "run.sqlite3").exists())
        with self.writer(root_identity=identity, setup_config=config) as rec:
            config["shift"] = 6300
        self.assertEqual(inspect_session(rec.path)["snapshot"]["setup_config"]["shift"], 5700)

    def test_exact_mode_rates_over_five_seconds(self):
        for mode, totals in (("STREET", (5, 5, 10, 1, 1)), ("TOUGE", (50, 50, 50, 5, 5)),
                             ("CIRCUIT", (125, 125, 125, 5, 5))):
            with self.subTest(mode=mode), self.writer(mode, mode=mode) as rec:
                for i in range(125):
                    for device, channel, unit in (("gps", "speed_kmh", "km/h"), ("gps", "lon_g", "g"),
                                                  ("obd", "rpm", "rpm"), ("obd", "coolant_c", "°C"),
                                                  ("obd", "oil_c", "°C")):
                        t = i * 40_000_000
                        rec.append(Sample(device, 1, i + 1, t, t, channel, unit, i))
            rows = list(read_samples(rec.path))
            self.assertEqual(tuple(sum(r.channel == key for r in rows) for key in
                                   ("speed_kmh", "lon_g", "rpm", "coolant_c", "oil_c")), totals)
            saved = [r for r in rows if r.channel == "speed_kmh"]
            self.assertEqual([r.t_ns * (totals[0] // 5) // NS for r in saved], list(range(totals[0])))
            counts = inspect_session(rec.path)["counts"]
            self.assertEqual((counts["received"], counts["selected"], counts["thinned"]),
                             (625, sum(totals), 625 - sum(totals)))

    def test_circuit_keeps_every_rpm_even_above_gps_rate(self):
        with self.writer(mode="CIRCUIT") as rec:
            for i in range(100):
                t = i * 10_000_000
                rec.append(Sample("obd", 1, i, t, t, "rpm", "rpm", 1000 + i))
        self.assertEqual([row.value for row in read_samples(rec.path)], list(range(1000, 1100)))

    def test_bad_rates_and_measurements_are_not_committed(self):
        for rate in (0, -1, True, float("nan"), "UNKNOWN"):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                self.writer(rates={("gps", "speed_kmh"): rate})
        with self.writer() as rec:
            for value in (False, float("inf"), float("nan"), 2**63):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    rec.append(speed(1, value=value))
            rec.append(speed(1, value=0))
        self.assertEqual(list(read_samples(rec.path)), [speed(1, value=0)])

    def test_mode_boundaries_and_sparse_windows_never_invent_samples(self):
        with self.writer() as rec:
            for i, t in enumerate((0, 40_000_000, 3 * NS), 1):
                rec.append(speed(i, t=t))
            rec.set_mode("HISTORY", 3 * NS)
            rec.append(speed(4, t=3 * NS + 40_000_000))
            rec.set_mode("TOUGE", 4 * NS)
            for i in range(25):
                rec.append(speed(5 + i, t=4 * NS + i * 40_000_000))
        rows = list(read_samples(rec.path))
        self.assertEqual([r.seq for r in rows[:2]], [1, 3])
        self.assertEqual(len(rows), 12)
        self.assertEqual(inspect_session(rec.path)["modes"], [[0, "STREET"], [4 * NS, "TOUGE"]])

    def test_custom_overrides_preset_independently_and_off_never_reaches_disk(self):
        rates = {("gps", "speed_kmh"): 2, ("gps", "lon_g"): "OFF", ("obd", "speed_kmh"): "MAX",
                 ("obd", "gear"): "MAX"}
        secret = 91827364501234567
        with self.writer(devices={"gps": "GPS", "second": "GPS", "obd": "OBD"},
                         preset="NORMAL", rates=rates) as rec:
            rates.clear()
            for i in range(25):
                for device in ("gps", "second", "obd"):
                    rec.append(speed(i + 1, device=device))
                t = i * 40_000_000
                rec.append(Sample("obd", 1, i + 1, t, t + 100, "gear", "gear", 3))
                self.assertEqual(rec.append(Sample("gps", 1, i + 1, t, t + 100, "lon_g", "g", secret)), "off")
            rec.flush()
            for path in self.root.iterdir():
                data = path.read_bytes()
                self.assertNotIn(secret.to_bytes(8, "big"), data)
                self.assertNotIn(str(secret).encode(), data)
        rows = list(read_samples(rec.path, include_missing=True))
        self.assertEqual([sum(row.device_id == d for row in rows) for d in ("gps", "second", "obd")],
                         [2, 5, 50])
        self.assertFalse(any(r.channel == "lon_g" for r in rows))
        self.assertEqual(inspect_session(rec.path)["counts"]["off"], 25)

    def test_sensor_quality_gaps_do_not_consume_windows_or_repeat_old_values(self):
        with self.writer() as rec:
            for i, fix in enumerate((False, True), 1):
                result = status(i, gps=GPS(0, fix, Reading(0, i, 5))).speed
                rec.append(speed(i, value=result.value, quality=result.reason or "valid"))
            rec.append(speed(3, value=99, quality="stale"))
            rec.append(speed(4, value=None))
        self.assertEqual([r.value for r in read_samples(rec.path)], [0])
        self.assertEqual([(r.quality, r.value) for r in read_samples(rec.path, include_missing=True)],
                         [("no_fix", None), ("valid", 0), ("stale", None), ("missing", None)])
        self.assertEqual(inspect_session(rec.path)["last_committed_seq"], 2)

    def test_duplicates_gaps_reordering_and_epoch_resets_are_per_stream(self):
        with self.writer(mode="CIRCUIT") as rec:
            outcomes = [rec.append(row) for row in (speed(1), speed(1), speed(4), speed(3),
                        speed(5, t=80_000_000), speed(2, device="obd"), speed(1, epoch=2), speed(6))]
        self.assertEqual(outcomes, ["selected", "duplicate", "selected", "out_of_order",
                                    "out_of_order", "selected", "selected", "out_of_order"])
        self.assertEqual([(r.epoch, r.seq) for r in read_samples(rec.path)], [(1, 1), (1, 2), (1, 4), (2, 1)])
        session = inspect_session(rec.path)
        self.assertEqual(session["counts"]["input_gaps"], 2)
        self.assertEqual(session["last_committed_seq"], 1)
        self.assertEqual({s["device_id"]: s["last_committed_seq"] for s in session["streams"]},
                         {"gps": 1, "obd": 2})

    def test_periodic_commit_idle_tick_and_bounded_batch(self):
        with self.writer(mode="CIRCUIT", rates={("gps", "speed_kmh"): "MAX"}) as rec:
            for seq in range(1, 27):
                rec.append(speed(seq))
            self.assertEqual(rec.last_committed_seq, 25)
            rec.tick(2 * NS + 100)
            self.assertEqual(rec.last_committed_seq, 26)
            for seq in range(27, 1051):
                rec.append(speed(seq, t=2 * NS + seq))
            self.assertGreater(rec.last_committed_seq, 26)
        self.assertEqual(inspect_session(rec.path)["last_committed_seq"], 1050)

    def test_synthetic_comparison_is_explicit_and_keeps_lap_bounds(self):
        profile = "glt.synthetic-pair/1"
        with self.assertRaises(ValueError):
            self.writer(analysis_profile=profile)
        with self.writer(mode="CIRCUIT", analysis_profile=profile) as rec:
            with self.assertRaises(ValueError):
                rec.start_lap(1)
            rec.start_lap(1, epoch=2, start_ns=100)
            for end in (None, 100, 99):
                with self.assertRaises(ValueError):
                    rec.finish_lap(end_ns=end)
            rec.finish_lap(end_ns=200)
            rec.start_lap(2, epoch=2, start_ns=200)
        info = inspect_session(rec.path)
        self.assertEqual(info["snapshot"]["analysis_profile"], profile)
        first, uncompleted = info["laps"]
        self.assertEqual((first["epoch"], first["start_ns"], first["end_ns"]), (2, 100, 200))
        self.assertEqual((uncompleted["start_ns"], uncompleted["end_ns"], uncompleted["status"]),
                         (200, None, "INVALID"))

    def test_normal_power_loss_notification_is_not_an_unclean_recovery(self):
        rec = self.writer(mode="CIRCUIT")
        rec.start_lap(1)
        rec.append(speed(1))
        rec.finish_lap()
        rec.start_lap(2)
        rec.append(speed(2))
        rec.close(reason="power_loss")
        info = recover(rec.path)
        self.assertEqual((info["state"], info["reason"], info["last_committed_seq"]), ("closed", "power_loss", 2))
        self.assertEqual([lap["status"] for lap in info["laps"]], ["COMPLETE", "INVALID"])

    def test_forced_exit_before_or_during_commit_preserves_only_confirmed_wal(self):
        script = '''
from glt.recording import Recorder, Sample
from pathlib import Path
import os, sys
rec = Recorder(Path(sys.argv[1]), sys.argv[2], vehicle_id='car', devices={'gps':'GPS'},
               setup_revision=1, mode='CIRCUIT')
rec.start_lap(1)
for seq in range(1, 31):
    t = (seq - 1) * 40_000_000
    rec.append(Sample('gps', 1, seq, t, t, 'speed_kmh', 'km/h', seq))
assert rec.last_committed_seq == 25
if sys.argv[2] == 'during':
    def cut(sql):
        if sql == 'COMMIT':
            os._exit(23)
    rec._db.set_trace_callback(cut)
    rec.flush()
    sys.exit(99)
os._exit(23)
'''
        for phase in ("before", "during"):
            with self.subTest(phase=phase):
                proc = subprocess.run([sys.executable, "-c", script, self.root, phase], timeout=5)
                self.assertEqual(proc.returncode, 23)
                path = self.root / f"{phase}.sqlite3"
                self.assertGreater(Path(str(path) + "-wal").stat().st_size, 32)
                with self.assertRaisesRegex(RecordingError, "needs_recovery"):
                    list(read_samples(path))
                result = recover(path)
                self.assertEqual((result["state"], result["last_committed_seq"]), ("recovered", 25))
                self.assertEqual(result["laps"], [{"no": 1, "status": "INVALID", "reason": "interrupted"}])
                self.assertEqual(recover(path), result)
                self.assertEqual([r.seq for r in read_samples(path)], list(range(1, 26)))

    def test_live_writer_excludes_concurrent_recovery_even_between_transactions(self):
        script = '''
from pathlib import Path
import sys
from glt.recording import recover, RecordingError
try:
    recover(Path(sys.argv[1]))
except RecordingError as e:
    print(e.reason)
'''
        with self.writer(mode="CIRCUIT") as rec:
            rec.append(speed(1))
            rec.flush()
            self.assertEqual(rec._db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(rec._db.execute("PRAGMA synchronous").fetchone()[0], 2)
            proc = subprocess.run([sys.executable, "-c", script, rec.path], text=True,
                                  capture_output=True, timeout=5, check=True)
            self.assertEqual(proc.stdout.strip(), "busy")
            with self.assertRaisesRegex(RecordingError, "busy"):
                recover(rec.path)
            rec.append(speed(2))
        self.assertEqual([row.seq for row in read_samples(rec.path)], [1, 2])

    def test_explicit_location_only_no_symlinks_readonly_or_overwrite(self):
        self.root /= "chosen"
        with self.assertRaisesRegex(RecordingError, "missing"):
            self.writer()
        self.assertFalse(self.root.exists())
        actual = self.root.parent / "actual"
        actual.mkdir(mode=0o700)
        self.root.symlink_to(actual, target_is_directory=True)
        with self.assertRaisesRegex(RecordingError, "mismatch"):
            self.writer()
        self.assertEqual(list(actual.iterdir()), [])
        self.root = actual
        actual.chmod(0o555)
        try:
            with self.assertRaisesRegex(RecordingError, "readonly"):
                self.writer()
        finally:
            actual.chmod(0o700)
        with self.assertRaises(ValueError):
            self.writer("../escape")
        with self.assertRaises(ValueError):
            self.writer(origin="live")
        for suffix in ("", "-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                existing = actual / ("run.sqlite3" + suffix)
                private_file(existing, b"other")
                with self.assertRaises(RecordingError):
                    self.writer()
                self.assertEqual(list(actual.iterdir()), [existing])
                self.assertEqual(existing.read_bytes(), b"other")
                existing.unlink()
        dangling = actual / "run.sqlite3-wal"
        dangling.symlink_to(actual / "absent")
        with self.assertRaises(RecordingError):
            self.writer()
        self.assertTrue(dangling.is_symlink())
        self.assertFalse((actual / "absent").exists())

    def test_writable_shared_directory_cannot_be_used_as_a_private_library(self):
        self.root.chmod(0o777)
        try:
            with self.assertRaisesRegex(RecordingError, "mismatch"):
                self.writer()
            self.assertEqual(list(self.root.iterdir()), [])
        finally:
            self.root.chmod(0o700)

    def test_inspection_does_not_write_and_recovery_refuses_a_foreign_sidecar(self):
        with self.writer() as rec:
            rec.append(speed(1))
        self.assertEqual(list(read_samples(rec.path)), [speed(1)])
        self.assertEqual(list(self.root.iterdir()), [rec.path])
        wal = Path(str(rec.path) + "-wal")
        private_file(wal, b"other data")
        with self.assertRaises(RecordingError):
            recover(rec.path)
        self.assertEqual(wal.read_bytes(), b"other data")

    def test_replacement_of_file_or_directory_is_terminal_without_fallback(self):
        parent = self.root
        for where in ("database", "directory"):
            with self.subTest(where=where):
                self.root = parent / where
                self.root.mkdir(mode=0o700)
                rec = self.writer(mode="CIRCUIT")
                rec.append(speed(1))
                rec.flush()
                rec.append(speed(2))
                if where == "database":
                    rec.path.rename(self.root / "old")
                else:
                    self.root.rename(parent / "gone")
                    self.root.mkdir(mode=0o700)
                private_file(rec.path, b"replacement")
                with self.assertRaisesRegex(RecordingError, "mismatch") as caught:
                    rec.flush()
                self.assertEqual(caught.exception.last_committed_seq, 1)
                self.assertEqual(rec.path.read_bytes(), b"replacement")
                with self.assertRaises(RecordingError):
                    rec.append(speed(3))

    def test_real_sqlite_full_rolls_back_without_resuming(self):
        rec = self.writer(mode="CIRCUIT")
        rec.append(speed(1))
        rec.flush()
        pages = rec._db.execute("PRAGMA page_count").fetchone()[0]
        rec._db.execute(f"PRAGMA max_page_count={pages}")
        with self.assertRaisesRegex(RecordingError, "full") as caught:
            for seq in range(2, 401):
                t = seq * 1_000_000
                rec.append(Sample("obd", 1, seq, t, t, "rpm", "rpm", 1200))
            rec.flush()
        self.assertEqual(caught.exception.last_committed_seq, 1)
        with self.assertRaises(RecordingError):
            rec.flush()
        self.assertEqual(recover(rec.path)["last_committed_seq"], 1)
        self.assertEqual(list(read_samples(rec.path)), [speed(1)])

    def test_invalid_device_cannot_promote_interrupted_session_to_recovered(self):
        with self.writer() as rec:
            rec.append(speed(1))
        snapshot = inspect_session(rec.path)["snapshot"]
        snapshot["devices"]["gps"] = "unknown"
        db = sqlite3.connect(rec.path)
        with db:
            db.execute("UPDATE session SET state='recording', reason=NULL, snapshot=?", (json.dumps(snapshot),))
        db.close()
        with self.assertRaisesRegex(RecordingError, "corrupt"):
            recover(rec.path)
        with self.assertRaisesRegex(RecordingError, "corrupt"):
            inspect_session(rec.path)
        db = sqlite3.connect(rec.path)
        state = db.execute("SELECT state, reason FROM session").fetchone()
        db.close()
        self.assertEqual(state, ("recording", None))

    def test_unknown_schema_corruption_and_inconsistent_commit_are_isolated(self):
        with self.writer("good") as good:
            good.append(speed(1))
        for name, mutation in (("newer", "PRAGMA user_version = 42"),
                               ("extra", "CREATE TABLE unknown(x)"),
                               ("permissions", '''UPDATE session SET snapshot='{"permission":"send"}' '''),
                               ("tampered", "UPDATE session SET last_committed_seq = 42")):
            with self.writer(name) as rec:
                rec.append(speed(1))
            db = sqlite3.connect(rec.path)
            with db:
                db.execute(mutation)
            db.close()
            original = rec.path.read_bytes()
            with self.assertRaisesRegex(RecordingError, "unsupported|corrupt"):
                recover(rec.path)
            self.assertEqual(rec.path.read_bytes(), original)
        broken = self.root / "broken.sqlite3"
        private_file(broken, b"not a database")
        with self.assertRaisesRegex(RecordingError, "corrupt"):
            recover(broken)
        self.assertEqual(broken.read_bytes(), b"not a database")
        self.assertEqual(list(read_samples(good.path)), [speed(1)])
