# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""What a car says over OBD in the services that only read (SAE J1979 / ISO 15031-5): each value with its unit,
its Japanese name and how its bytes are read, the trouble codes and the texts. Formulas as published by
OBDb (github.com/OBDb/SAEJ1979) and in Wikipedia's "OBD-II PIDs", both CC BY-SA 4.0 (see NOTICE), checked against
each other. Names and units are those of KISEKI Web. Nothing here talks to a car, and nothing of pygame or Bluetooth
is imported.
"""
import re
from typing import NamedTuple


DRIVE, AIR, FUEL, HEAT, EXHAUST, POWER, COUNT, STATE = (
    '走り', '空気と過給', '燃料', '温度', '排気', '電気', '距離と時間', '状態')
GROUPS = DRIVE, AIR, FUEL, HEAT, EXHAUST, POWER, COUNT, STATE
# Seconds between two readings of a PID. ONCE: it cannot change while the car is on.
FLOW, QUICK, OFTEN, SLOW, LEVEL, RARE, ONCE = .25, .5, 1, 10, 30, 300, 0


class Value(NamedTuple):
    unit: str
    label: str
    group: str


class Part(NamedTuple):
    """One value in a PID's data: `size` bytes from `at`, × times + plus, rounded to `digits`."""
    name: str
    at: int = 0
    size: int = 1
    times: float = 1
    plus: float = 0
    digits: int = 0
    bit: int = -1         # The bit of the first byte that says the car has it. -1: it always does.
    signed: bool = False
    none: int | None = None  # The raw number that stands for no value.


_PCT, _TRIM = 100 / 255, 100 / 128
VALUES = {}  # {name: Value}, those of the gauges too.
PARTS = {}   # {PID: (Part, ...)}
EVERY = {}   # {PID: seconds}
LENGTHS = {}  # {PID: the lengths of its data that can be read}


def _pid(pid, every, group, *values, lengths=None):
    """`values`: (Part, unit, label)."""
    PARTS[pid], EVERY[pid] = tuple(part for part, _, _ in values), every
    LENGTHS[pid] = lengths or (max(part.at + part.size for part in PARTS[pid]),)
    for part, unit, label in values:
        VALUES.setdefault(part.name, Value(unit, label, group))


def _percent(name, label, at=0, bit=-1):
    return Part(name, at, 1, _PCT, 0, 1, bit), '%', label


def _trim(name, label, at=0, none=None):
    return Part(name, at, 1, _TRIM, -100, 2, none=none), '%', label


def _degrees(name, label, at=0, bit=-1):
    return Part(name, at, 1, 1, -40, bit=bit), '°C', label


def _word(name, unit, label, at=0, times=1, digits=0, bit=-1, plus=0, signed=False):
    return Part(name, at, 2, times, plus, digits, bit, signed), unit, label


# The gauges' own (dm_obd reads and records them): here for their names and units.
for _name, _value in {
        'speed_kmh': ('km/h', '車速', DRIVE), 'rpm': ('rpm', 'エンジン回転数', DRIVE),
        'throttle_pct': ('%', 'スロットル開度', DRIVE), 'map_kpa': ('kPa', '吸気圧（絶対圧）', AIR),
        'baro_kpa': ('kPa', '大気圧', AIR), 'coolant_c': ('°C', '水温', HEAT), 'oil_c': ('°C', '油温', HEAT),
        'intake_c': ('°C', '吸気温', HEAT), 'voltage_v': ('V', '電圧（ECU）', POWER)}.items():
    VALUES[_name] = Value(*_value)
GAUGES = tuple(VALUES)

_pid(0x03, OFTEN, STATE, (Part('fuel_system1'), 'code', '燃料制御の状態 1'),
     (Part('fuel_system2', 1), 'code', '燃料制御の状態 2'))
