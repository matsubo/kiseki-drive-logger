# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""What the bytes of a car mean (dm_pids), by SAE J1979 as published by OBDb and in Wikipedia's OBD-II PIDs."""
import subprocess
import sys
import unittest

import dm_pids
from dm_pids import COLUMNS, EVERY, ONCE, PARTS, TEXTS, UNITS, VALUES, Reader, lasting, row, service, shown, undecoded


# {PID: (data, {column: value})}: worked out by hand from the published formulas, never from the code.
KNOWN = {
    0x03: ('0200', {'fuel_system1': 2, 'fuel_system2': 0}), 0x04: ('FF', {'load_pct': 100.0}),
    0x06: ('82', {'stft_pct': 1.56}), 0x07: ('7A', {'ltft_pct': -4.69}), 0x08: ('00', {'stft2_pct': -100.0}),
    0x09: ('FF', {'ltft2_pct': 99.22}), 0x0A: ('64', {'fuel_pressure_kpa': 300}), 0x0E: ('94', {'timing_deg': 10.0}),
    0x10: ('0BB8', {'maf_gps': 30.0}), 0x12: ('04', {'secondary_air': 4}), 0x13: ('03', {'o2_layout': 3}),
    0x14: ('5AC0', {'o2s1_v': .45, 'o2s1_trim_pct': 50.0}), 0x15: ('C8FF', {'o2s2_v': 1.0}),
    0x1B: ('0080', {'o2s8_v': 0.0, 'o2s8_trim_pct': 0.0}), 0x1C: ('0A', {'obd_standard': 10}), 0x1D: ('01', {'o2_layout4': 1}),
    0x1E: ('01', {'power_takeoff': 1}), 0x1F: ('0E10', {'engine_run_s': 3600}), 0x21: ('0102', {'mil_distance_km': 258}),
    0x22: ('03E8', {'rail_vacuum_kpa': 79.0}), 0x23: ('0BB8', {'rail_gauge_kpa': 30000}),
    0x24: ('80004000', {'o2s1_lambda': 1.0, 'o2s1_wide_v': 2.0}), 0x2C: ('33', {'egr_command_pct': 20.0}),
    0x2D: ('40', {'egr_error_pct': -50.0}), 0x2E: ('33', {'purge_pct': 20.0}), 0x2F: ('80', {'fuel_level_pct': 50.2}),
    0x30: ('14', {'clear_warmups': 20}), 0x31: ('03E8', {'clear_distance_km': 1000}), 0x32: ('FFFC', {'evap_pa': -1.0}),
    0x34: ('60008100', {'o2s1_lambda': .75, 'o2s1_ma': 1.0}), 0x3B: ('00000000', {'o2s8_lambda': 0.0, 'o2s8_ma': -128.0}),
    0x3C: ('1770', {'catalyst_b1s1_c': 560.0}), 0x3D: ('0190', {'catalyst_b2s1_c': 0.0}), 0x3E: ('0000', {'catalyst_b1s2_c': -40.0}),
    0x3F: ('FFFF', {'catalyst_b2s2_c': 6513.5}), 0x43: ('01FE', {'load_abs_pct': 200.0}),
    0x44: ('7333', {'equivalence_ratio': .9}), 0x45: ('33', {'throttle_rel_pct': 20.0}), 0x46: ('3C', {'ambient_c': 20}),
    0x47: ('33', {'throttle_b_pct': 20.0}), 0x48: ('33', {'throttle_c_pct': 20.0}), 0x49: ('33', {'pedal_d_pct': 20.0}),
    0x4A: ('66', {'pedal_e_pct': 40.0}), 0x4B: ('99', {'pedal_f_pct': 60.0}), 0x4C: ('33', {'throttle_command_pct': 20.0}),
    0x4D: ('003C', {'mil_time_min': 60}), 0x4E: ('0190', {'clear_time_min': 400}), 0x51: ('01', {'fuel_type': 1}),
    0x52: ('33', {'ethanol_pct': 20.0}), 0x53: ('4E20', {'evap_abs_kpa': 100.0}), 0x54: ('FFFF', {'evap_wide_pa': -1}),
    0x55: ('C080', {'stft_o2b1_pct': 50.0}), 0x56: ('40', {'ltft_o2b1_pct': -50.0}), 0x57: ('C080', {'stft_o2b2_pct': 50.0}),
    0x58: ('C080', {'ltft_o2b2_pct': 50.0}), 0x59: ('07D0', {'rail_abs_kpa': 20000}), 0x5A: ('33', {'pedal_rel_pct': 20.0}),
    0x5B: ('CC', {'hybrid_battery_pct': 80.0}), 0x5D: ('6E00', {'injection_deg': 10.0}), 0x5E: ('00C8', {'fuel_rate_lph': 10.0}),
    0x5F: ('0E', {'emission_standard': 14}), 0x61: ('7D', {'torque_demand_pct': 0}), 0x62: ('AF', {'torque_pct': 50}),
    0x63: ('00E6', {'torque_ref_nm': 230}), 0x64: ('7D8796A5B4', {f'torque_point{n}_pct': v for n, v in enumerate((0, 10, 25, 40, 55), 1)}),
    0x66: ('0303200640', {'maf_a_gps': 25.0, 'maf_b_gps': 50.0}), 0x67: ('038250', {'coolant1_c': 90, 'coolant2_c': 40}),
    0x68: ('3F32333435363C', {'intake_b1s1_c': 10, 'intake_b1s2_c': 11, 'intake_b1s3_c': 12, 'intake_b2s1_c': 13,
                             'intake_b2s2_c': 14, 'intake_b2s3_c': 20}),
    0x70: ('1B0C800E6000200040' + '00', {'boost_command_a_kpa': 100.0, 'boost_a_kpa': 115.0, 'boost_command_b_kpa': 1.0,
                                        'boost_b_kpa': 2.0}),
    0x72: ('0F336699CC', {'wastegate_command_a_pct': 20.0, 'wastegate_a_pct': 40.0, 'wastegate_command_b_pct': 60.0,
                          'wastegate_b_pct': 80.0}),
    0x77: ('0F505A646E', {'charge_b1s1_c': 40, 'charge_b1s2_c': 50, 'charge_b2s1_c': 60, 'charge_b2s2_c': 70}),
    0x78: ('0F1D4C1388' + '01900000', {'exhaust_b1s1_c': 710.0, 'exhaust_b1s2_c': 460.0, 'exhaust_b1s3_c': 0.0, 'exhaust_b1s4_c': -40.0}),
    0x79: ('011D4C000000000000', {'exhaust_b2s1_c': 710.0}), 0x8E: ('87', {'torque_friction_pct': 10}),
    0x9D: ('00640032', {'fuel_rate_gps': 2.0, 'fuel_rate_car_gps': 1.0}), 0xA2: ('0320', {'fuel_mg_stroke': 25.0}),
    0xA4: ('03400D7A', {'gear_ratio': 3.45}), 0xA6: ('0001E240', {'odometer_km': 12345.6}),
}


