from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from crypto_stat_arb.execution import (
    CanonicalOrderUpdate,
    ExecutionEventType,
    OrderUpdateSource,
    StrategyDirectedRouter,
)
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import Instrument, MarketEvent, Opportunity, OrderState, PlanState
from crypto_stat_arb.instruments import InstrumentMaster
from crypto_stat_arb.oms import OMS
from crypto_stat_arb.orderbook import OrderBook
from crypto_stat_arb.plan_store import ParentPlanStore, VenueOrderSnapshot
from crypto_stat_arb.risk import (
    ReconciliationDecision, RiskEngine, RiskLimits, VenueRiskSnapshot,
)


def instrument_master() -> InstrumentMaster:
    return InstrumentMaster([
        Instrument(
            instrument_id="BTC-USDT-SPOT",
            venue=venue,
            symbol="BTCUSDT",
            base="BTC",
            quote="USDT",
            tick_size=Decimal("0.10"),
            quantity_step=Decimal("0.001"),
            min_quantity=Decimal("0.001"),
            min_notional=Decimal("5"),
            taker_fee_bps=Decimal("4"),
        )
        for venue in ("BINANCE", "BYBIT")
    ])


def risk() -> RiskEngine:
    return RiskEngine(RiskLimits(
        max_order_notional=Decimal("5000"),
        max_gross_notional=Decimal("10000"),
        max_residual_base=Decimal("0.02"),
        max_book_age_ns=1_000_000_000,
    ))


def books(quantity: str = "1") -> dict[tuple[str, str], OrderBook]:
    result = {}
    for venue, bid, ask in (
        ("BINANCE", "59999.90", "60000.00"),
        ("BYBIT", "60060.00", "60060.10"),
    ):
        book = OrderBook(venue, "BTC-USDT-SPOT")
        book.apply(MarketEvent.from_dict({
            "event_type": "BOOK_SNAPSHOT",
            "venue": venue,
            "instrument_id": "BTC-USDT-SPOT",
            "exchange_ts_ns": 1,
            "receive_ts_ns": 1,
            "sequence": 1,
            "bids": [[bid, quantity]],
            "asks": [[ask, quantity]],
        }))
        result[(venue, "BTC-USDT-SPOT")] = book
    return result


def opportunity() -> Opportunity:
    return Opportunity(
        opportunity_id="opportunity-persistent-1",
        strategy_id="strategy-1",
        instrument_id="BTC-USDT-SPOT",
        observed_ts_ns=2,
        buy_venue="BINANCE",
        sell_venue="BYBIT",
        buy_price=Decimal("60000.00"),
        sell_price=Decimal("60060.00"),
        quantity=Decimal("0.010"),
        gross_edge_bps=Decimal("10"),
        estimated_net_edge_bps=Decimal("2"),
        source_event_ids=("binance-event", "bybit-event"),
    )


class FailingAdapter:
    def handle(self, request, book):
        raise ConnectionError("simulated connector loss after durable dispatch intent")


