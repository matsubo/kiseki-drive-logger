# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Invented sensor bytes only. No system bus, wireless adapter or mounted media."""

import asyncio
from contextlib import ExitStack, asynccontextmanager, nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import socket
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from glt import receivers
from glt._receiver_storage import approved_directory
from glt._receiver_wire import OBDLink, RaceBox
from glt.recording import Recorder, RecordingError, inspect_session, read_samples
from glt.sensors import status


def packet(tick=1000, *, flags=7, fix=3, solution=33, invalid=0, nano=-10_000_000,
           speed=2500, month=1, confirmation=0, heading=18000000):
    data = bytearray(80)
    struct.pack_into('<IH6B', data, 0, tick, 2025, month, 1, 0, 0, 0, flags)
    struct.pack_into('<Ii4B', data, 12, 50, nano, fix, solution, confirmation, 8)
    struct.pack_into('<4i2I', data, 24, -20400000, 10300000, 12025, -2500, 125, 500)
    struct.pack_into('<2i2IHBB', data, 48, speed, heading, 200, 125000, 256, invalid, 120)
    struct.pack_into('<6h', data, 68, -352, 104, 1001, 125, -201, 300)
    body = b'\xff\x01\x50\x00' + data
    checksum = bytes([sum(body) % 256, sum(i * n for i, n in enumerate(reversed(body), 1)) % 256])
    return b'\xb5\x62' + body + checksum


class RaceBoxTest(unittest.TestCase):
    def test_all_fragment_boundaries_and_multiple_frames_preserve_signed_scales(self):
        raw = packet()
        for end in range(1, len(raw)):
            decoder = RaceBox()
            self.assertEqual(list(decoder.feed(raw[:end])), [])
            first, second = decoder.feed(raw[end:] + packet(1040, speed=0, nano=30_000_000))
            self.assertEqual((first.utc_ns, second.utc_ns), (1735689599990000000, 1735689600030000000))
            self.assertEqual(second.values['speed_kmh'], 0)
        expected = {'itow_ms': 1000, 'lon_deg': -2.04, 'lat_deg': 1.03, 'fix': 3,
                    'alt_ellipsoid_m': 12.025, 'alt_msl_m': -2.5, 'heading_deg': 180,
                    'speed_kmh': 9, 'speed_acc_kmh': .72, 'pdop': 2.56, 'h_acc_m': .125,
                    'v_acc_m': .5, 'heading_acc_deg': 1.25, 'accel_x_g': -.352,
                    'accel_y_g': .104, 'accel_z_g': 1.001, 'gyro_x_dps': 1.25,
                    'gyro_y_dps': -2.01, 'gyro_z_dps': 3}
        for channel, value in expected.items():
            self.assertAlmostEqual(first.values[channel], value)

    def test_bad_length_checksum_noise_and_truncation_resync_to_next_valid_frame(self):
        raw = packet()
        decoder = RaceBox()
        broken = (b'x' * 5000 + raw[:4] + b'\xff\xff' + raw[:-2] + b'\x00\x00' + raw[:34])
        frame, = decoder.feed(broken + packet(1100))
        self.assertEqual(frame.values['itow_ms'], 1100)
        self.assertGreaterEqual(decoder.errors['checksum'], 2)
        self.assertGreaterEqual(decoder.errors['length'], 1)

    def test_no_fix_and_invalid_coordinates_do_not_erase_imu_or_create_zero_speed(self):
        for options in ({'solution': 0}, {'fix': 0}, {'fix': 2}):
            frame, = RaceBox().feed(packet(**options))
            for key in ('lat_deg', 'lon_deg', 'alt_msl_m', 'speed_kmh', 'heading_deg'):
                self.assertIsNone(frame.values[key])
                self.assertEqual(frame.missing[key], 'no_fix')
            self.assertEqual(frame.values['accel_z_g'], 1.001)
        frame, = RaceBox().feed(packet(invalid=1, solution=1))
        self.assertIsNone(frame.values['lon_deg'])
        self.assertIsNone(frame.values['heading_deg'])
        self.assertEqual(frame.values['speed_kmh'], 9)
        frame, = RaceBox().feed(packet(speed=-1))
        self.assertIsNone(frame.values['speed_kmh'])
        self.assertEqual(frame.missing['speed_kmh'], 'invalid')

    def test_invalid_or_unresolved_utc_does_not_replace_the_receipt_clock(self):
        for options in ({'flags': 3}, {'flags': 6}, {'confirmation': 32}, {'month': 0},
                        {'nano': -1000000001}):
            frame, = RaceBox().feed(packet(**options))
            self.assertIsNone(frame.utc_ns)
            self.assertEqual(frame.values['utc_valid'], 0)
            self.assertEqual(frame.values['speed_kmh'], 9)


