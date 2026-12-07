"""Step 6, a read-only sensitivity report beside the table (not used by any run): the same samples (impact_prep.arrival_samples, 29 Oct) at several decision-to-arrival delays, summarised.
A run wrapper: it calls the committed function and prints counts and quantiles. Usage: PYTHONPATH=src python sensitivity.py <recording> <out.json> <delay_s> [<delay_s> ...]"""
import json
import math
import sys

from new_backtest import impact_prep as P

rec, out, delays = sys.argv[1], sys.argv[2], [float(x) for x in sys.argv[3:]]
doc = {"label": "EXPLORATORY, PROXY: recorded public prints and books of 29 Oct 2026; every print stands for a maker fill; sensitivity only, no table is written from this", "by_delay_s": {}}
for d in delays:
    samples, counts = P.arrival_samples(rec, [1, 5, 20, 100, 500], d, day="2026-10-29", log=lambda *a: None)
    cells = {}
    for (venue, size, regime), xs in samples.items():
        xs = sorted(xs)
        q = lambda p: xs[max(0, min(len(xs) - 1, math.ceil(p * len(xs)) - 1))]
        cells[size] = {"n": len(xs), "share_zero": sum(1 for x in xs if x == 0.0) / len(xs), "share_against_us": sum(1 for x in xs if x > 0.0) / len(xs), "mean": sum(xs) / len(xs),
                       "p50": q(0.5), "p75": q(0.75), "p95": q(0.95), "p99": q(0.99), "p99_9": q(0.999), "max": xs[-1], "min": xs[0]}
    doc["by_delay_s"][str(d)] = {"counts": counts, "venue": "BINANCE", "by_size": cells}
    print("done", d, flush=True)
with open(out, "x") as f:
    json.dump(doc, f, indent=1)
