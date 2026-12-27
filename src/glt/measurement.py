# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Calculate a relative Q87 worksheet. A completed calculation is not authorization."""

import argparse
from collections import Counter
from itertools import pairwise
import json
from pathlib import Path
import sys


_INCIDENTS = ('original_damaged', 'unexplained_loss', 'mistiming', 'unauthorized_send', 'public_road_timing')
_STREAM = 'device channel epoch period_ms input reread'
_MAX_MS = 7 * 24 * 60 * 60 * 1000
_MAX_BYTES = 8 * 1024 * 1024


def _require(condition):
    if not condition:
        raise ValueError('invalid Q87 worksheet')


def _fields(obj, keys):
    _require(isinstance(obj, dict) and obj.keys() == set(keys.split()))


def _number(n, lower=0, upper=_MAX_MS):
    _require(type(n) is int and lower <= n <= upper)
    return n


def _alias(n):
    return _number(n, 1, 65535)


def _array(values, size=None):
    _require(isinstance(values, list) and (size is None or len(values) == size))
    return values


def _interval(values, minimum=0):
    start, end = _array(values, 2)
    return _number(end, _number(start) + minimum) - start


def _seconds(ms):
    return None if ms is None else _number(ms) / 1000


def _startup(data):
    _fields(data, 'boot fix_ms storage_ms recordable_ms')
    _require(data['boot'] in ('cold', 'restart'))
    fix, storage, ready = data['fix_ms'], data['storage_ms'], data['recordable_ms']
    waits = [None if window is None else _interval(window) / 1000 for window in (fix, storage)]
    if ready is not None:
        _number(ready)
    complete = None not in (fix, storage, ready)
    return dict(boot=data['boot'], fix_wait_s=waits[0], storage_check_s=waits[1],
                ready_s=max(fix[1], storage[1], ready) / 1000 if complete else None,
                alerts=[] if complete else ['startup_incomplete'])


def _display(data, window):
    _fields(data, 'frames_ms buttons')
    frames = _array(data['frames_ms'])
    previous = -1
    for t in frames:
        previous = _number(t, previous + 1, window - 1)
    latencies = []
    for pair in _array(data['buttons']):
        pressed, index = _array(pair, 2)
        _number(pressed, 0, window - 1)
        if index is None:
            latencies.append(None)
        else:
            shown = frames[_number(index, 0, len(frames) - 1)]
            latencies.append(_number(shown, pressed) - pressed)
    return dict(fps=len(frames) * 1000 / window, latencies_ms=latencies, not_shown=latencies.count(None))


def _ui(data):
    _fields(data, 'window_ms record web')
    window = _number(data['window_ms'], 1)
    record, web = (_display(data[key], window) for key in ('record', 'web'))
    _require([p for p, _ in data['record']['buttons']] == [p for p, _ in data['web']['buttons']])
    return dict(record=record, web=web, fps_change=web['fps'] - record['fps'],
                alerts=['button_not_shown'] if record['not_shown'] or web['not_shown'] else [])


def _timing(data):
    _fields(data, 'device reference')
    device, ref = data['device'], data['reference']
    for side in (device, ref):
        _fields(side, 'run line direction lap closed valid interval_ms')
        _require(side['run'] in ('A', 'B') and side['direction'] in ('cw', 'ccw'))
        _alias(side['line'])
        _alias(side['lap'])
        _require(type(side['closed']) is bool and type(side['valid']) is bool)
    measured, expected = (_interval(s['interval_ms'], 1) for s in (device, ref))
    if not device['closed'] or not ref['closed']:
        return dict(reason='closed_use_unconfirmed', alerts=['closed_use_unconfirmed'])
    if not device['valid'] or not ref['valid']:
        return dict(reason='invalid_lap')
    identity = ('run', 'line', 'direction', 'lap')
    if any(device[k] != ref[k] for k in identity):
        return dict(reason='reference_mismatch', alerts=['reference_mismatch'])
    error = measured - expected
    return dict(**{k: device[k] for k in identity}, device_ms=measured, reference_ms=expected,
                error_ms=error, absolute_ms=abs(error), alerts=['timing_difference_to_review'] if error else [])


