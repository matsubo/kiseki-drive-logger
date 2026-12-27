# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One read-only OBDLink MX+ session on a bound RFCOMM tty."""
import math
import os
import re
import select
import termios
import tty
from functools import partial
from operator import attrgetter
from statistics import median
from time import monotonic

from dm_extras import Extras, ExtrasTimeout, Past
from dm_pids import SERVICES, SUPPORTED


# Mode 01 PID: telemetry field and minimum interval in seconds, independent of panel. The rpm and
# MAP intervals are below the MX+'s fastest replies (about 30 ms): due again after one request.
_PIDS = {
    0x0C: ('rpm',          0.02),
    0x0D: ('speed_obd',    0.10),
    0x05: ('coolant_c',    1.00),
    0x5C: ('oil_c',        1.00),
    0x33: ('baro_kpa',     5.00),
    0x0B: ('map_kpa',      0.02),
    0x0F: ('intake_c',     1.00),
    0x11: ('throttle_pct', 0.20),
    0x42: ('voltage_v',    1.00),
}
FIELDS = tuple(name for name, _ in _PIDS.values())
# On CAN (ISO 15765-4) one request may carry up to six PIDs: these are read together when the
# adapter and ECU prove it at connect, the rest one at a time between them.
_FAST = (0x0C, 0x0B, 0x0D, 0x11)
# How long a reading stays on screen without a newer reply. The tachometer has four requests of
# nine, so a late reply leaves it stale within 0.75 s. The other PIDs queue behind it and late
# replies, and go over 1 s between replies when the MX+ answers late; boost, throttle and speed
# must not flash to -- in those gaps.
_HOLD_RPM, _HOLD = 0.75, 1.5
# Single PIDs: each request waits for the adapter's prompt, so the PIDs share one request rate. Of
# nine requests the tachometer reserves four and the boost gauge two; None is the earliest deadline
# among the rest. A reserved PID not yet due gives its slot to the rest, and a slot for the rest
# with none of them due goes to MAP, else rpm.
_CYCLE = (0x0C, 0x0B, 0x0C, None, 0x0C, 0x0B, 0x0C, None, None)


class _Stopped(Exception):
    pass


class ProbeTimeout(TimeoutError):
    """The adapter never answered the multi-PID probe: the next connections read single PIDs."""


# Requests a second at most while reading the fast set together, slow PIDs between them included:
# the MX+ answers one in 30-50 ms, and unchecked 20-30 a second load the ECU's diagnostic bus.
MULTI_REQUEST_HZ = 15

# Consecutive incomplete multi-PID replies after which a session reads single PIDs.
_INCOMPLETE = 5
# After those, and after a probe that failed, the gauges are read one by one: the seconds until together is tried again,
# twice as long each time, on this connection. And _STARTED_S after the engine started.
_AGAIN_S, _MOST_AGAIN_S, _STARTED_S = 60, 900, 5
# Read one by one with the extras (dm_extras), what changes slowly makes room for them: PID, seconds.
_SLOWER = {0x05: 2, 0x5C: 2, 0x0F: 5, 0x42: 5}
# Every request there is: the adapter's own settings, current data, trouble codes, and of service 09 what it has, the
# calibration IDs and the ECU's name. Whatever else a car takes changes or unlocks something, or names the car (the VIN).
_READS = re.compile(r'AT(D|E0|L0|H0|SP0)|01([0-9A-F]{2}){1,6}( 1)?|' + '|'.join(SERVICES))


def _request(fd, stop, command, timeout=1.0):
    if stop.is_set():
        raise _Stopped
    if not _READS.fullmatch(command):
        raise ValueError('Not a request that only reads')
    data = (command + '\r').encode('ascii')
    if os.write(fd, data) != len(data):
        raise OSError('Short OBDLink write')
    deadline = monotonic() + timeout
    reply = bytearray()
    while not stop.is_set():
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError(f'No OBDLink prompt after {command}')
        if not select.select([fd], [], [], min(remaining, 0.1))[0]:
            continue
        chunk = os.read(fd, 512)
        if not chunk:
            raise OSError('OBDLink disconnected')
        reply.extend(chunk)
        if b'>' in chunk:
            return reply[:reply.index(b'>')]
        if len(reply) > 2048:
            raise OSError('Invalid OBDLink response')
    raise _Stopped


def _width(pid):
    return 4 if pid % 0x20 == 0 else 2 if pid in (0x0C, 0x42) else 1


