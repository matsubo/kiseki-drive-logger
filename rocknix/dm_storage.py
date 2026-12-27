# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""ROCKNIX mounts: identify the card by physical host, never by mmcblk numbering."""
import os
from pathlib import Path
import re


MOUNTINFO = Path('/proc/self/mountinfo')
BLOCK = Path('/sys/dev/block')
TF1 = Path('/storage')
TF2 = Path('/storage/games-external')


def _slot(number):
    node = (BLOCK / number).resolve(strict=True)
    if re.fullmatch(r'mmcblk\d+p\d+', node.name):
        node = node.parent
    if not re.fullmatch(r'mmcblk\d+', node.name) or node.parent.name != 'block':
        return None
    card = node.parent.parent
    host = card.parent
    if host.parent.name != 'mmc_host' or (card / 'type').read_text().strip() != 'SD':
        return None
    return host.name, host.parent.parent.name


def destination(index):
    """Return (folder, st_dev), or disable writes entirely until the next selection."""
    if index == 0:
        mount = Path(os.environ.get('KISEKI_TF2_ROOT') or TF2)
        slot = ('mmc1', '4022000.mmc')
    elif index == 1:
        mount = TF1
        slot = ('mmc0', '4020000.mmc')
    else:
        return None, None
    try:
        for line in MOUNTINFO.read_text().splitlines():
            fields = line.split()
            if len(fields) < 10 or fields[3] != '/' or 'rw' not in fields[5].split(','):
                continue
            path = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4])
            if path != str(mount) or _slot(fields[2]) != slot:
                continue
            dev = mount.stat().st_dev
            if fields[2] != f'{os.major(dev)}:{os.minor(dev)}':
                continue
            folder = mount / 'drive-logs'
            if folder.is_symlink() or (folder.exists() and folder.stat().st_dev != dev):
                continue
            return folder, dev
    except (OSError, UnicodeError):
        pass
    return None, None
