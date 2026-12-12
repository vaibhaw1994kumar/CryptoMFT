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


class Step7PlanChoice(unittest.TestCase):
    """Build instructions of 7 Dec, Step 7a to 7c (taking only). split_hedge(plans=...) builds the candidate plans of one hedge (each venue alone; all together; each price cap; one shot or
    chunks) and scores each with J = expected cost + l_tail x tail + l_residual x unhedged residual + l_deadline x P(miss the deadline). SYNTHETIC books, hand-calculated.
    The hedge BUYS 2.0. A (taker 2 bps): asks 100.00 x 1.0, 100.10 x 5.0. B (taker 5 bps): asks 100.02 x 2.0, 100.20 x 5.0. The reference is the best ask over the venues, 100.00.
    After the fee: A 100.00 -> 100.02 (2 bps), A 100.10 -> 100.12002; B 100.02 -> 100.07001 (7.001 bps), B 100.20 -> 100.2501. Cap 5 bps = 100.05; cap 15 bps = 100.15."""

    WEIGHTS = {"tail": 0.5, "residual": 20.0, "deadline": 10.0, "label": "ASSUMED (test)"}

    @staticmethod
    def venues():
        return [TakerVenue("A", True, 2.0, ((100.00, 1.0), (100.10, 5.0))), TakerVenue("B", True, 5.0, ((100.02, 2.0), (100.20, 5.0)))]

    def choose(self, **plans):
        from crypto_stat_arb.ems.venue_selector import split_hedge
        base = {"caps_bps": [5.0, 15.0], "chunks": [1], "chunk_interval_s": 0.5, "deadline_s": 2.0, "weights": self.WEIGHTS}
        return split_hedge("M", "X", "buy", 2.0, self.venues(), plans={**base, **plans})

    def test_without_plans_the_answer_is_as_before_and_with_plans_the_pieces_do_not_move(self):
        from crypto_stat_arb.ems.venue_selector import split_hedge
        before = split_hedge("M", "X", "buy", 2.0, self.venues())
        self.assertNotIn("plan_choice", before)
        self.assertEqual({k: v for k, v in self.choose().items() if k != "plan_choice"}, before)

    def test_each_venue_alone_and_the_split_at_two_caps_are_scored_by_hand(self):
        pc = self.choose()["plan_choice"]
        self.assertEqual(pc["reference_price"], 100.0)
        c = {x["name"]: x for x in pc["candidates"]}
        self.assertEqual(sorted(c), ["single:A@15/1", "single:A@5/1", "single:B@15/1", "single:B@5/1", "split@15/1", "split@5/1"])
        a5 = c["single:A@5/1"]                                   # only A's 1.0 at 100.00 is inside 100.05: half is left
        self.assertAlmostEqual(a5["expected_cost_bps"], 2.0)
        self.assertAlmostEqual(a5["ceiling_bps"], 7.001)         # an IOC at the cap pays at most 100.05 x 1.0002 = 100.07001: cap 5 + fee 2 + their product 0.001
        self.assertAlmostEqual(a5["tail_bps"], 5.001)            # no fitted arrival row: the bound, ceiling less expected
        self.assertEqual((a5["tail_basis"], a5["residual_share"], a5["p_miss_deadline"], a5["pieces"]), ("BOUND", 0.5, 0.0, {"A": 1.0}))
        self.assertAlmostEqual(a5["j_bps"], 2.0 + 0.5 * 5.001 + 20.0 * 0.5)                    # 14.5005
        b5 = c["single:B@5/1"]                                   # 2.0 at 100.02 -> 100.07001 after the 5 bps fee: 7.001 bps
        self.assertAlmostEqual(b5["expected_cost_bps"], 7.001)
        self.assertAlmostEqual(b5["ceiling_bps"], 10.0025)       # 5 + 5 + 0.0025
        self.assertAlmostEqual(b5["j_bps"], 7.001 + 0.5 * (10.0025 - 7.001))                   # 8.50175
        s5 = c["split@5/1"]                                      # A 1.0 at 100.02 and B 1.0 at 100.07001: 100.045005, 4.5005 bps; ceiling 0.5 x 7.001 + 0.5 x 10.0025 = 8.50175
        self.assertEqual(s5["pieces"], {"A": 1.0, "B": 1.0})
        self.assertAlmostEqual(s5["expected_cost_bps"], 4.5005)
        self.assertAlmostEqual(s5["ceiling_bps"], 8.50175)
        self.assertAlmostEqual(s5["j_bps"], 4.5005 + 0.5 * (8.50175 - 4.5005))                 # 6.501125
        a15 = c["single:A@15/1"]                                 # A alone to 100.15: 1.0 at 100.02 and 1.0 at 100.12002 = 100.07001: 7.001 bps; ceiling 15 + 2 + 0.003
        self.assertAlmostEqual(a15["expected_cost_bps"], 7.001)
        self.assertAlmostEqual(a15["j_bps"], 7.001 + 0.5 * (17.003 - 7.001))                   # 12.002
        self.assertAlmostEqual(c["single:B@15/1"]["j_bps"], 7.001 + 0.5 * (20.0075 - 7.001))   # 13.50425
        self.assertAlmostEqual(c["split@15/1"]["j_bps"], 4.5005 + 0.5 * (18.50525 - 4.5005))   # the same fill as at cap 5, a wider cap: 11.502875
        self.assertEqual(pc["chosen"], "split@5/1")
        self.assertIn("single:B@5/1", pc["why"])                 # the runner-up is named, with the gap
        self.assertAlmostEqual(pc["margin_bps"], 8.50175 - 6.501125)
        self.assertEqual([x["name"] for x in pc["candidates"]][0], "split@5/1")                # kept in the order of the score, every rejected one with its terms
        self.assertEqual(self.choose()["plan_choice"], pc)       # the same inputs give the same choice

    def test_fitted_arrival_rows_move_the_expected_cost_and_the_tail(self):
        arrival = {"A": {"arrival_bps": {"p50": 0.5, "p75": 1.0, "p95": 3.0}, "confidence": "fitted"}, "B": {"arrival_bps": {"p50": 1.0, "p75": 2.0, "p95": 4.0}, "confidence": "fitted"}}
        s5 = {x["name"]: x for x in self.choose(arrival=arrival)["plan_choice"]["candidates"]}["split@5/1"]
        self.assertAlmostEqual(s5["expected_cost_bps"], 4.5005 + 0.75)                         # the walk plus the p50 by quantity share (0.5 x 0.5 + 0.5 x 1.0)
        self.assertAlmostEqual(s5["tail_bps"], (4.5005 + 3.5) - 5.2505)                        # walk + p95 (3.5) = 8.0005, under the ceiling 8.50175; less the expected cost: 2.75
        self.assertEqual(s5["tail_basis"], "FITTED")
        self.assertAlmostEqual(s5["j_bps"], 5.2505 + 0.5 * 2.75)
        stale = {**arrival, "B": {"arrival_bps": {"p50": 1.0, "p75": 2.0, "p95": 4.0}, "confidence": "stale"}}      # anything but fitted is not used: the bound again
        s5 = {x["name"]: x for x in self.choose(arrival=stale)["plan_choice"]["candidates"]}["split@5/1"]
        self.assertEqual((s5["tail_basis"], round(s5["expected_cost_bps"], 6)), ("BOUND", 4.5005))

    def test_chunks_pay_for_waiting_and_a_schedule_past_the_deadline_is_a_miss(self):
        c = {x["name"]: x for x in self.choose(chunks=[1, 2])["plan_choice"]["candidates"]}
        s2 = c["split@5/2"]                                      # two chunks of 1.0, each priced on the book now: A's 1.0 at 100.02 = 2 bps (ASSUMED: the book refills between chunks)
        self.assertAlmostEqual(s2["expected_cost_bps"], 2.0)
        self.assertAlmostEqual(s2["residual_share"], 0.5 * (2 - 1) / (2 * 2.0))                 # waiting: interval 0.5 s x (n - 1) / (2 x deadline 2.0 s) = 0.125
        self.assertEqual(s2["p_miss_deadline"], 0.0)
        self.assertEqual(s2["pieces"], {"A": 2.0})
        self.assertAlmostEqual(s2["j_bps"], 2.0 + 0.5 * (7.001 - 2.0) + 20.0 * 0.125)           # 7.0005: dearer than the one-shot split's 6.501125
        self.assertIn("refills", s2["assumed"])
        self.assertEqual(self.choose(chunks=[1, 2])["plan_choice"]["chosen"], "split@5/1")
        late = {x["name"]: x for x in self.choose(chunks=[1, 2], deadline_s=0.4)["plan_choice"]["candidates"]}["split@5/2"]
        self.assertEqual(late["p_miss_deadline"], 1.0)           # the second chunk leaves at 0.5 s, after the 0.4 s deadline
        slow = {x["name"]: x for x in self.choose(latency_s={"A": 2.5, "B": 0.1})["plan_choice"]["candidates"]}
        self.assertEqual((slow["single:A@5/1"]["p_miss_deadline"], slow["single:B@5/1"]["p_miss_deadline"], slow["split@5/1"]["p_miss_deadline"]), (1.0, 0.0, 1.0))

    def test_a_venue_the_risk_checks_dropped_is_in_no_candidate_and_no_candidate_means_no_choice(self):
        pc = self.choose(dropped={"B": ["margin_insufficient"]})["plan_choice"]
        self.assertEqual(sorted(x["name"] for x in pc["candidates"]), ["single:A@15/1", "single:A@5/1"])
        self.assertEqual((pc["dropped"], pc["chosen"]), ({"B": ["margin_insufficient"]}, "single:A@15/1"))      # 12.002 against 14.5005: filling the whole size wins over the half fill
        none = self.choose(dropped={"A": ["venue_down"], "B": ["margin_insufficient"]})["plan_choice"]
        self.assertEqual((none["candidates"], none["chosen"]), ([], None))
        self.assertIn("fixed pair", none["why"])
        tight = self.choose(caps_bps=[0.0, 1.0], dropped={"A": ["margin_insufficient"]})["plan_choice"]  # A's book still gives the reference 100.00 (it shows the market's price; only its margin is short): B's best ask 100.02 is 2 bps through it, outside a 1 bps cap
        self.assertEqual((tight["chosen"], [x["eligible"] for x in tight["candidates"]]), (None, [False, False]))

    def test_the_inputs_are_checked(self):
        for bad in ({"caps_bps": [5.0]}, {"caps_bps": [1.0, 2.0, 3.0, 4.0]}, {"weights": {"tail": 0.5, "residual": 20.0}}, {"weights": {"tail": -1.0, "residual": 1.0, "deadline": 1.0}},
                    {"chunks": [0]}, {"deadline_s": 0.0}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.choose(**bad)

    def test_rank_routes_weighs_the_three_risk_terms_only_when_weights_are_given(self):
        from crypto_stat_arb.ems.venue_selector import RouteCost, VenueRoleState, rank_routes
        ok = dict(feed_healthy=True, account_confirmed=True, contract_permitted=True, lot_tick_notional_ok=True, position_mode_ok=True, message_budget_ok=True, inventory_ok=True,
                  margin_reserved=True, pair_owner_ok=True)
        states = [VenueRoleState(v, r, **ok) for v in ("A", "B") for r in ("rest", "hedge")]
        costs = [RouteCost("A", "B", {"maker_bps": 1.0, "hedge_taker_bps": 2.0, "tail_risk_bps": 4.0, "residual_risk_bps": 0.1, "miss_cost_bps": 0.2}),
                 RouteCost("B", "A", {"maker_bps": 0.5, "hedge_taker_bps": 2.0, "tail_risk_bps": 6.0, "residual_risk_bps": 0.1, "miss_cost_bps": 0.2})]
        plain = rank_routes(states, costs, fixed=("A", "B"))
        self.assertEqual(plain["best"], {"rest": "A", "hedge": "B"})                            # totals 7.3 against 8.8
        self.assertFalse(any("objective" in r for r in plain["routes"]))
        w = rank_routes(states, costs, fixed=("A", "B"), weights={"tail": 0.1, "residual": 1.0, "deadline": 1.0})
        obj = {(r["rest"], r["hedge"]): r["objective"] for r in w["routes"]}
        self.assertAlmostEqual(obj[("A", "B")]["j_bps"], 3.0 + 0.1 * 4.0 + 0.1 + 0.2)           # 3.7
        self.assertAlmostEqual(obj[("B", "A")]["j_bps"], 2.5 + 0.1 * 6.0 + 0.1 + 0.2)           # 3.4: with the tail weighed at 0.1 the other route is the lower
        self.assertEqual(w["best"], {"rest": "B", "hedge": "A"})
        self.assertEqual((w["fixed"], w["label"], w["objective_weights"]), (plain["fixed"], plain["label"], {"tail": 0.1, "residual": 1.0, "deadline": 1.0}))
        self.assertNotIn("objective_weights", plain)
        with self.assertRaises(ValueError):
            rank_routes(states, costs, fixed=("A", "B"), weights={"tail": 0.1})

    def test_8dec_an_unknown_risk_term_is_priced_at_unknown_term_bps_never_zero(self):
        """8 Dec audit gap (plan: "unknown is never zero"). Route B->A has no tail value. Without unknown_term_bps it counts 0 and B->A wins (2.5 + 0.3 = 2.8 against 3.7); with
        unknown_term_bps 20 its tail is priced 0.1 x 20 = 2.0: J 4.8, so A->B (3.7) wins. Absent or 0 = exactly as before."""
        from crypto_stat_arb.ems.venue_selector import RouteCost, VenueRoleState, rank_routes
        ok = dict(feed_healthy=True, account_confirmed=True, contract_permitted=True, lot_tick_notional_ok=True, position_mode_ok=True, message_budget_ok=True, inventory_ok=True,
                  margin_reserved=True, pair_owner_ok=True)
        states = [VenueRoleState(v, r, **ok) for v in ("A", "B") for r in ("rest", "hedge")]
        costs = [RouteCost("A", "B", {"maker_bps": 1.0, "hedge_taker_bps": 2.0, "tail_risk_bps": 4.0, "residual_risk_bps": 0.1, "miss_cost_bps": 0.2}),
                 RouteCost("B", "A", {"maker_bps": 0.5, "hedge_taker_bps": 2.0, "tail_risk_bps": None, "residual_risk_bps": 0.1, "miss_cost_bps": 0.2})]
        w = {"tail": 0.1, "residual": 1.0, "deadline": 1.0}
        zero = rank_routes(states, costs, fixed=("A", "B"), weights=w)
        self.assertEqual(zero["best"], {"rest": "B", "hedge": "A"})
        self.assertEqual(rank_routes(states, costs, fixed=("A", "B"), weights={**w, "unknown_term_bps": 0.0})["routes"], zero["routes"])
        got = rank_routes(states, costs, fixed=("A", "B"), weights={**w, "unknown_term_bps": 20.0})
        obj = {(r["rest"], r["hedge"]): r["objective"] for r in got["routes"]}
        self.assertAlmostEqual(obj[("B", "A")]["j_bps"], 2.5 + 2.0 + 0.1 + 0.2)
        self.assertEqual((obj[("B", "A")]["unknown_penalty_bps"], "unknown_penalty_bps" in obj[("A", "B")]), (2.0, False))
        self.assertEqual(got["best"], {"rest": "A", "hedge": "B"})


class AdaptiveChildS1(unittest.TestCase):
    """Optimal-execution note of 8 Dec, Step S1: the adaptive child (venue_selector.adaptive_child), hand-calculated."""

    def test_s1_a_the_films_case_gives_kappa_0433_per_minute_and_t_star_4_minutes(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        # eta 1.2e-5 and lambda sigma^2 2.25e-6 in minutes: sigma 1.5e-3, lambda 1. kappa = sqrt(2.25e-6 / 1.2e-5) = 0.4330; T* = sqrt(3 x 1.2e-5 / 2.25e-6) = 4.00
        r = adaptive_child(10000, 10, 0.5, 1.5e-3, 1.2e-5, 1.0)
        self.assertEqual(r["status"], "ok")
        self.assertAlmostEqual(r["kappa"], 0.4330, places=4)
        self.assertAlmostEqual(r["T_star_s"], 4.00, places=6)
        self.assertEqual(r["tau_s"], 4.0)                                  # min(T*, time left 10)
        self.assertIn("units", r)

    def test_s1_b_kappa_zero_splits_what_is_left_evenly_over_the_time_left(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        r = adaptive_child(6000, 2, 0.5, 1.5e-3, 1.2e-5, 0.0)              # lambda 0: kappa 0, T* infinite, tau = 2; child = 6000 x 0.5 / 2
        self.assertEqual((r["status"], r["kappa"], r["child"]), ("ok", 0.0, 1500.0))
        r = adaptive_child(6000, 2, 0.5, 0.0, 1.2e-5, 1.0, discrete=False)  # no volatility: the same
        self.assertEqual(r["child"], 1500.0)

    def test_s1_c_constant_inputs_reproduce_hedge_schedule_slices_to_the_lot(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child, hedge_schedule
        H, n, dt = 4.0, 8, 0.5                                             # the horizon equal to T* (4), so tau = time left at every slice
        x, left, kids = 10000.0, H, []
        for _ in range(n):
            r = adaptive_child(x, left, dt, 1.5e-3, 1.2e-5, 1.0, lot=1.0)
            kids.append(r["child"])
            x, left = x - r["child"], left - dt
        k = adaptive_child(10000, H, dt, 1.5e-3, 1.2e-5, 1.0)["k_discrete"]
        ref = [q for _o, q in hedge_schedule(10000.0, "slices", lot=1.0, slices=n, horizon_s=H, kappa_h=k * H)]
        self.assertEqual(sum(kids), 10000.0)
        cum_a = cum_r = 0.0
        for a, b in zip(kids, ref):                                        # the re-solved path is the fixed path: cumulative quantities equal to within one lot of rounding
            cum_a, cum_r = cum_a + a, cum_r + b
            self.assertLessEqual(abs(cum_a - cum_r), 1.0 + 1e-9)

    def test_s1_d_more_volatility_raises_the_first_child_more_impact_lowers_it(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        base = adaptive_child(10000, 10, 0.5, 1.5e-3, 1.2e-5, 1.0)["child"]
        self.assertGreater(adaptive_child(10000, 10, 0.5, 3.0e-3, 1.2e-5, 1.0)["child"], base)
        self.assertLess(adaptive_child(10000, 10, 0.5, 1.5e-3, 2.4e-5, 1.0)["child"], base)

    def test_s1_e_a_missing_or_bad_input_gives_fallback_and_no_child(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        for args, why in (((10000, 10, 0.5, None, 1.2e-5, 1.0), "sigma"), ((10000, 10, 0.5, 1.5e-3, float("nan"), 1.0), "eta"),
                          ((10000, 10, 0.5, 1.5e-3, 0.0, 1.0), "eta"), ((10000, 0, 0.5, 1.5e-3, 1.2e-5, 1.0), "time_left_s")):
            r = adaptive_child(*args)
            self.assertEqual(r["status"], "fallback")
            self.assertNotIn("child", r)
            self.assertIn(why, r["reason"])

    def test_s1_g_lambda_zero_is_an_even_split_to_the_deadline_and_a_child_is_never_below_the_minimum(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        x, left, kids = 1000.0, 10.0, []
        while x > 1e-9:
            r = adaptive_child(x, left, 2.0, 1.5e-3, 1.2e-5, 0.0, lot=1.0)
            kids.append(r["child"])
            x, left = x - r["child"], left - 2.0
        self.assertEqual(kids, [200.0] * 5)
        r = adaptive_child(100, 10, 0.5, 1.5e-3, 1.2e-5, 0.0, lot=1.0, min_child=20.0)      # even split 5 -> raised to the minimum child 20
        self.assertEqual(r["child"], 20.0)
        r = adaptive_child(10, 10, 0.5, 1.5e-3, 1.2e-5, 0.0, lot=1.0, min_child=20.0)       # less than the minimum left: all of it
        self.assertEqual(r["child"], 10.0)

    def test_s1_clamp_and_change_band(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        r = adaptive_child(10000, 10, 0.5, 1.5e-3, 1.2e-5, 1.0, kappa_tau_max=1.0)          # kappa tau 0.433 x 4 = 1.73 > 1: clamped
        self.assertAlmostEqual(r["kappa_tau"], 1.0)
        self.assertTrue(any(n.startswith("clamped") for n in r["notes"]))
        prev = adaptive_child(10000, 10, 0.5, 1.5e-3, 1.2e-5, 1.0)
        r = adaptive_child(10000, 10, 0.5, 1.55e-3, 1.2e-5, 1.0, prev={"sigma": 1.5e-3, "eta": 1.2e-5, "kappa": prev["kappa"]}, change_band=0.05)
        self.assertEqual(r["kappa"], prev["kappa"])
        self.assertTrue(any(n.startswith("held") for n in r["notes"]))


class ControllerCorrectionsN4(unittest.TestCase):
    """N4 (10 Dec): the controller corrections in venue_selector, hand-calculated (owner's NEXT STEPS N4 i)."""

    def test_block_g_adaptive_basis_check(self):
        """Block G, 11 Dec (G8, G1e): the basis check is pure. A pooled basis (both) matches either side; a hedge leg's own side (both) only a pooled one; dt, venue and side each named."""
        from crypto_stat_arb.ems.venue_selector import adaptive_basis_check, eta0_basis_problem
        G = {"sigma0_basis": "gap", "risk_basis": "gap"}
        b = {"dt_s": 300.0, "venue": "binance", "side": "bid", "quantity_rule": "fixed child", "days": ["2026-10-29"]}
        self.assertEqual(eta0_basis_problem(b), "")
        ok = adaptive_basis_check(b, **G, dt_s=300.0, venues=["BINANCE"], side="bid")
        self.assertEqual((ok["check"], ok["path"], ok["enforce_refusal"]), ("matches", "sinh", ""))
        bad = adaptive_basis_check(b, **G, dt_s=0.5, venues=["BYBIT"], side="ask")
        self.assertEqual(len(bad["mismatch"]), 3)
        self.assertTrue(bad["enforce_refusal"].startswith("mismatch: dt_s 300 (basis) vs 0.5 (controller)"))
        self.assertEqual(adaptive_basis_check({**b, "side": "both"}, **G, dt_s=300.0, venues=["BINANCE"], side="ask")["check"], "matches")
        self.assertEqual(adaptive_basis_check(b, **G, dt_s=300.0, venues=["BINANCE"], side="both")["check"], "mismatch")
        self.assertEqual(adaptive_basis_check(None, **G, dt_s=300.0, venues=["BINANCE"], side="bid")["enforce_refusal"], "eta0 basis not stated")
        nl = adaptive_basis_check(b, **G, dt_s=300.0, venues=["BINANCE"], side="bid", delta=0.44)
        self.assertEqual((nl["check"], nl["path"]), ("matches", "sinh path, non-linear horizon"))
        self.assertIn("sinh path, non-linear horizon", nl["enforce_refusal"])
        self.assertIn("sinh path", adaptive_basis_check(b, **G, dt_s=300.0, venues=["BINANCE"], side="bid", eta_source="book_fit")["enforce_refusal"])
        for sb, why in ((None, "sigma0 basis not stated"), ("outright", "sigma0 basis outright (stated) vs gap (controller)")):      # owner 12 Dec
            got = adaptive_basis_check(b, sigma0_basis=sb, risk_basis="gap", dt_s=300.0, venues=["BINANCE"], side="bid")
            self.assertEqual((got["check"], got["sigma0_check"], got["enforce_refusal"]), ("matches", why, why))

    def test_block_g_t_star_is_t0_at_eta0_and_sigma0_for_any_inputs_at_delta_1(self):
        """lambda = 3 eta0 / (sigma0^2 T0^2) and T* = sqrt(3 eta / (lambda sigma^2)): at eta = eta0 and sigma = sigma0, T* = T0 to 1e-9 (relative), whatever the numbers."""
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        for eta0, sigma0, t0 in ((0.0009567, 0.0041384, 1800.0), (12.5, 0.4, 2.0), (1e-6, 3.0, 60.0)):
            lam = 3.0 * eta0 / (sigma0 ** 2 * t0 ** 2)
            r = adaptive_child(100.0, 1e9, 1.0, sigma0, eta0, lam)
            self.assertLess(abs(r["T_star_s"] / t0 - 1.0), 1e-9)

    def test_g1d_exact_path_child(self):
        """Block G, 12 Dec (G1d, adaptive_settings.path exact). Delta 1 with T* above the time left: the sinh child (to the discrete urgency, off here) to 1e-9. Delta 0.5 by hand (test_impact_fit, the
        exact path hand case): X 1, lam sigma^2 1, eta_d 2, time left 0.847142 s: first rate 2^(2/3) = 1.587401, so the child of 0.001 s is 0.0015874. The book's eta is a straight line agreeing with the
        curve at the average rate: eta = 2 / (1 / 0.847142)^0.5 = 1.840807. No T* cut: past T* the exact path still spreads. No risk: the even split."""
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        a = adaptive_child(12.0, 12.0, 1.0, 0.05, 0.5, 1.0, 1.0, discrete=False)
        e = adaptive_child(12.0, 12.0, 1.0, 0.05, 0.5, 1.0, 1.0, path="exact")
        self.assertLess(abs(a["child"] - e["child"]), 1e-9)
        h = adaptive_child(1.0, 0.847142, 0.001, 1.0, 1.840807, 1.0, 0.5, path="exact")
        self.assertAlmostEqual(h["child"] / 0.001, 1.587401, delta=0.002)
        kw = dict(sigma=0.5, eta=0.5, lam=1.0)                                             # kappa 0.7071, T* = sqrt(3 x 0.5 / 0.25) = 2.449 s, time left 12 s
        self.assertEqual(adaptive_child(12.0, 12.0, 3.0, **kw)["child"], 12.0)              # today: the slice is past T*, all of it
        ex = adaptive_child(12.0, 12.0, 3.0, **kw, path="exact")                            # x(3) = 12 sinh(0.70711 x 9) / sinh(0.70711 x 12) = 1.4383
        self.assertAlmostEqual(ex["x_next"], 1.4383, places=3)
        self.assertEqual((ex["tau_s"], adaptive_child(12.0, 12.0, 3.0, 0.0, 0.5, 1.0, 0.5, path="exact")["child"]), (12.0, 3.0))
        self.assertEqual(adaptive_child(12.0, 3.0, 3.0, **kw, path="exact")["child"], 12.0)       # the last slice takes the rest
        self.assertEqual(adaptive_child(12.0, 1e6, 3.0, **kw, path="exact")["status"], "fallback")      # a deadline too long against the risk: unknown, the fixed schedule
        self.assertEqual(adaptive_child(12.0, 12.0, 3.0, **kw, path="other")["status"], "fallback")
        for dl in (1.0, 0.5):                                                               # absent = today, to the last bit
            self.assertEqual(adaptive_child(12.0, 12.0, 1.0, 0.1, 0.5, 1.0, dl), adaptive_child(12.0, 12.0, 1.0, 0.1, 0.5, 1.0, dl, path=None))

    def test_n4_gap_with_no_table_is_urgency_zero_the_even_split(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child, measured_waiting_sigma
        ms = measured_waiting_sigma(None, "gap", 600.0, 200.0)
        self.assertEqual((ms["status"], ms["sigma"]), ("ok", 0.0))
        r = adaptive_child(150.0, 600.0, 60.0, ms["sigma"], 0.01, 5.0, lot=0.1)       # sigma 0: kappa 0, tau = time left, child = 150 x 60 / 600 = 15
        self.assertEqual((r["kappa"], r["child"]), (0.0, 15.0))
        self.assertEqual(measured_waiting_sigma(None, "outright", 600.0, 200.0)["status"], "missing")    # outright with no table: unknown, never zero

    def test_n4_measured_gap_risk_is_the_ou_variance_over_the_horizon(self):
        import math
        from crypto_stat_arb.ems.venue_selector import measured_waiting_sigma
        # s = 1.34 bps / sqrt(s), half-life 9.6 s, H 600 s: theta = ln 2 / 9.6 = 0.0722; (1 - e^(-86.6)) / 86.6 = 0.011542; var 1.7956 x 0.011542 = 0.020725; sigma 0.14396 bps
        ms = measured_waiting_sigma({"var_bps2_per_s": 1.34 ** 2, "half_life_s": 9.6, "status": "OBSERVATIONAL", "source": "N3c"}, "gap", 600.0, 200.0)
        theta = math.log(2) / 9.6
        self.assertAlmostEqual(ms["var_bps2_per_s_used"], 1.7956 * (1 - math.exp(-2 * theta * 600)) / (2 * theta * 600), places=12)
        self.assertAlmostEqual(ms["sigma_bps_per_sqrt_s"], 0.14396, places=4)
        self.assertAlmostEqual(ms["sigma"], 0.14396 / 1e4 * 200.0, places=7)
        out = measured_waiting_sigma({"var_bps2_per_s": 2.6, "status": "OBSERVATIONAL", "source": "N3b"}, "outright", 600.0, 100.0)
        self.assertAlmostEqual(out["sigma"], math.sqrt(2.6) / 1e4 * 100.0)              # outright: the variance as measured

    def test_n4_m_one_reproduces_todays_child_to_the_lot_and_m_is_bounded(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child, liquidity_multiplier
        for args in ((10000, 10, 0.5, 1.5e-3, 1.2e-5, 1.0), (150.0, 4999.0, 300.0, 0.05, 0.6, 3e-5), (6000, 2, 0.5, 1.5e-3, 1.2e-5, 0.0)):
            self.assertEqual(adaptive_child(*args, lot=0.1, m=1.0), adaptive_child(*args, lot=0.1))
        lm = liquidity_multiplier(0.01, 0.01, 0.5, 0.5, 2.0, time_left_s=600, dt_s=60, half_life_s=10)
        self.assertEqual(lm["m"], 1.0)                                                   # eta at its normal value: m = 1
        self.assertEqual(liquidity_multiplier(1e-9, 0.01, 0.5, 0.5, 2.0, time_left_s=600, dt_s=60, half_life_s=10)["m"], 2.0)     # very deep: m_max
        self.assertEqual(liquidity_multiplier(1e3, 0.01, 0.5, 0.5, 2.0, time_left_s=600, dt_s=60, half_life_s=10)["m"], 0.5)      # very thin: m_min
        self.assertAlmostEqual(liquidity_multiplier(0.04, 0.01, 0.5, 0.25, 4.0, time_left_s=600, dt_s=60, half_life_s=10)["m"], 0.5)   # (0.01 / 0.04)^0.5
        self.assertEqual(liquidity_multiplier(0.04, 0.01, 0.5, 0.25, 4.0, time_left_s=8, dt_s=1, half_life_s=10)["why"], "time left not longer than the reversion half-life")
        self.assertEqual(liquidity_multiplier(0.04, 0.01, 0.5, 0.25, 4.0, time_left_s=50, dt_s=60, half_life_s=10)["m"], 1.0)       # the last decision
        jump = liquidity_multiplier(0.04, 0.01, 0.5, 0.25, 4.0, time_left_s=600, dt_s=60, half_life_s=10, sigma=2.0, prev={"sigma": 1.0, "eta": 0.02}, jump_band=0.5)
        self.assertEqual((jump["m"], jump["why"]), (1.0, "sigma and eta jumped together"))
        one = liquidity_multiplier(0.04, 0.01, 0.5, 0.25, 4.0, time_left_s=600, dt_s=60, half_life_s=10, sigma=1.1, prev={"sigma": 1.0, "eta": 0.02}, jump_band=0.5)
        self.assertAlmostEqual(one["m"], 0.5)                                            # only eta jumped: liquidity timing applies
        self.assertEqual(adaptive_child(150.0, 600.0, 60.0, 0.0, 0.01, 5.0, lot=0.1, m=0.5)["child"], 7.5)                         # 15 x 0.5

    def test_n4_rescaled_children_finish_by_the_deadline(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        for m in (0.3, 0.5, 2.0):
            x, left, dt, sent = 150.0, 600.0, 60.0, 0.0
            while left > 1e-9:
                r = adaptive_child(x, left, dt, 0.02, 0.01, 5.0, lot=0.1, m=m)
                x, left, sent = round(x - r["child"], 9), left - dt, sent + r["child"]
                if x <= 1e-9:
                    break
            self.assertAlmostEqual(x, 0.0, msg=f"m {m}")                                 # the last decision (dt >= time left) takes the rest whatever m is
            self.assertAlmostEqual(sent, 150.0)

    def test_n4_delay_drift_use_front_loads_hand_calculated(self):
        import math
        from crypto_stat_arb.ems.venue_selector import adaptive_child
        # kappa 0 (sigma 0): x_next = X (tau - dt) / tau - mu dt (tau - dt) / (4 eta) = 100 x 9 / 10 - 4 x 1 x 9 / 4 = 81: child 19 (today 10)
        self.assertAlmostEqual(adaptive_child(100.0, 10.0, 1.0, 0.0, 1.0, 1.0, discrete=False, drift=4.0)["child"], 19.0)
        self.assertAlmostEqual(adaptive_child(100.0, 10.0, 1.0, 0.0, 1.0, 1.0, discrete=False)["child"], 10.0)
        # kappa > 0: x(t) = [(X + c) sinh(k (T - t)) + c sinh(k t)] / sinh(k T) - c, c = mu / (2 eta k^2); eta 1, lambda 1, sigma 0.1 (k 0.1), mu 0.02: c = 1
        k, c = 0.1, 0.02 / (2 * 1.0 * 0.01)
        x_next = ((100 + c) * math.sinh(k * 9) + c * math.sinh(k * 1)) / math.sinh(k * 10) - c
        r = adaptive_child(100.0, 10.0, 1.0, 0.1, 1.0, 1.0, discrete=False, drift=0.02)
        self.assertAlmostEqual(r["child"], 100.0 - x_next)
        self.assertGreater(r["child"], adaptive_child(100.0, 10.0, 1.0, 0.1, 1.0, 1.0, discrete=False)["child"])       # the drift changes the decision
        small = adaptive_child(100.0, 10.0, 1.0, 1e-7, 1.0, 1.0, discrete=False, drift=4.0)["child"]
        self.assertAlmostEqual(small, 19.0, places=4)                                    # continuous at kappa -> 0

    def test_n4_no_double_count_at_the_displayed_depth_boundary(self):
        from crypto_stat_arb.ems.venue_selector import book_eta, depth_form_eta
        lv = [(100.0, 10.0), (99.99, 20.0), (99.98, 30.0)]                               # 60 displayed, all within 10 bps of 100.0
        inside, past = book_eta(lv, 29.9, 1.0), book_eta(lv, 30.1, 1.0)               # the walk needs a level it does not reach: 30 ahead of the last level is the boundary
        self.assertEqual((inside["status"], past["status"]), ("ok", "short"))
        fe = depth_form_eta(lv, 30.1, 1.0, 100.0, b=2.9, delta=0.44, band_bps=10.0, qd_max=1.685)
        self.assertAlmostEqual(fe["avg_cost_bps"], 2.9 * (30.1 / 60.0) ** 0.44 / 1.44)  # D = 60 (all within 10 bps)
        self.assertAlmostEqual(fe["eta"], fe["avg_cost_bps"] / 1e4 * 100.0 * 1.0 / 30.1)
        self.assertEqual(depth_form_eta(lv, 200.0, 1.0, 100.0, b=2.9, delta=0.44, band_bps=10.0, qd_max=1.685)["status"], "missing")    # Q/D 3.3: outside the calibrated range
        self.assertAlmostEqual(book_eta(lv, 30.0, 1.0, ratio=0.5)["eta"], 1.0 / (2 * (15.0 / 0.02)))     # arrival ratio 0.5: 15 ahead of the third level, 0.02 away

    def test_n4_a_price_move_with_sigma_and_eta_unchanged_gives_the_same_child(self):
        from crypto_stat_arb.ems.venue_selector import adaptive_child, book_eta, liquidity_multiplier
        a = book_eta([(100.0, 10.0), (99.9, 100.0)], 5.0, 60.0)
        b = book_eta([(150.0, 10.0), (149.9, 100.0)], 5.0, 60.0)                         # the same book 50 higher: the same distances, the same eta
        self.assertEqual(a["eta"], b["eta"])
        m = liquidity_multiplier(a["eta"], a["eta"] * 2, 0.5, 0.5, 2.0, time_left_s=600, dt_s=60, half_life_s=10)["m"]
        self.assertEqual(adaptive_child(150.0, 600.0, 60.0, 0.02, a["eta"], 5.0, lot=0.1, m=m), adaptive_child(150.0, 600.0, 60.0, 0.02, b["eta"], 5.0, lot=0.1, m=m))


if __name__ == "__main__":
    unittest.main()
