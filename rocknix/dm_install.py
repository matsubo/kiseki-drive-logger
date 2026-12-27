# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The app out of the folder beside KISEKI.sh in PORTS into its home. deploy/rocknix/port/KISEKI.sh runs this with the
system's Python: at the first start, when that folder holds another release than the last time, and to mend the release
that runs, if it is the same one: only what differs is put back.

    python3 -B rocknix/dm_install.py <the unzipped folder kiseki>

Ends with 0 if start.sh can start, 3 if the runtime is missing and cannot be fetched, 1 with a line on anything else.
Settings, recordings and what the handheld starts by itself are not touched.
"""
import json
import os
from pathlib import Path
import sys

import dm_device
from dm_release import MANIFEST, Home, Unzipped, named_runtime, replace, same
from dm_update import NETWORK, SITE, Part, Refused, Site, fitting
from dm_version import SERIAL, serial


NO_NETWORK = 3


def serial_of(release):
    """The number of a release on the card, without running any of it. 0 if it is damaged so far."""
    try:
        text = (release / 'rocknix/dm_version.py').read_text('utf-8')
        return serial(text.partition("\nVERSION = '")[2].partition("'")[0])
    except (OSError, ValueError):
        return 0


def _beside(folder, size):
    places = folder, folder.parent, folder.parent / 'PortMaster/libs'
    return [path for place in places for path in place.glob('*.squashfs') if path.stat().st_size == size]


def bring(home, folder, runtime, size):
    """The image that the release runs on: copied by hand, or put where PortMaster's autoinstall puts images, or from the
    site."""
    if same(home.image(runtime), runtime):
        return
    for path in _beside(folder, size):
        if same(path, runtime):
            return home.put_runtime(path, runtime)
    Site(home).receive([Part('runtime', runtime, size, f'{SITE}v1/files/{runtime}.squashfs', runtime)])


def install(folder, root=dm_device.INSTALL_HOME):
    package = Unzipped(folder)
    fitting(json.loads(package.read('targets.json')), dm_device.identity())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    home = Home(root)
    state = home.state
    runtime, size = named_runtime(package.read('runtime'))
    # The app updates itself in its home: an older release that lies here is never put over a newer one.
    newer = state is None or package.name != state.now and serial_of(home.releases / state.now) < SERIAL
    if state and package.name == state.now:
        home.mend(package)
        if not same(root / 'start.sh', package.files['start.sh']):
            replace(root, root / 'start.sh', package.read('start.sh'), 0o700)
        bring(home, folder, runtime, size)
    elif newer and (state is None or home.image(runtime).is_file() or _beside(folder, size)):
        home.put(package)  # Checks every file, before the long part.
        bring(home, folder, runtime, size)
        if state is None:
            replace(root, root / 'start.sh', package.read('start.sh'), 0o700)
            home.save(now=package.name)
        elif package.name not in (state.now, state.trial):
            home.begin(package.name)
    elif newer:
        return  # What runs goes on, and can update itself. Tried again at the next start.
    # As KISEKI.sh in PORTS compares it: `sha256sum` and `stat -c %Z` of the list of files.
    (root / 'port').write_text(f'{package.name}  -\n{(folder / MANIFEST).stat().st_ctime_ns // 10**9}\n')


if __name__ == '__main__':
    os.umask(0o077)
    try:
        install(Path(sys.argv[1]))
    except Refused as error:
        print(error)
        raise SystemExit(NO_NETWORK if str(error) == NETWORK else 1)
    except (OSError, ValueError) as error:
        raise SystemExit(f'{type(error).__name__}: {error}')
