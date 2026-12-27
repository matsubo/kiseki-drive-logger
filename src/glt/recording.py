# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Local recording. One synchronous producer owns the Recorder.

Call tick(rx_ns) during idle periods. Commit every virtual second or 512 inputs,
whichever comes first. last_committed_seq is the source seq of the last selected
scalar in insertion order, not a global sequence; use streams for each source.
No device, permission, job, or session-resumption behavior is implied.
"""

from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass, field
from fractions import Fraction
import json
import math
from pathlib import Path
import re
from threading import get_ident

from . import settings
from ._recording_db import FrameWriter, RecordingError, _ROWS, database, initialize, metadata, storage_errors


_NS = 1_000_000_000
_MODES = {"STREET": (1, 2, 0.2), "TOUGE": (10, 10, 1), "CIRCUIT": (25, "MAX", 1)}
_PRESETS = {"ECO": 1, "NORMAL": 5, "SPORT": 10, "CIRCUIT": 25, "MAX": "MAX", "OFF": "OFF"}
_TEMPS = {"coolant_c", "oil_c", "intake_c"}
_CHANNELS = _TEMPS | {"speed_kmh", "rpm", "gear", "boost_bar", "pedal_pct", "throttle_pct",
                      "lon_g", "lat_g", "combined_g", "distance_m", "x_mm", "y_mm", "vert_g",
                      "roll_dps", "pitch_dps", "yaw_dps", "alt_msl_m", "heading_deg",
                      "lat_deg", "lon_deg", "satellites", "fix", "itow_ms", "utc_valid", "fix_flags",
                      "h_acc_m", "v_acc_m", "speed_acc_kmh", "heading_acc_deg", "pdop", "alt_ellipsoid_m",
                      "accel_x_g", "accel_y_g", "accel_z_g", "gyro_x_dps", "gyro_y_dps", "gyro_z_dps",
                      "request_ns", "rtt_ns", "map_kpa", "baro_kpa", "maf_gps", "timing_deg", "fuel_lph",
                      "load_pct", "fuel_pct", "volts", "ecu_v", "pedal_e_pct", "pedal_f_pct", "lambda_commanded",
                      "utc_flags", "date_flags", "time_acc_ns", "position_flags", "input_v", "obd_pid",
                      *(f"lambda_{i}" for i in range(1, 9))}
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")


def _integer(value):
    return type(value) is int and 0 <= value < 2**63


def _rate(value):
    if value in ("OFF", "MAX"):
        return value
    if type(value) not in (int, float) or not 0 < value <= _NS:
        raise ValueError("expected positive Hz, MAX or OFF")
    return Fraction(str(value))


def _identifier(value):
    return isinstance(value, str) and _ID.fullmatch(value)


def _goal_context(goal, session_id):
    fields = {"schema", "operator", "previous", "change", "surface", "aim_sha256"}
    if (not isinstance(goal, dict) or goal.keys() != fields or goal["schema"] != "glt.goal-context/1"
            or goal["operator"] != "virtual-driver" or goal["change"] not in ("none", "tyres", "damping")
            or goal["surface"] not in ("dry", "wet", "unknown")):
        return False
    previous, digest = goal["previous"], goal["aim_sha256"]
    if previous is None:
        return digest is None and goal["change"] == "none"
    return (isinstance(previous, str) and previous != session_id and re.fullmatch(r"pair-[0-9a-f]{32}", previous)
            and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest))


def _settings(snapshot, session_id):
    """Apply the same settings contract to new sessions and decoded snapshots."""
    devices, revision = snapshot["devices"], snapshot["setup_revision"]
    mode, preset = snapshot["mode"], snapshot["preset"]
    profile, rates = snapshot["analysis_profile"], snapshot["rates"]
    if (not _identifier(snapshot["vehicle_id"]) or not _integer(revision) or revision == 0
            or not isinstance(mode, str) or mode not in _MODES
            or (preset is not None and (not isinstance(preset, str) or preset not in _PRESETS))):
        raise ValueError("invalid synthetic session")
    if (not isinstance(devices, dict) or not 1 <= len(devices) <= 32
            or any(not _identifier(k) or v not in ("GPS", "IMU", "OBD") for k, v in devices.items())):
        raise ValueError("invalid devices")
    # CIRCUIT alone does not qualify a shared virtual centerline for analysis.
    if profile is not None and (profile != "glt.synthetic-pair/1" or mode != "CIRCUIT"):
        raise ValueError("invalid analysis profile")
    if "goal_context" in snapshot and (profile is None or not _goal_context(snapshot["goal_context"], session_id)):
        raise ValueError("invalid synthetic goal")
    if "setup_config" in snapshot and not settings._valid(snapshot["setup_config"]):
        raise ValueError("invalid setup configuration")
    if not isinstance(rates, list):
        raise ValueError("invalid rates")
    overrides = {}
    for entry in rates:
        if not isinstance(entry, list) or len(entry) != 3:
            raise ValueError("invalid rate override")
        device, channel, value = entry
        if (not isinstance(device, str) or device not in devices
                or not isinstance(channel, str) or channel not in _CHANNELS or (device, channel) in overrides):
            raise ValueError("unknown or repeated rate override")
        overrides[device, channel] = _rate(value)
    return overrides


@dataclass(frozen=True, slots=True)
class Sample:
    device_id: str
    epoch: int
    seq: int
    t_ns: int
    rx_ns: int
    channel: str
    unit: str
    value: int | float | None
    quality: str = "valid"
    gps_utc_ns: int | None = None


def _validate_sample(sample, devices):
    if (sample.device_id not in devices or sample.channel not in _CHANNELS
            or not isinstance(sample.unit, str) or not 1 <= len(sample.unit) <= 16
            or not _identifier(sample.quality) or not _integer(sample.seq)
            or not _integer(sample.epoch) or not _integer(sample.t_ns)
            or (sample.gps_utc_ns is not None and not _integer(sample.gps_utc_ns))):
        raise ValueError("invalid sample metadata")
    value = sample.value
    if value is not None and not ((type(value) is int and -2**63 <= value < 2**63)
                                  or (type(value) is float and math.isfinite(value))):
        raise ValueError("invalid sample value")


def gps_samples(frame: dict) -> Iterator[Sample]:
    """Split a glt.synthetic/1 local position into independent recording channels."""
    utc = frame.get("gps_utc_ns") if frame.get("utc_source") == "GPS" else None
    xy = frame.get("xy_mm")
    for i, channel in enumerate(("x_mm", "y_mm")):
        yield Sample(frame["device_id"], frame["epoch"], frame["seq"], frame["t_ns"], frame["rx_ns"],
                     channel, "mm", xy[i] if xy is not None else None, frame["quality"], utc)


@dataclass(slots=True)
class _Stream:
    unit: str
    rate: Fraction | str
    epoch: int = -1
    seq: int = -1
    t_ns: int = 0
    rx_ns: int = 0
    bucket: int | None = None
    selected_seq: int | None = None
    selected_epoch: int | None = None
    counts: Counter = field(default_factory=Counter)

    def select(self, sample, totals, *, sparse):
        if self.rate == "OFF":
            return "off"
        if sample.epoch < self.epoch:
            return "out_of_order"
        if sample.epoch == self.epoch:
            if sample.seq == self.seq:
                return "duplicate"
            if sample.seq < self.seq or sample.t_ns < self.t_ns or sample.rx_ns < self.rx_ns:
                return "out_of_order"
            gap = sample.seq - self.seq - 1
            if gap and not sparse:
                self.counts["input_gaps"] += gap
                totals["input_gaps"] += gap
        else:
            self.bucket = None
        self.epoch, self.seq, self.t_ns, self.rx_ns = sample.epoch, sample.seq, sample.t_ns, sample.rx_ns
        if sample.quality != "valid" or sample.value is None:
            return "missing"
        if self.rate != "MAX":
            # Integer, session-aligned half-open windows; never synthesize empty ones.
            bucket = sample.t_ns * self.rate.numerator // (_NS * self.rate.denominator)
            if bucket == self.bucket:
                return "thinned"
            self.bucket = bucket
        self.selected_epoch, self.selected_seq = sample.epoch, sample.seq
        return "selected"


class Recorder:
    def __init__(self, directory: Path, session_id: str, *, vehicle_id: str, devices: dict[str, str],
                 setup_revision: int, mode="STREET", rates=None, preset=None, origin="synthetic",
                 analysis_profile=None, root_identity=None, setup_config=None, goal_context=None):
        if (origin not in ("synthetic", "bench") or not _identifier(session_id)
                or (origin == "bench" and analysis_profile is not None)):
            raise ValueError("invalid recording origin or session")
        self._origin = origin
        snapshot = {"vehicle_id": vehicle_id, "setup_revision": setup_revision, "devices": devices,
                    "mode": mode, "preset": preset, "analysis_profile": analysis_profile,
                    "rates": [[*key, v] for key, v in (rates or {}).items()]}
        if setup_config is not None:
            snapshot["setup_config"] = setup_config
        if goal_context is not None:
            snapshot["goal_context"] = goal_context
        self._rates = _settings(snapshot, session_id)
        self._profile = analysis_profile
        self._devices = dict(devices)
        self._mode = mode
        self._preset = preset
        self.path = directory.absolute() / f"{session_id}.sqlite3"
        self._thread = get_ident()
        self._streams = {}
        self._pending = []
        self._counts = Counter()
        self._batch_start = None
        self._received = 0
        self._last_seq = self.last_committed_seq = None
        self._mode_start = 0
        self._lap = None
        self._error = None
        with ExitStack() as opening:
            self._db, self._check = opening.enter_context(database(
                self.path, create=True, writable=True, origin=origin, root_identity=root_identity))
            initialize(self._db, session_id, snapshot, origin)
            self._writer = FrameWriter(self._db)
            self._check()
            self._files = opening.pop_all()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None and self._error is None:
            self.close()
        else:
            self._files.close()
            self._error = self._error or "closed"

    def _active(self):
        if self._error or self._thread != get_ident():
            raise RecordingError(self._error or "busy", self.last_committed_seq)

    def _policy(self, device, channel):
        if (device, channel) in self._rates:
            return self._rates[device, channel]
        gps, rpm, temp = _MODES[self._mode]
        if channel == "rpm":
            return _rate(rpm)
        if channel in _TEMPS:
            return _rate(temp)
        if self._devices[device] == "OBD":
            return "MAX"
        return _rate(_PRESETS.get(self._preset, gps))

    def tick(self, rx_ns: int):
        self._active()
        if not _integer(rx_ns):
            raise ValueError("invalid receipt clock")
        if self._batch_start is not None and rx_ns - self._batch_start >= _NS:
            self.flush()

    def append(self, sample: Sample) -> str:
        """Select once per device/channel. Missing rows carry quality, never a stale value."""
        self.tick(sample.rx_ns)
        _validate_sample(sample, self._devices)
        key = sample.device_id, sample.channel
        value = sample.value
        stream = self._streams.get(key)
        if stream is None:
            stream = self._streams[key] = _Stream(sample.unit, self._policy(*key))
        elif stream.unit != sample.unit:
            raise ValueError("unit changed within a stream")
        # Wire OBD numbers responses across PIDs, not per channel. A simulated
        # wire response includes its PID before the corresponding measurement.
        sparse = self._devices[sample.device_id] == "OBD" and (
            self._origin == "bench" or (sample.device_id, "obd_pid") in self._streams)
        decision = stream.select(sample, self._counts, sparse=sparse)
        for counts in (stream.counts, self._counts):
            counts["received"] += 1
            counts[decision] += 1
        if decision in ("selected", "missing"):
            if decision == "selected":
                self._last_seq = sample.seq
            else:
                value = None
            quality = "missing" if value is None and sample.quality == "valid" else sample.quality
            self._pending.append((sample.device_id, sample.epoch, sample.seq, sample.t_ns, sample.rx_ns,
                                  sample.channel, sample.unit, value, quality, sample.gps_utc_ns))
        if self._batch_start is None:
            self._batch_start = sample.rx_ns
        self._received += 1
        if self._received >= 512:
            self.flush()
        return decision

    def set_mode(self, mode: str, t_ns: int):
        self._active()
        if mode in ("HISTORY", "DEVICES", "SETTINGS") or mode == self._mode or self._lap is not None:
            return
        if self._profile or mode not in _MODES or not _integer(t_ns) or t_ns < self._mode_start:
            raise ValueError("invalid mode boundary")
        self._commit("INSERT INTO mode VALUES(?, ?)", (t_ns, mode))
        self._mode, self._mode_start = mode, t_ns
        for key, stream in self._streams.items():
            rate = self._policy(*key)
            if rate != stream.rate:
                stream.rate, stream.bucket = rate, None

    def start_lap(self, no: int, *, start_ns=None, epoch=None):
        if (self._origin != "synthetic" or self._mode != "CIRCUIT" or self._lap is not None
                or not _integer(no) or no == 0):
            raise ValueError("invalid lap start")
        if self._profile or start_ns is not None or epoch is not None:
            if not _integer(start_ns) or not _integer(epoch):
                raise ValueError("expected lap start and clock epoch")
        self._commit("INSERT INTO lap(no,status,epoch,start_ns) VALUES(?, 'RUNNING', ?, ?)",
                     (no, epoch, start_ns))
        self._lap = no, start_ns

    def finish_lap(self, *, end_ns=None):
        if self._lap is None:
            raise ValueError("no active lap")
        no, start_ns = self._lap
        if start_ns is not None or end_ns is not None:
            if start_ns is None or not _integer(end_ns) or end_ns <= start_ns:
                raise ValueError("invalid lap end")
        self._commit("UPDATE lap SET status='COMPLETE', end_ns=? WHERE no=?", (end_ns, no))
        self._lap = None

    def flush(self):
        self._commit()

    def _commit(self, sql=None, args=(), *, reason=None):
        self._active()
        streams = [{"device_id": device, "channel": channel, "unit": s.unit, "counts": s.counts,
                    "last_committed_epoch": s.selected_epoch, "last_committed_seq": s.selected_seq}
                   for (device, channel), s in self._streams.items()]
        try:
            with storage_errors():
                self._check()
                db = self._db
                db.execute("BEGIN IMMEDIATE")
                self._writer.write(self._pending)
                if sql:
                    db.execute(sql, args)
                if reason:
                    db.execute("UPDATE lap SET status='INVALID', reason=? WHERE status='RUNNING'", (reason,))
                db.execute("UPDATE session SET state=?, reason=?, counts=?, streams=?, last_committed_seq=?",
                           ("closed" if reason else "recording", reason, json.dumps(self._counts),
                            json.dumps(streams), self._last_seq))
                db.execute("COMMIT")
        except RecordingError as exc:
            self._error = exc.reason
            self._files.close()  # SQLite rolls back any unfinished transaction.
            self._pending.clear()
            raise RecordingError(exc.reason, self.last_committed_seq) from exc
        self.last_committed_seq = self._last_seq
        self._pending.clear()
        self._batch_start = None
        self._received = 0

    def close(self, *, reason="normal"):
        if reason not in ("normal", "power_loss"):
            raise ValueError("invalid shutdown reason")
        self._commit(reason=reason)
        self._error = "closed"
        self._files.close()


def _checked_metadata(db, path, origin="synthetic", *, legacy=False):
    info = metadata(db, path, origin, legacy=legacy)
    if origin == "bench" and (info["snapshot"]["analysis_profile"] is not None or info["laps"]):
        raise RecordingError("corrupt")
    try:
        _settings(info["snapshot"], info["session_id"])
    except ValueError as exc:
        raise RecordingError("corrupt") from exc
    return info


def _decoded(row, devices):
    sample = Sample(*row)
    if not _integer(sample.rx_ns):
        raise RecordingError("corrupt")
    try:
        _validate_sample(sample, devices)
    except ValueError as exc:
        raise RecordingError("corrupt") from exc
    return sample


def read_samples(path: Path, *, include_missing=False, origin="synthetic") -> Iterator[Sample]:
    """Yield selected values by (epoch,t_ns,seq), optionally including explicit NULL gaps."""
    with database(path, origin=origin) as (db, _):
        devices = _checked_metadata(db, path, origin)["snapshot"]["devices"]
        where = "" if include_missing else " WHERE s.raw IS NOT NULL"
        for row in db.execute(_ROWS + where + " ORDER BY f.epoch,f.t_ns,f.seq,s.rowid"):
            yield _decoded(row, devices)


def inspect_session(path: Path, *, origin="synthetic") -> dict:
    with database(path, origin=origin) as (db, _):
        return _checked_metadata(db, path, origin)


def recover(path: Path, *, origin="synthetic") -> dict:
    """Validate before any writable open. Never resume acquisition or restore permissions."""
    with database(path, writable=True, origin=origin) as (db, check):
        info = _checked_metadata(db, path, origin)
        if info["state"] != "recording":
            return info
        check()
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE lap SET status='INVALID', reason='interrupted' WHERE status='RUNNING'")
        db.execute("UPDATE session SET state='recovered', reason='interrupted'")
        db.execute("COMMIT")
        return _checked_metadata(db, path, origin)


def _copy_v1(old, target, info):
    """Copy retained observations in original insertion order, without reselection."""
    with database(target, create=True, writable=True) as (db, check):
        snapshot = info["snapshot"]
        initialize(db, info["session_id"], snapshot)
        writer = FrameWriter(db)
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM mode")
        db.executemany("INSERT INTO mode VALUES(?,?)", info["modes"])
        db.executemany("INSERT INTO lap VALUES(?,?,?,?,?,?)", old.execute("SELECT * FROM lap"))
        rows = old.execute("SELECT * FROM sample ORDER BY rowid")
        while batch := rows.fetchmany(512):
            for row in batch:
                _decoded(row, snapshot["devices"])
            writer.write(batch)
        db.execute("UPDATE session SET state=?,reason=?,counts=?,streams=?,last_committed_seq=?",
                   (info["state"], info["reason"], json.dumps(info["counts"]), json.dumps(info["streams"]),
                    info["last_committed_seq"]))
        check()
        db.execute("COMMIT")
        if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise RecordingError("busy")
    # Reopen the checkpoint without WAL. Verify metadata, gaps, values, types
    # and clocks before the destination can be seen as a library session.
    with database(target) as (db, _):
        if _checked_metadata(db, target) != info:
            raise RecordingError("corrupt")
        before = old.execute("SELECT * FROM sample ORDER BY rowid")
        after = db.execute(_ROWS + " ORDER BY s.rowid")
        for a, b in zip(before, after, strict=True):
            if a != b or type(a[7]) is not type(b[7]):
                raise RecordingError("corrupt")


def _migrate(source, output):
    import os
    import stat
    from tempfile import TemporaryDirectory

    from ._recording_db import _directory_lock, _identity
    from .library import _rename_exclusive

    if source.suffix != ".sqlite3" or not _identifier(source.stem) or output == source.parent:
        raise ValueError("invalid source or output")
    with database(source, legacy=True) as (old, check), _directory_lock(output, writable=True) as (fd, identity):
        if (stat.S_IMODE(source.parent.stat().st_mode) != 0o700 or stat.S_IMODE(source.stat().st_mode) != 0o600
                or stat.S_IMODE(os.fstat(fd).st_mode) != 0o700):
            raise RecordingError("mismatch")
        info = _checked_metadata(old, source, legacy=True)
        if (info["state"], info["reason"]) not in (("closed", "normal"), ("closed", "power_loss"),
                                                 ("recovered", "interrupted")):
            raise RecordingError("unfinished")
        if any(os.path.lexists(output / (source.name + ext)) for ext in ("", "-wal", "-shm", "-journal")):
            raise RecordingError("exists")
        with TemporaryDirectory(dir=output) as stage:
            folder = Path(stage)
            _copy_v1(old, folder / source.name, info)
            check()
            if _identity(output, directory=True, writable=True) != identity:
                raise RecordingError("mismatch")
            with _directory_lock(folder, writable=True) as (staged, _):
                _rename_exclusive(staged, fd, source.name)
                os.fsync(fd)


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Copy a concluded synthetic v1 session to v2.", allow_abbrev=False)
    parser.add_argument("action", choices=["migrate"])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="separate existing private directory")
    parser.add_argument("--consent", required=True, action="store_true")
    args = parser.parse_args()
    try:
        _migrate(args.source.absolute(), args.output.absolute())
    except (ValueError, OSError, RecordingError):
        parser.error("cannot migrate; check the checkpointed v1 source and private output directory")
    print('{"schema":2,"copied":true}')


if __name__ == "__main__":
    main()
