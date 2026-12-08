"""Read-only measurement (8 Dec, user: "market ticks and fill responses can be at the same time, which will affect hedging").
For each hedge decision of a finished run (HEDGE_CHAIN_OPENED ts_ns, a sell hedge on Binance), against the recorded Binance book rebuilt from the canonical deltas:
  - the nearest Binance book event in receive time: exact ties, and within 0.1 / 1 / 5 ms (before, after);
  - the Binance best bid just before the decision time vs just after the last Binance event within +1 ms / +5 ms: the touch move a different ordering would have shown (bps, + = better for a sell);
  - over the run's hour, Bybit prints whose receive_ts equals some Binance event's receive_ts exactly (the cross-venue tie rule by venue name decides their order).
Usage: python tie_measure.py <recording dir> <run dir> <out.json>"""
import bisect, gzip, json, os, statistics, sys


def rows(d, name):
    """A run file, plain or gzipped (queue_mac.sh gzips only files over 200 kB)."""
    p = os.path.join(d, name)
    return [json.loads(l) for l in (gzip.open(p + ".gz", "rt") if os.path.exists(p + ".gz") else open(p)) if l.strip()]


rec, run, out = sys.argv[1:4]
hed = sorted(int(r["ts_ns"]) for r in rows(run, "session_safety_events.jsonl") if r.get("event_type") == "HEDGE_CHAIN_OPENED")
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
# 8 Dec (user: "run the entry delay sensitivity at 1, 5 and 10 ms"): each Binance taker SELL order of the run (the hedges) against the recorded best bid just before it was SENT.
# slip_bps = (average fill price - that bid) / bid * 1e4: + = sold above the touch seen at send, - = paid for the move during the entry delay. Fill delay = SENT to the order's terminal time.
orders = rows(run, "session_orders.jsonl")
fills = rows(run, "session_fills.jsonl")
sent = {}
for f in fills:
    o = f.get("order") or {}
    for u in o.get("state_updates") or ():
        if u.get("state") == "SENT":
            sent.setdefault(o["order_id"], int(u["event_ts_ns"]))
hedge = [o for o in orders if o.get("venue") == "BINANCE" and o.get("side") == "SELL" and not o.get("post_only")]
slip, wslip, wq, delay, states = [], 0.0, 0.0, [], {}
move, walk, wmove, wwalk, wq2 = [], [], 0.0, 0.0, 0.0    # slip = touch move from send to the order's end + the fill against the touch at its end (depth walked, or price improvement)
for o in hedge:
    states[o.get("state")] = states.get(o.get("state"), 0) + 1
    t = sent.get(o["order_id"]); fq = float(o.get("filled_quantity") or 0)
    if t is None or fq <= 0:
        continue
    b0 = bid_at(t, inclusive=False)
    if not b0:
        continue
    s = (float(o["average_price"]) - b0) / b0 * 1e4
    slip.append(s); wslip += s * fq; wq += fq
    if o.get("terminal_ts_ns"):
        te = int(o["terminal_ts_ns"]); delay.append((te - t) / 1e6)
        b1 = bid_at(te, inclusive=True)               # the recorded touch when the order ended (the replay fills a taker at its arrival on the recorded book)
        if b1:
            mv = (b1 - b0) / b0 * 1e4; wk = (float(o["average_price"]) - b1) / b1 * 1e4
            move.append(mv); walk.append(wk); wmove += mv * fq; wwalk += wk * fq; wq2 += fq
res["hedge_orders_vs_recorded_bid_at_send"] = {
    "orders": len(hedge), "by_state": states, "filled_with_a_send_time": len(slip), "filled_base": wq,
    "split_touch_move_during_delay_bps_qty_weighted": wmove / wq2 if wq2 else None, "split_vs_touch_at_end_bps_qty_weighted": wwalk / wq2 if wq2 else None,
    "touch_moved_during_delay": sum(1 for x in move if abs(x) > 1e-9), "touch_moved_adverse": sum(1 for x in move if x < -1e-9),
    "slip_bps_mean": statistics.mean(slip) if slip else None, "slip_bps_qty_weighted": wslip / wq if wq else None,
    "slip_bps_p5": q(slip, .05), "slip_bps_p50": q(slip, .5), "slip_bps_p95": q(slip, .95),
    "share_below_bid_at_send": sum(1 for x in slip if x < -1e-9) / len(slip) if slip else None,
    "send_to_terminal_ms_p50": q(delay, .5), "send_to_terminal_ms_p95": q(delay, .95)}
json.dump(res, open(out, "w"), indent=1); print(json.dumps(res, indent=1))
