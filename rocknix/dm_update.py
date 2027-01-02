# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""New releases from the site of kiseki-linux: asked for, checked and put on the card. No import of the screen.

The site only holds files: v1/stable.json describes the newest release, v1/stable.json.sig is the
Ed25519 signature over all of it. Nothing of the site is trusted but what one of the two keys in this release signed.
The handheld sends nothing about itself: no version, no identity, no run.
"""
from contextlib import suppress
from dataclasses import dataclass
import errno
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Event, Lock, Thread
import time
from urllib.parse import urljoin

import dm_data
import dm_device
from dm_net import NEVER, again, opened
from dm_release import NAME, Broken, Home, Package, digest_of, named_runtime
from dm_version import DIGEST, ON_TRIAL, SERIAL, VERSION


SITE = 'https://kiseki-linux.teraren.com/'
STABLE = SITE + 'v1/stable.json'
KEYS = tuple(sorted(Path(__file__).resolve().parent.glob('update-*.pem')))  # The usual one and the spare.
FORMAT = 1
PARTS = 'app', 'runtime'  # The ZIP of the release, and the image it runs on.
STATE = 'update.json'
FREE = 200_000_000
LONGEST, LARGEST = 1 << 16, 40 << 20  # Bytes of a description, of an archive.
AGAIN_SIGNED = 5  # A description and its signature are two files: replaced between the two requests, they differ.
# Asked at the start, then once a day. After trouble that can pass (dm_net.again) these are the pauses till the next tries,
# and then a day.
DAILY = 24 * 3600
PAUSES = 60, 300, 1800, 2 * 3600, 6 * 3600

NETWORK = 'ネットワークにつないでから、もう一度お試しください'
SPACE = '本体の空きが足りません'
SYSTEM = 'この版は、本体の OS を更新してから入れてください'
DEVICE = 'この版は、この本体では使えません'
TOO_OLD = '今の版からは更新できません。配布サイトをご覧ください'
SIGNATURE = '署名を確かめられないので、入れません'
OLDER = '配布サイトの版が今の版より古いので、入れません'
DAMAGED = '受け取ったファイルが壊れています。もう一度お試しください'
CONTENTS = 'ファイルの中身が正しくないので、入れません'
CHANGED = '配布サイトの版が変わりました。もう一度選んでください'
CARD = '本体に書き込めません'


class Refused(Exception):
    """Why not, in words for the screen."""


@dataclass(frozen=True)
class Part:
    kind: str  # Of PARTS.
    digest: str
    size: int
    url: str
    name: str  # On the card: the release's (dm_release), the image's SHA-256.


@dataclass(frozen=True)
class Offer:
    """The newest release for this handheld, as signed."""
    serial: int
    version: str
    notes: tuple[str, ...]
    parts: tuple[Part, ...]

    @property
    def app(self):
        return next(part.name for part in self.parts if part.kind == 'app')


def _numbers(version):
    if not re.fullmatch(r'\d{1,4}(\.\d{1,4}){2}', version):
        raise ValueError
    return tuple(map(int, version.split('.')))


def signed(folder, raw, signature, keys=None):
    """Refused unless one of the keys signed `raw`."""
    files = folder / '.description', folder / '.signature'
    try:
        for path, data in zip(files, (raw, signature)):
            path.write_bytes(data)
        for key in KEYS if keys is None else keys:
            with suppress(OSError, subprocess.TimeoutExpired):
                if not subprocess.run([dm_device.OPENSSL, 'pkeyutl', '-verify', '-pubin', '-inkey', str(key), '-rawin',
                                       '-in', str(files[0]), '-sigfile', str(files[1])], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode:
                    return
    finally:
        for path in files:
            path.unlink(missing_ok=True)
    raise Refused(SIGNATURE)


def fitting(targets, identity):
    """The one of the described targets that is this handheld (dm_device.identity)."""
    name, system, model, cpu = identity
    found = [target for target in targets if (target['os'], target['device'], target['cpu']) == (name, model, cpu)]
    if not found:
        raise Refused(DEVICE)
    if not system.isdecimal() or int(system) < found[0]['os_from']:
        raise Refused(SYSTEM)
    return found[0]


def read_offer(raw, identity, floor):
    """What a signed description offers this handheld (dm_device.identity). `floor`: the lowest number to take."""
    try:
        data = json.loads(raw)
        if data['format'] != FORMAT:
            raise Refused(TOO_OLD)
        serial, version = data['serial'], data['version']
        if type(serial) is not int:
            raise ValueError
        if serial < floor:
            raise Refused(OLDER)
        if _numbers(VERSION) < _numbers(data['min_version']):
            raise Refused(TOO_OLD)
        _numbers(version)
        target = fitting(data['targets'], identity)
        parts = tuple(Part(kind, part['sha256'], part['size'], urljoin(STABLE, part['url']), part.get('name', part['sha256']))
                      for kind, part in target['parts'].items())
        if not (all(part.kind in PARTS and NAME.fullmatch(part.digest) and NAME.fullmatch(part.name) and type(part.size) is int
                    and 0 < part.size <= LARGEST and part.url.startswith(SITE.partition(':')[0] + ':') for part in parts)
                and 'app' in target['parts']):
            raise ValueError
        notes = tuple(line for line in data['notes']['ja'][:3] if isinstance(line, str))
        return Offer(serial, version, notes, parts)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise Refused(CONTENTS) from exc


class Site:
    """The files of the site, checked, onto the card. Every call runs on a worker, never on the screen's thread."""

    def __init__(self, home, stop=None, progress=None):
        self.home, self.stop = home, stop or Event()
        self.progress = progress or (lambda done, whole: None)

    def _short(self, url):
        with opened(url) as reply:
            data = reply.read(LONGEST + 1)
        if len(data) > LONGEST:
            raise Refused(CONTENTS)
        return data

    @property
    def _folder(self):
        folder = self.home.folder / 'download'
        folder.mkdir(mode=0o700, exist_ok=True)
        return folder

    def offer(self, floor):
        try:
            raw = self._signed()
        except Refused as exc:
            if str(exc) != SIGNATURE:
                raise
            self.stop.wait(AGAIN_SIGNED)
            self._go_on()
            raw = self._signed()
        return read_offer(raw, dm_device.identity(), floor)

    def _signed(self):
        try:
            raw = self._short(STABLE)
            self._go_on()
            signature = self._short(STABLE + '.sig')
        except (OSError, ValueError) as exc:  # URLError and HTTPError are OSErrors.
            raise Refused(NETWORK) from exc
        try:
            signed(self._folder, raw, signature)
        except (OSError, ValueError) as exc:
            raise Refused(SPACE if getattr(exc, 'errno', None) == errno.ENOSPC else CARD) from exc
        return raw

    def missing(self, offer):
        """The parts to receive. What the running release and the one before stand on is never written again; anything
        else with the same name may be what did not start."""
        there = set().union(*self.home.needed)
        return [part for part in offer.parts if part.name not in there]

    def fetch(self, offer):
        """Everything the offered release needs, on the card under its name."""
        self.receive(self.missing(offer), {part.name for part in offer.parts if part.kind == 'runtime'})
        if not self.home.whole(offer.app):
            raise Refused(CONTENTS)

    def receive(self, parts, runtimes=()):
        """`runtimes`: those that a release among them may name. InterruptedError: stopped. What was received stays, and the
        next time goes on from there."""
        try:
            if shutil.disk_usage(self.home.folder).free < FREE:
                raise Refused(SPACE)
            names = {part.digest + '.part' for part in parts}
            for path in self._folder.iterdir():
                if path.name not in names:
                    path.unlink()
            whole, before = sum(part.size for part in parts), 0
            for part in parts:
                self._receive(part, before, whole)
                before += part.size
            for part in parts:
                self._go_on()
                path = self._folder / (part.digest + '.part')
                if part.kind == 'runtime':
                    self.home.put_runtime(path, part.name, move=True)
                    continue
                with path.open('rb') as archive:
                    package = Package(archive)
                    if package.name != part.name or (
                            'runtime' in package.files and named_runtime(package.read('runtime'))[0] not in runtimes):
                        raise Refused(CONTENTS)
                    self.home.put(package)
                path.unlink()
            self._go_on()
        except InterruptedError:
            raise
        except Broken as exc:
            raise Refused(CONTENTS if exc.reason == 'contents' else DAMAGED) from exc
        except OSError as exc:
            raise Refused(SPACE if exc.errno in (errno.ENOSPC, errno.EDQUOT) else CARD) from exc
        except ValueError as exc:
            raise Refused(CONTENTS) from exc

    def _go_on(self):
        if self.stop.is_set():
            raise InterruptedError

    def _receive(self, part, before, whole):
        """One archive as download/<SHA-256>.part, on from what is there."""
        path = self._folder / (part.digest + '.part')
        with path.open('a+b') as out:
            if out.tell() < part.size:
                self._append(part, out, before, whole)
            out.seek(0)
            right = out.seek(0, os.SEEK_END) == part.size
            out.seek(0)
            right = right and digest_of(out) == part.digest
        if not right:
            path.unlink()
            raise Refused(DAMAGED)

    def _append(self, part, out, before, whole):
        have = out.tell()
        try:
            reply = opened(part.url, **({'Range': f'bytes={have}-'} if have else {}))
        except (OSError, ValueError) as exc:
            if getattr(exc, 'code', None) == 416:
                out.truncate(0)
                raise Refused(DAMAGED) from exc  # The site has less than what was signed.
            raise Refused(NETWORK) from exc
        with reply:
            if have and not (reply.status == 206 and (reply.headers.get('Content-Range') or '').startswith(f'bytes {have}-')):
                out.truncate(0)  # The whole file comes again.
                have = 0
            while have < part.size:
                self._go_on()
                try:
                    block = reply.read(min(1 << 16, part.size - have))
                except (OSError, ValueError) as exc:
                    raise Refused(NETWORK) from exc
                if not block:
                    break  # Cut short: the next time goes on from here.
                out.write(block)
                have += len(block)
                self.progress(before + have, whole)
            if have < part.size:
                if reply.length:  # Announced, but the connection broke off.
                    raise Refused(NETWORK)
                out.truncate(0)
                raise Refused(DAMAGED)


