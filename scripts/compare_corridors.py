"""Compare city-point corridor policies using saved routes; no network calls."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from routes.engine import (MILES_PER_METER, NoFuelPlan, baseline_plan, data,
                           initial_fuel_price, optimize, project_stations, resolve)

ROUTES = [
    ('chicago-los-angeles', 'Chicago, IL'),
    ('new-york-chicago', 'New York, NY'),
    ('dallas-el-paso', 'Dallas, TX'),
    ('miami-orlando', 'Miami, FL'),
    ('denver-las-vegas', 'Denver, CO'),
]


def compare():
    stations = data()[2]
    results = []
    for name, start in ROUTES:
        route = json.loads((ROOT / 'tests/fixtures' / f'{name}-route.json').read_text())
        miles = route['distance'] * MILES_PER_METER
        candidates = project_stations(route['geometry']['coordinates'], miles, stations)
        price = initial_fuel_price(resolve(start), stations)['price_per_gallon']
        policies = {}
        for limit in (2, 5, 10, 20):
            allowed = [s for s in candidates if s['offset_miles'] <= limit]
            try:
                stops, cost, _ = optimize(miles, allowed, price)
                baseline = baseline_plan(miles, allowed, price)
                policies[str(limit)] = {'cost_usd': cost, 'stop_count': len(stops), 'baseline': baseline}
            except NoFuelPlan:
                policies[str(limit)] = None
        results.append({'route': name, 'distance_miles': round(miles, 2), 'policies': policies})
    return results


if __name__ == '__main__':
    print(json.dumps(compare(), indent=2))
