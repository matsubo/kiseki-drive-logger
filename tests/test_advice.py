# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.advice import findings, handoff
from glt.analysis import Lap, Sample, Series
from glt.history import demo_archive
from glt.lap_session import record_demo


S = 1_000_000_000


def pair():
    def channel(points):
        return Series((Sample(t*S, value, source="private-source") for t, value in points), 20*S)

    def lap(number, duration, distance, minimum):
        return Lap(number, duration*S, {
            "distance_m": channel(distance),
            "speed_kmh": channel([(0, 70), (8, 10), (12, 80), (13, minimum), (18, minimum),
                                   (21, 90), (22, 90), (23, 35), (30, 30), (duration, 80)])}, synthetic=True)

    return (lap(8317, 34, [(0, 0), (10, 500), (14, 700), (18, 900), (22, 1200), (34, 1800)], 55),
            lap(8316, 35, [(0, 0), (9, 600), (18, 1100), (24, 1300), (35, 1800)], 47))


class FindingTests(unittest.TestCase):
    def test_sector_boundaries_use_each_clock_and_minima_are_observations(self):
        archive = demo_archive(pair())
        rows = archive["findings"]
        self.assertEqual([(row["selected"]["lap"], row["sector"]) for row in rows],
                         [(n, k) for n in (8317, 8316) for k in (1, 2, 3)])
        row = rows[1]
        self.assertEqual(row["bounds_m"], [600, 1200])
        self.assertEqual(row["delta_ns"], -2*S)
        for ref, start, end, speed in ((row["selected"], 12, 22, 55), (row["reference"], 9, 21, 47)):
            self.assertEqual((ref["start_ns"], ref["end_ns"]), (start*S, end*S))
            self.assertEqual((ref["minimum_ns"], ref["minimum_kmh"]), (13*S, speed))
        self.assertEqual(rows[4]["delta_ns"], 2*S)
        self.assertEqual(rows[4]["selected"], row["reference"])
        for finding in rows:
            for ref in (finding["selected"], finding["reference"]):
                lap = next(lap for lap in archive["laps"] if lap["number"] == ref["lap"])
                self.assertEqual(ref["lap_duration_ns"], lap["duration_ns"])
                self.assertTrue(0 <= ref["start_ns"] <= ref["minimum_ns"] <= ref["end_ns"] <= lap["duration_ns"])
                runs = lap["channels"][finding["channel"]]["runs"]
                self.assertTrue(any([ref["minimum_ns"], ref["minimum_kmh"]] in run for run in runs))

    def test_interior_gaps_in_either_lap_are_not_hidden_by_valid_gates(self):
        for name, index, change in (("distance_m", 0, {"value": None}),
                                    ("speed_kmh", 1, {"quality": "missing"}),
                                    ("speed_kmh", 0, {"epoch": 7}),
                                    ("speed_kmh", 1, {"source": "other"})):
            laps = pair()
            series = laps[index].channels[name]
            laps[index].channels[name] = Series(
                (replace(p, **change) if p.t_ns == 18*S else p for p in series.samples), series.max_gap_ns)
            self.assertEqual([r["sector"] for r in findings(laps)], [1, 3, 1, 3])
            with self.assertRaises(ValueError):
                handoff(laps, sector=2)

    def test_missing_or_ambiguous_laps_are_not_replaced(self):
        a, b = pair()
        for other in (replace(b, number=a.number), replace(b, synthetic=False), replace(b, channels={}),
                      replace(b, duration_ns=40*S)):
            self.assertEqual(findings((a, other)), [])
        with self.assertRaises(ValueError):
            handoff((a, b), lap=42)
        with self.assertRaises(ValueError):
            handoff((a, b), question="print field names")

    def test_only_request_local_aliases_and_selected_sector_values_leave_the_graph(self):
        laps = pair()
        packet = handoff(laps, sector=2)
        self.assertEqual(set(packet), {"question", "aggregates"})
        self.assertEqual(packet["aggregates"], {
            "selected": {"duration_s": 10, "minimum_speed_kmh": 55},
            "reference": {"duration_s": 12, "minimum_speed_kmh": 47},
            "selected_minus_reference": {"duration_s": -2, "minimum_speed_kmh": 8},
        })
        for token in ("8317", "8316", "private-source", "_ns", "bounds_m", "start", "2025-"):
            self.assertNotIn(token, json.dumps(packet))
        swapped = handoff(laps, lap=8316, sector=2, question="limits")
        self.assertNotEqual(swapped["question"], packet["question"])
        self.assertEqual(swapped["aggregates"]["selected"], packet["aggregates"]["reference"])


class HandoffCommandTests(unittest.TestCase):
    def cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, "-m", "glt.advice", *args], text=True, capture_output=True,
                              umask=0o002)
        self.assertEqual(proc.returncode, status, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def test_preview_and_reopened_consent_file_are_identical_and_private(self):
        options = ("--sector", "2", "--lap", "4", "--question", "limits")
        preview = self.cli("--demo", *options)
        self.assertIn("Claude Code", preview.stderr)
        self.assertIn("not sent", preview.stderr)
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            session = record_demo(root)
            dest = root / "new.json"
            self.cli("--session", session, *options, "--output", dest, "--consent")
            self.assertEqual(dest.read_text(), preview.stdout)
            self.assertNotIn(session.stem, preview.stdout)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
            self.assertEqual(set(root.iterdir()), {session, dest})
            self.assertAlmostEqual(json.loads(preview.stdout)["aggregates"]["selected"]["duration_s"],
                                   26.206, places=3)

    def test_consent_scope_and_file_creation_fail_closed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            target = root / "existing"
            target.write_text("unchanged")
            fresh = root / "fresh"
            link = root / "link"
            link.symlink_to(fresh)
            for args in (("--demo", "--consent"), ("--demo", "--output", fresh),
                         ("--demo", "--consent", "--output", target), ("--demo", "--consent", "--output", link),
                         ("--demo", "--lap", "12"), ("--demo", "--sector", "0"), ("--demo", "--question", "unknown"),
                         ("--session", target, "--output", fresh, "--consent"), ("--output", fresh, "--consent")):
                self.assertEqual(self.cli(*args, status=2).stdout, "")
            self.assertEqual(target.read_text(), "unchanged")
            self.assertFalse(fresh.exists())
