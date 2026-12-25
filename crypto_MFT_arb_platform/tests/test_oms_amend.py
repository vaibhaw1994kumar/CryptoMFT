"""Owner 12 Nov, amend semantics in the core OMS (CR-MQ part 2's order part; shared by the arb and the MM strategy), OFF by default.

AMEND_PENDING: the old order stays live at the old price and its fills count; the new price counts only after the venue CONFIRMS (not when it accepts the request); a reject or a timeout is followed by a query, never a
blind second order; the lineage keeps a late fill on the old order from over-filling the quote; an urgent cancel during a pending amend takes down every order of the lineage; a route that cannot amend falls back to a
cancel and never leaves two live orders. The simulator side (queue_adapter._replace_own) treats any price amend as a loss of queue place, conservatively (labelled in AMEND_CONFIRMED)."""
import sys
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from crypto_stat_arb.execution import (
    CanonicalOrderUpdate, DispatchPolicy, ExecutionEventType, OrderAction, OrderUpdateSource, StrategyDirectedRouter, VenueOrderStatus,
)
from crypto_stat_arb.hedge_lifecycle import HedgePolicy
from crypto_stat_arb.ledger import Ledger
from crypto_stat_arb.models import OrderState, PlanState, Side
from crypto_stat_arb.oms import OMS
from ems_evidence import write_case
from test_fill_triggered import at_pinned_hedge_settings
from test_restart_resilience import INSTR_FT, MS, ScriptedVenue, _cb, _ft_books, _ft_instruments, _ft_opportunity, risk


class AmendVenue:
    """A venue that rests maker orders and answers REPLACE as scripted: confirm (REPLACED + the new order live), accept_only (the gateway accepted the request, nothing confirmed), reject, silent."""

    def __init__(self, venue, mode="confirm"):
        self.venue, self.mode = venue, mode
        self.submits, self.replaces, self.cancels, self.open = [], [], [], {}
        self.status = {}                                   # order id -> (event type, cumulative, price): what a query answers

    def handle(self, req, book):
        if req.action == OrderAction.CANCEL:
            self.cancels.append(req.target_order_id)
            if req.target_order_id in self.open:
                del self.open[req.target_order_id]
                return (_cb(req, ExecutionEventType.CANCELLED),)
            return (_cb(req, ExecutionEventType.REJECTED, reason="cancel target is not open"),)
        if req.action == OrderAction.REPLACE:
            self.replaces.append(req)
            if self.mode == "confirm":
                self.open.pop(req.target_order_id, None); self.open[req.order_id] = req.price
                return (_cb(req, ExecutionEventType.REPLACED), _cb(req, ExecutionEventType.ACKNOWLEDGED))
            if self.mode == "accept_only":
                return (_cb(req, ExecutionEventType.AMEND_ACCEPTED),)
            if self.mode == "reject":
                return (_cb(req, ExecutionEventType.REJECTED, reason="amend rejected: order not modifiable"),)
            if self.mode == "replaced_then_reject":           # the simulated venue's old defect (2i, 17 Nov): the old order is gone, REPLACED is reported, then the replacement is rejected
                self.open.pop(req.target_order_id, None)
                self.status[req.target_order_id] = (ExecutionEventType.CANCELLED, "0", "60060")
                return (_cb(req, ExecutionEventType.REPLACED), _cb(req, ExecutionEventType.REJECTED, reason="no valid book at arrival"))
            return ()                                       # silent
        self.submits.append(req)
        self.open[req.order_id] = req.price
        return (_cb(req, ExecutionEventType.ACKNOWLEDGED),)

    def query_order(self, order_id):
        if order_id in self.status:
            state, cum, price = self.status[order_id]
            return VenueOrderStatus(order_id=order_id, venue=self.venue, instrument_id=INSTR_FT, state=state, cumulative_filled_quantity=Decimal(cum), average_price=Decimal(price), venue_ts_ns=1)
        return VenueOrderStatus(order_id=order_id, venue=self.venue, instrument_id=INSTR_FT, state=None, reason="order unknown to venue")


def stream_update(plan, order, n, state, cum, ts, price="60060"):
    return CanonicalOrderUpdate(update_id=f"up-{order.order_id[-6:]}-{n}", source=OrderUpdateSource.PRIVATE_STREAM, parent_order_id=plan.parent_id, order_id=order.order_id, venue=order.venue,
                                instrument_id=order.instrument_id, state=state, event_ts_ns=ts, observed_ts_ns=ts + 1, sequence=n, cumulative_filled_quantity=Decimal(cum), average_price=Decimal(price))


