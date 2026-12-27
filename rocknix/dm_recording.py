# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One private recording per session. Only the writer thread touches the card."""
import csv
import math
import os
import secrets
import threading
from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Full, Queue
from uuid import uuid4
import time as _clocks
from time import clock_gettime, monotonic, time

import dm_pids
import dm_power
from dm_obd import FIELDS as OBD_FIELDS
from dm_timing import PositionTimer


# Seconds between commits (fsync) of the open files: fewer journal commits on the card, and a
# power cut loses at most this much. Results, a stop and a VBO date change commit at once.
SYNC_S = 5
LOW_BATTERY_PCT, LOW_BATTERY_SYNC_S = 5, 1  # Near empty, back to a commit every second.
MIN_FREE = 100 * 1024**2  # Less free space on the card is a write failure.
# A card that has not finished a write or a commit for this long (s) takes no rows now. They wait in the queue.
LATE_S = 10
# After a write failure, how often the writer checks whether the card takes writes again.
RESUME_S = 10
# Results noted beside a run that a new file of the same recording carries over: what it is in.
_CARRIED = ('.mode.csv', '.obdmode.csv')
# The G zero in use on screen, beside the run: a row when it changes, blank once released. The rows of
# the recording itself keep the raw G. For the card only; the Web is not sent it.
ZERO = '.gzero.csv'
# All the car gives over OBD beside the gauges, as bytes and as values (dm_pids.COLUMNS): a row for each reply,
# without its blank end. (0.8.2 and 0.8.3 noted fuel alone, in `.fuel.csv`.)
CAR = '.car.csv'
_ASIDES = {ZERO: ('G zero', b'received_utc,zero,pitch_deg,roll_deg,heading_deg\n'),
           CAR: ('Car data', ('received_utc,' + ','.join(dm_pids.COLUMNS) + '\n').encode())}
# The values the Web takes in one recording (max_values, announced), unless it announced another.
# A recording goes on in a new file before a row would take it past this: every file can be sent.
MAX_VALUES = 6_000_000
# Values one row adds as the Web counts a detail with location (dm_web_v2): a GPS row its 9 GPS
# and 6 IMU channels, an OBD row its one reading.
GPS_ROW_VALUES, OBD_ROW_VALUES = 15, 1
# Kept free in a file that has the car's other readings, which come between the rows: up to twenty or so in each.
_CAR_ROOM = 200
# Between the last row before a pause and the first after it lies more than this (s), however short the pause: the
# statistics and the Web join rows up to 2 s apart, and nothing may be counted or drawn across a pause.
PAUSE_GAP_S = 2.1
_WEEK_MS = 604_800_000  # iTOW counts from 0 again.
_COMMIT = None, None, None  # Queued as a pause begins: what came before it goes to the card at once.
_NEXT = object()  # _record(): the file set is closed; go on in a new one from the next item.
# Rows are stamped with the wall clock read once, at a recording's first sample, plus the time
# elapsed since on a clock that never steps (CLOCK_BOOTTIME also runs through sleep). A time sync
# while recording never moves a row back, or days on.
_BOOTTIME = getattr(_clocks, 'CLOCK_BOOTTIME', None)  # Linux.


def _elapsed():
    return clock_gettime(_BOOTTIME) if _BOOTTIME is not None else monotonic()


class CardFull(OSError):
    """Less than MIN_FREE left on the recording card."""


COLUMNS = {
    'itow_ms': 'itow_ms', 'fix': 'fix', 'satellites': 'sats', 'lat_deg': 'lat', 'lon_deg': 'lon',
    'alt_msl_m': 'altitude_m', 'speed_kmh': 'speed_gnss', 'heading_deg': 'heading',
    'hacc_m': 'hacc_m', 'pdop': 'pdop', 'ax_g': 'lon_g', 'ay_g': 'lat_g', 'az_g': 'vert_g',
    'roll_dps': 'roll_dps', 'pitch_dps': 'pitch_dps', 'yaw_dps': 'yaw_dps', 'gps_utc': 'utc',
    # The RaceBox's own fix status, fix flags and coordinate flags, as received (fix above is decoded
    # from them): a dropped valid flag tells from a real loss of fix. Last, for the card only.
    'fix_status': 'fix_status', 'fix_flags': 'fix_flags', 'coord_flags': 'coord_flags',
}


