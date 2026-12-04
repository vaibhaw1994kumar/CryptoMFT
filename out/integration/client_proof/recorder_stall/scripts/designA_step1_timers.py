"""Design A step 1 (owner 4 Dec): wall time inside the recorder's per-row calls on the loop (serialise + hash + write + flush [+ fsync]) and every fsync, around one stress_feed run.
Run from crypto_MFT_arb_platform/ with PYTHONPATH=src: python3.12 <this> <out.json> <stress_feed args...>. Timers are class-level wrappers (about 0.3 us each); the stress_feed report gets a 'recorder_timers' block."""
import json, os, runpy, sys, threading, time
from crypto_stat_arb import live_feed

out_path, args = sys.argv[1], sys.argv[2:]
totals: dict[str, list] = {}
main_thread = threading.main_thread()

def wrap(cls, name):
    real = getattr(cls, name)
    def timed(*a, **k):
        if threading.current_thread() is not main_thread:
            return real(*a, **k)
        t = time.perf_counter_ns()
        try:
            return real(*a, **k)
        finally:
            d = time.perf_counter_ns() - t
            v = totals.setdefault(name, [0, 0, 0]); v[0] += 1; v[1] += d; v[2] = max(v[2], d)
    setattr(cls, name, timed)

for n in ("capture_wire", "append_payload", "record_event", "record_trade", "record_control", "record_rejection", "flush_if_due", "_flush"):
    wrap(live_feed.RotatingLiveRecorder, n)
real_fsync = os.fsync
def timed_fsync(fd):
    t = time.perf_counter_ns()
    try:
        return real_fsync(fd)
    finally:
        d = time.perf_counter_ns() - t
        key = "fsync_on_loop" if threading.current_thread() is main_thread else "fsync_other_threads"
        v = totals.setdefault(key, [0, 0, 0]); v[0] += 1; v[1] += d; v[2] = max(v[2], d)
os.fsync = timed_fsync
sys.argv = ["stress_feed.py", *args, "--out", out_path]
try:
    runpy.run_path("scripts/stress_feed.py", run_name="__main__")
except SystemExit:
    pass
r = json.load(open(out_path))
rows = sum(v["book_stream_frames"] for v in r["venues"].values()) + sum(v["frames_processed"] for v in r.get("trades", {"venues": {}})["venues"].values())
per_call = ("capture_wire", "append_payload", "record_event", "record_trade", "record_control", "record_rejection")
r["recorder_timers"] = {"rows": rows, "calls": {k: {"n": v[0], "total_ms": round(v[1] / 1e6, 1), "max_ms": round(v[2] / 1e6, 2)} for k, v in sorted(totals.items())},
                        "recorder_per_row_us": round(sum(totals[k][1] for k in per_call if k in totals) / max(rows, 1) / 1e3, 2),
                        "flush_per_row_us": round(totals.get("_flush", [0, 0, 0])[1] / max(rows, 1) / 1e3, 2),
                        "label": "wall time on the loop thread inside the recorder's per-row calls (includes their _flush and fsync); _flush is nested inside them"}
json.dump(r, open(out_path, "w"), indent=1)
print(json.dumps(r["recorder_timers"], indent=1))
