# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import json
import math
import os
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch

from dm_cameras import (
    CameraAlerts, CameraBeeps, CameraLights, SCREEN_MAX_HZ, STEADY_M, STROBE_MAX_HZ,
    beep_interval, flash_period, speeding, strobe_hz,
)

NORTH = lambda metres: 35 - metres / 111195  # A fix this far south of a camera at 35° N, 139° E.


class CameraTests(unittest.TestCase):
    def alerts(self, *cameras):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cameras.json"
            path.write_text(json.dumps({"cameras": cameras}))
            return CameraAlerts(path)

    def street(self):
        """The app on STREET with a 3D fix, without network or sensors."""
        import pygame
        from drive_mode_ui import DriveModeUI

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"):
            ui = DriveModeUI(windowed=True, config_dir=Path(tmp.name))
        ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pygame.quit)
        self.addCleanup(delattr, ui, 'display')
        ui.tm.racebox_connected, ui.tm.fix = True, "3D"
        return ui

    def test_speeding_only_for_a_camera_on_the_road_ahead_not_one_beside_it(self):
        # A limit-60 camera on a parallel road 150–600 m to the side stays in the 30° cone for up to a
        # kilometre: the plain band and beeps for it, but no 減速, alarm or red at 100 km/h.
        ui = self.street()
        self.addCleanup(ui.history.close)
        tm = ui.tm
        east = lambda metres: 139 + metres / (111195 * math.cos(math.radians(35)))
        for aside, on_path in ((0, True), (30, True), (50, True), (150, False), (300, False), (600, False)):
            with self.subTest(aside=aside), patch.object(ui.speaker, "play") as play:
                ui.cameras, ui.beeps = self.alerts({"lat": 35, "lon": east(aside), "maxspeed": 60}), CameraBeeps()
                judged = []
                for metres in range(1900, 0, -50):  # Driving north at 100 km/h.
                    tm.lat, tm.lon, tm.heading, tm.speed_gnss = NORTH(metres), 139, 0, 100
                    ui._fix(1)
                    ui.render()
                    if ui.camera_warning:
                        judged.append(ui.camera_warning[2])
                self.assertTrue(judged)
                self.assertEqual(set(judged), {'over'} if on_path else {None})
                sounds = {call.args[0] for call in play.call_args_list}
                self.assertEqual('alarm' in sounds, on_path)
                self.assertEqual('double' in sounds, not on_path)  # Beside the road: the plain warning.

    def test_no_continuous_sound_outlives_quitting(self):
        from drive_mode_ui import DriveModeUI

        ui = self.street()
        ui.tm.speed_gnss, ui.camera = 42, (30, 60, False, 0)
        ui.render()
        self.assertTrue(ui.speaker.busy)  # The tone within 50 m.
        heard = []
        with patch.object(DriveModeUI, "writing", new_callable=PropertyMock, return_value=True), \
                patch.object(ui, "_change_log", side_effect=lambda *_: heard.append(ui.speaker.busy)):
            ui._quit()  # START, then A: the recording is saved first, which can take a while.
        self.assertEqual(heard, [False])
        ui.running, ui.tm.racebox_connected = True, False  # No receiver for the hub's watchdog to time.
        ui.speaker.play("alarm")
        closing, close = [], ui.hub.close

        def stop():
            ui.running = False

        with patch.object(ui.hub, "close", lambda: (closing.append(ui.speaker.busy), close())), \
                patch("pygame.display.flip", stop):
            ui.run()  # SIGTERM or the last frame: the joins that follow can take seconds.
        self.assertEqual(closing, [False])

    def test_street_uses_the_approach_not_the_lens_without_a_network(self):
        import pygame
        from drive_mode_ui import DriveModeUI

        with TemporaryDirectory() as tmp, \
                patch.dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"), \
                patch("socket.socket.connect", side_effect=AssertionError("network access")), \
                patch("socket.getaddrinfo", side_effect=AssertionError("DNS lookup")):
            ui = DriveModeUI(windowed=True, config_dir=Path(tmp))
            ui.notice = None  # The words at the start are test_open's.
            self.addCleanup(pygame.quit)
            self.addCleanup(delattr, ui, 'display')
            self.addCleanup(ui.history.close)
            tm = ui.tm
            tm.racebox_connected, tm.speed_gnss = True, 50

            def fix(lat, lon, heading):
                tm.lat, tm.lon, tm.heading = lat, lon, heading
                ui._fix(1)
                return ui.camera

            # Synthetic offsets around Tomei n1059024880. r21812011 is NE;
            # OSM direction=220.2 is the camera facing SW, not vehicle travel.
            with patch.object(ui.beeps, "start") as start:
                tm.fix = "3D"
                self.assertIsNone(fix(35.3907014, 139.2808596, 221))
                self.assertIsNone(fix(35.3729014, 139.2630596, 41))  # 2.05 km: not yet.
                self.assertEqual(fix(35.3837014, 139.2738596, 41)[:3], (502, 80, True))
                tm.fix = "NO FIX"
                self.assertIsNone(fix(35.3837014, 139.2738596, 41))
                tm.fix = "3D"
                self.assertEqual(fix(35.3837014, 139.2738596, 41)[:3], (502, 80, False))
                self.assertEqual(fix(35.3854014, 139.2755596, 41)[:3], (258, 80, False))  # Beeps quicken, no restart.
                ui.act("R1")
                self.assertIsNone(fix(35.3854014, 139.2755596, 41))
                self.assertEqual(start.call_count, 1)

    def test_unconfirmed_camera_facing_does_not_filter_either_approach(self):
        # n2468464665 has direction=-73 but no enforcement approach or one-way.
        update = CameraAlerts(Path(__file__).resolve().parents[1] / "cameras.json").update
        self.assertEqual(update(35.7840312, 139.3102509, 90, 35)[:3], (361, None, True))
        self.assertIsNone(update(35.7840312, 139.3102509, 270, 35))
        self.assertEqual(update(35.7840312, 139.3182509, 270, 35)[:3], (361, None, True))

    def test_adjacent_devices_do_not_repeat_the_start_beep_when_nearest_changes(self):
        # n12026047409–12 span 11 m. A few metres of lateral jitter switch the
        # nearest device, but this is still a single approach.
        update = CameraAlerts(Path(__file__).resolve().parents[1] / "cameras.json").update
        self.assertTrue(update(34.7759350, 135.3902399, 36, 35)[2])
        self.assertFalse(update(34.7759200, 135.3902600, 36, 35)[2])
        self.assertFalse(update(34.7777126, 135.3919210, 36, 35)[2])
        self.assertFalse(update(34.7777262, 135.3918976, 36, 35)[2])

    def test_one_start_beep_per_approach_despite_jitter_stop_and_lost_fix(self):
        update = self.alerts({"lat": 35, "lon": 139, "maxspeed": 60}).update
        self.assertIsNone(update(NORTH(2012), 139, 0, 50))
        self.assertIsNone(update(NORTH(1990), 139, 0, 9.9))
        metres, limit, start, _ = update(NORTH(1990), 139, 359, 10)
        self.assertAlmostEqual(metres, 1990, delta=2)
        self.assertEqual((limit, start), (60, True))
        self.assertFalse(update(NORTH(2012), 139, 0, 40)[2])  # Held, no second start.
        self.assertIsNone(update(None, None, None, None))
        self.assertIsNone(update(NORTH(1500), 139, 180, 0))
        for metres in (1000, 600, 300, 100, 20):
            with self.subTest(metres=metres):
                self.assertFalse(update(NORTH(metres), 139, 0, 40)[2])  # The beeps quicken instead.

    def test_a_shown_warning_holds_through_jitter_at_its_limits(self):
        # 10 km/h, the 30° cone and the 2000 m radius start a warning; once shown it holds until
        # 5 km/h, 40° or 2100 m, so crawling near a camera does not flash the warning on and off.
        update = self.alerts({"lat": 35, "lon": 139}).update
        self.assertIsNone(update(NORTH(2020), 139, 0, 40))
        self.assertIsNone(update(NORTH(1900), 139, 0, 9))
        self.assertIsNone(update(NORTH(1900), 139, 35, 40))
        self.assertTrue(update(NORTH(1990), 139, 0, 40)[2])
        for metres, heading, speed in ((2090, 0, 40), (1900, 0, 6), (1900, 38, 40), (1900, 0, 40), (1900, 0, 5)):
            with self.subTest(metres=metres, heading=heading, speed=speed):
                shown = update(NORTH(metres), 139, heading, speed)
                self.assertIsNotNone(shown)
                self.assertFalse(shown[2])  # Held, never started again.
        for metres, heading, speed in ((2110, 0, 40), (1900, 45, 40), (1900, 0, 4.9)):
            with self.subTest(ends=(metres, heading, speed)):
                self.assertTrue(update(NORTH(1900), 139, 0, 40))  # Shown again first.
                self.assertIsNone(update(NORTH(metres), 139, heading, speed))
                self.assertIsNone(update(NORTH(1900), 139, 0, 9))  # Ended: 10 km/h again to start.

    def test_a_gap_without_updates_ends_the_hold(self):
        # From another driving mode or without a fix the app skips update(); after such a gap a warning
        # must start again at 10 km/h, not resume at the hold limits.
        import pygame
        from drive_mode_ui import DRIVES, DriveModeUI

        with TemporaryDirectory() as tmp, \
                patch.dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"):
            ui = DriveModeUI(windowed=True, config_dir=Path(tmp))
            ui.notice = None  # The words at the start are test_open's.
            self.addCleanup(pygame.quit)
            self.addCleanup(delattr, ui, 'display')
            self.addCleanup(ui.history.close)
            ui.cameras = self.alerts({"lat": 35, "lon": 139})
            tm = ui.tm
            tm.racebox_connected, tm.lat, tm.lon, tm.heading = True, 35 - 400 / 111195, 139, 0

            def fix(speed, gnss="3D"):
                tm.speed_gnss, tm.fix = speed, gnss
                ui._fix(1)
                return ui.camera

            for gap in ("no fix", "other mode"):
                with self.subTest(gap=gap):
                    self.assertIsNotNone(fix(40))
                    if gap == "no fix":
                        self.assertIsNone(fix(40, "NO FIX"))
                    else:
                        ui._enter([m.key for m in DRIVES].index('touge'))
                        self.assertIsNone(fix(40))
                        ui._enter(0)
                    self.assertIsNone(fix(7))
                    self.assertIsNone(fix(9))

    def test_late_first_fix_then_pass_and_return(self):
        update = self.alerts({"lat": 35, "lon": 139}).update
        self.assertEqual(update(34.999, 139, 0, 40)[1:3], (None, True))
        self.assertFalse(update(34.999, 139, 0, 40)[2])
        self.assertIsNone(update(35, 139, 0, 40))
        self.assertIsNone(update(35.001, 139, 0, 40))
        self.assertTrue(update(35.001, 139, 180, 40)[2])
        self.assertIsNone(update(35.02, 139, 180, 40))
        self.assertTrue(update(35.005, 139, 180, 40)[2])

    def test_heading_and_camera_direction_are_independent(self):
        update = self.alerts({"lat": 35, "lon": 139, "direction": 45}).update
        self.assertIsNone(update(34.996, 139, 359, 40))  # 46° from direction
        self.assertIsNone(update(34.996, 139, 31, 40))   # 31° from bearing
        self.assertTrue(update(34.996, 139, 0, 40)[2])
        self.assertFalse(update(34.996, 139, 30, 40)[2])

    def test_multiple_and_negative_osm_bearings(self):
        for tag in ("-90", "E;W"):
            with self.subTest(direction=tag):
                update = self.alerts({"lat": 35, "lon": 139, "direction": tag}).update
                self.assertIsNone(update(34.998, 139, 0, 40))
                self.assertTrue(update(35, 139.003, 270, 40)[2])
                self.assertEqual(update(35, 138.997, 90, 40) is not None, tag == "E;W")

    def lists(self, *lists):
        """The alerts of several lists of cameras, the first one going before the others."""
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp) / f"{i}.json" for i in range(len(lists))]
            for path, cameras in zip(paths, lists):
                path.write_text(json.dumps({"cameras": cameras}))
            return CameraAlerts(*paths)

    def test_a_camera_in_both_lists_on_the_same_carriageway_warns_once(self):
        north = lambda metres: {"lat": 35 + metres / 111195, "lon": 139}
        for first, second, count in (
            ({"direction": 0, "maxspeed": 80}, {"direction": 10} | north(140), 1),
            ({"maxspeed": 80}, {"direction": 0} | north(-140), 1),  # A heading nobody confirmed: the same site.
            ({"direction": 0, "maxspeed": 80}, {"direction": 0} | north(160), 2),
            ({"direction": 180, "maxspeed": 80}, {"direction": 0} | north(10), 2),  # The opposite carriageway.
        ):
            with self.subTest(first=first, second=second):
                alerts = self.lists([north(0) | first], [second])
                self.assertEqual(alerts.count, count)
                starts = sum(bool((shown := alerts.update(NORTH(metres), 139, 0, 90)) and shown[2])
                             for metres in range(1900, -300, -25))
                self.assertEqual(starts, 1 if count == 1 or first["direction"] else 2)

    def test_our_own_list_warns_on_its_carriageway_only(self):
        # Shin-Tomei, down, 140.5: not in OpenStreetMap. 1 km before it, heading 223°, and the other way.
        here = Path(__file__).resolve().parents[1]
        osm = CameraAlerts(here / "cameras.json")
        both = CameraAlerts(here / "cameras.json", here / "cameras-own.json")
        lat, lon = 34.90121 + .731 / 111.195, 138.24494 + .682 / (111.195 * math.cos(math.radians(34.9)))
        self.assertIsNone(osm.update(lat, lon, 223, 100))
        metres, limit, start, _ = both.update(lat, lon, 223, 100)
        self.assertAlmostEqual(metres, 1000, delta=5)
        self.assertEqual((limit, start), (120, True))
        self.assertGreater(both.count, osm.count)

    def test_a_list_that_is_gone_or_broken_leaves_the_other_one(self):
        good = json.dumps({"cameras": [{"lat": 35, "lon": 139}]})
        with TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "first.json", Path(tmp) / "second.json"
            for broken in (None, b"", b"\xff\xfe", b'{"cameras": [{"lat": 35,', b"[]", b'{"cameras": null}',
                           b'{"cameras": [{"lat": 36}]}', b'{"cameras": [{"lat": 36, "lon": "x"}]}',
                           b'{"cameras": [{"lat": 36, "lon": 139}, 5]}',
                           b'{"cameras": [{"lat": 36, "lon": 139, "maxspeed": "80"}]}'):
                for bad, whole in ((first, second), (second, first)):
                    with self.subTest(broken=broken, bad=bad.name):
                        whole.write_text(good)
                        bad.unlink(missing_ok=True)
                        if broken is not None:
                            bad.write_bytes(broken)
                        alerts = CameraAlerts(first, second)
                        self.assertEqual((alerts.count, [name for name, _ in alerts.unread]), (1, [bad.name]))
                        self.assertTrue(alerts.update(NORTH(900), 139, 0, 60)[2])
            alerts = CameraAlerts(Path(tmp) / "none.json")
            self.assertEqual((alerts.count, alerts.update(35, 139, 0, 60)), (0, None))
        self.assertEqual(self.alerts({"lat": 35, "lon": 139}).unread, [])

    def test_a_removed_camera_is_silent_and_no_other(self):
        gone = {"osm": "n1", "lat": 35, "lon": 139}
        beside = {"osm": "n2", "lat": 35, "lon": 139.1}
        ours = {"id": "ours", "lat": 35, "lon": 139, "direction": 0}
        with TemporaryDirectory() as tmp:
            osm, own, removed = (Path(tmp) / name for name in ("osm.json", "own.json", "removed.json"))
            osm.write_text(json.dumps({"cameras": [gone, beside]}))
            own.write_text(json.dumps({"cameras": []}))
            removed.write_text(json.dumps({"removed": [{"osm": "n1"}, {"osm": "n404"}]}))  # One of them unknown.
            alerts = CameraAlerts(osm, own, removed=removed)
            self.assertEqual((alerts.count, alerts.unread, alerts.removed_error), (1, [], None))
            self.assertIsNone(alerts.update(NORTH(900), 139, 0, 60))
            self.assertTrue(alerts.update(NORTH(900), 139.1, 0, 60)[2])
            own.write_text(json.dumps({"cameras": [ours]}))  # A new one where the old one stood.
            alerts = CameraAlerts(osm, own, removed=removed)
            self.assertTrue(alerts.update(NORTH(900), 139, 0, 60)[2])

    def test_without_a_whole_list_of_the_removed_every_camera_warns(self):
        with TemporaryDirectory() as tmp:
            osm, removed = Path(tmp) / "osm.json", Path(tmp) / "removed.json"
            osm.write_text(json.dumps({"cameras": [{"osm": "n1", "lat": 35, "lon": 139}]}))
            for broken in (None, b"", b"\xff\xfe", b'{"removed": [{"osm": "n1"', b"[]", b'{"removed": null}',
                           b'{"removed": [{"osm": "n1"}, {}]}', b'{"removed": [{"osm": "n1"}, 5]}',
                           b'{"removed": [{"osm": "n1"}, {"osm": []}]}'):
                with self.subTest(broken=broken):
                    removed.unlink(missing_ok=True)
                    if broken is not None:
                        removed.write_bytes(broken)
                    alerts = CameraAlerts(osm, removed=removed)
                    self.assertTrue(alerts.update(NORTH(900), 139, 0, 60)[2])
                    self.assertEqual(alerts.unread, [])
                    self.assertIsNotNone(alerts.removed_error)

    def test_the_app_starts_without_the_list_of_the_removed(self):
        import drive_mode_ui

        with patch.object(drive_mode_ui, "REMOVED_CAMERAS", Path("gone") / "cameras-removed.json"), \
                patch("builtins.print") as log:
            ui = self.street()
        self.addCleanup(ui.history.close)
        self.assertGreater(ui.cameras.count, 0)
        self.assertIsNone(ui.untold)  # All lists of cameras are there: nothing to tell the driver.
        self.assertTrue(any("cameras-removed.json" in str(call.args[0]) for call in log.call_args_list if call.args))

    def test_a_camera_in_a_tunnel_does_not_warn_the_road_above(self):
        alerts = self.alerts({"lat": 35, "lon": 139, "direction": 0, "in_tunnel": True},
                             {"lat": 35, "lon": 139.1, "direction": 0, "proof": "one", "place": "大橋の手前"})
        self.assertIsNone(alerts.update(NORTH(900), 139, 0, 60))
        self.assertTrue(alerts.update(NORTH(900), 139.1, 0, 60)[2])

    def test_the_lists_of_the_release_together(self):
        from drive_mode_ui import CAMERA_LISTS, REMOVED_CAMERAS

        alerts = CameraAlerts(*CAMERA_LISTS, removed=REMOVED_CAMERAS)
        osm, own = (json.loads(path.read_text(encoding="utf-8"))["cameras"] for path in CAMERA_LISTS)
        nodes, sites = {c["osm"]: c for c in osm}, {c["id"]: c for c in own}

        def starts(camera):
            """How often a warning starts from 1900 m before the camera to 300 m past it, straight on."""
            heading = float(str(camera["direction"]).split(";")[0])
            north, east = math.cos(math.radians(heading)), math.sin(math.radians(heading))
            shown = (alerts.update(camera["lat"] - metres * north / 111195, camera["lon"] - metres * east / (
                111195 * math.cos(math.radians(camera["lat"]))), heading, 80) for metres in range(1900, -300, -20))
            return sum(bool(warning and warning[2]) for warning in shown)

        removed = json.loads(REMOVED_CAMERAS.read_text(encoding="utf-8"))
        for site in removed["removed"]:
            self.assertIn(site["osm"], nodes)
            sources = [removed["_sources"][name] for name in site["sources"]]
            # A publication, or two drivers: one post alone does not silence a camera.
            self.assertTrue(any(source["by"] != "運転者の投稿" for source in sources) or len(sources) >= 2, site)
        self.assertEqual(starts(nodes["n612807214"]), 0)  # Matsuyama Expressway: reported as taken down.
        self.assertEqual(starts(nodes["n2552533081"]), 0)  # Kyoto, Route 9: the same.
        self.assertEqual(starts(nodes["n3999960984"]), 1)  # One post says it is gone: goes on.
        self.assertEqual(starts(sites["okinawa-up-19.4"]), 1)  # Beside n14295474054.
        self.assertEqual(starts(sites["meishin-up-imasu"]), 1)

    def test_the_app_starts_without_a_list_and_says_so_once(self):
        import drive_mode_ui

        here = Path(drive_mode_ui.__file__).parent
        for missing, words in ((("cameras-own.json",), "一部"), (("cameras.json", "cameras-own.json"), "出ません")):
            with self.subTest(missing=missing), TemporaryDirectory() as tmp:
                for name in {"cameras.json", "cameras-own.json"} - set(missing):
                    (Path(tmp) / name).write_bytes((here / name).read_bytes())
                with patch.object(drive_mode_ui, "CAMERA_LISTS", [Path(tmp) / name for name in
                                                                  ("cameras.json", "cameras-own.json")]), \
                        patch("builtins.print") as log:
                    ui = self.street()  # Without the words of the start, which go first.
                self.addCleanup(ui.history.close)
                lines = [str(call.args[0]) for call in log.call_args_list if call.args]
                self.assertEqual([sum(name in line for line in lines) for name in missing], [1] * len(missing))
                said = []
                for second in range(60):
                    with patch.object(drive_mode_ui.time, "monotonic", return_value=1e6 + second):
                        ui.render()
                    if ui.notice and (not said or said[-1] is not ui.notice):
                        said.append(ui.notice)
                self.assertEqual([notice.title for notice in said], ["一覧を読めません"])
                self.assertIn(words, said[0].detail)

    def test_every_site_of_our_own_list_has_its_proof(self):
        own = json.loads((Path(__file__).resolve().parents[1] / "cameras-own.json").read_text(encoding="utf-8"))
        official = {"kyoto-police"}
        # Articles and films by one man, and two papers of one publisher, count as one.
        one = {"くるまのニュース": "A", "くるまのニュースの筆者の動画": "A", "ベストカー": "A", "Motor-Fan": "B", "clicccar": "B"}

        def writer(name):
            source = own["_sources"][name]
            if name == "bestcar-2014":  # Not by him.
                return name
            return one.get(source["by"]) or source["url"].split("/blog/")[0].split("/spot/")[0]

        for site in own["cameras"]:
            with self.subTest(site=site["id"]):
                newest = max(own["_sources"][name]["date"] for name in site["sources"])
                self.assertEqual(site["last_seen"], newest)
                self.assertGreaterEqual(newest, "2022")
                if "place_seen" in site:  # One of its sources, and older than the newest.
                    self.assertIn(site["place_seen"], {own["_sources"][name]["date"] for name in site["sources"]})
                    self.assertLess(site["place_seen"], newest)
                if site.get("proof") == "one":
                    self.assertEqual(len({writer(name) for name in site["sources"]}), 1)
                    self.assertGreaterEqual(newest, "2024")
                else:
                    self.assertTrue(len({writer(name) for name in site["sources"]}) >= 2 or
                                    official & set(site["sources"]))
                self.assertTrue("kp" in site or site["place"])
                self.assertLessEqual(site["error_m"], 150 if "kp" in site and not site.get("in_tunnel") else 250)
                self.assertIn("direction", site)

    def test_nearest_eligible_camera_and_next_after_passing(self):
        alerts = self.alerts(
            {"lat": 35, "lon": 139.005, "maxspeed": 80},
            {"lat": 35, "lon": 139.002, "maxspeed": 50},
            {"lat": 35, "lon": 139.001, "direction": 270},
        )
        self.assertEqual(alerts.count, 3)
        metres, limit, beep, _ = alerts.update(35, 139, 90, 40)
        self.assertAlmostEqual(metres, 182, delta=1)
        self.assertEqual((limit, beep), (50, True))
        self.assertEqual(alerts.update(35, 139.0021, 90, 40)[1:3], (80, True))


