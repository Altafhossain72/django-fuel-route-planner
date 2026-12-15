"""Integration tests run when Django is installed; provider and city data are mocked."""
import importlib.util
import os
import unittest
from unittest.mock import patch

if importlib.util.find_spec('django'):
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    import django
    django.setup()
    from django.test import Client, SimpleTestCase
    from django.conf import settings
    from routes.views import _route_key
    from django.core.cache import cache
    from routes.provider import ProviderBusy, ProviderError

    class ApiTests(SimpleTestCase):
        def setUp(self):
            cache.clear()
            self.client = Client()
            self.resolve = patch('routes.views.resolve_location', side_effect=[
                {'name': 'A, IL', 'lat': 40, 'lon': -88},
                {'name': 'B, IL', 'lat': 41, 'lon': -87}]).start()
            patch('routes.views.initial_fuel_price', return_value={'price_per_gallon': 3}).start()
            self.addCleanup(patch.stopall)

        def post(self, payload):
            return self.client.post('/api/routes/', payload, content_type='application/json')

        def test_invalid_request(self):
            response = self.post({'start': 'A, IL'})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.resolve.call_count, 0)

        def test_large_number_is_client_error(self):
            response = self.post({'start': 10**309, 'finish': 'B, IL'})
            self.assertEqual(response.status_code, 400)

        @patch('routes.views.data', return_value=({}, {}, [], 0))
        @patch('routes.views.fetch_route')
        @patch('routes.views.project_stations', return_value=[])
        def test_success_and_cache(self, project, fetch, mock_data):
            fetch.return_value = {'distance': 10000, 'duration': 600,
                'geometry': {'type': 'LineString', 'coordinates': [[-88, 40], [-87, 41]]}}
            body = {'start': 'A, IL', 'finish': 'B, IL'}
            response = self.post(body)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['total_fuel_purchase_cost_usd'], 150)
            self.resolve.side_effect = [{'name':'A, IL','lat':40,'lon':-88}, {'name':'B, IL','lat':41,'lon':-87}]
            with patch('routes.views._render_plan') as render:
                repeat = self.post(body)
                self.assertEqual(repeat.content, response.content)
                self.assertIn('no-store', repeat['Cache-Control'])
                render.assert_not_called()
            fetch.assert_called_once()
            project.assert_not_called()  # Shorter than a full tank.

        @patch('routes.views.data', return_value=({}, {}, [], 0))
        @patch('routes.views.fetch_route')
        @patch('routes.views.project_stations', return_value=[
            {'id': '1', 'mile': 400, 'price': 3, 'lat': 40, 'lon': -88, 'offset_miles': 0}])
        def test_changed_geometry_does_not_reuse_projection(self, project, fetch, mock_data):
            routes = [{'distance': 1000000, 'duration': 600,
                       'geometry': {'type': 'LineString', 'coordinates': coords}}
                      for coords in ([[-88, 40], [-87, 41]], [[-88, 40], [-87, 40.5], [-87, 41]])]
            fetch.side_effect = routes
            body = {'start': 'A, IL', 'finish': 'B, IL'}
            first = self.post(body).json()
            cache.delete(_route_key(settings.OSRM_URL, first['start'], first['finish']))
            self.resolve.side_effect = [first['start'], first['finish']]
            second = self.post(body).json()
            self.assertEqual(second['map']['features'][0]['geometry'], routes[1]['geometry'])
            self.assertEqual(project.call_count, 2)

        @patch('routes.views.fetch_route')
        def test_same_road_does_not_leak_matched_address(self, fetch):
            fetch.return_value = {'distance': 10000, 'duration': 600,
                                  'geometry': {'type': 'LineString', 'coordinates': [[-88, 40], [-87, 41]]}}
            first = self.post({'start': 'A, IL', 'finish': 'B, IL'}).json()
            self.resolve.side_effect = [{**first['start'], 'name': 'Different address'}, first['finish']]
            second = self.post({'start': 'C, IL', 'finish': 'B, IL'}).json()
            self.assertEqual(second['start']['name'], 'Different address')
            fetch.assert_called_once()

        @patch('routes.views.fetch_route', side_effect=ProviderBusy('busy'))
        def test_provider_overload(self, fetch):
            response = self.post({'start': 'A, IL', 'finish': 'B, IL'})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response['Retry-After'], '2')

        @patch('routes.views.fetch_route', side_effect=ProviderError('failure'))
        def test_provider_failure(self, fetch):
            response = self.post({'start': 'A, IL', 'finish': 'B, IL'})
            self.assertEqual(response.status_code, 502)
else:
    @unittest.skip('Django is not installed')
    class ApiTests(unittest.TestCase):
        def test_requires_django(self):
            pass
