# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""SDL2 controller input and the 640 × 480 GLT instrument face."""

from functools import lru_cache
from math import floor

import pygame as pg
from pygame._sdl2 import controller

from .ui_model import HOLD, RATES, WINDOW_MS, delta_time, lap_time


KEYS = {
    pg.K_q: 'l1', pg.K_e: 'r1', pg.K_LEFT: 'left', pg.K_RIGHT: 'right',
    pg.K_UP: 'up', pg.K_DOWN: 'down', pg.K_RETURN: 'a', pg.K_ESCAPE: 'b',
    pg.K_x: 'x', pg.K_y: 'y', pg.K_TAB: 'select', pg.K_SPACE: 'start',
    pg.K_LEFTBRACKET: 'earlier', pg.K_RIGHTBRACKET: 'later',
}
BUTTONS = {
    pg.CONTROLLER_BUTTON_A: 'a', pg.CONTROLLER_BUTTON_B: 'b',
    pg.CONTROLLER_BUTTON_X: 'x', pg.CONTROLLER_BUTTON_Y: 'y',
    pg.CONTROLLER_BUTTON_BACK: 'select', pg.CONTROLLER_BUTTON_START: 'start',
    pg.CONTROLLER_BUTTON_LEFTSHOULDER: 'l1', pg.CONTROLLER_BUTTON_RIGHTSHOULDER: 'r1',
    pg.CONTROLLER_BUTTON_DPAD_LEFT: 'left', pg.CONTROLLER_BUTTON_DPAD_RIGHT: 'right',
    pg.CONTROLLER_BUTTON_DPAD_UP: 'up', pg.CONTROLLER_BUTTON_DPAD_DOWN: 'down',
}
AXES = {
    pg.CONTROLLER_AXIS_LEFTX: ('left', 'right'), pg.CONTROLLER_AXIS_LEFTY: ('up', 'down'),
    pg.CONTROLLER_AXIS_RIGHTX: ('earlier', 'later'),
    pg.CONTROLLER_AXIS_TRIGGERLEFT: (None, 'left'), pg.CONTROLLER_AXIS_TRIGGERRIGHT: (None, 'right'),
}


class Buttons:
    def __init__(self):
        self.pads = {}
        self.axes = {}

    def dispatch(self, ui, event, now):
        kind = event.type
        if kind == pg.QUIT:
            ui.exit = True
        elif kind == pg.CONTROLLERDEVICEADDED:
            if controller.is_controller(event.device_index):
                try:
                    pad = controller.Controller(event.device_index)
                except pg.error:  # Unplugged between the add event and opening it.
                    return
                self.pads[pad.id] = pad
                ui.pad = True
        elif kind in (pg.CONTROLLERDEVICEREMOVED, pg.WINDOWFOCUSLOST):
            if kind == pg.CONTROLLERDEVICEREMOVED:
                pad = self.pads.pop(event.instance_id, None)
                if pad:
                    pad.quit()
                ui.pad = bool(self.pads)
            self.axes.clear()
            ui.cancel()
        elif kind == pg.CONTROLLERAXISMOTION and event.axis in AXES:
            # One step per deflection. The two thresholds prevent analog key chatter.
            if abs(event.value) < 8000:
                self.axes.pop(event.axis, None)
            elif abs(event.value) >= 19000:
                key = AXES[event.axis][event.value > 0]
                if key and self.axes.get(event.axis) != key:
                    self.axes[event.axis] = key
                    ui.pad = True
                    return ui.press(key, now)
        elif kind in (pg.KEYDOWN, pg.KEYUP, pg.CONTROLLERBUTTONDOWN, pg.CONTROLLERBUTTONUP):
            key = KEYS.get(event.key) if kind in (pg.KEYDOWN, pg.KEYUP) else BUTTONS.get(event.button)
            if key and kind in (pg.KEYUP, pg.CONTROLLERBUTTONUP):
                ui.release(key)
            elif key and not getattr(event, 'repeat', False):
                ui.pad = kind == pg.CONTROLLERBUTTONDOWN
                return ui.press(key, now)


