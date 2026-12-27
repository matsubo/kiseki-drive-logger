# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""ROCKNIX target half of deploy.py. No launch, stop, recording, radio or network operations."""

import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile

from dm_release import NAME, NONE, Home, Package, digest_of, private, replace, require, sync


BOOT = {'global.bootgame.cmd': '/usr/bin/bash "/storage/kiseki/start.sh"',
        'global.bootgame.path': '/storage/kiseki/start.sh'}
LEGACY_SHA = 'a9d995cfdf1d7d24963b2324c064ff32fcd46f2e1e4e88e02e5ede3669b16882'
DRIVE = 'Drive Mode.sh'
DEMO = 'Drive Mode Demo.sh'


def read(path, forbidden=0o022):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        s = os.fstat(stream.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid == os.geteuid() and s.st_nlink == 1
                and not s.st_mode & forbidden, 'Unsafe launcher or configuration file')
        return stream.read(), stat.S_IMODE(s.st_mode)


def boot_settings(data, values):
    """Retain unrelated settings byte-for-byte. Back up only the two boot keys."""
    found = {}
    lines = data.splitlines(keepends=True)
    for i, line in enumerate(lines):
        key, sep, value = line.rstrip(b'\r\n').partition(b'=')
        if not sep or key.strip() not in (b'global.bootgame.cmd', b'global.bootgame.path'):
            continue
        name = key.decode().strip()
        require(name not in found, 'Ambiguous boot configuration')
        found[name] = value.decode()
        lines[i] = key + b'=' + values[name].encode() + line[len(key) + 1 + len(value):]
    require(found.keys() == BOOT.keys(), 'Expected both existing boot settings')
    return found, b''.join(lines)


