"""Request-boundary and provider-failure QA cases; no external network."""
import json
import os
from unittest.mock import Mock, patch

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from requests.exceptions import Timeout

from routes.locations import resolve_location
from routes.provider import ProviderError


def response(payload=None, raw=None):
    r = Mock()
    r.status_code = 200
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    r.iter_content.return_value = [raw if raw is not None else json.dumps(payload).encode()]
    return r


def census(state='DC', lat=38.8987, lon=-77.0352):
    return {'result': {'addressMatches': [{'matchedAddress': '1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500',
        'addressComponents': {'state': state}, 'coordinates': {'x': lon, 'y': lat}}]}}


class RequestQATests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_invalid_inputs_do_not_call_providers(self):
        bad = [None, '', '  ', 0, 1e300, True, [], {}, 'x'*101, 'Chicago',
               'Chicago, ZZ', 'Chicago, IL, USA', 'Chicago, IL\n',
               'Chic@go, IL', '<script>, IL', "Chicago'; DROP TABLE x, IL",
               'Chicago, I1', 'Toronto, ON', '1600 Pennsylvania Ave, Washington, XX 20500',
               'Chicago, IL💥']
        with patch('routes.provider.requests.get') as geocode, patch('routes.views.fetch_route') as route:
            for invalid in bad:
                with self.subTest(invalid=invalid):
                    r = self.client.post('/api/routes/', {'start': invalid, 'finish': 'Chicago, IL'}, content_type='application/json')
                    self.assertEqual(r.status_code, 400, r.content)
            geocode.assert_not_called()
            route.assert_not_called()

    def test_malformed_and_unexpected_payloads(self):
        cases = ['{', 'null', '[]', '"text"', '{}', '{"start":"Chicago, IL"}', '{"start":"Chicago, IL","start":"Boston, MA","finish":"Chicago, IL"}',
                 '{"start":"Chicago, IL","finish":"Boston, MA","other":1}']
        for body in cases:
            with self.subTest(body=body):
                self.assertEqual(self.client.post('/api/routes/', data=body, content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post('/api/routes/', data='{}', content_type='text/plain').status_code, 415)
        self.assertEqual(self.client.get('/api/routes/').status_code, 405)
        self.assertEqual(self.client.post('/api/routes/', data=' '*17000, content_type='application/json').status_code, 413)

    def test_major_origins_use_disclosed_fallback(self):
        from routes.engine import data, initial_fuel_price, resolve
        for start, method in [('Los Angeles, CA', 'state_median'), ('San Francisco, CA', 'state_median'),
                              ('Honolulu, HI', 'national_median'), ('Anchorage, AK', 'national_median')]:
            with self.subTest(start=start):
                price = initial_fuel_price(resolve(start), data()[2])
                self.assertEqual(price['method'], method)
                self.assertIn(price['confidence'], ('low', 'very_low'))
                self.assertIsNone(price['estimated_city_distance_miles'])

    def test_null_census_state_returns_502(self):
        with patch('routes.provider.requests.get', return_value=response(census(state=None))):
            r = self.client.post('/api/routes/', {'start':'1600 Pennsylvania Ave NW, Washington, DC 20500',
                'finish':'Baltimore, MD'}, content_type='application/json')
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.json()['code'], 'provider_error')

    def test_malformed_census_match_never_reaches_cache_or_router(self):
        address = '1600 Pennsylvania Ave NW, Washington, DC 20500'
        cases = [census(lon=True), census(lat=False), census(lon=None),
                 census(lat=91), census(lon=-181), census(lat=float('nan')),
                 {'result': {'addressMatches': None}}]
        for name in (None, '', '  ', 123, []):
            payload = census()
            payload['result']['addressMatches'][0]['matchedAddress'] = name
            cases.append(payload)
        with patch('routes.views.fetch_route') as route:
            for payload in cases:
                with self.subTest(payload=payload), patch('requests.get', return_value=response(payload)) as get:
                    result = self.client.post('/api/routes/', {'start': address, 'finish': 'Baltimore, MD'},
                                              content_type='application/json')
                    self.assertEqual(result.status_code, 502)
                    self.assertEqual(result.json()['code'], 'provider_error')
                    get.assert_called_once()
            route.assert_not_called()
        with patch('requests.get', return_value=response(census())) as get:
            self.assertEqual(resolve_location(address)['state'], 'DC')
            get.assert_called_once()

    def test_bad_offline_city_does_not_geocode_other_endpoint(self):
        with patch('routes.provider.requests.get') as get:
            r = self.client.post('/api/routes/', {'start':'1600 Pennsylvania Ave NW, Washington, DC 20500',
                'finish':'Notarealcity, IL'}, content_type='application/json')
            self.assertEqual(r.status_code, 400)
            get.assert_not_called()

    def test_osrm_http_400_no_segment_returns_422(self):
        bad = response({'code':'NoSegment'})
        bad.status_code = 400
        with patch('routes.provider.requests.get', return_value=bad):
            r = self.client.post('/api/routes/', {'start':'Chicago, IL', 'finish':'Dallas, TX'}, content_type='application/json')
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()['code'], 'no_route')

    def test_no_fuel_plan_returns_stable_coverage_error(self):
        from routes.engine import NoFuelPlan
        with patch('routes.views.fetch_route', return_value={'distance': 1609344, 'duration': 1,
                'geometry': {'type':'LineString', 'coordinates':[[-87,41], [-88,40]]}}), \
             patch('routes.views.plan_fuel', side_effect=NoFuelPlan('no stations')):
            r = self.client.post('/api/routes/', {'start':'Chicago, IL', 'finish':'Dallas, TX'}, content_type='application/json')
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()['code'], 'no_fuel_plan')
        self.assertIn('does not prove', r.json()['detail'])

    def test_census_failure_cases(self):
        addr = '1600 Pennsylvania Ave NW, Washington, DC 20500'
        with patch('routes.provider.requests.get', side_effect=Timeout()):
            with self.assertRaises(ProviderError): resolve_location(addr)
        with patch('routes.provider.requests.get', return_value=response({'result': {'addressMatches': []}})):
            with self.assertRaises(ValueError): resolve_location(addr)
        with patch('routes.provider.requests.get', return_value=response(census(state='VA'))):
            with self.assertRaises(ValueError): resolve_location(addr)
        with patch('routes.provider.requests.get', return_value=response(raw=b'not json')):
            with self.assertRaises(ProviderError): resolve_location(addr)
        with patch('routes.provider.requests.get', return_value=response(census(lat='bad'))):
            with self.assertRaises(ProviderError): resolve_location(addr)

    def test_address_cache_avoids_repeat_call(self):
        addr = '1600 Pennsylvania Ave NW, Washington, DC 20500'
        with patch('routes.provider.requests.get', return_value=response(census())) as get:
            self.assertEqual(resolve_location(addr), resolve_location(addr))
            self.assertEqual(get.call_count, 1)

    @override_settings(OSRM_URL="http://example.test")
    def test_cold_and_cached_call_budgets(self):
        from pathlib import Path
        fixture = json.loads((Path(__file__).parent / 'fixtures/chicago-los-angeles-route.json').read_text())
        osrm = {'code': 'Ok', 'routes': [fixture]}
        for count in range(3):
            cache.clear()
            body = {'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'}
            replies = {}
            for field, point in [('start', 0), ('finish', -1)][:count]:
                lon, lat = fixture['geometry']['coordinates'][point]
                body[field] = '100 Main St, ' + body[field]
                match = census(body[field][-2:], lat, lon)
                match['result']['addressMatches'][0]['matchedAddress'] = body[field]
                replies[body[field]] = match

            def provider(url, **kwargs):
                if '/route/v1/' in url:
                    return response(osrm)
                return response(replies[kwargs['params']['address']])

            with self.subTest(addresses=count), patch('requests.get', side_effect=provider) as get:
                first = self.client.post('/api/routes/', body, content_type='application/json')
                self.assertEqual(first.status_code, 200, first.content)
                self.assertEqual(get.call_count, count + 1)
                self.assertIn('/route/v1/driving/', get.call_args.args[0])
                get.reset_mock()
                repeat = self.client.post('/api/routes/', body, content_type='application/json')
                self.assertEqual(first.content, repeat.content)
                self.assertEqual(first['X-Provider-Calls'], str(count + 1))
                self.assertEqual(first['X-Route-Cache'], 'miss')
                self.assertEqual(repeat['X-Provider-Calls'], '0')
                self.assertEqual(repeat['X-Route-Cache'], 'hit')
                self.assertNotEqual(first['X-Request-ID'], repeat['X-Request-ID'])
                get.assert_not_called()
