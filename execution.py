from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from enum import StrEnum
from functools import partial
import time
import json
from pathlib import Path
import threading
from typing import Any, Callable, Protocol

from .instruments import InstrumentMaster
from .models import Side, TradeEvent, stable_id
from .orderbook import OrderBook


ORDER_API_SCHEMA_VERSION = "1.0.0"


class OrderAction(StrEnum):
    SUBMIT = "SUBMIT"
    CANCEL = "CANCEL"
    REPLACE = "REPLACE"


class OrderType(StrEnum):
    LIMIT = "LIMIT"
    MARKET = "MARKET"


class TimeInForce(StrEnum):
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"


class MakerTakerIntent(StrEnum):
    MAKER = "MAKER"
    TAKER = "TAKER"
    ANY = "ANY"


class DispatchPolicy(StrEnum):
    DETERMINISTIC_SEQUENTIAL = "DETERMINISTIC_SEQUENTIAL"
    FILL_TRIGGERED = "FILL_TRIGGERED"          # maker first; each maker fill opens a hedge chain (oms.py, Phase C)


class UnwindUrgency(StrEnum):
    PASSIVE = "PASSIVE"
    NORMAL = "NORMAL"
    AGGRESSIVE = "AGGRESSIVE"


@dataclass(frozen=True, slots=True)
class ResidualPolicy:
    """Fail-closed size, time, venue and execution controls for residual risk."""

    max_residual_base: Decimal
    max_residual_age_ns: int
    hedge_venue_priority: tuple[str, ...] = ()
    unwind_urgency: UnwindUrgency = UnwindUrgency.NORMAL
    unwind_price_slippage_bps: Decimal = Decimal("15")      # owner 8 Nov 2026: 15 bps, DECISION_PENDING_CALIBRATION (was 10 in the core)
    allow_risk_reducing_under_stop: bool = True
    max_unwind_attempts: int = 3          # 2026-11-02 owner decision: 3, as the v1 profile (was 2); exhaustion -> UNWIND_EXHAUSTED_ALARM
    max_one_sided_notional: Decimal = Decimal("Infinity")
    # While any plan is in residual breach no new risk is admitted; if the
    # breach is still open after ``kill_after_ns`` the kill switch trips.
    hold_new_risk_on_breach: bool = True
    kill_after_ns: int | None = None
    # Owner 30 Nov (H04 case B, R1 + R2; built 2 Dec, OFF): when EVERY unwind venue has been untradable for longer than max_residual_age, a persistent UNWIND_NO_VENUE_ALARM (held with the
    # unwind-exhausted alarms: it blocks new risk, the operator reset clears it, and the session feeds it to the breaker's failed-unwind rule); at kill_after the kill switch plus that alarm and an
    # EXPOSURE_OPEN_NOT_FLATTENED record with the confirmed and possible exposure. No order is sent (R3, a blind reduce-only order, is NOT approved). False = today's behaviour.
    unwind_no_venue_alarm: bool = False
    # K3B phase 2 step 2 (owner 2 Dec): with three or more venues, each venue's residual bound (one lot of that venue under silent_carry_bound below_one_lot), read by the plan's hedge venue
    # by name. Empty (every two-venue profile) = the single max_residual_base, as before.
    max_residual_base_by_venue: tuple[tuple[str, Decimal], ...] = ()
    # Owner 3 Dec (item 2): after the residual clock the AGGRESSIVE unwind stays a LIMIT IOC at the touch -/+ this band (bps). None (default) = today's unbanded MARKET IOC.
    aggressive_unwind_band_bps: Decimal | None = None
    # Owner 3 Dec (item 3): an unwind-exhausted plan is no longer "plan-managed" (the breaker's net flatten includes it) and, at the kill switch, its residual goes to ONE flatten plan
    # unless the breaker already took it. False (default) = today.
    exhausted_flatten: bool = False
    exhausted_flatten_max_attempts: int = 10          # the kill path's flatten: the breaker flatten's retry limit (tripped_unwind_retries 10 in v1_18)
    # Coordinator queue item 4 (owner 3 Dec, H04 case B): RESIDUAL_* rows only when the plan's state, residual, unwind attempts or open unwind orders change (repeats counted as
    # residual_events_suppressed). False (default) = a row on every evaluation, as before.
    events_on_change: bool = False
    # P10 (owner 3 Dec; profile block operations): persist_stops = a latched kill switch and a TRIPPED breaker are saved in the plan store and restored latched after a restart, and
    # UNWIND_NO_VENUE_ALARM / the HEDGE_ALARM hold are restored like UNWIND_EXHAUSTED_ALARM; lot_residual_alarm_blocks = HEDGE_LOT_RESIDUAL_ALARM holds new risk and clears with the residual.
    persist_stops: bool = False
    lot_residual_alarm_blocks: bool = False
    # REMAINING ORDER 4 Dec, Part 1.1 (owner): an ENTRY plan's unwind tries its maker venue (the venue holding the position) first (a closing plan keeps the configured order and completes the
    # close reduce-only: owner 4 Dec 21:30); the other venue only when the maker venue cannot unwind (no tradable
    # book, below its minimum, or the order refused), and then with UNWIND_ON_FLAT_VENUE_ALARM (a record, once per plan; it does not hold new risk: ASSUMED). An unfilled maker-venue unwind is retried
    # there, not sent to the other venue. The reduce-only flag is unchanged (F05 b). No effect on a flatten plan (it already closes where the position is). False (default) = the configured order.
    unwind_maker_venue_first: bool = False
    # Step 8b finding (30 Oct w2, enforce) and the owner's option (a), 7 Dec 2026 ("Round unwinds (a)"): an unwind that would leave a remainder no OTHER unwind venue of the plan can close
    # (below its lot, minimum quantity or minimum notional, or no tradable book) is lowered one lot at a time until the remainder is closable elsewhere (UNWIND_ROUNDED_TO_CLOSABLE); if that takes it
    # below this venue's minimum, nothing is sent here (UNWIND_VENUE_SKIPPED remainder_not_closable) and the next venue takes the whole residual. No lower quantity that works = sent as before.
    # Not for a flatten plan (it closes where the position is). False (default) = today.
    unwind_leave_closable: bool = False
    # 14 Dec (owner: "build the pair_positions fix"; only read with arb.close_reservation on): how the OMS answers which pairs are open and what a close may still use. recompute (default) = add up the fills of
    # every plan of the session at every read (today: it gets slower with the session's age); incremental = keep the answers and add up again only the plans something changed on; check = both, and a
    # difference stops the run (tests and replays).
    pair_positions: str = "recompute"
    # 14 Dec (owner's D0: a session must not get slower with its age): the ledger's account sums and event counts, the risk check's exposure sums and the list of unfinished plans. recompute (default) = read every
    # event and every plan of the session at every use (today); incremental = keep them and add only what is new; check = both, and a difference stops the run (tests and replays).
    running_totals: str = "recompute"
    # 16 Dec (owner: "Yes, saves first"; hedge path proposal 1): a report with a fill and everything it leads to write their rows of the plan store in one step to the disk before an order leaves, and the rest in
    # one at the end of the report, instead of one step per row. The same rows in the same order. A save that fails stops the order, as today. False (default) = one step per row.
    fill_one_save: bool = False
    # 23 Dec (F10B; owner: "cut short and go ahead"): the same for every message of the session's loop, by kind. market = a book, a trade or a timer tick (a quote sent was 14 to 15 steps); venue = the reply to a
    # request or a private stream message (a hedge's reply was 9). What a request needs on the disk is still written before it is handed over. () (default) = one step per row.
    message_one_save: tuple[str, ...] = ()
    # 23 Dec (F10C step one; read only with oms.order_gateway): when a reply reaches the loop, the oldest hedge of ANOTHER plan waiting for that lane leaves before the reply is handled. A hedge of the same plan
    # waits for the reply, as today. False (default) = the reply is handled first.
    hedge_lane_early: bool = False
    # 31 Dec (order F16a; owner: "Build it"): the records of a hedge (its cost estimate, its shadow route, the rows to the session's files) are written after it was handed over, with the inputs of the decision.
    # False (default) = before.
    hedge_records_after_send: bool = False
    # 16 Dec (owner: "Yes, build it next"; one refused opening quote stopped a session): an arbitrage plan refused before anything was sent ends with its orders REJECTED ("not sent: ..."), also when such a closed
    # plan is loaded from the journal after a restart. False (default) = they stay CREATED, and the strategy counts them as live quotes for the rest of the session.
    unsent_orders_final: bool = False
    # 23 Dec (owner's follow-up order, F4b): the order journal can't be written for longer than this: every resting maker quote is cancelled and JOURNAL_OUTAGE_ALARM names the open exposure and its age, again
    # every minute until the disk is back or an operator acts. None (default) = the quotes stay. Value ASSUMED, the owner's.
    journal_outage_limit_ns: int | None = None
    # Build instructions of 7 Dec, Step 1e (the 7 Dec code-gap review: the hedge clock started at local receipt): a hedge chain's deadline clock and the plan's residual clock start at the
    # venue's execution time of the maker fill when the order update carries one earlier than its receipt, else at local receipt; HEDGE_CHAIN_OPENED says which. False (default) = local receipt.
    clock_from_venue_time: bool = False
    # Implementation plan gap row 3 (owner 10 Dec, "Yes, build them"): full order identity and an internal cross check for every flow. Every order the OMS sends carries its strategy id and risk class
    # (increasing, reducing, emergency); a taker order that would reach our own resting order of ANOTHER plan (same venue and instrument, other side, price reached) is handled by its class:
    # increasing = not sent (SELF_CROSS_REFUSED); reducing or emergency = our resting order is cancelled first, then it goes (SELF_CROSS_CANCELLED_RESTING). The venue's self-trade mode stays the
    # backstop (the cancel may still be in flight when the taker arrives). False (default) = neither label, no check.
    order_identity: bool = False
    order_purpose: bool = False            # Build instructions of 7 Dec, Step 1c (OFF): every order the OMS sends carries a purpose from its kind (entry, exit, hedge, residual, emergency); the label follows the order's risk flags, so no rate tier moves
    # SOR AND DESK ORDER (owner 5 Dec) part 2: the residual rule from one quote to one PARENT order. The OMS sums the open residual of every plan of one parent order (OMS.parent_of_plan, set by the
    # session for a parent's increments only): above parent_max_residual_base, or a residual older than parent_hedge_deadline_ns, is a PARENT_RESIDUAL_BREACH (a record once per parent and breach kind,
    # and new risk is held while it lasts, like a plan's residual breach). None (default) = no parent rule (today).
    parent_max_residual_base: Decimal | None = None
    parent_hedge_deadline_ns: int | None = None
    # labels read from the config (oms.residual.decision_status / decision_notes); the config file is a release artifact, so they are part of the release identity
    decision_status: dict = field(default_factory=dict, compare=False)
    decision_notes: dict = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        if self.max_residual_base < 0:
            raise ValueError("maximum residual size must be non-negative")
        for key in ("pair_positions", "running_totals"):
            if getattr(self, key) not in ("recompute", "incremental", "check"):
                raise ValueError(f"oms.{key} must be recompute, incremental or check, got {getattr(self, key)!r}")
        if not isinstance(self.message_one_save, tuple) or set(self.message_one_save) - {"market", "venue"}:
            raise ValueError(f"oms.message_one_save must be a list of market and venue, got {self.message_one_save!r}")
        if self.max_residual_age_ns < 0:
            raise ValueError("maximum residual age must be non-negative")
        if self.unwind_price_slippage_bps < 0:
            raise ValueError("unwind price slippage must be non-negative")
        if self.max_unwind_attempts < 0:
            raise ValueError("maximum unwind attempts must be non-negative")
        if self.max_one_sided_notional < 0:
            raise ValueError("maximum one-sided notional must be non-negative")
        if len(set(self.hedge_venue_priority)) != len(self.hedge_venue_priority):
            raise ValueError("hedge venue priority must contain unique venues")
        if any(cap < 0 for _, cap in self.max_residual_base_by_venue):
            raise ValueError("a venue's maximum residual size must be non-negative")


@dataclass(frozen=True)
class ReleasePolicy:
    """EMS01: what is re-checked when a queued request is released. A risk-reducing request is exempt from the price and age checks (it closes exposure).
    max_queue_age_ns is DECISION_PENDING_CALIBRATION: None means no age limit (no value is invented)."""
    max_queue_age_ns: int | None = None
    check_price: bool = True
    calibration_label: str = "DECISION_PENDING_CALIBRATION"


class RateLimitPolicy(StrEnum):
    REJECT = "REJECT"
    QUEUE = "QUEUE"
    DELAY = "DELAY"


class ThrottleAction(StrEnum):
    ALLOW = "ALLOW"
    REJECT = "REJECT"
    QUEUE = "QUEUE"
    DELAY = "DELAY"
    RELEASED = "RELEASED"
    IN_FLIGHT = "IN_FLIGHT"
    DELIVERED = "DELIVERED"
    EXPIRED = "EXPIRED"          # EMS01: a queued request found, at release, to be no longer worth sending; it was not sent


# Routing outcomes where the OMS has no venue answer yet and must wait.
DEFERRED_ACTIONS = frozenset({
    ThrottleAction.QUEUE, ThrottleAction.DELAY, ThrottleAction.IN_FLIGHT,
})


class ExecutionEventType(StrEnum):
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    REPLACED = "REPLACED"
    TIMED_OUT = "TIMED_OUT"
    # Recorded by the OMS itself (source INTERNAL) when it dispatches, not by a venue.
    SENT = "SENT"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    AMEND_REQUESTED = "AMEND_REQUESTED"    # owner 12 Nov: recorded by the OMS itself when it asks the venue to amend (replace) a resting order
    AMEND_ACCEPTED = "AMEND_ACCEPTED"      # a venue's gateway accepted the amend request: NOT a confirmation (the new price is not in the book until the venue says REPLACED / the new order is live)


class OrderUpdateSource(StrEnum):
    ADAPTER_CALLBACK = "ADAPTER_CALLBACK"
    PRIVATE_STREAM = "PRIVATE_STREAM"
    REST_QUERY = "REST_QUERY"
    TIMER = "TIMER"
    INTERNAL = "INTERNAL"


