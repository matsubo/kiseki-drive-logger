# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pygame

from drive_mode_ui import DRIVES, HISTORY, SETTINGS, DriveModeUI, MODES


class StickTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=Path(tmp.name))
        self.ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pygame.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        pygame.event.clear()
        self.axes = [0] * 6
        self.ui.pads = {7: SimpleNamespace(get_axis=self.axes.__getitem__)}
        self.ui.act('SELECT')

    def frame(self, now, x=0, y=0, right=False):
        self.axes[:4] = [0, 0, x, y] if right else [x, y, 0, 0]
        with patch('time.monotonic', return_value=now):
            self.ui.process_events()

    def test_both_sticks_navigate_both_columns(self):
        for right in (False, True):
            self.frame(1, y=29000, right=right)
            self.assertEqual(self.ui.menu_cursor, 1)
            self.frame(2, x=30000, right=right)
            self.assertEqual(self.ui.menu_panel, 0)
            self.frame(3, y=-32000, right=right)
            self.assertEqual(self.ui.menu_panel, len(MODES[self.ui.menu_cursor].panels) - 1)
            self.frame(4, x=-31000, right=right)
            self.assertIsNone(self.ui.menu_panel)
            self.frame(5, y=-28000, right=right)
            self.assertEqual(self.ui.menu_cursor, 0)
            self.frame(6)

    def trigger(self, axis, value):
        pygame.event.post(pygame.event.Event(pygame.CONTROLLERAXISMOTION, axis=axis, value=value, instance_id=7))
        self.ui.process_events()

    def shoulder(self, button):
        pygame.event.post(pygame.event.Event(pygame.CONTROLLERBUTTONDOWN, button=button, instance_id=7))
        self.ui.process_events()

    def squeeze(self, axis, count=1):
        for _ in range(count):
            self.trigger(axis, 32767)
            self.trigger(axis, 0)

    def test_trigger_held_at_a_stop_needs_release_and_modes_remember_panels(self):
        ui = self.ui
        timer, log = ui.timer, ui.hub.log
        self.shoulder(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER)
        self.assertFalse(ui.menu_open)
        self.assertEqual(ui.panel.key, 'lap')
        self.trigger(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 32767)
        self.frame(time.monotonic() + 1)  # Held past the chord window at the first panel.
        self.trigger(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 20000)
        self.assertEqual(ui.panel.key, 'lap')
        self.trigger(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 0)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERRIGHT)
        self.assertEqual(ui.panel.key, 'gear')
        self.shoulder(pygame.CONTROLLER_BUTTON_LEFTSHOULDER)
        self.assertEqual(ui.panel.key, 'dash')
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT)
        self.assertEqual(ui.panel.key, 'boost')
        self.shoulder(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER)
        self.assertEqual(ui.panel.key, 'gear')
        self.assertIs(ui.timer, timer)
        self.assertIs(ui.hub.log, log)

    def test_mode_end_stops_make_two_presses_back_repeatable_from_every_mode(self):
        ui = self.ui
        left, right = pygame.CONTROLLER_BUTTON_LEFTSHOULDER, pygame.CONTROLLER_BUTTON_RIGHTSHOULDER
        for i, mode in enumerate(DRIVES):
            for outward, back, edge, two in ((right, left, 'drag', 'circuit'), (left, right, 'street', 'touge')):
                with self.subTest(start=mode.key, edge=edge):
                    ui._enter(i)
                    for _ in range(12):
                        self.shoulder(outward)
                    self.assertEqual(ui.mode.key, edge)
                    self.shoulder(back)
                    self.shoulder(back)
                    self.assertEqual(ui.mode.key, two)

    def test_each_mode_has_two_panel_stops_even_when_the_mode_is_short(self):
        ui = self.ui
        left, right = pygame.CONTROLLER_AXIS_TRIGGERLEFT, pygame.CONTROLLER_AXIS_TRIGGERRIGHT
        for i in (*range(len(DRIVES)), SETTINGS):
            mode = MODES[i]
            last = len(mode.panels) - 1
            with self.subTest(mode=mode.key):
                ui._enter(i)
                self.squeeze(right, 12)
                self.assertEqual(ui.panel, mode.panels[last])
                self.squeeze(left, 2)
                self.assertEqual(ui.panel, mode.panels[max(0, last - 2)])
                self.squeeze(left, 12)
                self.assertEqual(ui.panel, mode.panels[0])
                self.squeeze(right, 2)
                self.assertEqual(ui.panel, mode.panels[min(2, last)])

    def test_stops_keep_history_detail_and_peak_view_but_dpad_still_wraps(self):
        ui = self.ui
        ui.act('B')
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT)
        ui.act('A')
        self.shoulder(pygame.CONTROLLER_BUTTON_LEFTSHOULDER)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT)
        self.assertTrue(ui.show_max)
        ui.history.folder = ui.config.parent
        (ui.history.folder / 'racebox-20261003-151423-1234abcd.csv').touch()
        ui._enter(HISTORY)
        ui.act('A')
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERRIGHT)
        self.shoulder(pygame.CONTROLLER_BUTTON_LEFTSHOULDER)
        self.assertEqual((ui.panel.key, ui.history.view), ('history', 'detail'))
        ui.act('B')
        ui.act('B')
        self.assertEqual(ui.panel.key, 'boost')
        self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_LEFT)
        self.assertEqual(ui.panel, ui.mode.panels[-1])
        for button in (pygame.CONTROLLER_BUTTON_DPAD_LEFT, pygame.CONTROLLER_BUTTON_DPAD_RIGHT):
            self.shoulder(button)  # グラフ: ←→ change the span shown. L2/R2 leave it, as every panel.
            self.assertEqual(ui.panel.key, 'graph')
        ui._enter(1, 0)
        self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_RIGHT)
        self.assertEqual(ui.panel, ui.mode.panels[1])

    def test_menu_stops_use_highlighted_mode_without_changing_open_screen(self):
        ui = self.ui
        self.shoulder(pygame.CONTROLLER_BUTTON_LEFTSHOULDER)
        self.assertTrue(ui.menu_open)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERRIGHT, 12)
        last = len(MODES[ui.menu_cursor].panels) - 1
        self.assertEqual((ui.menu_cursor, ui.menu_panel), (0, last))
        self.assertEqual(ui.panel.key, 'dash')
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 2)
        self.assertEqual(ui.menu_panel, last - 2)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 12)
        self.assertEqual(ui.menu_panel, 0)
        ui.act('LEFT')
        ui.act('UP')  # d-pad still wraps to settings
        self.assertEqual(ui.menu_cursor, SETTINGS)
        self.shoulder(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER)
        self.assertTrue(ui.menu_open)
        self.shoulder(pygame.CONTROLLER_BUTTON_LEFTSHOULDER)
        self.assertEqual(ui.mode.key, 'drag')

    def test_lock_code_entry_takes_l2_r2_as_inputs_never_as_group_switches(self):
        ui = self.ui
        ui._web()
        ui.web.select('code')
        ui.act('A')
        self.assertTrue(ui.web.entering)
        group = ui.panel_idx.get(ui.mode.key), ui.panel.key
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 2)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERRIGHT)
        self.shoulder(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER)  # R1 is an input too.
        self.assertEqual((ui.panel_idx.get(ui.mode.key), ui.panel.key), group)
        self.assertEqual(ui.web.input, bytes([8, 8, 9, 7]))
        self.shoulder(pygame.CONTROLLER_BUTTON_LEFTSHOULDER)  # L1 deletes.
        self.assertEqual(ui.web.input, bytes([8, 8, 9]))
        ui.web.close()

    def test_triggers_in_index_select_panels_of_highlighted_mode(self):
        self.ui.act('DOWN')
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERRIGHT)
        self.assertEqual(self.ui.menu_panel, 1)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT)
        self.ui.act('A')
        self.assertEqual(self.ui.panel.key, 'lap')

    def test_diagonal_and_drift_cannot_step_twice_or_enter_submenu(self):
        self.trigger(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 8000)
        self.frame(1, 8000, -7000)
        self.frame(1.1, 22700, 24000)
        self.frame(1.2, 24200, 23400)
        self.frame(1.3, 0, 13000)
        self.frame(1.4, 0, 27000)
        self.assertEqual((self.ui.menu_cursor, self.ui.menu_panel), (1, None))

    def test_hold_repeats_until_release_or_disconnect(self):
        self.frame(1, y=28000)
        self.frame(1.2, y=28000)
        self.assertEqual(self.ui.menu_cursor, 1)
        self.frame(1.6, y=28000)
        self.frame(1.85, y=28000)
        self.assertEqual(self.ui.menu_cursor, 3)
        self.frame(2)
        self.frame(3, y=-30000)
        pygame.event.post(pygame.event.Event(pygame.CONTROLLERDEVICEREMOVED, instance_id=7))
        self.frame(4, y=-30000)
        self.assertEqual(self.ui.menu_cursor, 2)

    def test_passenger_must_finish_active_recording_before_upload_or_delete(self):
        from dm_racebox import _Decoder
        from test_racebox import SAMPLE

        ui = self.ui
        ui.hub.log.folder = ui.history.folder = ui.config.parent / 'logs'
        ui.hub.log.enabled = True
        ui.hub.start()
        self.addCleanup(ui.hub.close)
        ui.hub.emit(next(_Decoder().feed(SAMPLE)))
        ui.update()
        ui.hub.log.close()
        old = ui.hub.log.path
        ui.tm.speed_obd = 70
        ui._enter(1, 0)
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.shoulder(pygame.CONTROLLER_BUTTON_Y)
        self.shoulder(pygame.CONTROLLER_BUTTON_X)
        self.assertEqual((ui.panel.key, ui.history.view), ('history', 'detail'))
        self.assertTrue(old.exists())
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertEqual(ui.history.view, 'finish')
        ui.act('A')
        self.assertEqual(ui.history.selected.path, old)
        ui.hub.emit(next(_Decoder().feed(SAMPLE)))
        ui.hub.log.close()
        self.assertIsNone(ui.hub.log.path)
        self.assertTrue(old.with_suffix('.closed').exists())
        ui.act('Y')
        self.assertEqual(ui.panel.key, 'web')
        ui.act('B')
        self.assertEqual(ui.history.selected.path, old)
        ui.act('X')
        self.assertEqual(ui.history.view, 'delete')
        ui.act('B')
        self.assertTrue(old.exists())
        ui.act('X')
        with patch('dm_sessions.monotonic', return_value=1e9):
            ui.act('Y')
        self.assertFalse(old.exists())
        self.assertFalse(ui.hub.log.enabled)

    def test_street_history_offline_summary_and_return_from_web_without_restarting(self):
        from dm_racebox import _Decoder
        from test_racebox import SAMPLE, MOVING

        ui = self.ui
        ui.hub.log.folder = ui.history.folder = ui.config.parent / 'logs'
        ui.hub.log.enabled = True
        ui.hub.start()
        self.addCleanup(ui.hub.close)
        ui.hub.emit(next(_Decoder().feed(SAMPLE)))
        ui.hub.emit(dict(next(_Decoder().feed(MOVING)), itow_ms=118287240))
        ui.hub.log.close()
        for key in ('DOWN', 'DOWN', 'DOWN', 'DOWN', 'A', 'A', 'A', 'A'):  # The menu's fifth row: 走行履歴.
            ui.act(key)
        self.assertEqual((ui.mode.key, ui.panel.key, ui.history.view), ('history', 'history', 'detail'))
        ui.history.summary_job.join(2)
        ui.history.poll()
        self.assertEqual(ui.history.summary['distance_m'], 13)
        ui.act('Y')
        self.assertIsNone(ui.history.summary)
        ui.act('B')
        ui.history.summary_job.join(2)
        ui.history.poll()
        self.assertEqual(ui.history.summary['duration_ms'], 1000)
        ui.act('B')
        ui.act('B')
        self.assertEqual((ui.mode.key, ui.panel.key), ('street', 'dash'))
        self.assertFalse(ui.hub.log.enabled)

    def test_obd_only_status_never_claims_gps_recording(self):
        ui = self.ui
        log = ui.hub.log
        log.folder = ui.config.parent
        log.enabled = True
        log.path = log.folder / 'primary.csv'
        ui.tm.obd_connected = True
        waiting = ui.storage_status
        log.obd = log.path.with_suffix('.obd.csv')
        self.assertIn('OBD', ui.storage_status)
        self.assertNotIn('GPS', ui.storage_status)
        ui.tm.obd_connected = False
        self.assertEqual(ui.storage_status, waiting)

    def test_unknown_speed_does_not_block_idle_or_become_stationary_evidence(self):
        ui = self.ui
        self.assertIsNone(ui.speed_kmh)
        self.assertFalse(ui.measuring)
        ui.tm.speed_obd = 0
        self.assertEqual(ui.speed_kmh, 0)
        self.assertFalse(ui.measuring)
        ui.tm.fix, ui.tm.speed_gnss = '3D', 35
        self.assertTrue(ui.measuring)
        ui.tm.speed_obd = 42
        self.assertEqual(ui.speed_kmh, 42)
        ui.tm.fix, ui.tm.speed_obd = 'NO FIX', None
        self.assertIsNone(ui.speed_kmh)
        self.assertFalse(ui.measuring)

    def test_no_card_keeps_telemetry_then_explicit_storage_starts_a_new_session(self):
        from dm_racebox import _Decoder
        from test_racebox import SAMPLE

        ui = self.ui
        folder = ui.config.parent / 'logs'
        with patch('drive_mode_ui.destination', side_effect=lambda i: (
                (folder, folder.parent.stat().st_dev) if i == 1 else (None, None))):
            ui.hub.start()
            self.addCleanup(ui.hub.close)
            ui.hub.emit(next(_Decoder().feed(SAMPLE)))
            ui.update()
            self.assertEqual(ui.tm.speed_gnss, .126)
            self.assertFalse(ui.hub.log.enabled)
            ui.tm.speed_obd = 45
            ui.act('B')
            ui.act('Y')
            self.assertEqual(ui.panel.key, 'devices')  # No registered sensors yet.
            ui.act('L2')
            self.assertEqual(ui.panel.key, 'record')
            self.assertEqual(ui.settings_item.key, 'storage')
            for key in ('RIGHT', 'A'):
                ui.act(key)
            self.assertEqual((ui.hub.log.folder, ui.hub.log.enabled), (folder, False))  # Chosen, not started.
            ui.act('UP')
            ui.act('A')
            self.assertTrue(ui.hub.log.enabled)
            ui.hub.emit(next(_Decoder().feed(SAMPLE)))
            with patch('drive_mode_ui.time.monotonic', return_value=100) as clock:
                ui.act('A')
                self.assertTrue(ui.hub.log.enabled)  # Stopping asks for a second A, 0.5-3 s later.
                clock.return_value = 101
                ui.act('A')
                self.assertFalse(ui.hub.log.enabled)
                self.assertEqual(len(list(folder.glob('*.closed'))), 1)
                ui.act('A')
                self.assertTrue(ui.hub.log.enabled)
                ui.hub.emit(next(_Decoder().feed(SAMPLE)))
                clock.return_value = 200
                ui.act('A')
                clock.return_value = 201
                ui.act('A')
            self.assertEqual(len(list(folder.glob('*.closed'))), 2)

    def test_circuit_only_ghost_transfer_cancel_arm_and_leave(self):
        from datetime import datetime, timezone
        from test_ghost import EPOCH, grant

        ui = self.ui
        circuit = MODES[1]
        ghost = next(i for i, panel in enumerate(circuit.panels) if panel.key == 'ghost')
        ui._enter(1, ghost)
        ui.tm.speed_obd = 55
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertEqual(ui.panel.key, 'web')
        ui.ghost.clock = lambda: EPOCH
        ui.web.ghost.stage(grant())
        ui.act('B')
        self.assertEqual(ui.panel.key, 'ghost')
        ui.hub.emit(dict(racebox_connected=True, lat=.00005, lon=0, fix='3D',
                         speed_gnss=55, utc=datetime.fromtimestamp(EPOCH, timezone.utc), itow_ms=1234))
        ui.update()
        ui.act('A')
        self.assertTrue(ui.ghost.confirming)
        ui.act('B')
        self.assertFalse(ui.ghost.confirming)
        ui.act('A')
        ui.act('A')
        self.assertTrue(ui.ghost.active)
        ui.act('R1')
        self.assertEqual(ui.mode.key, 'touge')
        self.assertFalse(ui.ghost.active)
        self.assertIsNone(ui.ghost.delta)
        ui.act('L1')
        ui.web.device.ghost_invalidated.set()
        ui.update()
        self.assertFalse(ui.ghost.loaded)
        ui.web.ghost.stage(grant())
        ui.act('X')
        self.assertFalse(ui.ghost.loaded)

    def test_circuit_change_in_motion_finishes_previous_log_but_same_course_keeps_it(self):
        from dm_racebox import _Decoder
        from test_racebox import MOVING

        ui = self.ui
        ui.hub.log.folder = ui.history.folder = ui.config.parent / 'logs'
        ui.hub.log.enabled = True
        ui.hub.start()
        self.addCleanup(ui.hub.close)
        sample, = _Decoder().feed(MOVING)
        self.shoulder(pygame.CONTROLLER_BUTTON_RIGHTSHOULDER)
        self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERRIGHT, 4)
        self.assertEqual(ui.panel.key, 'course')
        ui.hub.emit(sample)
        ui.update()
        self.assertEqual(ui.speed_kmh, 90)
        prior = ui.hub.log
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertIs(ui.hub.log, prior)
        self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_DOWN)
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertTrue(prior.path.with_suffix('.closed').is_file())
        ui.hub.emit(sample)
        ui.hub.close()
        self.assertNotEqual(prior.path, ui.hub.log.path)
        self.assertTrue(ui.hub.log.path.with_suffix('.closed').is_file())

    def test_course_change_reports_failed_finalization_of_previous_recording(self):
        ui = self.ui
        ui.hub.log.folder = ui.history.folder = ui.config.parent / 'logs'
        ui.hub.log.enabled = True
        ui.hub.start()
        self.addCleanup(ui.hub.close)
        prior = ui.hub.log
        ui._enter(1, [p.key for p in MODES[1].panels].index('course'))
        ui.act('DOWN')
        with patch('dm_recording.os.fsync', side_effect=OSError('storage disconnected')):
            ui.hub.emit(dict(obd_connected=True, speed_obd=73), 'speed_obd')
            ui.update()
            self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertIn('記録エラー', ui.toast[0])
        self.assertFalse(prior.path.with_suffix('.closed').exists())
        self.assertTrue(ui.hub.log.enabled)

    def test_web_link_code_survives_motion_and_speed_loss_but_not_suspend(self):
        import threading
        from unittest.mock import patch
        ui = self.ui
        shown = threading.Event()

        def pending(credential, stop, show):
            show('TEST-WEB2', float('inf'))
            shown.set()
            stop.wait(3)
            raise InterruptedError

        self.enterContext(patch('dm_web.Device.link', side_effect=pending))
        ui._web()
        self.shoulder(pygame.CONTROLLER_BUTTON_A)  # 連携先の確認: no code entry, straight to the 連携コード.
        self.assertTrue(shown.wait(2))
        for speed in (70, None):
            ui.hub.emit(dict(obd_connected=speed is not None, speed_obd=speed))
            ui.update()
            self.assertEqual(ui.web.screen, 'code')
        worker = ui.web.worker
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSLOST))
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertFalse(ui.web.active)
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(ui.web.code)

    def test_passenger_can_change_units_browse_devices_and_reset_laps(self):
        ui = self.ui
        for speed in (70, None):
            with self.subTest(speed=speed):
                ui.hub.emit(dict(obd_connected=speed is not None, speed_obd=speed))
                ui.update()
                ui._enter(SETTINGS, ui._settings_panel('vehicle'))
                ui.row['vehicle'] = 0
                before = ui.units['speed']
                self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_RIGHT)
                self.assertNotEqual(ui.units['speed'], before)
                self.squeeze(pygame.CONTROLLER_AXIS_TRIGGERLEFT, 2)
                self.assertEqual(ui.panel.key, 'devices')
                ui.hub.found = [('obd', '11:22:33:AA:BB:CC'), ('racebox', '00:11:22:33:44:55')]
                self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_DOWN)
                self.assertEqual(ui.hub.selection, 1)
                self.shoulder(pygame.CONTROLLER_BUTTON_B)
                self.assertFalse(ui.hub.found)
                ui.hub.selection = 0
                ui._enter(1, 0)
                ui.timer.update(-2, 1, True)
                ui.timer.update(2, 1.4, True)
                self.assertIsNotNone(ui.timer.elapsed)
                self.shoulder(pygame.CONTROLLER_BUTTON_X)
                self.assertIsNone(ui.timer.elapsed)

    def test_history_goal_allows_missing_speed_and_motion_but_not_active_logging(self):
        from dm_racebox import _Decoder
        from dm_recording import SessionLog
        from test_racebox import SAMPLE, MOVING

        ui = self.ui
        ui.history.folder = ui.config.parent
        log = SessionLog(ui.history.folder)
        log.start()
        for frame in _Decoder().feed(SAMPLE + MOVING):
            log.append(frame)
        log.close()
        ui._enter(HISTORY)
        ui.act('A')
        ui.history.summary_job.join(2)
        ui.update()
        ui.hub.log.enabled = True
        ui.act('RIGHT')
        self.assertEqual(ui.history.view, 'detail')
        ui.hub.log.enabled = False
        self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_LEFT)
        self.assertEqual(ui.history.view, 'goal')
        for speed in (60, None, 40):
            ui.hub.emit(dict(obd_connected=speed is not None, speed_obd=speed))
            ui.update()
            self.assertEqual(ui.history.view, 'goal')
        self.assertFalse(log.path.with_suffix('.goal.json').exists())
        self.shoulder(pygame.CONTROLLER_BUTTON_DPAD_RIGHT)
        self.shoulder(pygame.CONTROLLER_BUTTON_A)
        self.assertTrue(log.path.with_suffix('.goal.json').exists())

    def test_held_stick_does_not_change_settings_after_entering_panel(self):
        self.ui.panel_idx['settings'] = self.ui._settings_panel('vehicle')  # Where settings were left.
        self.frame(1, y=-30000)
        self.assertEqual(self.ui.menu_cursor, SETTINGS)
        self.frame(2, x=30000)
        speed = self.ui.units['speed']
        self.ui.act('A')
        self.frame(3, x=30000)
        self.assertEqual(self.ui.units['speed'], speed)
        self.frame(4)
        self.frame(5, x=30000)
        self.assertNotEqual(self.ui.units['speed'], speed)


