# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Cameras and roads from KISEKI Web: a set is taken whole or not at all, and what the app warns by never gets worse."""
from dataclasses import replace
from datetime import date, timedelta
import errno
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import dm_cameras
import dm_data
from dm_data import MASTER, Refused, current, take
from dm_net import NEVER


API = {'cameras-osm': 'api/v1/cameras', 'cameras-own': 'api/v1/cameras/own', 'cameras-removed': 'api/v1/cameras/removed',
       'roads-jp': 'api/v1/road-lines?country=JP'}


def camera(name, i, *, ways=(0,), limit=None, **more):
    """One of a row of cameras 1.1 km apart."""
    return {'type': 'Feature', 'id': name, 'geometry': {'type': 'Point', 'coordinates': [139 + i / 80, 35]},
            'properties': {'directions': [{'degrees': way, 'heading': None} for way in ways], 'maxspeed_kmh': limit} | more}


def road(name, **more):
    return {'type': 'Feature', 'id': name, 'geometry': {'type': 'LineString', 'coordinates': [[139, 35], [139, 35.02], [139, 35.04]]},
            'properties': {'name': name, 'name_en': name, 'short_name': '峠', 'region': '神奈川県', 'road': '県道', 'section': '南→北',
                           'restriction': None, 'source': 'OSM', 'public_road': True, 'in_app': True} | more}


class Web:
    """KISEKI Web without a network: `opened` as dm_update has it."""

    def __init__(self):
        self.osm = [camera(f'n{i}', i) for i in range(70)]
        self.own = [camera(f'own-{i}', 100 + i) for i in range(30)]
        self.removed = [{'id': f'n{i}'} for i in range(10)]
        self.roads = [road(f'road-{i}') for i in range(4)]
        self.day, self.more, self.lines = '2026-12-28', [], {}
        self.asked, self.at = [], {}  # `at`: what to do when that dataset is asked for.

    def bodies(self):
        def features(entries):
            return {'type': 'FeatureCollection', 'license': 'x', 'attribution': 'y', 'features': entries}

        whole = dict(zip(API, (features(self.osm), features(self.own), {'removed': self.removed}, features(self.roads))))
        return {name: json.dumps(body).encode() for name, body in whole.items()}

    def index(self):
        lines = [{'id': name, 'url': MASTER + API[name], 'version': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw),
                  'count': len(next(value for value in json.loads(raw).values() if isinstance(value, list))),
                  'updated_on': self.day, 'license': 'x', 'attribution': 'y', 'new': 1} | self.lines.get(name, {})
                 for name, raw in self.bodies().items()]
        return json.dumps({'datasets': self.more + lines, 'cameras_warned': 1}).encode()

    def opened(self, url, **headers):
        name = next((name for name, path in API.items() if MASTER + path == url), 'index')
        self.asked.append(name)
        body = self.index() if name == 'index' else self.bodies()[name]
        etag = f'W/"{hashlib.sha256(body).hexdigest()}"'
        if headers.get('If-None-Match') == etag:
            raise HTTPError(url, 304, 'Not Modified', None, None)
        if name in self.at:
            body = self.at[name](body)
        reply = io.BytesIO(body)
        reply.url, reply.headers = url, {'ETag': etag}
        return reply


class DataTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder, here = self.root / 'data', self.root / 'release'
        here.mkdir()
        self.enterContext(patch.object(dm_data, 'HERE', here))
        self.log = self.enterContext(patch('builtins.print'))
        self.web, self.stop, self.asked = Web(), Event(), {}
        self.release('2026-12-01')

    def release(self, day):
        """A new release brings what the Web has now."""
        bodies = self.web.bodies()
        bodies['roads-jp'] = dm_data.roads(json.loads(bodies['roads-jp']), [])
        for name, raw in bodies.items():
            (dm_data.HERE / dm_data.FILES[name]).write_bytes(raw)
        (dm_data.HERE / 'data.json').write_text(json.dumps({
            'versions': {name: hashlib.sha256(raw).hexdigest() for name, raw in self.web.bodies().items()},
            'updated': {'cameras': day, 'roads': day}}))

    def take(self):
        """One day's question. What the log says."""
        self.log.reset_mock()
        self.web.asked.clear()
        self.asked = take(self.folder, self.web.opened, self.stop, self.asked)
        return '\n'.join(str(call.args[0]) for call in self.log.call_args_list)

    def names(self):
        return sorted(path.name for path in self.folder.iterdir()) if self.folder.exists() else []

    def warned(self):
        return len(current(self.folder, 'cameras').places)

    def add(self, count=1):
        self.web.own += [camera(f'new-{len(self.web.own)}', 100 + len(self.web.own)) for _ in range(count)]

    # ---- taking ----

    def test_the_release_s_own_serve_until_something_new_is_there(self):
        self.assertEqual((self.warned(), current(self.folder, 'cameras').updated), (90, '2026-12-01'))
        self.take()
        self.assertEqual((self.web.asked, self.names()), (['index'], []))
        self.add()
        self.take()
        self.assertEqual(self.web.asked, ['index', 'cameras-own'])  # The other lists are on the card already.
        found = current(self.folder, 'cameras')
        self.assertEqual((len(found.places), found.updated), (91, '2026-12-28'))
        self.assertIsNone(current(self.folder, 'roads').path)
        self.take()
        self.assertEqual(self.web.asked, ['index'])

    def test_nothing_new_costs_one_short_answer(self):
        self.take()
        real, codes = self.web.opened, []

        def opened(url, **headers):
            try:
                return real(url, **headers)
            except HTTPError as error:
                codes.append(error.code)
                raise

        self.web.opened = opened
        self.take()
        self.assertEqual((self.web.asked, codes), (['index'], [304]))
        self.take()  # Still remembered.
        self.assertEqual(codes, [304, 304])

    def test_the_same_answer_is_looked_at_again_once_other_sets_are_in_use(self):
        """The set that came by it broke on the card, or another release is installed."""
        self.add()
        self.take()
        (self.folder / 'cameras-1/cameras.json').write_bytes(b'{}')
        self.assertEqual(self.warned(), 90)
        self.take()
        self.assertEqual((self.warned(), self.names()), (91, ['cameras-2']))

    def test_the_three_lists_come_from_one_fetch(self):
        """The new list is there, the list of the removed that belongs to it is not: neither is taken."""
        self.add()
        self.web.removed.append({'id': 'n20'})
        self.web.at['cameras-removed'] = lambda body: body[:-9]
        with self.assertRaises(Refused):
            self.take()
        self.assertEqual((self.warned(), self.names()), (90, []))
        self.web.at.clear()
        self.take()
        self.assertEqual(self.warned(), 90)  # One more, one less.
        self.assertIn('n20', current(self.folder, 'cameras').content[2])

    def test_one_set_that_is_refused_leaves_the_other_one(self):
        self.web.roads[0]['properties']['short_name'] = '新しい名前'
        self.web.osm = []
        self.assertIn('cameras not taken', self.take())
        self.assertEqual(self.names(), ['roads-1'])
        self.assertEqual(current(self.folder, 'roads').content[0][0]['name_ja'], '新しい名前')

    def test_what_this_app_does_not_know_is_left_out(self):
        self.web.more = [{'id': 'roads-world', 'url': 5}, {'id': ['x']}, 7, {}]
        self.add()
        self.take()
        self.assertEqual(self.warned(), 91)

    # ---- the way here ----

    def test_only_trouble_that_can_pass_is_worth_another_try_today(self):
        def away(_):
            raise URLError('no route')

        def answers(code, **headers):
            def answer(_):
                raise HTTPError('x', code, 'x', {name.replace('_', '-'): value for name, value in headers.items()}, None)

            return answer

        self.add()
        for name, act, least in (
                ('index', away, 0), ('index', answers(503), 0), ('index', answers(429, Retry_After='900'), 900),
                ('index', answers(503, Retry_After='Mon, 28 Dec 2026 09:00:00 GMT'), 3600), ('index', answers(404), NEVER),
                ('index', answers(410), NEVER), ('index', answers(302), NEVER), ('cameras-own', away, 0),
                ('cameras-own', answers(404), NEVER), ('cameras-own', lambda body: body[:len(body) // 2], 0),
                ('cameras-own', lambda body: b'', 0), ('cameras-own', lambda body: body.replace(b'35', b'36', 1), NEVER)):
            with self.subTest(name=name, least=least):
                self.web.at = {name: act}
                with self.assertRaises(Refused) as caught:
                    self.take()
                self.assertEqual((caught.exception.again, self.asked), (least, {}))  # Nothing noted: it is asked in full.
                self.assertEqual((self.warned(), self.names()), (90, []))

    def test_only_from_kiseki_web_and_no_more_than_announced(self):
        self.add()
        for lines in ({'url': 'https://elsewhere.example/api/v1/cameras/own'}, {'url': 'http://kiseki.teraren.com/api/v1/cameras/own'},
                      {'bytes': 1 << 30}, {'bytes': 100}, {'bytes': True}, {'version': 'x'}, {'count': 5}, {'updated_on': '12/28'}, {'updated_on': '9999-99-99'}, {'updated_on': '2026-02-30'},
                      {'updated_on': str(date.today() + timedelta(2))},
                      {'id': 'cameras-other'}):
            with self.subTest(lines=lines):
                self.web.lines, self.asked = {'cameras-own': lines}, {}
                try:
                    self.take()
                except Refused as error:
                    self.assertEqual(error.again, NEVER)  # Tomorrow the clock may be right.
                self.assertIn('cameras not taken', '\n'.join(str(call.args[0]) for call in self.log.call_args_list))
                self.assertEqual((self.warned(), self.names()), (90, []))

    def test_another_form_is_not_taken(self):
        self.add()
        for name, body in (('index', b'[]'), ('index', b'{"datasets": 5}'), ('index', b'<html>'), ('cameras-own', b'[]'),
                           ('cameras-own', b'{"features": 5}'), ('cameras-own', b'{"features": {}}'), ('cameras-own', b'\xff\xfe')):
            with self.subTest(name=name, body=body):
                self.asked = {}
                self.web.at = {name: lambda _: body}
                self.web.lines = {'cameras-own': {'version': hashlib.sha256(body).hexdigest(), 'bytes': len(body), 'count': 0}}
                try:
                    self.take()
                except Refused as error:
                    self.assertIsNone(error.again)
                self.assertEqual((self.warned(), self.names()), (90, []))

    # ---- the content ----

    def test_a_bad_value_costs_only_itself(self):
        good = len(self.web.own)
        for bad in ([139, 5], [139], [None, 35], ['139', 35], [float('nan'), 35], 'x', None):
            entry = camera('bad', 60)
            entry['geometry']['coordinates'] = bad
            self.web.own.append(entry)
        self.web.own += [7, {}, {'geometry': None}, {'geometry': {'type': 'Point', 'coordinates': [139, 35]}}]
        for i, limit in enumerate(('80', 80.5, True, -1, 999)):
            self.web.own[i]['properties']['maxspeed_kmh'] = limit
        for i, ways in enumerate((None, 'N', ['x'], [{}], [{'degrees': 'N'}], [{'degrees': 9999}]), 5):
            self.web.own[i]['properties'] |= {'directions': ways, 'maxspeed_kmh': 60}
        self.web.removed += [7, {}, {'id': None}, {'id': []}]
        self.take()
        places = [place for _, place in current(self.folder, 'cameras').content[1]]
        self.assertEqual(len(places), good)
        self.assertEqual({row[2:] for row in places[:5]}, {((0,), None)})
        self.assertEqual({row[2:] for row in places[5:11]}, {((), 60)})

    def test_a_camera_in_a_tunnel_does_not_warn_the_road_above(self):
        self.add()
        self.web.own[-1]['properties']['in_tunnel'] = True
        self.web.own.append(camera('open', 150, in_tunnel=False))
        self.take()
        self.assertEqual(self.warned(), 91)

    def test_a_set_by_which_clearly_fewer_places_warn_is_refused(self):
        """90 in use: 86 is the least that is taken. Counted is what warns, whichever list takes it away."""
        def fewer(web, count):
            web.osm = web.osm[:-count]

        def silenced(web, count):
            web.removed += [{'id': f'n{i}'} for i in range(20, 20 + count)]

        def in_tunnels(web, count):
            for entry in web.own[:count]:
                entry['properties']['in_tunnel'] = True

        def doubled(web, count):
            for i in range(count):
                web.osm[30 + i]['geometry'] = web.own[i]['geometry']

        def nowhere(web, count):
            for entry in web.own[:count]:
                entry['geometry']['coordinates'] = [0, 0]

        for change in (fewer, silenced, in_tunnels, doubled, nowhere):
            for count, warned in ((5, 90), (4, 86)):
                with self.subTest(change=change.__name__, count=count):
                    self.web, self.asked = Web(), {}
                    change(self.web, count)
                    log = self.take()
                    self.assertEqual(self.warned(), warned)
                    self.assertEqual('would not warn' in log, warned == 90)
                    self.asked = take(self.folder, self.web.opened, self.stop, self.asked)
                    self.assertEqual(self.warned(), warned)  # And the day after, too.
            for path in self.folder.iterdir():
                (path / 'set.json').unlink()

    def test_many_small_steps_do_not_empty_the_list(self):
        left = []
        for _ in range(8):
            self.web.osm = self.web.osm[:-4]
            self.take()
            left.append(self.warned())
        self.assertEqual(left[:3], [86, 82, 78])
        self.assertEqual(set(left[3:]), {78})  # 85 % of the 90 of this release are 76.5.

    def test_a_list_with_clearly_fewer_entries_is_refused_whatever_warns(self):
        self.web.own = self.web.own[:20]
        self.assertIn('cameras-own: 20 entries', self.take())
        self.assertEqual(self.names(), [])

    def test_a_set_whose_places_have_moved_is_refused(self):
        for count, metres, taken in ((3, 1100, True), (4, 1100, False), (4, 160, True), (30, 140, True)):  # Of 30.
            with self.subTest(count=count, metres=metres):
                self.web, self.asked = Web(), {}
                for entry in self.web.own[:count]:
                    entry['geometry']['coordinates'] = [entry['geometry']['coordinates'][0], 35 + metres / 111195]
                self.assertEqual('not taken' in self.take(), not taken)
                self.assertEqual(bool(self.names()), taken)
                for path in self.folder.iterdir() if self.folder.exists() else ():
                    (path / 'set.json').unlink()
                    path.rename(self.root / f'{count}-{metres}')

    def test_a_set_that_forgets_the_limits_is_refused(self):
        self.web.osm = [camera(f'n{i}', i, limit=60 if i >= 20 else None) for i in range(70)]
        self.release('2026-12-01')
        for forgotten, taken in ((11, False), (10, True)):  # Of 50.
            with self.subTest(forgotten=forgotten):
                self.web.osm = [camera(f'n{i}', i, limit=60 if i >= 20 + forgotten else None) for i in range(70)]
                self.assertEqual('would tell a limit' in self.take(), not taken)
                self.assertEqual(bool(self.names()), taken)

    def test_a_road_stays_as_it_was_when_its_entry_is_bad_or_another_road(self):
        was = current(self.folder, 'roads').content[0]
        far, long = road('road-1'), road('road-2')
        far['geometry']['coordinates'] = [[139, 35.01], [139, 35.05]]
        long['geometry']['coordinates'] = [[139, 35], [139.03, 35.02], [139, 35.04]]
        for bad in (far, long, road('road-1', public_road=False), road('road-1', section='北'), road('road-1', short_name=5),
                    *(road('road-1', **{key: '峠' + char}) for key in ('short_name', 'section', 'restriction', 'source')
                      for char in '\0\n\x9b\u2028\u202e\ud800'),
                    road('road-1') | {'geometry': None}, road('road-1') | {'geometry': {'type': 'LineString', 'coordinates': [[139, 35], [0, 0]]}}):
            with self.subTest(bad=bad):
                self.web.roads = [road('road-0', short_name='新'), *(bad if name == bad['id'] else road(name)
                                                                    for name in ('road-1', 'road-2', 'road-3'))]
                self.asked = {}
                self.take()
                now = current(self.folder, 'roads').content[0]
                self.assertEqual(now[1:], was[1:])
                self.assertEqual(now[0]['name_ja'], '新')

    def test_so_many_points_that_the_start_would_take_long_are_refused(self):
        line = lambda count: {'type': 'LineString', 'coordinates': [[139, 35 + .04 * i / (count - 1)] for i in range(count)]}
        for count, taken in ((3000, True), (3001, False)):
            self.web.roads[1]['geometry'], self.asked = line(count), {}
            self.take()
            self.assertEqual(len(current(self.folder, 'roads').content[0][1]['points']), count if taken else 3000)
        self.web.roads = self.web.roads[:1] + [road(f'road-{i}') | {'geometry': line(3000)} for i in range(1, 14)]
        self.take()
        self.assertEqual(len(current(self.folder, 'roads').content[0]), 14)
        self.web.roads.append(road('road-14') | {'geometry': line(1000)})  # With the three of road-0 more than 40,000.
        self.assertIn('roads not taken', self.take())

    def test_a_road_that_is_gone_refuses_the_roads_and_others_come_only_when_marked(self):
        self.web.roads.append(road('elsewhere', in_app=False))
        self.web.roads.append(road('new'))
        self.take()
        self.assertEqual([row['id'] for row in current(self.folder, 'roads').content[0]][-2:], ['road-3', 'new'])
        del self.web.roads[1]
        self.assertIn('roads not taken', self.take())
        self.assertEqual(len(current(self.folder, 'roads').content[0]), 5)

    # ---- the card ----

    def test_a_card_that_is_full_or_fails_keeps_what_is_there(self):
        self.add()
        self.take()
        self.add()
        real = os.fsync
        for number in (errno.ENOSPC, errno.EIO, errno.EROFS):
            for at in range(5):  # Each file, the list of them, the folder.
                with self.subTest(number=number, at=at):
                    calls = []

                    def fsync(handle):
                        calls.append(handle)
                        if len(calls) > at:
                            raise OSError(number, 'x')
                        real(handle)

                    with patch.object(os, 'fsync', fsync), self.assertRaises(Refused) as caught:
                        self.take()
                    self.assertEqual(caught.exception.again, NEVER)
                    self.assertEqual((self.warned(), self.names()), (91, ['cameras-1']))

    def test_power_cut_at_any_step_leaves_a_whole_set(self):
        """The worker dies at each call that changes the card, and nothing after it is done."""
        self.add()
        self.take()
        self.add()
        real, seen = os.fsync, set()
        for at in range(12):
            calls = []

            def step(handle):
                calls.append(handle)
                if len(calls) > at:
                    raise KeyboardInterrupt
                real(handle)

            with patch.object(os, 'fsync', step), patch.object(dm_data.shutil, 'rmtree', lambda *args, **more: None):
                try:
                    self.take()
                except (KeyboardInterrupt, FileExistsError, Refused):
                    pass
            found = current(self.folder, 'cameras')
            seen.add(len(found.places))
            self.assertIn(len(found.places), (91, 92))
            dm_data.shutil.rmtree(self.folder / '.cameras', ignore_errors=True)
        self.assertEqual(seen, {91, 92})
        self.take()
        self.assertEqual(self.warned(), 92)

    def test_a_broken_set_gives_way_to_the_one_before_and_then_to_the_release_s(self):
        for _ in range(3):
            self.add()
            self.take()
        self.assertEqual((self.names(), self.warned()), (['cameras-2', 'cameras-3'], 93))
        whole = (self.folder / 'cameras-3/cameras-own.json').read_bytes()
        for broken in (b'', whole[:-1], whole.replace(b'35', b'36', 1), None):
            (self.folder / 'cameras-3/cameras-own.json').unlink()
            if broken is not None:
                (self.folder / 'cameras-3/cameras-own.json').write_bytes(broken)
            self.assertEqual(self.warned(), 92)
            (self.folder / 'cameras-3/cameras-own.json').touch()
        for text in ('', '[]', '{}', 'null'):
            (self.folder / 'cameras-2/set.json').write_text(text)
            self.assertEqual(self.warned(), 90)
        self.add()
        self.take()
        self.assertEqual(self.warned(), 94)

    def test_a_new_release_brings_its_own_unless_what_came_is_newer(self):
        self.add()
        self.take()
        self.web = Web()
        self.web.osm = self.web.osm[:40]  # So much less comes only by a release.
        self.release('2026-12-27')
        self.assertEqual(self.warned(), 91)
        self.release('2026-12-28')
        self.assertEqual((self.warned(), current(self.folder, 'cameras').path), (60, None))

    def test_no_work_for_the_card_begins_once_a_recording_does(self):
        """It starts while any one of the files is on its way to the card."""
        self.add()
        real = os.fsync
        for at in range(1, 6):  # Three lists, the list of them, their folder.
            with self.subTest(at=at):
                synced, self.stop, self.asked = [], Event(), {}

                def fsync(handle):
                    synced.append(handle)
                    if len(synced) == at:
                        self.stop.set()
                    real(handle)

                with patch.object(os, 'fsync', fsync), self.assertRaises(InterruptedError):
                    self.take()
                self.assertEqual((len(synced), self.names()), (at, []))

    def test_stopped_at_any_moment_it_leaves_the_set_in_use(self):
        """He drives off, or a recording starts: between two blocks and before each file."""
        self.add()
        for at in (*range(1, 30), *range(30, 3000, 17)):
            calls = []

            def is_set():
                calls.append(1)
                return len(calls) >= at

            self.stop = SimpleNamespace(is_set=is_set)
            try:
                self.take()
                break
            except InterruptedError:
                self.assertIn((self.warned(), self.names()), ((90, []), (91, ['cameras-1'])))
        self.assertGreater(at, 5)
        self.assertEqual(self.warned(), 91)


    # ---- what a set may change in one step ----

    def test_places_of_the_set_in_use_are_looked_for_one_by_one(self):
        """90 in use: 4 may be gone, turned or moved, 5 may not, and it does not help that as many new ones come."""
        def gone(entry, i):
            entry['geometry']['coordinates'], entry['id'] = [139 + i / 80, 40], f'other-{i}'

        def turned(entry, i):
            entry['properties']['directions'] = [{'degrees': 31}]

        def one_way_lost(entry, i):
            entry['properties']['directions'] = [{'degrees': 180}]

        def known(entry, i):  # It warned both ways.
            entry['properties']['directions'] = [{'degrees': 0}]

        def moved(entry, i):
            entry['geometry']['coordinates'][1] += 160 / 111195

        for change, before in ((gone, (0,)), (turned, (0,)), (one_way_lost, (0, 180)), (known, ()), (moved, (0,))):
            for count, taken in ((4, True), (5, False)):
                with self.subTest(change=change.__name__, count=count):
                    self.web, self.asked = Web(), {}
                    self.web.osm = [camera(f'n{i}', i, ways=before) for i in range(70)]
                    self.release('2026-12-01')
                    for i, entry in enumerate(self.web.osm[20:20 + count]):
                        change(entry, i)
                    self.assertEqual('of 90 places in use would not warn' in self.take(), not taken)
                    self.assertEqual(bool(self.names()), taken)
                    dm_data.shutil.rmtree(self.folder, ignore_errors=True)

    def test_what_only_adds_or_renames_is_taken(self):
        self.web.osm = [camera(f'n{i}', i, ways=() if i % 2 else (0,)) for i in range(70)]
        self.release('2026-12-01')
        for ways in ((0, 180), (330,), ()):  # A second one; within 30 degrees; none any more: it warns both ways.
            with self.subTest(ways=ways):
                self.web.osm, self.asked = [camera(f'n{i}', i, ways=() if i % 2 else ways) for i in range(70)], {}
                self.assertNotIn('not taken', self.take())
                dm_data.shutil.rmtree(self.folder)
        self.web.osm = [camera(f'n{i}' if i < 10 else f'new-{i}', i, ways=() if i % 2 else (0,)) for i in range(70)]
        self.assertNotIn('not taken', self.take())

    def test_small_steps_do_not_lead_far_from_the_release_s_own(self):
        """Each turns 4 of the 90 round: 13 are the most by which a set may differ."""
        left, logs = [], []
        for step in range(6):
            for entry in self.web.own[4 * step:4 * step + 4]:
                entry['properties']['directions'] = [{'degrees': 180}]
            logs.append(self.take())
            left.append(sum(row[2] == (180,) for _, row in current(self.folder, 'cameras').content[1]))
        self.assertEqual(left, [4, 8, 12, 12, 12, 12])
        self.assertIn('of 90 places of this release would not warn', logs[3])

    def test_a_wrong_removal_can_be_taken_back(self):
        right = list(self.web.removed)
        for wrong in ((4,), (2, 4)):  # In one step, and in two.
            for last in wrong:
                self.web.removed = right + [{'id': f'n{i}'} for i in range(20, 20 + last)]
                self.take()
                self.assertEqual(self.warned(), 90 - last)
            self.web.removed = list(right)
            self.assertNotIn('not taken', self.take())
            self.assertEqual(self.warned(), 90)

    def test_a_list_that_grows_at_once_is_refused(self):
        self.add(5)
        self.assertIn('95 places would warn, 90 do', self.take())
        self.web.own.pop()
        self.take()
        self.assertEqual(self.warned(), 94)

    def test_with_a_list_of_the_release_broken_the_whole_ones_are_taken(self):
        (dm_data.HERE / 'cameras.json').write_bytes(b'{')
        self.assertEqual(self.warned(), 30)
        self.take()
        self.assertEqual(self.warned(), 90)

    def test_so_many_places_that_the_start_would_take_long_are_refused(self):
        for own, removed in ((500, 500), (501, 0), (0, 501)):
            whole = {'features': [camera(f'x{i}', i / 100) for i in range(own)], 'removed': [{'id': f'x{i}'} for i in range(removed)]}
            for name, count in (('cameras-osm', own), ('cameras-own', own), ('cameras-removed', removed)):
                with self.subTest(name=name, count=count):
                    if count <= 500:
                        self.assertEqual(len(dm_data.read(name, json.dumps(whole))), count)
                    else:
                        with self.assertRaises(ValueError):
                            dm_data.read(name, json.dumps(whole))
        for entries in (self.web.osm, self.web.own):
            entries += [camera(f'more-{i}', i / 100) for i in range(6000)]
        self.web.removed += [{'id': f'more-{i}'} for i in range(6000)]
        self.assertIn('cameras not taken', self.take())
        self.assertEqual(self.names(), [])

    def test_the_comparing_ends_when_a_recording_begins(self):
        lists = ([(f'n{i}', (35 + i, 139, (0,), None)) for i in range(300)], [(f'o{i}', (35 + i, 140, (0,), None)) for i in range(300)], set())
        found = SimpleNamespace(content=lists, unread=())
        for after in (0, 1, 299, 301, 899, 901, 1199):  # Of the joining, then of the comparing.
            with self.subTest(after=after):
                calls, late = [], []

                def is_set():
                    calls.append(1)
                    return len(calls) > after

                real = dm_cameras._angle
                with patch.object(dm_cameras, '_angle', lambda *ways: late.append(1) if len(calls) > after else real(*ways)), \
                        self.assertRaises(InterruptedError):
                    dm_data.judge('cameras', lists, found, found, SimpleNamespace(is_set=is_set))
                self.assertEqual(late, [])

    # ---- the start ----

    def stored(self, **changes):
        """A set received, changed on the card by somebody who knows how, or by an older app."""
        self.add()
        self.take()
        path = self.folder / self.names()[-1]
        about = json.loads((path / 'set.json').read_text())
        for name, raw in changes.pop('files', {}).items():
            (path / dm_data.FILES[name]).write_bytes(raw)
            about['files'][name]['sha256'] = hashlib.sha256(raw).hexdigest()
        (path / 'set.json').write_text(json.dumps(about | changes))

    def test_whatever_is_wrong_with_a_stored_set_the_start_goes_on_with_the_one_before(self):
        deep, many = b'[' * 200_000, json.dumps({'features': [camera(f'x{i}', i / 100) for i in range(501)]}).encode()
        for raw in (b'{"features": ' + deep, deep, many, b'', b'null', b'{"features": null}', b'\xff'):
            with self.subTest(raw=raw[:20]):
                self.stored(files={'cameras-own': raw})
                self.assertEqual(self.warned(), 90)
                self.assertIn(' is not used', str(self.log.call_args))
                dm_data.shutil.rmtree(self.folder)
                self.web, self.asked = Web(), {}
        self.add()
        self.take()
        self.stored()
        self.assertEqual(self.warned(), 92)
        real = dm_data.read
        for error in (RecursionError, MemoryError, AttributeError, RuntimeError, AssertionError, OverflowError, TypeError):
            broken = [error()]
            with self.subTest(error=error.__name__), patch.object(dm_data, 'read', lambda name, raw: (
                    real(name, raw) if b'new-31' not in raw else (_ for _ in ()).throw(broken[0]))):
                self.assertEqual(self.warned(), 91)

    def test_a_road_with_a_broken_name_from_an_older_app_is_not_used(self):
        self.web.roads[0]['properties']['short_name'] = '新'
        self.take()
        path = self.folder / 'roads-1'
        raw = json.dumps(json.loads((path / 'passes.json').read_text()) | {}).replace('road-0', 'road\\u0000-0', 1).encode()
        about = json.loads((path / 'set.json').read_text())
        about['files']['roads-jp']['sha256'] = hashlib.sha256(raw).hexdigest()
        (path / 'passes.json').write_bytes(raw)
        (path / 'set.json').write_text(json.dumps(about))
        self.assertIsNone(current(self.folder, 'roads').path)

    def test_a_day_that_is_none_wins_over_no_release(self):
        for day, used in (('9999-99-99', False), ('2026-02-30', False), ('', False), (5, False), (str(date.today()), True),
                          (str(date.today() + timedelta(400)), True)):  # The clock may be behind: only a real day is asked for.
            with self.subTest(day=day):
                self.stored(updated=day, release='another')
                self.assertEqual(self.warned() == 91, used)
                dm_data.shutil.rmtree(self.folder)
                self.web, self.asked = Web(), {}


class Mistakes(unittest.TestCase):
    """The mistakes of the review, with the lists of this release: after each, places in use would not warn any more."""

    def setUp(self):
        self.now = dm_data.released('cameras')
        self.lists = {name: json.loads(raw) for name, raw in self.now.files.items()}

    def judged(self):
        content = tuple(dm_data.read(name, json.dumps(whole)) for name, whole in self.lists.items())
        dm_data.judge('cameras', content, self.now, self.now, Event())

    def entries(self):
        return self.lists['cameras-osm']['features'] + self.lists['cameras-own']['features']

    def refused(self):
        with self.assertRaisesRegex(Refused, f'of {len(self.now.places)} places in use would not warn'):
            self.judged()

    def test_the_lists_themselves_pass(self):
        self.judged()

    def test_every_heading_turned_round(self):
        for entry in self.entries():
            for way in entry['properties']['directions']:
                way['degrees'] = (way['degrees'] + 180) % 360
        self.refused()

    def test_every_place_moved_by_990_metres(self):
        for entry in self.entries():
            entry['geometry']['coordinates'][1] += 990 / 111195
        self.refused()

    def test_55_places_gone_and_45_new_ones_in_the_same_fetch(self):
        gone = {name for name, place in self.now.content[0] if name not in self.now.content[2] and place[3] is None}
        gone = set(sorted(gone)[:55])
        listed = self.lists['cameras-osm']['features']
        listed[:] = [entry for entry in listed if entry['id'] not in gone]
        self.lists['cameras-own']['features'] += [camera(f'new-{i}', i) for i in range(45)]
        self.refused()

    def test_all_places_moved_by_half_a_degree_with_new_ids(self):
        for entry in self.entries():
            entry['geometry']['coordinates'][1] += .5
        for entry in self.entries() + self.lists['cameras-removed']['removed']:
            entry['id'] = f'x{entry["id"]}'
        self.refused()

    def test_places_without_a_heading_that_all_get_one(self):
        for entry in self.entries():
            entry['properties']['directions'] = entry['properties']['directions'] or [{'degrees': 0}]
        self.refused()

    def test_what_one_step_lets_in_one_step_takes_out(self):
        had = len(self.now.places)
        most = int(had * dm_data.GROWN)
        self.lists['cameras-own']['features'] += [camera(f'new-{i}', i, heading=None) for i in range(most + 1)]
        with self.assertRaisesRegex(Refused, f'{had + most + 1} places would warn, {had} do'):
            self.judged()
        del self.lists['cameras-own']['features'][-1:]
        self.judged()
        ours, self.now = self.now, replace(self.now, content=tuple(
            dm_data.read(name, json.dumps(whole)) for name, whole in self.lists.items()))
        del self.lists['cameras-own']['features'][-most:]
        dm_data.judge('cameras', ours.content, self.now, ours, Event())

    def test_eight_wrong_removals_are_taken_back(self):
        wrong = [name for name, _ in self.now.content[0] if name not in self.now.content[2]][:8]
        self.now = replace(self.now, content=(*self.now.content[:2], self.now.content[2] | set(wrong)))
        self.judged()


class ReleaseTest(unittest.TestCase):
    """The copies in this repository."""

    def test_they_are_what_the_master_sent_and_all_of_it_can_be_used(self):
        found = dm_data.released('cameras')
        self.assertEqual(found.unread, ())
        self.assertEqual({name: hashlib.sha256(raw).hexdigest() for name, raw in found.files.items()}, found.versions)
        self.assertRegex(found.updated, r'^\d{4}-\d\d-\d\d$')
        entries = [json.loads(found.files[name])['features'] for name in dm_data.CAMERAS[:2]]
        self.assertEqual(len(found.content[0]), len(entries[0]))
        self.assertEqual(len(found.content[1]), sum(not entry['properties']['in_tunnel'] for entry in entries[1]))
        self.assertLessEqual(found.content[2], {name for name, _ in found.content[0]})
        self.assertEqual(len(found.places), 375)  # Also in the README and on the site.

    def test_the_roads(self):
        found = dm_data.released('roads')
        self.assertEqual((found.unread, len(found.content[0])), ((), 36))


if __name__ == '__main__':
    unittest.main()
