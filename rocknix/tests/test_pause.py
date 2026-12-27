# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""A pause: nothing is written while it lasts, nothing is counted across it, and it is never forgotten."""
import csv
from datetime import datetime, timezone
import json
import os
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import dm_open
from dm_live import _Age
from dm_model import Lap
from dm_open import MAX_GAP_S
from dm_pids import SUPPORTED
from dm_recording import CardFull
from dm_recovery import recover
from dm_summary import compute, figures
from dm_web_recording import _stamp, gps_rows, obd_rows
from dm_web_v2 import _read
from drive_mode_ui import DRIVES, MODES, SETTINGS
from layout import Texts
from open_drive import App, World
from test_open import Case, refusing
from test_stats import frame


class PauseCase(Case):
    def rows(self, path, suffix='.csv'):
        with path.with_suffix(suffix).open(newline='') as source:
            return list(csv.DictReader(source))

    def files(self, app):
        """Every file on the card, and what is in it."""
        return {path.name: path.read_bytes() for path in app.logs.iterdir()}

    def committed(self, app):
        """What the recorder was given is on the card, by a clock that stands."""
        log, end = app.ui.hub.log, time.perf_counter() + 5
        while (log._pending.qsize() or self.files(app) != (time.sleep(.02), self.files(app))[1]) and time.perf_counter() < end:
            pass
        return self.files(app)

    def drive(self, app, seconds, step=.2, speed=60, **kwargs):
        app.speed = speed
        app.frames(seconds, step=step, obd=True, **kwargs)


