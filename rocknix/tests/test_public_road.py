# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""No lap times on public roads: the timer takes none, and what 0.9.1 and older timed round Jingu Gaien, then a circuit
here, is on no screen. The recorded files stay as they are."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import pygame as pg

from dm_model import Course, Lap, LapTimer, load_courses
from dm_recording import SessionLog
from dm_sessions import SessionBrowser
from dm_stats import Found, Run, day_of
from dm_summary import figures
from dm_timing import PositionTimer
from drive_mode_ui import DRIVES, HISTORY, STATS, DriveModeUI
from layout import Texts, opened
from test_stats import frame


ROAD = next(course for course in load_courses() if course.id == 'jingu-gaien')
FUJI = next(course for course in load_courses() if course.id == 'fuji')
OLD_GAIEN = Course(dict(id='jingu-gaien', name='Jingu Gaien', name_ja='神宮外苑', kind='circuit', public_road=True,
                        points=ROAD.latlon[:-1], sectors_m=[460, 920]))
LAPS = Lap(1, 91.37, [30.11, 31.22, 30.04]), Lap(2, 95.48, [32.15, 32.26, 31.07])
TIMES = '1:31.37', '1:35.48', '91.37', '95.48', '30.11', '31.22', '30.04', '32.15', '32.26', '31.07'


def record(folder, course, hint, start, laps=LAPS):
    """A minute of driving as the app records it, with its laps. Its .csv."""
    clock = [start.timestamp()]
    with patch('dm_recording.time', lambda: clock[0]), patch('dm_recording._elapsed', lambda: clock[0]):
        log = SessionLog(folder, course)
        log.start()
        log.hint = hint
        for i in range(60):
            clock[0] += 1
            log.append(frame(i * 1000, 36.0, start + timedelta(seconds=i)))
        for lap in laps:
            log.lap(lap)
        log.close()
    assert not log.error
    return log.path


class TimerTests(unittest.TestCase):
    def test_the_timer_takes_no_public_road_whatever_its_data_say(self):
        for course in (OLD_GAIEN, ROAD):
            timer = LapTimer(course)
            position = PositionTimer(course, timer)
            for s in range(-40, int(2.2 * course.length_m), 5):
                self.assertIsNone(position.update(*course.latlon_at(s % course.length_m), 10 + s / 10, True))
            self.assertEqual((timer.laps, timer.lap_no, timer.elapsed), ([], 0, None))


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.logs = self.root / 'drive-logs'
        self.day = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)

    def entries(self):
        browser = SessionBrowser(self.logs)
        browser.open(None)
        self.assertEqual(browser.message, '')
        return browser.entries


class RecordingTests(Case):
    """By what is stored with a recording: the timing line in its VBO, the course in its .mode.csv."""

    def laps(self, course, hint, without=()):
        path = record(self.logs, course, hint, self.day)
        for suffix in without:
            path.with_suffix(suffix).unlink()
        entry, = self.entries()
        path.unlink()
        return len(entry.laps), entry.best

    def test_laps_of_a_public_road_are_left_out_by_either(self):
        for hint, without in ((('circuit', 'jingu-gaien'), ()), (('circuit', 'jingu-gaien'), ('.vbo',)),
                              (('street', ''), ()), (('touge', 'hakone-main'), ()), (('drag', ''), ('.mode.csv',))):
            with self.subTest(hint=hint, without=without):
                self.assertEqual(self.laps(OLD_GAIEN, hint, without), (0, None))

    def test_laps_of_a_closed_course_stay_also_with_a_pass_chosen_beside_it(self):
        for hint, without in ((('circuit', 'fuji'), ()), (('circuit', 'fuji'), ('.vbo',)), (('touge', 'hakone-main'), ()),
                              (('touge', 'hakone-main'), ('.vbo',)), (('street', ''), ('.vbo', '.mode.csv'))):
            with self.subTest(hint=hint, without=without):
                self.assertEqual(self.laps(FUJI, hint, without), (2, 91.37))


