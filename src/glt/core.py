# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Independent, synthetic-only acquisition and recording process for a private workstation."""

import argparse
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field
import errno
import os
from pathlib import Path
import selectors
import signal
import socket
from time import monotonic_ns

from . import settings
from ._drive import Drive, TICK, demo_samples
from ._recording_db import _directory_lock, RecordingError
from .ipc import CoreError, VERSION, _LIMIT, _decode, _encode, _peer, _private, _socket_id


@contextmanager
def _listen(path):
    # The exclusive runtime lock must already be held. A crash can leave sockets,
    # never remove an active listener or an unrelated regular file / alias.
    if os.path.lexists(path):
        previous = _socket_id(path)
        with socket.socket(socket.AF_UNIX) as probe:
            probe.setblocking(False)
            if probe.connect_ex(str(path)) != errno.ECONNREFUSED or _socket_id(path) != previous:
                raise CoreError('busy')
        path.unlink()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        identity = _socket_id(path)
        try:
            listener.setblocking(False)
            listener.listen(16)
            yield listener
        finally:
            if os.path.lexists(path) and _socket_id(path) == identity:
                path.unlink()


@dataclass(slots=True)
class _Reader:
    public: bool
    deadline: int
    data: bytearray = field(default_factory=bytearray)
    waiting: bool = False


def _dispatch(drive, request, public):
    action = request.get('action')
    if action == 'status':
        if set(request) - {'version', 'action', 'after'}:
            raise CoreError('invalid')
        if 'after' in request:
            after = request['after']
            if type(after) is not int or after < 0:
                raise CoreError('invalid')
            if after == drive.seq:
                return None
        return drive.snapshot(public)
    if public:
        raise CoreError('forbidden')
    keys = {'version', 'action', 'revision', 'request_id', 'confirm'}
    if action == 'rate':
        keys.add('gps_hz')
    if request.keys() != keys or request['request_id'] is None:
        raise CoreError('invalid')
    return drive.control(action, request['revision'], request_id=request['request_id'],
                         confirm=request['confirm'], gps_hz=request.get('gps_hz'))


class _Server:
    """No client threads or publication queues. A request receives one current view."""

    def __init__(self, poll, drive):
        self.poll, self.drive = poll, drive
        self.clients = {}
        self.running = True

    def stop(self, *_):
        self.running = False

    def _drop(self, sock):
        self.poll.unregister(sock)
        self.clients.pop(sock)
        sock.close()

    def close(self):
        for sock in tuple(self.clients):
            self._drop(sock)

    def _accept(self, listener, public):
        try:
            sock, _ = listener.accept()
        except (BlockingIOError, ConnectionAbortedError):
            return
        try:
            sock.setblocking(False)
            _peer(sock)
            if sum(c.public == public for c in self.clients.values()) >= 16:
                sock.close()
                return
            client = _Reader(public, monotonic_ns() + 400_000_000)
            self.poll.register(sock, selectors.EVENT_READ, client)
            self.clients[sock] = client
        except (CoreError, OSError):
            sock.close()

    def _reply(self, sock, view):
        try:
            # Always close after one small response. A slow peer sees EOF or a
            # complete snapshot, never a growing backlog or a blocked writer.
            sock.send(_encode(view))
        except OSError:
            pass  # Peer left, or would block. Never wait on a UI.
        self._drop(sock)

    def _read(self, sock, client):
        try:
            block = sock.recv(_LIMIT + 1 - len(client.data))
        except BlockingIOError:
            return
        except OSError:
            block = b''
        if not block or client.waiting:
            self._drop(sock)
            return
        client.data.extend(block)
        if b'\n' not in block and len(client.data) <= _LIMIT:
            return
        try:
            view = _dispatch(self.drive, _decode(client.data), client.public)
        except CoreError as exc:
            view = {'version': VERSION, 'error': exc.reason}
        if view is None:
            client.waiting = True
        else:
            self._reply(sock, view)

    def run(self, advance):
        start = deadline = monotonic_ns()
        while self.running:
            now = monotonic_ns()
            if now >= deadline:
                tick = (now - start) // TICK
                deadline = start + (tick + 1) * TICK
                advance(tick)
                for sock, client in tuple(self.clients.items()):
                    # Held up past a client's deadline (a slow write, a busy machine), the core still
                    # answers a complete request it has; only a peer that never sent one is dropped.
                    if client.waiting:
                        self._reply(sock, self.drive.snapshot(client.public))
                    elif now >= client.deadline:
                        self._read(sock, client)
                        if sock in self.clients and not client.waiting:
                            self._drop(sock)
                if tick == 0:
                    print('READY', flush=True)
            for key, _ in self.poll.select(max(0, deadline - monotonic_ns()) / 1e9):
                if monotonic_ns() >= deadline:
                    break  # The recorder owns the next tick, even under a flood.
                if isinstance(key.data, bool):
                    self._accept(key.fileobj, key.data)
                else:
                    self._read(key.fileobj, key.data)


