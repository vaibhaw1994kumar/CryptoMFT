"""Owner 13 Nov, edge calibration item 3: the expected funding cost for the expected holding time is added to funding_holding_bps from the derivative stream's predicted rates. OFF by default (the constant, bit-identical);
a credit never raises the edge under floor_zero; a missing or stale rate adds 0 and is counted. SYNTHETIC rates, tests only."""
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
from crypto_stat_arb.simulation.venue_state import VenueState
from crypto_stat_arb.strategies.arb_strategy import InventoryBook
from test_entry_hedge_vwap import DEEP_TOUCH, NOW, books, signal_for, strategy, THIN_TOUCH

H8 = 8 * 3600.0


def with_rates(strat, bybit, binance, ts=NOW):
    strat.observe_funding_rate("bybit", bybit, H8, ts)
    strat.observe_funding_rate("binance", binance, H8, ts)
    return strat


class FundingTerm(unittest.TestCase):
    def test_default_is_exactly_the_constant_and_reads_no_rate(self):
        s = strategy("touch", funding_holding_bps=0.3)
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.3)
        self.assertEqual(s.rejects.get("funding_term_unavailable", 0), 0)

    def test_a_long_pays_a_positive_rate_and_the_short_receives_it(self):
        s = with_rates(strategy("touch", funding_expected_holding_s=3600.0), 0.0001, 0.00005)
        # bid: long bybit (0.0001 / 8 h), short binance (0.00005 / 8 h): net cost (0.0001 - 0.00005) x (3600 / 28800) x 1e4 = 0.0625 bps
        self.assertAlmostEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.0625, places=12)
        # ask: long binance, short bybit: the sign flips, a credit; floor_zero never lets it raise the edge
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "ask", NOW), 0.0)

    def test_credit_allow_lowers_the_cost(self):
        s = with_rates(strategy("touch", funding_expected_holding_s=3600.0, funding_credit="allow"), 0.0001, 0.00005)
        self.assertAlmostEqual(s._funding_holding_bps("bybit", "binance", "ask", NOW), -0.0625, places=12)

    def test_the_term_is_added_to_the_constant(self):
        s = with_rates(strategy("touch", funding_expected_holding_s=3600.0, funding_holding_bps=0.2), 0.0001, 0.00005)
        self.assertAlmostEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.2625, places=12)

    def test_a_missing_or_stale_rate_adds_nothing_and_is_counted(self):
        s = strategy("touch", funding_expected_holding_s=3600.0, funding_holding_bps=0.2)
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.2)
        self.assertEqual(s.rejects["funding_term_unavailable"], 1)
        with_rates(s, 0.0001, 0.00005, ts=NOW - 1000.0)                                  # older than funding_rate_max_age_s (600)
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.2)
        self.assertEqual(s.rejects["funding_term_unavailable"], 2)

    def test_a_positive_cost_lowers_the_quote_price_and_the_entry_edge_stays_consistent_with_quote_validity(self):
        plain = signal_for(strategy("vwap"), books(THIN_TOUCH))
        s = with_rates(strategy("vwap", funding_expected_holding_s=86_400.0), 0.0006, 0.0)    # 1 day at 6 bps per 8 h on the long venue: 18 bps cost
        sig = signal_for(s, books(THIN_TOUCH))
        if sig is not None:
            self.assertLess(sig.buy_price, plain.buy_price)
            _, net, why = s.quote_validity("bybit", "buy", sig.buy_price, sig.qty, books(THIN_TOUCH), NOW)
            self.assertEqual(why, "ok")
            self.assertAlmostEqual(sig.conditional_edge_bps, net, places=10)
        else:                                                                             # a cost this large may leave no quote that improves the maker book: also a correct answer
            self.assertGreaterEqual(s.rejects.get("no_edge", 0), 1)

    def test_validation(self):
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig
        for bad in (dict(funding_credit="x"), dict(funding_expected_holding_s=-1.0), dict(funding_rate_max_age_s=0.0)):
            with self.assertRaises(ValueError):
                ArbConfig(**bad)