class NothingWrittenTests(PauseCase):
    def test_no_file_grows_the_screens_live_on_and_the_same_file_goes_on(self):
        app = self.app()
        ui = app.ui
        app.hold()
        self.drive(app, 10)
        ui.hub.note_car({'load_pct': 20.0}, '0104:33')
        self.drive(app, 10)
        path = ui.hub.log.path
        app.pause()
        before = self.committed(app)
        self.assertEqual(len(self.rows(path)), 100)  # All of what came before it, with nothing more to wait for.
        ui.units['speed'] = 'mph'
        self.drive(app, 300, speed=90)
        ui.hub.note_car({'load_pct': 50.0}, '0104:80')
        ui._enter(1)  # Another mode, for the notes beside the run,
        ui.zero_auto = False
        ui.hub.log.lap(Lap(1, 90.0, [30.0]))
        ui.hub.log.drag(Mock(HEADER=('item',), rows=lambda: [('0-100',)]))
        self.drive(app, 60, speed=90)
        self.assertEqual(self.committed(app), before)
        self.assertEqual((ui.tm.speed_obd, ui.tm.speed_gnss, ui.record_state), (90, 90, 'paused'))
        app.pause()
        self.drive(app, 20)
        ui.hub.note_car({'load_pct': 60.0}, '0104:99')
        app.hold()
        self.assertEqual(list(app.sessions()), [path.name])
        self.assertEqual(len(self.rows(path)), 200)
        for suffix in ('.csv', '.obd.csv', '.car.csv'):
            stamps = [_stamp(row['received_utc']) / 1e9 for row in self.rows(path, suffix)]
            paused = 1_798_000_000 + 20, 1_798_000_000 + 380
            self.assertFalse([at for at in stamps if paused[0] + .1 < at < paused[1]], suffix)
        self.assertEqual([row['load_pct'] for row in self.rows(path, '.car.csv')], ['20.0', '60.0'])
        self.assertEqual([row['mode'] for row in self.rows(path, '.mode.csv')], ['street', 'circuit'])
        self.assertFalse(path.with_suffix('.laps.csv').exists() or path.with_suffix('.drag.csv').exists())
        self.assertEqual({row['speed_kmh'] for row in self.rows(path)}, {'60'})

    def test_however_short_a_pause_is_no_row_is_joined_across_it(self):
        for length in (.2, 1.1, 1.9, 2.0, 2.2):
            for step in (.04, 1.0):
                with self.subTest(length=length, step=step):
                    self.world = World()
                    with App(self.root, self.world) as app:
                        ui = app.ui
                        ui.record_hz['street'] = 25 if step < 1 else 1
                        ui._apply_rate()
                        app.hold()
                        self.drive(app, 10, step=step)
                        app.pause()
                        self.drive(app, length, step=.04)
                        app.pause()
                        self.drive(app, 10, step=step)
                        path = ui.hub.log.path
                        app.hold()
                        with path.open(newline='') as primary, path.with_suffix('.obd.csv').open(newline='') as obd:
                            times = [t for _, t, _ in gps_rows(primary, Event())]
                            others = [t for t, _ in obd_rows(obd, Event())]
                        for clock in (times, others):
                            gaps = [b - a for a, b in zip(clock, clock[1:]) if b - a > 1.5e9]
                            self.assertEqual(len(gaps), 1)
                            self.assertGreater(gaps[0], 2e9)
                            self.assertLess(gaps[0], (max(length, 2.1) + 2 * step + .1) * 1e9)

    def test_what_the_radio_held_back_from_the_pause_stays_out(self):
        app = self.app()
        ui, world = app.ui, self.world
        app.hold()
        self.drive(app, 30)
        app.pause()
        self.drive(app, 5)
        held = []
        for _ in range(100):  # The radio is choked for the last 4 s of the pause,
            world.pass_(.04)
            held.append(frame(1000 + round(world.uptime * 1000), 77.0, datetime.fromtimestamp(world.now, timezone.utc)))
        world.pass_(.04)
        app.pause()
        began = world.now
        world.pass_(.5)
        for sample in held:  # and gives all of it in one moment after it.
            ui.hub.emit(sample)
        app.settle()
        self.drive(app, 10)
        path = ui.hub.log.path
        app.hold()
        self.assertNotIn('77.0', [row['speed_kmh'] for row in self.rows(path)])
        after = [row for row in self.rows(path) if _stamp(row['received_utc']) / 1e9 > began]
        self.assertGreater(len(after), 45)

    def test_how_late_a_sample_is_by_the_receivers_clock(self):
        age, week = _Age(), 604_800_000
        self.assertEqual(age(10.0, week - 500), 0)
        self.assertEqual(age(10.5, 0), 0)  # Another week,
        self.assertAlmostEqual(age(13.5, 1000), 2, delta=.01)  # one held back for 2 s,
        self.assertAlmostEqual(age(13.5, 2900), .1, delta=.01)
        self.assertEqual(age(14.0, 90_000_000), 0)  # the first time fix,
        self.assertEqual(age(15.0, 40), 0)  # and a receiver started again.
        for ppm in (50, -50, 1000, -1000):  # Two clocks that drift apart for hours.
            age = _Age()
            for i in range(6 * 3600):
                self.assertLess(age(15.0 + i * (1 + ppm / 1e6), 40 + i * 1000), .13)
            self.assertAlmostEqual(age(15.0 + i * (1 + ppm / 1e6) + 5, 80 + i * 1000), 5, delta=.2)  # And one held back.

    def test_the_card_is_given_everything_as_the_pause_begins(self):
        """The power may go in it."""
        app = self.app()
        app.hold()
        app.frames(3)
        with patch('dm_recording.os.fsync', side_effect=os.fsync) as synced:
            app.pause()
            self.committed(app)
        self.assertGreater(synced.call_count, 0)
        self.assertEqual(len(self.rows(app.ui.hub.log.path)), 3)

    def test_paused_before_anything_came_there_is_no_file(self):
        app = self.app()
        app.hold()
        app.pause()
        self.drive(app, 30)
        self.assertEqual(list(app.logs.glob('*')) if app.logs.exists() else [], [])
        app.pause()
        self.drive(app, 5)
        self.assertEqual(len(app.sessions()), 1)
        app.hold()

    def test_another_course_card_or_rate_in_a_pause_stays_a_pause(self):
        app = self.app()
        ui = app.ui
        app.hold()
        self.drive(app, 10)
        session = ui.open.id
        app.pause()
        ui.hub.split_log(ui.timer.course)
        self.drive(app, 10)
        ui._enter(SETTINGS, ui._settings_panel('record'))
        ui.row['record'] = 1
        ui.act('RIGHT')
        ui.act('A')
        ui.act('DOWN')
        ui.act('RIGHT')
        self.drive(app, 10)
        self.assertEqual((ui.phase, ui.storage_index, len(app.sessions())), ('paused', 1, 1))
        app.pause()
        self.drive(app, 5)
        self.assertEqual((len(app.sessions()), set(app.sessions().values())), (2, {session}))
        app.hold()

    def test_what_the_car_has_is_noted_where_it_was_connected_in_the_pause(self):
        app = self.app()
        hub = app.ui.hub
        app.hold()
        self.drive(app, 5)
        app.pause()
        hub.note_car({SUPPORTED: '05 0C'}, '')
        hub.note_car({'load_pct': 50.0}, '0104:80')
        self.drive(app, 5)
        self.assertFalse(hub.log.path.with_suffix('.car.csv').exists())
        app.pause()
        self.drive(app, 10)
        app.hold()
        rows = self.rows(sorted(app.logs.glob('*.closed'))[0], '.car.csv')
        self.assertEqual([(row[SUPPORTED], row['load_pct'] or '') for row in rows], [('05 0C', '')])

    def test_the_cars_readings_wait_out_a_short_pause_too(self):
        app = self.app()
        hub = app.ui.hub
        app.hold()
        self.drive(app, 5)
        hub.note_car({'load_pct': 1.0}, '0104:03')
        app.pause()
        self.drive(app, 1.2)
        app.pause()
        hub.note_car({SUPPORTED: '05 0C', 'load_pct': 2.0}, '0104:05')  # What holds for the car is noted at once.
        for i in range(20):
            self.drive(app, .2)
            hub.note_car({'load_pct': 10.0 + i}, '0104:19')
        path = hub.log.path
        app.hold()
        rows = self.rows(path, '.car.csv')
        self.assertEqual([(row[SUPPORTED], row['load_pct'] or '') for row in rows[:2]], [('', '1.0'), ('05 0C', '')])
        times = [_stamp(row['received_utc']) / 1e9 for row in rows if row['load_pct']]
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreater(gaps[0], 2)
        self.assertLess(max(gaps), 2.5)
        self.assertEqual(rows[-1]['load_pct'], '29.0')
        self.assertGreater(len(times), 10)

    def test_ten_pauses_at_25_hz_and_files_that_split_between_them(self):
        app = self.app()
        ui = app.ui
        ui.record_hz['street'] = 25
        ui._apply_rate()
        ui.hub.max_values = 16 * 25 * 45
        app.hold()
        driven = 0
        for i in range(10):
            self.drive(app, 20, step=.04)
            app.pause()
            self.drive(app, 1 + 7 * i, step=.5, speed=90)
            app.pause()
        self.drive(app, 20, step=.04)
        session = ui.open.id
        app.hold()
        paths = [app.logs / name for name in app.sessions()]
        self.assertGreater(len(paths), 3)
        self.assertEqual(set(app.sessions().values()), {session})
        rows = [row for path in paths for row in self.rows(path)]
        self.assertEqual({row['speed_kmh'] for row in rows}, {'60'})
        self.assertAlmostEqual(len(rows), 11 * 500, delta=30)  # Two short pauses were filled up to PAUSE_GAP_S.
        for path in paths:
            found = compute(app.logs, path, Event())
            driven += found['distance_m']
        self.assertAlmostEqual(driven, 11 * 20 * 60 / 3.6, delta=60)


