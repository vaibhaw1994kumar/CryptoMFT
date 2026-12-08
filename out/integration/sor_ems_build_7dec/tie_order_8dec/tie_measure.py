"""Read-only measurement (8 Dec, user: "market ticks and fill responses can be at the same time, which will affect hedging").
For each hedge decision of a finished run (HEDGE_CHAIN_OPENED ts_ns, a sell hedge on Binance), against the recorded Binance book rebuilt from the canonical deltas:
  - the nearest Binance book event in receive time: exact ties, and within 0.1 / 1 / 5 ms (before, after);
  - the Binance best bid just before the decision time vs just after the last Binance event within +1 ms / +5 ms: the touch move a different ordering would have shown (bps, + = better for a sell);
  - over the run's hour, Bybit prints whose receive_ts equals some Binance event's receive_ts exactly (the cross-venue tie rule by venue name decides their order).
Usage: python tie_measure.py <recording dir> <run dir> <out.json>"""
import bisect, gzip, json, os, statistics, sys

rec, run, out = sys.argv[1:4]
hed = sorted(int(json.loads(l)["ts_ns"]) for l in gzip.open(os.path.join(run, "session_safety_events.jsonl.gz"), "rt") if '"HEDGE_CHAIN_OPENED"' in l)
t0, t1 = hed[0] - 60 * 10**9, hed[-1] + 10 * 10**9
bids, asks = {}, {}
ev_t, ev_bid = [], []            # Binance event receive times in the hour and the best bid after each
bybit_trades, binance_all = [], set()
parts = sorted(p for p in os.listdir(rec) if p.startswith("part-"))
done = False
for p in parts:
    f = os.path.join(rec, p, "canonical.jsonl.gz")
    if not os.path.exists(f):
        continue
    with gzip.open(f, "rt") as fh:
        for line in fh:
            if '"BINANCE"' not in line:
                continue
            r = json.loads(line)
            if r.get("venue") != "BINANCE":
                continue
            rt = int(r["receive_ts_ns"])
            if r["event_type"] == "BOOK_SNAPSHOT":
                bids, asks = {}, {}
            for side, book in (("bids", bids), ("asks", asks)):
                for lv in r.get(side) or ():
                    q = float(lv["quantity"]); px = float(lv["price"])
                    if q == 0:
                        book.pop(px, None)
                    else:
                        book[px] = q
            if t0 <= rt <= t1:
                ev_t.append(rt); ev_bid.append(max(bids) if bids else None); binance_all.add(rt)
            if rt > t1:
                done = True
                break
    tf = os.path.join(rec, p, "trades.jsonl.gz")
    if os.path.exists(tf):
        with gzip.open(tf, "rt") as fh:
            for line in fh:
                r = json.loads(line)
                rt = int(r["receive_ts_ns"])
                if t0 <= rt <= t1:
                    if r.get("venue") == "BYBIT":
                        bybit_trades.append(rt)
                    else:
                        binance_all.add(rt)
    if done:
        break
order = sorted(range(len(ev_t)), key=lambda i: ev_t[i]); ev_t = [ev_t[i] for i in order]; ev_bid = [ev_bid[i] for i in order]


def bid_at(t, inclusive):
    i = bisect.bisect_right(ev_t, t) if inclusive else bisect.bisect_left(ev_t, t)
    return ev_bid[i - 1] if i > 0 else None


ties, near = 0, {100_000: 0, 1_000_000: 0, 5_000_000: 0}
gaps, moves1, moves5 = [], [], []
for t in hed:
    i = bisect.bisect_left(ev_t, t)
    if i < len(ev_t) and ev_t[i] == t:
        ties += 1
    cand = [abs(ev_t[j] - t) for j in (i - 1, i) if 0 <= j < len(ev_t)]
    g = min(cand) if cand else None
    gaps.append(g)
    for w in near:
        if g is not None and g <= w:
            near[w] += 1
    b0 = bid_at(t, inclusive=False)                   # the book strictly before t (the hedge processed before any tick at t)
    for w, acc in ((1_000_000, moves1), (5_000_000, moves5)):
        b1 = bid_at(t + w, inclusive=True)            # after every tick up to t + w
        if b0 and b1:
            acc.append((b1 - b0) / b0 * 1e4)
q = lambda v, p: sorted(v)[min(len(v) - 1, int(len(v) * p))] if v else None
nz = lambda v: [x for x in v if x != 0]
by_ties = sum(1 for t in bybit_trades if t in binance_all)
res = {"label": "read-only measurement; EXPLORATORY; recorded host receive times (ns)", "run": run, "hedge_decisions": len(hed),
       "binance_book_events_in_window": len(ev_t), "exact_ties_with_a_binance_book_event": ties,
       "within": {f"{w / 1e6:g}_ms": n for w, n in near.items()},
       "gap_to_nearest_binance_book_event_ms": {"p5": q(gaps, .05) / 1e6, "p50": q(gaps, .5) / 1e6, "p95": q(gaps, .95) / 1e6},
       "best_bid_move_bps_before_t_to_after_t_plus_1ms": {"n": len(moves1), "nonzero": len(nz(moves1)), "mean": statistics.mean(moves1) if moves1 else None,
                                                          "p5": q(moves1, .05), "p95": q(moves1, .95), "mean_abs_nonzero": statistics.mean(abs(x) for x in nz(moves1)) if nz(moves1) else 0},
       "best_bid_move_bps_before_t_to_after_t_plus_5ms": {"n": len(moves5), "nonzero": len(nz(moves5)), "mean": statistics.mean(moves5) if moves5 else None,
                                                          "p5": q(moves5, .05), "p95": q(moves5, .95), "mean_abs_nonzero": statistics.mean(abs(x) for x in nz(moves5)) if nz(moves5) else 0},
       "bybit_prints_in_window": len(bybit_trades), "bybit_prints_tied_exactly_with_a_binance_event": by_ties}
json.dump(res, open(out, "w"), indent=1); print(json.dumps(res, indent=1))