def _stream(data, recovery=False):
    _fields(data, _STREAM + (' mode read_ms committed open_lap lap_after' if recovery else ''))
    result = {key: _alias(data[key]) for key in ('device', 'channel', 'epoch')}
    slots, saved = _array(data['input']), _array(data['reread'])
    period = _number(data['period_ms'], 1)
    _require(len(slots) * period <= _MAX_MS)
    for state in slots:
        _require(state in ('save', 'gap', 'invalid', 'thinned', 'off'))
    seen = {_number(n, 1, len(slots)) for n in saved}
    counts = Counter(slots)
    result.update({k: counts[k] for k in ('gap', 'invalid', 'thinned', 'off')})
    alerts = []
    result.update(selected=counts['save'], period_ms=period, alerts=alerts)
    if recovery:
        _require(data['mode'] in ('shutdown', 'cut') and type(data['open_lap']) is bool)
        committed = _number(data['committed'], 0, len(slots))
        _require(not committed or slots[committed - 1] == 'save')
        lap = data['lap_after']
        result.update(mode=data['mode'], read_s=_seconds(data['read_ms']), committed=committed,
                      open_lap=data['open_lap'], lap_after=lap)
        if data['read_ms'] is None:
            _require(not saved and lap is None)
            alerts.append('recovery_unreadable')
            return dict(result, last_reread=None, lost=None, loss_ms=None, runs_ms=None, loss_rate=None)
        _require(lap in ('COMPLETE', 'OPEN', 'INVALID', None))
        if data['open_lap'] and lap != 'INVALID':
            alerts.append('unfinished_lap_not_invalidated')
    # A non-selected slot separates loss intervals, even when the stream resumes later.
    runs = []
    previous = -1
    first_missing = None
    for n, state in enumerate(slots, 1):
        if state != 'save' or n in seen:
            continue
        if first_missing is None:
            first_missing = n
        if n != previous + 1:
            runs.append(0)
        runs[-1] += period
        previous = n
    last = max(seen, default=None)
    if first_missing is not None:
        if recovery and first_missing <= committed:
            alerts.append('committed_loss')
        # Only the uncommitted tail can be attributed to a forced shutdown.
        if not recovery or data['mode'] == 'shutdown' or first_missing < (last or 0):
            alerts.append('unexplained_loss')
    duplicates = len(saved) - len(seen)
    unexpected = sum(slots[n - 1] != 'save' for n in seen)
    if duplicates or unexpected or any(a > b for a, b in pairwise(saved)):
        alerts.append('reread_mismatch')
    total = sum(runs)
    lost = total // period
    if not recovery and not counts['save']:
        result['reason'] = 'no_selected_frames'
    return dict(result, last_reread=last, duplicates=duplicates, unexpected=unexpected,
                lost=lost, loss_ms=total, runs_ms=runs, loss_rate=lost / counts['save'] if counts['save'] else None)


def _reconnect(data, setup):
    _fields(data, 'device link_ms samples_ms')
    link = data['link_ms']
    link_s = _seconds(link)
    fresh = None
    last = 0
    for row in _array(data['samples_ms']):
        captured, received, valid = _array(row, 3)
        _require(type(valid) is bool and link is not None)
        last = _number(received, max(link, last, _number(captured)))
        if valid and captured >= link and received - captured <= setup['freshness_ms'] and fresh is None:
            fresh = received
    success = fresh is not None and fresh <= setup['deadline_ms']
    return dict(device=_alias(data['device']), link_s=link_s, fresh_s=_seconds(fresh), success=success,
                alerts=[] if success else ['reconnect_timeout'])


def _battery(data):
    _fields(data, 'interval_ms start_pct end_pct brightness_pct devices network stop')
    start = _number(data['start_pct'], 0, 100)
    end = _number(data['end_pct'], 0, start)
    _number(data['brightness_pct'], 0, 100)
    _require(data['network'] in ('off', 'local') and data['stop'] in ('scheduled', 'empty', 'shutdown'))
    devices = _array(data['devices'])
    _require(len({_alias(n) for n in devices}) == len(devices))
    conditions = {k: v for k, v in data.items() if k != 'interval_ms'}
    return dict(conditions, minutes=_interval(data['interval_ms'], 1) / 60000, drop_points=start - end)


def _evidence(data):
    _fields(data, 'source cited')
    source, cited = data['source'], data['cited']
    for side in (source,) if cited is None else (source, cited):
        _fields(side, 'calculation run lap sector value_ms')
        _require(side['run'] in ('A', 'B'))
        for key in ('calculation', 'lap', 'sector'):
            _alias(side[key])
        _number(side['value_ms'], 1)
    errors = ['missing'] if cited is None else [k for k in source if source[k] != cited[k]]
    return dict(run=source['run'], errors=errors, alerts=['evidence_mismatch'] if errors else [])