class CountedTests(PauseCase):
    def test_neither_distance_nor_time_is_counted_across_it_live_and_from_the_file(self):
        app = self.app()
        ui = app.ui
        app.hold()
        self.drive(app, 60)
        app.pause()
        self.drive(app, 600, step=1, speed=120)
        app.pause()
        self.drive(app, 60)
        live = ui.stats._live[-1].figures
        path = ui.hub.log.path
        self.assertAlmostEqual(ui.open.seconds, 120, delta=3)  # The time beside the mark.
        app.hold()
        closed = figures(app.logs, path, Event())
        self.assertEqual(live, closed)
        self.assertAlmostEqual(closed.distance_m, 2000, delta=10)
        self.assertAlmostEqual(closed.moving_ms, 120_000, delta=500)
        self.assertEqual(closed.max_speed_kmh, 60)
        self.assertAlmostEqual(closed.duration_ms, 720_000, delta=500)  # From its start to its end, as any rest.
        with path.open(newline='') as primary, path.with_suffix('.obd.csv').open(newline='') as obd:
            _, data = _read(primary, obd, True, True, Event())  # What is sent in full.
        self.assertEqual(sum(b - a > 2e9 for a, b in zip(data.gps.t, data.gps.t[1:])), 1)

    def test_a_lap_or_a_drag_run_with_a_pause_in_it_is_shown_and_not_recorded(self):
        app = self.app()
        ui = app.ui
        ui._enter(1)
        app.hold()
        app.frames(2)
        logged, timer = [], ui.timer
        self.enterContext(patch.object(ui.hub.log, 'lap', side_effect=logged.append))

        def cross(number):
            """The line, with the lap before it done."""
            def update(*_):
                timer.lap_start = self.world.uptime
                if number:
                    timer.laps.append(Lap(number, 60.0, [20.0] * len(timer.bounds)))
            with patch.object(ui.position, 'update', update):
                app.frames(1)
            app.frames(3)

        cross(0)
        cross(1)
        app.pause()
        cross(2)  # Begun before it,
        cross(3)  # all of it in it,
        app.pause()
        app.frames(5)
        cross(4)  # and ended after it.
        cross(5)
        self.assertEqual([lap.number for lap in logged], [1, 5])
        self.assertEqual(len(timer.laps), 5)
        app.pause()
        ui.drag.state = 'run'
        app.pause()
        self.assertEqual(ui.drag.state, 'wait')  # A run begun in the pause.

    def test_the_cameras_and_the_g_zero_go_on_in_a_pause(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.pause()
        with patch.object(ui.cameras, 'update', return_value=(200, 60, True, 0)) as looked, \
                patch.object(ui.hub, 'auto_zero') as zero:
            zero.add.return_value = None
            self.drive(app, 2)
            self.assertTrue(looked.called and zero.add.called)
            self.assertEqual(ui.camera_warning[:2], (200, 60))


class EndTests(PauseCase):
    def test_three_hours_after_it_was_made_the_drive_is_over_and_the_screen_said_so_before(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.speed = 0
        app.frames(4 * 3600, step=60)  # Nothing to do with the pause: a rest may last.
        app.pause()
        self.assertIn('3 時間', ui.notice.detail)
        path = ui.hub.log.path
        app.played.clear()
        app.frames(MAX_GAP_S - 15 * 60 - 60, step=30, draw=True)
        self.assertEqual(app.played, [])
        app.frames(70, step=10, draw=True)
        self.assertEqual((app.played, ui.notice.title), (['chime'], '一時停止中です'))
        ui.notice = None
        with Texts() as texts:
            ui.render()
        self.assertIn('一時停止中    あと 15 分で記録を終了します', [string for string, *_ in texts.boxes])
        app.frames(13 * 60, step=10, draw=True)
        self.assertEqual(ui.phase, 'paused')
        app.frames(120, step=10, draw=True)
        self.assertEqual((ui.phase, ui.open.id, ui.hub.log.enabled), ('stopped', None, False))
        self.assertIn('一時停止のまま 3 時間たったため、終了しました', self.told)
        self.assertEqual(app.played, ['chime'] * 2)
        self.assertTrue(path.with_suffix('.closed').exists())
        self.assertFalse(self.note.exists())
        app.frames(100, step=10)
        self.assertEqual(len(app.sessions()), 1)  # Nothing starts again by itself.

    def test_no_clock_that_jumps_ends_or_prolongs_it(self):
        app = self.app()
        app.hold()
        self.drive(app, 10)
        app.pause()
        for offset in (86400, -1.7e9, 400 * 86400, 0):
            self.world.offset = offset
            app.frames(2000, step=100)
            self.assertEqual(app.ui.phase, 'paused')
        self.world.offset = -86400
        app.frames(MAX_GAP_S - 8000 + 200, step=100)
        self.assertEqual(app.ui.phase, 'stopped')

    def test_each_way_to_end_it(self):
        app = self.app()
        ui = app.ui

        def quit_():
            ui.act('START')
            self.world.pass_(1)
            with Texts() as texts:
                ui.render()
            self.assertTrue(any('一時停止中です' in str(string) for string, *_ in texts.boxes))
            ui.act('A')

        def finish():
            ui._enter(len(DRIVES))
            for _ in range(3):
                ui.act('A')

        for end in (app.hold, finish, quit_):
            with self.subTest(end.__name__):
                app.hold()
                self.drive(app, 3)
                path = ui.hub.log.path
                app.pause()
                end()
                self.assertEqual((ui.phase, self.note.exists()), ('stopped', False))
                self.assertTrue(path.with_suffix('.closed').exists())
                ui.quitting = None

    def test_the_record_row_goes_on(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.pause()
        ui._enter(SETTINGS, ui._settings_panel('record'))
        ui.row['record'] = 0
        self.assertEqual((ui.settings_item.value, ui.settings_item.a), ('一時停止中', '再開'))
        ui.act('A')
        self.assertEqual((ui.phase, ui.settings_item.a), ('recording', '終了'))


class RestartTests(PauseCase):
    def paused(self, minutes=1, world=None):
        self.world = world or World()
        with App(self.root, self.world) as app:
            app.hold()
            self.drive(app, 60, step=2)
            app.pause()
            app.frames(minutes * 60, step=2)
            app.leave()
            return app.ui.open.id

    def test_it_comes_back_paused_in_the_same_boot_and_after_another_with_any_clock(self):
        for boot, offset, synchronised in ((False, 0, True), (False, -1.7e9, False), (True, 0, True), (True, 0, False),
                                           (True, -1.7e9, False), (True, 86400, False), (True, -86400, True)):
            with self.subTest(boot=boot, offset=offset, synchronised=synchronised):
                session = self.paused()
                self.world.reboot(1800, offset, synchronised) if boot else self.world.pass_(1800)
                self.world.offset = offset
                with App(self.root, self.world) as app:
                    ui, files = app.ui, len(app.sessions())
                    ui.render()
                    self.assertEqual((ui.phase, ui.open.id, ui.notice.title), ('paused', session, '一時停止中です'))
                    self.assertEqual(app.played, ['low'])
                    self.drive(app, 60)  # The GPS says the time: 31 minutes.
                    self.assertEqual((ui.phase, len(app.sessions()), ui.open.doubt), ('paused', files, None))
                    self.assertAlmostEqual(ui.open.pause_left, MAX_GAP_S - 1920, delta=5)
                    app.pause()
                    self.drive(app, 5)
                    self.assertEqual((ui.phase, ui.hub.log.session), ('recording', session))
                    self.assertEqual(len(app.sessions()), files + 1)
                    app.hold()

    def test_three_hours_later_it_is_over(self):
        for boot in (False, True):
            with self.subTest(boot=boot):
                self.paused()
                self.world.reboot(MAX_GAP_S, 0, True) if boot else self.world.pass_(MAX_GAP_S)
                with App(self.root, self.world) as app:
                    self.assertEqual((app.ui.phase, self.note.exists()), ('stopped', False))
                    recover(app.logs, now=lambda: time.time() + 3600)
                    self.assertEqual(len(list(app.logs.glob('*.csv'))) - len(list(app.logs.glob('*.obd*.csv')))
                                     - len(list(app.logs.glob('*.mode.csv'))), len(list(app.logs.glob('*.closed'))))

    def test_three_hours_after_all_by_the_true_time_it_ends_without_a_file_of_its_own(self):
        self.paused()
        self.world.reboot(9 * 3600, -4 * 86400)
        app = self.app()
        files = len(app.sessions())
        app.frames(20, gps=False)
        self.assertEqual(app.ui.phase, 'paused')
        self.drive(app, 5)
        self.assertEqual((app.ui.phase, app.ui.open.id, len(app.sessions())), ('stopped', None, files))
        self.assertIn('前回から 3 時間以上たったため、終了しました', self.told)

    def test_gone_on_in_doubt_after_more_than_three_hours_is_a_recording_of_its_own_and_may_be_paused(self):
        session = self.paused()
        self.world.reboot(9 * 3600, -4 * 86400)
        app = self.app()
        app.speed = 50
        app.pause()
        app.frames(20, gps=False, obd=True)
        app.pause()
        self.drive(app, 5)
        self.assertEqual(app.ui.phase, 'paused')
        self.assertNotEqual(app.ui.open.id, session)
        self.assertEqual(sorted(app.sessions().values()), sorted([session, app.ui.open.id]))
        note = json.loads(self.note.read_text())
        self.assertEqual((note['session'], note['paused']), (app.ui.open.id, True))

    def test_the_notes_of_0_8_3_and_0_8_4_go_on_recording(self):
        self.note.parent.mkdir(parents=True)
        old = {'session': 'c' * 32, 'boot': self.world.boot, 'elapsed': 40.0, 'utc': self.world.now - 60,
               'wall': self.world.now - 60, 'recorded': 600.0, 'before': None, 'since': None}
        self.note.write_text(json.dumps(old))
        app = self.app()
        self.assertEqual((app.ui.phase, app.ui.open.id), ('recording', 'c' * 32))
        app.pause()
        note = json.loads(self.note.read_text())
        self.assertEqual(note.keys(), old.keys() | {'metres', 'paused'})  # And they read this one: it is `old` with two more.
        self.assertEqual((note['elapsed'], note['recorded']), (self.world.uptime, 600.0))
        app.pause()
        self.assertEqual(json.loads(self.note.read_text()).keys(), old.keys() | {'metres'})

    def test_killed_at_any_moment_it_comes_back_as_it_was(self):
        from test_open import ProcessTests
        run = lambda *steps, **kwargs: ProcessTests.run_app(self, *steps, **kwargs)
        said = run(['hold'], ['drive', 60], ['pause'], ['kill'], status=9)
        session = said[-1]['id']
        self.world.pass_(5)
        said = run(['drive', 60], ['kill'], status=9)
        self.assertEqual([(one['phase'], one['id'], one['sent']) for one in said], [('paused', session, [])] * len(said))
        self.world.reboot(1800, -86400 * 400)
        said = run(['drive', 20], ['pause'], ['drive', 60], ['kill'], status=9)
        self.assertEqual([one['phase'] for one in said], ['paused'] * 2 + ['recording'] * 3)
        self.world.pass_(5)
        said = run(['drive', 20], ['pause'], ['hold'])
        self.assertEqual([one['phase'] for one in said], ['recording'] * 2 + ['paused', 'stopped'])
        self.assertEqual({one['id'] for one in said} - {None}, {session})
        self.assertEqual({id_ for _, id_ in ProcessTests.rows(self)}, {session})
        self.assertEqual(run()[0]['phase'], 'stopped')

    def test_a_note_that_cannot_be_written_is_said_and_written_as_soon_as_it_can_be(self):
        app = self.app()
        app.hold()
        app.frames(4)
        with refusing(OSError(28, 'full')):
            app.pause()
            app.frames(30, draw=True)
            self.assertIn('再起動すると、記録中に戻ることがあります', self.told)
            self.assertNotIn('paused', json.loads(self.note.read_text()))
        app.frames(90)
        app.ui.open._thread.join()
        self.assertIs(json.loads(self.note.read_text())['paused'], True)

    def test_a_pause_made_with_no_true_time_gets_it_later(self):
        self.world = World(synchronised=False)
        app = self.app()
        app.hold()
        app.frames(4, gps=False, obd=True)
        app.pause()
        self.assertIsNone(json.loads(self.note.read_text())['utc'])
        began = self.world.now
        app.frames(600, gps=False)
        app.frames(4)
        app.ui.open._thread.join()
        self.assertAlmostEqual(json.loads(self.note.read_text())['utc'], began, delta=.1)


class CardTests(PauseCase):
    def test_a_card_full_as_the_pause_begins_is_told_and_nothing_is_written_when_it_has_room_again(self):
        app = self.app()
        ui = app.ui
        with patch('dm_recording.RESUME_S', .05):
            app.hold()
            self.drive(app, 10)
            log = ui.hub.log
            with patch.object(log, '_room', side_effect=CardFull('full')):
                app.pause()
                deadline = time.perf_counter() + 5
                while not log.error and time.perf_counter() < deadline:
                    time.sleep(.01)
                app.frames(3, draw=True)
                self.assertEqual((ui.record_state, log.trouble, ui.recording_problem), ('paused', 'full', None))
                with Texts() as texts:
                    ui.notice = None
                    ui.render()
                self.assertIn('一時停止中    カードを確認：設定 → 記録先', [string for string, *_ in texts.boxes])
                app.pause()
                self.assertEqual((ui.notice.title, ui.record_state), ('記録できていません', 'error'))
                app.pause()
            while log.error and time.perf_counter() < deadline:
                time.sleep(.01)
            before = len(app.sessions())
            self.drive(app, 10, draw=True)
            self.assertNotIn('再開', ui.toast[0])
            self.assertEqual((log.error, len(app.sessions())), (False, before))
            app.pause()
            self.drive(app, 10)
            self.assertEqual(len(app.sessions()), before + 1)
            self.assertEqual(ui.phase, 'recording')

    def test_without_its_card_it_can_be_paused_and_goes_on_once_the_card_is_there(self):
        with App(self.root, self.world) as app:
            app.hold()
            app.frames(5)
            app.pause()
            app.leave()
        self.world.pass_(60)
        app = self.app(card=False)
        ui = app.ui
        ui.render()
        self.assertEqual((ui.phase, ui.notice.title), ('paused', '一時停止中です'))
        app.pause()
        self.assertEqual(ui.notice.title, '記録を待っています')
        app.pause()
        app.card = True
        app.frames(12, draw=True)
        self.assertEqual((ui.phase, len(app.sessions()), ui.hub.log.folder), ('paused', 1, app.logs))
        app.pause()
        app.frames(5)
        self.assertEqual((ui.phase, len(app.sessions())), ('recording', 2))

    def test_a_recorder_that_gave_up_goes_on_in_a_new_file(self):
        app = self.app()
        app.hold()
        app.frames(5)
        app.pause()
        app.ui.hub.log.error, app.ui.hub.log.trouble, app.ui.hub.log.enabled = True, 'halted', False
        app.pause()
        app.frames(5)
        self.assertEqual((app.ui.phase, len(app.sessions())), ('recording', 2))


class ForgottenTests(PauseCase):
    def test_driving_on_in_a_pause_warns_until_he_goes_on_and_starts_nothing(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(60, draw=True)
        app.pause()  # Parked, and then he forgets it.
        app.frames(300, draw=True)
        app.played.clear()
        app.speed = 40
        app.frames(9, draw=True)
        self.assertEqual(app.played, [])
        app.frames(3, draw=True)
        self.assertEqual((app.played, ui.notice.title), (['chime'], '一時停止のままです'))
        self.assertIn('L2+R2 を 1 秒', ui.notice.detail)
        with Texts() as texts:
            ui.render()
        self.assertIn('一時停止中・記録していません    L2+R2 を 1 秒で再開', [string for string, *_ in texts.boxes])
        app.frames(120, draw=True)
        self.assertEqual((app.played, ui.phase), (['chime'] * 3, 'paused'))
        app.pause()
        app.played.clear()
        app.frames(300, draw=True)
        self.assertEqual(app.played, [])

    def test_one_made_while_driving_is_meant_the_warning_comes_later_and_b_ends_it(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.speed = 60
        app.frames(60, draw=True)
        app.pause()
        app.played.clear()
        app.frames(55, draw=True)
        self.assertEqual(app.played, [])
        app.frames(8, draw=True)
        self.assertEqual(app.played, ['chime'])
        ui.act('B')
        self.assertFalse(ui.menu_open)
        app.frames(600, draw=True)
        self.assertEqual(app.played, ['chime'])
        app.speed = 0
        app.frames(700, draw=True)
        app.speed = 60
        app.frames(15, draw=True)  # Another drive.
        self.assertEqual(app.played, ['chime'] * 2)
        app.pause()
        app.pause()  # And another pause.
        app.frames(65, draw=True)
        self.assertEqual(app.played.count('chime'), 3)

    def test_started_again_in_a_pause_and_driven_off_it_warns(self):
        with App(self.root, self.world) as app:
            app.hold()
            app.frames(60)
            app.pause()
            app.leave()
        self.world.reboot(3600, -4 * 86400)
        app = self.app()
        app.speed = 50
        app.frames(8, draw=True)
        self.assertEqual((app.played, app.ui.notice.title), (['low'], '一時停止中です'))
        app.frames(10, draw=True)
        self.assertEqual((app.played, app.ui.phase), (['low', 'chime'], 'paused'))
        self.assertEqual(len(app.sessions()), 1)

    def test_once_it_ended_by_itself_on_the_road_the_missing_recording_is_told_though_b_was_pressed(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(5, draw=True)
        app.pause()
        app.speed = 60
        app.frames(15, draw=True)
        ui.act('B')
        app.frames(MAX_GAP_S - 60, step=5, draw=True)
        self.assertTrue(ui.unrecorded_ok)
        app.frames(180, draw=True)
        self.assertEqual((ui.phase, ui.unrecorded), ('stopped', True))
        self.assertEqual(self.told[-1], 'L2+R2 を 1 秒押すと記録開始')

    def test_every_screen_says_it(self):
        app = self.app()
        ui = app.ui
        app.hold()
        app.frames(5)
        app.pause()
        ui.notice = None
        for mode in range(len(MODES)):
            for panel in range(len(MODES[mode].panels)):
                for menu in (False, True):
                    ui._enter(mode, panel)
                    ui.menu_open = menu
                    with self.subTest(mode=mode, panel=panel, menu=menu), Texts() as texts:
                        ui.render()
                        self.assertIn('一時停止中', [string for string, *_ in texts.boxes])
                        self.assertEqual([fault for fault in texts.faults() if '一時停止' in fault], [])
        ui.web.close()
        with patch('dm_fault.draw') as drawn:
            ui._fallback(Mock())
        self.assertEqual((drawn.call_args.args[2], drawn.call_args.args[-1]), ('一時停止中', False))


class SendingTests(PauseCase):
    def test_no_file_of_a_drive_that_is_not_over_is_sent_by_itself(self):
        app = self.app()
        auto = app.ui.auto
        app.hold()
        app.frames(5)
        app.ui.hub.split_log(app.ui.timer.course)
        app.frames(5)
        app.pause()
        first = sorted(app.logs.glob('*.closed'))[0]
        os.utime(first, (time.time() - 3600,) * 2)
        app.ui.update()
        self.assertEqual((auto.drive, auto.recording, auto.where[2]), (app.ui.open.id, True, app.ui.hub.log.path))
        auto.choice, sent = 'detail', []
        auto.cards = lambda: [(app.logs, None)]
        key = Mock(token='t', target=SimpleNamespace(expires=None))
        with patch('dm_web_auto.Credential', return_value=key), \
                patch.object(auto, '_pass', side_effect=lambda key, target, choice, stop, queue: sent.append(
                    [path.stem for path, *_ in queue]) or 60):
            auto.step()
            self.assertEqual(sent, [])
            app.hold()  # The end.
            app.ui.update()
            auto.step()
            self.assertEqual(sent, [[first.stem]])  # The last file waits its ten minutes.


class RefreshTests(PauseCase):
    def test_the_note_is_not_written_again_and_again_in_a_pause(self):
        app = self.app()
        app.hold()
        app.frames(5)
        app.pause()
        with patch('dm_open.os.replace', side_effect=os.replace) as replaced:
            app.frames(3600, step=5)
        self.assertEqual(replaced.call_count, 0)
        self.assertEqual(dm_open.MAX_GAP_S - app.ui.open.pause_left, 3600)
