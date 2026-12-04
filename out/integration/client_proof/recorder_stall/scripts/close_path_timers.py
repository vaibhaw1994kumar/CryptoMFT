"""Rethink of design A (4 Dec): what is left on the feed path at a part close with the committed thread close worker (switch recorder_close_worker ON). Class-level timers on the loop thread
around the deferred close's steps: flush_now, the handle flush+close, the raw writer's deferred close, the health capture (feed_health_snapshot(capture=True)). Run from crypto_MFT_arb_platform/
with PYTHONPATH=src: python3.12 <this> <out.json> <stress_feed args...>."""
import gc, json, runpy, sys, threading, time
from crypto_stat_arb import live_feed, raw_capture

out_path, args = sys.argv[1], sys.argv[2:]
spans: dict[str, list] = {}
with_gc: dict[str, list] = {}           # the same spans, only those during which the cyclic GC ran (its pause is inside the span, not the recorder's work)
main = threading.main_thread()

def wrap(cls, name, label):
    real = getattr(cls, name)
    def timed(*a, **k):
        if threading.current_thread() is not main:
            return real(*a, **k)
        t = time.perf_counter_ns()
        collections = sum(g["collections"] for g in gc.get_stats())
        try:
            return real(*a, **k)
        finally:
            d = time.perf_counter_ns() - t
            spans.setdefault(label, []).append(d)
            if sum(g["collections"] for g in gc.get_stats()) != collections:
                with_gc.setdefault(label, []).append(d)
    setattr(cls, name, timed)

wrap(live_feed.RotatingLiveRecorder, "_close_part_deferred", "close_total")
wrap(live_feed.RotatingLiveRecorder, "flush_now", "flush_now")
wrap(raw_capture.RawCaptureWriter, "close", "raw_close_deferred")
wrap(live_feed.LiveOrderBookService, "feed_health_snapshot", "health_capture")
wrap(live_feed.RotatingLiveRecorder, "_open_part", "open_part")
sys.argv = ["stress_feed.py", *args, "--out", out_path]
try:
    runpy.run_path("scripts/stress_feed.py", run_name="__main__")
except SystemExit:
    pass
r = json.load(open(out_path))
def stats(v):
    v = sorted(v); return {"n": len(v), "p50_ms": round(v[len(v) // 2] / 1e6, 2), "p99_ms": round(v[min(len(v) - 1, int(0.99 * len(v)))] / 1e6, 2), "max_ms": round(v[-1] / 1e6, 2)} if v else None
r["close_path_timers"] = {k: stats(v) for k, v in spans.items()}
r["close_path_timers_spans_with_a_gc"] = {k: stats(v) for k, v in with_gc.items()}
json.dump(r, open(out_path, "w"), indent=1)
