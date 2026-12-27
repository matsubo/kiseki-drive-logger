# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import uuid4

import pygame as pg

from dm_display import Display
from dm_ghost import Ghost
from test_ghost import EPOCH, grant
from test_display import AVOIDED
from layout import Texts, japanese
from dm_sessions import CONFIRM_DELAY, SessionBrowser, mark_sent
from dm_web import MIGRATED, UNLINKED, WebPanel
from dm_web_credential import Credential
from dm_web_lockcode import CODE_KEYS, LockCode
from dm_web_api import Exists, Target, WebError
from dm_web_recording import Review


setUpModule = japanese
FIXTURES = Path(__file__).parent / 'fixtures'
# The generated code of the 0.5.0 fixtures (indexes into U D L R A X Y R1).
LEGACY_KEYS = tuple(CODE_KEYS[i % 8] for i in range(20))
CODE = ('UP', 'DOWN', 'LEFT', 'RIGHT', 'A', 'X', 'Y', 'R1', 'L2', 'R2')


def screen(test):
    """The real 640 x 480 renderer (SDL dummy driver), released when the test ends."""
    with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
        pg.display.init()
        pg.font.init()
        display = Display(pg.display.set_mode((640, 480)))
    test.addCleanup(pg.quit)
    test.addCleanup(delattr, display, 'f')  # Fonts go while SDL_ttf can still close their files.
    return display


def drawn(panel):
    return [string for string, _ in drawn_boxes(panel)]


def drawn_boxes(panel):
    """Every text the panel draws now, with its box, on the real renderer (an off-screen 640 x 480)."""
    pg.font.init()
    display = Display(pg.Surface((640, 480)))
    texts = []
    text = display.text

    def record(x, y, string, *args, **kwargs):
        box = text(x, y, string, *args, **kwargs)
        texts.append((str(string), box))
        return box

    with patch.object(display, 'text', record):
        panel.draw(display)
    return texts

def code(*buttons):
    return bytes(CODE_KEYS.index(button) for button in buttons)


class PanelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.panel = WebPanel(self.root)
        self.addCleanup(self.panel.close)
        self.panel.open()
        self.panel.update(None)
        self.link = self.enterContext(patch('dm_web.Device.link', side_effect=self.linked))
        self.target = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        self.send = self.enterContext(patch('dm_web.Device.send'))

    def linked(self, credential, stop, show):
        if not credential.token:
            credential.save(secrets.token_urlsafe(32))  # As the real Device does after approval.
        return self.link.return_value if isinstance(self.link.return_value, Target) else self.target

    def finish(self, speed=None):
        self.panel.worker.join(3)
        self.assertFalse(self.panel.worker.is_alive())
        self.panel.update(speed)

    def agree(self):
        """A on a consent screen shown for CONFIRM_DELAY (an A before is dropped)."""
        self.panel.confirm_at = monotonic() - CONFIRM_DELAY
        self.panel.act('A')

    def ready(self):
        """No code needed: the first A on the list links straight away."""
        self.assertEqual(self.panel.screen, 'root')
        self.assertFalse(self.link.called)

    def test_motion_and_sensor_loss_keep_code_until_focus_loss(self):
        self.assertFalse(self.panel.act('B'))
        self.assertFalse(self.panel.act('R1'))
        self.panel.update(2)
        self.ready()
        shown = Event()

        def pending(vault, stop, show):
            show('TEST-WEB2', monotonic() + 300)  # As the Device: five minutes.
            shown.set()
            stop.wait(2)
            raise InterruptedError

        self.link.side_effect = pending
        self.panel.act('A')
        self.assertTrue(shown.wait(2))
        self.panel.update(0)
        self.assertEqual(self.panel.screen, 'code')
        for speed in (30, None, 0, 2):
            self.panel.update(speed)
            self.assertEqual(self.panel.screen, 'code')
            self.assertFalse(self.panel.stop.is_set())
        self.panel.close()
        self.finish()
        self.assertEqual(self.panel.screen, 'root')
        self.assertIsNone(self.panel.credential)
        self.assertIsNone(self.panel.code)

    def test_no_code_needed_to_link_and_the_link_stays_without_any_timer(self):
        p = self.panel
        self.assertEqual(p.items, ('link', 'auto', 'sync', 'code'))
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.linked), ('linked', True))
        self.assertTrue((self.root / 'web.grant').exists())
        p.close()
        with patch('dm_web.monotonic', return_value=10**9):  # Hours later: nothing locks.
            p.update(None)
            p.open()
        self.assertTrue(p.linked and p.saved)
        self.assertFalse(p.act('Y'))  # Y closes settings like every other group.
        with patch('dm_web.monotonic', side_effect=[100, 101]):
            p.act('X')
            p.act('B')  # Cancels the erase confirmation after the guard.
        self.assertEqual(p.screen, 'root')
        self.assertTrue((self.root / 'web.grant').exists())

    def test_sync_now_row_triggers_auto_send_only_while_it_is_on(self):
        p = self.panel
        self.assertEqual(p.items, ('link', 'auto', 'sync', 'code'))
        p.select('sync')
        p.act('A')
        self.assertEqual(p.message, '自動送信をオンにすると同期できます')
        self.assertFalse(p.auto.rushing)
        p.auto.choice = 'position'
        p.act('A')
        self.assertEqual((p.screen, p.worker), ('root', None))  # No confirmation: it only runs auto-send now.
        self.assertTrue(p.auto.rushing)
        self.assertEqual(p.auto.status, ('同期を開始します', False))
        p.act('A')
        self.assertTrue(p.auto.rushing)
        self.assertEqual(p.auto.choice, 'position')
        self.assertFalse(self.send.called)

    def type(self, keys, submit=True):
        for key in keys:
            self.panel.act(key)
        if submit:
            self.panel.act('SELECT')

    def set_code(self, keys=CODE):
        p = self.panel
        p.select('code')
        p.act('A')
        self.assertEqual((p.screen, p.mode), ('entry', 'new'))
        self.type(keys)
        self.type(keys)
        self.finish()

    def test_a_0_5_0_link_migrates_with_its_old_code_and_b_postpones(self):
        for name in ('web.grant', 'web.autosend'):
            shutil.copyfile(FIXTURES / f'{name}-0.5.0', self.root / name)
            os.chmod(self.root / name, 0o600)
        before = {path.name: path.read_bytes() for path in self.root.iterdir()}
        p = WebPanel(self.root)
        self.panel = p
        self.addCleanup(p.close)
        p.auto.choice = 'position'
        p.open()
        self.assertEqual((p.screen, p.mode, p.message), ('entry', 'migrate', '0.5.0 の連携を引き継ぐため、前のロックコードを 1 回だけ入力してください'))
        p.act('B')  # Later: nothing changes, auto-send keeps its 0.5.0 key.
        self.assertEqual((p.screen, p.message), ('root', 'Web 連携の移行はあとでもできます。自動送信はそのまま続きます'))
        self.assertEqual({path.name: path.read_bytes() for path in self.root.iterdir()}, before)
        p.act('A')  # Linking asks for the migration again.
        self.assertEqual(p.mode, 'migrate')
        self.type(LEGACY_KEYS[::-1], submit=False)  # 20 inputs enter by themselves.
        self.finish()
        self.assertEqual((p.screen, p.mode, p.message), ('entry', 'migrate', 'ロックコードが違います'))
        self.assertEqual({path.name: path.read_bytes() for path in self.root.iterdir()}, before)
        self.type(LEGACY_KEYS, submit=False)
        self.finish()
        self.assertEqual((p.screen, p.message), ('root', MIGRATED))
        self.assertTrue(p.linked and not p.legacy and not p.coded)
        # The list says the lock stays off until chosen, on one line inside the screen.
        (box,) = [box for text, box in drawn_boxes(p) if text == MIGRATED]
        self.assertIn('ロックコードは未設定', MIGRATED)
        self.assertTrue(box.left >= 24 and box.right <= 616, box)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ['web.grant'])
        self.assertEqual((p.auto.choice, p.auto.changed), ('position', False))
        self.assertEqual(p.items, ('link', 'auto', 'sync', 'code'))  # No lock code, no nagging.

    def test_lock_code_is_optional_and_set_twice_with_l2_r2(self):
        p = self.panel
        p.act('A')  # Linking with no code set asks for none.
        self.finish()
        self.assertEqual(p.screen, 'linked')
        p.act('A')
        p.select('code')
        p.act('A')
        self.assertEqual((p.screen, p.mode), ('entry', 'new'))
        self.type(('L2', 'R2', 'L2', 'R2', 'L2'))  # 5: too short.
        self.assertEqual((p.mode, len(p.input), p.message), ('new', 5, '6 個以上入力してください'))
        p.act('L1')
        self.assertEqual(len(p.input), 4)
        self.type(('R2', 'A', 'X'))
        self.assertEqual(p.mode, 'again')
        self.type(('L2', 'R2', 'L2', 'R2', 'A', 'A'))
        self.assertEqual((p.mode, p.input, p.message), ('new', b'', '一致しません。最初から入力してください'))
        self.assertFalse(LockCode(self.root).set)
        self.type(CODE)
        self.type(CODE)
        self.finish()
        self.assertEqual((p.screen, p.message, p.coded), ('root', 'ロックコードを設定しました', True))
        self.assertEqual(p.items, ('link', 'auto', 'sync', 'code', 'uncode'))
        self.assertTrue(LockCode(self.root).verify(code(*CODE)))

    def test_b_is_not_a_code_button_and_asks_before_dropping_entered_inputs(self):
        p = self.panel
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        p.select('code')
        p.act('A')
        p.act('B')  # Nothing entered yet: B simply cancels.
        self.assertEqual(p.screen, 'root')
        p.act('A')
        self.type(('L2', 'R2', 'A'), submit=False)
        p.act('B')  # Meant as part of the code: asks instead of cancelling.
        self.assertEqual((p.screen, len(p.input)), ('quit', 3))
        p.act('Y')  # Within 0.5 s: a habitual press is ignored.
        self.assertEqual(p.screen, 'quit')
        clock.return_value += 1
        p.act('B')  # 続ける: back to the entry with the inputs kept.
        self.assertEqual((p.screen, p.mode, len(p.input)), ('entry', 'new', 3))
        self.type(('X', 'Y', 'UP'))
        self.assertEqual((p.mode, p.input), ('again', b''))
        p.act('B')  # The first entry is progress too.
        self.assertEqual(p.screen, 'quit')
        clock.return_value += 1
        p.act('Y')
        self.assertEqual((p.screen, p.mode, p.input), ('root', '', b''))
        self.assertFalse(LockCode(self.root).set)

    def test_b_on_the_migration_prompt_asks_too_once_inputs_are_entered(self):
        for name in ('web.grant', 'web.autosend'):
            shutil.copyfile(FIXTURES / f'{name}-0.5.0', self.root / name)
        p = WebPanel(self.root)
        self.panel = p
        self.addCleanup(p.close)
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        p.open()
        self.type(LEGACY_KEYS[:5], submit=False)
        p.act('B')
        self.assertEqual(p.screen, 'quit')
        clock.return_value += 1
        p.act('B')
        self.assertEqual((p.screen, p.mode, len(p.input)), ('entry', 'migrate', 5))
        self.type(LEGACY_KEYS[5:], submit=False)  # Continues to the 20th input.
        self.finish()
        self.assertEqual((p.screen, p.message), ('root', MIGRATED))

    def legacy(self):
        for name in ('web.grant', 'web.autosend'):
            shutil.copyfile(FIXTURES / f'{name}-0.5.0', self.root / name)
            os.chmod(self.root / name, 0o600)
        p = WebPanel(self.root)
        self.panel = p
        self.addCleanup(p.close)
        p.open()
        self.assertEqual((p.screen, p.mode), ('entry', 'migrate'))
        return p

    def test_the_migration_prompt_draws_both_choices_inside_the_screen(self):
        p = self.legacy()
        texts = drawn(p)
        for line in ('0.5.0 の連携を引き継ぐため、', '前のロックコードを 1 回だけ入力してください',
                     '入力しない場合は B で戻り、X で連携をやり直せます', '（ロックは使いません）'):
            self.assertIn(line, texts)
        self.type(LEGACY_KEYS[:3], submit=False)
        p.act('L1')  # L1 still deletes one input, nothing else.
        self.assertEqual((p.screen, p.mode, len(p.input)), ('entry', 'migrate', 2))
        for message in ('', 'ロックコードが違います', '5 回違いました。30 秒待ってから入力してください'):
            with self.subTest(message=message):
                p.message = message or p.message
                boxes = [(text, box) for text, box in drawn_boxes(p) if 100 < box.centery < 437 and text]
                for i, (text, box) in enumerate(boxes):
                    self.assertTrue(box.left >= 24 and box.right <= 616, text)
                    for other, other_box in boxes[i + 1:]:
                        self.assertFalse(box.colliderect(other_box), f'{text} / {other}')

    def test_skipping_the_migration_erases_with_y_and_pairs_without_any_code(self):
        p = self.legacy()
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        p.act('B')  # 戻る, as the prompt says.
        self.assertEqual((p.screen, p.legacy, p.saved), ('root', True, True))
        p.act('X')  # The list's erase confirmation: no lock code asked, nothing typed.
        self.assertEqual(p.screen, 'reset')
        clock.return_value += 1
        p.act('Y')
        self.finish()
        self.assertEqual((p.screen, p.message), ('root', '本体の連携情報を消去しました'))
        self.assertFalse(p.legacy or p.saved or p.linked or p.coded)
        self.assertFalse((self.root / 'web.grant').exists() or (self.root / 'web.autosend').exists())
        p.select('link')
        p.act('A')  # Pairing from scratch, with no migration or lock code in the way.
        self.finish()
        self.assertEqual(p.screen, 'linked')
        self.assertTrue(self.link.called and p.linked)
        self.assertFalse(LockCode(self.root).set)

    def test_weak_codes_need_y_after_a_warning(self):
        p = self.panel
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        p.select('code')
        p.act('A')
        self.type(('L2',) * 20, submit=False)
        self.type(('L2',) * 20, submit=False)
        self.assertEqual(p.screen, 'weak')
        p.act('Y')  # A press carried over from the entry is ignored.
        self.assertEqual(p.screen, 'weak')
        clock.return_value += 1
        p.act('B')
        self.assertEqual((p.screen, p.mode), ('entry', 'new'))
        self.type(('L2',) * 20, submit=False)
        self.type(('L2',) * 20, submit=False)
        clock.return_value += 1
        p.act('Y')
        self.finish()
        self.assertTrue(LockCode(self.root).verify(code('L2') * 20))

    def test_the_code_is_asked_only_for_riskier_changes(self):
        p = self.panel
        self.set_code()
        p.act('B')
        p.select('link')
        p.act('A')  # A new pairing: may be another account or vehicle.
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.assertFalse(self.link.called)
        self.type(CODE)
        self.finish()  # The code, then the link it was asked for.
        self.finish()
        self.assertEqual(p.screen, 'linked')
        p.act('A')
        p.act('A')  # Confirming the existing link is not a change.
        self.finish()
        self.assertEqual(p.screen, 'linked')
        p.act('A')
        check = self.enterContext(patch('dm_web.Device.check_automatic'))
        p.device.supports_auto = True
        self.link.side_effect = lambda credential, stop, show: self.target
        p.select('auto')
        p.act('A')
        p.act('A')  # 詳細＋位置: off -> on.
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.type(('A',) * 6)
        self.finish()
        self.assertEqual((p.screen, p.message), ('entry', 'ロックコードが違います'))
        self.assertFalse(check.called)
        self.type(CODE)
        self.finish()
        self.finish()
        self.assertEqual(p.screen, 'auto_confirm')
        self.agree()
        self.finish()
        self.assertEqual(p.auto.choice, 'position')
        p.act('A')
        p.select('auto')
        p.act('A')
        p.act('UP')
        p.act('A')  # 詳細 (less data): no code.
        self.finish()
        self.assertEqual(p.screen, 'auto_confirm')
        self.agree()
        self.finish()
        p.act('A')
        p.select('auto')
        p.act('A')
        p.act('UP')
        p.act('UP')
        p.act('A')  # オフ: never asks.
        self.finish()
        self.assertEqual((p.screen, p.message, p.auto.on), ('root', '自動送信をオフにしました', False))
        p.act('X')  # Erasing the link: a lost handheld could no longer be reached.
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.type(CODE)
        self.finish()
        self.assertEqual(p.screen, 'reset')
        p.confirm_at -= 1
        p.act('Y')
        self.finish()
        self.assertFalse(p.saved)

    def test_change_and_remove_need_the_current_code_and_five_misses_wait(self):
        p = self.panel
        self.set_code()
        p.act('A')  # 変更
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.type(CODE)
        self.finish()
        self.assertEqual((p.screen, p.mode), ('entry', 'new'))
        new = ('R2', 'R2', 'L2', 'X', 'Y', 'A', 'UP', 'DOWN', 'R1', 'LEFT')
        self.type(new)
        self.type(new)
        self.finish()
        self.assertEqual(p.message, 'ロックコードを変更しました')
        self.assertFalse(LockCode(self.root).verify(code(*CODE)))
        clock = self.enterContext(patch('dm_web.monotonic', return_value=1000))
        p.select('uncode')
        p.act('A')
        for _ in range(5):
            self.type(CODE)
            self.finish()
        self.assertEqual(p.message, '5 回違いました。30 秒待ってから入力してください')
        self.type(new)
        self.assertTrue(p.message.endswith('秒待ってから入力してください'))
        self.assertFalse(p.worker.is_alive() and p.screen == 'working')
        clock.return_value += 30
        self.type(new)
        self.finish()
        self.finish()
        self.assertEqual((p.message, p.coded), ('ロックコードを外しました', False))
        self.assertFalse(LockCode(self.root).set)

    def test_auto_send_needs_a_link_and_explicit_consent_but_off_never_does(self):
        p = self.panel
        p.select('auto')
        p.act('A')
        self.assertEqual((p.screen, p.auto_cursor), ('auto', 3))  # 詳細＋位置 for the Web map
        p.act('A')
        self.assertEqual(p.message, '先に「連携先の確認」で Web と連携してください')
        self.assertFalse(p.worker and p.worker.is_alive())
        p.act('B')
        p.select('link')
        p.act('A')
        self.finish()
        p.act('A')
        logs = self.root / 'logs'
        logs.mkdir()
        for stamp in ('20000101-000000', '20000102-000000'):
            recording = logs / f'racebox-{stamp}-abcd1234.csv'
            recording.write_text('x')
            recording.with_suffix('.closed').write_text(uuid4().hex)
        p.auto.cards = lambda: [(logs, None)]  # Counted across the mounted cards.
        check = self.enterContext(patch('dm_web.Device.check_automatic'))
        p.select('auto')
        p.act('A')
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', 'この Web は自動送信に未対応です'))  # No sync_modes.
        self.assertFalse(check.called)
        p.act('A')  # Back to the list, still on 自動送信.
        p.act('A')

        def modern(credential, stop, show):
            p.device.supports_auto = True
            return self.target

        self.link.side_effect = modern
        check.side_effect = WebError('Web で自動送信が停止されています', 'auto_disabled')
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', 'Web で自動送信が停止されています'))
        self.assertFalse(p.auto.on)
        p.act('A')
        p.act('A')
        check.side_effect = None
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.auto_choice, p.target, p.auto_count),
                         ('auto_confirm', 'position', self.target, 2))
        self.assertEqual(check.call_args.args[1], self.target)
        p.act('A')  # Right as the screen came up: a habitual double press, dropped.
        p.act('Y')
        p.act('X')  # Neither agrees.
        self.assertEqual((p.screen, p.auto.on), ('auto_confirm', False))
        self.agree()
        self.finish()
        self.assertEqual(p.screen, 'auto_done')
        self.assertEqual((p.auto.choice, p.auto.changed), ('position', True))
        self.assertFalse((self.root / 'web.autosend').exists())  # One credential: no send-only copy.
        self.assertFalse(self.send.called)
        p.act('A')
        p.select('auto')
        p.act('A')
        self.assertEqual(p.auto_cursor, 3)
        for _ in range(3):
            p.act('UP')
        p.act('A')
        self.finish()
        self.assertEqual(p.message, '自動送信をオフにしました')
        self.assertFalse(p.auto.on)
        self.assertTrue((self.root / 'web.grant').exists())  # Turning auto-send off keeps the link.

    def linked_with_code(self):
        """Linked, then a lock code set: a new pairing needs the code from here on."""
        p = self.panel
        p.act('A')
        self.finish()
        p.act('A')
        self.set_code()
        self.link.reset_mock()

    def slow(self, name):
        """Hold the local worker inside `name` (after it acted) until the returned event is set."""
        gate, original = Event(), getattr(Credential, name)

        def held(credential, *args):
            result = original(credential, *args)
            gate.wait(3)
            return result

        self.enterContext(patch.object(Credential, name, held))
        return gate

    def test_b_never_hides_an_erase_and_a_new_pairing_still_needs_the_code(self):
        # Review H1 a: X, then Y and B together. The erase is on disk; the panel must say so.
        p = self.panel
        self.linked_with_code()
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        gate = self.slow('delete')
        p.act('X')
        self.type(CODE)
        self.finish()
        clock.return_value += 1
        p.act('Y')
        p.act('B')  # Local work that already took effect: B waits for its result.
        self.assertEqual((p.screen, p.message), ('working', 'reset'))
        gate.set()
        self.finish()
        self.assertEqual((p.screen, p.message, p.linked, p.saved), ('root', '本体の連携情報を消去しました', False, False))
        p.select('link')
        p.act('A')
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.assertFalse(self.link.called)

    def test_leaving_during_local_work_reopens_with_what_is_on_disk(self):
        p = self.panel
        self.linked_with_code()
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        gate = self.slow('delete')
        p.act('X')
        self.type(CODE)
        self.finish()
        clock.return_value += 1
        p.act('Y')
        p.close()  # Settings closed while erasing: the result is dropped, the erase is not.
        gate.set()
        p.worker.join(3)
        p.open()
        self.assertFalse(p.linked or p.saved)
        p.select('link')
        p.act('A')
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.assertFalse(self.link.called)

    def test_a_link_revoked_on_the_web_needs_the_code_to_pair_again(self):
        # Review H1 b: the first 連携先の確認 gets a 401 and drops the bearer.
        p = self.panel
        self.linked_with_code()
        p.auto.choice = 'position'

        def revoked(credential, stop, show):
            credential.save(None)  # As Device does on a 401.
            raise WebError('連携が無効です。Web で解除後に再連携', 'auth')

        self.link.side_effect = revoked
        p.select('link')
        p.act('A')  # Linked: confirming it needs no code.
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', '連携が無効です。Web で解除後に再連携'))
        self.assertEqual((p.auto.choice, p.auto.changed), ('off', True))  # The consent went with the bearer.
        p.act('A')
        self.link.reset_mock()
        p.act('A')  # Now a new pairing, in the same panel session.
        self.assertEqual((p.screen, p.mode), ('entry', 'check'))
        self.assertFalse(self.link.called)

    def test_ghost_and_auto_send_only_confirm_a_link_and_never_pair(self):
        # Review H1 c: the bearer disappears while the panel is open (a 401 on the auto-send worker).
        p = self.panel
        p.ghost = Ghost(clock=lambda: EPOCH)
        p.act('A')
        self.finish()
        p.act('A')
        p.auto.choice = 'detail'
        credential = Credential(self.root)
        credential.load()
        credential.save(None)
        self.link.reset_mock()
        p.select('ghost')
        p.act('A')
        self.assertEqual((p.screen, p.message), ('root', UNLINKED))
        p.select('auto')
        p.act('A')
        p.act('UP')  # 詳細 -> 要約のみ: less data, never a code.
        p.act('A')
        self.assertEqual((p.screen, p.message), ('auto', UNLINKED))
        self.assertFalse(self.link.called)
        p.act('B')
        # The worker itself: a press that raced the drop only confirms, never issues a 連携コード.
        p._link(lambda credential, target, stop: ('ghost', None))
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', UNLINKED))
        self.assertFalse(self.link.called)
        self.assertTrue(Credential(self.root).load())
        self.assertIsNone(Credential(self.root).token)

    def test_b_during_migration_or_a_code_change_never_hides_it(self):
        # Review M3 and L1: the scrypt work is local and takes seconds; B waits for it.
        for name in ('web.grant', 'web.autosend'):
            shutil.copyfile(FIXTURES / f'{name}-0.5.0', self.root / name)
            os.chmod(self.root / name, 0o600)
        p = WebPanel(self.root)
        self.panel = p
        self.addCleanup(p.close)
        p.open()
        gate = self.slow('store')
        self.type(LEGACY_KEYS, submit=False)
        p.act('B')
        self.assertEqual((p.screen, p.message), ('working', 'migrate'))
        gate.set()
        self.finish()
        self.assertEqual((p.screen, p.message, p.legacy, p.linked), ('root', MIGRATED, False, True))
        p.select('code')
        p.act('A')
        self.type(CODE)
        self.type(CODE)
        p.act('B')
        self.assertEqual((p.screen, p.message), ('working', 'lockcode'))
        self.finish()
        self.assertEqual((p.message, p.coded), ('ロックコードを設定しました', True))

    def test_reopening_after_a_cancelled_migration_reads_the_files_again(self):
        for name in ('web.grant', 'web.autosend'):
            shutil.copyfile(FIXTURES / f'{name}-0.5.0', self.root / name)
            os.chmod(self.root / name, 0o600)
        p = WebPanel(self.root)
        self.panel = p
        self.addCleanup(p.close)
        p.open()
        gate = self.slow('store')
        self.type(LEGACY_KEYS, submit=False)
        p.close()  # Left during 「連携情報を移行中」.
        gate.set()
        p.worker.join(3)
        p.open()
        self.assertEqual((p.screen, p.legacy, p.linked), ('root', False, True))  # No second migration prompt.

    def test_wrong_codes_count_even_if_b_is_pressed_while_checking(self):
        p = self.panel
        self.set_code()
        p.select('uncode')
        for _ in range(5):
            p.act('A') if p.screen == 'root' else None
            self.type(('A',) * 6)
            p.act('B')
            self.finish()
        self.assertEqual(p.message, '5 回違いました。30 秒待ってから入力してください')

    def test_a_new_pairing_or_another_account_turns_auto_send_off(self):
        # Review M1: standing consent is bound to the account, vehicle and format it was given for.
        p = self.panel
        p.auto.choice = 'position'  # On from before; its bearer was dropped (a 401 seen elsewhere).
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.auto.choice, p.auto.changed), ('linked', 'off', True))
        p.act('A')
        p.auto.enable('position')  # What the confirmation screen does.
        p.act('A')  # 連携先の確認: the same account and vehicle.
        self.finish()
        self.assertEqual((p.screen, p.auto.choice), ('linked', 'position'))
        p.act('A')
        renewed = Target(self.target.handle, self.target.vehicle, self.target.expires + timedelta(days=30))
        self.link.return_value = renewed  # Only the expiry moved.
        p.act('A')
        self.finish()
        self.assertEqual(p.auto.choice, 'position')
        p.act('A')
        self.link.return_value = Target(self.target.handle, str(uuid4()), self.target.expires)  # Another vehicle.
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.auto.choice), ('linked', 'off'))
        self.assertEqual(Credential(self.root).load() and Credential(self.root).target, None)

    def test_migration_keeps_auto_send_only_with_its_0_5_0_consent(self):
        for files, choice, kept in ((('web.grant', 'web.autosend'), 'position', True),
                                    (('web.grant',), 'position', False),  # 「自動送信の再設定が必要です」 in 0.5.0
                                    (('web.grant', 'web.autosend'), 'full', False)):  # Another format.
            with self.subTest(files=files, choice=choice):
                folder = tempfile.TemporaryDirectory()
                self.addCleanup(folder.cleanup)
                root = Path(folder.name)
                for name in files:
                    shutil.copyfile(FIXTURES / f'{name}-0.5.0', root / name)
                    os.chmod(root / name, 0o600)
                p = WebPanel(root)
                self.addCleanup(p.close)
                p.auto.choice = choice
                p.open()
                for key in LEGACY_KEYS:
                    p.act(key)
                p.worker.join(5)
                p.update(None)
                self.assertEqual(p.message, MIGRATED)
                self.assertEqual(p.auto.choice, choice if kept else 'off')

    def test_removing_the_code_returns_to_a_list_that_still_draws(self):
        p, display = self.panel, screen(self)
        self.set_code()
        p.select('uncode')
        p.act('A')
        self.type(CODE)
        self.finish()
        self.finish()
        self.assertEqual((p.message, p.coded, p.items[-1]), ('ロックコードを外しました', False, 'code'))
        self.assertEqual(p.cursor, len(p.items) - 1)  # Was on the row that is gone.
        p.draw(display)

    def test_excluding_a_run_draws_while_it_writes_the_mark(self):
        display = screen(self)
        run = self.root / 'racebox-20000101-000000-abcd1234.csv'
        run.write_text('x')
        run.with_suffix('.closed').write_text(uuid4().hex)
        p = self.panel
        p.open(run, recordings_dir=self.root)
        p.select('exclude')
        p.act('A')
        p.draw(display)
        p.act('A')
        self.assertEqual((p.screen, p.message), ('working', 'exclude'))
        p.draw(display)
        self.finish()
        p.draw(display)
        self.assertTrue(run.with_suffix('.noauto').exists())

    def test_receiving_ghost_is_manual_ram_only_and_never_arms(self):
        p = self.panel
        p.ghost = Ghost(clock=lambda: EPOCH)
        fetch = self.enterContext(patch('dm_web.Device.fetch_ghost', return_value=grant()))
        self.ready()
        self.link.return_value = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        p.act('A')
        self.finish()
        p.act('X')
        self.assertFalse(fetch.called)  # Legacy server: no action available.
        self.assertFalse(p.ghost.loaded)
        p.device.supports_ghost = True
        before = {path.name: path.read_bytes() for path in self.root.iterdir()}
        p.update(80)
        p.act('X')
        self.finish(60)
        self.assertEqual(p.screen, 'ghost')
        self.assertEqual(p.ghost.name, 'Test track')
        self.assertFalse(p.ghost.active)
        self.assertEqual({path.name: path.read_bytes() for path in self.root.iterdir()}, before)
        p.close()
        self.assertTrue(p.ghost.loaded)
        p.device.ghost_invalidated.set()
        p.update(2)
        self.assertFalse(p.ghost.loaded)

    def test_empty_invalid_or_cancelled_ghost_drops_previous_slot(self):
        p = self.panel
        p.ghost = Ghost(clock=lambda: EPOCH)
        p.device.supports_ghost = True
        fetch = self.enterContext(patch('dm_web.Device.fetch_ghost'))
        self.ready()
        self.link.return_value = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        for payload, state in ((None, 'ghost_empty'), (grant(extra=True), 'error'), (grant(), 'root')):
            if p.screen != 'root':
                p.act('A')
            p.select('link')
            p.act('A')
            self.finish()
            p.ghost.stage(grant())
            fetch.return_value = payload
            p.act('X')
            if payload is None:
                p.ghost.stage(grant())  # A null receipt also invalidates a slot present on delivery.
            if state == 'root':
                p.act('B')
            self.finish()
            self.assertEqual(p.screen, state)
            self.assertFalse(p.ghost.loaded)

    def test_confirmed_local_reset_also_forgets_ghost(self):
        p = self.panel
        p.act('A')
        self.finish()
        p.ghost = Ghost(clock=lambda: EPOCH)
        p.ghost.stage(grant())
        p.act('B')
        with patch('dm_web.monotonic', side_effect=[100, 101]):
            p.act('X')
            self.assertTrue(p.ghost.loaded)
            p.act('Y')
        self.finish()
        self.assertFalse(p.ghost.loaded)
        self.assertFalse((self.root / 'web.grant').exists())
        self.assertFalse(p.linked or p.saved)

    def test_supported_default_excludes_detail_until_deliberate_switch(self):
        path = self.root / 'racebox-20000101-000000-abcd1234.csv'
        path.write_text('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,'
                        'heading_deg,hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n')
        path.with_suffix('.obd.csv').write_text(
            'received_utc,rpm,speed_kmh,coolant_c,oil_c,baro_kpa,map_kpa,intake_c,throttle_pct,voltage_v\n'
            '2000-01-02T00:00:00.100000Z,,,90,,,,,,\n')
        path.with_suffix('.closed').write_text(uuid4().hex)
        self.panel.open(path, recordings_dir=self.root)
        self.ready()
        self.panel.device.supports_summary = True
        self.link.return_value = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        self.panel.act('A')
        self.finish()
        self.assertTrue(self.panel.summary)
        self.panel.act('RIGHT')
        self.assertFalse(self.panel.summary)
        self.panel.act('X')
        self.panel.act('Y')
        self.panel.act('LEFT')
        self.assertFalse(self.panel.position or self.panel.utc)
        self.panel.act('A')
        self.finish()
        self.assertEqual(self.panel.screen, 'summary')
        self.assertEqual(self.panel.review.summary['coolant_max_c'], 90)
        self.panel.act('X')
        self.panel.act('A')
        self.assertEqual(self.panel.screen, 'confirm')
        self.assertFalse(self.send.called)
        self.send.return_value = {'id': str(uuid4()), 'duplicate': False}
        self.agree()
        self.finish()
        self.assertEqual(self.panel.screen, 'done')
        self.assertIn(b'kiseki.drive-summary/1', self.send.call_args.args[2])
        self.assertNotIn(b'samples', self.send.call_args.args[2])
        browser = SessionBrowser(self.root)
        browser.open(None)
        self.assertEqual(browser.selected.upload, 'summary')

    def test_excerpt_requires_fresh_position_permission_and_cancel_sends_nothing(self):
        path = self.root / 'racebox-20000101-000000-abcd1234.csv'
        path.write_text('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,'
                        'heading_deg,hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n'
                        '2000-01-02T00:00:00.100000Z,30,3D,9,0,0,0,1,0,1,1,0,0,1,0,0,0,\n'
                        '2000-01-02T00:00:00.140000Z,70,3D,9,0,0,0,1,0,1,1,0,0,1,0,0,0,\n')
        path.with_suffix('.closed').write_text(uuid4().hex)
        self.panel.open(path, recordings_dir=self.root)
        self.ready()
        self.link.return_value = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        self.panel.act('A')
        self.finish()
        self.panel.act('X')
        self.panel.act('Y')
        self.panel.act('R1')
        self.finish()
        self.panel.act('A')
        self.assertEqual(self.panel.screen, 'excerpt')
        self.assertFalse(self.panel.position or self.panel.utc)
        self.panel.act('X')
        self.panel.act('A')
        self.finish()
        self.assertEqual(self.panel.screen, 'review')
        self.assertNotIn(b'speed_kmh', self.panel.review.body)
        self.panel.act('A')
        self.assertEqual(self.panel.screen, 'confirm')
        self.panel.act('B')
        self.assertIsNone(self.panel.review)
        self.assertFalse(self.send.called)

    def test_excerpt_receipt_never_claims_the_entire_recording_was_sent(self):
        path = self.root / 'racebox-20000101-000000-abcd1234.csv'
        path.write_text('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,'
                        'heading_deg,hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n'
                        '2000-01-02T00:00:00.100000Z,30,3D,9,1,2,0,1,0,1,1,0,0,1,0,0,0,\n'
                        '2000-01-02T00:00:10.100000Z,10030,3D,9,1,2,0,1,0,1,1,0,0,1,0,0,0,\n'
                        '2000-01-02T00:00:10.140000Z,10070,3D,9,1,2,0,1,0,1,1,0,0,1,0,0,0,\n')
        path.with_suffix('.closed').write_text(uuid4().hex)
        p = self.panel
        p.open(path, recordings_dir=self.root)
        self.ready()
        self.link.return_value = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        p.act('A')
        self.finish()
        p.act('R1')
        self.finish()
        p.act('UP')
        p.act('X')
        p.act('A')
        self.finish()
        p.act('A')
        self.send.return_value = {'id': str(uuid4()), 'duplicate': False}
        self.agree()
        self.finish()
        self.assertEqual(p.screen, 'done')
        self.assertEqual(p.excerpt_window, '10.000 - 10.040 秒  /  2 点')
        receipt = json.loads(path.with_suffix('.web.jsonl').read_text())
        self.assertEqual(receipt.keys(), {'kind', 'id', 'duplicate', 'sent_utc'})
        browser = SessionBrowser(self.root)
        browser.open(None)
        self.assertEqual(browser.selected.upload, 'excerpt')

    def test_only_final_send_posts_one_reviewed_session(self):
        path = self.root / 'racebox-20000101-000000-abcd1234.csv'
        path.write_text('received_utc,itow_ms,fix,satellites,lat_deg,lon_deg,alt_msl_m,speed_kmh,'
                        'heading_deg,hacc_m,pdop,ax_g,ay_g,az_g,roll_dps,pitch_dps,yaw_dps,gps_utc\n'
                        '2000-01-02T00:00:00.100000Z,30,NO FIX,0,,,,,,,1,0,0,1,0,0,0,\n')
        path.with_suffix('.closed').write_text(uuid4().hex)
        self.panel.open(path, recordings_dir=self.root)
        self.ready()
        self.link.return_value = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        self.panel.act('A')
        self.finish()
        self.assertEqual(self.panel.screen, 'options')
        self.panel.act('LEFT')
        self.assertFalse(self.panel.summary)
        self.panel.act('A')
        self.finish()
        self.assertEqual(self.panel.screen, 'review')
        for _ in range(5):
            if self.panel.screen == 'confirm':
                break
            self.panel.act('A')
        self.panel.act('A')
        self.assertEqual(self.panel.screen, 'confirm')
        self.assertFalse(self.send.called)
        self.send.return_value = {'id': str(uuid4()), 'duplicate': False}
        self.panel.update(20)
        self.panel.act('A')  # The last review page's A pressed twice: dropped, nothing sent.
        self.assertEqual((self.panel.screen, self.send.called), ('confirm', False))
        self.agree()
        self.panel.act('A')
        self.finish(45)
        self.assertEqual(self.panel.screen, 'done')
        self.assertEqual(self.send.call_count, 1)
        self.assertNotIn(b'lat_deg', self.send.call_args.args[2])
        receipt, = path.with_suffix('.web.jsonl').read_text().splitlines()
        self.assertEqual(json.loads(receipt)['kind'], 'detail')
        self.assertTrue(self.panel.recorded)

    def test_unrecorded_receipt_is_reported_not_turned_into_a_send_error(self):
        path = self.root / 'racebox-20000101-000000-abcd1234.csv'
        self.panel.open(path, recordings_dir=self.root)
        self.ready()
        self.panel.target = Target('Driver', str(uuid4()), datetime.now(timezone.utc) + timedelta(days=90))
        self.panel.review = Review(b'{}', [], 1, 0)
        self.panel.screen = 'confirm'
        self.send.return_value = {'id': str(uuid4()), 'duplicate': False}
        with patch('dm_web.mark_sent', side_effect=OSError):
            self.panel.act('A')
            self.finish()
        self.assertEqual(self.panel.screen, 'done')
        self.assertFalse(self.panel.recorded)


    def test_a_manual_send_logs_what_went_and_how_it_ended(self):
        path = self.root / 'racebox-20000101-000000-abcd1234.csv'
        self.panel.open(path, recordings_dir=self.root)
        self.panel.target = self.target
        accepted, held = str(uuid4()), str(uuid4())
        out = io.StringIO()
        with redirect_stdout(out):
            for outcome in ({'id': accepted, 'duplicate': False}, Exists(held)):
                self.panel.review = Review(b'{}', [], 1, 0)
                self.panel.screen = 'confirm'
                if isinstance(outcome, dict):
                    self.send.return_value = outcome
                else:
                    self.send.side_effect = outcome
                with patch('dm_web.mark_sent', side_effect=OSError):
                    self.panel.act('A')
                    self.finish()
        self.assertEqual(out.getvalue().splitlines(), [
            f'Web send: {path.stem} detail schema=glt.device-recording/1 stride=1 position=off utc=off'
            f' -> accepted {accepted} (not saved on the card)',
            f'Web send: {path.stem} detail schema=glt.device-recording/1 stride=1 position=off utc=off'
            f' -> exists {held} (not saved on the card)'])

    def received_run(self, name='racebox-20000101-000000-abcd1234.csv', **scope):
        """A closed run the Web received thinned (v1, no location or date), as 0.6 recorded it."""
        from test_web_v2 import write_recording
        folder = self.root / name[8:16]
        folder.mkdir()
        path = write_recording(folder, rows=120).rename(folder / name)
        for suffix in ('.obd.csv', '.closed'):
            (folder / 'racebox-20000101-235959-x9h6f3g2').with_suffix(suffix).rename(path.with_suffix(suffix))
        record = {'id': str(uuid4()), 'duplicate': False}
        mark_sent(folder, path, 'summary' if scope.get('schema') == 'kiseki.drive-summary/1' else 'detail', record,
                  **scope)
        credential = Credential(self.root)  # Linked when it was sent.
        if not credential.load():
            credential.create()
            credential.save(secrets.token_urlsafe(32))
            credential.remember(self.target)
        return path, record['id']

    def web_v2(self):
        (self.root / 'web.features').write_text('{"replace": true, "v2": true}')  # As the last probe saw.
        device = self.panel.device
        device.supports_v2 = device.supports_replace = device.supports_parts = True
        device.max_request_bytes, device.max_decoded_bytes = 8388608, 67108864
        return self.enterContext(patch('dm_web.Device.upload'))

    def test_resend_one_run_replaces_it_with_every_row_by_hand(self):
        upload = self.web_v2()
        path, old = self.received_run(schema='glt.device-recording/1', position=False, utc=False, stride=8)
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        self.assertEqual(p.items, ('resend', 'resend_all', 'exclude', 'send'))  # Adding to it first; a plain send last.
        p.select('resend')
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.position, p.utc), ('resend', True, True))  # Location and date on by default.
        self.assertEqual(p.resend_adds(), ('position', 'utc', 'channels'))
        p.act('X')
        p.act('Y')
        self.assertEqual(p.resend_adds(), ('channels',))
        p.act('X')
        p.act('Y')
        p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'resend_confirm')
        self.assertEqual((p.review.rows, p.review.include), (120, {'position': True, 'utc': True}))
        self.assertFalse(upload.called)
        upload.return_value = {'id': old, 'duplicate': False, 'replaced': True}
        self.agree()
        self.finish()
        self.assertEqual(p.screen, 'done')
        self.assertEqual(upload.call_args.kwargs['replace'], old)
        self.assertIs(upload.call_args.kwargs['consent'], True)
        line = json.loads(path.with_suffix('.web.jsonl').read_text().splitlines()[-1])
        self.assertEqual({k: line[k] for k in ('kind', 'id', 'schema', 'position', 'utc', 'stride', 'replaced')},
                         {'kind': 'detail', 'id': old, 'schema': 'glt.device-recording/2', 'position': True,
                          'utc': True, 'stride': 1, 'replaced': True})
        p.act('A')
        self.assertEqual(p.items, ('resend_all', 'exclude', 'send'))  # Nothing more to add.
        browser = SessionBrowser(path.parent)
        browser.open(None)
        self.assertEqual(browser.selected.upload, 'detail')

    def test_resend_shows_why_the_web_refused_and_needs_a_web_that_replaces(self):
        upload = self.web_v2()
        path, _ = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.select('resend')
        p.act('A')
        self.finish()
        p.act('A')
        self.finish()
        upload.side_effect = WebError('前に送った値と一致しません', 'replace')
        self.agree()
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', '前に送った値と一致しません'))
        p.act('A')
        p.device.supports_replace = False
        p.select('resend')
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', 'この Web は送り直しに未対応です'))

    def test_a_resend_logs_the_refusal_then_the_replacement(self):
        upload = self.web_v2()
        path, old = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        upload.side_effect = [WebError('前に送った標本が足りません', 'replace', status=409,
                                       code='replace_mismatch/rows_missing'),
                              {'id': old, 'duplicate': False, 'replaced': True}]
        out = io.StringIO()
        with redirect_stdout(out):
            for _ in range(2):
                p.select('resend')
                p.act('A')
                self.finish()
                p.act('A')
                self.finish()
                self.agree()
                self.finish()
                p.act('A')
        what = f'Web resend: {path.stem} detail schema=glt.device-recording/2 stride=1 position=on utc=on -> '
        self.assertEqual(out.getvalue().splitlines(), [
            what + 'refused HTTP 409 replace_mismatch/rows_missing (replace)', what + f'replaced {old}'])

    def test_a_flow_given_up_before_sending_is_logged_with_why(self):
        # 0.7.8: a resend stopped by new Web terms at its link check left nothing in app.log.
        self.web_v2()
        path, _ = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        terms = WebError('Web で新しい規約に同意するまで送信できません', 'terms', status=403, code='terms_required')
        out = io.StringIO()
        with redirect_stdout(out):
            self.link.side_effect = terms
            for item in ('resend', 'send'):
                p.select(item)
                p.act('A')
                self.finish()
                self.assertEqual((p.screen, p.message), ('error', str(terms)))
                p.act('A')
            self.link.side_effect = self.linked
            p.select('resend')
            p.act('A')
            self.finish()
            p.act('A')
            self.finish()
            p.act('B')  # On the final confirmation.
            p.select('send')
            p.act('A')
            self.finish()
            p.act('B')  # Choosing what to send.
        refused = 'abandoned: refused HTTP 403 terms_required (terms)'
        self.assertEqual(out.getvalue().splitlines(), [
            f'Web resend: {path.stem} -> {refused}', f'Web send: {path.stem} -> {refused}',
            f'Web resend: {path.stem} -> abandoned: B on resend_confirm',
            f'Web send: {path.stem} -> abandoned: B on options'])

    def test_a_bulk_resend_given_up_before_sending_is_logged_with_why(self):
        self.web_v2()
        path, _ = self.received_run()
        p = self.panel
        p.open()  # Reads the link and what the Web offers (resending), as on entering KISEKI Web.
        p.auto.cards = lambda: [(path.parent, None)]
        self.link.side_effect = WebError('Web で新しい規約に同意するまで送信できません', 'terms', status=403,
                                         code='terms_required')
        out = io.StringIO()
        with redirect_stdout(out):
            p.select('resend_all')
            p.act('A')
            self.finish()
            p.act('A')
            self.link.side_effect = self.linked
            p.select('resend_all')
            p.act('A')
            self.finish()
            p.act('A')
            p.act('B')
        self.assertEqual(out.getvalue().splitlines(), [
            'Web bulk resend: abandoned: refused HTTP 403 terms_required (terms)',
            'Web bulk resend: abandoned: B on bulk'])

    def test_before_the_web_is_known_a_received_run_first_asks_it_never_toggles_auto_send(self):
        # No connection yet (or a Web without 詳細で送り直す): A A toggled the run's auto-send.
        path, _ = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        self.assertEqual(p.items, ('probe', 'exclude', 'send'))

        def linked(credential, stop, show):  # As the real Device: what the Web offers, noted.
            (self.root / 'web.features').write_text('{"replace": true, "v2": true}')
            p.device.supports_replace = True
            return self.target

        self.link.side_effect = linked
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.items[0]), ('root', 'resend'))
        p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'resend')  # Nothing sent, nothing toggled.
        self.assertFalse(path.with_suffix('.noauto').exists() or self.send.called)
        self.link.side_effect = self.linked  # A Web without it: said so, and asked again next time.
        (self.root / 'web.features').write_text('{"replace": false, "v2": true}')
        p.act('B')
        self.assertEqual(p.items[0], 'probe')
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.message), ('root', 'この Web は送り直しに未対応です'))

    def test_the_consent_guard_counts_from_the_screen_first_drawn(self):
        # A stalled frame: the consent screen's result handled, but not shown yet.
        upload = self.web_v2()
        path, old = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.select('resend')
        p.act('A')
        self.finish()
        p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'resend_confirm')
        p.confirm_at = None  # As right after the result is handled (DrawnPanelTests draws in finish()).
        p.act('A')  # Handled, never drawn (however long ago): dropped.
        drawn(p)  # Its first frame.
        p.act('A')  # Just shown: dropped.
        self.assertEqual((p.screen, upload.called), ('resend_confirm', False))
        upload.return_value = {'id': old, 'duplicate': False, 'replaced': True}
        with patch('dm_web.monotonic', return_value=monotonic() + CONFIRM_DELAY):
            p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'done')

    def test_a_run_deleted_on_the_web_is_said_so_and_no_longer_offered_a_replacement_first(self):
        upload = self.web_v2()
        path, _ = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        self.assertEqual(p.items[0], 'resend')
        p.select('resend')
        p.act('A')
        self.finish()
        p.act('A')
        self.finish()
        upload.side_effect = WebError('Web で削除された走行です。置き換えも再送もできません', 'gone', status=410)
        self.agree()
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', 'Web で削除された走行です。置き換えも再送もできません'))
        p.act('A')
        self.assertNotIn('resend', p.items)
        self.assertEqual(path.with_suffix('.noauto').read_text(), 'gone')
        self.assertIn('自動送信不可  /  Web で削除済み', drawn(p))

    def test_too_long_for_full_detail_is_said_and_nothing_is_sent(self):
        upload = self.web_v2()
        self.panel.device.max_values = 100
        path, _ = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.select('resend')
        p.act('A')
        self.finish()
        p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'error')
        self.assertRegex(p.message, r'^長すぎて詳細では送れません（約 \d+\.\d 時間まで）$')
        self.assertFalse(upload.called)

    def test_a_web_refusing_v2_to_this_owner_asks_again_and_the_next_send_is_v1(self):
        from dm_web_api import V2_REFUSED, _FORBIDDEN
        upload = self.web_v2()
        path, _ = self.received_run()
        p = self.panel
        p.auto.choice = 'position'

        def refused(*args, **kwargs):
            p.device.supports_v2 = False  # As Device does on 403 v2_not_enabled.
            raise WebError(*_FORBIDDEN[V2_REFUSED])

        upload.side_effect = refused
        p.open(path, recordings_dir=path.parent)
        p.act('A')
        self.finish()
        p.act('RIGHT')
        p.act('A')
        self.finish()
        self.assertEqual(p.review.schema, 'glt.device-recording/2')
        while p.screen == 'review':
            p.act('A')
        self.agree()
        self.finish()
        self.assertEqual((p.screen, p.message), ('error', _FORBIDDEN[V2_REFUSED][0]))
        self.assertEqual(p.auto.choice, 'position')  # Never taken for a lost link.
        p.act('A')
        p.select('send')
        p.act('A')
        self.finish()
        p.act('A')
        self.finish()
        self.assertEqual(p.review.schema, 'glt.device-recording/1')  # Rebuilt, and reviewed again.

    def test_a_run_the_web_already_holds_offers_resend(self):
        self.web_v2()
        from test_web_v2 import write_recording
        path = write_recording(self.root, rows=50)
        p = self.panel
        p.open(path, recordings_dir=self.root)
        self.assertEqual(p.items, ('send', 'exclude'))
        p.act('A')
        self.finish()
        p.act('RIGHT')
        p.act('A')
        self.finish()
        for _ in range(8):
            if p.screen == 'confirm':
                break
            p.act('A')
        existing = str(uuid4())
        with patch('dm_web.Device.upload', side_effect=Exists(existing)):
            self.agree()
            self.finish()
        self.assertEqual((p.screen, p.receipt['id']), ('exists', existing))
        p.act('A')
        self.assertEqual(p.items, ('resend', 'resend_all', 'exclude', 'send'))

    def test_a_run_the_web_holds_in_full_says_so_and_never_offers_sending_first(self):
        # 0.7.9: on a run already replaced in full, 送信 came first; sent again without location and
        # date, the Web answered 409 recording_conflict.
        self.web_v2()
        path, _ = self.received_run(schema='glt.device-recording/2', position=True, utc=True, stride=1)
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        self.assertEqual(p.items, ('resend_all', 'exclude', 'send'))  # The other runs, one press away.
        texts = drawn_boxes(p)
        for line in ('Web に詳細で送信済み', '送信済みの走行を詳細で送り直す', 'この走行を新しく送信',
                     '別の連携先へ。通常は不要'):
            box, = [box for text, box in texts if text == line]
            self.assertTrue(box.left >= 0 and box.right <= 640, line)
        p.auto.cards = lambda: [(path.parent, None)]
        p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'bulk')

    def test_bulk_resend_from_settings_goes_through_received_runs_by_hand(self):
        upload = self.web_v2()
        thin, thin_id = self.received_run('racebox-20000101-000000-aaaa1111.csv')
        full, _ = self.received_run('racebox-20000102-000000-bbbb2222.csv', schema='glt.device-recording/2',
                                    position=True, utc=True, stride=1)
        summary, summary_id = self.received_run('racebox-20000103-000000-cccc3333.csv',
                                                schema='kiseki.drive-summary/1')
        auto = self.panel.auto
        auto.cards = lambda: [(thin.parent, None), (full.parent, None), (summary.parent, None)]
        p = self.panel
        self.ready()
        p.select('link')
        p.act('A')
        self.finish()
        p.act('A')
        p.select('resend_all')
        p.act('A')
        self.finish()
        self.assertEqual(p.screen, 'bulk')
        self.assertEqual([run[0] for run in p.bulk_runs()], [thin, summary])
        p.act('A')  # As the screen came up: dropped.
        self.assertEqual(p.screen, 'bulk')
        self.assertFalse(upload.called)
        upload.side_effect = [WebError('前に送った記録の範囲を含んでいません', 'replace'),
                              {'id': summary_id, 'duplicate': False, 'replaced': True}]
        self.agree()  # One screen: the count, what goes, and A starts.
        self.finish()
        while p.screen == 'working':  # One notice a frame: the progress, then the outcome.
            p.update(None)
        self.assertEqual(p.screen, 'bulk_done')
        self.assertEqual(p.outcome, (1, 1, '前に送った記録の範囲を含んでいません'))
        self.assertEqual([c.kwargs['replace'] for c in upload.call_args_list], [thin_id, summary_id])
        self.assertTrue(all(c.kwargs['consent'] is True for c in upload.call_args_list))
        self.assertEqual(json.loads(summary.with_suffix('.web.jsonl').read_text().splitlines()[-1])['replaced'], True)
        self.assertEqual(len(thin.with_suffix('.web.jsonl').read_text().splitlines()), 1)

    def test_a_bulk_resend_makes_the_next_body_while_one_uploads_at_full_priority_when_parked(self):
        # The owner waited on 「1 / 17 件」: each run was encoded only after the one before had gone.
        import dm_web
        upload = self.web_v2()
        runs = [self.received_run(f'racebox-2000010{d}-000000-aaaa111{d}.csv')[0] for d in (1, 2)]
        p = self.panel
        p.open()
        p.auto.cards = lambda: [(path.parent, None) for path in runs]
        p.select('resend_all')
        p.act('A')
        self.finish()
        made, second, overlapped = [], Event(), []
        real = dm_web.detail

        def making(folder, path, position, utc, stop, device, *, niceness, progress):
            made.append((path, niceness))
            if path == runs[1]:
                second.set()
            return real(folder, path, position, utc, stop, device, niceness=niceness, progress=progress)

        def uploading(credential, target, review, stop, **kwargs):
            if not overlapped:
                overlapped.append(second.wait(10))  # The first upload: the second body is under way.
            return {'id': kwargs['replace'], 'duplicate': False, 'replaced': True}

        upload.side_effect = uploading
        with patch('dm_web.detail', making):
            self.agree()
            self.finish()
        while p.screen == 'working':
            p.update(None)
        self.assertEqual((p.screen, p.outcome), ('bulk_done', (2, 0, '')))
        self.assertEqual(overlapped, [True])
        self.assertEqual(made, [(runs[0], 0), (runs[1], 0)])  # Nothing recording: nothing to give way to.

    def test_a_recording_started_mid_batch_gets_the_cores_back(self):
        import dm_web
        upload = self.web_v2()
        runs = [self.received_run(f'racebox-2000010{d}-000000-aaaa111{d}.csv')[0] for d in (1, 2)]
        p = self.panel
        p.open()
        p.auto.cards = lambda: [(path.parent, None) for path in runs]
        p.select('resend_all')
        p.act('A')
        self.finish()
        made, ahead = [], []
        real = dm_web.detail

        def making(folder, path, position, utc, stop, device, *, niceness, progress):
            made.append((path, niceness))
            if path == runs[0]:
                p.auto.recording = True  # The owner starts recording (still waiting for a first sample).
            return real(folder, path, position, utc, stop, device, niceness=niceness, progress=progress)

        def uploading(credential, target, review, stop, **kwargs):
            ahead.append(len(made))
            return {'id': kwargs['replace'], 'duplicate': False, 'replaced': True}

        upload.side_effect = uploading
        with patch('dm_web.detail', making):
            self.agree()
            self.finish()
        while p.screen == 'working':
            p.update(None)
        self.assertEqual(p.outcome, (2, 0, ''))
        self.assertEqual(made, [(runs[0], 0), (runs[1], 10)])  # Each run asks; the next waits its turn.
        self.assertEqual(ahead[0], 1)  # Nothing encoded ahead while recording.

    def test_the_working_screen_says_which_run_and_how_far_it_is(self):
        # 0.7.9 showed 「1 / 17 件」 for 40 s on one run with nothing moving.
        import dm_web
        upload = self.web_v2()
        path, old = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.select('resend')
        p.act('A')
        self.finish()
        reached, gate = Event(), Event()
        self.addCleanup(gate.set)
        real = dm_web.detail

        def making(*args, progress, **kwargs):
            progress(.42)
            reached.set()
            gate.wait(5)
            return real(*args, progress=progress, **kwargs)

        def uploading(credential, target, review, stop, *, sent, **kwargs):
            sent(10**9)  # All of it out: the Web registers it before replying.
            reached.set()
            gate.wait(5)
            return {'id': old, 'duplicate': False, 'replaced': True}

        upload.side_effect = uploading
        with patch('dm_web.detail', making):
            for start, step in ((lambda: p.act('A'), 'データを作成中  42%'), (self.agree, 'Web で確認中')):
                reached.clear()
                start()
                self.assertTrue(reached.wait(5))
                p.update(None)
                texts = drawn(p)
                self.assertIn('2000/01/01 00:00 の走行', texts)
                self.assertIn(step, texts)
                gate.set()
                self.finish()
                gate.clear()
        self.assertEqual(p.screen, 'done')

    def test_a_bulk_resend_logs_every_run_and_the_counts(self):
        upload = self.web_v2()
        thin, _ = self.received_run('racebox-20000101-000000-aaaa1111.csv')
        full, _ = self.received_run('racebox-20000102-000000-bbbb2222.csv', schema='glt.device-recording/2',
                                    position=True, utc=True, stride=1)
        active, _ = self.received_run('racebox-20000103-000000-cccc3333.csv')
        later, later_id = self.received_run('racebox-20000104-000000-dddd4444.csv')
        p = self.panel
        p.auto.cards = lambda: [(path.parent, None) for path in (thin, full, active, later)]
        p.select('link')
        p.act('A')
        self.finish()
        p.act('A')
        p.select('resend_all')
        p.act('A')
        self.finish()
        p.act('A')
        upload.side_effect = [WebError('前に送った記録の範囲を含んでいません', 'replace', status=409,
                                       code='replace_mismatch/span'),
                              {'id': later_id, 'duplicate': False, 'replaced': True}]
        p.auto.where = (None, None, active)  # Recording into it since the list was made.
        out = io.StringIO()
        with redirect_stdout(out):
            self.agree()
            self.finish()
        what = ' detail schema=glt.device-recording/2 stride=1 position=on utc=on -> '
        self.assertEqual(out.getvalue().splitlines(), [
            f'Web bulk resend: {full.stem} -> skipped (nothing to add)',
            f'Web bulk resend: {thin.stem}{what}refused HTTP 409 replace_mismatch/span (replace)',
            f'Web bulk resend: {active.stem} -> skipped (recording now)',
            f'Web bulk resend: {later.stem}{what}replaced {later_id}',
            'Web bulk resend: sent 1 skipped 2 failed 1'])


    def test_an_older_layout_marked_unsendable_by_0_6_is_sent_by_hand(self):
        # 0.6 could not read a recording without the GPS UTC column and marked it .noauto 'data'.
        upload = self.web_v2()
        from test_web_v2 import write_recording
        path = write_recording(self.root, rows=40)
        lines = path.read_text().splitlines(keepends=True)
        path.write_text(lines[0].replace(',gps_utc', '') + ''.join(l.rsplit(',', 1)[0] + '\n' for l in lines[1:]))
        path.with_suffix('.noauto').write_text('data')
        p = self.panel
        p.open(path, recordings_dir=self.root)
        self.assertEqual(p.excluded, 'data')
        p.act('A')
        self.finish()
        p.act('RIGHT')
        p.act('X')
        p.act('A')
        self.finish()
        self.assertEqual((p.screen, p.review.rows, p.review.utc_count), ('review', 40, 0))
        while p.screen == 'review':
            p.act('A')
        upload.return_value = {'id': str(uuid4()), 'duplicate': False}
        self.agree()
        self.finish()
        self.assertEqual(p.screen, 'done')
        self.assertEqual(json.loads(path.with_suffix('.web.jsonl').read_text())['schema'], 'glt.device-recording/2')
        self.assertFalse(path.with_suffix('.noauto').exists())  # Readable after all: the 0.6 mark goes.
        browser = SessionBrowser(self.root)
        browser.open(None)
        self.assertEqual(browser.selected.upload, 'partial')  # Sent without the date (Y not pressed).


    def test_review_and_confirm_show_the_hints_that_go_with_the_run(self):
        upload = self.web_v2()
        from test_web_v2 import write_recording
        path = write_recording(self.root, rows=40)
        path.with_suffix('.mode.csv').write_text('received_utc,mode,course\n'
                                                 '2000-01-02T00:00:00.100000Z,circuit,tsukuba-tc2000\n')
        p = self.panel
        p.open(path, recordings_dir=self.root)
        p.act('A')
        self.finish()
        p.act('RIGHT')
        p.act('X')
        p.act('A')
        self.finish()
        texts = drawn(p)
        self.assertIn('モード サーキット  /  コース tsukuba-tc2000 も送信', texts)
        while p.screen == 'review':
            p.act('A')
        self.assertIn('モード サーキット  /  コース tsukuba-tc2000 も送信', drawn(p))
        p.act('B')
        p.act('A')
        self.finish()
        p.act('RIGHT')
        p.act('A')  # Location off: no course.
        self.finish()
        self.assertIn('モード サーキット も送信', drawn(p))
        self.assertFalse(upload.called)


    def test_auto_send_losing_the_link_on_any_screen_never_breaks_drawing(self):
        # Auto-send (another thread) finds the link revoked, expired or moved while a screen is open.
        from dm_web_display import _TITLES
        from dm_web_recording import prepare_summary
        from dm_web_v2 import prepare_v2
        self.web_v2()
        path, _ = self.received_run()
        received = json.loads(path.with_suffix('.web.jsonl').read_text())
        detail = prepare_v2(path.parent, path, True, True, Event())
        summary = prepare_summary(path.parent, path, Event())
        p = self.panel
        p.ghost = Ghost(clock=lambda: EPOCH)
        for screen in _TITLES:
            with self.subTest(screen=screen):
                p.open(path, recordings_dir=path.parent)
                p.credential, p.target = Credential(self.root), self.target
                p.review = summary if screen == 'summary' else detail
                p.bulk, p.outcome = [(path, path.parent, received)], (1, 0, '')
                p.receipt = {'id': received['id'], 'duplicate': False}
                p.code, p.deadline, p.mode, p.auto_choice = 'ABCD-EFGH', monotonic() + 60, 'check', 'position'
                p.screen, p.message = screen, 'link' if screen == 'working' else ''
                p.auto.device.ghost_invalidated.set()
                p.update(None)
                self.assertIsNone(p.target)
                drawn(p)
                p.close()

    def test_b_frees_the_panel_from_a_stalled_network_worker_and_quitting_never_waits_for_it(self):
        p = self.panel
        stalled = Event()
        self.addCleanup(stalled.set)
        p._run('send', lambda stop, notices: (stalled.wait(10), ('error', 'late'))[1])
        self.assertTrue(p.worker.daemon)  # Quitting leaves it to the socket's own timeout.
        p.act('B')
        self.assertEqual(p.screen, 'root')
        p.select('link')
        p.act('A')  # Not 「前の処理を終了しています」: the cancelled send holds nothing.
        self.finish()
        self.assertEqual(p.screen, 'linked')
        self.assertTrue(self.link.called)

    def test_a_cancelled_link_check_never_writes_the_link_back_after_it_is_erased(self):
        p = self.panel
        credential = Credential(self.root)
        credential.create()
        credential.save(secrets.token_urlsafe(32))
        credential.remember(self.target)
        p._load()
        reply = Event()
        self.addCleanup(reply.set)

        def slow(credential, stop, show):  # The activate reply comes in after B; it does not look at stop.
            reply.wait(5)
            return self.target

        self.link.side_effect = slow
        clock = self.enterContext(patch('dm_web.monotonic', return_value=100))
        p.select('link')
        p.act('A')
        stale = p.worker
        p.act('B')
        p.act('X')
        self.assertEqual(p.screen, 'reset')
        clock.return_value += 1
        p.act('Y')
        self.finish()
        self.assertEqual(p.message, '本体の連携情報を消去しました')
        reply.set()
        stale.join(3)
        self.assertFalse((self.root / 'web.grant').exists())
        p._load()
        self.assertFalse(p.linked or p.saved)

    def test_stale_credential_temp_files_are_removed_when_the_app_starts(self):
        stale = self.root / f'.web.grant-{secrets.token_hex(8)}'
        stale.write_bytes(b'{"half": ')
        os.chmod(stale, 0o600)
        panel = WebPanel(self.root)
        self.addCleanup(panel.close)
        self.assertFalse(stale.exists())

    def test_local_work_still_holds_the_panel_until_done_and_quitting_waits_for_it(self):
        p = self.panel
        writing = Event()
        self.addCleanup(writing.set)
        p._run('lockcode', lambda stop, notices: (writing.wait(10), ('lockcode', 'set'))[1])
        self.assertFalse(p.worker.daemon)  # A file half written is worse than a second's wait.
        p.close()
        p.open()
        p.select('link')
        p.act('A')
        self.assertEqual((p.screen, p.message), ('root', '前の処理を終了しています'))
        self.assertFalse(self.link.called)
        writing.set()
        p.worker.join(3)

    def test_a_link_lost_while_a_run_is_prepared_never_reaches_a_screen_with_the_account(self):
        # Auto-send drops the link (401, moved) while the panel's worker still encodes or summarises:
        # its result must not open review, confirm or resend_confirm without a target.
        from dm_web_v2 import prepare_v2
        self.web_v2()
        path, _ = self.received_run()
        detail = prepare_v2(path.parent, path, True, True, Event())
        p = self.panel
        for action, kind in (('prepare', 'review'), ('prepare', 'resend_review'), ('summary', 'summary'),
                             ('excerpt', 'excerpt'), ('excerpt', 'review')):
            with self.subTest(action=action, kind=kind):
                p.open(path, recordings_dir=path.parent)
                p.credential, p.target, p.position, p.utc = Credential(self.root), self.target, True, True
                gate = Event()
                p._run(action, lambda stop, notices: (gate.wait(5), (kind, detail))[1])
                p.update(None)
                self.assertEqual(p.screen, 'working')
                p.auto.device.ghost_invalidated.set()
                p.update(None)
                self.assertEqual((p.screen, p.message, p.target), ('root', 'Web 連携を確認してください', None))
                gate.set()
                p.worker.join(3)
                p.update(None)  # The late result is dropped with its worker.
                self.assertEqual(p.screen, 'root')
                drawn(p)
                p.close()


    def test_unattended_consents_say_the_mode_and_course_hints_go_too(self):
        # Auto-send and bulk resend send the hints without a per-run review: their consent says so.
        self.web_v2()
        path, _ = self.received_run()
        received = json.loads(path.with_suffix('.web.jsonl').read_text())
        p = self.panel
        cases = [('auto_confirm', choice, None) for choice in ('detail', 'position', 'full')]
        cases += [('bulk', None, position) for position in (False, True)]
        for screen, choice, position in cases:
            with self.subTest(screen=screen, choice=choice, position=position):
                p.open()
                p.credential, p.target, p.screen = Credential(self.root), self.target, screen
                p.auto_choice, p.auto_count = choice, 3
                p.bulk, p.position, p.utc = [(path, path.parent, received)], bool(position), True
                with_course = choice in ('position', 'full') or position
                boxes = [(text, box) for text, box in drawn_boxes(p) if 100 < box.centery < 437 and text]
                texts = [text for text, _ in boxes]
                self.assertIn('記録時のモード' + ('とコース' if with_course else '') + 'も送信（記録にある場合）', texts)
                for i, (text, box) in enumerate(boxes):
                    self.assertTrue(box.left >= 16 and box.right <= 624, text)
                    for other, other_box in boxes[i + 1:]:
                        self.assertFalse(box.colliderect(other_box), f'{text} / {other}')
                p.close()
        p.open()
        p.target, p.screen, p.auto_choice, p.auto_count = self.target, 'auto_confirm', 'summary', 3
        self.assertFalse([t for t in drawn(p) if '記録時のモード' in t])  # A summary carries no hints.
        p.close()

    def test_when_circuit_runs_go_is_said_and_fits(self):
        path, _ = self.received_run()
        p = self.panel
        for choice, quick, sooner, line in (('full', False, False, '10 分後に送信。Y で 1 分後'), ('full', True, True, 'Y で 10 分後に戻せます'),
                                            ('off', False, False, 'A で連携先と')):
            with self.subTest(choice=choice, quick=quick):
                p.open(path, recordings_dir=path.parent)
                p.auto.choice, p.auto.quick, p.linked, p.excluded = choice, quick, True, None
                for screen, words in (('auto', line), ('exclude', 'サーキットは 1 分' if sooner else '10 分待って')):
                    p.screen, p.auto_cursor = screen, 4
                    boxes = [(text, box) for text, box in drawn_boxes(p) if 'サーキット' in text or words in text]
                    self.assertTrue(any(words in text for text, _ in boxes), boxes)
                    for text, box in boxes:
                        self.assertTrue(box.left >= 16 and box.right <= 624, (text, box))
                p.close()
        p.open()
        p.target, p.screen, p.auto_choice, p.auto_count = self.target, 'auto_confirm', 'summary', 999
        (text, box), = [(text, box) for text, box in drawn_boxes(p) if 'サーキット 1 分' in text]
        self.assertTrue('終了 10 分' in text and box.left >= 16 and box.right <= 624, (text, box))
        p.close()

    def test_new_web_terms_say_sending_is_stopped_until_accepted_and_fit(self):
        from dm_web_api import _FORBIDDEN
        p = self.panel
        p.screen, p.message = 'error', _FORBIDDEN['terms_required'][0]
        self.assertEqual(p.message, 'Web で新しい規約に同意するまで送信できません')
        box, = [box for text, box in drawn_boxes(p) if text == p.message]
        self.assertTrue(box.width <= 598 and box.left >= 0 and box.right <= 640)

    def test_a_conflicting_run_is_not_told_to_check_and_retry(self):
        # 「受領不明時は同じ連携・同じ内容でのみ再送」 contradicted what a 409 conflict asks for.
        from dm_web_api import _REJECTED
        p = self.panel
        p.screen, p.message = 'error', _REJECTED['recording_conflict'][0]
        texts = drawn(p)
        self.assertIn(p.message, texts)
        self.assertFalse([t for t in texts if 'やり直して' in t or '受領不明時' in t])

    def test_resend_screens_fit_every_line_at_their_longest(self):
        # A summary-only run resent with location, date and the full rate: four additions, hints too.
        from dm_web_v2 import prepare_v2
        self.web_v2()
        path, _ = self.received_run(schema='kiseki.drive-summary/1')
        path.with_suffix('.mode.csv').write_text('received_utc,mode,course\n'
                                                 '2000-01-02T00:00:00.100000Z,touge,hakone-main\n')
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.credential, p.target, p.position, p.utc = Credential(self.root), self.target, True, True
        p.review = prepare_v2(path.parent, path, True, True, Event())
        self.assertEqual(len(p.resend_adds()), 4)
        for screen in ('resend', 'resend_confirm'):
            with self.subTest(screen=screen):
                p.screen = screen
                boxes = [(text, box) for text, box in drawn_boxes(p) if 100 < box.centery < 437]
                for i, (text, box) in enumerate(boxes):
                    self.assertTrue(box.left >= 0 and box.right <= 640, text)
                    for other, other_box in boxes[i + 1:]:
                        self.assertFalse(box.colliderect(other_box), f'{text} / {other}')


    def test_a_busy_web_is_waited_for_and_the_same_body_sent_again(self):
        upload = self.web_v2()
        path, old = self.received_run()
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.select('resend')
        p.act('A')
        self.finish()
        p.act('A')
        self.finish()
        review = p.review
        waiting = Event()

        def busy(*args, **kwargs):
            if waiting.is_set():
                return {'id': old, 'duplicate': False, 'replaced': True}
            p.device.busy_at = monotonic() + .5
            waiting.set()
            raise WebError('Web が混み合っています。自動で再試行', 'busy')

        upload.side_effect = busy
        self.agree()
        self.assertTrue(waiting.wait(3))
        deadline = monotonic() + 3
        while 'Web が混み合っています。自動で再試行' not in drawn(p) and monotonic() < deadline:
            p.update(None)
        self.assertIn('Web が混み合っています。自動で再試行', drawn(p))
        self.finish()
        while p.screen == 'working':
            p.update(None)
        self.assertEqual(p.screen, 'done')
        self.assertEqual([c.args[2] for c in upload.call_args_list], [review, review])


    def test_resend_never_sends_less_than_the_web_holds(self):
        # The Web refuses a replacement without location or date it already holds: never offer one.
        self.web_v2()
        path, _ = self.received_run(schema='glt.device-recording/1', position=True, utc=False, stride=3)
        p = self.panel
        p.open(path, recordings_dir=path.parent)
        p.select('resend')
        p.act('A')
        self.finish()
        p.act('X')
        self.assertTrue(p.position)
        self.assertEqual(p.message, '前回は緯度・経度を送っています。減らせません')
        self.assertIn('送る（固定）', drawn(p))
        p.act('Y')
        self.assertFalse(p.utc)  # Not received: optional.
        p.close()
        p.open()
        p.bulk = [(path, path.parent, json.loads(path.with_suffix('.web.jsonl').read_text()))]
        p.position = p.utc = True
        self.assertEqual(len(p.bulk_runs()), 1)
        p.position = False
        self.assertEqual(p.bulk_runs(), [])


class DrawnPanelTests(PanelTests):
    """Every panel scenario again, drawn after each button and each frame update as the app does.

    Where L2+R2 may record (settled screens), its key hint and a hold in progress are drawn too.
    Each frame must keep its text on the screen, apart and readable.
    """

    def setUp(self):
        display = screen(self)
        texts = self.enterContext(Texts())
        act, update, text = WebPanel.act, WebPanel.update, display.text

        def words(x, y, string, *args, **kwargs):
            for word in AVOIDED:
                self.assertNotIn(word, str(string))  # The glossary's words throughout.
            return text(x, y, string, *args, **kwargs)

        display.text = words

        def draw(panel):
            display.record_key = ('L2+R2', '一時停止') if panel.settled else None
            texts.clear()
            panel.draw(display)
            self.assertEqual(texts.faults(), [], panel.screen)
            if panel.settled:
                display.record_hold(.5, '記録開始')

        def acted(panel, button):
            consumed = act(panel, button)
            if panel.active:
                draw(panel)
            return consumed

        def updated(panel, speed):
            update(panel, speed)
            if panel.active:
                draw(panel)

        self.enterContext(patch.object(WebPanel, 'act', acted))
        self.enterContext(patch.object(WebPanel, 'update', updated))
        super().setUp()
