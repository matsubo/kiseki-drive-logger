# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Gamepad-only KISEKI Web. The credential is one owner-only file; the lock code is opt-in."""
from contextlib import suppress
import csv
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from math import ceil
from queue import Empty, SimpleQueue
import secrets
from threading import Event, Thread
from time import monotonic

from dm_sessions import (CONFIRM_DELAY, UploadState, additions, auto_exclusion, exclude_auto, has_more, held,
                         latest_receipt, mark_sent, narrows, received_runs, unsent)
from dm_web_api import FEATURES, Device, Exists, WebError, announced_more, describe, replace_supported, set_flow, tells_lost
from dm_web_auto import DEFAULT, FORMATS, LINK_LOST, SYNC_OFF, AutoSender, deliver, detail, scope
from dm_web_credential import Credential, another_account, clean_temp, note_account
from dm_web_files import network
from dm_web_legacy import forget_autosend, migrate, pending
from dm_web_lockcode import CODE_KEYS, CODE_MAX, CODE_MIN, PAUSE, TRIES, LockCode, riskier, weak
from dm_web_recording import SUMMARY_SCHEMA, excerpt_duration, prepare_excerpt, prepare_summary
from dm_web_v2 import TooLong
import dm_qr


# The lock is opt-in: the 0.5.0 code is asked for once to carry the link over, and leaving it
# (B, then X on the list: erase and pair again) is shown as plainly. Neither sets a lock code.
MIGRATE = '0.5.0 の連携を引き継ぐため、前のロックコードを 1 回だけ入力してください'
MIGRATED = 'Web 連携を移行しました。ロックコードは未設定（使う場合は設定から）'
LATER = 'Web 連携の移行はあとでもできます。自動送信はそのまま続きます'
UNLINKED = '先に「連携先の確認」で Web と連携してください'
# The root list leaves these to the app: groups, modes, back and closing settings.
_NAVIGATION = ('B', 'L1', 'R1', 'L2', 'R2', 'SELECT', 'Y', 'LEFT', 'RIGHT')
# Work on the handheld that may already be on disk when B is pressed: B waits for its result.
# A lock code check too: B must not let a wrong code go uncounted. ('enable' checks B itself.)
LOCAL = ('reset', 'migrate', 'check', 'lockcode', 'auto_off', 'exclude')
FILES_NEED_FULL = '「詳細＋位置＋日時」で自動送信をオンにすると使えます'
FILES_UNSAVED = '設定を保存できません。カードを確認してください'
PAGE = 5
# Screens that show or act on the confirmed link: left when auto-send finds the link gone.
_LINKED = ('linked', 'options', 'summary', 'review', 'confirm', 'excerpt', 'auto_confirm', 'auto_done', 'resend',
           'resend_confirm', 'bulk')
# Where A agrees (A 決定, B キャンセル, as everywhere in the app). Reached with A themselves, so an A
# before the screen is drawn or within CONFIRM_DELAY of its first frame (a habitual double press,
# or a slow frame) is dropped, never taken.
_CONSENT = ('confirm', 'resend_confirm', 'bulk', 'auto_confirm')
# Work whose result opens one of those screens: left too, its late result dropped with its worker.
_PREPARING = ('prepare', 'summary', 'excerpt')
# The list and the results: the screens where L2+R2 may start or stop recording. Never code entry,
# pairing, a consent or confirmation, or work in progress (a new screen stays out until added).
_SETTLED = ('root', 'done', 'exists', 'bulk_done', 'error', 'ghost', 'ghost_empty', 'auto_done')
UNSUPPORTED_REPLACE = 'この Web は送り直しに未対応です'
# One run cannot be replaced (or read): the others are still tried. Anything else stops the batch.
_PER_RUN = ('replace', 'conflict', 'gone', 'too_large', 'invalid', 'restart', 'exists')


def _what(kind, review=None, position=None, utc=None, speed=None):
    """What a manual send holds, for its app.log line: the format and choices, never values or the link."""
    schema = SUMMARY_SCHEMA if kind == 'summary' else getattr(review, 'schema', None)
    parts = [kind] + ([f'schema={schema}'] if schema else [])
    if kind != 'summary' and getattr(review, 'stride', None) is not None:
        parts.append(f'stride={review.stride}')
    parts += [f'{name}={"on" if value else "off"}'
              for name, value in (('position', position), ('utc', utc), ('speed', speed)) if value is not None]
    return ' '.join(parts)


def _outcome(receipt=None, exc=None):
    """How a manual send ended, for its app.log line: the receipt's ID or the refusal, never server text."""
    if exc is None:
        return f"{'replaced' if receipt.get('replaced') else 'duplicate' if receipt['duplicate'] else 'accepted'} {receipt['id']}"
    return describe(exc)


def _log(action, path, what, outcome):
    """One app.log line per run sent by hand (stdout goes to app.log)."""
    print(f'Web {action}: {path.stem}{" " + what if what else ""} -> {outcome}', flush=True)


def _abandoned(name, session, why):
    """A send flow given up before anything was sent (B, or a refusal on the way)."""
    print(f'Web {name}: {session.stem + " -> " if session else ""}abandoned: {why}', flush=True)


def _log_counts(sent, skipped, failed):
    print(f'Web bulk resend: sent {sent} skipped {skipped} failed {failed}', flush=True)


# Received by the Web, but its receipt could not be written next to the run.
UNSAVED = ' (not saved on the card)'
# Erasing the link waits so long (s) for the Web to end it too.
UNLINK_WAIT = 8
# Progress notices at most this often (seconds): the screen takes one notice a frame.
_PACE = .25
# Flows that end in a send: given up before it, they say so in app.log.
_SENDING = ('send', 'resend', 'bulk resend')
# Screens of a send flow before its final A (or 'working' on the link check or the body).
_BEFORE_SEND = ('options', 'summary', 'review', 'confirm', 'excerpt', 'resend', 'resend_confirm', 'bulk')


def _in_background(task):
    """task() in a daemon thread (quitting never waits for it); returns `wait(stop, idle)` for its
    result, which raises what task raised, or InterruptedError once `stop` is set. idle(): called
    every 0.1 s while it waits."""
    finished, box = Event(), []

    def run():
        try:
            box.append((True, task()))
        except BaseException as exc:  # noqa: BLE001 - handed to the waiter, raised there.
            box.append((False, exc))
        finally:
            finished.set()

    Thread(target=run, name='kiseki-web-ahead', daemon=True).start()

    def wait(stop, idle):
        while not finished.wait(.1):
            if stop.is_set():
                raise InterruptedError
            idle()
        ok, value = box[0]
        if ok:
            return value
        raise value

    return wait


