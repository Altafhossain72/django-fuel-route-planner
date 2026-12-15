"""Sequential local HTTP latency for one saved route. No public provider traffic."""
import json
import os
import sys
import time
from contextlib import contextmanager
from http.server import HTTPServer
from pathlib import Path
from threading import Thread
from wsgiref.simple_server import WSGIRequestHandler, make_server

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from load_tests.osrm_stub import Handler

SAMPLES = 1000
TRIP = {'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'}


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


@contextmanager
def serve(server):
    with server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            worker.join()


def main():
    os.environ['NO_PROXY'] = os.environ['no_proxy'] = '127.0.0.1'
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
    with serve(HTTPServer(('127.0.0.1', 0), Handler)) as stub:
        os.environ['OSRM_URL'] = stub
        from config.wsgi import application
        from routes.engine import SAMPLE_DATA
        from django.core.cache import cache

        with serve(make_server('127.0.0.1', 0, application, handler_class=QuietHandler)) as base:
            url = base + '/api/routes/'
            with requests.Session() as client:
                reference = client.post(url, json=TRIP, timeout=10)
                reference.raise_for_status()
                if reference.json()['total_fuel_purchase_cost_usd'] != (577.16 if SAMPLE_DATA else 636.02):
                    raise RuntimeError('Unexpected reference result')
                for mode in ('miss', 'hit'):
                    samples = []
                    for _ in range(SAMPLES):
                        if mode == 'miss':
                            cache.clear()
                        start = time.perf_counter_ns()
                        response = client.post(url, json=TRIP, timeout=10)
                        samples.append((time.perf_counter_ns() - start) / 1e6)
                        if (response.status_code != 200 or response.content != reference.content
                                or response.headers['X-Route-Cache'] != mode
                                or int(response.headers['X-Provider-Calls']) != int(mode == 'miss')):
                            raise RuntimeError(f'Unexpected response during {mode} sample {len(samples)}')
                    samples.sort()
                    # Nearest-rank percentiles, including the full HTTP response body.
                    percentiles = {f'p{q}_ms': round(samples[(q * SAMPLES + 99) // 100 - 1], 3)
                                   for q in (50, 95, 99)}
                    print(json.dumps({'route_cache': mode, 'samples': SAMPLES, **percentiles}), flush=True)


if __name__ == '__main__':
    main()
