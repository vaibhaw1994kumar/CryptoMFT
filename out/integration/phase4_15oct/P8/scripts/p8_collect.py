"""Phase 4 P8 (read-only): collect the plan-vs-equity check of every saved session run under out/integration (frozen snap* copies excluded) with the parts that
can explain a difference (funding, fees, open-mark revaluation, identity residual) and the run's traded notional. Writes p8_rows.json next to this script; prints a summary.
usage: python3.12 -I p8_collect.py"""
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path("/Users/vaibhav/Documents/Newproject/out/integration")
HERE = Path(__file__).resolve().parent
D = lambda x: Decimal(str(x)) if x not in (None, "") else Decimal("0")


def notional(run: Path):
    f = run / "session_fills.jsonl"
    if not f.exists():
        return None, 0
    total, n = Decimal("0"), 0
    for line in f.open():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("fill_notional") is not None:
            total += abs(D(r["fill_notional"])); n += 1
            continue
        q, p = r.get("fill_quantity"), r.get("fill_price")
        if q is None or p is None:
            continue
        total += abs(D(q) * D(p)); n += 1
    return total, n


rows = []
for rec in sorted(ROOT.rglob("economic_reconciliation.json")):
    if any(part.startswith("snap") for part in rec.parts):
        continue
    try:
        d = json.loads(rec.read_text())
    except Exception as exc:  # noqa: BLE001
        rows.append({"run": str(rec.parent.relative_to(ROOT)), "error": repr(exc)}); continue
    chk = next((c for c in d.get("checks", []) if c.get("check") == "plan_net_pnl_matches_equity_pnl"), None)
    if chk is None:
        continue
    det = chk["detail"]
    try:
        plans = D(det.split("plans ")[1].split(" vs")[0])
        equity_ex = D(det.split("liquidations ")[1].split(" (")[0])
        diff = D(det.split("difference ")[1].split(",")[0])
    except Exception:  # noqa: BLE001
        plans = equity_ex = diff = None
    v = d.get("venues", {})
    s = lambda k: str(sum((D(r.get(k)) for r in v.values() if not isinstance(r.get(k), (list, dict))), Decimal("0")))
    notl, nfills = notional(rec.parent)
    rows.append({"run": str(rec.parent.relative_to(ROOT)), "passed": chk["passed"], "plans": str(plans), "equity_ex_carry": str(equity_ex), "difference": str(diff),
                 "funding": s("funding"), "fees_at_fill_time": s("fees_at_fill_time"), "inventory_revaluation": s("inventory_revaluation"),
                 "identity_residual": s("identity_residual"), "out_of_plan_fees": s("out_of_plan_fees"), "status": d.get("status"),
                 "mark_missing": bool(d.get("mark_missing")), "traded_notional": None if notl is None else str(notl), "fills": nfills})

(HERE / "p8_rows.json").write_text(json.dumps(rows, indent=1))
ok = [r for r in rows if "error" not in r and r["difference"] != "None"]
print("runs:", len(rows), "parsed:", len(ok), "failed check:", sum(1 for r in ok if not r["passed"]))
nz = sorted(ok, key=lambda r: abs(Decimal(r["difference"])), reverse=True)
print("non-zero differences:", sum(1 for r in ok if Decimal(r["difference"]) != 0))
for r in nz[:15]:
    print(r["difference"], r["traded_notional"], r["funding"], r["inventory_revaluation"], r["status"], r["mark_missing"], r["run"])