class AmendTests(unittest.TestCase):
    def setUp(self):
        self.t = 100 * MS

    def build(self, mode="confirm", enabled=True, directory=None, policy=None, hedge_min_notional=None, hedge_script=("fill",), close_pair=False):
        inst = _ft_instruments()
        if hedge_min_notional is not None:                                                  # a hedge-venue minimum notional above one lot, so a one-lot partial fill is dust
            inst._versions[("BINANCE", INSTR_FT)][0] = replace(inst.get("BINANCE", INSTR_FT), min_notional=Decimal(hedge_min_notional))
        self.bybit, self.binance = AmendVenue("BYBIT", mode), ScriptedVenue("BINANCE", list(hedge_script), price="60000")
        self.oms = OMS(inst, risk(), Ledger(), router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=policy or HedgePolicy(retry_limit=1))
        self.oms.amend_enabled = enabled
        self.plan = self.oms.execute(_ft_opportunity(), _ft_books(), maker_venue="BYBIT", **({"close_pair": True} if close_pair else {}))
        self.maker = self.plan.children[0]
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)

    def tearDown(self):
        """Evidence (owner 12 Nov): the stage trace of every amend case, written when the case passed."""
        outcome = getattr(self, "_outcome", None)
        failed = bool(outcome and (getattr(outcome, "errors", None) or getattr(outcome, "failures", None))) if outcome is not None else False
        result = getattr(self._outcome, "result", None) if hasattr(self, "_outcome") else None
        problems = [t for t, _ in (getattr(result, "errors", []) + getattr(result, "failures", []))] if result is not None else []
        if hasattr(self, "oms") and self not in problems:
            write_case("case7_amend_" + self._testMethodName.removeprefix("test_")[:70], self.oms.ledger.events)

    def events(self, *names):
        return [e for e in self.oms.ledger.events if e["event_type"] in names]

    def fills(self):
        return [e for e in self.oms.ledger.events if e["event_type"] == "FILL"]

    def replacement(self):
        return next(x for x in self.plan.children if x.replaces_order_id)

    def test_off_by_default_nothing_is_sent(self):
        self.build(enabled=False)
        self.assertFalse(OMS(_ft_instruments(), risk(), Ledger()).amend_enabled)           # False until a caller sets it
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t), "REFUSED:amend_disabled")
        self.assertEqual(self.bybit.replaces, [])
        self.assertFalse(any(x.replaces_order_id for x in self.plan.children))

    def test_the_old_order_stays_live_at_the_old_price_until_the_venue_confirms(self):
        self.build("accept_only")
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t), "REQUESTED")
        self.assertEqual(self.maker.state, OrderState.AMEND_PENDING)
        self.assertEqual((self.maker.limit_price, self.maker.amend_to_price), (Decimal("60060"), Decimal("60070.0")))      # the old price is the effective one
        self.assertEqual(len(self.events("AMEND_ACCEPTED_NOT_CONFIRMED")), 1)                                                # the request was accepted: that is all
        self.assertEqual(self.events("AMEND_CONFIRMED"), [])
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60080.0"), self.t + MS), "REFUSED:state_amend_pending")   # no second amend while one is pending
        new = self.replacement()
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 5 * MS, price="60070"))      # the venue's own report: the new order is live
        self.assertEqual(len(self.events("AMEND_CONFIRMED")), 1)
        self.assertEqual(self.maker.state, OrderState.CANCELLED)                                                              # the old order is gone, the lineage head is the replacement
        self.assertEqual(new.state, OrderState.ACKNOWLEDGED)
        self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["maker_order_id"], new.order_id)
        self.assertEqual(len(self.bybit.submits), 1)                                                                          # one maker order was ever submitted

    def test_a_replay_with_the_host_queue_is_told_when_the_venue_confirms_an_amend(self):
        """14 Dec (the owner's D4): live, that report owes the venue one question (private_stream: amend_lineage), not with oms.stream_amended_fills. The replay's host takes the same time for it."""
        from types import SimpleNamespace as N
        from crypto_stat_arb.execution import ThrottleAction
        for known, event, told in ((False, ExecutionEventType.ACKNOWLEDGED, ["BYBIT"]), (True, ExecutionEventType.ACKNOWLEDGED, []), (False, ExecutionEventType.AMEND_ACCEPTED, []),
                                   (False, ExecutionEventType.REPLACED, []), (False, ExecutionEventType.REJECTED, [])):
            with self.subTest(known=known, event=event):
                self.build("silent")
                self.oms.stream_amended_fills = frozenset({"BYBIT"}) if known else frozenset()
                self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
                req, asked = self.bybit.replaces[0], []
                self.oms.router.latency_model = N(host={}, host_message=lambda *a: None, host_fill_report=lambda *a, **k: self.fail("no fill"), host_amend_confirmed=asked.append)
                self.oms.router.process_throttled = lambda now: (N(request=req, throttle_action=ThrottleAction.DELIVERED, callbacks=(_cb(req, event),), release_ts_ns=now, deferred=False),)
                self.oms.process_throttled_routes(self.t + 5 * MS)
                self.assertEqual(asked, told)

    def test_a_fill_during_amend_pending_is_booked_once_and_the_residual_hedged_once(self):
        self.build("accept_only")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 1, ExecutionEventType.FILLED, "0.010", self.t + 2 * MS))      # the old order fills while the amend is pending
        self.assertEqual(len([f for f in self.fills() if f.get("order_id") == self.maker.order_id]), 1)                        # booked once
        self.assertEqual(len(self.binance.submits), 1)                                                                          # hedged once, for the filled quantity
        self.assertEqual(self.binance.submits[0].quantity, Decimal("0.010"))
        self.assertEqual(self.oms.ledger.positions[("BYBIT", INSTR_FT)] + self.oms.ledger.positions[("BINANCE", INSTR_FT)], Decimal("0"))      # flat net
        self.assertEqual(len(self.events("AMEND_LINEAGE_COMPLETE_CANCEL")), 1)                                                # the quote is complete: the replacement is taken down, not left to fill again
        new = self.replacement()
        self.assertIn(new.order_id, self.bybit.cancels)
        # a duplicate "Filled" for the old order, and a late fill report on the replacement, change nothing
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 2, ExecutionEventType.FILLED, "0.010", self.t + 3 * MS))
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(len([f for f in self.fills() if f.get("order_id") == self.maker.order_id]), 1)

    def test_a_late_fill_on_the_old_order_reduces_what_the_replacement_may_still_take(self):
        self.build("accept_only")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        new = self.replacement()
        self.assertEqual(self.oms.lineage_remaining(new.order_id), Decimal("0.010"))
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 1, ExecutionEventType.PARTIAL, "0.004", self.t + 2 * MS))      # 0.004 filled on the old order after the amend was sent
        self.assertEqual(self.oms.lineage_remaining(new.order_id), Decimal("0.006"))
        self.assertEqual(self.oms.lineage_remaining(self.maker.order_id), Decimal("0.006"))
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 3 * MS, price="60070"))   # the venue confirms
        self.oms.ingest_order_update(stream_update(self.plan, new, 2, ExecutionEventType.FILLED, "0.006", self.t + 4 * MS, price="60070"))      # and the replacement takes only the rest
        self.assertEqual(self.oms.lineage_remaining(new.order_id), Decimal("0"))
        self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.fills() if f.get("venue") == "BYBIT"), Decimal("0")), Decimal("0.010"))
        self.assertEqual(self.oms.carried_residual_base(), Decimal("0"))

    def test_an_amend_confirmed_after_a_partial_fill_that_was_carried_as_dust_keeps_the_plan_partial(self):
        """Found by the v1_10 case 2i / 2n replays (16 Nov): a partial fill below the hedge minimum is carried (no hedge chain), the quote is then amended; the confirmation moves the quote's head to the replacement, which has no
        fill of its own, and the plan was judged ACKNOWLEDGED, an illegal PARTIAL -> ACKNOWLEDGED. The quote's lineage fill keeps it PARTIAL."""
        self.build("accept_only", policy=HedgePolicy(retry_limit=1, dust_carry="next_hedge"), hedge_min_notional="100")
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 1, ExecutionEventType.PARTIAL, "0.001", self.t + MS))       # 60 USDT of BTC against a 100 USDT minimum: carried
        self.assertEqual(self.binance.submits, [])
        self.assertEqual(self.plan.state, PlanState.PARTIAL)
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t + 2 * MS), "REQUESTED")
        new = self.replacement()
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 5 * MS, price="60070"))
        self.assertEqual(len(self.events("AMEND_CONFIRMED")), 1)
        self.assertEqual((self.maker.state, new.state), (OrderState.CANCELLED, OrderState.ACKNOWLEDGED))
        self.assertEqual(self.plan.state, PlanState.PARTIAL)                              # never back to ACKNOWLEDGED

    def test_an_amend_pending_on_a_part_filled_quote_with_an_acknowledged_hedge_keeps_the_plan_partial(self):
        """Found by the v1_10 case 2i timeout variant (16 Nov): the quote is 0.4 filled, its hedge IOC is acknowledged and not yet filled, an amend is pending (the old order reads AMEND_PENDING, which no plan state maps to):
        the plan was judged by the acknowledged hedge alone, ACKNOWLEDGED, an illegal move back from PARTIAL."""
        self.build("accept_only", hedge_script=("ack",))
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 1, ExecutionEventType.PARTIAL, "0.004", self.t + MS))
        hedges = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertEqual([h.state for h in hedges], [OrderState.ACKNOWLEDGED])
        self.assertEqual(self.plan.state, PlanState.PARTIAL)
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t + 2 * MS), "REQUESTED")
        self.assertEqual(self.maker.state, OrderState.AMEND_PENDING)
        self.oms.ingest_order_update(stream_update(self.plan, hedges[0], 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 3 * MS, price="60000"))   # a report about the hedge while the amend is pending
        self.assertEqual(self.plan.state, PlanState.PARTIAL)

    def test_a_quote_withdrawal_on_an_amended_part_filled_quote_with_an_acknowledged_hedge_keeps_the_plan_partial(self):
        """Found by the sprint 3 FULL stressed walk-forward (4 Dec, rec3v 3 Dec, latency_scale 5): the quote is 0.4 filled, its hedge IOC is acknowledged and not yet filled, the amend is confirmed (the head is
        the replacement, no fill of its own), then quote validity withdraws it: the cancel moves the head to CANCEL_PENDING, which the lineage rule did not count, and the plan was judged by the acknowledged
        hedge alone, ACKNOWLEDGED, an illegal PARTIAL -> ACKNOWLEDGED that stopped the replay."""
        self.build("accept_only", hedge_script=("ack",))
        self.oms.ingest_order_update(stream_update(self.plan, self.maker, 1, ExecutionEventType.PARTIAL, "0.004", self.t + MS))
        hedges = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertEqual([h.state for h in hedges], [OrderState.ACKNOWLEDGED])
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t + 2 * MS), "REQUESTED")
        new = self.replacement()
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 3 * MS, price="60070"))
        self.assertEqual((self.maker.state, new.state), (OrderState.CANCELLED, OrderState.ACKNOWLEDGED))
        self.assertEqual(self.plan.state, PlanState.PARTIAL)
        self.assertTrue(self.oms.withdraw_quote(new.order_id, self.t + 4 * MS, "edge_gone", 0.0))
        self.assertEqual(new.state, OrderState.CANCEL_PENDING)
        self.assertEqual(self.plan.state, PlanState.PARTIAL)                              # never back to ACKNOWLEDGED
        self.assertIn(new.order_id, self.bybit.cancels)

    def test_an_amended_closing_quote_stays_reduce_only_and_its_hedge_too(self):
        """Order 3 B, lineage unchanged: the replacement of a closing quote is reduce-only like the quote, the lineage's fills are counted once and the hedge that follows is reduce-only."""
        self.build("confirm", close_pair=True)
        self.assertTrue(self.maker.reduce_only)
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t), "REQUESTED")
        new = self.replacement()
        self.assertTrue(new.reduce_only)                                                    # the replacement carries the flag
        self.assertTrue(self.oms._hedge_specs[self.plan.parent_id]["close_pair"])
        self.oms.ingest_order_update(stream_update(self.plan, new, 2, ExecutionEventType.FILLED, "0.010", self.t + 5 * MS, price="60070"))
        (hedge,) = [o for o in self.plan.children if o.order_role == "HEDGE"]
        self.assertTrue(hedge.reduce_only)
        self.assertEqual(hedge.quantity, Decimal("0.010"))                                  # hedged = filled, once

    def test_an_amend_timeout_then_a_late_success_makes_no_duplicate(self):
        self.build("silent")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        new = self.replacement()
        self.oms.check_order_deadlines(self.t + 60 * 1_000_000_000)                        # the deadline passes with no answer
        self.assertEqual(len(self.events("AMEND_TIMEOUT")), 1)
        self.assertEqual(new.state, OrderState.TIMED_OUT)                                    # unknown, not failed
        self.bybit.status[self.maker.order_id] = (ExecutionEventType.ACKNOWLEDGED, "0", "60060")   # the venue says the old order is still live at the old price
        self.oms.check_order_deadlines(self.t + 61 * 1_000_000_000)
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)                          # the query answered: the old order is as it was
        self.assertEqual(self.maker.limit_price, Decimal("60060"))
        self.assertEqual(len(self.bybit.submits), 1)                                         # never a second order
        self.assertEqual(len(self.bybit.replaces), 1)
        # the amend succeeds late: the venue's report of the new order live
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 90 * 1_000_000_000, price="60070"))
        self.assertEqual(len(self.events("AMEND_CONFIRMED")), 1)
        self.assertEqual((self.maker.state, new.state), (OrderState.CANCELLED, OrderState.ACKNOWLEDGED))      # exactly one live order
        live = [x for x in self.plan.children if x.order_role == "PRIMARY" and x.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.AMEND_PENDING, OrderState.SENT)]
        self.assertEqual([x.order_id for x in live], [new.order_id])
        self.assertEqual(len(self.bybit.submits), 1)
        # and it fills once, hedged once
        self.oms.ingest_order_update(stream_update(self.plan, new, 2, ExecutionEventType.FILLED, "0.010", self.t + 91 * 1_000_000_000, price="60070"))
        self.assertEqual(len(self.binance.submits), 1)

    def test_a_replaced_report_followed_by_a_reject_of_the_replacement_is_not_a_confirmed_amend(self):
        """2i item 1a (owner 17 Nov): the amend counts only on the venue's report that the replacement is LIVE at the new price. A REPLACED report followed by a reject of the replacement is AMEND_REJECTED, the
        quote's true state comes from a query, and the OMS never shows a live quote the venue does not have."""
        self.build("replaced_then_reject")
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t), "REQUESTED")
        self.assertEqual(self.events("AMEND_CONFIRMED"), [])
        self.assertEqual(len(self.events("AMEND_REJECTED")), 1)
        self.assertEqual(self.replacement().state, OrderState.REJECTED)
        self.oms.check_order_deadlines(self.t + 1 * MS)                                       # the query: the venue no longer has the old order
        self.assertEqual(len(self.events("VENUE_ORDER_QUERY")), 1)
        live = [x for x in self.plan.children if x.order_role == "PRIMARY" and x.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.AMEND_PENDING, OrderState.SENT)]
        self.assertEqual(live, [])                                                            # nothing live in the OMS that the venue does not have
        self.assertEqual(self.bybit.open, {})
        self.assertEqual(len(self.bybit.submits), 1)

    def test_a_replaced_report_alone_does_not_confirm_the_amend(self):
        """2i item 1a: REPLACED says the venue processed the request; the new price counts from the report that the replacement is live (ACKNOWLEDGED, PARTIAL or FILLED)."""
        self.build("accept_only")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        new = self.replacement()
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.REPLACED, "0", self.t + 5 * MS, price="60070"))
        self.assertEqual(self.events("AMEND_CONFIRMED"), [])
        self.assertEqual(self.maker.state, OrderState.AMEND_PENDING)
        self.oms.ingest_order_update(stream_update(self.plan, new, 2, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 6 * MS, price="60070"))
        self.assertEqual(len(self.events("AMEND_CONFIRMED")), 1)
        self.assertEqual((self.maker.state, new.state), (OrderState.CANCELLED, OrderState.ACKNOWLEDGED))

    def test_the_replace_carries_the_venues_book_like_any_order(self):
        """2i item 1b: the REPLACE is routed with the venue's book (the same book a maker submit is routed with), so the venue can judge it at arrival."""
        self.build("confirm")
        seen = []
        real = self.bybit.handle
        self.bybit.handle = lambda req, book: (seen.append((req.action, book)), real(req, book))[1]
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        (action, book), = seen
        self.assertEqual(action, OrderAction.REPLACE)
        self.assertIs(book, self.oms._books[("BYBIT", INSTR_FT)])

    def test_every_amend_timeout_ends_in_a_venue_query_after_the_reconnect_and_before_any_new_decision(self):
        """2i item 2 (owner 17 Nov): a blackholed amend (the request held by the router, the gateway down). The query of the old order may wait for the reconnect, but it is made, and no new decision
        (amend, withdrawal) is taken on that quote before it has answered. Until 17 Nov the disconnect variant of case 2i ended with no query at all."""
        self.build("silent")
        held = {"pending": True, "down": True}
        router = self.oms.router
        real_pending = router.has_pending_order
        router.has_pending_order = lambda order_id: held["pending"] and order_id != self.maker.order_id or real_pending(order_id)
        self.bybit.query_unanswered = lambda now_ns: held["down"]
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        new = self.replacement()
        held["pending"] = False                                                               # the deadline machinery sees the replacement as not in flight long enough to time it out
        self.oms.check_order_deadlines(self.t + 60 * 1_000_000_000)
        self.assertEqual(len(self.events("AMEND_TIMEOUT")), 1)
        held["pending"] = True                                                                # ... then the router holds the blackholed request until the reconnect
        queries = lambda: [e for e in self.events("VENUE_ORDER_QUERY") if e.get("purpose") == "amend_timeout"]
        for k in range(3):
            self.oms.check_order_deadlines(self.t + (61 + k) * 1_000_000_000)
        self.assertEqual(queries(), [])                                                       # waits while the request is in flight
        self.assertFalse(self.oms.withdraw_quote(self.maker.order_id, self.t + 62 * 1_000_000_000, "edge_below_threshold", -1.0))      # no new decision before the query
        self.assertEqual(self.bybit.cancels, [])
        held["pending"] = False                                                               # the reconnect: nothing in flight, the gateway still refuses queries
        self.oms.check_order_deadlines(self.t + 70 * 1_000_000_000)
        self.assertEqual([e["answered"] for e in queries()], [False])                         # asked, unanswered, asked again later; never given up, never sent again
        self.assertFalse(self.oms.withdraw_quote(self.maker.order_id, self.t + 70 * 1_000_000_000, "edge_below_threshold", -1.0))
        held["down"] = False
        self.bybit.status[self.maker.order_id] = (ExecutionEventType.ACKNOWLEDGED, "0", "60060")
        self.oms.check_order_deadlines(self.t + 80 * 1_000_000_000)
        self.assertEqual([e["answered"] for e in queries()], [False, True])
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)                           # the venue's answer: the old order rests at the old price
        self.assertFalse(self.oms.amend_query_owed(self.maker.order_id))
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t + 81 * 1_000_000_000, "edge_below_threshold", -1.0))      # decisions resume after the answer
        self.assertEqual(len(self.bybit.submits), 1)
        self.assertEqual(len(self.bybit.replaces), 1)
        self.assertEqual(self.oms.realism_counters["decisions_held_amend_query_owed"], 2)

    def test_a_lost_amend_followed_by_a_cancel_is_a_timeout_not_a_reject(self):
        """2i item 3 (owner 17 Nov): the venue never received the amend; a cancel sent for the replacement is refused because the venue does not know it, and a query says the same. That is a lost
        amend (AMEND_TIMEOUT, lost), followed by the query of the old order, never AMEND_REJECTED."""
        self.build("silent")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        new = self.replacement()
        self.oms.ingest_order_update(CanonicalOrderUpdate(update_id="q-new", source=OrderUpdateSource.REST_QUERY, parent_order_id=self.plan.parent_id, order_id=new.order_id, venue="BYBIT",
                                                          instrument_id=new.instrument_id, state=ExecutionEventType.REJECTED, event_ts_ns=self.t + MS, observed_ts_ns=self.t + MS,
                                                          cumulative_filled_quantity=Decimal("0"), average_price=Decimal("0"), reason="venue has no record of order"))
        self.assertEqual(self.events("AMEND_REJECTED"), [])
        (timeout,) = self.events("AMEND_TIMEOUT")
        self.assertTrue(timeout["lost"])
        self.bybit.status[self.maker.order_id] = (ExecutionEventType.ACKNOWLEDGED, "0", "60060")
        self.oms.check_order_deadlines(self.t + 2 * MS)
        self.assertEqual([e.get("purpose") for e in self.events("VENUE_ORDER_QUERY")], ["amend_timeout"])
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)

    def test_an_amend_reject_is_followed_by_a_query_not_a_second_order(self):
        self.build("reject")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        self.assertEqual(len(self.events("AMEND_REJECTED")), 1)
        self.assertEqual(self.replacement().state, OrderState.REJECTED)
        self.assertEqual(self.maker.state, OrderState.AMEND_PENDING)                          # still live, still at the old price, until the query answers
        self.bybit.status[self.maker.order_id] = (ExecutionEventType.ACKNOWLEDGED, "0", "60060")
        self.oms.check_order_deadlines(self.t + 1 * MS)
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)
        self.assertEqual(len(self.bybit.submits), 1)

    def test_after_a_reject_and_the_query_the_old_quote_is_checked_for_validity_again(self):
        """EMS note: a rejected amend leaves the OLD quote resting at its old price; once the query confirms it, it is an ordinary resting quote again, so quote validity (withdrawal) applies to it."""
        self.build("reject")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        self.bybit.status[self.maker.order_id] = (ExecutionEventType.ACKNOWLEDGED, "0", "60060")
        self.oms.check_order_deadlines(self.t + 1 * MS)
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t + 2 * MS, "edge_below_threshold", -0.4))
        self.assertEqual(len(self.events("QUOTE_WITHDRAWN")), 1)
        self.assertIn(self.maker.order_id, self.bybit.cancels)

    def test_an_urgent_cancel_during_a_pending_amend_takes_down_both_orders(self):
        self.build("accept_only")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)
        new = self.replacement()
        self.bybit.open[new.order_id] = Decimal("60070")                                     # the venue turns out to have processed the amend
        self.assertTrue(self.oms.urgent_cancel(self.maker.order_id, self.t + MS, "kill_drill"))
        self.assertEqual(len(self.events("QUOTE_URGENT_CANCEL")), 1)
        self.assertIn(self.maker.order_id, self.bybit.cancels)
        self.assertIn(new.order_id, self.bybit.cancels)                                      # the replacement is cancelled too: nothing survives
        self.assertEqual(self.bybit.open, {})
        for x in (self.maker, new):
            self.assertIn(x.state, (OrderState.CANCELLED, OrderState.CANCEL_PENDING))
        self.assertEqual(self.fills(), [])

    def test_a_cancelled_quote_with_a_rejected_replacement_and_no_fill_is_never_read_as_a_filled_plan(self):
        self.build("reject")
        self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t)                # the amend is rejected: the replacement is REJECTED, the old order is queried
        self.bybit.status[self.maker.order_id] = (ExecutionEventType.CANCELLED, "0", "0")          # and the venue says the old order is gone
        self.oms.check_order_deadlines(self.t + 1 * MS)
        self.assertEqual(self.maker.state, OrderState.CANCELLED)
        self.assertNotEqual(self.plan.state, PlanState.FILLED)
        self.assertEqual(self.fills(), [])

    def test_a_route_that_cannot_amend_falls_back_to_a_cancel_and_never_two_live_orders(self):
        from crypto_stat_arb.execution import VenueRouteStatus
        self.build("confirm")
        status = self.oms.router.route_status
        class NoReplace:
            supports_replace = False
        status["BYBIT"] = NoReplace()
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t), "FALLBACK_CANCEL")
        self.assertEqual(self.bybit.replaces, [])                                           # nothing was sent in place of the cancelled order
        self.assertEqual(len(self.bybit.submits), 1)
        self.assertEqual(len(self.events("AMEND_FALLBACK_CANCEL")), 1)
        self.assertIn(self.maker.state, (OrderState.CANCEL_PENDING, OrderState.CANCELLED))
        self.assertFalse(any(x.replaces_order_id for x in self.plan.children))

    def test_a_confirmed_amend_then_a_duplicate_filled_across_the_replacement_is_booked_once(self):
        self.build("confirm")
        self.assertEqual(self.oms.request_amend(self.maker.order_id, Decimal("60070.0"), self.t), "REQUESTED")
        new = self.replacement()
        self.assertEqual((self.maker.state, new.state), (OrderState.CANCELLED, OrderState.ACKNOWLEDGED))
        self.oms.ingest_order_update(stream_update(self.plan, new, 1, ExecutionEventType.FILLED, "0.010", self.t + 2 * MS, price="60070"))
        self.oms.ingest_order_update(stream_update(self.plan, new, 2, ExecutionEventType.FILLED, "0.010", self.t + 3 * MS, price="60070"))      # the venue repeats it
        # the OLD order's last fill report arrives after the replacement already filled (a cancel/fill race on the venue): the whole quote was 0.010, so nothing more is booked or hedged
        self.assertEqual(len(self.binance.submits), 1)
        self.assertEqual(sum(1 for f in self.fills() if f.get("venue") == "BYBIT" and f.get("order_id") == new.order_id), 1)
        self.assertEqual(self.oms.lineage_remaining(self.maker.order_id), Decimal("0"))


