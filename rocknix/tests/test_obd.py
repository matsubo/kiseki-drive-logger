# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import io
import os
from pathlib import Path
import select
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from unittest.mock import patch

import dm_live
import dm_obd


# Split support replies across two ECUs. The first lacks speed; the second
# reports speed but not RPM. No other frames may become readings.
REPLIES = {
    '0100': b'SEARCHING...\r41 00 08 32 80 01\r\n410000080000',
    '0120': b'41 20 00 00 20 01',
    '0140': b'41 40 40 00 00 10',
    '010C': b'41 0D C8\r41 0C 25\r410c2581',
    '010D': b'41 0D 46', '0105': b'41 05 82', '015C': b'41 5C 94',
    '0133': b'41 33 61', '010B': b'41 0B C8', '010F': b'41 0F 4A',
    '0111': b'41 11 99', '0142': b'41 42 37 46',
}
# rpm, MAP, speed and throttle in one CAN request (ISO 15765-4 allows up to six PIDs). With
# headers off the adapter prints a multi-frame reply as its byte count, then numbered frames.
MULTI = '010C0B0D11'
TOGETHER = b'00A\r0: 41 0C 25 81 0B C8\r1: 0D 46 11 99 00 00 00'  # ELM327: padded last frame
TOGETHER_STN = b'00A\r\n0: 41 0C 25 81 0B C8\r\n1: 0D 46 11 99'   # OBDLink: padding omitted
FAST = dict(rpm=2400.25, map_kpa=200, speed_obd=70, throttle_pct=60)


class FakeStop:
    """A stop event whose waits pass on the fake clock instead of the real one."""
    def __init__(self, advance):
        self.flag, self.advance, self.waits = False, advance, []

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True

    def wait(self, seconds):
        self.waits.append(seconds)
        self.advance(seconds)
        return self.flag


def together(replies, rtt, stop_after, multi=True, waits=None, sent=None):
    """Poll a fake adapter answering `replies` (keyed by command; a list answers in turn) in `rtt(command)` s.

    `waits` collects how long the scheduler slept between requests; `sent`, (time, command) of each.
    """
    asked, emitted = [], []
    now = 0

    def advance(seconds):
        nonlocal now
        now += seconds

    stop = FakeStop(advance)

    def ask(cmd, timeout=1):
        nonlocal now
        if sent is not None:
            sent.append((now, cmd))
        now += rtt(cmd)
        asked.append(cmd)
        if now > stop_after:
            stop.set()
        reply = replies[cmd] if cmd in replies else REPLIES[cmd[:4]]
        return reply.pop(0) if isinstance(reply, list) else reply

    def emit(update, measured=None):
        emitted.append((now, measured, dict(update)))

    out = io.StringIO()
    with patch.object(dm_obd, 'monotonic', lambda: now), redirect_stdout(out):
        dm_obd._poll(ask, emit, stop, multi)
    if waits is not None:
        waits.extend(stop.waits)
    return asked, emitted, out.getvalue()


