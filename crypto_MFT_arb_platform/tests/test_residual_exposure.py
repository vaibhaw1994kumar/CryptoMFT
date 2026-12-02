"""Worst-case legging reservation, aggregate residual bound and marked plan PnL.

Live paper cycles ended holding 0.003-0.007 BTC of unhedged base against a
0.002 ``max_residual_base``: every orphan leg (0.001) was "within bound" on
its own, none was unwound, and each was booked as ~78 USDT of cash PnL.
"""

from dataclasses import replace
from decimal import Decimal
import unittest

from crypto_stat_arb.execution import ResidualPolicy, StrategyDirectedRouter
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import ChildOrder, ParentPlan, PlanState, Side
from crypto_stat_arb.oms import OMS
from crypto_stat_arb.risk import RiskEngine, RiskLimits
from test_execution_realism import books
from test_oms import RejectingAdapter, instrument_master, opportunity


def limits(**overrides) -> RiskLimits:
    values = dict(
        max_order_notional=Decimal("5000"), max_gross_notional=Decimal("10000"),
        max_residual_base=Decimal("0.02"), max_book_age_ns=1_000_000_000,
    )
    values.update(overrides)
    return RiskLimits(**values)


def nth(n: int, qty: str = "0.01"):
    return replace(opportunity(qty), opportunity_id=f"op-{n}", source_event_ids=(f"a{n}", f"b{n}"))


class WorstCaseReservationTests(unittest.TestCase):
    def test_balanced_package_reserves_its_full_leg_quantity(self):
        engine = RiskEngine(limits(max_legging_exposure_base=Decimal("0.015")))
        first = engine.reserve(nth(1))
        self.assertEqual(first.residual_base, Decimal("0.01"))
        with self.assertRaisesRegex(ValueError, "max legging exposure exceeded"):
            engine.reserve(nth(2))
        engine.release(first)
        self.assertEqual(engine.reserve(nth(2)).residual_base, Decimal("0.01"))

    def test_carried_residual_counts_against_legging_exposure(self):
        engine = RiskEngine(limits(max_legging_exposure_base=Decimal("0.015")))
        engine.carried_residual_base = Decimal("-0.006")
        with self.assertRaisesRegex(ValueError, "max legging exposure exceeded"):
            engine.reserve(nth(1))

    def test_new_risk_is_blocked_while_carried_residual_is_at_the_limit(self):
        engine = RiskEngine(limits(max_residual_base=Decimal("0.002")))
        engine.carried_residual_base = Decimal("0.002")
        with self.assertRaisesRegex(ValueError, "carried residual at limit"):
            engine.reserve(nth(1, "0.001"))


class AggregateResidualBoundTests(unittest.TestCase):
    def oms(self, cap: str) -> OMS:
        return OMS(
            instrument_master(), RiskEngine(limits(max_residual_base=Decimal(cap))), Ledger(),
            router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": RejectingAdapter()}),
            residual_policy=ResidualPolicy(
                max_residual_base=Decimal(cap), max_residual_age_ns=0,
                hedge_venue_priority=("BINANCE",),
            ),
        )

    def test_residuals_within_bound_one_at_a_time_cannot_pile_up(self):
        oms, current = self.oms("0.02"), books()
        first = oms.execute(nth(1), current)
        self.assertEqual((first.state, first.residual_base), (PlanState.CLOSED, Decimal("0.01")))
        self.assertEqual(oms.carried_residual_base(), Decimal("0.01"))
        # Alone, 0.01 < 0.02 would be "within bound"; on top of the carried
        # 0.01 the total would reach the cap, so this plan must unwind.
        second = oms.execute(nth(2), current)
        self.assertEqual((second.state, second.residual_base), (PlanState.CLOSED, Decimal("0")))
        self.assertTrue(any(order.order_role == "UNWIND" for order in second.children))
        self.assertEqual(oms.carried_residual_base(), Decimal("0.01"))
        self.assertEqual(oms.risk.carried_residual_base, Decimal("0.01"))
        self.assertEqual(oms.residual_risk_snapshot()["carried_residual_base"], "0.01")
        self.assertEqual(oms.residual_risk_snapshot()["total_residual_base"], "0.01")

    def test_a_residual_that_offsets_the_carried_one_is_accepted(self):
        oms, current = self.oms("0.015"), books()
        oms.execute(nth(1), current)  # carries +0.01
        same_side = ParentPlan(parent_id="x", opportunity=nth(9), children=[], residual_base=Decimal("0.01"))
        offsetting = ParentPlan(parent_id="y", opportunity=nth(9), children=[], residual_base=Decimal("-0.01"))
        self.assertFalse(oms._residual_within_bound(same_side))
        self.assertTrue(oms._residual_within_bound(offsetting))


