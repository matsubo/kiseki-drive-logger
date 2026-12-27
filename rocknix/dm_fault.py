# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""A fault in the app's own screen code: logged, the frame skipped, never the recording.

Logged lines name the type and where it was raised (file:line) only: messages may carry paths,
server text or credentials. KISEKI.sh keeps stderr on TF1.
"""
from collections import deque
from pathlib import Path
import sys
import threading
import traceback


# A frame that fails is skipped. LIMIT of them within WINDOW_S seconds: the minimal screen,
# while the receivers and the recording (their own threads) go on.
LIMIT, WINDOW_S = 5, 10
# The same fault is logged again only after this long: one a frame would fill the log.
REPEAT_S = 60
PLAIN = str(Path(__file__).parent / 'fonts/Barlow-Medium.ttf')  # Where the system has no Japanese face.
BG, TEXT, MUTED, CRIT = (8, 13, 18), (245, 250, 255), (164, 181, 196), (255, 114, 87)


def where(error):
    """'KeyError at dm_display.py:434': the type and the innermost frame, never the message."""
    frames = traceback.extract_tb(error.__traceback__)
    if not frames:
        return type(error).__name__
    return f'{type(error).__name__} at {Path(frames[-1].filename).name}:{frames[-1].lineno}'


def _report(title, trace):
    lines = [title] + [f'  {Path(frame.filename).name}:{frame.lineno} in {frame.name}'
                       for frame in traceback.extract_tb(trace)]
    print('\n'.join(lines), file=sys.stderr, flush=True)


def uncaught(kind, error, trace):
    """sys.excepthook: the app is ending on this error. Its type and stack, never its message."""
    _report(f'kiseki-uncaught: {kind.__name__}', trace)


def thread_uncaught(args):
    """threading.excepthook: one thread ended on this error (the app goes on)."""
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread is not None else '?'
    _report(f'kiseki-uncaught: {args.exc_type.__name__} in thread {name}', args.exc_traceback)


def install():
    """Before anything else runs: the opening image's error screen passes errors on to these."""
    sys.excepthook = uncaught
    threading.excepthook = thread_uncaught


class Faults:
    """Frame failures of this run: `safe` once LIMIT fall within WINDOW_S, until reset()."""

    def __init__(self):
        self._times = deque(maxlen=LIMIT)
        self._logged = {}  # where -> when last logged
        self.safe = False
        self.last = ''

    def failed(self, error, now):
        self.last = place = where(error)
        if now - self._logged.get(place, -REPEAT_S) >= REPEAT_S:
            self._logged[place] = now
            print(f'kiseki-frame: {place}', file=sys.stderr, flush=True)
        self._times.append(now)
        if len(self._times) == LIMIT and now - self._times[0] <= WINDOW_S:
            self.safe = True

    def reset(self):
        self._times.clear()
        self.safe = False


def line(screen, font, text, color, x, y):
    screen.blit(font.render(text, True, color), (x, y))


def draw(screen, fonts, status, last, quitting, recording=True):
    """The minimal screen: what is wrong, that recording goes on (or, stopped or paused, reception), and the two ways out.

    fonts: (title, body) Japanese faces, or None (then English in PLAIN).
    """
    import pygame  # Not before the opening image: this module loads first (install()).

    if fonts is None:
        title, body = pygame.font.Font(PLAIN, 23), pygame.font.Font(PLAIN, 16)
        texts = ('Screen error', 'Recording continues' if recording else 'Reception continues', status,
                 'A: quit   B: back' if quitting else 'Y: retry screen   START: quit')
    else:
        title, body = fonts
        texts = ('画面エラー', '記録は続けています' if recording else '受信は続けています', status,
                 'A で終了・B で戻る' if quitting else 'Y 画面を再表示   START 終了')
    screen.fill(BG)
    line(screen, title, texts[0], CRIT, 24, 52)
    line(screen, body, texts[1], TEXT, 24, 124)
    line(screen, body, texts[2], TEXT, 24, 164)
    line(screen, body, last, MUTED, 24, 220)
    line(screen, body, texts[3], MUTED, 24, 440)
