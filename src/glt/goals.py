# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Save a local sector consistency aim and compare two linked synthetic sessions."""

import argparse
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import stat

from ._recording_db import _directory_lock, _identity
from .advice import findings
from .analysis import _demo_lap, demo_laps
from .lap_session import _record_pair, load_laps
from .library import _FOLDERS, _stamp
from .recording import RecordingError, inspect_session


_CHANGES = ('none', 'tyres', 'damping')
_SURFACES = ('dry', 'wet', 'unknown')


class GoalError(ValueError):
    """Fixed operator messages only; never display arbitrary file contents."""


def _private(root):
    if _FOLDERS['trash'] in (part.casefold() for part in root.parts):
        raise GoalError('trashed evidence cannot be used')
    _identity(root, directory=True)
    if stat.S_IMODE(root.stat().st_mode) != 0o700:
        raise GoalError('use a private 0700 directory')


@contextmanager
def _inputs(*paths):
    """Hold cooperating library moves across the entire read, not just each query."""
    with ExitStack() as stack:
        for parent in {path.parent for path in paths}:
            _private(parent)
            stack.enter_context(_directory_lock(parent, writable=False))
        stamps = []
        for path in paths:
            _identity(path)
            info = path.lstat()
            if stat.S_IMODE(info.st_mode) != 0o600:
                raise GoalError('use private 0600 files')
            stamps.append(_stamp(info))
        yield
        if any(_stamp(path.lstat()) != stamp for path, stamp in zip(paths, stamps)):
            raise GoalError('input changed while reading')


def _measure(path, sector):
    if type(sector) is not int or sector not in (1, 2, 3):
        raise GoalError('select sector 1, 2 or 3')
    if path.suffix != '.sqlite3' or os.path.lexists(str(path) + '-wal'):
        raise GoalError('a finalized recording without a pending journal is required')
    info = inspect_session(path)
    snapshot = info['snapshot']
    context = snapshot.get('goal_context')
    if (context is None or snapshot['vehicle_id'] != 'virtual-car' or snapshot['preset'] is not None
            or 'setup_config' in snapshot or (context['previous'] is None and snapshot['setup_revision'] != 1)):
        raise GoalError('missing or unsupported goal provenance')
    laps = load_laps(path)
    row = next((r for r in findings(laps) if r['sector'] == sector and r['selected']['lap'] == laps[0].number), None)
    if row is None:
        raise GoalError('sector unavailable: need two complete laps with continuous speed and progress')
    spans = []
    for p in (row['reference'], row['selected']):
        spans.append(dict(lap=p['lap'], start_ns=p['start_ns'], end_ns=p['end_ns'],
                          duration_ns=p['end_ns'] - p['start_ns']))
    with path.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    return dict(session=info['session_id'], recording_sha256=digest, profile=snapshot['analysis_profile'],
                vehicle=snapshot['vehicle_id'], setup_revision=snapshot['setup_revision'], **context,
                revision=row['revision'], bounds_m=row['bounds_m'], channel=row['channel'],
                spans=spans, spread_ns=abs(row['delta_ns']))


def _packet(before, sector):
    doc = dict(schema='glt.goal/1', objective='reduce_sector_spread', sector=sector, before=before)
    return (json.dumps(doc, sort_keys=True, indent=2, allow_nan=False) + '\n').encode()