class MarkedPlanPnlTests(unittest.TestCase):
    def test_open_residual_is_marked_not_booked_as_cash(self):
        oms = AggregateResidualBoundTests().oms("0.02")
        current = books()
        plan = oms.execute(nth(1), current)
        self.assertEqual(plan.residual_base, Decimal("0.01"))
        # Only the BINANCE buy filled: cash -600.00. Before marking, this was
        # the plan's "PnL"; now the 0.01 BTC held is valued at the mid.
        mid = sum(
            (book.best_bid + book.best_ask) / 2 for book in current.values()
        ) / len(current)
        self.assertEqual(plan.residual_mark_price, mid)
        self.assertEqual(plan.residual_mark_value, Decimal("0.01") * mid)
        self.assertEqual(plan.net_pnl, plan.gross_pnl + plan.residual_mark_value - plan.fees)
        self.assertLess(abs(plan.net_pnl), Decimal("1"))
        self.assertLess(plan.gross_pnl, Decimal("-599"))

    def test_hedged_plan_pnl_is_unchanged(self):
        oms = OMS(instrument_master(), RiskEngine(limits()), Ledger())
        plan = oms.execute(nth(1), books())
        self.assertEqual(plan.residual_base, Decimal("0"))
        self.assertEqual(plan.residual_mark_value, Decimal("0"))
        self.assertEqual(plan.net_pnl, plan.gross_pnl - plan.fees)


