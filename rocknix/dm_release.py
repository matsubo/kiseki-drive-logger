# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The releases on the card, as the starter (deploy/rocknix/start.sh), the app, the first installation and target.py
share them.

    version.1, version.2      one line, twice: State below. Never renamed, so that it is safe on FAT and exFAT too
    releases/<name>/          a release: the folder `kiseki` of its ZIP
    runtimes/<SHA-256>.squashfs   Python with its packages, named by a release's own file `runtime`
    started                   '-' at every start, and the name of the release once it draws
    leaving                   the app has handed over: it is not to be started again

A release is named by the SHA-256 of its list of files (MANIFEST), so that it has the same name unzipped by hand.
Standard library only, and no import of the app: target.py sends this file ahead of itself.
"""
from dataclasses import dataclass, replace as changed
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
import zlib


NAME = re.compile('[0-9a-f]{64}')
MANIFEST, FOLDER, ENTRY = 'files.sha256', 'kiseki/', 'KISEKI.sh'
# PortMaster writes into this file as it installs: not part of the release.
OUTSIDE = (MANIFEST, 'port.json')
MOUNTED = '/run/kiseki-'  # Where KISEKI.sh mounts a runtime: this and the first 12 of its name.
TRIES, NONE = 2, '-'
KEPT = 3  # Releases on the card, the running one and the one before among them.
APP = ('KISEKI.sh', 'start.sh', 'rocknix/drive_mode_ui.py', 'src/glt/__init__.py')
MOST_FILES, LARGEST = 2000, 50 << 20  # Of an archive, unpacked.


class Broken(ValueError):
    """An archive or folder that is not whole ('damaged'), or holds what no release does ('contents')."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def private(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077,
            'Unprotected application directory')
    return path


def sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace(stage, path, data, mode, *, new=False):
    """`path` whole or not at all. Staged outside world-writable folders, on the same card. ext4 only: elsewhere a cut
    can lose both, which is why the state is not kept so."""
    with tempfile.NamedTemporaryFile(dir=stage, prefix='.kiseki-', delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            if new:
                os.link(tmp, path)  # Atomic no-clobber for existing settings and selectors.
            else:
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    sync(path.parent)


def digest_of(stream):
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def sha256(path):
    with path.open('rb') as stream:
        return digest_of(stream)


def same(path, digest):
    """Whether the file is there and as it should be."""
    try:
        return sha256(path) == digest
    except OSError:
        return False


def listed(manifest):
    """{file: SHA-256} of a MANIFEST, as sha256sum writes it."""
    files = {}
    for line in manifest.decode('ascii').splitlines():
        digest, _, name = line.partition('  ')
        if not NAME.fullmatch(digest) or not _plain(name) or name in files:
            raise Broken('contents', 'Invalid list of files')
        files[name] = digest
    if not all(name in files for name in APP):
        raise Broken('contents', 'Incomplete release')
    return files


def named_runtime(data):
    """(SHA-256, size) in a release's file `runtime`."""
    digest, _, size = data.decode('ascii').strip().partition(' ')
    require(NAME.fullmatch(digest) and size.isdecimal(), 'Unexpected runtime name')
    return digest, int(size)


def _plain(name):
    """Whether it names a file under the folder it is unpacked into, on any system."""
    return bool(name) and name.isprintable() and not set(name) & set('\\:') and all(
        part not in ('', '.', '..') for part in name.split('/'))


class Package:
    """The ZIP of a release, checked as a whole before anything of it is written."""

    def __init__(self, stream):
        try:
            self.zip = zipfile.ZipFile(stream)
            infos = self.zip.infolist()
            names = {info.filename for info in infos}
            folders = {name.rpartition('/')[0] for name in names}
            folders |= {folder[:at] for folder in folders for at, char in enumerate(folder) if char == '/'}
            if not (len(names) == len(infos) <= MOST_FILES and sum(info.file_size for info in infos) <= LARGEST
                    and not names & folders and all(
                        _plain(info.filename) and stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG)
                        and not info.flag_bits & 1 and (info.filename == ENTRY or info.filename.startswith(FOLDER))
                        for info in infos)):
                raise Broken('contents', 'Invalid release archive member')
            manifest = self.zip.read(FOLDER + MANIFEST)
            self.files = listed(manifest)
            if {FOLDER + name for name in (*self.files, *OUTSIDE)} | {ENTRY} != names:
                raise Broken('contents', 'Files beside the list')
        except (zipfile.BadZipFile, EOFError, zlib.error, UnicodeError) as exc:
            raise Broken('damaged', 'Damaged release archive') from exc
        except (KeyError, NotImplementedError) as exc:
            raise Broken('contents', 'Not a release') from exc
        self.name, self.manifest = hashlib.sha256(manifest).hexdigest(), manifest

    def read(self, name):
        try:
            return self.zip.read(FOLDER + name)
        except (zipfile.BadZipFile, EOFError, zlib.error) as exc:
            raise Broken('damaged', 'Damaged release archive') from exc

    @property
    def entry(self):
        """The script for the PORTS menu."""
        return self.zip.read(ENTRY)


