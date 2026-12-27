# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Allowlisted measurements only. Never copy free text, permissions, or declared lap results."""

import csv
from decimal import Decimal
import io
import json
import re

from .export import _FIELDS


_SECONDS = re.compile(r'([0-9]{1,10})(?:\.([0-9]{1,9}))?')
_SPEED = {'m/s': Decimal('3.6'), 'mph': Decimal('1.609344'), 'km/h': Decimal(1)}
_RACE = {'latitude': ('lat_deg', 'deg'), 'longitude': ('lon_deg', 'deg'),
         'speed': ('speed_kmh', 'km/h'), 'bearing': ('heading_deg', 'deg'),
         'satellites': ('satellites', 'sats'), 'rpm': ('rpm', 'rpm')}


def _counter(text):
    if not text.isascii() or not text.isdecimal() or len(text) > 19:
        raise ValueError('expected integer counter')
    return int(text)


def _seconds(text):
    match = _SECONDS.fullmatch(text)
    if not match:
        raise ValueError('expected seconds to nanosecond precision')
    return int(match[1]) * 1_000_000_000 + int((match[2] or '').ljust(9, '0'))


def _number(text):
    if not text:
        return None
    if len(text) > 64 or not text.isascii() or '_' in text:
        raise ValueError('invalid numeric field')
    return int(text) if text.isdecimal() else float(text)


def _race_columns(names, units, sources):
    if (names[:4] != ['timestamp', 'fragment_id', 'lap_number', 'elapsed_time']
            or units[:4] != ['unix time', '', '', 's'] or sources[:4] != ['', '', '', '']
            or len(names) != len(units) or len(names) != len(sources)):
        raise ValueError('invalid RaceChrono clock or header')
    columns = {}
    for i, name in enumerate(names[4:], 4):
        if name not in _RACE:
            continue
        match = re.fullmatch(r'([0-9]{1,8}): (gps|obd|canbus)', sources[i])
        if not match or (match[2] == 'gps') != (name != 'rpm'):
            continue  # In particular, never substitute calc speed for GPS speed.
        device = ('gps-' if match[2] == 'gps' else 'obd-') + match[1]
        channel, expected = _RACE[name]
        if ((device, channel) in columns or
                (units[i] not in _SPEED if name == 'speed' else units[i] != expected)):
            raise ValueError('ambiguous channel or unknown unit')
        columns[device, channel] = i, units[i], 'count' if name == 'satellites' else expected
    devices = {device for device, _ in columns if device.startswith('gps-')}
    if not devices or any((device, name) not in columns for device in devices for name in ('lat_deg', 'lon_deg')):
        raise ValueError('expected GPS coordinate columns')
    return columns


def _race_rows(rows, names, columns):
    start = None
    previous = 0
    for seq, fields in enumerate(rows, 1):
        if len(fields) != len(names):
            raise ValueError('invalid RaceChrono row width')
        stamp = _seconds(fields[0])
        if stamp < previous:
            raise ValueError('regressed source timestamp')
        previous = stamp
        if start is None:
            start = stamp
        epoch = _counter(fields[1])
        elapsed = _seconds(fields[3])
        for (device, channel), (index, source_unit, unit) in columns.items():
            value = original = _number(fields[index])
            if channel == 'speed_kmh' and value is not None:
                value = float(Decimal(str(original)) * _SPEED[source_unit])
            yield {'device': device, 'epoch': epoch, 'seq': seq, 't_ns': stamp - start,
                   'elapsed_ns': elapsed, 'source_utc_ns': stamp, 'rx_ns': None, 'gps_utc_ns': None,
                   'channel': channel, 'unit': unit, 'value': value,
                   'quality': 'missing' if value is None else 'valid', 'source_value': original,
                   'source_unit': source_unit}


def _glt_rows(rows):
    for fields in rows:
        row = dict(zip(_FIELDS, fields, strict=True))
        for key in ('epoch', 'seq', 't_ns', 'rx_ns'):
            row[key] = _counter(row[key])
        row['gps_utc_ns'] = _counter(row['gps_utc_ns']) if row['gps_utc_ns'] else None
        row['value'] = _number(row['value'])
        yield row


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate key')
    return result


def _document(text, api, session):
    doc = json.loads(text, object_pairs_hook=_unique)
    if not isinstance(doc, dict) or not isinstance(doc.get('samples'), list):
        raise ValueError('expected recording')
    schema, origin = doc.get('schema'), doc.get('origin')
    if schema == 'glt.device-recording/1':
        if api != 'device' or doc.get('session') != session:
            raise PermissionError('device assignment required')
        if (doc.get('state') != 'closed' or origin not in ('measured', 'synthetic')
                or type(doc['session']['revision']) is not int):
            raise ValueError('expected finalized recording')
    elif api != 'user':
        raise PermissionError('user import required')
    elif schema != 'glt.export/1' or origin != 'synthetic':
        raise ValueError('unsupported export')
    revision = doc.get('setup_revision')
    if revision is not None and (type(revision) is not int or not 0 < revision < 2**63):
        raise ValueError('invalid setup revision')
    return {'format': schema, 'source_origin': origin, 'setup_revision': revision}, doc['samples']


def decode(payload, api, session):
    text = payload.decode('utf-8-sig')
    if text.lstrip().startswith('{'):
        return _document(text, api, session)
    if api != 'user':
        raise PermissionError('user import required')
    rows = csv.reader(io.StringIO(text, newline=''), strict=True)
    first = next(rows, [])
    if tuple(first) == _FIELDS:
        # CSV carries no origin, setup or lap evidence. This is the synthetic export layout.
        return {'format': 'glt.samples.csv/1', 'source_origin': 'unknown'}, _glt_rows(rows)
    if (not first or not first[0].startswith('This file is created using RaceChrono ')
            or next(rows, []) != ['Format', '3']):
        raise ValueError('unrecognized file')
    for names in rows:
        if names and names[0] == 'timestamp':
            columns = _race_columns(names, next(rows, []), next(rows, []))
            return {'format': 'racechrono.csv/3', 'source_origin': 'unknown',
                    'ignored_columns': len(names) - len(columns) - 3}, _race_rows(rows, names, columns)
    raise ValueError('missing RaceChrono headers')
