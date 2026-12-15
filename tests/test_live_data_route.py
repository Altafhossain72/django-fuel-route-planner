"""Exercise the complete local data path using a captured route, no network."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.core.cache import cache
from django.test import SimpleTestCase


from routes.engine import SAMPLE_DATA


class DataRouteTests(SimpleTestCase):
    def test_zero_distance_reports_zero_consumption_and_full_tank_purchase(self):
        cache.clear()
        route = {'distance': 0, 'duration': 0,
                 'geometry': {'type':'LineString', 'coordinates':[[-87.65005, 41.85003], [-87.65005, 41.85003]]}}
        with patch('routes.views.fetch_route', return_value=route):
            response = self.client.post('/api/routes/', {'start':'Chicago, IL', 'finish':'Chicago, IL'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['total_fuel_purchase_cost_usd'], 145.00 if SAMPLE_DATA else 169.95)
        self.assertEqual(result['estimated_fuel_consumed_gallons'], 0)
        self.assertEqual(result['estimated_fuel_consumed_cost_usd'], 0)
        self.assertEqual(result['estimated_fuel_remaining_gallons'], 50)

    def test_captured_route_and_fuel_data(self):
        cache.clear()
        fixture = Path(__file__).parent / 'fixtures/chicago-los-angeles-route.json'
        with fixture.open(encoding='utf-8') as f:
            route = json.load(f)
        with patch('routes.views.fetch_route', return_value=route) as fetch:
            response = self.client.post('/api/routes/', {'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['distance_miles'], 2018.63)
        self.assertEqual(result['total_fuel_purchase_cost_usd'], 577.16 if SAMPLE_DATA else 636.02)
        self.assertEqual(len(result['fuel_stops']), 8 if SAMPLE_DATA else 10)
        self.assertEqual(result['data_quality']['unmatched_price_rows'], 0 if SAMPLE_DATA else 872)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result['data_quality']['price_data'].startswith('Synthetic'), SAMPLE_DATA)
        self.assertEqual(result['estimated_fuel_consumed_cost_usd'], 577.16 if SAMPLE_DATA else 636.02)
        self.assertEqual(result['estimated_fuel_consumed_gallons'], 201.863)
        from decimal import Decimal
        expected = Decimal(str(result['initial_tank_cost_usd'])) + sum((Decimal(str(s['cost'])) for s in result['fuel_stops']), Decimal('0'))
        self.assertEqual(Decimal(str(result['total_fuel_purchase_cost_usd'])), expected)
        self.assertEqual(result['baseline_comparison']['total_purchase_cost_usd'], 662.09 if SAMPLE_DATA else 664.45)
        self.assertEqual(result['baseline_comparison']['stop_count'], 4)
        alternative = result['fewer_stops_plan']
        self.assertIsNotNone(alternative)
        self.assertEqual(alternative['stop_count'], 5 if SAMPLE_DATA else 6)
        self.assertEqual(alternative['total_purchase_cost_usd'], 577.76 if SAMPLE_DATA else 636.81)
        self.assertEqual(alternative['additional_cost_usd'], 0.60 if SAMPLE_DATA else 0.79)
        self.assertEqual(alternative['stops_avoided'], 3 if SAMPLE_DATA else 4)
        self.assertLessEqual(alternative['additional_cost_usd'], alternative['additional_cost_limit_usd'])
        from routes.engine import validate_fuel_plan, MILES_PER_METER
        self.assertAlmostEqual(validate_fuel_plan(route['distance'] * MILES_PER_METER, alternative['fuel_stops']), 0, places=5)
        self.assertTrue({s['id'] for s in alternative['fuel_stops']}.issubset({s['id'] for s in result['fuel_stops']}))
        primary_points = {s['id']: s['route_point'] for s in result['fuel_stops']}
        for number, stop in enumerate(alternative['fuel_stops'], 1):
            self.assertEqual(stop['stop_number'], number)
            self.assertEqual(stop['route_point'], primary_points[stop['id']])
        self.assertAlmostEqual(validate_fuel_plan(route['distance'] * MILES_PER_METER, result['fuel_stops']), 0, places=5)
        self.assertFalse(any(s['city'] == 'Evans' for s in result['fuel_stops']))
        self.assertTrue(all(s['offset_miles'] <= 5 for s in result['fuel_stops']))
        self.assertEqual([s['id'] for s in result['fuel_stops']], [f['properties']['id'] for f in result['map']['features'][1:]])
        for stop, feature in zip(result['fuel_stops'], result['map']['features'][1:], strict=True):
            self.assertEqual(feature['geometry']['coordinates'], [stop['lon'], stop['lat']])
            self.assertEqual(feature['properties']['route_point'], stop['route_point'])

    def test_los_angeles_reverse_route_uses_state_price_fallback(self):
        fixture = Path(__file__).parent / 'fixtures/chicago-los-angeles-route.json'
        route = json.loads(fixture.read_text())
        route['geometry']['coordinates'].reverse()
        cache.clear()
        with patch('routes.views.fetch_route', return_value=route):
            response = self.client.post('/api/routes/', {'start':'Los Angeles, CA', 'finish':'Chicago, IL'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['initial_fuel_price_source']['method'], 'state_median')
        self.assertEqual(response.json()['initial_fuel_price_source']['confidence'], 'low')

    def test_dallas_route_has_no_zero_cost_stop(self):
        fixture = Path(__file__).parent / 'fixtures/dallas-el-paso-route.json'
        route = json.loads(fixture.read_text())
        cache.clear()
        with patch('routes.views.fetch_route', return_value=route):
            response = self.client.post('/api/routes/', {'start':'Dallas, TX', 'finish':'El Paso, TX'}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['total_fuel_purchase_cost_usd'], 182.76 if SAMPLE_DATA else 180.52)
        self.assertEqual(len(data['fuel_stops']), 2 if SAMPLE_DATA else 1)
        self.assertTrue(all(stop['cost'] > 0 for stop in data['fuel_stops']))
        from routes.engine import validate_fuel_plan, MILES_PER_METER
        self.assertAlmostEqual(validate_fuel_plan(route['distance'] * MILES_PER_METER, data['fuel_stops']), 0, places=5)

    def test_original_twenty_mile_model_receipts_reconcile(self):
        from decimal import Decimal
        from routes.engine import MILES_PER_METER, data, initial_fuel_price, optimize, project_stations, resolve
        route = json.loads((Path(__file__).parent / 'fixtures/chicago-los-angeles-route.json').read_text())
        stations = data()[2]
        price = initial_fuel_price(resolve('Chicago, IL'), stations)['price_per_gallon']
        candidates = project_stations(route['geometry']['coordinates'], route['distance'] * MILES_PER_METER, stations)
        stops, total, _ = optimize(route['distance'] * MILES_PER_METER, candidates, price)
        en_route = sum((Decimal(str(s['cost'])) for s in stops), Decimal('0'))
        self.assertEqual(en_route, Decimal('429.03' if SAMPLE_DATA else '460.98'))
        self.assertEqual(Decimal(str(total)), Decimal('145.00' if SAMPLE_DATA else '169.95') + en_route)
        self.assertEqual(total, 574.03 if SAMPLE_DATA else 630.93)