class ParentPlanPersistenceTests(unittest.TestCase):
    def test_normal_plan_persists_complete_parent_child_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ParentPlanStore(Path(directory) / "paper_oms.sqlite")
            oms = OMS(instrument_master(), risk(), Ledger(), plan_store=store)
            plan = oms.execute(opportunity(), books())
            restored = store.get(plan.parent_id)
            events = store.events(plan.parent_id)
            self.assertEqual(restored.state, PlanState.CLOSED)
            self.assertEqual(len(restored.children), 2)
            self.assertIn("DISPATCH_INTENT", [event["event_type"] for event in events])
            self.assertIn("ORDER_LIFECYCLE", [event["event_type"] for event in events])
            self.assertIn(
                "RMS_INTERNAL_RECONCILIATION",
                [event["event_type"] for event in events],
            )
            self.assertEqual(store.stats_snapshot()["nonterminal_plans"], 0)
            store.close()

            restarted_store = ParentPlanStore(Path(directory) / "paper_oms.sqlite")
            restarted = OMS(
                instrument_master(), risk(), Ledger(), plan_store=restarted_store
            )
            self.assertEqual(restarted.recovered_plans, 0)
            rebuilt = restarted.recalculate_account_state(
                mark_prices={
                    ("BINANCE", "BTC-USDT-SPOT"): Decimal("60000"),
                    ("BYBIT", "BTC-USDT-SPOT"): Decimal("60060"),
                },
                initial_capital_by_venue={
                    "BINANCE": Decimal("1000"), "BYBIT": Decimal("1000")
                },
            )
            self.assertEqual(
                rebuilt["positions"]["BINANCE:BTC-USDT-SPOT"]["quantity"],
                "0.010",
            )
            self.assertEqual(
                rebuilt["positions"]["BYBIT:BTC-USDT-SPOT"]["quantity"],
                "-0.010",
            )
            restarted_store.close()

    def test_partial_fill_state_and_residual_are_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ParentPlanStore(Path(directory) / "paper_oms.sqlite")
            oms = OMS(instrument_master(), risk(), Ledger(), plan_store=store)
            plan = oms.execute(opportunity(), books(quantity="0.005"))
            restored = store.get(plan.parent_id)
            states = [item["state"] for item in restored.transitions]
            self.assertIn(PlanState.PARTIAL.value, states)
            self.assertIn(PlanState.HEDGE_UNWIND.value, states)
            self.assertEqual(
                [child.filled_quantity for child in restored.children],
                [Decimal("0.005"), Decimal("0.005")],
            )
            store.close()

    def test_restart_restores_dispatch_intent_and_reconciles_venue_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_oms.sqlite"
            first_store = ParentPlanStore(path)
            first_router = StrategyDirectedRouter(
                instrument_master(), adapters={"BINANCE": FailingAdapter()}
            )
            first_oms = OMS(
                instrument_master(), risk(), Ledger(),
                router=first_router, plan_store=first_store,
            )
            with self.assertRaises(ConnectionError):
                first_oms.execute(opportunity(), books())
            parent_id = next(iter(first_oms.plans))
            self.assertEqual(first_store.get(parent_id).state, PlanState.DISPATCHED)
            first_store.close()

            restarted_store = ParentPlanStore(path)
            restarted_router = StrategyDirectedRouter(instrument_master())
            restarted_oms = OMS(
                instrument_master(), risk(), Ledger(),
                router=restarted_router, plan_store=restarted_store,
            )
            self.assertEqual(restarted_oms.recovered_plans, 1)
            recovered = restarted_oms.execute(opportunity(), books())
            self.assertEqual(recovered.parent_id, parent_id)
            self.assertEqual(restarted_router.stats_snapshot()["unique_requests"], 0)

            venue_state = {
                child.order_id: VenueOrderSnapshot(
                    order_id=child.order_id,
                    venue=child.venue,
                    instrument_id=child.instrument_id,
                    state=OrderState.FILLED,
                    filled_quantity=Decimal("0.010"),
                    average_price=(
                        Decimal("60000.00")
                        if child.venue == "BINANCE"
                        else Decimal("60060.00")
                    ),
                    fee=Decimal("0.240"),
                    venue_order_id=f"venue-{child.order_id}",
                    observed_ts_ns=10,
                )
                for child in recovered.children
            }
            reconciled = restarted_oms.reconcile_plan(parent_id, venue_state, 10)
            self.assertEqual(reconciled.state, PlanState.CLOSED)
            self.assertEqual(reconciled.residual_base, Decimal("0"))
            self.assertEqual(restarted_store.stats_snapshot()["nonterminal_plans"], 0)
            restarted_store.close()

    def test_private_stream_timeout_and_rest_query_converge_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_oms.sqlite"
            store = ParentPlanStore(path)
            ledger = Ledger()
            oms = OMS(
                instrument_master(), risk(), ledger,
                router=StrategyDirectedRouter(
                    instrument_master(), adapters={"BINANCE": FailingAdapter()}
                ),
                plan_store=store,
            )
            with self.assertRaises(ConnectionError):
                oms.execute(opportunity(), books())
            plan = next(iter(oms.plans.values()))
            buy, sell = plan.children
            oms.ingest_private_stream_update(CanonicalOrderUpdate(
                update_id="private-ack-buy", source=OrderUpdateSource.PRIVATE_STREAM,
                parent_order_id=plan.parent_id, order_id=buy.order_id,
                venue=buy.venue, instrument_id=buy.instrument_id,
                state=ExecutionEventType.ACKNOWLEDGED,
                event_ts_ns=10, observed_ts_ns=11, sequence=1,
            ))
            oms.ingest_private_stream_update(CanonicalOrderUpdate(
                update_id="private-partial-buy", source=OrderUpdateSource.PRIVATE_STREAM,
                parent_order_id=plan.parent_id, order_id=buy.order_id,
                venue=buy.venue, instrument_id=buy.instrument_id,
                state=ExecutionEventType.PARTIAL,
                event_ts_ns=12, observed_ts_ns=13, sequence=2,
                cumulative_filled_quantity=Decimal("0.005"),
                average_price=Decimal("60000.00"),
            ))
            oms.mark_order_timed_out(plan.parent_id, sell.order_id, 14)
            self.assertEqual(plan.state, PlanState.HEDGE_UNWIND)
            store.close()

            restarted_store = ParentPlanStore(path)
            restarted = OMS(
                instrument_master(), risk(), Ledger(), plan_store=restarted_store
            )
            recovered = restarted.plans[plan.parent_id]
            self.assertEqual(recovered.state, PlanState.HEDGE_UNWIND)
            self.assertEqual(len(recovered.children[0].state_updates), 2)
            rebuilt = restarted.recalculate_account_state(
                mark_prices={
                    ("BINANCE", "BTC-USDT-SPOT"): Decimal("60000")
                },
                initial_capital_by_venue={"BINANCE": Decimal("1000")},
            )
            self.assertEqual(
                rebuilt["positions"]["BINANCE:BTC-USDT-SPOT"]["quantity"],
                "0.005",
            )
            self.assertEqual(
                rebuilt["positions"]["BINANCE:BTC-USDT-SPOT"]["average_price"],
                "60000.00",
            )
            self.assertEqual(restarted.risk.stats_snapshot()["active_reservations"], 1)
            self.assertTrue(any(
                row["event_type"] == "RECOVERY_ACCOUNT_STATE_REBUILT"
                for row in restarted.ledger.events
            ))
            reconnect_orders = {
                child.order_id: VenueOrderSnapshot(
                    order_id=child.order_id, venue=child.venue,
                    instrument_id=child.instrument_id, state=child.state,
                    filled_quantity=child.filled_quantity,
                    average_price=child.average_price, fee=child.fee,
                    venue_order_id=f"venue-{child.order_id}", observed_ts_ns=18,
                )
                for child in recovered.children
            }
            reconnect_state = restarted.recalculate_account_state(
                mark_prices={
                    ("BINANCE", "BTC-USDT-SPOT"): Decimal("60000"),
                    ("BYBIT", "BTC-USDT-SPOT"): Decimal("60060"),
                },
                initial_capital_by_venue={
                    "BINANCE": Decimal("1000"), "BYBIT": Decimal("1000")
                },
            )
            reconnect_risk = tuple(
                VenueRiskSnapshot(
                    venue=venue, instrument_id="BTC-USDT-SPOT",
                    position_base=Decimal(reconnect_state["positions"].get(
                        f"{venue}:BTC-USDT-SPOT", {"quantity": "0"}
                    )["quantity"]),
                    balance_delta=restarted.ledger.cash_deltas.get(
                        venue, Decimal("0")
                    ),
                    mark_price=Decimal("60000" if venue == "BINANCE" else "60060"),
                    initial_capital=Decimal("1000"),
                    available_cash=Decimal(
                        reconnect_state["venues"][venue]["available_cash"]
                    ),
                    available_capital=Decimal(
                        reconnect_state["venues"][venue]["available_capital"]
                    ),
                    reserved_cash=Decimal(
                        reconnect_state["venues"][venue]["reserved_cash"]
                    ),
                    reserved_margin=Decimal(
                        reconnect_state["venues"][venue]["reserved_margin"]
                    ),
                    reserved_position=Decimal(
                        reconnect_state["venues"][venue]["reserved_position"]
                    ),
                    reserved_messages=int(
                        reconnect_state["venues"][venue]["reserved_messages"]
                    ),
                    observed_ts_ns=18,
                )
                for venue in ("BINANCE", "BYBIT")
            )
            reconnect_report = restarted.reconcile_risk_state(
                now_ns=19, venue_orders=reconnect_orders,
                venue_risk=reconnect_risk,
            )
            self.assertEqual(
                reconnect_report.decision, ReconciliationDecision.APPROVED
            )
            snapshots = {
                child.order_id: VenueOrderSnapshot(
                    order_id=child.order_id, venue=child.venue,
                    instrument_id=child.instrument_id, state=OrderState.FILLED,
                    filled_quantity=Decimal("0.010"),
                    average_price=(Decimal("60000.00") if child.side.value == "BUY"
                                   else Decimal("60060.00")),
                    fee=Decimal("0.240"), venue_order_id=f"venue-{child.order_id}",
                    observed_ts_ns=20,
                )
                for child in recovered.children
            }
            closed = restarted.reconcile_plan(plan.parent_id, snapshots, 21)
            self.assertEqual(closed.state, PlanState.CLOSED)
            self.assertEqual(closed.terminal_outcome, PlanState.FILLED.value)
            self.assertEqual(closed.residual_base, Decimal("0"))
            event_types = [x["event_type"] for x in restarted_store.events(plan.parent_id)]
            self.assertIn("ORDER_STATE_UPDATE_APPLIED", event_types)
            self.assertIn("VENUE_RECONCILED", event_types)
            restarted_store.close()

    def test_terminal_claim_conflict_has_one_deterministic_winner(self):
        store = None
        ledger = Ledger()
        oms = OMS(
            instrument_master(), risk(), ledger,
            router=StrategyDirectedRouter(
                instrument_master(), adapters={"BINANCE": FailingAdapter()}
            ),
        )
        with self.assertRaises(ConnectionError):
            oms.execute(opportunity(), books())
        plan = next(iter(oms.plans.values()))
        order = plan.children[0]
        updates = (
            CanonicalOrderUpdate(
                update_id="timer-terminal", source=OrderUpdateSource.TIMER,
                parent_order_id=plan.parent_id, order_id=order.order_id,
                venue=order.venue, instrument_id=order.instrument_id,
                state=ExecutionEventType.TIMED_OUT,
                event_ts_ns=30, observed_ts_ns=31,
            ),
            CanonicalOrderUpdate(
                update_id="rest-terminal", source=OrderUpdateSource.REST_QUERY,
                parent_order_id=plan.parent_id, order_id=order.order_id,
                venue=order.venue, instrument_id=order.instrument_id,
                state=ExecutionEventType.FILLED,
                event_ts_ns=29, observed_ts_ns=32,
                cumulative_filled_quantity=order.quantity,
                average_price=order.limit_price,
            ),
        )
        for update in updates:
            oms.ingest_order_update(update)
        self.assertEqual(order.state, OrderState.FILLED)
        self.assertTrue(any(
            row["event_type"] == "ORDER_TERMINAL_CONFLICT_RESOLVED"
            and row["winner"] == OrderState.FILLED.value
            for row in ledger.events
        ))
        before = len(order.state_updates)
        oms.ingest_order_update(updates[-1])
        self.assertEqual(len(order.state_updates), before)
        self.assertTrue(any(
            row["event_type"] == "ORDER_UPDATE_DUPLICATE_SUPPRESSED"
            for row in ledger.events
        ))


