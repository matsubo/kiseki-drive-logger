# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""自分のコース: what the Web gives, what is kept and dropped of it, when it is asked for, and the laps by it. The drive is made
up, in the open sea."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
from itertools import accumulate
import json
import math
import os
from pathlib import Path
import secrets
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import pygame

import dm_display
from dm_ghost import Ghost
from dm_model import LapTimer, load_courses
from dm_own import NAME, OwnCourses, place
from dm_timing import PositionTimer
from dm_web_api import WebError
from dm_web_auto import ASK_COURSES, PERIOD, RETRY_ASKING, AutoSender
from dm_web_credential import Credential
from dm_web_display import draw as draw_web
from drive_mode_ui import SETTINGS, DriveModeUI
from layout import Texts
from test_web_api import Harness, Reply
from test_web_auto import FakeDevice, link


SHARED = json.loads((Path(__file__).parent / 'fixtures/own-course-run.json').read_text(encoding='utf-8'))
DRIVE = [(t / 1000, lat / 1e7, lon / 1e7, kmh / 100) for t, lat, lon, kmh in zip(*(
    accumulate(SHARED['drive'][key]) for key in ('t_ms', 'lat_e7', 'lon_e7', 'speed_kmh_x100')))]
LONG = '山の上のとても長い名前のサーキットの逆回りのレイアウトでシケインを通らない方のコース'[:40]


def row(**changes):
    return SHARED['course'] | changes


def moved(course, points):
    """The course with its timing line some points further on."""
    line = course['points_e7']
    return course | {'points_e7': line[points:] + line[:points], 'revision': course['revision'] + 1}


def answer(*rows, state='one', **changes):
    return {'schema': 'kiseki.own-courses/1', 'allowed': True, 'state': state, 'courses': list(rows)} | changes


UNCHANGED = {'schema': 'kiseki.own-courses/1', 'allowed': True, 'state': 'one'}
REFUSED = {'schema': 'kiseki.own-courses/1', 'allowed': False}


class LapTests(unittest.TestCase):
    def test_laps_while_driving_are_those_that_the_web_finds_later_within_its_error(self):
        """KISEKI Web finds the same laps in the same file (trackday.test_handheld)."""
        with tempfile.TemporaryDirectory() as folder:
            own = OwnCourses(Path(folder), Ghost(courses=[]).forbids)
            with redirect_stdout(io.StringIO()):
                own.take(answer(row()), lambda: True)
        course, = own.courses
        timer = LapTimer(course)
        position, deltas = PositionTimer(course, timer), []
        for t, lat, lon, kmh in DRIVE:
            self.assertIsNotNone(position.update(lat, lon, t, True, kmh))
            deltas.append(timer.delta())
        told = [lap for lap in SHARED['laps'] if lap['time_ms'] is not None]
        self.assertEqual([lap['status'] for lap in SHARED['laps'][1:-1]], ['reference'] * len(timer.laps))
        for lap, by_the_web in zip(timer.laps, told):
            self.assertAlmostEqual(lap.time * 1000, by_the_web['time_ms'], delta=by_the_web['error_ms'])
            self.assertEqual(len(lap.sectors), 3)
            self.assertAlmostEqual(sum(lap.sectors), lap.time)
        # The difference to the best lap shows from the second lap on, and ends as the one between the two.
        self.assertTrue(all(delta is None for delta, (t, *_) in zip(deltas, DRIVE) if t < timer.laps[0].time))
        ends = list(accumulate((lap.time for lap in timer.laps), initial=timer.lap_start - sum(lap.time for lap in timer.laps)))
        last = [delta for delta, (t, *_) in zip(deltas, DRIVE) if t < ends[2]][-1]
        self.assertAlmostEqual(last, timer.laps[1].time - timer.laps[0].time, delta=.15)


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.said = self.enterContext(redirect_stdout(io.StringIO()))


