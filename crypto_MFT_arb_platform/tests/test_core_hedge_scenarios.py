"""Phase C: the hedge scenarios of tests/test_integration_scenarios.py (S04, S05, S16, S17, S18, S19 and the non-valid-book case) run through the CORE path
(OMS under FILL_TRIGGERED, scripted venues) with the backtester's hand-calculated result written beside each.

Same shape as the backtester scripts: maker BUY 2.0 @100.0 on BYBIT, hedge SELL on BINANCE at 99.0, unwinds sell on BYBIT at 99.0. Compared: the fills (venue, side, quantity, price),
the final positions, the counts (retries, rejected attempts, unwinds, queries), AND fees and cash per venue. The core FeeSchedule is set to the old path's rates: bybit maker -0.5 bps
taker 5.5 (bybit_perp_mm), binance maker 2.0 taker 5.0 (binance_perp_vip0), so the old cash lines apply unchanged: cash(v) = sell notional - buy notional - fees on v. Where the old scenario is a `test_target_*` that fails today on the backtester (S05 ghost, S18 blind unwind), the core must pass it.

The delays and outages of the old scripts are simulation: here a venue simply answers late, never, or only after the query, which is what the core rules react to."""
from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from crypto_stat_arb.execution import (DispatchPolicy, ExecutionEventType, OrderTimeoutPolicy, StrategyDirectedRouter, VenueOrderStatus)
from crypto_stat_arb.hedge_lifecycle import HedgePolicy, HedgeState as H
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import OrderState, Side
from crypto_stat_arb.oms import OMS

from test_fill_triggered import INSTR, MS, S, Venue, at_pinned_hedge_settings, book_at, cb, maker_update
from test_oms import instrument_master, make_book, opportunity, risk


def scenario_instruments():
    """The instrument master with the old path's fee rates (bybit_perp_mm, binance_perp_vip0): the same numbers the backtester scenarios were hand-calculated with."""
    from crypto_stat_arb.instruments import InstrumentMaster
    from crypto_stat_arb.models import Instrument
    rates = {"BYBIT": ("-0.5", "5.5"), "BINANCE": ("2.0", "5.0")}
    return InstrumentMaster([Instrument(instrument_id=INSTR, venue=v, symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.10"), quantity_step=Decimal("0.001"),
                                        min_quantity=Decimal("0.001"), min_notional=Decimal("5"), maker_fee_bps=Decimal(rates[v][0]), taker_fee_bps=Decimal(rates[v][1]))
                             for v in ("BINANCE", "BYBIT")])


def scenario_books():
    return {("BYBIT", INSTR): make_book("BYBIT", "99.0", "101.0", "5"), ("BINANCE", INSTR): make_book("BINANCE", "99.0", "101.0", "5")}


class Scenario(unittest.TestCase):
    def build(self, hedge=(), *, policy=None, timeout=None, qty="2.0", query=None, residual=None):
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", ["ack"], price="99.0")             # the maker rests; an unwind sells here at 99.0
        self.up = False
        self.binance = Venue("BINANCE", hedge, price="99.0", query=query)
        self.books = scenario_books()
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy, order_timeout_policy=timeout, residual_policy=residual)
        opp = replace(opportunity(qty), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        self.plan = self.oms.execute(opp, self.books, maker_venue="BYBIT")
        self.maker = self.plan.children[0]
        self.n = 0
        return self

    def maker_fill(self, cum, ts, state=ExecutionEventType.PARTIAL):
        self.n += 1
        u = maker_update(self.plan, self.maker, self.n, state, cum, ts)
        self.oms.ingest_order_update(replace(u, average_price=Decimal("100.0")))

    @property
    def chain(self):
        (c,) = self.oms.hedge_chains[self.plan.parent_id].values()
        return c

    def fills(self):
        out = []
        for o in self.plan.children:
            if o.filled_quantity > 0:
                out.append((o.venue, o.side.value, float(o.filled_quantity), float(o.average_price)))
        return out

    def position(self, venue):
        return float(sum(((o.filled_quantity if o.side.value == "BUY" else -o.filled_quantity) for o in self.plan.children if o.venue == venue), Decimal("0")))

    def cash(self, venue):
        """cash(v) = sell notional - buy notional - fees booked on v (a rebate is a negative fee), the same definition the backtester scenarios use."""
        c = Decimal("0")
        for o in self.plan.children:
            if o.venue == venue:
                n = o.filled_quantity * o.average_price
                c += (n if o.side.value == "SELL" else -n) - o.fee
        return float(c)

    def fees(self):
        return float(sum((o.fee for o in self.plan.children), Decimal("0")))

    def assert_money(self, bybit, binance, fees):
        """Cash per venue and total fees against the old path's hand-calculated numbers (9 decimals)."""
        self.assertAlmostEqual(self.cash("BYBIT"), bybit, places=9)
        self.assertAlmostEqual(self.cash("BINANCE"), binance, places=9)
        self.assertAlmostEqual(self.fees(), fees, places=9)

    def unwinds(self):
        return [o for o in self.plan.children if o.order_role == "UNWIND"]


class S01CleanFillAndHedge(Scenario):
    """OLD: maker buy 2.0 @100 bybit, hedge sell 2.0 @99.0 binance; position +2.0 / -2.0; orders sent 2; hedges sent 1, filled 1; one signal, fully hedged;
    fees 0.089, cash bybit -199.99, binance +197.901, total -2.089."""

    def test_core_path(self):
        self.build(hedge=[("fill", None)])
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BINANCE", "SELL", 2.0, 99.0)])
        self.assertEqual((len(self.bybit.submits) + len(self.binance.submits), len(self.binance.submits)), (2, 1))
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, -2.0))
        self.assert_money(-199.99, 197.901, 0.089)
        self.assertAlmostEqual(self.cash("BYBIT") + self.cash("BINANCE"), -2.089, places=9)
        self.assertEqual(self.chain.state, H.RECONCILED)
        self.assertEqual(self.plan.terminal_outcome, "FILLED")


class S02MakerPartialFill(Scenario):
    """OLD: print 1.7 fills 1.2 of the maker; hedge sell 1.2 @99.0 for the filled quantity only; fees -0.006 + 0.0594 = 0.0534; cash bybit -119.994, binance +118.7406; position +1.2 / -1.2;
    the other 0.8 rests until its lifetime ends and is cancelled; still exactly one hedge, position unchanged."""

    def test_core_path(self):
        self.build(hedge=[("fill", None)])
        self.maker_fill("1.2", 5 * S)
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 1.2, 100.0), ("BINANCE", "SELL", 1.2, 99.0)])
        self.assert_money(-119.994, 118.7406, 0.0534)
        self.assertEqual(self.maker.state, OrderState.PARTIAL)                         # the other 0.8 is still resting
        self.oms.cancel_open_orders("lifetime ended", 15 * S)                          # the quote's time in force ends
        self.assertEqual(self.maker.state, OrderState.CANCELLED)
        self.assertEqual(len(self.binance.submits), 1)                                 # still exactly one hedge
        self.assertEqual(len(self.fills()), 2)
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (1.2, -1.2))
        self.assert_money(-119.994, 118.7406, 0.0534)
        self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 0)


class S03MakerNeverFills(Scenario):
    """OLD: the maker never fills: no hedge, no position, fees 0, cash 0 / 0, orders sent 1, nothing left resting. (3b, depth-only fills from the legacy fill setting, is the maker
    simulator's behaviour: Phase D.)"""

    def test_core_path(self):
        self.build(hedge=[("fill", None)])
        self.oms.cancel_open_orders("lifetime ended", 15 * S)
        self.assertEqual(self.fills(), [])
        self.assertEqual((len(self.bybit.submits) + len(self.binance.submits), len(self.binance.submits)), (1, 0))
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assert_money(0.0, 0.0, 0.0)
        self.assertEqual(self.maker.state, OrderState.CANCELLED)


class S04HedgeRejectedRetryThenUnwind(Scenario):
    """OLD (backtester): retries 2, rejected hedge attempts 3, unwinds 1; fills maker buy 2.0 @100 bybit, unwind sell 2.0 @99.0 bybit; positions 0 / 0; no hedge fill on binance."""

    def test_core_path(self):
        self.build(hedge=[("reject", "-1003")] * 3, policy=HedgePolicy(retry_limit=2, retry_backoff_ns=250 * MS))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for t in (5.3, 5.6, 6.0):
            self.oms.advance_time(int(t * S))
        c = self.chain
        self.assertEqual((c.retries, len(c.reject_labels)), (2, 3))
        self.assertEqual(len(self.unwinds()), 1)
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BYBIT", "SELL", 2.0, 99.0)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assertEqual(c.outcome, "unwound_reconciled")
        self.assert_money(-2.0989, 0.0, 0.0989)                                       # OLD: cash bybit -2.0989, binance 0, fees 0.0989


class S05LostAckThenGhostFillAtReconnect(Scenario):
    """OLD target (fails on the backtester): maker 1.2 of 2.0 filled, hedge into a gateway outage, written off at the ack timeout, delivered at reconnect. Requirement: query before
    replacing, exactly ONE hedge ever exists. Final bybit +1.2, binance -1.2, net 0, no unwind, no ghost over-hedge, the 1.2 stays reserved until the order is found.
    OLD today: unwinds_sent 1 at 7.0, then the ghost sells 1.2: net -1.2."""

    def test_core_path_one_hedge_flat_after_reconnect(self):
        timeout = OrderTimeoutPolicy(report_timeout_ns=2 * S, query_interval_ns=1 * S, max_queries=6, kill_on_unresolved=True)
        down = {"v": True}
        self.build(hedge=["silent"], timeout=timeout, query=lambda oid: None if down["v"] else VenueOrderStatus(
            order_id=oid, venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.FILLED, cumulative_filled_quantity=Decimal("1.2"), average_price=Decimal("99.0")))
        self.maker_fill("1.2", 5 * S)
        self.oms.advance_time(int(7.5 * S))
        c = self.chain
        self.assertEqual(c.state, H.UNKNOWN)                                         # not written off, not replaced, not unwound
        self.assertEqual(len(self.unwinds()), 0)
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 1)   # the exposure is still reserved while the hedge is unresolved
        self.assertEqual(self.position("BYBIT"), 1.2)
        self.oms.advance_time(int(9.5 * S))
        self.assertEqual(c.state, H.UNKNOWN)
        down["v"] = False                                                            # reconnect: the query is answered
        self.oms.advance_time(int(10.5 * S))
        self.assertEqual(c.state, H.HEDGED)
        self.assertEqual(len(self.binance.submits), 1)                               # one hedge order ever
        self.assertEqual(len(self.unwinds()), 0)
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (1.2, -1.2))
        self.assert_money(-119.994, 118.7406, 0.0534)                                 # hand-calculated as S02: -1.2x100x0.5/1e4 + 1.2x99x5/1e4


class S16DelayedHedgeMissesWhenTheBookMoves(Scenario):
    """OLD (a) book unchanged: fills maker buy 2.0 @100 and sell 2.0 @99.0 binance, positions +2.0 / -2.0, open 1.003 s.
    OLD (b) bids fall through the hedge limit: failed_price_moved 1, the strategy unwinds: fills maker buy 2.0 @100 and unwind sell 2.0 @99.0 bybit, positions 0 / 0, outcome unwound."""

    def test_a_book_unchanged(self):
        self.build(hedge=["ack"])
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        hedge = [o for o in self.plan.children if o.order_role == "HEDGE"][0]
        self.n += 1
        from crypto_stat_arb.execution import CanonicalOrderUpdate, OrderUpdateSource
        self.oms.ingest_order_update(CanonicalOrderUpdate(update_id="late-fill", source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=self.plan.parent_id, order_id=hedge.order_id,
                                                         venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.FILLED, event_ts_ns=int(6.003 * S), observed_ts_ns=int(6.003 * S),
                                                         sequence=1, cumulative_filled_quantity=Decimal("2.0"), average_price=Decimal("99.0")))
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BINANCE", "SELL", 2.0, 99.0)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, -2.0))
        self.assertAlmostEqual(self.chain.residual_exposure_duration_s, 1.003, places=3)       # open for the 1.003 s the old scenario measured
        self.assert_money(-199.99, 197.901, 0.089)                                    # OLD: cash -199.99 / +197.901, fees 0.089

    def test_b_book_moves_through_the_limit(self):
        self.build(hedge=["ioc_nofill"])                                              # arrives late, the bids are 98 / 97: nothing inside the limit
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        c = self.chain
        self.assertEqual(c.reject_labels, ["ioc_unfilled"])                           # the engine refusal (old counter: failed_price_moved 1)
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BYBIT", "SELL", 2.0, 99.0)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assertEqual(c.outcome, "unwound_reconciled")
        self.assert_money(-2.0989, 0.0, 0.0989)                                       # OLD: -2.0989 / 0, fees 0.0989


class S17PartialHedgeFill(Scenario):
    """OLD: the hedge fills 1.0 of 2.0, the rest fails like a rejection, response unwind. Fills: maker buy 2.0 @100, sell 1.0 @99.0 binance, unwind sell 1.0 @99.0 bybit.
    Positions bybit +1.0, binance -1.0, net 0; unwound_qty 1.0."""

    def test_core_path(self):
        self.build(hedge=[("ioc_partial", "1.0")])
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        c = self.chain
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BINANCE", "SELL", 1.0, 99.0), ("BYBIT", "SELL", 1.0, 99.0)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (1.0, -1.0))
        self.assertEqual((c.partial_fills, c.unwound_qty), (1, 1.0))
        self.assert_money(-101.04445, 98.9505, 0.09395)                               # OLD: bybit -101.04445, binance +98.9505, fees 0.09395


class S18OutageBlackholeThenUnwind(Scenario):
    """OLD today: unwind sent at the ack timeout (7.0) with no query. OLD target (fails on the backtester): at 7.5 no unwind yet, maker fill still open (bybit +2.0, binance 0),
    the 2.0 still reserved. After the query finds nothing the replacement is allowed (here: no retry budget, so the unwind: sell 2.0 on bybit @99.0, positions 0 / 0)."""

    def test_core_path_no_unwind_before_the_query_and_the_unwind_after_it_finds_nothing(self):
        timeout = OrderTimeoutPolicy(report_timeout_ns=2 * S, query_interval_ns=1 * S, max_queries=6, kill_on_unresolved=True)
        down = {"v": True}
        self.build(hedge=["silent"], timeout=timeout, query=lambda oid: None if down["v"] else VenueOrderStatus(
            order_id=oid, venue="BINANCE", instrument_id=INSTR, state=None, reason="order unknown to venue"))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(int(7.5 * S))
        c = self.chain
        self.assertEqual((c.state, len(self.unwinds())), (H.UNKNOWN, 0))
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, 0.0))
        self.assertEqual(self.oms.risk.stats_snapshot()["active_reservations"], 1)
        down["v"] = True
        self.oms.advance_time(int(9.5 * S))
        down["v"] = False
        self.oms.advance_time(int(10.5 * S))
        self.assertEqual(len(self.unwinds()), 1)
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BYBIT", "SELL", 2.0, 99.0)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assert_money(-2.0989, 0.0, 0.0989)                                       # OLD (today's blind unwind) ends with the same cash: the unwind itself is the same


class S19LostAckOnTheHedgeIsResolvedByQueryNotRetry(Scenario):
    """OLD: the hedge executes but its acknowledgement is lost; the strategy is UNKNOWN and resolves it by a query, never a retry. Fills maker buy 2.0 @100, sell 2.0 @99.0 binance;
    retries_sent 0; positions +2.0 / -2.0."""

    def test_core_path(self):
        self.build(hedge=["silent"], policy=HedgePolicy(retry_limit=3), query=lambda oid: VenueOrderStatus(
            order_id=oid, venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.FILLED, cumulative_filled_quantity=Decimal("2.0"), average_price=Decimal("99.0")))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(int(8 * S))
        c = self.chain
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual((c.retries, c.state), (0, H.RECONCILED))
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BINANCE", "SELL", 2.0, 99.0)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, -2.0))
        self.assert_money(-199.99, 197.901, 0.089)                                    # OLD: -199.99 / +197.901, fees 0.089


class HedgeOnANonValidBook(Scenario):
    """OLD today: without faults the hedge is refused on a stale book and the fill is flattened at once; with faults the hedge does not look at the book state (the Phase B finding).
    CORE RULE: the hedge is held (HEDGE_PENDING) while its book is not valid; it is sent when the book is valid, or the residual age limit escalates it to the unwind. Never sent
    blind, never flattened at once, never dropped. The old 'flatten at once' is the escalation here, after the age limit."""

    def test_held_then_sent_when_the_book_is_valid(self):
        self.build(hedge=[("fill", None)])
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual((self.chain.state, len(self.binance.submits)), (H.HEDGE_PENDING, 0))
        fresh = book_at("BINANCE", "99.0", "101.0", 5_500 * MS)
        self.oms._books[("BINANCE", INSTR)] = fresh
        self.oms.on_book_update("BINANCE", INSTR, 5_600 * MS)
        self.assertEqual(self.fills(), [("BYBIT", "BUY", 2.0, 100.0), ("BINANCE", "SELL", 2.0, 99.0)])

    def test_held_until_the_age_limit_then_unwound(self):
        self.build(hedge=[("fill", None)])
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(11 * S)
        self.assertEqual(len([o for o in self.plan.children if o.order_role == "HEDGE"]), 0)
        self.assertTrue(any(e["to"] == "ESCALATED" for e in self.chain.events))
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))



class FailureCasesFromTheReportsNotInH01ToH40OrS1ToS19(Scenario):
    """Phase C review (8 Nov), item 2b. Cases found in the five source reports that neither the H01-H40 catalogue nor the S1-S19 scripts has, each as a core-path scenario:
      U1  an UNWIND that itself fills only partly (hedge_failure_study section 2: 'a partial unwind is never completed')
      U2  an unwind needed while the unwind venue's book is not valid (study section 2: 'silent skips')
      U3  a new package while an earlier hedge is UNKNOWN (deep dive: count_unknown_exposure, 'double exposure up to 2x')
      U4  every unwind order lost: attempts exhausted, the persistent alarm, no new risk, and the kill switch 30 s into the breach (deep dive: 'stuck unwind', O30 / O120)
      U5  the cancel loses the race: the venue answers the cancel with 'order does not exist' because the order filled, then the fill report arrives (lifecycle report: cancel found nothing)
      U6  a reject report after a maker fill (lifecycle report D-06)
    The old results are the reports' own words; the core's behaviour is asserted. One difference worth knowing: the core completes an unwind on the next venue in its priority list, so a
    partly filled unwind leaves the pair flat NET but not flat per venue (the backtester unwinds on the maker venue only)."""

    def residual(self, kill=True):
        from crypto_stat_arb.execution import ResidualPolicy
        return ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, kill_after_ns=30 * S if kill else None, hedge_venue_priority=("BYBIT", "BINANCE"))

    def second_package(self, oid="op-2"):
        opp = replace(opportunity("2.0"), opportunity_id=oid, buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        return self.oms.execute(opp, self.books, maker_venue="BYBIT")

    def test_u1_a_partly_filled_unwind_is_completed_not_dropped(self):
        self.build(hedge=[("reject", "-2019")], residual=self.residual())
        self.bybit.script = [("ioc_partial", "1.2"), ("fill", None)]
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for k in range(1, 8):
            self.oms.advance_time(int((5 + 0.2 * k) * S))
        u = self.unwinds()
        self.assertEqual([(o.venue, o.quantity, o.filled_quantity) for o in u], [("BYBIT", Decimal("2.0"), Decimal("1.2")), ("BINANCE", Decimal("0.8"), Decimal("0.8"))])
        self.assertEqual(sum(o.filled_quantity for o in u), Decimal("2.0"))               # the whole 2.0 was unwound: the remainder was sent, not left open
        self.assertEqual(self.position("BYBIT") + self.position("BINANCE"), 0.0)           # net flat
        self.assertEqual(self.chain.state, H.RECONCILED)

    def test_u2_an_unwind_on_a_non_valid_book_is_recorded_as_skipped_and_goes_to_the_next_venue(self):
        self.build(hedge=[("reject", "-2019")], residual=self.residual())
        self.bybit.script = [("fill", None)]
        self.books[("BYBIT", INSTR)].start_resync("x")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for k in range(1, 8):
            self.oms.advance_time(int((5 + 0.2 * k) * S))
        events = [e["event_type"] for e in self.ledger.events]
        self.assertIn("UNWIND_VENUE_SKIPPED", events)                                       # not silent
        self.assertEqual([(o.venue, o.filled_quantity) for o in self.unwinds()], [("BINANCE", Decimal("2.0"))])
        self.assertEqual(self.position("BYBIT") + self.position("BINANCE"), 0.0)

    def test_u3_no_new_package_while_a_hedge_is_unknown_and_one_is_admitted_after_the_answer(self):
        down = {"v": True}
        timeout = OrderTimeoutPolicy(report_timeout_ns=2 * S, query_interval_ns=1 * S, max_queries=6, kill_on_unresolved=True)
        self.build(hedge=["silent"], timeout=timeout, query=lambda oid: None if down["v"] else VenueOrderStatus(
            order_id=oid, venue="BINANCE", instrument_id=INSTR, state=ExecutionEventType.FILLED, cumulative_filled_quantity=Decimal("2.0"), average_price=Decimal("99.0")))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(int(7.5 * S))
        self.assertEqual(self.chain.state, H.UNKNOWN)
        sent_before = len(self.bybit.submits)
        blocked = self.second_package("op-2")
        self.assertEqual((blocked.terminal_outcome, len(self.bybit.submits)), ("REJECTED", sent_before))        # refused, nothing sent
        self.assertTrue(any(e["event_type"] == "NEW_RISK_HELD_HEDGE_UNKNOWN" for e in self.ledger.events))
        down["v"] = False
        self.oms.advance_time(int(10.5 * S))
        self.assertIn(self.chain.state, (H.HEDGED, H.RECONCILED))                              # the query found it executed; the plan has closed, so RECONCILED
        self.bybit.script = ["ack"]
        admitted = self.second_package("op-3")
        self.assertNotEqual(admitted.terminal_outcome, "REJECTED")                           # the venue answered: new risk is allowed again

    def test_u4_every_unwind_lost_ends_in_the_alarm_no_new_risk_and_the_kill_switch_30_s_into_the_breach(self):
        self.build(hedge=[("reject", "-2019")], residual=self.residual())
        self.bybit.script = [("reject", "-2019")] * 6
        self.binance.script = [("reject", "-2019")] * 6
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        killed_at = None
        for k in range(1, 120):
            self.oms.advance_time(int((5 + 0.5 * k) * S))
            if self.oms.risk.kill_switch:
                killed_at = 5 + 0.5 * k
                break
        self.assertEqual(self.chain.state, H.FAILED)
        self.assertEqual(len(self.unwinds()), 3)                                              # the budget of three, then the alarm; nothing silent
        self.assertIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)
        self.assertEqual(self.second_package("op-2").terminal_outcome, "REJECTED")           # no new risk until an operator resets the alarm
        self.assertIsNotNone(killed_at)
        self.assertAlmostEqual(killed_at, 5.0 + 30.5, delta=1.0)                              # stage 2 of the residual limit: kill at 30 s after the breach began

    def test_u5_a_cancel_that_loses_the_race_to_a_fill_still_gets_its_hedge(self):
        self.build(hedge=[("fill", None), ("fill", None)])
        self.maker_fill("1.0", 5 * S)
        real = self.bybit.handle
        from crypto_stat_arb.execution import OrderAction
        from test_fill_triggered import cb

        def handle(req, book):
            if req.action == OrderAction.CANCEL:
                return (cb(req, ExecutionEventType.REJECTED, reason="EC_OrigClOrdIDDoesNotExist"),)       # the venue: no such open order, it filled
            return real(req, book)
        self.bybit.handle = handle
        self.oms.cancel_open_orders("ttl", 6 * S)
        self.assertEqual(self.maker.state, OrderState.CANCEL_PENDING)                          # a rejected cancel says nothing reliable about the order
        self.maker_fill("2.0", 6 * S + 1000, ExecutionEventType.FILLED)
        chains = list(self.oms.hedge_chains[self.plan.parent_id].values())
        self.assertEqual([c.exposure_qty for c in chains], [1.0, 1.0])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, -2.0))      # the late fill was hedged
        self.assertTrue(all(c.state == H.RECONCILED for c in chains))

    def test_u6_a_reject_report_after_a_maker_fill_keeps_the_fill_hedges_it_and_alarms_once(self):
        self.build(hedge=[("fill", None)])
        self.maker_fill("1.0", 5 * S)
        self.n += 1
        self.oms.ingest_order_update(replace(maker_update(self.plan, self.maker, self.n, ExecutionEventType.REJECTED, "1.0", 6 * S), average_price=Decimal("100.0")))
        self.assertEqual(self.maker.state, OrderState.PARTIAL)                                 # the fill is kept
        self.assertEqual([(c.exposure_qty, c.state) for c in self.oms.hedge_chains[self.plan.parent_id].values()], [(1.0, H.HEDGED)])
        events = [e["event_type"] for e in self.ledger.events]
        self.assertEqual((events.count("REJECT_AFTER_FILL_ALARM"), events.count("REJECT_AFTER_FILL_REQUERIED")), (1, 1))


class _LotVenues:
    """Binance lot 0.1, Bybit 0.001: a part-lot residual is possible on the hedge venue."""


    def build(self, *a, **k):
        import test_core_hedge_scenarios as me
        real = me.scenario_instruments

        def lots():
            from crypto_stat_arb.instruments import InstrumentMaster
            from crypto_stat_arb.models import Instrument
            rows = {"BYBIT": ("-0.5", "5.5", "0.001"), "BINANCE": ("2.0", "5.0", "0.1")}
            return InstrumentMaster([Instrument(instrument_id=INSTR, venue=v, symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.10"), quantity_step=Decimal(rows[v][2]),
                                                min_quantity=Decimal(rows[v][2]), min_notional=Decimal("5"), maker_fee_bps=Decimal(rows[v][0]), taker_fee_bps=Decimal(rows[v][1]))
                                     for v in ("BINANCE", "BYBIT")])
        me.scenario_instruments = lots
        try:
            return super().build(*a, **k)
        finally:
            me.scenario_instruments = real

    def hedge_qty(self):
        return [float(o.quantity) for o in self.plan.children if o.order_role == "HEDGE"]

    def residual_events(self):
        return [e for e in self.ledger.events if e["event_type"] == "HEDGE_LOT_RESIDUAL"]


class HedgeLotRounding(_LotVenues, Scenario):
    """11 Nov (owner): the hedge is a whole number of the hedge venue's lots. Cumulative target floored to the lot; a part-lot residual is carried to the next maker fill and
    is on record while it is open; a quantity already on the lot behaves exactly as before. Binance lot 0.1 here (Bybit 0.001), so a maker fill of 0.25 hedges 0.2."""

    def test_a_part_lot_fill_hedges_the_whole_lots_and_records_the_residual(self):
        self.build(qty="1.0")
        self.maker_fill("0.25", 5 * S)
        self.assertEqual(self.hedge_qty(), [0.2])
        (ev,) = self.residual_events()
        self.assertEqual((ev["residual"], ev["hedged_target"], ev["lot"], ev["venue"]), ("0.05", "0.2", "0.1", "BINANCE"))
        self.assertEqual(self.oms.realism_counters["hedge_lot_residual"], 1)

    def test_the_residual_is_carried_to_the_next_fill_never_lost(self):
        self.build(qty="1.0")
        self.maker_fill("0.25", 5 * S)
        self.maker_fill("0.40", 6 * S)                       # cumulative 0.40 -> target 0.4: the next hedge is 0.2, the residual is gone
        self.assertEqual(self.hedge_qty(), [0.2, 0.2])
        self.assertEqual(len(self.residual_events()), 1)      # one event for the one residual that opened; closing it is silent
        self.maker_fill("0.43", 7 * S)                        # a new part-lot residual of 0.03
        self.assertEqual(self.hedge_qty(), [0.2, 0.2])         # below one lot: nothing to send
        self.assertEqual([e["residual"] for e in self.residual_events()], ["0.05", "0.03"])

    def test_a_fill_below_one_lot_sends_no_hedge_and_leaves_the_exposure_on_record(self):
        self.build(qty="1.0")
        self.maker_fill("0.06", 5 * S)
        self.assertEqual(self.hedge_qty(), [])
        self.assertEqual(len(self.oms.hedge_chains.get(self.plan.parent_id, {})), 0)
        self.assertEqual([e["residual"] for e in self.residual_events()], ["0.06"])

    def test_a_fill_already_on_the_lot_is_exactly_as_before(self):
        self.build(qty="1.0")
        self.maker_fill("0.30", 5 * S)
        self.assertEqual(self.hedge_qty(), [0.3])
        self.assertEqual(self.residual_events(), [])
        self.assertNotIn("hedge_lot_residual", self.oms.realism_counters)


