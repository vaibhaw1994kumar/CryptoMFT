"""D4 IOC rerun: per-IOC timeline (offset s, qty, filled, avg px), hedge lag, end positions, impact setting (VM, short-lived; no ids)."""
import gzip, json, sys
from collections import defaultdict
from pathlib import Path
def rows(p):
    p = Path(p)
    if not p.exists(): p = Path(str(p) + ".gz")
    if not p.exists(): return []
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f: return [json.loads(l) for l in f if l.strip()]
for d in sys.argv[1:]:
    d = Path(d); print("=====", d)
    ev = rows(d / "routing_events.jsonl")
    t0 = next(r["ts_ns"] for r in ev if r.get("event_type") == "PARENT_OPENED")
    f = rows(d / "session_fills.jsonl")
    pos = defaultdict(float)
    for r in f:
        q = float(r["fill_quantity"]); pos[r["venue"]] += q if str(r["side"]).lower().startswith("b") else -q
    print(" end position by venue from fills", {k: round(v, 4) for k, v in pos.items()})
    by = sorted([r for r in f if r["venue"] == "BYBIT"], key=lambda r: r["ts_ns"])
    bn = sorted([r for r in f if r["venue"] == "BINANCE"], key=lambda r: r["ts_ns"])
    for a in by:
        h = next((b for b in bn if b["ts_ns"] >= a["ts_ns"]), None)
        print(" IOC fill t+%.0fs qty %s px %s | hedge qty %s px %s lag_ms %.2f" % ((a["ts_ns"]-t0)/1e9, a["fill_quantity"], a["fill_price"], h and h["fill_quantity"], h and h["fill_price"], h and (h["ts_ns"]-a["ts_ns"])/1e6))
    o = [r for r in rows(d / "session_orders.jsonl") if r["venue"] == "BYBIT" and r.get("post_only") is False]
    print(" IOC orders", len(o), "limits", sorted({str(r.get("limit_price")) for r in o}), "filled n", sum(1 for r in o if float(r.get("filled_quantity") or 0) > 0))
    for r in sorted(o, key=lambda r: r.get("terminal_ts_ns") or 0):
        print("  t+%.0fs q %s filled %s avg %s %s" % (((r.get("terminal_ts_ns") or t0)-t0)/1e9, r["quantity"], r["filled_quantity"], r.get("average_price"), r.get("cancel_reason") or ""))
    m = json.loads((d / "session_manifest.json").read_text())
    s = json.dumps(m)
    for k in ("impact", "own_take", "consume_liquidity", "level"):
        i = s.find(k); 
        if i >= 0: print(" manifest", k, s[max(0, i-80):i+160])
