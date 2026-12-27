# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The storage light: whether the place chosen for the recordings can take one, and when its disk works.

Whether it can is looked at on a thread of its own (CardWatch), for a dying card may keep any call waiting for as
long as it likes. Nothing is written for it, and nothing here is shared with the recorder, whose own word about its
card (SessionLog.trouble) goes first: see DriveModeUI.card. When the disk works is the kernel's own counter
(DiskLight), of whatever reads or writes there.
"""
from contextlib import suppress
import os
from threading import Event, Thread
import time

from dm_recording import CardFull, SessionLog
from dm_storage import BLOCK


LOOK_S = 3  # Between two looks at the card.
STALE_S = 10  # A look that has not come back for this long says nothing any more: neither good nor bad.
# What a look finds, beside 'ok'. (No card, or mounted read-only from the start: dm_storage.destination has none.)
BAD = ('missing', 'readonly', 'full', 'error')
POLL_S = .1  # Between two readings of the counters.
LIT_S = .12  # However short a burst, its light is seen for this long.


def look(folder, device):
    """'ok' or one of BAD, for a recording folder as dm_storage.destination gives it."""
    if folder is None:
        return 'missing'
    try:
        root = os.open(folder.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if device is not None and os.fstat(root).st_dev != device:
                return 'missing'  # Its mount is gone: this is the folder under it.
            if os.fstatvfs(root).f_flag & os.ST_RDONLY:
                return 'readonly'  # Also where the kernel made it so, after errors.
            SessionLog._room(root)  # As the recorder asks before each file and at every commit.
        finally:
            os.close(root)
    except FileNotFoundError:
        return 'missing'
    except CardFull:
        return 'full'
    except OSError:
        return 'error'
    return 'ok'


class CardWatch:
    """The place chosen (`choose`), looked at every LOOK_S. A thread for each place that was ever chosen: one that
    hangs on its card holds up neither the screen nor a look at the other."""

    def __init__(self, destination):
        self.destination = destination
        self.index = None
        self._seen = {}  # index -> (when, 'ok' or one of BAD, st_dev or None), replaced as a whole.
        self._wakes = {}  # index -> what its thread sleeps on.
        self._running = False

    def start(self):
        self._running = True
        self.choose(self.index)

    def close(self):
        """Nobody waits for a look under way: it may never come back."""
        self._running = False
        for wake in self._wakes.values():
            wake.set()

    def choose(self, index):
        """UI thread, every frame."""
        if index == self.index and (index in self._wakes or not self._running):
            return
        self.index = index
        if not self._running or index is None:
            return
        if index in self._wakes:
            self._wakes[index].set()
        else:
            self._wakes[index] = Event()
            Thread(target=self._run, args=(index,), name=f'kiseki-card-{index}', daemon=True).start()

    def _run(self, index):
        wake, told = self._wakes[index], None
        while self._running:
            wake.clear()
            if index == self.index:
                try:
                    found = self.look(index)
                except Exception as exc:  # noqa: BLE001 - not known, then; the next look tries again.
                    found = type(exc).__name__
                if found != told:
                    told = found
                    print(f'Card: TF{2 - index} {found}', flush=True)
            wake.wait(LOOK_S)

    def look(self, index):
        began = time.monotonic()  # As old as its question, not as its answer.
        folder, device = self.destination(index)
        found = look(folder, device)
        self._seen[index] = began, found, device
        return found

    @property
    def now(self):
        """('ok' or one of BAD, or None while it is not known, st_dev or None) of the place chosen."""
        return self.since(0)

    def since(self, since):
        """`now`, by a look begun at `since` (monotonic) or later."""
        when, found, device = self._seen.get(self.index, (None, None, None))
        if when is None or when < since or time.monotonic() - when > STALE_S:
            return None, None
        return found, device


class DiskLight:
    """'write', 'read' or None: what the disk of a folder does now, by the kernel's counters. UI thread: sysfs
    answers from memory, whatever the card does."""

    def __init__(self, block=BLOCK):
        self.block = str(block)
        self._device = self._last = None  # Sectors (read, written) at the last reading.
        self._due = 0.0
        self._until = {'write': 0.0, 'read': 0.0}

    def update(self, device, now):
        if device != self._device:
            self._device, self._last, self._due = device, None, now
            self._until = dict.fromkeys(self._until, now)
        if device is not None and (now >= self._due or self._due - now > POLL_S):
            self._due = now + POLL_S
            self._count(f'{self.block}/{os.major(device)}:{os.minor(device)}', now)
        return next((what for what, until in self._until.items() if now < until), None)

    def _count(self, path, now):
        try:
            fields = _read(path + '/stat').split()
            read, written, waiting = int(fields[2]), int(fields[6]), int(fields[8])
        except (OSError, ValueError, IndexError):
            self._last = None  # No such file here, or its card went.
            return
        reading = writing = 0
        if waiting:  # Under way and not counted yet: a write that a slow card has not finished.
            with suppress(OSError, ValueError):
                reading, writing = map(int, _read(path + '/inflight').split())
        last, self._last = self._last, (read, written)
        if last is not None and read >= last[0] and written >= last[1]:  # Less: it counts from 0 again.
            reading += read - last[0]
            writing += written - last[1]
        for what, some in (('read', reading), ('write', writing)):
            if some:
                self._until[what] = now + LIT_S


def _read(path):
    handle = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        return os.read(handle, 512)
    finally:
        os.close(handle)
