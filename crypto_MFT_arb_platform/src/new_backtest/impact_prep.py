"""Impact-fit inputs: per window, each venue's mid and the depth within k bps of the touch on a 100 ms grid, and every print. READ ONLY on its sources (never writes data/).

Moved on 1 Dec 2026 (owner-approved) from out/integration/cost/impact_prep.py; the original is kept unchanged in discarded/v1.18/out_integration_cost/.
Part C (order 30 Nov, C2) adds, with --validity only, a book-validity code and the book's age at every grid point (audit K-7: the sampler used to require only two non-empty sides).
Without --validity the arrays are exactly the 14 Nov ones; with it they are the same arrays plus <venue>_vcode and <venue>_age (nothing is dropped here: the fit drops, and counts).

usage: python -m new_backtest.impact_prep march ROOT DAY OUT_NPZ [--start-s S --end-s E] [--validity]
         ROOT: a Tardis-layout root (data/, or the 14 Nov slices out/queue_v2/slices_mar2024). --start-s/--end-s: seconds after the day's 00:00 UTC (events at or after the end are not read).
         Bybit: the book from its events (hybrid deltas, 500-level snapshots kept to 200 levels). Binance March: best bid/ask only, so no depth (D is NaN).
         March D_k is read over every level the book holds (as the 14 Nov March grids were); the capture path reads the best 80 (as the 14 Nov capture grid was).
       python -m new_backtest.impact_prep capture SESSION_DIR OUT_NPZ [--validity]     (a recorded live session, both venues L2, through the replay's view books)"""
from __future__ import annotations

import argparse
import time
from array import array
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

GRID, KS = 0.1, (2.0, 5.0, 10.0)
DEPTH_LEVELS = 80                      # the capture path reads the best 80 levels (16:54 14 Nov; 10 bps is about 10 levels at a 0.01 tick, as on the 29 Oct capture)
MARCH_DEPTH_LEVELS = None              # March 2024: EVERY level the book holds (its 200-level cap). Proven 1 Dec: the 14 Nov March grids equal this on every grid point, and the
                                       # 80-level cap would truncate D_10 there (0.001 tick: 10 bps is about 130 ticks; only 24% of runs complete at 80 levels)

# Validity code bits (0 = valid). Part C, C2.
ONE_SIDED = 1                          # a side is empty (the 14 Nov sampler's only check: such points were never sampled)
CROSSED = 2                            # best bid >= best ask at the grid time
STALE = 4                              # no book update for more than max_age_s (default 1 s, as T1's age gate)
RECOVERING = 8                         # the book is in a sequence-gap recovery (only feeds that carry update ids; the March files carry none)
DEPTH_INCOMPLETE = 16                  # the levels read end inside the band of the largest k on either side: D_k is a lower bound
MAX_AGE_S, BAND_BPS = 1.0, max(KS)


def _n(book, side, n_levels):
    return max(len(book._bids) if side.startswith("b") else len(book._asks), 1) if n_levels is None else n_levels


def depth_all(book, side, n_levels=DEPTH_LEVELS):
    """The size within each k of KS bps of the touch, from the best n_levels levels (None = every level held)."""
    lv = book.levels(side, _n(book, side, n_levels))
    if not lv:
        return [float("nan")] * len(KS)
    touch = lv[0][0]
    out = []
    for k in KS:
        lim = touch * (1 + k / 1e4) if side == "ask" else touch * (1 - k / 1e4)
        out.append(sum(sz for p, sz in lv if (p <= lim if side == "ask" else p >= lim)))
    return out


def reach_bps(book, side, n_levels=DEPTH_LEVELS):
    """How far, in bps of the touch, the best n_levels of a side reach (the distance from the touch to the last level read); D_k is complete only for k below it. NaN on an empty side."""
    lv = book.levels(side, _n(book, side, n_levels))
    if not lv:
        return float("nan")
    return abs(lv[-1][0] - lv[0][0]) / lv[0][0] * 1e4


def depth_held(book, side):
    """D_k for each k of KS over EVERY level the book holds (up to its 200-level cap): equal to depth_all for March (C2 diagnostic)."""
    return depth_all(book, side, None)


def band_complete(book, side, band_bps=BAND_BPS, n_levels=DEPTH_LEVELS):
    """True when the levels read reach past the band (so the size inside it is all there); False when they end inside it (the 80-level cap or the captured depth ran out)."""
    lv = book.levels(side, _n(book, side, n_levels))
    if not lv:
        return False
    touch, last = lv[0][0], lv[-1][0]
    return last > touch * (1 + band_bps / 1e4) if side.startswith("a") else last < touch * (1 - band_bps / 1e4)


def validity_code(book, now, max_age_s=MAX_AGE_S, band_bps=BAND_BPS, depth=True, n_levels=DEPTH_LEVELS):
    """The validity code of an L2 book (crypto_stat_arb.simulation.order_book.OrderBook) at time `now`. depth=False: a top-of-book-only feed, the band is not judged."""
    code = 0
    if not book.ready:
        return ONE_SIDED
    if book.is_crossed():
        code |= CROSSED
    if book.age_s(now) > max_age_s:
        code |= STALE
    if getattr(book, "state", "valid") in ("invalid", "recovering"):
        code |= RECOVERING
    if depth and not (band_complete(book, "bid", band_bps, n_levels) and band_complete(book, "ask", band_bps, n_levels)):
        code |= DEPTH_INCOMPLETE
    return code


def bbo_validity_code(bid, ask, last_ts, now, max_age_s=MAX_AGE_S):
    """The validity code of a best-bid/ask-only feed (Binance March 2024)."""
    if not (bid > 0 and ask > 0):
        return ONE_SIDED
    code = CROSSED if bid >= ask else 0
    if last_ts is None or now - last_ts > max_age_s:
        code |= STALE
    return code


def _ks_row(row):
    """One grid point's depth row (len(KS) values), checked, for Sampler's flat arrays (N6, 11 Dec)."""
    if len(row) != len(KS):
        raise ValueError(f"a depth row needs {len(KS)} values, got {len(row)}")
    return row


def _np1(a):
    """Sampler's array.array as numpy, as np.array of the former list gave: float64 / int64, and an empty one as an empty float64 array (N6, 11 Dec)."""
    return np.array(a) if len(a) else np.array([])


class Sampler:
    """The 100 ms grid: at each grid time the last book state before the event that crossed it. A grid point is kept only when both sides are non-empty (14 Nov); with `validity` the
    point also carries its validity code and the book's age. With `touch` (Part C2, 2 Dec; opt-in, so the default arrays are unchanged) each kept point also carries the best bid and ask,
    for the spread at a run's start."""

    def __init__(self, validity=False, touch=False):
        # N6 (11 Dec): flat typed arrays (array.array), not lists of Python floats and of 3-float lists: a full day with validity held about 1.8 GB for 14 h (29 Oct), more than the
        # Singapore host's free memory for a 24 h day. Same values and dtypes out of arrays(); the depth rows are stored flat and reshaped there, as before.
        self.t, self.mid, self.dbid, self.dask = array("d"), array("d"), array("d"), array("d")
        self.tr_t, self.tr_p, self.tr_v, self.tr_s, self.tr_xt = array("d"), array("d"), array("d"), [], array("d")      # tr_s stays a list: the sign's type is the caller's (prep_march)
        self.nxt = None
        self.validity = validity
        self.vcode, self.age = array("q"), array("d")
        self.extra = {k: array("d") for k in ("reach_bid", "reach_ask", "reach_held_bid", "reach_held_ask", "dbid_held", "dask_held")}
        self.touch, self.bid, self.ask = touch, [], []                    # March only, as before

    def tick(self, ts, book_ready, mid, bid_d, ask_d, vcode=None, age=None, extra=None, touch=None):
        if self.nxt is None:
            self.nxt = ts
        while ts >= self.nxt:
            if book_ready:
                self.t.append(self.nxt); self.mid.append(mid()); self.dbid.extend(_ks_row(bid_d())); self.dask.extend(_ks_row(ask_d()))
                if self.validity:
                    self.vcode.append(vcode(self.nxt)); self.age.append(age(self.nxt))
                    ex = extra() if extra is not None else {}
                    for k in self.extra:
                        if k.startswith("d"):
                            self.extra[k].extend(_ks_row(ex.get(k, [float("nan")] * len(KS))))
                        else:
                            self.extra[k].append(ex.get(k, float("nan")))
                if self.touch:
                    bb, ba = touch() if touch is not None else (float("nan"), float("nan"))
                    self.bid.append(bb); self.ask.append(ba)
            self.nxt += GRID

    def arrays(self):
        out = dict(t=_np1(self.t), mid=_np1(self.mid), dbid=_np1(self.dbid).reshape(-1, len(KS)), dask=_np1(self.dask).reshape(-1, len(KS)),
                   tr_t=_np1(self.tr_t), tr_xt=_np1(self.tr_xt if self.tr_xt else self.tr_t), tr_p=_np1(self.tr_p), tr_v=_np1(self.tr_v), tr_s=_np1(self.tr_s))
        if self.validity:
            out["vcode"] = np.array(self.vcode, dtype=np.uint8)
            out["age"] = np.array(self.age, dtype=float)
            for k, vals in self.extra.items():
                out[k] = np.array(vals, dtype=float).reshape(-1, len(KS)) if k.startswith("d") else np.array(vals, dtype=float)
        if self.touch:
            out["bid"] = np.array(self.bid, dtype=float)
            out["ask"] = np.array(self.ask, dtype=float)
        return out


def book_extra(book, n_levels=DEPTH_LEVELS):
    """The C2 diagnostics of an L2 book at a grid point: each side's reach in bps (the levels D is read from, and every level held) and D_k over every level held."""
    return {"reach_bid": reach_bps(book, "bid", n_levels), "reach_ask": reach_bps(book, "ask", n_levels),
            "reach_held_bid": reach_bps(book, "bid", max(len(book._bids), 1)), "reach_held_ask": reach_bps(book, "ask", max(len(book._asks), 1)),
            "dbid_held": depth_held(book, "bid"), "dask_held": depth_held(book, "ask")}


def prep_march(root, day, out_npz=None, start_s=None, end_s=None, validity=False, log=print, depth_levels=MARCH_DEPTH_LEVELS, touch=False):
    """One March 2024 window of both venues. start_s / end_s: seconds after the day's 00:00 UTC (None = the whole day). Returns {venue: arrays}; written to out_npz (a NEW file) when given.
    touch (Part C2): also the best bid and ask at each grid point (Bybit: the L2 book's touch; Binance: its best bid/ask feed); every other array is the same as without it."""
    from new_backtest.event_loader import BOOK, DELTA, TRADE, delta_fields, iter_venue_events, snapshot_levels, trade_fields
    from new_backtest.order_book import OrderBook
    t0 = time.time()
    midnight = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    lo = None if start_s is None else midnight + start_s
    hi = None if end_s is None else midnight + end_s
    res, stats = {}, {}
    for venue in ("bybit", "binance"):
        S = Sampler(validity, touch)
        book = OrderBook(venue, "SOLUSDT", "hybrid" if venue == "bybit" else "absolute")
        bbo = {"bid": 0.0, "ask": 0.0, "ts": None}
        n = 0
        for ev in iter_venue_events(root, venue, "SOLUSDT", day, day):
            ts = ev.exchange_ts
            if hi is not None and ts >= hi:
                break
            if lo is None or ts >= lo:                       # the grid starts at the first event of the window, as the 14 Nov slices did
                if venue == "bybit":
                    S.tick(ts, book.ready, lambda: book.mid, lambda: depth_all(book, "bid", depth_levels), lambda: depth_all(book, "ask", depth_levels),
                           lambda now: validity_code(book, now, n_levels=depth_levels), lambda now: book.age_s(now), lambda: book_extra(book, depth_levels), lambda: (book.best_bid, book.best_ask))
                else:
                    S.tick(ts, bbo["bid"] > 0 and bbo["ask"] > 0, lambda: 0.5 * (bbo["bid"] + bbo["ask"]), lambda: [float("nan")] * len(KS), lambda: [float("nan")] * len(KS),
                           lambda now: bbo_validity_code(bbo["bid"], bbo["ask"], bbo["ts"], now), lambda now: (now - bbo["ts"]) if bbo["ts"] is not None else float("inf"),
                           None, lambda: (bbo["bid"], bbo["ask"]))
            if ev.kind == BOOK:
                if venue == "bybit":
                    b, a = snapshot_levels(ev.payload)
                    if b and a:
                        book.apply_snapshot(b, a, ts)
                else:
                    p = ev.payload
                    bbo["bid"], bbo["ask"], bbo["ts"] = float(p.get("best_bid") or 0.0), float(p.get("best_ask") or 0.0), ts
            elif ev.kind == DELTA and venue == "bybit":
                side, price, vol, et = delta_fields(ev.payload)
                book.apply_delta(side, price, vol, et, ts)
            elif ev.kind == TRADE and (lo is None or ts >= lo):
                p, v, s = trade_fields(ev.payload)
                S.tr_t.append(ts); S.tr_xt.append(ts); S.tr_p.append(p); S.tr_v.append(v); S.tr_s.append(s)
            n += 1
        res[venue] = S.arrays()
        stats[venue] = {"events_read": n, "grid_points": len(S.t), "prints": len(S.tr_t), "crossed_repairs_in_book": int(getattr(book, "crossed_events", 0)) if venue == "bybit" else None}
        log(venue, len(S.t), "grid points", len(S.tr_t), "prints", round(time.time() - t0), "s")
    if out_npz is not None:
        _save_new(out_npz, res)
    return res, stats


