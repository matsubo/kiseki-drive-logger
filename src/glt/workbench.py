# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Serve the synthetic dashboard to this computer only, until interrupted."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import sys
from threading import BoundedSemaphore
import time

from . import dashboard, library, settings
from ._recording_db import _identity
from .recording import _ID, RecordingError


_CSP = ("default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
_MAX_BODY = 16384
_CHANNELS = ("speed_kmh", "gps_kmh", "obd_kmh", "rpm", "coolant_c", "oil_c", "volts")


class _Blocked(Exception):
    def __init__(self, code, reason):
        self.code, self.reason = code, reason


class _Live:
    """Separate display capabilities; the dashboard credential cannot subscribe."""

    def __init__(self, root, runtime, seconds):
        self.runtime = runtime
        self.identity = _identity(runtime, directory=True)
        if (stat.S_IMODE(runtime.lstat().st_mode) != 0o700 or root.is_relative_to(runtime)
                or runtime.is_relative_to(root)):
            raise RecordingError("mismatch")
        self.html = files(__package__).joinpath("_live.html").read_bytes()
        self.keys = {role: secrets.token_urlsafe(32).encode("ascii") for role in ("ADMIN", "PIT")}
        self.expires = time.monotonic() + seconds
        self.slots = BoundedSemaphore(4)

    def role(self, key):
        if time.monotonic() < self.expires:
            for role in ("PIT", "ADMIN"):
                active = self.keys.get(role)
                if active and secrets.compare_digest(active, key):
                    return role
        return None

    def snapshot(self, role):
        from .ipc import CoreError, status

        if not self.slots.acquire(blocking=False):
            raise _Blocked(503, "busy")
        try:
            if (_identity(self.runtime, directory=True) != self.identity
                    or stat.S_IMODE(self.runtime.lstat().st_mode) != 0o700):
                raise _Blocked(503, "unavailable")
            state = status(self.runtime, public=True, timeout=0.5)
        except CoreError as exc:
            reason = exc.reason if exc.reason in ("timeout", "version") else "unavailable"
            raise _Blocked(503, reason) from exc
        finally:
            self.slots.release()

        if state.get("version") != 1 or state.get("source") != "DEMO":
            raise _Blocked(503, "version")
        if state.get("privacy") is not False:
            raise _Blocked(423, "privacy")
        if state.get("stale") is not False:
            raise _Blocked(503, "waiting" if state.get("reason") == "waiting" else "stale")
        motion = state.get("motion")
        if role != "PIT" and (state.get("parked") is not True or motion != "parked"):
            raise _Blocked(423, "parked_only")
        if role == "EDITOR":
            return
        # OFF is zero. MAX uses 25 for the fixed demo, null for irregular pair input.
        rate = state.get("gps_hz")
        # Never forward an IPC object or a free-form diagnostic to a browser.
        if (motion not in ("unknown", "stationary", "parked", "moving")
                or state.get("mode") not in ("STREET", "CIRCUIT", "TOUGE")
                or state.get("reason") not in (None, "waiting", "stopped", "storage")
                or type(state.get("recording")) is not bool or not isinstance(state.get("values"), dict)
                or "gps_hz" not in state or (rate is not None and (type(rate) is not int or rate not in (0, 1, 5, 10, 25)))
                or any(type(state.get(field)) is not int for field in ("seq", "t_ms"))):
            raise _Blocked(503, "invalid")
        values = {name: state["values"].get(name) for name in _CHANNELS}
        if any(v is not None and (type(v) not in (int, float) or not -1e9 < v < 1e9) for v in values.values()):
            raise _Blocked(503, "invalid")
        return {"role": role, "source": "DEMO", "motion": motion, "mode": state["mode"],
                "recording": state["recording"], "reason": state["reason"], "gps_hz": rate,
                "seq": state["seq"], "t_ms": state["t_ms"], "values": values}


def _invalid_number(value):
    raise ValueError("nonfinite number")


def _editor_payload(root, identity, body, authorize):
    # Check after the entire body arrived. A slow read must still be permitted
    # when sent; a successful write has already passed its guard at commit.
    authorize()
    result = _dispatch(root, identity, body, authorize)
    data = json.dumps(result, allow_nan=False, separators=(",", ":")).encode()
    if body["action"] in ("open", "list", "settings"):
        authorize()
    return data


def _dispatch(root, identity, body, authorize):
    if not isinstance(body, dict) or not isinstance(body.get("action"), str):
        raise ValueError("expected action")
    action = body["action"]
    if action == "settings" and body.keys() == {"action"}:
        return settings.load(root, root_identity=identity)
    if action == "save" and body.keys() == {"action", "revision", "config"}:
        if (not isinstance(body["revision"], str) or not re.fullmatch("0|[0-9a-f]{64}", body["revision"])
                or not isinstance(body["config"], dict)):
            raise ValueError("invalid settings")
        return settings.save(root, body["revision"], body["config"], root_identity=identity, before_commit=authorize)
    if action == "list" and body.keys() == {"action"}:
        return library._survey(root, None, root_identity=identity)[0]
    if (action != "open" and action not in library._MOVES) or body.keys() != {"action", "id", "token"}:
        raise ValueError("unsupported request")
    session_id, token = body["id"], body["token"]
    if (not isinstance(session_id, str) or not _ID.fullmatch(session_id)
            or not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token)):
        raise ValueError("invalid selection")
    result, entries = library._survey(root, session_id, root_identity=identity,
                                      open_token=token if action == "open" else None)
    if action == "open":
        return {"archive": dashboard.archive_payload(result)}
    return library._move(root, action, result["sessions"][0], token, entries, before_commit=authorize)


