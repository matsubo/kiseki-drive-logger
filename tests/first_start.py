# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The first start of this checkout, as on a handheld that gets the ZIP by hand: KISEKI.sh in PORTS, the installation, start.sh,
KISEKI.sh of the release with the real runtime mounted, until the app says that it draws. Then a quit.

    python tests/first_start.py runtime.squashfs      the image that deploy/rocknix/runtime names

In a privileged Docker container for aarch64 (elsewhere by QEMU: docker run --privileged tonistiigi/binfmt --install arm64). Other
than on a handheld are only the file with its model and the display, which is none; the system has neither SDL2 nor Bluetooth.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'deploy/rocknix'))
from deploy import build  # noqa: E402

# From Docker Hub, which does not count what GitHub's own runners pull. Other registries do, by addresses that many share, and refuse.
# It only plays the handheld's system, so it need not be renewed.
IMAGE = 'docker.io/library/python:3.14.11-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0'
CHANGED = (('deploy/rocknix/KISEKI.sh', '/proc/device-tree/model', '/etc/model'),
           ('deploy/rocknix/KISEKI.sh', 'SDL_VIDEODRIVER=wayland', 'SDL_VIDEODRIVER=dummy'),
           ('rocknix/dm_device.py', '/proc/device-tree/model', '/etc/model'))
START = r'''
set -eu
printf 'Anbernic RG40XX H\0' >/etc/model
printf 'OS_NAME="ROCKNIX"\nOS_VERSION="%s"\n' "$1" >/etc/os-release
printf '#!/bin/sh\n' >/usr/sbin/modprobe; chmod 755 /usr/sbin/modprobe
ports=/storage/roms/ports home=/storage/kiseki log=/storage/.config/kiseki/logs/app.log
mkdir -p $ports /storage/.config
python3 -m zipfile -e /in/app.zip $ports
cp /in/runtime.squashfs $ports/kiseki/
bash $ports/KISEKI.sh & app=$!
for ((i = 0; i < 180; i++)); do
    sleep 1
    [[ $(cat $home/started 2>/dev/null) != [0-9a-f]* ]] || break
    kill -0 $app 2>/dev/null || break
done
cat $ports/kiseki/install.log $log || :
read -r _ now _ <$home/version.1
[[ $(<$home/started) == "$now" ]] || { echo "It does not draw, after $((i + 1)) s"; exit 1; }
grep -q " /run/kiseki-[0-9a-f]* squashfs " /proc/mounts
! grep -E 'Traceback|ended with status' $log
kill -TERM $app
wait $app
echo "It draws after $((i + 1)) s, and ends when asked to"
'''


def main():
    with tempfile.TemporaryDirectory(dir=Path(sys.argv[1]).resolve().parent) as folder:  # Docker's daemon sees that folder.
        folder = Path(folder)
        tree = folder / 'tree'
        shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        for name, old, new in CHANGED:
            text = (tree / name).read_text()
            if text.count(old) != 1:
                return f'{name} has changed: this check does not fit it'
            (tree / name).write_text(text.replace(old, new))
        (folder / 'in').mkdir()
        build(tree, folder / 'in/app.zip')
        shutil.copy(sys.argv[1], folder / 'in/runtime.squashfs')
        system = json.loads((ROOT / 'deploy/rocknix/targets.json').read_text())[0]['os_from']
        return subprocess.run(['docker', 'run', '--rm', '-i', '--privileged', '--platform', 'linux/arm64', '-v', '/dev:/dev', '-v', f'{folder}/in:/in:ro',
                               IMAGE, 'bash', '-c', START, 'start', str(system)], stdin=subprocess.DEVNULL, timeout=400).returncode


if __name__ == '__main__':
    sys.exit(main())