def prep_capture(session_dir, out_npz=None, validity=False, profile_name="perp_perp_maker_taker_v1_9", day="2026-10-29", log=print, observer=None):
    """A recorded live session (14 Nov: the 2026-10-29 capture), both venues L2, through the replay's float view books. NOTE: the 29 Oct recording's files changed on 27 Nov (memory: K3), so a
    re-run need not return the 14 Nov arrays; the 14 Nov npz is the pinned input.
    `observer` (Step 6, 7 Dec; None = nothing changes): called as observer(event, receive time in s, feed venue, the view books) for each event BEFORE it is applied to the books, so another
    reader of the recording (arrival_samples) uses this one walk instead of a second copy of it."""
    from crypto_stat_arb.derivatives import DerivativeTicker
    from crypto_stat_arb.models import EventType, TradeEvent
    from new_backtest.profiles import apply_profile, load_profile
    from new_backtest.session_replay import SessionReplay, dated_ticks, iter_recorded_events
    t0 = time.time()
    profile = load_profile(profile_name)
    cfg = apply_profile(profile, dataset="mar2024", data_root="", pair="SOLUSDT", start_date=day, end_date=day, output_dir="/tmp/x_ip")
    replay = SessionReplay(cfg, profile, ticks=dated_ticks(day), recorded=True)
    views = replay.views
    S = {v: Sampler(validity) for v in ("bybit", "binance")}
    fed = set(replay.names.values())
    n = skipped = 0
    for ev in iter_recorded_events(Path(session_dir)):
        if isinstance(ev, DerivativeTicker):
            continue
        if ev.venue not in fed:                                       # N6 (11 Dec): a three-venue recording's OKX events; skipped before the samplers tick (a two-venue recording has none)
            skipped += 1
            continue
        ts = ev.receive_ts_ns / 1e9
        for fv, smp in S.items():
            v = views[fv]
            smp.tick(ts, v.ready, lambda v=v: v.mid, lambda v=v: depth_all(v, "bid"), lambda v=v: depth_all(v, "ask"), lambda now, v=v: validity_code(v, now), lambda now, v=v: v.age_s(now),
                     lambda v=v: book_extra(v))
        fv = replay._feed_venue(ev.venue); view = views[fv]
        if observer is not None:
            observer(ev, ts, fv, views)
        if isinstance(ev, TradeEvent):
            p, q = float(ev.price), float(ev.quantity)
            if p > 0 and q > 0:
                sign = 1 if ev.aggressor_side == "BUY" else -1
                view.on_trade(p, q, sign, ts)
                S[fv].tr_t.append(ts); S[fv].tr_xt.append(ev.exchange_ts_ns / 1e9); S[fv].tr_p.append(p); S[fv].tr_v.append(q); S[fv].tr_s.append(sign)
        elif ev.event_type == EventType.BOOK_SNAPSHOT:
            b, a = [[float(lv.price), float(lv.quantity)] for lv in ev.bids], [[float(lv.price), float(lv.quantity)] for lv in ev.asks]
            if b and a:
                view.apply_snapshot(b, a, ts)
        elif ev.event_type == EventType.BOOK_DELTA:
            for side, lvs in (("bid", ev.bids), ("ask", ev.asks)):
                for lv in lvs:
                    view.apply_delta(side, float(lv.price), float(lv.quantity), "modify", ts)
            view.end_message()
        n += 1
        if n % 1_000_000 == 0:
            log(n, "events", round(time.time() - t0), "s")
    if skipped:
        log("skipped_other_venue", skipped)
    res = {v: S[v].arrays() for v in S}
    if out_npz is not None:
        _save_new(out_npz, res)
    return res


ARRIVAL_TABLE_STATUS = "ARRIVAL_COST_FROM_RECORDED_BOOKS_ASSUMED_DELAY"        # never "FITTED": the loader reads such a file for its arrival rows only, so it can never set a cap