@dataclass(frozen=True, slots=True)
class CanonicalOrderRequest:
    """Immutable submit/cancel/replace contract shared by all execution modes."""

    schema_version: str
    request_id: str
    idempotency_key: str
    action: OrderAction
    order_id: str
    target_order_id: str | None
    parent_opportunity_id: str
    parent_order_id: str
    instrument_id: str
    venue: str
    side: Side
    price: Decimal | None
    quantity: Decimal
    order_type: OrderType
    time_in_force: TimeInForce
    post_only: bool
    reduce_only: bool
    created_ts_ns: int
    purpose: str = ""          # SOR AND DESK ORDER (owner 5 Dec) part 1: the parent order's purpose (ems.intent.PURPOSES); "" on every request today, and then not in to_dict
    strategy_id: str = ""      # plan gap row 3 (owner 10 Dec, "Yes, build them"; switch oms.order_identity, OFF): the strategy that owns the order; "" = not in to_dict (the record as before)
    risk_class: str = ""       # the same switch: increasing, reducing or emergency (ORDER_RISK_CLASSES); "" = not in to_dict

    @classmethod
    def create(
        cls,
        *,
        action: OrderAction,
        order_id: str,
        parent_opportunity_id: str,
        parent_order_id: str = "",
        instrument_id: str,
        venue: str,
        side: Side,
        price: Decimal | None,
        quantity: Decimal,
        order_type: OrderType = OrderType.LIMIT,
        time_in_force: TimeInForce = TimeInForce.GTC,
        post_only: bool = False,
        reduce_only: bool = False,
        created_ts_ns: int,
        target_order_id: str | None = None,
        idempotency_key: str | None = None,
        purpose: str = "",
        strategy_id: str = "",
        risk_class: str = "",
    ) -> "CanonicalOrderRequest":
        request_id = stable_id(
            "order-request", action, order_id, target_order_id or "", created_ts_ns
        )
        return cls(
            schema_version=ORDER_API_SCHEMA_VERSION,
            request_id=request_id,
            idempotency_key=idempotency_key or request_id,
            action=action,
            order_id=order_id,
            target_order_id=target_order_id,
            parent_opportunity_id=parent_opportunity_id,
            parent_order_id=parent_order_id,
            instrument_id=instrument_id,
            venue=venue,
            side=side,
            price=price,
            quantity=quantity,
            order_type=order_type,
            time_in_force=time_in_force,
            post_only=post_only,
            reduce_only=reduce_only,
            created_ts_ns=created_ts_ns,
            purpose=purpose,
            strategy_id=strategy_id,
            risk_class=risk_class,
        )

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        for key in ("purpose", "strategy_id", "risk_class"):
            if not row[key]:
                del row[key]                  # owner 5 Dec part 1 / plan gap row 3 (10 Dec): an empty label = the record as before
        for key, value in tuple(row.items()):
            if isinstance(value, (Decimal, StrEnum)):
                row[key] = str(value)
        return row


@dataclass(frozen=True, slots=True)
class ExecutionCallback:
    schema_version: str
    callback_id: str
    request_id: str
    order_id: str
    parent_opportunity_id: str
    parent_order_id: str
    venue: str
    instrument_id: str
    event_type: ExecutionEventType
    event_ts_ns: int
    cumulative_filled_quantity: Decimal = Decimal("0")
    last_fill_quantity: Decimal = Decimal("0")
    average_price: Decimal = Decimal("0")
    reason: str = ""
    native: dict[str, Any] | None = None
    # MAKER (a resting order filled later) / TAKER (filled on arrival) / "" unknown.
    liquidity: str = ""

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        for key, value in tuple(row.items()):
            if isinstance(value, (Decimal, StrEnum)):
                row[key] = str(value)
        return row


@dataclass(frozen=True, slots=True)
class CanonicalOrderUpdate:
    """Source-neutral order state input consumed by the OMS reducer."""

    update_id: str
    source: OrderUpdateSource
    parent_order_id: str
    order_id: str
    venue: str
    instrument_id: str
    state: ExecutionEventType
    event_ts_ns: int
    observed_ts_ns: int
    sequence: int = 0
    cumulative_filled_quantity: Decimal = Decimal("0")
    average_price: Decimal = Decimal("0")
    fee: Decimal = Decimal("0")
    reason: str = ""
    venue_order_id: str = ""
    liquidity: str = ""

    def to_dict(self) -> dict[str, Any]:
        row = asdict(self)
        for key, value in tuple(row.items()):
            if isinstance(value, (Decimal, StrEnum)):
                row[key] = str(value)
        return row

    @classmethod
    def from_callback(
        cls, callback: ExecutionCallback, observed_ts_ns: int
    ) -> "CanonicalOrderUpdate":
        return cls(
            update_id=callback.callback_id,
            source=OrderUpdateSource.ADAPTER_CALLBACK,
            parent_order_id=callback.parent_order_id,
            order_id=callback.order_id,
            venue=callback.venue,
            instrument_id=callback.instrument_id,
            state=callback.event_type,
            event_ts_ns=callback.event_ts_ns,
            observed_ts_ns=observed_ts_ns,
            cumulative_filled_quantity=callback.cumulative_filled_quantity,
            average_price=callback.average_price,
            reason=callback.reason,
            liquidity=callback.liquidity,
        )


@dataclass(frozen=True, slots=True)
class RoutingInstruction:
    """Strategy-owned routing constraints, including an optional venue override."""

    strategy_id: str
    eligible_venues: tuple[str, ...]
    instrument_id: str
    side: Side
    order_type: OrderType
    price: Decimal | None
    quantity: Decimal
    route_priority: tuple[str, ...]
    maker_taker_intent: MakerTakerIntent
    time_in_force: TimeInForce
    post_only: bool
    reduce_only: bool
    parent_opportunity_id: str
    parent_order_id: str
    order_id: str
    created_ts_ns: int
    route_override: str | None = None
    idempotency_key: str = ""
    risk_reducing: bool = False
    purpose: str = ""                     # SOR AND DESK ORDER (owner 5 Dec) part 1: the parent order's purpose, copied onto the request (it sets the rate tier); "" today
    risk_class: str = ""                  # plan gap row 3 (owner 10 Dec; oms.order_identity, OFF): set = the request carries it AND strategy_id; "" = neither (the request as before)


@dataclass(slots=True)
class VenueRouteStatus:
    account_enabled: bool = True
    venue_enabled: bool = True
    rate_limit_capacity: int = 1_000
    rate_limit_used: int = 0
    rate_limit_window_ns: int = 1_000_000_000
    rate_limit_window_start_ns: int = 0
    rate_limit_policy: RateLimitPolicy = RateLimitPolicy.REJECT
    throttle_delay_ns: int = 0
    max_throttle_queue: int = 1_000
    _rate_limit_window_initialized: bool = field(
        default=False, init=False, repr=False
    )
    supported_order_types: frozenset[OrderType] = field(
        default_factory=lambda: frozenset((OrderType.LIMIT, OrderType.MARKET))
    )
    supports_post_only: bool = True
    supports_reduce_only: bool = True
    # From crypto_stat_arb.capabilities (venue ∩ adapter); defaults allow everything.
    supported_time_in_force: frozenset[TimeInForce] = field(
        default_factory=lambda: frozenset(TimeInForce)
    )
    supports_replace: bool = True
    allow_risk_reducing_when_disabled: bool = True
    allow_risk_reducing_rate_limit_override: bool = True

    @property
    def rate_limit_headroom(self) -> int:
        return max(0, self.rate_limit_capacity - self.rate_limit_used)

    def __post_init__(self) -> None:
        if self.rate_limit_capacity < 0 or self.rate_limit_used < 0:
            raise ValueError("rate-limit capacity and usage must be non-negative")
        if self.rate_limit_window_ns <= 0:
            raise ValueError("rate-limit window must be positive")
        if self.throttle_delay_ns < 0 or self.max_throttle_queue < 0:
            raise ValueError("throttle delay and queue size must be non-negative")

    def refresh_window(self, now_ns: int) -> bool:
        if not self._rate_limit_window_initialized:
            self._rate_limit_window_initialized = True
            if self.rate_limit_window_start_ns == 0 and now_ns >= self.rate_limit_window_ns:
                self.rate_limit_window_start_ns = (
                    now_ns // self.rate_limit_window_ns
                ) * self.rate_limit_window_ns
            return False
        if now_ns < self.rate_limit_window_start_ns + self.rate_limit_window_ns:
            return False
        windows = (now_ns - self.rate_limit_window_start_ns) // self.rate_limit_window_ns
        self.rate_limit_window_start_ns += windows * self.rate_limit_window_ns
        self.rate_limit_used = 0
        return True

    @property
    def next_window_ts_ns(self) -> int:
        return self.rate_limit_window_start_ns + self.rate_limit_window_ns


@dataclass(frozen=True, slots=True)
class RouteCheck:
    venue: str
    eligible: bool
    rate_limit_capacity: int
    rate_limit_used: int
    rate_limit_headroom: int
    throttle_policy: RateLimitPolicy
    throttle_action: ThrottleAction
    limit_bound: bool
    release_ts_ns: int | None
    reasons: tuple[str, ...]
    control_overrides: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RoutingResult:
    route_id: str
    selected_venue: str | None
    override_applied: bool
    checks: tuple[RouteCheck, ...]
    request: CanonicalOrderRequest | None
    callbacks: tuple[ExecutionCallback, ...]
    throttle_action: ThrottleAction = ThrottleAction.ALLOW
    release_ts_ns: int | None = None


@dataclass(frozen=True, slots=True)
class PendingRoute:
    route_id: str
    request: CanonicalOrderRequest
    book: OrderBook
    checks: tuple[RouteCheck, ...]
    override_applied: bool
    throttle_action: ThrottleAction
    enqueued_ts_ns: int
    release_ts_ns: int
    queue_ordinal: int
    risk_reducing: bool = False


@dataclass(frozen=True, slots=True)
class ChildDispatchMeasurement:
    parent_order_id: str
    order_id: str
    venue: str
    leg_index: int
    dispatch_started_ts_ns: int
    dispatch_completed_ts_ns: int
    dispatch_duration_ns: int
    callback_count: int
    first_callback_observed_ts_ns: int | None
    last_callback_observed_ts_ns: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class OrderTimeoutPolicy:
    """Deadlines for venue reports (MR-08C unknown-state handling).

    A child with no terminal venue state ``report_timeout_ns`` after it was
    first seen non-terminal (and with no request or report still in flight)
    is queried at the venue every ``query_interval_ns``. It is never resent.
    After ``max_queries`` unanswered queries it is marked TIMED_OUT, the plan
    cannot close, and the kill switch is activated.
    """

    report_timeout_ns: int = 2_000_000_000
    query_interval_ns: int = 500_000_000
    max_queries: int = 3
    kill_on_unresolved: bool = True
    # Owner 13 Nov: a PostOnly maker order is watched from the moment it is SENT, not only from its ACK, so a submit that never gets an answer is queried and, unresolved, TIMED_OUT with the kill switch.
    # Off by default (the older profiles); ON in v1_9 and REQUIRED for any profile used with real orders (config.REAL_ORDER_REQUIRED).
    maker_ack_deadline: bool = False
    # Owner 23 Nov (cancel race): a cancel the venue REJECTS ("not open": a cancel that overtook its order) while the re-query then shows the order still resting is OWED. 0 (the default, every profile
    # today): nothing is re-sent, the old behaviour. N > 0: each cancel attempt after the first gets a fresh idempotency key (the router no longer replays the first cancel's cached reject), and the OMS
    # re-sends an owed cancel itself when a re-query finds the order resting, at most N times, then raises CANCEL_OWED_UNRESOLVED once. Kept below max_queries so the alarm comes before the timeout.
    cancel_owed_resends: int = 0
    # Restart fixes (owner 10 Dec, Step 2.4 findings 2 and 3; profile oms.restart_adopt_resting_orders / oms.restart_never_placed_after_s; absent = off in every profile, the old behaviour):
    # adopt: after the restart reconciliation a recovered post-only order the venue still holds keeps the resting life the first process gave it (from its original ack, else send time);
    # never_placed: a recovered order never acknowledged is queried no earlier than its send time plus this wait, and "unknown to venue" then settles its plan for the restart gate.
    restart_adopt_resting_orders: bool = False
    restart_never_placed_after_ns: int | None = None
    # 13 Dec (profile oms.stream_amended_fills, a list of venues; absent = off): a private-stream fill of an AMENDED quote that fits our own record is booked and hedged first and the venue asked after.
    # BYBIT only: the one venue seen to keep the order's first client id across an amend (testnet, 24 and 25 Nov). Binance and OKX are UNVERIFIED and refused.
    stream_amended_fills: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.stream_amended_fills, tuple) or set(self.stream_amended_fills) - {"BYBIT"}:
            raise ValueError(f"oms.stream_amended_fills must be a list of venues, BYBIT only (how another venue reports an amended order is UNVERIFIED), got {self.stream_amended_fills!r}")
        if self.restart_never_placed_after_ns is not None and self.restart_never_placed_after_ns <= 0:
            raise ValueError("oms.restart_never_placed_after_s must be a number of seconds > 0 (absent = off)")
        if self.report_timeout_ns < 0 or self.query_interval_ns <= 0:
            raise ValueError("report timeout must be >= 0 and query interval > 0")
        if self.cancel_owed_resends < 0 or (self.cancel_owed_resends and self.cancel_owed_resends >= self.max_queries):
            raise ValueError("cancel_owed_resends must be >= 0 and below max_queries (the owed-cancel alarm comes before the unresolved-order timeout)")
        if self.max_queries < 1:
            raise ValueError("at least one venue query is required")


@dataclass(frozen=True, slots=True)
class VenueOrderStatus:
    """Venue's answer to an order query; ``state=None`` means no such order."""

    order_id: str
    venue: str
    instrument_id: str
    state: ExecutionEventType | None
    cumulative_filled_quantity: Decimal = Decimal("0")
    average_price: Decimal = Decimal("0")
    reason: str = ""
    venue_ts_ns: int = 0
    venue_order_id: str = ""
    # 8 Dec (audit finding 1, unknown order state): the fills' maker / taker flag, as a venue's trade list gives it (Binance GET /fapi/v1/userTrades "maker"; the order query itself has none).
    # "" = the answer did not say. The simulator keeps the flag of the fill reports it produced, so a fill learned only through the query is booked at the liquidity it executed at.
    liquidity: str = ""
    # 13 Dec: an amended order on a real venue: the venue's own cumulative for its ONE order (the quantity above is net of what the order had filled before this replacement). None = not such an order.
    venue_cumulative: Decimal | None = None


