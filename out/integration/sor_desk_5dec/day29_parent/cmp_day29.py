"""Item 8b, 29 Oct USD 500k parent, off vs impact: aggregates only (short-lived reader, no ids). EXPLORATORY."""
import json, sys
from collections import defaultdict
from pathlib import Path
out = {}
for arm in sys.argv[1:]:
    d = Path(arm); m = json.loads((d / "session_manifest.json").read_text())
    pe = json.loads((d / "session_pair_economics.json").read_text())["summary"]
    q = defaultdict(float); n = defaultdict(float); fee = defaultdict(float); cnt = defaultdict(int)
    for l in open(d / "session_fills.jsonl"):
        r = json.loads(l); k = f'{r["venue"]}:{r["side"]}'
        q[k] += float(r["fill_quantity"]); n[k] += float(r["fill_notional"]); fee[k] += float(r["fee_delta"] or 0); cnt[k] += 1
    lec = m["ledger_event_counts"]
    out[d.name] = {
        "fills": dict(cnt), "qty": {k: round(v, 3) for k, v in q.items()}, "notional_usdt": {k: round(v, 2) for k, v in n.items()},
        "vwap": {k: round(n[k] / q[k], 4) for k in q if q[k]}, "fees_usdt_from_fee_delta": {k: round(v, 4) for k, v in fee.items()},
        "parent_events": {k: v for k, v in lec.items() if k.startswith("PARENT_")},
        "equity_at_book_mids": round(float(m["equity_at_book_mids"]), 4), "residual_base": m["residual_at_end"]["total_residual_base"],
        "pair_gross_bps_mean": round(pe["pair_gross_bps"]["mean"], 4), "pair_net_bps_mean": round(pe["pair_net_bps"]["mean"], 4),
        "pair_net_usdt": round(pe["pair_usdt"]["net_usdt_total"], 4), "positions": m["positions"],
    }
print(json.dumps(out, indent=1, default=str))
