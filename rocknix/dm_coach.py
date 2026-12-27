# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline drive goals. Only local labels and measured numbers enter a Claude preview."""
from dataclasses import dataclass
import json

from dm_vehicle import VEHICLE


@dataclass(frozen=True)
class Goal:
    key: str
    label: str
    hint: str

    def value(self, summary):
        if self.key != 'coverage':
            return summary[self.key]
        # Tenths of a percentage point. Never round a shortfall up to the target.
        if summary['duration_ms'] and summary['observed_ms'] and summary['speed_source']:
            return summary['observed_ms'] * 1000 // summary['duration_ms']
        return None

    def reading(self, summary):
        value = self.value(summary)
        if value is None:
            return '不明'
        if self.key == 'coverage':
            pct = f'{value / 10:.1f}%' if value else '<0.1%'
            return f"{summary['speed_source'].upper()} {pct}"
        return f'{value}°C'

    def comparison(self, prior, current):
        a, b = self.value(prior), self.value(current)
        if a is None or b is None:
            delta = 'データ不足・比較できません'
        elif self.key != 'coverage':
            delta = f'{b-a:+d}°C'
        elif prior['speed_source'] != current['speed_source']:
            delta = '取得元が異なり比較できません'
        elif not a or not b:
            delta = '表示精度未満・比較できません'
        else:
            delta = f'{(b-a)/10:+.1f}ポイント'
        return [f'前回目標　{self.label}', f'前回　{self.reading(prior)}',
                f'今回　{self.reading(current)}', f'差　{delta}']

    def encode(self, marker):
        return json.dumps(dict(version=1, drive=marker, model=VEHICLE.model,
                               transmission=VEHICLE.transmission, goal=self.key), separators=(',', ':'))


COVERAGE = Goal('coverage', '速度記録率90%以上', '出発前に接続と受信状態を確認')
COOLANT = Goal('coolant_max_c', '最高水温を確認', '出発前にOBDの水温表示を確認')
OIL = Goal('oil_max_c', '最高油温を確認', '出発前にOBDの油温表示を確認')
GOALS = (COVERAGE, COOLANT, OIL)


def decode_goal(text, marker):
    # Compare canonical encodings. No strings from the card become prompts or instructions.
    return next((goal for goal in GOALS if goal.encode(marker) == text), None)


def default_goal(summary):
    return next((g for g in GOALS if g.value(summary) is not None), COVERAGE)


def goal_lines(goal, summary, comparison, saved):
    number = GOALS.index(goal) + 1
    status = '保存済み' if goal == saved else '次回目標'
    return [f'{status} {number}/{len(GOALS)}　{goal.label}', goal.hint, f'今回　{goal.reading(summary)}',
            *comparison, '条件不明・原因や効果は判定しません']


@dataclass(frozen=True)
class Review:
    text: str
    reasons: tuple[str, ...]
    checks: tuple[str, ...]


def review(summary, comparison, saved):
    """The exact UTF-8 text shown before consent is the entire user message."""
    coverage = COVERAGE.value(summary)
    reasons, checks = [], []
    if coverage is not None:
        if coverage < 1000:
            reasons.append('gaps')
        reasons.append('conditions')
        checks.append('connection')
        if summary['speed_source'] == 'gps':
            checks.append('sky')
    if COOLANT.value(summary) is not None or OIL.value(summary) is not None:
        reasons.append('peaks')
        checks.extend(('pid', 'ambient'))
    if not reasons:
        return None
    lines = [f'今回　速度記録率 {COVERAGE.reading(summary)}',
             f'最高水温 {COOLANT.reading(summary)} / 最高油温 {OIL.reading(summary)}', *comparison,
             f'次回目標　{saved.label if saved else "未設定"}']
    return Review('\n'.join(lines), tuple(reasons), tuple(checks))