class RecordChordTests(unittest.TestCase):
    """L2 and R2 held together start, pause and end the recording; alone each still acts once."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / 'logs'
        self.card = self.enterContext(patch('drive_mode_ui.destination',
                                            return_value=(self.folder, self.root.stat().st_dev)))
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root)
        self.ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pygame.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        self.addCleanup(self.ui.hub.close)
        self.ui.hub.start()
        self.ui._change_log(0, True)
        self.ui.notice = None
        pygame.event.clear()
        self.ui.pads = {7: SimpleNamespace(get_axis=lambda axis: 0)}
        self.now = 100.0
        self.enterContext(patch('time.monotonic', side_effect=lambda: self.now))

    def frame(self, after=0, **triggers):
        """One frame `after` seconds on, with L2 / R2 pressed (True) or released (False) in it."""
        self.now += after
        for name, down in triggers.items():
            axis = pygame.CONTROLLER_AXIS_TRIGGERLEFT if name == 'L2' else pygame.CONTROLLER_AXIS_TRIGGERRIGHT
            pygame.event.post(pygame.event.Event(pygame.CONTROLLERAXISMOTION, axis=axis,
                                                 value=32767 if down else 0, instance_id=7))
        self.ui.process_events()

    def written(self):
        """A GPS sample on disk: the recording's file exists."""
        from dm_racebox import _Decoder
        from test_racebox import SAMPLE

        log = self.ui.hub.log
        self.ui.hub.emit(next(_Decoder().feed(SAMPLE)))
        deadline = time.perf_counter() + 3
        while log.path is None and time.perf_counter() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(log.path)
        return log

    def test_a_second_of_l2_and_r2_starts_pauses_and_goes_on_as_they_are_let_go_and_three_end_it(self):
        ui = self.ui
        panel = ui.panel
        log = self.written()
        self.assertEqual(ui.chord_action, '一時停止')
        self.frame(L2=True)
        self.frame(.0625, R2=True)
        self.assertEqual(ui.chord_progress, 0)
        self.frame(1.5)
        self.assertEqual((ui.chord_progress, ui.phase), (.5, 'recording'))  # Nothing while they are held,
        self.frame(.0625, R2=False)
        self.assertEqual(ui.phase, 'recording')
        self.frame(.125)
        self.assertEqual((ui.phase, ui.record_state, ui.notice.title), ('paused', 'paused', '一時停止しました'))
        self.frame(.5, R2=True)  # and once for a hold: L2 was never let go.
        self.frame(4)
        self.assertEqual((ui.phase, ui.chord_progress), ('paused', None))
        self.frame(.0625, L2=False, R2=False)
        self.assertEqual((ui.chord_action, log.enabled), ('記録再開', True))
        self.frame(1, R2=True, L2=True)
        self.frame(1)
        self.frame(.0625, R2=False, L2=False)
        self.frame(.125)
        self.assertEqual((ui.phase, ui.notice.title, ui.notice.sound), ('recording', '記録を再開しました', 'beep'))
        self.assertIs(ui.hub.log, log)
        self.frame(1, R2=True, L2=True)
        self.frame(2.9375)
        self.assertTrue(log.enabled)
        self.frame(.0625)
        self.assertFalse(ui.hub.log.enabled)
        self.assertTrue(log.path.with_suffix('.closed').exists())  # Saved like the 記録 row's end.
        self.assertEqual((ui.notice.title, ui.notice.sound), ('記録を終了しました', 'double'))
        self.assertIsNone(ui.chord_progress)
        self.frame(3)
        self.frame(.0625, L2=False)
        self.frame(.0625, R2=False)
        self.frame(.125)
        self.assertEqual(ui.phase, 'stopped')  # Letting go does nothing more.
        self.assertIs(ui.panel, panel)  # And neither trigger switched the panel.
        self.frame(1, R2=True, L2=True)
        self.assertEqual(ui.chord_action, '記録開始')
        self.frame(.875)
        self.assertFalse(ui.hub.log.enabled)
        self.frame(.125)
        self.assertTrue(ui.hub.log.enabled)
        self.assertEqual((ui.record_state, ui.notice.title, ui.notice.sound), ('waiting', '記録を開始しました', 'beep'))
        self.frame(4)
        self.frame(.25, R2=False, L2=False)
        self.frame(.125)
        self.assertEqual(ui.phase, 'recording')  # However long it was held.
        self.assertIs(ui.panel, panel)

    def test_from_a_pause_three_seconds_end_it(self):
        ui = self.ui
        log = self.written()
        ui._pause()
        self.frame(L2=True, R2=True)
        self.frame(1.5)
        self.assertEqual(ui.phase, 'paused')
        self.frame(1.5)
        self.assertEqual((ui.phase, ui.open.id, ui.hub.log.enabled), ('stopped', None, False))
        self.assertTrue(log.path.with_suffix('.closed').exists())
        self.frame(.25, L2=False, R2=False)
        self.frame(.25)
        self.assertEqual(ui.phase, 'stopped')

    def test_letting_go_early_does_nothing_and_neither_trigger_switches(self):
        ui = self.ui
        panel = ui.panel
        self.frame(R2=True)
        self.frame(.0625, L2=True)
        self.frame(.875)
        self.frame(.0625, R2=False)
        self.frame(.125)
        self.assertIsNone(ui.chord_progress)
        self.frame(2)
        self.frame(.0625, L2=False)
        self.assertEqual(ui.phase, 'recording')
        self.assertIs(ui.panel, panel)
        self.assertNotIn('記録', ui.toast[0])
        self.frame(1, L2=True, R2=True)
        self.frame(.5, L2=False)
        self.frame(.125)
        self.frame(.125, L2=True)  # Pressed again while R2 is still down: a full second from here.
        self.frame(.875)
        self.frame(.0625, L2=False)
        self.frame(.125)
        self.assertEqual(ui.phase, 'recording')
        self.frame(.125, L2=True)
        self.frame(1)
        self.frame(.0625, L2=False)
        self.frame(.125)
        self.assertEqual(ui.phase, 'paused')

    def test_a_button_that_bounces_neither_cuts_a_hold_nor_acts_twice(self):
        ui = self.ui
        self.frame(L2=True, R2=True)
        self.frame(1.5)
        self.frame(.03125, R2=False)
        self.frame(.03125, R2=True)  # Within RELEASE_S: still the same hold,
        self.assertEqual(ui.phase, 'recording')
        self.frame(1.0625)
        self.frame(.0625, L2=False)
        self.frame(.0625, L2=True)
        self.frame(.0625)
        self.frame(.25)
        self.assertEqual(ui.phase, 'stopped')  # to its end, three seconds after it began.
        self.frame(.0625, L2=False, R2=False)
        self.frame(.03125, L2=True, R2=True)
        self.frame(.03125, L2=False, R2=False)
        self.frame(2)
        self.assertEqual(ui.phase, 'stopped')
        self.frame(L2=True, R2=True)
        self.frame(1)
        self.frame(.0625, L2=False, R2=False)
        self.assertEqual(ui.phase, 'recording')
        self.frame(1, L2=True, R2=True)
        self.frame(1.25)
        for _ in range(3):  # As both are let go.
            self.frame(.03125, L2=False, R2=False)
            self.frame(.03125, L2=True, R2=True)
        self.frame(.03125, L2=False, R2=False)
        self.frame(.125)
        self.assertEqual(ui.phase, 'paused')
        self.frame(3)
        self.assertEqual(ui.phase, 'paused')

    def test_a_frame_that_took_long_makes_no_hold_longer_than_it_was(self):
        ui = self.ui
        self.frame(L2=True, R2=True)
        self.frame(.75)
        self.frame(2.5, R2=False, L2=False)  # Let go at some moment of it.
        self.frame(.125)
        self.assertEqual(ui.phase, 'recording')
        self.frame(L2=True, R2=True)
        self.frame(1.25)
        self.frame(5, R2=False, L2=False)
        self.frame(.125)
        self.assertEqual(ui.phase, 'paused')  # Not its end.

    def test_a_release_in_slow_frames_is_no_bounce(self):
        ui = self.ui
        self.frame(L2=True, R2=True)
        self.frame(1.25)
        self.frame(.25, R2=False)
        self.frame(.25, R2=True)
        self.assertEqual(ui.phase, 'paused')
        self.frame(4)
        self.assertEqual(ui.phase, 'paused')  # Nothing more until both are let go.
        self.frame(.25, L2=False, R2=False)
        self.frame(.25, L2=True, R2=True)
        self.frame(.5)
        pygame.event.clear()
        for down in (False, True):  # Off and on again within one frame, too early to go on:
            pygame.event.post(pygame.event.Event(pygame.CONTROLLERAXISMOTION, axis=pygame.CONTROLLER_AXIS_TRIGGERLEFT,
                                                 value=32767 if down else 0, instance_id=7))
        self.frame(.25)
        self.frame(2.5)
        self.assertEqual(ui.phase, 'paused')  # counted anew.
        self.frame(.5)
        self.assertEqual(ui.phase, 'stopped')

    def test_the_same_trigger_of_another_pad_changes_nothing(self):
        ui = self.ui
        self.frame(L2=True, R2=True)
        for value in (32767, 0):
            pygame.event.post(pygame.event.Event(pygame.CONTROLLERAXISMOTION, axis=pygame.CONTROLLER_AXIS_TRIGGERLEFT,
                                                 value=value, instance_id=8))
            self.frame(.75)
        self.frame(1.5)
        self.assertEqual(ui.phase, 'stopped')  # Three seconds of the first.

    def test_a_hold_is_for_what_it_began_with(self):
        ui = self.ui
        ui._pause()
        self.frame(L2=True, R2=True)
        self.frame(1.5)
        ui._change_log(0, False)  # The pause ended it meanwhile.
        self.frame(.25)
        self.frame(2)
        self.frame(.0625, L2=False, R2=False)
        self.frame(.25)
        self.assertEqual(ui.phase, 'stopped')

    def test_a_lone_trigger_switches_once_on_release_or_after_150_ms(self):
        ui = self.ui
        start = ui.panel_idx['street']
        self.frame(R2=True)
        self.assertEqual(ui.panel_idx['street'], start)
        self.frame(.0625, R2=False)  # A tap acts as it is released.
        self.assertEqual(ui.panel_idx['street'], start + 1)
        self.frame(.5, R2=True)
        self.frame(.125)
        self.assertEqual(ui.panel_idx['street'], start + 1)
        self.frame(.03125)  # Held 156 ms without L2: acts while still held,
        self.assertEqual(ui.panel_idx['street'], start + 2)
        self.frame(2)
        self.frame(.0625, R2=False)
        self.assertEqual(ui.panel_idx['street'], start + 2)  # and only once.
        self.frame(.5, L2=True)
        self.frame(.125, R2=True)  # L2 is dropped: a chord began inside its window.
        self.frame(.25, L2=False, R2=False)
        self.assertEqual(ui.panel_idx['street'], start + 2)
        self.frame(.5, L2=True)
        self.frame(.25, L2=False)
        self.assertEqual(ui.panel_idx['street'], start + 1)
        self.assertTrue(ui.hub.log.enabled)

    def test_a_button_pressed_while_a_trigger_waits_acts_after_it(self):
        ui = self.ui
        ui.act('SELECT')
        self.frame(R2=True)
        pygame.event.post(pygame.event.Event(pygame.CONTROLLERBUTTONDOWN, button=pygame.CONTROLLER_BUTTON_DPAD_DOWN,
                                             instance_id=7))
        self.frame(.03125)
        self.assertEqual((ui.menu_cursor, ui.menu_panel), (0, ui.panel_idx['street'] + 2))
        self.frame(.25, R2=False)
        self.assertEqual((ui.menu_cursor, ui.menu_panel), (0, ui.panel_idx['street'] + 2))

    def test_a_release_missed_while_suspended_does_not_make_the_next_press_a_chord(self):
        ui = self.ui
        start = ui.panel_idx['street']
        self.frame(L2=True)
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSLOST))
        self.frame(.0625)
        self.frame(.0625, L2=False)  # Not delivered to a suspended app.
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED))
        self.frame(.0625)
        self.frame(.5, R2=True)
        self.frame(.0625, R2=False)
        self.assertEqual(ui.panel_idx['street'], start + 1)
        self.frame(2)
        self.assertTrue(ui.hub.log.enabled)

    def test_code_entry_questions_and_web_pairing_take_no_chord(self):
        import threading

        ui = self.ui
        shown = threading.Event()

        def pairing(credential, stop, show):
            show('TEST-WEB2', float('inf'))
            shown.set()
            stop.wait(3)
            raise InterruptedError

        def code():
            ui._web()
            ui.web.select('code')
            ui.act('A')
            self.assertTrue(ui.web.entering)

        def pair():
            ui._web()
            ui.act('A')
            self.assertTrue(shown.wait(2))
            ui.update()
            self.assertEqual(ui.web.screen, 'code')

        def unpair():
            ui.hub.addresses = {'obd': '00:11:22:33:44:55'}
            ui._enter(SETTINGS, ui._settings_panel('devices'))
            ui.row['devices'] = 0
            ui.act('X')
            self.assertEqual(ui.confirm, 'unpair')

        def delete():
            self.folder.mkdir(exist_ok=True)
            (self.folder / 'racebox-20261003-151423-1234abcd.csv').touch()
            ui._enter(HISTORY)
            ui.act('X')
            self.assertEqual(ui.history.view, 'delete')

        self.enterContext(patch('dm_web.Device.link', side_effect=pairing))
        for name, enter in (('code', code), ('quit', lambda: ui.act('START')), ('pair', pair),
                            ('unpair', unpair), ('delete', delete)):
            with self.subTest(name):
                enter()
                self.assertIsNone(ui.chord_action)
                self.frame(.0625, L2=True, R2=True)
                if name == 'code':
                    self.assertEqual(ui.web.input, bytes([8, 9]))  # Each trigger is a code input at once.
                self.frame(2)
                self.assertIsNone(ui.chord_progress)
                self.frame(.0625, L2=False, R2=False)
                self.assertTrue(ui.hub.log.enabled)
                self.assertNotIn('記録', ui.toast[0])
                ui.quitting = None
                worker = ui.web.worker
                ui.web.close()
                if worker:
                    worker.join(3)
                ui._enter(0, 1)
        self.assertTrue((self.folder / 'racebox-20261003-151423-1234abcd.csv').exists())

    def test_a_question_that_comes_up_mid_hold_ends_it(self):
        ui = self.ui
        self.frame(L2=True, R2=True)
        ui.act('START')
        self.frame(.5)
        ui.quitting = None
        self.frame(1)
        self.assertIsNone(ui.chord_progress)
        self.assertTrue(ui.hub.log.enabled)  # The cut-off hold needs both released first.

    def test_from_a_recording_error_or_without_a_card_the_hold_says_what_the_record_row_says(self):
        ui = self.ui
        log = ui.hub.log
        log.error, log.enabled = True, False  # As the writer leaves it after a failed write.
        self.assertEqual((ui.record_state, ui.chord_action), ('error', '記録開始'))
        self.frame(L2=True, R2=True)
        self.frame(1)
        self.assertIsNot(ui.hub.log, log)
        self.assertTrue(ui.hub.log.enabled)  # A new session, as A on the 記録 row starts one,
        self.assertEqual(ui.toast[0], '記録エラー・カードを確認')  # and the last one was not saved.
        self.frame(.25, L2=False, R2=False)
        self.frame(.25, L2=True, R2=True)
        self.frame(3)
        self.assertEqual(ui.notice.title, '記録を終了しました')
        self.frame(.25, L2=False, R2=False)
        self.card.return_value = None, None
        self.frame(.25, L2=True, R2=True)
        self.frame(1)
        self.assertEqual((ui.record_state, ui.toast[0]), ('nocard', 'カード未検出・記録停止'))

    def test_stopping_from_the_running_history_entry_rereads_it_without_the_finish_question(self):
        ui = self.ui
        log = self.written()
        ui._enter(HISTORY)
        ui.act('A')
        self.assertEqual((ui.history.view, ui.history.selected.path), ('detail', log.path))
        self.frame(L2=True, R2=True)
        self.frame(3)
        h = ui.history
        self.assertEqual((h.view, h.selected.path, ui.notice.title), ('detail', log.path, '記録を終了しました'))
        self.assertIn('closed', h.selected.parts)  # Read again: sendable at once, like after 記録を終了.
        self.frame(.25, L2=False, R2=False)
        self.assertEqual(ui.panel.key, 'history')


