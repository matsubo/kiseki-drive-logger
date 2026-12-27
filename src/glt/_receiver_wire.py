# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""RaceBox BLE rev 9 live messages and serialized Mode 01 responses only."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
import re
import struct


@dataclass(slots=True)
class Frame:
    values: dict[str, int | float | None]
    missing: dict[str, str] = field(default_factory=dict)
    utc_ns: int | None = None
    t_ns: int | None = None
    supported: set[int] | None = None
    error: str | None = None

    def invalidate(self, reason, *channels):
        for key in channels:
            self.values[key] = None
            self.missing[key] = reason


UNITS = {
    'itow_ms': 'ms', 'utc_valid': 'flag', 'fix': 'code', 'fix_flags': 'bits', 'satellites': 'count',
    'lat_deg': 'deg', 'lon_deg': 'deg', 'alt_ellipsoid_m': 'm', 'alt_msl_m': 'm', 'h_acc_m': 'm',
    'v_acc_m': 'm', 'speed_kmh': 'km/h', 'heading_deg': 'deg', 'speed_acc_kmh': 'km/h',
    'heading_acc_deg': 'deg', 'pdop': 'ratio', 'accel_x_g': 'g', 'accel_y_g': 'g', 'accel_z_g': 'g',
    'gyro_x_dps': 'deg/s', 'gyro_y_dps': 'deg/s', 'gyro_z_dps': 'deg/s', 'request_ns': 'ns', 'rtt_ns': 'ns',
    'utc_flags': 'bits', 'date_flags': 'bits', 'time_acc_ns': 'ns', 'position_flags': 'bits',
    'input_v': 'V', 'obd_pid': 'code',
}
_WEEK = 604800000
_LIVE = struct.Struct('<IH6BIi4B4i2I2i2IH2B6h')


def _utc(date, ns, validity, confirmation):
    if validity & 7 != 7 or (confirmation & 32 and confirmation & 192 != 192):
        return None
    if not -1000000000 <= ns <= 1000000000:
        return None
    try:
        delta = datetime(*date) - datetime(1970, 1, 1)
    except ValueError:  # Includes leap seconds: no unambiguous Unix timestamp.
        return None
    value = (delta.days * 86400 + delta.seconds) * 1000000000 + ns
    return value if 0 <= value < 2**63 else None


def _racebox(data):
    (tick, year, month, day, hour, minute, second, valid, time_acc, ns, fix, flags, confirmed, sv,
     lon, lat, alt, msl, hacc, vacc, speed, heading, sacc, headacc, pdop, ll, voltage,
     ax, ay, az, gx, gy, gz) = _LIVE.unpack_from(data, 6)
    utc = _utc((year, month, day, hour, minute, second), ns, valid, confirmed)
    frame = Frame({
        'itow_ms': tick, 'utc_valid': int(utc is not None), 'fix': fix, 'fix_flags': flags,
        'utc_flags': valid, 'date_flags': confirmed, 'time_acc_ns': time_acc,
        'position_flags': ll, 'input_v': voltage / 10,
        'satellites': sv, 'lon_deg': lon / 1e7, 'lat_deg': lat / 1e7, 'alt_ellipsoid_m': alt / 1000,
        'alt_msl_m': msl / 1000, 'h_acc_m': hacc / 1000, 'v_acc_m': vacc / 1000,
        'speed_kmh': speed * .0036, 'heading_deg': heading / 1e5, 'speed_acc_kmh': sacc * .0036,
        'heading_acc_deg': headacc / 1e5, 'pdop': pdop / 100,
        'accel_x_g': ax / 1000, 'accel_y_g': ay / 1000, 'accel_z_g': az / 1000,
        'gyro_x_dps': gx / 100, 'gyro_y_dps': gy / 100, 'gyro_z_dps': gz / 100,
    }, utc_ns=utc)
    if tick >= _WEEK:
        frame.invalidate('invalid', 'itow_ms')
    position = ('lat_deg', 'lon_deg', 'alt_ellipsoid_m', 'alt_msl_m')
    if fix != 3 or not flags & 1:
        frame.error = 'no_fix'
        frame.invalidate('no_fix', *position, 'speed_kmh', 'heading_deg', 'h_acc_m', 'v_acc_m',
                         'speed_acc_kmh', 'heading_acc_deg', 'pdop')
    else:
        if ll & 1 or abs(lat) > 900000000 or abs(lon) > 1800000000:
            frame.invalidate('invalid', *position)
        if speed < 0:
            frame.invalidate('invalid', 'speed_kmh')
        if not flags & 32 or not 0 <= heading < 36000000:
            frame.invalidate('invalid', 'heading_deg')
    return frame


class RaceBox:
    """Consume arbitrary notification fragments, retaining at most one incomplete packet."""

    def __init__(self):
        self._buf = bytearray()
        self.errors = Counter()

    def feed(self, chunk):
        buf = self._buf
        buf.extend(chunk)
        while buf:
            start = buf.find(b'\xb5\x62')
            if start == -1:
                start = len(buf) - int(buf[-1] == 0xb5)
            if start:
                del buf[:start]
                self.errors['noise_bytes'] += start
            if len(buf) < 6:
                break
            size = buf[4] | buf[5] << 8
            live = buf[2] == 255 and buf[3] == 1
            if size > 504 or (live and size != 80):
                self.errors['length'] += 1
                del buf[:2]
                continue
            end = 8 + size
            if len(buf) < end:
                break
            a = b = 0
            for i in range(2, end - 2):
                a += buf[i]
                b += a
            if (a & 255, b & 255) != (buf[end - 2], buf[end - 1]):
                self.errors['checksum'] += 1
                del buf[:2]
                continue
            if live:
                yield _racebox(buf)
            del buf[:end]


