# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The graph panel: what its lines hold, what they never invent, and choosing what they show."""
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pygame as pg

from dm_core import T
from dm_graph import BUCKETS, CHANNELS, LANES, SPANS, Trace, Traces
from dm_live import OBD_EMPTY
from dm_model import Telemetry
from dm_obd import FIELDS
from drive_mode_ui import DRIVES, DriveModeUI
from layout import Texts, opened


def fill(trace, start, stop, step, value):
    t = start
    while t < stop:
        trace.add(t, value(t) if callable(value) else value)
        t += step


class TraceTests(unittest.TestCase):
    def test_a_line_runs_from_the_left_at_the_span_to_the_right_edge_now(self):
        trace = Trace(gap_s=.5)
        fill(trace, 0, 1000.05, .1, lambda t: t)
        for span in SPANS:
            with self.subTest(span=span):
                run, = trace.runs(span, 1000)
                columns = [x for x, _ in run]
                self.assertEqual((columns[0], columns[-1]), (0, BUCKETS - 1))
                self.assertEqual(columns, sorted(columns))
                self.assertAlmostEqual(run[0][1], 1000 - span, delta=2 * span / BUCKETS)
                self.assertAlmostEqual(run[-1][1], 1000, delta=.11)
                low, high = trace.extent(span, 1000)
                self.assertAlmostEqual(low, 1000 - span, delta=2 * span / BUCKETS)
                self.assertAlmostEqual(high, 1000, delta=.11)

    def test_a_gap_is_a_break_in_every_span_and_nothing_is_drawn_across_it(self):
        for span, gap in ((30, 5), (60, 5), (300, 20), (900, 60), (300, 1), (900, 1)):
            with self.subTest(span=span, gap=gap):
                trace = Trace(gap_s=.5)
                middle = 2000 - span / 2
                fill(trace, 2000 - span, middle, .1, 1.0)
                fill(trace, middle + gap, 2000, .1, 3.0)
                runs = trace.runs(span, 2000)
                for run in runs:  # Also with the gap inside one column.
                    self.assertEqual(len({v for _, v in run}), 1)
                before, after = runs[0], runs[-1]
                self.assertEqual((before[0][1], after[0][1]), (1.0, 3.0))
                self.assertEqual(trace.extent(span, 2000), (1.0, 3.0))
                if gap > 2 * span / BUCKETS:  # Long enough for a column of its own: an empty stretch.
                    self.assertEqual(len(runs), 2)
                    empty = after[0][0] - before[-1][0] - 1
                    self.assertAlmostEqual(empty, gap * BUCKETS / span, delta=2)

    def test_the_time_since_the_last_reading_is_empty_and_an_old_line_leaves(self):
        trace = Trace(gap_s=.5)
        fill(trace, 0, 100, .1, 7.0)
        run, = trace.runs(60, 130)  # 30 s on, nothing received.
        self.assertAlmostEqual(run[-1][0], BUCKETS / 2, delta=2)
        self.assertEqual(trace.runs(60, 161), [])
        self.assertIsNone(trace.extent(60, 161))
        self.assertTrue(trace.runs(900, 161))  # Still inside a quarter of an hour.

    def test_a_slow_reading_is_one_line_in_the_shortest_span(self):
        trace = Trace(gap_s=3)
        fill(trace, 0, 40, 1.25, 88.0)  # Coolant as the MX+ answers it: a column in every six.
        run, = trace.runs(30, 40)
        self.assertGreater(len(run), 20)

    def test_a_peak_inside_a_column_is_kept(self):
        trace = Trace(gap_s=1.5)
        fill(trace, 0, 900, .1, .2)
        trace.add(900, 1.13)
        trace.add(900.1, -.4)
        self.assertEqual(trace.extent(900, 901), (-.4, 1.13))
        self.assertIn(1.13, [v for _, v in trace.runs(900, 901)[-1]])

    def test_zero_is_a_reading_and_nothing_is_none(self):
        trace = Trace(gap_s=1)
        self.assertEqual((trace.runs(60, 10), trace.extent(60, 10)), ([], None))
        trace.add(10, 0)
        self.assertEqual((trace.extent(60, 10), trace.runs(60, 10)), ((0, 0), [[(BUCKETS - 1, 0)]]))

    def test_memory_and_points_stay_bounded_over_a_day(self):
        trace = Trace(gap_s=.5)
        sizes = trace.nbytes
        for i in range(24 * 3600):
            trace.add(i, math.sin(i))
            trace.add(i + .3, -math.sin(i))
        self.assertEqual(trace.nbytes, sizes)
        for span in SPANS:
            self.assertLessEqual(sum(map(len, trace.runs(span, 24 * 3600))), 320)

    def test_a_late_reading_goes_where_it_was_measured_and_a_very_old_one_nowhere(self):
        trace = Trace(gap_s=2)
        trace.add(100, 1.0)
        trace.add(101, 5.0)
        trace.add(100.5, 9.0)  # A Bluetooth batch, in receiver time.
        columns = dict((v, x) for x, v in trace.runs(30, 101)[0])
        self.assertLess(columns[1.0], columns[9.0])
        self.assertLess(columns[9.0], columns[5.0])
        trace.add(1, 50.0)
        self.assertEqual(trace.extent(30, 101), (1.0, 9.0))


