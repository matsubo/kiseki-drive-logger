# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""統計: the owner's totals for a day, week, month or year, over the recordings on this handheld's cards.

The numbers of a run are those of its details (dm_summary). A closed recording is added up once, in a
low-priority process of its own and only while nothing is recorded or sent, and kept in a small cache on
TF1 (CACHE); the one under way is added up here as its rows are queued, by the same rules. The totals are
the Web's: Japan time, weeks from Monday, a run in the day it started, and a missing value left out of its
own figure alone, never a 0.
"""
from contextlib import suppress
import copy
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
from queue import SimpleQueue
import select
import subprocess
from threading import Event, Thread
from time import monotonic
from typing import NamedTuple

from dm_recording import GPS_ROW_VALUES, OBD_ROW_VALUES
from dm_sessions import _FILE, _directory
from dm_summary import Drive, Figures, sizes_of, version_of
from dm_web_recording import _EPOCH, _OBD, GpsClock, _held
from dm_web_v2 import _command


# In the settings folder, never on a recording card: no recording and never sent. Deleted, it is made again.
CACHE = 'stats.json'
# Another when the rules of dm_summary change: every recording is then added up again.
_RULES = 2
# The numbers on screen change at most this often (s).
REFRESH_S = 1.0
# While a card of recordings is added up, the cache is written at most this often (s), and at the end.
_SAVE_S = 5
# Recordings handed to one child process: their paths are its arguments, which the kernel limits.
_BATCH = 200
# No recording has more: the summary refuses one of over 31 days, and a speed above 540 km/h.
_MOST_MS, _MOST_M = 31 * 86_400_000, 31 * 24 * 540_000
UNITS = ('day', 'week', 'month', 'year')
_JAPAN_S, _EPOCH_DAY = 9 * 3600, date(1970, 1, 1).toordinal()


def day_of(seconds):
    """The day in Japan (its ordinal, as datetime.date's) of a UTC time in seconds."""
    return int((seconds + _JAPAN_S) // 86400) + _EPOCH_DAY


def bounds(unit, day):
    """The first day of the period that holds `day`, and the first after it."""
    if unit == 'day':
        return day, day + 1
    on = date.fromordinal(day)
    if unit == 'week':
        monday = day - on.weekday()
        return monday, monday + 7
    if unit == 'month':
        first = on.replace(day=1)
        return first.toordinal(), (first + timedelta(31)).replace(day=1).toordinal()
    return date(on.year, 1, 1).toordinal(), date(on.year + 1, 1, 1).toordinal()


def title(unit, start, end):
    a, b = date.fromordinal(start), date.fromordinal(end - 1)
    if unit == 'year':
        return f'{a.year}年'
    if unit == 'month':
        return f'{a.year}年{a.month}月'
    text = f'{a.year}年{a.month}月{a.day}日'
    if unit == 'day':
        return f'{text}（{"月火水木金土日"[a.weekday()]}）'
    last = f'{b.day}日'
    if a.month != b.month:
        last = f'{b.month}月{last}'
    if a.year != b.year:
        last = f'{b.year}年{last}'
    return f'{text}〜{last}'


class Run(NamedTuple):
    """One recording: the day it started and its figures, None where it has none."""
    day: int
    duration_ms: int | None = None
    distance_m: int | None = None
    moving_ms: int | None = None
    max_speed_kmh: float | None = None
    pending: bool = False  # Closed, and not added up yet.

    @classmethod
    def of(cls, day, found):
        """`found`: its Figures, or None for a recording that cannot be read (its day by its name)."""
        return cls(day) if found is None else cls(day_of(found.start_ns / 1e9), *found[1:])


class Totals:
    def __init__(self):
        self.runs = self.pending = 0
        self.duration_ms = self.distance_m = self.moving_ms = self.max_speed_kmh = None
        # Runs without the value, left out of that figure alone. (Distance and moving time go together.)
        self.no_duration = self.no_distance = self.no_max = 0

    def add(self, run):
        self.runs += 1
        if run.pending:
            self.pending += 1
            return
        if run.duration_ms is None:
            self.no_duration += 1
        else:
            self.duration_ms = (self.duration_ms or 0) + run.duration_ms
        if run.distance_m is None:
            self.no_distance += 1
        else:
            self.distance_m = (self.distance_m or 0) + run.distance_m
            self.moving_ms = (self.moving_ms or 0) + run.moving_ms
        if run.max_speed_kmh is None:
            self.no_max += 1
        elif self.max_speed_kmh is None or run.max_speed_kmh > self.max_speed_kmh:
            self.max_speed_kmh = run.max_speed_kmh

    @property
    def average_kmh(self):
        """All the distance over all the moving time: never a mean of the runs' averages."""
        return self.distance_m / self.moving_ms * 3600 if self.moving_ms else None


class _Live:
    """One file of the recording under way, added up as its rows are queued."""

    def __init__(self, log, resumes, index, when):
        self.log, self.resumes, self.index = log, resumes, index
        self.day = day_of(when)
        self.values = 0  # As the recorder counts them, to know where it goes on in a new file.
        self.token = None  # Handed over to the Collector (Collector.settle).
        self._clock, self._obd = GpsClock(), None
        self._drive = Drive()

    def add(self, when, data, measured):
        if self._drive is None:
            return
        # Each value goes through the text the recorder writes: the same rounding, the same limits.
        ns = (datetime.fromtimestamp(when, timezone.utc) - _EPOCH) // timedelta(microseconds=1) * 1000
        try:
            if measured is None:
                speed, utc = data.get('speed_gnss'), data.get('utc')
                self._drive.gps(*self._clock.add(ns, data['itow_ms']), data['fix'],
                                '' if speed is None else str(speed), '' if utc is None else str(utc))
            else:
                self._obd = _held(self._obd, ns)
                name = 'speed_kmh' if measured == 'speed_obd' else measured
                self._drive.obd(self._obd, _OBD.index(name), str(data[measured]))
        except ValueError:
            self._drive = None  # As its file will be: unreadable.

    @property
    def path(self):
        """Its file, once the recorder has opened it."""
        files = [path for resumes, path in self.log.files if resumes == self.resumes]
        return files[self.index] if self.index < len(files) else None

    @property
    def figures(self):
        try:
            return self._drive and self._drive.figures()
        except ValueError:
            return None

    @property
    def sound(self):
        """Its figures, or None unless its file holds exactly what was added up here: the card gave no trouble."""
        return None if self.log.resumes or self.log.trouble else self.figures

    @property
    def run(self):
        return Run.of(self.day, self.figures)


class Found(NamedTuple):
    """What the Collector knows, replaced as a whole."""
    runs: tuple = ()  # (path, Run) of every recording on the cards
    settled: int = 0  # Live recordings taken over so far


def _named_day(stem):
    """The day by a recording's name (the handheld's local time), or None for a name with no date in it."""
    day, clock = stem[8:16], stem[17:23]
    try:
        return day_of(datetime(int(day[:4]), int(day[4:6]), int(day[6:]),
                               int(clock[:2]), int(clock[2:4]), int(clock[4:])).timestamp())
    except (ValueError, OverflowError):
        return None


def _entry(value):
    """A cache entry as written: [version, figures or None], or None for anything else."""
    if not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], list):
        return None
    version, found = value
    if found is None:
        return version, None
    if not isinstance(found, list) or len(found) != len(Figures._fields):
        return None
    start, duration, distance, moving, fastest = found
    if (type(start) is not int or not 0 <= start < 2**63 or type(duration) is not int
            or not 0 <= duration <= _MOST_MS or (distance is None) != (moving is None)
            or any(v is not None and (type(v) is not int or not 0 <= v <= most)
                   for v, most in ((distance, _MOST_M), (moving, _MOST_MS)))
            or fastest is not None and (type(fastest) not in (int, float) or not 0 <= fastest <= 540)):
        return None
    return version, Figures(*found)