class _Handler(BaseHTTPRequestHandler):
    # A single bounded request per socket, including for rejected POST bodies.
    timeout = 4

    def log_message(self, *args):
        # Neither the request target nor any request headers belong in a log.
        return

    def _reply(self, status, data, kind="application/json"):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy", _CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _error(self, status, code):
        self._reply(status, json.dumps({"error": code}).encode())

    def send_error(self, code, message=None, explain=None):
        # The standard implementation echoes an untrusted request line in HTML.
        self._error(405 if code == 501 else code, "invalid")

    def _accept(self, path):
        server = self.server
        if ("Upgrade" in self.headers or self.headers.get_all("Host") != [server.host]
                or self.headers.get_all("Sec-Fetch-Site", []) not in ([], ["none"], ["same-origin"])
                or self.headers.get_all("Origin", []) not in ([], [server.origin])):
            self._error(403, "forbidden")
            return False
        # BaseHTTPRequestHandler normalizes leading double slashes. Match the
        # actual target, without decoding, query strings or path aliases.
        if self.path != path or self.requestline.split()[1] != path:
            self._error(404, "invalid")
            return False
        return True

    def do_GET(self):
        if self.server.live and self.path == "/live":
            if self._accept("/live"):
                self._reply(200, self.server.live.html, "text/html")
        elif self._accept("/"):
            self._reply(200, self.server.html, "text/html")

    def do_POST(self):
        live = self.server.live
        display = live and self.path == "/live"
        if not self._accept("/live" if display else "/api"):
            return
        keys = self.headers.get_all("X-GLT-Key", [])
        key = keys[0].encode("latin-1") if len(keys) == 1 else b""
        if display:
            role = live.role(key)
        else:
            role = "EDITOR" if secrets.compare_digest(key, self.server.key) else None
        if not role or self.headers.get_all("Origin") != [self.server.origin]:
            self._error(403, "forbidden")
            return
        lengths = self.headers.get_all("Content-Length", [])
        types = self.headers.get_all("Content-Type", [])
        if (any(h in self.headers for h in ("Transfer-Encoding", "Content-Encoding", "Expect"))
                or len(types) != 1 or types[0].lower() not in ("application/json", "application/json; charset=utf-8")
                or len(lengths) != 1 or not re.fullmatch("[0-9]+", lengths[0])):
            self._error(400, "invalid")
            return
        if len(lengths[0]) > 5 or int(lengths[0]) > _MAX_BODY:
            self._error(413, "invalid")
            return
        try:
            size = int(lengths[0])
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("incomplete request")
            payload = json.loads(raw.decode("utf-8"), object_pairs_hook=settings._unique, parse_constant=_invalid_number)
            if display:
                if payload != {"action": "status"}:
                    raise ValueError("expected status")
                if live.role(key) != role:
                    raise _Blocked(403, "forbidden")
                data = json.dumps(live.snapshot(role), allow_nan=False, separators=(",", ":")).encode()
                if live.role(key) != role:
                    raise _Blocked(403, "forbidden")
            elif live and payload == {"action": "access"}:
                self.server.check_editor()
                data = b'{"parked":true}'
            else:
                data = _editor_payload(self.server.root, self.server.identity, payload, self.server.check_editor)
        except _Blocked as exc:
            self._error(exc.code, exc.reason)
        except settings.SettingsError as exc:
            self._error({"invalid": 400, "conflict": 409, "unavailable": 503}[exc.reason], exc.reason)
        except RecordingError as exc:
            if exc.reason == "busy":
                self._error(409, "busy")
            elif exc.reason in ("unavailable", "changed", "stale", "exists"):
                self._error(409, "conflict")
            else:
                self._error(503, "unavailable")
        except (ValueError, RecursionError):
            self._error(400, "invalid")
        except OSError:
            self._error(503, "unavailable")
        else:
            self._reply(200, data)


