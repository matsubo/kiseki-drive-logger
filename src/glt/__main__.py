# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Read the latest local state or act on one explicitly reviewed revision."""

import argparse
import json
from pathlib import Path

from .ipc import CoreError, control, status


def _seconds(text):
    value = float(text)
    if not 0 < value < float('inf'):
        raise argparse.ArgumentTypeError('expected seconds above 0')
    return value


def main():
    parser = argparse.ArgumentParser(prog='glt', description=__doc__, allow_abbrev=False)
    parser.add_argument('--runtime', required=True, type=Path)
    parser.add_argument('--timeout', type=_seconds, default=0.5, help='seconds to wait for the core (default 0.5)')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('status', allow_abbrev=False).add_argument('--public', action='store_true')
    for action in ('stop', 'privacy', 'resume', 'rate', 'confirm-parked'):
        command = commands.add_parser(action, allow_abbrev=False)
        command.add_argument('--revision', required=True)
        command.add_argument('--request-id')
        if action == 'rate':
            command.add_argument('--gps-hz', required=True, choices=('1', '5', '10', '25', 'OFF', 'MAX'))
        elif action != 'resume':
            command.add_argument('--confirm', action='store_true', required=True)
    args = parser.parse_args()
    try:
        if args.action == 'status':
            result = status(args.runtime, public=args.public, timeout=args.timeout)
        else:
            rate = getattr(args, 'gps_hz', None)
            if rate and rate.isdecimal():
                rate = int(rate)
            result = control(args.runtime, args.action, args.revision, request_id=args.request_id,
                             confirm=getattr(args, 'confirm', False), gps_hz=rate, timeout=args.timeout)
    except CoreError as exc:
        parser.exit(1, f'glt: {exc.reason}\n')
    print(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    main()
