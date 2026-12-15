import hashlib
import json
import time
from pathlib import Path

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

from .caching import cached
from .engine import (SAMPLE_DATA, CAPACITY, RANGE, CORRIDOR, RECOMMENDATION_CORRIDOR, MILES_PER_METER, MPG,
    InvalidRouteGeometry, NoFuelPlan, OriginPriceUnavailable, data,
    initial_fuel_price, project_stations)
from .diagnostics import error_response as _error, observed
from .errors import InvalidInput
from .provider import NoRoute, ProviderBusy, ProviderError, ProviderTimeout, fetch_route
from .locations import resolve_addresses, resolve_location, validate_location
from .planning import plan_fuel


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidInput('Duplicate JSON field.')
        result[key] = value
    return result


@require_GET
def index(request):
    return HttpResponse((Path(__file__).parent / 'map.html').read_text(encoding='utf-8'))


@require_GET
def swagger_ui(request):
    return HttpResponse((Path(__file__).parent / 'swagger.html').read_text(encoding='utf-8'))


@require_GET
def api_schema(request):
    schema = Path(__file__).resolve().parent.parent / 'api_docs/openapi.json'
    return HttpResponse(schema.read_text(encoding='utf-8'), content_type='application/json')


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


def _route_key(provider, origin, destination):
    return 'osrm:v2:' + _digest([provider, origin['lon'], origin['lat'],
                                 destination['lon'], destination['lat']])


def _render_plan(origin, destination, route_data, metrics):
    """Compute and serialize the successful response once per resolved trip."""
    started = time.perf_counter()
    _, _, stations, unmatched = data()
    price = initial_fuel_price(origin, stations)
    distance = route_data['distance'] * MILES_PER_METER
    geometry = route_data['geometry']
    # A full initial tank covers short trips, so no purchase is needed.
    candidates = project_stations(geometry['coordinates'], distance, stations) if distance > RANGE else []
    metrics.elapsed('projection', started)
    projected_at = time.perf_counter()
    plan = plan_fuel(distance, candidates, price['price_per_gallon'])
    metrics.elapsed('planning', projected_at)
    planned_at = time.perf_counter()
    features = [{'type': 'Feature', 'geometry': geometry, 'properties': {'type': 'route'}}]
    features.extend({
        'type': 'Feature',
        'geometry': {'type': 'Point', 'coordinates': [stop['lon'], stop['lat']]},
        'properties': {'type': 'fuel_stop', **stop},
    } for stop in plan['fuel_stops'])
    content = JsonResponse({
        'start': origin, 'finish': destination, 'distance_miles': round(distance, 2),
        'duration_minutes': round(route_data['duration']/60, 1), 'fuel_efficiency_mpg': MPG,
        'tank_capacity_gallons': CAPACITY, 'initial_fuel_price_source': price,
        **plan, 'map': {'type': 'FeatureCollection', 'features': features},
        'data_quality': {
            'station_coordinates': 'city-level point estimate, not station location',
            'corridor_miles': CORRIDOR, 'recommendation_corridor_miles': RECOMMENDATION_CORRIDOR,
            'unmatched_price_rows': unmatched, 'detours_included': False,
            'price_data': 'Synthetic sample prices' if SAMPLE_DATA else 'supplied CSV; date unknown',
        },
    }).content
    metrics.elapsed('serialize', planned_at)
    return content


@csrf_exempt
@never_cache
@observed
def route(request, metrics):
    if request.method != 'POST':
        response = _error('method_not_allowed', 'Only POST is supported.', 405)
        response['Allow'] = 'POST'
        return response
    started = time.perf_counter()
    try:
        if request.content_type != 'application/json':
            return _error('unsupported_media_type', 'Content-Type must be application/json.', 415)
        try:
            body = json.loads(request.body, object_pairs_hook=_unique_object)
        except InvalidInput:
            raise
        except (ValueError, RecursionError):
            return _error('invalid_input', 'Malformed or excessively nested JSON.', 400)
        if not isinstance(body, dict):
            raise InvalidInput('Request body must be an object.')
        if set(body) != {'start', 'finish'}:
            raise InvalidInput('Provide exactly start and finish.')
        start_value, start_state = validate_location(body['start'])
        finish_value, finish_state = validate_location(body['finish'])
        metrics.stage = 'resolve'
        if start_state and finish_state:
            origin, destination = resolve_addresses(start_value, finish_value)
        elif start_state:
            # Reject an unknown offline city before spending a geocoder call.
            destination = resolve_location(finish_value)
            origin = resolve_location(start_value)
        else:
            origin = resolve_location(start_value)
            destination = resolve_location(finish_value)
        metrics.elapsed('resolve', started)
        metrics.stage = 'route'
        resolved_at = time.perf_counter()

        def load_route():
            route_data = fetch_route(settings.OSRM_URL, origin, destination)
            # Fingerprint the actual result once, including duration and geometry.
            return route_data, _digest(route_data)

        route_key = _route_key(settings.OSRM_URL, origin, destination)
        (route_data, fingerprint), metrics.route_cache = cached(route_key, 86400, load_route)
        metrics.elapsed('route', resolved_at)
        metrics.stage = 'plan'
        # Coordinates alone cannot distinguish matched addresses or fallback states.
        # The CSV and algorithms are immutable for this process-local cache's life.
        body_key = 'response:v1:' + _digest([fingerprint, origin, destination])
        content, metrics.response_cache = cached(
            body_key, 3600, lambda: _render_plan(origin, destination, route_data, metrics))
        # Return a fresh response so request-specific headers are never shared.
        return HttpResponse(content, content_type='application/json')
    except RequestDataTooBig:
        return _error('request_too_large', 'Request body exceeds the size limit.', 413)
    except InvalidInput as exc:
        return _error('invalid_input', str(exc), 400)
    except OriginPriceUnavailable as exc:
        return _error('origin_price_unavailable', str(exc), 422)
    except NoFuelPlan as exc:
        return _error('no_fuel_plan', str(exc), 422,
                      detail='No feasible plan was found among matched city-level estimates; this does not prove no real stations exist.')
    except NoRoute:
        return _error('no_route', 'Routing provider could not find a driving route.', 422)
    except ProviderBusy as exc:
        response = _error('provider_busy', 'Provider is busy. Retry later.', 503)
        response['Retry-After'] = str(exc.retry_after)
        return response
    except ProviderTimeout:
        return _error('provider_timeout', 'External provider timed out.', 504)
    except InvalidRouteGeometry:
        return _error('invalid_route_geometry', 'Routing provider returned geometry that is too complex.', 502)
    except ProviderError as exc:
        metrics.failure['upstream_reason'] = exc.reason
        if exc.status is not None:
            metrics.failure['upstream_status'] = exc.status
        return _error('provider_error', 'External provider unavailable or returned an invalid response.', 502)