class HedgeLotResidualLimits(_LotVenues, Scenario):
    """D1 (owner 11 Nov): a part-lot residual left by the lot rounding is real exposure. It counts in the plan, the residual snapshot and the venue positions; inside the approved bound the plan closes with
    it carried (no unwind: it is below every venue's minimum, nothing is sent, nothing alarms: the rule, as it stands, does not flatten it at the end of the day); a carried residual at the risk limit refuses
    the next package; above the OMS bound it is a limit breach that cannot be unwound (below the venue minimum), so the 5 s hold and the 30 s kill switch of the residual rule are what alarm."""

    def policy(self, cap, kill_s=30):
        from crypto_stat_arb.execution import ResidualPolicy
        return ResidualPolicy(max_residual_base=Decimal(cap), max_residual_age_ns=5 * S, hold_new_risk_on_breach=True, kill_after_ns=kill_s * S)

    def kinds(self):
        out = {}
        for e in self.ledger.events:
            out[e["event_type"]] = out.get(e["event_type"], 0) + 1
        return out

    def test_the_residual_counts_in_the_plan_the_snapshot_and_the_positions(self):
        self.build(qty="1.0", residual=self.policy("1.0"))
        self.maker_fill("0.25", 5 * S)
        self.assertEqual(self.hedge_qty(), [0.2])
        self.assertEqual(self.plan.residual_base, Decimal("0.05"))
        snap = self.oms.residual_risk_snapshot()
        self.assertEqual((snap["open_residual_plans"], snap["total_residual_base"]), (1, "0.05"))
        self.assertAlmostEqual(self.position("BYBIT") + self.position("BINANCE"), 0.05)           # long 0.25 on the maker venue, short 0.2 on the hedge venue

    def test_inside_the_bound_the_plan_closes_with_the_residual_carried_and_nothing_alarms(self):
        self.build(qty="1.0", residual=self.policy("1.0"))
        self.maker_fill("0.25", 5 * S)
        self.oms.cancel_open_orders("end of the quote", 8 * S)
        self.assertEqual(self.plan.state.value, "CLOSED")
        self.assertEqual(self.oms.carried_residual_base(), Decimal("0.05"))
        self.oms.advance_time(120 * S)                                                              # a long idle time to the end of the day
        kinds = self.kinds()
        self.assertEqual(self.oms.carried_residual_base(), Decimal("0.05"))
        self.assertEqual(self.oms.residual_risk_snapshot()["carried_residual_base"], "0.05")
        self.assertEqual((kinds.get("RESIDUAL_WITHIN_APPROVED_BOUND"), kinds.get("UNWIND_VENUE_SKIPPED"), kinds.get("RESIDUAL_LIMIT_BREACH")), (1, None, None))
        self.assertFalse(self.oms.risk.kill_switch)
        self.assertEqual(len(self.binance.submits), 1)                                              # only the one 0.2 hedge: no unwind, no sub-lot order

    def test_a_carried_residual_at_the_risk_limit_refuses_the_next_package(self):
        self.build(qty="1.0", residual=self.policy("1.0"))                                          # risk() limit max_residual_base = 0.002
        self.maker_fill("0.25", 5 * S)
        self.oms.cancel_open_orders("end of the quote", 8 * S)
        opp = replace(opportunity("1.0"), opportunity_id="op-2", buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        plan2 = self.oms.execute(opp, self.books, maker_venue="BYBIT")
        self.assertEqual(plan2.terminal_outcome, "REJECTED")
        self.assertTrue(any(e["event_type"] == "PACKAGE_RISK_REJECTED" and e.get("reason") == "carried residual at limit" for e in self.ledger.events))

    def test_above_the_bound_it_cannot_be_unwound_so_the_hold_and_the_kill_switch_alarm(self):
        self.build(qty="1.0", residual=self.policy("0.04"))
        self.maker_fill("0.25", 5 * S)
        self.oms.cancel_open_orders("end of the quote", 8 * S)
        kinds = self.kinds()
        self.assertEqual(self.plan.state.value, "HEDGE_UNWIND")
        self.assertGreaterEqual(kinds.get("RESIDUAL_LIMIT_BREACH", 0), 1)
        skipped = {e["reason"] for e in self.ledger.events if e["event_type"] == "UNWIND_VENUE_SKIPPED"}
        self.assertEqual(skipped, {"residual_below_venue_minimum"})                                 # nothing is sent: it is below the venue minimum on both venues
        self.assertEqual(len(self.binance.submits), 1)
        self.oms.advance_time(20 * S)
        self.assertFalse(self.oms.risk.kill_switch)                                                 # the second stage waits for 30 s
        self.oms.advance_time(45 * S)
        self.assertTrue(self.oms.risk.kill_switch)
        self.assertEqual(self.oms.realism_counters["residual_breach_kill_escalations"], 1)


class BreakerFlattenAndOpenChains(Scenario):
    """Owner 13 Nov (the 2c rehearsal defect): a breaker trip with a hedge chain still retrying exited the same 1.0 SOL twice (the flatten sold it, then the chain's own unwind sold it again). Now a chain with no order in
    flight is escalated on the trip and unwinds ONCE through its own path; the exposure open plans manage is excluded from what the breaker flattens; and a breaker flatten plan counts only its own fills in the
    residual totals, so carried + open residual equals the ledger net (the 0.0076 read as 0.0152)."""

    def test_a_retrying_chain_is_escalated_by_the_trip_and_unwinds_once_and_the_retry_never_fires(self):
        self.build(hedge=[("reject", "-1003")] * 4, policy=HedgePolicy(retry_limit=3, retry_backoff_ns=5 * S))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual(self.chain.state, H.RETRYING)                                                  # the first hedge was rejected; a retry is waiting out its 5 s backoff
        self.assertEqual(self.oms.open_plan_position_by_venue(), {"BYBIT": Decimal("2.0")})              # the open plan manages the +2.0 (the maker fill)
        moved = self.oms.escalate_open_chains(int(5.5 * S), "breaker trip")
        self.assertEqual(moved, [self.chain.chain_id])
        self.assertIn(self.chain.state, (H.UNWINDING, H.RECONCILED))
        self.assertEqual([(o.venue, o.side.value, float(o.quantity)) for o in self.unwinds()], [("BYBIT", "SELL", 2.0)])      # ONE unwind, for the whole exposure
        sends = len(self.binance.submits)
        self.oms.advance_time(20 * S)                                                                  # the retry timer would have fired at 10 s
        self.assertEqual(len(self.binance.submits), sends)                                              # it never did: no second hedge on top of the unwind
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))                # flat, nothing exited twice
        self.assertEqual(len(self.unwinds()), 1)

    def test_a_chain_with_an_order_in_flight_is_left_alone(self):
        self.build(hedge=["silent"], policy=HedgePolicy(retry_limit=3), query=lambda oid: VenueOrderStatus(
            order_id=oid, venue="BINANCE", instrument_id=INSTR, state=None, reason="not found"))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertIn(self.chain.state, (H.SUBMITTED, H.UNKNOWN))
        self.assertEqual(self.oms.escalate_open_chains(6 * S, "breaker trip"), [])                      # the order may still fill: not escalated, not unwound

    def test_a_breaker_flatten_plan_counts_only_its_own_fills_so_the_totals_equal_the_ledger_net(self):
        """The invariant: carried + open residual == the ledger's net. A breaker flatten plan inherits an exposure other plans (or the ledger, as dust) already carry, so its inherited base is not counted again;
        a liquidation flatten inherits exposure no plan holds and still counts in full. Here the 0.0076 sub-lot remainder is carried by a closed plan, and the flatten cannot send it (below the minimum)."""
        self.build(hedge=[("fill", None)], qty="1.0")
        self.maker_fill("1.0", 5 * S, ExecutionEventType.FILLED)                                        # hedged: flat
        carried_before = self.oms.carried_residual_base()
        self.plan.residual_base = Decimal("0.0076")                                                     # a closed plan that left a 0.0076 remainder (as the failed-hedge rule does below one lot)
        self.assertEqual(self.plan.state.value, "CLOSED")
        carried = self.oms.carried_residual_base()
        self.assertEqual(carried - carried_before, Decimal("0.0076"))
        flat = self.oms.open_flatten_plan("BINANCE", INSTR, Decimal("0.0076"), 8 * S, "circuit breaker trip", shadow=True)
        self.assertIn(flat.parent_id, self.oms._flatten_shadow)
        snap = self.oms.residual_risk_snapshot()
        self.assertEqual(Decimal(snap["total_residual_base"]), carried)                                  # unchanged by the shadow flatten: 0.0076, not 0.0152
        self.assertEqual(Decimal(snap["open_residual_base"]), Decimal("0"))
        other = self.oms.open_flatten_plan("BYBIT", INSTR, Decimal("0.0076"), 9 * S, "after a liquidation", shadow=False)
        self.assertNotIn(other.parent_id, self.oms._flatten_shadow)
        self.assertEqual(Decimal(self.oms.residual_risk_snapshot()["total_residual_base"]), carried + Decimal("0.0076"))      # a liquidation flatten's inherited exposure counts in full


class _QuietBybit(Venue):
    """Bybit that does not answer the submit; a CANCEL is answered CANCELLED only when `cancel_answers`, else it stays in flight (the venue answers later, scripted by the test)."""
    cancel_answers = False

    def handle(self, req, book):
        from crypto_stat_arb.execution import OrderAction
        if req.action == OrderAction.CANCEL:
            self.cancels += 1
            return (cb(req, ExecutionEventType.CANCELLED),) if self.cancel_answers else ()
        self.submits.append(req)
        return ()


class CancelWhileSubmitted(Scenario):
    """D2 (owner 11 Nov, rule R5): a cancel that leaves while the order is SUBMITTED (SENT, no venue answer yet). The four outcomes are the venue's: the cancel wins (CANCELLED); the submit is refused (REJECTED, no
    longer an unexpected transition); a fill raced the cancel (booked once, the order ends FILLED and the hedge is sent once); a partial fill then the cancel (CANCELLED with the partial booked). Every cancel
    sent in SENT is counted (`cancel_while_submitted`) and logged (CANCEL_WHILE_SUBMITTED)."""

    def go(self, cancel_answers):
        self.ledger = Ledger()
        self.bybit = _QuietBybit("BYBIT", [], price="99.0")
        self.bybit.cancel_answers = cancel_answers
        self.binance = Venue("BINANCE", [("fill", None)], price="99.0")
        self.books = scenario_books()
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        opp = replace(opportunity("1.0"), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        self.plan = self.oms.execute(opp, self.books, maker_venue="BYBIT")
        self.maker = self.plan.children[0]
        self.n = 0
        self.assertEqual(self.maker.state, OrderState.SENT)

    def events(self, name):
        return [e for e in self.ledger.events if e["event_type"] == name]

    def update(self, state, cum, ts, n=None):
        self.n = n or self.n + 1
        self.oms.ingest_order_update(replace(maker_update(self.plan, self.maker, self.n, state, cum, ts), average_price=Decimal("100.0")))

    def test_the_cancel_wins(self):
        self.go(True)
        self.oms.cancel_open_orders("stale venue", 2 * S)
        self.assertEqual(self.maker.state, OrderState.CANCELLED)
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assertEqual(len(self.binance.submits), 0)
        self.assertEqual(self.oms.realism_counters["cancel_while_submitted"], 1)
        (ev,) = self.events("CANCEL_WHILE_SUBMITTED")
        self.assertEqual((ev["venue"], ev["order_id"]), ("BYBIT", self.maker.order_id))

    def test_the_submit_is_refused_after_the_cancel_left(self):
        self.go(False)
        self.oms.cancel_open_orders("stale venue", 2 * S)
        self.assertEqual(self.maker.state, OrderState.CANCEL_PENDING)
        self.update(ExecutionEventType.REJECTED, "0", 3 * S)
        self.assertEqual(self.maker.state, OrderState.REJECTED)
        self.assertEqual(self.events("ORDER_TRANSITION_UNEXPECTED"), [])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assertEqual(self.oms.realism_counters["cancel_while_submitted"], 1)

    def test_a_fill_that_raced_the_cancel_is_booked_once_and_hedged_once(self):
        self.go(False)
        self.oms.cancel_open_orders("stale venue", 2 * S)
        self.update(ExecutionEventType.FILLED, "1.0", 3 * S, n=1)
        self.update(ExecutionEventType.FILLED, "1.0", 3 * S, n=1)                                   # the same report again: suppressed
        self.assertEqual(self.maker.state, OrderState.FILLED)
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (1.0, -1.0))
        self.assertEqual(len([e for e in self.ledger.events if e["event_type"] == "FILL" and e["venue"] == "BYBIT"]), 1)
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(len(self.events("ORDER_UPDATE_DUPLICATE_SUPPRESSED")), 1)
        self.assertEqual(self.events("ORDER_TRANSITION_UNEXPECTED"), [])
        with self.assertRaisesRegex(ValueError, "immutable"):                                       # a late report after the plan closed is recorded and refused, never applied
            self.update(ExecutionEventType.CANCELLED, "1.0", 4 * S)
        self.assertEqual(len(self.events("CLOSED_PLAN_UPDATE_REJECTED")), 1)
        self.assertEqual(self.maker.state, OrderState.FILLED)

    def test_a_partial_fill_then_the_cancel_ends_cancelled_with_the_partial_booked(self):
        self.go(False)
        self.update(ExecutionEventType.PARTIAL, "0.25", 2 * S)
        self.oms.cancel_open_orders("stale venue", 3 * S)
        self.update(ExecutionEventType.CANCELLED, "0.25", 4 * S)
        self.assertEqual(self.maker.state, OrderState.CANCELLED)
        self.assertEqual(self.maker.filled_quantity, Decimal("0.25"))
        self.assertEqual(self.position("BYBIT"), 0.25)
        self.assertEqual(len(self.binance.submits), 1)                                              # the partial was hedged once
        self.assertEqual(self.oms.realism_counters.get("cancel_while_submitted", 0), 0)             # the order was PARTIAL, not SUBMITTED, when the cancel left


class HedgeTouchPastPlannedLimit(Scenario):
    """Track A (owner 11 Nov): the old HEDGE_CAP_BREACH_AT_DISPATCH is HEDGE_TOUCH_PAST_PLANNED_LIMIT. It says the market had moved past the hedge price the opportunity planned by the time the hedge was dispatched; it does
    NOT say the child broke its cap (the child's cap is taken from the current touch). The hedge is still sent."""

    def test_the_touch_past_the_planned_limit_is_recorded_with_both_prices_and_the_hedge_is_still_sent(self):
        self.build(hedge=[("fill", None)], policy=HedgePolicy(touch_slack_bps=5.0))
        self.oms._books[("BINANCE", INSTR)] = make_book("BINANCE", "90.0", "91.0", "5")                 # the hedge venue's bid fell well below the planned sell limit before the maker filled
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        (ev,) = [e for e in self.ledger.events if e["event_type"] == "HEDGE_TOUCH_PAST_PLANNED_LIMIT"]
        self.assertEqual(ev["touch"], "90.0")
        self.assertEqual(ev["reason"], "touch_past_planned_limit")
        self.assertGreater(Decimal(ev["planned_limit"]), Decimal(ev["touch"]))                         # the planned sell limit is above the new bid
        self.assertLessEqual(Decimal(ev["child_cap"]), Decimal(ev["touch"]))                           # the child that is sent is capped from the CURRENT touch: it is not in breach
        self.assertEqual(len(self.binance.submits), 1)                                                 # still sent
        self.assertEqual(self.oms.realism_counters["hedge_touch_past_planned_limit"], 1)
        self.assertNotIn("hedge_cap_breach_at_dispatch", self.oms.realism_counters)
        self.assertEqual([e for e in self.ledger.events if e["event_type"] == "HEDGE_CAP_BREACH_AT_DISPATCH"], [])

    def test_a_touch_inside_the_planned_limit_records_nothing(self):
        self.build(hedge=[("fill", None)], policy=HedgePolicy(touch_slack_bps=5.0))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual([e for e in self.ledger.events if e["event_type"] == "HEDGE_TOUCH_PAST_PLANNED_LIMIT"], [])


class MakerLifetimeSilentFeed(unittest.TestCase):
    """E1 (owner 10/11 Nov): the maker lifetime is a timer, not a check on market events. With NO market event after the venue accepted the order, advancing time to the
    deadline (what `TradingSession.tick` does in a live idle period) cancels it, at the deadline, from the venue's acceptance time."""

    def _build(self, lifetime_s):
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", ["ack"], price="99.0")
        self.binance = Venue("BINANCE", [], price="99.0")
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        self.oms.order_lifetime_ns = int(lifetime_s * S)
        opp = replace(opportunity("2.0"), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        self.plan = self.oms.execute(opp, scenario_books(), maker_venue="BYBIT")
        self.maker = self.plan.children[0]
        return next(e["update"]["event_ts_ns"] for e in self.ledger.events if e["event_type"] == "ORDER_STATE_UPDATE_APPLIED" and e["order_id"] == self.maker.order_id
                    and e["update"]["state"] == "ACKNOWLEDGED")

    def expired(self):
        return [e for e in self.ledger.events if e["event_type"] == "ORDER_LIFETIME_EXPIRED"]

    def test_no_market_event_the_timer_alone_cancels_at_the_deadline(self):
        ack = self._build(15.0)
        self.assertEqual(self.oms.next_timer_ts(), ack + 15 * S)                       # the deadline is a timer the session can sleep until
        self.oms.advance_time(ack + 14 * S)
        self.assertEqual((self.expired(), self.bybit.cancels), ([], 0))                  # not before
        self.oms.advance_time(ack + 20 * S)                                              # one jump, no events in between
        (ev,) = self.expired()
        self.assertEqual((ev["ts_ns"], self.bybit.cancels), (ack + 15 * S, 1))           # stamped at its own deadline, not at the time of the jump
        self.assertEqual(self.maker.state, OrderState.CANCELLED)

    def test_a_parent_child_takes_the_parent_lifetime_not_the_maker_lifetime(self):
        """Owner 6 Dec (SOR open items, Ariel 7.1): a child of a parent's plan (OMS.parent_of_plan) rests for the parent's child lifetime (one slice interval) instead of arb.maker_max_age_s.
        Unset (None): the maker lifetime, as before."""
        class _AllParents(dict):
            def __contains__(self, key):
                return True
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", ["ack"], price="99.0")
        self.binance = Venue("BINANCE", [], price="99.0")
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED)
        self.oms.order_lifetime_ns, self.oms.parent_child_lifetime_ns, self.oms.parent_of_plan = int(15 * S), int(300 * S), _AllParents()
        opp = replace(opportunity("2.0"), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        self.plan = self.oms.execute(opp, scenario_books(), maker_venue="BYBIT")
        ack = next(e["update"]["event_ts_ns"] for e in self.ledger.events if e["event_type"] == "ORDER_STATE_UPDATE_APPLIED" and e["update"]["state"] == "ACKNOWLEDGED")
        self.assertEqual(self.oms.next_timer_ts(), ack + 300 * S)
        self.oms.advance_time(ack + 20 * S)
        self.assertEqual((self.expired(), self.bybit.cancels), ([], 0))                  # past the 15 s maker lifetime: still resting
        self.oms.advance_time(ack + 301 * S)
        (ev,) = self.expired()
        self.assertEqual((ev["ts_ns"], ev["lifetime_ns"], self.bybit.cancels), (ack + 300 * S, int(300 * S), 1))

    def test_off_when_the_lifetime_is_unset_and_not_after_a_fill(self):
        self.ledger = Ledger()
        ack = self._build(15.0)
        u = maker_update(self.plan, self.maker, 1, ExecutionEventType.FILLED, "2.0", ack + 5 * S)
        self.oms.ingest_order_update(replace(u, average_price=Decimal("100.0")))
        self.oms.advance_time(ack + 30 * S)
        self.assertEqual((self.expired(), self.bybit.cancels), ([], 0))                  # a filled order is not cancelled


class Step1cAPurposeOnEveryOrder(Scenario):
    """Build instructions of 7 Dec, Step 1c. With oms.order_purpose every order the OMS sends carries a purpose from its kind: entry (opening maker or first leg), exit (closing maker),
    hedge, residual (the unwind of a residual), emergency (a flatten plan's order). The purpose never moves the rate tier: the tier of every request equals the tier its flags give
    without the switch (reduce-only or risk-reducing at routing = RISK_REDUCING, else NEW_RISK); where kind and flags disagree the label follows the flags."""

    def _run(self, on):
        from crypto_stat_arb.execution import ResidualPolicy
        self.build(hedge=[("reject", "-2019")], residual=ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, hedge_venue_priority=("BYBIT", "BINANCE"), order_purpose=on))
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)                      # maker BUY 2.0 fills; the hedge on BINANCE is rejected; the unwind sells on BYBIT
        for k in range(1, 8):
            self.oms.advance_time(int((5 + 0.2 * k) * S))
        self.oms.open_flatten_plan("BYBIT", INSTR, Decimal("0.5"), 9 * S, "after a liquidation")      # a flatten plan: its order sells 0.5 on BYBIT
        return [(r.venue, r.side.value, str(r.quantity), r.purpose) for r in self.bybit.submits + self.binance.submits]

    def _old_tier(self, r):
        return "RISK_REDUCING" if (r.reduce_only or r.request_id in self.oms.router._risk_reducing_requests) else "NEW_RISK"

    def test_on_every_order_carries_the_purpose_of_its_kind_and_no_tier_moves(self):
        rows = self._run(True)
        self.assertEqual(rows, [("BYBIT", "BUY", "2.0", "entry"), ("BYBIT", "SELL", "2.0", "residual"), ("BYBIT", "SELL", "0.5", "emergency"), ("BINANCE", "SELL", "2.0", "hedge")])
        reqs = self.bybit.submits + self.binance.submits
        self.assertEqual([self.oms.router._request_tier(r) for r in reqs], [self._old_tier(r) for r in reqs])
        self.assertEqual([self._old_tier(r) for r in reqs], ["NEW_RISK", "RISK_REDUCING", "RISK_REDUCING", "RISK_REDUCING"])
        recorded = [e["request"].get("purpose") for e in self.oms.router.trace if e.get("record_type") == "ORDER_REQUEST" and e["request"]["action"] == "SUBMIT"]
        self.assertEqual(sorted(recorded), ["emergency", "entry", "hedge", "residual"])               # the request record of the order trace carries it

    def test_off_no_order_carries_a_purpose_as_before(self):
        self.assertEqual([r[3] for r in self._run(False)], ["", "", "", ""])
        requests = [e for e in self.oms.router.trace if e.get("record_type") == "ORDER_REQUEST"]
        self.assertEqual((len(requests) >= 4, [e for e in requests if "purpose" in e["request"]]), (True, []))      # the record as before: no purpose key

    def test_where_kind_and_flags_disagree_the_label_follows_the_flags(self):
        """Both legs sent at once (DETERMINISTIC_SEQUENTIAL): the second leg has the HEDGE role but reduces no residual when it is sent, so its flags say NEW_RISK today.
        Labelled `hedge` it would move to RISK_REDUCING; it is labelled `entry` and stays NEW_RISK."""
        from crypto_stat_arb.execution import ResidualPolicy
        self.ledger = Ledger()
        self.bybit, self.binance = Venue("BYBIT", ["ack"], price="100.0"), Venue("BINANCE", ["ack"], price="99.0")
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.DETERMINISTIC_SEQUENTIAL, residual_policy=ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, order_purpose=True))
        opp = replace(opportunity("2.0"), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        plan = self.oms.execute(opp, scenario_books())
        reqs = self.bybit.submits + self.binance.submits
        self.assertEqual(len(reqs), 2)
        roles = {o.order_id: o.order_role for o in plan.children}
        for r in reqs:
            self.assertEqual(self.oms.router._request_tier(r), self._old_tier(r), roles[r.order_id])
            self.assertEqual(r.purpose, "entry" if self._old_tier(r) == "NEW_RISK" else {"HEDGE": "hedge"}.get(roles[r.order_id], "residual"), roles[r.order_id])
        self.assertIn("entry", [r.purpose for r in reqs])

    def test_emergency_is_a_purpose_that_reduces_risk_and_is_never_a_parent_order(self):
        from crypto_stat_arb.ems.intent import ExecutionIntent, IntentError, PURPOSES, PURPOSE_REDUCES_RISK, Role
        from crypto_stat_arb.rate_limits import PURPOSE_TIER
        self.assertIn("emergency", PURPOSES)
        self.assertIs(PURPOSE_REDUCES_RISK["emergency"], True)
        self.assertEqual(PURPOSE_TIER["emergency"], "RISK_REDUCING")
        kw = dict(intent_id="p-1", role=Role.PRIMARY, instrument=INSTR, side="buy", qty=1.0, venues=("BYBIT",), worst_price=100.0, urgency="normal", deadline_ts=10.0, tactic_hint="", reason="t", created_ts=0.0)
        with self.assertRaisesRegex(IntentError, "emergency"):
            ExecutionIntent(**kw, is_parent=True, purpose="emergency")

    def test_the_switch_reaches_the_policy_and_is_off_in_every_profile(self):
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            self.assertNotIn("order_purpose", raw["oms"]["residual"], name)
            self.assertFalse(config_from_raw(raw)[0].residual_policy.order_purpose)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        raw, _ = raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), "order_purpose": True}), **kw)
        self.assertIs(raw["oms"]["residual"]["order_purpose"], True)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.order_purpose)



class GapRow3OrderIdentityAndSelfCross(Scenario):
    """Implementation plan gap row 3 (owner 10 Dec, "Yes, build them"; switch oms.order_identity, OFF): every order carries its strategy id and risk class, and a taker order that would reach our
    own resting order of ANOTHER plan is handled by its class. Plan A: the maker BUY 2.0 @100.0 rests on BYBIT (acknowledged, unfilled).
    - risk increasing: plan B's primary is a taker IOC SELL on BYBIT capped at 99.0 (D4 behind-schedule slice); 99.0 <= 100.0 reaches our bid -> not sent (SELF_CROSS_REFUSED), plan A untouched.
    - emergency: a flatten plan sells 0.5 on BYBIT (an unwind at the bid 99.0, reaches 100.0) -> plan A's bid is cancelled first, then the sell goes (SELF_CROSS_CANCELLED_RESTING)."""

    def _build(self, on):
        from crypto_stat_arb.execution import ResidualPolicy
        self.build(residual=ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, hedge_venue_priority=("BYBIT", "BINANCE"), order_identity=on))
        self.oms.ingest_order_update(maker_update(self.plan, self.maker, 1, ExecutionEventType.ACKNOWLEDGED, "0", 1 * S))

    def _taker_sell(self):
        opp = replace(opportunity("1.0"), opportunity_id="opp-b", buy_venue="BINANCE", sell_venue="BYBIT", buy_price=Decimal("99.0"), sell_price=Decimal("100.0"))
        return self.oms.execute(opp, self.books, dispatch_ts_ns=2 * S, maker_venue="BYBIT", primary_ioc_cap=Decimal("99.0"))

    def test_on_risk_increasing_taker_reaching_our_bid_is_not_sent(self):
        self._build(True)
        n = len(self.bybit.submits)
        plan_b = self._taker_sell()
        self.assertEqual(len(self.bybit.submits), n)                                      # nothing new reached BYBIT
        (row,) = [e for e in self.ledger.events if e["event_type"] == "SELF_CROSS_REFUSED"]
        self.assertEqual((row["risk_class"], row["side"], row["resting_orders"], row["price"]), ("increasing", "SELL", [self.maker.order_id], "99.0"))
        self.assertEqual(plan_b.children[0].state, OrderState.REJECTED)
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)                        # our resting bid untouched
        self.assertEqual(self.oms.realism_counters.get("self_cross_refused"), 1)

    def test_on_emergency_cancels_our_resting_bid_first_then_sends(self):
        self._build(True)
        self.oms.open_flatten_plan("BYBIT", INSTR, Decimal("0.5"), 3 * S, "after a liquidation")
        self.assertEqual(self.bybit.cancels, 1)                                            # plan A's bid: one cancel
        sell = [r for r in self.bybit.submits if r.side.value == "SELL"]
        self.assertEqual(len(sell), 1)
        self.assertEqual((sell[0].risk_class, sell[0].strategy_id, sell[0].to_dict()["risk_class"]), ("emergency", self.oms.FLATTEN_STRATEGY_ID, "emergency"))
        self.assertEqual(self.oms.realism_counters.get("self_cross_cancelled_resting"), 1)
        maker_req = self.bybit.submits[0]
        self.assertEqual((maker_req.risk_class, maker_req.strategy_id), ("increasing", self.plan.opportunity.strategy_id))      # every order labelled, the maker too

    def test_off_no_label_no_check_as_before(self):
        self._build(False)
        plan_b = self._taker_sell()
        self.oms.open_flatten_plan("BYBIT", INSTR, Decimal("0.5"), 3 * S, "after a liquidation")
        self.assertEqual(self.bybit.cancels, 0)
        reqs = self.bybit.submits + self.binance.submits
        self.assertEqual({(r.strategy_id, r.risk_class) for r in reqs}, {("", "")})
        self.assertFalse(any("risk_class" in r.to_dict() or "strategy_id" in r.to_dict() for r in reqs))
        self.assertEqual(len([r for r in self.bybit.submits if r.side.value == "SELL"]), 2)   # the taker and the flatten sell both sent

    def test_the_switch_reaches_the_policy_and_is_off_in_every_profile(self):
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            on = name != "perp_perp_maker_taker_v1_18"                                            # owner 10 Dec ("Everything built"): on in v1_20, v1_21 and v1_22
            self.assertEqual("order_identity" in raw["oms"]["residual"], on, name)
            self.assertIs(config_from_raw(raw)[0].residual_policy.order_identity, on)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        raw, _ = raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), "order_identity": True}), **kw)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.order_identity)


if __name__ == "__main__":
    unittest.main()



