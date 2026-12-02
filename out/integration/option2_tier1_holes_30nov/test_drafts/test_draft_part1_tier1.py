"""DRAFT tests (30 Nov, option2_tier1_holes_30nov), Part 1: Tier 1 consistency between the strategy's float view-book walk and the OMS core-book walk / reach.
Not in tests/: the build session adds them later. Run read-only from crypto_MFT_arb_platform/:
    python3.12 -I -B -m pytest -p no:cacheprovider ../out/integration/option2_tier1_holes_30nov/test_drafts/test_draft_part1_tier1.py -q
SYNTHETIC books. Each test names the item. One test is an expectedFailure: it pins a difference found on 30 Nov (B01 boundary) and turns green once fixed.
"""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

TESTS = Path("/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/tests")
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "src"))

from crypto_stat_arb.ems.layer import hedge_cap_on_grid, hedge_cap_size_aware                          # noqa: E402
from crypto_stat_arb.models import Side                                                               # noqa: E402
from crypto_stat_arb.simulation.order_book import OrderBook, core_book_from_float, float_mirror        # noqa: E402
from crypto_stat_arb.simulation.venue_state import VenueState                                         # noqa: E402
from crypto_stat_arb.strategies.arb_strategy import ArbConfig, CrossVenueArbStrategy, InventoryBook   # noqa: E402

NOW, TICK = 100.0, D("0.01")
BIDS = {100.30: 0.5, 100.29: 2.0, 100.28: 5.0, 100.25: 40.0}
ASKS = {100.31: 0.7, 100.32: 1.3, 100.34: 6.0, 100.40: 30.0}


def strategy(**kw):
    venues = {"bybit": SimpleNamespace(fees=SimpleNamespace(maker_bps=-0.5, taker_bps=5.5)), "binance": SimpleNamespace(fees=SimpleNamespace(maker_bps=2.0, taker_bps=5.0))}
    cfg = dict(mode="maker_taker", maker_venues=("bybit",), profile="perp_perp_maker_taker_v1", entry_hedge_price="vwap", max_clip_base=1000.0, max_position_base=1000.0,
               depth_utilisation=0.5, max_walk_bps=2.0, safety_buffer_bps=0.5, min_net_edge_bps=1.0, max_touch_age_s=60.0)
    cfg.update(kw)
    return CrossVenueArbStrategy("SOLUSDT", venues, ArbConfig(**cfg))


def pair(bids, asks):
    view = float_mirror("binance", "SOLUSDT", bids, asks, NOW)
    return view, core_book_from_float("BINANCE", "SOL-USDT-PERP", view, int(NOW * 1e9))


def oms_size_aware(core, side, qty, slack=5.0, max_slip=15.0):
    """OMS._size_aware_cap (oms.py:5034-5042), vol_k 0: (cap, binds, covered, levels, fallback, deepest)."""
    touch = core.best_ask if side == Side.BUY else core.best_bid
    deepest, covered, n = core.reach(side, qty)
    fallback = n <= 1 and covered < qty
    if fallback or deepest is None:
        return hedge_cap_on_grid(side.value, touch, slack, TICK), False, covered, n, fallback, deepest
    cap, binds = hedge_cap_size_aware(side.value, touch, deepest, slack, 0.0, max_slip, TICK)
    return cap, binds, covered, n, fallback, deepest


