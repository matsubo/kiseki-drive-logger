# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Read-only RaceBox Micro UART-over-BLE, RaceBox BLE Protocol rev. 9, pp. 1–8, 22.
https://www.racebox.pro/products/mini-micro-protocol-documentation
Mount level, logo up, power input aft: https://www.racebox.pro/info/racebox-micro-user-manual
"""

import asyncio
import struct
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone


_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_HEADER = b"\xb5\x62\xff\x01\x50\x00"  # UBX sync, live data class/id, 80-byte payload
_SIZE = len(_HEADER) + 80 + 2
_WEEK_MS = 604_800_000
_STALE_S = 3  # Even the slowest standalone recording mode produces 1 Hz.


def _utc(buf, tow):
    year, month, day, hour, minute, second, flags, nano = struct.unpack_from('<H6B4xi', buf, len(_HEADER) + 4)
    if flags & 3 != 3:
        return None
    # Receiver UTC can represent the previous second with a negative fraction.
    # Anchor the integer second to UTC and take the precise millisecond from iTOW.
    ms = tow % 1000
    ms += 1000 * round((nano - ms * 1_000_000) / 1_000_000_000)
    try:
        return datetime(year, month, day, hour, minute, tzinfo=timezone.utc) + timedelta(seconds=second, milliseconds=ms)
    except (ValueError, OverflowError):
        return None


class _Decoder:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self.previous_tow: int | None = None

    def feed(self, chunk: bytes | bytearray) -> Iterator[dict]:
        """BLE notifications can split a header or carry several packets."""
        buf = self.buffer
        buf.extend(chunk)
        while len(buf) >= _SIZE:
            start = buf.find(_HEADER)
            if start < 0:
                del buf[:1 - len(_HEADER)]  # keep a possible partial header
                break
            if start:
                del buf[:start]
                if len(buf) < _SIZE:
                    break

            a = b = 0
            for i in range(2, _SIZE - 2):
                a += buf[i]
                b += a
            if (a & 255) != buf[_SIZE - 2] or (b & 255) != buf[_SIZE - 1]:
                del buf[0]  # a truncated packet may already contain the next header
                continue
            frame = self._decode(buf)
            del buf[:_SIZE]
            yield frame

    def _decode(self, buf: bytearray) -> dict:
        p = len(_HEADER)
        tow, = struct.unpack_from("<I", buf, p)
        status, flags, sats = struct.unpack_from("<BBxB", buf, p + 20)
        lon, lat, msl, hacc = struct.unpack_from("<ii4xiI", buf, p + 24)
        speed, heading, sacc = struct.unpack_from("<iiI", buf, p + 48)
        pdop, coord_flags, gx, gy, gz, roll, pitch, yaw = struct.unpack_from("<HBx6h", buf, p + 64)

        # iTOW is the receiver's sample time, unaffected by BLE batching.
        dt = (tow - self.previous_tow) % _WEEK_MS if self.previous_tow is not None else 0
        self.previous_tow = tow
        valid = status in (2, 3) and flags & 1 and not coord_flags & 1
        return dict(
            racebox_connected=True, fix=f"{status}D" if valid else "NO FIX", sats=sats,
            rate_hz=1000 / dt if 0 < dt <= 1000 else None,
            lon=lon / 10_000_000 if valid else None,
            lat=lat / 10_000_000 if valid else None,
            altitude_m=msl / 1000 if valid and status == 3 else None,
            speed_gnss=speed * 0.0036 if valid else None,
            heading=heading / 100_000 if valid else None,
            hacc_m=hacc / 1000 if valid else None,
            sacc_kmh=sacc * 0.0036 if valid else None,
            pdop=pdop / 100 if valid else None,
            itow_ms=tow, utc=_utc(buf, tow), lon_g=gx / 1000, lat_g=gy / 1000, vert_g=gz / 1000,
            roll_dps=roll / 100, pitch_dps=pitch / 100, yaw_dps=yaw / 100,
            fix_status=status, fix_flags=flags, coord_flags=coord_flags,
        )


async def receive(address: str | None, emit: Callable[[dict], None]) -> None:
    """Stream one connection. The caller handles link loss, retry and cancellation."""
    from bleak import BleakClient

    device = address
    if not device:
        from bleak import BleakScanner

        device = await BleakScanner.find_device_by_filter(
            lambda _, adv: (adv.local_name or "").startswith("RaceBox Micro ")
        )
        if device is None:
            raise ConnectionError("RaceBox Micro not found")

    decoder = _Decoder()
    chunks: asyncio.Queue[bytearray | None] = asyncio.Queue()
    async with BleakClient(device, disconnected_callback=lambda _: chunks.put_nowait(None)) as client:
        await client.start_notify(_TX, lambda _, data: chunks.put_nowait(data))
        # Watch complete, checksum-valid packets, not just BLE activity.
        loop = asyncio.get_running_loop()
        watchdog = asyncio.timeout(_STALE_S)
        try:
            async with watchdog:
                while (chunk := await chunks.get()) is not None:
                    for frame in decoder.feed(chunk):
                        watchdog.reschedule(loop.time() + _STALE_S)
                        emit(frame)
        except TimeoutError:
            if not watchdog.expired():
                raise  # An exception from emit belongs to the caller.
            raise ConnectionError("RaceBox Micro stream timed out") from None
        raise ConnectionError("RaceBox Micro disconnected")
