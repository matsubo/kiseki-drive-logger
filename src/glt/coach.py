# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Preview a closed synthetic sector. Only --run plus fresh terminal approval sends it."""

import argparse
from contextlib import ExitStack, suppress
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from ._recording_db import _directory_lock
from .advice import handoff
from .lap_session import load_laps
from .library import _FOLDERS, _stamp
from .recording import RecordingError


_ENDPOINT = "https://api.anthropic.com"
_MODEL = "claude-haiku-4-5-20251001"
_BUDGET = "0.10"
_TIMEOUT = 60
_MAX_BYTES = 65536
# A local schema, not --json-schema: the latter adds a StructuredOutput tool
# and can cause extra turns. No part of an arbitrary answer is rendered.
_SYSTEM = (
    'Answer the question solely from the supplied synthetic sector aggregates. Return only a single '
    'JSON object without markdown, numbers or prose. Exactly these string fields: "duration" '
    '(selected vs reference: shorter, equal, longer), "minimum" (selected minimum speed vs reference: '
    'lower, equal, higher), "limit" and "follow_up". Choose one relevant unknown and its paired '
    'analysis step: cause / inspect_channels, repeatability / compare_matched_laps, or profile / '
    'overlay_by_distance. Profile means the location or shape of the speed difference. Do not infer causes.'
)
_FOLLOW_UPS = {
    ("cause", "inspect_channels"): (
        "The aggregates cannot identify why a difference occurred.",
        "Inspect pedal position and longitudinal G at matching distances in the sector before attributing a cause.",
    ),
    ("repeatability", "compare_matched_laps"): (
        "Repeatability cannot be established from one pair of laps.",
        "Compare the same sector across several matched laps and check whether the time difference keeps its sign.",
    ),
    ("profile", "overlay_by_distance"): (
        "A minimum does not locate the speed difference or describe the speed profile.",
        "Overlay speed by distance for both laps and locate the largest gap within this sector.",
    ),
}


class CoachError(Exception):
    """Only fixed, safe local messages may be shown to the operator."""


def _snapshot(args):
    path = args.session
    if _FOLDERS["trash"] in (part.casefold() for part in path.parts):
        raise CoachError("trashed session; not sent")
    before = _stamp(path.lstat())
    laps = load_laps(path)
    packet = handoff(laps, lap=args.lap, sector=args.sector, question=args.question)
    other = next(lap.number for lap in laps if lap.number != args.lap)
    if before != _stamp(path.lstat()):
        raise CoachError("session changed")
    return before, other, json.dumps(packet, indent=2, allow_nan=False)


def _program():
    # Managed policy can impose hooks or connectors even under --bare and
    # --safe-mode. Only trusted, unmanaged hosts and API accounts are supported.
    if sys.platform == "darwin":
        import pwd
        base = Path("/Library/Application Support/ClaudeCode")
        prefs = Path("/Library/Managed Preferences")
        user = pwd.getpwuid(os.geteuid()).pw_name
        policies = [p / "com.anthropic.claudecode.plist" for p in (prefs, prefs/user, Path("/Library/Preferences"))]
    elif sys.platform == "linux" and "microsoft" not in os.uname().release.lower():
        base, policies = Path("/etc/claude-code"), []
    else:
        raise CoachError("unsupported platform")
    policies.extend(base / name for name in ("managed-settings.json", "managed-settings.d", "managed-mcp.json"))
    for path in policies:
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise CoachError("managed Claude Code is unsupported")
    cli = shutil.which("claude")
    if not cli or not os.path.isabs(cli):
        raise CoachError("trusted native Claude Code not found on absolute PATH")
    path = Path(cli).resolve(strict=True)
    info = path.stat()
    if info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022:
        raise CoachError("untrusted Claude Code permissions")
    return path, _stamp(info)


def _command(cli):
    return [cli, "--print", "--bare", "--restricted", "--safe-mode", "--no-chrome",
            "--setting-sources", "", "--settings", '{"disableAllHooks":true}',
            "--tools", "", "--disable-slash-commands", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--permission-mode", "dontAsk", "--permission-prompts", "none", "--no-session-persistence",
            "--model", _MODEL, "--max-budget-usd", _BUDGET, "--max-turns", "1",
            "--output-format", "json", "--system-prompt", _SYSTEM]


