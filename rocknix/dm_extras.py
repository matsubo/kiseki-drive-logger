# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Everything the car gives over OBD beside the gauges: what to ask next, and when to give way.

The gauges come first. While they are read together (dm_obd, CAN), the extras add not one request to theirs: they ride
in the places a request has left, with the fast set (RIDE) and with a slow gauge (SHARE). What cannot ride, and all of
it where the car answers one PID a request, is asked alone, for a small share of the time (ALONE).

Each way gives way by steps when its requests come late or fail: fewer PIDs a request, then none. After a pause, longer
each time in a row, it takes one step back. A PID that spoils a request is asked alone before it rides again.
"""
from collections import deque
from math import inf
from statistics import median

import dm_pids


# (PIDs beside the gauges, bytes of the whole reply, in every how manyth request) of each step. On CAN a request holds six
# PIDs (ISO 15765-4), and a reply comes in frames of 6, then 7 bytes: 20 bytes are three frames, 34 five. The last step of
# the ride costs little even where a longer reply is a late one: it is for FIRST alone.
RIDE_STEPS = ((2, 20, 1), (1, 13, 1), (2, 20, 4))
SHARE_STEPS = ((5, 34, 1), (3, 20, 1), (1, 13, 1))
# What comes first where there is no room for all, of each the one the car has: the pedal, what the fuel is worked out
# from, load and timing. Where none ride, the first two: each again after _FIRST_S, with every second request, or where the
# gauges are read one by one all but every _OTHERS-th, for the others in turn.
FIRST = (0x49, 0x4A, 0x5A), (0x5E, 0x10, 0x66, 0x43), (0x04,), (0x0E,)
_FIRST_S, _OTHERS = 1, 6
# Of the time, for requests of their own: while the gauges share a request, and read one by one, where most of it comes
# from gauges that change slowly (dm_obd). A request each 1/15 s takes its turn from the fast set, which has 12 of 15.
ALONE_STEPS, SINGLE_STEPS = (.025, .012), (.16, .06)
# What counts is what the gauges lose, not how long a reply takes: an adapter's replies vary by themselves. A way gives way
# once its requests have kept the gauges waiting for longer than this share of the time, and _BURST_S beyond it, against
# those without extras, of which every _CONTROL-th request is one: shorter replies make up for longer ones.
_WAIT, _BURST_S, _CONTROL = .03, 1, 8
# Or after more than _BAD failed requests of the last _LAST; or once slow or failed ones, _MANY at least, are _TIMES as
# frequent as among the gauges' own. Slow: over twice the usual, and over _SLOW_S.
_LAST, _BAD, _SLOW_S, _MANY, _TIMES = 20, 2, .1, 6, 2.5
_TRIAL = 10       # Requests that show what a step costs:
_AS_FAST = 1.15   # it may take this much longer than without extras, where the pace has no room for it.
# Before a step back up (s), twice as long after each that did not last CALM_S.
PAUSE_S, MAX_PAUSE_S, CALM_S = 60, 900, 120
_MISSES = 3       # Requests of its own without an answer after which a PID that never gave one is asked no more.
_REPORT_S = 1800  # Between two lines in app.log on what is read; the first a minute after connecting.
_SERVICE_S = 3    # The longest wait for an answer to one of dm_pids.SERVICES.
# A request without an answer ends the connection. If it held extras, only the gauges are read for a while (s): twice as
# long each time while such requests are _HARM times as often without an answer as the gauges' alone, and after _ENOUGH of
# them for good. Otherwise it is the link's own doing, as it would be without the extras.
_REST_S, _MOST_REST_S, _HARM, _ENOUGH = 120, 1800, 4, 6
# The same after _SHORT connections in a row that ended within SHORT_S, for _SHORT_REST_S and longer each time, but never
# for good: a link that comes and goes looks the same. And after an error nobody expected, for good after _ERRORS.
_SHORT, SHORT_S, _SHORT_REST_S, _ERRORS = 3, 30, 600, 5


_PRESSING = dm_pids.PRESSING.union(*FIRST)


def _weight(pid):
    """How much a second's delay counts: between alike for all and in proportion to the pace."""
    return (4 if pid in _PRESSING else 1) / (dm_pids.every(pid) or .25) ** .5


