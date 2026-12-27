# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import unittest

from glt.ui_model import Display, delta_time, lap_time


def snapshot(**changes):
    return dict({
        'version': 1, 'source': 'DEMO', 'seq': 10, 't_ms': 1000, 'revision': 'capture-1',
        'mode': 'STREET', 'motion': 'moving', 'parked': False, 'privacy': False,
        'can_confirm': False, 'setup_allowed': False, 'recording': True, 'reason': None,
        'storage_error': None, 'session_id': 'run-1', 'preset': 'ECO', 'gps_hz': 1,
        'vehicle_confirmed': True, 'shift_rpm': 5600, 'stale': False,
        'gps_received': 25, 'gps_selected': 1, 'last_committed_seq': 9,
        'values': {'speed_kmh': 70, 'gps_kmh': 70, 'obd_kmh': 69, 'rpm': 5700,
                   'gear': 2, 'coolant_c': 82, 'oil_c': 74, 'volts': 13.8},
    }, **changes)


class DisplayTests(unittest.TestCase):
    def setUp(self):
        self.ui = Display()
        self.ui.update(snapshot(), 0)

    def keys(self, *names):
        for name in names:
            self.assertIsNone(self.ui.press(name, 0), name)
            self.ui.release(name)

    def test_timer_display_rounds_before_minute_carry_and_preserves_delta_sign(self):
        self.assertEqual(lap_time(59_999_500_000), '1:00.000')
        self.assertEqual(lap_time(None), '--')
        self.assertEqual(delta_time(1_011_000_000), '+1.011')
        self.assertEqual(delta_time(-5_500_000), '-0.006')
        self.assertEqual(delta_time(None), '--')

    def test_only_confirmed_pair_opens_timer_and_a_new_lap_clears_splits(self):
        first = dict(source='synthetic-pair', state='hold', lap=3, elapsed_ns=70_415_000_000,
                     splits_ns=[22_000_000_000, 44_000_000_000, 70_415_000_000])
        self.ui.update(snapshot(mode='CIRCUIT', replay_pair=True, timing=first), .1)
        self.assertEqual((self.ui.mode, self.ui.page), ('CIRCUIT', 'Lap Timer'))
        self.assertEqual(self.ui.timing['lap'], 3)
        self.keys('right')
        self.assertEqual(self.ui.page, 'Sector')
        following = dict(first, state='running', lap=4, elapsed_ns=0, splits_ns=[None] * 3)
        self.ui.update(snapshot(mode='CIRCUIT', replay_pair=True, timing=following, t_ms=1100), .2)
        self.assertEqual(self.ui.timing['splits_ns'], [None, None, None])
        self.assertEqual(self.ui.page, 'Sector')
        self.ui.disconnect('timeout')
        self.assertFalse(self.ui.timing)
        self.ui.update(snapshot(mode='CIRCUIT', timing=first), .4)
        self.assertFalse(self.ui.timing)
        self.assertNotIn('Lap Timer', self.ui.panels['CIRCUIT'])

    def test_playback_only_permits_supported_actions_and_hides_on_privacy(self):
        pair = snapshot(mode='CIRCUIT', replay_pair=True, can_confirm=True, parked=True)
        self.ui.update(pair, .1)
        self.assertEqual(self.ui.actions, ['stop', 'privacy'])
        self.ui.update(dict(pair, recording=False, reason='stopped'), .2)
        self.assertFalse(self.ui.rate_editable)
        self.assertNotIn('resume', self.ui.actions)
        self.ui.update(dict(pair, privacy=True, recording=False, reason='privacy'), .3)
        self.assertFalse(self.ui.timing)
        self.assertFalse(self.ui.actions)

    def test_bench_is_read_only_and_never_opens_pair_timing_or_demo(self):
        bench = Display(bench=True)
        bench.update(snapshot(), .1)
        self.assertEqual(bench.badge, 'OFFLINE')
        self.assertFalse(bench.values)
        data = snapshot(source='BENCH', values={'accel_x_g': -.352}, parked=True,
                        reasons={'gps_kmh': 'no_fix', 'obd_kmh': 'no_ecu'}, replay_pair=True)
        bench.update(data, .2)
        self.assertFalse(bench.actions)
        self.assertFalse(bench.trace)
        self.assertIsNone(bench.threshold)
        self.assertEqual(bench.sensor('IMU'), 'LIVE')
        self.assertEqual(bench.sensor('GPS'), 'NO FIX')
        self.assertEqual(bench.sensor('OBD'), 'NO ECU')
        self.assertNotIn('CIRCUIT', bench.panels)
        for key in ('x', 'y', 'a', 'l1', 'a'):
            self.assertIsNone(bench.press(key, .3))
            self.assertIsNone(bench.dialog)
        self.ui.update(data, .4)
        self.assertEqual(self.ui.badge, 'OFFLINE')
        self.assertFalse(self.ui.values)

    def test_browsing_and_cancel_do_not_change_the_capture_profile(self):
        self.keys('right', 'r1', 'right', 'l1')
        self.assertEqual((self.ui.mode, self.ui.page), ('STREET', 'Tachometer'))
        self.keys('select', 'r1', 'r1', 'b')
        self.assertEqual((self.ui.mode, self.ui.page), ('STREET', 'Tachometer'))
        self.keys('select', 'r1', 'a')
        self.assertEqual((self.ui.mode, self.ui.page), ('CIRCUIT', 'Session'))
        self.keys('l1', 'l1')
        self.assertEqual(self.ui.mode, 'SETTINGS')
        self.keys('r1')
        self.assertEqual(self.ui.page, 'Tachometer')
        self.assertEqual(self.ui.state['mode'], 'STREET')

    def test_missing_speed_is_not_zero_and_does_not_hide_fresh_obd(self):
        self.assertTrue(self.ui.shift)
        self.assertEqual(self.ui.values['gear'], 2)
        self.ui.update(snapshot(stale=True, values={'coolant_c': 88}, t_ms=1300), .3)
        self.assertIsNone(self.ui.values.get('speed_kmh'))
        self.assertFalse(self.ui.shift)
        self.assertEqual(self.ui.values['coolant_c'], 88)
        self.assertEqual(self.ui.sensor('GPS'), 'NO DATA')
        self.assertEqual(self.ui.sensor('OBD'), 'LIVE')
        self.ui.update(snapshot(values={'gps_kmh': 0, 'speed_kmh': 0}, t_ms=1400), .4)
        self.assertEqual(self.ui.sensor('GPS'), 'LIVE')
        self.assertEqual(self.ui.sensor('OBD'), 'NO DATA')
        self.assertEqual(self.ui.values['speed_kmh'], 0)

    def test_unconfirmed_vehicle_never_shows_gear_or_shift_advice(self):
        self.ui.update(snapshot(vehicle_confirmed=False), .1)
        self.assertIsNone(self.ui.gear)
        self.assertIsNone(self.ui.threshold)
        self.assertFalse(self.ui.shift)

    def test_disconnect_privacy_and_session_boundaries_forget_previous_traces(self):
        self.ui.update(snapshot(seq=12, t_ms=1200), .2)
        self.assertEqual([frame['t_ms'] for frame in self.ui.trace], [1000, 1200])
        self.keys('x', 'a')
        self.ui.press('a', .2)
        self.ui.disconnect('unavailable')
        self.assertIsNone(self.ui.tick(1.2))
        self.assertFalse(self.ui.values)
        self.assertFalse(self.ui.trace)
        self.assertEqual(self.ui.badge, 'OFFLINE')
        self.ui.update(snapshot(revision='new', t_ms=10), 1.3)
        self.assertEqual(self.ui.badge, 'REC')
        self.assertIsNone(self.ui.tick(2))
        self.ui.update(snapshot(revision='new2', session_id='run-2', t_ms=300), 2.1)
        self.assertEqual([frame['t_ms'] for frame in self.ui.trace], [300])
        self.ui.update(snapshot(revision='private', reason='privacy', privacy=True,
                                recording=False, values={}, t_ms=400), 2.2)
        self.assertFalse(self.ui.trace)
        self.assertFalse(self.ui.values)
        self.assertEqual(self.ui.badge, 'PRIVATE')

    def test_repeated_snapshot_expires_until_heartbeat_advances(self):
        self.ui.update(snapshot(), .4)
        self.ui.update(snapshot(), .6)
        self.assertEqual(self.ui.badge, 'OFFLINE')
        self.assertFalse(self.ui.values)
        self.ui.update(snapshot(), .7)
        self.assertFalse(self.ui.values)
        self.ui.update(snapshot(seq=11, t_ms=1040), .8)
        self.assertEqual(self.ui.badge, 'REC')

    def test_storage_failure_removes_record_indicator_but_not_live_gauges(self):
        self.ui.update(snapshot(recording=False, reason='storage', storage_error='space'), .1)
        self.assertEqual(self.ui.badge, 'SD ERR')
        self.assertEqual(self.ui.values['rpm'], 5700)
        self.assertIn('SPACE', self.ui.notice)
        self.keys('select', 'down')
        self.assertEqual(self.ui.badge, 'SD ERR')

    def test_manual_storage_revalidation_requires_real_parked_status(self):
        lost = snapshot(recording=False, storage_error='missing', reason='storage')
        self.ui.update(lost, .1)
        self.assertNotIn('resume', self.ui.actions)
        self.ui.update(dict(lost, parked=True, motion='parked'), .2)
        self.keys('x')
        self.assertEqual(self.ui.press('a', .3), ('resume', 'capture-1', {}))

    def test_privacy_before_first_signal_does_not_offer_initial_setup(self):
        self.ui.update(snapshot(privacy=True, can_confirm=True, reason='privacy',
                                recording=False, values={}, stale=True, motion='unknown'), .1)
        self.assertFalse(self.ui.actions)
        self.ui.update(snapshot(privacy=True, parked=True, reason='privacy',
                                recording=False, values={}, stale=True, motion='parked'), .2)
        self.assertEqual(self.ui.actions, ['resume'])

    def test_scrub_history_resets_when_switching_pages_or_leaving_buffer(self):
        self.ui.update(snapshot(seq=35, t_ms=2000), .1)
        self.keys('r1', 'r1', 'r1', 'earlier')
        self.assertEqual(self.ui.cursor, 1500)
        self.keys('later')
        self.assertIsNone(self.ui.cursor)
        self.keys('earlier', 'right')
        self.assertIsNone(self.ui.cursor)
        self.keys('left', 'earlier')
        self.ui.update(snapshot(seq=360, t_ms=15000), .2)
        self.assertIsNone(self.ui.cursor)
        self.assertEqual([frame['t_ms'] for frame in self.ui.trace], [15000])

    def test_release_and_cancel_do_not_submit_even_when_the_hold_expires(self):
        for path in [('x', 'a'), ('y',)]:
            self.keys(*path)
            self.ui.press('a', 0)
            self.ui.update(snapshot(t_ms=1700), .7)
            self.assertIsNone(self.ui.tick(.799))
            self.ui.release('a')
            self.assertIsNone(self.ui.tick(.9))
            self.ui.press('a', 1)
            self.keys('b')
            self.ui.update(snapshot(t_ms=2800), 1.8)
            self.assertIsNone(self.ui.tick(2))
            self.assertIsNone(self.ui.dialog)

    def test_motion_permits_one_confirmed_stop_or_privacy_using_displayed_revision(self):
        for path, action in [(('x', 'a'), 'stop'), (('y',), 'privacy')]:
            self.keys(*path)
            self.assertIsNone(self.ui.press('a', 0))
            self.ui.update(snapshot(t_ms=1750, seq=28), .75)
            self.assertEqual(self.ui.tick(.81), (action, 'capture-1', {'confirm': True}))
            self.assertIsNone(self.ui.tick(.9))
            self.ui.release('a')

    def test_changed_revision_or_lost_focus_disarms_hold(self):
        self.keys('x', 'a')
        self.ui.press('a', 0)
        self.ui.update(snapshot(revision='capture-2', session_id='run-2'), .4)
        self.assertIsNone(self.ui.tick(.9))
        self.keys('y')
        self.ui.press('a', 1)
        self.ui.cancel()
        self.assertIsNone(self.ui.tick(2))

    def test_initial_confirmation_is_not_a_resume_and_expires_on_first_speed(self):
        waiting = snapshot(reason='waiting', motion='unknown', recording=False, values={},
                           stale=True, can_confirm=True, session_id=None)
        self.ui.update(waiting, .1)
        self.keys('x')
        self.assertEqual(self.ui.press('a', .2), ('confirm-parked', 'capture-1', {'confirm': True}))
        self.ui.update(waiting, .3)
        self.keys('x')
        self.ui.update(snapshot(), .4)
        self.assertIsNone(self.ui.press('a', .5))
        self.assertNotEqual(self.ui.dialog, 'stop')

    def test_resume_and_rate_edit_require_parked_not_setup_permission(self):
        stopped = snapshot(recording=False, reason='stopped', setup_allowed=True)
        self.ui.update(stopped, .1)
        self.keys('l1', 'a')
        self.assertIsNone(self.ui.dialog)
        self.ui.update(dict(stopped, parked=True, motion='parked'), .2)
        self.keys('a', 'right', 'b', 'a', 'right')
        self.assertEqual(self.ui.press('a', .3), ('rate', 'capture-1', {'gps_hz': 5}))
        self.keys('x')
        self.assertEqual(self.ui.press('a', .4), ('resume', 'capture-1', {}))
        self.keys('a', 'right')
        self.ui.update(dict(stopped, t_ms=1500), .5)
        self.assertIsNone(self.ui.press('a', .6))
        self.assertIsNone(self.ui.dialog)
