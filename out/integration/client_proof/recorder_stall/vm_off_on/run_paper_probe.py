"""Owner item 4 (4 Dec, "WHAT IS LEFT"): "VM: close worker + retention + thread, switch OFF then ON on the same host, with the measured close times and garbage-collection pauses."
Run launcher only, no reusable logic. It runs the build session's committed acceptance-(g) wrapper (recorder_stall/v1_21/vm_test/run_vm_paper.py: the paper config, the live-paper argv,
gc.callbacks -> gc_pauses.json and an os.fsync timer -> fsync_timing.json) UNCHANGED, so the Tokyo arms match its Singapore run, and adds one observer it lacks:
  - an asyncio loop-lag sampler: a task inside the CLI's own asyncio.run that sleeps 10 ms and records how late it wakes (the loop's block). It only sleeps; it changes no decision.
Writes LAG_JSON at exit.
usage: run_paper_probe.py LAG_JSON RUN_VM_PAPER_PY <its args: SRC_DIR OUT_DIR MINUTES ROTATE_BYTES PROFILE>"""
import asyncio
import atexit
import json
import runpy
import sys
import time
from pathlib import Path

LAG, SCRIPT = Path(sys.argv[1]), sys.argv[2]
lag_ms, big = [], []


async def sampler():
    step = 0.010
    while True:
        t = time.perf_counter()
        await asyncio.sleep(step)
        late = (time.perf_counter() - t - step) * 1e3
        lag_ms.append(late)
        if late > 50:
            big.append((round(late, 1), time.time_ns()))


_run = asyncio.run


def run(main, **kw):
    async def wrapped():
        task = asyncio.get_running_loop().create_task(sampler())
        try:
            return await main
        finally:
            task.cancel()
    return _run(wrapped(), **kw)


asyncio.run = run


def pct(v):
    v = sorted(v)
    n = len(v)
    if not n:
        return None
    q = lambda x: round(v[int(x * (n - 1))], 2)
    return {"n": n, "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "p999": q(0.999), "max": round(v[-1], 2)}


def write():
    LAG.write_text(json.dumps({"loop_lag_ms": pct(lag_ms), "over_20ms": sum(x > 20 for x in lag_ms), "over_50ms": sum(x > 50 for x in lag_ms), "over_100ms": sum(x > 100 for x in lag_ms),
                               "over_500ms": sum(x > 500 for x in lag_ms), "lags_over_50ms_with_wall_ns": big[:5000]}, indent=1))


atexit.register(write)
sys.argv = [SCRIPT, *sys.argv[3:]]
runpy.run_path(SCRIPT, run_name="__main__")