class Routing(unittest.TestCase):
    def tick(self, venue="BYBIT", rate="0.0001", hours=Decimal("8")):
        return SimpleNamespace(venue=venue, funding_rate=Decimal(rate), funding_interval_hours=hours, receive_ts_ns=int(NOW * 1e9), next_funding_ts_ns=None)

    def shim(self, holding):
        strat = strategy("touch", funding_expected_holding_s=holding)
        return strat, ArbSessionStrategy(strat, ledger=None, oms=None, states={}, instruments=None, instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})

    def test_the_session_hook_maps_the_core_venue_to_the_feed_venue_and_the_interval_to_seconds(self):
        strat, shim = self.shim(3600.0)
        shim.on_derivative(self.tick("BINANCE", "0.0002", Decimal("4")))
        self.assertEqual(strat._funding_rates["binance"], (0.0002, 4 * 3600.0, NOW))

    def test_off_means_nothing_is_read(self):
        strat, shim = self.shim(0.0)
        shim.on_derivative(self.tick())
        self.assertEqual(strat._funding_rates, {})

    def test_the_trading_session_routes_derivative_ticks_to_a_strategy_with_the_hook_only(self):
        from crypto_stat_arb.session import TradingSession
        got = []
        session = SimpleNamespace(strategies=[SimpleNamespace(on_derivative=got.append), SimpleNamespace()], exchange_marks={}, funding=SimpleNamespace(configured=False))
        TradingSession.on_derivative(session, SimpleNamespace(venue="BYBIT", instrument_id="X", mark_price=None, receive_ts_ns=1, funding_rate=None, next_funding_ts_ns=None))
        self.assertEqual(len(got), 1)


class EdgeLevel(unittest.TestCase):
    """Owner 14 Nov item 1: a net cost lowers the edge (and so the quote price), a net credit under floor_zero changes nothing, both signs."""

    def test_a_net_cost_lowers_the_quote_price_and_a_net_credit_is_zero(self):
        def limit(strat, side):
            f = strat._funding_holding_bps("bybit", "binance", side, NOW)
            return strat._quote_limit(side, 100.30 if side == "bid" else 100.20, 4.5, 0.0, f), f
        plain_bid, _ = limit(strategy("vwap"), "bid")
        cost_bid, f_cost = limit(with_rates(strategy("vwap", funding_expected_holding_s=28_800.0), 0.0003, 0.0), "bid")        # bid: long bybit pays 3 bps / 8 h, for 8 h: 3 bps
        credit_bid, f_credit = limit(with_rates(strategy("vwap", funding_expected_holding_s=28_800.0), 0.0, 0.0003), "bid")    # the long venue receives: a net credit
        self.assertAlmostEqual(f_cost, 3.0, places=9)
        self.assertLess(cost_bid, plain_bid)                                                      # the quote may rest only 3 bps lower
        self.assertAlmostEqual((plain_bid - cost_bid) / plain_bid * 1e4, 3.0, places=1)
        self.assertEqual((f_credit, credit_bid), (0.0, plain_bid))                                # floor_zero: funding never raises what a bid may pay
        plain_ask, _ = limit(strategy("vwap"), "ask")
        cost_ask, f_ask = limit(with_rates(strategy("vwap", funding_expected_holding_s=28_800.0), 0.0, 0.0003), "ask")        # ask: long is binance (pays 3 bps), short bybit
        self.assertAlmostEqual(f_ask, 3.0, places=9)
        self.assertGreater(cost_ask, plain_ask)                                                   # a sell quote may rest only higher

FUND_T = NOW + 100.0


def stream(strat, bybit_next=FUND_T, binance_next=FUND_T, at=NOW):
    strat.observe_funding_rate("bybit", None, H8, at, bybit_next)
    strat.observe_funding_rate("binance", None, H8, at, binance_next)
    return strat


