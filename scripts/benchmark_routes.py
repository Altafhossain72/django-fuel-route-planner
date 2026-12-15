"""Reproducible offline endpoint timings, with separate cache misses and hits."""
import hashlib
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.core.cache import cache
from django.test import Client
from routes.engine import data

ROUTES = [('chicago-los-angeles', 'Chicago, IL', 'Los Angeles, CA'),
          ('new-york-chicago', 'New York, NY', 'Chicago, IL'),
          ('dallas-el-paso', 'Dallas, TX', 'El Paso, TX'),
          ('miami-orlando', 'Miami, FL', 'Orlando, FL'),
          ('denver-las-vegas', 'Denver, CO', 'Las Vegas, NV')]
MISSES, HITS = 30, 100


def stats(samples):
    p95 = sorted(samples)[math.ceil(len(samples) * .95) - 1]
    return f'{statistics.median(samples):.3f}/{p95:.3f}'


def main():
    start = time.perf_counter()
    data()
    print(f'data_load_ms={(time.perf_counter()-start)*1000:.2f}')
    client = Client()
    print(f'Median/p95 in ms, {MISSES} misses and {HITS} hits per route. Mock provider, no network.')
    for name, origin, finish in ROUTES:
        route = json.loads((ROOT / 'tests/fixtures' / f'{name}-route.json').read_text())
        payload = {'start': origin, 'finish': finish}

        def post():
            return client.post('/api/routes/', payload, content_type='application/json')

        cache.clear()
        with patch('routes.views.fetch_route', return_value=route) as provider:
            reference = post()
            if reference.status_code != 200:
                raise RuntimeError(reference.content)
            provider.reset_mock()
            misses, hits = [], []
            for samples, count in ((misses, MISSES), (hits, HITS)):
                for _ in range(count):
                    if samples is misses:
                        cache.clear()
                    started = time.perf_counter()
                    result = post()
                    samples.append((time.perf_counter()-started)*1000)
                    if result.status_code != 200 or result.content != reference.content:
                        raise RuntimeError(f'{name}: response changed')
            if provider.call_count != MISSES:
                raise RuntimeError(f'{name}: unexpected routing call count {provider.call_count}')
            digest = hashlib.sha256(reference.content).hexdigest()[:16]
            print(f'{name}: miss={stats(misses)} hit={stats(hits)} provider_calls={provider.call_count} sha256={digest}')


if __name__ == '__main__':
    main()
