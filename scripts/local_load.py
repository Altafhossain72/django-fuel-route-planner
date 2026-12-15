"""Local-only warm-cache exercise; no routing or tile requests are made."""
import concurrent.futures
import gc
import json
import os
import resource
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.test import Client
from routes.engine import data

fixture = json.loads((ROOT / 'tests/fixtures/chicago-los-angeles-route.json').read_text())
payload = {'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'}
data()

def request(_):
    client = Client()
    start = time.perf_counter()
    response = client.post('/api/routes/', payload, content_type='application/json')
    return response.status_code, time.perf_counter()-start

with patch('routes.views.fetch_route', return_value=fixture):
    assert request(0)[0] == 200
    start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(request, range(400)))
    elapsed = time.perf_counter()-start
    timings = sorted(t for _,t in results)
    print(f"requests={len(results)} workers=4 failures={sum(s != 200 for s,_ in results)} total_s={elapsed:.3f} requests_per_s={len(results)/elapsed:.1f} p50_ms={statistics.median(timings)*1000:.1f} p95_ms={timings[int(len(timings)*.95)-1]*1000:.1f} p99_ms={timings[int(len(timings)*.99)-1]*1000:.1f}")
    gc.collect()
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    for i in range(200):
        assert request(i)[0] == 200
    gc.collect()
    after, peak = tracemalloc.get_traced_memory()
    print(f"sequential_memory_requests=200 traced_retained_delta_kib={(after-before)/1024:.1f} traced_peak_kib={peak/1024:.1f} max_rss_mib={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.1f}")