def _convert(pid, raw):
    if pid == 0x0C:
        return raw / 4
    if pid == 0x42:
        return raw / 1000
    if pid == 0x11:
        return raw * 100 / 255
    if pid in (0x05, 0x0F, 0x5C):
        return raw - 40
    return raw


def _read_pid(ask, pid):
    # Wait for all ECUs' support bitmaps, but only one answer for live data.
    bitmap = pid % 0x20 == 0
    command = f'01{pid:02X}'
    reply = ask(command, timeout=12 if pid == 0 else 1) if bitmap else ask(command + ' 1')
    width = _width(pid)
    mask = None
    for line in reply.splitlines():
        try:
            frame = bytes.fromhex(line.strip().removeprefix(b'SEARCHING...').decode('ascii'))
        except ValueError:  # Adapter messages, NO DATA, malformed frames.
            continue
        if len(frame) != width + 2 or frame[0] != 0x41 or frame[1] != pid:
            continue
        raw = int.from_bytes(frame[2:], 'big')
        if not bitmap:
            return _convert(pid, raw)
        mask = raw | (mask or 0)
    return mask


def _messages(reply):
    """Each ECU message in a reply with headers off and CAN formatting on (the default).

    A single frame is one line of bytes. A multi-frame message is its byte count (three hex
    digits), then its frames numbered 0: to F: and around again; padding past the count is
    dropped. A frame out of sequence or unreadable drops its message.
    """
    messages, size, parts = [], 0, []
    for line in reply.splitlines():
        line = line.strip().removeprefix(b'SEARCHING...').strip()
        if re.fullmatch(rb'[0-9A-Fa-f]{3}', line):
            size, parts = int(line, 16), []
            continue
        numbered = re.fullmatch(rb'([0-9A-Fa-f]):(.*)', line)
        try:
            data = bytes.fromhex((numbered[2] if numbered else line).decode('ascii'))
        except ValueError:  # Adapter messages, NO DATA, malformed frames.
            size = 0
            continue
        if not numbered:
            messages.append(data)
        elif size and int(numbered[1], 16) == len(parts) % 16:
            parts.append(data)
            if sum(map(len, parts)) >= size:
                messages.append(b''.join(parts)[:size])
                size = 0
        else:
            size = 0
    return messages


def _data(message, lengths):
    """{pid: its bytes} of one ECU message for `lengths` {pid: bytes}; {} if it holds anything else."""
    found, at = {}, 1
    while message[:1] == b'\x41' and at < len(message):
        pid = message[at]
        end = at + 1 + lengths.get(pid, 0)
        if pid not in lengths or pid in found or end > len(message):
            return {}
        found[pid] = message[at + 1:end]
        at = end
    return found


def _read_shared(ask, command, pids, lengths):
    """({pid: value} from the ECU message answering most of the gauges `pids`, {pid: bytes} of the others in `lengths` from
    any ECU). A message with anything not asked for counts for none."""
    gauges, others = {}, {}
    lengths = {pid: _width(pid) for pid in pids} | lengths
    for message in _messages(ask(command)):
        found = _data(message, lengths)
        mine = {pid: found.pop(pid) for pid in pids if pid in found}
        if len(mine) > len(gauges):
            gauges, others = mine, others | found
        else:
            others = found | others
    return {pid: _convert(pid, int.from_bytes(data, 'big')) for pid, data in gauges.items()}, others


def _read_together(ask, command, pids):
    return _read_shared(ask, command, pids, {})[0]


def _timed(read):
    start = monotonic()
    result = read()
    return monotonic() - start, result


def _command(pids, count=''):
    return '01' + ''.join(f'{pid:02X}' for pid in pids) + count


def _probe(ask, pids):
    """The request that reads `pids` together on this adapter and ECU, or None to read them one by one; then
    how long it takes, and one PID alone (s)."""
    command = _command(pids)
    if len(_read_together(ask, command, pids)) < len(pids):
        return None, 0, 0
    # A response count saves the adapter's final timeout, unless it counts frames and stops at the first.
    for request in (command + ' 1', command):
        took = []
        for _ in range(3):
            seconds, found = _timed(partial(_read_together, ask, request, pids))
            if len(found) < len(pids):
                break
            took.append(seconds)
        else:
            # One at a time rpm gets four requests of nine and MAP two: up to 2.5 single requests,
            # all four values together still come about as often as rpm and twice as often as MAP.
            single = median(_timed(partial(_read_pid, ask, pids[0]))[0] for _ in range(3))
            return request if median(took) < 2.5 * single else None, median(took), single
    return None, 0, 0


