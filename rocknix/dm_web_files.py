# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""記録ファイルの保存: the files of a run as the recorder wrote them, sent to the Web once it has the run itself.

kiseki.attachments/1: declare the files with their hashes, then the blocks that the Web does not hold yet, each one a
gzip member of its own. Nothing is kept here but "complete" beside the receipt (.web.jsonl, dm_sessions.mark_files): what
is missing is asked for again after any failure, so a file never goes twice and a power cut costs one block at most.

The files hold place, date and everything else, so they follow only runs he sent with both, and only while the auto-send
sends both: he agreed there to everything, and was told of the files. He may turn them off. They wait while anything is
recorded or another run is to be sent, and never go by a phone's tether, which costs him data, unless he says so.

He may also let the handheld delete runs some days after that (KEEP_DAYS): only once the Web says again, for the files as
they are on the card then, that it holds every one of them.
"""
from collections import deque
import csv
from datetime import datetime
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
from time import monotonic
from typing import NamedTuple
import zlib

from dm_sessions import _directory, _regular, delete_runs, drive_id, mark_files, whole_runs
from dm_web_api import V2_REFUSED, WebError
from dm_web_credential import read_private, write_private


# Everything the recorder writes beside a run but what is made from the rest (VBO) or for the handheld alone.
SUFFIXES = ('.csv', '.obd.csv', '.car.csv', '.fuel.csv', '.gzero.csv', '.mode.csv', '.obdmode.csv', '.laps.csv', '.drag.csv')
KEEP_DAYS = 30
DAY = 86400
LOOK_AGAIN = 1800  # Seconds until the cards are looked through again for runs received by hand.
FIRST_RETRY, MAX_RETRY = 60, 3600
ATTEMPTS = 3  # The Web's errors about one run's files, after which they wait for the next start of the app.
NAME = 'web.files'  # His choices, a file of their own: older versions, which would drop them from settings.json, leave it.
FULL = '記録ファイル：Web の空きがありません'
_ROUTES, _NEIGHBOURS = Path('/proc/net/route'), Path('/proc/net/arp')


class Network(NamedTuple):
    mark: str  # Its gateway's hardware address, hashed.
    phone: bool  # A phone's tether, by all signs: it makes up its address, and an iPhone's network is always the same.


def network():
    """The Network in use, or None if it cannot be told."""
    try:
        routes = [line.split() for line in _ROUTES.read_text().splitlines()[1:]]
        routes = [r for r in routes if len(r) > 7 and r[1] == r[7] == '00000000' and int(r[3], 16) & 2]
        if not routes:
            return None
        route = min(routes, key=lambda r: int(r[6]))
        gateway = '.'.join(str(byte) for byte in reversed(bytes.fromhex(route[2])))
        for line in _NEIGHBOURS.read_text().splitlines()[1:]:
            address, _, flags, hardware, _, interface = line.split()[:6]
            if address == gateway and interface == route[0] and int(flags, 16) & 2 and hardware.strip('0:'):
                return Network(hashlib.sha256(b'KISEKI-NETWORK-1:' + hardware.lower().encode()).hexdigest()[:32],
                               bool(int(hardware[:2], 16) & 2) or gateway.startswith('172.20.10.'))
    except (OSError, ValueError, IndexError):
        pass
    return None


class _Paused(Exception):
    """Something else comes first: the rest later."""


class RawFiles:
    """The auto-send worker's. `off`, `delete`, `networks` and `told` are the owner's, kept in NAME."""

    def __init__(self, auto):
        self.auto = auto
        self.off = False
        self.delete = False  # Delete runs KEEP_DAYS after the Web has everything.
        self.networks = ()  # Marks of tethers by which they may go all the same.
        self.told = False  # He was told that they go: where he turned auto-send on, or once after the update.
        self.untold = False  # There are files to send, but for that: the UI's to say.
        self.progress = None  # (files done, files) of the run under way, for the status line.
        self.full = False
        self._left = None  # Runs to look at, or None: look through the cards.
        self._looked = 0
        self.terms = False  # Held up until the owner accepts the Web's new terms.
        self._next = 0  # auto.clock() before which nothing is tried.
        self._failures = 0
        self._errors, self._skipped = {}, set()
        self._hashes = {}  # name -> (size, mtime_ns, sha256) of the run under way.
        self._load()

    def _load(self):
        try:
            saved = json.loads(read_private(self.auto.folder / NAME, 4096) or b'{}')
        except (OSError, ValueError, RecursionError):
            return
        if isinstance(saved, dict):
            self.off, self.delete, self.told = (saved.get(key) is True for key in ('off', 'delete', 'told'))
            marks = saved.get('networks')
            if isinstance(marks, list):
                self.networks = tuple(mark for mark in marks if isinstance(mark, str))

    @property
    def on(self):
        return self.auto.choice == 'full' and not self.off

    def choose(self, **changes):
        """His word on any of `off`, `delete`, `networks` and `told`. False: it holds until the app ends only."""
        for key, value in changes.items():
            setattr(self, key, value)
        self.untold &= not self.told
        self.restart()
        self.auto.kick()
        try:
            write_private(self.auto.folder / NAME, json.dumps(
                {key: getattr(self, key) for key in ('off', 'delete', 'networks', 'told')}).encode())
        except OSError:
            return False
        return True

    def allows(self, net):
        return net is not None and (not net.phone or net.mark in self.networks)

    def restart(self):
        self._left, self._next, self.full, self.terms = None, 0, False, False

    def await_terms(self, wait):
        """The Web takes the files only once its new terms are accepted. The runs, the order to delete everything and
        the rest of the worker go on meanwhile."""
        self.terms, self._next = True, self.auto.clock() + wait
        return wait

    def terms_seen(self):
        """KISEKI Web was opened, often right after accepting them."""
        if self.terms:
            self._next = 0

    def look(self):
        """A run was received: its files may follow."""
        self._left = None

    def step(self, key, target, stop):
        """After the runs. Seconds until the next piece of work, or None if there is none."""
        auto, now = self.auto, self.auto.clock()
        if not self.on or auto.recording or now < self._next or stop.is_set():
            return None if not self.on or auto.recording else max(1, self._next - now)
        self.terms = False  # Until this look at it says so again.
        if self._left is None or now - self._looked >= LOOK_AGAIN:
            self._look(now)
        if not self._left:
            return None
        if not self.allows(network()):
            return None
        device = auto.device
        device.probe(stop)
        if device.files is None or not device.supports_auto:
            self._next = now + LOOK_AGAIN
            return None
        if not self.told:
            self.untold = True
            return None  # Until choose(told=True).
        device.recheck(key, target, stop)
        session, folder, card = self._left[0]
        try:
            self._one(key, session, folder, card, stop)
        except _Paused:
            return 5
        except FileNotFoundError:
            pass  # Deleted meanwhile.
        except WebError as exc:
            if exc.reason == 'files_full':
                self.full, self._next = True, now + DAY
                return None
            if exc.reason in ('gone', 'no_run'):
                if exc.reason == 'gone':
                    self._mark(folder, session, 'gone')
                self._skipped.add(session.path)
            elif exc.reason in ('busy', 'limited'):
                return max(1, max(device.busy_at, device.retry_at) - monotonic())
            elif exc.reason in ('restart', 'invalid', 'server', 'protocol', 'conflict', 'too_large'):
                self._errors[session.path] = errors = self._errors.get(session.path, 0) + 1
                if errors < ATTEMPTS:
                    return self._later()
                self._skipped.add(session.path)
            elif exc.reason == V2_REFUSED:  # Not for this owner (yet).
                self._next = now + DAY
                return None
            else:
                raise
        except (OSError, HTTPException) as exc:
            if isinstance(exc, InterruptedError):
                raise
            return self._later()
        except (ValueError, KeyError, TypeError, csv.Error):
            self._skipped.add(session.path)
        finally:
            self.progress = None
        self._left.popleft()
        self._hashes.clear()
        self._failures, self.full = 0, False
        return 1

    def _later(self):
        self._failures += 1
        wait = min(MAX_RETRY, FIRST_RETRY * 2 ** (self._failures - 1))
        self._next = self.auto.clock() + wait
        return wait

    def _look(self, now):
        found = []
        for folder, card in self.auto.roots():
            try:
                sessions = whole_runs(folder, card, self.auto.where[2])
            except OSError:
                continue
            for session in sessions:
                if session.path not in self._skipped and (self._missing(session) or self._old(session)):
                    found.append((session, folder, card))
        self._left, self._looked = deque(sorted(found, key=lambda run: run[0].path.name)), now

    def _missing(self, session):
        """Whether the Web may take files of the run that it does not have: all, or some that it did not take before."""
        if session.kept is None:
            return True
        names, taken = session.kept.get('names'), self.auto.device.files
        return (session.kept.get('state') == 'complete' and isinstance(names, list) and taken is not None
                and any(suffix[1:] in session.parts and suffix not in names and suffix in taken['names']
                        for suffix in SUFFIXES))

    def _old(self, session):
        """Whole on the Web, and to be deleted here by now: KEEP_DAYS after it was saved there."""
        kept = session.kept or {}
        if not (self.delete and kept.get('state') == 'complete' and kept.get('whole') is True):
            return False
        try:
            saved = datetime.fromisoformat(kept['sent_utc']).timestamp()
        except (KeyError, TypeError, ValueError):
            return False
        return self.auto.wall() - saved >= KEEP_DAYS * DAY

    def _files(self, session, folder, card, stop):
        """([(name, size, sha256)] to declare, whether these are all that belong to the run, the names of the empty ones)."""
        names, largest = self.auto.device.files['names'], self.auto.device.files['largest']
        files, whole, empty = [], True, []
        with _directory(folder, card) as fd:
            for suffix in SUFFIXES:
                try:
                    source = _regular(fd, session.path.stem + suffix)
                except FileNotFoundError:
                    continue
                with source:
                    info = os.fstat(source.fileno())
                    if not info.st_size:
                        empty.append(suffix)
                        continue
                    if suffix not in names or info.st_size > largest:
                        whole = False
                        continue
                    known = self._hashes.get(suffix)
                    if known is None or known[:2] != (info.st_size, info.st_mtime_ns):
                        digest = hashlib.sha256()
                        while block := source.read(1 << 20):
                            self._pause(stop)
                            digest.update(block)
                        known = self._hashes[suffix] = info.st_size, info.st_mtime_ns, digest.hexdigest()
                    files.append((suffix, info.st_size, known[2]))
        return files, whole, empty

    def _pause(self, stop):
        if stop.is_set():
            raise InterruptedError
        if self.auto.recording or self.auto.interrupted or not self.on:
            raise _Paused

    def _one(self, key, session, folder, card, stop):
        device, path = self.auto.device, session.path
        if path in (self.auto.held, self.auto.where[2]):
            raise _Paused
        files, whole, empty = self._files(session, folder, card, stop)
        marker = _marker(folder, card, path)
        answers = device.declare_files(key, marker, drive_id(path), files, stop)
        done = sum(upload is None for upload, _, _ in answers)
        if not self._missing(session):
            if whole and done == len(files) and files and self._old(session):
                delete_runs(folder, card, {path.stem})
                print(f'Web files: {path.stem} deleted here, all on the Web', flush=True)
            else:
                self._skipped.add(path)
            return
        self.progress = done, len(files)
        for (suffix, size, _), (upload, count, held) in zip(files, answers):
            if upload is None:
                continue
            complete = False
            for index in range(count):
                if index in held:
                    continue
                self._pause(stop)
                if not self.allows(network()):
                    raise _Paused
                complete, held = device.send_block(key, upload, index, count, self._member(
                    folder, card, path.stem + suffix, index, size), stop)
            if not complete:
                raise WebError('記録ファイルは未確認です', 'restart')
            done += 1
            self.progress = done, len(files)
        if self._mark(folder, session, 'complete', names=[suffix for suffix, _, _ in files] + empty, whole=whole):
            print(f'Web files: {path.stem} {len(files)} files -> complete', flush=True)

    def _member(self, folder, card, name, index, size):
        """Block `index` of the file as one gzip member."""
        block = self.auto.device.files['block']
        with _directory(folder, card) as fd, _regular(fd, name) as source:
            source.seek(index * block)
            data = source.read(block)
        if len(data) != min(block, size - index * block):
            raise ValueError('Recording changed')
        deflater = zlib.compressobj(6, zlib.DEFLATED, 31)
        return deflater.compress(data) + deflater.flush()

    @staticmethod
    def _mark(folder, session, state, **more):
        try:
            mark_files(folder, session.path, state, **more)
        except OSError:
            return False  # The Web says so again next time.
        return True


def _marker(folder, card, path):
    """The ID the run was sent with (`.closed`)."""
    with _directory(folder, card) as fd, _regular(fd, path.stem + '.closed') as source:
        return source.read(34).decode('ascii').strip()
