# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The tests that are quick, each module in a process of its own and several at a time. This is what CI runs, and --text.

    python tests/quick.py          the quick ones
    python tests/quick.py --slow   only the others: long layouts, whole drives, replays. By hand, where a change touches them
    python tests/quick.py --text   of those only what measures Japanese text by the handheld's face
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
# Folder of the suite, of its tests in it, PYTHONPATH. The one with the longest module first.
SUITES = (('deploy/rocknix', '.', '../../src:../../rocknix'), ('rocknix', 'tests', '../src:.:tests'), ('.', 'tests', 'src:tests'))
# Half a minute and more each, in need of the handheld's Japanese face (fonts-noto-cjk), or of a machine that is not busy.
SLOW = {f'rocknix/test_{name}.py' for name in ('extras', 'open', 'display', 'pause', 'web_panel', 'stats', 'splash')} | {
    f'./test_{name}.py' for name in ('coach', 'goals', 'lap_session', 'backup', 'library', 'workbench', 'dashboard', 'live', 'station')}
TEXT = {f'rocknix/test_{name}.py' for name in ('display', 'open', 'web_panel')}
ENV = {**os.environ, 'SDL_VIDEODRIVER': 'dummy', 'SDL_AUDIODRIVER': 'dummy', 'PYGAME_HIDE_SUPPORT_PROMPT': '1'}


# The handheld's Japanese face, as site/shots.py fetches it.
FACE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'kiseki-shots/2c76254f-NotoSansCJKsc-Regular.otf'


def faced(folder):
    """Whether the tests measure Japanese text by a face that has it: an installed one, or FACE, lent to them in `folder`."""
    if sys.platform == 'darwin':
        return True
    if shutil.which('fc-list') is None:
        return False
    if 'CJK' in subprocess.run(['fc-list', ':', 'family'], capture_output=True, text=True).stdout:
        return True
    if not FACE.exists():
        return False
    (Path(folder) / 'fonts').mkdir()
    (Path(folder) / 'fonts' / FACE.name).symlink_to(FACE)
    ENV['XDG_DATA_HOME'] = folder
    return True


def run(job):
    folder, tests, path, name = job
    began = time.monotonic()
    done = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', tests, '-p', name], cwd=ROOT / folder,
                          env={**ENV, 'PYTHONPATH': path}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors='replace')
    print(f'{"ok  " if done.returncode == 0 else "FAIL"} {time.monotonic() - began:5.1f} s  {folder}/{name}', flush=True)
    return done


def main():
    with tempfile.TemporaryDirectory() as folder:
        return tested(TEXT if '--text' in sys.argv else SLOW if '--slow' in sys.argv else None, faced(folder))


def tested(only, face):
    """`only`: these modules, or None for all that are not SLOW."""
    if only and not face:
        print('No Noto Sans CJK here. These tests measure Japanese text by it: install it, or run site/shots.py once, which fetches it')
        return True
    jobs = [(folder, tests, path, module.name) for folder, tests, path in SUITES
            for module in sorted((ROOT / folder / tests).glob('test_*.py'))
            if (f'{folder}/{module.name}' in only if only else f'{folder}/{module.name}' not in SLOW)]
    with ThreadPoolExecutor(min(8, os.cpu_count())) as pool:
        failed = [done for done in pool.map(run, jobs) if done.returncode]
    for done in failed:
        print(f'\n{"=" * 20} {done.args[-1]}\n{done.stdout[-12000:]}')
    if not face:
        print('No Noto Sans CJK here: whether Japanese text fits its place was not tested')
    return bool(failed)


if __name__ == '__main__':
    sys.exit(main())
