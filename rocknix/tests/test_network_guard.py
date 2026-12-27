# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import redirect_stderr
import io
import socket
import unittest

import netguard


class NetworkGuardTest(unittest.TestCase):
    """Run without the guard (sitecustomize not on PYTHONPATH), this fails: the suite must not reach the network."""

    def test_a_connection_beyond_this_machine_is_refused_and_counted(self):
        self.assertIs(socket.getaddrinfo, netguard._guarded_getaddrinfo)
        before = len(netguard.attempts)
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                socket.create_connection(('kiseki.teraren.com', 443), timeout=1)
            with self.assertRaises(OSError), socket.socket() as sock:
                sock.connect(('93.184.215.14', 443))
        self.assertEqual(len(netguard.attempts), before + 2)
        del netguard.attempts[before:]  # Made here on purpose: not a leak.

    def test_this_machine_stays_reachable(self):
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen()
            with socket.create_connection(server.getsockname(), timeout=1):
                pass
