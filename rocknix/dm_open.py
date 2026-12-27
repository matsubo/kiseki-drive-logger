# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The recording the owner started and has not stopped: one session, over every file and every run of the app.

A small note in the settings folder on TF1 (NOTE) is the authority. It is written when he starts, refreshed
while samples come, and removed only when he stops: a crash, a kill, a deploy or an empty battery leaves it,
and the next run of the app goes on by it. Older than MAX_GAP_S it is over.

How long ago that was is certain in the same boot (CLOCK_BOOTTIME). After another one the handheld's clock may
be anything until it is synchronised or the GPS time comes: till then the recording goes on, in doubt, since a
file too many is better than a drive that is lost.

A pause is the owner's too: it is in the note, comes back as a pause, and is over MAX_GAP_S after he made it.
"""
import json
import os
from pathlib import Path
import sys
from threading import Lock, Thread
import time
from uuid import uuid4

from dm_recording import _elapsed


NOTE = 'recording.json'
MAX_GAP_S = 3 * 3600
PAUSE_ENDS_S = 15 * 60  # A pause ends the recording after MAX_GAP_S as well: the screen says so from this long before.
# L2 and R2 held together this long (s) start the recording, or as they are let go pause it or go on; and end it.
CHORD_HOLD_S, END_HOLD_S = 1.0, 3.0
REFRESH_S = 60
_BOOT_ID = Path('/proc/sys/kernel/random/boot_id')
_TIME_ERROR = 5  # adjtimex(2): the clock is not synchronised.


def boot():
    """This boot's random ID, '' where there is none."""
    try:
        return _BOOT_ID.read_text().strip()
    except OSError:
        return ''


def synchronised():
    """Whether the kernel says the wall clock was set from a time source since the boot."""
    if sys.platform != 'linux':
        return True
    import ctypes
    try:  # struct timex, zeroed: modes 0 only reads.
        return ctypes.CDLL(None, use_errno=True).adjtimex(ctypes.create_string_buffer(512)) not in (-1, _TIME_ERROR)
    except (OSError, AttributeError):
        return False


def _number(value):
    return value if type(value) in (int, float) and abs(value) < 1e12 else None


