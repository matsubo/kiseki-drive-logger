# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Fail-closed Linux bench destination. No mount, media selection or directory creation.

The command runs in a dedicated process: the Landlock policy is irreversible.
"""

from contextlib import closing, contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import sys
import tempfile


_DENIED = 'unapproved bench storage'


def _require(ok):
    if not ok:
        raise ValueError(_DENIED)


def mount_tree(table, mount, *, private=True):
    """Require a single direct, whole-filesystem mount and a private parent chain."""
    rows = {}
    devices = []
    for line in table.splitlines():
        fields = line.split()
        _require(len(fields) >= 10 and '-' in fields[6:])
        path = Path(re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4]))
        devices.append(fields[2])
        _require(not path.is_relative_to(mount) or path == mount)
        if path in mount.parents or path == mount:
            _require(path not in rows and fields[3] == '/')
            if private:
                _require(not any(opt.startswith(('shared:', 'master:', 'propagate_from:'))
                                 for opt in fields[6:fields.index('-')]))
            rows[path] = fields
    _require(mount != Path('/') and mount in rows and Path('/') in rows)
    target = rows[mount]
    _require(devices.count(target[2]) == 1 and target[2] != rows[Path('/')][2])
    _require('rw' in target[5].split(',') and 'rw' in target[-1].split(','))
    hierarchy = [rows[p] for p in (mount, *mount.parents) if p in rows]
    for child, parent in zip(hierarchy, hierarchy[1:]):
        _require(child[1] == parent[0])
    return rows[Path('/')][2], target[2], int(target[0])


def _read(path):
    return path.read_text(encoding='ascii').strip()


def _disk(sysfs, number):
    part = (sysfs / 'dev/block' / number).resolve(strict=True)
    _require(part.is_relative_to(sysfs / 'devices') and (part / 'partition').is_file())
    disk = part.parent
    card = (disk / 'device').resolve(strict=True)
    _require(disk.is_relative_to(card) and card.is_relative_to(sysfs / 'devices'))
    return disk, card, int(_read(part / 'partition'))


def _mmc_slot(card):
    _require(card.parent.parent.name == 'mmc_host' and _read(card / 'type') in ('SD', 'MMC'))
    return card.parent.parent.parent


def identify(config, sysfs, root, target):
    """Root must itself identify the approved TF1 slot, never an overlay or a guessed mmc index."""
    boot, boot_card, _ = _disk(sysfs, root)
    boot_slot = _mmc_slot(boot_card)
    _require(str(boot_slot.relative_to(sysfs)) == config['tf1_slot'])
    disk, card, partition = _disk(sysfs, target)
    _require(disk != boot and _read(disk / 'removable') == '1')
    _require(type(config['partition']) is int and partition == config['partition'])
    if config['kind'] == 'TF2':
        slot = _mmc_slot(card)
        token = _read(card / 'cid').lower()
        _require(_read(card / 'type') == 'SD' and re.fullmatch('[a-f0-9]{32}', token))
        _require(token != _read(boot_card / 'cid').lower())
    else:
        _require(config['kind'] == 'USB')
        slot = next((p for p in card.parents if p.is_relative_to(sysfs / 'devices')
                     and (p / 'idVendor').is_file() and (p / 'idProduct').is_file()), None)
        _require(slot is not None)
        token = _read(slot / 'serial')
    physical = str(slot.relative_to(sysfs))
    _require(slot != boot_slot and physical == config['slot'] and token
             and hashlib.sha256(token.encode('ascii')).hexdigest() == config['media_sha256'])
    return physical


def _confine(fd):
    """Landlock ABI 3+ gates creation, modification and truncation, including SQLite sidecars."""
    _require(os.uname().machine in ('aarch64', 'x86_64'))
    status = dict(line.split(':', 1) for line in _read(Path('/proc/self/status')).splitlines() if ':' in line)
    _require(status.get('NoNewPrivs', '').strip() == '1')
    _require(all(int(status.get(k, '-1'), 16) == 0 for k in ('CapPrm', 'CapEff', 'CapAmb')))
    # Linux UAPI: landlock_create_ruleset, landlock_add_rule, landlock_restrict_self.
    syscall = ctypes.CDLL(None).syscall
    syscall.restype = ctypes.c_long
    _require(syscall(444, None, 0, 1) >= 3)
    write, remove_file, make_reg, truncate = 1 << 1, 1 << 5, 1 << 8, 1 << 14
    handled = write | sum(1 << bit for bit in range(4, 15))
    rules = syscall(444, struct.pack('=Q', handled), 8, 0)
    _require(rules >= 0)
    try:
        allowed = write | remove_file | make_reg | truncate
        _require(syscall(445, rules, 1, struct.pack('=Qi', allowed, fd), 0) == 0)
        _require(syscall(446, rules, 0) == 0)
    finally:
        os.close(rules)


def _probe(root, directory_fd):
    free = os.fstatvfs(directory_fd)
    _require(free.f_bavail * free.f_frsize >= 100 * 1024**2)
    with tempfile.NamedTemporaryFile(dir=root) as probe:
        with closing(sqlite3.connect(probe.name, timeout=0)) as db:
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute('PRAGMA synchronous=FULL')
            _require(db.execute('PRAGMA journal_mode=WAL').fetchone()[0] == 'wal')
            db.execute('CREATE TABLE probe(n)')
            db.execute('BEGIN IMMEDIATE')
            with closing(sqlite3.connect(probe.name, timeout=0)) as second:
                try:
                    second.execute('BEGIN IMMEDIATE')
                except sqlite3.OperationalError as exc:
                    _require(exc.sqlite_errorcode == sqlite3.SQLITE_BUSY)
                else:
                    raise ValueError(_DENIED)
            db.execute('INSERT INTO probe VALUES (1)')
            db.commit()
            _require(db.execute('SELECT n FROM probe').fetchone() == (1,))
        os.fsync(probe.fileno())
    os.fsync(directory_fd)


@contextmanager
def approved_directory(config):
    keys = {'path', 'kind', 'slot', 'tf1_slot', 'partition', 'media_sha256', 'library_id'}
    _require(isinstance(config, dict) and config.keys() == keys)
    _require(all(isinstance(config[key], str) and config[key] for key in keys - {'partition'}))
    _require(sys.platform == 'linux' and os.geteuid() != 0 and os.getuid() == os.geteuid())
    root = Path(config['path'])
    _require(root.is_absolute() and str(root) == config['path'] and root.resolve(strict=True) == root)
    mount = root.parent
    for parent in root.parents:
        info = parent.lstat()
        _require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
    info = root.lstat()
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700)
    current = Path('/proc/self/mountinfo').read_text()
    boot, number, mount_id = mount_tree(current, mount)
    # An independent, unambiguous host mount must predate the isolated namespace.
    host_boot, host_number, host_mount_id = mount_tree(Path('/proc/1/mountinfo').read_text(), mount, private=False)
    _require((boot, number) == (host_boot, host_number) and mount_id != host_mount_id)
    identify(config, Path('/sys'), boot, number)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        _require(os.path.samestat(opened, info) and f'{os.major(opened.st_dev)}:{os.minor(opened.st_dev)}' == number)
        _require(f'mnt_id:\t{mount_id}' in _read(Path(f'/proc/self/fdinfo/{fd}')).splitlines())
        marker = root / '.bench-id'
        marker_info = marker.lstat()
        _require(stat.S_ISREG(marker_info.st_mode) and marker_info.st_nlink == 1
                 and marker_info.st_uid == os.geteuid() and not marker_info.st_mode & 0o077
                 and marker_info.st_size <= 65 and re.fullmatch('[a-zA-Z0-9_-]{16,64}', config['library_id'])
                 and _read(marker) == config['library_id'])
        _confine(fd)
        try:
            _probe(root, fd)
        except sqlite3.Error as exc:
            raise ValueError(_DENIED) from exc

        def check():
            _require(mount_tree(Path('/proc/self/mountinfo').read_text(), mount) == (boot, number, mount_id))
            identify(config, Path('/sys'), boot, number)
            _require(os.path.samestat(marker.lstat(), marker_info) and _read(marker) == config['library_id'])

        check()
        yield root, (opened.st_dev, opened.st_ino), check
        check()
        os.fsync(fd)
    finally:
        os.close(fd)