_pid(0x04, QUICK, DRIVE, _percent('load_pct', 'エンジン負荷'))
# A second byte (bank 3 or 4) only from cars with four banks, those that list PID 1D (Reader).
for _at, (_kind, _what) in enumerate((('stft', '短期'), ('ltft', '長期'))):
    _pid(0x06 + _at, OFTEN, FUEL, _trim(f'{_kind}_pct', f'燃料補正（{_what}）'),
         _trim(f'{_kind}3_pct', f'燃料補正（{_what}）バンク 3', 1), lengths=(1, 2))
    _pid(0x08 + _at, OFTEN, FUEL, _trim(f'{_kind}2_pct', f'燃料補正（{_what}）バンク 2'),
         _trim(f'{_kind}4_pct', f'燃料補正（{_what}）バンク 4', 1), lengths=(1, 2))
    for _bank in (1, 2):
        _pid(0x53 + 2 * _bank + _at, SLOW, FUEL,
             _trim(f'{_kind}_o2b{_bank}_pct', f'後段 O2 の補正（{_what}）バンク {_bank}'),
             _trim(f'{_kind}_o2b{_bank + 2}_pct', f'後段 O2 の補正（{_what}）バンク {_bank + 2}', 1), lengths=(2, 1))
_FOUR_BANKS = (0x06, 0x07, 0x08, 0x09, 0x55, 0x56, 0x57, 0x58)
_pid(0x0A, OFTEN, FUEL, (Part('fuel_pressure_kpa', times=3), 'kPa', '燃圧'))
_pid(0x0E, QUICK, DRIVE, (Part('timing_deg', times=.5, plus=-64, digits=1), 'deg', '点火時期（上死点前）'))
_pid(0x10, FLOW, AIR, _word('maf_gps', 'g/s', '空気量', times=.01, digits=2))
_pid(0x12, SLOW, STATE, (Part('secondary_air'), 'code', '二次空気の状態'))
_pid(0x13, ONCE, STATE, (Part('o2_layout'), 'code', 'O2 センサーの配置'))
for _n in range(1, 9):
    _o2 = f'O2 センサー {_n} の'
    _pid(0x13 + _n, OFTEN, EXHAUST, (Part(f'o2s{_n}_v', times=.005, digits=3), 'V', _o2 + '電圧'),
         _trim(f'o2s{_n}_trim_pct', _o2 + '補正', 1, none=0xFF))
    _pid(0x23 + _n, OFTEN, EXHAUST, _word(f'o2s{_n}_lambda', '1', _o2 + ' λ', times=2 / 65536, digits=4),
         _word(f'o2s{_n}_wide_v', 'V', _o2 + '電圧（広域）', 2, 8 / 65536, 4))
    _pid(0x33 + _n, OFTEN, EXHAUST, _word(f'o2s{_n}_lambda', '1', _o2 + ' λ', times=2 / 65536, digits=4),
         _word(f'o2s{_n}_ma', 'mA', _o2 + '電流', 2, 1 / 256, 3, plus=-128))
