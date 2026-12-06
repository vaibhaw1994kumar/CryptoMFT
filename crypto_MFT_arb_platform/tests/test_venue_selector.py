"""Phase E (owner 9 Nov): the venue selector. Costs are worked out by hand in each test; a venue that is down or whose book is not valid is never chosen; fixed mode never changes the venue."""
from __future__ import annotations

import math
import unittest

from crypto_stat_arb.ems.venue_selector import RestHedgeVenue, TakerVenue, assign_rest_hedge, assignment_cost, split_taker


def bybit(**kw):
    base = dict(venue="BYBIT", available=True, maker_bps=-0.5, taker_bps=1.8, hedge_slippage_bps=0.4, adverse_bps=1.0, miss_rate=0.02, miss_loss_bps=20.0, fill_probability=0.30)
    base.update(kw)
    return RestHedgeVenue(**base)


def binance(**kw):
    base = dict(venue="BINANCE", available=True, maker_bps=0.9, taker_bps=0.9, hedge_slippage_bps=0.2, adverse_bps=0.6, miss_rate=0.01, miss_loss_bps=20.0, fill_probability=0.25)
    base.update(kw)
    return RestHedgeVenue(**base)


class AssignmentCostTests(unittest.TestCase):
    def test_cost_is_the_hand_computed_sum_of_its_parts(self):
        c = assignment_cost(bybit(), binance())             # Bybit rests, Binance hedges
        # maker -0.5 + hedge taker 0.9 + hedge slippage 0.2 + adverse 1.0 + miss 0.01 x 20 = 0.2
        self.assertAlmostEqual(c.cost_bps, -0.5 + 0.9 + 0.2 + 1.0 + 0.2)
        self.assertEqual((c.rest, c.hedge), ("BYBIT", "BINANCE"))
        r = assignment_cost(binance(), bybit())             # Binance rests, Bybit hedges
        # maker 0.9 + hedge taker 1.8 + slippage 0.4 + adverse 0.6 + miss 0.02 x 20 = 0.4
        self.assertAlmostEqual(r.cost_bps, 0.9 + 1.8 + 0.4 + 0.6 + 0.4)

    def test_fixed_mode_keeps_the_assignment_and_only_reports_what_dynamic_would_choose(self):
        d = assign_rest_hedge([bybit(), binance()], mode="fixed", fixed=("BINANCE", "BYBIT"))        # the dearer assignment is fixed
        self.assertEqual((d.mode, d.reason, (d.chosen.rest, d.chosen.hedge)), ("fixed", "FIXED", ("BINANCE", "BYBIT")))
        self.assertEqual((d.dynamic_choice.rest, d.dynamic_choice.hedge), ("BYBIT", "BINANCE"))
        self.assertAlmostEqual(d.cost_difference_bps, 4.1 - 1.8)                                      # chosen 4.1, dynamic 1.8
        self.assertEqual(len(d.alternatives), 1)
        same = assign_rest_hedge([bybit(), binance()])                                                # the default: Bybit rests, Binance hedges
        self.assertEqual((same.chosen.rest, same.reason, same.cost_difference_bps), ("BYBIT", "FIXED", 0.0))

    def test_dynamic_mode_takes_the_cheaper_assignment_and_lists_the_other_with_its_cost(self):
        d = assign_rest_hedge([bybit(), binance()], mode="dynamic")
        self.assertEqual((d.reason, d.chosen.rest), ("DYNAMIC_CHEAPEST", "BYBIT"))
        self.assertAlmostEqual(d.alternatives[0].cost_bps, 4.1)
        flipped = assign_rest_hedge([bybit(maker_bps=3.0), binance()], mode="dynamic")               # a dear Bybit maker fee flips it
        self.assertEqual(flipped.chosen.rest, "BINANCE")

    def test_a_venue_that_is_down_or_has_no_valid_book_is_never_chosen(self):
        d = assign_rest_hedge([bybit(), binance(available=False)], mode="dynamic")
        self.assertEqual((d.chosen, d.reason), (None, "NO_AVAILABLE_PAIR"))
        f = assign_rest_hedge([bybit(available=False), binance()], mode="fixed")                      # even a fixed assignment is refused
        self.assertEqual((f.chosen, f.reason), (None, "VENUE_UNAVAILABLE"))
        self.assertIsNone(f.dynamic_choice)

    def test_fill_probability_is_reported_not_folded_into_the_cost(self):
        low = assignment_cost(bybit(fill_probability=0.01), binance())
        high = assignment_cost(bybit(fill_probability=0.90), binance())
        self.assertEqual(low.cost_bps, high.cost_bps)
        self.assertEqual((low.fill_probability, high.fill_probability), (0.01, 0.90))

    def test_bad_input_is_refused(self):
        with self.assertRaises(ValueError):
            assign_rest_hedge([bybit()], mode="fixed")
        with self.assertRaises(ValueError):
            assign_rest_hedge([bybit(), binance()], mode="sometimes")
        with self.assertRaises(ValueError):
            assign_rest_hedge([bybit(), binance()], mode="fixed", fixed=("BYBIT", "OKX"))