def _serve(args):
    runtime, root = args.runtime.absolute(), args.root.absolute()
    if runtime == root or runtime in root.parents or root in runtime.parents:
        raise CoreError('separate runtime and recording directories required')
    options = {}
    if args.settings_root is not None:
        state = settings.load(args.settings_root)
        if state['config'] is None:
            raise CoreError('no saved garage configuration')
        options = {'config': state['config'], 'setup_revision': int(state['revision'][:15], 16) or 1}
    with ExitStack() as stack:
        identity = _private(runtime)
        _, actual = stack.enter_context(_directory_lock(runtime, writable=True))
        if actual != identity:
            raise CoreError('unavailable')
        poll = stack.enter_context(selectors.DefaultSelector())
        for name, public in (('core.sock', False), ('live.sock', True)):
            listener = stack.enter_context(_listen(runtime / name))
            poll.register(listener, selectors.EVENT_READ, public)
        rate = args.gps_hz
        if rate and rate.isdecimal():
            rate = int(rate)
        if args.replay_pair:
            from ._pair_drive import PairDrive

            drive = PairDrive(root)

            def advance(tick):
                drive.advance(tick * TICK)
        else:
            drive = Drive(root, mode=args.mode or 'STREET', gps_hz=rate, **options)
            delay = (args.start_delay_ms + 39) // 40

            def advance(tick):
                drive.advance(tick * TICK, demo_samples(tick, delay, drive.config))
        stack.callback(drive.close)
        server = _Server(poll, drive)
        stack.callback(server.close)
        for sig in (signal.SIGINT, signal.SIGTERM):
            stack.callback(signal.signal, sig, signal.signal(sig, server.stop))
        server.run(advance)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--demo', action='store_true', required=True)
    parser.add_argument('--runtime', type=Path, required=True, help='dedicated private socket directory')
    parser.add_argument('--root', type=Path, required=True, help='separate private synthetic library')
    parser.add_argument('--settings-root', type=Path, help='read an existing saved workbench setup once')
    parser.add_argument('--replay-pair', action='store_true', help='replay the closed synthetic pair once in real time')
    parser.add_argument('--mode', choices=('STREET', 'TOUGE', 'CIRCUIT'))
    parser.add_argument('--gps-hz', choices=('1', '5', '10', '25', 'MAX', 'OFF'))
    parser.add_argument('--start-delay-ms', type=int, help='silent initial setup window (default: 5000)')
    args = parser.parse_args()
    if args.start_delay_ms is None:
        args.start_delay_ms = 0 if args.replay_pair else 5000
    if args.replay_pair and (args.settings_root or args.mode not in (None, 'CIRCUIT')
                             or args.gps_hz not in (None, 'MAX') or args.start_delay_ms):
        parser.error('pair replay has fixed inputs, CIRCUIT mode, MAX rates and start time')
    if not 0 <= args.start_delay_ms <= 60_000:
        parser.error('start delay must be 0..60000 ms')
    try:
        _serve(args)
    except (OSError, RecordingError, settings.SettingsError, CoreError):
        parser.exit(1, 'core: unavailable; check private paths, settings and running instances\n')


if __name__ == '__main__':
    main()