class MakerQuoteTests(unittest.TestCase):
    """Owner 13 Nov, CR-MQ part 2 on the ems layer: a market-making quote is a PASSIVE intent with pairing "none" through the existing plan model (one post-only child, no hedge spec), with fills booked
    to inventory, amend through request_amend, and the per-pair inventory cap as the layer's admission gate. Off unless the layer is built with pairing none."""
    CAP = "0.020"

    def build(self, mode="confirm", cap=CAP, risk_mode="enforce"):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        inst = _ft_instruments()
        self.bybit, self.binance = AmendVenue("BYBIT", mode), ScriptedVenue("BINANCE", ["fill"], price="60000")
        self.oms = OMS(inst, risk(), Ledger(), router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.bybit, "BINANCE": self.binance}),
                       dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
        self.oms.amend_enabled = True
        self.layer = ExecutionLayer(ExecutionConfig(pairing="none", quote={"inventory_cap_base": cap}, risk_reservation=risk_mode), instrument=INSTR_FT)
        self.layer.set_risk(lambda: None, lambda: {v: float(self.oms.ledger.positions.get((v, INSTR_FT), Decimal("0"))) for v in ("BYBIT", "BINANCE")})
        self.oms.observer = IntentObserver(self.layer)
        self.t = 100 * MS

    def quote(self, qid="q1", side=Side.BUY, price="60050.0", qty="0.010"):
        return self.oms.execute_quote(quote_id=qid, strategy_id="mm", instrument_id=INSTR_FT, venue="BYBIT", side=side, price=Decimal(price), quantity=Decimal(qty),
                                      books=_ft_books(), observed_ts_ns=self.t)

    def events(self, *names):
        return [e for e in self.oms.ledger.events if e["event_type"] in names]

    def fills(self):
        return [e for e in self.oms.ledger.events if e["event_type"] == "FILL"]

    def no_hedge_anywhere(self):
        self.assertEqual(self.oms._hedge_specs, {})
        self.assertEqual(self.oms.hedge_chains, {})
        self.assertEqual(self.binance.submits, [])
        self.assertEqual(self.events("HEDGE_CHAIN_OPENED", "HEDGE_SPEC", "HEDGE_LOT_RESIDUAL", "HEDGE_LOT_RESIDUAL_ALARM", "RESIDUAL_DETECTED", "RESIDUAL_LIMIT_BREACH", "UNWIND_EXHAUSTED_ALARM"), [])
        self.assertEqual({j["role"] for j in self.layer.journal if j["event"] == "intent"} - {"primary"}, set())      # the layer journal holds no HEDGE and no UNWIND intent

    def test_a_quote_is_one_post_only_child_with_no_hedge_spec(self):
        self.build()
        plan = self.quote()
        self.assertEqual(len(plan.children), 1)
        order = plan.children[0]
        self.assertEqual((order.post_only, order.time_in_force, order.order_role, order.side, order.state), (True, "GTC", "PRIMARY", Side.BUY, OrderState.ACKNOWLEDGED))
        self.assertIn(plan.parent_id, self.oms._quote_plans)
        self.assertEqual(len(self.bybit.submits), 1)
        self.no_hedge_anywhere()
        self.assertTrue(order.intent_id)                                                     # the order carries its layer intent, journaled before it was sent
        self.assertEqual(self.oms.execute_quote.__name__, "execute_quote")
        self.assertEqual(self.oms.carried_residual_base(), Decimal("0"))

    def test_a_fill_is_booked_to_inventory_once_with_no_hedge_and_the_plan_closes(self):
        self.build()
        plan = self.quote()
        order = plan.children[0]
        self.oms.ingest_order_update(stream_update(plan, order, 1, ExecutionEventType.PARTIAL, "0.004", self.t + 2 * MS, price="60050"))
        self.oms.ingest_order_update(stream_update(plan, order, 2, ExecutionEventType.PARTIAL, "0.004", self.t + 3 * MS, price="60050"))      # a repeat of the same report
        self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.fills()), Decimal("0")), Decimal("0.004"))
        self.assertNotEqual(plan.state, PlanState.CLOSED)                                    # still resting
        self.oms.ingest_order_update(stream_update(plan, order, 3, ExecutionEventType.FILLED, "0.010", self.t + 4 * MS, price="60050"))
        self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.fills()), Decimal("0")), Decimal("0.010"))
        self.assertEqual(self.oms.ledger.positions[("BYBIT", INSTR_FT)], Decimal("0.010"))      # inventory, not flat: nothing hedges it
        self.assertEqual((plan.state, plan.terminal_outcome), (PlanState.CLOSED, "QUOTE_FILLED"))
        self.no_hedge_anywhere()
        self.assertEqual(self.oms.carried_residual_base(), Decimal("0"))                      # the quote's fills never count as an arb residual
        snap = self.oms.residual_risk_snapshot()
        self.assertEqual((snap["open_residual_plans"], snap["total_residual_base"]), (0, "0"))

    def test_a_fill_during_amend_pending_is_booked_once_and_the_amended_quote_completes(self):
        self.build("accept_only")
        plan = self.quote()
        old = plan.children[0]
        self.assertEqual(self.oms.request_amend(old.order_id, Decimal("60055.0"), self.t + MS), "REQUESTED")
        self.assertEqual(old.state, OrderState.AMEND_PENDING)
        new = next(x for x in plan.children if x.replaces_order_id)
        self.oms.ingest_order_update(stream_update(plan, old, 1, ExecutionEventType.PARTIAL, "0.004", self.t + 2 * MS, price="60050"))      # the old order fills while the amend is pending
        self.oms.ingest_order_update(stream_update(plan, old, 2, ExecutionEventType.PARTIAL, "0.004", self.t + 3 * MS, price="60050"))      # and the venue repeats the report
        self.assertEqual(len([f for f in self.fills() if f.get("order_id") == old.order_id]), 1)                                              # booked once
        self.oms.ingest_order_update(stream_update(plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 4 * MS, price="60055"))      # the venue confirms the amend
        self.assertEqual(len(self.events("AMEND_CONFIRMED")), 1)
        self.assertNotEqual(plan.state, PlanState.CLOSED)                                    # the replacement is live: the quote is still working (the old order's CANCELLED does not end it)
        self.oms.ingest_order_update(stream_update(plan, new, 2, ExecutionEventType.FILLED, "0.006", self.t + 5 * MS, price="60055"))
        self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.fills()), Decimal("0")), Decimal("0.010"))
        self.assertEqual((plan.state, plan.terminal_outcome), (PlanState.CLOSED, "QUOTE_FILLED"))
        self.assertEqual(self.oms.ledger.positions[("BYBIT", INSTR_FT)], Decimal("0.010"))
        self.no_hedge_anywhere()
        self.assertEqual(len(self.bybit.submits), 1)                                         # one order was ever submitted; the amend was a REPLACE

    def test_a_quote_is_cancelled_and_its_plan_closes_with_nothing_filled(self):
        self.build()
        plan = self.quote()
        order = plan.children[0]
        self.assertTrue(self.oms.urgent_cancel(order.order_id, self.t + MS, "withdraw"))
        self.assertEqual(order.state, OrderState.CANCELLED)
        self.assertEqual((plan.state, plan.terminal_outcome), (PlanState.CLOSED, "QUOTE_ENDED_UNFILLED"))
        self.assertEqual(self.fills(), [])
        self.no_hedge_anywhere()

    def test_the_inventory_cap_refuses_a_quote_that_would_exceed_it_and_leaves_nothing_reserved(self):
        self.build(cap="0.015")
        first = self.quote("q1", qty="0.010")
        self.assertEqual(first.children[0].state, OrderState.ACKNOWLEDGED)
        reserved_before = (dict(self.oms.risk.reserved_position), self.oms.risk.reserved_gross, len(self.layer.reservations.held))
        refused = self.quote("q2", qty="0.010")                                              # 0.010 resting + 0.010 more > 0.015
        self.assertEqual((refused.state, refused.terminal_outcome), (PlanState.CLOSED, "REJECTED"))
        self.assertEqual(self.events("LAYER_RISK_REFUSED")[-1]["reason"].split(": ")[-1], "inventory_cap")
        self.assertEqual(len(self.bybit.submits), 1)                                         # the refused quote was never sent
        self.assertEqual((dict(self.oms.risk.reserved_position), self.oms.risk.reserved_gross, len(self.layer.reservations.held)), reserved_before)
        sell = self.quote("q3", side=Side.SELL, price="60070.0", qty="0.010")                # the other side nets against the resting buy: it is inside the cap
        self.assertEqual(sell.children[0].state, OrderState.ACKNOWLEDGED)
        self.no_hedge_anywhere()

    def test_in_count_mode_the_cap_only_counts(self):
        self.build(cap="0.015", risk_mode="count")
        self.quote("q1", qty="0.010")
        over = self.quote("q2", qty="0.010")
        self.assertEqual(over.children[0].state, OrderState.ACKNOWLEDGED)
        self.assertEqual(self.layer.counts["risk_would_refuse"], 1)

    def test_a_quote_needs_the_layer_with_pairing_none(self):
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
        self.build()
        self.oms.observer = IntentObserver(ExecutionLayer(ExecutionConfig(), instrument=INSTR_FT))      # the arb pairing
        with self.assertRaises(ValueError):
            self.quote()
        self.oms.observer = None
        with self.assertRaises(ValueError):
            self.quote()
        self.assertEqual(self.bybit.submits, [])

    def test_an_arb_package_is_refused_under_pairing_none_and_nothing_is_sent(self):
        """One OMS is a market-making quote book or an arb book: under pairing none the arb entry refuses (the arb gate would otherwise read as the inventory cap)."""
        self.build()
        with self.assertRaises(ValueError):
            self.oms.execute(_ft_opportunity("arb-1"), _ft_books(), maker_venue="BYBIT")
        self.assertEqual((self.bybit.submits, self.binance.submits, self.oms.plans), ([], [], {}))

    def test_the_layer_journals_the_replacements_fills_and_the_cap_counts_each_fill_once(self):
        """Amend replacement orders belong to the quote's intent: the layer's fill total equals the ledger's, and the reservation shrinks with each fill, so the inventory cap neither double counts nor loses a fill."""
        self.build("accept_only", cap="0.015")
        plan = self.quote("q1", qty="0.010")
        old = plan.children[0]
        self.oms.request_amend(old.order_id, Decimal("60055.0"), self.t + MS)
        new = next(x for x in plan.children if x.replaces_order_id)
        self.assertEqual(new.intent_id, old.intent_id)
        self.oms.ingest_order_update(stream_update(plan, old, 1, ExecutionEventType.PARTIAL, "0.004", self.t + 2 * MS, price="60050"))
        self.oms.ingest_order_update(stream_update(plan, new, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.t + 3 * MS, price="60055"))      # confirmed
        self.oms.ingest_order_update(stream_update(plan, new, 2, ExecutionEventType.PARTIAL, "0.003", self.t + 4 * MS, price="60055"))       # the replacement part-fills and keeps resting
        ledger_base = self.oms.ledger.positions[("BYBIT", INSTR_FT)]
        self.assertEqual(ledger_base, Decimal("0.007"))
        self.assertEqual(sum((Decimal(str(f["qty"])) for f in self.layer.fills), Decimal("0")), ledger_base)       # the layer saw both orders' fills
        held = next(iter(self.layer.reservations.held.values()))
        self.assertEqual(round(held.remaining, 9), 0.003)                                                    # 0.010 quoted less the 0.007 filled: what is still resting
        over = self.quote("q2", qty="0.006")                                                                 # 0.007 filled + 0.003 resting + 0.006 = 0.016 > 0.015
        self.assertEqual(over.terminal_outcome, "REJECTED")
        fits = self.quote("q3", qty="0.005")                                                                 # = 0.015
        self.assertEqual(fits.children[0].state, OrderState.ACKNOWLEDGED)

    def test_a_quote_plan_survives_a_restart_as_a_quote_with_no_residual_and_no_unwind(self):
        """The QUOTE_PLAN marker is persisted: after a restart a filled quote is still inventory, never an arb residual (no HEDGE_UNWIND, no UNWIND child, nothing carried)."""
        import tempfile
        from crypto_stat_arb.plan_store import ParentPlanStore
        self.build()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oms.sqlite"
            store = ParentPlanStore(path)
            from crypto_stat_arb.ems.config import ExecutionConfig
            from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
            inst = _ft_instruments()
            bybit = AmendVenue("BYBIT", "confirm")
            oms = OMS(inst, risk(), Ledger(), plan_store=store, router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit, "BINANCE": ScriptedVenue("BINANCE", ["fill"], price="60000")}),
                      dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
            oms.observer = IntentObserver(ExecutionLayer(ExecutionConfig(pairing="none", quote={"inventory_cap_base": "0.020"}), instrument=INSTR_FT))
            plan = oms.execute_quote(quote_id="q1", strategy_id="mm", instrument_id=INSTR_FT, venue="BYBIT", side=Side.BUY, price=Decimal("60050.0"), quantity=Decimal("0.010"), books=_ft_books(), observed_ts_ns=self.t)
            oms.ingest_order_update(stream_update(plan, plan.children[0], 1, ExecutionEventType.PARTIAL, "0.004", self.t + 2 * MS, price="60050"))      # filled in part, still resting
            store.close()
            store = ParentPlanStore(path)
            again = OMS(inst, risk(), Ledger(), plan_store=store, router=StrategyDirectedRouter(inst, adapters={"BYBIT": AmendVenue("BYBIT"), "BINANCE": ScriptedVenue("BINANCE", ["fill"])}),
                        dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
            self.assertIn(plan.parent_id, again._quote_plans)                                                 # the marker came back
            restored = again.plans[plan.parent_id]
            again._recompute_plan_economics(restored, self.t + 3 * MS)
            self.assertEqual(restored.residual_base, Decimal("0.004"))
            again.enforce_residual_limits(self.t + 5 * MS)
            self.assertNotEqual(restored.state, PlanState.HEDGE_UNWIND)
            self.assertEqual([x for x in restored.children if x.order_role == "UNWIND"], [])
            self.assertEqual(again.carried_residual_base(), Decimal("0"))
            self.assertEqual(again.residual_risk_snapshot()["open_residual_plans"], 0)
            store.close()


class N1N2PartAmendAndTimeout(unittest.TestCase):
    """Owner order of 20 Nov (N1, N2; event sequences from the MM session's descriptions, scripted here without ids: the MM session's own sequences are not available to this lane). Both pairings: a
    market-making quote (pairing none, MakerQuoteTests' harness) and an arb maker quote with its hedge (AmendTests' harness). Reproduced on core 776c2a9 before the fix: N1 and N2 on the pairing-none
    quote (illegal PARTIAL -> ACKNOWLEDGED on the amend confirmation; TIMED_OUT -> HEDGE_UNWIND on an amend timeout); neither on the arb quote (N1 fixed there in 8879905; N2: the arb plan's state is
    judged by the maker head, which an unconfirmed replacement is not, so the arb's timeout rule never fired)."""
    T0 = 100 * MS

    def make(self, pairing, mode):
        if pairing == "mm":
            h = MakerQuoteTests("test_a_quote_is_one_post_only_child_with_no_hedge_spec")
            h.build(mode)
            plan = h.quote()
        else:
            h = AmendTests("test_off_by_default_nothing_is_sent")
            h.setUp()
            h.build(mode)
            plan = h.plan
        self.h, self.oms, self.venue, self.plan, self.old = h, h.oms, h.bybit, plan, plan.children[0]
        return self

    def new(self):
        return next(x for x in self.plan.children if x.replaces_order_id)

    def upd(self, order, n, state, cum, dt, price="60060"):
        self.oms.ingest_order_update(stream_update(self.plan, order, n, state, cum, self.T0 + dt, price=price))

    def maker_fills(self):
        return [e for e in self.oms.ledger.events if e["event_type"] == "FILL" and e.get("venue") == "BYBIT"]

    def hedged(self):
        return sum((o.filled_quantity for o in self.plan.children if o.order_role == "HEDGE"), Decimal("0"))

    def never_unwind(self):
        self.assertNotIn(PlanState.HEDGE_UNWIND.value, [t["state"] for t in self.plan.transitions])
        self.assertEqual([o for o in self.plan.children if o.order_role == "UNWIND"], [])

    # ---------------------------------------------------------------- N1
    def test_n1_partial_then_price_amend_stays_partial_through_request_ack_and_completes(self):
        for pairing in ("mm", "arb"):
            with self.subTest(pairing=pairing):
                self.make(pairing, "accept_only")
                self.upd(self.old, 1, ExecutionEventType.PARTIAL, "0.004", MS)
                self.assertEqual(self.plan.state, PlanState.PARTIAL)
                self.assertEqual(self.oms.request_amend(self.old.order_id, Decimal("60070.0"), self.T0 + 2 * MS), "REQUESTED")
                self.assertEqual(self.plan.state, PlanState.PARTIAL)                                  # through the request
                new = self.new()
                self.upd(new, 1, ExecutionEventType.ACKNOWLEDGED, "0", 3 * MS, price="60070")          # the replacement's ack never moves the plan back
                self.assertEqual(self.plan.state, PlanState.PARTIAL)
                self.upd(new, 2, ExecutionEventType.FILLED, "0.006", 4 * MS, price="60070")            # then the full fill
                self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.maker_fills()), Decimal("0")), Decimal("0.010"))
                if pairing == "arb":
                    self.assertEqual(self.hedged(), Decimal("0.010"))                                  # hedged = filled
                self.assertIn(self.plan.state, (PlanState.FILLED, PlanState.CLOSED, PlanState.RECONCILED))
                self.never_unwind()

    def test_n1_partial_then_amend_reject_or_timeout_keeps_the_plan_partial(self):
        for pairing in ("mm", "arb"):
            for mode in ("reject", "silent"):
                with self.subTest(pairing=pairing, mode=mode):
                    self.make(pairing, mode)
                    self.upd(self.old, 1, ExecutionEventType.PARTIAL, "0.004", MS)
                    self.oms.request_amend(self.old.order_id, Decimal("60070.0"), self.T0 + 2 * MS)
                    self.oms.check_order_deadlines(self.T0 + 60 * 1_000_000_000)
                    self.assertEqual(self.plan.state, PlanState.PARTIAL)
                    self.venue.status[self.old.order_id] = (ExecutionEventType.PARTIAL, "0.004", "60060")       # the query: still live at the old price
                    self.oms.check_order_deadlines(self.T0 + 61 * 1_000_000_000)
                    self.assertEqual((self.plan.state, self.old.state), (PlanState.PARTIAL, OrderState.PARTIAL))
                    self.assertEqual(len(self.venue.submits), 1)                                       # never a second order
                    self.never_unwind()

    def test_n1_partial_then_quantity_amend_remaining_is_target_less_filled_never_enlarged(self):
        for pairing in ("mm", "arb"):
            with self.subTest(pairing=pairing):
                self.make(pairing, "confirm")
                self.upd(self.old, 1, ExecutionEventType.PARTIAL, "0.004", MS)
                self.assertEqual(self.oms.request_amend(self.old.order_id, self.old.limit_price, self.T0 + 2 * MS, new_quantity=Decimal("0.012")), "REFUSED:quantity_enlarged")
                self.assertEqual(self.oms.request_amend(self.old.order_id, self.old.limit_price, self.T0 + 2 * MS, new_quantity=Decimal("0.004")), "REFUSED:quantity_at_or_below_filled")
                self.assertEqual(self.oms.request_amend(self.old.order_id, self.old.limit_price, self.T0 + 2 * MS, new_quantity=Decimal("0.008")), "REQUESTED")
                new = self.new()
                self.assertEqual(new.quantity, Decimal("0.004"))                                       # target 0.008 less 0.004 filled
                self.assertEqual(self.venue.replaces[-1].quantity, Decimal("0.008"))                   # the REPLACE carries the new TOTAL
                self.assertEqual(self.plan.state, PlanState.PARTIAL)
                self.assertEqual(self.oms.lineage_remaining(new.order_id), Decimal("0.004"))
                self.upd(new, 2, ExecutionEventType.FILLED, "0.004", 4 * MS)
                self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.maker_fills()), Decimal("0")), Decimal("0.008"))
                if pairing == "arb":
                    self.assertEqual(self.hedged(), Decimal("0.008"))
                    self.assertEqual(self.oms._hedge_specs[self.plan.parent_id]["max_qty"], Decimal("0.008"))
                    self.assertEqual(self.oms.carried_residual_base(), Decimal("0"))
                self.assertIn(self.plan.state, (PlanState.FILLED, PlanState.CLOSED, PlanState.RECONCILED))
                self.never_unwind()

    def test_n1_a_rejected_quantity_amend_leaves_the_quote_its_size(self):
        for pairing in ("mm", "arb"):
            with self.subTest(pairing=pairing):
                self.make(pairing, "reject")
                self.upd(self.old, 1, ExecutionEventType.PARTIAL, "0.004", MS)
                self.oms.request_amend(self.old.order_id, self.old.limit_price, self.T0 + 2 * MS, new_quantity=Decimal("0.006"))
                self.assertEqual(self.oms.lineage_remaining(self.old.order_id), Decimal("0.006"))     # rejected: the quote keeps its 0.010

    def test_n1_a_fill_while_the_amend_is_pending_is_booked_once(self):
        for pairing in ("mm", "arb"):
            with self.subTest(pairing=pairing):
                self.make(pairing, "accept_only")
                self.upd(self.old, 1, ExecutionEventType.PARTIAL, "0.004", MS)
                self.oms.request_amend(self.old.order_id, Decimal("60070.0"), self.T0 + 2 * MS)
                self.upd(self.old, 2, ExecutionEventType.PARTIAL, "0.007", 3 * MS)
                self.upd(self.old, 3, ExecutionEventType.PARTIAL, "0.007", 4 * MS)                     # repeated report
                self.assertEqual(sum((Decimal(str(f["fill_quantity"])) for f in self.maker_fills()), Decimal("0")), Decimal("0.007"))
                self.assertEqual(self.plan.state, PlanState.PARTIAL)
                self.assertEqual(self.oms.lineage_remaining(self.new().order_id), Decimal("0.003"))
                if pairing == "arb":
                    self.assertEqual(self.hedged(), Decimal("0.007"))

    def test_n1_restart_in_the_middle_of_an_amend_keeps_the_lineage_and_the_state(self):
        from crypto_stat_arb.plan_store import ParentPlanStore
        for pairing in ("mm", "arb"):
            with self.subTest(pairing=pairing), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "oms.sqlite"
                inst = _ft_instruments()
                bybit, binance = AmendVenue("BYBIT", "accept_only"), ScriptedVenue("BINANCE", ["fill"], price="60000")
                store = ParentPlanStore(path)

                def oms_with(store, bybit, binance):
                    o = OMS(inst, risk(), Ledger(), plan_store=store, router=StrategyDirectedRouter(inst, adapters={"BYBIT": bybit, "BINANCE": binance}),
                            dispatch_policy=DispatchPolicy.FILL_TRIGGERED, hedge_policy=HedgePolicy(retry_limit=1))
                    o.amend_enabled = True
                    if pairing == "mm":
                        from crypto_stat_arb.ems.config import ExecutionConfig
                        from crypto_stat_arb.ems.layer import ExecutionLayer, IntentObserver
                        o.observer = IntentObserver(ExecutionLayer(ExecutionConfig(pairing="none", quote={"inventory_cap_base": "0.020"}), instrument=INSTR_FT))
                    return o
                oms = oms_with(store, bybit, binance)
                plan = (oms.execute_quote(quote_id="q1", strategy_id="mm", instrument_id=INSTR_FT, venue="BYBIT", side=Side.BUY, price=Decimal("60050.0"), quantity=Decimal("0.010"), books=_ft_books(),
                                          observed_ts_ns=self.T0) if pairing == "mm" else oms.execute(_ft_opportunity(), _ft_books(), maker_venue="BYBIT"))
                old = plan.children[0]
                oms.ingest_order_update(stream_update(plan, old, 1, ExecutionEventType.PARTIAL, "0.004", self.T0 + MS))
                self.assertEqual(oms.request_amend(old.order_id, old.limit_price, self.T0 + 2 * MS, new_quantity=Decimal("0.008")), "REQUESTED")
                new_id = next(x.order_id for x in plan.children if x.replaces_order_id)
                store.close()
                store = ParentPlanStore(path)
                again = oms_with(store, AmendVenue("BYBIT", "accept_only"), ScriptedVenue("BINANCE", ["fill"], price="60000"))
                restored = again.plans[plan.parent_id]
                self.assertEqual(restored.state, PlanState.PARTIAL)
                self.assertEqual(again._lineage_of.get(new_id), old.order_id)                          # the lineage came back
                self.assertEqual(again.lineage_remaining(new_id), Decimal("0.004"))                    # and the pending quantity target with it
                rnew = next(x for x in restored.children if x.order_id == new_id)
                again.ingest_order_update(stream_update(restored, rnew, 1, ExecutionEventType.ACKNOWLEDGED, "0", self.T0 + 5 * MS))
                self.assertEqual(restored.state, PlanState.PARTIAL)                                   # the confirmation after the restart does not move it back
                store.close()

    # ---------------------------------------------------------------- N2
    def test_n2_pairing_none_timeout_then_query_live_the_quote_carries_on_and_keeps_its_reservation(self):
        self.make("mm", "silent")
        held = len(self.h.layer.reservations.held)
        self.oms.request_amend(self.old.order_id, Decimal("60055.0"), self.T0 + 2 * MS)
        self.oms.check_order_deadlines(self.T0 + 60 * 1_000_000_000)
        self.assertEqual(len(self.h.events("AMEND_TIMEOUT")), 1)
        self.venue.status[self.old.order_id] = (ExecutionEventType.ACKNOWLEDGED, "0", "60050")          # the owed query: live at the old price
        self.oms.check_order_deadlines(self.T0 + 61 * 1_000_000_000)
        self.assertEqual((self.plan.state, self.old.state), (PlanState.ACKNOWLEDGED, OrderState.ACKNOWLEDGED))
        self.assertEqual(len(self.h.layer.reservations.held), held)                                    # live: the reservation is kept
        self.never_unwind()
        new = self.new()                                                                              # then live at the NEW price (a late success): the amend is confirmed, still one live order
        self.upd(new, 1, ExecutionEventType.ACKNOWLEDGED, "0", 90 * 1_000_000_000, price="60055")
        self.assertEqual((self.old.state, new.state, self.plan.state), (OrderState.CANCELLED, OrderState.ACKNOWLEDGED, PlanState.ACKNOWLEDGED))
        self.assertEqual(len(self.h.layer.reservations.held), held)
        self.never_unwind()

    def test_n2_pairing_none_timeout_then_query_ended_the_plan_closes_and_releases_and_a_later_ask_is_not_refused(self):
        self.make("mm", "silent")
        self.oms.request_amend(self.old.order_id, Decimal("60055.0"), self.T0 + 2 * MS)
        self.oms.check_order_deadlines(self.T0 + 60 * 1_000_000_000)
        self.venue.status[self.old.order_id] = (ExecutionEventType.CANCELLED, "0", "60050")             # the owed query: ended (the replacement is unknown to the venue)
        self.oms.check_order_deadlines(self.T0 + 61 * 1_000_000_000)
        self.assertEqual(self.plan.state, PlanState.CLOSED)
        self.assertEqual(len([e for e in self.h.events("VENUE_ORDER_QUERY") if e.get("purpose") == "amend_timeout_replacement"]), 1)
        self.assertEqual(({k: v for k, v in self.oms.risk.reserved_position.items() if v}, self.oms.risk.reserved_gross, len(self.h.layer.reservations.held)), ({}, Decimal("0"), 0))     # released
        self.never_unwind()
        for side in (Side.BUY, Side.SELL):
            later = self.h.quote(f"q-{side.value}", side=side, price="60050.0" if side == Side.BUY else "60070.0")
            self.assertEqual(later.children[0].state, OrderState.ACKNOWLEDGED)                        # not refused (no "insufficient base", no stale reservation)

    def test_n2_a_pairing_none_plan_cannot_enter_hedge_unwind(self):
        self.make("mm", "confirm")
        with self.assertRaisesRegex(ValueError, "never enters HEDGE_UNWIND"):
            self.oms._transition(self.plan, PlanState.HEDGE_UNWIND, self.T0 + MS, "test")

    def test_n2_the_arb_pairing_is_unchanged(self):
        self.make("arb", "silent")
        self.oms.request_amend(self.old.order_id, Decimal("60070.0"), self.T0 + 2 * MS)
        self.oms.check_order_deadlines(self.T0 + 60 * 1_000_000_000)
        self.venue.status[self.old.order_id] = (ExecutionEventType.CANCELLED, "0", "60060")
        self.oms.check_order_deadlines(self.T0 + 61 * 1_000_000_000)
        self.assertEqual([t["state"] for t in self.plan.transitions], ["CREATED", "RISK_RESERVED", "DISPATCHED", "ACKNOWLEDGED", "REJECTED"])     # as on 776c2a9
        self.assertEqual([e for e in self.h.events("VENUE_ORDER_QUERY") if e.get("purpose") == "amend_timeout_replacement"], [])