# PID -> scalar, unit, response bytes, divisor, offset. Wideband PIDs also
# carry voltage/current; only the first word is the equivalence ratio.
PIDS = {
    0x04: ('load_pct', '%', 1, 2.55, 0), 0x05: ('coolant_c', '°C', 1, 1, -40),
    0x0B: ('map_kpa', 'kPa', 1, 1, 0), 0x0C: ('rpm', 'rpm', 2, 4, 0),
    0x0D: ('speed_kmh', 'km/h', 1, 1, 0), 0x0E: ('timing_deg', 'deg', 1, 2, -64),
    0x0F: ('intake_c', '°C', 1, 1, -40), 0x10: ('maf_gps', 'g/s', 2, 100, 0),
    0x11: ('throttle_pct', '%', 1, 2.55, 0), 0x2F: ('fuel_pct', '%', 1, 2.55, 0),
    0x33: ('baro_kpa', 'kPa', 1, 1, 0), 0x42: ('ecu_v', 'V', 2, 1000, 0),
    0x44: ('lambda_commanded', 'ratio', 2, 32768, 0), 0x49: ('pedal_pct', '%', 1, 2.55, 0),
    0x4A: ('pedal_e_pct', '%', 1, 2.55, 0), 0x4B: ('pedal_f_pct', '%', 1, 2.55, 0),
    0x5C: ('oil_c', '°C', 1, 1, -40), 0x5E: ('fuel_lph', 'L/h', 2, 20, 0),
    **{base + i: (f'lambda_{i + 1}', 'ratio', 4, 32768, 0) for base in (0x24, 0x34) for i in range(8)},
}
UNITS.update((key, unit) for key, unit, *_ in PIDS.values())
MAPS = (0, 32, 64)
_ERRORS = {'NODATA': 'no_ecu', 'UNABLETOCONNECT': 'no_ecu', 'CANERROR': 'no_ecu',
           'BUSERROR': 'no_ecu', 'BUSINIT:ERROR': 'no_ecu', 'STOPPED': 'adapter_error',
           '?': 'adapter_error', 'ERROR': 'adapter_error', 'BUFFERFULL': 'overflow'}


def _response(line):
    """Headerless or a single CAN frame with source ID and PCI length."""
    if not re.fullmatch('[0-9A-F]+', line):
        return None, b''
    header = None
    if len(line) % 2:
        header, line = line[:3], line[3:]
    elif line.startswith('18DA'):
        header, line = line[:8], line[8:]
    data = bytes.fromhex(line)
    if header and data:
        size = data[0]
        if not 2 <= size <= 7 or len(data) not in (size + 1, 8):
            return None, b''
        data = data[1:1 + size]
    return header, data


class OBDLink:
    """One outstanding read. A prompt, not a line ending, completes a response."""

    def __init__(self):
        self._buf = bytearray()
        self._source = None
        self._overflow = False
        self.pending = None

    def begin(self, pid, request_ns):
        if self.pending is not None or type(pid) is not int or (pid not in PIDS and pid not in MAPS):
            raise ValueError('invalid or overlapping request')
        self.pending = (pid, request_ns)
        return f'01{pid:02X}\r'.encode('ascii')

    def feed(self, chunk, rx_ns):
        if self.pending is None:
            raise ValueError('unsolicited response')
        self._overflow |= len(self._buf) + len(chunk) > 2048
        if not self._overflow:
            self._buf.extend(chunk)
        if b'>' not in chunk:
            return None
        if self._overflow:
            return self.finish(rx_ns, 'overflow')
        raw, _, tail = self._buf.partition(b'>')
        if tail.strip() or not raw.isascii():
            return self.finish(rx_ns, 'invalid')
        pid, _ = self.pending
        echo = f'01{pid:02X}'
        lines = []
        for line in raw.decode('ascii').upper().splitlines():
            line = line.replace(' ', '').replace('\t', '').removeprefix('SEARCHING...')
            if line and line != echo:
                lines.append(line)
        if len(lines) != 1:
            return self.finish(rx_ns, 'ambiguous' if lines else 'no_ecu')
        line = lines[0]
        if line in _ERRORS:
            return self.finish(rx_ns, _ERRORS[line])
        header, data = _response(line)
        if self._source is not None and self._source != (header,):
            return self.finish(rx_ns, 'ambiguous')
        if len(data) == 3 and data[:2] == b'\x7f\x01':
            return self.finish(rx_ns, 'unsupported' if data[2] in (0x11, 0x12, 0x31) else 'negative')
        size = 4 if pid in MAPS else PIDS[pid][2]
        if len(data) != size + 2 or data[0] != 0x41 or data[1] != pid:
            return self.finish(rx_ns, 'invalid')
        self._source = (header,)
        frame = self.finish(rx_ns)
        if pid in MAPS:
            bits = int.from_bytes(data[2:], 'big')
            frame.supported = {pid + i for i in range(1, 33) if bits & (1 << (32 - i))}
        else:
            field_name, _, _, divisor, offset = PIDS[pid]
            raw = int.from_bytes(data[2:4], 'big')
            frame.values[field_name] = raw * 100 / 255 if divisor == 2.55 else raw / divisor + offset
        return frame

    def finish(self, rx_ns, error=None):
        pid, start = self.pending
        self.pending = None
        self._overflow = False
        self._buf.clear()
        frame = Frame({'request_ns': start, 'rtt_ns': rx_ns - start, 'obd_pid': pid},
                      error=error, t_ns=(start + rx_ns) // 2)
        if error and pid in PIDS:
            frame.invalidate(error, PIDS[pid][0])
        return frame
