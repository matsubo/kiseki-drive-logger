# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""start.sh with stand-ins for the releases: a trial, the way back, and the power gone at every write."""

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from cuts import Recorder
import deploy  # noqa: F401 - puts rocknix on the path.
import dm_device
import dm_install
from dm_release import APP, ENTRY, FOLDER, MANIFEST, NONE, Home, Package


OLD, NEW, OLDER = 'a' * 64, 'b' * 64, 'c' * 64
HERE = Path(__file__).resolve().parent
# What a release does when it is started. $1: its name.
GOOD = 'echo "$name" >"$KISEKI_HOME/started"'
CRASHES = 'exit 1'
HANGS = 'trap "" TERM; while :; do /bin/sleep 1; done'


def release(home, digest, body, runtime=None):
    folder = home / 'releases' / digest
    for name in APP:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text('')
    (folder / 'KISEKI.sh').write_text(f'name={digest}\necho "$name" >>"${{KISEKI_HOME%/*}}/runs"\n{body}\n')
    if runtime is not None:
        (home / 'runtimes').mkdir(exist_ok=True)
        (home / f'runtimes/{sha256(runtime).hexdigest()}.squashfs').write_bytes(runtime)
        (folder / 'runtime').write_text(f'{sha256(runtime).hexdigest()} {len(runtime)}\n')
    names = [*APP, *(['runtime'] if runtime is not None else [])]
    (folder / MANIFEST).write_text(''.join(f'{sha256((folder / name).read_bytes()).hexdigest()}  {name}\n' for name in names))
    return folder


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.stub('sleep', 'exec /bin/sleep .02')  # The same steps, sooner.
        if sys.platform == 'darwin':  # Tools of the handheld that a Mac has not, or not so.
            self.stub('flock', 'exit 0')
            self.stub('sha256sum', 'exec shasum -a 256 "$@"')
        self.home = self.make(self.root / 'card')

    def make(self, card):
        home = card / 'kiseki'
        home.mkdir(mode=0o700, parents=True)
        (home / 'releases').mkdir(mode=0o700)
        (home / 'start.sh').write_text(self.script())
        release(home, OLD, GOOD)
        for before in (NONE, OLDER):  # Both slots in use, as after the first update.
            Home(home).save(now=OLD, before=before)
        for name, data in (('settings.json', b'{"units": 1}\n'), ('drive-logs/run.csv', b'rows\n' * 50)):
            (card / name).parent.mkdir(exist_ok=True)
            (card / name).write_bytes(data)
        return home

    def script(self):
        text = (HERE / 'start.sh').read_text()
        path = 'export PATH=/usr/bin:/bin'
        self.assertIn(path, text)
        return text.replace(path, f'export PATH={self.bin}:/usr/bin:/bin')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/bash\n{body}\n')
        path.chmod(0o700)

    def runs(self, home):
        path = home.parent / 'runs'
        return path.read_text().split() if path.exists() else []

    def start(self, home=None, code=0):
        home = home or self.home
        result = subprocess.run(['bash', home / 'start.sh'], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual([line for line in result.stderr.splitlines() if 'Killed' not in line], [])
        return self.runs(home)

    def state(self, home=None):
        state = Home(home or self.home).state
        return state.now, state.before, state.trial, state.how, state.about

    def kept(self, card):
        """Settings and recordings, byte for byte."""
        self.assertEqual((card / 'settings.json').read_bytes(), b'{"units": 1}\n')
        self.assertEqual((card / 'drive-logs/run.csv').read_bytes(), b'rows\n' * 50)


class Trials(Sandbox):
    def test_without_a_trial_the_running_release_starts_once_and_nothing_is_written(self):
        before = {path: path.read_bytes() for path in self.home.glob('version.*')}
        self.assertEqual(self.start(), [OLD])
        self.assertEqual({path: path.read_bytes() for path in self.home.glob('version.*')}, before)

    def damaged(self, body=CRASHES, older=GOOD, runtime=b'an image'):
        """The running release does not draw any more. The one before is on the card."""
        release(self.home, OLD, body)
        return release(self.home, OLDER, older, runtime)

    def test_the_running_one_that_ends_twice_before_it_draws_gives_way_to_the_one_before(self):
        folder = self.damaged()
        self.assertEqual(self.start(), [OLD, OLD, OLDER])
        self.assertEqual(self.state(), (OLDER, NONE, NONE, 'failed', OLD))  # As the screen tells it.
        self.assertEqual(self.start()[3:], [OLDER])
        self.assertEqual(self.state(), (OLDER, NONE, NONE, 'failed', OLD))
        self.kept(self.home.parent)
        self.assertTrue(folder.exists())

    def test_without_a_whole_one_before_the_running_one_stays(self):
        for lost in ('src/glt/__init__.py', 'runtime', 'the image'):
            with self.subTest(lost):
                folder = self.damaged()
                path = next((self.home / 'runtimes').iterdir()) if lost == 'the image' else folder / lost
                path.write_bytes(b'cut')
                Home(self.home).save(now=OLD, before=OLDER)
                before = len(self.runs(self.home))
                self.assertEqual(self.start(code=1)[before:], [OLD, OLD])
                self.assertEqual(self.state()[:3], (OLD, OLDER, NONE))

    def test_if_the_one_before_does_not_draw_either_the_running_one_stays(self):
        self.damaged(older=CRASHES)
        self.assertEqual(self.start(code=1), [OLD, OLD, OLDER, OLDER, OLD])
        self.assertEqual(self.state(), (OLD, OLDER, NONE, 'failed', OLDER))

    def test_one_that_drew_was_quit_or_runs_already_never_gives_way(self):
        for body, code, runs in ((f'{GOOD}; exit 1', 1, 1), ('exit 0', 0, 1), ('exit 75', 75, 1),
                                 ('[ -e "$KISEKI_HOME/../once" ] || { touch "$KISEKI_HOME/../once"; exit 1; }; ' + GOOD + '; exit 9', 9, 2)):
            with self.subTest(body):
                self.damaged(body)
                before = len(self.runs(self.home))
                self.assertEqual(self.start(code=code)[before:], [OLD] * runs)
                self.assertEqual(self.state()[:3], (OLD, OLDER, NONE))

    def test_the_apps_status_is_passed_on(self):
        release(self.home, OLD, f'{GOOD}; exit 3')
        self.assertEqual(self.start(code=3), [OLD])

    def test_a_release_that_starts_is_taken_and_the_one_before_is_remembered(self):
        release(self.home, NEW, GOOD)
        Home(self.home).begin(NEW)
        self.assertEqual(self.start(), [NEW])  # He quits it: no other start.
        self.assertEqual(self.state(), (NEW, OLD, NONE, 'ok', NEW))
        self.assertEqual(Home(self.home).before(), OLD)
        numbers = [int((self.home / name).read_text().split()[0]) for name in ('version.1', 'version.2')]
        self.assertEqual(abs(numbers[0] - numbers[1]), 1)  # In turn: the other is always the last but one.
        self.assertEqual(self.start()[1:], [NEW])
        Home(self.home).begin(OLD)  # And back again, by the same way.
        self.assertEqual(self.start()[2:], [OLD])
        self.assertEqual(self.state(), (OLD, NEW, NONE, 'ok', OLD))
        self.kept(self.home.parent)

    def test_the_app_asks_for_the_update_as_it_ends(self):
        release(self.home, NEW, GOOD)
        release(self.home, OLD, f'{sys.executable} -c "import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; '
                                f'import dm_release; dm_release.Home(Path(sys.argv[2])).begin(sys.argv[3])" '
                                f'{HERE.parents[1] / "rocknix"} "$KISEKI_HOME" {NEW}')
        self.assertEqual(self.start(), [OLD, NEW])
        self.assertEqual(self.state()[0], NEW)

    def test_one_that_ends_twice_without_a_word_is_given_up(self):
        release(self.home, NEW, CRASHES)
        Home(self.home).begin(NEW)
        self.assertEqual(self.start(), [NEW, NEW, OLD])
        self.assertEqual(self.state(), (OLD, OLDER, NONE, 'failed', NEW))
        self.kept(self.home.parent)

    def test_one_that_starts_the_second_time_is_taken(self):
        release(self.home, NEW, f'[ -e "$KISEKI_HOME/../once" ] || {{ touch "$KISEKI_HOME/../once"; exit 1; }}; {GOOD}')
        Home(self.home).begin(NEW)
        self.assertEqual(self.start(), [NEW, NEW])
        self.assertEqual(self.state()[0], NEW)

    def test_one_that_hangs_is_ended_with_all_that_it_started(self):
        release(self.home, NEW, f'( {HANGS} ) & echo $! >"$KISEKI_HOME/../child"; {HANGS}')
        Home(self.home).begin(NEW)
        self.assertEqual(self.start(), [NEW, OLD])  # No second 90 s of nothing.
        self.assertEqual(self.state(), (OLD, OLDER, NONE, 'hung', NEW))
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.root / 'card/child').read_text()), 0)

    def test_the_word_of_another_release_does_not_count(self):
        release(self.home, NEW, f'echo {OLDER} >"$KISEKI_HOME/started"; exit 0')
        (self.home / 'started').write_text(NEW + '\n')  # Left from an earlier trial of the same one.
        Home(self.home).begin(NEW)
        self.assertEqual(self.start(), [NEW, NEW, OLD])

    def test_a_trial_that_is_not_on_the_card_runs_the_release_before(self):
        release(self.home, NEW, GOOD)
        Home(self.home).begin(NEW)
        shutil.rmtree(self.home / 'releases' / NEW)
        self.assertEqual(self.start(), [OLD])
        self.assertEqual(self.state()[2:4], (NONE, 'failed'))

    def test_a_card_that_takes_no_change_starts_nothing_new_and_no_release_twice(self):
        release(self.home, NEW, GOOD)
        Home(self.home).begin(NEW)
        self.stub('sync', 'exit 1')  # The count of starts cannot be kept.
        self.assertEqual(self.start(), [OLD])  # He quits it, and it does not come back.

    def test_either_file_alone_is_enough(self):
        for lost in ('version.1', 'version.2'):
            for data in (b'', b'\0' * 512, b'garbage\n', None):
                with self.subTest(lost=lost, data=data):
                    home = self.root / f'card-{lost}-{data and len(data)}'
                    shutil.copytree(self.home.parent, home, symlinks=True)
                    path = home / 'kiseki' / lost
                    path.unlink() if data is None else path.write_bytes(data)
                    self.assertEqual(self.start(home / 'kiseki'), [OLD])
                    self.assertEqual(Home(home / 'kiseki').state.now, OLD)

    def test_sigterm_ends_the_app_and_starts_nothing(self):
        for trial in (False, True):
            with self.subTest(trial=trial):
                body = 'trap "exit 0" TERM; touch "$KISEKI_HOME/../up"; while :; do /bin/sleep .05; done'
                release(self.home, OLD, body)
                release(self.home, NEW, body)
                if trial:
                    Home(self.home).begin(NEW)
                (self.root / 'card/up').unlink(missing_ok=True)
                before = len(self.runs(self.home))
                starter = subprocess.Popen(['bash', self.home / 'start.sh'])
                deadline = time.monotonic() + 10
                while not (self.root / 'card/up').exists():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                starter.send_signal(signal.SIGTERM)
                self.assertEqual(starter.wait(timeout=10), 0)
                self.assertEqual(len(self.runs(self.home)), before + 1)

    @unittest.skipUnless(os.path.exists('/usr/bin/flock'), 'needs flock (the handheld has it)')
    def test_only_one_starter_runs_and_no_release_keeps_its_lock(self):
        release(self.home, OLD, '[ -e /dev/fd/5 ] && echo held >"$KISEKI_HOME/../lock"; touch "$KISEKI_HOME/../up"; /bin/sleep 1')
        first = subprocess.Popen(['bash', self.home / 'start.sh'])
        while not (self.root / 'card/up').exists():
            time.sleep(.02)
        self.assertEqual(subprocess.run(['bash', self.home / 'start.sh']).returncode, 1)
        first.wait(timeout=10)
        self.assertEqual(self.runs(self.home), [OLD])
        self.assertFalse((self.root / 'card/lock').exists())