class Layout:
    def __init__(self, storage):
        self.home = storage / 'kiseki'
        self.store = Home(self.home)
        self.starter = self.home / 'start.sh'
        self.config = storage / '.config/kiseki'
        self.legacy = storage / '.config/drive-mode'
        self.cfg = storage / '.config/system/configs/system.cfg'
        self.ports = storage / 'games-internal/roms/ports'

    def port(self, name):
        """(contents, mode) of a script in the PORTS menu, or None. Its mode says nothing of who changed it, so only the
        contents are ever compared: EmulationStation makes executable what it starts, and PortMaster gives 0777."""
        path = self.ports / name
        return read(path, 0) if os.path.lexists(path) else None

    def migrate(self):
        private(self.config)
        for name in ('devices.json', 'settings.json'):
            old, new = self.legacy / name, self.config / name
            if os.path.lexists(new):
                _, mode = read(new)
                require(mode == 0o600, 'Existing native settings are not private')
            elif os.path.lexists(old):
                data, _ = read(old)
                replace(self.home, new, data, 0o600, new=True)

    def start_with(self, text):
        """Replaced whole: the boot runs one starter or the other."""
        replace(self.home, self.starter, text.encode(), 0o700)

    def linked(self):
        """The release that the link `current` selects: how it was up to 0.8.6. From then on nothing changes the link, so
        that the way back to such a release only has to change the boot."""
        path = self.home / 'current'
        if not os.path.lexists(path):
            return None
        folder, _, name = os.readlink(path).partition('/')
        require(folder == 'releases' and NAME.fullmatch(name), 'Unexpected current release pointer')
        return name

    def link(self, name):
        path = self.home / 'current'
        if name is None:
            path.unlink(missing_ok=True)
        else:
            tmp = self.home / ('.current-' + secrets.token_hex(8))
            tmp.symlink_to('releases/' + name)
            os.replace(tmp, path)
        sync(self.home)

    def running(self):
        state = self.store.state
        return state.now if state else self.linked()

    def activate(self, release, entry):
        """`entry`: the script for the PORTS menu, of the same ZIP."""
        state, previous = self.store.state, self.running()
        require(previous != release, 'This release is already selected')
        require(self.store.whole(release), 'Release or its runtime missing')
        self.migrate()
        backup_id = secrets.token_hex(12)
        backup = private(private(self.home / 'backups') / backup_id)
        cfg, cfg_mode = read(self.cfg)
        before, after = boot_settings(cfg, BOOT)
        ports = {'KISEKI.sh': entry, DRIVE: entry}
        # The legacy demo delegates to Drive Mode.sh --mock. Pin that call to its
        # original verified launcher, not the new real receiver or a TF2 overlay.
        if previous is None and os.path.lexists(self.ports / DEMO):
            legacy = self.port(DRIVE)
            require(legacy and hashlib.sha256(legacy[0]).hexdigest() == LEGACY_SHA,
                    'Unrecognized legacy Drive Mode launcher')
            ports[DEMO] = f'#!/bin/bash\nexec /usr/bin/bash "{backup / DRIVE}" --mock\n'.encode()
        old = {name: self.port(name) for name in ports}
        for name, script in old.items():
            if script:
                replace(self.home, backup / name, script[0], 0o600, new=True)
        starter = read(self.starter)[0].decode() if os.path.lexists(self.starter) else None
        kept = {'previous': previous, 'release': release, 'before': state and state.before, 'starter': starter, 'boot': before,
                'ports': {n: [old[n][1] if old[n] else None, v.decode()] for n, v in ports.items()}}
        replace(self.home, backup / 'restore.json', json.dumps(kept).encode(), 0o600, new=True)
        sync(backup.parent)
        print('Private rollback ID:', backup_id, flush=True)
        if previous:
            os.utime(self.home / 'releases' / previous)  # Among the newest: the app does not tidy away what rollback needs.
        try:
            self.start_with((self.home / 'releases' / release / 'start.sh').read_text())
            # From one before 0.9.0 the app has no way back by itself: that one knows nothing of trials.
            self.store.save(now=release, before=previous if previous and self.store.whole(previous) else NONE, trial=NONE, left=0,
                            how=NONE, about=NONE)
            for name, data in ports.items():
                if old[name]:
                    now = self.port(name)
                    require(now and now[0] == old[name][0], 'Launcher changed before activation')
                replace(self.home, self.ports / name, data, 0o700, new=old[name] is None)
            require(read(self.cfg) == (cfg, cfg_mode), 'Boot settings changed before activation')
            replace(self.home, self.cfg, after, cfg_mode)
            require(all((now := self.port(k)) and now[0] == v for k, v in ports.items())
                    and read(self.cfg) == (after, cfg_mode) and self.running() == release,
                    'Activation verification failed')
        except BaseException:
            self.rollback(backup_id, partial=True)
            raise
        return backup_id

    def rollback(self, backup_id, *, partial=False):
        require(re.fullmatch('[0-9a-f]{24}', backup_id), 'Invalid backup ID')
        backup = self.home / 'backups' / backup_id
        kept = json.loads(read(backup / 'restore.json')[0])
        previous, name = (value and value.removeprefix('releases/') for value in (kept['previous'], kept['release']))
        require(self.running() in (name, previous), 'A different release is selected')
        cfg, mode = read(self.cfg)
        active, restored = boot_settings(cfg, kept['boot'])
        require(active == BOOT or active == kept['boot'], 'Boot selection changed since deployment')
        pending = {}
        for name, (old_mode, installed) in kept['ports'].items():
            require(name in ('KISEKI.sh', DRIVE, DEMO), 'Unexpected backup entry')
            now = self.port(name)
            old = (read(backup / name)[0], old_mode) if old_mode is not None else None
            if (now and now[0]) == (old and old[0]):
                continue
            ours = now is not None and now[0] == installed.encode()
            if partial and not ours:
                continue  # Do not overwrite a concurrent, unrelated launcher change.
            require(ours, 'Port changed since deployment')
            pending[self.ports / name] = old
        if cfg != restored:
            replace(self.home, self.cfg, restored, mode)
        for path, old in pending.items():
            if old is None:
                path.unlink()
                sync(path.parent)
            else:
                replace(self.home, path, *old)
        if 'starter' not in kept:  # Of deploy.py up to 0.8.6.
            self.link(previous)
        elif kept['starter'] is None:  # Before that one there was no starter: the link still selects what ran.
            for path in (self.home / 'version.1', self.home / 'version.2', self.starter):
                path.unlink(missing_ok=True)
            sync(self.home)
        else:
            self.store.save(now=previous, before=kept['before'], trial=NONE, left=0, how=NONE, about=NONE)
            self.start_with(kept['starter'])