class KeptTests(Folder):
    def held(self):
        return OwnCourses(self.root, Ghost().forbids)

    def test_the_list_outlives_the_app_in_a_file_for_its_owner_alone(self):
        own = self.held()
        self.assertEqual((own.courses, own.state), ((), ''))
        own.take(answer(row(name=LONG), row(id=str(uuid4()), direction='')), lambda: True)
        self.assertEqual(stat.S_IMODE((self.root / NAME).stat().st_mode), 0o600)
        again = self.held()
        self.assertEqual([(c.id, c.name, c.direction, c.own) for c in again.courses], [(c.id, c.name, c.direction, c.own) for c in own.courses])
        self.assertEqual((again.state, again.courses[0].name, again.courses[0].closed, again.courses[0].public_road), ('one', LONG, True, False))
        before = again.courses
        again.take(UNCHANGED, lambda: True)
        self.assertIs(again.courses, before)
        # Neither a place nor a name in the log.
        self.assertNotIn(LONG, self.said.getvalue())
        self.assertIn('2 held', self.said.getvalue())

    def test_no_word_no_link_or_an_erase_leaves_nothing(self):
        for end in (lambda own: own.take(REFUSED, lambda: True), lambda own: own.forget(), lambda own: own.forget(erased=True)):
            own = self.held()
            own.take(answer(row()), lambda: True)
            end(own)
            self.assertEqual((own.courses, own.state, (self.root / NAME).exists()), ((), '', False))
            self.assertEqual(self.held().courses, ())
        # An answer that arrives after he erased the link.
        own.take(answer(row()), lambda: False)
        self.assertFalse(own.courses or (self.root / NAME).exists())

    def test_what_this_app_does_not_know_changes_nothing(self):
        own = self.held()
        own.take(answer(row()), lambda: True)
        before = own.courses
        line = row()['points_e7']
        for bad in (answer(row(id='x')), answer(row(id=7)), answer(row(name=None)),
                    answer(row(revision=0)), answer(row(revision=True)), answer(row(direction='left')), answer(row(length_m=None)),
                    answer(row(length_m=row()['length_m'] + 2)), answer(row(points_e7=line[:7])), answer(row(points_e7=[line[0], *line])),
                    answer(row(points_e7=[[950000000, 0], *line[1:]])), answer(row(points_e7=[[.5, 0], *line[1:]])), answer(row(), row()),
                    answer(*[row(id=str(uuid4())) for _ in range(51)]), answer({}), answer(state=None), answer(courses={}),
                    UNCHANGED | {'state': 'two'}, UNCHANGED | {'schema': 'kiseki.own-courses/2'}, {'allowed': 1}, {}):
            with self.subTest(bad=str(bad)[:90]), self.assertRaises((ValueError, TypeError, KeyError, AttributeError)):
                own.take(bad, lambda: True)
        self.assertEqual((own.courses, own.state), (before, 'one'))
        self.assertIs(own.courses, before)
        # A name that cannot be drawn costs neither the course nor the others.
        own.take(answer(row(name='山\u200dの\nコース'), row(id=str(uuid4()), name='\u200d'), state='names'), lambda: True)
        self.assertEqual([course.name for course in own.courses], ['山のコース', '自分のコース'])
        # What a later Web adds to a row is left alone.
        own.take(answer(row(colour='red'), state='two', more=1), lambda: True)
        self.assertEqual(own.state, 'two')
        (self.root / NAME).write_text('{"state": 1')
        self.assertEqual(self.held().courses, ())

    def test_a_list_that_cannot_be_kept_is_not_used(self):
        own = self.held()
        with patch('dm_own.write_private', side_effect=OSError(28, 'full')), self.assertRaises(OSError):
            own.take(answer(row()), lambda: True)
        self.assertEqual((own.courses, own.state), ((), ''))

    def test_a_course_on_a_public_road_known_here_is_left_out(self):
        roads = [course for course in load_courses() if course.public_road or course.kind == 'touge']
        a_pass, gaien = roads[0], next(road for road in roads if road.id == 'jingu-gaien')
        east = lambda lat: .0004 / math.cos(math.radians(lat))
        rows = []
        for road in (gaien, a_pass):
            # Round: along the road, and back beside it.
            there = [road.latlon_at(road.length_m * .5 + 20 * n) for n in range(20)]
            back = [(lat, lon + east(lat)) for lat, lon in reversed(there)]
            points = [[round(lat * 1e7), round(lon * 1e7)] for lat, lon in there + back]
            length = 0
            kx = 111320 * math.cos(math.radians(sum(lat for lat, _ in points) / len(points) / 1e7))
            for (a, b), (c, d) in zip(points, points[1:] + points[:1]):
                length += math.hypot((d - b) / 1e7 * kx, (c - a) / 1e7 * 110540)
            rows.append(row(id=str(uuid4()), points_e7=points, length_m=length))
        own = self.held()
        own.take(answer(*rows, row()), lambda: True)
        self.assertEqual([course.name for course in own.courses], [row()['name']])
        self.assertEqual((own.left_out, self.held().left_out), (2, 2))


