# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""KISEKI handheld typography, instrument colours, drawing helpers and units."""

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

import pygame
import pygame.gfxdraw

from glt import ui_sdl

Color = Tuple[int, int, int]

HERE = Path(__file__).resolve().parent
FONT_DIR = HERE / "fonts"
W, H = 640, 480


class Icon:
    """Material Design Icons codepoints (fonts/mdi-subset.ttf holds only these)."""

    DASH = "\U000F04C5"  # speedometer
    G = "\U000F01A4"  # crosshairs-gps
    LINK = "\U000F00B1"  # bluetooth-connect
    COOLANT = "\U000F03C8"  # coolant-temperature
    OIL = "\U000F0FF8"  # oil-temperature
    BATTERY = "\U000F010C"  # car-battery
    INTAKE = "\U000F0D43"  # air-filter
    OBD = "\U000F01FB"  # engine-outline
    GNSS = "\U000F0471"  # satellite-variant
    STEERING = "\U000F04D4"  # steering
    CRIT = "\U000F0029"  # alert-octagon
    SHIFT = "\U000F0737"  # arrow-up-bold
    PAD = "\U000F0297"  # gamepad-variant
    CIRCUIT = "\U000F023C"  # flag-checkered
    RPM = "\U000F029A"  # gauge
    BOOST = "\U000F101A"  # car-turbocharger
    TIMER = "\U000F051B"  # timer-outline
    SETTINGS = "\U000F0493"  # cog
    STREET = "\U000F0462"  # road-variant
    TOUGE = "\U000F0509"  # terrain
    MAP = "\U000F0D20"  # map-marker-path
    CAMERA = "\U000F07AE"  # cctv
    TIRE = "\U000F1896"  # tire
    UNITS = "\U000F046D"  # ruler
    WARN = "\U000F0E01"  # thermometer-alert
    GEAR = "\U000F0F40"  # car-shift-pattern
    INFO = "\U000F02FD"  # information-outline
    LEFT = "\U000F0141"  # chevron-left
    RIGHT = "\U000F0142"  # chevron-right
    CHECK = "\U000F05E0"  # check-circle
    LOCK = "\U000F033E"  # lock
    LIST = "\U000F0279"  # format-list-bulleted
    GRAPH = "\U000F012A"  # chart-line


def _rgb(value: str) -> Color:
    return pygame.Color(value)[:3]


@dataclass(frozen=True)
class Theme:
    bg: Color = _rgb(ui_sdl.INK)
    card: Color = (17, 26, 35)
    line: Color = _rgb(ui_sdl.RULE)
    track: Color = _rgb(ui_sdl.DARK)
    text: Color = _rgb(ui_sdl.PAPER)
    muted: Color = _rgb(ui_sdl.MUTED)
    dim: Color = (115, 136, 153)
    accent: Color = _rgb(ui_sdl.LIME)
    cold: Color = _rgb(ui_sdl.BLUE)
    touge: Color = _rgb(ui_sdl.ACCENTS['TOUGE'])
    drag: Color = _rgb(ui_sdl.ACCENTS['DRAG'])
    ok: Color = _rgb(ui_sdl.GOOD)
    warn: Color = _rgb(ui_sdl.AMBER)
    crit: Color = _rgb(ui_sdl.BAD)
    best: Color = _rgb(ui_sdl.ACCENTS['HISTORY'])
    pause: Color = (176, 132, 255)  # The recording is paused, and nothing else.


T = Theme()


def mix(a: Color, b: Color, t: float) -> Color:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def japanese_face() -> Optional[str]:
    """The file of ROCKNIX's Noto CJK, else a system face for desktop previews. None: there is no Japanese one."""
    rocknix = Path("/usr/share/fonts/truetype/noto-cjk/NotoSansCJKsc-Regular.otf")
    face = rocknix if rocknix.exists() else next(Path("/System/Library/Fonts").glob("*角* W5.ttc"), None)
    return str(face) if face else pygame.font.match_font("notosanscjkSC,notosanscjkJP,yugothic,hiraginosansgb")


class Fonts:
    def __init__(self) -> None:
        def f(name: str, size: int) -> pygame.font.Font:
            return pygame.font.Font(str(FONT_DIR / name), size)

        num = "BarlowSemiCondensed-SemiBold.ttf"
        self.giant = f(num, 263)
        self.speed = f(num, 161)
        self.large = f(num, 100)
        self.lap = f(num, 86)
        self.medium = f(num, 60)
        self.value = f(num, 43)
        self.small = f(num, 29)
        self.label = f("Barlow-SemiBold.ttf", 19)
        self.micro = f("Barlow-SemiBold.ttf", 16)
        self.title = f("Barlow-SemiBold.ttf", 26)
        for face in (self.speed, self.giant, self.large, self.title):
            face.set_italic(True)
        self.symbol = f("mdi-subset.ttf", 24)
        self.icon = f("mdi-subset.ttf", 35)
        family = japanese_face() or str(FONT_DIR / "Barlow-Medium.ttf")
        self.jp, self.note, self.urgent, self.loud = [pygame.font.Font(family, n) for n in (21, 17, 96, 48)]
        # The Noto and Hiragino line boxes place their ink at different heights.
        self.offsets = {}
        for name in ('jp', 'note', 'urgent', 'loud'):
            sample = getattr(self, name).render('設定', True, T.text)
            self.offsets[name] = sample.get_rect().centery - sample.get_bounding_rect().centery


