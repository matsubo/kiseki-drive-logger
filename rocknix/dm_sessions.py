# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Manage KISEKI recordings only. A session owns its raw CSV and named sidecars."""
import csv
from datetime import datetime, timezone
import json
import math
import os
import re
import secrets
import stat
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from dm_advice import AdviceJob
from dm_coach import GOALS, decode_goal, default_goal, goal_lines, review
from dm_model import load_courses
from dm_summary import compute
from dm_timing import project_pass
from dm_web_recording import _PRIMARY, _PRIMARY_NO_UTC, RAW_FIX
from dm_pids import UNITS
from dm_web_v2 import BESIDE, SCHEMA as FULL, TOO_LONG


_FILE = re.compile(r'(racebox-\d{8}-\d{6}-[a-z0-9_]{8})\.'
                   r'(csv|obd\.csv|obdmode\.csv|laps\.csv|drag\.csv|mode\.csv|gzero\.csv|fuel\.csv|car\.csv|session|(?:\d{8}\.)?vbo|advice\.txt|goal\.json'
                   r'|closed|web\.jsonl'
                   r'|noauto|recovered|upload\.json)')
_ANY_FILE = re.compile(r'\.?(racebox-\d{8}-\d{6}-[a-z0-9_]{8})\..+')
# 'exists': the Web already held the run (409 recording_exists), in a form this handheld did not record.
_KINDS = ('exists', 'summary', 'excerpt', 'detail')
_FILES = 'files'  # A line that is no receipt of the run: about its raw files (mark_files).
# What sending a received run again (詳細で送り直す) can add, in the order shown.
ADDITIONS = {'detail': '要約だけ → 詳細', 'whole': '区間だけ → 走行全体', 'position': '緯度・経度',
             'utc': 'GPS 日時（UTC）', 'more': '車のほかの項目（燃料など）', 'channels': '全項目・全行（高度・方位・精度・MAP・大気圧・電圧）'}
# `.noauto` holds why a run is left out of auto-send. Empty: the owner's choice.
BLOCKED = {'data': '記録を送れる形にできません', 'gone': 'Web で削除済み',
           'too_large': '送信サイズの上限を超えています', 'conflict': 'Web に別の内容で受領済み',
           'invalid': 'Web が記録を受け付けません', 'empty': '記録された行がありません',
           'too_long': TOO_LONG}
_COACH = ('vehicle', 'goal', 'send', 'analyzing', 'advice')
# The timing line in a VBO (dm_recording._vbo_header): its two ends in minutes, longitude first, west positive.
_START = re.compile(r'^Start ' + ' '.join([r'([+-]\d+\.\d+)'] * 4) + '$', re.MULTILINE)
# Every destructive confirmation: opened with X, confirmed only with Y, and deaf for this
# long so a habitual double press (X X or X Y) can never complete it. X or B cancels.
CONFIRM_DELAY = .5


