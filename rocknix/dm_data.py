# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Speed cameras and public roads: from KISEKI Web, which is their master, or as they came with this release.

The Web says at /api/v1/data what there is. `take` receives what is new, checks it and puts it on the card, for the next
start: what the running app has read stays as it is. The request holds nothing about the handheld or the driver.
SHA-256 shows what broke on the way, not who wrote it: the data has no signature. So a set that would make the app warn at
clearly fewer places is refused, against the set in use and against the one of this release. No import of the screen.

Under data/ in the folder of the settings, one folder for each set received: cameras-7 holds the three lists of one
fetch, and set.json tells their SHA-256. A folder gets its name only when all of it is on the card.
"""
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
import hashlib
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import shutil

import dm_cameras
from dm_net import NEVER, again


HERE = Path(__file__).resolve().parent
STORE = Path(os.environ.get('KISEKI_CONFIG_DIR') or '/storage/.config/kiseki') / 'data'
MASTER = 'https://kiseki.teraren.com/'
INDEX = 'api/v1/data'
ABOUT, SET = 'data.json', 'set.json'  # What came with this release; what one folder holds.
CAMERAS = 'cameras-osm', 'cameras-own', 'cameras-removed'
ROADS = 'roads-jp',
SETS = {'cameras': CAMERAS, 'roads': ROADS}  # What belongs together comes from one fetch.
FILES = {'cameras-osm': 'cameras.json', 'cameras-own': 'cameras-own.json', 'cameras-removed': 'cameras-removed.json',
         'roads-jp': 'passes.json'}
LARGEST = {'cameras-osm': 2 << 20, 'cameras-own': 2 << 20, 'cameras-removed': 1 << 20, 'roads-jp': 4 << 20}  # Bytes.
LONGEST = 1 << 16  # Of the answer at INDEX.
JAPAN = (20, 46), (122, 154)
MOST = 500  # Entries of a list, and points of a road and of all roads: comparing and reading more would hold up the start.
MOST_POINTS, MOST_POINTS_IN_ALL = 3000, 40_000
# The least of the entries of a list in use that a new one must have. Not of the removed: fewer of them warn more.
ENTRIES = .7
# What one step may do to the places that warn: so many of those in use may not warn the same way any more, and so many may
# be new, which the next step can take back. Many small steps must not lead far away either: so many of the release's own.
MISSED, GROWN, MISSED_OF_RELEASE = .05, .05, .15
LIMITS = .8  # And of the places that tell a limit.
ELSEWHERE, ELSEWHERE_M = .1, 1000  # At most so many places of one list may have moved by more than that.
MOVED_M, LONGER = 500, .2  # An end of a road, and its length: more is another road.
_DATE, _DIGEST = re.compile(r'\d{4}-\d\d-\d\d', re.ASCII), re.compile(r'[0-9a-f]{64}')
# Control characters, what turns the direction of writing, and halves of characters: no part of a name.
_UNWRITABLE = re.compile('[\0-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ud800-\udfff]')


class Refused(Exception):
    """Why not, for the log. `again`: the least seconds until another try, or NEVER: not today. None: what was offered is
    not to be had at all, and is asked for again only when the Web has something new."""

    def __init__(self, why, again=None):
        super().__init__(why)
        self.again = again


@dataclass(frozen=True)
class Found:
    """One set, read: from `path`, or of this release (None)."""
    files: dict  # Name of the dataset: its bytes as they are on the card.
    versions: dict  # Name of the dataset: SHA-256 of what the Web sent.
    updated: str  # The day of the newest of them, or ''.
    content: tuple  # Of cameras: ([(id, place)] of OpenStreetMap, the same of our own, ids of the removed). Of roads: courses for dm_model.
    path: Path | None = None
    release: str = ''  # Of a received set: `digest` of the release's own that it was measured against.
    unread: tuple = ()  # (file, error) of the release's own that cannot be read.

    @property
    def digest(self):
        """Of exactly these files."""
        return hashlib.sha256(b''.join(hashlib.sha256(self.files.get(name, b'')).digest() for name in FILES)).hexdigest()

    @property
    def places(self):
        """Where the app warns."""
        return dm_cameras.join(*self.content)


# ---------------------------------------------------------------- reading: one bad entry is left out, not its list ----

def _number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def _point(pair):
    """(latitude, longitude) of a GeoJSON position in Japan, or None."""
    if isinstance(pair, list) and len(pair) >= 2 and _number(pair[1], *JAPAN[0]) and _number(pair[0], *JAPAN[1]):
        return pair[1], pair[0]
    return None


def _entries(whole, key):
    if not isinstance(whole[key], list):
        raise ValueError(f'no list of {key}')
    return [entry for entry in whole[key] if isinstance(entry, dict)]


def _few(entries):
    if len(entries) > MOST:
        raise ValueError(f'more than {MOST} entries')
    return entries


def _day(text):
    """The date of 'YYYY-MM-DD', or ValueError."""
    if not isinstance(text, str) or not _DATE.fullmatch(text):
        raise ValueError('no date')
    return date.fromisoformat(text)


def _cameras(whole):
    """[(id, row for dm_cameras, properties)]. Only a bad position loses the place: without a good heading it warns both
    ways, without a good limit it warns without one."""
    found = []
    for entry in _few(_entries(whole, 'features')):
        geometry, told = entry.get('geometry'), entry.get('properties')
        point = _point(geometry.get('coordinates')) if isinstance(geometry, dict) else None
        if point is None or geometry.get('type') != 'Point' or not isinstance(told, dict):
            continue
        ways = told.get('directions')
        ways = [way.get('degrees') if isinstance(way, dict) else None for way in ways] if isinstance(ways, list) else [None]
        limit = told.get('maxspeed_kmh')
        found.append((entry.get('id'), (*point, tuple(way % 360 for way in ways) if all(_number(way, -360, 360) for way in ways) else (),
                                        limit if type(limit) is int and 0 < limit <= 200 else None), told))
    return found


def _places(whole):
    """Without those in a tunnel: there is no fix to warn by, and a car on the road above must not be warned."""
    return [(name if isinstance(name, str) else None, row) for name, row, told in _cameras(whole)
            if told.get('in_tunnel') is not True]


def _removed(whole):
    return {entry['id'] for entry in _few(_entries(whole, 'removed')) if isinstance(entry.get('id'), str)}


def _courses(whole):
    """The roads as dm_model takes them, out of passes.json."""
    courses = _few(_entries(whole, 'courses'))
    if sum(len(course['points']) for course in courses) > MOST_POINTS_IN_ALL:
        raise ValueError(f'more than {MOST_POINTS_IN_ALL} points')
    if any(_UNWRITABLE.search(text) for course in courses for text in course.values() if isinstance(text, str)):
        raise ValueError('a name that cannot be written')
    return courses


_READ = {'cameras-osm': _places, 'cameras-own': _places, 'cameras-removed': _removed, 'roads-jp': _courses}
_EMPTY = {'cameras-osm': (), 'cameras-own': (), 'cameras-removed': frozenset(), 'roads-jp': ()}


def read(name, raw):
    """What the app takes out of one file as it is on the card."""
    return _READ[name](json.loads(raw))


def roads(whole, before, go_on=lambda: None):
    """passes.json out of the Web's answer: the roads that it marks for the app, in its order. A road of `before` whose
    entry is bad, or which became another road, stays as it was; one that is not there any more refuses all."""
    known, courses = {road['id']: road for road in before}, []
    for entry in _entries(whole, 'features'):
        go_on()
        told, name = entry.get('properties'), entry.get('id')
        if not isinstance(name, str) or not isinstance(told, dict) or told.get('in_app') is not True:
            continue
        course = _road(name, entry.get('geometry'), told)
        old = known.pop(name, None)
        if old and (course is None or _another(old['points'], course['points'])):
            course = old
        if course:
            courses.append(course)
    if known:
        raise Refused(f'roads missing: {len(known)}')
    return json.dumps({'license': whole.get('license'), 'attribution': whole.get('attribution'), 'courses': courses},
                      ensure_ascii=False, separators=(',', ':')).encode()


def _road(name, geometry, told):
    line = geometry.get('coordinates') if isinstance(geometry, dict) and geometry.get('type') == 'LineString' else None
    points = [_point(pair) for pair in line] if isinstance(line, list) and len(line) <= MOST_POINTS else []
    texts = {ours: told.get(theirs) for ours, theirs in (
        ('name', 'name_en'), ('name_ja', 'short_name'), ('prefecture', 'region'), ('road', 'road'), ('note', 'section'))}
    # A road where times could be taken is no public one: never by this way.
    if (len(points) < 2 or None in points or told.get('public_road') is not True
            or not all(isinstance(text, str) and 0 < len(text) <= 100 for text in texts.values()) or '→' not in texts['note']):
        return None
    more = {key: told[key] for key in ('restriction', 'source') if isinstance(told.get(key), str) and told[key]}
    if any(map(_UNWRITABLE.search, (name, *texts.values(), *more.values()))):
        return None
    return {'id': name, 'kind': 'touge', 'public_road': True, **texts, **more, 'points': points}


def _metres(a, b):
    return math.hypot((a[0] - b[0]) * 111195, (a[1] - b[1]) * 111195 * math.cos(math.radians(a[0])))


def _another(old, new):
    was, now = (sum(map(_metres, line, line[1:])) for line in (old, new))
    return _metres(old[0], new[0]) > MOVED_M or _metres(old[-1], new[-1]) > MOVED_M or abs(now - was) > LONGER * was


# ---------------------------------------------------------------- on the card ----

def released(kind):
    """What came with this release. A file that cannot be read is left out and told in `unread`."""
    files, content, unread = {}, [], []
    try:
        about = json.loads((HERE / ABOUT).read_bytes())
        versions, updated = {name: str(about['versions'][name]) for name in SETS[kind]}, str(about['updated'][kind])
    except (OSError, ValueError, LookupError, TypeError):
        versions, updated = {}, ''
    for name in SETS[kind]:
        try:
            raw = (HERE / FILES[name]).read_bytes()
            content.append(read(name, raw))
            files[name] = raw
        except (OSError, ValueError, LookupError, TypeError) as error:
            content.append(_EMPTY[name])
            unread.append((FILES[name], error))
    return Found(files, versions, updated, tuple(content), unread=tuple(unread))


def _open(path, kind):
    """A received set. Raises unless every byte is what was put there. Its day is not held against the clock, which may be
    behind; that was done as it came."""
    about = json.loads((path / SET).read_bytes())
    _day(about['updated'])
    files = {name: (path / FILES[name]).read_bytes() for name in SETS[kind]}
    for name, raw in files.items():
        if hashlib.sha256(raw).hexdigest() != about['files'][name]['sha256']:
            raise ValueError(f'{FILES[name]} is damaged')
    return Found(files, {name: about['files'][name]['version'] for name in files}, str(about['updated']),
                 tuple(read(name, raw) for name, raw in files.items()), path, about['release'])


def _received(folder, kind):
    """[(number, folder)] of the sets received, the newest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(((int(name.rpartition('-')[2]), folder / name) for name in names
                   if re.fullmatch(kind + r'-\d{1,9}', name)), reverse=True)


