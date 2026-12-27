# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Level the RaceBox IMU to its mounted attitude and the car's forward. Recordings keep raw device axes."""
from collections import deque
import math
import statistics

ACCEL = ('lon_g', 'lat_g', 'vert_g')
GYRO = ('roll_dps', 'pitch_dps', 'yaw_dps')
CAPTURE_S = 2.0
_MAX_TILT_DEG = 45
_MAX_NOISE_G = .03

# The automatic zero (AutoZero): the median of this many stops, so that one on a hill does not tilt it.
STOPS = 5
# A stop is measured once it has lasted SETTLE_S + CAPTURE_S (3 s) under STOPPED_KMH: the car has come
# to rest on its springs. The next one counts after MOVING_S at MOVING_KMH or more by every speed there
# is: a GPS speed that jumps while parked is no drive.
STOPPED_KMH, MOVING_KMH, SETTLE_S, MOVING_S = 1, 5, 1.0, 1.0
_MAX_TURN_DPS = 2
# A mount that slipped: _SHIFTS stops in a row further than _SHIFT_DEG from the median, steeper than
# almost any road one stops on (10 %).
_SHIFT_DEG, _SHIFTS = 6, 3
_GAP_S = .5  # Samples further apart than this are not one stop, nor one window.
# The box's heading: windows of _WINDOW_S with the car's own change of GPS speed (G) beside the level G
# measured, from the last _WINDOWS of them. Straight ahead only, and both speeding up and braking: a bend
# is known by its own G (speed × yaw rate), as 3°/s is nothing in a town and 0.14 G on a motorway.
_WINDOW_S, _WINDOWS, _MIN_EACH = 1.0, 24, 5
_MIN_ACCEL_G, _MAX_BEND_G = .08, .03
_FORWARD_KMH = 15  # GPS speed has no sign: below this the car may be reversing, and all would read backwards.
# Believed when what was measured is the car's own G in size (within a third) and mostly along one line.
_FIT_GAIN, _FIT_SHARE = (.67, 1.5), .7
_MIN_TURN_DEG, _TURNED_DEG = 3, 10  # Smaller: not worth a write. Larger: earlier peaks were of other axes.
_KMH_S_PER_G = 9.80665 * 3.6


class Leveling:
    """Smallest rotation taking the parked gravity vector to +Z, then the box's own axes to the car's.

    heading_deg: where the box's nose points, clockwise from the car's forward.
    """

    def __init__(self, gravity, heading_deg=0.0):
        x, y, z = gravity
        norm = math.sqrt(x*x + y*y + z*z)
        if not .8 <= norm <= 1.2:
            raise ValueError('重力が 1 G 付近ではありません。固定を確認してください')
        ux, uy, uz = x / norm, y / norm, z / norm
        if uz < math.cos(math.radians(_MAX_TILT_DEG)):
            raise ValueError(f'傾きが {_MAX_TILT_DEG}° を超えています。ロゴを上にして固定してください')
        self.gravity = (x, y, z)
        self.heading_deg = heading_deg
        # Rodrigues for axis u × z = (uy, -ux, 0): R = I + K + K² / (1 + uz).
        k = 1 / (1 + uz)
        nose, side = (1 - ux*ux*k, -ux*uy*k, -ux), (-ux*uy*k, 1 - uy*uy*k, -uy)
        if heading_deg:
            c, s = math.cos(math.radians(heading_deg)), math.sin(math.radians(heading_deg))
            nose, side = (tuple(c*a - s*b for a, b in zip(nose, side)),
                          tuple(s*a + c*b for a, b in zip(nose, side)))
        self.matrix = nose, side, (ux, uy, uz)
        self.pitch_deg = math.degrees(math.atan2(x, z))
        self.roll_deg = math.degrees(math.atan2(y, z))
        self.angles = tuple(round(v, 2) for v in (self.pitch_deg, self.roll_deg, heading_deg))

    def apply(self, data):
        """Return a leveled copy; the caller's dict may still be queued for recording."""
        out = dict(data)
        for keys in (ACCEL, GYRO):
            vector = [data.get(k) for k in keys]
            if None not in vector:
                for key, row in zip(keys, self.matrix):
                    out[key] = sum(a * b for a, b in zip(row, vector))
        return out


class Capture:
    """Average raw parked samples for CAPTURE_S seconds of receiver time."""

    def __init__(self, started):
        self.started = started
        self.samples = []

    def add(self, data):
        vector = [data.get(k) for k in ACCEL]
        if None not in vector:
            self.samples.append(vector)

    def done(self, now):
        return now - self.started >= CAPTURE_S

    def result(self):
        if len(self.samples) < 10:
            raise ValueError('RaceBox のデータが届いていません')
        axes = list(zip(*self.samples))
        if max(statistics.pstdev(axis) for axis in axes) > _MAX_NOISE_G:
            raise ValueError('揺れています。停車して固定した状態で再測定してください')
        return Leveling([statistics.fmean(axis) for axis in axes])


def _apart_deg(a, b):
    cosine = sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


