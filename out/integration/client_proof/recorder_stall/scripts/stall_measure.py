"""RECORDER STALL step 1 (owner 4 Dec, "Yes, split it"): how much of the feed-latency tail is OUR recorder. Read-only over a recorded session; one small JSON of aggregates.

What the recording holds per frame (wire.jsonl, file order = processing order):
  - trade frames (trade_arrival_stamp on): receive_ts_ns = the PROCESSING stamp, receive_mono_ns = the ARRIVAL stamp (monotonic) -> processing - arrival exactly;
  - book frames (arrival_stamp on): receive_ts_ns = the ARRIVAL stamp (wall) and receive_mono_ns (monotonic); no processing stamp is recorded. Processing - arrival is BRACKETED by the
    processing-stamped rows (trades, tickers, mark/funding) written just before (lower bound, floored at 0) and just after it (upper bound);
  - other frames (tickers, mark/index/funding): receive_ts_ns = the processing stamp, no arrival stamp.
  The monotonic -> wall offset is taken per part from the book rows (receive_ts_ns - receive_mono_ns: the same arrival instant on both clocks).
Per part (the rotation): the triggering frame is stamped BEFORE the previous part closes and is written as the new part's first row, so
  close_total_ms = the first processing stamp after that row - its stamp; close_pre_ms = the previous part's closed_ts_ns - that stamp (flush, close, line counts);
  literal_gap_ms = this part's first receive - the previous part's last receive (the order's wording; it does not contain the stall in this recorder).
Rotation window = frames processed within 2 s after a part's first row. Per venue, kind and UTC hour: p50 / p99 / max, counts above 5 / 100 / 500 ms, inside and outside the window.
usage: nice -n 19 python3 -I -B stall_measure.py SESSION_DIR OUT_JSON [--max-parts N]. Standard library only."""
import gzip
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

WINDOW_NS = 2_000_000_000
BOOK = ("depth", "orderbook", "books")
TRADE = ("trade", "publicTrade")


def kind_of(channel: str) -> str:
    if channel.startswith(BOOK):
        return "book"
    if channel.startswith(TRADE):
        return "trade"
    return "other"


class Res:
    def __init__(self, cap=200_000):
        self.v, self.n, self.k, self.cap, self.mx = [], 0, 1, cap, -math.inf
        self.over = {5: 0, 100: 0, 500: 0}

    def add(self, x):
        self.n += 1; self.mx = max(self.mx, x)
        for t in self.over:
            if x > t:
                self.over[t] += 1
        if self.n % self.k == 0:
            self.v.append(x)
            if len(self.v) >= self.cap:
                self.v = self.v[::2]; self.k *= 2

    def out(self):
        if not self.n:
            return {"n": 0}
        v = sorted(self.v)
        q = lambda p: round(v[min(len(v) - 1, int(p * len(v)))], 3)
        return {"n": self.n, "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": round(self.mx, 3), **{f"over_{t}ms": c for t, c in self.over.items()}}


