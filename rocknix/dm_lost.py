# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""A handheld the owner marked as lost on the Web: its link ends, and, if he chose so, its recordings are deleted.

The order comes as the Web's answer to this handheld's own token, over TLS, at any contact. It is noted first (NOTE, owner
only, on TF1) and carried out by the auto-send worker, so a power cut or a card trouble only delays it: the recordings that
were there when it came are deleted, on both cards, then the Web is told, then the note goes. The file being
recorded then, and whatever is recorded later, stays: nothing ends a recording but the person driving. (Earlier files of the
same drive go.) An order is carried out once.
"""
from contextlib import suppress
import json
import math
import re
from time import sleep, time

from dm_sessions import stems, wipe_runs
from dm_web_credential import read_private, write_private


NOTE = 'web.lost'
_TOKEN = re.compile('(kat_)?[a-zA-Z0-9_-]{43}')
_STEM = re.compile(r'racebox-\d{8}-\d{6}-[a-z0-9_]{8}')
_LIMIT = 1 << 20  # Some 25,000 recordings.
SETTLE = 1  # Seconds, some thirty frames, in which the UI has said of any file found that it is being recorded.


class _Bearer:
    """The ended link's token, good for the report alone."""
    refresh = None

    def __init__(self, token):
        self.token = token

    def save(self, token, stop=None):
        pass


def note(folder, token):
    """The order has come. Raises OSError: then the link stays, so that the next contact brings it again."""
    if _read(folder) is None:
        _write(folder, {'v': 1, 'token': token, 'at': time(), 'runs': None, 'unlisted': [], 'deleted': 0})


def pending(folder):
    """The token that an order still to be carried out came with, or None."""
    data = _read(folder)
    return data and data['token']


def _read(folder):
    raw = read_private(folder / NOTE, _LIMIT)
    try:
        data = json.loads(raw) if raw is not None else None
    except (ValueError, RecursionError):
        data = None
    if (not isinstance(data, dict) or data.keys() != {'v', 'token', 'at', 'runs', 'unlisted', 'deleted'} or data['v'] != 1
            or not isinstance(data['token'], str) or not _TOKEN.fullmatch(data['token'])
            or type(data['at']) is not float or type(data['deleted']) is not int or not isinstance(data['unlisted'], list)
            or not (data['runs'] is None or isinstance(data['runs'], list)
                    and all(isinstance(stem, str) and _STEM.fullmatch(stem) for stem in data['runs']))):
        return None
    return data


def _write(folder, data):
    write_private(folder / NOTE, json.dumps(data).encode())


def carry_out(folder, roots, active, device):
    """On the worker: whatever is left of the order. active(): the recording under way now, or None. True once done and
    told; False to go on later."""
    data = _read(folder)
    if data is None:
        return True
    waiting = [root for root in roots if data['runs'] is None or str(root[0]) in data['unlisted']]
    if waiting or data['runs'] is None:
        # On a card that could be read only later: by the clock, which was right as the order came (TLS).
        until = math.inf if data['runs'] is None else data['at']
        found, data['unlisted'] = set(data['runs'] or ()), []
        for root, card in waiting:
            try:
                found |= stems(root, card, until)
            except FileNotFoundError:
                pass  # Nothing was ever recorded there.
            except OSError:
                data['unlisted'].append(str(root))
        sleep(SETTLE)  # A recording that began while they were listed is known as such only now.
        data['runs'] = sorted(found - _under_way(active))
        _write(folder, data)
    left = bool(data['unlisted']) and any(str(root) in data['unlisted'] for root, _ in roots)
    for root, card in roots:
        try:
            data['deleted'] += wipe_runs(root, card, set(data['runs']) - _under_way(active))
        except FileNotFoundError:
            pass
        except OSError:
            left = True  # The card cannot be written: tried again.
    _write(folder, data)
    if left:
        return False
    device.report_wiped(_Bearer(data['token']), data['deleted'])
    forget(folder)
    print(f'Lost: {data["deleted"]} recordings deleted', flush=True)
    return True


def _under_way(active):
    path = active()
    return set() if path is None else {path.stem}


def forget(folder):
    with suppress(FileNotFoundError):
        (folder / NOTE).unlink()
