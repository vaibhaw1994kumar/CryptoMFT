"""HOLE RULE COST (owner 5 Dec) step 4: the scan cache OFF against ON on the same day. A short-lived results reader (no logic for src/).
Must be IDENTICAL: signals, orders, fills, pair net (and positions, cash, equity, ledger event counts, evaluations). Reported, may differ: reject counts by reason. Also: the cache hit rate per venue,
and which output files are byte-equal. usage: python3.12 compare_cache_runs.py OFF_DIR ON_DIR [OUT_JSON]"""
import hashlib, json, sys
from pathlib import Path
off, on = Path(sys.argv[1]), Path(sys.argv[2])
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
rows = lambda p: sum(1 for _ in open(p)) if p.exists() else None
def find(o, key):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == key:
                return v
            r = find(v, key)
            if r is not None:
                return r
    elif isinstance(o, list):
        for x in o:
            r = find(x, key)
            if r is not None:
                return r
    return None
mo, mn = (json.load(open(d / "session_manifest.json")) for d in (off, on))
po, pn = (json.load(open(d / "session_pair_economics.json"))["summary"] for d in (off, on))
must = {}
for name in ("session_signals.jsonl", "session_orders.jsonl", "session_fills.jsonl", "session_pair_economics.jsonl", "session_pair_ledger.jsonl"):
    must[name] = {"rows_off": rows(off / name), "rows_on": rows(on / name), "byte_equal": sha(off / name) == sha(on / name)}
for key in ("positions", "cash_by_venue", "equity_at_book_mids", "ledger_event_counts", "fills_by_source", "residual_at_end"):
    must[key] = {"equal": mo.get(key) == mn.get(key), "off": mo.get(key) if key != "ledger_event_counts" else None}
sc_o, sc_n = mo["strategy_counters"], mn["strategy_counters"]
for key in ("evaluations", "signals"):
    must["counter_" + key] = {"off": sc_o.get(key), "on": sc_n.get(key), "equal": sc_o.get(key) == sc_n.get(key)}
must["pair_net"] = {"off": po["pair_usdt"]["net_usdt_total"], "on": pn["pair_usdt"]["net_usdt_total"], "rows_off": po["pair_usdt"]["rows_net"], "rows_on": pn["pair_usdt"]["rows_net"],
                    "bps_off": po["pair_net_bps"], "bps_on": pn["pair_net_bps"], "equal": po == pn}
ro, rn = sc_o.get("rejects", {}), sc_n.get("rejects", {})
rejects = {k: {"off": ro.get(k, 0), "on": rn.get(k, 0)} for k in sorted(set(ro) | set(rn))}
counts = find(mn, "dq_scan_cache_counts")
hit = {v: dict(c, hit_rate=round(c["hits"] / max(1, c["hits"] + c["misses"]), 4)) for v, c in (counts or {}).items()}
files = sorted({p.name for p in off.iterdir() if p.is_file()} | {p.name for p in on.iterdir() if p.is_file()})
same = [f for f in files if sha(off / f) == sha(on / f)]
out = {"identical": all(v.get("byte_equal", v.get("equal")) for v in must.values()), "must_be_identical": must, "rejects_by_reason": rejects,
       "rejects_differ": {k: v for k, v in rejects.items() if v["off"] != v["on"]}, "cache_counts_on": hit, "cache_counts_off": find(mo, "dq_scan_cache_counts"),
       "files_byte_equal": same, "files_differ": [f for f in files if f not in same], "wall_s": {"off": find(mo, "wall_s"), "on": find(mn, "wall_s")}}
print(json.dumps({k: out[k] for k in ("identical", "rejects_differ", "cache_counts_on", "files_differ", "wall_s")}, indent=1, default=str))
if len(sys.argv) > 3:
    json.dump(out, open(sys.argv[3], "w"), indent=1, default=str)
