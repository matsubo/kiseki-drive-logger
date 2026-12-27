# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Artificial wire input to the read-only native display. No radio or SDL needed."""

import unittest

from glt._receiver_ipc import BenchView
from glt.receivers import Receiver
from glt.ui_model import Display
from test_receivers import packet


class ReceiverPanelsTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.gps = Receiver('private-gps', 'GPS')
        self.other = Receiver('other-gps', 'GPS')
        self.obd = Receiver('private-ecu', 'OBD')
        self.view = BenchView([self.gps, self.other, self.obd], lambda: self.now)
        self.ui = Display(bench=True)
        self.gps.connected(0)
        self.obd.connected(0)

    def read(self):
        self.ui.update(self.view.snapshot(True), self.now / 1e9)
        return self.ui.values

    def reply(self, pid, data):
        self.obd.request(pid, self.now)
        self.obd.feed(data, self.now)

    def test_satellites_without_location_heading_time_or_device_identity(self):
        self.gps.feed(packet(speed=0), 0)
        values = self.read()
        self.assertEqual(self.ui.gps_fix, '3D FIX')
        self.assertEqual((values['satellites'], values['h_acc_m'], values['pdop'], values['gps_kmh']),
                         (8, .125, 2.56, 0))
        for field in ('lat_deg', 'lon_deg', 'alt_', 'heading', 'itow', 'utc', 'private-', 'other-gps'):
            self.assertNotIn(field, str(self.ui.state))
        self.now = 1_000_000_001
        values = self.read()
        self.assertEqual(self.ui.gps_fix, '--')
        for field in ('satellites', 'fix', 'fix_flags', 'h_acc_m', 'pdop', 'gps_kmh'):
            self.assertIsNone(values[field])

    def test_no_fix_keeps_satellite_count_but_never_substitutes_vss_or_old_accuracy(self):
        self.gps.feed(packet(), 0)
        self.reply(13, b'410D2A>')
        self.assertEqual(self.read()['gps_kmh'], 9)
        for tick, flags in ((1040, {'solution': 32}), (1080, {'fix': 2}), (1120, {'fix': 0})):
            with self.subTest(flags=flags):
                self.gps.feed(packet(tick, **flags), 0)
                values = self.read()
                self.assertEqual(self.ui.gps_fix, 'NO FIX')
                self.assertEqual((values['satellites'], values['speed_kmh']), (8, 42))
                for field in ('gps_kmh', 'h_acc_m', 'pdop'):
                    self.assertIsNone(values[field])
        self.gps.lost(0)
        self.assertIsNone(self.read()['satellites'])
        self.assertEqual(self.ui.gps_fix, '--')

    def test_first_fresh_speed_wins_then_first_fresh_diagnostics_as_a_unit(self):
        self.other.connected(0)
        self.gps.feed(packet(fix=0), 0)
        self.other.feed(packet(speed=0), 0)
        self.assertEqual(self.read()['gps_kmh'], 0)
        self.assertEqual(self.ui.gps_fix, '3D FIX')
        self.gps.feed(packet(1040), 0)
        self.assertEqual(self.read()['gps_kmh'], 9)
        self.now = 1_100_000_000
        self.gps.feed(packet(2100, fix=0), self.now)
        values = self.read()
        self.assertEqual(self.ui.gps_fix, 'NO FIX')
        self.assertEqual((values['accel_x_g'], values['satellites']), (-.352, 8))
        self.other.feed(packet(2100, speed=-1), self.now)
        self.assertIsNone(self.read()['h_acc_m'])
        self.gps.lost(self.now)
        values = self.read()
        self.assertEqual(self.ui.gps_fix, '3D FIX')
        self.assertIsNone(values['gps_kmh'])
        self.assertEqual(values['h_acc_m'], .125)

    def test_boost_requires_both_recent_pressures_from_the_same_connection(self):
        self.reply(11, b'410B96>')
        self.assertIsNone(self.read()['boost_bar'])
        self.reply(51, b'413300>')
        self.assertIsNone(self.read()['boost_bar'])
        self.reply(51, b'413364>')
        self.assertEqual(self.read()['boost_bar'], .5)
        self.reply(11, b'410B32>')
        self.assertEqual(self.read()['boost_bar'], -.5)
        self.reply(51, b'4133>')
        self.assertIsNone(self.read()['boost_bar'])
        self.reply(51, b'413364>')
        self.now = 2_000_000_001
        values = self.read()
        self.assertEqual((values['map_kpa'], values['baro_kpa'], values['boost_bar']), (None, 100, None))
        self.now = 10_000_000_001
        self.reply(11, b'410B64>')
        values = self.read()
        self.assertEqual((values['map_kpa'], values['baro_kpa'], values['boost_bar']), (100, None, None))
        self.reply(51, b'413364>')
        self.assertEqual(self.read()['boost_bar'], 0)
        self.obd.lost(self.now)
        self.obd.connected(self.now)
        self.reply(51, b'413364>')
        self.assertIsNone(self.read()['boost_bar'])

    def test_engine_only_channels_are_live_and_expire_independently(self):
        self.reply(15, b'410F28>')
        self.reply(17, b'411133>')
        self.reply(73, b'414900>')
        self.reply(94, b'415E0001>')
        values = self.read()
        self.assertEqual(self.ui.sensor('OBD'), 'LIVE')
        self.assertEqual((values['intake_c'], values['throttle_pct'], values['pedal_pct'], values['fuel_lph']),
                         (0, 20, 0, .05))
        self.now = 2_000_000_001
        values = self.read()
        self.assertEqual(self.ui.sensor('OBD'), 'LIVE')
        self.assertEqual(values['intake_c'], 0)
        for field in ('throttle_pct', 'pedal_pct', 'fuel_lph'):
            self.assertIsNone(values[field])
        self.reply(17, b'NO DATA>')
        self.assertIsNone(self.read()['intake_c'])
        self.assertEqual(self.ui.sensor('OBD'), 'NO ECU')

    def test_simulation_is_source_bound_and_never_retains_private_or_frozen_data(self):
        self.gps.feed(packet(), 0)
        sim = Display(bench=True)
        sim.source = 'SIM'
        snapshot = self.view.snapshot(True)
        sim.update(snapshot, 0)
        self.assertFalse(sim.values)
        state = dict(snapshot, source='SIM', mode='SIM')
        sim.update(state, .1)
        self.assertEqual(sim.gps_fix, '3D FIX')
        self.assertFalse(sim.actions)
        self.assertFalse(sim.trace)
        self.assertIsNone(sim.gear)
        sim.update(dict(state, privacy=True), .2)
        self.assertEqual(sim.gps_fix, '--')
        sim.update(state, .7)
        self.assertFalse(sim.values)
        self.ui.update(state, .7)
        self.assertFalse(self.ui.values)