class KillSwitchKeepsHedgesInFlight(Scenario):
    """Owner 16 Nov (limits A2 and A5): the loss stop and the missing-marks kill 'cancel quotes, no new risk, hedges in flight finish'. `activate_kill_switch(keep_risk_reducing=True)` cancels the quote's resting
    remainder and leaves a hedge already sent alone; the default (every earlier caller) cancels everything live, hedges included."""

    def test_the_hedge_in_flight_is_left_alone_and_the_quote_is_cancelled(self):
        self.build(hedge=["ack"])
        self.maker_fill("1.2", 5 * S)
        (hedge,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertEqual(hedge.state, OrderState.ACKNOWLEDGED)                      # sent and acknowledged, not filled
        snap = self.oms.activate_kill_switch(reason="daily loss stop", now_ns=6 * S, operator_id="session-limits", source="LIMIT_DAILY_LOSS_STOP", keep_risk_reducing=True)
        self.assertTrue(snap["active"] if "active" in snap else self.oms.risk.kill_switch)
        self.assertEqual(self.binance.cancels, 0)                                   # the hedge was not cancelled
        self.assertEqual(self.bybit.cancels, 1)                                     # the quote's resting remainder was
        self.assertEqual(hedge.state, OrderState.ACKNOWLEDGED)
        self.assertNotEqual(self.plan.state.value, "CLOSED")                         # the plan is not finalised under the hedge
        done = [e for e in self.ledger.events if e["event_type"] == "KILL_SWITCH_CANCEL_ALL_COMPLETE"]
        self.assertTrue(done and done[-1]["risk_reducing_orders_kept"])

    def test_the_default_still_cancels_every_live_order_including_the_hedge(self):
        self.build(hedge=["ack"])
        self.maker_fill("1.2", 5 * S)
        self.oms.activate_kill_switch(reason="manual", now_ns=6 * S, operator_id="op")
        self.assertEqual(self.binance.cancels, 1)


class ClosePair(Scenario):
    """Owner 16 Nov (Order 3 B, arb.close_pairs = reduce_only_quote): a CLOSING quote. Seeded short on the maker venue (BYBIT -2.0): the closing quote is a BUY on BYBIT for the open size, its hedge a SELL on BINANCE.
    The quote and the hedge are reduce-only; the hedge is sent for the fill only; a fill may never increase |position| or take it through flat (an alarm is on record if it does); dust and lineage rules are the ordinary ones."""

    def build(self, hedge=(), *, policy=None, timeout=None, qty="2.0", query=None, residual=None, close=True, position="-2.0"):
        self.ledger = Ledger()
        if position is not None:
            self.ledger.positions[("BYBIT", INSTR)] = Decimal(position)
        self.bybit = Venue("BYBIT", ["ack"], price="99.0")
        self.binance = Venue("BINANCE", hedge, price="99.0", query=query)
        self.books = scenario_books()
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy, order_timeout_policy=timeout, residual_policy=residual)
        opp = replace(opportunity(qty), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        self.plan = self.oms.execute(opp, self.books, maker_venue="BYBIT", **({"close_pair": True} if close else {}))
        self.maker = self.plan.children[0]
        self.n = 0
        return self

    def events_of(self, *names):
        return [e for e in self.ledger.events if e["event_type"] in names]

    def test_the_closing_quote_and_its_hedge_are_reduce_only_and_hedged_equals_filled(self):
        self.build(hedge=[("fill", None)])
        self.assertTrue(self.maker.reduce_only)
        self.assertTrue(self.maker.post_only)
        (ev,) = self.events_of("CLOSE_PAIR_QUOTE")
        self.assertEqual((ev["side"], ev["quantity"], ev["position_before"]), ("BUY", "2.0", "-2.0"))
        self.assertTrue(self.oms._hedge_specs[self.plan.parent_id]["close_pair"])
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        (hedge,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertTrue(hedge.reduce_only)                                           # the hedge closes the Binance leg and may not open one
        self.assertEqual((hedge.side.value, hedge.filled_quantity), ("SELL", Decimal("2.0")))
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("0.0"))     # the maker leg closed the seeded short to flat, not beyond
        self.assertEqual(self.events_of("CLOSE_PAIR_BEYOND_FLAT"), [])
        self.assertEqual(self.oms.realism_counters.get("close_pair_quotes"), 1)

    def test_an_ordinary_package_is_unchanged_nothing_reduce_only_and_no_close_events(self):
        self.build(hedge=[("fill", None)], close=False, position=None)
        self.assertFalse(self.maker.reduce_only)
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        (hedge,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertFalse(hedge.reduce_only)
        self.assertEqual(self.events_of("CLOSE_PAIR_QUOTE", "CLOSE_PAIR_BEYOND_FLAT"), [])
        self.assertNotIn("close_pair", self.oms._hedge_specs[self.plan.parent_id])
        self.assertEqual(self.oms._close_pair_plans, set())

    def test_a_fill_that_takes_the_position_through_flat_is_a_persistent_alarm_once(self):
        self.build(hedge=[("fill", None)], position="-0.5")                          # only 0.5 is open but the quote is 2.0: the position moved under it
        self.maker_fill("1.0", 5 * S)
        self.maker_fill("2.0", 6 * S, ExecutionEventType.FILLED)
        (alarm,) = self.events_of("CLOSE_PAIR_BEYOND_FLAT")                          # recorded once per plan, not per update
        self.assertTrue(alarm["alarm"] and alarm["persistent"])
        self.assertEqual((alarm["position_before"], alarm["position_after"]), ("-0.5", "0.5"))            # at the first fill that crossed flat (1.0 of the 2.0)
        self.assertEqual(self.oms.realism_counters["close_pair_beyond_flat"], 1)

    def test_a_closing_fill_below_the_hedge_minimum_goes_through_the_dust_path_unchanged(self):
        self.build(qty="1.0", position="-1.0", policy=HedgePolicy(dust_carry="next_hedge"))
        self.maker_fill("0.04", 5 * S)                                               # 0.04 x 99 = 3.96 USDT: below the 5 USDT minimum
        self.assertEqual(self.binance.submits, [])                                    # not sent, not refused
        (carried,) = self.events_of("HEDGE_DUST_CARRIED")
        self.assertEqual(carried["signed_exposure"], "0.04")
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0.04"))
        self.assertEqual(self.plan.residual_base, Decimal("0"))

    def test_a_partial_fill_hedges_only_what_filled_with_a_reduce_only_hedge(self):
        self.build(hedge=[("fill", None)])
        self.maker_fill("0.8", 5 * S)
        (hedge,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertEqual((hedge.quantity, hedge.reduce_only), (Decimal("0.800"), True))
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("-1.2"))    # still short 1.2: the rest of the quote rests, never beyond the open size
        self.assertEqual(self.events_of("CLOSE_PAIR_BEYOND_FLAT"), [])


class PerPairCloseReservation(unittest.TestCase):
    """F05 (owner 20 Nov; arb.close_reservation, OFF by default). Pair A = entry maker BUY 2.0 on BYBIT at 100, hedged SELL 2.0 on BINANCE at 99 (legs BYBIT +2, BINANCE -2). A closing plan is a maker SELL on
    BYBIT (reduce the long) hedged by a BUY on BINANCE. Every case ends with both venues reconciled (the pairs' legs sum to the ledger position on each venue, nothing reserved) and asserts the reduce-only flag
    of every child: reduce-only only where the child really reduces the venue position."""

    def setUp(self, residual=None):
        self.ledger = Ledger()
        self.bybit = Venue("BYBIT", [], price="99.0")
        self.binance = Venue("BINANCE", [], price="99.0")
        self.books = scenario_books()
        inst = scenario_instruments()
        self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                       residual_policy=residual)
        self.oms.close_reservation = True
        self.n = 0

    def entry(self, op, qty, ts, *, fill=True, maker_sell=False):
        self.bybit.script.append("ack")
        if fill:
            self.binance.script.append(("fill", None))
        opp = replace(opportunity(qty), opportunity_id=op, observed_ts_ns=ts, buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        if maker_sell:
            opp = replace(opp, buy_venue="BINANCE", sell_venue="BYBIT", buy_price=Decimal("99.0"), sell_price=Decimal("100.0"))
        plan = self.oms.execute(opp, self.books, maker_venue="BYBIT")
        if fill:
            self.fill(plan, qty, ts + 1 * MS, ExecutionEventType.FILLED)
        return plan

    def close(self, op, qty, ts, hedge=(("fill", None),)):
        self.bybit.script.append("ack")
        self.binance.script.extend(hedge)
        opp = replace(opportunity(qty), opportunity_id=op, observed_ts_ns=ts, buy_venue="BINANCE", sell_venue="BYBIT", buy_price=Decimal("99.0"), sell_price=Decimal("100.0"))
        return self.oms.execute(opp, self.books, maker_venue="BYBIT", close_pair=True)

    def fill(self, plan, cum, ts, state=ExecutionEventType.PARTIAL, maker=None):
        self.n += 1
        maker = maker or plan.children[0]
        self.oms.ingest_order_update(replace(maker_update(plan, maker, self.n, state, cum, ts, f"u-{self.n}"), average_price=Decimal(str(maker.limit_price))))

    def cancel_rest(self, plan, ts):
        maker = plan.children[0]
        if plan.state.value != "CLOSED" and maker.state.value not in ("CANCELLED", "FILLED"):     # the unwind path may already have cancelled the remainder
            self.fill(plan, str(maker.filled_quantity), ts, ExecutionEventType.CANCELLED)

    def events_of(self, *names):
        return [e for e in self.ledger.events if e["event_type"] in names]

    def assert_reconciled(self):
        legs = self.oms.pair_positions(INSTR)
        for venue in ("BYBIT", "BINANCE"):
            self.assertEqual(sum((row.get(venue, Decimal("0")) for row in legs.values()), Decimal("0")), self.ledger.positions.get((venue, INSTR), Decimal("0")), venue)
        self.assertEqual({k: q for k, q in self.oms.close_outstanding().items() if q}, {})
        self.assertEqual(self.events_of("CLOSE_PAIR_BEYOND_FLAT"), [])

    def flags(self, plan):
        return [(o.order_role, o.venue, o.side.value, o.reduce_only) for o in plan.children]

    def test_off_by_default_nothing_is_reserved(self):
        self.oms.close_reservation = False
        self.entry("a", "2.0", 1 * MS)
        c = self.close("c", "2.0", 10 * MS)
        self.assertEqual((self.events_of("CLOSE_RESERVED"), self.oms._close_alloc), ([], {}))
        self.assertTrue(c.children[0].reduce_only)                                   # the Order 3 B rule: reduce-only by the flag

    def test_case1_partial_maker_close_then_partial_hedge_close_and_the_rest_is_completed_reduce_only_where_it_reduces(self):
        a = self.entry("a", "2.0", 1 * MS)
        c = self.close("c", "2.0", 10 * MS, hedge=[("ioc_partial", "0.6")])
        (res,) = self.events_of("CLOSE_RESERVED")
        self.assertEqual((res["reserved"], res["allocations"]), ("2.0", [[a.parent_id, "2.0"]]))
        self.fill(c, "1.0", 11 * S)                                                   # the closing maker sells 1.0; its hedge buys 0.6 of it and the 0.4 left is unwound (bought back on BYBIT)
        self.oms.advance_time(20 * S, self.books)
        self.cancel_rest(c, 21 * S)
        self.oms.advance_time(30 * S, self.books)
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("1.0"))
        self.assertEqual(self.ledger.positions[("BINANCE", INSTR)], Decimal("-1.0"))
        flags = self.flags(c)
        self.assertEqual(flags[0], ("PRIMARY", "BYBIT", "SELL", True))               # the closing quote reduces the BYBIT long
        self.assertIn(("HEDGE", "BINANCE", "BUY", True), flags)                      # the closing hedge reduces the BINANCE short
        self.assertIn(("UNWIND", "BINANCE", "BUY", True), flags)                     # the residual 0.4 is completed on BINANCE (the default unwind venue order): it reduces the short, so reduce-only
        (rel,) = self.events_of("CLOSE_RESERVATION_RELEASED")
        self.assertEqual(rel["pairs"][0]["closed"], {"BINANCE": "1.0", "BYBIT": "1.0"})
        self.assertEqual(rel["pairs"][0]["reserved"], "2.0")                          # 1.0 released unused
        self.assert_reconciled()

    def test_case2_partial_maker_close_then_failed_hedge_close_is_unwound_and_the_reservation_released(self):
        from crypto_stat_arb.execution import ResidualPolicy
        self.setUp(residual=ResidualPolicy(max_residual_base=risk().limits.max_residual_base, max_residual_age_ns=5 * S, hedge_venue_priority=("BYBIT",)))         # the failed close is unwound where the closing fill was: buying BYBIT back RE-OPENS the long
        self.entry("a", "2.0", 1 * MS)
        c = self.close("c", "2.0", 10 * MS, hedge=[("reject", "-2010")])
        self.fill(c, "1.0", 11 * S)
        self.oms.advance_time(20 * S, self.books)
        self.cancel_rest(c, 21 * S)
        self.oms.advance_time(30 * S, self.books)
        self.assertEqual((self.ledger.positions[("BYBIT", INSTR)], self.ledger.positions[("BINANCE", INSTR)]), (Decimal("2.0"), Decimal("-2.0")))   # back to the open pair
        unwinds = [f for f in self.flags(c) if f[0] == "UNWIND"]
        self.assertTrue(unwinds and all(f[1:] == ("BYBIT", "BUY", False) for f in unwinds))   # it re-opens: NOT reduce-only (a reduce-only flag here would be rejected by the venue and leave the residual open)
        self.assertEqual(c.state.value, "CLOSED")
        self.assertEqual(len(self.events_of("CLOSE_RESERVATION_RELEASED")), 1)
        _, qty = self.oms.closable_quantity("BYBIT", "BINANCE", INSTR)
        self.assertEqual(qty, Decimal("2.0"))                                          # all of it is closable again
        self.assert_reconciled()

    def maker_first(self, priority=()):
        from crypto_stat_arb.execution import ResidualPolicy
        self.setUp(residual=ResidualPolicy(max_residual_base=risk().limits.max_residual_base, max_residual_age_ns=5 * S, hedge_venue_priority=priority, unwind_maker_venue_first=True))

    def run_failed_close(self, hedge):
        self.entry("a", "2.0", 1 * MS)
        c = self.close("c", "2.0", 10 * MS, hedge=hedge)
        self.fill(c, "1.0", 11 * S)
        self.oms.advance_time(20 * S, self.books)
        self.cancel_rest(c, 21 * S)
        self.oms.advance_time(30 * S, self.books)
        return c

    def test_case2_with_unwind_maker_venue_first_on_the_reversal_still_passes(self):
        """REMAINING ORDER 4 Dec, Part 1.2: F05 (b) with residual_policy.unwind_maker_venue_first ON and the F05 (b) venue order ("BYBIT",): a closing plan keeps the configured order (owner 4 Dec 21:30),
        so the failed close is still reversed on BYBIT, NOT reduce-only (it re-opens the long), exactly as with the switch off."""
        self.maker_first(priority=("BYBIT",))
        c = self.run_failed_close([("reject", "-2010")])
        self.assertEqual((self.ledger.positions[("BYBIT", INSTR)], self.ledger.positions[("BINANCE", INSTR)]), (Decimal("2.0"), Decimal("-2.0")))
        unwinds = [f for f in self.flags(c) if f[0] == "UNWIND"]
        self.assertTrue(unwinds and all(f[1:] == ("BYBIT", "BUY", False) for f in unwinds))
        self.assertEqual(self.events_of("UNWIND_ON_FLAT_VENUE_ALARM"), [])
        self.assertEqual(c.state.value, "CLOSED")
        self.assert_reconciled()

    def test_a_closing_plan_keeps_the_configured_order_and_completes_the_close_reduce_only(self):
        """Owner 4 Dec 21:30 ("WHAT IS LEFT" item 1): with the switch ON a CLOSING plan keeps the configured venue order (here the default, BINANCE first): a failed closing hedge is completed
        reduce-only on BINANCE (it reduces the short), not reversed on the maker venue. Only entry plans take the maker venue first. No alarm (the configured order is not a fallback)."""
        self.maker_first()
        c = self.run_failed_close([("reject", "-2010")])
        self.assertEqual((self.ledger.positions[("BYBIT", INSTR)], self.ledger.positions[("BINANCE", INSTR)]), (Decimal("1.0"), Decimal("-1.0")))   # the pair closed by 1.0, as asked
        unwinds = [f for f in self.flags(c) if f[0] == "UNWIND"]
        self.assertTrue(unwinds and all(f[1:] == ("BINANCE", "BUY", True) for f in unwinds))
        self.assertEqual(self.events_of("UNWIND_ON_FLAT_VENUE_ALARM"), [])
        self.assertEqual(c.state.value, "CLOSED")
        self.assert_reconciled()

    def test_case1_with_unwind_maker_venue_first_on_a_partial_close_is_completed_on_the_hedge_venue(self):
        """Owner 4 Dec 21:30, the closing-plan case rerun: a closing plan whose hedge closed only 0.6 of 1.0. With the switch ON it is the same as OFF (case1 above): the 0.4 is completed reduce-only
        on BINANCE and the pair ends at 1.0 (the first build reversed it on BYBIT: 1.4)."""
        self.maker_first()
        c = self.run_failed_close([("ioc_partial", "0.6")])
        flags = self.flags(c)
        self.assertIn(("UNWIND", "BINANCE", "BUY", True), flags)
        self.assertNotIn("BYBIT", [f[1] for f in flags if f[0] == "UNWIND"])
        self.assertEqual((self.ledger.positions[("BYBIT", INSTR)], self.ledger.positions[("BINANCE", INSTR)]), (Decimal("1.0"), Decimal("-1.0")))
        self.assertEqual(self.events_of("UNWIND_ON_FLAT_VENUE_ALARM"), [])
        self.assert_reconciled()

    def test_case3_a_second_exit_while_the_first_closes_is_capped_at_what_is_left_or_refused(self):
        self.entry("a", "2.0", 1 * MS)
        c1 = self.close("c1", "1.5", 10 * MS)
        c2 = self.close("c2", "2.0", 11 * MS)
        (r1, r2) = self.events_of("CLOSE_RESERVED")
        self.assertEqual((r1["reserved"], r2["reserved"], r2["capped"]), ("1.5", "0.5", True))
        self.assertEqual(c2.children[0].quantity, Decimal("0.5"))
        c3 = self.close("c3", "1.0", 12 * MS)
        self.assertEqual(c3.terminal_outcome or c3.state.value, c3.terminal_outcome or "CLOSED")
        self.assertEqual(len(self.events_of("CLOSE_NOTHING_CLOSABLE")), 1)
        self.fill(c1, "1.5", 13 * S, ExecutionEventType.FILLED)
        self.fill(c2, "0.5", 14 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(20 * S, self.books)
        self.assertEqual((self.ledger.positions[("BYBIT", INSTR)], self.ledger.positions[("BINANCE", INSTR)]), (Decimal("0.0"), Decimal("0.0")))
        self.assert_reconciled()

    def test_case4_a_late_entry_fill_during_a_close_opens_a_new_pair_and_never_takes_the_close_beyond_flat(self):
        a = self.entry("a", "2.0", 1 * MS)
        b = self.entry("b", "1.0", 2 * MS, fill=False)
        c = self.close("c", "2.0", 10 * MS)
        self.binance.script.append(("fill", None))
        self.fill(b, "1.0", 11 * S, ExecutionEventType.FILLED)                        # B's maker fills while A's close rests
        _, qty = self.oms.closable_quantity("BYBIT", "BINANCE", INSTR)
        self.assertEqual(qty, Decimal("1.0"))                                          # only B is closable: A's 2.0 is reserved
        self.fill(c, "2.0", 12 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(20 * S, self.books)
        legs = self.oms.pair_positions(INSTR)
        self.assertNotIn(a.parent_id, legs)                                            # A is closed
        self.assertEqual(legs[b.parent_id], {"BYBIT": Decimal("1.0"), "BINANCE": Decimal("-1.0")})
        self.assert_reconciled()

    def test_case5_a_restart_mid_close_keeps_the_reservation_and_the_close_plan(self):
        import tempfile
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plans.sqlite"
            store = ParentPlanStore(path)
            inst = scenario_instruments()
            self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store)
            self.oms.close_reservation = True
            self.entry("a", "2.0", 1 * MS)
            c = self.close("c", "2.0", 10 * MS)
            self.fill(c, "0.5", 11 * S)
            before = (self.oms.close_outstanding(), self.oms.closable_quantity("BYBIT", "BINANCE", INSTR), self.oms.pair_positions(INSTR))
            store.close()
            store2 = ParentPlanStore(path)
            binance2 = Venue("BINANCE", [("fill", None)], price="99.0")
            inst2 = scenario_instruments()
            ledger2 = Ledger()
            oms2 = OMS(inst2, risk(), ledger2, router=StrategyDirectedRouter(inst2, adapters={"BYBIT": Venue("BYBIT"), "BINANCE": binance2}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store2)
            oms2._books.update(scenario_books())
            oms2.close_reservation = True
            self.assertIn(c.parent_id, oms2._close_pair_plans)
            self.assertEqual((oms2.close_outstanding(), oms2.closable_quantity("BYBIT", "BINANCE", INSTR), oms2.pair_positions(INSTR)), before)
            plan = oms2.plans[c.parent_id]
            maker = plan.children[0]
            oms2.ingest_order_update(replace(maker_update(plan, maker, 9, ExecutionEventType.FILLED, "2.0", 12 * S, "after-restart"), average_price=Decimal("100.0")))
            oms2.advance_time(20 * S, scenario_books())
            self.assertEqual([r.quantity for r in binance2.submits], [Decimal("1.5")])     # only the new part is hedged after the restart
            self.assertEqual({k: q for k, q in oms2.close_outstanding().items() if q}, {})
            self.assertEqual(len([e for e in ledger2.events if e["event_type"] == "CLOSE_RESERVATION_RELEASED"]), 1)
            store2.close()

    def test_case6_inventory_partly_closed_manually_caps_the_close_at_the_venue_position(self):
        self.entry("a", "2.0", 1 * MS)
        self.ledger.positions[("BYBIT", INSTR)] = Decimal("1.5")                      # 0.5 of the long was closed by hand outside the bot (the venue says 1.5)
        c = self.close("c", "2.0", 10 * MS)
        (res,) = self.events_of("CLOSE_RESERVED")
        self.assertEqual((res["reserved"], res["capped"], res["cap_maker"]), ("1.5", True, "1.5"))
        self.fill(c, "1.5", 11 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(20 * S, self.books)
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("0.0"))     # flat, never beyond
        self.assertEqual(self.ledger.positions[("BINANCE", INSTR)], Decimal("-0.5"))  # the hedge leg of the hand-closed 0.5 stays open: on record, not hidden
        self.assertEqual(self.flags(c)[0][3], True)
        self.assertEqual(self.events_of("CLOSE_PAIR_BEYOND_FLAT"), [])

    def test_an_entry_hedge_is_never_reduce_only_even_where_it_would_reduce(self):
        self.entry("a", "2.0", 1 * MS)                                                 # BINANCE -2
        b = self.entry("b", "1.0", 2 * MS, maker_sell=True)                              # maker SELL on BYBIT, hedge BUY 1.0 on BINANCE: it would reduce the -2, but it is an entry
        (h,) = [o for o in b.children if o.order_role == "HEDGE"]
        self.assertFalse(h.reduce_only)
        self.assertFalse(b.children[0].reduce_only)

    # 14 Dec (owner: "build the pair_positions fix"; oms.pair_positions, OFF = recompute): the pairs' legs kept up to date instead of added up from every plan of the session at every read.
    def pair_mode(self, mode, key="pair_positions"):
        """Every OMS built while this is on runs with oms.pair_positions (or oms.running_totals) = mode."""
        from unittest import mock
        real = OMS.__init__

        def init(oms, *args, **kw):
            real(oms, *args, **kw)
            oms.residual_policy = replace(oms.residual_policy, **{key: mode})
            if key == "running_totals":
                oms.ledger.running_totals = mode
        return mock.patch.object(OMS, "__init__", init)

    def test_every_case_of_this_class_gives_the_same_with_the_legs_kept_up_to_date(self):
        names = [n for n in dir(self) if n.startswith("test_") and "kept" not in n and "pair_positions" not in n and "stays_in_the_list" not in n and "still_found" not in n]
        self.assertGreater(len(names), 8)
        for key in ("pair_positions", "running_totals"):
            for mode in ("check", "incremental"):
                for name in names:
                    with self.subTest(key=key, mode=mode, case=name), self.pair_mode(mode, key):
                        type(self)(name).debug()

    def totals(self):
        """Every answer oms.running_totals keeps: the account, the exposure, the event counts, the unfinished plans and what is summed from them."""
        o, marks = self.oms, {(v, INSTR): Decimal("100") for v in ("BYBIT", "BINANCE")}
        return [str(x) for x in (
            o.recalculate_account_state(mark_prices=marks), o.recalculate_account_state(), self.ledger.funding_received_by_venue(), [self.ledger.count_events(k) for k in ("FILL", "HEDGE_STATE", "LEGGING_LIMIT_BOUND")],
            o.risk.exposure_snapshot(plans=o.plans, ledger=self.ledger, now_ns=1, mark_prices=marks), o.carried_residual_base(), o.residual_risk_snapshot(), o.open_risk_orders(), o.alert_context(10 ** 18), sorted(o._hedge_timer_candidates()),
            [p.parent_id for p in o.live_plans() if not o._plan_settled(p)])]

    def long_session(self, mode, seed, *, restart=False, read=True, totals="recompute"):
        """A session of 60 random steps on two instruments: entries either way, part fills, amended quotes, closes, failed and part-filled closing hedges (unwinds), late fills on closed plans, a restart."""
        import random
        import tempfile
        from crypto_stat_arb.execution import ResidualPolicy
        from crypto_stat_arb.instruments import InstrumentMaster
        from crypto_stat_arb.plan_store import ParentPlanStore
        rng, other = random.Random(seed), "ETH-USDT-PERP"
        books = scenario_books()
        for (v, _), b in list(books.items()):
            books[(v, other)] = replace(b, instrument_id=other)
        rows = [scenario_instruments().get(v, INSTR) for v in ("BINANCE", "BYBIT")]
        seen, counts = [], {}
        with tempfile.TemporaryDirectory() as d:
            def build():
                inst = InstrumentMaster(rows + [replace(r, instrument_id=other, symbol="ETHUSDT", base="ETH") for r in rows])
                limits = risk()
                limits.limits = replace(limits.limits, max_gross_notional=Decimal("1000000"), max_residual_base=Decimal("50"))
                self.oms = OMS(inst, limits, self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                               plan_store=self.store, hedge_policy=HedgePolicy(late_fill_after_close="reopen"), order_timeout_policy=OrderTimeoutPolicy(kill_on_unresolved=False),
                               residual_policy=ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, hold_new_risk_on_breach=False, max_unwind_attempts=50, pair_positions=mode, running_totals=totals))
                self.oms.close_reservation = self.oms.amend_enabled = True
                self.oms._books.update(books)
                if "check" in (mode, totals):                                        # and a read at every step the OMS saves: in the middle of a fill, a reopening, a reservation
                    oms, saved = self.oms, self.oms._persist

                    def persist(*args, **kw):
                        saved(*args, **kw)
                        for i in (INSTR, other):
                            oms.pair_positions(i)
                        oms.close_outstanding()
                        if totals == "check":
                            self.totals()
                    self.oms._persist = persist
            self.setUp()
            self.books = books
            real = self.bybit.handle
            self.bybit.handle = lambda req, book: (cb(req, ExecutionEventType.REPLACED), cb(req, ExecutionEventType.ACKNOWLEDGED)) if req.action.value == "REPLACE" else real(req, book)
            self.store = ParentPlanStore(Path(d) / "plans.sqlite")
            build()
            look = lambda: seen.append([[(p, sorted((v, str(q)) for v, q in r.items())) for p, r in self.oms.pair_positions(i).items()] for i in (INSTR, other)]
                                       + [[(k, str(q)) for k, q in self.oms.close_outstanding().items()]]
                                       + [tuple(map(str, self.oms.closable_quantity(v, h, i))) for i in (INSTR, other) for v, h in (("BYBIT", "BINANCE"), ("BINANCE", "BYBIT"))]
                                       + self.totals())
            for k in range(60):
                ts = (k + 1) * 10 * S
                for b in books.values():
                    b.last_receive_ts_ns = ts                                             # a fresh book at every step
                self.bybit.script[:] = []
                self.binance.script[:] = [rng.choice([("fill", None), ("fill", None), ("ioc_partial", "0.1"), ("reject", "-2010")]) for _ in range(3)] + [("fill", None)] * 6
                kind, inst = rng.choice(["entry", "entry", "entry", "close", "close", "close", "late", "late", "amend"]), rng.choice([INSTR, other])
                live = [p for p in self.oms.plans.values() if any(o.order_role == "PRIMARY" and o.state.value in ("ACKNOWLEDGED", "PARTIAL") for o in p.children)]
                if kind == "amend":
                    for p in live:
                        q = next((o for o in p.children if o.order_role == "PRIMARY" and o.state.value in ("ACKNOWLEDGED", "PARTIAL")), None)
                        if q is not None and self.oms.request_amend(q.order_id, q.limit_price - Decimal("0.1"), ts) == "REQUESTED":
                            counts["amend"] = counts.get("amend", 0) + 1
                elif kind == "late":
                    done = [p for p in self.oms.plans.values() if p.state.value == "CLOSED" and p.children and p.children[0].order_role == "PRIMARY" and 0 < p.children[0].filled_quantity < p.children[0].quantity
                            and not any(o.replaces_order_id for o in p.children)]                       # an amended quote's old order can never fill past the quote
                    if done:
                        p = rng.choice(done)
                        self.fill(p, str(min(p.children[0].quantity, p.children[0].filled_quantity + Decimal("0.1"))), ts, ExecutionEventType.CANCELLED)
                        counts["late"] = counts.get("late", 0) + 1
                else:
                    sell = rng.random() < 0.4
                    self.bybit.script.append("ack")                                  # the quote rests; anything else on BYBIT (an unwind) fills
                    qty = str(rng.choice(["0.5", "1.0", "1.7"]))
                    opp = replace(opportunity(qty), opportunity_id=f"{kind}-{k}", instrument_id=inst, observed_ts_ns=ts, buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
                    if sell:
                        opp = replace(opp, buy_venue="BINANCE", sell_venue="BYBIT", buy_price=Decimal("99.0"), sell_price=Decimal("100.0"))
                    live.append(self.oms.execute(opp, books, maker_venue="BYBIT", close_pair=kind == "close"))
                    counts[kind] = counts.get(kind, 0) + 1
                for p in live:
                    m = next((o for o in p.children if o.order_role == "PRIMARY" and o.state.value in ("ACKNOWLEDGED", "PARTIAL")), p.children[0])      # the amended quote's replacement
                    if p.state.value != "CLOSED" and m.state.value in ("ACKNOWLEDGED", "PARTIAL") and rng.random() < 0.7:
                        self.fill(p, str(min(m.quantity, m.filled_quantity + Decimal(rng.choice(["0.2", "0.5", "1.7"])))), ts + MS, ExecutionEventType.PARTIAL, m)
                        if m.state.value == "PARTIAL" and p.state.value != "CLOSED" and rng.random() < 0.5:
                            self.fill(p, str(m.filled_quantity), ts + 2 * MS, ExecutionEventType.CANCELLED, m)
                self.oms.advance_time(ts + 6 * S, books)
                if read:
                    look()
                if restart and k == 30:
                    before = seen[-1]
                    self.store.close()
                    self.store = ParentPlanStore(Path(d) / "plans.sqlite")
                    build()
                    look()
                    self.assertEqual([sorted(x) for x in seen[-1][:3]], [sorted(x) for x in before[:3]])      # worked out again from the plan store: the same pairs and reservations (the store gives the plans by id)
            self.store.close()
        counts["unwind"] = sum(1 for e in self.ledger.events if e["event_type"] == "UNWIND_ORDER_CREATED") or sum(1 for p in self.oms.plans.values() for o in p.children if o.order_role == "UNWIND")
        counts["late_booked"] = sum(1 for e in self.ledger.events if e["event_type"] == "LATE_FILL_AFTER_CLOSE")
        return seen, counts, [(e["event_type"], str(e)) for e in self.ledger.events]

    def test_the_kept_legs_equal_the_sums_over_random_sessions_with_late_fills_unwinds_two_instruments_and_a_restart(self):
        total = {}
        for seed in range(6):
            for restart in (False, True):
                with self.subTest(seed=seed, restart=restart):
                    old, counts, events = self.long_session("recompute", seed, restart=restart)
                    kept, _, kept_events = self.long_session("incremental", seed, restart=restart)
                    self.assertEqual(old, kept)                                       # the answers, their order and every decimal
                    self.assertEqual(events, kept_events)                             # and everything the OMS did
                    self.long_session("check", seed, restart=restart)                 # every read inside the OMS too
                    self.assertGreater(self.oms.pair_checks, 100)
                    for k, n in counts.items():
                        total[k] = total.get(k, 0) + n
        for k, least in (("entry", 150), ("close", 100), ("unwind", 50), ("late_booked", 10), ("amend", 15)):
            self.assertGreater(total[k], least, total)

    # 14 Dec (owner's D0: a session must not get slower with its age; oms.running_totals, OFF = recompute): the ledger's sums, the risk check's exposure and the unfinished plans, kept up to date.
    def test_the_kept_totals_equal_the_full_sums_over_random_sessions_with_amends_late_fills_unwinds_and_a_restart(self):
        for seed in range(6):
            for restart in (False, True):
                with self.subTest(seed=seed, restart=restart):
                    old, _, events = self.long_session("recompute", seed, restart=restart)
                    kept, _, kept_events = self.long_session("recompute", seed, restart=restart, totals="incremental")
                    self.assertEqual(old, kept)
                    self.assertEqual(events, kept_events)
                    both, _, both_events = self.long_session("incremental", seed, restart=restart, totals="incremental")
                    self.assertEqual((old, events), (both, both_events))
                    self.long_session("recompute", seed, restart=restart, totals="check")
                    self.assertGreater(self.oms.live_checks, 100)

    def test_check_mode_of_the_kept_totals_stops_on_a_difference(self):
        def broken(what, spoil, read):
            with self.subTest(what=what), self.pair_mode("check", "running_totals"):
                self.setUp()
                self.entry("a", "2.0", 1 * MS)
                read()
                spoil()
                with self.assertRaisesRegex(RuntimeError, "running_totals check"):
                    read()
        snapshot = lambda: self.oms.risk.exposure_snapshot(plans=self.oms.plans, ledger=self.ledger, now_ns=1)
        broken("account", lambda: setattr(self.ledger._kept["positions"][("BYBIT", INSTR)], "quantity", Decimal("1.9")), lambda: self.oms.recalculate_account_state())
        broken("counts", lambda: self.ledger._kept["counts"].update(FILL=99), lambda: self.ledger.count_events("FILL"))
        broken("exposure", lambda: self.oms.risk._exposure_kept["quantities"].update({("x", "BYBIT", INSTR): Decimal("1")}), snapshot)
        self.child = lambda: next(iter(self.oms.plans.values())).children[0]
        broken("carried", lambda: self.oms._live_carried.update({next(iter(self.oms.plans)): Decimal("1")}), lambda: self.oms.carried_residual_base())
        broken("audit", lambda: setattr(self.child(), "filled_quantity", Decimal("1.9")), lambda: self.oms._release_check(2 * MS))
        broken("plans", lambda: setattr(next(iter(self.oms.plans.values())).children[0], "state", OrderState.ACKNOWLEDGED), lambda: self.oms.live_plans())

    def test_dust_booked_on_a_plan_that_has_closed_shows_in_the_kept_residual(self):
        with self.pair_mode("incremental", "running_totals"):
            self.setUp()
        plan = self.entry("a", "2.0", 1 * MS)
        self.assertEqual(plan.state.value, "CLOSED")
        self.assertEqual(self.oms.carried_residual_base(), 0)
        self.oms._dust_plan_adj[plan.parent_id] = Decimal("0.004")
        self.oms._recompute_plan_economics(plan, 3 * MS)
        self.assertEqual(self.oms.carried_residual_base(), Decimal("0.004"))
        self.assertEqual(self.oms.carried_residual_base(exclude=plan), 0)

    def test_a_finished_plan_and_a_read_event_cost_nothing_once_the_totals_are_kept(self):
        def work(mode, pairs):
            with self.pair_mode(mode, "running_totals"):
                self.setUp()
            for i in range(pairs):
                for b in self.books.values():
                    b.last_receive_ts_ns = (10 * i + 1) * S
                self.entry(f"e{i}", "1.0", (10 * i + 1) * S)
            self.totals()
            read, real = [0], self.ledger._fold_events
            self.ledger._fold_events = lambda t, stop: (read.__setitem__(0, read[0] + stop - t["pos"]), real(t, stop))[1]
            plans = len(list(self.oms.live_plans()))
            self.totals()
            return read[0], plans
        self.assertGreater(work("recompute", 20)[0], 3 * work("recompute", 5)[0])
        self.assertEqual((work("recompute", 20)[1], work("incremental", 5), work("incremental", 20)), (20, (0, 0), (0, 0)))

    def test_a_hedge_and_a_close_walk_no_list_of_the_whole_session_once_the_totals_are_kept(self):
        """14 Dec, found in the first Tokyo run on the kept totals: the work after a hedge still grew (11.5 to 16.3 ms in 23 minutes): every order update walked every hedge chain of the session, every close every order."""
        class Counted(dict):
            walks = 0

            def walk(self, rows):                                          # counted when it is read, not when it is asked for
                self.walks += 1
                yield from rows

            def values(self):
                return self.walk(super().values())

            def items(self):
                return self.walk(super().items())

            def __iter__(self):
                return self.walk(super().__iter__())

        def walks(mode):
            with self.pair_mode(mode, "running_totals"):
                self.setUp()
            for i in range(4):
                for b in self.books.values():
                    b.last_receive_ts_ns = (10 * i + 1) * S
                if i == 3:
                    self.totals()
                    self.oms.plans, self.oms._chain_children, self.oms.hedge_chains = Counted(self.oms.plans), Counted(self.oms._chain_children), Counted(self.oms.hedge_chains)
                plan = self.entry(f"e{i}", "1.0", (10 * i + 1) * S)
            self.assertEqual(plan.state.value, "CLOSED")
            from crypto_stat_arb.private_stream import PrivateStreamRouter
            stream = PrivateStreamRouter(self.oms, ("BYBIT", "BINANCE"))                  # the venue's own report of an order often comes after its plan has closed
            for p in list(super(Counted, self.oms.plans).values()):
                for o in p.children:
                    self.assertEqual([x.parent_id if i == 0 else x.order_id for i, x in enumerate(stream._lookup(o.venue, o.order_id))], [p.parent_id, o.order_id])
            walks = self.oms.plans.walks, self.oms._chain_children.walks
            self.assertEqual((stream._lookup("OKX", plan.children[0].order_id), stream._lookup("BYBIT", "nobody")), (None, None))
            return walks
        self.assertGreater(min(walks("recompute")), 0)
        self.assertEqual(walks("incremental"), (0, 0))

    def test_the_kept_check_of_a_closed_plan_reports_what_the_full_one_reports(self):
        """A fill the ledger does not have, a fill booked twice, a row of no known order, and a row whose order came later: the same report, issue by issue, and the same count of orders."""
        def spoil_fill(p): p.children[0].filled_quantity = Decimal("1.5"); self.oms._pair_touch(p.parent_id)
        fill = lambda: next(e for e in self.ledger.events if e["event_type"] == "FILL")
        again = lambda p: self.ledger.events.append({**fill(), "ledger_event_id": "again"})
        orphan = lambda p: self.ledger.events.append({**fill(), "ledger_event_id": "nobody", "fill_id": "nobody", "order_id": "nobody"})
        twice = lambda p: self.ledger.events.append(dict(fill()))
        other = lambda p: self.ledger.events.append(dict(next(e for e in self.ledger.events if e["event_type"] == "PLAN_STATE_TRANSITION")))
        late = lambda p: self.ledger.events.append({**fill(), "ledger_event_id": "late", "fill_id": "late"})
        for name, spoil in (("nothing", lambda p: None), ("fill", spoil_fill), ("booked twice", again), ("no such order", orphan), ("same row twice", twice), ("another row twice", other), ("a new fill of an untouched plan", late)):
            seen = []
            for mode in ("recompute", "incremental"):
                with self.subTest(what=name, mode=mode), self.pair_mode(mode, "running_totals"):
                    self.setUp()
                    plans = [self.entry(op, "1.0", t * MS) for op, t in (("a", 1), ("b", 50))]
                    first = self.oms._release_check(60 * MS)
                    spoil(plans[0])
                    rows = [self.oms._release_check(t * MS) for t in (61, 62)]
                    seen.append([(x.issues, x.local_orders, x.reconciliation_id) for x in (first, *rows)])
                    if mode == "incremental" and name == "fill":              # put right again: clean again
                        plans[0].children[0].filled_quantity = Decimal("1.0")
                        self.oms._pair_touch(plans[0].parent_id)
                        self.assertEqual(self.oms._release_check(63 * MS).issues, ())
            self.assertEqual(len(seen), 2)
            strip = lambda rows: [([{k: v for k, v in i.items() if k in ("code", "severity", "ledger_quantity", "order_quantity", "venue")} for i in issues], n) for issues, n, _ in rows]
            self.assertEqual(strip(seen[0]), strip(seen[1]))
            self.assertEqual(bool(seen[1][1][0]), name != "nothing")

    def test_a_fill_whose_plan_is_not_known_yet_is_summed_in_full_until_it_is(self):
        with self.pair_mode("incremental", "running_totals"):
            self.setUp()
        a = self.entry("a", "2.0", 1 * MS)
        rows = lambda plans: self.oms.risk.exposure_snapshot(plans=plans, ledger=self.ledger, now_ns=1)["strategies"]
        unknown, known = rows({}), rows(self.oms.plans)
        self.assertEqual(list(unknown), ["UNKNOWN"])
        self.assertEqual(list(known), [a.opportunity.strategy_id])
        self.assertEqual((rows({}), rows(self.oms.plans)), (unknown, known))

    def test_a_closed_plan_stays_in_the_list_while_an_order_or_a_chain_of_it_is_not_ended(self):
        with self.pair_mode("incremental", "running_totals"):
            self.setUp()
        self.plan = self.entry("a", "1.0", 1 * MS)
        kept = lambda: (self.oms._pair_touch(self.plan.parent_id), [p.parent_id for p in self.oms.live_plans()])[1]
        self.assertEqual((self.plan.state.value, kept()), ("CLOSED", []))
        child, chain = self.plan.children[0], next(iter(self.oms.hedge_chains[self.plan.parent_id].values()))
        for what, name in ((child, "TIMED_OUT"), (child, "CREATED"), (child, "ACKNOWLEDGED"), (chain, "UNKNOWN"), (chain, "SUBMITTED")):
            was, states = what.state, type(what.state)
            with self.subTest(what=type(what).__name__, state=name):
                what.state = states[name]
                self.assertEqual(kept(), [self.plan.parent_id])
                what.state = was
                self.assertEqual(kept(), [])

    def test_an_order_of_a_finished_plan_is_still_found_and_the_chains_keep_their_own_order_once_the_totals_are_kept(self):
        with self.pair_mode("incremental", "running_totals"):
            self.setUp()
        plans = [self.entry(op, "1.0", t * MS) for op, t in (("a", 1), ("b", 50), ("c", 99))]
        self.assertEqual(list(self.oms.live_plans()), [])
        self.assertEqual([[p.parent_id for p in self.oms._plans_with(plan.children[0].order_id)] for plan in plans], [[p.parent_id] for p in plans])
        from types import SimpleNamespace
        from crypto_stat_arb.private_stream import PrivateStreamRouter
        order = plans[0].children[0]
        self.oms._plan_of_order.pop(order.order_id)                      # an order the kept list does not have: every plan is searched, by the order manager and by the private stream
        self.assertEqual([p.parent_id for p in self.oms._plans_with(order.order_id)], [plans[0].parent_id])
        stream = SimpleNamespace(oms=self.oms, _index={}, _unknown=set())
        self.assertIs(PrivateStreamRouter._lookup(stream, order.venue, order.order_id)[1], order)
        self.assertEqual((list(self.oms._plans_with("nobody")), self.oms.lineage_remaining(plans[0].children[0].order_id)), ([], Decimal("0")))
        chains = [next(iter(self.oms.hedge_chains[p.parent_id].values())) for p in plans]
        self.oms.hedge_chains = {p.parent_id: self.oms.hedge_chains[p.parent_id] for p in reversed(plans)}      # chains open in the order of the fills, not of the plans
        for plan, chain in zip(plans, chains):
            chain.state = type(chain.state)["UNKNOWN"]
            self.oms._pair_touch(plan.parent_id)
        self.assertEqual(self.oms._live_chain_plans(), list(self.oms.hedge_chains))

    def test_check_mode_of_the_kept_legs_stops_on_a_difference(self):
        with self.pair_mode("check"):
            self.setUp()
        a = self.entry("a", "2.0", 1 * MS)
        self.assertEqual(self.oms.pair_positions(INSTR)[a.parent_id]["BYBIT"], Decimal("2.0"))
        self.oms._pair_net[INSTR][a.parent_id]["BYBIT"] = Decimal("1.9")
        with self.assertRaisesRegex(RuntimeError, "pair_positions check"):
            self.oms.pair_positions(INSTR)

    def test_a_caller_cannot_change_the_kept_legs_and_a_finished_close_leaves_the_kept_list(self):
        with self.pair_mode("incremental"):
            self.setUp()
        a = self.entry("a", "2.0", 1 * MS)
        self.oms.pair_positions(INSTR)[a.parent_id]["BYBIT"] = Decimal("9")
        self.assertEqual(self.oms.pair_positions(INSTR)[a.parent_id], {"BYBIT": Decimal("2.0"), "BINANCE": Decimal("-2.0")})
        c = self.close("c", "2.0", 10 * MS)
        self.assertEqual(sum(self.oms.close_outstanding().values()), Decimal("4.0"))
        self.assertEqual(list(self.oms._pair_open_closes), [c.parent_id])
        saved = self.oms._persist
        self.oms._persist = lambda *args, **kw: (saved(*args, **kw), self.oms.close_outstanding())      # read between the cancel and the plan's end too
        self.cancel_rest(c, 2 * S)                                                    # cancelled with nothing filled: released, and no longer walked
        self.oms.advance_time(5 * S, self.books)
        self.assertEqual((c.state.value, self.oms.close_outstanding(), self.oms._pair_open_closes), ("CLOSED", {}, {}))

    def test_closed_pairs_cost_nothing_once_the_legs_are_kept(self):
        def sums(mode, pairs):
            with self.pair_mode(mode):
                self.setUp()
            def fresh(ts):
                for b in self.books.values():
                    b.last_receive_ts_ns = ts
                return ts
            for i in range(pairs):
                self.entry(f"e{i}", "1.0", fresh((10 * i + 1) * S))
                self.fill(self.close(f"c{i}", "1.0", fresh((10 * i + 5) * S)), "1.0", (10 * i + 6) * S, ExecutionEventType.FILLED)
            self.entry("open", "1.0", fresh((10 * pairs + 1) * S))
            self.oms.pair_positions(INSTR)
            real, n = self.oms._signed_fills, [0]
            self.oms._signed_fills = lambda *a: (n.__setitem__(0, n[0] + 1), real(*a))[1]
            self.assertEqual(len(self.oms.pair_positions(INSTR)), 1)
            self.oms.closable_quantity("BYBIT", "BINANCE", INSTR)
            return n[0]
        self.assertGreater(sums("recompute", 20), 3 * sums("recompute", 5))
        self.assertEqual((sums("incremental", 5), sums("incremental", 20)), (0, 0))

    def test_pair_positions_and_running_totals_are_off_in_every_profile_and_read_from_the_profile(self):
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.config_schema import unknown_keys
        from crypto_stat_arb.execution import ResidualPolicy
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for key in ("pair_positions", "running_totals"):
            self.assertEqual(getattr(ResidualPolicy(max_residual_base=Decimal("1"), max_residual_age_ns=1), key), "recompute")
            for f in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
                self.assertNotIn(key, f.read_text(), f.name)
            prof = load_profile("perp_perp_maker_taker_v1_20")
            raw, _ = raw_config_from_profile(prof, **kw)
            self.assertNotIn(key, raw["oms"]["residual"])
            self.assertEqual(getattr(config_from_raw(raw)[0].residual_policy, key), "recompute")
            raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], key: "incremental"}), **kw)
            self.assertEqual([k for k in unknown_keys(raw) if key in k], [])
            self.assertEqual(getattr(config_from_raw(raw)[0].residual_policy, key), "incremental")
            raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], key: "fast"}), **kw)
            with self.assertRaisesRegex(ValueError, f"oms.{key}"):
                config_from_raw(raw)

    def test_fill_one_save_and_unsent_orders_final_are_on_in_v1_20_only(self):
        """16 Dec (owner: "Yes, saves first", "Yes, build it next"), oms.fill_one_save and oms.unsent_orders_final; both on in v1_20 (17 Dec "Turn it on"; 16 Dec "Yes, turn it on")."""
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.config_schema import unknown_keys
        from crypto_stat_arb.execution import ResidualPolicy
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for key, on in (("fill_one_save", True), ("unsent_orders_final", True)):
            self.assertIs(getattr(ResidualPolicy(max_residual_base=Decimal("1"), max_residual_age_ns=1), key), False)
            for f in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
                if not (on and f.stem == "perp_perp_maker_taker_v1_20"):
                    self.assertNotIn(key, f.read_text(), f.name)
            prof = load_profile("perp_perp_maker_taker_v1_20")
            raw, _ = raw_config_from_profile(prof, **kw)
            self.assertEqual(raw["oms"]["residual"].get(key, False), on)
            self.assertIs(getattr(config_from_raw(raw)[0].residual_policy, key), on)
            raw, _ = raw_config_from_profile(load_profile("perp_perp_maker_taker_v1_21"), **kw)
            self.assertNotIn(key, raw["oms"]["residual"])
            self.assertIs(getattr(config_from_raw(raw)[0].residual_policy, key), False)
            raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], key: True}), **kw)
            self.assertEqual([k for k in unknown_keys(raw) if key in k], [])
            self.assertIs(getattr(config_from_raw(raw)[0].residual_policy, key), True)

    def test_message_one_save_and_hedge_lane_early_are_off_in_every_profile_and_read_from_the_profile(self):
        """23 Dec (order F10): oms.message_one_save and oms.hedge_lane_early. 31 Dec (F16a): oms.hedge_records_after_send."""
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.config_schema import unknown_keys
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        base, _ = raw_config_from_profile(prof, **kw)
        for key, value, off, on in (("message_one_save", ["market", "venue"], (), ("market", "venue")), ("hedge_lane_early", True, False, True), ("hedge_records_after_send", True, False, True)):
            for f in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
                self.assertNotIn(key, f.read_text(), f.name)
            self.assertNotIn(key, base["oms"]["residual"])                            # not even named while off: the run's identity stays
            self.assertEqual(getattr(config_from_raw(base)[0].residual_policy, key), off)
            raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], key: value}), **kw)
            self.assertEqual([k for k in unknown_keys(raw) if key in k], [])
            self.assertEqual(getattr(config_from_raw(raw)[0].residual_policy, key), on)
        raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], "message_one_save": ["quotes"]}), **kw)
        with self.assertRaisesRegex(ValueError, "oms.message_one_save"):
            config_from_raw(raw)

    def test_the_journal_outage_limit_and_the_disk_space_check_are_off_in_every_profile(self):
        """23 Dec (owner's follow-up order, F4b and F5): oms.journal_outage_limit_s and operations.disk_space."""
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.config_schema import unknown_keys
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for f in sorted((Path(__file__).resolve().parents[1] / "profiles").glob("*.yaml")):
            self.assertNotIn("journal_outage_limit_s", f.read_text(), f.name)
            self.assertNotIn("disk_space", f.read_text(), f.name)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        raw, _ = raw_config_from_profile(prof, **kw)
        self.assertNotIn("journal_outage_limit_s", raw["oms"]["residual"])
        self.assertIsNone(config_from_raw(raw)[0].residual_policy.journal_outage_limit_ns)
        space = {"warn_mb": 2000, "hold_mb": 500, "every_s": 60}
        raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], "journal_outage_limit_s": 2.5}, operations={**prof["operations"], "disk_space": space}), **kw)
        self.assertEqual([k for k in unknown_keys(raw) if "journal" in k or "disk" in k], [])
        cfg = config_from_raw(raw)[0]
        self.assertEqual((cfg.residual_policy.journal_outage_limit_ns, cfg.operations["disk_space"]), (2_500_000_000, space))
        for bad in (0, -1, "2", True, float("nan"), float("inf")):
            raw, _ = raw_config_from_profile(dict(prof, oms={**prof["oms"], "journal_outage_limit_s": bad}), **kw)
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "journal_outage_limit_s"):
                config_from_raw(raw)


