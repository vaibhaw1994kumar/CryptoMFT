"""Owner 14 Nov (execution cost model, step A): the Perold split of an arb fill's shortfall. Hand-calculated example; SYNTHETIC numbers, tests only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.metrics import opportunity_cost, shortfall_split

ASSUMED_FEES = 2.7      # maker 1.0 + taker 1.7 bps


def row(side="buy", price=100.0, avg=99.97, gross=None, net=None, **kw):
    sgn = 1.0 if side == "buy" else -1.0
    gross = sgn * (avg - price) / price * 1e4 if gross is None else gross
    r = {"maker_intent_id": "sig1-P1", "maker_side": side, "maker_price": price, "maker_fill_ts": 1000.0, "first_hedge_fill_delay_s": 0.04, "hedge_venue": "BINANCE", "hedge_avg_price": avg, "qty": 1.0,
         "fully_hedged": True, "pair_gross_bps": gross, "pair_net_bps": gross - 2.7 if net is None else net}
    r.update(kw)
    return r


def touches(table):
    return lambda venue, ts, side: table[(round(ts, 3), side)]


class Split(unittest.TestCase):
    def test_buy_maker_hand_calculated(self):
        # quote 99.99 (signal), hedge believed at 100.05; at the maker fill (t=1000) the hedge bid is 100.03, at hedge arrival (t=1000.04) 100.01; the hedge sold at 99.99. Maker filled at 100.00.
        sig = {"buy_price": 99.99, "sell_price": 100.05, "net_edge_bps": 1.5, "opportunity_id": "o1", "qty": 1.0}
        r = row(side="buy", price=100.0, avg=99.99)
        res = shortfall_split([r], {"sig1-P1": sig}, touches({(1000.0, "bid"): 100.03, (1000.04, "bid"): 100.01}), ASSUMED_FEES)
        (x,) = res["rows"]
        k = 1e4 / 100.0
        self.assertAlmostEqual(x["delay_drift_bps"], (100.05 - 100.03) * k)                 # 2.0 bps
        self.assertAlmostEqual(x["hedge_latency_drift_bps"], (100.03 - 100.01) * k)         # 2.0 bps
        self.assertAlmostEqual(x["execution_walk_bps"], (100.01 - 99.99) * k)                 # 2.0 bps
        self.assertAlmostEqual(x["fee_diff_bps"], 0.0)                                      # actual fees = gross - net = 2.7 = assumed
        gross_sig = (100.05 - 99.99) / 99.99 * 1e4
        self.assertAlmostEqual(x["quote_price_term_bps"], gross_sig - (100.05 - 100.0) * k)
        self.assertAlmostEqual(x["believed_allowances_bps"], gross_sig - 1.5 - ASSUMED_FEES)
        self.assertAlmostEqual(x["shortfall_bps"], 1.5 - x["realised_net_bps"])
        self.assertLess(abs(x["residual_bps"]), 1e-9)

    def test_the_parts_sum_to_the_shortfall_for_both_sides_and_with_a_fee_difference(self):
        for side in ("buy", "ask" if False else "sell"):
            sgn = 1.0 if side == "buy" else -1.0
            sig = {"buy_price": 100.0 - 0.02 * sgn, "sell_price": 100.0 + 0.05 * sgn, "net_edge_bps": 1.2, "opportunity_id": "o", "qty": 1.0}
            if side == "sell":
                sig = {"buy_price": 99.95, "sell_price": 100.02, "net_edge_bps": 1.2, "opportunity_id": "o", "qty": 1.0}       # sell maker quotes at sell_price, hedge BUYS at buy_price
            r = row(side=side, price=100.0, avg=100.0 - 0.03 * sgn, net=None)
            r["pair_net_bps"] = r["pair_gross_bps"] - 3.4                                    # actual fees 3.4 bps against 2.7 assumed
            hedge_side = "bid" if side == "buy" else "ask"
            res = shortfall_split([r], {"sig1-P1": sig}, touches({(1000.0, hedge_side): 100.04 if side == "buy" else 99.96, (1000.04, hedge_side): 100.0 if side == "buy" else 100.0}), ASSUMED_FEES)
            (x,) = res["rows"]
            self.assertAlmostEqual(x["fee_diff_bps"], 0.7)
            parts = x["delay_drift_bps"] + x["hedge_latency_drift_bps"] + x["execution_walk_bps"] + x["fee_diff_bps"] + x["quote_price_term_bps"] - x["believed_allowances_bps"]
            self.assertAlmostEqual(parts, x["shortfall_bps"], places=9)
            self.assertLess(res["max_abs_residual_bps"], 1e-9)

    def test_rows_that_cannot_be_split_are_counted_not_dropped_silently(self):
        sig = {"buy_price": 99.99, "sell_price": 100.05, "net_edge_bps": 1.5, "opportunity_id": "o1", "qty": 1.0}
        t = touches({(1000.0, "bid"): 100.03, (1000.04, "bid"): 100.01})
        rows = [row(fully_hedged=False), row(maker_intent_id="sig9-P1"), row()]
        res = shortfall_split(rows, {"sig1-P1": sig}, t, ASSUMED_FEES)
        self.assertEqual((len(res["rows"]), res["excluded"]), (1, {"not_fully_hedged": 1, "no_signal": 1}))
        res = shortfall_split([row()], {"sig1-P1": sig}, lambda *a: None, ASSUMED_FEES)
        self.assertEqual(res["excluded"], {"touch_unknown": 1})


class Opportunity(unittest.TestCase):
    def test_unfilled_quotes_count_and_believed_edge(self):
        sigs = [{"opportunity_id": "a", "net_edge_bps": 1.0, "qty": 1.0, "buy_price": 100.0}, {"opportunity_id": "b", "net_edge_bps": 2.0, "qty": 2.0, "buy_price": 100.0},
                {"opportunity_id": "c", "net_edge_bps": 3.0, "qty": 1.0, "buy_price": 100.0}]
        o = opportunity_cost(sigs, {"a"})
        self.assertEqual((o["signals"], o["unfilled"]), (3, 2))
        self.assertAlmostEqual(o["believed_edge_quote_ccy_unfilled"], (2.0 * 2.0 * 100.0 + 3.0 * 1.0 * 100.0) / 1e4)
        self.assertAlmostEqual(o["mean_believed_edge_bps_unfilled"], 2.5)


if __name__ == "__main__":
    unittest.main()


class CostChainP3(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P3): shortfall_split extended (no second function). One chain per hedge child, quantity weighted: delay (size basis + market), notification and processing drift
    (H1 -> H2), routing drift (H2 -> H3), execution walk (H3 -> He; was hedge_impact), fee_diff, the quote-price term in two parts (amend-driven, the rest), believed allowances without the expected
    funding, funding (actual minus expected); H1..H3 are the VWAP for the child's size with the touch beside; anything not observed is ESTIMATED; the sum is exact."""

    @staticmethod
    def _levels(*pairs):
        return list(pairs)

    def _case(self, funding_actual=-0.0004, funding_expected=0.02):
        sig = {"buy_price": 99.99, "sell_price": 100.05, "net_edge_bps": 1.5, "opportunity_id": "o1", "qty": 1.0, "estimate": {"funding_holding_bps": funding_expected}}
        r = row(side="buy", price=100.0, avg=99.986, hedged_qty=1.0)                       # maker buy 1.0 at 100.00, hedged by two children
        r["hedge_children"] = 2
        chains = {"sig1-P1": {
            "placed_limit": 99.99, "filled_limit": 100.0,                                    # placed at the quote, amended up to 100.00, filled at its limit
            "fill_venue_ts": 999.995, "fill_message_ts": 1000.0,
            "h0_levels": [(100.05, 0.6), (100.04, 1.0)],                                     # the hedge venue's bids when the signal was made
            "h1_levels": [(100.03, 0.6), (100.02, 1.0)], "h1_ts": 1000.0,
            "h2_levels": [(100.02, 0.6), (100.01, 1.0)], "h2_ts": 1000.002,
            "children": [{"order_id": "c1", "qty": 0.6, "avg": 99.99, "fee": 0.6 * 99.99 * 1.7e-4, "h3_levels": [(100.0, 0.6), (99.99, 1.0)], "h3_ts": 1000.04},
                         {"order_id": "c2", "qty": 0.4, "avg": 99.98, "fee": 0.4 * 99.98 * 1.7e-4, "h3_levels": [(99.99, 0.2), (99.98, 1.0)], "h3_ts": 1000.2}],
            "maker_fee": 1.0 * 100.0 * 1.0e-4,
            "funding_actual_usdt": funding_actual}}
        return sig, r, chains

    def test_each_child_chain_sums_exactly_and_the_pair_is_quantity_weighted(self):
        sig, r, chains = self._case()
        res = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        ch = res["chains"]
        self.assertEqual([c["order_id"] for c in ch], ["c1", "c2"])
        parts = ("delay_size_basis_bps", "delay_market_bps", "notification_processing_drift_bps", "routing_drift_bps", "execution_walk_bps", "fee_diff_bps",
                 "quote_price_amend_bps", "quote_price_rest_bps", "funding_bps")
        for c in ch:
            total = sum(c[p] for p in parts) - c["believed_allowances_ex_funding_bps"]
            self.assertAlmostEqual(c["shortfall_bps"], total, places=9)
            self.assertLess(abs(c["residual_bps"]), 1e-9)
            self.assertAlmostEqual(c["delay_size_basis_bps"] + c["delay_market_bps"], c["delay_drift_bps"], places=12)
            self.assertAlmostEqual(c["quote_price_amend_bps"] + c["quote_price_rest_bps"], c["quote_price_term_bps"], places=12)
            self.assertNotIn("hedge_impact_bps", c)
        c1 = ch[0]
        k = 1e4 / 100.0
        self.assertAlmostEqual(c1["h1_vwap"], 100.03)                                        # 0.6 fits the first level
        self.assertAlmostEqual(c1["h1_touch"], 100.03)
        self.assertAlmostEqual(ch[1]["h3_vwap"], (0.2 * 99.99 + 0.2 * 99.98) / 0.4)            # 0.4 walks two levels
        self.assertAlmostEqual(c1["quote_price_amend_bps"], (100.0 - 99.99) * k)              # a buy limit amended up costs the edge it gave away
        self.assertAlmostEqual(c1["fill_message_delay_s"], 0.005)
        self.assertEqual(c1["basis"]["funding_actual"], "OBSERVED")
        pair = res["chain_pairs"][0]
        self.assertAlmostEqual(pair["execution_walk_bps"], (0.6 * ch[0]["execution_walk_bps"] + 0.4 * ch[1]["execution_walk_bps"]) / 1.0)
        self.assertLess(abs(pair["residual_bps"]), 1e-9)

    def test_unobserved_parts_are_estimated_and_the_rename_holds_in_the_plain_split(self):
        sig, r, chains = self._case(funding_actual=None)
        sig.pop("estimate")
        chains["sig1-P1"]["h0_levels"] = [(100.05, 0.1)]                                     # the signal-time book cannot fill the child: size basis estimated at the touch
        res = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        c = res["chains"][0]
        self.assertEqual(c["basis"]["funding_actual"], "ESTIMATED (0: not observed)")
        self.assertEqual(c["basis"]["funding_expected"], "ESTIMATED (0: no estimate on the signal)")
        self.assertEqual(c["basis"]["h0_at_filled_size"], "ESTIMATED (the book could not fill the size: the touch)")
        self.assertLess(abs(c["residual_bps"]), 1e-9)
        plain = shortfall_split([r], {"sig1-P1": sig}, lambda v, t, s: 100.0, ASSUMED_FEES)
        self.assertIn("execution_walk_bps", plain["rows"][0])
        self.assertNotIn("hedge_impact_bps", plain["rows"][0])

    def test_the_rest_of_the_quote_price_term_is_split_into_named_parts(self):
        """User 7 Dec (status item 10): quote_price_rest = the reference basis + placement (the signal's price to the limit sent) + price improvement (the fill against the limit at the fill) + an
        explicit unattributed remainder (about 0 when the limits are recorded). The parts sum exactly; no existing value moves."""
        from crypto_stat_arb.metrics import QUOTE_PRICE_REST_PARTS
        self.assertEqual(QUOTE_PRICE_REST_PARTS, ("quote_price_basis_bps", "quote_price_placement_bps", "quote_price_improvement_bps", "quote_price_unattributed_bps"))
        sig, r, chains = self._case()
        before = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chains"][0]
        chains["sig1-P1"]["placed_limit"] = 99.98                  # the signal priced 99.99; the limit sent was one tick lower
        chains["sig1-P1"]["filled_limit"] = 100.01                 # amended up to 100.01, then filled at 100.00: one tick of price improvement
        res = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        k = 1e4 / 100.0
        for c in res["chains"]:
            self.assertAlmostEqual(sum(c[p] for p in QUOTE_PRICE_REST_PARTS), c["quote_price_rest_bps"], places=12)
            self.assertAlmostEqual(c["quote_price_basis_bps"], (100.05 - 99.99) * (1 / 99.99 - 1 / 100.0) * 1e4, places=9)     # the same gross edge in bps of M0 against bps of P
            self.assertAlmostEqual(c["quote_price_placement_bps"], (99.98 - 99.99) * k, places=9)                               # a lower buy limit than the signal priced: a gain
            self.assertAlmostEqual(c["quote_price_improvement_bps"], (100.0 - 100.01) * k, places=9)                            # bought below the limit: a gain
            self.assertAlmostEqual(c["quote_price_amend_bps"], (100.01 - 99.98) * k, places=9)
            self.assertLess(abs(c["quote_price_unattributed_bps"]), 1e-9)
            self.assertEqual(c["basis"]["quote_price_split"], "OBSERVED")
            self.assertLess(abs(c["residual_bps"]), 1e-9)
        self.assertAlmostEqual(res["chains"][0]["quote_price_term_bps"], before["quote_price_term_bps"], places=12)            # the term itself does not depend on the limits
        pair = res["chain_pairs"][0]
        for part in QUOTE_PRICE_REST_PARTS:
            self.assertAlmostEqual(pair[part], 0.6 * res["chains"][0][part] + 0.4 * res["chains"][1][part], places=12)
        self.assertAlmostEqual(sum(pair[p] for p in QUOTE_PRICE_REST_PARTS), pair["quote_price_rest_bps"], places=12)

    def test_without_the_limits_the_rest_is_the_basis_plus_an_explicit_unattributed_term(self):
        sig, r, chains = self._case()
        chains["sig1-P1"]["placed_limit"] = None
        res = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        from crypto_stat_arb.metrics import QUOTE_PRICE_REST_PARTS
        for c in res["chains"]:
            self.assertEqual((c["quote_price_placement_bps"], c["quote_price_improvement_bps"], c["quote_price_amend_bps"]), (0.0, 0.0, 0.0))
            self.assertAlmostEqual(c["quote_price_unattributed_bps"], (100.0 - 99.99) * 1e4 / 100.0, places=9)                  # the signal's price to the fill price, not separable
            self.assertAlmostEqual(sum(c[p] for p in QUOTE_PRICE_REST_PARTS), c["quote_price_rest_bps"], places=12)
            self.assertTrue(c["basis"]["quote_price_split"].startswith("ESTIMATED"))

    def test_the_split_holds_for_a_sell_maker(self):
        from crypto_stat_arb.metrics import QUOTE_PRICE_REST_PARTS
        sig = {"buy_price": 99.95, "sell_price": 100.02, "net_edge_bps": 1.2, "opportunity_id": "o", "qty": 1.0}             # the maker sells at 100.02, the hedge buys at 99.95
        r = row(side="sell", price=100.0, avg=99.97, hedged_qty=1.0)
        chains = {"sig1-P1": {"placed_limit": 100.03, "filled_limit": 100.01, "h0_levels": [(99.95, 2.0)], "h1_levels": [(99.96, 2.0)], "h1_ts": 1000.0, "h2_levels": [(99.96, 2.0)], "h2_ts": 1000.0,
                              "children": [{"order_id": "c1", "qty": 1.0, "avg": 99.97, "fee": 0.017, "h3_levels": [(99.97, 2.0)], "h3_ts": 1000.04}], "maker_fee": 0.01, "funding_actual_usdt": None}}
        c = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chains"][0]
        k = 1e4 / 100.0
        self.assertAlmostEqual(c["quote_price_placement_bps"], -(100.03 - 100.02) * k, places=9)                               # a higher sell limit than the signal priced: a gain
        self.assertAlmostEqual(c["quote_price_improvement_bps"], -(100.0 - 100.01) * k, places=9)                              # sold below its limit: a cost
        self.assertAlmostEqual(sum(c[p] for p in QUOTE_PRICE_REST_PARTS), c["quote_price_rest_bps"], places=12)
        self.assertLess(abs(c["quote_price_unattributed_bps"]), 1e-9)
        self.assertLess(abs(c["residual_bps"]), 1e-9)


    # -- user 7 Dec ("Yes, add them"): the three execution benchmarks beside the chain (cost calculator, interval VWAP, pre-order VWAP) ------------------------------------------------------

    def test_benchmarks_are_hand_calculated_for_a_buy_maker_with_two_hedge_side_books(self):
        from crypto_stat_arb.metrics import BENCHMARK_TERMS
        sig, r, chains = self._case()
        plain = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        self.assertNotIn("chain_benchmarks", plain)                                             # a chain without the inputs carries no benchmark field
        self.assertFalse(set(BENCHMARK_TERMS) & set(plain["chains"][0]))
        chains["sig1-P1"]["benchmarks"] = {
            "cost_calculator": {"basis": "H2", "ts": 1000.002, "venues": {"BINANCE": {"taker_bps": 1.7, "levels": [(100.02, 0.6), (100.01, 1.0)]},      # the maker buys: the hedge sells into bids
                                                                         "OKX": {"taker_bps": 5.0, "levels": [(100.08, 0.3), (100.00, 5.0)]}}},
            "vwap": {"window": [990.0, 1000.2], "pre_window": [690.0, 990.0],
                     "maker": {"venue": "BYBIT", "interval": {"vwap": 99.995, "qty": 7.0, "prints": 3}, "pre": {"vwap": 100.02, "qty": 50.0, "prints": 20}},
                     "hedge": {"venue": "BINANCE", "interval": {"vwap": 100.0, "qty": 9.0, "prints": 4}, "pre": {"vwap": None, "qty": 0.0, "prints": 0}}}}
        res = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        c1, c2 = res["chains"]
        for a, b in zip(plain["chains"], res["chains"]):                                        # every existing value is unchanged
            self.assertEqual({k: v for k, v in b.items() if k not in BENCHMARK_TERMS and k != "benchmarks"}, a)
        k = 1e4 / 100.0
        # c1 sells 0.6. After the taker fee: OKX 100.08 -> 100.02996, BINANCE 100.02 -> 100.0029966, then worse. The perfect router sells 0.3 on OKX and 0.3 on BINANCE.
        okx, binance = 100.08 * (1 - 5.0e-4), 100.02 * (1 - 1.7e-4)
        best = (0.3 * okx + 0.3 * binance) / 0.6
        got = 99.99 * (1 - 1.7e-4)                                                              # c1's average fill less its own fee
        self.assertAlmostEqual(c1["vs_cost_calculator_bps"], (best - got) * k, places=9)
        self.assertAlmostEqual(c1["cost_calculator_routing_gain_bps"], (best - binance) * k, places=9)      # against BINANCE alone on the same books
        self.assertGreater(c1["cost_calculator_routing_gain_bps"], 0.0)
        self.assertEqual({v: round(q, 9) for v, q in c1["benchmarks"]["cost_calculator"]["allocation"].items()}, {"OKX": 0.3, "BINANCE": 0.3})
        self.assertAlmostEqual(c1["maker_vs_interval_vwap_bps"], (100.0 - 99.995) * k, places=9)             # bought above the interval VWAP: a cost
        self.assertAlmostEqual(c1["hedge_vs_interval_vwap_bps"], (100.0 - 99.99) * k, places=9)              # sold below it: a cost
        self.assertAlmostEqual(c2["hedge_vs_interval_vwap_bps"], (100.0 - 99.98) * k, places=9)
        self.assertAlmostEqual(c1["maker_vs_pre_vwap_bps"], (100.0 - 100.02) * k, places=9)                  # bought below the pre-order VWAP: a gain
        self.assertIsNone(c1["hedge_vs_pre_vwap_bps"])                                                      # no print in the window: no value, not 0
        pair = res["chain_pairs"][0]
        self.assertAlmostEqual(pair["vs_cost_calculator_bps"], 0.6 * c1["vs_cost_calculator_bps"] + 0.4 * c2["vs_cost_calculator_bps"], places=9)
        self.assertIsNone(pair["hedge_vs_pre_vwap_bps"])
        self.assertLess(abs(pair["residual_bps"]), 1e-9)                                        # the chain's own sum is untouched
        summary = res["chain_benchmarks"]
        self.assertEqual((summary["vs_cost_calculator_bps"]["children"], summary["vs_cost_calculator_bps"]["of"]), (2, 2))
        self.assertEqual(summary["hedge_vs_pre_vwap_bps"], {"children": 0, "of": 2, "qty": 0, "qty_weighted_mean_bps": None})

    def test_with_one_hedge_venue_the_cost_calculator_is_the_chain_from_h2_and_the_signs_hold_for_a_sell_maker(self):
        sig = {"buy_price": 99.95, "sell_price": 100.02, "net_edge_bps": 1.2, "opportunity_id": "o", "qty": 1.0}             # the maker sells, the hedge buys from asks
        r = row(side="sell", price=100.0, avg=99.97, hedged_qty=1.0)
        chains = {"sig1-P1": {"placed_limit": 100.03, "filled_limit": 100.01, "h0_levels": [(99.95, 2.0)], "h1_levels": [(99.96, 2.0)], "h1_ts": 1000.0, "h2_levels": [(99.96, 0.5), (99.98, 2.0)], "h2_ts": 1000.0,
                              "children": [{"order_id": "c1", "qty": 1.0, "avg": 99.975, "fee": 0.02, "h3_levels": [(99.97, 2.0)], "h3_ts": 1000.04}], "maker_fee": 0.01, "funding_actual_usdt": None,
                              "benchmarks": {"cost_calculator": {"basis": "H2", "ts": 1000.0, "venues": {"BINANCE": {"taker_bps": 1.7, "levels": [(99.96, 0.5), (99.98, 2.0)]}}},
                                             "vwap": {"maker": {"interval": {"vwap": 100.01}, "pre": {"vwap": 99.99}}, "hedge": {"interval": {"vwap": 99.96}, "pre": {"vwap": 99.99}}}}}}
        c = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chains"][0]
        k = 1e4 / 100.0
        h2 = (0.5 * 99.96 + 0.5 * 99.98) / 1.0                                                  # the buy walks two ask levels
        self.assertAlmostEqual(c["h2_vwap"], h2)
        fee_term = (0.02 / 1.0 - h2 * 1.7e-4) * k                                               # the fee paid less the venue's schedule on the H2 walk
        self.assertAlmostEqual(c["vs_cost_calculator_bps"], c["routing_drift_bps"] + c["execution_walk_bps"] + fee_term, places=9)
        self.assertAlmostEqual(c["vs_cost_calculator_bps"], ((99.975 + 0.02) - h2 * (1 + 1.7e-4)) * k, places=9)       # paid more than the perfect router: a cost
        self.assertAlmostEqual(c["cost_calculator_routing_gain_bps"], 0.0, places=12)           # one venue: nothing to split across
        self.assertAlmostEqual(c["maker_vs_interval_vwap_bps"], (100.01 - 100.0) * k, places=9)  # sold below the interval VWAP: a cost
        self.assertAlmostEqual(c["hedge_vs_interval_vwap_bps"], (99.975 - 99.96) * k, places=9)  # bought above it: a cost
        self.assertAlmostEqual(c["maker_vs_pre_vwap_bps"], (99.99 - 100.0) * k, places=9)        # sold above the pre-order VWAP: a gain
        self.assertAlmostEqual(c["hedge_vs_pre_vwap_bps"], (99.975 - 99.99) * k, places=9)       # bought below it: a gain
        self.assertAlmostEqual(c["hedge_vs_far_touch_bps"], (99.975 - 99.96) * k, places=9)      # Step 3a (8 Dec): bought 1.5 ticks above the best ask
        self.assertIsNone(c["hedge_vs_consolidated_mid_bps"])                                   # no two-sided touch recorded: unknown, never 0

    def test_step3a_far_touch_and_consolidated_mid_are_hand_calculated(self):
        """Build instructions of 7 Dec, Step 3a (gap found 8 Dec): the far touch (best hedge-side price over the cost calculator's venues, before fee) and the consolidated mid (highest bid and
        lowest ask over every two-sided book of the same snapshot, the maker venue included) beside the other benchmarks."""
        sig, r, chains = self._case()
        chains["sig1-P1"]["benchmarks"] = {
            "cost_calculator": {"basis": "H2", "ts": 1000.002, "venues": {"BINANCE": {"taker_bps": 1.7, "levels": [(100.02, 0.6), (100.01, 1.0)]},
                                                                         "OKX": {"taker_bps": 5.0, "levels": [(100.08, 0.3), (100.00, 5.0)]}},
                                "touch": {"BYBIT": [99.99, 100.01], "BINANCE": [100.02, 100.03], "OKX": [100.08, 100.10]}},
            "vwap": {}}
        c1, c2 = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chains"]
        k = 1e4 / 100.0
        self.assertAlmostEqual(c1["hedge_vs_far_touch_bps"], (100.08 - 99.99) * k, places=9)    # the hedge sells: the best bid is OKX's 100.08, before fee
        self.assertAlmostEqual(c2["hedge_vs_far_touch_bps"], (100.08 - 99.98) * k, places=9)
        mid = (100.08 + 100.01) / 2.0                                                            # highest bid OKX, lowest ask BYBIT (crossed across venues: still defined)
        self.assertAlmostEqual(c1["hedge_vs_consolidated_mid_bps"], (mid - 99.99) * k, places=9)
        cc = c1["benchmarks"]["cost_calculator"]
        self.assertEqual((cc["far_touch"], cc["consolidated_mid"]["venues"]), (100.08, ["BINANCE", "BYBIT", "OKX"]))
        chains["sig1-P1"]["benchmarks"]["cost_calculator"]["venues"] = {}
        chains["sig1-P1"]["benchmarks"]["cost_calculator"]["touch"] = {}
        c1, _ = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chains"]
        self.assertEqual((c1["hedge_vs_far_touch_bps"], c1["hedge_vs_consolidated_mid_bps"]), (None, None))   # nothing recorded: unknown, never 0

    def test_books_that_cannot_fill_the_size_give_no_cost_calculator_value_and_window_vwap_keeps_its_edges(self):
        from crypto_stat_arb.metrics import window_vwap
        sig, r, chains = self._case()
        chains["sig1-P1"]["benchmarks"] = {"cost_calculator": {"basis": "H2", "ts": 1000.002, "venues": {"BINANCE": {"taker_bps": 1.7, "levels": [(100.02, 0.5)]}, "OKX": {"taker_bps": 5.0, "levels": []}}}, "vwap": {}}
        c1, c2 = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chains"]
        self.assertIsNone(c1["vs_cost_calculator_bps"])                                         # 0.6 against 0.5 displayed: not observed
        self.assertTrue(c1["benchmarks"]["cost_calculator"]["basis"].startswith("NOT OBSERVED"))
        self.assertAlmostEqual(c1["benchmarks"]["cost_calculator"]["unfilled"], 0.1)
        self.assertIsNotNone(c2["vs_cost_calculator_bps"])                                      # 0.4 fits
        self.assertEqual(c2["benchmarks"]["cost_calculator"]["venues"], ["BINANCE"])            # a venue with no level is left out
        ts, cq, cn = [10.0, 11.0, 11.0, 12.5], [1.0, 3.0, 4.0, 8.0], [100.0, 302.0, 404.0, 812.0]      # prints of 1 @ 100, 2 @ 101, 1 @ 102, 4 @ 102
        self.assertEqual(window_vwap(ts, cq, cn, 10.0, 11.0), {"vwap": (202.0 + 102.0) / 3.0, "qty": 3.0, "prints": 2})      # (t0, t1]: the print at t0 is out, both at t1 are in
        self.assertEqual(window_vwap(ts, cq, cn, 0.0, 99.0), {"vwap": 101.5, "qty": 8.0, "prints": 4})
        self.assertEqual(window_vwap(ts, cq, cn, 12.5, 99.0), {"vwap": None, "qty": 0.0, "prints": 0})
        self.assertEqual(window_vwap([], [], [], 0.0, 1.0), {"vwap": None, "qty": 0.0, "prints": 0})