def _quietly(look, root, *args):
    """look(root, ...), or nothing where the card fails."""
    try:
        return look(root, *args)
    except OSError:
        return []


def _within(seconds, task):
    """task() if it ends in time, else False; it then goes on by itself (name lookups know no timeout)."""
    box = []
    worker = Thread(target=lambda: box.append(task()), name='kiseki-web-unlink', daemon=True)
    worker.start()
    worker.join(seconds)
    return bool(box and box[0])


class _Steps:
    """One run's way to the Web for the working screen: its body made (NN%), sent (NN%), then the Web
    confirming. Noticed about four times a second, and whenever the step changes."""

    def __init__(self, notices, path):
        self.notices, self.stem = notices, path.stem
        self.said, self.total, self.sent_bytes = (None, -1.0), 1, 0

    def _say(self, step, fraction):
        now = monotonic()
        if step != self.said[0] or now - self.said[1] >= _PACE:
            self.said = step, now
            self.notices.put(('step', (self.stem, step, fraction)))

    def encoding(self, fraction):
        self._say('encode', fraction)

    def sending(self, review):
        """Before the body goes: its size, to say how much of it has."""
        pieces = getattr(review, 'pieces', None)
        self.total = max(1, sum(len(piece[0]) for piece in pieces) if pieces else len(review.body))
        self.sent_bytes = 0
        self._say('upload', 0.0)

    def sent(self, block):
        self.sent_bytes += block
        if self.sent_bytes >= self.total:
            self._say('confirm', 1.0)  # All of it out: the Web registers it before replying.
        else:
            self._say('upload', self.sent_bytes / self.total)


def _deliver(device, credential, target, review, folder, path, stop, notices, replace=None):
    """The reviewed body, sent by the person operating (v2 in one request or in parts, else v1 or summary): the receipt
    and the body it is for (dm_web_auto.deliver).

    A busy Web (503) is waited for as it asks and the same body sent again, the screen saying so.
    """
    steps = _Steps(notices, path)
    while True:
        try:
            steps.sending(review)
            return deliver(device, credential, target, review, folder, path, stop, consent=True, replace=replace,
                           recheck=True, sent=steps.sent)
        except WebError as exc:
            if exc.reason != 'busy':
                raise
            notices.put(('busy', device.busy_at))
            if stop.wait(max(1, device.busy_at - monotonic())):
                raise InterruptedError from None


