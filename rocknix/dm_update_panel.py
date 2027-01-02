# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""設定 → 情報 → アプリの更新: what it says, when it refuses, and the hand-over to the starter."""
import re
import time

from dm_core import T
import dm_update
from dm_power import handheld_battery
from dm_release import NONE
from dm_sessions import CONFIRM_DELAY
from dm_update import Updates
from dm_version import DIGEST, NOTES, ON_TRIAL, VERSION


KEY = 'update'  # Its row in 情報.
STILL_S, LEAST_BATTERY = 60, 30
SETTLED_S = 5  # Frames drawn for this long without a fault: a release on trial has started.
LOOK_S = .5  # The starter answers the word that it has started.
BAND_S = 10  # The notice of a new release, once a day.
_REFUSED = {'recording': '記録を終えてから更新してください', 'sending': '送信が終わるまでお待ちください',
            'moving': '停車してから更新してください', 'battery': '充電してから更新してください'}


class UpdatePanel:
    """The screen's thread alone. `question`: 'update' or 'back' while he is asked."""

    def __init__(self, ui, config):
        self.ui = ui
        self.work = Updates(config)
        self.question, self._asked_at = None, 0.0
        self.ended = None  # (ok, failed or hung; of which release), till he closes it.
        self.switching = None  # The release to hand over to, once the screen says so.
        self.leaving = False  # From then on nothing else is done or shown.
        self._moved_at = None
        self._told = None  # Till when the band shows.
        self._silent = bool(self.work.home and DIGEST)  # The starter was not told yet that this release draws.
        self._first = None  # When the first frame was drawn.
        self._look_at = 0.0 if self.work.home else None  # When to look for the starter's word next.

    @property
    def shown(self):
        ui = self.ui
        return ui.panel.key == 'info' and not ui.menu_open and not ui.suspended and ui.settings_item.key == KEY

    def version_of(self, digest):
        try:
            text = (self.work.home.releases / digest / 'rocknix/dm_version.py').read_text('utf-8')
            return re.search(r"^VERSION = '([0-9.]+)'$", text, re.MULTILINE)[1]
        except (OSError, UnicodeError, TypeError):
            return '新しい版'

    def refusal(self, *, asking=False):
        """Why not now, in words, or None. `asking`: for the question to the site alone."""
        ui = self.ui
        if ui.record_on or ui.writing:
            return _REFUSED['recording']
        if self._moved_at is not None and time.monotonic() - self._moved_at < STILL_S:
            return _REFUSED['moving']
        if asking:
            return None
        if ui.auto.state == 'sending' or ui.auto.syncing or ui.auto.files.progress or ui.web.occupied:
            return _REFUSED['sending']
        percent, charging = handheld_battery()
        return _REFUSED['battery'] if percent is not None and percent < LEAST_BATTERY and not charging else None

    @property
    def keys(self):
        """The key bar in place of the row's own, while something is asked or under way."""
        if self.ended:
            return [('A', '閉じる')]
        if self.question:
            return [('B', 'やめる'), ('A', '始める')] if self.question == 'update' else [('B', 'キャンセル'), ('Y', '戻す')]
        return [('B', 'やめる')] if self.work.working else None

    def actions(self):
        """(what A does, what X does) in the row's own key bar."""
        work = self.work
        if not work.able:
            return '', ''
        return '更新する' if work.offer else '確かめる', '前の版へ' if work.home.before() else ''

    def act(self, button):
        """True when consumed. Called while the row is chosen."""
        work = self.work
        if self.ended:
            if button in ('A', 'B'):
                self.close()
                return True
            return False
        if self.question:
            if time.monotonic() - self._asked_at < CONFIRM_DELAY:
                return True  # As at every question: a habitual second press is dropped.
            question, self.question = self.question, None
            if question == 'update' and button == 'A':
                if not self._refused():
                    work.fetch()
            elif question == 'back' and button == 'Y':
                if not self._refused():
                    self._leave(work.home.before())
            return button not in ('L2', 'R2')
        if work.working:
            if button == 'B':
                work.cancel()
            return button in ('A', 'B', 'X')
        if not work.able or button not in ('A', 'X'):
            return False
        if button == 'X':
            if work.home.before() and not self._refused():
                self._ask('back')
        elif work.offer is None:
            if not self._refused(asking=True):
                work.ask()
        elif not self._refused():
            self._ask('update')
        return True

    def _refused(self, **kwargs):
        self.work.trouble = self.refusal(**kwargs) or ''
        return bool(self.work.trouble)

    def _ask(self, question):
        self.question, self._asked_at = question, time.monotonic()

    def close(self):
        """He has read how the last update ended."""
        self.ended = None
        try:
            self.work.home.told()
        except OSError:
            pass  # Said again at the next start.

    def rest(self):
        """Without a whole screen nobody looks whether he drives or records: nothing is asked by itself."""
        self.work.free = False
        self.work.hush()

    def tick(self):
        """Every frame."""
        ui, work, now = self.ui, self.work, time.monotonic()
        if ui.car_kmh >= 1:
            self._moved_at = now
        still = self._moved_at is None or now - self._moved_at >= STILL_S
        work.free = still and not ui.record_on
        if not work.free:
            work.hush()
        if self._look_at is not None and now >= self._look_at and not (ON_TRIAL and self._silent):
            self._look(now)
        if self.ended and self._moved_at == now and self.shown:
            ui._back()  # He drives off: the instruments, not a message. It is there when he comes back.
        if self.question and not self.shown:
            self.question = None
        if self.switching:
            self._hand_over()
        elif work.working and work.state != 'asking':
            if not self.shown:
                work.cancel()
            elif ui.record_on or not still:
                work.cancel(self.refusal())
        elif work.state == 'ready':
            work.cancel(self.refusal() or '')  # Idle again: the release is on the card.
            if self.shown and not work.trouble:
                self._leave(work.offer.app)
        self._announce(now, still)

    def _look(self, now):
        """How the last trial ended: there from the start after a way back, or in a moment after this one's word."""
        state = self.work.home.state
        ended = state is not None and state.how != NONE
        self._look_at = now + LOOK_S if ON_TRIAL and not ended else None
        if not ended:
            return
        self.ended = state.how, state.about
        if state.how != 'ok':
            self.work.remember(failed=state.about)
        ui = self.ui
        if ui.on_drive and self.work.free and ui.quitting is None:
            ui.open_info()

    def _leave(self, digest):
        self.switching, self.leaving = digest, digest is not None

    def _hand_over(self):
        """One frame has said so. From here on the starter goes on: this release ends as if he had quit."""
        digest, self.switching = self.switching, None
        if self._refused():
            self.leaving = False
            return
        try:
            self.work.home.begin(digest)
        except (OSError, ValueError) as exc:
            print(f'Update: not handed over: {type(exc).__name__}', flush=True)
            self.work.trouble, self.leaving = dm_update.CARD, False
            return
        self.ui.running = False

    def _announce(self, now, still):
        """Once a day, only parked with no recording, on a driving screen."""
        ui, work = self.ui, self.work
        if self._told is not None:
            if now >= self._told or not work.free:
                self._told = None
        elif (work.offer and still and work.free and ui.on_drive and ui.notice is None and ui.quitting is None
              and not (ui.toast_shown or ui.card_bad)
              and work.offer.app != work.kept('failed') and work.kept('told') != (today := time.strftime('%Y-%m-%d'))):
            self._told = now + BAND_S
            work.remember(told=today)

    @property
    def announcing(self):
        return self._told is not None

    def drawn(self):
        """After every frame shown. The first is the word that the release has started, on trial SETTLED_S of them."""
        if self._silent and not self.ui.faults.safe:
            now = time.monotonic()
            self._first = self._first or now
            if not ON_TRIAL or now - self._first >= SETTLED_S:
                self._started()

    def end(self):
        """The app ends. A release that has drawn did start, however soon he quits."""
        if self._silent and self._first is not None and not self.ui.faults.safe:
            self._started()
        self.work.close()

    def _started(self):
        self._silent = False
        try:
            self.work.home.started(DIGEST)
        except OSError as exc:
            print(f'Update: the starter was not told: {type(exc).__name__}', flush=True)

    def draw(self, d):
        """Under the row."""
        work, offer = self.work, self.work.offer
        if self.ended:
            how, about = self.ended
            if how == 'ok':
                self._lines(d, f'{VERSION} になりました', 'この版の変更', NOTES[:3])
            else:
                self._lines(d, f'{VERSION} に戻しました', '', (
                    f'{self.version_of(about)} は起動できなかったので、{VERSION} に戻しました', '走行の記録と設定は、そのままです'))
        elif self.question == 'update':
            self._lines(d, f'{offer.version} に更新します', '', (
                '受け取った後、30 秒ほどで起動し直します', '走行の記録と設定は、そのまま残ります'))
        elif self.question:
            self._lines(d, f'{self.version_of(work.home.before())} に戻します', '', (
                '30 秒ほどで起動し直します', '走行の記録と設定は、そのまま残ります'))
            d.text(22, 412, 'Y で戻します。X・B で中止。', 'note', T.warn)
        elif work.state == 'receiving' and offer:
            done, whole = work.received
            self._lines(d, f'{offer.version} を受け取り中', '', ())
            d.bar(22, 268, 596, 16, done / whole if whole else 0, d.color)
            d.text(22, 312, '確かめて、本体に入れています' if whole and done == whole else
                   f'{done / 1e6:.1f} / {whole / 1e6:.1f} MB' if whole else '確かめています', 'jp', cached=False)
            d.text(22, 412, 'B でやめます。受け取った分は、次に続きから使います', 'note', T.muted)
        else:
            self._now(d, work, offer, self.ui.data_of)

    @staticmethod
    def _lines(d, title, head, lines):
        d.text(22, 190, title, 'loud', d.color)
        if head:
            d.text(22, 244, head, 'note', T.muted)
        for i, line in enumerate(lines):
            d.text(22, 280 + 36 * i, line, 'jp')

    @staticmethod
    def _now(d, work, offer, data_of):
        d.text(22, 168, '今の版', 'note', T.muted)
        if data_of:  # The day of the cameras' list in use.
            d.text(620, 168, f'データ：{int(data_of[5:7])}/{int(data_of[8:])}', 'note', T.muted, 'right')
        d.face.text(f'v{VERSION}', 22, 208, 52, d.color)
        state = ('確かめています' if work.state == 'asking' else f'{offer.version} があります' if offer else
                 '最新です' if work.asked else 'まだ確かめていません' if work.able else '')
        d.text(620, 208, state, 'jp', d.color if offer or work.asked else T.muted, 'right')
        d.line(20, 250, 620, 250)
        if offer:
            d.text(22, 274, f'{offer.version} で変わったこと', 'note', T.muted)
            d.text(620, 274, f'受け取る大きさ {work.size / 1e6:.1f} MB', 'note', T.muted, 'right')
            for i, note in enumerate(offer.notes):
                d._private(note, 308 + 32 * i, x=22, width=598)
        elif not work.able:
            d.text(22, 284, 'この起動の仕方では、本体から更新できません', 'jp')
        else:
            d.text(22, 284, '新しい版は、押した時だけ入れます', 'jp')
            d.text(22, 318, '起動できない版だった時は、自分で今の版に戻ります', 'note', T.muted)
        if work.trouble:
            d.text(22, 412, work.trouble, 'jp', T.warn)

    @staticmethod
    def draw_switching(d):
        """The whole screen, as the last of this release."""
        d.s.fill(T.bg)
        d.text(320, 210, '更新しています', 'loud', d.color, 'center')
        d.text(320, 270, 'そのままお待ちください', 'jp', T.text, 'center')
