"""v1_18 candidate order (owner 20 Nov): run B (v1_18 against v1_17, an on/off table, not an identity gate), run D (closes by trigger and the edge at each close), item 4 (end state per quote record)
and the A / G3 / G4 / item 7 comparisons, from the run directories. Read-only on the runs; writes v118_summary.json and prints the tables. EXPLORATORY: mechanics only, no P&L."""
import collections
import json
import sys
from pathlib import Path

V = Path(__file__).resolve().parent


def rows(d, name):
    p = d / name
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def counts(d):
    m = json.loads((d / "session_manifest.json").read_text())
    stops = json.loads((d / "session_limits_and_stops.json").read_text())["stop_quoting"]
    s0 = json.loads((d / "session_s0_audit.json").read_text()) if (d / "session_s0_audit.json").exists() else {}
    ev = m["ledger_event_counts"]
    sig = rows(d, "session_signals.jsonl")
    fills = rows(d, "session_fills.jsonl")
    orders = rows(d, "session_orders.jsonl")
    dec = rows(d, "session_decision_events.jsonl")
    role = collections.Counter((f.get("order") or {}).get("order_role") for f in fills)
    lay = m["execution_layer"]["layer"]["counts"]
    cr = stops.get("close_reservation") or {}
    return {
        "signals": len(sig),
        "opening_signals": sum(1 for s in sig if not s.get("close_trigger")),
        "closes_by_trigger": dict(collections.Counter(s["close_trigger"] for s in sig if s.get("close_trigger"))),
        "quotes_placed (post-only orders)": sum(1 for o in orders if o.get("post_only")),
        "quote_end_states": dict(collections.Counter(o["state"] + (":expired" if o.get("lifetime_expired") else "") for o in orders if o.get("post_only"))),
        "withdrawals_by_reason": dict(collections.Counter(e.get("reason") for e in dec if e["event_type"] == "QUOTE_WITHDRAWN")),
        "amends": {k: s0.get(k) for k in ("amend_requests", "amends_confirmed", "amends_rejected", "amend_timeouts")},
        "fills": {"maker": role.get("PRIMARY", 0), "hedge": role.get("HEDGE", 0), "unwind": role.get("UNWIND", 0), "other": sum(v for k, v in role.items() if k not in ("PRIMARY", "HEDGE", "UNWIND"))},
        "hedges_submitted": ev.get("HEDGE_SUBMIT", 0),
        "unwinds": {k: ev.get(k, 0) for k in ("HEDGE_UNWIND_SENT", "UNWIND_SUBMIT")},
        "close_reservations": {"made": cr.get("reserved", 0), "released": cr.get("released", 0), "open_at_end": len(cr.get("open_reservations") or {}), "capped": cr.get("capped", 0),
                               "nothing_closable": cr.get("nothing_closable", 0)},
        "CLOSE_PAIR_BEYOND_FLAT": ev.get("CLOSE_PAIR_BEYOND_FLAT", 0) + int(cr.get("beyond_flat", 0) or 0),
        "CLOSE_UNFILLED": ev.get("CLOSE_UNFILLED", 0),
        "dust_events": {k: v for k, v in ev.items() if "DUST" in k},
        "blocks_by_reason": {"strategy_rejects": m["strategy_counters"].get("rejects", {}), "risk_gate_refusals": stops.get("risk_gate_refusals_by_reason"),
                             "quotes_skipped_rate_limit": stops.get("quotes_skipped_rate_limit"), "signals_blocked_by_margin_price": stops.get("signals_blocked_by_margin_price"),
                             "signals_blocked_by_breaker": stops.get("signals_blocked_by_breaker"), "kill_switch": stops.get("kill_switch"), "time_integrity_blocks": ev.get("TIME_INTEGRITY_BLOCK", 0)},
        "end_position_per_venue": m["positions"],
        "unhedged_residual_at_end": m["residual_at_end"],
        "layer_reservations": {"made": lay.get("reservations_made"), "released": ev.get("PACKAGE_RISK_RELEASED", 0), "open_at_end (leaked)": lay.get("reservations_open_at_end")},
    }


def closes_with_edge(d):
    return [{"ts": s["ts"], "trigger": s["close_trigger"], "net_edge_bps": s.get("net_edge_bps"), "qty": s.get("qty"), "buy_venue": s.get("buy_venue"), "sell_venue": s.get("sell_venue")}
            for s in rows(d, "session_signals.jsonl") if s.get("close_trigger")]


def record_end_state(d):
    """Item 4: does each named every-quote record carry the quote's end state? Checked on the fields present in the run's files."""
    out = {}
    for name in ("session_signals.jsonl", "session_decision_events.jsonl", "maker_observations.jsonl", "session_orders.jsonl"):
        r = rows(d, name)
        keys = set().union(*(x.keys() for x in r)) if r else set()
        out[name] = {"rows": len(r), "has_state": "state" in keys, "has_terminal_ts": "terminal_ts_ns" in keys, "has_cancel_reason": "cancel_reason" in keys,
                     "has_order_id": "order_id" in keys, "obs_kinds": dict(collections.Counter(x.get("obs") for x in r)) if name == "maker_observations.jsonl" else None}
    return out


def main():
    res = {}
    for name in ("a1_v118", "a2_v118", "b_v117", "g4_v118_closeoff", "d_case_exit_triggers", "case7_flags_true"):
        d = V / name
        if (d / "session_manifest.json").exists():
            res[name] = counts(d)
    if (V / "d_case_exit_triggers" / "session_signals.jsonl").exists():
        res["D_closes_with_edge"] = closes_with_edge(V / "d_case_exit_triggers")
    if (V / "a1_v118" / "session_signals.jsonl").exists():
        res["A_closes_with_edge"] = closes_with_edge(V / "a1_v118")
        res["item4_record_end_state"] = record_end_state(V / "a1_v118")
    for c in sorted(V.glob("compare_*.json")):
        r = json.loads(c.read_text())
        res[c.stem] = {"equal": r.get("equal"), "files": len(r.get("files", [])), "different": r.get("different")}
    (V / "v118_summary.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res, indent=1, default=str)[: int(sys.argv[1]) if len(sys.argv) > 1 else 20000])


if __name__ == "__main__":
    main()