def current(folder, kind):
    """The set to use: the newest received that is whole, else the one before it, else the release's own. One that was
    received under another release counts only if it is newer than what this one brought."""
    ours = released(kind)
    for _, path in _received(folder, kind):
        try:
            found = _open(path, kind)
        except Exception as error:  # noqa: BLE001 - whatever is wrong with what came: the app starts, with an older set.
            print(f'Data: {path.name} is not used: {type(error).__name__}', flush=True)
            continue
        if ours.unread or found.release == ours.digest or found.updated > ours.updated:
            return found
    return ours


def _write(path, data, stop):
    _go_on(stop)
    with open(path, 'xb') as out:
        out.write(data)
        out.flush()
        _go_on(stop)  # The next line can hold up the card, and a recording with it.
        os.fsync(out.fileno())


def _sync(folder):
    handle = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _put(folder, kind, files, versions, updated, now, ours, stop):
    """One set onto the card, whole or not at all. The set in use stays beside it; older ones go."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary, there = folder / f'.{kind}', _received(folder, kind)
    shutil.rmtree(temporary, ignore_errors=True)
    try:
        temporary.mkdir(mode=0o700)
        for name, data in files.items():
            _write(temporary / FILES[name], data, stop)
        about = json.dumps({'updated': updated, 'release': ours.digest, 'files': {
            name: {'sha256': hashlib.sha256(data).hexdigest(), 'version': versions[name]} for name, data in files.items()}}).encode()
        _write(temporary / SET, about, stop)
        _go_on(stop)
        _sync(temporary)
        _go_on(stop)
        temporary.rename(folder / f'{kind}-{there[0][0] + 1 if there else 1}')
        _go_on(stop)  # Whole already, and in use from the next start either way.
        _sync(folder)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    for _, path in there:
        if path != now.path:
            shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------- from the Web ----

def _go_on(stop):
    if stop.is_set():
        raise InterruptedError


def get(opened, url, most, stop, **headers):
    """(bytes, ETag), or None for 304."""
    try:
        with opened(url, **headers) as reply:
            blocks, size = [], 0
            while block := reply.read(1 << 16):
                _go_on(stop)
                blocks.append(block)
                size += len(block)
                if size > most:
                    raise Refused('too large')
            return b''.join(blocks), reply.headers.get('ETag')
    except InterruptedError:
        raise
    except (OSError, ValueError, HTTPException) as error:  # URLError and HTTPError are OSErrors.
        if getattr(error, 'code', None) == 304:
            return None
        raise Refused(f'not reached: {getattr(error, "code", None) or type(error).__name__}', again(error)) from error


def offers(raw):
    """{name of the dataset: its line}. What this app does not know is left out, and so is a line that is not right."""
    try:
        lines = json.loads(raw)['datasets']
        found = {line['id']: line for line in lines
                 if isinstance(line, dict) and isinstance(line.get('id'), str) and line['id'] in FILES}
    except (ValueError, LookupError, TypeError, RecursionError) as error:
        raise Refused('no list of data') from error

    def come(text):
        """A real day, tomorrow at the latest: elsewhere it may have begun."""
        with suppress(ValueError):
            return _day(text) <= date.today() + timedelta(1)

    return {name: line for name, line in found.items() if (
        isinstance(line.get('url'), str) and line['url'].startswith(MASTER)
        and isinstance(line.get('version'), str) and _DIGEST.fullmatch(line['version'])
        and type(line.get('bytes')) is int and 0 < line['bytes'] <= LARGEST[name]
        and type(line.get('count')) is int
        and come(line.get('updated_on')))}


def receive(opened, line, stop):
    """(the bytes of one dataset, what they say), exactly as announced."""
    raw, _ = get(opened, line['url'], line['bytes'], stop) or (b'', None)
    if len(raw) < line['bytes']:
        raise Refused(f'{line["id"]} broke off', 0)
    if hashlib.sha256(raw).hexdigest() != line['version']:
        raise Refused(f'{line["id"]} is damaged', NEVER)
    try:
        whole = json.loads(raw)
        count = len(whole['removed' if line['id'] == 'cameras-removed' else 'features'])
    except (ValueError, LookupError, TypeError, RecursionError) as error:
        raise Refused(f'{line["id"]} has another form') from error
    if count != line['count']:
        raise Refused(f'{line["id"]} has {count} entries, not {line["count"]}')
    return raw, whole


def gather(opened, kind, offered, now, stop):
    """({name: bytes for the card}, content) of a set. What is in use already does not come again."""
    files = {}
    for name in SETS[kind]:
        if now.versions.get(name) == offered[name]['version'] and name in now.files:
            files[name] = now.files[name]
            continue
        files[name], whole = receive(opened, offered[name], stop)
        if name in ROADS:
            files[name] = roads(whole, now.content[0], partial(_go_on, stop))
    try:
        return files, tuple(read(name, raw) for name, raw in files.items())
    except (ValueError, LookupError, TypeError, RecursionError) as error:
        raise Refused(f'{kind} have another form') from error


def judge(kind, content, now, ours, stop):
    """Refuses a set with too few entries, by which places would not warn any more, whichever new ones come with it, by which
    too many would be new, or by which too few would tell a limit."""
    for name, new, old in zip(SETS[kind], content, now.content):
        if name != 'cameras-removed' and len(new) < ENTRIES * len(old):
            raise Refused(f'{name}: {len(new)} entries in place of {len(old)}')
        if kind == 'cameras' and name != 'cameras-removed':
            before = {key: place for key, place in old if key}
            same = [_metres(before[key], place) > ELSEWHERE_M for key, place in new if key in before]
            if sum(same) > ELSEWHERE * len(same):
                raise Refused(f'{name}: {sum(same)} of {len(same)} places are elsewhere')
    if kind == 'cameras':
        go_on = partial(_go_on, stop)
        new, used, brought = (dm_cameras.join(*lists, go_on) for lists in (content, now.content, ours.content))
        known, had = (sum(place[3] is not None for place in places) for places in (new, used))
        if known < LIMITS * had:
            raise Refused(f'{known} places in place of {had} would tell a limit')
        if not now.unread and len(new) > (1 + GROWN) * len(used):
            raise Refused(f'{len(new)} places would warn, {len(used)} do')
        for places, most, what in (used, MISSED, 'in use'), (brought, MISSED_OF_RELEASE, 'of this release'):
            if (missed := dm_cameras.missed(places, new, go_on)) > most * len(places):
                raise Refused(f'{missed} of {len(places)} places {what} would not warn the same way')


def take(folder, opened, stop, asked):
    """Receive what is new, for the next start. `opened`: opens a URL with headers (dm_update). `asked`: what the last
    call returned, or {}. InterruptedError: stopped. Refused: to be asked for again, see there."""
    held = {kind: current(folder, kind) for kind in SETS}
    state = _state(held)
    # The ETag stands for an answer that was dealt with while exactly these sets were in use.
    known = {'If-None-Match': asked['etag']} if asked.get('state') == state and isinstance(asked.get('etag'), str) else {}
    answer = get(opened, MASTER + INDEX, LONGEST, stop, **known)
    if answer is None:
        return asked
    raw, etag = answer
    offered, trouble = offers(raw), None
    for kind, now in held.items():
        try:
            if missing := [name for name in SETS[kind] if name not in offered]:
                raise Refused(f'{", ".join(missing)}: not offered', NEVER)  # Tomorrow the clock may be right.
            versions = {name: offered[name]['version'] for name in SETS[kind]}
            if versions == now.versions and not now.unread:
                continue
            ours = released(kind)
            files, content = gather(opened, kind, offered, now, stop)
            judge(kind, content, now, ours, stop)
            _put(folder, kind, files, versions, max(offered[name]['updated_on'] for name in versions), now, ours, stop)
            print(f'Data: {kind} of {max(offered[name]["updated_on"] for name in versions)} from the next start', flush=True)
        except InterruptedError:
            raise
        except Refused as error:
            print(f'Data: {kind} not taken: {error}', flush=True)
            trouble = trouble or (error if error.again is not None else None)
        except OSError as error:
            print(f'Data: {kind} not written: {type(error).__name__} {error.errno}', flush=True)
            trouble = trouble or Refused('not written', NEVER)
    if trouble:
        raise trouble
    with suppress(OSError):
        return {'etag': etag, 'state': _state({kind: current(folder, kind) for kind in SETS})}
    return {}


def _state(held):
    return hashlib.sha256(''.join(found.digest + released(kind).digest for kind, found in held.items()).encode()).hexdigest()