def _masks(ask, first=0, last=0x40):
    """{base: the bitmap of PIDs base+1 to base+32, None where it did not come}, as far as each lists the next."""
    masks = {}
    for base in range(first, last + 1, 0x20):
        masks[base] = _read_pid(ask, base)
        if not (masks[base] or 0) & 1:
            break
    return masks


def _has(masks, pid):
    """Whether the car has `pid`, or None where its bitmap did not come: unknown."""
    base = (pid - 1) // 0x20 * 0x20
    mask = masks.get(base, 0)  # Not listed by the one before: the car has nothing there.
    if base not in masks and None in masks.values() or mask is None:
        return None
    return bool(mask & 1 << (base + 0x20 - pid))


def _listed(masks):
    """Every PID the car says it has, for people: '04 05 0B', with '61-80?' for a bitmap that did not come."""
    names = [f'{pid:02X}' for base, mask in masks.items() for pid in range(base + 1, base + 0x20)
             if mask is not None and _has(masks, pid)]
    return ' '.join(names + [f'{base + 1:02X}-{base + 0x20:02X}?' for base, mask in masks.items() if mask is None])


def _count(request):
    return ' 1' if request.endswith(' 1') else ''


def _pages(ask, masks, past):
    """`masks` with the bitmaps after 40, as far as each lists the next: for the extras alone."""
    base = 0x40
    while base < 0xC0 and (masks.get(base) or 0) & 1:
        base += 0x20
        command = f'01{base:02X}'
        past.asked(True)
        try:
            masks = masks | {base: None if command in past.hung else _read_pid(ask, base)}
        except TimeoutError as error:
            past.timed_out(monotonic(), True, command)
            raise ExtrasTimeout(*error.args) from error
    return masks


