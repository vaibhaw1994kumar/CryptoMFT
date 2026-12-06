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
    # owner 6 Dec R (router per slice): the PARENT_ROUTE_DECISION rows and the per-child PARENT_SLICE rows
    rd = [(x.get("payload") or x) for x in par if x["event_type"] == "PARENT_ROUTE_DECISION"]
    if rd:
        dec = [r["decision"] for r in rd]
        print(" route decisions", len(rd), "action/reason", dict(Counter(f'{d["action"]}:{d["reason"]}' for d in dec)), "urgency", dict(Counter(r["urgency"] for r in rd)))
        kids = Counter(); kq = Counter()
        for d in dec:
            for c in d["children"]:
                kids[(c["rest"], c["hedge"], c["tactic"])] += 1; kq[(c["rest"], c["hedge"], c["tactic"])] += c["qty"]
        print(" route children (rest, hedge, tactic): n / qty", {"%s>%s %s" % k: (kids[k], round(kq[k], 3)) for k in kids})
        inel = Counter(); room0 = Counter()
        for d in dec:
            for c in d["choices"]:
                if not c["eligible"]:
                    for why in c["reasons"]: inel[f'{c["rest"]}>{c["hedge"]} {why}'] += 1
                if not c["has_room"]: room0[f'{c["rest"]}>{c["hedge"]}'] += 1
        print(" ineligible route reasons", dict(inel.most_common(12)))
        print(" route without room (count of decisions)", dict(room0))
        print(" first decision", json.dumps(clean({k: v for k, v in rd[0].items() if k != "route_inputs"}), default=str)[:1500])
        rs = [(x.get("payload") or x) for x in sl if (x.get("payload") or x).get("router")]
        print(" per_slice PARENT_SLICE sent by (venue, tactic)", dict(Counter(f'{r.get("maker_venue")} {r.get("tactic")} sent={r.get("sent")}' for r in rs)))
        print(" per_slice refused_by", dict(Counter(str(r.get("refused_by")) for r in rs if r.get("refused_by")).most_common(10)))