def save_aim(session: Path, sector: int, output: Path):
    """Create exactly one new, private, durable aim. The input database stays read-only."""
    session, output = session.absolute(), output.absolute()
    if output.suffix != '.json':
        raise GoalError('choose a new .json aim file')
    _private(output.parent)
    with _inputs(session):
        before = _measure(session, sector)
        data = _packet(before, sector)
    with _directory_lock(output.parent, writable=True) as (fd, _):
        target = os.open(output.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(target, 'wb') as stream:
                os.fchmod(target, 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(target)
            os.fsync(fd)
        except OSError:
            os.unlink(output.name, dir_fd=fd)
            raise
    return before


def _reopen(session, aim):
    if aim.suffix != '.json' or aim.stat().st_size > 8192:
        raise GoalError('invalid aim file')
    with aim.open('rb') as src:
        data = src.read(8193)
    doc = json.loads(data.decode())
    if not isinstance(doc, dict) or doc.get('schema') != 'glt.goal/1':
        raise GoalError('unknown aim version')
    sector = doc.get('sector')
    before = _measure(session, sector)
    # Byte equality also rejects duplicate keys, changed types and added instructions.
    if _packet(before, sector) != data:
        raise GoalError('aim or source evidence changed')
    return sector, before, hashlib.sha256(data).hexdigest()


def record_demo(directory: Path, *, after=None, aim=None, change=None, surface='dry') -> Path:
    """Create a separate qualified recording, never update a prior one."""
    directory = directory.absolute()
    _private(directory)
    if surface not in _SURFACES or (after is None) != (aim is None) or (after is None) != (change is None):
        raise GoalError('for B, supply --after, --aim and --change together')
    previous = digest = None
    revision = 1
    if after is None:
        laps = demo_laps()
    else:
        if change not in _CHANGES:
            raise GoalError('unsupported change')
        after, aim = after.absolute(), aim.absolute()
        with _inputs(after, aim):
            _, before, digest = _reopen(after, aim)
        previous = before['session']
        revision = before['setup_revision'] + (change != 'none')
        # Different traces, deliberately independent of the reported change and conditions.
        laps = _demo_lap(4, 71_240_000_000, .40), _demo_lap(3, 71_000_000_000, .45)
    context = dict(schema='glt.goal-context/1', operator='virtual-driver', previous=previous,
                   aim_sha256=digest, surface=surface, change=change or 'none')
    return _record_pair(directory, laps, goal_context=context, setup_revision=revision)


def compare(before: Path, after: Path, aim: Path):
    """Recompute A and B from their sources; neither a saved number nor a name is enough."""
    before, after, aim = before.absolute(), after.absolute(), aim.absolute()
    with _inputs(before, after, aim):
        sector, a, digest = _reopen(before, aim)
        b = _measure(after, sector)
    keys = ('operator', 'vehicle', 'profile', 'revision', 'bounds_m', 'channel')
    if (a['session'] == b['session'] or b['previous'] != a['session'] or b['aim_sha256'] != digest
            or any(a[key] != b[key] for key in keys)
            or b['setup_revision'] != a['setup_revision'] + (b['change'] != 'none')):
        raise GoalError('not the matching next session for this aim')
    delta = b['spread_ns'] - a['spread_ns']
    observation = 'not_assessed'
    if a['surface'] == b['surface'] != 'unknown':
        observation = 'narrower' if delta < 0 else 'wider' if delta > 0 else 'unchanged'
    return dict(sector=sector, before=a, after=b, change=b['change'], delta_ns=delta, observation=observation)


def _show(label, row):
    print(f"{label} / {row['surface']} / setup v{row['setup_revision']} / calculation v{row['revision']}")
    for p in row['spans']:
        print(f"  L{p['lap']}  {p['duration_ns']/1e9:.9f} s  [{p['start_ns']/1e9:.9f}, {p['end_ns']/1e9:.9f}] s")
    print(f"  spread  {row['spread_ns']/1e9:.9f} s")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='action', required=True)
    demo = commands.add_parser('demo', allow_abbrev=False, help='create a new synthetic A or linked B')
    demo.add_argument('--record-dir', type=Path, required=True)
    demo.add_argument('--after', type=Path)
    demo.add_argument('--aim', type=Path)
    demo.add_argument('--change', choices=_CHANGES)
    demo.add_argument('--surface', choices=_SURFACES, default='dry')
    save = commands.add_parser('save', allow_abbrev=False, help='save a sector consistency aim after A')
    save.add_argument('--session', type=Path, required=True)
    save.add_argument('--sector', type=int, choices=(1, 2, 3), required=True)
    save.add_argument('--output', type=Path, required=True)
    check = commands.add_parser('compare', allow_abbrev=False, help='reopen the aim and both original recordings')
    for flag in ('--before', '--after', '--aim'):
        check.add_argument(flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'demo':
            print(record_demo(args.record_dir, after=args.after, aim=args.aim, change=args.change, surface=args.surface))
        elif args.action == 'save':
            row = save_aim(args.session, args.sector, args.output)
            print(f'SYNTHETIC / AIM saved: reduce S{args.sector} time spread')
            _show('A', row)
        else:
            result = compare(args.before, args.after, args.aim)
            print(f"SYNTHETIC / AIM: reduce S{result['sector']} time spread / change: {result['change']}")
            _show('A', result['before'])
            _show('B', result['after'])
            print(f"CALCULATED: spread B - A {result['delta_ns']/1e9:+.9f} s / {result['observation']}")
            if result['observation'] == 'not_assessed':
                print('Surface differs or is unknown. Not a like-for-like comparison.')
            print('UNKNOWN: cause, temperatures and repeatability. Two synthetic laps per session only.')
    except GoalError as exc:
        parser.error(str(exc))
    except (OSError, ValueError, RecordingError, RecursionError):
        parser.error('unavailable or invalid evidence, or cannot create new private file')


if __name__ == '__main__':
    main()