_pid(0x1C, ONCE, STATE, (Part('obd_standard'), 'code', 'OBD の規格'))
_pid(0x1D, ONCE, STATE, (Part('o2_layout4'), 'code', 'O2 センサーの配置（4 バンク）'))
_pid(0x1E, SLOW, STATE, (Part('power_takeoff'), 'code', '補助動力の状態'))
_pid(0x1F, LEVEL, COUNT, _word('engine_run_s', 's', '始動からの時間'))
_pid(0x21, RARE, COUNT, _word('mil_distance_km', 'km', '警告灯が点いてからの距離'))
_pid(0x22, QUICK, FUEL, _word('rail_vacuum_kpa', 'kPa', '燃料レール圧（吸気圧との差）', times=.079, digits=3))
_pid(0x23, QUICK, FUEL, _word('rail_gauge_kpa', 'kPa', '燃料レール圧', times=10))
_pid(0x2C, OFTEN, AIR, _percent('egr_command_pct', 'EGR（指令）'))
_pid(0x2D, OFTEN, AIR, _trim('egr_error_pct', 'EGR の誤差'))
_pid(0x2E, OFTEN, FUEL, _percent('purge_pct', 'キャニスターパージ'))
_pid(0x2F, LEVEL, FUEL, _percent('fuel_level_pct', '燃料計'))
_pid(0x30, RARE, COUNT, (Part('clear_warmups'), 'count', '故障コードを消してからの暖機の回数'))
_pid(0x31, RARE, COUNT, _word('clear_distance_km', 'km', '故障コードを消してからの距離'))
_pid(0x32, SLOW, FUEL, _word('evap_pa', 'Pa', '燃料蒸気の圧力', times=.25, digits=2, signed=True))
for _at, _place in enumerate(('1-1', '2-1', '1-2', '2-2')):
    _pid(0x3C + _at, SLOW, EXHAUST, _word(f'catalyst_b{_place[0]}s{_place[2]}_c', '°C', f'触媒の温度 {_place}',
                                          times=.1, digits=1, plus=-40))
_pid(0x43, QUICK, DRIVE, _word('load_abs_pct', '%', 'エンジン負荷（絶対値）', times=_PCT, digits=1))
_pid(0x44, QUICK, FUEL, _word('equivalence_ratio', '1', '空燃比の指令値 λ', times=2 / 65536, digits=4))
_pid(0x45, QUICK, DRIVE, _percent('throttle_rel_pct', 'スロットル開度（相対）'))
_pid(0x46, SLOW, HEAT, _degrees('ambient_c', '外気温'))
_pid(0x47, QUICK, DRIVE, _percent('throttle_b_pct', 'スロットル開度 B'))
_pid(0x48, QUICK, DRIVE, _percent('throttle_c_pct', 'スロットル開度 C'))
for _at, _which in enumerate('def'):
    _pid(0x49 + _at, QUICK, DRIVE, _percent(f'pedal_{_which}_pct', f'アクセルペダル {_which.upper()}'))
_pid(0x4C, QUICK, DRIVE, _percent('throttle_command_pct', 'スロットル開度（指令）'))
_pid(0x4D, RARE, COUNT, _word('mil_time_min', 'min', '警告灯が点いてからの時間'))
_pid(0x4E, RARE, COUNT, _word('clear_time_min', 'min', '故障コードを消してからの時間'))
_pid(0x51, ONCE, STATE, (Part('fuel_type'), 'code', '燃料の種類'))
_pid(0x52, RARE, FUEL, _percent('ethanol_pct', 'エタノールの割合'))
_pid(0x53, SLOW, FUEL, _word('evap_abs_kpa', 'kPa', '燃料蒸気の圧力（絶対圧）', times=.005, digits=3))
_pid(0x54, SLOW, FUEL, _word('evap_wide_pa', 'Pa', '燃料蒸気の圧力（広域）', signed=True))
_pid(0x59, QUICK, FUEL, _word('rail_abs_kpa', 'kPa', '燃料レール圧（絶対圧）', times=10))
_pid(0x5A, QUICK, DRIVE, _percent('pedal_rel_pct', 'アクセルペダル（相対）'))
_pid(0x5B, LEVEL, POWER, _percent('hybrid_battery_pct', '駆動用電池の残量'))
_pid(0x5D, QUICK, FUEL, _word('injection_deg', 'deg', '燃料の噴射時期', times=1 / 128, digits=3, plus=-210))
# Up to 3212.75 by the standard: above, no reading.
_pid(0x5E, FLOW, FUEL, (Part('fuel_rate_lph', 0, 2, .05, digits=2, none=0xFFFF), 'L/h', '燃料流量'))
_pid(0x5F, ONCE, STATE, (Part('emission_standard'), 'code', '排ガス規制'))
_pid(0x61, QUICK, DRIVE, (Part('torque_demand_pct', plus=-125), '%', 'トルク（運転者の要求）'))
_pid(0x62, QUICK, DRIVE, (Part('torque_pct', plus=-125), '%', 'トルク（実際）'))
_pid(0x63, ONCE, DRIVE, _word('torque_ref_nm', 'Nm', '基準トルク'))
_pid(0x64, ONCE, DRIVE, *((Part(f'torque_point{n}_pct', n - 1, plus=-125), '%', f'トルク（基準点 {n}）')
                          for n in range(1, 6)))
