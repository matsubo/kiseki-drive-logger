# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Native 640 × 480 display for GLT demo capture or an explicit read-only bench."""

import argparse
import os
import select
from pathlib import Path
from time import monotonic

from .display_idle import Inhibitor
from .ipc import CoreError, control, status
from .ui_model import Display


class Client:
    """Each exchange gets a new full view. Never replay an uncertain command."""

    def __init__(self, runtime, *, bench=False, station_fd=None, station_revision=None):
        self.runtime = runtime
        self.station_fd = station_fd
        self.station_revision = station_revision
        self.view = Display(bench=bench)
        self.next_poll = 0
        if bench:
            from ._receiver_ipc import bench_status
            self.read = bench_status
        else:
            self.read = status

    def refresh(self, request=None):
        if self.station_fd is not None and select.select([self.station_fd], [], [], 0)[0]:
            self.view.disconnect('station closed')
            self.view.exit = True
            return
        try:
            if request is None:
                state = self.read(self.runtime, timeout=.2)
            else:
                if self.view.bench:
                    raise CoreError('read only')
                action, revision, options = request
                state = control(self.runtime, action, revision, **options)
            if self.station_revision is not None and state.get('revision') != self.station_revision:
                self.view.disconnect('receiver changed')
                self.view.exit = True
                return
            self.view.update(state, monotonic())
        except CoreError as exc:
            self.view.disconnect(exc.reason)
            if request is not None:
                self.view.rejection = exc.reason
        self.next_poll = monotonic() + (.1 if self.view.state else .4)

    def step(self, buttons, events):
        due = monotonic() >= self.next_poll
        if due:
            self.refresh()
        for event in events:
            request = buttons.dispatch(self.view, event, monotonic())
            if self.view.exit:
                return
            if request:
                self.refresh(request)
        request = self.view.tick(monotonic())
        if request:
            self.refresh(request)
        return due or bool(events) or request is not None or self.view.held is not None


def main(*, station_fd=None, station_revision=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--runtime', type=Path, required=True, help='private socket directory')
    parser.add_argument('--bench', action='store_true', help='only the separate parked receiver, read only')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--fullscreen', action='store_true')
    output.add_argument('--snapshot', type=Path, help='render one frame to a new PNG without opening a window')
    args = parser.parse_args()
    if args.bench and args.snapshot:
        parser.error('snapshots are disabled on the bench')
    if station_fd is not None and (not args.bench or not station_revision):
        parser.error('station requires a pinned bench receiver')
    client = Client(args.runtime, bench=args.bench, station_fd=station_fd, station_revision=station_revision)
    _display(parser, client, fullscreen=args.fullscreen, snapshot=args.snapshot)


def _display(parser, client, *, fullscreen=False, snapshot=None):
    os.environ.setdefault('PYGAME_HIDE_SUPPORT_PROMPT', '1')
    try:
        import pygame as pg
    except ModuleNotFoundError:
        parser.exit(1, 'glt.ui requires pygame-ce==2.5.6 (see docs/native.md)\n')
    if not getattr(pg, 'IS_CE', False):
        parser.exit(1, 'Use pygame-ce, not pygame (see docs/native.md)\n')
    from .ui_sdl import Buttons, Instruments, controller

    pg.font.init()
    try:
        if snapshot:
            client.refresh()
            screen = pg.Surface((640, 480))
            Instruments(screen).draw(client.view, monotonic())
            try:
                fd = os.open(snapshot, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, 'wb') as output_file:
                    pg.image.save(screen, output_file, 'frame.png')
            except (OSError, pg.error):
                parser.exit(1, 'Cannot create a new snapshot file.\n')
            return
        pg.display.init()
        screen = pg.display.set_mode((640, 480), pg.FULLSCREEN if fullscreen else 0)
        pg.display.set_caption('キセキアプリ  /  ' + client.view.source)
        if pg.display.get_driver() != 'dummy':
            controller.init()
        clock, buttons, face = pg.time.Clock(), Buttons(), Instruments(screen)
        with Inhibitor() as power:
            while not client.view.exit:
                if client.step(buttons, pg.event.get()):
                    power.update(client.view)
                    face.draw(client.view, monotonic())
                    pg.display.flip()
                clock.tick(30)
    finally:
        pg.quit()


if __name__ == '__main__':
    main()
