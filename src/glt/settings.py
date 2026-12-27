# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Committed garage preferences in the workbench's trusted, private directory."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat

from ._recording_db import RecordingError, _directory_lock, _identity


_NAME = ".glt-settings.json"
_MAX_BYTES = 4096
_FIELDS = {"confirmed", "shift", "coolant", "oil", "gps", "obd", "paired", "radio"}
# These choices are also the editor's controls. Keep integer thresholds in
# canonical °C, kPa gauge and tenths of a volt regardless of displayed units.
UNITS = {"speed": ("km/h", "mph"), "engine": ("rpm", "krpm"), "pressure": ("bar", "psi", "kPa"),
         "temperature": ("C", "F"), "economy": ("km/L", "mpg US"), "brightness": ("Day", "Night")}
RATES = {"gps_hz": (None, 1, 5, 10, 25, "MAX", "OFF"),
         "imu_hz": (None, 1, 2, 5, 10, 25, "MAX", "OFF"),
         "rpm_hz": (None, 1, 2, 5, 10, "MAX", "OFF"),
         "temp_hz": (None, 0.2, 1, 2, 5, "MAX", "OFF")}
LIMITS = {"coolant": (0, 160), "oil": (0, 160), "boost": (0, 200), "voltage": (80, 160)}
DISPLAY_DEFAULTS = {key: values[0] for key, values in (UNITS | RATES).items()}
DISPLAY_DEFAULTS.update(auto_gps=False, auto_obd=False, boost=[160, 150, 500], voltage=[120, 130, 1000])
_V2_FIELDS = _FIELDS | DISPLAY_DEFAULTS.keys()


class SettingsError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _valid(config, version=None):
    """Accept historical snapshots by exact field set, never partial upgrades."""
    if type(config) is not dict:
        return False
    legacy = config.keys() == _FIELDS
    if version is not None and version != (1 if legacy else 2):
        return False
    if not legacy:
        if config.keys() != _V2_FIELDS or any(type(config[k]) is not bool for k in ("auto_gps", "auto_obd")):
            return False
        if any(config[k] not in choices for k, choices in UNITS.items()):
            return False
        for key, choices in RATES.items():
            value = config[key]
            if not any(type(value) is type(choice) and value == choice for choice in choices):
                return False
    if type(config["confirmed"]) is not bool or type(config["radio"]) is not bool:
        return False
    shift = config["shift"]
    if type(shift) is not int or not 1000 <= shift <= 8000 or shift % 100:
        return False
    for key, (minimum, maximum) in LIMITS.items():
        if key not in config:
            continue
        limits = config[key]
        if type(limits) is not list or len(limits) != 3 or any(type(n) is not int for n in limits):
            return False
        trigger, clear, hold = limits
        low, high = (trigger, clear) if key == "voltage" else (clear, trigger)
        if not minimum <= low < high <= maximum or not 0 <= hold <= 10000 or hold % 500:
            return False
    # Device indices belong to version 1 of the demo garage. A disabled source
    # (-1) is distinct from selecting a device whose link is currently down.
    paired = config["paired"]
    if (type(paired) is not list or not 2 <= len(paired) <= 5 or paired[:2] != [0, 1]
            or any(type(i) is not int or not 0 <= i <= 4 for i in paired)
            or paired != sorted(set(paired))):
        return False
    for source, choices in ((config["gps"], (0, 2)), (config["obd"], (1, 3, 4))):
        if type(source) is not int or (source != -1 and (source not in choices or source not in paired)):
            return False
    return True


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


@contextmanager
def _locked(root, expected, *, writable):
    try:
        with _directory_lock(root, writable=writable) as (fd, identity):
            if ((expected is not None and identity != expected)
                    or stat.S_IMODE(os.fstat(fd).st_mode) != 0o700):
                raise SettingsError("unavailable")
            yield fd, identity
    except (OSError, RecordingError) as exc:
        raise SettingsError("unavailable") from exc


def _stamp(fd):
    try:
        info = os.stat(_NAME, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > _MAX_BYTES):
        raise SettingsError("unavailable")
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size


def _read(fd):
    stamp = _stamp(fd)
    if stamp is None:
        return {"revision": "0", "config": None}, None
    # On case-insensitive volumes a successful lookup may have matched an alias.
    with os.scandir(fd) as entries:
        if not any(entry.name == _NAME for entry in entries):
            raise SettingsError("unavailable")
    file = os.open(_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(file)
        if (info.st_dev, info.st_ino) != stamp[:2]:
            raise SettingsError("unavailable")
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) != stamp[3] or _stamp(fd) != stamp:
        raise SettingsError("unavailable")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise SettingsError("unavailable") from exc
    if (type(doc) is not dict or doc.keys() != {"version", "generation", "config"}
            or type(doc["version"]) is not int or not _valid(doc["config"], doc["version"])
            or type(doc["generation"]) is not str or len(doc["generation"]) != 32
            or any(c not in "0123456789abcdef" for c in doc["generation"])):
        raise SettingsError("unavailable")
    return {"revision": hashlib.sha256(raw).hexdigest(), "config": doc["config"]}, stamp


def load(root, *, root_identity=None):
    """A read never creates a file or silently resets a damaged configuration."""
    with _locked(Path(root).absolute(), root_identity, writable=False) as (fd, _):
        return _read(fd)[0]


def save(root, revision, config, *, root_identity=None, before_commit=None):
    """Replace a current snapshot; a commit guard may refuse before publication."""
    if type(revision) is not str or not _valid(config):
        raise SettingsError("invalid")
    root = Path(root).absolute()
    with _locked(root, root_identity, writable=True) as (fd, identity):
        current, stamp = _read(fd)
        if revision != current["revision"]:
            raise SettingsError("conflict")
        if config == current["config"]:
            return current
        # Differentiate A → B → A from an untouched snapshot in an older tab.
        generation = secrets.token_hex(16)
        version = 1 if config.keys() == _FIELDS else 2
        if version == 1 and current["config"] and current["config"].keys() != _FIELDS:
            raise SettingsError("invalid")
        raw = json.dumps({"version": version, "generation": generation, "config": config}, sort_keys=True).encode()
        tmp = f"{_NAME}.{generation}"
        file = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(file, "wb") as stream:
                os.fchmod(file, 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(file)
            if _identity(root, directory=True, writable=True) != identity or _stamp(fd) != stamp:
                raise SettingsError("unavailable")
            if before_commit is not None:
                before_commit()
            os.replace(tmp, _NAME, src_dir_fd=fd, dst_dir_fd=fd)
            tmp = None
        finally:
            if tmp is not None:
                os.unlink(tmp, dir_fd=fd)
        os.fsync(fd)
        return {"revision": hashlib.sha256(raw).hexdigest(), "config": config}