class ExtrasTimeout(TimeoutError):
    """The adapter gave no prompt after a request that held extras."""


class Past:
    """What this run of the app has come to with the extras, over all its connections: whether they are asked now."""

    def __init__(self):
        self.hung = set()     # Requests of the extras alone that hung the adapter at the first try: never asked again.
        self.answered = set()  # Those that have been answered: late once, the radio is to blame.
        self.ways = {}        # {way: what Way.resume() goes on with}
        self.best = {}        # {way: the highest step that has worked}
        self.reduced = False  # On this connection fewer are read than has worked before.
        self.over = None      # Why they are asked no more until the app restarts.
        self._until, self._why, self._rest = -inf, '', _REST_S
        self._requests, self._timeouts = [0, 0], [0, 0]  # Of the gauges alone, and with extras.
        self._hangs = self._errors = self._short = self._rounds = 0
        self._started = None  # When the extras began on this connection.
        self.apart = False    # Trying again to read the gauges together has cost a connection.

    def why(self, now):
        """Why only the gauges are to be read now, or None."""
        return self.over or (self._why if now < self._until else None)

    def rest_s(self, now):
        """How long they still pause (s)."""
        return max(0, self._until - now)

    def _pause(self, now, seconds, why):
        self._until, self._why = now + seconds, why
        print(f'OBD extras: paused for {seconds // 60} min, gauges only: {why}', flush=True)

    def _end(self, why):
        self.over = why
        print(f'OBD extras: off until the app restarts, gauges only: {why}', flush=True)

    def begin(self):
        """A connection has found the car."""
        self._started, self.reduced = None, False

    def start(self, now):
        """The extras begin, on a connection that is new or had the gauges alone."""
        self._started = now

    def asked(self, extras):
        self._requests[extras] += 1

    def timed_out(self, now, extras, command=None, trying=False):
        """A request got no answer. `extras`: it held some; `command`: them alone; `trying`: the first of its way."""
        self._timeouts[extras] += 1
        if not extras:
            return
        if command is not None and command not in self.answered:
            # Of the services one is enough: an adapter that hangs on one may on each.
            self.hung |= {command} | (dm_pids.SERVICES.keys() if command in dm_pids.SERVICES else set())
        if trying:  # Not in the gauges' requests for a quarter of an hour, and the second time not in this run.
            self._hangs += 1
            for name, steps in (('ride', RIDE_STEPS), ('share', SHARE_STEPS)):
                self.ways[name] = len(steps), now + MAX_PAUSE_S if self._hangs < 2 else inf, MAX_PAUSE_S, 0, False
        (others, requests), (few, late) = self._requests, self._timeouts
        harm = late * others > _HARM * (few + 1) * requests
        self._rest = min(2 * self._rest, _MOST_REST_S) if harm else _REST_S
        if harm and late >= _ENOUGH:
            self._end('requests with them end the connection')
        else:
            self._pause(now, self._rest, 'a request got no answer')

    def worked(self, name, step):
        self._hangs = 0
        self.best[name] = min(step, self.best.get(name, step))

    def dropped(self, now, timed_out):
        """The connection ended. `timed_out`: on a request with extras, which timed_out() has seen to."""
        started, self._started = self._started, None
        if started is None or timed_out:
            return
        self._short = self._short + 1 if now - started < SHORT_S else 0
        if self._short >= _SHORT:
            self._short, self._rounds = 0, self._rounds + 1
            self._pause(now, min(_SHORT_REST_S * self._rounds, _MOST_REST_S), f'{_SHORT} connections ended at once')

    def error(self, now, name):
        """An error nobody expected: a pause, twice as long each time."""
        self._errors += 1
        if self._errors >= _ERRORS:
            self._end(f'unexpected {name}')
        else:
            self._pause(now, _REST_S * 2 ** (self._errors - 1), f'unexpected {name}')


