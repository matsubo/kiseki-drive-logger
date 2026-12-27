# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""What is special to one handheld and its system, in one place: the paths, names and tools that the update needs.

Another system (Knulli, a Raspberry Pi) brings its own values here. No other module of the update names them.
"""
import os
from pathlib import Path


# The app's home, from the starter (start.sh). None where the app was started without it: nothing can be updated then.
HOME = Path(os.environ['KISEKI_HOME']) if os.environ.get('KISEKI_HOME') else None
OPENSSL = '/usr/bin/openssl'
MODEL = Path('/proc/device-tree/model')
OS_RELEASE = Path('/etc/os-release')
INSTALL_HOME = Path('/storage/kiseki')  # For the first installation (dm_install).


def identity():
    """(name of the system, its version, model of the handheld, CPU), '' for what is not known."""
    values = {}
    try:
        for line in OS_RELEASE.read_text().splitlines():
            key, _, value = line.partition('=')
            values[key] = value.strip('"\'')
    except (OSError, UnicodeError):
        pass
    try:
        model = MODEL.read_bytes().rstrip(b'\0').decode()
    except (OSError, UnicodeError):
        model = ''
    return values.get('OS_NAME', ''), values.get('OS_VERSION', ''), model, os.uname().machine
