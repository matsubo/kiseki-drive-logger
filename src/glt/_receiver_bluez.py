# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Linux BlueZ on hci0. No discovery, pairing, trust changes or GATT control writes."""

import asyncio
from contextlib import asynccontextmanager, closing, suppress
from dataclasses import dataclass
import socket
import sys


_ADAPTER = '/org/bluez/hci0'
_DEVICE = 'org.bluez.Device1'
_CHAR = 'org.bluez.GattCharacteristic1'
_SPP = '00001101-0000-1000-8000-00805f9b34fb'
_INFO = '0000180a-0000-1000-8000-00805f9b34fb'
_MODEL = '00002a24-0000-1000-8000-00805f9b34fb'
_UART = '6e400001-b5a3-f393-e0a9-e50e24dcca9e'
_TX = '6e400003-b5a3-f393-e0a9-e50e24dcca9e'


@dataclass(frozen=True, slots=True, repr=False)
class Device:
    id: str
    kind: str
    address: str
    channel: int | None = None


def authorize(device, props):
    if (props.get('Adapter') != _ADAPTER or props.get('Address') != device.address
            or props.get('Paired') is not True or props.get('Blocked') is not False
            or (device.kind == 'OBD' and _SPP not in props.get('UUIDs', ()))):
        raise PermissionError('unapproved device')


def characteristics(root, objects):
    services = {}
    for path, interfaces in objects.items():
        info = interfaces.get('org.bluez.GattService1', {})
        if info.get('Device') == root and path.startswith(root + '/'):
            services[path] = info.get('UUID')
    found = {}
    for path, interfaces in objects.items():
        info = interfaces.get(_CHAR, {})
        service = info.get('Service')
        if service not in services or not path.startswith(service + '/'):
            continue
        key = (services[service], info.get('UUID'))
        if key not in ((_INFO, _MODEL), (_UART, _TX)):
            continue
        if key in found or (key[1] == _TX and 'notify' not in info.get('Flags', ())):
            raise PermissionError('ambiguous characteristic')
        found[key] = path
    if len(found) != 2:
        raise PermissionError('unexpected services')
    return found[_INFO, _MODEL], found[_UART, _TX]


async def _call(bus, path, interface, member, signature='', body=None):
    from dbus_fast.constants import MessageType
    from dbus_fast.message import Message

    reply = await bus.call(Message(destination='org.bluez', path=path, interface=interface,
                                   member=member, signature=signature, body=body or []))
    if reply.message_type != MessageType.METHOD_RETURN:
        raise ConnectionError('BlueZ request failed')
    return reply


def _values(variants):
    return {name: value.value for name, value in variants.items()}


async def _properties(bus, path, interface):
    reply = await _call(bus, path, 'org.freedesktop.DBus.Properties', 'GetAll', 's', [interface])
    return _values(reply.body[0])


async def _notifications(bus, root):
    # Inspect already resolved BlueZ objects, not nearby radios. Ignore other devices.
    reply = await _call(bus, '/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
    objects = {path: {key: _values(value) for key, value in obj.items()}
               for path, obj in reply.body[0].items() if path.startswith(root + '/')}
    model, tx = characteristics(root, objects)
    info = await _call(bus, model, _CHAR, 'ReadValue', 'a{sv}', [{}])
    if bytes(info.body[0]).rstrip(b'\x00') != b'RaceBox Micro':
        raise PermissionError('wrong model')
    result = await _call(bus, tx, _CHAR, 'AcquireNotify', 'a{sv}', [{}])
    return socket.socket(fileno=result.unix_fds[result.body[0]])


@asynccontextmanager
async def open_link(device):
    if sys.platform != 'linux' or (device.kind == 'OBD' and not hasattr(socket, 'BTPROTO_RFCOMM')):
        raise RuntimeError('Linux Bluetooth adapter required')
    from dbus_fast.aio import MessageBus
    from dbus_fast.errors import DBusFastError

    # Never honor a process-local DBUS_SYSTEM_BUS_ADDRESS override for pairing evidence.
    bus = MessageBus(bus_address='unix:path=/run/dbus/system_bus_socket', negotiate_unix_fd=True)
    root = _ADAPTER + '/dev_' + device.address.replace(':', '_')
    initiated = False
    try:
        async with asyncio.timeout(12):
            await bus.connect()
            props = await _properties(bus, root, _DEVICE)
            authorize(device, props)
            if device.kind == 'GPS':
                if not props['Connected']:
                    initiated = True
                    await _call(bus, root, _DEVICE, 'Connect')
                while True:
                    props = await _properties(bus, root, _DEVICE)
                    authorize(device, props)
                    if props['Connected'] and props['ServicesResolved']:
                        break
                    await asyncio.sleep(.1)
                sock = await _notifications(bus, root)
            else:
                local = await _properties(bus, _ADAPTER, 'org.bluez.Adapter1')
                sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        with closing(sock):
            sock.setblocking(False)
            if device.kind == 'OBD':
                sock.bind((local['Address'], 0))
                async with asyncio.timeout(12):
                    await asyncio.get_running_loop().sock_connect(sock, (device.address, device.channel))
                    authorize(device, await _properties(bus, root, _DEVICE))
            yield sock
    except DBusFastError as exc:
        raise ConnectionError('system bus unavailable') from exc
    finally:
        if initiated and bus.connected:
            with suppress(OSError, DBusFastError):
                async with asyncio.timeout(2):
                    await _call(bus, root, _DEVICE, 'Disconnect')
        bus.disconnect()