_pid(0x66, FLOW, AIR, _word('maf_a_gps', 'g/s', '空気量 A', 1, 1 / 32, 2, 0),
     _word('maf_b_gps', 'g/s', '空気量 B', 3, 1 / 32, 2, 1))
_pid(0x67, SLOW, HEAT, *(_degrees(f'coolant{n}_c', f'水温センサー {n}', n, n - 1) for n in (1, 2)))
_pid(0x68, SLOW, HEAT, *(_degrees(f'intake_b{b}s{n}_c', f'吸気温センサー {b}-{n}', 3 * b + n - 3, 3 * b + n - 4)
                         for b in (1, 2) for n in (1, 2, 3)), lengths=(7, 3))
_pid(0x70, OFTEN, AIR, _word('boost_command_a_kpa', 'kPa', '過給圧（指令）A', 1, 1 / 32, 2, 0),
     _word('boost_a_kpa', 'kPa', '過給圧 A', 3, 1 / 32, 2, 1),
     _word('boost_command_b_kpa', 'kPa', '過給圧（指令）B', 5, 1 / 32, 2, 3),
     _word('boost_b_kpa', 'kPa', '過給圧 B', 7, 1 / 32, 2, 4), lengths=(10,))
_pid(0x72, OFTEN, AIR, _percent('wastegate_command_a_pct', 'ウェイストゲート（指令）A', 1, 0),
     _percent('wastegate_a_pct', 'ウェイストゲート A', 2, 1),
     _percent('wastegate_command_b_pct', 'ウェイストゲート（指令）B', 3, 2),
     _percent('wastegate_b_pct', 'ウェイストゲート B', 4, 3))
_pid(0x77, SLOW, HEAT, *(_degrees(f'charge_b{b}s{n}_c', f'インタークーラー後の温度 {b}-{n}', 2 * b + n - 2, 2 * b + n - 3)
                         for b in (1, 2) for n in (1, 2)))
for _bank in (1, 2):
    _pid(0x77 + _bank, OFTEN, EXHAUST, *(_word(f'exhaust_b{_bank}s{n}_c', '°C', f'排気温 {_bank}-{n}', 2 * n - 1, .1, 1,
                                               n - 1, -40) for n in range(1, 5)))
_pid(0x8E, QUICK, DRIVE, (Part('torque_friction_pct', plus=-125), '%', 'トルク（摩擦）'))
_pid(0x9D, FLOW, FUEL, _word('fuel_rate_gps', 'g/s', '燃料流量（質量）', 0, .02, 2),
     _word('fuel_rate_car_gps', 'g/s', '燃料流量（車全体）', 2, .02, 2))
_pid(0xA2, QUICK, FUEL, _word('fuel_mg_stroke', 'mg', '1 行程の燃料', times=1 / 32, digits=2))
_pid(0xA4, QUICK, DRIVE, _word('gear_ratio', '1', '変速比', 2, .001, 3, 1))
_pid(0xA6, RARE, COUNT, (Part('odometer_km', 0, 4, .1, digits=1), 'km', 'オドメーター'))