class Collector:
    """Every recording's figures, on a thread of its own: found on the cards, added up once, kept in CACHE."""

    def __init__(self, folder, cards):
        self.file = folder / CACHE
        self.cards = cards  # () -> (folder, device) of each mounted card
        self.found = None  # Found, once the cards were read
        self.allowed = False  # Nothing is recorded or sent: recordings may be added up.
        self._kept = None  # {folder: {stem: (version, Figures or None)}}, read once
        self._failed = set()  # (path, version) the card would not give: left until the app starts again.
        self._live, self._given, self._taken = SimpleQueue(), 0, 0
        self._saved_at, self._dirty = -_SAVE_S, False
        self._wake, self._quit = Event(), Event()
        self._thread = None

    def start(self):
        self._thread = Thread(target=self._run, name='kiseki-stats', daemon=True)
        self._thread.start()

    def allow(self, allowed):
        """UI thread, every frame."""
        if allowed != self.allowed:
            self.allowed = allowed
            if allowed:
                self._wake.set()

    def look(self):
        """UI thread: read the cards again (統計 was opened)."""
        self._wake.set()

    def settle(self, path, found):
        """UI thread: a recording has closed with these figures (`found` None: not to be relied on, so its
        file is added up like any other). Found.settled reaches the number returned once it is taken over."""
        self._given += 1
        self._live.put((path, found))
        self._wake.set()
        return self._given

    def close(self):
        """After the recorder has closed: keep what it settled."""
        self._quit.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(2)
            if self._thread.is_alive():
                return  # A card that does not answer: added up another time.
        self._take()
        self._save()

    def _run(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            if self._quit.is_set():
                return
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001 - 統計 alone is behind; the next wake tries again.
                print(f'Statistics: unexpected {type(exc).__name__}', flush=True)

    def step(self):
        """Take over what has closed, read the cards, and add up what is new while that is allowed."""
        self._take()
        todo = self._look()
        if todo and self.allowed:
            try:
                self._add_up(todo)
            finally:
                self._save()
        elif self._dirty:
            self._save()

    def _take(self):
        self._load()
        while not self._live.empty():
            path, found = self._live.get()
            self._taken += 1
            if found is None or path is None:
                continue
            try:
                if path.with_suffix('.closed').exists() and (sizes := sizes_of(path)).get('csv'):
                    self._keep(path, version_of(sizes), found)
            except OSError:
                pass  # The card went: its file is added up when it is back.

    def _keep(self, path, version, found):
        self._kept.setdefault(str(path.parent), {})[path.stem] = version, found
        self._dirty = True

    def _look(self):
        """Read the cards. Publishes `found`; returns the closed recordings to add up, newest first."""
        runs, todo = [], []
        for folder, device in self.cards():
            parts = {}
            try:
                with _directory(folder, device) as fd, os.scandir(fd) as files:
                    for file in files:
                        match = _FILE.fullmatch(file.name)
                        if match and match[2] in ('csv', 'obd.csv', 'closed') and file.is_file(follow_symlinks=False):
                            info = file.stat(follow_symlinks=False)
                            parts.setdefault(match[1], {})[match[2]] = info.st_size, info.st_mtime_ns
            except OSError:
                continue  # No such card now. What is known of it stays.
            kept, here = self._kept.get(str(folder), {}), {}
            for stem, sizes in parts.items():
                if 'csv' not in sizes or (day := _named_day(stem)) is None:
                    continue
                path, version = folder / f'{stem}.csv', version_of(sizes)
                known = kept.get(stem)
                if known is not None and known[0] == version:
                    here[stem] = known
                    run = Run.of(day, known[1])
                elif 'closed' not in sizes or (path, tuple(version)) in self._failed:
                    run = Run(day)  # Still open (a crash: recovery closes it), or not to be read now.
                else:
                    run = Run(day, pending=True)
                    todo.append(path)
                runs.append((path, run))
            if len(here) != len(kept):  # Deleted or changed: nothing is kept of those.
                self._kept[str(folder)] = here
                self._dirty = True
        self.found = Found(tuple(runs), self._taken)
        return sorted(todo, key=lambda path: path.name, reverse=True)

    def _add_up(self, paths):
        """In a child process, one line of JSON for each recording as it is done."""
        batch, done = paths[:_BATCH], 0
        child = subprocess.Popen(_command(map(str, batch), 'dm_summary'), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            pipe, buffer = child.stdout.fileno(), b''
            while self.allowed and not self._quit.is_set() and self._live.empty():
                if not select.select([pipe], [], [], .1)[0]:
                    continue
                chunk = os.read(pipe, 1 << 16)
                if not chunk:
                    if done < len(batch):
                        self._died_on(batch[done])
                    if done and done < len(paths):
                        self._wake.set()  # On with the rest; not after a child that did nothing at all.
                    return
                *lines, buffer = (buffer + chunk).split(b'\n')
                for line in lines:
                    self._added(json.loads(line))
                    done += 1
            if not self._live.empty():
                self._wake.set()  # Taken over first; then on from here.
        finally:
            child.kill()
            child.wait()
            child.stdout.close()

    def _died_on(self, path):
        """The child ended without a word at `path`: passed over until the app starts again."""
        with suppress(OSError):
            self._added({'path': str(path), 'version': version_of(sizes_of(path)), 'error': 'its process ended'})

    def _added(self, reply):
        path, version = Path(reply['path']), reply['version']
        if version is None:
            self._wake.set()  # Deleted meanwhile: the cards are read again.
            return
        if 'error' in reply:
            print(f'Statistics: a recording not read: {reply["error"]}', flush=True)
            self._failed.add((path, tuple(version)))
            found = None
        else:
            found = reply['figures'] and Figures(*reply['figures'])
            self._keep(path, version, found)
        self.found = self.found._replace(runs=tuple(
            (at, Run.of(run.day, found)) if at == path else (at, run) for at, run in self.found.runs))
        if monotonic() - self._saved_at >= _SAVE_S:
            self._save()

    def _load(self):
        if self._kept is not None:
            return
        self._kept = {}
        try:
            data = json.loads(self.file.read_bytes())
        except (OSError, ValueError, RecursionError):
            return
        if not isinstance(data, dict) or data.get('rules') != _RULES or not isinstance(data.get('runs'), dict):
            return
        for folder, runs in data['runs'].items():
            if isinstance(runs, dict):
                self._kept[folder] = {stem: entry for stem, value in runs.items() if (entry := _entry(value))}

    def _save(self):
        if not self._dirty:
            return
        self._saved_at, self._dirty = monotonic(), False
        text = json.dumps({'rules': _RULES, 'runs': self._kept}, separators=(',', ':'))
        temporary = self.file.with_suffix('.tmp')
        try:
            self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(out, 'w', encoding='ascii') as stream:
                stream.write(text)
                stream.flush()
                os.fsync(out)
            os.replace(temporary, self.file)
        except OSError as exc:
            print(f'Statistics: not kept: {type(exc).__name__}', flush=True)  # Added up again another time.


class View(NamedTuple):
    """What 統計 shows until the next REFRESH_S."""
    unit: str
    title: str
    earlier: bool  # There is a run before it
    later: bool  # The period we are in, or a run, is after it
    totals: Totals
    live: bool  # The recording under way is in it
    loading: bool


class Stats:
    """The period on screen, and the recording under way. UI thread only, but for `recorded`."""

    def __init__(self, folder, cards):
        self.recorded = SimpleQueue()  # SensorHub.recorded
        self.collector = Collector(folder, cards)
        self.unit = 'day'
        self.day = None  # A day of the period shown, or None for the one we are in.
        self._live = []  # _Live of each file not taken over by the Collector yet, oldest first
        self._ended = []  # (recording, _Live.sound) of each file closed in this run of the app
        self._broken = False  # forget_live
        self._closed = None  # (Found, period, its closed runs' totals, the oldest and the newest run's day)
        self._runs = None, {}  # (Found, its runs by path)
        self._view, self._key, self._at = None, None, 0.0

    def update(self, log, busy):
        """Every frame. `log`: the recorder in use; `busy`: it is writing, or a run is being sent."""
        while not self.recorded.empty():
            self._add(*self.recorded.get())
        for live in self._live:
            if live.token is None and live.log is not log:
                found = live.sound
                live.token = self.collector.settle(live.path, found)
                self._ended.append((live.log.session, found))
        if self._live and self.collector.found is not None:
            settled = self.collector.found.settled
            self._live = [live for live in self._live if live.token is None or live.token > settled]
        self.collector.allow(not busy)

    def _add(self, log, resumes, when, data, measured):
        live = self._live[-1] if self._live else None
        values = GPS_ROW_VALUES if measured is None else OBD_ROW_VALUES
        if live is None or live.log is not log or live.resumes != resumes:
            live = _Live(log, resumes, 0, when)
            self._live.append(live)
        elif live.values + values > log.max_values:
            live = _Live(log, resumes, live.index + 1, when)  # As the recorder does.
            self._live.append(live)
        live.values += values
        live.add(when, data, measured)

    def forget_live(self):
        """After an error in update(): the recording under way is added up from its files, once closed."""
        while not self.recorded.empty():
            self.recorded.get()
        self._live, self._broken = [], True
        self._view = None

    def close(self):
        """After the recorder has closed (SensorHub.close)."""
        self.update(None, True)
        self.collector.close()

    def open(self):
        self._view = None
        self.collector.look()

    def metres(self, session):
        """How far this recording went in this run of the app, over all its files, or None where that is not known."""
        files = [found for one, found in self._ended if one == session]
        files += [live.sound for live in self._live if live.token is None and live.log.session == session]
        return None if self._broken or None in files else sum(found.distance_m or 0 for found in files)

    def run(self, path):
        """The figures of one recording, or None where there are none. Never reads a card."""
        for live in self._live:
            if live.path == path:
                return live.run
        found = self.collector.found
        if found is None:
            return Run(0, pending=True)
        if self._runs[0] is not found:
            self._runs = found, dict(found.runs)
        return self._runs[1].get(path)

    def select(self, unit, now):
        """Another unit: 今日 is today; the others show the period around the one that was open."""
        if self.day is not None:
            self.day = None if unit == 'day' else self._within(unit, bounds(self.unit, self.day)[0], now)
        self.unit = unit

    def step(self, by, now):
        """The previous (-1) or next period: from the oldest run's to the one we are in, or to the newest
        run's where the clock is behind it."""
        view = self.view(now)
        start, end = bounds(self.unit, day_of(now) if self.day is None else self.day)
        if by < 0 and view.earlier:
            self.day = self._within(self.unit, start - 1, now)
        elif by > 0 and view.later:
            self.day = self._within(self.unit, end, now)

    @staticmethod
    def _within(unit, day, now):
        """None in the period we are in: it moves on with the clock."""
        start, end = bounds(unit, day_of(now))
        return None if start <= day < end else day

    def view(self, now):
        """`now`: the time (UTC, s). Made again at most every REFRESH_S, and at once for another period."""
        clock, key = monotonic(), (self.unit, self.day)
        if self._view is None or key != self._key or clock - self._at >= REFRESH_S:
            self._view, self._key, self._at = self._made(day_of(now)), key, clock
        return self._view

    def _made(self, today):
        start, end = bounds(self.unit, today if self.day is None else self.day)
        found = self.collector.found
        live = [(one.path, one.run) for one in self._live]
        paths = frozenset(path for path, _ in live)  # On the card too, and older there.
        period = start, end, paths
        if self._closed is None or self._closed[0] is not found or self._closed[1] != period:
            totals, oldest, newest = Totals(), math.inf, -math.inf
            for path, run in found.runs if found else ():
                if path not in paths:
                    oldest, newest = min(oldest, run.day), max(newest, run.day)
                    if start <= run.day < end:
                        totals.add(run)
            self._closed = found, period, totals, oldest, newest
        *_, totals, oldest, newest = self._closed
        totals, shown = copy.copy(totals), False
        for _, run in live:
            oldest, newest = min(oldest, run.day), max(newest, run.day)
            if start <= run.day < end:
                totals.add(run)
                shown = True
        return View(self.unit, title(self.unit, start, end), oldest < start, end <= max(today, newest), totals, shown,
                    found is None)
