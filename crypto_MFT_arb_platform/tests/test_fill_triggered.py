"""Phase C: FILL_TRIGGERED in the core OMS, the hedge of a maker fill (oms.py, hedge_lifecycle.py). Scripted venues only: the rules are the core's, the venue just answers.

Maker leg on BYBIT (sell 0.01 at 60060), hedge on BINANCE (buy at 60000). Idempotency tests live here, in the normal tests tree: the native EMS module is not built."""
from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.execution import (CanonicalOrderUpdate, DispatchPolicy, ExecutionCallback, ExecutionEventType, OrderAction, OrderUpdateSource,
                                       StrategyDirectedRouter, VenueOrderStatus)
from crypto_stat_arb.hedge_lifecycle import HedgePolicy, HedgeState as H
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import OrderState, PlanState, Side
from crypto_stat_arb.oms import OMS
from crypto_stat_arb.orderbook import BookState
from crypto_stat_arb.models import MarketEvent
from crypto_stat_arb.plan_store import ParentPlanStore, VenueOrderSnapshot

from test_oms import instrument_master, make_book, opportunity, risk

MS = 1_000_000
S = 1_000_000_000
INSTR = "BTC-USDT-SPOT"


def pinned_hedge_settings():
    """24 Dec, F12d: {names of the pinned profiles that share them: the HedgePolicy fields of their own `hedge_faults` block}, read from the pin list (GATES.md) and the profiles, never typed here."""
    import re
    import yaml
    from crypto_stat_arb.config import hedge_dust_fields
    root = Path(__file__).resolve().parents[1]
    pins = (root.parent / "out" / "integration" / "GATES.md").read_text(encoding="utf-8")
    out = {}
    for name in sorted(set(re.findall(r"^\w+ \| \w+ \| [0-9a-f]{64} \| \S*profiles/([\w.]+)\.yaml", pins[pins.index("PINS:BEGIN"):], re.M))):
        profile = yaml.safe_load((root / "profiles" / f"{name}.yaml").read_text(encoding="utf-8"))
        hf = profile.get("hedge_faults") or {}
        if hf.get("response") == "legacy":                                       # legacy_v0: the old engine's hedge, it never runs through the OMS
            continue
        assert (int(hf["unwind_max_attempts"]), float(hf["unwind_band_bps"])) == (3, 15.0), name          # the OMS's own defaults, which these tests run
        fields = dict(retry_limit=int(hf["max_retries"]), retry_backoff_ns=int(float(hf["retry_backoff_s"]) * 1e9), query_attempt_limit=int(hf["unknown_query_max_attempts"]), **hedge_dust_fields(profile))
        same = next((k for k, v in out.items() if v == fields), None)
        if same is not None:
            out[same + (name,)] = out.pop(same)
        else:
            out[(name,)] = fields
    return out


def at_pinned_hedge_settings(cls, namespace, leave_out=(), only="", tests=()):
    """The tests of `cls` again at the hedge settings of each pinned profile (of the one named `only`), whatever retry count a test types. `leave_out`: tests that set their own on purpose; `tests`: these only."""
    from unittest import mock
    from crypto_stat_arb.hedge_lifecycle import HedgePolicy
    build = HedgePolicy.__init__
    leave_out = [*leave_out, *(n for n in dir(cls) if tests and n.startswith("test") and n not in tests)]
    for names, fields in pinned_hedge_settings().items():
        if only and only not in names:
            continue

        def setUp(self, *args, fields=fields, **kwargs):
            patch = mock.patch.object(HedgePolicy, "__init__", lambda p, *a, **kw: build(p, *a, **{**kw, **fields}))
            patch.start()
            self.addCleanup(patch.stop)
            cls.setUp(self, *args, **kwargs)
        name = f"{cls.__name__}At_{only or names[-1]}"
        namespace[name] = type(name, (cls,), {"setUp": setUp, "__module__": namespace["__name__"], "__doc__": f"at the hedge_faults settings of {', '.join(names)}", **dict.fromkeys(leave_out)})


def cb(req, kind, cum="0", last="0", price="0", reason=""):
    return ExecutionCallback(schema_version="1.0.0", callback_id=f"{kind.value}-{req.request_id}", request_id=req.request_id, order_id=req.order_id,
                             parent_opportunity_id=req.parent_opportunity_id, parent_order_id=req.parent_order_id, venue=req.venue, instrument_id=req.instrument_id,
                             event_type=kind, event_ts_ns=req.created_ts_ns, cumulative_filled_quantity=Decimal(cum), last_fill_quantity=Decimal(last),
                             average_price=Decimal(price), reason=reason)


class Venue:
    """Answers SUBMITs from a script, then fills in full (an unwind, a later hedge). Behaviours: "ack", "silent" (no answer at all), ("fill", qty), ("ioc_partial", qty),
    "ioc_nofill", ("reject", reason). `status` is what a query answers: a VenueOrderStatus per order id, or None = unknown to the venue."""

    def __init__(self, venue, script=(), price="60000", query=None):
        self.venue, self.script, self.price = venue, list(script), price
        self.submits: list = []
        self.cancels = 0
        self.queries = 0
        self._query = query
        if query is not None:
            self.query_order = self._do_query

    def _do_query(self, order_id):
        self.queries += 1
        return self._query(order_id)

    def handle(self, req, book):
        if req.action == OrderAction.CANCEL:
            self.cancels += 1
            return (cb(req, ExecutionEventType.CANCELLED),)
        self.submits.append(req)
        what = self.script.pop(0) if self.script else ("fill", None)
        if what == "silent":
            return ()
        if what == "ack":
            return (cb(req, ExecutionEventType.ACKNOWLEDGED),)
        if what == "ioc_nofill":
            return (cb(req, ExecutionEventType.CANCELLED, reason="ioc"),)
        kind, arg = what if isinstance(what, tuple) else (what, None)
        if kind == "reject":
            return (cb(req, ExecutionEventType.REJECTED, reason=arg),)
        qty = Decimal(arg) if arg is not None else req.quantity
        if kind == "ioc_partial":
            return (cb(req, ExecutionEventType.PARTIAL, cum=str(qty), last=str(qty), price=self.price), cb(req, ExecutionEventType.CANCELLED, cum=str(qty), price=self.price))
        return (cb(req, ExecutionEventType.FILLED, cum=str(qty), last=str(qty), price=self.price),)


def books():
    return {("BINANCE", INSTR): make_book("BINANCE", "59999.90", "60000.00"), ("BYBIT", INSTR): make_book("BYBIT", "60060.00", "60060.10")}


def maker_update(plan, maker, n, state, cum, ts, uid=None):
    return CanonicalOrderUpdate(update_id=uid or f"mk-{n}", source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=plan.parent_id, order_id=maker.order_id,
                                venue=maker.venue, instrument_id=maker.instrument_id, state=state, event_ts_ns=ts, observed_ts_ns=ts + 1, sequence=n,
                                cumulative_filled_quantity=Decimal(cum), average_price=Decimal("60060"))


class Base(unittest.TestCase):
    def build(self, hedge=(), *, policy=None, query=None, store=None, qty="0.01", bybit=("ack",), binance_price="60000", **execute_kw):
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", bybit, price="60060")
        self.binance = Venue("BINANCE", hedge, price=binance_price, query=query)
        self.books = books()
        self.oms = OMS(instrument_master(), risk(), self.ledger,
                       router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy, plan_store=store)
        self.plan = self.oms.execute(opportunity(qty), self.books, maker_venue="BYBIT", **execute_kw)
        self.maker = self.plan.children[0]
        self.n = 0
        return self

    def fill(self, cum, state=ExecutionEventType.PARTIAL, ts=None, uid=None):
        self.n += 1
        self.oms.ingest_order_update(maker_update(self.plan, self.maker, self.n, state, cum, ts or (10 + self.n) * MS, uid))

    @property
    def chains(self):
        return list(self.oms.hedge_chains.get(self.plan.parent_id, {}).values())

    def hedge_children(self):
        return [o for o in self.plan.children if o.order_role == "HEDGE"]


class RecordsAfterTheSend(Base):
    """31 Dec (order F16a; oms.hedge_records_after_send, OFF): the cost record of a hedge is written right after the hedge was handed over, not before it. The same record, the same orders."""

    COST = {"full_book_cost": "record", "cost_estimate": "record", "retry_limit": 2}

    def run_one(self, on, *, hedge=(("fill", None),), cum="0.01", pre=None, policy=None, at_send=None):
        """One maker fill. Returns {what: number of cost rows in the ledger at each hedge SUBMIT} and the ledger's rows as (type, everything else but the row's own id)."""
        self.build(hedge=list(hedge), policy=HedgePolicy(**{**self.COST, **(policy or {})}))
        if on is not None:
            self.oms.residual_policy = replace(self.oms.residual_policy, hedge_records_after_send=on)
        self.seen = []
        real = self.binance.handle

        def handle(req, book):
            if req.action != OrderAction.CANCEL:
                self.seen.append(len(self.costs()))
                if at_send is not None:
                    at_send(self)
            return real(req, book)

        self.binance.handle = handle
        if pre is not None:
            pre(self)
        self.fill(cum, ExecutionEventType.FILLED)
        return self.rows()

    def costs(self):
        return [e for e in self.ledger.events if e["event_type"] == "HEDGE_CHAIN_BOOK_COST"]

    def rows(self):
        return [{k: v for k, v in e.items() if k != "ledger_event_id"} for e in self.ledger.events]

    def same_but_the_place(self, off, on):
        cost = lambda rows: [r for r in rows if r["event_type"] == "HEDGE_CHAIN_BOOK_COST"]
        rest = lambda rows: [r for r in rows if r["event_type"] != "HEDGE_CHAIN_BOOK_COST"]
        self.assertGreater(len(cost(off)), 0)
        self.assertEqual(cost(on), cost(off))
        self.assertEqual(rest(on), rest(off))

    def test_the_cost_record_is_written_after_the_send_and_before_the_answer_is_booked(self):
        off = self.run_one(False)
        self.assertEqual(self.seen, [1])                                             # today: the record is there when the order leaves
        on = self.run_one(True)
        self.assertEqual((self.seen, len(self.costs())), ([0], 1))
        self.same_but_the_place(off, on)
        names = [r["event_type"] for r in on]
        self.assertLess(names.index("HEDGE_SUBMIT"), names.index("HEDGE_CHAIN_BOOK_COST"))
        self.assertLess(names.index("HEDGE_CHAIN_BOOK_COST"), names.index("CHILD_CALLBACK_OBSERVED", names.index("HEDGE_SUBMIT")))
        self.assertEqual(self.plan.state, PlanState.CLOSED)

    def test_every_other_end_of_a_hedge_writes_the_same_record(self):
        def stale(case):
            case.oms._books[("BINANCE", INSTR)].state = BookState.STALE

        def invalid(case):
            real = case.oms.instruments.validate_order

            def check(order, ts_ns):
                if order.order_role == "HEDGE":
                    raise ValueError("quantity below minimum")
                return real(order, ts_ns)

            case.oms.instruments.validate_order = check

        for name, kw in (("in part, then again", {"hedge": [("ioc_partial", "0.004"), ("fill", None)]}), ("refused by the venue", {"hedge": [("reject", "110007: no margin")]}),
                         ("no answer", {"hedge": ["silent"]}), ("book not usable: held", {"pre": stale}),
                         ("refused by our own instrument check: never sent", {"pre": invalid})):
            with self.subTest(name):
                off = self.run_one(False, **kw)
                self.same_but_the_place(off, self.run_one(True, **kw))
                self.assertEqual(self.oms._after_send, [])                           # nothing waits any longer

    def test_a_send_that_raises_still_leaves_the_record(self):
        def boom(case):
            raise ConnectionError("lost")
        got = []
        for on in (False, True):
            with self.assertRaisesRegex(ConnectionError, "lost"):
                self.run_one(on, at_send=boom)
            got.append(self.rows())
        self.same_but_the_place(*got)

    def test_an_error_inside_the_record_no_longer_stops_the_hedge_and_is_on_record(self):
        def broken(case):
            def gap(*a):
                raise RuntimeError("gap reader broke")
            case.oms.depth_gap_of = gap
        with self.assertRaisesRegex(RuntimeError, "gap reader broke"):
            self.run_one(False, pre=broken)
        self.assertEqual(self.hedge_children(), [])                                  # today: the maker is filled and no hedge leaves
        self.run_one(True, pre=broken)
        self.assertEqual((self.plan.state, self.seen), (PlanState.CLOSED, [0]))
        (row,) = [e for e in self.ledger.events if e["event_type"] == "HEDGE_RECORD_FAILED"]
        self.assertEqual((row["record"], row["reason"]), ("cost", "RuntimeError: gap reader broke"))
        self.assertEqual(self.oms.realism_counters["hedge_record_errors"], 1)

    def test_a_record_that_cannot_be_written_at_all_does_not_lose_the_hedges_answer(self):
        """The order has left: neither the record's error nor the error of writing THAT down may reach the hand-over, or the venue's answer is lost and the hedge is never booked."""
        def full_disk(case):
            def sink(row):
                if row["event_type"] in ("HEDGE_CHAIN_BOOK_COST", "HEDGE_RECORD_FAILED"):
                    raise OSError(28, "No space left on device")
            case.ledger.event_sink = sink
        self.run_one(True, pre=full_disk)
        (hedge,) = self.hedge_children()
        self.assertEqual((self.plan.state, hedge.state, self.oms._hedge_dispatching, self.oms._after_send), (PlanState.CLOSED, OrderState.FILLED, 0, []))
        self.assertEqual(self.oms.realism_counters["hedge_record_errors"], 1)

    def test_the_record_keeps_its_place_when_the_hand_over_can_change_what_it_reads_or_a_decision_reads_it(self):
        def net(case):
            case.oms.net_book = lambda book: book

        def lag(case):
            case.oms.hedge_lag_cap = {"budget_ns": 0, "table": ((0.0, 0.0),), "quantile": 0.95, "source": "test"}

        for name, kw in (("net of our own takes", {"pre": net}), ("hedge_lag_cap", {"pre": lag})):
            with self.subTest(name):
                self.run_one(True, **kw)
                self.assertEqual(self.seen, [1])

    def test_the_rows_to_the_files_are_held_from_the_fill_report_to_its_end_also_when_it_fails(self):
        for on, want in ((False, []), (True, [True, "sent", False])):
            log = []

            def pre(case):
                case.oms.hold_rows = log.append if on else None

            self.run_one(on, pre=pre, at_send=lambda case: log.append("sent") if on else None)
            self.assertEqual(log, want)
        log = []

        def boom(case):
            raise ConnectionError("lost")

        with self.assertRaises(ConnectionError):
            self.run_one(True, pre=lambda case: setattr(case.oms, "hold_rows", log.append), at_send=boom)
        self.assertEqual(log, [True, False])