class QuitTests(unittest.TestCase):
    """START asks before closing the app; the window close and SIGTERM do not."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root)
        self.ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pygame.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        self.addCleanup(self.ui.hub.close)
        pygame.event.clear()
        self.clock = self.enterContext(patch('time.monotonic', return_value=100))

    def press(self, *buttons, after=0):
        self.clock.return_value += after
        for button in buttons:
            self.ui.act(button)

    def test_start_asks_first_and_only_a_quits(self):
        ui = self.ui
        mode = ui.mode_idx
        self.press('START')
        self.assertTrue(ui.running)
        self.assertTrue(ui.quitting)
        self.press('START', 'A', after=.4)  # A double START or a held A within 0.5 s does nothing.
        self.assertTrue(ui.running and ui.quitting)
        self.press('L1', 'R1', 'SELECT', 'X', 'Y', after=.2)  # Nothing else acts behind the question.
        self.assertTrue(ui.running and ui.quitting)
        self.assertEqual((ui.mode_idx, ui.menu_open), (mode, False))
        self.press('B')
        self.assertFalse(ui.quitting)
        self.press('START')
        self.press('START', after=.6)  # START again cancels.
        self.assertTrue(ui.running)
        self.assertFalse(ui.quitting)
        self.press('START')
        self.press('A', after=.6)
        self.assertFalse(ui.running)

    def test_quitting_while_recording_says_so_and_saves_the_session(self):
        from dm_racebox import _Decoder
        from dm_recording import SessionLog
        from test_racebox import MOVING

        ui = self.ui
        ui.hub.log = log = SessionLog(self.root)
        log.start()
        log.append(next(_Decoder().feed(MOVING)))
        deadline = time.monotonic_ns() + 3e9
        while log.path is None and time.monotonic_ns() < deadline:
            time.sleep(.01)
        drawn = []
        text = type(ui.display).text

        def record(display, x, y, string, *args, **kwargs):
            drawn.append(string)
            return text(display, x, y, string, *args, **kwargs)

        self.press('START')
        with patch.object(type(ui.display), 'text', record):
            ui.render()
        self.assertIn('KISEKI を終了しますか？', drawn)
        self.assertIn('記録中です。終了すると記録を止めて保存します', drawn)
        self.press('A', after=.6)
        self.assertFalse(ui.running)
        self.assertTrue(log.path.with_suffix('.closed').exists())  # Stopped like the 記録 row does.
        self.assertFalse(ui.hub.log.enabled)

    def test_window_close_still_exits_at_once(self):
        pygame.event.post(pygame.event.Event(pygame.QUIT))
        self.ui.process_events()
        self.assertFalse(self.ui.running)
        self.assertFalse(self.ui.quitting)


class LongRunLimitTests(unittest.TestCase):
    def test_recordings_split_at_the_value_limit_the_web_last_announced(self):
        from dm_recording import MAX_VALUES

        for features, limit in (('{"v2": true, "max_values": 1200000}', 1_200_000), (None, MAX_VALUES)):
            with self.subTest(limit=limit), tempfile.TemporaryDirectory() as tmp:
                config = Path(tmp)
                if features:
                    (config / 'web.features').write_text(features)
                with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
                    ui = DriveModeUI(windowed=True, config_dir=config)
                ui.notice = None  # The words at the start are test_open's.
                self.addCleanup(pygame.quit)
                ui.history.close()
                self.assertEqual(ui.hub.log.max_values, limit)
                ui.hub.split_log(None)  # As a course change does.
                self.assertEqual(ui.hub.log.max_values, limit)
                ui.hub.close()


class WriterTroubleTests(unittest.TestCase):
    """The recorder's trouble by stable name, and its going on in a new file said on screen."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=Path(tmp.name))
        self.ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pygame.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        self.addCleanup(self.ui.hub.close)
        self.clock = self.enterContext(patch('time.monotonic', return_value=100))

    def test_a_new_file_after_card_trouble_is_said_and_the_file_left_behind_recovered(self):
        from drive_mode_ui import RESUMED, RESUMED_S

        ui, log = self.ui, self.ui.hub.log
        with patch.object(ui.auto, 'recover_soon') as soon:
            ui.update()
            self.assertIsNone(ui.writer_state)
            log.trouble, log.error = 'failed', True
            ui.update()
            self.assertEqual((ui.writer_state, ui.record_state), ('failed', 'error'))
            log.trouble, log.error, log.resumes, log.resumed_at = None, False, 1, 100
            ui.update()
            ui.update()
        soon.assert_called_once_with()
        self.assertEqual(ui.writer_state, 'resumed')
        self.assertEqual(ui.toast[0], RESUMED)
        self.clock.return_value += RESUMED_S
        self.assertIsNone(ui.writer_state)

    def test_a_log_replaced_by_the_owner_is_not_taken_for_a_resume(self):
        from dm_recording import SessionLog

        ui = self.ui
        ui.update()
        ui.hub.log = log = SessionLog(None)
        log.resumes = 2  # Whatever another log counted.
        with patch.object(ui.auto, 'recover_soon') as soon:
            ui.update()
        soon.assert_not_called()
