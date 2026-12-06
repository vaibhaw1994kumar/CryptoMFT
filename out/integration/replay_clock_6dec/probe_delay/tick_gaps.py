"""Read-only (user 6 Dec: "Measure the clock-probe delay on Tokyo"): from a paper recording's paper_timestamps.jsonl, the idle ticker's gaps (consecutive TICK rows) and the gap that spans each
venue clock probe (CLOCK_CROSS_CHECK / CLOCK_PROBE_FAILED rows: the probe starts at the row's ts_ns, inside the ticker) and each chrony reading (CLOCK_MEASUREMENT / CLOCK_SOURCE_UNAVAILABLE rows).
Also the market events' processing lag (processed - receive, EVENT and TRADE rows) in the 2 s after each probe against all other times: the probe runs off the event loop, so events should not wait.
Aggregates only; writes nothing. usage: python3 tick_gaps.py PAPER_TIMESTAMPS_JSONL [...]"""
import bisect, json, statistics, sys

for path in sys.argv[1:]:
    ticks, probes, chrony, lag = [], [], [], []
    for line in open(path):
        r = json.loads(line)
        t = r.get("record_type")
        if t == "TICK":
            ticks.append(r["ts_ns"])
        elif t in ("CLOCK_CROSS_CHECK", "CLOCK_PROBE_FAILED"):
            probes.append(r["ts_ns"])
        elif t in ("CLOCK_MEASUREMENT", "CLOCK_SOURCE_UNAVAILABLE"):
            chrony.append(r["ts_ns"])
        elif t in ("EVENT", "TRADE") and r.get("processed_ts_ns") and r.get("receive_ts_ns"):
            lag.append((r["receive_ts_ns"], (r["processed_ts_ns"] - r["receive_ts_ns"]) / 1e6))
    ticks.sort(); probes = sorted(set(probes)); chrony = sorted(set(chrony))
    gaps = [(b - a) / 1e6 for a, b in zip(ticks, ticks[1:])]
    sg = sorted(gaps)
    q = lambda v, f: round(v[min(len(v) - 1, int(f * len(v)))], 1) if v else None
    print(f"== {path}")
    print(f"  ticks {len(ticks)} over {round((ticks[-1] - ticks[0]) / 1e9, 1) if len(ticks) > 1 else 0} s; gap ms p50 {q(sg, .5)} p99 {q(sg, .99)} p99.9 {q(sg, .999)} max {q(sg, 1.0)}")

    def spanning(ts):
        i = bisect.bisect_right(ticks, ts)
        return round((ticks[i] - ticks[i - 1]) / 1e6, 1) if 0 < i < len(ticks) else None
    print(f"  venue clock probes {len(probes)}: tick gap spanning each (ms) {[spanning(t) for t in probes]}")
    print(f"  chrony readings {len(chrony)}: tick gap spanning each (ms) {sorted((spanning(t) for t in chrony if spanning(t) is not None), reverse=True)[:10]} (largest 10)")
    lag.sort()
    near = [l for r, l in lag if any(0 <= r - p <= 2e9 for p in probes)]
    rest = [l for r, l in lag if not any(0 <= r - p <= 2e9 for p in probes)]
    for name, v in (("in the 2 s after a probe", near), ("all other times", rest)):
        v = sorted(v)
        print(f"  event processing lag {name}: n {len(v)} median {q(v, .5)} p99 {q(v, .99)} max {q(v, 1.0)} ms")