def _poll(ask, emit, stop, multi=True, note=None, off=lambda: None, past=None):
    """note(values, raw): what the car says it has, once, then all it gives beside the gauges (dm_extras). None: neither
    is asked, and not one request differs. off(): why only the gauges are to be read (the list still is, once), or None;
    looked at before each request. past: what this run of the app has come to with the extras (dm_extras.Past)."""
    # On equal deadlines prefer the table order, not ECU bitmap order: in
    # particular, read BARO before the first MAP can contribute a boost peak.
    masks = _masks(ask)
    due = {pid: 0.0 for pid in _PIDS if _has(masks, pid)}
    if not (0x0C in due or 0x0D in due):
        raise OSError('No engine ECU response')
    fast = tuple(pid for pid in _FAST if pid in due)
    try:
        together, *usual = _probe(ask, fast) if multi and len(fast) > 1 else (None, 0, 0)
    except TimeoutError as error:
        raise ProbeTimeout(*error.args) from error
    print('OBDLink:', f'multi-PID {together}' if together else
          'single-PID ' + ('fallback' if multi else 'forced'), flush=True)
    slow = [pid for pid in due if pid not in fast] if together else []
    support = {name: has for pid, (name, _) in _PIDS.items() if (has := _has(masks, pid)) is not None}
    past = past or Past()
    past.begin()
    if note is not None:
        pages = _pages(ask, masks, past)
        listed = _listed(pages)
        print('OBD supports:', listed, flush=True)
        pids = {pid for base in pages for pid in range(base + 1, base + 0x20) if _has(pages, pid)} - _PIDS.keys()
    extras, only_gauges = None, None

    def safely(call, *args, default=None):
        """Work of the extras alone: an error nobody expected in it ends them for a while, never the connection."""
        nonlocal extras
        try:
            return call(*args)
        except (OSError, _Stopped):
            raise  # The link's.
        except Exception as error:  # noqa: BLE001
            extras = None
            past.error(monotonic(), type(error).__name__)
            return default

    def current():
        """The extras to ask with the next request, or None."""
        nonlocal extras, only_gauges
        if note is None:
            return None
        why = past.why(monotonic()) or off()
        if why != only_gauges:
            only_gauges = why
            print('OBD extras:', f'off, gauges only: {why}' if why else 'on', flush=True)
        if why:
            extras = None
        elif extras is None:
            past.start(monotonic())
            extras = safely(lambda: Extras(
                pids, note, monotonic(), sum(1 + _width(pid) for pid in fast) + 1 if together else 0,
                max((2 + _width(pid) for pid in slow), default=0) if together else 0, usual,
                1 / MULTI_REQUEST_HZ if together else 0, past))
        return extras

    if note is not None:
        safely(note, {SUPPORTED: listed or 'none'}, '')
    values = dict.fromkeys(FIELDS)
    expires = {}
    stopped_map = None
    last_reply = monotonic()
    connected = False
    again_at, again_s = last_reply + _AGAIN_S, _AGAIN_S

    def store(pid, value, now):
        nonlocal stopped_map, last_reply, connected, again_at, again_s
        name, interval = _PIDS[pid]
        if extras and not together:
            interval = _SLOWER.get(pid, interval)
        if pid == 0x0C and value and values['rpm'] == 0:
            again_at = min(again_at, now + _STARTED_S)
        due[pid] = now + (interval if value is not None else max(interval, 0.5))
        values[name] = value
        if value is not None:
            connected = True
            last_reply = now
            expires[name] = now + max(_HOLD_RPM if pid == 0x0C else _HOLD, 3 * interval)
        elif now - last_reply > 2:
            raise OSError('Lost engine ECU response')
        for field, deadline in expires.items():
            if now >= deadline:
                values[field] = None
        if pid == 0x0B and value is not None and values['rpm'] == 0:
            stopped_map = value
        baro = values['baro_kpa'] if values['baro_kpa'] is not None else stopped_map
        # Missing pressure must not masquerade as a measured standard atmosphere.
        emit(dict(values, obd_connected=connected, baro_kpa=baro,
                  baro_estimated=baro is not None and values['baro_kpa'] is None, obd_multi=together is not None,
                  obd_support=support),
             name if value is not None else None)

    sent = -math.inf  # When the last multi-mode request went (MULTI_REQUEST_HZ).

    def paced():
        """Wait out MULTI_REQUEST_HZ since the last request. False once stopped."""
        nonlocal sent
        delay = sent + 1 / MULTI_REQUEST_HZ - monotonic()
        if delay > 0 and stop.wait(delay):
            return False
        sent = monotonic()
        return True

    def count():
        return ' 1' if together and together.endswith(' 1') else ''

    def request(read, *args, **extra):
        """(seconds, what `read` gives), and count it. `extra`, for dm_extras.Past.timed_out: it holds extras."""
        past.asked(bool(extra))
        try:
            return _timed(partial(read, *args))
        except TimeoutError as error:
            past.timed_out(monotonic(), bool(extra), **extra)
            if extra:
                raise ExtrasTimeout(*error.args) from error
            raise

    def shared(way, pids, single):
        """({pid: value} of the gauges `pids`, read in one request with what may ride along; how much longer that took, or
        None where nothing rode). way(extras): the way they ride. `single`: reads them alone."""
        riders, lengths = extras and safely(lambda: extras.riders(way(extras), monotonic()), default=None) or ((), {})
        if extras:
            extras.requests += 1
        if not riders:
            seconds, replies = request(single)
            if extras:
                safely(lambda: extras.plain(way(extras), seconds, len(replies) == len(pids) and None not in replies.values()))
            return replies, None
        got = safely(lambda: request(_read_shared, ask, _command(pids + riders, count()), pids, lengths,
                                     trying=not way(extras).proved))
        if got is None:
            return {}, 0.0
        seconds, (replies, found) = got
        return replies, safely(lambda: extras.shared(way(extras), riders, found, seconds, monotonic(), len(replies) == len(pids)),
                               default=0.0)

    def own():
        """One request for the extras alone, if one is due. False where none is, or once stopped."""
        asked = safely(lambda: extras.request(monotonic(), not values['speed_obd']))
        if asked is None or together and not paced():
            return False
        extras.requests += 1
        # Without a count what may come in several frames or messages, unless the adapter has shown to count them whole.
        command = asked if asked in SERVICES else f'01{asked:02X}'

        def answer():
            counted = '' if asked in SERVICES else count() if together else extras.count(asked)
            seconds, reply = request(partial(ask, command + counted, timeout=extras.wait_for(asked)), command=command)
            extras.answered(asked, _messages(reply), seconds, monotonic())

        safely(answer)
        return True

    pid = None
    if together and 0x33 in due:
        pid = 0x33
        paced()
        store(pid, _read_pid(ask, pid), monotonic())
    # MAP joins its reserved slots once BARO has been asked, so BARO comes before the first MAP.
    baro_asked = 0x33 not in due or pid == 0x33
    slots = incomplete = 0

    while not stop.is_set():
        if not together and extras and multi and len(fast) > 1 and values['rpm'] is not None and monotonic() >= again_at \
                and not past.apart:
            # A late reply as the connection began, or an engine that was off, must not leave them so for hours. Not with
            # the gauges alone, whose requests stay as they were without the extras.
            past.apart = True  # Without an answer that ends the connection: once in this run is enough.
            together, *usual = _probe(ask, fast)
            past.apart = False
            again_s = min(2 * again_s, _MOST_AGAIN_S)
            again_at = monotonic() + again_s
            if together:
                extras, pid, incomplete = None, None, 0  # The extras begin again, to ride.
                slow = [p for p in due if p not in fast]
                print('OBDLink: multi-PID again', together, flush=True)
        current()
        if together:
            # The fast set in every request; between two of them a due slow PID, one at a time, or one of the extras.
            waiting = min(slow, key=due.get, default=None)
            idle = waiting is None or due[waiting] > monotonic()
            if pid is None and idle and extras and own():
                pid = -1  # The fast set is next.
                continue
            if pid is not None or idle:
                if not paced():
                    break
                replies, longer = shared(attrgetter('ride'), fast, partial(_read_together, ask, together, fast))
                now = monotonic()
                for fast_pid in fast:
                    # A PID the reply lacks keeps its last reading until it expires.
                    if fast_pid in replies:
                        store(fast_pid, replies[fast_pid], now)
                pid = None
                whole = len(replies) == len(fast)
                if extras:
                    extras.gauges += whole
                if longer is not None:
                    continue  # Not whole: that is not counted against reading the gauges together.
                incomplete = 0 if whole else incomplete + 1
                if incomplete == _INCOMPLETE:
                    # Slow PIDs still answering would keep the session alive with the gauges blank.
                    together = None
                    extras = None  # Begun again, for a car that is read one by one.
                    again_at = monotonic() + again_s
                    print(f'OBDLink: single-PID after {_INCOMPLETE} incomplete replies', flush=True)
                continue
            pid = waiting
            if not paced():
                break
            replies, longer = shared(attrgetter('share'), (pid,), lambda: {pid: _read_pid(ask, pid)})
            store(pid, replies.get(pid), monotonic())
            due[pid] -= longer or 0  # Due again as if it had been alone.
            continue
        reserved, slots = _CYCLE[slots], (slots + 1) % len(_CYCLE)
        if extras and reserved is None and own():  # In the place of the rest: rpm and MAP keep theirs.
            continue
        if extras:
            extras.requests += 1
        now = monotonic()
        if reserved is not None and (reserved != 0x0B or baro_asked) and due.get(reserved, math.inf) <= now:
            pid = reserved
        else:
            rest = [p for p in due if p != 0x0C and (p != 0x0B or not baro_asked)]
            pid = min(rest, key=due.get, default=None)
            if pid is None or due[pid] > now:
                # None of the rest is due: MAP or rpm if due, else the earliest deadline, never a
                # NO DATA backoff while another PID is ready sooner.
                pid = next((p for p in (0x0B, 0x0C) if due.get(p, math.inf) <= now), None) \
                    or min(due, key=due.get)
        delay = due[pid] - monotonic()
        if delay > 0 and stop.wait(delay):
            break
        baro_asked = baro_asked or pid == 0x33
        _, value = request(_read_pid, ask, pid)
        if extras:
            extras.gauges += pid == 0x0C and value is not None
        store(pid, value, monotonic())


def receive(path, emit, stop, multi=True, note=None, off=lambda: None, past=None):
    """Run until stopped or disconnected. The caller owns binding and retry on OSError."""
    try:
        if stop.is_set():
            return
        fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(fd, termios.TCSAFLUSH)
            ask = partial(_request, fd, stop)
            for cmd in ('ATD', 'ATE0', 'ATL0', 'ATH0', 'ATSP0'):
                if b'OK' not in ask(cmd, timeout=8 if cmd == 'ATD' else 1):
                    raise OSError(f'OBDLink rejected {cmd}')
            _poll(ask, emit, stop, multi, note, off, past)
        finally:
            os.close(fd)
    except _Stopped:
        pass
    except termios.error as error:
        raise OSError(*error.args) from error
    finally:
        emit(dict.fromkeys(FIELDS) | dict(obd_connected=False, baro_estimated=False, obd_multi=None, obd_support=None))
