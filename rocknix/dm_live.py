# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Live device sessions. Only the pygame thread mutates the displayed telemetry."""
import asyncio
import json
from math import ceil
import os
import re
import subprocess
import threading
from queue import SimpleQueue
from pathlib import Path
import time
from time import monotonic

import dm_obd
import dm_pids
import dm_racebox
from dm_extras import ExtrasTimeout, Past
from dm_recording import COLUMNS, MAX_VALUES, SessionLog

_ADDRESS = r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}'
_DEVICE = re.compile(rf'Device ({_ADDRESS}) (.+)', re.I)
OBD_EMPTY = dict.fromkeys((*dm_obd.FIELDS, 'obd_multi', 'obd_support'))
OBD_EMPTY.update(obd_connected=False, baro_estimated=False)
GPS_EMPTY = dict.fromkeys(COLUMNS.values())
GPS_EMPTY.update(racebox_connected=False, fix='NO FIX', rate_hz=None, sacc_kmh=None)
# GPS and G recording rates (Hz) to choose from. 25 keeps every sample received: the
# RaceBox always streams at its own rate (switching it would drop samples): only the recording thins.
RECORD_RATES = (1, 5, 10, 25)
# A worker that fails in a way nobody expected (not the link or the radio) starts over after
# RETRY_S, twice as long each time in a row, at most RETRY_MAX_S. A link failure waits RETRY_S.
RETRY_S, RETRY_MAX_S = 5, 60
# The Wi-Fi link's state, read every WIFI_S for app.log (auto-send and the clock depend on it).
WIFI, WIFI_S = Path('/sys/class/net/wlan0/operstate'), 5
_NAMES = {'obd': 'OBDLink', 'racebox': 'RaceBox'}
# A receiver error repeating (the sensor switched off, the car parked): one line for the first, then
# at most one summary this often, and one when another error or the link takes over.
REPEAT_SUMMARY_S = 1800


def _clock_time(wall):
    return time.strftime('%H:%M:%S', time.localtime(wall))


class _Age:
    """How long ago the receiver measured a sample that comes now, by its own clock: 0 for the freshest of the last
    minute or two, however far the two clocks have drifted apart before."""
    WEEK_MS, SPAN_S = 604_800_000, 60

    def __init__(self):
        self._tow = self._since = None
        self._least = self._before = 0.0  # The smallest lag (ms) of this span, and of the one before it.

    def __call__(self, at, tow):
        lag, half = at * 1000 - tow, self.WEEK_MS // 2
        if self._tow is None or (tow - self._tow) % self.WEEK_MS > half:
            self._least = self._before = lag  # The first, or its clock began anew.
            self._since = at
        elif at - self._since >= self.SPAN_S:
            self._least, self._before, self._since = lag, self._least, at
        self._tow = tow
        late = [(lag - least + half) % self.WEEK_MS - half for least in (self._least, self._before)]
        if late[0] < 0:
            self._least = lag
        return max(0, *late) / 1000


