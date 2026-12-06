"""Owner 6 Dec (cancel sweep): cancels routed for never-sent orders, OFF vs ON, one full day. A SHORT-LIVED RUN WRAPPER (no logic for src/), OBSERVE ONLY:
it wraps OMS._cancel_orders (to know which sweep is running and how many never-sent children - CREATED children of CLOSED plans - are present on the swept venue) and
OMS._record_order_action (a CANCEL DISPATCHED inside a sweep: counted, and counted again as never-sent when the order is CREATED in a CLOSED plan). Both wrappers call the
original with the same arguments and return its result. Then it runs the session replay exactly as out/integration/day1/run_day.py does (same labels), on RECORDING.
usage: python -B count_sweep.py OUT_JSON SRC RECORDING -- <session arguments: profile out_dir ...>"""
import collections, json, sys, time
out_json, src, recording = sys.argv[1:4]
args = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, src)
from crypto_stat_arb import oms as O                                   # noqa: E402
from crypto_stat_arb.models import OrderState, PlanState               # noqa: E402
from new_backtest.batch_backtest import main                           # noqa: E402

LABELS = ["EXPLORATORY", "recorder quality REJECTED; host clock UNKNOWN", "funding not included (no derivatives files locally); mark = mid", "S1 table out-of-period (SOL, fitted March 2024)",
          "no own orders on the venues: simulated fills show mechanics only"]
per_event = collections.defaultdict(collections.Counter)
never_ids, cur, t0 = set(), {"event": None, "live_only": None}, time.time()
orig_cancel, orig_rec = O.OMS._cancel_orders, O.OMS._record_order_action


def never_sent(plan, order):
    return order.state == OrderState.CREATED and plan.state == PlanState.CLOSED


def _cancel_orders(self, reason, now_ns, *, venue, preserve_risk_reducing, ledger_event, keep=None):
    c = per_event[ledger_event]
    c["sweeps"] += 1
    c["never_sent_present"] += sum(1 for p in self.plans.values() for o in p.children if never_sent(p, o) and (venue is None or o.venue == venue))
    cur["live_only"] = bool(getattr(self, "cancel_live_only", False))
    prev, cur["event"] = cur["event"], ledger_event
    try:
        return orig_cancel(self, reason, now_ns, venue=venue, preserve_risk_reducing=preserve_risk_reducing, ledger_event=ledger_event, keep=keep)
    finally:
        cur["event"] = prev


def _record_order_action(self, plan, order, request, action, status, *a, **k):
    if cur["event"] is not None and action == "CANCEL" and status == "DISPATCHED":
        per_event[cur["event"]]["cancels_routed"] += 1
        if never_sent(plan, order):
            per_event[cur["event"]]["cancels_routed_never_sent"] += 1
            never_ids.add(order.order_id)
    return orig_rec(self, plan, order, request, action, status, *a, **k)


O.OMS._cancel_orders, O.OMS._record_order_action = _cancel_orders, _record_order_action
rc = None
try:
    rc = main(["session", *args, "--recording", recording, "--date", "2026-10-29", "--dataset", "mar2024", *[x for lab in LABELS for x in ("--label", lab)]])
finally:
    tot = collections.Counter()
    for c in per_event.values():
        tot.update(c)
    json.dump({"rc": rc, "wall_s": round(time.time() - t0, 1), "cancel_live_only": cur["live_only"], "args": args,
               "totals": dict(tot), "distinct_never_sent_orders_cancelled": len(never_ids),
               "per_sweep_event": {k: dict(v) for k, v in sorted(per_event.items())}}, open(out_json, "w"), indent=1)
raise SystemExit(rc)