class CameraTimingTests(unittest.TestCase):
    """How often the screen, the band and the speaker repeat, by the distance to the camera."""

    def test_rates_quicken_as_the_camera_nears(self):
        self.assertEqual([flash_period(m) for m in (2500, 2000, 100, 40, 0)], [2, 2, 1/3, 1/3, 1/3])
        self.assertAlmostEqual(flash_period(1050), 7/6)
        self.assertEqual([beep_interval(m) for m in (2000, 1001, 1000, 100, 60)], [None, None, 2, .25, .25])
        self.assertAlmostEqual(beep_interval(550), 1.125)
        self.assertEqual([strobe_hz(m) for m in (2000, 301, 300, 60, 51)], [None, None, 3, 8, 8])
        self.assertAlmostEqual(strobe_hz(180), 5.5)
        near = range(2100, -1, -5)
        for rate in (flash_period, lambda m: beep_interval(m) or 9, lambda m: -(strobe_hz(m) or 0)):
            values = [rate(m) for m in near]
            self.assertEqual(values, sorted(values, reverse=True))
        self.assertEqual((1 / flash_period(0), strobe_hz(0), STEADY_M), (SCREEN_MAX_HZ, STROBE_MAX_HZ, 50))

    def test_caution_within_5_km_h_of_the_limit_and_over_above_it(self):
        for speed, expected in ((None, None), (0, None), (54.9, None), (55, 'caution'), (60, 'caution'),
                                (60.4, 'over'), (61, 'over'), (130, 'over')):
            with self.subTest(speed=speed):
                self.assertEqual(speeding(speed, 60), expected)
        self.assertIsNone(speeding(130, None))  # Without a known limit, no speeding at all.


