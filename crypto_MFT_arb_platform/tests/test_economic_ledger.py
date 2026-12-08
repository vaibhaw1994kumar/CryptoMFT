"""Economic event ledger, ECO01 fee/rebate accounting and equity reconciliation."""

from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.economics import (
    ConflictingEventError, EconomicEvent, EconomicEventType, EconomicLedger, EventSource,
    Posting, Valuation, opening_balance_events, reconcile,
)
from crypto_stat_arb.execution import (
    DeterministicVenueAdapter, ResidualPolicy, StrategyDirectedRouter, TimeInForce,
)
from crypto_stat_arb.fees import FeeRule, FeeSchedule, FeeSource
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import ChildOrder, ParentPlan, Side
from crypto_stat_arb.oms import OMS
from crypto_stat_arb.risk import InventoryModel, InventoryPolicy, RiskEngine, RiskLimits
from crypto_stat_arb.runner import run_backtest
from test_execution_realism import books, delta, submit
from test_oms import RejectingAdapter, instrument_master, opportunity


ROOT = Path(__file__).parents[1]
INSTRUMENT = "BTC-USDT-SPOT"


def limits() -> RiskLimits:
    return RiskLimits(
        max_order_notional=Decimal("5000"), max_gross_notional=Decimal("10000"),
        max_residual_base=Decimal("0.02"), max_book_age_ns=1_000_000_000,
    )


def fee_master(**rule) -> object:
    master = instrument_master()
    rules = [FeeRule(venue=venue, **rule) for venue in ("BINANCE", "BYBIT")]
    master.fee_schedule = FeeSchedule(rules)
    return master


def oms_with(master, *, opening=None, adapters=None, residual=None) -> OMS:
    ledger = Ledger()
    if opening:
        for event in opening_balance_events(opening):
            ledger.economics.apply(event)
    risk = RiskEngine(limits(), inventory=InventoryPolicy(
        model=InventoryModel.UNCONSTRAINED, instrument_id=INSTRUMENT,
    ))
    router = StrategyDirectedRouter(master, adapters=adapters or {})
    kwargs = {"residual_policy": residual} if residual else {}
    return OMS(master, risk, ledger, router=router, **kwargs)


def child(order_id="o1", post_only=True, side=Side.BUY) -> ChildOrder:
    return ChildOrder(
        order_id=order_id, parent_id="p1", opportunity_id="op", venue="BINANCE",
        instrument_id=INSTRUMENT, side=side, quantity=Decimal("0.02"),
        limit_price=Decimal("60000"), post_only=post_only,
    )


def fill(oms: OMS, order: ChildOrder, cumulative: str, price="60000", ts=10, *, labelled=True) -> None:
    """A venue fill report; ``labelled`` means the venue said maker or taker."""
    order.filled_quantity = Decimal(cumulative)
    order.average_price = Decimal(price)
    if labelled:
        oms._order_liquidity.setdefault(order.order_id, "MAKER" if order.post_only else "TAKER")
    oms._price_fills(order, ts)
    oms.ledger.apply_fill(order, ts)


def fee_events(ledger: Ledger, order_id: str):
    return [e for e in ledger.economics.events if e.event_type == EconomicEventType.FEE and e.order_id == order_id]


class EconomicLedgerTests(unittest.TestCase):
    def event(self, key, qty, ts=10, kind=EconomicEventType.DEPOSIT, asset="USDT"):
        return EconomicEvent(kind, key, ts, (Posting("BINANCE", "main", asset, Decimal(qty)),), venue="BINANCE",
                             source=EventSource.CONFIGURED)

    def test_duplicate_is_ignored_and_conflicting_reuse_raises(self):
        ledger = EconomicLedger()
        self.assertTrue(ledger.apply(self.event("d1", "100")))
        self.assertFalse(ledger.apply(self.event("d1", "100")))
        self.assertEqual((ledger.balance("BINANCE", "USDT"), ledger.duplicates_ignored), (Decimal("100"), 1))
        with self.assertRaises(ConflictingEventError):
            ledger.apply(self.event("d1", "999"))

    def test_late_events_are_flagged_and_as_of_balances_reconstruct_history(self):
        ledger = EconomicLedger()
        ledger.apply(self.event("a", "100", ts=10))
        ledger.apply(self.event("b", "50", ts=30))
        ledger.apply(self.event("c", "-20", ts=20, kind=EconomicEventType.WITHDRAWAL))  # arrives late
        self.assertEqual(ledger.late_events, 1)
        self.assertEqual(ledger.balance("BINANCE", "USDT", as_of_ns=15), Decimal("100"))
        self.assertEqual(ledger.balance("BINANCE", "USDT", as_of_ns=25), Decimal("80"))
        self.assertEqual(ledger.balance("BINANCE", "USDT"), Decimal("130"))

    def test_corrections_are_reversals_not_rewrites(self):
        ledger = EconomicLedger()
        original = self.event("a", "100")
        ledger.apply(original)
        reversal = ledger.reverse(original.event_id, 20, "operator correction")
        self.assertEqual(ledger.balance("BINANCE", "USDT"), Decimal("0"))
        self.assertEqual([e.event_type for e in ledger.events],
                         [EconomicEventType.DEPOSIT, EconomicEventType.REVERSAL])
        self.assertEqual(reversal.reverses, original.event_id)
        with self.assertRaises(ValueError):
            ledger.reverse(original.event_id, 30, "again")


