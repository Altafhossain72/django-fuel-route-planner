"""Create an unambiguous US Census 2024 Gazetteer place-point snapshot."""
import argparse
import collections
import csv
import gzip
import hashlib
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from routes.engine import normalize

EXPECTED_SHA256 = 'cf262fc92b2326f7a8c62a89d156a60eb17d64d6d35f7a62310c43bb08972c06'
SOURCE_URL = 'https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip'
SUFFIX = re.compile(r'\s+(city and borough|metropolitan government|unified government|urban county|municipality|borough|village|city|town|CDP)$', re.I)


def build(rows):
    candidates = collections.defaultdict(list)
    for row in rows:
        row = {k.strip(): v.strip() for k, v in row.items()}
        name = SUFFIX.sub('', row['NAME'])
        candidates[(normalize(name), row['USPS'])].append([name, float(row['INTPTLAT']), float(row['INTPTLONG'])])
    # Multiple Census places with the same normalized name and state are not
    # disambiguated with guesses or Census place type.
    places = [[key[0], key[1], *values[0]] for key, values in sorted(candidates.items()) if len(values) == 1]
    return {'format': 1, 'source': SOURCE_URL, 'source_sha256': EXPECTED_SHA256, 'places': places,
            'ambiguous_keys_excluded': sum(len(v) > 1 for v in candidates.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('zipfile', type=Path, help='Unmodified 2024 national Census Gazetteer places ZIP')
    args = parser.parse_args()
    digest = hashlib.sha256(args.zipfile.read_bytes()).hexdigest()
    if digest != EXPECTED_SHA256:
        raise SystemExit('Input SHA-256 does not match the pinned 2024 Gazetteer ZIP')
    with zipfile.ZipFile(args.zipfile) as archive:
        with archive.open('2024_Gaz_place_national.txt') as raw:
            snapshot = build(csv.DictReader(io.TextIOWrapper(raw, encoding='utf-8-sig'), delimiter='\t'))
    output = ROOT / 'data/us_census_places_2024.json.gz'
    payload = json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    with output.open('wb') as file:
        with gzip.GzipFile(filename='', mode='wb', fileobj=file, mtime=0) as gz:
            gz.write(payload)
    print(f"Wrote {len(snapshot['places'])} unambiguous places to {output} ({output.stat().st_size} bytes)")


if __name__ == '__main__':
    main()