class QuoteBookStrategy:
    """A market-making strategy test double: scripted actions per call, every callback logged."""
    quote_book = True
    strategy_id = "mm"

    def __init__(self):
        self.script, self.log, self.calls = [], [], 0

    def quotes(self, books, now_ns):
        self.calls += 1
        return self.script.pop(0) if self.script else []

    def on_quote_ack(self, quote_id, accepted, reason, ts):
        self.log.append(("ack", quote_id, accepted, reason))

    def on_quote_fill(self, quote_id, qty, price, fee, liquidity, ts):
        self.log.append(("fill", quote_id, qty, price, liquidity))
        self.fees = getattr(self, "fees", []) + [fee]

    def on_quote_closed(self, quote_id, reason, ts):
        self.log.append(("closed", quote_id, reason))

    def on_quote_amend_refused(self, quote_id, reason, ts):
        self.log.append(("amend_refused", quote_id, reason))

    def on_quote_amended(self, quote_id, price, ts):
        self.log.append(("amended", quote_id, price))


class SessionQuoteBookTests(unittest.TestCase):
    """Owner 13 Nov, CR-MQ part 3: a strategy with `quote_book = True` is asked for quote actions inside TradingSession.on_event (replay, live paper and live share that call site) and gets ack / fill / closed
    callbacks keyed by its own quote id. place -> execute_quote, amend -> request_amend, cancel -> the normal urgent cancel, an exit IOC for inventory; the layer's inventory cap and the rate-limit reserve apply."""

    def build(self, *, cap="0.60", cancel_answers=True, risk_mode="enforce"):
        import test_session_breaker as sb
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        self.sb, self.A, self.B = sb, sb.A, sb.B
        parent = self

        class Venue(AmendVenue):
            def handle(self, req, book):
                if req.action == OrderAction.CANCEL and not cancel_answers:
                    self.cancels.append(req.target_order_id)
                    return ()                                                            # the venue has not answered the cancel yet: the order is CANCEL_PENDING and can still fill
                if req.action == OrderAction.SUBMIT and req.time_in_force.value == "IOC":
                    self.submits.append(req)
                    return (_cb(req, ExecutionEventType.FILLED, cum=str(req.quantity), last=str(req.quantity), price=str(req.price)),)
                return super().handle(req, book)

        self.bybit, self.binance = Venue(self.B), Venue(self.A)
        self.strategy = QuoteBookStrategy()
        self.session = TradingSession(sb.CFG, execution_mode=ExecutionMode.INTERNAL_SIMULATION, adapters={self.B: self.bybit, self.A: self.binance}, strategies=[self.strategy],
                                      intent_journal=True, layer_risk_mode=risk_mode, execution_config=ExecutionConfig(pairing="none", quote={"inventory_cap_base": cap}))
        self.session.oms.amend_enabled = True
        sb.with_books(self.session)
        self.t = 10 * 1_000_000_000
        self.tick()                                                                                 # warm-up: both books fresh before the first action
    def tick(self, script=None, step=1000):
        if script is not None:
            self.strategy.script.append(script)
        self.t += step * 1_000_000
        for venue in (self.B, self.A):                                                              # both books fresh at every step (the pre-trade check refuses a stale book)
            self.session.on_event(self.sb.snapshot(venue, self.t, seq=int(self.t / 1_000_000)), gate_allowed=True)

    def act(self, script):
        """The actions go out at one event; the session's latency model releases the order and the venue answers at the NEXT event: two steps, so the callbacks of the action have been delivered."""
        self.tick(script)
        self.tick()

    def plan_of(self, qid):
        return self.session.oms.plans[self.session._quote_book[qid]["parent_id"]]

    def update(self, plan, order, n, state, cum, price="99.5"):
        self.session.oms.ingest_order_update(stream_update(plan, order, n, state, cum, self.t + n, price=price))
        self.tick()

    def fills(self):
        return [e for e in self.session.ledger.events if e["event_type"] == "FILL"]

    def test_a_quote_is_placed_amended_partly_filled_and_cancelled_with_callbacks_keyed_by_its_id(self):
        from crypto_stat_arb.strategy import AmendQuote, CancelQuote, PlaceQuote
        self.build()
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        self.assertEqual(self.strategy.log[0], ("ack", "q1", True, ""))
        self.assertEqual((len(plan.children), plan.children[0].post_only, plan.children[0].state), (1, True, OrderState.ACKNOWLEDGED))
        self.assertEqual(self.session.oms._hedge_specs, {})                                       # a quote has no hedge
        self.act([AmendQuote("q1", Decimal("99.6"))])
        new = next(x for x in plan.children if x.replaces_order_id)
        self.assertEqual((new.limit_price, plan.children[0].state), (Decimal("99.6"), OrderState.CANCELLED))      # REPLACE confirmed: the replacement is the live head
        self.update(plan, new, 1, ExecutionEventType.PARTIAL, "0.2", "99.6")
        self.assertEqual([x for x in self.strategy.log if x[0] == "fill"], [("fill", "q1", Decimal("0.2"), Decimal("99.6"), "MAKER")])
        self.act([CancelQuote("q1")])
        self.assertIn(new.order_id, self.bybit.cancels)
        self.assertEqual(self.strategy.log[-1], ("closed", "q1", "cancelled_after_partial_fill"))
        self.assertEqual(plan.state, PlanState.CLOSED)
        self.assertEqual(self.session.ledger.positions[(self.B, self.session.cfg.instrument_id)], Decimal("0.2"))          # the partial fill is inventory
        self.assertEqual(self.session.oms.carried_residual_base(), Decimal("0"))
        self.assertEqual((self.binance.submits, self.session.oms.hedge_chains), ([], {}))                                      # no hedge was ever sent, no chain exists

    def test_a_late_fill_after_the_cancel_request_is_booked_once_and_reported_once(self):
        from crypto_stat_arb.strategy import CancelQuote, PlaceQuote
        self.build(cancel_answers=False)
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        order = plan.children[0]
        self.act([CancelQuote("q1")])
        self.assertEqual(order.state, OrderState.CANCEL_PENDING)                                   # cancel sent, not answered: still live
        self.update(plan, order, 1, ExecutionEventType.FILLED, "0.5")                              # the fill that raced the cancel
        self.update(plan, order, 2, ExecutionEventType.FILLED, "0.5")                              # and the venue repeats it
        self.assertEqual(len(self.fills()), 1)                                                     # booked once
        self.assertEqual([x for x in self.strategy.log if x[0] == "fill"], [("fill", "q1", Decimal("0.5"), Decimal("99.5"), "MAKER")])      # reported once
        self.assertEqual(self.strategy.log[-1], ("closed", "q1", "filled"))
        self.assertEqual(self.strategy.log.count(("closed", "q1", "filled")), 1)

    def test_the_inventory_cap_refuses_a_quote_with_a_reason_and_nothing_is_sent(self):
        from crypto_stat_arb.strategy import PlaceQuote
        self.build(cap="0.60")
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        self.act([PlaceQuote("q2", self.B, "buy", Decimal("99.4"), Decimal("0.5"))])               # 0.5 resting + 0.5 > 0.60
        self.assertEqual([x for x in self.strategy.log if x[1] == "q2"][0][:3], ("ack", "q2", False))
        closed = [x for x in self.strategy.log if x[0] == "closed" and x[1] == "q2"]
        self.assertTrue(closed and closed[0][2].startswith("rejected:") and "inventory_cap" in closed[0][2], closed)
        self.assertEqual(len(self.bybit.submits), 1)

    def test_an_exit_ioc_reduces_inventory_at_its_cap_and_is_never_blocked_by_the_stops(self):
        from crypto_stat_arb.strategy import ExitInventory, PlaceQuote
        self.build()
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        self.update(plan, plan.children[0], 1, ExecutionEventType.FILLED, "0.5")
        inst = self.session.cfg.instrument_id
        self.assertEqual(self.session.ledger.positions[(self.B, inst)], Decimal("0.5"))
        self.session.flattening = True                                                             # a stop that blocks new quotes
        self.act([ExitInventory("x1", self.B, "sell", Decimal("0.5"), Decimal("99.0"))])
        exit_order = self.plan_of("x1").children[0]
        self.assertEqual((exit_order.order_role, exit_order.time_in_force, exit_order.reduce_only, exit_order.limit_price, exit_order.state), ("UNWIND", "IOC", True, Decimal("99.0"), OrderState.FILLED))
        self.assertEqual(self.session.ledger.positions[(self.B, inst)], Decimal("0"))
        self.assertEqual(self.strategy.log[-1], ("closed", "x1", "filled"))
        self.assertEqual(self.session.oms.carried_residual_base(), Decimal("0"))

    def test_the_shadow_reconciliation_compares_the_fee_of_each_fill_not_the_orders_cumulative_fee(self):
        """Found in the 29 Oct rehearsal: a FILL event's `fee` is the order's cumulative fee, so a second partial fill of one order was flagged as a fee mismatch. The journal now uses `fee_delta`."""
        from crypto_stat_arb.ems.reconcile import reconcile_session
        from crypto_stat_arb.fees import Liquidity
        from crypto_stat_arb.strategy import PlaceQuote
        self.build()
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        self.update(plan, plan.children[0], 1, ExecutionEventType.PARTIAL, "0.2")
        self.update(plan, plan.children[0], 2, ExecutionEventType.FILLED, "0.5")                    # the second fill: 0.3 more, the order's fee is cumulative
        self.assertEqual(len(self.fills()), 2)
        inst = self.session.cfg.instrument_id
        fee_bps = {v: tuple(float(self.session.oms.instruments.fee_rule(v, inst, self.t).effective_bps(liq)[0]) for liq in (Liquidity.MAKER, Liquidity.TAKER)) for v in (self.A, self.B)}
        doc = reconcile_session(self.session, fee_bps=fee_bps)
        self.assertEqual((doc["ok"], doc["problems"].get("fee", [])), (True, []), doc["problems"])
        self.assertAlmostEqual(doc["fees_journal"], doc["fees_engine"], places=9)

    def test_an_exit_refused_by_risk_ends_rejected_and_locks_nothing(self):
        """2i item 4 (owner 17 Nov; MM C2): an exit the risk gates refuse ends with its UNWIND child REJECTED (not CREATED, which counts as live), and nothing of it is counted as an open risk order
        (on spot it locked the base for the rest of the day: every later ask was refused)."""
        from crypto_stat_arb.strategy import ExitInventory, PlaceQuote
        self.build(cap="0.60")
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        self.update(plan, plan.children[0], 1, ExecutionEventType.FILLED, "0.5")
        self.act([ExitInventory("x1", self.B, "sell", Decimal("1.2"), Decimal("99.0"))])        # more than the inventory: the inventory cap refuses it
        exit_plan = self.plan_of("x1")
        self.assertEqual(exit_plan.state, PlanState.CLOSED)
        self.assertEqual([(o.order_role, o.state) for o in exit_plan.children], [("UNWIND", OrderState.REJECTED)])
        self.assertIn("inventory_cap", exit_plan.children[0].reject_reason)
        self.assertEqual(self.session.oms.open_risk_orders(), {})
        self.assertEqual(self.session.oms.locked_balances(), {})
        self.assertEqual(len([e for e in self.session.ledger.events if e["event_type"] == "ORDER_NOT_SENT_REJECTED"]), 1)

    def test_a_live_exit_does_not_lock_its_own_child_on_top_of_its_reservation(self):
        """2i item 4 (owner 17 Nov; MM C3): an exit is covered by its own package reservation; its UNWIND child in flight is not ALSO an open risk order (that counted the same base twice)."""
        from crypto_stat_arb.strategy import ExitInventory, PlaceQuote
        self.build(cap="0.60")
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        self.update(plan, plan.children[0], 1, ExecutionEventType.FILLED, "0.5")
        real = self.bybit.handle
        self.bybit.handle = lambda req, book: () if (req.action == OrderAction.SUBMIT and req.time_in_force.value == "IOC") else real(req, book)       # the exit is sent, not answered yet
        self.act([ExitInventory("x1", self.B, "sell", Decimal("0.5"), Decimal("99.0"))])
        child = self.plan_of("x1").children[0]
        self.assertIn(child.state, (OrderState.SENT, OrderState.CREATED))
        self.assertEqual(self.session.oms.open_risk_orders(), {})
        self.assertTrue(any(r.active for r in self.session.oms.risk.reservations.values() if r.opportunity_id == "x1"))      # it is held by its own reservation

    def test_a_quote_fill_reports_the_fee_of_that_fill_not_the_orders_running_fee(self):
        """2i item 5 (owner 17 Nov; MM C4): on_quote_fill passes the fill's own fee (fee_delta). The second fill of an order reported the order's cumulative fee (54 of 314 MM fills)."""
        from crypto_stat_arb.strategy import PlaceQuote
        self.build()
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        plan = self.plan_of("q1")
        self.update(plan, plan.children[0], 1, ExecutionEventType.PARTIAL, "0.2")
        self.update(plan, plan.children[0], 2, ExecutionEventType.FILLED, "0.5")
        fills = self.fills()
        self.assertEqual(self.strategy.fees, [Decimal(str(f["fee_delta"])) for f in fills])
        self.assertEqual(sum(self.strategy.fees), plan.children[0].fee)
        self.assertNotEqual(self.strategy.fees[1], plan.children[0].fee)

    def test_a_confirmed_amend_is_reported_once_with_the_new_price_and_a_refused_one_never(self):
        """2i item 7 (owner 17 Nov; MM C5): `on_quote_amended(quote_id, price, ts)` when the venue confirms the amend (the replacement live at the new price), once; not on the request, not on a reject."""
        from crypto_stat_arb.strategy import AmendQuote, PlaceQuote
        self.build()
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        self.act([AmendQuote("q1", Decimal("99.6"))])
        self.assertEqual([x for x in self.strategy.log if x[0] == "amended"], [("amended", "q1", Decimal("99.6"))])
        self.bybit.mode = "reject"
        self.act([AmendQuote("q1", Decimal("99.7"))])
        self.tick()
        self.assertEqual([x for x in self.strategy.log if x[0] == "amended"], [("amended", "q1", Decimal("99.6"))])

    def test_a_single_venue_session_quotes_with_no_second_venue(self):
        """2i item 7 (owner 17 Nov; MM C7): `strategy.single_venue: true` declares a one-venue session (the MM had to carry a dormant Binance venue). It needs exactly one venue, quotes on it, and
        refuses to build the default cross-venue strategies; without the flag two venues are still required."""
        import copy
        import json
        from crypto_stat_arb.config import config_from_raw
        from crypto_stat_arb.ems.config import ExecutionConfig
        from crypto_stat_arb.session import ExecutionMode, TradingSession
        from crypto_stat_arb.strategy import PlaceQuote
        import test_session_breaker as sb
        raw = json.loads((Path(__file__).resolve().parents[1] / "config/perp_research.json").read_text())
        one = copy.deepcopy(raw)
        one["strategy"]["venues"], one["strategy"]["single_venue"] = ["BYBIT"], True
        one["fees"] = [f for f in one["fees"] if f.get("venue") != "BINANCE"]
        one["instruments"] = [i for i in one["instruments"] if i.get("venue") != "BINANCE"]
        for key in ("initial_capital_by_venue", "venue_gross_limits", "margin_accounts"):
            one["risk"][key].pop("BINANCE", None)
        one["risk"]["margin"]["venues"].pop("BINANCE", None)
        one["oms"]["residual"]["hedge_venue_priority"] = ["BYBIT"]
        cfg, _ = config_from_raw(one)
        self.assertEqual(cfg.venues, ("BYBIT",))
        strategy = QuoteBookStrategy()
        venue = AmendVenue("BYBIT")
        session = TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, adapters={"BYBIT": venue}, strategies=[strategy], intent_journal=True, layer_risk_mode="enforce",
                                 execution_config=ExecutionConfig(pairing="none", quote={"inventory_cap_base": "0.6"}))
        t = 10 * 1_000_000_000
        for k in range(4):
            t += 1_000_000_000
            if k == 1:
                strategy.script.append([PlaceQuote("q1", "BYBIT", "buy", Decimal("99.5"), Decimal("0.5"))])
            session.on_event(sb.snapshot("BYBIT", t, seq=k + 1), gate_allowed=True)
        self.assertEqual(strategy.log[0], ("ack", "q1", True, ""))
        self.assertEqual(len(venue.submits), 1)
        with self.assertRaisesRegex(ValueError, "no default strategy"):
            TradingSession(cfg, execution_mode=ExecutionMode.INTERNAL_SIMULATION, adapters={"BYBIT": AmendVenue("BYBIT")})
        two = copy.deepcopy(one)
        two["strategy"]["venues"] = ["BYBIT", "BINANCE"]
        with self.assertRaisesRegex(ValueError, "exactly one venue"):
            config_from_raw(two)
        plain = copy.deepcopy(one)
        del plain["strategy"]["single_venue"]
        with self.assertRaisesRegex(ValueError, "at least two distinct venues"):
            config_from_raw(plain)

    def test_a_new_quote_under_a_stop_is_blocked_with_a_reason(self):
        from crypto_stat_arb.strategy import PlaceQuote
        self.build()
        self.session.flattening = True
        self.act([PlaceQuote("q1", self.B, "buy", Decimal("99.5"), Decimal("0.5"))])
        self.assertEqual(self.strategy.log, [("ack", "q1", False, "blocked:flattening"), ("closed", "q1", "blocked:flattening")])
        self.assertEqual(self.bybit.submits, [])

    def test_a_strategy_without_the_exact_opt_in_is_never_called_so_arb_strategies_are_untouched(self):
        self.build()

        class Looks:
            strategy_id = "arb-like"
            quote_book = 1                                                                        # truthy but not True
            def __init__(self):
                self.quotes_called, self.evaluated = 0, 0
            def quotes(self, books, now):
                self.quotes_called += 1
                return []
            def evaluate(self, books, now):
                self.evaluated += 1
                return None
        arb = Looks()
        self.session.strategies.append(arb)
        self.tick()
        self.assertEqual((arb.quotes_called, arb.evaluated), (0, 2))                               # evaluated like any arb strategy (once per book event), never asked for quotes
        self.assertEqual(self.session._quote_book, {})



