# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Opening image: the process's first frame, replaced by the app's first fully drawn frame.

drive_mode_ui opens this before its own imports, which with the instrument init take seconds on
the H700. Only pygame and the standard library load first. An error before the app's first frame
replaces the image with the reason, then the process exits instead of hanging.

On the handheld, KISEKI.sh already shows splash.png with swayimg while Python and pygame load
(about a second). This window covers that viewer as it maps; the app's first frame ends it.
"""
import atexit
import os
from pathlib import Path
import sys
import time

import pygame

import dm_fault
from dm_version import ON_TRIAL, VERSION


HERE = Path(__file__).resolve().parent
VIEWER = 'KISEKI_SPLASH_PID'  # KISEKI.sh's image viewer, this process's child once exec ran Python.
# KISEKI.sh's watcher: it ends the viewer when Python exits, unless told on this fd (a line) that the
# app has ended it. Its PID, also this process's child, is reaped once told.
WATCHER_FD, WATCHER = 'KISEKI_SPLASH_FD', 'KISEKI_SPLASH_WATCH'
SIZE = 640, 480
MIN_S = .3  # Any shorter reads as a flicker.
ERROR_S = 30  # The error screen exits to ROCKNIX by itself.
BG, TEXT, MUTED, LINE, CRIT = (8, 13, 18), (245, 250, 255), (164, 181, 196), (50, 66, 80), (255, 114, 87)


class Splash:
    def __init__(self, windowed=False):
        self.windowed = windowed
        self._viewer = int(os.environ.pop(VIEWER, '') or 0)
        self._said = int(os.environ.pop(WATCHER_FD, '') or -1)  # Popped: never handed on to children.
        self._watcher = int(os.environ.pop(WATCHER, '') or 0)
        if self._viewer or self._said >= 0:
            atexit.register(self._end_viewer)  # Exiting before the first frame must not leave it up.
        self.screen = self._display()
        self._hook, sys.excepthook = sys.excepthook, self._uncaught  # From here, a failure shows its reason.
        try:
            image = pygame.image.load(HERE / ('splash-update.png' if ON_TRIAL else 'splash.png')).convert()  # The app's first PNG decode.
        except (pygame.error, OSError):
            self.screen.fill(BG)  # Only the picture is missing: the app starts all the same.
        else:
            self.screen.blit(image, (0, 0))
        self._version()
        pygame.display.flip()
        self.shown = time.monotonic()

    @property
    def showing(self):
        return self._hook is not None

    def _display(self):
        pygame.display.init()
        screen = pygame.display.set_mode(SIZE, 0 if self.windowed else pygame.FULLSCREEN)
        pygame.display.set_caption('KISEKI')
        pygame.mouse.set_visible(False)
        return screen

    def _version(self):
        pygame.font.init()
        label = pygame.font.Font(str(HERE / 'fonts/Barlow-SemiBold.ttf'), 19).render(f'v{VERSION}', True, MUTED)
        self.screen.blit(label, label.get_rect(right=620, centery=457))

    def pump(self):
        """Between long init steps: keep the window serviced while the image stays up."""
        pygame.event.pump()

    def close(self):
        """The app's first frame is drawn and flips next. Hold the image for MIN_S first."""
        while (left := self.shown + MIN_S - time.monotonic()) > 0:
            pygame.event.pump()
            time.sleep(min(left, .05))
        self._end_viewer()
        sys.excepthook, self._hook = self._hook, None

    def _end_viewer(self):
        pid, self._viewer = self._viewer, 0
        watcher, self._watcher = self._watcher, 0
        if pid:
            import signal
            try:
                # Only a still-running child: until reaped, its PID cannot belong to anything else.
                if os.waitpid(pid, os.WNOHANG) == (0, 0):
                    os.kill(pid, signal.SIGKILL)
                    self._tell()  # Before reaping: the watcher never signals a PID that may be reused.
                    os.waitpid(pid, 0)
            except ChildProcessError:
                pass  # Not this process's child, or already reaped: nothing of ours to end.
        self._tell()
        if watcher:
            try:
                os.waitpid(watcher, 0)  # It exits on the line just written.
            except ChildProcessError:
                pass

    def _tell(self):
        """Tell KISEKI.sh's watcher the viewer is ended here, and close the fd (once)."""
        fd, self._said = self._said, -1
        if fd < 0:
            return
        for step in (lambda: os.write(fd, b'\n'), lambda: os.close(fd)):
            try:
                step()
            except OSError:
                pass  # The watcher is gone already (or the fd was never open): nothing left to tell.

    def _uncaught(self, kind, error, trace):
        hook = self._hook
        sys.excepthook, self._hook = hook, None
        if issubclass(kind, Exception):
            try:
                self.fail(error)
            except (pygame.error, OSError):
                pass  # Never let the error screen hide the original traceback.
        hook(kind, error, trace)

    def fail(self, error):
        """Show why the app could not start, until a button press or ERROR_S."""
        if not pygame.display.get_init() or pygame.display.get_surface() is None:
            self.screen = self._display()  # The app released SDL while unwinding.
        pygame.font.init()
        faces = self._faces()
        jp = faces is not None
        title, body = faces if jp else (pygame.font.Font(dm_fault.PLAIN, 23), pygame.font.Font(dm_fault.PLAIN, 16))
        s = self.screen
        s.fill(BG)
        s.blit(title.render('起動できませんでした' if jp else 'KISEKI could not start', True, CRIT), (24, 52))
        pygame.draw.line(s, LINE, (24, 100), (616, 100))
        y = 124
        for line in self._wrap(body, f'{type(error).__name__}: {error}', 592)[:6]:
            s.blit(body.render(line, True, TEXT), (24, y))
            y += 32
        if error.__traceback__ is not None:
            import traceback
            frame = traceback.extract_tb(error.__traceback__)[-1]
            s.blit(body.render(f'{Path(frame.filename).name}:{frame.lineno}', True, MUTED), (24, y + 8))
        pygame.draw.line(s, LINE, (0, 437), (SIZE[0] - 1, 437))
        hint = f'ボタンで終了（{ERROR_S} 秒で自動終了）' if jp else 'Press a button to exit'
        s.blit(body.render(hint, True, MUTED), (24, 457 - body.get_linesize() // 2))
        self._version()
        pygame.display.flip()
        self._wait()

    @staticmethod
    def _faces():
        # The app's own Japanese face, unless loading the app modules is what failed.
        try:
            from dm_core import Fonts
            fonts = Fonts()
        except Exception:
            return None
        return fonts.jp, fonts.note

    @staticmethod
    def _wrap(font, text, width):
        lines, line = [], ''
        for char in text.replace('\n', ' '):
            if font.size(line + char)[0] > width:
                lines.append(line)
                line = ''
            line += char
        return lines + [line]

    @staticmethod
    def _wait():
        from pygame._sdl2 import controller
        controller.init()
        # Open pads deliver button events while this list holds them.
        _pads = [controller.Controller(i) for i in range(controller.get_count()) if controller.is_controller(i)]
        pygame.event.clear()  # Presses made while the opening image was up do not dismiss it.
        deadline = time.monotonic() + ERROR_S
        while time.monotonic() < deadline:
            if any(e.type in (pygame.QUIT, pygame.KEYDOWN, pygame.CONTROLLERBUTTONDOWN) for e in pygame.event.get()):
                return
            time.sleep(.05)
