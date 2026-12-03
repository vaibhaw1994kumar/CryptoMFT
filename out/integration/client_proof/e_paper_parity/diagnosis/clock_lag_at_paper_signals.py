"""Parity diagnosis, the clock question (4 Dec): at every paper opportunity, how far the paper session's clock (wall time, MonotonicSessionClock) ran past the receive time of the two
book events the opportunity was computed from. The replay's clock is the receive time itself (lag 0 by construction). Read-only; aggregates and times only.
Usage: clock_lag_at_paper_signals.py PAPER_DIR STEP2_JSON OUT_JSON"""
import json
import sys
from pathlib import Path
from statistics import median

paper, s2, out = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
opps = [json.loads(x)["opportunity"] for x in open(paper / "ledger.jsonl") if '"OPPORTUNITY"' in x]
opps = [o for o in opps if isinstance(o, dict) and o.get("source_event_ids")]
need = {e for o in opps for e in o["source_event_ids"]}
recv, exch = {}, {}
for x in open(paper / "canonical_events.jsonl"):
    r = json.loads(x)
    if r.get("event_id") in need:
        recv[r["event_id"]], exch[r["event_id"]] = int(r["receive_ts_ns"]), int(r.get("exchange_ts_ns") or 0)
t0 = 1796320415.9185586
matched_at = {round(r["t_from_first_paper_signal_s"], 1): r["matched"] for r in s2["paper_rows"]}
rows = []
for o in opps:
    src = [recv[e] for e in o["source_event_ids"] if e in recv]
    t = int(o["observed_ts_ns"])
    rows.append({"t_from_first_paper_signal_s": round(t / 1e9 - t0, 1), "matched": matched_at.get(round(t / 1e9 - t0, 1)),
                 "lag_ms_vs_newest_source": None if not src else round((t - max(src)) / 1e6, 3), "lag_ms_vs_oldest_source": None if not src else round((t - min(src)) / 1e6, 3),
                 "sources_found": len(src)})


def summ(xs):
    v = [x["lag_ms_vs_newest_source"] for x in xs if x["lag_ms_vs_newest_source"] is not None]
    return {"n": len(xs), "lag_ms_median": median(v) if v else None, "lag_ms_max": max(v) if v else None, "over_100ms": sum(1 for a in v if a > 100), "over_10ms": sum(1 for a in v if a > 10)}


res = {"label": "paper clock lag at each opportunity: observed_ts_ns (paper's wall-clock now) minus the receive time of its source book events; the replay's lag is 0 by construction",
       "all": summ(rows), "matched": summ([r for r in rows if r["matched"] is True]), "paper_only": summ([r for r in rows if r["matched"] is False]),
       "unclassified": sum(1 for r in rows if r["matched"] is None), "rows": rows}
out.write_text(json.dumps(res, indent=1))
print(json.dumps({k: res[k] for k in ("all", "matched", "paper_only", "unclassified")}, indent=1))