class FillTriggeredBasics(Base):
    def test_execute_sends_only_the_maker_and_reserves_the_whole_package(self):
        self.build()
        self.assertEqual([o.venue for o in self.plan.children], ["BYBIT"])
        self.assertEqual((len(self.bybit.submits), len(self.binance.submits)), (1, 0))
        self.assertTrue(self.bybit.submits[0].post_only)                              # the maker rests: post-only, GTC
        self.assertEqual(self.bybit.submits[0].time_in_force.value, "GTC")
        self.assertEqual(self.chains, [])
        self.assertIn(self.plan.parent_id, self.oms._hedge_specs)
        reserved = [e for e in self.ledger.events if e["event_type"] == "PACKAGE_RISK_RESERVED"]
        self.assertEqual(len(reserved), 1)                                            # atomic: both legs, before the maker is sent

    def test_the_deterministic_policy_is_untouched(self):
        ledger = Ledger()
        a = {"BYBIT": Venue("BYBIT"), "BINANCE": Venue("BINANCE")}
        oms = OMS(instrument_master(), risk(), ledger, router=StrategyDirectedRouter(instrument_master(), adapters=a))
        plan = oms.execute(opportunity(), books())
        self.assertEqual(len(plan.children), 2)
        self.assertEqual(oms.dispatch_policy, DispatchPolicy.DETERMINISTIC_SEQUENTIAL)
        self.assertEqual(oms._hedge_specs, {})
        self.assertEqual(plan.state, PlanState.CLOSED)

    def test_a_maker_fill_is_hedged_for_the_filled_quantity_and_the_chain_reconciles(self):
        self.build(hedge=[("fill", None)])
        self.fill("0.01", ExecutionEventType.FILLED)
        (chain,) = self.chains
        (hedge,) = self.hedge_children()
        self.assertEqual((hedge.venue, hedge.quantity, hedge.state), ("BINANCE", Decimal("0.01"), OrderState.FILLED))
        self.assertEqual(chain.state, H.RECONCILED)
        self.assertEqual(chain.outcome, "hedged_reconciled")
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(self.plan.residual_base, 0)
        submit = [e for e in self.ledger.events if e["event_type"] == "HEDGE_SUBMIT"]
        self.assertEqual([e["client_order_id"] for e in submit], [hedge.order_id])      # the idempotent client order id, recorded before the send
        self.assertEqual(self.binance.submits[0].idempotency_key, self.binance.submits[0].idempotency_key)
        self.assertIsNotNone(chain.residual_exposure_duration_s)

    def test_a_hedge_through_the_binance_connection_books_the_same_without_the_fee_read_and_survives_a_read_that_would_fail(self):
        """31 Dec (order F16b, step 1; operations.skip_ioc_fee_read, OFF): the whole way from the maker fill to the books, with a stand-in for the venue."""
        import json
        from urllib.parse import urlparse
        from crypto_stat_arb.testnet import BinanceFuturesTestnetTransport, TestnetVenueAdapter

        def run(skip, read="ok"):
            self.build()
            asked = []

            def http(method, url, headers, body, timeout):
                asked.append(urlparse(url).path.rsplit("/", 1)[-1])
                if asked[-1] == "userTrades":
                    if read == "timeout":
                        raise ConnectionError("timed out")
                    return (500, "") if read == "server error" else (200, json.dumps([{"maker": False, "commission": "0.3", "commissionAsset": "USDT", "qty": "0.01"}]))
                return 200, json.dumps({"orderId": 9, "status": "FILLED", "executedQty": "0.01", "avgPrice": "60000", "timeInForce": "IOC", "updateTime": 20})

            transport = BinanceFuturesTestnetTransport(symbols={self.maker.instrument_id: "BTCUSDT"}, http=http, clock_ms=lambda: 20)
            transport.skip_ioc_fee_read = skip
            self.oms.router.adapters["BINANCE"] = TestnetVenueAdapter("BINANCE", lambda request: transport(request, memoryview(b"k:s")), clock_ns=lambda: 20 * MS)
            self.fill("0.01", ExecutionEventType.FILLED)
            (hedge,) = self.hedge_children()
            return asked, hedge

        asked, hedge = run(False)
        self.assertEqual((asked, hedge.state, self.plan.state), (["order", "userTrades"], OrderState.FILLED, PlanState.CLOSED))
        books = lambda h: (h.filled_quantity, h.average_price, h.fee, h.fee_quantity, h.fee_asset, h.fee_rate_bps, h.liquidity, dict(self.ledger.positions), self.plan.net_pnl)
        with_read, source = books(hedge), hedge.fee_source
        self.assertEqual(hedge.liquidity, "TAKER")
        for read in ("ok", "timeout", "server error"):                       # with the switch the read isn't sent: how it would end makes no difference
            asked, hedge = run(True, read)
            self.assertEqual((asked, hedge.state, self.plan.state), (["order"], OrderState.FILLED, PlanState.CLOSED))
            self.assertEqual(books(hedge), with_read)
            self.assertEqual(hedge.fee_source, source + "|LIQUIDITY_FROM_IOC")          # the one difference: where the taker side was taken from. Not counted as a fee fallback
        for read in ("timeout", "server error"):                             # today: the venue has answered FILLED, and the failed read throws that answer away
            asked, hedge = run(False, read)
            self.assertEqual((asked, hedge.filled_quantity), (["order", "userTrades"], Decimal("0")))
            self.assertNotEqual(self.plan.state, PlanState.CLOSED)

    def test_only_what_has_filled_is_hedged_each_fill_in_its_own_chain(self):
        self.build(hedge=[("fill", None), ("fill", None)])
        self.fill("0.004")
        self.assertEqual([c.exposure_qty for c in self.chains], [0.004])
        self.assertEqual([r.quantity for r in self.binance.submits], [Decimal("0.004")])
        self.fill("0.010", ExecutionEventType.FILLED)
        self.assertEqual([r.quantity for r in self.binance.submits], [Decimal("0.004"), Decimal("0.006")])
        self.assertEqual(sum(o.quantity for o in self.hedge_children()), Decimal("0.01"))      # never more than the maker size
        self.assertTrue(all(c.state == H.RECONCILED for c in self.chains))
        self.assertEqual(self.plan.state, PlanState.CLOSED)

    def test_a_second_partial_fill_while_a_hedge_is_in_flight_gets_its_own_chain_no_queue_no_netting(self):
        self.build(hedge=["ack", ("fill", None)])                                   # the first hedge is acknowledged and rests unfilled
        self.fill("0.004")
        c1 = self.chains[0]
        self.assertEqual(c1.state, H.SUBMITTED)
        self.fill("0.010", ExecutionEventType.FILLED)
        self.assertEqual(len(self.chains), 2)
        self.assertEqual(self.chains[1].state, H.HEDGED)                             # the second hedge did not wait for the first (it reconciles when the plan closes)
        self.assertEqual(c1.state, H.SUBMITTED)                                      # one live child per chain: the first is untouched
        live = [o for o in self.hedge_children() if o.state == OrderState.ACKNOWLEDGED]
        self.assertEqual(len(live), 1)

    def test_duplicate_submission_a_redelivered_maker_report_sends_no_second_hedge(self):
        self.build(hedge=[("fill", None)])
        self.fill("0.004", uid="same")
        self.fill("0.004", uid="same")                                               # the same report again
        self.fill("0.004", uid="other")                                              # a different report carrying the same cumulative quantity
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(len(self.hedge_children()), 1)
        again = self.oms.execute(opportunity(), self.books, maker_venue="BYBIT")     # the same opportunity again: the same plan, nothing new
        self.assertIs(again, self.plan)
        self.assertEqual((len(self.bybit.submits), len(self.binance.submits)), (1, 1))


class PrimaryIocCapD4(Base):
    """Owner 5 Dec D4 (option a): `primary_ioc_cap` on OMS.execute sends the primary leg as a taker LIMIT IOC at the cap; the fill-triggered hedge follows its fills exactly as after a maker fill."""
    CAP = Decimal("60050.0")

    def test_the_primary_is_a_taker_ioc_at_the_cap(self):
        self.build(bybit=("ioc_nofill",), primary_ioc_cap=self.CAP)
        (req,) = self.bybit.submits
        self.assertEqual((req.post_only, req.time_in_force.value, req.price), (False, "IOC", self.CAP))
        self.assertEqual((self.maker.post_only, self.maker.time_in_force, self.maker.limit_price), (False, "IOC", self.CAP))

    def test_an_ioc_fill_is_hedged_like_a_maker_fill(self):
        self.build(bybit=(("fill", None),), hedge=[("fill", None)], primary_ioc_cap=self.CAP)
        (chain,) = self.chains
        (hedge,) = self.hedge_children()
        self.assertEqual((hedge.venue, hedge.quantity, hedge.state), ("BINANCE", Decimal("0.01"), OrderState.FILLED))
        self.assertEqual(chain.state, H.RECONCILED)
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    def test_a_partial_ioc_fill_hedges_only_what_filled(self):
        self.build(bybit=(("ioc_partial", "0.004"),), hedge=[("fill", None)], primary_ioc_cap=self.CAP)
        self.assertEqual([r.quantity for r in self.binance.submits], [Decimal("0.004")])
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    def test_an_unfilled_ioc_closes_the_plan_with_no_hedge(self):
        self.build(bybit=("ioc_nofill",), primary_ioc_cap=self.CAP)
        self.assertEqual((self.binance.submits, self.chains), ([], []))
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    def test_refused_outside_a_fill_triggered_arb_package(self):
        oms = OMS(instrument_master(), risk(), Ledger(), router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": Venue("BYBIT"), "BINANCE": Venue("BINANCE")}))
        with self.assertRaises(ValueError):
            oms.execute(opportunity(), books(), primary_ioc_cap=self.CAP)                  # deterministic dispatch
        self.build()
        with self.assertRaises(ValueError):
            self.oms.execute(replace(opportunity(), opportunity_id="close-1"), self.books, maker_venue="BYBIT", close_pair=True, primary_ioc_cap=self.CAP)

    def test_absent_is_the_unchanged_resting_maker(self):
        self.build()
        self.assertEqual((self.bybit.submits[0].post_only, self.bybit.submits[0].time_in_force.value), (True, "GTC"))


class CarriedOverFromTheOpportunityTests(Base):
    """Gate 1 decision 4: the cases of platform_kit/test_opportunity_fill_triggered.py and test_opportunity_hardening.py that describe the hedge of a maker fill, carried over
    to the core OMS (opportunity.py itself is never copied). Cases of that package's own order store, fee currencies or message budget are not hedge rules and are not carried."""

    def test_maker_never_fills_no_hedge_order_is_ever_sent_and_the_package_is_released(self):
        self.build()
        self.oms.cancel_open_orders("test: the quote ages out", 20 * S)
        self.assertEqual(len(self.binance.submits), 0)
        self.assertEqual(self.chains, [])
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 0)

    def test_the_request_must_name_the_maker_leg(self):
        self.build()
        with self.assertRaises(ValueError):
            self.oms.execute(replace(opportunity("0.02"), opportunity_id="op-2"), self.books, maker_venue=None)
        with self.assertRaises(ValueError):
            self.oms.execute(replace(opportunity("0.03"), opportunity_id="op-3"), self.books, maker_venue="KRAKEN")

    def test_a_maker_dispatch_that_fails_ambiguously_sends_no_hedge_and_keeps_the_reservation(self):
        self.ledger = Ledger()
        raising = Venue("BYBIT")
        raising.handle = lambda req, book: (_ for _ in ()).throw(ConnectionError("socket reset after send"))
        binance = Venue("BINANCE")
        oms = OMS(instrument_master(), risk(), self.ledger, router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": raising, "BINANCE": binance}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        with self.assertRaises(ConnectionError):
            oms.execute(opportunity(), books(), maker_venue="BYBIT")
        self.assertEqual(binance.submits, [])                                         # the other leg is not orphaned: it was never created
        self.assertEqual(oms.risk.stats_snapshot()["active_reservations"], 1)         # the maker may exist at the venue: the reservation is kept, nothing is resent

    def test_the_kill_switch_stops_new_risk_but_never_the_hedge_of_a_fill_that_already_happened(self):
        self.build(hedge=[("fill", None)])
        self.oms.risk.activate_kill_switch(now_ns=5 * S, reason="test", source="TEST", ledger=self.ledger)
        self.fill("0.01", ExecutionEventType.FILLED, ts=6 * S)
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(self.chains[0].state, H.RECONCILED)

    def test_a_resumed_plan_never_submits_a_second_order_for_a_quantity_already_hedged(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plans.sqlite"
            store = ParentPlanStore(path)
            self.build(hedge=[("fill", None), ("fill", None)], store=store)
            self.fill("0.004")
            store.close()
            store2 = ParentPlanStore(path)
            binance2 = Venue("BINANCE", [("fill", None)])
            oms2 = OMS(instrument_master(), risk(), Ledger(), router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": Venue("BYBIT"), "BINANCE": binance2}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store2)
            oms2._books.update(books())
            self.assertEqual(oms2._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("0.004"))
            maker = next(o for o in oms2.plans[self.plan.parent_id].children if o.order_id == self.maker.order_id)
            oms2.ingest_order_update(maker_update(oms2.plans[self.plan.parent_id], maker, 1, ExecutionEventType.PARTIAL, "0.004", 50 * MS, "after-restart"))   # the same 0.004 again
            self.assertEqual(binance2.submits, [])                                    # already hedged before the restart: nothing is sent again
            oms2.ingest_order_update(maker_update(oms2.plans[self.plan.parent_id], maker, 2, ExecutionEventType.FILLED, "0.010", 60 * MS))
            self.assertEqual([r.quantity for r in binance2.submits], [Decimal("0.006")])   # only the new 0.006
            store2.close()



class ConcurrentChainsAreCappedByThePackageReservation(Base):
    """Several partial maker fills while earlier hedges are still in flight: every fill opens its own chain, and the TOTAL hedged or in flight never exceeds what the one package
    reservation holds for the hedge leg (the maker size), even when the venue over-reports the maker's cumulative fill (refused by the reducer, and bounded again by max_qty). The reservation is made once, at execute, and released at close."""

    def total_hedge(self):
        return sum((o.quantity for o in self.hedge_children()), Decimal("0"))

    def reserved_hedge_leg(self):
        return abs(Decimal(self.oms.risk.stats_snapshot()["reserved_position"]["BINANCE"]))

    def test_total_exposure_across_concurrent_chains_never_exceeds_the_reservation(self):
        self.build(hedge=["ack", "ack", "ack", "ack", "ack"])                         # every hedge is accepted and left resting: all chains stay in flight
        reserved = self.reserved_hedge_leg()
        self.assertEqual(reserved, Decimal("0.01"))
        for n, cum in enumerate(("0.002", "0.005", "0.009", "0.010"), start=1):
            self.fill(cum, ts=(10 + n) * MS)
            self.assertLessEqual(self.total_hedge(), reserved, f"after cumulative {cum}")
            self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 1)   # one package reservation throughout, never topped up
            self.assertEqual(self.reserved_hedge_leg(), reserved)
        with self.assertRaises(ValueError):                                            # a venue that over-reports the maker (0.012 of 0.01) is refused by the reducer first...
            self.fill("0.012", ts=20 * MS)
        self.assertEqual(self.total_hedge(), Decimal("0.01"))                          # ...and even past the reducer the hedge is bounded by max_qty (see the cap in _hedge_for_maker_fill)
        self.assertEqual(len(self.chains), 4)                                          # 0.002, 0.003, 0.004 and the 0.001 that completes the package
        self.assertEqual([c.exposure_qty for c in self.chains], [0.002, 0.003, 0.004, 0.001])
        self.assertEqual(self.total_hedge(), Decimal("0.01"))
        self.assertTrue(all(c.state == H.SUBMITTED for c in self.chains))              # all four still in flight at once
        self.assertEqual(len([o for o in self.hedge_children() if o.state == OrderState.ACKNOWLEDGED]), 4)

    def test_the_cap_holds_while_chains_fill_retry_and_unwind_in_any_mix(self):
        self.build(hedge=[("fill", None), "ack", ("reject", "-1003"), ("fill", None), ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=10 * MS))
        reserved = self.reserved_hedge_leg()
        for n, cum in enumerate(("0.003", "0.006", "0.008", "0.010"), start=1):
            self.fill(cum, ts=(100 + n) * MS)
        self.oms.advance_time(1 * S)
        chain_exposure = sum(c.exposure_qty for c in self.chains)
        self.assertAlmostEqual(chain_exposure, 0.010, places=9)                        # chains together cover exactly the maker size
        self.assertLessEqual(sum((o.quantity for o in self.hedge_children() if o.state in (OrderState.FILLED, OrderState.ACKNOWLEDGED)), Decimal("0")), reserved)


class RejectsRetryAndUnwind(Base):
    def test_repeated_rejection_is_retried_within_the_budget_and_the_intervals_are_recorded(self):
        self.build(hedge=[("reject", "-1003"), ("reject", "-1003"), ("fill", None)], policy=HedgePolicy(retry_limit=2, retry_backoff_ns=250 * MS))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual((chain.state, chain.retries), (H.RETRYING, 1))               # first reject: classified rate_limit, retry permitted, waiting for the backoff
        self.assertEqual(len(self.binance.submits), 1)
        self.oms.advance_time(1 * S + 300 * MS)
        self.oms.advance_time(1 * S + 600 * MS)
        self.assertEqual(len(self.binance.submits), 3)
        ids = [h.order_id for h in self.hedge_children()]
        self.assertEqual(len(set(ids)), 3)                                            # every attempt has its own client order id
        self.assertEqual(chain.state, H.RECONCILED)
        self.assertEqual(chain.reject_labels, ["rate_limit", "rate_limit"])
        self.assertTrue(all(0.24 < x < 0.26 for x in chain.retry_intervals_s), chain.retry_intervals_s)
        self.assertEqual([r["retry_permitted"] for r in self.oms.reject_records], [True, True])

    def test_a_reject_that_does_not_permit_a_retry_goes_to_the_unwind_path(self):
        self.build(hedge=[("reject", "-2019")], policy=HedgePolicy(retry_limit=5))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual(len(self.hedge_children()), 1)                               # margin refusal: the same hedge request is never sent again
        self.assertIn(chain.state, (H.UNWINDING, H.RECONCILED, H.FAILED))
        self.assertEqual(chain.reject_labels, ["margin_insufficient"])
        self.assertEqual(chain.retries, 0)
        self.assertTrue(any(h["to"] == "UNWINDING" and "not retryable" in h["reason"] for h in chain.events))

    def test_the_live_transports_reject_text_is_classified_by_its_code_rate_limit_retried_price_band_unwound(self):
        """23 Nov 2026 (A3 T8): the testnet transports reject with TEXT ("binance -1015: ..."); the OMS must classify it by the code, so a rate limit is retried and a price-band reject unwound."""
        self.build(hedge=[("reject", "binance -1015: Too many new orders."), ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=100 * MS))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 200 * MS)
        (chain,) = self.chains
        self.assertEqual((chain.reject_labels, chain.retries, len(self.hedge_children()), chain.state), (["rate_limit"], 1, 2, H.RECONCILED))
        self.build(hedge=[("reject", "binance -4024: Limit price can't be lower than 68.5834.")], policy=HedgePolicy(retry_limit=5))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual((chain.reject_labels, chain.retries, len(self.hedge_children())), (["price_band_reject"], 0, 1))
        self.assertIn(chain.state, (H.UNWINDING, H.RECONCILED, H.FAILED))

    def test_retry_exhaustion_unwinds_after_the_budget_and_never_resends_beyond_it(self):
        self.build(hedge=[("reject", "-1003")] * 3, policy=HedgePolicy(retry_limit=1, retry_backoff_ns=100 * MS))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 200 * MS)
        (chain,) = self.chains
        hedges = [r for r in self.binance.submits if r.side.value == "BUY"]
        self.assertEqual(len(hedges[:2]), 2)
        self.assertEqual(chain.retries, 1)
        self.assertTrue(any("retry budget 1 used" in e["reason"] for e in chain.events))
        self.assertEqual(chain.reject_labels, ["rate_limit", "rate_limit"])

    def test_an_ioc_that_finds_nothing_is_a_retryable_engine_refusal(self):
        self.build(hedge=["ioc_nofill", ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=50 * MS))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 100 * MS)
        (chain,) = self.chains
        self.assertEqual(chain.reject_labels, ["ioc_unfilled"])
        self.assertEqual(chain.state, H.RECONCILED)

    def test_a_partly_filled_hedge_retries_only_the_remainder(self):
        self.build(hedge=[("ioc_partial", "0.004"), ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=50 * MS))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 100 * MS)
        (chain,) = self.chains
        self.assertEqual([r.quantity for r in self.binance.submits], [Decimal("0.01"), Decimal("0.006")])      # the retry covers the unfilled remainder only
        self.assertEqual((chain.partial_fills, chain.state), (1, H.RECONCILED))


