"""Run wrapper (analysis only, read-only): diagnose the heavy receive-minus-event tail in the 24 h hostmeasure capture on the production host (Tokyo VM).
Per venue and stream: windows where local_ts - exchange_ts > 1 s (count, length, start times in UTC, peak delay), receive gaps (no message for > 2 s on the local monotonic clock),
the message rate right after a gap (a backlog burst), update_id repeats or going backwards (replayed messages), exchange-time gaps. Aggregates only.
usage: python3 diag_feed_tail.py CAPTURE_DIR"""
import gzip, json, sys, glob, os, datetime
from collections import defaultdict

cap = sys.argv[1]
out = {}
for venue in ("binance", "bybit"):
    for stream_dir in sorted(glob.glob(f"{cap}/{venue}/*")):
        stream = os.path.basename(stream_dir)
        files = sorted(glob.glob(f"{stream_dir}/**/*.jsonl*", recursive=True), key=lambda p: os.path.basename(p))
        n = 0; delays_over = 0; windows = []; cur = None; peak = 0.0
        prev_mono = None; gaps = []; prev_uid = None; uid_repeat = 0; uid_back = 0; prev_ex = None; ex_back = 0
        after_gap = None
        for f in files:
            op = gzip.open if f.endswith(".gz") else open
            with op(f, "rt") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    ex, lo, mono = r.get("exchange_ts"), r.get("local_ts"), r.get("local_mono_ns")
                    if ex is None or lo is None:
                        continue
                    n += 1
                    d = lo - ex
                    if d > 1.0:
                        delays_over += 1
                        peak = max(peak, d)
                        if cur is None:
                            cur = {"start_local": lo, "end_local": lo, "msgs": 1, "peak_s": d, "first_delay_s": d}
                        else:
                            cur["end_local"] = lo; cur["msgs"] += 1; cur["peak_s"] = max(cur["peak_s"], d)
                    elif cur is not None:
                        cur["last_delay_s"] = d
                        windows.append(cur); cur = None
                    if mono is not None and prev_mono is not None and mono - prev_mono > 2e9:
                        gaps.append({"at_local": lo, "gap_s": (mono - prev_mono) / 1e9, "delay_after_s": d})
                        after_gap = [lo, 0]
                    if after_gap is not None:
                        if lo - after_gap[0] <= 1.0:
                            after_gap[1] += 1
                        else:
                            gaps[-1]["msgs_in_first_1s_after"] = after_gap[1]; after_gap = None
                    uid = r.get("update_id") or r.get("trade_id") or r.get("seq")
                    if uid is not None and prev_uid is not None:
                        if uid == prev_uid:
                            uid_repeat += 1
                        elif uid < prev_uid:
                            uid_back += 1
                    prev_uid = uid if uid is not None else prev_uid
                    if prev_ex is not None and ex < prev_ex - 1e-9:
                        ex_back += 1
                    prev_ex = ex
                    prev_mono = mono if mono is not None else prev_mono
        if cur is not None:
            windows.append(cur)
        def t(x):
            return datetime.datetime.fromtimestamp(x, datetime.timezone.utc).strftime("%m-%d %H:%M:%S")
        wl = sorted(windows, key=lambda w: -(w["end_local"] - w["start_local"]))
        out[f"{venue}:{stream}"] = {
            "messages": n, "delay_over_1s_msgs": delays_over, "delay_over_1s_share": round(delays_over / n, 6) if n else None, "peak_delay_s": round(peak, 1),
            "windows_over_1s": len(windows), "window_total_s": round(sum(w["end_local"] - w["start_local"] for w in windows), 1),
            "longest_windows": [{"start_utc": t(w["start_local"]), "length_s": round(w["end_local"] - w["start_local"], 1), "msgs": w["msgs"], "first_delay_s": round(w["first_delay_s"], 1), "peak_delay_s": round(w["peak_s"], 1)} for w in wl[:8]],
            "windows_by_hour_utc": dict(sorted(defaultdict(int, {}).items())) or {h: sum(1 for w in windows if datetime.datetime.fromtimestamp(w["start_local"], datetime.timezone.utc).hour == h) for h in range(24) if any(datetime.datetime.fromtimestamp(w["start_local"], datetime.timezone.utc).hour == h for w in windows)},
            "receive_gaps_over_2s": len(gaps), "longest_gaps": [{"at_utc": t(g["at_local"]), "gap_s": round(g["gap_s"], 1), "delay_after_s": round(g["delay_after_s"], 1), "msgs_in_first_1s_after": g.get("msgs_in_first_1s_after")} for g in sorted(gaps, key=lambda g: -g["gap_s"])[:8]],
            "update_id_repeats": uid_repeat, "update_id_backwards": uid_back, "exchange_ts_backwards": ex_back}
print(json.dumps(out, indent=1))
