# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The optional lock code: when it is asked for, and how it is kept."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from dm_web_lockcode import CODE_KEYS, LockCode, riskier, weak


def code(*buttons):
    return bytes(CODE_KEYS.index(button) for button in buttons)


class RuleTests(unittest.TestCase):
    def test_only_changes_that_send_more_or_somewhere_new_ask_for_the_code(self):
        table = [
            # Auto-send: on, or toward more data.
            ('auto', 'off', 'summary', True), ('auto', 'off', 'full', True),
            ('auto', 'summary', 'detail', True), ('auto', 'detail', 'position', True),
            ('auto', 'position', 'full', True),
            # Toward safety, or no change.
            ('auto', 'full', 'off', False), ('auto', 'full', 'position', False),
            ('auto', 'position', 'detail', False), ('auto', 'detail', 'summary', False),
            ('auto', 'summary', 'off', False), ('auto', 'position', 'position', False),
            # A new pairing may be another account or vehicle; confirming the link is not a change.
            ('link', True, True, True), ('link', False, True, True), ('link', True, False, False),
            # One run back into auto-send; taking it out is safer.
            ('exclude', True, False, True), ('exclude', False, True, False),
            # Without the link the owner no longer reaches a lost handheld; one that ended on the Web is gone anyway.
            ('erase', True, False, True), ('erase', False, False, False),
            ('files', False, True, True), ('files', True, False, False), ('unpair', True, False, False), ('delete', True, False, False),
            ('ghost', None, None, False), ('send', None, None, False), ('sync', None, None, False),
        ]
        for change, before, after, expected in table:
            with self.subTest(change=change, before=before, after=after):
                self.assertIs(riskier(change, before, after), expected)


class LockCodeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_only_a_salted_hash_is_kept_owner_only(self):
        lock = LockCode(self.root)
        self.assertFalse(lock.set)  # Opt-in: unset by default.
        chosen = code('L2', 'R2', 'L2', 'A', 'UP', 'R1', 'X', 'Y', 'DOWN', 'LEFT')
        lock.store(chosen)
        self.assertTrue(lock.set)
        self.assertEqual(stat.S_IMODE(lock.path.stat().st_mode), 0o600)
        raw = lock.path.read_bytes()
        self.assertNotIn(chosen, raw)
        self.assertNotIn(chosen.hex().encode(), raw)
        self.assertTrue(LockCode(self.root).verify(chosen))
        for wrong in (chosen[:-1], chosen[::-1], code('L2') * 20, b''):
            self.assertFalse(LockCode(self.root).verify(wrong))
        lock.store(code('L2') * 20)  # Changing: the old code stops working.
        self.assertFalse(lock.verify(chosen))
        self.assertTrue(lock.verify(code('L2') * 20))
        first = json.loads(raw)['salt']
        self.assertNotEqual(json.loads(lock.path.read_bytes())['salt'], first)
        lock.clear()
        self.assertFalse(lock.set)

    def test_codes_are_6_to_20_of_ten_buttons_and_an_unsafe_file_is_not_a_code(self):
        lock = LockCode(self.root)
        for bad in (code('A') * 5, code('A') * 21, bytes([10]) * 6):
            with self.assertRaises(ValueError):
                lock.store(bad)
        lock.store(code('A') * 6)
        os.chmod(lock.path, 0o644)
        self.assertFalse(lock.set)

    def test_weak_codes_are_short_or_use_at_most_two_buttons(self):
        self.assertTrue(weak(code('L2') * 20))
        self.assertTrue(weak(code('A', 'X') * 10))
        self.assertTrue(weak(code('A', 'X', 'Y', 'UP', 'DOWN', 'R1', 'L2', 'R2', 'LEFT')))
        self.assertFalse(weak(code('A', 'X', 'Y') * 4))


if __name__ == '__main__':
    unittest.main()
