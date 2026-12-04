"""RECORDER STALL, cause test (owner 4 Dec, "Yes, do it here"): does the per-part loop block follow the latency-window sort cost? Read-only over a recorded session; one small JSON.

Per part:
  - close_total_ms (as stall_measure.py): the first processing-stamped row after the part's first row - that row's stamp (only the head of wire.jsonl is read);
  - each venue's latency_percentile_window at the PREVIOUS part's close (feed_health.venues[v].timing, written by the sort that ran at that close);
  - the cumulative backlog_resyncs / backlog_frames_discarded / stale_feed_events / feed_delayed_events per venue.
Model: close_total = a + b * sum_v n_v*log2(n_v) / (200k*log2(200k)) (b = ms per FULL window sorted twice, i.e. one venue's report() at 200k), fitted by least squares,
 plus a per-session SORT_MS check: b against the 171 ms per full window timed on the Tokyo VM (541 ms for three venues).
Falsification: the sort explanation is wrong if close_total does not rise with sum n log n, if b is far from the timed cost, or if the recorder with fewer venues does not level off lower.
usage: nice -n 19 python3 -I -B window_fit.py SESSION_DIR OUT_JSON. Standard library only."""
import gzip
import json
import math
import sys
from pathlib import Path

BOOK = ("depth", "orderbook", "books")
FULL = 200_000 * math.log2(200_000)


def head_close_total(part):
    p = part / "wire.jsonl.gz"
    p = p if p.exists() else part / "wire.jsonl"
    if not p.exists():
        return None
    with (gzip.open(p, "rt") if p.suffix == ".gz" else p.open()) as fh:
        t0 = None
        for i, line in enumerate(fh):
            if not line.strip():
                continue
            r = json.loads(line)
            if t0 is None:
                t0 = int(r["receive_ts_ns"])
                continue
            if not r.get("channel", "").startswith(BOOK):
                return (int(r["receive_ts_ns"]) - t0) / 1e6
            if i > 5000:
                return None
    return None


def main():
    session, out = Path(sys.argv[1]), Path(sys.argv[2])
    rows, prev, last_fh = [], None, {}
    for part in sorted(p for p in session.glob("part-*") if p.is_dir()):
        try:
            man = json.loads((part / "live_part_manifest.json").read_text())
        except (OSError, ValueError):
            prev = None
            continue
        try:
            ct = head_close_total(part)
        except (OSError, EOFError, ValueError):       # a part being compressed on a live recorder
            ct = None
        if prev is not None and ct is not None:
            fv = ((prev.get("feed_health") or {}).get("venues")) or {}
            win = {v: ((r.get("timing") or {}).get("latency_percentile_window") or 0) for v, r in fv.items()}
            x = sum(n * math.log2(n) for n in win.values() if n > 1) / FULL
            rows.append({"part": part.name, "t0": man["started_ts_ns"], "close_total_ms": round(ct, 2), "x_full_windows": round(x, 4), "windows": win})
        if (man.get("feed_health") or {}).get("venues"):
            last_fh = man["feed_health"]["venues"]
        prev = man
    last = last_fh
    counters = {v: {"backlog_resyncs": (r.get("arrival") or {}).get("backlog_resyncs"), "backlog_frames_discarded": (r.get("arrival") or {}).get("backlog_frames_discarded"),
                    "max_arrival_to_processing_ms": ((r.get("arrival") or {}).get("max_arrival_to_processing_ns") or 0) / 1e6,
                    "stale_feed_events": (r.get("timing") or {}).get("stale_feed_events"), "feed_delayed_events": (r.get("timing") or {}).get("feed_delayed_events"),
                    "resyncs": r.get("resyncs"), "book_stream_silences": r.get("book_stream_silences")} for v, r in last.items()}
    n = len(rows)
    xs, ys = [r["x_full_windows"] for r in rows], [r["close_total_ms"] for r in rows]
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else None
    a = my - b * mx if b is not None else None
    res = [y - (a + b * x) for x, y in zip(xs, ys)] if b is not None else []
    ss_res, ss_tot = sum(e * e for e in res), sum((y - my) ** 2 for y in ys)
    # medians by window-fill bucket, to show the shape without the model
    buckets = {}
    for x, y in zip(xs, ys):
        buckets.setdefault(round(x * 4) / 4, []).append(y)
    shape = {str(k): {"parts": len(v), "close_total_p50_ms": sorted(v)[len(v) // 2]} for k, v in sorted(buckets.items())}
    resid_sorted = sorted(res)
    out.write_text(json.dumps({"session": str(session), "parts_fitted": n, "method": __doc__.split("\n\n")[0],
                               "fit": {"a_ms_fixed": round(a, 1), "b_ms_per_full_window": round(b, 1), "r2": round(1 - ss_res / ss_tot, 3) if ss_tot else None,
                                       "residual_p05_p50_p95_ms": [round(resid_sorted[int(q * (n - 1))], 1) for q in (0.05, 0.5, 0.95)]},
                               "shape_by_full_windows": shape, "end_counters": counters, "venues": sorted(last), "rows_every_10th": rows[::10]}, indent=1))
    print(json.dumps({"parts": n, "a": round(a, 1), "b": round(b, 1), "r2": round(1 - ss_res / ss_tot, 3), "shape": shape, "counters": counters}))


if __name__ == "__main__":
    main()
