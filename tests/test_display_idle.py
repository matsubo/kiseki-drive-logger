# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import os
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
import unittest
from unittest.mock import patch

from glt import display_idle as idle
from glt.ui import Client
from test_receiver_ipc import bench_fixture
from test_receivers import packet


class IdleTests(unittest.TestCase):
    def test_idle_deadline_excludes_analog_drift_and_release_is_consumed(self):
        pad = idle.Pad()
        timer = idle.Timer(300, 0)
        self.assertFalse(timer.due(299))
        self.assertFalse(pad.update(3, 0, -40))
        self.assertFalse(pad.update(0, 0, 0))
        self.assertTrue(timer.due(300))
        self.assertTrue(pad.update(1, 304, 1))
        self.assertTrue(pad.held)
        timer.active(301)
        self.assertFalse(pad.update(1, 304, 0))
        self.assertFalse(pad.held)
        self.assertFalse(timer.due(600))
        self.assertTrue(timer.due(601))
        self.assertTrue(pad.update(3, 4, 1024))
        self.assertTrue(pad.held)
        self.assertFalse(pad.update(3, 4, 14))
        self.assertFalse(pad.held)

    def test_all_pressed_buttons_must_be_released_before_unlock(self):
        pad = idle.Pad()
        for key in (304, 305):
            pad.update(1, key, 1)
        pad.update(1, 304, 0)
        self.assertTrue(pad.held)
        pad.update(1, 305, 0)
        self.assertFalse(pad.held)

    def test_idle_grabs_only_while_dark_and_until_wake_button_released(self):
        reader, writer = os.pipe()
        calls = []

        def poll(*args):
            if calls == []:
                return [], [], []
            if calls == ['grab', 'off']:
                value = 1
            elif calls == ['grab', 'off', 'on']:
                value = 0
            else:
                raise KeyboardInterrupt
            os.write(writer, idle._EVENT.pack(0, 0, 1, 304, value))
            return [reader], [], []

        def grab(fd, command, value):
            self.assertEqual(fd, reader)
            calls.append('grab' if value else 'ungrab')

        with (os.fdopen(reader, 'rb'), os.fdopen(writer, 'wb'), TemporaryFile() as lock,
              patch.object(idle, '_PAD', Path('/dev/null')), patch.object(idle, '_peripherals'),
              patch.object(idle.time, 'monotonic', side_effect=[0, 0, 300, 300, 301, 301, 302, 302]),
              patch.object(idle.select, 'select', poll), patch.object(idle.fcntl, 'ioctl', grab),
              patch.object(idle, '_power', lambda on: calls.append('on' if on else 'off')),
              self.assertRaises(KeyboardInterrupt)):
            idle._watch(reader, lock, 300)
        self.assertEqual(calls, ['grab', 'off', 'on', 'ungrab'])

    def test_bench_inhibits_blanking_until_stationary_and_again_if_input_is_lost(self):
        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            lock = root / 'display'
            lock.touch(mode=0o644)
            runtime = root / 'runtime'
            runtime.mkdir(mode=0o700)
            bench = Client(runtime, bench=True)
            with lock.open('rb') as monitor, idle.Inhibitor(lock) as guard, bench_fixture(runtime) as (gps, _, clock):
                bench.refresh()
                guard.update(bench.view)
                self.assertTrue(idle.inhibited(monitor))
                gps.connected(0)
                gps.feed(packet(speed=0), 0)
                bench.refresh()
                guard.update(bench.view)
                self.assertFalse(idle.inhibited(monitor))
                clock[0] = 40_000_000
                gps.feed(packet(1040, speed=1500), clock[0])
                bench.refresh()
                guard.update(bench.view)
                self.assertTrue(idle.inhibited(monitor))
                gps.lost(clock[0])
                bench.refresh()
                guard.update(bench.view)
                self.assertTrue(idle.inhibited(monitor))
                bench.view.disconnect('offline')
                guard.update(bench.view)
                self.assertTrue(idle.inhibited(monitor))
            with lock.open('rb') as monitor:
                self.assertFalse(idle.inhibited(monitor))

    def test_live_inhibition_releases_on_parking_and_on_exit(self):
        with TemporaryDirectory() as root:
            path = Path(root) / 'display'
            path.touch()
            with path.open('rb') as monitor:
                with idle.Inhibitor(path) as guard:
                    guard.set_active(True)
                    self.assertTrue(idle.inhibited(monitor))
                    guard.set_active(False)
                    self.assertFalse(idle.inhibited(monitor))
                    guard.set_active(True)
                self.assertFalse(idle.inhibited(monitor))

    def test_synthetic_activity_does_not_prevent_blanking(self):
        with TemporaryDirectory() as root:
            lock = Path(root) / 'display'
            lock.touch()
            with lock.open('rb') as monitor, idle.Inhibitor(lock) as guard:
                for source in ('DEMO', 'SIM'):
                    view = Client(None, bench=True).view
                    view.source = source
                    view.state = {'motion': 'moving', 'recording': True}
                    guard.update(view)
                    self.assertFalse(idle.inhibited(monitor))
