"""Parity diagnosis step 2 (4 Dec): for every paper signal, the time from the signal to its quote's withdrawal (or its order's end), paper-only vs matched signals.
Matched = one-to-one with a replay signal within 1 s (greedy, nearest first). Read-only; aggregates and times only (no ids printed). Usage: step2_signal_lifetime.py RUN_DIR OUT_JSON"""
import json
import sys
from pathlib import Path
from statistics import median

run, out = Path(sys.argv[1]), Path(sys.argv[2])


def load(p):
    return [json.loads(x) for x in open(p) if x.strip()]


def per_signal(d):
    sig = load(d / "session_signals.jsonl")
    orders = {o["intent_id"]: o for o in load(d / "session_orders.jsonl") if str(o.get("intent_id", "")).endswith("-P1")}
    wd = {}
    for e in load(d / "session_decision_events.jsonl"):
        if e.get("event_type") == "QUOTE_WITHDRAWN":
            wd.setdefault(e["order_id"], e)
    rows = []
    for i, s in enumerate(sig, 1):
        o = orders.get(f"sig{i}-P1")
        t = float(s["ts"])
        w = wd.get(o["order_id"]) if o else None
        end_ns = (w or {}).get("ts_ns") or (o or {}).get("terminal_ts_ns")
        rows.append({"t": t, "edge_bps": s.get("net_edge_bps"), "order_state": (o or {}).get("state"), "filled": (o or {}).get("filled_quantity"),
                     "withdraw_reason": (w or {}).get("reason"), "lifetime_s": None if end_ns is None else round(int(end_ns) / 1e9 - t, 4)})
    return rows


p, r = per_signal(run / "live" / "a2" / "paper"), per_signal(run / "replay")
t0 = p[0]["t"]
pairs = sorted(((abs(a["t"] - b["t"]), i, j) for i, a in enumerate(p) for j, b in enumerate(r) if abs(a["t"] - b["t"]) <= 1.0))
used_p, used_r = set(), set()
for _, i, j in pairs:
    if i not in used_p and j not in used_r:
        used_p.add(i); used_r.add(j)
for i, a in enumerate(p):
    a["matched"] = i in used_p
    a["t_from_first_paper_signal_s"] = round(a["t"] - t0, 1)


def summ(rows):
    lt = [x["lifetime_s"] for x in rows if x["lifetime_s"] is not None]
    reasons = {}
    for x in rows:
        reasons[str(x["withdraw_reason"] or x["order_state"])] = reasons.get(str(x["withdraw_reason"] or x["order_state"]), 0) + 1
    return {"n": len(rows), "lifetime_s_median": median(lt) if lt else None, "lifetime_s_min": min(lt) if lt else None, "lifetime_s_max": max(lt) if lt else None,
            "under_0_1_s": sum(1 for x in lt if x < 0.1), "under_1_s": sum(1 for x in lt if x < 1.0), "edge_bps_median": median([x["edge_bps"] for x in rows]),
            "ends": reasons, "filled": sum(1 for x in rows if float(x["filled"] or 0) > 0)}


res = {"label": "parity diagnosis step 2: paper signal lifetimes, matched (one-to-one within 1 s of a replay signal) vs paper-only",
       "matched": summ([x for x in p if x["matched"]]), "paper_only": summ([x for x in p if not x["matched"]]),
       "replay_unmatched": len(r) - len(used_r), "replay_all": summ(r),
       "paper_rows": [{k: x[k] for k in ("t_from_first_paper_signal_s", "matched", "lifetime_s", "withdraw_reason", "order_state", "edge_bps")} for x in p]}
out.write_text(json.dumps(res, indent=1, default=str))
print(json.dumps({k: res[k] for k in ("matched", "paper_only", "replay_unmatched", "replay_all")}, indent=1, default=str))