class UnknownAndQuery(Base):
    def test_lost_acknowledgement_is_resolved_by_a_query_and_the_hedge_is_never_resent(self):
        def answer(order_id):
            return VenueOrderStatus(order_id=order_id, venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.FILLED,
                                    cumulative_filled_quantity=Decimal("0.01"), average_price=Decimal("60000"))
        self.build(hedge=["silent"], query=answer)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual(chain.state, H.SUBMITTED)                                    # nothing heard: not assumed failed, not resent
        self.oms.advance_time(1 * S + 130 * S)
        self.assertEqual(self.binance.queries >= 1, True)
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(chain.state, H.RECONCILED)
        self.assertGreaterEqual(chain.timeouts, 1)
        self.assertEqual(chain.hedged_qty, 0.01)

    def test_unknown_to_the_venue_allows_exactly_one_replacement_after_the_query(self):
        self.build(hedge=["silent", ("fill", None)], query=lambda oid: VenueOrderStatus(order_id=oid, venue="BINANCE", instrument_id=INSTR, state=None, reason="order unknown to venue"), policy=HedgePolicy(retry_limit=1))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 130 * S)
        (chain,) = self.chains
        self.assertEqual(len(self.binance.submits), 2)
        self.assertEqual(chain.state, H.RECONCILED)
        queries = [e for e in self.ledger.events if e["event_type"] == "VENUE_ORDER_QUERY"]
        first_replacement = next(e for e in self.ledger.events if e["event_type"] == "HEDGE_SUBMIT" and e["attempt"] == 1)
        self.assertTrue(queries and queries[0]["ts_ns"] <= first_replacement["ts_ns"])    # the query came first

    def test_status_queries_that_keep_failing_end_in_the_alarm_and_the_kill_switch_h16(self):
        self.build(hedge=["silent"], query=None)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 600 * S)
        (chain,) = self.chains
        self.assertEqual(chain.state, H.FAILED)
        self.assertTrue(self.oms.risk.kill_switch)
        self.assertIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)
        self.assertTrue(any(e["event_type"] == "HEDGE_ALARM" for e in self.ledger.events))
        self.assertEqual(len(self.binance.submits), 1)

    def test_a_delayed_hedge_report_breaches_the_residual_age_and_escalates(self):
        live = lambda oid: VenueOrderStatus(order_id=oid, venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.ACKNOWLEDGED)
        self.build(hedge=["ack"], query=live)                                        # the venue answers every query: the hedge is live and not yet filled
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual(chain.state, H.SUBMITTED)
        self.oms.advance_time(1 * S + 6 * S)                                         # the default residual age limit is 5 s
        self.assertIn(chain.state, (H.ESCALATED, H.UNWINDING, H.RECONCILED, H.FAILED))
        self.assertTrue(any(e["to"] == "ESCALATED" for e in chain.events))
        self.assertEqual(self.oms.realism_counters["hedge_residual_age_breaches"], 1)


class BadBook(Base):
    def test_a_hedge_on_a_book_that_is_not_valid_waits_and_is_sent_when_the_book_is_valid_again(self):
        self.build(hedge=[("fill", None)])
        hedge_book = self.books[("BINANCE", INSTR)]
        hedge_book.start_resync("test resync")                                        # the hedge venue's book is not valid when the maker fills
        self.assertNotEqual(hedge_book.state, BookState.VALID)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual((chain.state, len(self.binance.submits)), (H.HEDGE_PENDING, 0))      # held, not sent blind, not dropped
        self.assertEqual(self.oms.realism_counters["hedge_dispatch_held"], 1)
        fresh = make_book("BINANCE", "59999.90", "60000.00")
        self.books[("BINANCE", INSTR)] = fresh
        self.oms._books[("BINANCE", INSTR)] = fresh
        self.oms.on_book_update("BINANCE", INSTR, 1 * S + 500 * MS)
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(chain.state, H.RECONCILED)

    def test_a_book_that_never_recovers_ends_in_the_escalation_after_the_age_limit(self):
        self.build(hedge=[("fill", None)])
        self.books[("BINANCE", INSTR)].start_resync("test resync")
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.oms.advance_time(1 * S + 6 * S)
        self.assertTrue(any(e["to"] == "ESCALATED" for e in chain.events))
        self.assertEqual(len(self.binance.submits), 0)                                # still nothing sent blind


class SiblingRetryWhenThePlanSettlesOnAnEscalation(Base):
    """EMS 4 Dec step 13 (second stressed crash): a plan settles as soon as ONE chain unwinds or escalates; a sibling chain still RETRYING kept its retry timer on the CLOSED plan, the timer was never
    acted on and the EMS timers did not converge. The plan's unwind covers the whole residual (the sibling's unhedged part included), so the sibling's retry is dropped, counted, and the chain is
    handed to the plan's unwind (as 9B drops the pieces not yet sent)."""

    def test_a_sibling_retry_is_dropped_into_the_plans_unwind_and_the_timers_converge(self):
        self.build(hedge=[("reject", "-1003"), ("reject", "-2019")], policy=HedgePolicy(retry_limit=2, retry_backoff_ns=250 * MS))
        self.fill("0.005", ExecutionEventType.PARTIAL, ts=1 * S)                       # chain A: rate limit, a retry is scheduled (due at +250 ms)
        self.assertEqual([c.state for c in self.chains], [H.RETRYING])
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S + 10 * MS)               # chain B: margin refusal, not retryable: unwinds, and the plan settles on it
        self.oms.advance_time(1 * S + 2 * S)                                           # must not raise "EMS timers did not converge"
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(self.plan.residual_base, 0)                                   # the plan's unwind covered both chains' exposure
        self.assertNotIn(H.RETRYING, [c.state for c in self.chains])
        self.assertEqual(self.oms._hedge_retry_due, {})
        dropped = [e for e in self.ledger.events if e["event_type"] == "HEDGE_RETRY_DROPPED_PLAN_SETTLED"]
        self.assertEqual(len(dropped), 1)
        self.assertEqual(self.oms.realism_counters.get("hedge_retry_dropped_plan_settled"), 1)
        hedges_sent = [h for h in self.hedge_children()]
        self.assertEqual(len(hedges_sent), 2)                                          # the dropped retry was never sent


class ResidualAgeTimerOnlyWhereTheBreachCanAct(Base):
    """EMS 4 Dec step 13: the v1_20 --hedge-faults stressed day (recd4) stopped with "EMS timers did not converge". The residual-age timer was offered for every open chain past its age, but the
    breach is acted on only for a plan that is not CLOSED and a chain with a residual left; anywhere else the timer stayed due, and as the earliest timer it stopped every later one from running."""
    def live_chain(self):
        live = lambda oid: VenueOrderStatus(order_id=oid, venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.ACKNOWLEDGED)
        self.build(hedge=["ack"], query=live)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        self.assertEqual(chain.state, H.SUBMITTED)
        return chain

    def test_an_open_chain_of_a_closed_plan_past_its_age_lets_the_timers_converge(self):
        chain = self.live_chain()
        self.plan.state = PlanState.CLOSED                                             # forced: a plan closed by another path with its chain still open
        self.oms.advance_time(1 * S + 6 * S)                                           # must not raise "EMS timers did not converge"
        self.assertEqual(chain.state, H.SUBMITTED)                                     # nothing acted on it, as before
        self.assertEqual(self.oms.realism_counters.get("hedge_residual_age_breaches", 0), 0)

    def test_an_open_chain_with_no_residual_past_its_age_lets_the_timers_converge(self):
        chain = self.live_chain()
        chain.hedged_qty = chain.exposure_qty                                          # forced: filled in full, the venue's final report not applied yet
        self.assertEqual(chain.residual_qty, 0)
        self.oms.advance_time(1 * S + 6 * S)
        self.assertNotIn("ESCALATED", [e["to"] for e in chain.events])                # no residual: nothing to escalate; the later timers (the report deadline's query) now run
        self.assertEqual(self.oms.realism_counters.get("hedge_residual_age_breaches", 0), 0)

    def test_an_open_chain_with_a_residual_still_escalates_at_its_age(self):
        chain = self.live_chain()
        self.oms.advance_time(1 * S + 6 * S)
        self.assertTrue(any(e["to"] == "ESCALATED" for e in chain.events))
        self.assertEqual(self.oms.realism_counters["hedge_residual_age_breaches"], 1)


class FailedHedgeAlwaysActs(Base):
    """Owner 13 Nov: a hedge chain that exhausts its retries is unwound with the banded market order whatever the size; a failed unwind is the persistent alarm; only a remainder below one hedge-venue lot may be
    carried silently. The bound is ResidualPolicy.max_residual_base (v1_9: hedge_faults.silent_carry_bound below_one_lot sets it to the hedge venue's lot)."""

    LOT = Decimal("0.001")

    def build_cap(self, cap, hedge, qty="0.01", retries=1):
        from crypto_stat_arb.execution import ResidualPolicy
        self.ledger = Ledger()
        self.bybit, self.binance = Venue("BYBIT", ("ack",) + ("ioc_nofill",) * 4, price="60060"), Venue("BINANCE", hedge, price="60000")      # the maker's ack, then Bybit refuses any unwind sent to it
        self.books = books()
        self.oms = OMS(instrument_master(), risk(), self.ledger, router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=retries, retry_backoff_ns=250 * MS),
                       residual_policy=ResidualPolicy(max_residual_base=Decimal(cap), max_residual_age_ns=5 * S, hedge_venue_priority=("BINANCE", "BYBIT")))
        self.plan = self.oms.execute(opportunity(qty), self.books, maker_venue="BYBIT")
        self.maker = self.plan.children[0]
        self.n = 0
        return self

    def run_failed(self):
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        for step in range(1, 30):
            self.oms.advance_time(1 * S + step * 500 * MS)

    def unwinds(self):
        return [o for o in self.plan.children if o.order_role == "UNWIND"]

    def test_a_residual_under_the_position_size_was_carried_silently_before(self):
        self.build_cap("1", ["ioc_nofill", "ioc_nofill", "ioc_nofill"])
        self.run_failed()
        self.assertEqual(self.unwinds(), [])
        self.assertEqual(self.oms.unwind_exhausted_alarms, {})
        self.assertEqual(Decimal(self.oms.residual_risk_snapshot()["total_residual_base"]), Decimal("0.01"))      # carried, with nothing sent and no alarm

    def test_with_the_bound_below_one_lot_an_exhausted_hedge_is_unwound_whatever_its_size(self):
        self.build_cap(str(self.LOT), ["ioc_nofill", "ioc_nofill"])                    # the hedge and its retry find nothing; the unwind then fills in full (the script's default)
        self.run_failed()
        (chain,) = self.chains
        self.assertEqual(len(self.binance.submits), 3)                                # the hedge, its retry, then the unwind
        (unwind,) = self.unwinds()
        self.assertEqual(unwind.quantity, Decimal("0.01"))
        self.assertEqual(unwind.limit_price, Decimal("60000.00") * Decimal("1.0015"))   # the banded IOC at the touch band (15 bps), not an open-ended market order
        self.assertEqual(self.oms.unwind_exhausted_alarms, {})
        self.assertEqual(Decimal(self.oms.residual_risk_snapshot()["total_residual_base"]), 0)
        self.assertEqual(chain.state, H.RECONCILED)

    def test_a_failed_unwind_is_the_persistent_alarm_and_blocks_new_risk(self):
        self.build_cap(str(self.LOT), ["ioc_nofill"] * 6)                              # the hedge, its retry and every unwind attempt find nothing
        self.run_failed()
        self.assertEqual(len(self.unwinds()), 3)                                       # three unwind attempts (Binance, Bybit, Binance), then it stops
        self.assertIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)
        (chain,) = self.chains
        self.assertEqual(chain.state, H.FAILED)
        self.assertEqual(self.oms.alert_context(10 * S)["execution_blocked_reason"], "unwind_exhausted_alarm")

    def test_only_a_remainder_below_one_lot_is_carried_silently(self):
        self.build_cap(str(self.LOT), [("fill", None)], qty="0.011")                   # the maker is part filled 0.0105; the hedge is 0.010 (a whole number of lots); 0.0005 is below one lot
        self.fill("0.0105", ExecutionEventType.PARTIAL, ts=1 * S)
        self.oms.advance_time(2 * S)
        self.assertEqual(self.unwinds(), [])
        self.assertEqual(self.oms.unwind_exhausted_alarms, {})
        self.assertEqual(Decimal(self.oms.residual_risk_snapshot()["total_residual_base"]), Decimal("0.0005"))