class TracesTests(unittest.TestCase):
    """Fed as SensorHub.apply does: only what was measured by that sample."""

    def setUp(self):
        self.tm, self.traces = Telemetry(), Traces()

    def sample(self, at, source, **values):
        for key, value in values.items():
            setattr(self.tm, key, value)
        self.traces.add(at, self.tm, source)

    def points(self, channel, now, span=60):
        return [v for run in self.traces.runs(channel, span, now) for _, v in run]

    def test_a_reading_held_on_screen_is_not_drawn_as_measured(self):
        self.sample(0, 'coolant_c', obd_connected=True, coolant_c=80.0)
        for i in range(1, 30):  # Other PIDs answer for 3 s; coolant is only held.
            self.sample(i / 10, 'rpm', rpm=900.0 + i)
        self.assertEqual(len(self.points('coolant_c', 3)), 1)
        self.assertGreater(len(self.points('rpm', 3)), 5)
        self.sample(3, None, rpm=None)  # No reply: nothing measured.
        self.assertEqual(max(self.points('rpm', 3)), 929)

    def test_boost_needs_both_pressures(self):
        self.sample(0, 'map_kpa', obd_connected=True, map_kpa=150.0)
        self.assertEqual(self.points('boost_bar', 0), [])
        self.sample(.1, 'map_kpa', baro_kpa=100.0)
        self.assertEqual(self.points('boost_bar', .1), [.5])

    def test_speed_breaks_where_its_source_changes(self):
        for i in range(10):
            self.sample(i / 10, 'racebox', racebox_connected=True, fix='3D', speed_gnss=50.0)
            self.sample(i / 10, 'speed_obd', speed_obd=48.0)
        self.assertEqual(set(self.points('speed', 1)), {50.0})
        for i in range(10, 20):
            self.sample(i / 10, 'racebox', fix='NO FIX', speed_gnss=None)
            self.sample(i / 10, 'speed_obd', speed_obd=48.0)
        runs = [{v for _, v in run} for run in self.traces.runs('speed', 60, 2)]
        self.assertEqual((runs[0], runs[-1], max(map(len, runs))), ({50.0}, {48.0}, 1))

    def test_g_comes_from_the_racebox_alone(self):
        self.sample(0, 'racebox', racebox_connected=True, lon_g=-.4, lat_g=0.0)
        self.sample(.4, 'rpm', rpm=2000.0)
        self.assertEqual((self.points('lon_g', 1), self.points('lat_g', 1)), ([-.4], [0.0]))
        self.sample(.5, 'racebox', racebox_connected=False, lon_g=None, lat_g=None)
        self.assertEqual(self.points('lon_g', 1), [-.4])

    def test_a_channel_is_absent_only_once_the_car_is_known_not_to_answer_it(self):
        self.assertFalse(any(self.traces.absent(key) for key in CHANNELS))
        zc33s = dict.fromkeys(FIELDS, True) | {'oil_c': False}
        self.sample(0, 'rpm', obd_connected=True, rpm=900.0, obd_support=zc33s)
        self.assertEqual([key for key in CHANNELS if self.traces.absent(key)], ['oil_c'])
        self.sample(1, None, **OBD_EMPTY)  # Disconnected: still this car.
        self.assertTrue(self.traces.absent('oil_c'))
        unread = {field: True for field in FIELDS if field not in ('oil_c', 'voltage_v')}
        self.sample(5, 'rpm', obd_connected=True, rpm=900.0, obd_support=unread)  # Its last bitmap did not come.
        self.assertEqual([key for key in CHANNELS if self.traces.absent(key)], ['oil_c'])
        self.sample(9, 'rpm', obd_connected=True, rpm=900.0, obd_support=zc33s | {'oil_c': True})
        self.assertFalse(self.traces.absent('oil_c'))


class GraphPanelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = 1000.0
        self.enterContext(patch('time.monotonic', side_effect=lambda: self.now))
        self.enterContext(patch('dm_live.monotonic', side_effect=lambda: self.now))
        self.ui = self.open()

    def open(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.root)
        ui.notice = None  # The words at the start are test_open's.
        opened(self, ui)
        self.addCleanup(ui.history.close)
        ui.hub.log.folder, ui.hub.log.enabled = self.root, True
        ui.toast = ('', 0)
        return ui

    def graph(self, mode='street'):
        idx = [m.key for m in DRIVES].index(mode)
        self.ui._enter(idx, [p.key for p in DRIVES[idx].panels].index('graph'))

    def drive(self, seconds, obd=True, **values):
        """`seconds` of OBD and RaceBox samples through the hub, as received."""
        row = dict(OBD_EMPTY, obd_connected=True, obd_support=dict.fromkeys(FIELDS, True) | {'oil_c': False},
                   rpm=2000.0, coolant_c=88.0, intake_c=31.0, map_kpa=151.0, baro_kpa=101.0) | values
        for i in range(int(seconds * 10)):
            self.now += .1
            if obd:
                for name in ('rpm', 'map_kpa', *(('coolant_c', 'intake_c') if i % 10 == 0 else ())):
                    self.ui.hub.emit(row, name)
            self.ui.hub.apply(self.ui.tm, self.ui.estimator, self.now, self.ui._fix)

    def drawn(self):
        with Texts() as texts:
            self.ui.render()
            return [string for string, *_ in texts.boxes]

    def test_every_driving_mode_has_a_graph_last_with_its_own_first_lines(self):
        expected = {'street': ['coolant_c', 'intake_c', 'boost_bar', 'rpm', 'speed', 'voltage_v'],
                    'circuit': ['speed', 'rpm', 'coolant_c', 'boost_bar', 'lat_g', 'lon_g'],
                    'touge': ['boost_bar', 'coolant_c', 'lat_g', 'lon_g', 'rpm', 'speed'],
                    'drag': ['speed', 'boost_bar', 'rpm', 'lon_g', 'coolant_c', 'intake_c']}
        self.assertEqual({key: [c for c, _ in lanes] for key, lanes in self.ui.graph.items()}, expected)
        for mode in DRIVES:
            self.assertEqual(mode.panels[-1].key, 'graph')
        for channel, span in sum(self.ui.graph.values(), []):  # A quarter of an hour for what is slow.
            self.assertEqual(span, 900 if channel in ('coolant_c', 'intake_c', 'oil_c', 'voltage_v') else 60)

    def test_readings_now_lowest_and_highest_are_in_the_units_chosen(self):
        self.graph()
        self.drive(3, map_kpa=61.0)
        self.drive(3, coolant_c=91.0)
        drawn = self.drawn()
        for string in ('水温', '91', 'MAX  91', 'MIN  88', '吸気温', 'ブースト', '+0.50', 'MAX  +0.50', 'MIN  -0.40', '15 分', '60 秒'):
            self.assertIn(string, drawn)
        self.ui.units.update(temp='°F', pressure='kPa')
        drawn = self.drawn()
        for string in ('196', 'MIN  190', '°F', '+50', 'MIN  -40', 'kPa'):
            self.assertIn(string, drawn)

    def test_an_absent_channel_says_so_and_is_never_a_zero(self):
        self.ui.graph['street'][0] = ['oil_c', 900]  # From a settings file, or chosen before the car answered.
        self.graph()
        drawn = self.drawn()
        self.assertEqual(drawn.count('データなし'), 6)  # Nothing received yet, whatever the reason.
        self.assertNotIn('この車は返しません', drawn)
        self.drive(3, voltage_v=14.1)
        self.ui.graph['street'][4:] = [['rpm', 60], ['rpm', 60]]
        drawn = self.drawn()
        self.assertEqual(drawn.count('この車は返しません'), 1)
        self.assertEqual(drawn.count('--'), 1)
        self.now += 1
        with Texts() as texts:
            ui = self.ui
            ui.render()
            cell = [string for string, box, _ in texts.boxes if box.right <= 320 and 88 <= box.centery < 200]
        self.assertCountEqual(cell, ['油温', '15 分', '--', '°C', 'データなし', 'この車は返しません'])
        self.ui.act('A')
        self.assertNotIn('油温', self.drawn())  # Not offered either.

    def test_a_lost_connection_leaves_a_gap_and_the_line_before_it(self):
        self.graph()
        self.ui.graph['street'] = [['rpm', 60]] * 6
        self.drive(10)
        self.drive(10, obd=False)
        self.assertIsNone(self.ui.tm.rpm)
        drawn = self.drawn()
        self.assertIn('--', drawn)
        self.assertIn('MAX  2000', drawn)
        self.assertNotIn('データなし', drawn)
        self.drive(10, rpm=4000.0)
        self.assertEqual(len(self.ui.traces.runs('rpm', 60, self.now)), 2)
        self.ui.render()
        # Two columns of plots, 2 px a column of theirs, to x 310 and 630 (now). The gap was 10 to 20 s ago.
        def inked(right, top, ago):
            x = round(right - ago * 2 * BUCKETS / 60)
            return any(self.ui.screen.get_at((x, y))[:3] == tuple(DRIVES[0].color) for y in range(top + 45, top + 110))
        for right in (310, 630):
            for top in (88, 200, 312):
                with self.subTest(right=right, top=top):
                    self.assertEqual([inked(right, top, ago) for ago in (5, 12, 15, 18, 25)], [True, False, False, False, True])

    def test_up_down_choose_the_line_left_right_its_span_and_the_choice_is_kept(self):
        ui = self.ui
        self.graph()
        panel = ui.panel
        self.assertEqual(ui.graph['street'][0], ['coolant_c', 900])
        for button, span in (('RIGHT', 900), ('LEFT', 300), ('LEFT', 60), ('LEFT', 30), ('LEFT', 30), ('RIGHT', 60)):
            ui.act(button)
            self.assertEqual(ui.graph['street'][0], ['coolant_c', span])
            self.assertIs(ui.panel, panel)  # ←→ never leaves this panel.
        ui.act('DOWN')
        ui.act('LEFT')
        ui.act('UP')
        ui.act('UP')
        ui.act('LEFT')
        expected = [['coolant_c', 60], ['intake_c', 300], ['boost_bar', 60], ['rpm', 60], ['speed', 60], ['voltage_v', 300]]
        self.assertEqual(ui.graph['street'], expected)
        self.assertEqual(json.loads(ui.config.read_text())['graph']['street'], expected)
        self.assertEqual(self.open().graph['street'], expected)

    def test_up_and_down_walk_through_all_six_and_wrap(self):
        ui = self.ui
        self.graph()
        walked = []
        for _ in range(7):
            walked.append(ui.graph_lane)
            ui.act('DOWN')
        self.assertEqual(walked, [0, 1, 2, 3, 4, 5, 0])
        self.graph('circuit')
        ui.graph_lane = 0
        ui.act('UP')
        self.assertEqual(ui.graph_lane, 5)
        ui.act('A')
        self.assertIn('6 番目の項目', self.drawn())

    def test_a_opens_the_list_a_takes_a_reading_and_b_leaves_it(self):
        ui = self.ui
        self.graph('drag')
        ui.act('DOWN')
        ui.act('A')
        drawn = self.drawn()
        for channel in CHANNELS.values():
            self.assertIn(channel.label, drawn)
        ui.act('DOWN')
        ui.act('B')
        self.assertEqual((ui.graph['drag'][1], ui.panel.key, ui.menu_open), (['boost_bar', 60], 'graph', False))
        ui.act('A')
        ui.act('DOWN')  # After ブースト: 水温.
        ui.act('A')
        self.assertEqual(ui.graph['drag'][1], ['coolant_c', 900])
        self.assertIsNone(ui.graph_pick)
        ui.act('B')
        self.assertTrue(ui.menu_open)

    def test_l2_r2_y_and_select_leave_the_list_without_choosing(self):
        ui = self.ui
        for button in ('L2', 'Y', 'SELECT', 'L1'):
            with self.subTest(button):
                self.graph('drag')
                ui.act('A')
                ui.act('DOWN')
                ui.act(button)
                self.assertIsNone(ui.graph_pick)
                self.assertEqual(ui.graph['drag'], [list(lane) for lane in LANES['drag']])
                ui.menu_open = False

    def test_unreadable_lanes_in_settings_fall_back_to_the_first_ones(self):
        first = {key: [list(lane) for lane in lanes] for key, lanes in LANES.items()}
        good = [['rpm', 30], ['voltage_v', 900], ['oil_c', 300]]
        six = [*good, ['rpm', 60], ['load_pct', 60], ['lat_g', 900]]  # Also the same reading twice, as chosen.
        for saved, street in ((six, six), ([['rpm', 30]], None), (six[:4], None), (six + good, None), ([], None),
                              ([['rpm', 45]] * 3, None), ([['rpm', 45], *six[1:]], None), ([['gear', 60]] * 3, None),
                              ('rpm', None), ([[['rpm'], 60]] * 3, None), ([['rpm', True]] * 3, None)):
            with self.subTest(saved=saved):
                self.ui.config.write_text(json.dumps({'graph': {'street': saved, 'moon': good}}))
                self.assertEqual(self.open().graph, first | ({'street': street} if street else {}))
        self.ui.config.write_text(json.dumps({'units': {'speed': 'mph'}}))  # 0.7.11 and older: none.
        self.assertEqual(self.open().graph, first)

    def test_three_lanes_of_0_9_0_stay_the_first_three_and_defaults_not_among_them_follow(self):
        for mode, saved, rest in (
                ('street', [['coolant_c', 300], ['intake_c', 900], ['boost_bar', 30]], ['rpm', 'speed', 'voltage_v']),
                ('street', [['rpm', 30], ['voltage_v', 900], ['oil_c', 300]], ['speed', 'coolant_c', 'intake_c']),
                ('drag', [['load_pct', 60], ['load_pct', 60], ['coolant_c', 60]], ['lon_g', 'intake_c', 'speed'])):
            with self.subTest(mode=mode, saved=saved):
                self.ui.config.write_text(json.dumps({'graph': {mode: saved}}))
                ui = self.open()
                self.assertEqual(ui.graph[mode], saved + [[key, CHANNELS[key].span] for key in rest])
                ui._save()
                self.assertEqual(self.open().graph, ui.graph)

    def test_it_is_redrawn_at_most_ten_times_a_second_but_a_button_shows_at_once(self):
        ui = self.ui
        self.graph()
        self.drive(5)
        with patch.object(ui.traces, 'runs', wraps=ui.traces.runs) as runs:
            for _ in range(30):  # A second of frames.
                self.now += 1 / 30
                ui.render()
            drawn = 4  # Of the six: no speed and voltage here.
            self.assertLessEqual(runs.call_count, 11 * drawn)
            self.assertGreaterEqual(runs.call_count, 7 * drawn)
            runs.reset_mock()
            ui.act('LEFT')
            ui.render()
            self.assertEqual(runs.call_count, drawn)
            self.graph('circuit')
            ui._enter(0, 1)
            runs.reset_mock()
            self.now += 1
            ui.render()
            runs.assert_not_called()  # Nothing drawn for a panel that is not up.

    def test_the_warning_lines_follow_the_settings(self):
        ui = self.ui
        ui.graph['street'] = [['coolant_c', 60], ['rpm', 60], ['lon_g', 60]]
        self.graph()
        self.drive(2)
        def rows(color, top):
            return [y for y in range(top + 45, top + 110) if ui.screen.get_at((180, y))[:3] == tuple(color)]
        ui.render()
        coolant, redline = rows(T.warn, 88), rows(T.crit, 200)
        self.assertTrue(coolant and redline)
        ui.warn['coolant'] -= 8
        ui.setup.redline_rpm += 600
        self.now += 1
        ui.render()
        self.assertGreater(rows(T.warn, 88)[0], coolant[0])  # A lower temperature: further down.
        self.assertLess(rows(T.crit, 200)[0], redline[0])


if __name__ == '__main__':
    unittest.main()
