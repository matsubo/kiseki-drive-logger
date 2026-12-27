# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Local synthetic session filer for a trusted, cooperating developer directory.

States are locations, never DB edits or aliases. A token binds one choice to the
current inventory; it is neither authentication nor filesystem access control.
"""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys

from ._recording_db import _directory_lock, _identity, storage_errors
from .lap_session import load_laps
from .recording import _ID, RecordingError, inspect_session, read_samples


_FOLDERS = {"active": "", "protected": ".glt-protected", "trash": ".glt-trash"}
_MOVES = {"protect": ("active", "protected"), "unprotect": ("protected", "active"),
          "trash": ("active", "trash"), "restore": ("trash", "active")}
_SUFFIX = ".sqlite3"


@contextmanager
def _locked(root, *, writable):
    if any(part.casefold() in _FOLDERS.values() for part in root.parts):
        raise RecordingError("mismatch")
    with storage_errors(), ExitStack() as stack:
        handles = {}
        for state, folder in _FOLDERS.items():
            path = root / folder
            if folder and not os.path.lexists(path):
                continue
            fd, identity = stack.enter_context(_directory_lock(path, writable=writable))
            if folder and (identity[0] != os.fstat(handles["active"]).st_dev or os.fstat(fd).st_mode & 0o077):
                raise RecordingError("mismatch")
            handles[state] = fd
        yield handles


def _stamp(info):
    # Reading may change atime. Replacement, renames and in-place edits matter.
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _inventory(root, handles):
    entries = {}
    for state, fd in handles.items():
        folder = root / _FOLDERS[state]
        info = os.fstat(fd)
        if _identity(folder, directory=True) != (info.st_dev, info.st_ino):
            raise RecordingError("mismatch")
        entries[state, ""] = _stamp(info)
        for name in sorted(os.listdir(fd)):
            entries[state, name] = _stamp(os.stat(name, dir_fd=fd, follow_symlinks=False))
    return entries


def _summary(path, state):
    info = inspect_session(path)
    if (info["state"], info["reason"]) not in (("closed", "normal"), ("closed", "power_loss"),
                                             ("recovered", "interrupted")):
        raise RecordingError("unfinished")
    counts = info["counts"]
    selected, missing = counts.get("selected", 0), counts.get("missing", 0)
    if not all(type(x) is int and x >= 0 for x in (selected, missing)):
        raise RecordingError("corrupt")
    # Only the explicitly qualified virtual pair can establish a comparable lap.
    best = laps = None
    if (info["snapshot"]["analysis_profile"] and info["reason"] == "normal"
            and len(info["laps"]) == 2 and all(lap["status"] == "COMPLETE" for lap in info["laps"])):
        laps = load_laps(path)
        if state != "trash":
            lap = min(laps, key=lambda item: item.duration_ns)
            best = {"lap": lap.number, "duration_ns": lap.duration_ns}
    elif sum(1 for _ in read_samples(path, include_missing=True)) != selected + missing:
        raise RecordingError("corrupt")
    return {"id": path.stem, "state": state, "recording_state": info["state"], "size_bytes": path.stat().st_size,
            "counts": {"samples": selected, "missing": missing, "laps": len(info["laps"])}, "best": best}, laps


def _survey(root, requested, *, root_identity=None, open_token=None):
    """Resolve a selection and optional lap payload in the same locked snapshot."""
    with _locked(root, writable=False) as handles:
        entries = _inventory(root, handles)
        if root_identity is not None and entries["active", ""][:2] != root_identity:
            raise RecordingError("mismatch")
        generation = hashlib.sha256(repr(entries).encode()).digest()
        names = Counter(name.casefold() for _, name in entries)
        sessions, issues = [], Counter()
        for state, name in entries:
            if not name.endswith(_SUFFIX):
                continue
            session_id = name[:-len(_SUFFIX)]
            if requested is not None and session_id != requested:
                continue
            key = name.casefold()
            if not _ID.fullmatch(session_id) or names[key] != 1:
                issues["conflict"] += 1
                continue
            if any(key + ext in names for ext in ("-wal", "-shm", "-journal")):
                issues["sidecar"] += 1
                continue
            path = root / _FOLDERS[state] / name
            try:
                row, laps = _summary(path, state)
                with path.open("rb") as src:
                    digest = hashlib.file_digest(src, "sha256")
            except (RecordingError, ValueError, OSError):
                issues["unavailable"] += 1
                continue
            digest.update(generation)
            digest.update(session_id.encode())
            row["token"] = digest.hexdigest()
            sessions.append(row)
        if entries != _inventory(root, handles):
            raise RecordingError("changed")
        if requested is not None and not sessions:
            raise RecordingError("unavailable")
        if open_token is not None:
            if (requested is None or row["token"] != open_token or row["best"] is None
                    or row["state"] == "trash"):
                raise RecordingError("stale")
            return laps, entries
        return {"sessions": sessions, "issues": issues}, entries


def _rename_exclusive(source, destination, filename):
    # POSIX rename replaces the target, even after an existence check. Never
    # emulate a move with link/unlink or fall back to a replacing rename.
    api = {"darwin": ("renameatx_np", 0x04), "linux": ("renameat2", 1)}.get(sys.platform)
    if api is None:
        raise RecordingError("unsupported")
    rename = getattr(ctypes.CDLL(None, use_errno=True), api[0], None)
    if rename is None:
        raise RecordingError("unsupported")
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    name = os.fsencode(filename)
    if rename(source, name, destination, name, api[1]) != 0:
        raise OSError(ctypes.get_errno(), "exclusive move failed")


def _move(root, action, row, token, entries, *, before_commit=None):
    source, dest = _MOVES[action]
    if token != row["token"] or row["state"] != source:
        raise RecordingError("stale")
    name = row["id"] + _SUFFIX
    # Survey uses normal shared SQLite readers. Recheck the whole generation
    # under exclusive directory locks before creating anything or moving a file.
    with _locked(root, writable=True) as handles, ExitStack() as stack:
        if entries != _inventory(root, handles):
            raise RecordingError("changed")
        path = root / _FOLDERS[source] / name
        _identity(path, writable=True)
        if dest not in handles:
            if before_commit is not None:
                before_commit()
            os.mkdir(_FOLDERS[dest], mode=0o700, dir_fd=handles["active"])
            os.fsync(handles["active"])
            handles[dest], _ = stack.enter_context(_directory_lock(root / _FOLDERS[dest], writable=True))
        if _stamp(os.stat(name, dir_fd=handles[source], follow_symlinks=False)) != entries[source, name]:
            raise RecordingError("changed")
        if before_commit is not None:
            before_commit()
        _rename_exclusive(handles[source], handles[dest], name)
        os.fsync(handles[dest])
        os.fsync(handles[source])
    return {"id": row["id"], "state": dest}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--root", type=Path, required=True, help="existing local development library")
    parser.add_argument("action", choices=("list", "inspect", *_MOVES))
    parser.add_argument("session_id", nargs="?")
    parser.add_argument("--confirm", help="exact token from a current list or inspect")
    try:
        args, extra = parser.parse_known_args(argv)
        if (extra or (args.action == "list") != (args.session_id is None)
                or (args.session_id is not None and not _ID.fullmatch(args.session_id))
                or (args.action in _MOVES) != (args.confirm is not None)):
            parser.error("use list, inspect ID, or ACTION ID --confirm TOKEN")
        root = args.root.absolute()
        result, entries = _survey(root, args.session_id)
        if args.session_id is not None:
            result = result["sessions"][0]
        if args.action in _MOVES:
            result = _move(root, args.action, result, args.confirm, entries)
    except (argparse.ArgumentError, RecordingError, OSError, ValueError):
        parser.error("library unavailable or selection changed; close readers/writers and inspect again")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
