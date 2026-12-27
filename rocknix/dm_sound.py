# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Warning sounds (a camera ahead, a recording in trouble, heat): short tones synthesized once at start-up,
mixed by SDL on its own thread.

pygame.init() opens SDL's default audio output. On ROCKNIX that is PipeWire, which plays it through
the handheld's speaker (or headphones) at the system volume. Without an audio output the warnings
stay silent; nothing else changes.
"""
from array import array
import math

import pygame


LOOPED = ('tone', 'alarm')  # Continuous until stopped; the rest play once.
_LEVEL = 16000  # Of 32767: loud enough for a car, short of clipping; the system volume scales it.
_BEEP_HZ = 1760
_ALARM_HZ = 2200, 1650  # High–low, a tenth of a second each.
_CHIME_HZ = 1175  # A recording in trouble: a beep, then this lower note, once. Twice: paused. Never a camera's.
# Heat: up from that note to the beep, and again.
_BEEP_S, _GAP_S, _PART_S, _RAMP_S = .09, .07, .1, .005


def _tone(rate, hz, seconds):
    """Mono 16-bit sine from phase zero: a tenth of a second holds whole cycles of these pitches,
    so repeating it never clicks."""
    step, sin = math.tau * hz / rate, math.sin
    return array('h', [int(_LEVEL * sin(i * step)) for i in range(round(rate * seconds))])


def _beep(tone, rate):
    """The start of `tone`, faded in and out over 5 ms so it starts and ends without a click."""
    beep, ramp = tone[:round(rate * _BEEP_S)], round(rate * _RAMP_S)
    for i in range(ramp):
        beep[i] = beep[i] * i // ramp
        beep[-1 - i] = beep[-1 - i] * i // ramp
    return beep


class Speaker:
    """The warnings' own mixer channel: a new sound replaces the one playing."""

    def __init__(self) -> None:
        self._channel = self._sounds = None
        audio = pygame.mixer.get_init()
        if audio is None or audio[1] != -16:  # No output, or not the signed 16-bit samples built here.
            return
        rate, _, channels = audio
        tone = _tone(rate, _BEEP_HZ, _PART_S)
        beep = _beep(tone, rate)
        gap = array('h', bytes(2 * round(rate * _GAP_S)))
        low = _beep(_tone(rate, _CHIME_HZ, _PART_S), rate)
        mono = {'beep': beep, 'double': beep + gap + beep, 'low': low + gap + low,
                'tone': tone, 'alarm': _tone(rate, _ALARM_HZ[0], _PART_S) + _tone(rate, _ALARM_HZ[1], _PART_S),
                'chime': beep + gap + low, 'heat': low + gap + beep + gap + low + gap + beep}
        self._sounds = {}
        for name, samples in mono.items():
            frames = array('h', bytes(2 * len(samples) * channels))
            for channel in range(channels):
                frames[channel::channels] = samples
            self._sounds[name] = pygame.mixer.Sound(buffer=frames)
        pygame.mixer.set_reserved(1)  # Channel 0 is the warning's alone.
        self._channel = pygame.mixer.Channel(0)

    def play(self, sound: str) -> None:
        """Start 'beep', 'double', 'low', 'tone', 'alarm', 'chime' or 'heat', or 'stop' the channel. Returns at once."""
        if self._channel is None:
            return
        if sound == 'stop':
            self._channel.stop()
        else:
            self._channel.play(self._sounds[sound], loops=-1 if sound in LOOPED else 0)

    @property
    def ready(self) -> bool:
        """An audio output opened in the format the sounds are built in."""
        return self._channel is not None

    @property
    def busy(self) -> bool:
        return self._channel is not None and self._channel.get_busy()