class OBDLinkTest(unittest.TestCase):
    def test_no_free_form_or_overlapping_writes(self):
        reader = OBDLink()
        for command in ('ATZ', b'0902\r', -1, 0xFF, True, 0x010C):
            with self.assertRaises(ValueError):
                reader.begin(command, 10)
        self.assertEqual(reader.begin(0x0C, 100), b'010C\r')
        with self.assertRaises(ValueError):
            reader.begin(0x0D, 105)
        for part in (b'01 0C\r\nSEARCH', b'ING...\r7E8 04 41 0', b'C 1A F8\r\n'):
            self.assertIsNone(reader.feed(part, 110))
        answer = reader.feed(b'>', 201)
        self.assertEqual(answer.values, {'rpm': 1726, 'request_ns': 100, 'rtt_ns': 101, 'obd_pid': 12})
        self.assertEqual(answer.t_ns, 150)

    def test_single_source_matching_response_only_and_bounded_prompt(self):
        reader = OBDLink()
        for response, error in ((b'NO DATA', 'no_ecu'), (b'UNABLE TO CONNECT', 'no_ecu'),
                                (b'CAN ERROR', 'no_ecu'), (b'?', 'adapter_error'),
                                (b'7F 01 12', 'unsupported'), (b'410C00', 'invalid'),
                                (b'410D01\r410D02', 'ambiguous'), (b'410D00FF', 'invalid'),
                                (b'010D', 'no_ecu'), (b'\x80', 'invalid'),
                                (b'410D00>410D11', 'invalid'), (b'x' * 5000 + b'410D00', 'overflow')):
            with self.subTest(response=response[:20]):
                reader.begin(13, 1)
                frame = reader.feed(response + b'\r>', 10)
                self.assertIsNone(frame.values['speed_kmh'])
                self.assertEqual(frame.missing['speed_kmh'], error)
        reader.begin(13, 12)
        self.assertEqual(reader.feed(b'410d00>', 13).values['speed_kmh'], 0)

    def test_units_bitmap_and_response_widths(self):
        reader = OBDLink()
        reader.begin(0, 0)
        self.assertEqual(reader.feed(b'41 00 08 18 00 01\r>', 1).supported, {5, 12, 13, 32})
        for pid, raw, field, value in [(5, '64', 'coolant_c', 60), (92, '70', 'oil_c', 72),
                                      (11, '64', 'map_kpa', 100), (16, '04D2', 'maf_gps', 12.34),
                                      (17, 'FF', 'throttle_pct', 100), (14, '60', 'timing_deg', -16),
                                      (66, '3039', 'ecu_v', 12.345), (94, '0064', 'fuel_lph', 5),
                                      (36, '80001234', 'lambda_1', 1), (68, '4000', 'lambda_commanded', .5)]:
            reader.begin(pid, 2)
            self.assertAlmostEqual(reader.feed(f'41{pid:02X}{raw}>'.encode(), 8).values[field], value)