class Updates:
    """One worker, and what the screen shows of it. The screen's thread only sets and reads plain attributes."""

    def __init__(self, config, home=None):
        folder = home or dm_device.HOME
        self.home = Home(folder) if folder else None
        # Without the starter nobody would try the new release, without a key nothing can be checked.
        self.able = bool(self.home and DIGEST and KEYS)
        self.file = config / STATE
        self.offer = None  # The newest release, if it is not the running one.
        self.asked = False  # The site answered in this run of the app.
        self.state = 'idle'  # 'asking', 'receiving' (and putting on the card), or 'ready' to be tried.
        self.size = 0  # Bytes to receive for the offer.
        self.trouble = ''  # Why the last try ended, in words for the screen.
        self.received = 0, 0  # Bytes, of how many.
        self.free = False  # Parked and not recording: only then the site is asked by itself.
        self._kept = self._load()
        self._job, self._stop = None, Event()  # What he asked for: 'ask' or an Offer; and its end.
        self._own = Event()  # The end of a question by itself, and of new data.
        self._due, self._failures = 0.0, 0
        self._wake, self._quit, self._lock = Event(), Event(), Lock()
        self._thread = None

    def _load(self):
        try:
            kept = json.loads(self.file.read_bytes())
        except (OSError, ValueError):
            return {}
        return kept if isinstance(kept, dict) else {}

    def remember(self, **values):
        """In update.json. Trouble with the card only loses it."""
        with self._lock:
            if all(self._kept.get(key) == value for key, value in values.items()):
                return
            self._kept |= values
            temporary = self.file.with_suffix('.tmp')
            try:
                with open(temporary, 'w', encoding='utf-8') as out:
                    out.write(json.dumps(self._kept))
                    out.flush()
                    os.fsync(out.fileno())
                temporary.replace(self.file)
            except OSError as exc:
                print(f'Update: not noted: {type(exc).__name__}', flush=True)

    def kept(self, key):
        return self._kept.get(key)

    @property
    def floor(self):
        """The lowest number that is taken: this release's own, or the highest that was ever signed for it."""
        highest = self._kept.get('serial')
        return max(SERIAL, highest) if type(highest) is int else SERIAL

    @property
    def working(self):
        return self.state in ('asking', 'receiving')

    def start(self):
        if self.able:
            self._thread = Thread(target=self._run, name='kiseki-update', daemon=True)
            self._thread.start()

    def close(self):
        self._quit.set()
        self._own.set()
        self._stop.set()
        self._wake.set()

    def ask(self):
        self._begin('ask', 'asking')

    def fetch(self):
        self.received = 0, 0
        self._begin(self.offer, 'receiving')

    def _begin(self, job, state):
        with self._lock:
            self._stop.set()
            self._stop, self._job = Event(), job
            self._own.set()  # What he asks for goes before what the app does by itself.
            self.state, self.trouble = state, ''
        self._wake.set()

    def hush(self):
        """He records or drives: no question goes on."""
        self._own.set()
        if self.state == 'asking':
            self.cancel()

    def cancel(self, trouble=''):
        """What was received stays on the card."""
        with self._lock:
            self._stop.set()
            self._job, self.state, self.trouble = None, 'idle', trouble

    def _run(self):
        from dm_web_auto import _lower_priority

        _lower_priority()
        if not ON_TRIAL:
            self._tidy()
        while not self._quit.is_set():
            self._wake.wait(1 if time.monotonic() >= self._due else 60)
            self._wake.clear()
            with self._lock:
                job, stop, self._job = self._job, self._stop, None
            if self._quit.is_set():
                return
            by_itself = job is None
            if by_itself:
                if not self.free or time.monotonic() < self._due:
                    continue
                self._own = Event()
                job, stop = 'ask', self._own
            state, trouble, least, answered = 'idle', '', NEVER, False
            try:
                state = self._work(job, stop)
                answered = state == 'idle'
            except InterruptedError:
                pass
            except Refused as exc:
                trouble = str(exc)
                if trouble == NETWORK:
                    least = again(exc.__cause__)
            except Exception as exc:  # noqa: BLE001 - its type only: a message may hold a path.
                print(f'Update: unexpected {type(exc).__name__}', flush=True)
                trouble = CONTENTS
            if trouble:
                self._later(least)
            with self._lock:
                if not by_itself and stop is self._stop and not stop.is_set():
                    self.state, self.trouble = state, trouble
            if trouble and not (by_itself and trouble == NETWORK):
                print(f'Update: {self._reason(trouble)}', flush=True)
            if answered:
                self._data()

    def _later(self, least):
        """`least`: seconds, or NEVER."""
        if least < DAILY and self._failures < len(PAUSES):
            wait = max(least, PAUSES[self._failures])
            self._failures += 1
        else:
            wait, self._failures = DAILY, 0
        self._due = time.monotonic() + wait

    def _data(self):
        """Once the site has answered: cameras and roads (dm_data), for the next start. The screen shows nothing of it."""
        self._own = stop = Event()
        try:
            if not self.free or self._job is not None:  # Looked at after the line above: later, `stop` is set.
                raise InterruptedError
            asked = dm_data.take(self.file.parent / 'data', opened, stop, self.kept('data') or {})
            if stop.is_set():
                raise InterruptedError
            self.remember(data=asked)
            self._failures = 0
        except InterruptedError:
            self._due = 0.0  # Again, with the question before it, as soon as he has parked and records nothing.
        except dm_data.Refused as exc:
            print(f'Data: {exc}', flush=True)
            self._later(NEVER if exc.again is None else exc.again)
        except Exception as exc:  # noqa: BLE001 - its type only, as above.
            print(f'Data: unexpected {type(exc).__name__}', flush=True)

    @staticmethod
    def _reason(trouble):
        return next((name for name, words in globals().items() if name.isupper() and words == trouble), 'refused')

    def _work(self, job, stop):
        site = Site(self.home, stop, lambda *received: setattr(self, 'received', received))
        offer = site.offer(self.floor)
        self._due = time.monotonic() + DAILY
        self.remember(serial=offer.serial)
        self.size = sum(part.size for part in site.missing(offer))
        self.offer = None if offer.app == DIGEST else offer
        self.asked = True
        if job == 'ask':
            return 'idle'
        if offer.app != job.app:
            raise Refused(CHANGED)
        site.fetch(offer)
        return 'ready'

    def _tidy(self):
        try:
            self.home.tidy()
        except (OSError, ValueError) as exc:
            print(f'Update: old releases stay: {type(exc).__name__}', flush=True)
