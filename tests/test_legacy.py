# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from glt.legacy import main, replay


FIXTURE = Path(__file__).parent / "fixtures" / "legacy"
CSV = FIXTURE / "racebox-demo.csv"
FIRST = CSV.with_suffix(".vbo")
SECOND = CSV.with_suffix(".20000102.vbo")
LAPS = CSV.with_suffix(".laps.csv")
OBD = CSV.with_suffix(".obd.csv")


def run_cli(*args):
    output = io.StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        code = main([str(arg) for arg in args])
    return code, output.getvalue()


class LegacyTest(unittest.TestCase):
    def test_split_midnight_uses_gps_not_receive_time_or_argument_order(self):
        a, b, lost = replay([SECOND, CSV, FIRST], consent=True)
        self.assertEqual((a.reason, b.reason, lost.reason), ("matched", "matched", "no_fix"))
        self.assertEqual(b.vbo.gps_utc, datetime(2000, 1, 2, 0, 0, 0, 30000, UTC))
        self.assertEqual(b.csv.gps_utc - a.csv.gps_utc, timedelta(milliseconds=40))
        self.assertEqual(b.csv.received_utc - a.csv.received_utc, timedelta(milliseconds=10))
        self.assertEqual(a.csv.itow_ms, 12990)
        self.assertEqual((a.vbo.lat_deg, a.vbo.lon_deg), (-1.25, 2.5))
        self.assertAlmostEqual(b.vbo.lon_deg, 2.5000001)
        self.assertEqual((b.csv.speed_kmh, b.vbo.speed_kmh), (1.2346, 1.235))
        self.assertIsNone(lost.csv.gps_utc)
        self.assertIsNone(lost.csv.speed_kmh)
        self.assertIsNone(lost.vbo)

    def test_csv_only_streams_and_never_fills_gps_or_skips_bad_clock_rows(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / CSV.name
            path.write_text(CSV.read_text().replace("2000-01-02 00:00:00.030000+00:00", "") + "broken\n")
            rows = replay([path], consent=True)
            self.assertEqual(next(rows).reason, "csv_only")
            missing = next(rows)
            self.assertEqual(missing.reason, "missing_gps_utc")
            self.assertIsNone(missing.csv.gps_utc)
            self.assertEqual(next(rows).reason, "no_fix")
            with self.assertRaises(ValueError):
                next(rows)

    def test_incomplete_3d_positions_do_not_contribute_to_csv_only_spans(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / CSV.name
            header, a, b, _ = CSV.read_text().splitlines()
            path.write_text("\n".join((header, a.replace(",-1.25,", ",,"), b.replace(",2.5000001,", ",,"))))
            code, output = run_cli("--consent", path)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output), {"counts": {"missing_position": 2}})

    def test_incomplete_3d_rows_neither_consume_vbo_nor_advance_the_clock(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            header, a, b, _ = CSV.read_text().splitlines()
            later_missing_lon = b.replace(",2.5000001,", ",,")
            missing_speed = a.replace(",0.0,", ",,")
            (folder / CSV.name).write_text("\n".join((header, later_missing_lon, missing_speed, a, b)))
            for path in (FIRST, SECOND):
                (folder / path.name).write_bytes(path.read_bytes())
            rows = replay(folder.iterdir(), consent=True)
            self.assertEqual([row.reason for row in rows],
                             ["missing_position", "missing_speed", "matched", "matched"])

    def test_writer_truncates_not_rounds_and_filters_nonincreasing_3d_fixes(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / CSV.name
            header, a, b, lost = CSV.read_text().replace(".990000+", ".990999+").splitlines()
            path.write_text("\n".join((header, a, a, b.replace("3D", "2D"), b, a, lost)))
            for vbo in (FIRST, SECOND):
                (Path(tmp) / vbo.name).write_bytes(vbo.read_bytes())
            rows = replay(Path(tmp).iterdir(), consent=True)
            self.assertEqual([row.reason for row in rows], [
                "matched", "non_increasing_gps_utc", "not_3d", "matched",
                "non_increasing_gps_utc", "no_fix",
            ])

    def test_missing_extra_or_different_vbo_points_do_not_shift_subsequent_matches(self):
        for old, new, reasons in (
            ("235959.990", "235959.989", ["unmatched_vbo_time", "missing_vbo_time"]),
            ("-00150.000000", "+00150.000000", ["position_mismatch"]),
            (" 0.000 ", " 4.000 ", ["speed_mismatch"]),
        ):
            with self.subTest(new=new), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / CSV.name).write_bytes(CSV.read_bytes())
                (folder / FIRST.name).write_text(FIRST.read_text().replace(old, new))
                (folder / SECOND.name).write_bytes(SECOND.read_bytes())
                rows = replay(folder.iterdir(), consent=True)
                self.assertEqual([r.reason for r in rows], reasons + ["matched", "no_fix"])
                self.assertEqual(run_cli("--consent", *folder.iterdir())[0], 1)

    def test_inconsistent_split_date_and_mixed_sessions_are_rejected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / CSV.name
            path.write_bytes(CSV.read_bytes())
            wrong = path.with_suffix(".20000103.vbo")
            wrong.write_bytes(SECOND.read_bytes())
            with self.assertRaisesRegex(ValueError, "vbo_date_mismatch"):
                list(replay([path, wrong], consent=True))
            code, message = run_cli("--consent", path, wrong)
            self.assertEqual(code, 2)
            self.assertIn("vbo_date_mismatch", message)
            self.assertNotIn("20000103", message)
            other = Path(tmp) / "racebox-other.vbo"
            other.write_bytes(FIRST.read_bytes())
            for paths in ([path, other], [CSV, wrong], [CSV, CSV]):
                with self.assertRaises(ValueError):
                    list(replay(paths, consent=True))

    def test_blank_lap_is_invalid_and_sparse_obd_is_receive_only(self):
        *_, rpm, speed, reference, invalid = replay([CSV, LAPS, OBD], consent=True)
        self.assertEqual(rpm.values, {"rpm": 750})
        self.assertEqual(speed.values, {"speed_kmh": 0})
        self.assertEqual(speed.received_utc, datetime(2000, 1, 2, 0, 0, 0, 130000, UTC))
        self.assertEqual((reference.reason, reference.time_s), ("reference_lap", 42.375))
        self.assertEqual((invalid.reason, invalid.time_s), ("invalid_lap", None))
        self.assertEqual(invalid.sectors_s, (20.5, None))

    def test_lap_headers_must_identify_consecutive_sectors_in_writer_order(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / CSV.name
            source.write_bytes(CSV.read_bytes())
            laps = Path(tmp) / LAPS.name
            for header in ("lap,time_s,sector_2_s,sector_1_s", "lap,time_s,sector_1_s,sector_3_s",
                           "lap,time_s,sector_1_s,extra", "lap,time_s,sector_1_s,sector_1_s",
                           "lap,time_s"):
                with self.subTest(header=header):
                    laps.write_text(header + "\n" + ("1,15\n" if header == "lap,time_s" else "1,15,5,10\n"))
                    with self.assertRaises(ValueError):
                        list(replay([source, laps], consent=True))

    def test_blank_sector_invalidates_even_a_lap_with_elapsed_time(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / CSV.name
            source.write_bytes(CSV.read_bytes())
            laps = Path(tmp) / LAPS.name
            laps.write_text("lap,time_s,sector_1_s,sector_2_s\n1,30,,20\n2,,,\n")
            *_, partial, blank = replay([source, laps], consent=True)
            self.assertEqual((partial.reason, partial.sectors_s), ("invalid_lap", (None, 20)))
            self.assertEqual((blank.reason, blank.sectors_s), ("invalid_lap", (None, None)))

    def test_attachments_are_not_sources_even_when_a_sibling_csv_exists(self):
        rows = replay([OBD, FIRST, LAPS], consent=True)
        self.assertCountEqual([row.reason for row in rows], ["orphan_obd", "orphan_vbo", "orphan_laps"])
        self.assertEqual(run_cli("--consent", FIRST)[0], 1)

    def test_consent_is_per_invocation_and_errors_do_not_echo_private_data(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "racebox-sensitive.csv"
            with self.assertRaises(PermissionError):
                list(replay([path]))
            for bad in ("sensitive", "nan", "91"):
                path.write_text(CSV.read_text().replace("-1.25", bad))
                for args in ([path], ["--consent", path], ["--cons", path], [f"--consent={path}"]):
                    code, message = run_cli(*args)
                    self.assertEqual(code, 2)
                    self.assertNotIn("sensitive", message)
                    self.assertNotIn("2000-01", message)

    def test_cli_redacts_and_does_not_modify_inputs(self):
        files = [CSV, FIRST, SECOND, LAPS, OBD]
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}
        code, output = run_cli("--consent", *files)
        self.assertEqual(code, 0)
        summary = json.loads(output)
        self.assertEqual(summary["counts"], {"matched": 2, "no_fix": 1, "obd": 2,
                                             "reference_lap": 1, "invalid_lap": 1})
        self.assertEqual((summary["gps_span_us"], summary["received_span_us"]), (40000, 10000))
        for private in ("demo", "2000", "-1.25", "2.5000001", "42.375", "750"):
            self.assertNotIn(private, output)
        self.assertEqual({p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}, before)
