# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Prepare a candidate from an Overpass response. Never writes the installed file."""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from urllib.parse import quote


ENDPOINT = 'https://ovp.dresel.systems/api-as/interpreter'
QUERY = '''[out:json][timeout:90];
(node[highway=speed_camera](20,122,46,154);
 rel[type=enforcement][enforcement~"(^|;)maxspeed(;|$)"](20,122,46,154);)->.raw;
area["ISO3166-1"="JP"][admin_level=2]->.jp;
nwr.raw(area.jp)->.found;
(node.found;node(r.found:"device")(area.jp);)->.devices;
(.devices;rel.found;);out body;
(node(r.found:"from");node(r.found:"to"););out skel;
way(bn.devices)[highway];out geom;'''


def bearing(start, end):
    east = (end['lon'] - start['lon']) * math.cos(math.radians(start['lat']))
    north = end['lat'] - start['lat']
    if east or north:
        return str(round(math.degrees(math.atan2(east, north))) % 360)


def approaches(node, relations, roads, nodes):
    # direction=* may describe the lens. Only emit evidenced VEHICLE headings.
    if relations:
        result = []
        for rel in relations:
            members = rel['members']
            starts = [m['ref'] for m in members if m['role'] == 'from' and m['type'] == 'node']
            ends = [m['ref'] for m in members if m['role'] == 'to' and m['type'] == 'node']
            if len(starts) != 1 or len(ends) > 1:
                return
            end = nodes[ends[0]] if ends else node
            result.append((bearing(nodes[starts[0]], end), f"r{rel['id']}"))
        return result
    if len(roads) == 1 and node['tags'].get('direction') != 'both':
        way, i = roads[0]
        step = {'yes': 1, '1': 1, 'true': 1, '-1': -1}.get(way['tags'].get('oneway'))
        geometry = way['geometry']
        if step and 0 < i < len(geometry) - 1:
            return [(bearing(geometry[i - step], geometry[i + step]), f"w{way['id']}")]


def extract(elements):
    nodes = {e['id']: e for e in elements if e['type'] == 'node'}
    devices = {ref for ref, n in nodes.items() if n.get('tags', {}).get('highway') == 'speed_camera'}
    relations = defaultdict(list)
    roads = defaultdict(list)
    for e in elements:
        if e['type'] == 'relation' and e['tags'].get('type') == 'enforcement' and \
                'maxspeed' in e['tags'].get('enforcement', '').split(';'):
            for m in e['members']:
                if m['role'] == 'device' and m['type'] == 'node':
                    if m['ref'] not in devices:
                        raise ValueError(f"Review relation-only device in r{e['id']}")
                    relations[m['ref']].append(e)
        elif e['type'] == 'way':
            for i, ref in enumerate(e['nodes']):
                if ref in devices:
                    roads[ref].append((e, i))

    rows = []
    seen = set()
    for ref in sorted(devices):
        node = nodes[ref]
        lat, lon = node['lat'], node['lon']
        if not (20 <= lat <= 46 and 122 <= lon <= 154) or (lat, lon) in seen:
            raise ValueError(f'Review invalid or duplicate location n{ref}')
        seen.add((lat, lon))
        row = {'osm': f'n{ref}', 'lat': lat, 'lon': lon}
        rels = relations[ref]
        evidence = approaches(node, rels, roads[ref], nodes)
        if evidence and all(angle for angle, _ in evidence):
            row['direction'] = ';'.join(angle for angle, _ in evidence)
            row['direction_source'] = ';'.join(source for _, source in evidence)
        tags = [node['tags'], *(rel['tags'] for rel in rels)]
        limits = {t['maxspeed'] for t in tags if 'maxspeed' in t}
        if len(limits) == 1 and not any('maxspeed:conditional' in t for t in tags):
            limit = limits.pop()
            if limit.isdecimal() and int(limit) > 0:
                row['maxspeed'] = int(limit)
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--url', action='store_true', help='print the Overpass query URL')
    source.add_argument('--input', type=Path, help='saved Overpass JSON; print candidate to stdout')
    args = parser.parse_args()
    if args.url:
        print(f'{ENDPOINT}?data={quote(QUERY, safe="")}')
        return
    data = json.loads(args.input.read_text(encoding='utf-8'))
    if data.get('remark'):
        parser.error(data['remark'])  # Overpass can return partial results with HTTP 200.
    current = Path(__file__).resolve().parents[2] / 'rocknix/cameras.json'
    previous = json.loads(current.read_text(encoding='utf-8'))
    timestamp = data['osm3s']['timestamp_osm_base']
    if timestamp < previous['_timestamp']:
        parser.error('Overpass snapshot is older than the bundle')
    rows = extract(data['elements'])
    missing = {c['osm'] for c in previous['cameras']} - {c['osm'] for c in rows}
    if missing:
        parser.error(f'Review missing nodes before removal: {sorted(missing)}')
    print(json.dumps({
        '_source': f'OpenStreetMap Japan via {ENDPOINT}',
        '_timestamp': timestamp,
        '_copyright': previous['_copyright'],
        '_license': previous['_license'],
        '_direction': 'Vehicle travel, degrees clockwise from true north; source: r=approach, w=oneway',
        'cameras': rows,
    }, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