class AutoZero:
    """Keeps the zero by itself: a measurement at every stop, and the heading from the GPS speed.

    Fed every raw RaceBox sample on the UI thread (SensorHub.apply), recording or not.
    """

    def __init__(self, stops=(), leveling=None):
        self.stops = deque(stops, STOPS)
        self.leveling = leveling
        self._reset(done=bool(stops))

    def _reset(self, done):
        self._far = 0
        self._done = done  # This stop has given its value, or must not: the next one counts.
        self._since = self._capture = None
        self._going = None  # Since when the car has been moving, while it is.
        self._turn = [0.0, 0.0, 0.0]
        self._at = self._window = None
        self._windows = deque(maxlen=_WINDOWS)

    def start(self, leveling):
        """From a value measured with A, or in use when switched to automatic; corrected from the next stop."""
        self.leveling = leveling
        self.stops.clear()
        if leveling is not None:
            self.stops.append(leveling.gravity)
        self._reset(done=leveling is not None)

    def clear(self):
        """Forget the zero and every stop. Measured again from the next stop, not the one we are in."""
        self.leveling = None
        self.stops.clear()
        self._reset(done=True)

    def add(self, at, data, speed_obd):
        """One raw sample. Returns what it changed in `leveling`: 'first' (there was none), 'stop',
        'shift' (the mount had moved), 'heading', 'turned' (the heading by _TURNED_DEG or more), or None."""
        tow = data.get('itow_ms')
        at = at if tow is None else tow / 1000  # The receiver's clock: Bluetooth delivers in batches.
        if self._at is not None and not 0 <= at - self._at <= _GAP_S:
            self._since = self._capture = self._going = self._window = None
        self._at = at
        gps = data.get('speed_gnss') if data.get('fix') in ('2D', '3D') else None
        speeds = [v for v in (gps, speed_obd) if v is not None]
        if speeds and max(speeds) < STOPPED_KMH:
            self._going = self._window = None
            return None if self._done else self._stopped(at, data)
        self._since = self._capture = None
        if not speeds or min(speeds) < MOVING_KMH:
            self._going = None
        elif self._going is None:
            self._going = at
        elif at - self._going >= MOVING_S:
            self._done = False
        if gps is None or self.leveling is None:
            self._window = None
            return None
        return self._moving(at, data, gps)

    def _stopped(self, at, data):
        if self._since is None:
            self._since = at
        if self._capture is None:
            if at - self._since >= SETTLE_S:
                self._capture, self._turn = Capture(at), [0.0, 0.0, 0.0]
            return None
        self._capture.add(data)
        for i, key in enumerate(GYRO):
            self._turn[i] += data.get(key) or 0.0
        if not self._capture.done(at):
            return None
        capture, self._capture, self._since = self._capture, None, None
        try:
            gravity = capture.result().gravity
        except ValueError:
            return None  # Shaking, or the box on its side: three seconds more.
        if max(map(abs, self._turn)) > _MAX_TURN_DPS * len(capture.samples):
            return None
        self._done = True
        return self._take(gravity)

    def _take(self, gravity):
        first, stops = self.leveling is None, self.stops
        self._far = self._far + 1 if not first and _apart_deg(gravity, self.leveling.gravity) > _SHIFT_DEG else 0
        stops.append(gravity)
        shifted = self._far >= _SHIFTS
        if shifted:
            for _ in range(len(stops) - _SHIFTS):
                stops.popleft()
            self._far = 0
            self._windows.clear()  # Taken in the old attitude.
        try:
            self.leveling = Leveling([statistics.median(axis) for axis in zip(*stops)],
                                     0.0 if first else self.leveling.heading_deg)
        except ValueError:
            return None  # Stops that agree on nothing: the zero in use stays.
        return 'first' if first else 'shift' if shifted else 'stop'

    def _moving(self, at, data, speed):
        """Gather one window; at its end, see whether the box's heading shows."""
        vector = [data.get(key) for key in (*ACCEL, *GYRO)]
        if None in vector:
            self._window = None
            return None
        if self._window is None:
            self._window = at, speed, 0, [0.0] * 6
            return None
        start, before, count, sums = self._window
        count += 1
        for i, value in enumerate(vector):
            sums[i] += value
        if at - start < _WINDOW_S:
            self._window = start, before, count, sums
            return None
        self._window = at, speed, 0, [0.0] * 6
        accel = (speed - before) / (at - start) / _KMH_S_PER_G
        up = self.leveling.matrix[2]
        yaw = math.radians(sum(a * b for a, b in zip(up, sums[3:])) / count)
        bend = (before + speed) / 2 * yaw / _KMH_S_PER_G
        if (min(before, speed) < _FORWARD_KMH or abs(accel) < _MIN_ACCEL_G or abs(bend) > _MAX_BEND_G
                or count < 10):
            return None
        lon, lat = (sum(a * b for a, b in zip(row, sums)) / count for row in self.leveling.matrix[:2])
        # Back to the box's own axes: the heading in use must not count as evidence.
        turn = math.radians(self.leveling.heading_deg)
        c, s = math.cos(turn), math.sin(turn)
        self._windows.append((accel, c*lon + s*lat, -s*lon + c*lat))
        return self._turned()

    def _turned(self):
        """The heading that makes the level G follow the car's own, where the windows agree on one."""
        windows = self._windows
        if min(sum(w[0] > 0 for w in windows), sum(w[0] < 0 for w in windows)) < _MIN_EACH:
            return None  # Speeding up alone, a cambered road or a zero slightly off looks like a turn.
        accel, nose, side = zip(*windows)
        means = [statistics.fmean(axis) for axis in (accel, nose, side)]
        a, x, y = ([v - mean for v in axis] for axis, mean in zip((accel, nose, side), means))
        spread = sum(v * v for v in a)
        along, across = (sum(p * q for p, q in zip(a, axis)) / spread for axis in (x, y))
        gain = math.hypot(along, across)
        total = sum(p * p + q * q for p, q in zip(x, y))
        if not (_FIT_GAIN[0] <= gain <= _FIT_GAIN[1] and gain * gain * spread >= _FIT_SHARE * total):
            return None
        heading = math.degrees(math.atan2(-across, along))
        change = abs((heading - self.leveling.heading_deg + 180) % 360 - 180)
        if change < _MIN_TURN_DEG:
            return None
        self.leveling = Leveling(self.leveling.gravity, heading)
        return 'turned' if change >= _TURNED_DEG else 'heading'