class WebOfOwn(FakeDevice):
    def __init__(self):
        super().__init__()
        self.supports_courses, self.asked = True, []
        self.reply = answer(row())

    def fetch_courses(self, key, state, stop):
        self.asked.append(state)
        if stop.is_set():
            raise InterruptedError
        reply = self.reply() if callable(self.reply) else self.reply
        if isinstance(reply, Exception):
            raise reply
        return reply


class AskedTests(Folder):
    def setUp(self):
        super().setUp()
        self.config, self.now, self.device = self.root / 'config', 0, WebOfOwn()
        self.config.mkdir()
        self.auto = AutoSender(self.config, self.device, clock=lambda: self.now, grace=0)
        self.addCleanup(self.auto.close)
        self.auto.cards = lambda: []
        self.auto.own = self.own = OwnCourses(self.config, Ghost(courses=[]).forbids)
        self.target = SimpleNamespace(handle='driver', vehicle=str(uuid4()), expires=datetime.now(timezone.utc) + timedelta(days=90))
        self.link()
        self.announce()
        self.state()

    def link(self):
        return link(self.config, secrets.token_urlsafe(32), self.target)

    def announce(self, courses=True):
        (self.config / 'web.features').write_text(json.dumps({'courses': courses}))

    def state(self, speed=None, recording=False, drive=None):
        self.auto.update(speed, None, None, None, recording=recording, drive=drive)

    def step(self, after=0):
        self.now += after
        return self.auto.step()

    def test_asked_with_auto_send_off_at_the_start_every_hour_and_when_he_opens_kiseki_web(self):
        self.assertEqual(self.step(), PERIOD)
        self.assertEqual((self.device.asked, len(self.own.courses)), ([''], 1))
        self.device.reply = UNCHANGED
        self.step(ASK_COURSES - 1)
        self.assertEqual(len(self.device.asked), 1)
        self.step(1)
        self.auto.web_opened()
        self.step()
        self.assertEqual(self.device.asked, ['', 'one', 'one'])
        # The list as it is there now, also when it is empty.
        self.device.reply = answer(state='none')
        self.step(ASK_COURSES)
        self.assertEqual((self.own.courses, self.own.state), ((), 'none'))

    def test_never_while_driving_or_with_a_recording_open(self):
        for busy in (dict(speed=1.4), dict(speed=80), dict(recording=True), dict(drive='paused-one'), dict(speed=0, recording=True)):
            self.state(**busy)
            self.step(ASK_COURSES)
        self.assertEqual((self.device.asked, self.device.probes), ([], 0))
        self.state(speed=.4)  # The GPS of a car that stands.
        self.step()
        self.assertEqual(len(self.device.asked), 1)

    def test_a_recording_begun_meanwhile_ends_it_and_it_is_asked_again_once_parked(self):
        def drives_off():
            self.state(speed=0, recording=True)
            return answer(row())
        self.device.reply = drives_off
        self.step()
        self.assertEqual(self.own.courses, ())
        self.device.reply = answer(row())
        self.step()
        self.assertEqual(len(self.device.asked), 1)
        self.state()
        self.step()
        self.assertEqual(len(self.own.courses), 1)

    def test_no_link_no_word_from_the_web_and_an_older_web_ask_nothing(self):
        self.announce(False)
        self.step()
        self.announce()
        self.device.supports_courses = False  # Another version of it than last time.
        self.step(ASK_COURSES)
        self.device.supports_courses = True
        Credential(self.config).delete()
        self.step(ASK_COURSES)
        self.assertEqual(self.device.asked, [])

    def test_without_a_network_or_with_a_strange_answer_the_list_stays_and_it_is_tried_again(self):
        self.step()
        held = self.own.courses
        for trouble in (OSError('no network'), WebError('x', 'server'), WebError('x', 'limited'), WebError('x', 'forbidden'), {}, answer(row(id=1))):
            self.device.reply = trouble
            self.auto.web_opened()
            count = len(self.device.asked)
            self.step()
            self.step(RETRY_ASKING - 1)
            self.assertEqual(len(self.device.asked), count + 1)
            self.step(1)
            self.assertEqual(len(self.device.asked), count + 2)
        self.assertIs(self.own.courses, held)

    def test_they_go_with_the_link_however_it_ends(self):
        def refused(reason):
            key = Credential(self.config)
            key.load()
            key.save(None)  # As Device does at a 401.
            return WebError('x', reason)

        for reason in ('auth', 'vehicle', 'lost'):
            self.device.reply = answer(row())
            self.link()
            self.auto.web_opened()
            self.auto.enable('detail')
            self.step()
            self.assertEqual(len(self.own.courses), 1)
            self.device.reply = lambda: refused(reason)
            self.auto.web_opened()
            self.step()
            self.assertEqual((self.own.courses, (self.config / NAME).exists(), self.auto.on), ((), False, False), reason)
        # Found while it was asked whether the handheld is lost, with auto-send off.
        self.device.reply = answer(row())
        self.link()
        self.auto.web_opened()
        self.step()
        (self.config / 'web.features').write_text('{"courses": true, "lost": true}')

        def lost(*_):
            raise refused('lost')

        with patch.object(self.device, 'recheck', side_effect=lost):
            self.step()
        self.assertEqual((self.own.courses, (self.config / NAME).exists()), ((), False))
        # Another worker of the app, or the version before, met the 401.
        self.device.reply = answer(row())
        self.link()
        self.auto.web_opened()
        self.step()
        Credential(self.config).delete()
        self.step()
        self.assertEqual(self.own.courses, ())
        self.assertFalse((self.config / NAME).exists())


