# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Where a frame's text lands: the box of each string's ink, to check screens for text that runs off
the 640 × 480 screen, overlaps other text, or is squeezed past reading.

`with Texts() as texts:` records every string drawn through Display.text and Display._private, the
Web panel's _private, and Instruments.text and Instruments.number, with the box of its ink. An
overlay that hides what lies under it (the quit question, the L2+R2 hold, 減速) drops the boxes it
covers. `texts.faults()` lists what is wrong with the frame drawn since `texts.clear()`.
"""
from contextlib import ExitStack
from unittest.mock import patch

import pygame as pg

import dm_core
import dm_display
import dm_web_display
from glt import ui_sdl


SCREEN = pg.Rect(0, 0, 640, 480)
# Narrowed to fit below this share of its width, a string no longer reads.
SQUEEZE = .75


def japanese():
    """As setUpModule of what measures Japanese text: without the face it would measure empty boxes, and pass."""
    if dm_core.japanese_face() is None:
        raise AssertionError('Needs Noto Sans CJK: python tests/quick.py --slow says how to get it')


def opened(test, ui):
    """`ui` is the app's screen in `test` now. Its fonts (two dozen open files) are released when another
    takes its place or the test ends, and before pygame.quit(), after which SDL_ttf closes no file."""
    former = getattr(test, 'opened_ui', None)
    if former is None:
        test.addCleanup(pg.quit)
    else:
        vars(former).pop('display', None)
    test.opened_ui = ui
    test.addCleanup(vars(ui).pop, 'display', None)


class Texts(ExitStack):
    def __init__(self):
        super().__init__()
        self.boxes = []  # (string, ink box, natural width / drawn width)

    def clear(self):
        self.boxes.clear()

    def add(self, string, font, box):
        string = str(string)
        if not string.strip():
            return
        image = font.render(string, True, (255, 255, 255))
        ink = image.get_bounding_rect()
        sx = box.w / max(1, image.get_width())
        self.boxes.append((string, pg.Rect(box.x + round(ink.x * sx), box.y + ink.y, max(1, round(ink.w * sx)), ink.h),
                           box.w / max(1, image.get_width())))

    def cover(self, area):
        """An overlay is drawn over `area`: what it hides cannot overlap anything."""
        self.boxes[:] = [b for b in self.boxes if not b[1].colliderect(area)]

    def __enter__(self):
        super().__enter__()
        Display, Instruments = dm_display.Display, ui_sdl.Instruments
        text, private, wprivate = Display.text, Display._private, dm_web_display._private
        itext, number = Instruments.text, Instruments.number
        quit_, hold, slow, dots = Display._quit, Display.record_hold, Display.slow_down, Display.dots

        def display_text(d, x, y, string, face='label', *args, **kwargs):
            box = text(d, x, y, string, face, *args, **kwargs)
            self.add(string, getattr(d.f, face), box)
            return box

        def display_private(d, value, y, **kwargs):
            box = private(d, value, y, **kwargs)
            self.add(value, getattr(d.f, kwargs.get('face', 'jp')), box)
            return box

        def web_private(d, value, y, face='small', *args):
            box = wprivate(d, value, y, face, *args)
            self.add(value, getattr(d.f, face), box)
            return box

        def face_text(f, value, x, y, size=21, *args, **kwargs):
            box = itext(f, value, x, y, size, *args, **kwargs)
            self.add(value, f.fonts[size], box)
            return box

        def face_number(f, value, *args, **kwargs):
            box = number(f, value, *args, **kwargs)
            # Cells, less the right margin of the last figure's: about the ink.
            self.boxes.append((str(value), pg.Rect(box.x, box.y, box.w - round(.04 * box.h), box.h), 1))
            return box

        def quit_question(d, ui):
            self.cover((0, 45, 640, 435))
            return quit_(d, ui)

        def record_hold(d, *args):
            self.cover((0, 440, 640, 40))  # The key bar, or a band.
            return hold(d, *args)

        def page_dots(d, mode, shown):
            half = (len(mode.panels) - 1) * 10 + 6
            self.boxes.append(('page dots', pg.Rect(320 - half, 427, 2 * half + 1, 13), 1))
            return dots(d, mode, shown)

        def slow_down(d, ui, limit):
            self.cover(dm_display._SLOW_DASH if ui.panel.key == 'dash' else dm_display._SLOW)
            return slow(d, ui, limit)

        for owner, name, wrapper in ((Display, 'text', display_text), (Display, '_private', display_private),
                                     (dm_web_display, '_private', web_private), (Instruments, 'text', face_text),
                                     (Instruments, 'number', face_number), (Display, '_quit', quit_question),
                                     (Display, 'record_hold', record_hold), (Display, 'slow_down', slow_down),
                                     (Display, 'dots', page_dots)):
            self.enter_context(patch.object(owner, name, wrapper))
        return self

    def faults(self):
        """Text off the screen, text over other text, text squeezed past reading."""
        found = [f'off screen {s!r} {tuple(r)}' for s, r, _ in self.boxes if not SCREEN.contains(r)]
        found += [f'squeezed {s!r} to {scale:.0%}' for s, _, scale in self.boxes if scale < SQUEEZE]
        for i, (a, ra, _) in enumerate(self.boxes):
            for b, rb, _ in self.boxes[i + 1:]:
                clip = ra.clip(rb)
                if clip.w >= 3 and clip.h >= 3 and clip.w * clip.h >= 24 and (a, ra) != (b, rb):
                    found.append(f'overlap {a!r} / {b!r} {tuple(clip)}')
        return found
