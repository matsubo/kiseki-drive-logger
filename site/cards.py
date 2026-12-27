# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The picture that a link to a page shows, for each page in both languages: the title of the page above the handheld with one screen of
the app (src/cards.json), as on the home page. shots.py draws them after the screens; to draw them alone from the screens that are there:

    uv run --no-project --python 3.14 --with pygame-ce==2.5.8 --with resvg-py==0.6.0 python site/cards.py
"""
import io
import json
import os
from pathlib import Path

import pygame as pg
import resvg_py

import fonts

SITE = Path(__file__).resolve().parent
WIDTH, HEIGHT, MARGIN = 1200, 630, 56
TITLE = 76
LIGHT, SKY, NAVY, ORANGE = '#d3ebf7', '#8fc4de', '#0c2135', '#f26a1b'  # Of home.css and style.css.
# One unit of handheld.svg, whose body is 1266 wide, with its screen of 640x480 at 313, 70. Its lower edge is cut off here.
UNIT = 1060 / 1266
LEFT, TOP = (WIDTH - 1060) // 2, 190


def drawing(name, units):
    """A drawing of the site, `units` wide."""
    svg = (SITE / f'src/assets/{name}.svg').read_text('utf-8')
    return pg.image.load(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=svg, width=round(units * UNIT)))), 'x.png')


def draw(screens, out):
    """All cards from the folder `screens` into the folder `out`."""
    pg.font.init()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob('*.jpg'):
        old.unlink()
    bold = str(fonts.bold())
    name = pg.font.Font(bold, 28).render('KISEKI Drive Logger', True, NAVY)
    ground = pg.Surface((WIDTH, HEIGHT))
    for y in range(HEIGHT):
        ground.fill(pg.Color(LIGHT).lerp(SKY, y / HEIGHT), (0, y, WIDTH, 1))
    at, high = TOP + round(209 * UNIT), round(253 * UNIT)
    for colour, y, height in (NAVY, at, 4), (ORANGE, at + 9, high - 18), (NAVY, at + high - 4, 4):
        ground.fill(colour, (0, y, WIDTH, height))
    ground.blit(drawing('handheld', 1400), (LEFT - round(67 * UNIT), TOP - round(10 * UNIT)))
    glass = drawing('glass', 1266)
    for path, page in json.loads((SITE / 'src/cards.json').read_text('utf-8')).items():
        shot = pg.transform.smoothscale(pg.image.load(str(screens / f'{page["screen"]}.png')), (round(640 * UNIT), round(480 * UNIT)))
        for lang in 'ja', 'en':
            card = ground.copy()
            wide = pg.font.Font(bold, TITLE).size(page[lang])[0]
            title = pg.font.Font(bold, min(TITLE, TITLE * (WIDTH - 2 * MARGIN) // wide)).render(page[lang], True, NAVY)
            card.blit(name, (MARGIN, 26))
            card.blit(title, title.get_rect(midleft=(MARGIN - 3, 122)))
            card.blit(shot, (LEFT + round(313 * UNIT), TOP + round(70 * UNIT)))
            card.blit(glass, (LEFT, TOP))
            pg.image.save(card, str(out / f'{lang}-{path.strip("/").replace("/", "-") or "home"}.jpg'))


if __name__ == '__main__':
    os.environ['SDL_VIDEODRIVER'] = 'dummy'
    draw(SITE / 'src/assets/screens', SITE / 'public/og')
