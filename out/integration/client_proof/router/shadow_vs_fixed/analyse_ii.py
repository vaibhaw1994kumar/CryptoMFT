import json, collections, datetime as dt, sys
sys.path.insert(0, "/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/src")
from crypto_stat_arb.ems import venue_selector as vs
W0=int(dt.datetime(2026,12,3,tzinfo=dt.timezone.utc).timestamp()*1e9); W1=int(dt.datetime(2026,12,3,17,57,24,tzinfo=dt.timezone.utc).timestamp()*1e9)
def summary(rows):
    c=collections.Counter(); reasons=collections.Counter(); best=collections.Counter(); margin=[]
    for r in rows:
        d=r["decision"]; c["records"]+=1; c["best_differs_from_fixed"]+=bool(d["best_differs_from_fixed"])
        best[f'{d["best"]["rest"]}->{d["best"]["hedge"]}' if d["best"] else "None"]+=1
        c["fixed_eligible"]+=bool(d["fixed_route"]["eligible"])
        for rt in d["routes"]:
            for x in rt["reasons"]: reasons[x]+=1
        el=[rt["score"]["total_bps"] for rt in d["routes"] if rt["eligible"] and (rt["rest"],rt["hedge"])!=tuple(d["fixed"])]
        if el and d["fixed_route"]["eligible"]: margin.append(round(min(el)-d["fixed_route"]["score"]["total_bps"],4))
    out=dict(c); out["share_best_differs_of_written"]=round(c["best_differs_from_fixed"]/c["records"],4) if c["records"] else None
    out["best_route"]=dict(best); out["ineligible_reasons"]=dict(reasons.most_common())
    if margin: margin.sort(); out["next_cheapest_minus_fixed_bps"]={"min":margin[0],"median":margin[len(margin)//2],"max":margin[-1],"n":len(margin)}
    return out
rows=[json.loads(l) for l in open("cmft_cp5a_shadow_20261203/out_shadow/session_route_decisions.jsonl")]
v=vs.verify_route_chain(rows)
m=json.load(open("cmft_cp5a_shadow_20261203/out_shadow/session_manifest.json"))
lay=m["execution_layer"]["layer"]; 
print(json.dumps({"label":"mechanics only, inputs ASSUMED (OKX fee 2.0/5.0 ASSUMED; 7 of 10 cost terms NOT_EVALUABLE: fees plus hedge-book depth only)",
 "chain_check":v, "layer_routing_report":lay.get("report",{}).get("routing") or {k:v2 for k,v2 in lay.items() if "rout" in k},
 "layer_counts_route":{k:v2 for k,v2 in lay.get("counts",{}).items() if "rout" in k},
 "inside_accepted_window":summary([r for r in rows if W0<=r["ts_ns"]<=W1]),"before_window_warmup":summary([r for r in rows if r["ts_ns"]<W0]),
 "after_window":summary([r for r in rows if r["ts_ns"]>W1]),"whole_run":summary(rows),
 "first_utc":str(dt.datetime.fromtimestamp(rows[0]["ts_ns"]/1e9,dt.timezone.utc)),"last_utc":str(dt.datetime.fromtimestamp(rows[-1]["ts_ns"]/1e9,dt.timezone.utc))},indent=1,default=str))
