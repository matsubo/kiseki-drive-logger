# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from dataclasses import replace
from itertools import product
import json
import unittest

from glt.street import Trip, Vehicle, WarningRule, demo_frames, demo_vehicle


CAR = Vehicle(confirmed=True, price_yen_l=170, shift_rpm=5800)


class StreetTest(unittest.TestCase):
    def test_all_six_gears_use_effective_circumference_and_hold_one_candidate(self):
        trip = Trip(replace(CAR, tire_factor=0.90))
        for i, ratio in enumerate((3.615, 2.047, 1.518, 1.156, 0.918, 0.794), 1):
            speed = 30 if i <= 2 else 80
            rpm = speed * 1000 * 3.944 * ratio / (60 * 1.910 * 0.90)
            for offset, gear in ((0, None), (149, None), (150, i)):
                state = trip.update(i * 300 + offset, obd_kmh=speed, rpm=rpm)
                self.assertEqual(state["gear"], gear)
                self.assertEqual(state["shift_rpm"], 5800)
        for kwargs in ({"slipping": True}, {"shifting": True}, {"aligned": False}):
            trip.reset()
            for t in (0, 150):
                self.assertIsNone(trip.update(t, obd_kmh=speed, rpm=rpm, **kwargs)["gear"])

    def test_gear_never_fills_a_gap_or_infers_neutral_or_ambiguous_ratios(self):
        for vehicle in (None, replace(CAR, confirmed=False), replace(CAR, transmission="AT"),
                        replace(CAR, ratios=(1.15, 1.16))):
            trip = Trip(vehicle)
            for t in (0, 200):
                state = trip.update(t, obd_kmh=84, rpm=3350)
                self.assertIsNone(state["gear"])
                if not vehicle or not vehicle.confirmed or vehicle.transmission != "MT":
                    self.assertIsNone(state["shift_rpm"])
        trip = Trip(CAR)
        for t, speed, rpm, expected in ((0, 84, 3350, None), (200, 84, 3350, 4), (300, 84, 3750, None),
                                        (400, 84, 3350, None), (600, 84, 3350, 4), (700, 0, 800, None),
                                        (800, 4, 498, None), (1000, 4, 498, None), (1200, 84, 3350, None),
                                        (1900, 84, 3350, None), (2100, 84, 3350, 4), (2200, 84, None, None)):
            self.assertEqual(trip.update(t, obd_kmh=speed, rpm=rpm)["gear"], expected)

    def test_gps_and_obd_are_optional_and_source_switches_break_inference(self):
        trip = Trip(CAR)
        trip.update(0, fix=3, gps_kmh=84, rpm=3350)
        gps = trip.update(200, fix=3, gps_kmh=84, rpm=3350, obd_kmh=82)
        self.assertEqual((gps["speed_kmh"], gps["gear"]), (84, 4))
        fallback = trip.update(300, fix=0, gps_kmh=120, obd_kmh=82, rpm=3350, accuracy_m=2)
        self.assertEqual((fallback["speed_kmh"], fallback["fix"]), (82, 0))
        self.assertIsNone(fallback["gear"])
        self.assertIsNone(fallback["accuracy_m"])
        lost = trip.update(400, fix=1, gps_kmh=100)
        self.assertIsNone(lost["speed_kmh"])
        self.assertIsNone(lost["rpm"])
        self.assertIsNone(lost["fuel_l"])
        self.assertIsNone(lost["instant_kml"])
        gps_only = Trip().update(0, fix=2, gps_kmh=70)
        self.assertEqual(gps_only["speed_kmh"], 70)
        self.assertIsNone(gps_only["fuel_lph"])
        self.assertIsNone(gps_only["boost_bar"])

    def test_uninterrupted_obd_covers_fix_loss_without_stitching_unrelated_sources(self):
        trip = Trip(CAR)
        trip.update(0, fix=3, gps_kmh=72, obd_kmh=36)
        trip.update(100, fix=0, obd_kmh=36)
        state = trip.update(200, fix=3, gps_kmh=72, obd_kmh=36)
        self.assertAlmostEqual(state["distance_km"], 0.002)
        self.assertEqual(state["missing_s"], 0)
        trip.update(300, fix=3, gps_kmh=72)
        state = trip.update(400, fix=0, obd_kmh=36)
        self.assertAlmostEqual(state["distance_km"], 0.004)
        self.assertEqual(state["missing_s"], 0.1)

    def test_conflicting_stop_and_motion_cannot_complete_a_section(self):
        trip = Trip(CAR, max_gap_ms=1000)
        trip.update(0, fix=3, gps_kmh=18, obd_kmh=18)
        for t in range(1, 6):
            state = trip.update(t * 1000, fix=3, gps_kmh=0, obd_kmh=18)
        self.assertEqual((state["stopped_s"], state["sections"], state["missing_s"]), (0, 0, 5))

    def test_simultaneous_alarms_notify_in_order_and_do_not_repeat_with_no_repeat_rule(self):
        trip = Trip(replace(CAR, coolant=WarningRule(100), oil=WarningRule(120)))
        events = []
        for t in (0, 100, 200, 300):
            trip.update(t, coolant_c=110, oil_c=130)
            events.append(trip.notification)
        self.assertEqual(events, ["COOLANT HOT", "OIL HOT", None, None])

    def test_boost_pressure_priority_saturation_vacuum_and_reset(self):
        trip = Trip(CAR)
        vacuum = trip.update(0, map_kpa=50, ambient_kpa=99, key_on_kpa=97)
        self.assertEqual((vacuum["boost_bar"], vacuum["boost_est"], vacuum["peak_bar"]), (-0.49, False, -0.49))
        key = trip.update(100, map_kpa=157, key_on_kpa=97)
        self.assertEqual((key["ambient_kpa"], key["boost_bar"], key["boost_est"]), (97, 0.6, True))
        assumed = trip.update(200, map_kpa=255)
        self.assertTrue(assumed["saturated"])
        self.assertTrue(assumed["boost_est"])
        self.assertAlmostEqual(assumed["boost_bar"], 1.537)
        low = trip.update(300, map_kpa=120, ambient_kpa=100)
        self.assertFalse(low["saturated"])
        self.assertEqual(low["peak_bar"], assumed["boost_bar"])
        self.assertIsNone(trip.update(400)["boost_bar"])
        trip.reset()
        self.assertIsNone(trip.update(0)["peak_bar"])
        self.assertIsNone(Trip().update(0, map_kpa=150)["boost_bar"])

    def test_peak_provenance_tracks_selected_value_not_current_ambient(self):
        trip = Trip(CAR)
        inferred = trip.update(0, map_kpa=201.3)
        self.assertTrue(inferred["peak_est"])
        lower = trip.update(100, map_kpa=150, ambient_kpa=100)
        self.assertFalse(lower["boost_est"])
        self.assertTrue(lower["peak_est"])
        self.assertEqual(lower["peak_bar"], inferred["peak_bar"])
        self.assertTrue(trip.update(200)["peak_est"])
        greater = trip.update(300, map_kpa=230, ambient_kpa=100)
        self.assertEqual((greater["peak_bar"], greater["peak_est"]), (1.3, False))
        self.assertFalse(trip.update(400, map_kpa=150)["peak_est"])
        self.assertTrue(trip.update(500, map_kpa=250)["peak_est"])
        trip.reset()
        reset = trip.update(0)
        self.assertIsNone(reset["peak_bar"])
        self.assertFalse(reset["peak_est"])

    def test_fuel_total_est_tracks_only_integrated_intervals_until_reset(self):
        trip = Trip(replace(CAR, stoich_afr=14.7, density_g_l=750))
        estimated = {"maf_g_s": 14.7, "lambda_ratio": 1}
        self.assertFalse(trip.update(0, **estimated)["fuel_total_est"])
        self.assertFalse(trip.update(500, fuel_lph=6)["fuel_total_est"])
        self.assertFalse(trip.update(600)["fuel_total_est"])
        self.assertFalse(trip.update(700, **estimated)["fuel_total_est"])
        mixed = trip.update(800, fuel_lph=6)
        self.assertFalse(mixed["fuel_est"])
        self.assertTrue(mixed["fuel_total_est"])
        direct = trip.update(900, fuel_lph=6)
        self.assertTrue(direct["fuel_total_est"])
        self.assertAlmostEqual(direct["fuel_l"], (5.4 + 6) / 36000)
        self.assertAlmostEqual(direct["cost_yen"], direct["fuel_l"] * 170)
        self.assertTrue(trip.update(1000)["fuel_total_est"])
        trip.reset()
        self.assertFalse(trip.update(0, fuel_lph=6)["fuel_total_est"])
        self.assertTrue(trip.update(100, **estimated)["fuel_total_est"])

    def test_corrected_measured_flow_over_maf_and_explicit_estimation_inputs(self):
        car = replace(CAR, fuel_factor=1.2, stoich_afr=14.7, density_g_l=750)
        trip = Trip(car)
        estimate = trip.update(0, obd_kmh=72, maf_g_s=14.7, lambda_ratio=1)
        self.assertTrue(estimate["fuel_est"])
        self.assertAlmostEqual(estimate["fuel_lph"], 5.76)
        self.assertAlmostEqual(estimate["instant_kml"], 12.5)
        direct = trip.update(100, obd_kmh=60, fuel_lph=5, maf_g_s=14.7, lambda_ratio=1)
        self.assertEqual((direct["fuel_lph"], direct["fuel_est"], direct["instant_kml"]), (6, False, 10))
        self.assertIsNone(trip.update(200, maf_g_s=14.7)["fuel_lph"])
        self.assertIsNone(Trip().update(0, maf_g_s=14.7, lambda_ratio=1)["fuel_lph"])
        idle = trip.update(300, obd_kmh=0, fuel_lph=1)
        self.assertEqual(idle["fuel_lph"], 1.2)
        self.assertIsNone(idle["instant_kml"])
        cut = trip.update(400, obd_kmh=60, fuel_lph=0, maf_g_s=14.7, lambda_ratio=1)
        self.assertEqual(cut["fuel_lph"], 0)
        self.assertIsNone(cut["instant_kml"])

    def test_average_uses_common_intervals_only_and_no_integration_over_gaps(self):
        trip = Trip(CAR, max_gap_ms=1000)
        trip.update(0, obd_kmh=36, fuel_lph=3.6)
        first = trip.update(1000, obd_kmh=72, fuel_lph=7.2)
        self.assertAlmostEqual(first["distance_km"], 0.015)
        self.assertAlmostEqual(first["fuel_l"], 0.0015)
        self.assertAlmostEqual(first["average_kml"], 10)
        trip.update(2000, obd_kmh=72)
        trip.update(3000, fuel_lph=3.6)
        trip.update(4000, obd_kmh=36, fuel_lph=3.6)
        state = trip.update(6000, obd_kmh=72, fuel_lph=3.6)
        self.assertAlmostEqual(state["distance_km"], 0.035)
        self.assertAlmostEqual(state["fuel_l"], 0.0025)
        self.assertAlmostEqual(state["cost_yen"], 0.425)
        self.assertAlmostEqual(state["average_kml"], 10)
        self.assertEqual((state["moving_s"], state["stopped_s"], state["missing_s"]), (2, 0, 4))
        with self.assertRaises(ValueError):
            trip.update(5900, obd_kmh=72)
        trip.reset()
        reset = trip.update(0, obd_kmh=0, fuel_lph=0)
        self.assertEqual((reset["distance_km"], reset["fuel_l"], reset["missing_s"]), (0, 0, 0))
        self.assertIsNone(reset["average_kml"])

    def test_sustained_stops_delimit_sections_once_and_never_on_speed_loss(self):
        trip = Trip(CAR, max_gap_ms=1000)
        speeds = [0, 0, 18, 0, 18, 0, 0, 0, 0, 0, 18, None, 0, 0, 0, 0, 18, 0, 0, 0, 0]
        frames = [trip.update(t * 1000, obd_kmh=v) for t, v in enumerate(speeds)]
        self.assertEqual([frames[i]["sections"] for i in (0, 4, 7, 8, 9, 15, 20)], [0, 0, 0, 1, 1, 1, 2])
        self.assertEqual(frames[9]["stopped_s"], 5)
        self.assertEqual(frames[9]["moving_s"], 4)
        self.assertEqual(frames[15]["missing_s"], 2)
        self.assertAlmostEqual(trip.completed[0].distance_km, 0.01)

    def test_warning_sustain_repeat_clear_hysteresis_and_missing_or_long_gap(self):
        rule = WarningRule(high_c=100, clear_c=95, hold_ms=200, repeat_ms=500)
        trip = Trip(replace(CAR, coolant=rule, oil=WarningRule(120, hold_ms=100)))
        for t, temp, active, notify in ((0, 100, False, False), (100, 101, False, False), (200, None, False, False),
                                         (300, 102, False, False), (500, 102, True, True), (600, 97, True, False),
                                         (800, 103, True, False), (1000, 102, True, True), (1100, 95, False, False),
                                         (1200, 103, False, False), (1700, 102, False, False), (1900, 103, True, True),
                                         (2000, None, False, False)):
            row = trip.update(t, coolant_c=temp)
            self.assertEqual(row["warning"], "COOLANT HOT" if active else None, t)
            self.assertEqual(trip.notification, "COOLANT HOT" if notify else None, t)
        trip.update(2100, oil_c=121)
        self.assertEqual(trip.update(2200, oil_c=121)["warning"], "OIL HOT")
        self.assertIsNone(trip.update(2300, oil_c=120)["warning"])
        self.assertIsNone(Trip().update(0, oil_c=150, coolant_c=140)["warning"])

    def test_bad_calibration_or_samples_do_not_produce_false_readings(self):
        for change in ({"final_drive": 0}, {"ratios": (1.2, -1)}, {"tire_factor": float("nan")},
                       {"fuel_factor": -1}, {"density_g_l": 0}, {"shift_rpm": True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(CAR, **change)
        with self.assertRaises(ValueError):
            WarningRule(105, clear_c=110)
        state = Trip(CAR).update(0, fix=True, obd_kmh=False, rpm=float("nan"), coolant_c=float("inf"),
                                 fuel_lph=-1, map_kpa=-1)
        for key in ("fix", "speed_kmh", "rpm", "coolant_c", "fuel_lph", "boost_bar"):
            self.assertIsNone(state[key])
        json.dumps(state, allow_nan=False)

    def test_demo_source_and_confirmation_matrix(self):
        gps_fields = ("fix", "satellites", "accuracy_m", "lat_g", "lon_g")
        engine_fields = ("rpm", "boost_bar", "ambient_kpa", "peak_bar", "coolant_c", "oil_c", "intake_c",
                         "volts", "fuel_lph", "fuel_l", "average_kml", "instant_kml")
        vehicle_fields = ("gear", "shift_rpm", "cost_yen", "warning")
        flags = ("fuel_est", "fuel_total_est", "boost_est", "peak_est")
        for gps, obd, confirmed in product((False, True), repeat=3):
            with self.subTest(gps=gps, obd=obd, confirmed=confirmed):
                frames = demo_frames(gps=gps, obd=obd, confirmed=confirmed)
                self.assertEqual([row["t_ms"] for row in frames], list(range(0, 80000, 100)))
                for available, fields in ((gps, gps_fields), (obd, engine_fields), (obd and confirmed, vehicle_fields)):
                    for field in fields:
                        self.assertEqual(any(row[field] is not None for row in frames), available, field)
                if not obd or not confirmed:
                    for flag in flags:
                        self.assertFalse(any(row[flag] for row in frames), flag)
                self.assertEqual(any(row["saturated"] for row in frames), obd)
                idle = frames[330]
                if gps or obd:
                    self.assertEqual(idle["speed_kmh"], 0)
                    self.assertGreater(idle["stopped_s"], 0)
                    self.assertEqual(frames[-1]["sections"], 1)
                else:
                    for field in ("speed_kmh", "distance_km", "moving_s", "stopped_s"):
                        self.assertTrue(all(row[field] is None for row in frames), field)
                    self.assertEqual(frames[-1]["sections"], 0)
                    self.assertEqual(frames[-1]["missing_s"], 79.9)
                self.assertIsNone(idle["instant_kml"])
                self.assertEqual(idle["fuel_lph"], 0.85 if obd else None)

    def test_demo_no_fix_preserves_imu_and_only_continuous_obd_can_cover_gap(self):
        together = demo_frames()
        gps = demo_frames(obd=False)
        obd = demo_frames(gps=False)
        self.assertEqual([gps[i]["fix"] for i in (139, 140, 159, 160)], [3, 0, 0, 3])
        self.assertIsNone(obd[150]["fix"])
        self.assertIsNone(gps[150]["speed_kmh"])
        self.assertIsNone(gps[150]["accuracy_m"])
        self.assertIsNotNone(gps[150]["lat_g"])
        self.assertIsNone(obd[150]["lat_g"])
        self.assertEqual(together[150]["speed_kmh"], obd[150]["speed_kmh"])
        self.assertEqual(gps[139]["distance_km"], gps[160]["distance_km"])
        self.assertGreater(together[160]["distance_km"], together[139]["distance_km"])
        self.assertEqual([rows[160]["missing_s"] for rows in (gps, together, obd)], [2.1, 0, 0])
        self.assertEqual([gps[i]["speed_kmh"] for i in (299, 300, 370, 371)], [0.667, 0, 0, 0.7])

    def test_demo_unknown_vehicle_integrates_direct_flow_but_not_estimates(self):
        frames = demo_frames(confirmed=False)
        self.assertIsNotNone(frames[0]["boost_bar"])
        self.assertIsNone(frames[100]["boost_bar"])
        self.assertIsNone(frames[100]["ambient_kpa"])
        self.assertGreater(frames[469]["fuel_l"], 0)
        self.assertIsNone(frames[470]["fuel_lph"])
        self.assertIsNone(frames[539]["instant_kml"])
        for field in ("fuel_l", "average_kml"):
            self.assertEqual(frames[469][field], frames[540][field])
        self.assertGreater(frames[541]["fuel_l"], frames[540]["fuel_l"])
        self.assertGreater(frames[540]["distance_km"], frames[469]["distance_km"])
        self.assertGreater(frames[620]["coolant_c"], 105)
        self.assertIsNone(frames[620]["warning"])

    def test_demo_holds_shift_light_in_second_then_upshifts_to_third(self):
        frames = demo_frames()
        threshold = demo_vehicle().shift_rpm
        lit = [f["t_ms"] for f in frames if f["gear"] == 2 and f["speed_kmh"] > 0
               and f["rpm"] >= f["shift_rpm"] == threshold == 5600]
        self.assertGreaterEqual(len(lit), 10)  # at least one second at 10 Hz
        self.assertEqual(lit, list(range(lit[0], lit[-1] + 100, 100)))
        next_gears = [f for f in frames if lit[-1] < f["t_ms"] <= lit[-1] + 500 and f["gear"] is not None]
        self.assertTrue(next_gears)
        self.assertEqual(next_gears[0]["gear"], 3)
        self.assertLess(next_gears[0]["rpm"], next_gears[0]["shift_rpm"])

    def test_dashboard_fixture_has_repeatable_events_and_valid_plain_json(self):
        frames = demo_frames()
        self.assertEqual(frames, demo_frames())
        self.assertTrue(600 <= len(frames) <= 1000)
        fields = set("t_ms speed_kmh rpm gear shift_rpm boost_bar peak_bar ambient_kpa boost_est coolant_c oil_c "
                     "intake_c volts lat_g lon_g fix satellites accuracy_m instant_kml average_kml fuel_l cost_yen "
                     "distance_km moving_s stopped_s sections warning fuel_lph fuel_est saturated missing_s "
                     "fuel_total_est peak_est".split())
        for i, frame in enumerate(frames):
            self.assertEqual(set(frame), fields)
            self.assertEqual(frame["t_ms"], i * 100)
        json.dumps(frames, allow_nan=False)
        first = frames[0]
        self.assertAlmostEqual(first["speed_kmh"], 84, delta=2)
        self.assertAlmostEqual(first["rpm"], 3500, delta=160)
        self.assertGreater(first["boost_bar"], 0.3)
        self.assertTrue(any(f["fix"] == 0 and f["speed_kmh"] is not None and f["accuracy_m"] is None for f in frames))
        self.assertTrue(any(f["speed_kmh"] == 0 and f["gear"] is None for f in frames))
        self.assertGreaterEqual(len({f["gear"] for f in frames if f["gear"]}), 3)
        self.assertTrue(any(f["warning"] for f in frames))
        self.assertIsNone(frames[-1]["warning"])
        self.assertGreater(frames[-1]["sections"], 0)
        self.assertGreater(frames[-1]["cost_yen"], 0)
