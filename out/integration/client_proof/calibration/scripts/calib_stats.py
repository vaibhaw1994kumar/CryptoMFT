"""Client proof STEP 6 (owner 3 Dec): calibration statistics from a RECORDED live session (read-only; writes one small JSON of aggregates).

Per venue: feed latency (receive - exchange time; includes the venue's clock offset), gaps between book messages, spread, touch size, depth within 2 / 5 / 15 bps,
the VWAP walk for 1 / 25 / 100 / 300 SOL against the visible book, book snapshots (resyncs), trade arrival (rate, size, 60 s volume), funding and mark data; across
venues: the mid basis at common seconds. Books are rebuilt from the recorded snapshots and deltas with a plain price -> size map (a delta sets a level's size, size 0
removes it; a snapshot replaces both sides). Sequence gaps are NOT repaired here: a crossed book is counted and its sample skipped.
usage: nice -n 10 python3 -I -B calib_stats.py SESSION_DIR LABEL OUT_JSON [--max-parts N] [--every-part K]
SESSION_DIR holds part-* folders with canonical / trades / derivatives .jsonl(.gz). Standard library only."""
import gzip
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

SIZES = (1.0, 25.0, 100.0, 300.0)
BANDS_BPS = (2.0, 5.0, 15.0)


def opener(p: Path):
    return gzip.open(p, "rt") if p.suffix == ".gz" else p.open()


def stream(part: Path, stem: str):
    for name in (f"{stem}.jsonl.gz", f"{stem}.jsonl"):
        f = part / name
        if f.exists():
            with opener(f) as fh:
                for line in fh:
                    if line.strip():
                        try:
                            yield json.loads(line)
                        except json.JSONDecodeError:
                            continue
            return


class Reservoir:
    """Keeps every value up to `cap`, then a deterministic 1-in-k thinning (enough for percentiles of millions of values)."""
    def __init__(self, cap=400_000):
        self.v, self.n, self.cap, self.k = [], 0, cap, 1
        self.s = self.s2 = 0.0
        self.mx = -math.inf

    def add(self, x):
        self.n += 1; self.s += x; self.s2 += x * x; self.mx = max(self.mx, x)
        if self.n % self.k == 0:
            self.v.append(x)
            if len(self.v) >= self.cap:
                self.v = self.v[::2]; self.k *= 2

    def summary(self, qs=(0.01, 0.1, 0.5, 0.9, 0.99, 0.999)):
        if not self.n:
            return {"n": 0}
        v = sorted(self.v)
        out = {"n": self.n, "mean": self.s / self.n, "std": math.sqrt(max(0.0, self.s2 / self.n - (self.s / self.n) ** 2)), "max": self.mx}
        for q in qs:
            out[f"p{q * 100:g}"] = v[min(len(v) - 1, int(q * len(v)))]
        return out


def walk(levels, size):
    """VWAP of `size` against sorted (price, qty) levels, or None when the visible book is short."""
    left, cost = size, 0.0
    for p, q in levels:
        take = min(left, q); cost += take * p; left -= take
        if left <= 1e-12:
            return cost / size
    return None