class CancelRaceVenue(AmendVenue):
    """Owner 23 Nov (the cancel race): the venue rejects the next `rejects` cancels as "not open" although the order is resting (a cancel that overtook its order: Bybit 110001 after an "accepted" create,
    Binance -2011); later cancels work. A query answers what the venue holds: resting (ACKNOWLEDGED, or PARTIAL with `partial` filled), or the scripted terminal state."""

    def __init__(self, venue, rejects=1, partial=None):
        super().__init__(venue, "confirm")
        self.rejects, self.partial = rejects, partial

    def handle(self, req, book):
        if req.action == OrderAction.CANCEL and self.rejects > 0 and req.target_order_id in self.open:
            self.rejects -= 1
            self.cancels.append(req.target_order_id)
            return (_cb(req, ExecutionEventType.REJECTED, reason="cancel target is not open (bybit 110001: order not exists)"),)
        return super().handle(req, book)

    def query_order(self, order_id):
        if order_id in self.open and order_id not in self.status:
            state = ExecutionEventType.PARTIAL if self.partial else ExecutionEventType.ACKNOWLEDGED
            return VenueOrderStatus(order_id=order_id, venue=self.venue, instrument_id=INSTR_FT, state=state, cumulative_filled_quantity=Decimal(self.partial or "0"),
                                    average_price=Decimal("60060") if self.partial else Decimal("0"), venue_ts_ns=1)
        return super().query_order(order_id)