class DeviceTests(Harness):
    def test_the_whole_list_is_read_and_only_from_a_web_that_has_it(self):
        self.vault.token = self.secret
        rows = [row(id=str(uuid4())) for _ in range(20)]
        big = Reply(answer(*rows))
        self.assertGreater(len(big.data), 8192)
        self.steps = [('capabilities', Reply(self.caps | {'own_courses_schema': 'kiseki.own-courses/1'}))]
        self.device.probe(self.clock)
        self.assertTrue(self.device.supports_courses)
        posted = []

        def request(method, path, body, headers):
            posted.append((method, path, json.loads(body), headers['Authorization']))
            self.connection.getresponse.return_value = big

        self.connection.request.side_effect = request
        self.assertEqual(self.device.fetch_courses(self.vault, 'one', self.clock)['courses'], rows)
        self.assertEqual(posted, [('POST', '/api/device/courses', self.marker | {'state': 'one'}, 'Bearer ' + self.secret)])
        big.data = b' ' * (1 << 20) + big.data
        with self.assertRaises(WebError):
            self.device.fetch_courses(self.vault, 'one', self.clock)
        self.connection.request.side_effect = self.request
        for older in ({}, {'own_courses_schema': 'kiseki.own-courses/2'}):
            self.steps = [('capabilities', Reply(self.caps | older))]
            self.device.probe(self.clock)
            self.assertFalse(self.device.supports_courses)


