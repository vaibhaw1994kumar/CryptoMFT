"""Book receive(arrival) - exchange delay inside the 2 s after each part start vs elsewhere, per venue; counts over 500/1000/2000 ms; plus per-hour counts over 1000 ms for Binance (all events in canonical)."""
import gzip, json, sys
from collections import defaultdict
from pathlib import Path
s = Path(sys.argv[1]); C = defaultdict(lambda: defaultdict(int)); H = defaultdict(lambda: defaultdict(int))
for part in sorted(p for p in s.glob("part-*") if p.is_dir()):
    try:
        t0 = json.loads((part/"live_part_manifest.json").read_text())["started_ts_ns"]
        fh = gzip.open(part/"canonical.jsonl.gz", "rt") if (part/"canonical.jsonl.gz").exists() else (part/"canonical.jsonl").open()      # plain parts too (4 Dec, the close-worker VM hour is not gzipped)
    except Exception:
        continue
    try:
        for line in fh:
            r = json.loads(line)
            et = r.get("event_type", "")
            if not r.get("exchange_ts_ns"):
                continue
            kind = "book" if et.startswith("BOOK") else ("trade" if "TRADE" in et else None)
            if kind is None:
                continue
            v = r.get("venue"); d = (r["receive_ts_ns"] - r["exchange_ts_ns"]) / 1e6
            w = "rot2s" if r["receive_ts_ns"] - t0 < 2e9 else "else"
            k = C[(v, kind, w)]; k["n"] += 1
            for t in (500, 1000, 2000):
                if d > t: k[f">{t}"] += 1
            if d > 1000:
                H[(v, kind)][str(r["receive_ts_ns"] // 3_600_000_000_000 % 24)] += 1
    except Exception:
        continue
print(json.dumps({"by_window": {"|".join(k): dict(v) for k, v in sorted(C.items())}, "over_1000_by_utc_hour": {"|".join(k): dict(sorted(v.items(), key=lambda x: int(x[0]))) for k, v in H.items()}}, indent=0))
