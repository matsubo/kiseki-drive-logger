# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""No test may reach the network: a leak (a worker outliving its patch) once created real grants on
kiseki.teraren.com. Installed for the src and rocknix suites by their sitecustomize (PYTHONPATH).

Any connection or name lookup beyond this machine is refused as unreachable, so the code under test
takes its offline path, and is counted: the test run then exits 1 and lists every attempt.
"""
import atexit
import os
import socket
import sys
import traceback

_LOCAL = {None, '', 'localhost', '127.0.0.1', '::1', 0, b'localhost', b'127.0.0.1', b'::1'}
attempts = []


class NetworkBlocked(ConnectionRefusedError):
    """A test tried to leave this machine."""


def _refuse(what):
    attempts.append(what)
    frame = ''.join(traceback.format_stack(limit=8)[:-2])
    print(f'netguard: blocked {what}\n{frame}', file=sys.stderr, flush=True)
    raise NetworkBlocked(f'network blocked in tests: {what}')


def _local(address):
    if not isinstance(address, tuple):
        return True  # AF_UNIX paths and abstract names.
    host = address[0]
    return host in _LOCAL or (isinstance(host, str) and host.startswith('127.'))


_getaddrinfo, _connect, _connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex


def _guarded_getaddrinfo(host, *args, **kwargs):
    if host not in _LOCAL and not (isinstance(host, str) and host.startswith('127.')):
        _refuse(f'lookup {host!r}')
    return _getaddrinfo(host, *args, **kwargs)


def _guarded_connect(sock, address):
    if not _local(address):
        _refuse(f'connect {address!r}')
    return _connect(sock, address)


def _guarded_connect_ex(sock, address):
    if not _local(address):
        _refuse(f'connect {address!r}')
    return _connect_ex(sock, address)


def _report():
    if attempts:
        print(f'netguard: {len(attempts)} network attempt(s) blocked; failing the run:', file=sys.stderr)
        for what in attempts:
            print(f'  {what}', file=sys.stderr)
        sys.stderr.flush()
        os._exit(1)


def install():
    if socket.getaddrinfo is _guarded_getaddrinfo:
        return
    socket.getaddrinfo = _guarded_getaddrinfo
    socket.socket.connect = _guarded_connect
    socket.socket.connect_ex = _guarded_connect_ex
    atexit.register(_report)