# Not values, but noted all the same: the PIDs that give texts, and those whose bytes scale others.
READINESS, FREEZE, CYCLE, LIMITS, AIR_LIMIT = 0x01, 0x02, 0x41, 0x4F, 0x50
EVERY.update(dict.fromkeys((READINESS, FREEZE, CYCLE, LIMITS, AIR_LIMIT), ONCE))
LENGTHS.update({READINESS: (4,), FREEZE: (2,), CYCLE: (4,), LIMITS: (4,), AIR_LIMIT: (4,)})
# What the fuel is worked out from: these come before the others where there is no room for all.
PRESSING = frozenset((0x10, 0x43, 0x44, 0x5E, 0x66, 0x9D))
_NAMELESS = SLOW  # Seconds between two readings of a PID without a name here: kept as its bytes.

SUPPORTED = 'supported_pids'
TEXTS = {SUPPORTED: '対応している PID', 'dtc_stored': '故障コード（確定）', 'dtc_pending': '故障コード（保留）',
         'dtc_permanent': '故障コード（永久）', 'dtc_freeze': '故障コード（凍結データ）', 'monitors': '自己診断の状態',
         'monitors_cycle': '自己診断の状態（今回の走行）', 'calibration_ids': '制御プログラムの番号', 'ecu_names': 'ECU の名前'}
RAW = 'raw'
# Of the file beside a run (dm_recording), after the time: the bytes, the texts, then the values, those read
# most often first: the blank end of a row is left out.
COLUMNS = (RAW, *TEXTS, *dict.fromkeys(part.name for pid in sorted(PARTS, key=lambda pid: (EVERY[pid] or 1e9, pid))
                                       for part in PARTS[pid]))
_INDEX = {name: i for i, name in enumerate(COLUMNS)}
UNITS = {name: VALUES[name].unit for name in COLUMNS if name in VALUES}
_LASTING = {*TEXTS, *(part.name for pid, parts in PARTS.items() if EVERY[pid] == ONCE for part in parts)}
_LASTING_PIDS = {f'01{pid:02X}' for pid, every in EVERY.items() if every == ONCE}

# Services asked once a connection: {command: text column}. Never 09 02, the VIN: it names the car, and its owner.
INFO, CALIBRATIONS, ECU_NAMES = '0900', '0904', '090A'
SERVICES = {'03': 'dtc_stored', '07': 'dtc_pending', '0A': 'dtc_permanent', INFO: None,
            CALIBRATIONS: 'calibration_ids', ECU_NAMES: 'ecu_names'}
_VIN = re.compile(r'[A-HJ-NPR-Z0-9]{17}')


_DIGITS = {'%': 1, 'V': 2, 'mA': 2, 'g/s': 2, 'L/h': 2, '1': 3, 'deg': 1, 'mg': 1}
_SYSTEM = {0: '停止中', 1: '暖機前（補正なし）', 2: '補正中', 4: '高負荷・減速（補正なし）', 8: '故障（補正なし）', 16: '補正中（故障あり）'}
_CODES = {
    'fuel_system1': _SYSTEM, 'fuel_system2': _SYSTEM,
    'fuel_type': {1: 'ガソリン', 2: 'メタノール', 3: 'エタノール', 4: '軽油', 5: 'LPG', 6: 'CNG', 7: 'プロパン', 8: '電気',
                  17: 'ガソリン＋電気', 18: 'エタノール＋電気', 19: '軽油＋電気'},
    'obd_standard': {1: 'OBD-II (CARB)', 2: 'OBD (EPA)', 3: 'OBD / OBD-II', 4: 'OBD-I', 5: 'なし', 6: 'EOBD',
                     7: 'EOBD / OBD-II', 8: 'EOBD / OBD', 9: 'EOBD / OBD / OBD-II', 10: 'JOBD', 11: 'JOBD / OBD-II',
                     12: 'JOBD / EOBD', 13: 'JOBD / EOBD / OBD-II'},
}


