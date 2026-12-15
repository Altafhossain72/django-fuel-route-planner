"""Build the US-only city index from geonamescache; run when updating the dataset."""
import gzip
import json
from importlib.metadata import version
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import geonamescache
from routes.engine import normalize


def build():
    if version('geonamescache') != '3.0.2':
        raise RuntimeError('Install geonamescache==3.0.2 from requirements-data.txt.')
    gc = geonamescache.GeonamesCache(min_city_population=500)
    states = gc.get_us_states()
    cities = {}
    for city in gc.get_cities().values():
        if city['countrycode'] != 'US' or city['admin1code'] not in states:
            continue
        key = (normalize(city['name']), city['admin1code'])
        if key not in cities or city['population'] > cities[key]['population']:
            cities[key] = {k: city[k] for k in ('name', 'latitude', 'longitude', 'population')}
    return {'format': 1, 'source': 'GeoNames via geonamescache 3.0.2 cities500',
            'states': sorted(states),
            'cities': [[key[0], key[1], value['name'], value['latitude'], value['longitude'], value['population']]
                       for key, value in sorted(cities.items())]}


if __name__ == '__main__':
    output = ROOT / 'data/us_cities.json.gz'
    payload = json.dumps(build(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    with output.open('wb') as f:
        with gzip.GzipFile(filename='', mode='wb', fileobj=f, mtime=0) as gz:
            gz.write(payload)
    print(f'Wrote {output}: {output.stat().st_size} bytes')