class FeeAccountingTests(unittest.TestCase):
    """ECO01 acceptance cases 1-9."""

    def test_1_maker_fill_with_positive_fee(self):
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED))
        order = child(post_only=True)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee, order.liquidity, order.fee_rate_bps), (Decimal("0.12"), "MAKER", Decimal("2")))
        (event,) = fee_events(oms.ledger, "o1")
        self.assertEqual(event.postings[0].asset, "USDT")
        self.assertEqual(event.postings[0].quantity, Decimal("-0.12"))
        self.assertEqual(oms.ledger.cash_deltas["BINANCE"], Decimal("-600.12"))

    def test_2_taker_fill_pays_the_higher_rate(self):
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED))
        order = child(post_only=False)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee, order.liquidity), (Decimal("0.30"), "TAKER"))

    def test_3_maker_rebate_is_a_credit_across_partial_fills(self):
        oms = oms_with(fee_master(maker_bps=Decimal("-1"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED))
        order = child(post_only=True)
        fill(oms, order, "0.01", ts=10)
        fill(oms, order, "0.02", ts=20)   # second partial: rebate grows more negative
        self.assertEqual(order.fee, Decimal("-0.12"))
        events = fee_events(oms.ledger, "o1")
        self.assertEqual([e.postings[0].quantity for e in events], [Decimal("0.06"), Decimal("0.06")])
        self.assertEqual(oms.ledger.cash_deltas["BINANCE"], Decimal("-1200") + Decimal("0.12"))

    def test_4_fee_paid_in_base_reduces_base_not_cash(self):
        oms = oms_with(
            fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("10"), fee_asset="BASE",
                       source=FeeSource.VERIFIED),
            opening=[("BINANCE", "USDT", Decimal("10000")), ("BINANCE", "BTC", Decimal("0"))],
        )
        order = child(post_only=False)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee_asset, order.fee_quantity), ("BTC", Decimal("0.00001")))
        self.assertEqual(order.fee, Decimal("0.60"))       # reporting value
        economics = oms.ledger.economics
        self.assertEqual(economics.balance("BINANCE", "BTC"), Decimal("0.00999"))
        self.assertEqual(economics.balance("BINANCE", "USDT"), Decimal("9400"))
        self.assertEqual(oms.ledger.cash_deltas["BINANCE"], Decimal("-600"))   # no quote fee
        self.assertEqual(oms.risk.held_base("BINANCE"), Decimal("0.00999"))

    def test_5_fee_paid_in_quote_settlement_currency(self):
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("4"), source=FeeSource.VERIFIED))
        order = child(post_only=False, side=Side.SELL)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee_asset, order.fee_quantity), ("USDT", Decimal("0.24")))
        self.assertEqual(oms.ledger.cash_deltas["BINANCE"], Decimal("600") - Decimal("0.24"))

    def test_6_third_token_fee_needs_a_price_and_is_flagged_without_one(self):
        oms = oms_with(fee_master(maker_bps=Decimal("1"), taker_bps=Decimal("7.5"), fee_asset="BNB",
                                  source=FeeSource.VERIFIED))
        oms.asset_prices[("*", "BNB")] = Decimal("600")
        order = child(post_only=False)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee_asset, order.fee), ("BNB", Decimal("0.450")))
        self.assertEqual(order.fee_quantity, Decimal("0.00075"))
        self.assertEqual(oms.ledger.economics.balance("BINANCE", "BNB"), Decimal("-0.00075"))
        self.assertEqual(oms.ledger.cash_deltas["BINANCE"], Decimal("-600"))

        unpriced = oms_with(fee_master(maker_bps=Decimal("1"), taker_bps=Decimal("7.5"), fee_asset="BNB"))
        order = child(post_only=False)
        fill(unpriced, order, "0.01")
        self.assertIn("FEE_ASSET_UNPRICED", order.fee_source)
        (event,) = fee_events(unpriced.ledger, "o1")
        self.assertEqual((event.postings, dict(event.details)["fee_quantity_unknown"]), ((), "true"))
        report = reconcile(
            unpriced.ledger.economics,
            opening=Valuation("USDT", {("BINANCE", "BTC"): Decimal("60000")}),
            closing=Valuation("USDT", {("BINANCE", "BTC"): Decimal("60000")}),
        )
        self.assertEqual(report["status"], "INCOMPLETE")

    def test_7_partial_and_duplicate_fill_reports_are_booked_once(self):
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED))
        order = child(post_only=False)
        fill(oms, order, "0.005")
        fill(oms, order, "0.005")       # duplicate report: no new fill, no new fee
        fill(oms, order, "0.010")
        economics = oms.ledger.economics
        trades = [e for e in economics.events if e.event_type == EconomicEventType.TRADE_FILL]
        self.assertEqual(len(trades), 2)
        self.assertEqual(len(fee_events(oms.ledger, "o1")), 2)
        self.assertEqual(order.fee, Decimal("0.30"))
        self.assertEqual(economics.balance("BINANCE", "BTC"), Decimal("0.010"))

    def test_8_emergency_unwind_is_charged_fees(self):
        oms = oms_with(
            instrument_master(),
            adapters={"BYBIT": RejectingAdapter()},
            residual=ResidualPolicy(max_residual_base=Decimal("0.01"), max_residual_age_ns=0,
                                    hedge_venue_priority=("BINANCE",)),
        )
        plan = oms.execute(opportunity(), books())
        unwinds = [o for o in plan.children if o.order_role == "UNWIND" and o.filled_quantity]
        self.assertTrue(unwinds)
        for order in unwinds:
            self.assertGreater(order.fee, 0)
            self.assertTrue(fee_events(oms.ledger, order.order_id))

    def test_9_unknown_tier_books_no_rebate_and_is_flagged(self):
        oms = oms_with(fee_master(maker_bps=Decimal("-1"), taker_bps=Decimal("5"),
                                  source=FeeSource.ASSUMED, conservative_unverified=True))
        order = child(post_only=True)
        fill(oms, order, "0.01")
        self.assertEqual((order.fee, order.fee_source), (Decimal("0"), "CONSERVATIVE_ASSUMED"))
        taker = child("o2", post_only=False)
        fill(oms, taker, "0.01")
        self.assertEqual((taker.fee, taker.fee_source), (Decimal("0.30"), "ASSUMED"))
        (event,) = fee_events(oms.ledger, "o2")
        self.assertEqual(event.source, EventSource.ASSUMED)

    def test_fee_fallbacks_are_flagged_not_silent(self):
        # No dated schedule rule (instrument default) and no venue maker/taker label.
        oms = oms_with(instrument_master(), opening=[("BINANCE", "USDT", Decimal("10000"))])
        order = child(post_only=False)
        order.time_in_force = "GTC"                                       # 8 Dec: a GTC order may rest or take, so an unlabelled fill's liquidity is inferred (an IOC's is not: below)
        fill(oms, order, "0.01", labelled=False)
        self.assertEqual(order.fee, Decimal("0.24"))
        self.assertEqual(order.fee_source, "ASSUMED|NO_SCHEDULE_RULE|LIQUIDITY_INFERRED")
        prices = Valuation("USDT", {("BINANCE", "BTC"): Decimal("60000")})
        report = reconcile(oms.ledger.economics, opening=prices, closing=prices)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["venues"]["BINANCE"]["fee_fallbacks"],
                         {"NO_SCHEDULE_RULE": 1, "LIQUIDITY_INFERRED": 1})

    def test_an_unlabelled_ioc_fill_is_a_taker_fill_by_its_time_in_force_and_not_a_fee_fallback(self):
        """8 Dec (audit finding 1, unknown order state): an IOC cannot rest, so its fill is taker; marked LIQUIDITY_FROM_IOC, which the economics gate does not count as a fallback."""
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED), opening=[("BINANCE", "USDT", Decimal("10000"))])
        order = child(post_only=False)
        self.assertEqual(order.time_in_force, "IOC")
        fill(oms, order, "0.01", labelled=False)
        self.assertEqual(order.fee, Decimal("0.30"))                     # 600 x 5 bps: the taker rate
        self.assertTrue(order.fee_source.endswith("|LIQUIDITY_FROM_IOC"))
        self.assertNotIn("LIQUIDITY_INFERRED", order.fee_source)

    def test_mixed_liquidity_order_is_priced_per_fill(self):
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED))
        order = child(post_only=False)
        oms._order_liquidity["o1"] = "TAKER"
        fill(oms, order, "0.01")
        oms._order_liquidity["o1"] = "MAKER"           # resting remainder fills later
        fill(oms, order, "0.02")
        self.assertEqual((order.fee, order.liquidity), (Decimal("0.30") + Decimal("0.12"), "MIXED"))

    def test_adapter_labels_liquidity_of_each_fill(self):
        adapter = DeterministicVenueAdapter("BINANCE")
        current = books()
        book = current[("BINANCE", INSTRUMENT)]
        taker = adapter.handle(submit("t1", "60000.00", "0.5"), book)
        self.assertEqual({c.liquidity for c in taker if c.cumulative_filled_quantity}, {"TAKER"})
        resting = adapter.handle(submit("m1", "59995.00", "0.5", tif=TimeInForce.GTC), book)
        self.assertEqual([c.liquidity for c in resting], [""])           # acknowledged only
        book.apply(delta("BINANCE", 2, 5, [], [["60000.00", "0"], ["59995.00", "1"]]))
        (_, callback), = adapter.on_book_update(book)
        self.assertEqual((callback.order_id, callback.liquidity), ("m1", "MAKER"))


