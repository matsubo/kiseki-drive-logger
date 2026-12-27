# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Oil temperature on a car that says it has none (ZC33S): gone from the screen, not from the settings."""
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pygame as pg

from dm_live import OBD_EMPTY
from dm_obd import FIELDS
from drive_mode_ui import DRIVES, SETTINGS, DriveModeUI
from layout import Texts


HAS_OIL = dict.fromkeys(FIELDS, True)
NO_OIL = HAS_OIL | {'oil_c': False}
UNREAD = {field: True for field in FIELDS if field not in ('oil_c', 'voltage_v')}  # The bitmap 0140 did not come.


class NoOilTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = 100.0
        self.enterContext(patch('time.monotonic', side_effect=lambda: self.now))
        self.enterContext(patch('dm_live.monotonic', side_effect=lambda: self.now))
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=self.root)
        self.ui.notice = None  # The words at the start are test_open's.
        self.addCleanup(pg.quit)
        self.addCleanup(delattr, self.ui, 'display')
        self.addCleanup(self.ui.history.close)
        self.ui.toast = ('', 0)
        self.ui.hub.log.folder, self.ui.hub.log.enabled = self.root, True

    def obd(self, support, **values):
        """A reply from a car whose bitmaps said `support`."""
        self.now += .1
        self.ui.hub.emit(dict(OBD_EMPTY, obd_connected=True, obd_support=support, rpm=2000.0, coolant_c=88.0,
                              voltage_v=14.1) | values, 'rpm')
        self.ui.update()

    def drop(self):
        """The connection goes, as the worker says it."""
        self.now += 5
        self.ui.hub.emit(OBD_EMPTY)
        self.ui.update()

    def boxes(self):
        with Texts() as texts:
            self.ui.render()
            return [(string, box) for string, box, _ in texts.boxes]

    def cells(self):
        """The dashboard's lower row: {label: x} and the numbers with their centres."""
        row = [(string, box) for string, box in self.boxes() if 340 <= box.centery <= 385]
        labels = {string: box.x for string, box in row if string in ('COOLANT', 'OIL', 'SUPPLY')}
        return labels, [string for string, _ in row]

    def test_the_dashboard_keeps_oil_until_the_car_says_it_has_none(self):
        before = self.cells()
        self.assertEqual(list(before[0]), ['COOLANT', 'OIL', 'SUPPLY'])
        self.obd(UNREAD)  # Connected, that bitmap not read: unknown is not absent.
        self.assertEqual(self.cells()[0], before[0])
        self.obd(HAS_OIL, oil_c=96.0)
        self.assertEqual(self.cells()[0], before[0])
        self.obd(NO_OIL)
        labels, row = self.cells()
        self.assertEqual(list(labels), ['COOLANT', 'SUPPLY'])
        self.assertEqual(row, ['COOLANT', '°C', '88', 'SUPPLY', 'V', '14.1'])  # Nothing in its place.
        self.assertEqual(labels['COOLANT'], before[0]['COOLANT'])
        self.assertAlmostEqual(labels['SUPPLY'] - 10, 320, delta=2)  # Each has half of the row's 600 px.
        self.ui.tm.peak_coolant_c = 95.0
        self.ui.act('A')  # Peaks too.
        self.assertEqual(self.cells()[1], ['COOLANT', '°C', '95', 'SUPPLY', 'V', '14.1'])

    def test_a_reconnect_never_brings_it_back_and_only_a_bitmap_does(self):
        self.obd(NO_OIL)
        for step in (self.drop, lambda: self.obd(None), lambda: self.obd(UNREAD), self.drop, lambda: self.obd(NO_OIL),
                     self.drop, lambda: self.ui.hub._forget('obd'), self.ui.update):
            step()
            self.assertNotIn('OIL', self.cells()[0])
        self.obd(HAS_OIL, oil_c=96.0)  # Another car.
        self.assertIn('OIL', self.cells()[0])
        self.drop()
        self.assertIn('OIL', self.cells()[0])

    def test_no_driving_panel_or_setting_names_it(self):
        ui = self.ui

        def screens():
            named = set()
            for m, mode in enumerate(DRIVES):
                for p, panel in enumerate(mode.panels):
                    ui._enter(m, p)
                    self.now += 1
                    if any('OIL' in str(s) or '油温' in str(s) for s, _ in self.boxes()):
                        named.add(panel.key)
            for group in ('record', 'devices', 'vehicle', 'info'):
                ui._enter(SETTINGS, ui._settings_panel(group))
                for row, item in enumerate(ui.settings_items()):
                    ui.row[group] = row
                    if any('OIL' in str(s) or '油温' in str(s) for s, _ in self.boxes()):
                        named.add(item.key)
            return named

        self.obd(HAS_OIL, oil_c=96.0)
        self.assertTrue({'dash', 'speed', 'temp', 'pressure', 'oil', 'coolant'} <= screens())
        self.obd(NO_OIL)
        self.assertEqual(screens(), set())

    def rows(self):
        return [item.key for item in self.ui.settings_items()]

    def test_its_warning_row_goes_and_the_saved_value_stays(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        ui.row['vehicle'] = self.rows().index('oil')
        for _ in range(5):
            ui.act('RIGHT')
        value = ui.warn['oil']
        self.obd(NO_OIL)
        self.assertNotIn('oil', self.rows())
        ui.act('RIGHT')  # On 水温の警告 now: another setting is saved.
        saved = json.loads(ui.config.read_text())['warnings']
        self.assertEqual((saved['oil'], ui.warn['oil']), (value, value))
        self.obd(HAS_OIL, oil_c=96.0)
        oil = next(item for item in ui.settings_items() if item.key == 'oil')
        self.assertEqual(oil.value, f'{value} °C')

    def test_the_chosen_row_stays_chosen_as_the_warning_row_goes_and_returns(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        for key in self.rows():
            if key == 'oil':
                continue
            with self.subTest(key):
                ui.row['vehicle'] = self.rows().index(key)
                self.obd(NO_OIL)
                self.assertEqual(ui.settings_item.key, key)
                self.boxes()
                self.obd(HAS_OIL, oil_c=96.0)
                self.assertEqual(ui.settings_item.key, key)
        ui.row['vehicle'] = self.rows().index('redline_rpm')
        ui._enter(0)  # Also while another screen is open.
        self.obd(NO_OIL)
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        self.assertEqual(ui.settings_item.key, 'redline_rpm')

    def test_a_direction_held_on_the_row_that_goes_changes_nothing_else(self):
        ui = self.ui
        ui._enter(SETTINGS, ui._settings_panel('vehicle'))
        ui.row['vehicle'] = self.rows().index('oil')
        ui.stick_key, ui.stick_repeat = 'RIGHT', self.now
        self.obd(NO_OIL)
        self.assertEqual((ui.settings_item.key, ui.stick_repeat), ('coolant', math.inf))


if __name__ == '__main__':
    unittest.main()
