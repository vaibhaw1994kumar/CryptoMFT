"""Read-only: receive - exchange time of the Binance and Bybit book events and trades in +-2 s of each failure time (rec3v), as min / median / max ms, per 250 ms bucket. Part 9 follow-up item 4."""
import datetime, glob, gzip, json, statistics, sys
rec, times = sys.argv[1], sys.argv[2:]
day = datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc)
parts = []
for p in sorted(glob.glob(f"{rec}/part-*/live_part_manifest.json")):
    m = json.load(open(p)); parts.append((m["started_ts_ns"], m["closed_ts_ns"], p.rsplit("/", 1)[0]))
for T in times:
    hh, mm, ss = T.split(":"); t = int((day + datetime.timedelta(hours=int(hh), minutes=int(mm), seconds=float(ss))).timestamp() * 1e9)
    lo, hi = t - 2 * 10**9, t + 2 * 10**9
    use = [d for s, c, d in parts if c >= lo - 10**9 and s <= hi + 10**10]
    b = {}
    for d in use:
        for f, kind in (("canonical", "book"), ("trades", "trade")):
            for l in gzip.open(f"{d}/{f}.jsonl.gz", "rt"):
                e = json.loads(l)
                x, r = e.get("exchange_ts_ns"), e.get("receive_ts_ns")
                if e.get("venue") not in ("BINANCE", "BYBIT") or not x or not r or not (lo <= x <= hi): continue
                b.setdefault((e["venue"], kind, (x - lo) // (25 * 10**7)), []).append((r - x) / 1e6)
    print(f"== {T}: receive - exchange (ms) per 250 ms of exchange time")
    for k in sorted(b, key=lambda k: (k[0], k[1], k[2])):
        v = b[k]
        print(f"  {k[0]:8} {k[1]:5} +{k[2] * 0.25 - 2:5.2f}s  n {len(v):4}  min {min(v):8.1f}  med {statistics.median(v):8.1f}  max {max(v):8.1f}")