@dataclass
class Session:
    path: Path
    parts: dict
    size: int
    laps: list
    best: float | None
    closed_ns: int = 0
    goal_ns: int = 0
    uploads: frozenset = frozenset()
    noauto: str | None = None
    receipt: dict | None = None  # The latest line of .web.jsonl.
    more: bool = False  # It has other readings of the car that the Web takes.
    kept: dict | None = None  # What became of its raw files on the Web (mark_files).

    @cached_property
    def fastest(self):
        """The fastest time of each sector, over the laps that count and have them all: they add up to the lap. () without
        any, and where the rows differ in how many sectors they have."""
        if len({len(lap) for lap in self.laps}) > 1:
            return ()
        whole = [sectors for _, elapsed, *sectors in self.laps
                 if elapsed is not None and sectors and None not in sectors and abs(sum(sectors) - elapsed) < .01]
        return tuple(map(min, zip(*whole)))

    @property
    def theoretical(self):
        """The lap of the fastest sectors, or None."""
        return sum(self.fastest) if self.fastest else None

    @property
    def best_offset(self):
        """The first of the four laps shown at a time, with the best one among them."""
        at = next((i for i, lap in enumerate(self.laps) if lap[1] is not None and lap[1] == self.best), 0)
        return max(0, at - 3)

    @property
    def recovered(self):
        """Closed on a later start: the app quit, crashed or slept while recording."""
        return 'recovered' in self.parts

    @property
    def blocked(self):
        """Why auto-send gave up on this run, or None."""
        return BLOCKED.get(self.noauto)

    @property
    def upload(self):
        """A GPS excerpt never implies delivery of the full recording."""
        for kind in reversed(_KINDS):
            if kind in self.uploads:
                # Received, but not everything recorded: 送り直し can add more.
                return 'partial' if kind in ('detail', 'exists') and self.resendable else kind
        if 'closed' not in self.parts:
            return 'open'
        if self.noauto is None:
            return 'unsent'
        return 'blocked' if self.blocked else 'manual'

    @property
    def resendable(self):
        return 'closed' in self.parts and bool(additions(self.receipt, True, True, True, self.more))

    @property
    def date(self):
        s = self.path.stem
        return f'{s[8:12]}/{s[12:14]}/{s[14:16]}   {s[17:19]}:{s[19:21]}:{s[21:23]}'

    @property
    def size_label(self):
        if self.size < 1024:
            return f'{self.size} B'
        if self.size < 1024**2:
            return f'{self.size / 1024:.1f} KB'
        return f'{self.size / 1024**2:.2f} MB'

    @property
    def formats(self):
        return ' + '.join(name for name, present in (
            ('VBO', any(k.endswith('vbo') for k in self.parts)), ('CSV', True),
            ('OBD', 'obd.csv' in self.parts), ('DRAG', 'drag.csv' in self.parts),
            ('AI', 'advice.txt' in self.parts), ('GOAL', 'goal.json' in self.parts)) if present)


@contextmanager
def _directory(folder, device):
    if not folder:
        raise OSError('recording card missing')
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        if device is not None and os.fstat(fd).st_dev != device:
            raise OSError('recording card changed')
        yield fd
    finally:
        os.close(fd)


def _read(fd, path):
    source = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(source, encoding='utf-8', errors='replace') as f:
        info = os.fstat(source)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError('unsafe recording')
        return f.read(4096)


def _version(fd, path):
    try:
        st = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise OSError('unsafe recording')
    return st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mtime_ns


def _snapshot(fd, path):
    # A changed card, close marker, stream or goal invalidates the preview, even after confirmation.
    versions = tuple(_version(fd, path.with_suffix(ext)) for ext in ('.csv', '.closed', '.obd.csv', '.goal.json'))
    if not versions[0] or not versions[1]:
        raise OSError('recording missing')
    return versions


def _write(fd, session, suffix, text):
    path = session.path.with_suffix('.' + suffix)
    old = _version(fd, path)
    # Advice is immutable. A goal can be replaced, but never truncate it in place.
    replace = old and suffix == 'goal.json'
    name = f'.goal-{secrets.token_hex(12)}' if replace else path.name
    out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(out)
            size = os.fstat(out).st_size
        if replace:
            os.replace(name, path.name, src_dir_fd=fd, dst_dir_fd=fd)
    except OSError:
        with suppress(FileNotFoundError):
            os.unlink(name, dir_fd=fd)
        raise
    session.parts[suffix] = path
    session.size += size - (old[2] if old else 0)


def _laps(fd, path):
    if path:
        stream = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(stream, newline='', encoding='ascii', errors='replace') as source:
            info = os.fstat(stream)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError('unsafe laps')
            rows = csv.reader(source)
            next(rows, None)
            for row in rows:
                if len(row) < 2:
                    continue
                try:
                    values = [float(v) if v else None for v in row[1:]]
                    if all(t is None or math.isfinite(t) and 0 <= t < 86400 for t in values):
                        yield [int(row[0]), *values]
                except ValueError:
                    continue


def _on_public_road(fd, parts):
    """Whether a run's laps were timed on a public road, as 0.9.1 and older did round Jingu Gaien: then they are not
    shown. The VBO has the line they were timed at, in any driving mode; a run without one may have its circuit's ID
    in `.mode.csv`. (A pass there is no circuit: another course was timed beside it.)"""
    roads = [course for course in load_courses() if course.public_road]
    if 'vbo' in parts and (line := _START.search(_read(fd, parts['vbo']))):
        lon0, lat0, lon1, lat1 = map(float, line.groups())
        return any(project_pass(road, (lat0 + lat1) / 120, -(lon0 + lon1) / 120) is not None for road in roads)
    if 'mode.csv' in parts:
        timed = [['circuit', road.id] for road in roads]
        return any(line.split(',')[1:] in timed for line in _read(fd, parts['mode.csv']).splitlines())
    return False