class WebPanel:
    def __init__(self, config_dir: Path):
        self.folder = config_dir
        self.device = Device(features=config_dir / FEATURES)
        self.replaceable = False
        self.more = False  # The Web last seen takes more channels of the car,
        self.fuller = frozenset()  # and these runs (the one open here, or those of a batch) have some.
        clean_temp(config_dir)  # Before the auto-send worker exists: no write of ours is under way.
        # The app starts its thread. Turning it on needs the confirmation here; off never does.
        self.auto = AutoSender(config_dir)
        self.device.on_lost = self.auto.device.on_lost  # The worker carries the owner's order out.
        forget_autosend(config_dir)  # Merged into web.grant by an earlier migration.
        linked = Credential(config_dir)
        if linked.load() and linked.target is not None:
            note_account(config_dir, linked.target.handle, new=False)  # Linked before 0.8.5.
        # (summary, position, utc) as he last sent a whole run by hand, or None. The UI keeps it in settings.json.
        self.manual, self.changed = None, False
        self.ghost = None  # Controller-owned, RAM-only. Stage here, arm separately in Circuit.
        self.worker = None
        self.stop = None
        self.active = False
        # What the files say (see _load): a 0.5.0 credential encrypted under its 20-input code
        # waiting to be migrated once, any credential, a bearer, an optional lock code.
        self.legacy = self.saved = self.linked = self.coded = False
        self.renews = False  # Linked the standard way: the link ends 90 days after its last use, and with the erase.
        self.credential = None  # Loaded by the worker that last linked; RAM copy for sending.
        self.excluded = None  # None, 'owner' or the reason auto-send gave up on this run
        self.cursor = 0
        self.confirm_at = 0
        self.failures, self.retry_at = 0, 0  # Wrong codes in a row; entry pauses until retry_at.
        self.close()

    def open(self, session: Path | None = None, *, recordings_dir: Path | None = None):
        self.close()
        self.active = True
        self.session, self.directory = session, recordings_dir
        if session is not None:
            try:
                self.received = latest_receipt(recordings_dir, session)
            except OSError:
                pass
        self._load()
        self.cursor = 0  # Linking (settings) or sending (history), the usual reason to come here.
        self.auto.web_opened()  # Often right after accepting the Web's new terms.
        if self.legacy:
            self._ask('migrate', MIGRATE)

    def _load(self):
        """Link and lock code state from the files, not from what this panel last did.

        Workers, the auto-send worker and a 401 change the files; a cancelled worker may have.
        Read whenever the panel opens, returns to its list, and before every choice.
        """
        credential = Credential(self.folder)
        self.legacy = pending(self.folder)
        self.saved = credential.load() or self.legacy  # The 0.5.0 vault can be erased too.
        self.linked, self.renews = bool(credential.token), credential.refresh is not None
        self.coded = LockCode(self.folder).set
        self.replaceable = replace_supported(self.folder)  # Seen on the last connection to the Web.
        self.more = announced_more(self.folder)
        self.tells_lost = tells_lost(self.folder)
        self.fuller = (frozenset((self.session,)) if self.more and self.session is not None and has_more(self.session)
                        else frozenset())
        # The run's .noauto: the owner's 'owner', or why it cannot go (a send may just have marked it).
        self.excluded = auto_exclusion(self.session) if self.session is not None else None
        self.cursor = min(self.cursor, len(self.items) - 1)  # ロックコードを外す leaves the list.

    def _ask(self, mode, message='', after=None):
        """Code entry: 'migrate' (0.5.0), 'check' (the lock code), or a new code: 'new' then 'again'."""
        self.screen, self.mode, self.input, self.message, self.after = 'entry', mode, b'', message, after

    @property
    def entering(self):
        return self.screen in ('entry', 'quit')

    @property
    def settled(self):
        return self.screen in _SETTLED

    def _guard(self, change, before, after, action):
        """Run action now, or after the lock code when one is set (on disk, now) and the change is riskier."""
        self.coded = LockCode(self.folder).set
        if self.coded and riskier(change, before, after):
            self._ask('check', after=action)
        else:
            action()

    @property
    def items(self):
        resend = self.replaceable
        if self.session:
            if self.received is None:
                return 'send', 'exclude'
            # The Web holds it: sent again as it is, the same run conflicts (409). Only under another
            # link (another account or vehicle) is a plain send of use: last, never the default.
            # The batch for the other received runs is one press away, as in settings. Deleted on the
            # Web: nothing to replace.
            more = ('resend',) if resend and self.excluded != 'gone' and not self.held_in_full else ()
            # A Web not asked yet, or one without 詳細で送り直す: asking it comes first (A A is harmless).
            return more + (('resend_all',) if resend else ('probe',)) + ('exclude', 'send')
        return (('link', 'auto', 'sync') + (('ghost',) if self.ghost is not None else ())
                + (('resend_all',) if resend else ()) + ('code',) + (('uncode',) if self.coded else ()))

    @property
    def held_in_full(self):
        """The Web holds this run with everything 詳細で送り直す could add: nothing to send."""
        return self.received is not None and not additions(self.received, True, True, True,
                                                           self.session in self.fuller)

    def _usual(self):
        """(summary, position, utc) that sending a run begins with: what auto-send sends while it is on, else what he
        last sent by hand; before that the least."""
        choice = self.auto.choice
        summary, position, utc = (
            (choice == 'summary', choice in ('position', 'full'), choice == 'full') if self.auto.on
            else self.manual or (True, False, False))
        return summary and self.device.supports_summary, position, utc

    def resend_adds(self):
        """What 詳細で送り直す adds to the received run with the location and date chosen now."""
        return additions(self.received, self.position, self.utc, self.device.supports_v2,
                         self.session in self.fuller and bool(self.device.more))

    def bulk_runs(self):
        """The received runs a batch resend would add to, with the location and date chosen now."""
        v2, more = self.device.supports_v2, bool(self.device.more)
        return [run for run in self.bulk if additions(run[2], self.position, self.utc, v2, more and run[0] in self.fuller)
                and not narrows(run[2], self.position, self.utc, more)]

    def select(self, item):
        self.cursor = self.items.index(item)

    def _reset(self, message=''):
        if self.stop is not None:
            self.stop.set()
            self.stop = None
        self.notices = None
        self.flow = None  # The Web flow under way (link, send, resend, bulk resend, ghost, auto-send setup).
        self.screen, self.message = 'root', message
        self.code = self.qr = self.qr_image = self.target = self.review = self.receipt = None
        self.crowded = False  # The Web limits new codes; busy_until says when the next is asked for.
        self.recorded = True
        self.bulk, self.progress, self.outcome, self.busy_until = [], None, None, 0
        self.step = None  # (run stem, 'encode' | 'upload' | 'confirm', fraction) while one goes to the Web.
        self.excerpt_window = ''
        self.auto_cursor = self.auto_count = 0
        self.auto_choice = self.network = None
        self.others = 0  # Earlier runs left out of auto-send, as the link is another account's now.
        self.input, self.mode, self.first, self.after = b'', '', None, None
        self.summary = self.position = self.utc = self.excerpt = self.include_speed = False
        self.page = self.start_s = self.max_start = 0
        if self.active:
            self._load()  # Also after a cancelled worker: what it did on disk shows.

    def close(self):
        self.active = False
        self._reset()
        self.session = self.directory = None
        self.received = None  # The run's latest Web receipt: 詳細で送り直す replaces it.

    def _run(self, action, task):
        # A worker owns its cancellation event and mailbox. After navigation no late
        # response can repopulate this panel or re-enable a previously approved upload.
        stop = self.stop = Event()
        notices = self.notices = SimpleQueue()
        self.screen, self.message = 'working', action
        auto = self.auto
        name = self.flow or action
        # Before a send flow's own send (_send and _bulk log how those ended), giving up is logged here.
        abandon = name in _SENDING and action not in ('send', 'bulk')
        session = self.session if name != 'bulk resend' else None

        def run():
            set_flow(name)  # Its link checks in app.log.
            try:
                result = task(stop, notices)
            except WebError as exc:
                if exc.reason in LINK_LOST:
                    auto.disable()  # A 401 dropped the bearer, or the link moved: consent went with it.
                result = ('error', str(exc))
                gave_up = exc
            except TooLong as exc:
                result = ('error', str(exc))  # Never thinned to fit: the run stays unsent.
                gave_up = exc
            except (OSError, HTTPException, csv.Error, ValueError, KeyError, TypeError, AttributeError,
                    OverflowError, RecursionError) as exc:
                gave_up = exc
                message = {'reset': '保存先を確認してください', 'check': '設定フォルダを確認してください',
                           'migrate': '設定フォルダを確認してください', 'lockcode': '設定フォルダを確認してください',
                           'prepare': '終了・保存済みの記録を確認してください',
                           'excerpt': '選択区間に GPS 記録が 2 点以上必要です',
                           'ghost': 'ゴーストを受信できません。接続と許可を確認',
                           'summary': '要約できません。速度の連続観測か温度が必要です',
                           'send': 'Web の「連携の一覧」と走行履歴を確認', 'link': 'Wi-Fi・本体時刻・Web の「連携の一覧」を確認',
                           'bulk': 'Web の「連携の一覧」と走行履歴を確認',
                           'auto': 'Wi-Fi・本体時刻・Web の「連携の一覧」を確認', 'exclude': '記録先の SD カードを確認',
                           'enable': '設定フォルダを確認してください', 'auto_off': '設定フォルダを確認してください'}
                result = ('error', message[action])
            else:
                gave_up = None
            if not stop.is_set():
                if gave_up is not None and abandon:
                    _abandoned(name, session, describe(gave_up))
                notices.put(result)

        # Network work cancelled with B may still wait on its socket: it holds neither the panel nor
        # quitting (daemon). Local file work is never cancelled and always finishes.
        local = action in LOCAL
        self.worker = Thread(target=run, name='kiseki-web', daemon=not local)
        self.worker.stop, self.worker.local = stop, local
        self.worker.start()

    @property
    def occupied(self):
        """A worker that still counts: running, and local or not cancelled."""
        worker = self.worker
        return bool(worker and worker.is_alive() and (worker.local or not worker.stop.is_set()))

    def _notice(self, kind, data):
        if kind == 'code':
            self.code, self.deadline, self.qr = data
            self.qr_image = None  # Drawn once, with its first frame.
            self.crowded, self.busy_until = False, 0
            self.screen = 'code'
            return
        if kind == 'progress':
            self.progress, self.step = data, None  # Still working: the batch goes on, with its next run.
            return
        if kind == 'others':
            self.others = data  # Still working.
            return
        if kind == 'step':
            self.step = data  # Still working: (run, step, fraction) of the run under way.
            return
        if kind == 'crowded':
            self.crowded, self.busy_until = True, data
            return
        if kind == 'busy':
            self.busy_until = data  # Still working: the same body goes again after Retry-After.
            return
        self.code = self.qr = self.qr_image = self.notices = self.stop = None
        if kind == 'wrong':
            self.failures += 1
            self.screen, self.message = 'entry', 'ロックコードが違います'
            if self.failures >= TRIES:
                self.failures, self.retry_at = 0, monotonic() + PAUSE
                self.message = f'{TRIES} 回違いました。{PAUSE} 秒待ってから入力してください'
            return
        if kind in ('verified', 'migrated'):
            self.failures = 0
        if kind == 'verified':
            after = self.after
            self._reset()
            after()
        elif kind == 'migrated':
            self._reset(MIGRATED)
        elif kind == 'lockcode':
            self._reset({'set': 'ロックコードを設定しました', 'changed': 'ロックコードを変更しました',
                         None: 'ロックコードを外しました'}[data])
        elif kind == 'target':
            self.credential, self.target = data
            self.saved = self.linked = True
            self.renews = getattr(self.credential, 'refresh', None) is not None
            self.summary, self.position, self.utc = self._usual() if self.session else (False,) * 3
            self.screen = 'options' if self.session else 'linked'
        elif kind == 'probed':
            # What the Web offers is noted by the link check: the list follows it.
            self.credential, self.target = data
            self._reset('' if replace_supported(self.folder) else UNSUPPORTED_REPLACE)
        elif kind == 'resend':
            # Location and date default on: the run was received without them, or thinned.
            self.credential, self.target = data
            self.position = self.utc = True
            self.screen = 'resend'
        elif kind == 'bulk':
            self.credential, self.target, self.bulk, self.fuller = data
            self.position = self.utc = True
            self._consent('bulk')
        elif kind == 'resend_review':
            self.review = data
            self._consent('resend_confirm')
        elif kind == 'bulk_done':
            self.outcome, self.screen = data, 'bulk_done'
        elif kind == 'exists':
            (self.receipt, self.recorded, self.received), self.review, self.screen = data, None, 'exists'
        elif kind == 'ghost':
            if data is None:
                self.ghost.clear()
                self.screen = 'ghost_empty'
            else:
                try:
                    self.ghost.stage(data)
                    self.screen = 'ghost'
                except ValueError:
                    self.ghost.clear()
                    self._reset('ゴーストの形式または有効期限を確認してください')
                    self.screen = 'error'
        elif kind == 'excerpt':
            self.max_start, self.screen = data, 'excerpt'
        elif kind in ('review', 'summary'):
            self.review, self.screen = data, kind
            if self.excerpt:
                span = data.ranges[0]
                self.excerpt_window = f'{span.first / 1e9:.3f} - {span.last / 1e9:.3f} 秒  /  {span.count} 点'
        elif kind == 'done':
            (self.receipt, self.recorded, received), self.review, self.screen = data, None, 'done'
            self.received = received or self.received
        elif kind == 'reset':
            self.credential = None
            self._reset('連携を解除し、本体からも消去しました' if data else '本体の連携情報を消去しました')
        elif kind == 'auto_check':
            self.auto_choice, (self.credential, self.target), self.auto_count = data
            self._consent('auto_confirm')
        elif kind == 'auto_on':
            self.screen = 'auto_done'
        elif kind == 'auto_off':
            self._reset('自動送信をオフにしました')
        elif kind == 'exclude':
            self.excluded = 'owner' if data else None
            self._reset('この走行は自動送信しません' if data else 'この走行も自動送信の対象です')
        else:
            self._reset(data)
            self.screen = 'error'

    def update(self, speed_kmh: float | None):
        self.device.update_speed(speed_kmh)
        if self.device.ghost_invalidated.is_set():
            self.device.ghost_invalidated.clear()
            if self.ghost is not None:
                self.ghost.clear()
        if self.auto.device.ghost_invalidated.is_set():
            # Auto-send found the link revoked, expired or moved: treat it as the panel finding it.
            self.auto.device.ghost_invalidated.clear()
            if self.ghost is not None:
                self.ghost.clear()
            self.target = None
            if self.screen in _LINKED or (self.screen == 'working' and self.message in _PREPARING):
                self._reset('Web 連携を確認してください')
        if not self.active:
            return
        while self.notices is not None:  # All that came since the last frame (progress comes often).
            try:
                self._notice(*self.notices.get_nowait())
            except Empty:
                break
        if self.screen == 'code' and monotonic() >= self.deadline:
            self._reset('連携コードの期限が切れました')
        if self.screen == 'ghost' and not self.ghost.loaded:
            self.screen = 'ghost_empty'
        if self.target and self.screen not in ('done', 'working') and self.target.expires <= datetime.now(timezone.utc):
            self._reset('連携期限切れ。Web の「連携の一覧」を確認')

    def _code(self, button):
        """Code entry: L1 deletes the last input, SELECT enters it (20 inputs enter by themselves)."""
        if monotonic() < self.retry_at:
            self.input = b''
            self.message = f'{ceil(self.retry_at - monotonic())} 秒待ってから入力してください'
            return
        if button == 'L1':
            self.input = self.input[:-1]
        elif button in CODE_KEYS:
            self.input += bytes([CODE_KEYS.index(button)])
            self.message = ''
            if len(self.input) == CODE_MAX:
                self._submit()
        elif button == 'SELECT':
            self._submit()

    def _submit(self):
        code, folder, auto = self.input, self.folder, self.auto
        if len(code) < CODE_MIN:
            self.message = f'{CODE_MIN} 個以上入力してください'
            return
        self.input = b''
        if self.mode == 'migrate':
            def move(stop, notices):
                try:
                    consented = migrate(folder, code)[1]
                except ValueError:
                    return 'wrong', None  # Wrong code (or an unreadable vault): nothing changed.
                if auto.on and auto.choice != consented:
                    # 0.5.0 bound auto-send to its send-only key: without it (or in another format)
                    # there is no consent for this link. Turning it on again asks the owner.
                    auto.disable()
                return 'migrated', None

            self._run('migrate', move)
        elif self.mode == 'check':
            self._run('check', lambda stop, notices: ('verified' if LockCode(folder).verify(code) else 'wrong', None))
        elif self.mode == 'new':
            self.first, self.mode, self.message = code, 'again', ''
        elif not secrets.compare_digest(self.first, code):
            self.first, self.mode, self.message = None, 'new', '一致しません。最初から入力してください'
        elif weak(code):
            self.screen, self.confirm_at = 'weak', monotonic()  # Accepted only with Y.
        else:
            self._store()

    def _store(self):
        code, folder, changed = self.first, self.folder, self.coded
        self.first = None
        self._run('lockcode', lambda stop, notices: ('lockcode', LockCode(folder).store(code)
                                                     or ('changed' if changed else 'set')))

    def _link(self, then=None, pair=False, flow='link'):
        """Confirm the link (activate). pair: a new 連携コード, only from behind the 'link' guard.

        flow: what it starts (send, resend, bulk resend, ghost, auto-send setup), named in app.log.
        """
        if self.legacy:
            self._ask('migrate', MIGRATE)
            return
        if self.occupied:
            self.message = '前の処理を終了しています'
            return
        self.flow = flow
        folder, device, auto = self.folder, self.device, self.auto

        def link(stop, notices):
            credential = Credential(folder)
            loaded = credential.load()
            before = credential.target
            if not credential.token:
                if not pair:
                    raise WebError(UNLINKED)  # Dropped after the press: pairing needs the guard.
                if not loaded:
                    credential.create()  # First link: a new installation key, nothing else to set up.

            def show(code, deadline, address=None):
                if code is None:
                    notices.put(('crowded', deadline))
                    return
                notices.put(('code', (code, deadline, address and dm_qr.encode(address))))

            target = device.link(credential, stop, show if pair else None)  # None: activate only.
            if another_account(folder, target.handle):
                self.manual, self.changed = None, True  # What the last owner sent by hand is no choice of this one.
                # Earlier runs are the last owner's: none goes to this account by itself.
                left = [(root, path) for root, dev in auto.roots() for path in _quietly(unsent, root, dev, auto.where[2])]
                for root, path in left:
                    _quietly(exclude_auto, root, path, True)
                if left:
                    notices.put(('others', len(left)))
                if auto.own is not None:
                    auto.own.forget()  # Theirs, too.
            note_account(folder, target.handle)
            if before is None or (before.handle, before.vehicle) != (target.handle, target.vehicle):
                # A new pairing, or the Web moved the link: auto-send was consented to for another
                # account or vehicle. Off before the worker can see the new target.
                auto.disable()
            if stop.is_set():
                raise InterruptedError  # Cancelled (B): the link may be erased by now; write nothing.
            credential.remember(target)
            auto.ask_courses()
            return then(credential, target, stop) if then else ('target', (credential, target))

        self._run('link', link)

    def act(self, button: str) -> bool:
        if not self.active or (self.screen == 'root' and button in _NAVIGATION):
            return False
        screen = self.screen
        if screen == 'working' and self.message in LOCAL:
            return True  # Its result comes in a moment; cancelling could hide what is already done.
        if screen in _CONSENT and button == 'A' and (self.confirm_at is None
                                                      or monotonic() - self.confirm_at < CONFIRM_DELAY):
            return True  # Not shown yet, or just: a habitual second press lands here and is dropped.
        if screen in ('reset', 'weak', 'quit') and monotonic() - self.confirm_at < CONFIRM_DELAY:
            return True  # A habitual second press lands here and is dropped.
        if screen == 'quit':
            if button == 'Y':
                self._reset(LATER if self.mode == 'migrate' else '')
            elif button == 'B':
                self.screen = 'entry'  # 続ける, with what was entered.
        elif screen == 'weak':
            if button == 'Y':
                self._store()
            elif button == 'B':
                self._ask('new')  # Choose another code.
        elif screen == 'entry' and button == 'B':
            # B is not a code button. Pressed by mistake mid-entry, it asks before dropping anything.
            if self.input or self.mode == 'again':
                self.screen, self.confirm_at = 'quit', monotonic()
            else:
                self._reset(LATER if self.mode == 'migrate' else '')
        elif screen == 'entry':
            self._code(button)
        elif button == 'B' or (screen == 'reset' and button == 'X'):
            if self.flow in _SENDING and (screen in _BEFORE_SEND
                                          or screen == 'working' and self.message not in ('send', 'bulk')):
                _abandoned(self.flow, self.session if self.flow != 'bulk resend' else None,
                           f'B on {screen}' if screen != 'working' else
                           'B during the link check' if self.message == 'link' else 'B while preparing')
            self._reset('中止しました。Web の「連携の一覧」と履歴を確認' if self.stop else '')
        elif screen == 'root':
            if button in ('UP', 'DOWN'):
                self.cursor = (self.cursor + (1 if button == 'DOWN' else -1)) % len(self.items)
                self.message = ''
            elif button == 'A':
                self._item(self.items[self.cursor])
            elif button == 'X':
                self._erase()
        elif screen == 'exclude' and button == 'A':
            args = self.directory, self.session, self.excluded is None
            # Back into auto-send lets the run leave the handheld: a riskier change.
            self._guard('exclude', self.excluded is not None, args[2], lambda: self._run(
                'exclude', lambda stop, notices: ('exclude', exclude_auto(*args) or args[2])))
        elif screen == 'reset' and button == 'Y':
            self.credential = None
            self.manual, self.changed = None, True  # Another account or owner may come next.
            if self.ghost is not None:
                self.ghost.clear()
            folder, auto, device = self.folder, self.auto, self.device

            def reset(stop, notices):
                auto.disable()  # It sends with the credential being erased.
                credential = Credential(folder)
                refresh = credential.refresh if credential.load() else None
                credential.delete()  # Or a 0.5.0 vault not migrated yet,
                forget_autosend(folder)  # and its auto-send key.
                if auto.own is not None:
                    auto.own.forget(erased=True)  # Last: an answer under way finds no link any more.
                return 'reset', refresh is not None and _within(UNLINK_WAIT, lambda: device.unlink(refresh))

            self._run('reset', reset)
        elif screen == 'auto':
            self._auto(button)
        elif screen == 'auto_confirm' and button == 'A':
            choice, auto, visibility = self.auto_choice, self.auto, self.target.visibility
            told = self.files_said

            def enable(stop, notices):
                auto.enable(choice, stop, visibility)
                if told and not auto.files.told:
                    auto.files.choose(told=True)
                return 'auto_on', None

            self._run('enable', enable)
        elif screen == 'files' and button == 'A':
            self._choose_files('off', not self.auto.files.off, more=self.auto.files.off, told=True)
        elif screen == 'files' and button == 'Y' and self.auto.files.on:
            self._choose_files('delete', not self.auto.files.delete, more=not self.auto.files.delete)
        elif screen == 'files' and button == 'X' and self.tethered:
            self._choose_files('networks', (*self.auto.files.networks, self.network.mark), more=True)
        elif screen == 'linked' and button == 'X' and self.device.supports_ghost and self.ghost is not None:
            # A failed refresh must never leave an older or withdrawn slot usable.
            self.ghost.clear()
            self.flow = 'ghost'
            credential, target = self.credential, self.target
            self._run('ghost', lambda stop, notices: ('ghost', self.device.fetch_ghost(credential, target, stop)))
        elif screen == 'options':
            if button == 'R1':
                self.summary = self.position = self.utc = False
                self.excerpt = True
                args = self.directory, self.session
                self._run('excerpt', lambda stop, notices: ('excerpt', excerpt_duration(*args, stop)))
            elif button in ('LEFT', 'RIGHT') and self.device.supports_summary:
                if button == 'LEFT':
                    self.summary, self.position, self.utc = True, False, False
                elif self.summary:
                    self.summary, (_, self.position, self.utc) = False, self._usual()
            elif button == 'X' and not self.summary:
                self.position = not self.position
            elif button == 'Y' and not self.summary:
                self.utc = not self.utc
            elif button == 'A' and self.summary:
                args = self.directory, self.session
                self._run('summary', lambda stop, notices: ('summary', prepare_summary(*args, stop)))
            elif button == 'A':
                args = self.directory, self.session, self.position, self.utc
                device, niceness = self.device, self._niceness()
                self._run('prepare', lambda stop, notices: ('review', detail(
                    *args, stop, device, niceness=niceness, progress=_Steps(notices, args[1]).encoding)))
        elif screen == 'excerpt':
            if button == 'X':
                self.position = not self.position
            elif button == 'Y':
                self.utc = not self.utc
            elif button == 'L1':
                self.include_speed = not self.include_speed
            elif button in ('LEFT', 'RIGHT', 'UP', 'DOWN'):
                step = {'LEFT': -60, 'RIGHT': 60, 'UP': 10, 'DOWN': -10}[button]
                self.start_s = max(0, min(self.max_start, self.start_s + step))
            elif button == 'A' and self.position:
                args = self.directory, self.session
                options = dict(start_s=self.start_s, position=self.position, utc=self.utc, speed=self.include_speed)
                self._run('excerpt', lambda stop, notices: ('review', prepare_excerpt(*args, stop, **options)))
        elif screen == 'summary' and button == 'A':
            self._consent('confirm')
        elif screen == 'review':
            if button == 'LEFT':
                self.page = max(0, self.page - 1)
            elif button == 'RIGHT':
                self.page = (len(self.review.ranges) - 1) // PAGE  # The car alone may give a hundred.
            elif button == 'A':
                if (self.page + 1) * PAGE >= len(self.review.ranges):
                    self._consent('confirm')
                else:
                    self.page += 1
        elif screen in ('confirm', 'resend_confirm') and button == 'A':
            self._send(replace=self.received['id'] if screen == 'resend_confirm' else None)
        elif screen == 'resend':
            location, date = held(self.received)
            if button == 'X' and location:
                self.message = '前回は緯度・経度を送っています。減らせません'
            elif button == 'Y' and date:
                self.message = '前回は GPS 日時を送っています。減らせません'
            elif button == 'X':
                self.position, self.message = not self.position, ''
            elif button == 'Y':
                self.utc, self.message = not self.utc, ''
            elif button == 'A' and self.resend_adds():
                args = self.directory, self.session, self.position, self.utc
                device, niceness = self.device, self._niceness()
                self._run('prepare', lambda stop, notices: ('resend_review', detail(
                    *args, stop, device, niceness=niceness, progress=_Steps(notices, args[1]).encoding)))
        elif screen == 'bulk':
            if button == 'X':
                self.position = not self.position
            elif button == 'Y':
                self.utc = not self.utc
            elif button == 'A' and self.bulk_runs():
                self._bulk()
        elif screen in ('error', 'done', 'linked', 'ghost', 'ghost_empty', 'auto_done', 'exists',
                        'bulk_done') and button == 'A':
            self._reset()
        return True

    @property
    def visibility(self):
        """Who will see a run sent now, or None while it is not known (nothing was asked of the Web yet)."""
        return None if self.target is None else self.target.visibility

    def _consent(self, screen):
        self.screen, self.confirm_at = screen, None  # Stamped when first drawn (see draw).

    def _send(self, replace=None):
        """The final consent (A): one reviewed run, or its replacement for the received one."""
        credential, target, review, device = self.credential, self.target, self.review, self.device
        directory, session, unreadable, auto = self.directory, self.session, self.excluded == 'data', self.auto
        kind = 'excerpt' if self.excerpt else 'summary' if self.summary else 'detail'
        position, utc = self.position, self.utc
        if replace is None and kind != 'excerpt' and self.manual != (self.summary, position, utc):
            self.manual, self.changed = (self.summary, position, utc), True
        action = 'send' if replace is None else 'resend'
        what = _what(kind, review, *((self.position, self.utc) if kind != 'summary' else ()),
                     **({'speed': self.include_speed} if kind == 'excerpt' else {}))

        def send(stop, notices):
            try:
                receipt, sent = _deliver(device, credential, target, review, directory, session, stop, notices, replace)
            except Exists as exc:
                # Received from an earlier link: sent. 詳細で送り直す can replace it.
                receipt = {'id': exc.id, 'duplicate': True}
                try:
                    result = 'exists', (receipt, True, mark_sent(directory, session, 'exists', receipt))
                except OSError:
                    result = 'exists', (receipt, False, None)
                _log(action, session, what, _outcome(exc=exc) + ('' if result[1][1] else UNSAVED))
                return result
            except Exception as exc:  # Logged here; shown by _run as before.
                _log(action, session, what, _outcome(exc=exc))
                if isinstance(exc, WebError) and exc.reason == 'gone':
                    with suppress(OSError):  # Deleted on the Web: said beside the run, never offered again.
                        exclude_auto(directory, session, True, 'gone')
                raise
            held = ({} if kind == 'excerpt' else {'schema': SUMMARY_SCHEMA} if kind == 'summary'
                    else scope(sent, position, utc, device)) | ({} if replace is None else {'replaced': True})
            # The Web has the session even if the panel was left; keep the device status in step.
            try:
                entry = mark_sent(directory, session, kind, receipt, **held)
                if unreadable:
                    exclude_auto(directory, session, False)  # Read after all (an older version's mark).
                auto.files.look()
                result = 'done', (receipt, True, entry)
            except OSError:
                result = 'done', (receipt, False, None)
            _log(action, session, what, _outcome(receipt) + ('' if result[1][1] else UNSAVED))
            return result

        self._run('send', send)

    def _bulk(self):
        """送信済みの走行を詳細で送り直す: each chosen run in turn, by the person operating (never auto-send)."""
        credential, target, device, auto = self.credential, self.target, self.device, self.auto
        runs, position, utc, niceness = self.bulk_runs(), self.position, self.utc, self._niceness
        # Received runs this batch leaves out, and why (the confirmation counted only the others).
        left = [(path, 'would send less than the Web holds' if narrows(receipt, position, utc, bool(device.more))
                 else 'nothing to add')
                for path, _, receipt in self.bulk if all(path != run[0] for run in runs)]

        def resend(stop, notices):
            counts = {'done': 0, 'failed': 0, 'skipped': len(left)}
            reasons = []
            for path, why in left:
                _log('bulk resend', path, '', f'skipped ({why})')
            # The next run's body is encoded while this one uploads, one run ahead at most; `later`
            # ends that encode with the batch (or B, which also stops waiting for it). Its progress
            # is kept in `made` and shown once the batch waits for it.
            later, ahead, made = Event(), {}, {}

            def prepare(k, until, progress):
                path, folder, _ = runs[k]
                return detail(folder, path, position, utc, until, device, niceness=niceness(), progress=progress)

            def body(k):
                steps, waiting = _Steps(notices, runs[k][0]), ahead.pop(k, None)
                if waiting:
                    body = waiting(stop, lambda: steps.encoding(made.get(k, 0.0)))
                else:
                    body = prepare(k, stop, steps.encoding)
                # Not while the recorder is on: the next run waits its turn, at its lower priority.
                if k + 1 < len(runs) and not auto.recording and runs[k + 1][0] != auto.where[2]:
                    ahead[k + 1] = _in_background(lambda: prepare(k + 1, later, lambda f: made.__setitem__(k + 1, f)))
                return body

            def one(k, path, folder, receipt):
                """How run k went (logged), or None once a failure stops the batch."""
                review = None
                while True:
                    try:
                        if review is None:
                            review = body(k)
                        result, review = _deliver(device, credential, target, review, folder, path, stop, notices,
                                                  receipt['id'])
                        outcome = _outcome(result)
                        try:
                            mark_sent(folder, path, 'detail', result, **scope(review, position, utc, device),
                                      replaced=True)
                        except OSError:
                            reasons.append('本体の履歴に送信済みを記録できませんでした')
                            outcome += UNSAVED
                        counts['done'] += 1
                    except WebError as exc:
                        if exc.reason == 'limited':
                            if stop.wait(max(1, device.retry_at - monotonic())):
                                raise InterruptedError from None
                            continue  # 30 uploads a minute: the same run again once allowed.
                        outcome = _outcome(exc=exc)
                        if exc.reason in LINK_LOST:
                            _log('bulk resend', path, _what('detail', review, position, utc), outcome)
                            raise  # The link is gone: auto-send goes off with it (see _run).
                        if exc.reason == 'gone':
                            with suppress(OSError):  # Deleted on the Web: not in the next batch.
                                exclude_auto(folder, path, True, 'gone')
                        counts['failed'] += 1
                        reasons.append(str(exc))
                        if exc.reason not in _PER_RUN:
                            _log('bulk resend', path, _what('detail', review, position, utc), outcome)
                            for rest, _, _ in runs[k + 1:]:
                                _log('bulk resend', rest, '', 'not tried (the batch stopped)')
                            counts['failed'] += len(runs) - k - 1  # Wi-Fi, the Web or its quota: the rest wait.
                            return None
                    except InterruptedError:
                        _log('bulk resend', path, _what('detail', review, position, utc), 'cancelled')
                        raise
                    except TooLong as exc:
                        counts['failed'] += 1
                        reasons.append(str(exc))
                        outcome = _outcome(exc=exc)
                    except (OSError, csv.Error, ValueError, KeyError, TypeError, OverflowError, UnicodeDecodeError) as exc:
                        counts['failed'] += 1
                        reasons.append('記録を送れる形にできません')
                        outcome = _outcome(exc=exc)
                    except Exception as exc:  # Logged here; it ends the batch in _run as before.
                        _log('bulk resend', path, _what('detail', review, position, utc), _outcome(exc=exc))
                        raise
                    _log('bulk resend', path, _what('detail', review, position, utc), outcome)
                    return outcome

            stopped = False
            try:
                for k, (path, folder, receipt) in enumerate(runs):
                    notices.put(('progress', (k + 1, len(runs))))
                    if path == auto.where[2]:
                        ahead.pop(k, None)
                        counts['skipped'] += 1
                        _log('bulk resend', path, '', 'skipped (recording now)')
                        continue
                    if one(k, path, folder, receipt) is None:
                        stopped = True
                        break
            finally:
                later.set()
            auto.files.look()
            _log_counts(counts['done'], counts['skipped'], counts['failed'])
            # Stopped: why it stopped. Else the first run's reason that failed.
            reason = reasons[-1] if stopped else reasons[0] if reasons else ''
            return 'bulk_done', (counts['done'], counts['failed'], reason)

        self._run('bulk', resend)

    def _niceness(self):
        """The encoder's, asked as each starts: lowered while the recorder is on (waiting for its
        first sample too); parked, nothing needs the cores more."""
        return 10 if self.auto.recording or self.auto.where[2] is not None else 0

    def _erase(self):
        """「連携情報を消去」: the group's one destructive action, confirmed only with Y."""
        if self.occupied:
            self.message = '前の処理を終了しています'
        elif not self.saved:
            self.message = '本体に連携情報はありません'
        else:
            def ask():
                self.screen, self.confirm_at = 'reset', monotonic()

            self._guard('erase', self.linked, False, ask)

    def _item(self, item):
        busy = self.occupied
        self._load()  # Decided from the files at press time.
        if item in ('link', 'send'):
            # A new pairing may attach the handheld to another account or vehicle.
            linked = self.linked
            name = 'send' if item == 'send' else 'link'
            self._guard('link', linked, not linked, lambda: self._link(pair=not linked, flow=name))
        elif item == 'sync':
            # Only what auto-send would do anyway, without its grace period: no confirmation.
            if not self.auto.on:
                self.message = SYNC_OFF
            else:
                self.auto.sync_now()  # Repeated presses are ignored until the pass has run.
        elif busy:
            self.message = '前の処理を終了しています'
        elif item == 'code':
            # Setting one needs nothing; changing it needs the current code.
            if self.coded:
                self._ask('check', after=lambda: self._ask('new'))
            else:
                self._ask('new')
        elif item == 'uncode':
            folder = self.folder
            self._ask('check', after=lambda: self._run(
                'lockcode', lambda stop, notices: ('lockcode', LockCode(folder).clear())))
        elif item in ('auto', 'exclude'):
            self.screen, self.message = item, ''
            self.auto_cursor = FORMATS.index(self.auto.choice if self.auto.on else DEFAULT)
        elif self.legacy:
            self._ask('migrate', MIGRATE)
        elif not self.linked:
            self.message = UNLINKED
        elif item == 'probe':
            self._link(lambda credential, target, stop: ('probed', (credential, target)))
        elif item in ('resend', 'resend_all'):
            device, auto = self.device, self.auto

            def check(credential, target, stop):
                if not device.supports_replace:
                    raise WebError(UNSUPPORTED_REPLACE)
                if item == 'resend':
                    return 'resend', (credential, target)
                runs, fuller = [], set()
                for folder, dev in auto.roots():  # Both cards, as auto-send sees them.
                    try:
                        runs += [(path, folder, receipt) for path, receipt in received_runs(folder, dev, auto.where[2])
                                 if auto_exclusion(path) != 'gone']  # Deleted on the Web: nothing to replace.
                    except OSError:
                        continue
                if device.more:
                    fuller = {path for path, _, _ in runs if has_more(path)}
                return 'bulk', (credential, target, runs, frozenset(fuller))

            self._link(check, flow='resend' if item == 'resend' else 'bulk resend')
        else:
            # A failed refresh must never leave an older or withdrawn slot usable.
            self.ghost.clear()
            device = self.device
            self._link(lambda credential, target, stop: ('ghost', device.fetch_ghost(credential, target, stop)),
                       flow='ghost')

    def _auto(self, button):
        if button in ('UP', 'DOWN'):
            self.auto_cursor = (self.auto_cursor + (1 if button == 'DOWN' else -1)) % len(FORMATS)
            self.message = ''
            return
        if button == 'X':
            self._files()
            return
        if button == 'Y' and self.auto.on:
            self.auto.hurry(not self.auto.quick)
            self.message = ''  # What it is now stands there.
        if button != 'A':
            return
        choice, auto = FORMATS[self.auto_cursor], self.auto
        self._load()
        if choice == 'off':
            self._run('auto_off', lambda stop, notices: ('auto_off', auto.disable()))
        elif self.legacy:
            self._ask('migrate', MIGRATE)
        elif not self.linked:
            self.message = UNLINKED
        else:
            device = self.device

            def check(credential, target, stop):
                if not device.supports_auto:
                    raise WebError('この Web は自動送信に未対応です')
                if choice == 'summary' and not device.supports_summary:
                    raise WebError('Web は要約に未対応です')
                device.check_automatic(credential, target, stop)  # 403 auto_disabled if stopped on the Web.
                return 'auto_check', (choice, (credential, target), len(auto.runs()))  # Both cards.

            # On, or more data than now: the lock code first, when one is set.
            self._guard('auto', auto.choice, choice, lambda: self._link(check, flow='auto-send setup'))

    def _files(self):
        """記録ファイルの保存, from the auto-send screen."""
        if self.auto.choice == 'full':
            self.network, self.screen, self.message = network(), 'files', ''
        else:
            self.message = FILES_NEED_FULL

    def _choose_files(self, key, value, more, **also):
        """more: files leave the handheld or are deleted from it: the lock code first, when one is set."""
        def choose():
            self.screen = 'files'
            self.message = '' if self.auto.files.choose(**{key: value}, **also) else FILES_UNSAVED

        self._guard('files', False, more, choose)

    @property
    def files_said(self):
        """Whether the agreement to auto-send says that the files go too."""
        return self.auto_choice == 'full' and self.device.files is not None and not self.auto.files.off

    @property
    def tethered(self):
        """They would go, but for the phone's tether in use."""
        return self.auto.files.on and self.network is not None and not self.auto.files.allows(self.network)

    def draw(self, display, tabs=None):
        """tabs: draws the settings groups in place of the list's title, where this is one of them."""
        from dm_web_display import draw
        draw(display, self, tabs)
        if self.screen in _CONSENT and self.confirm_at is None:
            self.confirm_at = monotonic()  # Its first frame: the guard counts from here.