class Unzipped:
    """The folder `kiseki` of a ZIP that somebody unzipped, on a computer or with PortMaster."""

    def __init__(self, folder):
        self.folder, self.manifest = folder, (folder / MANIFEST).read_bytes()
        self.files, self.name = listed(self.manifest), hashlib.sha256(self.manifest).hexdigest()

    def read(self, name):
        try:
            return (self.folder / name).read_bytes()
        except FileNotFoundError as exc:
            raise Broken('damaged', 'A file is missing') from exc


@dataclass(frozen=True)
class State:
    number: int = 0
    now: str = NONE  # The release that is known to start.
    before: str = NONE  # The one before it, to go back to.
    trial: str = NONE  # The one that the starter tries next, with `left` starts.
    left: int = 0
    how: str = NONE  # How the last trial ended: ok, failed or hung, till it was told.
    about: str = NONE  # Of which release.

    def line(self):
        text = f'{self.number} {self.now} {self.before} {self.trial} {self.left} {self.how} {self.about}'
        return f'{text} {hashlib.sha256(text.encode()).hexdigest()}'.ljust(511).encode() + b'\n'

    @classmethod
    def read(cls, data):
        """The state of one of the two files, or None: cut off as it was written."""
        try:
            number, now, before, trial, left, how, about, _ = data.decode('ascii').split()
            state = cls(int(number), now, before, trial, int(left), how, about)
        except ValueError:
            return None
        return state if state.line() == data else None