class ReceiverTest(unittest.TestCase):
    def test_interleaved_wire_replay_keeps_sparse_sequences_and_disconnect_boundaries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            devices = {'a': 'GPS', 'b': 'GPS', 'c': 'OBD'}
            with Recorder(root, 'bench1', origin='bench', devices=devices, vehicle_id='unknown',
                          mode='CIRCUIT', preset='MAX', setup_revision=1) as rec:
                a, b, c = [receivers.Receiver(name, kind, rec.append) for name, kind in devices.items()]
                for source in (a, b, c):
                    source.connected(0)
                a.feed(packet() + packet(1040, nano=30_000_000), 100000000)
                b.feed(packet(fix=0), 110000000)
                self.assertEqual(status(110000000, gps=b.sensor).speed.reason, 'no_fix')
                a.feed(packet(1080)[:30], 120000000)
                a.lost(130000000)
                self.assertEqual(status(130000000, gps=a.sensor).speed.reason, 'disconnected')
                c.request(12, 140000000)
                c.feed(b'410C1AF8>', 150000000)
                c.request(13, 160000000)
                c.feed(b'NO DATA>', 170000000)
                self.assertEqual(status(170000000, obd=c.sensor).rpm.reason, 'no_ecu')
                b.feed(packet(1080, speed=0), 190000000)
                self.assertIs(status(190000000, gps=b.sensor).stopped, True)
                c.request(13, 200000000)
                c.feed(b'410D00>', 210000000)
                self.assertEqual(status(210000000, obd=c.sensor).rpm.reason, 'not_received')
                a.connected(220000000)
                a.feed(packet(1080)[30:] + packet(50), 230000000)
                self.assertEqual(a.summary(250000000)['recovery_ms'], [100])
            meta = inspect_session(rec.path, origin='bench')
            self.assertEqual(meta['counts'].get('input_gaps', 0), 0)
            self.assertEqual(meta['origin'], 'bench')
            with self.assertRaises(RecordingError):
                inspect_session(rec.path)
            rows = list(read_samples(rec.path, origin='bench', include_missing=True))
            speed = [r for r in rows if r.channel == 'speed_kmh' and r.device_id == 'a']
            self.assertEqual([(r.epoch, r.seq, r.t_ns, r.rx_ns) for r in speed],
                             [(1, 1, 100000000, 100000000), (1, 2, 140000000, 100000000),
                              (2, 1, 230000000, 230000000)])
            rpm, = [r for r in rows if r.channel == 'rpm']
            self.assertEqual((rpm.t_ns, rpm.value), (145000000, 1726))
            self.assertEqual([(r.seq, r.quality, r.value) for r in rows if r.device_id == 'c'
                              and r.channel == 'speed_kmh'], [(2, 'no_ecu', None), (3, 'valid', 0)])

    def test_timeout_and_negative_responses_never_restore_an_old_speed(self):
        rows = []
        source = receivers.Receiver('poll', 'OBD', rows.append)
        source.connected(0)
        source.request(13, 1)
        source.feed(b'410D10>', 2)
        source.request(13, 3)
        source.feed(b'7F0112>', 4)
        self.assertIsNone(status(4, obd=source.sensor).speed.value)
        source.request(13, 5)
        source.lost(10, timed_out=True)
        self.assertEqual([(r.quality, r.value) for r in rows if r.channel == 'speed_kmh'],
                         [('valid', 16), ('unsupported', None), ('no_ecu', None)])
        self.assertEqual(status(11, obd=source.sensor).speed.reason, 'disconnected')

    def test_same_tick_after_losing_fix_does_not_leave_display_without_new_speed(self):
        rows = []
        source = receivers.Receiver('gps', 'GPS', rows.append)
        source.connected(0)
        source.feed(packet(fix=0), 1000)
        source.feed(packet(speed=0), 2000)
        self.assertIs(status(2000, gps=source.sensor).stopped, True)
        source.feed(packet(speed=2000), 3000)
        self.assertEqual(status(3000, gps=source.sensor).speed.value, 0)
        self.assertEqual(source.summary(3000)['errors']['duplicate'], 1)

    def test_week_rollover_is_continuous_but_tick_reset_starts_a_fresh_epoch(self):
        rows = []
        source = receivers.Receiver('a', 'GPS', rows.append)
        source.connected(0)
        source.feed(packet(604799980) + packet(20) + packet(5), 100000000)
        self.assertEqual([(r.epoch, r.seq, r.t_ns) for r in rows if r.channel == 'speed_kmh'],
                         [(1, 1, 100000000), (1, 2, 140000000), (2, 1, 100000000)])


class CommandTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name).resolve() / 'private.json'
        self.config.touch(mode=0o600)
        self.gps = {'id': 'private-alias', 'address': '02:00:00:00:00:01', 'kind': 'GPS'}
        self.obd = {'id': 'other', 'address': '02:00:00:00:00:02', 'kind': 'OBD', 'channel': 1}
        self.args = ['--allowlist', str(self.config), '--stopped', '--seconds', '1']

    def invoke(self, devices, args=None):
        self.config.write_text(json.dumps({'devices': devices}))
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = receivers.main(self.args if args is None else args)
        text = out.getvalue() + err.getvalue()
        for secret in ('private-alias', '02:00', str(self.config), '410D', '1735689599', '1.03'):
            self.assertNotIn(secret, text)
        return code, out.getvalue()

    def test_refuses_implicit_approval_duplicates_commands_and_unapproved_storage(self):
        with self.assertRaisesRegex(ValueError, 'unapproved bench storage'):
            with approved_directory(None):
                self.fail('no destination selected')
        with patch.object(receivers, 'open_link', side_effect=AssertionError('must stay offline')):
            for args in (self.args[:2], self.args + ['--record'], self.args + ['--command', '410D'],
                         self.args + ['--seconds', '0'], self.args + ['--gps-hz', '5'],
                         self.args + ['--runtime', str(self.config.parent)],
                         self.args + ['--record', '--gps-hz', '50']):
                self.assertNotEqual(self.invoke([self.gps], args)[0], 0)
            for devices in ([], [self.gps, self.gps], [dict(self.gps, address='name')],
                            [dict(self.obd, channel=0)], [dict(self.obd, command='ATZ')],
                            [self.obd, dict(self.obd, id='o2', address='02:00:00:00:00:03')]):
                self.assertNotEqual(self.invoke(devices)[0], 0)
            self.config.chmod(0o644)
            self.assertNotEqual(self.invoke([self.gps])[0], 0)

    def test_inconsistent_device_driver_cannot_poll_a_gps_link(self):
        wrong = receivers.Receiver('private-alias', 'OBD')
        with patch.object(receivers, 'open_link', side_effect=AssertionError('must not connect')):
            with self.assertRaises(ValueError):
                asyncio.run(receivers.receive(receivers.Device(**self.gps), wrong, lambda: 0))

    def test_simulated_removal_stops_writes_without_stopping_remaining_sensor(self):
        root = self.config.parent
        info = root.stat()

        def removed():
            raise ValueError('unapproved bench storage')

        approved = nullcontext((root, (info.st_dev, info.st_ino), removed))
        with patch('glt._receiver_storage.approved_directory', return_value=approved), ExitStack() as stack:
            capture = receivers._Capture(stack, None, [receivers.Device(**self.gps)])
            gps = receivers.Receiver('private-alias', 'GPS', capture.append)
            gps.connected(0)
            gps.feed(packet(), 1)
            capture.tick(1_000_000_000)
            self.assertTrue(capture.failed)
            gps.feed(packet(2000, speed=0), 1_000_000_100)
            self.assertIs(status(1_000_000_100, gps=gps.sensor).stopped, True)
        db, = root.glob('*.sqlite3')
        self.assertEqual(list(read_samples(db, origin='bench')), [])

    def test_rejected_storage_never_reaches_recorder_or_radio(self):
        self.config.write_text(json.dumps({'devices': [self.gps], 'storage': {'kind': 'TF1'}}))
        with (patch.object(receivers, 'open_link', side_effect=AssertionError('must not connect')),
              patch.object(receivers, 'Recorder', side_effect=AssertionError('must not write')),
              redirect_stderr(StringIO()) as errors):
            self.assertEqual(receivers.main(self.args + ['--record']), 2)
        self.assertIn('storage', errors.getvalue())
        self.assertNotIn('private-alias', errors.getvalue())
        self.assertEqual(list(self.config.parent.glob('*.sqlite3')), [])

    def test_aggregate_only_cli_survives_one_source_outage_without_leaking_wire_data(self):
        @asynccontextmanager
        async def local(device):
            if device.kind == 'OBD':
                raise OSError('02:00 private-alias')
            left, right = socket.socketpair()
            with left, right:
                left.setblocking(False)
                right.sendall(packet())
                yield left
        with patch.object(receivers, 'open_link', local), patch.object(receivers, '_RETRIES', ()):
            code, text = self.invoke([self.gps, self.obd])
        result = json.loads(text)
        self.assertNotEqual(code, 0)
        self.assertEqual(result['sources'][0]['valid'], 1)
        self.assertEqual(result['sources'][1]['errors']['connection'], 1)
        self.assertEqual(list(self.config.parent.glob('*.sqlite3')), [])

    def test_auto_reconnect_replaces_partial_stream_and_obd_queries_follow_supported_bitmap(self):
        requests = []
        rows = []
        source = receivers.Receiver('other', 'OBD', rows.append)

        @asynccontextmanager
        async def local(device):
            left, right = socket.socketpair()
            with left, right:
                left.setblocking(False)
                right.setblocking(False)
                loop = asyncio.get_running_loop()

                async def answer():
                    for reply in (b'410000100000>', b'410C10', b'00>'):
                        if reply != b'00>':
                            requests.append(await loop.sock_recv(right, 64))
                        await loop.sock_sendall(right, reply)
                    requests.append(await loop.sock_recv(right, 64))
                    await loop.sock_sendall(right, b'41 0C')
                    right.shutdown(socket.SHUT_WR)

                task = asyncio.create_task(answer())
                try:
                    yield left
                finally:
                    await task
        with patch.object(receivers, 'open_link', local), patch.object(receivers, '_RETRIES', (0,)):
            asyncio.run(receivers.receive(receivers.Device(**self.obd), source, lambda: 100))
        self.assertEqual(requests, [b'0100\r', b'010C\r', b'010C\r'] * 2)
        self.assertEqual([(r.epoch, r.value, r.quality) for r in rows if r.channel == 'rpm'],
                         [(1, 1024, 'valid'), (1, None, 'disconnected'),
                          (2, 1024, 'valid'), (2, None, 'disconnected')])
