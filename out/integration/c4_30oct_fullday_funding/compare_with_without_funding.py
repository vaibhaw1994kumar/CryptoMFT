"""One-off results wrapper (29 Nov): the C4 full-day runs WITH the settled funding files against the same runs WITHOUT them (c4_30oct_fullday). Reads saved outputs only.
Per run: every output file equal or not (first differing line for JSONL), the economics gate, funding per settlement and venue from economic_events, equity P&L with and without."""
import hashlib, json, sys
from decimal import Decimal
from pathlib import Path

NEW, OLD = Path(sys.argv[1]), Path(sys.argv[2])
H = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()


def first_diff(a: Path, b: Path):
    with a.open() as fa, b.open() as fb:
        n = 0
        for la, lb in zip(fa, fb):
            n += 1
            if la != lb:
                return n
    return None


def exec_reconciliation_with_funding(run_dir: Path) -> dict:
    """The saved end-of-run exec_reconciliation (written by the VM code, which passed funding_by_venue={}) redone with the ledger's booked funding, as ems/reconcile.reconcile_session now does
    (owner 29 Nov). Exact from saved outputs: the doc keeps each venue's journal and ledger cash; reconcile()'s tolerances are 1e-9 x max(1, notional), per venue from session_fills, in total from
    the doc's notional; funding received per venue = funding_report realized_by_venue (the ledger's FUNDING sum)."""
    def find(o):
        if isinstance(o, dict):
            if "exec_reconciliation" in o:
                return o["exec_reconciliation"]
            for v in o.values():
                r = find(v)
                if r is not None:
                    return r
    doc = find(json.loads((run_dir / "session_manifest.json").read_text()))
    received = {v: float(x) for v, x in (json.loads((run_dir / "funding_report.json").read_text()).get("realized_by_venue") or {}).items()}
    fills = [json.loads(l) for l in (run_dir / "session_fills.jsonl").open()]
    out = {"saved": {k: doc.get(k) for k in ("ok", "problems", "funding_not_modelled")}, "funding_received_by_venue": received, "per_venue": {}}
    problems = []
    for v, row in doc["per_venue"].items():
        nv = sum(float(f["fill_quantity"]) * float(f["fill_price"]) for f in fills if f["venue"] == v)
        journal = row["cash_journal"] + received.get(v, 0.0)          # minus funding PAID = plus funding received
        ok = abs(journal - row["cash_ledger"]) <= 1e-9 * max(1.0, nv)
        out["per_venue"][v] = {"saved_difference_ledger_minus_journal": row["cash_ledger"] - row["cash_journal"], "booked_funding": received.get(v, 0.0),
                               "journal_with_funding": journal, "ledger": row["cash_ledger"], "cash_ok": ok}
        problems += [] if ok else [f"cash {v}"]
    total = doc["cash_pnl_journal"] + sum(received.values())
    ok_total = abs(total - doc["cash_pnl_engine"]) <= 1e-9 * max(1.0, doc["notional"])
    problems += [] if ok_total else ["cash_pnl"]
    other = sorted(k for k, v in (doc.get("problems") or {}).items() if v and k not in ("cash", "cash_pnl"))
    out.update(cash_pnl_ok=ok_total, other_saved_problems=other, recomputed_ok=not problems and not other, recomputed_problems=problems)
    return out


out = {}
for run in ("off", "on"):
    new, old = NEW / run, OLD / run
    files = {}
    for p in sorted(set(x.name for x in new.iterdir()) | set(x.name for x in old.iterdir())):
        a, b = new / p, old / p
        if not (a.exists() and b.exists()):
            files[p] = "only in " + ("new" if a.exists() else "old")
            continue
        if H(a) == H(b):
            files[p] = "equal"
        elif p.endswith(".jsonl"):
            files[p] = f"DIFFERENT: lines new {sum(1 for _ in a.open())} old {sum(1 for _ in b.open())}, first differing line {first_diff(a, b)}"
        else:
            files[p] = "DIFFERENT"
    gate = json.loads((new / "economics_gate.json").read_text())
    rep = json.loads((new / "funding_report.json").read_text())
    rows = [json.loads(l) for l in (new / "economic_events.jsonl").open() if '"FUNDING"' in l]
    rec_new = json.loads((new / "economic_reconciliation.json").read_text())["consolidated"]
    rec_old = json.loads((old / "economic_reconciliation.json").read_text())["consolidated"]
    out[run] = {"exec_reconciliation_with_funding": exec_reconciliation_with_funding(new),
                "reconciliation_disagreement_events": json.loads((new / "session_limits_and_stops.json").read_text()).get("ledger_event_type_counts", {}).get("RECONCILIATION_DISAGREEMENT", 0),
                "files": files, "gate": {k: gate.get(k) for k in ("decision", "failures", "funding", "funding_data_coverage", "reconciliation")},
                "funding_report": {k: rep.get(k) for k in ("status", "economic_status", "data_coverage", "data_gaps", "settlements_booked", "settlement_times_processed", "realized_by_venue",
                                                           "rate_sources", "mark_sources", "rejected_records", "records_off_schedule")},
                "records_snapped_to_schedule": (rep.get("rules") or {}).get("records_snapped_to_schedule"),
                "funding_events": rows,
                "consolidated_new": {k: rec_new[k] for k in ("strategy_equity_pnl", "trading_pnl", "fees_at_fill_time", "funding", "inventory_revaluation", "identity_residual")},
                "consolidated_old": {k: rec_old[k] for k in ("strategy_equity_pnl", "trading_pnl", "fees_at_fill_time", "funding", "inventory_revaluation", "identity_residual")}}
print(json.dumps(out, indent=1, default=str))
