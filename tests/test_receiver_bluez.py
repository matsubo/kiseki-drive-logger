# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import unittest

from glt._receiver_bluez import Device, authorize, characteristics


class IdentityTest(unittest.TestCase):
    def test_same_name_or_stale_pairing_cannot_replace_a_registered_device(self):
        device = Device('gps', 'GPS', '02:00:00:00:00:01')
        props = dict(Address=device.address, Name='Example', Paired=True, Blocked=False,
                     Adapter='/org/bluez/hci0')
        authorize(device, props)
        for changes in ({'Paired': False}, {'Paired': 'yes'}, {'Blocked': True},
                        {'Address': '02:00:00:00:00:02'}, {'Adapter': '/org/bluez/hci1'}):
            with self.assertRaises(PermissionError):
                authorize(device, props | changes)
        with self.assertRaises(PermissionError):
            authorize(Device('obd', 'OBD', device.address, 1), props)

    def test_gatt_requires_exact_service_characteristic_and_device(self):
        root = '/org/bluez/hci0/dev_02_00_00_00_00_01'
        info, nus = root + '/service1', root + '/service2'
        model, tx = info + '/char1', nus + '/char2'
        service, char = 'org.bluez.GattService1', 'org.bluez.GattCharacteristic1'
        objects = {
            info: {service: dict(Device=root, UUID='0000180a-0000-1000-8000-00805f9b34fb')},
            nus: {service: dict(Device=root, UUID='6e400001-b5a3-f393-e0a9-e50e24dcca9e')},
            model: {char: dict(Service=info, UUID='00002a24-0000-1000-8000-00805f9b34fb')},
            tx: {char: dict(Service=nus, UUID='6e400003-b5a3-f393-e0a9-e50e24dcca9e', Flags=['notify'])},
        }
        self.assertEqual(characteristics(root, objects), (model, tx))
        for key, change in ((nus, {'Device': root + '0'}), (tx, {'Flags': ['write']}),
                            (tx, {'Service': info}), (tx, {'UUID': 'other'})):
            kind = service if key == nus else char
            with self.assertRaises(PermissionError):
                characteristics(root, objects | {key: {kind: objects[key][kind] | change}})
