# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Sending one run by hand: what is chosen when the screen opens, and that nothing goes before the consent."""
from datetime import datetime, timedelta, timezone
import json
import secrets
import unittest
from unittest.mock import patch
from uuid import uuid4

from dm_sessions import CONFIRM_DELAY
from dm_web_api import Target
from dm_web_auto import MAPLESS_NOTE
from dm_web_credential import Credential
from drive_mode_ui import HISTORY, SETTINGS
from test_navigation import Buttons
from test_web_auto import HEADER, ROWS


class ChoiceTests(Buttons):
    def setUp(self):
        super().setUp()
        self.path = self.logs / 'racebox-20261224-101500-aa11bb22.csv'
        self.path.write_text(HEADER + ROWS)
        self.path.with_suffix('.closed').write_text(uuid4().hex)
        self.target = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))

        def linked(device, credential, stop, show):
            credential.save(secrets.token_urlsafe(32))
            device.supports_summary = self.summary
            return self.target

        self.summary = True
        self.enterContext(patch('dm_web.Device.link', linked))
        self.send = self.enterContext(patch('dm_web.Device.send', return_value={'id': str(uuid4()), 'duplicate': False}))

    def finish(self):
        panel = self.ui.web
        panel.worker.join(5)
        self.assertFalse(panel.worker.is_alive())
        self.ui._auto_sync()
        panel.update(0)

    def options(self):
        """The screen of what to send, opened for the run."""
        self.path.with_suffix('.web.jsonl').unlink(missing_ok=True)
        self.ui._enter(HISTORY, 1, self.path)
        self.press('A')
        self.finish()
        self.assertEqual(self.ui.web.screen, 'options', self.ui.web.message)
        return self.chosen

    @property
    def chosen(self):
        panel = self.ui.web
        return panel.summary, panel.position, panel.utc

    def through(self):
        """On to the consent, and yes."""
        panel = self.ui.web
        self.press('A')
        self.finish()
        while panel.screen in ('summary', 'review'):
            self.press('A')
        self.assertEqual(panel.screen, 'confirm', panel.message)
        self.assertFalse(self.send.called)
        drawn = self.drawn()
        panel.confirm_at = -CONFIRM_DELAY
        self.press('A')
        self.finish()
        self.assertEqual(panel.screen, 'done', panel.message)
        self.send.reset_mock()
        return drawn

    def test_with_automatic_sending_on_it_begins_as_that_sends(self):
        for choice, chosen in (('summary', (True, False, False)), ('detail', (False, False, False)),
                               ('position', (False, True, False)), ('full', (False, True, True))):
            with self.subTest(choice):
                self.ui.auto.choice = choice
                self.assertEqual(self.options(), chosen)
                self.assertEqual(MAPLESS_NOTE in self.drawn(), not chosen[1])

    def test_with_it_off_it_begins_as_he_sent_the_last_time_by_hand_over_a_restart(self):
        self.assertEqual(self.options(), (True, False, False))  # The very first time.
        self.assertIn(MAPLESS_NOTE, self.drawn())
        self.press('RIGHT')
        self.assertEqual(self.chosen, (False, False, False))
        self.assertIn(MAPLESS_NOTE, self.drawn())
        self.press('X', 'Y')
        self.assertNotIn(MAPLESS_NOTE, self.drawn())
        self.press('B')  # Not sent: not his choice yet.
        self.assertEqual(self.options(), (True, False, False))
        self.press('RIGHT', 'X')
        drawn = self.through()
        self.assertEqual((drawn.count('許可'), drawn.count('除外')), (1, 1))  # The consent says what goes out.
        self.assertEqual(self.options(), (False, True, False))
        self.assertEqual(json.loads(self.ui.config.read_text())['web_manual'], {'summary': False, 'position': True, 'utc': False})
        self.ui = self.open()
        self.ui.history.folder = self.ui.hub.log.folder = self.logs
        self.assertEqual(self.options(), (False, True, False))
        self.press('LEFT')
        self.assertEqual(self.chosen, (True, False, False))
        self.press('RIGHT')  # And back: not without the map.
        self.assertEqual(self.chosen, (False, True, False))
        self.press('LEFT')
        self.through()
        self.assertEqual(self.options(), (True, False, False))

    def test_a_web_without_summaries_and_settings_that_make_no_sense(self):
        self.summary = False
        self.assertEqual(self.options(), (False, False, False))
        self.ui.auto.choice = 'summary'
        self.assertEqual(self.options(), (False, False, False))
        for nonsense in ('full', {'summary': False, 'position': 1, 'utc': True}, {'summary': True, 'position': True, 'utc': True},
                         {'position': True}):
            self.ui.config.write_text(json.dumps({'web_manual': nonsense}))
            self.assertIsNone(self.open().web.manual)

    def test_erasing_the_link_forgets_how_he_last_sent(self):
        self.options()
        self.press('RIGHT', 'X', 'Y')
        self.through()
        self.assertIn('web_manual', json.loads(self.ui.config.read_text()))
        self.ui._enter(SETTINGS, self.ui._settings_panel('web'))
        panel = self.ui.web
        self.press('X')
        self.assertEqual(panel.screen, 'reset')
        panel.confirm_at = -CONFIRM_DELAY
        self.press('Y')
        self.finish()
        self.assertFalse(panel.linked)
        self.assertNotIn('web_manual', json.loads(self.ui.config.read_text()))
        for ui in (self.ui, self.open()):
            self.ui = ui
            ui.history.folder = ui.hub.log.folder = self.logs
            self.assertEqual(self.options(), (True, False, False))  # Linked anew.
            self.press('RIGHT')
            self.assertEqual(self.chosen, (False, False, False))
            ui.web.close()

    def test_another_account_begins_anew_and_the_same_one_does_not(self):
        self.options()
        self.press('RIGHT', 'X', 'Y')
        self.through()
        for handle, chosen in (('Driver', (False, True, True)), ('Somebody-else', (True, False, False))):
            with self.subTest(handle):
                self.ui._enter(0)
                Credential(self.root).delete()  # The Web ended the link: nothing was erased here.
                self.target = Target(handle, str(uuid4()), self.target.expires)
                self.assertEqual(self.options(), chosen)
        self.press('RIGHT')
        self.assertEqual(self.chosen, (False, False, False))
        self.assertNotIn('web_manual', json.loads(self.ui.config.read_text()))

    def test_the_minute_for_circuit_runs_is_his_choice_where_he_agreed_to_ten(self):
        self.ui.config.write_text(json.dumps({'web_auto': 'full'}))  # As an older version leaves it.
        ui = self.ui = self.open()
        self.assertEqual((ui.auto.choice, ui.auto.quick), ('full', False))
        ui._enter(SETTINGS, ui._settings_panel('web'))
        ui.web.linked = True
        ui.web.select('auto')
        self.press('A')
        ui.web.linked = True
        ten = 'サーキットの走行も終了 10 分後に送信。Y で 1 分後にできます'
        one = 'サーキットの走行は、停車中なら終了 1 分後に送信。Y で 10 分後に戻せます'
        self.assertIn(ten, self.drawn())
        self.press('Y')
        ui._auto_sync()
        self.assertTrue(ui.auto.quick)
        self.assertIn(one, self.drawn())
        kept = ui.config.read_text()
        self.press('Y')
        ui._auto_sync()
        self.assertIn(ten, self.drawn())
        self.assertNotIn('web_auto_circuit', json.loads(ui.config.read_text()))
        ui.auto.disable()
        self.press('Y')  # Nothing is sent by itself: nothing to choose.
        self.assertFalse(ui.auto.quick)
        self.assertFalse(any('サーキットの走行' in text for text in self.drawn()))
        for text, quick in ((kept, True), (json.dumps({'web_auto_circuit': True}), False)):  # The other is off.
            ui.config.write_text(text)
            self.assertEqual(self.open().auto.quick, quick)

    def test_a_stretch_of_gps_is_not_remembered_and_begins_with_nothing(self):
        self.ui.auto.choice = 'full'
        self.options()
        self.press('R1')
        self.finish()
        self.assertEqual((self.ui.web.screen, self.chosen), ('excerpt', (False, False, False)))
        self.press('X')
        self.press('A')
        self.finish()
        self.through_confirm()
        self.assertIsNone(self.ui.web.manual)

    def through_confirm(self):
        panel = self.ui.web
        while panel.screen == 'review':
            self.press('A')
        self.assertEqual(panel.screen, 'confirm', panel.message)
        panel.confirm_at = -CONFIRM_DELAY
        self.press('A')
        self.finish()
        self.assertEqual(panel.screen, 'done', panel.message)


if __name__ == '__main__':
    unittest.main()
