# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Review one closed synthetic recording, then optionally send it to a local KISEKI Web preview."""

import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
from io import BytesIO
from pathlib import Path
import sys

from ._device import Preview, SCHEMA, TransferError
from ._recording_db import database, _ROWS
from .export import _checked_laps, _json
from .intake import _UNITS_BY_SOURCE, _validate
from .recording import RecordingError, _checked_metadata, _decoded


_LIMIT = 8 * 1024 * 1024


@dataclass
class _Range:
    unit: str
    start: int
    end: int
    count: int = 0
    missing: int = 0
    utc: int = 0
    last_epoch: int = -1
    last_seq: int = -1
    epochs: int = 0

    def add(self, sample):
        if sample.epoch != self.last_epoch:
            self.epochs += 1
        elif sample.seq <= self.last_seq:
            raise TransferError('Inconsistent sample order.')
        self.last_epoch, self.last_seq = sample.epoch, sample.seq
        self.start = min(self.start, sample.t_ns)
        self.end = max(self.end, sample.t_ns)
        self.count += 1
        self.missing += sample.value is None
        self.utc += sample.gps_utc_ns is not None


def _prepare(path, selected, include_utc):
    # Validate metadata and rows under one read lock; release it before human review or network I/O.
    with database(path) as (db, check):
        info = _checked_metadata(db, path)
        if info['state'] != 'closed':
            raise TransferError('Select a closed synthetic recording.')
        laps = sum(1 for _ in _checked_laps(info))
        devices = info['snapshot']['devices']
        labels, numbers = {}, Counter()
        for name, source in devices.items():
            kind = source.lower()
            numbers[kind] += 1
            labels[name] = f'{kind}-{numbers[kind]}'

        # The retry key identifies the original recording, not a variant of its selection.
        session_id = sha256(('glt.device/1:' + info['session_id']).encode()).hexdigest()
        output = BytesIO()
        output.write(b'{"stopped":true,"consent":true,"session_id":' + _json(session_id))
        output.write(b',"session":{"schema":' + _json(SCHEMA) + b',"origin":"synthetic","state":"closed","samples":[')
        available, unsupported = {}, set()
        first = True
        for raw in db.execute(_ROWS + ' ORDER BY f.epoch,f.t_ns,f.seq,s.rowid'):
            sample = _decoded(raw, devices)
            label = labels[sample.device_id]
            key = label + '.' + sample.channel
            source = devices[sample.device_id].lower()
            if _UNITS_BY_SOURCE.get((source, sample.channel)) != sample.unit:
                # In particular, uncalibrated receiver axes aren't vehicle-frame acceleration.
                unsupported.add(key)
                continue
            if key not in available:
                available[key] = _Range(sample.unit, sample.t_ns, sample.t_ns)
            available[key].add(sample)
            if key not in selected:
                continue
            row = dict(device=label, epoch=sample.epoch, seq=sample.seq, t_ns=sample.t_ns,
                       rx_ns=sample.rx_ns, gps_utc_ns=sample.gps_utc_ns if include_utc else None,
                       channel=sample.channel, unit=sample.unit, value=sample.value, quality=sample.quality)
            _validate(row, race=False)
            if sample.value is not None and not -2**53 < sample.value < 2**53:
                raise TransferError('Value outside the Device API chart range.')
            if not first:
                output.write(b',')
            output.write(_json(row))
            first = False
            if output.tell() + 3 > _LIMIT:
                raise TransferError('Above the 8 MiB request limit. Select fewer channels.')
        check()
    print(f'Closed synthetic session. Local only: {laps} lap(s), settings and original device IDs.')
    if unsupported:
        print('Unsupported source/channel/unit (local only):', ', '.join(sorted(unsupported)))
    for key, stats in sorted(available.items()):
        state = 'selected' if key in selected else 'available'
        print(f'{state:9} {key} [{stats.unit}] {stats.count} samples ({stats.missing} missing), '
              f'{stats.epochs} epoch(s), t_ns {stats.start}..{stats.end}, UTC available: {stats.utc}')
    if not available or selected - available.keys():
        raise TransferError('Missing or unsupported selection. Use --list to see available channels.')
    if include_utc and not any(available[key].utc for key in selected):
        raise TransferError('No GPS UTC timestamps in the selection. Omit --include-utc.')
    output.write(b']}}')
    return output.getvalue()


def _transfer(device, payload, channels, include_utc):
    link = device.pair()
    try:
        while True:
            print(f'KISEKI Web {device.origin} | account: {link[0]} | vehicle: {link[1]}')
            print('Private synthetic session, not PB eligible. All stored samples for:', ', '.join(sorted(channels)))
            print('Includes a stable recording ID, source aliases, epoch, seq, t_ns, rx_ns, unit, value and quality.')
            gps = any(key.startswith('gps-') for key in channels)
            print('GPS:', 'included' if gps else 'excluded', '| GPS UTC:', 'included' if include_utc else 'excluded')
            if gps and input('Allow the selected GPS channels (may include location)? Type GPS: ') != 'GPS':
                raise TransferError('Transfer cancelled.')
            if include_utc and input('Allow GPS dates and times? Type UTC: ') != 'UTC':
                raise TransferError('Transfer cancelled.')
            if input('Still stopped and consent to this private upload? Type SEND: ') != 'SEND':
                raise TransferError('Transfer cancelled.')
            receipt = device.send(link, payload)
            if receipt is not None:
                print('Private receipt:', receipt['id'], '(duplicate)' if receipt['duplicate'] else '(new)')
                return
            print('Receipt lost. Check history. Confirm again only to retry unchanged on this same link.')
    finally:
        print('Revoke this link in Web → Devices. Revocation does not delete recordings.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    parser.add_argument('--session', type=Path, required=True, help='saved synthetic SQLite session')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--list', action='store_true', help='show available channels offline')
    action.add_argument('--channels', nargs='+', action='extend', metavar='SOURCE.CHANNEL',
                        help='explicit selection, e.g. obd-1.rpm')
    parser.add_argument('--include-utc', action='store_true', help='also request consent for stored GPS dates/times')
    parser.add_argument('--origin', help='local preview http://127.0.0.1:PORT')
    parser.add_argument('--stopped', action='store_true', help='I have manually confirmed the vehicle is stopped')
    try:
        args, unknown = parser.parse_known_args(argv)
        if unknown or (args.list and (args.origin or args.stopped or args.include_utc)):
            raise TransferError('Choose offline --list or a manual transfer. See --help.')
        if args.list:
            _prepare(args.session, set(), False)
            return 0
        if not (args.origin and args.stopped and sys.stdin.isatty() and sys.stdout.isatty()):
            raise TransferError('Use --origin and --stopped in an interactive terminal with logging off.')
        device = Preview(args.origin)
        channels = set(args.channels)
        payload = _prepare(args.session, channels, args.include_utc)
        _transfer(device, payload, channels, args.include_utc)
        return 0
    except TransferError as exc:
        print(exc, file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print('Cancelled. Check devices and history in Web.', file=sys.stderr)
    except (argparse.ArgumentError, RecordingError, HTTPException, OSError, KeyError, TypeError, ValueError,
            RecursionError, OverflowError):
        print('Cannot verify session, connection or response. Check devices and history in Web.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
