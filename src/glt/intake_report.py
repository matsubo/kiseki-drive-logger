# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Offline review of elapsed-time runs. A session is not a lap or a reference line."""

from collections import defaultdict
from dataclasses import asdict
from importlib.resources import files
import json
import os

from .analysis import Sample as Observation, Series, _CHANNELS, _pairs


def build_series(rows, channel, max_gap_ns, *, start=0):
    def points():
        segment = 0
        for row in rows:
            if row.get('breaks'):
                segment += 1
            quality = row.get('excluded', row['quality'])
            yield Observation(row['t_ns'] - start, row['value'], row['device'], segment, quality)
    return Series(points(), max_gap_ns, discrete=channel in ('gear', 'fix', 'satellites'))


def _panel(streams, start, end, gap):
    duration = end - start
    if duration >= 2**53:
        raise ValueError('duration exceeds exact browser clock')
    channels = []
    for key in _CHANNELS:
        # Multiple receivers stay independent. Only the measurement key leaves this process.
        for rows in streams.get(key, {}).values():
            series = build_series(rows, key, gap, start=start)
            runs = _pairs(series.plot(duration))
            if not runs:
                continue
            if duration:
                stats = asdict(series.stats(duration))
            else:
                values = [point[1] for run in runs for point in run]
                stats = {'minimum': min(values), 'maximum': max(values), 'average': None,
                         'valid_ns': 0, 'coverage': None}
            item = {'key': key, 'runs': runs, 'stats': stats}
            if not series.discrete and len(rows) > 4096 and duration:
                item['plot'] = _pairs(series.plot(duration, 1024))
            channels.append(item)
    return {'duration_ns': duration, 'channels': channels}


def _panels(record):
    epochs = defaultdict(list)
    for row in record['samples']:
        epochs[row['epoch']].append(row)
    streams, end = {}, None
    for epoch in sorted(epochs):
        rows = epochs[epoch]
        first = min(r['t_ns'] for r in rows)
        if end is not None and first <= end:
            # The sample clock restarted. Never invent the length of the outage.
            yield _panel(streams, start, end, record['max_gap_ns'])
            streams, end = {}, None
        if end is None:
            start = first
        end = max(r['t_ns'] for r in rows)
        for row in rows:
            key = row['channel']
            if key in _CHANNELS:
                streams.setdefault(key, {}).setdefault(row['device'], []).append(row)
    yield _panel(streams, start, end, record['max_gap_ns'])


def write_chart(path, record):
    path = path.absolute()
    if path.suffix.lower() != '.html' or path.parent.resolve(strict=True) != path.parent:
        raise ValueError('choose a new physical HTML destination')
    panels = [panel for panel in _panels(record) if panel['channels']]
    if not panels:
        raise ValueError('no available non-location measurements')
    payload = json.dumps({'panels': panels}, allow_nan=False, separators=(',', ':')).replace('<', '\\u003c')
    template = files('glt').joinpath('_intake.html').read_text(encoding='utf-8')
    before, after = template.split('__SESSION_DATA__')
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(before)
            stream.write(payload)
            stream.write(after)
    except OSError:
        path.unlink(missing_ok=True)
        raise
