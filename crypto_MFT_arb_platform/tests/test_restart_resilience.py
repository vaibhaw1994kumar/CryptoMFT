import sys
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from ems_evidence import write_case
from crypto_stat_arb.execution import (
    CanonicalOrderUpdate, DispatchPolicy, ExecutionCallback, ExecutionEventType,
    OrderAction, OrderUpdateSource, ResidualPolicy, StrategyDirectedRouter,
)
from crypto_stat_arb.hedge_lifecycle import HedgePolicy
from crypto_stat_arb.instruments import InstrumentMaster
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import Instrument, MarketEvent, Opportunity, OrderState, PlanState
from crypto_stat_arb.monitoring import MonitoringThresholds, PipelineMonitor
from crypto_stat_arb.oms import OMS
from crypto_stat_arb.orderbook import OrderBook
from crypto_stat_arb.plan_store import ParentPlanStore, VenueOrderSnapshot
from crypto_stat_arb.resilience import (
    OwnershipError, RestartCoordinator, ResumeGateError, SessionState,
)
from crypto_stat_arb.risk import (
    ReconciliationDecision, ReconciliationReport, RiskEngine, RiskLimits,
)


class Clock:
    def __init__(self, now: int = 100) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


def master() -> InstrumentMaster:
    return InstrumentMaster([
        Instrument(
            instrument_id="BTC-USDT-SPOT", venue=venue, symbol="BTCUSDT",
            base="BTC", quote="USDT", tick_size=Decimal("0.10"),
            quantity_step=Decimal("0.001"), min_quantity=Decimal("0.001"),
            min_notional=Decimal("5"), taker_fee_bps=Decimal("4"),
        )
        for venue in ("BINANCE", "BYBIT")
    ])


def risk() -> RiskEngine:
    return RiskEngine(RiskLimits(
        max_order_notional=Decimal("5000"),
        max_gross_notional=Decimal("10000"),
        max_residual_base=Decimal("0.02"), max_book_age_ns=1_000_000_000,
    ))


def books() -> dict[tuple[str, str], OrderBook]:
    result = {}
    for venue, bid, ask in (
        ("BINANCE", "59999.90", "60000.00"),
        ("BYBIT", "60060.00", "60060.10"),
    ):
        book = OrderBook(venue, "BTC-USDT-SPOT")
        book.apply(MarketEvent.from_dict({
            "event_type": "BOOK_SNAPSHOT", "venue": venue,
            "instrument_id": "BTC-USDT-SPOT", "exchange_ts_ns": 1,
            "receive_ts_ns": 1, "sequence": 1,
            "bids": [[bid, "1"]], "asks": [[ask, "1"]],
        }))
        result[(venue, "BTC-USDT-SPOT")] = book
    return result


def opportunity(identifier: str = "restart-opportunity") -> Opportunity:
    return Opportunity(
        opportunity_id=identifier, strategy_id="strategy-1",
        instrument_id="BTC-USDT-SPOT", observed_ts_ns=2,
        buy_venue="BINANCE", sell_venue="BYBIT",
        buy_price=Decimal("60000.00"), sell_price=Decimal("60060.00"),
        quantity=Decimal("0.010"), gross_edge_bps=Decimal("10"),
        estimated_net_edge_bps=Decimal("2"),
        source_event_ids=("binance-event", "bybit-event"),
    )


def approved_report(identifier: str = "reconciliation-initial") -> ReconciliationReport:
    return ReconciliationReport(
        reconciliation_id=identifier, ts_ns=100,
        decision=ReconciliationDecision.APPROVED, issues=(), local_orders=0,
        venue_orders=0, fills=0, venue_snapshots=0,
        suspended_venues=(), resolved_venues=(),
    )


class FailingAdapter:
    def handle(self, request, book):
        raise ConnectionError("simulated process loss after durable dispatch intent")


class RestartResilienceTests(unittest.TestCase):
    def test_heartbeat_takeover_fences_old_owner_and_requires_reconciliation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resilience.sqlite"
            clock = Clock()
            first = RestartCoordinator(
                path, "paper-btc", required_venues=("BINANCE", "BYBIT"),
                lease_duration_ns=10, reconnect_base_ns=2, clock_ns=clock,
            )
            lease1 = first.acquire("process-a")
            clock.now = 105
            lease1 = first.heartbeat("process-a", lease1.fencing_token)
            self.assertEqual(lease1.lease_expires_ts_ns, 115)
            with self.assertRaises(ResumeGateError):
                first.assert_new_risk_allowed("process-a", lease1.fencing_token)
            due = first.record_disconnect(
                "process-a", lease1.fencing_token, "BINANCE", "socket reset"
            )
            self.assertEqual(due, 107)
            clock.now = 107
            self.assertTrue(first.reconnect_due("BINANCE"))

            second = RestartCoordinator(
                path, "paper-btc", required_venues=("BINANCE", "BYBIT"),
                lease_duration_ns=10, reconnect_base_ns=2, clock_ns=clock,
            )
            with self.assertRaises(OwnershipError):
                second.acquire("process-b")
            clock.now = 116
            lease2 = second.acquire("process-b")
            self.assertGreater(lease2.fencing_token, lease1.fencing_token)
            with self.assertRaises(OwnershipError):
                first.heartbeat("process-a", lease1.fencing_token)
            attempts = {"BINANCE": 0, "BYBIT": 0}

            def reconnect(venue):
                attempts[venue] += 1
                if venue == "BINANCE" and attempts[venue] == 1:
                    raise ConnectionError("temporary reconnect failure")

            outcomes = second.run_due_reconnects(
                "process-b", lease2.fencing_token, reconnect
            )
            self.assertEqual(outcomes, {"BINANCE": False, "BYBIT": True})
            clock.now = 118
            self.assertEqual(second.run_due_reconnects(
                "process-b", lease2.fencing_token, reconnect
            ), {"BINANCE": True})
            self.assertEqual(
                second.snapshot()["session"]["state"], SessionState.RECONCILING.value
            )
            second.resume_after_reconciliation(
                "process-b", lease2.fencing_token, approved_report()
            )
            second.assert_new_risk_allowed("process-b", lease2.fencing_token)
            snapshot = second.snapshot()
            self.assertEqual(snapshot["session"]["state"], "READY")
            monitored = PipelineMonitor(MonitoringThresholds()).build(
                mode="LIVE", generated_ts_ns=clock.now,
                correlation_id="paper-btc", job={"state": "RUNNING"},
                data={"event_count": 1}, partitions={"completeness": 1},
                books={}, versions={}, performance={}, live={},
                restart_resilience=snapshot,
            )
            resilience_metrics = {
                row["name"]: row["value"] for row in monitored["metrics"]
                if row["scope"] == "RESTART_RESILIENCE"
            }
            self.assertEqual(resilience_metrics, {
                "active_order_owner": 1,
                "restart_resume_ready": 1,
                "restart_disconnected_connectors": 0,
            })
            first.close()
            second.close()

    def test_checkpoint_is_exact_idempotent_and_cannot_regress(self):
        with tempfile.TemporaryDirectory() as directory:
            clock = Clock()
            coordinator = RestartCoordinator(
                Path(directory) / "resilience.sqlite", "paper-btc",
                required_venues=("BINANCE",), lease_duration_ns=100,
                clock_ns=clock,
            )
            lease = coordinator.acquire("process-a")
            saved = coordinator.save_checkpoint(
                "process-a", lease.fencing_token, "book:BINANCE:BTCUSDT", 42,
                "raw/session/part.jsonl#42",
            )
            repeated = coordinator.save_checkpoint(
                "process-a", lease.fencing_token, "book:BINANCE:BTCUSDT", 42,
                "raw/session/part.jsonl#42",
            )
            self.assertEqual(saved.sequence, repeated.sequence)
            self.assertEqual(coordinator.load_checkpoint(saved.stream_id).raw_ref, saved.raw_ref)
            with self.assertRaises(ValueError):
                coordinator.save_checkpoint(
                    "process-a", lease.fencing_token, saved.stream_id, 41,
                    "raw/session/part.jsonl#41",
                )
            coordinator.close()

    def test_process_restart_recovers_open_orders_without_duplicate_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            resilience_path = base / "resilience.sqlite"
            plan_path = base / "paper_oms.sqlite"
            clock = Clock()
            first_control = RestartCoordinator(
                resilience_path, "paper-btc", required_venues=("BINANCE", "BYBIT"),
                lease_duration_ns=10, clock_ns=clock,
            )
            lease1 = first_control.acquire("process-a")
            for venue in ("BINANCE", "BYBIT"):
                first_control.mark_connected("process-a", lease1.fencing_token, venue)
            first_control.resume_after_reconciliation(
                "process-a", lease1.fencing_token, approved_report()
            )
            first_control.save_checkpoint(
                "process-a", lease1.fencing_token, "canonical-events", 91,
                "canonical/live/part-0001.jsonl#91",
            )

            first_store = ParentPlanStore(plan_path)
            first_router = StrategyDirectedRouter(
                master(), adapters={"BINANCE": FailingAdapter()}
            )
            first_oms = OMS(
                master(), risk(), Ledger(), router=first_router,
                plan_store=first_store,
                order_owner_guard=lambda: first_control.assert_owner(
                    "process-a", lease1.fencing_token
                ),
                new_risk_guard=lambda: first_control.assert_new_risk_allowed(
                    "process-a", lease1.fencing_token
                ),
            )
            with self.assertRaises(ConnectionError):
                first_oms.execute(opportunity(), books())
            parent_id = next(iter(first_oms.plans))
            self.assertEqual(first_store.get(parent_id).state, PlanState.DISPATCHED)
            first_store.close()

            clock.now = 111
            second_control = RestartCoordinator(
                resilience_path, "paper-btc", required_venues=("BINANCE", "BYBIT"),
                lease_duration_ns=20, clock_ns=clock,
            )
            lease2 = second_control.acquire("process-b")
            with self.assertRaises(OwnershipError):
                first_control.assert_owner("process-a", lease1.fencing_token)
            for venue in ("BINANCE", "BYBIT"):
                second_control.mark_connected("process-b", lease2.fencing_token, venue)

            restarted_store = ParentPlanStore(plan_path)
            restarted_router = StrategyDirectedRouter(master())
            restarted = OMS(
                master(), risk(), Ledger(), router=restarted_router,
                plan_store=restarted_store,
                order_owner_guard=lambda: second_control.assert_owner(
                    "process-b", lease2.fencing_token
                ),
                new_risk_guard=lambda: second_control.assert_new_risk_allowed(
                    "process-b", lease2.fencing_token
                ),
            )
            recovered = restarted.execute(opportunity(), books())
            self.assertEqual(recovered.parent_id, parent_id)
            self.assertEqual(restarted_router.stats_snapshot()["unique_requests"], 0)
            self.assertEqual(
                second_control.load_checkpoint("canonical-events").sequence, 91
            )

            venue_orders = {
                child.order_id: VenueOrderSnapshot(
                    order_id=child.order_id, venue=child.venue,
                    instrument_id=child.instrument_id, state=OrderState.FILLED,
                    filled_quantity=Decimal("0.010"),
                    average_price=(
                        Decimal("60000.00") if child.venue == "BINANCE"
                        else Decimal("60060.00")
                    ),
                    fee=Decimal("0.240"), observed_ts_ns=120,
                )
                for child in recovered.children
            }
            restarted.reconcile_plan(parent_id, venue_orders, 120)
            report = restarted.reconcile_risk_state(
                now_ns=121, venue_orders=venue_orders,
                require_complete_opportunities=True,
            )
            self.assertEqual(report.decision, ReconciliationDecision.APPROVED)
            second_control.resume_after_reconciliation(
                "process-b", lease2.fencing_token, report
            )
            second_control.assert_new_risk_allowed("process-b", lease2.fencing_token)
            self.assertEqual(restarted_store.get(parent_id).state, PlanState.CLOSED)
            event_types = [row["event_type"] for row in second_control.events()]
            self.assertIn("OWNER_ACQUIRED", event_types)
            self.assertIn("RESUME_APPROVED", event_types)
            restarted_store.close()
            first_control.close()
            second_control.close()


MS = 1_000_000
INSTR_FT = "BTC-USDT-SPOT"


def _ft_instruments() -> InstrumentMaster:
    return InstrumentMaster([
        Instrument(
            instrument_id=INSTR_FT, venue=v, symbol="BTCUSDT", base="BTC", quote="USDT",
            tick_size=Decimal("0.10"), quantity_step=Decimal("0.001"), min_quantity=Decimal("0.001"),
            min_notional=Decimal("5"), taker_fee_bps=Decimal("4"),
        )
        for v in ("BINANCE", "BYBIT")
    ])


def _ft_opportunity(oid: str = "opp-restart") -> Opportunity:
    return Opportunity(
        opportunity_id=oid, strategy_id="strategy-1", instrument_id=INSTR_FT, observed_ts_ns=1,
        buy_venue="BINANCE", sell_venue="BYBIT",
        buy_price=Decimal("60000"), sell_price=Decimal("60060"),
        quantity=Decimal("0.010"), gross_edge_bps=Decimal("10"), estimated_net_edge_bps=Decimal("2"),
        source_event_ids=("e1", "e2"),
    )


def _ft_books() -> dict:
    result = {}
    for venue, bid, ask in (("BINANCE", "59999.90", "60000.00"), ("BYBIT", "60060.00", "60060.10")):
        book = OrderBook(venue, INSTR_FT)
        book.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue,
            "instrument_id": INSTR_FT, "exchange_ts_ns": 1, "receive_ts_ns": 1, "sequence": 1,
            "bids": [[bid, "5"]], "asks": [[ask, "5"]],
        }))
        result[(venue, INSTR_FT)] = book
    return result


def _cb(req, kind, cum="0", last="0", price="0", reason=""):
    return ExecutionCallback(
        schema_version="1.0.0", callback_id=f"{kind.value}-{req.request_id}",
        request_id=req.request_id, order_id=req.order_id,
        parent_opportunity_id=req.parent_opportunity_id, parent_order_id=req.parent_order_id,
        venue=req.venue, instrument_id=req.instrument_id, event_type=kind,
        event_ts_ns=req.created_ts_ns, cumulative_filled_quantity=Decimal(cum),
        last_fill_quantity=Decimal(last), average_price=Decimal(price), reason=reason,
    )


class ScriptedVenue:
    """Answers SUBMITs from a fixed script; repeats the last item once depleted."""
    def __init__(self, venue: str, script: list, price: str = "60000"):
        self.venue, self.price = venue, price
        self.script = list(script)
        self.submits: list = []
        self.cancels = 0

    def handle(self, req, book):
        if req.action == OrderAction.CANCEL:
            self.cancels += 1
            return (_cb(req, ExecutionEventType.CANCELLED),)
        self.submits.append(req)
        what = self.script.pop(0) if self.script else ("fill", None)
        if what == "ack":
            return (_cb(req, ExecutionEventType.ACKNOWLEDGED),)
        kind, arg = what if isinstance(what, tuple) else (what, None)
        if kind == "reject":
            return (_cb(req, ExecutionEventType.REJECTED, reason=arg or "simulated"),)
        qty = Decimal(arg) if arg is not None else req.quantity
        return (_cb(req, ExecutionEventType.FILLED, cum=str(qty), last=str(qty), price=self.price),)


def _maker_update(plan, maker, n, state, cum, ts):
    return CanonicalOrderUpdate(
        update_id=f"mk-{n}", source=OrderUpdateSource.PRIVATE_STREAM,
        parent_order_id=plan.parent_id, order_id=maker.order_id,
        venue=maker.venue, instrument_id=maker.instrument_id,
        state=state, event_ts_ns=ts, observed_ts_ns=ts + 1, sequence=n,
        cumulative_filled_quantity=Decimal(cum), average_price=Decimal("60060"),
    )


class _SilentMakerVenue:
    """A maker venue whose gateway lost the submit: nothing comes back, and a status query is not answered (None)."""
    def __init__(self, venue):
        self.venue, self.submits = venue, []

    def handle(self, req, book):
        self.submits.append(req)
        return ()

    def query_order(self, order_id):
        return None


