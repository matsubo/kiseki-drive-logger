# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""One explicitly approved, tool-free Claude Code review using the device's login."""
from contextlib import suppress
import json
import os
import signal
import subprocess
import tempfile
import threading

from glt.coach import CoachError, _collect, _failure, _program, _unique


_REASONS = {
    'gaps': '速度記録に空白があります。欠測中は不明です。',
    'conditions': '記録率から路面や走り方は判断できません。',
    'peaks': '最高温度だけでは高温の継続や原因は不明です。',
}
_CHECKS = {
    'connection': '出発前に速度の取得元と接続を確認しましょう。',
    'sky': '停車中に空の開けた場所で測位を確認しましょう。',
    'pid': '出発前にOBDで温度の更新を確認しましょう。',
    'ambient': '最高温度を比べる前に外気温や暖機の違いを確認しましょう。',
}
_LOGIN = '本体で claude auth login を実行してください'


def _environment():
    # Keep the installed login, never billing keys, alternate endpoints, proxy or plugin overrides.
    return dict(HOME=os.environ['HOME'], PATH=os.defpath, LANG='C.UTF-8',
                ANTHROPIC_BASE_URL='https://api.anthropic.com', DISABLE_AUTOUPDATER='1',
                DISABLE_TELEMETRY='1', DISABLE_ERROR_REPORTING='1', CLAUDE_CODE_DISABLE_AUTO_MEMORY='1',
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', CLAUDE_CODE_DISABLE_FEATURE_FLAGS='1',
                CLAUDE_CODE_MAX_RETRIES='0', CLAUDE_CODE_MAX_OUTPUT_TOKENS='512')


def _command(cli, review):
    # --bare would disable the supported Claude Code login. Do not use API keys.
    prompt = ('記録後の計測確認。今回と前回の集計、目標を読み、次回の記録に最も役立つ注意点と確認事項を1つずつ選ぶ。'
              '速度向上・競争・原因の推測は禁止。不明は0ではない。'
              'reason: gaps=速度の欠測あり, conditions=走行条件は不明, peaks=最高温度は継続時間不明。'
              'focus: connection=接続, sky=GPS受信, pid=OBD温度更新, ambient=外気温や暖機条件。'
              'JSONオブジェクトのみ。キーはreasonとfocus。選択可能な値: '
              f'reason={"|".join(review.reasons)}, focus={"|".join(review.checks)}。')
    return [cli, '--print', '--safe-mode', '--restricted', '--no-chrome', '--setting-sources', '',
            '--settings', '{"disableAllHooks":true}', '--tools', '', '--disable-slash-commands',
            '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}', '--permission-mode', 'dontAsk',
            '--permission-prompts', 'none', '--no-session-persistence', '--max-turns', '1',
            '--output-format', 'json', '--system-prompt', prompt]


def _answer(status, out, err, review):
    try:
        message = json.loads(out.decode(), object_pairs_hook=_unique)
    except ValueError:
        if status:
            raise _failure(out + b'\n' + err) from None
        raise
    if not isinstance(message, dict):
        raise ValueError
    if status or message.get('is_error') or message.get('api_error_status'):
        raise _failure(err, message)
    if (message.get('type') != 'result' or message.get('subtype') != 'success'
            or message.get('is_error') is not False or message.get('num_turns') != 1
            or message.get('permission_denials')):
        raise ValueError
    # Never display arbitrary model-generated instructions, speeds or purported causes.
    answer = json.loads(message['result'], object_pairs_hook=_unique)
    if (not isinstance(answer, dict) or answer.keys() != {'reason', 'focus'}
            or answer['reason'] not in review.reasons or answer['focus'] not in review.checks):
        raise ValueError
    return f"{review.text}\n注意　{_REASONS[answer['reason']]}\n次回　{_CHECKS[answer['focus']]}"


def _kill(proc):
    if proc is not None and proc.returncode is None:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


def ask_claude(review, job):
    cli, _ = _program()
    with tempfile.TemporaryDirectory() as cwd, subprocess.Popen(
            _command(cli, review), cwd=cwd, env=_environment(), start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        job.process = proc
        try:
            if job.stop.is_set():
                raise InterruptedError
            with proc.stdin:
                proc.stdin.write(review.text.encode())
            return _answer(*_collect(proc), review)
        finally:
            _kill(proc)
            job.process = None


class AdviceJob(threading.Thread):
    def __init__(self, session, review):
        super().__init__(name='session-advice', daemon=True)
        self.session, self.review = session, review
        self.stop = threading.Event()
        self.process = None
        self.error = ''
        self.answer = ''

    def cancel(self):
        self.stop.set()
        _kill(self.process)

    def run(self):
        try:
            if not self.stop.is_set():
                self.answer = ask_claude(self.review, self)
        except (TimeoutError, subprocess.TimeoutExpired):
            self.error = 'タイムアウト・通信を確認して再試行'
        except CoachError as exc:
            self.error = {'authentication': _LOGIN, 'quota or billing': 'Claude の利用枠を確認してください',
                          'timeout': 'タイムアウト・通信を確認して再試行',
                          'network unavailable': '通信を確認して再試行',
                          'trusted native Claude Code not found on absolute PATH': '本体に Claude Code を導入してください',
                          }.get(str(exc), 'Claude Code の設定・ログイン状態を確認')
        except (OSError, subprocess.SubprocessError):
            self.error = '通信・Claude Code のログイン状態を確認'
        except (ValueError, KeyError, TypeError, RecursionError):
            self.error = '回答を確認できません・再試行してください'
