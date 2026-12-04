"""Parity close-out (owner 4 Dec), run wrapper, no reusable logic: paper's FIRST stage E signal (event received 4.9 ms before paper's decision) is evaluated by the clock-ON replay on the same
event with the same touch prices, and refused no_edge. This records, for every evaluation within 50 ms of that event, the strategy's funding term and the funding rates it holds, and the
net edge it computed (monkeypatches in this wrapper only; read-only on the paper run). Only the first 11 minutes of the recording are replayed (the signal is 635.5 s in).
Usage (from the frozen code's crypto_MFT_arb_platform, PYTHONPATH=src): step10b_first_signal_terms.py RUN_DIR DATE OUT"""
import json
import sys
from pathlib import Path

from crypto_stat_arb.strategies import arb_strategy as arb

run, date, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
_T0 = 1796320415.9185586
LO, HI = _T0 - 0.0049 - 0.05, _T0 - 0.0049 + 0.05
rows = []
o_fund = arb.CrossVenueArbStrategy._funding_holding_bps


def fund(self, maker_venue, taker_venue, side, now):
    v = o_fund(self, maker_venue, taker_venue, side, now)
    if LO <= now <= HI:
        rows.append({"now_s": round(now - _T0, 4), "maker": maker_venue, "taker": taker_venue, "side": side, "funding_term_bps": v, "constant_bps": self.config.funding_holding_bps,
                     "expected_holding_s": self.config.funding_expected_holding_s, "horizon": self.config.funding_horizon,
                     "rates": {k: [x[0], x[1], round(x[2] - _T0, 3)] for k, x in getattr(self, "_funding_rates", {}).items()}, "best_edge_seen_bps": self.best_edge_seen_bps})
    return v


arb.CrossVenueArbStrategy._funding_holding_bps = fund
o_move, o_limit = arb.CrossVenueArbStrategy._hedge_move_bps, arb.CrossVenueArbStrategy._quote_limit
_last = {}


def move(self, side, maker_venue, taker_venue, books, *a, **k):
    v = o_move(self, side, maker_venue, taker_venue, books, *a, **k)
    _last["move"] = {"side": side, "move_bps": v,
                     "views": {k: {"bid": b.best_bid, "ask": b.best_ask, "bid_size": b.level_size("bid", b.best_bid) if hasattr(b, "level_size") else None,
                                   "ask_size": b.level_size("ask", b.best_ask) if hasattr(b, "level_size") else None} for k, b in books.items()}}
    return v


def limit(self, side, price_px, fee_bps, move_bps=None, funding_bps=None):
    v = o_limit(self, side, price_px, fee_bps, move_bps, funding_bps)
    if rows and side == "bid":
        rows[-1].setdefault("quote_limit", []).append({"price_px": price_px, "fee_bps": fee_bps, "move_bps": move_bps, "funding_bps": funding_bps, "max_px_unrounded": v,
                                                       "move_detail": _last.get("move")})
    return v


arb.CrossVenueArbStrategy._hedge_move_bps = move
arb.CrossVenueArbStrategy._quote_limit = limit
from new_backtest.batch_backtest import session_main  # noqa: E402

PAPER_TIME = ["recorded_truth_books=false", "session_cancel_time_basis=false", "session_equal_time_policy=false", "rpi_flag_any_case=false",
              "markout_resolve=touch_change", "markout_mid_max_age_s=null", "session_monotonic_clock=true"]
session_main(["perp_perp_maker_taker_v1_19", str(out / "replay_first_11min_b"), "11", "--recording", str(run / "live" / "a2"), "--date", date, "--dataset", "none",
              *[x for s in PAPER_TIME for x in ("--set", s)], "--case", "parity close-out step 10b: first signal terms",
              "--label", "parity close-out step 10b: the first 11 minutes of the stage E paper recording, funding term traced"])
(out / "step10b_first_signal_terms.json").write_text(json.dumps({"label": "parity close-out step 10b (EXPLORATORY): the replay's funding term at paper's first signal", "rows": rows}, indent=1, default=str))
print(json.dumps(rows[:6], indent=1, default=str))
