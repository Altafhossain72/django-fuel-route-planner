"""Check the published contract, documentation routes and Postman examples."""
import importlib.util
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

ROOT = Path(__file__).resolve().parent.parent


class DocumentationTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.spec = json.loads((ROOT / 'api_docs/openapi.json').read_text())
        self.fixture = json.loads((ROOT / 'tests/fixtures/chicago-los-angeles-route.json').read_text())

    def test_swagger_and_schema_endpoints(self):
        page = self.client.get('/api/docs/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '/api/schema/')
        self.assertEqual(self.client.get('/api/schema/').json(), self.spec)
        self.assertEqual(self.client.post('/api/schema/').status_code, 405)

    def test_postman_examples_match_api(self):
        collection = json.loads((ROOT / 'postman/Fuel-Route.postman_collection.json').read_text())
        self.assertEqual(len(collection['item']), 5)
        fake_address = {'name':'1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500', 'lat':38.8987, 'lon':-77.0352}
        from routes.locations import resolve_location
        def location(value):
            return fake_address if value.startswith('1600 ') else resolve_location(value)
        with patch('routes.views.fetch_route', return_value=self.fixture), patch('routes.views.resolve_location', side_effect=location):
            for item in collection['item']:
                body = item['request']['body']['raw']
                expected = 400 if '— 400' in item['name'] else 200
                with self.subTest(item=item['name']):
                    response = self.client.post('/api/routes/', body, content_type='application/json')
                    self.assertEqual(response.status_code, expected)

    @unittest.skipUnless(importlib.util.find_spec('openapi_spec_validator'), 'Install requirements-qa.txt to validate OpenAPI')
    def test_openapi_and_response_contract(self):
        from openapi_spec_validator import validate
        from openapi_schema_validator import OAS30Validator
        validate(self.spec)
        with patch('routes.views.fetch_route', return_value=self.fixture):
            result = self.client.post('/api/routes/', {'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'}, content_type='application/json')
        self.assertEqual(result.status_code, 200)
        schema = self.spec['paths']['/api/routes/']['post']['responses']['200']['content']['application/json']['schema']
        validator = OAS30Validator({**schema, 'components': self.spec['components']})
        validator.validate(result.json())
        cache.clear()
        zero = {'distance': 0, 'duration': 0, 'geometry': {'type':'LineString', 'coordinates':[[-118.24368,34.05223],[-118.24368,34.05223]]}}
        with patch('routes.views.fetch_route', return_value=zero):
            fallback = self.client.post('/api/routes/', {'start':'Los Angeles, CA','finish':'Los Angeles, CA'}, content_type='application/json')
        self.assertEqual(fallback.status_code, 200)
        self.assertIsNone(fallback.json()['fewer_stops_plan'])
        self.assertIsNone(fallback.json()['initial_fuel_price_source']['estimated_city_distance_miles'])
        validator.validate(fallback.json())
