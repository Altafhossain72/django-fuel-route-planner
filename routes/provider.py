"""Bounded, validated access to the routing provider."""
import json
import math
import threading
import time
from email.utils import parsedate_to_datetime

import requests
from urllib3.exceptions import ReadTimeoutError

from .diagnostics import count_call

MAX_RESPONSE_BYTES = 2_000_000
MAX_COORDINATES = 2000
DEMO_URL = 'https://router.project-osrm.org'
_demo_lock = threading.Lock()
_last_demo_request = 0.0


class ProviderError(Exception):
    def __init__(self, message, *, reason='invalid_response', status=None):
        super().__init__(message)
        self.reason = reason
        self.status = status


class ProviderTimeout(ProviderError):
    pass


class ProviderBusy(ProviderError):
    def __init__(self, message, retry_after=2):
        super().__init__(message)
        self.retry_after = retry_after


class NoRoute(ProviderError):
    pass


# Separate per-process windows for the two upstream services. A cache hit
# needs no upstream access and is still served while a window is active.
_cooldowns = {}
_cooldown_lock = threading.Lock()


def _retry_seconds(value):
    if not isinstance(value, str):
        return 2
    try:
        value = value.strip()
        if value.isascii() and value.isdecimal():
            seconds = int(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return 2
            seconds = math.ceil(date.timestamp() - time.time())
        return min(3600, max(1, seconds))
    except (ValueError, TypeError, OverflowError, OSError):
        return 2


def _check_cooldown(provider, delay=0):
    with _cooldown_lock:
        now = time.monotonic()
        until = _cooldowns.get(provider, 0)
        if delay:
            until = _cooldowns[provider] = max(until, now + delay)
        if until > now:
            raise ProviderBusy('Provider requested a pause', math.ceil(until-now))


def request_json(provider, url, params, timeout, limit):
    """One bounded HTTP attempt. Never follow redirects or retry inside a trip."""
    _check_cooldown(provider)
    count_call(provider)
    try:
        with requests.get(url, params=params, timeout=(3, timeout),
                          headers={'User-Agent': 'spotter-assessment/1.0'},
                          stream=True, allow_redirects=False) as response:
            status = response.status_code
            if status in (429, 503):
                _check_cooldown(provider, _retry_seconds(response.headers.get('Retry-After')))
            if status != 200 and not (provider == 'osrm' and status == 400):
                raise ProviderError('Unexpected provider status', reason='http_status', status=status)
            content = bytearray()
            for chunk in response.iter_content(chunk_size=16384):
                content.extend(chunk)
                if len(content) > limit:
                    raise ProviderError('Provider response is too large', reason='response_too_large')
    except requests.Timeout as exc:
        raise ProviderTimeout('Provider timed out') from exc
    except requests.RequestException as exc:
        # Requests wraps a read timeout during iter_content as ConnectionError.
        if isinstance(exc, requests.ConnectionError) and exc.args and isinstance(exc.args[0], ReadTimeoutError):
            raise ProviderTimeout('Provider timed out') from exc
        raise ProviderError('Provider connection failed', reason='transport') from exc
    try:
        payload = json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise ProviderError('Invalid provider JSON', reason='invalid_json') from exc
    if status == 400:
        if isinstance(payload, dict) and payload.get('code') in ('NoRoute', 'NoSegment'):
            raise NoRoute('No route found')
        raise ProviderError('Unexpected routing provider status', reason='http_status', status=status)
    return payload


def validate_route(payload):
    try:
        if payload['code'] in ('NoRoute', 'NoSegment'):
            raise NoRoute('No route found')
        if payload['code'] != 'Ok' or not payload['routes']:
            raise ProviderError('Unexpected routing provider response')
        route = payload['routes'][0]
        distance, duration = route['distance'], route['duration']
        coords = route['geometry']['coordinates']
        if (route['geometry']['type'] != 'LineString' or not isinstance(coords, list)
                or not 2 <= len(coords) <= MAX_COORDINATES
                or isinstance(distance, bool) or isinstance(duration, bool)
                or not isinstance(distance, (int, float)) or not isinstance(duration, (int, float))
                or not math.isfinite(distance) or not math.isfinite(duration)
                or distance < 0 or duration < 0):
            raise ValueError('invalid route')
        for point in coords:
            if (not isinstance(point, list) or len(point) != 2
                    or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in point)
                    or not -180 <= point[0] <= 180 or not -90 <= point[1] <= 90):
                raise ValueError('invalid coordinate')
        return route
    except (KeyError, TypeError, ValueError, IndexError, OverflowError) as exc:
        raise ProviderError('Invalid response from routing provider') from exc


def fetch_route(base_url, origin, destination):
    global _last_demo_request
    demo = base_url.rstrip('/') == DEMO_URL
    if demo:
        _check_cooldown('osrm')
        if not _demo_lock.acquire(blocking=False):
            raise ProviderBusy('Demo routing service is busy; retry shortly.')
        if time.monotonic() - _last_demo_request < 1.1:
            _demo_lock.release()
            raise ProviderBusy('Demo routing service rate limit; retry shortly.')
        _last_demo_request = time.monotonic()
    try:
        url = (f"{base_url.rstrip('/')}/route/v1/driving/"
               f"{origin['lon']},{origin['lat']};{destination['lon']},{destination['lat']}")
        payload = request_json('osrm', url, {
            'overview': 'simplified', 'geometries': 'geojson', 'steps': 'false',
        }, timeout=15, limit=MAX_RESPONSE_BYTES)
        return validate_route(payload)
    finally:
        if demo:
            _demo_lock.release()
