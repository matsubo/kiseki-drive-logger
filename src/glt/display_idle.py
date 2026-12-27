# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""RG40XX H / ROCKNIX: blank only the internal panel. No suspend or brightness changes."""

import fcntl
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import time


_LOCK = Path('/run/glt-display-inhibit')
_SWAY = '/run/0-runtime-dir/sway-ipc.0.sock'
_PAD = Path('/dev/input/by-path/platform-rocknix-singleadc-joypad-event-joystick')
_EVENT = struct.Struct('@llHHi')  # Linux input_event (native timeval, type, code, value)
_GRAB = 0x40044590  # EVIOCGRAB on aarch64


class Inhibitor:
    """Only actual receiver screens inhibit idle. Close or process death releases the lock."""

    def __init__(self, path=_LOCK):
        self.path = path
        self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._release()

    def _release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def update(self, view):
        self.set_active(view.source == 'BENCH' and view.state.get('motion') != 'stationary')

    def set_active(self, active: bool):
        if not active:
            self._release()
        elif self.fd is None:
            try:
                self.fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                fcntl.flock(self.fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                # Desktop hosts do not run the optional power service. Retry on refresh.
                self._release()


def inhibited(file):
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    fcntl.flock(file, fcntl.LOCK_UN)
    return False


class Pad:
    def __init__(self):
        self.held = set()

    def update(self, kind, code, value):
        if kind == 1:  # EV_KEY
            pressed = value != 0
        elif kind == 3 and code in (0, 1, 3, 4):  # H700 sticks, range ±1800
            pressed = abs(value) >= 400
        else:
            return False
        if pressed:
            self.held.add(code)
        else:
            self.held.discard(code)
        return pressed


class Timer:
    def __init__(self, seconds, now):
        self.seconds = seconds
        self.active(now)

    def active(self, now):
        self.deadline = now + self.seconds

    def due(self, now):
        return now >= self.deadline


def _power(on):
    subprocess.run(['/usr/bin/swaymsg', '-s', _SWAY, '-q', 'output', 'DSI-1', 'power', 'on' if on else 'off'],
                   check=True, timeout=2)


def _peripherals(others, gamepad):
    # Only readiness matters for external input. Don't read any keystrokes.
    paths = set(Path('/dev/input').glob('event*')) - {gamepad}
    for path in others.keys() - paths:
        os.close(others.pop(path))
    for path in paths - others.keys():
        try:
            others[path] = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except FileNotFoundError:  # concurrent unplug
            continue


def _watch(pad, lock, seconds):
    timer = Timer(seconds, time.monotonic())
    state = Pad()
    dark = grabbed = False
    others = {}
    gamepad = _PAD.resolve(strict=True)
    scan_at = 0
    try:
        while True:
            now = time.monotonic()
            if now >= scan_at:
                _peripherals(others, gamepad)
                scan_at = now + 2
            ready, _, _ = select.select([pad, *others.values()], [], [], .25 if grabbed else 1)
            now = time.monotonic()
            activity = False
            for fd in ready:
                if fd != pad:
                    key = next(p for p, value in others.items() if value == fd)
                    os.close(others.pop(key))
                    activity = True
                    continue
                data = os.read(fd, _EVENT.size * 64)
                if not data:
                    raise OSError('gamepad disconnected')
                for _, _, kind, code, value in _EVENT.iter_unpack(data):
                    activity |= state.update(kind, code, value)
            if activity or state.held or inhibited(lock):
                timer.active(now)
                if dark:
                    _power(True)
                    dark = False
                    release_by = now + 2
            if grabbed and not dark and (not state.held or now >= release_by):
                fcntl.ioctl(pad, _GRAB, 0)
                grabbed = False
            if not dark and timer.due(now):
                # Never blank unless we can swallow the wake-up press, including its release.
                fcntl.ioctl(pad, _GRAB, 1)
                grabbed = dark = True
                _power(False)
    finally:
        for fd in others.values():
            os.close(fd)
        if dark:
            _power(True)


def main():
    if Path('/proc/device-tree/model').read_bytes().rstrip(b'\0') != b'Anbernic RG40XX H':
        raise SystemExit('RG40XX H only')
    seconds = int(os.environ.get('GLT_IDLE_SECONDS', '300'))
    if seconds <= 0:
        raise SystemExit('expected a positive idle timeout')
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    _LOCK.touch(mode=0o644, exist_ok=True)
    try:
        with _LOCK.open('rb') as lock, _PAD.open('rb', buffering=0) as pad:
            _watch(pad.fileno(), lock, seconds)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
