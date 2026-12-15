# Fuel route planner

This Django 6.1.4 API takes two US locations and returns a driving route, fuel stops and estimated costs. City trips use one OSRM call on a cache miss. **Station positions are unverified city-level points:** the supplied price file has no station coordinates. Stops, distances to stops and costs are estimates and should not be used as real travel instructions.

[Requirements and benchmarks](REQUIREMENTS.md) · [Postman collection](postman/Fuel-Route.postman_collection.json) · [Load-test procedure](load_tests/README.md)

## Choose the price data

**To reproduce the assessment**, place the original `fuel-prices-for-be-assessment.csv` beside `manage.py` before starting Django. It is excluded from Git. Restart the server after adding or replacing the file.

**For a quick demo**, run the commands below as-is. If the original file is absent, Django loads `data/sample-prices.csv`, which contains fictional stations and prices at GeoNames city points. The map and `data_quality.price_data` identify the active source. The sample does not represent actual fuel prices.

| Saved Chicago to Los Angeles route | Lowest cost | Fewer stops |
|---|---:|---:|
| Assessment CSV used in the video | $636.02 · 10 stops | $636.81 · 6 stops |
| Synthetic demo CSV | $577.16 · 8 stops | $577.76 · 5 stops |

The test suite checks the corresponding totals for whichever file is active. The data coverage and benchmark results below use the assessment CSV.

## Start and try

Requires Python 3.12+, internet access for installation and live providers, and browser internet access for Leaflet, map tiles and Swagger UI assets.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
```

Open the map at http://127.0.0.1:8000/ or Swagger UI at http://127.0.0.1:8000/api/docs/. The OpenAPI JSON is at http://127.0.0.1:8000/api/schema/. Swagger uses pinned assets from unpkg and needs browser internet access.

Import [the Postman collection](postman/Fuel-Route.postman_collection.json). Its `baseUrl` defaults to `http://127.0.0.1:8000`. Send **Chicago to Los Angeles** twice on the same worker with an empty cache. Check the following in Postman.

1. Under **Headers**, the first request should show `X-Provider-Calls: 1` and `X-Route-Cache: miss`. The repeat should show `0` and `hit`. Compare `Server-Timing` for both requests.
2. Under **Test Results**, the collection drives each modeled leg at 10 MPG, checks fuel on arrival and after purchases against a 50-gallon tank, and reconciles receipts to the cent. It checks the alternative too, when available.
3. Send the invalid state example. Expect a JSON 400 and zero external calls. Use individual requests to respect public provider limits.

```bash
curl -sS -i http://127.0.0.1:8000/api/routes/ \
  -H 'Content-Type: application/json' \
  -d '{"start":"Chicago, IL","finish":"Los Angeles, CA"}'
```

An abbreviated response for the saved Chicago–Los Angeles route is shown below; it omits the optional fewer-stop alternative. This uses the supplied CSV, the stated assumptions and saved route geometry; a live result can differ.

```json
{
  "distance_miles": 2018.63,
  "fuel_efficiency_mpg": 10.0,
  "tank_capacity_gallons": 50.0,
  "initial_tank_cost_usd": 169.95,
  "fuel_purchased_en_route_usd": 466.07,
  "total_fuel_purchase_cost_usd": 636.02,
  "estimated_fuel_consumed_cost_usd": 636.02,
  "estimated_fuel_remaining_gallons": 0.0,
  "baseline_comparison": {"total_purchase_cost_usd": 664.45, "stop_count": 4, "difference_from_optimized_usd": 28.43},
  "fuel_balance_validation": "route-only; station access distances are not measured"
}
```

### Compare the plans on the map

Submit the trip once. When an alternative is available, select **Lowest fuel cost** or **Fewer stops**. The markers, gallons, purchase total and stop list update from the same response. Switching plans makes no new API request. The route line stays in place.

Numbered markers show the city estimates. At close zoom, a dotted line connects each estimate to its projected position on the route. The API returns this position as `route_point` in `[longitude, latitude]` order for each stop. The dotted line shows straight-line separation only. It cannot establish driving access to a station. The GeoJSON includes the primary plan. The alternative has its own ordered stop list in `fewer_stops_plan`.

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