def received(home, digest, stream, size):
    """`size` bytes of the stream as a file on the card, with the approved SHA-256."""
    require(NAME.fullmatch(digest), 'Expected approved SHA-256')
    out = tempfile.NamedTemporaryFile(dir=home, prefix='.kiseki-')
    while size and (block := stream.read(min(size, 1 << 20))):
        out.write(block)
        size -= len(block)
    out.flush()
    out.seek(0)
    require(not size and digest_of(out) == digest, 'Transfer digest mismatch')
    out.seek(0)
    return out


def preflight(card, installing):
    storage = card.home.parent
    require(Path('/proc/device-tree/model').read_bytes().rstrip(b'\0') == b'Anbernic RG40XX H'
            and os.geteuid() == 0, 'RG40XX H root deployment only')
    for path in (storage, card.cfg.parent, card.ports, card.legacy):
        require(path.resolve(strict=True) == path and path.stat().st_dev == storage.stat().st_dev
                and path.stat().st_uid == 0, 'Expected original internal TF1 layout')
    require((storage / 'roms/ports').samefile(card.ports), 'Internal Ports not mounted; refusing overlay writes')
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            args = path.read_bytes().split(b'\0')
        except (FileNotFoundError, ProcessLookupError):
            continue
        require(not any(a.endswith(b'/drive_mode_ui.py') or a in (b'glt.receivers', b'glt.station') for a in args),
                'Exit the live receiver safely before deployment')
    if not installing:
        return
    require(sys.version_info[:2] == (3, 14) and hasattr(hashlib, 'scrypt'), 'Python runtime unavailable')
    crypto = ctypes.CDLL('libcrypto.so.3')
    for api in ('EVP_aes_256_gcm', 'EVP_CipherInit_ex', 'EVP_CipherUpdate', 'EVP_CipherFinal_ex', 'EVP_CIPHER_CTX_ctrl'):
        require(hasattr(crypto, api), 'Missing OpenSSL EVP support')


def packages(card):
    """What a release without a runtime of its own needs beside the system's Python."""
    for directory in (card.legacy / 'bluetooth/bleak', card.legacy / 'bluetooth/dbus_fast',
                      card.home.parent / '.local/lib/python3.14/site-packages/pygame'):
        require(directory.resolve(strict=True) == directory and directory.is_dir(), 'Missing live dependency')


def main():
    action, digest, *parts = sys.argv[1:]
    os.umask(0o077)
    card = Layout(Path('/storage'))
    preflight(card, action == 'install')
    private(card.home)
    folder = os.open(card.home, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)  # start.sh holds it as long as it runs.
    with open('/run/kiseki-live.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == 'install':
            size, *runtime = parts
            with received(card.home, digest, sys.stdin.buffer, int(size)) as archive:
                package = Package(archive)
                card.store.put(package)
                entry = package.entry
            needed = card.store.runtime_of(package.name)
            if runtime:
                require(runtime[0] == needed, 'This release names another runtime')
                with received(card.home, needed, sys.stdin.buffer, int(runtime[1])) as image:
                    card.store.put_runtime(image.name, needed)
            if needed is None:
                packages(card)
            require(card.store.whole(package.name), f'This release needs the runtime {needed}: give its image with --runtime')
            card.activate(package.name, entry)
        elif action == 'rollback':
            card.rollback(digest)
        else:
            raise ValueError('Unknown operation')
        print('Launcher and autoboot selection updated. No app started or stopped.')


if __name__ == '__main__':
    main()
