"""Summarize JMeter's CSV output without external dependencies."""
import csv
import math
import sys
from collections import Counter

with open(sys.argv[1], newline='') as f:
    rows = list(csv.DictReader(f))
if not rows:
    raise SystemExit('No samples')
elapsed = sorted(int(row['elapsed']) for row in rows)
start = min(int(row['timeStamp']) for row in rows)
end = max(int(row['timeStamp']) + int(row['elapsed']) for row in rows)
def percentile(p):
    return elapsed[max(0, math.ceil(p*len(elapsed))-1)]
errors = sum(row['success'].lower() != 'true' for row in rows)
print('samples:', len(rows), 'errors:', errors, 'response_codes:', dict(Counter(row['responseCode'] for row in rows)))
print('duration_s:', round((end-start)/1000, 3), 'throughput_per_s:', round(len(rows)*1000/(end-start), 1))
print('latency_ms: mean', round(sum(elapsed)/len(elapsed), 1), 'p50', percentile(.5), 'p95', percentile(.95), 'p99', percentile(.99), 'max', elapsed[-1])
