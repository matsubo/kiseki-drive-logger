# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Build the runtime for the aarch64 handheld: Python, pygame-ce and the Bluetooth packages, from official builds alone.

    uv run --no-project --python 3.14.11 python -B deploy/rocknix/runtime.py <cache folder> <new .squashfs>

Every input is pinned below by its SHA-256 and mksquashfs by its version, so the same image comes out anywhere.
deploy/rocknix/runtime names it, its SHA-256 and its size: a release runs on that one and no other. After a change here
build it, write what this prints there, and publish both.

An image rather than 1,500 files, as PortMaster has its runtimes: it is received, checked and copied by hand as one
file, needs no executable bits and no links from the card, and works from a card that is mounted noexec. gzip: the
older kernels of other handhelds know no zstd.

SDL2: pygame-ce's wheel brings its own and is linked to it. KISEKI.sh has SDL_DYNAMIC_API hand every call on to the
system's SDL2, which knows the handheld's display (as PortMaster wants it too); the wheel's own is what is left where
the system has none.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import unquote
from urllib.request import urlopen
import zipfile

from deploy import HERE, bytecode, sha256
from dm_update import SITE


PYTHON, MKSQUASHFS = '3.14.11', '4.7.5'
_PBS = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.14.11%2B20261215-'
_PYPI, _RAW = 'https://files.pythonhosted.org/packages/', 'https://raw.githubusercontent.com/'
INTERPRETER = (_PBS + 'aarch64-unknown-linux-gnu-install_only_stripped.tar.gz',
               '0d5e1d3b73331d78d11d2d8653f20fb6efb1ac2fac62845cd7fdd87dc2da2758')
WHEELS = (
    (_PYPI + '2e/f3/4f90a0b5e86635d741111084eaa4d4c65fcab2f461edb8c9efa502e4c630/'
     'pygame_ce-2.5.8-cp314-cp314-manylinux2014_aarch64.manylinux_2_17_aarch64.whl',
     'bb91d0bb0b5e2a4da61910d752769d4580cacffb4b7338cee57c932351c67e7b'),
    (_PYPI + '4d/f4/25642dbebe4d7aff3b36f95eae40c46a31f40b0f30f8c87b057456534ae3/bleak-3.1.0-py3-none-any.whl',
     '3cb08e03039f6e477c276252540416b287d4e3de63a86732780ff93a2f6e73ef'),
    (_PYPI + 'f5/4c/cdb494b0aadaf99c970f6baca4a3156506b6ffe9a6061ea2c725b214fea5/dbus_fast-5.2.0-cp314-cp314-'
     'manylinux2014_aarch64.manylinux_2_17_aarch64.manylinux_2_28_aarch64.whl',
     '0a772708d25c11e980642781f603882e3dc51b5767be19075ffc5a484c4d3411'),
)
# Whose licences the archives above do not hold: the libraries inside the interpreter, and those of pygame-ce's wheel.
PYTHON_LICENCES = (_PBS + 'aarch64-unknown-linux-gnu-pgo%2Blto-full.tar.zst',
                   'b1fb2a3a790f5d191f94ba59b0a7b53409058e9d87c566d909d3d5104a389bdd')
# What lies on the site beside the image: the source of what is under the LGPL 2.1, and how it was built. SDL2_mixer, which plays the
# warnings, is linked to fluidsynth, mpg123 and libsndfile; the versions are those of pygame-ce's own recipe.
SOURCES = json.loads((HERE / 'sources.json').read_text())
PYGAME_SOURCE = SOURCES[0]['url'], SOURCES[0]['file'][:64]
LICENCES = {
    'harfbuzz': (_RAW + 'harfbuzz/harfbuzz/14.3.0/COPYING',
                 'ba8f810f2455c2f08e2d56bb49b72f37fcf68f1f4fade38977cfd7372050ad64'),
    'brotli': (_RAW + 'google/brotli/v1.2.0/LICENSE', '3d180008e36922a4e8daec11c34c7af264fed5962d07924aea928c38e8663c94'),
    'sndfile': (_RAW + 'libsndfile/libsndfile/1.2.2/COPYING',
                'ad01ea5cd2755f6048383c8d54c88459cd6fcb17757c5c8892f8c5ea060f6140'),
    'xmp': (_RAW + 'libxmp/libxmp/libxmp-4.7.2/README', 'a5d9bc35899cd1d1ab906649dd779225dd37e70e555443b6d84228b62d73bdc4'),
    'wavpack': (_RAW + 'dbry/WavPack/5.8.1/COPYING', '1703dd391c9b422910287add8483a27d9bead0b0b5ccd6d5017e995a7192b3e2'),
    'sdl2_ttf': (_RAW + 'libsdl-org/SDL_ttf/release-2.24.0/LICENSE.txt',
                 '7826eca0a0f7e591f38dd844e207a200aac81a59b20d8a30c3af8c6282af13e6'),
}
# What the app never loads. _dbm also holds Berkeley DB, whose licence asks for the source of all that uses it.
_LEFT_OUT = re.compile(
    r'(idlelib|tkinter|turtledemo|ensurepip|site-packages|pydoc_data|config-[^/]*|__pycache__|test)/|turtle\.py|.*/tests?/|'
    r'lib-dynload/(_tkinter|_dbm|_curses|_curses_panel|readline|_xxtestfuzz|xxsubtype)\.')