class Phase2Step2UnwindOnThePlansOwnVenues(unittest.TestCase):
    """K3B phase 2 step 2 (owner 2 Dec): with three or more venues a residual is unwound only on the plan's own two venues (no new position elsewhere), the residual cap and the dust bound read
    the hedge venue's lot by name, and the profile builder lists every venue (non-maker venues first, then maker venues). With two venues every literal expression is kept (identity)."""

    THREE = ("BYBIT", "BINANCE", "OKX")

    def oms(self, priority, cap="0.02", by_venue=()):
        return OMS(
            instrument_master(), RiskEngine(limits(max_residual_base=Decimal(cap))), Ledger(),
            router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": RejectingAdapter()}),
            residual_policy=ResidualPolicy(max_residual_base=Decimal(cap), max_residual_age_ns=0, hedge_venue_priority=tuple(priority), max_residual_base_by_venue=tuple(by_venue)),
        )

    @staticmethod
    def plan(buy, sell, residual="0", hedge_venue=None):
        children = [] if hedge_venue is None else [ChildOrder(order_id="h", parent_id="p", opportunity_id="op", venue=hedge_venue, instrument_id="BTC-USDT-SPOT", side=Side.SELL,
                                                              quantity=Decimal("0.01"), limit_price=Decimal("1"), order_role="HEDGE")]
        return ParentPlan(parent_id="p", opportunity=replace(nth(7), buy_venue=buy, sell_venue=sell), children=children, residual_base=Decimal(residual))

    def test_a_three_venue_priority_unwinds_only_on_the_plans_own_venues(self):
        oms = self.oms(("BINANCE", "OKX", "BYBIT"))
        self.assertEqual(oms._unwind_venues(self.plan("BYBIT", "OKX")), ("OKX", "BYBIT"))             # never BINANCE: the plan never traded there
        self.assertEqual(oms._unwind_venues(self.plan("BINANCE", "BYBIT")), ("BINANCE", "BYBIT"))
        self.assertEqual(oms._unwind_venues(self.plan("OKX", "BINANCE")), ("BINANCE", "OKX"))          # the configured order is kept

    def test_two_venue_priorities_are_unchanged(self):
        for priority in (("BINANCE", "BYBIT"), ("BYBIT", "BINANCE"), ("BYBIT",), ("BINANCE",)):
            self.assertEqual(self.oms(priority)._unwind_venues(self.plan("BINANCE", "BYBIT")), priority)
        self.assertEqual(self.oms(())._unwind_venues(self.plan("BINANCE", "BYBIT")), ("BINANCE", "BYBIT"))

    def test_the_residual_cap_reads_the_plans_hedge_venue_by_name(self):
        by_venue = (("BINANCE", Decimal("0.01")), ("OKX", Decimal("0.1")), ("BYBIT", Decimal("0.1")))
        oms = self.oms(("BINANCE", "OKX", "BYBIT"), cap="0.01", by_venue=by_venue)
        self.assertTrue(oms._residual_within_bound(self.plan("BYBIT", "OKX", "0.05", hedge_venue="OKX")))       # 0.05 < one OKX lot (0.1): carried
        self.assertFalse(oms._residual_within_bound(self.plan("BYBIT", "BINANCE", "0.05", hedge_venue="BINANCE")))   # 0.05 >= one BINANCE lot (0.01): unwound
        self.assertEqual(oms._residual_cap(self.plan("BYBIT", "OKX", "0.05", hedge_venue="OKX")), Decimal("0.1"))
        # no hedge child yet: the smaller lot of the plan's own two venues (ASSUMED, the cautious side)
        self.assertEqual(oms._residual_cap(self.plan("BYBIT", "BINANCE", "0.05")), Decimal("0.01"))
        # no map (every two-venue profile): the single cap, as before
        two = self.oms(("BINANCE", "BYBIT"), cap="0.02")
        self.assertEqual(two._residual_cap(self.plan("BINANCE", "BYBIT", "0.01", hedge_venue="BINANCE")), Decimal("0.02"))
        self.assertNotIn("max_residual_base_by_venue", two.residual_risk_snapshot()["policy"])

    def test_the_breaker_dust_bound_with_three_venues_is_the_smallest_hedge_venue_lot(self):
        from types import SimpleNamespace
        from crypto_stat_arb.session import TradingSession
        lots = {"BYBIT": Decimal("0.1"), "BINANCE": Decimal("0.01"), "OKX": Decimal("0.1")}
        instruments = SimpleNamespace(get=lambda venue, instrument_id, ts: SimpleNamespace(quantity_step=lots[venue]))
        fake = lambda venues, makers: SimpleNamespace(cfg=SimpleNamespace(venues=venues, instrument_id="X"), maker_venues=makers, oms=SimpleNamespace(instruments=instruments))
        self.assertEqual(TradingSession._hedge_venue_lot(fake(("BYBIT", "OKX", "BINANCE"), ("BYBIT",)), 0), 0.01)        # the smallest of OKX and BINANCE, not the first listed
        self.assertEqual(TradingSession._hedge_venue_lot(fake(("BYBIT", "BINANCE"), ("BYBIT",)), 0), 0.01)               # two venues: the other venue, as before
        self.assertEqual(TradingSession._hedge_venue_lot(fake(("BINANCE", "BYBIT"), ()), 0), 0.01)                       # two venues, no maker venue: the first venue, as before

    def test_the_profile_builder_lists_every_venue_and_maps_each_lot(self):
        from unittest import mock
        from crypto_stat_arb import fees
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from new_backtest.profiles import load_profile
        prof = load_profile("perp_perp_maker_taker_v1_18")
        kw2 = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        raw2, _ = raw_config_from_profile(prof, **kw2)
        self.assertEqual(raw2["oms"]["residual"]["hedge_venue_priority"], ["BINANCE", "BYBIT"])          # [names[-1], names[0]], unchanged
        self.assertEqual(raw2["oms"]["residual"]["max_residual_base"], "0.01")
        self.assertNotIn("max_residual_base_by_venue", raw2["oms"]["residual"])
        okx_tier = dict(fees.FEE_TIERS["binance_perp_vip9"], venue="OKX")
        three = dict(prof, fee_presets={**prof["fee_presets"], "okx": "okx_test_tier"}, arb={**(prof.get("arb") or {}), "maker_venues": ["bybit"]})
        kw3 = dict(kw2, venues=("bybit", "binance", "okx"), ticks={**kw2["ticks"], "okx": 0.01}, quantity_steps={**kw2["quantity_steps"], "okx": 0.1})
        with mock.patch.dict(fees.FEE_TIERS, {"okx_test_tier": okx_tier}):
            raw3, notes3 = raw_config_from_profile(three, **kw3)
        residual = raw3["oms"]["residual"]
        self.assertEqual(residual["hedge_venue_priority"], ["BINANCE", "OKX", "BYBIT"])                    # every venue: the non-maker venues, then the maker venue
        self.assertEqual(residual["max_residual_base_by_venue"], {"BYBIT": "0.1", "BINANCE": "0.01", "OKX": "0.1"})
        self.assertEqual(residual["max_residual_base"], "0.01")                                             # the single cap: the smallest hedge-venue lot (ASSUMED)
        self.assertEqual(raw3["risk"]["max_residual_base"], "0.01")
        self.assertIn("ASSUMED", notes3["silent_carry_bound"])
        policy = config_from_raw(raw3)[0].residual_policy
        self.assertEqual(dict(policy.max_residual_base_by_venue), {"BYBIT": Decimal("0.1"), "BINANCE": Decimal("0.01"), "OKX": Decimal("0.1")})


if __name__ == "__main__":
    unittest.main()
