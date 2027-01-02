# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The copies of the speed cameras and public roads that a release brings along, renewed from their master, KISEKI Web.

    python -B deploy/rocknix/take_master.py [--fewer] [--from FOLDER]

Before every release. It asks the public API as the app does, checks as the app does, and writes rocknix/cameras*.json,
rocknix/passes.json and rocknix/data.json, or nothing. A handheld refuses a set with clearly fewer cameras than it has:
such a one comes only with a release, and --fewer says that it is meant. Then the numbers on the site and in the README
are to be looked at: the tests tell which.

Handhelds refuse a set with clearly more cameras, too. Such a one goes out with a release before the Web has it: --from
takes it out of a folder that the Web's own `manage.py cameras answers FOLDER` wrote, and --fewer says that it is meant.
"""
import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'rocknix'))
import dm_data  # noqa: E402
from dm_net import opened  # noqa: E402


def kept(folder):
    """`opened` for what the Web will answer, out of a folder: data.json, and a file for each dataset."""
    index = (folder / 'data.json').read_bytes()
    files = {line['url']: folder / f"{line['id']}.json" for line in json.loads(index)['datasets']}

    def opened(url, **headers):
        reply = BytesIO(index if url == dm_data.MASTER + dm_data.INDEX else files[url].read_bytes())
        reply.headers = {}
        return reply
    return opened


def renew(fewer=False, opened=opened):
    """{file name: bytes} for rocknix/, and lines that tell what changed."""
    stop, files, about, told = Event(), {}, {'versions': {}, 'updated': {}}, []
    offers = dm_data.offers(dm_data.get(opened, dm_data.MASTER + dm_data.INDEX, dm_data.LONGEST, stop)[0])
    for kind, names in dm_data.SETS.items():
        if missing := [name for name in names if name not in offers]:
            raise dm_data.Refused(f'{", ".join(missing)}: not offered')
        now = dm_data.released(kind)
        new, content = dm_data.gather(opened, kind, offers, now, stop)
        if not fewer:
            dm_data.judge(kind, content, now, now, stop)
        files |= {dm_data.FILES[name]: data for name, data in new.items()}
        about['versions'] |= {name: offers[name]['version'] for name in names}
        about['updated'][kind] = max(offers[name]['updated_on'] for name in names)
        told += [f'{name}: {len(rows)} entries (before: {len(old)})' for name, rows, old in zip(names, content, now.content)]
        if kind == 'cameras':
            told.append(f'places that warn: {len(dm_data.dm_cameras.join(*content))} (before: {len(now.places)})')
    return files | {dm_data.ABOUT: (json.dumps(about, indent=2) + '\n').encode()}, told


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fewer', action='store_true', help='take a set with clearly fewer or more cameras, too')
    parser.add_argument('--from', dest='folder', type=Path, help='a folder with what the Web will answer, in place of the Web')
    options = parser.parse_args()
    try:
        files, told = renew(options.fewer, kept(options.folder) if options.folder else opened)
    except dm_data.Refused as error:
        raise SystemExit(f'Nothing written: {error}') from None
    for name, data in files.items():
        (dm_data.HERE / name).write_bytes(data)
    print('\n'.join(told))


if __name__ == '__main__':
    main()