class FundingWindow(unittest.TestCase):
    """Owner 14 Nov item 2: no new quote within 30 s before a funding timestamp on either venue; resting quotes withdrawn at the window start; quoting resumes when the stream shows the next settlement;
    no next-funding time = not evaluable (counted, nothing blocked)."""

    def evaluate(self, strat, now):
        bks = books(DEEP_TOUCH)
        for b in bks.values():
            b.apply_snapshot([[p, q] for p, q in b._bids.items()], [[p, q] for p, q in b._asks.items()], now)       # fresh touches at `now`
        return strat.evaluate(bks, {v: VenueState(v) for v in bks}, InventoryBook(), now)

    def test_states_across_the_settlement_and_either_venue(self):
        s = stream(strategy("touch", funding_window_s=30.0))
        self.assertEqual(s.funding_window_state(FUND_T - 31.0), ("open", ""))
        self.assertEqual(s.funding_window_state(FUND_T - 30.0)[0], "blocked")
        self.assertEqual(s.funding_window_state(FUND_T)[0], "blocked")
        self.assertEqual(s.funding_window_state(FUND_T + 29.0)[0], "blocked")                    # the settlement passed, the stream has not moved on yet
        s.observe_funding_rate("bybit", None, H8, FUND_T + 2.0, FUND_T + H8)                    # the stream shows the next settlement on one venue only
        self.assertEqual(s.funding_window_state(FUND_T + 3.0), ("blocked", "binance"))           # the other venue still blocks
        s.observe_funding_rate("binance", None, H8, FUND_T + 2.0, FUND_T + H8)
        self.assertEqual(s.funding_window_state(FUND_T + 3.0), ("open", ""))                     # resumed once funding is booked
        # the fallback: the stream never moves on, 30 s after the timestamp the held one is stale: not evaluable, not blocked forever
        t = stream(strategy("touch", funding_window_s=30.0))
        self.assertEqual(t.funding_window_state(FUND_T + 31.0)[0], "not_evaluable")

    def test_either_venue_alone_closes_the_window(self):
        s = stream(strategy("touch", funding_window_s=30.0), bybit_next=FUND_T + 10_000.0, binance_next=FUND_T)
        self.assertEqual(s.funding_window_state(FUND_T - 10.0), ("blocked", "binance"))

    def test_a_blocked_window_makes_no_signal_and_counts_it_and_open_makes_one(self):
        s = stream(strategy("touch", funding_window_s=30.0))
        self.assertIsNone(self.evaluate(s, FUND_T - 10.0))
        self.assertEqual(s.rejects["funding_window"], 1)
        self.evaluate(s, NOW)                                                                    # 100 s before: open, nothing more counted
        self.assertEqual(s.rejects["funding_window"], 1)

    def test_not_evaluable_is_labelled_and_blocks_nothing(self):
        s = strategy("touch", funding_window_s=30.0)                                             # no derivative data at all
        self.evaluate(s, NOW)
        self.assertEqual(s.rejects["funding_window_not_evaluable"], 1)
        self.assertEqual(s.rejects.get("funding_window", 0), 0)

    def test_off_is_identical_to_no_window(self):
        s = strategy("touch")
        self.evaluate(s, NOW)
        self.assertEqual({k for k in s.rejects if k.startswith("funding")}, set())                # off: no funding counter exists, nothing is read

    def test_resting_quotes_are_withdrawn_at_the_window_start_with_the_reason(self):
        from decimal import Decimal
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        strat = stream(strategy("touch", funding_window_s=30.0))
        child = ChildOrder(order_id="q1", parent_id="p", opportunity_id="o", venue="BYBIT", instrument_id="SOL-USDT-PERP", side=Side.BUY, quantity=Decimal("1"), limit_price=Decimal("100.2"),
                           state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"), post_only=True)
        shim = ArbSessionStrategy(strat, ledger=None, oms=SimpleNamespace(live_plans=lambda: [SimpleNamespace(children=[child])]), states={}, instruments=None, instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})
        self.assertEqual(shim.quotes_to_withdraw({}, int((FUND_T - 31.0) * 1e9)), [])            # before the window: nothing
        out = shim.quotes_to_withdraw({}, int((FUND_T - 30.0) * 1e9))
        self.assertEqual([(q["order_id"], q["reason"]) for q in out], [("q1", "funding_window")])

    def test_the_session_hook_feeds_the_next_funding_time_even_with_no_funding_term(self):
        strat = strategy("touch", funding_window_s=30.0)
        shim = ArbSessionStrategy(strat, ledger=None, oms=None, states={}, instruments=None, instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})
        shim.on_derivative(SimpleNamespace(venue="BYBIT", funding_rate=Decimal("0.0001"), funding_interval_hours=None, receive_ts_ns=int(NOW * 1e9), next_funding_ts_ns=int(FUND_T * 1e9)))
        self.assertEqual(strat._next_funding["bybit"], FUND_T)
        self.assertEqual(strat._funding_rates, {})                                               # no funding term configured: the rate is not kept



