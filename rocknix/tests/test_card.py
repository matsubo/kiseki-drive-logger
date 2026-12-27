# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The storage light: whether the card can take a recording, and when its disk works."""
import os
from pathlib import Path
import tempfile
from threading import Event, active_count
import time
from types import SimpleNamespace
import unittest
from unittest.mock import PropertyMock, patch

import dm_card
import dm_recording
import dm_sessions
from dm_card import BAD, LIT_S, POLL_S, STALE_S, CardWatch, DiskLight, look
from dm_recording import LATE_S, MIN_FREE, CardFull
from drive_mode_ui import HISTORY, MODES, SETTINGS
from layout import Texts
from open_drive import App
from test_open import Case
from test_web_auto import HEADER, ROWS


def space(free=10 * MIN_FREE, flags=0):
    return SimpleNamespace(f_bavail=free // 4096, f_frsize=4096, f_flag=flags)


class LookTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.card = Path(temp.name).resolve()
        self.folder, self.device = self.card / 'drive-logs', self.card.stat().st_dev

    def test_what_a_look_finds_and_it_leaves_nothing_behind(self):
        for found, free, flags in (('ok', MIN_FREE, 0), ('full', MIN_FREE - 4096, 0),
                                   ('readonly', 10 * MIN_FREE, os.ST_RDONLY), ('readonly', 0, os.ST_RDONLY)):
            with self.subTest(found=found, free=free), patch('dm_card.os.fstatvfs', return_value=space(free, flags)):
                self.assertEqual(look(self.folder, self.device), found)
        self.assertEqual(list(self.card.iterdir()), [])  # Not even the folder: the first recording makes it.

    def test_a_card_that_is_not_there_or_does_not_answer_well(self):
        self.assertEqual(look(None, None), 'missing')
        self.assertEqual(look(self.folder, self.device + 1), 'missing')  # Unmounted: the folder under it.
        self.assertEqual(look(self.card / 'gone' / 'drive-logs', self.device), 'missing')
        for error in (OSError(5, 'I/O'), OSError(123, 'no medium')):
            with patch('dm_card.os.fstatvfs', side_effect=error):
                self.assertEqual(look(self.folder, self.device), 'error')

    def test_the_recorder_and_the_light_ask_for_the_same_room(self):
        with patch('dm_recording.os.fstatvfs', return_value=space(MIN_FREE - 4096)):
            self.assertEqual(look(self.folder, self.device), 'full')
            with self.assertRaises(CardFull):
                dm_card.SessionLog._room(0)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.enterContext(patch('time.monotonic', lambda: self.now))
        self.enterContext(patch('builtins.print'))
        self.found = {0: 'ok', 1: 'ok'}
        self.enterContext(patch('dm_card.look', lambda folder, device: self.found[device]))
        self.watch = CardWatch(lambda index: (Path('/card'), index))
        self.addCleanup(self.watch.close)

    def until(self, reached):
        end = time.perf_counter() + 5
        while not reached():
            self.assertLess(time.perf_counter(), end)
            time.sleep(.002)

    def test_not_known_before_the_first_look_nor_long_after_the_last(self):
        self.watch.choose(0)
        self.assertEqual(self.watch.now, (None, None))
        self.watch.look(0)
        self.assertEqual(self.watch.now, ('ok', 0))
        self.now += STALE_S
        self.assertEqual(self.watch.now, ('ok', 0))
        self.now += 1
        self.assertEqual(self.watch.now, (None, None))

    def test_it_follows_the_place_chosen_and_a_card_pulled_and_put_back(self):
        with patch('dm_card.LOOK_S', .01):
            self.watch.choose(0)
            self.watch.start()
            self.until(lambda: self.watch.now == ('ok', 0))
            self.found[0] = 'missing'
            self.until(lambda: self.watch.now[0] == 'missing')
            self.watch.choose(1)
            self.until(lambda: self.watch.now == ('ok', 1))
            self.found[0] = 'ok'
            self.watch.choose(0)
            self.until(lambda: self.watch.now == ('ok', 0))

    def test_a_card_that_never_answers_holds_up_nothing(self):
        stuck, release = Event(), Event()
        self.addCleanup(release.set)

        def hangs(folder, device):
            if device == 0:
                stuck.set()
                release.wait(20)
            return 'ok'

        with patch('dm_card.look', hangs):
            self.watch.choose(0)
            self.watch.start()
            self.assertTrue(stuck.wait(5))
            threads, began = active_count(), time.perf_counter()
            for _ in range(200):
                self.watch.choose(0)
                self.assertEqual(self.watch.now, (None, None))  # Neither good nor bad.
            self.watch.choose(1)
            self.until(lambda: self.watch.now == ('ok', 1))  # The other card is looked at.
            for index in (0, 1) * 50:
                self.watch.choose(index)
            self.assertLessEqual(active_count(), threads + 1)  # No thread more for each press.
            self.watch.close()
            self.assertLess(time.perf_counter() - began, 2)

    def test_an_answer_that_comes_late_is_as_old_as_its_question(self):
        def late(folder, device):
            self.now += STALE_S + 1
            return 'ok'

        with patch('dm_card.look', late):
            self.watch.choose(0)
            self.watch.look(0)
        self.assertEqual(self.watch.now, (None, None))

    def test_an_unexpected_error_says_nothing_and_ends_no_look(self):
        with patch('dm_card.LOOK_S', .01), patch('dm_card.look', side_effect=ZeroDivisionError) as failing:
            self.watch.choose(0)
            self.watch.start()
            self.until(lambda: failing.call_count > 2)
            self.assertEqual(self.watch.now, (None, None))


class DiskTests(unittest.TestCase):
    DEVICE = os.makedev(179, 2)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block, self.now = Path(temp.name), 50.0
        self.light = DiskLight(self.block)
        self.write()

    def write(self, read=1000, written=2000, waiting=(0, 0), device='179:2'):
        node = self.block / device
        node.mkdir(exist_ok=True)
        (node / 'stat').write_text(f'  10 0 {read} 5   20 0 {written} 9 {sum(waiting):>8} 14 14 0 0 0 0 0 0\n')
        (node / 'inflight').write_text(f'{waiting[0]:>8} {waiting[1]:>8}\n')

    def lit(self, after=0.0, device=DEVICE):
        self.now += after
        return self.light.update(device, self.now)

    def test_red_for_a_write_green_for_a_read_red_for_both_and_nothing_at_rest(self):
        self.assertIsNone(self.lit())  # What was counted before is no news.
        for read, written, shown in ((1000, 2008, 'write'), (1008, 2008, 'read'), (1016, 2016, 'write')):
            self.write(read, written)
            self.assertEqual(self.lit(1), shown)
            self.assertIsNone(self.lit(1))

    def test_a_burst_shorter_than_a_frame_is_seen_for_as_long_as_it_takes_to_see_it(self):
        self.lit()
        self.write(written=2001)
        self.now += POLL_S
        frames = [self.lit(1 / 30) for _ in range(8)]
        self.assertGreaterEqual(frames.count('write') / 30, LIT_S - .001)
        self.assertEqual(frames, sorted(frames, key=lambda shown: shown is None))
        self.assertIsNone(frames[-1])

    def test_writing_that_goes_on_is_a_steady_light(self):
        self.lit()
        shown = []
        for i in range(60):
            self.write(written=2008 + 8 * i)
            shown.append(self.lit(1 / 30))
        self.assertEqual(set(shown[3:]), {'write'})

    def test_a_slow_card_that_has_finished_nothing_yet_is_at_work(self):
        self.lit()
        for waiting, shown in (((0, 3), 'write'), ((2, 0), 'read'), ((2, 3), 'write')):
            self.write(waiting=waiting)
            self.assertEqual(self.lit(1), shown)
        (self.block / '179:2' / 'inflight').unlink()
        self.assertIsNone(self.lit(1))  # Not told which: the counters alone.

    def test_counters_that_begin_again_are_no_work(self):
        self.lit()
        self.write(read=3, written=2)
        self.assertIsNone(self.lit(1))
        self.write(read=3, written=10)
        self.assertEqual(self.lit(1), 'write')

    def test_another_card_has_counters_of_its_own(self):
        self.write(written=9_000_000, device='179:97')
        other = os.makedev(179, 97)
        self.write(written=2008)
        self.lit()
        self.assertIsNone(self.lit(1, other))
        self.write(written=9_000_008, device='179:97')
        self.assertEqual(self.lit(1, other), 'write')
        self.assertIsNone(self.lit(0, self.DEVICE))  # The other's light goes with it.

    def test_without_the_file_or_a_device_there_is_no_light(self):
        self.lit()
        for text in ('', 'x y z', '1 2 3'):
            (self.block / '179:2' / 'stat').write_text(text)
            self.assertIsNone(self.lit(1))
        (self.block / '179:2' / 'stat').unlink()
        self.assertIsNone(self.lit(1))
        self.write(written=5_000_000)  # Back: from here on.
        self.assertIsNone(self.lit(1))
        self.write(written=5_000_008)
        self.assertEqual(self.lit(1), 'write')
        self.assertIsNone(self.lit(1, None))

    def test_it_reads_the_counters_ten_times_a_second_at_most(self):
        with patch('dm_card._read', side_effect=dm_card._read) as read:
            for _ in range(300):
                self.lit(1 / 30)
        self.assertLessEqual(read.call_count, 101)


class LightCase(Case):
    def found(self, app, card):
        app.ui.watch._seen[app.ui.storage_index] = self.world.uptime, card, None

    def shown(self, app):
        """The storage light's image and every string on the screen."""
        display, drawn = app.ui.display, []
        with Texts() as texts:
            app.ui.notice, app.ui.toast = None, ('', 0)
            app.ui.render()
        self.assertEqual(texts.faults(), [])
        art = app.ui.screen.subsurface((556, 14, 12, 16)).copy()
        drawn = [name for name, image in display._cards.items()
                 if image.get_buffer().raw == art.convert(image).get_buffer().raw]
        self.assertEqual(len(drawn), 1)
        return drawn[0], [str(string) for string, *_ in texts.boxes]


class ScreenTests(LightCase):
    def test_it_stands_on_every_screen_in_every_state_and_nothing_runs_into_it(self):
        app = self.app()
        ui = app.ui
        ui.hub.addresses = {'racebox': 'x', 'obd': 'y'}

        def screens():
            for mode in range(len(MODES)):
                for panel in range(len(MODES[mode].panels)):
                    for menu in (False, True):
                        ui._enter(mode, panel)
                        ui.menu_open = menu
                        yield mode, panel, menu
            ui.web.close()

        for phase in ('stopped', 'recording', 'paused'):
            if phase == 'recording':
                app.hold()
                app.frames(3, obd=True)
                ui.open.seconds = 99 * 3600.0
            elif phase == 'paused':
                app.pause()
            for card, image in (('ok', 'ok'), (None, None), *((bad, 'bad') for bad in BAD)):
                self.found(app, card)
                for screen in screens():
                    with self.subTest(phase, card=card, screen=screen):
                        self.assertEqual(self.shown(app)[0], image)

    def test_the_band_and_the_light_say_the_same(self):
        app = self.app()
        ui = app.ui
        words = {'missing': 'TF2 なし', 'readonly': 'TF2 書込不可', 'full': 'TF2 空き不足', 'error': 'TF2 読込不可'}
        for enter in (lambda: None, app.hold):
            enter()
            app.frames(1)
            for card, said in words.items():
                self.found(app, card)
                image, drawn = self.shown(app)
                self.assertEqual(image, 'bad')
                self.assertTrue(any(said in string and 'カードを確認' in string for string in drawn), drawn)
            for card in ('ok', None):
                self.found(app, card)
                self.assertFalse(any('カードを確認' in string for string in self.shown(app)[1]))
        app.pause()
        self.found(app, 'full')
        image, drawn = self.shown(app)
        self.assertEqual((image, '一時停止中    カードを確認：設定 → 記録先' in drawn), ('bad', True))

    def test_a_state_that_changes_while_a_frame_is_drawn_costs_no_frame(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(1)
        ui.notice = None
        states = ('ok', None, 'failed', 'halted', *BAD)
        for first in states:
            for then in states:
                for at in range(6):
                    reads = [first] * at + [then] * 20
                    with self.subTest(first=first, then=then, at=at), \
                            patch.object(type(ui), 'card', PropertyMock(side_effect=reads)):
                        ui.render()

    def test_the_recorders_own_trouble_goes_before_a_good_look(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(2)
        for trouble in ('stalled', 'failed', 'full', 'halted'):
            self.found(app, 'ok')
            ui.hub.log.error, ui.hub.log.trouble = True, trouble
            self.assertEqual((ui.card, self.shown(app)[0]), (trouble, 'bad'))
        ui.hub.log.error, ui.hub.log.trouble = False, None
        self.assertEqual(self.shown(app)[0], 'ok')
        folder, ui.hub.log.folder = ui.hub.log.folder, None
        self.assertEqual((ui.card, self.shown(app)[0]), ('missing', 'bad'))
        ui.hub.log.folder = folder

    def test_the_light_is_for_a_good_card_alone_and_a_look_never_touches_the_recording(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(3)
        with patch.object(ui.disk, 'update', side_effect=lambda device, now: device and 'write') as light:
            ui.watch._seen[0] = self.world.uptime, 'ok', 5
            self.assertEqual(self.shown(app)[0], 'write')
            ui.watch._seen[0] = self.world.uptime, 'full', 5
            self.assertEqual(self.shown(app)[0], 'bad')
            self.assertIsNone(light.call_args.args[0])
        log = ui.hub.log
        for card in BAD:
            self.found(app, card)
            app.frames(3, draw=True)
        self.assertIs(ui.hub.log, log)
        self.assertTrue(log.enabled and not log.error)

    def test_driving_with_a_bad_card_he_is_sent_to_the_card(self):
        app = self.app()
        app.speed = 50
        for _ in range(12):
            self.found(app, 'readonly')
            app.frames(1, draw=True)
        self.assertEqual((app.ui.notice.title, app.ui.notice.detail), ('記録していません', 'カードを確認：設定 → 記録先'))
        app.ui._enter(SETTINGS, app.ui._settings_panel('record'))
        self.assertIn('カードに記録できません。SD カードを確認してください', self.shown(app)[1])
        app.ui._enter(HISTORY)
        self.assertEqual(self.shown(app)[0], 'bad')


class RecordingTests(LightCase):
    """記録中 stands there only while rows reach the card."""

    def recording(self):
        app = self.app()
        app.hold()
        for _ in range(6):
            app.frames(1, obd=True, draw=True)
        self.found(app, 'ok')
        return app

    def opened(self, app):
        end = time.perf_counter() + 5
        while app.ui.hub.log.path is None and time.perf_counter() < end:
            time.sleep(.001)

    def says(self, app, state):
        shown = self.shown(app)[1]
        self.assertEqual(app.ui.record_state, state)
        self.assertEqual(any('記録中' in string for string in shown), state == 'gps', shown)

    def test_a_card_seen_to_be_bad_ends_it_at_once_with_one_chime_until_the_recorder_agrees(self):
        for card in BAD:
            with self.subTest(card=card):
                self.world.__init__()
                app = self.recording()
                self.says(app, 'gps')
                app.played.clear()
                seconds = app.ui.open.seconds
                for _ in range(4):
                    self.found(app, card)
                    app.frames(1, draw=True)
                    self.says(app, 'error')
                self.assertLess(app.ui.open.seconds - seconds, 1.5)
                app.ui.hub.log.error, app.ui.hub.log.trouble = True, 'full' if card == 'full' else 'failed'
                app.frames(1, draw=True)
                self.says(app, 'error')
                self.assertEqual(app.played, ['chime'])
                app.ui.hub.log.error, app.ui.hub.log.trouble = False, None
                self.found(app, 'ok')
                app.frames(1, draw=True)
                self.says(app, 'gps')
                app.hold()

    def test_a_write_that_hangs_is_said_long_before_the_queue_is_full_and_costs_no_row(self):
        app = self.app()
        app.hold()
        app.frames(3)
        log, release, stuck = app.ui.hub.log, Event(), Event()
        self.addCleanup(release.set)
        sync = log._sync

        def hangs(*args):
            stuck.set()
            release.wait(20)
            return sync(*args)

        def second():
            """A sample that nobody waits for: the writer hangs."""
            self.world.pass_(1)
            with patch.object(app, 'settle'):
                app.sample(gps=True)
            self.found(app, 'ok')  # What the look finds, from the memory of the system.
            app.ui.render()

        with patch.object(log, '_sync', hangs):  # The recorder's alone: the note of the recording has a thread and an fsync too.
            end = time.perf_counter() + 20
            while not stuck.is_set():
                self.assertLess(time.perf_counter(), end)
                if log._busy is None and not log._pending.qsize():  # While the writer works, the clock waits for it.
                    second()
                time.sleep(.001)
            app.played.clear()
            while self.world.uptime < log._busy + LATE_S - 1:
                second()
            self.assertFalse(log.late)
            self.says(app, 'gps')
            second()
            self.says(app, 'error')
            self.assertEqual((app.ui.card, log.error, app.played), ('stalled', False, ['chime']))
            self.assertTrue(any('カードの書き込みが遅れています' in string for string in self.shown(app)[1]))
            release.set()
            app.settle()
        app.frames(2, draw=True)
        self.found(app, 'ok')
        self.says(app, 'gps')
        sent, path = len(app.sent), log.path
        app.hold()
        self.assertEqual(path.read_text().count("\n") - 1, sent)

    def test_waiting_for_samples_is_not_late(self):
        app = self.recording()
        app.frames(100, gps=False)
        self.assertFalse(app.ui.hub.log.late)

    def test_a_look_from_before_the_card_was_put_in_says_nothing_of_the_recording_on_it(self):
        app = self.app()
        ui = app.ui
        ui.watch._seen[0] = self.world.uptime, 'missing', None  # Put in after it, and L2+R2 at once.
        self.world.pass_(1)
        app.hold()
        app.played.clear()
        app.frames(1, draw=True)
        self.opened(app)
        self.says(app, 'gps')
        self.assertEqual(app.played, [])
        self.world.pass_(1)
        self.found(app, 'missing')  # Pulled again.
        self.says(app, 'error')

    def test_a_card_waited_for_is_back_without_another_chime(self):
        app = self.app()
        app.hold()
        app.frames(3)
        app.leave()
        app.__exit__(None, None, None)
        self.world.pass_(60)
        app = self.enterContext(App(self.root, self.world, card=False))
        self.found(app, 'missing')
        app.frames(2, draw=True)
        self.says(app, 'nocard')
        app.played.clear()
        app.card = True
        self.found(app, 'missing')
        for _ in range(6):
            app.frames(1, draw=True)
        self.opened(app)
        self.says(app, 'gps')
        self.assertNotIn('chime', app.played)

    def test_the_recorder_that_goes_on_after_trouble_is_not_late_for_a_moment(self):
        app = self.app()
        app.hold()
        app.frames(3)
        log, late = app.ui.hub.log, []
        with patch('dm_recording.RESUME_S', .05), patch.object(log, '_sync', side_effect=OSError(5, 'I/O')):
            app.frames(10)
            end = time.perf_counter() + 5
            while not log.error and time.perf_counter() < end:
                time.sleep(.01)
            self.assertTrue(log.error)
            self.world.pass_(LATE_S + 1)
            with patch('dm_recording.print', lambda *_, **__: late.append(log.late), create=True):
                while not late and time.perf_counter() < end:
                    time.sleep(.01)
        self.assertEqual(late, [False])

    def test_a_card_pulled_in_a_write_that_hangs_is_missing_not_slow_with_one_chime(self):
        app = self.recording()
        app.played.clear()
        with patch.object(type(app.ui.hub.log), 'late', new_callable=PropertyMock, return_value=False) as late:
            self.found(app, 'missing')
            app.frames(1, draw=True)
            late.return_value = True
            self.found(app, 'missing')
            app.frames(1, draw=True)
            self.assertEqual((app.ui.card, app.played), ('missing', ['chime']))

    def test_going_on_from_a_pause_never_says_it_records_on_a_card_that_went(self):
        app = self.recording()
        app.pause()
        app.frames(3, draw=True)
        self.found(app, 'missing')
        app.pause()
        self.assertEqual(app.ui.notice.title, '記録できていません')
        self.says(app, 'error')


class CardBackTests(Case):
    """Pulled and put back while the recording is stopped."""

    def setUp(self):
        super().setUp()
        self.device = 5

    def app(self):
        app = super().app()
        app.destination = lambda index: (app.logs, self.device) if app.card else (None, None)
        self.enterContext(patch('drive_mode_ui.destination', app.destination))
        self.enterContext(patch('dm_sessions._directory', self.directory))
        app.ui.auto.cards = lambda: [app.destination(0)]
        self.look(app)
        app.frames(1)
        return app

    def directory(self, folder, device):
        """As dm_sessions._directory, on a card with the device number of now."""
        if device != self.device:
            raise OSError('recording card changed')
        return self.real(folder, None)

    real = staticmethod(dm_sessions._directory)

    def look(self, app):
        folder, device = app.destination(0)
        app.ui.watch._seen[0] = self.world.uptime, 'missing' if folder is None else 'ok', device

    def runs(self, app, *names):
        for name in names:
            path = app.logs / f'racebox-20261225-{name}-abcd1234.csv'
            path.parent.mkdir(exist_ok=True)
            path.write_text(HEADER + ROWS)
            path.with_suffix('.closed').write_text('0' * 12 + '4' + '0' * 3 + '8' + '0' * 15)

    def test_history_and_sending_find_it_again_under_another_number_and_nothing_starts(self):
        app = self.app()
        ui = app.ui
        self.runs(app, '090000')
        ui._enter(HISTORY)
        self.assertEqual(len(ui.history.entries), 1)
        app.card, self.device = False, None
        self.look(app)
        app.frames(2)
        self.assertEqual(ui.auto.runs(), [])
        app.card, self.device = True, 6
        self.runs(app, '100000')
        app.frames(1)  # Not before a look found it.
        self.assertEqual((ui.history.device, ui.auto.runs()), (5, []))
        self.look(app)
        ui.auto._recover_at = None
        app.frames(1)
        self.assertEqual((ui.history.device, ui.hub.log.device, ui.hub.log.enabled, ui.open.id), (6, 6, False, None))
        self.assertEqual((len(ui.history.entries), ui.history.message), (2, ''))
        self.assertEqual([(path.name[17:23], device) for path, _, device in ui.auto.runs()], [('090000', 6), ('100000', 6)])
        self.assertIsNotNone(ui.auto._recover_at)  # And what a pull left open is closed.
        self.assertEqual(self.files(app), 4)
        log = ui.hub.log
        app.frames(5)
        self.assertIs(ui.hub.log, log)  # Once.

    def files(self, app):
        return len(list(app.logs.iterdir()))

    def test_the_first_card_is_read_once_and_a_question_asked_then_stays(self):
        app = self.app()
        ui = app.ui
        app.card = False
        self.look(app)
        ui._change_log(0, False)
        ui.hub.replace_log(None, None, ui.timer.course, False)  # As the app starts without a card.
        app.frames(1)
        self.runs(app, '090000')
        app.card = True
        self.world.pass_(3)
        app.frames(1)  # Found by the recorder's own look, before the watch's.
        self.assertIsNotNone(ui.hub.log.folder)
        log = ui.hub.log
        ui._enter(HISTORY)
        ui.act('X')
        app.frames(2)
        self.look(app)
        app.frames(2)
        self.assertEqual((ui.hub.log, ui.history.view), (log, 'delete'))

    def test_a_card_found_under_a_newer_number_than_the_last_look_is_read_once(self):
        app = self.app()
        self.device = 6
        ui = app.ui
        ui.watch._seen[0] = self.world.uptime, 'ok', 7  # Put back once more since.
        app.frames(1)
        log = ui.hub.log
        self.assertEqual(log.device, 6)
        app.frames(3)
        self.assertIs(ui.hub.log, log)

    def test_another_card_under_the_same_number_leaves_no_question_open_about_the_last_ones_run(self):
        app = self.app()
        ui = app.ui
        self.runs(app, '090000')
        ui._enter(HISTORY)
        ui.act('X')
        self.assertEqual(ui.history.view, 'delete')
        app.card = False
        self.look(app)
        app.frames(1)
        for path in app.logs.iterdir():
            path.unlink()
        self.runs(app, '110000')
        app.card = True
        self.look(app)
        app.frames(1)
        self.assertEqual((ui.history.view, [run.path.name[17:23] for run in ui.history.entries]), ('list', ['110000']))
        self.world.pass_(1)
        ui.act('Y')
        self.assertEqual(self.files(app), 2)
        self.assertNotIn('090000', {path.name[17:23] for path, *_ in ui.auto.runs()})

    def test_a_receipt_for_a_run_of_the_last_card_is_never_written_to_another(self):
        app = self.app()
        self.runs(app, '110000')
        gone, receipt = app.logs / 'racebox-20261225-090000-abcd1234.csv', {'id': 'x', 'duplicate': False}
        with self.assertRaises(FileNotFoundError):
            dm_sessions.mark_sent(app.logs, gone, 'detail', receipt)
        self.assertEqual(self.files(app), 2)

    def test_while_recording_the_recorder_alone_decides(self):
        app = self.app()
        ui = app.ui
        opened = dm_recording._directory
        with patch('dm_recording._directory', lambda folder, device: opened(folder, None)):
            app.hold()
            app.frames(3)
            log = ui.hub.log
            self.device = 6
            self.look(app)
            app.frames(3)
            self.assertIs(ui.hub.log, log)
            app.pause()
            app.frames(3)
            self.assertIs(ui.hub.log, log)
