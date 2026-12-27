# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Every state in which a power cut can leave a folder while something changes it, for the tests.

ext4 commits names in their order, but the contents of a file only for certain once it is synced. So after a cut
there is any state between the last sync and now, and any file that was not synced may be there with nothing or half of
it in it. Each change is recorded before and after; Recorder.states() gives them all, each also with those files cut.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch


def files(root):
    return {path.relative_to(root).as_posix(): path for path in root.rglob('*')
            if path.is_file() and not path.is_symlink()}


class Recorder:
    """Copies of `folder`, taken around every change, under `copies`."""

    def __init__(self, folder, copies):
        """What is in the folder now counts as synced. `copies` there already: another process goes on with it."""
        self.folder, self.copies, self.clean = folder, copies, {}
        self._note = copies / 'clean.json'
        if copies.exists():
            self.clean = {int(inode): bytes.fromhex(data) for inode, data in json.loads(self._note.read_text()).items()}
        else:
            copies.mkdir()
            self.synced()

    @property
    def count(self):
        return len(list(self.copies.glob('*.op')))

    def take(self, op):
        copy = self.copies / f'{self.count:04}'
        subprocess.run(['cp', '-a', self.folder, copy], check=True)  # With its links as links.
        dirty = [name for name, path in files(self.folder).items() if self.clean.get(path.stat().st_ino) != path.read_bytes()]
        copy.with_suffix('.op').write_text('\n'.join([op, *dirty]))

    def synced(self, inode=None):
        """The contents of one file, or of all."""
        self.clean |= {path.stat().st_ino: path.read_bytes() for path in files(self.folder).values()
                       if inode in (None, path.stat().st_ino)}
        self._note.write_text(json.dumps({key: data.hex() for key, data in self.clean.items()}))

    def states(self, into):
        """(what was being done, a fresh copy of the state) for each, one at a time in `into`."""
        seen = set()
        for copy in sorted(path for path in self.copies.iterdir() if path.is_dir()):
            op, *dirty = copy.with_suffix('.op').read_text().split('\n')
            for cut in (None, 0, 2) if dirty else (None,):
                shutil.rmtree(into, ignore_errors=True)
                subprocess.run(['cp', '-a', copy, into], check=True)
                for name in dirty if cut is not None else ():
                    data = (into / name).read_bytes()
                    (into / name).write_bytes(data[:len(data) // cut] if cut else b'')
                state = tuple(sorted((path.relative_to(into).as_posix(), os.readlink(path) if path.is_symlink() else
                                      path.read_bytes() if path.is_file() else None) for path in into.rglob('*')))
                if state not in seen:
                    seen.add(state)
                    yield f'{op}{", unsynced files cut" if cut is not None else ""}', into

    @contextmanager
    def python(self):
        """Around every call of this process that changes names or syncs."""
        def watched(name):
            real = getattr(os, name)

            def call(*args, **kwargs):
                self.take(f'before {name}')
                inode = os.fstat(args[0]).st_ino if name == 'fsync' else None
                result = real(*args, **kwargs)
                if name in ('fsync', 'sync'):
                    self.synced(inode)
                self.take(f'after {name}')
                return result
            return patch.object(os, name, call)

        patches = [watched(name) for name in ('fsync', 'sync', 'replace', 'rename', 'symlink', 'link', 'unlink', 'mkdir',
                                              'rmdir')]
        for one in patches:
            one.start()
        try:
            yield self
        finally:
            for one in patches:
                one.stop()

    def tool(self, name, args, run):
        """One command of a shell script."""
        self.take(f'before {name} {" ".join(args)}')
        inodes = [(self.folder / arg).stat().st_ino for arg in args if name == 'sync' and (self.folder / arg).is_file()]
        code = run()
        for inode in inodes:
            self.synced(inode)
        self.take(f'after {name} {" ".join(args)}')
        return code


if __name__ == '__main__':  # A tool of start.sh: <folder> <copies> <the real tool> <its name> <its arguments>.
    folder, copies, real, name, *args = sys.argv[1:]
    raise SystemExit(Recorder(Path(folder), Path(copies)).tool(
        name, args, lambda: subprocess.run([real, *args]).returncode))
