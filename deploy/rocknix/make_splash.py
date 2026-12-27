# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Render rocknix/splash.png, the opening image, and the others of its kind. Run again only when the artwork changes.

    SDL_VIDEODRIVER=dummy PYTHONPATH=rocknix:src uv run --no-project --with pygame-ce==2.5.6 \
        python -B deploy/rocknix/make_splash.py [NotoSansCJKsc-Regular.otf]

Pass the handheld's /usr/share/fonts/truetype/noto-cjk/NotoSansCJKsc-Regular.otf when rendering on
a desktop, so 「起動中…」 has the same face as the app's own Japanese text.
The version is drawn at launch by dm_splash, so a version bump does not touch the image.
"""

import os
from pathlib import Path
import sys

import pygame

from dm_core import FONT_DIR, H, HERE, W, Fonts, T, aa_polygon


def slab(surface, x, y, w, h, color, slant):
    aa_polygon(surface, [(x + slant, y), (x + w + slant, y), (x + w, y + h), (x, y + h)], color)


def render(words, cjk=None, more=()):
    pygame.display.init()
    pygame.font.init()
    screen = pygame.Surface((W, H))
    screen.fill(T.bg)
    fonts = Fonts()

    word = pygame.font.Font(str(FONT_DIR / 'BarlowSemiCondensed-SemiBold.ttf'), 150)
    word.set_italic(True)
    image = word.render('KISEKI', True, T.text)
    ink = image.get_bounding_rect()
    left = (W - ink.width) // 2 - ink.x
    screen.blit(image, (left, 196 - ink.centery))
    # The header motif: an accent slab with three cut-outs, then one bar per drive mode.
    x, y, gap = (W - ink.width) // 2 - 6, 268, 10
    lime = round(ink.width * .46)
    step = (ink.width - lime) / 3
    slab(screen, x, y, lime - gap, 14, T.accent, 6)
    for i in range(3):
        slab(screen, x + 12 + 9 * i, y + 3, 4, 8, T.bg, 3)
    for i, color in enumerate((T.cold, T.touge, T.drag)):
        slab(screen, x + lime + step * i, y, step - gap, 14, color, 6)

    middle = pygame.font.Font(cjk, 21) if cjk else fonts.jp
    for i, line in enumerate(more):  # In place of the line below the name.
        image = middle.render(line, True, T.text)
        screen.blit(image, image.get_rect(center=(W // 2, 330 + 36 * i)))
    label = fonts.label.render('LIVE  INSTRUMENTS     /     RG40XX H', True, T.muted)
    if not more:
        screen.blit(label, label.get_rect(center=(W // 2, 318)))
    pygame.draw.line(screen, T.line, (0, 437), (W - 1, 437))
    face = pygame.font.Font(cjk, 17) if cjk else fonts.note
    note = face.render(words, True, T.text)
    # Centre the ink, not the line box, as Display.text does with Fonts.offsets.
    screen.blit(note, note.get_rect(left=24, centery=457 + note.get_rect().centery
                                    - note.get_bounding_rect().centery))
    return screen


if __name__ == '__main__':
    os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
    # The last three are of the first start (deploy/rocknix/port/KISEKI.sh), before there is any Python to draw with.
    for name, words, *more in (
            ('splash.png', '起動中…'), ('splash-update.png', '更新しています…'),
            ('splash-install.png', '最初の準備をしています…', 'アプリを動かすための部品を受け取っています',
             '約 25 MB・1 回だけです。そのままお待ちください'),
            ('splash-network.png', '20 秒で閉じます', 'ネットワークにつながりません',
             'Wi-Fi につないでから、もう一度起動してください'),
            ('splash-failed.png', '20 秒で閉じます', '入れられませんでした',
             'ZIP をもう一度コピーしてください。理由は kiseki/install.log')):
        target = HERE / name
        pygame.image.save(render(words, sys.argv[1] if sys.argv[1:] else None, more), str(target))
        print(Path(target).relative_to(HERE.parent))