def _uploads(folder_fd, path):
    """(kinds received, the latest receipt line, the latest line of its raw files) from a run's .web.jsonl."""
    kinds, latest, kept = set(), None, None
    if path:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd)
        with os.fdopen(fd, encoding='utf-8', errors='replace') as source:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return frozenset(), None, None
            for line in source:
                try:
                    entry = json.loads(line)
                    kind = entry.get('kind')
                except (ValueError, AttributeError):
                    continue
                if kind in _KINDS and isinstance(entry.get('id'), str):
                    kinds.add(kind)
                    latest = entry
                elif kind == _FILES:
                    kept = entry
    return frozenset(kinds), latest, kept


def latest_receipt(directory, path):
    """The latest Web receipt of one run, or None."""
    with _directory(directory, None) as fd:
        try:
            return _uploads(fd, path.with_suffix('.web.jsonl'))[1]
        except FileNotFoundError:
            return None


def additions(receipt, position, utc, v2, more=False):
    """What replacing the received run would add (keys of ADDITIONS); empty when nothing.

    Receipts written before 0.7 hold no scope: treated as without location, date or the full rate.
    more: the run has other readings of the car (has_more) and the Web takes them.
    """
    if receipt is None:
        return ()
    kind, schema = receipt.get('kind'), receipt.get('schema')
    added = []
    if kind == 'summary':
        added.append('detail')
    elif kind == 'excerpt':
        added.append('whole')
    scoped = kind in ('detail', 'summary') and schema is not None
    if position and not (scoped and receipt.get('position') is True):
        added.append('position')
    if utc and not (scoped and receipt.get('utc') is True):
        added.append('utc')
    if v2 and more and 'more' not in receipt:
        added.append('more')
    if v2 and schema != FULL:
        added.append('channels')
    return tuple(added)


def held(receipt):
    """(location, date) the Web holds for a run received by 0.7 or later; unknown (older lines): neither."""
    if receipt is None or receipt.get('schema') is None or receipt.get('kind') not in ('detail', 'summary'):
        return False, False
    return receipt.get('position') is True, receipt.get('utc') is True


def narrows(receipt, position, utc, more=True):
    """Sending without location, date or channels (which the Web no longer takes) it already holds: it would refuse that."""
    location, date = held(receipt)
    return (location and not position) or (date and not utc) or bool(receipt.get('more')) and not more


def _received(folder, device, active):
    with _directory(folder, device) as fd:
        for session in _sessions(folder, fd):
            if session.receipt is not None and 'closed' in session.parts and session.path != active:
                yield session


def received_runs(folder, device=None, active=None):
    """(path, latest receipt) of every closed run the Web has received, oldest first."""
    return sorted(((session.path, session.receipt) for session in _received(folder, device, active)),
                  key=lambda run: run[0].name)


def whole_runs(folder, device=None, active=None):
    """The sessions whose raw files may follow, oldest first: received in detail with location and date, as the raw
    files have them, and not left out of auto-send."""
    return sorted((session for session in _received(folder, device, active)
                   if session.receipt.get('kind') == 'detail' and held(session.receipt) == (True, True)
                   and session.noauto is None), key=lambda session: session.path.name)


