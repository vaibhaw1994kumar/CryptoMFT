"""Read-only network measurement (user 6 Dec: "Measure the clock-probe delay on Tokyo"): paper's venue clock probe exactly as paper_live._probe_clock calls it
(time_integrity.probe_server_clock with live_feed.public_http_get, 5 round trips per venue, venues one after the other), timed per venue and in total = how long paper's idle ticker waits at each
probe. Beside it, a coroutine sleeping 50 ms (paper's tick_seconds) records how late it wakes: the probe's HTTP runs in asyncio.to_thread, so a blocked event loop would show here.
Public server-time endpoints only; no key. Run from the frozen code's crypto_MFT_arb_platform with PYTHONPATH=src. usage: python probe_timing.py ROUNDS SPACING_S"""
import asyncio, statistics, sys, time

from crypto_stat_arb.live_feed import public_http_get
from crypto_stat_arb.time_integrity import probe_server_clock

ROUNDS, SPACING = int(sys.argv[1]), float(sys.argv[2])
VENUES = ("BINANCE", "BYBIT")


async def main():
    late = {"probe": [], "idle": []}
    state = {"probing": False, "stop": False}

    async def ticker():
        while not state["stop"]:
            t0 = time.perf_counter()
            await asyncio.sleep(0.05)
            late["probe" if state["probing"] else "idle"].append((time.perf_counter() - t0 - 0.05) * 1e3)

    tk = asyncio.create_task(ticker())
    per = {v: [] for v in VENUES}; total = []; failed = 0
    for _ in range(ROUNDS):
        state["probing"] = True
        t0 = time.perf_counter()
        for v in VENUES:
            t1 = time.perf_counter()
            m = await probe_server_clock(public_http_get, v)
            per[v].append((time.perf_counter() - t1) * 1e3)
            failed += m is None
        total.append((time.perf_counter() - t0) * 1e3)
        state["probing"] = False
        await asyncio.sleep(SPACING)
    state["stop"] = True
    await tk
    q = lambda v, f: round(sorted(v)[min(len(v) - 1, int(f * len(v)))], 1)
    print(f"rounds {ROUNDS}, spacing {SPACING} s, failed venue probes {failed}")
    for v in VENUES:
        print(f"  {v} probe (5 round trips) ms: median {q(per[v], .5)} p90 {q(per[v], .9)} max {q(per[v], 1.0)}")
    print(f"  whole probe (both venues) = ticker wait ms: median {q(total, .5)} p90 {q(total, .9)} max {q(total, 1.0)}")
    for k in ("probe", "idle"):
        print(f"  50 ms sleeper wake-up lateness while {k}: n {len(late[k])} median {q(late[k], .5)} p99 {q(late[k], .99)} max {q(late[k], 1.0)} ms")

asyncio.run(main())
