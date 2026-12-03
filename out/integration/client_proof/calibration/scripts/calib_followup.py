"""Client proof STEP 6 follow-up (3 Dec): two questions the first pass (calib_stats.py) left open, on a RECORDED live session (read-only; one small JSON).

1. Is the spread one tick? The traded price range per venue (trade prints; no book is rebuilt, because a sampled part starts without a snapshot); with the full pass's
   spread percentiles in bps it gives the spread in ticks of 0.01.
2. Is the feed-latency tail episodic? Per venue and UTC hour: book events, events with receive - exchange above 500 ms (feed_health delay_degraded) and above
   2000 ms (delay_unsafe), late events by their position in the recorder's part (the first 1 s of received time after the part's first event, or later),
   and "late episodes": runs of consecutive late book events (above 500 ms), with their count and the longest one in received seconds.
Trade latency is counted the same way. Plus the recorder's own clock block (feed_health.host_clock in each part manifest): state, source and offset seen.
usage: nice -n 19 python3 -I -B calib_followup.py SESSION_DIR OUT_JSON [--every-part K]. Standard library only."""
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

TICK = 0.01


def stream(part: Path, stem: str):
    for name in (f"{stem}.jsonl.gz", f"{stem}.jsonl"):
        f = part / name
        if f.exists():
            with (gzip.open(f, "rt") if f.suffix == ".gz" else f.open()) as fh:
                for line in fh:
                    if line.strip():
                        try:
                            yield json.loads(line)
                        except json.JSONDecodeError:
                            continue
            return


def main():
    a = sys.argv[1:]
    session, out = Path(a[0]), Path(a[1])
    every = int(a[a.index("--every-part") + 1]) if "--every-part" in a else 1
    parts = sorted(p for p in session.glob("part-*") if p.is_dir())[::every]
    mid_rng = {}
    trade_hourly = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    hourly = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))     # venue -> hour -> [events, >500 ms, >2000 ms]
    ep = defaultdict(lambda: {"n": 0, "longest_s": 0.0, "longest_at_utc_s": None, "open_rx": None, "open_n": 0, "longest_events": 0})
    clock = defaultdict(int)
    pos = defaultdict(lambda: {"late_in_first_1s_of_part": 0, "late_later_in_part": 0, "events_in_first_1s_of_part": 0})
    clock_off = []
    for part in parts:
        try:
            m = json.loads((part / "live_part_manifest.json").read_text())
            hc = (m.get("feed_health") or {}).get("host_clock") or {}
            clock[f"{hc.get('state')}|{hc.get('source')}"] += 1
            if hc.get("max_abs_offset_ns") is not None:
                clock_off.append(hc["max_abs_offset_ns"])
        except (OSError, ValueError):
            clock["no_manifest"] += 1
        # each part is read on its own: an episode does not span skipped parts
        for v in list(ep):
            e = ep[v]
            if e["open_rx"] is not None:
                e["open_rx"] = None
        part_rx0 = None
        for e in stream(part, "canonical"):
            v, et = e.get("venue"), e.get("event_type")
            if v is None or et not in ("BOOK_SNAPSHOT", "BOOK_DELTA"):
                continue
            ex, rx = e.get("exchange_ts_ns"), e.get("receive_ts_ns")
            if rx and part_rx0 is None:
                part_rx0 = rx
            if ex and rx:
                lat = (rx - ex) / 1e6
                early = (rx - part_rx0) < 1_000_000_000
                pos[v]["events_in_first_1s_of_part"] += early
                if lat > 500:
                    pos[v]["late_in_first_1s_of_part" if early else "late_later_in_part"] += 1
                h = hourly[v][ex // 3_600_000_000_000]
                h[0] += 1
                E = ep[v]
                if lat > 500:
                    h[1] += 1
                    if lat > 2000:
                        h[2] += 1
                    if E["open_rx"] is None:
                        E["open_rx"], E["open_n"] = rx, 0
                        E["n"] += 1
                    E["open_n"] += 1
                    dur = (rx - E["open_rx"]) / 1e9
                    if dur > E["longest_s"] or (dur == E["longest_s"] and E["open_n"] > E["longest_events"]):
                        E["longest_s"], E["longest_at_utc_s"], E["longest_events"] = dur, E["open_rx"] // 1_000_000_000, E["open_n"]
                else:
                    E["open_rx"] = None
        for t in stream(part, "trades"):
            v, ex, rx = t.get("venue"), t.get("exchange_ts_ns"), t.get("receive_ts_ns")
            if v is None:
                continue
            p = float(t.get("price") or 0)
            if p > 0:
                lo, hi = mid_rng.get(v, (p, p))
                mid_rng[v] = (min(lo, p), max(hi, p))
            if ex and rx:
                lat = (rx - ex) / 1e6
                h = trade_hourly[v][ex // 3_600_000_000_000]
                h[0] += 1
                h[1] += lat > 500
                h[2] += lat > 2000
    res = {"session": str(session), "parts_read": len(parts), "every_part": every, "tick": TICK,
           "trade_price_range": {v: {"min": r[0], "max": r[1]} for v, r in mid_rng.items()},
           "late_by_hour_utc": {v: {str(h): {"events": c[0], "over_500ms": c[1], "over_2000ms": c[2]} for h, c in sorted(hs.items())} for v, hs in hourly.items()},
           "trade_late_by_hour_utc": {v: {str(h): {"trades": c[0], "over_500ms": c[1], "over_2000ms": c[2]} for h, c in sorted(hs.items())} for v, hs in trade_hourly.items()},
           "late_episodes_over_500ms": {v: {k: e[k] for k in ("n", "longest_s", "longest_at_utc_s", "longest_events")} for v, e in ep.items()},
           "late_position_in_part": {v: dict(c) for v, c in pos.items()},
           "recorder_host_clock": {"state_source_parts": dict(clock), "max_abs_offset_ns_max": max(clock_off) if clock_off else None},
           "method": __doc__.split("\n\n")[0]}
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps({v: res["late_episodes_over_500ms"][v] for v in res["late_episodes_over_500ms"]}))


if __name__ == "__main__":
    main()
