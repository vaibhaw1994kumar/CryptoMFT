"""SOR desk order part 9: aggregates of one replay output folder (VM, short-lived reader; no order ids leave the VM). Usage: python3 agg_sor.py <out_dir> [...]"""
import gzip, json, sys
from collections import Counter, defaultdict
from pathlib import Path

BANDS = [(0, 1000, "<1k"), (1000, 10000, "1k-10k"), (10000, 20000, "10k-20k"), (20000, 50001, "20k-50k"), (50001, 1e18, ">50k")]
def band(usd):
    for lo, hi, n in BANDS:
        if lo <= usd < hi: return n
def rows(p):
    p = Path(p)
    if not p.exists(): p = Path(str(p) + ".gz")
    if not p.exists(): return []
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f:
        return [json.loads(l) for l in f if l.strip()]

def agg(d):
    d = Path(d); out = {"dir": d.name}
    orders = rows(d / "session_orders.jsonl")
    ob = defaultdict(Counter)
    for o in orders:
        q, px = float(o["quantity"]), float(o["limit_price"] or 0)
        kind = "maker" if o.get("post_only") else "taker"
        ob[f'{o["venue"]}:{kind}'][band(q * px) if px else "no_price"] += 1
    out["orders_by_venue_kind_band"] = {k: dict(v) for k, v in sorted(ob.items())}
    fills = rows(d / "session_fills.jsonl")
    fb = defaultdict(lambda: {"n": 0, "base": 0.0, "usd": 0.0, "fee": 0.0})
    per_order = defaultdict(float)
    for f in fills:
        k = f'{f["venue"]}:{"maker" if (f.get("order") or {}).get("post_only") else "taker"}'
        fb[k]["n"] += 1; fb[k]["base"] += float(f["fill_quantity"]); fb[k]["usd"] += float(f["fill_notional"]); fb[k]["fee"] += float(f["fee_delta"] or 0)
        per_order[(k, f["order_id"])] += float(f["fill_notional"])
    out["fills_by_venue_kind"] = {k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in sorted(fb.items())}
    cb = defaultdict(Counter)
    for (k, _oid), usd in per_order.items():
        cb[k][band(usd)] += 1
    out["filled_orders_by_band_usd"] = {k: dict(v) for k, v in sorted(cb.items())}
    ev = Counter(r.get("event_type") for r in rows(d / "routing_events.jsonl"))
    out["routing_and_parent_events"] = dict(sorted(ev.items()))
    par = [r for r in rows(d / "routing_events.jsonl") if str(r.get("event_type", "")).startswith("PARENT_")]
    out["parent_rows"] = [{k: v for k, v in r.items() if k not in ("ledger_event_id", "order_id", "intent_id", "parent_id")} for r in par][:12]
    lim = d / "session_limits_and_stops.json"
    if lim.exists():
        L = json.load(open(lim)); sq = L.get("stop_quoting") or {}
        out["breaker"] = {k: sq.get("breaker", {}).get(k) for k in ("tripped", "trip_count", "state", "pause_count")}
        out["signals_blocked_by_breaker"] = sq.get("signals_blocked_by_breaker")
        dc = sq.get("hedge_dust_carry") or {}
        out["dust"] = {"mode": dc.get("mode"), "carried_events": dc.get("carried_events"), "bound_episodes": (dc.get("bound") or {}).get("episodes"), "bound_signals_blocked": (dc.get("bound") or {}).get("signals_blocked")}
        out["stop_quoting_other"] = {k: (v if not isinstance(v, (dict, list)) else json.dumps(v)[:300]) for k, v in sq.items() if k not in ("breaker", "hedge_dust_carry", "breaker_alarms")}
        out["strategy_rejects_nonzero"] = {k: v for k, v in (sq.get("strategy_reject_counts") or {}).items() if v}
        out["risk_gate_refusals"] = sq.get("risk_gate_refusals_by_reason")
        out["session_limits_config"] = (sq.get("session_limits") or {}).get("config")
        out["session_limits_state"] = {k: v for k, v in (sq.get("session_limits") or {}).items() if k != "config"}
        tb = L.get("limits_that_bound", {})
        out["limits_that_bound_keys"] = list(tb)
        out["limits_that_bound_nonrate"] = {k: json.dumps(v)[:400] for k, v in tb.items() if k != "rate_limiter"}
        out["ledger_event_type_counts"] = L.get("ledger_event_type_counts")
    rec = d / "economic_reconciliation.json"
    if rec.exists():
        R = json.load(open(rec)); c = R.get("consolidated", {})
        out["econ"] = {"status": R.get("status"), **{k: c.get(k) for k in ("opening_equity", "closing_equity", "fees_at_fill_time", "funding", "inventory_revaluation", "trading_pnl", "realized_pnl", "identity_residual") if k in c}}
        out["econ_all_keys"] = list(c)
        out["end_positions"] = {k: v for k, v in R.get("ledger", {}).get("balances", {}).items() if "USDT" not in k.split(":")[-1]}
    g = d / "economics_gate.json"
    if g.exists():
        G = json.load(open(g)); out["gate"] = {"decision": G.get("decision"), "funding": G.get("funding"), "failures": [x[:300] for x in G.get("failures", [])]}
    pe = d / "session_pair_economics.json"
    if pe.exists():
        S = json.load(open(pe)).get("summary", {})
        out["pair"] = {k: {kk: S[k].get(kk) for kk in ("n", "mean", "median", "p5", "p95")} for k in ("pair_gross_bps", "pair_net_bps", "unhedged_interval_s") if k in S}
    pa = d / "session_participation_audit.json"
    if pa.exists():
        P = json.load(open(pa)); lv = P.get("levels", [])
        out["participation_max_own_over_public"] = max((x.get("own_over_public") or 0) for x in lv) if lv else None
    rr = d / "session_run_record.json"
    if rr.exists():
        try:
            X = json.load(open(rr)); out["run"] = {k: X.get(k) for k in ("data_span_s", "wall_s", "speed_x")}
        except Exception as e: out["run"] = str(e)
    err = d / "run.err"
    if err.exists():
        t = err.read_text().strip().splitlines(); out["stderr_tail"] = t[-3:]
    return out

print(json.dumps([agg(a) for a in sys.argv[1:]], indent=1, default=str))
