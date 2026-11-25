"""Run wrapper (measurement only, read-only) for the C1 fit: on the production host's 24 h Binance bbo capture (mainnet public), (1) the clean feed delay (local - exchange, messages with
delay <= 0.5 s: the backlog episodes excluded), (2) the adverse move of the hedge touch over the delay D (exchange time t to t + D), for a SELL hedge (bid falls) and a BUY hedge (ask rises), by
hedge size: a sample counts for a size only when the touch at t + D holds that size (touch only; the depth walk is NOT included; excluded samples counted). Aggregates only.
usage: python3 measure_moves.py BBO_DIR DELAY_MS [DELAY_MS ...]   (DELAY_MS from the measured delay basis; several to show the sensitivity)"""
import bisect, glob, gzip, json, os, sys
bbo_dir, delays = sys.argv[1], [float(x) for x in sys.argv[2:]]
SIZES = (0.1, 1.0, 5.0)
ts, bid, ask, bsz, asz, clean = [], [], [], [], [], []
feed = []
for f in sorted(glob.glob(f"{bbo_dir}/**/*.jsonl.gz", recursive=True), key=os.path.basename):
    with gzip.open(f, "rt") as fh:
        for line in fh:
            r = json.loads(line)
            d = r["local_ts"] - r["exchange_ts"]
            ok = d <= 0.5
            if ok:
                feed.append(d * 1000)
            ts.append(r["exchange_ts"]); bid.append(r["bid"]); ask.append(r["ask"]); bsz.append(r["bid_size"]); asz.append(r["ask_size"]); clean.append(ok)
feed.sort()
q = lambda xs, p: xs[min(len(xs) - 1, max(0, int(p * len(xs) + 0.999999) - 1))] if xs else None
out = {"label": "MEASURED on the production host (Tokyo VM, owner-named 25 Nov); mainnet PUBLIC Binance USD-M bbo, 22-23 Nov 2026; touch only (depth walk NOT included)",
       "messages": len(ts), "clean_messages": sum(clean),
       "clean_feed_delay_ms": {"p50": round(q(feed, .5), 2), "p90": round(q(feed, .9), 2), "p99": round(q(feed, .99), 2), "p999": round(q(feed, .999), 2), "n": len(feed)}, "by_delay": {}}
step = max(1, len(ts) // 400000)          # about 400k sample starts, evenly spaced
for D in delays:
    res = {}
    for size in SIZES:
        sell, buy, excluded = [], [], 0
        for i in range(0, len(ts), step):
            if not clean[i]:
                continue
            j = bisect.bisect_left(ts, ts[i] + D / 1000.0, lo=i)
            if j >= len(ts) or not clean[j]:
                continue
            if bsz[j] >= size:
                sell.append((bid[i] - bid[j]) / bid[i] * 1e4)
            else:
                excluded += 1
            if asz[j] >= size:
                buy.append((ask[j] - ask[i]) / ask[i] * 1e4)
            else:
                excluded += 1
        both = sorted(sell + buy)
        res[str(size)] = {"samples": len(both), "excluded_size_beyond_touch": excluded, "p50_bps": round(q(both, .5), 3) if both else None, "p90_bps": round(q(both, .9), 3) if both else None,
                          "p95_bps": round(q(both, .95), 3) if both else None, "p99_bps": round(q(both, .99), 3) if both else None, "p999_bps": round(q(both, .999), 3) if both else None,
                          "moves": both}
    out["by_delay"][str(D)] = res
json.dump(out, open("c1_moves.json", "w"))
print(json.dumps({k: v for k, v in out.items() if k != "by_delay"}, indent=1))
for D, res in out["by_delay"].items():
    print(D, {s: {k: v for k, v in r.items() if k != "moves"} for s, r in res.items()})
