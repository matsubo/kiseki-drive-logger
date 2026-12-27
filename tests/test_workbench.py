# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
from contextlib import closing
import http.client
import json
from pathlib import Path
import select
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from glt.recording import Recorder, Sample, read_samples


CONFIG = {"confirmed": True, "shift": 6000, "coolant": [105, 100, 1000], "oil": [120, 115, 1500],
          "gps": 0, "obd": 1, "paired": [0, 1], "radio": True}


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.root = self.work / "library"
        self.root.mkdir(mode=0o700)

    def launch(self):
        proc = subprocess.Popen([sys.executable, "-B", "-m", "glt.workbench", "--demo", "--root", self.root],
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, proc)
        self.assertTrue(select.select([proc.stdout], [], [], 8)[0], "server did not publish its URL")
        url = urlsplit(proc.stdout.readline().strip())
        self.assertEqual((url.scheme, url.hostname, url.path, url.query), ("http", "127.0.0.1", "/", ""))
        self.assertTrue(url.port and len(url.fragment) >= 32)
        self.port, self.key, self.origin = url.port, url.fragment, "http://" + url.netloc

    def stop(self, proc):
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=8)
        self.assertFalse(out or err, "unexpected server output after startup")
        self.assertEqual(proc.returncode, 0)

    def request(self, obj=None, *, method="POST", path="/api", headers=None, extra=(), expected=200):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode() if obj is not None else b""
        fields = {"Host": f"127.0.0.1:{self.port}"}
        if method == "POST":
            fields.update({"Origin": self.origin, "X-GLT-Key": self.key, "Content-Type": "application/json",
                           "Content-Length": str(len(body))})
        fields.update(headers or {})
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)) as client:
            client.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for key, value in [*fields.items(), *extra]:
                if value is not None:
                    client.putheader(key, value)
            client.endheaders(body)
            reply = client.getresponse()
            data = reply.read()
        self.assertEqual(reply.status, expected)
        self.assertIn("no-store", reply.getheader("Cache-Control", ""))
        self.assertEqual(reply.getheader("Referrer-Policy"), "no-referrer")
        self.assertEqual(reply.getheader("X-Frame-Options"), "DENY")
        self.assertIsNone(reply.getheader("Access-Control-Allow-Origin"))
        self.assertFalse(self.key.encode() in data or str(self.work).encode() in data, "sensitive data in reply")
        if method == "GET" and expected == 200:
            self.assertIn("text/html", reply.getheader("Content-Type"))
            csp = reply.getheader("Content-Security-Policy")
            for rule in ("default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"):
                self.assertIn(rule, csp)
            return data.decode()
        self.assertIn("application/json", reply.getheader("Content-Type"))
        result = json.loads(data)
        if expected != 200:
            self.assertEqual(set(result), {"error"})
        return result

    def test_rendered_dashboard_get_is_public_but_every_action_needs_origin_host_and_key(self):
        self.launch()
        html = self.request(method="GET", path="/")
        self.assertIn("<canvas", html)
        self.assertIn("connect-src 'self'", html)
        self.assertIn("X-GLT-Key", html)
        self.assertEqual(self.request({"action": "list"}), {"sessions": [], "issues": {}})
        for headers in ({"Host": "localhost"}, {"Host": None}, {"Origin": None}, {"Origin": "null"},
                        {"Origin": "https://elsewhere.invalid"}, {"X-GLT-Key": None}, {"X-GLT-Key": "invalid"},
                        {"Sec-Fetch-Site": "cross-site"}):
            self.request({"action": "list"}, headers=headers, expected=403)
        for header, value in (("Origin", self.origin), ("Host", f"127.0.0.1:{self.port}"), ("X-GLT-Key", "bad")):
            self.request({"action": "list"}, extra=[(header, value)], expected=403)
        self.request(method="GET", path="/", headers={"Host": "elsewhere.invalid"}, expected=403)
        self.request(method="GET", path="/", headers={"Origin": "https://elsewhere.invalid"}, expected=403)
        self.request(method="GET", path="/api", expected=404)
        self.request(method="GET", path="//", expected=404)
        self.request(method="GET", path="/?key=bad", expected=404)
        self.request(method="OPTIONS", path="/api", expected=405)
        self.request({"action": "list"}, path="/api?x=1", expected=404)
        self.request({"action": "list"}, path="/claude", expected=404)

    def test_rejects_malformed_transport_and_json_without_file_side_effects(self):
        self.launch()
        for body in (b"{}", b"[]", b"null", b"\xff", b'{"action":"list","action":"settings"}',
                     b'{"action":"save","revision":"0","config":{"gps":0,"gps":1}}',
                     b'{"action":NaN}', b"[" * 1300 + b"]" * 1300,
                     {"action": "list", "root": str(self.work)}, {"action": "inspect", "id": "abc"},
                     {"action": "protect", "id": "../other", "token": "a" * 64},
                     {"action": "open", "id": [], "token": "a" * 64}, {"action": "save", "config": CONFIG},
                     {"action": "save", "revision": "0", "config": {**CONFIG, "path": "outside"}},
                     {"action": "purge"}, {"action": "claude"}):
            self.request(body, expected=400)
        for headers in ({"Content-Length": None}, {"Content-Length": "-1"}, {"Transfer-Encoding": "chunked"},
                        {"Content-Encoding": "gzip"}, {"Content-Type": "text/plain"}):
            self.request({"action": "settings"}, headers=headers, expected=400)
        self.request({"action": "settings"}, extra=[("Content-Length", "2")], expected=400)
        self.request({"action": "list"}, headers={"Content-Length": "1000000"}, expected=413)
        self.assertEqual(self.request({"action": "settings"}), {"revision": "0", "config": None})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_real_saved_pair_open_moves_stale_selection_and_busy_lock(self):
        report = self.root / "report.html"
        proc = subprocess.run([sys.executable, "-B", "-m", "glt.analysis", "--demo", "--record-dir", self.root,
                               "--output", report], check=True, capture_output=True, text=True, timeout=8)
        path = Path(proc.stdout.strip())
        original = path.stat().st_ino, path.read_bytes()
        self.launch()

        def selection():
            row, = self.request({"action": "list"})["sessions"]
            self.assertEqual(row["id"], path.stem)
            return {"id": row["id"], "token": row["token"]}

        chosen = selection()
        opened = self.request({"action": "open", **chosen})["archive"]
        self.assertEqual(sorted(lap["number"] for lap in opened["laps"]), [3, 4])
        self.assertTrue(all(item["points"] > 0 for item in opened["storage"]))
        report.touch()
        self.request({"action": "open", **chosen}, expected=409)
        chosen = selection()
        with closing(read_samples(path)) as reader:
            next(reader)
            self.request({"action": "trash", **chosen}, expected=409)
        for action, state in (("protect", "protected"), ("unprotect", "active"), ("trash", "trash"), ("restore", "active")):
            result = self.request({"action": action, **chosen})
            self.assertEqual(result, {"id": path.stem, "state": state})
            self.request({"action": "open", **chosen}, expected=409)
            self.request({"action": action, **chosen}, expected=409)
            chosen = selection()
            if state == "protected":
                self.assertEqual(self.request({"action": "open", **chosen})["archive"], opened)
            if state == "trash":
                self.request({"action": "open", **chosen}, expected=409)
        self.assertEqual((path.stat().st_ino, path.read_bytes()), original)

    def test_unknown_session_never_opens_and_writer_blocks_access(self):
        self.launch()
        with Recorder(self.root, "run", devices={"gps": "GPS"}, vehicle_id="example", setup_revision=1) as rec:
            rec.append(Sample("gps", 0, 0, 0, 0, "speed_kmh", "km/h", 10))
            self.request({"action": "list"}, expected=409)
        row, = self.request({"action": "list"})["sessions"]
        self.request({"action": "open", "id": row["id"], "token": row["token"]}, expected=409)
        self.request({"action": "open", "id": "missing", "token": row["token"]}, expected=409)

    def test_revision_conflict_and_root_replacement_never_write_another_library(self):
        self.launch()
        request = {"action": "save", "revision": "0", "config": CONFIG}
        saved = self.request(request)
        self.assertEqual(saved["config"], CONFIG)
        self.assertNotEqual(saved["revision"], "0")
        self.request(request, expected=409)
        self.assertEqual(self.request({"action": "settings"}), saved)
        self.root.rename(self.work / "old")
        self.root.mkdir(mode=0o700)
        for obj in (request, {"action": "settings"}, {"action": "list"}):
            self.request(obj, expected=503)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_replacing_or_exposing_root_cannot_retarget_selected_file(self):
        with Recorder(self.root, "run", devices={"gps": "GPS"}, vehicle_id="example", setup_revision=1) as rec:
            rec.append(Sample("gps", 0, 0, 0, 0, "speed_kmh", "km/h", 10))
        self.launch()
        row, = self.request({"action": "list"})["sessions"]
        move = {"action": "protect", "id": "run", "token": row["token"]}
        self.root.chmod(0o755)
        self.request(move, expected=503)
        self.root.chmod(0o700)
        original = self.root.rename(self.work / "original")
        self.root.symlink_to(original, target_is_directory=True)
        self.request(move, expected=503)
        self.request({"action": "list"}, expected=503)
        self.assertTrue((original / rec.path.name).is_file())
        self.assertFalse((original / ".glt-protected").exists())

    def test_startup_rejects_aliases_missing_or_insecure_roots_without_publishing_a_key(self):
        alias = self.work / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        unsafe = self.work / "public"
        unsafe.mkdir(mode=0o700)
        reserved = self.root / ".glt-trash"
        reserved.mkdir(mode=0o700)
        for root, mode in ((alias, None), (reserved, None), (self.work / "missing", None),
                           (unsafe, 0o755), (unsafe, 0o500)):
            if mode is not None:
                unsafe.chmod(mode)
            proc = subprocess.run([sys.executable, "-B", "-m", "glt.workbench", "--demo", "--root", root],
                                  text=True, capture_output=True, timeout=5)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(proc.stdout)
            self.assertNotIn(str(root), proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
