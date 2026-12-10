"""Results reader for the Tokyo re-measure (no replay logic): per arm pair (before, after) the activity, the money, the processing draws and the differing files. EXPLORATORY.
Usage: python3.12 compare_tokyo.py SRC   (SRC = a crypto_MFT_arb_platform/src for compare_sessions); reads tokyo/<arm>, writes tokyo/compare.json."""
import json, sys
from decimal import Decimal
from pathlib import Path
here = Path(__file__).resolve().parent / "tokyo"
sys.path.insert(0, sys.argv[1])
from new_backtest.session_replay import compare_sessions


def arm(d: Path) -> dict:
    m = json.loads((d / "session_manifest.json").read_text())
    lat = json.loads((d / "latency_report.json").read_text())
    econ = json.loads((d / "economic_reconciliation.json").read_text())
    gate = json.loads((d / "economics_gate.json").read_text())
    lines = lambda f: sum(1 for _ in open(d / f)) if (d / f).exists() else 0
    sc, lc = m.get("strategy_counters") or {}, m.get("ledger_event_counts") or {}
    return {"minutes": (m.get("run") or {}).get("minutes_limit"), "wall_s": (m.get("run") or {}).get("wall_s"), "events": m.get("events"),
            "evaluations": sc.get("evaluations"), "signals": sc.get("signals"), "orders": lines("session_orders.jsonl"), "fills": lines("session_fills.jsonl"),
            "equity_at_book_mids": m.get("equity_at_book_mids"), "cash_sum": str(sum(Decimal(v) for v in (m.get("cash_by_venue") or {}).values())),
            "residual_at_end": (m.get("residual_at_end") or {}).get("flag"), "kill_switch_rows": {k: v for k, v in lc.items() if "KILL" in k},
            "processing_ms": (lat.get("model") or {}).get("processing_ms"), "processing_draws": (lat.get("model") or {}).get("processing_draws"),
            "economics": econ.get("status"), "gate_failures": gate.get("failures", gate.get("gate_failures"))}


out = {}
for day in ("d29", "d30", "w645/d29"):
    a, b = here / f"{day}_after", here / f"{day}_before"
    if not ((a / "session_manifest.json").exists() and (b / "session_manifest.json").exists()):
        out[day] = "not finished"
        continue
    cmp = compare_sessions(str(b), str(a))
    out[day] = {"before": arm(b), "after": arm(a), "equal": cmp.get("equal"), "files_compared": cmp.get("files_compared"), "different": cmp.get("different")}
(here / "compare.json").write_text(json.dumps(out, indent=1, default=str))
print(json.dumps(out, indent=1, default=str)[:5000])
