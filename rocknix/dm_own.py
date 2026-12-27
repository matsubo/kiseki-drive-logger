# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""自分のコース: the circuits its owner saved on the Web and lets this handheld have, for the lap timer without a network.

The Web gives the whole list as it is now (kiseki.own-courses/1), or says that it is still the one held here. The auto-send
worker asks (dm_web_auto), only parked and while nothing is recorded, and keeps the answer in one owner-only file on TF1: the
lines are made from his drives, so they are as private as those. They go when he erases the link, when the Web ends it or
marks the handheld as lost, and when he takes his word back on the Web. The UI takes a new list over (DriveModeUI._take_courses).

A course that comes near a public road that is known here is not used, whatever the Web says.
"""
import json
from threading import Lock
from uuid import UUID

from dm_model import Course
from dm_web_api import COURSES_LARGEST, COURSES_SCHEMA
from dm_web_credential import read_private, sync_folder, write_private


NAME = 'web.courses'
_MOST = 50
_MIN_M, _MAX_M = 200, 10000


def _require(ok):
    if not ok:
        raise ValueError('Invalid own course')


def place(course_id):
    """What stays the same of an own course's ID when its timing line is moved."""
    return course_id.rpartition('-')[0] if course_id.startswith('own-') else course_id


def _course(row, forbids):
    """The course of one row, or None where it may not be timed here. Unknown keys are the Web's to add."""
    _require(isinstance(row, dict))
    name, revision, points, length = (row.get(key) for key in ('name', 'revision', 'points_e7', 'length_m'))
    _require(isinstance(name, str) and len(name) <= 200)
    name = ''.join(c for c in name if c.isprintable()).strip() or '自分のコース'
    _require(type(revision) is int and 1 <= revision < 2**31 and row.get('direction') in ('cw', 'ccw', ''))
    _require(isinstance(points, list) and 8 <= len(points) <= 2000)
    for point in points:
        _require(isinstance(point, list) and len(point) == 2 and all(type(x) is int for x in point)
                 and abs(point[0]) <= 850000000 and -1800000000 <= point[1] < 1800000000)
    course = Course({'id': f'own-{UUID(row["id"]).hex}-{revision}', 'name': name, 'kind': 'circuit', 'own': True,
                     'direction': row['direction'], 'points': [(lat / 1e7, lon / 1e7) for lat, lon in points]})
    _require(all(a < b for a, b in zip(course.cum, course.cum[1:])) and _MIN_M <= course.length_m <= _MAX_M)
    # Measured on the same grid there: else the same lap would not be the same time.
    _require(type(length) in (int, float) and abs(course.length_m - length) <= 1)
    course.sectors_m, course.sectors_estimated = [course.length_m * share for share in (.3333, .6667)], True  # As the Web's.
    return None if forbids(points) else course


class OwnCourses:
    """`courses` is another tuple whenever the list changed. `forbids(points)`: whether a line meets a public road."""

    def __init__(self, folder, forbids):
        self.path, self._forbids = folder / NAME, forbids
        self._lock = Lock()  # The worker takes a list while the panel's worker may erase the link.
        self.state, self.courses = '', ()
        self.left_out = 0  # Those that may not be timed here.
        self.erased = False  # He erased them here: they go from the screen at once, also while driving.
        raw = read_private(self.path, COURSES_LARGEST)
        try:
            held = json.loads(raw) if raw is not None else None
            if held is not None:
                self._hold(held['state'], held['courses'])
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass  # Asked for anew: the state is none that the Web knows.

    def _hold(self, state, rows):
        _require(isinstance(state, str) and 0 < len(state) <= 64 and isinstance(rows, list) and len(rows) <= _MOST)
        found = [_course(row, self._forbids) for row in rows]
        courses = tuple(course for course in found if course is not None)
        _require(len({course.id for course in found if course is not None}) == len(courses))
        self.state, self.courses, self.left_out = state, courses, len(found) - len(courses)

    def take(self, answer, linked):
        """The Web's answer. linked(): whether the link it was given to still stands. ValueError: not as this app knows it;
        OSError: not kept. The list held here stays then."""
        _require(answer.get('schema') == COURSES_SCHEMA and type(answer.get('allowed')) is bool)
        if not answer['allowed']:
            return self.forget()
        if 'courses' not in answer:
            return _require(answer.get('state') == self.state)
        with self._lock:
            if not linked():
                return
            before = self.state, self.courses, self.left_out
            self._hold(answer.get('state'), answer['courses'])
            try:
                write_private(self.path, json.dumps({'state': self.state, 'courses': answer['courses']},
                                                    separators=(',', ':')).encode())
            except BaseException:
                self.state, self.courses, self.left_out = before
                raise
            self.erased = False
        print(f'Web courses: {len(self.courses)} held, {self.left_out} left out', flush=True)

    def forget(self, erased=False):
        """The link or his word is gone. OSError: the file is still there."""
        with self._lock:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            else:
                sync_folder(self.path.parent)
            self.state = ''
            if self.courses or self.left_out:
                self.courses, self.left_out, self.erased = (), 0, erased
