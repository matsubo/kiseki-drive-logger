# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Everything a car gives over OBD beside the gauges: what is asked, what it costs them, and where it goes."""
from contextlib import redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import random
import select
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import pygame as pg

import dm_live
import dm_obd
import dm_pids
from dm_extras import MAX_PAUSE_S, PAUSE_S, Extras, Past, Way
from dm_graph import EXTRAS
from dm_live import SensorHub
from dm_pids import COLUMNS, SUPPORTED
from dm_racebox import _Decoder
from dm_recording import SessionLog
from dm_sessions import SessionBrowser, count_runs, unsent
from drive_mode_ui import DRIVES, SETTINGS, DriveModeUI
from layout import Texts, opened
from obd_car import ALL, FUEL, GAUGES, LIKELY, SERVICES, Car
from test_obd import FakeStop
from test_racebox import MOVING


FAST = ('rpm', 'map_kpa', 'speed_obd', 'throttle_pct')
ONCE = {f'{pid:02X}' for pid, every in dm_pids.EVERY.items() if every == dm_pids.ONCE}


def pids_of(cmd):
    return set(bytes.fromhex(cmd.split()[0])[1:]) if cmd.startswith('01') else set()


def extra(cmd):
    """Whether a request holds more than the gauges."""
    return not cmd.startswith('01') or bool({pid for pid in pids_of(cmd) if pid % 32} - GAUGES.keys() - {0x5C})