def _environment(home):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise CoachError("authentication: ANTHROPIC_API_KEY required; not sent")
    return {
        "HOME": home, "TMPDIR": home, "CLAUDE_CONFIG_DIR": os.path.join(home, ".claude"),
        "PATH": os.defpath, "ANTHROPIC_API_KEY": key, "ANTHROPIC_BASE_URL": _ENDPOINT,
        "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1", "CLAUDE_CODE_DISABLE_FEATURE_FLAGS": "1",
        "CLAUDE_CODE_MAX_RETRIES": "0", "CLAUDE_CODE_DISABLE_REFUSAL_FALLBACK": "1",
        "CLAUDE_CODE_DISABLE_NONSTREAMING_FALLBACK": "1", "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK": "1",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "512", "MAX_THINKING_TOKENS": "0",
    }


def _collect(child):
    # Drain both pipes concurrently; communicate() would buffer unlimited data.
    end = monotonic() + _TIMEOUT
    out, err = bytearray(), bytearray()
    with selectors.DefaultSelector() as pipes:
        pipes.register(child.stdout, selectors.EVENT_READ, out)
        pipes.register(child.stderr, selectors.EVENT_READ, err)
        while pipes.get_map():
            remaining = end - monotonic()
            if remaining <= 0:
                raise CoachError("timeout")
            for key, _ in pipes.select(remaining):
                block = os.read(key.fd, 8192)
                if not block:
                    pipes.unregister(key.fd)
                elif len(out) + len(err) + len(block) > _MAX_BYTES:
                    raise CoachError("response too large")
                else:
                    key.data.extend(block)
    try:
        status = child.wait(timeout=max(0, end - monotonic()))
    except subprocess.TimeoutExpired:
        raise CoachError("timeout") from None
    return status, out, err