def read(pid, data, others=()):
    return Reader({pid, *others}).read(pid, bytes.fromhex(data))


class ValueTests(unittest.TestCase):
    def test_known_bytes_of_every_pid(self):
        for pid, (data, values) in KNOWN.items():
            with self.subTest(f'{pid:02X}'):
                self.assertEqual(read(pid, data), values)
        alike = {*range(0x15, 0x1B), *range(0x25, 0x2C), *range(0x35, 0x3B)}  # The same sensor under another number.
        self.assertEqual(PARTS.keys() - KNOWN.keys() - alike, set())
        for pid in alike - KNOWN.keys():
            first = 0x14 if pid < 0x20 else 0x24 if pid < 0x30 else 0x34
            self.assertEqual(list(read(pid, KNOWN[first][0]).values()), list(KNOWN[first][1].values()))

    def test_a_sensor_the_car_does_not_have_gives_nothing(self):
        for pid, data, values in ((0x66, '0103200640', {'maf_a_gps': 25.0}), (0x67, '028250', {'coolant2_c': 40}),
                                  (0x68, '013200000000' + '00', {'intake_b1s1_c': 10}), (0x68, '033233', {'intake_b1s1_c': 10, 'intake_b1s2_c': 11}),
                                  (0xA4, '01300000', {}), (0x70, '020C800E600000000000', {'boost_a_kpa': 115.0}), (0x5E, 'FFFF', {})):
            with self.subTest(f'{pid:02X} {data}'):
                self.assertEqual(read(pid, data), values)

    def test_a_second_bank_pair_only_from_a_car_that_has_one(self):
        self.assertEqual(read(0x06, '82C0'), {'stft_pct': 1.56})
        self.assertEqual(read(0x06, '82C0', {0x1D}), {'stft_pct': 1.56, 'stft3_pct': 50.0})
        self.assertEqual(read(0x58, 'C040', {0x1D}), {'ltft_o2b2_pct': 50.0, 'ltft_o2b4_pct': -50.0})

    def test_a_ratio_said_twice_is_taken_where_its_current_is(self):
        self.assertEqual(read(0x24, '80004000', {0x34}), {'o2s1_wide_v': 2.0})

    def test_another_length_is_never_read(self):
        for pid, (data, _) in KNOWN.items():
            for wrong in ('', data + '00' * 9, data[:-2]):
                if len(wrong) // 2 not in dm_pids.LENGTHS[pid]:
                    self.assertEqual(read(pid, wrong), {}, f'{pid:02X} {wrong}')

    def test_a_car_with_its_own_scale(self):
        reader = Reader({0x4F, 0x50, 0x44, 0x24, 0x34, 0x35, 0x10})
        ratio, wide, current, air = ((pid, bytes.fromhex(data)) for pid, data in (
            (0x44, '8000'), (0x24, '80008000'), (0x35, '8000C000'), (0x10, '8000')))
        for one in (ratio, wide, current, air):
            self.assertEqual(reader.read(*one), {})  # Until the scale is known.
        self.assertEqual(reader.read(0x4F, bytes.fromhex('04104019')), {})
        self.assertEqual(reader.read(*ratio), {'equivalence_ratio': 2.0})
        self.assertEqual(reader.read(*wide), {'o2s1_wide_v': 8.0001})
        self.assertEqual(reader.read(*current), {'o2s2_lambda': 2.0, 'o2s2_ma': 32.0})
        self.assertEqual(reader.read(*air), {})
        reader.read(0x50, bytes.fromhex('64000000'))
        self.assertEqual(reader.read(*air), {'maf_gps': 500.01})
        plain = Reader({0x4F, 0x50, 0x44, 0x10})
        plain.read(0x4F, bytes(4))
        plain.settle(0x50)  # Never answered.
        self.assertEqual((plain.read(*ratio), plain.read(*air)), ({'equivalence_ratio': 1.0}, {'maf_gps': 327.68}))

    def test_the_monitors_and_the_frozen_code(self):
        self.assertEqual(read(0x01, '81076500'), {'monitors': '81076500'})
        self.assertEqual(read(0x41, '00076500'), {'monitors_cycle': '00076500'})
        self.assertEqual((read(0x02, '0301'), read(0x02, '0000')), ({'dtc_freeze': 'P0301'}, {'dtc_freeze': 'none'}))
        self.assertEqual(shown('monitors', '81076500'), ('警告灯 点灯・すべて完了', ''))
        self.assertEqual(shown('monitors_cycle', '00776521'), ('未完了 5 件', ''))