def _stamp(received):
    return datetime.fromtimestamp(received, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def _vbo_header(out, utc, course):
    # https://developers.racelogic.co.uk/Portal/Tutorials/tutorialVBOfilestructure.html
    # A unit line for each channel that is not one of Racelogic's standard ones: the last four.
    out.write(f'File created on {utc:%d/%m/%Y at %H:%M:%S}\n\n'
              '[header]\nsatellites\ntime\nlatitude\nlongitude\nvelocity kmh\nheading\nheight\n'
              'long accel g\nlat accel g\nvertacc\nrollrate\npitchrate\nyawrate\n\n'
              '[channel units]\ng\ndeg/s\ndeg/s\ndeg/s\n\n'
              '[comments]\nKISEKI / RaceBox Micro\n\n')
    if course:
        out.write('[laptiming]\n')
        for index, distance in enumerate((0, *course.sectors_m)):
            lat, lon = course.latlon_at(distance)
            angle = math.radians(course.heading_at(distance))
            dx = PositionTimer.CORRIDOR_M * math.cos(angle) / course.kx
            dy = -PositionTimer.CORRIDOR_M * math.sin(angle) / 110540
            # Gates use longitude first, data rows latitude first. West is positive.
            kind = 'Split' if index else 'Start'
            out.write(f'{kind} {-60*(lon-dx):+.6f} {60*(lat-dy):+.6f} '
                      f'{-60*(lon+dx):+.6f} {60*(lat+dy):+.6f}\n')
        out.write('\n')
    out.write('[column names]\nsats time lat long velocity heading height longacc latacc '
              'vertacc rollrate pitchrate yawrate\n\n[data]\n')


def _vbo_row(out, f):
    t = f['utc']
    out.write(f"{f['sats']:03} {t:%H%M%S}.{t.microsecond//1000:03} "
              f"{60*f['lat']:+013.6f} {-60*f['lon']:+013.6f} {f['speed_gnss']:07.3f} "
              f"{round(f['heading'], 5) % 360:09.5f} {f['altitude_m']:+010.3f} {f['lon_g']:+07.3f} "
              f"{f['lat_g']:+07.3f} {f['vert_g']:+07.3f} {f['roll_dps']:+08.2f} "
              f"{f['pitch_dps']:+08.2f} {f['yaw_dps']:+08.2f}\n")


@contextmanager
def _directory(folder, device):
    # Pin the selected mount before mkdir. A detached TF2 must never redirect
    # a later CSV, VBO or marker creation to the underlying TF1 directory.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open(folder.parent, flags)
    try:
        if device is not None and os.fstat(root).st_dev != device:
            raise OSError('recording mount changed')
        try:
            os.mkdir(folder.name, 0o700, dir_fd=root)
        except FileExistsError:
            pass
        fd = os.open(folder.name, flags, dir_fd=root)
    finally:
        os.close(root)
    try:
        if device is not None and os.fstat(fd).st_dev != device:
            raise OSError('recording directory changed')
        yield fd
    finally:
        os.close(fd)


def _private_file(path, fd, newline='\r\n'):
    return open(path.name, 'x', encoding='ascii', newline=newline,
                opener=lambda name, flags: os.open(name, flags, 0o600, dir_fd=fd))


def write_session(path, session, fd):
    """Which recording `path` belongs to, beside it (`.session`): the ID every file has that he started and
    stopped as one, across restarts of the app. Written whole or not at all. For the card only."""
    temporary = f'.{path.stem}.session'
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        try:
            os.write(handle, session.encode('ascii'))
            os.fsync(handle)
        finally:
            os.close(handle)
        os.replace(temporary, path.with_suffix('.session').name, src_dir_fd=fd, dst_dir_fd=fd)
    except OSError:
        with suppress(OSError):
            os.unlink(temporary, dir_fd=fd)
        raise
    os.fsync(fd)


class SessionLog:
    def __init__(self, folder: Path | None, course=None, *, device=None, enabled=True, max_values=MAX_VALUES,
                 session=None, paused=False):
        self.device = device
        self.max_values = max_values
        self.enabled = enabled and folder is not None
        self.session = session  # See write_session. None: not noted.
        self._has_samples = False
        self.last_at = None  # _elapsed() at the last sample.
        self.paused = paused  # On, and nothing is written: see pause().
        # Only what was measured from then on (_elapsed()) is written. None: everything, no pause to look back to.
        self._from = math.inf if paused else None
        self._tow = None  # iTOW of the last GPS row.
        self.folder = folder
        self.course = course
        # (mode, course id): the UI says what it is in. Changes are noted beside the run (`.mode.csv`).
        self.hint = self._hinted = None
        # ('auto' or 'manual', pitch, roll, heading in degrees) or None: the UI says which G zero it shows.
        self.zero = self._zeroed = None
        self._zero_row = None  # The writer's: the last one noted, for the next file of the recording.
        # What holds for the whole OBD connection (dm_pids.lasting), as (values, raw): every file of the recording
        # begins with it.
        self.known = None
        self._origin = None  # Wall clock minus _elapsed() at the first sample.
        # How OBD was read (multi or single PIDs), noted beside the run when it changes (`.obdmode.csv`).
        self._obd_mode = None
        self.error = False
        # Why error is set, by stable name: 'stalled' (the card fell a minute behind: samples are
        # dropped until the writer catches up, then a new file), 'failed' (a write failed) or 'full'
        # (under MIN_FREE left), both a new file once the card takes writes again, or 'halted' (an
        # unexpected error: recording stops).
        self.trouble = None
        # Files started automatically after trouble (the UI says so), and when the last one was (monotonic).
        self.resumes, self.resumed_at = 0, None
        self._carried = {}  # suffix -> (header, last row) of _CARRIED, for the next file.
        self._closing = threading.Event()
        self._busy = None  # The writer's: since when (monotonic) it is at work on what it took from the queue.
        # When (monotonic) its card was last known to be there: found for it, or written to again after trouble.
        self.since = monotonic()
        self.path = None
        # (resumes when it was opened, path) of every file so far: which samples went where (dm_stats).
        self.files = []
        self.video = None
        self.obd = None
        # A minute of card stall at multi-PID OBD rates (four rows a request, up to 100 a second)
        # beside 25 Hz GPS. Items share the dicts the display gets: a few MB at most.
        self._pending = Queue(maxsize=60 * 125)
        self._worker = threading.Thread(target=self._write, name='drive-log', daemon=True)

    def start(self):
        if self.enabled:
            self._worker.start()

    def pause(self, paused):
        """From now on nothing is written, here and in the files beside it, until pause(False): then the same file
        goes on, more than PAUSE_GAP_S after its last row. The hub calls it, under the lock of its samples."""
        self.paused = paused
        if not paused:
            now = _elapsed()
            self._from = now if self.last_at is None else max(now, self.last_at + PAUSE_GAP_S)
            return
        self._from = math.inf
        if self._has_samples and not self.error:
            with suppress(Full):  # A card that is behind commits it soon enough.
                self._pending.put_nowait(_COMMIT)

    def _next(self, timeout=None):
        """The writer's next item. While it waits for one, nothing is due."""
        self._busy = None
        try:
            return self._pending.get(timeout=timeout)
        finally:
            self._busy = monotonic()

    @property
    def late(self):
        """The card keeps the writer waiting: a write that hangs is no error before the queue is full."""
        if not self.enabled or self.error:
            return False
        busy = self._busy  # After error: see _resumed.
        return busy is not None and monotonic() - busy >= LATE_S

    @property
    def waits(self):
        """In a pause, or so soon after it that nothing measured is written yet."""
        return self._from is not None and _elapsed() < self._from

    def takes(self, age=0.0, tow=None):
        """Whether a sample received now, measured `age` s ago, is the recording's: not in a pause, nor what was measured
        in one and held back by the radio. `tow`: a GPS sample's iTOW."""
        if self._from is None:
            return True
        if _elapsed() - age < self._from:
            return False
        if tow is not None:
            if self._tow is not None and (tow - self._tow) % _WEEK_MS <= PAUSE_GAP_S * 1000:
                return False
            self._from = None
        return True

    def _enqueue(self, item):
        """True once queued; False when dropped (stopped, or in trouble)."""
        if self.enabled and not self.error:
            try:
                self._pending.put_nowait(item)
                return True
            except Full:
                self.trouble, self.error = 'stalled', True
                print('Recording stalled: microSD write queue full', flush=True)
        return False

    def append(self, frame, measured=None):
        """When the sample was received (the wall clock its row is stamped with), or None if it was dropped."""
        self._has_samples = True
        self.last_at = now = _elapsed()
        if measured is None:
            self._tow = frame['itow_ms']
        if self._origin is None:
            self._origin = time() - now
        received = self._origin + now
        queued = self._enqueue((received, frame, measured))
        # A change is noted once it is queued: one dropped in a card outage goes to the next file.
        multi = frame.get('obd_multi') if measured is not None else None
        if multi is not None and multi != self._obd_mode and self._result(
                '.obdmode.csv', ('received_utc', 'obd_mode'), [(_stamp(received), 'multi' if multi else 'single')]):
            self._obd_mode = multi
        hint = self.hint
        if hint is not None and hint != self._hinted and self._result(
                '.mode.csv', ('received_utc', 'mode', 'course'), [(_stamp(received), *hint)]):
            self._hinted = hint
        zero = self.zero
        if zero != self._zeroed and self._note(ZERO, (_stamp(received), *(zero or ('',) * 4))):
            self._zeroed = zero
        return received if queued else None

    def car(self, values, raw):
        """What the car gave beside the gauges (dm_pids), beside a run that has samples."""
        if self._has_samples and not self.paused:
            self._note(CAR, (_stamp(self._origin + _elapsed()), *dm_pids.row(values, raw)))

    def _note(self, suffix, row):
        """True once queued. Never the recording's trouble: a queue half full (a card that is behind), for
        CAR's many rows an eighth, is left to the samples."""
        room = self._pending.maxsize // (8 if suffix == CAR else 2)
        if not self.enabled or self.error or self._pending.qsize() > room:
            return False
        with suppress(Full):
            self._pending.put_nowait((None, (suffix, None, row), None))
            return True
        return False

    def _write_aside(self, fd, suffix, rows):
        """Append `rows` to ZERO or CAR, once the samples before them are on the card. A failure is a line in
        app.log and those rows lost: the recording goes on as if there were no such file. CAR, written at
        every commit, is left to the system to bring to the card: one more fsync each time is not worth it."""
        if not rows:
            return
        name, (what, header) = self.path.with_suffix(suffix).name, _ASIDES[suffix]
        try:
            try:
                lines = ''.join(','.join(map(str, row)) + '\n' for row in rows).encode('ascii')
            finally:
                rows.clear()
            handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                size = os.fstat(handle).st_size
                lines = lines if size else header + lines
                try:
                    if os.write(handle, lines) != len(lines):
                        raise OSError('incomplete write')
                    if suffix != CAR:
                        os.fsync(handle)
                except OSError:
                    with suppress(OSError):  # No torn piece left behind.
                        os.ftruncate(handle, size) if size else os.unlink(name, dir_fd=fd)
                    raise
            finally:
                os.close(handle)
        except Exception as exc:  # noqa: BLE001 - nothing here may end or hold up the recording.
            print(f'{what} not noted:', type(exc).__name__, flush=True)

    def lap(self, lap):
        header = ('lap', 'time_s', *(f'sector_{i+1}_s' for i in range(len(lap.sectors))))
        self._result('.laps.csv', header, [(lap.number, lap.time, *lap.sectors)])

    def drag(self, run):
        self._result('.drag.csv', run.HEADER, list(run.rows()))

    def _result(self, suffix, header, rows):
        """Queue rows beside the run (True once queued): never in an empty one, nor in a pause."""
        return self._has_samples and not self.paused and self._enqueue((None, (suffix, header, rows), None))

    def close(self):
        self.enabled = False
        self._closing.set()
        while self._worker.is_alive():
            try:
                self._pending.put(None, timeout=.2)
                self._worker.join()
            except Full:
                continue

    def _sync(self, fd, *files):
        """Commit `files` to the card. Returns the seconds until the next commit is due."""
        files = [out for out in files if out]
        for out in files:
            out.flush()
        for out in files:
            os.fsync(out.fileno())
        self._room(fd)
        pct, _ = dm_power.handheld_battery()
        return LOW_BATTERY_SYNC_S if pct is not None and pct <= LOW_BATTERY_PCT else SYNC_S

    @staticmethod
    def _room(fd):
        free = os.fstatvfs(fd)
        if free.f_bavail * free.f_frsize < MIN_FREE:
            raise CardFull('less than 100 MiB free')

    def _write(self):
        item = self._next()
        while item is not None:
            if item[0] is None and (item is _COMMIT or item[1][0] == CAR):
                # No file is open. One begins with a sample: what holds for the car stands first in it, with that time.
                item = self._next()
                continue
            try:
                with _directory(self.folder, self.device) as fd:
                    self._room(fd)  # Before any file: a full card never gets an empty one.
                    item = self._record(fd, item)
            except Exception as exc:  # noqa: BLE001 - a dead writer would leave 記録中 showing over nothing.
                card = isinstance(exc, OSError)
                self.trouble = 'full' if isinstance(exc, CardFull) else 'failed' if card else 'halted'
                self.error = True
                print('Recording stopped:', type(exc).__name__, flush=True)  # Messages may carry file names.
                if not card:
                    self.enabled = False
                    return
                item = self._resume()
                continue
            if item is _NEXT:
                item = self._next()

    def _resume(self):
        """After a write failure: once the card takes writes again (checked every RESUME_S), go on in a
        new file with what is queued. The failed file is left for recovery. None once stopped."""
        while not self._closing.wait(RESUME_S):
            if self._writable():
                self._resumed()
                return self._next()
        return None

    def _resumed(self):
        self.resumes += 1  # First: every sample queued from here is one of the new file's.
        self.since = self._busy = monotonic()  # Before error goes: what was slow or missing was the trouble's.
        self.trouble, self.error = None, False  # The receivers queue samples again from here.
        self.resumed_at = monotonic()
        print('Recording resumed in a new file', flush=True)

    def _writable(self):
        """The recording folder takes a committed write and has room (a probe file, removed again)."""
        probe = '.kiseki-write-check'
        try:
            with _directory(self.folder, self.device) as fd:
                self._room(fd)
                handle = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                try:
                    os.write(handle, b'0')
                    os.fsync(handle)
                finally:
                    os.close(handle)
                    os.unlink(probe, dir_fd=fd)
            return True
        except OSError:
            return False

    def _mark_closed(self, fd):
        marker = self.path.with_suffix('.closed')
        with _private_file(marker, fd) as out:
            try:
                out.write(uuid4().hex)
                out.flush()
                os.fsync(out.fileno())
            except OSError:
                os.unlink(marker.name, dir_fd=fd)
                raise

    def _record(self, fd, item):
        """One file set, from item on. Returns None once stopped, else _NEXT (the card caught up after a
        stall) or the item that would take this set past max_values: this set is closed and the
        recording goes on in a new one."""
        started = item[0] if item[0] is not None else self._origin + _elapsed()
        prefix = datetime.fromtimestamp(started).strftime('racebox-%Y%m%d-%H%M%S-')
        path = self.folder / f'{prefix}{secrets.token_hex(4)}.csv'
        with _private_file(path, fd, newline='') as out, ExitStack() as files:
            self.path, self.video, self.obd = path, None, None
            self.files.append((self.resumes, path))
            raw = csv.writer(out)
            raw.writerow(('received_utc', *COLUMNS))
            video = obd = last = None
            results = {}

            def result(suffix, header, rows):
                if suffix not in results:
                    file = files.enter_context(_private_file(self.path.with_suffix(suffix), fd))
                    results[suffix] = file, csv.writer(file, lineterminator='\n')
                    results[suffix][1].writerow(header)
                results[suffix][1].writerows(rows)
                if suffix in _CARRIED:
                    self._carried[suffix] = header, rows[-1]

            for suffix, (header, row) in list(self._carried.items()):
                result(suffix, header, [(_stamp(started), *row[1:])])  # A new file: what the run is in.
            asides = {ZERO: [(_stamp(started), *self._zero_row)] if self._zero_row else [],
                      CAR: [(_stamp(started), *dm_pids.row(*self.known))] if self.known else []}

            noted = self.session is None

            def commit():
                nonlocal noted
                wait = self._sync(fd, out, video, obd, *(f for f, _ in results.values()))
                if not noted:
                    noted = True
                    try:
                        write_session(self.path, self.session, fd)
                    except Exception as exc:  # noqa: BLE001 - beside the recording: it goes on without.
                        print('Session not noted:', type(exc).__name__, flush=True)
                for suffix, rows in asides.items():
                    self._write_aside(fd, suffix, rows)
                return wait

            deadline = 0
            dirty = False
            following = None
            values = room = 0
            while item is not None:
                received, data, measured = item
                if received is not None:
                    weight = GPS_ROW_VALUES if measured is None else OBD_ROW_VALUES
                    if values and values + weight + room > self.max_values:
                        following = item  # The first row of the next file.
                        break
                    values += weight
                if item is _COMMIT:
                    deadline = 0
                elif received is None and data[0] in asides:
                    asides[data[0]].append(data[2])  # With the next commit, after the samples.
                    if data[0] == ZERO:
                        self._zero_row = data[2][1:] if data[2][1] else None
                    else:
                        cells = data[2][1:]
                        if read := (sum(cell != '' for cell in cells[1 + len(dm_pids.TEXTS):])
                                    + len(dm_pids.undecoded(cells[0]))):
                            values, room = values + read, _CAR_ROOM
                elif received is None:
                    result(*data)
                    deadline = 0  # A lap or drag result is committed at once.
                elif measured is not None:
                    if not obd:
                        self.obd = self.path.with_suffix('.obd.csv')
                        obd = files.enter_context(_private_file(self.obd, fd))
                        readings = csv.writer(obd, lineterminator='\n')
                        names = ('speed_kmh' if k == 'speed_obd' else k for k in OBD_FIELDS)
                        readings.writerow(('received_utc', *names))
                    readings.writerow((_stamp(received), *(data[k] if k == measured else None for k in OBD_FIELDS)))
                else:
                    raw.writerow((_stamp(received), *(data[field] for field in COLUMNS.values())))
                    utc = data['utc']
                    if data['fix'] == '3D' and utc and (last is None or utc > last):
                        # A VBO clock has no date in each row. Never jump back at midnight.
                        if not last or last.date() != utc.date():
                            if video:
                                self._sync(fd, video)
                                video.close()
                            suffix = f'.{utc:%Y%m%d}.vbo' if last else '.vbo'
                            self.video = self.path.with_suffix(suffix)
                            video = files.enter_context(_private_file(self.video, fd))
                            _vbo_header(video, utc, self.course)
                        _vbo_row(video, data)
                        last = utc
                dirty = True
                if monotonic() >= deadline:
                    deadline = monotonic() + commit()
                    dirty = False
                if self.trouble == 'stalled' and self._pending.empty():
                    following = _NEXT  # Caught up: what was queued is in. Samples dropped meanwhile.
                    break
                try:
                    item = self._next(timeout=max(0, deadline - monotonic()) if dirty else None)
                except Empty:
                    # Due with no new sample: commit on time. The next is due SYNC_S later, not at
                    # the next sample, which would commit twice around every pause in the data.
                    deadline = monotonic() + commit()
                    dirty = False
                    item = self._next()
            if dirty:
                commit()
        self._mark_closed(fd)
        if following is _NEXT:
            self._resumed()
        return following
