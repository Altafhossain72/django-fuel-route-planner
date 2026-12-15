"""Compare address latency and concurrent route misses using simulated HTTP only."""
import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.core.cache import cache
from django.test import Client, override_settings
from requests import Response
from routes.engine import data

DELAY = .1
SAMPLES = 10
CLIENTS = 8
TRIP = {'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'}
ADDRESSES = {k: '100 Main St, ' + v for k, v in TRIP.items()}
ROUTE = json.loads((ROOT / 'tests/fixtures/chicago-los-angeles-route.json').read_text())


def simulated_get(url, params, **kwargs):
    time.sleep(DELAY)
    if 'address' in params:
        name = params['address']
        index = 0 if name == ADDRESSES['start'] else -1
        lon, lat = ROUTE['geometry']['coordinates'][index]
        payload = {'result': {'addressMatches': [{
            'matchedAddress': name, 'addressComponents': {'state': name[-2:]},
            'coordinates': {'x': lon, 'y': lat},
        }]}}
    else:
        payload = {'code': 'Ok', 'routes': [ROUTE]}
    response = Response()
    response.status_code = 200
    response._content = json.dumps(payload).encode()
    response._content_consumed = True
    return response


def post(payload, start=None):
    client = Client()
    if start:
        start.wait(timeout=10)
    result = client.post('/api/routes/', payload, content_type='application/json')
    if result.status_code != 200:
        raise RuntimeError(result.content)
    return result.content, int(result['X-Provider-Calls'])


@override_settings(OSRM_URL='http://example.test')
def main():
    data()
    with patch('requests.get', side_effect=simulated_get) as provider:
        timings = []
        for _ in range(SAMPLES):
            cache.clear()
            provider.reset_mock()
            started = time.perf_counter()
            body, calls = post(ADDRESSES)
            timings.append((time.perf_counter()-started)*1000)
            if provider.call_count != 3 or calls != 3:
                raise RuntimeError('Expected two geocodes and one route')
            provider.reset_mock()
            if post(ADDRESSES) != (body, 0) or provider.call_count:
                raise RuntimeError('Unexpected call or changed response on repeat')
        print(f'{DELAY*1000:.0f} ms simulated per HTTP call, {SAMPLES} two-address requests, '
              f'median={statistics.median(timings):.1f} ms, 3 cold calls, 0 repeat calls')
        cache.clear()
        provider.reset_mock()
        gate = Barrier(CLIENTS)
        with ThreadPoolExecutor(CLIENTS) as pool:
            results = list(pool.map(lambda _: post(TRIP, gate), range(CLIENTS)))
        bodies, calls = zip(*results)
        if provider.call_count != 1 or sum(calls) != 1:
            raise RuntimeError('Concurrent requests must share one provider call')
        if len(set(bodies)) != 1:
            raise RuntimeError('Concurrent responses differ')
        print(f'{CLIENTS} simultaneous identical city trips, routing calls={provider.call_count}')


if __name__ == '__main__':
    main()
