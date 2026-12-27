# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Import or replay one authorized private recording offline. Never publish or update PBs."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import intake_report, intake_store
from ._demo import CHANNELS, MAX_GAP_NS
from ._position_export import _UNITS
from .export import _FIELDS
from .intake_formats import decode
from .intake_store import Conflict
from .recording import Sample, _identifier, _integer, _validate_sample


_SCHEMA = 'glt.intake/1'
_SAMPLE_KEYS = frozenset(_FIELDS)
_MAX_SAMPLES = 250_000
_UNITS_BY_SOURCE = {(device, key): unit for key, (device, unit) in CHANNELS.items()}
_UNITS_BY_SOURCE.update({('gps', key): unit for key, unit in _UNITS.items()})
_UNITS_BY_SOURCE.update({('gps', 'x_mm'): 'mm', ('gps', 'y_mm'): 'mm', ('obd', 'speed_kmh'): 'km/h',
                         ('imu', 'vert_g'): 'g', ('imu', 'roll_dps'): 'deg/s',
                         ('imu', 'pitch_dps'): 'deg/s', ('imu', 'yaw_dps'): 'deg/s'})


@dataclass(frozen=True, slots=True)
class Grant:
    """Issued by the trusted caller, never decoded from the recording."""
    api: str
    owner_id: str
    vehicle_id: str
    scopes: frozenset[str]


@dataclass(frozen=True, slots=True)
class Target:
    owner_id: str  # Recording custodian, not necessarily driver or vehicle owner.
    session_id: str
    vehicle_id: str
    revision: int = 1
    driver_id: str | None = None
    vehicle_owner_id: str | None = None
    course_zone: str | None = None


def _authorize(grant, target, scope, consent):
    if (consent is not True or grant.api != scope.partition(':')[0]
            or not isinstance(grant.scopes, frozenset) or scope not in grant.scopes
            or grant.owner_id != target.owner_id or grant.vehicle_id != target.vehicle_id):
        raise PermissionError('not authorized')
    if (not all(map(_identifier, (target.owner_id, target.session_id, target.vehicle_id)))
            or any(v is not None and not _identifier(v) for v in (target.driver_id, target.vehicle_owner_id))
            or not _integer(target.revision) or not target.revision):
        raise ValueError('invalid private assignment')
    if target.course_zone is not None:
        try:
            return ZoneInfo(target.course_zone)
        except (ZoneInfoNotFoundError, TypeError) as exc:
            raise ValueError('unknown course time zone') from exc


def _validate(row, race):
    if not isinstance(row, dict) or (not race and row.keys() != _SAMPLE_KEYS):
        raise ValueError('invalid sample shape')
    device, channel = row['device'], row['channel']
    if not isinstance(device, str) or not re.fullmatch(r'(gps|obd|imu)-[0-9]{1,8}', device):
        raise ValueError('unrecognized device')
    kind = device.partition('-')[0]
    if (not isinstance(channel, str) or not isinstance(row['unit'], str)
            or _UNITS_BY_SOURCE.get((kind, channel)) != row['unit']):
        raise ValueError('invalid source or unit')
    value = row['value']
    if race:
        # There is no receipt clock: this cannot become a Recorder input.
        if (not all(_integer(row[k]) for k in ('source_utc_ns', 'elapsed_ns', 't_ns', 'epoch'))
                or (value is not None and not isfinite(value))):
            raise ValueError('invalid source clock or value')
    else:
        if not _integer(row['rx_ns']):
            raise ValueError('missing receipt clock')
        sample = Sample(device, row['epoch'], row['seq'], row['t_ns'], row['rx_ns'], channel,
                        row['unit'], value, row['quality'], row['gps_utc_ns'])
        _validate_sample(sample, (device,))
    if (value is None) != (row['quality'] != 'valid'):
        raise ValueError('inconsistent quality')
    if value is not None and (
            (channel == 'lat_deg' and not -90 <= value <= 90)
            or (channel == 'lon_deg' and not -180 <= value < 180)
            or (channel == 'heading_deg' and not 0 <= value < 360)
            or (channel in ('speed_kmh', 'rpm', 'distance_m') and value < 0)
            or (channel == 'satellites' and not (0 <= value <= 999 and value == int(value)))
            or (channel == 'fix' and value not in (0, 1, 2, 3))):
        raise ValueError('invalid sensor range')
    return kind