class _Repeats:
    """Collapses a receiver's repeated error line in app.log (1 MiB, one rotation: days, not hours)."""

    def __init__(self, clock=monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self._lock = threading.Lock()
        self._last = {}  # kind: [line without its retry wait, count since reported, reported (clock), since (wall)]

    def say(self, kind, line):
        """A receiver's error line: printed the first time; repeats counted, summed up every REPEAT_SUMMARY_S."""
        same = line.split(', again in ')[0]  # The growing wait alone does not make it another error.
        with self._lock:
            now, last = self.clock(), self._last.get(kind)
            if last is not None and last[0] == same:
                last[1] += 1
                if now - last[2] >= REPEAT_SUMMARY_S:
                    self._sum_up(last)
                    last[1:] = 0, now, self.wall()
                return
            if last is not None:
                self._sum_up(last)
            self._last[kind] = [same, 0, now, self.wall()]
        print(line, flush=True)

    def done(self, kind):
        """The link came back (or the worker ended): the repeats so far, summed up."""
        with self._lock:
            last = self._last.pop(kind, None)
            if last is not None:
                self._sum_up(last)

    @staticmethod
    def _sum_up(last):
        line, count, _, since = last
        if count:
            print(f'{line} repeated {count} more time{"s" if count > 1 else ""} since {_clock_time(since)}',
                  flush=True)


def device_list(text):
    devices = []
    for line in text.splitlines():
        match = _DEVICE.fullmatch(line.strip())
        if not match:
            continue
        address, name = match.groups()
        if name.lower().startswith('obdlink mx+'):
            devices.append(('obd', address.upper()))
        elif name.lower().startswith('racebox micro'):
            devices.append(('racebox', address.upper()))
    return devices


def _call(*argv, timeout=10):
    return subprocess.run(argv, capture_output=True, text=True, errors='replace',
                          env=dict(os.environ, LC_ALL='C'), timeout=timeout, check=True).stdout


async def _pair_mx(address):
    # Non-interactive bluetoothctl may skip agent registration. Use one private
    # connection for RegisterAgent and Pair, never replacing the system agent.
    from dbus_fast import BusType, DBusFastError, Message, MessageType
    from dbus_fast.aio import MessageBus

    agent = '/drive_mode/mx'
    bus = MessageBus(bus_type=BusType.SYSTEM)

    async def call(path, interface, member, **args):
        reply = await bus.call(Message(destination='org.bluez', path=path,
                                       interface=interface, member=member, **args))
        if reply.message_type == MessageType.ERROR:
            raise ConnectionError(reply.error_name)
        return reply

    try:
        await bus.connect()
        objects = await call('/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
        for path, interfaces in objects.body[0].items():
            device = interfaces.get('org.bluez.Device1')
            if device and device['Address'].value.upper() == address:
                break
        else:
            raise ConnectionError('DeviceUnavailable')

        def respond(msg):
            if (msg.message_type != MessageType.METHOD_CALL or msg.sender != objects.sender
                    or msg.path != agent or msg.interface != 'org.bluez.Agent1'):
                return None
            if msg.member in ('Release', 'Cancel'):
                return Message.new_method_return(msg)
            if msg.body and msg.body[0] == path:
                if msg.member in ('RequestConfirmation', 'RequestAuthorization'):
                    return Message.new_method_return(msg)
                if msg.member == 'AuthorizeService' and msg.body[1] == '00001101-0000-1000-8000-00805f9b34fb':
                    return Message.new_method_return(msg)
            return Message.new_error(msg, 'org.bluez.Error.Rejected', 'Not the selected MX+ serial connection')

        bus.add_message_handler(respond)
        await call('/org/bluez', 'org.bluez.AgentManager1', 'RegisterAgent',
                   signature='os', body=[agent, 'NoInputNoOutput'])
        await call(path, 'org.bluez.Device1', 'Pair')
    except (DBusFastError, EOFError) as exc:
        raise ConnectionError('Bluetooth service unavailable') from exc
    finally:
        # Disconnect unregisters this agent and cancels any outstanding pairing.
        bus.disconnect()


def _obd_session(address, emit, stop, multi, note, off, past):
    if address not in _call('bluetoothctl', 'devices', 'Paired').upper():
        raise ConnectionError('Not paired')
    sdp = _call('sdptool', 'search', '--bdaddr', address, 'SP')
    port = re.search(r'Channel:\s*(\d+)', sdp)
    if not port:
        raise ConnectionError('SPP unavailable')
    # Foreground rfcomm connect creates the TTY *after* the link is up and owns
    # its lifetime. Never attach to, or release, someone else's existing binding.
    path = '/dev/rfcomm0'
    if os.path.exists(path):
        raise ConnectionError('RFCOMM in use')
    with subprocess.Popen(['rfcomm', '-r', 'connect', '0', address, port[1]], stdout=subprocess.DEVNULL) as proc:
        try:
            deadline = monotonic() + 15
            while not os.path.exists(path):
                if proc.poll() is not None or monotonic() > deadline:
                    raise ConnectionError('RFCOMM connection failed')
                if stop.wait(.05):
                    return
            dm_obd.receive(path, emit, stop, multi, note, off, past)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()


class SensorHub:
    """One independently reconnecting worker per user-selected sensor, plus manual discovery."""
    def __init__(self, config_dir, log_dir=None, *, device=None, max_values=MAX_VALUES, enabled=True,
                 session=None, paused=False):
        self.file = config_dir / 'devices.json'
        self.max_values = max_values  # A recording goes on in a new file before this many (dm_recording).
        # Kill switch for multi-PID OBD requests, read at each connection: this file or the variable.
        self._single_pid = config_dir / 'obd-single-pid'
        # 車のデータ in the settings, and a file, looked for at each connection: only the gauges are read, and once the list
        # of what the car has. The file's name is from 0.8.2, which read fuel alone.
        self.extras_wanted, self._no_extras = True, config_dir / 'no-fuel'
        self._no_extras_there = False  # As the connection in use began.
        self._probe_timed_out = False  # Until the app restarts: an adapter that hung on the probe.
        self._known = {}, ''  # What holds for the whole connection (dm_pids.lasting).
        self.car = {}  # {column of dm_pids: (value, when)} on this connection. Only the UI thread's.
        self._cars = SimpleQueue()  # (when, values, raw) for it.
        self._past = Past()  # What this run of the app has come to with all that is read beside the gauges.
        self.log = SessionLog(log_dir, device=device, max_values=max_values, enabled=enabled, session=session,
                              paused=paused)
        self._age = _Age()
        self._known_then = None  # self._known as a pause began.
        self.record_hz = RECORD_RATES[-1]  # One of RECORD_RATES. The UI thread may change it at any time.
        self._last_tow = None  # Receiver time of the last recorded GPS sample.
        self._started = False
        self._log_lock = threading.Lock()
        self.addresses = {}
        try:
            saved = json.loads(self.file.read_text())
        except (OSError, ValueError):
            saved = {}
        if isinstance(saved, dict):
            for kind, addr in saved.items():
                if kind in ('obd', 'racebox') and isinstance(addr, str) and re.fullmatch(_ADDRESS, addr):
                    self.addresses[kind] = addr
        self.samples = SimpleQueue()  # (received, data, the OBD reading it measured or None)
        self.events = SimpleQueue()
        # Display-side IMU zero, readout smoothing and graphs. emit() has already queued the raw dict for recording.
        self.leveling = self.capture = self.readouts = self.traces = None
        self.recorded = None  # A queue for each sample as it is recorded: (log, its resumes, when, data, measured).
        self.auto_zero = None  # dm_imu.AutoZero while the zero keeps itself; what it changed, until the UI saw it.
        self.zero_changes = set()
        self.seen = {}
        self.fix_time = None
        self.workers = {}
        self.state = {'obd': '未登録', 'racebox': '未登録'}
        # The same per receiver, by stable name: 'unregistered', 'connecting', 'connected' or 'reconnecting'.
        self.link = {'obd': 'unregistered', 'racebox': 'unregistered'}
        self._repeats = _Repeats()  # Receiver errors in app.log, repeats collapsed.
        self._link_since = {'obd': 0.0, 'racebox': 0.0}  # When each link took its state (monotonic).
        self._wifi, self._wifi_due = None, -1.0  # operstate when last read (None: none), and the next read.
        self.busy = False
        self.message = ''
        self.found = []
        self.selection = 0

    def emit(self, data, measured=None):
        # Log at reception, before the UI merges sensor values or changes units.
        at, when = monotonic(), None
        with self._log_lock:
            tow = data.get('itow_ms') if measured is None and data.get('racebox_connected') else None
            age = 0.0 if tow is None else self._age(at, tow)
            if data.get('racebox_connected') is False:
                self._last_tow = None
            elif self.log.enabled and self.log.takes(age, tow):
                if measured is not None:
                    when = self.log.append(data, measured)
                elif data.get('racebox_connected'):
                    # Keep the first sample of each 1/record_hz slot of receiver time, not of delivery
                    # time (BLE batches): exact rates from a jittery 25 Hz, and slots that divide the GPS
                    # week, so its rollover starts a slot too. Never throttle display or timing.
                    hz = self.record_hz
                    slot = 1000 // hz
                    if hz >= RECORD_RATES[-1] or self._last_tow is None or tow // slot != self._last_tow // slot:
                        self._last_tow = tow
                        when = self.log.append(data)
            recorded = self.recorded  # Once: the screen's thread ends it when the statistics fail.
            if when is not None and recorded is not None:
                recorded.put((self.log, self.log.resumes, when, data, measured))
        self.samples.put((at, data, measured))

    def note_car(self, values, raw):
        """From the OBD worker (dm_extras): beside the run, for the list and the graphs; never on the gauges."""
        at, (lasting, bytes_) = monotonic(), dm_pids.lasting(values, raw)
        with self._log_lock:
            if dm_pids.SUPPORTED in values:
                self._known = {}, ''
            if lasting or bytes_:
                known, noted = self._known
                self._known = self.log.known = {**known, **lasting}, f'{noted} {bytes_}'.strip()
            if self.log.enabled:
                if not self.log.waits:
                    self.log.car(values, raw)
                elif lasting or bytes_:
                    self.log.car(lasting, bytes_)
        self._cars.put((at, values, raw))

    @property
    def extras_state(self):
        """How the car is read beside the gauges: 'all', 'reduced' (fewer than before), 'paused' (it goes on by itself),
        'over' (until the app restarts), or 'gauges' (as chosen) and 'file' (by the file)."""
        if not self.extras_wanted:
            return 'gauges'
        if self._no_extras_there:
            return 'file'
        if self._past.over:
            return 'over'
        return 'paused' if self._past.why(monotonic()) else 'reduced' if self._past.reduced else 'all'

    @property
    def extras_rest_min(self):
        """In how many minutes a pause of the extras is over."""
        return ceil(self._past.rest_s(monotonic()) / 60)

    def _only_gauges(self):
        """Why the owner wants only the gauges to be read, or None."""
        return ('chosen in the settings' if not self.extras_wanted else
                'no-fuel is there' if self._no_extras_there else None)

    def split_log(self, course):
        return self.replace_log(self.log.folder, self.log.device, course, self.log.enabled, self.log.session,
                                self.log.paused)

    def pause(self, paused):
        """The recording rests, or goes on in the same file. What is received still comes to the screen."""
        with self._log_lock:
            self.log.pause(paused)
            self._last_tow = None
            if paused:
                self._known_then = self._known
            elif self.log.path is not None and self._known[0] and self._known is not self._known_then:
                self.log.car(*self._known)  # A connection made in the pause: what holds for all of it.

    def replace_log(self, folder, device, course, enabled, session=None, paused=False):
        next_log = SessionLog(folder, course, device=device, enabled=enabled, max_values=self.max_values,
                              session=session, paused=paused)
        next_log.known = self._known if self._known[0] else None  # Every run says what the car has.
        if self._started:
            next_log.start()
        with self._log_lock:
            old, self.log = self.log, next_log
            self._last_tow = None
        old.close()
        return not old.error

    def start(self):
        self._started = True
        self.log.start()
        for kind, address in self.addresses.items():
            self._connect(kind, address)

    def _relink(self, kind, link, why, now):
        """self.link[kind] = link, noted in app.log (KISEKI.sh stamps each line) when it changes."""
        if self.link[kind] == link:
            return
        if link == 'connected':
            self._repeats.done(kind)
            print(f'{_NAMES[kind]} link: connected after {now - self._link_since[kind]:.1f} s', flush=True)
        elif link == 'reconnecting' and self.link[kind] == 'connecting':  # Never up: nothing was lost.
            print(f'{_NAMES[kind]} link: connect failed (after {now - self._link_since[kind]:.1f} s)', flush=True)
        elif link == 'reconnecting':
            print(f'{_NAMES[kind]} link: lost ({why})', flush=True)
        else:
            print(f'{_NAMES[kind]} link: {link}', flush=True)
        self.link[kind], self._link_since[kind] = link, now

    def _watch_wifi(self, now):
        if now < self._wifi_due:
            return
        self._wifi_due = now + WIFI_S
        try:
            state = WIFI.read_text().strip() or None
        except OSError:
            state = None
        if state != self._wifi:
            self._wifi = state
            print(f'Wi-Fi: {state or "unknown"}', flush=True)

    def _connect(self, kind, address):
        self.state[kind] = '接続中'
        self._relink(kind, 'connecting', '', monotonic())
        stop = threading.Event()
        thread = threading.Thread(target=self._run, args=(kind, address, stop), name=f'receiver-{kind}', daemon=True)
        self.workers[kind] = stop, thread
        thread.start()

    def _run(self, kind, address, stop):
        def emit(data, measured=None):
            if not stop.is_set():
                self.emit(data, measured)

        def note_car(values, raw):
            if not stop.is_set():
                self.note_car(values, raw)

        empty = OBD_EMPTY if kind == 'obd' else GPS_EMPTY
        failures = 0
        while not stop.is_set():
            wait = RETRY_S
            try:
                if kind == 'racebox':
                    # Reconnects by itself until stopped.
                    asyncio.run(self._ble(address, emit, stop, lambda line: self._repeats.say('racebox', line)))
                    continue
                multi = not (os.environ.get('KISEKI_OBD_SINGLE_PID') or self._single_pid.exists()
                             or self._probe_timed_out)
                self._no_extras_there = self._no_extras.exists()
                _obd_session(address, emit, stop, multi, note_car, self._only_gauges, self._past)
                failures = 0
            except (OSError, subprocess.SubprocessError) as exc:
                self._probe_timed_out |= isinstance(exc, dm_obd.ProbeTimeout)
                if kind == 'obd':
                    self._past.dropped(monotonic(), isinstance(exc, ExtrasTimeout))
                self._repeats.say(kind, f'{_NAMES[kind]}: {type(exc).__name__}')
                emit(empty)
                failures = 0
            except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 - a dead worker would show 接続中 and never reconnect.
                # bleak may end an attempt with CancelledError (a BaseException) on its own; ours, at a
                # stop, ends the worker without a word.
                if isinstance(exc, asyncio.CancelledError) and stop.is_set():
                    break
                failures += 1
                wait = min(RETRY_MAX_S, RETRY_S * 2 ** (failures - 1))
                # The type only: messages may carry device replies or addresses.
                self._repeats.say(kind, f'{_NAMES[kind]}: unexpected {type(exc).__name__}, again in {wait} s')
                if kind == 'obd':
                    self._past.error(monotonic(), type(exc).__name__)
                emit(empty)
            stop.wait(wait)
        # Stopped (quit, forgotten), also mid-connection: its repeats so far, then said afresh.
        self._repeats.done(kind)

    @staticmethod
    async def _ble(address, emit, stop, say):
        from bleak.exc import BleakError
        from dbus_fast.errors import DBusError
        while not stop.is_set():
            streamed = False

            def received(data, measured=None):
                nonlocal streamed
                streamed = True
                emit(data, measured)

            task = asyncio.create_task(dm_racebox.receive(address, received))
            try:
                while not task.done() and not stop.is_set():
                    await asyncio.wait([task], timeout=.2)
                if stop.is_set():
                    task.cancel()
                await task
            except (OSError, BleakError, DBusError) as exc:
                say(f'RaceBox: {type(exc).__name__}')
                emit(GPS_EMPTY)
            # A link that was streaming dropped (radio loss): reconnect at once. Back off only
            # when the connection attempt itself failed, so BlueZ is not hammered.
            for _ in range(2 if streamed else 15):
                if stop.is_set():
                    return
                await asyncio.sleep(.2)

    def _forget(self, kind):
        if kind in self.workers:
            stop, _ = self.workers.pop(kind)
            stop.set()
            self.samples.put((monotonic(), OBD_EMPTY if kind == 'obd' else GPS_EMPTY, None))
        self.addresses.pop(kind, None)
        self.state[kind] = '未登録'
        self._relink(kind, 'unregistered', '', monotonic())

    def _save(self):
        tmp = self.file.with_suffix('.tmp')
        try:
            self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self.addresses))
            tmp.replace(self.file)
        except OSError:
            self.message = '保存できませんでした'

    def _discover(self, device):
        try:
            if device is None:
                _call('bluetoothctl', '--timeout', '9', 'scan', 'on', timeout=14)
                devices = device_list(_call('bluetoothctl', 'devices'))
                self.events.put(('found', devices))
            else:
                kind, address = device
                if kind == 'obd' and address not in _call('bluetoothctl', 'devices', 'Paired').upper():
                    asyncio.run(asyncio.wait_for(_pair_mx(address), timeout=25))
                    if address not in _call('bluetoothctl', 'devices', 'Paired').upper():
                        raise ConnectionError('Pairing failed')
                self.events.put(('selected', device))
        except (OSError, subprocess.SubprocessError) as exc:
            print('BlueZ:', type(exc).__name__, flush=True)
            if not device:
                message = '検索失敗・Bluetoothを確認'
            elif isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or 'Timeout' in str(exc):
                message = 'タイムアウト・MX+ のボタンを押して A'
            elif 'AuthenticationRejected' in str(exc):
                message = '認証拒否・スマホを切断し MX+ のボタンを押して A'
            elif 'Authentication' in str(exc):
                message = '認証失敗・MX+ の青色ランプが高速点滅中に A'
            elif 'DeviceUnavailable' in str(exc) or 'UnknownObject' in str(exc):
                message = '機器が見つかりません・B で戻って再検索'
            else:
                message = '登録失敗・接続と電源を確認して A'
            self.events.put(('error', message))

    def act(self, key):
        if self.busy:
            return
        if self.found and key in ('UP', 'DOWN'):
            self.message = ''
            self.selection = (self.selection + (1 if key == 'DOWN' else -1)) % len(self.found)
        elif key == 'B':
            self.found = []
            self.message = ''
        elif key == 'A':
            selected = self.found[self.selection] if self.found else None
            self.busy = True
            self.message = '登録中…' if selected else '周辺の機器を検索中…'
            threading.Thread(target=self._discover, args=(selected,), daemon=True).start()
        elif key == 'X' and not self.found:
            for kind in list(self.addresses):
                self._forget(kind)
            self.message = '接続先を解除しました'
            self._save()

    def _events(self):
        while not self.events.empty():
            event, data = self.events.get()
            self.busy = False
            if event == 'found':
                self.found, self.selection = data, 0
                self.message = '' if data else '対象機器なし・電源と検出状態を確認'
            elif event == 'selected':
                kind, address = data
                self.found = []
                self._forget(kind)
                self.addresses[kind] = address
                self._connect(kind, address)
                self.message = '登録しました'
                self._save()
            else:
                self.message = data

    def apply(self, tm, estimator, now, on_fix):
        self._events()
        while not self._cars.empty():
            self._car(*self._cars.get())
        while not self.samples.empty():
            at, data, measured = self.samples.get()
            gps = 'racebox_connected' in data
            kind = 'racebox' if gps else 'obd'
            self.seen[kind] = at
            if kind in self.addresses:
                connected = data.get(kind+'_connected')
                self.state[kind] = '接続中' if connected else '再接続待ち'
                self._relink(kind, 'connected' if connected else 'reconnecting', 'disconnected', at)
            if gps and data.get('racebox_connected'):
                if self.capture is not None:
                    self.capture.add(data)
                elif self.auto_zero is not None and (change := self.auto_zero.add(at, data, tm.speed_obd)):
                    self.leveling = self.auto_zero.leveling
                    self.zero_changes.add(change)
                if self.leveling is not None:
                    data = self.leveling.apply(data)
            for key, value in data.items():
                setattr(tm, key, value)
            stamp = at
            if gps:
                # Reconstruct sample intervals from receiver time when notifications
                # arrive in batches. Keep transport time for the disconnect watchdog.
                if tm.rate_hz and self.fix_time is not None:
                    expected = self.fix_time + 1 / tm.rate_hz
                    if abs(at - expected) < .5:
                        stamp = expected
                self.fix_time = stamp if tm.racebox_connected else None
                if not tm.racebox_connected:
                    tm.g_trail.clear()
                on_fix(stamp)
            if self.readouts is not None:
                self.readouts.add(stamp, data)
            if self.traces is not None:
                self.traces.add(stamp, tm, 'racebox' if gps else measured)
            tm.gear = estimator.update(tm.rpm, tm.speed, at)
            tm.update_peaks(sample_g=gps)
        for kind, empty in (('racebox', GPS_EMPTY), ('obd', OBD_EMPTY)):
            if getattr(tm, kind+'_connected') and now - self.seen[kind] > 1.5:
                for key, value in empty.items():
                    setattr(tm, key, value)
                self.state[kind] = '応答待ち'
                self._relink(kind, 'reconnecting', f'no data for {now - self.seen[kind]:.1f} s', now)
                if kind == 'racebox':
                    tm.g_trail.clear()
                    self.fix_time = None
                    on_fix(now)
                tm.gear = estimator.update(tm.rpm, tm.speed, now)
        self._watch_wifi(now)

    def _car(self, at, values, raw):
        if dm_pids.SUPPORTED in values:
            self.car = {}
        for key, value in values.items():
            self.car[key] = value, at
        for (key, unit), number in dm_pids.undecoded(raw).items():
            self.car[key] = f'{number:0{2 * int(unit.removeprefix("bytes/"))}X}', at
        if self.traces is not None:
            self.traces.add_car(at, values)

    def close(self):
        for stop, _ in self.workers.values():
            stop.set()
        for _, thread in self.workers.values():
            thread.join(timeout=1.5)
        self.log.close()