class ScreenTests(Case):
    def setUp(self):
        super().setUp()
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'), \
                patch('drive_mode_ui.destination', lambda index: (self.logs, None)):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root / 'config')
        opened(self, self.ui)
        self.addCleanup(self.ui.history.close)
        self.addCleanup(self.ui.hub.close)
        self.ui.notice, self.ui.toast = None, ('', 0)

    def drawn(self):
        with Texts() as texts:
            self.ui.render()
        self.assertEqual(texts.faults(), [])
        return ' | '.join(str(string) for string, *_ in texts.boxes)

    def look(self):
        """The newest run's details, once its numbers are there."""
        ui = self.ui
        ui._enter(HISTORY)
        ui.history.set_available(True)
        ui.history.detail(0, None)
        ui.history.summary_job.join()
        ui.history.poll()
        self.assertIsNotNone(ui.history.summary, ui.history.summary_error)

    def screens(self, course, hint):
        """{screen: every string on it}, of a run and the one before it."""
        ui, shown = self.ui, {}
        for days in (0, 1):
            path = record(self.logs, course, hint, self.day + timedelta(days=days))
            if not days:
                self.look()
                ui.history.act('RIGHT', None)
                ui.history.act('A', None)
                self.assertEqual(ui.history.message, '次回目標を保存しました')
        ui._enter(HISTORY)
        self.assertEqual(len(ui.history.entries), 2)
        shown['list'] = self.drawn()
        self.look()
        shown['detail'] = self.drawn()
        for screen, key in (('goal', 'RIGHT'), ('advice', 'A')):
            self.look()
            ui.history.act(key, None)
            self.assertEqual(ui.history.view, 'vehicle')
            ui.history.act('A', None)
            self.assertEqual(ui.history.view, {'goal': 'goal', 'advice': 'send'}[screen], ui.history.message)
            shown[screen] = self.drawn() + '\n'.join(ui.history.lines)
        self.look()
        ui.history.act('X', None)
        shown['delete'] = self.drawn()
        ui._enter(HISTORY)
        runs = [(p, Run.of(day_of(found.start_ns / 1e9), found)) for p in sorted(self.logs.glob('racebox-????????-??????-????????.csv'))
                if (found := figures(self.logs, p, threading.Event()))]
        ui.stats.collector.found = Found(tuple(runs))
        ui._enter(HISTORY, STATS)
        shown['statistics'] = self.drawn()
        index = [mode.key for mode in DRIVES].index('circuit')
        for panel in ('lap', 'ghost'):
            ui._enter(index, [p.key for p in DRIVES[index].panels].index(panel))
            shown[panel] = self.drawn()
        return shown

    def test_no_screen_shows_a_time_of_gaien_and_the_rest_and_the_files_stay(self):
        shown = self.screens(OLD_GAIEN, ('circuit', 'jingu-gaien'))
        for screen, words in shown.items():
            with self.subTest(screen=screen):
                self.assertEqual([time for time in TIMES if time in words], [])
        self.assertNotIn('LAP', shown['detail'].replace('LAPS', ''))
        self.assertIn('2026/12/2', shown['list'])
        self.assertIn('590', shown['detail'])  # m
        for path in self.logs.glob('*.laps.csv'):
            self.assertEqual(path.read_text(), 'lap,time_s,sector_1_s,sector_2_s,sector_3_s\n'
                             '1,91.37,30.11,31.22,30.04\n2,95.48,32.15,32.26,31.07\n')
        self.assertEqual(len(list(self.logs.glob('*.laps.csv'))), 2)

    def test_a_closed_course_shows_its_laps_in_the_list_and_the_details(self):
        shown = self.screens(FUJI, ('circuit', 'fuji'))
        self.assertIn('1:31.37', shown['list'])
        for time in ('1:31.37', '1:35.48', '30.11', '32.26', 'BEST'):
            self.assertIn(time, shown['detail'])


class ChoiceTests(Case):
    def open(self, config):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'), \
                patch('drive_mode_ui.destination', lambda index: (self.logs, None)):
            ui = DriveModeUI(windowed=True, config_dir=config)
        opened(self, ui)
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.hub.close)
        return ui

    def test_settings_with_gaien_as_the_circuit_start_with_the_first_one(self):
        config = self.root / 'config'
        config.mkdir()
        (config / 'settings.json').write_text(json.dumps({'routes': {'circuit': 'jingu-gaien', 'touge': 'usui'}}))
        ui = self.open(config)
        self.assertEqual((ui.timer.course.id, ui.course['touge'].id), (ui.routes('circuit')[0].id, 'usui'))
        self.assertFalse(any(course.public_road for course in ui.routes('circuit')))
        self.assertIs(ui.hub.log.course, ui.timer.course)
        ui.render()

    def test_gaien_is_a_road_with_a_line_that_closes_and_no_times(self):
        ui = self.open(self.root / 'config')
        ui.notice, ui.toast = None, ('', 0)
        ui.hub.log.folder, ui.hub.log.enabled = self.logs, True
        ui._enter([mode.key for mode in DRIVES].index('touge'), 0)
        ui.course_cursor['touge'] = [course.id for course in ui.routes('touge')].index('jingu-gaien')
        timer = ui.timer
        ui.act('A')
        self.assertIs(ui.timer, timer)
        road = ui.course['touge']
        self.assertEqual((road.latlon[0], road.sectors_m), (road.latlon[-1], []))
        self.assertAlmostEqual(road.length_m, 1379.8, delta=.1)
        ui.tm.fix = '3D'
        ui.tm.lat, ui.tm.lon = road.latlon_at(1370)  # On the piece that closes it.
        ui._fix(1)
        self.assertAlmostEqual(ui.progress['touge'], 1370, places=3)
        with Texts() as texts:
            ui.render()
        self.assertEqual(texts.faults(), [])
        words = [string for string, *_ in texts.boxes]
        for word in ('神宮外苑', '東京都', '四谷角筈線', '一周・時計回りの一方通行', '日曜・祝日は車両通行不可', '公道・現在地のみ／計測なし'):
            self.assertIn(word, words)


if __name__ == '__main__':
    unittest.main()