def main():
    args = sys.argv[1:]
    session, label, out = Path(args[0]), args[1], Path(args[2])
    max_parts = int(args[args.index("--max-parts") + 1]) if "--max-parts" in args else None
    every = int(args[args.index("--every-part") + 1]) if "--every-part" in args else 1
    parts = sorted(p for p in session.rglob("part-*") if p.is_dir())
    parts = parts[::every][:max_parts] if max_parts else parts[::every]

    books = defaultdict(lambda: {"b": {}, "a": {}})
    R = defaultdict(Reservoir)
    C = defaultdict(int)
    last_rx = {}
    last_sec = {}
    mids = defaultdict(dict)            # second -> venue -> (mid, exchange ts)
    first_ts, last_ts = {}, {}
    fund = defaultdict(lambda: defaultdict(int))
    trade_min = defaultdict(lambda: defaultdict(float))
    trade_min_n = defaultdict(lambda: defaultdict(int))

    for part in parts:
        for e in stream(part, "canonical"):
            v, et = e.get("venue"), e.get("event_type")
            ex, rx = e.get("exchange_ts_ns"), e.get("receive_ts_ns")
            if v is None or et not in ("BOOK_SNAPSHOT", "BOOK_DELTA"):
                continue
            C[(v, et)] += 1
            if ex and rx:
                R[(v, "book_latency_ms")].add((rx - ex) / 1e6)
                first_ts.setdefault(v, ex); last_ts[v] = ex
            if rx:
                if v in last_rx:
                    R[(v, "book_gap_ms")].add((rx - last_rx[v]) / 1e6)
                last_rx[v] = rx
            bk = books[v]
            if et == "BOOK_SNAPSHOT":
                bk["b"], bk["a"] = {}, {}
            for side, key in (("b", "bids"), ("a", "asks")):
                for lv in e.get(key) or ():
                    p, q = float(lv["price"]), float(lv["quantity"])
                    if q <= 0:
                        bk[side].pop(p, None)
                    else:
                        bk[side][p] = q
            if not ex:
                continue
            sec = ex // 1_000_000_000
            if last_sec.get(v) == sec:
                continue
            last_sec[v] = sec
            if not bk["b"] or not bk["a"]:
                C[(v, "sample_one_sided")] += 1; continue
            bb, ba = max(bk["b"]), min(bk["a"])
            if bb >= ba:
                C[(v, "sample_crossed")] += 1; continue
            C[(v, "samples")] += 1
            mid = (bb + ba) / 2
            mids[sec][v] = mid
            R[(v, "spread_bps")].add((ba - bb) / mid * 1e4)
            R[(v, "touch_bid_qty")].add(bk["b"][bb]); R[(v, "touch_ask_qty")].add(bk["a"][ba])
            asks = sorted(bk["a"].items()); bids = sorted(bk["b"].items(), reverse=True)
            R[(v, "levels_bid")].add(len(bids)); R[(v, "levels_ask")].add(len(asks))
            for bps in BANDS_BPS:
                R[(v, f"depth_ask_within_{bps:g}bps")].add(sum(q for p, q in asks if p <= ba * (1 + bps / 1e4)))
                R[(v, f"depth_bid_within_{bps:g}bps")].add(sum(q for p, q in bids if p >= bb * (1 - bps / 1e4)))
            for s in SIZES:
                wa, wb = walk(asks, s), walk(bids, s)
                if wa is None:
                    C[(v, f"walk_buy_{s:g}_short")] += 1
                else:
                    R[(v, f"walk_buy_{s:g}_bps")].add((wa - ba) / ba * 1e4)
                if wb is None:
                    C[(v, f"walk_sell_{s:g}_short")] += 1
                else:
                    R[(v, f"walk_sell_{s:g}_bps")].add((bb - wb) / bb * 1e4)
        for t in stream(part, "trades"):
            v, ex, rx = t.get("venue"), t.get("exchange_ts_ns"), t.get("receive_ts_ns")
            if v is None:
                continue
            C[(v, "trades")] += 1
            q = float(t.get("quantity") or 0); p = float(t.get("price") or 0)
            R[(v, "trade_qty")].add(q)
            if ex and rx:
                R[(v, "trade_latency_ms")].add((rx - ex) / 1e6)
                m = ex // 60_000_000_000
                trade_min[v][m] += q; trade_min_n[v][m] += 1
        for d in stream(part, "derivatives"):
            v = d.get("venue")
            if v is None:
                continue
            C[(v, "derivative_rows")] += 1
            fr = d.get("funding_rate")
            if fr not in (None, ""):
                R[(v, "funding_rate_bps")].add(float(fr) * 1e4)
                fund[v][str(fr)] += 1
            mk, ix = d.get("mark_price"), d.get("index_price")
            if mk not in (None, "") and ix not in (None, ""):
                R[(v, "mark_minus_index_bps")].add((float(mk) - float(ix)) / float(ix) * 1e4)
            nf = d.get("next_funding_ts_ns")
            if nf:
                fund[v]["next_funding_" + str(int(nf) // 1_000_000_000)] += 1
            if d.get("funding_interval_hours") not in (None, ""):
                fund[v]["interval_h_" + str(d["funding_interval_hours"])] += 1

    venues = sorted({k[0] for k in R} | {k[0] for k in C})
    basis = defaultdict(Reservoir)
    for sec, mv in mids.items():
        vs = sorted(mv)
        for i in range(len(vs)):
            for j in range(i + 1, len(vs)):
                a, b = vs[i], vs[j]
                basis[f"{a}-{b}"].add((mv[a] - mv[b]) / ((mv[a] + mv[b]) / 2) * 1e4)
    res = {"label": label, "session": str(session), "parts_read": len(parts), "every_part": every, "venues": {}, "basis_bps": {k: r.summary() for k, r in basis.items()},
           "method": __doc__.split("\n\n")[0]}
    for v in venues:
        row = {k[1]: r.summary() for k, r in R.items() if k[0] == v}
        row["counts"] = {k[1]: n for k, n in C.items() if k[0] == v}
        row["hours_covered"] = (last_ts.get(v, 0) - first_ts.get(v, 0)) / 3.6e12 if v in first_ts else None
        tm = trade_min[v]
        if tm:
            vols = sorted(tm.values()); ns = sorted(trade_min_n[v].values())
            row["trade_volume_per_min"] = {"minutes": len(vols), "p10": vols[len(vols) // 10], "p50": vols[len(vols) // 2], "p90": vols[9 * len(vols) // 10]}
            row["trades_per_min"] = {"p10": ns[len(ns) // 10], "p50": ns[len(ns) // 2], "p90": ns[9 * len(ns) // 10]}
        f = fund.get(v)
        if f:
            rates = {k: n for k, n in f.items() if not k.startswith(("next_funding_", "interval_h_"))}
            row["funding"] = {"distinct_rates": len(rates), "intervals_h": {k[11:]: n for k, n in f.items() if k.startswith("interval_h_")},
                              "next_funding_times_utc_s": sorted(int(k[13:]) for k in f if k.startswith("next_funding_"))[:12]}
        res["venues"][v] = row
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({v: {"samples": res["venues"][v]["counts"].get("samples"), "hours": res["venues"][v]["hours_covered"]} for v in venues}))


if __name__ == "__main__":
    main()
