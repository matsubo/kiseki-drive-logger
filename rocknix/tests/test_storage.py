# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dm_storage import destination


class StorageTests(unittest.TestCase):
    def setUp(self):
        disk = tempfile.TemporaryDirectory()
        self.addCleanup(disk.cleanup)
        root = Path(disk.name).resolve()
        self.mount = root / 'games external'
        self.mount.mkdir()
        self.table = root / 'mountinfo'
        self.sys = root / 'sys/dev/block'
        self.sys.mkdir(parents=True)
        device = root.stat().st_dev
        self.number = f'{os.major(device)}:{os.minor(device)}'
        path = str(self.mount).replace(' ', r'\040')
        self.line = f'23 1 {self.number} / {path} rw - ext4 /dev/mmcblk2p1 rw\n'
        self.table.write_text(self.line)
        self.enterContext(patch('dm_storage.MOUNTINFO', self.table))
        self.enterContext(patch('dm_storage.BLOCK', self.sys))
        self.enterContext(patch.dict(os.environ, KISEKI_TF2_ROOT=str(self.mount)))

    def slot(self, host, controller, kind):
        card = self.sys.parent / controller / 'mmc_host' / host / f'{host}:0001'
        partition = card / 'block/mmcblk2/mmcblk2p1'
        partition.mkdir(parents=True)
        (card / 'type').write_text(kind)
        (self.sys / self.number).symlink_to(partition)

    def test_verified_tf2_rejects_readonly_bind_or_disappeared_mount(self):
        self.slot('mmc1', '4022000.mmc', 'SD')
        self.assertEqual(destination(0), (self.mount / 'drive-logs', self.mount.stat().st_dev))
        for text in (self.line.replace(' rw ', ' ro '), self.line.replace(' / ', ' /roms '), ''):
            self.table.write_text(text)
            self.assertEqual(destination(0), (None, None))
        self.assertFalse((self.mount / 'drive-logs').exists())

    def test_explicit_path_cannot_turn_tf1_into_tf2(self):
        self.slot('mmc0', '4020000.mmc', 'SD')
        self.assertEqual(destination(0), (None, None))
        with patch('dm_storage.TF1', self.mount):
            self.assertEqual(destination(1)[0], self.mount / 'drive-logs')

    def test_sdio_is_not_a_memory_card(self):
        self.slot('mmc1', '4022000.mmc', 'SDIO')
        self.assertEqual(destination(0), (None, None))