class CancelOwedResend(unittest.TestCase):
    """Owner 23 Nov (the cancel race; owner: "Yes, both"): a cancel the venue rejects while the order stays resting. Off (cancel_owed_resends 0, every profile): today's behaviour, the quote stays up. On: the OMS
    re-sends the owed cancel when the re-query shows the order resting, with a fresh idempotency key, for every caller (validity, book gate, kill switch), then one alarm when the resends are used up."""

    def build(self, resends, rejects=1, partial=None):
        from crypto_stat_arb.execution import OrderTimeoutPolicy
        inst = _ft_instruments()
        self.venue, binance = CancelRaceVenue("BYBIT", rejects, partial), ScriptedVenue("BINANCE", ["fill"], price="60000")
        self.oms = OMS(inst, risk(), Ledger(), router=StrategyDirectedRouter(inst, adapters={"BYBIT": self.venue, "BINANCE": binance}), dispatch_policy=DispatchPolicy.FILL_TRIGGERED,
                       hedge_policy=HedgePolicy(retry_limit=1), order_timeout_policy=OrderTimeoutPolicy(cancel_owed_resends=resends))
        self.plan = self.oms.execute(_ft_opportunity(), _ft_books(), maker_venue="BYBIT")
        self.maker = self.plan.children[0]
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)
        if partial == "half":
            self.venue.partial = str(self.maker.quantity / 2)                               # a resting order with half its size filled
        self.t = 100 * MS + 5 * MS

    def run_queries(self, steps=8):
        for _ in range(steps):
            self.t += 500 * MS
            self.oms.check_order_deadlines(self.t)

    def events(self, kind):
        return [e for e in self.oms.ledger.events if e.get("event_type") == kind and e.get("order_id") == self.maker.order_id]

    def test_off_the_rejected_cancel_is_never_sent_again_and_a_second_withdrawal_is_a_replayed_reject(self):
        self.build(0)
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t, "edge_below_threshold", -1.0))
        self.run_queries()
        self.assertEqual(self.maker.state, OrderState.ACKNOWLEDGED)                       # the re-query found it resting
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t + MS, "edge_below_threshold", -1.0))     # the strategy offers it again ...
        self.assertEqual(self.venue.cancels, [self.maker.order_id])                       # ... but the router replays the first cancel's reply: the venue saw ONE cancel
        self.assertIn(self.maker.order_id, self.venue.open)                               # today's behaviour, kept with the switch off
        self.assertEqual(self.events("CANCEL_OWED"), [])

    def test_on_the_validity_withdrawal_is_re_sent_and_the_quote_ends_cancelled_at_the_venue(self):
        self.build(2)
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t, "edge_below_threshold", -1.0))
        self.run_queries()
        self.assertEqual(self.venue.cancels, [self.maker.order_id] * 2)                   # the rejected one and the re-sent one: the resend REACHED the venue (fresh key) and was honoured
        self.assertNotIn(self.maker.order_id, self.venue.open)
        self.assertEqual(self.maker.state, OrderState.CANCELLED)
        self.assertEqual((len(self.events("CANCEL_OWED")), len(self.events("CANCEL_OWED_RESENT")), len(self.events("CANCEL_OWED_RESOLVED"))), (1, 1, 1))
        self.assertEqual(self.events("CANCEL_OWED_UNRESOLVED"), [])

    def test_on_the_book_gate_and_the_kill_switch_cancels_are_re_sent_too(self):
        for call in (lambda oms, t: oms.cancel_open_orders("book gate", t),
                     lambda oms, t: oms.activate_kill_switch(now_ns=t, reason="test kill", operator_id="test", keep_risk_reducing=True)):
            self.build(2)
            call(self.oms, self.t)
            self.run_queries()
            self.assertNotIn(self.maker.order_id, self.venue.open)                        # E4: before the fix the quote was still resting 5 s after the kill
            self.assertEqual(self.maker.state, OrderState.CANCELLED)
            self.assertEqual(len(self.events("CANCEL_OWED_RESENT")), 1)

    def test_a_resting_partial_order_is_re_sent(self):
        self.build(2, partial="half")
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t, "edge_below_threshold", -1.0))
        self.run_queries()
        self.assertEqual(len(self.events("CANCEL_OWED_RESENT")), 1)
        self.assertNotIn(self.maker.order_id, self.venue.open)

    def test_a_legitimate_reject_sends_nothing_more_and_clears_the_owed_cancel(self):
        self.build(2)
        self.venue.status[self.maker.order_id] = (ExecutionEventType.FILLED, str(self.maker.quantity), "60060")   # the order had filled at the venue before the cancel arrived
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t, "edge_below_threshold", -1.0))
        self.run_queries()
        self.assertEqual(self.venue.cancels, [self.maker.order_id])
        self.assertEqual(self.events("CANCEL_OWED_RESENT"), [])
        self.assertEqual(len(self.events("CANCEL_OWED_RESOLVED")), 1)

    def test_a_venue_that_keeps_rejecting_gets_n_resends_then_exactly_one_alarm(self):
        self.build(2, rejects=10)
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t, "edge_below_threshold", -1.0))
        self.run_queries(12)
        self.assertEqual(len(self.venue.cancels), 3)                                       # the first cancel and two resends, each with its own key (none replayed)
        self.assertEqual(len(self.events("CANCEL_OWED_RESENT")), 2)
        self.assertEqual(len(self.events("CANCEL_OWED_UNRESOLVED")), 1)
        self.assertEqual(self.oms.realism_counters.get("cancel_owed_unresolved"), 1)

    def test_a_withdrawal_of_an_order_not_yet_sent_reports_nothing(self):
        self.build(0)
        self.maker.state = OrderState.CREATED                                             # built, not sent, nothing in the router: there is nothing to cancel yet
        before = len(self.oms.ledger.events)
        self.assertFalse(self.oms.withdraw_quote(self.maker.order_id, self.t, "edge_below_threshold", -1.0))
        self.assertEqual(len(self.oms.ledger.events), before)
        self.assertEqual(self.venue.cancels, [])

    def test_the_key_is_validated_emitted_only_when_set_and_absent_from_every_profile(self):
        from crypto_stat_arb.config import raw_config_from_profile
        from crypto_stat_arb.execution import OrderTimeoutPolicy
        from new_backtest.profiles import load_profile
        with self.assertRaisesRegex(ValueError, "below max_queries"):
            OrderTimeoutPolicy(cancel_owed_resends=3, max_queries=3)
        with self.assertRaisesRegex(ValueError, "below max_queries"):
            OrderTimeoutPolicy(cancel_owed_resends=-1)
        root = Path(__file__).resolve().parents[1] / "profiles"
        for f in sorted(root.glob("*.yaml")):
            self.assertNotIn("cancel_owed_resends", f.read_text(), f.name)



