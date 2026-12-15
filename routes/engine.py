"""Offline data matching, geometry and minimum-cost fuel purchasing."""
import csv
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Sequence
import gzip
import json
import math
import re
import threading
from statistics import median
from functools import lru_cache
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .errors import InvalidInput

MILES_PER_METER = 0.000621371192
RANGE = 500.0
MPG = 10.0
CAPACITY = RANGE / MPG
CORRIDOR = 20.0
RECOMMENDATION_CORRIDOR = 5.0
MAX_ORIGIN_PRICE_DISTANCE = 25.0
EARTH_RADIUS_MILES = 3958.8
ROOT = Path(__file__).resolve().parent.parent
ASSESSMENT_DATA = ROOT / 'fuel-prices-for-be-assessment.csv'
SAMPLE_DATA = not ASSESSMENT_DATA.exists()
DATA = ROOT / 'data/sample-prices.csv' if SAMPLE_DATA else ASSESSMENT_DATA
CITY_INDEX = ROOT / 'data/us_cities.json.gz'
CENSUS_INDEX = ROOT / 'data/us_census_places_2024.json.gz'


def normalize(value):
    return re.sub(r'[^a-z0-9]', '', value.lower())


_data_lock = threading.Lock()


def data():
    # lru_cache alone allows concurrent first calls to run the loader repeatedly.
    with _data_lock:
        return _load_data()


@lru_cache(maxsize=1)
def _load_data():
    with gzip.open(CITY_INDEX, 'rt', encoding='utf-8') as f:
        index = json.load(f)
    if index.get('format') != 1:
        raise ValueError('Unsupported city index format; rebuild the city index.')
    states = set(index['states'])
    cities = {(normalized, state): {'name': name, 'latitude': latitude,
                                    'longitude': longitude, 'population': population}
              for normalized, state, name, latitude, longitude, population in index['cities']}
    geonames_keys = frozenset(cities)
    with gzip.open(CENSUS_INDEX, 'rt', encoding='utf-8') as f:
        census = json.load(f)
    if census.get('format') != 1:
        raise ValueError('Unsupported Census place index format.')
    for normalized, state, name, latitude, longitude in census['places']:
        if state in states:
            # Existing GeoNames resolutions always win; only add previously
            # unknown, unambiguous Census places. These are still place points.
            cities.setdefault((normalized, state), {'name': name, 'latitude': latitude,
                                                      'longitude': longitude, 'population': 0})
    rows, unmatched = _price_rows(DATA)
    prices_by_id = defaultdict(set)
    for row, price in rows:
        prices_by_id[row['OPIS Truckstop ID']].add(price)
    stations = []
    for row, price in rows:
        key = (normalize(row['City']), row['State'].upper())
        city = cities.get(key)
        if city is None:
            unmatched += 1
            continue
        observations = sorted(prices_by_id[row['OPIS Truckstop ID']])
        stations.append({'id': row['OPIS Truckstop ID'], 'name': row['Truckstop Name'],
                         'address': row['Address'], 'city': row['City'], 'state': row['State'],
                         'price': price, 'lat': city['latitude'], 'lon': city['longitude'],
                         'location_source': 'geonames_city_center' if key in geonames_keys else 'census_place_interior_point',
                         'location_confidence': 'unverified_city_level',
                         'price_conflict': len(observations) > 1,
                         'observed_prices': [float(p) for p in observations]})
    return cities, states, StationIndex(stations, _price_medians(rows, states)), unmatched


def resolve(text):
    parts = [x.strip() for x in text.split(',')]
    if len(parts) != 2:
        raise InvalidInput('Use City, ST (for example Chicago, IL).')
    cities, states, _, _ = data()
    state = parts[1].upper()
    if state not in states:
        raise InvalidInput('Use a valid US state abbreviation.')
    city = cities.get((normalize(parts[0]), state))
    if not city:
        raise InvalidInput('City not found in the offline US city dataset.')
    return {'name': f"{city['name']}, {state}", 'lat': city['latitude'], 'lon': city['longitude'], 'state': state}


def _price_rows(path):
    """Read and deduplicate once, before excluding rows without city matches."""
    unmatched = 0
    unique_rows = []
    seen = set()
    with path.open(encoding='utf-8-sig', newline='') as f:
        for raw in csv.DictReader(f):
            row = {key: value.strip() for key, value in raw.items()}
            identity = tuple(row.values())
            if identity in seen:
                continue
            seen.add(identity)
            try:
                price = Decimal(row['Retail Price'])
                if not price.is_finite() or price <= 0:
                    raise ValueError
            except (ValueError, TypeError, ArithmeticError):
                unmatched += 1
                continue
            unique_rows.append((row, price))
    return unique_rows, unmatched