class PartialPairs7Dec(unittest.TestCase):
    """User 7 Dec (review section 3): a maker fill not fully hedged gets realised, outstanding and marked-residual terms. Hand-calculated; SYNTHETIC numbers."""

    def base(self, side="buy", hedged=0.4, avg=100.05, fee=0.0):
        return {"maker_intent_id": "m1", "maker_venue": "BYBIT", "hedge_venue": "BINANCE", "maker_side": side, "maker_fill_ts": 1.0, "qty": 1.0, "maker_price": 100.0,
                "maker_fee": fee, "hedged_qty": hedged, "hedge_avg_price": avg if hedged else None, "fully_hedged": False, "hedge_children": 1 if hedged else 0}

    def test_buy_maker_partly_hedged_hand_calculated(self):
        from crypto_stat_arb.metrics import partial_hedge_terms
        # bought 1 at 100; sold 0.4 at 100.05 paying 0.004 fee; the bid side walks 0.6 at (0.3 x 100.02 + 0.3 x 100.00) / 0.6 = 100.01
        t = partial_hedge_terms(self.base(), [{"fee_delta": 0.004}], [(100.02, 0.3), (100.00, 1.0)], mark_venue="BINANCE", mark_ts=2.0, mark_basis="view book")
        self.assertAlmostEqual(t["realised_usdt"], 0.05 * 0.4 - 0.004, places=12)
        self.assertAlmostEqual(t["realised_bps"], 1.6, places=9)
        self.assertAlmostEqual(t["outstanding_qty"], 0.6, places=12)
        self.assertAlmostEqual(t["mark_price"], 100.01, places=9)
        self.assertTrue(t["mark_basis"].startswith("OBSERVED"))
        self.assertAlmostEqual(t["marked_residual_usdt"], 0.01 * 0.6, places=9)
        self.assertAlmostEqual(t["realised_plus_marked_bps"], 1.6 + 0.6, places=9)
        self.assertEqual(t["case"], "partly_hedged")

    def test_the_maker_fee_is_shared_by_quantity_and_a_sell_maker_signs_the_other_way(self):
        from crypto_stat_arb.metrics import partial_hedge_terms
        # sold 1 at 100 (fee 0.01); bought back 0.25 at 99.9 (fee 0.002); the ask side cannot fill 0.75 -> the touch 99.95, ESTIMATED
        t = partial_hedge_terms(self.base("sell", hedged=0.25, avg=99.9, fee=0.01), [{"fee": 0.002}], [(99.95, 0.5)], mark_venue="BINANCE", mark_ts=2.0, mark_basis="view book")
        self.assertAlmostEqual(t["realised_usdt"], 0.1 * 0.25 - 0.01 * 0.25 - 0.002, places=12)
        self.assertTrue(t["mark_basis"].startswith("ESTIMATED"))
        self.assertAlmostEqual(t["marked_residual_usdt"], 0.05 * 0.75 - 0.01 * 0.75, places=9)

    def test_nothing_hedged_and_no_book_is_unknown_never_zero(self):
        from crypto_stat_arb.metrics import partial_hedge_terms
        t = partial_hedge_terms(self.base(hedged=0.0), [], None, mark_venue=None, mark_ts=1.0, mark_basis="none")
        self.assertEqual((t["case"], t["realised_usdt"], t["outstanding_qty"]), ("no_hedge_fill", 0.0, 1.0))
        self.assertIsNone(t["marked_residual_usdt"])
        self.assertIsNone(t["realised_plus_marked_bps"])
        self.assertTrue(t["mark_basis"].startswith("UNKNOWN"))

    def test_the_block_sums_only_marked_rows_and_counts_the_rest(self):
        from crypto_stat_arb.metrics import partial_hedge_terms
        from new_backtest.session_replay import SessionReplay
        a = partial_hedge_terms(self.base(), [{"fee_delta": 0.004}], [(100.02, 0.3), (100.00, 1.0)], mark_venue="BINANCE", mark_ts=2.0, mark_basis="view book")
        b = partial_hedge_terms(self.base(hedged=0.0), [], None, mark_venue=None, mark_ts=1.0, mark_basis="none")
        blk = SessionReplay._partial_pairs_block([a, b])
        self.assertEqual((blk["count"], blk["rows_without_a_mark"]), (2, 1))
        self.assertEqual(blk["by_case"], {"partly_hedged": 1, "no_hedge_fill": 1})
        self.assertAlmostEqual(blk["marked_residual_usdt"], a["marked_residual_usdt"], places=12)
        self.assertAlmostEqual(blk["outstanding_qty"], 1.6, places=12)

    def test_the_replay_marks_at_the_last_hedge_fill_and_finds_the_venue_when_the_row_has_none(self):
        from types import SimpleNamespace
        from new_backtest.session_replay import SessionReplay
        snaps = {("fill", "h2"): {"BINANCE": {"bid": [(100.03, 5.0)], "ask": [(100.04, 5.0)]}, "BYBIT": {"bid": [(99.0, 5.0)], "ask": [(99.1, 5.0)]}},
                 ("fill", "m"): {"BINANCE": {"bid": [(100.01, 5.0)], "ask": [(100.02, 5.0)]}, "BYBIT": {"bid": [(99.0, 5.0)], "ask": [(99.1, 5.0)]}}}
        fake = SimpleNamespace(_cc_snaps=snaps)
        hedges = [{"fill_id": "h1", "ts_ns": 2_000_000_000, "fee_delta": 0.001}, {"fill_id": "h2", "ts_ns": 3_000_000_000, "fee_delta": 0.001}]
        t = SessionReplay._partial_pair(fake, self.base(), {"fill_id": "m", "ts_ns": 1_000_000_000, "venue": "BYBIT"}, hedges)
        self.assertEqual((t["mark_venue"], t["mark_ts"], t["mark_price"]), ("BINANCE", 3.0, 100.03))           # the last hedge fill's book, the bid (a maker buy is hedged by a sell)
        row = dict(self.base(hedged=0.0), hedge_venue=None)
        t = SessionReplay._partial_pair(fake, row, {"fill_id": "m", "ts_ns": 1_000_000_000, "venue": "BYBIT"}, [])
        self.assertEqual((t["mark_venue"], t["mark_price"]), ("BINANCE", 100.01))                              # nothing hedged: the maker fill's book, the one other venue
        self.assertIn("maker fill", t["mark_book"])


