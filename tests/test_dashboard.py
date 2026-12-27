# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import closing
from html.parser import HTMLParser
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.dashboard import render_dashboard, write_dashboard
from glt.lap_session import record_demo


class Document(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.payload = None
        self.in_data = False
        self.external = []
        self.policy = {}
        self.feed(page.read_text(encoding="utf-8") if isinstance(page, Path) else page)

    def handle_starttag(self, tag, attrs):
        if tag == "meta" and dict(attrs).get("http-equiv") == "Content-Security-Policy":
            for directive in dict(attrs)["content"].split(";"):
                if directive.strip():
                    key, *values = directive.split()
                    self.policy[key] = values
        self.in_data = tag == "script" and dict(attrs).get("type") == "application/json"
        self.external.extend(val for key, val in attrs if key in {"src", "href"})

    def handle_data(self, data):
        if self.in_data:
            self.payload = json.loads(data)
            self.in_data = False


class DashboardTests(unittest.TestCase):
    def test_workbench_only_allows_same_origin_and_starts_with_sample_not_disk(self):
        local = Document(render_dashboard(workbench=True))
        static = Document(render_dashboard())
        for page in (local, static):
            self.assertEqual(page.external, [])
            self.assertEqual(page.policy["default-src"], ["'none'"])
        self.assertEqual(local.policy["connect-src"], ["'self'"])
        self.assertEqual(static.policy.get("connect-src", static.policy["default-src"]), ["'none'"])
        self.assertFalse(local.payload["archive"]["logged"])
        self.assertEqual(local.payload["archive"], static.payload["archive"])
        with TemporaryDirectory() as directory:
            pair = record_demo(Path(directory).resolve())
            with self.assertRaises(ValueError):
                render_dashboard(workbench=True, archive=pair, consent=True)

    def test_export_is_offline_and_lap_clock_keeps_running_under_result(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "dash.html")
            result = subprocess.run([sys.executable, "-m", "glt.dashboard", "--demo", "--output", path],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            page = Document(path)
        self.assertEqual(page.external, [])
        street, circuit = page.payload["street"], page.payload["circuit"]
        step = page.payload["step_ms"]
        self.assertEqual(step, 100)
        self.assertNotIn("finish_ms", street)
        self.assertIn(None, street["gear"])
        results = circuit["finish_ms"]
        first = next(i for i, t in enumerate(results) if t is not None)
        end = first + 5000 // step
        self.assertEqual(results[first:end], [results[first]] * 50)
        self.assertIsNone(results[end])
        self.assertEqual(circuit["elapsed_ms"][end] - circuit["elapsed_ms"][first], 5000)
        self.assertEqual(circuit["lap"][first], circuit["lap"][first - 1] + 1)
        self.assertNotIn(None, circuit["splits_ms"][end - 1])
        self.assertEqual(circuit["splits_ms"][end], [None] * 3)
        self.assertEqual(circuit["sector"][first], 1)
        # Displayed split operands can lose a millisecond. The finish card
        # must match the archive's unrounded comparison until the card clears.
        findings = page.payload["archive"]["findings"]
        report = next(row for row in findings if row["selected"]["lap"] == 4 and row["sector"] == 1)
        elapsed = round(report["delta_ns"] / 1_000_000)
        deltas = circuit["sector_deltas_ms"]
        self.assertEqual(elapsed, 1470)
        self.assertEqual(deltas[circuit["sector"].index(2)], [elapsed, None, None])
        self.assertEqual(deltas[end - 1][0], elapsed)
        self.assertEqual(deltas[end], [None] * 3)

    def test_source_profiles_keep_independent_speed_and_measurement_gaps(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "profiles.html")
            write_dashboard(path)
            data = Document(path).payload

        def profile(name):
            columns = data["street"].copy()
            for field, ref in data["profiles"][name].items():
                columns[field] = data["changes"][ref]
            return columns

        gps, obd = profile("gps"), profile("obd")
        unknown, none = profile("both_unknown"), profile("off")
        loss, assumed_ambient, estimated_fuel = 150, 100, 510
        self.assertEqual(gps["fix"][loss], 0)
        self.assertIsNone(gps["speed_kmh"][loss])
        self.assertIsNone(gps["rpm"][assumed_ambient])
        self.assertIsNone(obd["fix"][loss])
        self.assertIsNotNone(obd["speed_kmh"][loss])
        self.assertIsNone(obd["lat_g"][loss])
        self.assertIsNone(none["speed_kmh"][loss])
        self.assertIsNone(none["distance_km"][loss])
        self.assertIsNone(unknown["gear"][estimated_fuel])
        self.assertIsNone(unknown["fuel_lph"][estimated_fuel])
        self.assertIsNone(unknown["boost_bar"][assumed_ambient])
        self.assertGreater(data["street"]["fuel_lph"][estimated_fuel], 0)
        self.assertIsNotNone(data["street"]["gear"][estimated_fuel])

    def test_embedded_map_and_lap_history_match_the_finish_and_reference(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "circuit.html")
            write_dashboard(path)
            data = Document(path).payload
        track, replay = data["track"], data["circuit"]
        finish = next(i for i, t in enumerate(replay["finish_ms"]) if t is not None)
        laps = {lap["lap"]: lap for lap in track["laps"]}
        completed = laps[replay["lap"][finish] - 1]
        self.assertEqual(completed["duration_ms"], replay["finish_ms"][finish])
        self.assertEqual(completed["splits_ms"], replay["splits_ms"][finish])
        self.assertEqual(laps[replay["lap"][0] - 1]["duration_ms"], replay["previous_ms"][0])
        self.assertEqual(len(replay["reference_distance_m"]), len(replay["elapsed_ms"]))
        self.assertLessEqual(max(v for v in replay["distance_m"] if v is not None), track["length_m"])

    def test_route_has_no_lap_timing_or_positions_during_gps_loss(self):
        with TemporaryDirectory() as directory:
            output = Path(directory, "route.html")
            write_dashboard(output)
            routes = Document(output).payload["routes"]
        self.assertNotEqual(routes[0]["line"], routes[1]["line"])
        for trip in routes:
            self._check_public_route(trip["frames"])

    def _check_public_route(self, route):
        self.assertTrue(route.keys().isdisjoint({"delta_ms", "lap", "finish_ms", "predicted_ms"}))
        gap = route["fix"].index(0)
        restored = route["fix"].index(3, gap)
        for key in ("route_m", "x_m", "y_m", "grade_pct", "altitude_m"):
            self.assertEqual(route[key][gap:restored], [None] * (restored - gap))
        self.assertIsNotNone(route["speed_kmh"][gap])
        self.assertEqual(route["observed_m"][restored], route["observed_m"][gap - 1])
        self.assertIsNone(route["grade_pct"][restored])

    def test_archive_requires_explicit_consent_and_a_qualified_closed_pair(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            output = folder / "out.html"
            invalid = folder / "private-name.sqlite3"
            invalid.touch(mode=0o600)
            invalid.write_bytes(b"not a GLT session")
            session = record_demo(folder)

            def reject(*flags):
                result = subprocess.run([sys.executable, "-m", "glt.dashboard", "--demo", *flags,
                                         "--output", output], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn(str(folder), result.stderr)
                self.assertFalse(output.exists())

            reject("--archive", session)  # A fully valid pair still requires fresh consent.
            reject("--consent")
            reject("--archive", invalid, "--consent")
            reject("--archive", folder / "absent.sqlite3", "--consent")
            with closing(sqlite3.connect(session)) as db, db:
                db.execute("UPDATE session SET state='recovered', reason='interrupted'")
            reject("--archive", session, "--consent")

    def test_archive_exports_saved_measurements_only_in_history(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            session = record_demo(folder)
            saved, sample = folder / "saved.html", folder / "sample.html"
            write_dashboard(sample)
            defaults = Document(sample).payload

            def export(output):
                before = session.read_bytes()
                result = subprocess.run([sys.executable, "-m", "glt.dashboard", "--demo", "--archive",
                                         session, "--consent", "--output", output], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(session.read_bytes(), before)
                self.assertNotIn(session.stem, output.read_text(encoding="utf-8"))
                self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
                return Document(output).payload

            from_disk = export(saved)
            self.assertTrue(from_disk["archive"]["logged"])
            self.assertFalse(defaults["archive"]["logged"])
            self.assertEqual(from_disk["archive"]["laps"], defaults["archive"]["laps"])
            with closing(sqlite3.connect(session)) as db, db:
                db.execute("UPDATE sample SET raw=159.125 WHERE rowid=(SELECT MAX(s.rowid) "
                           "FROM sample s JOIN channel c ON s.channel=c.id WHERE c.key='speed_kmh')")
            variant = export(folder / "changed.html")
            speed = variant["archive"]["laps"][0]["channels"]["speed_kmh"]
            self.assertEqual(speed["stats"]["maximum"], 159.125)
            self.assertEqual(speed["runs"][-1][-1][1], 159.125)
            self.assertEqual(variant["circuit"], defaults["circuit"])
            self.assertEqual(variant["track"], defaults["track"])

    def test_storage_counts_actual_chart_readings_and_uncovered_channel_time(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory).resolve()
            sample, saved = folder / "sample.html", folder / "archive.html"
            write_dashboard(sample)
            original = Document(sample).payload["archive"]["storage"]
            session = record_demo(folder)
            with closing(sqlite3.connect(session)) as db, db:
                # The last IMU frame ends 10 ms early for all three G channels.
                db.execute("UPDATE frame SET t_ns=t_ns-10000000 WHERE id=(SELECT MAX(f.id) "
                           "FROM frame f JOIN device d ON f.device=d.id WHERE d.name='imu')")
                count, = db.execute("SELECT COUNT(*) FROM sample s JOIN channel c ON s.channel=c.id "
                                    "WHERE s.raw IS NOT NULL AND c.key!='distance_m'").fetchone()
            write_dashboard(saved, archive=session, consent=True)
            updated = Document(saved).payload["archive"]["storage"]
            self.assertEqual(sum(row["points"] for row in updated), count)
            self.assertEqual(updated[0]["missing_ns"] - original[0]["missing_ns"], 3 * 10_000_000)
            self.assertLess(updated[0]["points"], updated[1]["points"])  # boost gap on lap 4
            self.assertEqual(updated[1]["missing_ns"], 0)
            self.assertEqual(updated[1], original[1])

    def test_rejects_existing_files_links_non_html_and_implicit_demo(self):
        with TemporaryDirectory() as directory:
            target = Path(directory, "original.html")
            target.write_text("keep", encoding="utf-8")
            link = Path(directory, "link.htm")
            link.symlink_to(target)
            fresh = Path(directory, "fresh.html")
            wrong = Path(directory, "dash.csv")
            for path, flags in ((target, ["--demo"]), (link, ["--demo"]), (wrong, ["--demo"]), (fresh, [])):
                with self.subTest(path=path):
                    result = subprocess.run([sys.executable, "-m", "glt.dashboard", *flags, "--output", path],
                                            capture_output=True)
                    self.assertEqual(result.returncode, 2)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")
            self.assertTrue(link.is_symlink())
            self.assertFalse(fresh.exists())
            self.assertFalse(wrong.exists())