if __name__ == "__main__":
    unittest.main()


class P10SessionStops(unittest.TestCase):
    """P10 fix 3 (owner 3 Dec): session-level stops (kill switch, breaker) in their own table; the latest row per name wins; an older store without the table reads as no stops."""

    def test_save_and_load_latest_per_name(self):
        import tempfile
        from pathlib import Path
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as tmp:
            s = ParentPlanStore(Path(tmp) / "p.sqlite")
            self.assertEqual(s.load_stops(), {})
            s.save_stop("kill_switch", True, 5, {"reason": "r", "source": "TEST"})
            s.save_stop("breaker", True, 6, {"cause": "c"})
            s.save_stop("breaker", False, 7, {})
            s.close()
            s = ParentPlanStore(Path(tmp) / "p.sqlite")
            stops = s.load_stops()
            self.assertEqual((stops["kill_switch"]["active"], stops["kill_switch"]["payload"]["reason"], stops["breaker"]["active"], stops["breaker"]["ts_ns"]), (True, "r", False, 7))
            s.close()


class RowsTogether16Dec(unittest.TestCase):
    """16 Dec (owner: "Yes, saves first"), oms.fill_one_save: rows held back and written in one step."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.folder = Path(d.name)
        from dataclasses import replace
        oms = OMS(instrument_master(), risk(), Ledger())
        self.plans = [oms.execute(replace(opportunity(), opportunity_id=f"op-{i}"), books()) for i in range(2)]

    def open(self, name):
        s = ParentPlanStore(self.folder / name)
        self.addCleanup(s.close)
        return s

    def written(self, store):
        import sqlite3
        db = sqlite3.connect(store.path)
        out = (db.execute("SELECT * FROM plan_events ORDER BY event_ordinal").fetchall(), db.execute("SELECT * FROM parent_plans ORDER BY parent_id").fetchall())
        db.close()
        return out

    def rows(self, store):
        a, b = self.plans
        return [store.save(a, 10, "ONE", x=Decimal("1.5")), store.save(b, 11, "TWO"), store.save(a, 12, "THREE", y=[1, 2]), store.save(a, 13, "FOUR")]

    def test_the_same_rows_versions_and_plans_as_one_at_a_time(self):
        alone, held = self.open("alone.sqlite"), self.open("held.sqlite")
        self.assertEqual(self.rows(alone), [1, 1, 2, 3])
        with held.together():
            self.assertEqual(self.rows(held), [0, 0, 0, 0])
            self.assertEqual(self.written(held), ([], []))
        self.assertEqual(self.written(held), self.written(alone))
        self.assertEqual([r[2] for r in self.written(held)[0]], [1, 1, 2, 3])
        self.assertEqual((alone.save(self.plans[0], 14, "FIVE"), held.save(self.plans[0], 14, "FIVE")), (4, 4))
        self.assertEqual(self.written(held), self.written(alone))

    def test_a_flush_inside_the_block_and_a_block_inside_a_block(self):
        s = self.open("p.sqlite")
        with s.together():
            s.save(self.plans[0], 10, "ONE")
            with s.together():
                s.save(self.plans[0], 11, "TWO")
            self.assertEqual((s.holding, self.written(s)[0]), (True, []))                  # only the outermost block writes
            s.flush()
            self.assertEqual(len(self.written(s)[0]), 2)
            s.save(self.plans[0], 12, "THREE")
            self.assertEqual(len(self.written(s)[0]), 2)
        self.assertEqual([r[3] for r in self.written(s)[0]], ["ONE", "TWO", "THREE"])
        self.assertFalse(s.holding)

    def test_what_a_row_says_is_fixed_when_it_is_made(self):
        s = self.open("p.sqlite")
        live = {"n": 1}
        with s.together():
            s.save(self.plans[0], 10, "ONE", live=live)
            live["n"] = 2
        self.assertEqual(s.events(self.plans[0].parent_id)[0]["payload"]["live"], {"n": 1})

    def test_a_step_that_fails_half_way_changes_nothing_and_the_rows_go_before_the_next_one(self):
        import sqlite3
        s = self.open("p.sqlite")
        s.save(self.plans[0], 9, "ZERO")
        before = self.written(s)
        s.connection.execute("CREATE TEMP TRIGGER stop_it BEFORE INSERT ON plan_events WHEN NEW.event_type = 'THREE' BEGIN SELECT RAISE(ABORT, 'the disk said no'); END")
        with self.assertRaisesRegex(sqlite3.Error, "the disk said no"):
            with s.together():
                self.rows(s)
        self.assertEqual((self.written(s), len(s._held), s.holding), (before, 4, False))
        with self.assertRaisesRegex(sqlite3.Error, "the disk said no"):
            s.save(self.plans[1], 14, "FIVE")                                               # still broken: it says so again, nothing is lost
        s.connection.execute("DROP TRIGGER stop_it")
        s.save(self.plans[1], 15, "SIX")
        self.assertEqual([(r[2], r[3]) for r in self.written(s)[0]], [(1, "ZERO"), (2, "ONE"), (1, "TWO"), (3, "THREE"), (4, "FOUR"), (2, "FIVE"), (3, "SIX")])
        self.assertEqual(s._held, [])

    def test_another_error_inside_the_block_still_writes_and_a_close_writes(self):
        s = self.open("p.sqlite")
        with self.assertRaisesRegex(RuntimeError, "mine"):
            with s.together():
                s.save(self.plans[0], 10, "ONE")
                raise RuntimeError("mine")
        self.assertEqual(len(self.written(s)[0]), 1)
        with s.together():
            s.save(self.plans[0], 11, "TWO")
            s.close()
        self.assertEqual([r[3] for r in self.written(s)[0]], ["ONE", "TWO"])