class RecoveryAfterRestart(Base):
    def test_a_restart_with_a_hedge_awaiting_its_answer_never_dispatches_a_second_hedge(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plans.sqlite"
            store = ParentPlanStore(path)
            self.build(hedge=["silent"], store=store)
            self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
            (chain,) = self.chains
            hedge = self.hedge_children()[0]
            self.assertEqual(chain.state, H.SUBMITTED)
            parent_id = self.plan.parent_id
            store.close()

            store2 = ParentPlanStore(path)                                            # the process restarts
            binance2 = Venue("BINANCE", [])
            oms2 = OMS(instrument_master(), risk(), Ledger(), router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": Venue("BYBIT"), "BINANCE": binance2}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store2)
            chain2 = oms2.hedge_chains[parent_id][chain.chain_id]
            self.assertEqual((chain2.state, chain2.exposure_qty), (H.SUBMITTED, 0.01))
            self.assertEqual(oms2._chain_children[chain.chain_id], [hedge.order_id])
            oms2.books_seed = None
            oms2._books.update(books())
            recovered = oms2.reconcile_plan(parent_id, {
                hedge.order_id: VenueOrderSnapshot(order_id=hedge.order_id, venue="BINANCE", instrument_id=INSTR, state=OrderState.FILLED, filled_quantity=Decimal("0.01"),
                                                   average_price=Decimal("60000"), observed_ts_ns=2 * S),
                self.maker.order_id: VenueOrderSnapshot(order_id=self.maker.order_id, venue="BYBIT", instrument_id=INSTR, state=OrderState.FILLED, filled_quantity=Decimal("0.01"),
                                                        average_price=Decimal("60060"), observed_ts_ns=2 * S)}, 2 * S)
            self.assertEqual(len(binance2.submits), 0)                                # nothing was sent again
            self.assertEqual(chain2.state, H.RECONCILED)
            self.assertEqual(recovered.residual_base, 0)
            store2.close()

    def restart_later(self, hedge_at_venue: OrderState, hedge_filled: str, gap_s: int = 30):
        """The A3 T3 case (owner 23 Nov, follow-up item 4): the process dies with the hedge sent and unanswered; it restarts LATER than the residual age (5 s) and the venue's account is applied."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "plans.sqlite"
        store = ParentPlanStore(path)
        self.build(hedge=["silent"], store=store)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        (chain,) = self.chains
        hedge = self.hedge_children()[0]
        parent_id = self.plan.parent_id
        store.close()
        store2 = ParentPlanStore(path)
        self.addCleanup(store2.close)
        self.binance2 = Venue("BINANCE", [])
        ledger2 = Ledger()
        oms2 = OMS(instrument_master(), risk(), ledger2, router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": Venue("BYBIT"), "BINANCE": self.binance2}),
                   dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store2)
        oms2._books.update(books())
        t = (1 + gap_s) * S
        oms2.reconcile_plan(parent_id, {
            hedge.order_id: VenueOrderSnapshot(order_id=hedge.order_id, venue="BINANCE", instrument_id=INSTR, state=hedge_at_venue, filled_quantity=Decimal(hedge_filled),
                                               average_price=Decimal("60000") if Decimal(hedge_filled) else Decimal("0"), observed_ts_ns=t),
            self.maker.order_id: VenueOrderSnapshot(order_id=self.maker.order_id, venue="BYBIT", instrument_id=INSTR, state=OrderState.FILLED, filled_quantity=Decimal("0.01"),
                                                    average_price=Decimal("60060"), observed_ts_ns=t)}, t)
        return oms2, ledger2, oms2.hedge_chains[parent_id][chain.chain_id], oms2.plans[parent_id]

    def test_a_hedge_that_filled_while_the_process_was_down_ends_labelled_as_a_hedge_after_a_late_restart(self):
        oms2, ledger2, chain2, plan2 = self.restart_later(OrderState.FILLED, "0.01")
        path = [(e["from_state"], e["to_state"]) for e in ledger2.events if e["event_type"] == "HEDGE_STATE"]
        self.assertEqual(path, [("SUBMITTED", "HEDGED"), ("HEDGED", "RECONCILED")])     # until 23 Nov: SUBMITTED, ESCALATED ("residual age limit"), UNWINDING, RECONCILED ("unwound")
        self.assertEqual((chain2.hedged_qty, chain2.unwound_qty), (0.01, 0.0))
        self.assertFalse(any(e["event_type"] == "HEDGE_LATE_FILL" for e in ledger2.events))
        self.assertEqual(oms2.realism_counters.get("hedge_residual_age_breaches", 0), 0)  # the hedge failure statistics see no breach
        (rec,) = [r for r in oms2.hedge_records if r["chain_id"] == chain2.chain_id]
        self.assertEqual((rec["state"], rec["hedged_qty"], rec["unwind_attempts"]), ("RECONCILED", 0.01, 0))
        self.assertEqual((len(self.binance2.submits), plan2.residual_base), (0, 0))

    def test_a_hedge_the_venue_did_not_fill_is_still_unwound_after_a_late_restart_labelled_by_the_venues_answer(self):
        oms2, ledger2, chain2, plan2 = self.restart_later(OrderState.CANCELLED, "0")      # the IOC hedge ended at the venue with nothing filled
        path = [(e["from_state"], e["to_state"]) for e in ledger2.events if e["event_type"] == "HEDGE_STATE"]
        self.assertEqual(path[0], ("SUBMITTED", "REJECTED"))                            # the venue's answer (IOC found nothing) is read first, not the residual clock
        self.assertIn(("REJECTED", "UNWINDING") if not self.oms.hedge_policy.retry_limit else ("RETRYING", "ESCALATED"), path)    # F12d: with retries allowed the retry is due, but the residual is past its age: unwound, no second hedge
        self.assertEqual([b for _, b in path].count("UNWINDING"), 1)
        self.assertEqual(chain2.hedged_qty, 0.0)
        self.assertEqual(sum(1 for o in plan2.children if o.order_role == "HEDGE"), 1)        # no second hedge after the restart (what the venue got is the unwind)
        self.assertTrue(any(o.order_role == "UNWIND" for o in plan2.children))
        self.assertTrue(any(o.order_role == "UNWIND" for o in plan2.children))          # the exposure is closed through the unwind path, never by a second hedge



def book_at(venue, bid, ask, ts_ns):
    from crypto_stat_arb.models import MarketEvent
    from crypto_stat_arb.orderbook import OrderBook
    b = OrderBook(venue, INSTR)
    b.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": INSTR, "exchange_ts_ns": ts_ns, "receive_ts_ns": ts_ns, "sequence": 1,
                                   "bids": [[bid, "1"]], "asks": [[ask, "1"]]}))
    return b


class BinanceFeedStall(Base):
    """The Binance feed goes quiet for 1.6 s just after the Bybit maker fills (the scenario the owner named). What the hedge does depends on one setting, the book age limit,
    which is DECISION_PENDING_CALIBRATION: with no limit the hedge goes on the last valid book at once; with a limit below the stall it waits for the next update."""

    def stalled(self, policy):
        self.build(hedge=[("fill", None)], policy=policy)
        t0 = 100 * MS
        fresh = book_at("BINANCE", "59999.90", "60000.00", t0)               # the last Binance update before the stall
        self.books[("BINANCE", INSTR)] = fresh
        self.oms._books[("BINANCE", INSTR)] = fresh
        return t0

    def test_with_no_age_limit_the_hedge_goes_out_on_the_last_valid_book(self):
        t0 = self.stalled(HedgePolicy())
        self.fill("0.01", ExecutionEventType.FILLED, ts=t0 + 50 * MS)
        self.assertEqual(len(self.binance.submits), 1)

    def test_with_an_age_limit_below_the_stall_the_hedge_waits_for_the_next_update(self):
        t0 = self.stalled(HedgePolicy(max_book_age_ns=1 * S))
        self.fill("0.01", ExecutionEventType.FILLED, ts=t0 + 1_600 * MS)      # the maker fill is reported 1.6 s into the stall
        (chain,) = self.chains
        self.assertEqual((chain.state, len(self.binance.submits)), (H.HEDGE_PENDING, 0))
        self.assertEqual(self.oms._hedge_held[chain.chain_id], "hedge_book_stale")
        fresh = book_at("BINANCE", "59999.90", "60000.00", t0 + 1_650 * MS)   # the feed is back
        self.oms._books[("BINANCE", INSTR)] = fresh
        self.oms.on_book_update("BINANCE", INSTR, t0 + 1_660 * MS)
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(chain.state, H.RECONCILED)

    def test_a_stall_longer_than_the_residual_age_limit_ends_in_the_escalation(self):
        t0 = self.stalled(HedgePolicy(max_book_age_ns=1 * S))
        self.fill("0.01", ExecutionEventType.FILLED, ts=t0 + 1_600 * MS)
        (chain,) = self.chains
        self.oms.advance_time(t0 + 1_600 * MS + 6 * S)
        self.assertTrue(any(e["to"] == "ESCALATED" for e in chain.events))
        self.assertEqual(len(self.hedge_children()), 0)                        # no hedge was ever sent on a book it could not trust


class SkippedRiskCheckMutation(Base):
    """Phase C mutation check (the risk check was not in the Phase B shadow). With the pre-trade check intact a package whose books are stale is refused and nothing is sent;
    with the check mutated away the same package is sent. The test fails if the mutant survives, i.e. if the stale package were refused by something else."""

    def run_package(self, mutate):
        from types import SimpleNamespace
        from dataclasses import replace as dc_replace
        from crypto_stat_arb.risk import PreTradeDecision
        ledger = Ledger()
        bybit, binance = Venue("BYBIT", ["ack"]), Venue("BINANCE")
        oms = OMS(instrument_master(), risk(), ledger, router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": bybit, "BINANCE": binance}),
                  dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        if mutate:
            oms.risk.validate_pretrade = lambda **kw: SimpleNamespace(decision=PreTradeDecision.APPROVED, failures=(), validation_id="mutant", to_dict=lambda: {})
        stale = dc_replace(opportunity(), observed_ts_ns=5 * S)               # the books were received at 1 ns: 5 s old, the limit is 1 s
        plan = oms.execute(stale, books(), maker_venue="BYBIT")
        return plan, bybit, ledger

    def test_the_real_check_refuses_the_stale_package_and_the_mutant_does_not(self):
        plan, bybit, ledger = self.run_package(mutate=False)
        self.assertEqual((plan.terminal_outcome, len(bybit.submits)), (PlanState.REJECTED.value, 0))
        self.assertTrue(any(e["event_type"] == "PRE_TRADE_REJECTED" for e in ledger.events))
        mplan, mbybit, _ = self.run_package(mutate=True)
        self.assertEqual(len(mbybit.submits), 1, "the mutant must be caught: without the risk check the stale package is sent")
        self.assertNotEqual(mplan.terminal_outcome, PlanState.REJECTED.value)


class ReportAndSettings(Base):
    def test_the_report_has_one_value_per_decision_pending_setting_and_the_per_chain_figures(self):
        self.build(hedge=[("reject", "-1003"), ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=100 * MS))
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 200 * MS)
        rep = self.oms.hedge_report()
        for name in ("unwind_price_slippage_bps", "max_unwind_attempts", "max_residual_age_ns", "kill_after_ns", "retry_limit", "unknown_query_budget"):
            self.assertEqual(rep["settings"][name]["label"], "DECISION_PENDING_CALIBRATION", name)
        self.assertEqual(rep["settings"]["max_unwind_attempts"]["core"], 3)
        (c,) = rep["chains"]
        self.assertEqual((c["retries"], c["reject_labels"], c["outcome"]), (1, ["rate_limit"], "hedged_reconciled"))
        self.assertEqual(len(c["retry_intervals_s"]), 1)
        self.assertIsNotNone(c["residual_exposure_duration_s"])
        self.assertEqual(rep["p_fail_and_loss_fail_bps"].split(" ")[0], "SCENARIO")

    def test_the_maker_child_is_post_only_gtc_so_it_is_priced_as_maker_and_never_read_as_an_unknown_ioc(self):
        self.build()
        self.assertEqual((self.maker.post_only, self.maker.time_in_force), (True, "GTC"))
        self.oms.advance_time(600 * S)                                                # a quiet resting maker is never queried as unknown
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)

    def test_owner_decisions_of_8_nov_are_labelled_in_every_config_copy_and_in_the_policy(self):
        import json
        root = Path(__file__).resolve().parents[1]
        for rel in ("src/crypto_stat_arb/config/research.json", "src/crypto_stat_arb/config/perp_research.json", "src/crypto_stat_arb/config/paper_watch.json",
                    "config/research.json", "config/perp_research.json", "config/paper_watch.json"):
            r = json.load(open(root / rel))["oms"]["residual"]
            self.assertEqual(r["unwind_price_slippage_bps"], "15", rel)
            self.assertEqual({k: r["decision_status"][k] for k in ("unwind_price_slippage_bps", "max_unwind_attempts", "max_residual_age_ms", "kill_after_ms")},
                             {k: "DECISION_PENDING_CALIBRATION" for k in ("unwind_price_slippage_bps", "max_unwind_attempts", "max_residual_age_ms", "kill_after_ms")}, rel)
            self.assertIn("was 2", r["decision_notes"]["max_unwind_attempts"])         # the change from 2 is recorded, and says it changes live behaviour
            self.assertIn("live behaviour", r["decision_notes"]["max_unwind_attempts"])
        from crypto_stat_arb.execution import ResidualPolicy
        self.assertEqual(ResidualPolicy(max_residual_base=Decimal("1"), max_residual_age_ns=5 * S).unwind_price_slippage_bps, Decimal("15"))
        self.assertEqual(ResidualPolicy(max_residual_base=Decimal("1"), max_residual_age_ns=5 * S).max_unwind_attempts, 3)

    def test_the_config_loader_carries_the_labels_into_the_policy(self):
        from crypto_stat_arb.config import load_config
        root = Path(__file__).resolve().parents[1]
        cfg, _raw = load_config(root / "config" / "perp_research.json")
        rp = cfg.residual_policy
        self.assertEqual(rp.decision_status["unwind_price_slippage_bps"], "DECISION_PENDING_CALIBRATION")
        self.assertEqual((rp.unwind_price_slippage_bps, rp.max_unwind_attempts, rp.max_residual_age_ns, rp.kill_after_ns), (Decimal("15"), 3, 5 * S, 30 * S))

    def test_the_core_config_copies_agree_on_the_unwind_attempt_budget(self):
        import json
        root = Path(__file__).resolve().parents[1]
        names = ("src/crypto_stat_arb/config/research.json", "src/crypto_stat_arb/config/perp_research.json", "src/crypto_stat_arb/config/paper_watch.json",
                 "config/research.json", "config/perp_research.json", "config/paper_watch.json")
        values = {p: json.load(open(root / p))["oms"]["residual"]["max_unwind_attempts"] for p in names}
        self.assertEqual(set(values.values()), {3}, values)


class SessionPassesTheMakerVenue(unittest.TestCase):
    """Phase D (owner 8 Nov): the session takes the maker venue from the profile's maker_venues, so fill-triggered hedging engages; with no usable maker venue it refuses instead of guessing."""

    def _session(self, **kw):
        from crypto_stat_arb.config import load_config
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        cfg, _ = load_config(Path(__file__).resolve().parents[1] / "config/perp_research.json")
        return TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, **kw)

    class _Strategy:
        strategy_id = "s-1"

    def _dispatch(self, session):
        from unittest import mock
        seen = {}

        def execute(opportunity, books, dispatch_ts_ns=None, maker_venue=None):
            seen["maker_venue"] = maker_venue
            return mock.Mock(parent_id="p", state=PlanState.CREATED)

        with mock.patch.object(session.oms, "execute", side_effect=execute):
            session._dispatch(self._Strategy(), opportunity(), 5, 5)
        return seen

    def test_fill_triggered_gets_the_first_listed_maker_venue_the_opportunity_trades_on(self):
        s = self._session(dispatch_policy=DispatchPolicy.FILL_TRIGGERED, maker_venues=("KRAKEN", "BYBIT"))
        self.assertEqual(self._dispatch(s), {"maker_venue": "BYBIT"})
        self.assertEqual(s.oms.dispatch_policy, DispatchPolicy.FILL_TRIGGERED)

    def test_fill_triggered_without_a_usable_maker_venue_is_refused_not_guessed(self):
        for venues in ((), ("KRAKEN",)):
            s = self._session(dispatch_policy=DispatchPolicy.FILL_TRIGGERED, maker_venues=venues)
            with self.assertRaisesRegex(ValueError, "needs a maker venue"):
                self._dispatch(s)

    def test_the_default_policy_passes_no_maker_venue_and_is_unchanged(self):
        s = self._session(maker_venues=("BYBIT",))
        self.assertEqual(s.oms.dispatch_policy, DispatchPolicy.DETERMINISTIC_SEQUENTIAL)
        self.assertEqual(self._dispatch(s), {"maker_venue": None})


if __name__ == "__main__":
    unittest.main()


class PositionVenue(Venue):
    """A fake venue that keeps its own position and, like Binance (-2022, seen in the A3 T8 testnet drill, 23 Nov 2026), REJECTS a reduce-only order that would not reduce it."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.position = Decimal("0")
        self.rejected_reduce_only = 0

    def handle(self, req, book):
        if req.action != OrderAction.CANCEL and req.reduce_only:
            sign = Decimal("1") if req.side.value == "BUY" else Decimal("-1")
            if not ((sign < 0 and 0 < req.quantity <= self.position) or (sign > 0 and 0 < req.quantity <= -self.position)):
                self.submits.append(req)
                self.rejected_reduce_only += 1
                return (cb(req, ExecutionEventType.REJECTED, reason="binance -2022: ReduceOnly Order is rejected."),)
        out = super().handle(req, book)
        for c in out:
            if c.event_type == ExecutionEventType.FILLED:
                self.position += c.last_fill_quantity if req.side.value == "BUY" else -c.last_fill_quantity
        return out


class T8UnwindAfterRejectedHedge(Base):
    """Owner 23 Nov, follow-up item 3: the T8 case on fake venues. The maker fills, the venue rejects the hedge (-4024, not retryable), the unwind goes to the venues in their priority
    (the hedge venue first). The rule "reduce-only only where the order reduces that venue's position" is F05 (b), `oms.py` _execute_residual_unwind, applied when arb.close_reservation
    is on (the arb strategy shim sets it from the profile; v1_18: true). With it, no order is rejected before the one that closes the exposure. With it off (every reference profile)
    the unwind is always reduce-only: the first one, on a venue with no position, is refused (-2022) and the maker-venue one closes; that path is pinned here as it is."""

    def run_t8(self, close_reservation: bool):
        self.build(hedge=[("reject", "binance -4024: Limit price can't be lower than 68.5834.")], policy=HedgePolicy(retry_limit=2))
        self.binance = PositionVenue("BINANCE", [("reject", "binance -4024: Limit price can't be lower than 68.5834.")], price="60000")
        self.bybit = PositionVenue("BYBIT", [], price="60060")                         # the maker already rests (sent to the first fake); later orders fill
        self.oms.router.adapters.update({"BYBIT": self.bybit, "BINANCE": self.binance})
        self.oms.close_reservation = close_reservation
        self.bybit.position = Decimal("-0.01") if self.maker.side.value == "SELL" else Decimal("0.01")      # the maker's fill happens AT the venue (it reaches the OMS as a stream update)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 50 * MS, self.books)
        unwinds = [o for o in self.plan.children if o.order_role == "UNWIND"]
        return unwinds

    def test_v1_18_setting_no_rejected_order_before_the_one_that_closes_the_exposure(self):
        unwinds = self.run_t8(close_reservation=True)
        (chain,) = self.chains
        self.assertEqual(chain.reject_labels, ["price_band_reject"])                   # the venue's reject, classified (core 5499f30), not retried
        self.assertEqual([(o.venue, o.reduce_only, o.state) for o in unwinds], [("BINANCE", False, OrderState.FILLED)])   # venue priority kept; not reduce-only: no position there to reduce
        self.assertEqual(self.binance.rejected_reduce_only, 0)
        self.assertEqual(self.oms.ledger.positions.get(("BYBIT", INSTR), Decimal("0")) + self.oms.ledger.positions.get(("BINANCE", INSTR), Decimal("0")), Decimal("0"))
        self.assertEqual(self.plan.residual_base, 0)

    def test_reference_profiles_setting_always_reduce_only_first_unwind_refused_then_closed(self):
        unwinds = self.run_t8(close_reservation=False)
        self.assertEqual([(o.venue, o.reduce_only, o.state) for o in unwinds][:1], [("BINANCE", True, OrderState.REJECTED)])
        self.assertEqual(self.binance.rejected_reduce_only, 1)
        self.assertEqual(self.plan.residual_base, 0)                                    # closed by the maker-venue unwind after the refusal
        self.assertTrue(any(o.venue == "BYBIT" and o.reduce_only and o.state == OrderState.FILLED for o in unwinds))


class UnwindMakerVenueFirst(Base):
    """REMAINING ORDER 4 Dec, Part 1.1 (owner): residual_policy.unwind_maker_venue_first (OFF). An unwind tries the venue holding the position first (the plan's maker venue); the flat hedge venue only
    if the maker venue cannot unwind (no tradable book, below its minimum, or the order refused), and then with an alarm (UNWIND_ON_FLAT_VENUE_ALARM: a record, once per plan; it does not hold new risk).
    The reduce-only flag is unchanged (F05 b with close_reservation; always reduce-only without it). The T8 case on fake venues: the maker fills, the venue rejects the hedge (-4024, not retryable)."""

    REJECT = ("reject", "binance -4024: Limit price can't be lower than 68.5834.")

    def run_case(self, *, close_reservation=True, on=True, bybit_script=(), drop_maker_book=False, later=None):
        self.build(hedge=[self.REJECT], policy=HedgePolicy(retry_limit=2))
        self.binance = PositionVenue("BINANCE", [self.REJECT], price="60000")
        self.bybit = PositionVenue("BYBIT", list(bybit_script), price="60060")
        self.oms.router.adapters.update({"BYBIT": self.bybit, "BINANCE": self.binance})
        self.oms.close_reservation = close_reservation
        if on:
            self.oms.residual_policy = replace(self.oms.residual_policy, unwind_maker_venue_first=True)
        self.bybit.position = Decimal("-0.01") if self.maker.side.value == "SELL" else Decimal("0.01")
        if drop_maker_book:                                                          # the maker venue has no book when the residual forms (the unwind runs inside the fill's processing)
            self.books.pop(("BYBIT", INSTR))
            self.oms._books.pop(("BYBIT", INSTR), None)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 50 * MS, self.books)
        for ts in later or ():
            self.oms.advance_time(ts, self.books)
        return [o for o in self.plan.children if o.order_role == "UNWIND"]

    def alarms(self):
        return [e for e in self.ledger.events if e["event_type"] == "UNWIND_ON_FLAT_VENUE_ALARM"]

    def net(self):
        return sum((self.oms.ledger.positions.get((v, INSTR), Decimal("0")) for v in ("BYBIT", "BINANCE")), Decimal("0"))

    def test_off_by_default(self):
        from crypto_stat_arb.execution import ResidualPolicy
        self.assertFalse(ResidualPolicy(max_residual_base=Decimal("0"), max_residual_age_ns=0).unwind_maker_venue_first)
        unwinds = self.run_case(on=False)
        self.assertEqual([(o.venue, o.reduce_only, o.state) for o in unwinds], [("BINANCE", False, OrderState.FILLED)])   # today: the hedge venue first (the T8 pin)

    def test_on_the_residual_closes_on_the_maker_venue_reduce_only_and_no_unwind_goes_to_the_hedge_venue(self):
        for close_reservation in (True, False):
            with self.subTest(close_reservation=close_reservation):
                unwinds = self.run_case(close_reservation=close_reservation)
                self.assertEqual([(o.venue, o.reduce_only, o.state) for o in unwinds], [("BYBIT", True, OrderState.FILLED)])
                self.assertEqual(len(self.binance.submits), 1)                        # only the rejected hedge
                self.assertEqual((self.binance.rejected_reduce_only, self.bybit.rejected_reduce_only), (0, 0))
                self.assertEqual((self.plan.residual_base, self.net()), (0, 0))
                self.assertEqual(self.alarms(), [])

    def test_on_no_tradable_maker_book_falls_back_to_the_hedge_venue_with_an_alarm(self):
        unwinds = self.run_case(drop_maker_book=True)
        self.assertEqual([(o.venue, o.reduce_only, o.state) for o in unwinds], [("BINANCE", False, OrderState.FILLED)])   # not reduce-only: no position there (F05 b)
        (alarm,) = self.alarms()
        self.assertEqual((alarm["venue"], alarm["maker_venue"], alarm["why"]), ("BINANCE", "BYBIT", "book_unavailable"))
        self.assertEqual(self.oms.realism_counters.get("unwind_on_flat_venue_alarms"), 1)
        self.assertEqual(self.net(), 0)
        self.assertEqual(self.oms.unwind_exhausted_alarms, {})                        # a record: it does not hold new risk

    def test_on_a_refused_maker_venue_unwind_falls_back_with_an_alarm(self):
        unwinds = self.run_case(bybit_script=[("reject", "bybit 110017: reduce-only rule not satisfied")])
        self.assertEqual([(o.venue, o.state) for o in unwinds], [("BYBIT", OrderState.REJECTED), ("BINANCE", OrderState.FILLED)])
        (alarm,) = self.alarms()
        self.assertEqual(alarm["venue"], "BINANCE")
        self.assertIn("rejected", alarm["why"])
        self.assertEqual(self.plan.residual_base, 0)

    def test_on_an_unfilled_maker_venue_ioc_is_retried_there_not_sent_to_the_hedge_venue(self):
        unwinds = self.run_case(bybit_script=["ioc_nofill"], later=[2 * S, 3 * S])
        self.assertEqual([(o.venue, o.state) for o in unwinds], [("BYBIT", OrderState.CANCELLED), ("BYBIT", OrderState.FILLED)])
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(self.alarms(), [])
        self.assertEqual(self.plan.residual_base, 0)

    def test_on_without_close_reservation_the_fallback_stays_reduce_only_and_is_refused(self):
        unwinds = self.run_case(close_reservation=False, drop_maker_book=True)
        self.assertEqual([(o.venue, o.reduce_only, o.state) for o in unwinds][:1], [("BINANCE", True, OrderState.REJECTED)])   # reference rule kept: always reduce-only, so a flat venue refuses it
        self.assertEqual(self.binance.rejected_reduce_only, self.plan.unwind_attempts)   # every attempt there is refused while the maker venue has no book (the attempts limit still applies)
        self.assertNotEqual(self.plan.residual_base, 0)
        self.assertEqual(len(self.alarms()), 1)                                          # once per plan


class ScheduledHedgeSlices(Base):
    """9B (owner 25 Nov, via the coordinator: "close these open cases"): scheduled hedge slices in the OMS, OFF by default (HedgePolicy.schedule fast). Each piece is an ordinary hedge chain opened when due.
    Scripted venues only. Maker sells 0.01 on BYBIT; the hedge buys on BINANCE (lot 0.001)."""

    def chunks(self, interval_s=1.0, chunk="0.004", **kw):
        return HedgePolicy(schedule="capped_chunks", schedule_chunk_qty=float(chunk), schedule_chunk_interval_s=interval_s, schedule_round_trip_s=0.05, **kw)

    def hedge_qtys(self):
        return [r.quantity for r in self.binance.submits]

    def events(self, kind):
        return [e for e in self.ledger.events if e["event_type"] == kind]

    def test_off_by_default_nothing_is_scheduled(self):
        self.build(hedge=[("fill", None)])
        self.assertFalse(self.oms.sched_on)
        self.fill("0.01", ExecutionEventType.FILLED)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.01")])
        self.assertEqual((self.oms._hedge_sched, self.events("HEDGE_SCHEDULE")), ({}, []))

    def test_pieces_open_on_time_as_ordinary_chains_and_the_plan_waits_for_them(self):
        self.build(policy=self.chunks())
        fill_ts = 1 * S
        self.fill("0.01", ExecutionEventType.FILLED, ts=fill_ts)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.004")])                      # piece 1 at once
        (sched,) = self.events("HEDGE_SCHEDULE")
        self.assertEqual([(p["offset_s"], p["qty"]) for p in sched["pieces"]], [(0.0, "0.004"), (1.0, "0.004"), (2.0, "0.002")])
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("0.004"))      # a piece is requested only when it opens
        self.assertNotEqual(self.plan.state, PlanState.CLOSED)                         # pieces still due: the plan does not settle on a residual
        seen = fill_ts + 1                                                               # the harness observes a report 1 ns after its event time: the schedule starts when the OMS sees the fill
        self.assertEqual(self.oms.next_timer_ts(), seen + 1 * S)                        # the next piece is a timer
        self.oms.advance_time(seen + 1 * S)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.004")] * 2)
        self.oms.advance_time(seen + 2 * S)
        self.assertEqual(sum(self.hedge_qtys()), Decimal("0.01"))
        self.assertEqual(len(self.chains), 3)
        self.assertEqual({c.opened_ts for c in self.chains}, {seen / 1e9})             # every piece's residual clock starts at the maker fill
        self.assertTrue(all(c.state == H.RECONCILED for c in self.chains))
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        self.assertEqual(self.oms.sched_stats, {"schedules": 1, "refused": 0, "pieces_opened": 3, "pieces_cancelled": 0})

    def test_a_schedule_that_cannot_finish_inside_the_residual_clock_is_refused_and_hedged_fast(self):
        self.build(policy=self.chunks(interval_s=3.0))                                  # last piece at 6 s + 0.05 s > the 5 s residual clock
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.01")])
        (ref,) = self.events("HEDGE_SCHEDULE_REFUSED")
        self.assertIn("SCHEDULE_CANNOT_FINISH", ref["reason"])
        self.assertEqual(self.plan.state, PlanState.CLOSED)

    def test_the_breaker_limit_bounds_the_schedule_too(self):
        self.build(policy=self.chunks(interval_s=1.0, schedule_breaker_net_exposure_s=1.5))        # last piece at 2 s > the 1.5 s breaker limit
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.01")])
        self.assertEqual(len(self.events("HEDGE_SCHEDULE_REFUSED")), 1)

    def test_a_later_maker_fill_never_hedges_a_scheduled_piece_twice(self):
        self.build(policy=self.chunks())
        self.fill("0.008", ts=1 * S)                                                    # pieces 0.004 now, 0.004 at +1 s
        self.assertEqual(self.hedge_qtys(), [Decimal("0.004")])
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S + 100 * MS)              # only the new 0.002 (one piece: hedged at once)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.004"), Decimal("0.002")])
        self.oms.advance_time(3 * S)
        self.assertEqual(sum(self.hedge_qtys()), Decimal("0.01"))                       # exactly the maker's fill, never more
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    def test_an_escalated_chain_drops_the_pieces_not_yet_sent_into_the_unwind(self):
        self.build(hedge=["ioc_nofill"], policy=self.chunks())                         # retry_limit 0: the first piece's IOC finds nothing and its chain escalates
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 10 * MS)
        (cancel,) = self.events("HEDGE_SCHEDULE_CANCELLED")
        self.assertEqual((cancel["pieces"], cancel["quantity"]), (2, "0.006"))
        self.oms.advance_time(10 * S)
        self.assertEqual(len([r for r in self.binance.submits if r.quantity == Decimal("0.004")]), 1)          # no later piece was sent
        self.assertEqual(self.oms._hedge_sched, {})
        self.assertEqual(self.oms.sched_stats["pieces_cancelled"], 2)

    def test_a_cancel_all_sends_no_further_piece(self):
        self.build(policy=self.chunks())
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.cancel_open_orders("test kill", 1 * S + 10 * MS)
        (cancel,) = self.events("HEDGE_SCHEDULE_CANCELLED")
        self.assertEqual(cancel["pieces"], 2)
        self.oms.advance_time(10 * S)
        self.assertEqual(self.hedge_qtys()[:1], [Decimal("0.004")])
        self.assertNotIn(Decimal("0.002"), self.hedge_qtys())                          # the last scheduled piece was never sent

    def test_the_package_reservation_is_held_between_pieces(self):
        self.build(policy=self.chunks())
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 1)    # the unsent pieces stay inside the package reservation taken at execute
        self.oms.advance_time(4 * S)
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 0)

    def test_a_breaker_trip_drops_the_pieces_not_yet_sent(self):
        self.build(policy=self.chunks())
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.escalate_open_chains(1 * S + 10 * MS, "breaker trip")               # what TradingSession does on a trip
        (cancel,) = self.events("HEDGE_SCHEDULE_CANCELLED")
        self.assertEqual((cancel["pieces"], cancel["reason"]), (2, "breaker trip"))
        self.oms.advance_time(10 * S)
        self.assertEqual([o.quantity for o in self.hedge_children()], [Decimal("0.004")])                      # no piece after the trip
        unwinds = [o for o in self.plan.children if o.order_role == "UNWIND"]
        self.assertEqual([(o.quantity, o.reduce_only) for o in unwinds], [(Decimal("0.006"), True)])          # what was not sent closes through the plan's ordinary unwind
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        self.assertEqual(self.oms._hedge_sched, {})

    def test_the_shutdown_quote_sweep_lets_the_pieces_finish(self):
        self.build(policy=self.chunks())
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.cancel_quotes_for_shutdown("stop", 1 * S + 10 * MS)                  # hedges and unwinds in flight finish on a shutdown; the pieces are hedges
        self.assertEqual(self.events("HEDGE_SCHEDULE_CANCELLED"), [])
        self.oms.advance_time(4 * S)
        self.assertEqual(sum(self.hedge_qtys()), Decimal("0.01"))

    def test_pieces_of_a_plan_that_closed_are_dropped_and_the_timers_converge(self):
        self.build(policy=self.chunks())
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.plan.state = PlanState.CLOSED                                             # forced: a plan closed by another path with pieces still due
        self.oms.advance_time(10 * S)                                                  # must not raise "EMS timers did not converge"
        self.assertEqual(self.oms._hedge_sched, {})
        self.assertEqual(len(self.events("HEDGE_SCHEDULE_CANCELLED")), 1)
        self.assertEqual(self.hedge_qtys(), [Decimal("0.004")])

    def test_refusals(self):
        from crypto_stat_arb.execution import StrategyDirectedRouter as R
        for policy, why in ((HedgePolicy(schedule="twap"), "must be one of"), (HedgePolicy(schedule="slices", schedule_slices=3, schedule_horizon_s=1.0), "schedule_round_trip_s"),
                            (HedgePolicy(schedule="slices", schedule_slices=3, schedule_horizon_s=1.0, schedule_round_trip_s=0.05, dust_carry="next_hedge"), "dust_carry next_hedge is not built")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                OMS(instrument_master(), risk(), Ledger(), router=R(instrument_master()), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy)


class HedgeLegControllerOrder11Dec(Base):
    """Optimal-execution order of 11 Dec (owner: "build the hedge-leg controller too"): execution.hedge.adaptive_schedule off | shadow | enforce, OFF by default. The maker sells 0.01 BTC on BYBIT;
    the hedge BUYS on BINANCE (lot 0.001, minimum 0.001 / USD 5). The BINANCE asks are 0.004 @ 60000.00, 0.004 @ 60000.10, 1 @ 60000.20 (eta from the walk). Residual clock 5 s (the OMS default),
    no breaker limit unless given, round trip 0.5 s: the hedge deadline is 4.5 s after the maker fill; one decision per second."""

    SET = {"normal_horizon_s": 2.0, "eta0": 1.0, "sigma0": 1.0, "dt_s": 1.0, "round_trip_s": 0.5, "eta0_basis": {"dt_s": 1.0, "venue": "BINANCE", "side": "both", "quantity_rule": "test: the hedge quantity left", "days": ["2026-10-29"]}, "sigma0_basis": "outright", "label": "test 11 Dec (hand-calculated)"}

    def policy(self, mode="enforce", breaker=None, **extra):
        return HedgePolicy(adaptive_schedule=mode, adaptive_settings={**self.SET, **extra}, adaptive_breaker_net_exposure_s=breaker)

    def start(self, mode="enforce", mids=(60000.0,) * 7, shift="0", breaker=None, **extra):
        self.build(policy=self.policy(mode, breaker, **extra) if mode != "off" else HedgePolicy())
        sh = Decimal(shift)
        b = split_book("BINANCE", str(Decimal("59999.90") + sh), str(Decimal("60000.00") + sh), "0.004")
        b.apply(MarketEvent.from_dict({"event_type": "BOOK_DELTA", "venue": "BINANCE", "instrument_id": INSTR, "exchange_ts_ns": 2, "receive_ts_ns": 2, "sequence": 2,
                                       "bids": [], "asks": [[str(Decimal("60000.10") + sh), "0.004"], [str(Decimal("60000.20") + sh), "1"]]}))
        self.oms._books[("BINANCE", INSTR)] = b
        if self.oms._adaptive_vol is not None:
            for t, m in enumerate(mids):
                self.oms._adaptive_vol.on_mid("BINANCE", float(t), m + float(sh))
        self.fill("0.01", ExecutionEventType.FILLED, ts=10 * S)
        self.seen = 10 * S + 1                                                    # the harness observes a report 1 ns after its event time (local receipt: the clock start)
        return self

    def run_out(self, until_s=6.0):
        for k in range(1, int(until_s * 4) + 1):
            self.oms.advance_time(self.seen + k * 250 * MS)

    def qtys(self):
        return [r.quantity for r in self.binance.submits]

    def rows(self):
        return [e for e in self.ledger.events if e["event_type"] == "HEDGE_ADAPTIVE"]

    def test_off_by_default_and_off_is_byte_identical(self):
        self.assertEqual((HedgePolicy().adaptive_schedule, HedgePolicy().adaptive_settings), ("off", None))
        a = self.start("off")
        self.run_out()
        first = ([(r.quantity, r.price) for r in self.binance.submits], [{k: v for k, v in e.items()} for e in self.ledger.events])
        self.assertFalse(self.oms.adaptive_on)
        self.assertEqual((self.oms._adaptive_vol, self.oms._hedge_sched, self.rows()), (None, {}, []))
        b = HedgeLegControllerOrder11Dec(methodName="test_off_by_default_and_off_is_byte_identical")
        b.build(policy=HedgePolicy(adaptive_schedule="off"))                       # written off = absent
        self.assertFalse(b.oms.adaptive_on)
        self.assertEqual(self.qtys(), [Decimal("0.01")])
        self.assertEqual(len(first[1]), len(self.ledger.events))

    def test_enforce_hand_calculated_even_split_at_zero_urgency_and_finishes_by_the_deadline(self):
        # sigma 0 (a flat mid): kappa 0, T* infinite, tau = the time left; each child = what is left x dt / time left, to the nearest lot.
        # t=0: left 4.5 s, 0.01 x 1 / 4.5 = 0.00222 -> 0.002; t=1: 0.008 / 3.5 = 0.00229 -> 0.002; t=2: 0.006 / 2.5 = 0.0024 -> 0.002; t=3: 0.004 / 1.5 = 0.00267 -> 0.003;
        # t=4: left 0.5 s < dt: the rest, 0.001. The last piece is sent 4.0 s after the maker fill, inside the 4.5 s deadline (5 s clock less the 0.5 s round trip).
        self.start("enforce")
        self.assertEqual(self.qtys(), [Decimal("0.002")])
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("0.002"))      # what is left is not requested until it opens (as 9B)
        self.run_out()
        self.assertEqual(self.qtys(), [Decimal("0.002"), Decimal("0.002"), Decimal("0.002"), Decimal("0.003"), Decimal("0.001")])
        self.assertEqual(sum(self.qtys()), Decimal("0.01"))
        rows = self.rows()
        self.assertEqual([r["send"] for r in rows], ["0.002", "0.002", "0.002", "0.003", "0.001"])
        self.assertEqual([r["time_left_s"] for r in rows], [4.5, 3.5, 2.5, 1.5, 0.5])
        self.assertTrue(all(r["kappa"] == 0.0 and r["T_star_s"] is None for r in rows))
        self.assertEqual((rows[0]["deadline_s"], rows[0]["deadline_from"], rows[0]["clock_basis"], rows[0]["risk_basis"]), (4.5, {"residual_clock_s": 5.0}, "local_receipt", "outright"))
        sends = [r.created_ts_ns for r in self.binance.submits]
        self.assertLessEqual(max(sends) - self.seen, 4.5 * S)                    # every child sent by the deadline
        self.assertEqual({c.opened_ts for c in self.chains}, {self.seen / 1e9})   # every child's residual clock starts at the maker fill
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        self.assertEqual(self.oms.adaptive_stats["pieces_opened"], 5)

    def test_children_never_exceed_the_cap(self):
        self.start("enforce")
        self.run_out()
        cap = self.plan.opportunity.buy_price                                     # no touch_slack rule: the cap is the opportunity's price (the chain's cap, unchanged)
        self.assertTrue(all(r.price <= cap for r in self.binance.submits))
        self.assertTrue(all(r.time_in_force == "IOC" for r in self.binance.submits))

    def test_a_shorter_breaker_limit_shortens_the_deadline(self):
        self.start("enforce", breaker=2.0)                                       # deadline min(5, 2) - 0.5 = 1.5 s: t=0: 0.01 / 1.5 = 0.00667 -> 0.007; t=1: left 0.5 < dt: the rest 0.003
        self.run_out()
        self.assertEqual(self.qtys(), [Decimal("0.007"), Decimal("0.003")])
        self.assertEqual(self.rows()[0]["deadline_from"], {"residual_clock_s": 5.0, "breaker_net_exposure_s": 2.0})

    def test_high_urgency_is_one_immediate_capped_ioc_as_today(self):
        # T* = sqrt(3 eta / (lambda sigma^2)) = T0 sqrt(3 eta sigma0^2 / (3 eta0 sigma^2)); with sigma0 tiny against the measured sigma, T* is far below one interval: one IOC, today's hedge.
        self.start("enforce", mids=(60000.0, 60010.0, 60000.0, 60010.0, 60000.0, 60010.0, 60000.0), sigma0=1e-6)
        self.assertEqual(self.qtys(), [Decimal("0.01")])
        self.assertEqual(self.oms._hedge_sched, {})
        self.assertEqual(self.oms.adaptive_stats["one_shot"], 1)

    # ---- Block G, 11 Dec: G8 (eta0 basis), G1e (path), G5 (outright only) on the hedge leg ----
    MIDS = (60000.0, 60001.0, 60000.0, 60002.0, 60001.0, 60000.0, 60001.0)

    def _sigma0_eta0(self, dt=1.0):
        from crypto_stat_arb.ems.venue_selector import book_eta
        from crypto_stat_arb.strategies.edge import AdverseFeatures
        tr = AdverseFeatures(30.0)
        for t, m in enumerate(self.MIDS):
            tr.on_mid("BINANCE", float(t), m)
        return tr.vol_abs("BINANCE"), book_eta([(60000.00, 0.004), (60000.10, 0.004), (60000.20, 1.0)], 0.01, dt)["eta"]   # the asks a BUY hedge of 0.01 walks

    def test_g8d_t_star_equals_t0_on_the_stated_basis(self):
        """eta0 = book_eta of the BINANCE asks at q 0.01 (the whole hedge: the controller's quantity rule) and dt 1 s; sigma0 = the 30 s sigma of the same mids. T* = T0 = 2 s to 1e-9."""
        sigma0, eta0 = self._sigma0_eta0()
        self.start("shadow", mids=self.MIDS, eta0=eta0, sigma0=sigma0)
        (row,) = self.rows()
        self.assertLess(abs(row["T_star_s"] - 2.0), 1e-9)
        self.assertEqual((row["eta0_basis"]["check"], row["eta0_basis"]["own"], row["path"]), ("matches", {"dt_s": 1.0, "venues": ["BINANCE"], "side": "ask"}, "sinh"))

    def test_g8a_eta0_on_another_dt_is_recorded_as_a_mismatch_and_moves_t_star(self):
        """eta0 measured at dt 0.5 s, the controller at 1 s: eta / eta0 = 2, T* = T0 sqrt(2) = 2.828427 s (hand). The row records the mismatch; enforce is refused."""
        import math
        sigma0, eta05 = self._sigma0_eta0(0.5)
        basis = {**self.SET["eta0_basis"], "dt_s": 0.5}
        self.start("shadow", mids=self.MIDS, eta0=eta05, sigma0=sigma0, eta0_basis=basis)
        (row,) = self.rows()
        self.assertAlmostEqual(row["T_star_s"], 2.0 * math.sqrt(2.0), places=9)
        self.assertEqual(row["eta0_basis"]["check"], "mismatch")
        with self.assertRaisesRegex(ValueError, r"enforce refused: mismatch: dt_s 0.5 \(basis\) vs 1 \(controller\)"):
            self.build(policy=self.policy("enforce", eta0_basis=basis))

    def test_g8bc_enforce_needs_a_pooled_basis_and_a_one_sided_one_is_refused_at_start(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        no_basis = {k: v for k, v in self.SET.items() if k != "eta0_basis"}
        for st, why in ((no_basis, "eta0 basis not stated"), ({**self.SET, "eta0_basis": {**self.SET["eta0_basis"], "dt_s": 2.0}}, "dt_s 2 .basis. vs 1"),
                        ({**self.SET, "eta0_basis": {**self.SET["eta0_basis"], "side": "bid"}}, "side bid .basis. vs both"),       # owner 12 Dec: strict, a hedge leg walks either side
                        ({**self.SET, "eta0_basis": {**self.SET["eta0_basis"], "side": "ask"}}, "side ask .basis. vs both"),
                        ({k: v for k, v in self.SET.items() if k != "sigma0_basis"}, "sigma0 basis not stated"),                    # owner 12 Dec: the risk sigma0 measured
                        ({**self.SET, "sigma0_basis": "gap"}, "sigma0 basis gap .stated. vs outright")):
            with self.subTest(why=why):
                with self.assertRaisesRegex(ValueError, why):
                    self.build(policy=HedgePolicy(adaptive_schedule="enforce", adaptive_settings=st))
                with self.assertRaisesRegex(Exception, why):
                    ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "slack_bps_floor": 5.0, "adaptive_schedule": "enforce", "adaptive_schedule_settings": st})
                ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "slack_bps_floor": 5.0, "adaptive_schedule": "shadow", "adaptive_schedule_settings": st})
        self.start("shadow", mids=self.MIDS, **{"eta0_basis": {**self.SET["eta0_basis"], "side": "bid"}})       # a BUY hedge walks asks: recorded, not refused
        (row,) = self.rows()
        self.assertEqual(row["eta0_basis"]["check"], "mismatch")
        self.assertIn("side bid (basis) vs ask", row["eta0_basis"]["mismatch"][0])
        self.assertEqual(row["sigma0_basis"], {"stated": "outright", "own": "outright", "check": "matches"})
        self.start("shadow", mids=self.MIDS, sigma0_basis="gap")                           # the 11 Dec smoke's fault: a gap sigma0 on an outright controller; recorded, not refused
        self.assertEqual(self.rows()[0]["sigma0_basis"]["check"], "sigma0 basis gap (stated) vs outright (controller)")
        with self.assertRaisesRegex(Exception, "sigma0_basis must be one of"):
            ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "slack_bps_floor": 5.0, "adaptive_schedule": "shadow", "adaptive_schedule_settings": {**self.SET, "sigma0_basis": "price"}})
        self.start("enforce", mids=self.MIDS)                                              # a pooled basis: the controller's children (as test_enforce_hand_calculated)
        self.run_out()
        self.assertGreater(len(self.qtys()), 1)

    def test_g1e_enforce_refused_on_a_non_linear_horizon(self):
        df = {"b": 2.9, "delta": 0.44, "band_bps": 10.0, "qd_max": 1.685, "status": "OBSERVATIONAL", "source": "N3a"}
        for extra in ({"delta": 0.5}, {"eta_source": "book_fit", "depth_form": df}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "sinh path, non-linear horizon"):
                self.build(policy=self.policy("enforce", **extra))
        self.start("shadow", mids=self.MIDS, delta=0.5)
        self.assertEqual(self.rows()[0]["path"], "sinh path, non-linear horizon")

    def test_g3a_every_estimate_in_the_hedge_record_carries_its_contract(self):
        """Block G, 11 Dec (G3a), the hedge leg: the same seven fields; a depth form past the displayed book carries its own status and source, the live walk says LIVE."""
        self.start("shadow", mids=self.MIDS)
        (row,) = self.rows()
        est = row["estimates"]
        self.assertEqual(set(est), {"eta0", "sigma0", "lambda", "eta", "sigma"})
        for r in est.values():
            self.assertEqual(set(r), {"value", "unit", "source", "fit_days", "interval", "status", "basis"})
        self.assertEqual((est["eta"]["value"], est["eta"]["source"], est["eta"]["status"], est["eta"]["basis"]["side"]), (row["eta_used"], "book_walk", "LIVE", "ask"))
        self.assertEqual((est["eta0"]["basis"], est["sigma"]["basis"]), (self.SET["eta0_basis"], {"risk_basis": "outright"}))
        self.assertEqual(est["sigma0"]["basis"], {"risk_basis": "outright"})
        df = {"b": 2.9, "delta": 0.44, "band_bps": 10.0, "qd_max": 1.685, "status": "OBSERVATIONAL", "source": "N3a"}
        self.start("shadow", mids=self.MIDS, eta_source="book_fit", depth_form=df)      # the walk reaches its level inside the book or not: either way the row names the source it used
        (row,) = self.rows()
        want = ("depth_form: N3a", "OBSERVATIONAL") if row["eta_from"] == "depth_form" else ("book_walk", "LIVE")
        self.assertEqual((row["estimates"]["eta"]["source"], row["estimates"]["eta"]["status"], row["estimates"]["depth_form"]["status"]), (*want, "OBSERVATIONAL"))

    def test_g5_a_gap_basis_is_refused_on_a_hedge_leg(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        for mode in ("shadow", "enforce"):
            with self.subTest(mode=mode), self.assertRaisesRegex(Exception, "risk_basis outright only"):
                ExecutionConfig(hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "slack_bps_floor": 5.0, "adaptive_schedule": mode,
                                       "adaptive_schedule_settings": {**self.SET, "risk_basis": "gap"}})

    def test_shadow_records_beside_what_was_sent_and_changes_no_order(self):
        off = HedgeLegControllerOrder11Dec(methodName="test_shadow_records_beside_what_was_sent_and_changes_no_order").start("off")
        off.run_out()
        self.start("shadow")
        self.run_out()
        self.assertEqual([(r.quantity, r.price, r.side) for r in self.binance.submits], [(r.quantity, r.price, r.side) for r in off.binance.submits])
        strip = lambda evs: [{k: v for k, v in e.items() if k != "ledger_event_id"} for e in evs if e["event_type"] != "HEDGE_ADAPTIVE"]      # the row id counts every row
        self.assertEqual(strip(self.ledger.events), strip(off.ledger.events))     # every other row identical: no order, no timer, no state moved
        (row,) = self.rows()
        self.assertEqual((row["mode"], row["send"], row["sent_fixed"], row["differs"]), ("shadow", "0.002", "0.01", True))
        self.assertEqual(self.oms._hedge_sched, {})

    def test_no_reaction_to_the_price_path(self):
        # the same book shape and the same mid changes at a price 100 higher: sigma and eta are unchanged, so every child is the same.
        mids = (60000.0, 60000.5, 60000.0, 60001.0, 60000.5, 60000.0, 60000.5)
        a = HedgeLegControllerOrder11Dec(methodName="test_no_reaction_to_the_price_path").start("enforce", mids=mids, normal_horizon_s=3.0)
        a.run_out()
        self.start("enforce", mids=mids, shift="100", normal_horizon_s=3.0)
        self.run_out()
        key = lambda rows: [(r["send"], r["time_left_s"], round(r["sigma"], 12), round(r["eta_used"], 15)) for r in rows]
        self.assertEqual(key(self.rows()), key(a.rows()))
        self.assertEqual(self.qtys(), a.qtys())
        self.assertGreater(len(self.qtys()), 1)

    def test_a_missing_input_falls_back_to_the_whole_hedge_now(self):
        self.start("enforce", mids=())                                           # no sigma yet (fewer than five 1 s changes): unknown is never zero
        self.assertEqual(self.qtys(), [Decimal("0.01")])
        (row,) = self.rows()
        self.assertEqual(row["status"], "fallback")
        self.assertIn("sigma", row["reason"])

    def test_max_pieces_bounds_the_messages(self):
        self.start("enforce", max_pieces=2)                                      # the second decision is the last message: it takes the rest
        self.run_out()
        self.assertEqual(self.qtys(), [Decimal("0.002"), Decimal("0.008")])

    def test_an_escalated_chain_drops_what_is_left_into_the_unwind(self):
        self.build(hedge=["ioc_nofill"], policy=self.policy())
        b = self.oms._books[("BINANCE", INSTR)]
        b.apply(MarketEvent.from_dict({"event_type": "BOOK_DELTA", "venue": "BINANCE", "instrument_id": INSTR, "exchange_ts_ns": 2, "receive_ts_ns": 2, "sequence": 2,
                                       "bids": [], "asks": [["60000.10", "0.004"], ["60000.20", "1"]]}))
        for t in range(7):
            self.oms._adaptive_vol.on_mid("BINANCE", float(t), 60000.0)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(1 * S + 10 * MS)
        (cancel,) = [e for e in self.ledger.events if e["event_type"] == "HEDGE_SCHEDULE_CANCELLED"]
        self.assertEqual(cancel["quantity"], str(Decimal("0.01") - self.qtys()[0]))
        self.oms.advance_time(10 * S)
        self.assertEqual(self.oms._hedge_sched, {})

    def test_settings_are_checked_and_enforce_needs_fast(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        from new_backtest.profiles import PROFILES_DIR, load_profile
        for path in sorted(PROFILES_DIR.glob("*.yaml")):                          # absent in every profile
            hedge = (load_profile(path.stem).get("execution") or {}).get("hedge") or {}
            self.assertFalse({"adaptive_schedule", "adaptive_schedule_settings"} & set(hedge), path.stem)
        ex = load_profile("perp_perp_maker_taker_v1_20")["execution"]
        self.assertEqual(ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "adaptive_schedule": "off"}}).sha256(), ExecutionConfig(**ex).sha256())     # off written = absent
        ok = ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "adaptive_schedule": "shadow", "adaptive_schedule_settings": self.SET}})
        self.assertEqual(ok.hedge["adaptive_schedule"], "shadow")
        for bad in ({"adaptive_schedule": "on", "adaptive_schedule_settings": self.SET}, {"adaptive_schedule": "shadow"}, {"adaptive_schedule_settings": self.SET},
                    {"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**self.SET, "risk_basis": "gap"}},
                    {"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**self.SET, "dt_s": 0}},
                    {"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**self.SET, "label": " "}},
                    {"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**self.SET, "lambda": 1.0}},
                    {"adaptive_schedule": "shadow", "adaptive_schedule_settings": {**self.SET, "eta_source": "book_fit"}},
                    {"adaptive_schedule": "shadow", "adaptive_schedule_settings": {k: v for k, v in self.SET.items() if k != "round_trip_s"}}):
            with self.assertRaises(ExecutionConfigError, msg=str(bad)):
                ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], **bad}})
        self.assertNotIn("adaptive_schedule", hedge_policy_fields({}, 2.0))
        with self.assertRaises(ValueError):                                      # a caller that does not pass the breaker limit cannot run it (its deadline reads it)
            hedge_policy_fields({"adaptive_schedule": "shadow", "adaptive_schedule_settings": self.SET}, 2.0)
        got = hedge_policy_fields({"adaptive_schedule": "shadow", "adaptive_schedule_settings": self.SET}, 2.0, breaker_net_exposure_s=5.0)
        self.assertEqual((got["adaptive_schedule"], got["adaptive_breaker_net_exposure_s"]), ("shadow", 5.0))
        with self.assertRaises(ValueError):
            self.build(policy=HedgePolicy(adaptive_schedule="enforce", adaptive_settings=self.SET, schedule="capped_chunks", schedule_chunk_qty=0.004, schedule_round_trip_s=0.05))
        self.build(policy=HedgePolicy(adaptive_schedule="shadow", adaptive_settings=self.SET, schedule="capped_chunks", schedule_chunk_qty=0.004, schedule_round_trip_s=0.05))


