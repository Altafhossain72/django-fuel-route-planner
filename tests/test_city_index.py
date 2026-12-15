import gzip
import importlib.util
import json
import unittest
from routes.engine import CITY_INDEX, SAMPLE_DATA, data


class CityIndexTests(unittest.TestCase):
    def test_station_join_coverage(self):
        cities, states, stations, unmatched = data()
        self.assertEqual(len(cities), 34256)
        self.assertEqual(len(states), 51)
        self.assertEqual(len(stations), 6720 if SAMPLE_DATA else 7253)
        self.assertEqual(unmatched, 0 if SAMPLE_DATA else 872)
        self.assertEqual(cities[('chicago', 'IL')]['name'], 'Chicago')
        self.assertEqual(cities[('bigcabin', 'OK')]['name'], 'Big Cabin')
        conflicts = [s for s in stations if s['price_conflict']]
        if SAMPLE_DATA:
            self.assertEqual(conflicts, [])
        else:
            self.assertEqual(len({s['id'] for s in conflicts}), 462)
            for station in conflicts:
                self.assertGreater(len(set(station['observed_prices'])), 1)
                self.assertIn(float(station['price']), station['observed_prices'])
                self.assertIn(station['location_source'], ('geonames_city_center', 'census_place_interior_point'))
        with gzip.open(CITY_INDEX, 'rt', encoding='utf-8') as f:
            original = json.load(f)
        for normalized, state, name, lat, lon, population in original['cities']:
            self.assertEqual(cities[(normalized, state)], {'name': name, 'latitude': lat, 'longitude': lon, 'population': population})

    @unittest.skipUnless(importlib.util.find_spec('geonamescache'), 'Index builder dependency is not installed')
    def test_snapshot_matches_source(self):
        from scripts.build_city_index import build
        with gzip.open(CITY_INDEX, 'rt', encoding='utf-8') as f:
            snapshot = json.load(f)
        self.assertEqual(snapshot, build())