class ServiceTests(unittest.TestCase):
    def answer(self, command, *messages):
        return service(command, [bytes.fromhex(message) for message in messages])

    def test_trouble_codes_of_every_kind_from_can_and_older_cars(self):
        for command, messages, text in (
                ('03', ['4300'], 'none'), ('07', ['47020301C123'], 'P0301 U0123'), ('0A', ['4A0142AB'], 'C02AB'),
                ('03', ['43013302040000', '4391230000' + '0000'], 'P0133 P0204 B1123'), ('03', ['43000000000000'], 'none'),
                ('03', ['43010301', '43010301', '4300'], 'P0301'), ('03', [], None), ('03', ['7F0311'], None), ('07', ['4300'], None)):
            with self.subTest(messages=messages):
                self.assertEqual(self.answer(command, *messages)[0], text)
        self.assertEqual(self.answer('03', '43010301', '4300')[1], '03:010301 03:00')

    def test_texts_from_can_and_older_cars(self):
        one, two = b'39910-99X00'.ljust(16, b'\0').hex(), b'A,B "1"'.ljust(16, b'\0').hex()
        self.assertEqual(self.answer('0904', '490401' + one)[0], '39910-99X00')
        self.assertEqual(self.answer('0904', '490402' + one + two)[0], '39910-99X00 A_B_1_')
        old = [f'4904{i + 1:02X}{one[8 * i:8 * i + 8]}' for i in range(4)]
        self.assertEqual(self.answer('0904', *reversed(old))[0], '39910-99X00')
        self.assertEqual(self.answer('090A', '490A01' + b'ECM\0-EngineControl'.ljust(20, b'\0').hex())[0], 'ECM-EngineControl')
        self.assertEqual(self.answer('090A', '490A01' + '00' * 20)[0], 'none')

    def test_of_service_09_only_the_calibration_and_the_name_follow_and_never_the_vin(self):
        self.assertEqual(self.answer('0900', '4900FFFFFFFF')[0], '0904 090A')
        self.assertEqual(self.answer('0900', '490001' + '10000000')[0], '0904')
        self.assertEqual(self.answer('0900', '490040000000')[0], '')
        self.assertNotIn('0902', dm_pids.SERVICES)

    def test_whatever_looks_like_a_vin_is_not_kept(self):
        self.assertEqual(self.answer('090A', '490A01' + b'JS2ZC33S000000000'.ljust(20, b'\0').hex()), ('none', ''))


