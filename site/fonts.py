# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The letters of the site's headings, names and buttons: M PLUS 1 ExtraBold (SIL OFL 1.1), cut into files of which a browser fetches only
those that a page needs: Latin, what the Japanese home page adds, what the other pages add, and the rest of the common characters, so
that new words have their letters before this runs again. After many new headings, with the site built:

    uv run --no-project --with fonttools==4.60.1 --with brotli==1.1.0 python site/fonts.py
"""
import hashlib
from html import unescape
import os
from pathlib import Path
import re
from urllib.request import urlopen

SITE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'kiseki-shots'
MPLUS = 'https://raw.githubusercontent.com/coz-m/MPLUS_FONTS/96fd4c09ca047395dad92a0a575ea37cc91f013e/'
# What is set in it: the same list as `display` in verify.ts.
SET = re.compile(r'<(h[1-3]|strong|label)\b[^>]*>(.*?)</\1>|<a class="(?:name|button)"[^>]*>(.*?)</a>', re.S)


def fetched(url, sha256):
    """A file from the network, fetched once."""
    path = CACHE / f'{sha256[:8]}-{url.rsplit("/", 1)[1]}'
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with urlopen(url) as source:
            path.write_bytes(source.read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        raise SystemExit(f'{path} is not the file expected: delete it')
    return path


def bold():
    return fetched(MPLUS + 'fonts/MPLUS1/ttf/MPLUS1-ExtraBold.ttf', '7480764848b76468020785d4c1d58838bfde1c21d8bfa3438ba479032fa0bd89')


def japanese():
    """The Japanese face of ROCKNIX, which the repository does not hold: for shots.py and the tests that measure text by it."""
    return fetched('https://github.com/notofonts/noto-cjk/raw/Sans2.004/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf',
                   '2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b')


def ranges(points):
    runs = []
    for point in sorted(points):
        if runs and runs[-1][1] == point - 1:
            runs[-1][1] = point
        else:
            runs.append([point, point])
    return ', '.join(f'U+{a:X}' if a == b else f'U+{a:X}-{b:X}' for a, b in runs)


def main():
    from fontTools import subset
    from fontTools.ttLib import TTFont

    pages = {path: {ord(letter) for _, one, other in SET.findall(path.read_text('utf-8')) for letter in unescape(re.sub('<[^>]*>', '', one or other))}
             for path in (SITE / 'dist').rglob('*.html')}
    if not pages:
        raise SystemExit('Build the site first')
    used = set().union(*pages.values())
    # The rows of JIS X 0208 with signs, kana and the common kanji.
    common = {ord(bytes((row, cell)).decode('euc_jp', 'ignore') or ' ') for row in (*range(0xA1, 0xA3), *range(0xA4, 0xA6), *range(0xB0, 0xD0))
              for cell in range(0xA1, 0xFF)}
    latin = set(range(0x20, 0x7F)) | {point for point in used if point < 0x2E80}
    parts, taken = {}, set()
    for name, points in ('latin', latin), ('home', pages[SITE / 'dist/index.html']), ('site', used), ('spare', common):
        parts[name] = points - taken
        taken |= points

    css = ['/* Made by fonts.py. M PLUS 1, © The M+ FONTS Project Authors, SIL Open Font License 1.1: /fonts/MPLUS1-OFL.txt */']
    out = SITE / 'src/assets/fonts'
    out.mkdir(parents=True, exist_ok=True)
    options = subset.Options(flavor='woff2', layout_features=['kern', 'palt', 'liga', 'calt'], recalc_timestamp=False)
    source = bold()
    has = set(TTFont(source).getBestCmap())
    for name, points in parts.items():
        font = subset.load_font(str(source), options)
        cut = subset.Subsetter(options)
        cut.populate(unicodes=points & has)
        cut.subset(font)
        subset.save_font(font, str(out / f'{name}.woff2'), options)
        css.append(f'@font-face {{ font-family: "M PLUS 1"; font-weight: 800; font-display: swap; '
                   f'src: url(./assets/fonts/{name}.woff2) format("woff2"); unicode-range: {ranges(points & has)}; }}')
    (SITE / 'src/fonts.css').write_text('\n'.join(css) + '\n')
    public = SITE / 'public/fonts'
    public.mkdir(parents=True, exist_ok=True)
    licence = fetched(MPLUS + 'OFL.txt', '04971e3fcee60b247395150d93b3616f6a0b092572332c96187b472976553abc')
    (public / 'MPLUS1-OFL.txt').write_bytes(licence.read_bytes())


if __name__ == '__main__':
    main()