def _breaks(a, b):
    if b['epoch'] < a['epoch']:
        raise ValueError('regressed epoch')
    if b['epoch'] != a['epoch']:
        yield 'epoch_change'
        return
    dt = b['t_ns'] - a['t_ns']
    if dt < 0 or b['seq'] <= a['seq'] or b.get('elapsed_ns', 0) < a.get('elapsed_ns', 0):
        raise ValueError('out of order or duplicate sample')
    if b['seq'] != a['seq'] + 1:
        yield 'sequence_gap'
    if b['rx_ns'] is not None and b['rx_ns'] < a['rx_ns']:
        yield 'receipt_regression'
    if (a['gps_utc_ns'] is None) != (b['gps_utc_ns'] is None):
        yield 'gps_clock_change'
    gps = dt if a['gps_utc_ns'] is None or b['gps_utc_ns'] is None else b['gps_utc_ns'] - a['gps_utc_ns']
    if min(dt, gps) <= 0:
        yield 'invalid_interval'
    if max(dt, gps) > MAX_GAP_NS:
        yield 'gap'


def _normalize(rows, race, zone):
    samples, previous, channels = [], {}, {}
    exclusions = Counter(unverified_closed_use=1)
    bad_fixes = set()
    start = None
    for row in rows:
        if len(samples) >= _MAX_SAMPLES:
            raise ValueError('recording too large')
        kind = _validate(row, race)
        key = row['device'], row['channel']
        if key in previous:
            prior = previous[key]
            breaks = list(_breaks(prior, row))
            if breaks:
                row['breaks'] = breaks
                exclusions.update(breaks)
        previous[key] = row
        counts = channels.setdefault(row['channel'], {'valid': 0, 'missing': 0})
        if row['value'] is None:
            counts['missing'] += 1
            exclusions['missing'] += 1
        else:
            counts['valid'] += 1
        if kind == 'gps':
            if row['gps_utc_ns'] is None:
                exclusions['no_gps_time'] += 1
            if row['rx_ns'] is None:
                exclusions['missing_receipt'] += 1
            if row['channel'] == 'fix' and row['value'] not in (2, 3):
                exclusions['no_fix'] += 1
                bad_fixes.add((row['device'], row['epoch'], row['seq']))
        if not samples:
            start = row.get('source_utc_ns', row['gps_utc_ns'])
        samples.append(row)
    if not samples:
        raise ValueError('empty recording')
    if bad_fixes:
        for row in samples:
            if (row['channel'] not in ('fix', 'satellites')
                    and (row['device'], row['epoch'], row['seq']) in bad_fixes):
                row['excluded'] = 'no_fix'
    day = None
    if zone is not None and start is not None:
        day = datetime.fromtimestamp(start // 1_000_000_000, zone).date().isoformat()
    return {'samples': samples, 'channels': channels, 'exclusions': exclusions, 'course_date': day}


def _receipt(record, status):
    return {'status': status, 'channels': record['channels'], 'exclusions': record['exclusions'],
            'ignored_columns': record.get('ignored_columns', 0), 'visibility': 'private',
            'pb_eligible': False, 'competition_eligible': False}


def receive(root: Path, grant: Grant, target: Target, payload: bytes, *, consent=False, schema=_SCHEMA):
    """One in-process v1 transaction. The caller supplies authorization separately from file bytes."""
    scope = 'device:submit' if grant.api == 'device' else 'user:import'
    zone = _authorize(grant, target, scope, consent)
    if schema != _SCHEMA or type(payload) is not bytes or not 0 < len(payload) <= intake_store.MAX_BYTES:
        raise ValueError('unsupported version or size')
    session = asdict(target)
    try:
        meta, rows = decode(payload, grant.api, session)
        data = _normalize(rows, meta['format'] == 'racechrono.csv/3', zone)
    except (ValueError, csv.Error, RecursionError, TypeError, OverflowError):
        raise ValueError('unsupported or malformed recording') from None
    artifact = {'schema': schema, 'origin': 'device' if grant.api == 'device' else 'file',
                'range': 'detail', 'session': session, 'source_sha256': hashlib.sha256(payload).hexdigest(),
                'visibility': 'private', 'pb_eligible': False, 'competition_eligible': False,
                'max_gap_ns': MAX_GAP_NS, **meta, **data}
    return _receipt(artifact, intake_store.store(root, target, artifact))


def import_file(root: Path, grant: Grant, target: Target, source: Path, *, consent=False):
    _authorize(grant, target, 'user:import', consent)
    return receive(root, grant, target, intake_store.read_source(source), consent=consent)


def open_private(root: Path, grant: Grant, target: Target, *, consent=False):
    """Open the original private artifact; this is not a new measurement."""
    _authorize(grant, target, 'user:read', consent)
    record = intake_store.load(root, target)
    if record['schema'] != _SCHEMA or record['session'] != asdict(target):
        raise PermissionError('assignment mismatch')
    return record


def export_review(root: Path, grant: Grant, target: Target, output: Path, *, consent=False, export_consent=False):
    """Project the authorized whole session to a new offline chart, never the source envelope."""
    _authorize(grant, target, 'user:export', export_consent)
    record = open_private(root, grant, target, consent=consent)
    intake_report.write_chart(output, record)
    return {**_receipt(record, 'replayed'), 'chart': 'created'}


def series(record, device, channel, *, epoch):
    """Replay one source/clock epoch through GLT's gap-aware analysis, not lap timing."""
    rows = (row for row in record['samples'] if row['device'] == device
            and row['channel'] == channel and row['epoch'] == epoch)
    return intake_report.build_series(rows, channel, record['max_gap_ns'])


def _available(record, epoch, t_ns):
    streams = defaultdict(list)
    for row in record['samples']:
        if row['epoch'] == epoch:
            streams[row['device'], row['channel']].append(row)
    return sorted({channel for (_, channel), rows in streams.items()
                   if intake_report.build_series(rows, channel, record['max_gap_ns']).value_at(t_ns) is not None})


def main(argv=None):
    parser = argparse.ArgumentParser(prog='glt.intake', description=__doc__, allow_abbrev=False,
                                     exit_on_error=False)
    parser.add_argument('--consent', action='store_true')
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--owner', required=True, help='local recording custodian ID')
    parser.add_argument('--session', required=True)
    parser.add_argument('--vehicle', required=True)
    parser.add_argument('--driver')
    parser.add_argument('--vehicle-owner')
    parser.add_argument('--course-zone', help='explicit course IANA time zone')
    parser.add_argument('--revision', type=int, default=1)
    parser.add_argument('--output', type=Path, help='new standalone private session chart (.html)')
    parser.add_argument('--export-consent', action='store_true',
                        help='allow local export of the full non-location traces and statistics')
    parser.add_argument('--epoch', type=int, help='source epoch or RaceChrono fragment')
    parser.add_argument('--at-ms', type=int, help='preview available channels at this sample time')
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument('--file', type=Path)
    operation.add_argument('--replay', action='store_true')
    try:
        args, extra = parser.parse_known_args(argv)
        if extra or not args.consent:
            parser.error('select one operation and give explicit --consent')
        if args.export_consent != (args.output is not None) or (args.output and not args.replay):
            parser.error('use --replay --export-consent --output NEW.html together')
        if args.epoch is not None or args.at_ms is not None:
            if not args.replay or args.output or not _integer(args.epoch) or not _integer(args.at_ms):
                parser.error('use --epoch and --at-ms together with --replay, not whole-session export')
        target = Target(args.owner, args.session, args.vehicle, args.revision, args.driver,
                        args.vehicle_owner, args.course_zone)
        scope = 'user:read' if args.replay else 'user:import'
        scopes = {scope}
        if args.export_consent:
            scopes.add('user:export')
        grant = Grant('user', args.owner, args.vehicle, frozenset(scopes))
        if args.output:
            result = export_review(args.root, grant, target, args.output, consent=True,
                                   export_consent=args.export_consent)
        elif args.replay:
            record = open_private(args.root, grant, target, consent=True)
            result = _receipt(record, 'replayed')
            if args.epoch is not None:
                result['available_channels'] = _available(record, args.epoch, args.at_ms * 1_000_000)
        else:
            result = import_file(args.root, grant, target, args.file, consent=True)
    except FileExistsError:
        parser.error('output already exists; choose a new HTML file')
    except Conflict:
        parser.error('conflict: a session or digest is already assigned; nothing replaced')
    except (argparse.ArgumentError, ValueError, OSError):
        parser.error('check consent, assignment, recording format and existing private directory')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