def arrival_samples(session_dir, sizes, delay_s, *, maker="bybit", hedge="binance", day="2026-10-29", profile_name="perp_perp_maker_taker_v1_9", n_levels=50, log=print, reject_rule=None,
                    regimes=False, features=False, rows=None, regime_cuts=None, depth_caps_bps=(), survival=False):
    """Step 6 (build instructions of 7 Dec; owner 7 Dec: "Yes, add it"): arrival-cost samples for the hedge-cost table (ems/layer.fit_dynamic_cap_table(arrival=)), from the RECORDED books and
    prints only, never from simulated fills.
    One decision per public print on the `maker` venue: a taker SELL there is a resting BUY filled, so the hedge SELLS on the `hedge` venue (sgn +1, its bids); a taker BUY is the mirror (sgn -1,
    its asks). Prints of one side received at the same instant are one taker order and count once.
    H2 = the hedge venue's VWAP for the size on the side the hedge hits (metrics._vwap_levels, the cost chain's own helper, over the best `n_levels`), at the print's receive time. H3 = the same
    `delay_s` later, from the book as it stood then. Sample = sgn x (H2 - H3) / P x 10,000, P the print's price: metrics' routing_drift_bps, the term the calibration compares the table with.
    + = against us; the sign is kept. A sample is kept only when the hedge book is valid at both moments (validity_code, the book-state bits) and can fill the size at both; every other case
    is counted by its reason and never filled in. Limits: every public print stands for a maker fill; the regime is "all".
    `delay_s` is one number, or (owner 7 Dec: "Fit the table at the replay's measured delay distribution") a list of delays, e.g. replay_arrival_delays of a replay's cost chain: the k-th queued
    decision waits delays[k mod n], so each delay is used equally often and nothing is drawn at random. A decision's delay does not depend on the market at that moment. Arrivals settle in
    time order (a heap), so a short delay is not held behind a long one; a list of one gives the samples of that one number.
    `reject_rule` (owner 7 Dec: "Also fit a table conditioned on rejections"): {slack_bps, max_slip_bps, retry_limit, backoff_s, tick}, the hedge rule of a profile (cap size_aware, vol term 0).
    Each decision and size then follows that rule on the recorded book: the cap at the decision (ems/layer.hedge_cap_size_aware, the OMS's own copy), the IOC at its arrival, and when the
    hedge book cannot fill the whole size inside the cap, a retry sent backoff_s after that arrival with the cap re-taken from the book then, at most retry_limit times. Every send waits the
    next delay of the list. The sample is taken at the arrival of the send that fills and kept under "all" and under "hedge_send:first_fill" or "hedge_send:after_reject"; a hedge still
    rejected after the last retry gives no sample (counted). A partial fill inside the cap counts as a rejection of the whole size (the replay keeps the filled part).
    Returns ({(HEDGE VENUE, size, "all"): [bps, ...]}, counts): the first is the `arrival` argument of the fit; counts also carries last_ts, the receive time of the last event read.
    `regimes` (build instructions of 7 Dec, Step 5b, gap closed 8 Dec): also the cells (HEDGE VENUE, size, "<dimension>:<bucket>") for each metrics.REGIME_DIMS dimension. The regime of a sample is
    the one of its DECISION second: the maker venue's book sampled once a second as the replay's lifecycle report does (metrics.regime_sample: |mid change| bps, spread bps, touch sizes), bucketed
    by the terciles of this day's seconds (metrics.tercile_cuts); counts["regime_boundaries"] carries those cuts so a run can bucket its own decisions the same way.
    `features` (owner 10 Dec, "Yes, build them"; plan Tier 2): also the cells (HEDGE VENUE, size, "<feature>:<bucket>") of metrics.ARRIVAL_FEATURES at the DECISION: the size over the hedge
    book's depth inside the size_aware cap (needs `reject_rule`, the only path with a cap; without it that feature is unbucketed and counted), the hedge book's age, the UTC hour block.
    The buckets are the plan's fixed starting buckets (ASSUMED).
    N3 opt-ins (10 Dec; with none of them every output is as before):
    `rows` a list: one tuple per settled decision of the plain path (refused with `reject_rule`), columns in counts["rows_columns"]: the decision's receive time, sgn, the delay it waited,
      its second, the sample of each size (NaN when that size was not fillable), and with `depth_caps_bps` / `survival` the depth columns below. With `regimes` counts also carries
      "regime_per_second" (second -> (volatility, spread, liquidity)), so a caller can bucket the rows with another day's cuts.
    `regime_cuts` {dimension: [c1, c2]}: use these cuts (a FIT day's) instead of the terciles of the walked day (which would bucket a SELECT day by its own terciles).
    `depth_caps_bps` (k, ...): per k the cap price touch x (1 -/+ k / 10,000) on the side the hedge consumes at the decision; the displayed depth inside it at the decision
      (core DisplayedDepthImpact.effective_depth_within_cap, survival 1), the survival-scaled depth (the same, at survival()["mean"]; NaN without survival) and the displayed depth at
      prices no worse than the SAME cap price at the arrival. 'L2 depth persistence' of the displayed book, not order survival.
    `survival`: a core VenueState(hedge, depth_quality on) fed with the hedge view book after every hedge BOOK event (the observer runs before an event is applied, so each state is fed
      when the next event of any venue arrives); its survival() of the consumed side at the decision goes into the row (mean, median, p10, n; NaN before its minimum samples)."""
    import heapq
    import math
    from decimal import Decimal
    from crypto_stat_arb.metrics import REGIME_DIMS, _vwap_levels, arrival_features, regime_bucket, regime_sample, tercile_cuts
    from crypto_stat_arb.models import TradeEvent
    sizes = [float(x) for x in sizes]
    delays = [float(x) for x in delay_s] if isinstance(delay_s, (list, tuple)) else [float(delay_s)]
    if not sizes or any(not x > 0 for x in sizes) or len(set(sizes)) != len(sizes):
        raise ValueError("sizes: one or more different sizes > 0")
    if not delays or any(not (x > 0 and math.isfinite(x)) for x in delays):
        raise ValueError("delay_s: one delay, or a list of one or more, each > 0")
    if maker == hedge:
        raise ValueError("maker and hedge must be different venues")
    caps = tuple(float(k) for k in depth_caps_bps)
    if rows is not None and reject_rule is not None:
        raise ValueError("rows: the plain path only (not with reject_rule)")
    if (caps or survival) and rows is None:
        raise ValueError("depth_caps_bps and survival write into rows: pass rows")
    if any(not k > 0 for k in caps):
        raise ValueError("depth_caps_bps: each cap > 0 bps")
    if caps:
        from crypto_stat_arb.simulation.impact import DisplayedDepthImpact
        depth_model = DisplayedDepthImpact()
    if survival:
        from crypto_stat_arb.models import EventType
        from crypto_stat_arb.simulation.venue_state import VenueState, VenueStateConfig
        vstate, book_pending = VenueState(hedge, VenueStateConfig(depth_quality=True)), [None]
    dec_of = {}                                                       # N3 rows: id(h2) -> (decision ts, cap prices, displayed depths, survival-scaled depths, survival summary)
    if rows is not None:
        counts_cols = (["ts", "sgn", "delay_s", "second"] + [f"bps_size_{x:g}" for x in sizes] + [f"dec_depth_cap_{k:g}" for k in caps]
                       + [f"dec_depth_surv_cap_{k:g}" for k in caps] + [f"arr_depth_cap_{k:g}" for k in caps] + (["surv_mean", "surv_median", "surv_p10", "surv_n"] if survival else []))
    if reject_rule is not None:
        from crypto_stat_arb.ems.layer import hedge_cap_size_aware
        rr = {k: reject_rule[k] for k in ("slack_bps", "max_slip_bps", "retry_limit", "backoff_s", "tick")}
        if not (rr["slack_bps"] >= 0 and rr["max_slip_bps"] >= 0 and rr["backoff_s"] >= 0 and rr["tick"] > 0) or isinstance(rr["retry_limit"], bool) or int(rr["retry_limit"]) != rr["retry_limit"] \
                or rr["retry_limit"] < 0:
            raise ValueError("reject_rule: slack_bps, max_slip_bps, backoff_s >= 0, tick > 0, retry_limit a whole number >= 0")
        tick = Decimal(str(rr["tick"]))

        def cap_for(lv, x, sgn):
            """The size_aware cap of a hedge of x on these levels (the OMS rule, vol term 0), or None when the levels cannot fill x."""
            room, deepest = x, None
            for p, q in lv:
                deepest, room = p, room - q
                if room <= 1e-12:
                    break
            if deepest is None or room > 1e-12:
                return None
            return hedge_cap_size_aware("sell" if sgn > 0 else "buy", Decimal(str(lv[0][0])), Decimal(str(deepest)), rr["slack_bps"], 0.0, rr["max_slip_bps"], tick)[0]
    key = {x: (hedge.upper(), format(Decimal(str(x)).normalize(), "f"), "all") for x in sizes}
    out = {k: [] for k in key.values()}
    if reject_rule is not None:
        cond = {x: {c: (k[0], k[1], f"hedge_send:{c}") for c in ("first_fill", "after_reject")} for x, k in key.items()}
        out.update({k: [] for d in cond.values() for k in d.values()})
    counts = dict.fromkeys(("decisions", "samples", "hedge_book_not_valid_at_decision", "size_not_fillable_at_decision", "hedge_book_not_valid_at_arrival", "size_not_fillable_at_arrival",
                            "no_data_after_the_decision"), 0)
    if rows is not None:
        counts["rows_columns"] = counts_cols
    if reject_rule is not None:
        counts.update(dict.fromkeys(("sends_rejected", "rejected_after_the_last_retry", "filled_after_a_rejection", "hedge_book_not_valid_at_a_retry", "size_not_fillable_at_a_retry"), 0))
    pending, last, queued = [], [None], [0]                          # pending: a heap of (due, queue number, sgn, price, h2[, (stage, attempt, cap)])
    secs = {k: [] for k in out}                                       # Step 5b regimes: the decision second of each sample, in step with out
    dsec_of, per_sec, reg = {}, {}, [None, None]                      # id(h2 of a decision) -> its second; second -> (volatility, spread, liquidity); [last second sampled, previous mid]
    feat_of, feats = {}, {k: [] for k in out}                         # 10 Dec features: id(h2) -> {key of a size: its buckets at the decision}; in step with out

    def keep(k, v, h2):
        out[k].append(v)
        secs.setdefault(k, []).append(dsec_of.get(id(h2)))
        feats.setdefault(k, []).append(feat_of.get(id(h2), {}).get(k))

    def push(due_base, item):
        k = queued[0]
        queued[0] += 1
        heapq.heappush(pending, (due_base + delays[k % len(delays)], k, *item))

    def settle_rule(hv, due, sgn, price, h2, stage, attempt, cap):
        (x, a), = h2.items()
        side = "bid" if sgn > 0 else "ask"
        if stage == "send":                                           # a retry leaves now, with its cap re-taken from the book as it stands
            if validity_code(hv, due, depth=False) != 0:
                counts["hedge_book_not_valid_at_a_retry"] += 1
                return
            new = cap_for(hv.levels(side, n_levels), x, sgn)
            if new is None:
                counts["size_not_fillable_at_a_retry"] += 1
                return
            push(due, (sgn, price, h2, ("arrive", attempt, new)))
            return
        if validity_code(hv, due, depth=False) != 0:
            counts["hedge_book_not_valid_at_arrival"] += 1
            return
        lv = hv.levels(side, n_levels)
        inside = sum(q for p, q in lv if (Decimal(str(p)) >= cap if sgn > 0 else Decimal(str(p)) <= cap))
        if inside < x - 1e-12:                                        # the IOC cannot fill the whole size inside its cap: rejected
            counts["sends_rejected"] += 1
            if attempt >= rr["retry_limit"]:
                counts["rejected_after_the_last_retry"] += 1
            else:
                heapq.heappush(pending, (due + rr["backoff_s"], queued[0], sgn, price, h2, ("send", attempt + 1, None)))
                queued[0] += 1
            return
        b = _vwap_levels(lv, x)[0]
        v = sgn * (a - b) / price * 1e4
        keep(key[x], v, h2)
        keep(cond[x]["first_fill" if attempt == 0 else "after_reject"], v, h2)
        counts["samples"] += 1
        counts["filled_after_a_rejection"] += attempt > 0

    def observer(ev, ts, fv, views):
        hv = views[hedge]
        if survival:                                                  # the hedge book event before this one is applied by now: feed its state once
            if book_pending[0] is not None:
                vstate.on_book(hv, book_pending[0])
                book_pending[0] = None
            if fv == hedge and getattr(ev, "event_type", None) in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA):
                book_pending[0] = ts
        while pending and pending[0][0] <= ts:                        # the hedge book still stands as it did at the due time: this event is not applied yet
            due, _, sgn, price, h2, *rule = heapq.heappop(pending)
            if rule:
                settle_rule(hv, due, sgn, price, h2, *rule[0])
                continue
            if validity_code(hv, due, depth=False) != 0:
                counts["hedge_book_not_valid_at_arrival"] += 1
                dec_of.pop(id(h2), None)
                continue
            lv = hv.levels("bid" if sgn > 0 else "ask", n_levels)
            vals = {}
            for x, a in h2.items():
                b = _vwap_levels(lv, x)[0]
                if b is None:
                    counts["size_not_fillable_at_arrival"] += 1
                else:
                    vals[x] = sgn * (a - b) / price * 1e4
                    keep(key[x], vals[x], h2)
                    counts["samples"] += 1
            if rows is not None:
                t0, cap_px, dec_d, dec_e, sv = dec_of.pop(id(h2))
                arr_d = [depth_model.effective_depth_within_cap(lv, c, sgn < 0, 1.0) for c in cap_px]
                rows.append((t0, float(sgn), due - t0, float(int(t0)), *[vals.get(x, math.nan) for x in sizes], *dec_d, *dec_e, *arr_d,
                             *((sv["mean"], sv["median"], sv["p10"], float(sv["n"])) if sv else ((math.nan,) * 4 if survival else ()))))
        counts["last_ts"] = ts
        if regimes and int(ts) != reg[0]:                             # once a second, the maker venue's book (as the replay's _regime_tick)
            mb, ma = views[maker].levels("bid", 1), views[maker].levels("ask", 1)
            if mb and ma and mb[0][0] > 0 and ma[0][0] > 0:
                reg[0] = int(ts)
                vol, spread, liq, reg[1] = regime_sample(reg[1], float(mb[0][0]), float(ma[0][0]), float(mb[0][1]), float(ma[0][1]))
                per_sec[int(ts)] = (vol, spread, liq)
        if fv != maker or not isinstance(ev, TradeEvent) or ev.aggressor_side not in ("BUY", "SELL"):
            return
        price = float(ev.price)
        if not (price > 0 and float(ev.quantity) > 0):
            return
        sgn = 1 if ev.aggressor_side == "SELL" else -1
        if last[0] == (ev.receive_ts_ns, sgn):
            return
        last[0] = (ev.receive_ts_ns, sgn)
        counts["decisions"] += 1
        if validity_code(hv, ts, depth=False) != 0:
            counts["hedge_book_not_valid_at_decision"] += 1
            return
        lv, h2 = hv.levels("bid" if sgn > 0 else "ask", n_levels), {}
        for x in sizes:
            a = _vwap_levels(lv, x)[0]
            if a is None:
                counts["size_not_fillable_at_decision"] += 1
            else:
                h2[x] = a
        age = hv.age_s(ts) if features else None
        if h2 and reject_rule is not None:
            for x, a in h2.items():
                one = {x: a}
                dsec_of[id(one)] = int(ts)
                cap = cap_for(lv, x, sgn)
                if features:
                    inside = None if cap is None else sum(q for p, q in lv if (Decimal(str(p)) >= cap if sgn > 0 else Decimal(str(p)) <= cap))
                    feat_of[id(one)] = {key[x]: arrival_features(x, inside, age, ts)}
                push(ts, (sgn, price, one, ("arrive", 0, cap)))
        elif h2:
            dsec_of[id(h2)] = int(ts)
            if features:
                feat_of[id(h2)] = {key[x]: arrival_features(x, None, age, ts) for x in h2}
            if rows is not None:
                touch = lv[0][0]
                cap_px = [touch * (1 - k / 1e4) if sgn > 0 else touch * (1 + k / 1e4) for k in caps]
                sv = vstate.survival("bid" if sgn > 0 else "ask", ts) if survival else None
                dec_of[id(h2)] = (ts, cap_px, [depth_model.effective_depth_within_cap(lv, c, sgn < 0, 1.0) for c in cap_px],
                                  [depth_model.effective_depth_within_cap(lv, c, sgn < 0, sv["mean"]) if sv else math.nan for c in cap_px], sv)
            push(ts, (sgn, price, h2))

    prep_capture(session_dir, None, False, profile_name=profile_name, day=day, log=log, observer=observer)
    counts["no_data_after_the_decision"] += len(pending)
    if regimes:
        if regime_cuts is not None:                                   # N3: another day's cuts (the FIT day's), never this day's terciles
            cuts = {d: [float(c) for c in regime_cuts[d]] for d in REGIME_DIMS}
        else:
            cuts = {d: tercile_cuts([v[i] for v in per_sec.values()]) for i, d in enumerate(REGIME_DIMS)} if len(per_sec) >= 3 else {}
        counts.update(regime_boundaries=cuts, regime_seconds=len(per_sec), regime_unbucketed=0,
                      regime_basis=f"the {maker} book once a second (metrics.regime_sample), terciles of this day's {len(per_sec)} seconds; a sample takes the bucket of its decision second")
        if regime_cuts is not None:
            counts["regime_basis"] = f"the {maker} book once a second (metrics.regime_sample); cuts GIVEN by the caller (regime_cuts), not this day's terciles"
        if rows is not None:
            counts["regime_per_second"] = per_sec
        for k in [k for k in out if k[2] == "all"]:
            for v, sec in zip(out[k], secs.get(k, [])):
                sample = per_sec.get(sec) if sec is not None else None
                if sample is None or not cuts:
                    counts["regime_unbucketed"] += 1
                    continue
                for i, d in enumerate(REGIME_DIMS):
                    out.setdefault((k[0], k[1], f"{d}:{regime_bucket(sample[i], cuts[d])}"), []).append(v)
    if features:                                                      # 10 Dec (plan Tier 2): each kept sample also under its decision's feature buckets
        counts.update(feature_unbucketed={})
        for k in [k for k in out if k[2] == "all"]:
            for v, f in zip(out[k], feats.get(k, [])):
                for d, b in (f or {}).items():
                    if b == "unbucketed":
                        counts["feature_unbucketed"][d] = counts["feature_unbucketed"].get(d, 0) + 1
                    else:
                        out.setdefault((k[0], k[1], f"{d}:{b}"), []).append(v)
    return out, counts


def replay_arrival_delays(cost_chain_path, max_s=None):
    """Owner 7 Dec ("Fit the table at the replay's measured delay distribution"): the decision-to-arrival delay of each hedge child of a replay, in seconds and file order, read from the
    run's session_cost_chain.jsonl: H3 time (the order's arrival) less H2 time (the hedge intent's creation). A row without both times is skipped. The delays are a SIMULATOR output (the
    latency preset and the simulated reject-and-retry path), not a venue measurement. `max_s`: keep only delays up to it (owner 7 Dec, the table conditioned on rejections: the send delay
    of the children that were not retried). Raises ValueError when no row is kept."""
    import json
    out = []
    with open(cost_chain_path) as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                if isinstance(r.get("h2_ts"), (int, float)) and isinstance(r.get("h3_ts"), (int, float)):
                    d = float(r["h3_ts"]) - float(r["h2_ts"])
                    if max_s is None or d <= max_s:
                        out.append(d)
    if not out:
        raise ValueError(f"no hedge child with both H2 and H3 times in {Path(cost_chain_path).name}")
    return out