class PowerCuts(Sandbox):
    """The power goes at every write of the starter and of the app. After each, the card is started again."""

    def setUp(self):
        super().setUp()
        (self.root / 'after').mkdir()

    def after(self, recorder, good):
        """Start every state: a whole release always runs, one that cannot start is given up, nothing stays behind."""
        count, card = 0, self.root / 'after'
        for op, home in recorder.states(card / 'kiseki'):
            count += 1
            with self.subTest(op=op):
                (card / 'runs').unlink(missing_ok=True)
                on_trial = Home(home).state.trial != NONE
                runs = self.start(home)
                now, before, trial, how, about = self.state(home)
                self.assertEqual((runs[-1], trial), (now, NONE))  # What runs last is what is selected.
                self.assertTrue(Home(home).whole(now))
                self.assertLessEqual(len(runs), 3)
                if not good:
                    self.assertEqual(now, OLD)
                    if on_trial:
                        self.assertIn((how, about), (('failed', NEW), ('hung', NEW)))
                elif on_trial:
                    self.assertIn((now, before, how), ((NEW, OLD, 'ok'), (OLD, OLDER, 'failed')))
                self.assertEqual(self.start(home), runs + [now])  # And it stays so.
        return count

    def trial(self, body, good):
        release(self.home, NEW, body)
        Home(self.home).begin(NEW)
        self.assertGreaterEqual(self.after(self.recorded(), good), 5)
        self.kept(self.home.parent)

    def recorded(self):
        """A start, with every write of it."""
        recorder = Recorder(self.home, self.root / 'copies')
        for tool in ('rm', 'sync'):  # All that start.sh changes goes by these and by one printf into a file.
            real = shutil.which(tool, path='/usr/bin:/bin:/sbin')
            self.stub(tool, f'exec {sys.executable} -B {HERE / "cuts.py"} {self.home} {self.root / "copies"} {real} '
                            f'{tool} "$@"')
        self.start()
        for tool in ('rm', 'sync'):
            (self.bin / tool).unlink()
        return recorder

    def test_during_a_trial_that_goes_well(self):
        self.trial(GOOD, True)

    def test_during_a_trial_that_crashes(self):
        self.trial(CRASHES, False)

    def test_during_a_trial_that_hangs(self):
        self.trial(HANGS, False)

    def test_on_the_way_from_a_damaged_one_to_the_one_before(self):
        release(self.home, OLDER, GOOD, b'an image')
        release(self.home, OLD, CRASHES)
        recorder = self.recorded()
        count = 0
        for op, home in recorder.states(self.root / 'after/kiseki'):
            count += 1
            with self.subTest(op=op):
                (home.parent / 'runs').unlink(missing_ok=True)
                self.assertEqual(self.start(home)[-1], OLDER)
                self.assertEqual(self.state(home), (OLDER, NONE, NONE, 'failed', OLD))
        self.assertGreater(count, 5)
        self.kept(self.home.parent)

    def test_as_the_app_hands_over(self):
        release(self.home, NEW, GOOD)
        recorder = Recorder(self.home, self.root / 'copies')
        with recorder.python():
            Home(self.home).begin(NEW)
        self.assertEqual(self.after(recorder, True), 3)  # Written, half of it, nothing of it.

    def test_as_a_damaged_release_is_mended_from_the_same_zip(self):
        """What a cut leaves is mended by the next start, and what was whole is never written."""
        image, target = b'an image' * 100, {'os': 'ROCKNIX', 'os_from': 1, 'device': 'one', 'cpu': 'aarch64'}
        body = f'name=$(basename "$(cd "${{BASH_SOURCE[0]%/*}}" && pwd)")\necho "$name" >>"${{KISEKI_HOME%/*}}/runs"\n{GOOD}\n'
        files = {name: body.encode() for name in APP} | {
            'start.sh': self.script().encode(), 'runtime': f'{sha256(image).hexdigest()} {len(image)}\n'.encode(),
            'targets.json': json.dumps([target]).encode(), 'rocknix/fonts/one.ttf': b'a face' * 50}
        folder = self.root / 'ports/kiseki'
        for name, data in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
        (folder / MANIFEST).write_text(''.join(f'{sha256(data).hexdigest()}  {name}\n' for name, data in files.items()))
        (folder / 'by-hand.squashfs').write_bytes(image)
        name = sha256((folder / MANIFEST).read_bytes()).hexdigest()

        def install(home):
            with patch.object(dm_device, 'identity', lambda: ('ROCKNIX', '1', 'one', 'aarch64')):
                dm_install.install(folder, home)

        shutil.rmtree(self.home)
        install(self.home)
        release, runtime = self.home / 'releases' / name, self.home / f'runtimes/{sha256(image).hexdigest()}.squashfs'
        whole = {path: path.stat().st_ino for path in release.rglob('*') if path.is_file()}
        for path, data in ((release / 'rocknix/drive_mode_ui.py', b''), (release / MANIFEST, b'cut'), (runtime, image[:90]),
                           (self.home / 'start.sh', b'\0' * 90)):
            path.write_bytes(data)
        shutil.rmtree(release / 'rocknix/fonts')
        recorder = Recorder(self.home, self.root / 'copies')
        with recorder.python():
            install(self.home)
        kept = {path for path, inode in whole.items() if path.stat().st_ino == inode}
        self.assertEqual(kept, {release / name for name in files} - {release / 'rocknix/drive_mode_ui.py', release / 'rocknix/fonts/one.ttf'})
        count = 0
        for op, home in [('whole', self.home), *recorder.states(self.root / 'after/kiseki')]:
            count += 1
            with self.subTest(op=op):
                install(home)
                (home.parent / 'runs').unlink(missing_ok=True)
                self.assertEqual(self.start(home), [name])
                for file, data in files.items():
                    self.assertEqual((home / 'releases' / name / file).read_bytes(), data)
                self.assertEqual((home / 'runtimes' / runtime.name).read_bytes(), image)
        self.assertGreater(count, 15)

    def test_as_a_release_is_unpacked(self):
        """The running one starts from every state, and the new one is taken from none before it is whole."""
        files = {name: f'name=$(basename "$(cd "${{BASH_SOURCE[0]%/*}}" && pwd)")\n{GOOD}\n'.encode() for name in APP}
        manifest = ''.join(f'{sha256(data).hexdigest()}  {name}\n' for name, data in files.items()).encode()
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as package:
            for name, data in ({FOLDER + name: data for name, data in files.items()} | {
                    FOLDER + MANIFEST: manifest, FOLDER + 'port.json': b'{}', ENTRY: b''}).items():
                package.writestr(name, data)
        recorder = Recorder(self.home, self.root / 'copies')
        with recorder.python():
            for _ in range(2):  # The second time over what did not start.
                Home(self.home).put(Package(out))
        name = Package(out).name
        self.assertGreater(recorder.count, 10)
        for op, home in recorder.states(self.root / 'after/kiseki'):
            with self.subTest(op=op):
                (home.parent / 'runs').unlink(missing_ok=True)
                self.assertEqual(self.start(home), [OLD])
                Home(home).put(Package(out))  # Again, over whatever the cut left.
                Home(home).begin(name)
                self.start(home)
                self.assertEqual(Home(home).state.now, name)


if __name__ == '__main__':
    unittest.main()