def shown(name, value):
    """A value or a text in words, its unit apart: ('12.5', '%')."""
    if name in VALUES:
        unit = VALUES[name].unit
        if unit == 'code':
            return _CODES.get(name, {}).get(value, str(value)), ''
        text = str(value) if type(value) is int else f'{value:.{_DIGITS.get(unit, 0)}f}'
        return text, {'1': '', 'count': '回', 's': '秒', 'min': '分', 'deg': '°'}.get(unit, unit)
    if name == SUPPORTED:
        listed = value.split()
        return f'{sum(len(pid) == 2 for pid in listed)} 個', ''
    if name in ('monitors', 'monitors_cycle'):
        lamp, common, has, open_ = bytes.fromhex(value)
        # Of the common tests bits 0-2 say which there are and 4-6 which are not done; of the others a byte each.
        left = (common & common >> 4 & 7).bit_count() + (has & open_).bit_count()
        left = f'未完了 {left} 件' if left else 'すべて完了'
        return (left if name == 'monitors_cycle' else f'警告灯 {"点灯" if lamp & 0x80 else "消灯"}・{left}'), ''
    words = value.split()
    if value == 'none':
        return 'なし', ''
    if len(words) > 4 or len(value) > 24:
        return f'{words[0]} ほか {len(words) - 1} 件', ''
    return value, ''


def names(listed):
    """The columns that a car listing these PIDs (the text of SUPPORTED) may give, or None where part of it is unknown."""
    if '?' in listed:
        return None
    return {part.name for pid in listed.split() if len(pid) == 2 for part in PARTS.get(int(pid, 16), ())}


def every(pid):
    return EVERY.get(pid, _NAMELESS)


def row(values, raw=''):
    """The cells of COLUMNS, without the blank ones at the end."""
    cells = [''] * (1 + max((_INDEX[name] for name in values), default=0))
    cells[0] = raw
    for name, value in values.items():
        cells[_INDEX[name]] = value
    return cells


def lasting(values, raw):
    """Of a reading what holds for the whole connection: every file of a run begins with it."""
    return ({name: value for name, value in values.items() if name in _LASTING},
            ' '.join(token for token in raw.split() if token[:4] in _LASTING_PIDS or token[:2] != '01'))


def token(request, data):
    """The bytes a request was answered with, as noted: `010E:80`."""
    return f'{request}:{data.hex().upper()}'


def undecoded(raw):
    """{(channel, unit): number} of the PIDs in a `raw` cell that have no name here, as KISEKI Web takes them: pieces of
    at most six bytes, `pid_6a` and `pid_6a_6`, each one whole number."""
    found = {}
    for word in raw.split():
        request, _, data = word.partition(':')
        pid = int(request[2:4] or '0', 16)
        if request[:2] != '01' or pid in PARTS or pid in (READINESS, FREEZE, CYCLE) or not pid % 0x20:
            continue
        data = bytes.fromhex(data)
        for at in range(0, len(data), 6):
            piece = data[at:at + 6]
            found[f'pid_{pid:02x}' + (f'_{at}' if at else ''), f'bytes/{len(piece)}'] = int.from_bytes(piece)
    return found


def codes(data):
    """The trouble codes in pairs of bytes, 0 being none: `P0301`."""
    pairs = (data[i:i + 2] for i in range(0, len(data) - 1, 2))
    return [f'{"PCBU"[high >> 6]}{high >> 4 & 3}{high & 15:X}{low:02X}' for high, low in pairs if high or low]


