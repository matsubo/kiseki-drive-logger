# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import contextmanager
import os
from pathlib import Path
from select import select
import subprocess
import sys
import tempfile
import unittest

from glt._pair_drive import PairDrive
from glt.ipc import status
from glt.ui import Client
from glt.ui_model import Display, delta_time, lap_time
from test_receiver_ipc import bench_fixture
from test_receivers import packet
from test_ui import snapshot

try:
    import pygame as pg
except ModuleNotFoundError:
    pg = None


@contextmanager
def running_core(runtime, root, delay):
    with subprocess.Popen([sys.executable, '-m', 'glt.core', '--demo', '--runtime', runtime,
                           '--root', root, '--start-delay-ms', str(delay)],
                          stdout=subprocess.PIPE, text=True) as core:
        try:
            if not select([core.stdout], [], [], 4)[0] or core.stdout.readline().strip() != 'READY':
                raise AssertionError('core did not start')
            yield
        finally:
            core.terminate()
            core.wait(timeout=5)


@unittest.skipUnless(getattr(pg, 'IS_CE', False), 'optional pygame-ce not installed')
class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from glt.ui_sdl import Buttons, Instruments
        cls.Buttons = Buttons
        pg.font.init()
        cls.screen = pg.Surface((640, 480))
        cls.instruments = Instruments(cls.screen)

    @classmethod
    def tearDownClass(cls):
        pg.font.quit()

    def setUp(self):
        self.ui = Display()
        self.ui.update(snapshot(), 0)
        self.buttons = self.Buttons()

    def dispatch(self, kind, **fields):
        event = pg.event.Event(kind, **fields)
        return self.buttons.dispatch(self.ui, event, 0)

    def test_standard_gamepad_uses_axis_edges_and_keyboard_equivalents(self):
        self.dispatch(pg.CONTROLLERBUTTONDOWN, button=pg.CONTROLLER_BUTTON_RIGHTSHOULDER)
        self.assertEqual(self.ui.mode, 'CIRCUIT')
        for v in (29000, 30000, 32000):
            self.dispatch(pg.CONTROLLERAXISMOTION, axis=pg.CONTROLLER_AXIS_TRIGGERRIGHT, value=v)
        self.assertEqual(self.ui.page, 'Session')
        self.dispatch(pg.CONTROLLERAXISMOTION, axis=pg.CONTROLLER_AXIS_LEFTX, value=-28000)
        self.assertEqual(self.ui.page, 'Telemetry')
        self.dispatch(pg.KEYDOWN, key=pg.K_q)
        self.assertEqual(self.ui.mode, 'STREET')
        self.dispatch(pg.KEYDOWN, key=pg.K_TAB)
        self.dispatch(pg.CONTROLLERBUTTONDOWN, button=pg.CONTROLLER_BUTTON_DPAD_DOWN)
        self.dispatch(pg.CONTROLLERBUTTONDOWN, button=pg.CONTROLLER_BUTTON_A)
        self.assertEqual(self.ui.mode, 'CIRCUIT')

    def test_lost_focus_and_removed_gamepad_disarm_confirmation(self):
        for kind in (pg.WINDOWFOCUSLOST, pg.CONTROLLERDEVICEREMOVED):
            self.dispatch(pg.CONTROLLERBUTTONDOWN, button=pg.CONTROLLER_BUTTON_Y)
            self.dispatch(pg.CONTROLLERBUTTONDOWN, button=pg.CONTROLLER_BUTTON_A)
            self.assertIsNotNone(self.ui.held)
            self.dispatch(kind, instance_id=7)
            self.ui.update(snapshot(t_ms=1800), .8)
            self.assertIsNone(self.ui.tick(.9))
            self.assertIsNone(self.ui.dialog)

    def render(self, ui):
        self.instruments.draw(ui, .1)
        return pg.image.tobytes(self.screen, 'RGB')

    def test_rendered_disconnect_erases_previous_speed_gear_and_recording(self):
        live = self.render(self.ui)
        self.ui.disconnect('timeout')
        lost = self.render(self.ui)
        self.assertNotEqual(live, lost)
        clean = Display()
        clean.disconnect('timeout')
        self.assertEqual(lost, self.render(clean))
        self.ui.update(snapshot(t_ms=2000), 1)
        self.assertEqual(live, self.render(self.ui))

    def test_private_screen_cannot_reveal_previous_signal_history(self):
        for _ in range(3):
            self.ui.press('r1', 0)
        private = snapshot(privacy=True, recording=False, reason='privacy', values={})
        before = self.render(self.ui)
        self.ui.update(private, .1)
        self.assertNotEqual(before, self.render(self.ui))
        clean = Display()
        clean.update(private, .1)
        for _ in range(3):
            clean.press('r1', 0)
        self.assertEqual(self.render(self.ui), self.render(clean))

    def test_browsing_changes_values_on_engine_gear_and_capture_pages(self):
        for key in ('right', 'right', 'right', 'r1', 'right', 'r1', 'r1', 'right', 'r1', 'r1', 'right'):
            self.ui.press(key, 0)
            live = self.render(self.ui)
            self.ui.disconnect('unavailable')
            offline = self.render(self.ui)
            # Exclude the always-changing header and footer; the page itself must update.
            self.assertNotEqual(live[44 * 640 * 3:390 * 640 * 3], offline[44 * 640 * 3:390 * 640 * 3],
                                (self.ui.mode, self.ui.page))
            self.ui.update(snapshot(), .1)

    def test_confirmation_progress_release_and_navigation_cancel_restore_display(self):
        original = self.render(self.ui)
        for key in (pg.K_TAB, pg.K_x, pg.K_y, pg.K_SPACE):
            self.dispatch(pg.KEYDOWN, key=key)
            prompt = self.render(self.ui)
            self.assertNotEqual(prompt, original)
            if key == pg.K_y:
                self.dispatch(pg.KEYDOWN, key=pg.K_RETURN)
                self.assertNotEqual(prompt, self.render(self.ui))
                self.dispatch(pg.KEYUP, key=pg.K_RETURN)
                self.assertEqual(prompt, self.render(self.ui))
            self.dispatch(pg.KEYDOWN, key=pg.K_ESCAPE)
            self.assertEqual(original, self.render(self.ui))

    def test_rate_dialog_cancels_to_core_rate_and_reopens_at_same_value(self):
        self.ui.update(snapshot(motion='parked', parked=True, reason='stopped', recording=False), .1)
        self.dispatch(pg.KEYDOWN, key=pg.K_q)
        self.dispatch(pg.KEYDOWN, key=pg.K_RETURN)
        current = self.render(self.ui)
        self.dispatch(pg.KEYDOWN, key=pg.K_RIGHT)
        self.assertNotEqual(current, self.render(self.ui))
        self.dispatch(pg.KEYDOWN, key=pg.K_ESCAPE)
        self.dispatch(pg.KEYDOWN, key=pg.K_RETURN)
        self.assertEqual(current, self.render(self.ui))

    def test_live_delta_waits_for_reference_then_finished_timer_survives_signal_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = PairDrive(Path(tmp).resolve())
            try:
                def observe(ms):
                    drive.advance(ms * 1_000_000)
                    self.ui.update(drive.snapshot(), ms / 1000)
                    return self.render(self.ui)

                observe(2100)
                self.assertEqual(self.ui.page, 'Lap Timer')
                self.assertIsNone(self.ui.timing['predicted_ns'])
                self.assertIsNone(self.ui.timing['delta_ns'])
                self.assertEqual(self.ui.timing['splits_ns'], [None] * 3)
                observe(71_500)
                self.assertEqual(lap_time(self.ui.timing['elapsed_ns']), '1:10.415')
                self.assertEqual(self.ui.timing['state'], 'hold')
                observe(73_500)
                self.assertEqual(self.ui.timing['splits_ns'], [None] * 3)
                self.assertIsNotNone(self.ui.timing['predicted_ns'])
                finish = observe(145_600)
                self.assertEqual(self.ui.badge, 'FINISH')
                self.assertIsNone(self.ui.values['speed_kmh'])
                self.assertEqual(lap_time(self.ui.timing['elapsed_ns']), '1:12.840')
                self.assertEqual(delta_time(self.ui.timing['delta_ns']), '+2.425')
                self.assertEqual(lap_time(self.ui.timing['best_ns']), '1:10.415')
                self.ui.press('right', 146)
                self.assertEqual(self.ui.page, 'Sector')
                self.assertNotEqual(finish, self.render(self.ui))
                self.ui.press('left', 146)
                self.assertEqual(finish, self.render(self.ui))
                private = drive.control('privacy', self.ui.state['revision'], confirm=True)
                self.ui.update(private, 146)
                self.assertFalse(self.ui.timing)
                self.assertFalse(self.ui.trace)
                self.assertFalse(self.ui.actions)
                self.assertNotEqual(finish, self.render(self.ui))
            finally:
                drive.close()

    def test_stopped_pair_hides_interrupted_elapsed_and_prediction_but_keeps_gauges(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = PairDrive(Path(tmp).resolve())
            try:
                drive.advance(110_000_000_000)
                self.ui.update(drive.snapshot(), 0)
                previous = self.render(self.ui)
                self.assertIsNotNone(self.ui.timing['predicted_ns'])
                stopped = drive.control('stop', self.ui.state['revision'], confirm=True)
                self.ui.update(stopped, .1)
                self.assertEqual(self.ui.timing['state'], 'invalid')
                self.assertIsNone(self.ui.timing['elapsed_ns'])
                self.assertIsNotNone(self.ui.values['speed_kmh'])
                self.assertNotEqual(previous, self.render(self.ui))
                self.ui.press('right', .1)
                self.ui.press('right', .1)
                self.ui.press('right', .1)
                motion = self.render(self.ui)
                self.ui.press('right', .1)
                self.assertNotEqual(motion, self.render(self.ui))
            finally:
                drive.close()

    def test_private_bench_draws_from_wire_then_clears_values_without_a_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp).resolve()
            client = Client(runtime, bench=True)
            bench = client.view
            with bench_fixture(runtime) as (gps, obd, clock):
                gps.connected(0)
                obd.connected(0)
                gps.feed(packet(speed=0), 0)
                obd.request(12, 0)
                obd.feed(b'410C1AF8>', 0)
                client.refresh()
                self.assertEqual(bench.values['rpm'], 1726)
                self.assertEqual(bench.values['speed_kmh'], 0)
                self.assertEqual(bench.sensor('IMU'), 'LIVE')
                dashboard = self.render(bench)
                other = Client(runtime)
                other.refresh()
                self.assertEqual(other.view.badge, 'OFFLINE')
                bench.press('r1', 0)
                bench.press('right', 0)
                self.assertNotEqual(dashboard, self.render(bench))
                bench.press('right', 0)
                self.assertEqual(bench.page, 'IMU')
                initial = self.render(bench)
                clock[0] = 11_000_000_000
                client.refresh()
                self.assertEqual(bench.sensor('GPS'), 'STALE')
                self.assertIsNone(bench.values['rpm'])
                self.assertIsNone(bench.values['gyro_y_dps'])
                self.assertNotEqual(initial, self.render(bench))
                gps.feed(packet(12000, fix=0), clock[0])
                client.refresh()
                self.assertEqual(bench.sensor('GPS'), 'NO FIX')
                self.assertEqual(bench.values['accel_x_g'], -.352)
                gps.lost(clock[0])
                client.refresh()
                self.assertIsNone(bench.values['accel_x_g'])
                self.assertFalse(bench.trace)
            client.refresh()
            self.assertFalse(bench.values)
            self.assertEqual(bench.badge, 'OFFLINE')

    def test_no_bench_snapshot_or_fallback_to_a_demo_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            runtime, root = base / 'ipc', base / 'library'
            runtime.mkdir(mode=0o700)
            root.mkdir(mode=0o700)
            with running_core(runtime, root, 0):
                client = Client(runtime, bench=True)
                client.refresh()
                self.assertEqual(client.view.badge, 'OFFLINE')
                before = status(runtime)
                client.refresh(('privacy', before['revision'], {'confirm': True}))
                self.assertEqual(status(runtime)['session_id'], before['session_id'])
                image = base / 'forbidden.png'
                completed = subprocess.run([sys.executable, '-m', 'glt.ui', '--runtime', runtime,
                                            '--bench', '--snapshot', image], capture_output=True, timeout=5)
                self.assertEqual(completed.returncode, 2)
                self.assertFalse(image.exists())

    def test_two_headless_ui_processes_leave_one_recording_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            runtime, root = base / 'ipc', base / 'library'
            runtime.mkdir(mode=0o700)
            root.mkdir(mode=0o700)
            env = dict(os.environ, SDL_VIDEODRIVER='dummy', PYGAME_HIDE_SUPPORT_PROMPT='1')
            with running_core(runtime, root, 0):
                first = status(runtime)
                self.assertTrue(first['recording'])
                client = Client(runtime)
                for keys in ((pg.K_x, pg.K_RETURN), (pg.K_y,)):
                    client.step(self.buttons, [pg.event.Event(pg.KEYDOWN, key=k) for k in keys])
                    self.assertIn(client.view.dialog, ('stop', 'privacy'))
                    client.step(self.buttons, [pg.event.Event(pg.KEYDOWN, key=pg.K_ESCAPE)])
                    self.assertIsNone(client.view.dialog)
                    self.assertEqual(status(runtime)['session_id'], first['session_id'])
                client.step(self.buttons, [pg.event.Event(pg.QUIT)])
                self.assertTrue(client.view.exit)
                for index in (1, 2):
                    png = base / f'{index}.png'
                    subprocess.run([sys.executable, '-m', 'glt.ui', '--runtime', runtime,
                                    '--snapshot', png], env=env, timeout=5, check=True)
                    image = pg.image.load(png)
                    self.assertEqual(image.get_size(), (640, 480))
                    # A process disconnected from the IPC would also produce a valid PNG.
                    offline = Display()
                    offline.disconnect('unavailable')
                    self.render(offline)
                    gauges = pg.Rect(20, 54, 600, 330)
                    self.assertTrue(pg.image.tobytes(image.subsurface(gauges), 'RGB') !=
                                    pg.image.tobytes(self.screen.subsurface(gauges), 'RGB'))
                    current = status(runtime)
                    self.assertTrue(current['recording'])
                    self.assertEqual(current['session_id'], first['session_id'])
                    self.assertGreater(current['seq'], first['seq'])
                    first = current

    def test_core_restart_requires_new_setup_and_drops_pending_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            runtime, root = base / 'ipc', base / 'library'
            runtime.mkdir(mode=0o700)
            root.mkdir(mode=0o700)
            client = Client(runtime)
            with running_core(runtime, root, 0):
                client.step(self.buttons, [pg.event.Event(pg.KEYDOWN, key=k)
                                           for k in (pg.K_x, pg.K_RETURN)])
                self.assertEqual(client.view.dialog, 'stop')
                self.assertIsNotNone(client.view.values['rpm'])
            client.refresh()
            self.assertIsNone(client.view.dialog)
            self.assertEqual(client.view.badge, 'OFFLINE')
            with running_core(runtime, root, 30000):
                client.refresh()
                self.assertEqual(client.view.badge, 'WAIT')
                self.assertIsNone(client.view.values['rpm'])
                client.step(self.buttons, [pg.event.Event(pg.KEYDOWN, key=k)
                                           for k in (pg.K_x, pg.K_RETURN)])
                current = status(runtime)
                self.assertTrue(current['setup_allowed'])
                self.assertFalse(current['parked'])
                self.assertFalse(current['recording'])
