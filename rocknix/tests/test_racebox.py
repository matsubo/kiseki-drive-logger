# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import asyncio
import sys
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from dm_racebox import _Decoder, receive


# RaceBox BLE Protocol Documentation rev. 9, pp. 7–8: live data example.
SAMPLE = bytes.fromhex("""
    b562 ff01 5000 a0e7 0c07 e607 010a 0833 0837 1900 0000 2aad 4d0e 0301 ea0b c693
    e10d 3b37 6f19 618c 0900 0f01 0900 9c03 0000 2c07 0000 2300 0000 0000 0000 d000
    0000 88a9 dd00 2c01 0059 fdff 7100 ce03 2fff 5600 fcff 06db
""")
# 40 ms later, signed coordinates, below sea level, moving at 90 km/h.
MOVING = bytes.fromhex("""
    b562 ff01 5000 c8e7 0c07 e607 010a 0833 0837 1900 0000 2aad 4d0e 0321 ea0b f9ac
    6bb5 f90e 7de7 618c 0900 c7cf ffff 9c03 0000 2c07 0000 a861 0000 4e61 bc00 d000
    0000 88a9 dd00 2c01 0059 ea00 c9fd ce03 2fff 5600 fcff 4ce0
""")


class RaceBoxTests(unittest.TestCase):
    def test_protocol_example(self):
        frame, = _Decoder().feed(SAMPLE)
        self.assertEqual(frame, dict(
            racebox_connected=True, fix="3D", sats=11, rate_hz=None,
            lon=23.2887238, lat=42.6719035, altitude_m=590.095,
            speed_gnss=0.126, heading=0.0, hacc_m=0.924, sacc_kmh=208 * 0.0036, pdop=3.0,
            itow_ms=118286240, utc=datetime(2022, 1, 10, 8, 51, 8, 240000, tzinfo=timezone.utc),
            lon_g=-0.003, lat_g=0.113, vert_g=0.974,
            roll_dps=-2.09, pitch_dps=0.86, yaw_dps=-0.04, fix_status=3, fix_flags=1, coord_flags=0,
        ))

    def test_bad_checksum_truncated_frame_and_false_length_resync(self):
        decoder = _Decoder()
        bad = bytearray(SAMPLE)
        bad[-1] ^= 1
        self.assertEqual(list(decoder.feed(bad + b'\xb5\x62\xff\x01\xff\xff' + SAMPLE[:28])), [])
        frames = [frame for byte in SAMPLE for frame in decoder.feed(bytes([byte]))]
        self.assertEqual([f['lat'] for f in frames], [42.6719035])

    def test_invalid_fix_clears_navigation_but_keeps_imu_and_satellites(self):
        for offset, value, checksum in [(26, 0, '0327'), (27, 0, '05a0'), (72, 1, '07e9')]:
            with self.subTest(offset=offset):
                invalid = bytearray(SAMPLE)
                invalid[offset] = value
                invalid[-2:] = bytes.fromhex(checksum)
                _, frame = _Decoder().feed(MOVING + invalid)
                self.assertEqual(frame['fix'], 'NO FIX')
                for key in ('lat', 'lon', 'altitude_m', 'speed_gnss', 'heading', 'hacc_m', 'sacc_kmh', 'pdop'):
                    self.assertIsNone(frame[key], key)
                self.assertEqual((frame['sats'], frame['lon_g'], frame['lat_g']), (11, -0.003, 0.113))

    def test_2d_fix_has_no_altitude(self):
        packet = bytearray(SAMPLE)
        packet[26] = 2
        packet[-2:] = bytes.fromhex('059f')
        frame, = _Decoder().feed(packet)
        self.assertEqual((frame['fix'], frame['lat'], frame['altitude_m']), ('2D', 42.6719035, None))

    def test_rate_uses_gps_week_rollover_and_rejects_duplicate_times(self):
        before = MOVING[:6] + bytes.fromhex('d8830c24') + MOVING[10:-2] + bytes.fromhex('15bd')
        after = MOVING[:6] + bytes(4) + MOVING[10:-2] + bytes.fromhex('8a54')
        slower = MOVING[:6] + bytes.fromhex('64000000') + MOVING[10:-2] + bytes.fromhex('ee94')
        rates = [f['rate_hz'] for f in _Decoder().feed(before + after + after + slower)]
        self.assertEqual(rates, [None, 25, None, 10])


class ReceiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.closed = False
        self.subscribed = asyncio.Event()

        @asynccontextmanager
        async def client(address, disconnected_callback):
            self.disconnect = disconnected_callback
            try:
                yield self
            finally:
                self.closed = True

        self.enterContext(patch.dict(sys.modules, bleak=SimpleNamespace(BleakClient=client)))

    async def start_notify(self, uuid, notify):
        if uuid.lower() == '6e400003-b5a3-f393-e0a9-e50e24dcca9e':
            self.notify = notify
            self.subscribed.set()

    async def test_cancellation_releases_link(self):
        task = asyncio.create_task(receive('01:23:45:67:89:AB', self.fail))
        await asyncio.wait_for(self.subscribed.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.closed)

    async def test_stalled_stream_releases_link(self):
        with patch('dm_racebox._STALE_S', 0), self.assertRaises(ConnectionError):
            await asyncio.wait_for(receive('01:23:45:67:89:AB', self.fail), timeout=1)
        self.assertTrue(self.closed)

    async def test_ble_fragments_batch_and_disconnect(self):
        frames = []
        task = asyncio.create_task(receive('01:23:45:67:89:AB', frames.append))
        await asyncio.wait_for(self.subscribed.wait(), timeout=1)
        self.notify(None, bytearray(SAMPLE[:18]))
        self.notify(None, bytearray(SAMPLE[18:] + MOVING))
        self.disconnect(self)
        with self.assertRaises(ConnectionError):
            await asyncio.wait_for(task, timeout=1)
        self.assertTrue(self.closed)
        first, last = frames
        self.assertEqual(first['speed_gnss'], 0.126)
        self.assertEqual((last['rate_hz'], last['speed_gnss'], last['heading']), (25, 90, 123.45678))
        self.assertEqual((last['lon'], last['lat'], last['altitude_m']), (-125.1234567, -41.1234567, -12.345))
        self.assertEqual((last['lon_g'], last['lat_g']), (0.234, -0.567))