class HedgeDustCarry(Scenario):
    """Owner 16 Nov (hedge dust carry; HedgePolicy dust_carry next_hedge). Maker BUY on BYBIT at 100, hedge SELL on BINANCE at 99.0 (lot 0.001, minimum notional 5: the smallest hedge is 0.051). A hedge chunk below the
    venue minimum is not sent and not unwound: it is carried in one signed balance per (hedge venue, instrument), added to the next hedge, and sent alone as soon as it reaches the minimum."""

    def dust_policy(self, **kw):
        return HedgePolicy(dust_carry="next_hedge", **kw)

    def events_of(self, *names):
        return [e for e in self.ledger.events if e["event_type"] in names]

    def second_plan(self, qty, *, sell_maker=False, op="op-2"):
        opp = replace(opportunity(qty), opportunity_id=op, buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
        if sell_maker:
            opp = replace(opp, buy_venue="BINANCE", sell_venue="BYBIT", buy_price=Decimal("99.0"), sell_price=Decimal("100.0"))
        self.bybit.script.append("ack")                                          # the second maker rests too
        plan = self.oms.execute(opp, self.books, maker_venue="BYBIT")
        return plan, plan.children[0]

    def fill_plan(self, plan, maker, cum, ts, n, state=ExecutionEventType.PARTIAL, price="100.0"):
        u = maker_update(plan, maker, n, state, cum, ts)
        self.oms.ingest_order_update(replace(u, average_price=Decimal(price)))

    def net_exposure(self):
        """Ledger net over both venues, in base: what the account really holds."""
        return sum(self.oms.ledger.positions.values(), Decimal("0"))

    def test_a_tiny_partial_fill_is_carried_once_with_no_order_and_no_event_per_tick(self):
        self.build(qty="1.0", policy=self.dust_policy())
        self.maker_fill("0.04", 5 * S)                                           # 0.04 x 99 = 3.96 USDT: below the 5 USDT minimum
        self.assertEqual(self.binance.submits, [])                                # not sent
        self.assertEqual(self.events_of("HEDGE_CHILD_INVALID", "HEDGE_LOT_RESIDUAL"), [])
        (ev,) = self.events_of("HEDGE_DUST_CARRIED")
        self.assertEqual((ev["venue"], ev["signed_exposure"], ev["parent_id"], ev["balance_after"]), ("BINANCE", "0.04", self.plan.parent_id, "0.04"))
        self.assertIn("price", ev)
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0.04"))
        self.assertEqual(self.plan.residual_base, Decimal("0"))                   # the plan is clean: the dust is in the balance, once
        self.assertEqual(self.oms.residual_risk_snapshot()["carried_dust_base"], "0.04")
        self.assertEqual(self.oms.residual_risk_snapshot()["total_residual_base"], "0.04")
        for t in range(6, 40):                                                    # every second for 34 s: nothing is recorded again
            self.oms.advance_time(t * S, self.books)
            self.oms.on_book_update("BINANCE", INSTR, t * S)
        self.assertEqual(len(self.events_of("HEDGE_DUST_CARRIED")), 1)
        self.assertEqual(self.events_of("RESIDUAL_LIMIT_BREACH", "UNWIND_VENUE_SKIPPED", "HEDGE_DUST_ALARM"), [])
        self.assertEqual(self.binance.submits, [])

    def test_the_next_same_direction_fill_hedges_its_own_quantity_plus_the_dust(self):
        self.build(hedge=[("fill", None)], qty="1.0", policy=self.dust_policy())
        self.maker_fill("0.04", 5 * S)
        self.maker_fill("0.10", 6 * S)                                           # own 0.06 + carried 0.04 = 0.10
        (hedge,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertEqual((hedge.quantity, hedge.side.value, hedge.state), (Decimal("0.100"), "SELL", OrderState.FILLED))
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        (inc,) = self.events_of("HEDGE_DUST_INCLUDED")
        self.assertEqual((Decimal(inc["dust_included"]), Decimal(inc["own_quantity"]), Decimal(inc["hedge_quantity"])), (Decimal("0.04"), Decimal("0.06"), Decimal("0.10")))
        self.assertEqual(self.events_of("HEDGE_CHAIN_OPENED")[0]["dust_included"], "0.04")
        self.assertEqual(self.net_exposure(), Decimal("0"))                         # hedged = filled
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.10, -0.10))
        self.assertEqual(self.plan.residual_base, Decimal("0"))
        self.assertEqual(len(self.events_of("HEDGE_DUST_CLEARED")), 1)

    ADAPTIVE = {"normal_horizon_s": 60.0, "eta0": 1.0, "sigma0": 1.0, "dt_s": 1.0, "round_trip_s": 0.5, "eta0_basis": {"dt_s": 1.0, "venue": "BINANCE", "side": "both", "quantity_rule": "test: the hedge quantity left", "days": ["2026-10-29"]}, "sigma0_basis": "outright", "fixed_inputs": True, "label": "test 11 Dec (ASSUMED)"}   # the one-level book gives no eta

    def _adaptive_dust_run(self, mode):
        """Optimal-execution order of 11 Dec: the hedge-leg controller with dust carry on (as v1_20 / v1_22): a carried 0.04, then a fill whose hedge takes it in (own 0.26 + 0.04 = 0.30).
        fixed_inputs: kappa = sqrt(3) / T0, T* = 60 s, tau = the 4.5 s left: the first child 0.30 x 1 / 4.5 = 0.067."""
        pol = self.dust_policy() if mode == "off" else self.dust_policy(adaptive_schedule=mode, adaptive_settings=self.ADAPTIVE, adaptive_breaker_net_exposure_s=None)
        self.build(hedge=[("fill", None)] * 12, qty="1.0", policy=pol)
        if self.oms._adaptive_vol is not None:
            for t in range(7):
                self.oms._adaptive_vol.on_mid("BINANCE", float(t), 99.0 + (0.01 if t % 2 else 0.0))
        self.maker_fill("0.04", 5 * S)
        self.maker_fill("0.30", 6 * S)
        for t in range(7, 20):
            self.oms.advance_time(t * S, self.books)
        return ([(r.quantity, r.price, r.side) for r in self.binance.submits],
                [{k: v for k, v in e.items() if k != "ledger_event_id"} for e in self.ledger.events if e["event_type"] != "HEDGE_ADAPTIVE"],
                [e for e in self.ledger.events if e["event_type"] == "HEDGE_ADAPTIVE"])

    def test_adaptive_shadow_with_dust_carry_changes_no_order_and_enforce_counts_the_dust_once(self):
        off_sends, off_rows, _ = self._adaptive_dust_run("off")
        sh_sends, sh_rows, sh_ad = self._adaptive_dust_run("shadow")
        self.assertEqual(sh_sends, off_sends)
        self.assertEqual(sh_rows, off_rows)                                        # every other row identical (row ids aside)
        self.assertEqual([(Decimal(r["sent_fixed"]), Decimal(r["send"])) for r in sh_ad], [(Decimal("0.30"), Decimal("0.067"))])   # the dust-inclusive hedge, recorded beside what was sent
        _, _, en_ad = self._adaptive_dust_run("enforce")
        self.assertGreater(len(en_ad), 1)                                           # the controller split the dust-inclusive hedge
        self.assertEqual(Decimal(en_ad[0]["send"]), Decimal("0.067"))
        self.assertEqual(sum((r.quantity for r in self.binance.submits), Decimal("0")), Decimal("0.30"))     # the dust counted once: own 0.26 + carried 0.04
        self.assertEqual((self.oms.dust_balance_total(), self.plan.residual_base, self.net_exposure()), (Decimal("0"), Decimal("0"), Decimal("0")))

    def test_dust_in_the_opposite_direction_reduces_the_next_hedge(self):
        self.build(qty="1.0", policy=self.dust_policy(), hedge=[("fill", None)])
        self.maker_fill("0.04", 5 * S)                                           # long 0.04 carried (a SELL hedge is owed)
        plan2, maker2 = self.second_plan("1.0", sell_maker=True)                  # a SELL maker: its hedge is a BUY
        self.fill_plan(plan2, maker2, "0.10", 6 * S, 1, price="100.0")            # short 0.10, minus the carried long 0.04 = a BUY hedge of 0.06
        hedges = [o for o in plan2.children if o.order_role == "HEDGE"]
        self.assertEqual([(h.side.value, h.quantity) for h in hedges], [("BUY", Decimal("0.060"))])
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        self.assertEqual(self.net_exposure(), Decimal("0"))

    def test_dust_of_several_plans_reaches_the_minimum_and_is_sent_at_once_with_no_new_fill(self):
        self.build(qty="1.0", policy=self.dust_policy(), hedge=[("fill", None)])
        self.maker_fill("0.03", 5 * S)                                           # 2.97 USDT
        self.assertEqual(self.binance.submits, [])
        plan2, maker2 = self.second_plan("1.0")
        self.fill_plan(plan2, maker2, "0.03", 6 * S, 1)                          # 0.03 + 0.03 = 0.06 x 99 = 5.94 USDT >= 5: one hedge, now
        (hedge,) = [o for o in plan2.children if o.order_role == "HEDGE"]
        self.assertEqual(hedge.quantity, Decimal("0.060"))
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        self.assertEqual(self.net_exposure(), Decimal("0"))
        self.assertEqual((self.plan.residual_base, plan2.residual_base), (Decimal("0"), Decimal("0")))

    def test_a_balance_lifted_over_the_minimum_by_the_price_alone_is_sent_as_its_own_hedge(self):
        self.build(qty="1.0", policy=self.dust_policy(), hedge=[("fill", None)])
        self.maker_fill("0.050", 5 * S)                                          # 0.05 x 99 = 4.95 USDT: dust
        self.assertEqual(self.binance.submits, [])
        up = make_book("BINANCE", "103.0", "105.0", "5")
        self.books[("BINANCE", INSTR)] = up
        self.oms._books[("BINANCE", INSTR)] = up
        self.oms.on_book_update("BINANCE", INSTR, 7 * S)                          # 0.05 x 103 = 5.15 USDT: no fill, the balance alone reaches the minimum
        (req,) = self.binance.submits
        self.assertEqual((req.side.value, req.quantity), ("SELL", Decimal("0.050")))
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        self.assertEqual(len(self.events_of("HEDGE_DUST_HOST_OPENED")), 1)
        self.assertEqual(self.net_exposure(), Decimal("0"))
        host = [p for p in self.oms.plans.values() if p.parent_id in self.oms._dust_host_plans]
        self.assertEqual([p.state.value for p in host], ["CLOSED"])
        self.assertEqual(host[0].residual_base, Decimal("0"))

    def test_the_own_dust_hedge_has_the_normal_retry_and_unwind_path(self):
        self.build(qty="1.0", policy=self.dust_policy(retry_limit=1, retry_backoff_ns=1 * S), hedge=[("reject", "-1003"), ("reject", "-1003")])
        self.maker_fill("0.03", 5 * S)
        plan2, maker2 = self.second_plan("1.0")
        self.fill_plan(plan2, maker2, "0.03", 6 * S, 1)                          # the hedge of 0.06 is rejected, retried once, rejected again, then unwound
        self.oms.advance_time(20 * S, self.books)
        chains = [c for g in self.oms.hedge_chains.values() for c in g.values()]
        self.assertEqual(len(chains), 1)
        self.assertEqual(len(self.binance.submits), 2)                            # one send and one retry, no more
        self.assertIn(chains[0].state, (H.UNWINDING, H.RECONCILED, H.FAILED))
        unwinds = [o for p in self.oms.plans.values() for o in p.children if o.order_role == "UNWIND"]
        self.assertEqual([(u.venue, u.side.value, u.quantity) for u in unwinds], [("BYBIT", "SELL", Decimal("0.060"))])
        self.assertEqual(self.net_exposure(), Decimal("0"))
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))

    def test_dust_older_than_the_limit_raises_one_alarm_that_does_not_block_and_clears_at_zero(self):
        self.build(qty="1.0", policy=self.dust_policy(dust_alarm_after_s=60.0), hedge=[("fill", None)])
        self.maker_fill("0.04", 5 * S)
        self.oms.advance_time(40 * S, self.books)
        self.assertEqual(self.events_of("HEDGE_DUST_ALARM"), [])
        self.oms.advance_time(70 * S, self.books)
        self.oms.advance_time(90 * S, self.books)
        (alarm,) = self.events_of("HEDGE_DUST_ALARM")
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):
            self.assertIn(key, alarm)
        self.assertEqual((alarm["execution_blocked_reason"], alarm["balance"]), ("", "0.04"))        # it blocks nothing
        plan2, maker2 = self.second_plan("1.0")
        self.assertNotEqual(plan2.terminal_outcome, "REJECTED")                                      # quoting continues
        self.assertFalse(self.oms.risk.kill_switch)
        self.fill_plan(plan2, maker2, "0.10", 95 * S, 1)                                              # own 0.10 + dust 0.04: sent, the balance returns to 0
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        self.assertEqual(len(self.events_of("HEDGE_DUST_ALARM_CLEARED")), 1)
        self.assertEqual(len(self.events_of("HEDGE_DUST_ALARM")), 1)

    def test_a_restart_keeps_the_balance_and_the_plan_adjustments(self):
        import tempfile
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plans.sqlite"
            store = ParentPlanStore(path)
            self.ledger = Ledger()
            inst = scenario_instruments()
            self.bybit, self.binance, self.books = Venue("BYBIT", ["ack"], price="99.0"), Venue("BINANCE", [("fill", None)], price="99.0"), scenario_books()
            self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                           hedge_policy=self.dust_policy(), plan_store=store)
            opp = replace(opportunity("1.0"), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
            self.plan = self.oms.execute(opp, self.books, maker_venue="BYBIT")
            self.maker = self.plan.children[0]
            self.n = 0
            self.maker_fill("0.04", 5 * S)
            before = (self.oms.dust_balance_total(), dict(self.oms._dust_plan_adj), self.oms._dust[("BINANCE", INSTR)]["since_ns"])
            store.close()
            store2 = ParentPlanStore(path)
            binance2 = Venue("BINANCE", [("fill", None)], price="99.0")
            inst2 = scenario_instruments()
            oms2 = OMS(inst2, risk(), Ledger(), router=StrategyDirectedRouter(inst2, adapters={"BYBIT": Venue("BYBIT"), "BINANCE": binance2}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                       hedge_policy=self.dust_policy(), plan_store=store2)
            oms2._books.update(scenario_books())
            self.assertEqual((oms2.dust_balance_total(), dict(oms2._dust_plan_adj), oms2._dust[("BINANCE", INSTR)]["since_ns"]), before)
            plan = oms2.plans[self.plan.parent_id]
            self.assertEqual(plan.residual_base, Decimal("0"))
            self.assertEqual(oms2._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("0.04"))
            maker = next(o for o in plan.children if o.order_id == self.maker.order_id)
            oms2.ingest_order_update(replace(maker_update(plan, maker, 1, ExecutionEventType.PARTIAL, "0.04", 50 * MS, "again"), average_price=Decimal("100.0")))     # the same 0.04 again: nothing
            self.assertEqual((binance2.submits, oms2.dust_balance_total()), ([], Decimal("0.04")))
            oms2.ingest_order_update(replace(maker_update(plan, maker, 2, ExecutionEventType.PARTIAL, "0.10", 60 * MS, "more"), average_price=Decimal("100.0")))
            self.assertEqual([r.quantity for r in binance2.submits], [Decimal("0.100")])                # the restored balance is taken into the next hedge
            self.assertEqual(oms2.dust_balance_total(), Decimal("0"))
            store2.close()

    def test_a_dust_balance_is_in_the_account_net_exactly_once(self):
        self.build(qty="1.0", policy=self.dust_policy())
        self.maker_fill("0.04", 5 * S)
        snap = self.oms.residual_risk_snapshot()
        self.assertEqual(Decimal(snap["total_residual_base"]), abs(self.net_exposure()))            # open plan 0 + carried 0 + balance 0.04 = the ledger net
        self.assertEqual(Decimal(snap["open_residual_base"]), Decimal("0"))

    def test_off_by_default_the_same_fill_is_refused_as_before(self):
        self.build(qty="1.0")
        self.maker_fill("0.04", 5 * S)
        self.assertEqual(len(self.events_of("HEDGE_CHILD_INVALID")), 1)
        self.assertEqual((self.events_of("HEDGE_DUST_CARRIED"), self.oms.dust_on, self.oms._dust, self.oms._dust_plan_adj), ([], False, {}, {}))
        self.assertNotIn("carried_dust_base", self.oms.residual_risk_snapshot())



class DustBound(HedgeDustCarry):
    """F06 (owner 20 Nov): the AGGREGATE dust bound (hedge_faults.dust_max_notional_usdt per direction in USDT, dust_max_age_s; both ASSUMED placeholders 50 and 300 in v1_16, absent before). Netting: only
    the same instrument across venues. At the bound: new risk stops, ONE alarm DUST_BOUND_REACHED (with the alert context), the resting opening quotes are withdrawn once, what is sendable is hedged and
    the rest is reported (DUST_BOUND_UNSENT); it clears when the dust is back under every bound. Maker BUY on BYBIT at 100, the 0.04 dust = 4 USDT at the Binance mid 100."""

    def bound_policy(self, **kw):
        return self.dust_policy(**{"dust_max_notional_usdt": 50.0, "dust_max_age_s": 300.0, **kw})

    def test_off_by_default_no_bound_events_and_no_bound_block_in_the_report(self):
        self.build(qty="1.0", policy=self.dust_policy())
        self.maker_fill("0.04", 5 * S)
        self.oms.advance_time(1000 * S, self.books)
        self.assertFalse(self.oms.dust_bound_on)
        self.assertIsNone(self.oms.dust_bound)
        self.assertEqual(self.events_of("DUST_BOUND_REACHED", "DUST_BOUND_UNSENT", "DUST_BOUND_CLEARED"), [])
        self.assertNotIn("bound", self.oms.dust_report(1000 * S))

    def test_the_profile_keys_need_the_dust_carry_and_a_positive_value(self):
        from crypto_stat_arb.config import hedge_dust_fields
        self.assertEqual(hedge_dust_fields({"hedge_faults": {"dust_carry": "next_hedge", "dust_max_notional_usdt": 50, "dust_max_age_s": 300}}),
                         {"dust_carry": "next_hedge", "dust_max_notional_usdt": 50.0, "dust_max_age_s": 300.0})
        self.assertEqual(hedge_dust_fields({"hedge_faults": {"dust_carry": "next_hedge"}}), {"dust_carry": "next_hedge"})
        with self.assertRaises(ValueError):
            hedge_dust_fields({"hedge_faults": {"dust_max_notional_usdt": 50}})
        with self.assertRaises(ValueError):
            hedge_dust_fields({"hedge_faults": {"dust_carry": "next_hedge", "dust_max_age_s": 0}})

    def test_dust_older_than_the_age_bound_stops_new_risk_with_one_alarm_withdraws_the_quote_and_reports_the_unsendable_rest(self):
        self.build(qty="1.0", policy=self.bound_policy(), hedge=[("fill", None)])
        self.maker_fill("0.04", 5 * S)                                            # 0.04 x 99 = 3.96 USDT: carried; the maker remainder 0.96 still rests
        self.oms.advance_time(200 * S, self.books)
        self.assertIsNone(self.oms.dust_bound)
        self.oms.advance_time(306 * S, self.books)
        self.oms.advance_time(400 * S, self.books)
        (ev,) = self.events_of("DUST_BOUND_REACHED")
        self.assertEqual((ev["reasons"], ev["alarm"], ev["label"]), ("age", True, "ASSUMED"))
        for key in ("confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):
            self.assertIn(key, ev)
        self.assertEqual(self.oms.dust_bound["reasons"], ["age"])
        self.assertEqual(self.bybit.cancels, 1)                                   # the resting opening quote was withdrawn, once
        (unsent,) = self.events_of("DUST_BOUND_UNSENT")
        self.assertEqual((unsent["venue"], unsent["balance"]), ("BINANCE", "0.04"))  # below the Binance minimum: not sendable, reported
        self.assertEqual(self.binance.submits, [])
        rep = self.oms.dust_report(400 * S)["bound"]
        self.assertEqual((rep["episodes"], rep["quotes_withdrawn"], rep["unsent_reports"], rep["active_at_end"], rep["label"]), (1, 1, 1, True, "ASSUMED"))
        plan2, maker2 = self.second_plan("1.0")                                   # a hedge-bearing fill still takes the dust in (risk-reducing work continues)
        self.fill_plan(plan2, maker2, "0.10", 410 * S, 1)
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        self.oms.advance_time(411 * S, self.books)
        self.assertIsNone(self.oms.dust_bound)
        self.assertEqual(len(self.events_of("DUST_BOUND_CLEARED")), 1)
        self.assertEqual(len(self.events_of("DUST_BOUND_REACHED")), 1)

    def test_the_notional_cap_binds_per_direction_at_the_book_mid(self):
        self.build(qty="1.0", policy=self.bound_policy(dust_max_notional_usdt=4.0))   # test cap (the profile's 50 cannot be reached by one key: one key holds less than one minimum order)
        self.maker_fill("0.04", 5 * S)
        self.oms.advance_time(6 * S, self.books)
        (ev,) = self.events_of("DUST_BOUND_REACHED")
        self.assertEqual(ev["reasons"], "notional_long")
        self.assertEqual(Decimal(ev["long_usdt"]), Decimal("4.0"))               # 0.04 x the Binance mid 100
        self.assertEqual(Decimal(ev["short_usdt"]), Decimal("0"))

    def test_only_the_same_instrument_is_netted_across_venues_and_the_directions_are_separate(self):
        self.build(qty="1.0", policy=self.bound_policy())
        rows = self.oms._dust
        rows[("BINANCE", INSTR)] = {"exposure": Decimal("0.04"), "since_ns": 1 * S, "alarmed": False, "host": None}
        rows[("BYBIT", INSTR)] = {"exposure": Decimal("-0.03"), "since_ns": 1 * S, "alarmed": False, "host": None}
        rows[("BINANCE", "OTHER-PERP")] = {"exposure": Decimal("-0.5"), "since_ns": 1 * S, "alarmed": False, "host": None, "px": Decimal("10")}
        x = self.oms.dust_exposure_usdt(2 * S)
        self.assertEqual(x["by_instrument"][INSTR]["net_base"], "0.01")          # same instrument, two venues: netted
        self.assertEqual(x["long_usdt"], Decimal("1.000"))                         # 0.01 x mid 100
        self.assertEqual(x["short_usdt"], Decimal("5.0"))                          # the other instrument is not netted against it: 0.5 x its own price 10

    def test_the_carried_dust_is_in_the_strategy_net_exposure_and_the_ledger_position_but_not_in_the_breaker_timer_net(self):
        self.build(qty="1.0", policy=self.bound_policy())
        self.maker_fill("0.04", 5 * S)
        strategies, _, _ = self.oms.risk._exposure_values(plans=self.oms.plans, ledger=self.ledger, mark_prices={("BYBIT", INSTR): Decimal("100"), ("BINANCE", INSTR): Decimal("100")})
        (row,) = strategies.values()
        self.assertEqual(row["net"], Decimal("4.000"))                             # the strategy net check (risk, from fills) sees the unhedged 0.04
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("0.04")) # the margin engine and the A2 equity read these positions
        net_for_breaker = sum(self.ledger.positions.values(), Decimal(0)) - self.oms.dust_balance_total()
        self.assertEqual(net_for_breaker, Decimal("0"))                            # session._net_abs: the breaker's net-exposure timer is exempt (kept)
        self.assertIn("breaker", self.oms.dust_bound_report(6 * S)["counted_in"])


class DustBoundAggregate(HedgeDustCarry):
    """Phase 2 F06 change (owner 20 Nov), hedge_faults.dust_bound_rule "aggregate" (v1_17): (1) the age bound is an alarm only: one DUST_AGE_REACHED, the balance in the end-of-day report and the
    operator summary, nothing else; (2) only the aggregate notional bound stops new risk, and a quote whose hedge REDUCES the carried dust still goes out (a resting one is kept); it clears by itself, one
    event per state change; (3) every balance left at the end is an open item (venue, symbol, signed base, USDT, age), no automatic order. The default "latch" is the Phase 1 rule (DustBound above)."""

    def agg_policy(self, **kw):
        return self.dust_policy(**{"dust_max_notional_usdt": 50.0, "dust_max_age_s": 300.0, "dust_bound_rule": "aggregate", **kw})

    def test_the_rule_key_is_parsed_and_needs_the_dust_carry(self):
        from crypto_stat_arb.config import hedge_dust_fields
        self.assertEqual(hedge_dust_fields({"hedge_faults": {"dust_carry": "next_hedge", "dust_bound_rule": "aggregate"}})["dust_bound_rule"], "aggregate")
        with self.assertRaises(ValueError):
            hedge_dust_fields({"hedge_faults": {"dust_carry": "next_hedge", "dust_bound_rule": "sometimes"}})
        with self.assertRaises(ValueError):
            hedge_dust_fields({"hedge_faults": {"dust_bound_rule": "aggregate"}})
        self.assertEqual(HedgePolicy().dust_bound_rule, "latch")                    # the default: the Phase 1 rule, v1_16 unchanged

    def test_an_aged_1_usdt_balance_does_not_block_one_age_alarm_and_an_open_item_at_the_end(self):
        self.build(qty="1.0", policy=self.agg_policy(), hedge=[("fill", None)])
        self.maker_fill("0.01", 5 * S)                                            # 0.01 x 100 = 1 USDT: below the Binance minimum, carried
        self.oms.advance_time(200 * S, self.books)
        self.oms.advance_time(306 * S, self.books)
        self.oms.advance_time(900 * S, self.books)
        (age,) = self.events_of("DUST_AGE_REACHED")                               # once, not once per timer
        self.assertEqual((age["venue"], age["balance"], age["alarm"], age["label"]), ("BINANCE", "0.01", True, "ASSUMED"))
        self.assertEqual(Decimal(age["usdt"]), Decimal("1.00"))
        self.assertIsNone(self.oms.dust_bound)                                    # no stop
        self.assertEqual(self.events_of("DUST_BOUND_REACHED", "DUST_BOUND_UNSENT"), [])
        self.assertEqual(self.bybit.cancels, 0)                                   # the resting quote is not withdrawn
        rep = self.oms.dust_report(900 * S)["bound"]
        self.assertEqual((rep["rule"], rep["age_alarms"], rep["episodes"], rep["active_at_end"]), ("aggregate", 1, 0, False))
        (item,) = rep["open_items_at_end"]
        self.assertEqual((item["venue"], item["instrument_id"], item["signed_base"]), ("BINANCE", INSTR, "0.01"))
        self.assertAlmostEqual(item["age_s"], 895.0, places=3)
        self.assertEqual(Decimal(item["usdt"]), Decimal("1.00"))
        self.assertIn("no automatic order", item["action"])
        self.assertEqual(self.binance.submits, [])                                # no automatic order

    def test_above_the_bound_only_dust_reducing_quotes_pass_the_resting_reducing_quote_is_kept_and_it_clears_by_itself(self):
        self.build(qty="1.0", policy=self.agg_policy(dust_max_notional_usdt=4.0), hedge=[("fill", None)])   # test cap (one instrument holds less than one minimum order)
        self.maker_fill("0.04", 5 * S)                                            # long 0.04 x 100 = 4 USDT: at the bound
        self.oms.advance_time(6 * S, self.books)
        (ev,) = self.events_of("DUST_BOUND_REACHED")
        self.assertEqual((ev["reasons"], ev["rule"]), ("notional_long", "aggregate"))
        self.assertTrue(self.oms.dust_reduces(INSTR, Side.SELL))                  # long dust owes a SELL hedge: a maker BUY quote (hedged by a SELL) passes
        self.assertFalse(self.oms.dust_reduces(INSTR, Side.BUY))                  # a maker SELL quote is blocked
        self.assertFalse(self.oms.dust_reduces("OTHER-PERP", Side.SELL))          # only the quote's own instrument counts
        self.assertEqual(self.bybit.cancels, 0)                                   # the resting maker BUY reduces the dust: kept
        self.assertEqual(self.oms.dust_agg_stats["resting_reducing_kept"], 1)
        plan2, maker2 = self.second_plan("1.0")                                   # a dust-reducing quote's fill takes the dust in
        self.fill_plan(plan2, maker2, "0.10", 10 * S, 1)
        self.assertEqual(self.oms.dust_balance_total(), Decimal("0"))
        self.oms.advance_time(11 * S, self.books)
        self.oms.advance_time(12 * S, self.books)
        self.assertIsNone(self.oms.dust_bound)
        self.assertEqual(len(self.events_of("DUST_BOUND_REACHED")), 1)
        self.assertEqual(len(self.events_of("DUST_BOUND_CLEARED")), 1)          # one event per state change
        self.assertEqual(self.oms.dust_agg_stats["state_changes"], 2)
        self.assertEqual(self.oms.dust_report(12 * S)["bound"]["open_items_at_end"], [])

    def test_a_resting_quote_that_would_add_to_the_dust_is_withdrawn(self):
        self.build(qty="1.0", policy=self.agg_policy(dust_max_notional_usdt=4.0), hedge=[("fill", None)])
        self.oms._dust[("BINANCE", INSTR)] = {"exposure": Decimal("-0.04"), "since_ns": 1 * S, "alarmed": False, "host": None}   # SHORT dust: owes a BUY hedge; the resting maker BUY is hedged by a SELL
        self.oms.advance_time(2 * S, self.books)
        (ev,) = self.events_of("DUST_BOUND_REACHED")
        self.assertEqual(ev["reasons"], "notional_short")
        self.assertEqual(self.bybit.cancels, 1)


class _CancelInFlightBybit(Venue):
    """Acks a submit; a CANCEL stays in flight (no answer): the race a late fill report comes through."""

    def handle(self, req, book):
        from crypto_stat_arb.execution import OrderAction
        if req.action == OrderAction.CANCEL:
            self.cancels += 1
            return ()
        return super().handle(req, book)


class LateFillAfterKill(Scenario):
    """F06 c (owner 20 Nov): a maker fill reported after a kill still gets its hedge within the hedge deadline. Where: the A2 / A5 kills call activate_kill_switch(keep_risk_reducing=True), which cancels the
    quote but leaves the plan open (oms.activate_kill_switch); a late maker fill then runs the ordinary _hedge_for_maker_fill, and the hedge is dispatched as RISK-REDUCING, which the kill switch lets through
    (LEGGING_CONTROL_OVERRIDE GLOBAL:kill_switch in _record_legging_control_override). The default kill (manual, hedge unknown, liquidation) is checked too and its result is on record here."""

    def build(self, *a, **k):
        super().build(*a, **k)
        quiet = _CancelInFlightBybit("BYBIT", [], price="99.0")
        self.oms.router.adapters["BYBIT"] = quiet                                  # the kill's cancel stays in flight: the fill that raced it is reported after the kill
        self.bybit = quiet
        return self

    def kill(self, ts, keep=True):
        kw = {"keep_risk_reducing": True, "source": "LIMIT_DAILY_LOSS_STOP"} if keep else {}
        self.oms.activate_kill_switch(reason="daily loss stop" if keep else "manual", now_ns=ts, operator_id="session-limits" if keep else "op", **kw)

    def hedges(self, plan=None):
        return [o for o in (plan or self.plan).children if o.order_role == "HEDGE"]

    def test_kill_then_filled_the_whole_late_fill_is_hedged_at_once(self):
        self.build(hedge=[("fill", None)], qty="1.0")
        self.kill(4 * S)
        self.assertEqual(self.bybit.cancels, 1)                                    # the quote was cancelled by the kill
        self.maker_fill("1.0", 5 * S, ExecutionEventType.FILLED)                   # ... but it had filled before the cancel landed: the report comes late
        (h,) = self.hedges()
        self.assertEqual((h.side.value, h.filled_quantity), ("SELL", Decimal("1.0")))
        self.assertEqual(self.binance.submits[0].quantity, Decimal("1.0"))
        self.assertTrue(any("GLOBAL:kill_switch" in e.get("controls", []) for e in self.ledger.events if e["event_type"] == "LEGGING_CONTROL_OVERRIDE"))
        self.assertEqual(sum(self.ledger.positions.values(), Decimal(0)), Decimal("0"))
        self.assertTrue(self.oms.risk.kill_switch)

    def test_kill_then_partial_the_partial_is_hedged(self):
        self.build(hedge=[("fill", None)], qty="1.0")
        self.kill(4 * S)
        self.maker_fill("0.4", 5 * S, ExecutionEventType.PARTIAL)
        (h,) = self.hedges()
        self.assertEqual(h.filled_quantity, Decimal("0.4"))
        self.assertEqual(sum(self.ledger.positions.values(), Decimal(0)), Decimal("0"))

    def test_kill_restart_then_late_fill_is_hedged_after_the_restart(self):
        import tempfile
        from crypto_stat_arb.plan_store import ParentPlanStore
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "plans.sqlite"
            store = ParentPlanStore(path)
            self.ledger = Ledger()
            inst = scenario_instruments()
            self.bybit, self.binance, self.books = _CancelInFlightBybit("BYBIT", ["ack"], price="99.0"), Venue("BINANCE", [], price="99.0"), scenario_books()
            self.oms = OMS(inst, risk(), self.ledger, router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store)
            opp = replace(opportunity("1.0"), buy_venue="BYBIT", sell_venue="BINANCE", buy_price=Decimal("100.0"), sell_price=Decimal("99.0"))
            self.plan = self.oms.execute(opp, self.books, maker_venue="BYBIT")
            self.maker = self.plan.children[0]
            self.kill(4 * S)
            store.close()
            store2 = ParentPlanStore(path)
            binance2 = Venue("BINANCE", [("fill", None)], price="99.0")
            inst2 = scenario_instruments()
            ledger2 = Ledger()
            oms2 = OMS(inst2, risk(), ledger2, router=StrategyDirectedRouter(inst2, adapters={"BYBIT": Venue("BYBIT"), "BINANCE": binance2}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED, plan_store=store2)
            oms2._books.update(scenario_books())
            oms2.risk.activate_kill_switch(now_ns=5 * S, reason="daily loss stop (latched across the restart)", source="LIMIT_DAILY_LOSS_STOP", ledger=ledger2)
            plan = oms2.plans[self.plan.parent_id]
            maker = next(o for o in plan.children if o.order_id == self.maker.order_id)
            oms2.ingest_order_update(replace(maker_update(plan, maker, 1, ExecutionEventType.FILLED, "1.0", 6 * S), average_price=Decimal("100.0")))
            self.assertEqual([r.quantity for r in binance2.submits], [Decimal("1.0")])
            self.assertEqual(sum(ledger2.positions.values(), Decimal(0)), Decimal("0"))
            store2.close()

    def out_of_order(self, policy):
        """The cancel is CONFIRMED with nothing filled (Bybit: the order-state query was not visible yet, so the transport says CANCELLED with no fill), the plan closes, and the fill is reported after."""
        Scenario.build(self, hedge=[("fill", None)], qty="1.0", policy=policy)          # the instant-cancel venue
        self.kill(4 * S)
        self.assertEqual(self.plan.state.value, "CLOSED")

    def test_out_of_order_off_by_default_the_late_fill_on_the_closed_plan_is_refused_and_raised_as_before(self):
        self.out_of_order(None)
        with self.assertRaises(ValueError):
            self.maker_fill("1.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual(len([e for e in self.ledger.events if e["event_type"] == "CLOSED_PLAN_UPDATE_REJECTED"]), 1)

    def test_out_of_order_with_reopen_the_late_fill_is_booked_the_plan_reopens_and_it_is_hedged_once(self):
        self.out_of_order(HedgePolicy(late_fill_after_close="reopen"))
        self.maker_fill("1.0", 5 * S, ExecutionEventType.FILLED)
        (ev,) = [e for e in self.ledger.events if e["event_type"] == "LATE_FILL_AFTER_CLOSE"]
        self.assertEqual((ev["filled_before"], ev["cumulative_after"], ev["late_quantity"], ev["alarm"]), ("0", "1.0", "1.0", True))
        (h,) = self.hedges()
        self.assertEqual((h.side.value, h.filled_quantity), ("SELL", Decimal("1.0")))
        self.assertEqual(sum(self.ledger.positions.values(), Decimal(0)), Decimal("0"))
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("1.0"))        # booked once
        self.maker_fill("1.0", 6 * S, ExecutionEventType.FILLED)                          # the same report again: a duplicate, nothing new
        self.assertEqual(len(self.hedges()), 1)
        self.assertEqual(self.ledger.positions[("BYBIT", INSTR)], Decimal("1.0"))
        self.assertEqual(self.oms.realism_counters["late_fill_after_close"], 1)

    def test_out_of_order_partial_then_more_after_the_close_hedges_only_the_new_part(self):
        Scenario.build(self, hedge=[("fill", None), ("fill", None)], qty="1.0", policy=HedgePolicy(late_fill_after_close="reopen"))
        self.maker_fill("0.4", 3 * S, ExecutionEventType.PARTIAL)
        self.kill(4 * S)                                                                   # cancel confirmed at once with the 0.4 booked: the plan closes once its hedge is done
        self.oms.advance_time(5 * S, self.books)
        self.assertEqual(self.plan.state.value, "CLOSED")
        self.maker_fill("0.7", 6 * S, ExecutionEventType.FILLED)                           # the venue had filled 0.3 more before the cancel
        self.assertEqual(self.oms.realism_counters["late_fill_after_close"], 1)
        self.assertEqual(sorted(h.filled_quantity for h in self.hedges()), [Decimal("0.3"), Decimal("0.4")])
        self.assertEqual(sum(self.ledger.positions.values(), Decimal(0)), Decimal("0"))

    def test_the_default_kill_finalises_the_plan_and_what_a_late_fill_then_gets_is_on_record(self):
        self.build(hedge=[("fill", None)], qty="1.0")
        self.kill(4 * S, keep=False)
        self.maker_fill("1.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(30 * S, self.books)
        self.assertEqual(sum(self.ledger.positions.values(), Decimal(0)), Decimal("0"))    # the late fill is closed (a hedge or a risk-reducing unwind), never left open

class HeldHedgeTimerConverges(Scenario):
    """Found by case 2i on v1_10 (16 Nov): a hedge held on a book that is not valid is escalated by the residual age (5 s). The timer for it was taken as int((opened + age) * 1e9) + 1 ns, but the breach test works in float
    seconds, and at today's epoch one float step is about 240 ns: the timer could land just BEFORE the breach, so advance_time never converged ('EMS timers did not converge'). The timer now lands where the test is true."""

    def test_the_age_timer_of_a_held_hedge_lands_where_the_breach_test_is_true(self):
        from crypto_stat_arb.models import BookState
        t0 = 1793271751938324225                                  # the opening time that failed in the 2i replay (float seconds 1793271751.9383242)
        self.build(hedge=[("fill", None)], qty="1.0")
        self.oms._books[("BINANCE", INSTR)].state = BookState.STALE      # the hedge book is not valid: the hedge is held
        self.maker_fill("0.5", t0)
        (chain,) = self.oms.hedge_chains[self.plan.parent_id].values()
        self.assertEqual(chain.state, H.HEDGE_PENDING)
        due = [t for t in self.oms._hedge_timer_candidates()]
        self.assertTrue(due and all(t / 1e9 - chain.opened_ts > chain.max_residual_age_s for t in due))
        self.oms.advance_time(t0 + 7 * S)                           # converges (used to raise) and the residual age escalated the chain
        self.assertNotEqual(chain.state, H.HEDGE_PENDING)


def _v118_residual(**kw):
    """v1_18's residual values read through the profile loader on 30 Nov (max_residual_age 5 s, kill_after 30 s, BINANCE then BYBIT, 3 unwind attempts); the bound 0.002 because the scenario
    instrument's lot is 0.001 (v1_18: 0.01 SOL). From the option2_tier1_holes_30nov draft test_draft_b06_h04.py."""
    from crypto_stat_arb.execution import ResidualPolicy
    return ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, kill_after_ns=30 * S, hedge_venue_priority=("BINANCE", "BYBIT"), max_unwind_attempts=3, **kw)


class H04EveryUnwindVenueDown(Scenario):
    """Owner 30 Nov (option2_tier1_holes_30nov PART3_PLAN, H04 case B): a held hedge, and EVERY unwind venue untradable. Today an unwind venue that is skipped never consumes an attempt, so the
    unwind-exhausted alarm never fires and the exposure stays open with only the kill switch 30 s into the breach. R1 and R2 approved (R3, a blind reduce-only order, NOT approved), built
    2 Dec behind oms.residual.unwind_no_venue_alarm, OFF:
      R1  when every unwind venue has been untradable for longer than max_residual_age, a persistent UNWIND_NO_VENUE_ALARM, once per episode, held in unwind_exhausted_alarms (so it blocks new
          risk and the operator reset path applies) and fed to the breaker's failed-unwind rule (owner);
      R2  at kill_after the kill switch trips (exists) plus R1, and EXPOSURE_OPEN_NOT_FLATTENED states the confirmed and the possible exposure.
    Fill at 5 s; residual deadline 10 s (unwinding from there); R1 at 15 s; kill at 40 s (30 s after the breach at 10 s)."""

    def down(self, switch):
        self.build(hedge=[("fill", None)], residual=_v118_residual(unwind_no_venue_alarm=switch) if switch is not None else _v118_residual())
        self.bybit.script = [("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.books[("BYBIT", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        return self

    def events(self, kind):
        return [e for e in self.ledger.events if e["event_type"] == kind]

    def test_switch_off_is_todays_behaviour(self):
        """The 30 Nov draft (characterisation), kept as the switch-off test: no order, the exposure stays open, no attempt counted, no alarm, the kill switch 30 s after the breach."""
        for switch in (None, False):
            self.down(switch)
            self.oms.advance_time(int(9.9 * S))
            self.assertEqual((self.chain.state, len(self.plan.children)), (H.HEDGE_PENDING, 1))
            self.oms.advance_time(int(10.1 * S))
            self.assertEqual(self.chain.state, H.UNWINDING)
            self.assertEqual([e["venue"] for e in self.events("UNWIND_VENUE_SKIPPED")], ["BINANCE", "BYBIT"])
            for t in (20, 39):
                self.oms.advance_time(t * S)
                self.assertFalse(self.oms.risk.kill_switch)
            self.oms.advance_time(41 * S)
            self.assertTrue(self.oms.risk.kill_switch)
            self.assertTrue(self.events("RESIDUAL_BREACH_KILL_ESCALATION"))
            self.oms.advance_time(300 * S)
            self.assertEqual(self.unwinds(), [])
            self.assertEqual(self.plan.unwind_attempts, 0)
            self.assertNotIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)
            self.assertEqual((self.events("UNWIND_NO_VENUE_ALARM"), self.events("EXPOSURE_OPEN_NOT_FLATTENED")), ([], []))
            self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (2.0, 0.0))

    def test_r1_the_alarm_after_max_residual_age_with_no_unwind_venue(self):
        self.down(True)
        self.oms.advance_time(int(14.9 * S))
        self.assertEqual(self.events("UNWIND_NO_VENUE_ALARM"), [])                                   # untradable since the unwind began at 10 s: not yet 5 s
        self.oms.advance_time(int(15.1 * S))
        (alarm,) = self.events("UNWIND_NO_VENUE_ALARM")
        self.assertEqual(alarm["parent_id"], self.plan.parent_id)
        self.assertEqual(Decimal(alarm["confirmed_exposure_base"]), Decimal("2.0"))                   # the maker fill, unhedged
        self.assertEqual(Decimal(alarm["possible_exposure_base"]), Decimal("0"))                      # no order is out
        self.assertEqual(alarm["venues"], {"BINANCE": "book_not_tradable", "BYBIT": "book_not_tradable"})
        self.assertAlmostEqual(alarm["seconds_since_exposure"], 10.1, places=6)                      # since the maker fill at 5 s
        self.assertAlmostEqual(alarm["seconds_without_unwind_venue"], 5.1, places=6)
        self.assertIn("confirmed_exposure_usdt", alarm)                                               # at the last mark of a book with both sides, or None (stated) when there is none
        self.assertIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)                         # persistent: it blocks new risk like the unwind-exhausted alarm
        self.assertEqual(self.oms.unwind_exhausted_alarms[self.plan.parent_id]["alarm"], "UNWIND_NO_VENUE_ALARM")
        self.assertEqual(self.oms.alert_context(16 * S)["execution_blocked_reason"], "unwind_exhausted_alarm")
        self.oms.advance_time(30 * S)
        self.assertEqual(len(self.events("UNWIND_NO_VENUE_ALARM")), 1)                                # once
        self.assertEqual(self.oms.realism_counters.get("unwind_no_venue_alarms"), 1)
        self.assertEqual(self.oms.reset_unwind_exhausted_alarm(31 * S, operator="ops"), [self.plan.parent_id])     # the existing operator reset path
        self.oms.advance_time(35 * S)
        self.assertEqual(len(self.events("UNWIND_NO_VENUE_ALARM")), 1)                                # not raised again in the same episode after the reset

    def test_r2_at_kill_after_the_report_says_exposure_open_not_flattened(self):
        self.down(True)
        self.oms.advance_time(39 * S)
        self.assertEqual(self.events("EXPOSURE_OPEN_NOT_FLATTENED"), [])
        self.oms.advance_time(41 * S)
        self.assertTrue(self.oms.risk.kill_switch)
        (rep,) = self.events("EXPOSURE_OPEN_NOT_FLATTENED")
        self.assertEqual((Decimal(rep["confirmed_exposure_base"]), Decimal(rep["possible_exposure_base"])), (Decimal("2.0"), Decimal("0")))
        self.assertEqual(rep["statement"], "exposure open, not flattened")
        self.assertEqual(self.oms.exposure_open_not_flattened[self.plan.parent_id]["statement"], "exposure open, not flattened")
        self.oms.advance_time(100 * S)
        self.assertEqual(len(self.events("EXPOSURE_OPEN_NOT_FLATTENED")), 1)
        self.assertEqual(self.unwinds(), [])                                                        # R3 (a blind order) is NOT built: still no order

    def test_r2_the_kill_raises_r1_with_it_when_r1_is_not_yet_due(self):
        """R2 = the kill switch PLUS R1: with kill_after 2 s the kill (12 s, 2 s after the breach at 10 s) comes before R1's own 5 s (15 s); R1 is raised with the kill, and the statement follows."""
        from dataclasses import replace as dc_replace
        self.build(hedge=[("fill", None)], residual=dc_replace(_v118_residual(unwind_no_venue_alarm=True), kill_after_ns=2 * S))
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.books[("BYBIT", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.oms.advance_time(int(11.9 * S))
        self.assertEqual((self.oms.risk.kill_switch, self.events("UNWIND_NO_VENUE_ALARM")), (False, []))
        self.oms.advance_time(int(12.1 * S))
        self.assertTrue(self.oms.risk.kill_switch)
        (alarm,) = self.events("UNWIND_NO_VENUE_ALARM")
        self.assertEqual(alarm["raised_by"], "kill_switch")
        self.assertEqual(len(self.events("EXPOSURE_OPEN_NOT_FLATTENED")), 1)
        self.oms.advance_time(20 * S)
        self.assertEqual(len(self.events("UNWIND_NO_VENUE_ALARM")), 1)

    def test_a_venue_coming_back_closes_the_exposure_and_ends_the_episode(self):
        from test_fill_triggered import book_at
        self.down(True)
        self.oms.advance_time(20 * S)
        self.assertEqual(len(self.events("UNWIND_NO_VENUE_ALARM")), 1)
        self.oms._books[("BYBIT", INSTR)] = book_at("BYBIT", "99.0", "101.0", 59 * S)
        self.oms.on_book_update("BYBIT", INSTR, 60 * S)
        self.oms.advance_time(60 * S)
        self.assertEqual([(o.venue, o.filled_quantity) for o in self.unwinds()], [("BYBIT", Decimal("2.0"))])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))
        self.assertIn(self.plan.parent_id, self.oms.unwind_exhausted_alarms)                         # the alarm stays until an operator resets it (persistent), though flat now


class UnwindNoVenueAlarmConfig(unittest.TestCase):
    """The switch reaches the OMS from a profile (oms.unwind_no_venue_alarm -> oms.residual.unwind_no_venue_alarm -> ResidualPolicy), absent = off and absent from the raw config (identity)."""

    def test_the_profile_key_reaches_the_policy_and_is_off_when_absent(self):
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.execution import ResidualPolicy
        self.assertFalse(ResidualPolicy(max_residual_base=Decimal("1"), max_residual_age_ns=1).unwind_no_venue_alarm)
        from new_backtest.profiles import load_profile
        from new_backtest.session_replay import SessionReplay  # noqa: F401  (the replay's own path builds the raw config)
        from crypto_stat_arb.config import raw_config_from_profile
        prof = load_profile("perp_perp_maker_taker_v1_18")
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        raw, _ = raw_config_from_profile(prof, **kw)
        self.assertNotIn("unwind_no_venue_alarm", raw["oms"]["residual"])                              # v1_18: absent, so the raw config is unchanged
        self.assertFalse(config_from_raw(raw)[0].residual_policy.unwind_no_venue_alarm)
        on = dict(prof, oms={**(prof.get("oms") or {}), "unwind_no_venue_alarm": True})
        raw, _ = raw_config_from_profile(on, **kw)
        self.assertIs(raw["oms"]["residual"]["unwind_no_venue_alarm"], True)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.unwind_no_venue_alarm)

    def test_unwind_maker_venue_first_reaches_the_policy_and_is_off_when_absent(self):
        """REMAINING ORDER 4 Dec, Part 1.1: oms.unwind_maker_venue_first -> oms.residual.unwind_maker_venue_first -> ResidualPolicy; absent in v1_18 and v1_19 (identity); v1_20 sets it (owner 6 Dec, "Yes, add both"), v1_21 and v1_22 already did."""
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_19"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            self.assertNotIn("unwind_maker_venue_first", raw["oms"]["residual"], name)
            self.assertFalse(config_from_raw(raw)[0].residual_policy.unwind_maker_venue_first)
        prof = load_profile("perp_perp_maker_taker_v1_19")
        raw, _ = raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), "unwind_maker_venue_first": True}), **kw)
        self.assertIs(raw["oms"]["residual"]["unwind_maker_venue_first"], True)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.unwind_maker_venue_first)
        for name in ("perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            self.assertIs(raw["oms"]["residual"]["unwind_maker_venue_first"], True, name)
            self.assertTrue(config_from_raw(raw)[0].residual_policy.unwind_maker_venue_first, name)


class UnwindLeavesAClosableRemainder(Scenario):
    """Step 8b finding (30 Oct w2, enforce) and the owner's option (a), 7 Dec 2026 ("Round unwinds (a)"): switch residual_policy.unwind_leave_closable (oms.unwind_leave_closable, absent = off).
    The 30 Oct case in miniature: maker venue BYBIT with a lot of 0.1, hedge venue BINANCE with a lot of 0.01, both with a 5 USDT minimum at a 99.0 bid (so BINANCE closes 0.06 or more).
    A maker fill of 1.0 is hedged 0.68 (IOC part fill), leaving 0.32. Maker venue first: BYBIT unwinds 0.3 and leaves 0.02 = 1.98 USDT, below every venue's minimum (the off arm).
    With the switch on, BYBIT unwinds one lot less (0.2) and the 0.12 left is closed on BINANCE."""

    def lots(self, on, partial="0.68"):
        import test_core_hedge_scenarios as me
        from crypto_stat_arb.execution import ResidualPolicy
        from crypto_stat_arb.instruments import InstrumentMaster
        from crypto_stat_arb.models import Instrument
        real = me.scenario_instruments
        rows = {"BYBIT": ("-0.5", "5.5", "0.1"), "BINANCE": ("2.0", "5.0", "0.01")}
        me.scenario_instruments = lambda: InstrumentMaster([Instrument(instrument_id=INSTR, venue=v, symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.10"),
                                                                       quantity_step=Decimal(rows[v][2]), min_quantity=Decimal(rows[v][2]), min_notional=Decimal("5"),
                                                                       maker_fee_bps=Decimal(rows[v][0]), taker_fee_bps=Decimal(rows[v][1])) for v in ("BINANCE", "BYBIT")])
        try:
            self.build(hedge=[("ioc_partial", partial)], qty="1.0",
                       residual=ResidualPolicy(max_residual_base=Decimal("0.005"), max_residual_age_ns=5 * S, hold_new_risk_on_breach=True, kill_after_ns=30 * S,
                                               unwind_maker_venue_first=True, unwind_leave_closable=on))
        finally:
            me.scenario_instruments = real
        self.maker_fill("1.0", 5 * S, ExecutionEventType.FILLED)
        for t in (6, 7, 20, 45):
            self.oms.advance_time(t * S, self.books)

    def unwound(self):
        return [(o.venue, o.side.value, float(o.filled_quantity)) for o in self.unwinds() if o.filled_quantity > 0]

    def events(self, kind):
        return [e for e in self.ledger.events if e["event_type"] == kind]

    def test_off_the_remainder_is_below_every_minimum_and_the_kill_switch_follows(self):
        self.lots(False)
        self.assertEqual(self.unwound(), [("BYBIT", "SELL", 0.3)])
        self.assertAlmostEqual(self.position("BYBIT") + self.position("BINANCE"), 0.02)
        self.assertIn("residual_below_venue_minimum", {e["reason"] for e in self.events("UNWIND_VENUE_SKIPPED")})
        self.assertEqual(self.events("UNWIND_ROUNDED_TO_CLOSABLE"), [])
        self.assertTrue(self.oms.risk.kill_switch)

    def test_on_the_maker_venue_leaves_a_closable_remainder_and_the_hedge_venue_closes_it(self):
        self.lots(True)
        self.assertEqual(self.unwound(), [("BYBIT", "SELL", 0.2), ("BINANCE", "SELL", 0.12)])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.8, -0.8))
        (r,) = self.events("UNWIND_ROUNDED_TO_CLOSABLE")
        self.assertEqual(tuple(str(r[k]) for k in ("venue", "rounded_quantity", "quantity", "remainder", "closable_on")), ("BYBIT", "0.3", "0.2", "0.12", "BINANCE"))
        self.assertIn("remainder_not_closable", {e["reason"] for e in self.events("UNWIND_VENUE_SKIPPED")})   # second pass: 0.12 on BYBIT would be 0.1 + 0.02 left: nothing sent there
        self.assertFalse(self.oms.risk.kill_switch)

    def test_on_a_remainder_that_is_already_closable_is_unchanged(self):
        self.lots(True, partial="0.63")                                    # 0.37 left: BYBIT 0.3, then 0.07 = 6.93 USDT on BINANCE, as with the switch off
        self.assertEqual(self.unwound(), [("BYBIT", "SELL", 0.3), ("BINANCE", "SELL", 0.07)])
        self.assertEqual(self.events("UNWIND_ROUNDED_TO_CLOSABLE"), [])
        self.assertNotIn("remainder_not_closable", {e.get("reason") for e in self.events("UNWIND_VENUE_SKIPPED")})
        self.assertFalse(self.oms.risk.kill_switch)

    def test_the_key_reaches_the_policy_and_only_v1_20_sets_it(self):
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from crypto_stat_arb.config_schema import unknown_keys
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            self.assertNotIn("unwind_leave_closable", raw["oms"]["residual"], name)
            self.assertFalse(config_from_raw(raw)[0].residual_policy.unwind_leave_closable)
        raw, _ = raw_config_from_profile(load_profile("perp_perp_maker_taker_v1_20"), **kw)   # owner 9 Dec ("yes turn both switches on in v1_20"): v1_20 sets both
        self.assertIs(raw["oms"]["residual"]["unwind_leave_closable"], True)
        self.assertIs(raw["oms"]["residual"]["events_on_change"], True)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.unwind_leave_closable)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.events_on_change)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        raw, _ = raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), "unwind_leave_closable": True}), **kw)
        self.assertEqual([k for k in unknown_keys(raw) if "unwind_leave_closable" in k], [])
        self.assertIs(raw["oms"]["residual"]["unwind_leave_closable"], True)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.unwind_leave_closable)


