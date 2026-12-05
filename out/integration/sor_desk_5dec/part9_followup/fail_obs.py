"""Read-only: the replay's own observations within -5 s .. +5 s of each failure time: maker placements and fills with both books' touch, and every hedge arrival with its cap (limit) and the hedge book's touch AT ARRIVAL. Part 9 follow-up item 4."""
import datetime, gzip, json, sys
run, times = sys.argv[1], sys.argv[2:]
day = datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc)
fmt = lambda s: datetime.datetime.utcfromtimestamp(s).strftime("%H:%M:%S.%f")[:12]
obs = [json.loads(l) for l in gzip.open(f"{run}/maker_observations.jsonl.gz", "rt")]
top = lambda b: f"{b.get('bid')} x {round(b.get('bid_size') or 0, 2)} / {b.get('ask')} x {round(b.get('ask_size') or 0, 2)}"
for T in times:
    t = (day + datetime.timedelta(hours=int(T[:2]), minutes=int(T[3:5]), seconds=int(T[6:]))).timestamp()
    print(f"== {T} ({run.split('/')[-1]})")
    for o in obs:
        s = o["ts"] if o["ts"] < 1e12 else o["ts"] / 1e9
        if abs(s - t) > 5: continue
        if o["obs"] == "hedge_arrival":
            ta = o.get("touch_at_arrival") or {}
            inside = None
            if ta:
                best = ta.get("bid") if o["side"] == "sell" else ta.get("ask")
                inside = (best >= o["limit_price"]) if o["side"] == "sell" else (best <= o["limit_price"])
            print(f"  {fmt(s)} hedge_arrival  {o['venue']} {o['side']} qty {o['qty']} CAP {o['limit_price']}  hedge book at arrival {top(ta)}  touch inside cap: {inside}")
        else:
            tb = o.get("touch") or {}
            print(f"  {fmt(s)} {o['obs']:13} {o['venue']} {o['side']} {o.get('qty', o.get('size'))} @ {o['price']}  " + " | ".join(f"{v} {top(b)}" for v, b in sorted(tb.items())))
