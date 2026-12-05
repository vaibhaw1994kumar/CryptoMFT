"""Read-only: every hedge IOC that expired unfilled ('IOC found nothing inside its cap') with its cap, size and time, per arm. Part 9 follow-up item 4."""
import datetime, gzip, json, sys
for run in sys.argv[1:]:
    hs = [json.loads(l) for l in gzip.open(f"{run}/session_safety_events.jsonl.gz", "rt") if '"HEDGE_STATE"' in l]
    rej = [e for e in hs if e.get("to_state") == "REJECTED"]
    obs = [json.loads(l) for l in gzip.open(f"{run}/maker_observations.jsonl.gz", "rt")]
    arr = [o for o in obs if o["obs"] == "hedge_arrival"]
    print(f"== {run.split('/')[-1]}: {len(rej)} rejected first/retry hedges")
    for e in rej:
        t = e["ts_ns"] / 1e9
        near = min(arr, key=lambda o: abs((o["ts"] if o["ts"] < 1e12 else o["ts"] / 1e9) - t))
        nt = near["ts"] if near["ts"] < 1e12 else near["ts"] / 1e9
        ta = near.get("touch_at_arrival") or {}
        print(f"  {datetime.datetime.utcfromtimestamp(t).strftime('%H:%M:%S.%f')[:12]} {e.get('reason')[:40]} resid {e.get('residual_qty')} retries {e.get('retries')} | arrival {datetime.datetime.utcfromtimestamp(nt).strftime('%H:%M:%S.%f')[:12]} {near['venue']} {near['side']} qty {near['qty']} CAP {near['limit_price']} view {ta.get('bid')}/{ta.get('ask')}")