class ObdTests(unittest.TestCase):
    def test_serial_all_supported_measurements_and_disconnect(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, slave)
        stop = threading.Event()
        state, readings = {}, {}

        def emit(update, measured=None):
            state.update(update)
            if measured:
                readings[measured] = update[measured]

        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(dm_obd.receive, os.ttyname(slave), emit, stop)
            try:
                for _ in range(60):
                    buf = b''
                    while b'\r' not in buf:
                        if not select.select([master], [], [], 1)[0]:
                            if future.done():
                                future.result()
                            self.fail('No complete request')
                        buf += os.read(master, 32)
                    cmd = buf.strip().decode()
                    if cmd.startswith('AT'):
                        reply = b'OK'
                    else:
                        self.assertRegex(cmd, r'^01([0-9A-F]{2})+( 1)?$')
                        reply = TOGETHER if cmd.startswith(MULTI) else REPLIES[cmd[:4]]
                    if state.get('map_kpa') is not None:
                        self.assertEqual(state['baro_kpa'], 97)
                    if len(readings) == 9:
                        self.assertTrue(state['obd_connected'])
                        self.assertFalse(state['baro_estimated'])
                        self.assertEqual(readings, dict(rpm=2400.25, speed_obd=70, coolant_c=90,
                                                       oil_c=108, map_kpa=200, baro_kpa=97,
                                                       intake_c=34, throttle_pct=60, voltage_v=14.15))
                        break
                    os.write(master, buf + b'\r\n' + reply[:3])
                    os.write(master, reply[3:] + b'\r\r>')
                else:
                    self.fail((state, readings))
            finally:
                os.close(master)
            with self.assertRaises(OSError):
                future.result(1)
        self.assertFalse(state.pop('obd_connected'))
        self.assertFalse(state.pop('baro_estimated'))
        self.assertTrue(all(v is None for v in state.values()))

    def test_stop_interrupts_silent_adapter(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, slave)
        self.addCleanup(os.close, master)
        stop, state = threading.Event(), {}
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(dm_obd.receive, os.ttyname(slave), state.update, stop)
            try:
                self.assertTrue(select.select([master], [], [], 1)[0])
            finally:
                stop.set()
            future.result(0.5)
        self.assertFalse(state['obd_connected'])

    def test_no_engine_ecu(self):
        with self.assertRaises(OSError):
            dm_obd._poll(lambda *args, **kwargs: b'UNABLE TO CONNECT', self.fail, threading.Event())

    def test_single_pids_cycle_rpm_and_map_through_nine_slots(self):
        # The MX+ answers in about 42 ms, so every PID is overdue. Of nine requests rpm gets four
        # and MAP two (rpm, MAP, rpm, other, rpm, MAP, rpm, other, other); 'other' is the earliest
        # deadline of the rest, so the slow PIDs keep their intervals.
        asked, _, _ = together({}, lambda cmd: .042, 60, multi=False)
        polled = [cmd.removesuffix(' 1') for cmd in asked[3:]]  # after the three support bitmaps
        baro = polled.index('0133')
        self.assertNotIn('010B', polled[:baro])  # BARO before the first MAP can contribute a boost peak
        for i, cmd in enumerate(polled):
            slot = ('010C', '010B', '010C', None, '010C', '010B', '010C', None, None)[i % 9]
            if slot == '010B' and i < baro:
                slot = None  # MAP stays in the deadline pool until BARO has been asked
            with self.subTest(i=i):
                if slot:
                    self.assertEqual(cmd, slot)
                else:  # MAP only when none of the rest is due
                    self.assertNotEqual(cmd, '010C')
        seconds = 60
        self.assertGreater(polled.count('010C') / seconds, 10)
        self.assertGreater(polled.count('010B') / seconds, 5)
        for cmd, rate in (('0105', 1), ('015C', 1), ('010F', 1), ('0142', 1), ('0133', .2)):
            with self.subTest(cmd=cmd):  # no more often than its interval, and never starved
                self.assertLessEqual(polled.count(cmd), seconds * rate + 1)
                self.assertGreaterEqual(polled.count(cmd) / seconds, rate * .75)
        for cmd in ('010D', '0111'):
            with self.subTest(cmd=cmd):
                self.assertGreater(polled.count(cmd) / seconds, 2.2)

    def test_map_backing_off_never_idles_the_link(self):
        # MAP answers NO DATA all session and waits 0.5 s each time; a slot with nothing else due
        # must read rpm, not sleep until MAP may be asked again.
        waits = []
        _, emitted, _ = together({'010B 1': b'NO DATA'}, lambda cmd: .042, 10, multi=False, waits=waits)
        rpm = [at for at, measured, _ in emitted if measured == 'rpm']
        self.assertGreaterEqual(len(rpm) / (rpm[-1] - rpm[0]), 9)
        self.assertLessEqual(round(max(waits, default=0), 9), .02)

    def test_a_reserved_slot_not_due_goes_to_the_others(self):
        # rpm answers NO DATA: it waits 0.5 s, and its slots read the other PIDs instead of idling.
        waits = []
        asked, emitted, _ = together({'010C 1': b'NO DATA'}, lambda cmd: .042, 3, multi=False, waits=waits)
        polled = [cmd.removesuffix(' 1') for cmd in asked[3:]]
        self.assertLessEqual(polled.count('010C'), 3 / .5 + 1)
        self.assertLessEqual(round(max(waits, default=0), 9), .02)  # never a wait for rpm's backoff

    def test_reassembles_can_replies_and_rejects_anything_incomplete(self):
        for reply in (TOGETHER, TOGETHER_STN, b'SEARCHING...\r00A\r0:410C25810BC8\r1:0D461199',
                      b'00A\r0: 41 0B C8 0D 46 11\r1: 99 0C 25 81 00 00 00',  # any PID order
                      b'41 0D 46\r' + TOGETHER):  # another ECU answering one PID
            with self.subTest(reply=reply):
                self.assertEqual(dm_obd._read_together(lambda *_: reply, MULTI, (0x0C, 0x0B, 0x0D, 0x11)),
                                 {0x0C: 2400.25, 0x0B: 200, 0x0D: 70, 0x11: 60})
        for reply in (b'NO DATA', b'?', b'CAN ERROR', b'00A\r0: 41 0C 25 81 0B C8',  # second frame lost
                      b'00A\r1: 0D 46 11 99 00 00 00\r0: 41 0C 25 81 0B C8',  # out of sequence
                      b'00A\r0: 41 0C 25 81 0B C8\r1: 0D 46 11',  # short
                      b'00A\r0: 41 0C 25 81 0B C8\r1: 0D 46 05 99 00 00 00'):  # a PID not asked for
            with self.subTest(reply=reply):
                self.assertNotEqual(len(dm_obd._read_together(lambda *_: reply, MULTI, (0x0C, 0x0B, 0x0D, 0x11))), 4)
        self.assertEqual(dm_obd._read_together(lambda *_: b'41 0C 25 81 0B C8', MULTI, (0x0C, 0x0B, 0x0D, 0x11)),
                         {0x0C: 2400.25, 0x0B: 200})

    def test_multi_pid_requests_are_capped_at_15_a_second_in_all(self):
        # The MX+ answers a multi request in 30-50 ms: unchecked, 20-30 requests a second load the ECU.
        sent = []
        together({MULTI: TOGETHER, MULTI + ' 1': TOGETHER}, lambda cmd: .03, 30, sent=sent)
        polling = [t for t, cmd in sent[10:]]  # After the bitmaps and the probe.
        self.assertEqual(dm_obd.MULTI_REQUEST_HZ, 15)
        for a, b in zip(polling, polling[15:]):
            self.assertGreaterEqual(b - a, 1 - 1e-9)  # At most 15 in any second.
        self.assertGreaterEqual(len(polling) / (polling[-1] - polling[0]), 14)  # And no fewer than it allows.

    def test_can_reads_the_fast_set_in_every_request_and_slow_pids_between(self):
        # Single PIDs take the logged 42 ms; a two-frame reply a little longer.
        asked, emitted, out = together({MULTI: TOGETHER, MULTI + ' 1': TOGETHER},
                                       lambda cmd: .05 if cmd.startswith(MULTI) else .042, 60)
        self.assertEqual(out, 'OBDLink: multi-PID 010C0B0D11 1\n')
        # After the three support bitmaps: probe in full, time it with a response count against rpm alone.
        self.assertEqual(asked[3:10], [MULTI] + [MULTI + ' 1'] * 3 + ['010C 1'] * 3)
        polled = [cmd if cmd.startswith(MULTI) else cmd.removesuffix(' 1') for cmd in asked[10:]]
        self.assertEqual(polled[0], '0133')  # BARO before the first MAP can contribute a boost peak
        single = [cmd for cmd in polled if not cmd.startswith(MULTI)]
        self.assertTrue(set(single) <= {'0105', '015C', '0133', '010F', '0142'})
        self.assertFalse(any(not a.startswith(MULTI) and not b.startswith(MULTI)
                             for a, b in zip(polled, polled[1:])))  # slow PIDs one at a time
        seconds = emitted[-1][0] - emitted[0][0]
        for name, value in FAST.items():
            with self.subTest(name=name):
                readings = [row for _, measured, row in emitted if measured == name]
                self.assertGreater(len(readings) / seconds, 10)  # 15 requests a second, slow PIDs among them.
                self.assertEqual(readings[-1][name], value)
        for cmd, rate in (('0105', 1), ('015C', 1), ('010F', 1), ('0142', 1), ('0133', .2)):
            with self.subTest(cmd=cmd):
                self.assertLessEqual(polled.count(cmd), seconds * rate + 1)  # never before its interval
                self.assertGreaterEqual(polled.count(cmd) / seconds, rate * .75)
        first_map = next(row for _, measured, row in emitted if measured == 'map_kpa')
        self.assertEqual(first_map['baro_kpa'], 97)

    def test_every_reply_says_what_the_bitmaps_say_and_nothing_where_one_did_not_come(self):
        every = dict.fromkeys(dm_obd.FIELDS, True)
        beyond_40, beyond_20 = {'oil_c', 'voltage_v'}, {'oil_c', 'voltage_v', 'baro_kpa'}
        for name, replies, support in (
                ('all', {}, every),
                ('ZC33S: no PID 5C', {'0140': b'41 40 40 00 00 00'}, every | {'oil_c': False}),
                ('none of 41-60', {'0140': b'41 40 00 00 00 00'}, every | dict.fromkeys(beyond_40, False)),
                # Bit 0 of a bitmap is the next one itself: clear, the car has nothing further.
                ('no 40', {'0120': b'41 20 00 00 20 00'}, every | dict.fromkeys(beyond_40, False)),
                # Asked and not answered: unknown, never "no".
                ('40 lost', {'0140': b'NO DATA'}, {k: True for k in every if k not in beyond_40}),
                ('40 garbled', {'0140': b'41 40 40 0'}, {k: True for k in every if k not in beyond_40}),
                ('20 lost', {'0120': b'NO DATA'}, {k: True for k in every if k not in beyond_20})):
            with self.subTest(name):
                asked, emitted, _ = together(replies, lambda cmd: .042, 5, multi=False)
                self.assertTrue(emitted)
                for *_, row in emitted:
                    self.assertEqual(row['obd_support'], support)
                polled = {cmd[:4] for cmd in asked[3:]}
                self.assertEqual('015C' in polled, support.get('oil_c', False))  # Only what the car has.

    def test_response_count_stopping_at_the_first_frame_keeps_the_uncounted_request(self):
        asked, emitted, out = together({MULTI: TOGETHER, MULTI + ' 1': b'00A\r0: 41 0C 25 81 0B C8'},
                                       lambda cmd: .05, 5)
        self.assertEqual(out, 'OBDLink: multi-PID 010C0B0D11\n')
        self.assertEqual(asked[3:6], [MULTI, MULTI + ' 1', MULTI])
        self.assertNotIn(MULTI + ' 1', asked[6:])
        self.assertIn(MULTI, asked[6:])

    def test_together_slower_than_two_and_a_half_single_requests_keeps_single_pids(self):
        # Without a usable response count the adapter waits out its timeout after every reply. Up
        # to 2.5 single requests, all four values together still beat rpm's four of nine requests
        # and MAP's two; beyond that single PIDs are kept.
        counted_stops = b'00A\r0: 41 0C 25 81 0B C8'
        for seconds, mode in ((.1, 'multi-PID 010C0B0D11'), (.11, 'single-PID fallback')):
            with self.subTest(seconds=seconds):
                asked, emitted, out = together({MULTI: TOGETHER, MULTI + ' 1': counted_stops},
                                               lambda cmd: seconds if cmd.startswith(MULTI) else .042, 5)
                self.assertEqual(out, f'OBDLink: {mode}\n')
                self.assertEqual(asked[3:11], [MULTI, MULTI + ' 1'] + [MULTI] * 3 + ['010C 1'] * 3)
                self.assertEqual(any(cmd.startswith(MULTI) for cmd in asked[11:]), mode.startswith('multi'))
                self.assertEqual({row['obd_multi'] for _, measured, row in emitted if measured},
                                 {mode.startswith('multi')})

    def test_any_doubt_in_the_probe_keeps_single_pids_for_the_whole_session(self):
        for name, replies, probes in (
                ('no data', {MULTI: b'NO DATA'}, 1), ('error', {MULTI: b'?'}, 1),
                ('partial', {MULTI: b'41 0C 25 81 0B C8'}, 1),
                ('garbage', {MULTI: b'00A\r0: 41 0C 25\r7: ZZ'}, 1),
                # Complete once, but neither the counted nor the confirming request answers in full.
                ('flaky', {MULTI: [TOGETHER, b'NO DATA'], MULTI + ' 1': b'NO DATA'}, 3)):
            with self.subTest(name):
                asked, emitted, out = together(replies, lambda cmd: .042, 5)
                self.assertEqual(out, 'OBDLink: single-PID fallback\n')
                self.assertEqual(asked[3:3 + probes], [MULTI, MULTI + ' 1', MULTI][:probes])
                self.assertFalse(any(cmd.startswith(MULTI) for cmd in asked[3 + probes:]))  # never again
                self.assertGreater(sum(measured == 'rpm' for _, measured, _ in emitted), 40)

    def test_an_incomplete_multi_reply_keeps_the_values_it_lacks(self):
        replies = {MULTI: TOGETHER, MULTI + ' 1': [TOGETHER] * 4 + [b'41 0C 25 81'] * 2 + [TOGETHER] * 100}
        asked, emitted, out = together(replies, lambda cmd: .042, 2)
        self.assertEqual(out, 'OBDLink: multi-PID 010C0B0D11 1\n')
        first = next(i for i, (_, measured, _) in enumerate(emitted) if measured == 'throttle_pct')
        for _, measured, row in emitted[first:]:
            for name, value in FAST.items():
                self.assertEqual(row[name], value)  # held until expiry, not blanked by the short reply
        self.assertEqual(sum(measured == 'rpm' for _, measured, _ in emitted)
                         - sum(measured == 'map_kpa' for _, measured, _ in emitted), 2)

    def test_failing_multi_replies_turn_to_single_pids_within_the_session(self):
        # The fast set stops answering in full while slow PIDs still do: the 2 s rule never fires.
        replies = {MULTI: TOGETHER, MULTI + ' 1': [TOGETHER] * 4 + [b'41 0C 25 81'] * 100}
        asked, emitted, out = together(replies, lambda cmd: .042, 5)
        self.assertEqual(out, 'OBDLink: multi-PID 010C0B0D11 1\n'
                              'OBDLink: single-PID after 5 incomplete replies\n')
        multi = [i for i, cmd in enumerate(asked) if cmd == MULTI + ' 1']
        self.assertEqual(len(multi), 3 + 1 + 5)  # timing probe, one complete, five incomplete
        self.assertIn('010B 1', asked[multi[-1]:])
        late = [row for _, measured, row in emitted if measured == 'map_kpa'][-1]
        self.assertEqual(late['map_kpa'], 200)
        self.assertTrue(next(row for _, measured, row in emitted if measured)['obd_multi'])
        self.assertFalse(emitted[-1][2]['obd_multi'])  # the screen and the recording see the change

    def test_a_probe_that_times_out_leaves_the_next_connections_single(self):
        def ask(cmd, timeout=1):
            if cmd.startswith(MULTI):
                raise TimeoutError(f'No OBDLink prompt after {cmd}')
            return REPLIES[cmd[:4]]

        with redirect_stdout(io.StringIO()), self.assertRaises(dm_obd.ProbeTimeout):
            dm_obd._poll(ask, lambda *_: None, threading.Event())

        class Stop:
            def __init__(self):
                self.flag = False

            def is_set(self):
                return self.flag

            def set(self):
                self.flag = True

            def wait(self, seconds):
                return self.flag

        with tempfile.TemporaryDirectory() as folder:
            seen = []

            def session(address, emit, stop, multi, note=None, off=None, past=None):
                seen.append(multi)
                if len(seen) == 1:
                    raise dm_obd.ProbeTimeout('No OBDLink prompt after 010C0B0D11')
                stop.set()

            with patch.object(dm_live, '_obd_session', session), redirect_stdout(io.StringIO()):
                hub = dm_live.SensorHub(Path(folder))
                hub._run('obd', '00:11:22:33:44:55', Stop())
                hub._run('obd', '00:11:22:33:44:55', Stop())  # a reconnection later in the same run
                dm_live.SensorHub(Path(folder))._run('obd', '00:11:22:33:44:55', Stop())  # next app run
            self.assertEqual(seen, [True, False, False, True])

    def test_kill_switch_forces_single_pids(self):
        asked, _, out = together({MULTI: TOGETHER}, lambda cmd: .042, 2, multi=False)
        self.assertEqual(out, 'OBDLink: single-PID forced\n')
        self.assertFalse(any(cmd.startswith(MULTI) for cmd in asked))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            hub = dm_live.SensorHub(root)
            seen = []

            def session(address, emit, stop, multi, note=None, off=None, past=None):
                seen.append(multi)
                stop.set()

            with patch.object(dm_live, '_obd_session', session):
                hub._run('obd', '00:11:22:33:44:55', threading.Event())
                (root / 'obd-single-pid').touch()
                hub._run('obd', '00:11:22:33:44:55', threading.Event())
                (root / 'obd-single-pid').unlink()
                with patch.dict(os.environ, KISEKI_OBD_SINGLE_PID='1'):
                    hub._run('obd', '00:11:22:33:44:55', threading.Event())
            self.assertEqual(seen, [True, False, False])

    def test_slow_link_drops_stale_rpm(self):
        stop, state = threading.Event(), {}
        now = 0

        def ask(cmd, timeout=1):
            nonlocal now
            if cmd.startswith('010D'):
                self.assertEqual(state['rpm'], 2400.25)
                now += 0.95
            return REPLIES[cmd[:4]]

        def emit(update, measured):
            state.update(update)
            if state.get('speed_obd') is not None:
                stop.set()

        with patch.object(dm_obd, 'monotonic', lambda: now):
            dm_obd._poll(ask, emit, stop)
        self.assertEqual(state['speed_obd'], 70)
        self.assertIsNone(state['rpm'])

    def test_late_replies_keep_boost_throttle_and_speed(self):
        # As on the road: the MX+ now and then answers a request late, and the overdue PIDs queue
        # behind it, so MAP, throttle and OBD speed go well over 1 s between replies. Boost,
        # throttle and speed must not flash to -- (test_slow_link_drops_stale_rpm keeps rpm short).
        for late in (.6, .9):
            stop, replied, blanked = threading.Event(), {}, set()
            now, requests = 0, 0
            held = ('map_kpa', 'throttle_pct', 'speed_obd')

            def ask(cmd, timeout=1):
                nonlocal now, requests
                requests += 1
                now += late if requests % 61 == 0 else 0.042
                if now > 60:
                    stop.set()
                return REPLIES[cmd[:4]]

            def emit(update, measured):
                if measured:
                    replied.setdefault(measured, []).append(now)
                blanked.update(f for f in held if f in replied and update[f] is None)

            with patch.object(dm_obd, 'monotonic', lambda: now), redirect_stdout(io.StringIO()):
                dm_obd._poll(ask, emit, stop, False)
            gaps = {f: max(b - a for a, b in zip(times, times[1:])) for f, times in replied.items()}
            for field in held:
                with self.subTest(late=late, field=field):
                    self.assertGreater(gaps[field], 0.75)  # Longer than the tachometer may hold.
                    self.assertNotIn(field, blanked)
            if late == .9:
                self.assertGreater(max(gaps[f] for f in held), 1.25)

    def test_missing_baro_and_oil_and_lost_speed(self):
        stop, state, samples = threading.Event(), {}, []
        replies = {**REPLIES, '0140': b'41 40 40 00 00 00', '0133': b'NO DATA'}
        now = 0

        def ask(cmd, timeout=1):
            nonlocal now
            now += 0.05
            self.assertLess(now, 5)
            return replies[cmd[:4]]  # oil is deliberately absent

        def emit(update, measured):
            state.update(update)
            if state.get('map_kpa') == 200 and not samples:
                samples.append(state.copy())
                replies.update({'010C': b'410C0000', '010B': b'410B60', '010D': b'NO DATA'})
            elif state.get('map_kpa') == 96 and state['rpm'] == 0:
                replies['010B'] = b'NO DATA'  # must not erase the key-on measurement
            elif samples and state.get('map_kpa') is None:
                replies.update({'010C': b'410C2000', '010B': b'410BA0'})
            elif state.get('map_kpa') == 160 and state['rpm'] == 2048 and state.get('speed_obd') is None:
                stop.set()

        del replies['015C']
        with patch.object(dm_obd, 'monotonic', lambda: now):
            dm_obd._poll(ask, emit, stop)
        self.assertIsNone(samples[0]['baro_kpa'])
        self.assertFalse(samples[0]['baro_estimated'])
        self.assertEqual(state['baro_kpa'], 96)
        self.assertTrue(state['baro_estimated'])  # Engine-off MAP, not a measured BARO PID.
        self.assertIsNone(state.get('oil_c'))


if __name__ == '__main__':
    unittest.main()