@dataclass(frozen=True, slots=True)
class PendingDelivery:
    """A venue report travelling back to the OMS."""

    deliver_ts_ns: int
    ordinal: int
    route_id: str
    request: CanonicalOrderRequest
    callback: ExecutionCallback
    venue_ts_ns: int


class VenueExecutionAdapter(Protocol):
    def handle(
        self, request: CanonicalOrderRequest, book: OrderBook | None
    ) -> tuple[ExecutionCallback, ...]: ...


CallbackHandler = Callable[[ExecutionCallback], None]


class DeterministicVenueAdapter:
    """Backtest/paper adapter with deterministic L2 matching and order semantics.

    * Liquidity our own orders take is withheld from later orders until the
      venue's published book reflects it (the level shrinks or a new snapshot
      arrives), so one displayed quantity is never sold twice.
    * IOC remainders are cancelled explicitly with a CANCELLED report.
    * Resting GTC orders fill (at their limit) when the opposite touch later
      trades through them; queue-position fills from prints are not modelled
      here (the advanced SDK backtester has the queue model).
    * The latest venue state of every order is queryable, which the OMS uses
      when a report is lost.
    """

    def __init__(self, venue: str, *, consume_liquidity: bool = True) -> None:
        self.venue = venue
        self.consume_liquidity = consume_liquidity
        self.open_orders: dict[str, CanonicalOrderRequest] = {}
        self.terminal_orders: set[str] = set()
        self.order_status: dict[str, VenueOrderStatus] = {}
        # Step 2.4 (owner 10 Dec, a restart in a replay): what the venue's own account would show, kept as the venue's reports go out. Read only by account_snapshot (the simulated adapter); no
        # report, fill or state changes. executions: (order id, quantity, price, ts, number) for every increase of an order's cumulative fill; order_meta: order id -> (side, instrument).
        self.executions: list[tuple[str, Decimal, Decimal, int, int]] = []
        self.order_meta: dict[str, tuple[Side, str]] = {}
        self.consumption_events = 0
        self._fills: dict[str, tuple[Decimal, Decimal]] = {}
        self._consumed: dict[tuple[str, Side, Decimal], list[Decimal]] = {}
        self._book_marker: dict[str, tuple[int, int]] = {}
        # B-2 (impact audit, owner 29 Nov; a run switch, True = today's rule): a new snapshot or resync releases every withheld take at once. A historical snapshot never reflects a simulated take, so
        # False keeps the takes through it and applies the same rule as any other update (a vanished level drops its take; a published decrease is read as reflecting it).
        self.release_withheld_on_snapshot = True
        # Observation only (impact audit B-2 mechanics, 29 Nov): what the snapshot release did. Kept in memory, never written by the adapter, so no output changes.
        self.release_stats = {"marker_changes": 0, "releases": 0, "takes_released": 0, "qty_released": Decimal("0"), "walk_takes_on_released": 0, "qty_used_from_released": Decimal("0")}
        self._released: dict[tuple[str, Side, Decimal], Decimal] = {}
        # A2 option 2 (owner, 1 Dec; a run switch, "reflected" = today's rule, bit-identical): "provably_gone" releases a withheld take ONLY when the original orders are provably gone: a trade
        # THROUGH its price (release_traded_through), or its level shows zero while the same side still shows a deeper level (it emptied; it did not leave the captured window). A size drop, a trade
        # AT the price, a level leaving the window, a snapshot and a resync release nothing: a historical book never reflects a simulated take. What we may take = max(0, shown - our take); size
        # above the shown level adds on top. With the rule on, today's rule also runs on a copy of the takes and every taker walk records what it would have left (observe only, in memory).
        self.own_take_rule = "reflected"
        self.own_take_observe: list[dict] = []
        self.own_take_stats = {"released_emptied": 0, "released_traded_through": 0, "kept_through_marker_change": 0}
        self._consumed_today: dict[tuple[str, Side, Decimal], list[Decimal]] = {}
        self._book_marker_today: dict[str, tuple[int, int]] = {}
        self._take_version = 0                  # OWN-1: changes whenever the withheld takes may have changed (a take, a refresh, a release); a reader may cache withheld() on it
        # The A2 refresh gap (owner 2 Dec, "fix A2 gap"; a run switch, "on_read" = today, bit-identical): the withheld takes are re-checked only when a walk or an availability read happens, so what a
        # take becomes depends on WHEN the next walk happens. "on_book_event": the shared feeder calls refresh_on_book on every book event, on the book the adapter walks. refresh_stats: the cost.
        self.own_take_refresh = "on_read"
        self.refresh_stats = {"calls": 0, "seconds": 0.0}
        # OWN-1 fix A (owner 6 Dec, "Yes, build fix A"; a run switch, "always" = today, bit-identical): the stored marker is keyed by instrument only, and under hedge_arrival_book truth every walk
        # stores the marker of a throwaway truth copy (1, 0), so withheld() on the session's own book released every take in its copy (29 Oct: all 122,987 reads). "same_book": withheld() applies
        # the marker test only on the book object the stored marker came from (_marker_book, written by _refresh); on any other book the level tests decide alone. Never read by a walk.
        self.own_take_query_marker = "always"
        self._marker_book: dict[str, Any] = {}
    @staticmethod
    def _callback(
        request: CanonicalOrderRequest,
        event_type: ExecutionEventType,
        *,
        filled: Decimal = Decimal("0"),
        last_fill: Decimal = Decimal("0"),
        average_price: Decimal = Decimal("0"),
        reason: str = "",
        liquidity: str = "",
    ) -> ExecutionCallback:
        return ExecutionCallback(
            schema_version=ORDER_API_SCHEMA_VERSION,
            callback_id=stable_id(
                "execution-callback", request.request_id, event_type, filled, reason
            ),
            request_id=request.request_id,
            order_id=request.order_id,
            parent_opportunity_id=request.parent_opportunity_id,
            parent_order_id=request.parent_order_id,
            venue=request.venue,
            instrument_id=request.instrument_id,
            event_type=event_type,
            event_ts_ns=request.created_ts_ns,
            cumulative_filled_quantity=filled,
            last_fill_quantity=last_fill,
            average_price=average_price,
            reason=reason,
            liquidity=liquidity,
            native={"adapter": "deterministic-venue-adapter-v2"},
        )

    def _remember(self, callbacks: tuple[ExecutionCallback, ...]) -> None:
        for callback in callbacks:
            if callback.event_type == ExecutionEventType.REPLACED:
                continue
            previous = self.order_status.get(callback.order_id)
            if (
                callback.event_type == ExecutionEventType.REJECTED
                and previous is not None and previous.state is not None
                and previous.state != ExecutionEventType.REJECTED
            ):
                # A rejected cancel does not change the target order's state.
                continue
            before = previous.cumulative_filled_quantity if previous is not None else Decimal("0")
            if callback.cumulative_filled_quantity > before:                     # Step 2.4: one execution per increase (its price from the two averages)
                qty = callback.cumulative_filled_quantity - before
                paid = callback.cumulative_filled_quantity * callback.average_price - before * (previous.average_price if previous is not None else Decimal("0"))
                self.executions.append((callback.order_id, qty, paid / qty, callback.event_ts_ns, len(self.executions) + 1))
            self.order_status[callback.order_id] = VenueOrderStatus(
                order_id=callback.order_id, venue=callback.venue,
                instrument_id=callback.instrument_id, state=callback.event_type,
                cumulative_filled_quantity=callback.cumulative_filled_quantity,
                average_price=callback.average_price, reason=callback.reason,
                venue_ts_ns=callback.event_ts_ns,
                liquidity=callback.liquidity or (previous.liquidity if previous is not None else ""),
            )

    def query_order(self, order_id: str) -> VenueOrderStatus:
        return self.order_status.get(order_id) or VenueOrderStatus(
            order_id=order_id, venue=self.venue, instrument_id="", state=None,
            reason="order unknown to venue",
        )

    def handle(
        self, request: CanonicalOrderRequest, book: OrderBook | None
    ) -> tuple[ExecutionCallback, ...]:
        if request.action == OrderAction.CANCEL:
            callbacks = self._cancel(request)
            target = request.target_order_id or request.order_id
            if callbacks and callbacks[0].event_type == ExecutionEventType.REJECTED and target not in self.order_status:
                return callbacks          # 2i item 3 (owner 17 Nov): a rejected cancel of an order this venue never had is not that order's state: a later query says "unknown to venue", not REJECTED
        elif request.action == OrderAction.REPLACE:
            target = request.target_order_id or ""
            if target not in self.open_orders:
                callbacks = (self._callback(
                    request, ExecutionEventType.REJECTED,
                    reason="replace target is not open",
                ),)
            else:
                # 2i item 1b (owner 17 Nov): an amend IN PLACE. The new order is judged first; a refused one leaves the old order open and unchanged (until 17 Nov the old order was
                # deleted first, so a refused replacement left nothing resting while REPLACED had been reported).
                placed = self._submit(request, book)
                if placed and placed[0].event_type == ExecutionEventType.REJECTED:
                    callbacks = tuple(replace(c, reason=f"amend rejected, order unchanged: {c.reason}") for c in placed)
                else:
                    del self.open_orders[target]
                    self.terminal_orders.add(target)
                    self._fills.pop(target, None)
                    callbacks = (self._callback(request, ExecutionEventType.REPLACED), *placed)
        else:
            callbacks = self._submit(request, book)
        self._remember(callbacks)
        return callbacks

    def _cancel(
        self, request: CanonicalOrderRequest
    ) -> tuple[ExecutionCallback, ...]:
        target = request.target_order_id or request.order_id
        if target not in self.open_orders:
            return (self._callback(
                request, ExecutionEventType.REJECTED,
                reason="cancel target is not open",
            ),)
        del self.open_orders[target]
        self.terminal_orders.add(target)
        filled, notional = self._fills.pop(target, (Decimal("0"), Decimal("0")))
        return (self._callback(
            request, ExecutionEventType.CANCELLED, filled=filled,
            average_price=(notional / filled if filled else Decimal("0")),
        ),)

    def withheld(self, book: OrderBook, side: Side) -> dict[Decimal, Decimal]:
        """OWN-1 (owner 2 Dec): {price: quantity} of our own takes the NEXT walk on `book` would withhold on `side` (a buy takes asks, a sell takes bids), prices in the frame the takes are kept in
        (the raw frame under Level 3, A1). PURE: the adapter's refresh rule (own_take_release) runs on a COPY of the takes and markers against `book`; the adapter's state, counters and timing are never
        changed, so a decision that reads it sees what a walk would see now and the execution is unchanged. Empty with consume_liquidity off."""
        if not self.consume_liquidity or not self._consumed:
            return {}
        consumed = {k: list(v) for k, v in self._consumed.items() if k[0] == book.instrument_id}
        if not consumed:
            return {}
        markers = dict(self._book_marker)
        if self.own_take_query_marker == "same_book" and self._marker_book.get(book.instrument_id) is not book:
            markers[book.instrument_id] = (book.stats.snapshots, book.stats.resyncs)    # fix A: another book's snapshot count says nothing about this one; the level tests decide
        if self.own_take_rule == "provably_gone":
            self._refresh_provably_gone(book, consumed=consumed, markers=markers, count=False)
        else:
            self._refresh_reflected(book, consumed, markers, observe_only=True)
        return {k[2]: v[0] for k, v in consumed.items() if k[1] == side and v[0] > 0}

    def refresh_on_book(self, book: OrderBook) -> None:
        """The A2 refresh gap (own_take_refresh "on_book_event"): re-check the withheld takes on `book` now, after a book event, by the same rule a walk applies (own_take_release). No effect under
        "on_read" (today), with consume_liquidity off, or with no take on this instrument. Counted and timed in refresh_stats."""
        if self.own_take_refresh != "on_book_event" or not self.consume_liquidity or not any(k[0] == book.instrument_id for k in self._consumed):
            return
        t0 = time.perf_counter()
        self._refresh(book)
        self.refresh_stats["calls"] += 1
        self.refresh_stats["seconds"] += time.perf_counter() - t0

    def _refresh(self, book: OrderBook) -> None:
        """Release withheld liquidity only as the venue's book reflects it (today's rule), or only when the original orders are provably gone (own_take_rule "provably_gone", A2 option 2)."""
        self._take_version += 1
        self._marker_book[book.instrument_id] = book                                    # fix A: the book the stored marker comes from (read only by withheld under "same_book")
        if self.own_take_rule == "provably_gone":
            self._refresh_reflected(book, self._consumed_today, self._book_marker_today, observe_only=True)
            self._refresh_provably_gone(book)
            return
        self._refresh_reflected(book, self._consumed, self._book_marker)

    def _refresh_reflected(self, book: OrderBook, consumed: dict, markers: dict, observe_only: bool = False) -> None:
        """Today's rule on `consumed`: a snapshot or resync releases every take (unless release_withheld_on_snapshot is off); a vanished level drops its take; a published decrease is read as
        reflecting ours; an increase is new size on top. `observe_only`: the copy today's rule keeps under option 2 (no release counters)."""
        marker = (book.stats.snapshots, book.stats.resyncs)
        keys = [key for key in consumed if key[0] == book.instrument_id]
        if markers.get(book.instrument_id) != marker:
            markers[book.instrument_id] = marker
            if not observe_only:
                self.release_stats["marker_changes"] += 1
            if self.release_withheld_on_snapshot:
                if keys and not observe_only:
                    self.release_stats["releases"] += 1
                for key in keys:
                    if not observe_only:
                        self.release_stats["takes_released"] += 1
                        self.release_stats["qty_released"] += consumed[key][0]
                        self._released[key] = self._released.get(key, Decimal("0")) + consumed[key][0]
                    del consumed[key]
                return
        for key in keys:
            taken, published = consumed[key]
            levels = book.asks if key[1] == Side.BUY else book.bids
            current = levels.get(key[2], Decimal("0"))
            if current <= 0:
                del consumed[key]
                continue
            if current < published:
                taken -= published - current
                if taken <= 0:
                    del consumed[key]
                    continue
            consumed[key] = [taken, current]

    def _refresh_provably_gone(self, book: OrderBook, consumed: dict | None = None, markers: dict | None = None, count: bool = True) -> None:
        """A2 option 2: a take leaves only when its level shows zero while a deeper level on the same side is still shown (the level emptied). A trade through the price is the other release
        (release_traded_through). Nothing else releases: a snapshot or resync (counted only), a size drop, a level that left the captured window. `consumed` / `markers` / `count`: OWN-1's copy
        (withheld), with no counter."""
        consumed = self._consumed if consumed is None else consumed
        markers = self._book_marker if markers is None else markers
        marker = (book.stats.snapshots, book.stats.resyncs)
        if markers.get(book.instrument_id) != marker:
            markers[book.instrument_id] = marker
            if count:
                self.release_stats["marker_changes"] += 1
                if any(key[0] == book.instrument_id for key in consumed):
                    self.own_take_stats["kept_through_marker_change"] += 1
        for key in [k for k in consumed if k[0] == book.instrument_id]:
            levels = book.asks if key[1] == Side.BUY else book.bids
            if levels.get(key[2], Decimal("0")) > 0:
                continue
            deeper = any(p > key[2] for p in levels) if key[1] == Side.BUY else any(p < key[2] for p in levels)
            if deeper:
                del consumed[key]
                if count:
                    self.own_take_stats["released_emptied"] += 1

    def release_traded_through(self, price: Decimal, aggressor: Side, instrument_id: str | None = None) -> int:
        """A2 option 2: a print at `price` whose aggressor is `aggressor` traded THROUGH every level of the side it hit that is better than `price`: a sell print below a bid we took from, a buy
        print above an ask we took from. Those takes are released (their original orders are provably gone). A print AT the price releases nothing. No effect under today's rule."""
        if self.own_take_rule != "provably_gone":
            return 0
        released = 0
        for key in list(self._consumed):
            if key[1] != aggressor or (instrument_id is not None and key[0] != instrument_id):
                continue
            if (aggressor == Side.SELL and key[2] > price) or (aggressor == Side.BUY and key[2] < price):
                del self._consumed[key]
                released += 1
        self.own_take_stats["released_traded_through"] += released
        self._take_version += 1
        return released

    def available(self, book: OrderBook, side: Side, price: Decimal) -> Decimal:
        """Displayed quantity at ``price`` minus our own unreflected takes."""
        if self.consume_liquidity:
            self._refresh(book)
        levels = book.asks if side == Side.BUY else book.bids
        used = self._consumed.get((book.instrument_id, side, price))
        return max(Decimal("0"), levels.get(price, Decimal("0")) - (
            used[0] if used and self.consume_liquidity else Decimal("0")
        ))

    def _walk(
        self, book: OrderBook, side: Side, quantity: Decimal, limit: Decimal, consumed: dict | None = None
    ) -> tuple[Decimal, Decimal, list[tuple[Decimal, Decimal]]]:
        """`consumed`: walk against another set of withheld takes, with no refresh (the observe-only copy today's rule keeps under option 2); None = ours, refreshed first."""
        if consumed is None:
            if self.consume_liquidity:
                self._refresh(book)
            consumed = self._consumed
        levels = book.asks if side == Side.BUY else book.bids
        prices = sorted(levels) if side == Side.BUY else sorted(levels, reverse=True)
        remaining = quantity
        filled = Decimal("0")
        notional = Decimal("0")
        takes: list[tuple[Decimal, Decimal]] = []
        for price in prices:
            if side == Side.BUY and price > limit:
                break
            if side == Side.SELL and price < limit:
                break
            used = consumed.get((book.instrument_id, side, price))
            available = levels[price] - (
                used[0] if used and self.consume_liquidity else Decimal("0")
            )
            if available <= 0:
                continue
            take = min(remaining, available)
            takes.append((price, take))
            filled += take
            notional += take * price
            remaining -= take
            if remaining == 0:
                break
        return filled, (notional / filled if filled else Decimal("0")), takes

    def _consume(
        self, book: OrderBook, side: Side, takes: list[tuple[Decimal, Decimal]]
    ) -> None:
        if not self.consume_liquidity or not takes:
            return
        levels = book.asks if side == Side.BUY else book.bids
        for price, take in takes:
            key = (book.instrument_id, side, price)
            back = self._released.get(key)
            if back:                                                  # observation only: this executed take used size a snapshot had released (B-2)
                used_back = min(take, back)
                self.release_stats["walk_takes_on_released"] += 1
                self.release_stats["qty_used_from_released"] += used_back
                self._released[key] = back - used_back
            used = self._consumed.get(key)
            self._consumed[key] = [
                (used[0] if used else Decimal("0")) + take,
                levels.get(price, Decimal("0")),
            ]
            if self.own_take_rule == "provably_gone":                    # observe only: today's rule keeps its own copy of every take
                shadow = self._consumed_today.get(key)
                self._consumed_today[key] = [(shadow[0] if shadow else Decimal("0")) + take, levels.get(price, Decimal("0"))]
        self.consumption_events += 1
        self._take_version += 1

    def _submit(
        self, request: CanonicalOrderRequest, book: OrderBook | None
    ) -> tuple[ExecutionCallback, ...]:
        if book is None or not book.is_tradable:
            return (self._callback(
                request, ExecutionEventType.REJECTED, reason="book is not tradable"
            ),)
        limit = request.price
        if request.order_type == OrderType.MARKET:
            limit = Decimal("Infinity") if request.side == Side.BUY else Decimal("0")
        if request.post_only and request.price is not None:
            crosses = (
                request.side == Side.BUY and request.price >= book.best_ask
            ) or (
                request.side == Side.SELL and request.price <= book.best_bid
            )
            if crosses:
                return (self._callback(
                    request, ExecutionEventType.REJECTED,
                    reason="post-only order would take liquidity",
                ),)
        filled, average_price, takes = self._walk(
            book, request.side, request.quantity, limit
        )
        if self.own_take_rule == "provably_gone" and self.consume_liquidity:      # observe only (A2 option 2): what today's rule would have left this walk
            today, today_avg, _ = self._walk(book, request.side, request.quantity, limit, consumed=self._consumed_today)
            self.own_take_observe.append({"order_id": request.order_id, "ts_ns": request.created_ts_ns, "instrument_id": request.instrument_id, "side": request.side.value,
                                          "requested": request.quantity, "filled": filled, "average_price": average_price, "filled_today_rule": today, "average_price_today_rule": today_avg})
        if request.time_in_force == TimeInForce.FOK and filled < request.quantity:
            return (self._callback(
                request, ExecutionEventType.REJECTED,
                reason="fill-or-kill quantity unavailable",
            ),)
        self._consume(book, request.side, takes)
        acknowledged = self._callback(request, ExecutionEventType.ACKNOWLEDGED)
        if filled == request.quantity:
            self.terminal_orders.add(request.order_id)
            return (acknowledged, self._callback(
                request,
                ExecutionEventType.FILLED,
                filled=filled,
                last_fill=filled,
                average_price=average_price,
                liquidity="TAKER",
            ))
        if filled > 0:
            if request.time_in_force == TimeInForce.GTC:
                self.open_orders[request.order_id] = request
                self._fills[request.order_id] = (filled, filled * average_price)
                return (acknowledged, self._callback(
                    request, ExecutionEventType.PARTIAL, filled=filled,
                    last_fill=filled, average_price=average_price,
                    reason="remaining quantity resting", liquidity="TAKER",
                ))
            self.terminal_orders.add(request.order_id)
            return (
                acknowledged,
                self._callback(
                    request, ExecutionEventType.PARTIAL, filled=filled,
                    last_fill=filled, average_price=average_price,
                    reason="remaining quantity cancelled by IOC", liquidity="TAKER",
                ),
                self._callback(
                    request, ExecutionEventType.CANCELLED, filled=filled,
                    average_price=average_price,
                    reason="IOC remainder cancelled",
                ),
            )
        if request.time_in_force == TimeInForce.GTC:
            self.open_orders[request.order_id] = request
            return (acknowledged,)
        self.terminal_orders.add(request.order_id)
        return (self._callback(
            request, ExecutionEventType.REJECTED, reason="no executable liquidity"
        ),)

    def on_book_update(
        self, book: OrderBook
    ) -> tuple[tuple[CanonicalOrderRequest, ExecutionCallback], ...]:
        """Fill resting orders the published book now trades through."""
        if not book.is_tradable or not self.open_orders:
            return ()
        produced = []
        for order_id, request in sorted(self.open_orders.items()):
            if request.instrument_id != book.instrument_id or request.price is None:
                continue
            filled_before, notional_before = self._fills.get(
                order_id, (Decimal("0"), Decimal("0"))
            )
            remaining = request.quantity - filled_before
            crosses = (
                request.side == Side.BUY and book.best_ask <= request.price
            ) or (
                request.side == Side.SELL and book.best_bid >= request.price
            )
            if remaining <= 0 or not crosses:
                continue
            filled, _, takes = self._walk(book, request.side, remaining, request.price)
            if filled <= 0:
                continue
            self._consume(book, request.side, takes)
            cumulative = filled_before + filled
            notional = notional_before + filled * request.price
            if cumulative == request.quantity:
                event_type = ExecutionEventType.FILLED
                del self.open_orders[order_id]
                self._fills.pop(order_id, None)
                self.terminal_orders.add(order_id)
            else:
                event_type = ExecutionEventType.PARTIAL
                self._fills[order_id] = (cumulative, notional)
            callback = self._callback(
                request, event_type, filled=cumulative, last_fill=filled,
                average_price=notional / cumulative,
                reason="resting order traded through by book", liquidity="MAKER",
            )
            self._remember((callback,))
            produced.append((request, callback))
        return tuple(produced)


