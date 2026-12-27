# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The opening image: first on screen, replaced by the first full frame, or by the reason it failed."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import pygame as pg

import dm_splash
from dm_splash import CRIT, MIN_S, Splash
from drive_mode_ui import DriveModeUI


ROCKNIX = Path(dm_splash.__file__).resolve().parent
ENV = {**os.environ, 'SDL_VIDEODRIVER': 'dummy', 'SDL_AUDIODRIVER': 'dummy', 'PYGAME_HIDE_SUPPORT_PROMPT': '1',
       'PYTHONPATH': os.pathsep.join((str(ROCKNIX), str(ROCKNIX.parent / 'src')))}


def pixels(surface):
    return pg.image.tobytes(surface, 'RGB')


def launch(probe, config, viewer=False):
    """Start drive_mode_ui.py as the handheld does, after `probe` patches this process.

    With `viewer`, a stand-in for KISEKI.sh's image viewer becomes the app's child, as exec makes it,
    and its PID is the first line of stdout.
    """
    code = f'{probe}\nimport runpy, sys\nsys.argv = ["drive_mode_ui.py", "--window"]\n' \
           f'runpy.run_path({str(ROCKNIX / "drive_mode_ui.py")!r}, run_name="__main__")\n'
    command = [sys.executable, '-B', '-c', code]
    if viewer:
        command = ['sh', '-c', 'sleep 30 >/dev/null 2>&1 & echo $!; KISEKI_SPLASH_PID=$! exec "$@"', 'sh', *command]
    return subprocess.run(command, env={**ENV, 'KISEKI_CONFIG_DIR': config},
                          capture_output=True, text=True, timeout=60)