class B01SameBookSameAnswer(unittest.TestCase):
    def test_filled_vwap_and_worst_price_agree_on_both_sides_across_levels(self):
        view, core = pair(BIDS, ASKS)
        for vs, cs in (("ask", Side.BUY), ("bid", Side.SELL)):
            for qty in (0.5, 2.0, 5.0, 7.5, 30.0):                                                    # inside the visible depth of both sides (bids 47.5, asks 38)
                w = view.walk(vs, qty)
                f, v = core.walk(cs, D(repr(qty)), D("Infinity") if cs == Side.BUY else D("0"))
                deepest, covered, _ = core.reach(cs, D(repr(qty)))
                self.assertAlmostEqual(w.filled_qty, float(f), places=12, msg=(vs, qty))
                self.assertAlmostEqual(w.vwap, float(v), places=10, msg=(vs, qty))
                self.assertEqual(D(repr(w.worst_price)), deepest, (vs, qty))                       # the worst marginal price is the reach's deepest level
                self.assertEqual(D(repr(w.filled_qty)), covered, (vs, qty))
                self.assertEqual(CrossVenueArbStrategy._hedge_vwap_view(view, vs, qty).best_bid, w.vwap)   # the entry / quote_validity walk is this walk

    def test_the_hedge_ioc_at_the_oms_cap_fills_what_the_strategy_priced(self):
        view, core = pair(BIDS, ASKS)
        for vs, cs in (("ask", Side.BUY), ("bid", Side.SELL)):
            for qty in (0.5, 2.0, 5.0):
                cap, *_ = oms_size_aware(core, cs, D(repr(qty)))
                f, v = core.walk(cs, D(repr(qty)), cap)
                self.assertEqual(f, D(repr(qty)), (vs, qty))
                self.assertAlmostEqual(float(v), view.walk(vs, qty).vwap, places=10)

    # was @unittest.expectedFailure (30 Nov); passes since Step 4 P1 put the bound on the price grid (core 38173e9, 2 Dec)
    def test_c3_and_the_oms_cap_agree_at_a_bound_that_lands_on_the_grid(self):
        # FOUND 30 Nov: touch 100.00 (also 80.00, 120.00), 15 bps. Decimal 100.00 x (1 - 0.0015) = 99.85, float 100.0 x (1 - 15/1e4) = 99.85000000000001, so C3's depth_within
        # (arb_strategy.py:797-799) drops the 99.85 level that the OMS cap (hedge_cap_on_grid) includes. C3 says "short" while the IOC at the cap fills in full.
        view, core = pair({100.00: 1.0, 99.85: 50.0, 99.50: 100.0}, {100.01: 100.0})
        s = strategy(entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0)
        cap = hedge_cap_on_grid("sell", D("100.00"), 15.0, TICK)
        self.assertEqual(core.walk(Side.SELL, D("10"), cap)[0], D("10"))
        self.assertIsNone(s._hedge_depth_at_cap(view, "bid", 10.0))


class B02SizeAboveVisibleDepth(unittest.TestCase):
    def test_the_strategy_never_prices_a_size_the_book_cannot_fill(self):
        view, _ = pair({100.30: 0.5, 100.29: 2.0}, {100.31: 10.0})
        self.assertIsNone(CrossVenueArbStrategy._hedge_vwap_view(view, "bid", 5.0))
        self.assertTrue(view.walk("bid", 5.0).exhausted)

    def test_quote_validity_never_returns_a_full_fill_edge_for_a_size_above_depth(self):
        books = {"bybit": float_mirror("bybit", "SOLUSDT", {100.20: 10.0}, {100.30: 10.0}, NOW), "binance": float_mirror("binance", "SOLUSDT", {100.30: 0.5, 100.29: 2.0}, {100.40: 10.0}, NOW)}
        for rule, want in (("off", (True, None, "hedge_depth_unknown")), ("entry_checks", (False, None, "stale_rule:hedge_depth_short"))):
            s = strategy(stale_quote_rule=rule, quote_withdraw=True, max_book_age_s=1000.0, max_spread_bps=1000.0)
            self.assertEqual(s.quote_validity("bybit", "buy", 100.20, 5.0, books, NOW), want, rule)          # off: the quote is KEPT unpriced (v1_18); on: withdrawn

    def test_the_oms_cap_on_a_short_multi_level_book_is_not_flagged_and_the_one_level_book_is(self):
        # B02, hedge cap: with 2+ levels and covered < qty the size-aware cap is the deepest level - slack, with no insufficient-depth flag (only covered_qty in the ledger event);
        # with one level it falls back to touch_slack and is counted (hedge_cap_depth_fallback). The IOC then takes what is there and the OMS tracks the rest (B06).
        _, core2 = pair({100.30: 0.5, 100.29: 2.0}, {100.31: 10.0})
        cap, binds, covered, n, fallback, deepest = oms_size_aware(core2, Side.SELL, D("5"))
        self.assertEqual((covered, n, fallback, deepest), (D("2.5"), 2, False, D("100.29")))
        self.assertEqual(core2.walk(Side.SELL, D("5"), cap)[0], D("2.5"))                                 # never more than visible
        _, core1 = pair({100.30: 0.5}, {100.31: 10.0})
        cap1, _, covered1, n1, fallback1, _ = oms_size_aware(core1, Side.SELL, D("5"))
        self.assertEqual((covered1, n1, fallback1, cap1), (D("0.5"), 1, True, hedge_cap_on_grid("sell", D("100.30"), 5.0, TICK)))


