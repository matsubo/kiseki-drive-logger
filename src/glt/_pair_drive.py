# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One pass over the qualified synthetic pair, on the core's monotonic clock."""

import secrets

from ._demo import MAX_GAP_NS
from ._drive import Drive, _usable
from .analysis import Lap, Sample, Series
from .comparison import LapRecord, begin, demo_records
from .ipc import CoreError
from .lap_session import _DEVICES, _pair_frames, _pair_writer
from .recording import RecordingError


_EXTRA = ('lat_g', 'lon_g', 'combined_g', 'boost_bar', 'pedal_pct', 'throttle_pct', 'intake_c')


def _empty(state):
    return dict(source='synthetic-pair', state=state, lap=None, elapsed_ns=None, previous_ns=None,
                best_ns=None, distance_m=None, split=None, split_ns=None, splits_ns=[None] * 3,
                delta_ns=None, predicted_ns=None)


class _Timing:
    """Observe accepted frames. Never pass the precomputed full current lap to a plan."""

    def __init__(self, envelope):
        self.envelope = envelope
        self.ends = envelope['layout']['sector_ends_m']
        self.history = []
        self.view = _empty('waiting')

    def observe(self, frame):
        elapsed = frame.t_ns - frame.start_ns
        reading = frame.readings['distance_m']
        point = Sample(elapsed, reading.value, reading.device_id, reading.epoch, reading.quality)
        distance = point.value if point.quality == 'valid' else None
        # At an exact received point, one sample suffices for the current side
        # of plan.at. Keep the full observed curve only for the following lap.
        lap = Lap(frame.number, max(1, elapsed), {'distance_m': Series((point,), MAX_GAP_NS)}, synthetic=True)
        current = LapRecord(lap, self.envelope, frame.start_ns, None, 'RUNNING')
        if elapsed == 0:
            self.plan = begin(current, self.history, baseline='previous')
            self.points = []
            self.view = _empty('running')
            self.view['previous_ns'] = self.plan.total_ns
            best = self.plan.bests.session
            self.view['best_ns'] = best.elapsed_ns if best else None
        self.points.append(point)
        estimate = self.plan.at(current, distance) if distance is not None else None
        self.view.update(lap=frame.number, elapsed_ns=elapsed, distance_m=distance,
                         delta_ns=estimate.delta_ns if estimate else None,
                         predicted_ns=estimate.predicted_ns if estimate else None)
        # All three sector markers are actual stations on this synthetic grid.
        if distance in self.ends:
            index = self.ends.index(distance)
            self.view['splits_ns'][index] = elapsed
            self.view.update(split=index + 1, split_ns=elapsed)
        if frame.finish:
            if not self.history:
                finished = Lap(frame.number, elapsed, {'distance_m': Series(self.points, MAX_GAP_NS)}, synthetic=True)
                self.history.append(LapRecord(finished, self.envelope, frame.start_ns, None, 'COMPLETE'))
                self.view.update(state='hold', previous_ns=elapsed, best_ns=elapsed)
            else:
                best = self.view['best_ns']
                self.view.update(state='complete', best_ns=min(elapsed, best) if best else elapsed)


class PairDrive(Drive):
    """Use the ordinary storage guard, operator revisions, stop and privacy policy."""

    def __init__(self, root):
        super().__init__(root, mode='CIRCUIT', gps_hz='MAX')
        current, (prior,) = demo_records()
        self.frames = _pair_frames((current.lap, prior.lap))
        self.upcoming = next(self.frames)
        self.timing = _Timing(current.envelope)
        self.session_id = self.readings = None
        self.inputs.confirmed = False  # Do not infer gear: the trace supplies it directly.

    def _record(self, frame):
        if self.writer is None:
            self.writer = _pair_writer(self.root, root_identity=self._identity)
            self.session_id = self.writer.path.stem
            self.timing.envelope['session']['id'] = self.session_id
            self.revision = secrets.token_hex(16)
        self.gps_received += 1
        frame.record(self.writer)
        self.gps_selected += 1
        self.timing.observe(frame)

    def advance(self, now):
        if type(now) is not int or now < self.now:
            raise ValueError('expected monotonic replay nanoseconds')
        self.now = now
        self.seq += 1
        if not self.stopped and not self.storage_error:
            try:
                self._verify_storage()
            except RecordingError as error:
                self._end(error)
        latest = None
        # Timer wakeups are publication opportunities, not source frames. Drain
        # every due observation with its own original clock, once and in order.
        while self.upcoming is not None and self.upcoming.t_ns <= now:
            latest = self.upcoming
            self.upcoming = next(self.frames, None)
            if not self.stopped and not self.storage_error:
                try:
                    self._record(latest)
                except RecordingError as error:
                    self._end(error)
        if latest is not None:
            self.readings = latest.readings
        self.inputs.update(now, latest.readings.values() if latest else (), _DEVICES)
        if self.readings is not None:
            for key in ('gear', *_EXTRA):
                reading = self.readings[key]
                self.inputs.values[key] = reading.value if _usable(reading, now) else None
        if self.writer is not None:
            if self.upcoming is None:
                self._end()
                self.stopped = True
            else:
                try:
                    self.writer.tick(now)
                    self.last_committed = self.writer.last_committed_seq
                except RecordingError as error:
                    self._end(error)

    def _apply(self, action, confirm, gps_hz):
        if action not in ('stop', 'privacy'):
            raise CoreError('forbidden')
        super()._apply(action, confirm, gps_hz)

    def snapshot(self, public=False):
        view = super().snapshot(public)
        view['gps_hz'] = None  # MAX means source cadence, not the polling frequency.
        if public:
            for key in _EXTRA:
                view['values'].pop(key, None)
            return view
        view.update(replay_pair=True, can_confirm=False, setup_allowed=False, shift_rpm=None)
        if not self.privacy:
            timing = self.timing.view
            if self.storage_error or (self.stopped and timing['state'] != 'complete'):
                timing = _empty('invalid')
            view['timing'] = {**timing, 'splits_ns': timing['splits_ns'].copy()}
            if timing['state'] == 'complete':
                view['session_id'] = self.session_id
        return view
