# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Standing-start acceleration and 100-0 km/h braking from RaceBox GNSS samples.

Time is the receiver's iTOW (sample time, not BLE arrival). Distance is the integral of GNSS
speed, as in dedicated performance meters. Crossings are interpolated between samples.
"""
from collections import deque
from dataclasses import dataclass, field

SPEEDS = (('0-60', 0, 60), ('0-100', 0, 100), ('100-200', 100, 200))
DISTANCES = (('60ft', 18.288), ('200m', 200.0), ('400m', 400.0))
BRAKE = '100-0'
ITEMS = (*(k for k, _, _ in SPEEDS), *(k for k, _ in DISTANCES), BRAKE)

START_KMH = .5     # the launch is the last upward crossing of this speed
CONFIRM_KMH = 3.0  # parked RaceBox speed noise reaches 0.5-3 km/h; a launch passes 3
CONFIRM_S = 2.0    # from the launch to CONFIRM_KMH; slower is creeping, not a launch
STOP_KMH = 1.0
ARM_S = 1.0        # below CONFIRM_KMH this long before a launch counts
MAX_HACC_M = 2.5
MAX_GAP_S = .25    # 25 Hz expected; longer means lost samples
MAX_STEP_S = 5.0   # a larger iTOW step is a RaceBox restart or a new clock
_WEEK_MS = 604_800_000

# ASCII codes in the CSV; Japanese on screen.
REASONS = {'fix_lost': '測位切れ', 'low_accuracy': '精度不足', 'gap': 'データ欠落'}


@dataclass
class Mark:
    time_s: float
    speed_kmh: float | None = None   # trap speed at a distance
    distance_m: float | None = None  # braking distance
    reasons: frozenset = frozenset()  # what degraded this mark; empty = valid

    @property
    def reference(self):
        return bool(self.reasons)


@dataclass
class Run:
    marks: dict = field(default_factory=dict)
    reasons: set = field(default_factory=set)  # everything seen during the run
    elapsed_s: float = 0.0
    distance_m: float = 0.0
    start_alt: float | None = None
    end_alt: float | None = None

    HEADER = ('item', 'time_s', 'trap_kmh', 'distance_m', 'slope_m', 'reference')

    @property
    def slope_m(self):
        if self.start_alt is None or self.end_alt is None:
            return None
        return self.end_alt - self.start_alt

    def rows(self):
        slope = None if self.slope_m is None else f'{self.slope_m:.1f}'
        for name in ITEMS:
            mark = self.marks.get(name)
            if mark:
                yield (name, f'{mark.time_s:.3f}',
                       None if mark.speed_kmh is None else f'{mark.speed_kmh:.1f}',
                       None if mark.distance_m is None else f'{mark.distance_m:.2f}', slope,
                       '/'.join(sorted(mark.reasons)))


def _cross(a, b, target):
    """Fraction of the way from a to b where target is crossed."""
    return (target - a) / (b - a) if b != a else 1.0


def _metres(v1, v2, seconds):
    return (v1 + v2) / 2 / 3.6 * seconds


class DragMeter:
    def __init__(self):
        self.bests = {}
        self.reset()

    def reset(self):
        self.state = 'wait'   # wait (stand still first) -> ready -> run
        self.run = None       # current or last finished run, shown on screen
        self.finished = []    # runs to record
        self._last = None     # (t, speed, distance in run)
        self._itow = None
        self._clock = 0.0
        self._still = None
        self._recent = deque(maxlen=round((CONFIRM_S + ARM_S) * 25) + 2)  # (t, speed, gap before)
        self._t0 = self._cross100 = None
        self._begin_gap = {}  # mark start -> lost samples around that crossing
        self._brake = None    # [t0, distance, reasons]

    def _flag(self, reason):
        if self.state == 'run':
            self.run.reasons.add(reason)
        if self._brake:
            self._brake[2].add(reason)

    def _abort(self, reason):
        self._flag(reason)
        if self.state == 'run':
            self._finish()
        self._brake = None
        self.state, self._still, self._last = 'wait', None, None
        self._recent.clear()

    def update(self, itow_ms, speed_kmh, hacc_m=None, alt_m=None):
        """Feed one receiver sample. speed_kmh is None without a valid fix."""
        if itow_ms is None or itow_ms == self._itow:
            if speed_kmh is None and self._last is not None:
                self._abort('fix_lost')
            return
        if self._itow is not None:
            step = (itow_ms - self._itow) % _WEEK_MS / 1000
            if step > MAX_STEP_S:
                self._itow = itow_ms
                self._abort('gap')
                return
            self._clock += step
        self._itow, t = itow_ms, self._clock
        if speed_kmh is None:
            if self._last is not None:
                self._abort('fix_lost')
            return
        if hacc_m is None or hacc_m > MAX_HACC_M:
            self._flag('low_accuracy')
        if self._last is None:
            self._last = t, speed_kmh, 0.0
            self._still = t if speed_kmh < CONFIRM_KMH else None
            self._recent.append((t, speed_kmh, False))
            return
        t1, v1, d1 = self._last
        gap = t - t1 > MAX_GAP_S
        if gap:
            self._flag('gap')
        v2 = speed_kmh
        self._brake_step(t1, v1, t, v2)
        if self.state == 'run':
            d2 = d1 + _metres(v1, v2, t - t1)
            self._last = t, v2, d2
            self._run_step(t1, v1, d1, t, v2, d2, gap, alt_m)
        else:
            self._last = t, v2, 0.0
            self._recent.append((t, v2, gap))
            self._wait_step(t, v2, alt_m)

    def _wait_step(self, t, v2, alt_m):
        if v2 >= CONFIRM_KMH:
            if self.state != 'ready' or not self._launch(t, v2, alt_m):
                self.state, self._still = 'wait', None
            return
        # Parked GNSS speed wanders below CONFIRM_KMH; that still counts as standing.
        if self._still is None:
            self._still = t
        if self.state == 'wait' and t - self._still >= ARM_S:
            self.state = 'ready'

    def _launch(self, t, v2, alt_m):
        """Back-track from the first sample over CONFIRM_KMH along the uninterrupted rise.

        Parked noise before the rise never moves the start earlier: the launch is where this
        rise crosses START_KMH, or, if it began above that, its first step extrapolated back.
        """
        samples = list(self._recent)
        j = len(samples) - 1
        while j > 0 and samples[j - 1][1] < samples[j][1]:
            j -= 1
        if j == len(samples) - 1:
            return False
        k = next((i for i in range(j, len(samples) - 1) if samples[i + 1][1] >= START_KMH), j)
        (ta, va, _), (tb, vb, gap) = samples[k], samples[k + 1]
        if va < START_KMH:
            t0 = ta + _cross(va, vb, START_KMH) * (tb - ta)
        else:
            t0 = max(ta - (va - START_KMH) * (tb - ta) / (vb - va), samples[k - 1][0] if k else ta)
            tb, vb, k = ta, va, k - 1  # integrate from t0 through samples[j]
        if t - t0 > CONFIRM_S:
            return False  # creeping forward, not a standing start
        d = _metres(START_KMH, vb, tb - t0)
        for (s1, u1, _), (s2, u2, _) in zip(samples[k + 1:], samples[k + 2:]):
            d += _metres(u1, u2, s2 - s1)
        self.run = Run(elapsed_s=t - t0, distance_m=d, start_alt=alt_m, end_alt=alt_m)
        if any(g for _, _, g in samples[k + 1:]):
            self.run.reasons.add('gap')
        self._t0, self._cross100 = t0, None
        self._begin_gap = {0: gap}
        self.state, self._last = 'run', (t, v2, d)
        self._recent.clear()
        return True

    def _run_step(self, t1, v1, d1, t, v2, d2, gap, alt_m):
        run, t0 = self.run, self._t0
        run.elapsed_s, run.distance_m = t - t0, d2
        if alt_m is not None and '400m' not in run.marks:
            run.end_alt = alt_m  # the slope over the measured distance
        if self._cross100 is None and v1 < 100 <= v2:
            self._cross100 = t1 + _cross(v1, v2, 100) * (t - t1)
            self._begin_gap[100] = gap
        # iTOW keeps speed marks exact across lost samples unless the loss spans a crossing.
        # Distance is integrated, so any loss before a distance mark degrades it.
        others = frozenset(run.reasons - {'gap'})
        for name, low, high in SPEEDS:
            begin = t0 if low == 0 else self._cross100
            if name not in run.marks and begin is not None and v1 < high <= v2:
                lost = gap or self._begin_gap[low]
                run.marks[name] = Mark(t1 + _cross(v1, v2, high) * (t - t1) - begin,
                                       reasons=others | ({'gap'} if lost else set()))
        for name, metres in DISTANCES:
            if name not in run.marks and d1 < metres <= d2:
                f = _cross(d1, d2, metres)
                run.marks[name] = Mark(t1 + f * (t - t1) - t0, v1 + f * (v2 - v1),
                                       reasons=frozenset(run.reasons))
        if v2 < STOP_KMH:
            self._finish()
            self.state, self._still = 'wait', t
            self._recent.append((t, v2, gap))

    def _brake_step(self, t1, v1, t, v2):
        brake = self._brake
        if brake is None:
            if v1 >= 100 > v2:
                t0 = t1 + _cross(v1, v2, 100) * (t - t1)
                self._brake = [t0, _metres(100, v2, t - t0), set()]
            return
        if v2 >= 100:
            self._brake = None
        elif v2 < STOP_KMH:
            at = t1 + _cross(v1, v2, STOP_KMH) * (t - t1)
            mark = Mark(at - brake[0], distance_m=brake[1] + _metres(v1, STOP_KMH, at - t1),
                        reasons=frozenset(brake[2]))
            self._brake = None
            if self.state == 'run':
                self.run.marks[BRAKE] = mark
            else:
                self.run = Run(marks={BRAKE: mark}, reasons=set(brake[2]))
                self._finish()
        else:
            brake[1] += _metres(v1, v2, t - t1)

    def _finish(self):
        run = self.run
        if run is None or not run.marks:
            return
        self.finished.append(run)
        for name, mark in run.marks.items():
            value = self.score(name, mark)
            if not mark.reference and (name not in self.bests or value < self.bests[name]):
                self.bests[name] = value

    @staticmethod
    def score(name, mark):
        """Lower is better: braking by distance, everything else by time."""
        return mark.distance_m if name == BRAKE else mark.time_s

    def load_bests(self, rows):
        """Restore bests from recorded drag CSV rows (dicts)."""
        for row in rows:
            name = row.get('item')
            if name not in ITEMS or row.get('reference'):
                continue
            try:
                value = float(row['distance_m'] if name == BRAKE else row['time_s'])
            except (KeyError, TypeError, ValueError):
                continue
            if value > 0 and (name not in self.bests or value < self.bests[name]):
                self.bests[name] = value