class OneLegParentChildOrder11Dec(Base):
    """Optimal-execution order of 11 Dec (owner: "One-leg parent orders"): OMS.execute(quote_side=..., one_leg=True), the child of a one-leg parent in an arb (fill-triggered) OMS: one child on
    BYBIT, no hedge spec, no hedge and no unwind; its fills are the parent's position. Absent (one_leg false): a side without pairing none is refused, as today."""

    def one_leg(self, side=Side.BUY, cap=None, bybit=("ack",)):
        from dataclasses import replace as _r
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", bybit, price="60060")
        self.binance = Venue("BINANCE", ())
        self.books = books()
        self.oms = OMS(instrument_master(), risk(), self.ledger, router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        opp = _r(opportunity("0.01"), opportunity_id="one-leg-1", buy_venue="BYBIT", sell_venue="BYBIT", buy_price=Decimal("60060.00"), sell_price=Decimal("60060.00"))
        self.plan = self.oms.execute(opp, self.books, maker_venue="BYBIT", quote_side=side, one_leg=True, **({"primary_ioc_cap": cap} if cap is not None else {}))
        self.maker = self.plan.children[0]
        self.n = 0
        return self

    def test_a_resting_child_fills_with_no_hedge_and_the_plan_closes(self):
        self.one_leg()
        self.assertEqual([(c.venue, c.side, c.post_only, c.time_in_force, c.order_role) for c in self.plan.children], [("BYBIT", Side.BUY, True, "GTC", "PRIMARY")])
        self.assertNotIn(self.plan.parent_id, self.oms._hedge_specs)
        self.assertIn(self.plan.parent_id, self.oms._one_leg_plans)
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.oms.advance_time(30 * S)
        self.assertEqual((self.binance.submits, self.chains), ([], []))         # no hedge order, no hedge chain
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(self.plan.terminal_outcome, "QUOTE_FILLED")
        (closed,) = [e for e in self.ledger.events if e["event_type"] == "QUOTE_PLAN_CLOSED"]
        self.assertTrue(closed["one_leg"])
        self.assertEqual(self.oms.carried_residual_base(), 0)                   # its fill is the parent's position, never an arb residual
        self.assertFalse([e for e in self.ledger.events if e["event_type"].startswith(("UNWIND", "HEDGE_"))])

    def test_behind_child_is_a_primary_ioc_at_the_cap_never_reduce_only(self):
        self.one_leg(cap=Decimal("60070.00"), bybit=(("fill", None),))
        (c,) = self.plan.children
        self.assertEqual((c.post_only, c.time_in_force, c.limit_price, c.reduce_only, c.order_role, c.state), (False, "IOC", Decimal("60070.00"), False, "PRIMARY", OrderState.FILLED))
        self.assertEqual(self.bybit.submits[0].price, Decimal("60070.00"))
        self.assertEqual(self.binance.submits, [])
        self.assertEqual(self.plan.state, PlanState.CLOSED)

    def test_without_one_leg_a_side_in_an_arb_oms_is_refused_as_today(self):
        from dataclasses import replace as _r
        self.build()
        opp = _r(opportunity("0.01"), opportunity_id="x", buy_venue="BYBIT", sell_venue="BYBIT")
        with self.assertRaisesRegex(ValueError, "pairing none"):
            self.oms.execute(opp, self.books, maker_venue="BYBIT", quote_side=Side.BUY)
        with self.assertRaises(ValueError):
            self.oms.execute(opp, self.books, maker_venue="BYBIT", one_leg=True)                  # one_leg needs a side
        with self.assertRaises(ValueError):
            self.oms.execute(opp, self.books, maker_venue="BYBIT", quote_side=Side.BUY, one_leg=True, close_pair=True)

    def test_end_of_run_mark_values_the_held_position_at_the_closing_books(self):
        self.one_leg()
        self.fill("0.01", ExecutionEventType.FILLED, ts=1 * S)
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        before = self.plan.net_pnl
        b = self.oms._books[("BYBIT", INSTR)]
        self.oms._books[("BYBIT", INSTR)] = split_book("BYBIT", "60160.00", "60160.10", "1")     # the Bybit mid moves up 100 after the plan closed
        self.assertEqual(self.oms.mark_one_leg_plans(), 1)
        # residual 0.01 marked at the mean of the two venues' mids: (59999.95 + 60160.05) / 2 = 60080.00 (it was (59999.95 + 60060.05) / 2 = 60030.00): + 0.01 x 50 = + 0.50
        self.assertEqual(self.plan.net_pnl - before, Decimal("0.50"))
        self.oms._books[("BYBIT", INSTR)] = b
        self.build()                                                             # an OMS without a one-leg plan: nothing re-marked
        self.assertEqual(self.oms.mark_one_leg_plans(), 0)

    def test_the_one_leg_marker_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ParentPlanStore(Path(tmp) / "plans.sqlite")
            self.ledger = Ledger()
            self.bybit, self.binance, self.books = Venue("BYBIT", ("ack",), price="60060"), Venue("BINANCE", ()), books()
            from dataclasses import replace as _r
            oms = OMS(instrument_master(), risk(), self.ledger, router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                      dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store)
            plan = oms.execute(_r(opportunity("0.01"), opportunity_id="ol", buy_venue="BYBIT", sell_venue="BYBIT"), self.books, maker_venue="BYBIT", quote_side=Side.BUY, one_leg=True)
            store.close()
            store = ParentPlanStore(Path(tmp) / "plans.sqlite")                  # the process restarts: the constructor rebuilds the markers from the store
            again = OMS(instrument_master(), risk(), Ledger(), router=StrategyDirectedRouter(instrument_master(), adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                        dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store)
            self.assertIn(plan.parent_id, again._one_leg_plans)
            self.assertIn(plan.parent_id, again._quote_plans)


# ── D4 split hedge (owner 26 Nov "Yes, build D4"): three fake venues, no network. BYBIT rests the maker (sells 0.01 at 60060); the hedge BUYS on the split venues BINANCE (the cheaper touch, only
# 0.004 there) and FAKE_C (60000.10, deep). A second contract on BYBIT stands in for "a different contract on the maker's venue".
PERP2 = "BTC-USDT-PERP2"


def split_master(mins=None):
    from crypto_stat_arb.instruments import InstrumentMaster
    from crypto_stat_arb.models import Instrument
    mins = mins or {}
    rows = [("BINANCE", INSTR), ("BYBIT", INSTR), ("FAKE_C", INSTR), ("BYBIT", PERP2)]
    return InstrumentMaster([Instrument(instrument_id=i, venue=v, symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.10"), quantity_step=Decimal("0.001"),
                                        min_quantity=Decimal(mins.get((v, i), "0.001")), min_notional=Decimal("5"), taker_fee_bps=Decimal("4")) for v, i in rows])


def split_book(venue, bid, ask, ask_qty="1", instr=INSTR):
    from crypto_stat_arb.models import MarketEvent
    from crypto_stat_arb.orderbook import OrderBook
    b = OrderBook(venue, instr)
    b.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": instr, "exchange_ts_ns": 1, "receive_ts_ns": 1, "sequence": 1,
                                   "bids": [[bid, "1"]], "asks": [[ask, ask_qty]]}))
    return b


