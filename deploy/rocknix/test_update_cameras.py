# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
import unittest

from update_cameras import extract


def node(ref, lat, **tags):
    return {'type': 'node', 'id': ref, 'lat': lat, 'lon': 139, 'tags': tags}


def relation(ref, start, **tags):
    return {'type': 'relation', 'id': ref,
            'tags': {'type': 'enforcement', 'enforcement': 'maxspeed', **tags},
            'members': [{'type': 'node', 'ref': 2, 'role': 'device'},
                        {'type': 'node', 'ref': start, 'role': 'from'}]}


class Extract(unittest.TestCase):
    def setUp(self):
        self.inputs = [node(1, 35), node(2, 35.001, highway='speed_camera', direction='90'),
                       node(3, 35.002)]

    def test_opposing_relations_share_one_device_and_ignore_signals(self):
        self.inputs += [relation(10, 1, maxspeed='50'), relation(11, 3, maxspeed='50'),
                        relation(12, 3, enforcement='traffic_signals', maxspeed='80'),
                        node(4, 36, man_made='surveillance')]
        self.assertEqual(extract(self.inputs), [
            {'osm': 'n2', 'lat': 35.001, 'lon': 139, 'direction': '0;180',
             'direction_source': 'r10;r11', 'maxspeed': 50}])

    def test_oneway_bearing_needs_unambiguous_road_and_metric_limit(self):
        self.inputs[1]['tags']['maxspeed'] = '30 mph'
        road = {'type': 'way', 'id': 8, 'tags': {'highway': 'trunk', 'oneway': '-1'},
                'nodes': [1, 2, 3], 'geometry': self.inputs.copy()}
        self.inputs.append(road)
        self.assertEqual(extract(self.inputs)[0]['direction'], '180')
        self.inputs.append(dict(road, id=9, tags={'highway': 'primary'}))
        self.assertEqual(extract(self.inputs), [{'osm': 'n2', 'lat': 35.001, 'lon': 139}])

    def test_duplicate_location_requires_review_instead_of_silent_loss(self):
        self.inputs.append(node(4, 35.001, highway='speed_camera'))
        with self.assertRaises(ValueError):
            extract(self.inputs)
