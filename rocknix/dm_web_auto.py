# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Opt-in unattended upload of closed sessions (設定 → KISEKI Web → 自動送信).

One low-priority daemon thread, one upload at a time, oldest first. Every request, file
read and encoding runs there, never on the SDL thread; the UI reads plain attributes only.
"""
import csv
from datetime import datetime, timezone
import errno
from http.client import HTTPException
from math import ceil, inf
import os
from queue import SimpleQueue
import sys
import threading
from threading import Event, Lock, Thread
import time
from time import monotonic

import json

import dm_lost
from dm_recovery import QUIET, recover
from dm_sessions import (BLOCKED, UploadState, auto_excluded, card_ready, drive_id, ended_in, exclude_auto, mark_sent,
                         readable_again, unsent)
from dm_storage import destination
from dm_web_api import (FEATURES, LOST, V2_REFUSED, Device, Exists, Target, WebError, announced_courses, set_flow,
                        tells_lost, wider)
from dm_web_credential import Credential
from dm_web_files import FULL as FILES_FULL, RawFiles
from dm_web_legacy import AutoKey, pending
from dm_web_recording import SUMMARY_SCHEMA, prepare, prepare_summary
from dm_web_v2 import TooLong, encode, give_way, settled


FORMATS = ('off', 'summary', 'detail', 'position', 'full')
LABELS = {'off': 'オフ', 'summary': '要約のみ', 'detail': '詳細（位置・日時なし）',
          'position': '詳細＋位置', 'full': '詳細＋位置＋日時'}
CONTENT = {'off': '自動では送りません。送信は履歴から 1 件ずつ手動で',
           'summary': '記録時間・距離・最高水温など 7 項目と走行 ID だけ',
           'detail': 'GPS・G・OBD の実測値。緯度・経度と日時は除外',
           'position': '詳細に緯度・経度を追加。走った場所が分かります',
           'full': '詳細に緯度・経度と GPS 日時（UTC）を追加'}
# The Web map needs detail with location, and a received run can never be sent again.
DEFAULT = 'position'
MAPLESS = ('summary', 'detail')
MAPLESS_NOTE = 'この形式では Web の地図に出ません。位置は後から手動で送り直せます'
SYNC_OFF = '自動送信をオンにすると同期できます'
# Recordings left open (crash, quit, sleep) that recovery could not close at start.
UNRECOVERED = '復旧できない記録があります。カードを確認'
PERIOD = 60
BUSY_NOTE = 'Web が混み合っています'
# While linked, the Web is asked this often whether the owner marked this handheld as lost, with auto-send off too (two
# small requests without a run). Not reached: again after RETRY_ASKING.
ASK_LOST, RETRY_ASKING = 6 * 3600, 600
# While linked to a Web that has them, the owner's own courses (dm_own) are asked for this often, at the start, and when he
# opens KISEKI Web or syncs: only parked, below this speed (km/h; GPS noise) or without one, and with no recording open.
ASK_COURSES, PARKED_KMH = 3600, 1
# A closed run waits this long (from its .closed mark: when it closed or was recovered) before
# auto-send, so the owner can exclude it or send it manually with other options first. A mark dated
# after now (the wall clock is behind): from when this run of the app first saw it.
GRACE = 600
# One that ended in サーキット waits this long, while the car stands and nothing is recorded: it is wanted before the next heat.
# Only for an owner who agreed to that (AutoSender.quick): older consents say ten minutes.
CIRCUIT_GRACE = 60
STANDS_S = 5  # The UI says so on every frame: older than this, it is not known.
# The Web link expires 90 days after it was confirmed: known this many days ahead (link_days).
EXPIRY_WARN_DAYS = 7
FIRST_RETRY, MAX_RETRY = 30, 600
# New Web terms to accept (403 terms_required): the owner does that in a browser. Auto-send stays on
# and tries again this often, and at once when KISEKI Web is opened.
TERMS_RETRY = 600
TERMS = 'Web で規約に同意してください'

# Fixed local messages. Each stops auto-send for the rest of the run.
_FATAL = {'auth': 'Web 連携を確認してください', 'forbidden': 'Web 連携を確認してください',
          'link': 'Web 連携を確認してください', 'expired': '連携の期限切れ。Web で再連携してください',
          'vehicle': '車両が変更されました。Web で再連携してください',
          'quota': 'Web の保存容量が上限です', 'unsupported': 'Web が要約に未対応です',
          'key': 'Web と連携してください', 'auto_disabled': 'Web で自動送信が停止されています',
          'visibility': '公開範囲が広がりました。オンにし直してください', 'lost': LOST,
          'no_auto': 'この Web は自動送信に未対応', 'consent': '送信方式が Web と合いません。アプリを更新してください'}
# The link is gone, unusable or points at another account or vehicle ('key': no bearer, e.g. a
# 401 on a manual send dropped it). The standing consent was given for that link and goes with it.
LINK_LOST = ('auth', 'forbidden', 'link', 'expired', 'vehicle', 'key', 'lost')
# Auto-send turns itself off: the Web does not take automatic uploads (now), the runs would go to more people than the
# owner agreed to, or the link is lost.
# Turning it on again is a new consent, on the panel's confirmation screen.
_OFF = ('auto_disabled', 'no_auto', 'visibility') + LINK_LOST
# Final for this recording: kept in its .noauto, never retried or resent in another format.
_PERSIST = ('conflict', 'gone', 'too_large', 'invalid')
# The Web's errors about one recording: give up on it for this app run (or until 「今すぐ同期」) after this
# many. A connection that fails is none: the run waits with the others, but after as many drops the
# others go first.
RUN_ATTEMPTS = 3
# After this many drops (some 1.5 hours of them) a run is tried once in so long (s): each time it may send
# megabytes over a phone.
MANY_DROPS, SELDOM = 12, 3600
# No answer of the Web's: it did not reply in time, or something before it answered.
_GATEWAY = (502, 503, 504)
# Recovery passes again this long after one that left a recording as too recent to be abandoned
# (a crash and KISEKI.sh's relaunch take seconds), or after the recorder left a file behind.
RECOVER_AGAIN = QUIET + 10
# Receipts the Web confirmed but the recording card could not store (TF1, owner-only).
LEDGER = 'web.autosend-receipts'


def _lower_priority():
    # Linux nice values are per thread. Elsewhere PRIO_PROCESS would address another process.
    if sys.platform == 'linux':
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
        except OSError:
            pass


class _Pace:
    """Stop flag for CPU-bound encoding that regularly hands the GIL to the render loop."""

    def __init__(self, stop, every=256, pause=.002):
        self._stop, self._every, self._pause = stop, every, pause
        self._count = 0

    def is_set(self):
        self._count += 1
        if not self._count % self._every:
            time.sleep(self._pause)
        return self._stop.is_set()

    def wait(self, timeout):
        return self._stop.wait(timeout)


class _Parked:
    """Stop flag for what may only go on as long as the car stands and nothing is recorded."""

    def __init__(self, auto):
        self._auto = auto

    def is_set(self):
        return not self._auto.parked or self._auto._quit.is_set()


def detail(folder, path, position, utc, stop, device, *, niceness=10, progress=None):
    """The detailed body for this Web: every row and channel (v2, encoded in its own process at
    `niceness`, progress(fraction) as it goes) where announced, else thinned v1. With whatever
    else the car gave, as far as the Web takes it."""
    if device.supports_v2:
        return encode(folder, path, position, utc, stop, max_request_bytes=device.max_request_bytes,
                      max_decoded_bytes=device.max_decoded_bytes, max_values=device.max_values,
                      more=device.more, schema=device.names[1],
                      niceness=niceness, progress=progress)
    return prepare(folder, path, position, utc, stop)


def scope(review, position, utc, device):
    """What a received detailed run holds, for its .web.jsonl line (詳細で送り直す reads it). `more`: the channels sent
    beyond the nine of the gauges, or none that could be, where the Web takes them."""
    more = getattr(review, 'more', None)
    return {'schema': review.schema, 'position': position, 'utc': utc, 'stride': review.stride} | (
        {'more': more} if more or more is not None and device.more else {})


# The reply did not settle the send: the same body goes again later (never encoded again).
_UNSETTLED = ('connection', 'unconfirmed', 'busy', 'limited')


def deliver(device, credential, target, review, folder, path, stop, *, consent, replace=None, recheck=False,
            sent=None):
    """Send a prepared body (v2 in one request or in parts, else v1 or summary bytes). (the receipt, the body it is for).

    recheck=False: the caller has just rechecked the link. sent(bytes): each block as it goes.
    A Web that announced more channels, or the new name of the format, but refuses the run gets it without them, once.
    """
    drive = drive_id(path)
    if not hasattr(review, 'pieces'):
        return device.send(credential, target, review.body, stop, consent=consent, recheck=recheck, replace=replace,
                           drive_id=drive, sent=sent), review
    while True:
        try:
            receipt = device.upload(credential, target, review, stop, consent=consent, recheck=recheck, replace=replace,
                                    drive_id=drive, resume=UploadState(folder, path), sent=sent)
        except WebError as exc:
            if exc.reason not in _UNSETTLED:
                settled(review)
            if exc.reason != 'invalid' or not (device.refuse_names() or review.more):
                raise
            if review.more:
                device.refuse_more()
            review = detail(folder, path, review.include['position'], review.include['utc'], stop, device)
        else:
            settled(review)
            return receipt, review


class _CardLost(Exception):
    """The recording card went away: only its runs wait."""


def _mounted():
    """Both recording cards (TF1, TF2), whichever are mounted. Resolved on the worker."""
    return [destination(1), destination(0)]


class AutoSender:
    def __init__(self, folder, device=None, clock=monotonic, grace=GRACE, wall=time.time):
        self.folder = folder
        self.device = device or Device(automatic=True, features=folder / FEATURES)
        self.clock, self.grace, self.wall = clock, grace, wall
        self.expires = None  # When the Web link expires (the credential, read on each pass).
        self.choice = 'off'
        self.files = RawFiles(self)
        self.device.on_lost = self._ordered
        self._obeyed = set()  # Tokens whose order was carried out: another worker's copy may bring it again.
        self._ask_at = 0  # self.clock() time to ask the Web whether this handheld is lost.
        self.own = None  # The owner's own courses (dm_own.OwnCourses), the UI's to show.
        self._courses_at = 0  # self.clock() time to ask for them.
        self.parked = False  # The car stands (or nothing measures it) and no recording is open.
        self.visibility = 'private'  # The most people the owner agreed may see what it sends (the Web's default then).
        self.changed = False  # The UI persists `choice` and `visibility` in settings.json.
        self.state, self.reason = 'idle', ''
        self.pending = self.sent = self.waiting = 0
        self.minutes = ''  # That those `waiting` wait after their end: '10', '1' or '1〜10'.
        self.quick = False  # Circuit runs may go after CIRCUIT_GRACE. The UI persists it with `choice`.
        self._stood_at = -inf  # self.clock() time when a receiver last said that the car stands, with nothing recorded.
        self._awaits_stop = False  # A run goes sooner if the car stands.
        self.skipped = set()
        self.unrecovered = False  # Recovery at start left recordings open (or could not run).
        self.receipts = SimpleQueue()
        self.where = (None, None, None)
        self.recording = False  # The recorder is on, waiting for its first sample or writing.
        self.drive = None  # The recording that is on or paused, by its ID (drive_id): not sent before its end.
        self.held = None  # Open in the Web panel for a manual send: never auto-sent meanwhile.
        # 「今すぐ同期」: the next pass skips the grace period (rushing: pressed, syncing: that pass
        # runs). progress is (n, N) while it sends.
        self.rushing = self.syncing = False
        self.progress = None
        self.result = ('', False)
        self._reasons = []
        self._passed = 0  # Runs a sync found held, excluded or deleted meanwhile: not failures.
        self.cards = _mounted
        self._seen = {}
        self._errors = {}
        self._drops = {}  # path -> uploads the connection cut off
        self._later = {}  # path -> self.clock() time before which it is not tried again (MANY_DROPS)
        self.seldom = 0  # How many of the runs that wait do so for that.
        self._failures = 0
        self._next = 0
        self._lock = Lock()
        self._stop = Event()
        self._wake, self._quit = Event(), Event()
        self._located = Event()  # The UI has said where it records (and what is active).
        self._recover_at = None  # self.clock() time of the next recovery pass, if one is due.
        self._thread = None

    @property
    def on(self):
        return self.choice != 'off'

    @property
    def link_days(self):
        """Days left (rounded up) until the Web link expires, once EXPIRY_WARN_DAYS or fewer; else None.

        0: expired. Whether auto-send is on or off."""
        expires = self.expires
        if expires is None:
            return None
        left = (expires - datetime.now(timezone.utc)).total_seconds() / 86400
        return max(0, ceil(left)) if left <= EXPIRY_WARN_DAYS else None

    @property
    def status(self):
        """(text, trouble) for the history and Web screens. Empty while off."""
        if self.progress:
            return '同期中 {}/{}'.format(*self.progress), False
        if self.rushing or self.syncing:
            wait = ceil(self.device.retry_at - monotonic()) if self.rushing else 0
            return (f'同期 {wait} 秒後に開始（通信制限中）' if wait > 0 else '同期を開始します'), False
        if self.on and self.files.on and self.files.terms and self.state == 'idle' and not (self.result[1] or self.unrecovered):
            return f'{TERMS}（同意後に自動で再開）', True
        if self.result[0]:
            return self.result  # Until the next pass that has something to send.
        if self.state == 'lost':
            return LOST, True
        if self.state == 'stopped':
            return '自動送信 停止  ' + self.reason, True  # Also after the Web turned it off.
        if not self.on:
            return (UNRECOVERED, True) if self.unrecovered else ('', False)
        if self.state == 'sending':
            return f'自動送信 送信中  残り {self.pending} 件', False
        if self.state == 'waiting':
            return f'自動送信 {self.reason}・自動で再試行', self.reason != '通信待ち'
        if self.state == 'terms':
            return f'{TERMS}（同意後に自動で再開）', True
        if self.unrecovered:
            return UNRECOVERED, True  # Before the waiting details: the line has room for one.
        parts = ['自動送信 待機中']
        if self.waiting:
            parts.append(f'終了後 {self.minutes} 分待ち {self.waiting} 件')
        if self.skipped:
            parts.append(f'送れない走行 {len(self.skipped)} 件')
        if self.seldom:
            parts.append(f'1 時間ごとに再試行 {self.seldom} 件')
        if self.files.progress:
            parts.append('記録ファイル {}/{}'.format(*self.files.progress))
        elif self.files.on and self.files.full:
            return FILES_FULL, True
        return '  /  '.join(parts[:3]), False  # The line has room for three.

    def update(self, speed, folder, device, active, held=None, recording=False, drive=None):
        """UI thread, every frame: assignments only. recording: the recorder is on (its first sample
        or not); as it turns on, running encoders are reniced to give way (a few syscalls, once)."""
        self.device.update_speed(speed)
        if recording and not self.recording:
            give_way()
        self.recording = recording
        self.parked = not recording and drive is None and (speed is None or speed < PARKED_KMH)
        before, self._stood_at = self.stands, self.clock() if self.parked and speed is not None else -inf
        if active != self.where[2] or drive != self.drive or self.stands and not before and self._awaits_stop:
            self._wake.set()  # A recording closed (or started), or the car stopped: look for it now.
        self.drive = drive
        self.where = folder, device, active
        self.held = held
        self._located.set()

    @property
    def stands(self):
        """The car is known to stand, and nothing is recorded."""
        return self.clock() - self._stood_at < STANDS_S

    def hurry(self, quick):
        """UI thread: his choice that circuit runs go after a minute, or like all others."""
        self.quick, self.changed = quick, True
        self._wake.set()

    @property
    def interrupted(self):
        """Something changed that the next pass has to look at first."""
        return self._wake.is_set()

    def ask_courses(self):
        """Any thread: his own courses are asked for again as soon as they may be."""
        self._courses_at = 0
        self._wake.set()

    def _ordered(self, credential, wipe):
        """Any worker, from the Device: the owner marked this handheld as lost."""
        if wipe and credential.token not in self._obeyed:
            dm_lost.note(self.folder, credential.token)
            self._wake.set()

    def kick(self):
        self._wake.set()

    def web_opened(self):
        """UI thread: KISEKI Web opened, often right after accepting the Web's new terms: try again now."""
        with self._lock:
            if self.state == 'terms':
                self._next = self.clock()
            self.files.terms_seen()
        self.ask_courses()

    def recover_soon(self):
        """UI thread: the recorder left a recording unclosed (card trouble). Recover it once quiet."""
        self._recover_at = self.clock() + RECOVER_AGAIN
        self._wake.set()

    def sync_now(self):
        """「今すぐ同期」: send every closed run now in the auto-send format, those given up on too. False while
        off, queued or running."""
        with self._lock:
            if not self.on or self.rushing or self.syncing:
                return False
            self.rushing = True
            self.skipped.clear()
            self._errors.clear()
            self._drops.clear()
            self._later.clear()
            self._next = 0  # The owner asked: retry now rather than after the backoff.
            self.files.terms_seen()
            if self.state in ('waiting', 'terms'):
                self.state = 'idle'
        self.ask_courses()
        return True

    def start(self):
        self._thread = Thread(target=self._run, name='kiseki-autosend', daemon=True)
        self._thread.start()

    def close(self):
        self._quit.set()
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(1)

    def enable(self, choice, stop=None, visibility='private'):
        """Web panel worker, only after explicit confirmation. B before this point cancels it all."""
        with self._lock:
            if stop is not None and stop.is_set():
                raise InterruptedError
            self._stop.set()  # Never finish an upload in the previous format.
            self.choice, self.visibility, self.changed = choice, visibility, True
            self.quick = True  # The confirmation says so.
            self.files.restart()
            self.state, self.reason = 'idle', ''
            self.skipped.clear()
            self.result = '', False
            self._failures = self._next = 0
        self._wake.set()

    def disable(self):
        with self._lock:
            self._stop.set()
            self._off()
            self.state, self.reason, self.pending = 'idle', '', 0
            self.result, self.rushing = ('', False), False

    def _off(self):
        self.choice, self.visibility, self.quick, self.changed = 'off', 'private', False, True

    def _run(self):
        _lower_priority()
        while not self._located.wait(.5):
            if self._quit.is_set():
                return
        self._recover_safely()
        while not self._quit.is_set():
            due = self._next if self._recover_at is None else min(self._next, self._recover_at)
            kicked = self._wake.wait(max(0, due - self.clock()))
            self._wake.clear()
            if self._quit.is_set():
                return
            if self._recover_at is not None and self.clock() >= self._recover_at:
                self._recover_at = None
                self._recover_safely()
                if not kicked and self.clock() < self._next:
                    continue
            if self.state in ('waiting', 'terms') and self.clock() < self._next and not self.rushing:
                continue  # A closed session never shortens the backoff; 「今すぐ同期」 does.
            try:
                delay = self.step()
            except Exception as exc:  # noqa: BLE001 - a dead worker would leave a stale status forever.
                # The type only: messages may carry server text or credentials.
                print(f'kiseki-autosend: unexpected {type(exc).__name__}', file=sys.stderr, flush=True)
                delay = self._retry('エラー')
            self._next = self.clock() + delay

    def _halt(self, reason):
        self.state, self.reason, self.pending = 'stopped', _FATAL[reason], 0
        if reason in _OFF:
            self._off()
        if reason in LINK_LOST:
            self._expiry()  # The owner's own courses go with the link.
        return PERIOD

    def _unlinked(self, reason):
        """The link was found to be over outside a pass."""
        if self.on:
            self._halt(reason)
        else:
            self._expiry()

    def _retry(self, note='通信待ち'):
        self._failures += 1
        self.state, self.reason = 'waiting', note
        delay = min(MAX_RETRY, FIRST_RETRY * 2 ** (self._failures - 1))
        return max(delay, self.device.retry_at - monotonic())  # Honour Retry-After.

    def step(self):
        """One pass over the queue, stopping at the first failure. Returns seconds until the next."""
        set_flow('auto-send')  # Its link checks in app.log.
        with self._lock:
            rush = self.rushing
            if rush and (wait := self.device.retry_at - monotonic()) > 0:
                return wait  # The Web asked to wait (Retry-After): the sync starts then, and says so.
            self.rushing, self.syncing = False, rush
        try:
            return self._step(rush)
        finally:
            self.syncing = False  # Presses during the pass were ignored; from here one queues a sync.

    def _step(self, rush):
        self._expiry()
        if dm_lost.pending(self.folder):
            return self._wipe()
        if self.clock() >= self._ask_at and tells_lost(self.folder):
            self._ask_lost()
            if dm_lost.pending(self.folder):
                return self._wipe()
        if self.own is not None and self.parked and self.clock() >= self._courses_at and announced_courses(self.folder):
            self._ask_courses()
            if dm_lost.pending(self.folder):
                return self._wipe()
        with self._lock:
            if not self.on:
                return PERIOD
            if self.state == 'stopped':
                return PERIOD
            choice, stop = self.choice, Event()
            self._stop = stop
            key = Credential(self.folder)  # The one Web credential, shared with manual sends.
            try:
                loaded = key.load(strict=True)
            except OSError:
                return self._retry('エラー')  # TF1 trouble, not the link: never turns auto-send off.
            if loaded and key.token and key.target is not None:
                target = key.target
            elif not loaded and pending(self.folder):
                # A 0.5.0 link not migrated yet: its send-only key, in the format consented to.
                key = AutoKey(self.folder)
                if not key.load() or key.format != choice:
                    return self._halt('key')
                target = Target(key.handle, key.vehicle, key.expires)
            else:
                return self._halt('key')
        queue = self.runs()
        if not rush and (drive := self.drive):
            # Files of the recording that is not over (split, or before a restart) wait for its end.
            queue = [run for run in queue if drive_id(run[0]) != drive]
        now = self.clock()
        # A sync counts every run closed by now as past its grace period.
        self._seen = {path: now - self.grace if rush else self._seen.get(path, now) for path, _, _ in queue}
        later = [self._later.get(path, now) - now for path, _, _ in queue]
        self._awaits_stop, graces = False, set()
        waits = [max(self._wait(path, graces), left) for (path, _, _), left in zip(queue, later)]
        queue = [run for run, wait in zip(queue, waits) if wait <= 0]
        self.minutes = '〜'.join(str(grace // 60) for grace in sorted(graces))
        self.seldom = sum(left > 0 for left in later)
        self.waiting = sum(wait > 0 for wait in waits) - self.seldom
        if rush and not queue:
            self.result = '同期 未送信の走行はありません', False
        if not queue:
            self.state, self.pending = 'idle', 0
            later = self._raw_files(key, target, stop) if not isinstance(key, AutoKey) else None
            return min([PERIOD] + [max(1, wait) for wait in waits if wait > 0] + ([] if later is None else [later]))
        if not rush:
            return self._pass(key, target, choice, stop, queue)
        sent, self._reasons, self._passed, self.progress = self.sent, [], 0, (0, len(queue))
        try:
            return self._pass(key, target, choice, stop, queue)
        finally:
            sent = self.sent - sent
            failed = len(queue) - sent - self._passed
            reason = (self.reason if self.state in ('stopped', 'waiting', 'terms') else
                      self._reasons[0] if self._reasons else '後で再試行')
            # Turned off by the owner meanwhile: no stale line. Stopped by the pass itself: say what it did.
            self.result = ((f'同期 送信 {sent} 件・失敗 {failed} 件' + (f'（{reason}）' if failed else ''),
                            failed > 0) if self.on or self.state == 'stopped' else ('', False))
            self.progress = None

    def _raw_files(self, key, target, stop):
        try:
            return self.files.step(key, target, stop)
        except WebError as exc:
            if exc.reason == 'terms' and not stop.is_set():
                return self.files.await_terms(max(TERMS_RETRY, self.device.retry_at - monotonic()))
            if exc.reason in _FATAL and exc.reason != 'quota' and not stop.is_set():
                self._halt(exc.reason)
        except InterruptedError:
            return 0
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass  # The runs' own passes say what is wrong with the connection.
        return None

    def _ask_lost(self):
        self._ask_at = self.clock() + ASK_LOST
        key = Credential(self.folder)
        try:
            if not key.load() or not key.token or key.target is None:
                return
            self.device.probe(self._quit)
            self.device.recheck(key, key.target, self._quit)
        except WebError as exc:
            if exc.reason in LINK_LOST:
                self._unlinked(exc.reason)
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            self._ask_at = self.clock() + RETRY_ASKING

    def _ask_courses(self):
        self._courses_at = self.clock() + ASK_COURSES
        key, stop = Credential(self.folder), _Parked(self)
        try:
            if not key.load() or not key.token:
                return
            self.device.probe(stop)
            if self.device.supports_courses:
                answer = self.device.fetch_courses(key, self.own.state, stop)
                if stop.is_set():
                    raise InterruptedError
                self.own.take(answer, lambda: self._linked(key))
        except InterruptedError:
            self._courses_at = 0  # He drove off, or started a recording: once parked again.
        except WebError as exc:
            if exc.reason in LINK_LOST and exc.reason != 'forbidden':
                self._unlinked(exc.reason)
            else:
                self._courses_at = self.clock() + RETRY_ASKING
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            self._courses_at = self.clock() + RETRY_ASKING

    def _linked(self, key):
        """Whether the handheld was not unlinked since `key` was read."""
        now = Credential(self.folder)
        return now.load() and now.key == key.key and now.token is not None

    def _wipe(self):
        """The owner's order to delete what is recorded here (dm_lost): before anything else."""
        self._off()
        self.state, self.pending = 'lost', 0
        token = dm_lost.pending(self.folder)
        try:
            if dm_lost.carry_out(self.folder, self.roots(), lambda: self.where[2], self.device):
                self._obeyed.add(token)
                return PERIOD
        except WebError as exc:
            if exc.status in (401, 404):
                dm_lost.forget(self.folder)  # Nobody left to tell.
                self._obeyed.add(token)
                return PERIOD
        except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
        return max(PERIOD, self.device.retry_at - monotonic())

    def _wait(self, path, graces):
        """Seconds left of the run's grace period: from its .closed mark, at the latest from when this
        app run first saw it (or a sync passed it). `graces`: the period of each that still waits."""
        passed, grace = self.clock() - self._seen[path], self.grace
        try:
            passed = max(passed, self.wall() - os.stat(path.with_suffix('.closed'), follow_symlinks=False).st_mtime)
        except OSError:
            pass
        if passed < grace and self.quick and ended_in(path) == 'circuit':
            self._awaits_stop = True  # Before the look at `stands`: the UI sets that first and then looks here.
            if self.stands:
                grace = min(grace, CIRCUIT_GRACE)
        if passed < grace:
            graces.add(grace)
        return grace - passed

    def _expiry(self):
        """When the link ends; and once there is none, the owner's own courses go, too."""
        credential = Credential(self.folder)
        try:
            loaded = credential.load(strict=True)
            if self.own is not None and not (loaded and credential.token):
                self.own.forget()
        except OSError:
            return  # TF1 trouble: what was known stands.
        self.expires = credential.target.expires if loaded and credential.token and credential.target else None

    def _pass(self, key, target, choice, stop, queue):
        self.result = '', False
        self.state = 'sending'
        try:
            self.device.probe(stop)
            if not self.device.supports_auto:
                return self._halt('no_auto')  # Older Web: nothing is sent unattended.
            if choice == 'summary' and not self.device.supports_summary:
                return self._halt('unsupported')
            received, lost = self._ledger(), set()
            for i, (path, folder, device) in enumerate(queue):
                self.pending = len(queue) - i
                if self.progress:
                    self.progress = i + 1, len(queue)
                if folder in lost:
                    continue
                if path.name in received:
                    self._record(folder, path, *received[path.name], ledger=False)
                elif self._eligible(path):
                    try:
                        self._upload(key, target, folder, device, path, choice, stop)
                    except _CardLost:
                        lost.add(folder)  # Looked at again next pass; the other card goes on.
                else:
                    self._passed += 1
        except InterruptedError:
            self.state = 'idle'
            return 0  # Switched or turned off mid-upload: not a failure, and no wait.
        except WebError as exc:
            if stop.is_set():
                self.state = 'idle'
                return 0
            if exc.reason == 'busy':
                # Registering another large upload: wait as asked; not a failure of this run or the link.
                self.state, self.reason = 'waiting', BUSY_NOTE
                return max(1, self.device.busy_at - monotonic())
            if exc.reason == 'terms':
                # Not this run's or the link's fault: on again by itself once accepted, without a restart.
                self.state, self.reason, self.pending = 'terms', TERMS, 0
                return max(TERMS_RETRY, self.device.retry_at - monotonic())
            if exc.reason in _FATAL:
                return self._halt(exc.reason)
            return self._retry()
        except (OSError, HTTPException):
            return self._retry()
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return self._retry('Web の応答を確認中')  # Malformed reply, as on the manual path.
        self._failures = 0
        self.state, self.pending = 'idle', 0
        return PERIOD

    def roots(self):
        """(folder, device) of the active recording's card and both cards, each once."""
        folder, device, _ = self.where
        roots = []
        for root in [(folder, device), *self.cards()]:
            if root[0] is not None and all(root[0] != other for other, _ in roots):
                roots.append(root)
        return roots

    def _recover_safely(self):
        try:
            self._recover()
        except Exception as exc:  # noqa: BLE001 - as step(): one bad card never stops auto-send.
            print(f'kiseki-autosend: recovery {type(exc).__name__}', file=sys.stderr, flush=True)
            self.unrecovered = True

    def _recover(self):
        """At startup, and RECOVER_AGAIN after a pass that found a recording too recent: close recordings
        a crash, quit or sleep left open (never the active one), and let runs an older version could not
        read go back to auto-send."""
        failed, fresh = False, []
        for root, dev in self.roots():
            try:
                # Asked again per recording: one may start meanwhile (the UI updates `where`).
                failed |= bool(recover(root, dev, lambda: self.where[2], fresh=fresh)[1])
                readable_again(root, dev)
            except OSError:
                continue  # Missing or read-only card: its runs stay as they are.
        self.unrecovered = failed
        if fresh:
            self._recover_at = self.clock() + RECOVER_AGAIN

    def runs(self):
        """(path, folder, device) to auto-send from every mounted card: oldest first, those cut off again and again last."""
        active = self.where[2]
        found = []
        for root, dev in self.roots():
            try:
                found += [(path, root, dev) for path in unsent(root, dev, active) if path not in self.skipped]
            except OSError:
                continue  # Missing or changed card: the others are not held up.
        return sorted(found, key=lambda run: (self._drops.get(run[0], 0) // RUN_ATTEMPTS, run[0].name))

    def _eligible(self, path):
        """Re-checked right before preparing and sending: the owner may have acted meanwhile, or driven off."""
        return (path not in (self.held, self.where[2]) and not auto_excluded(path)
                and not os.path.lexists(path.with_suffix('.web.jsonl')) and self._wait(path, set()) <= 0)

    def _upload(self, key, target, folder, device, path, choice, stop):
        pace = _Pace(stop)
        position, utc = choice != 'detail', choice == 'full'
        try:
            if choice == 'summary':
                review, kind = prepare_summary(folder, path, pace), 'summary'
            else:
                # Every row and channel where the Web takes v2; otherwise the v1 downsampling (about 32,000 points).
                review, kind = detail(folder, path, position, utc, pace, self.device), 'detail'
        except Exception as exc:  # noqa: BLE001 - classified below, everything else re-raised.
            self._unprepared(exc, folder, device, path, stop)
            return
        if stop.is_set():
            raise InterruptedError
        if not self._eligible(path):
            self._passed += 1
            return
        # Link problems belong to the queue, never to this recording.
        self.device.recheck(key, target, stop)
        if self.device.visibility is not None and wider(self.device.visibility, self.visibility):
            raise WebError(_FATAL['visibility'], 'visibility')
        try:
            receipt, review = deliver(self.device, key, target, review, folder, path, pace, consent='standing')
        except Exists as exc:
            # Received from an earlier link: sent, and 詳細で送り直す is the owner's to choose (never automatic).
            self._errors.pop(path, None)
            self._record(folder, path, 'exists', {'id': exc.id, 'duplicate': True})
            return
        except WebError as exc:
            if exc.reason == V2_REFUSED and hasattr(review, 'pieces') and not self.device.supports_v2:
                # Not this owner (yet): the Device now builds v1. The same run again, in this pass.
                del review
                return self._upload(key, target, folder, device, path, choice, stop)
            if exc.reason in _PERSIST:
                return self._block(folder, path, exc.reason)
            if exc.reason == 'connection' or (exc.reason == 'server' and exc.status in _GATEWAY):
                self._drops[path] = drops = self._drops.get(path, 0) + 1
                if drops >= MANY_DROPS:
                    self._later[path] = self.clock() + SELDOM
            elif exc.reason in ('server', 'protocol', 'unconfirmed'):
                self._count(path)  # Three in a row: newer runs go first, this one after a restart.
            raise
        except (ValueError, KeyError, TypeError, AttributeError):
            self._count(path)
            raise
        held = {'schema': SUMMARY_SCHEMA} if kind == 'summary' else scope(
            review, position, utc, self.device)
        del review
        self._errors.pop(path, None)
        self._drops.pop(path, None)
        self._later.pop(path, None)
        self._record(folder, path, kind, receipt, held)

    def _unprepared(self, exc, folder, device, path, stop):
        """Why a recording could not be encoded: a stop, the card, a passing error, or its data."""
        if isinstance(exc, InterruptedError) or stop.is_set():
            raise InterruptedError from None  # Switched, turned off or exiting: the run is fine.
        if isinstance(exc, FileNotFoundError):
            self.skipped.add(path)  # Deleted meanwhile.
            self._passed += 1
        elif isinstance(exc, OSError):
            if not card_ready(folder, device):
                raise _CardLost from None  # The card, not this recording.
            if exc.errno != errno.ELOOP:
                self._count(path)  # EIO, EMFILE, EAGAIN...: retry later, never blame the data.
                raise exc
            self._block(folder, path, 'data')  # A symlinked part is never sent.
        elif isinstance(exc, TooLong):
            self._block(folder, path, 'too_long')  # Never thinned to fit: kept unsent.
        elif isinstance(exc, (ValueError, KeyError, IndexError, csv.Error, OverflowError, UnicodeDecodeError)):
            self._block(folder, path, 'data')  # Unreadable, changed or not summarisable: no other format.
        else:
            raise exc

    def _count(self, path):
        attempts = self._errors.get(path, 0) + 1
        self._errors[path] = attempts
        if attempts >= RUN_ATTEMPTS:
            self.skipped.add(path)  # Newer recordings go on; retried after a restart.

    def _block(self, folder, path, reason):
        self.skipped.add(path)
        self._reasons.append(BLOCKED[reason])
        try:
            exclude_auto(folder, path, True, reason)
        except OSError:
            pass  # Read-only card: skipped for this app run only.

    def _record(self, folder, path, kind, receipt, held=None, ledger=True):
        held = held or {}
        try:
            entry = mark_sent(folder, path, kind, receipt, **held)
        except FileNotFoundError:
            self.skipped.add(path)  # Deleted meanwhile: nothing left to mark.
            self._passed += 1
            return
        except OSError:
            self.skipped.add(path)
            if ledger:
                self._remember(path, kind, receipt, held)  # Received: never upload it again.
            return
        self.sent += 1
        self.files.look()
        self.receipts.put((path, kind, entry))

    def _remember(self, path, kind, receipt, held):
        line = json.dumps({'run': path.name, 'kind': kind, 'id': receipt['id'],
                           'duplicate': receipt['duplicate'], 'scope': held}) + '\n'
        try:
            fd = os.open(self.folder / LEDGER, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, line.encode())
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass

    def _ledger(self):
        """run name -> (kind, receipt, scope) the Web confirmed but the card did not store."""
        try:
            fd = os.open(self.folder / LEDGER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return {}
        result = {}
        with os.fdopen(fd, encoding='utf-8', errors='replace') as stream:
            for line in stream.read(1 << 20).splitlines():
                try:
                    entry = json.loads(line)
                    held = entry.get('scope') or {}
                    result[entry['run']] = (entry['kind'], {'id': entry['id'], 'duplicate': entry['duplicate']},
                                            held if isinstance(held, dict) else {})
                except (ValueError, KeyError, TypeError):
                    continue
        return result