class Home:
    """The folder the releases are in. Nobody else changes it meanwhile: the starter waits for the app, and target.py
    takes both of their locks."""

    def __init__(self, folder):
        self.folder = folder
        self.releases, self.runtimes = folder / 'releases', folder / 'runtimes'

    def _slots(self):
        found = []
        for name in ('version.1', 'version.2'):
            try:
                state = State.read((self.folder / name).read_bytes())
            except FileNotFoundError:
                state = None
            found.append((state.number if state else -1, name, state))
        return sorted(found, key=lambda slot: slot[0])

    @property
    def state(self):
        """The newest whole one, or None before the first installation (and up to 0.8.6)."""
        return self._slots()[1][2]

    def save(self, **values):
        """Over the older of the two, in place. A cut leaves the newer one as it is."""
        (_, older, _), (number, _, state) = self._slots()
        path = self.folder / older
        there = path.exists()
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.pwrite(fd, changed(state or State(), number=number + 1, **values).line(), 0)
            os.fsync(fd)
        finally:
            os.close(fd)
        if not there:
            sync(self.folder)

    def runtime_of(self, name):
        """The SHA-256 of the runtime that a release names, or None: it runs on the system's Python, as up to 0.8.6."""
        try:
            return named_runtime((self.releases / name / 'runtime').read_bytes())[0]
        except FileNotFoundError:
            return None

    def image(self, runtime):
        return self.runtimes / f'{runtime}.squashfs'

    def whole(self, name):
        """Whether the release is here with all that it needs."""
        runtime = self.runtime_of(name)
        return all((self.releases / name / file).is_file() for file in APP) and (
            runtime is None or self.image(runtime).is_file())

    def before(self):
        """The release to go back to, or None."""
        state = self.state
        return state.before if state and state.before != NONE and self.whole(state.before) else None

    @property
    def needed(self):
        """The releases that the state names, and their runtimes."""
        state = self.state or State()
        releases = {name for name in (state.now, state.before, state.trial) if name != NONE}
        return releases, {self.runtime_of(name) for name in releases} - {None}

    def put(self, package):
        """The files of a Package or an Unzipped folder as a release. Nothing names it yet, so a cut only leaves a folder
        that the next time replaces."""
        dest = self.releases / package.name
        if package.name in self.needed[0]:
            return
        self.releases.mkdir(mode=0o700, exist_ok=True)
        shutil.rmtree(dest, ignore_errors=True)
        try:
            for name, digest in package.files.items():
                data = package.read(name)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise Broken('damaged', 'A file differs from the list')
                path = dest / name
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                path.write_bytes(data)
            (dest / MANIFEST).write_bytes(package.manifest)
        except BaseException:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        os.sync()  # One wait for all of them.

    def mend(self, package):
        """The files of the release that differ from its list, put back one by one. A cut leaves the rest for the next time."""
        dest = self.releases / package.name
        for name, digest in (*package.files.items(), (MANIFEST, package.name)):
            if same(dest / name, digest):
                continue
            data = package.manifest if name == MANIFEST else package.read(name)
            if hashlib.sha256(data).hexdigest() != digest:
                raise Broken('damaged', 'A file differs from the list')
            (dest / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            replace(self.folder, dest / name, data, 0o600)

    def put_runtime(self, source, runtime, *, move=False):
        """The image `source`, whose SHA-256 was checked, under its name. One that is still mounted under it was damaged."""
        subprocess.run(['umount', '-l', MOUNTED + runtime[:12]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.runtimes.mkdir(mode=0o700, exist_ok=True)
        if move:
            os.replace(source, self.image(runtime))
        else:
            self.image(runtime).unlink(missing_ok=True)  # Never into an image that is mounted.
            shutil.copyfile(source, self.image(runtime))
        os.sync()

    def begin(self, name):
        """From here on the starter tries `name`, and goes back to the running release by itself."""
        require(self.state and name != self.state.now and self.whole(name), 'Release missing')
        self.save(trial=name, left=TRIES)
        (self.folder / 'leaving').touch()

    def started(self, name):
        """The release draws. The starter waits for this. In place: with the card full too."""
        fd = os.open(self.folder / 'started', os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, (name + '\n').encode())
        finally:
            os.close(fd)

    def told(self):
        self.save(how=NONE, about=NONE)

    def tidy(self):
        """Only KEPT releases, the newest beside the ones in use, and the runtimes that they name. Also what the link
        `current` selects: the way back to before 0.9.0 (deploy/rocknix/target.py)."""
        for path in self.folder.glob('.kiseki-*'):  # Of a replace() that the power cut off.
            path.unlink(missing_ok=True)
        releases, _ = self.needed
        linked = (self.folder / 'current').resolve().name
        rest = sorted((path for path in self.releases.iterdir() if path.name not in releases | {linked}),
                      key=lambda path: path.stat().st_mtime, reverse=True)
        for path in rest[max(0, KEPT - len(releases)):]:
            shutil.rmtree(path, ignore_errors=True)
        if self.runtimes.is_dir():
            named = {self.runtime_of(path.name) for path in self.releases.iterdir()}
            for path in self.runtimes.iterdir():
                if path.stem not in named:
                    path.unlink(missing_ok=True)