class Step5PredictedAndCalibration(unittest.TestCase):
    """Build instructions of 7 Dec, Step 5e and 5f: predicted columns beside the realised ones (shortfall_split, the cost chains, hedge_completion_markouts) and the calibration block of
    lifecycle_report. SYNTHETIC numbers, hand-calculated. A prediction that has no number is null, never 0; with no prediction given every result is exactly as before."""

    EST = {"static_walk_bps": 0.8, "arrival_bps": {"p50": 0.5, "p75": 1.2, "p95": 2.5}, "confidence": "fitted"}
    NONE = {"static_walk_bps": {"missing": "no venue could be walked"}, "arrival_bps": {"missing": "no arrival-cost table is configured"}, "confidence": "insufficient"}

    def test_the_columns_of_an_estimate_and_of_one_with_no_numbers(self):
        from crypto_stat_arb.metrics import PREDICTED_TERMS, predicted_columns
        self.assertEqual(PREDICTED_TERMS, ("predicted_static_walk_bps", "predicted_arrival_p50_bps", "predicted_arrival_p75_bps", "predicted_arrival_p95_bps"))
        self.assertEqual(predicted_columns(self.EST), {"predicted_static_walk_bps": 0.8, "predicted_arrival_p50_bps": 0.5, "predicted_arrival_p75_bps": 1.2, "predicted_arrival_p95_bps": 2.5,
                                                       "predicted_confidence": "fitted"})
        self.assertEqual(predicted_columns(self.NONE), {"predicted_static_walk_bps": None, "predicted_arrival_p50_bps": None, "predicted_arrival_p75_bps": None, "predicted_arrival_p95_bps": None,
                                                        "predicted_confidence": "insufficient"})

    def test_a_hedge_child_carries_its_prediction_beside_the_realised_terms_and_the_pair_only_when_every_child_has_one(self):
        from crypto_stat_arb.metrics import PREDICTED_TERMS
        sig, r, chains = CostChainP3()._case()
        plain = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        self.assertNotIn("chain_predicted", plain)                                           # nothing predicted: exactly as before
        self.assertFalse(any(k.startswith("predicted") for c in plain["chains"] for k in c))
        self.assertFalse(any(k.startswith("predicted") for k in plain["rows"][0]))
        kids = chains["sig1-P1"]["children"]
        kids[0]["predicted"], kids[1]["predicted"] = self.EST, self.NONE
        res = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)
        c1, c2 = res["chains"]
        self.assertAlmostEqual(c1["routing_drift_bps"], (100.02 - 100.0) * 100.0)             # realised: H2 100.02 (0.6 fits the first level) to H3 100.00, bps of the maker price 100
        self.assertAlmostEqual(c1["execution_walk_bps"], (100.0 - 99.99) * 100.0)
        self.assertEqual((c1["predicted_static_walk_bps"], c1["predicted_arrival_p50_bps"], c1["predicted_arrival_p95_bps"], c1["predicted_confidence"]), (0.8, 0.5, 2.5, "fitted"))
        self.assertEqual([c2[t] for t in PREDICTED_TERMS], [None] * 4)                        # no number: null, never 0
        self.assertEqual(c2["predicted_confidence"], "insufficient")
        self.assertEqual([res["chain_pairs"][0][t] for t in PREDICTED_TERMS], [None] * 4)     # one child has no prediction: the pair has none
        self.assertEqual(res["chain_predicted"]["predicted_arrival_p95_bps"], {"children": 1, "of": 2, "qty": 0.6, "qty_weighted_mean_bps": 2.5})
        for c, plain_c in zip(res["chains"], plain["chains"]):                                # no realised value moved
            self.assertEqual({k: v for k, v in c.items() if not k.startswith("predicted")}, plain_c)
        kids[1]["predicted"] = {"static_walk_bps": 0.3, "arrival_bps": {"p50": 0.1, "p75": 0.2, "p95": 0.5}, "confidence": "stale"}
        pair = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES, chains=chains)["chain_pairs"][0]
        self.assertAlmostEqual(pair["predicted_arrival_p95_bps"], 0.6 * 2.5 + 0.4 * 0.5)      # quantity weighted: 1.7
        self.assertAlmostEqual(pair["predicted_static_walk_bps"], 0.6 * 0.8 + 0.4 * 0.3)      # 0.60

    def test_the_plain_split_reads_the_prediction_of_the_signals_estimate(self):
        sig, r, chains = CostChainP3()._case()
        sig["estimate"]["hedge_cost"] = self.EST
        row0 = shortfall_split([r], {"sig1-P1": sig}, lambda *a: 1.0, ASSUMED_FEES)["rows"][0]
        self.assertEqual((row0["predicted_static_walk_bps"], row0["predicted_arrival_p75_bps"], row0["predicted_confidence"]), (0.8, 1.2, "fitted"))

    def test_hedge_completion_rows_carry_the_prediction_when_one_is_given(self):
        from crypto_stat_arb.metrics import hedge_completion_markouts
        rows = [{"maker_intent_id": "i1", "maker_venue": "BYBIT", "hedge_venue": "BINANCE", "maker_side": "buy", "fully_hedged": True}]
        links = {"rows": [(["m1"], ["h1"])]}
        mids = {"m1": {"ts": 1.0, "mids": {"BYBIT": 100.0, "BINANCE": 100.1}}, "h1": {"ts": 1.05, "mids": {"BYBIT": 100.01, "BINANCE": 100.1}}}
        self.assertFalse(any(k.startswith("predicted") for k in hedge_completion_markouts(rows, links, mids)["rows"][0]))
        got = hedge_completion_markouts(rows, links, mids, predicted={"i1": self.EST})["rows"][0]
        self.assertEqual((got["predicted_arrival_p95_bps"], got["predicted_confidence"]), (2.5, "fitted"))
        self.assertAlmostEqual(got["maker_leg_bps"], (100.01 - 100.0) / 100.0 * 1e4)          # the realised columns are as before
        none = hedge_completion_markouts(rows, links, mids, predicted={})["rows"][0]           # asked for, but this pair has no estimate: null columns
        self.assertIsNone(none["predicted_arrival_p95_bps"])
        self.assertIsNone(none["predicted_confidence"])

    @staticmethod
    def _samples():
        q = {"p50": 1.0, "p75": 2.0, "p95": 4.0}
        mk = lambda realised, vol: {"venue": "BINANCE", "size_max_base": 1.0, "predicted": q, "realised_bps": realised, "confidence": "fitted", "regime": {"volatility": vol}}
        return [mk(0.5, "low")] * 10 + [mk(1.5, "high")] * 5 + [mk(3.0, "high")] * 4 + [mk(5.0, "high")] + \
               [{"venue": "OKX", "size_max_base": None, "predicted": None, "realised_bps": 0.7, "confidence": "insufficient", "regime": {"volatility": "low"}}] * 2

    def test_coverage_mean_error_and_acceptance_by_cell(self):
        from crypto_stat_arb.metrics import prediction_calibration
        out = prediction_calibration(self._samples(), min_samples=20)
        cell = {(c["venue"], c["size_max_base"], c["regime"]): c for c in out["cells"]}
        a = cell[("BINANCE", 1.0, "all")]
        self.assertEqual((a["samples"], a["without_prediction"]), (20, 0))
        self.assertEqual(a["coverage"], {"p50": 10 / 20, "p75": 15 / 20, "p95": 19 / 20})     # realised at or below the predicted quantile: 10, 15 and 19 of 20
        self.assertAlmostEqual(a["mean_error_bps"], 29.5 / 20 - 1.0)                          # mean realised 1.475 less the p50 of 1: 0.475
        self.assertEqual(a["acceptance"], "pass")                                             # p95 coverage 95% is inside 93% to 97% on 20 >= 20 samples
        low, high = cell[("BINANCE", 1.0, "volatility:low")], cell[("BINANCE", 1.0, "volatility:high")]
        self.assertEqual((low["samples"], low["coverage"]["p95"], low["acceptance"]), (10, 1.0, "insufficient"))
        self.assertEqual(high["coverage"], {"p50": 0.0, "p75": 0.5, "p95": 0.9})
        self.assertAlmostEqual(high["mean_error_bps"], (7.5 + 12.0 + 5.0) / 10 - 1.0)         # 1.45
        okx = cell[("OKX", None, "all")]
        self.assertEqual((okx["samples"], okx["without_prediction"], okx["coverage"], okx["mean_error_bps"], okx["acceptance"]), (0, 2, None, None, "insufficient"))
        self.assertEqual(okx["confidence"], {"insufficient": 2})
        self.assertEqual((out["samples"], out["without_prediction"]), (22, 2))
        self.assertEqual(prediction_calibration(self._samples(), min_samples=10)["cells"][0]["venue"], "BINANCE")
        fail = {(c["venue"], c["regime"]): c["acceptance"] for c in prediction_calibration(self._samples(), min_samples=10)["cells"]}
        self.assertEqual((fail[("BINANCE", "volatility:low")], fail[("BINANCE", "volatility:high")]), ("fail", "fail"))   # 100% and 90%: outside 93% to 97%
        self.assertEqual(prediction_calibration(self._samples())["cells"][0]["acceptance"], "insufficient")              # the plan's 456 samples by default

    def test_the_lifecycle_report_gains_the_block_only_when_predictions_are_given(self):
        from crypto_stat_arb.metrics import lifecycle_report
        base = 1_700_000_000.0
        per_second = {int(base) + k: (float(k % 7), 1.0 + (k % 5), 50.0 + (k % 11) * 10) for k in range(0, 60)}
        cuts = {"volatility": [2.0, 4.0], "spread": [2.0, 4.0], "liquidity": [80.0, 120.0]}
        self.assertNotIn("hedge_cost_calibration", lifecycle_report([], [], [], [], per_second, cuts))
        q = {"p50": 1.0, "p75": 2.0, "p95": 4.0}
        mk = lambda dt, realised: {"ts": base + dt, "venue": "BINANCE", "size_max_base": 1.0, "predicted": q, "realised_bps": realised, "confidence": "fitted"}
        rep = lifecycle_report([], [], [], [], per_second, cuts, predictions=[mk(0, 0.5), mk(0, 0.5), mk(0, 1.5), mk(0, 5.0), mk(5, 3.0)])
        cell = {c["regime"]: c for c in rep["hedge_cost_calibration"]["cells"]}
        self.assertEqual(cell["all"]["coverage"], {"p50": 2 / 5, "p75": 3 / 5, "p95": 4 / 5})
        self.assertAlmostEqual(cell["all"]["mean_error_bps"], 10.5 / 5 - 1.0)                 # 1.1
        self.assertEqual((cell["volatility:low"]["samples"], cell["volatility:low"]["coverage"]["p95"]), (4, 3 / 4))    # second 0: volatility 0, at or below the first cut
        self.assertEqual((cell["volatility:high"]["samples"], cell["volatility:high"]["coverage"]), (1, {"p50": 0.0, "p75": 0.0, "p95": 1.0}))   # second 5: volatility 5, above the second cut
        self.assertEqual((cell["spread:low"]["samples"], cell["liquidity:low"]["samples"], cell["liquidity:mid"]["samples"]), (5, 4, 1))
        self.assertEqual(cell["all"]["acceptance"], "insufficient")