class CameraLightsTests(unittest.TestCase):
    """The whole screen inverts (or turns red over the limit) at most three times a second; from 300 m
    the band and a thin border strobe faster, up to eight times a second; within 50 m all holds steady."""

    @staticmethod
    def frames(warnings, fps=100):
        """One (metres, over) or None per frame: every frame's (screen, band) and when each lit up."""
        lights, shown, screens, strobes = CameraLights(), [], [], []
        previous = None, None
        for i, warning in enumerate(warnings):
            now = 1000 + i / fps
            screen, band = lights.update(*(warning or (None, False)), now)
            if screen and screen != previous[0]:
                screens.append(now)
            if band and not previous[1]:
                strobes.append(now)
            previous = screen, band
            shown.append((screen, band))
        return shown, screens, strobes

    def assert_rhythm(self, starts, period, lit):
        self.assertGreaterEqual(len(starts), 3)
        for a, b in zip(starts, starts[1:]):
            self.assertAlmostEqual(b - a, period, delta=.0101)  # Within a frame.
        cycle = lit[:round((starts[-1] - 1000) * 100)]
        self.assertAlmostEqual(sum(cycle) / len(cycle), .5, delta=.05)  # Lit for half of each period.

    def test_the_screen_flashes_faster_from_2000_m_and_the_strobe_from_300_m(self):
        for metres, period, rate in ((2000, 2, None), (1050, 7/6, None), (600, .7719, None),
                                     (300, .5088, 3), (180, .4035, 5.5), (60, 1/3, 8)):
            with self.subTest(metres=metres):
                shown, screens, strobes = self.frames([(metres, False)] * 1000)
                self.assertEqual(shown[0][0], 'invert')  # With the warning, not a half period later.
                self.assertEqual({s for s, _ in shown}, {'invert', None})
                self.assert_rhythm(screens, period, [s is not None for s, _ in shown])
                if rate is None:
                    self.assertEqual({b for _, b in shown}, {None})
                else:
                    self.assert_rhythm(strobes, 1 / rate, [b for _, b in shown])

    def test_held_lit_from_50_m_until_past_60_m(self):
        # 1–2 m of GNSS noise around 50 m must not restart the held light (or the tone).
        jitter = [50] + [metres for metres in (55, 49, 60, 52, 58) for _ in range(20)]
        shown, screens, strobes = self.frames([(metres, False) for metres in [60] * 40 + jitter + [61] * 100])
        self.assertNotEqual(set(shown[:40]), {('invert', True)})  # 60 m on the way in: still flashing.
        self.assertEqual(set(shown[40:141]), {('invert', True)})
        self.assertNotEqual(set(shown[141:]), {('invert', True)})

    def test_within_50_m_everything_holds_steady(self):
        for metres in (50, 20, 0):
            with self.subTest(metres=metres):
                shown, screens, strobes = self.frames([(metres, False)] * 300)
                self.assertEqual(set(shown), {('invert', True)})
                self.assertEqual((len(screens), len(strobes)), (1, 1))

    def test_over_the_limit_a_red_tint_and_the_fastest_strobe_at_any_distance(self):
        for metres in (1900, 600, 30):
            with self.subTest(metres=metres):
                shown, screens, strobes = self.frames([(metres, True)] * 300)
                self.assertEqual({s for s, _ in shown}, {'tint', None})
                self.assert_rhythm(screens, 1 / SCREEN_MAX_HZ, [s is not None for s, _ in shown])
                self.assertEqual({b for _, b in shown}, {True, False})
                for a, b in zip(strobes, strobes[1:]):
                    self.assertAlmostEqual(b - a, 1 / STROBE_MAX_HZ, delta=.0101)

    def test_caps_hold_whatever_the_warning_does(self):
        # 2100 m to past the camera at 60 frames a second: the warning drops out on random frames (GNSS
        # jitter at the cone or radius), the distance jumps, and the speed crosses the limit back and forth.
        rng = random.Random(21)
        warnings = [None if rng.random() < .2 else
                    (max(0, 2100 - i * 1.2 + rng.choice((0, 0, 0, 40, 400))), rng.random() < .3)
                    for i in range(1800)]
        shown, screens, strobes = self.frames(warnings, fps=60)
        self.assertGreater(len(screens), 60)
        self.assertGreater(len(strobes), 60)
        for a, b in zip(screens, screens[1:]):
            self.assertGreaterEqual(b - a, 1 / SCREEN_MAX_HZ - 1e-9)  # WCAG 2.3.1: the whole screen.
        for a, b in zip(strobes, strobes[1:]):
            self.assertGreaterEqual(b - a, 1 / STROBE_MAX_HZ - 1e-9)  # The band and border only.
        for warning, lit in zip(warnings, shown):
            if warning is None:
                self.assertEqual(lit, (None, None))  # Passed or ended: back at once.