class OwnUnrefilledTakes(unittest.TestCase):
    """The view book's overlay mechanism (order_book.py:552-599, 525-538). DORMANT on the session path: the only writer is fill_engine.TakerExecutor (fill_engine.py:127),
    used by backtester.py:693 only; session_replay.py:235 turns own_overlay on for the views but nothing fills them."""

    def overlay_book(self):
        ob = OrderBook("binance", "SOLUSDT", own_overlay=True)
        ob.apply_snapshot([[100.30, 3.0], [100.29, 3.0], [100.28, 3.0]], [[100.40, 10.0]], NOW)
        ob.consume_overlay("bid", 4.0)
        return ob

    def test_walk_subtracts_our_takes_and_depth_within_does_not(self):
        ob = self.overlay_book()
        self.assertEqual(ob.depth_within("bid", 100.30 - 100.30 * 2.0 / 1e4), 9.0)
        w = ob.walk("bid", 5.0)
        self.assertEqual((w.filled_qty, w.worst_price), (5.0, 100.28))
        self.assertAlmostEqual(w.vwap, (2 * 100.29 + 3 * 100.28) / 5)

    def test_sizing_and_c3_read_depth_within_and_the_edge_reads_the_walk(self):
        ob = self.overlay_book()
        s = strategy(entry_hedge_depth_check="refuse_short", entry_hedge_depth_cap_bps=15.0)
        self.assertEqual(s._tradeable_depth(ob, "bid", ob.best_bid), 4.5)                       # sized on 9.0 visible, not the 5.0 left to us
        self.assertIsNone(s._hedge_depth_at_cap(ob, "bid", 6.0))                                # C3 admits 6.0 ...
        self.assertIsNone(CrossVenueArbStrategy._hedge_vwap_view(ob, "bid", 6.0))               # ... the edge walk cannot price it

    def test_an_entry_sized_on_depth_within_is_refused_by_its_own_walk(self):
        maker = float_mirror("bybit", "SOLUSDT", {100.10: 10.0}, {100.45: 10.0}, NOW)
        ob = OrderBook("binance", "SOLUSDT", own_overlay=True)
        ob.apply_snapshot([[100.50, 10.0]], [[100.60, 10.0]], NOW)
        ob.consume_overlay("bid", 8.0)                                                         # 2.0 left to us; 0.5 x 10 = 5.0 sized
        s = strategy()
        sig = s._evaluate_maker_taker("bybit", "binance", {"bybit": maker, "binance": ob}, {v: VenueState(v) for v in ("bybit", "binance")}, InventoryBook(), NOW)
        self.assertIsNone(sig)
        self.assertEqual(s.rejects["no_depth"], 1)                                             # refused (no_depth), never priced as a full fill

    def test_the_session_path_never_fills_the_view_overlay(self):
        import re
        src = TESTS.parent / "src"
        writers = [p for p in (src / "crypto_stat_arb").rglob("*.py") if "crypto_MFT_arb_platform" not in str(p.relative_to(src / "crypto_stat_arb")) and re.search(r"\.consume_overlay\(", p.read_text())]
        self.assertEqual(sorted(p.name for p in writers), ["fill_engine.py"])                  # TakerExecutor only; it is not on the session path
        self.assertNotIn("TakerExecutor", (src / "new_backtest" / "session_replay.py").read_text())


if __name__ == "__main__":
    unittest.main()
