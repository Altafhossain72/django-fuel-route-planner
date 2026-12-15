"""Local-only OSRM stub for load tests; never use this as a routing provider."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

fixture = Path(__file__).resolve().parent.parent / 'tests/fixtures/chicago-los-angeles-route.json'
route = json.loads(fixture.read_text())
body = json.dumps({'code': 'Ok', 'routes': [route]}).encode()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith('/route/v1/driving/'):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 18081), Handler).serve_forever()
