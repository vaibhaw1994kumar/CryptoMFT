"""SOR part 9 parent cut: aggregates of PARENT_* rows (VM, short-lived reader; ids dropped)."""
import gzip, json, sys
from collections import Counter
from pathlib import Path
DROP = ("ledger_event_id", "order_id", "intent_id", "parent_id", "opportunity_id", "client_order_id", "plan_id", "signal_id")
def rows(p):
    p = Path(p)
    if not p.exists(): p = Path(str(p) + ".gz")
    if not p.exists(): return []
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f: return [json.loads(l) for l in f if l.strip()]
def clean(r):
    if isinstance(r, dict): return {k: clean(v) for k, v in r.items() if k not in DROP}
    if isinstance(r, list): return [clean(x) for x in r]
    return r
for d in sys.argv[1:]:
    ev = rows(Path(d) / "routing_events.jsonl")
    par = [r for r in ev if str(r.get("event_type", "")).startswith("PARENT_")]
    print("=====", d, "PARENT counts", dict(Counter(r["event_type"] for r in par)))
    for t in ("PARENT_OPENED", "PARENT_SCHEDULE", "PARENT_REFUSED", "PARENT_DECLINED", "PARENT_REDUCED", "PARENT_EXPIRY_PENDING", "PARENT_EXPIRED", "PARENT_ENDED", "PARENT_RESIDUAL_BREACH"):
        for r in [x for x in par if x["event_type"] == t][:2]:
            print(t, json.dumps(clean(r), default=str)[:1500])
    sl = [x for x in par if x["event_type"] == "PARENT_SLICE"]
    if sl:
        print("PARENT_SLICE first", json.dumps(clean(sl[0]), default=str)[:1200])
        keys = [k for k in ("tactic", "binding_cap", "urgency", "slice") if k in str(sl[0])]
        for k in ("tactic", "binding_cap", "urgency"):
            print(" slice", k, dict(Counter(str((x.get("payload") or x).get(k)) for x in sl)))
    inc = [x for x in par if x["event_type"] in ("PARENT_INCREMENT", "PARENT_INCREMENT_REFUSED")]
    if inc:
        print(" increment reasons", dict(Counter(str((x.get("payload") or x).get("reason")) for x in inc)))
    other = Counter(r["event_type"] for r in ev if not str(r.get("event_type", "")).startswith("PARENT_"))
    print(" other kept events", dict(other))