class TextCache:
    def __init__(self, limit: int = 320) -> None:
        self.limit = limit
        self.cache: Dict[Tuple[int, str, Color], pygame.Surface] = {}

    def get(self, font: pygame.font.Font, text: str, color: Color) -> pygame.Surface:
        key = (id(font), text, color)
        surf = self.cache.get(key)
        if surf is None:
            if len(self.cache) >= self.limit:
                self.cache.clear()
            surf = font.render(text, True, color)
            self.cache[key] = surf
        return surf


# ---------------------------------------------------------------- shapes ----


def aa_polygon(surf: pygame.Surface, pts, color: Color) -> None:
    pts = [(round(x), round(y)) for x, y in pts]
    pygame.gfxdraw.filled_polygon(surf, pts, color)
    pygame.gfxdraw.aapolygon(surf, pts, color)


def aa_circle(surf: pygame.Surface, x: float, y: float, r: float, color: Color) -> None:
    x, y, r = round(x), round(y), max(1, round(r))
    pygame.gfxdraw.filled_circle(surf, x, y, r, color)
    pygame.gfxdraw.aacircle(surf, x, y, r, color)


def polar(cx: float, cy: float, r: float, deg: float) -> Tuple[float, float]:
    rad = math.radians(deg)
    return cx + r * math.cos(rad), cy + r * math.sin(rad)


def arc_band(surf, cx, cy, r_out, width, a0, a1, color, caps=True) -> None:
    """Thick anti-aliased arc; angles in degrees, 0 = right, clockwise on screen."""
    if a1 - a0 < 0.2:
        return
    steps = max(2, int((a1 - a0) / 2))
    r_in = r_out - width
    outer = [polar(cx, cy, r_out, a0 + (a1 - a0) * i / steps) for i in range(steps + 1)]
    inner = [polar(cx, cy, r_in, a1 - (a1 - a0) * i / steps) for i in range(steps + 1)]
    aa_polygon(surf, outer + inner, color)
    if caps:
        r_mid = r_out - width / 2
        for a in (a0, a1):
            aa_circle(surf, *polar(cx, cy, r_mid, a), width / 2, color)


def thick_line(surf, p0, p1, width: float, color: Color) -> None:
    (x0, y0), (x1, y1) = p0, p1
    length = math.hypot(x1 - x0, y1 - y0) or 1
    nx, ny = -(y1 - y0) / length * width / 2, (x1 - x0) / length * width / 2
    aa_polygon(surf, [(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], color)


def thick_polyline(surf, pts, width: float, color: Color, closed: bool = False) -> None:
    seq = list(pts) + ([pts[0]] if closed else [])
    for a, b in zip(seq, seq[1:]):
        thick_line(surf, a, b, width, color)
    for x, y in seq:
        aa_circle(surf, x, y, width / 2, color)


# ----------------------------------------------------------------- units ----

UNIT_CHOICES = {
    "speed": ["km/h", "mph"],
    "temp": ["°C", "°F"],
    "pressure": ["bar", "kPa", "psi"],
}


def conv_speed(kmh: Optional[float], unit: str) -> Optional[float]:
    if kmh is None:
        return None
    return kmh / 1.609344 if unit == "mph" else kmh


def conv_temp(c: Optional[float], unit: str) -> Optional[float]:
    if c is None:
        return None
    return c * 9 / 5 + 32 if unit == "°F" else c


def conv_pressure(bar: Optional[float], unit: str) -> Optional[float]:
    if bar is None:
        return None
    return {"bar": bar, "kPa": bar * 100, "psi": bar * 14.5038}[unit]


PRESSURE_FMT = {"bar": ".2f", "kPa": ".0f", "psi": ".1f"}


def fmt(value, spec: str, signed: bool = False) -> str:
    """Never a -0: what rounds to zero is +0 where signs are shown (z), as a level G reads +0.00."""
    if value is None:
        return "--"
    sign = "+" if signed or spec[0] == "+" else ""
    return format(value, sign + ("" if spec[-1] == "d" else "z") + spec.removeprefix("+"))


def fmt_distance(metres: Optional[int], unit: str, digits: int = 2) -> Tuple[str, str]:
    """(number, unit) of a distance on the road for a unit of speed, with `digits` decimals from 10 km (mi) on."""
    imperial = unit == "mph"
    if metres is None:
        return "--", "mi" if imperial else "km"
    scaled = metres / (1609.344 if imperial else 1000)
    if scaled < 1:
        return (f"{metres / .3048:.0f}", "ft") if imperial else (str(metres), "m")
    return f"{scaled:.{2 if scaled < 10 else digits}f}", "mi" if imperial else "km"


def fmt_drive(metres: Optional[int], seconds: Optional[float], unit: str) -> str:
    """How far and how long, in words: 42.3 km・1時間10分. '--' with neither."""
    parts = [] if metres is None else [" ".join(fmt_distance(metres, unit, 1))]
    if seconds is not None:
        minutes, rest = divmod(int(seconds), 60)
        hours, minutes = divmod(minutes, 60)
        parts.append(f"{hours}時間{minutes}分" if hours else f"{minutes}分" if minutes else f"{rest}秒")
    return "・".join(parts) or "--"


def fmt_laptime(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-:--.--"
    m, cs = divmod(round(seconds * 100), 6000)
    return f"{m}:{cs // 100:02}.{cs % 100:02}"
