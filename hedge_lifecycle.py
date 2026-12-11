"""The hedge lifecycle: one state machine for the hedge of a maker fill, in backtest, paper and live (Phase C, 8 Nov 2026).

A maker fill opens exposure; the hedge exists to close it. The states and the one transition table below are the parent-level vocabulary: `move` raises on any other
transition, nothing writes `state` directly, and a retry or a replacement needs the evidence the rule asks for (a classified reject that permits it, a venue query that did not
find the order). The older vocabularies map onto it (PLAN_TO_HEDGE, INTENT_TO_HEDGE); the mapping is pinned by tests/test_hedge_lifecycle.py.

    MAKER_FILLED -> HEDGE_PENDING -> SUBMITTED -> PARTIALLY_FILLED / HEDGED -> RECONCILED          (the normal path)
    SUBMITTED / RETRYING -> REJECTED -> RETRYING (only if the reject code permits it and the budget is left) | UNWINDING
    SUBMITTED / RETRYING -> UNKNOWN (no answer: query before anything is resent; an unacknowledged order is never assumed failed)
    UNKNOWN -> HEDGED | PARTIALLY_FILLED | SUBMITTED (the venue has it) | RETRYING / REJECTED (the venue does not know it) | UNWINDING | FAILED (queries exhausted)
    any exposed state -> ESCALATED (a limit is breached) -> UNWINDING -> RECONCILED | FAILED (unwind budget exhausted: the persistent alarm)

Rules live here; injected failures (a delayed or lost message, an outage) stay in simulation/ and only produce the events this machine reacts to.
It records, per event, what the specification asks for: retry intervals, reject labels, timeouts, partial fills, the recovery outcome and the residual-exposure duration.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .models import PlanState


class HedgeState(StrEnum):
    MAKER_FILLED = "MAKER_FILLED"            # exposure opened by a maker fill; no hedge yet
    HEDGE_PENDING = "HEDGE_PENDING"          # hedge child created and reserved for the residual, not sent
    SUBMITTED = "SUBMITTED"                  # sent (or re-sent), nothing final heard
    PARTIALLY_FILLED = "PARTIALLY_FILLED"    # part of the hedge executed; a residual remains
    HEDGED = "HEDGED"                        # the whole exposure is hedged
    REJECTED = "REJECTED"                    # the venue refused the hedge (classified by the venue code table)
    RETRYING = "RETRYING"                    # a retry is scheduled (reject permits it, or the query found nothing)
    UNKNOWN = "UNKNOWN"                      # no answer: the venue is queried before anything is resent
    UNWINDING = "UNWINDING"                  # the unhedged residual is being unwound
    ESCALATED = "ESCALATED"                  # a limit (residual size or age, unknown too long) is breached: deterministic unwind
    RECONCILED = "RECONCILED"                # positions and outstanding orders agree with the venue; recovery complete
    FAILED = "FAILED"                        # unwind budget exhausted or queries exhausted: persistent alarm, no new risk until reset


_H = HedgeState
TRANSITIONS: dict[HedgeState, frozenset[HedgeState]] = {
    _H.MAKER_FILLED: frozenset({_H.HEDGE_PENDING, _H.ESCALATED}),
    _H.HEDGE_PENDING: frozenset({_H.SUBMITTED, _H.REJECTED, _H.ESCALATED}),
    _H.SUBMITTED: frozenset({_H.PARTIALLY_FILLED, _H.HEDGED, _H.REJECTED, _H.UNKNOWN, _H.ESCALATED}),
    _H.PARTIALLY_FILLED: frozenset({_H.PARTIALLY_FILLED, _H.HEDGED, _H.RETRYING, _H.UNWINDING, _H.UNKNOWN, _H.ESCALATED}),
    _H.REJECTED: frozenset({_H.RETRYING, _H.UNWINDING, _H.ESCALATED}),
    _H.RETRYING: frozenset({_H.SUBMITTED, _H.UNKNOWN, _H.UNWINDING, _H.ESCALATED, _H.PARTIALLY_FILLED, _H.HEDGED}),     # a late success of an earlier child (a ghost hedge executed after the reject or the timeout that decided the retry) covers the exposure while the retry is still waiting: found by the 2d scenario replay (owner 12 Nov)
    _H.UNKNOWN: frozenset({_H.SUBMITTED, _H.PARTIALLY_FILLED, _H.HEDGED, _H.REJECTED, _H.RETRYING, _H.UNWINDING, _H.ESCALATED, _H.FAILED}),
    _H.UNWINDING: frozenset({_H.UNWINDING, _H.UNKNOWN, _H.ESCALATED, _H.RECONCILED, _H.FAILED}),
    _H.ESCALATED: frozenset({_H.UNWINDING, _H.UNKNOWN, _H.FAILED}),
    _H.HEDGED: frozenset({_H.RECONCILED}),
    _H.RECONCILED: frozenset(),
    _H.FAILED: frozenset({_H.RECONCILED}),                # only by an operator reset after reconciliation (OMS.reset_unwind_exhausted_alarm)
}
TERMINAL = frozenset({_H.RECONCILED})
EXPOSED = frozenset({_H.MAKER_FILLED, _H.HEDGE_PENDING, _H.SUBMITTED, _H.PARTIALLY_FILLED, _H.REJECTED, _H.RETRYING, _H.UNKNOWN, _H.UNWINDING, _H.ESCALATED, _H.FAILED})

# The older parent vocabularies, projected onto this one. A key missing from a map has no hedge meaning (the plan or intent is not at a hedge stage yet).
PLAN_TO_HEDGE: dict[PlanState, HedgeState] = {
    PlanState.ACKNOWLEDGED: HedgeState.SUBMITTED,
    PlanState.PARTIAL: HedgeState.PARTIALLY_FILLED,
    PlanState.FILLED: HedgeState.HEDGED,
    PlanState.REJECTED: HedgeState.REJECTED,
    PlanState.TIMED_OUT: HedgeState.UNKNOWN,
    PlanState.HEDGE_UNWIND: HedgeState.UNWINDING,
    PlanState.RECONCILED: HedgeState.RECONCILED,
    PlanState.CLOSED: HedgeState.RECONCILED,
}
INTENT_TO_HEDGE: dict[str, tuple[HedgeState, ...]] = {   # ems.intent.IntentState values (strings: the core does not import the EMS package). Coarser than this machine, so a tuple.
    "accepted": (HedgeState.HEDGE_PENDING,),
    "working": (HedgeState.SUBMITTED, HedgeState.RETRYING),
    "partially_done": (HedgeState.PARTIALLY_FILLED,),
    "done": (HedgeState.HEDGED, HedgeState.RECONCILED),
    "escalated": (HedgeState.ESCALATED, HedgeState.UNWINDING),
    "failed": (HedgeState.REJECTED, HedgeState.FAILED),
    "unknown": (HedgeState.UNKNOWN,),
}


def touch_slack_price(side: str, touch, slack_bps):
    """The touch_slack cap: the hedge-venue touch moved against us by `slack_bps` (a buy may pay up to it, a sell may receive down to it). The one formula (EMS layer and the OMS hedge dispatch)."""
    slack = touch * slack_bps / 10_000
    return touch + slack if side.lower() == "buy" else touch - slack


@dataclass(frozen=True)
class HedgePolicy:
    """The hedge rules the OMS applies under FILL_TRIGGERED. No production value is invented: retrying is OFF until a caller sets a limit, and every number below is
    labelled DECISION_PENDING_CALIBRATION in the run record (the unwind band, the unwind attempt budget and the residual age and kill limits live in ResidualPolicy, one setting each)."""
    retry_limit: int = 0                      # same-leg retries after a reject that permits one, or after a query that did not find the order
    retry_backoff_ns: int = 0
    query_attempt_limit: int = 3              # venue status queries for an UNKNOWN hedge before the alarm (H16: alarm, see OMS._hedge_unknown_escalation)
    max_book_age_ns: int | None = None        # a hedge book older than this at dispatch counts as not valid; None = the book's own state decides
    touch_slack_bps: float | None = None      # cap rule touch_slack (profile execution.hedge.cap): each hedge attempt is capped at the hedge venue's CURRENT touch moved against us by this many bps; None = the cap is the opportunity's price
    cap_basis: str = "touch"                  # owner 12 Nov: what the touch_slack cap starts from. "touch" (default, today's rule) = the hedge venue's touch; "size_vwap" = the VWAP the hedge size would get on that book now (touch when the book cannot cover the size), plus the same slack
    size_aware: bool = False                  # owner 12 Nov: cap rule size_aware (touch_slack stays the default): the cap starts from the level the hedge size reaches on the view book (EMS note, price-cap construction)
    max_slip_bps: float = 15.0                # size_aware: the absolute limit beyond the touch (ASSUMED)
    depth_short_flag: bool = False            # coordinator queue item 2 (owner 3 Dec, Option 2 B02-1; OFF): size_aware on a 2+-level book covering less than the size is counted (hedge_cap_depth_short) and the event says depth_short
    vol_k: float = 0.0                        # size_aware: the volatility/latency term k * short_vol_bps * sqrt(latency_s); k = 0 (ASSUMED) switches it off
    latency_s: float = 0.0                    # size_aware: the hedge latency the volatility term scales with
    dynamic_cap_table: Any = None             # Phase 3 C1 mechanism: cap dynamic's FITTED table (ems.layer.DynamicCapTable); None = not cap dynamic. Refused at runtime while absent
    dust_carry: str = "off"                   # owner 16 Nov: "next_hedge" = a hedge chunk below the hedge venue's minimum is carried in a signed balance per (venue, instrument) and added to the next hedge; "off" (default) = the old refusal
    dust_alarm_after_s: float = 60.0          # ASSUMED (owner 16 Nov): carried dust older than this raises HEDGE_DUST_ALARM once (it never blocks new risk)
    dust_max_notional_usdt: float | None = None   # F06 (owner 20 Nov): aggregate dust cap, USDT per direction over every venue and instrument (same instrument netted across venues); None = no cap (ASSUMED placeholder 50)
    late_fill_after_close: str = "refuse"     # F06 c (owner 20 Nov): "reopen" = a fill reported for an order of a CLOSED plan (cumulative above what was booked; a cancel confirmed at a lower fill, then the fill) is booked, the plan reopens and the ordinary hedge runs; "refuse" (default) = the old CLOSED_PLAN_UPDATE_REJECTED and raise
    dust_max_age_s: float | None = None       # F06 (owner 20 Nov): carried dust older than this reaches the bound too; None = no age bound (ASSUMED placeholder 300)
    dust_bound_rule: str = "latch"            # Phase 2 F06 change (owner 20 Nov): "latch" (default, v1_16) = the age bound stops new quotes like the notional bound; "aggregate" = the age bound is an alarm only (DUST_AGE_REACHED), only the aggregate notional bound stops new risk, a quote whose hedge REDUCES the carried dust still goes out, carried dust is an end-of-session open item
    calibration_label: str = "DECISION_PENDING_CALIBRATION"
    # 9B (owner 25 Nov, via the coordinator: "close these open cases"; C5): scheduled hedge slices. "fast" (default) = today's single hedge per maker fill and every field below unused. capped_chunks / slices:
    # the hedge of a maker fill is cut by ems.venue_selector.hedge_schedule and each piece opens as an ORDINARY hedge chain when it is due (same cap, retries, unwind and residual clock), see OMS._hedge_schedule_*.
    # The parameters are the profile's execution.hedge.schedule_* keys (no number is invented here). schedule_round_trip_s is required; schedule_breaker_net_exposure_s is the breaker's net-exposure limit
    # (None = no breaker in this run). A schedule that cannot finish inside min(residual clock, breaker limit) is refused for that fill and the fill is hedged fast (HEDGE_SCHEDULE_REFUSED).
    schedule: str = "fast"
    schedule_chunk_qty: float | None = None
    schedule_chunk_interval_s: float = 0.0
    schedule_slices: int | None = None
    schedule_horizon_s: float | None = None
    schedule_kappa_h: float = 0.0
    schedule_round_trip_s: float | None = None
    schedule_breaker_net_exposure_s: float | None = None
    # D4 (owner 26 Nov "Yes, build D4"): the split hedge. Empty (default) = today's single hedge venue per plan and every split rule unused. ((venue, instrument_id), ...) = the profile's
    # execution.routing.split.hedge_venues: the hedge of a maker fill is cut across them by ems.venue_selector.split_hedge (each piece an ordinary hedge chain bound to its venue), with ONE parent residual
    # settled by settle_split_hedge, see OMS._hedge_split_*. split_groups: ((venue, group), ...), the profile's correlation_groups (empty: only the same-cause rule).
    split_venues: tuple = ()
    split_groups: tuple = ()
    split_walk_cost: bool = False            # SOR AND DESK ORDER (owner 5 Dec) part 2: split.walk_cost true = the leftover goes to venues in book-walk order at the child's size (split_hedge walk_cost); false = touch order
    split_max_notional: tuple = ()           # EMS 4 Dec step 11: ((venue, USDT), ...), each split venue's notional limit for one hedge order (hedge_venues[].max_notional); empty = no limit, as before
    # Build instructions of 7 Dec, Steps 3c and 3d (execution.hedge.full_book_cost; "off" in every profile): "record" = every hedge chain writes one HEDGE_CHAIN_BOOK_COST ledger row (the walk of its size
    # over every venue's book but the maker's, inside each venue's cap, with refusal reasons). Record only: no order, price, size or route reads it.
    full_book_cost: str = "off"
    # Step 5d (execution.hedge.cost_estimate; "off" in every profile): "record" = the same row carries an `estimate` block (static walk, fee, arrival-cost quantiles from cost_table, impact,
    # latency used, confidence). cost_table: an ems.layer.DynamicCapTable read for its arrival rows alone (None = every arrival field says missing). cost_table_max_age_s: the fit data older
    # than this is "stale" (ASSUMED 30 days, 7 Dec). Record only: an estimate never loosens a limit, because nothing reads it.
    cost_estimate: str = "off"
    cost_table: Any = None
    cost_table_max_age_s: float = 30 * 86400.0
    capital_rate_bps_per_day: float | None = None   # 8 Dec gaps, batch 5: the capital cost of the estimate (execution.hedge.capital_rate_bps_per_day); None = the field says missing
    # Step 7 (execution.hedge.plan_choice; "off" in every profile): "shadow" = at every hedge decision the candidate plans (each venue alone, all together, each price cap, one shot or chunks) are
    # scored by ems.venue_selector.split_hedge(plans=...) and written beside what was done (the HEDGE_CHAIN_BOOK_COST row; the hash-chained route record under routing.mode shadow); nothing that
    # trades reads it. "enforce" (a TEST profile only; the session refuses it elsewhere) = when the winner is the fixed hedge venue alone in one shot, its price cap tightens the hedge child's cap
    # (never loosens it); any other winner falls back to the fixed pair. plan: the profile's execution.hedge.plan block (caps_bps, chunks, chunk_interval_s, deadline_s, weights), all ASSUMED.
    plan_choice: str = "off"
    plan: Any = None
    # Step 7d (execution.hedge.ioc_policy; "off" in every profile): the latency-aware IOC cap of ems.ioc_policy (through ems.ioc_runtime.IocRuntime, the object the old engine built) on the session
    # hedge path. "shadow" = each hedge attempt records the limit the policy would send (HEDGE_CAP_IOC_POLICY); "enforce" (TEST profile only) = the child's limit is the policy's, never looser
    # than the cap rule's. ioc: the IocRuntime (None = off).
    ioc_policy: str = "off"
    ioc: Any = None
    # Optimal-execution order of 11 Dec (execution.hedge.adaptive_schedule; "off" in every profile): the hedge-leg controller. "shadow" = at each maker fill's hedge decision one HEDGE_ADAPTIVE row
    # records the child venue_selector.adaptive_child would send (outright risk, eta from the hedge book, the 30 s sigma of the hedge mid, lambda from T0, eta0, sigma0) beside what was sent; nothing
    # sent changes. "enforce" (TEST profiles only; the session refuses it elsewhere) = the hedge of each maker fill is sent as the controller's children, re-solved at every decision from what is
    # left, each an ordinary capped IOC chain, the last at or before the hedge deadline (min of the residual clock, the breaker's net-exposure limit and the parent's hedge deadline, less one
    # round trip). adaptive_settings: the profile's execution.hedge.adaptive_schedule_settings. adaptive_breaker_net_exposure_s: the breaker's limit as the session passes it (None = no breaker).
    adaptive_schedule: str = "off"
    adaptive_settings: Any = None
    adaptive_breaker_net_exposure_s: float | None = None


class IllegalHedgeTransition(ValueError):
    """A move the table does not allow, or one that lacks the evidence its rule needs. A bug in the caller, never absorbed."""


QUERY_RESULTS = ("found_executed", "found_partial", "found_live", "not_found", "failed")


@dataclass
class HedgeLifecycle:
    """One hedge chain: the state, its history and the figures the specification wants per event."""

    chain_id: str
    exposure_qty: float                          # base quantity the hedge must close (the filled quantity of the maker)
    retry_limit: int                             # configurable; labelled DECISION_PENDING_CALIBRATION by the caller (no production value is invented here)
    unwind_attempt_limit: int
    max_residual_age_s: float | None = None      # the residual-exposure limit; None means not set (the caller says so in the run record)
    query_attempt_limit: int = 3
    state: HedgeState = HedgeState.MAKER_FILLED
    opened_ts: float = 0.0
    hedged_qty: float = 0.0
    unwound_qty: float = 0.0
    retries: int = 0
    unwind_attempts: int = 0
    query_failures: int = 0
    timeouts: int = 0
    partial_fills: int = 0
    reject_labels: list[str] = field(default_factory=list)
    retry_intervals_s: list[float] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    outcome: str = ""
    exposure_closed_ts: float | None = None
    _last_reject_retry_permitted: bool | None = None
    _last_reject_ts: float | None = None
    _retry_origin: float | None = None
    _query_result: str | None = None
    # D4 split: the chain's own hedge venue, contract and planned price (the venue's touch when the split was made). Empty = the plan's hedge spec decides (every chain outside a split); written to the
    # snapshot and the record only when set, so every existing plan store and report is unchanged.
    venue: str = ""
    instrument_id: str = ""
    planned_limit: str = ""

    @property
    def residual_qty(self) -> float:
        return max(0.0, self.exposure_qty - self.hedged_qty - self.unwound_qty)

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    @property
    def residual_exposure_duration_s(self) -> float | None:
        """From the maker fill until the exposure was closed (hedged or unwound); None while it is still open."""
        return None if self.exposure_closed_ts is None else self.exposure_closed_ts - self.opened_ts

    def residual_age_breached(self, now_ts: float) -> bool:
        return (self.max_residual_age_s is not None and self.exposure_closed_ts is None and self.residual_qty > 1e-12
                and now_ts - self.opened_ts > self.max_residual_age_s)

    def note_reject(self, ts: float, label: str, retry_permitted: bool) -> None:
        """Record a classified reject; it is what a later RETRYING move is checked against."""
        self.reject_labels.append(label)
        self._last_reject_retry_permitted = bool(retry_permitted)
        self._last_reject_ts = ts

    def note_query(self, result: str) -> None:
        if result not in QUERY_RESULTS:
            raise IllegalHedgeTransition(f"chain {self.chain_id}: unknown query result {result!r}")
        self._query_result = result
        if result == "failed":
            self.query_failures += 1

    def move(self, to: HedgeState, ts: float, reason: str = "", *, filled_qty: float | None = None, unwound_qty: float | None = None) -> None:
        """The only way the state changes. Raises on an illegal move or one missing its evidence."""
        frm = self.state
        if to not in TRANSITIONS[frm]:
            raise IllegalHedgeTransition(f"chain {self.chain_id}: illegal transition {frm.value} -> {to.value}")
        if to is _H.RETRYING:
            if frm is _H.UNKNOWN:
                if self._query_result != "not_found":
                    raise IllegalHedgeTransition(f"chain {self.chain_id}: UNKNOWN -> RETRYING needs a venue query that did not find the order (got {self._query_result!r})")
            elif frm is _H.REJECTED and not self._last_reject_retry_permitted:
                raise IllegalHedgeTransition(f"chain {self.chain_id}: the last reject does not permit a retry")
            if self.retries >= self.retry_limit:
                raise IllegalHedgeTransition(f"chain {self.chain_id}: retry limit {self.retry_limit} reached")
        if to is _H.UNWINDING:
            if self.unwind_attempts >= self.unwind_attempt_limit:
                raise IllegalHedgeTransition(f"chain {self.chain_id}: unwind budget {self.unwind_attempt_limit} used up")
        if to is _H.FAILED and frm is _H.UNKNOWN and self.query_failures < self.query_attempt_limit:
            raise IllegalHedgeTransition(f"chain {self.chain_id}: UNKNOWN -> FAILED only after {self.query_attempt_limit} failed venue queries (have {self.query_failures})")
        if to is _H.SUBMITTED and frm is _H.UNKNOWN and self._query_result not in ("found_live", "found_partial"):
            raise IllegalHedgeTransition(f"chain {self.chain_id}: UNKNOWN -> SUBMITTED means the venue has the order live; the query said {self._query_result!r}")
        if frm is _H.UNKNOWN and to in (_H.HEDGED, _H.PARTIALLY_FILLED):
            wanted = {"found_executed": _H.HEDGED, "found_partial": _H.PARTIALLY_FILLED}.get(self._query_result or "")
            if to is not wanted:
                raise IllegalHedgeTransition(f"chain {self.chain_id}: UNKNOWN -> {to.value} does not follow from the query result {self._query_result!r}")
        if to is _H.REJECTED and frm is _H.UNKNOWN and self._query_result != "not_found":
            raise IllegalHedgeTransition(f"chain {self.chain_id}: UNKNOWN -> REJECTED needs the venue to say it does not know the order")
        hedged, unwound = self.hedged_qty, self.unwound_qty
        if filled_qty is not None:
            if filled_qty < hedged - 1e-12 or filled_qty > self.exposure_qty + 1e-9:
                raise IllegalHedgeTransition(f"chain {self.chain_id}: hedged quantity {filled_qty} outside [{hedged}, {self.exposure_qty}]")
            hedged = filled_qty
        if unwound_qty is not None:
            if unwound_qty < unwound - 1e-12:
                raise IllegalHedgeTransition(f"chain {self.chain_id}: unwound quantity {unwound_qty} below the {unwound} already unwound")
            unwound = unwound_qty
        if hedged + unwound > self.exposure_qty + 1e-9:
            raise IllegalHedgeTransition(f"chain {self.chain_id}: hedged {hedged} + unwound {unwound} exceed the exposure {self.exposure_qty}")
        residual = max(0.0, self.exposure_qty - hedged - unwound)
        if to is _H.RECONCILED and frm is not _H.FAILED and residual > 1e-9:
            raise IllegalHedgeTransition(f"chain {self.chain_id}: RECONCILED with an open residual of {residual} (only the operator reset from FAILED may close one)")
        if to is _H.HEDGED and residual > 1e-9:
            raise IllegalHedgeTransition(f"chain {self.chain_id}: HEDGED with a residual of {residual}")
        # every check passed: nothing above changed the chain, everything below does
        if to is _H.PARTIALLY_FILLED and hedged > self.hedged_qty + 1e-12:
            self.partial_fills += 1
        self.hedged_qty, self.unwound_qty = hedged, unwound
        if to is _H.RETRYING:
            self.retries += 1
        if to is _H.UNWINDING:
            self.unwind_attempts += 1
        if to is _H.UNKNOWN:
            self.timeouts += 1
            self._query_result = None
        retry_interval = None
        if to is _H.RETRYING:
            self._retry_origin = self._last_reject_ts if frm is _H.REJECTED and self._last_reject_ts is not None else ts       # when the failure was known
        elif to is _H.SUBMITTED and frm is _H.RETRYING and self._retry_origin is not None:
            retry_interval = ts - self._retry_origin                                    # failure known -> retry sent: the retry interval
            self.retry_intervals_s.append(retry_interval)
        if to in (_H.HEDGED, _H.RECONCILED) and self.exposure_closed_ts is None:
            self.exposure_closed_ts = ts
        if to in (_H.HEDGED, _H.RECONCILED, _H.FAILED):
            self.outcome = ({_H.HEDGED: "hedged", _H.FAILED: "failed_alarm"}[to] if to is not _H.RECONCILED
                            else (self.outcome if self.outcome.endswith("reconciled") else (self.outcome or "unwound") + "_reconciled"))
        self.events.append({"ts": ts, "from": frm.value, "to": to.value, "reason": reason, "hedged_qty": self.hedged_qty, "residual_qty": self.residual_qty,
                            "retries": self.retries, "retry_interval_s": retry_interval, "reject_label": self.reject_labels[-1] if self.reject_labels else "",
                            "timeouts": self.timeouts, "partial_fills": self.partial_fills})
        self.state = to

    _SNAP = ("chain_id", "exposure_qty", "retry_limit", "unwind_attempt_limit", "max_residual_age_s", "query_attempt_limit", "opened_ts", "hedged_qty", "unwound_qty",
             "retries", "unwind_attempts", "query_failures", "timeouts", "partial_fills", "reject_labels", "retry_intervals_s", "outcome", "exposure_closed_ts")

    def snapshot(self) -> dict[str, Any]:
        """Everything needed to rebuild the chain after a restart (OMS03: the OMS persists this after every move)."""
        d = {k: getattr(self, k) for k in self._SNAP}
        d.update(state=self.state.value, last_reject_retry_permitted=self._last_reject_retry_permitted, last_reject_ts=self._last_reject_ts, query_result=self._query_result,
                 retry_origin=self._retry_origin,
                 events=list(self.events))
        if self.venue:
            d.update(venue=self.venue, instrument_id=self.instrument_id, planned_limit=self.planned_limit)
        return d

    @classmethod
    def restore(cls, snap: dict[str, Any]) -> "HedgeLifecycle":
        c = cls(**{k: snap[k] for k in ("chain_id", "exposure_qty", "retry_limit", "unwind_attempt_limit", "max_residual_age_s", "query_attempt_limit", "opened_ts")})
        for k in cls._SNAP[7:]:
            setattr(c, k, list(snap[k]) if isinstance(snap[k], list) else snap[k])
        c.state = HedgeState(snap["state"])
        c._last_reject_retry_permitted, c._last_reject_ts, c._query_result = snap["last_reject_retry_permitted"], snap["last_reject_ts"], snap["query_result"]
        c._retry_origin = snap.get("retry_origin")
        c.events = list(snap["events"])
        c.venue, c.instrument_id, c.planned_limit = snap.get("venue", ""), snap.get("instrument_id", ""), snap.get("planned_limit", "")      # D4: absent in every snapshot outside a split
        return c

    def as_record(self) -> dict[str, Any]:
        return {"chain_id": self.chain_id, "state": self.state.value, "outcome": self.outcome, "exposure_qty": self.exposure_qty, "hedged_qty": self.hedged_qty,
                "retries": self.retries, "retry_intervals_s": list(self.retry_intervals_s), "reject_labels": list(self.reject_labels), "timeouts": self.timeouts,
                "partial_fills": self.partial_fills, "unwind_attempts": self.unwind_attempts, "query_failures": self.query_failures,
                "residual_exposure_duration_s": self.residual_exposure_duration_s, "events": len(self.events),
                **({"venue": self.venue, "instrument_id": self.instrument_id} if self.venue else {})}


def hedge_state_of_plan(state: PlanState) -> HedgeState | None:
    return PLAN_TO_HEDGE.get(state)


def hedge_states_of_intent(state: str) -> tuple[HedgeState, ...]:
    return INTENT_TO_HEDGE.get(getattr(state, "value", state), ())