# MIDI with ALSA, and the default font: under the LGPL and the GPL.
_NOT_OF_PACKAGES = re.compile(r'pygame/((docs|examples|tests|__pyinstaller|__briefcase)/.*|(pypm|midi)\..*|freesansbold\.ttf)|'
                              r'pygame_ce\.libs/lib(portmidi|asound)-.*|.*\.(pyi|pyx|pxd|c|h)|.*/py\.typed')


def fetched(cache, url, digest):
    """The pinned file, downloaded once."""
    path = cache / f'{digest[:12]}-{unquote(url).rpartition("/")[2]}'
    if not path.exists():
        with urlopen(url, timeout=60) as source, tempfile.NamedTemporaryFile(dir=cache, delete=False) as out:
            shutil.copyfileobj(source, out)
        Path(out.name).rename(path)
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError(f'{path.name} is not the pinned file')
    return path


def collect(cache, root):
    """Everything the archive holds, under `root`."""
    def write(name, data):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    with tarfile.open(fetched(cache, *INTERPRETER)) as source:
        for member in source:
            name = member.name.removeprefix('python/')
            library = name.removeprefix('lib/python3.14/')
            if member.isfile() and (name == 'bin/python3.14' or library != name and not _LEFT_OUT.match(library)):
                write(name, source.extractfile(member).read())
    for url, digest in WHEELS:
        with zipfile.ZipFile(fetched(cache, url, digest)) as wheel:
            for name in wheel.namelist():
                if not name.endswith('/') and not _NOT_OF_PACKAGES.fullmatch(name):
                    write('site/' + name, wheel.read(name))
    for (url, digest), found in ((PYTHON_LICENCES, re.compile(r'python/licenses/(.+)')),
                                 (PYGAME_SOURCE, re.compile(r'pygame_ce-[^/]+/docs/(?:licenses/(.+)|(LGPL\.txt))'))):
        folder = 'python' if found.groups == 1 else 'pygame-ce'
        with tarfile.open(fetched(cache, url, digest)) as source:
            for member in source:
                if member.isfile() and (match := found.fullmatch(member.name)) and 'portmidi' not in member.name:
                    write(f'licenses/{folder}/{match[match.lastindex]}', source.extractfile(member).read())
    for name, (url, digest) in LICENCES.items():
        write(f'licenses/pygame-ce/LICENSE.{name}.txt', fetched(cache, url, digest).read_bytes())
    write('licenses/SOURCES.txt', (
        'KISEKI Drive Logger: the runtime for the handheld. Unchanged files of these official builds, without the parts\n'
        'that the app never loads.\n\n' + ''.join(f'{url}\n  SHA-256 {digest}\n' for url, digest in (INTERPRETER, *WHEELS)) +
        '\npygame-ce, and fluidsynth, mpg123 and libsndfile inside it, are free software under the GNU Lesser General Public\n'
        'License 2.1 (licenses/pygame-ce). Their source and how they were built, from where this image is too:\n\n' + ''.join(
            f'{source["name"]} ({source["licence"]})\n  {SITE}v1/files/{source["file"]}\n' for source in SOURCES)).encode())


def build(cache, output):
    if sys.version.split()[0] != PYTHON:
        raise ValueError(f'Build with Python {PYTHON}: the bytecode of another differs')
    said = subprocess.run(['mksquashfs', '-version'], capture_output=True, text=True).stdout
    if f'version {MKSQUASHFS}' not in said.partition('\n')[0]:
        raise ValueError(f'Build with mksquashfs {MKSQUASHFS}: the image of another may differ')
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root, compiled = Path(folder).resolve() / 'root', Path(folder).resolve() / 'compiled'
        collect(cache, root)
        files = {path.relative_to(root).as_posix(): path for path in root.rglob('*') if path.is_file()}
        # Unchecked: nothing edits these files, and no start has to read their sources.
        for name, path in bytecode(files, compiled, checked=False).items():
            (root / name).parent.mkdir(exist_ok=True)
            path.rename(root / name)
        for path in (root, *root.rglob('*')):
            path.chmod(0o755 if path.is_dir() or path == root / 'bin/python3.14' else 0o644)
        image = Path(folder) / 'image'
        subprocess.run(['mksquashfs', root, image, '-noappend', '-quiet', '-no-progress', '-comp', 'gzip', '-all-root',
                        '-no-xattrs', '-mkfs-time', '0', '-all-time', '0'], check=True,
                       env={key: value for key, value in os.environ.items() if key != 'SOURCE_DATE_EPOCH'})
        with output.open('xb') as out, image.open('rb') as source:
            shutil.copyfileobj(source, out)
    return f'{sha256(output)} {output.stat().st_size}'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('cache', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(build(args.cache, args.output))
