# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Temporary synthetic card trees only. No access to SSH, Bluetooth or live records."""

import importlib.util
import os
from pathlib import Path
import re
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from cuts import Recorder
import deploy
from dm_release import APP, NONE
import target


class Packaging(unittest.TestCase):
    def test_reproducible_without_local_machine_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('rocknix/drive_mode_ui.py', 'src/glt/__init__.py', 'deploy/rocknix/KISEKI.sh',
                         'deploy/rocknix/start.sh', 'deploy/rocknix/runtime', 'deploy/rocknix/targets.json', 'rocknix/update-1.pem', 'rocknix/other.pem',
                         'LICENSE', 'NOTICE', 'rocknix/fonts/one.ttf', 'rocknix/courses.json', 'rocknix/devices.json',
                         'rocknix/settings.json', 'rocknix/tests/drive.py', 'rocknix/session.csv',
                         'rocknix/splash.png', 'rocknix/splash-update.png', 'rocknix/other.png',
                         *(f'deploy/rocknix/port/{name}' for name in ('KISEKI.sh', 'port.json', 'README.md', 'gameinfo.xml',
                                                                      'screenshot.png'))):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
            first = root / 'first.zip'
            digest = deploy.build(root, first)
            (root / 'rocknix/devices.json').write_bytes(b'changed private state')
            os.utime(root / 'LICENSE', (0, 0))
            self.assertEqual(digest, deploy.build(root, root / 'second.zip'))
            with zipfile.ZipFile(first) as package:
                self.assertEqual(set(package.namelist()), {'KISEKI.sh'} | {f'kiseki/{name}' for name in (
                    'KISEKI.sh', 'start.sh', 'runtime', 'targets.json', 'files.sha256', 'port.json', 'README.md', 'gameinfo.xml',
                    'screenshot.png', 'licenses/GPL-3.0.txt', 'licenses/NOTICE.txt', 'rocknix/drive_mode_ui.py', 'src/glt/__init__.py',
                    'rocknix/courses.json', 'rocknix/fonts/one.ttf', 'rocknix/splash.png', 'rocknix/splash-update.png',
                    'rocknix/update-1.pem', 'rocknix/__pycache__/drive_mode_ui.cpython-314.pyc',
                    'src/glt/__pycache__/__init__.cpython-314.pyc')})
            (root / 'rocknix/escaped.py').symlink_to(root / 'rocknix/devices.json')
            with self.assertRaises(ValueError):
                deploy.build(root, root / 'unsafe.zip')
            (root / 'rocknix/escaped.py').unlink()
            (root / 'rocknix/splash.png').unlink()
            with self.assertRaisesRegex(ValueError, 'splash.png'):
                deploy.build(root, root / 'blank.zip')

    def test_every_source_names_its_licence(self):
        for name, path in deploy.members(deploy.HERE.parents[1]):
            if name.endswith(('.py', '.sh', '.js', '.html')):
                self.assertIn('GPL-3.0-or-later', ''.join(path.read_text().splitlines()[:2]), name)

    def test_release_carries_the_opening_image(self):
        files = dict(deploy.members(deploy.HERE.parents[1]))
        for name in ('rocknix/splash.png', 'rocknix/splash-update.png'):
            with files[name].open('rb') as image:
                header = image.read(24)
            self.assertEqual(header[:8], b'\x89PNG\r\n\x1a\n')
            self.assertEqual(struct.unpack('>II', header[16:24]), (640, 480))

    def test_build_needs_the_handheld_python(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(deploy.sys, 'implementation', SimpleNamespace(cache_tag='cpython-313')), \
                self.assertRaisesRegex(ValueError, 'cpython-314'):
            deploy.build(deploy.HERE.parents[1], Path(folder) / 'release.zip')


class Launcher(unittest.TestCase):
    """KISEKI.sh itself, with the handheld's fixed paths pointed into a sandbox and stub programs."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name).resolve()
        (root / 'model').write_bytes(b'Anbernic RG40XX H\0')
        (root / 'release/rocknix').mkdir(parents=True)
        (root / 'release/rocknix/splash.png').write_bytes(b'image')
        (root / 'rfcomm').mkdir()
        (root / 'bin').mkdir()
        self.stub('flock', 'exit 0')  # Linux uses its own flock from /usr/bin first.
        self.stub('modprobe', f'echo "$*" > {root}/modprobe')
        # The app's side: is the viewer it was handed still up when Python starts? Then it says it has
        # ended the viewer itself, as the app's first frame does (this stub leaves it up).
        self.stub('python3', f'''
state=none; [ -n "$KISEKI_SPLASH_PID" ] && kill -0 "$KISEKI_SPLASH_PID" 2>/dev/null && state=up
echo "$state $KISEKI_SPLASH_PID" > {root}/python
[ -n "$KISEKI_SPLASH_FD" ] && echo >&"$KISEKI_SPLASH_FD"
exit 0''')
        script = (deploy.HERE / 'KISEKI.sh').read_text()
        for fixed, sandbox in (('/proc/device-tree/model', root / 'model'),
                               ('/run/kiseki-live.lock', root / 'lock'),
                               ('/sys/module/rfcomm', root / 'rfcomm'),
                               ('/usr/sbin/modprobe', root / 'bin/modprobe'),
                               ('sbin:/storage/.local/bin', f'sbin:{root}/bin'),
                               ('/usr/bin/swayimg', root / 'bin/swayimg'),
                               ('/storage/.config/kiseki/logs', root / 'logs'),
                               ('/run/kiseki-stop', root / 'stop'),
                               ('/dev/rfcomm0', root / 'rfcomm0'),
                               ('/usr/bin/python3', root / 'bin/python3')):
            self.assertIn(fixed, script)  # Never run against the real paths.
            script = script.replace(fixed, str(sandbox))
        self.script = root / 'release/KISEKI.sh'
        self.script.write_text(script)

    def stub(self, name, body):
        path = self.root / 'bin' / name
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o700)

    def launch(self):
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.root / 'python').read_text().split()

    def test_the_opening_image_is_up_before_python_starts(self):
        # Reports how it was started, then stays up like swayimg until something ends it.
        self.stub('swayimg', f'''
lock=free; [ -e /dev/fd/9 ] && lock=held
echo "$lock $*" > {self.root}/viewer.tmp && mv {self.root}/viewer.tmp {self.root}/viewer
exec sleep 30''')
        state, pid = self.launch()
        self.addCleanup(os.kill, int(pid), signal.SIGKILL)  # The app ends it; this stub app does not.
        self.assertEqual(state, 'up')
        report = self.root / 'viewer'
        deadline = time.monotonic() + 10
        while not report.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        lock, *args = report.read_text().split()
        self.assertEqual(args[-1], str(self.root / 'release/rocknix/splash.png'))
        self.assertIn('--fullscreen', args)
        self.assertEqual(lock, 'free', 'a viewer left behind must not block the next launch')

    def test_without_the_viewer_the_app_starts_all_the_same(self):
        self.assertEqual(self.launch(), ['none'])

    def viewer(self):
        """swayimg as a stand-in that reports its PID, then stays up until something ends it."""
        self.stub('swayimg', f'echo $$ > {self.root}/viewer.tmp && mv {self.root}/viewer.tmp {self.root}/viewer\n'
                             'exec sleep 30')

    def ended(self, timeout=5):
        """The viewer is gone (or never started) within `timeout`; one left up is killed here."""
        report = self.root / 'viewer'
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if report.exists():
                pid = int(report.read_text())
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return True
            time.sleep(.05)
        if report.exists():
            self.addCleanup(lambda: os.kill(int(report.read_text()), signal.SIGKILL))
            return False
        return True

    def test_rfcomm_failing_to_load_never_puts_the_image_up(self):
        (self.root / 'rfcomm').rmdir()
        self.stub('modprobe', 'exit 1')
        self.viewer()
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        time.sleep(.3)
        self.assertFalse((self.root / 'viewer').exists())
        self.assertFalse((self.root / 'python').exists())

    def test_rfcomm_is_loaded_when_missing(self):
        (self.root / 'rfcomm').rmdir()
        self.assertEqual(self.launch(), ['none'])
        self.assertEqual((self.root / 'modprobe').read_text().split(), ['rfcomm'])

    def test_an_app_that_fails_before_its_first_frame_takes_the_image_with_it(self):
        # As when pygame cannot be imported: Python exits without ending the viewer it was handed.
        self.stub('python3', 'exit 1')
        self.viewer()
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(self.ended(), 'the opening image stayed up over ROCKNIX')

    def test_a_viewer_the_app_said_it_ended_is_never_signalled_again(self):
        # The app ends and reaps the viewer at its first frame; its PID may then belong to anything.
        self.viewer()
        self.launch()
        self.assertFalse(self.ended(1), 'signalled after the app said it was done with it')

    def logged(self, expect, timeout=10, times=1):
        """{name: text} of the log folder once app.log holds `expect` `times` times (the logger writes on
        its own, after the launcher has moved on)."""
        folder = self.root / 'logs'
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (folder / 'app.log').exists() and (folder / 'app.log').read_text().count(expect) >= times:
                break
            time.sleep(.05)
        return {path.name: path.read_text() for path in sorted(folder.iterdir())}

    def test_the_apps_output_is_kept_on_tf1_for_its_owner_only(self):
        self.stub('python3', 'echo "out line"; echo "err line" >&2; exit 0')
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout + result.stderr, '')
        log = self.logged('err line')['app.log']
        self.assertRegex(log, r'(?m)^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d out line$')
        self.assertRegex(log, r'(?m)^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d err line$')
        self.assertEqual(stat.S_IMODE((self.root / 'logs').stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.root / 'logs/app.log').stat().st_mode), 0o600)

    def test_the_log_keeps_three_capped_generations(self):
        script = self.script
        self.assertIn('cap=1048576', script.read_text())
        script.write_text(script.read_text().replace('cap=1048576', 'cap=4096'))  # The same rule, sooner.
        self.stub('python3', 'i=0; while [ $i -lt 400 ]; do echo "line $i of the app'"'"'s diagnostics"; i=$((i+1)); done')
        result = subprocess.run(['bash', script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = self.logged('line 399 of')
        self.assertEqual(set(logs), {'app.log', 'app.log.1', 'app.log.2'})
        self.assertTrue(all(len(text.encode()) <= 4096 for text in logs.values()))
        self.assertTrue(logs['app.log'].endswith("line 399 of the app's diagnostics\n"))
        # The newest lines, oldest first across the generations; the oldest dropped.
        kept = [int(n) for n in re.findall(r' line (\d+) of', logs['app.log.2'] + logs['app.log.1'] + logs['app.log'])]
        self.assertEqual(kept, list(range(kept[0], 400)))
        self.assertGreater(kept[0], 0)

    def counted(self, body):
        """python3 that counts its starts in `runs`, then runs body ($n: this start, from 1)."""
        self.stub('python3', f'n=$(( $(cat {self.root}/runs 2>/dev/null || echo 0) + 1 )); echo $n > {self.root}/runs\n'
                             f'{body}')

    def test_a_crash_is_started_again_once_and_a_quit_never(self):
        for codes, starts, status in (('0', 1, 0), ('1 0', 2, 0), ('3 1', 2, 1), ('kill 0', 2, 0)):
            with self.subTest(codes=codes):
                (self.root / 'runs').unlink(missing_ok=True)
                self.counted(f'set -- {codes}; shift $((n - 1)); [ "$1" = kill ] && kill -KILL $$; exit ${{1:-0}}')
                result = subprocess.run(['bash', self.script], capture_output=True, text=True,
                                        timeout=30)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(int((self.root / 'runs').read_text()), starts)
        self.assertIn('kiseki: the app ended with status 137', self.logged('status 137')['app.log'])

    def test_under_the_starter_a_crash_is_started_again_from_the_first_frame_on(self):
        """At once after an update too: a recording goes on. Before that frame, start.sh counts the starts."""
        (self.root / 'release/rocknix/splash-update.png').write_bytes(b'image')
        started = self.root / 'started'
        for draws, leaves, starts in ((True, False, 2), (False, False, 1), (True, True, 1)):
            for trial in ('1', ''):
                with self.subTest(draws=draws, leaves=leaves, trial=trial):
                    for name in ('runs', 'trials', 'leaving'):
                        (self.root / name).unlink(missing_ok=True)
                    started.write_text('-\n')
                    self.counted(f'echo "$KISEKI_TRIAL." >> {self.root}/trials; {f"echo release > {started};" if draws else ""} '
                                 f'{f"touch {self.root}/leaving;" if leaves else ""} exit 3')
                    result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30,
                                            env={**os.environ, 'KISEKI_HOME': str(self.root), 'KISEKI_TRIAL': trial})
                    self.assertEqual((result.returncode, result.stderr), (3, ''))
                    self.assertEqual((self.root / 'trials').read_text().split(), [f'{trial}.', '.'][:starts])

    def test_a_crashed_app_starts_again_behind_the_image_with_the_launch_lock(self):
        # Each run's viewer stays up until something ends it; each run notes its viewer's PID.
        self.stub('swayimg', 'exec sleep 30')
        self.counted(f'''state=none; [ -n "$KISEKI_SPLASH_PID" ] && kill -0 "$KISEKI_SPLASH_PID" 2>/dev/null && state=up
lock=free; [ -e /dev/fd/9 ] && lock=held
echo "$state $lock $KISEKI_SPLASH_PID" >> {self.root}/python
[ $n = 1 ] && exit 1  # The first run crashes before its first frame: the viewer stays up.
echo >&"$KISEKI_SPLASH_FD"; kill -9 "$KISEKI_SPLASH_PID"; exit 0''')
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        runs = [line.split() for line in (self.root / 'python').read_text().splitlines()]
        self.assertEqual([run[:2] for run in runs], [['up', 'held'], ['up', 'held']])
        first = int(runs[0][2])
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(first, 0)
            except ProcessLookupError:
                break
            time.sleep(.05)
        else:
            os.kill(first, signal.SIGKILL)
            self.fail("the crashed run's image stayed up")

    def test_a_run_killed_mid_recording_is_relaunched_and_recovered_rows_intact(self):
        """SIGKILL while recording; KISEKI.sh starts the app again; recovery at start leaves the run as too
        recent; the pass RECOVER_AGAIN later closes it. The real SessionLog, AutoSender and recover(), with
        QUIET and RECOVER_AGAIN scaled from 120 s and 130 s to 15 s and 16 s: a busy machine takes seconds to relaunch."""
        rocknix = deploy.HERE.parents[1] / 'rocknix'
        (self.root / 'app.py').write_text(f'''
import os, signal, sys, time
from pathlib import Path
import dm_recording, dm_recovery, dm_web_auto
from dm_racebox import _Decoder
from test_racebox import MOVING
root = Path({str(self.root)!r})
logs = root / 'drive-logs'
if not (root / 'started').exists():
    (root / 'started').touch()
    dm_recording.SYNC_S = .05
    log = dm_recording.SessionLog(logs)
    log.start()
    frame = next(_Decoder().feed(MOVING))
    for i in range(50):
        log.append(dict(frame, itow_ms=frame['itow_ms'] + 40 * i))
    while log.path is None or log.path.read_text().count('\\n') < 51:
        time.sleep(.01)
    (root / 'at-kill').write_bytes(log.path.read_bytes())
    (root / 'killed').write_text(repr(time.time()))
    os.kill(os.getpid(), signal.SIGKILL)
(root / 'relaunched').write_text(repr(time.time()))
dm_recovery.QUIET, dm_web_auto.RECOVER_AGAIN = 15, 16
auto = dm_web_auto.AutoSender(root / 'config')
auto.cards = lambda: []
auto.update(None, logs, None, None)
start = time.monotonic()
auto.start()
while not any(logs.glob('*.closed')) and time.monotonic() < start + 40:
    time.sleep(.02)
(root / 'closed-after').write_text(repr(time.monotonic() - start))
auto.close()
''')
        self.stub('python3', f'PYTHONPATH={rocknix}:{rocknix.parent / "src"}:{rocknix / "tests"} '
                             f'exec {sys.executable} -B {self.root / "app.py"}')
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('the app ended with status 137', self.logged('status 137')['app.log'])
        relaunched = float((self.root / 'relaunched').read_text()) - float((self.root / 'killed').read_text())
        self.assertLess(relaunched, 15)  # Inside QUIET: the start-up pass cannot take it.
        self.assertGreaterEqual(float((self.root / 'closed-after').read_text()), 16 - .5)  # The later pass did.
        path, = (self.root / 'drive-logs').glob('*.closed')
        self.assertTrue(path.with_suffix('.recovered').exists())
        self.assertEqual(path.with_suffix('.csv').read_bytes(), (self.root / 'at-kill').read_bytes())
        self.assertEqual(path.with_suffix('.csv').read_text().count('\n'), 51)  # Header and every row.

    def running_app(self):
        """The launcher with an app that runs until stopped (SIGTERM: saved, exit 0), and the app's PID."""
        self.counted(f'echo $$ > {self.root}/app.pid; trap "exit 0" TERM\n'
                     f'touch {self.root}/started; while :; do sleep .05; done')
        launcher = subprocess.Popen(['bash', self.script], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: launcher.poll() is None and launcher.kill())
        deadline = time.monotonic() + 10
        while not (self.root / 'started').exists() and time.monotonic() < deadline:
            time.sleep(.05)
        return launcher, int((self.root / 'app.pid').read_text())

    def test_stopping_the_app_for_a_deploy_never_starts_it_again(self):
        # docs/rocknix.md: touch /run/kiseki-stop, then close the window, SIGTERM, or SIGKILL as a last resort.
        for how in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(how=how.name):
                for name in ('runs', 'started'):
                    (self.root / name).unlink(missing_ok=True)
                launcher, app = self.running_app()
                (self.root / 'stop').touch()
                os.kill(app, how)
                launcher.wait(timeout=10)
                self.assertEqual(int((self.root / 'runs').read_text()), 1)
                self.assertFalse((self.root / 'stop').exists())  # Used up: a later crash is relaunched.
        self.assertIn('kiseki: stopped (status 137)', self.logged('stopped (status 137)')['app.log'])

    def test_a_stop_in_the_2_s_before_a_relaunch_is_honoured(self):
        # A crash, then a deploy's stop marker or SIGTERM to the launcher while it waits to start again.
        self.counted('exit 3')
        for how in ('marker', 'sigterm'):
            with self.subTest(how):
                for name in ('runs', 'stop'):
                    (self.root / name).unlink(missing_ok=True)
                launcher = subprocess.Popen(['bash', self.script], stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
                self.addCleanup(lambda: launcher.poll() is None and launcher.kill())
                runs, deadline = self.root / 'runs', time.monotonic() + 10
                while not (runs.exists() and runs.read_text() == '1\n'):
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                time.sleep(.5)  # In the 2 s before the second start.
                if how == 'marker':
                    (self.root / 'stop').touch()
                else:
                    launcher.send_signal(signal.SIGTERM)
                self.assertEqual(launcher.wait(timeout=10), 0)  # Asked for: start.sh starts nothing in its place.
                self.assertEqual(runs.read_text(), '1\n')
                self.assertFalse((self.root / 'stop').exists())
                # SIGTERM: this subtest's line comes after the marker's, written when the logger gets to it.
                times = 1 if how == 'marker' else 2
                self.assertEqual(self.logged('kiseki: stopped (status 3)', times=times)['app.log']
                                 .count('kiseki: stopped (status 3)'), times)

    @unittest.skipUnless(os.path.exists('/usr/bin/flock'), 'needs util-linux flock (the handheld has it)')
    def test_no_install_can_take_the_lock_while_a_crashed_app_waits_to_start_again(self):
        import fcntl
        self.counted(f'[ $n = 1 ] && kill -KILL $$; touch {self.root}/second; exit 0')
        launcher = subprocess.Popen(['bash', self.script])
        self.addCleanup(lambda: launcher.poll() is None and launcher.kill())
        runs, deadline = self.root / 'runs', time.monotonic() + 10
        while not (runs.exists() and runs.read_text() == '1\n'):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        time.sleep(.5)  # The first run killed itself: in the 2 s before the second.
        with open(self.root / 'lock', 'a') as lock, self.assertRaises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # As deploy/rocknix/target.py installs.
        self.assertEqual(launcher.wait(timeout=10), 0)
        self.assertTrue((self.root / 'second').exists())

    @unittest.skipUnless(os.path.isdir('/proc/self'), 'process groups read from /proc (the handheld has it)')
    def test_a_killed_apps_rfcomm_link_is_ended_before_the_app_starts_again(self):
        # The app's `rfcomm -r connect 0 <MX+> <channel>` holds /dev/rfcomm0; killed with the app, it would
        # be left behind and the next run would find 「RFCOMM in use」.
        for on_term, log in (("echo ended >> {log}; rm -f {dev}; exit 0", 'ended\n'),  # Releases as it ends.
                             ("echo ignored >> {log}", 'ignored\nrelease 0\n')):  # Killed, then released.
            with self.subTest(log=log):
                for name in ('runs', 'second', 'rfcomm.log', 'rfcomm0'):
                    (self.root / name).unlink(missing_ok=True)
                dev, rlog = self.root / 'rfcomm0', self.root / 'rfcomm.log'
                self.stub('rfcomm', f'''if [ "$1" = release ]; then echo "release $2" >> {rlog}; rm -f {dev}; exit 0; fi
trap '{on_term.format(log=rlog, dev=dev)}' TERM
echo $$ > {self.root}/rfcomm.pid; touch {dev}  # Last: the app is killed as soon as this is there.
while :; do sleep .05; done''')
                self.counted(f'''if [ $n = 1 ]; then
  rfcomm -r connect 0 00:11:22:33:44:55 1 &
  while [ ! -e {dev} ]; do sleep .02; done
  kill -KILL $$
fi
[ -e {dev} ] && echo bound > {self.root}/second || echo free > {self.root}/second''')
                result = subprocess.run(['bash', self.script], capture_output=True, text=True,
                                        timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.root / 'second').read_text(), 'free\n')
                self.assertEqual(rlog.read_text(), log)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int((self.root / 'rfcomm.pid').read_text()), 0)

    def test_a_binding_that_is_not_the_apps_is_never_released(self):
        (self.root / 'rfcomm0').touch()  # Someone else's: no rfcomm of this launcher holds it.
        self.stub('rfcomm', f'echo "$*" >> {self.root}/rfcomm.log')
        self.counted('[ $n = 1 ] && exit 1; exit 0')
        result = subprocess.run(['bash', self.script], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / 'rfcomm0').exists())
        self.assertFalse((self.root / 'rfcomm.log').exists())

    def test_sigterm_reaches_the_app_and_is_never_taken_for_a_crash(self):
        # As the app does: SIGTERM ends its loop and it saves and exits normally.
        self.counted(f'trap "echo stopped >> {self.root}/term; exit 0" TERM\n'
                     f'touch {self.root}/started; while :; do sleep .05; done')
        launcher = subprocess.Popen(['bash', self.script], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: launcher.poll() is None and launcher.kill())
        deadline = time.monotonic() + 10
        while not (self.root / 'started').exists() and time.monotonic() < deadline:
            time.sleep(.05)
        launcher.send_signal(signal.SIGTERM)
        self.assertEqual(launcher.wait(timeout=10), 0)
        self.assertEqual((self.root / 'term').read_text(), 'stopped\n')
        self.assertEqual(int((self.root / 'runs').read_text()), 1)