class ScreenTests(Folder):
    def setUp(self):
        super().setUp()
        self.addCleanup(pygame.quit)
        self.ui = self.open_ui()

    def open_ui(self):
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            ui = DriveModeUI(windowed=True, config_dir=self.root)
        ui.notice = None
        self.addCleanup(delattr, ui, 'display')
        self.addCleanup(ui.history.close)
        self.addCleanup(ui.hub.close)
        ui.auto.cards = lambda: []
        return ui

    def take(self, *rows, state='one'):
        self.ui.tm.speed_gnss = 0
        self.ui.own.take(answer(*rows, state=state), lambda: True)
        self.ui._auto_sync()

    def course_panel(self):
        self.ui._enter(1, [panel.key for panel in self.ui.mode.panels].index('course') if self.ui.mode.key == 'circuit' else 4)
        self.assertEqual((self.ui.mode.key, self.ui.panel.key), ('circuit', 'course'))

    def choose(self):
        """The first own course, with the buttons."""
        self.course_panel()
        self.ui.course_cursor['circuit'] = 0
        self.ui.act('A')
        self.assertTrue(self.ui.timer.course.own)

    def drive(self, until=110):
        for t, lat, lon, kmh in DRIVE:
            if t < until:
                self.ui.hub.samples.put((t, dict(racebox_connected=True, fix='3D', hacc_m=1, lat=lat, lon=lon, speed_gnss=kmh), None))
        self.ui.hub.apply(self.ui.tm, self.ui.estimator, until, self.ui._fix)

    def fits(self, notice):
        fonts, room = self.ui.display.f, dm_display._NOTICE.width - 20
        self.assertLess(max(fonts.loud.size(notice.title)[0], fonts.jp.size(notice.detail)[0]), room)

    def test_they_stand_first_are_chosen_like_the_others_and_never_among_the_passes(self):
        ui, bundled = self.ui, [*self.ui.routes('circuit')]
        touge, first = [*ui.routes('touge')], ui.timer.course
        self.take(row(), row(id=str(uuid4()), name='二つ目'))
        self.assertEqual([c.name for c in ui.routes('circuit')], [row()['name'], '二つ目', *(c.name for c in bundled)])
        self.assertEqual(ui.routes('touge'), touge)
        # Nothing is chosen for him.
        self.assertIs(ui.timer.course, first)
        self.assertIs(ui.routes('circuit')[ui.course_cursor['circuit']], first)
        self.choose()
        self.drive()
        self.assertEqual(len(ui.timer.laps), 2)
        ui._auto_sync()
        mode, hint = ui.hub.log.hint
        self.assertEqual(hint, ui.timer.course.id)
        # As the recorder and the upload take a course (dm_web_v2).
        self.assertTrue(len(hint) <= 48 and hint.replace('-', '').isalnum() and hint.isascii())
        # The same after a restart, without a network.
        self.assertEqual(self.open_ui().timer.course.id, hint)

    def test_a_moved_line_starts_the_laps_anew_and_another_name_does_not(self):
        ui = self.ui
        self.take(row())
        self.choose()
        self.drive()
        timer = ui.timer
        self.take(row(name='別の名前'), row(id=str(uuid4())), state='two')
        self.assertIs(ui.timer, timer)
        self.assertEqual((ui.timer.course.name, len(ui.timer.laps), ui.notice), ('別の名前', 2, None))
        self.take(moved(row(), 12), state='three')
        self.assertIsNot(ui.timer, timer)
        self.assertEqual((ui.timer.laps, ui.timer.best, ui.position.timer), ([], None, ui.timer))
        self.assertIs(ui.timer.course, ui.course['circuit'])
        self.assertIs(ui.hub.log.course, ui.timer.course)
        self.assertEqual(ui.notice.title, '計測線が変わりました')
        self.fits(ui.notice)
        # Moved while the app was off: still the course that he chose.
        saved = json.loads(ui.config.read_text())
        saved['routes']['circuit'] = place(saved['routes']['circuit']) + '-1'
        ui.config.write_text(json.dumps(saved))
        self.assertEqual(self.open_ui().timer.course.id, ui.timer.course.id)

    def test_a_deleted_course_gives_way_to_a_bundled_one_and_he_is_told(self):
        ui = self.ui
        self.take(row(), row(id=str(uuid4()), name='二つ目'))
        self.choose()
        self.take(row(id=str(uuid4()), name='二つ目'), state='two')
        self.assertFalse(ui.timer.course.own)
        self.assertEqual(ui.notice.title, 'コースがありません')
        self.fits(ui.notice)
        self.assertEqual(sum(c.own for c in ui.routes('circuit')), 1)

    def test_nothing_changes_while_recording_but_by_his_own_erase(self):
        ui = self.ui
        self.take(row())
        self.choose()
        self.drive()
        timer, log = ui.timer, ui.hub.log
        ui.open.id, log.enabled = 'a-drive', True
        ui._auto_sync()
        self.take(moved(row(), 12), state='two')
        ui.own.forget()  # The Web ended the link.
        ui._auto_sync()
        self.assertIs(ui.timer, timer)
        ui.own.forget(erased=True)
        self.assertTrue(ui.routes('circuit')[0].own)  # Nothing was left to erase: gone already.
        ui.open.id, log.enabled = None, False
        ui.tm.speed_gnss = 30
        ui._auto_sync()
        self.assertIs(ui.timer, timer)  # Not under a drive that is not recorded, either.
        ui.tm.speed_gnss = 0
        ui._auto_sync()
        self.assertFalse(any(c.own for c in ui.routes('circuit')))
        self.take(row(), state='three')
        ui.open.id, log.enabled = 'a-drive', True
        ui.own.forget(erased=True)
        ui._auto_sync()
        self.assertFalse(any(c.own for c in ui.routes('circuit')))

    def test_erasing_the_link_erases_them(self):
        ui = self.ui
        link(self.root, secrets.token_urlsafe(32), SimpleNamespace(handle='driver', vehicle=str(uuid4()),
                                                                   expires=datetime.now(timezone.utc) + timedelta(days=9)))
        self.take(row())
        ui._web()
        ui.act('X')
        with Texts() as texts:
            draw_web(ui.display, ui.web)
        self.assertIn('本体の連携情報と自分のコースを消去します。元に戻せません。', [string for string, *_ in texts.boxes])
        ui.web.confirm_at = 0
        ui.act('Y')
        ui.web.worker.join(5)
        self.assertFalse((self.root / NAME).exists() or Credential(self.root).load())
        ui._auto_sync()
        self.assertFalse(any(c.own for c in ui.routes('circuit')))

    def test_the_list_opens_on_the_circuit_where_the_car_is(self):
        ui = self.ui
        self.take(row())
        fuji = next(c for c in ui.routes('circuit') if c.id == 'fuji')
        clubman, gp = (next(c for c in ui.routes('circuit') if c.id == key) for key in ('tokachi-clubman', 'tokachi'))
        ui.tm.fix = '3D'

        def at(lat, lon):
            ui.tm.lat, ui.tm.lon = lat, lon
            self.course_panel()
            return ui.routes('circuit')[ui.course_cursor['circuit']], ui.here

        own = ui.routes('circuit')[0]
        chosen = ui.timer.course
        self.assertEqual(at(*own.latlon_at(100)), (own, own))
        lat, lon = fuji.latlon_at(0)
        self.assertEqual(at(lat + .0015, lon), (fuji, fuji))  # The paddock, 170 m away.
        self.assertIs(ui.timer.course, chosen)  # Only the cursor: he decides.
        # Two layouts there: the one that he chose stays.
        ui.course['circuit'] = clubman
        self.assertEqual(at(*clubman.latlon_at(5)), (clubman, clubman))
        ui.course['circuit'] = gp
        self.assertEqual(at(*clubman.latlon_at(5)), (gp, gp))
        self.assertEqual(at(0, 0)[1], None)
        ui.tm.fix = 'NO FIX'
        self.assertEqual(at(*own.latlon_at(100))[1], None)

    def test_names_of_any_length_fit_every_screen_that_has_them(self):
        ui = self.ui
        self.enterContext(patch('dm_display._inverted', return_value=False))
        self.take(*(row(id=str(uuid4()), name=name, direction=way) for name, way in (
            (LONG, 'cw'), ('W' * 40, 'ccw'), ('8', ''))), *(row(id=str(uuid4())) for _ in range(17)))
        texts, found = self.enterContext(Texts()), []

        def shot(name, *said):
            texts.clear()
            ui.render()
            found.extend(f'{name}: {fault}' for fault in texts.faults())
            strings = [string for string, *_ in texts.boxes]
            for words in said:
                self.assertTrue(any(words in string for string in strings), (name, words, strings))

        ui.tm.racebox_connected, ui.tm.fix = True, '3D'
        ui.tm.lat, ui.tm.lon = DRIVE[0][1:3]
        for i, way in enumerate(('右回り', '左回り', '個人計測')):
            self.course_panel()
            ui.course_cursor['circuit'] = i
            shot(f'list {i}', '自分のコース', way, '自分の走行から作った線', '01 / ' if not i else '')
            ui.act('A')
            shot(f'chosen {i}')
            ui._enter(1, 0)
            for hacc in (1, None):
                ui.tm.hacc_m = hacc
                shot(f'lap {i} {hacc}', '自分のコース・自動区間')
        self.course_panel()
        ui.toast = ('', 0)
        shot('here', '現在地')
        web = ui.web
        ui._enter(SETTINGS, ui._settings_panel('web'))
        web.target = SimpleNamespace(handle='driver', vehicle=str(uuid4()), visibility='followers',
                                     expires=datetime.now(timezone.utc) + timedelta(days=90))
        web.device.supports_courses = web.device.supports_ghost = True
        web.device.visibility = 'followers'
        web.linked = True
        web.screen = 'linked'
        shot('linked', '自分のコース 20 件')
        ui.own.courses, ui.own.left_out = (), 2
        shot('linked, all beside roads', '公道に近い')
        ui.own.left_out = 0
        shot('linked, none', '「連携の一覧」で渡すと')
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