def _failure(raw, msg=None):
    # Read status from the dedicated API field or a labelled HTTP error, not
    # arbitrary digits in costs, durations, model names or session identifiers.
    parts = [raw.decode("utf-8", errors="replace")]
    if msg is not None:
        status = msg.get("api_error_status")
        if status in (401, 403, 429):
            return CoachError("quota or billing" if status == 429 else "authentication")
        for key in ("subtype", "stop_reason", "error", "result", "errors"):
            value = msg.get(key)
            if isinstance(value, str):
                parts.append(value)
            elif isinstance(value, list):
                parts.extend(v for v in value if isinstance(v, str))
    text = "\n".join(parts).lower()
    code = re.search(r"\b(?:api error|http(?:/[\d.]+)?|status(?: code)?)\s*[:=]?\s*(401|403|429)\b(?!\.\d)", text)
    if code:
        return CoachError("quota or billing" if code[1] == "429" else "authentication")
    for category, markers in (
        ("refused", ("refusal", "refused request")),
        ("authentication", ("authentication", "invalid api key", "invalid x-api-key", "not logged in")),
        ("quota or billing", ("rate_limit", "rate limit", "budget", "billing", "credit balance")),
        ("timeout", ("timeout", "timed out")),
        ("network unavailable", ("enotfound", "econn", "connection error", "network", "fetch failed")),
    ):
        if any(marker in text for marker in markers):
            return CoachError(category)
    return CoachError("Claude Code failed or unsupported")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def _answer(status, out, err, packet):
    try:
        msg = json.loads(out.decode(), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        if status:
            raise _failure(out + b"\n" + err) from None
        raise CoachError("invalid response") from None
    if not isinstance(msg, dict) or msg.get("type") != "result":
        raise CoachError("invalid response")
    if status or msg.get("is_error") is True or msg.get("stop_reason") == "refusal" or msg.get("api_error_status"):
        raise _failure(err, msg)
    usage = msg.get("modelUsage")
    if (msg.get("is_error") is not False or msg.get("subtype") != "success" or msg.get("permission_denials")
            or msg.get("stop_reason") != "end_turn" or type(msg.get("num_turns")) is not int or msg["num_turns"] != 1
            or not isinstance(usage, dict) or usage.keys() != {_MODEL} or not isinstance(usage[_MODEL], dict)
            or type(usage[_MODEL].get("outputTokens")) is not int or usage[_MODEL]["outputTokens"] <= 0):
        raise CoachError("invalid response")
    try:
        answer = json.loads(msg["result"], object_pairs_hook=_unique)
    except (ValueError, TypeError, KeyError, RecursionError):
        raise CoachError("invalid response") from None
    aggregates = packet["aggregates"]
    diff = aggregates["selected_minus_reference"]
    seconds, kmh = diff["duration_s"], diff["minimum_speed_kmh"]
    duration = "shorter" if seconds < 0 else "longer" if seconds > 0 else "equal"
    minimum = "lower" if kmh < 0 else "higher" if kmh > 0 else "equal"
    if (not isinstance(answer, dict) or answer.keys() != {"duration", "minimum", "limit", "follow_up"}
            or not all(isinstance(value, str) for value in answer.values())
            or answer["duration"] != duration or answer["minimum"] != minimum
            or (answer["limit"], answer["follow_up"]) not in _FOLLOW_UPS):
        raise CoachError("unsupported or ungrounded response")
    unknown, advice = _FOLLOW_UPS[answer["limit"], answer["follow_up"]]
    return (f"Claude Code / checked against the preview (selected minus reference)\n"
            f"CALCULATED: sector duration {duration} ({seconds:+.9f} s); "
            f"observed minimum {minimum} ({kmh:+.3f} km/h)\nUNKNOWN: {unknown}\nADVICE: {advice}")


def _send(args, snapshot, program):
    with TemporaryDirectory() as home, ExitStack() as lock:
        # Hold the cooperating reader lock only through dispatch, never during inference.
        lock.enter_context(_directory_lock(args.session.parent, writable=False))
        if _snapshot(args) != snapshot or _program() != program:
            raise CoachError("session or executable changed; not sent")
        with subprocess.Popen(_command(program[0]), cwd=home, env=_environment(home), start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                child.stdin.write(snapshot[2].encode())
                child.stdin.close()
                lock.close()
                result = _collect(child)
            finally:
                if child.returncode is None:
                    with suppress(ProcessLookupError):
                        os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
        if _stamp(args.session.lstat()) != snapshot[0]:
            raise CoachError("evidence changed; response discarded")
        return _answer(*result, json.loads(snapshot[2]))


def _interrupt(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--session", type=Path, required=True, help="closed synthetic pair only")
    parser.add_argument("--lap", type=int, required=True)
    parser.add_argument("--sector", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--question", choices=("difference", "limits"), required=True)
    parser.add_argument("--run", action="store_true", help="request one external call after interactive confirmation")
    args = parser.parse_args()
    args.session = args.session.absolute()
    signal.signal(signal.SIGTERM, _interrupt)
    try:
        snapshot = _snapshot(args)
        print(f"Local preview, not sent. Lap {args.lap} vs {snapshot[1]}, sector {args.sector} / {args.question}.\n"
              f"External: Claude Code -> {_ENDPOINT} / {_MODEL}. Only use an unmanaged host and API account.\n"
              f"ANTHROPIC_API_KEY account billing (not subscription); ${_BUDGET} CLI estimate, not a hard cap.\n"
              f"Claude Code includes API metadata and this fixed instruction:\n{_SYSTEM}\n"
              f"Exact user input:\n{snapshot[2]}", flush=True)
        if not args.run:
            return
        if not sys.stdin.isatty() or not sys.stdout.isatty() or os.ttyname(0) != os.ttyname(1):
            raise CoachError("interactive terminal required; not sent")
        program = _program()
        challenge = "SEND " + secrets.token_hex(4)
        start = monotonic()
        print(f"To authorize this preview once, type {challenge}: ", end="", flush=True)
        if sys.stdin.readline(64) != challenge + "\n" or monotonic() - start > 120:
            raise CoachError("cancelled or expired; not sent")
        print(_send(args, snapshot, program))
    except CoachError as exc:
        parser.exit(1, f"coach: {exc}\n")
    except (OSError, RecordingError, ValueError):
        parser.exit(1, "coach: unavailable or changed synthetic evidence, terminal or CLI\n")
    except KeyboardInterrupt:
        parser.exit(130, "coach: interrupted; a dispatched request may already be billed\n")


if __name__ == "__main__":
    main()