class Bytecode(unittest.TestCase):
    """The release carries its own bytecode, so the handheld never compiles the app at launch."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cls.digest = deploy.build(deploy.HERE.parents[1], folder / 'release.zip')
        cls.release = folder / 'release/kiseki'
        with zipfile.ZipFile(folder / 'release.zip') as package:
            cls.names = {name.removeprefix('kiseki/') for name in package.namelist()}
            package.extractall(folder / 'release')

    def test_real_release_is_reproducible(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(deploy.build(deploy.HERE.parents[1], Path(folder) / 'again.zip'), self.digest)

    def test_every_module_has_bytecode_checked_against_its_source(self):
        sources = sorted(name for name in self.names if name.endswith('.py'))
        self.assertIn('rocknix/drive_mode_ui.py', sources)
        self.assertEqual({n for n in self.names if n.endswith('.pyc')},
                         {Path(importlib.util.cache_from_source(n)).as_posix() for n in sources})
        for name in sources:
            source = (self.release / name).read_bytes()
            header = Path(importlib.util.cache_from_source(self.release / name)).read_bytes()[:16]
            with self.subTest(name):
                self.assertEqual(header[:4], importlib.util.MAGIC_NUMBER)
                self.assertEqual(int.from_bytes(header[4:8], 'little'), 0b11)  # Hash-based, checked.
                self.assertEqual(header[8:], importlib.util.source_hash(source))

    def test_launch_flags_load_bytecode_without_compiling_or_writing(self):
        before = sorted(self.release.rglob('*'))
        code = ('import builtins, sys\n'
                'def refuse(*args, **kwargs):\n'
                '    raise AssertionError(f"compiled {args[1]}")\n'
                'builtins.compile = refuse\n'
                f'sys.path[:0] = [{str(self.release / "rocknix")!r}, {str(self.release / "src")!r}]\n'
                'import dm_version, dm_storage, glt.ui_model\n'
                'print(dm_version.VERSION)\n')
        # The flags KISEKI.sh passes, so the stored release stays byte-for-byte as installed.
        result = subprocess.run([sys.executable, '-B', '-P', '-s', '-S', '-c', code],
                                capture_output=True, text=True, env={}, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(self.release.rglob('*')), before)


ENTRY = b'the script for PORTS'


class Card(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))  # The handheld's: a file that others may write is refused, by design.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Path(tmp.name).resolve()
        self.install = target.Layout(self.storage)
        self.install.ports.mkdir(parents=True)
        self.install.cfg.parent.mkdir(parents=True)
        self.install.legacy.mkdir(mode=0o700)
        self.install.home.mkdir(mode=0o700)
        self.release = 'b' * 64
        self.package(self.release, 'live')
        self.install.cfg.write_bytes(b'other=user\r\nglobal.bootgame.path=/old\r\nglobal.bootgame.cmd=old\r\n')
        self.install.cfg.chmod(0o644)
        self.alias = self.install.ports / 'Drive Mode.sh'
        self.alias.write_bytes(b'previous')
        self.alias.chmod(0o711)

    def package(self, digest, text, starter='starter'):
        app = self.install.home / 'releases' / digest
        for name in APP:
            (app / name).parent.mkdir(parents=True, exist_ok=True)
            (app / name).write_text(text)
        (app / 'start.sh').write_text(starter) if starter else (app / 'start.sh').unlink()  # From 0.9.0 on.

    def boots(self):
        """The release that the boot runs in the end: by the starter, or up to 0.8.6 by the link."""
        path = re.search(rb'(?m)^global.bootgame.path=/storage/(.+?)\r?$', self.install.cfg.read_bytes())[1].decode()
        if path == 'kiseki/start.sh':
            self.assertEqual((self.storage / path).read_text(), 'starter')
            return (self.install.home / 'releases' / self.install.store.state.now / 'KISEKI.sh').read_text()
        return (self.storage / path).read_text()

    def test_0_8_6_moves_to_the_starter_once_and_back_whenever_the_power_goes(self):
        old, home = 'a' * 64, self.install.home
        self.package(old, '0.8.6', starter=None)
        (home / 'current').symlink_to('releases/' + old)
        before = (b'global.bootgame.path=/storage/kiseki/current/KISEKI.sh\n'
                  b'global.bootgame.cmd=/usr/bin/bash "/storage/kiseki/current/KISEKI.sh"\n')
        self.install.cfg.write_bytes(before)
        for name in ('KISEKI.sh', 'Drive Mode.sh'):
            (self.install.ports / name).write_bytes(b'exec /usr/bin/bash /storage/kiseki/current/KISEKI.sh\n')
            (self.install.ports / name).chmod(0o700)
        self.install.config.mkdir(mode=0o700)
        (self.install.config / 'settings.json').write_bytes(b'own')
        (self.install.config / 'settings.json').chmod(0o600)
        copies = tempfile.TemporaryDirectory()
        self.addCleanup(copies.cleanup)
        recorder = Recorder(self.storage, Path(copies.name) / 'copies')
        with recorder.python():
            backup = self.install.activate(self.release, ENTRY)
        self.assertEqual(self.boots(), 'live')
        self.assertIsNone(self.install.store.before())  # It knows nothing of trials.
        with recorder.python():
            self.install.rollback(backup)
        self.assertEqual((self.boots(), self.install.cfg.read_bytes()), ('0.8.6', before))
        self.assertEqual((self.install.running(), self.install.starter.exists()), (old, False))
        states, real = 0, self.storage
        for op, state in recorder.states(Path(copies.name) / 'state'):
            with self.subTest(op=op):
                self.storage, self.install = state, target.Layout(state)
                self.assertIn(self.boots(), ('live', '0.8.6'))
                self.assertEqual((self.install.config / 'settings.json').read_bytes(), b'own')
                states += 1
        self.assertGreater(states, 20)
        self.storage, self.install = real, target.Layout(real)
        self.install.activate(self.release, ENTRY)
        self.package('c' * 64, 'next')
        backup = self.install.activate('c' * 64, ENTRY)  # From one that knows of trials, 前の版に戻す is there at once.
        self.assertEqual((self.boots(), self.install.store.before()), ('next', self.release))
        self.install.rollback(backup)
        self.assertEqual((self.boots(), self.install.store.state.before), ('live', NONE))

    def test_a_release_without_its_runtime_is_never_selected(self):
        (self.install.home / 'releases' / self.release / 'runtime').write_text('c' * 64 + ' 1')
        with self.assertRaisesRegex(ValueError, 'runtime'):
            self.install.activate(self.release, ENTRY)
        self.assertEqual(self.alias.read_bytes(), b'previous')

    def test_migration_not_overwrite_or_reimport_on_rollback(self):
        self.install.config.mkdir(mode=0o700)
        (self.install.legacy / 'settings.json').write_bytes(b'previous')
        dest = self.install.config / 'settings.json'
        dest.write_bytes(b'own settings')
        dest.chmod(0o600)
        (self.install.legacy / 'devices.json').write_bytes(b'old selectors')
        backup = self.install.activate(self.release, ENTRY)
        self.assertEqual(dest.read_bytes(), b'own settings')
        devices = self.install.config / 'devices.json'
        self.assertEqual(devices.read_bytes(), b'old selectors')
        self.assertEqual(stat.S_IMODE(devices.stat().st_mode), 0o600)
        self.assertEqual(self.boots(), 'live')
        self.assertIn(b'global.bootgame.path=/storage/kiseki/start.sh\r\n', self.install.cfg.read_bytes())
        devices.write_bytes(b'new selections')
        with self.install.cfg.open('ab') as out:
            out.write(b'after=keep\r\n')
        self.install.rollback(backup)
        self.assertEqual(self.alias.read_bytes(), b'previous')
        self.assertEqual(stat.S_IMODE(self.alias.stat().st_mode), 0o711)
        self.assertFalse((self.install.ports / 'KISEKI.sh').exists())
        self.assertEqual(devices.read_bytes(), b'new selections')
        self.assertEqual(self.install.cfg.read_bytes(),
                         b'other=user\r\nglobal.bootgame.path=/old\r\nglobal.bootgame.cmd=old\r\nafter=keep\r\n')

    def test_symlink_cannot_redirect_a_migration(self):
        (self.install.legacy / 'devices.json').symlink_to(self.install.cfg)
        with self.assertRaises((ValueError, OSError)):
            self.install.activate(self.release, ENTRY)
        self.assertEqual(self.alias.read_bytes(), b'previous')
        self.assertFalse((self.install.config / 'devices.json').exists())

    def test_the_mode_that_the_menu_gives_a_started_port_closes_no_way(self):
        ports = [self.install.ports / name for name in ('KISEKI.sh', 'Drive Mode.sh')]
        self.package('c' * 64, 'next')
        replace = target.replace

        def broken_off(home, path, *args, **kwargs):  # With the ports written, and started from the menu.
            if path == self.install.cfg:
                for port in ports:
                    port.chmod(mode)
                raise OSError('cut')
            replace(home, path, *args, **kwargs)

        for mode in (0o711, 0o777):  # EmulationStation's, PortMaster's.
            with self.subTest(oct(mode)):
                first = self.install.activate(self.release, ENTRY)
                for path in ports:
                    path.chmod(mode)
                second = self.install.activate('c' * 64, b'another entry')
                for path in ports:
                    path.chmod(mode)
                self.install.rollback(second)
                self.assertEqual({path.read_bytes() for path in ports}, {ENTRY})
                self.assertEqual({stat.S_IMODE(path.stat().st_mode) for path in ports}, {mode})
                self.install.rollback(first)
                self.assertEqual((ports[0].exists(), self.alias.read_bytes()), (False, b'previous'))
                with patch.object(target, 'replace', broken_off), self.assertRaisesRegex(OSError, 'cut'):
                    self.install.activate(self.release, ENTRY)
                self.assertEqual((ports[0].exists(), self.alias.read_bytes()), (False, b'previous'))

    def test_changed_ports_not_destroyed_by_rollback(self):
        backup = self.install.activate(self.release, ENTRY)
        self.alias.write_bytes(b'new local launcher')
        with self.assertRaises(ValueError):
            self.install.rollback(backup)
        self.assertEqual(self.alias.read_bytes(), b'new local launcher')
        self.assertEqual(self.boots(), 'live')
