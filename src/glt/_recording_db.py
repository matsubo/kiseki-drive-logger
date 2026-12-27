# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""SQLite boundary for an explicitly selected, trusted local developer directory.

Identity checks detect ordinary replacement between commits. They are not a
mount namespace or protection against hostile, concurrent filesystem changes.
"""

from contextlib import ExitStack, contextmanager
import errno
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat


_APP_ID = 0x474C5453  # GLTS
_VERSION = 2
# Exact legacy DDL, accepted only by the explicit read-only migration source.
_V1_SCHEMA = (
    """CREATE TABLE session (
        id TEXT PRIMARY KEY, origin TEXT NOT NULL CHECK(origin='synthetic'),
        state TEXT NOT NULL CHECK(state IN ('recording','closed','recovered')),
        reason TEXT, snapshot TEXT NOT NULL, counts TEXT NOT NULL, streams TEXT NOT NULL,
        last_committed_seq INTEGER)""",
    """CREATE TABLE sample (
        device_id TEXT NOT NULL, epoch INTEGER NOT NULL, seq INTEGER NOT NULL,
        t_ns INTEGER NOT NULL, rx_ns INTEGER NOT NULL, channel TEXT NOT NULL,
        unit TEXT NOT NULL, value, quality TEXT NOT NULL, gps_utc_ns INTEGER,
        PRIMARY KEY(device_id,epoch,seq,channel),
        CHECK((value IS NOT NULL) = (quality='valid')))""",
    "CREATE INDEX timeline ON sample(epoch,t_ns,seq)",
    "CREATE TABLE mode (t_ns INTEGER NOT NULL, name TEXT NOT NULL)",
    """CREATE TABLE lap (no INTEGER PRIMARY KEY, status TEXT NOT NULL
        CHECK(status IN ('RUNNING','COMPLETE','INVALID')), reason TEXT,
        epoch INTEGER, start_ns INTEGER, end_ns INTEGER,
        CHECK((epoch IS NULL) = (start_ns IS NULL)),
        CHECK(end_ns IS NULL OR (start_ns IS NOT NULL AND end_ns > start_ns)))""",
)


_SCHEMA = (
    _V1_SCHEMA[0],
    """CREATE TABLE device (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL)""",
    """CREATE TABLE channel (
        id INTEGER PRIMARY KEY, device INTEGER NOT NULL REFERENCES device,
        key TEXT NOT NULL, unit TEXT NOT NULL, UNIQUE(device,key))""",
    """CREATE TABLE frame (
        id INTEGER PRIMARY KEY, device INTEGER NOT NULL REFERENCES device,
        epoch INTEGER NOT NULL, seq INTEGER NOT NULL, t_ns INTEGER NOT NULL,
        rx_ns INTEGER NOT NULL, gps_utc_ns INTEGER, UNIQUE(device,epoch,seq))""",
    "CREATE INDEX timeline ON frame(epoch,t_ns,seq)",
    "CREATE INDEX device_time ON frame(device,epoch,t_ns)",
    """CREATE TABLE sample (
        frame INTEGER NOT NULL REFERENCES frame, channel INTEGER NOT NULL REFERENCES channel,
        raw, flags TEXT NOT NULL, PRIMARY KEY(frame,channel),
        CHECK((raw IS NOT NULL) = (flags='valid')))""",
    "CREATE INDEX series ON sample(channel,frame)",
    *_V1_SCHEMA[-2:],
)
# Deliberately distinct CHECK constraints: relabelling a bench session cannot
# turn it into a qualifying synthetic one, even when the other tables match.
_SCHEMAS = {"synthetic": _SCHEMA, "bench": (_SCHEMA[0].replace("'synthetic'", "'bench'"), *_SCHEMA[1:])}
_ROWS = """SELECT d.name,f.epoch,f.seq,f.t_ns,f.rx_ns,c.key,c.unit,s.raw,s.flags,f.gps_utc_ns
           FROM frame f JOIN device d ON d.id=f.device
           JOIN sample s ON s.frame=f.id JOIN channel c ON c.id=s.channel"""


class RecordingError(RuntimeError):
    def __init__(self, reason, last_committed_seq=None):
        super().__init__(reason)
        self.reason = reason
        self.last_committed_seq = last_committed_seq


@contextmanager
def storage_errors():
    try:
        yield
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        reason = {sqlite3.SQLITE_FULL: "full", sqlite3.SQLITE_READONLY: "readonly",
                  sqlite3.SQLITE_BUSY: "busy", sqlite3.SQLITE_LOCKED: "busy",
                  sqlite3.SQLITE_NOTADB: "corrupt", sqlite3.SQLITE_CORRUPT: "corrupt"}
        raise RecordingError(reason.get(code, "error")) from exc
    except OSError as exc:
        reason = {errno.ENOSPC: "full", errno.EDQUOT: "full", errno.EROFS: "readonly",
                  errno.EACCES: "readonly", errno.EPERM: "readonly", errno.ENOENT: "missing",
                  errno.ENOTDIR: "mismatch", errno.ELOOP: "mismatch", errno.EEXIST: "exists",
                  errno.EAGAIN: "busy"}
        raise RecordingError(reason.get(exc.errno, "error")) from exc


def _identity(path, *, directory=False, writable=False):
    info = path.lstat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise RecordingError("mismatch")
    if directory:
        if not stat.S_ISDIR(info.st_mode) or path.resolve(strict=True) != path or path == path.parent:
            raise RecordingError("mismatch")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise RecordingError("mismatch")
    if writable and (not info.st_mode & 0o222 or not os.access(path, os.W_OK)):
        raise RecordingError("readonly")
    return info.st_dev, info.st_ino


def _schema(db, origin, legacy=False):
    schema = tuple(r[0] for r in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL"))
    if (db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID or
            db.execute("PRAGMA user_version").fetchone()[0] != (1 if legacy else _VERSION)
            or schema != (_V1_SCHEMA if legacy else _SCHEMAS[origin])):
        raise RecordingError("unsupported")


def _check_space(fd):
    space = os.fstatvfs(fd)
    if space.f_bavail * space.f_frsize < 100 * 1024**2:
        raise RecordingError("full")


@contextmanager
def _directory_lock(root, *, writable):
    """Cooperate with readers, acquisition, recovery and whole-session moves."""
    identity = _identity(root, directory=True, writable=writable)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        lock = fcntl.LOCK_EX if writable else fcntl.LOCK_SH
        fcntl.flock(fd, lock | fcntl.LOCK_NB)
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != identity:
            raise RecordingError("mismatch")
        yield fd, identity
    finally:
        os.close(fd)


@contextmanager
def database(path: Path, *, create=False, writable=False, origin="synthetic", root_identity=None, legacy=False):
    """One cooperating writer or recovery per directory, even between commits."""
    if origin not in _SCHEMAS or (legacy and (create or writable or origin != "synthetic")):
        raise RecordingError("unsupported")
    path = path.absolute()
    root = path.parent
    wal = Path(str(path) + "-wal")
    with storage_errors(), ExitStack() as stack:
        fd, directory = stack.enter_context(_directory_lock(root, writable=writable))
        if root_identity is not None and directory != root_identity:
            raise RecordingError("mismatch")
        if origin == "bench" and stat.S_IMODE(os.fstat(fd).st_mode) != 0o700:
            raise RecordingError("mismatch")
        # Exclusive WAL never needs shared memory or a hot rollback journal.
        if any(os.path.lexists(str(path) + ext) for ext in ("-shm", "-journal")):
            raise RecordingError("mismatch")
        wal_id = None
        if os.path.lexists(wal):
            if create:
                raise RecordingError("exists")
            wal_id = _identity(wal, writable=writable)
        if create:
            _check_space(fd)
            flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            db_fd = os.open(path.name, flags, 0o600, dir_fd=fd)
            try:
                info = os.fstat(db_fd)
                original = info.st_dev, info.st_ino
            finally:
                os.close(db_fd)
        else:
            original = _identity(path, writable=writable)

        def check():
            nonlocal wal_id
            if (_identity(root, directory=True, writable=writable) != directory or
                    _identity(path, writable=writable) != original):
                raise RecordingError("mismatch")
            if wal_id is not None or os.path.lexists(wal):
                current = _identity(wal, writable=writable)
                if wal_id is not None and wal_id != current:
                    raise RecordingError("mismatch")
                wal_id = current
            if writable:
                _check_space(fd)

        check()
        if not create:
            # Read-only SQLite would otherwise create -shm and -wal. The initial
            # checkpoint identifies our schema, but immutable reads ignore WAL:
            # never return that potentially stale snapshot to a caller.
            base = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True, timeout=0)
            try:
                base.execute("PRAGMA trusted_schema=OFF")
                base.execute("PRAGMA temp_store=MEMORY")
                base.execute("PRAGMA foreign_keys=ON")
                _schema(base, origin, legacy)
                if not writable:
                    if wal_id is not None:
                        raise RecordingError("needs_recovery")
                    yield base, check
                    return
                # Checkpointing can leave latest rows only in WAL. Check the
                # stable owner here, and validate the complete state with WAL.
                if base.execute("SELECT id,origin FROM session LIMIT 2").fetchall() != [(path.stem, origin)]:
                    raise RecordingError("mismatch")
                if wal_id is not None and wal.stat().st_size:
                    with wal.open("rb") as stream:
                        if int.from_bytes(stream.read(4), "big") not in (0x377F0682, 0x377F0683):
                            raise RecordingError("corrupt")
            finally:
                base.close()
        db = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=0, isolation_level=None)
        stack.callback(db.close)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA locking_mode=EXCLUSIVE")
        db.execute("PRAGMA synchronous=FULL")
        journal = "PRAGMA journal_mode=WAL" if create else "PRAGMA journal_mode"
        if db.execute(journal).fetchone()[0] != "wal":
            raise RecordingError("unsupported")
        if not create:
            _schema(db, origin)
        yield db, check


def initialize(db, session_id, snapshot, origin="synthetic"):
    with storage_errors():
        db.execute("BEGIN IMMEDIATE")
        db.execute(f"PRAGMA application_id={_APP_ID}")
        db.execute(f"PRAGMA user_version={_VERSION}")
        for sql in _SCHEMAS[origin]:
            db.execute(sql)
        db.execute("INSERT INTO session VALUES(?, ?, 'recording', NULL, ?, '{}', '[]', NULL)",
                   (session_id, origin, json.dumps(snapshot)))
        db.executemany("INSERT INTO device(name,kind) VALUES(?,?)", snapshot["devices"].items())
        db.execute("INSERT INTO mode VALUES(0, ?)", (snapshot["mode"],))
        db.execute("COMMIT")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


class FrameWriter:
    """One channel dictionary per session and bounded frame cache per batch."""
    def __init__(self, db):
        self.db = db
        self.devices = dict(db.execute("SELECT name,id FROM device"))
        self.channels = {}

    def write(self, rows):
        frames = {}

        def samples():
            for name, epoch, seq, t, rx, key, unit, raw, flags, utc in rows:
                device = self.devices[name]
                channel = self.channels.get((device, key))
                if channel is None:
                    cursor = self.db.execute("INSERT INTO channel(device,key,unit) VALUES(?,?,?)", (device, key, unit))
                    channel = self.channels[device, key] = (cursor.lastrowid, unit)
                elif channel[1] != unit:
                    raise RecordingError("mismatch")
                identity = (device, epoch, seq)
                frame = frames.get(identity)
                if frame is None:
                    cursor = self.db.execute(
                        "INSERT INTO frame(device,epoch,seq,t_ns,rx_ns,gps_utc_ns) VALUES(?,?,?,?,?,?) "
                        "ON CONFLICT(device,epoch,seq) DO NOTHING", (*identity, t, rx, utc))
                    if cursor.rowcount:
                        frame = (cursor.lastrowid, t, rx, utc)
                    else:
                        # A field can arrive after an earlier field's commit.
                        frame = self.db.execute("SELECT id,t_ns,rx_ns,gps_utc_ns FROM frame "
                                                "WHERE device=? AND epoch=? AND seq=?", identity).fetchone()
                    frames[identity] = frame
                if frame[1] != t or frame[2] != rx or frame[3] != utc:
                    raise RecordingError("mismatch")
                yield frame[0], channel[0], raw, flags

        self.db.executemany("INSERT INTO sample(frame,channel,raw,flags) VALUES(?,?,?,?)", samples())


def _relations(db, devices, streams):
    if dict(db.execute("SELECT name,kind FROM device")) != devices:
        raise RecordingError("corrupt")
    if db.execute("""SELECT 1 FROM frame WHERE typeof(t_ns)!='integer' OR t_ns<0
                     OR typeof(rx_ns)!='integer' OR rx_ns<0 OR typeof(epoch)!='integer' OR epoch<0
                     OR typeof(seq)!='integer' OR seq<0 OR typeof(gps_utc_ns) NOT IN ('integer','null')
                     OR gps_utc_ns<0 LIMIT 1""").fetchone():
        raise RecordingError("corrupt")
    if db.execute("""SELECT 1 FROM frame f LEFT JOIN sample s ON s.frame=f.id
                     LEFT JOIN channel c ON s.channel=c.id
                     WHERE c.device IS NULL OR f.device<>c.device LIMIT 1""").fetchone():
        raise RecordingError("corrupt")
    # Stream counters are the commit receipt, not a substitute for rereading
    # actual stored values. OFF-only streams have no channel dictionary entry.
    expected = {}
    for stream in streams:
        if not isinstance(stream, dict) or not isinstance(stream.get("counts"), dict):
            raise RecordingError("corrupt")
        counts = stream["counts"]
        selected, missing = counts.get("selected", 0), counts.get("missing", 0)
        if selected or missing:
            source, key = stream.get("device_id"), stream.get("channel")
            if not isinstance(source, str) or not isinstance(key, str) or (source, key) in expected:
                raise RecordingError("corrupt")
            expected[source, key] = (stream.get("unit"), selected, missing, stream.get("last_committed_epoch"),
                                     stream.get("last_committed_seq"))
    query = """WITH totals AS (
                   SELECT channel,count(raw) AS saved,count(*)-count(raw) AS missing,
                          max(CASE WHEN raw IS NOT NULL THEN rowid END) AS last
                   FROM sample GROUP BY channel)
               SELECT d.name,c.key,c.unit,t.saved,t.missing,f.epoch,f.seq FROM channel c
               JOIN device d ON d.id=c.device LEFT JOIN totals t ON t.channel=c.id
               LEFT JOIN sample s ON s.rowid=t.last LEFT JOIN frame f ON f.id=s.frame"""
    for name, key, *receipt in db.execute(query):
        if expected.pop((name, key), None) != tuple(receipt):
            raise RecordingError("corrupt")
    if expected:
        raise RecordingError("corrupt")


def metadata(db, path, origin="synthetic", *, legacy=False):
    if db.execute("PRAGMA quick_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
        raise RecordingError("corrupt")
    rows = db.execute("SELECT * FROM session LIMIT 2").fetchall()
    if len(rows) != 1 or rows[0][0] != path.stem or rows[0][1] != origin:
        raise RecordingError("mismatch")
    name, origin, state, reason, snapshot, counts, streams, last = rows[0]
    try:
        snapshot, counts, streams = json.loads(snapshot), json.loads(counts), json.loads(streams)
    except (ValueError, TypeError) as exc:
        raise RecordingError("corrupt") from exc
    keys = {"vehicle_id", "setup_revision", "devices", "mode", "preset", "rates", "analysis_profile"}
    if isinstance(snapshot, dict) and not legacy:
        keys.update(snapshot.keys() & {"setup_config", "goal_context"})
    if (not isinstance(snapshot, dict) or snapshot.keys() != keys
            or not isinstance(counts, dict) or not isinstance(streams, list)):
        raise RecordingError("corrupt")
    if legacy:
        saved = db.execute("SELECT seq FROM sample WHERE value IS NOT NULL ORDER BY rowid DESC LIMIT 1").fetchone()
        selected = db.execute("SELECT count(value) FROM sample").fetchone()[0]
    else:
        _relations(db, snapshot["devices"], streams)
        saved = db.execute("SELECT f.seq FROM sample s JOIN frame f ON s.frame=f.id "
                           "WHERE s.raw IS NOT NULL ORDER BY s.rowid DESC LIMIT 1").fetchone()
        selected = db.execute("SELECT count(raw) FROM sample").fetchone()[0]
    if last != (saved[0] if saved else None) or selected != counts.get("selected", 0):
        raise RecordingError("corrupt")
    laps = []
    for no, status, why, epoch, start, end in db.execute("SELECT * FROM lap ORDER BY no"):
        lap = {"no": no, "status": status, "reason": why}
        if epoch is not None:
            lap.update(epoch=epoch, start_ns=start, end_ns=end)
        laps.append(lap)
    return {"session_id": name, "origin": origin, "state": state, "reason": reason,
            "last_committed_seq": last, "snapshot": snapshot, "counts": counts, "streams": streams,
            "modes": [list(r) for r in db.execute("SELECT * FROM mode ORDER BY rowid")],
            "laps": laps}