class PollingTests(unittest.TestCase):
    CARS = (('likely', {}, True), ('every PID', {'pids': ALL}, True), ('slow adapter', {'step': .013}, True),
            ('slow adapter, every PID', {'step': .013, 'pids': ALL}, True), ('very slow adapter', {'step': .03}, True),
            ('four PIDs a request', {'most': 4}, True), ('five', {'most': 5}, True), ('three', {'most': 3}, True),
            ('few PIDs', {'pids': {0x0C: '2581', 0x0D: '46', 0x05: '82', 0x06: '82'}}, True),
            ('one by one', {}, False), ('ISO', {'iso': True}, True), ('ISO, every PID', {'iso': True, 'pids': ALL}, True),
            ('two ECUs', {'others': ({0x0C: '2581', 0x0D: '46', 0x05: '82', 0x49: '40', 0xA4: '03400D7A'},)}, True),
            ('half of it silent', {'silent': tuple(LIKELY.keys() - GAUGES.keys())[::2]}, True))

    def test_no_car_loses_a_twentieth_of_any_gauge_or_gets_more_requests(self):
        for name, options, multi in self.CARS:
            with self.subTest(name):
                plain, car = Car(**options), Car(**options)
                before, after = plain.poll(600, multi, note=False), car.poll(600, multi)
                together = plain.rows[-1][1]['obd_multi']
                for gauge, hz in before.items():
                    if together or gauge not in ('coolant_c', 'oil_c', 'intake_c', 'voltage_v'):
                        self.assertGreaterEqual(after[gauge], (.93 if together or gauge == 'map_kpa' else .7) * hz, gauge)
                    else:  # Slow by nature: they make room.
                        self.assertGreaterEqual(after[gauge], .14, gauge)
                self.assertGreaterEqual(after['rpm'], .95 * before['rpm'])
                self.assertLessEqual(len(car.asked), 1.005 * len(plain.asked) + 5)
                if together:
                    times = [at for at, _ in car.asked[20:]]
                    self.assertTrue(all(b - a >= 1 - 1e-6 for a, b in zip(times, times[15:])))  # 15 in any second.

    def test_every_value_of_every_car_comes(self):
        for name, options, multi in self.CARS:
            with self.subTest(name):
                car = Car(**options)
                car.poll(1500, multi)
                noted = {column for _, values, _ in car.notes for column in values}
                expected = set()
                for ecu in car.ecus:
                    reader = dm_pids.Reader({pid for one in car.ecus for pid in one})
                    for pid in sorted(ecu.keys() - GAUGES.keys() - {0x5C}, key=lambda pid: pid not in (0x4F, 0x50)):
                        if pid not in car.silent:
                            expected |= reader.read(pid, ecu[pid]).keys()
                self.assertLessEqual(expected, noted)
                self.assertLessEqual({'dtc_stored', 'dtc_pending', 'dtc_permanent', 'calibration_ids', 'ecu_names'}, noted)
                raw = {token.split(':')[0] for _, _, raw in car.notes for token in raw.split()}
                every = {pid for ecu in car.ecus for pid in ecu if pid % 32} - GAUGES.keys() - {0x5C} - set(car.silent)
                self.assertEqual(raw - {'03', '07', '0A', '0900', '0904', '090A'}, {f'01{pid:02X}' for pid in every})

    def test_what_changes_fast_comes_often_and_what_holds_once(self):
        car = Car()
        car.poll(600)
        since = 90
        for column, every in (('fuel_rate_lph', .4), ('maf_gps', .4), ('load_pct', .7), ('timing_deg', .7), ('equivalence_ratio', .75),
                              ('pedal_d_pct', .7), ('stft_pct', 1.6), ('o2s1_lambda', 1.6), ('ambient_c', 10.5), ('fuel_level_pct', 31)):
            count = len(car.noted(column, since))
            self.assertGreaterEqual(count, (600 - since) / every - 1, column)
            self.assertLessEqual(count, (600 - since) / dm_pids.every(next(
                pid for pid, parts in dm_pids.PARTS.items() if parts[0].name == column)) + 1, column)
        self.assertEqual(len(car.noted('clear_distance_km')), 2)  # Every five minutes.
        for column in ('fuel_type', 'obd_standard', 'monitors', 'monitors_cycle', 'dtc_stored', 'dtc_pending', 'calibration_ids'):
            self.assertEqual(len(car.noted(column)), 1, column)
        self.assertEqual((car.noted('dtc_stored'), car.noted('dtc_pending'), car.noted('calibration_ids')),
                         (['none'], ['P0301'], ['39910-99X00']))
        self.assertLess(max(min(at for at, values, _ in car.notes if column in values)
                            for _, values, _ in car.notes for column in values), 75)  # All of it within a minute or so.

    def test_only_reading_requests_and_only_what_the_car_lists(self):
        for name, options, multi in self.CARS:
            car = Car(**options)
            car.poll(300, multi)
            listed = {pid for ecu in car.ecus for pid in ecu}
            for _, cmd in car.asked:
                self.assertRegex(cmd, dm_obd._READS)
                self.assertLessEqual({pid for pid in pids_of(cmd) if pid % 32}, listed)
        self.assertEqual({cmd for cmd in ('03', '07', '0A', '0100', '010C0B0D110E04 1', '0900', '0904', '090A', 'ATD', 'ATSP0')
                          if dm_obd._READS.fullmatch(cmd)}.__len__(), 10)
        for cmd in ('0902', '0902 1', '04', '08', '0800', '10', '1003', '11', '1101', '22F190', '2701', '2E', '3101', '01', '09',
                    '0906', '0104 2', '03\r04', '01040C0B0D110E05', 'ATSH7E0', 'ATZ', 'ATCAF0', 'STP33', ''):
            with self.subTest(cmd), self.assertRaises(ValueError):
                dm_obd._request(-1, threading.Event(), cmd)

    def test_without_a_note_nothing_is_asked_that_was_not_before(self):
        car = Car(ALL)
        car.poll(30, note=False)
        self.assertEqual([cmd for _, cmd in car.asked[:3]], ['0100', '0120', '0140'])
        self.assertFalse(any(extra(cmd) or cmd[:4] in ('0160', '0180', '01A0', '01C0') for _, cmd in car.asked))
        self.assertNotIn('supports', car.out.getvalue())

    def test_stopped_for_the_file_it_asks_for_the_list_and_nothing_else(self):
        plain, car = Car(ALL), Car(ALL)
        plain.poll(60, note=False)
        car.poll(60, off='no-fuel is there')
        self.assertEqual([values.keys() for _, values, _ in car.notes], [{SUPPORTED}])
        asked = [cmd for _, cmd in car.asked if cmd not in ('0160', '0180', '01A0', '01C0')]
        self.assertEqual(asked, [cmd for _, cmd in plain.asked[:len(asked)]])
        self.assertEqual(car.ways, ['OBD extras: off, gauges only: no-fuel is there'])

    def test_the_list_goes_as_far_as_the_pages_do(self):
        car = Car(ALL)
        car.poll(20)
        self.assertEqual([cmd for _, cmd in car.asked if len(cmd) == 4 and cmd[:2] == '01' and int(cmd[2:], 16) % 32 == 0],
                         ['0100', '0120', '0140', '0160', '0180', '01A0', '01C0'])
        self.assertEqual(car.noted(SUPPORTED), [' '.join(f'{pid:02X}' for pid in sorted(ALL))])
        short = Car({0x0C: '2581', 0x0D: '46', 0x06: '82'})
        short.poll(5)
        self.assertEqual(short.asked[1][1], '010C0D')  # 00 lists no 20: nothing further is asked.
        lost = Car(lost=(0x40,))
        lost.poll(20)
        self.assertTrue(lost.noted(SUPPORTED)[0].endswith('41-60?'))
        self.assertFalse(any(pid > 0x40 for _, cmd in lost.asked for pid in pids_of(cmd)))

    def test_a_pid_never_answered_is_given_up_and_costs_the_others_nothing(self):
        silent = (0x5E, 0x07, 0x51)
        car = Car(silent=silent)
        car.poll(300)
        for pid in silent:
            alone = [cmd for _, cmd in car.asked if cmd.startswith(f'01{pid:02X}') and len(pids_of(cmd)) == 1]
            self.assertEqual(len(alone), 3)
            self.assertLessEqual(sum(pid in pids_of(cmd) for _, cmd in car.asked), 4)
        self.assertEqual([line for line in car.ways if 'from now on' in line], [])
        self.assertGreater(len(car.noted('maf_gps')), 800)

    def test_a_pid_without_a_name_that_is_silent_or_loses_its_first_answer_ends_nothing(self):
        for multi in (True, False):
            for pid, data in ((0x65, '0000'), (0x83, '80' * 9), (0x81, '80' * 41)):
                for silent in (True, False):
                    car, lone = Car(LIKELY | {pid: data}, silent=(pid,) if silent else ()), []

                    def first_lost(cmd, reply, took):
                        if pids_of(cmd) == {pid}:
                            lone.append(cmd)
                            return (b'NO DATA', .2) if len(lone) == 1 else None

                    car.change = first_lost
                    with self.subTest(f'{pid:02X}', silent=silent, multi=multi):
                        rates = car.poll(400, multi)
                        raw = [raw for _, _, raw in car.notes if f'01{pid:02X}:{data}' in raw]
                        self.assertEqual(bool(raw), not silent)
                        self.assertGreater(len(lone), 1)
                        self.assertTrue(len(lone) == 3 or not silent)  # Given up.
                        self.assertGreater(len(car.noted('load_pct', 300)), 1)
                        self.assertGreater(rates['rpm'], .95 * (11.98 if multi else 10.58))

    def test_a_pid_of_another_length_is_kept_as_bytes_and_never_spoils_a_request_again(self):
        wrong = {0x0E: '9400', 0x23: 'BB', 0x2F: '80000000', 0x45: '260000'}
        car = Car(LIKELY | wrong)
        rates = car.poll(600)
        for pid, data in wrong.items():
            self.assertFalse(car.noted(dm_pids.PARTS[pid][0].name))
            self.assertIn(f'01{pid:02X}:{data}', ' '.join(raw for _, _, raw in car.notes))
            shared = [at for at, cmd in car.asked if pid in pids_of(cmd) and len(pids_of(cmd)) > 1]
            self.assertLess(max(shared), 10)
        self.assertGreater(rates['rpm'], 11.7)
        self.assertEqual(set(car.noted('load_pct')), {35.3})
        self.assertGreater(len(car.noted('load_pct')), 800)
        # Two bytes where a car has banks 3 and 4: learnt, then read along with the gauges.
        four = Car(LIKELY | {0x06: '82C0', 0x1D: 'FF'})
        four.poll(120)
        self.assertEqual(set(four.noted('stft3_pct')), {50.0})
        self.assertGreater(len(four.noted('stft3_pct')), 40)

    def test_the_other_ecus_answers_never_become_a_gauge(self):
        car = Car(others=({0x0C: 'FFFF', 0x49: '80'}, {0x05: 'FF', 0xA4: '03400D7A'}))
        car.poll(120)
        self.assertEqual({row['rpm'] for measured, row in car.rows if measured == 'rpm'}, {2400.25})
        self.assertEqual({row['coolant_c'] for measured, row in car.rows if measured == 'coolant_c'}, {90})
        self.assertEqual(set(car.noted('gear_ratio')), {3.45})

    def test_gauges_that_turn_to_one_by_one_take_the_rest_with_them(self):
        car = Car()
        car.change = lambda cmd, reply, seconds: (b'NO DATA', .2) if len(pids_of(cmd)) > 1 and car.now > 60 else None
        car.poll(400)
        self.assertIn('single-PID after 5 incomplete replies', car.out.getvalue())
        together = [at for at, cmd in car.asked if at > 70 and len(pids_of(cmd)) > 1]
        self.assertEqual([round(b - a, -1) for a, b in zip(together, together[1:])], [120])  # Tried again, ever more rarely.
        late = [at for at, values, _ in car.notes if at > 100 and values]
        self.assertGreater(len(late), 200)
        self.assertLess(len(late), 1200)
        self.assertGreater(car.hz('rpm', 100, 400), .95 * 10.58)

    def test_a_line_a_minute_after_connecting_and_every_half_hour(self):
        car = Car()
        car.poll(3700)
        self.assertEqual(len(car.ways), 3)
        self.assertRegex(car.ways[0], r'^OBD extras: ride 1/3, share 1/3, alone 1/2: \d+ PIDs, [\d.]+ values, [\d.]+ requests and '
                                      r'[\d.]+ gauge readings a second, [\d.]+% of the time$')


