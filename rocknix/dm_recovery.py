# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Finalize recordings left without .closed: the app quit, crashed or the handheld slept while recording.

Runs on the auto-send worker (low priority) for each card when the app starts, and again later
while a recording was left out as too recent (see dm_web_auto). Never the active recording, and
never one written to in the last QUIET seconds. A torn last line (or a
zero-filled tail after power loss) is cut at the last complete row, in the CSVs and in each VBO
(never its header section); `.closed` gets the same random ID as a normal stop, its mtime the
time of the last row; `.recovered` records that it was recovered. A recording with no rows is
kept but marked 送信不可 (`.noauto` 'empty').
One recording that cannot be read or written is left as it was and never holds up the others.
"""
from contextlib import suppress
import csv
from datetime import datetime, timezone
import json
import os
import stat
import sys
import time
from uuid import uuid4

from dm_sessions import _FILE, _directory


QUIET = 120  # Seconds without writes before an unclosed recording counts as abandoned.
_BLOCK = 64 * 1024
_ROW = 4096  # Rows are a few hundred bytes. A longer "line" is never read as one.
_STAMP = '%Y-%m-%dT%H:%M:%S.%fZ'


def _open(name, fd, flags):
    handle = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    info = os.fstat(handle)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(handle)
        raise OSError('unsafe recording')
    return handle


def _stamp(cell):
    try:
        return datetime.strptime(cell, _STAMP).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _row(raw):
    """The cells of one line, or None when it is not a CSV row (a lone CR: torn or interleaved)."""
    try:
        return next(csv.reader([raw.decode('ascii', 'replace').rstrip('\r\n')]), [])
    except csv.Error:
        return None


def _lines(handle, low, high):
    """(start, end) of each complete line in [low, high), the last first. end is just past its newline."""
    end = None
    while high > low:
        start = max(low, high - _BLOCK)
        block = os.pread(handle, high - start, start)
        cut = len(block)
        while (cut := block.rfind(b'\n', 0, cut)) >= 0:
            if end is not None:
                yield start + cut + 1, end
            end = start + cut + 1
        high = start
    if end is not None:
        yield low, end


def _trim(name, fd, short=False):
    """Cut a torn or zero-filled tail and rows that do not parse. Returns the last row's time or None. `short`: rows may
    leave out blank cells at their end.

    Looks back as far as it takes: a long unparseable tail never hides the valid rows before it.
    """
    handle = _open(name, fd, os.O_RDWR)
    try:
        size = os.fstat(handle).st_size
        head = os.pread(handle, _ROW, 0)
        keep = head.find(b'\n') + 1  # 0: not even a complete header.
        end = None
        if not keep and size > _ROW and head.strip(b'\0'):
            raise ValueError('No header line')  # Not a recording this app wrote: left as it is.
        if keep:
            header = _row(head[:keep])
            if header is None:
                raise ValueError('Unreadable header')  # Not a recording this app wrote: left as it is.
            for start, stop in _lines(handle, keep, size):
                row = _row(os.pread(handle, stop - start, start)) if stop - start <= _ROW else None
                if row is not None and (len(row) == len(header) or short and 1 < len(row) < len(header)) and (end := _stamp(row[0])) is not None:
                    keep = stop
                    break
        if keep != size:
            os.ftruncate(handle, keep)
            os.fsync(handle)
        return end
    finally:
        os.close(handle)


def _vbo_row(raw, columns):
    """Whether one line is a whole VBO data row: `columns` numbers."""
    cells = raw.rstrip(b'\r\n').split(b' ')
    if len(cells) != columns:
        return False
    try:
        for cell in cells:
            float(cell)
    except ValueError:
        return False
    return True


def _trim_vbo(name, fd):
    """Cut a VBO's torn or zero-filled tail back to its last complete data row.

    Everything up to its [data] line stays as it is; a VBO without all of it is left untouched.
    """
    handle = _open(name, fd, os.O_RDWR)
    try:
        size = os.fstat(handle).st_size
        head = os.pread(handle, _BLOCK, 0)
        start = previous = columns = None
        offset = 0
        while (newline := head.find(b'\n', offset)) >= 0:
            line = head[offset:newline].rstrip(b'\r')
            offset = newline + 1
            if previous == b'[column names]':
                columns = len(line.split())
            if line == b'[data]':
                start = offset
                break
            previous = line
        if start is None or not columns:
            return
        keep = start
        for low, high in _lines(handle, start, size):
            if high - low <= _ROW and _vbo_row(os.pread(handle, high - low, low), columns):
                keep = high
                break
        if keep != size:
            os.ftruncate(handle, keep)
            os.fsync(handle)
    finally:
        os.close(handle)


def _closed(stem, fd):
    """Whether stem.closed exists now. Anything there but a plain file is reported, never touched."""
    try:
        mode = os.stat(f'{stem}.closed', dir_fd=fd, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode):
        raise OSError('Not a plain .closed file')
    return True


def _write(name, fd, text):
    handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(handle, 'w', encoding='ascii') as out:
        out.write(text)
        out.flush()
        os.fsync(handle)


def _close(stem, parts, fd):
    ends = [_trim(f'{stem}.{kind}', fd) for kind in ('csv', 'obd.csv') if kind in parts]
    for kind in sorted(parts):
        if kind.endswith('vbo'):  # .vbo, and .YYYYMMDD.vbo from a date change.
            _trim_vbo(f'{stem}.{kind}', fd)
    for kind in ('gzero.csv', 'fuel.csv', 'car.csv', 'mode.csv', 'obdmode.csv'):
        if kind in parts:
            with suppress(OSError, ValueError, csv.Error):  # Beside the run: it neither dates it nor holds it up.
                _trim(f'{stem}.{kind}', fd, short=kind == 'car.csv')
    end = max((t for t in ends if t is not None), default=None)
    if 'recovered' not in parts:
        _write(f'{stem}.recovered', fd, json.dumps({'recovered': True, 'end_utc': end and end.strftime(_STAMP)}))
    if end is None and 'noauto' not in parts:
        _write(f'{stem}.noauto', fd, 'empty')  # Nothing to send: kept, never auto-sent.
    _write(f'{stem}.closed', fd, uuid4().hex)  # Last: the recording counts as closed from here.
    if end is not None:
        os.utime(f'{stem}.closed', (end.timestamp(), end.timestamp()), dir_fd=fd, follow_symlinks=False)
    os.fsync(fd)


def recover(folder, device=None, active=lambda: None, now=time.time, fresh=None):
    """Close every abandoned recording in folder. Returns (recovered, failed) recordings, oldest first.

    active() is asked again for each recording: one may start on this card meanwhile.
    fresh: a list that gets the recordings left as written to within QUIET (another pass later).
    """
    groups = {}
    with _directory(folder, device) as fd:
        with os.scandir(fd) as files:
            for file in files:
                match = _FILE.fullmatch(file.name)
                if not match:
                    continue
                try:
                    if not file.is_file(follow_symlinks=False):
                        continue
                    mtime = file.stat(follow_symlinks=False).st_mtime
                except OSError:
                    mtime = None  # Unreadable: the recording is reported, never touched.
                groups.setdefault(match[1], {})[match[2]] = mtime
        recovered, failed = [], []
        for stem in sorted(groups):
            parts = groups[stem]
            path = folder / f'{stem}.csv'
            if 'csv' not in parts or 'closed' in parts or path == active():
                continue
            if None not in parts.values() and max(parts.values()) > now() - QUIET:
                if fresh is not None:
                    fresh.append(path)
                continue  # Maybe still being written.
            try:
                if None in parts.values():
                    raise OSError('Unreadable recording')
                if _closed(stem, fd):
                    continue  # Stopped normally after the scan (the active recording then).
                _close(stem, parts, fd)
            except (OSError, csv.Error, ValueError) as exc:
                # Tried again next start. The type only: messages may carry paths.
                print(f'kiseki-recovery: {type(exc).__name__}', file=sys.stderr, flush=True)
                failed.append(path)
                continue
            recovered.append(path)
    return recovered, failed