class Step1eHedgeClockFromTheVenueExecutionTime(Scenario):
    """Build instructions of 7 Dec, Step 1e (the 7 Dec code-gap review: the hedge clock started at local receipt). With oms.hedge_clock_venue_time the chain's deadline clock and the plan's
    residual clock start at the venue's execution time of the maker fill when the update carries one earlier than its receipt, else at local receipt; the HEDGE_CHAIN_OPENED row says which."""

    def _fill(self, on, event_s, observed_s):
        from crypto_stat_arb.execution import ResidualPolicy
        self.build(hedge=["ack"], residual=ResidualPolicy(max_residual_base=risk().limits.max_residual_base, max_residual_age_ns=5 * S, clock_from_venue_time=on))
        u = maker_update(self.plan, self.maker, 1, ExecutionEventType.FILLED, "2.0", int(event_s * S))
        self.oms.ingest_order_update(replace(u, average_price=Decimal("100.0"), observed_ts_ns=int(observed_s * S)))
        return next(e for e in self.ledger.events if e["event_type"] == "HEDGE_CHAIN_OPENED")

    def test_on_the_clocks_start_at_the_venue_execution_time_and_the_record_says_so(self):
        row = self._fill(True, 5.0, 5.2)                                              # executed at 5.0 s, heard at 5.2 s: a 0.2 s notification delay
        self.assertAlmostEqual(self.chain.opened_ts, 5.0)
        self.assertEqual(self.plan.residual_since_ts_ns, 5 * S)
        self.assertEqual((row["clock_basis"], row["clock_start_ts_ns"], row["notification_delay_ns"]), ("venue_execution_time", 5 * S, int(0.2 * S)))
        self.assertTrue(self.chain.residual_age_breached(10.1))                       # 10.1 - 5.0 = 5.1 s > the 5 s limit
        self.assertFalse(self.chain.residual_age_breached(9.9))

    def test_off_the_clocks_start_at_local_receipt_as_before_and_the_row_is_unchanged(self):
        row = self._fill(False, 5.0, 5.2)
        self.assertAlmostEqual(self.chain.opened_ts, 5.2)
        self.assertEqual(self.plan.residual_since_ts_ns, int(5.2 * S))
        self.assertFalse(self.chain.residual_age_breached(10.1))                      # 10.1 - 5.2 = 4.9 s: the same hedge is not yet late on the old clock
        self.assertFalse({"clock_basis", "clock_start_ts_ns", "notification_delay_ns"} & set(row))

    def test_on_a_fill_with_no_earlier_venue_time_starts_at_local_receipt_and_says_so(self):
        row = self._fill(True, 5.2, 5.2)                                              # the update carries no venue time of its own (event time = receipt)
        self.assertAlmostEqual(self.chain.opened_ts, 5.2)
        self.assertEqual((row["clock_basis"], row["clock_start_ts_ns"], row["notification_delay_ns"]), ("local_receipt", int(5.2 * S), 0))
        row = self._fill(True, 6.0, 5.2)                                              # a venue time AFTER the receipt (clock offset) is not used
        self.assertEqual((row["clock_basis"], self.plan.residual_since_ts_ns), ("local_receipt", int(5.2 * S)))

    def test_the_switch_reaches_the_policy_and_is_off_in_every_profile(self):
        from crypto_stat_arb.config import config_from_raw, raw_config_from_profile
        from new_backtest.profiles import load_profile
        kw = dict(pair="SOLUSDT", venues=("bybit", "binance"), ticks={"bybit": 0.01, "binance": 0.01}, quantity_steps={"bybit": 0.1, "binance": 0.01}, size_base=1.0, seed=7)
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            raw, _ = raw_config_from_profile(load_profile(name), **kw)
            self.assertNotIn("clock_from_venue_time", raw["oms"]["residual"], name)
            self.assertFalse(config_from_raw(raw)[0].residual_policy.clock_from_venue_time)
        prof = load_profile("perp_perp_maker_taker_v1_20")
        raw, _ = raw_config_from_profile(dict(prof, oms={**(prof.get("oms") or {}), "hedge_clock_venue_time": True}), **kw)
        self.assertIs(raw["oms"]["residual"]["clock_from_venue_time"], True)
        self.assertTrue(config_from_raw(raw)[0].residual_policy.clock_from_venue_time)