INK, PAPER, MUTED, RULE, DARK = '#080d12', '#f5faff', '#a4b5c4', '#324250', '#1a2834'
LIME, BLUE, GOOD, BAD, AMBER = '#d0ff49', '#54d6ff', '#57efab', '#ff7257', '#ffbf52'
ACCENTS = {'STREET': LIME, 'CIRCUIT': BLUE, 'TOUGE': '#ff9b60', 'DRAG': '#ff5ca0',
           'HISTORY': '#c5acff', 'DEVICES': GOOD, 'GNSS': GOOD, 'SETTINGS': AMBER}
ACTIONS = {'stop': 'Emergency stop', 'privacy': 'Enter privacy', 'resume': 'Resume recording',
           'confirm-parked': 'Confirm parked for initial setup'}
SEGMENTS = {'0': 'abcdef', '1': 'bc', '2': 'abdeg', '3': 'abcdg', '4': 'bcfg', '5': 'acdfg',
            '6': 'acdefg', '7': 'abc', '8': 'abcdefg', '9': 'abcdfg', '-': 'g', '+': 'g'}
# Advance of a figure, of its height (others .72). A 1 lights only its right-hand segments: in a full
# cell 118 read 「1 18」, so its cell is narrow, with its ink (at .57 of a full cell) in the middle.
ADVANCE = {'.': .26, ':': .26, '1': .36}
_ONE_SHIFT = .18 - .57


def fixed(value, digits=0):
    return '--' if value is None else f'{value:.{digits}f}'


def nearest(rpm):
    """Engine speed to the nearest whole rpm (the ECU sends quarters; a half rounds up)."""
    return int(rpm + .5)


def whole(rpm):
    return '--' if rpm is None else str(nearest(rpm))


@lru_cache(maxsize=128)
def _figure(char, height, color):
    """Slanted, chamfered, fixed-pitch figures independent of system fonts."""
    scale = height / 50
    face = pg.Surface((round(72 * scale), 2 * height), pg.SRCALPHA)

    def polygon(points):
        pg.draw.polygon(face, color, [(round((x + 8 - .08 * y) * scale), round(y * scale))
                                      for x, y in points])

    if char in '.:':
        for y in ((84,) if char == '.' else (24, 62)):
            polygon(((0, y), (15, y), (15, y + 16), (0, y + 16)))
    else:
        if char == '+':
            polygon(((23, 23), (37, 23), (37, 77), (23, 77)))
        for part in SEGMENTS[char]:
            if part in 'agd':
                y = {'a': 0, 'g': 43, 'd': 86}[part]
                polygon(((2, y + 7), (9, y), (51, y), (58, y + 7),
                         (51, y + 14), (9, y + 14)))
            else:
                edge, inner = (60, 46) if part in 'bc' else (0, 14)
                y = 9 if part in 'bf' else 51
                polygon(((edge, y), (inner, y + 9), (inner, y + 31), (edge, y + 40)))
    return pg.transform.smoothscale(face, (round(72 * height / 100), height))