# ---- S4 of the optimal-execution note (8 Dec): the learnt table as a comparison arm. Research only: nothing here is read by the core, a replay, paper or live. ----
# The pattern is ems/ioc_policy.solve (backward induction over attempts left); this is the Nevmyvaka, Feng and Kearns (2006) table over (decision points left, quantity left, spread bucket,
# take-cost bucket), with the venue's fees charged and an order delay applied. Resting fills come from the RECORDED prints only, never from simulated fills.

def book_tape(session_dir, venue="bybit", *, day="2026-10-29", n_levels=10, every_s=1.0, log=print, capture_npz=None):
    """S4: one venue's book once every `every_s` s (the best `n_levels` a side, only when the book is valid: validity_code without the depth bit) and every print, from a recorded session,
    through prep_capture's one walk (its observer). Returns numpy arrays: t (receive time, s), bid_px, bid_qty, ask_px, ask_qty [n x n_levels] (NaN / 0 past the book's depth) and the prints
    pt, pp, pq, ps (ps = the aggressor: +1 buy, -1 sell). The book is the one standing before the event at that time (the observer runs before the event is applied). Read only.
    N6 (11 Dec): also epoch_t, the receive times at which the venue's book or trade stream changed its connection_epoch (a reconnect; for censoring), and, with `capture_npz`, the same walk
    writes prep_capture's 100 ms validity grid there (a NEW file), so one walk of a day gives both the S4 tape and the N3 grid.
    12 Dec: one snapshot per second at most, at the first event that reaches it, so `t` always rises. A three-venue recording's events step back in receive time by up to about 1 s, and the
    old test (a DIFFERENT second) then wrote a second twice and out of order, which every lookup by time (searchsorted) needs sorted. The same arrays on a recording in time order."""
    from crypto_stat_arb.models import TradeEvent
    snap, prints, last, epochs, epoch_t = [], [], [None], {}, []

    def observer(ev, ts, fv, views):
        if fv == venue:
            key, ep = isinstance(ev, TradeEvent), getattr(ev, "connection_epoch", 0)
            if key in epochs and epochs[key] != ep:
                epoch_t.append(ts)
            epochs[key] = ep
        if fv == venue and isinstance(ev, TradeEvent) and ev.aggressor_side in ("BUY", "SELL"):
            p, q = float(ev.price), float(ev.quantity)
            if p > 0 and q > 0:
                prints.append((ts, p, q, 1 if ev.aggressor_side == "BUY" else -1))
        k = int(ts // every_s)
        if last[0] is None or k > last[0]:                                  # > and not != (12 Dec): a three-venue recording is not in receive-time order across venues
            v = views[venue]
            b, a = v.levels("bid", n_levels), v.levels("ask", n_levels)
            if b and a and validity_code(v, ts, depth=False) == 0:
                last[0] = k
                snap.append((ts, b, a))
    prep_capture(session_dir, capture_npz, capture_npz is not None, day=day, log=log, observer=observer)
    n = len(snap)
    out = {"t": np.array([s[0] for s in snap]), **{k: np.full((n, n_levels), np.nan if k.endswith("px") else 0.0) for k in ("bid_px", "bid_qty", "ask_px", "ask_qty")}}
    for i, (_, b, a) in enumerate(snap):
        for side, lv in (("bid", b), ("ask", a)):
            for j, (p, q) in enumerate(lv[:n_levels]):
                out[f"{side}_px"][i, j], out[f"{side}_qty"][i, j] = float(p), float(q)
    pr = np.array(prints) if prints else np.zeros((0, 4))
    out.update(pt=pr[:, 0], pp=pr[:, 1], pq=pr[:, 2], ps=pr[:, 3], epoch_t=np.array(epoch_t, float))
    return out


def sweep_refill_samples(session_dir, sweeps, horizons_s, *, venue="binance", day="2026-10-29", log=print):
    """N3 g (10 Dec): the displayed depth left at FIXED prices after large public sweeps, read from a recorded session through prep_capture's one walk (its observer). Public data only.
    `sweeps`: rows (t_pre, t_last, sign, limit): t_pre the time to read the book before the sweep, t_last the receive time of its last print, sign +1 a buy aggressor (it consumed the asks),
    -1 a sell (the bids), limit its worst print price. At t_pre and at t_last + h for each h of `horizons_s` the view book's depth at prices no worse than `limit` on the consumed side
    (OrderBook.depth_within: the band the sweep took) is read; NaN when the book is not valid then (validity_code without the depth bit) or the walk ends first. The book read is the one
    standing at that time (the observer runs before the event at or after it is applied). Returns an array (n sweeps, 1 + len(horizons_s)): column 0 at t_pre. Read only."""
    import heapq
    sw = np.asarray(sweeps, float).reshape(-1, 4)
    hs = [float(h) for h in horizons_s]
    if any(not h >= 0 for h in hs):
        raise ValueError("horizons_s: each >= 0")
    out = np.full((len(sw), 1 + len(hs)), np.nan)
    sched = [(sw[i, 0], i, 0) for i in range(len(sw))] + [(sw[i, 1] + h, i, j + 1) for i in range(len(sw)) for j, h in enumerate(hs)]
    heapq.heapify(sched)

    def observer(ev, ts, fv, views):
        v = views[venue]
        while sched and sched[0][0] <= ts:
            due, i, j = heapq.heappop(sched)
            if v.ready and validity_code(v, due, depth=False) == 0:
                out[i, j] = v.depth_within("ask" if sw[i, 2] > 0 else "bid", sw[i, 3])
    prep_capture(session_dir, None, False, day=day, log=log, observer=observer)
    return out


def _tape_at(tape, ts, max_gap_s=5.0):
    """The index of the last book snapshot at or before ts, or None when there is none within max_gap_s."""
    i = int(np.searchsorted(tape["t"], ts, side="right")) - 1
    return i if i >= 0 and ts - tape["t"][i] <= max_gap_s else None


def _walk(px, qty, want, limit, sgn):
    """Take up to `want` base from the opposite levels (px, qty), at prices no worse than `limit` (None = any). Returns (base, cash). sgn +1 = a buy (asks rising), -1 = a sell (bids falling)."""
    got = cash = 0.0
    for p, q in zip(px, qty):
        if not (p == p) or q <= 0 or got >= want - 1e-12 or (limit is not None and sgn * (p - limit) > 1e-9):
            break
        x = min(q, want - got)
        got, cash = got + x, cash + x * p
    return got, cash


def s4_period(tape, t, dt, inv, offset_ticks, *, tick, delay_s, side="buy", take_all=False):
    """One S4 decision on the recorded tape: an order for `inv` base placed at t, arriving at t + delay_s, priced `offset_ticks` from our own touch at arrival (a buy: best bid + offset x tick;
    an offset at or beyond the spread crosses). At arrival it takes what the opposite levels hold at or better than its price (taker); the rest rests until t + dt, then is cancelled.
    Resting fills come from the public prints of the opposite aggressor in (t + delay_s, t + dt) only: a print strictly through the price fills up to its quantity; a print at the price fills
    only after the quantity displayed at that price at arrival (the queue ahead) has traded; cancels ahead are never credited (conservative); each print is spent once.
    `take_all`: take inv across every level read, at any price (the sweep and the end-of-horizon take). Returns {"taker", "taker_cash", "maker", "maker_cash", "arrival_index"} or None (no book)."""
    sgn = 1 if side == "buy" else -1
    i = _tape_at(tape, t + delay_s)
    if i is None:
        return None
    opp_px, opp_q = (tape["ask_px"][i], tape["ask_qty"][i]) if sgn > 0 else (tape["bid_px"][i], tape["bid_qty"][i])
    own_px, own_q = (tape["bid_px"][i], tape["bid_qty"][i]) if sgn > 0 else (tape["ask_px"][i], tape["ask_qty"][i])
    if take_all:
        got, cash = _walk(opp_px, opp_q, inv, None, sgn)
        short = max(0.0, inv - got)
        if got < inv - 1e-12:                                          # deeper than the levels read: the rest at the last level read (counted by the caller as depth short)
            last = opp_px[~np.isnan(opp_px)][-1]
            cash, got = cash + (inv - got) * last, inv
        return {"taker": got, "taker_cash": cash, "maker": 0.0, "maker_cash": 0.0, "arrival_index": i, "limit": None, "depth_short": short}
    limit = round(own_px[0] + sgn * offset_ticks * tick, 10)
    got, cash = _walk(opp_px, opp_q, inv, limit, sgn)
    rest = inv - got
    maker = 0.0
    if rest > 1e-12:
        ahead = float(sum(q for p, q in zip(own_px, own_q) if p == p and abs(p - limit) < tick / 2))
        lo, hi = np.searchsorted(tape["pt"], t + delay_s, side="right"), np.searchsorted(tape["pt"], t + dt, side="left")
        pp, pq, ps = tape["pp"][lo:hi], tape["pq"][lo:hi], tape["ps"][lo:hi]
        hit = ps == -sgn
        through = float(pq[hit & (sgn * (limit - pp) > tick / 2)].sum())
        at = float(pq[hit & (np.abs(pp - limit) < tick / 2)].sum())
        maker = min(rest, through + max(0.0, at - ahead))
    return {"taker": got, "taker_cash": cash, "maker": maker, "maker_cash": maker * limit, "arrival_index": i, "limit": limit}


def _s4_buckets(tape, t, inv, tick, side, cost_cuts, cost_unit="bps"):
    """The two market buckets of an S4 state at decision time t: spread (1 tick or wider) and the cost of taking `inv` now (walking the opposite levels) against the median of the fit day
    at that quantity level (cost_cuts: {inventory level: median}; None while the cuts are being measured). Returns (spread_bucket, cost_bucket, take_cost_bps) or None (no book).
    N6 (11 Dec): cost_unit "ticks" gives the take cost in ticks from the mid instead of bps (one tick is about 1.0 bps at 99 USD and 1.5 bps at 66 USD, so a bps cut pooled over days at
    different price levels buckets the price level, not the cost)."""
    i = _tape_at(tape, t)
    if i is None:
        return None
    sgn = 1 if side == "buy" else -1
    bid, ask = tape["bid_px"][i][0], tape["ask_px"][i][0]
    mid = (bid + ask) / 2
    px, q = (tape["ask_px"][i], tape["ask_qty"][i]) if sgn > 0 else (tape["bid_px"][i], tape["bid_qty"][i])
    got, cash = _walk(px, q, inv, None, sgn)
    if got < inv - 1e-12:
        cash, got = cash + (inv - got) * px[~np.isnan(px)][-1], inv
    if cost_unit == "ticks":
        cost = sgn * (cash / got - mid) / tick if got > 0 else 0.0
    else:
        cost = sgn * (cash / got - mid) / mid * 1e4 if got > 0 else 0.0
    sb = "1tick" if (ask - bid) < 1.5 * tick else "wide"
    return sb, cost, mid


def _s4_episodes(tapes, horizon_s, dt, episode_step_s, censor_gap_s=None, embargo=None):
    """S4 / N6 (11 Dec): the episodes (tape index, start) of one or several tapes (one tape per recording, so an episode never spans two), one every episode_step_s from each tape's first
    book second up to its last less the horizon and one step (as S4 always did). Written once, used by the fit and by the evaluation.
    censor_gap_s (None = off): an episode whose window [t0, t0 + horizon + dt] holds a gap between book seconds longer than censor_gap_s, or a change of the stream's connection epoch
    (tape["epoch_t"]), is CENSORED: left out of every arm and counted. In a recording outage no print is unknown, not "not filled".
    embargo ({tape index: seconds}, None = off): episodes starting within that many seconds of the tape's first book second are dropped, counted. Returns (episodes, counts)."""
    eps, counts = [], {"episodes": 0}
    if censor_gap_s is not None:
        counts.update(censored_book_gap=0, censored_reconnect=0)
    if embargo:
        counts["embargoed"] = 0
    for ti, tp in enumerate(tapes):
        t = tp["t"]
        ep_t = np.asarray(tp.get("epoch_t", np.zeros(0)), float)
        for t0 in np.arange(t[0], t[-1] - horizon_s - dt, episode_step_s):
            counts["episodes"] += 1
            if embargo and t0 < t[0] + float(embargo.get(ti, 0.0)):
                counts["embargoed"] += 1
                continue
            if censor_gap_s is not None:
                end = t0 + horizon_s + dt
                lo, hi = int(np.searchsorted(t, t0, side="right")) - 1, int(np.searchsorted(t, end, side="right"))
                if lo < 0 or float(np.max(np.diff(np.r_[t[lo:hi], end]))) > censor_gap_s:
                    counts["censored_book_gap"] += 1
                    continue
                if ((ep_t >= t0) & (ep_t <= end)).any():
                    counts["censored_reconnect"] += 1
                    continue
            eps.append((ti, float(t0)))
    return eps, counts


def s4_learnt_table(tape, *, qty, horizon_s, steps, inv_levels, actions, tick, delay_s, maker_bps, taker_bps, side="buy", episode_step_s=600.0, log=print,
                    shrink_k=0.0, censor_gap_s=None, cost_unit="bps", embargo=None):
    """S4: the table by backward induction on one fit day (Nevmyvaka, Feng and Kearns 2006, with the venue's fees and an order delay). An episode starts every episode_step_s; it has
    `steps` decision points dt = horizon_s / steps apart; inventory is in `inv_levels` units of qty / inv_levels; after the last decision the rest is taken across the book (end of horizon).
    State (steps left, units left, spread bucket, take-cost bucket); action an offset in ticks from our own touch for ALL that is left. Cost: bps of qty x mid, fees in, + = a cost.
    Each decision is priced against the mid AT that decision, plus the move of the mid to the next decision on the units left (the arrival-mid cost telescoped: summed over an
    episode it equals the cost against the episode's arrival mid). So the price move that leaves a resting order unfilled is charged to the action that waited, in that episode;
    the next state's value V is then a value against the next decision's own mid, comparable across episodes. (Fix of 8 Dec: the first version priced each decision against the
    episode's arrival mid and added V averaged over other episodes, which dropped the adverse move on the units left: resting looked cheap in the table and was not.)
    Q(state, action) = the mean over the episodes that visit the state of (this decision's cost + the move on the units left + V of the next state, V = min over actions of Q, or
    the end take). Returns the table document (every state with its best action, its mean, its count and every action's mean) and the take-cost cuts.
    N6 (11 Dec; each off at its default, the 8 Dec arithmetic then unchanged): `tape` may be a LIST of tapes, one per recording (several fit days; an episode never spans two);
    `shrink_k` > 0: at each backward step, before V is taken, each (state, action) mean is shrunk toward its parent (steps left, units left, action; pooled over the two market buckets):
    (n x cell + k x parent) / (n + k); `censor_gap_s` and `embargo`: _s4_episodes; `cost_unit` "ticks": the take-cost bucket in ticks (_s4_buckets)."""
    tapes = list(tape) if isinstance(tape, (list, tuple)) else [tape]
    unit, dt = qty / inv_levels, horizon_s / steps
    eps, ecounts = _s4_episodes(tapes, horizon_s, dt, episode_step_s, censor_gap_s, embargo)
    mids = {}
    cuts_samples = {i: [] for i in range(1, inv_levels + 1)}
    for e, (ti, t0) in enumerate(eps):                                 # pass 1: the arrival mid of each episode and the fit days' take-cost medians per inventory level
        b = _s4_buckets(tapes[ti], t0, qty, tick, side, None, cost_unit)
        if b is None:
            continue
        mids[e] = b[2]
        for k in range(steps):
            for i in range(1, inv_levels + 1):
                bb = _s4_buckets(tapes[ti], t0 + k * dt, i * unit, tick, side, None, cost_unit)
                if bb is not None:
                    cuts_samples[i].append(bb[1])
    cuts = {i: float(np.median(v)) if v else 0.0 for i, v in cuts_samples.items()}
    sgn = 1 if side == "buy" else -1

    def state_of(e, k, i):
        ti, t0 = eps[e]
        b = _s4_buckets(tapes[ti], t0 + k * dt, i * unit, tick, side, cuts, cost_unit)
        return None if b is None else (steps - k, i, b[0], "high" if b[1] > cuts[i] else "low")

    mid_cache = {}

    def mid_at(e, k):                                                  # the mid at decision k of episode e (k = steps: the end of the horizon)
        if (e, k) not in mid_cache:
            ti, t0 = eps[e]
            b = _s4_buckets(tapes[ti], t0 + k * dt, unit, tick, side, None)
            mid_cache[(e, k)] = None if b is None else b[2]
        return mid_cache[(e, k)]

    def cost_bps(r, m, fill_scale=1.0):                                # against the mid m of the decision, bps of qty x m
        c = sgn * ((r["taker_cash"] + r["maker_cash"]) - (r["taker"] + r["maker"]) * m) + (r["taker_cash"] * taker_bps + r["maker_cash"] * maker_bps) / 1e4
        return c * fill_scale / (qty * m) * 1e4

    def end_take(e, i, k=steps):                                       # take i units across the book at decision k (default: the end of the horizon), against that decision's mid
        if i == 0:
            return 0.0
        m = mid_at(e, k)
        ti, t0 = eps[e]
        r = s4_period(tapes[ti], t0 + k * dt, dt, i * unit, 0, tick=tick, delay_s=delay_s, side=side, take_all=True)
        return None if r is None or m is None else cost_bps(r, m)

    counts = {"episodes": ecounts["episodes"], "episodes_with_a_book": len(mids), "next_state_missing": 0, "no_book_at_a_decision": 0}
    counts.update({k: v for k, v in ecounts.items() if k != "episodes"})
    if len(tapes) > 1:
        counts["episodes_per_tape"] = [sum(1 for e in mids if eps[e][0] == ti) for ti in range(len(tapes))]
    Q, V, raw = {}, {}, {}
    for k in reversed(range(steps)):
        acc = {}
        for e in mids:
            ti, t0 = eps[e]
            for i in range(1, inv_levels + 1):
                st = state_of(e, k, i)
                if st is None:
                    counts["no_book_at_a_decision"] += 1
                    continue
                for a in actions:
                    r = s4_period(tapes[ti], t0 + k * dt, dt, i * unit, a, tick=tick, delay_s=delay_s, side=side)
                    if r is None:
                        continue
                    filled = r["taker"] + r["maker"]
                    j = max(0, min(inv_levels, int(round((i * unit - filled) / unit))))      # units left, rounded to the nearest unit as the paper does
                    eff = (i - j) * unit
                    m0, m1 = mid_at(e, k), mid_at(e, k + 1)
                    if m0 is None or (j > 0 and m1 is None):
                        continue
                    now = cost_bps(r, m0, eff / filled) if filled > 1e-12 and eff > 0 else 0.0
                    move = sgn * j * unit * (m1 - m0) / (qty * m0) * 1e4 if j > 0 else 0.0          # the mid's move to the next decision on the units left
                    if k == steps - 1 or j == 0:
                        nxt = end_take(e, j) if k == steps - 1 else 0.0
                    else:
                        s2 = state_of(e, k + 1, j)
                        nxt = V.get(s2) if s2 is not None else None
                        if nxt is None:
                            counts["next_state_missing"] += 1
                            nxt = end_take(e, j, k + 1)               # a state never seen at the next decision: its value is a take there (conservative), counted
                    if nxt is None:
                        continue
                    acc.setdefault((st, a), []).append(now + move + (nxt * m1 / m0 if j > 0 else 0.0))
        parent = {}
        if shrink_k > 0:
            for (st, a), v in acc.items():
                parent.setdefault((st[0], st[1], a), []).extend(v)
            parent = {key: float(np.mean(v)) for key, v in parent.items()}
        for (st, a), v in acc.items():
            mean, n = float(np.mean(v)), len(v)
            raw[(st, a)] = mean
            Q[(st, a)] = ((n * mean + shrink_k * parent[(st[0], st[1], a)]) / (n + shrink_k), n) if shrink_k > 0 else (mean, n)
        for st in {s for s, _ in acc}:
            best = min((Q[(st, a)][0], a) for a in actions if (st, a) in Q)
            V[st] = best[0]
        log(f"S4 fit: step {k} done, {len(acc)} state-actions")
    rows = []
    for st in sorted(V, key=lambda s: (-s[0], -s[1], s[2], s[3])):
        per = {str(a): {"mean_bps": round(Q[(st, a)][0], 4), "n": Q[(st, a)][1], **({"raw_mean_bps": round(raw[(st, a)], 4)} if shrink_k > 0 else {})} for a in actions if (st, a) in Q}
        best = min(per.items(), key=lambda kv: kv[1]["mean_bps"])
        rows.append({"steps_left": st[0], "units_left": st[1], "spread": st[2], "take_cost": st[3], "action_ticks": int(best[0]), "value_bps": best[1]["mean_bps"],
                     "n": best[1]["n"], "actions": per})
    out = {"rows": rows, f"take_cost_cuts_{cost_unit}": cuts, "counts": counts}
    if cost_unit != "bps":
        out["take_cost_unit"] = cost_unit
    if shrink_k > 0:
        out["shrinkage"] = {"k": shrink_k, "parent": "(steps left, units left, action), pooled over the spread and take-cost buckets at that step", "formula": "(n x cell + k x parent) / (n + k)"}
    return out


def _s4_formula_sigma_eta(tape, t, q, dt, side="buy"):
    """N6 (11 Dec): the formula controller's two live inputs at decision time t, built as session._sor_adaptive builds them for a one-leg parent: sigma = the core AdverseFeatures.vol_abs of
    the venue's mid, 1 s changes over the 30 s before t (price units per square root of a second; None until 5 changes); eta = the core venue_selector.book_eta on the side the child takes
    (the asks for a buy), at the fixed child size q and the step dt. Returns (sigma, eta, mid), None where unknown (unknown is never zero)."""
    from crypto_stat_arb.ems.venue_selector import book_eta
    from crypto_stat_arb.strategies.edge import AdverseFeatures
    i = _tape_at(tape, t)
    if i is None:
        return None, None, None
    af = AdverseFeatures(30.0)
    for j in range(int(np.searchsorted(tape["t"], t - 31.0, side="left")), i + 1):
        af.on_mid("venue", float(tape["t"][j]), float((tape["bid_px"][j][0] + tape["ask_px"][j][0]) / 2))
    px, qq = (tape["ask_px"][i], tape["ask_qty"][i]) if side == "buy" else (tape["bid_px"][i], tape["bid_qty"][i])
    eb = book_eta([(float(p), float(x)) for p, x in zip(px, qq) if p == p and x > 0], q, dt)
    return af.vol_abs("venue"), eb.get("eta"), float((tape["bid_px"][i][0] + tape["ask_px"][i][0]) / 2)


def s4_formula_inputs(tapes, *, qty, horizon_s, steps, side="buy", episode_step_s=600.0, censor_gap_s=None, embargo=None, T0_s):
    """N6 (11 Dec): the formula's eta0 and sigma0 as session._sor_adaptive's settings define them (the medians of the fit days, never typed in): the medians of sigma and eta
    (_s4_formula_sigma_eta) over every decision of every fit episode, with the fixed child size qty / steps. lambda = 3 eta0 / (sigma0^2 T0^2) (S1, amendment c); T0 is the caller's."""
    dt = horizon_s / steps
    tapes = list(tapes)
    eps, _ = _s4_episodes(tapes, horizon_s, dt, episode_step_s, censor_gap_s, embargo)
    sig, eta = [], []
    for ti, t0 in eps:
        for k in range(steps):
            s, e, _m = _s4_formula_sigma_eta(tapes[ti], t0 + k * dt, qty / steps, dt, side)
            if s is not None:
                sig.append(s)
            if e is not None:
                eta.append(e)
    sigma0, eta0 = float(np.median(sig)), float(np.median(eta))
    lam = 3.0 * eta0 / (sigma0 ** 2 * float(T0_s) ** 2) if sigma0 > 0 and T0_s > 0 else None          # sigma0 0: lambda not identified (every decision then falls back, counted)
    return {"sigma0": sigma0, "eta0": eta0, "T0_s": float(T0_s), "lambda": lam, "n_sigma": len(sig), "n_eta": len(eta),
            "basis": "medians over every decision of the fit episodes (S1 amendment c); sigma: AdverseFeatures.vol_abs of the venue mid; eta: book_eta at qty / steps; T0 ASSUMED"}


def s4_evaluate(tape, table, *, qty, horizon_s, steps, inv_levels, tick, delay_s, maker_bps, taker_bps, side="buy", episode_step_s=600.0, constant_actions=(), fallback_action=0,
                censor_gap_s=None, embargo_s=0.0, formula=None, counts_out=None):
    """S4: run policies forward on a tape (the held-out day, or the fit day for the in-sample row), one episode every episode_step_s, on the same simulator as the fit (s4_period).
    Policies: "table" (the learnt action of the nearest state; a state the table lacks takes fallback_action, counted), "sweep" (take all at the first decision), "twap_offline" (at each
    decision rest the schedule's due quantity at our touch, offset 0, for dt; the rest is taken at the end: the offline cousin of the replay's TWAP, without its behind IOC), and
    "const_<a>" (offset a for all that is left at every decision). The quantity is not rounded to units here; the state looks up the nearest unit. Per episode: cost bps of qty x arrival
    mid, fees in (+ = a cost), the fee part, the maker share, and the share taken at the end. Returns {policy: [episode rows]}, with each episode's start time.
    N6 (11 Dec; each off at its default): `censor_gap_s` / `embargo_s` (_s4_episodes: the same episodes are left out of every policy, counted into `counts_out`); `formula`
    ({"eta0", "sigma0", "T0_s", "lot", "min_notional", "delta"}): the policy "formula", the core venue_selector.adaptive_child run offline at each decision with sigma and eta from
    _s4_formula_sigma_eta and lambda = 3 eta0 / (sigma0^2 T0^2); its child rests at our touch for dt as twap_offline's does, the rest is taken at the end; a fallback (an input missing)
    rests twap's due quantity, counted per episode. Each row also carries depth_short_base: the end take's quantity beyond the levels read (priced at the last level read)."""
    unit, dt = qty / inv_levels, horizon_s / steps
    sgn = 1 if side == "buy" else -1
    best = {(r["steps_left"], r["units_left"], r["spread"], r["take_cost"]): r["action_ticks"] for r in table["rows"]}
    cost_unit = table.get("take_cost_unit", "bps")
    cuts = {int(k): v for k, v in table[f"take_cost_cuts_{cost_unit}"].items()}
    eps, ecounts = _s4_episodes([tape], horizon_s, dt, episode_step_s, censor_gap_s, {0: embargo_s} if embargo_s else None)
    if counts_out is not None:
        counts_out.update(ecounts)
    lam = None
    if formula:
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        if float(formula["sigma0"]) > 0 and float(formula["T0_s"]) > 0:
            lam = 3.0 * float(formula["eta0"]) / (float(formula["sigma0"]) ** 2 * float(formula["T0_s"]) ** 2)
    out = {p: [] for p in ("table", "sweep", "twap_offline", *(("formula",) if formula else ()), *[f"const_{a}" for a in constant_actions])}
    zero = {"taker": 0, "taker_cash": 0, "maker": 0, "maker_cash": 0}
    for _ti, t0 in eps:
        b0 = _s4_buckets(tape, t0, qty, tick, side, None)
        if b0 is None:
            continue
        mid0 = b0[2]
        for pol in out:
            left, cash, fee, maker, end_base, missing, fallbacks, short = qty, 0.0, 0.0, 0.0, 0.0, 0, 0, 0.0
            ok = True
            for k in range(steps):
                if left <= 1e-9:
                    break
                t = t0 + k * dt
                if pol == "sweep":
                    r = s4_period(tape, t, dt, left, 0, tick=tick, delay_s=delay_s, side=side, take_all=True)
                    short += r["depth_short"] if r else 0.0
                elif pol in ("twap_offline", "formula"):
                    due = max(0.0, qty * (k + 1) / steps - (qty - left))
                    if pol == "formula":
                        s, e, m = _s4_formula_sigma_eta(tape, t, qty / steps, dt, side)
                        min_child = float(formula["lot"])
                        if m:
                            min_child = max(min_child, np.ceil(float(formula["min_notional"]) / m / float(formula["lot"]) - 1e-9) * float(formula["lot"]))
                        fc = adaptive_child(left, horizon_s - k * dt, dt, s, e, lam, float(formula.get("delta", 1.0)), lot=float(formula["lot"]), min_child=min_child)
                        if fc["status"] == "ok":
                            due = fc["child"]
                        else:
                            fallbacks += 1
                    r = s4_period(tape, t, dt, min(due, left), 0, tick=tick, delay_s=delay_s, side=side) if due > 1e-9 else zero
                else:
                    if pol == "table":
                        i = max(1, min(inv_levels, int(round(left / unit))))
                        bb = _s4_buckets(tape, t, i * unit, tick, side, cuts, cost_unit)
                        st = None if bb is None else (steps - k, i, bb[0], "high" if bb[1] > cuts[i] else "low")
                        a = best.get(st)
                        if a is None:
                            a, missing = fallback_action, missing + 1
                    else:
                        a = int(pol.split("_")[1])
                    r = s4_period(tape, t, dt, left, a, tick=tick, delay_s=delay_s, side=side)
                if r is None:
                    ok = False
                    break
                got = r["taker"] + r["maker"]
                cash += r["taker_cash"] + r["maker_cash"]
                fee += (r["taker_cash"] * taker_bps + r["maker_cash"] * maker_bps) / 1e4
                maker += r["maker"]
                left -= got
            if ok and left > 1e-9:
                r = s4_period(tape, t0 + horizon_s, dt, left, 0, tick=tick, delay_s=delay_s, side=side, take_all=True)
                if r is None:
                    ok = False
                else:
                    cash += r["taker_cash"]
                    fee += r["taker_cash"] * taker_bps / 1e4
                    short += r["depth_short"]
                    end_base, left = left, 0.0
            if not ok:
                continue
            row = {"t0": float(t0), "cost_bps": (sgn * (cash - qty * mid0) + fee) / (qty * mid0) * 1e4, "fee_bps": fee / (qty * mid0) * 1e4,
                   "maker_share": maker / qty, "end_take_share": end_base / qty, "states_missing": missing}
            if formula or censor_gap_s is not None:                    # N6 rows only: the 8 Dec rows keep their keys
                row.update(depth_short_base=short, formula_fallbacks=fallbacks)
            out[pol].append(row)
    return out


def s4_block_boot(diffs, starts, n=10000, seed=7, block_s=3600.0, days=None):
    """Percentile bootstrap of the mean difference, resampling whole blocks of episode starts (overlapping episodes are not independent). Descriptive only. Moved on 11 Dec (N6) from a
    closure of the learnt-table CLI, unchanged at its defaults (hour blocks). N6: `block_s` (2 h for a one-hour horizon); `days` (one key per difference): a two-stage bootstrap, the days
    resampled with replacement, then each drawn day's blocks; the number of independent days is reported."""
    import random
    if days is None:
        blocks = {}
        for d, s in zip(diffs, starts):
            blocks.setdefault(int(s // block_s), []).append(d)
        bl = list(blocks.values())
        if len(bl) < 2:
            return None
        rnd = random.Random(seed)
        means = sorted(float(np.mean([x for b in (rnd.choice(bl) for _ in bl) for x in b])) for _ in range(n))
        what = "hour" if block_s == 3600.0 else f"{block_s:g} s block"
        return {"blocks": len(bl), "mean": float(np.mean(diffs)), "ci95": [means[int(0.025 * n)], means[int(0.975 * n) - 1]],
                "includes_zero": means[int(0.025 * n)] <= 0.0 <= means[int(0.975 * n) - 1], "method": f"block bootstrap by {what} of the episode start, {n} resamples, seed {seed}"}
    per = {}
    for d, s, day in zip(diffs, starts, days):
        per.setdefault(day, {}).setdefault(int(s // block_s), []).append(d)
    dl = [list(v.values()) for _, v in sorted(per.items())]
    rnd = random.Random(seed)
    means = []
    for _ in range(n):
        xs = []
        for bl in (rnd.choice(dl) for _ in dl):
            for b in (rnd.choice(bl) for _ in bl):
                xs.extend(b)
        means.append(float(np.mean(xs)))
    means.sort()
    return {"independent_days": len(dl), "blocks": sum(len(b) for b in dl), "mean": float(np.mean(diffs)), "ci95": [means[int(0.025 * n)], means[int(0.975 * n) - 1]],
            "includes_zero": means[int(0.025 * n)] <= 0.0 <= means[int(0.975 * n) - 1],
            "method": f"two-stage bootstrap: days with replacement, then {block_s:g} s blocks of episode start within each day; {n} resamples, seed {seed}; "
                      f"{len(dl)} independent days, so descriptive only"}


N6_LABEL = ("N6 LEARNT TABLE ON SEVERAL DAYS, RESEARCH ONLY (not a live policy, read by nothing; no core switch): simulated resting fills from recorded public prints, fill rule "
            "unvalidated; EXPLORATORY")


def n6_save_tape(tape, out_npz, meta_extra=None):
    """N6 (11 Dec): write a book_tape as a NEW npz, with a NEW <out_npz>.json beside it: book seconds, prints, first and last book time (UTC), the venue stream's connection-epoch
    changes and every gap between book seconds over 5 s (the recording's outages, for the results file). Returns the meta."""
    import json
    out_npz = Path(out_npz)
    with open(out_npz, "xb") as f:
        np.savez_compressed(f, **tape)
    t = tape["t"]
    g = np.diff(t)
    big = np.flatnonzero(g > 5.0)
    utc = lambda x: datetime.fromtimestamp(float(x), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    meta = {"book_seconds": int(len(t)), "prints": int(len(tape["pt"])), "first_book_utc": utc(t[0]) if len(t) else None, "last_book_utc": utc(t[-1]) if len(t) else None,
            "hours_spanned": float((t[-1] - t[0]) / 3600) if len(t) else 0.0, "epoch_changes": int(len(tape["epoch_t"])), "epoch_change_utc": [utc(x) for x in tape["epoch_t"][:50]],
            "gaps_over_5s": {"count": int(len(big)), "total_s": float(g[big].sum()), "largest": [{"from_utc": utc(t[i]), "seconds": round(float(g[i]), 1)} for i in big[np.argsort(-g[big])][:15]]},
            **(meta_extra or {})}
    with open(str(out_npz) + ".json", "x") as f:
        json.dump(meta, f, indent=1)
    return meta


def n6_load_tape(npz_path, every_s=1.0):
    """A saved tape. A tape written before 12 Dec from a three-venue recording holds some seconds twice and out of order (see book_tape); only the rows that reach a new second are kept,
    which are exactly the rows book_tape now writes (tested). Nothing changes for a tape already in order."""
    z = np.load(npz_path, allow_pickle=False)
    tape = {k: z[k] for k in z.files}
    k = tape["t"] // every_s
    keep = np.ones(len(k), bool)
    keep[1:] = k[1:] > np.maximum.accumulate(k)[:-1]
    return tape if keep.all() else {n: (v[keep] if n in ("t", "bid_px", "bid_qty", "ask_px", "ask_qty") else v) for n, v in tape.items()}


def _n6_summary(rows, qty):
    c = np.array([r["cost_bps"] for r in rows], float)
    if not len(c):
        return {"episodes": 0}
    return {"episodes": int(len(c)), "shortfall_mean_bps": float(c.mean()), "cost_per_completed_unit_bps": float(c.mean()), "completion": 1.0,
            "p50_bps": float(np.percentile(c, 50)), "p95_bps": float(np.percentile(c, 95)), "fee_bps": float(np.mean([r["fee_bps"] for r in rows])),
            "maker_share": float(np.mean([r["maker_share"] for r in rows])), "end_take_share": float(np.mean([r["end_take_share"] for r in rows])),
            "depth_short_episodes": int(sum(1 for r in rows if r.get("depth_short_base", 0.0) > 1e-9)), "depth_short_base_total": float(sum(r.get("depth_short_base", 0.0) for r in rows)),
            "episodes_with_a_missing_state": int(sum(1 for r in rows if r["states_missing"])), "formula_fallback_decisions": int(sum(r.get("formula_fallbacks", 0) for r in rows))}


def n6_run(fit, held, *, configs, actions, qty, horizon_s, tick, delay_s, maker_bps, taker_bps, side="buy", episode_step_s=600.0, shrink_k=20.0, censor_gap_s=5.0,
           cost_unit="ticks", block_s=7200.0, embargo=None, T0_s=3600.0, lot=0.1, min_notional=5.0, reps=10000, seed=7, log=print):
    """N6 (11 Dec): the S4 table fitted on several FIT tapes ({day: tape}) and evaluated on each HELD-OUT tape against twap_offline, the formula (adaptive_child offline, its eta0 and sigma0
    from the fit days: s4_formula_inputs) and the best constant (chosen on the fit days), with the pre-registered measures and intervals (out/integration/optexec_11dec/N6_PREREGISTRATION.md).
    configs: [(steps, inv_levels)], the first is the primary one the decision reads. Returns the result document."""
    embargo = embargo or {}
    fit_days, held_days = sorted(fit), sorted(held)
    common = dict(qty=qty, horizon_s=horizon_s, tick=tick, delay_s=delay_s, maker_bps=maker_bps, taker_bps=taker_bps, side=side, episode_step_s=episode_step_s)
    doc = {"label": N6_LABEL, "fit_days": fit_days, "held_out_days": held_days, "configs": [], "primary": list(configs[0])}
    for steps, inv in configs:
        log(f"N6 config steps {steps} levels {inv}: fit on {fit_days}")
        table = s4_learnt_table([fit[d] for d in fit_days], steps=steps, inv_levels=inv, actions=actions, shrink_k=shrink_k, censor_gap_s=censor_gap_s, cost_unit=cost_unit, log=log, **common)
        fin = s4_formula_inputs([fit[d] for d in fit_days], qty=qty, horizon_s=horizon_s, steps=steps, side=side, episode_step_s=episode_step_s, censor_gap_s=censor_gap_s, T0_s=T0_s)
        formula = {"eta0": fin["eta0"], "sigma0": fin["sigma0"], "T0_s": T0_s, "lot": lot, "min_notional": min_notional, "delta": 1.0}
        ev, evc = {}, {}
        for d in fit_days + held_days:
            cnt = {}
            tp = fit[d] if d in fit else held[d]
            ev[d] = s4_evaluate(tp, table, steps=steps, inv_levels=inv, constant_actions=actions, censor_gap_s=censor_gap_s, embargo_s=float(embargo.get(d, 0.0)), formula=formula,
                                counts_out=cnt, **common)
            evc[d] = cnt
            log(f"N6 steps {steps} levels {inv} day {d}: mean bps", {p: round(float(np.mean([r['cost_bps'] for r in v])), 3) for p, v in ev[d].items() if v})
        pooled_fit = {p: [r for d in fit_days for r in ev[d][p]] for p in ev[fit_days[0]]}
        consts = {p: float(np.mean([r["cost_bps"] for r in v])) for p, v in pooled_fit.items() if p.startswith("const_") and v}
        best_const = min(consts, key=consts.get)
        arms = ("twap_offline", "formula", best_const, "sweep")
        cmp_ = {}
        for d in held_days:
            idx = {p: {r["t0"]: r["cost_bps"] for r in ev[d][p]} for p in ev[d]}
            cmp_[d] = {}
            for arm in arms:
                pairs = [(c - idx[arm][t0], t0) for t0, c in idx["table"].items() if t0 in idx[arm]]
                cmp_[d][f"table_minus_{arm}"] = s4_block_boot([x for x, _ in pairs], [s for _, s in pairs], n=reps, seed=seed, block_s=block_s) if pairs else None
        pooled = {}
        for arm in arms:
            dd, ss, ky = [], [], []
            for d in held_days:
                idx_t = {r["t0"]: r["cost_bps"] for r in ev[d]["table"]}
                for r in ev[d][arm]:
                    if r["t0"] in idx_t:
                        dd.append(idx_t[r["t0"]] - r["cost_bps"]); ss.append(r["t0"]); ky.append(d)
            pooled[f"table_minus_{arm}"] = s4_block_boot(dd, ss, n=reps, seed=seed, block_s=block_s, days=ky) if dd else None
        summ = {d: {p: _n6_summary(v, qty) for p, v in ev[d].items()} for d in fit_days + held_days}
        verdict = {}
        for d in held_days:
            for arm in ("twap_offline", "formula"):
                b = cmp_[d][f"table_minus_{arm}"]
                ts_, as_ = summ[d]["table"], summ[d][arm]
                verdict[f"{d}/{arm}"] = {"mean_below_0": bool(b and b["mean"] < 0), "upper_95_below_0": bool(b and b["ci95"][1] < 0),
                                         "guard_p95_not_worse": bool(ts_["episodes"] and ts_["p95_bps"] <= as_["p95_bps"]),
                                         "guard_completion_not_worse": bool(ts_["episodes"] and ts_["completion"] >= as_["completion"])}
                verdict[f"{d}/{arm}"]["pass"] = all(verdict[f"{d}/{arm}"].values())
        met = bool(verdict) and all(v["pass"] for v in verdict.values()) and len(held_days) >= 2
        doc["configs"].append({"steps": steps, "inv_levels": inv, "primary": (steps, inv) == tuple(configs[0]), "table": table, "formula_inputs": fin, "formula_settings": formula,
                               "episode_counts": evc, "summary": summ, "best_constant_on_fit_days": {"policy": best_const, "fit_mean_bps": consts},
                               "held_out_comparisons": cmp_, "held_out_pooled": pooled, "decision_checks": verdict, "n6_condition_met": met})
    prim = doc["configs"][0]
    doc["n6_condition_met"] = prim["n6_condition_met"]
    doc["decision_rule"] = ("MET only if, on EACH held-out day, against BOTH twap_offline and the formula: mean(table - arm) < 0, the upper end of its 95% interval < 0, table p95 <= arm p95 "
                            "and table completion >= arm completion; read on the primary configuration. Not built either way in this order.")
    return doc


def _save_new(out_npz, res):
    out_npz = Path(out_npz)
    if out_npz.exists():
        raise FileExistsError(f"{out_npz} exists: an input of an earlier fit is never replaced")
    flat = {f"{v}_{k}": a for v, d in res.items() for k, a in d.items()}
    with open(out_npz, "xb") as f:
        np.savez_compressed(f, **flat)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sp = ap.add_subparsers(dest="mode", required=True)
    m = sp.add_parser("march"); m.add_argument("root"); m.add_argument("day"); m.add_argument("out_npz")
    m.add_argument("--start-s", type=float); m.add_argument("--end-s", type=float); m.add_argument("--validity", action="store_true")
    m.add_argument("--touch", action="store_true", help="Part C2: also store the best bid and ask at each grid point (opt-in; the other arrays do not change)")
    c = sp.add_parser("capture"); c.add_argument("session_dir"); c.add_argument("out_npz"); c.add_argument("--validity", action="store_true")
    c.add_argument("--day", default="2026-10-29", help="Step 12.2 (7 Dec): the recording's day, for its tick table and config dates (default: the day the function always used)")
    t = sp.add_parser("arrival-table", help="Step 6 (7 Dec): the arrival-cost table of one recorded day, from its books and prints (arrival_samples), written as a NEW file")
    t.add_argument("session_dir"); t.add_argument("out_json"); t.add_argument("--size", type=float, action="append", required=True, help="a size bound in base units; repeat")
    dg = t.add_mutually_exclusive_group(required=True)
    dg.add_argument("--delay-s", type=float, help="one delay between the hedge decision and the order's arrival")
    dg.add_argument("--delays-from", help="a replay's session_cost_chain.jsonl: fit at its hedge children's decision-to-arrival delays, used in turn (owner 7 Dec)")
    t.add_argument("--delays-max-s", type=float, help="with --delays-from: keep only delays up to this (the children that were not retried)")
    t.add_argument("--reject-rule-from", help="a profile: follow its hedge cap and retry rule on the recorded book and write the table conditioned on rejections (owner 7 Dec)")
    t.add_argument("--delay-basis", required=True, help="where that delay comes from, in words (written into the table)")
    t.add_argument("--maker", default="bybit"); t.add_argument("--hedge", default="binance"); t.add_argument("--day", default="2026-10-29")
    t.add_argument("--min-samples", type=int, default=456, help="a cell with fewer samples is INSUFFICIENT and carries no number (default: the plan's 456)")
    t.add_argument("--tier2", action="store_true", help="8 Dec gaps, batch 5 (plan Tier 2): quantiles p50, p75, p90, p95, p99, with p95 given only from 200 samples and p99 from 1,000")
    t.add_argument("--regimes", action="store_true", help="Step 5b (8 Dec): also the regime cells (volatility, spread, liquidity terciles of the maker venue's book), with their boundaries in the table")
    t.add_argument("--features", action="store_true", help="10 Dec (plan Tier 2): also the cells of size over depth inside the cap (needs --reject-rule-from), book age and UTC hour block (fixed ASSUMED buckets)")
    lt = sp.add_parser("learnt-table", help="S4 of the optimal-execution note (8 Dec): the learnt table fitted on one recorded day, evaluated on another (research only), written as a NEW file")
    lt.add_argument("fit_session"); lt.add_argument("eval_session"); lt.add_argument("out_json")
    lt.add_argument("--fit-day", required=True); lt.add_argument("--eval-day", required=True); lt.add_argument("--venue", default="bybit"); lt.add_argument("--side", default="buy")
    lt.add_argument("--qty", type=float, required=True, help="the parent's quantity in base units")
    lt.add_argument("--horizon-s", type=float, required=True)
    lt.add_argument("--steps", type=int, action="append", required=True, help="decision points (the note: 4 or 8); repeat")
    lt.add_argument("--inv-levels", type=int, action="append", required=True, help="quantity levels (the note: 4 or 8); repeat")
    lt.add_argument("--action", type=int, action="append", required=True, help="an offset in ticks from our own touch; repeat")
    lt.add_argument("--maker-bps", type=float, required=True); lt.add_argument("--taker-bps", type=float, required=True); lt.add_argument("--fees-basis", required=True)
    lt.add_argument("--delay-s", type=float, required=True); lt.add_argument("--delay-basis", required=True)
    lt.add_argument("--episode-step-s", type=float, default=600.0)
    nt = sp.add_parser("n6-tape", help="N6 (11 Dec): one walk of one recorded day: the S4 book tape (npz + json meta: hours, gaps, reconnects) and, with --capture-npz, the N3 100 ms grid")
    nt.add_argument("session_dir"); nt.add_argument("out_npz"); nt.add_argument("--day", required=True); nt.add_argument("--venue", default="bybit"); nt.add_argument("--capture-npz")
    n6 = sp.add_parser("n6", help="N6 (11 Dec): the S4 table fitted on several fit days, evaluated on each held-out day against twap, the formula and the best constant (research only)")
    n6.add_argument("out_json"); n6.add_argument("--fit", action="append", required=True, help="DAY=TAPE_NPZ; repeat"); n6.add_argument("--held-out", action="append", required=True, help="DAY=TAPE_NPZ; repeat")
    n6.add_argument("--embargo", action="append", default=[], help="DAY=SECONDS: held-out episodes starting that soon after the day's first book second are dropped")
    n6.add_argument("--venue", default="bybit"); n6.add_argument("--side", default="buy"); n6.add_argument("--qty", type=float, required=True); n6.add_argument("--horizon-s", type=float, required=True)
    n6.add_argument("--steps", type=int, action="append", required=True, help="the first --steps with the first --inv-levels is the PRIMARY configuration")
    n6.add_argument("--inv-levels", type=int, action="append", required=True); n6.add_argument("--action", type=int, action="append", required=True)
    n6.add_argument("--maker-bps", type=float, required=True); n6.add_argument("--taker-bps", type=float, required=True); n6.add_argument("--fees-basis", required=True)
    n6.add_argument("--delay-s", type=float, required=True); n6.add_argument("--delay-basis", required=True); n6.add_argument("--episode-step-s", type=float, default=600.0)
    n6.add_argument("--shrink-k", type=float, required=True); n6.add_argument("--censor-gap-s", type=float, required=True); n6.add_argument("--cost-unit", choices=("bps", "ticks"), required=True)
    n6.add_argument("--block-s", type=float, required=True); n6.add_argument("--t0-s", type=float, required=True); n6.add_argument("--t0-basis", required=True)
    n6.add_argument("--reps", type=int, default=10000)
    args = ap.parse_args(argv)
    if args.mode == "n6-tape":
        tape = book_tape(args.session_dir, args.venue, day=args.day, capture_npz=args.capture_npz)
        meta = n6_save_tape(tape, args.out_npz, {"day": args.day, "venue": args.venue, "recording": Path(args.session_dir).name, "capture_npz": args.capture_npz})
        print("saved", args.out_npz, meta)
        return
    if args.mode == "n6":
        import hashlib
        import json
        from new_backtest.session_replay import dated_ticks, published_rules
        if Path(args.out_json).exists():
            ap.error(f"{args.out_json} exists: a result is never replaced")
        fit = {d: n6_load_tape(p) for d, p in (x.split("=", 1) for x in args.fit)}
        held = {d: n6_load_tape(p) for d, p in (x.split("=", 1) for x in args.held_out)}
        ticks = {float(dated_ticks(d)[args.venue]) for d in list(fit) + list(held)}
        if len(ticks) != 1:
            ap.error(f"the days have different ticks: {ticks}")
        rules = published_rules()["venues"][args.venue]
        configs = [(args.steps[0], args.inv_levels[0])] + [(s, i) for s in args.steps for i in args.inv_levels if (s, i) != (args.steps[0], args.inv_levels[0])]
        doc = n6_run(fit, held, configs=configs, actions=args.action, qty=args.qty, horizon_s=args.horizon_s, tick=ticks.pop(), delay_s=args.delay_s, maker_bps=args.maker_bps,
                     taker_bps=args.taker_bps, side=args.side, episode_step_s=args.episode_step_s, shrink_k=args.shrink_k, censor_gap_s=args.censor_gap_s, cost_unit=args.cost_unit,
                     block_s=args.block_s, embargo={d: float(s) for d, s in (x.split("=", 1) for x in args.embargo)}, T0_s=args.t0_s, lot=float(rules["quantity_step"]),
                     min_notional=float(rules["min_notional"]), reps=args.reps)
        doc.update(venue=args.venue, side=args.side, qty_base=args.qty, horizon_s=args.horizon_s, actions_ticks=args.action, fees_bps={"maker": args.maker_bps, "taker": args.taker_bps},
                   fees_basis=args.fees_basis, delay_s=args.delay_s, delay_basis=args.delay_basis, shrink_k=args.shrink_k, shrink_basis="ASSUMED (pre-registered 11 Dec)",
                   censor_gap_s=args.censor_gap_s, take_cost_unit=args.cost_unit, block_s=args.block_s, T0_s=args.t0_s, T0_basis=args.t0_basis,
                   lot_and_min_notional={"lot": rules["quantity_step"], "min_notional": rules["min_notional"], "basis": "published_rules(): current, not historical"},
                   fill_rule=s4_period.__doc__.split("Resting fills", 1)[1].split("`take_all`")[0].strip(),
                   inputs={x.split("=", 1)[0]: {"tape": Path(x.split("=", 1)[1]).name, "sha256": hashlib.sha256(Path(x.split("=", 1)[1]).read_bytes()).hexdigest()} for x in args.fit + args.held_out})
        with open(args.out_json, "x") as f:
            json.dump(doc, f, indent=1, default=float)
        print("saved", args.out_json, "N6 condition met:", doc["n6_condition_met"])
        return
    if args.mode == "learnt-table":
        import json
        from new_backtest.session_replay import dated_ticks
        if Path(args.out_json).exists():
            ap.error(f"{args.out_json} exists: a result is never replaced")
        tick = float(dated_ticks(args.fit_day)[args.venue])
        if float(dated_ticks(args.eval_day)[args.venue]) != tick:
            ap.error("the fit day and the held-out day have different ticks")
        tapes = {"fit": book_tape(args.fit_session, args.venue, day=args.fit_day), "held_out": book_tape(args.eval_session, args.venue, day=args.eval_day)}
        common = dict(qty=args.qty, horizon_s=args.horizon_s, tick=tick, delay_s=args.delay_s, maker_bps=args.maker_bps, taker_bps=args.taker_bps, side=args.side, episode_step_s=args.episode_step_s)

        block_boot = s4_block_boot                                       # moved to module level on 11 Dec (N6), same defaults

        def summ(rows):
            c = [r["cost_bps"] for r in rows]
            return {"episodes": len(rows), "mean_cost_bps": float(np.mean(c)) if c else None, "p95_cost_bps": float(np.percentile(c, 95)) if c else None,
                    "fee_bps": float(np.mean([r["fee_bps"] for r in rows])) if rows else None, "maker_share": float(np.mean([r["maker_share"] for r in rows])) if rows else None,
                    "end_take_share": float(np.mean([r["end_take_share"] for r in rows])) if rows else None, "episodes_with_a_missing_state": sum(1 for r in rows if r["states_missing"])}
        doc = {"label": "S4 LEARNT TABLE, RESEARCH ONLY (not a live policy, read by nothing): simulated resting fills from recorded public prints, fill model unvalidated; EXPLORATORY",
               "method": "Nevmyvaka, Feng and Kearns (2006) backward induction, with the venue's fees and an order delay (impact_prep.s4_learnt_table / s4_evaluate / s4_period)",
               "fill_rule": s4_period.__doc__.split("Resting fills", 1)[1].split("`take_all`")[0].strip(),
               "fit_day": args.fit_day, "held_out_day": args.eval_day, "venue": args.venue, "side": args.side, "tick": tick, "fees_bps": {"maker": args.maker_bps, "taker": args.taker_bps},
               "fees_basis": args.fees_basis, "delay_s": args.delay_s, "delay_basis": args.delay_basis, "qty_base": args.qty, "horizon_s": args.horizon_s, "actions_ticks": args.action,
               "episode_step_s": args.episode_step_s, "sources": {k: Path(v).name[:8] for k, v in (("fit", args.fit_session), ("held_out", args.eval_session))},
               "tape_counts": {k: {"book_seconds": int(len(t["t"])), "prints": int(len(t["pt"]))} for k, t in tapes.items()}, "configs": []}
        for steps in args.steps:
            for inv in args.inv_levels:
                table = s4_learnt_table(tapes["fit"], steps=steps, inv_levels=inv, actions=args.action, **common)
                cfg = {"steps": steps, "inv_levels": inv, "table": table, "evaluation": {}}
                for name, tp in tapes.items():
                    ev = s4_evaluate(tp, table, steps=steps, inv_levels=inv, constant_actions=args.action, **common)
                    base = {r["t0"]: r["cost_bps"] for r in ev["twap_offline"]}
                    cmp_ = {}
                    for pol, rows in ev.items():
                        if pol == "twap_offline":
                            continue
                        pairs = [(r["cost_bps"] - base[r["t0"]], r["t0"]) for r in rows if r["t0"] in base]
                        cmp_[f"{pol}_minus_twap_offline:cost_bps"] = block_boot([d for d, _ in pairs], [s for _, s in pairs])
                    cfg["evaluation"][name] = {"policies": {p: summ(r) for p, r in ev.items()}, "against_twap_offline": cmp_}
                doc["configs"].append(cfg)
                print(f"S4 steps {steps} levels {inv}: held-out mean cost bps",
                      {p: round(v["mean_cost_bps"], 3) for p, v in cfg["evaluation"]["held_out"]["policies"].items() if v["mean_cost_bps"] is not None})
        with open(args.out_json, "x") as f:
            json.dump(doc, f, indent=1, default=str)
        print("saved", args.out_json)
    elif args.mode == "march":
        _, stats = prep_march(args.root, args.day, args.out_npz, args.start_s, args.end_s, args.validity, touch=args.touch)
        print("saved", args.out_npz, stats)
    elif args.mode == "arrival-table":
        import json
        from crypto_stat_arb.ems.layer import fit_dynamic_cap_table
        import hashlib
        delays, src, rule = args.delay_s, None, None
        if args.delays_max_s is not None and not args.delays_from:
            ap.error("--delays-max-s needs --delays-from")
        if args.reject_rule_from:
            from new_backtest.profiles import load_profile
            from new_backtest.session_replay import dated_ticks
            prof = load_profile(args.reject_rule_from)
            h, f = (prof.get("execution") or {}).get("hedge") or {}, prof.get("hedge_faults") or {}
            if h.get("cap") != "size_aware" or float(h.get("vol_k") or 0.0) != 0.0:
                ap.error(f"--reject-rule-from {args.reject_rule_from}: only cap size_aware with vol_k 0 is followed (got cap {h.get('cap')!r}, vol_k {h.get('vol_k')!r})")
            rule = {"slack_bps": float(h["slack_bps_floor"]), "max_slip_bps": float(h["max_slip_bps"]), "retry_limit": int(f["max_retries"]), "backoff_s": float(f["retry_backoff_s"]),
                    "tick": float(dated_ticks(args.day)[args.hedge]), "profile": prof["name"]}
        if args.delays_from:
            delays = replay_arrival_delays(args.delays_from, max_s=args.delays_max_s)
            srt = sorted(delays)
            src = {"file": Path(args.delays_from).name, "sha256": hashlib.sha256(Path(args.delays_from).read_bytes()).hexdigest(), "n": len(delays), "kept_up_to_s": args.delays_max_s,
                   "median_s": srt[(len(srt) - 1) // 2], "min_s": srt[0], "max_s": srt[-1], "over_20_ms": sum(1 for x in delays if x > 0.020),
                   "rule": "the k-th queued decision waits delays[k mod n] (file order); SIMULATOR delays: latency preset and simulated reject-and-retry"}
        samples, counts = arrival_samples(args.session_dir, args.size, delays, maker=args.maker, hedge=args.hedge, day=args.day, regimes=args.regimes, features=args.features,
                                          **({"reject_rule": rule} if rule else {}))
        by_send = {k: v for k, v in samples.items() if k[2].startswith("hedge_send:")}
        samples = {k: v for k, v in samples.items() if k not in by_send}
        tier2 = {"arrival_quantiles": (0.5, 0.75, 0.9, 0.95, 0.99), "quantile_min_samples": {0.95: 200, 0.99: 1000}} if args.tier2 else {}
        doc = fit_dynamic_cap_table({}, 0.95, status=ARRIVAL_TABLE_STATUS, delay_basis=args.delay_basis, arrival=samples, min_samples=args.min_samples, **tier2,
                                    source=(f"recorded session of {args.day} (id {Path(args.session_dir).name[:8]}): public prints on {args.maker} (one decision per print message and side) and "
                                            f"the {args.hedge} book, at the recording host's receive time. EXPLORATORY, PROXY: every print stands for a maker fill; no simulated fill is read"))
        if rule:
            parts = []
            for c in ("first_fill", "after_reject"):                  # the same fit, one condition at a time: the regime field of the fit takes regime dimensions only, so the condition is kept apart
                got = fit_dynamic_cap_table({}, 0.95, status=ARRIVAL_TABLE_STATUS, source="-", delay_basis="-", min_samples=args.min_samples,
                                            arrival={(k[0], k[1], "all"): v for k, v in by_send.items() if k[2] == f"hedge_send:{c}"})
                parts += [{**r, "regime": "all", "condition": c} for r in got["arrival_cost"]["rows"]]
            doc["arrival_cost_by_hedge_send"] = {"rows": parts, "quantiles": doc["arrival_cost"]["quantiles"], "min_samples": args.min_samples,
                                                 "note": "NOT read by any run: the replay predicts once per hedge, before it can know whether the first send is rejected, and looks up regime all"}
            doc["reject_rule"] = rule
        if args.features:                                             # 10 Dec (plan Tier 2): the fixed buckets the cells were labelled with
            from crypto_stat_arb.metrics import ARRIVAL_FEATURES
            doc["arrival_cost"]["arrival_features"] = {d: {"cuts": list(c), "buckets": list(n), "status": "ASSUMED (the plan's fixed starting buckets)"} for d, (c, n) in ARRIVAL_FEATURES.items()}
        if args.regimes:                                              # Step 5b (8 Dec): the cuts a run needs to put its own decision in a cell
            doc["arrival_cost"]["regime_boundaries"] = counts.get("regime_boundaries") or {}
            doc["arrival_cost"]["regime_basis"] = counts.get("regime_basis")
        doc.update(fit_end_ts=counts.get("last_ts"), delay_s=args.delay_s, **({"delays_from": src} if src else {}), sample_counts=counts,
                   sample_definition="sgn x (H2 - H3) / P x 10,000: H2, H3 the hedge venue's VWAP for the size at the print's receive time and the delay later; + = against us (impact_prep.arrival_samples)",
                   cap_rows="none: this file carries the arrival-cost block only (the quantile field belongs to cap rows and is unused)")
        with open(args.out_json, "x") as f:                           # a table is never replaced
            json.dump(doc, f, indent=1)
        print("saved", args.out_json, counts)
    else:
        prep_capture(args.session_dir, args.out_npz, args.validity, day=args.day)
        print("saved", args.out_npz)


if __name__ == "__main__":
    main()
