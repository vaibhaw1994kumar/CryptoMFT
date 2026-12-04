"""Rethink of design A (4 Dec): what the cyclic GC has to scan in a stress_feed run, and whether it grows with the session (the trading process's own state) or only with the harness's lists.
Samples gc-tracked object counts by type every 10 s on the loop thread. Run from crypto_MFT_arb_platform/ with PYTHONPATH=src: python3.12 <this> <out.json> <stress_feed args...>."""
import gc, json, runpy, sys, threading, time
from collections import Counter

out_path, args = sys.argv[1], sys.argv[2:]
samples = []
stop = threading.Event()

def sampler():
    t0 = time.perf_counter()
    while not stop.wait(10.0):
        objs = gc.get_objects()
        by_type = Counter(type(o).__name__ for o in objs)
        big = sorted(((len(o), type(o).__name__) for o in objs if isinstance(o, (list, dict, set)) and len(o) > 20_000), reverse=True)[:8]
        samples.append({"t_s": round(time.perf_counter() - t0, 1), "tracked": len(objs), "top_types": by_type.most_common(10), "largest_containers": big})
        del objs

threading.Thread(target=sampler, daemon=True).start()
sys.argv = ["stress_feed.py", *args, "--out", out_path]
try:
    runpy.run_path("scripts/stress_feed.py", run_name="__main__")
except SystemExit:
    pass
stop.set()
r = json.load(open(out_path))
r["gc_heap_samples"] = samples
json.dump(r, open(out_path, "w"), indent=1)
