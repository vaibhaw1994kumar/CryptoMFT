"""Results reader (6 Dec, switch before/after on v1_20). Reads saved session outputs only; holds no logic a run uses.
Usage: python3 compare_arms.py BASE_DIR ARM_DIR [ARM_DIR ...] > compare.json   (each dir = a `batch_backtest session` output folder; .jsonl files may be gzipped)
Per arm: counts (signals, orders by venue/state, fills, hedge chain states, unwinds, breaker trips), quote withdrawals by reason, strategy rejects, the stale-quote rule block,
the first differing row against BASE in signals / orders / fills (ids dropped: they are derived from the sequence), and P&L (consolidated equity identity, pair economics)."""
from __future__ import annotations
import gzip, json, sys
from collections import Counter
from pathlib import Path

ID_KEYS = {"opportunity_id", "order_id", "fill_id", "parent_id", "ledger_event_id", "chain_id", "event_id"}   # intent_id (sigN-P1) and cancel_reason are kept; "replaced by <order id>" loses its id


def rows(d: Path, name: str) -> list[dict]:
    for p in (d / f"{name}.jsonl.gz", d / f"{name}.jsonl"):
        if p.exists():
            op = gzip.open if p.suffix == ".gz" else open
            with op(p, "rt") as f:
                return [json.loads(line) for line in f if line.strip()]
    return []


def load(d: Path, name: str) -> dict:
    p = d / name
    return json.loads(p.read_text()) if p.exists() else {}


def strip(o):
    if isinstance(o, dict):
        return {k: (v.split(" by ")[0] if k == "cancel_reason" and isinstance(v, str) else strip(v)) for k, v in o.items() if k not in ID_KEYS}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def brief(r: dict, keys) -> dict:
    return {k: r.get(k) for k in keys if k in r}


SIG_KEYS = ("ts", "buy_venue", "sell_venue", "qty", "buy_price", "sell_price", "net_edge_bps")
ORD_KEYS = ("terminal_ts_ns", "venue", "side", "quantity", "limit_price", "post_only", "state", "filled_quantity", "average_price", "cancel_reason", "intent_id")
FILL_KEYS = ("ts_ns", "venue", "side", "fill_quantity", "fill_price", "fee")


def first_diff(a: list[dict], b: list[dict], keys) -> dict | None:
    for i, (x, y) in enumerate(zip(a, b)):
        if strip(x) != strip(y):
            return {"row": i + 1, "base": brief(x, keys), "arm": brief(y, keys)}
    if len(a) != len(b):
        i = min(len(a), len(b))
        return {"row": i + 1, "base": brief(a[i], keys) if i < len(a) else None, "arm": brief(b[i], keys) if i < len(b) else None, "note": "one file ends first"}
    return None


def summary(d: Path) -> dict:
    man, lim = load(d, "session_manifest.json"), load(d, "session_limits_and_stops.json")
    rec, pe = load(d, "economic_reconciliation.json"), load(d, "session_pair_economics.json")
    gate, fund = load(d, "economics_gate.json"), load(d, "funding_report.json")
    sig, orders, fills = rows(d, "session_signals"), rows(d, "session_orders"), rows(d, "session_fills")
    safety = rows(d, "session_safety_events")
    hedge_to = Counter(r.get("to_state") for r in safety if r.get("event_type") == "HEDGE_STATE")
    ev_types = lim.get("ledger_event_type_counts", {})
    stop = lim.get("stop_quoting", {})
    brk = stop.get("breaker", {}) or {}
    cons = rec.get("consolidated", {})
    pes = (pe.get("summary") or {})
    pair_rows = rows(d, "session_pair_economics")
    return {
        "events": man.get("events"), "evaluations": (man.get("strategy_counters") or {}).get("evaluations"),
        "signals_strategy": (man.get("strategy_counters") or {}).get("signals"), "signals_rows": len(sig),
        "orders": len(orders), "orders_by_venue_state": dict(Counter(f"{r.get('venue')}:{r.get('state')}" for r in orders)),
        "maker_orders": sum(1 for r in orders if str(r.get("intent_id", "")).split("-")[-1].startswith("P")),
        "hedge_orders": sum(1 for r in orders if str(r.get("intent_id", "")).split("-")[-1].startswith("H")),
        "cancel_reasons": dict(Counter((r.get("cancel_reason") or "").split(" by ")[0] for r in orders if r.get("state") == "CANCELLED")),
        "fills": len(fills), "fills_by_venue": dict(Counter(r.get("venue") for r in fills)),
        "hedge_chains_opened": ev_types.get("HEDGE_CHAIN_OPENED", 0), "hedge_state_to": dict(hedge_to),
        "unwind_events": {k: v for k, v in ev_types.items() if "UNWIND" in k},
        "breaker": {"trip_count": brk.get("trip_count"), "trips": brk.get("trips"), "state": brk.get("state"), "pause_count": brk.get("pause_count")},
        "signals_blocked_by_breaker": stop.get("signals_blocked_by_breaker"),
        "quotes_withdrawn": stop.get("quotes_withdrawn"), "stale_quote_rule": stop.get("stale_quote_rule"),
        "quote_end_reasons": ((man.get("quote_record") or {}).get("counts") or {}).get("end_reason"),
        "rejects": (man.get("strategy_counters") or {}).get("rejects"),
        "positions_end": man.get("positions"),
        "pnl": {k: cons.get(k) for k in ("strategy_equity_pnl", "trading_pnl", "fees_at_fill_time", "funding", "inventory_revaluation", "identity_residual", "closing_equity")},
        "pair_economics": {"n": (pes.get("pair_net_bps") or {}).get("n"), "pair_net_bps_mean": (pes.get("pair_net_bps") or {}).get("mean"),
                           "pair_net_bps_median": (pes.get("pair_net_bps") or {}).get("median"), "pair_usdt": pes.get("pair_usdt"),
                           "fully_hedged": sum(1 for r in pair_rows if r.get("fully_hedged")), "not_fully_hedged": sum(1 for r in pair_rows if not r.get("fully_hedged"))},
        "economics_gate": {k: gate.get(k) for k in ("decision", "failures")},
        "funding_report": {k: fund.get(k) for k in ("status", "data_coverage", "settlements_booked", "realized_by_venue")},
        "_rows": (sig, orders, fills),
    }


def main():
    base_dir, arm_dirs = Path(sys.argv[1]), [Path(a) for a in sys.argv[2:]]
    base = summary(base_dir)
    out = {"base": {"dir": str(base_dir), **{k: v for k, v in base.items() if k != "_rows"}}}
    for d in arm_dirs:
        s = summary(d)
        bs, bo, bf = base["_rows"]
        as_, ao, af = s["_rows"]
        out[d.name] = {"dir": str(d), **{k: v for k, v in s.items() if k != "_rows"},
                       "first_diff_vs_base": {"signals": first_diff(bs, as_, SIG_KEYS), "orders": first_diff(bo, ao, ORD_KEYS), "fills": first_diff(bf, af, FILL_KEYS)},
                       "decisions_identical": all(first_diff(x, y, ()) is None for x, y in ((bs, as_), (bo, ao), (bf, af)))}
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
