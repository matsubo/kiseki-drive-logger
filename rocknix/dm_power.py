# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The handheld's own battery, as ROCKNIX exports it: the status bar shows it, the recorder acts on it."""
from pathlib import Path


POWER_SUPPLY = Path('/sys/class/power_supply')


def _value(path):
    try:
        return path.read_bytes().strip()
    except OSError:
        return b''


def handheld_battery():
    """(percent, charging) of the built-in pack, or (None, False) when it reports none."""
    # ROCKNIX names the built-in pack "battery". Ignore USB/OBD and paired
    # peripherals, even if they export a capacity of their own.
    for supply in sorted(POWER_SUPPLY.glob('*'), key=lambda p: p.name != 'battery'):
        if _value(supply / 'type') != b'Battery':
            continue
        scope = _value(supply / 'scope')
        if scope != b'System' and (scope == b'Device' or not supply.name.lower().startswith('bat')):
            continue
        if _value(supply / 'present') == b'0':
            continue
        value = _value(supply / 'capacity')
        if value.isdigit() and len(value) <= 3:
            pct = int(value)
            if pct <= 100:
                return pct, _value(supply / 'status') == b'Charging'
    return None, False