class Step3FullBookCostRecord(Scenario):
    """Build instructions of 7 Dec, Steps 3b to 3d. With execution.hedge.full_book_cost record every hedge chain writes one HEDGE_CHAIN_BOOK_COST row: the walk of the hedge size over every venue's
    book but the maker's (split_taker), inside each venue's cap, read from the book the hedge decision reads (net of our own takes). Record only. The maker buys 2.0 on BYBIT, so the hedge SELLS 2.0
    and consumes bids; the planned hedge price 99.0 is the cap (no touch_slack rule in this policy). Fees: BINANCE taker 5.0 bps, OKX taker 2.0 bps (set here). OKX lot 1, BINANCE lot 0.001."""

    BIN = (("99.5", "0.8"), ("99.2", "0.5"), ("98.9", "5"))            # the 98.9 level is below the 99.0 cap: never counted

    def _book(self, venue, bids, asks=(("101.0", "5"),), ts_ns=1):
        from crypto_stat_arb.models import MarketEvent
        from crypto_stat_arb.orderbook import OrderBook
        b = OrderBook(venue, INSTR)
        b.apply(MarketEvent.from_dict({"event_type": "BOOK_SNAPSHOT", "venue": venue, "instrument_id": INSTR, "exchange_ts_ns": ts_ns, "receive_ts_ns": ts_ns, "sequence": 1,
                                       "bids": [list(x) for x in bids], "asks": [list(x) for x in asks]}))
        return b

    def _row(self, *, on=True, books=None, policy=None, gap=None, net=None, reasons=None, pre=None):
        from crypto_stat_arb.instruments import InstrumentMaster
        from crypto_stat_arb.models import Instrument
        self.build(hedge=["ack"], policy=HedgePolicy(**({"full_book_cost": "record"} if on else {}), **(policy or {})))
        base = scenario_instruments()
        okx = Instrument(instrument_id=INSTR, venue="OKX", symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.10"), quantity_step=Decimal("1"), min_quantity=Decimal("1"),
                         min_notional=Decimal("5"), maker_fee_bps=Decimal("2.0"), taker_fee_bps=Decimal("2.0"))
        self.oms.instruments = InstrumentMaster([base.get("BINANCE", INSTR), base.get("BYBIT", INSTR), okx])
        for venue, book in (books or {}).items():
            self.oms._books[(venue, INSTR)] = book
        if gap is not None:
            self.oms.depth_gap_of = lambda venue, side, now_s, books_: gap.get((venue, side))
        if net is not None:
            self.oms.net_book = net
        if reasons is not None:                                   # Step 7c: the session's hook (the hedge-role eligibility of each venue), faked
            self.oms.hedge_venue_reasons = lambda side, qty, now_ns: reasons
        if pre is not None:                                       # Step 5c (8 Dec): anything the test sets up on the OMS before the maker fill
            pre(self.oms)
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        rows = [e for e in self.ledger.events if e["event_type"] == "HEDGE_CHAIN_BOOK_COST"]
        return rows[0] if rows else None

    def test_three_venues_with_different_fees_and_lots_reconcile_by_hand(self):
        row = self._row(books={"BINANCE": self._book("BINANCE", self.BIN), "OKX": self._book("OKX", (("99.6", "0.4"), ("99.3", "1.0"), ("99.0", "3")))})
        # after fee (a sell receives price x (1 - fee)): OKX 99.6 -> 99.58008, BINANCE 99.5 -> 99.45025, OKX 99.3 -> 99.28014, BINANCE 99.2 -> 99.1504. Best first:
        # OKX 0.4 @ 99.6, BINANCE 0.8 @ 99.5, OKX 0.8 of 1.0 @ 99.3 = 2.0
        self.assertEqual((row["side"], row["quantity"], row["venues"], row["refused_venues"], row["refusal"]), ("SELL", "2.0", ["BINANCE", "OKX"], {}, ""))
        self.assertEqual(row["cap"], {"BINANCE": "99.0", "OKX": "99.0"})
        self.assertAlmostEqual(row["displayed_inside_cap"]["BINANCE"], 1.3)                # 0.8 + 0.5
        self.assertAlmostEqual(row["displayed_inside_cap"]["OKX"], 4.4)                    # 0.4 + 1.0 + 3
        self.assertAlmostEqual(row["expected_quantity"], 2.0)
        self.assertAlmostEqual(row["remainder"], 0.0)
        self.assertAlmostEqual(row["far_touch"], 99.6)
        okx, binance = row["per_venue"]["OKX"], row["per_venue"]["BINANCE"]
        self.assertAlmostEqual(okx["quantity"], 1.2)
        self.assertAlmostEqual(okx["average_price"], 99.4)                                 # (0.4 x 99.6 + 0.8 x 99.3) / 1.2 = 119.28 / 1.2
        self.assertAlmostEqual(okx["fee"], 0.023856)                                       # 119.28 x 2 bps
        self.assertAlmostEqual(binance["quantity"], 0.8)
        self.assertAlmostEqual(binance["average_price"], 99.5)
        self.assertAlmostEqual(binance["fee"], 0.0398)                                     # 79.6 x 5 bps
        self.assertAlmostEqual(row["average_price_after_fee"], 99.408172)                  # (119.28 - 0.023856 + 79.6 - 0.0398) / 2.0
        self.assertEqual([(v, p, round(q, 9)) for v, p, _, q in row["levels_consumed"]], [("OKX", 99.6, 0.4), ("BINANCE", 99.5, 0.8), ("OKX", 99.3, 0.8)])
        self.assertEqual(({v: Decimal(q) for v, q in row["quantity_on_lot"].items()}, Decimal(row["remainder_on_lot"])), ({"BINANCE": Decimal("0.8"), "OKX": Decimal("1")}, Decimal("0.2")))      # OKX 1.2 floors to its lot of 1: 0.2 cannot be sent there
        for venue, got in row["per_venue"].items():                                        # no venue is asked for more than it shows inside the cap
            self.assertLessEqual(got["quantity"], row["displayed_inside_cap"][venue] + 1e-9)

    def test_a_book_that_cannot_fill_inside_the_cap_is_a_refusal_with_the_remainder(self):
        row = self._row(books={"BINANCE": self._book("BINANCE", self.BIN)})
        self.assertEqual((row["venues"], row["refusal"]), (["BINANCE"], "DEPTH_SHORT"))    # two venues: only BINANCE is walked (the maker venue is never the hedge venue)
        self.assertAlmostEqual(row["expected_quantity"], 1.3)
        self.assertAlmostEqual(row["remainder"], 0.7)
        self.assertAlmostEqual(row["average_price_after_fee"], 129.2 * 0.9995 / 1.3)       # (0.8 x 99.5 + 0.5 x 99.2) = 129.2, less 5 bps, over 1.3
        self.assertAlmostEqual(row["per_venue"]["BINANCE"]["fee"], 0.0646)

    def test_a_stale_and_a_crossed_book_are_left_out_with_the_reason_and_no_venue_left_is_said(self):
        fresh, old = int(4.5 * S), 1
        row = self._row(policy={"max_book_age_ns": S}, books={"BINANCE": self._book("BINANCE", self.BIN, ts_ns=fresh), "OKX": self._book("OKX", (("99.6", "5"),), ts_ns=old)})
        self.assertEqual((row["venues"], row["refused_venues"]), (["BINANCE"], {"OKX": "hedge_book_stale"}))      # OKX's 5 at 99.6 would have filled everything: it is not counted
        self.assertAlmostEqual(row["expected_quantity"], 1.3)
        row = self._row(policy={"max_book_age_ns": S}, books={"BINANCE": self._book("BINANCE", (("101.5", "5"),), ts_ns=fresh), "OKX": self._book("OKX", (("99.6", "5"),), ts_ns=old)})
        self.assertEqual(row["refused_venues"], {"BINANCE": "hedge_book_crossed", "OKX": "hedge_book_stale"})        # bid 101.5 over ask 101.0
        self.assertEqual((row["venues"], row["refusal"], row["expected_quantity"], row["remainder"], row["average_price_after_fee"]), ([], "NO_VENUE", 0.0, 2.0, None))

    def test_a_hole_older_than_one_second_cuts_the_venue_to_the_size_before_it(self):
        books = lambda: {"BINANCE": self._book("BINANCE", self.BIN)}
        row = self._row(books=books(), gap={("BINANCE", "bid"): {"status": "GAP", "depth": 0.8, "persistence": "1-10s"}})
        self.assertEqual((row["gap_class"], row["gap_cut"], row["refusal"]), ({"BINANCE": "1-10s"}, {"BINANCE": 0.8}, "DEPTH_GAP"))   # Step 3c (8 Dec): the hole is the reason
        self.assertEqual(row["gap_refused"], {"BINANCE": {"class": "1-10s", "quantity_beyond_gap": 0.5}})
        self.assertAlmostEqual(row["expected_quantity"], 0.8)                               # the 0.5 at 99.2 lies beyond the hole
        self.assertAlmostEqual(row["displayed_inside_cap"]["BINANCE"], 1.3)
        row = self._row(books=books(), gap={("BINANCE", "bid"): {"status": "GAP", "depth": 0.8, "persistence": "<1s"}})
        self.assertEqual((row["gap_class"], row["gap_cut"], row["gap_refused"]), ({"BINANCE": "<1s"}, {}, {}))      # a hole younger than 1 s is recorded, not applied
        self.assertAlmostEqual(row["expected_quantity"], 1.3)

    def test_3b_the_row_reads_the_decision_book_so_depth_we_already_took_is_not_counted_again(self):
        from crypto_stat_arb.orderbook import NetBook
        taken = lambda book: NetBook(book, lambda side: {Decimal("99.5"): Decimal("0.8")} if (book.venue, side) == ("BINANCE", Side.SELL) else {})
        row = self._row(books={"BINANCE": self._book("BINANCE", self.BIN)}, net=taken)     # an earlier child of ours took the 0.8 at 99.5 and the public book still shows it
        self.assertIs(row["own_take_net"], True)
        self.assertAlmostEqual(row["displayed_inside_cap"]["BINANCE"], 0.5)                 # only the 0.5 at 99.2 is left for this hedge
        self.assertAlmostEqual(row["expected_quantity"], 0.5)
        self.assertEqual([(v, p) for v, p, _, _ in row["levels_consumed"]], [("BINANCE", 99.2)])

    def test_off_nothing_is_written_and_every_other_row_is_the_same(self):
        books = lambda: {"BINANCE": self._book("BINANCE", self.BIN)}
        self.assertIsNone(self._row(on=False, books=books()))
        off = [(e["event_type"], e["ts_ns"]) for e in self.ledger.events]
        self.assertIsNotNone(self._row(books=books()))
        on = [(e["event_type"], e["ts_ns"]) for e in self.ledger.events if e["event_type"] != "HEDGE_CHAIN_BOOK_COST"]
        self.assertEqual(on, off)                                                          # record only: the same orders and states, in the same order
        self.assertEqual([(o.venue, o.side, o.quantity, o.limit_price) for o in self.plan.children][1:], [("BINANCE", Side.SELL, Decimal("2.0"), Decimal("99.0"))])

    def test_the_runner_hands_the_oms_its_own_gap_read_only_when_the_switch_is_on(self):
        from types import SimpleNamespace
        from test_entry_hedge_vwap import strategy
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        instruments = SimpleNamespace(get=lambda venue, instrument_id: SimpleNamespace(tick_size=Decimal("0.01")))
        seen, record = [], {"status": "GAP", "depth": 0.8, "persistence": "1-10s"}
        tracker = SimpleNamespace(gap_depth=lambda book, side, now: seen.append((book, side, now)) or record, track_level_volume=lambda window: None)
        for mode, hooked in (("off", False), ("record", True)):
            oms = SimpleNamespace(hedge_policy=HedgePolicy(full_book_cost=mode), depth_gap_of=None)
            ArbSessionStrategy(strategy("touch"), ledger=None, oms=oms, states={"binance": tracker}, instruments=instruments, instrument_id="X",
                               venue_names={"bybit": "BYBIT", "binance": "BINANCE"}, view_books=lambda: {"bybit": "BYBIT VIEW", "binance": "BINANCE VIEW"})
            self.assertEqual(oms.depth_gap_of is not None, hooked)
        self.assertEqual(oms.depth_gap_of("BINANCE", "bid", 5.0, {}), record)              # the core venue name is mapped to the feed's tracker and view book
        self.assertEqual(seen, [("BINANCE VIEW", "bid", 5.0)])
        self.assertIsNone(oms.depth_gap_of("BYBIT", "bid", 5.0, {}))                       # no tracker for that venue: unknown, not "no gap"
        self.assertIsNone(oms.depth_gap_of("OKX", "bid", 5.0, {}))                         # a venue the runner does not know

    def test_the_switch_reaches_the_policy_and_is_off_in_every_profile(self):
        from crypto_stat_arb.ems.config import ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        from new_backtest.profiles import load_profile
        self.assertEqual(HedgePolicy().full_book_cost, "off")
        self.assertNotIn("full_book_cost", hedge_policy_fields({}, 2.0))
        self.assertNotIn("full_book_cost", hedge_policy_fields({"full_book_cost": "off"}, 2.0))
        self.assertEqual(hedge_policy_fields({"full_book_cost": "record"}, 2.0)["full_book_cost"], "record")
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            self.assertEqual(((load_profile(name).get("execution") or {}).get("hedge") or {}).get("full_book_cost"), None if name.endswith("v1_18") else "record", name)   # owner 10 Dec ("Everything built"): on in v1_20, v1_21 and v1_22
        from crypto_stat_arb.ems.config import ExecutionConfig
        ex = load_profile("perp_perp_maker_taker_v1_20")["execution"]
        self.assertEqual(ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "full_book_cost": "record"}}).hedge["full_book_cost"], "record")
        with self.assertRaises(ExecutionConfigError):                                      # nothing but off and record: no enforcing value exists yet
            ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "full_book_cost": "enforce"}})


