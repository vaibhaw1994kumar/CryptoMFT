"""Build instructions of 7 Dec, Step 11c (a reader, no decision logic): the passive-seeking shadow's signal against simulated passive fill quality.
For each PARENT_PASSIVE_SHADOW row whose slice was actually sent PASSIVE, the slice's maker fills are found by opportunity id (sor-<parent>-slice<k>-send<n>, n = the order of sent
slices) and summarised: filled fraction of the slice, and the fill cost in bps against the shadow's fair value at decision (fees in, positive = a cost; buy: price x (1 + fee) - fv).
Rows are grouped by whether the signal favoured waiting; the relation is also given as a least-squares slope and R squared of fill fraction on side-signed signal. SIMULATED fills.
Usage: python signal_vs_fills.py OUT.json RUN_DIR [RUN_DIR ...]"""
import json
import statistics
import sys
from pathlib import Path


def rows(p):
    p = Path(p)
    return [json.loads(l) for l in p.open()] if p.exists() else []


def ols(x, y):
    if len(x) < 3 or statistics.pvariance(x) == 0:
        return None
    mx, my = statistics.mean(x), statistics.mean(y)
    b = sum((a - mx) * (c - my) for a, c in zip(x, y)) / sum((a - mx) ** 2 for a in x)
    ss = sum((c - my) ** 2 for c in y)
    r2 = 1 - sum((c - (my + b * (a - mx))) ** 2 for a, c in zip(x, y)) / ss if ss else None
    return {"slope": b, "r2": r2, "n": len(x)}


def run(d):
    d = Path(d)
    ev = rows(d / "routing_events.jsonl")
    sent = [r for r in ev if r.get("event_type") == "PARENT_SLICE" and "tactic" in r]
    send_no = {}
    for n, r in enumerate(sent, 1):
        send_no.setdefault((r["slice"], r["ts_ns"]), n)
    fills = {}
    for f in rows(d / "session_fills.jsonl"):
        if (f.get("order") or {}).get("post_only"):
            fills.setdefault(f["opportunity_id"], []).append(f)
    out = []
    for s in (r for r in ev if r.get("event_type") == "PARENT_PASSIVE_SHADOW" and r.get("would") in ("POST", "TAKE") and r.get("actual_tactic") == "PASSIVE"):
        n = send_no.get((s["slice"], s["ts_ns"]))
        if n is None:
            continue
        pid = s["parent_order"]
        fl = fills.get(f"sor-{pid}-slice{s['slice']}-send{n}", [])
        q = sum(float(f["fill_quantity"]) for f in fl)
        buy = fl[0]["side"] == "BUY" if fl else None
        cost = None
        if q > 0:
            px = sum(float(f["fill_quantity"]) * float(f["fill_price"]) for f in fl) / q
            fee = sum(float(f["fee"]) for f in fl) / (q * px) * 1e4
            fv = s["fair_value"]
            cost = ((px - fv) / fv * 1e4 + fee) if buy else ((fv - px) / fv * 1e4 + fee)
        out.append({"run": d.name, "slice": s["slice"], "signal_bps": s["signal_bps"], "favours_wait": s["favours_wait"], "would": s["would"],
                    "size": s["size"], "filled": q, "fill_fraction": min(1.0, q / s["size"]) if s["size"] else None, "passive_cost_bps": cost, "c_take_bps": s["c_take_bps"]})
    return out


out, dirs = sys.argv[1], sys.argv[2:]
allr = [x for d in dirs for x in run(d)]
groups = {}
for k in (True, False):
    g = [x for x in allr if x["favours_wait"] is k]
    c = [x["passive_cost_bps"] for x in g if x["passive_cost_bps"] is not None]
    groups["favours_wait" if k else "against_waiting"] = {"slices": len(g), "filled_any": sum(1 for x in g if x["filled"] > 0),
                                                          "mean_fill_fraction": statistics.mean([x["fill_fraction"] for x in g]) if g else None,
                                                          "mean_passive_cost_bps": statistics.mean(c) if c else None, "mean_take_cost_bps_at_decision": statistics.mean([x["c_take_bps"] for x in g]) if g else None}
# side-signed signal: the shadow's favours_wait is side_sign * signal > threshold; the parent here is one side, so the sign is taken from favours_wait's definition (buy: +)
rel = ols([x["signal_bps"] for x in allr], [x["fill_fraction"] for x in allr])
res = {"label": "Step 11c, SIMULATED passive fills (not own fills); p ASSUMED in the shadow; EXPLORATORY", "runs": dirs, "slices": len(allr), "by_signal": groups,
       "fill_fraction_on_signal_bps": rel, "rows": allr}
Path(out).write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({k: res[k] for k in ("slices", "by_signal", "fill_fraction_on_signal_bps")}, indent=1, default=str))