def rows(path: Path):
    for p in (path.with_suffix(path.suffix + ".gz"), path):
        if p.exists():
            with (gzip.open(p, "rt") if p.suffix == ".gz" else p.open()) as fh:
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
    parts = sorted(p for p in session.glob("part-*") if p.is_dir())
    if "--max-parts" in a:
        parts = parts[: int(a[a.index("--max-parts") + 1])]
    R = defaultdict(Res)                  # (metric, venue, hour, window) -> Res
    P = defaultdict(Res)                  # (metric, hour) -> Res, per part
    frames = defaultdict(int)             # (venue, hour) -> frames
    top_trade = []                        # largest trade delays outside the rotation window
    prev_manifest = None
    part_rows = []
    for part in parts:
        try:
            man = json.loads((part / "live_part_manifest.json").read_text())
        except (OSError, ValueError):
            man = None
        wire = list(rows(part / "wire.jsonl"))
        if not wire:
            prev_manifest = man
            continue
        offs = [int(r["receive_ts_ns"]) - int(r["receive_mono_ns"]) for r in wire if r.get("receive_mono_ns") and kind_of(r.get("channel", "")) == "book"]
        if not offs:
            prev_manifest = man
            continue
        off = statistics.median(offs)
        t0 = int(wire[0]["receive_ts_ns"])
        hour = t0 // 3_600_000_000_000
        # the rotation
        first_proc = next((int(r["receive_ts_ns"]) for r in wire[1:] if kind_of(r.get("channel", "")) != "book"), None)
        row = {"part": part.name, "t0": t0}
        if first_proc is not None:
            P[("close_total_ms", hour)].add((first_proc - t0) / 1e6); row["close_total_ms"] = (first_proc - t0) / 1e6
        if prev_manifest is not None:
            P[("close_pre_ms", hour)].add((prev_manifest["closed_ts_ns"] - t0) / 1e6)
            last = (prev_manifest.get("raw_manifest") or {}).get("last_receive_ts_ns")
            if last:
                P[("literal_gap_ms", hour)].add((t0 - last) / 1e6)
        part_rows.append(row)
        # frames
        last_proc = None
        pending = []                       # (venue, hour, window, arrival_ns, lower_ms)
        for r in wire:
            v, ch = r.get("venue"), r.get("channel", "")
            k = kind_of(ch)
            rx = int(r["receive_ts_ns"])
            h = rx // 3_600_000_000_000
            frames[(v, h)] += 1
            mono = r.get("receive_mono_ns")
            if k == "book":
                if not mono:
                    continue
                arr = int(mono) + off
                lower = max(0.0, (last_proc - arr) / 1e6) if last_proc is not None else 0.0
                pending.append((v, h, "rotation" if arr - t0 < WINDOW_NS else "steady", arr, lower))
                continue
            # a processing-stamped row closes the bracket of every pending book frame
            for pv, ph, pw, parr, plo in pending:
                R[("book_lower_ms", pv, ph, pw)].add(plo)
                R[("book_upper_ms", pv, ph, pw)].add((rx - parr) / 1e6)
            pending = []
            last_proc = rx
            if k == "trade" and mono:
                arr = int(mono) + off
                d = (rx - arr) / 1e6
                w = "rotation" if rx - t0 < WINDOW_NS else "steady"
                R[("trade_ms", v, h, w)].add(d)
                if w == "steady" and d > 100:
                    top_trade.append((round(d, 1), v, rx // 1_000_000_000))
                    if len(top_trade) > 400:
                        top_trade = sorted(top_trade, reverse=True)[:40]
        prev_manifest = man
    hours = sorted({k[2] for k in R} | {k[1] for k in P})
    res = {"session": str(session), "parts_read": len(parts), "method": __doc__.split("\n\n")[0],
           "per_part_by_hour": {m: {str(h): P[(m, h)].out() for h in hours if (m, h) in P} for m in ("close_total_ms", "close_pre_ms", "literal_gap_ms")},
           "per_part_all": {m: _merge([P[k] for k in P if k[0] == m]) for m in ("close_total_ms", "close_pre_ms", "literal_gap_ms")},
           "frames": {}, "frames_per_s_by_hour": {}, "top_steady_trade_delays": sorted(top_trade, reverse=True)[:40], "parts": part_rows}
    for (m, v, h, w), r in R.items():
        res["frames"].setdefault(m, {}).setdefault(v, {}).setdefault(w, {})[str(h)] = r.out()
    for m, byv in res["frames"].items():
        for v, byw in byv.items():
            for w in list(byw):
                byw[w]["all_hours"] = _merge([R[(m, v, int(h), w)] for h in byw[w] if h != "all_hours"])
    for (v, h), n in frames.items():
        res["frames_per_s_by_hour"].setdefault(str(h), {})[v] = round(n / 3600.0, 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps(res["per_part_all"]))


def _merge(rs):
    """All hours together: exact counts and max; percentiles from the kept samples, each weighted by its own thinning factor."""
    rs = [r for r in rs if r.n]
    if not rs:
        return {"n": 0}
    pairs = sorted((x, r.k) for r in rs for x in r.v)
    total = sum(w for _, w in pairs)

    def q(p):
        acc, target = 0, p * total
        for x, w in pairs:
            acc += w
            if acc > target:
                return round(x, 3)
        return round(pairs[-1][0], 3)
    over = {t: sum(r.over[t] for r in rs) for t in (5, 100, 500)}
    return {"n": sum(r.n for r in rs), "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": round(max(r.mx for r in rs), 3), **{f"over_{t}ms": c for t, c in over.items()}}


if __name__ == "__main__":
    main()