class ReconciliationTests(unittest.TestCase):
    def test_flat_account_reconciles_with_zero_pnl(self):
        ledger = EconomicLedger()
        for event in opening_balance_events([("BINANCE", "USDT", Decimal("1000")), ("BINANCE", "BTC", Decimal("1"))]):
            ledger.apply(event)
        prices = Valuation("USDT", {("BINANCE", "BTC"): Decimal("60000")})
        report = reconcile(ledger, opening=prices, closing=prices, product_types={"BINANCE": "SPOT"})
        row = report["venues"]["BINANCE"]
        self.assertEqual(report["status"], "RECONCILED")
        self.assertEqual((row["opening_equity"], row["closing_equity"], row["strategy_equity_pnl"]),
                         ("61000", "61000", "0"))
        self.assertEqual((row["not_modelled"], row["not_applicable"]), (["BORROW", "TRANSFER"], ["FUNDING"]))

    def test_deposits_and_withdrawals_are_flows_not_pnl_and_price_drift_is_revaluation(self):
        ledger = EconomicLedger()
        for event in opening_balance_events([("BINANCE", "USDT", Decimal("1000")), ("BINANCE", "BTC", Decimal("1"))]):
            ledger.apply(event)
        ledger.apply(EconomicEvent(EconomicEventType.DEPOSIT, "dep", 5,
                                   (Posting("BINANCE", "main", "USDT", Decimal("500")),), venue="BINANCE"))
        ledger.apply(EconomicEvent(EconomicEventType.WITHDRAWAL, "wd", 6,
                                   (Posting("BINANCE", "main", "USDT", Decimal("-200")),), venue="BINANCE"))
        report = reconcile(
            ledger, opening=Valuation("USDT", {("BINANCE", "BTC"): Decimal("60000")}),
            closing=Valuation("USDT", {("BINANCE", "BTC"): Decimal("61000")}),
        )
        row = report["venues"]["BINANCE"]
        self.assertEqual((row["deposits"], row["withdrawals"], row["inventory_revaluation"]), ("500", "-200", "1000"))
        self.assertEqual((row["strategy_equity_pnl"], row["identity_residual"]), ("0", "0"))

    def test_missing_mark_is_incomplete_not_assumed(self):
        ledger = EconomicLedger()
        for event in opening_balance_events([("BYBIT", "BTC", Decimal("1"))]):
            ledger.apply(event)
        report = reconcile(ledger, opening=Valuation("USDT"), closing=Valuation("USDT"))
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["venues"]["BYBIT"]["missing_prices"], ["BYBIT:BTC"])

    def test_one_leg_residual_marks_into_equity_and_matches_plan_pnl(self):
        oms = oms_with(
            fee_master(maker_bps=Decimal("4"), taker_bps=Decimal("4")), adapters={"BYBIT": RejectingAdapter()},
            opening=[(v, a, Decimal("10000") if a == "USDT" else Decimal("0"))
                     for v in ("BINANCE", "BYBIT") for a in ("USDT", "BTC")],
            residual=ResidualPolicy(max_residual_base=Decimal("0.02"), max_residual_age_ns=0,
                                    hedge_venue_priority=("BINANCE",)),
        )
        current = books()
        plan = oms.execute(opportunity(), current)
        self.assertEqual(plan.residual_base, Decimal("0.01"))
        marks = {(v, i): (b.best_bid + b.best_ask) / 2 for (v, i), b in current.items()}
        valuation = Valuation("USDT", {(v, "BTC"): m for (v, _), m in marks.items()})
        state = oms.recalculate_account_state(mark_prices=marks)
        report = reconcile(
            oms.ledger.economics, opening=valuation, closing=valuation,
            trade_pnl_by_venue={v: Decimal(r["realized_pnl"]) + Decimal(r["unrealized_pnl"])
                                for v, r in state["venues"].items()},
            legacy_fees_by_venue={v: Decimal(r["fees"]) for v, r in state["venues"].items()},
            plan_net_pnl=plan.net_pnl,
        )
        self.assertEqual(report["status"], "RECONCILED", report["checks"])
        self.assertLess(abs(Decimal(report["consolidated"]["strategy_equity_pnl"])), Decimal("1"))

    def test_p8_open_basis_term_is_a_named_part_of_the_plan_check(self):
        """P8 (coordinator batch, owner 3 Dec; operations.economics_open_basis OFF): open_basis = sum_v q_v x (mid_v - mean mid) at the end; with it given, the plan check compares
        difference + open_basis with the tolerance and reports the term, its mids and positions. Not given: the check exactly as before."""
        from crypto_stat_arb.economics import open_basis_term
        t = open_basis_term({"BYBIT": Decimal("2"), "BINANCE": Decimal("-2")}, {"BYBIT": Decimal("96.53"), "BINANCE": Decimal("96.50")})
        self.assertEqual(t, Decimal("2") * Decimal("0.015") + Decimal("-2") * Decimal("-0.015"))          # 0.06: the closing basis x the open size
        oms = oms_with(
            fee_master(maker_bps=Decimal("4"), taker_bps=Decimal("4")), adapters={"BYBIT": RejectingAdapter()},
            opening=[(v, a, Decimal("10000") if a == "USDT" else Decimal("0")) for v in ("BINANCE", "BYBIT") for a in ("USDT", "BTC")],
            residual=ResidualPolicy(max_residual_base=Decimal("0.02"), max_residual_age_ns=0, hedge_venue_priority=("BINANCE",)),
        )
        current = books()
        plan = oms.execute(opportunity(), current)
        marks = {(v, i): (b.best_bid + b.best_ask) / 2 for (v, i), b in current.items()}
        valuation = Valuation("USDT", {(v, "BTC"): m for (v, _), m in marks.items()})
        state = oms.recalculate_account_state(mark_prices=marks)
        kw = dict(trade_pnl_by_venue={v: Decimal(r["realized_pnl"]) + Decimal(r["unrealized_pnl"]) for v, r in state["venues"].items()},
                  legacy_fees_by_venue={v: Decimal(r["fees"]) for v, r in state["venues"].items()})
        off = reconcile(oms.ledger.economics, opening=valuation, closing=valuation, plan_net_pnl=plan.net_pnl + Decimal("2"), **kw)
        chk = lambda r: next(c for c in r["checks"] if c["check"] == "plan_net_pnl_matches_equity_pnl")
        self.assertFalse(chk(off)["passed"]); self.assertNotIn("open_basis", chk(off))
        on = reconcile(oms.ledger.economics, opening=valuation, closing=valuation, plan_net_pnl=plan.net_pnl + Decimal("2"), open_basis=Decimal("-2"), **kw)
        self.assertTrue(chk(on)["passed"]); self.assertEqual(chk(on)["open_basis"], "-2")

    def test_p8_tolerance_is_one_tick_per_open_unit_with_the_switch(self):
        """Close-out order item 2 (owner 3 Dec; P8 proposal 2, replaces "no change"): operations.economics_plan_tolerance (OFF): the plan-vs-equity tolerance is
        1e-6 + sum_v tick_v x |q_v| (the mid can move one tick between a plan's last update and the end). Off: the fixed 1 USDT, as before."""
        from crypto_stat_arb.economics import plan_tolerance_ticks
        self.assertEqual(plan_tolerance_ticks({"BYBIT": Decimal("2"), "BINANCE": Decimal("-2")}, {"BYBIT": Decimal("0.01"), "BINANCE": Decimal("0.01")}), Decimal("0.040001"))
        self.assertEqual(plan_tolerance_ticks({}, {}), Decimal("0.000001"))
        with self.assertRaises(ValueError):
            plan_tolerance_ticks({"OKX": Decimal("1")}, {})                                            # a position without a tick is never guessed

    def test_restart_rebuilds_identical_balances(self):
        oms = oms_with(fee_master(maker_bps=Decimal("2"), taker_bps=Decimal("5"), source=FeeSource.VERIFIED))
        order = child(post_only=False)
        fill(oms, order, "0.01")
        rebuilt = Ledger()
        plan = ParentPlan(parent_id="p1", opportunity=opportunity(), children=[order])
        rebuilt.rebuild_from_plans({"p1": plan}, 99)
        self.assertEqual(rebuilt.economics.balances(), oms.ledger.economics.balances())

    def test_backtest_writes_a_reconciled_economic_report(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_backtest(ROOT / "config/research.json", ROOT / "tests/fixtures/two_venue_books.jsonl",
                                  Path(directory))
            report = json.loads((Path(directory) / "economic_reconciliation.json").read_text())
            self.assertTrue((Path(directory) / "economic_events.jsonl").exists())
        self.assertEqual(result["economics"]["status"], "RECONCILED")
        self.assertEqual(report["consolidated"]["identity_residual"], "0.00000")
        self.assertTrue(all(check["passed"] for check in report["checks"]), report["checks"])
        self.assertEqual(report["consolidated"]["strategy_equity_pnl"], result["net_pnl"])


class LedgerAccountingIntegrationTests(unittest.TestCase):
    """P0 accounting integration: full Ledger (positions + cash_deltas + economics) chain.

    These tests exercise ledger.apply_fill() directly — without OMS — so that
    the three invariants the audit requires are verified at both the legacy and
    economics layers in one place.
    """

    def _order(self, order_id="o1", side=Side.BUY, qty="1", price="100000",
               fee="0", fee_source="VERIFIED", liquidity="MAKER") -> ChildOrder:
        return ChildOrder(
            order_id=order_id, parent_id="p1", opportunity_id="op",
            venue="BINANCE", instrument_id=INSTRUMENT,
            side=side, quantity=Decimal(qty), limit_price=Decimal(price),
            filled_quantity=Decimal(qty), average_price=Decimal(price),
            fee=Decimal(fee), fee_source=fee_source, liquidity=liquidity,
        )

    def test_p0_1_fill_idempotency_legacy_and_economics_unchanged_on_duplicate(self):
        """Ingest the same cumulative fill report twice; position, cash and economics must not change."""
        ledger = Ledger()
        order = self._order(qty="1", price="100000", fee="20")

        ledger.apply_fill(order, ts_ns=10)
        pos_snap = dict(ledger.positions)
        cash_snap = dict(ledger.cash_deltas)
        econ_snap = ledger.economics.balances()

        ledger.apply_fill(order, ts_ns=11)  # identical report

        self.assertEqual(ledger.positions, pos_snap, "position double-booked on duplicate fill report")
        self.assertEqual(ledger.cash_deltas, cash_snap, "cash double-booked on duplicate fill report")
        self.assertEqual(ledger.economics.balances(), econ_snap, "economics changed on duplicate fill report")
        fill_events = [e for e in ledger.economics.events if e.event_type == EconomicEventType.TRADE_FILL]
        self.assertEqual(len(fill_events), 1, "expected exactly one TRADE_FILL event after two identical reports")

    def test_p0_2_partial_fill_sequence_is_exactly_the_final_cumulative(self):
        """0.4 BTC then cumulative 1.0 BTC must give exactly 1.0 BTC, not 1.4 BTC."""
        ledger = Ledger()
        order = self._order(qty="0.4", price="100000", fee="8")
        ledger.apply_fill(order, ts_ns=10)

        # Cumulative report: filled_quantity now 1.0
        order.filled_quantity = Decimal("1.0")
        order.average_price = Decimal("100000")
        order.fee = Decimal("20")
        ledger.apply_fill(order, ts_ns=20)

        pos_key = ("BINANCE", INSTRUMENT)
        self.assertEqual(ledger.positions[pos_key], Decimal("1.0"),
                         "partial+cumulative fill must not double-count; expected exactly 1.0 BTC")
        # Cash: -100000 notional − 20 fee = −100020
        self.assertEqual(ledger.cash_deltas["BINANCE"], Decimal("-100020"))
        # Economics layer agrees
        self.assertEqual(ledger.economics.balance("BINANCE", "BTC"), Decimal("1.0"))
        self.assertEqual(ledger.economics.balance("BINANCE", "USDT"), Decimal("-100020"))
        fill_events = [e for e in ledger.economics.events if e.event_type == EconomicEventType.TRADE_FILL]
        self.assertEqual(len(fill_events), 2, "expected two TRADE_FILL events (one per fill delta)")

    def test_p0_3_fee_correction_with_no_new_fill_books_the_delta_exactly_once(self):
        """Updating a cumulative fee without changing fill quantity must book the delta exactly once."""
        ledger = Ledger()
        order = self._order(qty="1", price="100000", fee="20")
        ledger.apply_fill(order, ts_ns=10)

        pos_after_fill = dict(ledger.positions)
        cash_after_fill = ledger.cash_deltas["BINANCE"]

        # Fee correction: same filled_quantity, fee corrected from 20 → 25
        order.fee = Decimal("25")
        ledger.apply_fill(order, ts_ns=20)

        # Position must not change — no new fill
        self.assertEqual(ledger.positions, pos_after_fill, "position must not change on fee-only correction")
        # Cash reduced by the extra 5 fee
        self.assertEqual(ledger.cash_deltas["BINANCE"], cash_after_fill - Decimal("5"))
        # Exactly two FEE events: one from the original fill, one from the correction
        fee_events = [e for e in ledger.economics.events if e.event_type == EconomicEventType.FEE]
        self.assertEqual(len(fee_events), 2, "expected two FEE events: original + correction delta")
        # No additional TRADE_FILL
        fill_events = [e for e in ledger.economics.events if e.event_type == EconomicEventType.TRADE_FILL]
        self.assertEqual(len(fill_events), 1, "fee correction must not create a new TRADE_FILL")


if __name__ == "__main__":
    unittest.main()


class Step9AccountingReplayAndViews(unittest.TestCase):
    """Build instructions of 7 Dec, Step 9c and 9d: economics_gate(run_dir, replay=True). A hand-made run folder (values by hand, in USDT):
      opening A 1000; order o1 on A buys 2 at 100 (cash -200, fee 0.1); order o2 on B sells 2 at 101 (cash +202, fee 0.05); funding on A +0.3 (no order).
      Balances: A USDT 1000 - 200 - 0.1 + 0.3 = 800.2, A base 2; B USDT 202 - 0.05 = 201.95, B base -2.
      By venue (change since the opening): A USDT -199.8, B USDT 201.95. By order: o1 -200.1 on A, o2 201.95 on B; the funding 0.3 is a named row (no order).
      Equity P&L with both legs at one mid: -199.8 + 201.95 = 2.15, which is what the pair view must total."""

    def _folder(self, d, *, pair_total=2.15, usdt_o1="-200", manifest=True, events=True):
        T = EconomicEventType
        P = lambda v, a, q: Posting(v, "main", a, Decimal(q))
        made = [EconomicEvent(T.OPENING_BALANCE, "open|A", 0, (P("A", "USDT", "1000"),), venue="A"),
                EconomicEvent(T.TRADE_FILL, "fill|o1", 10, (P("A", "SOL-PERP", "2"), P("A", "USDT", "-200")), venue="A", order_id="o1", fill_id="f1"),
                EconomicEvent(T.FEE, "fee|o1", 10, (P("A", "USDT", "-0.1"),), venue="A", order_id="o1"),
                EconomicEvent(T.TRADE_FILL, "fill|o2", 11, (P("B", "SOL-PERP", "-2"), P("B", "USDT", "202")), venue="B", order_id="o2", fill_id="f2"),
                EconomicEvent(T.FEE, "fee|o2", 11, (P("B", "USDT", "-0.05"),), venue="B", order_id="o2"),
                EconomicEvent(T.FUNDING, "funding|A|1", 12, (P("A", "USDT", "0.3"),), venue="A")]
        led = EconomicLedger()
        for e in made:
            led.apply(e)
        run = Path(d)
        if events:
            led.write_jsonl(run / "economic_events.jsonl")
            if usdt_o1 != "-200":                                    # the file is changed after the run: the recorded balances no longer follow from the events
                rows = [json.loads(l) for l in (run / "economic_events.jsonl").read_text().splitlines()]
                rows[1]["postings"][1]["quantity"] = usdt_o1
                (run / "economic_events.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
        (run / "economic_reconciliation.json").write_text(json.dumps({"status": "RECONCILED", "checks": [], "ledger": led.summary(), "consolidated": {"strategy_equity_pnl": "2.15"}}))
        if manifest:
            (run / "session_manifest.json").write_text(json.dumps({"pair_ledger": {"pairs": 1, "lines": [{"row_type": "funding_and_other_cash_not_listed", "cash_usdt": 0.3}],
                                                                                   "reconciliation": {"total_usdt": pair_total, "equity_pnl_usdt": 2.15, "difference_to_bridge_usdt": pair_total - 2.15}}}))
        return run

    def test_without_the_argument_the_answer_is_as_before(self):
        from crypto_stat_arb.economics_gate import economics_gate
        with tempfile.TemporaryDirectory() as d:
            got = economics_gate(self._folder(d))
            self.assertEqual(got["decision"], "PASS")
            self.assertNotIn("accounting_replay", got)
            self.assertNotIn("accounting_views", got)

    def test_the_events_booked_again_give_the_recorded_balances_and_one_hash(self):
        import hashlib
        from crypto_stat_arb.economics_gate import economics_gate
        with tempfile.TemporaryDirectory() as d:
            got = economics_gate(self._folder(d), replay=True)
            balances = {"A:main:SOL-PERP": "2", "A:main:USDT": "800.2", "B:main:SOL-PERP": "-2", "B:main:USDT": "201.95"}
            self.assertEqual(got["accounting_replay"], {"events": 6, "balances": balances, "balances_equal": True, "differences": {},
                                                        "accounting_sha256": hashlib.sha256(json.dumps({"events": 6, "balances": balances}, sort_keys=True).encode()).hexdigest()})
            self.assertEqual(got["decision"], "PASS")
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as e:      # the same events give the same hash; one changed posting gives another and fails the gate
            same = economics_gate(self._folder(d), replay=True)["accounting_replay"]["accounting_sha256"]
            self.assertEqual(same, got["accounting_replay"]["accounting_sha256"])
            bad = economics_gate(self._folder(e, usdt_o1="-201"), replay=True)
            self.assertFalse(bad["accounting_replay"]["balances_equal"])
            self.assertEqual(bad["accounting_replay"]["differences"], {"A:main:USDT": {"replayed": "799.2", "recorded": "800.2"}})
            self.assertNotEqual(bad["accounting_replay"]["accounting_sha256"], same)
            self.assertEqual(bad["decision"], "FAIL")
            self.assertTrue(any(f.startswith("accounting replay") for f in bad["failures"]))

    def test_the_three_views_agree_and_what_has_no_order_is_a_named_row(self):
        from crypto_stat_arb.economics_gate import economics_gate
        with tempfile.TemporaryDirectory() as d:
            views = economics_gate(self._folder(d), replay=True)["accounting_views"]
            self.assertEqual(views["by_venue"], {"change": {"A:SOL-PERP": "2", "A:USDT": "-199.8", "B:SOL-PERP": "-2", "B:USDT": "201.95"}, "equity_pnl_usdt": "2.15"})
            self.assertEqual(views["by_order"], {"orders": 2, "total": {"A:SOL-PERP": "2", "A:USDT": "-200.1", "B:SOL-PERP": "-2", "B:USDT": "201.95"},
                                                 "rows_without_an_order": {"FUNDING": {"A:USDT": "0.3"}}})
            self.assertEqual(views["by_pair"], {"pairs": 1, "total_usdt": 2.15, "lines": [{"row_type": "funding_and_other_cash_not_listed", "cash_usdt": 0.3}], "own_difference_to_the_bridge_usdt": 0.0})
            self.assertEqual(views["differences"], {"order_and_named_rows_minus_venue": {}, "pair_minus_venue_usdt": 0.0, "pair_tolerance_usdt": 1e-06})
            self.assertEqual(views["status"], "RECONCILED")

    def test_a_pair_total_that_does_not_meet_the_venue_view_fails_and_a_run_without_a_pair_ledger_says_so(self):
        from crypto_stat_arb.economics_gate import economics_gate
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as e, tempfile.TemporaryDirectory() as f:
            off = economics_gate(self._folder(d, pair_total=2.65), replay=True)
            self.assertAlmostEqual(off["accounting_views"]["differences"]["pair_minus_venue_usdt"], 0.5, places=12)
            self.assertEqual(off["accounting_views"]["status"], "DIFFERENT")
            self.assertEqual(off["decision"], "FAIL")
            none = economics_gate(self._folder(e, manifest=False), replay=True)
            self.assertEqual(none["accounting_views"]["by_pair"], {"status": "NOT_AVAILABLE: this run wrote no pair ledger"})
            self.assertIsNone(none["accounting_views"]["differences"]["pair_minus_venue_usdt"])
            self.assertEqual((none["accounting_views"]["status"], none["decision"]), ("RECONCILED", "PASS"))
            gone = economics_gate(self._folder(f, events=False), replay=True)       # no event file: nothing to book again, and the gate says so
            self.assertEqual(gone["accounting_replay"], {"status": "NO_EVENTS_FILE"})
            self.assertEqual(gone["decision"], "FAIL")