class CloseWithdrawExemption(unittest.TestCase):
    """Owner 21 Nov (item 6 c): arb.close_withdraw. "all" (default; every profile, v1_18 included) keeps today's rule. "edge_closes_only" keeps a resting closing quote sent by a NON-edge trigger out of both
    the validity withdrawal and the funding-window blanket withdrawal; opening quotes and edge closes are withdrawn as before. time_stop stays off in v1_18."""
    CLOSE = dict(close_pairs="reduce_only_quote", close_reservation=True, count_pending_exposure=True)

    def shim(self, mode, **kw):
        from crypto_stat_arb.models import ChildOrder, OrderState, Side
        strat = stream(strategy("touch", close_withdraw=mode, **self.CLOSE, **kw))
        plans, signals = {}, {}
        for oid, trigger, side in (("close_ts", "time_stop", Side.SELL), ("close_edge", "edge", Side.SELL), ("open", None, Side.BUY)):
            child = ChildOrder(order_id=oid, parent_id=oid, opportunity_id=f"o_{oid}", venue="BYBIT", instrument_id="SOL-USDT-PERP", side=side, quantity=Decimal("1"), limit_price=Decimal("100.2"),
                               state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"), post_only=True)
            plans[oid] = SimpleNamespace(children=[child], opportunity=SimpleNamespace(opportunity_id=f"o_{oid}"))
            signals[f"o_{oid}"] = SimpleNamespace(close_trigger=trigger)
        shim = ArbSessionStrategy(strat, ledger=None, oms=SimpleNamespace(plans=plans, live_plans=plans.values), states={}, instruments=None, instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"},
                                  view_books=lambda: {})
        shim.signals.update(signals)
        return strat, shim

    def test_the_funding_window_blanket_withdrawal(self):
        _, all_ = self.shim("all", funding_window_s=30.0)
        self.assertEqual(sorted(q["order_id"] for q in all_.quotes_to_withdraw({}, int((FUND_T - 30.0) * 1e9))), ["close_edge", "close_ts", "open"])       # today's rule
        _, only = self.shim("edge_closes_only", funding_window_s=30.0)
        self.assertEqual(sorted(q["order_id"] for q in only.quotes_to_withdraw({}, int((FUND_T - 30.0) * 1e9))), ["close_edge", "open"])
        self.assertEqual((only.withdraw_exempt_checks, only.withdraw_exempt_orders), (1, {"close_ts"}))
        self.assertEqual((all_.withdraw_exempt_checks, all_.withdraw_exempt_orders), (0, set()))

    def test_the_validity_withdrawal(self):
        for mode, expect in (("all", ["close_edge", "close_ts", "open"]), ("edge_closes_only", ["close_edge", "open"])):
            strat, shim = self.shim(mode, quote_withdraw=True)
            strat.quote_validity = lambda *a: (False, -1.0, "edge_below_threshold")                 # every quote's edge is gone
            out = shim.quotes_to_withdraw({}, int(NOW * 1e9))
            self.assertEqual(sorted(q["order_id"] for q in out), expect, mode)
            self.assertEqual({q["reason"] for q in out}, {"edge_below_threshold"})

    def test_the_key_is_validated_and_off_in_the_candidate(self):
        with self.assertRaisesRegex(ValueError, "must be 'all' or 'edge_closes_only'"):
            strategy("touch", close_withdraw="some", **self.CLOSE)
        with self.assertRaisesRegex(ValueError, "needs close_pairs reduce_only_quote and close_reservation"):
            strategy("touch", close_withdraw="edge_closes_only", close_pairs="reduce_only_quote", count_pending_exposure=True)
        from new_backtest.profiles import load_profile
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_18_case_exit_triggers"):
            self.assertNotIn("close_withdraw", load_profile(name)["arb"], name)                    # absent = "all": the switch changes behaviour, so it stays off
            self.assertNotIn("time_stop", load_profile("perp_perp_maker_taker_v1_18")["arb"]["close_triggers"])


if __name__ == "__main__":
    unittest.main()


class FundingHorizonP6(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P6): arb.funding_horizon settlements = the expected funding cost counts each venue's OWN settlements inside arb.planned_holding_s (ASSUMED), from its own interval and
    next funding time, instead of holding_s x rate per second with an 8 h default interval. Missing interval or next time: NOT_EVALUABLE, counted, the constant only. OFF (linear) = today."""

    def _s(self, **kw):
        return strategy("touch", funding_horizon="settlements", planned_holding_s=3 * 3600.0, **kw)

    def test_each_venue_counts_its_own_settlements_inside_the_planned_holding(self):
        s = self._s()
        s.observe_funding_rate("bybit", 0.0001, 8 * 3600.0, NOW, NOW + 3600.0)          # one settlement inside 3 h (the next is 9 h away)
        s.observe_funding_rate("binance", 0.00005, 3600.0, NOW, NOW + 600.0)          # hourly: NOW + 600, + 4200, + 7800 -> three
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.0)  # long bybit pays 1 x 1 bp, short binance receives 3 x 0.5 bp: a credit, floored
        self.assertAlmostEqual(s._funding_holding_bps("bybit", "binance", "ask", NOW), (3 * 0.00005 - 0.0001) * 1e4, places=12)
        self.assertEqual(s.rejects.get("funding_horizon_not_evaluable", 0), 0)

    def test_no_settlement_inside_the_holding_costs_nothing(self):
        s = self._s()
        s.observe_funding_rate("bybit", 0.001, 8 * 3600.0, NOW, NOW + 5 * 3600.0)
        s.observe_funding_rate("binance", 0.0, 8 * 3600.0, NOW, NOW + 5 * 3600.0)
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.0)  # the linear rule would charge 3/8 of 10 bps

    def test_a_next_time_just_passed_rolls_by_its_interval_and_a_stale_one_is_not_evaluable(self):
        s = self._s()
        s.observe_funding_rate("bybit", 0.0001, 3600.0, NOW, NOW - 50.0)                # passed 50 s ago, stream not refreshed: next ones at NOW + 3550, + 7150, + 10750
        s.observe_funding_rate("binance", 0.0, 3600.0, NOW, NOW + 100.0)
        self.assertAlmostEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 3 * 0.0001 * 1e4, places=12)
        s.observe_funding_rate("bybit", 0.0001, 3600.0, NOW, NOW - 4000.0)              # more than one interval old: not evaluable
        self.assertEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW, ), 0.0)
        self.assertEqual(s.rejects["funding_horizon_not_evaluable"], 1)

    def test_missing_interval_or_next_time_is_not_evaluable_never_8_hours(self):
        strat = self._s(funding_holding_bps=0.2)
        shim = ArbSessionStrategy(strat, ledger=None, oms=None, states={}, instruments=None, instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})
        tick = lambda v, hours, nxt: SimpleNamespace(venue=v, funding_rate=Decimal("0.0001"), funding_interval_hours=hours, receive_ts_ns=int(NOW * 1e9),
                                                     next_funding_ts_ns=None if nxt is None else int(nxt * 1e9))
        shim.on_derivative(tick("BYBIT", None, NOW + 600.0))                             # no interval on the tick
        shim.on_derivative(tick("BINANCE", Decimal("8"), NOW + 600.0))
        self.assertEqual(strat._funding_holding_bps("bybit", "binance", "bid", NOW), 0.2)
        self.assertEqual(strat.rejects["funding_horizon_not_evaluable"], 1)
        shim.on_derivative(tick("BYBIT", Decimal("8"), None))                            # an interval, but never a next time
        strat._next_funding.pop("bybit", None)
        self.assertEqual(strat._funding_holding_bps("bybit", "binance", "bid", NOW), 0.2)
        self.assertEqual(strat.rejects["funding_horizon_not_evaluable"], 2)

    def test_linear_default_is_unchanged_and_the_keys_are_validated(self):
        from crypto_stat_arb.strategies.arb_strategy import ArbConfig
        self.assertEqual(ArbConfig().funding_horizon, "linear")
        for bad in (dict(funding_horizon="x"), dict(funding_horizon="settlements"), dict(planned_holding_s=-1.0)):
            with self.assertRaises(ValueError):
                ArbConfig(**bad)
        s = with_rates(strategy("touch", funding_expected_holding_s=3600.0, planned_holding_s=99.0), 0.0001, 0.00005)
        self.assertAlmostEqual(s._funding_holding_bps("bybit", "binance", "bid", NOW), 0.0625, places=12)   # linear ignores planned_holding_s


class FundingCounterfactualP7(unittest.TestCase):
    """Owner 3 Dec (Phase 4 P7): every evaluation the funding rules refused, with the edge under the alternative, labelled COUNTERFACTUAL. Record only: the decision is the same with it on."""

    def _pair(self, **kw):
        off = with_rates(strategy("vwap", funding_expected_holding_s=86_400.0, **kw), 0.0006, 0.0)       # 1 day at 6 bps per 8 h on the long venue: 18 bps cost
        on = with_rates(strategy("vwap", funding_expected_holding_s=86_400.0, funding_counterfactual=True, **kw), 0.0006, 0.0)
        return off, on

    def test_a_refusal_by_the_funding_term_is_recorded_and_the_decision_is_unchanged(self):
        off, on = self._pair()
        a, b = signal_for(off, books(DEEP_TOUCH)), signal_for(on, books(DEEP_TOUCH))
        self.assertEqual(a is None, b is None)
        self.assertEqual(off.rejects, on.rejects)
        self.assertEqual(off.funding_counterfactuals, [])
        rows = [r for r in on.funding_counterfactuals if r["kind"] == "refused_by_funding_term"]
        self.assertTrue(on.rejects.get("no_edge"))                                         # 18 bps of funding refuses this quote
        self.assertTrue(rows)
        for r in rows:
            self.assertEqual(r["label"], "COUNTERFACTUAL")
            if r.get("stage") == "quote_limit_not_inside_the_touch":                     # the funding cost pushed the quote limit to or below the touch: without it, the limit is inside
                self.assertLess(r["quote_limit"], r["quote_limit_without_funding_term"])
                self.assertTrue(r["touch_bid"] < r["quote_limit_without_funding_term"] < r["touch_ask"])
            else:
                self.assertLess(r["net_bps"], r["min_net_edge_bps"])
                self.assertGreaterEqual(r["net_bps_without_funding_term"], r["min_net_edge_bps"])

    def test_not_recorded_when_the_funding_term_was_not_what_refused_it(self):
        s = strategy("vwap", funding_counterfactual=True)
        s._note_funding_counterfactual(NOW, "bid", "bybit", net_bps=-5.0, funding_bps=0.1)
        self.assertEqual(s.funding_counterfactuals, [])
        s._note_funding_counterfactual(NOW, "bid", "bybit", net_bps=0.5, funding_bps=2.0)
        self.assertEqual(len(s.funding_counterfactuals), 1)

    def test_a_window_refusal_is_recorded_with_the_edge_not_computed(self):
        s = strategy("touch", funding_window_s=60.0, funding_counterfactual=True)
        s.observe_funding_rate("bybit", None, H8, NOW, NOW + 30.0)
        s.observe_funding_rate("binance", None, H8, NOW, NOW + 3600.0)
        bks = books(DEEP_TOUCH)
        self.assertIsNone(s.evaluate(bks, {v: VenueState(v) for v in bks}, InventoryBook(), NOW))
        r = s.funding_counterfactuals[-1]
        self.assertEqual((r["kind"], r["window_venue"], r["net_bps_without_funding_window"], r["label"]), ("refused_by_funding_window", "bybit", None, "COUNTERFACTUAL"))
        self.assertIn("not_computed_because", r)


class FundingCounterfactualShrunkP7(unittest.TestCase):
    def test_a_shrunk_signal_is_read_from_the_estimates_terms(self):
        from types import SimpleNamespace as NS
        from new_backtest.session_replay import SessionReplay
        fake = NS(strategy=NS(config=NS(funding_holding_bps=0.0, funding_horizon="linear"), funding_counterfactuals=[], funding_counterfactuals_dropped=0))
        sigs = [{"opportunity_id": "a", "ts": 1.0, "net_edge_bps": 1.2, "estimate": {"terms": {"funding_holding_bps": 0.4}}},
                {"opportunity_id": "b", "ts": 2.0, "net_edge_bps": 1.5, "estimate": {"terms": {"funding_holding_bps": 0.0}}}, {"opportunity_id": "c", "ts": 3.0, "net_edge_bps": 2.0}]
        out = SessionReplay._funding_counterfactual(fake, sigs)
        rows = out["_funding_counterfactual"]
        self.assertEqual([r["opportunity_id"] for r in rows], ["a"])
        self.assertAlmostEqual(rows[0]["net_bps_without_funding_term"], 1.6)
        self.assertEqual(out["funding_counterfactual"]["signals_without_an_estimate"], 1)
