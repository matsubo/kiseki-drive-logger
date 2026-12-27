# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The app's own screen, recorder and note under a clock of its own, frame by frame: in a test, or as a
process that is killed (python open_drive.py FOLDER, a plan of steps as JSON on stdin; see main())."""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

if __name__ == '__main__':
    here = Path(__file__).resolve().parent
    sys.path[:0] = [str(here.parent), str(here.parent.parent / 'src'), str(here)]

import pygame

from drive_mode_ui import DriveModeUI
from test_stats import frame


class World:
    """What the handheld and the world outside it know of the time (s)."""

    def __init__(self, now=1_798_000_000.0, uptime=100.0, boot='a' * 32, offset=0.0, synchronised=True):
        self.now, self.uptime, self.boot, self.offset, self.synchronised = now, uptime, boot, offset, synchronised

    def pass_(self, seconds):
        self.now += seconds
        self.uptime += seconds

    def reboot(self, gap, offset=0.0, synchronised=False):
        """Off for `gap` s; `offset`: how wrong its clock is after it."""
        self.now += gap
        self.uptime, self.boot = 20.0, chr(ord(self.boot[0]) + 1) * 32
        self.offset, self.synchronised = offset, synchronised


class App(ExitStack):
    """The app from its start to its end in `world`, its cards and settings in `root`."""

    def __init__(self, root, world, card=True):
        super().__init__()
        self.root, self.world, self.card = root, world, card
        self.logs, self.tow, self.sent, self.speed = root / 'card' / 'drive-logs', 1000, [], 0.0
        self.played = []
        self.logs.parent.mkdir(exist_ok=True)
        for name, value in {
                'time.monotonic': lambda: world.uptime, 'time.time': lambda: world.now + world.offset,
                'dm_recording.time': lambda: world.now + world.offset, 'dm_recording._elapsed': lambda: world.uptime,
                'dm_recording.monotonic': lambda: world.uptime, 'dm_live.monotonic': lambda: world.uptime,
                'dm_open._elapsed': lambda: world.uptime, 'drive_mode_ui._elapsed': lambda: world.uptime,
                'dm_open.boot': lambda: world.boot, 'dm_open.synchronised': lambda: world.synchronised,
                'drive_mode_ui.destination': self.destination}.items():
            self.enter_context(patch(name, value))
        with patch.dict(os.environ, SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy'):
            self.ui = DriveModeUI(windowed=True, config_dir=root / 'config')
        self.enter_context(patch.object(self.ui.speaker, 'play', self.played.append))
        self.callback(vars(self.ui).pop, 'display', None)
        self.callback(self.ui.history.close)
        self.callback(self.ui.hub.close)
        self.ui.hub.start()

    def destination(self, index):
        return (self.logs, None) if self.card and index in (0, 1) else (None, None)

    def frames(self, seconds, step=1.0, gps=True, obd=False, draw=False):
        """Time passes, with a sample of each input a step."""
        ui = self.ui
        for _ in range(round(seconds / step)):
            self.world.pass_(step)
            if not gps:
                ui.hub.emit({'racebox_connected': False, 'fix': 'NO FIX', 'speed_gnss': None, 'utc': None})
            self.sample(gps, obd)
            if draw or not len(self.sent) % 50:
                ui.render()

    def sample(self, gps=False, obd=False):
        """A sample of each input now, and a frame."""
        ui, world = self.ui, self.world
        self.tow = 1000 + round(world.uptime * 1000)
        if gps:
            ui.hub.emit(frame(self.tow % 604_800_000, self.speed, datetime.fromtimestamp(world.now, timezone.utc)))
        if obd:
            ui.hub.emit(dict(obd_connected=True, speed_obd=self.speed, obd_multi=None, obd_support=None,
                             rpm=None, coolant_c=None, oil_c=None, baro_kpa=None, map_kpa=None, intake_c=None,
                             throttle_pct=None, voltage_v=None), 'speed_obd')
        if ui.hub.log.enabled and not ui.open.paused and (gps or obd):
            self.sent.append(world.now)
        self.settle()
        ui.update()

    def settle(self):
        """The writer has taken everything (its clock is ours, its thread is not)."""
        log = self.ui.hub.log
        end = time.perf_counter() + 5
        while log._pending.qsize() and log._worker.is_alive() and time.perf_counter() < end:
            time.sleep(0)

    def hold(self):
        """L2+R2 for a second to start, or for three to the end."""
        self.ui._hold_record() if self.ui.phase == 'stopped' else self.ui._hold_end()
        self.ui.render()

    def pause(self):
        """L2+R2 for a second while it is on: it pauses, or goes on."""
        self.ui._hold_record()
        self.ui.render()

    def leave(self):
        """Its end without a stop: the window closed, SIGTERM. As run() ends."""
        ui = self.ui
        ui.hub.close()
        if ui.open.id is not None:
            ui.open.refresh(ui.hub.log.last_at, ui.true_utc)
            ui.open.save()

    def sessions(self):
        """{recording: its session ID or None}, oldest first."""
        return {path.name: path.with_suffix('.session').read_text() if path.with_suffix('.session').exists() else None
                for path in sorted(self.logs.glob('racebox-????????-??????-????????.csv'))}


def main():
    """Steps: ['hold'], ['pause'] (also to go on), ['drive', s], ['rest', s], ['course'], ['quit'] (START, A), ['leave'], ['kill']. A line of
    JSON after each."""
    plan = json.load(sys.stdin)
    world = World(**plan['world'])
    out = os.fdopen(os.dup(1), 'w')
    os.dup2(2, 1)  # app.log's lines apart.
    app = App(Path(sys.argv[1]), world)
    ui = app.ui
    def say():
        print(json.dumps({'world': vars(world), 'id': ui.open.id, 'enabled': ui.hub.log.enabled, 'sent': app.sent,
                          'phase': ui.phase, 'notice': ui.notice and ui.notice.title, 'seconds': ui.open.seconds}), file=out, flush=True)
        app.sent.clear()

    ui.render()
    say()
    for step, *args in plan['steps']:
        if step == 'hold':
            app.hold()
        elif step == 'pause':
            app.pause()
        elif step == 'drive':
            app.speed = 80.0
            app.frames(*args, step=2.0, obd=True)
        elif step == 'rest':
            app.speed = 0.0
            app.frames(20, step=2.0, obd=True)
            for _ in range(int(args[0] - 20) // 30):  # The engine off: nothing at all comes.
                world.pass_(30)
                ui.hub.emit({'racebox_connected': False, 'fix': 'NO FIX', 'speed_gnss': None, 'utc': None})
                ui.hub.emit(dict.fromkeys(('rpm', 'speed_obd'), None) | {'obd_connected': False})
                ui.update()
                ui.render()
        elif step == 'course':
            ui.hub.split_log(ui.timer.course)
        elif step == 'quit':
            ui.act('START')
            world.pass_(1)
            ui.act('A')
        elif step == 'leave':
            app.leave()
        elif step == 'kill':
            say()
            os._exit(9)
        say()
    pygame.quit()
    os._exit(0)


if __name__ == '__main__':
    main()
