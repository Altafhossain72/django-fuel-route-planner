"""Deterministic concurrency, cache isolation and spatial-index regression tests."""
import os
import random
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.core.cache import cache
from django.test import Client, SimpleTestCase

from routes.caching import cached
from routes.engine import StationIndex, data, initial_fuel_price
from routes.locations import resolve_addresses
from routes.provider import ProviderError


class PriceIndexTests(unittest.TestCase):
    def test_index_matches_full_scan(self):
        stations = data()[2]
        reference = list(stations)
        rng = random.Random(405)
        # Include no nearby station, actual price points and nearby origins.
        for station in rng.sample(reference, 30):
            for delta in (0, rng.uniform(-.5, .5)):
                origin = {'lat': station['lat'] + delta, 'lon': station['lon'] - delta,
                          'state': station['state']}
                self.assertEqual(initial_fuel_price(origin, stations),
                                 initial_fuel_price(origin, reference))

    def test_cell_edges_high_latitudes_and_date_line(self):
        for lat, lon, other in [(40, -88.01, -87.99), (71, -155.01, -154.02),
                                (55, 179.95, -179.95), (89.9, 10, 100)]:
            rows = [{'name': 'point', 'price': 3, 'state': 'AK', 'city': 'A', 'lat': lat, 'lon': other}]
            origin = {'lat': lat, 'lon': lon}
            self.assertEqual(initial_fuel_price(origin, StationIndex(rows)),
                             initial_fuel_price(origin, rows))


class ConcurrencyTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_address_calls_overlap_and_keep_order(self):
        both = Barrier(2, timeout=5)

        def lookup(value, state):
            both.wait()
            return {'name': value}

        start, finish = '1 First Ave, Chicago, IL', '2 Second Ave, Denver, CO'
        with patch('routes.locations._fetch_address', side_effect=lookup) as provider:
            first, second = resolve_addresses(start, finish)
            self.assertEqual((first['name'], second['name']), (start, finish))
            self.assertEqual(resolve_addresses(start, finish), (first, second))
            self.assertEqual(provider.call_count, 2)

    def test_same_address_once_and_sequential_fallback(self):
        start, finish = '1 First Ave, Chicago, IL', '2 Second Ave, Denver, CO'
        with patch('routes.locations._fetch_address', side_effect=lambda v, s: v) as provider:
            self.assertEqual(resolve_addresses(start, start.upper()), (start, start))
            provider.assert_called_once()
            cache.clear()
            with patch('routes.locations._slots.acquire', return_value=False):
                self.assertEqual(resolve_addresses(start, finish), (start, finish))
            self.assertEqual(provider.call_count, 3)

    def test_error_releases_waiters_and_allows_retry(self):
        joined = Event()
        from concurrent.futures import Future

        class ObservedFuture(Future):
            def result(self, timeout=None):
                joined.set()
                return super().result(timeout=5)

        def fail():
            self.assertTrue(joined.wait(5))
            raise ProviderError('unavailable')

        with patch('routes.caching.Future', ObservedFuture), ThreadPoolExecutor(2) as pool:
            requests = [pool.submit(cached, 'failure', 60, fail) for _ in range(2)]
            for request in requests:
                with self.assertRaises(ProviderError):
                    request.result(timeout=6)
        self.assertEqual(cached('failure', 60, lambda: 'retry'), ('retry', 'miss'))

    def test_concurrent_identical_requests_share_routing_and_plan(self):
        requests = 8
        start = Barrier(requests, timeout=5)
        route = {'distance': 20000, 'duration': 60,
                 'geometry': {'type': 'LineString', 'coordinates': [[-88, 40], [-87, 41]]}}

        def post():
            client = Client()
            start.wait()
            return client.post('/api/routes/', {'start': 'Chicago, IL', 'finish': 'Detroit, MI'},
                               content_type='application/json')

        from routes.views import _render_plan
        with patch('routes.views.fetch_route', return_value=route) as provider, \
             patch('routes.views._render_plan', wraps=_render_plan) as render, \
             ThreadPoolExecutor(requests) as pool:
            responses = list(pool.map(lambda _: post(), range(requests)))
        self.assertTrue(all(r.status_code == 200 for r in responses))
        self.assertEqual(len({r.content for r in responses}), 1)
        provider.assert_called_once()
        render.assert_called_once()
