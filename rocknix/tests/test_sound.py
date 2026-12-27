# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The camera warning's sounds, through SDL's dummy audio output."""
from array import array
import os
import time
import unittest
from unittest.mock import patch

import pygame

from dm_sound import LOOPED, Speaker


class SpeakerTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, SDL_AUDIODRIVER='dummy'):
            pygame.mixer.init(44100, -16, 2)
        self.addCleanup(pygame.mixer.quit)
        self.speaker = Speaker()

    def samples(self, sound):
        """The first channel of a synthesized sound."""
        return array('h', self.speaker._sounds[sound].get_raw())[::2]

    def test_sounds_play_on_the_mixer_thread_and_never_hold_up_a_frame(self):
        for sound in ('beep', 'double', 'low', 'tone', 'alarm', 'chime', 'heat'):
            with self.subTest(sound):
                began = time.perf_counter()
                self.speaker.play(sound)
                self.assertLess(time.perf_counter() - began, 1 / 30)
                self.assertTrue(self.speaker.busy)  # Still sounding after the call returned.
                self.speaker.play('stop')
                self.assertFalse(self.speaker.busy)  # Silent at once.
        self.speaker.play('tone')
        time.sleep(.3)  # Three times the tone's own length.
        self.assertTrue(self.speaker.busy)
        self.speaker.play('beep')  # The warning's channel: a beep replaces the tone.
        time.sleep(.3)
        self.assertFalse(self.speaker.busy)

    def test_continuous_sounds_repeat_without_a_click(self):
        for sound in LOOPED:
            with self.subTest(sound):
                wave = self.samples(sound)
                steepest = max(abs(b - a) for a, b in zip(wave, wave[1:]))
                self.assertLessEqual(abs(wave[0] - wave[-1]), steepest)

    def test_beeps_fade_in_and_out_and_the_double_beep_pauses_between_two(self):
        beep, double = self.samples('beep'), self.samples('double')
        self.assertAlmostEqual(len(beep) / 44100, .09, delta=.001)
        self.assertLess(max(map(abs, beep[:20] + beep[-20:])), 2000)
        self.assertGreater(max(beep), 15000)
        gap = double[len(beep):-len(beep)]
        self.assertAlmostEqual(len(gap) / 44100, .07, delta=.001)
        self.assertEqual(set(gap), {0})

    def test_the_recording_chime_falls_where_the_camera_double_beep_stays_on_one_pitch(self):
        # Heard without looking: a recording that lost its position or card is not a camera ahead.
        beep, chime = self.samples('beep'), self.samples('chime')

        def crossings(wave):
            return sum((a < 0) != (b < 0) for a, b in zip(wave, wave[1:]))

        first, second = chime[:len(beep)], chime[-len(beep):]
        self.assertGreater(crossings(first), 1.3 * crossings(second))  # High, then low.
        self.assertAlmostEqual(crossings(first), crossings(beep), delta=4)
        for note in (first, second):
            self.assertLess(max(map(abs, note[:20] + note[-20:])), 2000)  # Faded: no click.
        self.assertNotIn('chime', LOOPED)

    def test_the_heat_warning_rises_and_ends_by_itself(self):
        beep, heat = self.samples('beep'), self.samples('heat')

        def crossings(wave):
            return sum((a < 0) != (b < 0) for a, b in zip(wave, wave[1:]))

        self.assertGreater(crossings(heat[-len(beep):]), 1.3 * crossings(heat[:len(beep)]))  # Not the chime.
        self.assertLess(len(heat) / 44100, 1)
        self.assertNotIn('heat', LOOPED)

    def test_without_an_audio_output_the_warning_is_silent(self):
        pygame.mixer.quit()
        speaker = Speaker()
        speaker.play('alarm')
        self.assertFalse(speaker.busy)
