# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""A frame that fails never ends the app or the recording (dm_fault and DriveModeUI.run)."""
from contextlib import redirect_stdout
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pygame

import dm_fault
from drive_mode_ui import DriveModeUI


class FrameFaultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root)
        self.addCleanup(pygame.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        pygame.event.clear()
        self.ui.hub.log.folder = self.root  # Recording on, into the test's folder.
        self.ui.hub.log.enabled = True
        self.now = 1000.0
        self.enterContext(patch('time.monotonic', lambda: self.now))
        self.stderr = self.enterContext(patch('sys.stderr', new_callable=io.StringIO))
        self.flips, self.frames, self.seen = 0, 0, []

    def run_ui(self, draw, frames, events=None, step=1):
        """run() for `frames` frames `step` s apart; draw(n) stands in for the screen's drawing."""
        ui = self.ui
        test = self

        class Clock:
            def tick(self, _fps):
                test.frames += 1
                test.now += step
                for event in (events or {}).get(test.frames, ()):
                    pygame.event.post(event)
                test.seen.append((ui.hub.log.enabled, ui.hub.log is log))
                if test.frames >= frames:
                    ui.running = False

        def flip():
            self.flips += 1

        log = ui.hub.log
        with patch.object(ui.display, 'draw', lambda *_: draw(self.frames)), \
                patch('pygame.time.Clock', Clock), patch('pygame.display.flip', flip):
            ui.run()

    def test_a_failing_frame_is_skipped_and_logged_without_its_message(self):
        def draw(frame):
            if frame == 2:
                raise KeyError('secret-path/racebox-20261220.csv')

        self.run_ui(draw, 4)
        self.assertEqual(self.flips, 3)  # Frame 2 was never shown half drawn.
        self.assertTrue(all(enabled and same for enabled, same in self.seen))  # Still recording, same run.
        line, = self.stderr.getvalue().splitlines()
        self.assertRegex(line, r'^kiseki-frame: KeyError at test_faults\.py:\d+$')
        self.assertFalse(self.ui.faults.safe)

    def test_repeated_failures_fall_back_to_the_minimal_screen_while_recording_goes_on(self):
        drawn = []

        def draw(_frame):
            raise TypeError('broken screen')

        with patch.object(dm_fault, 'line', lambda screen, font, text, *a: drawn.append(text)):
            self.run_ui(draw, dm_fault.LIMIT + 3)
        self.assertTrue(self.ui.faults.safe)
        self.assertEqual(self.flips, 3)  # The fallback screen, after LIMIT skipped frames.
        self.assertIn('画面エラー', drawn)
        self.assertIn('記録は続けています', drawn)
        self.assertTrue(all(enabled and same for enabled, same in self.seen))
        # The same fault is logged once, not every frame.
        self.assertEqual(len(self.stderr.getvalue().splitlines()), 1)

    def test_statistics_that_fail_cost_neither_the_screen_nor_the_buttons_nor_memory(self):
        ui = self.ui
        sample = (ui.hub.log, 0, 1.8e9, {}, None)

        def draw(frame):
            for _ in range(200):
                if ui.hub.recorded is not None:
                    ui.hub.recorded.put(sample)
            if frame > 5:
                raise TypeError('and then the screen')

        out = io.StringIO()
        with patch.object(type(ui.stats), '_add', side_effect=OverflowError('secret')), redirect_stdout(out):
            self.run_ui(draw, 5 + dm_fault.LIMIT + 3)
        self.assertEqual(self.flips, 5 + 3)  # Every frame before the screen's own fault, then the fallback's.
        self.assertTrue(ui.stats.recorded.empty())
        self.assertEqual(out.getvalue().count('Statistics: '), 1)
        self.assertNotIn('secret', out.getvalue())

    def test_the_fallback_screen_keeps_the_statistics_queue_drained(self):
        ui, left = self.ui, []

        def draw(_frame):
            raise TypeError('broken screen')

        def drawn(*_args):
            left.append(ui.stats.recorded.qsize())
            ui.stats.recorded.put((ui.hub.log, 0, 1.8e9, {'speed_obd': 50}, 'speed_obd'))

        with patch.object(dm_fault, 'line', drawn):
            self.run_ui(draw, dm_fault.LIMIT + 30)
        self.assertLess(max(left), 20)
        self.assertTrue(left)

    def test_the_fallback_screen_quits_with_start_then_a_and_saves_the_recording(self):
        from dm_racebox import _Decoder
        from dm_recording import SessionLog
        from test_racebox import MOVING

        ui = self.ui
        ui.hub.log = log = SessionLog(self.root)
        sample = next(_Decoder().feed(MOVING))
        key = lambda k: pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode='', scancode=0)
        events = {dm_fault.LIMIT + 2: [key(pygame.K_ESCAPE)], dm_fault.LIMIT + 4: [key(pygame.K_RETURN)]}

        def draw(_frame):
            log.append(sample)
            raise ValueError

        self.run_ui(draw, 30, events)
        self.assertFalse(ui.running)
        self.assertLess(self.frames, 30)
        self.assertIsNotNone(log.path)
        self.assertTrue(log.path.with_suffix('.closed').exists())

    def test_the_fallback_screen_asks_for_nothing_new_while_he_may_drive_or_record(self):
        work = self.ui.updater.work
        work.free, work.state = True, 'asking'

        def draw(_frame):
            raise TypeError

        self.ui.updater.tick = lambda: setattr(work, 'free', True)  # Parked, as the last whole screen saw it.
        self.run_ui(draw, dm_fault.LIMIT + 3)
        self.assertTrue(self.ui.faults.safe)
        self.assertFalse(work.free)
        self.assertTrue(work._own.is_set())
        self.assertEqual(work.state, 'idle')

    def test_y_on_the_fallback_screen_tries_the_full_screen_again(self):
        key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_y, mod=0, unicode='', scancode=0)

        def draw(frame):
            if frame <= dm_fault.LIMIT:
                raise IndexError

        self.run_ui(draw, dm_fault.LIMIT + 4, {dm_fault.LIMIT + 2: [key]})
        self.assertFalse(self.ui.faults.safe)
        self.assertGreaterEqual(self.flips, 3)

    def test_y_leaves_a_panel_that_keeps_failing_for_the_modes_first(self):
        key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_y, mod=0, unicode='', scancode=0)
        ui = self.ui
        ui._enter(0, [p.key for p in ui.mode.panels].index('g'))

        def draw(_frame):
            if ui.panel.key == 'g':
                raise ZeroDivisionError  # This panel alone, every time.

        self.run_ui(draw, dm_fault.LIMIT + 6, {dm_fault.LIMIT + 2: [key]})
        self.assertEqual((ui.mode.key, ui.panel_idx['street'], ui.faults.safe), ('street', 0, False))

    def test_after_y_a_first_panel_failing_at_once_gives_way_to_the_next(self):
        key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_y, mod=0, unicode='', scancode=0)
        ui = self.ui
        panels = [p.key for p in ui.mode.panels]
        ui._enter(0, panels.index('g'))

        def draw(_frame):
            if ui.panel.key in ('g', 'boost', 'dash'):
                raise ZeroDivisionError

        self.run_ui(draw, dm_fault.LIMIT + 12, {dm_fault.LIMIT + 2: [key]}, step=.2)
        self.assertEqual((ui.panel.key, ui.faults.safe), ('shift', False))  # boost, dash, then shift.

    def test_after_y_every_panel_failing_ends_on_the_minimal_screen_again(self):
        key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_y, mod=0, unicode='', scancode=0)
        ui, tried = self.ui, []

        def draw(_frame):
            tried.append(ui.panel.key)
            raise ZeroDivisionError

        self.run_ui(draw, dm_fault.LIMIT + 30, {dm_fault.LIMIT + 2: [key]}, step=.2)
        self.assertTrue(ui.faults.safe)  # Once round the mode, not round and round.
        self.assertEqual(set(tried), {p.key for p in ui.mode.panels})

    def test_the_minimal_screen_silences_a_camera_tone(self):
        played = []
        self.ui.speaker.play = lambda sound: played.append((self.frames, sound))

        def draw(_frame):
            raise TypeError

        self.run_ui(draw, dm_fault.LIMIT + 5)
        self.assertIn((dm_fault.LIMIT, 'stop'), played)  # As it comes up, not only at the quit.

    def test_failures_spread_out_never_reach_the_fallback(self):
        def draw(frame):
            if frame % 3 == 0:
                raise IndexError

        self.run_ui(draw, 3 * dm_fault.LIMIT + 1)  # One a 3 s: LIMIT of them span more than WINDOW_S.
        self.assertFalse(self.ui.faults.safe)


