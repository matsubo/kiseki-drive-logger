# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import csv
import math
import tempfile
import unittest
from pathlib import Path

from dm_drag import BRAKE, START_KMH, STOP_KMH, DragMeter, Run
from dm_racebox import _Decoder
from dm_recording import SessionLog
from dm_sessions import SessionBrowser
from test_racebox import SAMPLE

HZ = 25
ACCEL = 5.0   # m/s², 18 km/h per second
BRAKING = 8.0  # m/s²
TOW0 = 449_400_000


def feed(meter, speeds, start=0, hacc=.5, alt=None):
    """speeds: km/h per 40 ms sample. Returns the next sample index."""
    for i, v in enumerate(speeds, start):
        meter.update(TOW0 + i * 1000 // HZ, v, hacc, alt(i) if alt else 30.0)
    return start + len(speeds)


def still(seconds):
    return [0.0] * round(seconds * HZ)


def launch(seconds):
    """Constant acceleration from rest; the first sample is the last one at rest."""
    return [ACCEL * 3.6 * i / HZ for i in range(round(seconds * HZ))]


def stop_from(v):
    out = []
    while v > 0:
        v = max(0.0, v - BRAKING * 3.6 / HZ)
        out.append(v)
    return out


class DragMeterTests(unittest.TestCase):
    def run_full(self, meter=None, alt=None):
        meter = meter or DragMeter()
        i = feed(meter, still(2), alt=alt)
        self.assertEqual(meter.state, 'ready')
        speeds = launch(13)
        i = feed(meter, speeds, i, alt=alt)
        self.assertEqual(meter.state, 'run')
        feed(meter, stop_from(speeds[-1]) + still(.5), i, alt=alt)
        return meter

    def test_standing_start_marks_match_constant_acceleration(self):
        meter = self.run_full()
        run, = meter.finished
        self.assertFalse(run.reasons)
        # The launch is the crossing of START_KMH, a few ms after true rest.
        lag = START_KMH / 3.6 / ACCEL

        def time_to_speed(kmh):
            return kmh / 3.6 / ACCEL - lag

        def time_to_distance(m):
            return math.sqrt(2 * (m + ACCEL * lag * lag / 2) / ACCEL) - lag

        marks = run.marks
        self.assertAlmostEqual(marks['0-60'].time_s, time_to_speed(60), places=3)
        self.assertAlmostEqual(marks['0-100'].time_s, time_to_speed(100), places=3)
        self.assertAlmostEqual(marks['100-200'].time_s, 100 / 3.6 / ACCEL, places=3)
        for name, metres in (('60ft', 18.288), ('200m', 200), ('400m', 400)):
            self.assertAlmostEqual(marks[name].time_s, time_to_distance(metres), delta=.005)
            trap = (time_to_distance(metres) + lag) * ACCEL * 3.6
            self.assertAlmostEqual(marks[name].speed_kmh, trap, delta=.2)
        v0 = 100 / 3.6
        stop = STOP_KMH / 3.6
        self.assertAlmostEqual(marks[BRAKE].time_s, (v0 - stop) / BRAKING, places=3)
        self.assertAlmostEqual(marks[BRAKE].distance_m, (v0 ** 2 - stop ** 2) / 2 / BRAKING, delta=.05)
        self.assertEqual(meter.state, 'wait')
        self.assertEqual(meter.bests['0-100'], marks['0-100'].time_s)
        self.assertEqual(meter.bests[BRAKE], marks[BRAKE].distance_m)

    def test_slope_is_measured_to_the_400m_mark(self):
        meter = self.run_full(alt=lambda i: 30.0 + i * .01)
        run, = meter.finished
        # 2 s parked + time to 400 m, at 0.25 m per second of samples.
        self.assertAlmostEqual(run.slope_m, (math.sqrt(2 * 400 / ACCEL)) * HZ * .01, delta=.1)

    def test_parked_noise_neither_launches_nor_moves_the_start(self):
        # Parked RaceBox speed wanders up to ~3 km/h (12/15 drive: 19% of stationary samples).
        clean = DragMeter()
        i = feed(clean, still(2))
        feed(clean, launch(4), i)
        noisy = DragMeter()
        i = feed(noisy, still(2))
        i = feed(noisy, [.8, 2.6, 1.9, .6, 2.2, .3, 1.4, .2], i)
        self.assertEqual(noisy.state, 'ready')
        self.assertIsNone(noisy.run)
        feed(noisy, launch(4), i)
        self.assertAlmostEqual(noisy.run.marks['0-60'].time_s, clean.run.marks['0-60'].time_s, places=6)
        self.assertAlmostEqual(noisy.run.distance_m, clean.run.distance_m, places=6)
        # The car moves off while noise is still above START_KMH: the start must not jump back to
        # the noise (≥ 0.12 s earlier here); only the rise's first step is extrapolated.
        late = DragMeter()
        i = feed(late, still(2))
        feed(late, [.8, 2.6, 1.9, 1.0] + launch(4)[2:], i)
        self.assertAlmostEqual(late.run.marks['0-60'].time_s, clean.run.marks['0-60'].time_s, delta=.05)

    def test_rolling_or_creeping_starts_do_not_count(self):
        rolling = DragMeter()
        feed(rolling, [20.0 + i for i in range(100)])
        self.assertEqual(rolling.state, 'wait')
        self.assertFalse(rolling.finished)
        creeping = DragMeter()
        i = feed(creeping, still(2))
        feed(creeping, [.6 + i * .02 for i in range(100)] + launch(3)[60:], i)
        self.assertIsNone(creeping.run)

    def test_lost_fix_or_poor_accuracy_makes_a_reference_run_without_a_best(self):
        meter = DragMeter()
        i = feed(meter, still(2))
        i = feed(meter, launch(4), i)
        meter.update(TOW0 + i * 40, None)
        run, = meter.finished
        self.assertEqual(run.reasons, {'fix_lost'})
        # Marks taken before the loss stay valid and count as bests.
        self.assertFalse(run.marks['0-60'].reference)
        self.assertEqual(set(meter.bests), {'0-60', '60ft'})
        self.assertEqual(meter.state, 'wait')

        meter = DragMeter()
        i = feed(meter, still(2))
        i = feed(meter, launch(4), i, hacc=3.0)
        feed(meter, stop_from(launch(4)[-1]) + still(.5), i)
        run, = meter.finished
        self.assertEqual(run.reasons, {'low_accuracy'})
        self.assertFalse(meter.bests)

    def test_racebox_restart_or_lost_samples_end_the_run_as_reference(self):
        meter = DragMeter()
        i = feed(meter, still(2))
        i = feed(meter, launch(4), i)
        meter.update(5600, 70.0, .5, 30.0)  # RaceBox restarted: iTOW back near zero
        run, = meter.finished
        self.assertEqual(run.reasons, {'gap'})
        self.assertEqual(meter.state, 'wait')

        meter = DragMeter()
        i = feed(meter, still(2))
        speeds = launch(4)
        i = feed(meter, speeds[:50], i)
        i = feed(meter, speeds[60:], i + 10)  # 0.4 s of samples lost at 36 km/h
        feed(meter, stop_from(speeds[-1]) + still(.5), i)
        run, = meter.finished
        self.assertEqual(run.reasons, {'gap'})
        # iTOW keeps 0-60 exact (the loss is not at its crossings); distance was integrated across it.
        self.assertFalse(run.marks['0-60'].reference)
        self.assertEqual(run.marks['60ft'].reasons, {'gap'})
        self.assertIn('0-60', meter.bests)
        self.assertNotIn('60ft', meter.bests)

    def test_braking_from_a_rolling_100_is_its_own_result(self):
        meter = DragMeter()
        i = feed(meter, [120.0] * 10)
        feed(meter, stop_from(120.0) + still(.5), i)
        run, = meter.finished
        self.assertEqual(list(run.marks), [BRAKE])
        self.assertAlmostEqual(run.marks[BRAKE].distance_m, ((100 / 3.6) ** 2 - (1 / 3.6) ** 2) / 16, delta=.05)

    def test_bests_reload_from_todays_csv_rows_except_reference(self):
        meter = DragMeter()
        meter.load_bests([{'item': '0-100', 'time_s': '7.900', 'reference': ''},
                          {'item': '0-100', 'time_s': '6.100', 'reference': 'gap'},
                          {'item': BRAKE, 'time_s': '3.4', 'distance_m': '40.10', 'reference': ''},
                          {'item': 'bogus', 'time_s': '1', 'reference': ''}])
        self.assertEqual(meter.bests, {'0-100': 7.9, BRAKE: 40.1})


class DragRecordingTests(unittest.TestCase):
    def test_results_are_written_beside_the_session_and_listed(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'logs'
            log = SessionLog(folder)
            log.start()
            log.drag(Run())  # nothing recorded yet: no empty session
            log.append(next(_Decoder().feed(SAMPLE)))
            meter = DragMeter()
            i = feed(meter, still(2))
            speeds = launch(13)
            feed(meter, speeds + stop_from(speeds[-1]) + still(.5), i)
            log.drag(meter.finished[0])
            log.close()
            with log.path.with_suffix('.drag.csv').open(newline='') as source:
                rows = list(csv.DictReader(source))
            self.assertEqual([r['item'] for r in rows], ['0-60', '0-100', '100-200', '60ft', '200m', '400m', BRAKE])
            self.assertEqual(rows[1]['reference'], '')
            browser = SessionBrowser(folder, None)
            self.addCleanup(browser.close)
            browser.open(None)
            self.assertIn('DRAG', browser.entries[0].formats)
