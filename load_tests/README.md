# Local JMeter load test

This plan is deliberately limited to a local test. **Never load-test the public OSRM demo or an environment without authorization.** The OSRM stub binds to localhost and always returns the same captured Chicago–Los Angeles route, irrespective of the coordinates in the request. It is a test fixture, not a routing server.

The tests use actual HTTP between JMeter and a two-worker, four-threads-per-worker Gunicorn server, plus a local stub on a cache miss. The request body, route, and fuel data are the same on every iteration. The test checks HTTP success and that the response contains `total_fuel_purchase_cost_usd`. It does not verify every result field, exercise a diverse set of routes, establish production capacity, or include external routing, TLS, reverse proxy, distributed cache, or network latency. It is a closed-loop workload: each thread waits for a response before sending the next request. Throughput and latency depend on machine, warmup, ramp, worker settings, and the load generator competing with the server for CPU and memory.

## Setup

Install Java and [Apache JMeter 5.6.3](https://jmeter.apache.org/download_jmeter.cgi). Verify the binary's SHA-512 and its PGP signature using the release's checksum, signature and Apache KEYS; establish trust in the signing key separately. Set `JMETER` to the installed `bin/jmeter` executable. Install the project's dependencies and the local load test's Gunicorn:

```bash
.venv/bin/pip install -r requirements.txt -r load_tests/requirements.txt
```

Run these in separate terminals from the project root:

```bash
.venv/bin/python load_tests/osrm_stub.py
```

```bash
OSRM_URL=http://127.0.0.1:18081 .venv/bin/gunicorn config.wsgi:application \
  --bind 127.0.0.1:18080 --workers 2 --threads 4 --timeout 60 --log-level warning
```

Warm the workers by making several requests; confirm the stub and app are running before starting JMeter:

```bash
for n in 1 2 3 4; do
  curl -fsS -o /dev/null -X POST http://127.0.0.1:18080/api/routes/ \
    -H 'Content-Type: application/json' \
    -d '{"start":"Chicago, IL","finish":"Los Angeles, CA"}' || break
done
```

Run 20,000 requests, then summarize the resulting CSV. JMeter requires a new output filename or an empty file for each run.

```bash
"$JMETER" -n -t load_tests/route.jmx -Jthreads=100 -Jloops=200 -Jramp=10 \
  -l /tmp/spotter-results.jtl -j /tmp/spotter-jmeter.log
.venv/bin/python load_tests/summarize.py /tmp/spotter-results.jtl
```

Stop both services with Ctrl-C after the test. `threads × loops` is the number of samples, not simultaneous users over the full test; the ramp period adds users gradually. The summary computes nearest-rank percentiles and measures the interval from the first sample's start to the last sample's completion.

## Latest run after price fallback and fewer-stop changes

On December 14, 2026, 100 JMeter threads each made 200 requests with a ten-second ramp against a single warmed city route, two local Gunicorn workers and an OSRM stub. All 20,000 requests returned HTTP 200 with no assertion failures. The sample interval was 39.611 seconds: 504.9 requests/second, mean 144.6 ms, p50 157 ms, p95 208 ms, p99 225 ms and maximum 322 ms. This run does not measure real providers, cold/varied routes, TLS, production capacity or sustained memory behavior. A process-local plan cache included the bounded alternative; cold heuristic cost is excluded.

## Previous run after improvement-plan changes

On December 14, 2026, after the five-mile recommendation policy, receipt rounding, route-only replay and baseline comparison were added, 100 JMeter threads each made 200 requests with a ten-second ramp against the local warm-cache route and OSRM stub. All 20,000 requests returned HTTP 200 and no assertion failed. The sample interval was 50.324 seconds: 397.4 requests/second, mean 198.3 ms, p50 218 ms, p95 270 ms, p99 284 ms and maximum 408 ms. The two Gunicorn workers showed approximately 93–94 MiB RSS each afterward; RSS includes shared pages and is not peak memory or a leak test. The preceding run below reported 561.9 requests/second and 202 ms p99, but these are single local runs and do not isolate the cause of the difference. Neither is a real-provider, cold-route, address or production-capacity benchmark.

## Previous run after Census coverage and consumed-fuel changes

On December 14, 2026, after adding Census place points and separate consumption fields, 100 JMeter threads each made 200 requests with a ten-second ramp against the local warm-cache route and OSRM stub. All 20,000 requests returned HTTP 200 with zero assertion failures. Over 35.595 seconds the run achieved 561.9 requests/second, with mean 130.2 ms, p50 142 ms, p95 189 ms, p99 202 ms, and maximum 330 ms. The two Gunicorn workers showed about 82 MiB RSS each afterward; that is a snapshot including shared pages, not peak memory or a leak test. This is one repeated route, not a real-provider, cold-route, address or production-capacity benchmark.

## Previous run after requirements-document update

On December 14, 2026, the local warm-cache plan was repeated after the documentation update: 100 threads, 200 loops and a ten-second ramp; 20,000 HTTP 200 responses and no assertion failures. The sample interval was 36.625 seconds (546.1 requests/second), mean 124.2 ms, p50 130 ms, p95 187 ms, p99 199 ms and maximum 307 ms. This is the same repeated city route against two local Gunicorn workers and the OSRM stub. It excludes cold/unique routes, external services and real network/TLS; it is not a production capacity or memory-soak test.

## Previous run after Swagger and Postman additions

On December 14, 2026, with the same local setup and 100 threads, 200 loops and a ten-second ramp, 20,000 requests returned HTTP 200 with no assertion failures. The sample interval was 34.130 seconds (586.0 requests/second), mean 122.7 ms, p50 133 ms, p95 174 ms, p99 188 ms and maximum 266 ms. The same route, stub, warm-cache and local-machine limitations described above apply. Swagger itself was verified separately in a browser and was not the endpoint under load. Worker RSS after this run was approximately 67–69 MiB each; RSS includes shared pages and does not establish peak memory or absence of leaks.

## Previous two-field API run

On December 14, 2026, JMeter 5.6.3 and Java 21 ran on the same eight-logical-CPU machine as the local Gunicorn server. With 100 threads, 200 loops and a ten-second ramp, the two-field API returned 20,000 HTTP 200 responses with zero assertion failures. The measured sample interval was 39.330 seconds (508.5 requests/second); mean latency was 134.4 ms, p50 139 ms, p95 205 ms, p99 222 ms, and maximum 346 ms. This is a closed-loop run with the same warmed city-to-city request and a local OSRM stub. It does not exercise Census geocoding, remote routing latency, unique-route cache misses, a real network or TLS, sustained memory growth, or a million concurrent requests. A post-run snapshot showed approximately 67 MiB RSS for each worker; RSS includes shared pages and is not peak RSS or proof of no leak.

## Historical runs

These historical measurements used the earlier three-field request contract, before the current two-field API and Census address support. They have not been remeasured for the current code. On December 14, 2026, JMeter 5.6.3 with Java 21 and the Django app ran on the same eight-logical-CPU workstation. A 20-thread, 100-loop baseline before projection caching produced 2,000 HTTP 200 responses in 12.556 seconds, p50 80 ms, p95 132 ms and p99 152 ms. A second run after the change produced 2,000 HTTP 200 responses in 4.958 seconds, p50 4 ms, p95 9 ms and p99 11 ms. The same five-second ramp was used, so the second run's throughput is constrained by ramp-up and is not a capacity estimate.

A larger post-change run with 100 threads, 200 loops and a ten-second ramp produced 20,000 HTTP 200 responses, zero JMeter assertion failures, 527.6 requests/second over 37.905 seconds, p50 133 ms, p95 197 ms, p99 209 ms and maximum 290 ms. The mean was 127.2 ms. These measurements concern only this single, warmed, local route. They cannot predict performance for cold or unique routes, client think time, longer routes, production hardware, a million users, or network/provider failures. No sustained memory soak was run; a snapshot after this run showed about 89 MiB RSS per Gunicorn worker, which excludes the larger temporary memory peak during initial dataset loading and counts shared pages in each process.