class MakerAckDeadlineTests(unittest.TestCase):
    """Case 2l finding: a post-only quote whose submit or ack is lost stayed SENT with no deadline (565 s in the replay). `oms.maker_ack_deadline` (off by default) watches it from the send: queried
    after the report timeout, never resent, timed out and the kill switch once the queries go unanswered."""
    def run_oms(self, enabled):
        inst = _ft_instruments()
        venue = _SilentMakerVenue("BYBIT")
        oms = OMS(inst, risk(), Ledger(), router=StrategyDirectedRouter(inst, adapters={"BYBIT": venue, "BINANCE": ScriptedVenue("BINANCE", ["fill"], price="60000")}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
        oms.maker_ack_deadline = enabled
        plan = oms.execute(_ft_opportunity(), _ft_books(), maker_venue="BYBIT")
        sent = max(e["ts_ns"] for e in oms.ledger.events)
        return oms, plan, venue, sent

    def test_off_by_default_a_lost_submit_is_not_watched(self):
        oms, plan, venue, sent = self.run_oms(False)
        self.assertEqual(plan.children[0].state, OrderState.SENT)
        oms.advance_time(sent + 30_000 * MS, _ft_books())
        self.assertEqual([e for e in oms.ledger.events if e["event_type"] == "VENUE_ORDER_QUERY"], [])
        self.assertEqual(plan.children[0].state, OrderState.SENT)

    def test_on_the_lost_submit_is_queried_never_resent_then_timed_out_with_the_kill_switch(self):
        oms, plan, venue, sent = self.run_oms(True)
        oms.advance_time(sent + 1_900 * MS, _ft_books())
        self.assertEqual([e for e in oms.ledger.events if e["event_type"] == "VENUE_ORDER_QUERY"], [])          # inside the report timeout (2 s) nothing is asked
        oms.advance_time(sent + 10_000 * MS, _ft_books())
        queries = [e for e in oms.ledger.events if e["event_type"] == "VENUE_ORDER_QUERY"]
        self.assertEqual(len(queries), 3)                                                                       # max_queries unanswered
        self.assertTrue(all(q["answered"] is False for q in queries))
        self.assertEqual(len(venue.submits), 1)                                                                 # never resent
        self.assertEqual(plan.children[0].state, OrderState.TIMED_OUT)
        self.assertTrue(oms.risk.kill_switch)


class HedgeRecoveryAfterRestartTests(unittest.TestCase):
    """Track B Item 2 — Test A: open hedge at session death is recovered without duplicate dispatch."""

    def test_open_hedge_recovered_across_restart_no_alarm(self):
        """Fill triggers a hedge; OMS is replaced before the hedge fills; second OMS recovers the
        plan from plan_store with the hedge in SUBMITTED state; reconciliation passes; no alarm."""
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            inst = _ft_instruments()
            bk = _ft_books()
            opp = _ft_opportunity()

            # --- session 1: open hedge, die before it fills -------------------------------------------------------
            bybit1 = ScriptedVenue("BYBIT", ["ack"], price="60060")
            # hedge on BINANCE: ack (stays open, never fills during session 1)
            binance1 = ScriptedVenue("BINANCE", ["ack"], price="60000")
            store1 = ParentPlanStore(plan_path)
            oms1 = OMS(inst, risk(), Ledger(), plan_store=store1,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit1, "BINANCE": binance1}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                       hedge_policy=HedgePolicy(retry_limit=1))
            plan1 = oms1.execute(opp, bk, maker_venue="BYBIT")
            parent_id = plan1.parent_id
            maker1 = plan1.children[0]
            # trigger maker fill → hedge dispatched
            oms1.ingest_order_update(_maker_update(plan1, maker1, 1, ExecutionEventType.FILLED, "0.010", 100 * MS))
            # hedge has been submitted (ack'd) and is open
            hedge_children = [o for o in oms1.plans[parent_id].children if o.order_role == "HEDGE"]
            self.assertTrue(hedge_children, "hedge must have been dispatched")
            # session dies here: plan in an open state
            store1.close()

            # --- session 2: restart, recover plan -----------------------------------------------------------------
            store2 = ParentPlanStore(plan_path)
            bybit2 = ScriptedVenue("BYBIT", [], price="60060")
            binance2 = ScriptedVenue("BINANCE", [], price="60000")
            oms2 = OMS(inst, risk(), Ledger(), plan_store=store2,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit2, "BINANCE": binance2}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
            # plan was loaded from store; executing the same opportunity returns the recovered plan
            recovered = oms2.execute(opp, bk, maker_venue="BYBIT")
            self.assertEqual(recovered.parent_id, parent_id, "must recover the same parent_id")
            # second OMS must NOT have re-dispatched anything (recovery, no duplicate)
            self.assertEqual(len(bybit2.submits), 0, "no new maker orders on restart")
            self.assertEqual(len(binance2.submits), 0, "no new hedge orders on restart (hedge already open)")
            # no unwind-exhausted alarm on restart
            self.assertFalse(oms2.unwind_exhausted_alarms, "no alarm on clean restart with open hedge")
            store2.close()


class UnwindExhaustedAlarmPersistsTests(unittest.TestCase):
    """Track B Item 2 — Test B: unwind-exhausted alarm persists across OMS restart via plan_store."""

    def test_alarm_loads_on_second_oms_and_blocks_new_risk(self):
        """Raise the unwind-exhausted alarm via the OMS private API; verify it is persisted in
        plan_store; a second OMS that loads the same store has the alarm active and rejects new risk."""
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            inst = _ft_instruments()
            bk = _ft_books()
            opp = _ft_opportunity("opp-alarm")
            # max_unwind_attempts=0 makes _raise_unwind_exhausted_alarm fire without needing actual unwind attempts
            rp = ResidualPolicy(max_unwind_attempts=0, max_residual_base=Decimal("0.02"), max_residual_age_ns=5_000_000_000)

            # --- session 1: execute plan, manually raise the alarm -----------------------------------------------
            bybit1 = ScriptedVenue("BYBIT", ["ack"], price="60060")
            binance1 = ScriptedVenue("BINANCE", ["ack"], price="60000")
            store1 = ParentPlanStore(plan_path)
            oms1 = OMS(inst, risk(), Ledger(), plan_store=store1,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit1, "BINANCE": binance1}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, residual_policy=rp)
            plan1 = oms1.execute(opp, bk, maker_venue="BYBIT")
            parent_id = plan1.parent_id
            # Directly raise the alarm (testing the persistence path, not the trigger path)
            oms1._raise_unwind_exhausted_alarm(oms1.plans[parent_id], ts_ns=200 * MS)
            self.assertIn(parent_id, oms1.unwind_exhausted_alarms, "alarm must be active in OMS1")
            store1.close()

            # --- session 2: restart, alarm must be loaded --------------------------------------------------------
            store2 = ParentPlanStore(plan_path)
            oms2 = OMS(inst, risk(), Ledger(), plan_store=store2,
                       router=StrategyDirectedRouter(inst),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
            # alarm is loaded from plan_store events at OMS init
            self.assertIn(parent_id, oms2.unwind_exhausted_alarms,
                          "alarm must survive restart and be loaded from plan_store")

            # new opportunity must be blocked by the alarm (terminal_outcome="REJECTED", plan closes immediately)
            opp2 = _ft_opportunity("opp-new")
            plan2 = oms2.execute(opp2, bk, maker_venue="BYBIT")
            self.assertEqual(plan2.terminal_outcome, "REJECTED",
                             "new opportunity must have terminal_outcome=REJECTED while alarm is active")
            self.assertGreater(oms2.realism_counters.get("new_risk_held_unwind_exhausted", 0), 0,
                               "new_risk_held_unwind_exhausted counter must be incremented")
            store2.close()

    def test_alarm_reset_clears_block_and_does_not_persist(self):
        """After reset_unwind_exhausted_alarm, the RESET event is persisted; a third OMS does NOT
        reload the alarm and new risk passes."""
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            inst = _ft_instruments()
            bk = _ft_books()
            opp = _ft_opportunity("opp-reset")
            rp = ResidualPolicy(max_unwind_attempts=0, max_residual_base=Decimal("0.02"), max_residual_age_ns=5_000_000_000)

            # session 1: raise alarm
            store1 = ParentPlanStore(plan_path)
            bybit1 = ScriptedVenue("BYBIT", ["ack"], price="60060")
            binance1 = ScriptedVenue("BINANCE", ["ack"], price="60000")
            oms1 = OMS(inst, risk(), Ledger(), plan_store=store1,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit1, "BINANCE": binance1}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, residual_policy=rp)
            plan1 = oms1.execute(opp, bk, maker_venue="BYBIT")
            parent_id = plan1.parent_id
            oms1._raise_unwind_exhausted_alarm(oms1.plans[parent_id], ts_ns=200 * MS)
            # operator resets the alarm
            reset_ids = oms1.reset_unwind_exhausted_alarm(ts_ns=300 * MS, operator="operator-1")
            self.assertIn(parent_id, reset_ids)
            self.assertFalse(oms1.unwind_exhausted_alarms, "alarm must be cleared after reset")
            store1.close()

            # session 3: alarm is not reloaded
            store3 = ParentPlanStore(plan_path)
            bybit3 = ScriptedVenue("BYBIT", ["ack"], price="60060")
            binance3 = ScriptedVenue("BINANCE", ["ack"], price="60000")
            oms3 = OMS(inst, risk(), Ledger(), plan_store=store3,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit3, "BINANCE": binance3}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
            self.assertFalse(oms3.unwind_exhausted_alarms,
                             "reset must persist: alarm must NOT be reloaded after RESET event")
            # new risk is not blocked by the alarm (plan dispatches the maker normally, ACK'd)
            opp3 = _ft_opportunity("opp-after-reset")
            plan3 = oms3.execute(opp3, bk, maker_venue="BYBIT")
            self.assertNotEqual(plan3.terminal_outcome, "REJECTED",
                                "new risk must not be blocked after alarm is reset")
            self.assertEqual(oms3.realism_counters.get("new_risk_held_unwind_exhausted", 0), 0,
                             "counter must be 0 when alarm is cleared")
            store3.close()