class OwnersCarTests(unittest.TestCase):
    """No 5E and nothing past 4C, behind an adapter whose replies vary by more than extras cost."""
    PIDS = {pid: data for pid, data in LIKELY.items() if pid not in (0x5E, 0x2F, 0x44, 0x4D, 0x4E, 0x51)}
    FIRST = 'pedal_d_pct', 'maf_gps', 'load_pct', 'timing_deg'

    def car(self, **options):
        return Car(self.PIDS, radio=random.Random(4), **options)

    def test_what_the_owner_looks_at_comes_each_second_and_the_gauges_stay(self):
        plain, car = self.car(), self.car()
        before, after = plain.poll(1800, note=False), car.poll(1800)
        self.assertTrue(car.rows[-1][1]['obd_multi'])
        self.assertGreater(after['rpm'], .95 * before['rpm'])
        for name in self.FIRST:
            self.assertGreater(len(car.noted(name)), 1800, name)

    def test_read_one_by_one_pedal_and_maf_come_every_two_seconds_and_the_rest_in_turn(self):
        plain, car = self.car(step=.025), self.car(step=.025)
        before, after = plain.poll(1800, multi=False, note=False), car.poll(1800, multi=False)
        self.assertGreater(after['rpm'], .95 * before['rpm'])
        for name in self.FIRST[:2]:
            self.assertGreater(len(car.noted(name)), 850, name)
        for name in ('load_pct', 'timing_deg', 'stft_pct', 'rail_gauge_kpa'):  # Within 60-90 s.
            self.assertGreater(len(car.noted(name)), 20, name)
        for gauge in ('coolant_c', 'voltage_v', 'intake_c'):  # Never blank.
            self.assertNotIn(None, [row[gauge] for at, row in car.rows[100:]], gauge)

    def test_one_unlucky_probe_does_not_leave_the_gauges_one_by_one(self):
        car = self.car()
        car.change = lambda cmd, reply, took: (b'NO DATA', .2) if len(pids_of(cmd)) > 1 and car.now < 30 else None
        car.poll(300)
        out = car.out.getvalue()
        self.assertIn('OBDLink: single-PID fallback', out)
        self.assertIn('OBDLink: multi-PID again 010C0B0D11', out)
        self.assertGreater(car.hz('rpm', 100, 300), 1.15 * car.hz('rpm', 10, 60))
        self.assertGreater(len([1 for at, values, _ in car.notes if at > 100 and 'pedal_d_pct' in values]), 200)

    def test_an_engine_that_starts_is_reason_to_try_again_at_once(self):
        car = self.car()
        car.change = lambda cmd, reply, took: (b'NO DATA', .2) if len(pids_of(cmd)) > 1 and car.now < 400 else (
            (b'41 0C 00 00', took) if car.now < 400 and pids_of(cmd) == {0x0C} else None)
        car.poll(500)
        again = [at for at, cmd in car.asked if len(pids_of(cmd)) > 1 and at > 400]
        self.assertLess(again[0], 407)

    def test_the_link_failing_as_they_are_tried_again_is_not_held_against_the_adapter(self):
        car = self.car()
        car.change = lambda cmd, reply, took: (b'NO DATA', .2) if len(pids_of(cmd)) > 1 and car.now < 30 else None
        car.hangs = lambda cmd: len(pids_of(cmd)) > 1 and car.now > 30
        with self.assertRaises(TimeoutError) as raised:
            car.poll(300)
        self.assertNotIsInstance(raised.exception, dm_obd.ProbeTimeout)
        car.change = lambda cmd, reply, took: (b'NO DATA', .2) if len(pids_of(cmd)) > 1 else None
        car.hangs, before = lambda cmd: False, len(car.asked)
        car.poll(900)  # Once in this run is enough: on the next connection only as it begins.
        self.assertFalse([cmd for at, cmd in car.asked[before + 60:] if len(pids_of(cmd)) > 1])

    def test_reading_together_that_does_not_last_is_tried_ever_more_rarely(self):
        car, tries, last = self.car(), [], [-60]

        def for_a_while(cmd, reply, took):  # 15 s, each time.
            if len(pids_of(cmd)) < 2:
                return None
            if car.now - last[0] > 30:
                tries.append(car.now)
            last[0] = car.now
            return (b'NO DATA', .2) if car.now - tries[-1] > 15 else None

        car.change = for_a_while
        car.poll(3600)
        self.assertEqual([round((b - a) / 60) for a, b in zip(tries, tries[1:])], [1, 2, 4, 8, 15, 15])

    def test_codes_and_names_are_asked_at_a_stand_only(self):
        car = self.car(parked=0)
        car.poll(300)
        self.assertFalse([cmd for _, cmd in car.asked if cmd in dm_pids.SERVICES])
        car = self.car(parked=60)
        car.poll(300)
        asked = [at for at, cmd in car.asked if cmd in dm_pids.SERVICES]
        self.assertEqual(len(asked), len(SERVICES))
        self.assertLess(max(asked), 61)

    def test_a_pid_that_answered_once_is_never_given_up_for_a_stall(self):
        car = self.car()
        car.poll(120, multi=False)
        car.hangs = lambda cmd: cmd.startswith('0110') and car.now > 125
        with self.assertRaises(TimeoutError):
            car.poll(120, multi=False)
        car.hangs = lambda cmd: False
        car.poll(900, multi=False)
        self.assertGreater(len([1 for at, values, _ in car.notes if at > 500 and 'maf_gps' in values]), 100)