def running(pid):
    """True while `pid` exists, a zombie included."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Launch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = folder.name

    def test_opening_image_is_up_before_any_app_module_loads(self):
        probe = '''
import json, os, sys
import dm_splash
class Probe(dm_splash.Splash):
    def __init__(self, windowed=False):
        super().__init__(windowed)
        app = sorted(m for m in sys.modules if m.startswith(('dm_', 'glt'))
                     and m not in ('dm_fault', 'dm_splash', 'dm_version'))
        print(json.dumps({'app': app, 'windowed': windowed, 'ink': list(self.screen.get_at((320, 196)))[:3]}))
        sys.stdout.flush()
        os._exit(0)
dm_splash.Splash = Probe
'''
        result = launch(probe, self.config)
        self.assertEqual(result.returncode, 0, result.stderr)
        seen = json.loads(result.stdout)
        self.assertEqual(seen['app'], [])
        self.assertTrue(seen['windowed'])
        image = pg.image.load(ROCKNIX / 'splash.png')
        self.assertEqual(seen['ink'], list(image.get_at((320, 196)))[:3])

    def test_failed_init_shows_the_reason_and_exits(self):
        probe = '''
import pygame, dm_model, dm_splash
dm_splash.ERROR_S = .3
def broken():
    raise RuntimeError('courses unreadable')
dm_model.load_courses = broken
fail = dm_splash.Splash.fail
def record(self, error):
    fail(self, error)
    s = self.screen
    print('crit', sum(s.get_at((x, y))[:3] == dm_splash.CRIT for x in range(24, 300) for y in range(52, 90)), flush=True)
dm_splash.Splash.fail = record
'''
        start = time.monotonic()
        result = launch(probe, self.config)
        self.assertEqual(result.returncode, 1)
        # The log (KISEKI.sh keeps stderr on TF1) gets the type and the places; only the screen the message.
        self.assertIn('kiseki-uncaught: RuntimeError\n', result.stderr)
        self.assertIn('drive_mode_ui.py:', result.stderr)
        self.assertNotIn('courses unreadable', result.stderr)
        self.assertGreater(int(result.stdout.split()[-1]), 50)
        self.assertLess(time.monotonic() - start, 30)

    def test_an_app_that_never_drew_its_first_frame_still_ends_the_viewer(self):
        probe = '''
import dm_model, dm_splash
dm_splash.ERROR_S = .3
def broken():
    raise RuntimeError('courses unreadable')
dm_model.load_courses = broken
'''
        result = launch(probe, self.config, viewer=True)
        viewer = int(result.stdout.split()[0])
        self.addCleanup(lambda: running(viewer) and os.kill(viewer, signal.SIGKILL))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(running(viewer), 'the opening image would stay on screen after the app exits')


class FirstFrame(unittest.TestCase):
    def setUp(self):
        self.hook = sys.excepthook
        self.addCleanup(setattr, sys, 'excepthook', self.hook)
        self.addCleanup(pg.quit)
        self.enterContext(patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'))
        self.splash = Splash(windowed=True)

    def test_first_full_frame_replaces_the_image_after_the_minimum(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        image = pixels(self.splash.screen)
        ui = DriveModeUI(windowed=True, config_dir=Path(folder.name), splash=self.splash)
        self.assertIs(ui.screen, self.splash.screen)
        self.assertEqual(pixels(ui.screen), image, 'init must not draw over the opening image')
        flips = []

        def flip():
            flips.append((self.splash.showing, time.monotonic() - self.splash.shown, pixels(ui.screen)))
            ui.running = False

        with patch('pygame.display.flip', flip):
            ui.run()
        showing, shown_for, frame = flips[0]
        self.assertFalse(showing)
        self.assertGreaterEqual(shown_for, MIN_S)
        self.assertNotEqual(frame, image)
        self.assertIsNone(ui.splash)
        self.assertIs(sys.excepthook, self.hook)

    def test_an_unreadable_image_falls_back_to_a_plain_fill_and_keeps_the_error_screen(self):
        self.splash.close()
        for error in (pg.error('Unsupported image format'), FileNotFoundError(2, 'No such file')):
            with self.subTest(error=type(error).__name__):
                with patch('pygame.image.load', side_effect=error):
                    splash = Splash(windowed=True)  # PNG decoding on the handheld is the first image load.
                self.assertEqual(tuple(splash.screen.get_at((320, 196)))[:3], dm_splash.BG)
                self.assertTrue(splash.showing)
                self.assertEqual(sys.excepthook, splash._uncaught)  # Later failures still show the reason.
                splash.close()

    def test_first_full_frame_ends_the_viewer_that_showed_the_image_before_python(self):
        self.splash.close()
        viewer = subprocess.Popen(['sleep', '30'])  # KISEKI.sh's viewer: the app's child after exec.
        self.addCleanup(viewer.wait)
        self.addCleanup(viewer.kill)
        with patch.dict(os.environ, KISEKI_SPLASH_PID=str(viewer.pid)):
            splash = Splash(windowed=True)
        self.assertTrue(running(viewer.pid), 'ended before this window covered it: a black gap')
        splash.close()
        self.assertFalse(running(viewer.pid))

    def test_ending_the_viewer_tells_the_launchers_watcher_and_reaps_it(self):
        # KISEKI.sh's watcher ends the viewer if Python exits without this line, never after it.
        self.splash.close()
        viewer = subprocess.Popen(['sleep', '30'])
        self.addCleanup(viewer.wait)
        self.addCleanup(viewer.kill)
        read, write = os.pipe()
        watcher = subprocess.Popen(['sh', '-c', 'IFS= read -r line && echo said'], stdin=read, stdout=subprocess.PIPE,
                                   text=True)
        os.close(read)
        self.addCleanup(watcher.kill)
        with patch.dict(os.environ, KISEKI_SPLASH_PID=str(viewer.pid), KISEKI_SPLASH_FD=str(write),
                        KISEKI_SPLASH_WATCH=str(watcher.pid)):
            splash = Splash(windowed=True)
        self.assertTrue(running(watcher.pid))
        splash.close()
        self.assertFalse(running(viewer.pid))
        self.assertFalse(running(watcher.pid))  # Reaped: no zombie for the app's lifetime.
        self.assertEqual(watcher.communicate(timeout=5)[0], 'said\n')
        with self.assertRaises(OSError):
            os.fstat(write)  # Closed: the app's children never hold the watcher open.

    def test_never_signals_a_process_that_is_not_its_own_child(self):
        self.splash.close()
        parent = subprocess.Popen(['sh', '-c', 'sleep 30 >/dev/null & echo $!; wait'], stdout=subprocess.PIPE, text=True)
        stranger = int(parent.stdout.readline())
        self.addCleanup(parent.wait)
        self.addCleanup(parent.stdout.close)
        self.addCleanup(os.kill, stranger, signal.SIGKILL)
        with patch.dict(os.environ, KISEKI_SPLASH_PID=str(stranger)):
            Splash(windowed=True).close()
        self.assertTrue(running(stranger))

    def test_slow_init_is_not_held_longer(self):
        self.splash.shown -= 5
        start = time.monotonic()
        self.splash.close()
        self.assertLess(time.monotonic() - start, .05)

    def test_error_after_the_app_released_sdl_still_shows(self):
        self.splash._hook = original = Mock()
        pg.quit()
        error = ValueError('broken card')
        with patch.object(dm_splash, 'ERROR_S', 0):
            sys.excepthook(ValueError, error, None)
        original.assert_called_once_with(ValueError, error, None)
        self.assertFalse(self.splash.showing)
        surface = pg.display.get_surface()
        self.assertTrue(any(surface.get_at((x, y))[:3] == CRIT for x in range(24, 300) for y in range(52, 90)))

    def test_exit_requests_pass_through_untouched(self):
        self.splash._hook = original = Mock()
        with patch.object(Splash, 'fail') as fail:
            sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
        fail.assert_not_called()
        original.assert_called_once()


if __name__ == '__main__':
    unittest.main()
