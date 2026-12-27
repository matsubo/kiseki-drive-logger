# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Releases of this commit to try the update on one's own handheld, before anybody gets it.

    uv run --no-project --python 3.14.11 python -B deploy/rocknix/trial.py http://HOST:18080/ OUT --runtime IMAGE

They ask that address and know only two keys that are made here and thrown away. OUT gets
  start.zip   this version, to be installed by deploy.py
  good/       a site that offers the next version
  broken/     a site that offers the one after it, which ends before it draws
  foreign/    the same, signed with a key that no release knows
"""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from deploy import HERE, build
import publish


def replaced(path, old, new):
    text = path.read_text()
    publish.require(old in text, f'{path.name} has changed: this script does not fit it')
    path.write_text(text.replace(old, new))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('site', help='where the handheld will find one of the three sites, with a / at the end')
    parser.add_argument('out', type=Path, help='new folder outside the checkout')
    parser.add_argument('--runtime', type=Path, required=True, help='the image that deploy/rocknix/runtime names')
    args = parser.parse_args()
    publish.require(re.fullmatch(r'https?://[\w.:-]+/', args.site), 'Expected an address like http://HOST:18080/')
    del publish.PRIVATE['network address']  # That one: nobody else gets these releases.
    args.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder).resolve()
        tree, foreign = folder / 'tree', folder / 'foreign'
        tree.mkdir()
        foreign.mkdir()
        packed = subprocess.run(['git', '-C', HERE.parents[1], 'archive', '--format=tar', 'HEAD'], check=True, capture_output=True)
        subprocess.run(['tar', '-x', '-C', tree], input=packed.stdout, check=True)
        replaced(tree / 'rocknix/dm_update.py', f"SITE = '{publish.dm_update.SITE}'", f"SITE = '{args.site}'")
        (tree / 'deploy/rocknix/sources.json').unlink()  # Nobody else gets the image from here.
        (key, _), _ = publish.make_keys(folder / 'keys', tree / 'rocknix')
        about = tree / publish.VERSION
        version = publish.about_of(about.read_text()).version
        print(build(tree, args.out / 'start.zip'), 'start.zip', version)
        for site in ('good', 'broken'):
            stem, last = re.fullmatch(r'(.*\.)(\d+)', version).groups()
            replaced(about, f"'{version}'", f"'{stem}{int(last) + 1}'")
            version = f'{stem}{int(last) + 1}'
            if site == 'broken':
                replaced(tree / 'rocknix/dm_splash.py', '\nimport pygame', '\nraise SystemExit(7)\nimport pygame')
            print(build(tree, folder / f'{site}.zip'), site, version)
            publish.release(folder / f'{site}.zip', tree, args.runtime, key, args.out / site)
            for image in (args.out / site).glob('v1/files/*.squashfs'):
                image.unlink()  # It comes with the installation: no version here names another.
        shutil.copytree(args.out / 'broken', args.out / 'foreign')
        (key, _), _ = publish.make_keys(foreign / 'keys', foreign)
        described = args.out / 'foreign/v1/stable.json'
        subprocess.run([publish.openssl(), 'pkeyutl', '-sign', '-inkey', key, '-rawin', '-in', described, '-out', f'{described}.sig'], check=True)
        print('foreign', version)


if __name__ == '__main__':
    main()