def service(command, messages):
    """(text, raw) of the ECUs' messages for a request of SERVICES; text None: no answer of its kind. INFO: the text is the
    commands its bitmap allows."""
    kind = bytes.fromhex(command)
    answers = [m[len(kind):] for m in messages if m[:1] == bytes((kind[0] + 0x40,)) and m[1:len(kind)] == kind[1:]]
    if not answers:
        return None, ''
    raw = ' '.join(token(command, data) for data in answers)
    if len(kind) == 1:
        # On CAN the number of codes comes first; older cars send three pairs a message, filled up with zeros.
        found = [code for data in answers for code in codes(data[1:] if len(data) % 2 else data)]
        return ' '.join(dict.fromkeys(found)) or 'none', raw
    if command == INFO:
        # Older cars put the number of the message first.
        masks = [int.from_bytes(data[-4:]) for data in answers if len(data) in (4, 5)]
        return ' '.join(c for c in (CALIBRATIONS, ECU_NAMES) if any(m >> (32 - int(c[2:], 16)) & 1 for m in masks)), raw
    size = 16 if command == CALIBRATIONS else 20
    if all(len(data) == 5 for data in answers):  # Older cars: four letters a message, each with its number.
        answers = [b'\1' + b''.join(data[1:] for data in sorted(answers))]
    texts = [re.sub(r'[^A-Za-z0-9._/+-]+', '_', data[at:at + size].decode('ascii', 'replace').replace('\0', '').strip())
             for data in answers for at in range(1, len(data), size)]
    if any(map(_VIN.search, texts)):
        return 'none', ''  # Whatever it is doing here.
    return ' '.join(dict.fromkeys(filter(None, texts))) or 'none', raw


class Reader:
    """Reads the bytes of a car that lists `pids`. What scales others (LIMITS, AIR_LIMIT) is asked first: until settle()
    or its bytes, the values that depend on it are left out (their bytes are noted)."""

    def __init__(self, pids):
        self._parts = {}
        self.waiting = {pid for pid in (LIMITS, AIR_LIMIT) if pid in pids}
        for pid in pids:
            parts = PARTS.get(pid, ())
            if pid in _FOUR_BANKS and 0x1D not in pids:
                parts = parts[:1]
            elif 0x24 <= pid <= 0x2B and pid + 0x10 in pids:
                parts = parts[1:]  # The same sensor says it with its current as well.
            self._parts[pid] = parts

    def settle(self, pid):
        """`pid` will not come: the standard scale."""
        self.waiting.discard(pid)

    def _scale(self, pid, data):
        self.settle(pid)
        if pid == AIR_LIMIT:
            scales = {0x10: (data[0] * 10,)}
        else:
            ratio, volts, milliamps = data[0], data[1], data[2]
            scales = {0x44: (ratio,)} | {n: (ratio, volts) for n in range(0x24, 0x2C)} \
                | {n: (ratio, milliamps) for n in range(0x34, 0x3C)}
        for scaled, limits in scales.items():
            parts = self._parts.get(scaled, ())
            # Of 24-2B the ratio may have been left out: match from the end.
            new = [part if not limit else part._replace(times=limit / (32768 if part.plus else 65535),
                                                        plus=-limit if part.plus else 0)
                   for part, limit in zip(parts, limits[len(limits) - len(parts):])]
            self._parts[scaled] = tuple(new)

    def _held(self, pid):
        return (AIR_LIMIT if pid == 0x10 else LIMITS if pid == 0x44 or 0x24 <= pid <= 0x2B or 0x34 <= pid <= 0x3B
                else None) in self.waiting

    def read(self, pid, data):
        """{column: value} of the data of one PID; {} where its length is not one that can be read."""
        if len(data) not in LENGTHS.get(pid, ()):
            return {}
        if pid in (READINESS, CYCLE):
            return {'monitors' if pid == READINESS else 'monitors_cycle': data.hex().upper()}
        if pid == FREEZE:
            return {'dtc_freeze': ' '.join(codes(data)) or 'none'}
        if pid in (LIMITS, AIR_LIMIT):
            self._scale(pid, data)
            return {}
        if self._held(pid):
            return {}
        found = {}
        for part in self._parts.get(pid, ()):
            if part.at + part.size > len(data) or part.bit >= 0 and not data[0] >> part.bit & 1:
                continue
            number = int.from_bytes(data[part.at:part.at + part.size], signed=part.signed)
            if number != part.none:
                found[part.name] = round(number * part.times + part.plus, part.digits or None)
        return found
