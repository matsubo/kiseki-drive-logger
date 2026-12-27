# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Persist and reopen the explicitly qualified synthetic comparison, never live data.

Profile glt.synthetic-pair/1 is the closed virtual 1,800 m centerline used by
_demo.traces, with projected metres, the frozen device/unit map and a 250 ms
maximum gap. CIRCUIT, filenames and past permissions are not confirmation.
Each lap occupies an explicit inclusive [start_ns, end_ns] in one epoch.
"""

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ._demo import CHANNELS, MAX_GAP_NS
from .analysis import Lap, Sample, Series, demo_laps
from .recording import Recorder, Sample as Reading, inspect_session, read_samples


_PROFILE = "glt.synthetic-pair/1"
_DEVICES = {"gps": "GPS", "imu": "IMU", "obd": "OBD"}
_RATES = {(device, key): "MAX" for key, (device, _) in CHANNELS.items()}


def record_demo(directory: Path) -> Path:
    """Save both synthetic laps in chronological order in a new session."""
    return _record_pair(directory, demo_laps())


@dataclass(frozen=True, slots=True)
class _PairFrame:
    number: int
    start_ns: int
    t_ns: int
    finish: bool
    readings: dict[str, Reading]

    def record(self, writer):
        if self.t_ns == self.start_ns:
            writer.start_lap(self.number, start_ns=self.start_ns, epoch=0)
        for sample in self.readings.values():
            if writer.append(sample) not in ("selected", "missing"):
                raise ValueError("synthetic observation was not recorded")
        if self.finish:
            writer.finish_lap(end_ns=self.t_ns)


def _pair_frames(laps):
    """One real observation clock across both passes; no fixed-rate resampling."""
    offset = seq = 0
    for lap in reversed(laps):
        # Separate passes: the finish and the next start each have their own fix.
        offset += 1_000_000_000
        streams = [lap.channels[key].samples for key in CHANNELS]
        for frame in zip(*streams, strict=True):
            seq += 1
            t = offset + frame[0].t_ns
            readings = {}
            for key, p in zip(CHANNELS, frame, strict=True):
                if p.t_ns != frame[0].t_ns:
                    raise ValueError("inconsistent synthetic frame clocks")
                readings[key] = Reading(p.source, p.epoch, seq, t, t, key, CHANNELS[key][1], p.value, p.quality)
            yield _PairFrame(lap.number, offset, t, frame[0].t_ns == lap.duration_ns, readings)
        offset += lap.duration_ns


def _pair_writer(directory, *, setup_revision=1, goal_context=None, root_identity=None):
    return Recorder(directory, f"pair-{uuid4().hex}", vehicle_id="virtual-car", setup_revision=setup_revision,
                    mode="CIRCUIT", devices=_DEVICES, rates=_RATES, analysis_profile=_PROFILE,
                    goal_context=goal_context, root_identity=root_identity)


def _record_pair(directory, laps, *, setup_revision=1, goal_context=None):
    with _pair_writer(directory, setup_revision=setup_revision, goal_context=goal_context) as recorder:
        for frame in _pair_frames(laps):
            frame.record(recorder)
    return recorder.path


def _bounds(info):
    settings = info["snapshot"]
    if (info["state"] != "closed" or info["reason"] != "normal" or info["origin"] != "synthetic"
            or settings.get("analysis_profile") != _PROFILE or settings.get("devices") != _DEVICES
            or settings.get("mode") != "CIRCUIT" or info["modes"] != [[0, "CIRCUIT"]] or len(info["laps"]) != 2):
        raise ValueError("not a qualified synthetic pair")
    rates = settings.get("rates")
    if (not isinstance(rates, list) or len(rates) != len(_RATES)
            or any([*key, rate] not in rates for key, rate in _RATES.items())):
        raise ValueError("expected unthinned recording")
    bounds = []
    for lap in info["laps"]:
        epoch, start, end = (lap.get(key) for key in ("epoch", "start_ns", "end_ns"))
        if (lap["status"] != "COMPLETE" or lap["reason"] is not None
                or not all(type(x) is int and x >= 0 for x in (epoch, start, end)) or end <= start
                or (bounds and (epoch, start) <= bounds[-1][1])):
            raise ValueError("incomplete or overlapping lap")
        bounds.append(((epoch, start), (epoch, end)))
    return bounds


def load_laps(path: Path) -> tuple[Lap, Lap]:
    """Read a finalized pair without recovery or writes. Latest lap is primary."""
    info = inspect_session(path)
    bounds = _bounds(info)
    grouped = [{key: [] for key in CHANNELS} for _ in bounds]
    for p in read_samples(path, include_missing=True):
        if CHANNELS.get(p.channel) != (p.device_id, p.unit) or type(p.t_ns) is not int or type(p.epoch) is not int:
            raise ValueError("unexpected stream or clock")
        stamp = p.epoch, p.t_ns
        index = int(stamp >= bounds[1][0])
        start, end = bounds[index]
        if not start <= stamp <= end:
            raise ValueError("observation outside its recorded clock interval")
        grouped[index][p.channel].append(Sample(p.t_ns - start[1], p.value, p.device_id, p.epoch, p.quality))

    # The MAX profile persists every received scalar, even explicit NULLs.
    if sum(len(rows) for lap in grouped for rows in lap.values()) != info["counts"].get("received"):
        raise ValueError("incomplete recording")
    laps = []
    for meta, samples in zip(info["laps"], grouped, strict=True):
        if not all(samples.values()):
            raise ValueError("missing synthetic channel")
        channels = {key: Series(points, MAX_GAP_NS, discrete=key == "gear")
                    for key, points in samples.items()}
        lap = Lap(meta["no"], meta["end_ns"] - meta["start_ns"], channels, synthetic=True)
        if lap.time_at(0) != 0 or lap.time_at(1800) != lap.duration_ns:
            raise ValueError("incomplete centerline or timing evidence")
        laps.append(lap)
    return laps[1], laps[0]