class CostDictionaryP9(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P9): every shortfall_split term (plain and chain), every estimate_at_decision field and the review's five terms are in COST_DICTIONARY with definition, unit, sign and
    timestamp; every row has a framework heading (owner 6 Dec: the v2 framework's mapping); docs/metric_dictionary.md carries exactly the generated table; fitted curves are labelled
    OBSERVATIONAL_PUBLIC_FLOW."""

    def test_every_emitted_field_is_defined(self):
        import re
        from crypto_stat_arb.metrics import COST_DICTIONARY, CHAIN_TERMS
        names = {n for n, *_ in COST_DICTIONARY}
        self.assertTrue({"M0-Ma", "H1-H0", "H2-H1", "H3-H2", "He-H3"} <= names)
        plain = {"delay_drift_bps", "hedge_latency_drift_bps", "execution_walk_bps", "fee_diff_bps", "quote_price_term_bps", "believed_allowances_bps"}
        self.assertTrue(plain <= names)
        self.assertTrue(set(CHAIN_TERMS) | {"believed_allowances_ex_funding_bps", "residual_bps"} <= names)
        from crypto_stat_arb.metrics import QUOTE_PRICE_REST_PARTS
        self.assertTrue(set(QUOTE_PRICE_REST_PARTS) <= names)                      # user 7 Dec: the parts of quote_price_rest
        from crypto_stat_arb.metrics import BENCHMARK_TERMS
        self.assertTrue(set(BENCHMARK_TERMS) <= names)                             # user 7 Dec: the execution benchmarks
        from crypto_stat_arb.metrics import PREDICTED_TERMS
        self.assertTrue(set(PREDICTED_TERMS) | {"predicted_confidence", "hedge_cost"} <= names)   # build instructions 7 Dec, Step 5f: the predicted columns
        src = (Path(__file__).resolve().parents[1] / "src" / "crypto_stat_arb" / "strategies" / "arb_strategy.py").read_text()
        body = src[src.index("def _decision_estimate"):src.index("def hedge_leg")]
        est_keys = set(re.findall(r'"([a-z_]+)":', body)) - {"missing"}
        self.assertEqual(est_keys - names, set())
        for row in COST_DICTIONARY:
            self.assertEqual(len(row), 6)
            self.assertTrue(all(isinstance(x, str) and x for x in row), row)

    def test_the_docs_carry_the_generated_table(self):
        from crypto_stat_arb.metrics import cost_dictionary_markdown
        doc = (Path(__file__).resolve().parents[1] / "docs" / "metric_dictionary.md").read_text()
        self.assertIn(cost_dictionary_markdown(), doc)
        self.assertNotIn("PENDING", cost_dictionary_markdown())

    def test_every_row_has_a_framework_heading_and_the_chain_maps_as_the_v2_framework(self):
        from crypto_stat_arb.metrics import COST_DICTIONARY, FRAMEWORK_HEADING_OF, FRAMEWORK_HEADINGS, FRAMEWORK_HEADING_NONE
        self.assertEqual(FRAMEWORK_HEADINGS, ("Delay drift", "Hedge latency drift", "Market impact", "Fees", "Opportunity"))
        names = [n for n, *_ in COST_DICTIONARY]
        self.assertEqual(set(FRAMEWORK_HEADING_OF), set(names))
        self.assertTrue(set(FRAMEWORK_HEADING_OF.values()) <= set(FRAMEWORK_HEADINGS) | {FRAMEWORK_HEADING_NONE})
        want = {"H1-H0": "Delay drift", "delay_drift_bps": "Delay drift", "delay_size_basis_bps": "Delay drift", "delay_market_bps": "Delay drift",
                "H2-H1": "Hedge latency drift", "H3-H2": "Hedge latency drift", "hedge_latency_drift_bps": "Hedge latency drift",
                "notification_processing_drift_bps": "Hedge latency drift", "routing_drift_bps": "Hedge latency drift",
                "He-H3": "Market impact", "execution_walk_bps": "Market impact", "fee_diff_bps": "Fees",
                "M0-Ma": "none", "quote_price_term_bps": "none", "quote_price_amend_bps": "none", "quote_price_rest_bps": "none",
                "quote_price_basis_bps": "none", "quote_price_placement_bps": "none", "quote_price_improvement_bps": "none", "quote_price_unattributed_bps": "none",
                "funding_bps": "none", "believed_allowances_bps": "none", "believed_allowances_ex_funding_bps": "none", "residual_bps": "none",
                "p_fill": "Opportunity", "opportunity_cost_bps": "Opportunity"}
        self.assertEqual({k: FRAMEWORK_HEADING_OF[k] for k in want}, want)

    def test_fitted_curves_are_labelled_observational_public_flow(self):
        from crypto_stat_arb.simulation.impact import CURVE_LABEL, TOTAL_COST_SCALING
        self.assertEqual(CURVE_LABEL, "OBSERVATIONAL_PUBLIC_FLOW")
        self.assertIn("1 + delta", TOTAL_COST_SCALING)