class Step5HedgeCostEstimate(Scenario):
    """Build instructions of 7 Dec, Steps 5c and 5d (execution.hedge.cost_estimate record): the hedge chain's row carries an `estimate` block. Three predictions kept apart: the static walk,
    the arrival cost from the fitted table, the impact (not fitted yet: missing). The books and fees are Step 3's: the hedge sells 2.0; OKX takes 1.2 at an average 99.4, BINANCE 0.8 at 99.5;
    the far touch is 99.6."""

    _book, _row, BIN = Step3FullBookCostRecord._book, Step3FullBookCostRecord._row, Step3FullBookCostRecord.BIN
    DOC = {"status": "REPLAY_FIT", "source": "s", "delay_basis": "60 ms, Tokyo (measured)", "quantile": 0.75, "rows": [], "fit_end_ts": 1.0,
           "arrival_cost": {"quantiles": [0.5, 0.75, 0.95], "min_samples": 5, "rows": [
               {"venue": "BINANCE", "size_max_base": "1", "regime": "all", "samples": 10, "status": "FITTED", "p50": 0.4, "p75": 0.9, "p95": 2.1},
               {"venue": "BINANCE", "size_max_base": "5", "regime": "all", "samples": 3, "status": "INSUFFICIENT"},
               {"venue": "OKX", "size_max_base": "5", "regime": "all", "samples": 40, "status": "FITTED", "p50": 0.2, "p75": 0.5, "p95": 1.2}]}}

    def table(self):
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc
        return dynamic_cap_table_from_doc(self.DOC, "h", arrival_only=True)

    def three(self):
        return {"BINANCE": self._book("BINANCE", self.BIN), "OKX": self._book("OKX", (("99.6", "0.4"), ("99.3", "1.0"), ("99.0", "3")))}

    def test_the_three_predictions_are_written_apart_with_their_confidence(self):
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": self.table(), "latency_s": 0.06})      # full_book_cost off: the row is written for the estimate
        est = row["estimate"]
        self.assertAlmostEqual(est["static_walk_bps"], (99.6 - 99.44) / 99.6 * 1e4)        # before fee: (119.28 + 79.6) / 2.0 = 99.44 against the far touch 99.6 = 16.06 bps worse
        self.assertAlmostEqual(est["fee_bps"], 0.063656 / 198.88 * 1e4)                     # fees 0.023856 + 0.0398 over the 198.88 notional = 3.20 bps, kept apart
        self.assertEqual(est["arrival_bps"], {"BINANCE": {"p50": 0.4, "p75": 0.9, "p95": 2.1}, "OKX": {"p50": 0.2, "p75": 0.5, "p95": 1.2}})      # 0.8 on BINANCE: the 1-lot band; 1.2 on OKX: its 5-lot band
        self.assertEqual(est["arrival_samples"], {"BINANCE": 10, "OKX": 40})
        self.assertEqual(set(est["impact_bps"]), {"missing"})
        self.assertEqual(est["latency_used_s"], {"value": 0.06, "status": "assumed", "delay_basis": "60 ms, Tokyo (measured)"})
        self.assertEqual(est["confidence"], {"BINANCE": "fitted", "OKX": "fitted", "overall": "fitted"})      # the fit data ends at 1 s, the fill is at 5 s, the limit is 30 days

    def test_the_signals_estimate_gains_the_block_for_its_hedge_venue_and_size_only_when_the_switch_is_on(self):
        from types import SimpleNamespace
        from test_entry_hedge_vwap import strategy
        from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy
        instruments = SimpleNamespace(get=lambda venue, instrument_id: SimpleNamespace(tick_size=Decimal("0.01")))
        sig = SimpleNamespace(estimate={"side": "bid", "hedge_walk_bps": 1.25, "edge_size_base": 0.8}, signal_id="s1", ts=5.0, qty=0.8, hedge_venue="binance")
        plan = SimpleNamespace(opportunity=SimpleNamespace(opportunity_id="o1"))
        got = {}
        for mode, table in (("off", None), ("record", self.table()), ("record", None)):
            oms = SimpleNamespace(hedge_policy=HedgePolicy(cost_estimate=mode, cost_table=table, latency_s=0.06), depth_gap_of=None)
            runner = ArbSessionStrategy(strategy("touch"), ledger=None, oms=oms, states=None, instruments=instruments, instrument_id="X", venue_names={"bybit": "BYBIT", "binance": "BINANCE"})
            runner.signals["o1"] = sig
            got[(mode, table is not None)] = runner.estimate_for_plan(plan)
        self.assertEqual(got[("off", False)], {"side": "bid", "hedge_walk_bps": 1.25, "edge_size_base": 0.8, "opportunity_id": "o1", "strategy_signal_id": "s1", "decision_ts": 5.0})      # off: as before
        hc = got[("record", True)]["hedge_cost"]
        self.assertEqual((hc["venue"], hc["size_base"], hc["static_walk_bps"]), ("BINANCE", 0.8, 1.25))      # the signal's own walk of the hedge venue for its size, before fee
        self.assertEqual((hc["arrival_bps"], hc["samples"], hc["size_max_base"], hc["confidence"]), ({"p50": 0.4, "p75": 0.9, "p95": 2.1}, 10, "1", "fitted"))   # 0.8 on BINANCE: the 1-lot band
        self.assertEqual(set(hc["impact_bps"]), {"missing"})
        self.assertEqual(hc["latency_used_s"], {"value": 0.06, "status": "assumed", "delay_basis": "60 ms, Tokyo (measured)"})
        self.assertEqual({k: v for k, v in got[("record", True)].items() if k != "hedge_cost"}, got[("off", False)])       # nothing else in the estimate moved
        none = got[("record", False)]["hedge_cost"]
        self.assertEqual((set(none["arrival_bps"]), none["confidence"]), ({"missing"}, "insufficient"))       # no table: said, never a number

    def test_an_insufficient_cell_a_stale_table_and_no_table_are_said(self):
        row = self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN)}, policy={"cost_estimate": "record", "cost_table": self.table()})
        est = row["estimate"]                                                               # only 1.3 can be walked on BINANCE: the 5-lot band, 3 samples under a minimum of 5
        self.assertEqual((set(est["arrival_bps"]["BINANCE"]), est["arrival_samples"], est["confidence"]), ({"missing"}, {"BINANCE": 3}, {"BINANCE": "insufficient", "overall": "insufficient"}))
        self.assertEqual(set(est["latency_used_s"]), {"missing"})                           # no latency is set in this policy
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": self.table(), "cost_table_max_age_s": 1.0})
        self.assertEqual(row["estimate"]["confidence"], {"BINANCE": "stale", "OKX": "stale", "overall": "stale"})      # the fit data ended 4 s before the fill, the limit is 1 s
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record"})
        self.assertEqual(row["estimate"]["confidence"]["overall"], "insufficient")
        self.assertTrue(all(set(v) == {"missing"} for v in row["estimate"]["arrival_bps"].values()))

    def test_step5c_the_regime_cells_of_the_maker_venues_second_are_looked_up_beside_all(self):
        """Gap closed 8 Dec: the table carries the fit day's tercile cuts; the OMS samples the maker venue's book once a second (metrics.regime_sample) and looks up the cell of each dimension."""
        doc = {**self.DOC, "arrival_cost": {**self.DOC["arrival_cost"], "regime_boundaries": {"volatility": [0.5, 1.0], "spread": [5.0, 8.0], "liquidity": [4.0, 10.0]},
                                            "rows": self.DOC["arrival_cost"]["rows"] + [{"venue": "BINANCE", "size_max_base": "1", "regime": "spread:high", "samples": 12, "status": "FITTED",
                                                                                         "p50": 1.0, "p75": 2.0, "p95": 3.0}]}}
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc
        table = dynamic_cap_table_from_doc(doc, "h", arrival_only=True)
        self.assertEqual(table.regime_boundaries, {"volatility": [0.5, 1.0], "spread": [5.0, 8.0], "liquidity": [4.0, 10.0]})

        def bybit(oms):                                                                     # the maker venue at 4.5 s: bid 100.0 x 2, ask 100.1 x 3
            oms._books[("BYBIT", INSTR)] = self._book("BYBIT", (("100.0", "2"),), (("100.1", "3"),), ts_ns=int(4.5 * S))
            oms.on_book_update("BYBIT", INSTR, int(4.5 * S))
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": table}, pre=bybit)
        est = row["estimate"]
        self.assertEqual(est["regime"], {"volatility": "low", "spread": "high", "liquidity": "mid"})     # vol 0 (first sample); spread 0.1 / 100.05 = 9.995 bps > 8; touch sizes 5 in (4, 10]
        self.assertAlmostEqual(est["regime_sample"]["spread_bps"], 0.1 / 100.05 * 1e4)
        cells = est["arrival_by_regime"]["BINANCE"]
        self.assertEqual(cells["spread:high"]["arrival_bps"], {"p50": 1.0, "p75": 2.0, "p95": 3.0})
        self.assertEqual((cells["volatility:low"]["confidence"], cells["volatility:low"]["fallback_from"], cells["volatility:low"]["fallback_reason"]),
                         ("extrapolated", "volatility:low", "no cell"))      # 8 Dec gaps, batch 5 (plan Tier 2): no such cell -> its parent cell (all), labelled extrapolated
        self.assertEqual(est["arrival_bps"]["BINANCE"], {"p50": 0.4, "p75": 0.9, "p95": 2.1})                  # the "all" cell is unchanged
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": table})
        self.assertEqual(set(row["estimate"]["regime"]), {"missing"})                       # no maker-venue sample: unknown, never a bucket
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": self.table()})
        self.assertNotIn("regime", row["estimate"])                                         # a table without cuts: the estimate as before

    def test_10dec_the_three_arrival_features_are_bucketed_per_venue_and_looked_up(self):
        """Owner 10 Dec ("Yes, build them"; plan Tier 2): a table with cells of metrics.ARRIVAL_FEATURES. The hedge sells 2.0 at 5 s: BINANCE takes 0.8 of 1.3 inside its cap (61.5%: gt25pct),
        OKX 1.2 of 9.4 inside its cap (0.4 + 1.0 + 8; 12.8%: 10to25pct). BINANCE's book was last received 30 ms before (lt50ms), OKX's 150 ms before (50to200ms). 5 s UTC: h00_04."""
        rows = self.DOC["arrival_cost"]["rows"] + [
            {"venue": "BINANCE", "size_max_base": "1", "regime": "size_depth:gt25pct", "samples": 12, "status": "FITTED", "p50": 3.0, "p75": 4.0, "p95": 6.0},
            {"venue": "OKX", "size_max_base": "5", "regime": "book_age:50to200ms", "samples": 4, "status": "INSUFFICIENT"}]
        from crypto_stat_arb.ems.layer import dynamic_cap_table_from_doc
        table = dynamic_cap_table_from_doc({**self.DOC, "arrival_cost": {**self.DOC["arrival_cost"], "rows": rows}}, "h", arrival_only=True)
        books = {"BINANCE": self._book("BINANCE", self.BIN, ts_ns=5 * S - 30 * MS), "OKX": self._book("OKX", (("99.6", "0.4"), ("99.3", "1.0"), ("99.0", "8")), ts_ns=5 * S - 150 * MS)}
        est = self._row(on=False, books=books, policy={"cost_estimate": "record", "cost_table": table})["estimate"]
        self.assertEqual(est["arrival_features"], {"BINANCE": {"size_depth": "gt25pct", "book_age": "lt50ms", "hour_block": "h00_04"},
                                                   "OKX": {"size_depth": "10to25pct", "book_age": "50to200ms", "hour_block": "h00_04"}})
        cells = est["arrival_by_feature"]
        self.assertEqual((cells["BINANCE"]["size_depth:gt25pct"]["arrival_bps"], cells["BINANCE"]["size_depth:gt25pct"]["confidence"]), ({"p50": 3.0, "p75": 4.0, "p95": 6.0}, "fitted"))
        self.assertEqual((cells["BINANCE"]["book_age:lt50ms"]["confidence"], cells["BINANCE"]["book_age:lt50ms"]["fallback_reason"]), ("extrapolated", "no cell"))
        okx = cells["OKX"]["book_age:50to200ms"]
        self.assertEqual((okx["confidence"], okx["fallback_reason"], okx["arrival_bps"]), ("extrapolated", "insufficient samples in the cell (4)", {"p50": 0.2, "p75": 0.5, "p95": 1.2}))
        self.assertEqual(est["arrival_bps"]["BINANCE"], {"p50": 0.4, "p75": 0.9, "p95": 2.1})                  # the "all" cell is unchanged
        self.assertNotIn("regime", est)                                                     # no tercile cuts in this table
        plain = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": self.table()})["estimate"]
        self.assertFalse({"arrival_features", "arrival_by_feature"} & set(plain))          # a table without feature cells: the estimate as before

    def test_step5c_impact_reads_the_runs_curve_without_counting_and_says_its_range(self):
        from crypto_stat_arb.simulation.impact import CurveImpact, ImpactConfig
        model = CurveImpact(ImpactConfig(level=2, form="depth", a_bps=0.5, b_bps=10.0, delta=0.5, depth_k_bps=50.0, calibrated_q_over_d_range=[0.0, 0.7], out_of_range="refuse"))

        def curve(oms):
            oms.impact_model = (model, 50.0, "PROXY test")
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": self.table()}, pre=curve)
        imp = row["estimate"]["impact_bps"]
        # the hedge sells: depth within 50 bps of each top bid. BINANCE 99.5 -> edge 99.0025: 0.8 + 0.5 = 1.3. OKX 99.6 -> edge 99.102: 0.4 + 1.0 = 1.4
        self.assertAlmostEqual(imp["BINANCE"]["peak_bps"], 0.5 + 10.0 * (0.8 / 1.3) ** 0.5)
        self.assertAlmostEqual(imp["OKX"]["peak_bps"], 0.5 + 10.0 * (1.2 / 1.4) ** 0.5)
        self.assertEqual((imp["BINANCE"]["range"], imp["OKX"]["range"], imp["OKX"]["depth_k"]), ("in_range", "out_of_range", 1.4))     # 0.857 > 0.7: said, the run is not stopped
        self.assertEqual(model.range_counts, {"in_range": 0, "out_of_range": 0, "uncalibrated": 0})       # the run's own range counts are untouched

    def test_record_only_and_absent_without_the_switch(self):
        self.assertIsNone(self._row(on=False, books=self.three()))                          # both switches off: no row
        off = [(e["event_type"], e["ts_ns"]) for e in self.ledger.events]
        self.assertNotIn("estimate", self._row(on=True, books=self.three()))                # the Step 3 switch alone: the row without the block
        row = self._row(on=False, books=self.three(), policy={"cost_estimate": "record", "cost_table": self.table()})
        self.assertIn("estimate", row)
        self.assertEqual([(e["event_type"], e["ts_ns"]) for e in self.ledger.events if e["event_type"] != "HEDGE_CHAIN_BOOK_COST"], off)
        self.assertEqual([(o.venue, o.quantity, o.limit_price) for o in self.plan.children][1:], [("BINANCE", Decimal("2.0"), Decimal("99.0"))])      # the hedge sent is the same


