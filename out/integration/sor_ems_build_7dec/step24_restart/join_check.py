"""Step 2.4 result reader (no logic of the run): each killed arm's FIRST process ledger against the uninterrupted arm (`never`) up to the kill, and the joined economics.
The second process re-books the first process's orders from the plan store at the restart, one aggregate fill per order (the first booked each increment): the join is checked per order.
Usage: python3 join_check.py ARM [ARM...]  (run from this folder). Prints JSON."""
import json, sys
from collections import Counter
from decimal import Decimal

def rows(p):
    return [json.loads(l) for l in open(p) if l.strip()]

def key(e):                       # an economic event without its run-local id and ordinal
    return json.dumps({k: v for k, v in e.items() if k not in ("event_id", "ordinal")}, sort_keys=True)

def balances(evs):
    b = Counter()
    for e in evs:
        for p in e["postings"]:
            b[(p["venue"], p["asset"])] += Decimal(p["quantity"])
    return {f"{v}:{a}": str(q) for (v, a), q in sorted(b.items())}

never = rows("never/economic_events.jsonl")
out = {}
for arm in sys.argv[1:]:
    r = json.load(open(f"{arm}/session_restart.json"))
    if not r.get("kill_ts_ns"):
        out[arm] = {"killed": False, "note": "the kill point was not reached in the window: the run is the uninterrupted one"}
        continue
    kill = r["kill_ts_ns"]
    first = rows(f"{arm}/restart_process1/economic_events.jsonl")
    second = rows(f"{arm}/economic_events.jsonl")
    ref = [e for e in never if e["ts_ns"] <= kill]
    a, b = Counter(map(key, first)), Counter(map(key, ref))
    def per_order(evs):                       # every fill and fee, summed per order, venue and asset
        t = Counter()
        for e in evs:
            if e["event_type"] in ("TRADE_FILL", "FEE") and e["order_id"]:
                for p in e["postings"]:
                    t[(e["order_id"], p["venue"], p["asset"])] += Decimal(p["quantity"])
        return t
    f_orders, s_orders = per_order(first), per_order(second)
    differs = sorted({o for (o, v, a), q in f_orders.items() if s_orders.get((o, v, a), Decimal(0)) != q})
    first_ids = {o for (o, _v, _a) in f_orders}
    rebooked = [e for e in second if e["order_id"] in first_ids and e["ts_ns"] >= kill]
    out[arm] = {"kill_ts_ns": kill, "first_process_events": len(first), "never_events_up_to_kill": len(ref),
                "first_process_equals_never_up_to_kill": a == b, "only_first": sum((a - b).values()), "only_never": sum((b - a).values()),
                "first_process_event_types": dict(Counter(e["event_type"] for e in first)),
                "first_process_orders": len(first_ids),
                "first_process_orders_whose_fills_and_fees_the_second_books_differently (per order, venue, asset totals)": differs,
                "second_process_events_rebooking_first_process_orders (at the restart, from the plan store; one aggregate per order)": len(rebooked),
                "second_process_balances (the joined ledger: it holds the first process's orders once)": balances(second),
                "never_balances_at_end": balances(never)}
print(json.dumps(out, indent=1))
