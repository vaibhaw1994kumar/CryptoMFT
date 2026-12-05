"""Part 3 live-path gap (owner 5 Dec, "close it"): the hot-path cost of the depth-quality tracker. A SHORT-LIVED RUN WRAPPER (no logic for src/): it wraps timers around VenueState.on_book (the
per-book-event update), its depth-quality part (_dq_book) and that part's pieces (the gap scan, the median and baseline updates), the readers (gap_depth, depth_quality) and the strategy's hole rule
(_hole_size), then runs the 29 Oct recording through out/integration/day1/run_day.py unchanged. The tracker code is the same object on the replay, paper and live (build_live_views now gives it the
tick, as the replay always did), so the per-call costs here are the paper/live costs on this host. Timer overhead is measured and reported, not subtracted. Timers NEST (on_book includes _dq_book,
which includes _dq_scan): never sum their totals. Percentiles are quarter-octave bucket upper bounds (about 19% coarse).
usage: python3.12 -I measure_hotpath.py OUT_JSON SRC -- <run_day.py arguments without --src>"""
import json, math, runpy, sys, time
out_json, src = sys.argv[1], sys.argv[2]
args = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, src)
from crypto_stat_arb.simulation import venue_state as vs            # noqa: E402
from crypto_stat_arb.strategies import arb_strategy as arb         # noqa: E402

pc = time.perf_counter_ns
stats = {}
def wrap(cls, name, key=None):
    key = key or f"{cls.__name__}.{name}"
    fn = getattr(cls, name)
    st = stats.setdefault(key, {"calls": 0, "ns": 0, "max_ns": 0, "over_10us": 0, "over_100us": 0, "over_1ms": 0, "q4log2_ns": {}})
    hist = st["q4log2_ns"]
    def timed(*a, **k):
        t = pc()
        try:
            return fn(*a, **k)
        finally:
            d = pc() - t
            st["calls"] += 1; st["ns"] += d
            if d > st["max_ns"]: st["max_ns"] = d
            if d > 10_000: st["over_10us"] += 1
            if d > 100_000: st["over_100us"] += 1
            if d > 1_000_000: st["over_1ms"] += 1
            b = int(4 * math.log2(d)) if d > 0 else 0        # quarter-octave buckets (about 19% wide)
            hist[b] = hist.get(b, 0) + 1
    setattr(cls, name, timed)
for n in ("on_book", "_dq_book", "_dq_scan", "_dq_update_medians", "_dq_baselines", "gap_depth", "depth_quality"):
    if hasattr(vs.VenueState, n):
        wrap(vs.VenueState, n)
wrap(arb.CrossVenueArbStrategy, "_hole_size")
# the timer's own cost (one wrapped no-op call), for the reader
class _N:
    def f(self): return None
wrap(_N, "f", "timer_overhead_noop")
o = _N()
for _ in range(200_000): o.f()
t0 = time.time()
sys.argv = ["run_day.py", *args, "--src", src]
code = 0
try:
    runpy.run_path("out/integration/day1/run_day.py", run_name="__main__")
except SystemExit as e:
    code = e.code
wall = time.time() - t0
def pct(hist, n, q):
    acc = 0
    for b in sorted(hist):
        acc += hist[b]
        if acc >= q * n:
            return round(2 ** ((b + 1) / 4) / 1e3, 3)      # upper edge of the quarter-octave bucket, in us (a bound, not an exact percentile)
for k, v in stats.items():
    if v["calls"]:
        v["p50_us_le"], v["p90_us_le"], v["p99_us_le"], v["p999_us_le"] = (pct(v["q4log2_ns"], v["calls"], q) for q in (0.5, 0.9, 0.99, 0.999))
    v["q4log2_ns"] = {str(b): c for b, c in sorted(v["q4log2_ns"].items())}
    v["mean_us"] = round(v["ns"] / v["calls"] / 1e3, 3) if v["calls"] else None
    v["total_s"] = round(v["ns"] / 1e9, 3); v["max_us"] = round(v["max_ns"] / 1e3, 1)
json.dump({"exit": code, "wall_s": round(wall, 1), "args": args, "src": src, "timers": stats}, open(out_json, "w"), indent=1)
print(json.dumps({k: (v["calls"], v["mean_us"], v["total_s"]) for k, v in stats.items()}))