class W12Item3ChainPathUnwindStaysBanded(Scenario):
    """W12 item 3a, the other half (characterisation, no change), WITH DUST CARRY OFF (the default, NOT v1_18): on the FILL_TRIGGERED hedge-chain path the plan's residual clock
    (residual_since_ts_ns) is not set, so the AGGRESSIVE (unbanded MARKET) branch is not reached: every unwind is a banded LIMIT IOC. v1_18 has dust carry ON: see the next class."""

    def test_the_chain_unwind_is_a_banded_limit_ioc_after_the_clock(self):
        self.build(hedge=[("fill", None)], residual=_v118_residual())
        self.bybit.script = ["ioc_nofill", "ioc_nofill", ("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")                   # the hedge is held; the chain escalates on its age; BINANCE (stale) is skipped, BYBIT unwinds
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for t in [6, 8, 9.9, 10.1] + list(range(11, 30)):
            self.oms.advance_time(int(t * S))
        self.assertIsNone(self.plan.residual_since_ts_ns)
        intents = [(e["urgency"], e["order_type"]) for e in self.ledger.events if e["event_type"] == "UNWIND_INTENT"]
        self.assertEqual(intents, [("NORMAL", "LIMIT")] * 3)
        self.assertEqual({(o.order_type, o.time_in_force, str(o.limit_price)) for o in self.unwinds()}, {("LIMIT", "IOC", "98.90")})


class W12Item3ChainPathWithDustCarryIsUnbanded(Scenario):
    """W12 item 3a with v1_18's hedge_faults.dust_carry next_hedge (design session finding, 3 Dec; characterisation, no change: any change is an OWNER DECISION): the dust bookkeeping
    (_dust_apply -> _recompute_plan_economics) starts the plan's residual clock at the maker fill, so a chain that escalates on its own 5 s age sends EVEN ITS FIRST unwind through the
    AGGRESSIVE branch: an unbanded MARKET IOC. The same scenario with dust carry off stays a banded LIMIT IOC (the class above)."""

    def test_the_first_unwind_is_an_unbanded_market_ioc(self):
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        self.build(hedge=[("fill", None)], residual=_v118_residual(), policy=HedgePolicy(dust_carry="next_hedge"))
        self.bybit.script = ["ioc_nofill", "ioc_nofill", ("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")                   # the hedge is held; the chain escalates on its age at 10 s
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for t in [6, 8, 9.9, 10.1] + list(range(11, 30)):
            self.oms.advance_time(int(t * S))
        intents = [(e["urgency"], e["order_type"]) for e in self.ledger.events if e["event_type"] == "UNWIND_INTENT"]
        self.assertEqual(intents, [("AGGRESSIVE", "MARKET")] * 3)                   # every unwind, the first included
        self.assertEqual({(o.order_type, o.time_in_force) for o in self.unwinds()}, {("MARKET", "IOC")})



class OwnerItem2ChainUnwindWithDustCarryIsBanded(Scenario):
    """Owner 3 Dec (item 2): with dust carry on (v1_18) and the aggressive band set, the chain's first unwind is a banded LIMIT IOC, not the unbanded MARKET of W12Item3ChainPathWithDustCarryIsUnbanded."""

    def test_banded(self):
        from crypto_stat_arb.hedge_lifecycle import HedgePolicy
        self.build(hedge=[("fill", None)], residual=_v118_residual(aggressive_unwind_band_bps=Decimal("30")), policy=HedgePolicy(dust_carry="next_hedge"))
        self.bybit.script = ["ioc_nofill", "ioc_nofill", ("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for t in [6, 8, 9.9, 10.1] + list(range(11, 30)):
            self.oms.advance_time(int(t * S))
        self.assertEqual([(e["urgency"], e["order_type"]) for e in self.ledger.events if e["event_type"] == "UNWIND_INTENT"], [("AGGRESSIVE", "LIMIT")] * 3)
        self.assertEqual({(o.order_type, o.time_in_force) for o in self.unwinds()}, {("LIMIT", "IOC")})


class QueueItem4ResidualRowsOnStateChange(Scenario):
    """Coordinator queue item 4 (owner 3 Dec, "yes go ahead with all my decisions"; Option 2 H04 case B side finding): with every unwind venue down, RESIDUAL_DETECTED and
    RESIDUAL_LIMIT_BREACH were written on EVERY evaluation (hundreds of rows a minute: a ledger-volume risk). Switch oms.residual_events_on_change (OFF): on, a RESIDUAL_* row is written
    only when the plan's state, residual, unwind attempts or open unwind orders change; each suppressed repeat is counted (residual_events_suppressed). Off: every row as before."""

    def residual(self, on):
        from crypto_stat_arb.execution import ResidualPolicy
        return ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, kill_after_ns=30 * S, hedge_venue_priority=("BINANCE", "BYBIT"), max_unwind_attempts=3,
                              **({"events_on_change": True} if on else {}))

    def drive(self, on):
        self.build(hedge=[("fill", None)], residual=self.residual(on))
        self.bybit.script = [("fill", None)]
        self.books[("BINANCE", INSTR)].start_resync("stale")
        self.books[("BYBIT", INSTR)].start_resync("stale")
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        for i in range(0, 61):
            self.oms.advance_time(int((10 + i * 0.5) * S))
        rows = [e for e in self.ledger.events if str(e["event_type"]).startswith("RESIDUAL_") and e["event_type"] != "RESIDUAL_BREACH_KILL_ESCALATION"]
        return rows, self.oms.risk.kill_switch, self.position("BYBIT")

    def test_rows_on_change_only_with_the_switch_and_the_outcome_is_the_same(self):
        from crypto_stat_arb.execution import ResidualPolicy
        self.assertIs(ResidualPolicy.__dataclass_fields__["events_on_change"].default, False)
        off, kill_off, pos_off = self.drive(False)
        on, kill_on, pos_on = self.drive(True)
        self.assertGreater(len(off), 40)                                                     # today: rows on every evaluation
        self.assertLess(len(on), 8)
        self.assertEqual({e["event_type"] for e in on}, {e["event_type"] for e in off})       # every kind still written at least once
        self.assertEqual((kill_on, pos_on), (kill_off, pos_off))                              # record only: the same kill switch and exposure
        self.assertGreater(self.oms.realism_counters["residual_events_suppressed"], 0)


# ---- moved from out/integration/option2_tier1_holes_30nov/test_drafts/test_draft_b06_h04.py (B06 only; H04 case B/C are covered by H04EveryUnwindVenueDown) (coordinator queue item 8, owner 3 Dec: "yes go ahead with all my decisions"; drafts of 30 Nov / 2 Dec) ----
def _option2_v118_residual():
    from crypto_stat_arb.execution import ResidualPolicy
    return ResidualPolicy(max_residual_base=Decimal("0.002"), max_residual_age_ns=5 * S, kill_after_ns=30 * S, hedge_venue_priority=("BINANCE", "BYBIT"), max_unwind_attempts=3)


class Option2B06PartialIocBookedOnceRemainderOnTheClock(Scenario):
    def hedge_orders(self):
        return [o for o in self.plan.children if o.order_role == "HEDGE"]

    def hedge_fill_events(self):
        ids = {o.order_id for o in self.hedge_orders()}
        return [e for e in self.ledger.events if e["event_type"] == "FILL" and e.get("order_id") in ids]

    def test_a_submission_alone_books_nothing(self):
        self.build(hedge=["ack"], residual=_option2_v118_residual())                     # the venue acknowledges and never fills
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        self.assertEqual(len(self.hedge_orders()), 1)
        self.assertEqual(self.chain.state, H.SUBMITTED)
        self.assertEqual(self.chain.hedged_qty, 0.0)
        self.assertEqual(self.position("BINANCE"), 0.0)                          # submitted is not filled
        self.assertEqual(self.hedge_fill_events(), [])

    def test_the_partial_is_booked_once_and_the_remainder_keeps_the_makers_clock(self):
        self.build(hedge=[("ioc_partial", "1.2"), ("fill", None)], policy=HedgePolicy(retry_limit=1, retry_backoff_ns=50 * MS), residual=_option2_v118_residual())
        self.bybit.script = [("fill", None)]                                    # an unwind on the maker venue fills
        self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        c = self.chain
        opened = c.opened_ts
        self.assertEqual(self.position("BINANCE"), -1.2)                         # the partial, once
        self.assertEqual(len(self.hedge_fill_events()), 1)
        self.assertAlmostEqual(c.exposure_qty - c.hedged_qty, 0.8)               # the remainder is open exposure
        self.books[("BINANCE", INSTR)].start_resync("stale")                    # the retry is now held on a non-valid book
        self.oms.advance_time(5 * S + 60 * MS)
        self.assertEqual(len(self.hedge_orders()), 1)                            # held, not sent blind
        self.assertEqual(c.opened_ts, opened)                                   # the partial did not restart the residual clock
        self.oms.advance_time(5 * S + 4_900 * MS)
        self.assertNotIn("ESCALATED", [e["to"] for e in c.events])              # still inside 5 s of the MAKER fill
        self.oms.advance_time(10 * S + 100 * MS)
        self.assertIn("ESCALATED", [e["to"] for e in c.events])                 # 5 s after the maker fill
        self.assertEqual([(o.venue, o.quantity) for o in self.unwinds()], [("BYBIT", Decimal("0.8"))])     # only the remainder is unwound (BINANCE skipped: not valid)
        self.assertEqual(len(self.hedge_fill_events()), 1)                       # the partial was never booked again
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (1.2, -1.2))


class Step7PlanChoiceAtTheHedge(Scenario):
    """Build instructions of 7 Dec, Step 7b, 7c and 7e (execution.hedge.plan_choice shadow | enforce; off in every profile). At the hedge decision the candidate plans are built from the same
    decision books as Step 3 and scored (ems.venue_selector.split_hedge(plans=...)); every candidate, the winner and why are on the HEDGE_CHAIN_BOOK_COST row. SYNTHETIC books, hand-calculated.
    The maker buys 2.0 on BYBIT, so the hedge SELLS 2.0 (bids). BINANCE (taker 5 bps, lot 0.001): 99.5 x 0.8, 99.2 x 0.5, 98.9 x 5. OKX (taker 2 bps, lot 1): 99.6 x 0.4, 99.3 x 1.0, 99.0 x 3.
    Reference = the best bid over the venues, 99.6. A sell receives price x (1 - fee). Weights (ASSUMED, test): tail 0.1, residual 100, deadline 50."""

    _book, _row, BIN = Step3FullBookCostRecord._book, Step3FullBookCostRecord._row, Step3FullBookCostRecord.BIN
    OKX = (("99.6", "0.4"), ("99.3", "1.0"), ("99.0", "3"))
    PLAN = {"caps_bps": [5.0, 70.0], "chunks": [1], "deadline_s": 2.0, "weights": {"tail": 0.1, "residual": 100.0, "deadline": 50.0, "label": "ASSUMED (test)"}}
    DOC, table = Step5HedgeCostEstimate.DOC, Step5HedgeCostEstimate.table

    def three(self):
        return {"BINANCE": self._book("BINANCE", self.BIN), "OKX": self._book("OKX", self.OKX)}

    def hedge_child(self):
        (child,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        return child

    def test_shadow_writes_every_candidate_and_the_winner_and_the_hedge_is_sent_as_before(self):
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": self.PLAN})
        pc, c = row["plan_choice"], {x["name"]: x for x in row["plan_choice"]["candidates"]}
        self.assertEqual((row["plan_mode"], pc["reference_price"], pc["dropped"]), ("shadow", 99.6, {}))
        self.assertEqual(sorted(c), ["single:BINANCE@5/1", "single:BINANCE@70/1", "single:OKX@5/1", "single:OKX@70/1", "split@5/1", "split@70/1"])
        # cap 5 bps = 99.5502: only OKX's 0.4 at 99.6 is inside, and 0.4 is under OKX's lot of 1: nothing can be sent in any of the three
        self.assertEqual([c[n]["eligible"] for n in ("single:BINANCE@5/1", "single:OKX@5/1", "split@5/1")], [False, False, False])
        # cap 70 bps = 98.9028. BINANCE alone: 0.8 at 99.45025 and 0.5 at 99.1504 after fee = 129.1354 / 1.3 = 99.3349231; 0.7 of 2.0 is left
        b = c["single:BINANCE@70/1"]
        self.assertAlmostEqual(b["expected_cost_bps"], (99.6 - 129.1354 / 1.3) / 99.6 * 1e4)        # 26.6142
        self.assertAlmostEqual(b["ceiling_bps"], 70.0 + 5.0 - 0.035)                                 # a sell at the cap receives 99.6 x (1 - 0.0070) x (1 - 0.0005)
        self.assertAlmostEqual(b["residual_share"], 0.35)
        self.assertAlmostEqual(b["j_bps"], 26.614166 + 0.1 * (74.965 - 26.614166) + 100.0 * 0.35, places=4)       # 66.4493
        # OKX alone: 0.4 at 99.6, 1.0 at 99.3, 0.6 at 99.0 = 198.54 / 2 = 99.27, x 0.9998 = 99.250146
        o = c["single:OKX@70/1"]
        self.assertAlmostEqual(o["expected_cost_bps"], (99.6 - 99.250146) / 99.6 * 1e4)              # 35.1259
        self.assertAlmostEqual(o["j_bps"], 35.125904 + 0.1 * (71.986 - 35.125904), places=4)         # 38.8119
        # both: the walk gives OKX 1.2 and BINANCE 0.8; OKX's lot of 1 sends 1.0 (0.4 at 99.6, 0.6 at 99.3 = 99.42, x 0.9998 = 99.400116), BINANCE 0.8 at 99.45025 = 79.5602: 178.960316 / 1.8
        s = c["split@70/1"]
        self.assertEqual(s["pieces"], {"BINANCE": 0.8, "OKX": 1.0})
        self.assertAlmostEqual(s["expected_cost_bps"], (99.6 - 178.960316 / 1.8) / 99.6 * 1e4)       # 17.8316
        self.assertAlmostEqual(s["ceiling_bps"], (1.0 * 71.986 + 0.8 * 74.965) / 1.8)                # 73.31
        self.assertAlmostEqual(s["residual_share"], 0.1)
        self.assertAlmostEqual(s["j_bps"], 17.831551 + 0.1 * (73.31 - 17.831551) + 100.0 * 0.1, places=4)        # 33.3794
        self.assertEqual((pc["chosen"], s["tail_basis"]), ("split@70/1", "BOUND"))
        self.assertIn("single:OKX@70/1", pc["why"])
        # the winner needs OKX; this build enforces a plan only on the fixed hedge venue in one shot, so the fixed pair trades, and the record says so
        self.assertEqual(pc["on_fixed_pair"], {"action": "ROUTE", "rest": "BYBIT", "hedge": "BINANCE", "reason": "FALLBACK_FIXED_HEALTHY", "dynamic_failure": "PLAN_NEEDS_OTHER_VENUES"})
        self.assertEqual((self.hedge_child().venue, self.hedge_child().limit_price), ("BINANCE", Decimal("99.0")))       # shadow: the hedge as planned
        self.assertNotIn("plan_choice", self._row(on=True, books=self.three()))                       # the switch off: the Step 3 row has no plan block

    def test_a_fitted_arrival_row_is_used_only_where_every_venue_of_the_plan_has_one(self):
        table = self.table()                                                                          # BINANCE up to 1 fitted, up to 5 INSUFFICIENT; OKX up to 5 fitted: p50 0.2, p95 1.2
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": self.PLAN, "cost_estimate": "record", "cost_table": table})
        c = {x["name"]: x for x in row["plan_choice"]["candidates"]}
        o = c["single:OKX@70/1"]                                                                      # the hedge's whole size, 2.0, is looked up on each venue: OKX fitted
        self.assertEqual((o["tail_basis"], c["split@70/1"]["tail_basis"], c["single:BINANCE@70/1"]["tail_basis"]), ("FITTED", "BOUND", "BOUND"))
        self.assertAlmostEqual(o["expected_cost_bps"], 35.125904 + 0.2, places=4)
        self.assertAlmostEqual(o["tail_bps"], 1.2 - 0.2, places=6)
        self.assertEqual(row["plan_choice"]["chosen"], "split@70/1")                                  # 33.3794 against OKX alone at 35.3259 + 0.1 x 1.0 = 35.4259

    def test_a_venue_the_checks_refuse_is_in_no_candidate(self):
        self.build(hedge=["ack"], policy=HedgePolicy(plan_choice="shadow", plan=self.PLAN))
        self.assertIsNone(self.oms.hedge_venue_reasons)                                               # the session sets the hook; without it only the OMS's own refusals drop a venue
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": self.PLAN}, reasons={"OKX": ["MARGIN_NOT_RESERVABLE"]})
        pc = row["plan_choice"]
        self.assertEqual(pc["dropped"], {"OKX": ["MARGIN_NOT_RESERVABLE"]})
        self.assertEqual(sorted(x["name"] for x in pc["candidates"]), ["single:BINANCE@5/1", "single:BINANCE@70/1"])
        self.assertEqual(pc["reference_price"], 99.6)                                                 # OKX's book still shows the market's best price
        self.assertEqual((pc["chosen"], pc["on_fixed_pair"]["reason"]), ("single:BINANCE@70/1", "DYNAMIC_CHOICE"))
        stale = self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN), "OKX": self._book("OKX", (("101.5", "1"),))}, policy={"plan_choice": "shadow", "plan": self.PLAN})
        self.assertEqual(stale["plan_choice"]["dropped"], {"OKX": ["hedge_book_crossed"]})           # a crossed book (bid 101.5 over ask 101.0) is refused by the OMS itself

    def test_the_fixed_hedge_venue_refused_by_the_checks_is_recorded_not_a_crash(self):
        # 9 Dec (Tokyo Step 8a, 30 Oct stressed enforce, KeyError 'reasons' twice): the fixed pair's entry for route_fallback had no reasons
        self.build(hedge=["ack"], policy=HedgePolicy(plan_choice="shadow", plan=self.PLAN))
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": self.PLAN}, reasons={"BINANCE": ["MARGIN_NOT_RESERVABLE"]})
        pc = row["plan_choice"]
        self.assertEqual(pc["dropped"], {"BINANCE": ["MARGIN_NOT_RESERVABLE"]})
        self.assertEqual(pc["on_fixed_pair"]["action"], "NO_ROUTE")
        self.assertEqual(pc["on_fixed_pair"]["fixed_reasons"], ["DROPPED:MARGIN_NOT_RESERVABLE"])

    def test_enforce_tightens_the_cap_on_the_fixed_hedge_venue_and_never_loosens_it(self):
        # one hedge venue. Reference 99.5. Cap 5 = 99.45025: 0.8 at 99.5, fee only = 5 bps, 0.6 left: J = 5 + 0.1 x (9.9975 - 5) + 60 = 65.49975.
        # Cap 35 = 99.15175: 0.8 and 0.5 = 99.3349231, 16.5907 bps, 0.35 left: J = 16.5907 + 0.1 x (39.9825 - 16.5907) + 35 = 53.9299: the winner. Its limit on the 0.10 grid, never looser: 99.2.
        plan = {**self.PLAN, "caps_bps": [5.0, 35.0]}
        row = self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN)}, policy={"plan_choice": "enforce", "plan": plan})
        pc = row["plan_choice"]
        self.assertAlmostEqual(pc["candidates"][0]["j_bps"], (99.5 - 129.1354 / 1.3) / 99.5 * 1e4 * 0.9 + 0.1 * 39.9825 + 35.0)
        self.assertAlmostEqual(pc["candidates"][1]["j_bps"], 65.49975)
        self.assertEqual((pc["chosen"], pc["on_fixed_pair"]["reason"]), ("single:BINANCE@35/1", "DYNAMIC_CHOICE"))
        self.assertEqual({k: Decimal(v) for k, v in row["plan_enforced"].items()}, {"limit": Decimal("99.2"), "rule_cap": Decimal("99.0")})
        self.assertEqual(self.hedge_child().limit_price, Decimal("99.2"))                             # the planned 99.0 tightened to the plan's cap
        shadow = self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN)}, policy={"plan_choice": "shadow", "plan": plan})
        self.assertEqual((shadow["plan_choice"]["chosen"], shadow.get("plan_enforced")), ("single:BINANCE@35/1", None))
        self.assertEqual(self.hedge_child().limit_price, Decimal("99.0"))
        wide = self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN)}, policy={"plan_choice": "enforce", "plan": {**self.PLAN, "caps_bps": [60.0, 70.0]}})
        self.assertEqual({k: Decimal(v) for k, v in wide["plan_enforced"].items()}, {"limit": Decimal("99.0"), "rule_cap": Decimal("99.0")})               # both plan caps (98.903, 98.8035) are looser than the rule's 99.0: the rule's cap stands
        self.assertEqual(self.hedge_child().limit_price, Decimal("99.0"))

    def test_8dec_an_unknown_arrival_term_carries_unknown_term_bps_so_a_fitted_plan_can_win(self):
        """8 Dec audit gap: with no fitted arrival row a candidate's arrival term is unknown. unknown_term_bps 10 adds 10 x cost weight 1 to every BOUND candidate's J. Without a table every
        candidate is BOUND: the winner is the same (split@70/1). With the table OKX alone is fitted (35.4259, no penalty) and the split, BOUND, rises to 33.3794 + 10 = 43.3794: OKX alone wins."""
        plan = {**self.PLAN, "weights": {**self.PLAN["weights"], "unknown_term_bps": 10.0}}
        base = {x["name"]: x for x in self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": self.PLAN})["plan_choice"]["candidates"]}
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": plan})
        c = {x["name"]: x for x in row["plan_choice"]["candidates"]}
        for name in ("single:BINANCE@70/1", "single:OKX@70/1", "split@70/1"):
            self.assertAlmostEqual(c[name]["j_bps"], base[name]["j_bps"] + 10.0)
            self.assertEqual(c[name]["unknown_penalty_bps"], 10.0)
        self.assertEqual(row["plan_choice"]["chosen"], "split@70/1")
        fitted = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": plan, "cost_estimate": "record", "cost_table": self.table()})
        f = {x["name"]: x for x in fitted["plan_choice"]["candidates"]}
        self.assertNotIn("unknown_penalty_bps", f["single:OKX@70/1"])
        self.assertAlmostEqual(f["split@70/1"]["j_bps"], 33.3794 + 10.0, places=3)
        self.assertEqual(fitted["plan_choice"]["chosen"], "single:OKX@70/1")

    def test_10dec_risk_pricing_prices_the_residual_and_deadline_terms_in_bps(self):
        """Owner 10 Dec ("Yes, build them"; plan, "The decision objective"). plan.risk_pricing {z 1.645, half_life_s 1.0}; the OMS reads sigma from BINANCE's 1 s mid changes (ten of 2.0 bps:
        sigma 2.0 bps per sqrt(s)) and the exposure's age (0 s: the hedge decision is the maker fill). unit = 1.645 x 2.0 x sqrt(2.0 s deadline) = 4.652763 bps. Weights here: tail 0.1,
        residual 1, deadline 1. The hedge latency 3 s is past the 2 s deadline: P(miss) = 1 for every candidate, so deadline_bps = unit x 2^0.
          BINANCE@70: 26.614166 + 0.1 x (74.965 - 26.614166) + 0.35 x unit + unit = 37.730543
          OKX@70:     35.125904 + 0.1 x (71.986 - 35.125904) + 0 + unit            = 43.464667
          split@70:   17.831551 + 0.1 x (73.31 - 17.831551) + 0.1 x unit + unit    = 28.497398"""
        from collections import deque
        unit = 1.645 * 2.0 * 2.0 ** 0.5
        plan = {**self.PLAN, "weights": {"tail": 0.1, "residual": 1.0, "deadline": 1.0, "label": "ASSUMED (test)"}, "risk_pricing": {"z": 1.645, "half_life_s": 1.0, "label": "ASSUMED (test)"}}

        def vols(oms):
            oms._vol_1s["BINANCE"] = deque([2.0] * 10, maxlen=60)
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": plan, "latency_s": 3.0}, pre=vols)
        pc, c = row["plan_choice"], {x["name"]: x for x in row["plan_choice"]["candidates"]}
        self.assertEqual({k: pc["risk_pricing"][k] for k in ("z", "half_life_s", "age_s", "sigma_bps_per_sqrt_s", "age_factor", "applied")},
                         {"z": 1.645, "half_life_s": 1.0, "age_s": 0.0, "sigma_bps_per_sqrt_s": 2.0, "age_factor": 1.0, "applied": True})
        self.assertAlmostEqual(pc["risk_pricing"]["unit_bps"], unit)
        self.assertAlmostEqual(c["single:BINANCE@70/1"]["residual_bps"], 0.35 * unit)
        self.assertAlmostEqual(c["single:BINANCE@70/1"]["deadline_bps"], unit)
        self.assertAlmostEqual(c["single:BINANCE@70/1"]["j_bps"], 26.614166 + 0.1 * (74.965 - 26.614166) + 0.35 * unit + unit, places=4)
        self.assertAlmostEqual(c["single:OKX@70/1"]["j_bps"], 35.125904 + 0.1 * (71.986 - 35.125904) + unit, places=4)
        self.assertAlmostEqual(c["split@70/1"]["j_bps"], 17.831551 + 0.1 * (73.31 - 17.831551) + 0.1 * unit + unit, places=4)
        self.assertEqual(pc["chosen"], "split@70/1")
        # no sigma yet (fewer than ten 1 s samples): said, and the terms are the unpriced share and P(miss), so J is exactly the score without risk_pricing
        bare = {**plan}
        bare.pop("risk_pricing")
        base = {x["name"]: x["j_bps"] for x in self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": bare, "latency_s": 3.0})["plan_choice"]["candidates"] if x["eligible"]}
        row = self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": plan, "latency_s": 3.0})
        self.assertEqual((row["plan_choice"]["risk_pricing"]["applied"], row["plan_choice"]["risk_pricing"]["missing"]), (False, "fewer than 10 one-second samples of BINANCE (0)"))
        self.assertEqual({x["name"]: x["j_bps"] for x in row["plan_choice"]["candidates"] if x["eligible"]}, base)
        self.assertEqual(len(base), 3)
        self.assertNotIn("risk_pricing", self._row(on=False, books=self.three(), policy={"plan_choice": "shadow", "plan": bare})["plan_choice"])

    def test_10dec_the_age_factor_and_the_setting_by_hand(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.venue_selector import plan_risk_pricing
        from new_backtest.profiles import load_profile
        unit, grow, rec = plan_risk_pricing({"z": 1.645, "half_life_s": 10.0, "age_s": 20.0, "sigma_bps_per_sqrt_s": 2.0}, 4.0)
        self.assertAlmostEqual(unit, 1.645 * 2.0 * 2.0)                                     # 6.58 bps over a 4 s deadline
        self.assertEqual(grow, 4.0)                                                         # two half-lives old: completion weighs 2^2
        self.assertEqual(plan_risk_pricing(None, 4.0), (None, 1.0, None))
        for bad in ({"z": 1.0, "half_life_s": 0.0, "age_s": 0.0, "sigma_bps_per_sqrt_s": 1.0}, {"z": 1.0, "half_life_s": 1.0, "age_s": 0.0},
                    {"z": 1.0, "half_life_s": 1.0, "age_s": 0.0, "sigma_bps_per_sqrt_s": 1.0, "missing": "x"}, {"z": -1.0, "half_life_s": 1.0, "age_s": 0.0, "missing": "x"}):
            with self.assertRaises(ValueError):
                plan_risk_pricing(bad, 4.0)
        ex = load_profile("perp_perp_maker_taker_v1_22")["execution"]
        hedge = {**ex["hedge"], "plan_choice": "shadow", "plan": {**self.PLAN, "risk_pricing": {"z": 1.645, "half_life_s": 5.0, "label": "ASSUMED (test)"}}}
        self.assertEqual(ExecutionConfig(**{**ex, "hedge": hedge}).hedge["plan"]["risk_pricing"]["z"], 1.645)
        for bad in ({"z": 1.645, "half_life_s": 5.0}, {"z": 1.645, "half_life_s": 0, "label": "x"}, {"z": 1.645, "half_life_s": 5.0, "label": "x", "sigma": 1.0}):
            with self.assertRaises(ExecutionConfigError):
                ExecutionConfig(**{**ex, "hedge": {**hedge, "plan": {**self.PLAN, "risk_pricing": bad}}})
        for name in ("perp_perp_maker_taker_v1_18", "perp_perp_maker_taker_v1_20", "perp_perp_maker_taker_v1_21", "perp_perp_maker_taker_v1_22"):
            self.assertNotIn("risk_pricing", ((load_profile(name).get("execution") or {}).get("hedge") or {}).get("plan") or {}, name)

    def _scope_plan(self, plan, books, okx_script=("ack",)):
        """enforce_scope plan: an OKX venue is wired into the router so a piece can be sent there."""
        def pre(oms):
            self.okx = Venue("OKX", list(okx_script), price="99.3")
            oms.router.adapters["OKX"] = self.okx
        return self._row(on=False, books=books, policy={"plan_choice": "enforce", "plan": {**plan, "enforce_scope": "plan"}}, pre=pre)

    def test_8dec_enforce_scope_plan_sends_the_winning_split_one_chain_per_venue_at_the_plans_limit(self):
        """8 Dec audit gap 7e. The winner is split@70/1 (above): BINANCE 0.8, OKX 1.0, limit 98.9028 (cap 70 bps through 99.6). On each venue's 0.10 grid a sell rounds UP: 99.0 on both;
        the rule's cap on the fixed venue is 99.0, so the plan's 99.0 stands. The 0.2 the books could not fill inside the cap goes to the finest lot (BINANCE 0.001): BINANCE 1.0, OKX 1.0."""
        self._scope_plan(self.PLAN, self.three())
        disp = [e for e in self.ledger.events if e["event_type"] == "HEDGE_PLAN_DISPATCH"]
        self.assertEqual(len(disp), 1)
        self.assertEqual((disp[0]["chosen"], disp[0]["reason"], Decimal(disp[0]["unplaced"])), ("split@70/1", "PLAN_NEEDS_OTHER_VENUES", 0))
        self.assertEqual({v: [Decimal(x) for x in xs] for v, xs in disp[0]["chunks"].items()}, {"BINANCE": [Decimal("1")], "OKX": [Decimal("1")]})
        self.assertEqual({v: Decimal(x) for v, x in disp[0]["limit"].items()}, {"BINANCE": Decimal("99"), "OKX": Decimal("99")})
        self.assertEqual((disp[0]["plan_choice"]["chosen"], len(disp[0]["plan_choice"]["candidates"])), ("split@70/1", 6))      # the decision sent, every candidate, on the record
        hedges = sorted((o.venue, o.quantity, o.limit_price) for o in self.plan.children if o.order_role == "HEDGE")
        self.assertEqual(hedges, [("BINANCE", Decimal("1"), Decimal("99")), ("OKX", Decimal("1"), Decimal("99"))])
        chains = list(self.oms.hedge_chains[self.plan.parent_id].values())
        self.assertEqual(sorted(c.venue for c in chains), ["BINANCE", "OKX"])
        self.assertEqual(self.oms.plan_stats["dispatched"], 1)
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("2.0"))
        rows = [e for e in self.ledger.events if e["event_type"] == "HEDGE_CHAIN_BOOK_COST"]
        self.assertTrue(all(r["plan_enforced"]["dispatched"] for r in rows))

    def test_8dec_enforce_scope_plan_sends_chunks_on_time_and_a_fixed_one_shot_winner_takes_the_ordinary_path(self):
        """Chunks [2] every 0.5 s, one venue (BINANCE). Winner single:BINANCE@35/2: two chunks of 1.0, the first now, the second a scheduled row due 0.5 s later on the same venue and limit.
        A plan whose winner is BINANCE in one shot dispatches nothing: the ordinary chain runs with the cap tightened as before (scope cap)."""
        plan = {**self.PLAN, "caps_bps": [5.0, 35.0], "chunks": [2], "chunk_interval_s": 0.5, "deadline_s": 5.0}
        self._scope_plan(plan, {"BINANCE": self._book("BINANCE", self.BIN)})
        (disp,) = [e for e in self.ledger.events if e["event_type"] == "HEDGE_PLAN_DISPATCH"]
        self.assertEqual((disp["reason"], disp["chunk_interval_s"]), ("PLAN_NEEDS_CHUNKS", 0.5))
        self.assertEqual({v: [Decimal(x) for x in xs] for v, xs in disp["chunks"].items()}, {"BINANCE": [Decimal("1"), Decimal("1")]})
        self.assertEqual(len([o for o in self.plan.children if o.order_role == "HEDGE"]), 1)
        (row,) = self.oms._hedge_sched[self.plan.parent_id]
        self.assertEqual((row[0] - row[2], row[1], row[3][0], row[4]), (500 * MS, Decimal("1"), "BINANCE", Decimal(disp["limit"]["BINANCE"])))
        self.oms.advance_time(row[0] - 1)
        self.assertEqual(len([o for o in self.plan.children if o.order_role == "HEDGE"]), 1)
        self.oms.advance_time(row[0])
        hedges = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertEqual([(o.venue, o.quantity, o.limit_price) for o in hedges], [("BINANCE", Decimal("1"), Decimal("99.2"))] * 2)
        self.assertNotIn(self.plan.parent_id, self.oms._hedge_sched)
        one = {**self.PLAN, "caps_bps": [5.0, 35.0]}
        self._scope_plan(one, {"BINANCE": self._book("BINANCE", self.BIN)})
        self.assertEqual([e for e in self.ledger.events if e["event_type"] == "HEDGE_PLAN_DISPATCH"], [])
        self.assertEqual((self.oms.plan_stats["fixed_one_shot"], self.hedge_child().limit_price), (1, Decimal("99.2")))

    def test_8dec_enforce_scope_plan_a_failed_piece_goes_to_the_plans_unwind_and_every_venue_nets_flat(self):
        """The split above with OKX rejecting every send and BINANCE filling its 1.0: the OKX chain unwinds, and the plan's unwind sells the whole residual (1.0) on the maker venue: BYBIT +1.0,
        BINANCE -1.0, OKX 0, net flat. With chunks, a rejected first chunk escalates at once: the chunk still scheduled is cancelled (never sent) and the unwind covers the whole 2.0."""
        def pre(oms):
            oms.router.adapters["OKX"] = Venue("OKX", [("reject", "venue error")] * 5, price="99.3")
            self.binance.script, self.bybit.script = [("fill", None)] * 5, [("fill", None)] * 5
        self._row(on=False, books=self.three(), policy={"plan_choice": "enforce", "plan": {**self.PLAN, "enforce_scope": "plan"}}, pre=pre)
        for t in range(1, 40):
            self.oms.advance_time(5 * S + t * 250 * MS)
        self.assertEqual(sorted((c.venue, c.state) for c in self.oms.hedge_chains[self.plan.parent_id].values()), [("BINANCE", H.RECONCILED), ("OKX", H.RECONCILED)])
        self.assertEqual([(o.venue, o.quantity) for o in self.unwinds()], [("BYBIT", Decimal("1.0"))])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE"), self.position("OKX")), (1.0, -1.0, 0.0))
        def pre2(oms):
            self.binance.script, self.bybit.script = [("reject", "venue error")] * 5, [("fill", None)] * 5
        plan = {**self.PLAN, "caps_bps": [5.0, 35.0], "chunks": [2], "chunk_interval_s": 0.5, "deadline_s": 5.0, "enforce_scope": "plan"}
        self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN)}, policy={"plan_choice": "enforce", "plan": plan}, pre=pre2)
        for t in range(1, 40):
            self.oms.advance_time(5 * S + t * 250 * MS)
        self.assertEqual([e["event_type"] for e in self.ledger.events if e["event_type"].startswith("HEDGE_SCHEDULE")], ["HEDGE_SCHEDULE_CANCELLED"])
        self.assertEqual(len([o for o in self.plan.children if o.order_role == "HEDGE"]), 1)
        self.assertEqual([(o.venue, o.quantity) for o in self.unwinds()], [("BYBIT", Decimal("2.0"))])
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE")), (0.0, 0.0))

    def test_8dec_enforce_scope_plan_runs_with_dust_carry_and_counts_each_chunk_once(self):
        """The candidate profiles carry dust (hedge_faults.dust_carry next_hedge): the dust rule counts the hedge before it opens, so a scheduled chunk opens without being counted again.
        Two chunks of 1.0, both fill: requested 2.0 (not 3.0), BYBIT +2.0 / BINANCE -2.0, the plan closes."""
        plan = {**self.PLAN, "caps_bps": [5.0, 35.0], "chunks": [2], "chunk_interval_s": 0.5, "deadline_s": 5.0, "enforce_scope": "plan"}
        def pre(oms):
            self.binance.script = [("fill", None)] * 5
        self._row(on=False, books={"BINANCE": self._book("BINANCE", self.BIN)}, policy={"plan_choice": "enforce", "plan": plan, "dust_carry": "next_hedge", "dust_alarm_after_s": 60.0}, pre=pre)
        (row,) = self.oms._hedge_sched[self.plan.parent_id]
        self.assertTrue(row[5])
        for t in range(1, 12):
            self.oms.advance_time(5 * S + t * 250 * MS)
        self.assertEqual([(o.venue, o.quantity, o.filled_quantity) for o in self.plan.children if o.order_role == "HEDGE"], [("BINANCE", Decimal("1.0"), Decimal("1.0"))] * 2)
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["requested_qty"], Decimal("2.0"))
        self.assertEqual((self.position("BYBIT"), self.position("BINANCE"), self.plan.state.value), (2.0, -2.0, "CLOSED"))

    def test_8dec_enforce_scope_is_checked(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from new_backtest.profiles import load_profile
        ex = load_profile("perp_perp_maker_taker_v1_20")["execution"]
        ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "plan_choice": "enforce", "plan": {**self.PLAN, "enforce_scope": "plan"}}})
        for mode, scope in (("shadow", "plan"), ("enforce", "all")):
            with self.assertRaises(ExecutionConfigError, msg=(mode, scope)):
                ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "plan_choice": mode, "plan": {**self.PLAN, "enforce_scope": scope}}})
        with self.assertRaises(ValueError):
            self.build(hedge=["ack"], policy=HedgePolicy(plan_choice="enforce", plan={**self.PLAN, "enforce_scope": "plan"}, schedule="capped_chunks", schedule_chunk_qty=1.0,
                                                         schedule_round_trip_s=0.1))
        with self.assertRaises(ValueError):
            self.build(hedge=["ack"], policy=HedgePolicy(plan_choice="enforce", plan={**self.PLAN, "enforce_scope": "plan"}, split_venues=(("BINANCE", INSTR), ("OKX", INSTR))))

    def test_the_switch_is_off_by_default_and_its_block_is_checked(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        from new_backtest.profiles import PROFILES_DIR, load_profile
        self.assertEqual((HedgePolicy().plan_choice, HedgePolicy().plan), ("off", None))
        self.assertNotIn("plan_choice", hedge_policy_fields({}, 2.0))
        self.assertNotIn("plan_choice", hedge_policy_fields({"plan_choice": "off"}, 2.0))
        got = hedge_policy_fields({"plan_choice": "shadow", "plan": self.PLAN}, 2.0)
        self.assertEqual((got["plan_choice"], got["plan"]["caps_bps"]), ("shadow", [5.0, 70.0]))
        for path in sorted(PROFILES_DIR.glob("*.yaml")):
            hedge = (load_profile(path.stem).get("execution") or {}).get("hedge") or {}
            self.assertFalse({"plan_choice", "plan", "ioc_policy"} & set(hedge), path.stem)
        ex = load_profile("perp_perp_maker_taker_v1_20")["execution"]
        ok = ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "plan_choice": "shadow", "plan": self.PLAN}})
        self.assertEqual(ok.hedge["plan_choice"], "shadow")
        for bad in ({"plan_choice": "on", "plan": self.PLAN}, {"plan_choice": "shadow"}, {"plan": self.PLAN}, {"plan_choice": "shadow", "plan": {**self.PLAN, "caps_bps": [5.0]}},
                    {"plan_choice": "shadow", "plan": {**self.PLAN, "weights": {"tail": 0.1, "residual": 100.0, "deadline": 50.0}}},          # the weights carry no ASSUMED label
                    {"plan_choice": "shadow", "plan": {**self.PLAN, "deadline_s": 0}}, {"plan_choice": "shadow", "plan": {**self.PLAN, "extra": 1}}):
            with self.assertRaises(ExecutionConfigError, msg=str(bad)):
                ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], **bad}})


class Step7dIocPolicyOnTheHedgePath(Scenario):
    """Build instructions of 7 Dec, Step 7d (execution.hedge.ioc_policy shadow | enforce; off in every profile): the latency-aware IOC cap of ems.ioc_policy, through the runtime object the old
    engine built (ems.ioc_runtime.IocRuntime), on the session hedge path. SYNTHETIC flicker law, hand-calculated. The hedge SELLS 2.0 on BINANCE (taker 5 bps); the bid is 99.5 (the fundamental);
    the cap rule's price is the planned 99.0, 50.25 bps through. One attempt (no retry), value when it fails v0 = -10 bps, price model "limit":
        V(d) = P(d) (-d - 5) + (1 - P(d)) (-10),   P(d) = 0.7 + 0.3 (1 - exp(-0.5 d)) for d >= 0
        V(0.05) = 0.707407 x -5.05 - 2.925928 = -6.498335;  V(0.10) = 0.714631 x -5.10 - 2.853688 = -6.498308;  V(0.15) = 0.721677 x -5.15 - 2.783227 = -6.499866
    so the offset is 0.10 bps: 99.5 x (1 - 0.00001) = 99.499005, on the 0.10 grid for a sell (up) = 99.5."""

    _book, BIN = Step3FullBookCostRecord._book, Step3FullBookCostRecord.BIN
    LAW = {"p0": 0.5, "p_plus": 0.2, "p_minus": 0.3, "eta_plus": 1.0, "eta_minus": 0.5}

    def run_hedge(self, mode, law=None):
        import json, tempfile
        from pathlib import Path
        from crypto_stat_arb.ems.ioc_runtime import IocRuntime
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flicker.json"
            path.write_text(json.dumps({"cells": {"sell": {"n": 100, "fit": law or self.LAW}}}))
            ioc = IocRuntime(flicker_path=path, set_name=None, v0_bps=-10.0, phi=0.0, deadline_s=2.0, attempts_cfg="from_latency", cap_buffer_bps=0.0, venues=("binance",))
            self.build(hedge=["ack"], policy=HedgePolicy(**({"ioc_policy": mode, "ioc": ioc} if mode != "off" else {})))
            self.oms._books[("BINANCE", INSTR)] = self._book("BINANCE", self.BIN)
            self.maker_fill("2.0", 5 * S, ExecutionEventType.FILLED)
        (child,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        return child, [e for e in self.ledger.events if e["event_type"] == "HEDGE_CAP_IOC_POLICY"]

    def test_shadow_records_the_policys_limit_and_sends_the_rules_cap(self):
        child, rows = self.run_hedge("shadow")
        (row,) = rows
        self.assertEqual(child.limit_price, Decimal("99.0"))
        self.assertEqual((row["mode"], row["applied"], Decimal(row["rule_cap"]), Decimal(row["policy_limit"]), row["attempts_left"], row["unreachable"]), ("shadow", False, Decimal("99.0"), Decimal("99.5"), 1, False))
        self.assertAlmostEqual(row["offset_bps"], 0.10)
        self.assertAlmostEqual(row["p_fill"], 0.714631, places=6)
        self.assertEqual(row["law"], ["side", 100])                                                   # no hour or volatility cell in the file: the side's law

    def test_enforce_sends_the_policys_limit_never_looser_than_the_rule(self):
        child, (row,) = self.run_hedge("enforce")
        self.assertEqual((child.limit_price, row["applied"]), (Decimal("99.5"), True))

    def test_off_writes_nothing_and_an_unreachable_cap_keeps_the_rules_price(self):
        child, rows = self.run_hedge("off")
        self.assertEqual((child.limit_price, rows), (Decimal("99.0"), []))
        # P(fill at the cap, 50.25 bps) = 0.01 + 0.99 (1 - exp(-0.0001 x 50.25)) = 0.01496, under min_p_at_cap 0.02: no plan; the hedge is still sent, at the rule's cap
        child, (row,) = self.run_hedge("enforce", law={"p0": 0.01, "p_plus": 0.0, "p_minus": 0.99, "eta_plus": 1.0, "eta_minus": 0.0001})
        self.assertEqual((child.limit_price, row["unreachable"], row["applied"], row["offset_bps"]), (Decimal("99.0"), True, False, None))

    def test_the_switch_is_off_by_default_and_needs_its_law_file(self):
        from crypto_stat_arb.ems.config import ExecutionConfig, ExecutionConfigError
        from crypto_stat_arb.ems.ioc_runtime import IocRuntime
        from crypto_stat_arb.ems.layer import hedge_policy_fields
        from new_backtest.profiles import load_profile
        self.assertEqual((HedgePolicy().ioc_policy, HedgePolicy().ioc), ("off", None))
        self.assertNotIn("ioc", hedge_policy_fields({}, 2.0))
        got = hedge_policy_fields({"ioc_policy": "shadow", "flicker_model": "/tmp/law.json", "v0_bps": -8.0, "policy_venues": ["BINANCE"], "max_attempts_cap": 3}, 2.0)
        self.assertIsInstance(got["ioc"], IocRuntime)
        self.assertEqual((got["ioc_policy"], got["ioc"].v0_bps, got["ioc"].venues, got["ioc"].max_attempts_cap, str(got["ioc"].flicker_path)), ("shadow", -8.0, ("binance",), 3, "/tmp/law.json"))
        ex = load_profile("perp_perp_maker_taker_v1_20")["execution"]
        ok = ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], "ioc_policy": "shadow", "flicker_model": "config/law.json", "v0_bps": -8.0}})
        self.assertEqual(ok.hedge["ioc_policy"], "shadow")
        for bad in ({"ioc_policy": "on"}, {"ioc_policy": "shadow"}, {"ioc_policy": "shadow", "flicker_model": "config/law.json"}, {"ioc_policy": "enforce", "v0_bps": -8.0}):
            with self.assertRaises(ExecutionConfigError, msg=str(bad)):
                ExecutionConfig(**{**ex, "hedge": {**ex["hedge"], **bad}})


# ---- 24 Dec (F12d): the restart and kill tests of this file at the pinned profiles' own hedge settings
at_pinned_hedge_settings(PerPairCloseReservation, globals(), tests=("test_case5_a_restart_mid_close_keeps_the_reservation_and_the_close_plan",))
at_pinned_hedge_settings(HedgeDustCarry, globals(), tests=("test_a_restart_keeps_the_balance_and_the_plan_adjustments",))
at_pinned_hedge_settings(LateFillAfterKill, globals(), leave_out=("test_out_of_order_off_by_default_the_late_fill_on_the_closed_plan_is_refused_and_raised_as_before",))   # that one is about the setting being off
