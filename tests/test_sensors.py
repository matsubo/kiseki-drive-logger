# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import unittest

from glt.sensors import GPS, OBD, Reading, status


class SensorStatusTest(unittest.TestCase):
    def test_zero_is_not_missing_and_unreceived_is_not_explicit_failure(self):
        zero = status(100, gps=GPS(80, fix=True, speed=Reading(0, 90, 10)))
        self.assertEqual(zero.speed.value, 0)
        self.assertEqual(zero.speed.display, "0")
        self.assertIs(zero.stopped, True)
        self.assertEqual(zero.rpm.reason, "disconnected")
        waiting = status(100, gps=GPS(80), obd=OBD(85))
        self.assertIsNone(waiting.stopped)
        for value in (waiting.gps_speed, waiting.obd_speed, waiting.rpm):
            self.assertEqual((value.value, value.display, value.reason), (None, "--", "not_received"))

    def test_no_fix_and_unresponsive_ecu_are_not_disconnections(self):
        old = Reading(5, 90, 100)
        failed = status(100, gps=GPS(80, fix=False, speed=old),
                        obd=OBD(80, ecu_responding=False, speed=old, rpm=old))
        self.assertEqual(failed.gps_speed.reason, "no_fix")
        self.assertEqual(failed.obd_speed.reason, "no_ecu")
        self.assertEqual(failed.rpm.reason, "no_ecu")
        self.assertIsNone(failed.stopped)
        offline = status(100)
        self.assertIsNone(offline.stopped)
        for value in (offline.gps_speed, offline.obd_speed, offline.rpm):
            self.assertEqual((value.display, value.reason), ("--", "disconnected"))

    def test_expiry_is_per_channel_and_never_holds_a_stopped_value(self):
        obd = OBD(80, ecu_responding=True, speed=Reading(0, 90, 10), rpm=Reading(800, 90, 20))
        self.assertIs(status(100, obd=obd).stopped, True)
        stale = status(101, obd=obd)
        self.assertEqual((stale.obd_speed.value, stale.obd_speed.display, stale.obd_speed.reason),
                         (None, "--", "stale"))
        self.assertIsNone(stale.stopped)
        self.assertEqual((stale.speed.source, stale.speed.reason), ("obd", "stale"))
        self.assertEqual(stale.rpm.value, 800)
        self.assertEqual(status(111, obd=obd).rpm.display, "--")

    def test_gps_fallback_and_reconnection_require_fresh_input_from_current_interval(self):
        old = Reading(8, 90, 50)
        gps = GPS(80, fix=True, speed=old)
        obd = OBD(80, ecu_responding=True, speed=Reading(6, 98, 60), rpm=Reading(830, 99, 60))
        self.assertEqual(status(100, gps=gps, obd=obd).speed.source, "gps")
        self.assertEqual(status(101, obd=obd).speed.value, 6)
        restored = status(102, gps=GPS(101, fix=True, speed=old), obd=obd)
        self.assertEqual(restored.gps_speed.reason, "not_received")
        self.assertEqual((restored.speed.source, restored.rpm.value), ("obd", 830))
        recovered = status(104, gps=GPS(101, fix=True, speed=Reading(9, 103, 50)), obd=obd)
        self.assertEqual((recovered.speed.source, recovered.speed.value), ("gps", 9))
        self.assertIs(recovered.stopped, False)
        self.assertEqual(status(105, gps=gps).speed.value, 8)
        self.assertEqual(status(106, obd=OBD(105, ecu_responding=True, rpm=old)).rpm.display, "--")

    def test_only_explicit_true_can_enable_sensor_data(self):
        zero = Reading(0, 10, 0)
        for ready in (0, 1, "true"):
            with self.subTest(ready=ready):
                state = status(10, gps=GPS(0, fix=ready, speed=zero),
                               obd=OBD(0, ecu_responding=ready, speed=zero, rpm=zero))
                self.assertIsNone(state.stopped)
                for value in (state.gps_speed, state.obd_speed, state.rpm):
                    self.assertEqual((value.display, value.reason), ("--", "invalid"))

    def test_only_nonnegative_integer_clock_values_can_authorize_stop(self):
        self.assertIs(status(0, gps=GPS(0, True, Reading(0.0, 0, 0))).stopped, True)
        for field in ("now", "since", "rx", "age"):
            for bad in (float("nan"), float("inf"), 0.0, False, -1, "0"):
                with self.subTest(field=field, bad=bad):
                    clock = dict(now=0, since=0, rx=0, age=0)
                    clock[field] = bad
                    speed = Reading(0, clock["rx"], clock["age"])
                    state = status(clock["now"], obd=OBD(clock["since"], True, speed=speed))
                    self.assertIsNone(state.stopped)
                    self.assertEqual((state.speed.display, state.speed.reason), ("--", "invalid"))

    def test_boolean_readings_are_not_zero_or_motion_and_do_not_block_a_valid_source(self):
        for bad in (False, True):
            with self.subTest(value=bad):
                gps = GPS(0, True, Reading(bad, 1, 1))
                rejected = status(1, gps=gps)
                self.assertIsNone(rejected.stopped)
                self.assertEqual(rejected.gps_speed.reason, "invalid")
                moving = status(1, gps=gps, obd=OBD(0, True, speed=Reading(5, 1, 1)))
                self.assertEqual((moving.speed.source, moving.speed.value), ("obd", 5))
                self.assertIs(moving.stopped, False)

    def test_conflicting_motion_is_not_confirmed_stopped(self):
        state = status(100, gps=GPS(80, fix=True, speed=Reading(0, 90, 50)),
                       obd=OBD(80, ecu_responding=True, speed=Reading(10, 95, 50)))
        self.assertEqual(state.speed.value, 0)
        self.assertIsNone(state.stopped)

    def test_future_or_invalid_samples_are_not_movement_evidence(self):
        for value, rx in ((0, 101), (-1, 99), (float("nan"), 98), (float("inf"), 98)):
            with self.subTest(value=value, rx=rx):
                state = status(100, gps=GPS(90, fix=True, speed=Reading(value, rx, 10)))
                self.assertEqual((state.gps_speed.display, state.gps_speed.reason), ("--", "invalid"))
                self.assertIsNone(state.stopped)