class C4WithdrawDetail(unittest.TestCase):
    """Phase 3 C4 remainder (owner 23 Nov batch): OMS.withdraw_quote's `detail` lands on the QUOTE_WITHDRAWN record (the stale-quote rule's two book ages); without it the record is the old one.
    Borrows AmendTests.build (not its evidence-writing tearDown)."""
    build = AmendTests.build

    def setUp(self):
        self.t = 100 * MS

    def withdrawn(self):
        return [e for e in self.oms.ledger.events if e["event_type"] == "QUOTE_WITHDRAWN"]

    def test_without_detail_the_record_has_no_new_field(self):
        self.build()
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t + MS, "edge_below_threshold", -0.4))
        (rec,) = self.withdrawn()
        self.assertNotIn("book_ages_ms", rec)
        self.assertEqual((rec["reason"], rec["net_edge_bps"]), ("edge_below_threshold", -0.4))

    def test_detail_is_written_on_the_record(self):
        self.build()
        ages = {"maker": 12.5, "hedge": 640.0}
        self.assertTrue(self.oms.withdraw_quote(self.maker.order_id, self.t + MS, "stale_rule:hedge_stale", None, detail={"book_ages_ms": ages}))
        (rec,) = self.withdrawn()
        self.assertEqual(rec["book_ages_ms"], ages)
        self.assertIn(self.maker.order_id, self.bybit.cancels)


# ---- 24 Dec (F12d): the restart tests of this file at the pinned profiles' own hedge settings
at_pinned_hedge_settings(MakerQuoteTests, globals(), tests=("test_a_quote_plan_survives_a_restart_as_a_quote_with_no_residual_and_no_unwind",))
at_pinned_hedge_settings(N1N2PartAmendAndTimeout, globals(), tests=("test_n1_restart_in_the_middle_of_an_amend_keeps_the_lineage_and_the_state",))


if __name__ == "__main__":
    unittest.main()