class Way:
    """One way of asking, the step it is at, and what its requests cost."""

    def __init__(self, name, steps):
        self.name, self.steps, self.step = name, steps, 0
        self._few = next((i for i, step in enumerate(steps) if isinstance(step, tuple) and step[2] > 1), None)
        self.proved = False   # It has worked in this run of the app.
        self.crowded = False  # The first step fails: a request holds one PID less.
        self._past = {}
        self._pause, self._since, self._back_at, self._up = PAUSE_S, 0.0, inf, 0
        self._try()

    def _try(self):
        self._usual, self._spent, self._failed = None, [], 0
        self._last, self._wait, self._at = deque(maxlen=_LAST), 0.0, None
        self._with, self._without = [0, 0], [0, 1]  # Requests, and the slow or failed ones of them (one more to be sure).

    def resume(self, past, now):
        """Go on where the last connection had come to, until the step above was to be tried again."""
        self._past, self.proved = past.ways, self.name in past.best
        step, back_at, self._pause, up, self.crowded = past.ways.get(self.name, (0, now, PAUSE_S, 0, False))
        self._since = now
        if now < back_at:
            self.step, self._back_at, self._up = step, back_at, up

    def close(self):
        """Not on this connection."""
        self.step, self._back_at = len(self.steps), inf

    def size(self, now):
        """What the step in use allows, or None while the way is closed."""
        if self.step and now >= self._back_at:
            self.step, self._since, self._back_at = self._up, now, inf
            self._try()
        return self.steps[self.step] if self.step < len(self.steps) else None

    @property
    def few(self):
        """At the step for FIRST alone."""
        return self.step == self._few

    @property
    def trying(self):
        return self._usual is None

    def _bad(self, spent, failed):
        return failed or spent > max(2 * self._usual, _SLOW_S)

    def control(self, spent, failed):
        """After a request of the gauges without extras."""
        if self._usual is not None:
            self._without[0] += 1
            self._without[1] += self._bad(spent, failed)

    def judge(self, now, spent, failed, base):
        """After a request of `spent` seconds; `base`: how long one without extras takes, or None where the share of the time
        is the limit. Why the way goes down, or None."""
        why, lost = self._judge(now, spent, failed, base)
        if why:
            if now - self._since > CALM_S:
                self._pause = PAUSE_S
            if not self.step:
                self.crowded = not lost
            # Too long for each request: a few still cost little. Failed: with fewer PIDs.
            self._up = 0 if self.few else self.step
            self.step = self._few if lost and self._few is not None and not self.few else self.step + 1
            self._since, self._back_at = now, now + self._pause
            self._pause = min(2 * self._pause, MAX_PAUSE_S)
            self._past[self.name] = self.step, self._back_at, self._pause, self._up, self.crowded
            self._try()
        return why

    def _judge(self, now, spent, failed, base):
        """(why it is given up, or None; whether for the time it costs)"""
        if self._at is not None:
            self._wait = max(0, self._wait - (now - self._at) * _WAIT)
        self._at = now
        if self._usual is None and (base is None or self.few):
            self._usual = base or spent  # No trial: it costs little whatever it takes.
        if self._usual is None:
            if failed:
                self._failed += 1
                return ('not answered in full' if self._failed > 1 else None), False
            self._spent.append(spent)
            if len(self._spent) == _TRIAL:
                usual = median(self._spent)
                if usual > _AS_FAST * base:
                    return f'{usual * 1000:.0f} ms a request', True
                self._usual, self.proved = usual, True
                if self.step:
                    self._back_at, self._up = now + self._pause, self.step - 1  # On to the next step up.
                else:
                    self.crowded = False
        self._last.append(failed)
        if sum(self._last) > _BAD:
            return 'failed requests', False
        if base is None:
            return None, False
        if not failed:
            self._wait = max(0, self._wait + spent - base)
        if self._wait > _BURST_S:
            return 'the gauges wait', True
        if self._usual is None:
            return None, False
        bad = self._bad(spent, failed)
        requests, many = self._with = [self._with[0] + 1, self._with[1] + bad]
        others, few = self._without
        if bad and many >= _MANY and many * others > _TIMES * few * requests:
            return 'more slow or failed requests than without', True
        if requests > 4000:  # What was long ago counts for less.
            self._with, self._without = [requests // 2, many // 2], [others // 2, few // 2 + 1]
        return None, False


class Extras:
    """`pids`: those the car's bitmaps list, without the gauges' own; no other is ever asked. note(values, raw) gets
    what was read (dm_pids). `fast`, `slow`: bytes of the fast set's reply, and of a slow gauge's; 0 where the gauges are
    read one by one. `usual`: seconds a request of each takes without extras. `past`: what the connections before had come to."""

    def __init__(self, pids, note, now, fast=0, slow=0, usual=(0, 0), slot=0, past=None):
        self._past = past or Past()
        self._skip = self._past.hung
        self.pids = frozenset(pid for pid in pids if f'01{pid:02X}' not in self._skip)
        self._note, self._slot = note, slot
        self.ride, self.share = Way('ride', RIDE_STEPS), Way('share', SHARE_STEPS)
        self.alone = Way('alone', ALONE_STEPS if fast else SINGLE_STEPS)
        self._held = {self.ride: fast, self.share: slow}
        self._plain = {way: deque([seconds], maxlen=60) for way, seconds in zip((self.ride, self.share), usual)}
        for way in (self.ride, self.share, self.alone):
            way.resume(self._past, now)
            if not self._held.get(way, 1):
                way.close()
        self._rest = set()  # Ways that failed just now: their next request goes without extras.
        self._turns = {self.ride: 0, self.share: 0}  # Requests, for _CONTROL.
        self._reader = dm_pids.Reader(self.pids)
        self._length = {pid: dm_pids.LENGTHS[pid][0] for pid in self.pids if pid in dm_pids.LENGTHS}
        self._first = [next(pid for pid in some if pid in self._length) for some in FIRST if self._length.keys() & set(some)]
        self._read_at, self._turn = {}, 0  # {PID: when it was read last}; requests of their own.
        self._sure = set()  # PIDs answered as expected.
        self._spoilt = {}   # How many shared requests in a row a PID was missing from the reply.
        self._misses = {}
        self._own = {}      # {PID: until when it is asked alone}.
        self._away = {}     # {PID: how long that was the last time}, for those missing from shared replies.
        self._doubt = deque(sorted(self.pids - self._length.keys()))  # To be asked alone next.
        # {PID: when it is due}. Before all others what was never read, and first of it what scales others.
        self._due = dict.fromkeys(sorted(self._length, key=lambda pid: (pid not in self._reader.waiting, pid)), -inf)
        self._services = deque(command for command in ('03', '07', '0A', dm_pids.INFO) if command not in self._skip)
        self._asked_twice = set()
        self._alone_at = now
        self.requests = self.gauges = 0  # Counted by dm_obd: requests in all, and replies with every fast gauge.
        self._values, self._lost = 0, 0.0
        self._report_at, self._reported = now + 60, now

    @property
    def way(self):
        """How they are read now, for people."""
        steps = [f'{way.name} {way.step + 1}/{len(way.steps)}' for way in (self.ride, self.share, self.alone)
                 if way.step < len(way.steps)]
        return ', '.join(steps) or 'off'

    # What to ask.

    def riders(self, way, now):
        """The PIDs to put in the gauges' next request, the longest overdue first, and {PID: bytes of its data}; or None."""
        size = way.size(now)
        self._turns[way] += 1
        if size is None or way in self._rest or not self._turns[way] % _CONTROL:
            self._rest.discard(way)
            return None
        seats, room, every = size
        if (self._turns[way] + 1) % every:
            return None
        room -= self._held[way]
        if every > 1:
            seats -= way.crowded
        chosen = []
        for pid in self._longest_ago(self._first, now) if every > 1 else self._overdue(now):
            if pid not in self._own and self._length[pid] < room:  # Without a name and an answer it has no length yet.
                chosen.append(pid)
                room -= self._length[pid] + 1
                if len(chosen) == seats:
                    break
        return (tuple(chosen), {pid: self._length[pid] for pid in chosen}) if chosen else None

    def _overdue(self, now):
        """The PIDs due, first those that are late by most for their pace: where there is room for a part of them, each is
        read less often, what changes fast still more often than the rest."""
        return sorted((pid for pid, due in self._due.items() if due <= now),
                      key=lambda pid: (self._due[pid] - now) * _weight(pid))

    def _longest_ago(self, pids, now, least=0):
        """Those of `pids` that are still to be read, and were not within `least` seconds, the longest ago first."""
        return sorted((pid for pid in pids if pid in self._due and now - self._read_at.get(pid, -inf) >= least),
                      key=lambda pid: self._read_at.get(pid, -inf))

    def request(self, now, standing=True):
        """The next request of their own: a PID, while the car is `standing` one of dm_pids.SERVICES, or None."""
        if now < self._alone_at or self.alone.size(now) is None:
            return None
        if self._services and standing:
            return self._services.popleft()
        if self._doubt:
            return self._doubt.popleft()
        ride = self.ride.size(now) is not None
        if ride and not self.ride.few or self.share.size(now) is not None:
            return next((pid for pid in self._overdue(now) if pid in self._own), None)
        first = [] if ride else self._longest_ago(self._first[:2], now, _FIRST_S)
        # In turn, so that each comes round, however many there are.
        others = self._longest_ago((pid for pid, due in self._due.items() if due <= now and pid not in self._first[:2 + 2 * ride]), now)
        pid = next(iter(first + others if (self._turn + 1) % (2 if self._slot else _OTHERS) else others + first), None)
        self._turn += pid is not None
        return pid

    def count(self, pid):
        """' 1', which saves the adapter's wait for more, where the answer is known to fit one frame."""
        return ' 1' if self._length.get(pid, 6) < 6 else ''

    @staticmethod
    def wait_for(command):
        """How long to wait for the answer to a request of their own (s)."""
        return _SERVICE_S if command in dm_pids.SERVICES else 1

    # What came of it.

    def plain(self, way, spent, whole):
        """A request of the gauges without extras took `spent` seconds."""
        self._plain[way].append(spent)
        way.control(spent, not whole)

    def shared(self, way, riders, found, spent, now, whole):
        """The reply to a request with `riders` beside the gauges: {PID: data}. `whole`: it held every gauge. How much longer
        it took than without them (s)."""
        plain = median(self._plain[way])
        base = max(self._slot, plain)
        self._lost += max(0, spent - base)
        missing = [pid for pid in riders if pid not in found]
        new = [pid for pid in missing if pid not in self._sure]
        for pid in riders:
            if pid in found:
                self._sure.add(pid)
                self._spoilt.pop(pid, None)
                self._again(pid, now)
        # What never answered as expected is the first to blame; a way that is new may be to blame as well.
        step = way.step
        why = None if new and not whole and not way.trying else way.judge(now, spent, not whole, base)
        if not whole:
            self._rest.add(way)
        for pid in missing:
            if why and not whole:
                continue  # The way was to blame: due as before.
            self._spoilt[pid] = self._spoilt.get(pid, 0) + 1
            if pid in new:
                del self._due[pid]
                self._doubt.append(pid)
            elif self._spoilt[pid] < _MISSES:
                self._due[pid] = now + dm_pids.every(pid)
            else:
                # It answers, if not in company: alone for a while, twice as long the next time.
                self._away[pid] = min(2 * self._away.get(pid, PAUSE_S), 4 * MAX_PAUSE_S)
                self._own[pid] = now + self._away[pid]
        self._got(found)
        if whole and not why and not way.trying:
            self._past.worked(way.name, step)
        self._say(way, why, now)
        return max(0, spent - plain)

    def answered(self, asked, messages, spent, now):
        """The reply to a request of their own: the ECUs' messages."""
        cost = max(spent, self._slot)
        self._read_at[asked] = now  # Answered or not: its turn is over.
        share = self.alone.size(now) or self.alone.steps[-1]
        self._alone_at = now + cost / share
        self._lost += cost
        if asked in dm_pids.SERVICES:
            self._service(asked, messages)
            return
        lengths = dm_pids.LENGTHS.get(asked, ())
        answers = [m[2:] for m in messages if m[:2] == bytes((0x41, asked)) and len(m) > 2]
        data = next((data for data in answers if len(data) in lengths), answers[0] if answers else None)
        why = None
        if asked in self._sure:
            why = self.alone.judge(now, spent, data is None, None)
        if data is None:
            self._misses[asked] = self._misses.get(asked, 0) + 1
            if self._misses[asked] >= _MISSES and asked in self._sure:
                self._due[asked] = now + dm_pids.RARE  # It did answer: once in a while.
            elif self._misses[asked] >= _MISSES:
                self._reader.settle(asked)
                self._due.pop(asked, None)  # Asked no more on this connection.
            else:
                self._due[asked] = now
                self._own.setdefault(asked, now)
        else:
            self._misses.pop(asked, None)
            usable = len(data) in lengths or not lengths
            if usable:
                self._length[asked] = len(data)
                self._sure.add(asked)
            if not usable or len(data) + self._held[self.share] >= SHARE_STEPS[0][1]:
                self._own[asked] = inf  # Not as long as it should be, or too long to share a request.
            elif self._own.get(asked, 0) <= now:
                self._own.pop(asked, None)
                if asked in self._away:
                    self._spoilt[asked] = _MISSES - 1  # Missing once more, it is alone again.
            self._again(asked, now, dm_pids.LEVEL if asked in self._own else 0)
            self._got({asked: data})
        self._say(self.alone, why, now)

    def _again(self, pid, now, least=0):
        self._read_at[pid] = now
        every = dm_pids.every(pid)
        if every:
            self._due[pid] = now + max(every, least)
        else:
            self._due.pop(pid, None)  # Read for this connection.

    def _service(self, command, messages):
        text, raw = dm_pids.service(command, messages)
        if text is None:
            if command not in self._asked_twice:
                self._asked_twice.add(command)
                self._services.append(command)
            return
        self._past.answered.add(command)
        if command == dm_pids.INFO:
            self._services.extend(command for command in text.split() if command not in self._skip)
        else:
            self._note({dm_pids.SERVICES[command]: text}, raw)

    def _got(self, found):
        values, raw = {}, []
        for pid, data in found.items():
            values.update(self._reader.read(pid, data))
            raw.append(dm_pids.token(f'01{pid:02X}', data))
            self._past.answered.add(f'01{pid:02X}')
        if raw:
            self._values += len(values)
            self._note(values, ' '.join(raw))

    def _say(self, way, why, now):
        if why:
            print(f'OBD extras: {self.way} from now on: {why} ({way.name})', flush=True)
        best = self._past.best
        reduced = any(way.step > best.get(way.name, way.step) for way in (self.ride, self.share))
        if reduced is not self._past.reduced:
            self._past.reduced = reduced
            print('OBD extras:', 'reduced: fewer values than before, for the gauges' if reduced else 'all of them again', flush=True)
        if now >= self._report_at:
            seconds = now - self._reported
            print(f'OBD extras: {self.way}: {len(self._sure)} PIDs, {self._values / seconds:.1f} values, '
                  f'{self.requests / seconds:.1f} requests and {self.gauges / seconds:.1f} gauge readings a second, '
                  f'{self._lost / seconds:.1%} of the time', flush=True)
            self._report_at, self._reported = now + _REPORT_S, now
            self._values = self.requests = self.gauges = 0
            self._lost = 0.0
