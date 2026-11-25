"""OKX clock-offset probe (run wrapper; no reusable logic). Public server-time endpoints only, no keys.

One persistent HTTPS connection per venue, first call discarded, so a round trip is one request, not
TCP + TLS + request. Binance and Bybit run alongside as controls with the same method.
For each sample, venue time v was stamped inside the host's [t0, t1], so the venue's clock offset theta obeys
v - t1 <= theta <= v - t0. Intersecting over all samples gives a hard bound; the low-RTT median is the estimate.
"""
import http.client, json, statistics, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2] / "crypto_MFT_arb_platform"
sys.path.insert(0, str(ROOT / "src"))
from crypto_stat_arb.testnet import verified_ssl_context  # noqa: E402

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 120.0
LABEL = sys.argv[2] if len(sys.argv) > 2 else "MAC (not the production host)"
OUT = HERE / (sys.argv[3] if len(sys.argv) > 3 else "clock_probe.json")

VENUES = {  # host, path, parse(body) -> venue ms (float), resolution ms
    "OKX": ("www.okx.com", "/api/v5/public/time", lambda b: float(b["data"][0]["ts"]), 1.0),
    "BINANCE": ("fapi.binance.com", "/fapi/v1/time", lambda b: float(b["serverTime"]), 1.0),
    "BYBIT": ("api.bybit.com", "/v5/market/time", lambda b: int(b["result"]["timeNano"]) / 1e6, 0.0),
}
ctx = verified_ssl_context()
conns = {v: http.client.HTTPSConnection(h, timeout=5, context=ctx) for v, (h, _, _, _) in VENUES.items()}
samples = {v: [] for v in VENUES}
errors = {v: 0 for v in VENUES}


def call(venue):
    host, path, parse, _ = VENUES[venue]
    conn = conns[venue]
    t0 = time.time_ns()
    conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0", "Connection": "keep-alive"})
    resp = conn.getresponse()
    body = resp.read()
    t1 = time.time_ns()
    if resp.status != 200:
        raise RuntimeError(f"http {resp.status}")
    return t0 / 1e6, t1 / 1e6, parse(json.loads(body))


for v in VENUES:  # warm-up: TCP + TLS, discarded
    call(v)

end = time.monotonic() + SECONDS
while time.monotonic() < end:
    for v in VENUES:
        try:
            samples[v].append(call(v))
        except Exception:  # counted; reconnect on next call
            errors[v] += 1
            conns[v].close()
    time.sleep(0.25)


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 3)


result = {"label": LABEL, "seconds": SECONDS, "method": __doc__.strip(), "venues": {}}
for v, rows in samples.items():
    res = VENUES[v][3]
    rtt = [t1 - t0 for t0, t1, _ in rows]
    off = [vt - (t0 + t1) / 2 for t0, t1, vt in rows]
    lo = max(vt - t1 for t0, t1, vt in rows) - res   # venue ms truncation widens the bound by one unit
    hi = min(vt - t0 for t0, t1, vt in rows) + res
    cut = pct(rtt, 0.10)
    low_rtt = [o for r, o in zip(rtt, off) if r <= cut]
    result["venues"][v] = {
        "host": VENUES[v][0], "n": len(rows), "errors": errors[v],
        "rtt_ms": {q: pct(rtt, p) for q, p in (("p1", .01), ("p50", .5), ("p90", .9), ("p99", .99))} | {"max": round(max(rtt), 3)},
        "offset_mid_ms": {q: pct(off, p) for q, p in (("p1", .01), ("p50", .5), ("p90", .9), ("p99", .99))},
        "offset_low_rtt_median_ms": round(statistics.median(low_rtt), 3),
        "offset_hard_bound_ms": [round(lo, 3), round(hi, 3)],
        "venue_ts_resolution_ms": res,
    }
OUT.write_text(json.dumps(result, indent=1))
print(json.dumps({v: {k: r[k] for k in ("n", "errors", "rtt_ms", "offset_low_rtt_median_ms", "offset_hard_bound_ms")}
                  for v, r in result["venues"].items()}, indent=1))