class UncaughtTests(unittest.TestCase):
    """What reaches KISEKI.sh's log when the app or one of its threads dies: types and places only."""

    def raised(self):
        try:
            {}['secret-path/racebox-20261220.csv']
        except KeyError as exc:
            return exc

    def test_the_app_dying_logs_the_type_and_the_frames_without_the_message(self):
        error = self.raised()
        with patch('sys.stderr', new_callable=io.StringIO) as err:
            dm_fault.uncaught(KeyError, error, error.__traceback__)
        lines = err.getvalue().splitlines()
        self.assertEqual(lines[0], 'kiseki-uncaught: KeyError')
        self.assertRegex(lines[-1], r'^  test_faults\.py:\d+ in raised$')
        self.assertNotIn('secret', err.getvalue())

    def test_a_thread_dying_logs_its_name_and_the_type_without_the_message(self):
        import threading

        def work():
            {}['secret-token']

        with patch('sys.stderr', new_callable=io.StringIO) as err, \
                patch.object(threading, 'excepthook', dm_fault.thread_uncaught):
            thread = threading.Thread(target=work, name='drive-log')
            thread.start()
            thread.join()
        lines = err.getvalue().splitlines()
        self.assertEqual(lines[0], 'kiseki-uncaught: KeyError in thread drive-log')
        self.assertRegex(lines[-1], r'^  test_faults\.py:\d+ in work$')
        self.assertNotIn('secret', err.getvalue())


if __name__ == '__main__':
    unittest.main()