class SplitTests(unittest.TestCase):
    def venues(self, **kw):
        a = TakerVenue("A", True, 2.0, ((100.00, 4.0), (100.10, 10.0)), **kw.get("a", {}))
        b = TakerVenue("B", True, 5.0, ((100.05, 8.0),), **kw.get("b", {}))
        return [a, b]

    def test_a_buy_takes_the_next_unit_where_price_plus_fee_is_lowest_and_the_cost_is_hand_computed(self):
        r = split_taker("buy", 10.0, self.venues())
        # effective prices: A 100.00 x 1.0002 = 100.0200 (4), B 100.05 x 1.0005 = 100.100025 (8), A 100.10 x 1.0002 = 100.12002 (10)
        self.assertEqual(r.allocation, {"A": 4.0, "B": 6.0})
        self.assertAlmostEqual(r.average_effective_price, (4 * 100.0200 + 6 * 100.100025) / 10.0, places=9)
        self.assertEqual(r.unfilled, 0.0)
        self.assertEqual(set(r.alternatives), {"A", "B"})
        self.assertAlmostEqual(r.alternatives["A"][0], (4 * 100.0200 + 6 * 100.12002) / 10.0, places=9)     # A alone is dearer
        self.assertLess(r.average_effective_price, r.alternatives["A"][0])

    def test_a_sell_moves_the_price_down_by_the_fee_and_takes_the_highest(self):
        a = TakerVenue("A", True, 2.0, ((100.00, 4.0), (99.90, 10.0)))
        b = TakerVenue("B", True, 5.0, ((99.96, 8.0),))
        r = split_taker("sell", 10.0, [a, b])
        # effective: A 100.00 x 0.9998 = 99.98 (4), B 99.96 x 0.9995 = 99.910020 (8), A 99.90 x 0.9998 = 99.88002
        self.assertEqual(r.allocation, {"A": 4.0, "B": 6.0})
        self.assertAlmostEqual(r.average_effective_price, (4 * 99.98 + 6 * 99.91002) / 10.0, places=9)

    def test_a_notional_limit_moves_the_rest_to_the_other_venue(self):
        r = split_taker("buy", 10.0, self.venues(b={"max_notional": 100.05 * 2.0}))                      # B may take 2 units only
        self.assertAlmostEqual(r.allocation["B"], 2.0)
        self.assertAlmostEqual(r.allocation["A"], 8.0)

    def test_an_unavailable_venue_is_skipped_and_short_depth_is_reported_as_unfilled(self):
        r = split_taker("buy", 10.0, [TakerVenue("A", True, 2.0, ((100.0, 3.0),)), TakerVenue("B", False, 0.0, ((99.0, 50.0),))])
        self.assertEqual((r.allocation, r.unfilled), ({"A": 3.0}, 7.0))
        self.assertNotIn("B", r.alternatives)
        none = split_taker("buy", 1.0, [TakerVenue("A", False, 2.0, ((100.0, 3.0),))])
        self.assertTrue(math.isnan(none.average_effective_price))
        self.assertEqual(none.unfilled, 1.0)

    def test_bad_side_is_refused(self):
        with self.assertRaises(ValueError):
            split_taker("hold", 1.0, self.venues())

    # ---- Build instructions of 7 Dec, Step 3a: the walk says what it consumed -------------------------------------------------------------------------------------------------
    def test_step3a_two_venues_per_venue_price_fee_and_the_levels_consumed_reconcile_by_hand(self):
        """Buy 6. A: asks 100.00 x 2, 100.10 x 5, taker 5 bps. B: asks 100.02 x 3, 100.20 x 5, taker 1 bp.
        After fee: B 100.02 -> 100.030002 (3), A 100.00 -> 100.05 (2), A 100.10 -> 100.15005 (1 of 5), B 100.20 -> 100.21002 (not reached)."""
        a = TakerVenue("A", True, 5.0, ((100.00, 2.0), (100.10, 5.0)))
        b = TakerVenue("B", True, 1.0, ((100.02, 3.0), (100.20, 5.0)))
        r = split_taker("buy", 6.0, [a, b])
        self.assertEqual((r.allocation, r.unfilled, r.refusal), ({"B": 3.0, "A": 3.0}, 0.0, ""))
        self.assertEqual([(v, p, q) for v, p, _e, q in r.levels_consumed], [("B", 100.02, 3.0), ("A", 100.00, 2.0), ("A", 100.10, 1.0)])
        for got, want in zip([e for _v, _p, e, _q in r.levels_consumed], [100.030002, 100.05, 100.15005]):
            self.assertAlmostEqual(got, want, places=9)
        self.assertAlmostEqual(r.per_venue["A"]["average_price"], 300.10 / 3.0, places=9)                 # (2 x 100.00 + 1 x 100.10) / 3
        self.assertAlmostEqual(r.per_venue["A"]["fee"], 300.10 * 0.0005, places=9)                        # 0.15005
        self.assertAlmostEqual(r.per_venue["B"]["average_price"], 100.02, places=9)
        self.assertAlmostEqual(r.per_venue["B"]["fee"], 300.06 * 0.0001, places=9)                        # 0.030006
        self.assertEqual((r.per_venue["A"]["quantity"], r.per_venue["A"]["taker_bps"], r.per_venue["B"]["quantity"], r.per_venue["B"]["taker_bps"]), (3.0, 5.0, 3.0, 1.0))
        self.assertAlmostEqual(r.per_venue["A"]["average_effective_price"], (2 * 100.05 + 100.15005) / 3.0, places=9)
        self.assertEqual(r.far_touch, 100.00)                                                             # the best ask over both venues, before fee
        # everything reconciles: quantities, notional plus fees = quantity x the average price after fee
        self.assertAlmostEqual(sum(v["quantity"] for v in r.per_venue.values()), 6.0, places=12)
        paid = sum(v["quantity"] * v["average_price"] + v["fee"] for v in r.per_venue.values())
        self.assertAlmostEqual(paid, 600.340056, places=9)                                                # 600.16 of notional + 0.180056 of fees
        self.assertAlmostEqual(r.average_effective_price, 600.340056 / 6.0, places=9)
        self.assertAlmostEqual(sum(e * q for _v, _p, e, q in r.levels_consumed), paid, places=9)

    def test_step3a_three_venues_a_sell_and_a_book_that_cannot_fill(self):
        """Sell 10. A: bids 50.00 x 4, taker 2 bps -> 49.99 after fee. B: bids 50.01 x 3, taker 10 bps -> 49.95999. C: bids 49.98 x 2, taker 0 -> 49.98. D is down.
        Order taken: A 4, C 2, B 3 = 9; 1 is left: DEPTH_SHORT, never a silent partial. A sell's fee lowers what is received."""
        venues = [TakerVenue("A", True, 2.0, ((50.00, 4.0),)), TakerVenue("B", True, 10.0, ((50.01, 3.0),)), TakerVenue("C", True, 0.0, ((49.98, 2.0),)), TakerVenue("D", False, 0.0, ((60.0, 100.0),))]
        r = split_taker("sell", 10.0, venues)
        self.assertEqual([(v, q) for v, _p, _e, q in r.levels_consumed], [("A", 4.0), ("C", 2.0), ("B", 3.0)])
        self.assertEqual((r.allocation, r.refusal), ({"A": 4.0, "C": 2.0, "B": 3.0}, "DEPTH_SHORT"))
        self.assertAlmostEqual(r.unfilled, 1.0, places=12)
        self.assertEqual(r.far_touch, 50.01)                                                              # the best bid over the venues that are up
        self.assertAlmostEqual(r.per_venue["B"]["fee"], 150.03 * 0.0010, places=9)                        # 0.15003
        self.assertAlmostEqual(r.per_venue["B"]["average_effective_price"], 50.01 * 0.999, places=9)      # 49.95999
        self.assertEqual(r.per_venue["C"]["fee"], 0.0)
        received = sum(v["quantity"] * v["average_price"] - v["fee"] for v in r.per_venue.values())
        self.assertAlmostEqual(received, 200.0 - 0.04 + 99.96 + 150.03 - 0.15003, places=9)                # 449.79997
        self.assertAlmostEqual(r.average_effective_price, 449.79997 / 9.0, places=9)
        self.assertNotIn("D", r.per_venue)

    def test_step3a_no_venue_and_a_notional_limit(self):
        none = split_taker("buy", 1.0, [TakerVenue("A", False, 2.0, ((100.0, 3.0),)), TakerVenue("B", True, 2.0, ())])
        self.assertEqual((none.refusal, none.per_venue, none.levels_consumed, none.unfilled), ("NO_VENUE", {}, (), 1.0))
        self.assertTrue(math.isnan(none.far_touch))
        r = split_taker("buy", 5.0, [TakerVenue("A", True, 0.0, ((100.0, 10.0),), max_notional=200.0)])   # the venue's limit allows 2 units
        self.assertEqual((r.allocation, r.refusal), ({"A": 2.0}, "DEPTH_SHORT"))
        self.assertAlmostEqual(r.unfilled, 3.0, places=12)