class OpenSession:
    """`id`: 32 random hex digits while a recording is on, else None. UI thread, but for the refreshes."""

    def __init__(self, folder):
        self.file = folder / NOTE
        self.id = None
        self.paused = False  # He paused it: on, and nothing is written until he goes on.
        # In doubt: the true time of the last sample before this boot, and when (_elapsed) going on began.
        self.doubt = None
        self._boot, self._lock = boot(), Lock()
        self._last = self._utc = None  # The last sample, or the pause: _elapsed(), and true time (UTC) if known.
        self.seconds = 0.0  # For how long rows were written, over the runs of the app.
        # How far it went (m), None if that is not known: in the runs of the app before this one, and with this one, as
        # the UI last said.
        self.before = self.metres = 0
        self._counted = None
        self.failed = False  # The note could not be written, or not removed.
        self._saved_at, self._dated, self._thread = 0.0, False, None

    def restore(self):
        """At the start of the app: 'recent' or 'doubt' to go on, 'old' if it is over, 'unreadable', or None."""
        try:
            note = json.loads(self.file.read_bytes())
            session, last = note['session'], _number(note['elapsed'])
            if not (isinstance(session, str) and len(session) == 32 and session.isalnum() and last is not None):
                raise ValueError
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            print('Session: the note cannot be read', flush=True)
            if not isinstance(exc, OSError):
                self.end()  # Of no use another time.
            return 'unreadable'
        now, utc, since, before = _elapsed(), *(_number(note.get(key)) for key in ('utc', 'since', 'before'))
        same = bool(self._boot) and note.get('boot') == self._boot
        if same:
            gap = now - last
            if before is not None and since is not None:
                self.doubt = before, since  # Not settled yet in the run before.
        elif (known := before if utc is None else utc) is None or utc is None and since is not None and last > since:
            gap, known = 0.0, None  # Nothing to tell it by: no true time, or samples came after it, nobody knows when.
        elif not (synchronised() and (gap := time.time() - known) >= 0):
            gap, self.doubt = 0.0, (known, now)
        if gap >= MAX_GAP_S:
            print(f'Session: over, {gap / 3600:.1f} h since its last sample', flush=True)
            self.doubt = None
            self.end()
            return 'old'
        self.id, self.seconds = session, max(0.0, _number(note.get('recorded')) or 0.0)
        self.before = self.metres = _number(note.get('metres'))
        self.paused = note.get('paused') is True  # Up to 0.8.4 it is not known: those go on.
        if same:
            self._last, self._utc = last, utc
        elif self.doubt or known is None:
            self._last = now
        else:  # The last sample as this boot counts, before its start.
            self._last, self._utc = now - gap, known
        print('Session: ' + ('paused' if self.paused else 'going on')
              + (', the clock not known yet' if self.doubt else ''), flush=True)
        self.save()
        return 'doubt' if self.doubt else 'recent'

    def begin(self, utc=None):
        """He starts a recording, or it goes on as another session: `id` anew. save() keeps it."""
        self.id, self.doubt, self.paused = uuid4().hex, None, False
        self.seconds, self._last, self._utc = 0.0, _elapsed(), utc
        self.before = self.metres = 0
        return self.id

    def end(self):
        """He stops it."""
        self.id, self.paused = None, False
        with self._lock:
            try:
                self.file.unlink(missing_ok=True)
                self._sync_folder()
                self.failed = False
            except OSError as exc:
                self._say(exc)

    def pause(self, paused, utc=None):
        """He pauses it, or goes on. `utc`: the true time now, or None. Kept at once."""
        now = _elapsed()
        if utc is not None:
            self._utc = utc
        elif self._utc is not None:
            self._utc += now - self._last
        self._last, self.paused = now, paused
        print('Session: ' + ('paused' if paused else 'going on'), flush=True)
        self.save()

    @property
    def pause_left(self):
        """In how many seconds a pause ends the recording."""
        return MAX_GAP_S - (_elapsed() - self._last)

    def rest(self, utc):
        """Every frame of a pause: when it began, once the true time is known, and the note again where it failed."""
        now = _elapsed()
        if self._utc is None and utc is not None and self.doubt is None:
            self._utc = utc - (now - self._last)
        if self._utc is not None and not self._dated or self.failed and now - self._saved_at >= REFRESH_S:
            self._save_soon()

    def count(self, writing):
        """Every frame: whether rows are being written."""
        now, before = _elapsed(), self._counted
        self._counted = now if writing else None
        if writing and before is not None and now - before < 10:  # Not over a sleep.
            self.seconds += now - before

    def settle(self, utc):
        """In doubt, once the true time (UTC, s) is known: 'recent' or 'old'. Else None."""
        if self.doubt is None or utc is None:
            return None
        before, began = self.doubt
        gap = utc - (_elapsed() - began) - before
        if gap < 0:
            return None  # A clock before the last sample is wrong, whoever set it.
        self.doubt = None
        print(f'Session: {gap / 3600:.1f} h since its last sample before this start', flush=True)
        if self._last == began:  # Nothing received since.
            self._last, self._utc = began - gap, before
            self.save()
        return 'old' if gap >= MAX_GAP_S else 'recent'

    def refresh(self, last, utc):
        """Every frame. `last`: _elapsed() of the last sample recorded, or None; `utc`: the true time now, or None."""
        if self.id is None or last is None or last <= self._last:
            return
        now = _elapsed()
        if utc is not None:
            self._utc = utc - (now - last)
        elif self._utc is not None:
            self._utc += last - self._last
        self._last = last
        due = now - self._saved_at >= REFRESH_S or self._utc is not None and not self._dated  # At once, the first time.
        if due:
            self._save_soon()

    def _save_soon(self):
        if self._thread is None or not self._thread.is_alive():
            self._saved_at, self._dated = _elapsed(), self._utc is not None
            self._thread = Thread(target=self.save, name='kiseki-session', daemon=True)  # TF1 may be slow.
            self._thread.start()

    def save(self):
        with self._lock:
            session = self.id
            if session is None:
                return
            self._saved_at, self._dated = _elapsed(), self._utc is not None
            before, since = self.doubt or (None, None)
            note = {'session': session, 'boot': self._boot, 'elapsed': self._last, 'utc': self._utc,
                    'wall': time.time() - (_elapsed() - self._last), 'recorded': round(self.seconds, 1), 'metres': self.metres,
                    'before': before, 'since': since} | ({'paused': True} if self.paused else {})
            temporary = self.file.with_suffix('.tmp')
            try:
                self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(out, 'w', encoding='ascii') as stream:
                    stream.write(json.dumps(note))
                    stream.flush()
                    os.fsync(out)
                os.replace(temporary, self.file)
                self._sync_folder()
                self.failed = False
            except OSError as exc:
                self._say(exc)

    def _sync_folder(self):
        folder = os.open(self.file.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)

    def _say(self, exc):
        if not self.failed:
            self.failed = True
            print(f'Session: not noted: {type(exc).__name__}', flush=True)