def _price_medians(rows, states):
    by_state = defaultdict(list)
    for row, price in rows:
        state = row['State'].upper()
        if state in states:
            by_state[state].append(price)
    all_prices = [price for prices in by_state.values() for price in prices]
    return {state: median(prices) for state, prices in by_state.items()}, (median(all_prices) if all_prices else None)


class StationIndex(Sequence):
    """Read-only station order, one-degree cells and fallback prices per worker."""

    def __init__(self, stations, medians=None):
        self.rows = tuple(stations)
        self.medians = medians
        self.grid = {}
        for index, station in enumerate(self.rows):
            cell = (math.floor(station['lon']), math.floor(station['lat']))
            self.grid.setdefault(cell, []).append(index)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        return self.rows[index]

    def __iter__(self):
        return iter(self.rows)

    def near_origin(self, origin):
        # Spherical cap bounding box. The exact haversine test still decides
        # eligibility. Fall back to a full scan at the poles or date line.
        lat, lon = origin['lat'], origin['lon']
        radius = MAX_ORIGIN_PRICE_DISTANCE / EARTH_RADIUS_MILES
        dy = math.degrees(radius) + 1e-9
        if abs(lat) + dy >= 90:
            return self.rows
        dx = math.degrees(math.asin(math.sin(radius) / math.cos(math.radians(lat)))) + 1e-9
        if abs(lon) + dx >= 180:
            return self.rows
        indices = [i for x in range(math.floor(lon-dx), math.floor(lon+dx)+1)
                   for y in range(math.floor(lat-dy), math.floor(lat+dy)+1)
                   for i in self.grid.get((x, y), ())]
        # Preserve source order for equal distance, price and ID.
        return (self.rows[i] for i in sorted(indices))


def initial_fuel_price(origin, stations):
    """Use the nearest matched city-level point as a disclosed starting-price proxy."""
    if not stations:
        raise NoFuelPlan('No matched fuel-price records are available.')
    latitude = math.radians(origin['lat'])
    def distance(station):
        lat2 = math.radians(station['lat'])
        dlat = lat2-latitude
        dlon = math.radians(station['lon']-origin['lon'])
        a = math.sin(dlat/2)**2 + math.cos(latitude)*math.cos(lat2)*math.sin(dlon/2)**2
        return 2*EARTH_RADIUS_MILES*math.asin(math.sqrt(min(1.0, max(0.0, a))))
    nearby = stations.near_origin(origin) if isinstance(stations, StationIndex) else stations
    chosen = min(nearby, key=lambda s: (distance(s), s['price'], str(s.get('id', ''))), default=None)
    nearest_distance = distance(chosen) if chosen is not None else math.inf
    if nearest_distance > MAX_ORIGIN_PRICE_DISTANCE:
        state = origin.get('state')
        if not state:
            raise OriginPriceUnavailable('No nearby price and origin state is unavailable.')
        medians = stations.medians if isinstance(stations, StationIndex) else None
        state_prices, national = medians or data()[2].medians
        chosen_price = state_prices.get(state, national)
        if chosen_price is None:
            raise OriginPriceUnavailable('No usable fuel prices are available.')
        state_match = state in state_prices
        return {'price_per_gallon': float(chosen_price), 'station_id': '', 'station_name': '',
                'city': '', 'state': state, 'estimated_city_distance_miles': None,
                'method': 'state_median' if state_match else 'national_median',
                'confidence': 'low' if state_match else 'very_low',
                'price_conflict': False, 'observed_prices': []}
    return {'price_per_gallon': float(chosen['price']), 'station_id': chosen.get('id', ''), 'station_name': chosen['name'],
            'city': chosen['city'], 'state': chosen['state'],
            'estimated_city_distance_miles': round(nearest_distance, 2),
            'method': 'matched_local_city' if nearest_distance < 0.01 else 'nearest_city_within_25_miles',
            'confidence': 'city_estimate' if nearest_distance < 0.01 else 'medium_estimate',
            'price_conflict': chosen.get('price_conflict', False),
            'observed_prices': chosen.get('observed_prices', [float(chosen['price'])])}


