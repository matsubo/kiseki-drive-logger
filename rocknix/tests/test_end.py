# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""The words at the end of a recording: how far and how long, or only that it is kept."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from dm_open import NOTE
from open_drive import App, World


class EndTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.world = World()
        self.enterContext(redirect_stdout(io.StringIO()))

    def drive(self, app, seconds, speed=72.0):
        app.speed = speed
        app.frames(seconds)

    def end(self, app):
        app.hold()
        self.assertEqual(app.ui.notice.title, '記録を終了しました')
        return app.ui.notice.detail

    def test_it_says_how_far_and_how_long_without_the_pause_and_never_how_fast(self):
        with App(self.root, self.world) as app:
            app.hold()
            self.drive(app, 1501)  # 30 km.
            app.pause()
            self.drive(app, 600)
            app.pause()
            self.drive(app, 303)
            self.assertRegex(self.end(app), '^3[56]\\.\\d km・30分　保存しました$')
            app.hold()
            self.drive(app, 41)
            app.ui.units['speed'] = 'mph'
            self.assertRegex(self.end(app), '^2\\d{3} ft・4\\d秒　保存しました$')

    def test_every_file_of_the_recording_counts_and_none_of_the_one_before(self):
        with App(self.root, self.world) as app:
            app.hold()
            self.drive(app, 200)
            self.end(app)
            app.hold()
            for _ in range(3):
                self.drive(app, 501)
                app.ui.hub.split_log(app.ui.timer.course)  # As another course does.
            self.assertRegex(self.end(app), '^(29\\.\\d|30\\.0) km・2[45]分　')

    def test_an_app_started_anew_goes_on_with_what_it_had_noted(self):
        for note, words in ((None, '^約 2\\d\\.\\d km・2[01]分　保存しました$'),
                            (lambda note: note.pop('metres'), '^保存しました$')):  # The note of an older version.
            with App(self.root, self.world) as app:
                app.hold()
                self.drive(app, 1001)
                app.leave()
            if note:
                path = self.root / 'config' / NOTE
                kept = json.loads(path.read_text())
                note(kept)
                path.write_text(json.dumps(kept))
            self.world.pass_(1500)
            with App(self.root, self.world) as app:
                self.drive(app, 251)
                self.assertRegex(self.end(app), words)

    def test_without_a_distance_it_only_says_that_it_is_kept(self):
        with App(self.root, self.world) as app:
            app.hold()
            self.drive(app, 100, 0.0)
            self.assertEqual(self.end(app), '保存しました')
            app.hold()
            self.drive(app, 100)
            app.ui.hub.log.resumes += 1  # Card trouble: what was lost, nobody knows.
            self.assertEqual(self.end(app), '保存しました')
            app.hold()
            self.drive(app, 100)
            app.ui.stats.forget_live()
            self.drive(app, 100)
            self.assertEqual(self.end(app), '保存しました')


if __name__ == '__main__':
    unittest.main()