For that saved route, the bounded heuristic also found a six-stop plan at $636.81, $0.79 more than the ten-stop minimum-cost model. This is a heuristic and does not include actual detours.

The full response also contains start/finish coordinates, `initial_fuel_price_source`, numbered `fuel_stops`, `data_quality`, and `map` as a GeoJSON FeatureCollection. The map popup shows the original station name/address, price, purchased gallons, location source and route offset. `observed_prices` and `price_conflict` identify differing CSV prices for the same OPIS ID; no timestamp is available to establish the latest price.

## Inputs and limits

Send exactly `start` and `finish` as strings. Accepted inputs are an indexed `City, ST` or a supported `street address, city, ST ZIP` (ZIP optional). Use two-letter state abbreviations. City inputs resolve to an offline GeoNames city center or Census place interior point; supported addresses use the [US Census geocoder](https://geocoding.geo.census.gov/geocoder/Geocoding_Services_API.html). Ambiguous Census place names are excluded; existing GeoNames matches take priority and choose the largest indexed population. ZIP-only inputs, coordinates, landmarks, full state names, non-ASCII names, some small towns and arbitrary free-form text are not supported. Census may not match every valid address. US endpoints do not ensure that the route stays in the US. Alaska, Hawaii and other disconnected places may not have a road route.

The starting price is selected from the supplied CSV in this order: (1) lowest price at a matching local city-level point; (2) lowest price at the nearest matched city-level point within 25 straight-line miles; (3) the median of valid, deduplicated price rows for the origin state; (4) the national median of valid, deduplicated **US-state** rows when the origin state has no price records. The response exposes the method and confidence. State and national medians are low/very-low confidence estimates, not local pump prices; for those fallbacks the station and distance fields do not identify an actual station. This avoids silently applying a distant station's price while allowing more supported US origins. Hawaii and Alaska currently use the national fallback.

### Error handling

Route errors include `code`, a safe `error` message and an `X-Request-ID` response header. Use the ID to find the matching log event. The map also shows the ID for server errors.

| HTTP | Meaning | Client action |
|---|---|---|
| 400, 405, 413, 415 | Invalid input, wrong method, oversized body or unsupported content type | Correct the request before sending it again. |
| 422 | No road route, starting price or feasible modeled plan | Check endpoints and data coverage. |
| 500 | Unexpected application error | Report the request ID. |
| 502 | Provider connection, response or geometry error | Check provider health before retrying. |
| 503 | Local demo guard or upstream throttling or unavailability | Wait at least the `Retry-After` seconds returned. |
| 504 | Provider connection or read timeout | Retry later if needed. |

Each upstream HTTP attempt disables redirects and automatic retries. A 429 or 503 pauses new calls to that provider in this worker. We accept [Retry-After](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.3) in seconds or HTTP date form, bound the delay to 1–3,600 seconds and use two seconds for absent or malformed values. Trips that need only cached data still work. Connect and read timeouts do not impose a total deadline. A proxy or server may enforce its own limits and serve different errors.

## Fuel model and accuracy

- A full initial tank is **purchased at departure**: 500-mile range / 10 mpg = 50 gallons. The initial per-gallon price follows the disclosed local/nearest/state/national CSV fallback hierarchy above. Every tier is a proxy, not a verified origin pump price.
- `total_fuel_purchase_cost_usd` includes the entire initial purchase plus later receipts, even if fuel is left. `estimated_fuel_consumed_cost_usd` values only modeled fuel consumed. For 100 miles at $3/gal, the tank purchase is $150, modeled consumption is $30, and 40 gallons remain. For longer routes the current optimizer buys just enough to finish. Detours, traffic, grade and fuel availability are excluded.
- Prices, route positions and fuel-balance calculations use `Decimal`. Each purchase receipt is rounded once to cents using `ROUND_HALF_UP`; totals sum those rounded receipts. Fuel quantities are represented as JSON numbers for replay, while the map displays three decimals. The greedy method optimizes unrounded purchase cost; individually rounded receipts can differ by cents from the mathematically unrounded optimum.
- The fixed-route greedy algorithm starts with a prepaid full tank. At a stop, if a cheaper candidate is reachable, it buys only enough to reach the first cheaper one; otherwise it fills or buys enough to finish. Example: at mile 400 the truck has 10 gallons; a cheaper stop at mile 800 needs 40 gallons, so it buys 30. The optimizer is compared against an independent discrete solver in tests.
- Candidate points are searched within 20 straight-line miles of the simplified route, but only points within **5 miles** are eligible for recommendation. This excludes the earlier Evans estimate 19.43 miles away. A route-only replay verifies modeled fuel balance and capacity; it **does not** verify access to a real station or include unmeasured detours. The API returns 422 if its eligible candidates cannot form a plan; that does not prove that a real route is impossible.
- For plans of at most 20 stops, a bounded zero-dollar-stop cleanup recomputes the remaining purchases and removes such a stop only if the resulting route-only plan is feasible and the displayed purchase total does not rise. The response may also include `fewer_stops_plan`: a greedy removal heuristic using only stops from the minimum-cost plan, limited to at most the lesser of $1.00 or 0.5% additional displayed cost, rounded down to cents. It examines plans of at most 20 stops and is not guaranteed to find the fewest possible stops. Both alternatives exclude unmeasured detours.
- The response also compares the plan with a simple furthest-reachable-stop/fill-up baseline using the **same estimated candidates**, prices and receipt rules. The difference is signed: per-receipt rounding can make the baseline cheaper by cents. It is not a real-world savings guarantee.

The 5-mile threshold was tested on five captured routes, not the entire USA. All five produced a modeled plan at 2, 5, 10 and 20 miles. For Chicago–Los Angeles, the 2/5/10/20-mile estimates were respectively $638.65/7 stops, $636.02/10, $630.98/10 and $630.93/12; the wider filters are not necessarily cheaper once actual detours are considered. Run `python scripts/compare_corridors.py` to reproduce the comparison. City points do not establish station entrance location, road direction, detour cost or whether the 500-mile range is physically feasible.

## Data, routing and performance

Of 8,151 CSV rows, the current in-memory join retains 7,253 city-matched rows, excludes 872 unmatched rows and collapses 26 duplicate rows after trimming whitespace. For the 462 matched OPIS IDs with differing recorded prices, all observed prices are reported on the selected stop or starting price; optimization uses the selected row's price. There is no timestamp, so this choice may be stale or optimistic. Records with the same ID may have conflicting details; the app does not infer which price is current.

The bundled indices are derived from GeoNames via geonamescache 3.0.2 ([CC BY 4.0](https://www.geonames.org/export/)) and the [2024 US Census national Gazetteer places file](https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip). Census interior points are not truck-stop coordinates. Rebuild deliberately and restart processes after data changes:

```bash
pip install -r requirements-data.txt
python scripts/build_city_index.py
curl -fL https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip -o /tmp/2024_Gaz_place_national.zip
python scripts/build_census_places.py /tmp/2024_Gaz_place_national.zip
```

OSRM returns the route in one request. A cold city–city request uses one external call; one address uses one Census call plus OSRM; two distinct addresses use up to two Census calls plus OSRM. Caches are per process and bounded; cache eviction, expiry and other workers can trigger more calls later. Browser tiles and assets are separate requests. The OSRM demo's local guard is not distributed across workers. Do not load-test the public services.

### Latency and call limits

- The WSGI application loads the CSV, price medians, city data and spatial grid once at startup. Restart after changing the data. The origin search checks nearby grid cells and uses the same great-circle calculation, price ordering and 25-mile cutoff. Short trips within the initial tank skip stop projection.
- Two distinct uncached street addresses can resolve concurrently after local validation. One helper handles the second address, with four helper slots per worker and a sequential fallback. Both lookups may run even when one returns no match. A repeated address only requires one lookup.
- Concurrent misses for the same geocode, road route or response share work within the process. Failed loads wake waiting requests and are eligible for retry. Successful geocodes and routes expire after 24 hours. Serialized JSON expires after one hour and is keyed by the actual route and both resolved endpoints, including their names. The server creates fresh HTTP headers for each request.
- [Server-Timing](https://www.w3.org/TR/server-timing/) reports application milliseconds for completed stages and total view processing. Stages include resolution, route lookup, price lookup and projection, planning, and serialization when performed. Postman elapsed time also includes network and server overhead.
- `X-Provider-Calls` counts outbound HTTP attempts started by this request, including failed calls. Only the initiating request counts shared work. `X-Route-Cache` describes the road route alone. It can be `miss`, `hit`, `shared` or `none` when no lookup completed. See [offline benchmarks](REQUIREMENTS.md#latency-benchmarks).

### Logging and deployment

The `routes.requests` logger emits one JSON event per route request to stderr by default. It includes UTC time, request ID, status, result code, provider counts, timing and cache outcomes. Failures include the stage. Unexpected exceptions include class and frame locations. The event omits request bodies, endpoint names, coordinates, provider URLs, exception text and local variables. Set `ROUTE_LOG_LEVEL=WARNING` for upstream failures and internal errors only. Review separate proxy and server logs before accepting real addresses. Geocoding sends the street address to Census, and OSRM receives endpoint coordinates.

The local quick start uses `config.settings`. For an HTTPS deployment, use `DJANGO_SETTINGS_MODULE=config.production`, set `DJANGO_SECRET_KEY` to a randomly generated secret of at least 50 characters and supply explicit comma-separated hosts in `DJANGO_ALLOWED_HOSTS`. This profile disables debug, redirects HTTP and uses secure cookies. Only set `DJANGO_TRUST_HTTPS_PROXY=1` behind a trusted proxy that strips incoming `X-Forwarded-Proto` and sets it correctly.

Run `python manage.py check --deploy` with the deployment environment. HSTS initially covers this host for 300 seconds. Expect warnings W005 and W021 for subdomains and preload. Only after verifying HTTPS for the whole domain and accepting the long-term commitment, `DJANGO_HSTS_PRELOAD=1` sets a one-year policy with subdomains and the preload directive. CI checks that profile with a disposable key. See the [Django deployment checklist](https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/).

For a larger deployment, measure provider wait time first. A nearby [self-hosted OSRM](https://github.com/Project-OSRM/osrm-backend) can be configured with `OSRM_URL`. Compare its road data, profile, geometry, mileage and plan results against representative trips before switching. The public demo remains the default. [Django's local cache](https://docs.djangoproject.com/en/6.1/topics/cache/#local-memory-caching) and the duplicate-request guard are process-local. Scaling to multiple workers requires shared rate limiting for the public demo. A shared cache would also need dataset and policy versioning, location-data access controls and cross-worker duplicate suppression.

## Verify

```bash
pip install -r requirements-data.txt -r requirements-qa.txt  # optional full source/schema checks
python -m pip check
python manage.py check
python manage.py test -v 2
python -m unittest discover -s tests -v
openapi-spec-validator api_docs/openapi.json
```

Tests include invalid requests, real OSRM-style HTTP 400 errors, state/national fallback selection, malformed Census names, states and coordinates, exact decimal rounding, Dallas zero-cost-stop cleanup, 500-mile boundaries, known access-leg replay, receipt reconciliation, price conflicts, baseline comparison, route/GeoJSON ordering, provider-call counts, and independent optimizer/spatial checks. The route-only feasibility proof excludes access legs when they are not measured. Full source/schema tests need the optional dependencies. See [REQUIREMENTS.md](REQUIREMENTS.md) for an independent checklist and known gaps.

Before deployment, verify station coordinates and truck access, use a provider suited to the traffic, and configure shared quotas, privacy controls, TLS and production secrets. The demo is unauthenticated and uses a process-local cache.

### Verification results

[Requirements and verification](REQUIREMENTS.md) separates the current offline checks from earlier live and load tests. Run `python scripts/benchmark_routes.py` for local timing, `python scripts/benchmark_providers.py` for simulated provider latency and `python scripts/compare_corridors.py` for station eligibility thresholds.
