"""Owner item 4 (4 Dec): for one paper arm, attribute every loop lag over 50 ms (run_paper_probe.py's sampler) to what was happening: a part close, a generation-2 garbage collection, or
neither. Read-only, standard library only, one small JSON.
  - a lag ends at its wall stamp and started `lag` ms + 10 ms earlier (the sampler's sleep);
  - part close: a part's started_ts_ns (the trigger frame, just before the previous part closes) falls in [lag start - 50 ms, lag end];
  - gen-2 GC: gc_pauses.json's gen-2 rows are stamped in seconds from the wrapper's start (perf counter); started_utc in paper_command.json is taken just before, so a GC is put on the
    wall clock as started_utc + at_s (offset error of a few ms, ASSUMED). A GC counts when its [start, start + pause] overlaps the lag window widened by 50 ms on each side.
usage: python3 -I -B attribute_lags.py ARM_DIR OUT_JSON   (ARM_DIR holds lag.json, gc_pauses.json, paper_command.json, live/<session>/part-*)"""
import datetime as dt
import json
import sys
from pathlib import Path

arm, out = Path(sys.argv[1]), Path(sys.argv[2])
lags = json.loads((arm / "lag.json").read_text())["lags_over_50ms_with_wall_ns"]
gcj = json.loads((arm / "gc_pauses.json").read_text())
cmd = json.loads((arm / "paper_command.json").read_text())
t0 = int(dt.datetime.fromisoformat(cmd["started_utc"]).timestamp() * 1e9)
gen2 = [(t0 + int(at * 1e9), ms) for at, ms in gcj["gen2_at_second_ms"]]
starts = []
for part in sorted((arm / "live").glob("*/part-*")):
    try:
        starts.append(json.loads((part / "live_part_manifest.json").read_text())["started_ts_ns"])
    except (OSError, ValueError, KeyError):
        pass
W = 50_000_000
rows, kinds = [], {"part_close": 0, "gc_gen2": 0, "both": 0, "neither": 0}
for lag, end in lags:
    start = end - int((lag + 10) * 1e6)
    close = any(start - W <= s <= end for s in starts)
    gc = any(g < end + W and g + int(ms * 1e6) > start - W for g, ms in gen2)
    k = "both" if close and gc else "part_close" if close else "gc_gen2" if gc else "neither"
    kinds[k] += 1
    rows.append({"lag_ms": lag, "end_ns": end, "cause": k})
by = {}
for r in rows:
    by.setdefault(r["cause"], []).append(r["lag_ms"])
gen2_ms = [ms for _, ms in gen2]
thirds = [gen2_ms[i * len(gen2_ms) // 3:(i + 1) * len(gen2_ms) // 3] for i in range(3)]
out.write_text(json.dumps({
    "arm": arm.name, "lags_over_50ms": len(lags), "by_cause": kinds,
    "lag_ms_by_cause": {k: {"n": len(v), "max": max(v), "median": sorted(v)[len(v) // 2]} for k, v in by.items()},
    "parts": len(starts), "gen2_collections": len(gen2),
    "gen2_pause_ms_median_by_third_of_session": [sorted(t)[len(t) // 2] if t else None for t in thirds],
    "gen2_pause_ms_max": max(gen2_ms) if gen2_ms else None, "rows": rows[:2000]}, indent=1))
print(json.dumps({k: v for k, v in json.loads(out.read_text()).items() if k != "rows"}))
