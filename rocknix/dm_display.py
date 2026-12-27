# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Native KISEKI faces for the 640 × 480 handheld and its live sensor hub."""
from functools import cache, partial
import math
import time
from typing import NamedTuple

import pygame as pg
from glt.ui_sdl import Instruments, nearest, whole
from dm_cameras import SCREEN_MAX_HZ, CameraLights
from dm_drag import BRAKE, ITEMS, REASONS
from dm_graph import ALL, BUCKETS, EXTRAS
from dm_open import CHORD_HOLD_S, END_HOLD_S, PAUSE_ENDS_S
import dm_pids
from dm_power import handheld_battery
from dm_update_panel import KEY
from dm_vehicle import VEHICLE
from dm_version import NOTES, RELEASE, VERSION
from dm_web_auto import SYNC_OFF

from dm_core import (
    FONT_DIR, T, Icon, Fonts, TextCache, PRESSURE_FMT, aa_circle, aa_polygon, arc_band,
    conv_pressure, conv_speed, conv_temp, fmt, fmt_laptime, mix, polar, thick_line, thick_polyline,
)


# The status bar, top right on every screen (the Web group draws its own header): the handheld's
# battery and the record indicator, drawn as cached images.
_BATTERY, _BATTERY_AT = (23, 12), (574, 16)
# The storage light left of it (DriveModeUI.card and .working), and where what stands left of that ends.
_CARD, _CARD_AT = (12, 16), (556, 14)
LEFT_OF_CARD = 549
_RECORD, _RECORD_AT = 16, (606, 14)
# The warning band's top: in the key bar, on every panel.
_BAND_Y = 440
# L2+R2 held: the hold's progress and what it will do, in the key bar's place (over a band too), where
# it hides no title or gauge. Its keys are of no use while both triggers are held.
_HOLD = pg.Rect(12, _BAND_Y, 616, 36)
# Large words over any screen (DriveModeUI.notice): 記録を開始しました, 記録していません.
_NOTICE = pg.Rect(50, 160, 540, 160)
# No card or a card error: the whole screen flashes this long (s) from when it begins, then the
# band alone stays, saying what to do. A flash that went on would blind at night.
_UNSAVED_FLASH_S = 10
# WCAG 2.3.1: whole-screen changes start at least this far apart, whichever flash asks for them.
_INVERSION_GAP_S = 1 / SCREEN_MAX_HZ
# A camera warning's faster strobe: the band and this border only. Both together stay under
# dm_cameras.STROBE_AREA of the screen; each strobe swings only to the band's colour dimmed by _DIM.
_BORDER = 8
_DIM = .35
# The shift light on the circuit's lap timer and gear: both edges, between header and key bar, left free by the panels.
_EDGES = pg.Rect(0, 45, 12, 387), pg.Rect(628, 45, 12, 387)
# Over the camera's limit the whole screen turns this much (of 255) toward red: no further, so the
# red speed still reads on it (4.7:1).
_TINT = 70
# 減速 and the excess, in place of the gear on the dashboard and mid-screen elsewhere.
_SLOW_DASH, _SLOW = pg.Rect(396, 120, 228, 204), pg.Rect(206, 168, 228, 204)
# Paused, in words and its own colour beside the indicator: over the recording's time, and left of the Web's address.
_PAUSED, _PAUSED_WEB = pg.Rect(LEFT_OF_CARD - 109, 8, 109, 28), pg.Rect(226, 8, 126, 28)
# Record indicator per DriveModeUI.record_state: writing blinks, the rest is steady. Writing without
# a position shows the ring (Display.status_bar).
_INDICATOR = {'gps': 'rec', 'obd': 'rec', 'waiting': 'armed', 'paused': 'pause', 'stopped': 'stop', 'nocard': 'fault',
              'error': 'fault'}
# The same state in words, for the recording's row in the history list.
_RECORDING = {'gps': '記録中', 'obd': '記録中', 'waiting': '入力待ち', 'paused': '一時停止中', 'stopped': '記録停止中',
              'nocard': 'カード未検出', 'error': '記録エラー'}
# One hour of GPS and G rows on the card (CSV and VBO, MB) per recording rate, measured through the
# recorder's own writers: 1.0, 5.1, 10.3 and 25.7 MB. OBD adds about 8 MB at any rate, and all else the car gives 4 to 6.
_RECORD_MB = {1: 1, 5: 5, 10: 10, 25: 26}

# グラフ: the panel's own image, drawn again at most every _GRAPH_S and at once after a button; the frames
# between show it as it is. Six cells, down the left half and then the right: two rows of text, and below them the
# plot of 2 px a column, its scale's ends to the left of it.
_GRAPH_S = .1
_GRAPH, _CELL = pg.Rect(0, 88, 640, 336), (320, 112)
LIST_ROWS = 9  # Of the lists that scroll: what a graph may show, what the car gives.
_PLOT = pg.Rect(310 - 2 * BUCKETS, 43, 2 * BUCKETS, 67)  # In its cell.
_NAME_W = 180  # A name up to this wide leaves room for any value beside it.
_SPAN = {30: '30 秒', 60: '60 秒', 300: '5 分', 900: '15 分'}

_CONFIRM = {'unpair': ('登録した機器をすべて解除しますか？', '次回から RaceBox と OBD に自動接続しません',
                       '再登録には機器の検索とペアリングが必要です'),
            'unzero': ('G センサーのゼロ点を解除しますか？', 'G 表示は RaceBox の取付け角度のままになります',
                       '停車中に A でいつでも設定し直せます')}
_CONFIRM['unzero_auto'] = (*_CONFIRM['unzero'][:2], '最近の停車の記録も消し、次の停車から測り直します')


# Title, context and allowed actions for each modal SessionBrowser view.
_REVIEW = {
    'vehicle': ('前回の目標・車両の確認', 'SAME VEHICLE', (('A', '同じ車'), ('X', '別の車'), ('B', '戻る'))),
    'goal': ('次回の目標', 'LOCAL  /  GOAL', (('←→', '目標'), ('A', '保存'), ('B', '戻る'))),
    'send': ('Claude Code / 外部送信', 'SEND PREVIEW', (('B', '中止'), ('A', '送信'))),
    'analyzing': ('Claude Code / 分析中', 'ANTHROPIC', (('B', '中止'),)),
    'advice': ('走行の振り返り', 'INSIGHTS', (('B', '詳細'),)),
}


_UPLOAD = {'detail': ('Web 送信済', T.ok), 'summary': ('Web 要約済', T.ok),
           'excerpt': ('Web 区間済', T.ok), 'partial': ('Web 一部のみ', T.warn),
           'exists': ('Web 受領済', T.ok),
           'unsent': ('Web 未送信', T.warn), 'manual': ('未送信・自動なし', T.warn),
           'blocked': ('自動送信不可', T.warn),
           'open': ('送信不可', T.muted)}


# Where a missing or failing card is fixed: another card under 記録 › 記録先.
_CARD_HINT = 'カードを確認：設定 → 記録先'
# What a look at the card found (dm_card.BAD).
_BAD_CARD = {'missing': 'なし', 'readonly': '書込不可', 'full': '空き不足', 'error': '読込不可'}
# A card error the recorder gives no (known) name.
_CARD_ERROR = f'記録エラー・記録停止    {_CARD_HINT}'


class Band(NamedTuple):
    """The warning band's ground colour, icon and words; `camera` the camera warning it shows."""
    color: tuple
    icon: str
    title: str
    camera: tuple | None = None


# The warning band shows the first of these with something to say (Display._band_<name>), one at a
# time in the key bar. A camera lasts seconds and must never wait, nor its flash; then a recording
# that is not being kept (red); then heat; for some seconds once a day, parked with no recording, a new version of
# the app; then the recording's amber notices (stopped, a card
# catching up, no position); then a receiver reconnecting; last the Web link's expiry, only while
# parked (and in the navigator). The dashboard's oil and coolant readings turn red while hot too.
BANDS = ('camera', 'recording', 'temperature', 'update', 'recording_notice', 'connection', 'link')
# The recorder's trouble (DriveModeUI.writer_state), and what it does about it.
_TROUBLE = {'stalled': '記録エラー・カードの書き込みが遅れています',
            'failed': '記録エラー・カードを確認（書ければ自動で再開）',
            'full': '記録エラー・カードの空きが不足',
            'halted': '記録エラー・記録を開始し直してください'}


def _lap_quality(t):
    """Lap-timing grade from the receiver's horizontal accuracy and update rate."""
    if not t.gnss_fix or t.hacc_m is None:
        return '測位なし', T.crit
    if t.fix == '3D' and t.hacc_m <= 1.0 and (t.rate_hz or 0) >= 20:
        return 'ラップ計測  良好', T.ok
    if t.lap_fix:
        return 'ラップ計測  可', T.warn
    return 'ラップ計測  精度不足', T.crit


def _inverted():
    """Flash phase shared by every frame: on for 0.5 s, off for 0.5 s."""
    return int(time.monotonic() / .5) % 2 == 1


def _luminance(rgb):
    c = [v / 255 for v in rgb]
    c = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


@cache
def _ink(ground, inverted):
    """Dark or light text, whichever contrasts more with `ground` as the frame shows it."""
    def shown(rgb):
        return tuple(255 - v for v in rgb) if inverted else rgb

    def contrast(ink):
        high, low = sorted((_luminance(shown(ground)), _luminance(shown(ink))), reverse=True)
        return (high + .05) / (low + .05)

    return max((T.bg, T.text), key=contrast)


def _indicators():
    """The record indicator's images, supersampled once like the battery.

    rec: a red dot (blinks while writing), armed: a red ring (on, waiting for data to write; blinking,
    writing without a position), pause: two bars (paused), stop: a square (stopped by the owner), fault: a red
    square (no card or a card error).
    """
    images = {}
    for name, color in (('rec', T.crit), ('armed', T.crit), ('pause', T.pause), ('stop', T.warn),
                        ('fault', T.crit)):
        art = pg.Surface((_RECORD * 4,) * 2)
        art.fill(T.bg)
        if name == 'rec':
            pg.draw.circle(art, color, (32, 32), 28)
        elif name == 'armed':
            pg.draw.circle(art, color, (32, 32), 26, 8)
        elif name in ('stop', 'fault'):
            pg.draw.rect(art, color, (8, 8, 48, 48), border_radius=6)
        else:
            pg.draw.rect(art, color, (10, 6, 16, 52), border_radius=4)
            pg.draw.rect(art, color, (38, 6, 16, 52), border_radius=4)
        images[name] = pg.transform.smoothscale(art, (_RECORD, _RECORD))
    return images


def _cards():
    """The storage light's images: the outline of an SD card, 'ok'; filled red, 'write', or green, 'read', while its
    disk works. Not known: a faint outline with a question mark. Bad: never filled, but a bright outline with a cross in
    it, so that it is told from the red of writing without its colour."""
    images, (w, h) = {}, _CARD
    shape = [(3, 3), (30, 3), (44, 17), (44, 60), (3, 60)]
    for name, edge, fill in (('ok', T.muted, None), ('write', T.crit, T.crit), ('read', T.ok, T.ok), (None, T.line, None),
                             ('bad', T.text, None)):
        art = pg.Surface((w * 4, h * 4))
        art.fill(T.bg)
        if fill:
            pg.draw.polygon(art, fill, shape)
        pg.draw.lines(art, edge, True, shape, 5)
        if name == 'bad':
            pg.draw.line(art, T.crit, (11, 23), (36, 52), 9)
            pg.draw.line(art, T.crit, (36, 23), (11, 52), 9)
        elif name is None:
            mark = pg.font.Font(str(FONT_DIR / 'Barlow-SemiBold.ttf'), 11 * 4).render('?', True, T.muted)
            ink = mark.get_bounding_rect()
            art.blit(mark, (w * 2 - ink.centerx, 35 - ink.centery))
        else:
            for x in (13, 24):  # Its contacts.
                pg.draw.line(art, T.bg if fill else edge, (x, 5), (x, 20), 5)
        images[name] = pg.transform.smoothscale(art, _CARD)
    return images