class GivingWayTests(unittest.TestCase):
    """From 60 s on, for 120 s, the car answers requests with extras in another way."""

    def fault(self, change, seconds=900, **options):
        car = Car(**options)

        def changed(cmd, reply, took):
            if 60 < car.now < 180 and extra(cmd):
                return change(cmd, reply)

        car.change = changed
        car.poll(seconds)
        return car

    def check(self, car, within=5, share=.95):
        """The gauges keep their rates but for the first seconds; it all comes back later."""
        for name in FAST:
            self.assertGreater(car.hz(name, 60 + within, 180), share * car.hz(name, 20, 60), name)
            self.assertGreater(car.hz(name, 180, 900), .97 * car.hz(name, 20, 60), name)
        self.assertGreater(len(car.noted('maf_gps', 780)), .8 * 120 / 60 * len([1 for at, v, _ in car.notes if 0 < at < 60 and 'maf_gps' in v]))
        self.assertGreater(sum('from now on' in line for line in car.ways), 1)

    def test_slow_failed_and_lost_answers(self):
        refused = b'NO DATA', .2
        for name, answer, every in (
                ('refused', refused, 1), ('0.3 s', .3, 1), ('0.12 s', .12, 1), ('0.09 s', .09, 1), ('one of two refused', refused, 2),
                ('one of four refused', refused, 4), ('one of five 0.9 s', .9, 5), ('one of seven 0.9 s', .9, 7),
                ('garbled', (b'0F0\r0: 41 0C\r7: ZZ', .06), 1), ('one of ten garbled', (b'41 0C 25', .06), 10)):
            turn = []

            def change(cmd, reply):
                turn.append(1)
                if not len(turn) % every:
                    return answer if isinstance(answer, tuple) else (reply, answer)

            with self.subTest(name):
                self.check(self.fault(change), 10, .93)

    def test_step_by_step_and_not_all_at_once(self):
        car = self.fault(lambda cmd, reply: (reply, .12) if len(pids_of(cmd)) > 5 else None)
        steps = [line for line in car.ways if 'from now on' in line]
        self.assertIn('ride 3/3', steps[0])  # The first of them, now and then.
        self.assertGreater(len([1 for at, values, _ in car.notes if 80 < at < 180 and values]), 200)
        self.assertFalse(any(line.endswith('off') for line in steps))

    def test_a_hiccup_now_and_then_changes_nothing(self):
        turn = []

        def hiccup(cmd, reply, took):
            turn.append(1)
            return ((b'NO DATA', .2) if len(turn) % 50 else (reply, .3)) if not len(turn) % 25 else None

        plain, car = Car(), Car()
        plain.change = car.change = hiccup
        before = plain.poll(3600, note=False)
        turn.clear()
        after = car.poll(3600)
        self.assertGreater(after['rpm'], .95 * before['rpm'])
        early, late = (len([1 for at, values, _ in car.notes if start < at < start + 600 and values]) for start in (300, 2900))
        self.assertGreater(late, .9 * early)  # No PID is lost to them over time.
        self.assertGreater(len(car.noted('load_pct', 3300)), 400)

    def test_a_way_gives_way_pauses_longer_each_time_and_returns_a_step_at_a_time(self):
        way, now, downs = Way('share', ((2, 20, 1), (1, 13, 1))), 0.0, []
        while now < 6000:
            now += 1
            if way.size(now) is not None and way.judge(now, .3, True, .067):
                downs.append(now)
        pauses = [round(b - a) for a, b in zip(downs, downs[1:])]
        self.assertGreater(pauses[1], PAUSE_S - 1)
        self.assertEqual(sorted(pauses[1:]), pauses[1:])
        self.assertLess(pauses[-1], MAX_PAUSE_S + 10)
        now = downs[-1] + MAX_PAUSE_S
        self.assertEqual(way.size(now), (1, 13, 1))
        for _ in range(12):
            self.assertIsNone(way.judge(now, .05, False, .067))
        self.assertEqual((way.size(now + 5), way.size(now + MAX_PAUSE_S)), ((1, 13, 1), (2, 20, 1)))

    def test_a_pid_that_answers_only_alone_is_read_alone_and_tried_again_ever_less_often(self):
        for reply in (None, (b'41 0C 25', .06)):  # Left out of the reply, or the whole of it spoilt.
            car = Car()

            def refusing(cmd, before, took):
                if len(pids_of(cmd)) > 1 and 0x04 in pids_of(cmd):
                    return reply or (car.answer(cmd.replace('04', 'FE', 1) if ' ' in cmd else cmd)[0], took)

            car.change = refusing
            rates = car.poll(3600)
            with self.subTest(reply):
                shared = [at for at, cmd in car.asked if 0x04 in pids_of(cmd) and len(pids_of(cmd)) > 1]
                self.assertLess(len(shared), 14)
                self.assertGreater(len(car.noted('load_pct')), 100)  # Every half minute.
                self.assertGreater(len(car.noted('timing_deg')), 5000)
                self.assertGreater(rates['rpm'], .95 * 11.98)

    def test_the_next_connection_goes_on_where_the_last_one_had_come_to(self):
        car = Car(most=4)
        car.poll(30)
        for _ in range(8):  # The link drops every half minute.
            before = len(car.asked)
            car.poll(30)
            self.assertLessEqual(sum(len(pids_of(cmd)) > 4 for _, cmd in car.asked[before:]), 5)
        self.assertEqual([len(pids_of(cmd)) > 4 for at, cmd in car.asked if at < 30].count(True), 8)
        self.assertGreater(len(car.noted('maf_gps', 200)), 25)
        self.assertGreater(sum(len(pids_of(cmd)) > 4 for at, cmd in car.asked if at > 30), 0)  # It is still tried again.

    def test_a_late_answer_now_and_then_does_not_end_them_for_a_long_drive(self):
        for share, most in ((.01, 6), (.02, 6), (.01, 4)):
            chance, car = random.Random(3), Car(most=most)
            car.change = lambda cmd, reply, took: (reply, .15) if extra(cmd) and chance.random() < share else None
            with self.subTest(share=share, most=most):
                rates = car.poll(2400)
                minutes = [sum(60 * i <= at < 60 * i + 60 for at, values, _ in car.notes if 'fuel_rate_lph' in values) for i in range(40)]
                self.assertGreater(sum(count > 20 for count in minutes), 36)
                self.assertGreater(rates['rpm'], .97 * 11.98)

    def test_a_steady_fault_is_met_ever_more_rarely_and_across_connections(self):
        for drops in (3000, 200):  # One connection, or a stop every 200 s.
            car, downs = Car(), 0
            car.change = lambda cmd, reply, took: (reply, .4) if extra(cmd) and car.now % 200 > 10 else None
            for _ in range(0, 6000, drops):
                car.poll(drops)
                downs += sum('from now on' in line for line in car.ways)
            with self.subTest(drops=drops):
                self.assertGreater(car.hz('rpm', 30, 6000), .95 * 11.98)
                self.assertLess(downs, 60)

    def test_what_is_remembered_never_brings_back_a_way_the_connection_does_not_have(self):
        for multi in (True, False):
            car = Car()
            car.past.ways = {'ride': (1, 50, 120, 0, False), 'share': (3, 50, 120, 2, False), 'alone': (1, 50, 120, 0, False)}
            car.poll(200, multi)
            shared = [at for at, cmd in car.asked[20:] if len(pids_of(cmd)) > 4 or len(pids_of(cmd)) > 1 and 0x0C not in pids_of(cmd)]
            with self.subTest(multi=multi):
                self.assertEqual(bool(shared), multi)
            off = Car()
            off.past.ways = dict(car.past.ways)
            off.poll(100, multi, off='no-fuel is there')
            self.assertFalse(any(extra(cmd) for _, cmd in off.asked if cmd[:4] not in ('0160', '0180', '01A0', '01C0')))

    def test_the_gauges_alone_when_he_wants_from_the_next_request_on_and_all_of_it_again(self):
        for multi in (True, False):
            car = Car()
            car.poll(180, multi, off=lambda: 'chosen in the settings' if 60 < car.now < 120 else None)
            asked = [cmd for at, cmd in car.asked if 60.3 < at < 119.9]
            with self.subTest(multi=multi):
                self.assertTrue(asked)
                self.assertFalse([cmd for cmd in asked if extra(cmd)])
                self.assertFalse([at for at, *_ in car.notes if 60.5 < at < 120])
                self.assertGreater(len([at for at, values, _ in car.notes if at > 121 and values]), 10)
                self.assertIn('OBD extras: off, gauges only: chosen in the settings', car.ways)
            plain = Car()  # Exactly the requests there are without them.
            plain.poll(60, multi, note=False)
            chosen = Car()
            chosen.poll(60, multi, off='chosen in the settings')
            asked = [cmd for _, cmd in chosen.asked if cmd not in ('0160', '0180')]
            self.assertEqual(asked, [cmd for _, cmd in plain.asked[:len(asked)]])
            self.assertGreater(len(asked), 800)

    def test_every_pid_there_may_be_whatever_first_answers_are_lost(self):
        """One PID after the other beside the likely ones, with its first answers lost, for a car read each way."""
        for pid in (pid for pid in range(1, 0xE0) if pid % 32 and pid not in GAUGES and pid != 0x5C):
            data = LIKELY.get(pid, '80' * dm_pids.LENGTHS.get(pid, (5,))[0])
            for lost in (0, 1, 2, 9):
                for multi in (True, False):
                    car, asked = Car(GAUGES | {0x04: '5A', pid: data}, services={}), []

                    def first_lost(cmd, reply, took):
                        if pid in pids_of(cmd):
                            asked.append(cmd)
                            if len(asked) <= lost:
                                return b'NO DATA', .2

                    car.change = first_lost
                    car.poll(40, multi)
                    raw = any(f'01{pid:02X}:{data}' in raw for _, _, raw in car.notes)
                    self.assertNotIn('unexpected', car.out.getvalue(), f'{pid:02X} {lost} {multi}')
                    self.assertEqual(raw, lost < 9 and len(asked) > lost, f'{pid:02X} {lost} {multi}')

    def test_any_car_and_any_answer_end_neither_the_gauges_nor_the_extras(self):
        numbers = [pid for pid in range(1, 0xE0) if pid % 32]
        for seed in range(150):
            chance = random.Random(seed)

            def ecu(count):
                return {pid: chance.randbytes(chance.choice((*dm_pids.LENGTHS.get(pid, (chance.randint(1, 41),)) * 6,
                                                             chance.randint(1, 12)))).hex() for pid in chance.sample(numbers, count)}

            engine = ecu(chance.choice((2, 10, 40, 120, 200))) | GAUGES
            services = {command: [chance.randbytes(chance.randint(0, 40)).hex() if chance.random() < .4 else message for message in messages]
                        for command, messages in SERVICES.items() if chance.random() < .8}
            car = Car(engine, others=[ecu(20) for _ in range(chance.choice((0, 0, 1, 2)))], most=chance.choice((6, 6, 5, 4, 3, 1)),
                      silent=[pid for pid in engine if pid not in GAUGES and chance.random() < chance.choice((0, .1, .5))],
                      iso=chance.random() < .15, step=chance.choice((-.01, 0, .013, .04)), services=services,
                      lost=[base for base in (0x60, 0x80, 0xA0) if chance.random() < .05])
            share, multi = chance.choice((0, .002, .02, .1)), chance.random() < .85

            def spoil(cmd, reply, took):
                if chance.random() >= share or cmd[:2] == '01' and int(cmd[2:4], 16) % 32 == 0:
                    return None
                torn = bytearray(reply or b'?')
                torn[chance.randrange(len(torn))] = chance.randrange(128)
                return chance.choice(((b'NO DATA', .2), (reply, .6), (bytes(torn), took), (reply[:chance.randrange(len(torn))], took),
                                      (b'BUFFER FULL', took), (b'', took), (b'7F0112', took), (b'000\r0: 41', took)))

            car.change = spoil
            for _ in range(2):  # Two connections.
                rates = car.poll(60, multi)
                self.assertNotIn('unexpected', car.out.getvalue(), f'seed {seed}')
            self.assertIsNone(car.past.over, f'seed {seed}')
            self.assertGreater(rates['rpm'], 2, f'seed {seed}')

    def test_an_error_in_the_extras_ends_them_alone_for_a_while(self):
        for name in ('riders', 'plain', 'shared', 'request', 'answered', '__init__', '_got', '_say'):
            for multi in (True, False):
                car, real = Car(), getattr(Extras, name)

                def failing(this, *args, **options):
                    if 20 < car.now < 40:
                        raise KeyError(0x65)
                    return real(this, *args, **options)

                with patch.object(Extras, name, failing), self.subTest(name, multi=multi):
                    if name == '__init__':
                        off = lambda: 'chosen' if car.now < 25 else None  # noqa: E731 - so that they begin in between.
                    else:
                        off = None
                    car.poll(400, multi, off=off)
                    errors = sum('unexpected KeyError' in line and 'paused' in line for line in car.ways)
                    self.assertEqual(errors, 0 if not multi and name in ('riders', 'plain', 'shared') else 1)
                    if errors:
                        self.assertFalse([cmd for at, cmd in car.asked if 41 < at < 140 and extra(cmd)])
                    self.assertGreater(len([at for at, values, _ in car.notes if at > 300 and values]), 50)
                    self.assertGreater(car.hz('rpm', 15, 45), .9 * (11.98 if multi else 10.58))
        always = Car()
        with patch.object(Extras, 'riders', lambda *_: 1 / 0):
            always.poll(4000)
        self.assertEqual(always.past.over, 'unexpected ZeroDivisionError')
        self.assertEqual(sum('paused' in line for line in always.ways), 4)
        self.assertGreater(always.hz('rpm', 0, 4000), .99 * 11.98)
        noted = Car()  # And what takes the values.
        noted.poll(300, note=lambda *_: 1 / 0)
        self.assertGreater(noted.hz('rpm', 0, 300), .99 * 11.98)

    def test_it_says_in_plain_words_when_fewer_are_read_and_when_all_again(self):
        car = Car()
        car.change = lambda cmd, reply, took: (reply, .3) if 60 < car.now < 90 and extra(cmd) else None
        car.poll(75)
        self.assertTrue(car.past.reduced)
        self.assertIn('OBD extras: reduced: fewer values than before, for the gauges', car.ways)
        car.poll(1500)
        self.assertFalse(car.past.reduced)
        self.assertIn('OBD extras: all of them again', car.ways)
        four = Car(most=4)  # What a car never did is nothing less.
        four.poll(600)
        self.assertFalse([line for line in four.ways if 'reduced' in line])


