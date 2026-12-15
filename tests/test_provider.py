import math
import unittest
from unittest.mock import Mock, patch

from routes.provider import ProviderError, fetch_route, validate_route, MAX_RESPONSE_BYTES


def payload():
    return {'code': 'Ok', 'routes': [{'distance': 100, 'duration': 30,
            'geometry': {'type': 'LineString', 'coordinates': [[-87, 41], [-88, 42]]}}]}


class ProviderTests(unittest.TestCase):
    def test_valid_route(self):
        self.assertEqual(validate_route(payload())['distance'], 100)

    def test_reject_bad_coordinates_and_nonfinite_values(self):
        for coords in ([[0, math.nan], [1, 2]], [[10**309, 0], [1, 2]], [[181, 0], [1, 2]], [[0, 0]], 'bad'):
            data = payload()
            data['routes'][0]['geometry']['coordinates'] = coords
            with self.assertRaises(ProviderError):
                validate_route(data)

    def test_reject_oversized_body_and_close_response(self):
        response = Mock()
        response.status_code = 200
        response.iter_content.return_value = [b'x' * (MAX_RESPONSE_BYTES + 1)]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch('routes.provider.requests.get', return_value=response):
            with self.assertRaises(ProviderError):
                fetch_route('http://example.test', {'lon': 0, 'lat': 0}, {'lon': 1, 'lat': 1})
        response.__exit__.assert_called_once()

    def test_redirects_disabled(self):
        response = Mock()
        response.status_code = 302
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        with patch('routes.provider.requests.get', return_value=response) as get:
            with self.assertRaises(ProviderError):
                fetch_route('http://example.test', {'lon': 0, 'lat': 0}, {'lon': 1, 'lat': 1})
            self.assertFalse(get.call_args.kwargs['allow_redirects'])

class ProviderHttpErrorTests(unittest.TestCase):
    def _response(self, status, content):
        response = Mock()
        response.status_code = status
        response.iter_content.return_value = [content]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    def test_http_400_osrm_no_route_and_no_segment(self):
        from routes.provider import NoRoute
        for code in ('NoRoute', 'NoSegment'):
            with self.subTest(code=code):
                response = self._response(400, ('{"code":"' + code + '"}').encode())
                with patch('routes.provider.requests.get', return_value=response):
                    with self.assertRaises(NoRoute):
                        fetch_route('http://example.test', {'lon':0,'lat':0}, {'lon':1,'lat':1})

    def test_invalid_http_400_response_is_provider_error(self):
        response = self._response(400, b'not-json')
        with patch('routes.provider.requests.get', return_value=response):
            with self.assertRaises(ProviderError):
                fetch_route('http://example.test', {'lon':0,'lat':0}, {'lon':1,'lat':1})