def drive_id(path):
    """The ID of the recording this file is part of (`.session`: 32 hex digits), or None."""
    try:
        with open(path.with_suffix('.session'), 'rb',
                  opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as source:
            text = source.read(64).decode('ascii', 'replace').strip()
    except OSError:
        return None
    return text if re.fullmatch('[0-9a-f]{32}', text) else None


def ended_in(path):
    """The driving mode a run ended in ('circuit'), by its `.mode.csv`, or ''."""
    try:
        with open(path.with_suffix('.mode.csv'), 'rb',
                  opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as source:
            rows = source.read(1 << 16).decode('ascii', 'replace').splitlines()[1:]
    except OSError:
        return ''
    return rows[-1].split(',')[1] if rows and ',' in rows[-1] else ''


def has_more(path):
    """Whether readings of the car beyond the gauges' are beside the run, by the first rows (it answers within seconds)."""
    for suffix in BESIDE:
        try:
            with open(path.with_suffix(suffix), 'rb',
                      opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as source:
                header, *rows = [line.split(b',') for line in source.read(16384).split(b'\n')]
        except OSError:
            continue
        values = [i for i, name in enumerate(header) if name.decode('ascii', 'replace') in UNITS]
        return any(i < len(row) and row[i] for row in rows for i in values)
    return False


def mark_files(directory, path, state, **more):
    """Beside the receipts: `state` 'complete' (the Web holds the raw files `names`) or why they are not to be sent."""
    return _append(directory, path, {'kind': _FILES, 'state': state,
                                     'sent_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} | more)


def mark_sent(directory, path, kind, receipt, **scope):
    """Append one Web receipt beside the session. Deleting the session deletes the record.

    scope (detail and summary): schema, position, utc, stride, replaced: what the Web now holds.
    """
    if kind not in _KINDS:
        raise ValueError(kind)
    entry = {'kind': kind, 'id': receipt['id'], 'duplicate': receipt['duplicate'],
             'sent_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} | scope
    return _append(directory, path, entry)


def _append(directory, path, entry):
    line = json.dumps(entry) + '\n'
    folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # A run deleted while its upload was in flight must not leave an orphan receipt.
        os.stat(path.name, dir_fd=folder, follow_symlinks=False)
        fd = os.open(path.with_suffix('.web.jsonl').name,
                     os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=folder)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError('unsafe receipt')
            encoded = line.encode()
            if os.write(fd, encoded) != len(encoded):
                raise OSError('incomplete receipt')
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        os.close(folder)
    return entry


class UploadState:
    """kiseki.parts/1 progress beside the run (.upload.json, owner-only), so a failure or a restart sends
    only the parts the Web does not hold yet. Deleting the run deletes it. Card trouble only loses the resume."""

    def __init__(self, directory, path):
        self.directory, self.name = directory, path.with_suffix('.upload.json').name

    def load(self):
        try:
            with _directory(self.directory, None) as fd:
                data = json.loads(_read(fd, Path(self.name)))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def save(self, state):
        temporary = f'.upload-{secrets.token_hex(12)}'
        try:
            with _directory(self.directory, None) as fd:
                out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                try:
                    with os.fdopen(out, 'w', encoding='utf-8') as f:
                        f.write(json.dumps(state))
                        f.flush()
                        os.fsync(out)
                    os.replace(temporary, self.name, src_dir_fd=fd, dst_dir_fd=fd)
                except OSError:
                    with suppress(FileNotFoundError):
                        os.unlink(temporary, dir_fd=fd)
                    raise
        except OSError:
            pass

    def clear(self):
        with suppress(OSError), _directory(self.directory, None) as fd:
            os.unlink(self.name, dir_fd=fd)


def unsent(folder, device=None, active=None):
    """Closed recordings for auto-send, oldest first: no Web receipt, not excluded, not active."""
    found, closed, skip = set(), set(), set()
    with _directory(folder, device) as fd, os.scandir(fd) as files:
        for file in files:
            match = _FILE.fullmatch(file.name)
            if match and match[2] in ('csv', 'closed', 'web.jsonl', 'noauto') and file.is_file(follow_symlinks=False):
                {'csv': found, 'closed': closed}.get(match[2], skip).add(match[1])
    paths = (folder / (stem + '.csv') for stem in sorted((found & closed) - skip))
    return [path for path in paths if path != active]


def auto_excluded(path):
    return os.path.lexists(path.with_suffix('.noauto'))


def auto_exclusion(path):
    """None, 'owner', or a BLOCKED reason recorded by auto-send."""
    try:
        fd = os.open(path.with_suffix('.noauto'), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        return 'owner'
    with os.fdopen(fd, 'rb') as stream:
        reason = stream.read(32).decode('ascii', 'replace').strip()
    return reason if reason in BLOCKED else 'owner'


def readable_again(folder, device=None):
    """Clear .noauto 'data' from runs in a layout an older version could not read and this one does:
    before the GPS UTC column (0.6), and with 0.7.6's raw fix columns (0.7.5, after a rollback).

    Only that reason and only those layouts; the owner's marks stay. A run still unreadable is marked
    again.
    """
    headers = {','.join(_PRIMARY_NO_UTC).encode(), ','.join(_PRIMARY + RAW_FIX).encode()}
    with _directory(folder, device) as fd:
        with os.scandir(fd) as files:
            marked = [entry.name[:-len('.noauto')] for entry in files
                      if entry.name.endswith('.noauto') and _FILE.fullmatch(entry.name)]
        for stem in marked:
            try:
                with _regular(fd, stem + '.noauto') as mark, _regular(fd, stem + '.csv') as source:
                    if mark.read(32).strip() != b'data' or source.readline(1024).rstrip(b'\r\n') not in headers:
                        continue
                exclude_auto(folder, folder / (stem + '.csv'), False)
            except OSError:
                continue


def _regular(folder_fd, name):
    """One file of the card for reading: never through a symlink, a FIFO or a hard link, never waiting."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError('unsafe recording')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def _recorded(fd, until=math.inf):
    """(name, recording it belongs to) of every file, also of one without its rows and what was left of an encoding.
    until: only those last written by then."""
    with os.scandir(fd) as files:
        return [(file.name, match[1]) for file in files
                if (match := _ANY_FILE.fullmatch(file.name)) and not file.is_dir(follow_symlinks=False)
                and (until == math.inf or file.stat(follow_symlinks=False).st_mtime <= until)]


def stems(folder, device=None, until=math.inf):
    """The names (without suffix) of everything that is recorded on the card; until: had a file written by then."""
    with _directory(folder, device) as fd:
        return {stem for _, stem in _recorded(fd, until)}


def wipe_runs(folder, device, stems):
    """Delete every file of these recordings, whole or not. How many recordings there were."""
    count = 0
    with _directory(folder, device) as fd:
        # The rows last: a recording is counted once, also if this is cut off.
        for name, stem in sorted(_recorded(fd), key=lambda file: file[0] == file[1] + '.csv'):
            if stem in stems:
                with suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=fd)
                    count += name == stem + '.csv'
        os.fsync(fd)
    return count


def count_runs(folder, device=None):
    """(recordings on the card, the newest one's name or None), from the file names alone."""
    try:
        with _directory(folder, device) as fd, os.scandir(fd) as files:
            stems = [match[1] for file in files if (match := _FILE.fullmatch(file.name)) and match[2] == 'csv']
    except OSError:
        return 0, None
    return len(stems), max(stems, default=None)


def card_ready(folder, device=None):
    try:
        with _directory(folder, device):
            return True
    except OSError:
        return False


def exclude_auto(directory, path, excluded, reason=''):
    """「自動送信しない」 (empty) or a BLOCKED reason for one run. Deleting the session deletes it.

    A reason is only ever added, never written over an existing mark (the owner's choice wins),
    and no mark is created for a run that no longer exists.
    """
    folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        name = path.with_suffix('.noauto').name
        if excluded:
            os.stat(path.name, dir_fd=folder, follow_symlinks=False)
            mode = os.O_EXCL if reason else os.O_TRUNC
            try:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | mode | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            except FileExistsError:
                return
            try:
                os.write(fd, reason.encode())
                os.fsync(fd)
            finally:
                os.close(fd)
        else:
            with suppress(FileNotFoundError):
                os.unlink(name, dir_fd=folder)
        os.fsync(folder)
    finally:
        os.close(folder)


def _sessions(folder, fd, more=False):
    """more: the Web takes more channels of the car, so look which runs have some."""
    groups = {}
    sizes, closed, goals = {}, {}, {}
    with os.scandir(fd) as files:
        for file in files:
            match = _FILE.fullmatch(file.name)
            if match and file.is_file(follow_symlinks=False):
                groups.setdefault(match[1], {})[match[2]] = folder / file.name
                info = file.stat(follow_symlinks=False)
                sizes[match[1]] = sizes.get(match[1], 0) + info.st_size
                if match[2] == 'closed':
                    closed[match[1]] = info.st_mtime_ns
                elif match[2] == 'goal.json':
                    goals[match[1]] = info.st_mtime_ns
    for stem in sorted(groups, reverse=True):
        parts = groups[stem]
        if 'csv' in parts:
            laps = [] if 'laps.csv' in parts and _on_public_road(fd, parts) else list(_laps(fd, parts.get('laps.csv')))
            best = min((lap[1] for lap in laps if lap[1] is not None), default=None)
            noauto = None
            if 'noauto' in parts:
                noauto = _read(fd, parts['noauto']).strip()
                noauto = noauto if noauto in BLOCKED else 'owner'
            uploads, receipt, kept = _uploads(fd, parts.get('web.jsonl'))
            yield Session(parts['csv'], parts, sizes[stem], laps, best, closed.get(stem, 0), goals.get(stem, 0),
                          uploads, noauto, receipt, more and any(suffix[1:] in parts for suffix in BESIDE) and has_more(parts['csv']), kept)


def _unlink(fd, session):
    """Delete the index file last so an interrupted deletion can be retried."""
    for path in session.parts.values():
        if path != session.path:
            with suppress(FileNotFoundError):
                os.unlink(path.name, dir_fd=fd)
    os.unlink(session.path.name, dir_fd=fd)


def delete_runs(folder, device, stems):
    """Delete these runs with everything beside them. How many there were."""
    with _directory(folder, device) as fd:
        found = [session for session in _sessions(folder, fd) if session.path.stem in stems]
        for session in found:
            _unlink(fd, session)
        if found:
            os.fsync(fd)
    return len(found)


def _prior(entries, current, active):
    # A goal may be set while browsing an older recording. Only the most recent choice
    # between two completions applies; never infer ordering from the random filename suffix.
    latest = chosen = 0
    prior = None
    for session in entries:
        if session.path != active and 0 < session.closed_ns < current.closed_ns:
            latest = max(latest, session.closed_ns)
            if chosen < session.goal_ns < current.closed_ns:
                chosen, prior = session.goal_ns, session
            elif chosen == session.goal_ns:
                prior = None  # Ambiguous order on a low-resolution filesystem.
    return prior if chosen >= latest else None


class _SummaryJob(Thread):
    """Compute the selected recording and, at most, the recording that set the prior goal."""

    def __init__(self, folder, device, path, prior):
        super().__init__(name='drive-summary', daemon=True)
        self.folder, self.device, self.path, self.prior = folder, device, path, prior
        self.stop = Event()
        self.result = self.saved = self.before = self.goal = None
        self.error = ''

    def _measure(self, fd, path):
        snapshot = _snapshot(fd, path)
        marker = _read(fd, path.with_suffix('.closed')).strip()
        goal = None
        if snapshot[-1]:
            goal = decode_goal(_read(fd, path.with_suffix('.goal.json')), marker)
        result = compute(self.folder, path, self.stop)
        if _snapshot(fd, path) != snapshot:
            raise OSError('recording changed')
        return snapshot, marker, goal, result

    def run(self):
        try:
            with _directory(self.folder, self.device) as fd:
                self.snapshot, self.marker, self.saved, self.result = self._measure(fd, self.path)
                if self.prior and not self.stop.is_set():
                    before, marker, goal, stats = self._measure(fd, self.prior.path)
                    # The goal must predate this drive, not be added to history retroactively.
                    if goal and marker != self.marker and before[-1][-1] <= self.snapshot[1][-1]:
                        self.before, self.goal = before, goal
                        self.comparison = goal.comparison(stats, self.result)
        except InterruptedError:
            return
        except (OSError, csv.Error, ValueError, OverflowError):
            if self.result is None:
                self.error = '走行データを読み込めません'
            else:
                self.error = '前回の目標を確認できません'

    def check(self, fd, same_vehicle):
        if (_snapshot(fd, self.path) != self.snapshot
                or same_vehicle and _snapshot(fd, self.prior.path) != self.before):
            raise OSError('recording changed')


class SessionBrowser:
    def __init__(self, folder, device=None):
        self.folder = folder
        self.device = device
        self.entries = []
        self.index = self.offset = 0
        self.view = 'list'
        self.message = self.advice = ''
        self.job = self.same_vehicle = None
        self.available = False
        self.summary_job = self.summary = self.measurement = None
        self.summary_error = ''
        self.lines = []
        self.resend = False  # The Web last seen takes 詳細で送り直す: only then show runs as partly received.
        self.more = False  # And whether it takes more channels of the car.
        self.linked = False  # This handheld sends to the Web: deleting a run says so if it is not there,
        self.warned = False  # and has said so.

    def label(self, session):
        """Upload state to show: partly received only where 送り直し can add more."""
        upload = session.upload
        return 'detail' if upload == 'partial' and not self.resend else upload

    @property
    def summary_loading(self):
        return self.summary_job is not None

    def _back(self, message=''):
        if self.job:
            self.job.cancel()
            self.job = None
        self.offset, self.view, self.message = self.selected.best_offset if self.entries else 0, 'detail', message
        self.preview = None
        self.lines = []

    def set_available(self, available):
        """Discard consent and late responses on suspension or recording start."""
        self.available = available
        if not available:
            self.same_vehicle = None
            if self.view in _COACH or self.job:
                self._back('相談を中止しました')

    def cancel_summary(self):
        if self.view in _COACH or self.job:
            self._back()
        if self.summary_job:
            self.summary_job.stop.set()
        self.same_vehicle = self.measurement = self.summary_job = self.summary = None
        self.summary_error = ''

    def detail(self, index, active):
        self.cancel_summary()
        self.index, self.view = index, 'detail'
        session = self.selected
        self.offset = session.best_offset
        if session.path != active and 'closed' in session.parts:
            prior = _prior(self.entries, session, active)
            self.summary_job = _SummaryJob(self.folder, self.device, session.path, prior)
            self.summary_job.start()

    @property
    def selected(self):
        return self.entries[self.index] if self.entries else None

    def open(self, active):
        self.cancel_summary()
        self.view = 'list'
        self.message = self.advice = ''
        self.offset = 0
        try:
            self.entries = []
            if self.folder and self.folder.exists():
                with _directory(self.folder, self.device) as fd:
                    self.entries = list(_sessions(self.folder, fd, self.more))
            if active:
                self.entries.sort(key=lambda s: s.path != active)
        except (OSError, csv.Error):
            self.entries = []
            self.message = '記録フォルダを読み込めません'
        self.index = min(self.index, max(0, len(self.entries)-1))

    def _delete(self, active):
        s = self.selected
        try:
            with _directory(self.folder, self.device) as fd:
                _unlink(fd, s)
        except OSError:
            self.open(active)
            self.message = '削除できませんでした・SD を確認'
        else:
            self.open(active)
            self.message = '走行記録を削除しました'

    def _coach(self):
        s, data = self.selected, self.measurement
        self.offset = 0
        if self.action == 'advice':
            try:
                with _directory(self.folder, self.device) as fd:
                    self._show(_read(fd, s.parts['advice.txt']))
            except OSError:
                self._back('アドバイスを読み込めません')
        elif not data or self.summary is None:
            self._back(self.summary_error or '正常に終了した記録を選択してください')
        elif data.goal and self.same_vehicle is None:
            self.view = 'vehicle'
            self.lines = ['前回の目標を決めた記録と同じ車ですか？', data.prior.date, '同じ車のときだけ前回と比較します']
        else:
            comparison = data.comparison if self.same_vehicle else []
            self.view = self.action
            if self.action == 'goal':
                self.lines = goal_lines(self.goal, self.summary, comparison, data.saved)
            else:
                self.preview = review(self.summary, comparison, data.saved)
                if not self.preview:
                    self._back('データ不足・速度の連続観測か温度が必要です')
                else:
                    self.lines = self.preview.text.splitlines()

    def _confirm(self):
        data = self.measurement
        try:
            with _directory(self.folder, self.device) as fd:
                data.check(fd, self.same_vehicle)
                if self.view == 'goal':
                    _write(fd, self.selected, 'goal.json', self.goal.encode(data.marker))
                    data.snapshot = _snapshot(fd, data.path)
                    self.selected.goal_ns = data.snapshot[-1][-1]
                    data.saved = self.goal
                    self._back('次回目標を保存しました')
                else:
                    self.view = 'analyzing'
                    self.job = AdviceJob(self.selected, self.preview)
                    self.job.start()
        except OSError:
            self._back('記録と SD を確認し、履歴を開き直してください')

    def act(self, key, active):
        s = self.selected
        if not s:
            return
        self.message = ''
        if self.view == 'delete':
            if monotonic() - self.confirm_at < CONFIRM_DELAY:
                return
            if key in ('B', 'X'):
                self.view = self.previous
            elif key == 'Y' and self.linked and not self.warned and s.path != active and s.upload not in ('detail', 'partial', 'exists'):
                self.warned, self.confirm_at = True, monotonic()  # Only here: Y once more.
            elif key == 'Y':
                self.view = self.previous
                if s.path == active:
                    self.message = '記録中は操作できません'
                else:
                    self._delete(active)
            return
        if self.view == 'finish':
            if key == 'B':
                self.view = self.previous
            elif key == 'A':
                self.view = self.previous
                return s.path == active
            return
        if self.view in _COACH and active:
            self._back('記録を終了してください')
        elif key == 'B':
            if self.view in _COACH:
                self._back('分析を中止しました' if self.job else '')
            else:
                self.view, self.offset = 'list', 0
                self.cancel_summary()
        elif self.view == 'vehicle':
            if key in ('A', 'X'):
                self.same_vehicle = key == 'A'
                self._coach()
        elif self.view == 'analyzing':
            return
        elif key in ('UP', 'DOWN'):
            step = 1 if key == 'DOWN' else -1
            if self.view == 'list':
                self.index = (self.index + step) % len(self.entries)
            else:
                limit = len(s.laps) - 4 if self.view == 'detail' else len(self.lines) - 9
                self.offset = min(max(0, limit), max(0, self.offset + step))
        elif self.view in ('send', 'goal'):
            if key == 'A':
                self._confirm()
            elif self.view == 'goal' and key in ('LEFT', 'RIGHT'):
                step = 1 if key == 'RIGHT' else -1
                self.goal = GOALS[(GOALS.index(self.goal) + step) % len(GOALS)]
                self._coach()
        elif key == 'A' and self.view == 'list':
            self.detail(self.index, active)
        elif key == 'X' and self.view in ('list', 'detail'):
            if s.path == active:
                self.message = '記録中の走行は削除できません'
            else:
                self.previous = self.view
                self.view = self.action = 'delete'
                self.confirm_at, self.warned = monotonic(), False
        elif self.view == 'detail' and key in ('A', 'LEFT', 'RIGHT'):
            if key == 'A' and s.path == active:
                self.previous = self.view
                self.view = self.action = 'finish'
                return
            if active or not self.available:
                self.message = '記録を終了してください'
                return
            self.action = 'advice' if key == 'A' and 'advice.txt' in s.parts else 'send' if key == 'A' else 'goal'
            if self.action != 'advice':
                if self.summary is None:
                    self.message = '集計中です' if self.summary_loading else self.summary_error or '正常に終了した記録が必要です'
                    return
                self.goal = self.measurement.saved or default_goal(self.summary)
            self._coach()

    def _show(self, answer):
        self.advice = answer
        self.lines = []
        for line in answer.splitlines():
            while line:
                cut = min(len(line), 26)
                # Keep short Latin tokens and decimal numbers together on the 4-inch screen.
                if cut < len(line) and line[cut].isascii():
                    while cut and line[cut-1].isascii() and not line[cut-1].isspace():
                        cut -= 1
                    cut = cut or 26
                self.lines.append(line[:cut])
                line = line[cut:].lstrip()
        self.offset = 0
        self.view = 'advice'

    def poll(self):
        summary = self.summary_job
        if summary and not summary.is_alive():
            self.summary_job = None
            self.measurement = summary
            self.summary, self.summary_error = summary.result, summary.error
            if summary.result is not None and summary.error:
                self.message = summary.error
        job = self.job
        if not job or job.is_alive():
            return
        self.job = None
        if job.error or not job.answer:
            self._back(job.error or '回答を確認できません')
            return
        try:
            with _directory(self.folder, self.device) as fd:
                self.measurement.check(fd, self.same_vehicle)
                _write(fd, job.session, 'advice.txt', job.answer)
        except OSError:
            self._back('回答を SD に保存できませんでした')
        else:
            self._show(job.answer)

    def close(self):
        job = self.job
        self.cancel_summary()
        if job:
            job.join(timeout=1)
