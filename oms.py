from __future__ import annotations

from decimal import Decimal
from functools import partial
import json
from pathlib import Path
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
import math
import errno
import sqlite3
import time
from dataclasses import replace
from typing import Any

from .economics import EconomicEventType
from .funding import is_perpetual
from .fees import Liquidity
from .instruments import InstrumentMaster
from .ledger import Ledger, _checked_total
from .models import (
    NOT_SENT,
    ChildOrder,
    Opportunity,
    OrderState,
    ParentPlan,
    PlanState,
    Side,
    TradeEvent,
    stable_id,
)
from .orderbook import BookState, OrderBook
from .ems.intent import ORDER_RISK_CLASSES, PURPOSE_REDUCES_RISK                 # Step 1c (7 Dec): the one "reduces risk" table of the purposes
from .ems.layer import hedge_cap_dynamic, hedge_cap_on_grid, hedge_cap_size_aware, hedge_retry_decision, limit_on_grid      # the hedge cap and retry rules live once, in the execution layer (E0 step b)
from .ems.venue_selector import HEDGE_POLICY_SCHEDULES, adaptive_basis_check, adaptive_child, adaptive_estimates, book_eta, depth_form_eta, hedge_schedule, schedule_refusal      # 9B; 11 Dec: the hedge-leg controller (adaptive_child): the hedge schedule (pure) and its refusal live once, beside the split functions
from .ems.venue_selector import TakerVenue, settle_split_hedge, split_hedge, split_taker          # D4: the split hedge's pieces and its one parent residual (pure); split_taker: the Step 3 full-book cost row
from .hedge_lifecycle import HedgeLifecycle, HedgePolicy, HedgeState
from .venue_semantics_perp import BINANCE as _MKT_BINANCE, BYBIT as _MKT_BYBIT, OKX as _MKT_OKX, classify_reject
from .risk import (
    PreTradeDecision, ReconciliationReport, RiskEngine, VenueRiskSnapshot,
)
from .alignment import CrossVenueEligibilityPolicy
from .plan_store import ParentPlanStore, VenueAccountSnapshot, VenueOrderSnapshot
from .execution import (
    CanonicalOrderUpdate,
    CanonicalOrderRequest,
    ChildDispatchMeasurement,
    DEFERRED_ACTIONS,
    DispatchPolicy,
    OrderTimeoutPolicy,
    PendingRoute,
    ReleasePolicy,
    VenueOrderStatus,
    ExecutionCallback,
    ExecutionEventType,
    OrderAction,
    OrderUpdateSource,
    OrderType,
    MakerTakerIntent,
    RoutingInstruction,
    RoutingResult,
    ResidualPolicy,
    StrategyDirectedRouter,
    ThrottleAction,
    TimeInForce,
    UnwindUrgency,
    VenueRouteStatus,
)


ORDER_STATE_BY_EVENT = {
    ExecutionEventType.ACKNOWLEDGED: OrderState.ACKNOWLEDGED,
    ExecutionEventType.PARTIAL: OrderState.PARTIAL,
    ExecutionEventType.FILLED: OrderState.FILLED,
    ExecutionEventType.REJECTED: OrderState.REJECTED,
    ExecutionEventType.CANCELLED: OrderState.CANCELLED,
    ExecutionEventType.REPLACED: OrderState.SENT,           # 2i item 1a (owner 17 Nov): the venue processed the amend; the replacement counts as live only on the report that it is (ACKNOWLEDGED, PARTIAL, FILLED)
    ExecutionEventType.TIMED_OUT: OrderState.TIMED_OUT,
    ExecutionEventType.SENT: OrderState.SENT,
    ExecutionEventType.CANCEL_REQUESTED: OrderState.CANCEL_PENDING,
    ExecutionEventType.AMEND_REQUESTED: OrderState.AMEND_PENDING,
    ExecutionEventType.AMEND_ACCEPTED: OrderState.SENT,        # a request accepted is not a confirmation: the replacement order stays "sent" until the venue says it is live
}
# Only picks which update's reason is reported; the state itself is resolved from the
# facts (_resolve_order_state).
ORDER_STATE_RANK = {
    OrderState.CREATED: 0,
    OrderState.SENT: 0,
    OrderState.CANCEL_PENDING: 1,
    OrderState.AMEND_PENDING: 1,
    OrderState.ACKNOWLEDGED: 1,
    OrderState.PARTIAL: 2,
    OrderState.TIMED_OUT: 3,
    OrderState.REJECTED: 4,
    OrderState.CANCELLED: 5,
    OrderState.FILLED: 6,
}
SOURCE_RANK = {
    OrderUpdateSource.INTERNAL.value: 0,
    OrderUpdateSource.TIMER.value: 1,
    OrderUpdateSource.ADAPTER_CALLBACK.value: 2,
    OrderUpdateSource.PRIVATE_STREAM.value: 3,
    OrderUpdateSource.REST_QUERY.value: 4,
}
# Owner 23 Nov (restart reconciliation): the venue states in which an order no plan knows, with no fill, is reported only (it cannot have moved the position).
RESTART_REPORT_ONLY_STATES = frozenset({OrderState.CANCELLED, OrderState.REJECTED})
TERMINAL_ORDER_STATES = {
    OrderState.FILLED, OrderState.REJECTED, OrderState.TIMED_OUT, OrderState.CANCELLED
}
# Orders that may still be live at the venue (risk, cancel sweeps, unwind sizing). A cancel
# in flight does not make an order dead: CANCEL_PENDING counts until confirmed.
LIVE_ORDER_STATES = frozenset({
    OrderState.CREATED, OrderState.SENT, OrderState.ACKNOWLEDGED, OrderState.PARTIAL,
    OrderState.CANCEL_PENDING, OrderState.AMEND_PENDING,
})
# Live with nothing filled yet.
UNFILLED_LIVE_ORDER_STATES = frozenset({OrderState.CREATED, OrderState.SENT, OrderState.ACKNOWLEDGED})


def order_may_be_live(plan, order) -> bool:
    """An order that may still be live at a venue: a live state, except a CREATED child of a CLOSED plan (an arb plan refused before sending keeps its child CREATED for identity; it was never sent
    and never will be). The one rule for live_quotes, the SOR parent's expiry report (D7) and the SOR margin room's pending fills."""
    return order.state in LIVE_ORDER_STATES and not (order.state == OrderState.CREATED and plan.state == PlanState.CLOSED)

# Confirmed by the venue and working: a quiet GTC order here is resting, not unknown.
RESTING_ORDER_STATES = frozenset({OrderState.ACKNOWLEDGED, OrderState.PARTIAL})
# OMS02. The lifecycle matches src/new_backtest/order_state_machine.py:
#   CREATED (OMS only: built, not sent)   SENT = SUBMITTED   ACKNOWLEDGED = ACKNOWLEDGED/RESTING
#   PARTIAL = PARTIALLY_FILLED   CANCEL_PENDING = CANCEL_REQUESTED   TIMED_OUT = UNKNOWN
#   FILLED / REJECTED / CANCELLED as there.
# A step outside this table is recorded (ORDER_TRANSITION_UNEXPECTED) but never raised:
# a venue quirk must not stop the session.
ALLOWED_ORDER_TRANSITIONS: dict[OrderState, frozenset[OrderState]] = {
    OrderState.CREATED: frozenset(set(OrderState) - {OrderState.CREATED}),   # reports may overtake SENT
    OrderState.SENT: frozenset({
        OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.FILLED, OrderState.REJECTED,
        OrderState.CANCELLED, OrderState.CANCEL_PENDING, OrderState.TIMED_OUT,
    }),
    OrderState.ACKNOWLEDGED: frozenset({
        OrderState.PARTIAL, OrderState.FILLED, OrderState.CANCELLED, OrderState.CANCEL_PENDING,
        OrderState.TIMED_OUT, OrderState.AMEND_PENDING,
    }),
    OrderState.PARTIAL: frozenset({
        OrderState.FILLED, OrderState.CANCELLED, OrderState.CANCEL_PENDING, OrderState.TIMED_OUT, OrderState.AMEND_PENDING,
    }),
    OrderState.AMEND_PENDING: frozenset({       # the old order stays live: it can fill, be cancelled, be replaced (CANCELLED) or, after a venue query, be found unchanged
        OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.FILLED, OrderState.CANCELLED, OrderState.CANCEL_PENDING, OrderState.TIMED_OUT,
    }),
    OrderState.CANCEL_PENDING: frozenset({
        OrderState.CANCELLED, OrderState.FILLED, OrderState.PARTIAL, OrderState.ACKNOWLEDGED,
        OrderState.REJECTED,       # a cancel raced the submit and the venue refuses the submit (R5; 11 Nov: no longer an unexpected transition)
        OrderState.TIMED_OUT,      # PARTIAL / ACKNOWLEDGED: a venue query says the cancel did not take
    }),
    OrderState.TIMED_OUT: frozenset({      # later venue evidence clears an unknown state (D-04)
        OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.FILLED, OrderState.REJECTED,
        OrderState.CANCELLED, OrderState.CANCEL_PENDING,
    }),
    OrderState.CANCELLED: frozenset({OrderState.FILLED}),     # a late fill completing the order
    OrderState.FILLED: frozenset(),
    OrderState.REJECTED: frozenset(),
}
VENUE_SOURCES = frozenset({
    OrderUpdateSource.ADAPTER_CALLBACK.value, OrderUpdateSource.PRIVATE_STREAM.value,
    OrderUpdateSource.REST_QUERY.value,
})
ALLOWED_PLAN_TRANSITIONS = {
    PlanState.CREATED: {PlanState.RISK_RESERVED, PlanState.REJECTED},
    PlanState.RISK_RESERVED: {PlanState.DISPATCHED, PlanState.REJECTED},
    PlanState.DISPATCHED: {
        PlanState.ACKNOWLEDGED, PlanState.PARTIAL, PlanState.FILLED,
        PlanState.REJECTED, PlanState.TIMED_OUT,
    },
    PlanState.ACKNOWLEDGED: {
        PlanState.PARTIAL, PlanState.FILLED, PlanState.REJECTED, PlanState.TIMED_OUT,
    },
    PlanState.PARTIAL: {
        PlanState.FILLED, PlanState.REJECTED, PlanState.TIMED_OUT,
        PlanState.HEDGE_UNWIND,
    },
    PlanState.FILLED: {PlanState.RECONCILED},
    PlanState.REJECTED: {
        PlanState.FILLED, PlanState.HEDGE_UNWIND, PlanState.RECONCILED,
    },
    PlanState.TIMED_OUT: {
        PlanState.FILLED, PlanState.REJECTED, PlanState.HEDGE_UNWIND,
        PlanState.RECONCILED,
    },
    PlanState.HEDGE_UNWIND: {PlanState.RECONCILED},
    PlanState.RECONCILED: {PlanState.CLOSED},
    PlanState.CLOSED: set(),
}
_BEFORE_DISPATCH = frozenset(s.value for s in (PlanState.CREATED, PlanState.RISK_RESERVED, PlanState.REJECTED, PlanState.RECONCILED, PlanState.CLOSED))     # all a plan refused before dispatch passes through


class DeterministicMatcher:
    """Simulated fill engine with intra-sequence liquidity overlay.

    Two fill calls within the same book sequence cannot draw against the same
    resting size. The overlay resets automatically when ``book.sequence`` advances,
    and the canonical ``OrderBook`` is never mutated.
    """

    def __init__(self) -> None:
        self._overlay: dict[tuple[str, str, int | None], dict[Decimal, Decimal]] = {}

    def fill(self, order: ChildOrder, book: OrderBook) -> None:
        seq_key = (book.venue, book.instrument_id, book.sequence)
        consumed = self._overlay.setdefault(seq_key, {})
        # Evict stale sequences for this (venue, instrument_id) pair.
        for stale in [
            k for k in list(self._overlay)
            if k[0] == book.venue and k[1] == book.instrument_id and k != seq_key
        ]:
            del self._overlay[stale]

        levels = book.asks if order.side == Side.BUY else book.bids
        prices = sorted(levels) if order.side == Side.BUY else sorted(levels, reverse=True)
        remaining = order.quantity
        notional = Decimal("0")
        filled = Decimal("0")
        for price in prices:
            if order.side == Side.BUY and price > order.limit_price:
                break
            if order.side == Side.SELL and price < order.limit_price:
                break
            available = levels[price] - consumed.get(price, Decimal("0"))
            if available <= 0:
                continue
            take = min(remaining, available)
            consumed[price] = consumed.get(price, Decimal("0")) + take
            filled += take
            notional += take * price
            remaining -= take
            if remaining == 0:
                break

        order.filled_quantity = filled
        order.average_price = notional / filled if filled else Decimal("0")
        if filled == 0:
            order.state = OrderState.REJECTED
            order.reject_reason = "no executable liquidity"
        elif filled < order.quantity:
            order.state = OrderState.PARTIAL
        else:
            order.state = OrderState.FILLED


def instrument_assets(instruments: InstrumentMaster, venue: str, instrument_id: str) -> tuple[str, str]:
    """(position asset, quote asset) a fill moves: base for spot, the contract for a perp.

    Raises ValueError for instruments absent from the master so that a fill
    against an unknown or misconfigured instrument blocks accounting rather than
    silently posting to a wrong asset.
    """
    try:
        spec = instruments.get(venue, instrument_id)
    except (KeyError, ValueError):
        raise ValueError(
            f"instrument {venue}/{instrument_id} is not in the instrument master; "
            "register it before accepting fills"
        )
    if is_perpetual(spec.product_type):
        # A perp position is a contract balance, never spot base.
        return spec.instrument_id, spec.settlement_asset or spec.quote
    return spec.base, spec.quote


class OMS:
    def __init__(
        self,
        instruments: InstrumentMaster,
        risk: RiskEngine,
        ledger: Ledger,
        matcher: DeterministicMatcher | None = None,
        eligibility_policy: CrossVenueEligibilityPolicy | None = None,
        router: StrategyDirectedRouter | None = None,
        plan_store: ParentPlanStore | None = None,
        dispatch_policy: DispatchPolicy = DispatchPolicy.DETERMINISTIC_SEQUENTIAL,
        execution_clock_ns: Callable[[], int] | None = None,
        residual_policy: ResidualPolicy | None = None,
        order_owner_guard: Callable[[], None] | None = None,
        new_risk_guard: Callable[[], None] | None = None,
        order_timeout_policy: OrderTimeoutPolicy | None = None,
        hedge_policy: HedgePolicy | None = None,
        release_policy: ReleasePolicy | None = None,
    ):
        self.instruments = instruments
        self.risk = risk
        self.ledger = ledger
        if getattr(risk, "ledger", None) is None:
            risk.ledger = ledger  # live balances for inventory admission
        # Economic ledger: which assets an instrument's fills and fees move.
        ledger.asset_resolver = self._assets
        if getattr(risk, "instruments", None) is None:
            risk.instruments = instruments   # tiered margin admission (margin.py)
        if getattr(risk, "locked_provider", "absent") is None:
            risk.locked_provider = self.locked_balances   # ECO05: open orders lock funds
        # Fee pricing per fill delta (ECO01): what has been priced already,
        # the liquidity of each order's latest fill, and reporting-currency
        # prices for fees charged in a third token (e.g. BNB).
        self._fee_priced: dict[str, tuple[Decimal, Decimal]] = {}
        self._fee_sign_conflicts: set[str] = set()          # owner 24 Nov: orders whose venue-reported fee had the other sign than the booked one (recorded once)
        self._order_liquidity: dict[str, str] = {}
        self.asset_prices: dict[tuple[str, str], Decimal] = {}
        self.matcher = matcher or DeterministicMatcher()
        self.router = router or StrategyDirectedRouter(instruments)
        self.release_policy = release_policy or ReleasePolicy()
        self.router.release_revalidator = self._revalidate_queued       # EMS01: every queued request is re-checked when it is released
        self.plan_store = plan_store
        self.dispatch_policy = dispatch_policy
        self.execution_clock_ns = execution_clock_ns
        self.residual_policy = residual_policy or ResidualPolicy(
            max_residual_base=risk.limits.max_residual_base,
            max_residual_age_ns=5_000_000_000,
        )
        self.order_owner_guard = order_owner_guard
        self.new_risk_guard = new_risk_guard
        self.order_timeout_policy = order_timeout_policy or OrderTimeoutPolicy()
        # order_id -> [next_check_ts_ns, queries_sent, parent_id]
        self._report_deadlines: dict[str, list] = {}
        # 2i item 2 (owner 17 Nov): an amend whose outcome is unknown (timed out, or lost) OWES a venue query about the quote's old order: [due_ns, parent_id, replacement_id, why]. It is made once nothing
        # the router holds for either order is still in flight (a blackholed request waits for the reconnect), retried while the venue does not answer, and no new decision (amend, withdrawal) is
        # taken on that quote until it has answered.
        self._amend_query_owed: dict[str, list] = {}
        self._gateway_owed: set[str] = set()                    # 13 Dec (C3): orders owed an immediate venue query whose own request is still out; empty without the gateway
        self._ask_again: set[str] = set()                      # 13 Dec (C3): orders owed a question while an older one about them was already out: its answer does not settle it; empty without the gateway
        self._requery_orders: set[str] = set()
        self._reject_after_fill_alarmed: set[str] = set()
        # UNWIND_EXHAUSTED_ALARM: parent_id -> alarm payload. Persistent: blocks new risk until reset_unwind_exhausted_alarm().
        self.unwind_exhausted_alarms: dict[str, dict[str, object]] = {}
        self.exhausted_flatten_owner: dict[str, dict[str, object]] = {}      # owner 3 Dec (item 3): exhausted plan -> who flattens its residual ("breaker" or "kill"): one owner each
        self._exhausted_flatten_plans: set[str] = set()
        self._residual_event_last: dict[str, dict[str, tuple]] = {}         # queue item 4: the last RESIDUAL_* key per plan and kind (events_on_change only)
        # OWN-1 (owner 2 Dec; switch own_take_decisions, OFF): book -> a read-only view of it net of our own withheld takes (orderbook.NetBook), read by the hedge cap's touch and reach and by the
        # residual unwind. None (every profile): the public book, as today. Set by whoever owns the simulated venue adapters (the session replay); a real venue has none.
        self.net_book = None
        # Build instructions of 7 Dec, Step 3c (hedge_policy.full_book_cost record only): (venue, consumed side "bid"/"ask", now_s, core books) -> the depth-quality tracker's gap record for that side
        # (VenueState.gap_depth), or None. Set by the strategy runner, which owns the trackers and the view books; None = no gap class in the row.
        self.depth_gap_of = None
        # Build instructions of 7 Dec, Step 7 (execution.hedge.plan_choice; nothing below is touched with the switch off). hedge_venue_reasons: an optional callable(side, qty, now_ns) ->
        # {venue: [reasons]}, the venues the session's hedge-role checks refuse now (set by the session; None = only this OMS's own refusals drop a venue). _chain_plan: chain id -> the price cap
        # an ENFORCED plan gave that chain (the hedge cap is never looser than it). _chain_plan_record / hedge_plan_now: the plan choice of the chain being dispatched, read by the session's
        # route inputs so the hash-chained route record carries it.
        self.hedge_venue_reasons = None
        self._chain_plan: dict[str, Decimal] = {}
        self._chain_plan_record: dict[str, dict] = {}
        self.hedge_plan_now = None
        # Owner 30 Nov (H04 case B, R1/R2; residual_policy.unwind_no_venue_alarm, OFF): since when every unwind venue of a plan is untradable, the plans alarmed in the current episode, and the
        # "exposure open, not flattened" records written at the kill switch (parent_id -> record; the run report reads it).
        self._no_venue_since: dict[str, int] = {}
        self._no_venue_alarmed: set[str] = set()
        self._flat_venue_alarmed: set[str] = set()                         # Part 1.1: plans whose unwind went to a venue other than the maker venue (alarm recorded once)
        self.parent_of_plan: dict[str, str] = {}                            # SOR AND DESK ORDER (owner 5 Dec) part 2: plan parent_id -> its parent order (a parent's increments only; empty today)
        self._parent_residual_breach: dict[str, str] = {}                  # parent order -> breach kind, while it lasts (holds new risk)
        self.impact_model = None                                           # Step 5c (8 Dec): (CurveImpact, depth_k_bps, label) set by a replay with a level-2+ impact curve; None = impact stays "missing"
        self._vol_1s: dict = {}                                             # 8 Dec gaps, batch 5: venue -> the last 60 one-second |mid changes| in bps (estimate on only)
        self._after_send: list = []                                        # 31 Dec (oms.hedge_records_after_send, OFF): (name, ts_ns, write) of the records that wait for a hedge's hand-over
        self.hold_rows = None                                              # 31 Dec (the same switch): a paper or order session's hook, True = keep the rows for its files, False = write them
        self._rows_held = False
        self._chain_first_result: dict = {}                                 # 8 Dec gaps, batch 5: chain id -> "hedged" | "failed", the first result of each hedge chain (estimate on only)
        self._regime_now: dict = {}                                        # Step 5c (8 Dec): venue -> (second, previous mid, (volatility, spread, liquidity)); filled only when the cost table has regime cuts
        self.purpose_of = None                                             # SOR AND DESK ORDER (owner 5 Dec) part 1: (plan, order) -> the parent order's purpose for this child; None (every session today) = no purpose on any request
        self.exposure_open_not_flattened: dict[str, dict[str, object]] = {}
        self._late_fill_alerted: set[str] = set()
        self._residual_breach_since: dict[str, int] = {}
        self._residual_next_check: dict[str, int] = {}
        self._reconciliation_retry: set[str] = set()
        self._deferred_close: dict[str, tuple[str, tuple[str, ...]]] = {}
        self.hedge_policy = hedge_policy or HedgePolicy()
        if self.hedge_policy.dust_carry not in ("off", "next_hedge"):
            raise ValueError(f"hedge dust_carry must be off or next_hedge, got {self.hedge_policy.dust_carry!r}")
        # Owner 16 Nov (hedge dust carry; hedge_faults.dust_carry next_hedge, OFF by default: every structure below stays empty and no rule reads it). _dust: (hedge venue, instrument) -> the signed carried EXPOSURE
        # (base, + long) that was too small to hedge, with the time it became non-zero and its alarm flag. _dust_plan_adj: plan -> signed exposure moved out of the plan (carried) or into it (taken into its hedge):
        # plan.residual_base = raw residual + adj, and the adjustments sum to MINUS the balance, so the dust is counted once, in the balance, and every residual rule reads a plan without it.
        self.dust_on = self.hedge_policy.dust_carry == "next_hedge"
        # 9B (owner 25 Nov; HedgePolicy.schedule, "fast" by default: the structures below stay empty and no rule reads them). _hedge_sched: plan -> the pieces of its maker fills' hedges not yet opened,
        # [due_ns, qty, start_ns] each. A piece is NOT requested until it opens (spec["requested_qty"] grows then), so a restart sees it as never sent: the plan's residual then goes to the ordinary unwind.
        self.sched_on = self.hedge_policy.schedule != "fast"
        if self.hedge_policy.schedule not in HEDGE_POLICY_SCHEDULES:
            raise ValueError(f"hedge schedule must be one of {HEDGE_POLICY_SCHEDULES}, got {self.hedge_policy.schedule!r}")
        if self.sched_on:
            if self.hedge_policy.schedule_round_trip_s is None or not self.hedge_policy.schedule_round_trip_s > 0:
                raise ValueError("hedge schedule needs schedule_round_trip_s > 0 (the refusal checks the last piece's send plus one round trip against the limits)")
            if self.dust_on:
                raise ValueError("hedge schedule with dust_carry next_hedge is not built (9B): use one or the other")
        self._hedge_sched: dict[str, list[list[Any]]] = {}
        self.sched_stats: dict[str, int] = {"schedules": 0, "refused": 0, "pieces_opened": 0, "pieces_cancelled": 0}
        # D4 (owner 26 Nov "Yes, build D4"; HedgePolicy.split_venues, empty by default: the structures below stay empty and no rule reads them). A plan's hedge spec carries "split" when it is split; each
        # piece is an ordinary hedge chain bound to its venue (HedgeLifecycle.venue). _split_handed: plan -> chains whose unhedged residual was handed to a retry on the venues left; _split_unwind: plans whose
        # split settled to the ordinary unwind; _split_restored: plans recovered after a restart (no piece is re-split: what is left goes to the unwind).
        self.split_on = bool(self.hedge_policy.split_venues)
        if self.split_on:
            if len(self.hedge_policy.split_venues) < 2:
                raise ValueError("hedge split needs at least two split venues (a split that cannot split is the fixed route under another name)")
            if self.sched_on or self.dust_on:
                raise ValueError("hedge split with a hedge schedule (9B) or dust_carry next_hedge is not built (D4): one switch at a time")
        self._split_groups: dict[str, str] = dict(self.hedge_policy.split_groups)
        # 8 Dec audit gap 7e (execution.hedge.plan.enforce_scope plan; "cap" or absent = as before): enforce SENDS the winning plan: one hedge chain per venue piece, bound to its venue, at the plan's
        # price limit (never looser than the rule's cap), the first chunk now and each later chunk as a scheduled row (the 9B rows, [due, qty, start, bind, limit]). TEST profiles only (enforce).
        self.plan_scope = self.hedge_policy.plan_choice == "enforce" and (self.hedge_policy.plan or {}).get("enforce_scope", "cap") == "plan"
        if self.plan_scope and (self.split_on or self.sched_on):
            raise ValueError("execution.hedge.plan.enforce_scope plan with a hedge split (D4) or a hedge schedule (9B) is not built: one switch at a time")
        # Optimal-execution order of 11 Dec (HedgePolicy.adaptive_schedule, "off" by default: everything below stays None / empty and no rule reads it). The hedge-leg controller: a 30 s volatility
        # tracker of each venue's mid (strategies/edge.AdverseFeatures, fed by on_book_update), the last kappa inputs per plan (change band), counters. enforce writes rows in the scheduled-row list
        # ([due_ns, remaining not yet requested, clock start ns, "adaptive", state, already requested]); shadow writes no row and no timer.
        self.adaptive_on = self.hedge_policy.adaptive_schedule != "off"
        self.adaptive_enforce = self.hedge_policy.adaptive_schedule == "enforce"
        self._adaptive_vol = None
        self._adaptive_prev: dict[str, dict] = {}
        self.adaptive_stats: dict[str, int] = {"decisions": 0, "ok": 0, "fallback": 0, "pieces_opened": 0, "one_shot": 0}
        if self.hedge_policy.adaptive_schedule not in ("off", "shadow", "enforce"):
            raise ValueError(f"hedge adaptive_schedule must be off, shadow or enforce, got {self.hedge_policy.adaptive_schedule!r}")
        if self.adaptive_on:
            if not isinstance(self.hedge_policy.adaptive_settings, dict):
                raise ValueError("hedge adaptive_schedule needs its settings (execution.hedge.adaptive_schedule_settings)")
            if self.split_on or self.plan_scope:
                raise ValueError("hedge adaptive_schedule with a hedge split (D4) or plan enforce_scope plan is not built (11 Dec): one switch at a time")
            if self.adaptive_enforce and self.sched_on:
                raise ValueError("hedge adaptive_schedule enforce replaces the fixed schedule (its fallback is fast): not with a 9B schedule; shadow records beside one")
            if self.adaptive_enforce:                                    # G8 / G1e (Block G, 11 Dec): also for an OMS built without ExecutionConfig (the config check is the same rule)
                st = self.hedge_policy.adaptive_settings
                b = st.get("eta0_basis")
                chk = adaptive_basis_check(b, sigma0_basis=st.get("sigma0_basis"), risk_basis="outright", dt_s=float(st["dt_s"]), venues=[b["venue"]] if isinstance(b, dict) else [], side="both",
                                           delta=float(st.get("delta", 1.0)), eta_source=st.get("eta_source", "book"))      # side both: a one-sided basis is refused (owner 12 Dec)
                if chk["enforce_refusal"]:
                    raise ValueError(f"hedge adaptive_schedule enforce refused: {chk['enforce_refusal']} (Block G, 11 Dec); use shadow")
            from .strategies.edge import AdverseFeatures
            self._adaptive_vol = AdverseFeatures(30.0)
        self.sched_rows = self.sched_on or self.plan_scope or self.adaptive_enforce          # the scheduled-row structures are read when one of them writes them (empty otherwise: as before)
        self.plan_stats: dict[str, int] = {"dispatched": 0, "venue_pieces": 0, "chunks_scheduled": 0, "fixed_one_shot": 0, "below_lot": 0}
        self._split_handed: dict[str, set[str]] = {}
        self._split_unwind: set[str] = set()
        self._split_restored: set[str] = set()
        self._split_rounds: dict[str, int] = {}
        self.split_stats: dict[str, int] = {"splits": 0, "pieces": 0, "one_venue": 0, "no_usable_venue": 0, "below_minimum": 0, "settled_hedged": 0, "retries": 0, "unwinds": 0,
                                            "correlated": 0, "over_hedged": 0, "restored_no_resplit": 0}
        self._dust: dict[tuple[str, str], dict[str, Any]] = {}
        self._dust_plan_adj: dict[str, Decimal] = {}
        self._dust_host_plans: set[str] = set()
        self._dust_last_plan: dict[tuple[str, str], str] = {}
        self._dust_breach_recorded: set[str] = set()
        self.dust_stats: dict[str, Any] = {"carried_events": 0, "max_abs_base": Decimal("0"), "oldest_age_s": 0.0, "hedges_with_dust": 0, "host_plans": 0, "alarms": 0}
        # F06 (owner 20 Nov; hedge_faults.dust_max_notional_usdt / dust_max_age_s, both absent = no bound, every structure below stays empty): the AGGREGATE dust bound. None = not reached; else the episode
        # (since, reasons). While it is reached the session sends no new quote and the resting opening quotes were withdrawn once; hedges, unwinds and closing quotes continue.
        self.dust_bound_on = self.dust_on and (self.hedge_policy.dust_max_notional_usdt is not None or self.hedge_policy.dust_max_age_s is not None)
        self.dust_bound: dict[str, Any] | None = None
        self.dust_bound_stats: dict[str, Any] = {"episodes": 0, "signals_blocked": 0, "quotes_withdrawn": 0, "remedy_hedges_sent": 0, "unsent_reports": 0,
                                                 "max_long_usdt": Decimal("0"), "max_short_usdt": Decimal("0")}
        # Phase 2 F06 change (owner 20 Nov, hedge_faults.dust_bound_rule "aggregate"; the default "latch" leaves everything above as it was): the age bound is an alarm only, only the aggregate notional
        # bound stops new risk, a quote whose hedge reduces the carried dust still goes out. Its own counters, reported only under "aggregate" (v1_16's report keys are unchanged).
        self.dust_aggregate = self.dust_bound_on and self.hedge_policy.dust_bound_rule == "aggregate"
        self.dust_agg_stats: dict[str, Any] = {"age_alarms": 0, "loop_passes_while_active": 0, "opportunities_blocked": 0, "dust_reducing_allowed": 0, "resting_reducing_kept": 0,
                                               "max_aggregate_usdt": Decimal("0"), "state_changes": 0}
        self.expired_at_release: list[dict[str, Any]] = []
        self.route_mode = "count"             # E0 step (d): "count" counts a layer decision that differs from the order's venue and sends the order's own venue; "enforce" rejects the order back instead
        self.lot_residual_alarm: dict[str, Any] | None = None          # owner 12 Nov (a): a carried sub-lot residual that reaches one full hedge lot raises this PERSISTENT alarm (it stays set; there is no auto-clear)
        # Owner 12 Nov (amend semantics, CR-MQ part 2's order part): OFF by default; every caller before the requoting strategies behaves as before. See request_amend.
        self.amend_enabled = False
        self.amend_blocked: str | None = None               # owner 16 Nov: None = amends allowed; else the refusal text (real orders before case2i_passed and testnet_amend_drill_passed are recorded)
        self._lineage_of: dict[str, str] = {}              # order id -> the root order id of its amend lineage (only orders that were amended or replace one)
        self._replacement_target: dict[str, Decimal] = {}  # N1 (owner 20 Nov): replacement order id -> the quote's new TOTAL it asked for (a QUANTITY amend); absent: a price amend
        self._amend_seq: dict[str, int] = {}
        self.hedge_short_vol_bps = None       # owner 12 Nov (cap size_aware): an optional callable(venue, ts_ns) -> the short-horizon volatility in bps per sqrt(second); None = no source (the volatility term is then 0, labelled in the cap event)
        self.hedge_gate = None                # E0 step (c): a callable(child, ts_ns) the session sets; it only OBSERVES the hedge child against the risk gate (count: what it would refuse); a hedge is never blocked, it reduces exposure
        self.cancel_live_only = False         # owner 6 Dec (cancel sweep; oms.session_limits.cancel_sweep_live_only): the sweep uses order_may_be_live (a never-sent CREATED child of a CLOSED plan gets no CANCEL); False = as before
        self.stage_hook = None                # 8 Dec gaps, batch 6 (Step 13c): the session's StageTimer.add when operations.hedge_path_timing is on; record only, None = off
        self._hedge_path_t0: dict[str, tuple[int, int]] = {}      # chain id -> (wall clock ns at the chain's opening, its event time ns)
        self.quote_retest = None              # 12 Dec C3 (oms.order_gateway): the session's (request, now_ns) -> why a waiting quote is no longer valid, or None; read only with the gateway running
        self.hedge_lag_cap: dict | None = None        # 12 Dec C4b (oms.hedge_lag_cap, config.hedge_lag_cap_from_profile): None = the cap as before
        self.hedge_book_refresh = None         # C4b: (venue, budget_ns) -> {applied, lag_ns, spent_ns}: the live feed (or the replay's host queue) applies queued frames of that venue's BOOK
        self._hedge_lag_now: dict | None = None
        self.contention_hook = None           # concurrency order of 12 Dec, C1 (operations.hedge_contention_record): called once per hedge send, after its cap is computed; record only, None = off
        self.hedge_path_deferred = 0          # first hedge sends at a later event time than the chain's opening (not a processing delay: not timed)
        self.venue_health: dict | None = None    # batch 6 (EMS #1 health inputs): {venue: deque of (answer time ns, send-to-answer ns or None, rejected)} when sor.route_health is set; None = off
        self._health_seen: set[str] = set()      # order ids whose first answer is counted
        self._venue_health_window = 200          # answers kept per venue (sor.route_health window)
        self.observer = None                  # E0 steps (a)-(d): an ems IntentObserver; the OMS reads back admit / plan_opened (the layer's risk gates), route_venue and pairing (see its docstring); None = off
        self.restart_default_lookback_ns = 24 * 3_600 * 1_000_000_000      # the account snapshot's window when there is nothing persisted to start from (no plan, no execution): the last 24 hours; and the longest gap since the last persisted state that is reconciled automatically (a longer one keeps the gate closed)
        self._flatten_shadow: set[str] = set()                              # owner 13 Nov: breaker flatten plans whose inherited exposure is already carried by other plans: only their OWN fills count toward the residual
        self._unwind_dust: dict[str, dict[str, Any]] = {}                   # owner 13 Nov: plans whose unwind remainder is below every venue's minimum: DUST, recorded once, never retried
        self._unwind_skip: dict[tuple[str, str], dict[str, Any]] = {}      # (plan, venue) -> the unavailable-venue state: reason, next retry time, delay (1 s doubling to 30 s)
        self.self_trade_expired: set[str] = set()                          # SOR AND DESK ORDER (owner 5 Dec, D9 answer): orders a venue expired to prevent a self-trade, recorded once each (SELF_TRADE_EXPIRED)
        self._maker_exec: tuple[str, int, int] | None = None                # Step 1e (7 Dec; residual_policy.clock_from_venue_time): (plan, receipt ns, clock start ns) of the order update being applied
        self._close_pair_plans: set[str] = set()                           # Order 3 B: plans whose maker quote CLOSES an open pair (reduce-only quote, reduce-only hedge); empty = off, byte-identical
        # F05 (owner 20 Nov; arb.close_reservation, OFF by default: the strategy shim sets it, and with it off nothing below is read or written). A PAIR is an entry plan (an arb package with a hedge leg); its
        # pair id is its parent id. A closing plan reserves quantity on named pairs (oldest first, ASSUMED) at its creation; the reservation holds until the closing plan is closed, then the unused part is
        # released. Closable on a venue = the pair's own leg there minus outstanding reservations, never more than the ledger position minus every outstanding reservation on that venue.
        self.close_reservation = False
        self._close_alloc: dict[str, list[list[Any]]] = {}               # closing plan -> [[pair id, reserved quantity], ...] in allocation order
        self._close_released: set[str] = set()
        self.close_stats: dict[str, int] = {"reserved": 0, "capped": 0, "nothing_closable": 0, "released": 0, "reduce_only_by_position": 0, "not_reduce_only_by_position": 0}
        # 14 Dec (oms.pair_positions, OFF = recompute): the pairs' legs kept up to date. `_pair_dirty` None = nothing kept yet: the first read works everything out from the plans (after a restart too).
        self._pair_dirty: dict[str, None] | None = None
        self._pair_seq: dict[str, int] = {}                             # plan -> its place in self.plans (the order the answers come in)
        self._pair_net: dict[str, dict[str, dict[str, Decimal]]] = {}   # instrument -> open pair -> venue -> signed leg
        self._pair_used: dict[str, tuple[dict[str, list[Decimal]], dict[str, Decimal]]] = {}      # closing plan -> (_close_consumed, the sign of its fills per venue)
        self._pair_closers: dict[str, dict[str, None]] = {}             # pair -> the closing plans that reserve it
        self._pair_open_closes: dict[str, None] = {}                    # closing plans not CLOSED
        self.pair_checks = 0                                            # reads compared in check mode
        # 14 Dec (oms.running_totals, OFF = recompute): the unfinished plans. `_live_dirty` None = nothing kept yet: the first read looks at every plan (after a restart too).
        self._live_dirty: dict[str, None] | None = None
        self._audit_dirty: dict[str, None] | None = None               # the same, for the check after a plan closes (_release_check)
        self._live_seq: dict[str, int] = {}                             # plan -> its place in self.plans
        self._live: dict[str, ParentPlan] = {}
        self._live_list: list[ParentPlan] = []
        self._live_unwinds: dict[str, int] = {}                         # plan -> its UNWIND children (residual_risk_snapshot counts them over the whole session)
        self._live_unwind_total = 0
        self._plan_of_order: dict[str, str] = {}                       # order -> its plan, finished or not (_plans_with)
        self._live_carried: dict[str, Decimal] = {}                    # closed plan -> the residual it leaves open (carried_residual_base), zeros left out
        self._carried_places: dict[str, int] = {}                      # closed plan -> the decimal places of its residual, and how many plans have so many: the kept sum prints as the full one
        self._carried_count: Counter[int] = Counter()
        self._chain_seq: dict[str, int] = {}                            # plan -> its place in self.hedge_chains
        self.live_checks = 0                                            # reads compared in check mode
        self.ledger.running_totals = self.residual_policy.running_totals
        self._one_leg_plans: set[str] = set()                              # 11 Dec (sor.parent.one_leg): the children of a one-leg parent, a subset of _quote_plans (no hedge, no unwind; fills are the parent's position)
        self._quote_plans: set[str] = set()                                # CR-MQ part 2 (owner 13 Nov): plans that are a market-making quote (one post-only child, no hedge); marked at creation, rebuilt from the plan store
        self._hedge_specs: dict[str, dict[str, Any]] = {}                  # FILL_TRIGGERED: the declared hedge leg of a plan (no ChildOrder until a maker fill)
        self.hedge_chains: dict[str, dict[str, HedgeLifecycle]] = {}       # parent_id -> chain_id -> chain
        self._chain_of_child: dict[str, HedgeLifecycle] = {}
        self._chain_children: dict[str, list[str]] = {}
        self._hedge_retry_due: dict[str, int] = {}                          # chain_id -> due ts ns
        self._hedge_held: dict[str, str] = {}                               # chain_id -> why the dispatch is held (bad book, price cap): re-checked on every timer
        self._hedge_dispatching = 0
        self._hedge_finalizing = 0
        self._venue_state_applying = 0      # follow-up item 4 (owner 23 Nov): reconcile_plan applies a batch of venue order states before the hedge timers judge the plan
        self.hedge_records: list[dict[str, Any]] = []
        self.reject_records: list[dict[str, object]] = []      # Phase C: one record per rejected child, classified by the venue code table
        self._rejects_classified: set[str] = set()
        self.realism_counters: dict[str, int] = {
            "unknown_state_orders": 0,
            "venue_queries": 0,
            "resolved_by_query": 0,
            "unresolved_after_queries": 0,
            "close_deferrals": 0,
            "rejected_cancels_requeried": 0,
            "unexpected_order_transitions": 0,
            "late_evidence_after_timeout": 0,
            "new_risk_held_residual_breach": 0,
            "residual_breach_kill_escalations": 0,
            "resting_fill_reports": 0,
            "ambiguous_dispatch_errors": 0,
        }
        self._books: dict[tuple[str, str], OrderBook] = {}
        self._flatten_book_marker: dict[str, tuple[int, str]] = {}
        self._legging_bound_codes: dict[str, tuple[str, ...]] = {}
        self._last_execution_ts_ns = 0
        self._last_tick_ns = 0
        self.dispatch_measurements: list[ChildDispatchMeasurement] = []
        self.eligibility_policy = eligibility_policy
        self.hidden_venues = None          # step 7 / three-venue replay: set by the session under book_gate_rule valid_pair (a callable -> hidden venue names); None = every book is checked, as before
        # Resting-order lifetime (Phase D, D5c; profile arb.maker_max_age_s, MANDATORY there): a post-only order is cancelled this long after the venue accepted it. None = no lifetime (every other caller).
        self.order_lifetime_ns: int | None = None
        # Owner 6 Dec (SOR open items, Ariel 7.1): a child of a parent's plan (parent_of_plan) rests this long instead (the session sets one slice interval; sor.parent.algo.child_rules parent).
        # None = every order takes order_lifetime_ns, as before.
        self.parent_child_lifetime_ns: int | None = None
        self._lifetime_deadlines: dict[str, int] = {}
        # Report deadline for a sent post-only quote (case 2l, the maker gateway outage): off, a quote whose submit or ack is lost stays SENT with no deadline until some other event looks at it (565 s in the
        # 2l replay); on, it is watched from the moment it is sent, like any order whose state is unknown: queried after the report timeout, never resent, timed out and the kill switch after max_queries.
        self.maker_ack_deadline = self.order_timeout_policy.maker_ack_deadline      # owner 13 Nov: from the policy (config oms.timeouts.maker_ack_deadline); tests and scenarios may still set the attribute
        # Owner 23 Nov (cancel race): owed cancels (order id -> {resends, first_ts_ns, reason}) and the number of cancels each order has been sent through _cancel_working_orders. Both stay empty with
        # cancel_owed_resends 0 (every profile today): the old behaviour, byte for byte.
        self.cancel_owed_resends = self.order_timeout_policy.cancel_owed_resends
        self.stream_amended_fills = frozenset(self.order_timeout_policy.stream_amended_fills)      # 13 Dec (oms.stream_amended_fills): empty = off
        self._fill_checks: dict[str, list] = {}                                                 # order id -> [due ns, parent id, asks]: an ended quote whose last fill came from the stream, its venue answer still owed
        self._cancel_owed: dict[str, dict] = {}
        self._cancel_attempts: dict[str, int] = {}
        self.alignment_rejections = 0
        self._journal_back_ns = 0                                             # 23 Dec: when the journal could last be written again: a timer that fell due in the outage runs, and is stamped, no earlier
        self.file_holds: dict[str, bool] = {}                             # 31 Dec (order F17): why no new risk is taken although the order journal works: another file can't be written. True = also no closing quote
        self.financing_journal: Any = None                                # 31 Dec (F17c), set by the session: its rows wait for a disk that refused them and are tried again here
        self._financing_tried_ns = self._financing_alarm_ns = 0
        self._journal_down: dict[str, Any] | None = None                  # 18 Dec: set while rows wait for a disk that refused them: {since_ns, tried_ns, error}
        self.disk_space: dict[str, float] | None = None                   # 23 Dec (operations.disk_space, OFF; set by paper and order sessions only): {warn_mb, hold_mb, every_s}
        self._disk_space_next_ns = 0
        self._disk_space_state = ""
        self.plans: dict[str, ParentPlan] = (
            self.plan_store.load_all() if self.plan_store is not None else {}
        )
        for plan in self.plans.values():
            if plan.state == PlanState.RECONCILED:                        # 18 Dec: the process stopped between the last two saves of a finished plan (one step since). Nothing is decided between them: it is closed
                self._transition(plan, PlanState.CLOSED, int(plan.transitions[-1]["ts_ns"]), "restart: stopped between the last two saves of a finished plan")
        self.recovered_plans = sum(
            plan.state != PlanState.CLOSED for plan in self.plans.values()
        )
        self._recover_hedge_state()
        # Owner 12 Nov (restart against the venue): the recovered plans that are still open are UNRECONCILED until reconcile_plan has put the venue's own account of their orders through the OMS (executions missed
        # while down are booked once there, the hedge they trigger is sent there). With restart_reconcile_gate on (default off: no caller before the live runtime restarts anything) no NEW risk is taken while any is.
        self.restart_reconcile_gate = False
        self._restart_unreconciled: set[str] = {pid for pid, plan in self.plans.items() if plan.state != PlanState.CLOSED and not (pid in self._dust_host_plans and not plan.children)}      # a dust host with no order sent yet has nothing at the venue to reconcile
        self._restart_account_problems: dict[str, list[str]] = {}          # owner 13 Nov: venue -> what its account snapshot did not settle (fetch failed, unknown order, position or execution mismatch); non-empty keeps the gate closed
        self._restart_acknowledged: frozenset[tuple[str, str]] = frozenset()  # owner 4 Dec: (venue, order id) an operator acknowledged (acknowledge_restart_orders); empty (the default): OFF, every rule unchanged
        self._restart_ack_reference: str | None = None
        self._restart_dispatched: dict[str, dict[str, Any]] = {}          # restart fix 3 (owner 10 Dec, oms.restart_never_placed_after_s; empty when off): order id -> its deferred re-check
        # REJECT_AFTER_FILL_ALARM is once per order across restarts: the recovered reports show which were raised.
        self._reject_after_fill_alarmed.update(
            order.order_id for plan in self.plans.values() for order in plan.children
            if order.filled_quantity > 0
            and any(row.get("state") == ExecutionEventType.REJECTED.value for row in order.state_updates)
        )
        # An unwind-exhausted alarm survives a restart until an operator resets it (the plan store keeps both events).
        if self.plan_store is not None:
            restored_kinds = (("UNWIND_EXHAUSTED_ALARM", "UNWIND_NO_VENUE_ALARM", "HEDGE_ALARM") if self.residual_policy.persist_stops     # P10 fix 5 (owner 3 Dec, OFF): every hold
                              else ("UNWIND_EXHAUSTED_ALARM",))
            for parent_id in self.plans:
                active: dict[str, object] | None = None
                for event in self.plan_store.events(parent_id):
                    if event["event_type"] in restored_kinds:
                        active = dict(event["payload"], ts_ns=event["ts_ns"])
                    elif event["event_type"] == "UNWIND_EXHAUSTED_ALARM_RESET":
                        active = None
                if active is not None:
                    self.unwind_exhausted_alarms[parent_id] = active
        if self.plan_store is not None and self.residual_policy.persist_stops:
            self._restore_kill_switch()                                    # P10 fix 3 (owner 3 Dec, OFF): a latched kill switch comes back latched
            self.ledger.extra_event_listeners.append(self._save_kill_switch_state)
        # Registered before recovery replays fills, so rebuilt fills consume too;
        # reservations are only rehydrated (and then consumed) further below.
        ledger.trade_fill_listeners.append(self._consume_reservation)
        if self.plans:
            recovery_ts_ns = max(
                (
                    int(plan.transitions[-1]["ts_ns"])
                    if plan.transitions else plan.opportunity.observed_ts_ns
                )
                for plan in self.plans.values()
            ) + 1
            self._last_execution_ts_ns = recovery_ts_ns
            if self.residual_policy.unsent_orders_final:              # 16 Dec (OFF): closed plans written before the switch was on; an open plan is left to the reconciliation
                for plan in self.plans.values():
                    refused = next((str(t["reason"]) for t in plan.transitions if t["state"] == PlanState.REJECTED.value), None)
                    if plan.state == PlanState.CLOSED and refused is not None and plan.parent_id not in self._quote_plans:
                        self._end_unsent(plan, recovery_ts_ns, NOT_SENT + refused)
            self.ledger.rebuild_from_plans(self.plans, recovery_ts_ns)
            for plan in self.plans.values():
                for order in plan.children:
                    # Recovered fees are already on the order: never price them twice.
                    self._fee_priced[order.order_id] = (
                        order.filled_quantity, order.filled_quantity * order.average_price
                    )
            for plan in self.plans.values():
                if plan.state in {PlanState.CREATED, PlanState.CLOSED} or plan.inherited_base or plan.parent_id in self._dust_host_plans:
                    continue        # a flatten plan reduces risk and holds no reservation; neither does a dust host (owner 16 Nov)
                try:
                    reservation = self.risk.rehydrate_reservation(plan.opportunity)
                    # Filled legs already moved the balances: hold only the remainder.
                    for order in plan.children:
                        if order.order_role == "PRIMARY" and order.filled_quantity and order.quantity:
                            self.risk.consume(
                                plan.opportunity.opportunity_id, order.venue,
                                order.filled_quantity / order.quantity,
                            )
                    self.ledger.record(
                        "RECOVERY_RISK_RESERVATION_REHYDRATED", recovery_ts_ns,
                        parent_id=plan.parent_id,
                        opportunity_id=plan.opportunity.opportunity_id,
                        reservation_id=reservation.reservation_id,
                    )
                except ValueError as exc:
                    self.risk.activate_kill_switch(
                        now_ns=recovery_ts_ns,
                        reason="risk reservation rehydration failed",
                        source="OMS_RECOVERY", ledger=self.ledger,
                    )
                    self.ledger.record(
                        "RECOVERY_RISK_RESERVATION_FAILED", recovery_ts_ns,
                        parent_id=plan.parent_id,
                        opportunity_id=plan.opportunity.opportunity_id,
                        reason=str(exc),
                    )
            self._update_exposure_control(recovery_ts_ns)
            # Reconstruct report deadlines for every order that was open at
            # shutdown.  _report_deadlines is in-memory only, so after a restart
            # any order that had not yet received a definitive venue report would
            # be silently unmonitored.  Schedule an immediate re-query using the
            # same filter as _unknown_state_children: non-terminal and not a GTC
            # order that is already resting acknowledged or partially filled.
            for plan in self.plans.values():
                if plan.state == PlanState.CLOSED:
                    continue
                for order in plan.children:
                    if order.state in TERMINAL_ORDER_STATES:
                        continue
                    if (
                        order.time_in_force == TimeInForce.GTC.value
                        and order.state in RESTING_ORDER_STATES
                    ):
                        continue
                    self._watch_order(order, recovery_ts_ns, immediate=True)
            for plan in self.plans.values():
                if plan.state == PlanState.HEDGE_UNWIND:
                    self._residual_breach_since.setdefault(plan.parent_id, recovery_ts_ns)
            for plan in self.plans.values():
                if plan.state == PlanState.CLOSED:
                    continue
                if plan.state == PlanState.HEDGE_UNWIND:
                    continue
                if all(order.state in TERMINAL_ORDER_STATES for order in plan.children):
                    self._reconciliation_retry.add(plan.parent_id)

    def _exposure_mark_prices(self) -> dict[tuple[str, str], Decimal]:
        return {
            key: (book.best_bid + book.best_ask) / Decimal("2")
            for key, book in self._books.items() if book.bids and book.asks
        }

    def _update_exposure_control(self, ts_ns: int) -> dict[str, object]:
        return self.risk.update_exposure_state(
            plans=self.plans, ledger=self.ledger, now_ns=ts_ns,
            mark_prices=self._exposure_mark_prices(),
        )

    def _next_execution_ts(self, base_ts_ns: int) -> int:
        candidate = (
            int(self.execution_clock_ns())
            if self.execution_clock_ns is not None
            else base_ts_ns
        )
        timestamp = max(candidate, self._last_execution_ts_ns + 1)
        self._last_execution_ts_ns = timestamp
        return timestamp

    def _persist(
        self,
        plan: ParentPlan,
        ts_ns: int,
        event_type: str,
        **payload: object,
    ) -> None:
        """18 Dec: a save that fails does not stop the work in the middle (a fill was then in the order and not in the ledger, and never hedged). The store keeps the row, nothing is sent while a row waits
        (_save_held, journal_ready), no new risk is taken, and JOURNAL_SAVE_FAILED is raised."""
        if self.plan_store is not None:
            try:
                self.plan_store.save(plan, ts_ns, event_type, **payload)
            except sqlite3.Error as exc:
                self._journal_failed(exc, ts_ns)

    def save_stop(self, name: str, active: bool, ts_ns: int, payload: dict[str, Any]) -> None:
        """A session-level stop (kill switch, breaker, parent) to the journal. 18 Dec: a failed save must not stop the stop itself; the store keeps it, like a plan's row."""
        try:
            self.plan_store.save_stop(name, active, ts_ns, payload)
        except sqlite3.Error as exc:
            self._journal_failed(exc, ts_ns)

    @contextmanager
    def _one_save(self) -> Iterator[None]:
        """The rows made inside go to the disk in one step (ParentPlanStore.together)."""
        if self.plan_store is None:
            yield
            return
        try:
            with self.plan_store.together():
                yield
        except sqlite3.Error as exc:
            self._journal_failed(exc, self._last_execution_ts_ns)

    def _save_held(self, cancel: bool = False) -> bool:
        """16 Dec (oms.fill_one_save): the rows held back so far go to the disk before a request is handed to the router. 18 Dec: False = they could not be written: nothing may be sent.
        `cancel` (23 Dec, F4a): a cancel only takes risk away and its order is on the disk already: it never waits for the journal and does not try it again; its rows are kept."""
        if self._journal_down is not None:
            if cancel:
                return True
            return self.journal_ready(self._last_execution_ts_ns)
        if self.plan_store is not None:
            try:
                self.plan_store.flush()
            except sqlite3.Error as exc:
                self._journal_failed(exc, self._last_execution_ts_ns)
                return cancel or (self._journal_down["tried_ns"] is None and self.journal_ready(self._last_execution_ts_ns))      # the reserve was given back: at once
        return True

    def disk_full(self, exc: BaseException, ts_ns: int) -> bool:
        """31 Dec (order F17): a write failed. When the disk is full and the reserve (ParentPlanStore.make_reserve) is still there, give it back: True = try again at once. The space is for the fills that are
        open, so no new risk is taken for the rest of the session; the next start makes a new reserve."""
        full = getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL or getattr(exc, "errno", None) in (errno.ENOSPC, errno.EDQUOT) or "disk is full" in str(exc)
        if not full or self.plan_store is None or not self.plan_store.free_reserve():
            return False
        self.file_holds["disk_reserve_used"] = False
        self.ledger.record("DISK_RESERVE_USED", max(ts_ns, self._last_tick_ns), reason=f"{type(exc).__name__}: {exc}", note="the disk is full: the space kept for open fills is used; no new risk until a restart")
        return True

    def financing_failed(self, exc: BaseException) -> None:
        """31 Dec (order F17c): funding, a loan or a forced fill could not be written: kept in memory, no new risk, one alarm until it works again."""
        now = max(self._last_execution_ts_ns, self._last_tick_ns)
        self._financing_tried_ns = 0 if self.disk_full(exc, now) else now
        new = "financing_journal_failed" not in self.file_holds
        if new or now - self._financing_alarm_ns >= self.JOURNAL_ALARM_REPEAT_NS:
            self.file_holds["financing_journal_failed"], self._financing_alarm_ns = False, now
            self.ledger.record("FINANCING_JOURNAL_FAILED", now, reason=f"{type(exc).__name__}: {exc}", note="the rows wait in memory; a stop before they are written loses them, and the restart works out the funding again")

    def _financing_step(self, now_ns: int) -> None:
        journal = self.financing_journal
        if "financing_journal_failed" not in self.file_holds or now_ns - self._financing_tried_ns < self.JOURNAL_RETRY_NS:
            return
        self._financing_tried_ns = now_ns
        try:
            journal.flush()
        except sqlite3.Error as exc:
            self.financing_failed(exc)
            return
        del self.file_holds["financing_journal_failed"]
        self.ledger.record("FINANCING_JOURNAL_RECOVERED", now_ns)

    def _journal_failed(self, exc: BaseException, ts_ns: int) -> None:
        """The order journal could not be written: the alarm, once until it works again."""
        if self._journal_down is not None:
            return
        ts_ns = max(ts_ns, self._last_tick_ns)                      # 23 Dec: after a quiet spell the last order event is old, and the outage would look longer than it is
        self._journal_down = {"since_ns": ts_ns, "tried_ns": ts_ns, "error": f"{type(exc).__name__}: {exc}"}
        self.plan_store.waiting = True
        self.realism_counters["journal_save_failures"] = self.realism_counters.get("journal_save_failures", 0) + 1
        if self.disk_full(exc, ts_ns):
            self._journal_down["tried_ns"] = None                   # the next question tries at once
        self.ledger.record("JOURNAL_SAVE_FAILED", ts_ns, reason=self._journal_down["error"], note="no order is sent and no new risk is taken until the rows are written; cancels are sent")

    JOURNAL_RETRY_NS = 100_000_000              # ASSUMED, the interval of the residual check: one try can block for seconds, so not at every event

    def journal_ready(self, now_ns: int) -> bool:
        """False while the order journal can't be written. Tries again every JOURNAL_RETRY_NS."""
        if self._journal_down is None:
            return True
        tried = self._journal_down["tried_ns"]
        if tried is not None and now_ns - tried < self.JOURNAL_RETRY_NS:
            return False
        self._journal_down["tried_ns"] = now_ns
        try:
            self.plan_store.flush()
        except sqlite3.Error as exc:
            if self.disk_full(exc, now_ns):
                self._journal_down["tried_ns"] = None
            return False
        since, self._journal_down, self.plan_store.waiting = self._journal_down["since_ns"], None, False
        self._journal_back_ns = now_ns
        self.ledger.record("JOURNAL_SAVE_RECOVERED", now_ns, down_ns=now_ns - since)
        return True

    def journal_hold(self, now_ns: int, *, closing: bool = False) -> str | None:
        """Why the order journal allows no new risk now: it can't be written, or its volume is nearly full (operations.disk_space; a `closing` quote takes risk away and still goes). None = it does.
        31 Dec (order F17): or another file of the session can't be written (file_holds). Those never stop a hedge, an unwind or a cancel: they don't ask here."""
        if not self.journal_ready(now_ns):
            return "journal_save_failed"
        for why, closing_too in list(self.file_holds.items()):      # a worker thread can add one (the cancel-on-disconnect heartbeat)
            if closing_too or not closing:
                return why
        return "disk_space_low" if self._disk_space_state == "HOLD" and not closing else None

    JOURNAL_ALARM_REPEAT_NS = 61_000_000_000    # ASSUMED: just past alerting.ALERT_REPEAT_S, within which a repeat does not leave the process

    def _journal_outage_step(self, now_ns: int) -> None:
        """23 Dec (oms.journal_outage_limit_s; absent = nothing here): an outage longer than the limit cancels every resting maker quote and tells the operator what is open and for how long, again every
        minute until the disk is back or an operator acts. A hedge can't leave meanwhile, so a quote that stays can only add to what is open."""
        down, limit = self._journal_down, self.residual_policy.journal_outage_limit_ns
        if down is None or limit is None or now_ns - down["since_ns"] <= limit:
            return
        resting = lambda order: order.order_role == "PRIMARY" and order.post_only and order.state in LIVE_ORDER_STATES and order.state not in (OrderState.CREATED, OrderState.CANCEL_PENDING)
        cancelled = 0
        if now_ns >= down.get("next_sweep_ns", 0) and any(resting(order) for plan in self.live_plans() for order in plan.children):
            down["next_sweep_ns"] = now_ns + 1_000_000_000            # a cancel still on its way is not sent again at every tick
            cancelled = self._cancel_orders("order journal can't be written", now_ns, venue=None, preserve_risk_reducing=False, ledger_event="JOURNAL_OUTAGE_QUOTE_CANCEL", keep=lambda plan, order: not resting(order))
        if down.get("operator") or now_ns < down.get("next_alarm_ns", 0):
            return
        down["next_alarm_ns"] = now_ns + self.JOURNAL_ALARM_REPEAT_NS
        rows = [abs(plan.residual_base) for plan in self.live_plans() if plan.residual_base]
        open_base, age_s, down_s = sum(rows, Decimal("0")), self.alert_context(now_ns)["oldest_exposure_age_s"], (now_ns - down["since_ns"]) / 1e9
        self.ledger.record("JOURNAL_OUTAGE_ALARM", now_ns, down_s=round(down_s, 1), open_base=open_base, open_plans=len(rows), oldest_open_s=age_s and round(age_s, 1), cancelled_quotes=cancelled, alarm=True,
                           reason=f"order journal not writable for {down_s:.1f} s; open and not hedged: {open_base} in {len(rows)} plan(s)" + (f", oldest {age_s:.1f} s" if age_s is not None else "") + "; quote cancels sent, no hedge can leave")

    def _disk_space_step(self, now_ns: int) -> None:
        """23 Dec (operations.disk_space, OFF): the free space of the journal's volume, at the start and every `every_s`: a warning below warn_mb, no new risk below hold_mb. Never blocks a hedge or a cancel."""
        if self.disk_space is None or self.plan_store is None or now_ns < self._disk_space_next_ns:
            return
        self._disk_space_next_ns = now_ns + int(self.disk_space["every_s"] * 1e9)
        free_mb = self.plan_store.free_bytes() / 1e6
        state = "HOLD" if free_mb < self.disk_space["hold_mb"] else "WARN" if free_mb < self.disk_space["warn_mb"] else "OK"
        self.ledger.record("DISK_SPACE", now_ns, free_mb=round(free_mb, 1), state=state)
        if state != self._disk_space_state and (state != "OK" or self._disk_space_state):
            self.ledger.record("DISK_SPACE_LOW" if state != "OK" else "DISK_SPACE_RECOVERED", now_ns, state=state, reason=f"{free_mb:.0f} MB free on the order journal's volume (warning below {self.disk_space['warn_mb']:g}, no new risk below {self.disk_space['hold_mb']:g})")
        self._disk_space_state = state

    def _record_order_action(
        self,
        plan: ParentPlan,
        order: ChildOrder,
        request: CanonicalOrderRequest,
        action: str,
        status: str,
        ts_ns: int,
        target_order_id: str = "",
    ) -> None:
        payload = {
            "action": action,
            "status": status,
            "parent_id": plan.parent_id,
            "opportunity_id": order.opportunity_id,
            "order_id": order.order_id,
            "target_order_id": target_order_id,
            "request_id": request.request_id,
            "idempotency_key": request.idempotency_key,
            "venue": request.venue,
            "instrument_id": request.instrument_id,
        }
        self.ledger.record_order_action(
            action=action, status=status, ts_ns=ts_ns,
            parent_id=plan.parent_id,
            opportunity_id=order.opportunity_id,
            order_id=order.order_id,
            target_order_id=target_order_id,
            request_id=request.request_id,
            idempotency_key=request.idempotency_key,
            venue=request.venue,
            instrument_id=request.instrument_id,
        )
        self._persist(plan, ts_ns, "ORDER_LIFECYCLE", **payload)
        if order in plan.children:
            if action == "SUBMIT" and status in ("DISPATCHED", "RELEASED"):
                self._record_internal_update(plan, order, ExecutionEventType.SENT, ts_ns, request.request_id)
                if self.maker_ack_deadline and order.post_only and order.state == OrderState.SENT:
                    self._watch_order(order, ts_ns, count_unknown=False)
            elif action == "CANCEL" and status == "DISPATCHED":
                if order.state == OrderState.SENT:
                    # 11 Nov (owner, R5): a cancel that leaves while the venue has not yet answered the submit. Counted and logged so its frequency can be read from any run's ledger;
                    # the outcome is the venue's: CANCELLED (cancel wins), REJECTED (submit refused), or a fill that raced it (booked once, the order ends FILLED).
                    self.realism_counters["cancel_while_submitted"] = self.realism_counters.get("cancel_while_submitted", 0) + 1
                    self.ledger.record("CANCEL_WHILE_SUBMITTED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, order_role=order.order_role)
                self._record_internal_update(
                    plan, order, ExecutionEventType.CANCEL_REQUESTED, ts_ns, request.request_id,
                )

    def _transition(
        self,
        plan: ParentPlan,
        state: PlanState,
        ts_ns: int,
        reason: str = "",
        *,
        event_type: str | None = None,
    ) -> None:
        if state == plan.state and plan.transitions:
            return
        if state == PlanState.HEDGE_UNWIND and plan.parent_id in self._quote_plans:
            raise ValueError("a pairing-none quote plan never enters HEDGE_UNWIND (it has no hedge leg)")       # N2 (owner 20 Nov): asserted, not assumed
        if state != plan.state and state not in ALLOWED_PLAN_TRANSITIONS[plan.state]:
            raise ValueError(
                f"illegal parent transition {plan.state.value} -> {state.value}"
            )
        previous_state = plan.state.value
        plan.transition(state, ts_ns, reason)
        self._pair_touch(plan.parent_id)
        if state == PlanState.CLOSED and plan.parent_id in self._close_alloc and plan.parent_id not in self._close_released:
            self._close_release(plan, ts_ns)
        self.ledger.record(
            "PLAN_STATE_TRANSITION",
            ts_ns,
            parent_id=plan.parent_id,
            opportunity_id=plan.opportunity.opportunity_id,
            previous_state=previous_state,
            state=state.value,
            reason=reason,
        )
        self._persist(
            plan, ts_ns, event_type or f"PLAN_{state.value}", reason=reason
        )

    def _close_without_exposure(
        self, plan: ParentPlan, ts_ns: int, outcome: PlanState, reason: str
    ) -> ParentPlan:
        if plan.parent_id in self._quote_plans:
            # 2i item 4 (owner 17 Nov; MM C2): a quote or exit refused before anything was sent ends with its child REJECTED, not CREATED: a CREATED child counts as live, and an exit's UNWIND child
            # locked base for the rest of the session (from 04:35 UTC every ask of the MM day was refused). An arb plan's children: only with oms.unsent_orders_final (v1_9 identity).
            self._end_unsent(plan, ts_ns, reason)
        elif self.residual_policy.unsent_orders_final:                # 16 Dec (OFF): a refused opening quote counted as the one live quote and the session never quoted again
            self._end_unsent(plan, ts_ns, NOT_SENT + reason)
        self._transition(plan, outcome, ts_ns, reason)
        plan.terminal_outcome = outcome.value
        return self._release_and_close(plan, ts_ns)

    def _end_unsent(self, plan: ParentPlan, ts_ns: int, reason: str) -> None:
        """REJECTED for the orders of a plan that was refused before dispatch: its whole history must say so. An order that left CREATED or has any report, or a plan that was ever in another state (DISPATCHED,
        or HEDGE_UNWIND, where a flatten plan starts), may have been sent: not touched."""
        if any(row["state"] not in _BEFORE_DISPATCH for row in plan.transitions):
            return
        for order in plan.children:
            if order.state == OrderState.CREATED and not order.state_updates and not order.filled_quantity:
                order.state = OrderState.REJECTED
                self._pair_touch(plan.parent_id)
                order.reject_reason = reason
                self.ledger.record("ORDER_NOT_SENT_REJECTED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, order_role=order.order_role, reason=reason)

    def cancel_quotes_for_shutdown(self, reason: str, now_ns: int) -> int:
        """Owner 23 Nov (fix b): a live session that stops cancels every resting POST-ONLY quote (opening and closing), through the same cancel sweep as the kill switch; hedges and unwinds in flight
        (not post-only) are kept and finish. Returns the number of orders the sweep counted as cancelled."""
        return self._cancel_orders(reason, now_ns, venue=None, preserve_risk_reducing=False, ledger_event="SHUTDOWN_QUOTE_CANCEL", keep=lambda plan, order: not order.post_only)

    def live_quotes(self) -> int:
        """Post-only orders that may still be live at a venue (a cancel in flight counts until confirmed). A CREATED child of a CLOSED plan was never sent and never will be (an arb plan refused
        before sending keeps its child CREATED for identity): not live (testnet run 2, 3 Dec: it held the graceful stop's drain to its deadline)."""
        return sum(1 for plan in self.live_plans() for order in plan.children if order.post_only and order_may_be_live(plan, order))

    def work_open(self, now_ns: int) -> bool:
        """31 Dec (order F17): something that a stop would leave behind: an order that may be live, a cancel or a request still out, a fill without its whole hedge."""
        return bool(self._cancel_owed) or not self.router.gateway_idle() or any(order_may_be_live(plan, order) for plan in self.live_plans() for order in plan.children) \
            or self.alert_context(now_ns)["oldest_exposure_age_s"] is not None

    def cancel_open_orders(self, reason: str, now_ns: int) -> int:
        return self._cancel_orders(
            reason, now_ns, venue=None, preserve_risk_reducing=False,
            ledger_event="BOOK_INTEGRITY_CANCEL_ALL",
        )

    def _cancel_orders(
        self, reason: str, now_ns: int, *, venue: str | None,
        preserve_risk_reducing: bool, ledger_event: str, keep: Any = None,
    ) -> int:
        if self.order_owner_guard is not None:
            self.order_owner_guard()
        cancelled = 0
        cancel_errors = 0
        if self.sched_rows and venue is None and not preserve_risk_reducing and keep is None:      # not the shutdown quote sweep, which lets hedges finish
            for pid in list(self._hedge_sched):                                  # 9B: a cancel-all sends no further piece; what was not sent is the plan's residual (ordinary unwind)
                if pid in self.plans:
                    self._hedge_schedule_cancel(self.plans[pid], now_ns, f"cancel all: {reason}")
        for plan in self.plans.values():
            self._recompute_plan_economics(plan, now_ns)
            for order in plan.children:
                if venue is not None and order.venue != venue:
                    continue
                if preserve_risk_reducing and (
                    order.reduce_only or self._order_reduces_residual(plan, order)
                ):
                    continue
                if keep is not None and keep(plan, order):
                    continue                                         # Phase 2 F06 (aggregate): a dust-reducing resting quote stays
                if (order_may_be_live(plan, order) if self.cancel_live_only else order.state in LIVE_ORDER_STATES):
                    pending = self.router.cancel_pending_order(
                        order.order_id, now_ns=now_ns, reason=reason
                    )
                    if pending is not None:
                        self.ingest_order_update(CanonicalOrderUpdate(
                            update_id=stable_id(
                                "kill-switch-pending-cancel", order.order_id, now_ns
                            ),
                            source=OrderUpdateSource.INTERNAL,
                            parent_order_id=plan.parent_id,
                            order_id=order.order_id,
                            venue=order.venue,
                            instrument_id=order.instrument_id,
                            state=ExecutionEventType.CANCELLED,
                            event_ts_ns=now_ns,
                            observed_ts_ns=now_ns,
                            cumulative_filled_quantity=order.filled_quantity,
                            average_price=order.average_price,
                            reason=reason,
                        ))
                        order.reject_reason = reason
                        cancelled += 1
                        continue
                    request = CanonicalOrderRequest.create(
                        action=OrderAction.CANCEL,
                        order_id=order.order_id,
                        target_order_id=order.order_id,
                        parent_opportunity_id=order.opportunity_id,
                        parent_order_id=order.parent_id,
                        instrument_id=order.instrument_id,
                        venue=order.venue,
                        side=order.side,
                        price=order.limit_price,
                        quantity=order.quantity,
                        order_type=OrderType.LIMIT,
                        time_in_force=TimeInForce.GTC,
                        created_ts_ns=now_ns,
                    )
                    self._save_held(cancel=True)
                    try:
                        callbacks = self.router.route(request)
                    except Exception as exc:
                        # One venue failing must not stop the sweep: the other orders still have to be cancelled.
                        # This order stays as it was (not cancelled) and is re-queried immediately.
                        self._note_ambiguous_dispatch(plan, order, request.idempotency_key, "CANCEL", exc, now_ns)
                        cancel_errors += 1
                        continue
                    self._record_order_action(
                        plan, order, request, "CANCEL", "DISPATCHED", now_ns,
                        target_order_id=order.order_id,
                    )
                    for callback in callbacks:
                        self._ingest_request_callback(
                            plan, order, request, callback, now_ns
                        )
                    if any(
                        x.event_type == ExecutionEventType.CANCELLED for x in callbacks
                    ) or (not callbacks and self.router.has_pending_order(order.order_id)):
                        order.reject_reason = reason
                        cancelled += 1
        self.ledger.record(
            ledger_event,
            now_ns,
            reason=reason,
            venue=venue or "ALL",
            preserve_risk_reducing=preserve_risk_reducing,
            cancelled_orders=cancelled,
            **({"cancel_errors": cancel_errors} if cancel_errors else {}),
        )
        return cancelled

    def apply_feed_control(
        self, venue: str, valid: bool, reason: str, now_ns: int
    ) -> int:
        """Converge market-data validity into venue execution eligibility."""
        status = self.router.route_status.setdefault(venue, VenueRouteStatus())
        previous = status.venue_enabled
        status.venue_enabled = valid
        mode = "ACTIVE" if valid else "RISK_REDUCING_ONLY"
        self.ledger.record(
            "FEED_CONTROL_STATE_TRANSITION", now_ns,
            venue=venue,
            previous_mode=("ACTIVE" if previous else "RISK_REDUCING_ONLY"),
            mode=mode, reason=reason,
            new_risk_allowed=valid, risk_reducing_allowed=True,
        )
        if valid:
            return 0
        return self._cancel_orders(
            reason, now_ns, venue=venue, preserve_risk_reducing=True,
            ledger_event="FEED_CONTROL_VENUE_CANCEL",
        )

    def route_order(
        self,
        request: CanonicalOrderRequest,
        book: OrderBook | None = None,
    ) -> tuple[ExecutionCallback, ...]:
        """Common EMS entry point used unchanged by backtest and paper adapters."""
        if self.order_owner_guard is not None:
            self.order_owner_guard()
        if not self._save_held(cancel=request.action == OrderAction.CANCEL):
            raise ValueError(NOT_SENT + "journal_save_failed")
        return self.router.route(request, book)

    def route_strategy_order(
        self,
        instruction: RoutingInstruction,
        books: dict[tuple[str, str], OrderBook],
    ) -> RoutingResult:
        if self.order_owner_guard is not None:
            self.order_owner_guard()
        if not self._save_held():
            raise ValueError(NOT_SENT + "journal_save_failed")
        return self.router.route_controlled(instruction, books)

    def write_execution_trace(self, path: Path) -> dict[str, object]:
        return self.router.write_trace(path)

    def recalculate_account_state(
        self,
        *,
        mark_prices: dict[tuple[str, str], Decimal] | None = None,
        initial_capital_by_venue: dict[str, Decimal] | None = None,
    ) -> dict[str, object]:
        """Derive position, PnL, balances, and capacity from the event ledger."""
        return self.ledger.recalculate_account_state(
            mark_prices=mark_prices,
            initial_capital_by_venue=initial_capital_by_venue,
            reserved_capacity=self.risk.capacity_snapshot(),
        )

    def write_account_state(
        self,
        path: Path,
        *,
        mark_prices: dict[tuple[str, str], Decimal] | None = None,
        initial_capital_by_venue: dict[str, Decimal] | None = None,
    ) -> dict[str, object]:
        state = self.recalculate_account_state(
            mark_prices=mark_prices,
            initial_capital_by_venue=initial_capital_by_venue,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        return state

    def reconcile_risk_state(
        self,
        *,
        now_ns: int,
        venue_orders: dict[str, VenueOrderSnapshot] | None = None,
        venue_risk: tuple[VenueRiskSnapshot, ...] = (),
        require_venue_orders: bool = True,
        require_complete_opportunities: bool = False,
        position_tolerance: Decimal = Decimal("0"),
        balance_tolerance: Decimal = Decimal("0"),
        report_path: Path | None = None,
        venue_balances: tuple = (),
    ) -> ReconciliationReport:
        """Run the RMS release gate against testnet REST/private-stream state."""
        was_active = self.risk.kill_switch
        report = self.risk.reconcile(
            plans=self.plans, ledger=self.ledger, now_ns=now_ns,
            venue_orders=venue_orders, venue_risk=venue_risk,
            require_venue_orders=require_venue_orders,
            require_complete_opportunities=require_complete_opportunities,
            position_tolerance=position_tolerance,
            balance_tolerance=balance_tolerance, venue_balances=venue_balances,
            instruments=self.instruments,
        )

        payload = report.to_dict()
        self.ledger.record(
            "RMS_RECONCILIATION", now_ns,
            reconciliation_id=report.reconciliation_id,
            decision=report.decision.value,
            issue_count=len(report.issues),
            report=payload,
        )
        for plan in self.plans.values():
            self._persist(
                plan, now_ns, "RMS_RECONCILIATION",
                reconciliation_id=report.reconciliation_id,
                decision=report.decision.value,
                issues=list(report.issues),
            )
        if report_path is not None:
            report.write(report_path)
        if self.risk.kill_switch and not was_active:
            cancelled = self.cancel_open_orders(
                "RMS reconciliation rejected", now_ns
            )
            self.ledger.record(
                "KILL_SWITCH_CANCEL_ALL_COMPLETE", now_ns,
                source="RMS_RECONCILIATION", cancelled_orders=cancelled,
                risk_reducing_orders_allowed=(
                    self.residual_policy.allow_risk_reducing_under_stop
                ),
            )
        return report

    FLATTEN_STRATEGY_ID = "risk-flatten"
    FLATTEN_MAX_ATTEMPTS = 20

    def retry_flatten(self, venue: str, now_ns: int) -> int:
        """A new book on ``venue``: retry its open flatten plans now, not on the timer."""
        retried = 0
        for plan in list(self.live_plans()):
            if plan.inherited_base and plan.state != PlanState.CLOSED and plan.opportunity.buy_venue == venue and plan.parent_id not in self._unwind_dust:
                self._finalize_plan(plan, now_ns, self._books)
                retried += 1
        return retried

    def open_flatten_plan(
        self, venue: str, instrument_id: str, exposure: Decimal, now_ns: int, reason: str, *, shadow: bool = False,
    ) -> ParentPlan:
        """Close ``exposure`` (signed base) on ``venue`` with reduce-only unwinds.

        Used after a venue liquidation leaves the other leg of a hedge open. The
        plan reuses the residual-unwind machinery (retries, escalation to
        aggressive, risk-reducing orders allowed under the kill switch) but
        targets flat on the position's own venue. It is not a strategy
        opportunity and holds no risk reservation.
        """
        book = self._books.get((venue, instrument_id))
        mid = (book.best_bid + book.best_ask) / Decimal("2") if book is not None and book.bids and book.asks else Decimal("0")
        sequence = sum(1 for p in self.plans.values() if p.inherited_base) + 1
        opportunity = Opportunity(
            opportunity_id=stable_id("flatten-opportunity", venue, instrument_id, now_ns, sequence),
            strategy_id=self.FLATTEN_STRATEGY_ID, instrument_id=instrument_id, observed_ts_ns=now_ns,
            buy_venue=venue, sell_venue=venue, buy_price=mid, sell_price=mid, quantity=abs(exposure),
            gross_edge_bps=Decimal("0"), estimated_net_edge_bps=Decimal("0"),
            source_event_ids=(reason[:80], str(now_ns)),
        )
        plan = ParentPlan(
            parent_id=stable_id("flatten-parent", opportunity.opportunity_id), opportunity=opportunity,
            children=[], state=PlanState.HEDGE_UNWIND, inherited_base=exposure,
            residual_since_ts_ns=now_ns,
            transitions=[{"ts_ns": now_ns, "state": PlanState.HEDGE_UNWIND.value, "reason": reason}],
        )
        self.plans[plan.parent_id] = plan
        self._pair_touch(plan.parent_id)
        if shadow:
            self._flatten_shadow.add(plan.parent_id)
            self._persist(plan, now_ns, "FLATTEN_SHADOW")
        self._recompute_plan_economics(plan, now_ns)
        self.ledger.record(
            "RISK_FLATTEN_OPENED", now_ns, parent_id=plan.parent_id, venue=venue,
            instrument_id=instrument_id, exposure=exposure, reason=reason,
        )
        self._persist(plan, now_ns, "RISK_FLATTEN_OPENED", venue=venue, exposure=exposure, reason=reason)
        return self._finalize_plan(plan, now_ns, self._books)

    def locked_balances(self) -> dict[tuple[str, str], Decimal]:
        """Funds held by open hedge/unwind orders at the venue (ECO05 "locked").

        A sell locks base, a buy locks quote (remaining x limit price, plus the
        taker fee when it is charged in quote). Primary legs are covered by
        their package reservation instead, so nothing is counted twice.
        """
        out: dict[tuple[str, str], Decimal] = {}
        for (venue, instrument_id), (buys, sells) in self.open_risk_orders().items():
            base, quote = self._assets(venue, instrument_id)
            if sells:
                out[(venue, base)] = out.get((venue, base), Decimal("0")) + sells
            if buys:
                price = max((
                    order.limit_price for plan in self.live_plans() for order in plan.children
                    if order.venue == venue and order.instrument_id == instrument_id and order.side == Side.BUY
                    and order.order_role != "PRIMARY"
                    and order.state in LIVE_ORDER_STATES
                ), default=Decimal("0"))
                fee, fee_asset = self.risk._reserve_fee(venue, instrument_id, 0) if hasattr(self.risk, "_reserve_fee") else (Decimal("0"), "QUOTE")
                amount = buys * price * (Decimal("1") + (fee if fee_asset == "QUOTE" else Decimal("0")))
                out[(venue, quote)] = out.get((venue, quote), Decimal("0")) + amount
        return out

    def _consume_reservation(self, event) -> None:
        """A primary leg filled (partly): its reservation now holds only the remainder."""
        if event.event_type != EconomicEventType.TRADE_FILL:
            return
        plan = self.plans.get(event.reference_id)
        if plan is None:
            return
        order = next((o for o in plan.children if o.order_id == event.order_id), None)
        if order is None or order.order_role != "PRIMARY" or not order.quantity:
            return
        self.risk.consume(plan.opportunity.opportunity_id, order.venue, order.filled_quantity / order.quantity)

    def open_risk_orders(self) -> dict[tuple[str, str], tuple[Decimal, Decimal]]:
        """Remaining (buy, sell) quantity of open hedge/unwind orders per venue and instrument.

        Primary package legs are covered by their risk reservation; hedges and
        unwinds are not, so margin counts them here (ECO04).
        """
        out: dict[tuple[str, str], tuple[Decimal, Decimal]] = {}
        for plan in self.live_plans():
            if plan.parent_id in self._quote_plans:
                continue            # 2i item 4 (owner 17 Nov; MM C3): a quote-book exit's UNWIND child is covered by its OWN package reservation (reserve(..., side)); counting it here too locked its base twice
            for order in plan.children:
                if order.order_role == "PRIMARY" or order.state not in LIVE_ORDER_STATES:
                    continue
                remaining = order.quantity - order.filled_quantity
                buys, sells = out.get((order.venue, order.instrument_id), (Decimal("0"), Decimal("0")))
                if order.side == Side.BUY:
                    buys += remaining
                else:
                    sells += remaining
                out[(order.venue, order.instrument_id)] = (buys, sells)
        return out

    def evaluate_margin(
        self, *, now_ns: int,
        mark_prices: dict[tuple[str, str], Decimal] | None = None,
        initial_capital_by_venue: dict[str, Decimal] | None = None,
        venue_risk: tuple[VenueRiskSnapshot, ...] = (),
    ):
        """Evaluate margin now; a new breach cancels open orders through the kill switch."""
        was_active = self.risk.kill_switch
        report = self.risk.evaluate_margin(
            ledger=self.ledger, now_ns=now_ns, mark_prices=mark_prices,
            initial_capital_by_venue=initial_capital_by_venue,
            instruments=self.instruments, venue_risk=venue_risk,
            open_orders=self.open_risk_orders(),
        )
        if self.risk.kill_switch and not was_active:
            cancelled = self.cancel_open_orders("RMS margin breach", now_ns)
            self.ledger.record(
                "KILL_SWITCH_CANCEL_ALL_COMPLETE", now_ns,
                source="RMS_MARGIN", cancelled_orders=cancelled,
                risk_reducing_orders_allowed=(
                    self.residual_policy.allow_risk_reducing_under_stop
                ),
            )
        return report

    def write_margin_status(
        self,
        path: Path,
        *,
        now_ns: int,
        mark_prices: dict[tuple[str, str], Decimal] | None = None,
        initial_capital_by_venue: dict[str, Decimal] | None = None,
        venue_risk: tuple[VenueRiskSnapshot, ...] = (),
    ) -> dict[str, object]:
        report = self.evaluate_margin(
            now_ns=now_ns, mark_prices=mark_prices,
            initial_capital_by_venue=initial_capital_by_venue, venue_risk=venue_risk,
        )
        report.write(path)
        return report.to_dict()

    def kill_switch_snapshot(self) -> dict[str, object]:
        return self.risk.kill_switch_snapshot(
            allow_risk_reducing_orders=(
                self.residual_policy.allow_risk_reducing_under_stop
            )
        )

    def activate_kill_switch(
        self, *, reason: str, now_ns: int, operator_id: str,
        source: str = "PM", cancel_all: bool = True, keep_risk_reducing: bool = False,
    ) -> dict[str, object]:
        """`keep_risk_reducing` (owner 16 Nov, the daily loss stop and the missing-marks kill): cancel the quotes and every other risk-increasing order, let hedges and unwinds already in flight
        finish (a cancelled hedge would leave naked exposure), and do not finalise the open plans. Off by default: every earlier caller is unchanged."""
        self.risk.activate_kill_switch(
            now_ns=now_ns, reason=reason, source=source,
            ledger=self.ledger, operator_id=operator_id,
        )
        if keep_risk_reducing:
            cancelled = self._cancel_orders(reason, now_ns, venue=None, preserve_risk_reducing=True, ledger_event="BOOK_INTEGRITY_CANCEL_ALL") if cancel_all else 0
            self.ledger.record(
                "KILL_SWITCH_CANCEL_ALL_COMPLETE", now_ns,
                source=source, operator_id=operator_id,
                cancel_all=cancel_all, cancelled_orders=cancelled,
                risk_reducing_orders_allowed=True, risk_reducing_orders_kept=True,
            )
            return self.kill_switch_snapshot()
        cancelled = self.cancel_open_orders(reason, now_ns) if cancel_all else 0
        self.ledger.record(
            "KILL_SWITCH_CANCEL_ALL_COMPLETE", now_ns,
            source=source, operator_id=operator_id,
            cancel_all=cancel_all, cancelled_orders=cancelled,
            risk_reducing_orders_allowed=(
                self.residual_policy.allow_risk_reducing_under_stop
            ),
        )
        for plan in self.plans.values():
            if plan.state != PlanState.CLOSED:
                self._finalize_plan(
                    plan, self._next_execution_ts(now_ns), self._books
                )
        return self.kill_switch_snapshot()

    def recover_kill_switch(
        self, *, now_ns: int, operator_id: str,
        venue_orders: dict[str, VenueOrderSnapshot] | None = None,
        venue_risk: tuple[VenueRiskSnapshot, ...] = (),
        require_venue_orders: bool = False,
        report_path: Path | None = None,
    ) -> dict[str, object]:
        report = self.reconcile_risk_state(
            now_ns=now_ns, venue_orders=venue_orders, venue_risk=venue_risk,
            require_venue_orders=require_venue_orders,
            require_complete_opportunities=True,
            report_path=report_path,
        )
        self.risk.reset_kill_switch(
            now_ns=now_ns, reconciliation=report,
            ledger=self.ledger, operator_id=operator_id,
        )
        return self.kill_switch_snapshot()

    def dispatch_stats_snapshot(self) -> dict[str, object]:
        durations = [item.dispatch_duration_ns for item in self.dispatch_measurements]
        return {
            "policy": self.dispatch_policy.value,
            "children_dispatched": len(self.dispatch_measurements),
            "callbacks_observed": sum(
                item.callback_count for item in self.dispatch_measurements
            ),
            "min_dispatch_duration_ns": min(durations) if durations else 0,
            "max_dispatch_duration_ns": max(durations) if durations else 0,
            "measurements": [item.to_dict() for item in self.dispatch_measurements],
        }

    def state_machine_stats_snapshot(self) -> dict[str, object]:
        updates = [
            update
            for plan in self.plans.values()
            for order in plan.children
            for update in order.state_updates
        ]
        outcomes: dict[str, int] = {}
        for plan in self.plans.values():
            key = plan.terminal_outcome or "OPEN"
            outcomes[key] = outcomes.get(key, 0) + 1
        return {
            "schema_version": "1.0.0",
            "terminal_parent_state": PlanState.CLOSED.value,
            "plans": len(self.plans),
            "closed_plans": sum(
                plan.state == PlanState.CLOSED for plan in self.plans.values()
            ),
            "order_updates": len(updates),
            "updates_by_source": {
                source.value: sum(
                    str(update["source"]) == source.value for update in updates
                )
                for source in OrderUpdateSource
            },
            "terminal_outcomes": dict(sorted(outcomes.items())),
            "terminal_conflicts_resolved": sum(
                event["event_type"] == "ORDER_TERMINAL_CONFLICT_RESOLVED"
                for event in self.ledger.events
            ),
            "duplicates_suppressed": sum(
                event["event_type"] == "ORDER_UPDATE_DUPLICATE_SUPPRESSED"
                for event in self.ledger.events
            ),
        }

    def residual_risk_snapshot(self) -> dict[str, object]:
        policy = self.residual_policy
        open_residuals = [
            plan for plan in self.live_plans()
            if plan.state != PlanState.CLOSED and plan.residual_base != 0 and plan.parent_id not in self._quote_plans
        ]
        return {
            "schema_version": "1.0.0",
            "policy": {
                "max_residual_base": str(policy.max_residual_base),
                "max_residual_age_ns": policy.max_residual_age_ns,
                "hedge_venue_priority": list(policy.hedge_venue_priority),
                **({"max_residual_base_by_venue": {v: str(c) for v, c in policy.max_residual_base_by_venue}} if policy.max_residual_base_by_venue else {}),   # three or more venues only
                "unwind_urgency": policy.unwind_urgency.value,
                "unwind_price_slippage_bps": str(
                    policy.unwind_price_slippage_bps
                ),
                "allow_risk_reducing_under_stop": (
                    policy.allow_risk_reducing_under_stop
                ),
                "max_unwind_attempts": policy.max_unwind_attempts,
                "max_one_sided_notional": str(policy.max_one_sided_notional),
            },
            "open_residual_plans": len(open_residuals),
            "lot_residual_alarm": self.lot_residual_alarm,
            "carried_residual_base": str(self.carried_residual_base()),
            # Net unhedged base across open and closed plans: what the account
            # actually holds because legs did not pair up.
            "total_residual_base": str(abs(
                self.carried_residual_base()
                + sum((self._counted_residual(plan) for plan in open_residuals), Decimal("0"))
                + (self.dust_balance_total() if self.dust_on else Decimal("0"))          # carried hedge dust: in the balance once, never in a plan
            )),
            "open_residual_base": str(sum(
                (abs(self._counted_residual(plan)) for plan in open_residuals), Decimal("0")
            )),
            "unwind_children": self._live_unwind_total if policy.running_totals != "recompute" else sum(
                order.order_role == "UNWIND"
                for plan in self.plans.values() for order in plan.children
            ),
            "limit_breaches": self.ledger.count_events("RESIDUAL_LIMIT_BREACH"),
            "legging_limit_bindings": self.ledger.count_events("LEGGING_LIMIT_BOUND"),
            "legging_control_overrides": self.ledger.count_events("LEGGING_CONTROL_OVERRIDE"),
            **({"carried_dust_base": str(self.dust_balance_total())} if self.dust_on else {}),
        }

    def _recompute_plan_economics(
        self, plan: ParentPlan, ts_ns: int | None = None
    ) -> None:
        raw_residual = plan.inherited_base + sum(
            order.filled_quantity if order.side == Side.BUY else -order.filled_quantity
            for order in plan.children
        )
        dust_adj = self._dust_plan_adj.get(plan.parent_id)
        was = plan.residual_base
        plan.residual_base = raw_residual if not dust_adj else raw_residual + dust_adj      # dust carry: what the limits read; the MARK below stays on the raw residual so plan P&L equals the equity P&L
        if plan.residual_base != was:
            self._pair_touch(plan.parent_id)
        plan.gross_pnl = sum(
            -order.filled_quantity * order.average_price
            if order.side == Side.BUY
            else order.filled_quantity * order.average_price
            for order in plan.children
        )
        plan.fees = sum(order.fee for order in plan.children)
        if raw_residual:
            plan.residual_mark_price = self._residual_mark_price(plan)
            plan.residual_mark_value = raw_residual * plan.residual_mark_price
        else:
            plan.residual_mark_price = Decimal("0")
            plan.residual_mark_value = Decimal("0")
        inherited_value = (
            plan.inherited_base * self._residual_mark_price(plan) if plan.inherited_base else Decimal("0")
        )
        plan.net_pnl = (
            plan.gross_pnl + plan.residual_mark_value - inherited_value - plan.fees - plan.unwind_cost
        )

        if plan.residual_base == 0:
            plan.residual_since_ts_ns = None
        elif plan.residual_since_ts_ns is None and ts_ns is not None:
            m = self._maker_exec                                     # Step 1e: the venue's execution time of the fill that opened the residual, when this update carried one (else local receipt)
            plan.residual_since_ts_ns = m[2] if (m is not None and m[0] == plan.parent_id and m[1] == ts_ns) else ts_ns

    def mark_one_leg_plans(self, ts_ns: int | None = None) -> int:
        """11 Dec (sor.parent.one_leg; no plan of the kind = nothing done, the default): a one-leg parent's child keeps its fills as the parent's position after it closes (as a quote's inventory),
        so its residual would stay marked at the mid of its close; equity marks the same position at the run's closing books. A breaker flatten of that position is a flatten plan that inherits
        it (valued at the flatten's mid). At the end of a run with a one-leg plan the caller re-marks EVERY plan that carries a residual or an inherited base on the current books, so each held
        or handed-over quantity is valued at one price, as equity values it (the plan-against-equity check then compares like with like). Returns the number re-marked; changes no order and no
        decision; a run without a one-leg plan is untouched."""
        if not self._one_leg_plans:
            return 0
        n = 0
        for plan in self.plans.values():
            if plan.inherited_base or plan.residual_mark_value or plan.residual_base or plan.parent_id in self._one_leg_plans:
                self._recompute_plan_economics(plan, ts_ns)
                n += 1
        return n

    def _residual_mark_price(self, plan: ParentPlan) -> Decimal:
        """Mid across the instrument's valid books (falls back to the signal prices)."""
        mids = [
            (book.best_bid + book.best_ask) / Decimal("2")
            for (venue, instrument_id), book in (self._books or {}).items()
            if instrument_id == plan.opportunity.instrument_id and book.bids and book.asks
        ]
        if mids:
            return sum(mids, start=Decimal("0")) / len(mids)
        return (plan.opportunity.buy_price + plan.opportunity.sell_price) / Decimal("2")

    def _counted_residual(self, plan: ParentPlan) -> Decimal:
        """What a plan adds to the residual totals. A breaker flatten plan (`_flatten_shadow`) inherited an exposure that other plans already carry (or that the ledger holds as dust): counting its inherited base
        again double-counted it (0.0076 SOL read as 0.0152 in the 2c run), so only its own fills count. A liquidation flatten inherits exposure no plan holds and counts in full."""
        return plan.residual_base - plan.inherited_base if plan.parent_id in self._flatten_shadow else plan.residual_base

    def open_plan_position_by_venue(self) -> dict[str, Decimal]:
        """Signed base per venue that the OPEN plans (not closed, not a breaker flatten) still manage: their own fills, plus the exposure a liquidation flatten inherited. The breaker's flatten leaves it to them
        (a hedge chain that is retrying or unwinding closes it once): flattening it too exited the same exposure twice in the 2c rehearsal."""
        out: dict[str, Decimal] = {}
        exhausted_out = self.residual_policy.exhausted_flatten
        for plan in self.live_plans():
            if plan.state == PlanState.CLOSED or plan.parent_id in self._flatten_shadow:
                continue
            if exhausted_out and plan.parent_id in self.unwind_exhausted_alarms:
                continue                  # owner 3 Dec (item 3): an exhausted plan manages nothing any more: the breaker's net flatten includes its residual
            for order in plan.children:
                if order.filled_quantity:
                    out[order.venue] = out.get(order.venue, Decimal("0")) + (order.filled_quantity if order.side == Side.BUY else -order.filled_quantity)
            if plan.inherited_base:
                venue = plan.opportunity.buy_venue
                out[venue] = out.get(venue, Decimal("0")) + plan.inherited_base
        return out

    def escalate_open_chains(self, now_ns: int, reason: str) -> list[str]:
        """On a breaker trip: every hedge chain that has no order in flight (not sent, rejected, waiting to retry, partly filled) is escalated NOW, so its own deterministic unwind closes the exposure once instead of
        waiting out the retries. A chain with an order in flight or unknown stays as it is (the order may still fill). Returns the chain ids escalated."""
        moved: list[str] = []
        dropped = 0
        if self.sched_rows:                                                      # 9B: a piece not yet sent is a hedge with nothing in flight: dropped, so the plan's own unwind closes that exposure NOW
            for pid in list(self._hedge_sched):
                if pid in self.plans:
                    dropped += len(self._hedge_sched.get(pid, []))
                    self._hedge_schedule_cancel(self.plans[pid], now_ns, reason)
        for parent_id, chains in list(self.hedge_chains.items()):
            plan = self.plans.get(parent_id)
            if plan is None or plan.state == PlanState.CLOSED:
                continue
            if self._journal_down is not None and any(self._unconfirmed_replacement(order) for order in plan.children):
                continue                  # 23 Dec: nothing can leave in an outage, and a plan with an unconfirmed amend is never unwound: its waiting hedge stays first in line for the disk
            for chain in list(chains.values()):
                if chain.state in (HedgeState.MAKER_FILLED, HedgeState.HEDGE_PENDING, HedgeState.REJECTED, HedgeState.RETRYING, HedgeState.PARTIALLY_FILLED) and chain.exposure_closed_ts is None:
                    self._hedge_retry_due.pop(chain.chain_id, None)
                    self._hedge_held.pop(chain.chain_id, None)
                    self._hedge_move(plan, chain, HedgeState.ESCALATED, now_ns, reason)
                    moved.append(chain.chain_id)
        if moved:
            self.ledger.record("HEDGE_CHAINS_ESCALATED", now_ns, chain_ids=moved, reason=reason)
        if moved or dropped:
            self._hedge_progress_all(now_ns)
        return moved

    def carried_residual_base(self, exclude: ParentPlan | None = None) -> Decimal:
        """Signed residual left open by closed plans (derived, so restart-safe). 14 Dec (oms.running_totals on): from the plans that leave one (live_plans keeps them)."""
        if self.residual_policy.running_totals != "recompute":
            self.live_plans()
            left_out = exclude.parent_id if exclude is not None and self.plans.get(exclude.parent_id) is exclude else None
            places = min((e for e, n in self._carried_count.items() if n > (e == self._carried_places.get(left_out))), default=0)
            kept = sum((x for pid, x in self._live_carried.items() if pid != left_out), Decimal((0, (0,), min(0, places))))
            return kept if self.residual_policy.running_totals != "check" else _checked_total("the carried residual", kept, self._carried_residual_full(exclude))
        return self._carried_residual_full(exclude)

    def _carried_residual_full(self, exclude: ParentPlan | None) -> Decimal:
        return sum(
            (
                self._counted_residual(plan) for plan in self.plans.values()
                if plan.state == PlanState.CLOSED and plan is not exclude and plan.parent_id not in self._quote_plans      # a quote's fills are inventory (the pair cap), not an arb residual
            ),
            Decimal("0"),
        )

    def _residual_event(
        self, plan: ParentPlan, event_type: str, ts_ns: int, **payload: object
    ) -> None:
        if self.residual_policy.events_on_change:                  # coordinator queue item 4 (owner 3 Dec, H04 case B; OFF): a row only when the residual's state changes
            key = (plan.state, plan.residual_base, plan.unwind_attempts, tuple(payload.get("open_order_ids") or ()))
            last = self._residual_event_last.setdefault(plan.parent_id, {})
            if last.get(event_type) == key:
                self.realism_counters["residual_events_suppressed"] = self.realism_counters.get("residual_events_suppressed", 0) + 1
                return
            last[event_type] = key
        common = {
            "parent_id": plan.parent_id,
            "opportunity_id": plan.opportunity.opportunity_id,
            "residual_base": plan.residual_base,
            **payload,
        }
        self.ledger.record(event_type, ts_ns, **common)
        self._persist(plan, ts_ns, event_type, **common)

    def _one_sided_notional(
        self, plan: ParentPlan,
        books: dict[tuple[str, str], OrderBook] | None = None,
    ) -> Decimal:
        if plan.residual_base == 0:
            return Decimal("0")
        source = books if books is not None else self._books
        prices = [
            (book.best_bid + book.best_ask) / Decimal("2")
            for (venue, instrument_id), book in source.items()
            if instrument_id == plan.opportunity.instrument_id
            and book.bids and book.asks
        ]
        fallback = max(plan.opportunity.buy_price, plan.opportunity.sell_price)
        return abs(plan.residual_base) * (max(prices) if prices else fallback)

    @staticmethod
    def _order_reduces_residual(plan: ParentPlan, order: ChildOrder) -> bool:
        if plan.residual_base == 0:
            return False
        signed_quantity = (
            order.quantity if order.side == Side.BUY else -order.quantity
        )
        return abs(plan.residual_base + signed_quantity) < abs(plan.residual_base)

    def _residual_within_bound(self, plan: ParentPlan) -> bool:
        """Exactly flat is always within bound, whatever the configured cap
        (including a cap of exactly zero, meaning "no residual tolerated").
        A nonzero residual breaches once it reaches the cap: the cap is a
        hard ceiling, not a threshold a plan may rest on indefinitely."""
        if plan.residual_base == 0:
            return True
        if plan.inherited_base:
            return False        # a flatten plan's target is flat, not "within bound"
        cap = self._residual_cap(plan)
        if abs(plan.residual_base) >= cap:
            return False
        # The bound applies to the total left open, not to each plan alone:
        # residuals "within bound" one at a time must not pile up past it. A
        # residual that reduces the carried exposure is always acceptable.
        carried = self.carried_residual_base(exclude=plan)
        total = carried + plan.residual_base
        return abs(total) < cap or abs(total) <= abs(carried)

    def _assess_legging_risk(
        self, plan: ParentPlan, ts_ns: int,
        books: dict[tuple[str, str], OrderBook] | None = None,
    ) -> tuple[str, ...]:
        self._recompute_plan_economics(plan, ts_ns)
        policy = self.residual_policy
        notional = self._one_sided_notional(plan, books)
        elapsed_ns = (
            max(0, ts_ns - plan.residual_since_ts_ns)
            if plan.residual_since_ts_ns is not None else 0
        )
        codes: list[str] = []
        if not self._residual_within_bound(plan):
            codes.append("MAX_RESIDUAL_BASE")
        if notional > policy.max_one_sided_notional:
            codes.append("MAX_ONE_SIDED_NOTIONAL")
        if plan.residual_base != 0 and elapsed_ns >= policy.max_residual_age_ns:
            codes.append("MAX_RESIDUAL_DURATION")
        binding = tuple(codes)
        previous = self._legging_bound_codes.get(plan.parent_id, ())
        if binding and binding != previous:
            remaining_hedges = [
                order.order_id for order in plan.children
                if order.order_role == "PRIMARY"
                and order.state in UNFILLED_LIVE_ORDER_STATES
                and self._order_reduces_residual(plan, order)
            ]
            action = (
                "DISPATCH_REMAINING_HEDGE" if remaining_hedges
                else "HEDGE_UNWIND"
            )
            self._residual_event(
                plan, "LEGGING_LIMIT_BOUND", ts_ns,
                binding_codes=list(binding),
                one_sided_notional=notional,
                elapsed_ns=elapsed_ns,
                action=action,
                hedge_order_ids=remaining_hedges,
            )
            self._legging_bound_codes[plan.parent_id] = binding
        elif not binding and previous:
            self._residual_event(
                plan, "LEGGING_LIMIT_CLEARED", ts_ns,
                previous_binding_codes=list(previous),
                one_sided_notional=notional,
                elapsed_ns=elapsed_ns,
            )
            self._legging_bound_codes.pop(plan.parent_id, None)
        return binding

    def _record_legging_control_override(
        self, plan: ParentPlan, order: ChildOrder, routing: RoutingResult,
        ts_ns: int, *, global_stop_override: bool = False,
    ) -> None:
        controls = [
            f"{check.venue}:{control}"
            for check in routing.checks for control in check.control_overrides
        ]
        if global_stop_override:
            controls.append("GLOBAL:kill_switch")
        if controls:
            self._residual_event(
                plan, "LEGGING_CONTROL_OVERRIDE", ts_ns,
                order_id=order.order_id, venue=order.venue,
                order_role=order.order_role, risk_reducing=True,
                controls=controls,
                action="ALLOW_RISK_REDUCING_HEDGE",
            )

    def _unwind_price(
        self, venue: str, instrument_id: str, side: Side,
        book: OrderBook, urgency: UnwindUrgency, ts_ns: int,
    ) -> tuple[Decimal | None, OrderType, TimeInForce, bool]:
        if urgency == UnwindUrgency.AGGRESSIVE:
            band = self.residual_policy.aggressive_unwind_band_bps
            if band is None:
                return None, OrderType.MARKET, TimeInForce.IOC, False
            # owner 3 Dec (item 2): still price-banded: a LIMIT IOC at the touch -/+ the wider aggressive band, on the grid without loosening (the same rule as the normal unwind)
            spec = self.instruments.get(venue, instrument_id, ts_ns)
            m = band / Decimal("10000")
            raw = book.best_ask * (Decimal("1") + m) if side == Side.BUY else book.best_bid * (Decimal("1") - m)
            return limit_on_grid(side.value, raw, spec.tick_size), OrderType.LIMIT, TimeInForce.IOC, False
        if urgency == UnwindUrgency.PASSIVE:
            price = book.best_bid if side == Side.BUY else book.best_ask
            return price, OrderType.LIMIT, TimeInForce.GTC, True
        # Round against the instrument version effective at the same
        # timestamp the resulting order will carry as created_ts_ns, so the
        # rounding here and the router's validation agree even when an
        # instrument-status change lands between plan creation and unwind.
        spec = self.instruments.get(venue, instrument_id, ts_ns)
        multiplier = self.residual_policy.unwind_price_slippage_bps / Decimal("10000")
        # Owner 12 Nov: a rounding to the grid never loosens the cap (a buy limit rounds down, a sell limit rounds up), the same rule as the hedge cap (hedge_cap_on_grid).
        raw_price = book.best_ask * (Decimal("1") + multiplier) if side == Side.BUY else book.best_bid * (Decimal("1") - multiplier)
        price = limit_on_grid(side.value, raw_price, spec.tick_size)
        return price, OrderType.LIMIT, TimeInForce.IOC, False

    def _residual_cap(self, plan: ParentPlan) -> Decimal:
        """The residual bound for this plan. K3B phase 2 step 2 (owner 2 Dec): with a per-venue map (three or more venues), one lot of the plan's hedge venue by name (the venue of its HEDGE child);
        a plan with no hedge child yet takes the smaller of its own two venues' bounds (ASSUMED, the cautious side). No map (every two-venue profile): the single max_residual_base, as before."""
        by_venue = dict(self.residual_policy.max_residual_base_by_venue)
        if not by_venue:
            return self.residual_policy.max_residual_base
        hedge = next((o.venue for o in plan.children if o.order_role == "HEDGE"), None)
        if hedge in by_venue:
            return by_venue[hedge]
        own = [by_venue[v] for v in (plan.opportunity.buy_venue, plan.opportunity.sell_venue) if v in by_venue]
        return min(own) if own else self.residual_policy.max_residual_base

    @staticmethod
    def _maker_venue(plan: ParentPlan) -> str | None:
        """Part 1.1: the venue of the plan's resting maker quote (its post-only PRIMARY children), the venue that holds the position the residual came from; None when there is no single one."""
        venues = {o.venue for o in plan.children if o.order_role == "PRIMARY" and o.post_only}
        return next(iter(venues)) if len(venues) == 1 else None

    def _maker_first_applies(self, plan: ParentPlan) -> bool:
        """Part 1.1 (residual_policy.unwind_maker_venue_first): ENTRY plans only. A flatten plan already closes where the position is; a CLOSING plan keeps the configured order and so
        completes the close reduce-only (owner 4 Dec 21:30, "WHAT IS LEFT" item 1)."""
        return self.residual_policy.unwind_maker_venue_first and not plan.inherited_base and plan.parent_id not in self._close_pair_plans

    def _unwind_venues(self, plan: ParentPlan) -> tuple[str, ...]:
        venues = self._configured_unwind_venues(plan)
        if self._maker_first_applies(plan):                                 # REMAINING ORDER 4 Dec, Part 1.1 (OFF): an entry plan's maker venue first
            maker = self._maker_venue(plan)
            if maker in venues:
                venues = (maker,) + tuple(v for v in venues if v != maker)
        return venues

    def _configured_unwind_venues(self, plan: ParentPlan) -> tuple[str, ...]:
        if plan.inherited_base:
            # Close the position where it is: a hedge elsewhere would open a new one.
            return (plan.opportunity.buy_venue,)
        configured = self.residual_policy.hedge_venue_priority
        if len(configured) > 2:
            # K3B phase 2 step 2 (owner 2 Dec): with three or more venues a residual is unwound only on the plan's own two venues, in the configured order (no new position on a venue the plan
            # never traded). Two or fewer listed: unchanged.
            own = (plan.opportunity.buy_venue, plan.opportunity.sell_venue)
            return tuple(v for v in configured if v in own) or tuple(dict.fromkeys(own))
        if configured:
            return configured
        return tuple(dict.fromkeys((
            plan.opportunity.buy_venue, plan.opportunity.sell_venue
        )))

    @staticmethod
    def _open_unwind_orders(plan: ParentPlan) -> list[ChildOrder]:
        return [
            order for order in plan.children
            if order.order_role == "UNWIND"
            and order.state in LIVE_ORDER_STATES
        ]

    def _cancel_expired_unwinds(self, plan: ParentPlan, ts_ns: int) -> None:
        for order in self._open_unwind_orders(plan):
            request = CanonicalOrderRequest.create(
                action=OrderAction.CANCEL,
                order_id=order.order_id,
                target_order_id=order.order_id,
                parent_opportunity_id=order.opportunity_id,
                parent_order_id=order.parent_id,
                instrument_id=order.instrument_id,
                venue=order.venue,
                side=order.side,
                price=order.limit_price,
                quantity=order.quantity,
                order_type=OrderType.LIMIT,
                time_in_force=TimeInForce.GTC,
                reduce_only=True,
                created_ts_ns=ts_ns,
                idempotency_key=stable_id("expired-unwind-cancel", order.order_id),
            )
            self._residual_event(
                plan, "UNWIND_DEADLINE_CANCEL_INTENT", ts_ns,
                order_id=order.order_id, venue=order.venue,
            )
            if not self._save_held():
                return                                                    # 18 Dec: asked again at the next look at the plan; it does not go ahead of the disk (23 Dec): its replacement could not follow
            callbacks = self.route_order(request)
            self._record_order_action(
                plan, order, request, "CANCEL", "DISPATCHED", ts_ns,
                target_order_id=order.order_id,
            )
            for callback in callbacks:
                callback_ts = self._next_execution_ts(ts_ns)
                self._ingest_request_callback(plan, order, request, callback, callback_ts)
                self._residual_event(
                    plan, "UNWIND_DEADLINE_CANCEL_CALLBACK", callback_ts,
                    order_id=order.order_id, venue=order.venue,
                    callback_type=callback.event_type.value,
                )

    def _decision_book(self, book):
        """OWN-1: the book a decision reads: net of our withheld takes when net_book is set, else the public book itself."""
        return self.net_book(book) if self.net_book is not None and book is not None else book

    def _unwind_attempts_allowed(self, plan: ParentPlan) -> int:
        # A flatten plan keeps trying (bounded) until flat: it is closing exposure
        # a venue liquidation left behind, not a strategy residual.
        policy = self.residual_policy
        if plan.parent_id in self._exhausted_flatten_plans:
            return policy.exhausted_flatten_max_attempts                 # owner 3 Dec (item 3): the breaker flatten's retry limit
        return (
            max(policy.max_unwind_attempts, self.FLATTEN_MAX_ATTEMPTS) if plan.inherited_base
            else policy.max_unwind_attempts
        )

    def mark_exhausted_flatten_owner(self, by: str, ts_ns: int) -> None:
        """Owner 3 Dec (item 3): `by` (the session's breaker trip) has flattened the net, every exhausted residual included: the kill path must not send a second flatten for them."""
        for pid in self.unwind_exhausted_alarms:
            if pid not in self.exhausted_flatten_owner and pid in self.plans:
                self.exhausted_flatten_owner[pid] = {"by": by, "ts_ns": ts_ns}

    def _flatten_exhausted_at_kill(self, ts_ns: int) -> None:
        """Owner 3 Dec (item 3): at the kill switch, every exhausted residual that no one owns yet goes to ONE flatten plan on its first unwind venue (risk-reducing, allowed under the kill;
        the normal unwind band; at most exhausted_flatten_max_attempts sends). The alarm stays."""
        for pid in list(self.unwind_exhausted_alarms):
            plan = self.plans.get(pid)
            if plan is None or pid in self.exhausted_flatten_owner or plan.residual_base == 0 or plan.state == PlanState.CLOSED:
                continue
            venues = self._unwind_venues(plan)
            if not venues:
                continue
            flat = self.open_flatten_plan(venues[0], plan.opportunity.instrument_id, plan.residual_base, ts_ns, reason="unwind exhausted: flatten at the kill switch (owner 3 Dec)")
            self._exhausted_flatten_plans.add(flat.parent_id)
            self.exhausted_flatten_owner[pid] = {"by": "kill", "flatten_plan": flat.parent_id, "venue": venues[0], "ts_ns": ts_ns}
            self.ledger.record("EXHAUSTED_RESIDUAL_FLATTEN", ts_ns, parent_id=pid, flatten_parent_id=flat.parent_id, venue=venues[0], exposure=str(plan.residual_base))

    def _raise_unwind_exhausted_alarm(self, plan: ParentPlan, ts_ns: int) -> None:
        """Every unwind attempt is spent and the residual is still out of bound: a persistent alarm, never a success.

        Raised once per plan, only when no unwind order is still working (a live or pending one may yet reduce the residual).
        New risk is refused while any alarm is active; only reset_unwind_exhausted_alarm() clears it."""
        if plan.parent_id in self.unwind_exhausted_alarms:
            return
        allowed = self._unwind_attempts_allowed(plan)
        if plan.unwind_attempts < allowed or self._open_unwind_orders(plan) or self.router.has_pending_parent(plan.parent_id):
            return
        payload: dict[str, object] = {
            "residual_base": str(plan.residual_base), "unwind_attempts": plan.unwind_attempts,
            "attempts_allowed": allowed, "max_residual_base": str(self._residual_cap(plan)),
            **{**self.alert_context(ts_ns), "execution_blocked_reason": self.alert_context(ts_ns)["execution_blocked_reason"] or "unwind_exhausted_alarm"},      # this alarm is itself what blocks new risk from here on
        }
        self.unwind_exhausted_alarms[plan.parent_id] = dict(payload, ts_ns=ts_ns)
        self.realism_counters["unwind_exhausted_alarms"] = self.realism_counters.get("unwind_exhausted_alarms", 0) + 1
        self.ledger.record("UNWIND_EXHAUSTED_ALARM", ts_ns, parent_id=plan.parent_id, **payload)
        self._persist(plan, ts_ns, "UNWIND_EXHAUSTED_ALARM", **payload)

    def _unwind_venues_down(self, plan: ParentPlan, books) -> dict[str, str] | None:
        """H04 R1: {venue: reason} when EVERY unwind venue of the plan is untradable now (no book, or a book that is not tradable), else None."""
        down: dict[str, str] = {}
        for venue in self._unwind_venues(plan):
            book = books.get((venue, plan.opportunity.instrument_id))
            if book is not None and book.is_tradable:
                return None
            down[venue] = "book_unavailable" if book is None else "book_not_tradable"
        return down or None

    def _exposure_figures(self, plan: ParentPlan, ts_ns: int) -> dict[str, object]:
        """H04 R1/R2: the confirmed exposure (the plan's open residual, base; USDT at the last mid of a book of the instrument that still shows both sides, None when there is none), the possible
        exposure (quantity still working in the plan's live orders) and the time since the exposure formed: the maker fill (the plan's hedge chain opened), else the residual's start."""
        confirmed = plan.residual_base
        mark = next((m for (v, i), m in sorted(self._exposure_mark_prices().items()) if i == plan.opportunity.instrument_id), None)
        possible = sum((o.quantity - o.filled_quantity for o in plan.children if o.state in LIVE_ORDER_STATES), Decimal("0"))
        opened = [c.opened_ts for c in self.hedge_chains.get(plan.parent_id, {}).values()]
        return {"confirmed_exposure_base": str(confirmed), "confirmed_exposure_usdt": None if mark is None else str(abs(confirmed) * mark),
                "mark_note": "the last mid of a book that shows both sides (it may not be tradable)" if mark is not None else "no book of the instrument shows both sides: no USDT figure",
                "possible_exposure_base": str(possible),
                "seconds_since_exposure": (ts_ns / 1e9 - min(opened)) if opened else (None if plan.residual_since_ts_ns is None else (ts_ns - plan.residual_since_ts_ns) / 1e9),
                "exposure_since": "the maker fill (hedge chain opened)" if opened else "the residual formed"}

    def _raise_no_unwind_venue_alarm(self, plan: ParentPlan, ts_ns: int, down: dict[str, str], raised_by: str) -> None:
        """H04 R1: the persistent UNWIND_NO_VENUE_ALARM, once per episode (an episode ends when an unwind venue is tradable again). Held in unwind_exhausted_alarms, so it blocks new risk and only
        reset_unwind_exhausted_alarm() clears it; the session feeds it to the breaker's failed-unwind rule. No order is sent."""
        if plan.parent_id in self._no_venue_alarmed:
            return
        self._no_venue_alarmed.add(plan.parent_id)
        since = self._no_venue_since.get(plan.parent_id, ts_ns)
        payload: dict[str, object] = {"alarm": "UNWIND_NO_VENUE_ALARM", "raised_by": raised_by, "venues": dict(down), "seconds_without_unwind_venue": (ts_ns - since) / 1e9,
                                      **self._exposure_figures(plan, ts_ns), "max_residual_age_s": self.residual_policy.max_residual_age_ns / 1e9}
        if plan.parent_id not in self.unwind_exhausted_alarms:
            self.unwind_exhausted_alarms[plan.parent_id] = dict(payload, ts_ns=ts_ns, execution_blocked_reason="unwind_no_venue_alarm")
        self.realism_counters["unwind_no_venue_alarms"] = self.realism_counters.get("unwind_no_venue_alarms", 0) + 1
        self.ledger.record("UNWIND_NO_VENUE_ALARM", ts_ns, parent_id=plan.parent_id, **payload)
        self._persist(plan, ts_ns, "UNWIND_NO_VENUE_ALARM", **payload)

    def _raise_flat_venue_alarm(self, plan: ParentPlan, venue: str, maker_venue: str, why: str, ts_ns: int) -> None:
        """Part 1.1 (residual_policy.unwind_maker_venue_first): an unwind is about to go to a venue other than the maker venue, because the maker venue could not unwind (`why`). A record, once
        per plan, counted and persisted; it does not hold new risk (ASSUMED: the order does not ask for a hold)."""
        if plan.parent_id in self._flat_venue_alarmed:
            return
        self._flat_venue_alarmed.add(plan.parent_id)
        payload: dict[str, object] = {"alarm": "UNWIND_ON_FLAT_VENUE_ALARM", "venue": venue, "maker_venue": maker_venue, "why": why, "residual_base": str(plan.residual_base)}
        self.realism_counters["unwind_on_flat_venue_alarms"] = self.realism_counters.get("unwind_on_flat_venue_alarms", 0) + 1
        self.ledger.record("UNWIND_ON_FLAT_VENUE_ALARM", ts_ns, parent_id=plan.parent_id, **payload)
        self._persist(plan, ts_ns, "UNWIND_ON_FLAT_VENUE_ALARM", **payload)

    def _check_no_unwind_venue(self, plan: ParentPlan, ts_ns: int, books) -> None:
        """H04 R1 (residual_policy.unwind_no_venue_alarm): every unwind venue untradable for longer than max_residual_age raises the alarm; a tradable venue ends the episode."""
        down = self._unwind_venues_down(plan, books)
        if down is None:
            self._no_venue_since.pop(plan.parent_id, None)
            self._no_venue_alarmed.discard(plan.parent_id)
            return
        since = self._no_venue_since.setdefault(plan.parent_id, ts_ns)
        if ts_ns - since >= self.residual_policy.max_residual_age_ns:
            self._raise_no_unwind_venue_alarm(plan, ts_ns, down, raised_by="max_residual_age")

    def alert_context(self, now_ns: int, plan_ids: set | None = None) -> dict[str, object]:
        """What every alert carries (owner 12 Nov): the confirmed residual, the hedge quantity still pending, the age of the oldest exposure, and why execution is blocked. Read-only.
        confirmed_residual_base  the net unhedged base the OMS holds (open plans plus carried residual of closed ones)
        pending_hedge_qty        hedge quantity of the open chains not yet hedged or unwound
        oldest_exposure_age_s    seconds since the oldest still-open hedge chain opened or the oldest open residual formed (None when nothing is open)
        execution_blocked_reason why new risk is refused now: kill switch (with its reason), an unwind-exhausted alarm, the one-lot residual alarm, or '' when nothing blocks
        `plan_ids` (owner 5 Dec E2): only those plans' chains and residuals count for the pending quantity and the oldest age (one parent order's alert); None = every plan, as before."""
        snap = self.residual_risk_snapshot()
        pending, starts = Decimal("0"), []
        for pid in self._live_chain_plans():
            if plan_ids is not None and pid not in plan_ids:
                continue
            for c in self.hedge_chains[pid].values():
                if c.state in self._CHAIN_OPEN and c.exposure_closed_ts is None:
                    pending += Decimal(str(max(0.0, c.exposure_qty - c.hedged_qty - c.unwound_qty)))
                    starts.append(c.opened_ts)
        starts += [plan.residual_since_ts_ns / 1e9 for plan in self.live_plans() if plan.residual_since_ts_ns is not None and plan.state != PlanState.CLOSED
                   and (plan_ids is None or plan.parent_id in plan_ids)]
        if self.risk.kill_switch:
            blocked = f"kill_switch:{self.risk.kill_switch_reason}"
        elif self.unwind_exhausted_alarms:
            blocked = "unwind_exhausted_alarm"
        elif self.lot_residual_alarm is not None:
            blocked = "lot_residual_alarm"
        else:
            blocked = ""
        return {"confirmed_residual_base": snap["total_residual_base"], "pending_hedge_qty": str(pending),
                "oldest_exposure_age_s": (now_ns / 1e9 - min(starts)) if starts else None, "execution_blocked_reason": blocked}

    def _restore_kill_switch(self) -> None:
        """P10 fix 3 (persist_stops): the plan store's last kill-switch state; ACTIVE comes back ACTIVE (source RESTART_RESTORE), so only a reconciled operator reset resumes."""
        row = self.plan_store.load_stops().get("kill_switch")
        if not row or not row["active"]:
            return
        ts = int(row["ts_ns"])
        self.risk.activate_kill_switch(now_ns=ts, reason=f"restored after restart: {row['payload'].get('reason', '')}", source="RESTART_RESTORE", ledger=self.ledger)
        self.ledger.record("STOP_RESTORED_AFTER_RESTART", ts, stop="kill_switch", reason=row["payload"].get("reason", ""), source=row["payload"].get("source", ""))

    def _save_kill_switch_state(self, row: dict[str, object]) -> None:
        if row.get("event_type") == "KILL_SWITCH_STATE_TRANSITION" and self.plan_store is not None:
            self.save_stop("kill_switch", row.get("state") == "ACTIVE", int(row["ts_ns"]),
                           {k: row.get(k, "") for k in ("reason", "source", "operator_id", "action")})

    def reset_unwind_exhausted_alarm(self, ts_ns: int, operator: str, parent_id: str | None = None) -> list[str]:
        """Operator action: clear the unwind-exhausted alarm of one plan (or all). The residual itself is not touched."""
        if not operator:
            raise ValueError("an operator must be named to reset an unwind-exhausted alarm")
        cleared = [parent_id] if parent_id is not None else sorted(self.unwind_exhausted_alarms)
        for pid in cleared:
            if self.unwind_exhausted_alarms.pop(pid, None) is None:
                raise KeyError(pid)
            self.ledger.record("UNWIND_EXHAUSTED_ALARM_RESET", ts_ns, parent_id=pid, operator=operator)
            if pid in self.plans:
                self._persist(self.plans[pid], ts_ns, "UNWIND_EXHAUSTED_ALARM_RESET", operator=operator)
        return cleared

    def _closable_elsewhere(self, plan: ParentPlan, venue: str, venues: tuple[str, ...], remainder: Decimal, books: dict[tuple[str, str], OrderBook], ts_ns: int) -> str | None:
        """Step 8b finding, option (a): the first unwind venue of the plan other than `venue` that could close `remainder` in one order (a tradable book, on its lot, at or above its
        minimum quantity and its minimum notional at its touch), else None. A pure check."""
        iid = plan.opportunity.instrument_id
        for other in venues:
            if other == venue:
                continue
            book = books.get((other, iid))
            if book is None or not book.is_tradable:
                continue
            spec = self.instruments.get(other, iid, ts_ns)
            price = book.best_ask if plan.residual_base < 0 else book.best_bid
            if (self.instruments.round_quantity(other, iid, remainder, ts_ns) == remainder and remainder >= spec.min_quantity
                    and price is not None and remainder * price >= spec.min_notional):
                return other
        return None

    def _unwind_leave_closable(self, plan: ParentPlan, venue: str, venues: tuple[str, ...], quantity: Decimal, spec: Any, price: Decimal,
                               books: dict[tuple[str, str], OrderBook], ts_ns: int) -> tuple[Decimal, str | None]:
        """Step 8b finding, owner 7 Dec option (a) (residual_policy.unwind_leave_closable): (quantity to send on `venue`, None) or (quantity, "remainder_not_closable") = send nothing here.
        The rounded quantity is kept when it closes the whole residual or leaves a remainder another venue can close. Otherwise it is lowered one lot at a time (staying at or above this
        venue's minimum) until the remainder is closable elsewhere (UNWIND_ROUNDED_TO_CLOSABLE, one row). If no such quantity exists but another venue can close the WHOLE residual, nothing is
        sent here and the next venue takes it. If neither, the quantity is returned unchanged (today's behaviour)."""
        total = abs(plan.residual_base)
        if quantity >= total or self._closable_elsewhere(plan, venue, venues, total - quantity, books, ts_ns) is not None:
            return quantity, None
        step = spec.quantity_step
        lower = quantity - step
        for _ in range(1000):                                               # bounded: the remainder reaches another venue's minimum within a few lots in practice
            if lower <= 0 or lower < spec.min_quantity or lower * price < spec.min_notional:
                break
            on = self._closable_elsewhere(plan, venue, venues, total - lower, books, ts_ns)
            if on is not None:
                self.realism_counters["unwind_rounded_to_closable"] = self.realism_counters.get("unwind_rounded_to_closable", 0) + 1
                self._residual_event(plan, "UNWIND_ROUNDED_TO_CLOSABLE", ts_ns, venue=venue, rounded_quantity=quantity, quantity=lower, remainder=total - lower, closable_on=on)
                return lower, None
            lower -= step
        if self._closable_elsewhere(plan, venue, venues, total, books, ts_ns) is not None:
            return quantity, "remainder_not_closable"
        return quantity, None

    def _execute_residual_unwind(
        self, plan: ParentPlan, ts_ns: int,
        books: dict[tuple[str, str], OrderBook],
    ) -> bool:
        """Dispatch reduce-only children until residual is bounded or work is pending."""
        policy = self.residual_policy
        if self._residual_within_bound(plan):
            return True
        if plan.parent_id in self._unwind_dust:
            return True                                                    # DUST (owner 13 Nov): recorded once, accepted as carried, never retried
        if self.risk.kill_switch and not policy.allow_risk_reducing_under_stop:
            self._residual_event(
                plan, "UNWIND_BLOCKED_BY_STRATEGY_STOP", ts_ns,
                max_residual_base=self._residual_cap(plan),
            )
            return False
        if self.risk.kill_switch:
            self._residual_event(
                plan, "RISK_REDUCING_STOP_OVERRIDE", ts_ns,
                policy_allows=True,
            )

        elapsed_ns = (
            max(0, ts_ns - plan.residual_since_ts_ns)
            if plan.residual_since_ts_ns is not None else 0
        )
        urgency = policy.unwind_urgency
        if elapsed_ns >= policy.max_residual_age_ns:
            urgency = UnwindUrgency.AGGRESSIVE
        venues = self._unwind_venues(plan)
        attempts_allowed = self._unwind_attempts_allowed(plan)
        dust_seen: list[tuple[str, Decimal]] = []
        maker_v = self._maker_venue(plan) if self._maker_first_applies(plan) else None      # Part 1.1 (OFF; entry plans only): None = the configured order, unchanged
        maker_v = maker_v if maker_v in venues else None
        maker_why = "not_tried"                                              # why the maker venue could not unwind on this pass (for the flat-venue alarm)
        for venue in venues:
            if plan.unwind_attempts >= attempts_allowed:
                break
            if not self.journal_ready(ts_ns):
                return False                                              # 18 Dec: no attempt is used up while nothing can be sent
            book = books.get((venue, plan.opportunity.instrument_id))
            skip_key = (plan.parent_id, venue)
            if book is None or not book.is_tradable:
                # owner 13 Nov: a venue that is unavailable is retried with a backoff (1 s, doubling to 30 s), not on every event, and logged once per STATE CHANGE (plus a counter), not once per event
                reason = "book_unavailable" if book is None else "book_not_tradable"
                state = self._unwind_skip.get(skip_key)
                if venue == maker_v:
                    maker_why = reason
                if state is not None and ts_ns < state["next_ns"]:
                    self.realism_counters["unwind_venue_skip_retries_suppressed"] = self.realism_counters.get("unwind_venue_skip_retries_suppressed", 0) + 1
                    continue
                delay = 1_000_000_000 if state is None else min(30_000_000_000, state["delay_ns"] * 2)
                if state is None or state["reason"] != reason:
                    self.realism_counters["unwind_venue_skips"] = self.realism_counters.get("unwind_venue_skips", 0) + 1
                    self._residual_event(plan, "UNWIND_VENUE_SKIPPED", ts_ns, venue=venue, reason=reason, retry_after_ns=delay)
                self._unwind_skip[skip_key] = {"reason": reason, "delay_ns": delay, "next_ns": ts_ns + delay}
                continue
            book = self._decision_book(book)                                 # OWN-1: the unwind prices from the touch net of our own withheld takes (switch on)
            if skip_key in self._unwind_skip:                                # the venue is back: one record of the state change
                del self._unwind_skip[skip_key]
                self._residual_event(plan, "UNWIND_VENUE_AVAILABLE", ts_ns, venue=venue)
            if plan.inherited_base:
                # Retrying a flatten against the same (already consumed) book
                # only burns attempts: wait for that venue's next update.
                marker = (book.sequence, book.snapshot_hash())
                if self._flatten_book_marker.get(plan.parent_id) == marker:
                    continue
                self._flatten_book_marker[plan.parent_id] = marker
            quantity = self.instruments.round_quantity(
                venue, plan.opportunity.instrument_id, abs(plan.residual_base), ts_ns
            )
            spec = self.instruments.get(venue, plan.opportunity.instrument_id, ts_ns)
            reference_price = book.best_ask if plan.residual_base < 0 else book.best_bid
            if policy.unwind_leave_closable and not plan.inherited_base:       # Step 8b finding, owner 7 Dec option (a) (OFF): never leave a remainder no other venue can close
                quantity, why = self._unwind_leave_closable(plan, venue, venues, quantity, spec, reference_price, books, ts_ns)
                if why is not None:
                    if venue == maker_v:
                        maker_why = why
                    state = self._unwind_skip.get(skip_key)
                    if state is None or state["reason"] != why:
                        self._unwind_skip[skip_key] = {"reason": why, "delay_ns": 0, "next_ns": 0}
                        self.realism_counters["unwind_venue_skips"] = self.realism_counters.get("unwind_venue_skips", 0) + 1
                        self._residual_event(plan, "UNWIND_VENUE_SKIPPED", ts_ns, venue=venue, reason=why, quantity=quantity)
                    continue
            if quantity < spec.min_quantity or quantity * reference_price < spec.min_notional:
                if venue == maker_v:
                    maker_why = "residual_below_venue_minimum"
                if plan.inherited_base:
                    dust_seen.append((venue, quantity))                      # a flatten (a breaker trip, a liquidation): below this venue's minimum; if no venue can take it, it is DUST (below)
                else:
                    state = self._unwind_skip.get(skip_key)                  # an arb residual above the bound but below the minimum: still an alarm case (the 5 s hold and the kill switch), but logged ONCE per state change, not on every retry
                    if state is None or state["reason"] != "residual_below_venue_minimum":
                        self._unwind_skip[skip_key] = {"reason": "residual_below_venue_minimum", "delay_ns": 0, "next_ns": 0}
                        self.realism_counters["unwind_venue_skips"] = self.realism_counters.get("unwind_venue_skips", 0) + 1
                        self._residual_event(plan, "UNWIND_VENUE_SKIPPED", ts_ns, venue=venue, reason="residual_below_venue_minimum", quantity=quantity)
                continue
            side = Side.SELL if plan.residual_base > 0 else Side.BUY
            price, order_type, tif, post_only = self._unwind_price(
                venue, plan.opportunity.instrument_id, side, book, urgency, ts_ns,
            )
            if maker_v is not None and venue != maker_v:
                self._raise_flat_venue_alarm(plan, venue, maker_v, maker_why, ts_ns)
            plan.unwind_attempts += 1
            order_id = stable_id(
                "unwind", plan.parent_id, plan.unwind_attempts, venue, side.value
            )
            order = ChildOrder(
                order_id=order_id,
                parent_id=plan.parent_id,
                opportunity_id=plan.opportunity.opportunity_id,
                venue=venue,
                instrument_id=plan.opportunity.instrument_id,
                side=side,
                quantity=quantity,
                limit_price=price or reference_price,
                order_role="UNWIND",
                reduce_only=True if not self.close_reservation else self._reduces_position(venue, plan.opportunity.instrument_id, side, quantity),   # F05 (b): an unwind that re-opens (the reversal of a closing fill) is not reduce-only
                unwind_attempt=plan.unwind_attempts,
                order_type=order_type.value,
                time_in_force=tif.value,
                post_only=post_only,
            )
            plan.children.append(order)
            self._pair_touch(plan.parent_id)
            if self.observer is not None:
                self.observer.unwind_child(plan, order, ts_ns / 1e9)
            attempt_ts = self._next_execution_ts(ts_ns)
            self._residual_event(
                plan, "UNWIND_INTENT", attempt_ts,
                order_id=order_id, venue=venue, side=side.value,
                quantity=quantity, order_type=order_type.value,
                time_in_force=tif.value, price=price,
                urgency=urgency.value, reduce_only=order.reduce_only,          # follow-up item 3 (owner 23 Nov): the child's own flag (F05 b), not a constant: True whenever close_reservation is off
                attempt=plan.unwind_attempts, elapsed_ns=elapsed_ns,
            )
            unwind_class = self._order_risk_class(plan.opportunity, True) if self.residual_policy.order_identity else ""
            if unwind_class and not post_only:
                self._self_cross_check(plan, order, venue, side, price, unwind_class, attempt_ts)        # plan gap row 3 (10 Dec): an unwind reduces risk, so it never refuses; it cancels our crossing resting order first
            try:
                routing = self.route_strategy_order(RoutingInstruction(
                    strategy_id=plan.opportunity.strategy_id,
                    eligible_venues=(venue,), route_priority=(venue,),
                    instrument_id=order.instrument_id, side=side,
                    order_type=order_type, price=price, quantity=quantity,
                    maker_taker_intent=(
                        MakerTakerIntent.MAKER if post_only else MakerTakerIntent.TAKER
                    ),
                    time_in_force=tif, post_only=post_only, reduce_only=order.reduce_only,   # item 3 (A3 T8, 23 Nov): until now always True, so an unwind on a venue with no position was refused (-2022) even with F05 b on
                    parent_opportunity_id=order.opportunity_id,
                    parent_order_id=plan.parent_id, order_id=order_id,
                    created_ts_ns=attempt_ts,
                    idempotency_key=stable_id("unwind-submit", order_id),
                    risk_reducing=True,
                    purpose=(self.purpose_of(plan, order) if self.purpose_of is not None else "")
                    or (("emergency" if plan.opportunity.strategy_id == self.FLATTEN_STRATEGY_ID else "residual") if self.residual_policy.order_purpose else ""),   # Step 1c: an unwind is always sent risk-reducing
                    risk_class=unwind_class,
                ), books)
            except ValueError as exc:
                # The unwind price/quantity failed the venue's order-API
                # contract (for example, an instrument rule changed between
                # when this residual formed and when the unwind was built).
                # Unlike the primary dispatch this order was already appended
                # to the plan; mark it terminal here rather than letting an
                # unhandled exception abort the whole plan/session.
                order.state = OrderState.REJECTED
                self._pair_touch(plan.parent_id)
                order.reject_reason = str(exc)
                self._classify_reject(plan, order, attempt_ts)
                self._residual_event(
                    plan, "UNWIND_ORDER_REJECTED_INVALID", attempt_ts,
                    order_id=order_id, venue=venue, reason=str(exc),
                )
                if venue == maker_v:
                    maker_why = f"rejected_invalid: {exc}"[:200]
                continue
            self._record_legging_control_override(
                plan, order, routing, attempt_ts,
                global_stop_override=self.risk.kill_switch,
            )
            if routing.request is not None:
                self._record_order_action(
                    plan, order, routing.request, "SUBMIT",
                    (
                        routing.throttle_action.value
                        if routing.throttle_action in {
                            ThrottleAction.QUEUE, ThrottleAction.DELAY
                        } else "DISPATCHED"
                    ),
                    attempt_ts,
                )
            if routing.throttle_action in DEFERRED_ACTIONS:
                self._residual_event(
                    plan,
                    (
                        "UNWIND_IN_FLIGHT"
                        if routing.throttle_action == ThrottleAction.IN_FLIGHT
                        else "UNWIND_THROTTLED"
                    ),
                    attempt_ts,
                    order_id=order_id, venue=venue,
                    action=routing.throttle_action.value,
                    release_ts_ns=routing.release_ts_ns,
                )
                return False
            callback_ts = attempt_ts
            for callback in routing.callbacks:
                callback_ts = self._next_execution_ts(ts_ns)
                self._residual_event(
                    plan, "UNWIND_CALLBACK_OBSERVED", callback_ts,
                    order_id=order_id, venue=venue,
                    callback_id=callback.callback_id,
                    callback_type=callback.event_type.value,
                )
                self.ingest_execution_callback(callback, callback_ts)
            if routing.selected_venue is not None and routing.selected_venue != venue:      # E0 step (d) condition 2 for an unwind: its venue is the one that holds the position
                self.ledger.record("ROUTE_VENUE_MISMATCH", attempt_ts, parent_id=plan.parent_id, order_id=order_id, decided_venue=venue, routed_venue=routing.selected_venue)
                raise RuntimeError(f"the router selected {routing.selected_venue} but the unwind was decided for {venue}")
            if routing.selected_venue is None:
                reason = ";".join(
                    reason for check in routing.checks for reason in check.reasons
                ) or "no eligible unwind route"
                self.ingest_order_update(CanonicalOrderUpdate(
                    update_id=stable_id("unwind-route-rejection", order_id),
                    source=OrderUpdateSource.INTERNAL,
                    parent_order_id=plan.parent_id, order_id=order_id,
                    venue=venue, instrument_id=order.instrument_id,
                    state=ExecutionEventType.REJECTED,
                    event_ts_ns=callback_ts, observed_ts_ns=callback_ts,
                    reason=reason,
                ))
            if order.filled_quantity:
                self._price_fills(order, callback_ts)
                self.ledger.apply_fill(order, callback_ts)
                self._update_exposure_control(callback_ts)
            self._recompute_plan_economics(plan, callback_ts)
            self._assess_legging_risk(plan, callback_ts, books)
            self._residual_event(
                plan, "UNWIND_ATTEMPT_COMPLETED", callback_ts,
                order_id=order_id, venue=venue, state=order.state.value,
                filled_quantity=order.filled_quantity,
                attempt=plan.unwind_attempts,
            )
            if self._residual_within_bound(plan):
                return True
            if order.state in LIVE_ORDER_STATES:
                return False
            if venue == maker_v:
                if order.state != OrderState.REJECTED:
                    return False                                             # Part 1.1: an unfilled or part-filled maker-venue unwind is retried there at the next evaluation, never sent to the flat venue
                maker_why = f"rejected: {order.reject_reason or ''}"[:200]
        if policy.unwind_no_venue_alarm:
            self._check_no_unwind_venue(plan, ts_ns, books)
        if plan.inherited_base and dust_seen and len(dust_seen) == len(venues):
            if plan.parent_id not in self._unwind_dust:                      # every venue refuses the quantity as below its minimum: DUST, recorded once and never retried
                self._unwind_dust[plan.parent_id] = {"residual_base": plan.residual_base, "venues": [v for v, _ in dust_seen], "ts_ns": ts_ns}
                self.realism_counters["unwind_dust_plans"] = self.realism_counters.get("unwind_dust_plans", 0) + 1
                self._residual_event(plan, "UNWIND_DUST", ts_ns, venues=[v for v, _ in dust_seen], tradeable_quantity=[str(q) for _, q in dust_seen],
                                     note="residual below the venue minimum quantity or notional: counted in the exposure, not retried")
            return True
        return self._residual_within_bound(plan)

    def _release_check(self, ts_ns: int) -> ReconciliationReport:
        """The ledger and the orders agree (no venue read). 14 Dec (oms.running_totals on): only the plans touched since the last check are looked at again."""
        touched = None
        if self.residual_policy.running_totals != "recompute":
            touched, self._audit_dirty = list(self.plans if self._audit_dirty is None else self._audit_dirty), {}
        return self.risk.reconcile(
            plans=self.plans, ledger=self.ledger, now_ns=ts_ns,
            require_venue_orders=False, **({} if touched is None else {"touched": touched}),
        )

    def _release_and_close(self, plan: ParentPlan, ts_ns: int) -> ParentPlan:
        internal_report = self._release_check(ts_ns)
        self.ledger.record(
            "RMS_INTERNAL_RECONCILIATION", ts_ns,
            parent_id=plan.parent_id,
            opportunity_id=plan.opportunity.opportunity_id,
            reconciliation_id=internal_report.reconciliation_id,
            decision=internal_report.decision.value,
            issues=list(internal_report.issues),
        )
        self._persist(
            plan, ts_ns, "RMS_INTERNAL_RECONCILIATION",
            reconciliation_id=internal_report.reconciliation_id,
            decision=internal_report.decision.value,
            issues=list(internal_report.issues),
        )
        if internal_report.issues:
            self._reconciliation_retry.add(plan.parent_id)
            return plan
        self._reconciliation_retry.discard(plan.parent_id)
        with self._one_save():                                            # 18 Dec: in one step, so a stop can't leave a finished plan at RECONCILED
            self._transition(plan, PlanState.RECONCILED, ts_ns)
            self._transition(plan, PlanState.CLOSED, ts_ns)
        if self.observer is not None:
            self.observer.plan_closed(plan, ts_ns / 1e9)
        self.risk.carried_residual_base = self.carried_residual_base()
        reservation = self.risk.reservations.get(plan.opportunity.opportunity_id)
        if reservation is not None and reservation.active:
            self.risk.release(reservation)
            self._persist(
                plan, ts_ns, "PACKAGE_RISK_RELEASED",
                reservation_id=reservation.reservation_id,
            )
            self.ledger.record(
                "PACKAGE_RISK_RELEASED", ts_ns, parent_id=plan.parent_id,
                reservation_id=reservation.reservation_id,
            )
        self.ledger.record_plan(plan, ts_ns)
        return plan

    def _finalize_plan(
        self, plan: ParentPlan, ts_ns: int,
        books: dict[tuple[str, str], OrderBook] | None = None,
    ) -> ParentPlan:
        if plan.parent_id not in self._hedge_specs:
            return self._finalize_plan_body(plan, ts_ns, books)
        # FILL_TRIGGERED: updates the unwind produces re-enter the hedge reaction; it must not finalize the plan from inside its own finalization
        self._hedge_finalizing += 1
        try:
            return self._finalize_plan_body(plan, ts_ns, books)
        finally:
            self._hedge_finalizing -= 1

    def _finalize_plan_body(
        self, plan: ParentPlan, ts_ns: int,
        books: dict[tuple[str, str], OrderBook] | None = None,
    ) -> ParentPlan:
        if plan.state == PlanState.CLOSED:
            return plan
        if plan.parent_id in self._hedge_specs and not self._fill_triggered_settled(plan, ts_ns):
            return plan                      # FILL_TRIGGERED: the maker still rests or a hedge chain is open; the plan closes when they settle
        if self.router.has_pending_parent(plan.parent_id):
            return plan
        unknown = self._unknown_state_children(plan, ts_ns)
        if unknown:
            # Never hedge or close on a leg whose venue state is unknown: the
            # venue is queried at the report deadline and the plan waits.
            self._defer_close(plan, ts_ns, "ORDER_STATE_UNKNOWN", unknown)
            return plan
        unconfirmed = tuple(
            order.order_id for order in plan.children
            if self._timed_out_unconfirmed(order)
        )
        if unconfirmed:
            self._defer_close(plan, ts_ns, "ORDER_TIMED_OUT_UNCONFIRMED", unconfirmed)
            return plan
        if plan.parent_id in self._quote_plans:
            return self._finalize_quote(plan, ts_ns)
        self._recompute_plan_economics(plan, ts_ns)
        self._assess_legging_risk(plan, ts_ns, books)
        primary = [order for order in plan.children if order.order_role == "PRIMARY" and not self._amend_bookkeeping_order(plan, order)] or [order for order in plan.children if order.order_role == "PRIMARY"]
        all_filled = all(
            order.state == OrderState.FILLED for order in primary
        )
        if plan.parent_id in self._hedge_specs and plan.residual_base != 0:
            all_filled = False               # FILL_TRIGGERED: a filled maker whose hedge did not cover it is a residual, not a filled plan
        if all_filled:
            if plan.state != PlanState.HEDGE_UNWIND:
                self._transition(plan, PlanState.FILLED, ts_ns)
        else:
            if plan.state not in {
                PlanState.PARTIAL, PlanState.REJECTED, PlanState.TIMED_OUT,
                PlanState.HEDGE_UNWIND,
            }:
                self._transition(
                    plan, PlanState.PARTIAL, ts_ns,
                    "one or more child orders incomplete",
                )
            if plan.state != PlanState.HEDGE_UNWIND:
                self._transition(
                    plan, PlanState.HEDGE_UNWIND, ts_ns,
                    "residual requires policy action",
                )
        plan.terminal_outcome = (
            PlanState.FILLED.value
            if all_filled
            else next(
                (state.value for state in (PlanState.REJECTED, PlanState.TIMED_OUT)
                 if any(order.state.value == state.value for order in primary)),
                PlanState.PARTIAL.value,
            )
        )
        if plan.residual_base != 0:
            self._residual_event(
                plan, "RESIDUAL_DETECTED", ts_ns,
                max_residual_base=self._residual_cap(plan),
                max_residual_age_ns=self.residual_policy.max_residual_age_ns,
            )
        if not self._residual_within_bound(plan):
            if plan.state != PlanState.HEDGE_UNWIND:
                self._transition(
                    plan, PlanState.HEDGE_UNWIND, ts_ns,
                    "residual exceeds approved bound",
                )
            if self.router.has_pending_parent(plan.parent_id):
                return plan
            elapsed_ns = (
                max(0, ts_ns - plan.residual_since_ts_ns)
                if plan.residual_since_ts_ns is not None else 0
            )
            open_unwinds = self._open_unwind_orders(plan)
            if open_unwinds and elapsed_ns < self.residual_policy.max_residual_age_ns:
                self._residual_event(
                    plan, "RESIDUAL_UNWIND_PENDING", ts_ns,
                    open_order_ids=[order.order_id for order in open_unwinds],
                    elapsed_ns=elapsed_ns,
                    max_residual_age_ns=self.residual_policy.max_residual_age_ns,
                )
                return plan
            if open_unwinds:
                self._cancel_expired_unwinds(plan, ts_ns)
                if self.router.has_pending_parent(plan.parent_id) or self._open_unwind_orders(plan):
                    return plan
            bounded = self._execute_residual_unwind(
                plan, ts_ns, books if books is not None else self._books
            )
            self._recompute_plan_economics(plan, ts_ns)
            self._assess_legging_risk(plan, ts_ns, books)
            if not bounded:
                elapsed_ns = (
                    max(0, ts_ns - plan.residual_since_ts_ns)
                    if plan.residual_since_ts_ns is not None else 0
                )
                if not self.dust_on or plan.parent_id not in self._dust_breach_recorded:      # dust carry (owner 16 Nov): once per breach episode, not on every tick (the older profiles keep the repeat)
                    self._dust_breach_recorded.add(plan.parent_id)
                    self._residual_event(
                        plan, "RESIDUAL_LIMIT_BREACH", ts_ns,
                        max_residual_base=self._residual_cap(plan),
                        elapsed_ns=elapsed_ns,
                        max_residual_age_ns=self.residual_policy.max_residual_age_ns,
                        unwind_attempts=plan.unwind_attempts,
                    )
                self._raise_unwind_exhausted_alarm(plan, ts_ns)
                self._escalate_residual_breach(plan, ts_ns)
                return plan
            if self.router.has_pending_parent(plan.parent_id):
                return plan
        self._residual_breach_since.pop(plan.parent_id, None)
        self._dust_breach_recorded.discard(plan.parent_id)
        working = [
            order for order in plan.children
            if order.state in LIVE_ORDER_STATES
        ]
        if working:
            self._cancel_working_orders(plan, working, ts_ns)
            still_working = tuple(
                order.order_id for order in plan.children
                if order.state in LIVE_ORDER_STATES
            )
            if still_working or self.router.has_pending_parent(plan.parent_id):
                self._defer_close(
                    plan, ts_ns, "WORKING_ORDERS_CANCEL_PENDING",
                    still_working or tuple(order.order_id for order in working),
                )
                return plan
            return self._finalize_plan(plan, ts_ns, books)
        if plan.residual_base != 0:
            self._residual_event(
                plan, "RESIDUAL_WITHIN_APPROVED_BOUND", ts_ns,
                max_residual_base=self._residual_cap(plan),
            )
        return self._release_and_close(plan, ts_ns)

    def _finalize_quote(self, plan: ParentPlan, ts_ns: int) -> ParentPlan:
        """A market-making quote closes when its order (the whole amend lineage) has no live member. There is no hedge to wait for, no residual to unwind and no legging risk: what the quote filled is
        inventory, bounded by the pair cap at the layer's gate, so none of the arb residual rules (bound, unwind, alarm, hold on breach) applies. A quote still working is left alone."""
        self._recompute_plan_economics(plan, ts_ns)
        if any(order.state in LIVE_ORDER_STATES for order in plan.children):
            return plan
        root = next((order for order in plan.children if not order.replaces_order_id), plan.children[0])
        lineage_filled = sum((order.filled_quantity for order in plan.children), Decimal("0"))
        filled = lineage_filled >= self._lineage_total(plan, root)   # the quote's own quantity (N1: or its confirmed quantity-amend target), over the whole amend lineage (an amended quote ends CANCELLED on its last order once the lineage is complete)
        plan.terminal_outcome = "QUOTE_FILLED" if filled else ("QUOTE_PARTIAL_THEN_ENDED" if any(o.filled_quantity > 0 for o in plan.children) else "QUOTE_ENDED_UNFILLED")
        if filled:
            if plan.state != PlanState.FILLED:
                self._transition(plan, PlanState.FILLED, ts_ns)
        elif plan.state not in (PlanState.REJECTED, PlanState.TIMED_OUT):
            self._transition(plan, PlanState.REJECTED, ts_ns, "quote ended")
        self.ledger.record("QUOTE_PLAN_CLOSED", ts_ns, parent_id=plan.parent_id, outcome=plan.terminal_outcome, filled_base=str(sum((o.filled_quantity for o in plan.children), Decimal("0"))),
                           **({"one_leg": True} if plan.parent_id in self._one_leg_plans else {}))
        return self._release_and_close(plan, ts_ns)

    def enforce_residual_limits(
        self, now_ns: int,
        books: dict[tuple[str, str], OrderBook] | None = None,
        *, only_due: bool = False, interval_ns: int = 100_000_000,
    ) -> tuple[ParentPlan, ...]:
        """Retry open residual plans and enforce the configured size/time deadline."""
        if books is not None:
            self._books.update(books)
        affected = []
        for plan in list(self.live_plans()):
            if plan.state != PlanState.HEDGE_UNWIND:
                continue
            if only_due and self._residual_next_check.get(plan.parent_id, 0) > now_ns:
                continue
            self._residual_next_check[plan.parent_id] = now_ns + interval_ns
            affected.append(self._finalize_plan(plan, now_ns, self._books))
        if self.parent_of_plan and (self.residual_policy.parent_max_residual_base is not None or self.residual_policy.parent_hedge_deadline_ns is not None):
            self._check_parent_residuals(now_ns)
        for parent_id in list(self._reconciliation_retry):
            plan = self.plans.get(parent_id)
            if plan is None or plan.state == PlanState.CLOSED:
                self._reconciliation_retry.discard(parent_id)
                continue
            if self.router.has_pending_parent(parent_id):
                continue
            affected.append(self._finalize_plan(plan, now_ns, self._books))
        return tuple(affected)

    def _check_parent_residuals(self, now_ns: int) -> None:
        """SOR AND DESK ORDER (owner 5 Dec) part 2: ONE residual ledger per parent order: the sum of its plans' open residuals against parent_max_residual_base, and the oldest of them against
        parent_hedge_deadline_ns. A breach holds new risk until it clears (NEW_RISK_HELD_RESIDUAL_BREACH, as a plan's breach); each plan's own unwind keeps running."""
        pol, open_res, oldest = self.residual_policy, {}, {}
        for pid, porder in self.parent_of_plan.items():
            plan = self.plans.get(pid)
            if plan is None or plan.state != PlanState.HEDGE_UNWIND or plan.residual_base == 0:
                continue
            open_res[porder] = open_res.get(porder, Decimal("0")) + abs(plan.residual_base)
            t0 = plan.residual_since_ts_ns if plan.residual_since_ts_ns is not None else now_ns
            oldest[porder] = min(oldest.get(porder, t0), t0)
        for porder in set(self.parent_of_plan.values()):
            kind = ""
            if pol.parent_max_residual_base is not None and open_res.get(porder, Decimal("0")) > pol.parent_max_residual_base:
                kind = "PARENT_MAX_RESIDUAL"
            elif pol.parent_hedge_deadline_ns is not None and porder in oldest and now_ns - oldest[porder] > pol.parent_hedge_deadline_ns:
                kind = "PARENT_HEDGE_DEADLINE"
            was = self._parent_residual_breach.get(porder)
            if kind and was != kind:
                self._parent_residual_breach[porder] = kind
                ctx = self.alert_context(now_ns, plan_ids={pid for pid, po in self.parent_of_plan.items() if po == porder})      # owner 5 Dec E2: this parent's alert fields
                self.ledger.record("PARENT_RESIDUAL_BREACH", now_ns, parent_order=porder, kind=kind, residual_base=str(open_res.get(porder, Decimal("0"))),
                                   max_residual_base=str(pol.parent_max_residual_base), hedge_deadline_ns=pol.parent_hedge_deadline_ns,
                                   pending_hedge_base=ctx["pending_hedge_qty"], oldest_age_s=ctx["oldest_exposure_age_s"], execution_blocked_reason=ctx["execution_blocked_reason"])
            elif not kind and was:
                del self._parent_residual_breach[porder]
                self.ledger.record("PARENT_RESIDUAL_CLEARED", now_ns, parent_order=porder, kind=was)

    def _revalidate_queued(self, pending: PendingRoute, now_ns: int) -> str | None:
        """EMS01: a request queued for a rate limit is released against the market as it is NOW, not the book captured when it was queued. Returns why the request is no
        longer worth sending (it is then expired and rejected as `expired_at_release`, never sent), or None. Covers every queued route, not only hedges.
        A risk-reducing request is exempt (it closes exposure); its book is checked where it is built (hedge dispatch)."""
        if pending.risk_reducing:
            return None
        req = pending.request
        why: str | None = None
        if self.risk.kill_switch:
            why = "kill_switch_active"
        else:
            book = self._books.get((req.venue, req.instrument_id)) or pending.book
            limit = self.release_policy.max_queue_age_ns
            if book.state != BookState.VALID:
                why = f"book_{book.state.value.lower()}"
            elif limit is not None and now_ns - pending.enqueued_ts_ns > limit:
                why = "queue_age"
            elif (self.release_policy.check_price and req.time_in_force == TimeInForce.IOC and req.price is not None and book.bids and book.asks):
                touch = book.best_ask if req.side == Side.BUY else book.best_bid
                if (req.side == Side.BUY and touch > req.price) or (req.side == Side.SELL and touch < req.price):
                    why = "price_moved_past_limit"
            if why is None and req.post_only and self.quote_retest is not None and self.router.gateway is not None:
                why = self.quote_retest(req, now_ns)                        # 12 Dec C3: a quote that waited for its lane goes out only if the strategy would still rest it
            if why is None and self.file_holds and req.action == OrderAction.SUBMIT and req.post_only and not req.reduce_only:
                why = self.journal_hold(now_ns, closing=req.parent_order_id in self._close_pair_plans)      # 1 Jan (F17): a file failed while the quote waited
        if why is not None:
            self.realism_counters["expired_at_release"] = self.realism_counters.get("expired_at_release", 0) + 1
            self.expired_at_release.append({"order_id": req.order_id, "venue": req.venue, "reason": why, "queued_ns": now_ns - pending.enqueued_ts_ns, "ts_ns": now_ns})
        return why

    def process_throttled_routes(self, now_ns: int) -> tuple[RoutingResult, ...]:
        """Release due EMS work, converge delivered reports, close completed parents."""
        if self.order_owner_guard is not None:
            self.order_owner_guard()
        released = self.router.process_throttled(now_ns, **({} if self._save_held() else {"hold_unsent": True}))      # 23 Dec (F4a): with the journal behind no queued order leaves, and reports still arrive
        touched: set[str] = set()
        for routing in released:
            request = routing.request
            if request is None or request.parent_order_id not in self.plans:
                continue
            plan = self.plans[request.parent_order_id]
            order = next(
                (x for x in plan.children if x.order_id == request.order_id), None
            )
            if order is None:
                continue
            touched.add(plan.parent_id)
            if routing.throttle_action == ThrottleAction.DELIVERED:
                callback = routing.callbacks[0]
                if getattr(self.router.latency_model, "host", None) is not None:          # 12 Dec C5 (timing.host_queue): the report is a message of the host's queue
                    self.router.latency_model.host_message("report", routing.release_ts_ns or now_ns, f"report:{order.venue}")
                    if order.order_role == "PRIMARY" and callback.cumulative_filled_quantity > order.filled_quantity:
                        amended = bool(order.replaces_order_id or self._lineage_of.get(order.order_id))
                        self.router.latency_model.host_fill_report(order.venue, plan.parent_id, amended, hedge_first=amended and self.amended_fill_known(plan, order))
                    elif request.action == OrderAction.REPLACE and callback.event_type == ExecutionEventType.ACKNOWLEDGED and not self.amended_fill_known(plan, order):
                        self.router.latency_model.host_amend_confirmed(order.venue)          # 14 Dec: live, private_stream asks the venue once here
                observed_ts = self._next_execution_ts(routing.release_ts_ns or now_ns)
                payload = {
                    "parent_id": plan.parent_id, "order_id": order.order_id,
                    "venue": order.venue, "request_action": request.action.value,
                    "callback_id": callback.callback_id,
                    "callback_type": callback.event_type.value,
                    "venue_event_ts_ns": callback.event_ts_ns,
                    "observed_ts_ns": observed_ts,
                    "report_latency_ns": observed_ts - callback.event_ts_ns,
                }
                self.ledger.record("CHILD_REPORT_OBSERVED", observed_ts, **payload)
                self._persist(plan, observed_ts, "CHILD_REPORT_OBSERVED", **payload)
                if plan.state == PlanState.CLOSED:
                    # A late report can be a benign confirmation (a cancel
                    # rejected because the order was already terminal, or a
                    # duplicate of a fill already applied) or genuinely new
                    # exposure discovered after the plan was declared flat.
                    # Only the latter is a risk event, and even that is
                    # escalated once per plan, not once per duplicate report.
                    reveals_new_fill = (
                        callback.event_type in {ExecutionEventType.PARTIAL, ExecutionEventType.FILLED}
                        and callback.cumulative_filled_quantity > order.filled_quantity
                    )
                    payload["reveals_new_fill"] = reveals_new_fill
                    self.ledger.record("LATE_REPORT_FOR_CLOSED_PLAN", observed_ts, **payload)
                    if reveals_new_fill and plan.parent_id not in self._late_fill_alerted:
                        self._late_fill_alerted.add(plan.parent_id)
                        self.risk.activate_kill_switch(
                            now_ns=observed_ts,
                            reason="fill discovered after plan close",
                            source="OMS_LATE_REPORT", ledger=self.ledger,
                        )
                    continue
                if callback.native and "traded through" in callback.reason:
                    self.realism_counters["resting_fill_reports"] += 1
                self._ingest_request_callback(plan, order, request, callback, observed_ts)
                fill_ts = observed_ts
            else:
                self._record_order_action(
                    plan, order, request, "SUBMIT",
                    "EXPIRED" if routing.throttle_action == ThrottleAction.EXPIRED else "RELEASED", now_ns,
                )
                fill_ts = now_ns
                for callback_index, callback in enumerate(routing.callbacks):
                    callback_ts = self._next_execution_ts(now_ns)
                    fill_ts = callback_ts
                    payload = {
                        "parent_id": plan.parent_id, "order_id": order.order_id,
                        "venue": order.venue, "callback_index": callback_index,
                        "callback_id": callback.callback_id,
                        "callback_type": callback.event_type.value,
                        "adapter_event_ts_ns": callback.event_ts_ns,
                        "local_callback_ts_ns": callback_ts,
                        "route_id": routing.route_id,
                    }
                    self.ledger.record(
                        "THROTTLED_CHILD_CALLBACK_OBSERVED", callback_ts, **payload
                    )
                    self._persist(
                        plan, callback_ts, "THROTTLED_CHILD_CALLBACK_OBSERVED", **payload
                    )
                    if self.cancel_owed_resends and request.action == OrderAction.CANCEL:
                        self._ingest_request_callback(plan, order, request, callback, callback_ts)    # owner 23 Nov: a released cancel's REJECTED is a cancel reply, not the order's
                    else:
                        self.ingest_execution_callback(callback, callback_ts)
            if order.filled_quantity:
                self._price_fills(order, fill_ts)
                self.ledger.apply_fill(order, self._next_execution_ts(fill_ts))
                self._update_exposure_control(fill_ts)
            self._assess_legging_risk(plan, self._next_execution_ts(now_ns), self._books)
            if routing.throttle_action != ThrottleAction.DELIVERED:
                release_ts = self._next_execution_ts(now_ns)
                self.ledger.record(
                    "OMS_THROTTLED_ROUTE_RELEASED", release_ts,
                    parent_id=plan.parent_id, order_id=order.order_id,
                    route_id=routing.route_id,
                )
                self._persist(
                    plan, release_ts, "OMS_THROTTLED_ROUTE_RELEASED",
                    order_id=order.order_id, route_id=routing.route_id,
                )
        for parent_id in sorted(touched):
            if not self.router.has_pending_parent(parent_id):
                self._finalize_plan(
                    self.plans[parent_id], self._next_execution_ts(now_ns), self._books
                )
        return released

    # ---- time progression, venue queries and execution realism ------------

    def _assets(self, venue: str, instrument_id: str) -> tuple[str, str]:
        return instrument_assets(self.instruments, venue, instrument_id)

    def _price_fills(self, order: ChildOrder, ts_ns: int) -> None:
        """Price only the newly filled delta, at that fill's liquidity (ECO01).

        A GTC order can fill partly as taker on arrival and later as maker from
        its resting remainder; each delta is charged at its own rate. Fees are
        booked in the rule's fee asset (QUOTE, BASE or a token); ``order.fee``
        stays the reporting-currency value (cost positive, rebate negative).
        """
        priced_qty, priced_notional = self._fee_priced.get(order.order_id, (Decimal("0"), Decimal("0")))
        notional = order.filled_quantity * order.average_price
        delta_qty = order.filled_quantity - priced_qty
        delta_notional = notional - priced_notional
        if delta_qty <= 0 and delta_notional == 0:
            return
        reported = self._order_liquidity.get(order.order_id)
        liquidity = reported or (
            Liquidity.MAKER.value if order.post_only else Liquidity.TAKER.value
        )
        rule = self.instruments.fee_rule(order.venue, order.instrument_id, ts_ns)
        bps, source = rule.effective_bps(Liquidity(liquidity))
        # Never substitute silently (audit P1): say when the rate came from the
        # instrument default rather than a dated schedule rule, or when the
        # venue did not report whether the fill was maker or taker.
        if self.instruments.fee_schedule.rule(order.venue, order.instrument_id, ts_ns) is None:
            source = f"{source}|NO_SCHEDULE_RULE"
        if not reported:
            # 8 Dec (audit finding 1): an IOC order cannot rest, so every fill of it is a taker fill: the liquidity follows from the order itself and is marked so (LIQUIDITY_FROM_IOC).
            # Anything else the venue did not flag stays LIQUIDITY_INFERRED, which the economics gate counts as a fee fallback.
            source = f"{source}|LIQUIDITY_FROM_IOC" if order.time_in_force == TimeInForce.IOC.value else f"{source}|LIQUIDITY_INFERRED"
        base, quote = self._assets(order.venue, order.instrument_id)
        value = delta_notional * bps / Decimal("10000")
        quantity: Decimal | None
        if rule.fee_asset == "QUOTE":
            asset, quantity = quote, value
        elif rule.fee_asset == "BASE":
            asset, quantity = base, max(delta_qty, Decimal("0")) * bps / Decimal("10000")
            if delta_qty > 0:
                value = quantity * (delta_notional / delta_qty)
        else:
            asset = rule.fee_asset
            price = self.asset_prices.get((order.venue, asset)) or self.asset_prices.get(("*", asset))
            quantity = value / price if price else None
            if quantity is None:
                source = f"{source}|FEE_ASSET_UNPRICED"
        order.fee += value
        if quantity is not None:
            order.fee_quantity += quantity
        order.fee_asset = asset
        order.fee_rate_bps = bps
        order.fee_source = source
        order.liquidity = (
            liquidity if order.liquidity in ("", liquidity) else "MIXED"
        )
        self._fee_priced[order.order_id] = (order.filled_quantity, notional)

    def _venue_health_observe(self, order: Any, ts_ns: int) -> None:
        """Batch 6 (EMS #1): the venue's FIRST answer to each order (any state past SENT), with its delay from the order's SENT row and whether it was REJECTED. Record only."""
        if order.order_id in self._health_seen or order.state in (OrderState.CREATED, OrderState.SENT):
            return
        self._health_seen.add(order.order_id)
        sent = min((int(u["event_ts_ns"]) for u in order.state_updates if str(u.get("state")) == "SENT" and u.get("event_ts_ns") is not None), default=None)
        self.venue_health.setdefault(order.venue, deque(maxlen=self._venue_health_window)).append((ts_ns, None if sent is None else max(0, ts_ns - sent), order.state == OrderState.REJECTED))

    def venue_health_stats(self, venue: str) -> dict:
        """Batch 6: the last answers of a venue (sor.route_health window): count, the median send-to-answer delay in ms over those with a SENT time, the share rejected."""
        rows = list((self.venue_health or {}).get(venue, ()))
        delays = sorted(d for _, d, _ in rows if d is not None)
        return {"answers": len(rows), "ack_p50_ms": (delays[(len(delays) - 1) // 2] / 1e6) if delays else None,
                "reject_rate": (sum(1 for *_, r in rows if r) / len(rows)) if rows else None}

    def _ingest_request_callback(
        self, plan: ParentPlan, order: ChildOrder, request: CanonicalOrderRequest,
        callback: ExecutionCallback, observed_ts_ns: int,
    ) -> None:
        if (
            request.action == OrderAction.CANCEL
            and callback.event_type == ExecutionEventType.REJECTED
        ):
            # A rejected cancel says nothing reliable about the order itself
            # (it may have filled with the report still travelling): query.
            self.realism_counters["rejected_cancels_requeried"] += 1
            self.ledger.record(
                "CANCEL_REJECTED_ORDER_REQUERIED", observed_ts_ns,
                parent_id=plan.parent_id, order_id=order.order_id,
                venue=order.venue, reason=callback.reason,
            )
            if self.cancel_owed_resends and order.state not in TERMINAL_ORDER_STATES and order.order_id not in self._cancel_owed:
                # owner 23 Nov: the cancel is OWED until the venue shows the order terminal; the re-query below decides (check_order_deadlines -> _settle_owed_cancel)
                self._cancel_owed[order.order_id] = {"resends": 0, "first_ts_ns": observed_ts_ns, "reason": callback.reason}
                self.realism_counters["cancel_owed_recorded"] = self.realism_counters.get("cancel_owed_recorded", 0) + 1
                self.ledger.record("CANCEL_OWED", observed_ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, reason=callback.reason)
            if order.state not in TERMINAL_ORDER_STATES:
                self._watch_order(order, observed_ts_ns, immediate=True)
            return
        self.ingest_execution_callback(callback, observed_ts_ns)

    def _watch_order(
        self, order: ChildOrder, ts_ns: int, *, immediate: bool = False, count_unknown: bool = True,
    ) -> None:
        if immediate:
            self._requery_orders.add(order.order_id)
        if order.order_id in self._report_deadlines:
            if immediate:
                self._report_deadlines[order.order_id][0] = ts_ns
            return
        deadline = ts_ns if immediate else ts_ns + self.order_timeout_policy.report_timeout_ns
        self._report_deadlines[order.order_id] = [deadline, 0, order.parent_id]
        if count_unknown:
            self.realism_counters["unknown_state_orders"] += 1
        self.ledger.record(
            "ORDER_REPORT_DEADLINE_SET", ts_ns,
            parent_id=order.parent_id, order_id=order.order_id,
            venue=order.venue, state=order.state.value, deadline_ts_ns=deadline,
        )

    def _unknown_state_children(self, plan: ParentPlan, ts_ns: int) -> tuple[str, ...]:
        unknown = []
        for order in plan.children:
            if order.state in TERMINAL_ORDER_STATES:
                continue
            if order.time_in_force == TimeInForce.GTC.value and order.state in RESTING_ORDER_STATES:
                continue
            unknown.append(order.order_id)
            self._watch_order(order, ts_ns)
        return tuple(unknown)

    @staticmethod
    def _timed_out_unconfirmed(order: ChildOrder) -> bool:
        return order.state == OrderState.TIMED_OUT and not any(
            str(update["source"]) in {
                OrderUpdateSource.REST_QUERY.value,
                OrderUpdateSource.PRIVATE_STREAM.value,
            }
            for update in order.state_updates
        )

    def _defer_close(
        self, plan: ParentPlan, ts_ns: int, code: str, order_ids: tuple[str, ...]
    ) -> None:
        marker = (code, tuple(order_ids))
        if self._deferred_close.get(plan.parent_id) == marker:
            return
        self._deferred_close[plan.parent_id] = marker
        self.realism_counters["close_deferrals"] += 1
        self.ledger.record(
            "PLAN_CLOSE_DEFERRED", ts_ns, parent_id=plan.parent_id,
            opportunity_id=plan.opportunity.opportunity_id,
            code=code, order_ids=list(order_ids), residual_base=plan.residual_base,
        )
        self._persist(plan, ts_ns, "PLAN_CLOSE_DEFERRED", code=code, order_ids=list(order_ids))

    def _cancel_working_orders(
        self, plan: ParentPlan, orders: list[ChildOrder], ts_ns: int
    ) -> None:
        for order in orders:
            if self.router.has_pending_order(order.order_id):
                continue
            if order.state == OrderState.CREATED:
                continue
            request = CanonicalOrderRequest.create(
                action=OrderAction.CANCEL, order_id=order.order_id,
                target_order_id=order.order_id,
                parent_opportunity_id=order.opportunity_id,
                parent_order_id=order.parent_id,
                instrument_id=order.instrument_id, venue=order.venue,
                side=order.side, price=order.limit_price, quantity=order.quantity,
                order_type=OrderType.LIMIT, time_in_force=TimeInForce.GTC,
                reduce_only=order.reduce_only, created_ts_ns=ts_ns,
                idempotency_key=self._working_cancel_key(order.order_id),
            )
            callbacks = self.route_order(request)
            self._record_order_action(
                plan, order, request, "CANCEL", "DISPATCHED", ts_ns,
                target_order_id=order.order_id,
            )
            self.ledger.record(
                "WORKING_ORDER_CANCEL_BEFORE_CLOSE", ts_ns,
                parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue,
            )
            for callback in callbacks:
                self._ingest_request_callback(
                    plan, order, request, callback, self._next_execution_ts(ts_ns)
                )

    def _working_cancel_key(self, order_id: str) -> str:
        """The idempotency key of a cancel from _cancel_working_orders. The first cancel of an order keeps the old key. With cancel_owed_resends on, each later attempt gets its own key: with one key per
        order the router replays the FIRST cancel's cached reply (DUPLICATE_SUPPRESSED) and a second cancel never reaches the venue (owner 23 Nov, the cancel race)."""
        if not self.cancel_owed_resends:
            return stable_id("close-working-cancel", order_id)
        n = self._cancel_attempts.get(order_id, 0)
        self._cancel_attempts[order_id] = n + 1
        return stable_id("close-working-cancel", order_id) if n == 0 else stable_id("close-working-cancel", order_id, n)

    def _settle_owed_cancel(self, plan: ParentPlan, order: ChildOrder, ts_ns: int) -> None:
        """Owner 23 Nov (cancel race): after a re-query, an owed cancel is cleared (the order is terminal), re-sent (the order is still resting, fewer than cancel_owed_resends resends so far) or given up
        with one CANCEL_OWED_UNRESOLVED alarm (the resends are used up and the venue still shows the order). A resend is marked only when it is really dispatched (nothing in the router for the order)."""
        owed = self._cancel_owed.get(order.order_id)
        if owed is None:
            return
        if order.state in TERMINAL_ORDER_STATES:
            self._cancel_owed.pop(order.order_id, None)
            self.realism_counters["cancel_owed_resolved"] = self.realism_counters.get("cancel_owed_resolved", 0) + 1
            self.ledger.record("CANCEL_OWED_RESOLVED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, resends=owed["resends"], state=order.state.value)
            return
        if order.state not in RESTING_ORDER_STATES or self.router.has_pending_order(order.order_id):
            return                                                    # a cancel or a report for it is still on its way: the next answer decides
        if owed["resends"] >= self.cancel_owed_resends:
            self._cancel_owed.pop(order.order_id, None)
            self.realism_counters["cancel_owed_unresolved"] = self.realism_counters.get("cancel_owed_unresolved", 0) + 1
            self.ledger.record("CANCEL_OWED_UNRESOLVED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, resends=owed["resends"], first_ts_ns=owed["first_ts_ns"],
                               reason=owed["reason"], state=order.state.value, alarm=True)
            return
        owed["resends"] += 1
        self.realism_counters["cancel_owed_resent"] = self.realism_counters.get("cancel_owed_resent", 0) + 1
        self.ledger.record("CANCEL_OWED_RESENT", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, attempt=owed["resends"], reason=owed["reason"])
        self.note_cancel_requested(order.order_id, ts_ns)
        self._cancel_working_orders(plan, [order], ts_ns)
        if order.state in TERMINAL_ORDER_STATES:                      # the re-sent cancel was honoured at once: settled now, no later query is owed
            self._settle_owed_cancel(plan, order, ts_ns)

    def _purge_settled_owed_cancels(self, ts_ns: int) -> None:
        """An owed cancel whose order became terminal by any other route (a fill, a cancel report on the stream) is cleared here, with its CANCEL_OWED_RESOLVED record."""
        for order_id in list(self._cancel_owed):
            found = next(((plan, x) for plan in self._plans_with(order_id) for x in plan.children if x.order_id == order_id), None)
            if found is None:
                self._cancel_owed.pop(order_id, None)
            elif found[1].state in TERMINAL_ORDER_STATES:
                self._settle_owed_cancel(found[0], found[1], ts_ns)

    def _escalate_residual_breach(self, plan: ParentPlan, ts_ns: int) -> None:
        since = self._residual_breach_since.setdefault(plan.parent_id, ts_ns)
        kill_after = self.residual_policy.kill_after_ns
        if kill_after is None or self.risk.kill_switch or ts_ns - since < kill_after:
            return
        self.realism_counters["residual_breach_kill_escalations"] += 1
        self.risk.activate_kill_switch(
            now_ns=ts_ns, reason="residual breach unresolved",
            source="OMS_RESIDUAL_BREACH", ledger=self.ledger,
        )
        cancelled = self._cancel_orders(
            "residual breach unresolved", ts_ns, venue=None,
            preserve_risk_reducing=True, ledger_event="KILL_SWITCH_CANCEL_ALL_COMPLETE",
        )
        self.ledger.record(
            "RESIDUAL_BREACH_KILL_ESCALATION", ts_ns, parent_id=plan.parent_id,
            breach_since_ts_ns=since, cancelled_orders=cancelled,
        )
        if self.residual_policy.exhausted_flatten:
            self._flatten_exhausted_at_kill(ts_ns)
        if self.residual_policy.unwind_no_venue_alarm:                     # H04 R2 (owner 30 Nov): the kill switch PLUS R1, and the statement with both figures; no order is sent (R3 not approved)
            down = self._unwind_venues_down(plan, self._books)
            if down is not None:
                self._no_venue_since.setdefault(plan.parent_id, ts_ns)
                self._raise_no_unwind_venue_alarm(plan, ts_ns, down, raised_by="kill_switch")
                if plan.parent_id not in self.exposure_open_not_flattened:
                    record = {"statement": "exposure open, not flattened", "venues": dict(down), **self._exposure_figures(plan, ts_ns)}
                    self.exposure_open_not_flattened[plan.parent_id] = dict(record, ts_ns=ts_ns)
                    self.ledger.record("EXPOSURE_OPEN_NOT_FLATTENED", ts_ns, parent_id=plan.parent_id, **record)

    def _apply_venue_status(
        self, plan: ParentPlan, order: ChildOrder, status: VenueOrderStatus, ts_ns: int
    ) -> None:
        state = status.state
        reason = status.reason
        cumulative, average = status.cumulative_filled_quantity, status.average_price
        if status.venue_cumulative is not None and order.venue in self.stream_amended_fills:                  # 13 Dec: measured against the whole quote, so a fill the stream already gave adds nothing
            cumulative, average = self.lineage_fill(plan, order, status.venue_cumulative, average)
        if state is None:
            if order.filled_quantity > 0:
                # Venue has no record of this order, but we already hold a confirmed
                # partial fill from the private stream.  Mapping to REJECTED would
                # overwrite PARTIAL in state arbitration (ORDER_STATE_RANK 4 > 2).
                # Defer: re-schedule an immediate re-query and preserve the known
                # fill rather than booking a contradictory rejection.
                self._watch_order(order, ts_ns, immediate=True)
                self.ledger.record(
                    "VENUE_QUERY_NOT_FOUND_DEFERRED", ts_ns,
                    parent_id=plan.parent_id, order_id=order.order_id,
                    venue=order.venue, known_fill=str(order.filled_quantity),
                )
                return
            state = ExecutionEventType.REJECTED
            reason = reason or "venue has no record of order"
            cumulative = Decimal("0")
        self.ingest_order_update(CanonicalOrderUpdate(
            update_id=stable_id(
                "venue-query", order.order_id, state.value, cumulative, ts_ns
            ),
            source=OrderUpdateSource.REST_QUERY,
            parent_order_id=plan.parent_id, order_id=order.order_id,
            venue=order.venue, instrument_id=order.instrument_id, state=state,
            event_ts_ns=status.venue_ts_ns or ts_ns, observed_ts_ns=ts_ns,
            cumulative_filled_quantity=cumulative,
            average_price=average, reason=reason,
            venue_order_id=status.venue_order_id, liquidity=getattr(status, "liquidity", ""),
        ))
        if order.filled_quantity:
            self._price_fills(order, ts_ns)
            self.ledger.apply_fill(order, ts_ns)
            self._update_exposure_control(ts_ns)

    def _note_ambiguous_dispatch(
        self, plan: ParentPlan, order: ChildOrder, idempotency_key: str, action: str, exc: BaseException, ts_ns: int,
    ) -> None:
        """A submit/cancel call raised: the venue may or may not have acted. Record it and make sure it is re-queried."""
        self.realism_counters["ambiguous_dispatch_errors"] += 1
        error = f"{type(exc).__name__}: {exc}"
        self.ledger.record(
            "DISPATCH_EXCEPTION_AMBIGUOUS", ts_ns, parent_id=plan.parent_id, order_id=order.order_id,
            venue=order.venue, action=action, idempotency_key=idempotency_key, error=error,
            local_state=order.state.value,
        )
        self._persist(
            plan, ts_ns, "DISPATCH_EXCEPTION_AMBIGUOUS", order_id=order.order_id, venue=order.venue,
            action=action, idempotency_key=idempotency_key, error=error,
        )
        self._watch_order(order, ts_ns, immediate=(action == "CANCEL"))

    def check_order_deadlines(self, now_ns: int) -> int:
        """Query venues for orders past their report deadline; an order is never resent. With cancel_owed_resends on (owner 23 Nov), an OWED cancel may be re-sent here (_settle_owed_cancel)."""
        if self._cancel_owed:
            self._purge_settled_owed_cancels(now_ns)                  # owner 23 Nov: empty with cancel_owed_resends 0, so nothing runs
        policy = self.order_timeout_policy
        handled = self._check_amend_queries(now_ns) if self._amend_query_owed else 0
        if self._fill_checks:
            handled += self._check_stream_fills(now_ns)
        for order_id, entry in sorted(
            self._report_deadlines.items(), key=lambda item: (item[1][0], item[0])
        ):
            if entry[0] > now_ns:
                continue
            plan = self.plans.get(entry[2])
            order = (
                next((x for x in plan.children if x.order_id == order_id), None)
                if plan is not None else None
            )
            if plan is None or order is None or plan.state == PlanState.CLOSED:
                self._report_deadlines.pop(order_id, None)
                continue
            if order.state in TERMINAL_ORDER_STATES or (
                order.time_in_force == TimeInForce.GTC.value
                and order.state in RESTING_ORDER_STATES
                and order_id not in self._requery_orders
            ):
                self._report_deadlines.pop(order_id, None)
                continue
            if self.router.gateway is not None and self.router.has_pending_order(order_id):
                if order_id in self._requery_orders:                              # 13 Dec: a stream message owes this order a question: asked when its own request answers (gateway_answered), not an interval later
                    self._gateway_owed.add(order_id)
                entry[0] = now_ns + policy.query_interval_ns                       # 12 Dec C3: the request itself is still queued or out: no verdict and no question before its own answer (the stream may speak first)
                continue
            if order.replaces_order_id and order.state in (OrderState.SENT, OrderState.CREATED):
                # An amend the venue has not confirmed in time: the replacement is UNKNOWN (TIMED_OUT, which later venue evidence clears: a late success is still honoured), the OLD order is queried,
                # and nothing is sent. The replacement itself is not queried: "not found" would only mean the venue has not processed the amend yet.
                self._report_deadlines.pop(order_id, None)
                handled += 1
                self.mark_order_timed_out(plan.parent_id, order_id, self._next_execution_ts(now_ns), reason="amend unconfirmed: the venue's answer did not arrive in time")
                continue
            if self.router.has_pending_order(order_id):
                entry[0] = now_ns + policy.query_interval_ns
                continue
            if self.router.query_deferred(order.venue, order_id, now_ns):        # 12 Dec C3 (gateway on): asked off the loop; gateway_answered makes this deadline due again when the answer is in
                entry[0] = now_ns + policy.query_interval_ns
                continue
            handled += 1
            entry[1] += 1
            self.realism_counters["venue_queries"] += 1
            query_ts = self._next_execution_ts(now_ns)
            status = self.router.query_order(order.venue, order_id, query_ts)
            self.ledger.record(
                "VENUE_ORDER_QUERY", query_ts, parent_id=plan.parent_id,
                order_id=order_id, venue=order.venue, attempt=entry[1],
                local_state=order.state.value, answered=status is not None,
                venue_state=(
                    (status.state.value if status.state else "UNKNOWN_TO_VENUE")
                    if status is not None else None
                ),
            )
            self._hedge_on_query(plan, order, status is not None, query_ts)
            if status is not None:
                self._apply_venue_status(plan, order, status, query_ts)
                if status.state is not None and order_id in self._restart_dispatched:          # restart fix 3: the venue knows it (empty when off)
                    self._restart_never_placed_settle(plan, order, status, query_ts, "venue_query")
                if self._cancel_owed:
                    self._settle_owed_cancel(plan, order, query_ts)       # owner 23 Nov: an owed cancel is re-sent, cleared or given up here
                if order.state in TERMINAL_ORDER_STATES or (
                    order.time_in_force == TimeInForce.GTC.value
                    and order.state in RESTING_ORDER_STATES
                ):
                    self.realism_counters["resolved_by_query"] += 1
                    self._report_deadlines.pop(order_id, None)
                    self._requery_orders.discard(order_id)
                    if order_id in self._ask_again:                               # 13 Dec (C3): this answer was asked before the message that owes the question: it is asked again at once
                        self._ask_again.discard(order_id)
                        if order.state not in TERMINAL_ORDER_STATES:
                            self._watch_order(order, query_ts, immediate=True, count_unknown=False)
                            self.router.query_deferred(order.venue, order_id, now_ns)
                            continue
                    self._deferred_close.pop(plan.parent_id, None)
                    self._finalize_plan(plan, self._next_execution_ts(query_ts), self._books)
                    if order_id in self._restart_dispatched:                      # restart fix 3: unknown to the venue after the wait = never placed (empty when off)
                        self._restart_never_placed_settle(plan, order, status, query_ts, "venue_query")
                    continue
            if entry[1] >= policy.max_queries:
                self._report_deadlines.pop(order_id, None)
                self._requery_orders.discard(order_id)
                self.realism_counters["unresolved_after_queries"] += 1
                self.mark_order_timed_out(
                    plan.parent_id, order_id, self._next_execution_ts(query_ts),
                    reason="venue report and queries unanswered",
                )
                if policy.kill_on_unresolved and not self.risk.kill_switch:
                    kill_ts = self._next_execution_ts(query_ts)
                    self.risk.activate_kill_switch(
                        now_ns=kill_ts, reason="unconfirmed order state",
                        source="OMS_ORDER_DEADLINE", ledger=self.ledger,
                    )
                    self.cancel_open_orders("unconfirmed order state", kill_ts)
                continue
            entry[0] = query_ts + policy.query_interval_ns
        return handled

    def next_timer_ts(self) -> int | None:
        candidates = [entry[0] for entry in self._report_deadlines.values()]
        router_due = self.router.next_due_ts()
        if router_due is not None:
            candidates.append(router_due)
        candidates.extend(self._hedge_timer_candidates())
        candidates.extend(self._lifetime_deadlines.values())
        candidates.extend(entry[0] for entry in self._amend_query_owed.values())
        candidates.extend(entry[0] for entry in self._fill_checks.values())
        return min(candidates) if candidates else None

    def _order_lifetime_of(self, plan) -> int | None:
        """The resting lifetime of a post-only order of `plan`: the parent child lifetime for an increment of a parent (owner 6 Dec), else order_lifetime_ns."""
        if self.parent_child_lifetime_ns is not None and plan.parent_id in self.parent_of_plan:
            return self.parent_child_lifetime_ns
        return self.order_lifetime_ns

    def _expire_due_orders(self, now_ns: int) -> None:
        """Cancel every resting post-only order whose lifetime ended at or before ``now_ns``, at its own deadline (the cancel then takes its cancel latency)."""
        for order_id, deadline in sorted(self._lifetime_deadlines.items(), key=lambda item: item[1]):
            if deadline > now_ns:
                break
            del self._lifetime_deadlines[order_id]
            for plan in self._plans_with(order_id):
                order = next((x for x in plan.children if x.order_id == order_id), None)
                if order is None:
                    continue
                if order.state in LIVE_ORDER_STATES and not self.router.has_pending_order(order_id):
                    self.ledger.record("ORDER_LIFETIME_EXPIRED", deadline, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, lifetime_ns=self._order_lifetime_of(plan))
                    self.note_cancel_requested(order_id, deadline)
                    self._cancel_working_orders(plan, [order], deadline)
                break

    def advance_time(
        self, now_ns: int, books: dict[tuple[str, str], OrderBook] | None = None,
        *, max_steps: int = 1_000_000,
    ) -> int:
        """Run every EMS/OMS timer due up to ``now_ns`` at its own timestamp."""
        if books is not None:
            self._books.update(books)
        self._last_tick_ns = max(self._last_tick_ns, now_ns)
        self._disk_space_step(now_ns)
        if self.file_holds:
            self._financing_step(now_ns)
        if not self.journal_ready(now_ns):                            # 23 Dec (F4a): what can wait stays due, so this is one pass and not the loop below: cancels, reports and questions to the venues go on
            self.process_throttled_routes(now_ns)
            self.check_order_deadlines(now_ns)
            self._expire_due_orders(now_ns)
            self._journal_outage_step(now_ns)
        steps = 0
        while True:
            due = self.next_timer_ts()
            if due is None or due > now_ns or not self.journal_ready(due):
                break
            due = max(due, min(self._journal_back_ns, now_ns))
            self.process_throttled_routes(due)
            self.check_order_deadlines(due)
            self._hedge_progress_all(due)
            self._expire_due_orders(due)
            steps += 1
            if steps >= max_steps:
                raise RuntimeError("EMS timers did not converge")
        self.enforce_residual_limits(now_ns, only_due=True)
        self._hedge_progress_all(now_ns)
        return steps

    def on_book_update(self, venue: str, instrument_id: str, now_ns: int) -> int:
        book = self._books.get((venue, instrument_id))
        if book is None:
            return 0
        table = self.hedge_policy.cost_table
        if self.hedge_policy.cost_estimate == "record" or (self.hedge_policy.plan or {}).get("risk_pricing"):    # Step 5c (8 Dec): once a second per venue, the regime sample the fit bucketed its decisions by (since batch 5 of the
            # 8 Dec gaps with the estimate on, table or not: its 1 s mid changes give the residual-risk sigma; 10 Dec: also when the plan score prices its risk terms)
            self._regime_sample(venue, book, now_ns)
        if self._adaptive_vol is not None and book.bids and book.asks:      # 11 Dec (hedge-leg controller on): the 30 s sigma of each venue's mid, sampled once a second (record and controller input only)
            self._adaptive_vol.on_mid(venue, now_ns / 1e9, float((max(book.bids) + min(book.asks)) / 2))
        produced = self.router.on_book_update(venue, book, now_ns)
        if produced:
            self.process_throttled_routes(now_ns)
        self._hedge_progress_all(now_ns)            # a held hedge dispatch (bad book) is retried as soon as the book may be valid again
        return produced

    def _regime_sample(self, venue: str, book, now_ns: int) -> None:
        """Step 5c (8 Dec): the venue's book once a second as (volatility, spread, liquidity), the same measure as metrics.regime_sample in the replay's lifecycle report and in the arrival fit.
        Observation only: read by the record-only hedge-cost estimate."""
        from .metrics import regime_sample
        sec = now_ns // 1_000_000_000
        prev = self._regime_now.get(venue)
        if prev is not None and prev[0] == sec or not (book.bids and book.asks):
            return
        bid, ask = max(book.bids), min(book.asks)
        vol, spread, liq, mid = regime_sample(prev[1] if prev is not None else None, float(bid), float(ask), float(book.bids[bid]), float(book.asks[ask]))
        self._regime_now[venue] = (sec, mid, (vol, spread, liq))
        if prev is not None and prev[0] == sec - 1:                         # 8 Dec gaps, batch 5: consecutive seconds only, so each sample is a 1 s change (60 kept per venue)
            self._vol_1s.setdefault(venue, deque(maxlen=60)).append(vol)

    def on_trade(self, venue: str, trade: TradeEvent, now_ns: int) -> int:
        """Phase D (D2): route a public trade print to the venue simulator, like ``on_book_update``. No consumer yet: only an adapter with an ``on_trade`` hook reacts."""
        produced = self.router.on_trade(venue, trade, now_ns)
        if produced:
            self.process_throttled_routes(now_ns)
            self._hedge_progress_all(now_ns)
        return produced

    def drain(self, until_ns: int) -> dict[str, object]:
        """Deliver everything in flight and run deadlines up to ``until_ns``."""
        self.advance_time(until_ns)
        return self.execution_realism_snapshot()

    def execution_realism_snapshot(self) -> dict[str, object]:
        open_plans = [plan for plan in self.plans.values() if plan.state != PlanState.CLOSED]
        return {
            "schema_version": "1.0.0",
            "latency_model": (
                self.router.latency_model.source
                if self.router.latency_model is not None else "DISABLED_ZERO_LATENCY"
            ),
            "order_timeout_policy": {
                "report_timeout_ns": self.order_timeout_policy.report_timeout_ns,
                "query_interval_ns": self.order_timeout_policy.query_interval_ns,
                "max_queries": self.order_timeout_policy.max_queries,
                "kill_on_unresolved": self.order_timeout_policy.kill_on_unresolved,
            },
            **self.realism_counters,
            "open_report_deadlines": len(self._report_deadlines),
            "in_flight_or_undelivered": self.router.next_due_ts() is not None,
            "open_plans": len(open_plans),
            "open_plan_states": sorted({plan.state.value for plan in open_plans}),
            "residual_breaches_open": sorted(self._residual_breach_since),
        }

    @staticmethod
    def _resolve_order_state(order: ChildOrder) -> OrderState:
        """The order's state from every update held, in arrival order (OMS02).

        1. Terminal venue facts win: full fill, then cancel, then reject. A reject after a
           fill is contradictory: the fill is kept and the order reads PARTIAL (D-06); the
           reducer re-queries the venue.
        2. A timeout (TIMER) that arrived after every piece of venue evidence and after the
           last cancel request means the state is unknown: TIMED_OUT. Venue evidence that
           arrives after it clears it (D-04); the query loop's last-resort timeout of a
           quiet acknowledged order still applies.
        3. A cancel sent and not answered by a later venue query: CANCEL_PENDING (D-05).
        4. Otherwise the best venue evidence: a fill (PARTIAL), then an acknowledgement.
        5. Nothing heard back: SENT once dispatched, else CREATED.
        """
        rows = order.state_updates
        states = [OrderState(str(row["resolved_order_state"])) for row in rows]
        filled = order.filled_quantity

        def last(predicate) -> int:
            return max((i for i, row in enumerate(rows) if predicate(row, states[i])), default=-1)

        if filled >= order.quantity or OrderState.FILLED in states:
            return OrderState.FILLED
        if OrderState.CANCELLED in states:
            return OrderState.CANCELLED
        if OrderState.REJECTED in states:
            return OrderState.PARTIAL if filled > 0 else OrderState.REJECTED
        timeout = last(lambda row, state: state == OrderState.TIMED_OUT)
        evidence = last(lambda row, state: str(row["source"]) in VENUE_SOURCES
                        and state != OrderState.TIMED_OUT)
        cancel = last(lambda row, state: state == OrderState.CANCEL_PENDING)
        query = last(lambda row, state: str(row["source"]) == OrderUpdateSource.REST_QUERY.value)
        if timeout >= 0 and timeout > evidence and timeout > cancel:
            return OrderState.TIMED_OUT
        if cancel >= 0 and cancel > query:
            return OrderState.CANCEL_PENDING
        amend = last(lambda row, state: state == OrderState.AMEND_PENDING)
        if amend >= 0 and amend > query:             # an amend sent and not answered by a later venue query (or ended by the replacement's confirmation, which cancels this order): still live, fills count
            return OrderState.AMEND_PENDING
        if filled > 0 or OrderState.PARTIAL in states:
            return OrderState.PARTIAL
        if OrderState.ACKNOWLEDGED in states:
            return OrderState.ACKNOWLEDGED
        if timeout >= 0:
            return OrderState.TIMED_OUT
        if OrderState.SENT in states:
            return OrderState.SENT
        return OrderState.CREATED

    @staticmethod
    def _order_update_key(row: dict[str, object]) -> tuple[object, ...]:
        state = OrderState(str(row["resolved_order_state"]))
        return (
            ORDER_STATE_RANK[state],
            Decimal(str(row["cumulative_filled_quantity"])),
            int(row["event_ts_ns"]),
            int(row.get("sequence", 0)),
            SOURCE_RANK[str(row["source"])],
            str(row["update_id"]),
        )

    def _unconfirmed_replacement(self, order: ChildOrder) -> bool:
        """N2 (owner 20 Nov): an amend replacement the venue has not said is live: sent, or timed out with no venue evidence (stream or query). It is a request, not yet the quote."""
        return bool(order.replaces_order_id) and (order.state in (OrderState.CREATED, OrderState.SENT) or self._timed_out_unconfirmed(order))

    def _lineage_part_filled(self, plan: ParentPlan, head: ChildOrder) -> bool:
        """N1 (owner 20 Nov): ONE rule for every maker quote, the arb maker leg and a pairing-none quote, cancel-and-replace and in-place amend alike (the OMS models both as a lineage): a quote whose lineage
        has filled part of its size is PARTIAL whatever its head reads: after an amend the head is the replacement (no fill of its own yet), during a pending amend it is the old order (AMEND_PENDING, which
        no plan state maps to), and an acknowledgement (of the replacement, or of a hedge child) never moves the plan back from PARTIAL to ACKNOWLEDGED, an illegal transition (found by the v1_10 case 2i / 2n
        replays on the arb leg, 16 Nov, fixed there in 8879905; on a pairing-none quote by the MM session, 20 Nov). A head with a cancel in flight (CANCEL_PENDING) counts too: a quote withdrawal on an
        amended, part-filled quote whose hedge was still in flight derived ACKNOWLEDGED (sprint 3 FULL stressed walk-forward, 4 Dec)."""
        return head.state in (OrderState.ACKNOWLEDGED, OrderState.AMEND_PENDING, OrderState.CANCEL_PENDING) and self._lineage_filled(plan, head) > 0

    def _derive_execution_state(self, plan: ParentPlan, ts_ns: int) -> None:
        spec = self._hedge_specs.get(plan.parent_id)
        if spec is not None:
            # FILL_TRIGGERED: the plan is judged by the maker and the LAST child of each hedge chain (an earlier rejected attempt that was retried does not count),
            # and it is FILLED only when the hedges together cover the whole maker size
            relevant = [o for o in plan.children if o.order_id == spec["maker_order_id"]]
            recompute = self.residual_policy.running_totals == "recompute"
            for ids in self._chain_children.values() if recompute else [self._chain_children[c] for c in self.hedge_chains.get(plan.parent_id, ()) if c in self._chain_children]:     # a chain's orders are its plan's
                if ids and any(o.order_id == ids[-1] for o in plan.children):
                    relevant.append(next(o for o in plan.children if o.order_id == ids[-1]))
            states = {order.state for order in relevant}
            hedged = sum((o.filled_quantity for o in plan.children if o.order_role == "HEDGE"), Decimal("0"))
            if all(state == OrderState.FILLED for state in states) and hedged < spec["max_qty"]:
                states = states | {OrderState.PARTIAL}
            if spec.get("split") and hedged > spec["max_qty"]:
                states = states | {OrderState.PARTIAL}       # D4: an over-hedge (a late fill of a piece whose residual was handed on) is a residual, not a filled plan: FILLED could never reach the unwind
            maker_head = next((o for o in relevant if o.order_id == spec["maker_order_id"]), None)
            if maker_head is not None and self._lineage_part_filled(plan, maker_head):
                states = states | {OrderState.PARTIAL}
        elif plan.parent_id in self._quote_plans:
            # a quote that was amended is judged by its live head, not by the old order the venue replaced (which reads CANCELLED); N1 / N2 (owner 20 Nov): an amend replacement the venue has not
            # said is live (sent, or timed out with no venue evidence) does not speak for the quote either: the old order does, until the owed query answers; and the shared lineage rule keeps a
            # part-filled quote PARTIAL (the same rule as the arb maker leg above)
            judged = [o for o in plan.children if not self._amend_bookkeeping_order(plan, o) and not self._unconfirmed_replacement(o)]
            states = {order.state for order in judged} or {order.state for order in plan.children if not self._amend_bookkeeping_order(plan, order)} or {order.state for order in plan.children}
            if any(self._lineage_part_filled(plan, o) for o in judged if o.order_role == "PRIMARY"):
                states = states | {OrderState.PARTIAL}
        else:
            states = {order.state for order in plan.children}
        if all(state == OrderState.FILLED for state in states):
            target = PlanState.FILLED
        elif OrderState.REJECTED in states or OrderState.CANCELLED in states:
            target = PlanState.REJECTED
        elif OrderState.TIMED_OUT in states:
            target = PlanState.TIMED_OUT
        elif any(state in (OrderState.PARTIAL, OrderState.FILLED) for state in states) or any(
            order.state == OrderState.CANCEL_PENDING and order.filled_quantity > 0 for order in plan.children
        ):
            target = PlanState.PARTIAL
        elif OrderState.ACKNOWLEDGED in states or OrderState.CANCEL_PENDING in states:
            target = PlanState.ACKNOWLEDGED
        else:
            return
        if plan.state in {PlanState.REJECTED, PlanState.TIMED_OUT} and target in {
            PlanState.ACKNOWLEDGED, PlanState.PARTIAL
        }:
            return
        if plan.state in {
            PlanState.DISPATCHED, PlanState.ACKNOWLEDGED, PlanState.PARTIAL,
            PlanState.REJECTED, PlanState.TIMED_OUT,
        }:
            self._transition(plan, target, ts_ns, "derived from child order states")

    def ingest_order_update(self, update: CanonicalOrderUpdate) -> ParentPlan:
        """Apply adapter, private-stream, REST, or timer state through one reducer."""
        self._write_after_send()                                      # 31 Dec: what waits describes the state before this update
        if self.hold_rows is not None and not self._rows_held and update.cumulative_filled_quantity > 0:
            self._rows_held = True
            self.hold_rows(True)
            try:
                return self.ingest_order_update(update)
            finally:
                self._rows_held = False
                self.hold_rows(False)
        if self.residual_policy.fill_one_save and self.plan_store is not None and not self.plan_store.holding and update.cumulative_filled_quantity > 0:
            with self._one_save():                                    # 16 Dec (OFF): a report with a fill, its hedge included; _save_held writes what is held before anything is sent
                plan = self.ingest_order_update(update)
            return plan
        try:
            plan = self.plans[update.parent_order_id]
        except KeyError as exc:
            self.risk.activate_kill_switch(
                now_ns=update.observed_ts_ns, reason="unknown parent order update",
                source="OMS_ORDER_REDUCER", ledger=self.ledger,
            )
            self.ledger.record(
                "ORPHAN_ORDER_UPDATE_REJECTED", update.observed_ts_ns,
                parent_id=update.parent_order_id,
                order_id=update.order_id,
                update_id=update.update_id,
                venue=update.venue,
                instrument_id=update.instrument_id,
                source=update.source.value,
                reason="unknown_parent_plan",
            )
            raise ValueError(f"unknown parent plan {update.parent_order_id}") from exc
        try:
            order = next(x for x in plan.children if x.order_id == update.order_id)
        except StopIteration as exc:
            self.risk.activate_kill_switch(
                now_ns=update.observed_ts_ns, reason="unknown child order update",
                source="OMS_ORDER_REDUCER", ledger=self.ledger,
            )
            self.ledger.record(
                "ORPHAN_ORDER_UPDATE_REJECTED", update.observed_ts_ns,
                parent_id=plan.parent_id,
                opportunity_id=plan.opportunity.opportunity_id,
                order_id=update.order_id,
                update_id=update.update_id,
                venue=update.venue,
                instrument_id=update.instrument_id,
                source=update.source.value,
                reason="unknown_child_order",
            )
            self._persist(
                plan, update.observed_ts_ns, "ORPHAN_ORDER_UPDATE_REJECTED",
                order_id=update.order_id, update_id=update.update_id,
                venue=update.venue, instrument_id=update.instrument_id,
                source=update.source.value, reason="unknown_child_order",
            )
            raise ValueError(f"unknown child order {update.order_id}") from exc
        if update.venue != order.venue or update.instrument_id != order.instrument_id:
            raise ValueError(f"identity mismatch for order update {update.update_id}")
        if update.cumulative_filled_quantity < 0 or update.cumulative_filled_quantity > order.quantity:
            raise ValueError(f"invalid cumulative fill for order {order.order_id}")
        if any(row["update_id"] == update.update_id for row in order.state_updates):
            self.ledger.record(
                "ORDER_UPDATE_DUPLICATE_SUPPRESSED", update.observed_ts_ns,
                parent_id=plan.parent_id, order_id=order.order_id,
                update_id=update.update_id, source=update.source.value,
            )
            self._persist(
                plan, update.observed_ts_ns, "ORDER_UPDATE_DUPLICATE_SUPPRESSED",
                order_id=order.order_id, update_id=update.update_id,
                source=update.source.value,
            )
            return plan
        if plan.state == PlanState.CLOSED and any(
            row.get("resolved_order_state") == ORDER_STATE_BY_EVENT[update.state].value
            and Decimal(str(row.get("cumulative_filled_quantity"))) == update.cumulative_filled_quantity
            for row in order.state_updates
        ):
            # Owner 12 Nov (EMS note): a venue repeats a message (Bybit's duplicate "Filled" in a cancel/fill race) after the plan closed. It says nothing new (same state, same cumulative fill as an update already
            # applied): it is suppressed like any duplicate, not raised. Booked once, hedged once. An update that DOES say something new still takes the rejected path below.
            self.ledger.record(
                "ORDER_UPDATE_DUPLICATE_SUPPRESSED", update.observed_ts_ns,
                parent_id=plan.parent_id, order_id=order.order_id,
                update_id=update.update_id, source=update.source.value, same_content_as_applied=True, plan_closed=True,
            )
            return plan
        if (plan.state == PlanState.CLOSED and self.hedge_policy.late_fill_after_close == "reopen" and update.cumulative_filled_quantity > order.filled_quantity
                and (plan.parent_id in self._hedge_specs or plan.parent_id in self._quote_plans)):
            # F06 c (owner 20 Nov): the venue reports MORE fill for an order of a closed plan (a cancel was confirmed at a lower fill, e.g. Bybit's cancel when its state query is not yet visible says
            # CANCELLED with nothing filled, and the fill report comes after). The fill is real exposure: it is booked, the plan reopens (PARTIAL) and the ordinary path hedges it (a quote plan books it
            # and closes again). One alarm per update; counted.
            ts = update.observed_ts_ns
            self.realism_counters["late_fill_after_close"] = self.realism_counters.get("late_fill_after_close", 0) + 1
            self.ledger.record("LATE_FILL_AFTER_CLOSE", ts, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, order_role=order.order_role, filled_before=str(order.filled_quantity),
                               cumulative_after=str(update.cumulative_filled_quantity), late_quantity=str(update.cumulative_filled_quantity - order.filled_quantity), alarm=True, **self.alert_context(ts))
            plan.transition(PlanState.PARTIAL, ts, "reopened: a fill reported after the plan closed")
            self._pair_touch(plan.parent_id)
            self.ledger.record("PLAN_STATE_TRANSITION", ts, parent_id=plan.parent_id, opportunity_id=plan.opportunity.opportunity_id, previous_state=PlanState.CLOSED.value,
                               state=PlanState.PARTIAL.value, reason="reopened: a fill reported after the plan closed")
            self._persist(plan, ts, "PLAN_REOPENED_LATE_FILL", order_id=order.order_id, update_id=update.update_id, cumulative_after=str(update.cumulative_filled_quantity))
        if plan.state == PlanState.CLOSED:
            self.ledger.record(
                "CLOSED_PLAN_UPDATE_REJECTED", update.observed_ts_ns,
                parent_id=plan.parent_id, order_id=order.order_id,
                update_id=update.update_id, source=update.source.value,
            )
            self._persist(
                plan, update.observed_ts_ns, "CLOSED_PLAN_UPDATE_REJECTED",
                order_id=order.order_id, update_id=update.update_id,
                source=update.source.value,
            )
            raise ValueError(f"closed plan {plan.parent_id} is immutable")

        row = update.to_dict()
        row["resolved_order_state"] = ORDER_STATE_BY_EVENT[update.state].value
        order.state_updates.append(row)
        previous_state = order.state
        winner = max(order.state_updates, key=self._order_update_key)
        fill_winner = max(
            order.state_updates,
            key=lambda item: (
                Decimal(str(item["cumulative_filled_quantity"])),
                int(item["event_ts_ns"]), int(item.get("sequence", 0)),
                SOURCE_RANK[str(item["source"])], str(item["update_id"]),
            ),
        )
        order.filled_quantity = Decimal(str(fill_winner["cumulative_filled_quantity"]))
        self._pair_touch(plan.parent_id)
        order.average_price = Decimal(str(fill_winner["average_price"]))
        order.state = self._resolve_order_state(order)
        # Fees never regress in magnitude: the OMS may have priced a fill
        # before a venue snapshot without fee data arrives. Compared by
        # magnitude so a rebate (negative fee) is not replaced by zero.
        reported = [Decimal(str(item["fee"])) for item in order.state_updates if Decimal(str(item["fee"]))]
        if reported:
            venue_row = max((item for item in order.state_updates if Decimal(str(item["fee"]))), key=lambda item: abs(Decimal(str(item["fee"]))))
            venue_fee = Decimal(str(venue_row["fee"]))
            if abs(venue_fee) > abs(order.fee) and (order.fee == 0 or (venue_fee > 0) == (order.fee > 0)):
                order.fee = venue_fee
                order.fee_source = "VENUE_REPORTED"
                if order.fee_asset:                                   # a modelled fee was booked in its asset: the venue's fee (USDT, the quote) replaces it in that asset too, so the posting moves with it
                    order.fee_asset = self._assets(order.venue, order.instrument_id)[1]
                    order.fee_quantity = venue_fee
                # Owner 24 Nov (private streams, Bybit cumExecFee): the venue's CUMULATIVE fee covers the fill quantity of the update that carried it. The modelled pricing (_price_fills) restarts from
                # there, so the covered quantity is never priced twice (the venue's fee replaces the modelled one for it) and a later uncovered fill is still priced.
                covered = Decimal(str(venue_row["cumulative_filled_quantity"]))
                self._fee_priced[order.order_id] = (covered, covered * Decimal(str(venue_row["average_price"])))
            elif abs(venue_fee) > abs(order.fee) and order.order_id not in self._fee_sign_conflicts:
                # a venue fee of the other sign never replaces a booked one (the ledger refuses a sign flip); on record once per order
                self._fee_sign_conflicts.add(order.order_id)
                self.ledger.record("VENUE_FEE_SIGN_CONFLICT", update.observed_ts_ns, parent_id=plan.parent_id, order_id=order.order_id, booked_fee=str(order.fee), venue_fee=str(venue_fee))
        if update.liquidity:
            self._order_liquidity[order.order_id] = update.liquidity
        order.reject_reason = str(winner.get("reason") or "") or None
        if order.reject_reason and "self_trade_expired" in order.reject_reason and order.order_id not in self.self_trade_expired:     # D9 (owner 5 Dec): each venue self-trade expiry, once
            self.self_trade_expired.add(order.order_id)
            self.realism_counters["self_trade_expired"] = self.realism_counters.get("self_trade_expired", 0) + 1
            self.ledger.record("SELF_TRADE_EXPIRED", update.observed_ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, source="venue_report", reason=order.reject_reason)
        if order.state == OrderState.REJECTED:
            self._classify_reject(plan, order, update.observed_ts_ns)
        if self.venue_health is not None:
            self._venue_health_observe(order, update.observed_ts_ns)

        terminal_claims = sorted({
            str(item["resolved_order_state"]) for item in order.state_updates
            if OrderState(str(item["resolved_order_state"])) in TERMINAL_ORDER_STATES
        })
        payload = {
            "parent_id": plan.parent_id, "order_id": order.order_id,
            "update": row, "resolved_order_state": order.state.value,
            "terminal_claims": terminal_claims,
        }
        self.ledger.record("ORDER_STATE_UPDATE_APPLIED", update.observed_ts_ns, **payload)
        self.ledger.record_order_update(
            lifecycle_event=update.state.value,
            ts_ns=update.observed_ts_ns,
            parent_id=plan.parent_id,
            opportunity_id=plan.opportunity.opportunity_id,
            order_id=order.order_id,
            venue=order.venue,
            instrument_id=order.instrument_id,
            source=update.source.value,
            update_id=update.update_id,
            cumulative_filled_quantity=order.filled_quantity,
            average_price=order.average_price,
            fee=order.fee,
            reason=update.reason,
        )
        self._persist(
            plan, update.observed_ts_ns, "ORDER_LIFECYCLE",
            lifecycle_event=update.state.value,
            source=update.source.value,
            parent_id=plan.parent_id,
            opportunity_id=plan.opportunity.opportunity_id,
            order_id=order.order_id,
            update_id=update.update_id,
            venue=order.venue,
            instrument_id=order.instrument_id,
            cumulative_filled_quantity=order.filled_quantity,
            average_price=order.average_price,
            fee=order.fee,
            reason=update.reason,
        )
        if order.filled_quantity > 0 and (plan.parent_id in self._hedge_specs or plan.parent_id in self._quote_plans):
            self._price_fills(order, update.observed_ts_ns)      # FILL_TRIGGERED: a maker fill arrives as a stream update, not as a dispatch callback: it is priced here (once per delta)
        self.ledger.apply_fill(order, update.observed_ts_ns)
        if self.residual_policy.clock_from_venue_time:               # Step 1e (7 Dec): this update's venue time, for a clock that this update starts (read where the clocks start; matched on plan and receipt time)
            self._maker_exec = (plan.parent_id, update.observed_ts_ns, update.event_ts_ns if 0 < update.event_ts_ns < update.observed_ts_ns else update.observed_ts_ns)
        self._update_exposure_control(update.observed_ts_ns)
        self._persist(plan, update.observed_ts_ns, "ORDER_STATE_UPDATE_APPLIED", **payload)
        if len(terminal_claims) > 1:
            self.ledger.record(
                "ORDER_TERMINAL_CONFLICT_RESOLVED", update.observed_ts_ns,
                parent_id=plan.parent_id, order_id=order.order_id,
                claims=terminal_claims, winner=order.state.value,
            )
            self._persist(
                plan, update.observed_ts_ns, "ORDER_TERMINAL_CONFLICT_RESOLVED",
                order_id=order.order_id, claims=terminal_claims,
                winner=order.state.value,
            )
        self._after_order_state_change(plan, order, previous_state, update)
        if self.observer is not None:
            self.observer.order_changed(plan, order, order.state in TERMINAL_ORDER_STATES and order.state != OrderState.TIMED_OUT, order.state == OrderState.TIMED_OUT, update.observed_ts_ns / 1e9)
        if self.order_lifetime_ns is not None or self.parent_child_lifetime_ns is not None:
            life = self._order_lifetime_of(plan)
            if update.state == ExecutionEventType.ACKNOWLEDGED and order.post_only and order.state in LIVE_ORDER_STATES:
                if life is not None:
                    self._lifetime_deadlines.setdefault(order.order_id, update.event_ts_ns + life)
            elif order.state in TERMINAL_ORDER_STATES:
                self._lifetime_deadlines.pop(order.order_id, None)
        self._derive_execution_state(plan, update.observed_ts_ns)
        if plan.parent_id in self._hedge_specs:
            self._fill_triggered_react(plan, order, update.observed_ts_ns)
        if self._lineage_of:
            self._amend_react(plan, order, update)
        if plan.parent_id in self._quote_plans and plan.state != PlanState.CLOSED and not any(o.state in LIVE_ORDER_STATES for o in plan.children):
            self._finalize_plan(plan, update.observed_ts_ns, self._books)      # a quote has no hedge to wait for: it closes as soon as its order (and every order of its amend lineage) has ended
        return plan

    @staticmethod
    def _market_for(venue: str) -> str | None:
        v = venue.lower()
        return _MKT_BYBIT if "bybit" in v else _MKT_BINANCE if "binance" in v else _MKT_OKX if "okx" in v else None      # K3: OKX rejects go through the OKX rows (before: unclassified)

    def _classify_reject(self, plan: ParentPlan, order: ChildOrder, ts_ns: int) -> None:
        """Every reject goes through the one venue code table (venue_semantics_perp.classify_reject), once per order: the label and whether the same
        request may be sent again. An unclassified reason is not retryable (fail closed) and is counted. Nothing retries on this yet: the record is the input to retry-before-unwind."""
        if order.order_id in self._rejects_classified:
            return
        self._rejects_classified.add(order.order_id)
        verdict = classify_reject(self._market_for(order.venue), order.reject_reason or "")
        key = "reject_classified" if verdict.classified else "reject_unclassified"
        self.realism_counters[key] = self.realism_counters.get(key, 0) + 1
        record = {"parent_id": plan.parent_id, "order_id": order.order_id, "venue": order.venue, "role": order.order_role, "ts_ns": ts_ns,
                  "reason": order.reject_reason or "", "label": verdict.label, "retry_permitted": verdict.retry_permitted,
                  "basis": verdict.basis, "classified": verdict.classified}
        self.reject_records.append(record)
        self.ledger.record("ORDER_REJECT_CLASSIFIED", ts_ns, **{k: v for k, v in record.items() if k != "ts_ns"})

    def _after_order_state_change(
        self, plan: ParentPlan, order: ChildOrder, previous: OrderState, update: CanonicalOrderUpdate,
    ) -> None:
        """Checks and follow-ups once an update has changed the resolved state."""
        state, ts_ns = order.state, update.observed_ts_ns
        if update.state == ExecutionEventType.REJECTED and state == OrderState.PARTIAL:
            # D-06: a reject after a fill contradicts the fill (the state stays PARTIAL, so
            # this is checked before the no-change return). Keep the fill, ask the venue.
            self.ledger.record(
                "REJECT_AFTER_FILL_REQUERIED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id,
                filled=str(order.filled_quantity), reason=update.reason,
            )
            self._watch_order(order, ts_ns, immediate=True)
        if (update.state == ExecutionEventType.REJECTED and order.filled_quantity > 0
                and order.order_id not in self._reject_after_fill_alarmed):
            # The re-query settles the state (a full fill needs none); the contradiction itself stays
            # on record for the operator, once per order.
            self._reject_after_fill_alarmed.add(order.order_id)
            self.ledger.record(
                "REJECT_AFTER_FILL_ALARM", ts_ns, parent_id=plan.parent_id, order_id=order.order_id,
                filled_quantity=str(order.filled_quantity), reason=update.reason,
            )
            self._persist(
                plan, ts_ns, "REJECT_AFTER_FILL_ALARM", order_id=order.order_id,
                filled_quantity=str(order.filled_quantity), reason=update.reason,
            )
        if state == previous:
            return
        if state not in ALLOWED_ORDER_TRANSITIONS[previous]:
            self.realism_counters["unexpected_order_transitions"] += 1
            self.ledger.record(
                "ORDER_TRANSITION_UNEXPECTED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id,
                from_state=previous.value, to_state=state.value, update_id=update.update_id,
                source=update.source.value,
            )
        if previous == OrderState.TIMED_OUT and state in LIVE_ORDER_STATES:
            # D-04: the order was given up for unknown but the venue says it is live; it counts as
            # live for risk from here. If the plan is already unwinding against it (the unwind was
            # sized as if it were dead), pull it so it cannot fill on top of the unwind.
            self.realism_counters["late_evidence_after_timeout"] += 1
            self.ledger.record(
                "LATE_EVIDENCE_AFTER_TIMEOUT", ts_ns, parent_id=plan.parent_id, order_id=order.order_id,
                state=state.value, source=update.source.value, plan_state=plan.state.value,
            )
            if plan.state == PlanState.HEDGE_UNWIND and state != OrderState.CANCEL_PENDING:
                self._cancel_working_orders(plan, [order], ts_ns)
        if state == OrderState.CANCEL_PENDING and previous != OrderState.CANCEL_PENDING:
            # A cancel that is never answered must not stay pending: query on the report deadline.
            self._watch_order(order, ts_ns, count_unknown=False)

    def _record_internal_update(
        self, plan: ParentPlan, order: ChildOrder, state: ExecutionEventType, ts_ns: int, key: str,
    ) -> None:
        """SENT / CANCEL_REQUESTED, through the one reducer so the ledger records them too."""
        if plan.state == PlanState.CLOSED or order.state in TERMINAL_ORDER_STATES - {OrderState.TIMED_OUT}:
            return
        self.ingest_order_update(CanonicalOrderUpdate(
            update_id=stable_id("internal", state.value, order.order_id, key),
            source=OrderUpdateSource.INTERNAL,
            parent_order_id=plan.parent_id, order_id=order.order_id, venue=order.venue,
            instrument_id=order.instrument_id, state=state,
            cumulative_filled_quantity=order.filled_quantity, average_price=order.average_price,
            event_ts_ns=ts_ns, observed_ts_ns=ts_ns,
        ))

    def withdraw_quote(self, order_id: str, now_ns: int, reason: str, net_bps: float | None = None, detail: dict | None = None) -> bool:
        """Quote validity (owner 12 Nov): cancel one resting maker quote whose edge no longer clears the threshold, through the same cancel path as the order lifetime (the cancel tier of the rate limiter).
        Returns False when the order is not a live order with no cancel in flight. A fill that lands before the venue honours the cancel is booked by the normal fill path, once, and hedged.
        `detail` (C4, owner 23 Nov batch): extra fields for the QUOTE_WITHDRAWN record (the stale-quote rule's two book ages); absent, the record is exactly the old one."""
        for plan in self._plans_with(order_id):
            order = next((x for x in plan.children if x.order_id == order_id), None)
            if order is None:
                continue
            if order.state not in LIVE_ORDER_STATES or order.state == OrderState.CANCEL_PENDING or self.router.has_pending_order(order_id):
                return False
            if order.state == OrderState.CREATED:
                # owner 23 Nov: built, not sent: _cancel_working_orders sends nothing for it, so a withdrawal would be reported with no cancel. Refused: the caller decides again once it is acknowledged
                self.realism_counters["withdraw_refused_not_sent"] = self.realism_counters.get("withdraw_refused_not_sent", 0) + 1
                return False
            if self.amend_query_owed(order_id):                       # 2i item 2: the venue query after an amend timeout comes before any new decision on the quote (the caller tries again later)
                self.realism_counters["decisions_held_amend_query_owed"] = self.realism_counters.get("decisions_held_amend_query_owed", 0) + 1
                return False
            if order.state == OrderState.AMEND_PENDING or self._lineage_of.get(order_id):
                self.ledger.record("QUOTE_WITHDRAWN", now_ns, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, reason=reason, net_edge_bps=net_bps, **(detail or {}))
                return self.urgent_cancel(order_id, now_ns, reason)
            self.ledger.record("QUOTE_WITHDRAWN", now_ns, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, reason=reason, net_edge_bps=net_bps, **(detail or {}))
            self.note_cancel_requested(order_id, now_ns)
            self._cancel_working_orders(plan, [order], now_ns)
            return True
        return False

    # ---- amend (owner 12 Nov; off unless amend_enabled) ------------------------------------------------------------------------------------------------------------------------------------------
    # A price amend is modelled as a lineage of two orders: the OLD order (AMEND_PENDING: still live at the OLD price, its fills count) and a REPLACEMENT order (sent with the new price, quantity = what was left).
    # The new price counts only when the venue CONFIRMS (a REPLACED report, or the replacement live / filled): the gateway accepting the request (AMEND_ACCEPTED) confirms nothing. On confirmation the old order
    # is recorded CANCELLED (the venue replaced it; every fill it had is already booked), the hedge spec follows to the replacement and the lineage continues. A reject sends a venue query about the OLD order; a
    # timeout leaves both alive and queries: the OMS never sends a second order for the same quote. Fills of the lineage count once each toward the hedge; the lineage never takes more than the quote's
    # quantity (a sibling is cancelled when it is complete).
    def request_amend(self, order_id: str, new_price: Decimal, now_ns: int, reason: str = "requote", new_quantity: Decimal | None = None) -> str:
        """Ask the venue to move a resting maker quote to `new_price`. Returns REQUESTED, FALLBACK_CANCEL (the route cannot amend: the order is cancelled and NOTHING is sent in its place: the caller quotes again
        once the cancel is confirmed, so two live orders never exist), or REFUSED:<why>."""
        if not self.amend_enabled:
            return "REFUSED:amend_disabled"
        if self.amend_blocked:                                       # owner 16 Nov: the real-order amend guard (set by the session); the same refusal the session's own rule gives
            self.realism_counters["amend_refused_real_order_guard"] = self.realism_counters.get("amend_refused_real_order_guard", 0) + 1
            return self.amend_blocked
        found = next(((plan, x) for plan in self._plans_with(order_id) for x in plan.children if x.order_id == order_id), None)
        if found is None:
            return "REFUSED:unknown_order"
        plan, order = found
        if order.order_role != "PRIMARY" or not order.post_only or (plan.parent_id not in self._hedge_specs and plan.parent_id not in self._quote_plans):
            return "REFUSED:not_a_maker_quote"
        if order.state not in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL):
            return f"REFUSED:state_{order.state.value.lower()}"            # no second amend while one is pending, none during a cancel, none before the venue acknowledged the order
        if self.amend_query_owed(order_id):
            self.realism_counters["decisions_held_amend_query_owed"] = self.realism_counters.get("decisions_held_amend_query_owed", 0) + 1
            return "REFUSED:amend_query_owed"                               # 2i item 2: the venue query after an amend timeout comes before any new decision on the quote
        target = None
        if new_quantity is not None:
            # N1 (owner 20 Nov): a QUANTITY amend names the quote's new TOTAL; what is left to fill is the target less what the lineage filled, and the quote is never enlarged
            target = Decimal(str(new_quantity))
            total = self._lineage_total(plan, order)
            if target > total:
                return "REFUSED:quantity_enlarged"
            if target <= self._lineage_filled(plan, order):
                return "REFUSED:quantity_at_or_below_filled"
        if self.router.has_pending_order(order_id) or (new_price == order.limit_price and target is None):
            return "REFUSED:in_flight_or_same_price"
        if self.risk.kill_switch:
            return "REFUSED:kill_switch"
        status = self.router.route_status.get(order.venue)
        if status is not None and not status.supports_replace:
            self.ledger.record("AMEND_FALLBACK_CANCEL", now_ns, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, new_price=str(new_price), reason="route_does_not_support_replace")
            self.note_cancel_requested(order_id, now_ns)
            self._cancel_working_orders(plan, [order], now_ns)
            return "FALLBACK_CANCEL"
        if not self.journal_ready(now_ns):
            return "REFUSED:journal_save_failed"
        seq = self._amend_seq.get(order_id, 0) + 1
        remaining = order.quantity - order.filled_quantity if target is None else target - self._lineage_filled(plan, order)
        new = ChildOrder(
            order_id=stable_id("amend", order_id, seq), parent_id=plan.parent_id, opportunity_id=order.opportunity_id, venue=order.venue, instrument_id=order.instrument_id, side=order.side,
            quantity=remaining, limit_price=new_price, order_role=order.order_role, reduce_only=order.reduce_only, order_type=order.order_type, time_in_force=order.time_in_force,
            post_only=order.post_only, intent_id=order.intent_id, replaces_order_id=order_id,
        )
        try:
            self.instruments.validate_order(new, now_ns)
        except ValueError as exc:
            return f"REFUSED:instrument_check:{exc}"
        self._amend_seq[order_id] = seq
        root = self._lineage_of.get(order_id, order_id)
        self._lineage_of[order_id] = root
        self._lineage_of[new.order_id] = root
        if target is not None:
            self._replacement_target[new.order_id] = target
            self._persist(plan, now_ns, "AMEND_TARGET", replacement_order_id=new.order_id, target=str(target))       # rebuilt on a restart
        order.amend_to_price = new_price
        plan.children.append(new)
        self._pair_touch(plan.parent_id)
        if self.observer is not None:
            self.observer.amend_child(plan, order, new, now_ns / 1e9)
        self.ledger.record("AMEND_REQUESTED", now_ns, parent_id=plan.parent_id, order_id=order_id, replacement_order_id=new.order_id, venue=order.venue, old_price=str(order.limit_price), new_price=str(new_price),
                           remaining=str(remaining), reason=reason, **({"target_quantity": str(target)} if target is not None else {}))
        self._record_internal_update(plan, order, ExecutionEventType.AMEND_REQUESTED, now_ns, f"amend:{new.order_id}")
        self._record_internal_update(plan, new, ExecutionEventType.SENT, now_ns, "amend-sent")
        request = CanonicalOrderRequest.create(
            action=OrderAction.REPLACE, order_id=new.order_id, target_order_id=order_id, parent_opportunity_id=order.opportunity_id, parent_order_id=plan.parent_id,
            instrument_id=order.instrument_id, venue=order.venue, side=order.side, price=new_price, quantity=order.quantity if target is None else target, order_type=OrderType.LIMIT, time_in_force=TimeInForce.GTC,    # the REPLACE carries the quote's TOTAL
            post_only=order.post_only, reduce_only=order.reduce_only, created_ts_ns=now_ns, idempotency_key=stable_id("amend", order_id, seq),      # quantity (Bybit amend semantics): the venue's new order has total less what the old one filled by then
        )
        if not self._save_held():                                            # 18 Dec: never sent: ended as a refused amend (the venue is asked about the old order, which stays the quote)
            self.ingest_order_update(CanonicalOrderUpdate(
                update_id=stable_id("journal-save-failed", new.order_id), source=OrderUpdateSource.INTERNAL, parent_order_id=plan.parent_id, order_id=new.order_id, venue=new.venue,
                instrument_id=new.instrument_id, state=ExecutionEventType.REJECTED, event_ts_ns=now_ns, observed_ts_ns=now_ns, reason="journal_save_failed: not sent"))
            return "REQUESTED"
        callbacks = self.route_order(request, self._books.get((order.venue, order.instrument_id)))       # 2i item 1b: the venue's book travels with the REPLACE, as with any maker order (until 17 Nov: none, and the venue refused the replacement)
        self._record_order_action(plan, new, request, "REPLACE", "DISPATCHED", now_ns, target_order_id=order_id)
        self._watch_order(new, now_ns)                                       # no answer in time: the venue is queried (about the replacement, and the old order on the amend timeout), never a second order sent
        for callback in callbacks:
            self._ingest_request_callback(plan, new, request, callback, self._next_execution_ts(now_ns))
        return "REQUESTED"

    def _order_risk_class(self, opportunity, reduces: bool) -> str:
        """Plan gap row 3 (owner 10 Dec; oms.order_identity): an order's risk class: emergency (a flatten plan's order), reducing (risk-reducing at routing or reduce-only: the flags the rate tier
        follows), else increasing."""
        return "emergency" if opportunity.strategy_id == self.FLATTEN_STRATEGY_ID else ("reducing" if reduces else "increasing")

    def _self_cross_check(self, plan: ParentPlan, order: ChildOrder, venue: str, side: Side, price: Decimal | None, risk_class: str, ts_ns: int) -> bool:
        """Plan gap row 3 (owner 10 Dec, "Yes, build them"; oms.order_identity): the internal cross check before a taker order is sent. Our own resting orders of ANOTHER plan on the same venue and
        instrument, other side, that this order's limit reaches (no limit = reaches every one). None = send (True). Risk class increasing = not sent (False, SELF_CROSS_REFUSED). Reducing or
        emergency = each such order is cancelled now (urgent_cancel: its whole amend lineage) and this order goes (True, SELF_CROSS_CANCELLED_RESTING); the cancel may still be in flight when
        this order arrives, and the venue's self-trade mode is the backstop."""
        assert risk_class in ORDER_RISK_CLASSES, risk_class
        buy = side == Side.BUY
        hit = [(pl, o) for pl in self.live_plans() if pl.parent_id != plan.parent_id for o in pl.children
               if o.venue == venue and o.instrument_id == order.instrument_id and o.side != side and o.limit_price is not None and str(o.time_in_force).upper() != "IOC"
               and o.state not in (OrderState.CREATED, OrderState.CANCEL_PENDING) and order_may_be_live(pl, o)
               and (price is None or (price >= o.limit_price if buy else price <= o.limit_price))]
        if not hit:
            return True
        row = dict(parent_id=plan.parent_id, order_id=order.order_id, venue=venue, side=side.value, price=str(price) if price is not None else "", risk_class=risk_class,
                   strategy_id=plan.opportunity.strategy_id, resting_orders=[o.order_id for _, o in hit], resting_parents=sorted({pl.parent_id for pl, _ in hit}),
                   resting_prices=[str(o.limit_price) for _, o in hit])
        if risk_class == "increasing":
            self.realism_counters["self_cross_refused"] = self.realism_counters.get("self_cross_refused", 0) + 1
            self.ledger.record("SELF_CROSS_REFUSED", ts_ns, **row, note="a risk-increasing taker order would trade with our own resting order of another plan: not sent")
            return False
        for _, o in hit:
            self.urgent_cancel(o.order_id, ts_ns, reason="self_cross")
        self.realism_counters["self_cross_cancelled_resting"] = self.realism_counters.get("self_cross_cancelled_resting", 0) + 1
        self.ledger.record("SELF_CROSS_CANCELLED_RESTING", ts_ns, **row, note="a risk-reducing or emergency order: our crossing resting order(s) cancelled first, then sent; the venue's self-trade mode is the backstop")
        return True

    def urgent_cancel(self, order_id: str, now_ns: int, reason: str = "urgent") -> bool:
        """Cancel a quote NOW, amend pending or not: every live order of its lineage gets a cancel, the old order and the replacement the venue may already have created (or will, when it processes the amend:
        the replacement is cancelled too, so no order survives the urgent cancel). Returns False when nothing was live."""
        found = next(((plan, x) for plan in self._plans_with(order_id) for x in plan.children if x.order_id == order_id), None)
        if found is None:
            return False
        plan, order = found
        root = self._lineage_of.get(order_id, order_id)
        live = [x for x in plan.children if self._lineage_of.get(x.order_id, x.order_id) == root and x.state in LIVE_ORDER_STATES and x.state != OrderState.CANCEL_PENDING]
        if not live:
            return False
        self.ledger.record("QUOTE_URGENT_CANCEL", now_ns, parent_id=plan.parent_id, order_id=order_id, live_members=[x.order_id for x in live], states=[x.state.value for x in live], reason=reason)
        for x in live:
            if x.state != OrderState.CREATED:
                self.note_cancel_requested(x.order_id, now_ns)
        self._cancel_working_orders(plan, live, now_ns)
        return True

    def _amend_bookkeeping_order(self, plan: ParentPlan, order: ChildOrder) -> bool:
        """An order of an amend lineage that is not the quote itself any more: the old order the venue replaced (its fills are booked, it is simply gone), or a replacement that never took anything (rejected or cancelled
        with no fill). The plan's "all primary orders filled" test leaves them out; a replacement or old order that is the live head of the quote counts as before."""
        if order.order_id not in self._lineage_of:
            return False
        if order.state in TERMINAL_ORDER_STATES - {OrderState.TIMED_OUT} and order.state != OrderState.FILLED:
            return any(x is not order and x.order_id in self._lineage_of and self._lineage_of[x.order_id] == self._lineage_of[order.order_id] and
                       (x.state == OrderState.FILLED or x.state not in TERMINAL_ORDER_STATES or x.filled_quantity > 0) for x in plan.children) or order.filled_quantity == 0
        return False

    def _lineage_members(self, plan: ParentPlan, order: ChildOrder) -> list[ChildOrder]:
        root = self._lineage_of.get(order.order_id)
        if root is None:
            return [order]
        return [x for x in plan.children if self._lineage_of.get(x.order_id) == root]

    def _lineage_total(self, plan: ParentPlan, order: ChildOrder) -> Decimal:
        """The quote's total size (N1, owner 20 Nov): the root order's quantity, or the target of the newest CONFIRMED quantity amend; while a quantity amend is pending the smaller of the two counts (a
        reduction is honoured at once, conservatively); a rejected one counts for nothing, so the quote keeps its size."""
        root = self._lineage_of.get(order.order_id)
        if root is None:
            return order.quantity
        total = next((x.quantity for x in plan.children if x.order_id == root), order.quantity)
        for x in plan.children:
            target = self._replacement_target.get(x.order_id)
            if target is None or self._lineage_of.get(x.order_id) != root or x.state == OrderState.REJECTED:
                continue
            total = min(total, target) if self._unconfirmed_replacement(x) else target
        return total

    def _lineage_filled(self, plan: ParentPlan, order: ChildOrder) -> Decimal:
        return sum((x.filled_quantity for x in self._lineage_members(plan, order)), Decimal("0"))

    # 13 Dec (oms.stream_amended_fills, OFF). On a real venue the quote is ONE order, whose cumulative and average span every order of our lineage. Each report of it is turned into one order's own figures
    # by taking off what the others have booked, so the lineage never books more than the venue's cumulative, whichever source speaks first and whichever of our orders it names.
    def lineage_fill(self, plan: ParentPlan, order: ChildOrder, venue_cumulative: Decimal, venue_average: Decimal) -> tuple[Decimal, Decimal]:
        """(cumulative, average price) of `order` alone, from the venue's figures for the whole quote. Nothing new: what the order already has."""
        others = [x for x in self._lineage_members(plan, order) if x is not order]
        own = venue_cumulative - sum((x.filled_quantity for x in others), Decimal("0"))
        if own <= order.filled_quantity:
            return order.filled_quantity, order.average_price
        price = (venue_cumulative * venue_average - sum((x.filled_quantity * x.average_price for x in others), Decimal("0"))) / own
        return own, price if price > 0 else venue_average

    def amended_fill_known(self, plan: ParentPlan, order: ChildOrder) -> bool:
        """May a fill report of this amended quote be booked before the venue is asked? One rule for the live router and the replay's host queue. Not while a quantity amend is unconfirmed (the
        quote's size is not known) or the query after an amend timeout is owed (which of the two orders lives is not known)."""
        return (order.venue in self.stream_amended_fills and not self.amend_query_owed(order.order_id)
                and not any(x.order_id in self._replacement_target and self._unconfirmed_replacement(x) for x in self._lineage_members(plan, order)))

    def stream_lineage_fill(self, plan: ParentPlan, order: ChildOrder, venue_cumulative: Decimal, venue_average: Decimal, ended: bool) -> tuple[ChildOrder, Decimal, Decimal] | None:
        """The order of the quote that takes a stream fill, with its own cumulative and average, or None: not certain, the venue is asked first. Taken by the last order the venue has confirmed (while an
        amend is out: the old one). Certain = above what the quote has booked, not above its size (equal to it when the venue says Filled), at a price the quote had (within a tick: a venue that
        restarted its average after an amend would show here)."""
        if not self.amended_fill_known(plan, order):
            return None
        members = self._lineage_members(plan, order)
        total, booked = self._lineage_total(plan, order), self._lineage_filled(plan, order)
        if not booked < venue_cumulative <= total or (ended and venue_cumulative != total):
            return None
        head = next((x for x in reversed(members) if not self._unconfirmed_replacement(x) and x.state != OrderState.REJECTED), None)
        if head is None:
            return None
        price = (venue_cumulative * venue_average - sum((x.filled_quantity * x.average_price for x in members), Decimal("0"))) / (venue_cumulative - booked)
        tick = self.instruments.get(head.venue, head.instrument_id).tick_size
        prices = [x.limit_price for x in members]
        own, average = self.lineage_fill(plan, head, venue_cumulative, venue_average)
        if not min(prices) - tick <= price <= max(prices) + tick:
            return None
        return head, own, average

    def owe_fill_check(self, plan: ParentPlan, order: ChildOrder, now_ns: int) -> None:
        """A quote that ENDED on a stream fill is never asked about by the report deadlines (an ended order owes none): asked here once, so the venue still confirms every fill we hedged first."""
        if order.state in TERMINAL_ORDER_STATES:
            self._fill_checks[order.order_id] = [now_ns, plan.parent_id, 0]

    def _check_stream_fills(self, now_ns: int) -> int:
        """Ask for each owed fill check. The venue has more: booked and hedged by the ordinary path. The venue has less, or does not answer: asked again (its REST side may be behind its stream), then
        AMENDED_FILL_NOT_CONFIRMED, an alarm: we may have hedged a fill that did not happen. Nothing is undone here."""
        handled = 0
        policy = self.order_timeout_policy
        for order_id, entry in sorted(self._fill_checks.items()):
            if entry[0] > now_ns:
                continue
            plan = self.plans[entry[1]]
            order = next(x for x in plan.children if x.order_id == order_id)
            if self.router.has_pending_order(order_id) or self.router.query_deferred(order.venue, order_id, now_ns):
                entry[0] = now_ns + policy.query_interval_ns
                continue
            handled += 1
            entry[2] += 1
            self.realism_counters["venue_queries"] += 1
            ts = self._next_execution_ts(now_ns)
            status = self.router.query_order(order.venue, order_id, ts)
            cumulative = None if status is None or status.state is None else status.venue_cumulative if status.venue_cumulative is not None else status.cumulative_filled_quantity
            booked = self._lineage_filled(plan, order)
            if cumulative is not None and cumulative > booked:
                try:
                    self._apply_venue_status(plan, order, status, ts)
                except ValueError as exc:                                          # a closed plan that takes no late fill: on record, as the stream's own
                    self.ledger.record("AMENDED_FILL_NOT_CONFIRMED", ts, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, booked=str(booked), venue_cumulative=str(cumulative), alarm=True, why=str(exc))
                cumulative = booked
            if cumulative is None or cumulative < booked:
                if entry[2] < policy.max_queries:
                    entry[0] = ts + policy.query_interval_ns
                    continue
                self.realism_counters["amended_fill_not_confirmed"] = self.realism_counters.get("amended_fill_not_confirmed", 0) + 1
                self.ledger.record("AMENDED_FILL_NOT_CONFIRMED", ts, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, booked=str(booked),
                                   venue_cumulative=None if cumulative is None else str(cumulative), alarm=True, why="unanswered" if cumulative is None else "the venue has less than we booked and hedged")
            else:
                self.realism_counters["amended_fill_confirmed"] = self.realism_counters.get("amended_fill_confirmed", 0) + 1
                self.ledger.record("AMENDED_FILL_CONFIRMED", ts, parent_id=plan.parent_id, order_id=order_id, venue=order.venue, booked=str(booked))
            self._fill_checks.pop(order_id, None)
        return handled

    def lineage_remaining(self, order_id: str) -> Decimal | None:
        """What is still to be filled of the quote the order belongs to: the quote's quantity less the fills of every order of its lineage (a late fill on the old order reduces the replacement's remaining)."""
        for plan in self._plans_with(order_id):
            order = next((x for x in plan.children if x.order_id == order_id), None)
            if order is None:
                continue
            return self._lineage_total(plan, order) - self._lineage_filled(plan, order)
        return None

    def _amend_react(self, plan: ParentPlan, order: ChildOrder, update: CanonicalOrderUpdate) -> None:
        ts_ns = update.observed_ts_ns
        if order.replaces_order_id:                                            # an update about a REPLACEMENT order
            old = next((x for x in plan.children if x.order_id == order.replaces_order_id), None)
            if old is None:
                return
            if update.state == ExecutionEventType.AMEND_ACCEPTED:
                self.ledger.record("AMEND_ACCEPTED_NOT_CONFIRMED", ts_ns, parent_id=plan.parent_id, order_id=old.order_id, replacement_order_id=order.order_id, effective_price=str(old.limit_price),
                                   requested_price=str(order.limit_price))
            elif update.state in (ExecutionEventType.ACKNOWLEDGED, ExecutionEventType.PARTIAL, ExecutionEventType.FILLED):
                # 2i item 1a (owner 17 Nov): the amend is CONFIRMED only by the venue's report that the replacement is live at the new price. REPLACED alone is not enough (the old simulated venue
                # reported REPLACED and then rejected the replacement, and every such "confirmed" amend ended the quote)
                if old.amend_to_price is not None or old.state not in TERMINAL_ORDER_STATES - {OrderState.TIMED_OUT}:
                    self._amend_confirmed(plan, old, order, ts_ns)
            elif update.state == ExecutionEventType.REPLACED:
                self.realism_counters["amend_replaced_reports"] = self.realism_counters.get("amend_replaced_reports", 0) + 1
            elif update.state == ExecutionEventType.REJECTED and old.amend_to_price is not None and self._venue_never_had(update):
                # 2i item 3 (owner 17 Nov): the venue has never had the replacement (the amend request was lost): that is a TIMEOUT (lost), not a venue reject of the amend
                self.ledger.record("AMEND_TIMEOUT", ts_ns, parent_id=plan.parent_id, order_id=old.order_id, replacement_order_id=order.order_id, lost=True, evidence=update.reason)
                self.realism_counters["amend_lost"] = self.realism_counters.get("amend_lost", 0) + 1
                old.amend_to_price = None
                self._owe_amend_query(plan, old, order, ts_ns, "amend lost")
            elif update.state == ExecutionEventType.REJECTED and old.amend_to_price is not None:
                self._amend_failed(plan, old, order, ts_ns, update.reason or "amend rejected")
            elif update.state == ExecutionEventType.TIMED_OUT and old.amend_to_price is not None:
                self.ledger.record("AMEND_TIMEOUT", ts_ns, parent_id=plan.parent_id, order_id=old.order_id, replacement_order_id=order.order_id)
                self._owe_amend_query(plan, old, order, ts_ns, "amend unconfirmed")      # 2i item 2: every amend timeout ends in a venue query about the old order (nothing is sent; the amend may still succeed late)
        if self._lineage_of.get(order.order_id) is not None and update.cumulative_filled_quantity > 0:
            self._lineage_guard(plan, order, ts_ns)

    VENUE_NEVER_HAD = ("venue has no record of order", "order unknown to venue", "cancel target is not open")

    def _venue_never_had(self, update: CanonicalOrderUpdate) -> bool:
        """A reject of an amend's replacement that only says the venue does not know the order (a query answer, or the reject of a cancel sent for it): the amend request never reached the venue."""
        return any(text in (update.reason or "") for text in self.VENUE_NEVER_HAD)

    def _owe_amend_query(self, plan: ParentPlan, old: ChildOrder, new: ChildOrder, ts_ns: int, why: str) -> None:
        if old.order_id not in self._amend_query_owed:
            self._amend_query_owed[old.order_id] = [ts_ns, plan.parent_id, new.order_id, why]
            self.realism_counters["amend_queries_owed"] = self.realism_counters.get("amend_queries_owed", 0) + 1

    def gateway_answered(self, now_ns: int) -> None:
        """12 Dec C3: a venue query made by the order gateway has its answer: the deadline that asked is due now, so the normal path (check_order_deadlines, _check_amend_queries) reads it."""
        answers = self.router.gateway["answers"] if self.router.gateway is not None else {}
        for order_id in self._gateway_owed & self._report_deadlines.keys():        # 13 Dec: an answer came in: the question such an order owes is tried again now (it waits again, until the next answer, if its own request is still out)
            self._report_deadlines[order_id][0] = now_ns
        self._gateway_owed.clear()
        for order_id in list(answers):
            asked = [entry for old_id, entry in self._amend_query_owed.items() if order_id in (old_id, entry[2])]
            if order_id in self._report_deadlines:
                asked.append(self._report_deadlines[order_id])
            if order_id in self._fill_checks:
                asked.append(self._fill_checks[order_id])
            for entry in asked:
                entry[0] = now_ns
            if not asked:
                del answers[order_id]                                             # settled meanwhile (a stream message): the answer is not kept for a later question

    def amend_query_owed(self, order_id: str) -> bool:
        """True while the quote this order belongs to (any order of its amend lineage) owes the venue query after an amend timeout: no new decision may be taken on it."""
        if not self._amend_query_owed:
            return False
        root = self._lineage_of.get(order_id, order_id)
        return any(self._lineage_of.get(old_id, old_id) == root for old_id in self._amend_query_owed)

    def _check_amend_queries(self, now_ns: int) -> int:
        """2i item 2: make the owed queries. One waits while the router still holds a request of either order (a blackholed request is released at the reconnect, and its held reports come first) and is
        retried while the venue does not answer (the gateway is down); it is made whatever the local state of the order is by then. The answer is applied like any venue query."""
        handled = 0
        interval = self.order_timeout_policy.query_interval_ns
        for old_id, entry in sorted(self._amend_query_owed.items(), key=lambda item: (item[1][0], item[0])):
            if entry[0] > now_ns:
                continue
            plan = self.plans.get(entry[1])
            old = next((x for x in plan.children if x.order_id == old_id), None) if plan is not None else None
            if old is None:
                self._amend_query_owed.pop(old_id, None)
                continue
            if self.router.has_pending_order(old_id) or self.router.has_pending_order(entry[2]):
                entry[0] = now_ns + interval
                self.realism_counters["amend_query_waits_in_flight"] = self.realism_counters.get("amend_query_waits_in_flight", 0) + 1
                continue
            if self.router.query_deferred(old.venue, old_id, now_ns):            # 12 Dec C3: as in check_order_deadlines
                entry[0] = now_ns + interval
                continue
            ask_new = next((x for x in plan.children if x.order_id == entry[2]), None) if plan.parent_id in self._quote_plans else None
            if ask_new is not None and self.router.gateway is not None and self.router.query_deferred(ask_new.venue, ask_new.order_id, now_ns):
                entry[0] = now_ns + interval                                       # pairing none: the replacement's answer may be read below, so both are in hand before the old order's is used
                continue
            handled += 1
            self.realism_counters["venue_queries"] += 1
            query_ts = self._next_execution_ts(now_ns)
            status = self.router.query_order(old.venue, old_id, query_ts)
            self.ledger.record("VENUE_ORDER_QUERY", query_ts, parent_id=plan.parent_id, order_id=old_id, venue=old.venue, purpose="amend_timeout", why=entry[3], replacement_order_id=entry[2],
                               local_state=old.state.value, answered=status is not None,
                               venue_state=((status.state.value if status.state else "UNKNOWN_TO_VENUE") if status is not None else None))
            if status is None:
                entry[0] = query_ts + interval                       # the gateway is down: asked again, never given up and never sent again
                self.realism_counters["amend_query_unanswered"] = self.realism_counters.get("amend_query_unanswered", 0) + 1
                continue
            self._amend_query_owed.pop(old_id, None)
            if self.router.gateway is not None and not (plan.parent_id in self._quote_plans):
                self.router.gateway["answers"].pop(entry[2], None)
            self._requery_orders.discard(old_id)
            if old.state not in TERMINAL_ORDER_STATES or status.state is not None:
                self._apply_venue_status(plan, old, status, query_ts)
            new = next((x for x in plan.children if x.order_id == entry[2]), None)
            if plan.parent_id in self._quote_plans and new is not None and old.state in TERMINAL_ORDER_STATES and self._unconfirmed_replacement(new):
                # N2 (owner 20 Nov), pairing none only: the old order has ENDED, so the venue has processed the amend; the replacement is asked now (live at the new price: the amend is confirmed;
                # unknown to the venue: the lineage ended). Gateway down: asked again, never sent again. The arb leg keeps its existing behaviour.
                rstatus = self.router.query_order(new.venue, new.order_id, query_ts)
                self.ledger.record("VENUE_ORDER_QUERY", query_ts, parent_id=plan.parent_id, order_id=new.order_id, venue=new.venue, purpose="amend_timeout_replacement", answered=rstatus is not None,
                                   venue_state=((rstatus.state.value if rstatus.state else "UNKNOWN_TO_VENUE") if rstatus is not None else None))
                if rstatus is None:
                    self._amend_query_owed[old_id] = [query_ts + interval, entry[1], entry[2], "replacement unanswered"]
                    continue
                self._apply_venue_status(plan, new, rstatus, query_ts)
            if plan.state != PlanState.CLOSED:
                self._finalize_plan(plan, self._next_execution_ts(query_ts), self._books)
        return handled

    def _amend_confirmed(self, plan: ParentPlan, old: ChildOrder, new: ChildOrder, ts_ns: int) -> None:
        new_price = old.amend_to_price if old.amend_to_price is not None else new.limit_price
        self.ledger.record("AMEND_CONFIRMED", ts_ns, parent_id=plan.parent_id, order_id=old.order_id, replacement_order_id=new.order_id, venue=old.venue, old_price=str(old.limit_price), new_price=str(new_price),
                           queue_position="LOST (any price amend is modelled as a loss of queue place: conservative)")
        old.amend_to_price = None
        if self.router.gateway is not None:                                   # 13 Dec (C3): a question about the replaced order that has not gone out: its answer would be for a closed order, and it would hold the reserved connection
            items = self.router.gateway["items"]
            items[:] = [it for it in items if not (it["kind"] == "QUERY" and it["order_id"] == old.order_id and it["sent_perf_ns"] is None)]
        spec = self._hedge_specs.get(plan.parent_id)
        if spec is not None and spec["maker_order_id"] == old.order_id:        # the head of the quote moves to the replacement BEFORE the old order is closed, so the plan never reads a cancelled maker
            spec["maker_order_id"] = new.order_id
            if new.order_id in self._replacement_target:                      # N1: a confirmed QUANTITY amend: the hedge leg covers the new total, no more
                spec["max_qty"] = self._lineage_total(plan, new)
            self._persist(plan, ts_ns, "HEDGE_SPEC", **spec)
        if old.order_id in self._lifetime_deadlines:                          # an amend does not restart the quote's lifetime watchdog
            self._lifetime_deadlines.setdefault(new.order_id, self._lifetime_deadlines.pop(old.order_id))
        if old.state not in TERMINAL_ORDER_STATES - {OrderState.TIMED_OUT}:
            self.ingest_order_update(CanonicalOrderUpdate(
                update_id=stable_id("amend-replaced", old.order_id, new.order_id), source=OrderUpdateSource.ADAPTER_CALLBACK, parent_order_id=plan.parent_id, order_id=old.order_id,
                venue=old.venue, instrument_id=old.instrument_id, state=ExecutionEventType.CANCELLED, event_ts_ns=ts_ns, observed_ts_ns=ts_ns,
                cumulative_filled_quantity=old.filled_quantity, average_price=old.average_price, reason=f"replaced by {new.order_id}",
            ))

    REFUSED_AMEND_REPORT_TURN_NS = 50_000_000                                  # ASSUMED (13 Dec, oms.stream_amended_fills only): from the start of the step that sent the amend; the request itself is inside it. A lost report is asked about this much later

    def _amend_failed(self, plan: ParentPlan, old: ChildOrder, new: ChildOrder, ts_ns: int, reason: str) -> None:
        self.ledger.record("AMEND_REJECTED", ts_ns, parent_id=plan.parent_id, order_id=old.order_id, replacement_order_id=new.order_id, venue=old.venue, reason=reason,
                           effective_price=str(old.limit_price), requested_price=str(old.amend_to_price))
        old.amend_to_price = None
        if old.state not in TERMINAL_ORDER_STATES:
            turn = self.REFUSED_AMEND_REPORT_TURN_NS if old.venue in self.stream_amended_fills else 0      # 13 Dec: a venue refuses an amend mostly because the quote has just filled: its fill report goes first
            self._watch_order(old, ts_ns + turn, immediate=True, count_unknown=False)      # the old order is queried (it may have filled, or been cancelled, with the report still travelling); no blind second order, no assumption

    def _lineage_guard(self, plan: ParentPlan, order: ChildOrder, ts_ns: int) -> None:
        members = self._lineage_members(plan, order)
        root = self._lineage_of.get(order.order_id)
        total = self._lineage_total(plan, order)
        filled = sum((x.filled_quantity for x in members), Decimal("0"))
        if filled > total:
            self.ledger.record("AMEND_LINEAGE_OVERFILL", ts_ns, parent_id=plan.parent_id, root_order_id=root, quote_quantity=str(total), lineage_filled=str(filled), alarm=True)
        if filled >= total:
            live = [x for x in members if x.state in LIVE_ORDER_STATES and x.state != OrderState.CANCEL_PENDING and x.state != OrderState.CREATED]
            if live:
                self.ledger.record("AMEND_LINEAGE_COMPLETE_CANCEL", ts_ns, parent_id=plan.parent_id, root_order_id=root, cancelled=[x.order_id for x in live])
                for x in live:
                    self.note_cancel_requested(x.order_id, ts_ns)
                self._cancel_working_orders(plan, live, ts_ns)

    def note_cancel_requested(self, order_id: str, ts_ns: int) -> None:
        """Record that a cancel was sent for `order_id` (the same internal CANCEL_REQUESTED update the cancel path records):
        the order reads CANCEL_PENDING, stays live and can still fill until the venue answers."""
        for plan in self._plans_with(order_id):
            for order in plan.children:
                if order.order_id == order_id:
                    self._record_internal_update(
                        plan, order, ExecutionEventType.CANCEL_REQUESTED, ts_ns, f"note:{ts_ns}",
                    )
                    return
        raise KeyError(order_id)

    def ingest_private_stream_update(self, update: CanonicalOrderUpdate) -> ParentPlan:
        if update.source != OrderUpdateSource.PRIVATE_STREAM:
            raise ValueError("private stream update must declare PRIVATE_STREAM source")
        return self.ingest_order_update(update)

    def apply_private_stream_update(self, update: CanonicalOrderUpdate) -> ParentPlan:
        """Owner 23 Nov (private streams, private_stream.py): a venue stream message for one order, with the same follow-up as a venue query's answer (_apply_venue_status, check_order_deadlines):
        the fill priced and booked once per delta, the exposure updated, and the plan finalized when the order has ended. Raises what the reducer raises (the router then owes a query)."""
        plan = self.ingest_private_stream_update(update)
        order = next(x for x in plan.children if x.order_id == update.order_id)
        ts = update.observed_ts_ns
        if order.filled_quantity:
            self._price_fills(order, ts)
            self.ledger.apply_fill(order, ts)
            self._update_exposure_control(ts)
        if order.state in TERMINAL_ORDER_STATES and plan.state != PlanState.CLOSED and order.order_id not in self._report_deadlines:
            self._deferred_close.pop(plan.parent_id, None)
            self._finalize_plan(plan, self._next_execution_ts(ts), self._books)
        return plan

    def owe_venue_query(self, order: ChildOrder, now_ns: int) -> None:
        """Owner 23 Nov (private streams): an immediate venue query for this order (a stream reconnect, or a stream message the router will not apply). Not counted as an unknown-state order."""
        if self.router.question_out(order.order_id):
            self._ask_again.add(order.order_id)
        self._watch_order(order, now_ns, immediate=True, count_unknown=False)

    def ingest_execution_callback(
        self, callback: ExecutionCallback, observed_ts_ns: int
    ) -> ParentPlan:
        update = CanonicalOrderUpdate.from_callback(callback, observed_ts_ns)
        if callback.venue in self.stream_amended_fills:                        # 13 Dec: as in _apply_venue_status
            root = ((callback.native or {}).get("response") or {}).get("venue_cumulative_filled_quantity")
            plan = self.plans.get(callback.parent_order_id)
            order = next((x for x in plan.children if x.order_id == callback.order_id), None) if root is not None and plan is not None else None
            if order is not None:
                cumulative, average = self.lineage_fill(plan, order, Decimal(str(root)), callback.average_price)
                update = replace(update, cumulative_filled_quantity=cumulative, average_price=average)
        return self.ingest_order_update(update)

    def mark_order_timed_out(
        self, parent_id: str, order_id: str, now_ns: int, reason: str = "order timeout"
    ) -> ParentPlan:
        plan = self.plans[parent_id]
        order = next(x for x in plan.children if x.order_id == order_id)
        result = self.ingest_order_update(CanonicalOrderUpdate(
            update_id=stable_id("timeout", parent_id, order_id, now_ns),
            source=OrderUpdateSource.TIMER,
            parent_order_id=parent_id, order_id=order_id, venue=order.venue,
            instrument_id=order.instrument_id, state=ExecutionEventType.TIMED_OUT,
            event_ts_ns=now_ns, observed_ts_ns=now_ns, reason=reason,
        ))
        if result.state == PlanState.TIMED_OUT and parent_id not in self._quote_plans:
            # N2 (owner 20 Nov): the arb's timeout rule (a timed-out leg of a hedged package starts the hedge / unwind policy) never applies to a pairing-none quote: it has no hedge leg; its timeout is
            # followed by the owed venue query, whose answer decides (live at the old price, live at the new price, or ended)
            self._transition(
                result, PlanState.HEDGE_UNWIND, now_ns,
                "timeout activates deterministic hedge/unwind policy",
            )
        return result

    def _new_risk_hold(self, plan: ParentPlan, opportunity: Opportunity, now: int) -> ParentPlan | None:
        """The holds on new risk, ONE place for an arb package and a market-making quote (execute, execute_quote): a restart not yet reconciled, an open residual breach, an unknown hedge, an unwind-exhausted
        alarm. Returns the plan closed REJECTED when one holds, None when new risk may be admitted. Records exactly what execute recorded before the move."""
        parent_id = plan.parent_id
        journal = self.journal_hold(now, closing=parent_id in self._close_pair_plans)
        if journal is not None:                                            # 18 Dec: an order could not be sent anyway; 23 Dec: or the journal's volume is nearly full
            self.ledger.record("NEW_RISK_HELD_JOURNAL", now, parent_id=parent_id, opportunity_id=opportunity.opportunity_id, reason=self._journal_down["error"] if self._journal_down is not None else journal)
            return self._close_without_exposure(plan, now, PlanState.REJECTED, journal)
        if self.restart_reconcile_gate and (self._restart_unreconciled or self._restart_account_problems):
            self.ledger.record(
                "NEW_RISK_HELD_RESTART_RECONCILIATION", now,
                parent_id=parent_id, opportunity_id=opportunity.opportunity_id, unreconciled_parent_ids=sorted(self._restart_unreconciled),
                account_problems=sorted(self._restart_account_problems),
            )
            return self._close_without_exposure(plan, now, PlanState.REJECTED, "restart_reconciliation_pending")
        if self.residual_policy.hold_new_risk_on_breach and (self._residual_breach_since or self._parent_residual_breach):
            self.realism_counters["new_risk_held_residual_breach"] += 1
            self.ledger.record(
                "NEW_RISK_HELD_RESIDUAL_BREACH", now,
                parent_id=parent_id, opportunity_id=opportunity.opportunity_id,
                breached_parent_ids=sorted(self._residual_breach_since),
                **({"breached_parent_orders": sorted(self._parent_residual_breach)} if self._parent_residual_breach else {}),
            )
            return self._close_without_exposure(
                plan, now, PlanState.REJECTED, "residual_breach_hold"
            )
        unknown_chains = sorted(c.chain_id for pid in self._live_chain_plans() for c in self.hedge_chains[pid].values() if c.state in (HedgeState.UNKNOWN, HedgeState.ESCALATED))
        if unknown_chains:
            # unknown block (the backtester's count_unknown_exposure): while a hedge is UNKNOWN (or escalated and waiting on one), the exposure it may or may not have closed is of
            # unknown size, so no new package is admitted until the venue has answered
            self.realism_counters["new_risk_held_hedge_unknown"] = self.realism_counters.get("new_risk_held_hedge_unknown", 0) + 1
            self.ledger.record("NEW_RISK_HELD_HEDGE_UNKNOWN", now, parent_id=parent_id, opportunity_id=opportunity.opportunity_id, chain_ids=unknown_chains)
            return self._close_without_exposure(plan, now, PlanState.REJECTED, "hedge_unknown_block")
        if self.unwind_exhausted_alarms:
            self.realism_counters["new_risk_held_unwind_exhausted"] = self.realism_counters.get("new_risk_held_unwind_exhausted", 0) + 1
            self.ledger.record(
                "NEW_RISK_HELD_UNWIND_EXHAUSTED", now,
                parent_id=parent_id, opportunity_id=opportunity.opportunity_id,
                alarmed_parent_ids=sorted(self.unwind_exhausted_alarms),
            )
            return self._close_without_exposure(
                plan, now, PlanState.REJECTED, "unwind_exhausted_alarm"
            )
        if self.residual_policy.lot_residual_alarm_blocks and self.lot_residual_alarm is not None:     # P10 fix 6 (owner 3 Dec, OFF): the alarm holds, and clears with the residual
            lot = Decimal(str(self.lot_residual_alarm.get("lot") or "0"))
            carried = abs(self.carried_residual_base())
            if lot > 0 and carried < lot:
                self.ledger.record("HEDGE_LOT_RESIDUAL_ALARM_CLEARED", now, venue=self.lot_residual_alarm.get("venue"), total_residual_base=str(carried), lot=str(lot),
                                   raised_ts_ns=self.lot_residual_alarm.get("ts_ns"))
                self.lot_residual_alarm = None
            else:
                self.ledger.record("NEW_RISK_HELD_LOT_RESIDUAL", now, parent_id=parent_id, opportunity_id=opportunity.opportunity_id, total_residual_base=str(carried), lot=str(lot))
                return self._close_without_exposure(plan, now, PlanState.REJECTED, "lot_residual_alarm")
        return None

    def execute(
        self,
        opportunity: Opportunity,
        books: dict[tuple[str, str], OrderBook],
        dispatch_ts_ns: int | None = None,
        maker_venue: str | None = None,
        *,
        quote_side: Side | None = None,
        exit_cap: Decimal | None = None,
        close_pair: bool = False,
        primary_ioc_cap: Decimal | None = None,
        one_leg: bool = False,
    ) -> ParentPlan:
        """Admit and dispatch one arb package. `quote_side` (owner 13 Nov, CR-MQ part 2; only through `execute_quote`) makes it a market-making QUOTE: one post-only GTC child on that side, no hedge spec, no
        eligibility alignment (there is one venue), one-leg risk reservation. None (every arb package) is the unchanged path.
        `primary_ioc_cap` (owner 5 Dec D4, SOR parent slice behind schedule; fill-triggered only): the primary leg is a taker LIMIT IOC at this cap instead of a resting post-only order. Its hedge is the
        unchanged fill-triggered hedge (registered on the same order, opened on any fill of it); an IOC that ends unfilled is terminal and the plan settles. None = the unchanged path."""
        # 11 Dec (owner: "One-leg parent orders"; sor.parent.one_leg, absent = off): `one_leg` with `quote_side` = a child of a ONE-LEG parent: the quote path's one child, no hedge spec, no hedge and no
        # unwind (its fills are the parent's position, as a quote's are inventory), allowed under the arb pairing for this child only; with `primary_ioc_cap` the child is a PRIMARY taker IOC at the
        # parent's cap (behind schedule), never reduce-only. Absent (every other call): unchanged.
        if one_leg and (quote_side is None or exit_cap is not None or close_pair):
            raise ValueError("one_leg is a one-leg parent's child: a side, no exit cap, no closing pair")
        if primary_ioc_cap is not None and ((quote_side is not None and not one_leg) or close_pair or self.dispatch_policy != DispatchPolicy.FILL_TRIGGERED):
            raise ValueError("primary_ioc_cap is for a fill-triggered arb package only (never a quote, an exit or a closing pair)")
        pairing = None
        if self.observer is not None:
            pairing = self.observer.pairing()
        if one_leg and pairing == "none":
            raise ValueError("a one-leg parent's child is sent under the arb pairing only (pairing none quotes have their own inventory cap)")
        if not one_leg and (pairing == "none") != (quote_side is not None):  # a quote runs only under pairing none, an arb package never does: one OMS is one or the other
            raise ValueError("a market-making quote needs the execution layer with pairing none, and an arb package is never sent under pairing none")
        self._books.update(books)
        parent_id = stable_id("parent", opportunity.opportunity_id)
        if parent_id in self.plans:
            return self.plans[parent_id]
        if self.order_owner_guard is not None:
            self.order_owner_guard()
        if self.new_risk_guard is not None:
            self.new_risk_guard()
        close_alloc = None
        if close_pair and self.close_reservation and quote_side is None and maker_venue in (opportunity.buy_venue, opportunity.sell_venue):
            # F05: the closing quantity is capped at what the pairs can close, and reserved on them, before anything is built
            close_side = Side.BUY if maker_venue == opportunity.buy_venue else Side.SELL
            hedge_venue = opportunity.sell_venue if close_side == Side.BUY else opportunity.buy_venue
            requested = opportunity.quantity
            close_alloc, close_caps = self._close_allocate(maker_venue, hedge_venue, opportunity.instrument_id, close_side, requested)
            total = sum((q for _, q in close_alloc), Decimal("0"))
            if Decimal("0") < total < requested:
                opportunity = replace(opportunity, quantity=self.instruments.round_quantity(maker_venue, opportunity.instrument_id, total, opportunity.observed_ts_ns))
                close_alloc = self._trim_alloc(close_alloc, opportunity.quantity)
        children = [
            ChildOrder(
                order_id=stable_id("child", parent_id, opportunity.buy_venue, "BUY"),
                parent_id=parent_id,
                opportunity_id=opportunity.opportunity_id,
                venue=opportunity.buy_venue,
                instrument_id=opportunity.instrument_id,
                side=Side.BUY,
                quantity=opportunity.quantity,
                limit_price=opportunity.buy_price,
            ),
            ChildOrder(
                order_id=stable_id("child", parent_id, opportunity.sell_venue, "SELL"),
                parent_id=parent_id,
                opportunity_id=opportunity.opportunity_id,
                venue=opportunity.sell_venue,
                instrument_id=opportunity.instrument_id,
                side=Side.SELL,
                quantity=opportunity.quantity,
                limit_price=opportunity.sell_price,
            ),
        ]
        fill_triggered = self.dispatch_policy == DispatchPolicy.FILL_TRIGGERED and quote_side is None
        hedge_proto = None
        if quote_side is not None:
            children = [c for c in children if c.side == quote_side]
            if one_leg and primary_ioc_cap is not None:                      # 11 Dec: a one-leg parent's child behind schedule: a taker IOC at the parent's cap
                children[0].post_only, children[0].time_in_force, children[0].limit_price = False, "IOC", primary_ioc_cap
            elif exit_cap is None:
                children[0].post_only, children[0].time_in_force = True, "GTC"
            else:                                                            # an exit IOC for inventory (CR-MQ part 3): a reduce-only UNWIND child, IOC, priced at the strategy's cap (its worst price)
                children[0].order_role, children[0].reduce_only, children[0].time_in_force, children[0].post_only = "UNWIND", True, "IOC", False
            plan = ParentPlan(parent_id, opportunity, children)
            self._quote_plans.add(parent_id)
            if one_leg:
                self._one_leg_plans.add(parent_id)
        elif fill_triggered:
            if close_pair and maker_venue is None:
                raise ValueError("close_pair needs a maker venue")
            if maker_venue not in (opportunity.buy_venue, opportunity.sell_venue):
                raise ValueError("FILL_TRIGGERED needs maker_venue to be one of the opportunity's venues")
            maker_child = next(c for c in children if c.venue == maker_venue)
            hedge_proto = next(c for c in children if c is not maker_child)
            maker_child.post_only, maker_child.time_in_force = True, "GTC"       # a resting post-only order: priced as maker, and a quiet GTC order is resting, not unknown
            if primary_ioc_cap is not None:                                      # D4: a slice behind schedule takes at the parent's price cap; the hedge below follows its fills as after a maker fill
                maker_child.post_only, maker_child.time_in_force, maker_child.limit_price = False, "IOC", primary_ioc_cap
            if close_pair:                                                       # Order 3 B: a CLOSING quote: reduce-only on the venue, and its hedge will be reduce-only too
                maker_child.reduce_only = True
                self._close_pair_plans.add(parent_id)
            plan = ParentPlan(parent_id, opportunity, [maker_child])
        else:
            plan = ParentPlan(parent_id, opportunity, children)
        self.plans[parent_id] = plan
        now = opportunity.observed_ts_ns
        self._transition(plan, PlanState.CREATED, now, event_type="PLAN_CREATED")
        if close_alloc is not None:
            reserved_total = sum((q for _, q in close_alloc), Decimal("0"))
            if reserved_total <= 0:
                self.close_stats["nothing_closable"] += 1
                self.ledger.record("CLOSE_NOTHING_CLOSABLE", now, parent_id=parent_id, venue=maker_venue, requested=str(requested), **close_caps)
                return self._close_without_exposure(plan, now, PlanState.REJECTED, "close_nothing_closable")
            self._close_alloc[parent_id] = [[pid, q] for pid, q in close_alloc]
            self._pair_touch(parent_id)
            self.close_stats["reserved"] += 1
            if reserved_total < requested:
                self.close_stats["capped"] += 1
            maker_child = plan.children[0]
            maker_child.reduce_only = self._reduces_position(maker_child.venue, maker_child.instrument_id, maker_child.side, maker_child.quantity)      # (b): by the venue position, not by the role
            self._count_reduce_only(maker_child.reduce_only)
            self.ledger.record("CLOSE_RESERVED", now, parent_id=parent_id, maker_venue=maker_venue, requested=str(requested), reserved=str(reserved_total), capped=reserved_total < requested,
                               allocations=[[pid, str(q)] for pid, q in close_alloc], maker_reduce_only=maker_child.reduce_only, **close_caps)
            self._persist(plan, now, "CLOSE_RESERVED", allocations=[[pid, str(q)] for pid, q in close_alloc])
        if parent_id in self._close_pair_plans:
            maker_child = plan.children[0]
            self.realism_counters["close_pair_quotes"] = self.realism_counters.get("close_pair_quotes", 0) + 1
            self.ledger.record("CLOSE_PAIR_QUOTE", now, parent_id=parent_id, order_id=maker_child.order_id, venue=maker_child.venue, side=maker_child.side.value, quantity=str(maker_child.quantity),
                               limit_price=str(maker_child.limit_price), position_before=str(self.ledger.positions.get((maker_child.venue, maker_child.instrument_id), Decimal("0"))))
        if quote_side is not None:
            self._persist(plan, now, "QUOTE_PLAN", side=quote_side.value, **({"one_leg": True} if one_leg else {}))         # the marker survives a restart (_recover_hedge_state rebuilds it)
        held = self._new_risk_hold(plan, opportunity, now) if exit_cap is None else None      # an exit reduces risk: no hold on new risk applies to it
        if held is not None:
            return held
        if self.eligibility_policy is not None and quote_side is None:      # a quote has one venue: the two-book alignment of a package does not apply (the book gate still blocks quoting on an invalid book)
            hidden = self.hidden_venues() if self.hidden_venues is not None else ()        # three-venue replay (owner 3 Dec): under book_gate_rule valid_pair the re-check leaves out the books the strategy did not see
            decision = self.eligibility_policy.evaluate(books, now, **({"exclude": tuple(hidden)} if hidden else {}))
            current_sources = (
                books[(opportunity.buy_venue, opportunity.instrument_id)].last_event_id or "",
                books[(opportunity.sell_venue, opportunity.instrument_id)].last_event_id or "",
            )
            route_reasons = list(decision.reasons)
            if current_sources != opportunity.source_event_ids:
                route_reasons.append("source_market_state_changed")
            if opportunity.eligibility_fingerprint != decision.fingerprint:
                route_reasons.append("eligibility_fingerprint_changed")
            self.ledger.record(
                "ROUTE_ELIGIBILITY",
                now,
                opportunity_id=opportunity.opportunity_id,
                eligible=not route_reasons,
                fingerprint=decision.fingerprint,
                reasons=route_reasons,
                source_event_ids=current_sources,
            )
            if route_reasons:
                self.alignment_rejections += 1
                return self._close_without_exposure(
                    plan, now, PlanState.REJECTED, ";".join(route_reasons)
                )
        pretrade = self.risk.validate_pretrade(
            opportunity=opportunity,
            orders=tuple(children),
            books=books,
            instruments=self.instruments,
            route_status=self.router.route_status,
            now_ns=now,
            plans=self.plans,
            ledger=self.ledger,
        )
        self.ledger.record(
            "PRE_TRADE_VALIDATION", now,
            parent_id=plan.parent_id,
            opportunity_id=opportunity.opportunity_id,
            decision=pretrade.decision.value,
            validation=pretrade.to_dict(),
        )
        self._persist(
            plan, now, "PRE_TRADE_VALIDATION",
            decision=pretrade.decision.value,
            validation=pretrade.to_dict(),
        )
        if pretrade.decision == PreTradeDecision.REJECTED:
            reason = ";".join(dict.fromkeys(
                check.code for check in pretrade.failures
            ))
            self.ledger.record(
                "PRE_TRADE_REJECTED", now,
                parent_id=plan.parent_id,
                opportunity_id=opportunity.opportunity_id,
                validation_id=pretrade.validation_id,
                failure_codes=[check.code for check in pretrade.failures],
                dispatched_children=0,
            )
            return self._close_without_exposure(
                plan, now, PlanState.REJECTED, reason
            )
        if self.observer is not None:
            refusal = self.observer.admit(plan, now / 1e9)         # E0 step (c), gate 1 of 2: the layer's base ceiling, checked before anything is reserved or written
            if refusal:
                self.ledger.record(
                    "LAYER_RISK_REFUSED", now, parent_id=parent_id, opportunity_id=opportunity.opportunity_id,
                    reason=refusal, dispatched_children=0,
                )
                return self._close_without_exposure(plan, now, PlanState.REJECTED, refusal)
        try:
            for order in children:
                self.instruments.validate_order(order, now)
            self.risk.carried_residual_base = self.carried_residual_base()
            reserved = self.risk.reserve(opportunity, None if quote_side is None else quote_side.value.lower())
        except ValueError as exc:
            self.ledger.record(
                "PACKAGE_RISK_REJECTED",
                now,
                parent_id=parent_id,
                opportunity_id=opportunity.opportunity_id,
                reason=str(exc),
                dispatched_children=0,
            )
            return self._close_without_exposure(
                plan, now, PlanState.REJECTED, str(exc)
            )
        self.ledger.record(
            "PACKAGE_RISK_RESERVED",
            now,
            parent_id=parent_id,
            opportunity_id=opportunity.opportunity_id,
            reservation=reserved.to_dict(),
        )
        self._persist(
            plan,
            now,
            "PACKAGE_RISK_RESERVED",
            reservation=reserved.to_dict(),
        )
        self._transition(plan, PlanState.RISK_RESERVED, now)
        if self.observer is not None:
            late_refusal = self.observer.plan_opened(plan, now / 1e9)
            if late_refusal:                                         # gate 2 reserved, then the layer refused: roll back, the plan closes REJECTED and _release_and_close returns the OMS reservation
                self.ledger.record(
                    "LAYER_RISK_REFUSED", now, parent_id=parent_id, opportunity_id=opportunity.opportunity_id,
                    reason=late_refusal, dispatched_children=0, after_reserve=True,
                )
                return self._close_without_exposure(plan, now, PlanState.REJECTED, late_refusal)
        self._transition(
            plan, PlanState.DISPATCHED, now, event_type="DISPATCH_INTENT"
        )
        dispatch_base = now if dispatch_ts_ns is None else max(now, dispatch_ts_ns)
        package_dispatch_ts = self._next_execution_ts(dispatch_base)
        package_throttled = False
        self.ledger.record(
            "PACKAGE_DISPATCH_STARTED",
            package_dispatch_ts,
            parent_id=parent_id,
            policy=self.dispatch_policy.value,
            child_count=len(children),
        )
        self._persist(
            plan,
            package_dispatch_ts,
            "PACKAGE_DISPATCH_STARTED",
            policy=self.dispatch_policy.value,
            child_count=len(children),
        )
        if fill_triggered:
            self._hedge_register(plan, hedge_proto, plan.children[0], opportunity, package_dispatch_ts)
        for leg_index, order in enumerate(list(plan.children)):
            if self._dispatch_leg(plan, order, leg_index, opportunity, books, dispatch_base, now, maker_leg=(fill_triggered and primary_ioc_cap is None) or (quote_side is not None and exit_cap is None and primary_ioc_cap is None)):
                package_throttled = True

        package_completed_ts = self._next_execution_ts(now)
        self.ledger.record(
            "PACKAGE_DISPATCH_COMPLETED",
            package_completed_ts,
            parent_id=parent_id,
            policy=self.dispatch_policy.value,
            child_count=len(children),
        )
        self._persist(
            plan,
            package_completed_ts,
            "PACKAGE_DISPATCH_COMPLETED",
            policy=self.dispatch_policy.value,
            child_count=len(children),
        )

        if package_throttled:
            self.ledger.record(
                "PACKAGE_DISPATCH_THROTTLED", package_completed_ts,
                parent_id=parent_id,
                pending_rate_limits=self.router.rate_limit_snapshot(),
            )
            self._persist(
                plan, package_completed_ts, "PACKAGE_DISPATCH_THROTTLED",
                pending_rate_limits=self.router.rate_limit_snapshot(),
            )
            return plan

        if fill_triggered:
            self._fill_triggered_settle(plan, self._hedge_specs[parent_id], package_completed_ts)
            return plan
        if quote_side is not None:
            return plan                              # the quote rests; it closes through _finalize_quote when its order has ended
        return self._finalize_plan(plan, package_completed_ts, books)

    def execute_quote(
        self, *, quote_id: str, strategy_id: str, instrument_id: str, venue: str, side: Side, price: Decimal, quantity: Decimal,
        books: dict[tuple[str, str], OrderBook], observed_ts_ns: int, dispatch_ts_ns: int | None = None,
    ) -> ParentPlan:
        """A market-making quote (owner 13 Nov, CR-MQ part 2): ONE post-only GTC child through the existing plan model, with no hedge spec, no hedge and no unwind. It needs the execution layer
        with execution.pairing none (the per-pair inventory cap is its admission gate beside the notional / margin reservation; an arb profile can never have that pairing). Fills book to inventory once;
        the quote is amended through request_amend (REPLACE, AMEND_PENDING) and cancelled like any resting order; the plan closes when its order has ended. The Opportunity the plan carries is the
        quote's record (one venue, the quote's price on both sides, edge fields zero: no edge is computed for a quote)."""
        book = books.get((venue, instrument_id))
        source = (book.last_event_id or "") if book is not None else ""
        opportunity = Opportunity(
            opportunity_id=quote_id, strategy_id=strategy_id, instrument_id=instrument_id, observed_ts_ns=observed_ts_ns, buy_venue=venue, sell_venue=venue,
            buy_price=price, sell_price=price, quantity=quantity, gross_edge_bps=Decimal("0"), estimated_net_edge_bps=Decimal("0"), source_event_ids=(source, source),
        )
        return self.execute(opportunity, books, dispatch_ts_ns, None, quote_side=side)

    def execute_exit(
        self, *, exit_id: str, strategy_id: str, instrument_id: str, venue: str, side: Side, cap_price: Decimal, quantity: Decimal,
        books: dict[tuple[str, str], OrderBook], observed_ts_ns: int, dispatch_ts_ns: int | None = None,
    ) -> ParentPlan:
        """An exit IOC for market-making inventory (owner 13 Nov, CR-MQ part 3): one reduce-only UNWIND child, IOC, limited at `cap_price` (the strategy's cap is the worst price, MARKET_BANDED in the layer's
        vocabulary), through the same plan model and the same pairing-none layer as a quote. It reduces risk, so no hold on new risk applies, and the plan counts as a quote-book plan (its fills are inventory moves,
        never an arb residual)."""
        book = books.get((venue, instrument_id))
        source = (book.last_event_id or "") if book is not None else ""
        opportunity = Opportunity(
            opportunity_id=exit_id, strategy_id=strategy_id, instrument_id=instrument_id, observed_ts_ns=observed_ts_ns, buy_venue=venue, sell_venue=venue,
            buy_price=cap_price, sell_price=cap_price, quantity=quantity, gross_edge_bps=Decimal("0"), estimated_net_edge_bps=Decimal("0"), source_event_ids=(source, source),
        )
        return self.execute(opportunity, books, dispatch_ts_ns, None, quote_side=side, exit_cap=cap_price)

    def _dispatch_leg(
        self, plan: ParentPlan, order: ChildOrder, leg_index: int, opportunity: Opportunity,
        books: dict[tuple[str, str], OrderBook], dispatch_base: int, now: int, *, maker_leg: bool = False,
    ) -> bool:
        """Persist, route and book the callbacks of one child (the body of the package loop in execute, shared with the FILL_TRIGGERED hedge child).
        Returns True when the venue throttled, delayed or left the order in flight. A maker leg is a post-only GTC limit; every other leg is a taker IOC limit."""
        parent_id = plan.parent_id
        package_throttled = False
        dispatch_started_ts = self._next_execution_ts(dispatch_base)
        venue = order.venue
        if self.observer is not None:
            venue = self.observer.route_venue(plan, order, maker_leg, dispatch_started_ts / 1e9)        # E0 step (d): the layer decides the venue; the router below only executes it
            if venue.startswith("REFUSED:ROUTE_HEDGE_MISMATCH"):           # K3B phase 2 step 5 (owner 2 Dec: refuse and alarm): whatever the route mode; never re-routed, never sent
                mapped = venue.split(":", 2)[2] if venue.count(":") >= 2 else ""
                self.ledger.record("ROUTE_HEDGE_MISMATCH", dispatch_started_ts, parent_id=parent_id, order_id=order.order_id, order_venue=order.venue, mapped_hedge_venue=mapped,
                                   **self.alert_context(dispatch_started_ts))
                self.ingest_order_update(CanonicalOrderUpdate(
                    update_id=stable_id("route-hedge-mismatch", order.order_id), source=OrderUpdateSource.INTERNAL, parent_order_id=parent_id, order_id=order.order_id,
                    venue=order.venue, instrument_id=order.instrument_id, state=ExecutionEventType.REJECTED, event_ts_ns=dispatch_started_ts,
                    observed_ts_ns=dispatch_started_ts, reason=f"route_hedge_mismatch:{mapped}"))
                return False
            if venue != order.venue and self.route_mode == "enforce":
                self.ledger.record("ROUTE_DECISION_MISMATCH", dispatch_started_ts, parent_id=parent_id, order_id=order.order_id, order_venue=order.venue, decided_venue=venue)
                self.ingest_order_update(CanonicalOrderUpdate(
                    update_id=stable_id("route-mismatch", order.order_id), source=OrderUpdateSource.INTERNAL, parent_order_id=parent_id, order_id=order.order_id,
                    venue=order.venue, instrument_id=order.instrument_id, state=ExecutionEventType.REJECTED, event_ts_ns=dispatch_started_ts,
                    observed_ts_ns=dispatch_started_ts, reason=f"layer_route_mismatch:{venue}"))
                return False
            venue = order.venue          # count mode: the order keeps its own venue (and the mismatch is counted); enforce already returned
        self.ledger.record(
            "CHILD_DISPATCH_STARTED",
            dispatch_started_ts,
            parent_id=parent_id,
            order_id=order.order_id,
            venue=order.venue,
            leg_index=leg_index,
            policy=self.dispatch_policy.value,
        )
        self._persist(
            plan,
            dispatch_started_ts,
            "CHILD_DISPATCH_STARTED",
            order_id=order.order_id,
            venue=order.venue,
            leg_index=leg_index,
        )
        self._recompute_plan_economics(plan, dispatch_started_ts)
        risk_reducing = self._order_reduces_residual(plan, order) or (order.order_role == "UNWIND" and plan.parent_id in self._quote_plans)      # a quote-book exit IOC reduces inventory: allowed under a stop
        purpose = self.purpose_of(plan, order) if self.purpose_of is not None else ""
        if not purpose and self.residual_policy.order_purpose:
            # Build instructions of 7 Dec, Step 1c: the purpose of an order no parent order made, from its kind. The request's tier is read from its purpose (ExecutionRouter._request_tier), so the
            # label follows the flags that give the tier today (reduce-only or risk-reducing at routing): where kind and flags disagree the flags win, and no order changes tier.
            purpose = ("emergency" if opportunity.strategy_id == self.FLATTEN_STRATEGY_ID else {"HEDGE": "hedge", "UNWIND": "residual"}.get(str(order.order_role).upper())
                       or ("exit" if parent_id in self._close_pair_plans else "entry"))
            if PURPOSE_REDUCES_RISK[purpose] != bool(risk_reducing or order.reduce_only):
                purpose = "residual" if (risk_reducing or order.reduce_only) else "entry"
        risk_class = self._order_risk_class(opportunity, risk_reducing or order.reduce_only) if self.residual_policy.order_identity else ""
        if risk_class and not maker_leg and not self._self_cross_check(plan, order, venue, order.side, order.limit_price, risk_class, dispatch_started_ts):
            self.ingest_order_update(CanonicalOrderUpdate(                  # plan gap row 3 (10 Dec): a risk-increasing taker that would trade with our own resting order is not sent
                update_id=stable_id("self-cross-refused", order.order_id), source=OrderUpdateSource.INTERNAL, parent_order_id=parent_id, order_id=order.order_id,
                venue=order.venue, instrument_id=order.instrument_id, state=ExecutionEventType.REJECTED, event_ts_ns=dispatch_started_ts,
                observed_ts_ns=dispatch_started_ts, reason="self_cross_refused"))
            return False
        instruction = RoutingInstruction(
            strategy_id=opportunity.strategy_id,
            eligible_venues=(venue,),
            route_priority=(venue,),
            order_id=order.order_id,
            parent_opportunity_id=order.opportunity_id,
            parent_order_id=order.parent_id,
            instrument_id=order.instrument_id,
            side=order.side,
            price=order.limit_price,
            quantity=order.quantity,
            order_type=OrderType.LIMIT,
            time_in_force=TimeInForce.GTC if maker_leg else TimeInForce.IOC,
            maker_taker_intent=MakerTakerIntent.MAKER if maker_leg else MakerTakerIntent.TAKER,
            post_only=maker_leg,
            reduce_only=order.reduce_only,
            created_ts_ns=dispatch_started_ts,
            idempotency_key=stable_id("submit", order.order_id),
            risk_reducing=risk_reducing,
            purpose=purpose,
            risk_class=risk_class,
        )
        hold = None if self._save_held() else "journal_save_failed"   # outside the try: a save that fails is not a send that may have happened. 18 Dec: ended as never sent; a hedge is tried again (HELD until it can be)
        if (hold is None and order.order_role == "PRIMARY" and not (risk_reducing or order.reduce_only or opportunity.strategy_id == self.FLATTEN_STRATEGY_ID)
                and not any(o is not order and (o.filled_quantity or o.state in LIVE_ORDER_STATES - {OrderState.CREATED}) for o in plan.children)):
            hold = self.journal_hold(now, closing=parent_id in self._close_pair_plans)       # 1 Jan (F17): asked again after the entry's own rows: one of them may be the write that failed
        if hold is not None:
            self.ingest_order_update(CanonicalOrderUpdate(
                update_id=stable_id("journal-save-failed", order.order_id), source=OrderUpdateSource.INTERNAL, parent_order_id=parent_id, order_id=order.order_id,
                venue=order.venue, instrument_id=order.instrument_id, state=ExecutionEventType.REJECTED, event_ts_ns=dispatch_started_ts,
                observed_ts_ns=dispatch_started_ts, reason=f"{hold}: not sent"))
            return False
        try:
            routing = self.route_strategy_order(instruction, books)
        except Exception as exc:
            # The adapter raised after the order may already have been handed to the venue, so the order is
            # neither accepted nor rejected as far as we know. Keep the reservation, never resend, and put the
            # order under the normal report-deadline recovery (venue query -> time out -> kill switch).
            self._note_ambiguous_dispatch(plan, order, instruction.idempotency_key, "SUBMIT", exc, dispatch_started_ts)
            raise
        if self.residual_policy.hedge_records_after_send and order.order_role == "HEDGE":          # 31 Dec: the hedge has been handed over and nothing it led to is booked yet
            self.router.wait_for_worker(order.order_id)
            self._write_after_send()
        if routing.selected_venue is not None and routing.selected_venue != venue:       # E0 step (d) condition 2: the router never sends anywhere but the layer's decision
            self.ledger.record("ROUTE_VENUE_MISMATCH", dispatch_started_ts, parent_id=parent_id, order_id=order.order_id, decided_venue=venue, routed_venue=routing.selected_venue)
            raise RuntimeError(f"the router selected {routing.selected_venue} but the layer decided {venue}")
        if risk_reducing:
            self._record_legging_control_override(
                plan, order, routing, dispatch_started_ts,
                global_stop_override=self.risk.kill_switch,
            )
        if routing.request is not None:
            self._record_order_action(
                plan, order, routing.request, "SUBMIT",
                (
                    routing.throttle_action.value
                    if routing.throttle_action in {
                        ThrottleAction.QUEUE, ThrottleAction.DELAY
                    } else "DISPATCHED"
                ),
                dispatch_started_ts,
            )
        if routing.throttle_action == ThrottleAction.IN_FLIGHT:
            package_throttled = True
            self.ledger.record(
                "CHILD_DISPATCH_IN_FLIGHT", dispatch_started_ts,
                parent_id=parent_id, order_id=order.order_id,
                venue=order.venue, leg_index=leg_index,
                arrival_ts_ns=routing.release_ts_ns,
            )
        if routing.throttle_action in {
            ThrottleAction.QUEUE, ThrottleAction.DELAY
        }:
            package_throttled = True
            throttle_payload = {
                "parent_id": parent_id, "order_id": order.order_id,
                "venue": order.venue, "leg_index": leg_index,
                "action": routing.throttle_action.value,
                "release_ts_ns": routing.release_ts_ns,
                "rate_limit": self.router.rate_limit_snapshot(),
            }
            self.ledger.record(
                "CHILD_DISPATCH_THROTTLED", dispatch_started_ts,
                **throttle_payload,
            )
            self._persist(
                plan, dispatch_started_ts, "CHILD_DISPATCH_THROTTLED",
                **throttle_payload,
            )
        callback_timestamps = []
        for callback_index, callback in enumerate(routing.callbacks):
            callback_ts = self._next_execution_ts(now)
            callback_timestamps.append(callback_ts)
            callback_payload = {
                "parent_id": parent_id,
                "order_id": order.order_id,
                "venue": order.venue,
                "leg_index": leg_index,
                "callback_index": callback_index,
                "callback_id": callback.callback_id,
                "callback_type": callback.event_type.value,
                "adapter_event_ts_ns": callback.event_ts_ns,
                "local_callback_ts_ns": callback_ts,
            }
            self.ledger.record(
                "CHILD_CALLBACK_OBSERVED", callback_ts, **callback_payload
            )
            self._persist(
                plan, callback_ts, "CHILD_CALLBACK_OBSERVED", **callback_payload
            )
            self.ingest_execution_callback(callback, callback_ts)
        dispatch_completed_ts = self._next_execution_ts(now)
        if routing.selected_venue is None:
            rejection_reason = ";".join(
                reason for check in routing.checks for reason in check.reasons
            ) or "no eligible route"
            # E0 step (d) condition 1: a failed route check goes back to the layer, never to another venue
            if self.observer is not None:
                self.observer.route_rejected(plan, order, rejection_reason, dispatch_completed_ts / 1e9)
            self.ingest_order_update(CanonicalOrderUpdate(
                update_id=stable_id("route-rejection", order.order_id),
                source=OrderUpdateSource.INTERNAL,
                parent_order_id=parent_id, order_id=order.order_id,
                venue=order.venue, instrument_id=order.instrument_id,
                state=ExecutionEventType.REJECTED,
                event_ts_ns=dispatch_completed_ts,
                observed_ts_ns=dispatch_completed_ts,
                reason=rejection_reason,
            ))
        measurement = ChildDispatchMeasurement(
            parent_order_id=parent_id,
            order_id=order.order_id,
            venue=order.venue,
            leg_index=leg_index,
            dispatch_started_ts_ns=dispatch_started_ts,
            dispatch_completed_ts_ns=dispatch_completed_ts,
            dispatch_duration_ns=dispatch_completed_ts - dispatch_started_ts,
            callback_count=len(callback_timestamps),
            first_callback_observed_ts_ns=(
                callback_timestamps[0] if callback_timestamps else None
            ),
            last_callback_observed_ts_ns=(
                callback_timestamps[-1] if callback_timestamps else None
            ),
        )
        self.dispatch_measurements.append(measurement)
        self.ledger.record(
            "CHILD_DISPATCH_COMPLETED",
            dispatch_completed_ts,
            **measurement.to_dict(),
        )
        self._persist(
            plan,
            dispatch_completed_ts,
            "CHILD_DISPATCH_COMPLETED",
            measurement=measurement.to_dict(),
            order_state=order.state.value,
            filled_quantity=order.filled_quantity,
        )
        if order.filled_quantity:
            self._price_fills(order, dispatch_completed_ts)
            fill_ts = callback_timestamps[-1] if callback_timestamps else dispatch_completed_ts
            self.ledger.apply_fill(order, fill_ts)
            self._update_exposure_control(fill_ts)
        self._assess_legging_risk(plan, dispatch_completed_ts, books)
        return package_throttled

    # ------------------------------------------------------------------------------------------------------------------
    # FILL_TRIGGERED (Phase C, matrix 4B): the hedge of a maker fill. The rules live here; a simulated or live venue only produces the events.
    #  * the package (maker + hedge, worst case) is reserved atomically at execute(); the hedge child does not exist until a maker fill
    #  * every maker fill delta opens its OWN hedge chain (one hedge intent per fill, as the backtester does; one live child per chain); the reservation bounds the
    #    sum at the maker size. A second partial fill while a hedge is in flight is NOT queued or netted: it is hedged by its own chain.
    #  * the hedge child id is the idempotent client order id (stable_id of parent, chain and attempt); it is recorded before the send (OMS03)
    #  * a hedge dispatched on a book that is not VALID, or missing or stale, is HELD (the chain waits in HEDGE_PENDING, re-checked on every timer and book update)
    #    until the book is valid or the residual age limit escalates the chain; it is never sent blind and never dropped
    #  * a reject goes through the venue code table: a retryable one is retried within the budget, anything else goes to the unwind path
    #  * no answer: the venue is queried (check_order_deadlines) and nothing is resent until the query says the order is not there
    # ------------------------------------------------------------------------------------------------------------------
    _CHAIN_OPEN = (HedgeState.MAKER_FILLED, HedgeState.HEDGE_PENDING, HedgeState.SUBMITTED, HedgeState.PARTIALLY_FILLED, HedgeState.REJECTED,
                   HedgeState.RETRYING, HedgeState.UNKNOWN)

    def _recover_hedge_state(self) -> None:
        """After a restart: rebuild the declared hedge leg and every hedge chain of the recovered plans from the plan store (the OMS persisted both before each send)."""
        if self.plan_store is None:
            return
        for parent_id in self.plans:
            spec = None
            chains: dict[str, dict[str, Any]] = {}
            for child in self.plans[parent_id].children:              # N1 (owner 20 Nov): the amend lineage comes back with the plan (a replacement names the order it replaces)
                if child.replaces_order_id:
                    root = self._lineage_of.get(child.replaces_order_id, child.replaces_order_id)
                    self._lineage_of[child.replaces_order_id] = root
                    self._lineage_of[child.order_id] = root
            for ev in self.plan_store.events(parent_id):
                if ev["event_type"] == "AMEND_TARGET":
                    self._replacement_target[ev["payload"]["replacement_order_id"]] = Decimal(ev["payload"]["target"])
                elif ev["event_type"] == "QUOTE_PLAN":
                    self._quote_plans.add(parent_id)
                    if (ev.get("payload") or {}).get("one_leg"):
                        self._one_leg_plans.add(parent_id)
                elif ev["event_type"] == "CLOSE_RESERVED":                          # F05: written only with arb.close_reservation on
                    self._close_alloc[parent_id] = [[pid, Decimal(q)] for pid, q in ev["payload"]["allocations"]]
                    self._close_pair_plans.add(parent_id)
                    if self.plans[parent_id].state == PlanState.CLOSED:
                        self._close_released.add(parent_id)
                elif ev["event_type"] == "CLOSE_PAIR_ALARM" and spec is not None:
                    spec["close_pair_alarmed"] = True
                elif ev["event_type"] == "FLATTEN_SHADOW":
                    self._flatten_shadow.add(parent_id)
                elif ev["event_type"] == "HEDGE_SPLIT_HANDED":                     # D4: written only with the split on
                    self._split_handed.setdefault(parent_id, set()).update(ev["payload"]["chain_ids"])
                elif ev["event_type"] == "HEDGE_SPLIT_UNWIND":
                    self._split_unwind.add(parent_id)
                elif ev["event_type"] == "HEDGE_SPEC":
                    spec = ev["payload"]
                elif ev["event_type"] == "HEDGE_CHAIN":
                    pl = ev["payload"]
                    chains[pl["chain"]["chain_id"]] = pl
                    if spec is not None:
                        spec["requested_qty"], spec["chain_seq"] = pl["requested_qty"], pl["chain_seq"]
            if spec is None:
                continue
            if spec.get("close_pair"):
                self._close_pair_plans.add(parent_id)                              # F05 (found 20 Nov): a closing plan is known as one after a restart too
            if spec.get("split"):
                if not self.split_on:
                    raise ValueError(f"plan {parent_id} was split before the restart but this OMS runs no split: restart it with the same execution.routing")
                self._split_restored.add(parent_id)                                # D4: no piece is re-split after a restart; what is left goes to the unwind
            if self.dust_on:
                for ev in self.plan_store.events(parent_id):
                    if ev["event_type"] == "DUST_ADJUST" and "requested_qty" in ev["payload"]:
                        spec["requested_qty"] = ev["payload"]["requested_qty"]          # the quantity handed to a hedge or to the balance (a carried chunk opens no chain, so no HEDGE_CHAIN carries it)
            self._hedge_specs[parent_id] = dict(spec, side=Side(spec["side"]), limit_price=Decimal(str(spec["limit_price"])), max_qty=Decimal(str(spec["max_qty"])),
                                                requested_qty=Decimal(str(spec["requested_qty"])), chain_seq=int(spec["chain_seq"]))
            for chain_id, pl in chains.items():
                chain = HedgeLifecycle.restore(pl["chain"])
                self.hedge_chains.setdefault(parent_id, {})[chain_id] = chain
                self._chain_children[chain_id] = list(pl["children"])
                for oid in pl["children"]:
                    self._chain_of_child[oid] = chain
                if chain.state is HedgeState.RETRYING:
                    self._hedge_retry_due[chain_id] = 0                 # due now: the next timer sends it (the retry was decided before the stop)
        if self.dust_on:
            self._recover_dust_state()

    # Reference values of the frozen backtester profile (perp_perp_maker_taker_v1_2) for the settings the core now has ONE value for. Not read by any rule: they are printed beside
    # the core's value so a run record shows both. The backtester keeps its own hedging until Phase D.
    _BACKTESTER_REFERENCE = {"unwind_price_slippage_bps": "15", "max_unwind_attempts": 3, "max_residual_age_s": 5.0, "residual_rule": "breaker net_exposure_s 5.0 (trips at once)",
                             "retry_limit": 2, "retry_backoff_s": 0.25}

    def decision_pending_settings(self) -> dict[str, dict[str, object]]:
        """The settings the owner left as DECISION_PENDING_CALIBRATION, one value each (the core's), with the backtester's value beside it. No production value is invented."""
        rp, hp, rl = self.residual_policy, self.hedge_policy, self.release_policy
        ref, label = self._BACKTESTER_REFERENCE, "DECISION_PENDING_CALIBRATION"
        cfg = rp.decision_status                       # the labels as the config carries them (a release artifact, so part of the release identity); empty when built in code
        return {
            "unwind_price_slippage_bps": {"core": str(rp.unwind_price_slippage_bps), "backtester_v1_2": ref["unwind_price_slippage_bps"], "label": label,
                                          "config_label": cfg.get("unwind_price_slippage_bps"), "note": "owner 8 Nov 2026: 15 bps in the core and the backtester (the core was 10)"},
            "max_unwind_attempts": {"core": rp.max_unwind_attempts, "backtester_v1_2": ref["max_unwind_attempts"], "label": label, "config_label": cfg.get("max_unwind_attempts"),
                                    "note": "owner 8 Nov 2026: 3. The core's code default has been 3 since 2 Nov; the core config copies said 2 until 8 Nov, so this changes live behaviour (one more unwind attempt before the alarm)"},
            "max_residual_age_ns": {"core": rp.max_residual_age_ns, "backtester_v1_2": ref["residual_rule"], "label": label, "config_label": cfg.get("max_residual_age_ms"),
                                    "action": "stage 1 of the core's two stages: hold new risk (owner 8 Nov 2026)"},
            "kill_after_ns": {"core": rp.kill_after_ns, "label": label, "config_label": cfg.get("kill_after_ms"), "action": "stage 2: kill switch if the breach is still open (owner 8 Nov 2026)"},
            "retry_limit": {"core": hp.retry_limit, "backtester_v1_2": ref["retry_limit"], "label": label, "note": "0 = retry off until a caller sets it"},
            "retry_backoff_ns": {"core": hp.retry_backoff_ns, "backtester_v1_2": ref["retry_backoff_s"], "label": label},
            "max_book_age_ns": {"core": hp.max_book_age_ns, "label": label, "note": "None = the book's own state decides"},
            "max_queue_age_ns": {"core": rl.max_queue_age_ns, "label": label, "note": "None = no age limit"},
            "unknown_query_budget": {"core": self.order_timeout_policy.max_queries, "label": label, "action": "H16, accepted by the owner 8 Nov 2026: chain FAILED (alarm) AND kill switch"},
        }

    def hedge_report(self) -> dict[str, object]:
        """Per event and per chain, what the specification asks for: retry intervals, reject reasons and labels, timeouts, partial fills, the recovery outcome and the residual-exposure
        duration. p_fail and loss_fail_bps are SCENARIO values (not calibrated): failure costs are reported per scenario by the caller, never as a measured rate."""
        chains = [dict(c.as_record(), parent_id=pid) for pid, group in self.hedge_chains.items() for c in group.values()]
        return {"settings": self.decision_pending_settings(), "chains": chains, "rejects": list(self.reject_records), "expired_at_release": list(self.expired_at_release),
                "counters": {k: v for k, v in self.realism_counters.items() if k.startswith(("hedge_", "reject_", "expired_"))},
                "p_fail_and_loss_fail_bps": "SCENARIO (not calibrated): no execution logs exist"}

    def _hedge_register(self, plan: ParentPlan, proto: ChildOrder, maker: ChildOrder, opportunity: Opportunity, ts_ns: int) -> None:
        self._hedge_specs[plan.parent_id] = {
            "venue": proto.venue, "side": proto.side, "instrument_id": proto.instrument_id, "limit_price": proto.limit_price,
            "max_qty": opportunity.quantity, "requested_qty": Decimal("0"), "maker_order_id": maker.order_id, "chain_seq": 0,
            "opportunity_id": opportunity.opportunity_id,
            **({"close_pair": True} if plan.parent_id in self._close_pair_plans else {}),          # Order 3 B: persisted with the spec, so the hedge stays reduce-only after a restart
        }
        if self.split_on:
            if self.close_reservation:
                raise ValueError("hedge split with arb.close_reservation is refused (D4): the per-pair close reservation reads fills only on the opportunity's two venues")
            if plan.parent_id not in self._close_pair_plans:                 # D4: a closing quote's hedge stays on the fixed venue (reduce-only there); every other plan's hedge is split
                usable = [[v, i] for v, i in self.hedge_policy.split_venues if not (v == maker.venue and i == maker.instrument_id)]      # the maker's own contract is never a hedge venue
                self._hedge_specs[plan.parent_id]["split"] = {"venues": usable}
        self._persist(plan, ts_ns, "HEDGE_SPEC", **self._hedge_specs[plan.parent_id])

    def _fill_triggered_settled(self, plan: ParentPlan, ts_ns: int | None = None) -> bool:
        spec = self._hedge_specs[plan.parent_id]
        chains = list(self.hedge_chains.get(plan.parent_id, {}).values())
        if spec.get("split"):
            return self._split_settled(plan, spec, chains)
        if any(c.state in (HedgeState.UNWINDING, HedgeState.ESCALATED, HedgeState.FAILED) for c in chains):
            if self.sched_rows and self._hedge_sched.get(plan.parent_id):
                self._hedge_schedule_cancel(plan, ts_ns, "a hedge chain escalated: the pieces not yet sent go to the plan's unwind")
            if ts_ns is not None:
                self._drop_sibling_retries(plan, chains, ts_ns)
            return True
        if self.sched_rows and self._hedge_sched.get(plan.parent_id):
            return False                     # 9B: pieces still due; the plan settles once they have opened and settled
        maker = next((o for o in plan.children if o.order_id == spec["maker_order_id"]), None)
        maker_done = bool(spec.get("dust_host")) or (maker is not None and maker.state in TERMINAL_ORDER_STATES and maker.state != OrderState.TIMED_OUT)      # a dust host has no maker: its chain is all there is
        return maker_done and not any(c.state in self._CHAIN_OPEN for c in chains)

    def _drop_sibling_retries(self, plan: ParentPlan, chains: list[HedgeLifecycle], ts_ns: int) -> None:
        """EMS 4 Dec step 13 (second stressed crash): the plan settles on a chain that unwound or escalated, and its unwind covers the WHOLE residual (every chain's unhedged part). A sibling chain
        still waiting for a retry would keep its timer on the closed plan (never acted on: the EMS timers did not converge), so its retry is dropped, counted and recorded, and the chain is handed to the
        plan's unwind (as 9B drops the pieces not yet sent). A retry already sent is left to its report."""
        for c in chains:
            if c.state is HedgeState.RETRYING and c.chain_id in self._hedge_retry_due:
                self._hedge_retry_due.pop(c.chain_id, None)
                self._hedge_held.pop(c.chain_id, None)
                self.realism_counters["hedge_retry_dropped_plan_settled"] = self.realism_counters.get("hedge_retry_dropped_plan_settled", 0) + 1
                self.ledger.record("HEDGE_RETRY_DROPPED_PLAN_SETTLED", ts_ns, parent_id=plan.parent_id, chain_id=c.chain_id, residual_qty=c.residual_qty, retries=c.retries,
                                   reason="a sibling chain unwound or escalated: the plan's unwind covers this chain's residual; the retry is not sent")
                self._hedge_move(plan, c, HedgeState.UNWINDING, ts_ns, "a sibling chain escalated: handed to the plan's unwind")

    def _hedge_move(self, plan: ParentPlan, chain: HedgeLifecycle, to: HedgeState, ts_ns: int, reason: str, **kw: Any) -> None:
        frm = chain.state
        chain.move(to, ts_ns / 1e9, reason, **kw)
        self._pair_touch(plan.parent_id)
        if self.hedge_policy.cost_estimate == "record" and chain.chain_id not in self._chain_first_result and to in (
                HedgeState.HEDGED, HedgeState.UNWINDING, HedgeState.ESCALATED, HedgeState.FAILED):     # 8 Dec gaps, batch 5: the failure rate of the estimate
            self._chain_first_result[chain.chain_id] = "hedged" if to is HedgeState.HEDGED else "failed"
        if to is HedgeState.RECONCILED and self.split_on and chain.chain_id in self._split_handed.get(plan.parent_id, ()):
            chain.outcome = "handed_to_split_retry_reconciled"         # D4: its residual was hedged by a retry on the venues left, not unwound
        if to is not HedgeState.RETRYING:
            self._hedge_retry_due.pop(chain.chain_id, None)      # a retry that was waiting is cancelled by whatever ended the wait (a late success included): no stale timer, no second hedge
        if self.observer is not None and to in (HedgeState.ESCALATED, HedgeState.UNWINDING):
            self.observer.chain_escalated(chain.chain_id, ts_ns / 1e9, reason or to.value)
        self.ledger.record("HEDGE_STATE", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, from_state=frm.value, to_state=to.value, reason=reason,
                           hedged_qty=chain.hedged_qty, residual_qty=chain.residual_qty, retries=chain.retries)
        self._persist(plan, ts_ns, "HEDGE_CHAIN", chain=chain.snapshot(), children=list(self._chain_children.get(chain.chain_id, [])),
                      requested_qty=self._hedge_specs[plan.parent_id]["requested_qty"], chain_seq=self._hedge_specs[plan.parent_id]["chain_seq"])
        if chain.state in (HedgeState.RECONCILED, HedgeState.FAILED):
            self.hedge_records.append(dict(chain.as_record(), parent_id=plan.parent_id))

    def _fill_triggered_react(self, plan: ParentPlan, order: ChildOrder, ts_ns: int) -> None:
        spec = self._hedge_specs[plan.parent_id]
        lineage = self._lineage_of.get(order.order_id)
        if order.order_id == spec["maker_order_id"] or (lineage is not None and lineage == self._lineage_of.get(spec["maker_order_id"])):
            self._hedge_for_maker_fill(plan, spec, order, ts_ns)
        else:
            chain = self._chain_of_child.get(order.order_id)
            if chain is not None:
                self._hedge_child_changed(plan, spec, chain, order, ts_ns)
        self._fill_triggered_settle(plan, spec, ts_ns)

    # ------------------------------------------------------------------------------------------------------------------
    # F05 PER-PAIR CLOSE RESERVATION (owner 20 Nov; arb.close_reservation, off by default). Pair legs are computed from the fills (never stored), so a restart rebuilds them from the plan store; the only state
    # kept is each closing plan's allocation (persisted CLOSE_RESERVED).
    # ------------------------------------------------------------------------------------------------------------------
    def _signed_fills(self, plan: ParentPlan, venue: str) -> Decimal:
        return sum(((o.filled_quantity if o.side == Side.BUY else -o.filled_quantity) for o in plan.children if o.venue == venue), Decimal("0"))

    def _is_entry_pair(self, plan: ParentPlan) -> bool:
        pid = plan.parent_id
        return (pid in self._hedge_specs and pid not in self._close_alloc and pid not in self._close_pair_plans and pid not in self._dust_host_plans
                and pid not in self._quote_plans and not plan.inherited_base)

    def _close_consumed(self, cid: str) -> dict[str, list[Decimal]]:
        """How much of each allocation of closing plan `cid` its fills have used, per venue (allocation order): {venue: [used per allocation]}."""
        plan = self.plans.get(cid)
        alloc = self._close_alloc.get(cid, [])
        out: dict[str, list[Decimal]] = {}
        if plan is None:
            return out
        for venue in {o.venue for o in plan.children}:
            left = abs(self._signed_fills(plan, venue))
            used = []
            for _, q in alloc:
                take = min(left, q)
                used.append(take)
                left -= take
            out[venue] = used
        return out

    def _pair_touch(self, pid: str) -> None:
        """14 Dec (oms.pair_positions, oms.running_totals): something that can change a pair's legs, an outstanding reservation or whether the plan is finished happened on plan `pid`: a fill, a child order or a
        chain added or with a new state, the plan's own state. _pair_sync and live_plans work it out again at the next read."""
        if self._pair_dirty is not None:
            self._pair_dirty[pid] = None
        if self._live_dirty is not None:
            self._live_dirty[pid] = None
        if self._audit_dirty is not None:
            self._audit_dirty[pid] = None

    def _plan_settled(self, plan: ParentPlan) -> bool:
        """Nothing more happens to this plan by itself: CLOSED, every child order ended for sure (a TIMED_OUT one may still be live), every hedge chain ended."""
        return (plan.state == PlanState.CLOSED and all(o.state in (OrderState.FILLED, OrderState.REJECTED, OrderState.CANCELLED) for o in plan.children)
                and all(c.state in (HedgeState.HEDGED, HedgeState.RECONCILED, HedgeState.FAILED) for c in self.hedge_chains.get(plan.parent_id, {}).values()))

    def live_plans(self) -> Iterable[ParentPlan]:
        """For a reader that looks for work left on a plan (open, or with an order or a hedge chain that may still act), in the order of `plans`. recompute: every plan of the session (the reader picks, as
        before). 14 Dec (oms.running_totals incremental | check): only the plans not settled; a settled plan comes back when something touches it."""
        mode = self.residual_policy.running_totals
        if mode == "recompute":
            return self.plans.values()
        if self._live_dirty is None or self._live_dirty:
            touched = list(self.plans) if self._live_dirty is None else [pid for pid in self._live_dirty if pid in self.plans]
            self._live_dirty = {}
            for pid in touched:
                plan = self.plans[pid]
                self._live_seq.setdefault(pid, len(self._live_seq))
                unwinds = sum(order.order_role == "UNWIND" for order in plan.children)
                self._plan_of_order.update((order.order_id, pid) for order in plan.children)
                self._live_unwind_total += unwinds - self._live_unwinds.get(pid, 0)
                if unwinds:
                    self._live_unwinds[pid] = unwinds
                carried = self._counted_residual(plan) if plan.state == PlanState.CLOSED and pid not in self._quote_plans else None
                if carried:
                    self._live_carried[pid] = carried
                else:
                    self._live_carried.pop(pid, None)
                was, now = self._carried_places.pop(pid, None), None if carried is None else carried.as_tuple().exponent
                if was is not None:
                    self._carried_count[was] -= 1
                if now is not None:
                    self._carried_places[pid] = now
                    self._carried_count[now] += 1
                if self._plan_settled(plan):
                    self._live.pop(pid, None)
                else:
                    self._live[pid] = plan
            self._live_list = [self._live[pid] for pid in sorted(self._live, key=self._live_seq.__getitem__)]
        if mode == "check":
            self.live_checks += 1
            _checked_total("the unfinished plans", [p.parent_id for p in self._live_list], [pid for pid, p in self.plans.items() if not self._plan_settled(p)])
            _checked_total("the unwind orders", self._live_unwind_total, sum(o.order_role == "UNWIND" for p in self.plans.values() for o in p.children))
        return self._live_list

    def _live_chain_plans(self) -> list[str]:
        """The plans of `hedge_chains`, in its own order: every one (recompute), or the unfinished ones (14 Dec, oms.running_totals on)."""
        if self.residual_policy.running_totals == "recompute":
            return list(self.hedge_chains)
        if len(self._chain_seq) != len(self.hedge_chains):
            self._chain_seq = {pid: i for i, pid in enumerate(self.hedge_chains)}
        return sorted((plan.parent_id for plan in self.live_plans() if plan.parent_id in self._chain_seq), key=self._chain_seq.__getitem__)

    def _plan_kept_for(self, order_id: str) -> list[ParentPlan]:
        self.live_plans()                                              # brings the list up to date
        plan = self.plans.get(self._plan_of_order.get(order_id, ""))
        return [plan] if plan is not None else []

    def _plans_with(self, order_id: str) -> Iterator[ParentPlan]:
        """The plan that holds this order, if any: with oms.running_totals on from the kept list of orders, and only an order it does not have is looked for in every plan."""
        for plans in ((self.plans.values(),) if self.residual_policy.running_totals == "recompute" else (self._plan_kept_for(order_id), self.plans.values())):
            for plan in plans:
                if any(order.order_id == order_id for order in plan.children):
                    yield plan
                    return

    def _pair_sync(self) -> None:
        """14 Dec (oms.pair_positions incremental | check): bring the kept legs up to date. Only the plans touched since the last read are added up again, each from its own fills with the same functions as
        `recompute`; a pair closed on both venues is dropped and comes back when a late fill or a correction touches it. Nothing kept here is ever saved: after a restart the first read starts from the plans."""
        if self._pair_dirty is not None and not self._pair_dirty:
            return
        touched = list(self.plans) if self._pair_dirty is None else [pid for pid in self._pair_dirty if pid in self.plans]
        self._pair_dirty = {}
        pairs: dict[str, None] = {}
        for pid in touched:
            plan = self.plans[pid]
            self._pair_seq.setdefault(pid, len(self._pair_seq))
            if pid not in self._close_alloc:
                if self._is_entry_pair(plan):
                    pairs[pid] = None
                continue
            consumed = self._close_consumed(pid)
            self._pair_used[pid] = (consumed, {v: Decimal("1") if self._signed_fills(plan, v) > 0 else Decimal("-1") for v in consumed})
            if plan.state == PlanState.CLOSED:
                self._pair_open_closes.pop(pid, None)
            else:
                self._pair_open_closes[pid] = None
            for pair, _ in self._close_alloc[pid]:
                self._pair_closers.setdefault(pair, {})[pid] = None
                pairs[pair] = None
        for pid in pairs:
            plan = self.plans.get(pid)
            if plan is None or not self._is_entry_pair(plan):
                continue
            instrument_id = plan.opportunity.instrument_id
            row = {v: self._signed_fills(plan, v) for v in (plan.opportunity.buy_venue, plan.opportunity.sell_venue)}
            if any(row.values()):
                for cid in self._pair_closers.get(pid, ()):
                    if self.plans[cid].opportunity.instrument_id != instrument_id:
                        continue
                    consumed, signs = self._pair_used[cid]
                    for venue, used in consumed.items():
                        for (pair, _), take in zip(self._close_alloc[cid], used):
                            if take and pair == pid:
                                row[venue] = row.get(venue, Decimal("0")) + signs[venue] * take
            if any(row.values()):
                self._pair_net.setdefault(instrument_id, {})[pid] = row
            else:
                self._pair_net.get(instrument_id, {}).pop(pid, None)

    def _pair_checked(self, what: str, kept: dict, fresh: dict) -> dict:
        """14 Dec (oms.pair_positions check): the kept answer against today's sums: same entries, same order, same decimals. A difference stops the run. Returns today's answer."""
        self.pair_checks += 1
        shown = [[(k, {v: str(q) for v, q in sorted(x.items())} if isinstance(x, dict) else str(x)) for k, x in d.items()] for d in (kept, fresh)]
        if shown[0] != shown[1]:
            raise RuntimeError(f"oms.pair_positions check: {what} differs at read {self.pair_checks}: kept {shown[0]}, from the fills {shown[1]}")
        return fresh

    def pair_positions(self, instrument_id: str, *, fresh: bool = False) -> dict[str, dict[str, Decimal]]:
        """F05: every open pair's signed leg per venue: its entry plan's own fills, less what closing plans have closed of it (their fills, allocated in order).
        14 Dec (oms.pair_positions, OFF): incremental = from the kept legs; check = both, compared. `fresh` = always from the fills."""
        if not fresh and self.residual_policy.pair_positions != "recompute":
            self._pair_sync()
            net = self._pair_net.get(instrument_id, {})
            kept = {pid: dict(net[pid]) for pid in sorted(net, key=self._pair_seq.__getitem__)}
            return kept if self.residual_policy.pair_positions == "incremental" else self._pair_checked("pair_positions", kept, self.pair_positions(instrument_id, fresh=True))
        legs: dict[str, dict[str, Decimal]] = {}
        for pid, plan in self.plans.items():
            if plan.opportunity.instrument_id == instrument_id and self._is_entry_pair(plan):
                row = {v: self._signed_fills(plan, v) for v in (plan.opportunity.buy_venue, plan.opportunity.sell_venue)}
                if any(row.values()):
                    legs[pid] = row
        for cid, alloc in self._close_alloc.items():
            cplan = self.plans.get(cid)
            if cplan is None or cplan.opportunity.instrument_id != instrument_id:
                continue
            for venue, used in self._close_consumed(cid).items():
                sign = Decimal("1") if self._signed_fills(cplan, venue) > 0 else Decimal("-1")
                for (pid, _), take in zip(alloc, used):
                    if take and pid in legs:
                        legs[pid][venue] = legs[pid].get(venue, Decimal("0")) + sign * take
        return {pid: row for pid, row in legs.items() if any(row.values())}          # a pair closed on both venues is gone

    def close_outstanding(self, *, fresh: bool = False) -> dict[tuple[str, str], Decimal]:
        """F05: reserved and not yet used, per (pair id, venue), over the closing plans that are still open (a closed plan has released what it did not use)."""
        kept = not fresh and self.residual_policy.pair_positions != "recompute"           # 14 Dec (OFF): only the closing plans still open are walked, and what their fills used is kept
        if kept:
            self._pair_sync()
        out: dict[tuple[str, str], Decimal] = {}
        for cid, alloc in self._close_alloc.items() if not kept else [(c, self._close_alloc[c]) for c in sorted(self._pair_open_closes, key=self._pair_seq.__getitem__)]:
            cplan = self.plans.get(cid)
            if cplan is None or cplan.state == PlanState.CLOSED:
                continue
            consumed = self._pair_used[cid][0] if kept else self._close_consumed(cid)
            for venue in (cplan.opportunity.buy_venue, cplan.opportunity.sell_venue):
                used = consumed.get(venue, [Decimal("0")] * len(alloc))
                for (pid, q), take in zip(alloc, used):
                    out[(pid, venue)] = out.get((pid, venue), Decimal("0")) + max(Decimal("0"), q - take)
        return self._pair_checked("close_outstanding", out, self.close_outstanding(fresh=True)) if kept and self.residual_policy.pair_positions == "check" else out

    def _close_allocate(self, maker_venue: str, hedge_venue: str, instrument_id: str, side: Side, requested: Decimal) -> tuple[list[tuple[str, Decimal]], dict[str, str]]:
        """F05 (a): which pairs a closing quote of `side` on `maker_venue` closes, oldest first (ASSUMED), each at most its closable quantity on BOTH venues, in total at most the ledger position on each venue
        less every outstanding reservation there (a manual close or any position the pairs do not know about caps it), and at most `requested`."""
        legs = self.pair_positions(instrument_id)
        out_res = self.close_outstanding()
        want_m = Decimal("-1") if side == Side.BUY else Decimal("1")         # a BUY closes short maker legs
        pos_m = self.ledger.positions.get((maker_venue, instrument_id), Decimal("0"))
        pos_h = self.ledger.positions.get((hedge_venue, instrument_id), Decimal("0"))
        res_m = sum((q for (pid, v), q in out_res.items() if v == maker_venue), Decimal("0"))
        res_h = sum((q for (pid, v), q in out_res.items() if v == hedge_venue), Decimal("0"))
        cap_m = max(Decimal("0"), abs(pos_m) - res_m) if pos_m * want_m > 0 else Decimal("0")
        cap_h = max(Decimal("0"), abs(pos_h) - res_h) if pos_h * -want_m > 0 else Decimal("0")
        left = min(requested, cap_m, cap_h)
        order = sorted(legs, key=lambda pid: (self.plans[pid].opportunity.observed_ts_ns, pid))
        alloc: list[tuple[str, Decimal]] = []
        for pid in order:
            if left <= 0:
                break
            lm, lh = legs[pid].get(maker_venue, Decimal("0")), legs[pid].get(hedge_venue, Decimal("0"))
            if lm * want_m <= 0 or lh * -want_m <= 0:
                continue
            c = min(abs(lm) - out_res.get((pid, maker_venue), Decimal("0")), abs(lh) - out_res.get((pid, hedge_venue), Decimal("0")))
            take = min(left, c)
            if take > 0:
                alloc.append((pid, take))
                left -= take
        caps = {"maker_position": str(pos_m), "hedge_position": str(pos_h), "maker_reserved": str(res_m), "hedge_reserved": str(res_h), "cap_maker": str(cap_m), "cap_hedge": str(cap_h)}
        return alloc, caps

    @staticmethod
    def _trim_alloc(alloc: list[tuple[str, Decimal]], total: Decimal) -> list[tuple[str, Decimal]]:
        out, left = [], total
        for pid, q in alloc:
            take = min(q, left)
            if take > 0:
                out.append((pid, take))
            left -= take
        return out

    def closable_quantity(self, maker_venue: str, hedge_venue: str, instrument_id: str) -> tuple[str | None, Decimal]:
        """F05: what a closing quote on `maker_venue` may close now: (its side, quantity) for the direction the maker venue's pairs hold; (None, 0) when nothing is closable."""
        pos_m = self.ledger.positions.get((maker_venue, instrument_id), Decimal("0"))
        if pos_m == 0:
            return None, Decimal("0")
        side = Side.SELL if pos_m > 0 else Side.BUY
        alloc, _ = self._close_allocate(maker_venue, hedge_venue, instrument_id, side, abs(pos_m))
        return side.value, sum((q for _, q in alloc), Decimal("0"))

    def _close_release(self, plan: ParentPlan, ts_ns: int) -> None:
        """F05: the closing plan reached its end: what it closed stays closed, the rest of its reservation is released (recorded once)."""
        self._close_released.add(plan.parent_id)
        self.close_stats["released"] += 1
        alloc = self._close_alloc[plan.parent_id]
        consumed = self._close_consumed(plan.parent_id)
        rows = []
        for i, (pid, q) in enumerate(alloc):
            used = {v: str(c[i]) for v, c in sorted(consumed.items())}
            rows.append({"pair_id": pid, "reserved": str(q), "closed": used})
        self.ledger.record("CLOSE_RESERVATION_RELEASED", ts_ns, parent_id=plan.parent_id, pairs=rows, terminal_outcome=plan.terminal_outcome or "")

    def _reduces_position(self, venue: str, instrument_id: str, side: Side, qty: Decimal) -> bool:
        """F05 (b): does an order of `side` and `qty` reduce the ledger position on `venue` without taking it through flat?"""
        pos = self.ledger.positions.get((venue, instrument_id), Decimal("0"))
        return (side == Side.BUY and pos < 0 and qty <= -pos) or (side == Side.SELL and pos > 0 and qty <= pos)

    def _count_reduce_only(self, flag: bool) -> None:
        self.close_stats["reduce_only_by_position" if flag else "not_reduce_only_by_position"] += 1

    def close_report(self) -> dict[str, Any]:
        """F05 end-of-day block (aggregates only)."""
        return {**self.close_stats, "open_reservations": {f"{pid}:{v}": str(q) for (pid, v), q in sorted(self.close_outstanding().items()) if q > 0},
                "beyond_flat": self.realism_counters.get("close_pair_beyond_flat", 0)}

    def _close_pair_guard(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder, ts_ns: int) -> None:
        """Order 3 B: a CLOSING quote's fills may never increase |position| on the maker venue and never take it through flat. The quote is sized at the open size, so this should never fire; if the position moved
        underneath it (a flatten, another path) and a fill did, it is a persistent alarm on record, once per plan, and counted (a venue clips a reduce-only order; this platform's simulated venue does not)."""
        if not spec.get("close_pair") or spec.get("close_pair_alarmed"):
            return
        after = self.ledger.positions.get((maker.venue, maker.instrument_id), Decimal("0"))
        filled = self._lineage_filled(plan, maker)
        before = after + filled if maker.side == Side.SELL else after - filled
        if abs(after) > abs(before) or (before != 0 and after != 0 and (before > 0) != (after > 0)):
            spec["close_pair_alarmed"] = True
            if self.close_reservation:
                self._persist(plan, ts_ns, "CLOSE_PAIR_ALARM")                 # F05: once per plan across a restart too
            self.realism_counters["close_pair_beyond_flat"] = self.realism_counters.get("close_pair_beyond_flat", 0) + 1
            self.ledger.record("CLOSE_PAIR_BEYOND_FLAT", ts_ns, parent_id=plan.parent_id, venue=maker.venue, position_before=str(before), position_after=str(after), filled=str(filled), alarm=True, persistent=True)

    def _hedge_for_maker_fill(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder, ts_ns: int) -> None:
        if spec.get("close_pair"):
            self._close_pair_guard(plan, spec, maker, ts_ns)
        if spec.get("split"):
            self._hedge_split_for_fill(plan, spec, maker, ts_ns)
            return
        if self.dust_on:
            self._hedge_for_maker_fill_dust(plan, spec, maker, ts_ns)
            return
        filled = min(self._lineage_filled(plan, maker), spec["max_qty"])      # an amended quote: the fills of every order of its lineage (the old order's late fill included), once each
        # Lot rule (owner 11 Nov): the hedge is a whole number of the hedge venue's lots. The cumulative target is floored to the lot, so a part-lot
        # residual is carried to the next maker fill (never lost) and is on record while it is open; a quantity already on the lot is unchanged.
        target = self.instruments.round_quantity(spec["venue"], spec["instrument_id"], filled, ts_ns)
        residual = filled - target
        if residual != spec.get("lot_residual", Decimal("0")):
            spec["lot_residual"] = residual
            if residual > 0:
                self.realism_counters["hedge_lot_residual"] = self.realism_counters.get("hedge_lot_residual", 0) + 1
                lot = self.instruments.get(spec["venue"], spec["instrument_id"], ts_ns).quantity_step
                self.ledger.record("HEDGE_LOT_RESIDUAL", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, venue=spec["venue"], maker_filled=str(maker.filled_quantity),
                                   hedged_target=str(target), residual=str(residual), lot=str(lot))
                total = abs(self.carried_residual_base(exclude=plan)) + residual         # what closed plans carry plus this plan's open part-lot
                if lot > 0 and total >= lot and self.lot_residual_alarm is None:
                    self.lot_residual_alarm = {"ts_ns": ts_ns, "venue": spec["venue"], "total_residual_base": str(total), "lot": str(lot), "parent_id": plan.parent_id}
                    self.ledger.record("HEDGE_LOT_RESIDUAL_ALARM", ts_ns, persistent=True, **{k: v for k, v in self.lot_residual_alarm.items() if k != "ts_ns"})
        delta = target - spec["requested_qty"]
        if self.sched_rows:
            delta -= sum((p[1] for p in self._hedge_sched.get(plan.parent_id, [])), Decimal("0"))        # 9B: pieces already scheduled are not requested yet, and must not be hedged twice
        if delta <= 0:
            return
        if self.plan_scope and self._hedge_plan_dispatch(plan, spec, maker, delta, ts_ns):
            return
        if self.sched_on or self.adaptive_on:                 # 11 Dec: the hedge-leg controller enters through the schedule path (its own branch there)
            self._hedge_schedule_start(plan, spec, maker, delta, ts_ns)
            return
        spec["requested_qty"] += delta
        self._hedge_open_chain(plan, spec, maker, delta, ts_ns)

    # ------------------------------------------------------------------------------------------------------------------
    # 9B SCHEDULED HEDGE SLICES (owner 25 Nov; HedgePolicy.schedule, OFF = "fast"). Each piece is an ordinary hedge chain opened when it is due: it keeps its own cap, retries, unwind and residual clock, so the
    # hedge state machine is unchanged. Every piece's residual clock starts at the MAKER FILL (opened_ts = the schedule's start), so the exposure's age is never reset by slicing; a schedule whose last piece plus one
    # round trip cannot finish inside min(residual clock, breaker net-exposure limit) is refused and the fill is hedged fast. A chain that escalates, or a cancel-all, drops the pieces not yet sent: the plan's
    # residual then goes to the ordinary unwind.
    # ------------------------------------------------------------------------------------------------------------------
    def _hedge_schedule_start(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder, delta: Decimal, ts_ns: int, dust_included: Decimal | None = None,
                              requested: bool = False) -> None:
        hp = self.hedge_policy
        if self.adaptive_on:
            # Optimal-execution order of 11 Dec, the hedge-leg controller (one branch). The first decision is solved now (_hedge_adaptive_decide). shadow: recorded, then the fixed path runs as before
            # (fast: one chain now; a 9B schedule: below). enforce: the controller's child opens now as an ordinary capped chain and the rest waits in one row, re-solved at its due time
            # (_hedge_schedule_open_due) from what is left; a child that is the whole hedge (T* within one decision interval, a fallback, the deadline) is today's single chain.
            # `requested`: dust carry has counted the quantity already (as 7e's rows); its hedge was always one chain (never a 9B schedule), so in shadow it stays one chain.
            m = self._maker_exec
            start = m[2] if (m is not None and m[0] == plan.parent_id and m[1] == ts_ns) else ts_ns
            state = {"start_ns": start, "clock_basis": "venue_execution_time" if start < ts_ns else "local_receipt", "decision": 0, "pieces": 0, "quantity": str(delta)}
            rec = self._hedge_adaptive_decide(plan, spec, delta, ts_ns, state, sent_fixed=None if self.adaptive_enforce else (delta if (requested or not self.sched_on) else None))
            if self.adaptive_enforce and rec["send"] < delta:
                child = rec["send"]
                state["pieces"] += 1
                self.adaptive_stats["pieces_opened"] += 1
                if not requested:
                    spec["requested_qty"] += child
                self._hedge_open_chain(plan, spec, maker, child, ts_ns, dust_included=dust_included)
                self._hedge_sched.setdefault(plan.parent_id, []).append([rec["next_ns"], delta - child, start, "adaptive", state, requested])
                self._hedge_sched[plan.parent_id].sort(key=lambda r: r[0])
                return
            if self.adaptive_enforce or not self.sched_on or requested:
                if self.adaptive_enforce:
                    self.adaptive_stats["one_shot"] += 1
                if not requested:
                    spec["requested_qty"] += delta
                self._hedge_open_chain(plan, spec, maker, delta, ts_ns, dust_included=dust_included)
                return
        inst = self.instruments.get(spec["venue"], spec["instrument_id"], ts_ns)
        step = inst.quantity_step
        price = spec.get("limit_price")
        min_qty = inst.min_quantity                                                  # a piece below the venue's minimum quantity or notional (at the spec's price) is merged into the next piece
        if inst.min_notional and price and step > 0:
            min_qty = max(min_qty, (inst.min_notional / Decimal(str(price)) / step).to_integral_value(rounding="ROUND_CEILING") * step)
        try:
            pieces = hedge_schedule(float(delta), hp.schedule, lot=float(step), min_qty=float(min_qty), chunk_qty=hp.schedule_chunk_qty, chunk_interval_s=hp.schedule_chunk_interval_s,
                                    slices=hp.schedule_slices, horizon_s=hp.schedule_horizon_s, kappa_h=hp.schedule_kappa_h)
            why = schedule_refusal(pieces, round_trip_s=hp.schedule_round_trip_s, residual_clock_s=self.residual_policy.max_residual_age_ns / 1e9,
                                   breaker_net_exposure_s=hp.schedule_breaker_net_exposure_s)
        except ValueError as exc:
            pieces, why = [], f"SCHEDULE_INVALID: {exc}"
        if why is None and len(pieces) > 1:
            qtys = [Decimal(int(round(q / float(step)))) * step for _, q in pieces]
            qtys[-1] = delta - sum(qtys[:-1], Decimal("0"))                         # exact: the pieces add up to the fill's hedge to the last lot
            if any(q <= 0 for q in qtys):
                why = "SCHEDULE_INVALID: a piece rounded to zero"
        if why is not None or len(pieces) <= 1:
            if why is not None:
                self.sched_stats["refused"] += 1
                self.ledger.record("HEDGE_SCHEDULE_REFUSED", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, quantity=str(delta), schedule=hp.schedule, reason=why)
            spec["requested_qty"] += delta
            self._hedge_open_chain(plan, spec, maker, delta, ts_ns)
            return
        self.sched_stats["schedules"] += 1
        rows = [[ts_ns + int(round(off * 1e9)), q, ts_ns] for (off, _), q in zip(pieces, qtys)]
        self.ledger.record("HEDGE_SCHEDULE", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, quantity=str(delta), schedule=hp.schedule,
                           pieces=[{"offset_s": off, "qty": str(q)} for (off, _), q in zip(pieces, qtys)])
        self._hedge_sched.setdefault(plan.parent_id, []).extend(rows)
        self._hedge_sched[plan.parent_id].sort(key=lambda r: r[0])
        self._hedge_schedule_open_due(plan, spec, ts_ns)

    def _hedge_schedule_open_due(self, plan: ParentPlan, spec: dict[str, Any], ts_ns: int) -> None:
        rows = self._hedge_sched.get(plan.parent_id, [])
        maker = next((o for o in plan.children if o.order_id == spec["maker_order_id"]), None)
        while rows and rows[0][0] <= ts_ns:
            row = rows.pop(0)
            due_ns, qty, start_ns = row[:3]
            if len(row) > 3 and row[3] == "adaptive":           # 11 Dec, the hedge-leg controller (one branch): re-solve from what is left, open the child, keep the rest in a new row
                state, requested = row[4], row[5]
                rec = self._hedge_adaptive_decide(plan, spec, qty, ts_ns, state)
                child = rec["send"]
                state["pieces"] += 1
                self.adaptive_stats["pieces_opened"] += 1
                if not requested:
                    spec["requested_qty"] += child
                self._hedge_open_chain(plan, spec, maker, child, ts_ns, opened_ts_ns=start_ns)
                if child < qty:
                    rows.append([rec["next_ns"], qty - child, start_ns, "adaptive", state, requested])
                    rows.sort(key=lambda r: r[0])
                continue
            self.sched_stats["pieces_opened"] += 1
            if not (len(row) > 5 and row[5]):
                spec["requested_qty"] += qty
            if len(row) > 3:                                     # 8 Dec gap 7e: a later chunk of an enforced plan, on its venue at the plan's limit
                self._hedge_open_chain(plan, spec, maker, qty, ts_ns, opened_ts_ns=start_ns, bind=row[3], reason="enforced plan chunk", plan_limit=row[4])
                continue
            self._hedge_open_chain(plan, spec, maker, qty, ts_ns, opened_ts_ns=start_ns)
        if not rows:
            self._hedge_sched.pop(plan.parent_id, None)

    def _hedge_schedule_cancel(self, plan: ParentPlan, ts_ns: int | None, reason: str) -> None:
        rows = self._hedge_sched.pop(plan.parent_id, [])
        if not rows:
            return
        self.sched_stats["pieces_cancelled"] += len(rows)
        self.ledger.record("HEDGE_SCHEDULE_CANCELLED", ts_ns if ts_ns is not None else rows[0][2], parent_id=plan.parent_id, pieces=len(rows),
                           quantity=str(sum((r[1] for r in rows), Decimal("0"))), reason=reason)

    def _hedge_adaptive_decide(self, plan: ParentPlan, spec: dict[str, Any], remaining: Decimal, ts_ns: int, state: dict, sent_fixed: Decimal | None = None) -> dict:
        """Optimal-execution order of 11 Dec, the hedge-leg controller: ONE decision of the hedge of a maker fill, re-solved from where it stands. Writes one HEDGE_ADAPTIVE row; returns it with
        `send` (the quantity to open now, on the hedge venue's lot) and `next_ns` (the next decision when something is left). Reads no price level or path: the inputs are the 30 s sigma of the hedge
        venue's mid (1 s changes; outright risk, amendment a), eta from the walk of the hedge side of the decision book (net of own unrefilled takes; venue_selector.book_eta; book_fit: N3a's
        depth form only past the displayed book), lambda = 3 eta0 / (sigma0^2 T0^2) (the parent controller's formula), the quantity left and the time left.
        The deadline is a limit, never a cost: time left = min(residual clock, the breaker's net-exposure limit, the parent's hedge deadline when the plan is a parent's) - round_trip_s, less the
        time since the clock start (the maker's venue execution time when the fill carried one, else local receipt; the row says which). The controller only proposes: a decision at or past the
        deadline, the last message of max_pieces, a rest below the venue's minimum, or any unknown input (status fallback: unknown is never zero) sends everything left now, which is today's
        single capped hedge. Each child is an ordinary chain: its cap, retries, unwind and residual clock are unchanged."""
        hp, st = self.hedge_policy, self.hedge_policy.adaptive_settings
        venue, inst_id, pid = spec["venue"], spec["instrument_id"], plan.parent_id
        inst = self.instruments.get(venue, inst_id, ts_ns)
        step, price = inst.quantity_step, spec.get("limit_price")
        min_qty = inst.min_quantity
        if inst.min_notional and price and step > 0:
            min_qty = max(min_qty, (inst.min_notional / Decimal(str(price)) / step).to_integral_value(rounding="ROUND_CEILING") * step)
        dt = float(st["dt_s"])
        limits = {}
        if self.residual_policy.max_residual_age_ns is not None:
            limits["residual_clock_s"] = self.residual_policy.max_residual_age_ns / 1e9
        if hp.adaptive_breaker_net_exposure_s is not None:
            limits["breaker_net_exposure_s"] = float(hp.adaptive_breaker_net_exposure_s)
        if self.parent_of_plan and pid in self.parent_of_plan and self.residual_policy.parent_hedge_deadline_ns is not None:
            limits["parent_hedge_deadline_s"] = self.residual_policy.parent_hedge_deadline_ns / 1e9
        deadline_s = (min(limits.values()) - float(st["round_trip_s"])) if limits else None
        left = None if deadline_s is None else deadline_s - (ts_ns - state["start_ns"]) / 1e9
        x = float(remaining)
        sigma = self._adaptive_vol.vol_abs(venue) if self._adaptive_vol is not None else None
        sigma_src = f"{venue} mid, 1 s changes over 30 s"
        book = self._decision_book(self._books.get((venue, inst_id)))
        buy = spec["side"] == Side.BUY                                   # a BUY hedge takes asks (lowest first), a SELL hedge takes bids (highest first)
        levels = sorted((book.asks if buy else book.bids).items(), key=lambda px: px[0] if buy else -px[0]) if (book is not None and book.bids and book.asks) else []
        mid = float((max(book.bids) + min(book.asks)) / 2) if levels else None
        eb = book_eta(levels, x, dt)
        eta, eta_from, fe = eb.get("eta"), "book_walk", None
        if st.get("eta_source") == "book_fit" and eb.get("status") == "short":
            df = st["depth_form"]
            fe = depth_form_eta(levels, x, dt, mid, b=float(df["b"]), delta=float(df["delta"]), band_bps=float(df["band_bps"]), qd_max=float(df["qd_max"]))
            eta, eta_from = fe.get("eta"), "depth_form"
        if st.get("fixed_inputs"):
            sigma, eta, sigma_src = float(st["sigma0"]), float(st["eta0"]), f"sigma0 (fixed_inputs; measured {sigma_src}: {sigma})"
        lam = 3.0 * float(st["eta0"]) / (float(st["sigma0"]) ** 2 * float(st["normal_horizon_s"]) ** 2)
        bc = adaptive_basis_check(st.get("eta0_basis"), sigma0_basis=st.get("sigma0_basis"), risk_basis="outright", dt_s=dt, venues=[venue], side="ask" if buy else "bid", delta=float(st.get("delta", 1.0)),
                                  eta_source=st.get("eta_source", "book"))       # G8 / G1e (Block G, 11 Dec): this decision's own basis (a BUY hedge walks asks)
        r: dict = {}
        if self.adaptive_enforce and bc["check"] != "matches":             # G8c: a venue the checks at start did not see: today's single hedge (a one-sided basis is refused at start)
            why, child = "eta0 basis does not match this decision (" + "; ".join(bc["mismatch"]) + "): everything left now, the fixed path", remaining
        elif left is None or left <= 0:
            why, child = "deadline: no time left before the hedge deadline (or no limit known): everything left now", remaining
        elif st.get("max_pieces") and state["pieces"] + 1 >= int(st["max_pieces"]):
            why, child = "max_pieces: the last message of this hedge takes everything left", remaining
        else:
            r = adaptive_child(x, left, dt, sigma, eta, lam, float(st.get("delta", 1.0)), kappa_tau_max=st.get("kappa_tau_max"), lot=float(step), min_child=float(min_qty),
                               prev=self._adaptive_prev.get(pid), change_band=float(st.get("change_band", 0.0)))
            if r["status"] != "ok":
                why, child = "fallback: " + r.get("reason", "") + " (the fixed schedule, fast: everything left now)", remaining
            else:
                self._adaptive_prev[pid] = {"sigma": r["inputs"]["sigma"], "eta": r["inputs"]["eta"], "kappa": r["kappa"]}
                child = (Decimal(str(r["child"])) / step).to_integral_value(rounding="ROUND_HALF_UP") * step if step > 0 else Decimal(str(r["child"]))
                child = min(max(child, min(min_qty if min_qty > 0 else step, remaining)), remaining)
                why = "controller"
                if child < remaining and remaining - child < max(min_qty, step):
                    why, child = "rest below the venue's minimum: everything left now", remaining
        self.adaptive_stats["decisions"] += 1
        self.adaptive_stats["ok" if r.get("status") == "ok" else "fallback"] += 1
        next_ns = None
        if child < remaining:
            next_ns = ts_ns + int(round(dt * 1e9))
            next_ns = min(next_ns, state["start_ns"] + int(deadline_s * 1e9))     # never past the deadline (cannot bind: a child below what is left means more than dt is left)
        rec = {"parent_id": pid, "mode": hp.adaptive_schedule, "decision": state["decision"], "status": r.get("status", "rule"), "binding": why, "risk_basis": "outright",
               "eta0_basis": {"stated": st.get("eta0_basis"), "own": bc["own"], "check": bc["check"], **({"mismatch": bc["mismatch"]} if bc["mismatch"] else {})},
               "sigma0_basis": {"stated": st.get("sigma0_basis"), "own": "outright", "check": bc["sigma0_check"]}, "path": bc["path"],
               "remaining": str(remaining), "send": str(child), "time_left_s": None if left is None else round(left, 6), "dt_s": dt, "deadline_s": deadline_s, "deadline_from": limits,
               "round_trip_s": float(st["round_trip_s"]), "clock_basis": state["clock_basis"], "clock_start_ts_ns": state["start_ns"], "sigma": sigma, "sigma_source": sigma_src,
               "eta_used": eta, "eta_from": eta_from, "eta_book": eb, **({"depth_form": fe} if fe is not None else {}), "lambda": lam,
               "lambda_from": {k: st[k] for k in ("eta0", "sigma0", "normal_horizon_s", "label")}, "min_quantity": str(min_qty), "lot": str(step), "next_ns": next_ns}
        if r.get("status") == "ok":
            rec.update(child_asked=r["child"], kappa=r["kappa"], k_discrete=r["k_discrete"], T_star_s=None if math.isinf(r["T_star_s"]) else r["T_star_s"], tau_s=r["tau_s"],
                       kappa_tau=r["kappa_tau"], notes=r["notes"])
        elif r:
            rec["reason"] = r.get("reason", "")
        rec["estimates"] = adaptive_estimates(st, eta=eta, eta_source=eta_from, sigma=sigma, sigma_source=sigma_src, risk_basis="outright", lam=lam, own=bc["own"])     # G3a (Block G, 11 Dec)
        if sent_fixed is not None:                                         # shadow: what the fixed path sent beside what the controller would send
            rec.update(sent_fixed=str(sent_fixed), differs=child != sent_fixed)
        state["decision"] += 1
        self.ledger.record("HEDGE_ADAPTIVE", ts_ns, **rec)
        return {**rec, "send": child}

    def _hedge_plan_dispatch(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder, delta: Decimal, ts_ns: int, dust_included: Decimal | None = None) -> bool:
        """8 Dec audit gap 7e (plan.enforce_scope plan): run the plan chooser on the hedge of this maker fill and SEND its winner when it needs another venue or chunks. Returns False when the winner is
        the fixed hedge venue in one shot (or there is none): the ordinary chain then runs, with the plan's cap tightening as before. Otherwise each venue piece is cut into the plan's chunks on that
        venue's lot; the first chunk of every piece opens now as a chain bound to its venue, the later chunks are scheduled rows due every chunk_interval_s, and each chain's cap is the plan's limit
        on that venue's tick grid (never looser than the rule's cap). Every chain's residual clock starts at this maker fill. What the plan cannot place on a lot is left unrequested (the next maker
        fill or the plan's unwind covers it), as the D4 split does. With dust carry on, the quantity is already requested (the dust rule counts it before the hedge) and anything the pieces cannot place on
        a lot makes the plan fall back to the ordinary chain (the dust balance stays the dust rule's)."""
        picked = self._hedge_open_chain(plan, spec, maker, delta, ts_ns, dry=True)
        if not picked or picked.get("chosen") is None or (picked.get("on_fixed_pair") or {}).get("dynamic_failure") not in ("PLAN_NEEDS_CHUNKS", "PLAN_NEEDS_OTHER_VENUES"):
            self.plan_stats["fixed_one_shot"] += 1
            return False
        won = next(c for c in picked["candidates"] if c["name"] == picked["chosen"])
        side, inst_id, n = spec["side"], spec["instrument_id"], int(won["chunks"])
        lots = {v: self.instruments.get(v, inst_id, ts_ns).quantity_step for v in won["pieces"]}
        pieces = {v: (Decimal(str(q)) / lots[v]).to_integral_value(rounding="ROUND_FLOOR") * lots[v] if lots[v] > 0 else Decimal(str(q)) for v, q in sorted(won["pieces"].items())}
        rest = delta - sum(pieces.values(), Decimal("0"))
        if rest > 0:                                              # what the books inside the cap could not fill goes to the venue with the finest lot (its IOC finds what it finds; the retries do the rest)
            fine = min(pieces, key=lambda v: (lots[v], v))
            add = (rest / lots[fine]).to_integral_value(rounding="ROUND_FLOOR") * lots[fine] if lots[fine] > 0 else rest
            pieces[fine] += add
        while sum(pieces.values(), Decimal("0")) > delta:         # float rounding never sends more than asked
            big = max(pieces, key=lambda v: (pieces[v], v))
            pieces[big] -= lots[big]
        pieces = {v: q for v, q in pieces.items() if q > 0}
        if not pieces or (self.dust_on and sum(pieces.values(), Decimal("0")) != delta):
            self.plan_stats["fixed_one_shot"] += 1
            return False
        limit = {v: limit_on_grid(side.value, Decimal(str(won["limit_price"])), self.instruments.get(v, inst_id, ts_ns).tick_size) for v in pieces}
        chunks: dict[str, list[Decimal]] = {}
        for v, q in pieces.items():
            each = (q / n / lots[v]).to_integral_value(rounding="ROUND_FLOOR") * lots[v] if lots[v] > 0 else q / n
            cut = [each] * (n - 1) + [q - each * (n - 1)]
            chunks[v] = [c for c in cut if c > 0]
        placed = sum(pieces.values(), Decimal("0"))
        interval_ns = int(round(float(picked.get("chunk_interval_s") or 0.0) * 1e9))
        self.plan_stats["dispatched"] += 1
        self.plan_stats["venue_pieces"] += len(pieces)
        self.ledger.record("HEDGE_PLAN_DISPATCH", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, quantity=str(delta), chosen=picked["chosen"],
                           reason=picked["on_fixed_pair"]["dynamic_failure"], chunks={v: [str(c) for c in cs] for v, cs in sorted(chunks.items())}, chunk_interval_s=float(picked.get("chunk_interval_s") or 0.0),
                           limit={v: str(x) for v, x in sorted(limit.items())}, unplaced=str(delta - placed), j_bps=won.get("j_bps"),
                           plan_choice=picked)                     # the decision that was SENT, every candidate and why (each piece's own chain row re-scores at its piece size, on its venue)
        if delta - placed > 0:
            self.plan_stats["below_lot"] += 1
        rows = []
        for v in sorted(chunks):
            bind = (v, inst_id, limit[v])                         # the piece's planned price is the plan's limit (a touch_slack rule still re-takes its cap from the touch; the tighter stands)
            for k, c in enumerate(chunks[v][1:], start=1):
                rows.append([ts_ns + k * interval_ns, c, ts_ns, bind, limit[v], self.dust_on])      # the last field: already requested (dust carry counts before the hedge)
                self.plan_stats["chunks_scheduled"] += 1
            if not self.dust_on:
                spec["requested_qty"] += chunks[v][0]
            self._hedge_open_chain(plan, spec, maker, chunks[v][0], ts_ns, opened_ts_ns=ts_ns, bind=bind, reason="enforced plan", plan_limit=limit[v],
                                   dust_included=dust_included if v == min(chunks) else None)
        if rows:
            self._hedge_sched.setdefault(plan.parent_id, []).extend(rows)
            self._hedge_sched[plan.parent_id].sort(key=lambda r: (r[0], r[3][0]))
            self._hedge_schedule_open_due(plan, spec, ts_ns)
        return True

    def _hedge_open_chain(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder | None, delta: Decimal, ts_ns: int, dust_included: Decimal | None = None,
                          opened_ts_ns: int | None = None, bind: tuple[str, str, Decimal] | None = None, reason: str | None = None, plan_limit: Decimal | None = None,
                          dry: bool = False) -> dict | None:
        """Open one hedge chain for `delta` and try to send it. `dust_included` (dust carry only) is the signed carried exposure taken into this hedge; `maker` is None for the hedge of the carried balance alone (the dust host plan).
        `bind` (D4 split only): (venue, instrument, planned price) of this piece; the chain then hedges there instead of on the spec's venue.
        8 Dec gap 7e: `plan_limit` = the enforced plan's price limit for this piece (the chain's cap is never looser); `dry` = run the plan chooser only and return its plan_choice (no chain, no record, nothing sent)."""
        seq = spec["chain_seq"]
        if not dry:
            spec["chain_seq"] = seq + 1
        chain = HedgeLifecycle(
            chain_id=stable_id("hedge-chain", plan.parent_id, seq), exposure_qty=float(delta), retry_limit=self.hedge_policy.retry_limit,
            unwind_attempt_limit=max(1, self.residual_policy.max_unwind_attempts), max_residual_age_s=self.residual_policy.max_residual_age_ns / 1e9,
            query_attempt_limit=self.order_timeout_policy.max_queries, opened_ts=(ts_ns if opened_ts_ns is None else opened_ts_ns) / 1e9)
        clock = {}
        if self.residual_policy.clock_from_venue_time and maker is not None and opened_ts_ns in (None, ts_ns):     # Step 1e: a chain opened by a maker fill in this update (not a scheduled piece or a later round)
            m = self._maker_exec
            start = m[2] if (m is not None and m[0] == plan.parent_id and m[1] == ts_ns) else ts_ns
            chain.opened_ts = start / 1e9
            clock = {"clock_basis": "venue_execution_time" if start < ts_ns else "local_receipt", "clock_start_ts_ns": start, "notification_delay_ns": ts_ns - start}
        if bind is not None:
            chain.venue, chain.instrument_id, chain.planned_limit = bind[0], bind[1], str(bind[2])
        if not dry:
            self.hedge_chains.setdefault(plan.parent_id, {})[chain.chain_id] = chain
            self._pair_touch(plan.parent_id)
            self._chain_children[chain.chain_id] = []
        if plan_limit is not None:
            self._chain_plan[chain.chain_id] = plan_limit          # read by _hedge_cap_value: tighten only
        extra = {"dust_included": str(dust_included)} if dust_included else {}
        if bind is not None:
            extra.update(venue=bind[0], instrument_id=bind[1])
        if plan_limit is not None:
            extra.update(plan_limit=str(plan_limit))
        if not dry:
            if self.stage_hook is not None:                       # batch 6 (Step 13c): the host's processing time from the maker fill's chain to its first hedge send
                self._hedge_path_t0[chain.chain_id] = (time.perf_counter_ns(), ts_ns)
            self.ledger.record("HEDGE_CHAIN_OPENED", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, exposure_qty=str(delta),
                           maker_order_id=maker.order_id if maker is not None else "", maker_filled=str(maker.filled_quantity) if maker is not None else "0", **extra, **clock)
        if self.hedge_policy.full_book_cost == "record" or self.hedge_policy.cost_estimate == "record" or self.hedge_policy.plan_choice != "off":
            cost = partial(self._hedge_cost_record, plan, spec, maker, delta, ts_ns, chain, bind, plan_limit, dry)
            if dry or not self._cost_record_can_wait():
                picked = cost()
                if dry:
                    return picked
            else:
                self._after_send.append(("cost", ts_ns, cost))
        if dry:
            return None
        self._hedge_move(plan, chain, HedgeState.HEDGE_PENDING, ts_ns, reason or ("maker fill" if maker is not None else "carried dust"))
        if self.observer is not None:
            view = self._chain_spec(spec, chain)
            if dust_included:
                self.observer.chain_opened(plan, chain.chain_id, maker, view, delta, ts_ns / 1e9, dust_included=float(abs(dust_included)))
            else:
                self.observer.chain_opened(plan, chain.chain_id, maker, view, delta, ts_ns / 1e9)
        try:
            self._hedge_try_dispatch(plan, spec, chain, ts_ns)
        finally:
            self._write_after_send()                              # a hedge that was not handed over (held, refused)

    def _hedge_cost_record(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder | None, delta: Decimal, ts_ns: int, chain: HedgeLifecycle, bind: tuple[str, str, Decimal] | None,
                           plan_limit: Decimal | None, dry: bool) -> dict | None:
        """The HEDGE_CHAIN_BOOK_COST row of one hedge (and the plan chooser, whose choice it returns on a dry run). Until 31 Dec the middle part of _hedge_open_chain."""
        # Build instructions of 7 Dec, Steps 3b to 3d, 5c/5d and 7. Record only, except the one value an ENFORCED plan leaves in _chain_plan (the cap of this chain's hedge, tighten only).
        side, view = spec["side"], self._chain_spec(spec, chain)
        buy, consumed_side = side == Side.BUY, ("ask" if side == Side.BUY else "bid")
        names = [(view["venue"], view["instrument_id"])] if bind is not None else sorted(k for k in self._books if k[1] == spec["instrument_id"] and (maker is None or k[0] != maker.venue))
        notional_cap, takers, refused, caps, shown, gap_class, gap_cut, steps = dict(self.hedge_policy.split_max_notional), [], {}, {}, {}, {}, {}, {}
        depth_k: dict = {}
        gap_refused: dict = {}                                # Step 3c (8 Dec): venue -> {class, quantity_beyond_gap} where a hole older than 1 s cut the size inside the cap
        whole, rules = {}, {}                                 # Step 7: each venue's levels on the consumed side before any cap (after the hole rule), and its lot and minimums
        for v, i in names:
            book = self._books.get((v, i))
            why = self._hedge_dispatch_refusal({"venue": v, "instrument_id": i}, ts_ns)
            if book is not None and book.bids and book.asks and max(book.bids) >= min(book.asks):
                why = "hedge_book_crossed"
            try:
                inst = self.instruments.get(v, i, ts_ns)
            except ValueError:
                inst, why = None, why or "instrument_unknown"
            if why is not None:
                refused[v] = why
                continue
            dbook = self._decision_book(book)                 # 3b, the one depth source: the book the hedge cap reads, net of our own withheld takes when OWN-1 is on
            levels = sorted(dbook.asks.items()) if buy else sorted(dbook.bids.items(), reverse=True)
            if not levels:
                refused[v] = "no_depth_left_net_of_own_takes"
                continue
            cap = self._hedge_cap_value(plan, chain, dict(view, venue=v, instrument_id=i), dbook, levels[0][0], delta, ts_ns, 0, record=False)
            if self.impact_model is not None:                 # Step 5c (8 Dec): the curve's depth input, displayed depth within depth_k_bps of the touch on the decision book
                edge = levels[0][0] * (Decimal(1) + (1 if buy else -1) * Decimal(str(self.impact_model[1])) / Decimal(10000))
                depth_k[v] = float(sum(q for p, q in levels if (p <= edge if buy else p >= edge)))
            inside = [(float(p), float(q)) for p, q in levels if (p <= cap if buy else p >= cap)]
            caps[v], shown[v], steps[v] = str(cap), sum(q for _, q in inside), inst.quantity_step
            gap = self.depth_gap_of(v, consumed_side, ts_ns / 1e9, self._books) if self.depth_gap_of is not None else None
            if gap is not None and gap.get("status") == "GAP":
                gap_class[v] = gap.get("persistence")
                if gap_class[v] not in (None, "<1s") and gap.get("depth") is not None:      # a hole older than 1 s (ASSUMED 7 Dec, the hole rule's hole_persistence_s): only the size before it is usable
                    gap_cut[v], room, kept = float(gap["depth"]), float(gap["depth"]), []
                    for p, q in inside:
                        if room <= 1e-12:
                            break
                        kept.append((p, min(q, room)))
                        room -= min(q, room)
                    inside = kept
                    beyond = shown[v] - sum(q for _, q in inside)
                    if beyond > 1e-12:                        # Step 3c (8 Dec): the size beyond a hole is refused with its reason, never a silent partial
                        gap_refused[v] = {"class": gap_class[v], "quantity_beyond_gap": round(beyond, 9)}
            takers.append(TakerVenue(v, True, float(inst.taker_fee_bps or 0), tuple(inside), notional_cap.get(v, float("inf"))))
            if self.hedge_policy.plan_choice != "off":
                flat, room = [], gap_cut.get(v, float("inf"))
                for p, q in levels:                           # the same hole rule as above: only the size before a hole older than 1 s is usable
                    if room <= 1e-12:
                        break
                    flat.append((float(p), min(float(q), room)))
                    room -= min(float(q), room)
                whole[v], rules[v] = (float(inst.taker_fee_bps or 0), flat), (float(inst.quantity_step), float(inst.min_quantity), float(inst.min_notional))
        res = split_taker(side.value.lower(), float(delta), takers)
        on_lot = {v: ((Decimal(str(round(q, 9))) / steps[v]).to_integral_value(rounding="ROUND_FLOOR") * steps[v] if steps[v] > 0 else Decimal(str(round(q, 9)))) for v, q in res.allocation.items()}
        number = lambda x: None if x != x else x              # NaN (nothing filled) is written as null, never as a number
        estimate = {}
        if self.hedge_policy.cost_estimate == "record":       # Step 5c: three predictions kept apart (static walk, arrival cost, impact), each a number or {"missing": why}, with a confidence
            pol, missing = self.hedge_policy, (lambda why: {"missing": why})
            filled, notional = res.quantity - res.unfilled, sum(got["quantity"] * got["average_price"] for got in res.per_venue.values())
            by_venue = {v: (pol.cost_table.row_for(Decimal(str(round(got["quantity"], 9))), "all", v, now_s=ts_ns / 1e9, max_age_s=pol.cost_table_max_age_s) if pol.cost_table is not None
                            else {"arrival_bps": missing("no arrival-cost table is configured"), "confidence": "insufficient"}) for v, got in sorted(res.per_venue.items())}
            worst = ("fitted", "assumed", "stale", "insufficient")
            estimate = {"estimate": {
                "static_walk_bps": ((notional / filled - res.far_touch) / res.far_touch * 1e4 * (1 if buy else -1) + 0.0) if filled > 1e-12 and res.far_touch == res.far_touch
                else missing("no venue could be walked"),
                "fee_bps": sum(got["fee"] for got in res.per_venue.values()) / notional * 1e4 if notional > 0 else missing("no venue could be walked"),
                "arrival_bps": {v: e["arrival_bps"] for v, e in by_venue.items()}, "arrival_samples": {v: e["samples"] for v, e in by_venue.items() if "samples" in e},
                "arrival_size_max_base": {v: e["size_max_base"] for v, e in by_venue.items() if "size_max_base" in e},
                "impact_bps": self._estimate_impact(res, depth_k, missing),
                "latency_used_s": ({"value": pol.latency_s, "status": "assumed", "delay_basis": pol.cost_table.delay_basis if pol.cost_table is not None else None} if pol.latency_s > 0
                                   else missing("execution.hedge.latency_s is not set")),
                "confidence": {**{v: e["confidence"] for v, e in by_venue.items()}, "overall": max((e["confidence"] for e in by_venue.values()), key=worst.index, default="insufficient")},
                **self._estimate_regime_cells(res, maker, ts_ns, missing, shown=shown, names=names),
                **self._estimate_contract(res, float(delta), view, ts_ns, missing)}}
        if self.hedge_policy.plan_choice != "off":            # Step 7a to 7c, 7e: the candidate plans of this hedge, scored; every candidate, the winner and why go on the row
            pol, cfg, sgn = self.hedge_policy, self.hedge_policy.plan, (1.0 if buy else -1.0)
            more = self.hedge_venue_reasons(side.value.lower(), float(delta), ts_ns) if self.hedge_venue_reasons is not None else {}
            dropped = {**{v: [w] for v, w in refused.items()}, **{v: list(w) for v, w in sorted(more.items()) if w and v in whole}}
            best = [lv[0][0] for _, lv in whole.values() if lv]
            edge = ((min(best) if buy else max(best)) * (1.0 + sgn * max(cfg["caps_bps"]) / 1e4)) if best else 0.0
            venues_in = [{"venue": v, "taker_bps": fee, "levels": [list(x) for i, x in enumerate(lv) if i == 0 or sgn * x[0] <= sgn * edge + 1e-12],      # nothing beyond the widest cap can be in a plan
                          "max_notional": notional_cap.get(v)} for v, (fee, lv) in sorted(whole.items())]
            arrival = ({v: pol.cost_table.row_for(delta, "all", v, now_s=ts_ns / 1e9, max_age_s=pol.cost_table_max_age_s) for v in whole} if pol.cost_table is not None else {})
            asked = {"caps_bps": list(cfg["caps_bps"]), "chunks": list(cfg.get("chunks", [1])), "chunk_interval_s": float(cfg.get("chunk_interval_s", 0.0)), "deadline_s": float(cfg["deadline_s"]),
                     "latency_s": float(pol.latency_s), "weights": dict(cfg["weights"]), "arrival": arrival, "dropped": dropped, "fixed_hedge": view["venue"]}
            if cfg.get("risk_pricing"):                       # 10 Dec (plan, "The decision objective"): sigma from the hedge venue's 1 s mid changes, the exposure's age from its residual clock
                vols = list(self._vol_1s.get(view["venue"], ()))
                since = plan.residual_since_ts_ns / 1e9 if plan.residual_since_ts_ns is not None else chain.opened_ts
                asked["risk_pricing"] = {"z": float(cfg["risk_pricing"]["z"]), "half_life_s": float(cfg["risk_pricing"]["half_life_s"]), "age_s": max(0.0, ts_ns / 1e9 - since),
                                         **({"sigma_bps_per_sqrt_s": math.sqrt(sum(x * x for x in vols) / len(vols))} if len(vols) >= 10
                                            else {"missing": f"fewer than 10 one-second samples of {view['venue']} ({len(vols)})"})}
            given = {"maker_venue": maker.venue if maker is not None else "", "maker_instrument": maker.instrument_id if maker is not None else "", "side": side.value.lower(),
                     "quantity": float(delta), "venues": venues_in, "rules": {v: list(r) for v, r in sorted(rules.items())}, "plans": asked}
            picked = split_hedge(given["maker_venue"], given["maker_instrument"], given["side"], given["quantity"],
                                 [TakerVenue(x["venue"], True, x["taker_bps"], tuple(tuple(lv) for lv in x["levels"]), float("inf") if x["max_notional"] is None else x["max_notional"]) for x in venues_in],
                                 None, {v: tuple(r) for v, r in rules.items()}, plans=asked)["plan_choice"]
            estimate = {**estimate, "plan_mode": pol.plan_choice, "plan_choice": picked}
            if dry:
                return picked
            self._chain_plan_record[chain.chain_id] = {"inputs": given, "choice": picked}
            if plan_limit is not None:                        # 8 Dec gap 7e: a piece of an enforced plan; its limit was set when the plan was dispatched
                estimate["plan_enforced"] = {"limit": str(min(Decimal(caps[view["venue"]]), plan_limit) if buy else max(Decimal(caps[view["venue"]]), plan_limit)) if view["venue"] in caps
                                             else str(plan_limit), "rule_cap": caps.get(view["venue"]), "dispatched": True}
            elif pol.plan_choice == "enforce" and picked["on_fixed_pair"]["reason"] == "DYNAMIC_CHOICE" and view["venue"] in caps:
                won = next(c for c in picked["candidates"] if c["name"] == picked["chosen"])
                grid = limit_on_grid(side.value, Decimal(str(won["limit_price"])), self.instruments.get(view["venue"], view["instrument_id"]).tick_size)
                rule = Decimal(caps[view["venue"]])
                self._chain_plan[chain.chain_id] = grid       # read by _hedge_cap_value: the chain's cap is never looser than the plan's, and the plan never loosens the rule's
                estimate["plan_enforced"] = {"limit": str(min(rule, grid) if buy else max(rule, grid)), "rule_cap": str(rule)}
        self.ledger.record("HEDGE_CHAIN_BOOK_COST", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, side=side.value, quantity=str(delta), venues=[t.venue for t in takers],
                           refused_venues=refused, cap=caps, displayed_inside_cap=shown, gap_class=gap_class, gap_cut=gap_cut, own_take_net=self.net_book is not None,
                           expected_quantity=res.quantity - res.unfilled, remainder=res.unfilled,
                           refusal=("DEPTH_GAP" if res.refusal == "DEPTH_SHORT" and gap_refused else res.refusal), gap_refused=gap_refused, average_price_after_fee=number(res.average_effective_price),
                           far_touch=number(res.far_touch), per_venue=res.per_venue, levels_consumed=[list(x) for x in res.levels_consumed],
                           quantity_on_lot={v: str(q) for v, q in sorted(on_lot.items())}, remainder_on_lot=str(delta - sum(on_lot.values(), Decimal("0"))), **estimate)

    def _cost_record_can_wait(self) -> bool:
        """31 Dec (oms.hedge_records_after_send): only when nothing between here and the end of the hand-over can change what the cost record reads (a simulated venue takes our own size out of net_book, a
        refresh changes the book under hedge_lag_cap) and no decision reads what it leaves (the plan chooser, the counters of the IOC policy)."""
        pol = self.hedge_policy
        return self.residual_policy.hedge_records_after_send and pol.plan_choice == "off" and pol.ioc is None and self.net_book is None and self.hedge_lag_cap is None

    def _write_after_send(self) -> None:
        """31 Dec: the records that wait for the hand-over of a hedge, written with the same inputs. It is called before any order's state changes. An error in one is put on record and stops nothing,
        not even when that cannot be written either: the order has left, and its answer is still to be booked."""
        while self._after_send:
            name, ts_ns, write = self._after_send.pop(0)
            try:
                write()
            except Exception as exc:
                self.realism_counters["hedge_record_errors"] = self.realism_counters.get("hedge_record_errors", 0) + 1
                try:
                    self.ledger.record("HEDGE_RECORD_FAILED", ts_ns, record=name, reason=f"{type(exc).__name__}: {exc}")
                except Exception:
                    pass                                              # counted above; the row is in memory, its file failed

    def _estimate_impact(self, res, depth_k: dict, missing) -> Any:
        """Step 5c (8 Dec): the incremental-impact prediction of the hedge-cost estimate, per venue of the walk: the level-2 curve's PEAK mid move for that venue's quantity (a PROXY fitted on
        public flow, not on own orders), with where the size lies against the fit's range. The book walk is charged apart (static_walk_bps); this term is only the move the curve adds."""
        if self.impact_model is None:
            return missing("no impact curve in this run (a replay sets one with impact level 2 or 3)")
        model, _bps, label = self.impact_model
        out = {}
        for v, got in sorted(res.per_venue.items()):
            q, dk = float(got["quantity"]), depth_k.get(v)
            if q <= 1e-12:
                continue
            peak = model.peak_mid_move_bps(q, depth_k=dk, count=False)
            out[v] = ({"peak_bps": peak, "depth_k": dk, "range": model.range_status(q, q / dk) if dk else "no_depth", "form": model.cfg.form, "label": label}
                      if peak is not None else missing(f"the curve has no input for {v} (depth within the band {dk})"))
        return out or missing("no venue was walked")

    def _estimate_contract(self, res, qty: float, view: dict, ts_ns: int, missing) -> dict:
        """8 Dec gaps, batch 5 (the Implementation Plan's hedge_cost_estimate result contract): the fields the Step 5c estimate lacked, each a number with its basis and confidence, or
        {"missing": why}. completion probability: the static walk's share inside the caps (displayed depth only: no survival, latency or refill). failure probability: this session's hedge
        chains whose first result was a failure (UNWINDING / ESCALATED / FAILED before HEDGED), with the count. residual risk: z sigma sqrt(T) q P, z = 1.645 (one-sided 95%, ASSUMED), sigma =
        the RMS of the hedge venue's last 60 one-second mid changes, T = the residual clock, q = the remainder the walk could not place, P = the hedge venue's mid. capital cost: the hedge
        notional x the owner's rate (execution.hedge.capital_rate_bps_per_day) over the residual clock. funding: not in a hedge of seconds (the pair's funding is the parent's, funding.py).
        request: the books the walk read (sequence, event id, exchange and receive time, age), the deadline, and the model versions. Record only."""
        pol, v = self.hedge_policy, view["venue"]
        clock_s = self.residual_policy.max_residual_age_ns / 1e9
        out: dict = {}
        out["completion_probability"] = ({"value": (res.quantity - res.unfilled) / qty, "basis": "static walk: displayed depth inside the caps at the decision; no survival, latency or refill",
                                          "confidence": "assumed"} if qty > 0 else missing("no quantity"))
        done = list(self._chain_first_result.values())
        out["failure_probability"] = ({"value": done.count("failed") / len(done), "chains": len(done), "basis": "this session's hedge chains, first result", "confidence": "session_empirical"}
                                      if done else missing("no hedge chain of this session has a result yet"))
        b = self._books.get((v, view["instrument_id"])) if isinstance(self._books, dict) else None
        vols = list(self._vol_1s.get(v, ()))
        mid = float((b.best_bid + b.best_ask) / 2) if b is not None and b.bids and b.asks else None
        if len(vols) < 10 or mid is None:
            out["residual_risk_usd"] = missing(f"fewer than 10 one-second samples of {v} ({len(vols)})" if mid is not None else f"no two-sided {v} book")
        else:
            sigma_bps = math.sqrt(sum(x * x for x in vols) / len(vols))
            out["residual_risk_usd"] = {"value": 1.645 * sigma_bps / 1e4 * math.sqrt(clock_s) * float(res.unfilled) * mid, "z": 1.645, "sigma_bps_per_sqrt_s": sigma_bps, "samples": len(vols),
                                        "horizon_s": clock_s, "quantity": float(res.unfilled), "confidence": "assumed"}
        notional = sum(got["quantity"] * got["average_price"] for got in res.per_venue.values())
        out["capital_cost_usd"] = ({"value": notional * pol.capital_rate_bps_per_day / 1e4 * clock_s / 86400.0, "rate_bps_per_day": pol.capital_rate_bps_per_day, "horizon_s": clock_s,
                                    "confidence": "assumed"} if pol.capital_rate_bps_per_day is not None else missing("execution.hedge.capital_rate_bps_per_day is not set (the owner's rate)"))
        out["funding_usd"] = missing("a hedge holds for seconds; the pair's funding is in the parent's economics (funding.py)")
        books = {}
        for (bv, bi), bk in sorted(self._books.items()) if isinstance(self._books, dict) else ():
            if bv in res.per_venue or bv == v:
                rcv = getattr(bk, "last_receive_ts_ns", None)
                books[bv] = {"sequence": getattr(bk, "sequence", None), "event_id": getattr(bk, "last_event_id", None), "exchange_ts_ns": getattr(bk, "last_exchange_ts_ns", None),
                             "receive_ts_ns": rcv, "age_ms": round((ts_ns - rcv) / 1e6, 3) if rcv is not None else None}
        t = pol.cost_table
        out["request"] = {"books": books, "deadline_s": clock_s,
                          "model": {"cost_table": {"sha256": t.sha256, "fit_end_ts": t.fit_end_ts} if t is not None else None,
                                    "impact": {"label": str(self.impact_model[2])} if self.impact_model is not None else None},
                          "margin": missing("the OMS does not read margin at a hedge decision (the session's margin check does)")}
        return out

    def _estimate_regime_cells(self, res, maker, ts_ns: int, missing, *, shown=None, names=()) -> dict:
        """Step 5c (8 Dec): the maker venue's regime now (its once-a-second sample, bucketed by the table's own cuts) and, per venue of the walk, the arrival-cost cell of each regime dimension
        beside the "all" cell. Empty when the table has no regime cuts (the estimate as before).
        10 Dec (plan Tier 2): when the table also carries cells of metrics.ARRIVAL_FEATURES, each venue's own buckets at this decision (its allocated size over its depth inside the cap,
        `shown`; its book's age since the last local receive; the UTC hour block) and the cell of each, with the same fallback to "all". Record only."""
        from .metrics import ARRIVAL_FEATURES
        table = self.hedge_policy.cost_table
        if table is None:
            return {}
        out = self._estimate_feature_cells(table, res, ts_ns, shown or {}, dict(names)) if any(r[1].partition(":")[0] in ARRIVAL_FEATURES for r in table.arrival) else {}
        if not table.regime_boundaries:
            return out
        return {**out, **self._estimate_regime_tercile_cells(table, res, maker, ts_ns, missing)}

    def _estimate_feature_cells(self, table, res, ts_ns: int, shown: dict, instrument_of: dict) -> dict:
        from .metrics import arrival_features
        feats, cells = {}, {}
        for v, got in sorted(res.per_venue.items()):
            book = self._books.get((v, instrument_of.get(v)))
            seen = getattr(book, "last_receive_ts_ns", None) if book is not None else None
            age = (ts_ns - seen) / 1e9 if seen is not None else None
            feats[v] = arrival_features(got["quantity"], shown.get(v), age, ts_ns / 1e9)
            cells[v] = {f"{d}:{b}": table.row_for(Decimal(str(round(got["quantity"], 9))), f"{d}:{b}", v, now_s=ts_ns / 1e9, max_age_s=self.hedge_policy.cost_table_max_age_s, fallback_to_all=True)
                        for d, b in feats[v].items() if b != "unbucketed"}
        return {"arrival_features": feats, "arrival_by_feature": cells}

    def _estimate_regime_tercile_cells(self, table, res, maker, ts_ns: int, missing) -> dict:
        from .metrics import REGIME_DIMS, regime_bucket
        now = self._regime_now.get(maker.venue) if maker is not None else None
        if now is None or now[0] < ts_ns // 1_000_000_000 - 1:
            return {"regime": missing("no regime sample of the maker venue in the last second")}
        regime = {d: regime_bucket(now[2][i], table.regime_boundaries.get(d)) for i, d in enumerate(REGIME_DIMS)}
        cells = {v: {f"{d}:{b}": table.row_for(Decimal(str(round(got["quantity"], 9))), f"{d}:{b}", v, now_s=ts_ns / 1e9, max_age_s=self.hedge_policy.cost_table_max_age_s, fallback_to_all=True)
                     for d, b in regime.items() if b != "unbucketed"} for v, got in sorted(res.per_venue.items())}
        return {"regime": regime, "regime_sample": {"volatility_bps": now[2][0], "spread_bps": now[2][1], "liquidity": now[2][2], "second": now[0]}, "arrival_by_regime": cells}

    @staticmethod
    def _chain_spec(spec: dict[str, Any], chain: HedgeLifecycle | None) -> dict[str, Any]:
        """D4: the hedge spec as one chain sees it. A chain bound to a split venue reads its own venue, contract and planned price; every other chain reads the plan's spec itself. A READ-ONLY view: what the
        plan's spec counts (requested_qty, chain_seq, lot_residual) is written to the plan's own spec, never to this copy."""
        if chain is None or not chain.venue:
            return spec
        return dict(spec, venue=chain.venue, instrument_id=chain.instrument_id, limit_price=Decimal(chain.planned_limit) if chain.planned_limit else spec["limit_price"])

    # ------------------------------------------------------------------------------------------------------------------
    # D4 SPLIT HEDGE (owner 26 Nov "Yes, build D4"; HedgePolicy.split_venues, OFF = empty). The hedge of a maker fill is cut across the split venues (the maker's own contract excluded) by
    # ems.venue_selector.split_hedge, each piece on its venue's lot and minimums, and each piece opens as an ORDINARY hedge chain bound to its venue (same cap rule re-taken from that venue's touch, same
    # retries, unwind and residual clock, which starts at the maker fill). The plan has ONE parent residual: once every piece's chain has settled (hedged, or out of its own retries), settle_split_hedge
    # decides: HEDGED; RETRY the residual on the venues neither failed nor correlated with a failure (new chains, the same residual clock); or UNWIND (the plan's ordinary unwind). An escalation (breaker,
    # residual age, unknown state) of any piece escalates the plan as today. After a restart no piece is re-split: what is left goes to the unwind.
    # ------------------------------------------------------------------------------------------------------------------
    def _split_venues(self, spec: dict[str, Any]) -> list[tuple[str, str]]:
        return [(v, i) for v, i in spec["split"]["venues"]]

    def _hedge_split_for_fill(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder, ts_ns: int) -> None:
        """The lot rule of a split (plan, Lots and retries): the parent target is floored to the COARSEST lot among the split venues, so every venue's piece can be on its own lot; the part-lot residual is
        carried to the next maker fill and alarmed as today, with that coarsest lot."""
        venues = self._split_venues(spec)
        filled = min(self._lineage_filled(plan, maker), spec["max_qty"])
        lot = max(self.instruments.get(v, i, ts_ns).quantity_step for v, i in venues)
        target = (filled / lot).to_integral_value(rounding="ROUND_FLOOR") * lot if lot > 0 else filled
        residual = filled - target
        if residual != spec.get("lot_residual", Decimal("0")):
            spec["lot_residual"] = residual
            if residual > 0:
                self.realism_counters["hedge_lot_residual"] = self.realism_counters.get("hedge_lot_residual", 0) + 1
                self.ledger.record("HEDGE_LOT_RESIDUAL", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, venue="SPLIT", maker_filled=str(maker.filled_quantity),
                                   hedged_target=str(target), residual=str(residual), lot=str(lot))
                total = abs(self.carried_residual_base(exclude=plan)) + residual
                if lot > 0 and total >= lot and self.lot_residual_alarm is None:
                    self.lot_residual_alarm = {"ts_ns": ts_ns, "venue": "SPLIT", "total_residual_base": str(total), "lot": str(lot), "parent_id": plan.parent_id}
                    self.ledger.record("HEDGE_LOT_RESIDUAL_ALARM", ts_ns, persistent=True, **{k: v for k, v in self.lot_residual_alarm.items() if k != "ts_ns"})
        delta = target - spec["requested_qty"]
        if delta <= 0:
            return
        self._hedge_split_start(plan, spec, maker, delta, ts_ns, venues, opened_ts_ns=ts_ns, round_no=0)

    def _hedge_split_start(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder | None, qty: Decimal, ts_ns: int, venues: list[tuple[str, str]], *, opened_ts_ns: int,
                           round_no: int) -> Decimal:
        """Cut `qty` across `venues` and open one bound chain per piece. Returns the quantity placed (the rest is below every venue's lot or minimum: it stays out of requested_qty, so the next maker fill or
        the plan's unwind covers it)."""
        side = spec["side"]
        takers, rules, instruments, touch = [], {}, {}, {}
        cap = dict(self.hedge_policy.split_max_notional)                       # EMS 4 Dec step 11: a venue's notional limit for one hedge order (empty = none)
        for v, i in venues:
            inst = self.instruments.get(v, i, ts_ns)
            book = self._decision_book(self._books.get((v, i)))            # Step 3b (7 Dec), one depth source: the book the hedge cap reads (net of our own withheld takes under OWN-1; the public book itself otherwise)
            ok = self._hedge_dispatch_refusal({"venue": v, "instrument_id": i}, ts_ns) is None
            levels = (sorted(book.asks.items()) if side == Side.BUY else sorted(book.bids.items(), reverse=True)) if ok else []
            if ok and levels:                                               # a side wholly taken by us (OWN-1 only) has no touch: the venue takes no piece
                touch[v] = levels[0][0]
            takers.append(TakerVenue(v, ok, float(inst.taker_fee_bps or 0), tuple((float(p), float(q)) for p, q in levels), cap.get(v, float("inf"))))
            rules[v] = (float(inst.quantity_step), float(inst.min_quantity), float(inst.min_notional or 0))
            instruments[v] = i
        res = split_hedge(maker.venue if maker is not None else "", maker.instrument_id if maker is not None else "", side.value.lower(), float(qty), takers, instruments, rules,
                          walk_cost=self.hedge_policy.split_walk_cost)
        pieces: dict[str, Decimal] = {}
        for v, q in res["pieces"].items():
            step = self.instruments.get(v, instruments[v], ts_ns).quantity_step
            d = (Decimal(str(q)) / step).to_integral_value(rounding="ROUND_HALF_EVEN") * step if step > 0 else Decimal(str(q))
            if d > 0:
                pieces[v] = d
        while pieces and sum(pieces.values(), Decimal("0")) > qty:              # float rounding never sends more than asked: the largest piece gives back one lot
            big = max(pieces, key=lambda n: (pieces[n], n))
            pieces[big] -= self.instruments.get(big, instruments[big], ts_ns).quantity_step
            if pieces[big] <= 0:
                del pieces[big]
        held = False
        if not pieces and venues and not touch:                                 # no split venue has a usable book now: the whole quantity waits on the first split venue (HELD until its book is valid, as today)
            v0, i0 = venues[0]
            pieces, held = {v0: qty}, True
            self.split_stats["no_usable_venue"] += 1
        placed = sum(pieces.values(), Decimal("0"))
        self.split_stats["splits"] += 1
        self.split_stats["pieces"] += len(pieces)
        if len(pieces) == 1:
            self.split_stats["one_venue"] += 1
        self.ledger.record("HEDGE_SPLIT", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id if maker is not None else "", quantity=str(qty), round=round_no,
                           pieces={v: str(q) for v, q in sorted(pieces.items())}, unplaced=str(qty - placed), excluded=list(res["excluded"]),
                           reason="NO_USABLE_VENUE_HELD" if held else res["reason"], venues=[v for v, _ in venues],
                           **({"max_notional": {v: c for v, c in sorted(cap.items()) if v in {n for n, _ in venues}}} if cap else {}))
        if qty - placed > 0:
            self.split_stats["below_minimum"] += 1
            self.ledger.record("HEDGE_SPLIT_BELOW_MINIMUM", ts_ns, parent_id=plan.parent_id, quantity=str(qty - placed), round=round_no,
                               reason="below every split venue's lot or minimum: not sent (the next maker fill or the plan's unwind covers it)")
        if round_no == 0:
            spec["requested_qty"] += placed                                       # requested BEFORE any piece is sent (as 9B): every HEDGE_CHAIN event persists it, so a restart sees the parent quantity
        why = "maker fill (split)" if round_no == 0 else f"split retry round {round_no}"
        for v in sorted(pieces):                                                # deterministic order: by venue name
            planned = touch.get(v, spec["limit_price"])
            self._hedge_open_chain(plan, spec, maker, pieces[v], ts_ns, opened_ts_ns=opened_ts_ns, bind=(v, instruments[v], planned), reason=why)
        return placed

    def _split_escalated(self, chain: HedgeLifecycle) -> bool:
        return any(e.get("to") == HedgeState.ESCALATED.value for e in chain.events)

    def _split_settled(self, plan: ParentPlan, spec: dict[str, Any], chains: list[HedgeLifecycle]) -> bool:
        """_fill_triggered_settled for a split plan. An escalation of any piece settles the plan as today (the residual goes to the unwind). A piece that ran out of its own retries does NOT: it waits for
        the split settlement (_hedge_split_settle), which hands its residual to a retry or decides the unwind."""
        pid = plan.parent_id
        handed = self._split_handed.get(pid, set())
        if any(c.state in (HedgeState.ESCALATED, HedgeState.FAILED) for c in chains):
            return True
        if any(c.state is HedgeState.UNWINDING and c.chain_id not in handed and self._split_escalated(c) for c in chains):
            return True
        if pid in self._split_unwind:
            return True
        maker = next((o for o in plan.children if o.order_id == spec["maker_order_id"]), None)
        maker_done = maker is not None and maker.state in TERMINAL_ORDER_STATES and maker.state != OrderState.TIMED_OUT
        return maker_done and not any(c.state in self._CHAIN_OPEN or (c.state is HedgeState.UNWINDING and c.chain_id not in handed) for c in chains)

    def _hedge_split_settle(self, plan: ParentPlan, spec: dict[str, Any], ts_ns: int) -> None:
        """settle_split_hedge, once every piece's chain has settled and at least one ran out of its own retries. Fills are read from the hedge ORDERS (a late fill after a chain settled is counted, so an
        over-hedge is reported, never hidden)."""
        pid = plan.parent_id
        chains = list(self.hedge_chains.get(pid, {}).values())
        handed = self._split_handed.setdefault(pid, set())
        if pid in self._split_unwind or any(c.state in (HedgeState.ESCALATED, HedgeState.FAILED) or (c.state is HedgeState.UNWINDING and self._split_escalated(c)) for c in chains):
            return
        pending = [c for c in chains if c.state is HedgeState.UNWINDING and c.chain_id not in handed]
        if not pending or any(c.state in self._CHAIN_OPEN for c in chains):
            return
        venues = self._split_venues(spec)
        outcomes: dict[str, dict[str, Any]] = {}
        for c in chains:
            v = c.venue or spec["venue"]
            o = outcomes.setdefault(v, {"sent": 0.0, "filled": 0.0, "failure": ""})
            o["sent"] += c.exposure_qty
            o["filled"] += float(sum((x.filled_quantity for x in plan.children if x.order_id in self._chain_children.get(c.chain_id, [])), Decimal("0")))
            if c.state is HedgeState.UNWINDING or c.chain_id in handed:
                o["failure"] = c.reject_labels[-1] if c.reject_labels else "unclassified"
        res = settle_split_hedge(float(spec["requested_qty"]), outcomes, correlation_groups=self._split_groups, hedge_venues=[v for v, _ in venues])
        action = res["action"]
        if action == "RETRY" and pid in self._split_restored:
            action = "UNWIND"
            self.split_stats["restored_no_resplit"] += 1
        if res["correlated"]:
            self.split_stats["correlated"] += 1
        if res["over_hedged"] > 0:
            self.split_stats["over_hedged"] += 1
            self.ledger.record("HEDGE_SPLIT_OVER_HEDGED", ts_ns, parent_id=pid, over_hedged=str(res["over_hedged"]), parent_qty=str(spec["requested_qty"]), filled=str(res["filled"]),
                               note="more was hedged than the parent quantity: the plan's residual (from the fills) goes to the ordinary unwind")
        self.ledger.record("HEDGE_SPLIT_SETTLED", ts_ns, parent_id=pid, action=action, decided=res["action"], parent_qty=str(spec["requested_qty"]), filled=str(res["filled"]),
                           residual=str(res["residual"]), excluded=dict(sorted(res["excluded"].items())), correlated=res["correlated"], retry_venues=list(res["retry_venues"]),
                           restored=pid in self._split_restored)
        if action == "HEDGED":
            self.split_stats["settled_hedged"] += 1
            self._split_hand(plan, pending, ts_ns, [])
            return
        if action == "RETRY":
            hedged = sum((x.filled_quantity for c in chains for x in plan.children if x.order_id in self._chain_children.get(c.chain_id, [])), Decimal("0"))
            residual = spec["requested_qty"] - hedged
            left = [(v, i) for v, i in venues if v in res["retry_venues"]]
            maker = next((o for o in plan.children if o.order_id == spec["maker_order_id"]), None)
            self._split_hand(plan, pending, ts_ns, [v for v, _ in left])
            self.split_stats["retries"] += 1
            start_ns = int(round(min(c.opened_ts for c in chains) * 1e9))       # the residual clock of the exposure: never reset by a retry round
            self._split_rounds[pid] = self._split_rounds.get(pid, 0) + 1
            placed = self._hedge_split_start(plan, spec, maker, residual, ts_ns, left, opened_ts_ns=start_ns, round_no=self._split_rounds[pid]) if residual > 0 else Decimal("0")
            if placed > 0:
                return
            self.ledger.record("HEDGE_SPLIT_RETRY_PLACED_NOTHING", ts_ns, parent_id=pid, residual=str(residual))
        self.split_stats["unwinds"] += 1
        self._split_unwind.add(pid)
        self._persist(plan, ts_ns, "HEDGE_SPLIT_UNWIND")

    def _split_hand(self, plan: ParentPlan, pending: list[HedgeLifecycle], ts_ns: int, to_venues: list[str]) -> None:
        if not pending:
            return
        ids = [c.chain_id for c in pending]
        self._split_handed.setdefault(plan.parent_id, set()).update(ids)
        self._persist(plan, ts_ns, "HEDGE_SPLIT_HANDED", chain_ids=ids, to_venues=to_venues)
        self.ledger.record("HEDGE_SPLIT_HANDED", ts_ns, parent_id=plan.parent_id, chain_ids=ids, to_venues=to_venues)

    # ------------------------------------------------------------------------------------------------------------------
    # HEDGE DUST CARRY (owner 16 Nov; hedge_faults.dust_carry next_hedge; OFF by default).
    # A hedge chunk below the hedge venue's minimum quantity or notional is not sent and not unwound: it is carried in ONE signed balance per (hedge venue, instrument), shared by every plan, and the next hedge
    # on that venue is its own quantity plus the balance (an opposite balance reduces it; the lot rounding never loosens: what cannot be sent stays carried). When a hedge of the balance alone reaches the
    # minimum (a price move, or fills of several plans) it is sent at once as an ordinary hedge chain (size-aware IOC cap, retries, unwind and alarm path): on the plan whose fill lifted it over the
    # minimum, or on a small dust-host plan when only a price move did. The balance is exposure that sits on the maker venue; it never blocks new risk and never trips the breaker.
    # Accounting: see _dust_plan_adj (set in __init__). The balance, the adjustments and the requested quantity are persisted as DUST_ADJUST plan events and replayed on a restart.
    # ------------------------------------------------------------------------------------------------------------------
    def dust_balance_total(self) -> Decimal:
        """Signed carried dust exposure (base, + long) over every (venue, instrument); 0 when nothing is carried."""
        return sum((row["exposure"] for row in self._dust.values()), Decimal("0"))

    def dust_adj_closed(self) -> Decimal:
        """Sum of the dust adjustments of CLOSED plans: added to the net that no open plan manages, it leaves the carried dust out of what a breaker flatten would try to send."""
        return sum((adj for pid, adj in self._dust_plan_adj.items() if pid in self.plans and self.plans[pid].state == PlanState.CLOSED), Decimal("0"))

    def _dust_row(self, key: tuple[str, str]) -> dict[str, Any]:
        return self._dust.setdefault(key, {"exposure": Decimal("0"), "since_ns": None, "alarmed": False, "host": None})

    def _dust_sendable(self, venue: str, instrument_id: str, side: Side, qty: Decimal, ts_ns: int, planned_limit: Decimal) -> tuple[bool, str, Decimal | None]:
        """Would a hedge of `qty` pass the venue's own checks at the price the dispatch would use? The cap is the dispatch's (a dry run: no ledger event, no counter), so a quantity that passes here passes the
        dispatch's validate_order. Returns (sendable, why not, the cap). Only a minimum quantity or notional makes a chunk dust; any other refusal is left to the dispatch as before."""
        if qty <= 0:
            return False, "below_lot", None
        book = self._books.get((venue, instrument_id))
        usable = book is not None and book.state == BookState.VALID and bool(book.bids) and bool(book.asks)
        probe = {"venue": venue, "instrument_id": instrument_id, "side": side, "limit_price": planned_limit}
        if usable:
            book = self._decision_book(book)                                                   # OWN-1
            touch = book.best_ask if side == Side.BUY else book.best_bid
            cap = self._hedge_cap_value(None, None, dict(probe, limit_price=planned_limit if planned_limit is not None else touch), book, touch, qty, ts_ns, 0, record=False)
        else:
            tick = self.instruments.get(venue, instrument_id, ts_ns).tick_size
            cap = planned_limit if not planned_limit % tick else limit_on_grid(side.value, planned_limit, tick)
        child = ChildOrder(order_id="dust-probe", parent_id="", opportunity_id="", venue=venue, instrument_id=instrument_id, side=side, quantity=qty, limit_price=cap, order_role="HEDGE")
        try:
            self.instruments.validate_order(child, ts_ns)
        except ValueError as exc:
            if str(exc) in ("quantity below minimum", "notional below minimum"):
                return False, str(exc), cap
        return True, "", cap

    def _dust_apply(self, plan: ParentPlan, key: tuple[str, str], adj_delta: Decimal, ts_ns: int, kind: str, spec: dict[str, Any] | None = None) -> tuple[Decimal, Decimal]:
        """Move `adj_delta` of exposure between the balance and `plan` (the balance falls by it, the plan's adjustment rises by it). Returns (balance before, after). Persisted; the alarm and the clock follow the balance."""
        row = self._dust_row(key)
        before = row["exposure"]
        after = before - adj_delta
        row["exposure"] = after
        if self.dust_bound_on and spec is not None and spec.get("limit_price") is not None:
            row["px"] = spec["limit_price"]                         # F06: the last price this balance was carried or sent at (the bound's fallback mark)
        if adj_delta:
            self._dust_plan_adj[plan.parent_id] = self._dust_plan_adj.get(plan.parent_id, Decimal("0")) + adj_delta
        if before == 0 and after != 0:
            row["since_ns"] = ts_ns
        cleared = after == 0 and before != 0
        age_s = (ts_ns - row["since_ns"]) / 1e9 if row["since_ns"] is not None else 0.0
        self.dust_stats["oldest_age_s"] = max(self.dust_stats["oldest_age_s"], age_s)
        self.dust_stats["max_abs_base"] = max(self.dust_stats["max_abs_base"], abs(after))
        self._dust_last_plan[key] = plan.parent_id
        self._recompute_plan_economics(plan, ts_ns)
        if cleared:
            if row["alarmed"]:
                self.ledger.record("HEDGE_DUST_ALARM_CLEARED", ts_ns, venue=key[0], instrument_id=key[1], age_s=age_s)
                self._persist(plan, ts_ns, "DUST_ALARM_CLEARED", key=list(key))
            self.ledger.record("HEDGE_DUST_CLEARED", ts_ns, parent_id=plan.parent_id, venue=key[0], instrument_id=key[1], age_s=age_s)
            row["since_ns"], row["alarmed"] = None, False
            row.pop("age_reached", None)                             # Phase 2 F06 (aggregate): the next balance of this row gets its own DUST_AGE_REACHED
        self._persist(plan, ts_ns, "DUST_ADJUST", key=list(key), adj_delta=str(adj_delta), balance_after=str(after), since_ns=row["since_ns"], kind=kind,
                      **({"requested_qty": str(spec["requested_qty"])} if spec is not None else {}))
        return before, after

    def _hedge_for_maker_fill_dust(self, plan: ParentPlan, spec: dict[str, Any], maker: ChildOrder, ts_ns: int) -> None:
        filled = min(self._lineage_filled(plan, maker), spec["max_qty"])
        chunk = filled - spec["requested_qty"]                       # this plan's new quantity: handed to a hedge or to the balance (never floored here: the lot remainder is carried too)
        if chunk <= 0:
            return
        spec["requested_qty"] = filled
        key = (spec["venue"], spec["instrument_id"])
        e = chunk if spec["side"] == Side.SELL else -chunk           # exposure the chunk opened: a SELL hedge closes a long, a BUY hedge a short
        before = self._dust_row(key)["exposure"]
        total = before + e
        side = Side.SELL if total > 0 else Side.BUY
        send = self.instruments.round_quantity(spec["venue"], spec["instrument_id"], abs(total), ts_ns)
        ok, why, cap = (False, "side", None) if side != spec["side"] else self._dust_sendable(spec["venue"], spec["instrument_id"], side, send, ts_ns, spec["limit_price"])
        if not ok:
            why = why if why != "side" else "opposite side"
            if send <= 0:
                why = "below_lot"
            before, after = self._dust_apply(plan, key, -e, ts_ns, "carried", spec)
            self.dust_stats["carried_events"] += 1
            self.realism_counters["hedge_dust_carried"] = self.realism_counters.get("hedge_dust_carried", 0) + 1
            self.ledger.record("HEDGE_DUST_CARRIED", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, venue=spec["venue"], instrument_id=spec["instrument_id"], hedge_side=side.value,
                               signed_exposure=str(e), price=str(cap if cap is not None else spec["limit_price"]), balance_before=str(before), balance_after=str(after), reason=why,
                               min_quantity=str(self.instruments.get(spec["venue"], spec["instrument_id"], ts_ns).min_quantity),
                               min_notional=str(self.instruments.get(spec["venue"], spec["instrument_id"], ts_ns).min_notional))
            self._fill_triggered_settle(plan, spec, ts_ns)
            return
        sent_e = send if total > 0 else -send
        before, after = self._dust_apply(plan, key, sent_e - e, ts_ns, "sent", spec)
        taken = before - after                                       # the carried exposure this hedge actually takes in (a sub-lot remainder that stays carried is not "included")
        if taken:
            self.dust_stats["hedges_with_dust"] += 1
            self.ledger.record("HEDGE_DUST_INCLUDED", ts_ns, parent_id=plan.parent_id, venue=spec["venue"], instrument_id=spec["instrument_id"], dust_included=str(taken), hedge_quantity=str(send),
                               own_quantity=str(chunk), balance_before=str(before), balance_after=str(after))
        if after != before and after != 0:
            self.dust_stats["carried_events"] += 1
            self.ledger.record("HEDGE_DUST_CARRIED", ts_ns, parent_id=plan.parent_id, maker_order_id=maker.order_id, venue=spec["venue"], instrument_id=spec["instrument_id"], hedge_side=side.value,
                               signed_exposure=str(after), price=str(cap), balance_before=str(before), balance_after=str(after), reason="lot_remainder")
        if self.plan_scope and self._hedge_plan_dispatch(plan, spec, maker, send, ts_ns, dust_included=taken if taken else None):
            return
        if self.adaptive_on:                                         # 11 Dec: the hedge-leg controller; dust carry has already counted the quantity as requested
            self._hedge_schedule_start(plan, spec, maker, send, ts_ns, dust_included=taken if taken else None, requested=True)
            return
        self._hedge_open_chain(plan, spec, maker, send, ts_ns, dust_included=taken if taken else None)

    def _dust_check(self, now_ns: int) -> None:
        """Every timer and book update: the age alarm, and the hedge of a balance that reached the minimum with no fill to carry it (a price move)."""
        for key, row in list(self._dust.items()):
            bal = row["exposure"]
            if bal == 0:
                continue
            if not row["alarmed"] and row["since_ns"] is not None and now_ns - row["since_ns"] > int(self.hedge_policy.dust_alarm_after_s * 1e9):
                row["alarmed"] = True
                self.dust_stats["alarms"] += 1
                age_s = (now_ns - row["since_ns"]) / 1e9
                self.dust_stats["oldest_age_s"] = max(self.dust_stats["oldest_age_s"], age_s)
                self.ledger.record("HEDGE_DUST_ALARM", now_ns, venue=key[0], instrument_id=key[1], balance=str(bal), age_s=age_s, alarm_after_s=self.hedge_policy.dust_alarm_after_s,
                                   label="ASSUMED", **self.alert_context(now_ns))
                last = self.plans.get(self._dust_last_plan.get(key, ""))
                if last is not None:
                    self._persist(last, now_ns, "DUST_ALARM", key=list(key))
            self._dust_try_host(key, row, now_ns)
        if self.dust_bound_on:
            self._dust_bound_check(now_ns)

    def dust_exposure_usdt(self, now_ns: int) -> dict[str, Any]:
        """F06: the carried dust in USDT, per direction, over every (venue, instrument): the balances of the SAME instrument are netted across venues first (nothing else is netted), then valued at the
        mid of a valid book of that instrument (the hedge venue's first), else at the price the balance was last carried at. Returns long and short totals, per instrument, and the oldest age."""
        net: dict[str, Decimal] = {}
        px: dict[str, Decimal] = {}
        oldest = 0.0
        for (venue, instrument_id), row in sorted(self._dust.items()):
            if row["exposure"] == 0:
                continue
            net[instrument_id] = net.get(instrument_id, Decimal("0")) + row["exposure"]
            book = self._books.get((venue, instrument_id))
            if instrument_id not in px and book is not None and book.state == BookState.VALID and book.bids and book.asks:
                px[instrument_id] = (book.best_bid + book.best_ask) / Decimal("2")
            if instrument_id not in px and row.get("px") is not None:
                px[instrument_id] = row["px"]
            if row["since_ns"] is not None:
                oldest = max(oldest, (now_ns - row["since_ns"]) / 1e9)
        long_usdt, short_usdt, rows = Decimal("0"), Decimal("0"), {}
        for instrument_id, q in sorted(net.items()):
            if q == 0:
                continue
            value = abs(q) * px.get(instrument_id, Decimal("0"))
            rows[instrument_id] = {"net_base": str(q), "usdt": str(value), "priced": instrument_id in px}
            if q > 0:
                long_usdt += value
            else:
                short_usdt += value
        return {"long_usdt": long_usdt, "short_usdt": short_usdt, "by_instrument": rows, "oldest_age_s": oldest}

    def _dust_bound_check(self, now_ns: int) -> None:
        """F06: the aggregate dust bound. At the bound (either direction at or above the notional cap, or a balance older than the age bound): one DUST_BOUND_REACHED alarm with the alert context, the
        resting opening quotes are withdrawn once (hedges, unwinds and reduce-only closing quotes are kept), new quotes stop (the session asks `dust_bound`), and the remedy runs: every balance that passes
        the hedge venue's own checks is hedged at once (the ordinary dust-host chain), the rest is reported once per balance as DUST_BOUND_UNSENT. It clears when the dust is back under every bound."""
        pol = self.hedge_policy
        x = self.dust_exposure_usdt(now_ns)
        st = self.dust_bound_stats
        st["max_long_usdt"] = max(st["max_long_usdt"], x["long_usdt"])
        st["max_short_usdt"] = max(st["max_short_usdt"], x["short_usdt"])
        if self.dust_aggregate:
            self._dust_aggregate_check(now_ns, x)
            return
        reasons = []
        if pol.dust_max_notional_usdt is not None:
            cap = Decimal(str(pol.dust_max_notional_usdt))
            if x["long_usdt"] >= cap:
                reasons.append("notional_long")
            if x["short_usdt"] >= cap:
                reasons.append("notional_short")
        if pol.dust_max_age_s is not None and x["oldest_age_s"] > pol.dust_max_age_s:
            reasons.append("age")
        figures = {"long_usdt": str(x["long_usdt"]), "short_usdt": str(x["short_usdt"]), "oldest_age_s": x["oldest_age_s"], "max_notional_usdt": pol.dust_max_notional_usdt,
                   "max_age_s": pol.dust_max_age_s, "label": "ASSUMED"}
        if reasons and self.dust_bound is None:
            self.dust_bound = {"since_ns": now_ns, "reasons": reasons}
            st["episodes"] += 1
            self.ledger.record("DUST_BOUND_REACHED", now_ns, alarm=True, reasons=",".join(reasons), by_instrument=x["by_instrument"], **figures, **self.alert_context(now_ns))
            withdrawn = self._cancel_orders("dust bound reached", now_ns, venue=None, preserve_risk_reducing=True, ledger_event="DUST_BOUND_CANCEL")
            st["quotes_withdrawn"] += withdrawn
            hosts = self.dust_stats["host_plans"]
            for key, row in sorted(self._dust.items()):
                if row["exposure"] != 0:
                    self._dust_try_host(key, row, now_ns)                # the remedy: what is sendable is hedged now
            st["remedy_hedges_sent"] += self.dust_stats["host_plans"] - hosts
            for (venue, instrument_id), row in sorted(self._dust.items()):
                if row["exposure"] == 0 or (row.get("host") is not None and self.plans.get(row["host"]) is not None and self.plans[row["host"]].state != PlanState.CLOSED):
                    continue
                inst = self.instruments.get(venue, instrument_id, now_ns)
                st["unsent_reports"] += 1
                self.ledger.record("DUST_BOUND_UNSENT", now_ns, venue=venue, instrument_id=instrument_id, balance=str(row["exposure"]), min_quantity=str(inst.min_quantity),
                                   min_notional=str(inst.min_notional), reason="below the venue minimum: not sendable, carried and reported")
            self.ledger.record("DUST_BOUND_REMEDY", now_ns, quotes_withdrawn=withdrawn, hedges_sent=self.dust_stats["host_plans"] - hosts, unsent=st["unsent_reports"])
        elif not reasons and self.dust_bound is not None:
            self.ledger.record("DUST_BOUND_CLEARED", now_ns, since_ns=self.dust_bound["since_ns"], **figures)
            self.dust_bound = None

    def _dust_mark(self, venue: str, instrument_id: str, row: dict[str, Any]) -> Decimal | None:
        """The USDT mark of a carried balance: the mid of a valid book of the instrument (this venue's first), else the price it was last carried or sent at; None when neither exists."""
        for key in [(venue, instrument_id)] + [k for k in sorted(self._books) if k[1] == instrument_id and k[0] != venue]:
            book = self._books.get(key)
            if book is not None and book.state == BookState.VALID and book.bids and book.asks:
                return (book.best_bid + book.best_ask) / Decimal("2")
        return row.get("px")

    def _dust_aggregate_check(self, now_ns: int, x: dict[str, Any]) -> None:
        """Phase 2 F06 change (owner 20 Nov), rule "aggregate". (1) At dust_max_age_s a balance gets ONE DUST_AGE_REACHED alarm (per balance episode) and nothing else: no stop. (2) Only the aggregate notional
        bound (per direction, every venue and instrument, the same instrument netted across venues) stops new risk: one DUST_BOUND_REACHED when either direction reaches it, the resting opening quotes are
        withdrawn once EXCEPT those whose hedge would reduce the carried dust, the sendable dust is hedged at once; while it is active the session lets through only a quote whose hedge reduces the
        dust (`dust_reduces`). It clears by itself (DUST_BOUND_CLEARED) when both directions are back under the bound: one event per state change."""
        pol = self.hedge_policy
        ag = self.dust_agg_stats
        ag["max_aggregate_usdt"] = max(ag["max_aggregate_usdt"], x["long_usdt"], x["short_usdt"])
        if pol.dust_max_age_s is not None:
            for key, row in sorted(self._dust.items()):
                if row["exposure"] == 0 or row["since_ns"] is None or row.get("age_reached"):
                    continue
                age_s = (now_ns - row["since_ns"]) / 1e9
                if age_s > pol.dust_max_age_s:
                    row["age_reached"] = True
                    ag["age_alarms"] += 1
                    mark = self._dust_mark(key[0], key[1], row)
                    self.ledger.record("DUST_AGE_REACHED", now_ns, alarm=True, venue=key[0], instrument_id=key[1], balance=str(row["exposure"]),
                                       usdt=None if mark is None else str(abs(row["exposure"]) * mark), age_s=age_s, max_age_s=pol.dust_max_age_s, label="ASSUMED",
                                       action="alarm only: shown in the end-of-day report and the operator summary; no stop", **self.alert_context(now_ns))
        reasons = []
        if pol.dust_max_notional_usdt is not None:
            cap = Decimal(str(pol.dust_max_notional_usdt))
            if x["long_usdt"] >= cap:
                reasons.append("notional_long")
            if x["short_usdt"] >= cap:
                reasons.append("notional_short")
        figures = {"long_usdt": str(x["long_usdt"]), "short_usdt": str(x["short_usdt"]), "max_notional_usdt": pol.dust_max_notional_usdt, "label": "ASSUMED", "rule": "aggregate"}
        st = self.dust_bound_stats
        if reasons and self.dust_bound is None:
            self.dust_bound = {"since_ns": now_ns, "reasons": reasons}
            st["episodes"] += 1
            ag["state_changes"] += 1
            self.ledger.record("DUST_BOUND_REACHED", now_ns, alarm=True, reasons=",".join(reasons), by_instrument=x["by_instrument"], **figures, **self.alert_context(now_ns))
            kept_before = ag["resting_reducing_kept"]
            withdrawn = self._cancel_orders("dust bound reached", now_ns, venue=None, preserve_risk_reducing=True, ledger_event="DUST_BOUND_CANCEL", keep=self._dust_keeps_resting)
            st["quotes_withdrawn"] += withdrawn
            hosts = self.dust_stats["host_plans"]
            for key, row in sorted(self._dust.items()):
                if row["exposure"] != 0:
                    self._dust_try_host(key, row, now_ns)
            st["remedy_hedges_sent"] += self.dust_stats["host_plans"] - hosts
            self.ledger.record("DUST_BOUND_REMEDY", now_ns, quotes_withdrawn=withdrawn, dust_reducing_quotes_kept=ag["resting_reducing_kept"] - kept_before,
                               hedges_sent=self.dust_stats["host_plans"] - hosts)
        elif reasons:
            self.dust_bound["reasons"] = reasons                         # a direction that joins or leaves while it stays active (no event: the state did not change)
        elif self.dust_bound is not None:
            ag["state_changes"] += 1
            self.ledger.record("DUST_BOUND_CLEARED", now_ns, since_ns=self.dust_bound["since_ns"], **figures)
            self.dust_bound = None

    def _dust_net(self, instrument_id: str) -> Decimal:
        return sum((row["exposure"] for (v, i), row in self._dust.items() if i == instrument_id), Decimal("0"))

    def dust_reduces(self, instrument_id: str, hedge_side: Side) -> bool:
        """Phase 2 F06 (aggregate): would a hedge of `hedge_side` on `instrument_id` reduce the carried dust of a direction that is at the bound? Carried dust > 0 (long) owes a SELL hedge: the quote let
        through is the one whose fill is hedged by a SELL (a maker BUY). Only the quote's own instrument counts. True when the bound is not active."""
        if self.dust_bound is None:
            return True
        net = self._dust_net(instrument_id)
        reasons = self.dust_bound.get("reasons", ())
        return (hedge_side == Side.SELL and net > 0 and "notional_long" in reasons) or (hedge_side == Side.BUY and net < 0 and "notional_short" in reasons)

    def _dust_keeps_resting(self, plan: ParentPlan, order: ChildOrder) -> bool:
        """At the bound (aggregate): a resting maker quote whose fill's hedge would reduce the carried dust is kept (not withdrawn and sent again)."""
        if order.order_role != "PRIMARY" or not order.post_only or order.state not in LIVE_ORDER_STATES:
            return False
        if self.dust_reduces(order.instrument_id, Side.SELL if order.side == Side.BUY else Side.BUY):
            self.dust_agg_stats["resting_reducing_kept"] += 1
            return True
        return False

    def dust_open_items(self, now_ns: int | None) -> list[dict[str, Any]]:
        """Phase 2 F06 (3): every carried balance at the end of the session, as an open item for the operator (venue, symbol, signed base, USDT, age). No automatic order."""
        out = []
        for (venue, instrument_id), row in sorted(self._dust.items()):
            if row["exposure"] == 0:
                continue
            mark = self._dust_mark(venue, instrument_id, row)
            out.append({"venue": venue, "instrument_id": instrument_id, "signed_base": str(row["exposure"]), "usdt": None if mark is None else str(abs(row["exposure"]) * mark),
                        "age_s": None if (now_ns is None or row["since_ns"] is None) else (now_ns - row["since_ns"]) / 1e9, "action": "OPEN ITEM for the operator: no automatic order"})
        return out

    def _dust_try_host(self, key: tuple[str, str], row: dict[str, Any], now_ns: int) -> None:
        host = row.get("host")
        if host is not None:
            hp = self.plans.get(host)
            if hp is not None and hp.state != PlanState.CLOSED:
                return                                               # one own-dust hedge at a time
            row["host"] = None
        if self.restart_reconcile_gate and (self._restart_unreconciled or self._restart_account_problems):
            return
        ctx = self.plans.get(self._dust_last_plan.get(key, ""))
        if ctx is None:
            return
        bal = row["exposure"]
        side = Side.SELL if bal > 0 else Side.BUY
        send = self.instruments.round_quantity(key[0], key[1], abs(bal), now_ns)
        book = self._books.get(key)
        if send <= 0 or book is None or book.state != BookState.VALID or not book.bids or not book.asks:
            return
        touch = book.best_ask if side == Side.BUY else book.best_bid
        ok, _, _ = self._dust_sendable(key[0], key[1], side, send, now_ns, touch)
        if not ok:
            return
        opp0 = ctx.opportunity
        self.dust_stats["host_plans"] += 1
        opportunity = Opportunity(
            opportunity_id=stable_id("dust-host-opportunity", key[0], key[1], now_ns, self.dust_stats["host_plans"]), strategy_id=opp0.strategy_id, instrument_id=key[1], observed_ts_ns=now_ns,
            buy_venue=opp0.buy_venue, sell_venue=opp0.sell_venue, buy_price=opp0.buy_price, sell_price=opp0.sell_price, quantity=abs(bal), gross_edge_bps=Decimal("0"), estimated_net_edge_bps=Decimal("0"),
            source_event_ids=("hedge dust", str(now_ns)))
        plan = ParentPlan(parent_id=stable_id("dust-host-parent", opportunity.opportunity_id), opportunity=opportunity, children=[], state=PlanState.DISPATCHED,
                          transitions=[{"ts_ns": now_ns, "state": PlanState.DISPATCHED.value, "reason": "hedge of the carried dust"}])
        self.plans[plan.parent_id] = plan
        self._pair_touch(plan.parent_id)
        self._dust_host_plans.add(plan.parent_id)
        row["host"] = plan.parent_id
        spec = {"venue": key[0], "side": side, "instrument_id": key[1], "limit_price": touch, "max_qty": abs(bal), "requested_qty": Decimal("0"), "maker_order_id": "", "chain_seq": 0,
                "opportunity_id": opportunity.opportunity_id, "dust_host": True}
        self._hedge_specs[plan.parent_id] = spec
        self._persist(plan, now_ns, "DUST_HOST_PLAN", key=list(key), balance=str(bal))
        self._persist(plan, now_ns, "HEDGE_SPEC", **spec)
        self.ledger.record("HEDGE_DUST_HOST_OPENED", now_ns, parent_id=plan.parent_id, venue=key[0], instrument_id=key[1], balance=str(bal), hedge_quantity=str(send), hedge_side=side.value)
        sent_e = send if bal > 0 else -send
        before, after = self._dust_apply(plan, key, sent_e, now_ns, "sent_alone", spec)
        self.dust_stats["hedges_with_dust"] += 1
        self.ledger.record("HEDGE_DUST_INCLUDED", now_ns, parent_id=plan.parent_id, venue=key[0], instrument_id=key[1], dust_included=str(before), hedge_quantity=str(send), own_quantity="0",
                           balance_after=str(after))
        self._hedge_open_chain(plan, spec, None, send, now_ns, dust_included=before)

    def dust_report(self, now_ns: int | None = None, end_ns: int | None = None) -> dict[str, Any]:
        """End-of-day figures of the dust carry: how often dust was carried, the largest balance, the oldest age (closed episodes and the one still open), and the balance at the end."""
        oldest = self.dust_stats["oldest_age_s"]
        if now_ns is not None:
            for row in self._dust.values():
                if row["exposure"] != 0 and row["since_ns"] is not None:
                    oldest = max(oldest, (now_ns - row["since_ns"]) / 1e9)
        return {"mode": self.hedge_policy.dust_carry, "alarm_after_s": self.hedge_policy.dust_alarm_after_s, "alarm_after_label": "ASSUMED", "carried_events": self.dust_stats["carried_events"],
                "max_abs_base": str(self.dust_stats["max_abs_base"]), "oldest_age_s": oldest, "hedges_with_dust": self.dust_stats["hedges_with_dust"], "host_hedges": self.dust_stats["host_plans"],
                "alarms": self.dust_stats["alarms"], "balance_end": str(self.dust_balance_total()),
                **({"bound": self.dust_bound_report(now_ns, end_ns)} if self.dust_bound_on else {})}

    def dust_bound_report(self, now_ns: int | None = None, end_ns: int | None = None) -> dict[str, Any]:
        """F06 end-of-day block: the bound's settings (ASSUMED), its episodes, what the remedy did, the largest dust per direction, and where the carried dust is counted."""
        st = self.dust_bound_stats
        end = self.dust_exposure_usdt(now_ns) if now_ns is not None else None
        return {"max_notional_usdt": self.hedge_policy.dust_max_notional_usdt, "max_age_s": self.hedge_policy.dust_max_age_s, "label": "ASSUMED", "episodes": st["episodes"],
                "active_at_end": self.dust_bound is not None, "signals_blocked": st["signals_blocked"], "quotes_withdrawn": st["quotes_withdrawn"], "remedy_hedges_sent": st["remedy_hedges_sent"],
                "unsent_reports": st["unsent_reports"], "max_long_usdt": str(st["max_long_usdt"]), "max_short_usdt": str(st["max_short_usdt"]),
                **({"end_long_usdt": str(end["long_usdt"]), "end_short_usdt": str(end["short_usdt"])} if end is not None else {}),
                "counted_in": "strategy net and gross exposure (risk, from fills), margin (from fills), A2 daily-loss equity (ledger positions), residual totals (carried_dust_base): the carried dust is an "
                              "unhedged maker fill; the breaker's net-exposure timer is exempt",
                **({"rule": "aggregate", "age_rule": "alarm only (DUST_AGE_REACHED), no stop", "age_alarms": self.dust_agg_stats["age_alarms"],
                    "loop_passes_while_active": self.dust_agg_stats["loop_passes_while_active"], "opportunities_blocked": self.dust_agg_stats["opportunities_blocked"],
                    "dust_reducing_allowed": self.dust_agg_stats["dust_reducing_allowed"], "resting_reducing_kept": self.dust_agg_stats["resting_reducing_kept"],
                    "state_changes": self.dust_agg_stats["state_changes"], "max_aggregate_usdt": str(self.dust_agg_stats["max_aggregate_usdt"]),
                    "open_items_at_end": self.dust_open_items(end_ns if end_ns is not None else now_ns), "open_items_age_at": "the session end (last event)" if end_ns is not None else "the last execution"}
                   if self.dust_aggregate else {})}

    def _recover_dust_state(self) -> None:
        """After a restart: the balance, every plan's adjustment, the clock and the alarm flag from the DUST_* plan events (the sum of the deltas does not depend on the order; the clock and the flag follow the
        last event by time). Runs before the ledger is rebuilt, so the first residual computation already has the adjustments."""
        rows: list[tuple[int, int, str, dict[str, Any]]] = []
        for pid in self.plans:
            for ev in self.plan_store.events(pid):
                if ev["event_type"] in ("DUST_ADJUST", "DUST_ALARM", "DUST_ALARM_CLEARED"):
                    rows.append((ev["ts_ns"], ev["version"], pid, ev))
                elif ev["event_type"] == "DUST_HOST_PLAN":
                    self._dust_host_plans.add(pid)
        rows.sort(key=lambda r: (r[0], r[1]))
        for _, _, pid, ev in rows:
            pl = ev["payload"]
            key = (pl["key"][0], pl["key"][1])
            row = self._dust_row(key)
            if ev["event_type"] == "DUST_ADJUST":
                delta = Decimal(pl["adj_delta"])
                self._dust_plan_adj[pid] = self._dust_plan_adj.get(pid, Decimal("0")) + delta
                row["exposure"] -= delta
                row["since_ns"] = pl["since_ns"]
                if row["exposure"] == 0:
                    row["alarmed"] = False
                self._dust_last_plan[key] = pid
            else:
                row["alarmed"] = ev["event_type"] == "DUST_ALARM"
        for key, row in self._dust.items():
            hosts = [pid for pid in self._dust_host_plans if pid in self.plans and self.plans[pid].state != PlanState.CLOSED and self._hedge_specs.get(pid, {}).get("venue") == key[0]]
            row["host"] = hosts[-1] if hosts else None

    def _hedge_dispatch_refusal(self, spec: dict[str, Any], ts_ns: int) -> str | None:
        """EMS01 at dispatch: the hedge book must be usable now. Returns why not, or None. (The price is not a refusal: see _hedge_try_dispatch.)"""
        if not self.journal_ready(ts_ns):
            return "journal_save_failed"                              # 18 Dec: the hedge waits like on a bad book, and goes at a fresh price
        book = self._books.get((spec["venue"], spec["instrument_id"]))
        if book is None:
            return "hedge_book_missing"
        if book.state != BookState.VALID:
            return f"hedge_book_{book.state.value.lower()}"
        if not book.bids or not book.asks:
            return "hedge_book_one_sided"
        limit = self.hedge_policy.max_book_age_ns
        if limit is not None and book.last_receive_ts_ns is not None and ts_ns - book.last_receive_ts_ns > limit:
            return "hedge_book_stale"
        return None

    def _size_aware_cap(self, plan, chain, spec, book, touch: Decimal, qty: Decimal, ts_ns: int, attempt: int, record: bool = True) -> Decimal:
        """Cap rule size_aware (owner 12 Nov, EMS note price-cap construction), re-taken on every attempt from the bot's VIEW of the hedge book (`self._books`, never the venue's own truth book).
        Where the touch covers the size it is touch_slack exactly. Where the view book holds no level beyond the touch (best bid/ask only, as Binance in March 2024) and the touch cannot cover the
        size, the rule falls back to touch_slack and says so (HEDGE_CAP_SIZE_AWARE, fallback). Every decision is a ledger event; the absolute limit binding is counted."""
        policy, side = self.hedge_policy, spec["side"]
        tick = self.instruments.get(spec["venue"], spec["instrument_id"]).tick_size
        deepest, covered, n_levels = book.reach(side, qty) if qty > 0 else (touch, Decimal("0"), 0)
        fallback = n_levels <= 1 and covered < qty
        vol_bps = 0.0
        if policy.vol_k > 0:
            vol_bps = policy.vol_k * float(self.hedge_short_vol_bps(spec["venue"], ts_ns) if self.hedge_short_vol_bps is not None else 0.0) * policy.latency_s ** 0.5
        lag_bps = self._lag_allowance_bps() if getattr(self, "_hedge_lag_now", None) else 0.0                        # 12 Dec C4b: 0 unless the switch is on and the hedge venue's book is behind; inside the same absolute limit
        if (fallback or deepest is None) and not lag_bps:
            cap, binds = hedge_cap_on_grid(side.value, touch, policy.touch_slack_bps, tick), False
        else:
            cap, binds = hedge_cap_size_aware(side.value, touch, touch if fallback or deepest is None else deepest, policy.touch_slack_bps, vol_bps + lag_bps, policy.max_slip_bps, tick)
        if not record:                                            # a dry run (the dust sendability check): the same cap, no counter and no ledger event
            return cap
        if binds:
            self.realism_counters["hedge_cap_abs_limit_binds"] = self.realism_counters.get("hedge_cap_abs_limit_binds", 0) + 1
        if fallback:
            self.realism_counters["hedge_cap_depth_fallback"] = self.realism_counters.get("hedge_cap_depth_fallback", 0) + 1
        flag = getattr(policy, "depth_short_flag", False)
        short = flag and not fallback and covered < qty            # coordinator queue item 2 (owner 3 Dec, B02-1; OFF): a 2+-level book shorter than the size, recorded (the cap is unchanged)
        if short:
            self.realism_counters["hedge_cap_depth_short"] = self.realism_counters.get("hedge_cap_depth_short", 0) + 1
        self.ledger.record(
            "HEDGE_CAP_SIZE_AWARE", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, attempt=attempt, side=side.value, qty=str(qty), touch=str(touch),
            deepest=None if deepest is None else str(deepest), covered_qty=str(covered), touch_covers=bool(deepest == touch and covered >= qty), levels=n_levels,
            cap=str(cap), abs_limit_binds=binds, vol_term_bps=vol_bps, vol_source="none" if vol_bps == 0.0 else "hedge_short_vol_bps",
            fallback="touch_slack: the view book holds no depth beyond the touch" if fallback else "", book="view", **({"depth_short": bool(short)} if flag else {}),
        )
        return cap

    def _lag_allowance_bps(self) -> float:
        """C4b: the fitted drift quantile for the lag left when this hedge's cap is taken: the first table row at or above the lag; beyond the table, its absolute limit (the caller bounds it)."""
        now = self._hedge_lag_now
        if now is None or not now.get("lag_ns"):
            return 0.0
        return next((bps for lag, bps in self.hedge_lag_cap["table"] if now["lag_ns"] <= lag), float(self.hedge_policy.max_slip_bps))

    def _dynamic_cap(self, plan, chain, spec, touch: Decimal, qty: Decimal, ts_ns: int, attempt: int, record: bool = True) -> Decimal:
        """Cap rule dynamic (Phase 3 C1 mechanism): the fitted table's quantile for the hedge size, bounded by max_slip_bps, re-taken from the current touch on every attempt. A size beyond the table
        is capped at the absolute limit and counted (hedge_cap_dynamic_beyond_table). Every decision is a ledger event (HEDGE_CAP_DYNAMIC) naming the table's sha256 and the row used."""
        policy, side = self.hedge_policy, spec["side"]
        tick = self.instruments.get(spec["venue"], spec["instrument_id"]).tick_size
        cap, binds, row = hedge_cap_dynamic(side.value, touch, qty, policy.dynamic_cap_table, policy.max_slip_bps, tick)
        if not record:
            return cap
        if row is None:
            self.realism_counters["hedge_cap_dynamic_beyond_table"] = self.realism_counters.get("hedge_cap_dynamic_beyond_table", 0) + 1
        elif binds:
            self.realism_counters["hedge_cap_abs_limit_binds"] = self.realism_counters.get("hedge_cap_abs_limit_binds", 0) + 1
        self.ledger.record("HEDGE_CAP_DYNAMIC", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, attempt=attempt, side=side.value, qty=str(qty), touch=str(touch), cap=str(cap),
                           abs_limit_binds=binds, table_sha256=policy.dynamic_cap_table.sha256, quantile=policy.dynamic_cap_table.quantile,
                           row=None if row is None else {"regime": row[0], "size_max_base": str(row[1]), "cap_bps": row[2]}, beyond_table=row is None)
        return cap

    def _hedge_cap_value(self, plan, chain, spec, book, touch: Decimal, qty: Decimal, ts_ns: int, attempt: int, record: bool = True) -> Decimal:
        """The cap of one hedge attempt (the body of the dispatch's cap rule, shared with the dust sendability dry run, which calls it with record False: same price, no ledger event, no counter)."""
        cap = spec["limit_price"]
        tick = self.instruments.get(spec["venue"], spec["instrument_id"]).tick_size
        if cap % tick:                                            # a planned price off the grid is moved to the grid without loosening it (buy down, sell up), never sent as it is
            cap = limit_on_grid(spec["side"].value, cap, tick)
        if self.hedge_policy.dynamic_cap_table is not None:       # Phase 3 C1 mechanism: cap dynamic (only with a fitted table; no profile has one)
            cap = self._dynamic_cap(plan, chain, spec, touch, qty, ts_ns, attempt, record)
        elif self.hedge_policy.size_aware and self.hedge_policy.touch_slack_bps is not None:
            cap = self._size_aware_cap(plan, chain, spec, book, touch, qty, ts_ns, attempt, record)
        elif self.hedge_policy.touch_slack_bps is not None:      # cap rule touch_slack: re-taken from the CURRENT hedge touch on every attempt, on the venue's price grid, never inside the cap
            basis = touch
            if self.hedge_policy.cap_basis == "size_vwap" and qty > 0:       # owner 12 Nov option: start from the executable VWAP of the hedge size (the touch when the book cannot cover it)
                filled, vwap = book.walk(spec["side"], qty, Decimal("Infinity") if spec["side"] == Side.BUY else Decimal("0"))
                if filled >= qty and vwap > 0:
                    basis = vwap
            lag_bps = self._lag_allowance_bps() if getattr(self, "_hedge_lag_now", None) else 0.0                  # 12 Dec C4b: as in _size_aware_cap
            if lag_bps:
                cap, _binds = hedge_cap_size_aware(spec["side"].value, touch, basis, self.hedge_policy.touch_slack_bps, lag_bps, self.hedge_policy.max_slip_bps, tick)
            else:
                cap = hedge_cap_on_grid(spec["side"].value, basis, self.hedge_policy.touch_slack_bps, self.instruments.get(spec["venue"], spec["instrument_id"]).tick_size)
        planned = self._chain_plan.get(chain.chain_id) if (self._chain_plan and chain is not None) else None
        if planned is not None:                                   # Step 7e (enforce, TEST profiles only): the plan's price cap, tighten only; a plan cap looser than the rule's changes nothing
            cap = min(cap, planned) if spec["side"] == Side.BUY else max(cap, planned)
        ioc = self.hedge_policy.ioc
        if ioc is not None and chain is not None and str(spec["venue"]).lower() in ioc.venues and qty > 0 and touch is not None and touch > 0:
            # Step 7d: the latency-aware IOC cap (ems.ioc_policy through ems.ioc_runtime.IocRuntime.plan). The fundamental is the decision book's touch (the OMS keeps no touch history: the
            # old engine used its 0.25 s median), the worst price is the cap rule's price above, an attempt cycle is the policy's hedge latency plus the retry backoff. shadow: recorded only.
            # enforce: the child's limit is the policy's, on the grid, never looser than the cap rule's. A cap the law says is unreachable keeps the rule's cap (a hedge is never withheld).
            inst = self.instruments.get(spec["venue"], spec["instrument_id"])
            left = max(1, chain.retry_limit + 1 - attempt)
            vol = self.hedge_short_vol_bps(spec["venue"], ts_ns) if self.hedge_short_vol_bps is not None else None
            got = ioc.plan(side=spec["side"].value.lower(), fundamental=float(touch), worst_price=float(cap), attempts_left=left, hour=int(ts_ns // 1_000_000_000 % 86400 // 3600), vol_bps=vol,
                           fee_bps=float(inst.taker_fee_bps or 0), q=float(qty), cycle_s=self.hedge_policy.latency_s + self.hedge_policy.retry_backoff_ns / 1e9)
            priced = cap
            if got is not None:
                priced = limit_on_grid(spec["side"].value, Decimal(str(got.limit)), inst.tick_size)
                priced = min(cap, priced) if spec["side"] == Side.BUY else max(cap, priced)
            if record:
                self.ledger.record("HEDGE_CAP_IOC_POLICY", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, attempt=attempt, side=spec["side"].value, qty=str(qty), touch=str(touch),
                                   rule_cap=str(cap), policy_limit=str(priced), mode=self.hedge_policy.ioc_policy, applied=self.hedge_policy.ioc_policy == "enforce" and priced != cap,
                                   attempts_left=left, unreachable=got is None, offset_bps=None if got is None else got.offset_bps, p_fill=None if got is None else got.p_fill,
                                   clipped=None if got is None else got.clipped, law=None if got is None else [got.law_level, got.law_n],
                                   fundamental_basis="decision-book touch (no 0.25 s median in the OMS)", vol_source="none" if vol is None else "hedge_short_vol_bps")
            if self.hedge_policy.ioc_policy == "enforce":
                cap = priced
        return cap

    def _hedge_try_dispatch(self, plan: ParentPlan, spec: dict[str, Any], chain: HedgeLifecycle, ts_ns: int) -> bool:
        spec = self._chain_spec(spec, chain)                                      # D4: a split piece hedges on its own venue (read-only view; nothing below writes the spec)
        reason = self._hedge_dispatch_refusal(spec, ts_ns)
        if reason is None and self.hedge_lag_cap is not None and self.hedge_book_refresh is not None:
            self._hedge_lag_now = self.hedge_book_refresh(spec["venue"], self.hedge_lag_cap["budget_ns"])          # 12 Dec C4b: before the cap: book updates only, bounded; the hedge goes out whatever it says
            reason = self._hedge_dispatch_refusal(spec, ts_ns)                     # 13 Dec: the refresh stops before a frame that breaks the book; should one break it all the same, the hedge waits for the book, it is not made and refused
        if reason is not None:
            self._hedge_lag_now = None
            if self._hedge_held.get(chain.chain_id) != reason:
                self._hedge_held[chain.chain_id] = reason
                self.realism_counters["hedge_dispatch_held"] = self.realism_counters.get("hedge_dispatch_held", 0) + 1
                self.ledger.record("HEDGE_DISPATCH_HELD", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, reason=reason)
            return False
        self._hedge_held.pop(chain.chain_id, None)
        book = self._decision_book(self._books[(spec["venue"], spec["instrument_id"])])       # OWN-1: net of our own withheld takes when the switch is on
        touch = book.best_ask if spec["side"] == Side.BUY else book.best_bid
        touch_past_planned = (spec["side"] == Side.BUY and touch > spec["limit_price"]) or (spec["side"] == Side.SELL and touch < spec["limit_price"])
        done = sum((o.filled_quantity for o in plan.children if o.order_id in self._chain_children[chain.chain_id]), Decimal("0"))
        qty = Decimal(str(chain.exposure_qty)) - done
        attempt = len(self._chain_children[chain.chain_id])
        try:
            cap = self._hedge_cap_value(plan, chain, spec, book, touch, qty, ts_ns, attempt)
            if self._hedge_lag_now is not None and (self._hedge_lag_now["applied"] or self._hedge_lag_now["lag_ns"]):
                self.ledger.record("HEDGE_LAG_CAP", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, venue=spec["venue"], attempt=attempt, frames_applied=self._hedge_lag_now["applied"],
                                   lag_left_ns=self._hedge_lag_now["lag_ns"], spent_ns=self._hedge_lag_now["spent_ns"], allowance_bps=self._lag_allowance_bps(), cap=str(cap))
        finally:
            self._hedge_lag_now = None
        if touch_past_planned:
            # Track A (owner 11 Nov): the old name, HEDGE_CAP_BREACH_AT_DISPATCH, read like a breach of the order's price cap. It is not: the cap of the child that is sent (`child_cap`) is always taken from the CURRENT touch and
            # is never breached. What this records is that by dispatch time the market had moved past the hedge price the opportunity PLANNED (`planned_limit`). The hedge reduces exposure just taken, so it is still sent
            # at `child_cap` (it may find nothing: ioc_unfilled -> retry or unwind); the move is on record.
            self.realism_counters["hedge_touch_past_planned_limit"] = self.realism_counters.get("hedge_touch_past_planned_limit", 0) + 1
            self.ledger.record("HEDGE_TOUCH_PAST_PLANNED_LIMIT", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, touch=str(touch), planned_limit=str(spec["limit_price"]), child_cap=str(cap),
                               reason="touch_past_planned_limit")
        child = ChildOrder(
            order_id=stable_id("child", plan.parent_id, "HEDGE", chain.chain_id, attempt), parent_id=plan.parent_id, opportunity_id=spec["opportunity_id"],
            venue=spec["venue"], instrument_id=spec["instrument_id"], side=spec["side"], quantity=qty, limit_price=cap, order_role="HEDGE", reduce_only=bool(spec.get("close_pair")))
        if self.close_reservation and spec.get("close_pair"):
            child.reduce_only = self._reduces_position(child.venue, child.instrument_id, child.side, qty)      # F05 (b): a closing hedge is reduce-only only when it really reduces the hedge venue position
            self._count_reduce_only(child.reduce_only)
        try:
            self.instruments.validate_order(child, ts_ns)
        except ValueError as exc:
            self.ledger.record("HEDGE_CHILD_INVALID", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, reason=str(exc), quantity=str(qty))
            self._hedge_refused(plan, spec, chain, ts_ns, str(exc), "instrument_check")
            return False
        if self.hedge_gate is not None:
            self.hedge_gate(child, ts_ns)
        self._chain_children[chain.chain_id].append(child.order_id)
        self._chain_of_child[child.order_id] = chain
        plan.children.append(child)
        self._pair_touch(plan.parent_id)
        if self.observer is not None:
            self.observer.hedge_child(chain.chain_id, child, ts_ns / 1e9)
        was = chain.state
        self._hedge_move(plan, chain, HedgeState.SUBMITTED, ts_ns, f"send {child.order_id}" + (" (retry)" if was is HedgeState.RETRYING else ""))
        self.ledger.record("HEDGE_SUBMIT", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, client_order_id=child.order_id, quantity=str(qty), attempt=attempt)
        if self.stage_hook is not None and chain.chain_id in self._hedge_path_t0:
            wall0, ev0 = self._hedge_path_t0.pop(chain.chain_id)
            if ev0 == ts_ns:                                       # sent while the fill's event is processed: host time only
                self.stage_hook("hedge_fill_to_submit_ns", time.perf_counter_ns() - wall0)
            else:
                self.hedge_path_deferred += 1
        if self.contention_hook is not None:
            self.contention_hook(plan, chain, child, attempt, ts_ns)
        self._hedge_dispatching += 1
        if self._chain_plan_record:                               # Step 7b: this chain's plan choice, read by the session's route inputs while its first child is routed
            self.hedge_plan_now = self._chain_plan_record.pop(chain.chain_id, None)
        try:
            self._dispatch_leg(plan, child, len(plan.children) - 1, plan.opportunity, self._books, ts_ns, ts_ns)
        finally:
            self._hedge_dispatching -= 1
            self._write_after_send()                          # nothing waits here unless the hedge was not handed over
            self.hedge_plan_now = None
        if child.state not in TERMINAL_ORDER_STATES:
            self._watch_order(child, ts_ns)               # the report deadline: no answer in time means the venue is queried, never that the hedge is resent
        return True

    def _hedge_refused(self, plan: ParentPlan, spec: dict[str, Any], chain: HedgeLifecycle, ts_ns: int, reason: str, code: str) -> None:
        """The hedge could not be built or sent (a lot, minimum or instrument rule): classified, never retried blind, goes to the unwind path."""
        self._write_after_send()
        verdict = classify_reject(self._market_for(self._chain_spec(spec, chain)["venue"]), code)
        chain.note_reject(ts_ns / 1e9, verdict.label, verdict.retry_permitted)
        if chain.state is HedgeState.HEDGE_PENDING:
            self._hedge_move(plan, chain, HedgeState.REJECTED, ts_ns, reason)
            self._hedge_after_reject(plan, spec, chain, ts_ns)
        elif chain.state is HedgeState.RETRYING:
            self._hedge_move(plan, chain, HedgeState.UNWINDING, ts_ns, f"retry could not be built: {reason}")

    def _hedge_child_changed(self, plan: ParentPlan, spec: dict[str, Any], chain: HedgeLifecycle, order: ChildOrder, ts_ns: int) -> None:
        mine = [o for o in plan.children if o.order_id in self._chain_children[chain.chain_id]]
        hedged = sum((o.filled_quantity for o in mine), Decimal("0"))
        exposure = Decimal(str(chain.exposure_qty))
        st = order.state
        if chain.state in (HedgeState.HEDGED, HedgeState.RECONCILED, HedgeState.UNWINDING, HedgeState.FAILED, HedgeState.ESCALATED):
            if order.filled_quantity > 0 and float(hedged) > chain.hedged_qty + 1e-12:
                self.ledger.record("HEDGE_LATE_FILL", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, order_id=order.order_id, chain_state=chain.state.value,
                                   hedged=str(hedged))
            return
        if (st in (OrderState.CANCELLED, OrderState.FILLED, OrderState.REJECTED) and hedged < exposure - Decimal("1e-12")
                and (chain.state is HedgeState.RETRYING or order.order_id != self._chain_children[chain.chain_id][-1])):
            # 24 Dec (F12): the end of a hedge order is decided once. The chain waits for its retry, or a later hedge was sent: this end is old, told again (a restart asks the venue about every order, a stream repeats what
            # the reply said). Decided a second time it raised (RETRYING -> RETRYING), used up a retry, or was taken for the end of the hedge that is out. A fill it adds counts: the next hedge is sent for what is left.
            if hedged > Decimal(str(chain.hedged_qty)):
                self.ledger.record("HEDGE_LATE_FILL", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, order_id=order.order_id, chain_state=chain.state.value, hedged=str(hedged))
            return
        if chain.state is HedgeState.UNKNOWN:
            if st is OrderState.FILLED or (st is OrderState.CANCELLED and order.filled_quantity >= order.quantity):
                chain.note_query("found_executed" if hedged >= exposure else "found_partial")
            elif st in (OrderState.ACKNOWLEDGED, OrderState.SENT):
                chain.note_query("found_live")
            elif st is OrderState.PARTIAL:
                chain.note_query("found_partial")
            elif st is OrderState.REJECTED:
                chain.note_query("not_found")
            elif st is OrderState.CANCELLED:
                chain.note_query("found_partial" if order.filled_quantity > 0 else "not_found")
        if st is OrderState.TIMED_OUT:
            if chain.state in (HedgeState.SUBMITTED, HedgeState.RETRYING):
                self._hedge_move(plan, chain, HedgeState.UNKNOWN, ts_ns, "order timed out")
            if chain.state is HedgeState.UNKNOWN and chain.query_failures >= chain.query_attempt_limit:
                self._hedge_unknown_escalation(plan, chain, ts_ns)
            return
        if hedged >= exposure - Decimal("1e-12"):
            self._hedge_move(plan, chain, HedgeState.HEDGED, ts_ns, "fully hedged", filled_qty=float(hedged))
            return
        if st is OrderState.PARTIAL and hedged > Decimal(str(chain.hedged_qty)):
            if chain.state is HedgeState.UNKNOWN:
                self._hedge_move(plan, chain, HedgeState.PARTIALLY_FILLED, ts_ns, "query found a partial fill", filled_qty=float(hedged))
            elif chain.state in (HedgeState.SUBMITTED, HedgeState.PARTIALLY_FILLED):
                self._hedge_move(plan, chain, HedgeState.PARTIALLY_FILLED, ts_ns, "partial hedge fill", filled_qty=float(hedged))
            return
        if st in (OrderState.ACKNOWLEDGED, OrderState.SENT) and chain.state is HedgeState.UNKNOWN and chain._query_result == "found_live":
            self._hedge_move(plan, chain, HedgeState.SUBMITTED, ts_ns, "the venue has the order live")
            return
        terminal_unfilled = st is OrderState.CANCELLED or st is OrderState.FILLED or st is OrderState.REJECTED
        if not terminal_unfilled:
            return
        if st is OrderState.REJECTED:
            if chain.state is HedgeState.UNKNOWN:                                  # the venue says it does not know the order: a replacement is allowed
                self._hedge_after_query_not_found(plan, spec, chain, ts_ns)
                return
            record = next((r for r in reversed(self.reject_records) if r["order_id"] == order.order_id), None)
            chain.note_reject(ts_ns / 1e9, str(record["label"]) if record else "unclassified", bool(record and record["retry_permitted"]))
            if chain.state in (HedgeState.SUBMITTED, HedgeState.HEDGE_PENDING):
                self._hedge_move(plan, chain, HedgeState.REJECTED, ts_ns, f"rejected: {order.reject_reason}")
            self._hedge_after_reject(plan, spec, chain, ts_ns)
            return
        # CANCELLED (an IOC remainder the venue dropped) or FILLED short of the exposure: part may be hedged, the rest needs another child
        if hedged > Decimal(str(chain.hedged_qty)) and chain.state in (HedgeState.SUBMITTED, HedgeState.UNKNOWN, HedgeState.PARTIALLY_FILLED):
            self._hedge_move(plan, chain, HedgeState.PARTIALLY_FILLED, ts_ns, "IOC remainder not filled", filled_qty=float(hedged))
            self._hedge_after_reject(plan, spec, chain, ts_ns)
            return
        if chain.state is HedgeState.UNKNOWN:
            self._hedge_after_query_not_found(plan, spec, chain, ts_ns)
            return
        order.reject_reason = "ioc_expired_unfilled"                               # an IOC the venue dropped unfilled: an engine refusal, not a venue code
        self._classify_reject(plan, order, ts_ns)
        record = next((r for r in reversed(self.reject_records) if r["order_id"] == order.order_id), None)
        chain.note_reject(ts_ns / 1e9, str(record["label"]) if record else "ioc_unfilled", bool(record and record["retry_permitted"]))
        if chain.state is HedgeState.SUBMITTED:
            self._hedge_move(plan, chain, HedgeState.REJECTED, ts_ns, "IOC found nothing inside its cap")
        self._hedge_after_reject(plan, spec, chain, ts_ns)

    def _hedge_after_query_not_found(self, plan: ParentPlan, spec: dict[str, Any], chain: HedgeLifecycle, ts_ns: int) -> None:
        decision = hedge_retry_decision(chain.retries, chain.retry_limit, True, self.hedge_policy.retry_backoff_ns, ts_ns)
        if decision.retry:
            self._hedge_move(plan, chain, HedgeState.RETRYING, ts_ns, "the venue does not know the order: replacement allowed")
            self._hedge_retry_due[chain.chain_id] = decision.due_ns
        else:
            self._hedge_move(plan, chain, HedgeState.UNWINDING, ts_ns, "not at the venue and no retry budget")

    def _hedge_after_reject(self, plan: ParentPlan, spec: dict[str, Any], chain: HedgeLifecycle, ts_ns: int) -> None:
        """The reject table decides: a retryable reject (or an IOC remainder) with budget left is retried after the backoff; anything else is unwound."""
        permitted = chain.state is HedgeState.PARTIALLY_FILLED or bool(chain._last_reject_retry_permitted)
        decision = hedge_retry_decision(chain.retries, chain.retry_limit, permitted, self.hedge_policy.retry_backoff_ns, ts_ns)
        if decision.retry:
            self._hedge_move(plan, chain, HedgeState.RETRYING, ts_ns, "retry permitted")
            self._hedge_retry_due[chain.chain_id] = decision.due_ns
            return
        why = decision.why_not
        if chain.state in (HedgeState.REJECTED, HedgeState.PARTIALLY_FILLED):
            self._hedge_move(plan, chain, HedgeState.UNWINDING, ts_ns, why)

    def _hedge_unknown_escalation(self, plan: ParentPlan, chain: HedgeLifecycle, ts_ns: int) -> None:
        """H16, settled: when status queries keep failing the chain goes to FAILED (the persistent alarm, no new risk until an operator reset) AND the core's kill switch
        trips (the OMS does this on 'unconfirmed order state'). Both, not one: the exposure is of unknown size, so it can be neither hedged nor unwound blind, and
        resting maker orders must stop adding to it. The backtester raises only the alarm; that stays until Phase D."""
        context = self.alert_context(ts_ns)           # taken BEFORE the chain is marked FAILED: the hedge that is still unconfirmed is the pending hedge quantity this alert reports
        self._hedge_move(plan, chain, HedgeState.FAILED, ts_ns, "status queries exhausted")
        self.ledger.record("HEDGE_ALARM", ts_ns, parent_id=plan.parent_id, chain_id=chain.chain_id, reason="unknown_unresolved", kill_switch=self.risk.kill_switch,
                           **{**context, "execution_blocked_reason": context["execution_blocked_reason"] or "hedge_alarm:kill_switch_follows"})
        self.unwind_exhausted_alarms.setdefault(plan.parent_id, {"reason": "hedge_unknown_unresolved", "ts_ns": ts_ns, "chain_id": chain.chain_id})
        if self.residual_policy.persist_stops:                         # P10 fix 5 (owner 3 Dec, OFF): the hold is restored after a restart like UNWIND_EXHAUSTED_ALARM
            self._persist(plan, ts_ns, "HEDGE_ALARM", alarm="HEDGE_ALARM", reason="hedge_unknown_unresolved", chain_id=chain.chain_id)
        if not self.risk.kill_switch:
            self.risk.activate_kill_switch(now_ns=ts_ns, reason="hedge status unresolved", source="OMS_HEDGE_UNKNOWN", ledger=self.ledger)
            self.cancel_open_orders("hedge status unresolved", ts_ns)

    def _hedge_on_query(self, plan: ParentPlan, order: ChildOrder, answered: bool, ts_ns: int) -> None:
        chain = self._chain_of_child.get(order.order_id)
        if chain is None:
            return
        if chain.state in (HedgeState.SUBMITTED, HedgeState.RETRYING):
            self._hedge_move(plan, chain, HedgeState.UNKNOWN, ts_ns, "report deadline passed: the venue is queried")
        if not answered and chain.state is HedgeState.UNKNOWN:
            chain.note_query("failed")

    def _hedge_timer_candidates(self) -> list[int]:
        out = list(self._hedge_retry_due.values())
        if self.sched_rows:
            out += [rows[0][0] for pid, rows in self._hedge_sched.items() if rows and pid in self.plans and self.plans[pid].state != PlanState.CLOSED]      # 9B: the next piece opens on time
        if self.dust_on:
            out += [row["since_ns"] + int(self.hedge_policy.dust_alarm_after_s * 1e9) + 1 for row in self._dust.values()
                    if row["exposure"] != 0 and row["since_ns"] is not None and not row["alarmed"]]          # the age alarm fires on time, not at the next event
            if self.dust_bound_on and (self.dust_bound is None or self.dust_aggregate) and self.hedge_policy.dust_max_age_s is not None:
                out += [row["since_ns"] + int(self.hedge_policy.dust_max_age_s * 1e9) + 1 for row in self._dust.values()
                        if row["exposure"] != 0 and row["since_ns"] is not None and not row.get("age_reached")]          # Phase 2 (aggregate): once a balance's age alarm is raised its timer is done
        for parent_id in self._live_chain_plans():
            plan, chains = self.plans.get(parent_id), self.hedge_chains[parent_id]
            if plan is None or plan.state == PlanState.CLOSED:
                continue                     # EMS 4 Dec step 13: _hedge_progress_all acts only on plans not CLOSED; a timer it never acts on stays due and stops every later timer
            for c in chains.values():
                if c.max_residual_age_s is not None and c.state in self._CHAIN_OPEN and c.exposure_closed_ts is None and c.residual_qty > 1e-12:      # the breach test's own conditions (residual_age_breached)
                    t = int((c.opened_ts + c.max_residual_age_s) * 1e9) + 1
                    while t / 1e9 - c.opened_ts <= c.max_residual_age_s and t < 1 << 62:      # the timer must land where the breach test (float seconds) is true: at today's epoch one float step is about 240 ns, so +1 ns can sit just before it and the timers never converge (found on the v1_10 2i run: a held hedge)
                        t += 64
                    out.append(t)
        return out

    def _hedge_progress_all(self, now_ns: int) -> None:
        if self._hedge_dispatching or self._hedge_finalizing or self._venue_state_applying:
            return
        if self.sched_rows:
            for pid in [p for p in self._hedge_sched if p not in self.plans or self.plans[p].state == PlanState.CLOSED]:
                if pid in self.plans:
                    self._hedge_schedule_cancel(self.plans[pid], now_ns, "the plan closed with pieces still due")
                else:
                    self._hedge_sched.pop(pid, None)
        if self.dust_on:
            self._dust_check(now_ns)
        for parent_id in self._live_chain_plans():
            plan = self.plans.get(parent_id)
            if plan is not None and plan.state != PlanState.CLOSED:
                self._fill_triggered_settle(plan, self._hedge_specs[parent_id], now_ns)

    def _fill_triggered_settle(self, plan: ParentPlan, spec: dict[str, Any], ts_ns: int) -> None:
        if self._hedge_dispatching or self._hedge_finalizing or self._venue_state_applying:
            return
        if self.sched_rows and self._hedge_sched.get(plan.parent_id):
            if any(c.state in (HedgeState.UNWINDING, HedgeState.ESCALATED, HedgeState.FAILED) for c in self.hedge_chains.get(plan.parent_id, {}).values()):
                self._hedge_schedule_cancel(plan, ts_ns, "a hedge chain escalated: the pieces not yet sent go to the plan's unwind")
            else:
                self._hedge_schedule_open_due(plan, spec, ts_ns)
        for chain in list(self.hedge_chains.get(plan.parent_id, {}).values()):
            if chain.state is HedgeState.HEDGE_PENDING and chain.chain_id in self._hedge_held:
                self._hedge_try_dispatch(plan, spec, chain, ts_ns)
            elif chain.state is HedgeState.RETRYING and self._hedge_retry_due.get(chain.chain_id, 1 << 62) <= ts_ns:
                self._hedge_retry_due.pop(chain.chain_id, None)
                self._hedge_try_dispatch(plan, spec, chain, ts_ns)
            elif chain.state is HedgeState.RETRYING and chain.chain_id in self._hedge_held:
                self._hedge_try_dispatch(plan, spec, chain, ts_ns)
            if self._journal_down is not None and chain.chain_id in self._hedge_held:
                continue                                              # 23 Dec: nothing can leave, a hedge or an unwind: the hedge stays first in line for the disk, and the age limit counts again after it was sent
            if chain.state in self._CHAIN_OPEN and chain.residual_age_breached(ts_ns / 1e9):
                self.realism_counters["hedge_residual_age_breaches"] = self.realism_counters.get("hedge_residual_age_breaches", 0) + 1
                self._hedge_retry_due.pop(chain.chain_id, None)
                self._hedge_held.pop(chain.chain_id, None)
                self._hedge_move(plan, chain, HedgeState.ESCALATED, ts_ns, "residual age limit")
        for chain in list(self.hedge_chains.get(plan.parent_id, {}).values()):
            if chain.state is HedgeState.ESCALATED and not self._unknown_state_children(plan, ts_ns):
                self._hedge_move(plan, chain, HedgeState.UNWINDING, ts_ns, "escalated: deterministic unwind")
        if spec.get("split") and plan.state != PlanState.CLOSED:
            self._hedge_split_settle(plan, spec, ts_ns)                           # D4: hand a residual to the venues left, or decide the unwind (it may open chains, so it runs here, not in the yes/no check)
        if plan.state != PlanState.CLOSED and self._fill_triggered_settled(plan, ts_ns):
            self._finalize_plan(plan, ts_ns, self._books)
            self._hedge_after_finalize(plan, ts_ns)

    def _hedge_after_finalize(self, plan: ParentPlan, ts_ns: int) -> None:
        for chain in self.hedge_chains.get(plan.parent_id, {}).values():
            if chain.state is HedgeState.UNWINDING:
                if plan.parent_id in self.unwind_exhausted_alarms:
                    self._hedge_move(plan, chain, HedgeState.FAILED, ts_ns, "unwind attempts exhausted")
                elif plan.state == PlanState.CLOSED and plan.residual_base == 0:
                    handed = self.split_on and chain.chain_id in self._split_handed.get(plan.parent_id, ())       # D4: hedged elsewhere by a split retry, recorded as such (HEDGE_SPLIT_HANDED)
                    self._hedge_move(plan, chain, HedgeState.RECONCILED, ts_ns, "residual hedged by the split retry, reconciled" if handed else "unwound and reconciled",
                                     unwound_qty=chain.exposure_qty - chain.hedged_qty)
            elif chain.state is HedgeState.HEDGED and plan.state == PlanState.CLOSED and plan.residual_base == 0:
                self._hedge_move(plan, chain, HedgeState.RECONCILED, ts_ns, "positions and orders reconciled")

    def hold_new_risk_until_restart_reconciled(self, reason: str = "restart_reconciliation_pending") -> None:
        """Owner 23 Nov (fix a): a live session that can send real orders closes the restart gate at construction, before its feed starts, so no new risk goes out before
        reconcile_account_after_restart has run (that call clears this marker and leaves only what the venues' accounts did not settle)."""
        self.restart_reconcile_gate = True
        self._restart_account_problems.setdefault("ALL", []).append(reason)
        policy, ts = self.order_timeout_policy, self._last_execution_ts_ns
        if policy.restart_adopt_resting_orders and self.parent_child_lifetime_ns is not None:
            # Restart fix 2 (owner 10 Dec, oms.restart_adopt_resting_orders; off = nothing here): the recovered children of the SOR parent are parent children again (parent_of_plan, the session's
            # shared map, starts empty in a new process): the parent child's resting life, and S0 and the edge withdrawals leave them alone, as in the first process. The parent order id is the one in
            # the plan's opportunity id (sor-<parent>-slice<k>-send<n>).
            restored = {}
            for pid, plan in sorted(self.plans.items()):
                oid = plan.opportunity.opportunity_id
                if plan.opportunity.strategy_id == "sor_parent" and pid not in self.parent_of_plan:
                    self.parent_of_plan[pid] = restored[pid] = oid[4:oid.index("-slice")] if oid.startswith("sor-") and "-slice" in oid else oid
            if restored:
                self.ledger.record("RESTART_PARENT_PLANS_RESTORED", ts, plans=len(restored), parent_orders=sorted(set(restored.values())))
        wait = policy.restart_never_placed_after_ns
        if wait is not None:
            # Restart fix 3 (owner 10 Dec, oms.restart_never_placed_after_s; off = nothing here): a recovered order never acknowledged is queried (the recovery's own venue query, moved) no
            # earlier than its send time plus the wait, so an order still on its way can land first. "Unknown to venue" then = never placed (_restart_never_placed_settle).
            for pid in sorted(self._restart_unreconciled):
                plan = self.plans.get(pid)
                for order in (plan.children if plan is not None else ()):
                    if order.order_id in self._restart_dispatched or not self._restart_never_acknowledged(order):
                        continue
                    t0, basis = self._restart_order_t0(plan, order, ts, ack_first=False)
                    due = max(t0 + wait, ts)
                    if order.order_id in self._report_deadlines:
                        self._report_deadlines[order.order_id][0] = max(self._report_deadlines[order.order_id][0], due)
                        self._requery_orders.add(order.order_id)
                    else:
                        self._watch_order(order, due, immediate=True, count_unknown=False)
                    self._restart_dispatched[order.order_id] = {"parent_id": pid, "sent_ts_ns": t0, "sent_basis": basis, "wait_ns": wait, "due_ns": due}
                    self.ledger.record("RESTART_ORDER_RECHECK_SET", ts, parent_id=pid, order_id=order.order_id, venue=order.venue, local_state=order.state.value,
                                       sent_ts_ns=t0, sent_basis=basis, wait_ns=wait, due_ns=due)

    @staticmethod
    def _restart_never_acknowledged(order: ChildOrder) -> bool:
        """Restart fix 3: DISPATCHED and never acknowledged: built or sent, no exchange order id in any report."""
        return order.state in (OrderState.SENT, OrderState.CREATED) and not any(row.get("venue_order_id") for row in order.state_updates)

    @staticmethod
    def _restart_order_t0(plan: ParentPlan, order: ChildOrder, before_ns: int, *, ack_first: bool) -> tuple[int, str]:
        """Restart fixes 2 and 3: an order's ORIGINAL time from the reports the first process kept (a venue read at or after `before_ns`, the restart's own, is left out): its first acknowledgement (ack_first; the
        time the first process armed the resting life from), else its send, else the plan's creation. Returns (ts_ns, basis)."""
        rows = [r for r in order.state_updates if r.get("source") != OrderUpdateSource.REST_QUERY.value or int(r.get("observed_ts_ns") or 0) < before_ns]     # not this restart's own venue reads
        for state, basis in ((("ACKNOWLEDGED", "first_process_ack"),) if ack_first else ()) + (("SENT", "send_time"),):
            hit = next((r for r in rows if r.get("state") == state and r.get("event_ts_ns") is not None), None)
            if hit is not None:
                return int(hit["event_ts_ns"]), basis
        return int(plan.opportunity.observed_ts_ns), "plan_created"

    def _restart_adopt_open_orders(self, plans: list[ParentPlan], venue_orders: dict[str, VenueOrderSnapshot], now_ns: int) -> int:
        """Restart fix 2 (owner 10 Dec, oms.restart_adopt_resting_orders): every recovered post-only order the venue still holds open is adopted with the resting life the first process gave it
        (_order_lifetime_of: the parent child's life for a parent child, else order_lifetime_ns), counted from its ORIGINAL acknowledgement, else its send. A life already over is armed at now,
        so _expire_due_orders cancels it at once (never at a time before the restart). One RESTART_ORDER_ADOPTED row per order. Returns the count."""
        n = 0
        for plan in plans:
            life = self._order_lifetime_of(plan)
            for order in plan.children:
                snap = venue_orders.get(order.order_id)
                if not order.post_only or snap is None or snap.state not in RESTING_ORDER_STATES or order.state not in LIVE_ORDER_STATES:
                    continue
                t0, basis = self._restart_order_t0(plan, order, now_ns, ack_first=True)
                row: dict[str, Any] = {"parent_id": plan.parent_id, "order_id": order.order_id, "venue": order.venue, "venue_state": snap.state.value, "lifetime_ns": life,
                                       "parent_child": plan.parent_id in self.parent_of_plan, "t0_ns": t0, "t0_basis": basis}
                if life is None:
                    row["action"] = "rests: no lifetime rule (as in the first process)"
                else:
                    deadline = t0 + life
                    self._lifetime_deadlines[order.order_id] = max(deadline, now_ns)
                    row.update(deadline_ns=deadline, action="cancel_at_restart: its life was over" if deadline <= now_ns else "rests_until_deadline")
                self.ledger.record("RESTART_ORDER_ADOPTED", now_ns, **row)
                n += 1
        return n

    def _restart_never_placed_settle(self, plan: ParentPlan, order: ChildOrder, status: VenueOrderStatus | None, ts_ns: int, via: str) -> None:
        """Restart fix 3 (owner 10 Dec): the re-check of a recovered order never acknowledged. The venue knows it (`status.state` set, or the account snapshot listed it): seen, nothing more.
        Unknown to the venue (the query path has made it REJECTED with zero fill): RESTART_ORDER_NEVER_PLACED, and a plan that is now closed with every order final leaves the restart gate
        (its plan_unreconciled problem is removed; a venue left with no problem is dropped), so the gate opens if nothing else holds it."""
        info = self._restart_dispatched.pop(order.order_id, None)
        if info is None:
            return
        info = {k: v for k, v in info.items() if k != "parent_id"}
        if status is None or status.state is not None:
            self.ledger.record("RESTART_ORDER_SEEN_AT_VENUE", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, via=via,
                               venue_state=(status.state.value if status is not None and status.state is not None else ""), **info)
            return
        settled = plan.parent_id in self._restart_unreconciled and plan.state == PlanState.CLOSED and all(o.state in TERMINAL_ORDER_STATES for o in plan.children)
        if settled:
            self._restart_unreconciled.discard(plan.parent_id)
            note = f"plan_unreconciled:{plan.parent_id}"
            for name in list(self._restart_account_problems):
                rows = [r for r in self._restart_account_problems[name] if r != note]
                if rows:
                    self._restart_account_problems[name] = rows
                else:
                    del self._restart_account_problems[name]
        self.ledger.record("RESTART_ORDER_NEVER_PLACED", ts_ns, parent_id=plan.parent_id, order_id=order.order_id, venue=order.venue, via=via, order_state=order.state.value,
                           filled=str(order.filled_quantity), plan_state=plan.state.value, plan_left_restart_gate=settled,
                           gate_open=not (self._restart_unreconciled or self._restart_account_problems), **info)
        self._persist(plan, ts_ns, "RESTART_ORDER_NEVER_PLACED", order_id=order.order_id, sent_ts_ns=info["sent_ts_ns"], wait_ns=info["wait_ns"])

    def acknowledge_restart_orders(self, orders: Iterable[tuple[str, str]], reference: str) -> None:
        """Owner 4 Dec: an operator's explicit acknowledgement of named venue orders no plan knows (testnet drill orders). In reconcile_account_after_restart a listed order passes ONLY while the venue
        shows it closed (filled, cancelled, rejected, timed out), and then its executions pass too; an open listed order, the same id on another venue, any unlisted order and a venue position that
        differs from the ledger still hold new risk. `reference` says who acknowledged and why; it is written to the ledger with every use. Never called: OFF."""
        listed = frozenset((str(v).upper(), str(o)) for v, o in orders)
        if not str(reference or "").strip():
            raise ValueError("an acknowledgement needs a reference (who acknowledged, and why)")
        if not listed or any(not v or not o for v, o in listed):
            raise ValueError("an acknowledgement names at least one order, each with its venue and order id")
        self._restart_acknowledged, self._restart_ack_reference = listed, str(reference).strip()

    def reconcile_account_after_restart(self, venues: Mapping[str, Any], now_ns: int, books: dict[tuple[str, str], OrderBook] | None = None) -> dict[str, Any]:
        """Owner 13 Nov (exchange-side restart reconciliation). After a restart the OMS asks every venue for its account (`venues[name].account_snapshot(since_ns)` -> VenueAccountSnapshot: orders open and
        closed, executions, positions), books what happened while it was down ONCE, and takes no new risk until the venue and the OMS agree. Closes the restart_reconcile_gate first, so a quote cannot go out
        while the fetch is under way.
        For each recovered open plan the venue's order state is put through reconcile_plan (cumulative, so a fill is booked once however often this runs; the hedge a missed maker fill triggers is sent there).
        Executions are de-duplicated by execution id and must add up, per order, to the venue's own order state. A venue order whose client id is no plan's is NOT cancelled (it may not be ours): it is flagged and
        holds new risk. A venue whose snapshot cannot be fetched stays unreconciled. The venue position is compared with the ledger last, less what this call itself sent. `books` are the live books (the hedge of a missed maker fill is priced on them). Returns what was found and done; every
        step is a ledger event."""
        self.restart_reconcile_gate = True
        self._restart_account_problems = {}
        if books:
            self._books.update(books)                                      # the hedge of a missed maker fill needs the hedge venue's book (a running session already has them)
        open_plans = [p for p in self.plans.values() if p.state != PlanState.CLOSED]
        since_ns = min((p.opportunity.observed_ts_ns for p in open_plans), default=self._last_execution_ts_ns)
        since_basis = "open_plans" if open_plans else "last_persisted_state"
        if since_ns <= 0:                                                  # nothing was ever persisted: ask for the default lookback, never from the epoch (a venue keeps no such history and the fetch would refuse)
            since_ns, since_basis = max(0, now_ns - self.restart_default_lookback_ns), "default_lookback"
        snapshots: dict[str, VenueAccountSnapshot] = {}
        gap_ns = now_ns - since_ns
        gap_exceeded = gap_ns > self.restart_default_lookback_ns
        if gap_exceeded:                                                   # owner 13 Nov: a gap longer than the lookback is not reconciled automatically; it is reported and the gate stays closed (an operator reconciles, or raises the lookback knowingly)
            note = f"restart_gap_exceeds_lookback:{gap_ns / 3.6e12:.1f}h>{self.restart_default_lookback_ns / 3.6e12:.1f}h"
            for name in venues:
                self._restart_account_problems.setdefault(name, []).append(note)
            self.ledger.record("RESTART_GAP_EXCEEDS_LOOKBACK", now_ns, gap_ns=gap_ns, lookback_ns=self.restart_default_lookback_ns, since_ns=since_ns, since_basis=since_basis, venues=sorted(venues))
        for name, venue in ({} if gap_exceeded else venues).items():
            try:
                snap = venue.account_snapshot(since_ns)
            except ValueError as exc:                                    # the adapter refused: the window is beyond what the venue keeps (or a hedge-mode account): not a transient failure, named as such
                snap = None
                self._restart_account_problems.setdefault(name, []).append(f"account_snapshot_refused:{str(exc)[:100]}")
            except Exception as exc:                                     # noqa: BLE001 - any fetch failure keeps the gate closed
                snap = None
                self._restart_account_problems.setdefault(name, []).append(f"account_fetch_failed:{type(exc).__name__}")
            if snap is None:
                self._restart_account_problems.setdefault(name, ["account_fetch_failed:none"])
                continue
            snapshots[name] = snap
        known_orders = {o.order_id for p in self.plans.values() for o in p.children}
        booked_before = {o.order_id: o.filled_quantity for p in open_plans for o in p.children}
        children_before = {o.order_id for p in self.plans.values() for o in p.children}
        venue_orders = {o.order_id: o for snap in snapshots.values() for o in snap.orders}
        executions: dict[str, dict[str, Any]] = {}
        for snap in snapshots.values():
            for ex in snap.executions:
                executions.setdefault(ex.order_id, {})[ex.execution_id] = ex          # a repeated execution id is the same execution
        executed = {oid: sum((e.quantity for e in rows.values()), Decimal("0")) for oid, rows in executions.items()}
        reported_unknown: dict[str, list[str]] = {}
        acknowledged: dict[str, list[str]] = {}
        for name, snap in snapshots.items():
            for oid, order in ((o.order_id, o) for o in snap.orders):
                if oid not in known_orders:
                    if (name, oid) in self._restart_acknowledged and order.state in TERMINAL_ORDER_STATES:
                        # owner 4 Dec: an order the operator acknowledged by venue and id, closed at the venue: it holds nothing (the position check below still applies)
                        acknowledged.setdefault(name, []).append(oid)
                    elif order.state in RESTART_REPORT_ONLY_STATES and order.filled_quantity == 0 and oid not in executions:
                        # owner 23 Nov: an order no plan knows that the venue shows CLOSED with no fill (its own filled quantity) cannot have moved the position: reported, it holds nothing.
                        # The venue position against the ledger (below) must still agree, and an execution for it, an open one or one with any fill still holds new risk.
                        reported_unknown.setdefault(name, []).append(oid)
                    else:
                        self._restart_account_problems.setdefault(name, []).append(f"unknown_venue_order:{oid}")
        for name, oids in sorted(reported_unknown.items()):
            self.ledger.record("RESTART_UNKNOWN_ORDER_REPORTED", now_ns, venue=name, order_ids=sorted(oids), rule="closed_with_no_fill_reported_only", count=len(oids))
        for name, snap in snapshots.items():                               # fix 4 Dec: every venue's executions, under that venue's name (since fd056d2 this sat inside the loop above: only a venue with a closed unfilled stray was checked, and with the last snapshot of the loop before)
            open_here = {o.order_id for o in snap.orders if o.state not in TERMINAL_ORDER_STATES}
            for oid in {e.order_id for e in snap.executions} - known_orders:
                if (name, oid) in self._restart_acknowledged and oid not in open_here:
                    if oid not in acknowledged.get(name, []):
                        acknowledged.setdefault(name, []).append(oid)          # listed, its order outside the window: its executions pass (the position check below still applies)
                    continue
                self._restart_account_problems.setdefault(name, []).append(f"execution_for_unknown_order:{oid}")
        for name, oids in sorted(acknowledged.items()):
            self.ledger.record("RESTART_UNKNOWN_ORDER_ACKNOWLEDGED", now_ns, venue=name, order_ids=sorted(oids), count=len(oids), reference=self._restart_ack_reference,
                               executions=sum(1 for e in snapshots[name].executions if e.order_id in set(oids)))
        booked_executions = 0
        for plan in open_plans:
            mine = {o.order_id for o in plan.children}                           # before reconcile_plan: a hedge it sends is not part of what the venue could have reported
            plan_orders = {}
            for oid in mine & set(venue_orders):
                snap = venue_orders[oid]
                if snap.filled_quantity > 0 and snap.average_price == 0 and oid in executions:          # a venue that gives no average: the volume-weighted price of its executions
                    rows = executions[oid].values()
                    snap = replace(snap, average_price=sum((e.quantity * e.price for e in rows), Decimal("0")) / sum((e.quantity for e in rows), Decimal("1")))
                plan_orders[oid] = snap
            plan_executed = {oid: executed.get(oid, Decimal("0")) for oid in mine & set(venue_orders)} if executions else None
            self.reconcile_plan(plan.parent_id, plan_orders, now_ns, venue_executions=plan_executed)
            if (plan.parent_id in self._restart_unreconciled and set(plan_orders) >= mine                    # a plan whose every order the venue reported and whose account agrees (an order still resting, say) is reconciled: it need not be finished
                    and not self._reconciliation_disagreements(plan, plan_orders, plan_executed, None)):
                self._restart_unreconciled.discard(plan.parent_id)
                self.ledger.record("RESTART_PLAN_RECONCILED_LIVE", now_ns, parent_id=plan.parent_id, plan_state=plan.state.value)
            booked_executions += sum(1 for oid in plan_orders if plan_orders[oid].filled_quantity > booked_before.get(oid, Decimal("0")))
        for oid in sorted(set(self._restart_dispatched) & set(venue_orders)):                 # restart fix 3: an order the venue's account lists was placed (empty when off)
            plan = self.plans.get(self._restart_dispatched[oid]["parent_id"])
            order = next((o for o in plan.children if o.order_id == oid), None) if plan is not None else None
            if order is not None:
                self._restart_never_placed_settle(plan, order, None, now_ns, "account_snapshot")
        adopted = self._restart_adopt_open_orders(open_plans, venue_orders, now_ns) if self.order_timeout_policy.restart_adopt_resting_orders else None     # restart fix 2 (off: None)
        # what this call itself sent (a hedge for a missed maker fill) is not in the venue's position as fetched
        sent_here: dict[tuple[str, str], Decimal] = {}
        for plan in self.plans.values():
            for o in plan.children:
                if o.order_id not in children_before and o.filled_quantity:
                    key = (o.venue, o.instrument_id)
                    sent_here[key] = sent_here.get(key, Decimal("0")) + (o.filled_quantity if o.side == Side.BUY else -o.filled_quantity)
        for name, snap in snapshots.items():
            for instrument_id, position in snap.positions.items():
                key = (name, instrument_id)
                expected = self.ledger.positions.get(key, Decimal("0")) - sent_here.get(key, Decimal("0"))
                if expected != position:
                    self._restart_account_problems.setdefault(name, []).append(f"venue_position_differs:{instrument_id}")
        for plan in open_plans:                                           # a plan the venue's account did not settle stays unreconciled
            if plan.parent_id in self._restart_unreconciled:
                for name in {o.venue for o in plan.children}:
                    self._restart_account_problems.setdefault(name, []).append(f"plan_unreconciled:{plan.parent_id}")
        report = {"venues_fetched": sorted(snapshots), "since_ns": since_ns, "since_basis": since_basis, "gap_hours": round(gap_ns / 3.6e12, 3), "recovered_open_plans": len(open_plans), "orders_with_a_booked_fill_here": booked_executions,
                  "problems": {k: sorted(set(v)) for k, v in self._restart_account_problems.items()}, "gate_open": not (self._restart_unreconciled or self._restart_account_problems),
                  "unknown_closed_unfilled_reported": {k: len(v) for k, v in sorted(reported_unknown.items())},
                  **({"adopted_resting_orders": adopted} if adopted is not None else {}),
                  **({"never_placed_rechecks_pending": len(self._restart_dispatched)} if self.order_timeout_policy.restart_never_placed_after_ns is not None else {}),
                  **({"acknowledged_by_operator": {k: len(v) for k, v in sorted(acknowledged.items())}} if self._restart_acknowledged else {})}
        self.ledger.record("RESTART_ACCOUNT_RECONCILIATION", now_ns, **{k: v for k, v in report.items() if k != "since_ns"}, since_ns=since_ns)
        return report

    def _reconciliation_disagreements(
        self, plan: ParentPlan, venue_orders: dict[str, VenueOrderSnapshot], venue_executions: dict[str, Decimal] | None,
        venue_positions: dict[tuple[str, str], Decimal] | None,
    ) -> list[str]:
        """What the venue's account says that the OMS does not (owner 12 Nov, late success): empty when client order ids, exchange order ids, execution reports and the venue position all agree. Checked only for what was supplied."""
        if venue_executions is None and venue_positions is None:
            return []
        out: list[str] = []
        ours = {o.order_id: o for o in plan.children}
        for oid, snap in venue_orders.items():
            if oid not in ours and snap.venue_order_id and any(o.venue == snap.venue for o in ours.values()):
                out.append(f"client_order_id_unknown:{oid}")
        known_exchange_ids = {}
        for o in plan.children:
            for row in o.state_updates:
                if row.get("venue_order_id"):
                    known_exchange_ids.setdefault(o.order_id, set()).add(str(row["venue_order_id"]))
        for oid, snap in venue_orders.items():
            ids = known_exchange_ids.get(oid)
            if ids and snap.venue_order_id and snap.venue_order_id not in ids:
                out.append(f"exchange_order_id_differs:{oid}")
        for oid, executed in (venue_executions or {}).items():
            order, snap = ours.get(oid), venue_orders.get(oid)
            if order is None:
                out.append(f"execution_for_unknown_order:{oid}")
            elif snap is not None and snap.filled_quantity != executed:
                out.append(f"executions_differ_from_venue_order_state:{oid}")
            elif order.filled_quantity != executed:
                out.append(f"executions_differ_from_booked:{oid}")
        for key, position in (venue_positions or {}).items():
            if self.ledger.positions.get(key, Decimal("0")) != position:
                out.append(f"venue_position_differs:{key[0]}")
        return out

    def reconcile_plan(
        self,
        parent_id: str,
        venue_orders: dict[str, VenueOrderSnapshot],
        now_ns: int,
        venue_executions: dict[str, Decimal] | None = None,
        venue_positions: dict[tuple[str, str], Decimal] | None = None,
    ) -> ParentPlan:
        """Converge a recovered local plan through canonical REST order updates.
        Owner 12 Nov (late success): when the venue's execution reports (`venue_executions`: client order id -> executed quantity) and its position (`venue_positions`: (venue, instrument) -> position) are given, the
        recovered plan is released from `restart_reconcile_gate` only when FOUR things agree: the client order ids (every order the venue reports is one of the plan's), the exchange order ids (none contradicts the one
        already known), the execution reports (their sum per order equals the venue's order state AND what the OMS booked) and the venue position (equals the ledger's). A disagreement keeps the gate closed."""
        try:
            plan = self.plans[parent_id]
        except KeyError as exc:
            raise ValueError(f"unknown parent plan {parent_id}") from exc
        unresolved = []
        # Follow-up item 4 (owner 23 Nov, A3 T3): every venue state of the batch is applied BEFORE the hedge timers judge the plan. Applied one by one, a restart later than the residual age
        # (5 s) escalated the chain on the maker's update, before the hedge's own FILLED was read: the hedge then counted as a late fill and the chain ended "unwound" (hedged 0, unwound all).
        self._venue_state_applying += 1
        try:
            self._reconcile_plan_apply(plan, parent_id, venue_orders, now_ns, unresolved)
        finally:
            self._venue_state_applying -= 1
        if parent_id in self._hedge_specs and plan.state != PlanState.CLOSED:
            self._fill_triggered_settle(plan, self._hedge_specs[parent_id], now_ns)
        return self._reconcile_plan_tail(plan, parent_id, venue_orders, now_ns, unresolved, venue_executions, venue_positions)

    def _reconcile_plan_apply(self, plan: ParentPlan, parent_id: str, venue_orders: dict[str, VenueOrderSnapshot], now_ns: int, unresolved: list[str]) -> None:
        for order in plan.children:
            snapshot = venue_orders.get(order.order_id)
            if snapshot is None:
                unresolved.append(order.order_id)
                continue
            if snapshot.venue != order.venue:
                raise ValueError(f"venue mismatch for recovered order {order.order_id}")
            if snapshot.instrument_id != order.instrument_id:
                raise ValueError(f"instrument mismatch for recovered order {order.order_id}")
            event_type = {
                OrderState.ACKNOWLEDGED: ExecutionEventType.ACKNOWLEDGED,
                OrderState.PARTIAL: ExecutionEventType.PARTIAL,
                OrderState.FILLED: ExecutionEventType.FILLED,
                OrderState.REJECTED: ExecutionEventType.REJECTED,
                OrderState.TIMED_OUT: ExecutionEventType.TIMED_OUT,
                OrderState.CANCELLED: ExecutionEventType.CANCELLED,
                OrderState.CREATED: ExecutionEventType.ACKNOWLEDGED,
                # A venue never reports these (they are OMS-side); an order it holds is working.
                OrderState.SENT: ExecutionEventType.ACKNOWLEDGED,
                OrderState.CANCEL_PENDING: ExecutionEventType.ACKNOWLEDGED,
                OrderState.AMEND_PENDING: ExecutionEventType.ACKNOWLEDGED,
            }[snapshot.state]
            update_ts = snapshot.observed_ts_ns or now_ns
            self.ingest_order_update(CanonicalOrderUpdate(
                update_id=stable_id(
                    "rest-order-update", order.order_id, snapshot.venue_order_id,
                    snapshot.state.value, snapshot.filled_quantity, update_ts,
                ),
                source=OrderUpdateSource.REST_QUERY,
                parent_order_id=parent_id, order_id=order.order_id,
                venue=order.venue, instrument_id=order.instrument_id,
                state=event_type, event_ts_ns=update_ts, observed_ts_ns=now_ns,
                cumulative_filled_quantity=snapshot.filled_quantity,
                average_price=snapshot.average_price, fee=snapshot.fee,
                venue_order_id=snapshot.venue_order_id,
            ))

    def _reconcile_plan_tail(self, plan: ParentPlan, parent_id: str, venue_orders: dict[str, VenueOrderSnapshot], now_ns: int, unresolved: list[str],
                             venue_executions: dict[str, Decimal] | None, venue_positions: dict[tuple[str, str], Decimal] | None) -> ParentPlan:
        for order in plan.children:
            if order.filled_quantity and order.fee == 0:
                self._price_fills(order, now_ns)
                self.ledger.apply_fill(order, now_ns)
        self._recompute_plan_economics(plan, now_ns)
        disagreements = self._reconciliation_disagreements(plan, venue_orders, venue_executions, venue_positions)
        if disagreements:
            self.ledger.record("RECONCILIATION_DISAGREEMENT", now_ns, parent_id=parent_id, disagreements=disagreements, gate_stays_closed=True)
            self._restart_unreconciled.add(parent_id)
        if not disagreements and plan.state == PlanState.CLOSED and all(o.state in TERMINAL_ORDER_STATES for o in plan.children if o.order_id in unresolved):
            self._restart_unreconciled.discard(parent_id)          # the venue's account was applied and the fills it carried have already closed the plan (the hedge they triggered included: it is terminal here, the venue was not asked about it)
        if unresolved:
            self._persist(
                plan, now_ns, "RECONCILIATION_PENDING", unresolved_order_ids=unresolved
            )
            return plan
        if not all(order.state in TERMINAL_ORDER_STATES for order in plan.children):
            self._persist(
                plan, now_ns, "RECONCILIATION_PENDING",
                unresolved_order_ids=[],
                nonterminal_order_ids=[
                    order.order_id for order in plan.children
                    if order.state not in TERMINAL_ORDER_STATES
                ],
            )
            return plan
        self._persist(
            plan, now_ns, "VENUE_RECONCILED",
            reconciled_order_ids=sorted(venue_orders),
        )
        result = self._finalize_plan(plan, now_ns, self._books)
        if not disagreements:
            self._restart_unreconciled.discard(parent_id)
        self.ledger.record(
            "PLAN_RECONCILED_FROM_VENUE",
            now_ns,
            parent_id=parent_id,
            residual_base=plan.residual_base,
            net_pnl=plan.net_pnl,
        )
        return result