class RowTests(unittest.TestCase):
    def test_a_row_ends_with_its_last_value(self):
        cells = row({'load_pct': 35.3, 'fuel_level_pct': 50.2}, '0104:5A 012F:80')
        self.assertEqual(cells[0], '0104:5A 012F:80')
        self.assertEqual({name: cell for name, cell in zip(COLUMNS, cells) if cell != ''},
                         {'raw': '0104:5A 012F:80', 'load_pct': 35.3, 'fuel_level_pct': 50.2})
        self.assertEqual((cells[-1], row({}, '016A:00')), (50.2, ['016A:00']))
        self.assertLess(len(row({'load_pct': 1, 'fuel_rate_lph': 1})), 30)  # What comes most often is not far from the start.

    def test_what_holds_for_the_whole_connection(self):
        self.assertEqual(lasting({'load_pct': 1.0, 'fuel_type': 1, 'dtc_stored': 'none'}, '0104:5A 0151:01 03:00 014F:00000000'),
                         ({'fuel_type': 1, 'dtc_stored': 'none'}, '0151:01 03:00 014F:00000000'))

    def test_bytes_without_a_name_are_whole_numbers_of_up_to_six(self):
        self.assertEqual(undecoded('0104:5A 010100:00 014F:00000002 016A:0102030405 018C:' + '00' * 5 + '01' + '02' * 6 + '03 03:00'), {
            ('pid_4f', 'bytes/4'): 2, ('pid_6a', 'bytes/5'): 0x0102030405, ('pid_8c', 'bytes/6'): 1,
            ('pid_8c_6', 'bytes/6'): 0x020202020202, ('pid_8c_12', 'bytes/1'): 3})
        self.assertEqual(undecoded('0101:00076500 0102:0000 0141:00076500 03:00 0904:01'), {})

    def test_every_value_has_a_column_a_unit_and_a_name(self):
        self.assertEqual({part.name for parts in PARTS.values() for part in parts}, set(UNITS))
        self.assertEqual(set(COLUMNS), {'raw', *TEXTS, *UNITS})
        self.assertEqual(len(set(COLUMNS)), len(COLUMNS))
        self.assertTrue(all(value.unit and value.label and value.group in dm_pids.GROUPS for value in VALUES.values()))
        self.assertTrue(all(name.isascii() and ',' not in name for name in COLUMNS))
        self.assertEqual({pid for pid, every in EVERY.items() if every == ONCE},
                         {0x01, 0x02, 0x13, 0x1C, 0x1D, 0x41, 0x4F, 0x50, 0x51, 0x5F, 0x63, 0x64})

    def test_the_table_needs_neither_screen_nor_radio(self):
        code = 'import sys, dm_pids; sys.exit(any(name in sys.modules for name in ("pygame", "bleak", "dbus_fast", "dm_obd")))'
        self.assertEqual(subprocess.run([sys.executable, '-c', code]).returncode, 0)


if __name__ == '__main__':
    unittest.main()