def _summarize(name, item):
    rows = item['trials']
    n = len(rows)
    item.update(measured=n, status='hold' if n else 'unmeasured', threshold='unknown')
    if name == 'reconnect':
        successes = sum(t['success'] for t in rows)
        item.update(successes=successes, attempts=n, rate=successes / n if n else None)
    elif name == 'evidence':
        matches = sum(not t['errors'] for t in rows)
        item.update(matches=matches, targets=n, rate=matches / n if n else None,
                    errors=dict(Counter(error for t in rows for error in t['errors'])))
    elif name == 'timing':
        errors = [r['error_ms'] for r in rows]
        same_line = len({(r['line'], r['direction']) for r in rows}) == 1
        item['spread_ms'] = max(errors) - min(errors) if same_line and n >= 2 else None


def assess(sheet):
    """Measure one untrusted worksheet. No approved thresholds or real evidence exist yet."""
    _fields(sheet, 'schema phase product_revision operator reviewer setup incidents trials')
    _require(sheet['schema'] == 'glt.q87/1' and sheet['phase'] in ('synthetic', 'preliminary', 'acceptance'))
    for key in ('product_revision', 'operator', 'reviewer'):
        _alias(sheet[key])
    setup = sheet['setup']
    _fields(setup, 'os hardware medium configuration load power input_revision reference_revision deadline_ms freshness_ms')
    for key, value in setup.items():
        _number(value, 1, _MAX_MS if key.endswith('_ms') else 65535)
    phase_reason = {'synthetic': 'synthetic_only', 'preliminary': 'preliminary_only',
                    'acceptance': 'acceptance_not_authorized'}
    blockers = {'thresholds_unapproved', 'hardware_evidence_unverified', phase_reason[sheet['phase']]}
    for incident in _array(sheet['incidents']):
        _fields(incident, 'issue reason')
        _number(incident['issue'], 1, 4)
        _require(incident['reason'] in _INCIDENTS)
        blockers.add(incident['reason'])
    methods = dict(startup=_startup, ui=_ui, timing=_timing, loss=_stream, battery=_battery, evidence=_evidence,
                   recovery=lambda data: _stream(data, recovery=True), reconnect=lambda data: _reconnect(data, setup))
    items = {key: dict(trials=[], excluded=[]) for key in methods}
    numbers, issues = set(), set()
    for trial in _array(sheet['trials']):
        _fields(trial, 'number item issue data')
        number, name, issue = _alias(trial['number']), trial['item'], _number(trial['issue'], 1, 4)
        _require(isinstance(name, str) and name in methods and number not in numbers)
        numbers.add(number)
        row = methods[name](trial['data'])
        blockers.update(row.get('alerts', []))
        group = 'excluded' if 'reason' in row else 'trials'
        items[name][group].append(dict(number=number, issue=issue, **row))
        if group == 'trials':
            issues.add(issue)
    for name, item in items.items():
        _summarize(name, item)
        if not item['measured']:
            blockers.add('unmeasured_' + name)
    missing = sorted({1, 2, 3, 4} - issues)
    if missing:
        blockers.add('missing_issue_evidence')
    context = {k: v for k, v in sheet.items() if k not in ('schema', 'trials')}
    return dict(context, schema='glt.q87-result/1', decision='HOLD', blockers=sorted(blockers),
                missing_issues=missing, items=items,
                pending_r1=['real_ui_with_web', 'closed_independent_timing', 'two_real_sessions_evidence'])


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('worksheet', type=Path)
    args = parser.parse_args()
    try:
        _require(args.worksheet.is_file())
        with args.worksheet.open('rb') as src:
            raw = src.read(_MAX_BYTES + 1)
        _require(len(raw) <= _MAX_BYTES)
        report = assess(json.loads(raw.decode('utf-8'), object_pairs_hook=_unique))
    except (ValueError, OSError, RecursionError):
        parser.exit(2, 'measurement: invalid or unreadable Q87 worksheet\n')
    json.dump(report, sys.stdout, allow_nan=False, indent=2)
    print()


if __name__ == '__main__':
    main()
