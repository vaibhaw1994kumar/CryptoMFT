"""RECORDER STALL steps 1 and 5 (owner 4 Dec): where the recorder's time goes, per UTC hour, from the part manifests only (read-only; one small JSON).
Each part manifest's feed_health block is CUMULATIVE since the session start; the difference between consecutive parts is that part's share:
  - recorder_write (the A1 follow-up write timer, e99f289): per venue and stream (book, trade), writes and total time spent writing (a write that triggers the bounded flush includes it);
  - arrival (book) and trade_arrival: frames; the running maxima of the arrival queue (max_backlog_frames) and of arrival -> processing are reported per hour as the new maxima reached;
  - part wall time = the next part's started_ts_ns - this part's (rotation included).
Per hour: frames/s per venue, write time as a share of wall time, mean write cost, and the new backlog / delay maxima. Parse and book-update time are NOT recorded by the recorder (no timer):
  they are what is left of wall time after writes and idle, which this cannot separate.
usage: python3 -I -B manifest_costs.py SESSION_DIR OUT_JSON. Standard library only."""
import json
import sys
from collections import defaultdict
from pathlib import Path


def main():
    session, out = Path(sys.argv[1]), Path(sys.argv[2])
    mans = []
    for p in sorted(session.glob("part-*")):
        try:
            mans.append(json.loads((p / "live_part_manifest.json").read_text()))
        except (OSError, ValueError):
            continue
    H = defaultdict(lambda: defaultdict(float))
    maxima = defaultdict(dict)
    prev = None
    for i, m in enumerate(mans):
        fh = (m.get("feed_health") or {}).get("venues") or {}
        nxt = mans[i + 1]["started_ts_ns"] if i + 1 < len(mans) else m["closed_ts_ns"]
        h = m["started_ts_ns"] // 3_600_000_000_000
        H[h]["wall_s"] += (nxt - m["started_ts_ns"]) / 1e9
        H[h]["parts"] += 1
        pfh = ((prev or {}).get("feed_health") or {}).get("venues") or {}
        for v, row in fh.items():
            p = pfh.get(v, {})
            for stream in ("book", "trade"):
                w, pw = (row.get("recorder_write") or {}).get(stream) or {}, (p.get("recorder_write") or {}).get(stream) or {}
                if not w:
                    continue
                dn, dt = w.get("writes", 0) - pw.get("writes", 0), w.get("total_ns", 0) - pw.get("total_ns", 0)
                if dn < 0 or dt < 0:          # a counter reset (restart): take the part's own figures
                    dn, dt = w.get("writes", 0), w.get("total_ns", 0)
                H[h][f"{v}.{stream}.writes"] += dn
                H[h][f"{v}.{stream}.write_s"] += dt / 1e9
                for c in ("over_1ms", "over_10ms", "over_100ms"):
                    H[h][f"{v}.{stream}.{c}"] += max(0, w.get(c, 0) - pw.get(c, 0))
            for key, label in (("arrival", "book"), ("trade_arrival", "trade")):
                a = row.get(key) or {}
                for f in ("max_backlog_frames", "max_arrival_to_processing_ns"):
                    if f in a:
                        cur = maxima[v].get(f"{label}.{f}", 0)
                        if a[f] > cur:
                            maxima[v][f"{label}.{f}"] = a[f]
                            H[h][f"{v}.{label}.new_{f}"] = max(H[h].get(f"{v}.{label}.new_{f}", 0), a[f])
        prev = m
    res = {"session": str(session), "parts": len(mans), "method": __doc__.split("\n\n")[0], "by_hour_utc": {}, "session_maxima": maxima}
    for h in sorted(H):
        r = H[h]
        wall = r["wall_s"] or 1.0
        row = {"wall_s": round(wall, 1), "parts": int(r["parts"]), "write_share_of_wall": round(sum(v for k, v in r.items() if k.endswith(".write_s")) / wall, 4)}
        for k, v in sorted(r.items()):
            if k.endswith(".writes"):
                base = k[: -len(".writes")]
                row[f"{base}.per_s"] = round(v / wall, 1)
                row[f"{base}.mean_write_us"] = round(r[base + ".write_s"] / v * 1e6, 1) if v else None
                row[f"{base}.write_share"] = round(r[base + ".write_s"] / wall, 4)
                row[f"{base}.over_10ms"] = int(r.get(base + ".over_10ms", 0))
            elif ".new_" in k:
                row[k] = v
        res["by_hour_utc"][str(h)] = row
    out.write_text(json.dumps(res, indent=1))
    print(len(mans), "parts")


if __name__ == "__main__":
    main()
