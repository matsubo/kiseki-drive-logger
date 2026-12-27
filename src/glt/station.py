# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Run one explicitly stopped receiver and its read-only native screen together."""

from contextlib import contextmanager, ExitStack
from select import select
import signal
import socket
import subprocess
import sys
import time

from . import receivers
from ._receiver_ipc import bench_status
from .ipc import CoreError


_CHILD = 'from glt.station import _child; raise SystemExit(_child())'
_REVISION = 32


def _child():
    # Keep the internal lifetime descriptor and revision out of both public CLIs.
    module = sys.argv.pop(1)
    fd = int(sys.argv.pop(1))
    with socket.socket(fileno=fd) as link:
        link.set_inheritable(False)
        if module == 'glt.receivers':
            return receivers.main(station_fd=fd)
        from . import ui
        revision = link.recv(_REVISION, socket.MSG_WAITALL)
        if len(revision) != _REVISION:
            return 2
        return ui.main(station_fd=fd, station_revision=revision.decode('ascii'))


@contextmanager
def _launch(module, argv):
    # Each child inherits only its own endpoint. Even SIGKILL of the station
    # delivers EOF to both, including the isolated writer behind the supervisor.
    owner, peer = socket.socketpair()
    with owner, peer, subprocess.Popen(
            [sys.executable, '-B', '-c', _CHILD, module, str(peer.fileno()), *argv],
            pass_fds=(peer.fileno(),), start_new_session=True) as process:
        peer.close()
        try:
            yield process, owner
        finally:
            owner.close()
            # Never kill the writer or its supervisor during commit/cleanup.
            # Popen's context reaps both children; only a wedged screen needs force.
            if module == 'glt.ui':
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()


def _ready(receiver, link, runtime, interrupted):
    deadline = time.monotonic() + 10
    revision = b''
    while len(revision) < _REVISION:
        if interrupted() or receiver.poll() is not None or time.monotonic() >= deadline:
            raise CoreError('unavailable')
        if select([link], [], [], .05)[0]:
            chunk = link.recv(_REVISION - len(revision))
            if not chunk:
                raise CoreError('unavailable')
            revision += chunk
    # A live socket alone could belong to a different invocation. Require both
    # the private parent/child handshake and a matching, authenticated BENCH reply.
    state = bench_status(runtime, timeout=1)
    if state.get('revision') != revision.decode('ascii') or receiver.poll() is not None:
        raise CoreError('unavailable')
    return revision


def main(argv=None):
    interrupted = False

    def stop(*_):
        nonlocal interrupted
        interrupted = True

    try:
        parser = receivers._parser(station=True)
        parser.add_argument('--fullscreen', action='store_true')
        argv = sys.argv[1:] if argv is None else argv
        args = parser.parse_args(argv)
        receiver_args = [arg for arg in argv if arg != '--fullscreen']
        screen_args = ['--bench', '--runtime', str(args.runtime)]
        if args.fullscreen:
            screen_args.append('--fullscreen')
        with ExitStack() as stack:
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                stack.callback(signal.signal, sig, signal.signal(sig, stop))
            receiver, link = stack.enter_context(_launch('glt.receivers', receiver_args))
            revision = _ready(receiver, link, args.runtime, lambda: interrupted)
            if interrupted:
                return 130
            screen, display = stack.enter_context(_launch('glt.ui', screen_args))
            stack.callback(link.close)  # Stop acquisition before waiting for SDL to exit.
            display.sendall(revision)
            while not interrupted and receiver.poll() is None and screen.poll() is None:
                time.sleep(.05)
        if interrupted:
            return 130
        if screen.returncode or receiver.returncode not in (0, 1, 130):
            return 2
        return receiver.returncode
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, CoreError):
        if interrupted:
            return 130
        print('Station unavailable: check stopped bench approval, runtime and display.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
