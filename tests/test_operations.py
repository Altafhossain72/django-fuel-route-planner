"""Exercise the real HTTP boundary with deterministic responses and fake time."""
import json
import os
from email.utils import formatdate
from unittest.mock import patch

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from urllib3.exceptions import ReadTimeoutError

from tests.test_provider import payload
from tests.test_qa import response

ADDRESS = '1600 Pennsylvania Ave NW, Washington, DC'


@override_settings(OSRM_URL='https://router.example.test')
class OperationsTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.enterContext(patch.dict('routes.provider._cooldowns', {}, clear=True))
        self.get = self.enterContext(patch('requests.get'))

    def trip(self, start='Chicago, IL'):
        return self.client.post('/api/routes/', {'start': start, 'finish': 'Detroit, MI'},
                                content_type='application/json')

    def busy(self, status, retry):
        upstream = response()
        upstream.status_code = status
        upstream.headers = {'Retry-After': retry}
        return upstream

    def test_osrm_pause_allows_cache_hits_and_recovers(self):
        self.get.side_effect = [response(payload()), self.busy(429, '15'), response(payload())]
        with patch('routes.provider.time') as clock:
            clock.monotonic.return_value = 500
            success = self.trip()
            self.assertEqual(success.status_code, 200)
            busy = self.trip('Boston, MA')
            self.assertEqual((busy.status_code, busy.json()['code']), (503, 'provider_busy'))
            self.assertEqual((busy['Retry-After'], busy['X-Provider-Calls']), ('15', '1'))
            clock.monotonic.return_value += 6.5
            waiting = self.trip('Boston, MA')
            self.assertEqual(waiting.status_code, 503)
            self.assertEqual((waiting['Retry-After'], waiting['X-Provider-Calls']), ('9', '0'))
            self.assertEqual(self.trip().content, success.content)
            self.assertEqual(self.get.call_count, 2)
            clock.monotonic.return_value += 8.5
            self.assertEqual(self.trip('Boston, MA').status_code, 200)
            self.assertEqual(self.get.call_count, 3)

    def test_census_pause_accepts_http_date_and_keeps_city_routing_available(self):
        self.get.side_effect = [self.busy(503, formatdate(1030, usegmt=True)), response(payload())]
        with patch('routes.provider.time') as clock:
            clock.time.return_value = 1000
            clock.monotonic.return_value = 10
            busy = self.trip(ADDRESS)
            self.assertEqual((busy.status_code, busy['Retry-After']), (503, '30'))
            self.assertEqual(self.trip(ADDRESS)['X-Provider-Calls'], '0')
            self.assertEqual(self.trip().status_code, 200)
            self.assertEqual(self.get.call_count, 2)

    def test_retry_after_is_bounded_and_safe(self):
        from routes.provider import _retry_seconds
        for value, expected in [(None, 2), ('nonsense', 2), ('0', 1), ('99999999', 3600)]:
            self.assertEqual(_retry_seconds(value), expected)

    def test_timeout_and_connection_failures_never_leak_input_or_retry(self):
        stream = response()
        stream.iter_content.side_effect = requests.ConnectionError(ReadTimeoutError(None, ADDRESS, 'private'))
        self.get.side_effect = [requests.Timeout(ADDRESS), stream, requests.ConnectionError(ADDRESS)]
        for start, status, code, stage in [
            (ADDRESS, 504, 'provider_timeout', 'resolve'),
            ('Chicago, IL', 504, 'provider_timeout', 'route'),
            ('Chicago, IL', 502, 'provider_error', 'route'),
        ]:
            with self.subTest(code=code), self.assertLogs('routes.requests', 'WARNING') as events:
                result = self.trip(start)
                self.assertEqual((result.status_code, result.json()['code']), (status, code))
                self.assertEqual(result['X-Provider-Calls'], '1')
                self.assertNotIn(ADDRESS, result.content.decode())
            self.assertNotIn(ADDRESS, str(events.output))
            self.assertEqual(json.loads(events.records[-1].getMessage())['stage'], stage)
        self.assertEqual(self.get.call_count, 3)

    def test_unexpected_value_error_is_server_error_with_safe_diagnostics(self):
        with patch('routes.views.resolve_location', side_effect=ValueError('private-token')), \
             self.assertLogs('routes.requests', 'ERROR') as events:
            result = self.trip(ADDRESS)
        self.assertEqual((result.status_code, result.json()['code']), (500, 'internal_error'))
        self.assertIn('no-store', result['Cache-Control'])
        self.assertEqual(result['X-Provider-Calls'], '0')
        self.assertRegex(result['X-Request-ID'], '^[0-9a-f]{32}$')
        self.assertIn('total;dur=', result['Server-Timing'])
        self.assertEqual(len(events.records), 1)
        event = json.loads(events.records[0].getMessage())
        self.assertEqual(event['request_id'], result['X-Request-ID'])
        self.assertEqual(event['exception'], 'ValueError')
        self.assertTrue(event['frames'])
        for secret in ('private-token', ADDRESS, 'Detroit'):
            self.assertNotIn(secret, str(events.output) + result.content.decode())
        self.get.assert_not_called()

    def test_warm_request_has_fresh_timings_and_no_trip_data_in_log(self):
        self.get.return_value = response(payload())
        with self.assertLogs('routes.requests', 'INFO') as events:
            cold, warm = self.trip(), self.trip()
        self.assertIn('planning;dur=', cold['Server-Timing'])
        self.assertNotIn('planning;dur=', warm['Server-Timing'])
        self.assertEqual(len(events.records), 2)
        first, second = [json.loads(r.getMessage()) for r in events.records]
        self.assertEqual(first['calls'], {'census': 0, 'osrm': 1})
        self.assertEqual(second['calls'], {'census': 0, 'osrm': 0})
        self.assertEqual(second['response_cache'], 'hit')
        self.assertEqual(second['request_id'], warm['X-Request-ID'])
        for secret in ('Chicago', 'Detroit', 'driving/', 'Authorization'):
            self.assertNotIn(secret, str(events.output))

    def test_log_distinguishes_upstream_status_from_bad_payload(self):
        failed = response(raw=b'private-provider-error')
        failed.status_code = 500
        self.get.side_effect = [failed, response(raw=b'private-provider-error')]
        with self.assertLogs('routes.requests', 'WARNING') as events:
            first, second = self.trip(), self.trip()
        self.assertEqual(first.status_code, 502)
        self.assertEqual(first.content, second.content)
        self.assertNotIn('private-provider-error', str(events.output) + first.content.decode())
        status, malformed = [json.loads(record.getMessage()) for record in events.records]
        self.assertEqual(status['upstream_status'], 500)
        self.assertEqual(status['upstream_reason'], 'http_status')
        self.assertEqual(malformed['upstream_reason'], 'invalid_json')

    def test_malformed_input_is_not_a_server_error(self):
        for body in (b'\xff', b'{"start":"x","start":"y"}', b'[' * 2000):
            with self.subTest(body=body[:12]):
                result = self.client.post('/api/routes/', body, content_type='application/json')
                self.assertEqual((result.status_code, result.json()['code']), (400, 'invalid_input'))
                self.assertEqual(result['X-Provider-Calls'], '0')
                self.assertEqual(result['X-Route-Cache'], 'none')
        self.get.assert_not_called()