class OwnerLeaseWiringTests(unittest.TestCase):
    """15 Oct gap order A1 / SDK05 (owner 3 Dec: "Wire the lease"): a live session with `owner_lease` set (OFF by default) takes the per-account lease
    before its first order, renews it, trips the kill switch (keeping risk-reducing orders) when the lease is lost or fenced, and releases it at the end."""

    def fake(self, directory, owner, clock):
        from types import SimpleNamespace
        kills, rows = [], []
        oms = SimpleNamespace(activate_kill_switch=lambda **kw: kills.append(kw))
        return SimpleNamespace(cfg=SimpleNamespace(venues=("BINANCE", "BYBIT")), session=SimpleNamespace(oms=oms, risk=SimpleNamespace(kill_switch=False)),
                               owner_lease={"path": str(Path(directory) / "lease.sqlite"), "account": "acct-1", "owner_id": owner, "lease_seconds": 15.0},
                               clock_ns=clock, _write_row=rows.append, _lease=None, _lease_coordinator=None, _next_lease_heartbeat_ns=0), kills, rows

    def test_a_second_owner_is_refused_while_the_first_holds_it(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        from crypto_stat_arb.resilience import OwnershipError
        now = [1_000_000_000_000]
        clock = lambda: now[0]
        with tempfile.TemporaryDirectory() as d:
            a, _, rows_a = self.fake(d, "host-a:1", clock)
            b, _, _ = self.fake(d, "host-b:2", clock)
            LivePaperSession._acquire_owner_lease(a)
            self.assertEqual(rows_a[-1]["record_type"], "OWNER_LEASE_ACQUIRED")
            with self.assertRaises(OwnershipError):
                LivePaperSession._acquire_owner_lease(b)                                  # refused before any order: the session does not start
            LivePaperSession._release_owner_lease(a)
            LivePaperSession._acquire_owner_lease(b)                                      # released: the next owner takes it at once
            LivePaperSession._release_owner_lease(b)

    def test_a_lost_lease_trips_the_kill_switch_keeping_risk_reducing_orders(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        now = [1_000_000_000_000]
        clock = lambda: now[0]
        with tempfile.TemporaryDirectory() as d:
            a, kills, rows = self.fake(d, "host-a:1", clock)
            b, _, _ = self.fake(d, "host-b:2", clock)
            LivePaperSession._acquire_owner_lease(a)
            now[0] += 6_000_000_000
            LivePaperSession._heartbeat_owner_lease(a, now[0])                            # renewed: still ours
            self.assertEqual(kills, [])
            now[0] += 16_000_000_000                                                      # a stalled for longer than the lease
            LivePaperSession._acquire_owner_lease(b)                                      # b takes over (fencing token + 1)
            LivePaperSession._heartbeat_owner_lease(a, now[0] + 1)                        # a's token is stale
            self.assertEqual(len(kills), 1)
            self.assertTrue(kills[0]["keep_risk_reducing"])
            self.assertEqual(kills[0]["source"], "OWNER_LEASE")
            self.assertEqual(rows[-1]["record_type"], "OWNER_LEASE_LOST")
            LivePaperSession._heartbeat_owner_lease(a, now[0] + 2)                        # latched: no second kill, no more heartbeats
            self.assertEqual(len(kills), 1)
            LivePaperSession._release_owner_lease(b)

    def test_off_by_default_nothing_is_taken(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        from types import SimpleNamespace
        fake = SimpleNamespace(owner_lease=None, _lease=None, _lease_coordinator=None)
        LivePaperSession._acquire_owner_lease(fake)
        LivePaperSession._heartbeat_owner_lease(fake, 1)
        LivePaperSession._release_owner_lease(fake)
        self.assertIsNone(fake._lease)

    def test_release_ends_the_lease_only_for_its_owner(self):
        from crypto_stat_arb.resilience import OwnershipError, RestartCoordinator
        with tempfile.TemporaryDirectory() as d:
            coord = RestartCoordinator(Path(d) / "l.sqlite", "acct", required_venues=("BYBIT",), clock_ns=lambda: 1000)
            lease = coord.acquire("a", now_ns=1000)
            with self.assertRaises(OwnershipError):
                coord.release("b", lease.fencing_token, now_ns=1001)
            coord.release("a", lease.fencing_token, now_ns=1001)
            self.assertEqual(coord.acquire("b", now_ns=1002).fencing_token, lease.fencing_token + 1)
            coord.close()


if __name__ == "__main__":
    unittest.main()


class RestartAgainstTheVenueTests(unittest.TestCase):
    """Owner 12 Nov item 2: the session was down while the venue filled its resting maker order. On restart the OMS takes the venue's account of the order, books the missed execution ONCE, sends the hedge it
    triggers, and takes no new risk until the recovered plan is reconciled (restart_reconcile_gate, default off). A second restart books nothing new."""

    def _first_session(self, plan_path, maker_script=("ack",)):
        inst, bk, opp = _ft_instruments(), _ft_books(), _ft_opportunity()
        store = ParentPlanStore(plan_path)
        oms = OMS(inst, risk(), Ledger(), plan_store=store,
                  router=StrategyDirectedRouter(inst, adapters={"BYBIT": ScriptedVenue("BYBIT", list(maker_script), price="60060"), "BINANCE": ScriptedVenue("BINANCE", ["fill"], price="60000")}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
        plan = oms.execute(opp, bk, maker_venue="BYBIT")
        maker = plan.children[0]
        store.close()
        return plan.parent_id, maker

    def _restart(self, plan_path, gate=True):
        inst = _ft_instruments()
        store = ParentPlanStore(plan_path)
        binance = ScriptedVenue("BINANCE", ["fill"], price="60000")
        bybit = ScriptedVenue("BYBIT", [], price="60060")
        oms = OMS(inst, risk(), Ledger(), plan_store=store,
                  router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit, "BINANCE": binance}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
        oms.restart_reconcile_gate = gate
        return oms, store, bybit, binance

    def _snapshot(self, maker, state, filled):
        from crypto_stat_arb.plan_store import VenueOrderSnapshot
        return VenueOrderSnapshot(order_id=maker.order_id, venue=maker.venue, instrument_id=maker.instrument_id, state=state, filled_quantity=Decimal(filled),
                                  average_price=Decimal("60060"), venue_order_id="v-1", observed_ts_ns=500 * MS)

    def _held(self, oms):
        return [e["opportunity_id"] for e in oms.ledger.events if e["event_type"] == "NEW_RISK_HELD_RESTART_RECONCILIATION"]

    def _fills(self, oms):
        return [e for e in oms.ledger.events if e["event_type"] == "FILL"]

    def test_missed_execution_is_booked_once_hedged_once_and_new_risk_waits_for_it(self):
        from crypto_stat_arb.models import OrderState
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path)
            self.assertEqual(oms.recovered_plans, 1)
            self.assertEqual(self._fills(oms), [])                                              # nothing booked yet: the execution happened while the session was down
            held = oms.execute(_ft_opportunity("opp-new-1"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(held.children[0].state.value, "CREATED")                           # before reconciliation: no new maker exposure (the plan closes without a single order sent)
            self.assertEqual(bybit.submits, [])
            self.assertEqual(self._held(oms), ["opp-new-1"])
            snap = self._snapshot(maker, OrderState.FILLED, "0.010")
            plan = oms.reconcile_plan(parent_id, {maker.order_id: snap}, 600 * MS)
            maker_fills = [e for e in self._fills(oms) if e.get("order_id") == maker.order_id]
            self.assertEqual(len(maker_fills), 1)                                               # booked once
            self.assertEqual(len(binance.submits), 1)                                           # the residual hedged once
            self.assertEqual(plan.state.value, "CLOSED")
            self.assertEqual(oms.carried_residual_base(), Decimal("0"))
            self.assertEqual(oms.ledger.positions[("BYBIT", INSTR_FT)], Decimal("-0.010"))     # the sell maker fill
            self.assertEqual(oms.ledger.positions[("BINANCE", INSTR_FT)], Decimal("0.010"))     # and its hedge: flat net
            oms.execute(_ft_opportunity("opp-new-2"), _ft_books(), maker_venue="BYBIT")          # reconciled: new risk is allowed again
            self.assertEqual(self._held(oms), ["opp-new-1"])                                      # not held a second time
            self.assertEqual(len(bybit.submits), 1)
            # a SECOND restart on the same store: the plan is closed, nothing is booked or sent again
            store.close()
            oms3, store3, bybit3, binance3 = self._restart(plan_path)
            self.assertEqual(oms3.recovered_plans, 1 if any(p.state.value != "CLOSED" for p in oms3.plans.values()) else 0)
            again = oms3.reconcile_plan(parent_id, {maker.order_id: snap}, 700 * MS)
            self.assertEqual(binance3.submits, [])
            self.assertEqual(len([e for e in self._fills(oms3) if e.get("order_id") == maker.order_id]), len(maker_fills))
            self.assertEqual(again.children[0].filled_quantity, Decimal("0.010"))
            write_case("case6_restart_against_the_venue_missed_execution_booked_once_hedged_once", oms3.ledger.events + oms.ledger.events)
            store3.close()

    def test_late_success_four_way_agreement_before_anything_new_is_sent(self):
        """Owner 12 Nov: the venue executed while the OMS had lost the answer. The plan is released only when client order id, exchange order id, execution reports and venue position ALL agree."""
        from crypto_stat_arb.models import OrderState
        def attempt(executions, positions):
            with tempfile.TemporaryDirectory() as directory:
                plan_path = Path(directory) / "oms.sqlite"
                parent_id, maker = self._first_session(plan_path)
                oms, store, bybit, binance = self._restart(plan_path)
                oms.execute(_ft_opportunity("opp-held"), _ft_books(), maker_venue="BYBIT")                 # books known to the OMS, as in a running session
                snap = self._snapshot(maker, OrderState.FILLED, "0.010")
                oms.reconcile_plan(parent_id, {maker.order_id: snap}, 600 * MS, venue_executions=executions(maker), venue_positions=positions)
                oms.execute(_ft_opportunity("opp-after"), _ft_books(), maker_venue="BYBIT")
                result = (self._held(oms), len(bybit.submits), [e["disagreements"] for e in oms.ledger.events if e["event_type"] == "RECONCILIATION_DISAGREEMENT"])
                write_case("case9_late_success_reconciliation_" + ("agree" if not result[2] else "disagree"), oms.ledger.events)
                store.close()
                return result
        good_pos = {("BYBIT", INSTR_FT): Decimal("-0.010"), ("BINANCE", INSTR_FT): Decimal("0.010")}
        held, maker_submits, disagreements = attempt(lambda m: {m.order_id: Decimal("0.010")}, good_pos)
        self.assertEqual((disagreements, maker_submits), ([], 1))                                    # all four agree: released, the new quote is sent
        self.assertEqual(held, ["opp-held"])                                                          # (only the quote tried BEFORE the reconciliation was held)
        held, maker_submits, disagreements = attempt(lambda m: {m.order_id: Decimal("0.010")}, {**good_pos, ("BYBIT", INSTR_FT): Decimal("0")})
        self.assertEqual(maker_submits, 0)                                                            # the venue position disagrees: nothing new is sent
        self.assertEqual(held, ["opp-held", "opp-after"]); self.assertEqual(disagreements[0], ["venue_position_differs:BYBIT"])
        held, maker_submits, disagreements = attempt(lambda m: {m.order_id: Decimal("0.004")}, good_pos)
        self.assertEqual(maker_submits, 0)                                                            # the execution reports do not add up to the order state
        self.assertTrue(disagreements[0][0].startswith("executions_differ"))
        held, maker_submits, disagreements = attempt(lambda m: {"someone-elses-order": Decimal("0.010")}, good_pos)
        self.assertEqual(maker_submits, 0)
        self.assertTrue(disagreements[0][0].startswith("execution_for_unknown_order"))

    def test_an_order_the_venue_does_not_know_keeps_new_risk_held(self):
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)                                    # sent and persisted, then the session died: the venue's reply says nothing about it
            oms, store, bybit, binance = self._restart(plan_path)
            plan = oms.reconcile_plan(parent_id, {}, 600 * MS)                                    # unresolved: pending, not closed
            self.assertNotEqual(plan.state.value, "CLOSED")
            oms.execute(_ft_opportunity("opp-new-3"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(self._held(oms), ["opp-new-3"])
            self.assertEqual(bybit.submits, [])
            store.close()

    def test_the_gate_is_off_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            self._first_session(plan_path)
            oms, store, bybit, _ = self._restart(plan_path, gate=False)
            self.assertFalse(oms.restart_reconcile_gate)
            oms.execute(_ft_opportunity("opp-new-4"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(len(bybit.submits), 1)                                              # every earlier caller behaves as before
            store.close()


class ScriptedAccount:
    """A venue's account endpoints, scripted: `account_snapshot(since_ns)` returns the snapshot given, or fails."""

    def __init__(self, snapshot=None, fail=False):
        self.snapshot, self.fail, self.calls = snapshot, fail, []

    def account_snapshot(self, since_ns):
        self.calls.append(since_ns)
        if self.fail:
            raise ConnectionError("account endpoint down")
        return self.snapshot


class ExchangeSideRestartReconciliationTests(RestartAgainstTheVenueTests):
    """Owner 13 Nov: after a restart the OMS fetches every venue's open orders, executions and positions, books what happened while it was down once, and takes no new maker exposure until they agree.
    Scripted venues only; a testnet restart drill comes later."""

    def _account(self, maker, state, filled, *, executions=None, positions=None, extra_orders=(), extra_executions=()):
        from crypto_stat_arb.plan_store import VenueAccountSnapshot, VenueExecution
        snap = self._snapshot(maker, state, filled)
        rows = tuple(VenueExecution(eid, maker.order_id, "BYBIT", INSTR_FT, Decimal(q), Decimal("60060"), 400 * MS + i) for i, (eid, q) in enumerate(executions or [])) + tuple(extra_executions)
        bybit = VenueAccountSnapshot("BYBIT", (snap, *extra_orders), rows, positions if positions is not None else {}, 550 * MS)
        binance = VenueAccountSnapshot("BINANCE", (), (), {}, 550 * MS)
        return ScriptedAccount(bybit), ScriptedAccount(binance)

    def test_missed_fill_is_booked_once_hedged_once_and_the_gate_opens_only_when_everything_agrees(self):
        from crypto_stat_arb.models import OrderState
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            by_acct, bn_acct = self._account(maker, OrderState.FILLED, "0.010", executions=[("e1", "0.004"), ("e2", "0.006"), ("e2", "0.006")], positions={INSTR_FT: Decimal("-0.010")})    # e2 listed twice: one execution
            report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
            self.assertEqual(report["problems"], {}); self.assertTrue(report["gate_open"])
            self.assertTrue(oms.restart_reconcile_gate)                                          # the call closes the gate itself, whatever the caller set
            self.assertEqual(len([e for e in self._fills(oms) if e.get("order_id") == maker.order_id]), 1)    # booked once
            self.assertEqual(len(binance.submits), 1)                                           # the hedge, sent once
            self.assertEqual(oms.ledger.positions[("BYBIT", INSTR_FT)], Decimal("-0.010"))
            self.assertEqual(oms.ledger.positions[("BINANCE", INSTR_FT)], Decimal("0.010"))     # flat net
            # the same account fetched again (a second restart, a repeated call): nothing booked, nothing sent
            again_by, again_bn = self._account(maker, OrderState.FILLED, "0.010", executions=[("e1", "0.004"), ("e2", "0.006")], positions={INSTR_FT: Decimal("-0.010")})
            again_bn.snapshot = type(again_bn.snapshot)("BINANCE", (), (), {INSTR_FT: Decimal("0.010")}, 650 * MS)
            report = oms.reconcile_account_after_restart({"BYBIT": again_by, "BINANCE": again_bn}, 700 * MS, books=_ft_books())
            self.assertTrue(report["gate_open"], report)
            self.assertEqual(len([e for e in self._fills(oms) if e.get("order_id") == maker.order_id]), 1)
            self.assertEqual(len(binance.submits), 1)
            oms.execute(_ft_opportunity("opp-new-1"), _ft_books(), maker_venue="BYBIT")          # agreed: new maker exposure may go out
            self.assertEqual((len(bybit.submits), self._held(oms)), (1, []))
            write_case("case10_exchange_side_restart_reconciliation_missed_fill", oms.ledger.events)
            store.close()

    def test_the_live_adapters_snapshot_from_recorded_bybit_messages_reconciles_the_plan_by_client_id(self):
        """The snapshot comes through `TestnetVenueAdapter.account_snapshot` and the Bybit linear transport from hand-written v5 messages (orderLinkId = the client id the OMS sent): the missed fill is booked once,
        hedged once, and the gate opens. No network."""
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from crypto_stat_arb.plan_store import VenueAccountSnapshot
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            link = maker.order_id
            order = {"orderLinkId": link, "orderId": "v-1", "orderStatus": "Filled", "cumExecQty": "0.010", "avgPrice": "60060", "cumExecFee": "0", "updatedTime": "500", "createdTime": "100"}
            execution = lambda eid, q: {"execId": eid, "orderId": "v-1", "orderLinkId": link, "execPrice": "60060", "execQty": q, "execFee": "0", "execTime": "400", "isMaker": True, "execType": "Trade"}
            http = FakeHttp([
                (200, {"retCode": 0, "result": {"list": [], "nextPageCursor": ""}}),                                               # order/realtime: nothing open any more
                (200, {"retCode": 0, "result": {"list": [order], "nextPageCursor": ""}}),                                          # order/history
                (200, {"retCode": 0, "result": {"list": [], "nextPageCursor": ""}}),                                               # order/realtime openOnly=1 (owner 23 Nov)
                (200, {"retCode": 0, "result": {"list": [execution("e1", "0.004"), execution("e2", "0.006")], "nextPageCursor": ""}}),
                (200, {"retCode": 0, "result": {"list": [{"symbol": "BTCUSDT", "side": "Sell", "size": "0.010", "positionIdx": 0}], "nextPageCursor": ""}}),
            ])
            transport = BybitV5LinearTestnetTransport(symbols={INSTR_FT: "BTCUSDT"}, http=http, clock_ms=lambda: 1000)
            live = TestnetVenueAdapter("BYBIT", lambda req: transport(req, SECRET))
            quiet = ScriptedAccount(VenueAccountSnapshot("BINANCE", (), (), {}, 550 * MS))
            report = oms.reconcile_account_after_restart({"BYBIT": live, "BINANCE": quiet}, 600 * MS, books=_ft_books())
            self.assertEqual(report["problems"], {})
            self.assertTrue(report["gate_open"], report)
            self.assertEqual(len([e for e in self._fills(oms) if e.get("order_id") == maker.order_id]), 1)
            self.assertEqual(len(binance.submits), 1)
            self.assertEqual(oms.ledger.positions[("BYBIT", INSTR_FT)], Decimal("-0.010"))
            store.close()

    def test_a_restart_with_no_persisted_state_asks_the_venue_for_the_default_lookback_not_the_epoch(self):
        """No open plan and nothing persisted: `since` would be 0, which a real venue cannot answer (the adapter refuses anything older than the venue keeps). The OMS asks for the last 24 hours instead, and the gate
        opens on an empty, agreeing account. Epoch clock, recorded messages."""
        from urllib.parse import parse_qs, urlparse
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        from crypto_stat_arb.plan_store import VenueAccountSnapshot
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        now_ms = 1_700_000_100_000
        empty = (200, {"retCode": 0, "result": {"list": [], "nextPageCursor": ""}})
        http = FakeHttp([empty, empty, empty, empty, (200, {"retCode": 0, "result": {"list": [{"symbol": "BTCUSDT", "side": "", "size": "0", "positionIdx": 0}], "nextPageCursor": ""}})])
        transport = BybitV5LinearTestnetTransport(symbols={INSTR_FT: "BTCUSDT"}, http=http, clock_ms=lambda: now_ms)
        live = TestnetVenueAdapter("BYBIT", lambda req: transport(req, SECRET))
        quiet = ScriptedAccount(VenueAccountSnapshot("BINANCE", (), (), {}, 1))
        oms = OMS(_ft_instruments(), risk(), Ledger(), router=StrategyDirectedRouter(_ft_instruments(), adapters={}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
        self.assertEqual(oms._last_execution_ts_ns, 0)
        report = oms.reconcile_account_after_restart({"BYBIT": live, "BINANCE": quiet}, now_ms * 1_000_000)
        self.assertEqual((report["since_basis"], report["problems"], report["gate_open"]), ("default_lookback", {}, True))
        self.assertEqual(parse_qs(urlparse(http.calls[1][1]).query)["startTime"], [str(now_ms - 24 * 3_600_000)])

    def test_a_gap_longer_than_the_lookback_or_beyond_the_venue_window_is_reported_and_the_gate_stays_closed(self):
        """Owner 13 Nov: more than 24 h since the last persisted state is not reconciled automatically (nothing is fetched, the report says how long), and a venue that refuses the window keeps the gate closed too."""
        from crypto_stat_arb.models import OrderState
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)              # the plan was opened at observed_ts_ns = 1
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            by_acct, bn_acct = self._account(maker, OrderState.ACKNOWLEDGED, "0", positions={INSTR_FT: Decimal("0")})
            late = 25 * 3_600 * 1_000_000_000
            report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, late, books=_ft_books())
            self.assertFalse(report["gate_open"])
            self.assertEqual((by_acct.calls, bn_acct.calls), ([], []))                                   # nothing was fetched: a partial history would only look reconciled
            self.assertTrue(all(any(x.startswith("restart_gap_exceeds_lookback:25.0h>24.0h") for x in p) for p in report["problems"].values()), report["problems"])
            self.assertEqual(sorted(report["problems"]), ["BINANCE", "BYBIT"])
            self.assertAlmostEqual(report["gap_hours"], 25.0, places=2)
            self.assertEqual(len([e for e in oms.ledger.events if e["event_type"] == "RESTART_GAP_EXCEEDS_LOOKBACK"]), 1)
            oms.execute(_ft_opportunity("opp-held"), _ft_books(), maker_venue="BYBIT")                   # new risk is still held
            self.assertEqual((bybit.submits, self._held(oms)), ([], ["opp-held"]))
            # within the lookback the same restart reconciles
            oms2, store2, bybit2, binance2 = self._restart(plan_path, gate=False)
            by2, bn2 = self._account(maker, OrderState.ACKNOWLEDGED, "0", positions={INSTR_FT: Decimal("0")})
            ok = oms2.reconcile_account_after_restart({"BYBIT": by2, "BINANCE": bn2}, 23 * 3_600 * 1_000_000_000, books=_ft_books())
            self.assertTrue(ok["gate_open"], ok)
            self.assertEqual(len(by2.calls), 1)
            # a venue that refuses the window (older than it keeps) keeps the gate closed and says why
            class Refusing:
                def account_snapshot(self, since_ns):
                    raise ValueError("account_snapshot since is older than the venue keeps orders and trades")
            oms3, store3, _, _ = self._restart(plan_path, gate=False)
            refused = oms3.reconcile_account_after_restart({"BYBIT": Refusing(), "BINANCE": bn2}, 23 * 3_600 * 1_000_000_000, books=_ft_books())
            self.assertFalse(refused["gate_open"])
            self.assertTrue(any(x.startswith("account_snapshot_refused:account_snapshot since is older than the venue keeps") for x in refused["problems"]["BYBIT"]), refused["problems"])
            for st in (store, store2, store3):
                st.close()

    def test_an_order_still_resting_at_the_venue_is_reconciled_without_being_finished(self):
        from crypto_stat_arb.models import OrderState
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            by_acct, bn_acct = self._account(maker, OrderState.ACKNOWLEDGED, "0", positions={INSTR_FT: Decimal("0")})
            report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
            self.assertTrue(report["gate_open"], report)
            self.assertEqual(binance.submits, [])                                               # nothing filled, nothing to hedge
            oms.execute(_ft_opportunity("opp-new-2"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(len(bybit.submits), 1)
            store.close()

    def test_owner_rule_only_an_open_or_filled_unknown_order_holds_and_the_position_must_still_agree(self):
        """Owner 23 Nov: an order no plan knows holds new risk only while the venue shows it open or with a fill (the venue's own filled quantity) or an execution; CANCELLED or REJECTED with
        no fill is reported only. The venue position against the ledger must still agree: a closed, unfilled stray does not excuse a position that differs."""
        from crypto_stat_arb.models import OrderState
        from crypto_stat_arb.plan_store import VenueExecution, VenueOrderSnapshot
        stray = lambda state, filled="0": VenueOrderSnapshot(order_id="drill-1", venue="BYBIT", instrument_id=INSTR_FT, state=state, filled_quantity=Decimal(filled), average_price=Decimal("0"), venue_order_id="v-9")
        flat = {INSTR_FT: Decimal("0")}
        cases = [("cancelled, no fill", dict(extra_orders=(stray(OrderState.CANCELLED),), positions=flat), True, None),
                 ("rejected, no fill", dict(extra_orders=(stray(OrderState.REJECTED),), positions=flat), True, None),
                 ("cancelled after a partial fill", dict(extra_orders=(stray(OrderState.CANCELLED, "0.002"),), positions=flat), False, "unknown_venue_order"),
                 ("cancelled, no fill, but an execution for it", dict(extra_orders=(stray(OrderState.CANCELLED),), positions=flat,
                                                                     extra_executions=(VenueExecution("x1", "drill-1", "BYBIT", INSTR_FT, Decimal("0.002"), Decimal("60060"), 400 * MS),)), False, "unknown_venue_order"),
                 ("still open", dict(extra_orders=(stray(OrderState.ACKNOWLEDGED),), positions=flat), False, "unknown_venue_order"),
                 ("cancelled, no fill, position differs", dict(extra_orders=(stray(OrderState.CANCELLED),), positions={INSTR_FT: Decimal("-0.010")}), False, "venue_position_differs")]
        for label, kw, opens, problem in cases:
            with tempfile.TemporaryDirectory() as directory:
                plan_path = Path(directory) / "oms.sqlite"
                parent_id, maker = self._first_session(plan_path)
                oms, store, bybit, binance = self._restart(plan_path, gate=False)
                by_acct, bn_acct = self._account(maker, OrderState.ACKNOWLEDGED, "0", **kw)
                report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
                self.assertEqual(report["gate_open"], opens, (label, report))
                if problem:
                    self.assertTrue(any(problem in p for p in report["problems"].get("BYBIT", [])), (label, report))
                else:
                    self.assertEqual((report["problems"], report["unknown_closed_unfilled_reported"]), ({}, {"BYBIT": 1}), label)
                store.close()

    def test_an_execution_for_an_unknown_order_holds_new_risk_on_its_own_venue_whatever_the_other_strays(self):
        """Fix 4 Dec: the execution check runs for EVERY venue's snapshot and names that venue. Since fd056d2 (23 Nov) it sat inside the loop over closed, unfilled strays, so it ran only on a
        venue that also had such a stray, and it read the last snapshot of the loop before (another venue's executions under this venue's name)."""
        from crypto_stat_arb.models import OrderState
        from crypto_stat_arb.plan_store import VenueAccountSnapshot, VenueExecution, VenueOrderSnapshot
        flat = {INSTR_FT: Decimal("0")}
        ex = lambda venue: VenueExecution("x-unknown", "not-ours-filled", venue, INSTR_FT, Decimal("0.002"), Decimal("60060"), 400 * MS)
        stray = lambda venue: VenueOrderSnapshot(order_id="drill-closed", venue=venue, instrument_id=INSTR_FT, state=OrderState.CANCELLED, filled_quantity=Decimal("0"), average_price=Decimal("0"), venue_order_id="v-8")
        cases = [("an execution alone on BYBIT (no stray anywhere)", "BYBIT", None),
                 ("an execution on BINANCE, a closed unfilled stray on BYBIT", "BINANCE", "BYBIT"),
                 ("an execution on BYBIT, a closed unfilled stray on BINANCE", "BYBIT", "BINANCE")]
        for label, ex_venue, stray_venue in cases:
            with tempfile.TemporaryDirectory() as directory:
                plan_path = Path(directory) / "oms.sqlite"
                parent_id, maker = self._first_session(plan_path)
                oms, store, bybit, binance = self._restart(plan_path, gate=False)
                by_acct, bn_acct = self._account(maker, OrderState.ACKNOWLEDGED, "0", positions=flat,
                                                 extra_orders=(stray("BYBIT"),) if stray_venue == "BYBIT" else (), extra_executions=(ex("BYBIT"),) if ex_venue == "BYBIT" else ())
                bn_acct.snapshot = VenueAccountSnapshot("BINANCE", (stray("BINANCE"),) if stray_venue == "BINANCE" else (), (ex("BINANCE"),) if ex_venue == "BINANCE" else (), {}, 550 * MS)
                report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
                self.assertFalse(report["gate_open"], (label, report))
                self.assertEqual({v: [p for p in ps if p.startswith("execution_for_unknown_order")] for v, ps in report["problems"].items()},
                                 {ex_venue: ["execution_for_unknown_order:not-ours-filled"]}, label)          # named once, under the venue that reported it
                if stray_venue:
                    self.assertEqual(report["unknown_closed_unfilled_reported"], {stray_venue: 1}, label)   # the closed, unfilled stray is still reported only
                oms.execute(_ft_opportunity("opp-held"), _ft_books(), maker_venue="BYBIT")
                self.assertEqual((bybit.submits, self._held(oms)), ([], ["opp-held"]), label)
                store.close()

    def test_an_unknown_order_a_position_that_differs_or_a_failed_fetch_each_keep_new_risk_held(self):
        from crypto_stat_arb.models import OrderState
        from crypto_stat_arb.plan_store import VenueOrderSnapshot
        stray = VenueOrderSnapshot(order_id="someone-elses-order", venue="BYBIT", instrument_id=INSTR_FT, state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"), average_price=Decimal("0"), venue_order_id="v-9")
        cases = {
            "unknown_venue_order": lambda m: self._account(m, OrderState.ACKNOWLEDGED, "0", positions={INSTR_FT: Decimal("0")}, extra_orders=(stray,)),
            "venue_position_differs": lambda m: self._account(m, OrderState.ACKNOWLEDGED, "0", positions={INSTR_FT: Decimal("-0.010")}),
            "account_fetch_failed": lambda m: (ScriptedAccount(fail=True), ScriptedAccount(self._account(m, OrderState.ACKNOWLEDGED, "0")[1].snapshot)),
        }
        for label, build in cases.items():
            with tempfile.TemporaryDirectory() as directory:
                plan_path = Path(directory) / "oms.sqlite"
                parent_id, maker = self._first_session(plan_path)
                oms, store, bybit, binance = self._restart(plan_path, gate=False)
                by_acct, bn_acct = build(maker)
                report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
                self.assertFalse(report["gate_open"], label)
                self.assertTrue(any(label in p for p in report["problems"]["BYBIT"]), (label, report))
                oms.execute(_ft_opportunity("opp-held"), _ft_books(), maker_venue="BYBIT")
                self.assertEqual((bybit.submits, self._held(oms)), ([], ["opp-held"]), label)          # no new maker exposure
                self.assertFalse(any(e["event_type"] == "ORDER_CANCEL_REQUESTED" for e in oms.ledger.events), label)   # an order that may not be ours is flagged, never cancelled
                store.close()

    def test_a_failed_fetch_books_nothing_and_a_later_good_fetch_opens_the_gate(self):
        from crypto_stat_arb.models import OrderState
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            good_by, good_bn = self._account(maker, OrderState.FILLED, "0.010", executions=[("e1", "0.010")], positions={INSTR_FT: Decimal("-0.010")})
            report = oms.reconcile_account_after_restart({"BYBIT": ScriptedAccount(fail=True), "BINANCE": good_bn}, 600 * MS, books=_ft_books())
            self.assertFalse(report["gate_open"])
            self.assertEqual((self._fills(oms), binance.submits), ([], []))
            report = oms.reconcile_account_after_restart({"BYBIT": good_by, "BINANCE": good_bn}, 700 * MS, books=_ft_books())
            self.assertTrue(report["gate_open"], report)
            self.assertEqual(len(binance.submits), 1)
            store.close()

    def test_executions_that_do_not_add_up_to_the_order_state_keep_the_gate_closed(self):
        from crypto_stat_arb.models import OrderState
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            by_acct, bn_acct = self._account(maker, OrderState.FILLED, "0.010", executions=[("e1", "0.004")], positions={INSTR_FT: Decimal("-0.010")})
            report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
            self.assertFalse(report["gate_open"])
            self.assertTrue(any(p.startswith("plan_unreconciled") for p in report["problems"]["BYBIT"]), report)
            store.close()


class OperatorAcknowledgedDrillOrdersTests(unittest.TestCase):
    """Owner 4 Dec ("go ahead with your recommendations"): an explicit, recorded operator acknowledgement of named venue orders (testnet drill orders) that the start-up reconciliation would
    otherwise hold on. A listed order passes ONLY when the venue shows it closed; an open listed order, a listed id on another venue, any unlisted order and a position that differs still hold.
    Off by default: nothing is acknowledged and every earlier rule is unchanged."""

    _first_session = RestartAgainstTheVenueTests._first_session
    _restart = RestartAgainstTheVenueTests._restart
    _snapshot = RestartAgainstTheVenueTests._snapshot
    _held = RestartAgainstTheVenueTests._held
    _account = ExchangeSideRestartReconciliationTests._account

    def _drill(self, state, filled="0.002", venue="BYBIT", oid="drill-1"):
        return VenueOrderSnapshot(order_id=oid, venue=venue, instrument_id=INSTR_FT, state=state, filled_quantity=Decimal(filled), average_price=Decimal("60060"), venue_order_id="v-" + oid)

    def _execution(self, oid="drill-1", venue="BYBIT"):
        from crypto_stat_arb.plan_store import VenueExecution
        return VenueExecution("x-" + oid, oid, venue, INSTR_FT, Decimal("0.002"), Decimal("60060"), 400 * MS)

    def _run(self, ack, *, orders, executions=(), positions=None):
        with tempfile.TemporaryDirectory() as directory:
            plan_path = Path(directory) / "oms.sqlite"
            parent_id, maker = self._first_session(plan_path)
            oms, store, bybit, binance = self._restart(plan_path, gate=False)
            if ack is not None:
                oms.acknowledge_restart_orders(ack, reference="owner 4 Dec: testnet drill orders")
            by_acct, bn_acct = self._account(maker, OrderState.ACKNOWLEDGED, "0", positions={INSTR_FT: Decimal("0")} if positions is None else positions,
                                             extra_orders=tuple(orders), extra_executions=tuple(executions))
            report = oms.reconcile_account_after_restart({"BYBIT": by_acct, "BINANCE": bn_acct}, 600 * MS, books=_ft_books())
            oms.execute(_ft_opportunity("opp-after"), _ft_books(), maker_venue="BYBIT")
            out = report, self._held(oms), len(bybit.submits), [e for e in oms.ledger.events if e["event_type"] == "RESTART_UNKNOWN_ORDER_ACKNOWLEDGED"]
            store.close()
            return out

    def test_off_by_default_a_filled_drill_order_and_its_execution_hold_new_risk(self):
        report, held, submits, acked = self._run(None, orders=[self._drill(OrderState.FILLED)], executions=[self._execution()])
        self.assertFalse(report["gate_open"])
        self.assertEqual(sorted(p.split(":")[0] for p in report["problems"]["BYBIT"]), ["execution_for_unknown_order", "unknown_venue_order"])
        self.assertEqual((held, submits, acked), (["opp-after"], 0, []))

    def test_a_listed_closed_drill_order_and_its_execution_pass_and_new_risk_is_admitted(self):
        report, held, submits, acked = self._run([("BYBIT", "drill-1")], orders=[self._drill(OrderState.FILLED)], executions=[self._execution()])
        self.assertTrue(report["gate_open"], report)
        self.assertEqual(report["problems"], {})
        self.assertEqual(report["acknowledged_by_operator"], {"BYBIT": 1})
        self.assertEqual((held, submits), ([], 1))
        self.assertEqual([(e["venue"], e["order_ids"], e["executions"], e["reference"]) for e in acked], [("BYBIT", ["drill-1"], 1, "owner 4 Dec: testnet drill orders")])

    def test_a_listed_order_still_open_at_the_venue_keeps_new_risk_held(self):
        report, held, submits, _ = self._run([("BYBIT", "drill-1")], orders=[self._drill(OrderState.ACKNOWLEDGED, "0")])
        self.assertFalse(report["gate_open"])
        self.assertIn("unknown_venue_order:drill-1", report["problems"]["BYBIT"])
        self.assertEqual((held, submits), (["opp-after"], 0))

    def test_a_listed_id_on_another_venue_or_an_unlisted_order_keeps_new_risk_held(self):
        report, _, submits, _ = self._run([("BINANCE", "drill-1")], orders=[self._drill(OrderState.FILLED)], executions=[self._execution()])
        self.assertFalse(report["gate_open"]); self.assertEqual(submits, 0)
        report, _, submits, _ = self._run([("BYBIT", "drill-1")], orders=[self._drill(OrderState.FILLED), self._drill(OrderState.FILLED, oid="drill-2")],
                                          executions=[self._execution(), self._execution("drill-2")])
        self.assertFalse(report["gate_open"]); self.assertEqual(submits, 0)
        self.assertEqual(sorted(report["problems"]["BYBIT"]), ["execution_for_unknown_order:drill-2", "unknown_venue_order:drill-2"])

    def test_a_listed_closed_order_does_not_excuse_a_position_that_differs(self):
        report, held, submits, _ = self._run([("BYBIT", "drill-1")], orders=[self._drill(OrderState.FILLED)], executions=[self._execution()], positions={INSTR_FT: Decimal("-0.002")})
        self.assertFalse(report["gate_open"])
        self.assertEqual(report["problems"]["BYBIT"], ["venue_position_differs:" + INSTR_FT])
        self.assertEqual((held, submits), (["opp-after"], 0))

    def test_the_acknowledgement_needs_a_reference_and_named_venue_orders(self):
        with tempfile.TemporaryDirectory() as directory:
            oms, store, _, _ = self._restart(Path(directory) / "oms.sqlite")
            for bad in (dict(orders=[("BYBIT", "d")], reference=""), dict(orders=[], reference="r"), dict(orders=[("BYBIT", "")], reference="r"), dict(orders=[("", "d")], reference="r")):
                with self.assertRaises(ValueError, msg=bad):
                    oms.acknowledge_restart_orders(**bad)
            store.close()


class LiveQuotesCountOnlyWhatMayBeAtTheVenue(unittest.TestCase):
    """Testnet run 2 (3 Dec): an arb plan refused by the restart gate before anything was sent left its maker child CREATED in a CLOSED plan, and live_quotes() counted it (1 live quote at the end
    while both venues had none), so the graceful stop waited out its whole drain. A CREATED child of a CLOSED plan was never sent and never will be: it is not live. The child's own state is
    unchanged (arb identity)."""

    def test_an_arb_plan_refused_before_sending_leaves_no_live_quote(self):
        with tempfile.TemporaryDirectory() as directory:
            oms, store, bybit, _ = RestartAgainstTheVenueTests._restart(self, Path(directory) / "oms.sqlite")
            oms.hold_new_risk_until_restart_reconciled()
            plan = oms.execute(_ft_opportunity("opp-refused"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual((plan.state, plan.children[0].state), (PlanState.CLOSED, OrderState.CREATED))
            self.assertEqual(bybit.submits, [])
            self.assertEqual(oms.live_quotes(), 0)
            store.close()


class P10AlarmHoldsSurviveARestart(unittest.TestCase):
    """P10 fix 5 (owner 3 Dec): with ResidualPolicy.persist_stops (OFF) UNWIND_NO_VENUE_ALARM and the HEDGE_ALARM hold are restored after a restart, as UNWIND_EXHAUSTED_ALARM always was;
    a reset in the store clears them. Off: only UNWIND_EXHAUSTED_ALARM comes back (today)."""

    def run_restart(self, persist):
        from crypto_stat_arb.execution import ResidualPolicy
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plans.sqlite"
            inst = _ft_instruments()
            pol = ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * 10**9, persist_stops=persist)
            store1 = ParentPlanStore(path)
            oms1 = OMS(inst, risk(), Ledger(), plan_store=store1, residual_policy=pol,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": ScriptedVenue("BYBIT", ["ack"], price="60060"), "BINANCE": ScriptedVenue("BINANCE", ["ack"], price="60000")}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
            plan = oms1.execute(_ft_opportunity(), _ft_books(), maker_venue="BYBIT")
            store1.save(plan, 10, "UNWIND_NO_VENUE_ALARM", alarm="UNWIND_NO_VENUE_ALARM")
            other = oms1.execute(_ft_opportunity("opp-2"), _ft_books(), maker_venue="BYBIT")
            store1.save(other, 11, "HEDGE_ALARM", alarm="HEDGE_ALARM")
            store1.close()
            oms2 = OMS(inst, risk(), Ledger(), plan_store=ParentPlanStore(path), residual_policy=pol,
                       router=StrategyDirectedRouter(inst, adapters={"BYBIT": ScriptedVenue("BYBIT", [], price="60060"), "BINANCE": ScriptedVenue("BINANCE", [], price="60000")}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
            held = sorted(v.get("alarm") for v in oms2.unwind_exhausted_alarms.values())
            oms2.plan_store.close()
            return held

    def test_restored_only_with_the_switch(self):
        self.assertEqual(self.run_restart(True), ["HEDGE_ALARM", "UNWIND_NO_VENUE_ALARM"])
        self.assertEqual(self.run_restart(False), [])


class P10LotResidualAlarmBlocksAndClears(unittest.TestCase):
    """P10 fix 6 (owner 3 Dec): HEDGE_LOT_RESIDUAL_ALARM was labelled blocking but nothing held, and it never cleared. ResidualPolicy.lot_residual_alarm_blocks (OFF): new risk is held while the
    alarm stands (NEW_RISK_HELD_LOT_RESIDUAL), and the alarm clears, ledgered, once the carried residual is below one lot again. Off: no hold, no clear (today)."""

    def oms(self, on):
        from crypto_stat_arb.execution import ResidualPolicy
        inst = _ft_instruments()
        pol = ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * 10**9, lot_residual_alarm_blocks=on)
        o = OMS(inst, risk(), Ledger(), residual_policy=pol, router=StrategyDirectedRouter(inst, adapters={"BYBIT": ScriptedVenue("BYBIT", ["ack"], price="60060"),
                "BINANCE": ScriptedVenue("BINANCE", ["ack"], price="60000")}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        o.lot_residual_alarm = {"ts_ns": 1, "venue": "BINANCE", "total_residual_base": "0.001", "lot": "0.001", "parent_id": "p0"}
        return o

    def test_holds_new_risk_then_clears_with_the_residual(self):
        o = self.oms(True)
        o.carried_residual_base = lambda exclude=None: Decimal("0.001")
        plan = o.execute(_ft_opportunity("opp-a"), _ft_books(), maker_venue="BYBIT")
        self.assertEqual(plan.terminal_outcome, "REJECTED")
        self.assertTrue([e for e in o.ledger.events if e["event_type"] == "NEW_RISK_HELD_LOT_RESIDUAL"])
        o.carried_residual_base = lambda exclude=None: Decimal("0")
        plan = o.execute(_ft_opportunity("opp-b"), _ft_books(), maker_venue="BYBIT")
        self.assertNotEqual(plan.terminal_outcome, "REJECTED")
        self.assertIsNone(o.lot_residual_alarm)
        self.assertEqual([e["event_type"] for e in o.ledger.events if e["event_type"] == "HEDGE_LOT_RESIDUAL_ALARM_CLEARED"], ["HEDGE_LOT_RESIDUAL_ALARM_CLEARED"])

    def test_off_nothing_holds_and_nothing_clears(self):
        o = self.oms(False)
        o.carried_residual_base = lambda exclude=None: Decimal("0")
        plan = o.execute(_ft_opportunity("opp-c"), _ft_books(), maker_venue="BYBIT")
        self.assertNotEqual(plan.terminal_outcome, "REJECTED")
        self.assertIsNotNone(o.lot_residual_alarm)


class CancelOnDisconnectTests(unittest.TestCase):
    """15 Oct item 1 (owner 3 Dec: "Yes, build it that way"): cancel on disconnect, three venues, OFF by default (profile oms.cancel_on_disconnect absent everywhere).
    Binance USD-M countdownCancelAll (per symbol, re-armed as a heartbeat), Bybit DCP (account level, institutional accounts only per Bybit's docs: refused unless the
    profile declares bybit_account_dcp), OKX cancel-all-after (UNVERIFIED: its docs page could not be read; a demo drill confirms it). SYNTHETIC venue answers."""

    PERP = "SOL-USDT-PERP"

    def test_profile_block_is_validated_and_absent_means_off(self):
        from crypto_stat_arb.config import cancel_on_disconnect_from_profile
        self.assertIsNone(cancel_on_disconnect_from_profile({"oms": {}}))
        ok = cancel_on_disconnect_from_profile({"oms": {"cancel_on_disconnect": {"window_s": 60, "refresh_s": 15, "venues": ["BINANCE", "OKX"]}}})
        self.assertEqual((ok["window_s"], ok["refresh_s"], ok["venues"]), (60.0, 15.0, ("BINANCE", "OKX")))
        self.assertIn("UNVERIFIED", ok["labels"]["OKX"])
        for bad in ({"window_s": 60, "refresh_s": 15, "venues": ["BYBIT"]},                       # Bybit DCP: institutional only, must be declared
                    {"window_s": 60, "refresh_s": 30, "venues": ["BINANCE"]},                     # fewer than three re-arms inside the window
                    {"window_s": 60, "refresh_s": 15, "venues": ["BINANCE"], "x": 1},
                    {"window_s": 2, "refresh_s": 0.5, "venues": ["BYBIT"], "bybit_account_dcp": True},   # below Bybit's 3 s
                    {"window_s": 600, "refresh_s": 60, "venues": ["OKX"]},
                    {"window_s": 60, "refresh_s": 15, "venues": ["KRAKEN"]}):
            with self.assertRaises(ValueError, msg=str(bad)):
                cancel_on_disconnect_from_profile({"oms": {"cancel_on_disconnect": bad}})
        by = cancel_on_disconnect_from_profile({"oms": {"cancel_on_disconnect": {"window_s": 30, "refresh_s": 10, "venues": ["BYBIT"], "bybit_account_dcp": True}}})
        self.assertIn("dcp", by["labels"]["BYBIT"])

    def _adapter(self, transport, secret):
        from crypto_stat_arb.testnet import TestnetVenueAdapter
        return TestnetVenueAdapter(transport.venue, lambda req: transport(req, secret))

    def test_binance_arms_its_countdown_per_symbol_in_milliseconds(self):
        from urllib.parse import parse_qs, urlparse
        from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        http = FakeHttp([(200, {"symbol": "SOLUSDT", "countdownTime": "60000"}), (400, {"code": -1102, "msg": "bad"})])
        a = self._adapter(BinanceFuturesTestnetTransport(symbols={self.PERP: "SOLUSDT"}, http=http, clock_ms=lambda: 1_700_000_000_000), SECRET)
        row = a.arm_cancel_on_disconnect(self.PERP, 60.0)
        method, url, _h, _b = http.calls[0]
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        self.assertEqual((method, urlparse(url).path, q["symbol"], q["countdownTime"]), ("POST", "/fapi/v1/countdownCancelAll", "SOLUSDT", "60000"))
        self.assertEqual((row["event_type"], row["window_s"], row["scope"]), ("CANCEL_ALL_AFTER_ARMED", 60.0, "symbol"))
        with self.assertRaises(ConnectionError):
            a.arm_cancel_on_disconnect(self.PERP, 60.0)

    def test_bybit_sets_dcp_for_derivatives_in_seconds(self):
        import json as _json
        from crypto_stat_arb.testnet import BybitV5LinearTestnetTransport
        from test_forward_testnet_calibration import FakeHttp, SECRET
        http = FakeHttp([(200, {"retCode": 0, "retMsg": "success"}), (200, {"retCode": 10001, "retMsg": "not permitted"})])
        a = self._adapter(BybitV5LinearTestnetTransport(symbols={self.PERP: "SOLUSDT"}, http=http, clock_ms=lambda: 1_700_000_000_000), SECRET)
        row = a.arm_cancel_on_disconnect(self.PERP, 30.0)
        method, url, _h, body = http.calls[0]
        self.assertEqual((method, url.split("?")[0].endswith("/v5/order/disconnected-cancel-all")), ("POST", True))
        self.assertEqual(_json.loads(body), {"timeWindow": 30, "product": "DERIVATIVES"})
        self.assertEqual(row["scope"], "account (DERIVATIVES)")
        with self.assertRaises(ConnectionError):
            a.arm_cancel_on_disconnect(self.PERP, 30.0)

    def test_okx_sets_cancel_all_after_in_seconds(self):
        from crypto_stat_arb.testnet import OkxV5SwapDemoTransport
        from test_okx_demo_k3 import FakeOkx, INSTR, NOW_MS, RULES, SECRET_MV, SYMBOL
        fake = FakeOkx({("POST", "/api/v5/trade/cancel-all-after"): [{"code": "0", "msg": "", "data": [{"triggerTime": "1800000060000", "ts": "1800000000000"}]}]})
        t = OkxV5SwapDemoTransport(symbols={INSTR: SYMBOL}, instruments=RULES, http=fake, clock_ms=lambda: NOW_MS, sleep=lambda s: None)
        row = self._adapter(t, SECRET_MV).arm_cancel_on_disconnect(INSTR, 60.0)
        self.assertEqual(fake.calls[0]["body"], {"timeOut": "60"})
        self.assertEqual((row["event_type"], row["venue_trigger_time"]), ("CANCEL_ALL_AFTER_ARMED", "1800000060000"))
        self.assertIn("UNVERIFIED", row["label"])

    def _session(self, adapters, clock, cod=None):
        from types import SimpleNamespace
        kills, rows = [], []
        oms = SimpleNamespace(activate_kill_switch=lambda **kw: kills.append(kw))
        cod = cod or {"window_s": 60.0, "refresh_s": 15.0, "venues": ("BINANCE", "OKX"), "labels": {}}
        return SimpleNamespace(cfg=SimpleNamespace(venues=("BINANCE", "OKX"), instrument_id=self.PERP), session=SimpleNamespace(oms=oms, risk=SimpleNamespace(kill_switch=False)),
                               cancel_on_disconnect=cod, _cod_adapters=adapters, clock_ns=clock, _write_row=rows.append, _cod_last_ok={}, _cod_next_ns=0,
                               _cod_tripped=set()), kills, rows

    def test_the_session_arms_at_start_re_arms_and_trips_the_kill_switch_when_the_window_passes(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        calls = []
        fail = {"OKX": False}
        def adapter(venue):
            def arm(iid, window):
                calls.append((venue, window))
                if fail[venue] if venue in fail else False:
                    raise ConnectionError("venue down")
                return {"event_type": "CANCEL_ALL_AFTER_ARMED", "venue": venue, "window_s": window}
            from types import SimpleNamespace
            return SimpleNamespace(arm_cancel_on_disconnect=arm)
        s, kills, rows = self._session({"BINANCE": adapter("BINANCE"), "OKX": adapter("OKX")}, lambda: 0)
        LivePaperSession._arm_cancel_on_disconnect(s, 1_000_000_000_000)
        self.assertEqual(calls, [("BINANCE", 60.0), ("OKX", 60.0)])
        self.assertEqual([r["record_type"] for r in rows], ["CANCEL_ON_DISCONNECT_ARMED", "CANCEL_ON_DISCONNECT_ARMED"])
        LivePaperSession._heartbeat_cancel_on_disconnect(s, 1_000_000_000_000 + 10_000_000_000)        # before the refresh: nothing sent
        self.assertEqual(len(calls), 2)
        LivePaperSession._heartbeat_cancel_on_disconnect(s, 1_000_000_000_000 + 15_000_000_000)        # re-armed on both
        self.assertEqual(len(calls), 4)
        fail["OKX"] = True
        t = 1_000_000_000_000 + 15_000_000_000
        for k in range(1, 5):                                                                      # OKX re-arms fail for 60 s
            LivePaperSession._heartbeat_cancel_on_disconnect(s, t + k * 15_000_000_000)
        self.assertEqual(len(kills), 1)                                                            # the window passed: OKX has cancelled our orders; state unknown
        self.assertTrue(kills[0]["keep_risk_reducing"])
        self.assertEqual(kills[0]["source"], "CANCEL_ON_DISCONNECT")
        self.assertIn("CANCEL_ON_DISCONNECT_REARM_FAILED", [r["record_type"] for r in rows])
        LivePaperSession._heartbeat_cancel_on_disconnect(s, t + 6 * 15_000_000_000)
        self.assertEqual(len(kills), 1)                                                            # latched per venue: no second kill

    def test_a_failed_arm_at_start_refuses_the_start(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        from types import SimpleNamespace
        def arm(iid, window):
            raise ConnectionError("no")
        s, kills, rows = self._session({"BINANCE": SimpleNamespace(arm_cancel_on_disconnect=arm), "OKX": SimpleNamespace(arm_cancel_on_disconnect=arm)}, lambda: 0)
        with self.assertRaises(ConnectionError):
            LivePaperSession._arm_cancel_on_disconnect(s, 1)

    def test_off_by_default_and_not_applicable_without_venue_adapters(self):
        from crypto_stat_arb.paper_live import LivePaperSession
        from types import SimpleNamespace
        off = SimpleNamespace(cancel_on_disconnect=None)
        LivePaperSession._arm_cancel_on_disconnect(off, 1)
        LivePaperSession._heartbeat_cancel_on_disconnect(off, 2)
        s, kills, rows = self._session(None, lambda: 0)
        LivePaperSession._arm_cancel_on_disconnect(s, 1)
        self.assertEqual(rows[-1]["record_type"], "CANCEL_ON_DISCONNECT_NOT_APPLICABLE")
        LivePaperSession._heartbeat_cancel_on_disconnect(s, 10**15)
        self.assertEqual(kills, [])


class PersistentHttpTests(unittest.TestCase):
    """15 Oct item 2: one kept-alive connection per venue host (oms.persistent_http, OFF). A local plain-HTTP server counts connections. A GET that fails on a reused
    connection is retried ONCE on a fresh one; a POST is never resent (the venue may have applied it): it raises ConnectionError and the order is settled by a query."""

    def _server(self, close_after_each=False):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        stats = {"connections": 0, "requests": [], "close_after_each": close_after_each}

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def setup(self):
                stats["connections"] += 1
                super().setup()
            def _answer(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                stats["requests"].append((self.command, self.path, body))
                out = b'{"ok": true}'
                self.send_response(200 if self.path != "/err" else 400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                if stats["close_after_each"]:
                    self.close_connection = True             # no "Connection: close" header: the client believes the connection is still open
            do_GET = do_POST = _answer
            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}", stats

    def test_requests_reuse_one_connection_and_errors_come_back_as_status(self):
        from crypto_stat_arb.testnet import PersistentHttp
        base, stats = self._server()
        http = PersistentHttp()
        for path in ("/a", "/b", "/c"):
            self.assertEqual(http("GET", base + path, {}, None, 5.0), (200, '{"ok": true}'))
        self.assertEqual(http("POST", base + "/err", {"Content-Type": "application/json"}, b"{}", 5.0)[0], 400)
        self.assertEqual(stats["connections"], 1)
        self.assertEqual(http.stats()["connections_opened"], 1)
        self.assertEqual(http.stats()["requests"], 4)

    def test_a_get_on_a_dropped_connection_is_retried_once_and_a_post_is_never_resent(self):
        import time as _t
        from crypto_stat_arb.testnet import PersistentHttp
        base, stats = self._server(close_after_each=True)
        http = PersistentHttp()
        self.assertEqual(http("GET", base + "/a", {}, None, 5.0)[0], 200)
        _t.sleep(0.05)
        self.assertEqual(http("GET", base + "/b", {}, None, 5.0)[0], 200)                 # the reused connection was dropped by the server: one retry on a fresh one
        self.assertGreaterEqual(http.stats()["get_retries"], 1)
        posts_before = sum(1 for m, *_ in stats["requests"] if m == "POST")
        _t.sleep(0.05)
        with self.assertRaises(ConnectionError):
            http("POST", base + "/order", {"Content-Type": "application/json"}, b'{"x": 1}', 5.0)
        self.assertEqual(sum(1 for m, *_ in stats["requests"] if m == "POST"), posts_before)   # not resent
        self.assertEqual(http.stats()["post_not_resent"], 1)

    def test_the_profile_key_is_off_by_default_and_selects_the_persistent_http(self):
        from crypto_stat_arb.config import persistent_http_from_profile
        self.assertFalse(persistent_http_from_profile({"oms": {}}))
        self.assertTrue(persistent_http_from_profile({"oms": {"persistent_http": True}}))
        with self.assertRaises(ValueError):
            persistent_http_from_profile({"oms": {"persistent_http": "yes"}})


class ReplayRestartStep24(unittest.TestCase):
    """Step 2.4 (owner 10 Dec: "yes build 13a and 2.4 as proposed"): the simulated venue's own account for a restart inside a replay, and the --restart-at setting."""

    @staticmethod
    def _cb(oid, kind, cum, avg, ts, venue="BYBIT"):
        return ExecutionCallback(schema_version="1", callback_id=f"{oid}-{cum}-{ts}", request_id="r", order_id=oid, parent_opportunity_id="", parent_order_id="", venue=venue,
                                 instrument_id="SOL", event_type=kind, event_ts_ns=ts, cumulative_filled_quantity=Decimal(cum), average_price=Decimal(avg))

    def test_the_venue_keeps_one_execution_per_fill_increase_priced_from_the_two_averages(self):
        """By hand: 1 @ 100, then the cumulative reaches 3 at an average of 101: the second execution is 2 at (3 x 101 - 1 x 100) / 2 = 101.5. A report with no new fill adds none."""
        from crypto_stat_arb.execution import DeterministicVenueAdapter
        a = DeterministicVenueAdapter("BYBIT")
        a._remember((self._cb("A", ExecutionEventType.ACKNOWLEDGED, "0", "0", 1),))
        a._remember((self._cb("A", ExecutionEventType.PARTIAL, "1", "100", 2),))
        a._remember((self._cb("A", ExecutionEventType.PARTIAL, "1", "100", 3),))
        a._remember((self._cb("A", ExecutionEventType.FILLED, "3", "101", 4),))
        self.assertEqual(a.executions, [("A", Decimal("1"), Decimal("100"), 2, 1), ("A", Decimal("2"), Decimal("101.5"), 4, 2)])

    def test_account_snapshot_orders_since_or_open_executions_since_and_the_all_time_position(self):
        """By hand, since 8: A (buy, filled 3 by ts 10) is listed and its executions at 9 and 10; B (sell, 2 filled at ts 5, still PARTIAL) is listed because it is open, its execution at 5 is not;
        C (buy, cancelled unfilled at 1) is not listed. The position counts every fill: +3 - 2 = +1."""
        from crypto_stat_arb.execution import DeterministicVenueAdapter
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter
        a = DeterministicVenueAdapter("BYBIT")
        a.order_meta = {"A": (Side.BUY, "SOL"), "B": (Side.SELL, "SOL"), "C": (Side.BUY, "SOL")}
        a._remember((self._cb("C", ExecutionEventType.CANCELLED, "0", "0", 1),))
        a._remember((self._cb("B", ExecutionEventType.PARTIAL, "2", "99", 5),))
        a._remember((self._cb("A", ExecutionEventType.PARTIAL, "1", "100", 9),))
        a._remember((self._cb("A", ExecutionEventType.FILLED, "3", "100", 10),))
        snap = QueueAwareVenueAdapter.account_snapshot(a, 8)
        self.assertEqual(sorted((o.order_id, o.state, o.filled_quantity) for o in snap.orders), [("A", OrderState.FILLED, Decimal("3")), ("B", OrderState.PARTIAL, Decimal("2"))])
        self.assertEqual([(e.execution_id, e.quantity, e.price) for e in snap.executions], [("A:2", Decimal("1"), Decimal("100")), ("A:3", Decimal("2"), Decimal("100"))])     # numbered in the venue's order: B's fill is 1
        self.assertEqual(snap.positions, {"SOL": Decimal("1")})
        a.order_meta.pop("B")
        with self.assertRaisesRegex(ValueError, "no recorded side"):
            QueueAwareVenueAdapter.account_snapshot(a, 8)

    def test_restart_at_setting(self):
        from new_backtest.session_replay import parse_restart_at
        self.assertIsNone(parse_restart_at(None))
        self.assertIsNone(parse_restart_at(""))
        self.assertEqual(parse_restart_at("never"), ("never", 0))
        self.assertEqual(parse_restart_at("fill_before_hedge:5"), ("fill_before_hedge", 5))
        for bad in ("after_send", "after_send:0", "after_send:x", "kill:1", "before_send:-1"):
            with self.assertRaises(ValueError):
                parse_restart_at(bad)


class ReplayRestartDriverStep24(unittest.TestCase):
    """Step 2.4: the kill and restart inside a replay, on the synthetic stream of test_session_replay (one maker fill of 1.0 at t = 3 s, v1_9, size 1). Uninterrupted: +1.0 / -1.0, one hedge."""

    def _run(self, arm, oms=None):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_session_replay import SLICES, stream
        if not SLICES.is_dir():
            self.skipTest("March slices not available (the profile needs a data root)")
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        if oms:                                                       # restart fixes (10 Dec): the switches, as --set gives them
            profile = dict(profile, oms={**(profile.get("oms") or {}), **oms})
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_r24")
        cfg.arb.max_position_base = 1.0
        cfg.arb.participation_max = 0.0
        d = tempfile.mkdtemp()
        kw = {"restart_at": arm, "restart_store": Path(d) / "plans.sqlite"} if arm else {}
        replay = SessionReplay(cfg, profile, stream=stream(), **kw)
        return replay, replay.run()

    def _recovered(self, arm):
        replay, res = self._run(arm)
        r = replay.restart_report
        o = r["outcome"]
        self.assertEqual(res["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})          # the uninterrupted run's positions
        self.assertEqual(o["duplicate_order_ids_sent"], [])
        self.assertEqual(o["orders_whose_booked_fill_differs_from_the_venue"], {})
        self.assertEqual(o["ledger_positions_after_restart"], o["venue_positions"])
        (plan,) = o["recovered_plans_at_end"].values()
        self.assertEqual((plan["state"], plan["hedge_orders"], plan["hedge_filled"], plan["maker_filled"]), ("CLOSED", 1, "1.0", "1.0"))        # the hedge sent exactly once
        self.assertTrue(o["gate_open_at_end"])
        self.assertEqual(o["venue_orders_open_at_end"], {})
        self.assertEqual(len(replay.dead_sessions), 1)
        return r

    def test_uninterrupted(self):
        replay, res = self._run(None)
        self.assertEqual(res["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"})
        self.assertIsNone(replay.restart_report)

    def test_fill_before_hedge_the_new_process_books_the_fill_once_and_hedges_once(self):
        r = self._recovered("fill_before_hedge:1")
        self.assertGreaterEqual(r["reports_not_delivered"], 1)
        self.assertEqual(list(r["open_plans_recovered"].values()), ["ACKNOWLEDGED"])     # the store had the maker order acknowledged; the fill came from the venue's account

    def test_after_send_the_answer_was_waiting_and_is_recovered_from_the_venue(self):
        r = self._recovered("after_send:1")
        self.assertTrue(r["killed_order_answer_was_waiting"])
        self.assertEqual(list(r["open_plans_recovered"].values()), ["DISPATCHED"])

    def test_before_send_switch_off_the_order_the_venue_never_saw_keeps_new_risk_held(self):
        """FINDING 3 (10 Dec) with oms.restart_never_placed_after_s absent (every profile): the store has the order DISPATCHED, the venue never saw it. The reconciliation reports plan_unreconciled
        and new risk stays held to the end of the run, although the plan itself is closed. Off = today's behaviour, unchanged."""
        replay, res = self._run("before_send:1")
        o = replay.restart_report["outcome"]
        self.assertEqual(res["positions"], {})
        self.assertFalse(o["gate_open_at_end"])
        self.assertEqual(list(o["problems_at_end"]), ["BYBIT"])
        self.assertTrue(o["problems_at_end"]["BYBIT"][0].startswith("plan_unreconciled:"))
        self.assertEqual([p["state"] for p in o["recovered_plans_at_end"].values()], ["CLOSED"])
        self.assertEqual([e for e in replay.session.ledger.events if e["event_type"].startswith(("RESTART_ORDER_", "RESTART_PARENT_"))], [])

    def test_before_send_fixed_the_order_the_venue_never_saw_is_never_placed_after_the_wait_and_the_gate_opens(self):
        """Restart fix 3 (owner 10 Dec), oms.restart_never_placed_after_s 2: the order is queried no earlier than its send time + 2 s; the venue does not know it: RESTART_ORDER_NEVER_PLACED
        (terminal, zero fill), the plan leaves the restart gate, no problem is left and the gate is open at the end. Fills booked once and positions = the venue's, as in every arm."""
        replay, res = self._run("before_send:1", oms={"restart_never_placed_after_s": 2.0})
        o = replay.restart_report["outcome"]
        rows = [e for e in replay.session.ledger.events if e["event_type"] == "RESTART_ORDER_NEVER_PLACED"]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["order_state"], r["filled"], r["plan_state"], r["plan_left_restart_gate"], r["via"]), ("REJECTED", "0", "CLOSED", True, "venue_query"))
        self.assertGreaterEqual(r["ts_ns"], r["sent_ts_ns"] + 2_000_000_000)                   # not before the wait
        self.assertEqual(r["wait_ns"], 2_000_000_000)
        self.assertTrue(o["gate_open_at_end"])
        self.assertEqual(o["problems_at_end"], {})
        self.assertEqual(o["duplicate_order_ids_sent"], [])
        self.assertEqual(o["orders_whose_booked_fill_differs_from_the_venue"], {})
        self.assertEqual(o["ledger_positions_after_restart"], o["venue_positions"])

    def test_after_send_and_fill_before_hedge_with_both_switches_on_hold_every_invariant(self):
        """Restart fixes 2 and 3 on: the after_send and fill_before_hedge arms keep every invariant of the uninterrupted run (booked once, hedged once, positions, gate open, nothing resting)."""
        for arm in ("after_send:1", "fill_before_hedge:1"):
            replay, res = self._run(arm, oms={"restart_adopt_resting_orders": True, "restart_never_placed_after_s": 2.0})
            o = replay.restart_report["outcome"]
            self.assertEqual(res["positions"], {"BYBIT:SOL-USDT-PERP": "1.0", "BINANCE:SOL-USDT-PERP": "-1.0"}, arm)
            self.assertEqual((o["duplicate_order_ids_sent"], o["orders_whose_booked_fill_differs_from_the_venue"], o["venue_orders_open_at_end"]), ([], {}, {}), arm)
            self.assertEqual(o["ledger_positions_after_restart"], o["venue_positions"], arm)
            self.assertTrue(o["gate_open_at_end"], arm)

    def test_a_run_with_restart_needs_an_empty_store(self):
        d = Path(tempfile.mkdtemp()) / "plans.sqlite"
        d.write_text("")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_session_replay import SLICES, stream
        if not SLICES.is_dir():
            self.skipTest("March slices not available")
        from new_backtest.profiles import apply_profile, load_profile
        from new_backtest.session_replay import SessionReplay
        profile = load_profile("perp_perp_maker_taker_v1_9")
        cfg = apply_profile(profile, dataset="mar2024", data_root=str(SLICES), pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/x_r24")
        with self.assertRaisesRegex(ValueError, "exists already"):
            SessionReplay(cfg, profile, stream=stream(), restart_at="after_send:1", restart_store=d)


class _RestartAccountVenue:
    """Restart fixes (10 Dec): a venue after the restart. SUBMITs are counted (and acknowledged), cancels answered; a status query answers from `known` (order id -> VenueOrderStatus), else
    "order unknown to venue"; the account snapshot lists `orders` (VenueOrderSnapshot)."""
    def __init__(self, venue, orders=(), known=None):
        self.venue, self.orders, self.known = venue, tuple(orders), dict(known or {})
        self.submits, self.cancels, self.queries = [], [], []

    def handle(self, req, book):
        if req.action == OrderAction.CANCEL:
            self.cancels.append(req.target_order_id or req.order_id)
            return (_cb(req, ExecutionEventType.CANCELLED),)
        self.submits.append(req)
        return (_cb(req, ExecutionEventType.ACKNOWLEDGED),)

    def query_order(self, order_id):
        from crypto_stat_arb.execution import VenueOrderStatus
        self.queries.append(order_id)
        return self.known.get(order_id) or VenueOrderStatus(order_id=order_id, venue=self.venue, instrument_id="", state=None, reason="order unknown to venue")

    def account_snapshot(self, since_ns):
        from crypto_stat_arb.plan_store import VenueAccountSnapshot
        return VenueAccountSnapshot(self.venue, self.orders, (), {})


class RestartFixes10Dec(unittest.TestCase):
    """Restart fixes (owner 10 Dec, "fix the three restart defects"; findings 2 and 3 of Step 2.4, each behind its own switch, absent = off). Scripted venues, by hand.
    Fix 2, oms.restart_adopt_resting_orders: a recovered post-only order the venue still holds keeps the resting life the first process gave it, from its ORIGINAL acknowledgement.
    Fix 3, oms.restart_never_placed_after_s: a recovered order never acknowledged and unknown to the venue after its send time + the wait is never placed; its plan leaves the restart gate."""

    def _first(self, plan_path, maker_venue, strategy_id="strategy-1", oid="opp-restart", lifetime_ns=None):
        from dataclasses import replace as dc_replace
        inst, store = _ft_instruments(), ParentPlanStore(plan_path)
        oms = OMS(inst, risk(), Ledger(), plan_store=store, router=StrategyDirectedRouter(inst, adapters={"BYBIT": maker_venue, "BINANCE": ScriptedVenue("BINANCE", ["fill"], price="60000")}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
        oms.order_lifetime_ns = lifetime_ns
        plan = oms.execute(dc_replace(_ft_opportunity(oid), strategy_id=strategy_id), _ft_books(), maker_venue="BYBIT")
        maker = plan.children[0]
        sent = next(int(r["event_ts_ns"]) for r in maker.state_updates if r["state"] == "SENT")
        store.close()
        return plan.parent_id, maker, sent

    def _restart(self, plan_path, bybit, *, adopt=False, wait_s=None, lifetime_ns=None, parent_life_ns=None):
        from crypto_stat_arb.execution import OrderTimeoutPolicy
        inst, store = _ft_instruments(), ParentPlanStore(plan_path)
        policy = OrderTimeoutPolicy(restart_adopt_resting_orders=adopt, restart_never_placed_after_ns=None if wait_s is None else int(wait_s * 1e9))
        oms = OMS(inst, risk(), Ledger(), plan_store=store, router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit, "BINANCE": ScriptedVenue("BINANCE", ["fill"], price="60000")}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1), order_timeout_policy=policy)
        oms.order_lifetime_ns, oms.parent_child_lifetime_ns = lifetime_ns, parent_life_ns
        oms.hold_new_risk_until_restart_reconciled()                  # what the replay driver and paper do, before the venue's account is read
        return oms, store

    @staticmethod
    def _rows(oms, kind):
        return [e for e in oms.ledger.events if e["event_type"] == kind]

    @staticmethod
    def _accounts(bybit):
        from crypto_stat_arb.plan_store import VenueAccountSnapshot
        return {"BYBIT": bybit, "BINANCE": ScriptedAccount(VenueAccountSnapshot("BINANCE", (), (), {}))}

    def _gate_open(self, oms):
        return not (oms._restart_unreconciled or oms._restart_account_problems)

    # -- fix 3 -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
    def test_fix3_a_dispatched_order_unknown_to_the_venue_is_never_placed_after_the_wait_and_the_gate_opens(self):
        """By hand: sent at S; wait 2 s. A tick at S + 1.9 s (paper runs ticks before the reconciliation) asks nothing. The reconciliation at S + 0.5 s ... S + 1.9 s finds no trace: the plan is
        unreconciled and a new package is held. At S + 2 s the recovery's query asks; unknown to the venue: REJECTED with zero fill, RESTART_ORDER_NEVER_PLACED, the plan closed and out of the
        gate, no problem left, the gate open: the next package goes out."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            pid, maker, sent = self._first(path, _SilentMakerVenue("BYBIT"))
            bybit = _RestartAccountVenue("BYBIT")
            oms, store = self._restart(path, bybit, wait_s=2.0)
            self.assertEqual([r["due_ns"] for r in self._rows(oms, "RESTART_ORDER_RECHECK_SET")], [sent + 2_000 * MS])
            oms.advance_time(sent + 1_900 * MS, _ft_books())
            self.assertEqual(bybit.queries, [])                                               # inside the wait: nothing asked, nothing decided
            report = oms.reconcile_account_after_restart(self._accounts(bybit), sent + 1_900 * MS, books=_ft_books())
            self.assertEqual(report["problems"], {"BYBIT": [f"plan_unreconciled:{pid}"]})
            self.assertFalse(report["gate_open"])
            oms.execute(_ft_opportunity("opp-held"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(bybit.submits, [])                                               # held while the order may still land
            oms.advance_time(sent + 2_000 * MS, _ft_books())
            self.assertEqual(bybit.queries, [maker.order_id])
            (row,) = self._rows(oms, "RESTART_ORDER_NEVER_PLACED")
            self.assertEqual((row["order_id"], row["order_state"], row["filled"], row["plan_state"], row["plan_left_restart_gate"], row["gate_open"]),
                             (maker.order_id, "REJECTED", "0", "CLOSED", True, True))
            self.assertEqual((row["sent_ts_ns"], row["sent_basis"], row["wait_ns"]), (sent, "send_time", 2_000 * MS))
            self.assertEqual(oms.plans[pid].state, PlanState.CLOSED)
            self.assertEqual((oms._restart_unreconciled, oms._restart_account_problems), (set(), {}))
            oms.execute(_ft_opportunity("opp-after"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(len(bybit.submits), 1)                                           # the gate is open: new risk goes out
            store.close()

    def test_fix3_a_tick_before_the_reconciliation_after_the_wait_settles_the_plan_and_the_gate_opens_at_the_reconciliation(self):
        """The order paper takes (ticks run before _reconcile_after_restart): restart at S + 10 s, so send time + 2 s is already past. The first tick queries the order before the venue's account
        is read: unknown, RESTART_ORDER_NEVER_PLACED, the plan closed and out of the gate. The reconciliation then finds nothing open: the gate opens and new risk goes out."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            pid, maker, sent = self._first(path, _SilentMakerVenue("BYBIT"))
            bybit = _RestartAccountVenue("BYBIT")
            oms, store = self._restart(path, bybit, wait_s=2.0)
            oms.advance_time(sent + 10_000 * MS, _ft_books())                                    # the first tick, before any reconciliation
            self.assertEqual(bybit.queries, [maker.order_id])
            (row,) = self._rows(oms, "RESTART_ORDER_NEVER_PLACED")
            self.assertEqual((row["plan_state"], row["plan_left_restart_gate"], row["gate_open"]), ("CLOSED", True, False))     # still closed: the reconciliation has not run
            self.assertEqual(oms.plans[pid].state, PlanState.CLOSED)
            report = oms.reconcile_account_after_restart(self._accounts(bybit), sent + 10_100 * MS, books=_ft_books())
            self.assertTrue(report["gate_open"], report)
            oms.execute(_ft_opportunity("opp-after"), _ft_books(), maker_venue="BYBIT")
            self.assertEqual(len(bybit.submits), 1)
            store.close()

    def test_fix3_an_order_the_venue_lists_before_the_wait_is_not_marked_never_placed(self):
        """By hand: the reconciliation at S + 0.5 s finds the order resting at the venue (ACKNOWLEDGED, exchange id v-1): RESTART_ORDER_SEEN_AT_VENUE, the plan reconciled live, the gate open.
        The query at S + 2 s finds it resting too. No RESTART_ORDER_NEVER_PLACED; the order stays ACKNOWLEDGED."""
        from crypto_stat_arb.execution import VenueOrderStatus
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            pid, maker, sent = self._first(path, _SilentMakerVenue("BYBIT"))
            snap = VenueOrderSnapshot(order_id=maker.order_id, venue="BYBIT", instrument_id=INSTR_FT, state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"),
                                      average_price=Decimal("0"), venue_order_id="v-1", observed_ts_ns=sent + 3 * MS)
            bybit = _RestartAccountVenue("BYBIT", orders=(snap,), known={maker.order_id: VenueOrderStatus(order_id=maker.order_id, venue="BYBIT", instrument_id=INSTR_FT,
                                                                                                         state=ExecutionEventType.ACKNOWLEDGED, venue_order_id="v-1")})
            oms, store = self._restart(path, bybit, wait_s=2.0)
            report = oms.reconcile_account_after_restart(self._accounts(bybit), sent + 500 * MS, books=_ft_books())
            self.assertTrue(report["gate_open"], report)
            (seen,) = self._rows(oms, "RESTART_ORDER_SEEN_AT_VENUE")
            self.assertEqual((seen["order_id"], seen["via"]), (maker.order_id, "account_snapshot"))
            oms.advance_time(sent + 3_000 * MS, _ft_books())
            self.assertEqual(self._rows(oms, "RESTART_ORDER_NEVER_PLACED"), [])
            self.assertEqual(oms.plans[pid].children[0].state, OrderState.ACKNOWLEDGED)
            store.close()

    def test_fix3_off_today_the_order_is_queried_at_once_and_the_plan_stays_in_the_gate(self):
        """Switch absent (every profile): the recovery queries the order at once (no wait), the plan closes before the reconciliation, and it never leaves the restart gate (today's finding 3)."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            pid, maker, sent = self._first(path, _SilentMakerVenue("BYBIT"))
            bybit = _RestartAccountVenue("BYBIT")
            oms, store = self._restart(path, bybit)
            oms.advance_time(sent + 100 * MS, _ft_books())
            self.assertEqual(bybit.queries, [maker.order_id])
            oms.reconcile_account_after_restart(self._accounts(bybit), sent + 200 * MS, books=_ft_books())
            self.assertEqual(oms.plans[pid].state, PlanState.CLOSED)
            self.assertFalse(self._gate_open(oms))
            self.assertEqual([e for e in oms.ledger.events if e["event_type"].startswith("RESTART_ORDER_")], [])
            store.close()

    # -- fix 2 -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------
    def _resting(self, maker, ts):
        return VenueOrderSnapshot(order_id=maker.order_id, venue="BYBIT", instrument_id=INSTR_FT, state=OrderState.ACKNOWLEDGED, filled_quantity=Decimal("0"),
                                  average_price=Decimal("0"), venue_order_id="v-1", observed_ts_ns=ts)

    def test_fix2_a_recovered_resting_order_is_cancelled_when_its_original_life_ends(self):
        """By hand: life 10 s, acknowledged at A by the first process. Restart at A + 3 s, the venue still holds it: adopted, deadline A + 10 s (basis first_process_ack). At A + 9.9 s nothing;
        at A + 10 s ORDER_LIFETIME_EXPIRED and one cancel to the venue."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            pid, maker, sent = self._first(path, ScriptedVenue("BYBIT", ["ack"], price="60060"), lifetime_ns=10_000 * MS)
            ack = next(int(r["event_ts_ns"]) for r in maker.state_updates if r["state"] == "ACKNOWLEDGED")
            bybit = _RestartAccountVenue("BYBIT", orders=(self._resting(maker, ack),))
            oms, store = self._restart(path, bybit, adopt=True, lifetime_ns=10_000 * MS)
            oms.reconcile_account_after_restart(self._accounts(bybit), ack + 3_000 * MS, books=_ft_books())
            (row,) = self._rows(oms, "RESTART_ORDER_ADOPTED")
            self.assertEqual((row["order_id"], row["t0_ns"], row["t0_basis"], row["lifetime_ns"], row["deadline_ns"], row["action"], row["parent_child"]),
                             (maker.order_id, ack, "first_process_ack", 10_000 * MS, ack + 10_000 * MS, "rests_until_deadline", False))
            oms.advance_time(ack + 9_900 * MS, _ft_books())
            self.assertEqual(bybit.cancels, [])
            oms.advance_time(ack + 10_000 * MS, _ft_books())
            self.assertEqual(bybit.cancels, [maker.order_id])
            (exp,) = self._rows(oms, "ORDER_LIFETIME_EXPIRED")
            self.assertEqual(exp["ts_ns"], ack + 10_000 * MS)
            store.close()

    def test_fix2_a_life_already_over_is_cancelled_at_the_restart_never_before_it(self):
        """By hand: life 10 s, restart at A + 12 s: action cancel_at_restart, the cancel goes out at the restart time (A + 12 s), not at A + 10 s."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            pid, maker, sent = self._first(path, ScriptedVenue("BYBIT", ["ack"], price="60060"), lifetime_ns=10_000 * MS)
            ack = next(int(r["event_ts_ns"]) for r in maker.state_updates if r["state"] == "ACKNOWLEDGED")
            bybit = _RestartAccountVenue("BYBIT", orders=(self._resting(maker, ack),))
            oms, store = self._restart(path, bybit, adopt=True, lifetime_ns=10_000 * MS)
            now = ack + 12_000 * MS
            oms.reconcile_account_after_restart(self._accounts(bybit), now, books=_ft_books())
            (row,) = self._rows(oms, "RESTART_ORDER_ADOPTED")
            self.assertEqual((row["deadline_ns"], row["action"]), (ack + 10_000 * MS, "cancel_at_restart: its life was over"))
            oms.advance_time(now, _ft_books())
            self.assertEqual(bybit.cancels, [maker.order_id])
            self.assertEqual(self._rows(oms, "ORDER_LIFETIME_EXPIRED")[0]["ts_ns"], now)
            store.close()

    def test_fix2_a_recovered_parent_child_is_a_parent_child_again_with_the_parent_childs_life(self):
        """By hand: a plan of strategy sor_parent (opportunity sor-sig0-P1-slice1-send1); parent child life 150 s, other orders 10 s. After the hold it is under parent order sig0-P1 again
        (RESTART_PARENT_PLANS_RESTORED) and is adopted with 150 s: deadline A + 150 s. Switch off: nothing is restored."""
        for adopt in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "oms.sqlite"
                pid, maker, sent = self._first(path, ScriptedVenue("BYBIT", ["ack"], price="60060"), strategy_id="sor_parent", oid="sor-sig0-P1-slice1-send1", lifetime_ns=10_000 * MS)
                ack = next(int(r["event_ts_ns"]) for r in maker.state_updates if r["state"] == "ACKNOWLEDGED")
                bybit = _RestartAccountVenue("BYBIT", orders=(self._resting(maker, ack),))
                oms, store = self._restart(path, bybit, adopt=adopt, lifetime_ns=10_000 * MS, parent_life_ns=150_000 * MS)
                if not adopt:
                    self.assertEqual((oms.parent_of_plan, self._rows(oms, "RESTART_PARENT_PLANS_RESTORED")), ({}, []))
                    store.close()
                    continue
                self.assertEqual(oms.parent_of_plan, {pid: "sig0-P1"})
                self.assertEqual(self._rows(oms, "RESTART_PARENT_PLANS_RESTORED")[0]["parent_orders"], ["sig0-P1"])
                oms.reconcile_account_after_restart(self._accounts(bybit), ack + 3_000 * MS, books=_ft_books())
                (row,) = self._rows(oms, "RESTART_ORDER_ADOPTED")
                self.assertEqual((row["lifetime_ns"], row["deadline_ns"], row["parent_child"]), (150_000 * MS, ack + 150_000 * MS, True))
                oms.advance_time(ack + 149_000 * MS, _ft_books())
                self.assertEqual(bybit.cancels, [])
                oms.advance_time(ack + 150_000 * MS, _ft_books())
                self.assertEqual(bybit.cancels, [maker.order_id])
                store.close()

    # -- the switches ------------------------------------------------------------------------------------------------------------------------------------------------------------------------
    def test_the_switches_reach_the_policy_only_when_set_and_are_registered(self):
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.config_schema import unknown_keys
        from new_backtest.profiles import SWITCHES, load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            self.assertFalse({"restart_adopt_resting_orders", "restart_never_placed_after_ms"} & set(raw["oms"]["timeouts"]), name)       # absent in every profile: the core config unchanged
            pol = config_from_raw(raw)[0].order_timeout_policy
            self.assertEqual((pol.restart_adopt_resting_orders, pol.restart_never_placed_after_ns), (False, None), name)
        prof = load_profile("perp_perp_maker_taker_v1_22")
        raw, _ = raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), "restart_adopt_resting_orders": True, "restart_never_placed_after_s": 2.5}), **kw)
        self.assertEqual([k for k in unknown_keys(raw) if "restart_" in k], [])
        self.assertEqual((raw["oms"]["timeouts"]["restart_adopt_resting_orders"], raw["oms"]["timeouts"]["restart_never_placed_after_ms"]), (True, 2500))
        pol = config_from_raw(raw)[0].order_timeout_policy
        self.assertEqual((pol.restart_adopt_resting_orders, pol.restart_never_placed_after_ns), (True, 2_500 * MS))
        for bad in ({"restart_adopt_resting_orders": "yes"}, {"restart_never_placed_after_s": 0}, {"restart_never_placed_after_s": True}, {"restart_never_placed_after_s": -1}):
            with self.assertRaises(ValueError):
                raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), **bad}), **kw)
        keys = {s.key for s in SWITCHES}
        self.assertTrue({"oms.restart_adopt_resting_orders", "oms.restart_never_placed_after_s"} <= keys)


class ParentResumeAfterRestartTests(unittest.TestCase):
    """2.4 finding 1 fix (owner 10 Dec: "Parent over-execution", "Resume the parent"; switch sor.resume_after_restart, absent = off). A desk parent saved in the plan store's session_stops
    row is resumed after a restart under its own id, creation time, deadline and schedule; the quantity done is the restored plans' increment fills after the restart check (venue truth)."""

    BOOK = None

    @staticmethod
    def _obs():
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        obs = IntentObserver(ExecutionLayer(ExecutionConfig(risk_reservation="off"), instrument="SOLUSDT"))
        obs.parent_mode = True
        return obs

    @staticmethod
    def _fake(obs, store, recs, problems=None, state="waiting"):
        from types import SimpleNamespace
        D = Decimal
        bk = SimpleNamespace(bids={D("72.67"): D(1)}, asks={D("72.69"): D(1)}, best_bid=D("72.67"), best_ask=D("72.69"))
        return SimpleNamespace(
            _sor_parent_cfg={"side": "buy", "target_usd": 500_000.0, "purpose": "entry", "duration_s": 5400.0, "lookback_s": 1.0, "cost_band_bps": 50.0},
            intent_observer=obs, _sor_parent_state=state, _sor_first_ns=0, _sor_volume=1e9, _sor_parent_id="", _sor_amended=False, _sor_expiring_since=None,
            _sor_slice_k=0, _sor_sends=0, _sor_last_send_ns=0, _sor_resume=True, _sor_resume_pending=state == "waiting" and problems is not None, _sor_persisted={},
            _sor_algo={"name": "twap", "slices": 12, "maker_venue": "BYBIT", "hedge_venue": "BINANCE", "jitter_seed": 7},
            cfg=SimpleNamespace(venues=("BYBIT", "BINANCE"), instrument_id="SOL-USDT-PERP",
                                instruments=SimpleNamespace(get=lambda v, i: SimpleNamespace(quantity_step=D("0.1") if v == "BYBIT" else D("0.01")))),
            books={("BYBIT", "SOL-USDT-PERP"): bk, ("BINANCE", "SOL-USDT-PERP"): bk}, _sor_bracket_refusal=lambda venues, now: "",
            oms=SimpleNamespace(plan_store=store, save_stop=getattr(store, "save_stop", None), plans={}, _restart_account_problems=dict(problems or {}), parent_of_plan=obs.plan_parent),
            ledger=SimpleNamespace(record=lambda name, ts, **kw: recs.append((name, kw))))

    @staticmethod
    def _plan(opp_id, ts_ns, fills):
        """A restored plan: its opportunity id and time, and children (role, post_only, filled)."""
        from types import SimpleNamespace
        kids = [SimpleNamespace(order_id=f"{opp_id}-{i}", order_role=r, post_only=po, filled_quantity=Decimal(str(f)), state=OrderState.FILLED) for i, (r, po, f) in enumerate(fills)]
        return SimpleNamespace(parent_id="plan-" + opp_id, opportunity=SimpleNamespace(opportunity_id=opp_id, observed_ts_ns=ts_ns), children=kids, state=PlanState.CLOSED)

    def test_layer_record_and_resume_by_hand(self):
        """Parent buy 150 on BYBIT, hedged one for one on BINANCE, held at admission, priority 2, opened at 1 s, deadline 5000 s. Resumed in a NEW layer with 40 done: the same id
        sig0-P1, qty, creation time, deadline, purpose and algo; 40 filled (partially done); the hold is 150 - 40 = 110 on each leg; the next parent the new layer opens is sig0-P2."""
        import json
        from crypto_stat_arb.ems.intent import IntentState, Role
        obs = self._obs()
        p = obs.layer.open_intent(role=Role.PRIMARY, side="buy", qty=150.0, venues=("BYBIT",), worst_price=201.0, now=1.0, signal_id=0, deadline_ts=5000.0,
                                  sor={"is_parent": True, "purpose": "entry", "hedge_ratio": -1.0, "start_check": {"mid": 200.0}, "reserve_at_admission": True, "priority": 2,
                                       "hold_venues": {"maker": "BYBIT", "hedge": "BINANCE"}, "algo": {"name": "twap", "slices": 3}})
        rec = json.loads(json.dumps(obs.layer.parent_record(p.intent_id)))
        obs2 = self._obs()
        q = obs2.layer.resume_parent(rec, 40.0, now=10.0)
        self.assertEqual((q.intent_id, q.qty, q.created_ts, q.deadline_ts, q.purpose, q.algo, q.hedge_ratio), ("sig0-P1", 150.0, 1.0, 5000.0, "entry", {"name": "twap", "slices": 3}, -1.0))
        self.assertEqual((q.filled_qty, q.state), (40.0, IntentState.PARTIALLY_DONE))
        self.assertEqual(obs2.layer._parent_priority, {"sig0-P1": 2})
        self.assertEqual([(v["venue"], v["side"], v["held"]) for v in obs2.layer._parent_hold_view["sig0-P1"]], [("BYBIT", "buy", 110.0), ("BINANCE", "sell", 110.0)])
        nxt = obs2.layer.open_intent(role=Role.PRIMARY, side="buy", qty=10.0, venues=("BYBIT",), worst_price=201.0, now=11.0, signal_id=0, deadline_ts=5000.0,
                                     sor={"is_parent": True, "purpose": "entry", "start_check": {"mid": 200.0, "entry_min_usd": 0.0}})
        self.assertEqual(nxt.intent_id, "sig0-P2")
        done = self._obs().layer.resume_parent(rec, 150.0, now=10.0)
        self.assertEqual(done.state, IntentState.DONE)                                                # all done before the kill: nothing left to send

    def test_parent_saved_at_open_and_resumed_from_venue_fills_by_hand(self):
        """Process 1 opens the parent at 2 s: 500,000 / 72.68 = 6879.47 -> 6879.4 on 12 TWAP slices, deadline 5402 s; its row is saved (state open). Process 2 (new layer, same store)
        restores three plans: slice1-send1 (maker 30.0 filled, hedge 30.0), slice2-send2 (maker 12.5, hedge 12.5), and a plan of another strategy (maker 99). Done = 30.0 + 12.5 = 42.5
        (the hedges and the other plan do not count). Resumed at 500 s: same id, qty, deadline, schedule and start; sends 2, last slice 2, last send at 460 s; both plans map to the
        parent; no PARENT_OPENED in process 2."""
        from crypto_stat_arb.session import TradingSession
        with tempfile.TemporaryDirectory() as d:
            store = ParentPlanStore(Path(d) / "plans.sqlite")
            recs1, recs2 = [], []
            obs1 = self._obs()
            f1 = self._fake(obs1, store, recs1)
            f1._sor_resume_pending = False
            TradingSession._sor_step(f1, 2_000_000_000)
            row = store.load_stops()["sor_parent:"]
            self.assertEqual((row["active"], row["payload"]["state"], row["payload"]["layer"]["intent_id"]), (True, "open", "sig0-P1"))
            obs2 = self._obs()
            f2 = self._fake(obs2, store, recs2, problems={})
            pid = "sig0-P1"
            f2.oms.plans = {p.parent_id: p for p in (self._plan(f"sor-{pid}-slice1-send1", 3_000_000_000, [("PRIMARY", True, 30.0), ("HEDGE", False, 30.0)]),
                                                      self._plan(f"sor-{pid}-slice2-send2", 460_000_000_000, [("PRIMARY", True, 12.5), ("HEDGE", False, 12.5)]),
                                                      self._plan("arb-xyz", 470_000_000_000, [("PRIMARY", True, 99.0)]))}
            TradingSession._sor_resume_all(f2, 500_000_000_000)
            it1, it2 = obs1.layer.intents[pid], obs2.layer.intents[pid]
            self.assertEqual((f2._sor_parent_state, f2._sor_parent_id, f2._sor_resume_pending), ("open", pid, False))
            self.assertEqual((it2.qty, it2.created_ts, it2.deadline_ts, it2.filled_qty), (6879.4, 2.0, 5402.0, 42.5))
            self.assertEqual((it1.qty, it1.created_ts, it1.deadline_ts), (6879.4, 2.0, 5402.0))
            self.assertEqual([tuple(x) for x in obs2.schedule], [tuple(x) for x in obs1.schedule])
            self.assertEqual((obs2.schedule_t0, obs2.parent_order), (2.0, pid))
            self.assertEqual((f2._sor_sends, f2._sor_slice_k, f2._sor_last_send_ns), (2, 2, 460_000_000_000))
            self.assertEqual(obs2.plan_parent, {f"plan-sor-{pid}-slice1-send1": pid, f"plan-sor-{pid}-slice2-send2": pid})
            names = [n for n, _kw in recs2]
            self.assertNotIn("PARENT_OPENED", names)
            resumed = dict(recs2)["PARENT_RESUMED"]
            self.assertEqual((resumed["parent_order"], resumed["filled"], resumed["plans"], resumed["sends"], resumed["state"]), (pid, "42.5", 2, 2, "open"))
            store.close()

    def test_a_restored_live_parent_order_is_working_and_its_later_fills_roll_up_by_hand(self):
        """The 2.4 rerun (fill_before_hedge:3) bought 1109.9 against 997.4: the slice order resting at the kill was restored live and filled on after the restart, but the resumed parent never
        counted those fills. By hand: slice1-send1 filled 30.0 (closed); slice2-send2, a buy of 50.0 at 72.67 on BYBIT, PARTIAL with 5.0 filled and still resting. Done = 35.0; the live order is an
        increment of the parent again: working = 50.0 - 5.0 = 45.0. The venue then fills it to 20.0: the parent's fill becomes 35.0 + 15.0 = 50.0 (the 5.0 is not counted twice)."""
        from types import SimpleNamespace
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.session import TradingSession
        with tempfile.TemporaryDirectory() as d:
            store = ParentPlanStore(Path(d) / "plans.sqlite")
            obs1 = self._obs()
            f1 = self._fake(obs1, store, [])
            f1._sor_resume_pending = False
            TradingSession._sor_step(f1, 2_000_000_000)
            recs = []
            obs2 = self._obs()
            f2 = self._fake(obs2, store, recs, problems={})
            pid = "sig0-P1"
            done = self._plan(f"sor-{pid}-slice1-send1", 3_000_000_000, [("PRIMARY", True, 30.0), ("HEDGE", False, 30.0)])
            live = self._plan(f"sor-{pid}-slice2-send2", 460_000_000_000, [("PRIMARY", True, 5.0), ("HEDGE", False, 5.0)])
            live.state = PlanState.PARTIAL
            order = live.children[0]
            order.state, order.quantity, order.side, order.venue, order.limit_price, order.average_price = OrderState.PARTIAL, Decimal("50.0"), Side.BUY, "BYBIT", Decimal("72.67"), Decimal("72.67")
            f2.oms.plans = {done.parent_id: done, live.parent_id: live}
            TradingSession._sor_resume_all(f2, 500_000_000_000)
            parent = obs2.layer.intents[pid]
            self.assertEqual((parent.filled_qty, obs2.layer._parent_working(pid)), (35.0, 45.0))
            resumed = dict(recs)["PARENT_RESUMED"]
            self.assertEqual((resumed["filled"], resumed["restored_orders_maybe_live"], resumed["increments_resumed"]), ("35.0", 1, 1))
            order.filled_quantity = Decimal("20.0")
            obs2.order_changed(live, order, False, False, 501.0)
            self.assertEqual((parent.filled_qty, obs2.layer._parent_working(pid)), (50.0, 30.0))
            store.close()

    def test_no_fresh_open_before_the_restart_check_and_an_ended_parent_stays_ended(self):
        """While the restart check is pending (OMS marker restart_reconciliation_pending), a step with the lookback long passed opens nothing. A parent saved as expired is not opened
        again: the new process keeps it expired and records PARENT_NOT_RESUMED. No saved row: the parent starts as before (waiting, then opens)."""
        from crypto_stat_arb.session import TradingSession
        with tempfile.TemporaryDirectory() as d:
            store = ParentPlanStore(Path(d) / "plans.sqlite")
            recs = []
            f = self._fake(self._obs(), store, recs, problems={"ALL": ["restart_reconciliation_pending"]})
            TradingSession._sor_step(f, 2_000_000_000)
            self.assertEqual((f._sor_parent_state, f._sor_resume_pending, recs), ("waiting", True, []))
            f.oms._restart_account_problems = {}
            TradingSession._sor_step(f, 3_000_000_000)                                               # nothing saved: starts as before
            self.assertEqual((f._sor_parent_state, f._sor_resume_pending), ("open", False))
            self.assertIn("PARENT_OPENED", [n for n, _ in recs])
            store.save_stop("sor_parent:", False, 9, {"name": "", "state": "expired", "layer": {"intent_id": "sig0-P1"}})
            recs2 = []
            g = self._fake(self._obs(), store, recs2, problems={})
            TradingSession._sor_step(g, 4_000_000_000)
            self.assertEqual(g._sor_parent_state, "expired")
            self.assertEqual([n for n, _ in recs2], ["PARENT_NOT_RESUMED"])
            store.close()

    def test_resume_setting_by_hand(self):
        """sor.resume_after_restart: true / false / absent; refused when not a bool, without a plan store, or with a parent that has no algo (its slices are found by opportunity id)."""
        from crypto_stat_arb.session import sor_resume_problem
        algo = {"name": "twap", "slices": 4}
        self.assertIsNone(sor_resume_problem({}, None))                                               # absent: off
        self.assertIsNone(sor_resume_problem({"resume_after_restart": False}, None))
        self.assertIsNone(sor_resume_problem({"resume_after_restart": True, "parent": {"algo": algo}}, object()))
        self.assertIsNone(sor_resume_problem({"resume_after_restart": True, "parents": [{"name": "a", "algo": algo}, {"name": "b", "algo": algo}]}, object()))
        for why, sor, store in (("not a bool", {"resume_after_restart": "yes", "parent": {"algo": algo}}, object()),
                                ("no store", {"resume_after_restart": True, "parent": {"algo": algo}}, None),
                                ("no algo", {"resume_after_restart": True, "parent": {"side": "buy"}}, object()),
                                ("no parent", {"resume_after_restart": True}, object()),
                                ("one without algo", {"resume_after_restart": True, "parents": [{"name": "a", "algo": algo}, {"name": "b"}]}, object())):
            self.assertIsNotNone(sor_resume_problem(sor, store), why)

    def test_resume_key_passes_the_config_schema_and_no_profile_sets_it(self):
        import json as _json, yaml
        from crypto_stat_arb.config_schema import validate_config_keys
        root = Path(__file__).resolve().parents[1]
        raw = _json.loads((root / "config" / "research.json").read_text())
        raw["sor"] = {"resume_after_restart": True}
        validate_config_keys(raw)
        for f in sorted((root / "profiles").glob("*.yaml")):
            doc = yaml.safe_load(f.read_text()) or {}
            self.assertNotIn("resume_after_restart", dict((doc.get("sor") or {}) if isinstance(doc, dict) else {}), f.name)


class RefusedOpeningQuote16Dec(unittest.TestCase):
    """16 Dec (owner: "Yes, build it next"), oms.unsent_orders_final (OFF): an arbitrage plan refused before anything was sent left its maker order CREATED, the strategy counted it as its one live opening quote,
    and the session never quoted again. On, the order ends REJECTED ("not sent: ..."). Every way a plan can be refused before the send is here (the callers of _close_without_exposure)."""

    def build(self, on, *, path=None, one_save=False, bybit=("ack",) * 9, **oms_kw):
        from crypto_stat_arb.execution import ResidualPolicy
        inst = _ft_instruments()
        self.bybit, self.binance = ScriptedVenue("BYBIT", list(bybit), price="60060"), ScriptedVenue("BINANCE", ["fill"] * 9, price="60000")
        store = None if path is None else ParentPlanStore(path)
        if store is not None:
            self.addCleanup(store.close)
        self.oms = OMS(inst, risk(), Ledger(), plan_store=store, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1),
                       residual_policy=ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * 10**9, unsent_orders_final=on, fill_one_save=one_save, lot_residual_alarm_blocks=True,
                                                      hold_new_risk_on_breach=True), **oms_kw)
        return self.oms

    def live(self):
        """What the strategy sees: (open size pending per venue, resting closing size, number of live opening quotes)."""
        from types import SimpleNamespace
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        shim = ArbSessionStrategy.__new__(ArbSessionStrategy)
        shim.oms, shim._feed_name = self.oms, {"BYBIT": "bybit", "BINANCE": "binance"}
        shim.strategy = SimpleNamespace(config=SimpleNamespace(close_reservation=False))
        pending, makers = shim.pending_and_live_makers()
        return dict(pending.sells), dict(pending.closing), makers

    def quote(self, oid, **kw):
        return self.oms.execute(_ft_opportunity(oid), _ft_books(), maker_venue="BYBIT", **kw)

    def refuse_next(self, why="max legging exposure exceeded"):
        real = self.oms.risk.reserve

        def reserve(*a, **k):
            self.oms.risk.reserve = real
            raise ValueError(why)
        self.oms.risk.reserve = reserve

    # every way in -----------------------------------------------------------------------------------------------------------------------------------------------------------------------
    def ways(self):
        from types import SimpleNamespace
        from crypto_stat_arb.hedge_lifecycle import HedgeState
        from crypto_stat_arb.risk import PreTradeDecision
        oms = lambda: self.oms

        def observer(**kw):
            base = dict(pairing=lambda: None, admit=lambda *a: None, plan_opened=lambda *a: None, plan_closed=lambda *a: None)
            real, oms().observer = oms().observer, SimpleNamespace(**{**base, **kw})
            return lambda: setattr(oms(), "observer", real)

        def put(name, value, clear):
            setattr(oms(), name, value)
            return lambda: setattr(oms(), name, clear)

        def unknown():
            oms().hedge_chains["other"] = {"c": SimpleNamespace(chain_id="c", state=HedgeState.UNKNOWN)}
            oms()._live_chain_plans = lambda: ["other"]                                   # its plan is not built here, and the running totals look for it
            return lambda: (oms().__dict__.pop("_live_chain_plans"), oms().hedge_chains.pop("other"))

        def restart():
            oms().hold_new_risk_until_restart_reconciled()
            return lambda: setattr(oms(), "restart_reconcile_gate", False)

        def once():
            self.refuse_next()
            return lambda: None

        def ineligible():
            policy = SimpleNamespace(evaluate=lambda *a, **k: SimpleNamespace(reasons=("book_stale",), fingerprint=""))
            return put("eligibility_policy", policy, None)

        def pretrade():
            real = oms().risk.validate_pretrade
            refused = SimpleNamespace(decision=PreTradeDecision.REJECTED, to_dict=dict, validation_id="v", failures=(SimpleNamespace(code="LIVE_DATA_AGE"),))
            oms().risk.validate_pretrade = lambda **k: refused
            return lambda: setattr(oms().risk, "validate_pretrade", real)
        return {"journal_save_failed": lambda: put("_journal_down", {"since_ns": 0, "tried_ns": 1 << 62, "error": "x"}, None), "restart_reconciliation_pending": restart, "residual_breach_hold": lambda: put("_residual_breach_since", {"x": 1}, {}), "hedge_unknown_block": unknown,
                "unwind_exhausted_alarm": lambda: put("unwind_exhausted_alarms", {"x": {}}, {}), "lot_residual_alarm": lambda: put("lot_residual_alarm", {"lot": "0", "venue": "BYBIT", "ts_ns": 1}, None),
                "book_stale": ineligible, "LIVE_DATA_AGE": pretrade, "layer says no": lambda: observer(admit=lambda *a: "layer says no"), "max legging exposure exceeded": once,
                "layer says no, late": lambda: observer(plan_opened=lambda *a: "layer says no, late")}

    def test_every_refusal_before_the_send_stopped_the_quoting_and_with_the_switch_none_does(self):
        from crypto_stat_arb.models import OrderState
        for on in (False, True):
            self.build(on)
            for why in self.ways():
                with self.subTest(on=on, why=why):
                    self.build(on)
                    undo = self.ways()[why]()
                    plan = self.quote("opp-1")
                    undo()
                    (maker,) = plan.children
                    self.assertEqual((plan.state, plan.terminal_outcome, self.bybit.submits), (PlanState.CLOSED, "REJECTED", []))
                    self.assertTrue(any(why in str(x["reason"]) for x in plan.transitions), plan.transitions)
                    rows = [e for e in self.oms.ledger.events if e["event_type"] == "ORDER_NOT_SENT_REJECTED"]
                    if not on:
                        self.assertEqual((maker.state, maker.reject_reason, rows, maker.never_sent), (OrderState.CREATED, None, [], False))
                        self.assertEqual(self.live(), ({"bybit": 0.01}, {}, 1))                          # a quote that does not exist, for the rest of the session
                        continue
                    self.assertEqual((maker.state, maker.never_sent, [r["order_id"] for r in rows]), (OrderState.REJECTED, True, [maker.order_id]))
                    self.assertTrue(maker.reject_reason.startswith("not sent: ") and why in maker.reject_reason, maker.reject_reason)
                    self.assertEqual(self.live(), ({}, {}, 0))
                    self.quote("opp-2")
                    self.assertEqual((len(self.bybit.submits), self.live()), (1, ({"bybit": 0.01}, {}, 1)))      # the next one goes out, and it counts

    def test_the_callers_are_the_ones_tested_here(self):
        """A new way to refuse a plan before the send must be added above."""
        source = (Path(__file__).resolve().parents[1] / "src" / "crypto_stat_arb" / "oms.py").read_text()
        self.assertEqual(source.count("return self._close_without_exposure("), len(self.ways()) + 1)           # + 1: a closing quote with nothing to close (below)

    def test_several_refusals_in_a_row(self):
        self.build(True)
        for i in range(5):
            self.refuse_next()
            self.quote(f"opp-{i}")
            self.assertEqual(self.live(), ({}, {}, 0))
        self.quote("opp-9")
        self.assertEqual((len(self.bybit.submits), self.live()[2]), (1, 1))

    def test_a_closing_quote_refused(self):
        """Order by order as before: it never counted as an opening quote. What changes with the switch: its size no longer stays taken off what may be closed (with arb.close_reservation, as in v1_20, the strategy
        does not read that number)."""
        for on in (False, True):
            with self.subTest(on=on):
                self.build(on)
                self.refuse_next()
                plan = self.quote("close-1", close_pair=True)
                self.assertEqual((plan.state, self.bybit.submits), (PlanState.CLOSED, []))
                self.assertEqual(self.live(), ({}, {} if on else {"bybit": 0.01}, 0))
                self.quote("opp-2")
                self.assertEqual((len(self.bybit.submits), self.live()[2]), (1, 1))
                self.build(on)
                self.oms.close_reservation = True
                plan = self.quote("close-2", close_pair=True)                             # no pair to close
                self.assertEqual((plan.state, self.bybit.submits, self.live()[2]), (PlanState.CLOSED, [], 0))

    def test_an_order_that_was_sent_is_never_touched(self):
        from crypto_stat_arb.models import OrderState

        class Lost(ScriptedVenue):
            def handle(self, req, book):
                self.submits.append(req)
                raise ConnectionError("no answer")
        for name, script in (("acknowledged", ["ack"]), ("no answer", None), ("refused by the venue", [("reject", "post only would take")])):
            with self.subTest(name):
                self.build(True, bybit=script or ("ack",))
                if script is None:
                    self.bybit = self.oms.router.adapters["BYBIT"] = Lost("BYBIT", [])
                if script is None:
                    with self.assertRaises(ConnectionError):
                        self.quote("opp-1")
                    plan = next(iter(self.oms.plans.values()))
                else:
                    plan = self.quote("opp-1")
                (maker,) = [o for o in plan.children if o.order_role == "PRIMARY"]
                before = (maker.state, maker.reject_reason)
                self.assertEqual(len(self.bybit.submits), 1)
                self.assertEqual(maker.state == OrderState.CREATED, script is None)      # after a lost answer the order still reads CREATED though it may be at the venue: only the plan (DISPATCHED) tells
                self.oms._end_unsent(plan, 99, "not sent: test")                          # asked for by name, it still refuses
                self.assertEqual((maker.state, maker.reject_reason, maker.never_sent), (*before, False))
                self.assertEqual([e for e in self.oms.ledger.events if e["event_type"] == "ORDER_NOT_SENT_REJECTED"], [])
                self.assertEqual(self.live()[2], 0 if name == "refused by the venue" else 1)               # a real quote, or one that may be real, still takes the one place
                maker.state = OrderState.CREATED                                          # even in that state: the plan was dispatched
                maker.state_updates.clear()
                self.oms._end_unsent(plan, 99, "not sent: test")
                self.assertEqual(maker.state, OrderState.CREATED)

    def test_after_a_restart_a_closed_plan_that_may_have_sent_is_never_touched(self):
        """The order of a lost answer stays CREATED. Its plan says so by DISPATCHED, or by HEDGE_UNWIND (a flatten plan never has DISPATCHED); a plan with no history says nothing."""
        from crypto_stat_arb.models import OrderState
        S = PlanState
        for history, touched in (((S.RISK_RESERVED, S.REJECTED, S.RECONCILED, S.CLOSED), True), ((S.REJECTED, S.RECONCILED, S.CLOSED), True),
                                 ((S.RISK_RESERVED, S.DISPATCHED, S.REJECTED, S.RECONCILED, S.CLOSED), False), ((S.HEDGE_UNWIND, S.RECONCILED, S.CLOSED), False),
                                 ((S.HEDGE_UNWIND, S.REJECTED, S.RECONCILED, S.CLOSED), False), ((S.RECONCILED, S.CLOSED), False), ((), False)):
            with self.subTest([s.value for s in history]), tempfile.TemporaryDirectory() as d:
                path = Path(d) / "oms.sqlite"
                self.build(False, path=path)
                self.refuse_next()
                plan = self.quote("opp-1")
                plan.transitions = [{"ts_ns": 1, "state": s.value, "reason": "why"} for s in history]
                self.oms._persist(plan, 9, "PLAN_CLOSED")
                self.oms.plan_store.close()
                self.build(True, path=path)
                (maker,) = next(iter(self.oms.plans.values())).children
                self.assertEqual((maker.state, maker.never_sent), (OrderState.REJECTED if touched else OrderState.CREATED, touched))

    def test_after_a_restart_also_from_a_journal_the_old_code_wrote(self):
        from crypto_stat_arb.models import OrderState
        for wrote_on in (False, True):
            for one_save in (False, True):
                for on in (False, True):
                    with self.subTest(wrote_on=wrote_on, one_save=one_save, on=on), tempfile.TemporaryDirectory() as d:
                        path = Path(d) / "oms.sqlite"
                        self.build(wrote_on, path=path, one_save=one_save)
                        self.refuse_next()
                        refused = self.quote("opp-1").children[0].order_id
                        sent = self.quote("opp-2").children[0].order_id
                        self.oms.plan_store.close()
                        self.build(on, path=path, one_save=one_save)
                        orders = {o.order_id: o for p in self.oms.plans.values() for o in p.children}
                        final = wrote_on or on
                        self.assertEqual((orders[refused].state, orders[refused].never_sent), (OrderState.REJECTED if final else OrderState.CREATED, final))
                        self.assertEqual(orders[sent].state, OrderState.ACKNOWLEDGED)             # the real quote is as it was, and takes the one place
                        self.assertEqual(self.live()[2], 1 if final else 2)
                        mine = [e for e in self.oms.ledger.events if e.get("order_id") == refused and e["event_type"] != "ORDER_NOT_SENT_REJECTED"]
                        self.assertEqual(mine, [])                                                # the rebuilt books do not say it was sent
                        if final:
                            self.assertEqual(orders[refused].reject_reason, "not sent: max legging exposure exceeded")

    def test_a_stop_at_every_save_of_a_refusal_never_leaves_a_quote_that_does_not_exist(self):
        import sqlite3
        from crypto_stat_arb.plan_store import VenueAccountSnapshot
        with tempfile.TemporaryDirectory() as d:
            path, copies = Path(d) / "oms.sqlite", []
            self.build(True, path=path)
            write = self.oms.plan_store._write

            def writing(rows):
                write(rows)
                copies.append((rows[-1][2], Path(d) / f"stop{len(copies)}.sqlite"))
                with sqlite3.connect(path) as source, sqlite3.connect(copies[-1][1]) as to:
                    source.backup(to)
            self.oms.plan_store._write = writing
            self.refuse_next()
            self.quote("opp-1")
            self.assertGreater(len(copies), 4)
            for kind, copy in copies:
                with self.subTest(kind):
                    self.build(True, path=copy)
                    was_open = self.oms.recovered_plans
                    plan = next(iter(self.oms.plans.values()))
                    if was_open:                                                          # the stop came before the plan was closed: the reconciliation decides, as today
                        continue
                    self.assertEqual((self.live()[2], plan.children[0].never_sent), (0, True))
            self.assertEqual(copies[-1][0], "PLAN_CLOSED")

    def test_the_reports_take_it_neither_for_a_sent_order_nor_for_a_venues_refusal(self):
        """The monitoring report is CRITICAL at the first refusal by a venue (max_order_rejects 0): our own refusal must not raise that alarm, a real one still must."""
        from types import SimpleNamespace
        from crypto_stat_arb.ems.layer import IntentObserver
        from crypto_stat_arb.tca import BasicTCA
        self.build(True, bybit=("ack", ("reject", "post only would take")))
        self.refuse_next()
        refused, sent = self.quote("opp-1"), self.quote("opp-2")
        self.assertEqual(IntentObserver.orders_without_intent(SimpleNamespace(), [refused, sent]), [sent.children[0].order_id])      # no layer here: the sent one has no intent; the refused one is not listed

        event = MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": "BYBIT", "instrument_id": INSTR_FT, "exchange_ts_ns": 1, "receive_ts_ns": 1, "sequence": 1,
                                       "bids": [["60060.00", "5"]], "asks": [["60060.10", "5"]]})

        def seen():
            snapshot = PipelineMonitor.strategy_execution_snapshot(self.oms, account_state={}, margin_status={}, kill_switch_status={})
            tca = BasicTCA.build(oms=self.oms, events=(event,), correlation_id="c", source_path="p", source_sha256="s")
            return snapshot["orders"]["rejects"], tca["summary"]["rejects"]
        self.assertEqual(refused.children[0].state, OrderState.REJECTED)
        self.assertEqual(seen(), (0, 0))
        self.assertEqual(self.quote("opp-3").children[0].state, OrderState.REJECTED)      # this one the venue refused
        self.assertEqual(seen(), (1, 1))


from test_fill_triggered import at_pinned_hedge_settings                                                # noqa: E402

# 24 Dec (F12d): the restart classes at the pinned profiles' own hedge settings, read from the profiles (they type one retry; the profiles allow two)
for _cls in (MakerAckDeadlineTests, HedgeRecoveryAfterRestartTests, UnwindExhaustedAlarmPersistsTests, RestartAgainstTheVenueTests, ExchangeSideRestartReconciliationTests, RestartFixes10Dec, ParentResumeAfterRestartTests,
             RefusedOpeningQuote16Dec):
    at_pinned_hedge_settings(_cls, globals())
del _cls