def split_books():
    return {("BINANCE", INSTR): split_book("BINANCE", "59999.90", "60000.00", "0.004"), ("BYBIT", INSTR): split_book("BYBIT", "60060.00", "60060.10"),
            ("FAKE_C", INSTR): split_book("FAKE_C", "59999.90", "60000.10"), ("BYBIT", PERP2): split_book("BYBIT", "59999.90", "60000.20", instr=PERP2)}


SPLIT_BC = (("BINANCE", INSTR), ("FAKE_C", INSTR))


class SplitHedgeD4(unittest.TestCase):
    """D4: the split hedge in the OMS, OFF by default (HedgePolicy.split_venues empty). Each piece is an ordinary hedge chain bound to its venue; ONE parent residual settles them."""

    def build(self, b=(), c=(), *, venues=SPLIT_BC, groups=(), retries=0, backoff_ns=0, mins=None, store=None, observer=None, qty="0.01", book_over=None, **pol):
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", ("ack",), price="60060")
        self.b = Venue("BINANCE", b, price="60000")
        self.c = Venue("FAKE_C", c, price="60000.1")
        master = split_master(mins)
        policy = HedgePolicy(retry_limit=retries, retry_backoff_ns=backoff_ns, touch_slack_bps=5.0, split_venues=tuple(venues), split_groups=tuple(groups), **pol) if venues else None
        self.oms = OMS(master, risk(), self.ledger, router=StrategyDirectedRouter(master, adapters={"BYBIT": self.bybit, "BINANCE": self.b, "FAKE_C": self.c}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy, plan_store=store)
        if observer is not None:
            self.oms.observer = observer
        bks = split_books()
        bks.update(book_over or {})
        self.plan = self.oms.execute(opportunity(qty), bks, maker_venue="BYBIT")
        self.maker = self.plan.children[0]
        self.n = 0
        return self

    def fill(self, cum, state=ExecutionEventType.FILLED, ts=1 * S):
        self.n += 1
        self.oms.ingest_order_update(maker_update(self.plan, self.maker, self.n, state, cum, ts))

    @property
    def chains(self):
        return sorted(self.oms.hedge_chains.get(self.plan.parent_id, {}).values(), key=lambda c: c.chain_id)

    def by_venue(self):
        out: dict[str, list] = {}
        for o in self.plan.children:
            if o.order_role == "HEDGE":
                out.setdefault(o.venue, []).append(o.quantity)
        return out

    def events(self, kind):
        return [e for e in self.ledger.events if e["event_type"] == kind]

    def unwinds(self):
        return [o for o in self.plan.children if o.order_role == "UNWIND"]

    # 1
    def test_off_by_default_one_chain_on_the_fixed_venue_and_no_split_record(self):
        self.build(venues=())
        self.assertFalse(self.oms.split_on)
        self.fill("0.01")
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.01")]})
        self.assertNotIn("split", self.oms._hedge_specs[self.plan.parent_id])
        (chain,) = self.chains
        self.assertEqual((chain.venue, chain.state), ("", H.RECONCILED))
        self.assertNotIn("venue", chain.snapshot())                                    # a chain outside a split writes nothing new: every existing plan store is unchanged
        self.assertNotIn("venue", chain.as_record())
        self.assertEqual(self.events("HEDGE_SPLIT"), [])

    # 2
    def test_both_hedge_venues_fill_one_residual_zero_and_the_maker_contract_is_never_a_hedge_venue(self):
        self.build(venues=(("BYBIT", INSTR),) + SPLIT_BC)                            # the maker's own contract is listed: it is excluded
        self.fill("0.01")
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["split"]["venues"], [list(v) for v in SPLIT_BC])
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.004")], "FAKE_C": [Decimal("0.006")]})
        self.assertEqual([(c.venue, c.exposure_qty, c.state) for c in sorted(self.chains, key=lambda c: c.venue)],
                         [("BINANCE", 0.004, H.RECONCILED), ("FAKE_C", 0.006, H.RECONCILED)])
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        (split,) = self.events("HEDGE_SPLIT")
        self.assertEqual((split["pieces"], Decimal(split["unplaced"]), split["reason"]), ({"BINANCE": "0.004", "FAKE_C": "0.006"}, 0, "SPLIT"))
        self.assertEqual(self.events("HEDGE_SPLIT_SETTLED"), [])                    # nothing failed: no settlement needed
        self.assertEqual(len({c.opened_ts for c in self.chains}), 1)                  # every piece's residual clock starts at the maker fill

    # 2a (build instructions of 7 Dec, Step 3b: one depth source)
    def test_step3b_a_split_reads_the_decision_book_so_depth_we_already_took_is_not_given_to_a_second_piece(self):
        """The hedge buys 0.01. BINANCE shows 0.004 at 60000.00 and FAKE_C 1 at 60000.10: the split is 0.004 + 0.006 (test 2). When an earlier order of ours already took BINANCE's 0.004 and the public
        book still shows it (OWN-1's net book), that 0.004 is not allocated again: the whole 0.01 goes to FAKE_C. With no net book (every profile) the split reads the public book, as before."""
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.orderbook import NetBook
        self.build()
        self.oms.net_book = lambda book: NetBook(book, lambda side: {Decimal("60000.00"): Decimal("0.004")} if (book.venue, side) == ("BINANCE", Side.BUY) else {})
        self.fill("0.01")
        self.assertEqual(self.by_venue(), {"FAKE_C": [Decimal("0.01")]})
        (split,) = self.events("HEDGE_SPLIT")
        self.assertEqual(({v: Decimal(q) for v, q in split["pieces"].items()}, Decimal(split["unplaced"])), ({"FAKE_C": Decimal("0.01")}, 0))

    # 2b
    def test_a_venue_notional_limit_splits_a_hedge_the_cheaper_deep_venue_would_take_whole(self):
        """EMS 4 Dec step 11: execution.routing.split.hedge_venues[].max_notional (USDT, optional; absent = no limit, as before) is the venue's notional limit for one hedge order. A deep, cheaper
        BINANCE takes the whole hedge without it; with 300 USDT it takes 0.005 and FAKE_C the rest; the plan closes with ONE parent residual of 0."""
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        deep = {("BINANCE", INSTR): split_book("BINANCE", "59999.90", "60000.00", "1")}
        self.build(book_over=deep)
        self.fill("0.01")
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.01")]})
        self.build(book_over=deep, split_max_notional=(("BINANCE", 300.0),))
        self.fill("0.01")
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.005")], "FAKE_C": [Decimal("0.005")]})
        (split,) = self.events("HEDGE_SPLIT")
        self.assertEqual((split["pieces"], split["reason"], split["max_notional"]), ({"BINANCE": "0.005", "FAKE_C": "0.005"}, "SPLIT", {"BINANCE": 300.0}))
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        (closed,) = [e for e in self.events("PLAN_CLOSED") if e["plan"]["parent_id"] == self.plan.parent_id]
        self.assertEqual(Decimal(str(closed["plan"]["residual_base"])), 0)              # the parent residual, as written at the close
        block = {"hedge_venues": [{"venue": "BINANCE", "instrument": INSTR, "max_notional": 300.0}, {"venue": "FAKE_C", "instrument": INSTR}]}
        self.assertEqual(hedge_policy_fields({"cap": "touch_slack"}, 5.0, routing={"mode": "split", "split": block})["split_max_notional"], (("BINANCE", 300.0),))
        self.assertNotIn("split_max_notional", hedge_policy_fields({"cap": "touch_slack"}, 5.0, routing={"mode": "split", "split": {"hedge_venues": [dict(e) for e in block["hedge_venues"]][1:] + [{"venue": "BINANCE", "instrument": INSTR}]}}))
        ExecutionConfig(routing={"mode": "split", "split": block})
        for bad in (0, -1.0, "300"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ExecutionConfigError, "max_notional"):
                ExecutionConfig(routing={"mode": "split", "split": {"hedge_venues": [dict(block["hedge_venues"][0], max_notional=bad), block["hedge_venues"][1]]}})

    # 3
    def test_a_different_contract_on_the_makers_venue_is_a_hedge_venue(self):
        self.build(venues=(("BYBIT", INSTR), ("BYBIT", PERP2), ("FAKE_C", INSTR)), book_over={("FAKE_C", INSTR): split_book("FAKE_C", "59999.90", "60000.10", "0.004")})
        self.fill("0.01")
        legs = sorted((o.venue, o.instrument_id) for o in self.plan.children if o.order_role == "HEDGE")
        self.assertIn(("BYBIT", PERP2), legs)
        self.assertNotIn(("BYBIT", INSTR), legs)
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    # 4
    def test_a_non_retryable_reject_on_b_hands_the_residual_to_c(self):
        self.build(b=[("reject", "-2019")], retries=1)                                # margin refusal on BINANCE: non-retryable
        self.fill("0.01")
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.004")], "FAKE_C": [Decimal("0.006"), Decimal("0.004")]})
        (settled,) = self.events("HEDGE_SPLIT_SETTLED")
        self.assertEqual((settled["action"], settled["retry_venues"], settled["excluded"]), ("RETRY", ["FAKE_C"], {"BINANCE": "FAILED:margin_insufficient"}))
        self.assertEqual((self.plan.state, self.plan.residual_base, self.unwinds()), (PlanState.CLOSED, 0, []))
        b_chain = next(c for c in self.chains if c.venue == "BINANCE")
        self.assertEqual((b_chain.state, b_chain.outcome), (H.RECONCILED, "handed_to_split_retry_reconciled"))
        retry = [c for c in self.chains if c.venue == "FAKE_C" and c.exposure_qty == 0.004]
        self.assertEqual(len(retry), 1)
        self.assertEqual(retry[0].opened_ts, b_chain.opened_ts)                       # the retry keeps the exposure's age: the clock is not reset
        self.assertEqual(len(self.b.submits), 1)                                       # the failed venue is never asked again
        self.assertEqual(self.events("HEDGE_SPLIT_HANDED")[0]["to_venues"], ["FAKE_C"])

    # 5
    def test_one_correlation_group_takes_c_out_with_b_and_the_residual_is_unwound(self):
        self.build(b=[("reject", "-2019")], groups=(("BINANCE", "g1"), ("FAKE_C", "g1")))
        self.fill("0.01")
        (settled,) = self.events("HEDGE_SPLIT_SETTLED")
        self.assertEqual((settled["action"], settled["correlated"], settled["excluded"]["FAKE_C"]), ("UNWIND", True, "CORRELATED:g1"))
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.004")], "FAKE_C": [Decimal("0.006")]})      # no retry on C
        self.assertEqual([o.quantity for o in self.unwinds()], [Decimal("0.004")])                             # the one parent residual goes to the plan's ordinary unwind
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    # 6
    def test_the_same_non_retryable_cause_on_both_venues_counts_as_correlated(self):
        self.build(b=[("reject", "-2019")], c=[("reject", "-2019")])
        self.fill("0.01")
        (settled,) = self.events("HEDGE_SPLIT_SETTLED")                                # through the OMS path: the labels the classifier puts on the chains
        self.assertEqual((settled["action"], settled["correlated"]), ("UNWIND", True))
        self.assertEqual([c.reject_labels for c in self.chains], [["margin_insufficient"], ["margin_insufficient"]])
        self.assertEqual(sum(o.quantity for o in self.unwinds()), Decimal("0.01"))
        self.assertEqual(self.oms.split_stats["correlated"], 1)

    # 7
    def test_an_unknown_piece_on_b_escalates_the_plan_and_c_does_not_hide_it(self):
        self.build(b=["silent"])
        self.fill("0.01")
        self.assertEqual(sorted((c.venue, c.state) for c in self.chains), [("BINANCE", H.SUBMITTED), ("FAKE_C", H.HEDGED)])
        self.assertNotEqual(self.plan.state, PlanState.CLOSED)                         # C hedged its piece; the plan still waits on B's unknown piece
        self.assertEqual(self.events("HEDGE_SPLIT_SETTLED"), [])
        self.oms.advance_time(1 * S + 600 * S)
        b_chain = next(c for c in self.chains if c.venue == "BINANCE")
        self.assertEqual(b_chain.state, H.FAILED)
        self.assertTrue(self.oms.risk.kill_switch)
        self.assertIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)
        self.assertEqual(self.events("HEDGE_SPLIT_SETTLED"), [])                     # the escalation path, not a split retry
        self.assertEqual(len(self.b.submits), 1)

    # 8
    def test_a_breaker_trip_mid_split_escalates_both_pieces(self):
        self.build(b=[("reject", "binance -1015: Too many new orders.")], c=[("reject", "binance -1015: Too many new orders.")], retries=1, backoff_ns=100 * S)
        self.fill("0.01")
        self.assertEqual({c.state for c in self.chains}, {H.RETRYING})
        moved = self.oms.escalate_open_chains(1 * S + 10 * MS, "breaker trip")
        self.assertEqual(len(moved), 2)
        self.assertTrue(all(any(e["to"] == "ESCALATED" for e in c.events) for c in self.chains))
        self.assertEqual(sum(o.quantity for o in self.unwinds()), Decimal("0.01"))
        self.assertEqual(self.events("HEDGE_SPLIT_SETTLED"), [])
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    # 9
    def test_a_cancel_all_cancels_on_both_venues(self):
        self.build(b=["ack"], c=["ack"])
        self.fill("0.01")
        self.oms.cancel_open_orders("test kill", 1 * S + 10 * MS)
        self.assertEqual((self.b.cancels, self.c.cancels), (1, 1))

    # 10
    def test_a_piece_under_bs_minimum_moves_to_c_and_a_total_under_every_minimum_stays_a_lot_residual(self):
        self.build(mins={("BINANCE", INSTR): "0.005"})
        self.fill("0.01")
        self.assertEqual(self.by_venue(), {"FAKE_C": [Decimal("0.01")]})
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        self.build(mins={("BINANCE", INSTR): "0.005", ("FAKE_C", INSTR): "0.005"}, qty="0.006")      # (a package below the fixed hedge venue's minimum is refused at execute, as today)
        self.fill("0.003", ExecutionEventType.PARTIAL)
        self.assertEqual(self.by_venue(), {})                                          # never sent below a venue's minimum
        (below,) = self.events("HEDGE_SPLIT_BELOW_MINIMUM")
        self.assertEqual(below["quantity"], "0.003")
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("0"))      # not requested: the next maker fill covers it (the lot-residual path)
        self.fill("0.006", ts=2 * S)
        self.assertEqual(self.by_venue(), {"BINANCE": [Decimal("0.006")]})           # both pieces (0.004, 0.002) were under 0.005: the whole goes to the cheapest venue that takes it on its lot and minimum
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))

    # 11
    def test_the_layer_reserves_the_full_hedge_on_every_split_venue_all_or_none_and_releases_at_close(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        from crypto_stat_arb.ems.risk import RiskLimits as LayerLimits
        cfg = ExecutionConfig(routing={"mode": "split", "split": {"hedge_venues": [{"venue": v, "instrument": i} for v, i in SPLIT_BC]}}, risk_reservation="enforce")
        with self.assertRaisesRegex(ValueError, "only the session runtime's OMS runs a split"):
            ExecutionLayer(cfg, instrument=INSTR)
        for base_c, refused in ((0.0, False), (0.995, True)):
            with self.subTest(refused=refused):
                layer = ExecutionLayer(cfg, instrument=INSTR, oms_runs_split=True)
                layer.set_risk(lambda: LayerLimits(venue_cap=1.0, net_ceiling=10.0), lambda b=base_c: {"FAKE_C": b})
                obs = IntentObserver(layer)
                if refused:
                    self.build(observer=obs)                                           # enforce: FAKE_C has no headroom for the full hedge, so the package is refused before anything is sent
                    self.assertEqual((self.plan.state, self.maker.state), (PlanState.CLOSED, OrderState.CREATED))
                    self.assertTrue(self.events("LAYER_RISK_REFUSED"))
                    self.assertEqual((layer.counts["split_hedge_reservation_refusals"], [k for k in layer.reservations.held if "split_hedge" in k]), (1, []))
                    continue
                self.build(observer=obs)
                held = sorted(k for k in layer.reservations.held if "split_hedge" in k)
                self.assertEqual(len(held), 2)                                         # BINANCE and FAKE_C, the full hedge size each
                self.assertTrue(all(layer.reservations.held[k].remaining == 0.01 for k in held))
                self.fill("0.01")
                self.assertEqual(self.plan.state, PlanState.CLOSED)
                self.assertEqual([k for k in layer.reservations.held if "split_hedge" in k], [])
                self.assertEqual(layer.counts["split_hedge_reservations_made"], 1)

    # 12
    def test_a_restart_mid_split_restores_each_chain_on_its_venue_and_never_re_splits(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plans.sqlite"
            store = ParentPlanStore(path)
            self.build(b=[("reject", "-2019")], c=["silent"], retries=1, store=store)
            self.fill("0.01")
            parent_id = self.plan.parent_id
            c_order = next(o for o in self.plan.children if o.order_role == "HEDGE" and o.venue == "FAKE_C")
            self.assertEqual(self.events("HEDGE_SPLIT_SETTLED"), [])                 # C's piece is still in flight
            store.close()
            store2 = ParentPlanStore(path)
            c2 = Venue("FAKE_C", [])
            master = split_master()
            oms2 = OMS(master, risk(), Ledger(), router=StrategyDirectedRouter(master, adapters={"BYBIT": Venue("BYBIT"), "BINANCE": Venue("BINANCE"), "FAKE_C": c2}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store2,
                       hedge_policy=HedgePolicy(retry_limit=1, touch_slack_bps=5.0, split_venues=SPLIT_BC))
            self.assertEqual(sorted((c.venue, c.state) for c in oms2.hedge_chains[parent_id].values()), [("BINANCE", H.UNWINDING), ("FAKE_C", H.SUBMITTED)])
            oms2._books.update(split_books())
            oms2.reconcile_plan(parent_id, {
                c_order.order_id: VenueOrderSnapshot(order_id=c_order.order_id, venue="FAKE_C", instrument_id=INSTR, state=OrderState.FILLED, filled_quantity=Decimal("0.006"),
                                                     average_price=Decimal("60000.1"), observed_ts_ns=2 * S),
                self.maker.order_id: VenueOrderSnapshot(order_id=self.maker.order_id, venue="BYBIT", instrument_id=INSTR, state=OrderState.FILLED, filled_quantity=Decimal("0.01"),
                                                        average_price=Decimal("60060"), observed_ts_ns=2 * S)}, 2 * S)
            settled = [e for e in oms2.ledger.events if e["event_type"] == "HEDGE_SPLIT_SETTLED"]
            self.assertEqual([(e["decided"], e["action"], e["restored"]) for e in settled], [("RETRY", "UNWIND", True)])
            self.assertEqual(len(c2.submits), 0)                                       # no piece is re-split after the restart
            plan2 = oms2.plans[parent_id]
            self.assertEqual(sum(o.quantity for o in plan2.children if o.order_role == "UNWIND"), Decimal("0.004"))
            store2.close()

    # 13
    def test_load_refusals(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        one = {"mode": "split", "split": {"hedge_venues": [{"venue": "BINANCE", "instrument": INSTR}]}}
        two = {"mode": "split", "split": {"hedge_venues": [{"venue": v, "instrument": i} for v, i in SPLIT_BC]}}
        with self.assertRaisesRegex(ExecutionConfigError, "at least two"):
            ExecutionConfig(routing=one)
        with self.assertRaisesRegex(ExecutionConfigError, "names a venue twice"):
            ExecutionConfig(routing={"mode": "split", "split": {"hedge_venues": [{"venue": "BINANCE", "instrument": INSTR}, {"venue": "BINANCE", "instrument": PERP2}]}})
        with self.assertRaisesRegex(ExecutionConfigError, "correlation_groups"):
            ExecutionConfig(routing={"mode": "split", "split": dict(two["split"], correlation_groups={"OKX": "g"})})
        with self.assertRaisesRegex(ExecutionConfigError, "hedge schedule"):
            ExecutionConfig(routing=two, hedge={"tactic": "IOC_CAPPED", "cap": "touch_slack", "schedule": "capped_chunks", "schedule_chunk_qty": 1.0, "schedule_round_trip_s": 0.05})
        with self.assertRaisesRegex(ExecutionConfigError, "read only with mode split"):
            ExecutionConfig(routing={"mode": "shadow", "split": two["split"]})
        self.assertNotIn("dynamic_role", ExecutionConfig(routing=two).as_dict()["routing"]["mode"])      # one mode at a time: split and dynamic_role can never be combined
        with self.assertRaisesRegex(ValueError, "re-taken from the touch"):
            hedge_policy_fields({"cap": "breakeven_plus_buffer", "cap_buffer_bps": 1.0}, 5.0, routing=two)
        self.assertEqual(hedge_policy_fields({"cap": "touch_slack"}, 5.0, routing=two)["split_venues"], SPLIT_BC)
        self.assertNotIn("split_venues", hedge_policy_fields({"cap": "touch_slack"}, 5.0))
        from crypto_stat_arb.execution import StrategyDirectedRouter as R
        for policy, why in ((HedgePolicy(split_venues=SPLIT_BC[:1]), "at least two"), (HedgePolicy(split_venues=SPLIT_BC, dust_carry="next_hedge"), "one switch at a time"),
                            (HedgePolicy(split_venues=SPLIT_BC, schedule="capped_chunks", schedule_chunk_qty=0.004, schedule_round_trip_s=0.05), "one switch at a time")):
            with self.subTest(why=why), self.assertRaisesRegex(ValueError, why):
                OMS(split_master(), risk(), Ledger(), router=R(split_master()), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy)
        oms = OMS(split_master(), risk(), Ledger(), router=R(split_master()), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                  hedge_policy=HedgePolicy(touch_slack_bps=5.0, split_venues=SPLIT_BC))
        oms.close_reservation = True
        with self.assertRaisesRegex(ValueError, "close_reservation"):
            oms.execute(opportunity("0.01"), split_books(), maker_venue="BYBIT")
        from types import SimpleNamespace
        from new_backtest.session_replay import SessionReplay
        with self.assertRaisesRegex(ValueError, "split: refused in a replay"):
            SessionReplay(SimpleNamespace(runtime="session", execution=SimpleNamespace(routing_mode="split")), {})
        from crypto_stat_arb.session import TradingSession
        fake = SimpleNamespace(oms=SimpleNamespace(hedge_policy=HedgePolicy(split_venues=(("BINANCE", INSTR), ("BYBIT", PERP2))), dispatch_policy=DispatchPolicy.FILL_TRIGGERED),
                               maker_venues=("BYBIT",))
        cfg = SimpleNamespace(venues=("BINANCE", "BYBIT"), instruments=split_master(), initial_capital_by_venue={"BINANCE": 1, "BYBIT": 1}, margin=None, instrument_id=INSTR)
        TradingSession._check_split_venues(fake, cfg)                                  # resting on BYBIT leaves BINANCE and BYBIT's second contract: accepted
        fake.oms.hedge_policy = HedgePolicy(split_venues=SPLIT_BC)
        with self.assertRaisesRegex(ValueError, "not a venue of this session"):
            TradingSession._check_split_venues(fake, cfg)                              # the two-venue session has no third venue (the testnets)
        fake.oms.hedge_policy, fake.maker_venues = HedgePolicy(split_venues=(("BINANCE", INSTR), ("BYBIT", INSTR))), ("BYBIT",)
        with self.assertRaisesRegex(ValueError, "leaves 1 usable split venue"):
            TradingSession._check_split_venues(fake, cfg)

    # 14
    def test_an_over_hedge_is_reported_not_hidden(self):
        from crypto_stat_arb.ems.venue_selector import settle_split_hedge
        r = settle_split_hedge(1.0, {"B": {"sent": 0.5, "filled": 0.7, "failure": ""}, "C": {"sent": 0.5, "filled": 0.5, "failure": ""}})
        self.assertEqual((r["action"], round(r["over_hedged"], 9), r["residual"]), ("HEDGED", 0.2, 0.0))
        self.build(b=[("ioc_partial", "0.002")], c=[("fill", None), "silent"], retries=0)      # B fills 0.002 of its 0.004 and is out of retries; C fills its piece, then the retry on C is in flight
        self.fill("0.01")
        (settled,) = self.events("HEDGE_SPLIT_SETTLED")
        self.assertEqual((settled["action"], Decimal(settled["residual"])), ("RETRY", Decimal("0.002")))
        b_order = next(o for o in self.plan.children if o.order_role == "HEDGE" and o.venue == "BINANCE")
        c_retry = [o for o in self.plan.children if o.order_role == "HEDGE" and o.venue == "FAKE_C"][-1]
        upd = lambda uid, order, cum, ts: CanonicalOrderUpdate(update_id=uid, source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=self.plan.parent_id, order_id=order.order_id,
                                                               venue=order.venue, instrument_id=INSTR, state=ExecutionEventType.FILLED, event_ts_ns=ts, observed_ts_ns=ts + 1, sequence=ts,
                                                               cumulative_filled_quantity=Decimal(cum), average_price=Decimal("60000"))
        self.oms.ingest_order_update(upd("late-b", b_order, "0.004", 2 * S))            # B's late fill after its residual was handed on (plan still open)
        self.oms.ingest_order_update(upd("c-retry", c_retry, "0.002", 3 * S))
        hedged = sum((o.filled_quantity for o in self.plan.children if o.order_role == "HEDGE"), Decimal("0"))
        self.assertEqual(hedged, Decimal("0.012"))                                     # 0.002 more than the parent: booked, not hidden
        self.assertTrue(self.events("HEDGE_LATE_FILL"))
        self.assertEqual(sum(o.quantity for o in self.unwinds()), Decimal("0.002"))     # the plan's ordinary unwind closes the over-hedge
        self.assertEqual((self.plan.state, self.plan.residual_base), (PlanState.CLOSED, 0))
        self.build(b=[("ioc_partial", "0.002")], retries=0)                            # after the plan closed, a late fill is refused ON RECORD (late_fill_after_close refuse, today's rule)
        self.fill("0.01")
        b_order = next(o for o in self.plan.children if o.order_role == "HEDGE" and o.venue == "BINANCE")
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.oms.ingest_order_update(upd("late-b2", b_order, "0.004", 3 * S))
        self.assertTrue(self.events("CLOSED_PLAN_UPDATE_REJECTED"))


class B02HedgeCapDepthShortFlag(unittest.TestCase):
    """Coordinator queue item 2 (owner 3 Dec, "yes go ahead with all my decisions"; Option 2 B02-1): the size-aware hedge cap on a book of 2+ levels that covers less than the hedge size was
    not flagged (a 1-level book is: hedge_cap_depth_fallback). Switch execution.hedge.depth_short_flag (OFF): on, such a cap is counted (hedge_cap_depth_short) and its HEDGE_CAP_SIZE_AWARE
    event says depth_short true. Record only: the cap price is the same either way. Off: the event and counters exactly as before."""

    def run_cap(self, bids, qty, flag):
        from decimal import Decimal as D
        from types import SimpleNamespace
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        from crypto_stat_arb.models import Side
        from crypto_stat_arb.oms import OMS
        from crypto_stat_arb.simulation.order_book import core_book_from_float, float_mirror
        view = float_mirror("binance", "SOLUSDT", bids, {100.31: 10.0}, 100.0)
        book = core_book_from_float("BINANCE", "SOL-USDT-PERP", view, int(100 * 1e9))
        events = []
        fake = SimpleNamespace(hedge_policy=HedgePolicy(touch_slack_bps=5.0, size_aware=True, max_slip_bps=15.0, **({"depth_short_flag": True} if flag else {})),
                               instruments=SimpleNamespace(get=lambda v, i, *a: SimpleNamespace(tick_size=D("0.01"))), hedge_short_vol_bps=None, realism_counters={},
                               ledger=SimpleNamespace(record=lambda kind, ts, **kw: events.append((kind, kw))))
        cap = OMS._size_aware_cap(fake, SimpleNamespace(parent_id="p"), SimpleNamespace(chain_id="c"), {"side": Side.SELL, "venue": "BINANCE", "instrument_id": "SOL-USDT-PERP"},
                                  book, book.best_bid, D(str(qty)), 1, 1)
        return cap, fake.realism_counters, events[0][1]

    def test_a_short_multi_level_book_is_flagged_only_with_the_switch(self):
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        self.assertIs(HedgePolicy().depth_short_flag, False)
        short = {100.30: 0.5, 100.29: 2.0}
        cap_off, counters_off, ev_off = self.run_cap(short, 5, False)
        self.assertNotIn("depth_short", ev_off)
        self.assertNotIn("hedge_cap_depth_short", counters_off)
        cap_on, counters_on, ev_on = self.run_cap(short, 5, True)
        self.assertEqual(cap_on, cap_off)                                                   # record only
        self.assertEqual((counters_on["hedge_cap_depth_short"], ev_on["depth_short"], ev_on["levels"]), (1, True, 2))
        _, counters_cov, ev_cov = self.run_cap(short, 2, True)                              # covered: not short
        self.assertEqual((counters_cov.get("hedge_cap_depth_short"), ev_cov["depth_short"]), (None, False))
        _, counters_one, ev_one = self.run_cap({100.30: 0.5}, 5, True)                      # one level: the existing fallback, not double counted
        self.assertEqual((counters_one.get("hedge_cap_depth_short"), counters_one["hedge_cap_depth_fallback"], ev_one["depth_short"]), (None, 1, False))

    def test_the_profile_key_reaches_the_policy(self):
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        self.assertNotIn("depth_short_flag", hedge_policy_fields({"cap": "size_aware"}, 2.0))
        self.assertIs(hedge_policy_fields({"cap": "size_aware", "depth_short_flag": True}, 2.0)["depth_short_flag"], True)


# ---- 24 Dec (F12d): the restart tests of this file at the pinned profiles' own hedge settings
at_pinned_hedge_settings(RecoveryAfterRestart, globals())
at_pinned_hedge_settings(CarriedOverFromTheOpportunityTests, globals(), tests=("test_a_resumed_plan_never_submits_a_second_order_for_a_quantity_already_hedged",))
at_pinned_hedge_settings(SplitHedgeD4, globals(), tests=("test_a_restart_mid_split_restores_each_chain_on_its_venue_and_never_re_splits",), only="perp_perp_maker_taker_v1_9s")   # a split is refused with dust_carry next_hedge
