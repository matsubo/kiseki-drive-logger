# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline CLI contract. PATH contains only a disposable protocol peer; no real credentials."""

import errno
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from glt.advice import handoff
from glt.lap_session import load_laps, record_demo


_PEER = '''
import json, os, pathlib, signal, sys
root = pathlib.Path(__file__).parent
args = sys.argv[1:]
packet = sys.stdin.read()
with (root / "sent").open("x") as log:
    json.dump(dict(pid=os.getpid(), packet=packet, args=args, cwd=os.getcwd(),
                   env={k:v for k,v in os.environ.items() if k != "ANTHROPIC_API_KEY"},
                   isolated=os.environ.get("ANTHROPIC_API_KEY")=="offline-sentinel"), log)
'''


MODEL = "claude-haiku-4-5-20251001"


def reply(envelope=None, **changes):
    body = {"duration": "longer", "minimum": "lower", "limit": "repeatability",
            "follow_up": "compare_matched_laps", **changes}
    result = {"type": "result", "subtype": "success", "is_error": False,
              "stop_reason": "end_turn", "num_turns": 1, "result": json.dumps(body),
              "modelUsage": {MODEL: {"inputTokens": 100, "outputTokens": 32}}}
    result.update(envelope or {})
    if result["modelUsage"] is None:
        del result["modelUsage"]
    return f"print({json.dumps(result)!r})"


class CoachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.original = record_demo(Path(tmp.name).resolve())
        cls.packet = handoff(load_laps(cls.original), lap=4, sector=1, question="difference")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = Path(shutil.copy(self.original, self.root))
        self.sent = self.root / "sent"
        self.child = self.root / "claude"
        self.env = {"HOME": str(self.root), "TMPDIR": str(self.root), "PATH": str(self.root),
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    "ANTHROPIC_API_KEY": "offline-sentinel", "ANTHROPIC_BASE_URL": "https://invalid.invalid",
                    "HTTPS_PROXY": "sentinel", "CLAUDE_CODE_USE_BEDROCK": "1", "CLAUDE_CODE_OAUTH_TOKEN": "sentinel",
                    "CLAUDE_CONFIG_DIR": str(self.root / "untrusted"), "NODE_OPTIONS": "sentinel"}
        self.options = ["--session", self.path, "--lap", "4", "--sector", "1", "--question", "difference"]
        self.command = [sys.executable, "-m", "glt.coach"]

    def peer(self, behavior):
        self.child.write_text(f"#!{sys.executable} -I\n" + _PEER + behavior + "\n")
        self.child.chmod(0o700)

    def request(self, answer=None, before=None):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        p = subprocess.Popen([*self.command, *self.options, "--run"], env=self.env, cwd=self.root,
                             stdin=slave, stdout=slave, stderr=slave)
        os.close(slave)
        output = b""
        prompt = False
        try:
            while select.select([master], [], [], 5)[0]:
                try:
                    block = os.read(master, 8192)
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    break
                if not block:
                    break
                output += block
                match = re.search(rb"SEND [a-f0-9]{8}", output)
                if not prompt and match:
                    prompt = True
                    if before:
                        before()
                    os.write(master, (match.group() if answer is None else answer) + b"\n")
            return p.wait(timeout=1), output.decode().replace("\r", "")
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()

    def test_preview_needs_no_credentials_and_pipe_cannot_send(self):
        self.peer(reply())
        preview = subprocess.run([*self.command, *self.options], env={k:v for k,v in self.env.items()
                                 if k != "ANTHROPIC_API_KEY"}, capture_output=True, text=True)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(json.dumps(self.packet, indent=2), preview.stdout)
        for text in ("api.anthropic.com", "ANTHROPIC_API_KEY", "billing", "Lap 4", "sector 1", "not sent"):
            self.assertIn(text, preview.stdout)
        for flags in ([*self.options, "--run"], ["--demo", "--run"], self.options[:-2]):
            result = subprocess.run([*self.command, *flags], env=self.env, input="yes\n", capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sent.exists())

    def test_refusal_or_changed_file_cannot_authorize_even_identical_content(self):
        self.peer(reply())
        code, text = self.request(b"yes")
        self.assertNotEqual(code, 0)
        self.assertIn("cancelled", text)
        replacement = self.root / "another"
        shutil.copy(self.path, replacement)
        code, text = self.request(before=lambda: replacement.replace(self.path))
        self.assertNotEqual(code, 0)
        self.assertIn("changed", text)
        self.assertFalse(self.sent.exists())

    def test_trash_and_unqualified_selections_are_rejected_before_consent(self):
        self.peer(reply())
        for lap in ("4", "23"):
            self.options[3] = lap
            if lap == "4":
                trash = self.root / ".glt-trash"
                trash.mkdir(mode=0o700)
                self.options[1] = Path(shutil.copy(self.path, trash))
            else:
                self.options[1] = self.path
            code, text = self.request()
            self.assertNotEqual(code, 0)
            self.assertNotIn("SEND ", text)
        self.assertFalse(self.sent.exists())

    def test_payload_only_on_stdin_isolated_cli_and_grounded_result(self):
        self.peer(reply())
        code, text = self.request()
        self.assertEqual(code, 0, text)
        self.assertIn("CALCULATED", text)
        self.assertIn("UNKNOWN", text)
        self.assertIn("repeatability", text.lower())
        self.assertIn("ADVICE: Compare the same sector across several matched laps", text)
        sent = json.loads(self.sent.read_text())
        self.assertEqual(json.loads(sent["packet"]), self.packet)
        self.assertIn(sent["packet"].rstrip(), text)
        self.assertTrue(sent["isolated"])
        self.assertFalse(Path(sent["cwd"]).exists())
        env, args = sent["env"], sent["args"]
        self.assertEqual(env["HOME"], sent["cwd"])
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "https://api.anthropic.com")
        self.assertEqual(env["CLAUDE_CODE_MAX_RETRIES"], "0")
        self.assertEqual(env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
        for key in ("HTTPS_PROXY", "NODE_OPTIONS", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_OAUTH_TOKEN", "PYTHONPATH"):
            self.assertNotIn(key, env)
        for flag in ("--print", "--bare", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
                     "--no-session-persistence", "--restricted"):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index("--tools")+1], "")
        self.assertEqual(args[args.index("--max-turns")+1], "1")
        self.assertEqual(args[args.index("--permission-prompts")+1], "none")
        self.assertEqual(args[args.index("--model")+1], MODEL)
        for token in (str(self.path), self.packet["question"], "offline-sentinel"):
            self.assertNotIn(token, repr(args))
        self.assertNotIn("offline-sentinel", text)

    def test_follow_up_is_scoped_to_its_limitation(self):
        for limit, follow_up, explanation in (("profile", "overlay_by_distance", "Overlay speed by distance"),
                                              ("cause", "inspect_channels", "Inspect pedal position")):
            with self.subTest(limit=limit):
                self.sent.unlink(missing_ok=True)
                self.peer(reply(limit=limit, follow_up=follow_up))
                code, text = self.request()
                self.assertEqual(code, 0, text)
                self.assertIn(f"ADVICE: {explanation}", text)

    def test_only_one_turn_with_positive_output_from_the_selected_model_is_accepted(self):
        for fields in ({"num_turns": True}, {"num_turns": 1.0}, {"modelUsage": None}, {"modelUsage": {}},
                       {"modelUsage": {MODEL: {"outputTokens": 0}}}, {"modelUsage": {MODEL: {"outputTokens": True}}},
                       {"modelUsage": {"different": {"outputTokens": 32}}},
                       {"modelUsage": {MODEL: {"outputTokens": 32}, "different": {"outputTokens": 1}}}):
            with self.subTest(fields=fields):
                self.sent.unlink(missing_ok=True)
                self.peer(reply(envelope=fields))
                code, text = self.request()
                self.assertNotEqual(code, 0)
                self.assertIn("invalid response", text)
                self.assertNotIn("ADVICE:", text)

    def test_error_codes_in_unrelated_metadata_do_not_drive_classification(self):
        metadata = {"is_error": True, "total_cost_usd": .00401, "duration_ms": 429,
                    "uuid": "10340f00-0403-4c32-9401-8039ea8ac429", "modelUsage": {"model-403": {}},
                    "request_sent_wall_ms": 174001234401.429}
        for fields, exit_code, category in (({"result": "rate_limit"}, 0, "quota"),
                                            ({"api_error_status": 429, "result": "unavailable"}, 1, "quota"),
                                            ({"errors": ["connection error"], "result": ""}, 1, "network unavailable"),
                                            ({"result": "API Error: 401 Unauthorized"}, 1, "authentication")):
            with self.subTest(fields=fields):
                self.sent.unlink(missing_ok=True)
                self.peer(reply(envelope=metadata | fields) + f"; sys.exit({exit_code})")
                code, text = self.request()
                self.assertNotEqual(code, 0)
                self.assertIn("coach: " + category, text)
                self.assertNotIn("model-403", text)

    def test_provider_output_is_not_a_console_or_command_channel(self):
        for behavior, category in (
                (reply(minimum="higher"), "unsupported"), (reply(extra="MALICIOUS\\x1b[2J"), "unsupported"),
                (reply(limit="profile", follow_up="compare_matched_laps"), "unsupported"),
                (reply(follow_up="MALICIOUS\x1b[2J"), "unsupported"),
                ('print("MALICIOUS")', "invalid"), ('print("MALICIOUS" * 9000)', "large"),
                ('print(\'{"type":"result","is_error":true,"stop_reason":"refusal"}\')', "refused"),
                ('print("MALICIOUS authentication_failed"); sys.exit(1)', "authentication"),
                ('print("MALICIOUS 429 rate_limit",file=sys.stderr);sys.exit(1)', "quota"),
                ('print("MALICIOUS ENOTFOUND",file=sys.stderr);sys.exit(1)', "network")):
            with self.subTest(category=category):
                self.sent.unlink(missing_ok=True)
                self.peer(behavior)
                code, text = self.request()
                self.assertNotEqual(code, 0)
                self.assertIn(category, text)
                self.assertNotIn("MALICIOUS", text)
                self.assertNotIn("Traceback", text)

    def test_timeout_and_interrupt_reap_the_process(self):
        for interrupt in (True, False):
            self.sent.unlink(missing_ok=True)
            self.peer(('os.kill(os.getppid(),signal.SIGINT)\n' if interrupt else '')+'signal.pause()')
            self.command = [sys.executable, "-c", "from glt import coach;coach._TIMEOUT=0.5;coach.main()"]
            code, text = self.request()
            self.assertNotEqual(code, 0)
            self.assertIn("interrupted" if interrupt else "timeout", text)
            with self.assertRaises(ProcessLookupError):
                os.kill(json.loads(self.sent.read_text())["pid"], 0)
