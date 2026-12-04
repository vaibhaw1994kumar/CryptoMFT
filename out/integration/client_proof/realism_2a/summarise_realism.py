"""Sprint 2a run wrapper (no reusable logic): the four realism runs side by side, aggregates only, plus compare_sessions of each run against base.
Usage (from the frozen code's crypto_MFT_arb_platform, PYTHONPATH=src): summarise_realism.py RUNROOT OUT_JSON"""
import json
import sys
from collections import Counter
from pathlib import Path

from new_backtest.session_replay import compare_sessions

ROOT, OUT = Path(sys.argv[1]), Path(sys.argv[2])
RUNS = ("base", "cancel_only", "equal_only", "both")


def rows(path):
    if not path.exists():
        return []
    with open(path) as fh:
        return [json.loads(x) for x in fh if x.strip()]


report = {"label": "EXPLORATORY sprint 2a: v1_19, 1 SOL, rec3v 2 Dec 19:32 - 3 Dec 17:57 UTC on BINANCE+BYBIT, v1_19 fee presets, funding not included", "runs": {}, "vs_base": {}}
for n in RUNS:
    d = ROOT / n
    m = json.loads((d / "session_manifest.json").read_text())
    orders = rows(d / "session_orders.jsonl")
    fills = rows(d / "session_fills.jsonl")
    statuses = Counter(str(o.get("status") or o.get("state") or o.get("event") or "?") for o in orders)
    report["runs"][n] = {
        "switches": {k: v for k, v in (m.get("manifest", {}).get("config_notes") or {}).items() if k.startswith("session_")},
        "case_label": m.get("run", {}).get("case_label"),
        "events": m.get("events"), "signals": len(rows(d / "session_signals.jsonl")), "order_rows": len(orders), "order_row_status": dict(statuses),
        "fills": len(fills), "fills_by_source": m.get("fills_by_source"), "positions": m.get("positions"), "residual_at_end": m.get("residual_at_end"),
        "equity_at_book_mids": m.get("equity_at_book_mids"), "cash_by_venue": m.get("cash_by_venue"), "strategy_counters": m.get("strategy_counters"),
        "pair_ledger": m.get("pair_ledger"), "wall_s": m.get("run", {}).get("wall_s"),
    }
    if n != "base":
        c = compare_sessions(ROOT / "base", d)
        report["vs_base"][n] = {"equal": c.get("equal"), "different": c.get("different"),
                                "first_differences": {f: c["files"][f] for f in (c.get("different") or [])[:8]}}
OUT.write_text(json.dumps(report, indent=1, default=str))
for n, r in report["runs"].items():
    print(n, "signals", r["signals"], "order rows", r["order_rows"], "fills", r["fills"], "equity", json.dumps(r["equity_at_book_mids"], default=str)[:200])
for n, r in report["vs_base"].items():
    print(n, "vs base equal", r["equal"], "different", r["different"])