class _Server(ThreadingHTTPServer):
    daemon_threads = False  # finish any in-flight storage operation before closing the root

    def __init__(self, root, identity, live):
        self.root, self.identity, self.live = root, identity, live
        self.check_root()
        self.html = dashboard.render_dashboard(workbench=True, runtime=live is not None).encode()
        self.key = secrets.token_urlsafe(32).encode("ascii")
        super().__init__(("127.0.0.1", 0), _Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def check_editor(self):
        self.check_root()
        if self.live:
            self.live.snapshot("EDITOR")

    def check_root(self):
        if (_identity(self.root, directory=True, writable=True) != self.identity
                or stat.S_IMODE(self.root.lstat().st_mode) != 0o700):
            raise RecordingError("mismatch")

    def handle_error(self, request, client_address):
        # Transport failures (e.g. a tab closed mid-response) must not emit a
        # traceback or any socket information. The server closes this connection.
        return


def _launch_live(server, links_fd):
    live = server.live
    editor = f"{server.origin}/#{server.key.decode('ascii')}"
    admin, pit = (f"{server.origin}/live#{live.keys[role].decode('ascii')}" for role in ("ADMIN", "PIT"))
    signal.signal(signal.SIGUSR1, lambda *_: live.keys.pop("PIT", None))
    signal.signal(signal.SIGUSR2, lambda *_: live.keys.pop("ADMIN", None))
    pid = os.getpid()
    if links_fd is None:
        print(f"EDITOR  {editor}\nADMIN view  {admin}\nPIT view  {pit}")
    else:
        with os.fdopen(links_fd, "w", encoding="ascii") as pipe:
            print(editor, admin, pit, sep="\n", file=pipe)
    print(f"Workbench PID {pid} | revoke PIT view: kill -USR1 {pid} | revoke ADMIN view: kill -USR2 {pid}"
          " | stop all including EDITOR: Ctrl+C", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--demo", action="store_true", required=True)
    parser.add_argument("--root", type=Path, required=True, help="existing private local demo directory (0700)")
    parser.add_argument("--runtime", type=Path, help="private core runtime directory for optional live views")
    parser.add_argument("--live-seconds", type=int, help="display link lifetime in seconds (1-3600, default 3600)")
    parser.add_argument("--links-fd", type=int, help="send launch links to this inherited private pipe instead of a TTY")
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        parser.error("unexpected arguments")
    if args.runtime is None and (args.links_fd is not None or args.live_seconds is not None):
        parser.error("live options require --runtime")
    if args.live_seconds is not None and not 1 <= args.live_seconds <= 3600:
        parser.error("display lifetime must be 1-3600 seconds")
    root = args.root.absolute()
    try:
        live = None
        if args.runtime is not None:
            if args.links_fd is None:
                if not sys.stdin.isatty() or not sys.stdout.isatty():
                    parser.error("use a private interactive terminal or --links-fd with a private pipe")
            elif not 3 <= args.links_fd <= 2**31 - 1 or not stat.S_ISFIFO(os.fstat(args.links_fd).st_mode):
                parser.error("launch links require a private pipe")
            live = _Live(root, args.runtime.absolute(), args.live_seconds or 3600)
        # Keep the original inode alive until all request threads have stopped.
        with library._locked(root, writable=True) as handles:
            original = os.fstat(handles["active"])
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            identity = original.st_dev, original.st_ino
            pinned = os.fstat(fd)
            if (pinned.st_dev, pinned.st_ino) != identity:
                raise RecordingError("mismatch")
            with _Server(root, identity, live) as server:
                if live:
                    _launch_live(server, args.links_fd)
                else:
                    print(f"{server.origin}/#{server.key.decode('ascii')}", flush=True)
                server.serve_forever()
        finally:
            os.close(fd)
    except KeyboardInterrupt:
        return
    except (RecordingError, OSError):
        parser.error("cannot start; use an existing private physical demo directory and close other jobs")


if __name__ == "__main__":
    main()
