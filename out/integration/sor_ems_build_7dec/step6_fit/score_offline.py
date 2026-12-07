"""Step 6 (owner 7 Dec): score an arrival-cost table on a replay's own hedge children OFFLINE, with the core metrics.prediction_calibration, without replaying. Valid because the estimate is record
only (6.2b: the in-sample run's decisions equal the run without it), so a child's realised routing drift does not depend on the table. Each child is labelled by its hedge send: after_reject when
a hedge send was rejected between its decision (H2 time) and its arrival (H3 time), from the run's own safety events; first_fill otherwise. The replay's regime cuts are not reproduced here.
The cost chain has one row per maker fill, so a hedge order that covers several maker fills repeats the same hedge measurement (found 7 Dec): each table is scored twice, on the rows as
the replay's calibration counts them, and once per distinct hedge order (the first row of each order_id). A run wrapper: it composes committed functions. Usage: PYTHONPATH=src python score_offline.py <run folder> <out.json> <table.json> [<table.json> ...]  (paths of tables relative to cwd)"""
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

from crypto_stat_arb.ems.layer import load_dynamic_cap_table
from crypto_stat_arb.metrics import prediction_calibration

run, out, tables = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
rej = [json.loads(l)["ts_ns"] / 1e9 for l in open(run / "session_safety_events.jsonl") if '"to_state": "REJECTED"' in l and '"HEDGE_STATE"' in l]
chain = [json.loads(l) for l in open(run / "session_cost_chain.jsonl") if l.strip()]
venue_of = lambda c: set((c.get("benchmarks") or {}).get("cost_calculator", {}).get("allocation") or {})
other = [c for c in chain if venue_of(c) != {"BINANCE"}]                # 3 Dec (three venues): a hedge on another venue has no cell in these tables (fitted on BINANCE only); counted apart, not scored
chain = [c for c in chain if venue_of(c) == {"BINANCE"}]
doc = {"label": "EXPLORATORY, OFFLINE score of each table on the hedge children of one replay (SIMULATED fills); regime cuts of the replay not reproduced", "run": run.name,
       "rows": len(chain), "distinct_hedge_orders": len({c["order_id"] for c in chain}),
       "rows_on_other_venues_not_scored": {"rows": len(other), "venues": sorted({v for c in other for v in venue_of(c)}), "distinct_hedge_orders": len({c["order_id"] for c in other})}, "rejections_in_run": len(rej), "tables": {}, "tables_per_distinct_hedge_order": {}}
for t in tables:
    tab = load_dynamic_cap_table({"path": t, "sha256": hashlib.sha256(Path(t).read_bytes()).hexdigest()}, arrival_only=True)
    smp = []
    for c in chain:
        got = tab.row_for(Decimal(str(round(float(c["qty"]), 9))), "all", "BINANCE")
        smp.append({"venue": "BINANCE", "size_max_base": float(got["size_max_base"]) if "size_max_base" in got else None, "confidence": got["confidence"],
                    "predicted": got["arrival_bps"] if got["confidence"] == "fitted" else None, "realised_bps": c.get("routing_drift_bps"),
                    "regime": {"hedge_send": "after_reject" if any(c["h2_ts"] <= r <= c["h3_ts"] for r in rej) else "first_fill"}})
    doc["tables"][Path(t).name] = prediction_calibration(smp)
    seen, first = set(), []
    for c, x in zip(chain, smp):
        if c["order_id"] not in seen:
            seen.add(c["order_id"])
            first.append(x)
    doc["tables_per_distinct_hedge_order"][Path(t).name] = prediction_calibration(first)
with open(out, "x") as f:
    json.dump(doc, f, indent=1)
for name, cal in [*((f"{k} (rows)", v) for k, v in doc["tables"].items()), *((f"{k} (distinct hedge orders)", v) for k, v in doc["tables_per_distinct_hedge_order"].items())]:
    print(name)
    for c in cal["cells"]:
        print("  ", c["size_max_base"], c["regime"], c["samples"], {k: round(v, 3) for k, v in (c["coverage"] or {}).items()}, None if c["mean_error_bps"] is None else round(c["mean_error_bps"], 2), c["acceptance"])