if __name__ == "__main__":
    unittest.main()


class D4SplitHedgeCorrelatedFailures(unittest.TestCase):
    """Phase 3 D4 (owner 25 Nov "GO"): a split hedge across venues with correlated failures and ONE parent residual. Fake venues, three of them (Bybit rests; Binance and OKX hedge). Pure functions:
    not wired into the OMS hedge chain (routing.mode split stays refused)."""

    def venues(self, bin_depth=0.6, okx_depth=1.0, bin_avail=True):
        from crypto_stat_arb.ems.venue_selector import TakerVenue
        # a SELL hedge takes bids: each venue's levels from the touch outward, falling
        return [TakerVenue("BYBIT", True, 5.5, ((100.0, 5.0),)), TakerVenue("BINANCE", bin_avail, 4.5, ((100.0, bin_depth), (99.8, 5.0))),
                TakerVenue("OKX", True, 5.0, ((99.98, okx_depth), (99.7, 5.0)))]

    def test_the_hedge_is_split_across_the_hedge_venues_never_on_the_resting_venue(self):
        from crypto_stat_arb.ems.venue_selector import split_hedge
        out = split_hedge("BYBIT", "SOL-USDT-PERP", "sell", 1.2, self.venues())
        self.assertEqual(out["excluded"], ["BYBIT"])
        self.assertNotIn("BYBIT", out["pieces"])
        self.assertEqual(out["reason"], "SPLIT")
        self.assertAlmostEqual(sum(out["pieces"].values()), 1.2)
        self.assertEqual(set(out["pieces"]), {"BINANCE", "OKX"})

    def test_a_different_contract_on_the_resting_venue_may_hedge(self):
        from crypto_stat_arb.ems.venue_selector import split_hedge
        out = split_hedge("BYBIT", "SOL-USDT-PERP", "sell", 0.5, self.venues(), instruments={"BYBIT": "SOL-USDC-PERP"})
        self.assertEqual(out["excluded"], [])

    def test_one_parent_residual_across_venues_and_a_retry_only_where_nothing_failed(self):
        from crypto_stat_arb.ems.venue_selector import settle_split_hedge
        r = settle_split_hedge(1.2, {"BINANCE": {"sent": 0.6, "filled": 0.6, "failure": ""}, "OKX": {"sent": 0.6, "filled": 0.2, "failure": "ioc_unfilled"}}, hedge_venues=["BINANCE", "OKX"])
        self.assertAlmostEqual(r["residual"], 0.4)                                # one number for the parent: 1.2 less 0.6 and 0.2
        self.assertEqual((r["action"], r["retry_venues"], r["correlated"]), ("RETRY", ["BINANCE"], False))

    def test_a_failure_takes_its_correlation_group_out_and_the_residual_goes_to_the_unwind(self):
        from crypto_stat_arb.ems.venue_selector import settle_split_hedge
        r = settle_split_hedge(1.2, {"BINANCE": {"sent": 0.6, "filled": 0.0, "failure": "venue_down"}, "OKX": {"sent": 0.6, "filled": 0.5, "failure": ""}},
                               correlation_groups={"BINANCE": "region-a", "OKX": "region-a"}, hedge_venues=["BINANCE", "OKX"])
        self.assertAlmostEqual(r["residual"], 0.7)
        self.assertEqual((r["action"], r["correlated"]), ("UNWIND", True))
        self.assertEqual(r["excluded"]["OKX"], "CORRELATED:region-a")

    def test_the_same_non_retryable_cause_on_two_venues_is_correlated_even_without_groups(self):
        from crypto_stat_arb.ems.venue_selector import settle_split_hedge
        r = settle_split_hedge(1.0, {"BINANCE": {"sent": 0.5, "filled": 0.0, "failure": "margin_insufficient"}, "OKX": {"sent": 0.5, "filled": 0.0, "failure": "margin_insufficient"}},
                               hedge_venues=["BINANCE", "OKX", "DERIBIT"])
        self.assertEqual((r["action"], r["correlated"]), ("UNWIND", True))
        self.assertTrue(r["excluded"]["DERIBIT"].startswith("CORRELATED_SAME_CAUSE"))

    def test_fully_hedged_and_an_over_hedge_is_reported_not_hidden(self):
        from crypto_stat_arb.ems.venue_selector import settle_split_hedge
        r = settle_split_hedge(1.0, {"BINANCE": {"sent": 0.6, "filled": 0.6, "failure": ""}, "OKX": {"sent": 0.5, "filled": 0.5, "failure": ""}})
        self.assertEqual((r["action"], r["residual"]), ("HEDGED", 0.0))
        self.assertAlmostEqual(r["over_hedged"], 0.1)

    def test_no_hedge_venue_left_is_unplaced(self):
        from crypto_stat_arb.ems.venue_selector import split_hedge
        from crypto_stat_arb.ems.venue_selector import TakerVenue
        out = split_hedge("BYBIT", "SOL-USDT-PERP", "sell", 1.0, [TakerVenue("BYBIT", True, 5.5, ((100.0, 5.0),))])
        self.assertEqual((out["pieces"], out["unplaced"], out["reason"]), ({}, 1.0, "NO_HEDGE_VENUE"))

    def test_d4_rules_every_piece_on_its_lot_and_minimum_and_what_is_left_goes_to_the_cheapest_venue(self):
        """26 Nov (D4 wiring): the OMS passes each venue's (lot, min_qty, min_notional). A piece under its venue's minimum moves on; a remainder goes to the cheapest venue that takes it."""
        from crypto_stat_arb.ems.venue_selector import split_hedge
        rules = {"BINANCE": (0.1, 0.1, 5.0), "OKX": (0.01, 0.01, 5.0)}
        out = split_hedge("BYBIT", "SOL-USDT-PERP", "sell", 1.2, self.venues(), rules=rules)      # BINANCE 0.6 at 100 is the cheapest touch after fees, OKX takes the rest
        self.assertEqual((out["pieces"], out["unplaced"]), ({"BINANCE": 0.6, "OKX": 0.6}, 0.0))
        out = split_hedge("BYBIT", "SOL-USDT-PERP", "sell", 1.2, self.venues(), rules={"BINANCE": (0.1, 0.7, 5.0), "OKX": (0.01, 0.01, 5.0)})
        self.assertEqual((out["pieces"], out["unplaced"]), ({"OKX": 1.2}, 0.0))             # BINANCE's 0.6 is under its 0.7 minimum: it moves to the cheapest venue that can take it (OKX)
        out = split_hedge("BYBIT", "SOL-USDT-PERP", "sell", 0.05, self.venues(), rules={"BINANCE": (0.1, 0.1, 5.0), "OKX": (0.01, 0.1, 5.0)})
        self.assertEqual((out["pieces"], out["unplaced"]), ({}, 0.05))                      # under every venue's minimum: unplaced (the OMS's lot-residual path)