def _elapsed(ms):
    if ms is None:
        return '--'
    if 0 < ms < 1000:
        return f'0:00.{ms:03}'
    minutes, seconds = divmod(ms // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes}:{seconds:02}'


class Display:
    def __init__(self, screen):
        self.s = screen
        self.face = Instruments(screen, str(FONT_DIR / 'Barlow-SemiBold.ttf'))
        self.f = Fonts()
        self.textures = TextCache()
        self.maps = {}
        self._ghost_map = None
        self.dial = None
        self._graph = None  # グラフ's image, and what it was drawn for and when.
        self._graph_key, self._graph_at = None, -math.inf
        self._power_due = -math.inf
        self._power_icon = pg.Surface(_BATTERY)
        self._indicators = _indicators()
        self._cards = _cards()
        self.inverse = pg.Surface(screen.get_size())
        self.tint = pg.Surface(screen.get_size())
        self.tint.fill(T.crit)
        self.tint.set_alpha(_TINT)
        self._camera_lights = CameraLights()
        self._screen, self._screen_at = None, -math.inf  # This frame's 'invert' or 'tint', when the last began.
        self._unsaved_at = None  # When the card went missing or failed, while it stays so.
        self.speeding = None  # The camera warning's 'over' or 'caution', for the speed readouts.
        self.record_key = None  # ('L2+R2', its action) on screens where the hold records, else None.
        self.key_toast = None  # A message shown in place of a screen's own key bar (KISEKI Web).

    def text(self, x, y, string, face='label', color=T.text, align='left', cached=True):
        """`cached=False` for a value that changes every reading: it would only churn the texture cache."""
        font = getattr(self.f, face)
        img = self.textures.get(font, str(string), color) if cached else font.render(str(string), True, color)
        box = img.get_rect(centery=round(y) + self.f.offsets.get(face, 0))
        setattr(box, align if align != 'center' else 'centerx', round(x))
        self.s.blit(img, box)
        return box

    def _private(self, value, y, *, x=20, width=600, face='jp', color=T.text, center=False):
        """Keep downloaded course names and private review text out of the texture cache."""
        image = getattr(self.f, face).render(value, True, color)
        if image.get_width() > width:
            image = pg.transform.smoothscale(image, (width, image.get_height()))
        if center:
            x += (width - image.get_width()) // 2
        box = image.get_rect(left=x, centery=y+self.f.offsets.get(face, 0))
        self.s.blit(image, box)
        return box

    def _course_name(self, course, x, y, width, face, color, align='left'):
        """An own course has a private name of any length."""
        if not course.own:
            return self.text(x, y, course.name, face, color, align)
        font, name = getattr(self.f, face), course.name
        if font.size(name)[0] > width:
            low, high = 0, len(name)  # So many characters fit, so many do not.
            while high - low > 1:
                middle = (low + high) // 2
                low, high = (middle, high) if font.size(name[:middle] + '…')[0] <= width else (low, middle)
            name = name[:low] + '…'
        return self.text(x, y, name, face, color, align, cached=False)

    def line(self, x, y, x2, y2, color=T.line, width=1):
        pg.draw.line(self.s, color, (x, y), (x2, y2), width)

    def slab(self, x, y, w, h, color, slant=10):
        aa_polygon(self.s, [(x + slant, y), (x+w, y), (x+w-slant, y+h), (x, y+h)], color)

    def bar(self, x, y, w, h, fraction, color):
        pg.draw.rect(self.s, T.track, (x, y, w, h))
        pg.draw.rect(self.s, color, (x, y, round(w * min(1, max(0, fraction))), h))

    def number(self, x, y, value, unit='', face='value', color=T.text, cached=True):
        box = self.text(x, y, value, face, color, cached=cached)
        if unit:
            self.text(box.right + 5, y + getattr(self.f, face).get_ascent() * .27 - 4, unit, 'label', T.muted)

    def _keys_right(self, items):
        x, gap = 16, 10 if len(items) >= 6 else 19
        for key, label in items:
            face = 'micro' if key.isascii() else 'note'
            x += max(25, self.textures.get(getattr(self.f, face), key, T.text).get_width() + 13) + 6
            x += self.textures.get(self.f.note, label, T.muted).get_width() + gap
        return x - gap

    def keys(self, items):
        if self.key_toast:
            self.text(320, 458, self.key_toast, 'jp', self.color, 'center')
            return
        if self.record_key and self._keys_right([*items, self.record_key]) <= 624:
            items = [*items, self.record_key]  # Only where it fits: the screen's own keys come first.
        x = 16
        for key, label in items:
            face = 'micro' if key.isascii() else 'note'
            w = max(25, getattr(self.f, face).size(key)[0] + 13)
            pg.draw.rect(self.s, T.line, (x, 445, w, 25), 1, 3)
            self.text(x+w//2, 457, key, face, T.text, 'center')
            x = self.text(x+w+6, 457, label, 'note', T.muted).right + (10 if len(items) >= 6 else 19)

    def status_bar(self, ui, timed=True):
        """Storage light, battery and record indicator, in the same place on every screen; `timed`: with the recording's time."""
        self._battery()
        card = ui.card
        self.s.blit(self._cards[card and (ui.working or 'ok' if card == 'ok' else 'bad')], _CARD_AT)
        name = _INDICATOR[ui.record_state]
        writing = name == 'rec'
        if writing and not ui.tm.gnss_fix:
            name = 'armed'  # Written without a position (OBD alone, or no fix): a ring, still blinking.
        if not writing or not _inverted():  # Writing: on 0.5 s, off 0.5 s, like every flash here.
            self.s.blit(self._indicators[name], _RECORD_AT)
        if name == 'pause':
            at = _PAUSED if timed else _PAUSED_WEB
            pg.draw.rect(self.s, T.pause, at, border_radius=5)
            self.text(at.centerx, at.centery, '一時停止中', 'jp', _ink(T.pause, False), 'center')
        elif timed and ui.hub.log.enabled:  # For how long rows were written: 2:05, in hours and minutes.
            minutes = int(ui.open.seconds // 60)
            self.text(LEFT_OF_CARD, 22, f'{minutes // 60}:{minutes % 60:02}', 'label', T.text, 'right')

    def _battery(self):
        now = time.monotonic()
        if now >= self._power_due:
            self._power_due = now + 10
            pct, charging = handheld_battery()
            # Supersample on refresh only, keeping even a 1% charge visible.
            art = pg.Surface((92, 48))
            art.fill(T.bg)
            shell = T.muted
            if pct is None:
                pg.draw.rect(art, T.muted, (30, 21, 24, 6), border_radius=3)
            else:
                if pct <= 20:
                    shell = T.crit if pct <= 10 else T.warn
                if pct:
                    fill = shell if pct <= 20 else T.accent
                    pg.draw.rect(art, fill, (8, 10, max(1, round(68*pct/100)), 28), border_radius=6)
            pg.draw.rect(art, shell, (0, 2, 84, 44), 4, 12)
            pg.draw.rect(art, shell, (86, 16, 6, 16), border_radius=3)
            if charging:
                # A dark keyline separates the bolt from both the fill and rim.
                bolt = ((50, 2), (27, 27), (41, 27), (35, 46), (57, 21), (44, 21))
                pg.draw.lines(art, T.bg, True, bolt, 7)
                pg.draw.polygon(art, T.text, bolt)
            pg.transform.smoothscale(art, _BATTERY, self._power_icon)
        self.s.blit(self._power_icon, _BATTERY_AT)

    def header(self, ui, mode):
        t = self.tm
        sensors = ('LIVE' if t.gnss_fix else 'SEARCH' if t.racebox_connected else 'OFFLINE',
                   'LIVE' if t.obd_connected else 'OFFLINE',
                   'LIVE' if t.racebox_connected and t.total_g is not None else 'OFFLINE')
        if ui.menu_open:
            page = 'MENU'
        elif ui.show_max:
            page = ''  # 最大値 on a tab of its own, below.
        else:
            page = 'DASHBOARD' if ui.panel.key == 'dash' else ui.panel.title
        self.face.header(mode.key.upper(), page, sensors, '', T.bg, '', ('GPS', 'OBD', 'G'))  # G: the G sensor.
        if ui.show_max and not ui.menu_open:
            self.slab(124, 6, 146, 31, T.warn)
            self.text(197, 22, '最大値', 'jp', T.bg, 'center')
        self.status_bar(ui)

    def _max_frame(self):
        """Round the panel while it shows peaks, not live readings: they must not pass for the speed now."""
        pg.draw.rect(self.s, T.warn, (2, 45, 636, 387), 3)

    def dots(self, mode, shown):
        """Which panel of the driving mode this is: a dot for each on the footer's line, the shown one larger."""
        x = 320 - (len(mode.panels) - 1) * 10
        pg.draw.rect(self.s, T.bg, (x - 14, 426, 2 * (320 - x) + 29, 14))
        for i in range(len(mode.panels)):
            aa_circle(self.s, x + 20*i, 433, *((6, mode.color) if i == shown else (3, T.dim)))

    def tabs(self, ui):
        """In place of a title, the shown one lit (L2/R2 between them): the groups of 設定, or the list and
        the statistics of 走行履歴."""
        if ui.mode.key == 'settings':
            labels, shown = [group.label for group in ui.mode.panels], ui.panel_idx['settings']
        else:
            another = ui.history_tab == 1 and ui.stats.day is not None
            labels, shown = ('一覧', '日' if another else '今日', '週', '月', '年'), ui.history_tab
        for i, label in enumerate(labels):
            self.slab(18 + i*121, 52, 120, 28, self.color if i == shown else T.card, 8)
            self.text(78 + i*121, 66, label, 'note', T.bg if i == shown else T.muted, 'center')
        self.line(20, 86, 620, 86)

    def footer(self, ui, mode, peaks, band=False):
        """The key bar, or a toast; nothing under a warning band, which takes its place."""
        self.line(0, 433, 639, 433, T.line, 2)
        if not (ui.menu_open or mode.about or (ui.panel.key == 'ghost' and ui.ghost.confirming)):
            self.dots(mode, ui.panel_idx[mode.key])
        if band:
            return
        if ui.toast_shown:
            self.text(320, 458, ui.toast[0], 'jp', self.color, 'center')
            return
        if ui.menu_open:
            panels = [] if mode.about else [('←→', '列'), ('L2/R2', 'パネル')]
            self.keys([('↑↓', '選ぶ'), *panels, ('A', '開く'), ('B', '閉じる')])
        elif ui.panel.key == 'history':
            self.history_keys(ui.history, ui.hub.log.path, ui.auto.on)
        elif ui.panel.key == 'stats':
            self.keys([('L2/R2', '切替'), ('←→', '期間'), ('B', '戻る'), ('Y', '設定')])
        elif ui.panel.key == 'gnss':
            self.keys([('B', '戻る'), ('SELECT', 'メニュー'), ('Y', '設定')])
        elif ui.panel.key == 'ghost':
            g = ui.ghost
            if g.confirming:
                self.keys([('B', '中止'), ('A', '使用開始')])
            else:
                keys = [('L2/R2', 'パネル'), ('SELECT', '一覧')]
                if not g.active:
                    keys.append(('A', '使用確認' if g.loaded else 'Web 取込'))
                if g.loaded:
                    keys.append(('X', '消去'))
                self.keys(keys)
        elif ui.mode.key == 'settings':
            keys = [('L2/R2', 'グループ')]
            hub = ui.hub
            if ui.confirm:
                keys = [('B', 'キャンセル'), ('Y', '解除する')]
            elif ui.updater.shown and ui.updater.keys:
                keys += ui.updater.keys
            elif ui.panel.key == 'devices' and hub.found:
                keys = [('↑↓', '選択')] + ([] if hub.busy else [('A', '登録')]) + [('B', '戻る')]
            elif ui.car_list is not None:
                keys = [('↑↓', 'スクロール'), ('←→', 'ページ'), ('B', '戻る')]
            else:
                item = ui.settings_item
                keys.append(('↑↓', '項目'))
                if item.change:
                    keys.append(('←→', '変更'))
                if item.a:
                    keys.append(('A', item.a))
                if item.x:
                    keys.append(('X', item.x))
                keys.append(('B', '戻る'))
            self.keys(keys)
        else:
            keys = [('L1/R1', 'モード'), ('L2/R2', 'パネル'), ('SELECT', '一覧')]
            if ui.panel.key in peaks:
                zero = ui.panel.key == 'g' and (ui.hub.capture is not None or ui.can_zero)
                keys += [('A', '現在値' if ui.show_max else '最大値'), ('X', 'ゼロ点' if zero else 'クリア')]
            elif ui.panel.key == 'lap':
                keys += [('A', '履歴'), ('X', 'リセット')]
            elif ui.panel.key == 'drag':
                keys.append(('X', 'リセット'))
            elif ui.panel.key == 'course':
                keys += [('↑↓', '選択'), ('A', '決定')]
            elif ui.panel.key == 'graph' and ui.graph_pick is not None:
                self.keys([('↑↓', '選択'), ('←→', 'ページ'), ('A', '決定'), ('B', '戻る')])
                return
            elif ui.panel.key == 'graph':
                keys[:] = [('L2/R2', 'パネル'), ('SELECT', '一覧'), ('↑↓', '選択'), ('←→', '長さ'), ('A', '項目')]
            keys.append(('Y', '設定'))
            self.keys(keys)

    def history_keys(self, h, active_path, auto=False):
        if h.view in _REVIEW:
            keys = _REVIEW[h.view][2]
            if h.view in ('send', 'advice') and len(h.lines) > 9:
                keys = (('↑↓', 'スクロール'), *keys)
        elif h.view in ('delete', 'finish'):
            keys = [('B', 'キャンセル'), ('Y', '削除する') if h.view == 'delete' else ('A', '記録を終了')]
        else:
            s = h.selected
            keys = []
            if s:
                active = s.path == active_path
                closed = not active and 'closed' in s.parts
                if h.view == 'list':
                    keys += [('L2/R2', '統計'), *([] if auto else [('↑↓', '選択')]), ('A', '詳細')]
                    if auto:  # In the place of ↑↓, so that how to record still fits.
                        keys.append(('Y', '今すぐ同期'))
                else:
                    # Six keys with ↑↓: short words, or B 戻る would fall off the screen.
                    if len(s.laps) > 4:
                        keys.append(('↑↓', 'ラップ'))
                    if closed:
                        keys.append(('←→', '目標'))
                    if active:
                        keys.append(('A', '記録を終了'))
                    elif 'advice.txt' in s.parts:
                        keys.append(('A', '回答'))
                    elif closed:
                        keys.append(('A', '相談'))
                    if closed:
                        keys.append(('Y', '送り直し' if h.resend and (s.resendable or s.receipt is not None)
                                     else 'Web 送信'))
                if not active:
                    keys.append(('X', '削除'))
            keys.append(('B', '戻る'))
        self.keys(keys)

    def menu(self, ui, modes):
        mode = modes[ui.menu_cursor]
        right = self.text(18, 77, VEHICLE.model, 'title').right
        self.text(right + 18, 77, VEHICLE.transmission, 'label', T.muted)
        self.text(620, 77, 'メニュー', 'jp', mode.color, 'right')
        self.line(16, 104, 624, 104)
        y = 133
        for i, m in enumerate(modes):
            if m.about and not modes[i-1].about:
                self.line(24, y - 13, 225, y - 13)  # The driving modes above, the places below.
                y += 14
            selected = i == ui.menu_cursor
            ink = T.bg if selected and ui.menu_panel is None else (m.color if selected else T.muted)
            self.slab(14, y - 19, 221, 38, m.color if ink == T.bg else T.card)
            self.text(34, y, m.icon, 'symbol', ink)
            self.text(74, y, m.label, 'jp', ink)
            if selected:
                self.text(192, y, Icon.RIGHT, 'symbol', ink)
            y += 44
        if mode.about:
            self._about(ui, mode)
            return
        step = min(62, 308 // len(mode.panels))
        for i, panel in enumerate(mode.panels):
            y = 118 + step//2 + i*step
            focus = ui.menu_panel == i
            if focus:
                self.slab(248, y-step//2+2, 379, step-5, mode.color)
            ink = T.bg if focus else T.text
            self.text(262, y, f'{i+1:02}', 'micro', T.bg if focus else T.dim)
            self.text(297, y, panel.icon, 'symbol', T.bg if focus else mode.color)
            self.text(338, y, panel.label, 'jp', ink)
            if ui.mode is mode and ui.panel is panel:
                self.text(580, y, Icon.CHECK, 'symbol', T.bg if focus else mode.color)
            self.line(255, y+step//2, 615, y+step//2)

    def _about(self, ui, mode):
        """A place in the menu: what it holds and how it stands now. Nothing in it to choose here."""
        self.text(262, 137, mode.icon, 'icon', mode.color)
        self.text(312, 137, mode.label, 'jp', mode.color)
        self.line(255, 166, 615, 166)
        what, more = mode.about
        self.text(262, 198, what, 'jp')
        self.text(262, 232, more, 'note', T.muted)
        t = self.tm
        now = ''
        if mode.key == 'history':
            count, newest = ui.runs
            now = f'{count} 件'
            if newest:
                now += f'   /   最新  {newest[12:14]}/{newest[14:16]}  {newest[17:19]}:{newest[19:21]}'
        elif mode.key == 'gnss':
            now = f'{t.fix} FIX   /   衛星 {fmt(t.sats, "d")}   /   水平 {fmt(t.hacc_m, ".1f")} m' if t.gnss_fix else 'NO FIX'
        if now:
            self.text(262, 270, now, 'note', mode.color)
        self.text(262, 330, 'A で開き、B で元の画面に戻る', 'note', T.muted)

    def _band(self, ui, warning):
        """The first of BANDS with something to say, or None."""
        for name in BANDS:
            band = getattr(self, '_band_' + name)(ui, warning)
            if band:
                return band
        return None

    def _band_camera(self, ui, warning):
        if not warning:
            return None
        distance, limit, speeding = warning
        title = f'オービス   {distance} m'
        if limit is not None:
            title += f'   /   制限 {self.speed(limit)} {self.su}'
        # Red from 300 m, and at any distance within 5 km/h of the limit or over it.
        return Band(T.crit if distance <= 300 or speeding else T.warn, Icon.CAMERA, title, warning)

    def _band_recording(self, ui, warning):
        log = ui.hub.log
        if ui.panel.key == 'history':
            # The list is excluded: sending requires a stopped recording, and the band would hide
            # the keys that send it. Unsavable storage still flashes there at first.
            return None
        if ui.open.paused:
            return None  # Nothing is to be kept now: _band_recording_notice.
        # Never let a drive go unrecorded silently: red when nothing is being kept.
        if log.error and log.trouble != 'stalled':
            return Band(T.crit, Icon.CRIT, _TROUBLE.get(log.trouble, _CARD_ERROR))
        if log.folder is None:
            slot = ui.storage_choices[ui.storage_index].split()[0]
            if ui.open.id is not None:
                return Band(T.crit, Icon.CRIT, f'{slot} なし・記録待ち    {_CARD_HINT}')
            return Band(T.crit, Icon.CRIT, f'{slot} なし・記録停止    {_CARD_HINT}')
        card = ui.card  # Once: other threads change it.
        if not log.error and card in _BAD_CARD:  # Seen by a look, before the recorder meets it.
            slot = ui.storage_choices[ui.storage_index].split()[0]
            return Band(T.crit, Icon.CRIT, f'{slot} {_BAD_CARD[card]}{"" if log.enabled else "・記録停止"}    {_CARD_HINT}')
        if log.enabled and ui.recording_problem == 'nothing':
            return Band(T.crit, Icon.CRIT, 'GPS・OBD が切れています（記録できていません）')
        return None

    def _band_recording_notice(self, ui, warning):
        """Paused; amber: stopped by the owner, a card catching up, or recording without a position."""
        log = ui.hub.log
        if ui.panel.key == 'history':
            return None  # As _band_recording.
        if ui.open.paused:
            left = ui.open.pause_left
            if ui.unrecorded:
                return Band(T.crit, Icon.CRIT, '一時停止中・記録していません    L2+R2 を 1 秒で再開')
            if left <= PAUSE_ENDS_S:
                return Band(T.pause, Icon.CRIT, f'一時停止中    あと {max(1, math.ceil(left / 60))} 分で記録を終了します')
            if ui.card_bad:
                return Band(T.pause, Icon.CRIT, f'一時停止中    {_CARD_HINT}')
            return Band(T.pause, Icon.CRIT, '一時停止中    L2+R2：1 秒で再開・3 秒で終了')
        card = ui.card
        if log.error or card == 'stalled':  # The rest are _band_recording's.
            return Band(T.warn, Icon.CRIT, _TROUBLE.get(card, _CARD_ERROR))
        if not log.enabled:
            # Stopped: the band hides the key bar and its L2+R2 hint, so it says how to start.
            return Band(T.crit if ui.unrecorded else T.warn, Icon.CRIT, '記録していません    L2+R2 を 1 秒押すと記録開始')
        if ui.recording_problem == 'position':
            # The drive goes on without a position: it will be missing from the map.
            lost = 'GPS が切れています' if not self.raw.racebox_connected else 'GPS 測位なし'
            return Band(T.warn, Icon.GNSS, lost + '（記録は続行）')
        return None

    def _band_temperature(self, ui, warning):
        messages = []
        for name, value, key in [('油温', self.raw.oil_c, 'oil'), ('水温', self.raw.coolant_c, 'coolant')]:
            if key in ui.hot:
                messages.append(f'{name} {self.temp(value)}{self.tu}')
        if not messages:
            return None
        return Band(T.crit, Icon.CRIT, '温度警告    ' + '   /   '.join(messages))

    def _band_update(self, ui, warning):
        return Band(T.cold, Icon.INFO, 'アプリの新しい版があります（設定 → 情報）') if ui.updater.announcing else None

    def _band_connection(self, ui, warning):
        # A receiver lost after it was up in this run, or any while moving: one never up (switched off,
        # at home) is no news parked. Never over the history keys that send a run.
        if ui.panel.key == 'history':
            return None
        lost = [name for name, kind in (('GPS', 'racebox'), ('OBD', 'obd'))
                if ui.hub.link[kind] == 'reconnecting' and (kind in ui.linked or ui.measuring)]
        if not lost:
            return None
        return Band(T.warn, Icon.LINK, '・'.join(lost) + ' 再接続中')

    def _band_link(self, ui, warning):
        days = ui.auto.link_days
        # Nothing to do about it on the move, and it would hide the keys that send from history.
        if days is None or ui.panel.key == 'history' or (ui.measuring and not ui.menu_open):
            return None
        return Band(T.warn if days else T.crit, Icon.LINK,
                    f'Web 連携の期限まで あと {days} 日' if days else 'Web 連携の期限切れ')

    def alert(self, ui, band, inverted, strobe):
        """The band; strobe False dims its ground (a camera warning's strobe), never its text."""
        color, icon, title, camera = band
        # A camera band reads in both inversion phases; the unsaved-recording flash inverts the screen
        # as it is. The strobe dims only the ground: text that flipped with it would shimmer.
        ink = _ink(color, inverted and camera is not None)
        if strobe is False:
            color = mix(color, T.bg, _DIM)
        # In the key bar's place on every panel: no reading, title or lap counter is ever hidden.
        y = _BAND_Y
        self.slab(12, y, 616, 36, color)  # Down to 476, inside the screen.
        self.text(30, y+18, icon, 'symbol', ink)
        self.text(65, y+18, title, 'jp', ink)

    def slow_down(self, ui, limit):
        """Over a camera's limit: 減速 and by how much, in place of the gear on the dashboard."""
        box = _SLOW_DASH if ui.panel.key == 'dash' else _SLOW
        pg.draw.rect(self.s, T.bg, box, border_radius=10)
        pg.draw.rect(self.s, T.crit, box, 4, 10)
        self.text(box.centerx, box.top + 70, '減速', 'urgent', T.crit, 'center')
        excess = max(1, round(conv_speed(self.tm.speed, self.su) - conv_speed(limit, self.su)))
        self.face.number(f'+{excess}', box.centerx - 24, box.bottom - 46, 54, T.crit, 150)
        self.text(box.centerx + 48, box.bottom - 30, self.su, 'label', T.crit)

    def draw(self, ui, modes, peaks):
        mode = modes[ui.menu_cursor] if ui.menu_open else ui.mode
        action = ui.chord_action
        self.record_key = action and ('L2+R2', action)
        hold = ui.chord_progress if action else None
        # Numbers read the held `tm`, bars and needles `gauge`; warnings and the shift light stay on `raw`.
        self.tm, self.gauge, self.raw = ui.readouts.shown, ui.readouts.gauge, ui.tm
        self.color = mode.color
        if ui.updater.leaving:
            return ui.updater.draw_switching(self)
        self.su, self.tu, self.pu = (ui.units[k] for k in ('speed', 'temp', 'pressure'))
        now = time.monotonic()
        key = ui.panel.key
        # 設定 and a run's sending: a band would hide the keys of a question or a consent, and a flash its
        # words. A camera alert there is its sound alone (DriveModeUI.render), which follows ストリート.
        quiet = mode.key == 'settings' or (key == 'web' and not ui.menu_open)
        warning = None if ui.menu_open or quiet else ui.camera_warning
        self.speeding = warning and warning[2]
        if quiet:
            # Driving with nothing recorded, over the keys of a plain settings list alone.
            plain = key != 'web' and not ui.menu_open and not ui.confirm and not ui.hub.found
            band = (self._band_recording(ui, None) or self._band_recording_notice(ui, None)
                    ) if ui.unrecorded and plain else None
        elif ui.menu_open:
            band = self._band_link(ui, None)  # The navigator: nothing to do with the drive.
        else:
            band = self._band(ui, warning)
        # A toast answers a button for its 1.5 s in the key bar: over any band but a camera's.
        shown = band if band and (band.camera is not None or not ui.toast_shown) else None
        # While a camera's band shows, the whole screen inverts, faster the nearer it is, or turns red
        # over the limit; the band and a border strobe from 300 m (車両・表示: オービス接近時の画面点滅).
        lights = band.camera if band and ui.camera_flash else None
        screen, strobe = self._camera_lights.update(
            lights and lights[0], lights is not None and lights[2] == 'over', now)
        log = ui.hub.log
        if ui.open.paused or not (log.error or log.folder is None):
            self._unsaved_at = None
        elif self._unsaved_at is None:
            self._unsaved_at = now
        if lights is None:
            # Like the shift light, an unsavable drive must be impossible to miss: invert every 0.5 s,
            # for its first _UNSAVED_FLASH_S. Its band stays.
            unsaved = (self._unsaved_at is not None and now - self._unsaved_at < _UNSAVED_FLASH_S
                       and not ui.menu_open and not quiet)
            screen = 'invert' if unsaved and _inverted() else None
        if screen and screen != self._screen:
            # One limit for every source and kind: a camera warning that comes and goes, or turns red,
            # never hands over early.
            if now - self._screen_at >= _INVERSION_GAP_S:
                self._screen_at = now
            else:
                screen = None
                if lights is not None:
                    self._camera_lights.denied()
        self._screen = screen
        flash = screen == 'invert'
        if self._ghost_map and (key != 'ghost' or ui.menu_open or self._ghost_map[0] is not ui.ghost.course):
            self._ghost_map = None
        if key == 'web' and not ui.menu_open:
            # A message (the hold's カード未検出・記録停止) takes the key bar, as footer() does elsewhere.
            self.key_toast = ui.toast[0] if ui.toast_shown else None
            ui.web.draw(self, partial(self.tabs, ui) if mode.key == 'settings' else None)
            self.key_toast = None
            self.status_bar(ui, timed=False)  # The Web's address is there.
            if ui.quitting is not None:
                self._quit(ui)
            if hold is not None:
                self.record_hold(hold, action)
            return
        self.s.fill(T.bg)
        self.header(ui, mode)
        if ui.menu_open:
            self.menu(ui, modes)
        else:
            review = key == 'history' and (ui.history.view in _REVIEW or (
                ui.history.view == 'detail' and 'closed' in ui.history.selected.parts))
            if mode.key == 'settings' or key == 'stats' or (key == 'history' and ui.history.view == 'list'):
                self.tabs(ui)
            elif key not in ('dash', 'lap', 'ghost') and not review:
                self.text(20, 65, ui.panel.label, 'jp', self.color)
                self.line(20, 86, 620, 86)
            if key in ui.row:
                self.settings(ui)
            else:
                getattr(self, key)(ui)
            if ui.show_max:
                self._max_frame()
            if mode.key == 'circuit' and key in ('lap', 'gear') and self.shift_light(ui):
                for edge in _EDGES:
                    pg.draw.rect(self.s, T.crit, edge)
        self.footer(ui, mode, peaks, shown is not None)
        if screen == 'tint':
            self.s.blit(self.tint, (0, 0))  # Under the band and 減速, which stay as readable as ever.
        if shown:
            self.alert(ui, shown, flash, strobe)
        if self.speeding == 'over':
            self.slow_down(ui, warning[1])
        if strobe is not None:
            pg.draw.rect(self.s, band.color if strobe else mix(band.color, T.bg, _DIM), self.s.get_rect(), _BORDER)
        if flash:
            self.inverse.blit(self.s, (0, 0))
            self.s.fill((255, 255, 255))
            self.s.blit(self.inverse, (0, 0), special_flags=pg.BLEND_RGB_SUB)
        if ui.quitting is not None:
            self._quit(ui)
        if hold is not None:
            self.record_hold(hold, action)

    def tell(self, notice):
        """Large words over the screen (DriveModeUI.notice)."""
        pg.draw.rect(self.s, T.bg, _NOTICE.inflate(12, 12), border_radius=14)
        pg.draw.rect(self.s, notice.color, _NOTICE, border_radius=10)
        ink = _ink(notice.color, False)
        lines = 3 if notice.key else 2
        title = self.textures.get(self.f.loud, notice.title, ink)
        self.s.blit(title, title.get_rect(center=(320, _NOTICE.top + (62 if lines == 2 else 50))))
        self.text(320, _NOTICE.top + (122 if lines == 2 else 102), notice.detail, 'jp', ink, 'center')
        if notice.key:
            self.text(320, _NOTICE.top + 138, notice.key, 'jp', ink, 'center')

    def record_hold(self, fraction, action):
        """L2+R2 held, over the key bar or band: a ring filling toward 記録開始. While the recording is on, what letting
        go does from the mark on, and a bar filling toward its end."""
        color = T.crit if action != '一時停止' else T.pause
        pg.draw.rect(self.s, T.bg, (0, _BAND_Y, 640, 480 - _BAND_Y))  # Under the page dots.
        pg.draw.rect(self.s, T.card, _HOLD, border_radius=8)
        pg.draw.rect(self.s, color, _HOLD, 2, 8)
        if action != '記録開始':
            mark = CHORD_HOLD_S / END_HOLD_S
            ready = fraction >= mark
            words = self.text(_HOLD.left + 12, _HOLD.centery, f'離すと{action}' if ready else f'1 秒で{action}', 'jp',
                              color if ready else T.muted)
            more = self.text(_HOLD.right - 12, _HOLD.centery, '押し続けると終了', 'jp', T.warn if ready else T.muted, 'right')
            bar = pg.Rect(words.right + 14, _HOLD.centery - 7, more.left - words.right - 28, 14)
            pg.draw.rect(self.s, T.track, bar)
            pg.draw.rect(self.s, T.warn if ready else color, (*bar.topleft, round(bar.w * fraction), bar.h))
            x = bar.x + round(bar.w * mark)
            pg.draw.rect(self.s, color, (bar.x, bar.y, min(x - bar.x, round(bar.w * fraction)), bar.h))
            self.line(x, bar.y - 4, x, bar.bottom + 3, T.text, 2)
            return
        center = _HOLD.left + 30, _HOLD.centery
        pg.draw.circle(self.s, T.track, center, 12, 4)
        arc_band(self.s, *center, 12, 4, -90, -90 + 360 * fraction, color)
        self.text(_HOLD.left + 56, _HOLD.centery, action, 'jp', T.text)

    def _quit(self, ui):
        """START: the question over the current screen, below its header and status bar."""
        pg.draw.rect(self.s, T.bg, (0, 45, 640, 435))
        self.text(320, 196, 'KISEKI を終了しますか？', 'jp', T.text, 'center')
        if ui.open.id is not None or ui.writing:
            self.text(320, 250, ('一時停止中です。終了すると記録も終えて保存します' if ui.open.paused else
                                 '記録中です。終了すると記録を止めて保存します'), 'jp', T.warn, 'center')
        self.text(320, 330, 'A で終了します。B・START でキャンセル。', 'note', T.muted, 'center')
        self.line(0, 433, 639, 433, T.line, 2)
        self.keys([('B', 'キャンセル'), ('A', '終了')])

    def reading(self, key, value):
        """(number, unit) of a graph channel's value, in the units chosen."""
        kind = ALL[key].kind
        if not kind:
            return ('--' if value is None else dm_pids.shown(key, value)[0]), dm_pids.shown(key, 0)[1]
        if kind == 'temp':
            return self.temp(value), self.tu
        if kind == 'pressure':
            return self.pressure(value), self.pu
        if kind == 'speed':
            return self.speed(value), self.su
        if kind == 'rpm':
            return whole(value), 'rpm'
        return (fmt(value, '+.2f'), 'G') if kind == 'g' else (fmt(value, '.1f'), 'V')

    def graph(self, ui):
        """Six readings over time. ↑↓ one of them, ←→ its span, A another reading for it."""
        lanes, now = ui.graph[ui.mode.key], time.monotonic()
        key = (ui.mode.key, ui.graph_lane, ui.graph_pick, *map(tuple, lanes), self.su, self.tu, self.pu)
        if key != self._graph_key or abs(now - self._graph_at) >= _GRAPH_S:
            self._graph_key, self._graph_at = key, now
            if self._graph is None:
                self._graph = pg.Surface(self.s.get_size()).convert()
            screen, self.s = self.s, self._graph
            try:
                self.s.fill(T.bg, _GRAPH)
                if ui.graph_pick is None:
                    for i, (channel, span) in enumerate(lanes):
                        self._lane(ui, i // 3 * _CELL[0], _GRAPH.y + i % 3 * _CELL[1], channel, span, i == ui.graph_lane, now)
                else:
                    self._channels(ui)
            finally:
                self.s = screen
        self.s.blit(self._graph, _GRAPH, _GRAPH)

    def _lane(self, ui, x, y, key, span, focus, now):
        channel, plot = ALL[key], _PLOT.move(x, y)
        name, face = channel.label, 'jp'
        if self.f.jp.size(name)[0] > _NAME_W:
            face = 'note'
        width = getattr(self.f, face).size(name)[0]
        if focus:
            self.slab(x + 2, y + 1, width + 20, 22, self.color, 8)
        self.text(x + 12, y + 12, name, face, T.bg if focus else self.color)
        self.text(x + 12, y + 33, _SPAN[span], 'note', T.muted)
        # The value beside the name, or smaller below a long one.
        value, unit = self.reading(key, self._now(ui, key, now))
        middle, face, drop = (y + 12, 'small', 4) if width <= _NAME_W else (y + 33, 'label', 0)
        right = plot.right
        if unit:
            right = self.text(right, middle + drop, unit, 'label' if unit.isascii() or unit[0] == '°' else 'note',
                              T.muted, 'right').left - 5
        self.text(right, middle, value, face, align='right', cached=False)
        pg.draw.rect(self.s, T.card, plot)
        extent = ui.traces.extent(key, span, now)
        if extent is None:
            absent = ui.traces.absent(key)
            self.text(plot.centerx, plot.centery - 12 * absent, 'データなし', 'note', T.muted, 'center')
            if absent:
                self.text(plot.centerx, plot.centery + 12, 'この車は返しません', 'note', T.muted, 'center')
            return
        box = self.text(x + 58, y + 33, f'MAX  {self.reading(key, extent[1])[0]}', 'micro', T.muted, cached=False)
        self.text(max(x + 146, box.right + 6), y + 33, f'MIN  {self.reading(key, extent[0])[0]}', 'micro', T.muted, cached=False)
        # What the line is read against: the warning's threshold, the red line, or nothing pulling.
        mark, color = {'coolant_c': (ui.warn['coolant'], T.warn), 'oil_c': (ui.warn['oil'], T.warn),
                       'rpm': (ui.setup.redline_rpm, T.crit), 'lon_g': (0, T.dim), 'lat_g': (0, T.dim),
                       'boost_bar': (0, T.dim)}.get(key, (None, None))
        step = channel.step or 10 ** math.floor(math.log10(max(extent[1] - extent[0], 1)))
        low = math.floor(extent[0] / step) * step
        least = (channel.low, channel.high) if channel.step else (low, low + step)
        low = min(least[0], low)
        high = max(least[1], math.ceil(extent[1] / step) * step, *(() if mark is None else (mark,)))
        scale = (plot.h - 5) / (high - low)

        def at(v):
            return plot.bottom - 3 - (v - low) * scale

        for i in range(1, 4):
            quarter = plot.x + i * plot.w // 4
            self.line(quarter, plot.top, quarter, plot.bottom - 1, T.track)
        if mark is not None:
            self.line(plot.x, round(at(mark)), plot.right - 1, round(at(mark)), color)
        for middle, end in ((plot.top + 8, high), (plot.bottom - 7, low)):  # Seven figures reach into the plot.
            end = self.reading(key, end)[0]
            self.text(max(x + 2, plot.x - 4 - self.f.micro.size(end)[0]), middle, end, 'micro', T.dim)
        for run in ui.traces.runs(key, span, now):
            points = [(plot.x + 2*column, at(v)) for column, v in run]
            if len(points) > 1:
                pg.draw.lines(self.s, self.color, False, points, 2)
            else:
                pg.draw.rect(self.s, self.color, (min(points[0][0], plot.right - 3), round(points[0][1]) - 1, 3, 3))

    def _channels(self, ui):
        """The readings to choose from for one line, with what each reads now."""
        choices, now = ui.graph_choices, time.monotonic()
        pick = min(ui.graph_pick, len(choices) - 1)
        self.text(20, 112, f'{ui.graph_lane + 1} 番目の項目', 'jp', self.color)
        first = self._scroll(len(choices), pick - LIST_ROWS // 2, _GRAPH.y + 4, 333)
        for i, key in enumerate(choices[first:first + LIST_ROWS], first):
            y, focus = _GRAPH.y + 4 + (i - first) * 37, i == pick
            ink = T.bg if focus else T.text
            self.slab(200, y, 420, 33, self.color if focus else T.card, 8)
            value, unit = self.reading(key, self._now(ui, key, now))
            box = self.text(600, y + 17, f'{value} {unit}'.rstrip(), 'label' if unit.isascii() else 'note',
                            ink if focus else T.muted, 'right', cached=False)
            label, face = ALL[key].label, 'jp'
            if 222 + self.f.jp.size(label)[0] > box.left - 8:
                face = 'note'
            self.text(222, y + 17, label, face, ink)

    def _now(self, ui, key, now):
        """A graph channel's reading now."""
        if key in EXTRAS:
            return ui.traces.latest(key, now)
        return self.raw.rpm if key == 'rpm' else getattr(self.tm, key)

    def _scroll(self, count, first, top, height):
        """The first row to show of `count`, LIST_ROWS at a time, with a bar at the right edge where there are more."""
        first = max(0, min(first, count - LIST_ROWS))
        if count > LIST_ROWS:
            unit = height / count
            self.line(631, top, 631, top + height, T.line, 3)
            self.line(631, top + round(first * unit), 631, top + round((first + LIST_ROWS) * unit), self.color, 3)
        return first

    def temp(self, value):
        return fmt(conv_temp(value, self.tu), '.0f')

    def speed(self, value):
        return fmt(conv_speed(value, self.su), '.0f')

    def pressure(self, value):
        return fmt(conv_pressure(value, self.pu), PRESSURE_FMT[self.pu], True)

    def shift_light(self, ui):
        """For now, even over peaks. It agrees with the live number: 5999.5 reads 6000 and lights up."""
        return self.raw.rpm is not None and nearest(self.raw.rpm) >= ui.setup.shift_rpm

    def dash(self, ui):
        t, peak = self.tm, ui.show_max
        rpm = t.peak_rpm if peak else t.rpm
        self.face.dashboard(
            self.color, rpm=rpm, threshold=ui.setup.shift_rpm,
            shift=self.shift_light(ui),
            tach=t.peak_rpm if peak else self.gauge.rpm,
            gear=t.gear or None, speed=conv_speed(t.peak_speed if peak else t.speed, self.su),
            coolant=conv_temp(t.peak_coolant_c if peak else t.coolant_c, self.tu),
            oil=conv_temp(t.peak_oil_c if peak else t.oil_c, self.tu),
            coolant_color=T.crit if 'coolant' in ui.hot else T.text,
            oil_color=T.crit if 'oil' in ui.hot else T.text, with_oil=not ui.no_oil,
            volts=t.voltage_v, speed_unit=self.su, temp_unit=self.tu,
            # Near a camera's limit or over it: the live speed in red (a peak stays as it is).
            speed_color=T.crit if self.speeding and not peak else T.text,
        )
        self.line(20, 392, 620, 392)
        if peak:
            status, ink = '最大値を表示中   /   10 秒で現在値に戻ります', T.warn
        elif t.speed_source:
            status, ink = f'SPEED    /    {t.speed_source}', T.muted
        else:
            status, ink = '速度受信待ち', T.muted
        self.text(21, 412, status, 'note', ink)
        log = ui.hub.log
        slot = ui.storage_choices[ui.storage_index].split()[0]
        ink = T.pause if ui.open.paused else T.crit if log.error or log.folder is None else T.warn if not log.enabled else T.muted
        self.text(619, 412, f'{slot}   /   {ui.storage_status}', 'note', ink, 'right')

    def side(self, x, y, title, value, unit='', ink=T.text, width=207, cached=True):
        self.line(x, y, x+width, y)
        self.text(x, y+18, title, 'micro', T.muted)
        self.number(x, y+53, value, unit, 'value', ink, cached)

    def boost(self, ui):
        t = self.tm
        v = t.peak_boost if ui.show_max else t.boost_bar
        cx, cy = 198, 274
        if self.dial is None or self.dial[0] != self.pu:
            screen = self.s
            self.s = pg.Surface((390, 348)).convert()
            self.s.fill(T.bg)
            arc_band(self.s, cx, 185, 169, 5, 135, 405, T.line, False)
            for i in range(51):
                angle = 135 + i*5.4
                color = T.crit if i >= 46 else (T.muted if i % 10 else T.text)
                thick_line(self.s, polar(cx,185,151,angle), polar(cx,185,132 if i%10 == 0 else 142,angle), 2 if i%10 == 0 else 1, color)
                if not i % 10:
                    label = fmt(conv_pressure(i/20-1, self.pu), '.1f' if self.pu == 'bar' else '.0f')
                    self.text(*polar(cx,185,114,angle), label, 'label', color, 'center')
            self.dial = self.pu, self.s
            self.s = screen
        self.s.blit(self.dial[1], (0, 89))
        needle = t.peak_boost if ui.show_max else self.gauge.boost_bar
        if needle is not None:
            angle = 243 + max(-1, min(1.5, needle))*108
            ink = T.cold if needle < 0 else T.accent
            arc_band(self.s, cx, cy, 173, 12, min(243, angle), max(243, angle), ink, False)
            aa_polygon(self.s, [polar(cx,cy,133,angle),polar(cx,cy,167,angle-2),polar(cx,cy,167,angle+2)], T.text)
        self.text(cx, 229, 'PEAK' if ui.show_max else 'EST.' if t.baro_estimated else 'TURBO', 'label', T.accent, 'center')
        self.text(cx, 279, self.pressure(v), 'medium', T.text, 'center')
        self.text(cx, 323, self.pu, 'label', T.muted, 'center')
        self.text(cx, 390, 'MAX   '+self.pressure(t.peak_boost)+' '+self.pu, 'small', T.accent, 'center')
        self.side(409, 100, 'MANIFOLD', fmt(t.map_kpa, '.0f'), 'kPa')
        self.side(409, 182, 'BARO  /  EST.' if t.baro_estimated else 'BARO', fmt(t.baro_kpa, '.1f'), 'kPa')
        self.side(409, 264, 'INTAKE', self.temp(t.intake_c), self.tu)
        self.side(409, 346, 'THROTTLE', fmt(t.throttle_pct, '.0f'), '%', T.accent)
        self.bar(409, 424, 207, 4, (self.gauge.throttle_pct or 0)/100, T.accent)

    def shift(self, ui):
        t, s = self.tm, ui.setup
        rpm = t.peak_rpm if ui.show_max else t.rpm
        up = self.shift_light(ui)
        self.face.revs(t.peak_rpm if ui.show_max else self.gauge.rpm, s.shift_rpm, up, 180, 57, self.color)
        self.face.text('MAX RPM' if ui.show_max else 'ENGINE SPEED', 25, 212, 24)
        self.face.number(whole(rpm), 213, 292, 118, T.crit if up else T.text, 386)
        self.face.slash(411, 212, 2, 142, 16, T.line)
        self.face.text('GEAR  /  EST.', 527, 212, 24, self.color, 'centerx')
        self.face.number(t.gear or None, 527, 292, 118, T.crit if up else self.color, 165)
        self.line(17, 375, 623, 375)
        self.text(20, 404, f'SHIFT   {s.shift_rpm}', 'label', T.accent)
        self.text(203, 404, f'RED   {s.redline_rpm}', 'label', T.crit)
        if 0 < t.gear < len(s.ratios):
            after = s.shift_rpm * s.ratios[t.gear] / s.ratios[t.gear-1]
            self.text(620, 404, f'{t.gear+1}    /    {after:.0f} rpm', 'label', T.muted, 'right')
            self.text(437, 403, Icon.SHIFT, 'symbol', T.accent)

    def gear(self, ui):
        t, est = self.tm, ui.estimator
        gear = t.gear or None
        self.face.number(gear, 161, 205, 187, self.color, 275)
        self.text(161, 333, f'{VEHICLE.model}   /   {VEHICLE.transmission}', 'label', T.muted, 'center')
        count = len(ui.setup.ratios)
        width = 294 // count
        for i in range(count):
            selected = i+1 == gear
            self.slab(16+i*width, 365, width+7, 53, self.color if selected else T.track)
            self.text(16+i*width+(width+7)//2, 391, i+1, 'small', T.bg if selected else T.muted, 'center')
        self.side(338, 102, 'GEAR RATIO', fmt(est.ratio, '.3f'), width=282)
        self.side(338, 184, f'ERROR    /    ±{ui.setup.tolerance:.0%}', fmt(est.error, '+.1%'), width=282)
        self.side(338, 266, 'SPEED    /    '+(t.speed_source or '--'), self.speed(t.speed), self.su,
                  T.crit if self.speeding else T.text, 282)
        self.side(338, 348, 'ENGINE', whole(t.rpm), 'rpm', width=282, cached=False)

    def gnss(self, ui):
        # RaceBox reports only the total used in the solution, not per constellation (QZSS etc.).
        # For lap timing, the receiver's own accuracy estimates matter more than the count.
        t = self.tm
        verdict, ink = _lap_quality(self.raw)
        cx = 160
        self.text(cx, 125, t.fix+' FIX' if t.gnss_fix else 'NO FIX', 'label', T.ok if t.gnss_fix else T.warn, 'center')
        self.face.number(t.sats, cx, 205, 96, T.text, 260)
        self.text(cx, 268, 'SATELLITES USED', 'micro', T.muted, 'center')
        self.slab(20, 300, 280, 50, ink)
        self.text(cx, 325, verdict, 'jp', T.bg, 'center')
        self.text(cx, 380, '良好：水平 1.0 m 以下・20 Hz 以上', 'note', T.muted, 'center')
        self.text(cx, 410, '可：水平 2.5 m 以下', 'note', T.muted, 'center')
        for i, (label, v, unit) in enumerate([
            ('H. ACCURACY', fmt(t.hacc_m, '.1f'), 'm'), ('SPEED ACC.', fmt(t.sacc_kmh, '.1f'), 'km/h'),
            ('PDOP', fmt(t.pdop, '.1f'), ''), ('UPDATE RATE', fmt(t.rate_hz, '.0f'), 'Hz'),
            ('GNSS SPEED', self.speed(t.speed_gnss if t.gnss_fix else None), self.su),
            ('ALTITUDE', fmt(t.altitude_m if t.gnss_fix else None, '.0f'), 'm'),
        ]):
            self.side(328+i%2*155, 120+i//2*102, label, v, unit, width=137)

    def g(self, ui):
        t, cx, cy = self.tm, 185, 262
        level = ui.hub.leveling
        when = '測定中' if ui.hub.capture else ui.zero_when or '保存した値' if level else '停車待ち' if ui.zero_auto else '未設定'
        self.text(620, 66, f'ゼロ点：{"自動" if ui.zero_auto else "手動"}（{when}）', 'note', T.muted, 'right')
        for r in (150, 100, 50):
            aa_circle(self.s, cx, cy, r, T.line)
            aa_circle(self.s, cx, cy, r-1, T.card if r == 150 else T.bg)
        self.line(cx-150, cy, cx+150, cy)
        self.line(cx, cy-150, cx, cy+150)
        for i, label in enumerate(('ACC', 'R', 'BRK', 'L')):
            self.text(*polar(cx, cy, 164, i*90-90), label, 'micro', T.muted, 'center')
        for i in (1, 2, 3):
            self.text(*polar(cx, cy, i*50, -45), f'{i/2:.1f}', 'micro', T.dim, 'center')
        def pos(x, y):
            scale = 150/max(1.5, math.hypot(x, y))
            return cx+x*scale, cy-y*scale
        if t.total_g is not None:
            for i, (x, y) in enumerate(t.g_trail):
                aa_circle(self.s, *pos(x, y), 4, mix(T.track, self.color, (i+1)/len(t.g_trail)))
            point = pos(self.gauge.lat_g, self.gauge.lon_g)
            aa_circle(self.s, *point, 12, T.bg)
            aa_circle(self.s, *point, 9, self.color)
        lateral, longitudinal, total = t.lat_g, t.lon_g, t.total_g
        if ui.show_max and total is not None:
            lateral = max(t.peak_lat_right, -t.peak_lat_left, key=abs)
            longitudinal = max(t.peak_accel, -t.peak_brake, key=abs)
            total = t.peak_total
        for i, (title, val, sub) in enumerate([
            ('LATERAL', lateral, f'L  {t.peak_lat_left:.2f}     R  {t.peak_lat_right:.2f}'),
            ('LONGITUDINAL', longitudinal, f'ACC  {t.peak_accel:.2f}    BRK  {t.peak_brake:.2f}'),
            ('TOTAL', total, f'MAX  {t.peak_total:.2f}'),
        ]):
            self.side(384, 103+i*110, ('MAX  ' if ui.show_max else '')+title, fmt(val, '+.2f' if i<2 else '.2f'), 'G', self.color, 236)
            self.text(385, 191+i*110, sub if val is not None else '--', 'micro', T.muted)

    @staticmethod
    def _map_art(xy, rect, closed, gates=(), corridor_m=0):
        # Supersample only the stationary geometry. Live positions are native pixels.
        surface = pg.Surface((rect.w*2, rect.h*2)).convert()
        surface.fill(T.card)
        for x in range(0, rect.w*2, 48):
            pg.draw.line(surface, T.track, (x, 0), (x, rect.h*2))
        for y in range(0, rect.h*2, 48):
            pg.draw.line(surface, T.track, (0, y), (rect.w*2, y))
        xs, ys = zip(*xy)
        left, right, low, high = min(xs), max(xs), min(ys), max(ys)
        margin = 45 if closed else 24
        scale = min((rect.w-margin)/max(1, right-left), (rect.h-margin)/max(1, high-low))
        if corridor_m:
            # The car is a real fix, not snapped to the line. Reserve its full
            # accepted lateral movement plus 12 pixels for the marker outline.
            scale = min(scale, (rect.w-24)/(right-left+2*corridor_m),
                        (rect.h-24)/(high-low+2*corridor_m))
        ox = rect.w/2 - (right+left)*scale/2
        oy = rect.h/2 + (high+low)*scale/2
        points = [(2*(ox+x*scale), 2*(oy-y*scale)) for x, y in xy]
        # A wide circuit stroke would merge adjacent hairpins on long passes.
        thick_polyline(surface, points, 21 if closed else 9, T.bg, closed)
        thick_polyline(surface, points, 10 if closed else 4, T.muted, closed)
        for i, (x, y) in enumerate(gates):
            point = (2*(ox+x*scale), 2*(oy-y*scale))
            aa_circle(surface, *point, 12, T.bg)
            aa_circle(surface, *point, 8, T.accent if i else T.text)
        return pg.transform.smoothscale(surface, rect.size), ox, oy, scale

    def track(self, route, rect, progress=None):
        key = route.id, rect.size
        if key not in self.maps:
            gates = (0, *route.sectors_m) if route.closed else (0, route.length_m)[:len(route.endpoints)]
            self.maps[key] = self._map_art(route.xy, rect, route.closed, map(route.point_at, gates))
        image, ox, oy, scale = self.maps[key]
        self.s.blit(image, rect)
        if progress is not None:
            x, y = route.point_at(progress)
            point = rect.x+ox+x*scale, rect.y+oy-y*scale
            aa_circle(self.s, *point, 12 if route.closed else 8, T.text)
            aa_circle(self.s, *point, 9 if route.closed else 6, self.color)

    def _ghost_marker(self, x, y, reference):
        if reference:
            for r, color in ((19, T.bg), (17, T.cold), (10, T.bg)):
                aa_polygon(self.s, ((x-r, y), (x, y-r), (x+r, y), (x, y+r)), color)
        else:
            aa_circle(self.s, x, y, 11, T.bg)
            aa_circle(self.s, x, y, 8, T.accent)

    def ghost(self, ui):
        g = ui.ghost
        if not g.loaded:
            self.text(20, 66, 'ゴースト比較', 'jp')
            self.line(20, 86, 620, 86)
            self.slab(20, 115, 160, 32, T.accent)
            self.face.text('CIRCUIT ONLY', 105, 131, 23, T.bg, 'centerx')
            self.text(20, 186, g.status, 'jp', T.warn)
            self.line(20, 221, 620, 221)
            self.text(20, 263, 'KISEKI Web から取り込んでください', 'jp')
            self.text(20, 317, '承認済みの閉鎖コース・ヒートでのみ使用できます', 'note', T.muted)
            self.text(20, 376, '公道では使用できません', 'note', T.warn)
            return

        self._private(g.name, 66, width=442)
        self.text(619, 66, f'REV  {g.revision}', 'label', T.muted, 'right')
        self.line(20, 86, 620, 86)
        rect = pg.Rect(320, 96, 300, 254)
        if self._ghost_map is None:
            xy = g.course.xy
            art = self._map_art(xy, rect, True, (xy[0],), corridor_m=15)
            start = time.strftime('%m/%d %H:%M:%S', time.localtime(g.valid_from))
            end = time.strftime('%m/%d %H:%M:%S %Z', time.localtime(g.expires_at))
            self._ghost_map = g.course, art, f'{start}  -  {end}'
        image, ox, oy, scale = self._ghost_map[1]
        self.s.blit(image, rect)
        receiving = self.tm.racebox_connected and self.tm.gnss_fix
        live = g.active and receiving and g.elapsed is not None
        if live:
            for point, reference in ((g.reference, True), (g.current, False)):
                if point is not None:
                    x, y = point
                    self._ghost_marker(rect.x+ox+x*scale, rect.y+oy-y*scale, reference)

        if g.confirming:
            self.text(19, 129, '閉鎖コース内で', 'jp', T.accent)
            self.text(19, 166, '使用しますか？', 'jp', T.accent)
            self.text(19, 222, 'コース名とヒートを確認し、', 'note')
            self.text(19, 251, 'このヒートなら A で開始', 'note')
            self.text(19, 315, '公道での使用は禁止です', 'note', T.warn)
        else:
            delta = round(g.delta, 2) if live and g.delta is not None else None
            if not delta:
                ink, note = T.text, '自車 − 基準'
            elif delta > 0:
                ink, note = T.crit, '基準より後に通過'
            else:
                ink, note = T.accent, '基準より先に通過'
            self.text(20, 110, '同地点の時間差  /  s', 'note', T.muted)
            self.face.number('0.00' if delta == 0 else fmt(delta, '+.2f'), 161, 174, 68, ink, 279)
            self.text(161, 233, note, 'note', ink, 'center')
            self.line(20, 256, 300, 256)
            self.text(20, 279, '経過時間', 'note', T.muted)
            self.face.number(fmt_laptime(g.elapsed if live else None), 161, 323, 39, T.text if live else T.muted, 270)
        self._ghost_marker(339, 374, False)
        self.text(357, 374, '自車', 'note', T.accent)
        self._ghost_marker(438, 374, True)
        finished = live and g.elapsed * 1000 >= g.duration_ms
        self.text(460, 374, '基準はゴール済み' if finished else '同時刻の基準位置', 'note', T.cold)
        status = 'GPS 更新待ち' if g.active and not receiving else g.status
        self.text(20, 374, status, 'note', T.accent if live else T.warn)
        self.line(20, 395, 620, 395)
        self.text(20, 414, 'ヒート', 'note', T.muted)
        self._private(self._ghost_map[2], 414, x=90, width=397, face='label')
        self.face.text('CIRCUIT ONLY', 620, 414, 20, T.warn, 'right')

    def lap(self, ui):
        t = ui.timer
        fix = self.tm.lap_fix
        current = t.elapsed if fix else None
        progress = ui.progress['circuit'] if fix else None
        if not fix:
            state = 'GPS 精度不足' if self.tm.gnss_fix else 'GPS 受信待ち'
        elif not t.valid:
            state = '無効・次の通過待ち'
        elif current is None:
            state = 'スタートライン待ち'
        else:
            state = '計測中'
        self.face.slash(18, 52, 116, 32, 7, self.color)
        self.face.text(f'LAP  {t.lap_no:02}' if t.lap_no else 'OUT LAP', 79, 69, 25, T.bg, 'centerx')
        self.text(157, 68, state, 'jp', self.color if current is not None else T.warn)
        self._course_name(t.course, 620, 68, 255, 'note', T.muted, 'right')
        # Read at arm's length: past the line the lap just done and its gap, else DELTA. The time under way is the small one.
        delta = t.gap if ui.lap_done else t.delta() if current is not None else None
        ink = T.muted if delta is None else T.ok if delta <= 0 else T.crit
        self.face.text('DELTA  /  BEST', 20, 215, 22)
        if ui.lap_done:
            self.face.number(fmt_laptime(t.last.time), 207, 137, 87, T.text, 374)
            self.face.number(fmt(delta, '+.2f'), 271, 237, 56, ink, 246)
        else:
            self.face.number(fmt(delta, '+.2f'), 207, 137, 87, ink, 374)
            self.face.text('LAP TIME', 20, 244, 22)
            self.face.number(fmt_laptime(current), 300, 243, 36, T.text if current is not None else T.muted, 182)
        pg.draw.rect(self.s, T.track, (20, 190, 374, 8))
        if delta:
            length = round(min(1, abs(delta)/2)*187)
            pg.draw.rect(self.s, ink, (207 if delta > 0 else 207-length, 190, length, 8))
        self.line(207, 186, 207, 202, T.text, 2)
        for x, name, lap, color in ((20, 'LAST', t.last, T.text), (216, 'BEST', t.best, self.color)):
            self.face.text(name, x, 282, 20, color)
            self.face.text(fmt_laptime(lap.time if lap else None), x, 315, 41, color)
        self.track(t.course, pg.Rect(411, 98, 210, 206), progress)
        if t.course.own:
            self.text(516, 320, '自分のコース・自動区間', 'note', T.muted, 'center')
        elif t.course.start_estimated:
            self.text(516, 320, '推定ライン・自動区間', 'note', T.muted, 'center')
        for i in range(3):
            x = 20+i*204
            label, value = '', None
            live = current is not None and i == t.sector_idx
            if live:
                label, value = 'LIVE', t.now-t.sector_start
            elif current is not None and i < len(t.cur_sectors):
                label, value = 'SPLIT', t.cur_sectors[i]
            elif t.last and t.last.time is not None:
                label, value = 'LAST', t.last.sectors[i]
            self.line(x, 348, x+190, 348, self.color if live else T.line, 3)
            self.face.text(f'S{i+1}   {label}', x, 366, 20, self.color if live else T.muted)
            best = t.best_sector(i) if not live and value is not None else None
            color = T.best if best is not None and value <= best else self.color if live else T.text
            self.face.number(fmt(value, '.2f'), x+90, 402, 36, color, 174)

    def drag(self, ui):
        meter, t = ui.drag, self.tm
        run = meter.run
        if not t.gnss_fix:
            state, ink = 'GPS 受信待ち', T.warn
        elif meter.state == 'run':
            state, ink = '計測中', self.color
        elif meter.state == 'ready':
            state, ink = 'スタート OK  発進で計測開始', T.ok
        else:
            state, ink = '停車して 1 秒待ってください', T.warn
        self.slab(20, 98, 290, 36, ink)
        self.text(165, 116, state, 'note', T.bg, 'center')
        live = meter.state == 'run'
        self.face.number(fmt(run.elapsed_s if run else None, '.2f'), 165, 184, 66,
                         T.text if live else T.muted if run is None else self.color, 270)
        self.text(165, 226, 'ELAPSED  s', 'micro', T.muted, 'center')
        slope = run.slope_m if run else None
        for i, (label, value, unit) in enumerate((
                ('SPEED', self.speed(t.speed_gnss if t.gnss_fix else None), self.su),
                ('DISTANCE', fmt(run.distance_m if run else None, '.0f'), 'm'),
                ('SLOPE', fmt(slope, '+.1f'), 'm'),
                ('H. ACCURACY', fmt(t.hacc_m, '.1f'), 'm'))):
            self.side(20 + i % 2 * 150, 240 + i // 2 * 82, label, value, unit, width=130)
        degraded = set().union(*(m.reasons for m in run.marks.values())) if run else set()
        if degraded:
            reasons = '・'.join(REASONS[r] for r in sorted(degraded))
            self.text(20, 418, f'黄色は参考値：{reasons}', 'note', T.warn)
        elif slope is not None and abs(slope) >= 2:
            self.text(20, 418, '高低差が大きいコースです', 'note', T.warn)

        self.text(330, 104, 'ITEM', 'micro', T.muted)
        for x, title in ((455, 'TIME'), (545, 'TRAP'), (620, 'BEST')):
            self.text(x, 104, title, 'micro', T.muted, 'right')
        self.line(330, 118, 620, 118)
        for i, name in enumerate(ITEMS):
            y = 140 + i * 40
            mark = run.marks.get(name) if run else None
            best = meter.bests.get(name)
            score = meter.score(name, mark) if mark else None
            top = score is not None and best is not None and score <= best and not mark.reference
            self.text(330, y, name, 'label', self.color if top else T.text)
            ink = T.muted if mark is None else T.warn if mark.reference else T.best if top else T.text
            self.text(455, y, fmt(mark.time_s if mark else None, '.2f'), 'small', ink, 'right')
            # Trap speed at a distance mark; stopping distance for braking.
            if mark and mark.distance_m is not None:
                extra = f'{mark.distance_m:.1f} m'
            elif mark and mark.speed_kmh is not None:
                extra = f'{self.speed(mark.speed_kmh)} {self.su}'
            else:
                extra = ''
            self.text(545, y, extra, 'micro', T.muted, 'right')
            unit = ' m' if name == BRAKE else ''
            self.text(620, y, '--' if best is None else f'{best:.{1 if name == BRAKE else 2}f}{unit}',
                      'note', T.best, 'right')
            self.line(330, y + 20, 620, y + 20)

    def distance(self, metres, digits=2):
        """(number, unit) of a distance on the road, with `digits` decimals from 10 km (mi) on."""
        imperial = self.su == 'mph'
        if metres is None:
            return '--', 'mi' if imperial else 'km'
        scaled = metres / (1609.344 if imperial else 1000)
        if scaled < 1:
            return (f'{metres / .3048:.0f}', 'ft') if imperial else (str(metres), 'm')
        return f'{scaled:.{2 if scaled < 10 else digits}f}', 'mi' if imperial else 'km'

    def stats(self, ui):
        """統計: one period's totals in large numbers. All in one colour: none of them is a feat."""
        view = ui.stats.view(ui.utc_now)
        t = view.totals
        self.text(320, 107, view.title, 'jp', T.text, 'center')
        if view.earlier:
            self.text(118, 107, Icon.LEFT, 'symbol', self.color, 'center')
        if view.later:
            self.text(522, 107, Icon.RIGHT, 'symbol', self.color, 'center')
        if not t.runs:
            self.text(320, 244, '集計中' if view.loading else '走行なし', 'jp', T.muted, 'center')
        else:
            distance, unit = self.distance(t.distance_m, 1)
            for i, (label, unit, value) in enumerate((
                    ('距離', unit, distance), ('移動時間', '', _elapsed(t.moving_ms)),
                    ('平均速度', self.su, fmt(conv_speed(t.average_kmh, self.su), '.1f')),
                    ('最高速度', self.su, fmt(conv_speed(t.max_speed_kmh, self.su), '.1f')))):
                x, y = 165 + i % 2 * 310, 140 + i // 2 * 109
                self.text(x, y, f'{label}  /  {unit}' if unit else label, 'jp', T.muted, 'center')
                self.face.number(value, x, y + 48, 62, T.text, 290)
            if t.no_max != t.no_distance:  # Too short for a top speed.
                self.text(475, 337, f'値のない {t.no_max} 件を除く', 'note', T.muted, 'center')
            self.line(320, 132, 320, 344)
            self.line(20, 349, 620, 349)
            self.text(30, 368, f'走行数  {t.runs} 件', 'jp')
            left_out = f'（{t.no_duration} 件を除く）' if t.no_duration else ''
            self.text(610, 368, f'経過時間  {_elapsed(t.duration_ms)}{left_out}', 'jp', T.text, 'right')
            notes = [f'集計中 {t.runs - t.pending} / {t.runs}'] if t.pending else []
            if t.no_distance:
                notes.append(f'値のない {t.no_distance} 件を除く')
            waits = ''
            if t.pending and not ui.stats.collector.allowed:
                waits = '（記録を終えると続けます）' if ui.writing else '（送信が終わると続けます）'
            self.text(20, 392, '・'.join(notes) + waits, 'note', T.warn if t.pending else T.muted)
        self.text(20, 414, 'この本体にある記録だけの集計です' + ('（記録中の走行を含む）' if view.live else ''), 'note', T.muted)

    def activity(self, stats, compact):
        """A single speed source covers only observed intervals, never the gaps."""
        value, unit = self.distance(stats['distance_m'])
        y, height = (142, 34) if compact else (164, 52)
        for i, (label, reading) in enumerate((
                (f'計測距離  /  {unit}', value),
                ('記録時間', _elapsed(stats['duration_ms'])),
                ('移動時間', _elapsed(stats['moving_ms'])))):
            x = 115 + i*205
            if i:
                self.line(x-103, 98, x-103, y+height//2)
            self.text(x, 106 if compact else 111, label, 'note' if compact else 'jp', T.muted, 'center')
            self.face.number(reading, x, y, height, self.color if not i else T.text, 185)

        duration, observed = stats['duration_ms'], stats['observed_ms']
        source = stats['speed_source']
        # Truncate instead of rounding a shortened observation to full coverage.
        percent = f'{observed * 100 // duration}%' if duration else '--'
        if duration and 0 < observed * 100 < duration:
            percent = '<1%'
        y, width = (190, 254) if compact else (239, 600)
        self.text(20, y, '速度記録率', 'note' if compact else 'jp')
        self.text(125 if compact else 150, y, source.upper() if source else '未取得',
                  'label' if source else 'note', self.color if source else T.muted)
        if not compact:
            self.text(252, y, '有効時間', 'note', T.muted)
            self.text(464, y, _elapsed(observed), 'small', T.text, 'right')
        self.text(20+width, y, percent, 'small' if compact else 'value', self.color, 'right')
        self.bar(20, 206 if compact else 266, width, 6 if compact else 10,
                 observed / duration if duration else 0, self.color)

        for i, (label, field) in enumerate((('最高水温', 'coolant_max_c'), ('最高油温', 'oil_max_c'))):
            temp = self.temp(stats[field])
            if compact:
                x = 302+i*166
                self.text(x, 181, label, 'note', T.muted)
                self.text(x+143, 200, f'{temp} {self.tu}', 'small', T.text, 'right')
            else:
                x = 20+i*310
                self.text(x, 317, label, 'jp', T.muted)
                self.text(x, 359, self.tu, 'small')
                self.face.number(temp, x+192, 348, 45, T.text, 166)
        if not compact:
            self.line(320, 303, 320, 379)

    def session_detail(self, h, s):
        closed = 'closed' in s.parts
        if closed:
            self.face.slash(17, 51, 109, 29, 7, self.color)
            self.text(75, 65, '走行記録', 'note', T.bg, 'center')
            self.text(149, 65, s.date, 'small')
            label, ink = _UPLOAD[h.label(s)]
            self.text(620, 65, label, 'note', ink, 'right')  # The size goes below, with the file name.
            self.line(20, 86, 620, 86)
            if h.summary is not None:
                self.activity(h.summary, bool(s.laps))
            else:
                message = '走行データを集計中…' if h.summary_loading else h.summary_error or '集計データなし'
                self.text(320, 150 if s.laps else 237, message, 'jp', T.warn if h.summary_error else T.muted, 'center')
        else:
            self.text(20, 115, s.date, 'small')
            self.text(616, 114, s.formats, 'label', T.muted, 'right')
            self.text(20, 149, s.path.stem, 'label', T.muted)
            label, ink = _UPLOAD[h.label(s)]
            size = self.text(616, 149, s.size_label, 'label', T.muted, 'right')
            self.text(size.left - 24, 149, label, 'note', ink, 'right')
            self.line(18, 173, 620, 173)
            if not s.laps:
                self.text(320, 298, '完了したラップはありません', 'jp', T.muted, 'center')

        if not closed or s.laps:
            top, first, step = (244, 277, 33) if closed else (199, 238, 42)
            if closed:
                self.line(20, 227, 620, 227)
            for x, name in zip((23, 114, 285, 397, 508), ('LAP', 'TIME', 'S1', 'S2', 'S3')):
                self.text(x, top, name, 'micro', T.muted)
            for i, (num, elapsed, *sectors) in enumerate(s.laps[h.offset:h.offset+4]):
                y = first + i*step
                ink = T.best if elapsed is not None and elapsed == s.best else T.text
                self.text(23, y, f'{num:02}', 'label', ink)
                self.text(114, y, fmt_laptime(elapsed), 'small', ink)
                for j, seconds in enumerate(sectors[:3]):
                    fastest = s.fastest and seconds == s.fastest[j]
                    self.text(285+j*112, y, fmt(seconds, '.2f'), 'label', T.best if fastest else T.text)
        if h.message or h.job:
            return
        if closed:
            self.line(20, 395, 620, 395)
            self.text(20, 414, s.size_label if s.laps else f'{s.size_label}   ·   {s.path.stem}', 'micro', T.muted)
            if not s.laps and h.summary and h.summary['observed_ms'] < h.summary['duration_ms']:
                self.text(620, 414, '距離・移動時間は速度取得時のみ', 'note', T.warn, 'right')
        if s.laps:
            best = f'   /   BEST   {fmt_laptime(s.best)}' if s.best is not None else ''
            label, right = 'LAP' if len(s.laps) == 1 else 'LAPS', 620
            if s.theoretical is not None:
                right = self.text(right, 414, fmt_laptime(s.theoretical), 'label', T.best, 'right').left - 8
                right = self.text(right, 414, '理論', 'note', T.best, 'right').left - 18
            self.text(right, 414, f'{len(s.laps)} {label}{best}', 'label', self.color, 'right')

    def _goal(self, lines):
        # goal_lines always contains the selected target and the current reading.
        # The prior block is present only for a confirmed same-vehicle comparison.
        title, hint, reading, *comparison, caution = lines
        self.slab(15, 108, 605, 41, T.accent)
        self._private(title, 128, x=34, width=570, color=T.bg)
        self._private(hint, 174, face='note', color=T.muted)
        self._private(reading, 211)
        self.line(20, 238, 620, 238)
        if comparison:
            previous, before, after, difference = comparison
            self._private(previous, 264, color=T.cold)
            pg.draw.rect(self.s, T.card, (20, 287, 600, 48))
            self.line(320, 294, 320, 328)
            self._private(before, 311, x=34, width=275, center=True, color=T.muted)
            self._private(after, 311, x=334, width=275, center=True)
            self._private(difference, 364, center=True, color=T.cold)
            self._private(caution, 406, face='note', color=T.muted, center=True)
        else:
            self.text(20, 282, '前回との比較はありません', 'jp', T.muted)
            self.text(20, 333, '目標を保存すると、次の走行後に同じ車で振り返れます', 'note')

    def _review(self, h):
        view = h.view
        color = T.warn if view == 'send' else T.accent
        self.face.slash(19, 53, 7, 26, 6, color)
        title, context, _ = _REVIEW[view]
        self.text(43, 66, title, 'jp', color)
        self.face.text(context, 620, 66, 19, T.muted, 'right')
        self.line(20, 89, 620, 89)
        if view == 'goal':
            self._goal(h.lines)
        elif view == 'analyzing':
            self.face.slash(20, 138, 147, 33, 9, T.accent)
            self.face.text('CLAUDE CODE', 98, 155, 22, T.bg, 'centerx')
            self.text(20, 217, '送信した集計を分析しています', 'jp')
            self.text(20, 276, '中止しても送信済みの内容は取り消せません', 'note', T.muted)
        elif view == 'vehicle':
            self.slab(258, 135, 124, 6, color)
            for i, line in enumerate(h.lines):
                self._private(line, 204+i*52, center=True, color=T.text if i == 0 else T.muted)
        else:
            if view == 'send':
                self.text(20, 112, '表示した集計だけを送信', 'note', T.warn)
                self.text(620, 112, 'Anthropic / 利用枠を使用', 'note', T.warn, 'right')
            else:
                self.text(20, 112, 'Claude Code の回答', 'note', T.muted)
                if len(h.lines) > 9:
                    self.text(620, 112, f'{h.offset+1}–{h.offset+9} / {len(h.lines)}', 'label', T.muted, 'right')
            # The browser owns which aggregates were approved. Never substitute
            # live readings, session metadata or a freshly computed summary here.
            for row, index in enumerate(range(h.offset, min(len(h.lines), h.offset+9))):
                y = 150 + row*29
                if row % 2 == 0:
                    pg.draw.rect(self.s, T.card, (17, y-14, 600, 28))
                self._private(h.lines[index], y, x=26, width=580)
            if len(h.lines) > 9:
                self.line(626, 136, 626, 396, T.line, 4)
                unit = 260 / len(h.lines)
                y = 136+round(h.offset*unit)
                self.line(626, y, 626, y+round(9*unit), color, 4)
        if h.message:
            self._private(h.message, 414, face='note', color=T.warn)

    def history(self, ui):
        h = ui.history
        if not h.selected:
            self.text(320, 232, '走行記録はありません', 'jp', T.text, 'center')
            self.text(320, 274, h.message or ui.storage_status, 'note', T.muted, 'center')
            return
        s = h.selected
        if h.view in _REVIEW:
            self._review(h)
            return
        if h.view in ('delete', 'finish'):
            danger = h.view == 'delete'
            color = T.crit if danger else T.cold
            title, body, note = {
                'delete': ('Web に届いていない走行です。本当に削除しますか？' if h.warned else 'この走行を削除しますか？',
                           f'{len(s.parts)} ファイルを本体から削除します', '元に戻すことはできません'),
                'finish': ('ここで記録を終了しますか？', '今の記録を確定します。今日のベストは残ります', '再開するには 設定 → 記録 の「記録」で A を押します'),
            }[h.view]
            self.slab(18, 127, 605, 55, T.card)
            self.text(39, 154, s.date, 'small')
            self.text(600, 154, s.size_label, 'label', color, 'right')
            self.text(25, 226, title, 'jp', color)
            self.text(25, 273, body, 'jp')
            self.text(25, 314, note, 'note', T.muted)
            if danger:
                self.text(25, 352, 'もう一度 Y で削除します。X・B で中止。' if h.warned else 'Y で削除します。X・B で中止。', 'note', T.warn)
            self.text(25, 390, s.path.stem, 'label', T.muted)
            return
        if h.view == 'list':
            self.text(20, 111, f'{h.index+1:02}  /  {len(h.entries):02}', 'micro', T.muted)
            self.text(449, 111, 'BEST LAP', 'micro', T.muted, 'right')
            self.text(610, 111, 'SIZE  /  WEB', 'micro', T.muted, 'right')
            first = max(0, h.index-3)
            for i, row in enumerate(h.entries[first:first+4]):
                y = 160 + i*68
                selected = row is s
                active = row.path == ui.hub.log.path
                ink, dim = (T.bg, T.bg) if selected else (T.text, T.muted)
                self.slab(13, y-30, 613, 61, self.color if selected else T.card)
                self.text(40, y-11, row.date, 'small', ink)
                right = self.text(40, y+15, row.formats, 'micro', dim).right
                if row.recovered:  # Closed on a later start after a crash, quit or sleep.
                    self.text(right + 14, y+15, '復元した走行', 'note', ink if selected else T.warn)
                self.text(449, y, fmt_laptime(row.best), 'small', ink, 'right')
                if active:
                    state = ui.record_state
                    self.text(606, y, _RECORDING[state], 'note',
                              ink if selected else T.pause if state == 'paused' else
                              T.crit if _INDICATOR[state] in ('rec', 'fault') else T.warn, 'right')
                else:
                    label, color = _UPLOAD[h.label(row)]
                    self.text(606, y-11, row.size_label, 'label', ink, 'right')
                    self.text(606, y+15, label, 'note', ink if selected else color, 'right')
        else:
            self.session_detail(h, s)
        status = h.message or ('Claude Code で分析中…' if h.job else '')
        if status:
            self.text(20, 414, status, 'note', T.warn if h.message else T.muted)
        elif h.view == 'list':
            status, trouble = ui.auto.status
            if status:
                self.text(20, 414, status, 'note', T.warn if trouble else T.cold)
            else:
                self.text(20, 414, SYNC_OFF, 'note', T.muted)

    def course(self, ui):
        kind = ui.mode.key
        routes = ui.routes(kind)
        selected = ui.course_cursor[kind]
        course = routes[selected]
        visible = min(5, len(routes))
        start = min(max(0, selected - visible//2), len(routes) - visible)
        for i in range(start, start + visible):
            route = routes[i]
            y = 99 + (i-start)*60
            focus = i == selected
            ink, dim = (T.bg, T.bg) if focus else (T.text, T.muted)
            self.slab(13, y, 343, 55, self.color if focus else T.card)
            self._course_name(route, 32, y+16, 300, 'jp', ink)
            self.text(32, y+39, f'{route.length_m/1000:.3f} km', 'label', dim)
            if route.own or route.prefecture:
                self.text(125, y+39, '自分のコース' if route.own else route.prefecture, 'note', dim)
            if route is ui.here and route.closed:
                self.text(235, y+39, '現在地', 'note', dim)
            if route is ui.course[kind]:
                self.text(302, y+39, Icon.CHECK, 'symbol', ink)
        self.text(20, 414, f'{selected+1:02} / {len(routes):02}', 'label', self.color)
        if course.own:
            self.text(346, 413, '自分の走行から作った線', 'note', T.muted, 'right')
        else:
            self.text(346, 413, '© OpenStreetMap contributors', 'micro', T.muted, 'right')
        if visible < len(routes):
            unit = 295 / len(routes)
            top = 99 + round(start*unit)
            self.line(360, 99, 360, 394, T.line, 3)
            self.line(360, top, 360, top+round(visible*unit), self.color, 3)
        preview = pg.Rect(374, 99, 248, 216 if course.closed else 192)
        if not course.closed and course.restriction:
            self.slab(374, 99, 248, 29, T.warn)
            self.text(498, 113, course.restriction, 'note', T.bg, 'center')
            preview.y += 32
            preview.h -= 32
        self.track(course, preview, ui.progress[kind] if ui.course[kind] is course and self.tm.gnss_fix else None)
        if not course.closed:
            self.text(374, 313, course.road, 'jp', self.color)
            for i, label in enumerate(course.endpoints):
                y = 345 + i*29
                aa_circle(self.s, 382, y, 5, T.accent if i else T.text)
                self.text(397, y, label, 'note')
            self.text(374, 409, '公道・現在地のみ／計測なし', 'note', T.warn)
        else:
            self.text(374, 342, '個人計測・非公式', 'jp', self.color)
            aa_circle(self.s, 382, 375, 5, T.text)
            aa_circle(self.s, 382, 409, 5, T.accent)
            start_label = 'スタートライン（推定）' if course.start_estimated else 'スタートライン'
            split_label = '自動セクター（3等分）' if course.sectors_estimated else 'セクター'
            way = {'cw': '  /  右回り', 'ccw': '  /  左回り'}.get(course.direction, '')
            self.text(397, 375, start_label + way, 'note')
            self.text(397, 409, split_label, 'note')

    def settings(self, ui):
        """One list per group: ↑↓ items, ←→ values, A the item's action, X its release."""
        group = ui.panel.key
        if ui.confirm:
            return self._confirm(ui)
        if group == 'devices' and ui.hub.found:
            return self._found(ui)
        if group == 'devices' and ui.car_list is not None:
            return self._car(ui)
        items, selected = ui.settings_items(), ui.row[group]
        if group == 'vehicle':
            first = max(0, min(selected - 3, len(items) - 7))
            self._items(items[first:first + 7], selected - first, 96, 368, 47)
            if len(items) > 7:
                unit = 322 / len(items)
                self.line(386, 96, 386, 418, T.line, 3)
                self.line(386, 96 + round(first * unit), 386, 96 + round((first + 7) * unit), self.color, 3)
            self._vehicle(ui, items[selected].key)
        elif group == 'info':
            for i, item in enumerate(items):
                focus = i == selected
                self.slab(13 + i * 205, 96, 198, 38, self.color if focus else T.card, 8)
                self.text(112 + i * 205, 115, item.label, 'jp', T.bg if focus else T.text, 'center')
                if item.key == KEY and ui.updater.work.offer and not focus:
                    aa_circle(self.s, 203 + i * 205, 104, 4, self.color)
            {'guide': self._guide, 'version': self._version, KEY: ui.updater.draw}[items[selected].key](
                self if items[selected].key == KEY else ui)
        elif group == 'record':
            self._items(items, selected, 96, 610, 46)
            self._record(ui, items[selected].key)
        else:
            self._items(items, selected, 96, 610, 42)
            self._devices(ui)

    def _items(self, items, selected, top, width, step):
        for i, item in enumerate(items):
            y = top + i * step
            focus = i == selected
            ink = T.bg if focus else T.text
            self.slab(13, y, width, step - 6, self.color if focus else T.card, 8)
            middle = y + (step - 6) // 2
            arrows = item.change and focus
            box = self.text(width - (32 if arrows else 10), middle + 1, item.value, ('small' if item.value.isascii() else 'jp') if item.change else 'note',
                            ink if focus or item.change else T.muted, 'right')
            if arrows:
                self.text(width - 18, middle, Icon.RIGHT, 'symbol', ink)
                box = self.text(box.left - 22, middle, Icon.LEFT, 'symbol', ink)
            # A label longer than its room (オービス接近時の画面点滅 beside ‹ オン ›) is narrowed, not overlapped.
            label = self.textures.get(self.f.jp, item.label, ink)
            if label.get_width() > box.left - 45:
                label = pg.transform.smoothscale(label, (box.left - 45, label.get_height()))
            self.s.blit(label, label.get_rect(left=33, centery=middle + self.f.offsets['jp']))

    def _confirm(self, ui):
        title, body, note = _CONFIRM[ui.confirm]
        self.slab(18, 120, 605, 60, T.card)
        self.text(40, 150, ui.panel.label, 'jp', self.color)
        self.text(25, 226, title, 'jp', T.crit)
        self.text(25, 273, body, 'jp')
        self.text(25, 314, note, 'note', T.muted)
        self.text(25, 390, 'Y で解除します。X・B で中止。', 'note', T.warn)

    def _record(self, ui, key):
        """Two lines under the rows on what the selected one means."""
        log = ui.hub.log
        if key.startswith('rate_'):
            mode = key.removeprefix('rate_')
            hz = ui.record_hz[mode]
            first = f'1 時間で約 {_RECORD_MB[hz]} MB（GPS・G）。OBD はいつも全部を記録', self.color
            if mode == 'circuit' and hz < 10:  # Comparing laps by distance wants 10 Hz or more.
                second = '記録したラップの分析は精度が下がります（ラップ計測は変わりません）', T.warn
            else:
                second = '画面とラップ・ドラッグ計測はいつも受信した全部。記録中もすぐ反映', T.muted
        else:
            if ui.settings_item.a == 'もう一度 A で記録を終了':
                first = 'もう一度 A で記録を終了（0.5〜3 秒の間）', T.crit
            elif key == 'storage' and ui.storage_cursor != ui.storage_index:
                first = '記録先は A で適用するまで変わりません', T.warn
            elif ui.open.paused:
                first = '一時停止中です。「記録」で A を押すと再開します', T.pause
            elif log.error:
                first = '記録エラー・空き容量と書き込み権限を確認', T.crit
            elif log.folder is None:
                first = '保存先がありません。SD カードを確認してください', T.crit
            elif ui.card_bad:
                first = 'カードに記録できません。SD カードを確認してください', T.crit
            elif not log.enabled:
                first = '記録していません。「記録」で A を押すと開始します', T.text
            else:
                first = 'RaceBox または OBD の受信中に記録します', T.text
            second = (('変えると、新しいファイルで記録を続けます' if log.enabled else '選ぶだけでは記録を始めません') if key == 'storage'
                      else '記録した走行は、メニューの「走行履歴」で確認'), T.muted
        self.text(22, 389, first[0], 'jp', first[1])
        self.text(22, 419, second[0], 'note', second[1])

    def _found(self, ui):
        hub = ui.hub
        names = {'obd': 'OBDLink MX+', 'racebox': 'RaceBox Micro'}
        self.text(22, 119, 'アドレスを確認して登録', 'jp', self.color)
        first = max(0, hub.selection-3)
        for i, (kind, addr) in enumerate(hub.found[first:first+4]):
            selected = i+first == hub.selection
            y = 148+i*55
            self.slab(15, y, 608, 47, self.color if selected else T.card)
            ink = T.bg if selected else T.text
            self.text(35, y+23, names[kind], 'label', ink)
            self.text(600, y+23, addr, 'label', ink, 'right')
        hint = ('MX+ のボタンを短押し → 青色 LED が高速点滅したら A'
                if hub.found[hub.selection][0] == 'obd' else 'RaceBox をほかのアプリから切断して A')
        self.text(22, 402, hub.message or hint, 'note', T.crit if hub.message and not hub.busy else T.muted)

    def _car(self, ui):
        """Everything the car gives over OBD, with what it is now."""
        rows = ui.car_rows
        first = self._scroll(len(rows), ui.car_list, 98, 324)
        group = None
        for i, (kind, label, value, unit) in enumerate(rows[first:first + LIST_ROWS]):
            y = 98 + 36 * i
            if kind != group:
                group = kind
                self.text(16, y + 16, kind, 'note', self.color)
            self.text(122, y + 16, label, 'note')
            text = f'{value} {unit}'.rstrip()
            self.text(620, y + 16, text, 'label' if text.isascii() else 'note',
                      T.text if self.tm.obd_connected else T.muted, 'right', cached=False)
            self.line(16, y + 34, 620, y + 34)

    def _devices(self, ui):
        hub = ui.hub
        names = {'obd': 'OBDLink MX+', 'racebox': 'RaceBox Micro'}
        for y, (kind, name) in zip((236, 284), names.items()):
            self.text(30, y, Icon.OBD if kind == 'obd' else Icon.GNSS, 'symbol', self.color)
            self.text(62, y, name, 'small')
            self.text(250, y, hub.addresses.get(kind, 'SPP / RFCOMM' if kind == 'obd' else 'BLE / GNSS + G'),
                      'label', T.muted)
            online = getattr(self.tm, kind+'_connected')
            status = '受信中' if online else hub.state[kind]
            if online and kind == 'obd' and self.tm.obd_multi is not None:
                # rpm, MAP, speed and throttle in one request, or one PID a request.
                status = 'まとめて取得中' if self.tm.obd_multi else '1 項目ずつ取得中'
            self.text(610, y, status, 'jp', T.ok if online else T.muted, 'right')
            self.line(16, y + 24, 624, y + 24)
        level, auto = hub.leveling, ui.zero_auto
        when = f'{ui.zero_when} に合わせた' if ui.zero_when else '保存した'
        if level is None:
            zero = '次の停車で合わせます' if auto else '未設定（取付けを水平とみなします）'
        elif not auto:
            zero = f'{when}値を使用中'
        elif len(ui.zero.stops) > 1:
            zero = f'{when}（停車 {len(ui.zero.stops)} 回の中央値）'
        else:
            zero = f'{when}値。停車のたびに直します'
        self.text(22, 322, f'ゼロ点  {"自動" if auto else "手動"}   /   {zero}', 'note', T.muted if level is None else self.color)
        if level is not None:
            turned = round(level.heading_deg)
            pitch, roll = (fmt(v, '+.1f') if round(v, 1) else '0.0' for v in (level.pitch_deg, level.roll_deg))
            self.text(22, 345, f'取付け    前後 {pitch}°   左右 {roll}°   '
                      + (f'向き {"右" if turned > 0 else "左"}へ {abs(turned)}°' if turned else '向き 正面'), 'note')
        t = self.tm
        values = '   '.join(f'{label} {fmt(v, "+.2f")}' for label, v in (('前後', t.lon_g), ('左右', t.lat_g), ('上下', t.vert_g)))
        self.text(22, 368, '今の G    ' + values, 'note')  # A line of its own: beside the zero, they overlapped.
        busy, chosen = hub.capture is not None, ui.settings_item.key == 'zero'
        if busy or (ui.zero_message and chosen):
            self.text(22, 393, ui.zero_message, 'jp', T.cold if busy else self.color)
        elif chosen:
            self.text(22, 393, '停車（3 秒）のたびに測ります。坂の影響は直近 5 回の中央値で抑えます' if auto
                      else '停車して A を押した時だけ合わせます（約 2 秒）。自動では直しません', 'note', T.muted)
        elif ui.settings_item.key == 'car':
            state = hub.extras_state
            words = {'all': '車が出す値をすべて読み、走行の記録に添えます',
                     'reduced': '計器を遅らせないよう、いまは一部の値を減らして読んでいます',
                     'paused': f'OBD の接続を守るため休止中。あと約 {hub.extras_rest_min} 分は計器の値だけです',
                     'over': 'OBD の接続を守るため、アプリの再起動まで計器の値だけを読みます',
                     'gauges': '計器の値だけを読みます（再起動しても変わりません）',
                     'file': 'no-fuel のファイルがあるため、計器の値だけを読みます'}[state]
            self.text(22, 393, words, 'note', T.muted if state in ('all', 'gauges') else T.warn)
            self.text(22, 416, '←→ で「全部」と「計器だけ」を切り替えます。すぐに変わります', 'note', T.muted)
            return
        else:
            self.text(22, 393, hub.message or '登録した機器には次回から自動接続', 'jp', self.color)
        self.text(22, 416, 'A はその場で測ります（約 2 秒）。記録する G は補正前の値のままです' if chosen
                  else '機器の電源を入れ、A で検索します（約 9 秒）', 'note', T.muted)

    def _vehicle(self, ui, key):
        x = 403
        if key in ('speed', 'temp', 'pressure'):
            t = self.tm
            sides = [('SPEED', self.speed(t.speed), self.su), ('OIL TEMP', self.temp(t.oil_c), self.tu),
                     ('BOOST', self.pressure(t.boost_bar), self.pu)]
            if ui.no_oil:
                del sides[1]
            for i, side in enumerate(sides):
                self.side(x, 96 + 93*i, *side)
            self.text(x, 405, '全画面にすぐ反映・自動保存', 'note', T.muted)
        elif key in ('oil', 'coolant', 'heat_sound'):
            both = ('OIL', 'oil', 'oil_c'), ('WATER', 'coolant', 'coolant_c')
            for i, (name, k, field) in enumerate(both[1:] if ui.no_oil else both):
                y = 96+i*139
                temp = getattr(self.raw, field)
                active = k in ui.hot
                ink = T.crit if active else T.ok
                self.side(x, y, name+'   /   NOW', self.temp(getattr(self.tm, field)), self.tu, ink=ink)
                self.bar(x, y+89, 210, 6, (getattr(self.gauge, field) or 0)/ui.warn[k], ink)
                self.text(x, y+113, 'HIGH' if active else 'NORMAL' if temp is not None else '--', 'micro', ink)
            if key == 'heat_sound' and not ui.speaker.ready:
                self.text(x, 380, '警告音を出せません', 'jp', T.crit)  # No audio output opened.
            else:
                self.text(x, 380, '警告に入ると 1 回鳴り、' if key == 'heat_sound' else '設定値以上で画面下に警告', 'note', T.muted)
            self.text(x, 405, '5°C 上がるごとにもう 1 回' if key == 'heat_sound' else '左右キーで 1°C ずつ変更', 'note', T.muted)
        elif key in ('camera_flash', 'camera_sound'):
            self.text(x, 110, 'STREET   /   CAMERA', 'label', T.muted)
            self.line(x, 131, 621, 131)
            lines = (('オービス通知の間、', '画面全体を反転します。', '近づくほど速く点滅',
                      '2000 m で 2 秒に 1 回、', '100 m から 1 秒に 3 回', '300 m から帯と枠も点滅',
                      '50 m 以内は点灯したまま', '制限速度超過で赤く点滅') if key == 'camera_flash' else
                     ('オービス通知の間、', '近づくほど速く鳴ります。', '2000 m でピピッ、',
                      '1000 m から 2 秒ごと、', '100 m から 0.25 秒ごと', '50 m 以内は鳴り続けます',
                      '制限速度超過で警報音'))
            for i, line in enumerate(lines):
                self.text(x, 160 + i*29, line, 'note', T.text if i < 3 else T.muted)
            if key == 'camera_sound' and not ui.speaker.ready:
                self.text(x, 380, '警告音を出せません', 'jp', T.crit)  # No audio output opened.
            elif key == 'camera_sound':
                self.text(x, 380, 'オンにすると 1 回鳴ります', 'note', T.muted)
            self.text(x, 405, '通過するとすぐ止まります', 'note', T.muted)
        else:
            s = ui.setup
            self.text(x, 110, f'{VEHICLE.model}    /    {VEHICLE.transmission}', 'label', T.muted)
            self.line(x, 131, 621, 131)
            for i, ratio in enumerate(s.ratios):
                y = 155+i*31
                self.text(x, y, f'{i+1}速', 'note', self.color if self.tm.gear == i+1 else T.muted)
                self.text(615, y, f'{ratio:.3f}', 'label', T.text, 'right')
            self.line(x, 331, 621, 331)
            self.text(x, 354, f'FINAL     {s.final:.3f}', 'label')
            self.text(x, 390, f'外周   {s.circumference:.3f} m', 'note', T.muted)
            if key == 'calib':
                self.text(x, 414, '学習中・定速で走行' if ui.calibrate else 'A で定速走行から自動学習', 'note',
                          self.color if ui.calibrate else T.muted)

    def _version(self, ui):
        self.text(22, 168, 'KISEKI', 'label', T.muted)
        self.face.text(f'v{VERSION}', 22, 208, 52, self.color)
        self.text(620, 208, f'RELEASE   {RELEASE}', 'label', T.muted, 'right')
        self.line(20, 250, 620, 250)
        self.text(22, 274, 'この版の変更', 'note', T.muted)
        step = 36 if len(NOTES) <= 4 else 27  # Five notes still end above the footer.
        for i, note in enumerate(NOTES):
            self.text(22, 308 + i*step, note, 'jp')

    def _guide(self, ui):
        for i, (key, action) in enumerate([
            ('SELECT', 'メニュー（走行履歴も）'), ('Y', '設定 / 履歴では Web・同期'),
            ('L1 / R1', '前 / 次の走行モード'), ('L2 / R2', 'パネル・グループ・統計'),
            ('L2+R2', '1 秒：記録開始・一時停止'), ('L2+R2', '3 秒：記録を終了'),
            ('↑↓', '項目を選ぶ'), ('←→', '値を変更 / パネル'),
            ('A', '決定・実行 / 最大値'), ('X', 'クリア・解除（Y で確定）'),
            ('B', '戻る / 走行中はメニュー'), ('START', '終了（A で確定）'),
        ]):
            x, y = 18+i%2*310, 152+i//2*30
            self.line(x, y+20, x+291, y+20)
            self.text(x, y, key, 'label' if key.isascii() else 'note', self.color)
            self.text(x+83, y, action, 'note')
        self.text(20, 336, f'{VEHICLE.model}  /  {VEHICLE.transmission}    ·    {ui.cameras.count} CAMERAS', 'label')
        self.text(20, 358, 'オービスの登録は全部ではありません。通知がなくても、ないとは限りません。', 'note')
        for i, credit in enumerate((
            '© OpenStreetMap contributors  /  ODbL 1.0   ·   openstreetmap.org/copyright',
            'More cameras  /  by KISEKI from open data of Japan (NPA, MLIT)  /  CC BY 4.0',
            'Timing lines  /  by KISEKI from GSI Tiles, Geospatial Information Authority of Japan',
            'Barlow  /  SIL OFL       Material Design Icons  /  Pictogrammers',
        )):
            self.text(20, 381 + i*14, credit, 'micro', T.muted)