class SerialTests(unittest.TestCase):
    def test_a_connection_through_the_tty(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, slave)
        stop, car, notes, rows = threading.Event(), Car(), [], []
        car.until = 1e9

        def adapter():
            while not stop.is_set():
                buf = b''
                while not buf.endswith(b'\r'):
                    if not select.select([master], [], [], .1)[0]:
                        if stop.is_set():
                            return
                        continue
                    buf += os.read(master, 64)
                cmd = buf.strip().decode()
                reply = b'OK' if cmd.startswith('AT') else car(cmd)
                os.write(master, reply[:7])
                os.write(master, reply[7:] + b'\r\r>')

        def note(values, raw):
            notes.append((values, raw))
            if any('dtc_stored' in values for values, _ in notes) and len(notes) > 20:
                stop.set()

        thread = threading.Thread(target=adapter, daemon=True)
        thread.start()
        self.addCleanup(os.close, master)
        self.addCleanup(thread.join)
        self.addCleanup(stop.set)
        timer = threading.Timer(20, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with redirect_stdout(io.StringIO()):
            dm_obd.receive(os.ttyname(slave), lambda row, measured=None: rows.append(measured), stop, note=note)
        values = {name: value for values, _ in notes for name, value in values.items()}
        self.assertEqual((values['dtc_stored'], values['load_pct'], values['monitors']), ('none', 35.3, '00076500'))
        self.assertGreater(rows.count('rpm'), 5)


class DriveTests(unittest.TestCase):
    """Hours with the worker of SensorHub: connections that end, and what becomes of the extras."""

    def drive(self, hours, hangs, before=lambda now, hub, folder: None, **options):
        """The car, the hub and app.log. A connection that ends begins again after 8 s."""
        with tempfile.TemporaryDirectory() as folder:
            hub, stop, car = SensorHub(Path(folder)), threading.Event(), Car(hangs=hangs, **options)
            self.connections, out = [], io.StringIO()
            before(0, hub, Path(folder))

            def session(address, emit, stop_, multi, note, off, past):
                car.now += 3
                self.connections.append(car.now)
                before(car.now, hub, Path(folder))
                car.until, car.stop = hours * 3600, FakeStop(car.advance)
                car.past = past

                def noted(values, raw):
                    car.notes.append((car.now, values, raw))
                    note(values, raw)

                with patch.object(dm_obd, 'monotonic', lambda: car.now):
                    dm_obd._poll(car, lambda row, measured: car.at.append((car.now, measured)), car.stop, multi, noted, off, past)
                stop.set()

            with patch.object(dm_live, '_obd_session', session), patch.object(dm_live, 'monotonic', lambda: car.now), \
                    patch.object(stop, 'wait', car.advance), redirect_stdout(out):
                hub._run('obd', '00:11:22:33:44:55', stop)
        return car, hub, out.getvalue()

    @staticmethod
    def minutes(car, column='load_pct'):
        """The minutes with readings of it."""
        return {int(at // 60) for at, values, _ in car.notes if column in values}

    def test_a_radio_that_stalls_now_and_then_costs_minutes_of_six_hours_and_not_the_rest(self):
        chance = random.Random(5)
        for every in (3, 10):  # Minutes between two stalls, whatever is asked.
            with self.subTest(every=every):
                car, hub, out = self.drive(6, lambda cmd: chance.random() < 1 / (15 * 60 * every))
                self.assertIsNone(hub._past.over)
                self.assertGreater(len(self.minutes(car)), 360 * (.5 if every == 3 else .75))
                self.assertGreater(max(self.minutes(car)), 345)
                self.assertNotIn('off until', out)

    def test_extras_that_cost_the_connection_end_after_a_few_ever_rarer_tries(self):
        chance = random.Random(5)
        car, hub, out = self.drive(6, lambda cmd: extra(cmd) and chance.random() < 1 / 600)
        self.assertEqual(hub._past.over, 'requests with them end the connection')
        self.assertLess(len(self.connections), 12)
        self.assertGreater(car.hz('rpm', 0, 21600), .97 * 11.98)
        self.assertIn('OBD extras: off until the app restarts, gauges only: requests with them end the connection\n', out)

    def test_an_adapter_that_hangs_on_a_service_does_so_once(self):
        car, hub, out = self.drive(1, lambda cmd: not cmd.startswith('01'))
        self.assertEqual(len(self.connections), 2)
        self.assertEqual([cmd for _, cmd in car.asked if not cmd.startswith('01')], ['03'])
        self.assertGreater(len(self.minutes(car)), 55)
        self.assertGreater(len(self.minutes(car, 'maf_gps')), 55)

    def test_an_adapter_that_hangs_on_one_pid_or_page_does_so_once(self):
        for hangs in (lambda cmd: cmd.startswith('0165') and len(pids_of(cmd)) == 1, lambda cmd: cmd == '0180'):
            car, hub, out = self.drive(1, hangs, pids=ALL)
            self.assertEqual(len(self.connections), 2)
            self.assertGreater(len(self.minutes(car)), 55)

    def test_an_adapter_that_hangs_on_six_pids_does_so_twice_and_the_rest_is_asked_alone(self):
        car, hub, out = self.drive(2, lambda cmd: len(pids_of(cmd)) > 4)
        self.assertEqual(len(self.connections), 3)
        self.assertGreater(len(self.minutes(car)), 45)
        self.assertGreater(len(self.minutes(car, 'fuel_rate_lph')), 100)
        self.assertIsNone(hub._past.over)

    def test_connections_that_end_at_once_pause_them_ever_longer_and_never_end_them(self):
        """Not of a request: the link goes. `hurt`: only while they are asked."""
        for hurt in (True, False):
            state = {}

            def drops(cmd):
                car = state['car']
                if len(self.connections) != state.get('n'):
                    state.update(n=len(self.connections), since=car.now, extras=False)
                state['extras'] |= extra(cmd)
                state['since'] = state['since'] if state['extras'] or not hurt else car.now
                if car.now - state['since'] > 12 and (hurt or car.now < 1500):
                    raise OSError('gone')
                return False

            class Known(Car):
                def __init__(this, *args, **options):
                    super().__init__(*args, **options)
                    state['car'] = this

            with patch(f'{__name__}.Car', Known), self.subTest(hurt=hurt):
                car, hub, out = self.drive(2, drops)
                self.assertIn('paused for 10 min, gauges only: 3 connections ended at once', out)
                self.assertIsNone(hub._past.over)
                if hurt:
                    self.assertLess(len(self.connections), 20)
                else:
                    self.assertGreater(max(self.minutes(car)), 115)

    def test_the_file_is_looked_for_at_each_connection_and_short_ones_without_them_are_none_of_their_doing(self):
        def before(now, hub, folder):
            n = len(self.connections)
            if n == 1:
                (folder / 'no-fuel').touch()
            elif n == 6:
                (folder / 'no-fuel').unlink()
            self.states.append((n, hub.extras_state))

        self.states, state = [], {}

        def drops(cmd):
            if len(self.connections) != state.get('n'):
                state.update(n=len(self.connections), asked=0)
            state['asked'] += 1
            if state['asked'] > 100 and len(self.connections) < 8:
                raise OSError('gone')
            return False

        car, hub, out = self.drive(.2, drops, before)
        self.assertNotIn('paused', out)
        during = [cmd for at, cmd in car.asked if self.connections[2] < at < self.connections[4]]
        self.assertTrue(during)
        self.assertFalse([cmd for cmd in during if extra(cmd) or len(pids_of(cmd)) > 4])
        self.assertIn('off, gauges only: no-fuel is there', out)
        self.assertGreater(max(self.minutes(car)), 9)

    def test_an_error_nobody_expected_pauses_them(self):
        def broken(now, hub, folder):
            if len(self.connections) == 1:
                raise KeyError('x')

        car, hub, out = self.drive(.2, lambda cmd: False, broken)
        self.assertIn('paused for 2 min, gauges only: unexpected KeyError', out)
        self.assertGreater(max(self.minutes(car)), 9)


class SidecarTests(unittest.TestCase):
    KNOWN = {SUPPORTED: '05 0C 5E', 'fuel_type': 1}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'logs'
        self.frame = next(_Decoder().feed(MOVING))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))

    @staticmethod
    def rows(path, suffix='.car.csv'):
        with path.with_suffix(suffix).open(newline='') as source:
            return list(csv.reader(source))

    @staticmethod
    def cells(row):
        return {name: cell for name, cell in zip(COLUMNS, row[1:]) if cell}

    def record(self, car=True, folder=None, count=6, **options):
        hub = SensorHub(self.root, folder or self.folder)
        hub.log = SessionLog(folder or self.folder, **options)
        hub.log.start()
        if car:
            hub.note_car({SUPPORTED: '05 0C 5E'}, '')  # Before any sample: it waits for the run.
            hub.note_car({'fuel_type': 1, 'load_pct': 1.0}, '0151:01 0104:03')
        for i in range(count):
            hub.emit(dict(self.frame, itow_ms=1000 + 40 * i))
            hub.emit({'obd_connected': True, 'rpm': 900.0 + i, 'obd_multi': True}, 'rpm')
            if car:
                hub.note_car({'fuel_rate_lph': 10.0 + i}, f'015E:{200 + 20 * i:04X}')
        return hub

    def test_what_holds_for_the_car_then_its_readings_as_bytes_and_values_each_with_its_time(self):
        hub = self.record()
        hub.log.close()
        path = hub.log.path
        header, first, *rows = self.rows(path)
        self.assertEqual(header, ['received_utc', *COLUMNS])
        self.assertEqual(first[0], self.rows(path, '.csv')[1][0])
        self.assertEqual(self.cells(first), {'raw': '0151:01', SUPPORTED: '05 0C 5E', 'fuel_type': '1'})
        self.assertEqual([self.cells(row) for row in rows],
                         [{'raw': f'015E:{200 + 20 * i:04X}', 'fuel_rate_lph': f'{10.0 + i}'} for i in range(6)])
        self.assertTrue(all(row[-1] for row in rows))  # No blank end.
        self.assertEqual([row[0] for row in rows], sorted(row[0] for row in rows))
        self.assertEqual(path.with_suffix('.car.csv').stat().st_mode & 0o777, 0o600)
        # The bytes are enough to work the values out again.
        for row in rows:
            request, data = row[1].split(':')
            self.assertEqual(dm_pids.Reader({0x5E}).read(int(request[2:], 16), bytes.fromhex(data)), {'fuel_rate_lph': float(row[-1])})
        with path.with_suffix('.car.csv').open(newline='') as source:
            self.assertEqual([row['fuel_rate_lph'] for row in csv.DictReader(source)][1:], [f'{10.0 + i}' for i in range(6)])

    def test_every_run_and_every_file_of_it_begins_with_what_holds_for_the_car(self):
        hub = self.record(count=12, max_values=32)
        hub.replace_log(self.folder, None, None, True)
        hub.emit(self.frame)
        hub.log.start()
        hub.log.close()
        runs = list(self.folder.glob('*.closed'))
        self.assertGreater(len(runs), 3)
        for closed in runs:
            self.assertEqual(self.cells(self.rows(closed)[1]), {'raw': '0151:01', SUPPORTED: '05 0C 5E', 'fuel_type': '1'})
        hub.note_car({SUPPORTED: '0C'}, '')  # Another connection: another car, maybe.
        self.assertEqual(hub.log.known, ({SUPPORTED: '0C'}, ''))

    def test_a_file_that_goes_on_after_card_trouble_begins_with_a_sample(self):
        log = SessionLog(self.folder)
        log.known = {'fuel_type': 1}, '0151:01'
        log.append(self.frame)
        log._pending.get()  # In the file before.
        log.car({'fuel_rate_lph': 9.0}, '015E:00B4')
        time.sleep(.002)
        log.append(self.frame)
        log.car({'fuel_rate_lph': 10.0}, '015E:00C8')
        log.start()
        log.close()
        first, *rows = self.rows(log.path)[1:]
        self.assertEqual((first[0], self.cells(first)), (self.rows(log.path, '.csv')[1][0], {'raw': '0151:01', 'fuel_type': '1'}))
        self.assertEqual([self.cells(row)['fuel_rate_lph'] for row in rows], ['10.0'])
        self.assertLessEqual(first[0], rows[0][0])

    def test_every_other_file_is_the_same_byte_for_byte(self):
        files = {}
        for car in (True, False):
            folder = self.root / str(car)
            with patch('dm_recording.time', return_value=1.8e9), patch('dm_recording._elapsed', return_value=5):
                self.record(car, folder).log.close()
            files[car] = {p.name.split('.', 1)[1]: p.read_bytes() for p in folder.iterdir() if p.suffix != '.closed'}
        self.assertTrue(files[True].pop('car.csv'))
        self.assertEqual(files[True], files[False])

    def test_its_write_failing_costs_the_recording_nothing_and_it_adds_no_fsync(self):
        real_open, real_write, synced, aside = os.open, os.write, [], set()

        def opening(name, *args, **kwargs):
            if failing == 'open' and str(name).endswith('.car.csv'):
                raise OSError(28, 'full')
            fd = real_open(name, *args, **kwargs)
            (aside.add if str(name).endswith('.car.csv') else aside.discard)(fd)
            return fd

        def writing(fd, data):
            if failing == 'write' and fd in aside:
                raise OSError(5, 'I/O')
            return real_write(fd, data)

        real_sync = os.fsync
        with patch('dm_recording.os.open', opening), patch('dm_recording.os.write', writing), \
                patch('dm_recording.os.fsync', lambda fd: (synced.append(fd in aside), real_sync(fd))):
            for failing in ('open', 'write', None):
                hub = self.record()
                hub.log.close()
                self.assertEqual((hub.log.error, hub.log.trouble, hub.log.resumes), (False, None, 0))
                self.assertEqual([len(self.rows(hub.log.path, suffix)) for suffix in ('.csv', '.obd.csv')], [7, 7])
                self.assertEqual(hub.log.path.with_suffix('.car.csv').exists(), failing is None)
        self.assertIn('Car data not noted: OSError\n', self.out.getvalue())
        self.assertNotIn(True, synced)

    def test_a_row_that_cannot_be_written_costs_the_recording_nothing(self):
        hub = self.record()
        hub.note_car({'ecu_names': '\u5024'}, '')
        hub.emit(dict(self.frame, itow_ms=9000))
        hub.log.close()
        self.assertEqual((hub.log.error, hub.log.trouble), (False, None))
        self.assertEqual(len(self.rows(hub.log.path, '.csv')), 8)
        self.assertIn('Car data not noted: UnicodeEncodeError\n', self.out.getvalue())

    def test_nothing_without_a_run_and_never_a_run_of_its_own(self):
        hub = SensorHub(self.root, self.folder)
        hub.log.start()
        for _ in range(3):
            hub.note_car({'fuel_rate_lph': 1.0}, '015E:0014')
        hub.log.close()
        self.assertFalse(self.folder.exists() and list(self.folder.iterdir()))
        hub = self.record()
        hub.log.close()
        hub.log.path.with_suffix('.fuel.csv').write_text('received_utc\n')  # From 0.8.2: deleted with its run.
        stray = self.folder / 'racebox-20260101-000000-abcd1234.car.csv'  # Its run was deleted by an older version.
        stray.write_text('received_utc\n')
        self.assertEqual(count_runs(self.folder), (1, hub.log.path.stem))
        self.assertEqual(unsent(self.folder), [hub.log.path])
        browser = SessionBrowser(self.folder)
        browser.open(None)
        with patch('dm_sessions.monotonic', side_effect=[0, 1]):
            for button in ('X', 'Y'):
                browser.act(button, None)
        self.assertEqual(list(self.folder.iterdir()), [stray])

    def test_a_card_that_is_behind_gets_the_samples_first(self):
        log = SessionLog(self.folder)  # Its writer is not running: the queue only fills.
        log.append(self.frame)
        for _ in range(log._pending.maxsize):
            log.car({'fuel_rate_lph': 1.0}, '015E:0014')
        self.assertLess(log._pending.qsize(), log._pending.maxsize * .13)
        self.assertFalse(log.error)

    def test_a_whole_connection_through_the_worker(self):
        hub = SensorHub(self.root, self.folder)
        hub.log.start()
        car = Car(ALL, others=({0x05: '82', 0xA4: '03400D7A'},))

        def session(address, emit, stop, multi, note, off, past):
            def noted(values, raw):  # 100 s pass at once here: the writer keeps up, as on a drive.
                deadline = time.monotonic() + 5
                while hub.log._pending.qsize() > 50 and time.monotonic() < deadline:
                    time.sleep(.001)
                note(values, raw)

            car.until, car.stop = 100, FakeStop(car.advance)
            try:
                with patch.object(dm_obd, 'monotonic', lambda: car.now):
                    dm_obd._poll(car, emit, car.stop, multi, noted, off, past)
            finally:
                hub_stop.set()

        hub_stop = threading.Event()
        with patch.object(dm_live, '_obd_session', session):
            hub._run('obd', '00:11:22:33:44:55', hub_stop)
        hub.log.close()
        rows = [self.cells(row) for row in self.rows(hub.log.path)[1:]]
        self.assertEqual(rows[0][SUPPORTED].split(), [f'{pid:02X}' for pid in sorted(ALL)])
        self.assertGreater(sum('fuel_rate_lph' in row for row in rows), 90)
        self.assertEqual({row['fuel_level_pct'] for row in rows if 'fuel_level_pct' in row}, {'50.2'})
        self.assertEqual({row['calibration_ids'] for row in rows if 'calibration_ids' in row}, {'39910-99X00'})
        self.assertGreater(len({name for row in rows for name in row}), 115)
        self.assertTrue(all('raw' in row for row in rows[1:] if SUPPORTED not in row))


class ScreenTests(unittest.TestCase):
    """設定 > 接続機器 > 車のデータ and グラフ, with buttons."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ui = self.open()

    def open(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.root)
        ui.notice = None  # The words at the start are test_open's.
        opened(self, ui)
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.web.close)
        ui.hub.addresses = {'obd': '00:11:22:33:44:55'}
        ui._enter(SETTINGS, ui._settings_panel('devices'))
        ui.toast = ('', 0)
        return ui

    def connect(self, pids=ALL, seconds=90, **options):
        """What such a car gives in the first minutes, all at once."""
        car = Car(pids, **options)
        car.poll(seconds, note=lambda values, raw: self.ui.hub.note_car(values, raw))
        for row, measured in ((row, measured) for measured, row in car.rows[-40:]):
            self.ui.hub.emit(row, measured)
        self.ui.update()
        return car

    def drawn(self):
        with Texts() as texts:
            self.ui.render()
        self.assertEqual(texts.faults(), [])
        return [str(string) for string, *_ in texts.boxes]

    def choose(self):
        while self.ui.settings_item.key != 'car':
            self.ui.act('DOWN')

    def test_the_row_says_how_many_and_opens_the_list(self):
        self.choose()
        self.assertEqual((self.ui.settings_item.label, self.ui.settings_item.a), ('車のデータ', ''))
        self.ui.act('A')
        self.assertIsNone(self.ui.car_list)
        self.drawn()
        self.connect()
        rows = self.ui.car_rows
        self.assertEqual((self.ui.settings_item.label, self.ui.settings_item.a), (f'車のデータ（{len(rows)} 項目）', '一覧'))
        self.drawn()
        self.ui.act('A')
        seen = []
        for _ in range(len(rows)):
            seen += self.drawn()
            self.ui.act('DOWN')
        for _, label, value, unit in rows:
            self.assertIn(label, seen)
            self.assertIn(f'{value} {unit}'.rstrip(), seen)
        self.assertEqual(self.ui.car_list, len(rows) - 9)
        self.ui.act('LEFT')
        self.assertEqual(self.ui.car_list, len(rows) - 18)
        self.ui.act('B')
        self.assertEqual((self.ui.car_list, self.ui.panel.key), (None, 'devices'))

    def test_names_values_and_units_in_plain_words(self):
        self.connect()
        rows = {label: (value, unit) for _, label, value, unit in self.ui.car_rows}
        for label, shown in (('エンジン回転数', ('2400', 'rpm')), ('エンジン負荷', ('35.3', '%')), ('水温', ('90', '°C')), ('外気温', ('20', '°C')),
                             ('燃料流量', ('10.00', 'L/h')), ('空燃比の指令値 λ', ('0.900', '')), ('燃料の種類', ('ガソリン', '')),
                             ('OBD の規格', ('JOBD', '')), ('故障コード（確定）', ('なし', '')), ('故障コード（保留）', ('P0301', '')),
                             ('制御プログラムの番号', ('39910-99X00', '')), ('対応している PID', (f'{len(ALL)} 個', '')),
                             ('PID 83', ('80' * 6, '')), ('PID 83（7 バイト目から）', ('80' * 3, ''))):
            self.assertEqual(rows[label], shown, label)

    def test_every_way_out_of_the_list_closes_it(self):
        self.connect(LIKELY)
        for button, panel in (('A', 'devices'), ('B', 'devices'), ('L2', 'record'), ('R2', 'web'), ('SELECT', 'devices')):
            with self.subTest(button):
                self.ui._enter(SETTINGS, self.ui._settings_panel('devices'))
                self.choose()
                self.ui.act('A')
                self.assertEqual(self.ui.car_list, 0)
                self.ui.act(button)
                self.assertEqual((self.ui.car_list, self.ui.panel.key), (None, panel))
                self.ui.menu_open = False
        few = self.open()
        self.ui = few
        self.connect({0x0C: '2581', 0x0D: '46', 0x06: '82'}, services={})
        self.choose()
        for button in ('A', 'DOWN', 'RIGHT'):
            few.act(button)
            self.drawn()
        self.assertEqual(few.car_list, 0)

    def test_all_by_default_the_gauges_alone_with_left_and_right_and_kept(self):
        ui = self.ui
        self.assertEqual((ui.fuel_data, ui.hub.extras_wanted, ui.hub._only_gauges()), (True, True, None))
        self.choose()
        for button, wanted, value in (('RIGHT', False, '計器だけ'), ('LEFT', True, '全部（標準）'), ('LEFT', False, '計器だけ')):
            ui.act(button)
            self.assertEqual((ui.settings_item.value, ui.settings_item.change), (value, True))
            self.assertEqual((ui.hub.extras_wanted, json.loads(ui.config.read_text())['fuel_data']), (wanted, wanted))
            self.assertIn(value, self.drawn())
        self.assertEqual(ui.hub._only_gauges(), 'chosen in the settings')
        self.connect()
        self.assertEqual(ui.settings_item.label, '車のデータ')
        rows = {label: value for _, label, value, _ in ui.car_rows}
        self.assertEqual((rows['エンジン回転数'], rows['エンジン負荷']), ('2400', '--'))  # Nothing old as if it were now.
        self.ui = ui = self.open()
        self.assertEqual((ui.hub.extras_wanted, ui.hub.extras_state), (False, 'gauges'))
        ui.config.write_text(json.dumps({'fuel_data': 'off'}))  # Not a choice: ignored.
        self.assertTrue(self.open().hub.extras_wanted)

    def test_fuel_switched_off_in_an_older_version_is_the_gauges_alone(self):
        self.ui.config.write_text(json.dumps({'fuel_data': False}))
        self.assertFalse(self.open().hub.extras_wanted)

    def test_a_plain_word_on_the_row_and_below_it_when_not_all_is_read(self):
        ui, past = self.ui, Past()
        self.connect()
        now = time.monotonic()
        with redirect_stdout(io.StringIO()):
            past._pause(now, 110, 'x')
        for state, change, row, below in (
                ('all', {}, f'車のデータ（{ui.car_count} 項目）', '車が出す値をすべて'),
                ('reduced', {'reduced': True}, '車のデータ（一部を減らし中）', '一部の値を減らして'),
                ('paused', {'_until': past._until, '_why': 'x'}, '車のデータ（休止中）', 'あと約 2 分は'),
                ('over', {'over': 'x'}, '車のデータ（停止中）', '再起動まで')):
            ui.hub._past = Past()
            vars(ui.hub._past).update(change)
            for chosen in (False, True):
                ui.row['devices'] = 2 if chosen else 0
                with self.subTest(state, chosen=chosen):
                    self.assertEqual(ui.hub.extras_state, state)
                    drawn = self.drawn()
                    self.assertIn(row, [item.label for item in ui.settings_items()])
                    self.assertEqual(any(below in text for text in drawn), chosen)
        ui.hub._no_extras_there = True
        self.assertEqual((ui.hub.extras_state, ui.settings_items()[2].label), ('file', '車のデータ（計器だけ）'))
        self.assertTrue(any('no-fuel' in text for text in self.drawn()))

    def test_a_graph_of_each_value_the_car_gives(self):
        ui = self.ui
        ui._enter(0, [p.key for p in DRIVES[0].panels].index('graph'))
        self.assertFalse(set(ui.graph_choices) & set(EXTRAS))
        self.connect()
        ui.act('A')
        offered = [key for key in ui.graph_choices if key in EXTRAS]
        self.assertGreater(len(offered), 80)
        self.assertNotIn('fuel_type', offered)
        for _ in range(0, len(ui.graph_choices), 9):
            self.drawn()
            ui.act('RIGHT')
        ui.act('B')
        now = time.monotonic()
        for first in range(0, len(offered), 6):
            lanes = [[key, 60] for key in (offered + offered)[first:first + 6]]
            ui.graph['street'] = lanes
            for i in range(20):
                ui.traces.add_car(now - 20 + i, {key: 10 + i * (1 if i % 2 else -1) for key, _ in lanes})
            drawn = self.drawn()
            for key, _ in lanes:
                self.assertIn(EXTRAS[key].label, drawn)
        while ui.graph_choices[ui.graph_pick or 0] != 'load_pct':
            ui.act('A') if ui.graph_pick is None else ui.act('DOWN')
        ui.act('A')
        self.assertEqual(ui.graph['street'][0], ['load_pct', 60])
        self.assertEqual(json.loads(ui.config.read_text())['graph']['street'][0], ['load_pct', 60])
        again = self.open()
        self.ui = again
        self.assertEqual(again.graph['street'][0], ['load_pct', 60])
        again._enter(0, [p.key for p in DRIVES[0].panels].index('graph'))
        self.assertIn('データなし', self.drawn())
        again.hub.note_car({SUPPORTED: '05 0C'}, '')
        again.update()
        again.display._graph_at = 0
        self.assertIn('この車は返しません', self.drawn())


if __name__ == '__main__':
    unittest.main()
