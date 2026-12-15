"""Resolve supported US locations with at most one geocoding call per address."""
import hashlib
import math
import re
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from threading import BoundedSemaphore

from django.core.cache import cache

from .caching import cached
from .engine import data, resolve
from .provider import ProviderError, request_json
from .errors import InvalidInput

CENSUS_URL = 'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress'


def validate_location(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 100:
        raise InvalidInput('Locations must be non-empty strings of at most 100 characters.')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise InvalidInput('Location contains unsupported characters.')
    value = value.strip()
    if not value or not re.fullmatch(r"[A-Za-z0-9 .,'#&/\-]+", value):
        raise InvalidInput('Location contains unsupported characters.')
    parts = [part.strip() for part in value.split(',')]
    if len(parts) == 2:
        if not re.fullmatch(r"[A-Za-z .'-]+", parts[0]) or not re.fullmatch(r'[A-Za-z]{2}', parts[1]):
            raise InvalidInput('Use City, ST or street address, city, ST ZIP.')
        return value, None
    if len(parts) != 3 or not parts[0] or not re.search(r'\d', parts[0]) or not re.fullmatch(r"[A-Za-z .'-]+", parts[1]):
        raise InvalidInput('Use City, ST or street address, city, ST ZIP.')
    match = re.fullmatch(r'([A-Za-z]{2})(?:\s+\d{5}(?:-\d{4})?)?', parts[2])
    if not match:
        raise InvalidInput('Use a US state abbreviation and optional ZIP code.')
    state = match.group(1).upper()
    if state not in data()[1]:
        raise InvalidInput('Use a valid US state abbreviation.')
    return value, state


def _census_match(payload, state):
    """Validate the upstream record before routing or caching any of it."""
    matches = payload['result']['addressMatches']
    if not isinstance(matches, list):
        raise ProviderError('Invalid geocoder match list')
    if not matches:
        raise InvalidInput('Address was not found by the US Census geocoder.')
    item = matches[0]
    name = item['matchedAddress']
    matched_state = item['addressComponents']['state']
    if not isinstance(name, str) or not name.strip():
        raise ProviderError('Invalid geocoder address')
    if not isinstance(matched_state, str) or not re.fullmatch('[A-Za-z]{2}', matched_state):
        raise ProviderError('Invalid geocoder state')
    if matched_state.upper() != state:
        raise InvalidInput('Address did not match the requested US state.')
    lat, lon = item['coordinates']['y'], item['coordinates']['x']
    # JSON booleans are Python ints and would otherwise become 0 or 1.
    for coordinate, limit in ((lat, 90), (lon, 180)):
        if (isinstance(coordinate, bool) or not isinstance(coordinate, (int, float))
                or not math.isfinite(coordinate) or abs(coordinate) > limit):
            raise ProviderError('Invalid geocoder coordinates')
    return {'name': name.strip(), 'lat': lat, 'lon': lon, 'state': state}


def resolve_location(value):
    value, state = validate_location(value)
    if state is None:
        return resolve(value)
    result, _ = cached(_address_key(value), 86400, lambda: _fetch_address(value, state))
    return result


def _address_key(value):
    return 'geocode:v1:' + hashlib.sha256(value.lower().encode()).hexdigest()


# Only the second address uses a helper thread. When all slots are occupied
# the caller falls back to sequential work instead of queuing more tasks.
_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='census')
_slots = BoundedSemaphore(4)


def resolve_addresses(start, finish):
    """Resolve two already validated street addresses, preserving endpoint order."""
    keys = _address_key(start), _address_key(finish)
    if keys[0] == keys[1]:
        point = resolve_location(start)
        return point, point
    hits = cache.get_many(keys)
    if hits:
        return hits.get(keys[0]) or resolve_location(start), hits.get(keys[1]) or resolve_location(finish)
    if not _slots.acquire(blocking=False):
        return resolve_location(start), resolve_location(finish)
    try:
        other = _workers.submit(copy_context().run, resolve_location, finish)
        try:
            origin = resolve_location(start)
        finally:
            # Join even on an origin error. Never leave a provider call running
            # after returning an error to the client.
            wait([other])
        return origin, other.result()
    finally:
        _slots.release()


def _fetch_address(value, state):
    payload = request_json('census', CENSUS_URL, {
        'address': value, 'benchmark': 'Public_AR_Current', 'format': 'json',
    }, timeout=10, limit=1_000_000)
    try:
        return _census_match(payload, state)
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ProviderError('Invalid geocoder response') from exc