def estimated_consumed_cost(distance, origin_price, total_purchase_cost):
    """Value consumed fuel under this optimizer's full initial tank assumption.

    Trips within range use only initial fuel. For longer trips, the optimizer
    buys just enough for the destination and leaves no meaningful surplus.
    """
    if distance <= RANGE:
        amount = Decimal(str(distance)) * Decimal(str(origin_price)) / Decimal(str(MPG))
        return float(amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    return total_purchase_cost


def project_stations(coords, distance_miles, stations):
    """Project city-level points to a simplified polyline and scale to OSRM road distance."""
    # Equirectangular geometry is local to each segment; suitable only for a corridor estimate.
    points = [(float(lon), float(lat)) for lon, lat in coords]
    # Reuse the grid and retain the closest projection for each row.
    grid = stations.grid if isinstance(stations, StationIndex) else StationIndex(stations).grid
    segments = []
    cumulative = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        k = math.cos(math.radians((y1 + y2) / 2))
        dx, dy = (x2-x1)*k*69.0, (y2-y1)*69.0
        length = math.hypot(dx, dy)
        segments.append((x1, y1, x2, y2, k, dx, dy, length, cumulative))
        cumulative += length
    if cumulative == 0:
        return []
    best = {}
    scanned_cells = 0
    for x1, y1, x2, y2, k, dx, dy, length, start in segments:
        lat_margin = CORRIDOR / 69.0 + 0.001
        lon_margin = lat_margin / max(abs(k), 0.01)
        min_lon = max(-180, math.floor(min(x1, x2)-lon_margin))
        max_lon = min(180, math.floor(max(x1, x2)+lon_margin))
        min_lat = max(-90, math.floor(min(y1, y2)-lat_margin))
        max_lat = min(90, math.floor(max(y1, y2)+lat_margin))
        scanned_cells += (max_lon-min_lon+1) * (max_lat-min_lat+1)
        if scanned_cells > 100_000:
            raise InvalidRouteGeometry('Route geometry is too complex to process.')
        for lon_cell in range(min_lon, max_lon+1):
            for lat_cell in range(min_lat, max_lat+1):
                for index in grid.get((lon_cell, lat_cell), ()):
                    station = stations[index]
                    lon, lat = station['lon'], station['lat']
                    if (lat < min(y1, y2)-lat_margin or lat > max(y1, y2)+lat_margin
                            or lon < min(x1, x2)-lon_margin or lon > max(x1, x2)+lon_margin):
                        continue
                    px, py = (lon-x1)*k*69.0, (lat-y1)*69.0
                    t = max(0.0, min(1.0, (px*dx+py*dy)/(length*length))) if length else 0.0
                    offset = math.hypot(px-t*dx, py-t*dy)
                    previous = best.get(index)
                    if previous is None or offset < previous[0]:
                        mile = (start + t * length) / cumulative * distance_miles
                        # The planning point lies on the route. Keep the separate
                        # CSV city point so nobody mistakes this for a pump entrance.
                        best[index] = (offset, mile, [x1 + t * (x2-x1), y1 + t * (y2-y1)])
    candidates = [{**stations[index], 'offset_miles': offset, 'mile': mile,
                   'route_point': point}
                  for index, (offset, mile, point) in best.items() if offset <= CORRIDOR]
    return sorted(candidates, key=lambda s: (s['mile'], s['price'], str(s.get('id', ''))))


class InvalidRouteGeometry(Exception):
    pass


class NoFuelPlan(Exception):
    pass


class OriginPriceUnavailable(NoFuelPlan):
    pass


def _d(value):
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _receipt(gallons, price):
    return (gallons * _d(price)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def validate_fuel_plan(distance, stops):
    """Replay fuel using Decimal; optional measured access legs default to zero."""
    fuel, position, departure = _d(CAPACITY), Decimal(0), Decimal(0)
    mpg, tolerance = _d(MPG), Decimal('0.0000001')
    for stop in stops:
        mile = _d(stop['mile'])
        approach = _d(stop.get('approach_miles', 0))
        leave = _d(stop.get('departure_miles', 0))
        if mile < position or approach < 0 or leave < 0:
            raise NoFuelPlan('Fuel plan has invalid leg distances.')
        fuel -= (mile - position + departure + approach) / mpg
        if fuel < -tolerance:
            raise NoFuelPlan('A proposed fuel stop is outside the available range.')
        bought = _d(stop['gallons'])
        fuel += bought
        if fuel > _d(CAPACITY) + tolerance or bought < 0:
            raise NoFuelPlan('A proposed purchase exceeds tank capacity.')
        position, departure = mile, leave
    fuel -= (_d(distance) - position + departure) / mpg
    if fuel < -tolerance or _d(distance) < position:
        raise NoFuelPlan('Destination is outside the available range.')
    return float(max(Decimal(0), fuel))


_MILE_TOLERANCE = Decimal('0.0000001')
_MIN_PROGRESS = Decimal('0.000001')


def _decimal_stations(candidates):
    return [{**s, 'mile': _d(s['mile']), 'price': _d(s['price'])} for s in candidates]


def baseline_plan(distance, candidates, origin_price):
    """Furthest reachable stop, filling to capacity or just enough to finish."""
    distance, fuel, position = _d(distance), _d(CAPACITY), Decimal(0)
    mpg, tank = _d(MPG), _d(CAPACITY)
    total = _receipt(tank, origin_price)
    raw_stops = []
    ordered = sorted(_decimal_stations(candidates),
                     key=lambda s: (s['mile'], -s['price'], str(s.get('id', ''))))
    miles = [s['mile'] for s in ordered]
    end = bisect_left(miles, distance)
    while distance-position > fuel*mpg + _MILE_TOLERANCE:
        # Rightmost reachable mile, with the lowest price last at that mile.
        index = bisect_right(miles, position + fuel*mpg + _MILE_TOLERANCE, hi=end) - 1
        if index < 0 or miles[index] <= position + _MIN_PROGRESS:
            raise NoFuelPlan('Baseline cannot find a reachable matched station.')
        current = ordered[index]
        mile = current['mile']
        fuel -= (mile-position)/mpg
        position = mile
        bought = max(Decimal(0), min(tank, (distance-position)/mpg) - fuel)
        fuel += bought
        total += _receipt(bought, current['price'])
        raw_stops.append({'mile': position, 'gallons': bought})
    validate_fuel_plan(distance, raw_stops)
    return {'total_purchase_cost_usd': float(total), 'stop_count': len(raw_stops)}


def _optimize(distance, candidates, origin_price):
    distance, origin_price = _d(distance), _d(origin_price)
    if distance < 0 or origin_price <= 0:
        raise ValueError('Invalid distance or starting price')
    margin = Decimal('0.001')
    mpg, tank, range_miles = _d(MPG), _d(CAPACITY), _d(RANGE)
    stations = []
    ordered = sorted(_decimal_stations(candidates),
                     key=lambda s: (s['mile'], s['price'], str(s.get('id', ''))))
    for s in ordered:
        if s['mile'] <= margin or s['mile'] >= distance-margin:
            continue
        if stations and abs(s['mile']-stations[-1]['mile']) < _MIN_PROGRESS:
            if s['price'] < stations[-1]['price']:
                stations[-1] = s
        else:
            stations.append(s)
    fuel, position = tank, Decimal(0)
    stops, raw_stops = [], []
    total = _receipt(tank, origin_price)
    miles = [s['mile'] for s in stations]
    target = None
    while distance-position > fuel*mpg + _MILE_TOLERANCE:
        # Only the first stop needs a full-tank search. Later iterations
        # already know the target selected when buying at the previous stop.
        if target is None:
            end = bisect_right(miles, position + fuel*mpg + _MILE_TOLERANCE)
            if not end:
                raise NoFuelPlan(f'No matched station reachable after mile {position:.1f}.')
            target = min(stations[:end], key=lambda s: (s['price'], -s['mile'], str(s.get('id', ''))))
        current = target
        fuel -= (current['mile']-position)/mpg
        position = current['mile']
        start = bisect_right(miles, position + _MIN_PROGRESS)
        end = bisect_right(miles, position + range_miles + _MILE_TOLERANCE)
        ahead = stations[start:end]
        cheaper = next((s for s in ahead if s['price'] < current['price']), None)
        if cheaper:
            needed, target = (cheaper['mile']-position)/mpg, cheaper
        elif distance-position <= range_miles + _MILE_TOLERANCE:
            needed, target = (distance-position)/mpg, None
        elif ahead:
            needed = tank
            target = min(ahead, key=lambda s: (s['price'], -s['mile'], str(s.get('id', ''))))
        else:
            raise NoFuelPlan(f'No matched station within range after mile {position:.1f}.')
        bought = max(Decimal(0), needed-fuel)
        fuel += bought
        cost = _receipt(bought, current['price'])
        total += cost
        raw_stops.append({'mile': position, 'gallons': bought})
        stops.append({**current, 'mile': float(position), 'price': float(current['price']), 'gallons': float(bought), 'cost': float(cost)})
    remaining = validate_fuel_plan(distance, raw_stops)
    return stops, float(total), round(remaining, 3)


def _identity(stop):
    return (str(stop.get('id', '')), _d(stop['mile']), _d(stop['price']))


def optimize(distance, candidates, origin_price):
    """Optimize, then safely remove zero-dollar stops when receipts stay equal."""
    stops, total, remaining = _optimize(distance, candidates, origin_price)
    # Bound optional cleanup; use only already-selected candidates, never invent a stop.
    if len(stops) > 20:
        return stops, total, remaining
    while True:
        changed = False
        for stop in stops:
            if stop['cost'] != 0:
                continue
            allowed = {_identity(s) for s in stops if _identity(s) != _identity(stop)}
            subset = [candidate for candidate in candidates if _identity(candidate) in allowed]
            try:
                other, other_total, other_remaining = _optimize(distance, subset, origin_price)
            except NoFuelPlan:
                continue
            if len(other) < len(stops) and _d(other_total) <= _d(total):
                stops, total, remaining = other, other_total, other_remaining
                changed = True
                break
        if not changed:
            return stops, total, remaining
