# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Every function of the old flat settings is reachable in the grouped settings with buttons only."""
from itertools import count
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import pygame

from dm_imu import Leveling
from dm_sound import Speaker
from dm_web_credential import Credential
from drive_mode_ui import HISTORY, SETTINGS, DriveModeUI, MODES
from layout import opened


GROUPS = [panel.key for panel in MODES[SETTINGS].panels]
FIRST = {'record': 'logging', 'devices': 'scan', 'web': 'link', 'vehicle': 'speed', 'info': 'guide'}

# Old panel / action → new group, item, buttons and the observable result.
PATHS = [
    ('表示単位 / 速度 ←→', 'vehicle', 'speed', ['RIGHT'], lambda ui: ui.units['speed'] != 'km/h'),
    ('表示単位 / 温度 ←→', 'vehicle', 'temp', ['RIGHT'], lambda ui: ui.units['temp'] != '°C'),
    ('表示単位 / 過給圧 ←→', 'vehicle', 'pressure', ['RIGHT'], lambda ui: ui.units['pressure'] != 'bar'),
    ('油温・水温の警告 / 油温 ←→', 'vehicle', 'oil', ['RIGHT'], lambda ui: ui.warn['oil'] == ui.before + 1),
    ('油温・水温の警告 / 水温 ←→', 'vehicle', 'coolant', ['LEFT'], lambda ui: ui.warn['coolant'] == ui.before - 1),
    ('ギア・シフト灯 / タイヤ ←→', 'vehicle', 'tire', ['RIGHT'], lambda ui: ui.setup.tire != ui.before),
    ('ギア・シフト灯 / 外周補正 ←→', 'vehicle', 'calib', ['RIGHT'], lambda ui: ui.setup.calib > ui.before),
    ('ギア・シフト灯 / 外周補正 A 補正学習', 'vehicle', 'calib', ['A'], lambda ui: ui.calibrate),
    ('ギア・シフト灯 / 許容誤差 ←→', 'vehicle', 'tolerance', ['RIGHT'], lambda ui: ui.setup.tolerance > ui.before),
    ('ギア・シフト灯 / 最低車速 ←→', 'vehicle', 'min_speed_kmh', ['RIGHT'], lambda ui: ui.setup.min_speed_kmh > ui.before),
    ('ギア・シフト灯 / シフト灯 ←→', 'vehicle', 'shift_rpm', ['LEFT'], lambda ui: ui.setup.shift_rpm < ui.before),
    ('ギア・シフト灯 / レッドライン ←→', 'vehicle', 'redline_rpm', ['RIGHT'], lambda ui: ui.setup.redline_rpm > ui.before),
    ('接続機器 / A 機器検索', 'devices', 'scan', ['A'], lambda ui: ui.hub.act.call_args_list[-1].args == ('A',)),
    ('接続機器 / X 全解除', 'devices', 'scan', ['X', 'Y'], lambda ui: ui.hub.act.call_args_list[-1].args == ('X',)),
    ('G センサーのゼロ点 / A 設定', 'devices', 'zero', ['A'], lambda ui: ui._zero.call_args.args == ('A',)),
    ('G センサーのゼロ点 / ←→ 自動・手動', 'devices', 'zero', ['RIGHT'], lambda ui: not ui.zero_auto),
    ('G センサーのゼロ点 / X 解除', 'devices', 'zero', ['X', 'Y'], lambda ui: ui._zero.call_args.args == ('X',)),
    ('車のデータ / ←→ 全部・計器だけ', 'devices', 'car', ['RIGHT'], lambda ui: not ui.hub.extras_wanted),
    ('記録先・開始と停止 / ↑↓ A 記録先を適用', 'record', 'storage', ['RIGHT', 'A'],
     lambda ui: not ui._change_log.called and ui.storage_index == 1),
    ('記録先・開始と停止 / X 開始・停止', 'record', 'logging', ['A'],
     lambda ui: ui._change_log.call_args.args == (0, not ui.hub.log.enabled)),
    ('記録の頻度 / ストリート ←→', 'record', 'rate_street', ['LEFT'], lambda ui: ui.hub.record_hz == 1),
    ('記録の頻度 / ドラッグ ←→', 'record', 'rate_drag', ['LEFT'], lambda ui: ui.record_hz['drag'] == 10),
    ('KISEKI Web / A 連携先の確認・コード発行', 'web', 'link', ['A'], lambda ui: ui.web.screen == 'working'),
    ('KISEKI Web / ↓ 自動送信', 'web', 'auto', ['A'], lambda ui: ui.web.screen == 'auto'),
    ('KISEKI Web / 今すぐ同期（自動送信オン時）', 'web', 'sync', ['A'],
     lambda ui: ui.web.message == '自動送信をオンにすると同期できます'),
    ('KISEKI Web / ゴースト受信（連携後）', 'web', 'ghost', ['A'], lambda ui: ui.web.message.startswith('先に')),
    ('KISEKI Web / X 連携情報を消去', 'web', 'link', ['X'], lambda ui: ui.web.screen == 'reset'),
    ('KISEKI Web / X 消去 → Y 確定', 'web', 'auto', ['X', 'Y'], lambda ui: ui.web.screen == 'working'),
    ('KISEKI Web / ロックコードを設定（任意）', 'web', 'code', ['A'],
     lambda ui: (ui.web.screen, ui.web.mode) == ('entry', 'new')),
    ('操作ガイド', 'info', 'guide', [], lambda ui: ui.settings_item.key == 'guide'),
    ('バージョン', 'info', 'version', [], lambda ui: ui.settings_item.key == 'version'),
]


class SettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=Path(folder.name))
        opened(self, self.ui)
        self.addCleanup(self.ui.history.close)
        self.addCleanup(self.ui.web.close)

    def go(self, group, item):
        """From the dashboard with buttons only: Y, L2/R2 to the group, ↑↓ to the item."""
        ui = self.ui
        ui._enter(0, 1)
        ui.act('Y')
        for _ in GROUPS:
            ui.act('L2')
        for _ in range(GROUPS.index(group)):
            ui.act('R2')
        self.assertEqual(ui.panel.key, group)
        for _ in range(14):
            current = ui.web.items[ui.web.cursor] if group == 'web' else ui.settings_item.key
            if current == item:
                return
            ui.act('DOWN')
        self.fail(f'{item} is not reachable in {group}')

    def test_every_old_settings_function_has_a_button_path(self):
        for old, group, item, buttons, check in PATHS:
            with self.subTest(old=old):
                self.setUp()
                ui = self.ui
                ui.hub.act = MagicMock()
                ui._zero = MagicMock()
                ui._change_log = MagicMock(return_value=True)
                ui.hub.addresses = {'obd': '00:11:22:33:44:55'}
                ui.hub.leveling = Leveling([0.1, 0.0, 1.0])
                self.go(group, item)
                ui.web.saved = group == 'web' and buttons[0] == 'X'
                if item in ('oil', 'coolant'):
                    ui.before = ui.warn[item]
                elif item in ('tire', 'calib', 'tolerance', 'min_speed_kmh', 'shift_rpm', 'redline_rpm'):
                    ui.before = getattr(ui.setup, item)
                with patch('dm_web.Credential.delete'), patch('dm_web.Device.link', side_effect=InterruptedError), \
                        patch('drive_mode_ui.time.monotonic', side_effect=count(1000)), \
                        patch('dm_web.monotonic', side_effect=count(1000)):
                    for button in buttons:
                        ui.act(button)
                    if ui.web.worker:  # Inside the patches: a worker outliving them once reached the real Web.
                        ui.web.worker.join(3)
                        self.assertFalse(ui.web.worker.is_alive())
                self.assertTrue(check(ui))
                ui.render()

    def test_camera_flash_is_on_by_default_and_the_choice_is_kept(self):
        ui = self.ui
        self.go('vehicle', 'camera_flash')
        item = ui.settings_item
        self.assertEqual((item.label, item.value, item.change), ('オービス接近時の画面点滅', 'オン', True))
        ui.render()
        for button, value in (('RIGHT', 'オフ'), ('LEFT', 'オン'), ('LEFT', 'オフ')):
            ui.act(button)
            self.assertEqual(ui.settings_item.value, value)
            self.assertEqual(json.loads(ui.config.read_text())['camera_flash'], value == 'オン')
        ui.render()
        ui.camera_flash = True
        ui._load()
        self.assertFalse(ui.camera_flash)
        ui.config.write_text(json.dumps({'camera_flash': 'off'}))  # Not a choice: ignored.
        ui.camera_flash = True
        ui._load()
        self.assertTrue(ui.camera_flash)

    def test_camera_sound_is_on_by_default_kept_and_silences_at_once(self):
        ui = self.ui
        self.go('vehicle', 'camera_sound')
        item = ui.settings_item
        self.assertEqual((item.label, item.value, item.change), ('オービスの警告音', 'オン', True))
        ui.render()
        with patch.object(ui.speaker, 'play') as play:
            for button, value in (('RIGHT', 'オフ'), ('LEFT', 'オン'), ('LEFT', 'オフ')):
                ui.act(button)
                self.assertEqual(ui.settings_item.value, value)
                self.assertEqual(json.loads(ui.config.read_text())['camera_sound'], value == 'オン')
            self.assertEqual([call.args for call in play.call_args_list], [('beep',)])  # A sample, turned on.
        saved = ui.config.read_text()
        ui.camera_sound = True
        ui._enter(0, 1)
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.camera = (30, 60, False, 0)
        with patch.object(ui.speaker, 'play') as play:
            ui.render()
            ui.camera_sound = False
            ui.render()
            self.assertEqual([call.args for call in play.call_args_list], [('tone',), ('stop',)])
        ui.config.write_text(saved)
        self.assertFalse(self.reopen().camera_sound)
        ui.config.write_text(json.dumps({'camera_sound': 'off'}))  # Not a choice: ignored.
        self.assertTrue(self.reopen().camera_sound)

    def test_heat_sound_is_on_by_default_and_the_choice_is_kept(self):
        ui = self.ui
        keys = [item.key for item in ui.settings_items('vehicle')]
        self.assertEqual(keys[keys.index('coolant') + 1], 'heat_sound')
        self.go('vehicle', 'heat_sound')
        item = ui.settings_item
        self.assertEqual((item.label, item.value, item.change), ('温度の警告音', 'オン', True))
        ui.render()
        with patch.object(ui.speaker, 'play') as play:
            for button, value in (('RIGHT', 'オフ'), ('LEFT', 'オン'), ('LEFT', 'オフ')):
                ui.act(button)
                self.assertEqual(ui.settings_item.value, value)
                self.assertEqual(json.loads(ui.config.read_text())['heat_sound'], value == 'オン')
            self.assertEqual([call.args for call in play.call_args_list], [('heat',)])  # A sample, turned on.
        self.assertFalse(self.reopen().heat_sound)

    def heard(self, coolant=None, oil=None):
        """The sounds that a frame starts at these temperatures."""
        ui = self.ui
        ui.tm.coolant_c, ui.tm.oil_c = coolant, oil
        with patch.object(ui.speaker, 'play') as play:
            ui.render()
        return [call.args[0] for call in play.call_args_list]

    def test_a_temperature_warning_sounds_as_it_begins_and_every_5_degrees_further(self):
        ui = self.ui
        ui.notice = None
        ui.warn = {'oil': 120, 'coolant': 100}
        self.heard()  # That no card is there.
        for degrees, sound in ((99, 0), (100, 1), (103, 0), (99, 0), (100, 0), (105, 1), (104, 0), (105, 0), (109, 0),
                               (117, 1), (119, 0), (120, 1), (None, 0), (120, 0),  # OBD away and back: nothing new.
                               (98, 0), (100, 1)):
            with self.subTest(degrees):
                self.assertEqual(self.heard(degrees), ['heat'] * sound)
        self.assertEqual(self.heard(100, 121), ['heat'])  # The oil, for itself.
        self.assertEqual(self.heard(105, 125), ['heat'])  # Both at once: one sound.
        self.heard()
        self.heard(90, 90)
        ui.heat_sound = False
        self.assertEqual(self.heard(110), [])
        ui.heat_sound = True
        self.assertEqual(self.heard(110), [])  # Turned on later: from the next step on.
        self.assertEqual(self.heard(115), ['heat'])

    def test_the_heat_sound_waits_for_a_camera_to_pass(self):
        ui = self.ui
        ui.notice = None
        ui.warn = {'oil': 120, 'coolant': 100}
        self.heard()
        ui._enter(0, 1)
        ui.tm.racebox_connected, ui.tm.fix, ui.tm.speed_gnss = True, '3D', 42
        ui.camera = (30, 60, False, 0)
        self.assertEqual(self.heard(101), ['tone'])
        self.assertEqual(self.heard(106), [])
        ui.camera = None
        self.assertEqual(self.heard(106), ['stop', 'heat'])
        ui.camera = (30, 60, False, 0)
        ui.camera_sound = False  # It has no sounds to cover.
        self.assertEqual(self.heard(111), ['heat'])
        ui.camera_sound = True
        self.heard(116)
        self.heard(90)
        ui.camera = None
        self.assertEqual(self.heard(90), ['stop'])  # Cool again meanwhile: nothing left to say.

    def test_without_an_audio_output_the_sound_row_says_so(self):
        ui = self.ui
        pygame.mixer.quit()
        ui.speaker = Speaker()
        self.go('vehicle', 'camera_sound')
        drawn, real = [], type(ui.display).text

        def text(display, x, y, string, *args, **kwargs):
            drawn.append(string)
            return real(display, x, y, string, *args, **kwargs)

        with patch.object(type(ui.display), 'text', text):
            ui.render()
            self.assertIn('警告音を出せません', drawn)
            ui.act('RIGHT')
            ui.act('LEFT')  # On again: no sample beep to hear, so it says why.
            self.assertEqual(ui.toast[0], '警告音を出せません')

    def reopen(self):
        """The app started again on the same settings.json."""
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.ui.config.parent)
        opened(self, ui)
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.web.close)
        return ui

    def test_record_rates_default_to_street_5_hz_and_settings_without_them_migrate(self):
        defaults = {'street': 5, 'circuit': 25, 'touge': 25, 'drag': 25}
        self.assertEqual(self.ui.record_hz, defaults)
        self.assertEqual(self.ui.hub.record_hz, 5)  # The app opens on ストリート.
        for saved, rates in (
                ({'storage': 'TF2', 'camera_flash': False}, defaults),  # 0.7.2 and older: ストリート was 1 Hz.
                ({'record_hz': {'street': 1, 'circuit': 10, 'touge': 5, 'drag': 25}},
                 {'street': 1, 'circuit': 10, 'touge': 5, 'drag': 25}),
                ({'record_hz': {'street': 2, 'circuit': '10', 'touge': True, 'drag': 5.0}}, defaults),
                ({'record_hz': {'circuit': 1}}, dict(defaults, circuit=1)),
                ({'record_hz': 5}, defaults)):
            with self.subTest(saved=saved):
                self.ui.config.write_text(json.dumps(saved))
                ui = self.reopen()
                self.assertEqual(ui.record_hz, rates)
                self.assertEqual(ui.hub.record_hz, rates['street'])

    def test_record_rate_rows_apply_at_once_to_the_last_drive_mode_only(self):
        ui = self.ui
        log = ui.hub.log
        log.folder, log.enabled, log.path = Path(ui.config.parent), True, Path('run.csv')
        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        self.go('record', 'rate_street')
        item = ui.settings_item
        self.assertEqual((item.label, item.value, item.change), ('記録の頻度（ストリート）', '5 Hz', True))
        self.assertEqual(ui.storage_status, '記録中・GPS 5 Hz')
        for button, hz in (('LEFT', 1), ('LEFT', 1), ('RIGHT', 5), ('RIGHT', 10), ('RIGHT', 25), ('RIGHT', 25)):
            ui.act(button)
            self.assertEqual((ui.settings_item.value, ui.hub.record_hz), (f'{hz} Hz', hz))  # While recording.
            self.assertEqual(ui.storage_status, f'記録中・GPS {hz} Hz')
            self.assertEqual(json.loads(ui.config.read_text())['record_hz']['street'], hz)
            ui.render()
        self.assertIs(ui.hub.log, log)  # The same session file throughout.
        self.go('record', 'rate_circuit')
        ui.act('LEFT')
        self.assertEqual((ui.record_hz['circuit'], ui.hub.record_hz), (10, 25))  # ストリート still applies.
        ui.render()
        ui._enter(next(i for i, m in enumerate(MODES) if m.key == 'circuit'))
        self.assertEqual(ui.hub.record_hz, 10)
        ui.act('Y')  # Settings keep the last drive mode's rate.
        self.assertEqual((ui.mode.key, ui.hub.record_hz), ('settings', 10))

    def test_one_navigation_model_in_every_group(self):
        ui = self.ui
        for group in GROUPS:
            with self.subTest(group=group):
                self.go(group, FIRST[group])
                for button in ('LEFT', 'RIGHT'):
                    ui.act(button)
                    self.assertEqual(ui.panel.key, group)  # ←→ never leaves the group.
                ui.render()
                ui.act('Y')
                self.assertNotEqual(ui.mode.key, 'settings')
                self.go(group, FIRST[group])
                ui.act('B')
                self.assertNotEqual(ui.mode.key, 'settings')

    def test_release_is_confirmed_with_y_after_a_pause_and_never_by_a_double_x(self):
        ui = self.ui
        ui.hub.act = MagicMock()
        ui.hub.addresses = {'racebox': '00:11:22:33:44:55'}
        ui.hub.leveling = Leveling([0.1, 0.0, 1.0])
        self.go('devices', 'scan')
        clock = self.enterContext(patch('drive_mode_ui.time.monotonic', return_value=10))
        for item, done in (('scan', lambda: ui.hub.act.called), ('zero', lambda: ui.hub.leveling is None)):
            with self.subTest(item=item):
                self.go('devices', item)
                clock.return_value += 10
                ui.act('X')
                ui.act('X')  # Habitual double press: dropped inside the 0.5 s guard.
                ui.act('Y')
                self.assertTrue(ui.confirm and not done())
                ui.render()
                clock.return_value += .6
                ui.act('X')  # Now X cancels.
                self.assertIsNone(ui.confirm)
                self.assertFalse(done())
                ui.act('X')
                clock.return_value += .6
                ui.act('B')
                self.assertIsNone(ui.confirm)
                self.assertEqual(ui.mode.key, 'settings')
                ui.act('X')
                clock.return_value += .6
                ui.act('L2')
                self.assertIsNone(ui.confirm)
                self.assertFalse(done())
                self.go('devices', item)
                ui.act('X')
                clock.return_value += .6
                ui.act('Y')
                self.assertIsNone(ui.confirm)
                self.assertTrue(done())
        self.assertEqual(ui.hub.act.call_args.args, ('X',))

    def test_web_erase_and_history_delete_use_the_same_confirmation(self):
        ui = self.ui
        clock = self.enterContext(patch('dm_web.monotonic', return_value=50))
        Credential(ui.web.folder).create()  # Something to erase.
        self.go('web', 'link')
        ui.act('X')
        self.assertEqual(ui.web.screen, 'reset')
        ui.act('X')
        ui.act('Y')
        self.assertEqual(ui.web.screen, 'reset')
        clock.return_value += .6
        ui.act('X')
        self.assertEqual(ui.web.screen, 'root')
        ui.act('X')
        clock.return_value += .6
        with patch('dm_web.Credential.delete') as delete:
            ui.act('Y')
            ui.web.worker.join(3)
        delete.assert_called_once()

        folder = Path(self.ui.config.parent) / 'logs'
        folder.mkdir()
        run = folder / 'racebox-20000101-000000-abcd1234.csv'
        run.write_text('x')
        ui.history.folder = folder
        ui._enter(HISTORY)
        history_clock = self.enterContext(patch('dm_sessions.monotonic', return_value=70))
        ui.act('X')
        self.assertEqual(ui.history.view, 'delete')
        for button in ('X', 'Y', 'A'):
            ui.act(button)  # Within the guard: nothing happens.
        self.assertTrue(run.exists())
        history_clock.return_value += .6
        ui.act('A')  # A no longer deletes.
        self.assertTrue(run.exists())
        ui.act('X')
        self.assertEqual(ui.history.view, 'list')
        self.assertTrue(run.exists())
        ui.act('X')
        history_clock.return_value += .6
        ui.act('Y')
        self.assertFalse(run.exists())

    def test_stopping_a_recording_needs_a_second_a_within_three_seconds(self):
        ui = self.ui
        ui._change_log = MagicMock(return_value=True)
        ui.hub.log.enabled = True
        self.go('record', 'logging')
        clock = self.enterContext(patch('drive_mode_ui.time.monotonic', return_value=100))
        ui.act('A')
        ui._change_log.assert_not_called()
        self.assertEqual(ui.settings_item.a, 'もう一度 A で記録を終了')
        ui.render()
        clock.return_value = 100.3
        ui.act('A')  # A habitual double press inside the first 0.5 s is dropped, still armed.
        ui._change_log.assert_not_called()
        self.assertEqual(ui.settings_item.a, 'もう一度 A で記録を終了')
        clock.return_value = 100.6
        ui.act('A')
        ui._change_log.assert_called_once_with(0, False)
        ui._change_log.reset_mock()
        clock.return_value = 200
        ui.act('A')
        clock.return_value = 103.5
        ui.act('A')  # Too late: arms again instead of stopping.
        ui._change_log.assert_not_called()
        ui.act('DOWN')
        ui.act('UP')
        ui.act('A')  # Any other button in between disarms.
        ui._change_log.assert_not_called()
        clock.return_value = 105
        ui.act('A')
        ui._change_log.assert_called_once_with(0, False)

    def test_starting_needs_no_confirmation(self):
        ui = self.ui
        ui._change_log = MagicMock(return_value=True)
        ui.hub.log.enabled = False
        self.go('record', 'logging')
        ui.act('A')
        ui._change_log.assert_called_once_with(0, True)

    def test_settings_open_on_a_harmless_row_then_on_the_last_group(self):
        ui = self.ui
        ui.hub.addresses = {'racebox': '00:11:22:33:44:55'}
        ui.panel_idx['settings'] = GROUPS.index('record')
        ui._enter(0, 1)
        ui.act('Y')
        self.assertEqual((ui.panel.key, ui.settings_item.key), ('record', 'storage'))
        ui.act('R2')
        ui.act('R2')
        ui.act('R2')
        ui.act('Y')
        ui.act('Y')
        self.assertEqual(ui.panel.key, 'vehicle')

    def test_cancelling_a_zero_measurement_keeps_the_previous_zero(self):
        ui = self.ui
        previous = Leveling([0.1, 0.0, 1.0])
        ui.hub.leveling, ui.hub.capture = previous, object()
        self.go('devices', 'zero')
        self.assertEqual(ui.settings_item.x, '中止')
        ui.act('X')
        self.assertIsNone(ui.hub.capture)
        self.assertIs(ui.hub.leveling, previous)

    def test_storage_change_waits_for_a_and_ghost_panel_opens_its_web_item(self):
        ui = self.ui
        ui._change_log = MagicMock(return_value=True)
        self.go('record', 'storage')
        ui.act('RIGHT')
        ui.act('Y')
        self.assertEqual(ui.storage_index, 0)
        ui._change_log.assert_not_called()
        circuit = next(i for i, m in enumerate(MODES) if m.key == 'circuit')
        ui._enter(circuit, next(i for i, p in enumerate(MODES[circuit].panels) if p.key == 'ghost'))
        ui.act('A')
        self.assertEqual((ui.panel.key, ui.web.items[ui.web.cursor]), ('web', 'ghost'))


if __name__ == '__main__':
    unittest.main()
