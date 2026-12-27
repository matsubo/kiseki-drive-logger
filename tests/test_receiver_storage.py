# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""No mount, syscall filter, real media, or system device access."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from glt._receiver_storage import _probe, identify, mount_tree


ROOT = '10 1 1:2 / / rw - ext4 /dev/not-an-identity rw'
SELECTED = '11 10 2:5 / /media/bench rw - ext4 /dev/anything rw'
TABLE = ROOT + '\n' + SELECTED


class MediaTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sys = Path(tmp.name).resolve()
        (self.sys / 'dev/block').mkdir(parents=True)
        self.cid = 'f0' * 16
        self.approved = {'kind': 'TF2', 'slot': 'devices/slot-b', 'tf1_slot': 'devices/slot-a',
                         'media_sha256': hashlib.sha256(self.cid.encode()).hexdigest(), 'partition': 1}
        self.disk('1:2', 'slot-a', 'aa' * 16)
        self.selected = self.disk('2:5', 'slot-b', self.cid)

    def disk(self, number, slot, token, usb=False):
        controller = self.sys / 'devices' / slot
        if usb:
            controller.mkdir(parents=True)
            for name in ('idVendor', 'idProduct', 'serial'):
                (controller / name).write_text(token)
            card = controller / 'host' / 'target'
        else:
            card = controller / 'mmc_host' / 'random' / 'card'
        disk = card / 'block' / 'not-mmcblk'
        part = disk / 'partition-label'
        part.mkdir(parents=True)
        (disk / 'device').symlink_to(card)
        (disk / 'removable').write_text('1\n')
        (part / 'partition').write_text('1\n')
        (card / 'type').write_text('SD\n')
        (card / 'cid').write_text(token + '\n')
        (self.sys / 'dev/block' / number).symlink_to(part)
        return disk

    def test_controller_card_and_partition_are_all_required_and_never_inferred_by_node(self):
        self.assertEqual(identify(self.approved, self.sys, '1:2', '2:5'), 'devices/slot-b')
        for change in ({'tf1_slot': 'devices/slot-b'}, {'slot': 'devices/slot-a'}, {'partition': 2},
                       {'media_sha256': '0' * 64}, {'kind': 'USB'}):
            with self.assertRaises(ValueError):
                identify(self.approved | change, self.sys, '1:2', '2:5')
        with self.assertRaises(ValueError):
            identify(self.approved, self.sys, '2:5', '2:5')
        (self.selected / 'removable').write_text('0')
        with self.assertRaises(ValueError):
            identify(self.approved, self.sys, '1:2', '2:5')

    def test_sqlite_preflight_leaves_no_database_or_sidecars(self):
        directory = self.sys / 'test-only'
        directory.mkdir(mode=0o700)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            _probe(directory, fd)
        finally:
            os.close(fd)
        self.assertEqual(list(directory.iterdir()), [])

    def test_explicit_usb_does_not_fall_back_to_a_card(self):
        self.disk('7:1', 'usb-port', 'test-serial', usb=True)
        usb = self.approved | {'kind': 'USB', 'slot': 'devices/usb-port',
                               'media_sha256': hashlib.sha256(b'test-serial').hexdigest()}
        self.assertEqual(identify(usb, self.sys, '1:2', '7:1'), 'devices/usb-port')
        with self.assertRaises(ValueError):
            identify(usb, self.sys, '1:2', '2:5')

    def test_reject_alias_shared_tree_root_mount_shadowing_bind_and_readonly(self):
        path = Path('/media/bench')
        self.assertEqual(mount_tree(TABLE, path), ('1:2', '2:5', 11))
        for invalid in (ROOT, TABLE.replace('/media/bench', '/media/other'),
                        TABLE.replace('2:5 / ', '2:5 /sub '), TABLE.replace('2:5', '1:2'),
                        TABLE.replace('rw -', 'ro -'), TABLE.replace('rw -', 'rw shared:1 -'),
                        TABLE + '\n12 10 2:5 / /elsewhere rw - ext4 /dev/other rw',
                        TABLE + '\n12 11 7:1 / /media/bench/lib rw - ext4 /dev/other rw',
                        TABLE + '\n12 10 7:1 / /media/bench rw - ext4 /dev/other rw'):
            with self.subTest(table=invalid), self.assertRaises(ValueError):
                mount_tree(invalid, path)
