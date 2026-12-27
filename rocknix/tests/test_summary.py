# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from dm_sessions import SessionBrowser
from dm_summary import compute, figures


class SummaryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / 'racebox-20251231-235959-abcd6789.csv'
        self.marker = self.path.with_suffix('.closed')
        self.marker.write_text(uuid4().hex)
        self.obd = self.path.with_suffix('.obd.csv')
        self.stop = Event()
        self.gps()

    @staticmethod
    def stamp(ms):
        return (datetime(2025, 12, 31, 23, 59, 59, tzinfo=timezone.utc) + timedelta(milliseconds=ms)).isoformat()

    def gps(self, *samples):
        with self.path.open('w', newline='') as f:
            f.write('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,heading_deg,'
                    'hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n')
            writer = csv.writer(f)
            for rx, tow, speed in samples:
                fix = speed is not None
                writer.writerow((self.stamp(rx), tow, '3D' if fix else 'NO FIX', 10, 1 if fix else '',
                                 2 if fix else '', 0 if fix else '', speed, 0, 1, 1, 0, 0, 1, 0, 0, 0, ''))

    def pids(self, *samples):
        with self.obd.open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames='received_utc rpm speed_kmh coolant_c oil_c baro_kpa map_kpa intake_c throttle_pct voltage_v'.split())
            writer.writeheader()
            for rx, name, value in samples:
                writer.writerow({'received_utc': self.stamp(rx), name: value})

    def summary(self):
        return compute(self.root, self.path, self.stop)

    def test_mixed_uses_gps_without_filling_no_fix_from_obd_or_sending_laps(self):
        self.gps((0, 0, 0), (1000, 1000, 18), (2000, 2000, None), (3000, 3000, 0), (4000, 4000, 0))
        self.pids((500, 'speed_kmh', 30), (1500, 'speed_kmh', 30), (2200, 'coolant_c', 100), (5000, 'oil_c', 95))
        self.path.with_suffix('.laps.csv').write_text('lap,time_s\n1,40\n')
        self.assertEqual(self.summary(), dict(duration_ms=5000, observed_ms=2000, moving_ms=1000,
                                              distance_m=3, speed_source='gps', coolant_max_c=100, oil_max_c=95))

    def test_week_rollover_jitter_threshold_and_outage_use_only_receiver_intervals(self):
        self.gps((400, 604799000, 0), (410, 1000, 10), (4500, 3001, 72), (4600, 4001, 72))
        self.assertEqual(self.summary(), dict(duration_ms=5001, observed_ms=3000, moving_ms=3000,
                                              distance_m=23, speed_source='gps', coolant_max_c=None, oil_max_c=None))

    def test_obd_only_sparse_other_pids_do_not_break_speed_or_bridge_outage(self):
        self.pids((0, 'coolant_c', -40), (500, 'speed_kmh', 0), (750, 'rpm', 2000), (1000, 'oil_c', 115),
                  (1500, 'speed_kmh', 36), (4000, 'speed_kmh', 72), (4200, 'oil_c', 98), (4500, 'speed_kmh', 72))
        self.assertEqual(self.summary(), dict(duration_ms=4500, observed_ms=1500, moving_ms=1500,
                                              distance_m=15, speed_source='obd', coolant_max_c=-40, oil_max_c=115))

    def test_no_intervals_is_unknown_but_stationary_obd_is_real_zero(self):
        self.gps((0, 100, 72), (500, 600, None), (1000, 1100, 90))
        self.pids((100, 'coolant_c', 0), (300, 'speed_kmh', 0))
        self.assertEqual(self.summary(), dict(duration_ms=1000, observed_ms=0, moving_ms=None,
                                              distance_m=None, speed_source=None, coolant_max_c=0, oil_max_c=None))
        self.pids((300, 'speed_kmh', 0), (800, 'speed_kmh', 0))
        self.assertEqual(self.summary(), dict(duration_ms=1000, observed_ms=500, moving_ms=0,
                                              distance_m=0, speed_source='obd', coolant_max_c=None, oil_max_c=None))

    def test_invalid_ranges_empty_and_clock_regression_are_rejected(self):
        for samples in ((), ((0, 100, 541),), ((0, 0, 'nan'),), ((0, 100, 0), (1, 99, 0)),
                        ((1050, 100, 0), (49, 120, 5))):
            self.gps(*samples)
            with self.assertRaises(ValueError):
                self.summary()
        self.gps()
        for samples in (((0, 'oil_c', 216),), ((0, 'coolant_c', -41),), ((0, 'oil_c', 'inf'),),
                        ((0, 'speed_kmh', -1),), ((1042, 'rpm', 0), (41, 'oil_c', 45)),
                        ((0, 'rpm', 0), (2678400001, 'rpm', 0))):
            self.pids(*samples)
            with self.assertRaises(ValueError):
                self.summary()

    def test_receipt_times_set_back_by_up_to_a_second_are_held(self):
        # A time sync while recording (0.7.4 and earlier stamped rows with the wall clock).
        self.gps((0, 0, 36), (1000, 1000, 36), (0, 2000, 36), (3000, 3000, 36))
        self.pids((0, 'speed_kmh', 36), (1000, 'speed_kmh', 36), (400, 'coolant_c', 90), (2000, 'speed_kmh', 36))
        self.assertEqual(self.summary(), dict(duration_ms=3000, observed_ms=3000, moving_ms=3000,
                                              distance_m=30, speed_source='gps', coolant_max_c=90, oil_max_c=None))

    def test_temperature_only_summary_preserves_negative_peaks_and_has_no_motion(self):
        self.pids((0, 'coolant_c', -11.5), (1000, 'oil_c', 98.5))
        self.assertEqual(self.summary(), dict(duration_ms=1000, observed_ms=0, moving_ms=None,
                                              distance_m=None, speed_source=None, coolant_max_c=-12, oil_max_c=99))

    def fastest(self):
        return figures(self.root, self.path, self.stop).max_speed_kmh

    def test_the_top_speed_is_the_highest_median_of_three_consecutive_readings_of_the_one_source(self):
        self.pids(*((i * 100, 'speed_kmh', 150) for i in range(5)))
        self.gps(*((i * 40, i * 40, v) for i, v in enumerate((60, 61, 199, 62, 63.26, 63.26, 10))))
        self.assertEqual(self.fastest(), 63.3)  # One spike is not a top speed, nor is OBD's beside GPS.
        self.gps(*((i * 40, i * 40, v) for i, v in enumerate((60, 90, None, 91, 92, None, 40, 41, 42))))
        self.assertEqual(self.fastest(), 41)  # Never across a loss of fix,
        self.gps((0, 0, 60), (1000, 1000, 80), (4000, 4000, 90), (5000, 5000, 100))
        self.assertIsNone(self.fastest())  # nor across more than two seconds.
        self.gps()
        self.assertEqual(self.fastest(), 150)

    def test_the_top_speed_and_the_start_are_never_in_what_is_sent(self):
        self.gps((0, 0, 60), (40, 40, 61), (80, 80, 62))
        self.assertEqual(set(self.summary()), {'duration_ms', 'observed_ms', 'moving_ms', 'distance_m', 'speed_source',
                                               'coolant_max_c', 'oil_max_c'})

    def test_a_run_starts_by_its_gps_clock_and_by_the_handhelds_without_one(self):
        self.gps((0, 0, None), (1000, 1000, 10), (2000, 2000, 10))
        wall = datetime(2025, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        self.assertEqual(figures(self.root, self.path, self.stop).start_ns, wall.timestamp() * 1e9)
        rows = self.path.read_text().splitlines()
        for i, stamp in ((2, '2026-03-04 05:06:08+00:00'), (3, '2026-03-04 05:06:09+00:00')):
            rows[i] += stamp  # The handheld's clock was months behind.
        self.path.write_text('\n'.join(rows) + '\n')
        start = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
        self.assertEqual(figures(self.root, self.path, self.stop).start_ns, start.timestamp() * 1e9)
        self.path.write_text('\n'.join(rows).replace('2026-03-04 05:06:08', 'nonsense') + '\n')
        self.assertEqual(figures(self.root, self.path, self.stop).start_ns, start.timestamp() * 1e9)

    def test_cancelled_or_unclosed_sessions_never_produce_summaries(self):
        self.gps((0, 1, 2), (500, 501, 12))
        self.stop.set()
        with self.assertRaises(InterruptedError):
            self.summary()
        self.stop.clear()
        self.marker.unlink()
        with self.assertRaises(OSError):
            self.summary()
        self.marker.write_text('0' * 32)
        with self.assertRaises(ValueError):
            self.summary()

    def test_browser_discards_late_result_after_back_and_reopen(self):
        self.gps((0, 0, 36), (1000, 1000, 36))
        browser = SessionBrowser(self.root)
        self.addCleanup(browser.close)
        browser.open(None)
        started, resume = Event(), Event()

        def delayed(folder, path, stop):
            started.set()
            resume.wait(2)
            return {'distance_m': 999}

        with patch('dm_sessions.compute', delayed):
            browser.act('A', None)
            self.assertTrue(started.wait(1))
            self.assertTrue(browser.summary_loading)
            stale = browser.summary_job
            browser.act('B', None)
            self.assertTrue(stale.stop.is_set())
        browser.act('A', None)
        browser.summary_job.join(2)
        resume.set()
        stale.join(2)
        browser.poll()
        self.assertEqual(browser.summary['distance_m'], 10)
        self.assertFalse(browser.summary_loading)
        self.assertFalse(browser.summary_error)