class Instruments:
    def __init__(self, screen, font=None):
        """`font`: the file of a face for the words, instead of pygame's own, which not every pygame brings."""
        self.screen, self.font = screen, font
        self.fonts = {}

    def text(self, value, x, y, size=21, color=MUTED, align='left', limit=None):
        if size not in self.fonts:
            self.fonts[size] = pg.font.Font(self.font, round(size * .7) if self.font else size)  # pygame's own is drawn so.
        image = self.fonts[size].render(str(value), True, color)
        if limit and image.get_width() > limit:
            image = pg.transform.smoothscale(image, (limit, image.get_height()))
        rect = image.get_rect(centery=y)
        setattr(rect, align, x)
        self.screen.blit(image, rect)
        return rect

    def number(self, value, x, y, height, color=PAPER, limit=590):
        text = str(value) if value is not None else '--'
        if text == '--':
            color = MUTED
        units = len(text) * 72 - (text.count('.') + text.count(':')) * 46
        height = min(height, int(limit * 100 / units))
        # Sized and right-aligned as if every 1 took a full cell: the number keeps its size and its
        # right edge as its figures change (118 → 128 does not shift sideways).
        right = x + units * height / 200
        left = right - sum(ADVANCE.get(char, .72) for char in text) * height
        box = pg.Rect(floor(left + .5), y - height // 2, floor(right - left + .5), height)
        for char in text:
            shift = _ONE_SHIFT * height if char == '1' else 0
            # Half up, not to even: the figures land alike wherever the number is centred.
            self.screen.blit(_figure(char, height, color), (floor(left + shift + .5), y - height // 2))
            left += ADVANCE.get(char, .72) * height
        return box

    def line(self, x, y, x2, y2, color=RULE, width=1):
        pg.draw.line(self.screen, color, (x, y), (x2, y2), width)

    def slash(self, x, y, w, h, slant, color):
        pg.draw.polygon(self.screen, color, ((x + slant, y), (x + w + slant, y),
                                             (x + w, y + h), (x, y + h)))

    def header(self, mode, page, sensors, source, source_color, badge, names=('GPS', 'OBD', 'IMU')):
        accent = ACCENTS[mode]
        self.slash(-12, 0, 123, 42, 10, accent)
        for i in range(3):
            self.slash(8 + 6 * i, 14, 3, 14, 4, INK)
        self.text(mode, 33, 22, 22, INK, limit=74)
        self.text(page.upper(), 130, 22, 22, PAPER, limit=147)
        for i, (name, sensor) in enumerate(zip(names, sensors)):
            x = 291 + i * 57
            color = GOOD if sensor == 'LIVE' else MUTED if sensor in ('OFFLINE', 'PRIVATE', 'N/A') else AMBER
            pg.draw.rect(self.screen, color, (x, 18, 7, 8), 0 if sensor == 'LIVE' else 1)
            self.text(name, x + 11, 22, 18, color)
        pg.draw.rect(self.screen, source_color, (466, 9, 60, 25))
        self.text(source, 496, 22, 21, INK, 'centerx', 56)
        color = BAD if badge in ('REC', 'SD ERR', 'OFFLINE') else AMBER
        if badge == 'REC':
            pg.draw.circle(self.screen, BAD, (577, 22), 6)
        self.text(badge, 624, 22, 23, color, 'right')
        self.line(0, 43, 640, 43)

    def draw(self, ui, now):
        self.screen.fill(INK)
        accent = ACCENTS[ui.mode]
        badge = ui.badge
        self.header(ui.mode, ui.dialog or ui.page, (ui.sensor('GPS'), ui.sensor('OBD'), ui.sensor('IMU')),
                    ui.source, BLUE if ui.bench else AMBER, badge)
        if ui.dialog:
            self.dialog(ui, now)
        elif ui.state.get('privacy'):
            prompt = 'X  Resume while parked' if ui.state.get('parked') else 'Park to resume recording.'
            self.message('PRIVATE', 'Recording and telemetry are off.',
                         'Restart the core for a new pair.' if ui.pair else prompt)
        elif ui.page in ('Lap Timer', 'Sector'):
            self.timer(ui)
        elif ui.page == 'G-Force':
            self.g_force(ui.values)
        elif ui.page == 'IMU':
            self.imu(ui.values)
        elif ui.page == 'Satellites':
            self.satellites(ui, accent)
        elif ui.bench and ui.page == 'Engine':
            self.engine(ui.values, accent)
        elif ui.page == 'Dashboard':
            v = ui.values
            self.dashboard(accent, rpm=v.get('rpm'), speed=v.get('speed_kmh'), gear=ui.gear,
                           threshold=ui.threshold, shift=ui.shift, coolant=v.get('coolant_c'),
                           oil=v.get('oil_c'), volts=v.get('volts'), recorded=ui.pair,
                           bench=v if ui.bench else None)
        elif ui.page in ('Tachometer', 'Gear'):
            self.rev_view(ui, accent)
        elif ui.page in ('Telemetry', 'Signal history', 'Speed sources'):
            self.chart(ui, accent)
        else:
            self.details(ui, accent)
        self.line(20, 392, 620, 392)
        warning = ui.rejection or badge in ('OFFLINE', 'SD ERR') or (
            ui.state.get('stale') and badge not in ('FINISH', 'PRIVATE') and not ui.pair)
        self.text(ui.notice, 21, 413, 21, BAD if warning else MUTED, limit=487)
        if ui.state and not ui.state['privacy']:
            self.text(f"#{ui.state['seq']}", 618, 413, 21, MUTED, 'right', 106)
        self.line(0, 433, 640, 433, RULE, 2)
        self.footer(ui, accent)

    def footer(self, ui, accent):
        ok, back = ('A', 'B') if ui.pad else ('ENTER', 'ESC')
        if ui.dialog:
            hint = {'navigator': f'UP/DOWN  Mode     LEFT/RIGHT  Page     {ok}  Open',
                    'actions': f'UP/DOWN  Select     {ok}  Choose', 'rate': f'LEFT/RIGHT  Rate     {ok}  Save',
                    'app': f'{ok}  Exit display'}.get(ui.dialog, f'HOLD {ok}  Confirm')
            self.text(f'{hint}     {back}  Cancel', 20, 457, 21, PAPER, limit=600)
            return
        mode, page, nav = ('L1/R1', 'D-PAD', 'SELECT') if ui.pad else ('Q/E', 'ARROWS', 'TAB')
        special = 'X  Capture' if ui.actions else ('START  Menu' if ui.pad else 'SPACE  Menu')
        if ui.page == 'Signal history' and ui.trace:
            scrub = 'RS' if ui.pad else '[ ]'
            special = f'{scrub}  Scrub' if ui.cursor is None else f'{back}  Live'
        elif ui.page == 'Recording' and ui.rate_editable:
            special = f'{ok}  Edit rate'
        for x, guide in ((18, f'{mode}  Mode'), (144, f'{page}  Page'), (280, f'{nav}  Nav'), (422, special)):
            key, label = guide.split('  ')
            w = max(24, len(key) * 11 + 8)
            pg.draw.rect(self.screen, RULE, (x, 445, w, 25), 1, 3)
            self.text(key, x + w // 2, 458, 18, PAPER, 'centerx')
            self.text(label, x + w + 6, 458, 20)
        self.text(f'{ui.pages[ui.mode] + 1} / {len(ui.panels[ui.mode])}', 620, 457, 22, accent, 'right')

    def revs(self, rpm, threshold, shift, base, height, accent):
        for i in range(9):
            x = 25 + 74 * i
            red = threshold is not None and i * 1000 >= threshold
            self.text(i, x, base - height - 16, 21, BAD if red else PAPER, 'centerx')
            self.line(x, base - height - 5, x, base - height, MUTED, 2)
        for i in range(64):
            # Each 125 rpm segment fills from the bottom in proportion, so the bar moves with every reading.
            fill = 0 if rpm is None else min(max((rpm - i * 125) / 125, 0), 1)
            hot = threshold is not None and i * 125 >= threshold
            x, h = round(22 + i * 9.25), round(height * (.4 + .6 * i / 63))
            if fill < 1:
                self.slash(x, base - h, 6, h, 5, '#522d2b' if hot else RULE)
            if lit := round(h * fill):
                self.slash(x, base - lit, 6, lit, 5 * lit / h, BAD if shift or hot else accent)
        if threshold is not None and threshold <= 8000:
            x = round(25 + threshold * .074)
            self.line(x, base - height, x, base + 5, BAD, 3)

    def dashboard(self, accent, *, rpm, speed, gear, threshold, shift, coolant, oil, volts,
                  speed_unit='km/h', temp_unit='°C', recorded=False, bench=None, tach=None, speed_color=PAPER,
                  coolant_color=PAPER, oil_color=PAPER, with_oil=True):
        """Render already-selected readings in the supplied display units; `tach` drives the bar when given.
        `with_oil` False: the car has no oil temperature, and the other cells share the row."""
        self.revs(rpm if tach is None else tach, threshold, shift, 108, 33, accent)
        self.text('RPM  x 1000', 22, 127, 19)
        self.text(whole(rpm), 132, 127, 24, PAPER)
        self.number(fixed(speed), 205, 220, 137, speed_color, 349)
        self.text(speed_unit, 205, 310, 29, PAPER, 'centerx')
        self.slash(388, 138, 2, 172, 18, RULE)
        if bench is not None:
            for i, name in enumerate(('GPS', 'OBD')):
                y = 143 + 94 * i
                self.text(f'{name}  /  km/h', 523, y, 21, accent, 'centerx')
                self.number(fixed(bench.get(name.lower() + '_kmh')), 523, y + 47, 50, limit=176)
        else:
            label = 'GEAR' if recorded else 'SHIFT  /  EST.' if shift else 'GEAR  /  EST.'
            self.text(label, 524, 137, 25, BAD if shift else accent, 'centerx')
            self.number(fixed(gear), 524, 225, 113, BAD if shift else accent, 164)
            detail = 'RECORDED' if recorded else 'SHIFT  ' + fixed(threshold) + ' rpm'
            self.text(detail, 524, 307, 20, MUTED, 'centerx')
        self.line(20, 330, 620, 330)
        cells = [('COOLANT', temp_unit, coolant, coolant_color, 0), ('OIL', temp_unit, oil, oil_color, 0),
                 ('SUPPLY', 'V', volts, PAPER, 1)]
        if not with_oil:
            del cells[1]
        pitch = 615 // len(cells)
        for i, (name, unit, value, color, digits) in enumerate(cells):
            x = 22 + pitch * i
            if i:
                self.line(x - 12, 340, x - 12, 381)
            self.text(name, x, 350, 18)
            self.text(unit, x, 373, 20, PAPER)
            self.number(fixed(value, digits), x + pitch * 129 // 205, 361, 34, color, limit=108)

    def rev_view(self, ui, accent):
        gear = ui.page == 'Gear'
        label = 'GEAR  /  RECORDED' if ui.pair else 'GEAR  /  EST.'
        self.text(label if gear else 'ENGINE SPEED', 22, 77, 23, PAPER)
        self.text(fixed(ui.values.get('speed_kmh')) + ' km/h', 618, 77, 24, accent, 'right')
        self.number(fixed(ui.gear if gear else ui.values.get('rpm')), 320, 176, 133, BAD if ui.shift else PAPER)
        self.revs(ui.values.get('rpm'), ui.threshold, ui.shift, 333, 48, accent)
        self.text('RPM  x 1000', 23, 366)
        if not ui.bench and not ui.pair:
            self.text('SHIFT  /  ' + fixed(ui.threshold) + ' rpm', 618, 366, 23, BAD if ui.shift else accent, 'right')

    def timer(self, ui):
        t = ui.timing
        stage = t.get('state')
        valid = stage in ('running', 'hold', 'complete')
        finished = stage in ('hold', 'complete')
        color = GOOD if finished else BLUE if valid else AMBER
        status = {'running': 'ON LAP', 'hold': 'LAP COMPLETE', 'complete': 'PAIR COMPLETE',
                  'invalid': 'INVALID LAP', 'waiting': 'WAITING FOR LINE'}.get(stage, 'NO TIMING')
        self.slash(19, 57, 113, 31, 7, color)
        self.text('LAP  ' + fixed(t.get('lap')), 78, 73, 25, INK, 'centerx')
        self.text(status, 155, 74, 23, color)
        self.text(fixed(t.get('distance_m')) + ' m', 480, 74, 21, MUTED, 'right')
        self.text(fixed(ui.values.get('speed_kmh')) + ' km/h', 618, 74, 24, PAPER, 'right')
        splits = t['splits_ns'] if valid else (None, None, None)
        if ui.page == 'Sector':
            self.text('SECTOR', 24, 119)
            self.text('DURATION', 345, 119, 21, MUTED, 'right')
            self.text('CUMULATIVE', 613, 119, 21, MUTED, 'right')
            start = 0
            for i, end in enumerate(splits):
                y = 167 + 78 * i
                self.line(24, y - 34, 615, y - 34)
                self.text(f'S{i + 1}', 26, y, 32, BLUE if end is not None else MUTED)
                duration = end - start if start is not None and end is not None else None
                self.number(lap_time(duration), 232, y, 37, PAPER)
                self.number(lap_time(end), 510, y, 37, BLUE)
                start = end
        else:
            best = finished and t['elapsed_ns'] == t['best_ns']
            self.number(lap_time(t.get('elapsed_ns') if valid else None), 320, 148, 92, GOOD if best else PAPER)
            for i, end in enumerate(splits):
                x = 21 + i * 204
                self.line(x, 213, x + 187, 213, BLUE if end is not None else RULE, 3)
                self.text(f'S{i + 1}', x, 232, 20, BLUE if end is not None else MUTED)
                self.text(lap_time(end), x + 182, 232, 23, PAPER if end is not None else MUTED, 'right')
            delta = delta_time(t.get('delta_ns') if valid else None)
            delta_color = PAPER if delta in ('--', '0.000') else GOOD if delta.startswith('-') else BAD
            self.text('DELTA  /  s', 24, 267, 20, delta_color)
            self.text('PREDICTED', 339, 267, 20, BLUE)
            self.line(316, 260, 316, 336)
            self.number(delta, 161, 309, 49, delta_color, 271)
            self.number(lap_time(t.get('predicted_ns') if valid else None), 479, 309, 49, BLUE, 277)
        self.line(22, 351, 618, 351)
        self.text('PREVIOUS', 24, 373)
        self.text(lap_time(t.get('previous_ns')), 296, 373, 27, PAPER, 'right')
        self.text('BEST', 339, 373)
        self.text(lap_time(t.get('best_ns')), 615, 373, 27, BLUE, 'right')

    def g_force(self, values):
        cx, cy = 188, 213
        for radius in (37, 74, 111, 148):
            pg.draw.circle(self.screen, RULE, (cx, cy), radius, 1)
        self.line(cx - 148, cy, cx + 148, cy)
        self.line(cx, cy - 148, cx, cy + 148)
        self.text('2 g', cx + 126, cy + 19, 19)
        lat, lon = values.get('lat_g'), values.get('lon_g')
        if lat is not None and lon is not None:
            pg.draw.circle(self.screen, BLUE, (round(cx - lat * 74), round(cy - lon * 74)), 8)
        else:
            self.text('NO DATA', cx, cy, 23, AMBER, 'centerx')
        for i, (name, value) in enumerate((('LATERAL  /  g', lat), ('LONGITUDINAL  /  g', lon),
                                           ('COMBINED  /  g', values.get('combined_g')))):
            y = 87 + i * 108
            self.text(name, 384, y, 21)
            self.number(fixed(value, 2), 492, y + 41, 42, BLUE if i == 2 else PAPER, 214)

    def imu(self, values):
        self.text('ACCELERATION  /  g', 241, 87, 22, BLUE, 'centerx')
        self.text('GYRO  /  deg/s', 488, 87, 22, BLUE, 'centerx')
        for i, axis in enumerate('xyz'):
            y = 145 + i * 89
            self.line(23, y - 38, 616, y - 38)
            self.text(axis.upper(), 44, y, 32, PAPER)
            self.number(fixed(values.get(f'accel_{axis}_g'), 3), 241, y, 39, PAPER, 215)
            self.number(fixed(values.get(f'gyro_{axis}_dps'), 2), 488, y, 39, PAPER, 222)
        self.text('Sensor axes  /  No vehicle orientation applied', 24, 373, 21)

    def readouts(self, values, fields, y, height, color=PAPER):
        width = 600 // len(fields)
        for i, (label, key, digits) in enumerate(fields):
            left = 20 + width * i
            if i:
                self.line(left, y - 7, left, y + 22 + height)
            x = left + width // 2
            self.text(label, x, y, 21, MUTED, 'centerx', width - 12)
            self.number(fixed(values.get(key), digits), x, y + 22 + height // 2, height, color, width - 20)

    def satellites(self, ui, accent):
        fix = ui.gps_fix
        color = accent if fix == '3D FIX' else AMBER if fix == 'NO FIX' else MUTED
        self.text('GPS SOLUTION', 24, 77, 24, PAPER)
        self.text(fix, 616, 77, 38, color, 'right')
        self.line(20, 106, 620, 106)
        self.readouts(ui.values, (('SATELLITES', 'satellites', 0), ('GPS SPEED  /  km/h', 'gps_kmh', 1)),
                      132, 71, accent)
        self.line(20, 246, 620, 246)
        self.readouts(ui.values, (('HORIZONTAL ACC.  /  m', 'h_acc_m', 3), ('PDOP', 'pdop', 2)), 272, 66)

    def engine(self, values, accent):
        self.readouts(values, (('RPM', 'rpm', 0), ('COOLANT  /  °C', 'coolant_c', 0),
                               ('OIL  /  °C', 'oil_c', 0), ('SUPPLY  /  V', 'volts', 1)), 67, 39)
        self.line(20, 147, 620, 147)
        self.readouts(values, (('MAP  /  kPa', 'map_kpa', 0), ('BARO  /  kPa', 'baro_kpa', 0),
                               ('BOOST  /  bar', 'boost_bar', 2)), 172, 57, accent)
        self.line(20, 273, 620, 273)
        self.readouts(values, (('INTAKE  /  °C', 'intake_c', 0), ('THROTTLE  /  %', 'throttle_pct', 1),
                               ('PEDAL  /  %', 'pedal_pct', 1), ('FUEL  /  L/h', 'fuel_lph', 2)), 298, 45)

    def chart(self, ui, accent):
        sources = ui.page == 'Speed sources'
        lines = (('GPS  km/h', 'gps_kmh', 180), ('OBD  km/h', 'obd_kmh', 180)) if sources else (
            ('SPEED  km/h', 'speed_kmh', 180), ('ENGINE  rpm', 'rpm', 8000))
        now = ui.state.get('t_ms', 0)
        selected = ui.state
        if ui.cursor is not None:
            selected = min(ui.trace, key=lambda f: abs(f['t_ms'] - ui.cursor))
        for row, (name, key, scale) in enumerate(lines):
            color = PAPER if not row else accent
            y = 205 + row * 145
            self.text(name, 22, y - 104, 21, color)
            self.number(fixed(selected.get('values', {}).get(key)), 109, y - 42, 54, color, 170)
            for n in range(5):
                self.line(215, y - n * 28, 616, y - n * 28, RULE if n in (0, 4) else DARK)
            prev = None
            for sample in ui.trace:
                value = sample['values'].get(key)
                if value is None:
                    prev = None
                    continue
                t = sample['t_ms']
                x = round(616 - 401 * (now - t) / WINDOW_MS)
                h = y - round(min(1, value / scale) * 112)
                if prev and t - prev[2] <= 250:
                    self.line(prev[0], prev[1], x, h, color, 3)
                prev = x, h, t
            self.text(scale, 215, y - 126, 17)
        marker = 'NOW'
        if ui.cursor is not None:
            elapsed = now - selected['t_ms']
            x = round(616 - 401 * elapsed / WINDOW_MS)
            self.line(x, 77, x, 353, AMBER, 2)
            marker = f'REVIEW  -{elapsed / 1000:.1f} s'
        self.text('UI BUFFER  /  12 s', 22, 374, 19)
        self.text(marker, 617, 374, 20, AMBER if ui.cursor is not None else accent, 'right')

    def details(self, ui, accent):
        s, v = ui.state, ui.values
        page = ui.page
        if page == 'Engine':
            rows = [('Engine speed', fixed(v.get('rpm')) + ' rpm'), ('Coolant', fixed(v.get('coolant_c')) + ' °C'),
                    ('Oil', fixed(v.get('oil_c')) + ' °C'), ('Supply', fixed(v.get('volts'), 1) + ' V')]
            note = 'OBD  /  Current readings'
        elif page == 'Engine data':
            rows = [('Boost', fixed(v.get('boost_bar'), 2) + ' bar'), ('Pedal', fixed(v.get('pedal_pct'), 1) + ' %'),
                    ('Throttle', fixed(v.get('throttle_pct'), 1) + ' %'), ('Intake', fixed(v.get('intake_c')) + ' °C')]
            note = 'Synthetic pair  /  Pedal and throttle are separate channels.'
        elif page == 'Sources':
            rows = []
            for label, field, unit in (('GPS speed', 'gps_kmh', 'km/h'), ('OBD speed', 'obd_kmh', 'km/h'),
                                       ('Engine speed', 'rpm', 'rpm')):
                reason = s.get('reasons', {}).get(field)
                value = '--  ' + reason.replace('_', ' ').upper() if reason else fixed(v.get(field)) + ' ' + unit
                rows.append((label, value))
            rows.append(('Motion', s.get('motion', '--').upper()))
            note = 'Read only  /  Each source expires independently.'
        elif page == 'Overview':
            rows = [(key, ui.sensor(key)) for key in ('GPS', 'OBD', 'IMU')]
            rows.append(('Motion', s.get('motion', '--').upper()))
            note = 'Signal availability only  /  N/A = not supplied by core'
        elif page == 'Vehicle':
            rows = [('Vehicle', 'CONFIRMED' if s.get('vehicle_confirmed') else 'UNCONFIRMED'),
                    ('Recorded gear' if ui.pair else 'Gear  /  EST.', fixed(ui.gear)),
                    ('Shift light', fixed(ui.threshold) + ' rpm'),
                    ('Initial setup', 'ALLOWED' if s.get('setup_allowed') else 'LOCKED')]
            note = 'Recorded gear  /  No shift calibration' if ui.pair else 'Read only  /  Estimates require vehicle confirmation.'
        elif page == 'Recording':
            rows = [('Profile', s.get('mode', '--')), ('GPS preset', s.get('preset', '--')),
                    ('GPS target', fixed(s.get('gps_hz')) + ' Hz'), ('Capture', ui.badge)]
            note = 'Choose GPS rate for the next recording.' if ui.rate_editable else 'To edit: park and stop recording.'
            if ui.pair:
                note = 'Read only  /  GPS follows the synthetic source.'
        else:
            rows = [('Capture profile', s.get('mode', '--')), ('GPS received', fixed(s.get('gps_received'))),
                    ('GPS selected', fixed(s.get('gps_selected'))), ('Last committed #', fixed(s.get('last_committed_seq')))]
            note = 'This session  /  Capture counters' if page == 'Session' else 'Current capture only  /  No library access'
        for i, (label, value) in enumerate(rows):
            y = 91 + 71 * i
            self.text(label, 25, y, 26)
            self.text(value, 613, y, 39, accent if i == 0 else PAPER, 'right', 310)
            self.line(23, y + 34, 617, y + 34)
        self.text(note, 25, 368, 21, accent, limit=590)

    def message(self, title, description, prompt):
        self.text(title, 320, 137, 53, AMBER, 'centerx')
        self.text(description, 320, 207, 26, PAPER, 'centerx')
        self.text(prompt, 320, 256, 24, MUTED, 'centerx')

    def dialog(self, ui, now):
        if ui.dialog == 'navigator':
            self.text('MODE', 27, 70)
            self.text('PAGE', 259, 70)
            self.line(224, 60, 224, 370)
            for i, name in enumerate(ui.modes):
                y = 109 + i * 48
                if name == ui.browse:
                    self.slash(18, y - 20, 183, 39, 7, ACCENTS[name])
                self.text(name, 36, y, 26, INK if name == ui.browse else ACCENTS[name])
            for i, page in enumerate(ui.panels[ui.browse]):
                y = 109 + i * 48
                if i == ui.choice:
                    pg.draw.rect(self.screen, ACCENTS[ui.browse], (247, y - 20, 372, 40))
                self.text(f'{i + 1:02}   {page}', 263, y, 26, INK if i == ui.choice else PAPER)
        elif ui.dialog == 'app':
            self.text('KISEKI APP  /  NATIVE DISPLAY', 24, 82, 30, LIME)
            guides = ['Q / E     Modes             Arrows     Pages / choices',
                      'Tab         Navigator        Space     App menu',
                      'Enter      Confirm           Esc         Cancel']
            guides.append(f'{ui.source}  /  Read only' if ui.bench else 'X / Y       Capture / privacy      [ / ]     Scrub history')
            for i, pair in enumerate(guides):
                self.text(pair, 26, 136 + i * 42, 24, PAPER)
            self.text('Exit closes only this display.', 25, 352, 23)
        elif ui.dialog == 'actions':
            self.text('CAPTURE CONTROL', 25, 91, 28, PAPER)
            for i, item in enumerate(ui.actions):
                y = 155 + 58 * i
                if i == ui.choice:
                    self.slash(20, y - 24, 588, 48, 10, LIME)
                label = ACTIONS[item]
                if item == 'resume' and ui.badge == 'SD ERR':
                    label = 'Recheck storage and resume'
                self.text(label, 45, y, 30, INK if i == ui.choice else PAPER)
            note = 'Confirmation unlocks setup only.' if ui.state.get('can_confirm') else 'Recording can resume only when parked.'
            self.text('Single pass  /  This pair cannot resume.' if ui.pair else note, 25, 351, 22)
        elif ui.dialog == 'rate':
            rate = RATES[ui.choice]
            self.message('GPS RATE', f'{rate} Hz' if isinstance(rate, int) else rate,
                         'Applies to the next recording in this core.')
        else:
            privacy = ui.dialog == 'privacy'
            self.message('ENTER PRIVACY?' if privacy else 'EMERGENCY STOP?',
                         'End capture and hide all readings.' if privacy else 'End this recording. Gauges stay live.',
                         'Hold for 0.8 s to confirm. Release to reset.')
            fraction = 0 if ui.held is None else min(1, (now - ui.held) / HOLD)
            self.line(82, 318, 558, 318, RULE, 10)
            if fraction > 0:
                self.line(82, 318, round(82 + 476 * fraction), 318, AMBER if privacy else BAD, 10)
