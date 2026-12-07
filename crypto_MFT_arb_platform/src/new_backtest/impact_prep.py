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


class Sampler:
    """The 100 ms grid: at each grid time the last book state before the event that crossed it. A grid point is kept only when both sides are non-empty (14 Nov); with `validity` the
    point also carries its validity code and the book's age. With `touch` (Part C2, 2 Dec; opt-in, so the default arrays are unchanged) each kept point also carries the best bid and ask,
    for the spread at a run's start."""

    def __init__(self, validity=False, touch=False):
        self.t, self.mid, self.dbid, self.dask = [], [], [], []
        self.tr_t, self.tr_p, self.tr_v, self.tr_s, self.tr_xt = [], [], [], [], []
        self.nxt = None
        self.validity = validity
        self.vcode, self.age = [], []
        self.extra = {k: [] for k in ("reach_bid", "reach_ask", "reach_held_bid", "reach_held_ask", "dbid_held", "dask_held")}
        self.touch, self.bid, self.ask = touch, [], []

    def tick(self, ts, book_ready, mid, bid_d, ask_d, vcode=None, age=None, extra=None, touch=None):
        if self.nxt is None:
            self.nxt = ts
        while ts >= self.nxt:
            if book_ready:
                self.t.append(self.nxt); self.mid.append(mid()); self.dbid.append(bid_d()); self.dask.append(ask_d())
                if self.validity:
                    self.vcode.append(vcode(self.nxt)); self.age.append(age(self.nxt))
                    ex = extra() if extra is not None else {}
                    for k in self.extra:
                        self.extra[k].append(ex.get(k, [float("nan")] * len(KS) if k.startswith("d") else float("nan")))
                if self.touch:
                    bb, ba = touch() if touch is not None else (float("nan"), float("nan"))
                    self.bid.append(bb); self.ask.append(ba)
            self.nxt += GRID

    def arrays(self):
        out = dict(t=np.array(self.t), mid=np.array(self.mid), dbid=np.array(self.dbid).reshape(-1, len(KS)), dask=np.array(self.dask).reshape(-1, len(KS)),
                   tr_t=np.array(self.tr_t), tr_xt=np.array(self.tr_xt if self.tr_xt else self.tr_t), tr_p=np.array(self.tr_p), tr_v=np.array(self.tr_v), tr_s=np.array(self.tr_s))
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


def prep_capture(session_dir, out_npz=None, validity=False, profile_name="perp_perp_maker_taker_v1_9", day="2026-10-29", log=print):
    """A recorded live session (14 Nov: the 2026-10-29 capture), both venues L2, through the replay's float view books. NOTE: the 29 Oct recording's files changed on 27 Nov (memory: K3), so a
    re-run need not return the 14 Nov arrays; the 14 Nov npz is the pinned input."""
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
    n = 0
    for ev in iter_recorded_events(Path(session_dir)):
        if isinstance(ev, DerivativeTicker):
            continue
        ts = ev.receive_ts_ns / 1e9
        for fv, smp in S.items():
            v = views[fv]
            smp.tick(ts, v.ready, lambda v=v: v.mid, lambda v=v: depth_all(v, "bid"), lambda v=v: depth_all(v, "ask"), lambda now, v=v: validity_code(v, now), lambda now, v=v: v.age_s(now),
                     lambda v=v: book_extra(v))
        fv = replay._feed_venue(ev.venue); view = views[fv]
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
    res = {v: S[v].arrays() for v in S}
    if out_npz is not None:
        _save_new(out_npz, res)
    return res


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
    args = ap.parse_args(argv)
    if args.mode == "march":
        _, stats = prep_march(args.root, args.day, args.out_npz, args.start_s, args.end_s, args.validity, touch=args.touch)
        print("saved", args.out_npz, stats)
    else:
        prep_capture(args.session_dir, args.out_npz, args.validity, day=args.day)
        print("saved", args.out_npz)


if __name__ == "__main__":
    main()