class CameraBeepsTests(unittest.TestCase):
    """Parking-sensor beeps: what the speaker starts on each frame, at 30 frames a second."""

    @staticmethod
    def sounds(warnings, started=(0,)):
        """One (metres, over) or None per frame; the warning starts on the `started` frames."""
        beeps, played = CameraBeeps(), []
        for i, warning in enumerate(warnings):
            if i in started:
                beeps.start()
            now = 1000 + i / 30
            sound = beeps.update(*(warning or (None, False)), now)
            if sound:
                played.append((round(now - 1000, 4), sound))
        return played

    def test_a_double_beep_opens_the_warning_and_beeps_wait_for_1000_m(self):
        self.assertEqual(self.sounds([(2000, False)] * 30 + [(1500, False)] * 600), [(0, 'double')])

    def test_beeps_quicken_from_every_2_s_at_1000_m_to_every_quarter_second_within_100_m(self):
        for metres, interval in ((1000, 2), (550, 1.125), (100, .25), (60, .25)):
            with self.subTest(metres=metres):
                played = self.sounds([(metres, False)] * 300, started=())
                self.assertEqual({sound for _, sound in played}, {'beep'})
                self.assertEqual(played[0][0], 0)
                for (a, _), (b, _) in zip(played, played[1:]):
                    self.assertGreaterEqual(b - a, interval - 1e-9)
                    self.assertLess(b - a, interval + 1 / 30)

    def test_within_50_m_a_continuous_tone_that_stops_on_the_frame_the_camera_is_passed(self):
        approach = [(max(0, 120 - i), False) for i in range(130)]
        played = self.sounds(approach + [None] * 30, started=())
        tone = played.index((round(70 / 30, 4), 'tone'))  # 50 m, on frame 70.
        self.assertEqual(played[tone + 1:], [(round(130 / 30, 4), 'stop')])  # Nothing in between: no beeps over it.
        self.assertEqual({sound for _, sound in played[:tone]}, {'beep'})

    def test_over_the_limit_a_two_tone_alarm_at_any_distance_until_back_under_it(self):
        frames = [(1900, True)] * 60 + [(1900, False)] * 60 + [(30, True)] * 60 + [(30, False)] * 30 + [None]
        self.assertEqual(self.sounds(frames), [(0, 'alarm'), (2, 'stop'), (4, 'alarm'), (6, 'tone'), (7, 'stop')])

    def test_the_tone_holds_from_50_m_until_past_60_m(self):
        frames = [(metres, False) for metres in (60, 55, 51, 50, 55, 49, 60, 52, 61)]
        self.assertEqual(self.sounds(frames, started=()), [(0, 'beep'), (.1, 'tone'), (round(8 / 30, 4), 'beep')])

    def test_the_double_beep_never_plays_over_a_continuous_sound(self):
        self.assertEqual(self.sounds([(40, False)] * 10 + [None]), [(0, 'tone'), (round(10 / 30, 4), 'stop')])
