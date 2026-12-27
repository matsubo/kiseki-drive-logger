# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Recording starts and stops by the owner alone, goes on through everything else, and its absence is loud."""
from contextlib import redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dm_open
from dm_open import MAX_GAP_S, NOTE, OpenSession
from dm_recovery import recover
from dm_sessions import SessionBrowser, count_runs, unsent
from drive_mode_ui import DRIVES, HISTORY, MODES, SETTINGS
from layout import Texts, japanese
from open_drive import App, World


setUpModule = japanese


def refusing(error):
    """os.open, but for the note."""
    real = os.open

    def opening(path, *args, **kwargs):
        if str(path).endswith('recording.tmp'):
            raise error
        return real(path, *args, **kwargs)

    return patch('dm_open.os.open', opening)


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.world = World()
        self.out = self.enterContext(redirect_stdout(io.StringIO()))

    def app(self, **kwargs):
        app = self.enterContext(App(self.root, self.world, **kwargs))
        tell, self.told = app.ui.tell, []

        def telling(title, detail, *args, **kwargs):
            self.told.append(detail)
            tell(title, detail, *args, **kwargs)

        app.ui.tell = telling
        return app

    @property
    def note(self):
        return self.root / 'config' / NOTE


class StartStopTests(Case):
    def test_the_app_starts_stopped_and_nothing_but_the_owner_starts_it(self):
        app = self.app()
        ui = app.ui
        self.assertEqual((ui.notice.title, ui.record_state), ('記録していません', 'stopped'))
        app.speed = 0
        app.frames(3, draw=True)
        for mode in range(len(MODES)):
            for panel in range(len(MODES[mode].panels)):
                ui._enter(mode, panel)
        ui._enter(1, [p.key for p in MODES[1].panels].index('course'))
        ui.act('DOWN')
        ui.act('A')
        ui._enter(SETTINGS, ui._settings_panel('record'))
        ui.row['record'] = 1
        for button in ('RIGHT', 'A', 'LEFT', 'A', 'A'):
            ui.act(button)
        self.assertEqual(ui.settings_item.a, '')  # Nothing to apply: A starts nothing.
        ui.act('DOWN')
        ui.act('RIGHT')
        app.frames(3)
        self.assertFalse(ui.hub.log.enabled)
        self.assertFalse(app.logs.exists() and list(app.logs.iterdir()))
        self.assertFalse(self.note.exists())

    def test_each_way_he_starts_and_stops_it(self):
        app = self.app()
        ui = app.ui

        def row():
            ui._enter(SETTINGS, ui._settings_panel('record'))
            ui.row['record'] = 0
            ui.act('A')
            if ui.stop_window[1]:
                self.world.pass_(1)
                ui.act('A')

        def quit_():
            ui.act('START')
            self.world.pass_(1)
            ui.act('A')

        def finish():
            ui._enter(HISTORY)
            ui.act('A')
            ui.act('A')
            ui.act('A')

        for start, stop in ((app.hold, app.hold), (row, row), (app.hold, finish), (row, quit_)):
            with self.subTest(start=start.__name__, stop=stop.__name__):
                start()
                ui.render()
                self.assertEqual((ui.notice.title, app.played[-1]), ('記録を開始しました', 'beep'))
                session = json.loads(self.note.read_text())['session']
                self.assertEqual(session, ui.open.id)
                self.world.pass_(1)
                app.frames(5)
                self.assertGreater(len(app.sent), 0)
                stop()
                self.assertFalse(ui.hub.log.enabled)
                self.assertFalse(self.note.exists())
                self.assertIsNone(ui.open.id)
                ui.notice_until = None
                ui.quitting = None
                ui.render()
                self.assertEqual((ui.notice.title, app.played[-1]), ('記録を終了しました', 'double'))
                self.world.pass_(3)
        self.assertEqual(len(set(app.sessions().values())), 4)  # An ID for each.
        self.assertEqual(len(list(app.logs.glob('*.closed'))), 4)

    def test_quitting_before_the_first_sample_is_a_stop_too(self):
        app = self.app()
        app.hold()
        app.ui.act('START')
        self.world.pass_(1)
        with Texts() as texts:
            app.ui.render()
        self.assertTrue(any('記録中です' in str(string) for string, *_ in texts.boxes))
        app.ui.act('A')
        self.assertFalse(self.note.exists())

    def test_the_sounds_follow_the_setting(self):
        app = self.app()
        app.ui.camera_sound = False
        app.hold()
        self.assertEqual(app.played, [])

    def test_an_analysis_under_way_gives_way_to_the_recording(self):
        app = self.app()
        ui = app.ui
        ui.history.job = job = unittest.mock.Mock()
        app.hold()
        self.assertTrue(ui.hub.log.enabled)
        ui._coach_gate()
        job.cancel.assert_called()

    def test_the_card_is_changed_while_recording_in_the_same_session_but_never_for_none(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(5)
        ui._enter(SETTINGS, ui._settings_panel('record'))
        ui.row['record'] = 1
        ui.act('RIGHT')
        ui.act('A')
        app.frames(5)
        self.assertEqual((ui.storage_index, len(app.sessions()), len(set(app.sessions().values()))), (1, 2, 1))
        log = ui.hub.log
        app.card = False
        ui.act('RIGHT')
        ui.act('A')
        self.assertIs(ui.hub.log, log)
        self.assertTrue(log.enabled)
        self.assertEqual((ui.storage_index, ui.storage_cursor), (1, 1))

    def test_nothing_but_the_owner_ends_it_and_a_rest_stays_in_the_same_file(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.speed = 60
        app.frames(20, obd=True)
        path = ui.hub.log.path
        for mode in range(len(MODES)):
            ui._enter(mode)
            app.frames(2, draw=True)
        app.frames(4, gps=False, obd=True)  # The RaceBox gone,
        for _ in range(5 * 60):  # then five hours of a cold engine: neither input.
            self.world.pass_(60)
            ui.hub.emit({'racebox_connected': False, 'fix': 'NO FIX', 'speed_gnss': None, 'utc': None})
            ui.update()
            ui.render()
        app.frames(20, obd=True)
        self.assertTrue(ui.hub.log.enabled)
        self.assertEqual((ui.hub.log.path, list(app.sessions().values())), (path, [ui.open.id]))
        ui.hub.split_log(ui.timer.course)  # Another course: a new file of the same recording.
        app.frames(5)
        self.assertEqual((len(app.sessions()), set(app.sessions().values())), (2, {ui.open.id}))

    def test_a_long_recording_and_card_trouble_go_on_in_the_same_session(self):
        app = self.app()
        ui = app.ui
        ui.hub.max_values = 15 * 20
        app.hold()
        app.frames(50)
        ui.hub.log.close()
        self.assertGreater(len(app.sessions()), 2)
        self.assertEqual(set(app.sessions().values()), {ui.open.id})

    def test_a_card_that_fails_a_write_goes_on_in_a_new_file_of_the_same_session(self):
        app = self.app()
        with patch('dm_recording.RESUME_S', .05):
            app.hold()
            app.frames(10)
            log = app.ui.hub.log
            with patch.object(log, '_sync', side_effect=OSError(5, 'I/O')):
                app.frames(10)
                deadline = time.perf_counter() + 5
                while not log.error and time.perf_counter() < deadline:
                    time.sleep(.01)
            while log.error and time.perf_counter() < deadline:
                time.sleep(.01)
            app.frames(20)
        self.assertEqual((log.error, log.resumes >= 1), (False, True))
        app.hold()
        self.assertGreater(len(app.sessions()), 1)
        self.assertEqual(len(set(app.sessions().values()) - {None}), 1)

    def test_a_recorder_that_gave_up_is_started_again_in_the_same_session(self):
        app = self.app()
        app.hold()
        session = app.ui.open.id
        app.ui.hub.log.error, app.ui.hub.log.trouble, app.ui.hub.log.enabled = True, 'halted', False
        app.hold()
        self.assertEqual((app.ui.open.id, app.ui.notice.title), (session, '記録を続けています'))


class SidecarTests(Case):
    def test_it_is_beside_the_run_never_a_run_never_sent_and_goes_with_it(self):
        app = self.app()
        app.hold()
        app.frames(5)
        path = app.ui.hub.log.path
        app.hold()
        self.assertRegex(path.with_suffix('.session').read_text(), r'^[0-9a-f]{32}$')
        self.assertEqual(path.with_suffix('.session').stat().st_mode & 0o777, 0o600)
        stray = app.logs / 'racebox-20260101-000000-abcd1234.session'
        stray.write_text('0' * 32)
        self.assertEqual((count_runs(app.logs)[0], unsent(app.logs)), (1, [path]))
        from threading import Event
        from dm_web_recording import prepare_summary
        self.assertNotIn(path.with_suffix('.session').read_bytes(), prepare_summary(app.logs, path, Event()).body)
        browser = SessionBrowser(app.logs)
        browser.open(None)
        with patch('dm_sessions.monotonic', side_effect=[0, 1]):
            for button in ('X', 'Y'):
                browser.act(button, None)
        self.assertEqual(list(app.logs.iterdir()), [stray])

    def test_a_card_that_refuses_it_costs_the_recording_nothing(self):
        app = self.app()
        with patch('dm_recording.os.replace', side_effect=OSError(5, 'I/O')):
            app.hold()
            app.frames(12)
            app.ui.hub.log.close()
        log = app.ui.hub.log
        self.assertEqual((log.error, log.resumes), (False, 0))
        self.assertEqual(sum(1 for _ in log.path.open()) - 1, 12)
        self.assertEqual([path.name for path in app.logs.iterdir() if 'session' in path.name], [])

    def test_a_settings_folder_that_refuses_the_note_costs_the_recording_nothing(self):
        app = self.app()
        with refusing(OSError(30, 'read-only')):
            app.hold()
            app.frames(200)
            self.assertEqual((app.ui.hub.log.enabled, app.ui.hub.log.error), (True, False))
            app.hold()
        self.assertFalse(app.ui.hub.log.enabled)
        self.assertEqual(self.out.getvalue().count('Session: not noted: OSError'), 1)


class GoingOnTests(Case):
    """Cut off, and started again in another run of the app."""

    def cut(self, minutes=5):
        with App(self.root, self.world) as app:
            app.hold()
            app.speed = 60
            app.frames(minutes * 60, step=2)
            app.leave()
            return app.ui.open.id

    def test_in_the_same_boot_the_uptime_decides_whatever_the_clock_says(self):
        for gap, offset, goes_on in ((60, 0, True), (MAX_GAP_S - 60, 5 * 86400, True), (MAX_GAP_S - 60, -1.7e9, True),
                                     (MAX_GAP_S + 60, 0, False), (MAX_GAP_S + 60, -MAX_GAP_S, False)):
            with self.subTest(gap=gap, offset=offset):
                self.world = World(synchronised=False)
                session = self.cut()
                self.world.pass_(gap)
                self.world.offset = offset
                with App(self.root, self.world) as app:
                    self.assertEqual(app.ui.hub.log.enabled, goes_on)
                    self.assertIsNone(app.ui.open.doubt)
                    app.ui.render()
                    self.assertEqual(app.ui.notice.title, '記録を続けています' if goes_on else '記録していません')
                    app.frames(10)
                    self.assertEqual(app.ui.hub.log.enabled, goes_on)
                    self.assertEqual(app.ui.open.id, session if goes_on else None)
                    self.assertEqual(self.note.exists(), goes_on)
                    if goes_on:
                        self.assertEqual(app.ui.hub.log.path.with_suffix('.session').read_text(), session)
                        self.assertGreater(app.ui.open.seconds, 300)
                        app.hold()

    def test_after_a_boot_a_synchronised_clock_decides_at_once(self):
        for gap, goes_on in ((600, True), (MAX_GAP_S + 600, False)):
            with self.subTest(gap=gap):
                self.world = World()
                session = self.cut()
                self.world.reboot(gap, synchronised=True)
                with App(self.root, self.world) as app:
                    self.assertEqual((app.ui.open.id, app.ui.open.doubt), (session if goes_on else None, None))
                    app.hold() if goes_on else None

    CLOCKS = {'1970': -1.7e9, 'some days back': -4 * 86400, 'a day ahead': 86400, 'right by its RTC': 0}

    def test_after_a_boot_with_a_clock_nobody_vouches_for_it_goes_on_until_the_true_time_is_known(self):
        for name, offset in self.CLOCKS.items():
            for source in ('gps', 'synchronised'):
                with self.subTest(name, source=source):
                    self.world = World()
                    session = self.cut()
                    self.world.reboot(1800, offset)
                    with App(self.root, self.world) as app:
                        ui = app.ui
                        self.assertTrue(ui.hub.log.enabled)
                        app.frames(60, gps=False, obd=True)
                        self.assertIsNotNone(ui.open.doubt)
                        if source == 'gps':
                            app.frames(10)
                        else:
                            self.world.offset, self.world.synchronised = 0, True
                            app.frames(10, gps=False, obd=True)
                        self.assertIsNone(ui.open.doubt)
                        self.assertEqual((ui.open.id, ui.hub.log.enabled), (session, True))
                        self.assertEqual(ui.hub.log.session, session)
                        app.hold()

    def test_more_than_three_hours_after_all_while_driving_goes_on_as_another_session_and_says_so(self):
        for name, offset in self.CLOCKS.items():
            for source in ('gps', 'synchronised'):
                with self.subTest(name, source=source):
                    self.world = World()
                    session = self.cut()
                    self.world.reboot(9 * 3600, offset)
                    before = set(App.sessions(self.sessions_of()))
                    with App(self.root, self.world) as app:
                        ui = app.ui
                        app.speed = 50
                        app.frames(60, gps=False, obd=True)
                        self.assertEqual(ui.open.id, session)
                        if source == 'gps':
                            app.frames(3)
                        else:
                            self.world.offset, self.world.synchronised = 0, True
                            app.frames(6, gps=False, obd=True)
                        self.assertNotEqual(ui.open.id, session)
                        self.assertTrue(ui.hub.log.enabled)
                        ui.render()
                        self.assertEqual((ui.notice.title, app.played[-1]), ('別の記録で続けます', 'chime'))
                        app.frames(10, obd=True)
                        new = {name_: id_ for name_, id_ in app.sessions().items() if name_ not in before}
                        self.assertEqual(len(new), 2)  # What came before the true time, and since: both the new one's.
                        self.assertEqual(set(new.values()), {ui.open.id})
                        self.assertEqual(json.loads(self.note.read_text())['session'], ui.open.id)
                        self.assertLess(ui.open.seconds, 60)
                        app.hold()

    def sessions_of(self):
        from types import SimpleNamespace
        return SimpleNamespace(logs=self.root / 'card' / 'drive-logs')

    def test_more_than_three_hours_after_all_while_parked_it_stops_and_says_so(self):
        session = self.cut()
        self.world.reboot(9 * 3600, -4 * 86400)
        app = self.app()
        app.frames(5, gps=False, obd=True)
        app.frames(3)
        self.assertFalse(app.ui.hub.log.enabled)
        self.assertEqual((app.ui.notice.title, app.ui.notice.sound), ('記録していません', 'chime'))
        self.assertFalse(self.note.exists())
        self.assertEqual(list(app.sessions().values()).count(session), 1)  # Yesterday's alone.
        self.assertNotIn(None, app.sessions().values())

    def test_without_gps_and_any_time_source_it_goes_on(self):
        for offset in self.CLOCKS.values():
            with self.subTest(offset=offset):
                self.world = World()
                session = self.cut()
                self.world.reboot(9 * 3600, offset)
                with App(self.root, self.world) as app:
                    app.speed = 50
                    app.frames(600, step=2, gps=False, obd=True)
                    self.assertEqual((app.ui.open.id, app.ui.hub.log.enabled), (session, True))
                    app.hold()

    def test_a_doubt_outlives_another_restart_in_the_same_boot_but_not_rows_from_before_another_boot(self):
        """Nobody knows when those came: what he started goes on."""
        for boot in (False, True):
            with self.subTest(boot=boot):
                self.world = World()
                session = self.cut()
                self.world.reboot(9 * 3600, -1.7e9)
                with App(self.root, self.world) as app:
                    app.speed = 50
                    app.frames(30, gps=False, obd=True)
                    app.leave()
                self.world.reboot(60, -1.7e9) if boot else self.world.pass_(5)
                with App(self.root, self.world) as app:
                    app.speed = 50
                    self.assertEqual(app.ui.open.id, session)
                    app.frames(5, gps=False, obd=True)
                    app.frames(3)
                    self.assertEqual(app.ui.open.id == session, boot)
                    self.assertTrue(app.ui.hub.log.enabled)
                    app.hold()

    def test_two_boots_with_a_wrong_clock_do_not_end_a_parked_recording(self):
        session = self.cut()
        for _ in range(2):
            self.world.reboot(2 * 3600, -1.7e9)
            app = self.app()
            app.frames(30, gps=False, obd=True)
            app.leave()
        self.world.reboot(60, -1.7e9)
        app = self.app()
        app.frames(5)  # The true time: 4 hours after the last known one, a minute after the last row.
        self.assertEqual((app.ui.open.id, app.ui.hub.log.enabled, app.ui.open.doubt), (session, True, None))

    def test_the_drive_since_the_start_is_no_part_of_the_gap(self):
        session = self.cut()
        self.world.reboot(1800, -1.7e9)
        app = self.app()
        app.speed = 50
        app.frames(4 * 3600, step=20, gps=False, obd=True)
        app.frames(5)  # The first fix after four hours.
        self.assertIsNone(app.ui.open.doubt)
        self.assertEqual(app.ui.open.id, session)

    def test_a_refresh_that_comes_late_does_not_bring_a_stopped_recording_back(self):
        app = self.app()
        app.hold()
        app.hold()
        app.ui.open.save()
        self.assertFalse(self.note.exists())

    def test_he_stops_or_starts_anew_in_doubt_and_that_is_settled(self):
        self.cut()
        self.world.reboot(9 * 3600, -1.7e9)
        app = self.app()
        app.frames(5, gps=False, obd=True)
        app.hold()
        app.hold()
        session = app.ui.open.id
        app.speed = 50
        app.frames(10)
        self.assertEqual((app.ui.open.id, app.ui.hub.log.enabled), (session, True))

    def test_a_deploy_goes_on_and_after_a_stop_nothing_does(self):
        session = self.cut()  # The deploy closes the window, or SIGTERM.
        self.world.pass_(90)
        with App(self.root, self.world) as app:
            self.assertEqual(app.ui.open.id, session)
            app.frames(5)
            app.hold()
            app.leave()
        self.world.pass_(90)
        self.assertFalse(self.app().ui.hub.log.enabled)

    def test_the_card_comes_later_than_the_app(self):
        session = self.cut()
        self.world.pass_(60)
        app = self.app(card=False)
        app.frames(8, draw=True)
        ui = app.ui
        self.assertFalse(ui.hub.log.enabled)
        self.assertEqual((ui.notice.title, ui.notice.detail), ('記録を待っています', 'カードがありません'))
        self.assertIn('chime', app.played)
        app.frames(20, draw=True)
        ui.notice = None
        app.card = True
        app.frames(12, gps=False, draw=True)
        self.assertTrue(ui.hub.log.enabled)
        self.assertIsNone(ui.notice)  # Not before something is written.
        app.frames(3, draw=True)
        self.assertEqual(ui.notice.title, '記録を続けています')
        self.assertEqual(set(app.sessions().values()), {session})

    def test_waiting_for_its_card_it_can_be_stopped(self):
        self.cut()
        self.world.pass_(60)
        app = self.app(card=False)
        ui = app.ui
        app.frames(2)
        self.assertEqual((ui.phase, ui.chord_action), ('recording', '一時停止'))
        with Texts() as texts:
            ui.notice, ui.toast = None, ('', 0)
            ui.render()
        self.assertTrue(any('記録待ち' in str(string) for string, *_ in texts.boxes))
        self.assertEqual(texts.faults(), [])
        app.hold()
        self.assertEqual((ui.open.id, ui.notice.title, ui.chord_action), (None, '記録を終了しました', '記録開始'))
        self.assertNotIn('保存しました', ui.notice.detail)
        self.assertFalse(self.note.exists())
        app.card = True
        app.frames(12)
        self.assertFalse(ui.hub.log.enabled)

    def test_a_card_put_in_while_stopped_is_found_and_starts_nothing(self):
        app = self.app(card=False)
        ui = app.ui
        app.frames(6)
        self.assertEqual(ui.record_state, 'nocard')
        app.card = True
        app.frames(6)
        self.assertEqual((ui.record_state, ui.hub.log.enabled, ui.history.folder), ('stopped', False, app.logs))

    def test_a_damaged_note_starts_stopped(self):
        self.note.parent.mkdir(parents=True)
        for text in ('', '{', '[]', '{"session": 5}', '{"session": "x", "elapsed": 1}', '\0' * 200,
                     json.dumps({'session': 'a' * 32, 'elapsed': None}),
                     json.dumps({'session': '../' * 10 + 'ab', 'elapsed': 1})):
            self.note.write_text(text)
            with patch('dm_open._elapsed', lambda: 10.0):
                self.assertEqual(OpenSession(self.note.parent).restore(), 'unreadable', text)
        for extra in ({'utc': 'x'}, {'utc': 1e300, 'recorded': 'y', 'before': [], 'since': True}):
            self.note.write_text(json.dumps({'session': 'a' * 32, 'elapsed': 1, 'boot': 'b'} | extra))
            self.assertIsNotNone(OpenSession(self.note.parent).restore())

    def test_the_last_known_time_stays_in_the_note_where_nothing_was_received_since(self):
        for synchronised in (True, False):
            with self.subTest(synchronised=synchronised):
                self.world = World()
                self.cut()
                self.world.reboot(3600, synchronised=synchronised)
                with App(self.root, self.world) as app:
                    app.frames(20, gps=False)
                    self.world.synchronised = True  # At the latest now.
                    app.frames(10, gps=False)
                    self.assertIsNotNone(app.ui.open.id)
                    app.leave()
                self.world.pass_(1800)  # The same boot,
                with App(self.root, self.world) as app:
                    self.assertIsNotNone(app.ui.open.id)
                    app.leave()
                self.world.reboot(5400, synchronised=True)  # and another, 3 hours after the last sample.
                with App(self.root, self.world) as app:
                    self.assertIsNone(app.ui.open.id)

    def test_a_clock_called_synchronised_that_is_behind_is_wrong_and_ends_nothing(self):
        for gps in (True, False):
            with self.subTest(gps=gps):
                self.world = World()
                session = self.cut()
                self.world.reboot(10500, -86400, synchronised=True)
                with App(self.root, self.world) as app:
                    app.speed = 50
                    self.assertIsNotNone(app.ui.open.doubt)
                    app.frames(1800, step=2, gps=gps, obd=True)
                    app.leave()
                self.world.reboot(300, 0, synchronised=True)
                with App(self.root, self.world) as app:
                    self.assertEqual(app.ui.open.id, session)  # Without the GPS nobody knows when: it goes on.
                    app.hold()

    def test_a_doubt_settled_with_nothing_received_is_kept_at_once(self):
        self.cut()
        self.world.reboot(9000, -86400)
        with App(self.root, self.world) as app:
            app.frames(2, gps=False)
            self.world.offset, self.world.synchronised = 0, True
            app.frames(8, gps=False)
            self.assertIsNone(app.ui.open.doubt)  # Killed here: nothing more is written.
        self.world.pass_(3600)
        with App(self.root, self.world) as app:
            self.assertIsNone(app.ui.open.id)

    def test_a_crawl_counts_as_driving_and_drift_beside_a_standing_car_does_not(self):
        for obd, gps, driven in ((3.0, None, True), (None, 3.0, True), (0.0, 3.0, False), (None, .6, False)):
            with self.subTest(obd=obd, gps=gps):
                self.world = World()
                self.cut()
                self.world.reboot(4 * 3600, -86400)
                with App(self.root, self.world) as app:
                    if obd is not None:
                        app.speed = obd
                        app.frames(4, gps=False, obd=True)
                    app.speed = gps or 0
                    for _ in range(4):
                        self.world.pass_(.2)
                        app.sample(gps=True)
                    self.assertEqual(app.ui.hub.log.enabled, driven)
                    if driven:
                        app.hold()

    def test_the_note_is_refreshed_once_a_minute_and_not_for_every_sample(self):
        app = self.app()
        with patch('dm_open.os.replace', side_effect=os.replace) as replaced:
            app.hold()
            app.frames(600, step=1)
            time.sleep(.05)
        self.assertTrue(8 <= replaced.call_count <= 13, replaced.call_count)


class ForgottenTests(Case):
    """Driving with nothing recorded."""

    def test_moving_unrecorded_warns_loudly_again_and_again_until_he_starts(self):
        app = self.app()
        ui = app.ui
        app.frames(20, draw=True)
        app.played.clear()
        app.speed = 9
        app.frames(60, draw=True)
        self.assertEqual(app.played, [])
        app.speed = 30
        app.frames(9, draw=True)
        self.assertEqual(app.played, [])
        app.frames(3, draw=True)
        self.assertEqual((app.played, ui.notice.title, ui.notice.key != ''), (['chime'], '記録していません', True))
        self.assertFalse(ui.hub.log.enabled)  # It never starts by itself.
        app.frames(180, draw=True)
        self.assertEqual(app.played, ['chime'] * 4)
        app.hold()
        app.played.clear()
        app.frames(300, draw=True)
        self.assertEqual(app.played, [])

    def test_b_ends_it_for_this_drive_and_the_next_one_warns_again(self):
        app = self.app()
        ui = app.ui
        app.speed = 30
        app.frames(12, draw=True)
        ui.act('B')
        self.assertFalse(ui.menu_open)  # B answers the warning alone.
        app.played.clear()
        app.frames(600, draw=True)
        self.assertEqual(app.played, [])
        app.speed = 0
        app.frames(300, draw=True)  # A short stop is the same drive,
        app.speed = 30
        app.frames(100, draw=True)
        self.assertEqual(app.played, [])
        app.speed = 0
        app.frames(700, draw=True)  # a rest is not.
        app.speed = 30
        app.frames(15, draw=True)
        self.assertEqual(app.played, ['chime'])

    def test_by_obd_alone_and_after_he_stopped_it_himself(self):
        app = self.app()
        app.hold()
        app.speed = 30
        app.frames(30, gps=False, obd=True)
        app.hold()
        app.played.clear()
        app.frames(9, gps=False, obd=True, draw=True)
        self.assertEqual(app.played, [])
        app.frames(4, gps=False, obd=True, draw=True)
        self.assertEqual(app.played, ['chime'])

    def test_a_standing_car_is_not_driving_whatever_the_gps_drifts(self):
        app = self.app()
        app.ui.hub.emit({'obd_connected': True, 'speed_obd': 0.0}, None)
        for _ in range(40):
            self.world.pass_(1)
            app.speed = 0.0
            app.sample(obd=True)
            app.speed = 14.0
            app.sample(gps=True)
            app.ui.render()
        self.assertEqual(app.played, [])

    def test_an_obd_that_answers_0_on_the_road_does_not_hide_it(self):
        app = self.app()
        for _ in range(14):
            self.world.pass_(1)
            app.speed = 0.0
            app.sample(obd=True)
            app.speed = 80.0
            app.sample(gps=True)
            app.ui.render()
        self.assertEqual((app.played, app.ui.notice.title), (['chime'], '記録していません'))
        self.assertTrue(app.ui._moved)

    def test_b_dismisses_it_on_driving_screens_alone_and_elsewhere_goes_back(self):
        app = self.app()
        ui = app.ui
        ui.act('Y')
        app.speed = 30
        app.frames(12, draw=True)
        self.assertEqual(ui.notice.sound, 'chime')
        with Texts() as texts:
            ui.render()
        drawn = [str(string) for string, *_ in texts.boxes]
        self.assertFalse(any('この走行では' in string for string in drawn))
        self.assertIn('記録していません    L2+R2 を 1 秒押すと記録開始', drawn)  # The band, in the settings too.
        ui.act('B')
        self.assertLess(ui.mode_idx, len(DRIVES))
        self.assertFalse(ui.unrecorded_ok)
        with Texts() as texts:
            ui.render()
        self.assertTrue(any('この走行では' in str(string) for string, *_ in texts.boxes))
        ui.act('B')
        self.assertTrue(ui.unrecorded_ok)
        ui._enter(SETTINGS, ui._settings_panel('devices'))
        ui.hub.addresses = {'obd': '00:11:22:33:44:55'}
        ui.row['devices'] = 0
        ui.act('X')
        with Texts() as texts:
            ui.render()
        self.assertFalse(any('記録していません' in str(string) for string, *_ in texts.boxes))  # Not over a question's keys.

    def test_words_that_cannot_be_drawn_yet_wait_with_their_sound(self):
        app = self.app()
        ui = app.ui
        ui.notice = None
        with patch.object(type(ui), 'camera_warning', (300, 60, None)), \
                patch.object(ui.beeps, 'update', return_value=None):  # A camera's own sounds apart.
            app.hold()
            app.frames(30, draw=True)
            self.assertNotIn('beep', app.played)
        ui.quitting = self.world.uptime
        app.frames(5, draw=True)
        ui.quitting = None
        with patch.object(type(ui.display), 'tell', autospec=True) as drawn:
            app.frames(1, draw=True)
            self.assertEqual((drawn.call_count, app.played[-1]), (1, 'beep'))
            app.frames(5, draw=True)
        self.assertEqual(app.played.count('beep'), 1)
        self.assertLessEqual(drawn.call_count, 3)

    def test_a_note_that_cannot_be_read_or_written_is_said_on_the_screen(self):
        self.note.parent.mkdir(parents=True)
        self.note.write_text('{"sess')
        with App(self.root, self.world) as app:
            app.ui.render()
            self.assertIn('続けられません', app.ui.notice.detail)
            self.assertEqual(app.played, ['chime'])
        app = self.app()  # Once: it is of no use.
        app.ui.render()
        self.assertNotIn('続けられません', app.ui.notice.detail)
        with refusing(OSError(28, 'full')):
            app.played.clear()
            app.hold()
            app.frames(200, draw=True)
        self.assertEqual(app.played, ['beep', 'chime'])
        self.assertIn('再起動すると記録は続きません', self.told)

    def test_a_stop_that_cannot_be_noted_is_said_too(self):
        app = self.app()
        app.hold()
        with patch('dm_open.Path.unlink', side_effect=OSError(30, 'read-only')):
            app.hold()
            app.frames(6, draw=True)
        self.assertIn('再起動すると記録が続きます', self.told)

    def test_a_camera_ahead_goes_first(self):
        app = self.app()
        app.speed = 30
        with patch.object(type(app.ui), 'camera_warning', (300, 60, None)):
            app.frames(30, draw=True)
            self.assertNotEqual(app.ui.notice and app.ui.notice.key, 'B  この走行では知らせない')
        app.frames(3, draw=True)
        self.assertTrue(app.ui.notice.key)

    def test_stopped_every_driving_panel_says_so_and_how_to_start(self):
        app = self.app()
        ui = app.ui
        ui.notice, ui.toast = None, ('', 0)
        for mode in range(len(DRIVES)):
            for panel in range(len(DRIVES[mode].panels)):
                ui._enter(mode, panel)
                with self.subTest(mode=mode, panel=panel), Texts() as texts:
                    ui.render()
                    self.assertIn('記録していません    L2+R2 を 1 秒押すと記録開始', [str(string) for string, *_ in texts.boxes])

    def test_every_notice_fits(self):
        app = self.app()
        ui, seen = app.ui, []
        tell = type(ui.display).tell

        def telling(display, notice):
            with Texts() as texts:
                tell(display, notice)
            seen.append(notice)
            self.assertEqual(texts.faults(), [], notice)
            for string, rect, *_ in texts.boxes:
                self.assertTrue(56 <= rect[0] and rect[0] + rect[2] <= 584, (string, rect))
            self.assertLessEqual(ui.display.f.loud.size(notice.title)[0], 528, notice)

        import drive_mode_ui
        source = Path(drive_mode_ui.__file__).read_text()
        import re
        titles = set(re.findall(r"(?:tell|Notice)\('([^']+)'", source))
        details = set(re.findall(r"(?:tell|Notice)\('[^']+', '([^']+)'", source)) | {drive_mode_ui.HOW_TO_START}
        self.assertGreater(len(titles), 4)
        with patch.object(type(ui.display), 'tell', telling):
            for title in titles:
                for detail in details:
                    ui.tell(title, detail, (255, 0, 0), key='B  この走行では知らせない')
                    ui.render()
        self.assertEqual(len(seen), len(titles) * len(details))

    def test_the_recording_time_is_shown_while_recording(self):
        app = self.app()
        app.hold()
        app.frames(65 * 60 + 30, step=5)
        app.ui.notice = None
        with Texts() as texts:
            app.ui.render()
        self.assertIn('1:05', [str(string) for string, *_ in texts.boxes])
        self.assertEqual(texts.faults(), [])
        app.frames(3600, step=30, gps=False)  # Nothing is written: it stands.
        self.world.pass_(5 * 3600)  # Asleep, and a sample before the first frame.
        app.frames(10)
        self.assertAlmostEqual(app.ui.open.seconds, 65 * 60 + 40, delta=15)

    def test_the_minimal_screen_keeps_the_panel_on_and_the_note_fresh(self):
        app = self.app()
        guard = unittest.mock.Mock()
        app.speed = 50
        app.frames(3)
        app.ui._fallback(guard)
        guard.set_active.assert_called_with(True)  # Driving, though nothing is recorded.
        app.hold()
        with patch.object(app.ui, '_keep_open', side_effect=ValueError):
            app.ui._fallback(guard)


class ProcessTests(Case):
    """The real app in a process of its own, ended at different moments."""

    def run_app(self, *steps, status=0):
        """(what it said after its start and after each step)."""
        child = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('open_drive.py')), str(self.root)],
                               input=json.dumps({'world': vars(self.world), 'steps': steps}), capture_output=True,
                               text=True, timeout=200, env=os.environ | {'PYGAME_HIDE_SUPPORT_PROMPT': '1'})
        self.assertEqual(child.returncode, status, child.stderr[-3000:])
        said = [json.loads(line) for line in child.stdout.splitlines()]
        self.world = World(**said[-1]['world'])
        return said

    def rows(self):
        """Every GPS row on the card: (time by the GPS, its session)."""
        rows = []
        for path in sorted((self.root / 'card' / 'drive-logs').glob('racebox-????????-??????-????????.csv')):
            session = path.with_suffix('.session')
            session = session.read_text() if session.exists() else None
            with path.open(newline='') as source:
                rows += [(row['gps_utc'], session) for row in csv.DictReader(source) if row.get('gps_utc')]
        return rows

    def test_killed_before_and_after_the_first_sample_in_a_drive_and_after_a_stop(self):
        said = self.run_app(['kill'], status=9)
        self.assertEqual([one['enabled'] for one in said], [False, False])
        said = self.run_app(['hold'], ['kill'], status=9)  # Started, and nothing received yet.
        session = said[-1]['id']
        for steps in ((['drive', 2],), (['drive', 60],), (['course'], ['drive', 20]), (['rest', 600],)):
            self.world.pass_(5)
            said = self.run_app(*steps, ['kill'], status=9)
            self.assertEqual([(one['enabled'], one['id']) for one in said], [(True, session)] * len(said))
            self.assertEqual(said[0]['notice'], '記録を続けています')
        self.world.pass_(5)
        said = self.run_app(['drive', 10], ['hold'], ['kill'], status=9)
        self.assertEqual((said[-1]['enabled'], said[-1]['id']), (False, None))
        said = self.run_app(['kill'], status=9)
        self.assertEqual((said[0]['enabled'], said[0]['notice']), (False, '記録していません'))
        self.assertEqual({id_ for _, id_ in self.rows()}, {session})

    def test_a_real_signal_at_any_moment_leaves_a_whole_note_or_none(self):
        script = ("import sys; sys.path[:0] = sys.argv[2:]\nfrom pathlib import Path\nfrom dm_open import OpenSession\n"
                  "s = OpenSession(Path(sys.argv[1]))\nprint('ready', flush=True)\n"
                  "while True:\n    s.begin(1.0); s.save(); s.save(); s.end()\n")
        here = Path(__file__).resolve().parent
        paths = [str(here.parent), str(here.parent.parent / 'src')]
        for i in range(12):
            child = subprocess.Popen([sys.executable, '-B', '-c', script, str(self.root / 'config'), *paths],
                                     stdout=subprocess.PIPE, env=os.environ | {'PYGAME_HIDE_SUPPORT_PROMPT': '1'})
            child.stdout.readline()
            time.sleep(.003 * i)
            child.kill()
            child.wait()
            child.stdout.close()
            if self.note.exists():
                self.assertEqual(len(json.loads(self.note.read_text())['session']), 32)

    def test_six_hours_with_three_rests_a_crash_a_quit_from_outside_and_an_empty_battery(self):
        hour = 3600
        said = self.run_app(['hold'], ['drive', hour], ['rest', 40 * 60], ['drive', hour // 2], ['kill'], status=9)
        runs = [said]
        self.world.pass_(4)  # KISEKI.sh starts it again.
        runs.append(self.run_app(['drive', hour // 2], ['rest', 50 * 60], ['drive', hour // 2], ['leave']))
        self.world.pass_(120)
        runs.append(self.run_app(['drive', hour // 2], ['kill'], status=9))
        self.world.reboot(30 * 60, -86400 * 400)  # Its battery ran out at the third rest; the clock is lost.
        runs.append(self.run_app(['drive', hour // 2], ['hold']))
        ids = {one['id'] for said in runs for one in said} - {None}
        self.assertEqual(len(ids), 1)
        self.assertEqual(runs[-1][0]['notice'], '記録を続けています')
        self.assertAlmostEqual(runs[-1][1]['seconds'], 3 * hour + hour // 2, delta=200)  # Without the rests.
        rows = self.rows()
        self.assertEqual({id_ for _, id_ in rows}, ids)
        from datetime import datetime
        kept = sorted(datetime.fromisoformat(utc).timestamp() for utc, _ in rows)
        self.assertEqual(len(kept), len(set(kept)))
        sent = [at for said in runs for one in said for at in one['sent']]
        lost = [at for at in sent if round(at) not in {round(one) for one in kept}]
        crashes = [one['world']['now'] for said in runs[::2] for one in said[-1:]]
        self.assertTrue(all(any(0 <= crash - at <= 6 for crash in crashes) for at in lost), lost)
        self.assertGreater(len(sent), 5000)
        # The files cut off are closed by the recovery, with nothing refused.
        self.world.pass_(1000)
        closed, failed = recover(self.root / 'card' / 'drive-logs', now=lambda: time.time() + 1e9)
        self.assertEqual((len(closed), failed), (2, []))


if __name__ == '__main__':
    unittest.main()