class StrategyDirectedRouter:
    """Validates and routes an explicit strategy-selected venue request."""

    def __init__(
        self,
        instruments: InstrumentMaster,
        adapters: dict[str, VenueExecutionAdapter] | None = None,
        callback_handler: CallbackHandler | None = None,
        route_status: dict[str, VenueRouteStatus] | None = None,
        *,
        latency_model: Any | None = None,
    ) -> None:
        self.instruments = instruments
        self.latency_model = latency_model
        self._deliveries: list[PendingDelivery] = []
        self._delivery_ordinal = 0
        self._last_delivery_ts: dict[str, int] = {}
        self.adapters = adapters or {}
        self.callback_handler = callback_handler
        self.route_status = route_status or {}
        self._results: dict[str, tuple[ExecutionCallback, ...]] = {}
        self._requests_by_idempotency: dict[str, CanonicalOrderRequest] = {}
        self._pending: list[PendingRoute] = []
        self._pending_by_idempotency: dict[str, PendingRoute] = {}
        self._queue_ordinal = 0
        self.trace: list[dict[str, Any]] = []
        # EMS02: per-scope venue limits (rate_limits.ScopedRateLimiter); None = per-venue budget only.
        self.scoped_limits: Any | None = None
        self._risk_reducing_requests: set[str] = set()      # request ids whose routing instruction was risk-reducing (see _request_tier)
        # EMS01: called for every queued SUBMIT at release time; returns why it is no longer worth sending (it is then expired, not sent), or None. The OMS installs it.
        self.release_revalidator: Callable[[PendingRoute, int], str | None] | None = None
        # Concurrency order of 12 Dec, C1 (operations.hedge_contention_record): called after every adapter call with {venue, action, order_id, tier, start_ns, end_ns, blocked_ns} on the
        # host's perf_counter. Record only; None (the default) = nothing is read or called.
        self.request_hook: Callable[[dict[str, Any]], None] | None = None
        self.gateway: dict[str, Any] | None = None          # 12 Dec C3 (oms.order_gateway): see start_gateway; None (the default) = every request is made on the caller's thread, as before

    def route_controlled(
        self,
        instruction: RoutingInstruction,
        books: dict[tuple[str, str], OrderBook],
    ) -> RoutingResult:
        if not instruction.eligible_venues:
            raise ValueError("strategy must provide at least one eligible venue")
        if len(set(instruction.eligible_venues)) != len(instruction.eligible_venues):
            raise ValueError("eligible venues must be unique")
        unknown_priority = set(instruction.route_priority) - set(instruction.eligible_venues)
        if unknown_priority:
            raise ValueError("route priority contains an ineligible venue")
        if (
            instruction.route_override is not None
            and instruction.route_override not in instruction.eligible_venues
        ):
            raise ValueError("route override must be an eligible venue")
        if (
            instruction.maker_taker_intent == MakerTakerIntent.MAKER
            and instruction.order_type != OrderType.LIMIT
        ):
            raise ValueError("maker intent requires a limit order")

        if (
            instruction.idempotency_key
            and instruction.idempotency_key in self._results
        ):
            cached_request = self._requests_by_idempotency[instruction.idempotency_key]
            cached_callbacks = self._results[instruction.idempotency_key]
            route_id = stable_id(
                "route", instruction.parent_opportunity_id, instruction.order_id,
                instruction.route_override or "", instruction.created_ts_ns,
            )
            self.trace.append({
                "record_type": "DUPLICATE_SUPPRESSED",
                "request_id": cached_request.request_id,
                "idempotency_key": instruction.idempotency_key,
                "ts_ns": instruction.created_ts_ns,
            })
            return RoutingResult(
                route_id, cached_request.venue,
                instruction.route_override is not None, (),
                cached_request, cached_callbacks,
            )
        if (
            instruction.idempotency_key
            and instruction.idempotency_key in self._pending_by_idempotency
        ):
            pending = self._pending_by_idempotency[instruction.idempotency_key]
            self.trace.append({
                "record_type": "DUPLICATE_SUPPRESSED",
                "request_id": pending.request.request_id,
                "idempotency_key": instruction.idempotency_key,
                "ts_ns": instruction.created_ts_ns,
                "pending_throttle_action": pending.throttle_action.value,
            })
            return RoutingResult(
                pending.route_id, pending.request.venue,
                pending.override_applied, pending.checks, pending.request, (),
                pending.throttle_action, pending.release_ts_ns,
            )

        ordered = list(instruction.route_priority)
        ordered.extend(x for x in instruction.eligible_venues if x not in ordered)
        if instruction.route_override is not None:
            ordered = [instruction.route_override]
        checks: list[RouteCheck] = []
        selected: str | None = None
        selected_action = ThrottleAction.REJECT
        release_ts_ns: int | None = None
        for venue in ordered:
            status = self.route_status.setdefault(venue, VenueRouteStatus())
            status.refresh_window(instruction.created_ts_ns)
            reasons = []
            control_overrides: list[str] = []
            disabled_override = (
                instruction.risk_reducing
                and status.allow_risk_reducing_when_disabled
            )
            if not status.account_enabled and not disabled_override:
                reasons.append("account_disabled")
            elif not status.account_enabled:
                control_overrides.append("account_disabled")
            if not status.venue_enabled and not disabled_override:
                reasons.append("venue_disabled")
            elif not status.venue_enabled:
                control_overrides.append("venue_disabled")
            if instruction.order_type not in status.supported_order_types:
                reasons.append("order_type_unsupported")
            if instruction.maker_taker_intent == MakerTakerIntent.MAKER:
                if not status.supports_post_only:
                    reasons.append("maker_intent_unsupported")
            if instruction.reduce_only and not status.supports_reduce_only:
                reasons.append("reduce_only_unsupported")
            try:
                self.instruments.get(
                    venue, instruction.instrument_id, instruction.created_ts_ns
                )
            except ValueError:
                reasons.append("instrument_unsupported")
            book = books.get((venue, instruction.instrument_id))
            if book is None:
                reasons.append("book_unavailable")
            elif not book.is_tradable:
                reasons.append("book_not_tradable")
            limit_bound = status.rate_limit_headroom < 1
            action = ThrottleAction.ALLOW
            candidate_release_ts: int | None = None
            rate_limit_overridden = False
            if limit_bound:
                if (
                    instruction.risk_reducing
                    and status.allow_risk_reducing_rate_limit_override
                ):
                    control_overrides.append("rate_limit_exhausted")
                    action = ThrottleAction.ALLOW
                    rate_limit_overridden = True
                else:
                    reasons.append("rate_limit_exhausted")
                if rate_limit_overridden:
                    pass
                elif status.rate_limit_capacity == 0:
                    action = ThrottleAction.REJECT
                    reasons.append("rate_limit_capacity_zero")
                elif status.rate_limit_policy == RateLimitPolicy.REJECT:
                    action = ThrottleAction.REJECT
                else:
                    queued_for_venue = sum(
                        item.request.venue == venue
                        and item.throttle_action != ThrottleAction.IN_FLIGHT
                        for item in self._pending
                    )
                    if queued_for_venue >= status.max_throttle_queue:
                        action = ThrottleAction.REJECT
                        reasons.append("throttle_queue_full")
                    else:
                        action = ThrottleAction(status.rate_limit_policy.value)
                        candidate_release_ts = status.next_window_ts_ns + (
                            status.throttle_delay_ns
                            if action == ThrottleAction.DELAY else 0
                        )
            scoped = self._scoped_check(
                venue, instruction.instrument_id, "SUBMIT",
                "RISK_REDUCING" if instruction.risk_reducing else "NEW_RISK", instruction.created_ts_ns,
            )
            if scoped is not None and not scoped.admitted:
                # No override: even a risk-reducing order cannot exceed a venue limit. Owner 12 Nov (the 2f finding): our own limiter never REFUSES a risk-reducing order (a hedge, an unwind, a flatten): it queues it with priority
                # until the window allows; a NEW quote that does not fit its share is refused and skipped (never queued, never retried by the router).
                limit_bound = True
                reasons.append("scoped_rate_limited")
                self.scoped_limits.note_throttle(scoped)
                if instruction.risk_reducing:
                    action = ThrottleAction.QUEUE
                    candidate_release_ts = max(candidate_release_ts or 0, scoped.next_free_ns)
                elif status.rate_limit_policy == RateLimitPolicy.REJECT or action == ThrottleAction.REJECT or not instruction.reduce_only:
                    action = ThrottleAction.REJECT
                    candidate_release_ts = None
                else:
                    action = ThrottleAction(status.rate_limit_policy.value)
                    candidate_release_ts = max(candidate_release_ts or 0, scoped.next_free_ns) + (
                        status.throttle_delay_ns if action == ThrottleAction.DELAY else 0)
                self.trace.append(self._scoped_record("SCOPED_RATE_LIMITED", scoped, instruction.created_ts_ns,
                                                      venue=venue, order_id=instruction.order_id))
            non_rate_reasons = [
                reason for reason in reasons
                if reason not in {"rate_limit_exhausted", "scoped_rate_limited"}
            ]
            if non_rate_reasons and action in {
                ThrottleAction.QUEUE, ThrottleAction.DELAY
            }:
                action = ThrottleAction.REJECT
                candidate_release_ts = None
            can_select = (
                not non_rate_reasons
                and action in {
                    ThrottleAction.ALLOW, ThrottleAction.QUEUE, ThrottleAction.DELAY
                }
            )
            check = RouteCheck(
                venue=venue,
                eligible=can_select,
                rate_limit_capacity=status.rate_limit_capacity,
                rate_limit_used=status.rate_limit_used,
                rate_limit_headroom=status.rate_limit_headroom,
                throttle_policy=status.rate_limit_policy,
                throttle_action=action,
                limit_bound=limit_bound,
                release_ts_ns=candidate_release_ts,
                reasons=tuple(reasons),
                control_overrides=tuple(control_overrides),
            )
            checks.append(check)
            if can_select:
                selected = venue
                selected_action = action
                release_ts_ns = candidate_release_ts
                break

        route_id = stable_id(
            "route",
            instruction.parent_opportunity_id,
            instruction.order_id,
            instruction.route_override or "",
            instruction.created_ts_ns,
        )
        decision = {
            "record_type": "ROUTE_DECISION",
            "ts_ns": instruction.created_ts_ns,
            "route_id": route_id,
            "strategy_id": instruction.strategy_id,
            "parent_opportunity_id": instruction.parent_opportunity_id,
            "parent_order_id": instruction.parent_order_id,
            "order_id": instruction.order_id,
            "instrument_id": instruction.instrument_id,
            "eligible_venues": list(instruction.eligible_venues),
            "route_priority": list(instruction.route_priority),
            "route_override": instruction.route_override,
            "selected_venue": selected,
            "throttle_action": selected_action.value,
            "release_ts_ns": release_ts_ns,
            "maker_taker_intent": instruction.maker_taker_intent.value,
            "risk_reducing": instruction.risk_reducing,
            "checks": [check.to_dict() for check in checks],
        }
        self.trace.append(decision)
        for check in checks:
            if check.limit_bound:
                self.trace.append({
                    "record_type": "RATE_LIMIT_ACTION",
                    "ts_ns": instruction.created_ts_ns,
                    "route_id": route_id,
                    "venue": check.venue,
                    "selected": check.venue == selected,
                    "policy": check.throttle_policy.value,
                    "action": check.throttle_action.value,
                    "rate_limit_capacity": check.rate_limit_capacity,
                    "rate_limit_used": check.rate_limit_used,
                    "rate_limit_headroom": check.rate_limit_headroom,
                    "release_ts_ns": check.release_ts_ns,
                    "reasons": list(check.reasons),
                })
        if selected is None:
            return RoutingResult(
                route_id, None, False, tuple(checks), None, (),
                ThrottleAction.REJECT, None,
            )

        status = self.route_status[selected]
        post_only = instruction.post_only
        if instruction.maker_taker_intent == MakerTakerIntent.MAKER:
            post_only = True
        elif instruction.maker_taker_intent == MakerTakerIntent.TAKER:
            post_only = False
        request = CanonicalOrderRequest.create(
            action=OrderAction.SUBMIT,
            order_id=instruction.order_id,
            parent_opportunity_id=instruction.parent_opportunity_id,
            parent_order_id=instruction.parent_order_id,
            instrument_id=instruction.instrument_id,
            venue=selected,
            side=instruction.side,
            price=instruction.price,
            quantity=instruction.quantity,
            order_type=instruction.order_type,
            time_in_force=instruction.time_in_force,
            post_only=post_only,
            reduce_only=instruction.reduce_only,
            created_ts_ns=instruction.created_ts_ns,
            idempotency_key=instruction.idempotency_key or stable_id(
                "route-submit", route_id, selected
            ),
            purpose=instruction.purpose,
            strategy_id=instruction.strategy_id if instruction.risk_class else "",
            risk_class=instruction.risk_class,
        )
        self._validate(request)
        if instruction.risk_reducing:
            self._risk_reducing_requests.add(request.request_id)
        if selected_action in {ThrottleAction.QUEUE, ThrottleAction.DELAY}:
            assert release_ts_ns is not None
            self._queue_ordinal += 1
            pending = PendingRoute(
                route_id=route_id, request=request,
                book=books[(selected, instruction.instrument_id)],
                checks=tuple(checks),
                override_applied=instruction.route_override is not None,
                throttle_action=selected_action,
                enqueued_ts_ns=instruction.created_ts_ns,
                release_ts_ns=release_ts_ns,
                queue_ordinal=self._queue_ordinal,
                risk_reducing=instruction.risk_reducing,
            )
            self._pending.append(pending)
            self._pending_by_idempotency[request.idempotency_key] = pending
            self.trace.append({
                "record_type": "THROTTLE_BOUND",
                "ts_ns": instruction.created_ts_ns,
                "route_id": route_id,
                "request_id": request.request_id,
                "venue": selected,
                "action": selected_action.value,
                "rate_limit_capacity": status.rate_limit_capacity,
                "rate_limit_used": status.rate_limit_used,
                "rate_limit_headroom": status.rate_limit_headroom,
                "release_ts_ns": release_ts_ns,
                "queue_depth": sum(
                    item.request.venue == selected for item in self._pending
                ),
            })
            return RoutingResult(
                route_id=route_id, selected_venue=selected,
                override_applied=instruction.route_override is not None,
                checks=tuple(checks), request=request, callbacks=(),
                throttle_action=selected_action, release_ts_ns=release_ts_ns,
            )
        status.rate_limit_used += 1
        self._scoped_charge(request, instruction.created_ts_ns)
        if self.latency_model is not None or self.gateway is not None:
            pending = self._send_in_flight(
                route_id, request, books[(selected, instruction.instrument_id)],
                tuple(checks), instruction.route_override is not None,
                instruction.created_ts_ns, "entry",
            )
            return RoutingResult(
                route_id=route_id, selected_venue=selected,
                override_applied=instruction.route_override is not None,
                checks=tuple(checks), request=request, callbacks=(),
                throttle_action=ThrottleAction.IN_FLIGHT,
                release_ts_ns=pending.release_ts_ns,
            )
        callbacks = self._execute(
            request, books[(selected, instruction.instrument_id)], deliver=True
        )
        return RoutingResult(
            route_id=route_id,
            selected_venue=selected,
            override_applied=instruction.route_override is not None,
            checks=tuple(checks),
            request=request,
            callbacks=callbacks,
            throttle_action=ThrottleAction.ALLOW,
        )

    def _send_in_flight(
        self, route_id: str, request: CanonicalOrderRequest,
        book: OrderBook | None, checks: tuple[RouteCheck, ...],
        override_applied: bool, send_ts_ns: int, stage: str,
    ) -> PendingRoute:
        if self.gateway is not None:
            return self._gateway_enqueue(route_id, request, book, checks, override_applied, send_ts_ns)
        latency_ns = self.latency_model.draw(request.venue, stage)
        processing = getattr(self.latency_model, "processing_ns", None)         # owner 12 Nov: decision + risk processing time, 0 unless the timing block sets it (the quote path and the hedge path both come through here)
        if processing is not None:
            latency_ns += processing(request, send_ts_ns) if getattr(self.latency_model, "host", None) is not None else processing(request)                                    # owner 9 Dec: the request picks the quote-path or the taker (ioc) value
        self._queue_ordinal += 1
        pending = PendingRoute(
            route_id=route_id, request=request, book=book, checks=checks,
            override_applied=override_applied,
            throttle_action=ThrottleAction.IN_FLIGHT,
            enqueued_ts_ns=send_ts_ns, release_ts_ns=send_ts_ns + latency_ns,
            queue_ordinal=self._queue_ordinal,
        )
        self._pending.append(pending)
        self._pending_by_idempotency[request.idempotency_key] = pending
        self.trace.append({
            "record_type": "ORDER_IN_FLIGHT",
            "ts_ns": send_ts_ns,
            "route_id": route_id,
            "request_id": request.request_id,
            "order_id": request.order_id,
            "action": request.action.value,
            "venue": request.venue,
            "latency_stage": stage,
            "latency_ns": latency_ns,
            "arrival_ts_ns": pending.release_ts_ns,
        })
        return pending

    def _arrive(self, pending: PendingRoute) -> None:
        """The venue matching engine receives the request at its arrival time."""
        request = pending.request
        arrival_ts = pending.release_ts_ns
        self.trace.append({
            "record_type": "ORDER_ARRIVED",
            "ts_ns": arrival_ts,
            "route_id": pending.route_id,
            "request_id": request.request_id,
            "order_id": request.order_id,
            "action": request.action.value,
            "venue": request.venue,
            "sent_ts_ns": pending.enqueued_ts_ns,
            "latency_ns": arrival_ts - pending.enqueued_ts_ns,
        })
        callbacks = self._execute(
            request, pending.book, deliver=False, venue_ts_ns=arrival_ts
        )
        self._schedule(pending.route_id, request, callbacks, arrival_ts)

    def _schedule(
        self, route_id: str, request: CanonicalOrderRequest,
        callbacks: tuple[ExecutionCallback, ...], venue_ts_ns: int,
        fixed_latency_ns: int | None = None,
    ) -> None:
        for callback in callbacks:
            latency_ns = 0
            if self.latency_model is not None:
                stage = (
                    "fill"
                    if callback.cumulative_filled_quantity > 0
                    or callback.event_type in {
                        ExecutionEventType.PARTIAL, ExecutionEventType.FILLED,
                    }
                    else "submit_reject" if callback.event_type == ExecutionEventType.REJECTED
                    else "cancel_report" if callback.event_type == ExecutionEventType.CANCELLED and request.action == OrderAction.CANCEL
                    else "submit_reject" if callback.event_type == ExecutionEventType.CANCELLED          # an IOC ended unfilled: the same report timeline as a reject notice (the backtester's `_ack_s`)
                    else "submit_ack"
                )
                latency_ns = 0 if fixed_latency_ns is not None else self.latency_model.draw(callback.venue, stage)
            deliver_ts = max(
                venue_ts_ns + latency_ns,
                self._last_delivery_ts.get(callback.order_id, 0),
            )
            self._last_delivery_ts[callback.order_id] = deliver_ts
            self._delivery_ordinal += 1
            self._deliveries.append(PendingDelivery(
                deliver_ts_ns=deliver_ts, ordinal=self._delivery_ordinal,
                route_id=route_id, request=request, callback=callback,
                venue_ts_ns=venue_ts_ns,
            ))

    def _deliver_due(self, now_ns: int) -> list[RoutingResult]:
        due = sorted(
            (item for item in self._deliveries if item.deliver_ts_ns <= now_ns),
            key=lambda item: (item.deliver_ts_ns, item.ordinal),
        )
        if not due:
            return []
        self._deliveries = [
            item for item in self._deliveries if item.deliver_ts_ns > now_ns
        ]
        results = []
        for item in due:
            self.trace.append({
                "record_type": "EXECUTION_CALLBACK_DELIVERED",
                "ts_ns": item.deliver_ts_ns,
                "venue_ts_ns": item.venue_ts_ns,
                "report_latency_ns": item.deliver_ts_ns - item.venue_ts_ns,
                "callback_id": item.callback.callback_id,
                "order_id": item.callback.order_id,
                "venue": item.callback.venue,
                "callback_type": item.callback.event_type.value,
            })
            if self.callback_handler is not None:
                self.callback_handler(item.callback)
            results.append(RoutingResult(
                route_id=item.route_id, selected_venue=item.request.venue,
                override_applied=False, checks=(), request=item.request,
                callbacks=(item.callback,),
                throttle_action=ThrottleAction.DELIVERED,
                release_ts_ns=item.deliver_ts_ns,
            ))
        return results

    def process_throttled(self, now_ns: int, *, hold_unsent: bool = False) -> tuple[RoutingResult, ...]:
        """Advance EMS time: release throttled requests in FIFO order, match
        in-flight requests on arrival, and deliver due venue reports. `hold_unsent` (23 Dec, F4a: the order journal is behind): an order not sent yet stays queued (a cancel is never queued here)."""
        released: list[RoutingResult] = []
        self._release_held(now_ns)
        current = self._pending
        self._pending = []
        for pending in sorted(
            current,
            key=lambda item: (item.release_ts_ns, 0 if self._request_tier(item.request) != "NEW_RISK" else 1, item.queue_ordinal, item.route_id),      # urgent requests (hedge, unwind, flatten, cancel) go first at the same release time
        ):
            if pending.release_ts_ns > now_ns:
                self._pending.append(pending)
                continue
            if pending.throttle_action == ThrottleAction.IN_FLIGHT:
                self._pending_by_idempotency.pop(pending.request.idempotency_key, None)
                self._arrive(pending)
                continue
            if hold_unsent:
                self._pending.append(pending)
                continue
            status = self.route_status[pending.request.venue]
            status.refresh_window(now_ns)
            if status.rate_limit_headroom < 1:
                next_release = status.next_window_ts_ns + (
                    status.throttle_delay_ns
                    if pending.throttle_action == ThrottleAction.DELAY else 0
                )
                rescheduled = replace(pending, release_ts_ns=next_release)
                self._pending.append(rescheduled)
                self._pending_by_idempotency[
                    pending.request.idempotency_key
                ] = rescheduled
                self.trace.append({
                    "record_type": "THROTTLE_RESCHEDULED",
                    "ts_ns": now_ns,
                    "route_id": pending.route_id,
                    "request_id": pending.request.request_id,
                    "venue": pending.request.venue,
                    "action": pending.throttle_action.value,
                    "release_ts_ns": next_release,
                    "rate_limit_used": status.rate_limit_used,
                    "rate_limit_headroom": status.rate_limit_headroom,
                })
                continue
            scoped = self._scoped_check(
                pending.request.venue, pending.request.instrument_id, "SUBMIT",
                self._request_tier(pending.request), now_ns,
            )
            if scoped is not None and not scoped.admitted:
                rescheduled = replace(pending, release_ts_ns=scoped.next_free_ns)
                self._pending.append(rescheduled)
                self._pending_by_idempotency[pending.request.idempotency_key] = rescheduled
                self.trace.append(self._scoped_record("SCOPED_RATE_LIMIT_RESCHEDULED", scoped, now_ns,
                                                      venue=pending.request.venue,
                                                      order_id=pending.request.order_id))
                continue
            if self.release_revalidator is not None and pending.request.action == OrderAction.SUBMIT:
                expired_why = self.release_revalidator(pending, now_ns)
                if expired_why is not None:
                    self._pending_by_idempotency.pop(pending.request.idempotency_key, None)
                    self.trace.append({"record_type": "THROTTLE_EXPIRED", "ts_ns": now_ns, "route_id": pending.route_id, "request_id": pending.request.request_id,
                                       "venue": pending.request.venue, "reason": expired_why, "enqueued_ts_ns": pending.enqueued_ts_ns,
                                       "queued_ns": now_ns - pending.enqueued_ts_ns})
                    req = pending.request
                    released.append(RoutingResult(
                        route_id=pending.route_id, selected_venue=req.venue, override_applied=pending.override_applied, checks=pending.checks, request=req,
                        callbacks=(ExecutionCallback(
                            schema_version="1.0.0", callback_id=f"expired-{req.request_id}", request_id=req.request_id, order_id=req.order_id,
                            parent_opportunity_id=req.parent_opportunity_id, parent_order_id=req.parent_order_id, venue=req.venue, instrument_id=req.instrument_id,
                            event_type=ExecutionEventType.REJECTED, event_ts_ns=now_ns, reason=f"expired_at_release: {expired_why}"),),
                        throttle_action=ThrottleAction.EXPIRED, release_ts_ns=pending.release_ts_ns))
                    continue
            status.rate_limit_used += 1
            self._scoped_charge(pending.request, now_ns)
            self._pending_by_idempotency.pop(pending.request.idempotency_key, None)
            self.trace.append({
                "record_type": "THROTTLE_RELEASED",
                "ts_ns": now_ns,
                "route_id": pending.route_id,
                "request_id": pending.request.request_id,
                "venue": pending.request.venue,
                "original_action": pending.throttle_action.value,
                "action": ThrottleAction.RELEASED.value,
                "enqueued_ts_ns": pending.enqueued_ts_ns,
                "scheduled_release_ts_ns": pending.release_ts_ns,
                "actual_delay_ns": now_ns - pending.enqueued_ts_ns,
                "rate_limit_used": status.rate_limit_used,
                "rate_limit_headroom": status.rate_limit_headroom,
            })
            if self.latency_model is not None or self.gateway is not None:
                self._send_in_flight(
                    pending.route_id, pending.request, pending.book,
                    pending.checks, pending.override_applied, now_ns, "entry",
                )
                callbacks: tuple[ExecutionCallback, ...] = ()
            else:
                callbacks = self._execute(pending.request, pending.book, deliver=True)
            released.append(RoutingResult(
                route_id=pending.route_id,
                selected_venue=pending.request.venue,
                override_applied=pending.override_applied,
                checks=pending.checks,
                request=pending.request,
                callbacks=callbacks,
                throttle_action=ThrottleAction.RELEASED,
                release_ts_ns=pending.release_ts_ns,
            ))
        released.extend(self._deliver_due(now_ns))
        return tuple(released)

    def _release_held(self, now_ns: int) -> None:
        """Orders a venue simulator held while its gateway was down (the ghost hedge): at the reconnect time they reach the venue, are matched against the book as it is then, and their reports are
        scheduled like any other. The simulator asks nothing of the strategy; the strategy learns about them from a report or a status query."""
        for venue in sorted(self.adapters):
            release = getattr(self.adapters[venue], "release_held", None)
            if release is None:
                continue
            for request, callbacks, ts_ns in release(now_ns):
                callbacks = tuple(replace(callback, event_ts_ns=ts_ns) for callback in callbacks)
                self._restamp_status(self.adapters[venue], callbacks)
                self._results[request.idempotency_key] = callbacks
                self.trace.append({"record_type": "HELD_ORDER_DELIVERED", "ts_ns": ts_ns, "venue": venue, "order_id": request.order_id, "request_id": request.request_id,
                                   "sent_ts_ns": request.created_ts_ns, "held_ns": ts_ns - request.created_ts_ns})
                for callback in callbacks:
                    self.trace.append({"record_type": "EXECUTION_CALLBACK", "ts_ns": callback.event_ts_ns, "callback": callback.to_dict()})
                self._schedule(stable_id("held-order", request.order_id), request, callbacks, ts_ns)

    def next_due_ts(self) -> int | None:
        """Earliest pending release, arrival, held-order release or report delivery time."""
        candidates = [item.release_ts_ns for item in self._pending]
        candidates.extend(item.deliver_ts_ns for item in self._deliveries)
        for adapter in self.adapters.values():
            held_due = getattr(adapter, "next_held_ts", None)
            due = held_due() if held_due is not None else None
            if due is not None:
                candidates.append(due)
        return min(candidates) if candidates else None

    @staticmethod
    def _restamp_status(adapter: object, callbacks: tuple[ExecutionCallback, ...]) -> None:
        """Keep the adapter's queryable order status on the venue match time."""
        status = getattr(adapter, "order_status", None)
        if status is None:
            return
        for callback in callbacks:
            current = status.get(callback.order_id)
            if (
                current is not None and current.state == callback.event_type
                and current.cumulative_filled_quantity == callback.cumulative_filled_quantity
            ):
                status[callback.order_id] = replace(current, venue_ts_ns=callback.event_ts_ns)

    def on_book_update(self, venue: str, book: OrderBook, now_ns: int) -> int:
        """Let the venue simulator fill resting orders against a new book."""
        hook = getattr(self.adapters.get(venue), "on_book_update", None)
        if hook is None:
            return 0
        return self._deliver_resting_fills(venue, hook(book), now_ns)

    def on_trade(self, venue: str, trade: TradeEvent, now_ns: int) -> int:
        """Phase D (D2): let the venue simulator see a public trade print. An adapter without the hook (the deterministic one, live and testnet adapters) ignores it."""
        hook = getattr(self.adapters.get(venue), "on_trade", None)
        if hook is None:
            return 0
        return self._deliver_resting_fills(venue, hook(trade), now_ns, exchange_ts_ns=trade.exchange_ts_ns)

    def _deliver_resting_fills(
        self, venue: str,
        produced: tuple[tuple[CanonicalOrderRequest, ExecutionCallback], ...], now_ns: int,
        exchange_ts_ns: int | None = None,
    ) -> int:
        for request, callback in produced:
            # The venue matched now, not when the order was placed: stamp the
            # report and the queryable order status with the match time.
            callback = replace(callback, event_ts_ns=now_ns)
            self._restamp_status(self.adapters.get(venue), (callback,))
            self.trace.append({
                "record_type": "EXECUTION_CALLBACK",
                "ts_ns": now_ns,
                "callback": callback.to_dict(),
            })
            delivery = getattr(self.latency_model, "resting_fill_delivery_ns", None)
            blackout = getattr(self.adapters.get(venue), "report_blackout_end_ns", None)
            blackout_end = blackout(now_ns) if blackout is not None else None      # the venue's private stream is down: the report waits for the reconnect (the fill itself stays at the match time)
            if delivery is not None and exchange_ts_ns is not None:       # a timeline model: the fill is known at max(print received, exchange time + the fill-report timeline)
                deliver_ns = delivery(venue, now_ns, exchange_ts_ns)
                self._schedule(stable_id("resting-fill", callback.callback_id), request, (callback,), deliver_ns if blackout_end is None else max(deliver_ns, blackout_end), fixed_latency_ns=0)
            else:
                self._schedule(stable_id("resting-fill", callback.callback_id), request, (callback,), now_ns if blackout_end is None else blackout_end)
        return len(produced)

    # ---- 12 Dec C3: the order gateway (oms.order_gateway, OFF) ------------------------------------------------------------------------------------------------------------------------------
    # Every order request of a real adapter leaves the event loop: a worker thread makes the network call and nothing else; every state change (the idempotency mark, the adapter's books, the
    # callbacks, the OMS) stays on the loop. Two lanes per venue, one thread and one connection each: "reserved" for hedges, unwinds, cancels and queries, "quote" for quotes and their amends. A
    # request waits while an earlier request that names the same order id is queued or out. The reply comes back as the late reports of the latency model do (_schedule, process_throttled).
    GATEWAY_RANK = {"SUBMIT": 0, "QUERY": 1, "CANCEL": 2}             # the order inside the reserved lane: a hedge or unwind first (a Bybit cancel is 2 to 3 round trips)

    def start_gateway(self, loop, clock_ns: Callable[[], int], wake: Callable[[int], None], *, hedge_early: bool = False) -> None:
        """`loop` is the running event loop, `clock_ns` the session's clock, `wake(now_ns)` is called on the loop after each reply (the session then advances the OMS). `hedge_early`: oms.hedge_lane_early."""
        if self.latency_model is not None:
            raise ValueError("oms.order_gateway is for real adapters: a router with a latency model already delivers late")
        without = sorted(v for v, a in self.adapters.items() if not all(hasattr(a, name) for name in ("prepare", "call", "finish", "query_order")))
        if without:
            raise ValueError(f"oms.order_gateway: the adapter of {without} cannot be split into prepare, call and finish")
        self.gateway = {"loop": loop, "clock_ns": clock_ns, "wake": wake, "items": [], "answers": {}, "counters": Counter(), "closed": False, "hedge_early": hedge_early, "lanes": {
            (venue, lane): {"pool": ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"order-gateway-{venue}-{lane}"), "busy": None}
            for venue in sorted(self.adapters) for lane in ("reserved", "quote")}}

    def stop_gateway(self) -> dict[str, int]:
        """No request is started any more, a reply that still comes is dropped, and the router answers on the caller's thread again (the end of the session). An order left over is settled by a venue
        query, as after any lost answer. Returns what was left."""
        g = self.gateway
        if g is None:
            return {}
        g["closed"], self.gateway = True, None
        left = {"queued": sum(it["sent_perf_ns"] is None for it in g["items"]), "in_flight": sum(it["sent_perf_ns"] is not None for it in g["items"])}
        for lane in g["lanes"].values():
            lane["pool"].shutdown(wait=False, cancel_futures=True)
        return left

    def gateway_idle(self) -> bool:
        return self.gateway is None or not (self.gateway["items"] or self.gateway["answers"] or self._deliveries)

    def _gateway_orders(self) -> list[dict[str, Any]]:
        return [it for it in self.gateway["items"] if it["kind"] != "QUERY"] if self.gateway is not None else []

    def _gateway_enqueue(
        self, route_id: str, request: CanonicalOrderRequest, book: OrderBook | None, checks: tuple[RouteCheck, ...], override_applied: bool, now_ns: int,
    ) -> PendingRoute:
        g = self.gateway
        self._validate(request)
        self.trace.append({"record_type": "ORDER_REQUEST", "ts_ns": request.created_ts_ns, "request": request.to_dict()})
        urgent = request.action == OrderAction.CANCEL or (not request.post_only and self._request_tier(request) != "NEW_RISK")      # a closing PostOnly quote is risk-reducing and still a quote
        self._queue_ordinal += 1
        pending = PendingRoute(route_id=route_id, request=request, book=book, checks=checks, override_applied=override_applied, throttle_action=ThrottleAction.IN_FLIGHT, enqueued_ts_ns=now_ns,
                               release_ts_ns=now_ns, queue_ordinal=self._queue_ordinal, risk_reducing=urgent)
        self._pending_by_idempotency[request.idempotency_key] = pending          # PENDING before anything can leave: the same request asked twice is suppressed from here on
        self._requests_by_idempotency[request.idempotency_key] = request
        if request.target_order_id is not None:                                  # a newer amend, or a cancel, of the same order: an amend still waiting is not sent
            for old in [it for it in self._gateway_orders() if it["sent_perf_ns"] is None and it["request"].action == OrderAction.REPLACE and it["request"].target_order_id == request.target_order_id]:
                g["items"].remove(old)
                g["counters"]["amends_superseded"] += 1
                self._gateway_settle(old, (self._gateway_reject(old["request"], now_ns, "superseded before it was sent"),), now_ns)
        g["items"].append({"kind": request.action.value, "request": request, "pending": pending, "lane": (request.venue, "reserved" if urgent else "quote"),
                           "keys": {x for x in (request.order_id, request.target_order_id) if x is not None}, "queued_perf_ns": time.perf_counter_ns(), "sent_perf_ns": None, "sent_ts_ns": None})
        self._gateway_pump(now_ns, fresh=request)
        return pending

    @staticmethod
    def _gateway_reject(request: CanonicalOrderRequest, now_ns: int, reason: str) -> ExecutionCallback:
        return ExecutionCallback(schema_version="1.0.0", callback_id=f"unsent-{request.request_id}", request_id=request.request_id, order_id=request.order_id,
                                 parent_opportunity_id=request.parent_opportunity_id, parent_order_id=request.parent_order_id, venue=request.venue, instrument_id=request.instrument_id,
                                 event_type=ExecutionEventType.REJECTED, event_ts_ns=now_ns, reason=reason)

    def _gateway_settle(self, item: dict[str, Any], callbacks: tuple[ExecutionCallback, ...], now_ns: int) -> None:
        request = item["request"]
        self._pending_by_idempotency.pop(request.idempotency_key, None)
        self._results[request.idempotency_key] = callbacks
        for callback in callbacks:
            self.trace.append({"record_type": "EXECUTION_CALLBACK", "ts_ns": callback.event_ts_ns, "callback": callback.to_dict()})
        self._schedule(item["pending"].route_id, request, callbacks, now_ns, fixed_latency_ns=0)

    def _gateway_pump(self, now_ns: int, fresh: CanonicalOrderRequest | None = None, answered: dict[str, Any] | None = None) -> None:
        """Give every free lane its next request. `fresh` = the request just queued: it goes out on the decision that made it; a quote that has WAITED is tested again first.
        `answered` (oms.hedge_lane_early) = a request whose reply is in and not handled yet: only its own lane, and only a hedge of another plan (what this reply says may still change its own plan's next one)."""
        g = self.gateway
        for lane_key, lane in g["lanes"].items():
            if answered is not None and lane_key != answered["lane"]:
                continue
            while lane["busy"] is None and not g["closed"]:
                earlier: set[str] = set()
                ready = []
                for it in g["items"]:
                    if it["sent_perf_ns"] is None and it["lane"] == lane_key and not (it["keys"] & earlier) and (
                            answered is None or (it["kind"] == "SUBMIT" and it["request"].parent_order_id != answered["request"].parent_order_id)):
                        ready.append(it)
                    earlier |= it["keys"]
                if not ready:
                    break
                item = min(ready, key=lambda it: self.GATEWAY_RANK.get(it["kind"], 0)) if lane_key[1] == "reserved" else ready[0]
                request, adapter = item.get("request"), self.adapters[lane_key[0]]
                if item["kind"] in ("SUBMIT", "REPLACE") and request is not fresh and self.release_revalidator is not None:
                    why = self.release_revalidator(item["pending"], now_ns)
                    if why is not None:
                        g["items"].remove(item)
                        g["counters"]["dropped_at_send"] += 1
                        self._gateway_settle(item, (self._gateway_reject(request, now_ns, f"expired_at_release: {why}"),), now_ns)
                        g["loop"].call_soon(g["wake"], now_ns)
                        continue
                if item["kind"] == "QUERY":
                    call = partial(adapter.query_order, item["order_id"])
                else:
                    call = partial(adapter.call, adapter.prepare(request))
                lane["busy"], item["sent_perf_ns"], item["sent_ts_ns"], item["started"] = item, time.perf_counter_ns(), now_ns, threading.Event()
                lane["pool"].submit(self._gateway_work, g, item, call)

    WORKER_START_S = 0.002                      # ASSUMED bound; a worker starts in 0.1 to 0.2 ms when the loop lets it

    def wait_for_worker(self, order_id: str) -> None:
        """31 Dec (oms.hedge_records_after_send): let the worker take this order's request before the loop goes on with work of its own. Python runs one thread at a time, and a busy loop gives its turn away
        only every 5 ms. A request that still waits for its lane is not waited for."""
        for it in (self.gateway["items"] if self.gateway is not None else ()):
            if it["kind"] == "SUBMIT" and it["request"].order_id == order_id and it["sent_perf_ns"] is not None:
                it["started"].wait(self.WORKER_START_S)

    def _gateway_work(self, g: dict[str, Any], item: dict[str, Any], call: Callable[[], Any]) -> None:
        """On the lane's thread: the network call, its two times, and the hand-over to the loop. It reads and changes nothing else."""
        start = time.perf_counter_ns()
        item["started"].set()
        try:
            out, error = call(), None
        except Exception as exc:
            out, error = None, exc
        end = time.perf_counter_ns()
        try:
            g["loop"].call_soon_threadsafe(self._gateway_done, item, out, error, start, end)
        except RuntimeError:
            pass                                              # the loop has closed: the session is over, the order is settled by a query at the next start

    def _gateway_done(self, item: dict[str, Any], out: Any, error: Exception | None, start: int, end: int) -> None:
        g = self.gateway
        if g is None:
            return
        now = g["clock_ns"]()
        venue, lane = item["lane"]
        g["lanes"][item["lane"]]["busy"] = None
        g["items"].remove(item)
        if g["hedge_early"] and lane == "reserved" and item["kind"] != "QUERY":
            self._gateway_pump(now, answered=item)                # 23 Dec: the connection is free; the waiting hedge's own rows were on the disk before it was queued
            g["counters"]["hedges_sent_early"] += g["lanes"][item["lane"]]["busy"] is not None
        if item["kind"] == "QUERY":
            g["answers"][item["order_id"]] = (out, error)
        else:
            request = item["request"]
            natives, failed = out if error is None else ((), error)
            try:
                callbacks = self.adapters[venue].finish(request, natives, failed, item["sent_ts_ns"], now)
            except ValueError as exc:                         # an answer of an unknown shape: no report, so the report deadline asks the venue
                self.trace.append({"record_type": "GATEWAY_ANSWER_UNREADABLE", "ts_ns": now, "venue": venue, "order_id": request.order_id, "error": str(exc)[:200]})
                callbacks = ()
            self._gateway_settle(item, callbacks, now)
        g["counters"][f"{venue}:{lane}:{item['kind']}"] += 1
        if self.request_hook is not None:
            self.request_hook({"venue": venue, "action": item["kind"], "order_id": item["order_id"] if item["kind"] == "QUERY" else item["request"].order_id, "lane": lane, "start_ns": start,
                               "end_ns": end, "blocked_ns": 0, "queue_wait_ns": item["sent_perf_ns"] - item["queued_perf_ns"], "worker_start_wait_ns": start - item["sent_perf_ns"],
                               "reply_to_loop_ns": time.perf_counter_ns() - end, "tier": "RISK_REDUCING" if lane == "reserved" else "NEW_RISK"})
        g["wake"](now)                                            # 13 Dec: the answer is applied first (it may end a question that waits, or bring a hedge, which goes before one), then the free lane takes its next request
        self._gateway_pump(now)

    def question_out(self, order_id: str) -> bool:
        """13 Dec: a question about this order has left (or its answer waits to be read): what the venue did after that is not in the answer."""
        g = self.gateway
        return g is not None and (order_id in g["answers"] or any(it["kind"] == "QUERY" and it["order_id"] == order_id and it["sent_perf_ns"] is not None for it in g["items"]))

    def query_deferred(self, venue: str, order_id: str, now_ns: int) -> bool:
        """With the gateway on: ask the venue on the reserved lane and answer True until the answer is in (then `query_order` hands it over). False = the caller asks with query_order, as before."""
        g = self.gateway
        if g is None or order_id in g["answers"]:
            return False
        if not any(it["kind"] == "QUERY" and it["order_id"] == order_id for it in g["items"]):
            g["items"].append({"kind": "QUERY", "order_id": order_id, "lane": (venue, "reserved"), "keys": {order_id}, "queued_perf_ns": time.perf_counter_ns(), "sent_perf_ns": None, "sent_ts_ns": None})
            self._gateway_pump(now_ns)
        return True

    def query_order(
        self, venue: str, order_id: str, now_ns: int
    ) -> VenueOrderStatus | None:
        """Ask the venue for an order's state; never resends the order."""
        self._release_held(now_ns)                                       # a held order whose reconnect time has passed has reached the venue: the query sees it
        query = getattr(self.adapters.get(venue), "query_order", None)
        self.trace.append({
            "record_type": "ORDER_QUERY", "ts_ns": now_ns,
            "venue": venue, "order_id": order_id,
            "supported": query is not None,
        })
        if query is None:
            return None
        unanswered = getattr(self.adapters.get(venue), "query_unanswered", None)
        if unanswered is not None and unanswered(now_ns):                  # the gateway is down: the status query gets no answer either
            self.trace.append({"record_type": "ORDER_QUERY_FAILED", "ts_ns": now_ns, "venue": venue, "order_id": order_id, "error": "gateway down"})
            return None
        self._scoped_charge_query(venue, order_id, now_ns)
        t0 = time.perf_counter_ns() if self.request_hook is not None else 0
        try:
            if self.gateway is not None and order_id in self.gateway["answers"]:
                status, failed = self.gateway["answers"].pop(order_id)          # 12 Dec C3: asked on the reserved lane (query_deferred); this call only hands the answer over
                if failed is not None:
                    raise failed
            else:
                status = query(order_id)
        except Exception as exc:  # venue/transport failure is an unanswered query
            self.trace.append({
                "record_type": "ORDER_QUERY_FAILED", "ts_ns": now_ns,
                "venue": venue, "order_id": order_id, "error": str(exc),
            })
            return None
        finally:
            if self.request_hook is not None and self.gateway is None:
                self._note_request(venue, "QUERY", order_id, "RISK_REDUCING", t0)
        self.trace.append({
            "record_type": "ORDER_QUERY_RESULT", "ts_ns": now_ns,
            "venue": venue, "order_id": order_id,
            "state": status.state.value if status and status.state else None,
            "cumulative_filled_quantity": (
                str(status.cumulative_filled_quantity) if status else None
            ),
        })
        return status

    def rate_limit_snapshot(self, now_ns: int | None = None) -> dict[str, Any]:
        venues: dict[str, Any] = {}
        for venue, status in sorted(self.route_status.items()):
            if now_ns is not None:
                status.refresh_window(now_ns)
            pending = [
                item for item in self._pending
                if item.request.venue == venue
                and item.throttle_action != ThrottleAction.IN_FLIGHT
            ]
            venues[venue] = {
                "policy": status.rate_limit_policy.value,
                "capacity": status.rate_limit_capacity,
                "used": status.rate_limit_used,
                "headroom": status.rate_limit_headroom,
                "window_start_ts_ns": status.rate_limit_window_start_ns,
                "next_window_ts_ns": status.next_window_ts_ns,
                "throttle_delay_ns": status.throttle_delay_ns,
                "queue_depth": len(pending),
                "queued": sum(
                    item.throttle_action == ThrottleAction.QUEUE for item in pending
                ),
                "delayed": sum(
                    item.throttle_action == ThrottleAction.DELAY for item in pending
                ),
                "next_release_ts_ns": min(
                    (item.release_ts_ns for item in pending), default=None
                ),
                "in_flight": sum(
                    item.request.venue == venue
                    and item.throttle_action == ThrottleAction.IN_FLIGHT
                    for item in self._pending
                ),
            }
        return {
            "schema_version": "1.0.0",
            "pending_requests": sum(
                item.throttle_action != ThrottleAction.IN_FLIGHT
                for item in self._pending
            ),
            "in_flight_requests": sum(
                item.throttle_action == ThrottleAction.IN_FLIGHT
                for item in self._pending
            ),
            "undelivered_reports": len(self._deliveries),
            "venues": venues,
            **({"scoped": self.scoped_limits.snapshot(now_ns)} if self.scoped_limits is not None else {}),
        }

    def has_pending_parent(self, parent_order_id: str) -> bool:
        return any(
            item.request.parent_order_id == parent_order_id for item in self._pending
        ) or any(
            item.request.parent_order_id == parent_order_id
            for item in self._deliveries
        ) or any(item["request"].parent_order_id == parent_order_id for item in self._gateway_orders())

    def has_pending_order(self, order_id: str) -> bool:
        return any(
            item.request.order_id == order_id for item in self._pending
        ) or any(
            item.callback.order_id == order_id for item in self._deliveries
        ) or any(item["request"].order_id == order_id for item in self._gateway_orders())

    def cancel_pending_order(
        self, order_id: str, *, now_ns: int, reason: str
    ) -> CanonicalOrderRequest | None:
        pending = next(
            (
                item for item in self._pending
                if item.request.order_id == order_id
                and item.throttle_action != ThrottleAction.IN_FLIGHT
            ),
            None,
        )
        if pending is None:
            queued = next((it for it in self._gateway_orders() if it["sent_perf_ns"] is None and it["request"].order_id == order_id and it["request"].action != OrderAction.CANCEL), None)
            if queued is None:
                return None
            self.gateway["items"].remove(queued)                  # 12 Dec C3: still waiting for its lane: it is never sent
            self._pending_by_idempotency.pop(queued["request"].idempotency_key, None)
            self.gateway["counters"]["cancelled_before_sending"] += 1
            self.trace.append({"record_type": "GATEWAY_CANCELLED_UNSENT", "ts_ns": now_ns, "order_id": order_id, "venue": queued["request"].venue, "reason": reason})
            return queued["request"]
        self._pending.remove(pending)
        self._pending_by_idempotency.pop(pending.request.idempotency_key, None)
        self.trace.append({
            "record_type": "THROTTLE_CANCELLED",
            "ts_ns": now_ns,
            "route_id": pending.route_id,
            "request_id": pending.request.request_id,
            "order_id": order_id,
            "venue": pending.request.venue,
            "reason": reason,
        })
        return pending.request

    def route(
        self, request: CanonicalOrderRequest, book: OrderBook | None = None
    ) -> tuple[ExecutionCallback, ...]:
        """Send a request. With a latency model it travels and its reports are
        delivered later through ``process_throttled``; otherwise the adapter
        answers synchronously."""
        duplicate = (request.idempotency_key in self._results
                     or request.idempotency_key in self._pending_by_idempotency)
        send_ts = request.created_ts_ns if duplicate else self._scoped_admit_direct(request)
        if self.latency_model is None and self.gateway is None:
            return self._execute(request, book, deliver=True)
        key = request.idempotency_key
        if key in self._results or key in self._pending_by_idempotency:
            self.trace.append({
                "record_type": "DUPLICATE_SUPPRESSED",
                "request_id": request.request_id,
                "idempotency_key": key,
                "ts_ns": request.created_ts_ns,
            })
            return self._results.get(key, ())
        self._validate(request)
        self._send_in_flight(
            stable_id("route-direct", request.request_id), request, book, (),
            False, send_ts,
            "cancel" if request.action == OrderAction.CANCEL else "entry",
        )
        return ()

    # -- EMS02 scoped limits --------------------------------------------------------------
    def _product(self, venue: str, instrument_id: str, ts_ns: int) -> str:
        from .capabilities import product_of

        try:
            return product_of(self.instruments.get(venue, instrument_id, ts_ns).product_type)
        except ValueError:
            return "SPOT"

    def _request_tier(self, request: CanonicalOrderRequest) -> str:
        """A request carries no risk flag of its own: a reduce-only order is risk-reducing, and so is a request the strategy's instruction marked risk-reducing (a hedge: it was admitted in the risk-reducing tier at routing and must be
        sent in that tier too; owner 12 Nov, the rate-limit pressure test found a hedge refused at send time as new risk)."""
        if request.purpose:                   # SOR AND DESK ORDER (owner 5 Dec) part 1: the purpose sets the tier (rate_limits.PURPOSE_TIER); none today
            from .rate_limits import PURPOSE_TIER
            return PURPOSE_TIER[request.purpose]
        return "RISK_REDUCING" if (request.reduce_only or request.request_id in self._risk_reducing_requests) else "NEW_RISK"

    def quote_has_room(self, venue: str, instrument_id: str, ts_ns: int) -> bool:
        """Owner 12 Nov: does a NEW quote fit its share of the rate-limit windows right now (at most `quote_share` of each window and `quote_min_free` requests left free)? Read-only, charges nothing. True when there is no scoped
        limiter. The session asks it BEFORE a quote is built: a quote that does not fit is skipped, never queued and never retried by the router."""
        decision = self._scoped_check(venue, instrument_id, "SUBMIT", "NEW_RISK", ts_ns)
        return decision is None or decision.admitted

    def admit_poll(self, venue: str, instrument_id: str, ts_ns: int, requests: int = 1, *, charge: bool = True) -> bool:
        """A2 (15 Oct gap order, EMS02, 3 Dec): a public REST poll (instrument status, server time) asks the scoped limiter in the LOWEST tier (POLLING) before it is
        made. Admitted: every request is charged at once. Refused: nothing is charged, the poll is skipped this round and counted (polls_throttled). Without scoped
        limits every poll is admitted (nothing changes)."""
        if self.scoped_limits is None:
            return True
        from .rate_limits import POLL, POLLING

        return self.scoped_limits.admit_batch(venue, self._product(venue, instrument_id, ts_ns), POLL, POLLING, ts_ns, requests, charge=charge)

    def _scoped_check(self, venue: str, instrument_id: str, action: str, tier: str, ts_ns: int):
        if self.scoped_limits is None:
            return None
        return self.scoped_limits.check(venue, self._product(venue, instrument_id, ts_ns), action, tier, ts_ns)

    def _scoped_charge(self, request: CanonicalOrderRequest, ts_ns: int, action: str | None = None) -> None:
        if self.scoped_limits is not None:
            self.scoped_limits.charge(request.venue, self._product(request.venue, request.instrument_id, ts_ns),
                                      action or request.action.value, ts_ns)

    def _scoped_charge_query(self, venue: str, order_id: str, ts_ns: int) -> None:
        """A query spends IP weight (recovery traffic: the CANCEL tier); it is still made at the limit."""
        if self.scoped_limits is None:
            return
        request = next((r for r in self._requests_by_idempotency.values()
                        if r.order_id == order_id and r.venue == venue), None)
        product = self._product(venue, request.instrument_id, ts_ns) if request is not None else "SPOT"
        decision = self.scoped_limits.check(venue, product, "QUERY", "CANCEL", ts_ns)
        if not decision.admitted:
            self.scoped_limits.note_throttle(decision)
            self.scoped_limits.over_limit_sent += 1
            self.trace.append(self._scoped_record("SCOPED_RATE_LIMIT_EXCEEDED", decision, ts_ns,
                                                  venue=venue, order_id=order_id, action="QUERY"))
        self.scoped_limits.charge(venue, product, "QUERY", ts_ns)

    @staticmethod
    def _scoped_record(kind: str, decision, ts_ns: int, **fields) -> dict[str, Any]:
        bucket = decision.binding
        return {"record_type": kind, "ts_ns": ts_ns, "tier": decision.tier,
                "bucket": "|".join(bucket.key) if bucket else None,
                "limit_status": bucket.status if bucket else None,
                "next_free_ts_ns": decision.next_free_ns, **fields}

    def _scoped_admit_direct(self, request: CanonicalOrderRequest) -> int:
        """Cancels (and other direct sends) are never refused locally (EMS02): with a latency
        model they wait until every bucket has room; synchronously they are sent and flagged."""
        ts = request.created_ts_ns
        if self.scoped_limits is None:
            return ts
        action = request.action.value
        tier = "CANCEL" if request.action == OrderAction.CANCEL else self._request_tier(request)
        decision = self._scoped_check(request.venue, request.instrument_id, action, tier, ts)
        if decision is not None and not decision.admitted:
            self.scoped_limits.note_throttle(decision)
            if self.latency_model is not None:
                if request.action == OrderAction.CANCEL:
                    self.scoped_limits.cancels_delayed += 1
                self.trace.append(self._scoped_record("SCOPED_RATE_LIMIT_DELAYED", decision, ts,
                                                      venue=request.venue, order_id=request.order_id,
                                                      action=action))
                ts = decision.next_free_ns
            else:
                self.scoped_limits.over_limit_sent += 1
                self.trace.append(self._scoped_record("SCOPED_RATE_LIMIT_EXCEEDED", decision, ts,
                                                      venue=request.venue, order_id=request.order_id,
                                                      action=action))
        self._scoped_charge(request, ts)
        return ts

    def _execute(
        self, request: CanonicalOrderRequest, book: OrderBook | None, *,
        deliver: bool, venue_ts_ns: int | None = None,
    ) -> tuple[ExecutionCallback, ...]:
        if request.idempotency_key in self._results:
            callbacks = self._results[request.idempotency_key]
            self.trace.append({
                "record_type": "DUPLICATE_SUPPRESSED",
                "request_id": request.request_id,
                "idempotency_key": request.idempotency_key,
                "ts_ns": request.created_ts_ns,
            })
            return callbacks
        self._validate(request)
        self.trace.append({
            "record_type": "ORDER_REQUEST",
            "ts_ns": request.created_ts_ns,
            "request": request.to_dict(),
        })
        adapter = self.adapters.setdefault(
            request.venue, DeterministicVenueAdapter(request.venue)
        )
        # An adapter that models queue position needs the time the request reached the venue, not the time it was created (the difference is the entry latency): it offers `handle_at`.
        handle_at = getattr(adapter, "handle_at", None)
        t0 = time.perf_counter_ns() if self.request_hook is not None else 0
        callbacks = handle_at(request, book, venue_ts_ns) if handle_at is not None and venue_ts_ns is not None else adapter.handle(request, book)
        if self.request_hook is not None:
            self._note_request(request.venue, request.action.value, request.order_id, self._request_tier(request), t0)
        if venue_ts_ns is not None:
            callbacks = tuple(
                replace(callback, event_ts_ns=venue_ts_ns) for callback in callbacks
            )
            self._restamp_status(adapter, callbacks)
        self._results[request.idempotency_key] = callbacks
        self._requests_by_idempotency[request.idempotency_key] = request
        for callback in callbacks:
            self.trace.append({
                "record_type": "EXECUTION_CALLBACK",
                "ts_ns": callback.event_ts_ns,
                "callback": callback.to_dict(),
            })
            if deliver and self.callback_handler is not None:
                self.callback_handler(callback)
        return callbacks

    def _note_request(self, venue: str, action: str, order_id: str, tier: str, start_ns: int) -> None:
        """C1: one adapter call for `request_hook`. The adapter is synchronous: the loop was blocked from its start to its end."""
        end = time.perf_counter_ns()
        self.request_hook({"venue": venue, "action": action, "order_id": order_id, "tier": tier, "start_ns": start_ns, "end_ns": end, "blocked_ns": end - start_ns})

    def _validate(self, request: CanonicalOrderRequest) -> None:
        if request.schema_version != ORDER_API_SCHEMA_VERSION:
            raise ValueError("unsupported order API schema version")
        spec = self.instruments.get(
            request.venue, request.instrument_id, request.created_ts_ns
        )
        if spec.status != "TRADING":
            raise ValueError("instrument is not trading")
        if request.quantity <= 0:
            raise ValueError("quantity must be positive")
        if request.quantity < spec.min_quantity:
            raise ValueError("quantity below minimum")
        if request.quantity % spec.quantity_step:
            raise ValueError("quantity violates step")
        if request.order_type == OrderType.LIMIT and request.price is None:
            raise ValueError("limit order requires price")
        if request.order_type == OrderType.MARKET and request.post_only:
            raise ValueError("market order cannot be post-only")
        if request.price is not None and request.price % spec.tick_size:
            raise ValueError("price violates tick")
        if (
            request.action != OrderAction.CANCEL
            and request.price is not None
            and request.quantity * request.price < spec.min_notional
        ):
            raise ValueError("notional below minimum")
        if request.action in (OrderAction.CANCEL, OrderAction.REPLACE):
            if not request.target_order_id:
                raise ValueError(f"{request.action.value.lower()} requires target_order_id")
        status = self.route_status.get(request.venue)
        if status is not None and request.action != OrderAction.CANCEL:
            # The route's capabilities (crypto_stat_arb.capabilities): refuse what the venue
            # or our adapter cannot carry out instead of letting it be mistranslated.
            if request.action == OrderAction.REPLACE and not status.supports_replace:
                raise ValueError(f"{request.venue} route does not support replace; cancel and resubmit")
            if request.order_type not in status.supported_order_types:
                raise ValueError(f"{request.venue} route does not support order type {request.order_type.value}")
            if request.order_type == OrderType.LIMIT and request.time_in_force not in status.supported_time_in_force:
                raise ValueError(f"{request.venue} route does not support time in force {request.time_in_force.value}")
            if request.post_only and not status.supports_post_only:
                raise ValueError(f"{request.venue} route does not support post-only")

    def write_trace(self, path: Path) -> dict[str, Any]:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            for record in self.trace:
                handle.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
        return {"path": str(path), "records": len(self.trace)}

    def stats_snapshot(self) -> dict[str, Any]:
        stats = {
            "unique_requests": len(self._results),
            "trace_records": len(self.trace),
            "callbacks": sum(
                row["record_type"] == "EXECUTION_CALLBACK" for row in self.trace
            ),
            "duplicates_suppressed": sum(
                row["record_type"] == "DUPLICATE_SUPPRESSED" for row in self.trace
            ),
            "route_decisions": sum(
                row["record_type"] == "ROUTE_DECISION" for row in self.trace
            ),
            "route_rejections": sum(
                row["record_type"] == "ROUTE_DECISION"
                and row["selected_venue"] is None
                for row in self.trace
            ),
            "route_overrides": sum(
                row["record_type"] == "ROUTE_DECISION"
                and row["route_override"] is not None
                for row in self.trace
            ),
            "rate_limit_rejections": sum(
                row["record_type"] == "RATE_LIMIT_ACTION"
                and row["action"] == ThrottleAction.REJECT.value
                for row in self.trace
            ),
            "rate_limit_queued": sum(
                row["record_type"] == "THROTTLE_BOUND"
                and row["action"] == ThrottleAction.QUEUE.value
                for row in self.trace
            ),
            "rate_limit_delayed": sum(
                row["record_type"] == "THROTTLE_BOUND"
                and row["action"] == ThrottleAction.DELAY.value
                for row in self.trace
            ),
            "rate_limit_released": sum(
                row["record_type"] == "THROTTLE_RELEASED" for row in self.trace
            ),
            "latency_model": (
                self.latency_model.source if self.latency_model is not None
                else "DISABLED_ZERO_LATENCY"
            ),
            "in_flight_sent": sum(
                row["record_type"] == "ORDER_IN_FLIGHT" for row in self.trace
            ),
            "arrivals": sum(
                row["record_type"] == "ORDER_ARRIVED" for row in self.trace
            ),
            "reports_delivered": sum(
                row["record_type"] == "EXECUTION_CALLBACK_DELIVERED"
                for row in self.trace
            ),
            "venue_queries": sum(
                row["record_type"] == "ORDER_QUERY" for row in self.trace
            ),
            "liquidity_consumption_events": sum(
                getattr(adapter, "consumption_events", 0)
                for adapter in self.adapters.values()
            ),
        }
        stats["rate_limits"] = self.rate_limit_snapshot()
        return stats
