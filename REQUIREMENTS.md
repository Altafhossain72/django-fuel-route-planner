# Requirements and verification

This document maps the assessment requirements to the implementation and identifies the limits an independent reviewer should check. The results below use the assessment CSV. See [data setup](README.md#choose-the-price-data) to reproduce them.

| Requirement | Implementation | Limitation to verify |
| --- | --- | --- |
| US start and finish | `POST /api/routes/` accepts exactly `start` and `finish`; `routes/locations.py` resolves indexed cities or supported Census street addresses. | Not all small towns, landmarks, ZIP-only inputs, coordinates or non-ASCII names are supported. Routes between US endpoints can cross borders. |
| Route map | OSRM geometry is returned as GeoJSON; Leaflet renders the selected plan, with numbered city estimates and dotted lines to their projections. Both plans share the same route response. | A route may not exist between disconnected areas. OSRM's driving profile is not a truck profile. |
| Cost-effective fuel stops | `routes/engine.py` projects CSV-associated city-level points onto the route and uses a greedy fixed-route fuel optimizer; `routes/planning.py` adds a bounded fewer-stop heuristic and a baseline. | City-level points are not verified station coordinates. Access, actual detours and availability are unknown. The optimum is conditional on this model. |
| 500-mile range, 10 MPG | Fixed constants imply a 50-gallon tank. A route-only replay checks modeled fuel and capacity; the replay function also accepts measured access legs. | The API has no verified station access distances, so it cannot establish real-world range feasibility. |
| Fuel cost | A full initial tank is assumed purchased at a CSV-derived price. Receipt prices and fuel quantities use Decimal; each receipt is rounded half up to cents. The response reports purchases, modeled consumption and remaining fuel. | Starting price is a disclosed proxy or state/national median. Purchase totals include unused initial fuel; modeled consumption excludes detours. |
| Supplied prices | CSV rows are deduplicated; 7,253 city-matched rows are retained, 872 are unmatched, and 26 duplicates are removed. Conflicting prices for an OPIS ID are exposed. | Data freshness, station coordinates, exact match and fuel availability are unknown. The selected price is not necessarily current. |
| Free routing with few calls | City–city uses one OSRM call on a cold request; address inputs may each add one Census geocoder call. Postman checks the call budget using `X-Provider-Calls`. Caches are process-local. | Demo providers have availability, usage and privacy constraints. Multiple workers or cache expiry can result in more calls across requests. Browser tiles and assets are separate. |
| Latest stable Django | `requirements.txt` pins 6.1.4. | See the [Django release list](https://www.djangoproject.com/download/). |
| Fast results | Bounded caches, a spatial index and a bounded heuristic reduce work. Saved-route benchmarks and a local JMeter plan are provided. | No latency target was specified. Local warm-cache figures do not establish cold, diverse-route, real-provider or production performance. |

## Independent review

1. Install `requirements.txt`, `requirements-data.txt`, and `requirements-qa.txt` in a clean Python 3.12+ environment. Run `pip check`, `python manage.py check`, `python manage.py test -v 2`, `python -m unittest discover -s tests -v`, and `openapi-spec-validator api_docs/openapi.json`. Record failures and skips.
2. Exercise city, address, reversed route, short and long trips, malformed inputs and provider failures. Check `initial_fuel_price_source.method` and `confidence`, including California state median and Hawaii/Alaska national median; these are estimates. Validate that receipt amounts sum to total and that both the primary and optional alternative plans have feasible route-only fuel balances.
3. Inspect Swagger and the Postman collection, including error codes and the optional `fewer_stops_plan`. Newman execution does not prove a Postman desktop import. Verify map labels and actual source data; do not mistake the map points for pump locations.
4. Instrument cold and warm outgoing provider calls for city–city, address–city and two-address requests. Do not load-test public OSRM or Census services. Reproduce the JMeter workload only with the local stub as described in [load_tests/README.md](load_tests/README.md); disclose route, cache state, worker count, sample size and exclusions.
5. Review per-process cache limits, public-provider usage, request size, upstream failures, privacy, authentication, distributed rate limiting and production TLS/secrets. No saved user-owned objects exist today, so BOLA/IDOR is not applicable until such resources are added. Short memory exercises cannot prove the absence of leaks.

The bounded fewer-stop search considers only subsets of the main selected stops, only when there are at most 20, with an additional-cost budget capped at the lesser of $1.00 or 0.5% of the primary displayed cost. It is a greedy heuristic, not a proof of the globally fewest possible stops. The zero-dollar cleanup also recomputes purchases and replays feasibility rather than hiding a stop.


## Latency benchmarks

Run both scripts from the project root with the normal runtime dependencies. They make zero external calls.

```bash
python scripts/benchmark_routes.py 2> /tmp/route-timings.jsonl
python scripts/benchmark_providers.py 2> /tmp/provider-timings.jsonl
```

### Local HTTP percentiles

Run `python scripts/benchmark_http.py 2> /tmp/spotter-http.jsonl` from the project root. This starts temporary loopback servers for Django and a routing stub using the saved Chicago–Los Angeles geometry. There is one untimed warm-up request. A single client times each POST through receipt of the full body, verifies the returned bytes, cache status and provider count, and calculates nearest-rank percentiles.

| December 15, 2026 · 1,000 requests per group | p50 | p95 | p99 |
|---|---:|---:|---:|
| Cache cleared before every request | 12.409 ms | 22.221 ms | 25.012 ms |
| Warm cache | 2.789 ms | 3.629 ms | 3.953 ms |
| Repeat run · cache cleared | 13.488 ms | 24.054 ms | 28.337 ms |
| Repeat run · warm cache | 3.386 ms | 4.826 ms | 5.683 ms |

All 2,000 sequential requests passed in each run. The first run appears in the walkthrough. The repeat used a fresh Python 3.14 environment on the same machine. Timings vary with local load. The dataset remained in memory. The benchmark excludes public routing latency, concurrency and remote network overhead. In a separate Swagger UI demonstration, Chrome measured 1,062.5 ms for one real cache miss and 3.1 ms for its repeat. Those two observations show the live path and are insufficient to estimate live percentiles.

### After diagnostics and failure handling

The December 14, 2026 offline run with default INFO events written to a file measured the following times in milliseconds. The test client uses saved road geometry and a loaded dataset. There were 30 misses and 100 hits per route. These are application measurements with no live HTTP latency.

| Trip | Miss median | Miss p95 | Hit median | Hit p95 |
|---|---:|---:|---:|---:|
| Chicago to Los Angeles | 8.180 | 9.103 | 0.385 | 0.452 |
| New York to Chicago | 3.493 | 4.224 | 0.376 | 0.431 |
| Dallas to El Paso | 2.971 | 3.348 | 0.371 | 0.409 |
| Miami to Orlando | 0.678 | 0.768 | 0.366 | 0.429 |
| Denver to Las Vegas | 1.821 | 1.931 | 0.386 | 0.448 |

The immediate pre-diagnostics Chicago comparison was 8.534 ms on a miss and 0.288 ms on a hit. Request IDs, timing and logging added about 0.1 ms to the observed cached median. Small differences vary between runs. The simulated provider test measured 221.0 ms median for two addresses at 100 ms per HTTP call. It checked three cold calls, zero repeat calls and one shared call for eight concurrent identical city requests against the recorded request headers.

Both test runners passed 72 tests. The optimizer checks include 6,000 discrete cases and 10,000 fractional-distance cases using independent cost models. The latter compares the unrounded objective and separately checks receipt totals after any zero-cent cleanup. All ten saved response bodies were byte-identical to the pre-diagnostics results. OpenAPI and collection schemas passed validation. The Postman sandbox passed 29 assertions across five examples and seven more on a repeat using Django responses with mocked HTTP. This run used no live map or provider traffic.
