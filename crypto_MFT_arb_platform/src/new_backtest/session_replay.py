"""Session replay (Phase D, step D5): the replay driver and result adapter for `runtime: session`.

The arb strategy runs on the core `TradingSession` behind the `QueueAwareVenueAdapter`, fed by the canonical feed converter. This file only DRIVES (feed, per-venue market state,
adapters, result files); every rule it uses lives in `crypto_stat_arb` (config from the profile, the session, the gate, the invalid-book policy, the queue adapter, the strategy
shim). Its replay loop retires with the backtester's in Phase F.

Order of work for one market event (the same for every venue):
  1. a book whose resync wait is over is resynced FIRST (session.resync_if_due), from the feed's own state at that time;
  2. the core book applies the event;
  3. the per-venue float `VenueState` (owned here, shared with the strategy and the adapters) reads the float mirror of the core book;
  4. `TradingSession.on_event(apply_book=False)`: gate, OMS, strategy, dispatch.
A trade print reaches the venue state first and then the session's trade hook (queue fills come from prints only).

Differences from the backtester's loop, recorded in the manifest (nothing here pretends to be the same loop). Timing IS shared since 9 Nov: the profile's timing block (latency preset, floors, jitter) drives
the feed delay, the clock and every order delay through `Timelines` / `TimelinesLatencyModel`, and the venue-truth books are built here (`TruthBooks`) for taker arrivals and PostOnly checks. What the session runtime still LACKS
(owner audit 10 Nov; each item has a Phase E step in the plan): E0 the ems/ layer (S0 repricing `decide_reprice`, the tactic switch, PASSIVE placements, risk gate, pairing, venue selector never reach this path); E1 the maker order
lifetime as a TIMER (`oms.order_lifetime_ns` exists and fires only when a market event or `tick` advances the OMS clock); E2 hedge-fault injection is built and opt-in (hedge_fault_injection=True: outage_on_fill on the hedge venue with ghost hedge, the thinned hedge book (hedge_thin_book; partial_prob is refused); the other fault kinds are refused; the fault presets and the other conditional scenarios do not run here); E3 the participation cap and the size sweep; the circuit breaker is wired (on through profile_safety for v1_9 and later; W12 note 3 Dec: this docstring said it was not); the
backtester's own margin step (the core margin engine replaces it). A book that ends a message crossed is invalidated by the core (the backtester repairs it), and the sequence numbers are SYNTHETIC. Parity is explained, not forced (prompt, PHASE D).
"""
from __future__ import annotations

import functools
import gzip
import json
import dataclasses
from array import array
from collections import Counter, deque
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from crypto_stat_arb.config import book_gate_rule_from_profile, check_real_order_profile, config_from_raw, profile_lifecycle, dislocation_from_profile, feed_health_config_report, feed_health_from_profile, hedge_dust_fields, hedge_lag_cap_from_profile, order_gateway_from_profile, private_first_from_profile, raw_config_from_profile, session_limits_from_profile
from crypto_stat_arb.derivatives import DerivativeTicker
from crypto_stat_arb.metrics import regime_sample
from crypto_stat_arb.ems.layer import hedge_policy_fields
from crypto_stat_arb.execution import DispatchPolicy, ExecutionEventType, OrderAction, ThrottleAction
from crypto_stat_arb.hedge_lifecycle import HedgePolicy
from crypto_stat_arb.models import EventType, MarketEvent, TradeEvent
from crypto_stat_arb.session import ExecutionMode, TradingSession
from crypto_stat_arb.ems.venue_selector import SplitVenue, split_single_venue
from crypto_stat_arb.simulation.impact import CurveImpact, DisplayedDepthImpact, ImpactOverlay, OwnTakeLedger
from crypto_stat_arb.simulation.order_book import float_mirror
from crypto_stat_arb.simulation.queue_adapter import QueueAwareVenueAdapter, SimulatedVenueFeeder, reprice_core_book
from crypto_stat_arb.simulation.venue_state import VenueState
from crypto_stat_arb.strategies.arb_strategy import ArbSessionStrategy, CrossVenueArbStrategy

from .canonical_feed import CanonicalFeed
from .config import core_fee_specs, make_venues
from .cross_venue_feed import CrossVenueFeed
from .backtester import _preflight_override
from .fill_engine import MakerExecutor
from .fill_model import EmpiricalFillModel
from .latency_model import LatencyBook
from .timing import FixedOffsetAligner, Timelines, TimelinesLatencyModel, TruthBooks, dead_feed_blocks
from .event_loader import BOOK, DELTA, delta_fields, files_read, note_file_read, reset_files_read, snapshot_levels
from .order_book import OrderBook

# The dated price grid per dataset (the Phase B data checks' ticks) and the quantity step. The step is ASSUMED: no instrument master is stored for these datasets (lot NOT_MEASURED).
DATED_TICKS = {"2022": {"bybit": 0.005, "binance": 0.001}, "2024": {"bybit": 0.001, "binance": 0.001},
               "2026": {"bybit": 0.01, "binance": 0.01}}          # 2026: the published rules of 8 Nov 2026 (config/instrument_rules_solusdt_perp.json), checked against the recorded 2026-10-29 books
_RULES_FILE = __import__("crypto_stat_arb.release", fromlist=["platform_dir"]).platform_dir() / "config" / "instrument_rules_solusdt_perp.json"  # R1 (NEW SDK BUILD)


def published_rules() -> dict:
    """The venues' PUBLISHED CURRENT SOLUSDT perpetual rules (lot step, minimum quantity, tick), fetched from their public exchange-info endpoints on 8 Nov 2026 with the source and date in the file
    (REF03/REF04). Current, not historical: the data's own grid is the dated tick above; the lot steps of the data dates are not published, so the current steps are applied and labelled so."""
    return json.loads(_RULES_FILE.read_text())


def quantity_steps(venues=None) -> dict[str, float]:
    """Every filed venue's lot step; with `venues` (three-venue replay, owner 3 Dec), only those, in the file's order, and a venue with no filed row is refused (never guessed)."""
    rows = published_rules()["venues"]
    if venues is not None:
        missing = [v for v in venues if v not in rows]
        if missing:
            raise ValueError(f"no published instrument rules filed for {missing} in {_RULES_FILE.name} (a venue's tick and lot are read from its public endpoint, never typed in)")
        rows = {v: r for v, r in rows.items() if v in tuple(venues)}
    return {v: float(row["quantity_step"]) for v, row in rows.items()}


def venue_ticks(ticks: dict[str, float], venues, start_date: str) -> dict[str, float]:
    """Three-venue replay (owner 3 Dec): `ticks` (the dated grid of the two original venues) plus OKX's, which is the PUBLISHED tick of the filed rules: OKX is recorded only from December 2026, when
    those rules are current. OKX in an earlier dataset is refused. Without OKX in `venues`: `ticks` itself, unchanged."""
    if "okx" not in tuple(venues) or "okx" in ticks:
        return ticks
    if start_date[:4] != "2026":
        raise ValueError(f"OKX has no dated tick for {start_date}: OKX is recorded from December 2026 only")
    rows = published_rules()["venues"]
    if "okx" not in rows:
        raise ValueError(f"no published OKX instrument rules filed in {_RULES_FILE.name} (OKX's tick and lot are read from its public instruments endpoint, never typed in)")
    return {**ticks, "okx": float(rows["okx"]["tick_size"])}
_NS = 1_000_000_000


def dated_ticks(start_date: str) -> dict[str, float]:
    return dict(DATED_TICKS[start_date[:4]])


class TracedRejects(dict):
    """A reject counter that also records WHEN each reject happened: (evaluation time, reason). Observation only (owner 10 Nov, the event reconciliation): the strategy increments the same keys as ever; the trace is read by the
    reconciliation wrapper and by nothing else. Enabled by `trace_rejects` on the run config; off by default."""

    def __init__(self, base: dict, strategy, sink: list) -> None:
        super().__init__(base)
        self._strategy, self._sink = strategy, sink

    def __setitem__(self, key, value) -> None:
        if value > self.get(key, 0):
            self._sink.append((getattr(self._strategy, "last_eval_ts", None), key))
        super().__setitem__(key, value)


class RecordingQuality:
    """W12 item 6 (owner 2 Dec), REPORT ONLY (session command --recording-quality; off: nothing is built or written): the recording's REAL sequence gaps and the preflight's book checks over the
    recorded books. Sequence rule per venue: Bybit, a delta's update id (sequence_start) is the last one plus one; Binance, a delta's `pu` (native) equals the last `u`; a snapshot restarts the
    chain, and the first delta after it starts it. Book checks: quality_preflight's own accumulator (price jumps, wide spreads, invalid levels, crossed and stale books at snapshots) plus a book
    crossed at the end of a delta message. Recorded quality_flags are counted as written. It changes no decision and blocks nothing."""

    def __init__(self) -> None:
        from .quality_preflight import _BookAccumulator
        self._acc_cls = _BookAccumulator
        self.books: dict = {}
        self.last: dict = {}
        self.seq: dict = {}
        self.flags: Counter = Counter()

    def observe(self, event) -> None:
        kind = getattr(getattr(event, "event_type", None), "value", None)
        if kind not in ("BOOK_SNAPSHOT", "BOOK_DELTA"):
            return
        venue = event.venue
        row = self.seq.setdefault(venue, {"snapshots": 0, "deltas_checked": 0, "gaps": 0, "first_gaps_ns": []})
        acc = self.books.setdefault(venue, self._acc_cls())
        ts = event.receive_ts_ns / 1e9
        for flag in getattr(event, "quality_flags", ()) or ():
            self.flags[f"{venue}:{flag}"] += 1
        if kind == "BOOK_SNAPSHOT":
            row["snapshots"] += 1
            self.last[venue] = ("snapshot", event.sequence)
            acc.apply_snapshot([[float(l.price), float(l.quantity)] for l in event.bids], [[float(l.price), float(l.quantity)] for l in event.asks], ts)
            return
        prev = self.last.get(venue)
        native = getattr(event, "native", None) or {}
        if prev is not None and prev[0] == "delta":
            row["deltas_checked"] += 1
            if "pu" in native:
                gap = int(native["pu"]) != int(prev[1])
            elif "prevSeqId" in native:                      # OKX (three-venue replay): a delta's prevSeqId equals the last seqId
                gap = int(native["prevSeqId"]) != int(prev[1])
            else:
                start = getattr(event, "sequence_start", None)
                gap = start is not None and int(start) != int(prev[1]) + 1
            if gap:
                row["gaps"] += 1
                if len(row["first_gaps_ns"]) < 20:
                    row["first_gaps_ns"].append(event.receive_ts_ns)
        self.last[venue] = ("delta", int(native["u"]) if "u" in native else event.sequence)
        for side, levels in (("bid", event.bids), ("ask", event.asks)):
            for l in levels:
                acc.apply_delta(side, float(l.price), float(l.quantity), "modify", ts)
        if acc.bids and acc.asks and max(acc.bids) >= min(acc.asks):
            row["crossed_after_delta_message"] = row.get("crossed_after_delta_message", 0) + 1

    def report(self) -> dict:
        checks = ("price_jumps", "wide_spreads", "invalid_levels", "crossed_books", "stale_intervals", "events")
        return {"label": "REPORT ONLY (W12 item 6): the recording's real sequence gaps and the preflight book checks; nothing is blocked",
                "sequence_rule": "BYBIT: sequence_start = last update id + 1; BINANCE: native pu = last u; " + ("OKX: native prevSeqId = last seqId; " if "OKX" in self.seq else "") + "a snapshot restarts the chain",
                "sequence": {v: dict(r) for v, r in sorted(self.seq.items())},
                "book_checks": {v: {c: getattr(a, c) for c in checks} for v, a in sorted(self.books.items())},
                "recorded_quality_flags": dict(sorted(self.flags.items()))}


class _RecordedTruthEvent:
    """W12 item 2a: a recorded core event as the truth books read one (venue by its feed name, exchange and receive times in seconds); `core` is the event itself."""
    __slots__ = ("core", "venue", "exchange_ts", "receive_ts")

    def __init__(self, core, venue):
        self.core, self.venue = core, venue
        ets = getattr(core, "exchange_ts_ns", None)
        self.exchange_ts = ets / 1e9 if ets else None
        self.receive_ts = getattr(core, "receive_ts_ns", 0) / 1e9


def truth_apply_recorded(w, tb) -> None:
    """W12 item 2a: one recorded book event into a venue-truth book, stamped at its exchange time (the receive time when none); prints and derivatives change no book."""
    core = w.core
    kind = getattr(getattr(core, "event_type", None), "value", None)
    ts = w.exchange_ts if w.exchange_ts is not None else w.receive_ts
    if kind == "BOOK_SNAPSHOT":
        bids, asks = [[float(l.price), float(l.quantity)] for l in core.bids], [[float(l.price), float(l.quantity)] for l in core.asks]
        if bids and asks:
            tb.apply_snapshot(bids, asks, ts)
    elif kind == "BOOK_DELTA":
        for side, levels in (("bid", core.bids), ("ask", core.asks)):
            for l in levels:
                tb.apply_delta(side, float(l.price), float(l.quantity), "modify", ts)


def recorded_truth_stream(truth, events, feed_venue_of, window_s: float):
    """W12 item 2a: the recorded core events, in receive order, with the truth books held a look-ahead window ahead (the research path's `_with_truth`); yields the core events unchanged."""
    from collections import deque
    other = "__not_a_truth_venue__"
    truth.ahead.setdefault(other, deque())

    def wrapped():
        for ev in events:
            venue = feed_venue_of(getattr(ev, "venue", "")) if getattr(ev, "venue", None) else None
            yield _RecordedTruthEvent(ev, venue if venue in truth.books else other)
    for w in truth.with_lookahead(wrapped(), window_s):
        if w.venue in truth.books:
            truth.sync_event(w)
        else:
            truth.ahead[other].clear()
        yield w.core


def profile_safety_values(profile: dict, profile_safety: bool, layer_risk_mode: str | None = None, breaker_config=None):
    """The layer risk mode and the circuit breaker a session runs with (owner 13 Nov). With `profile_safety` they are the PROFILE's own: `execution.risk_reservation` (mandatory: enforce) and the `breaker`
    block. Without it: count and no breaker (every replay before 13 Nov). An explicit value always wins. Returns (layer_risk_mode, breaker_config)."""
    if layer_risk_mode is None:
        layer_risk_mode = str(((profile.get("execution") or {}).get("risk_reservation")) or "count") if profile_safety else "count"
        if layer_risk_mode == "off":
            layer_risk_mode = "count"
    if profile_safety and breaker_config is None and profile.get("breaker"):
        from crypto_stat_arb.circuit_breaker import CircuitBreakerConfig
        b = profile["breaker"]
        breaker_config = CircuitBreakerConfig(consecutive_failures=b["consecutive_failures"], failure_rate_window_n=b["failure_rate_window_n"], failure_rate_thresh=b["failure_rate_thresh"],
                                              trip_on_failed_unwind=b["trip_on_failed_unwind"], net_exposure_s=b["net_exposure_s"], unknown_order_s=b["unknown_order_s"],
                                              trip_on_gateway_down=b["trip_on_gateway_down"], heartbeat_timeout_s=b["heartbeat_timeout_s"], tripped_unwind_retries=b["tripped_unwind_retries"],
                                              pause_on_gateway_down_when_flat=True,      # a gateway silent while flat PAUSES (see the comment below)
                                              **({"count_per_maker_order": True} if b.get("count_per_maker_order") else {}),      # owner 3 Dec (coordinator decision 1, OFF)
                                              **({"simulated_operator_reset_s": float(b["simulated_operator_reset_s"])} if b.get("simulated_operator_reset_s") is not None else {}))      # owner 5 Dec (labelled simulated reset, backtest only; absent = None = a trip stays)
        # (pause_on_gateway_down_when_flat:) a gateway silent while flat PAUSES (resumes by itself); with exposure it TRIPS (manual reset): the replay's setting, not a profile key
    return layer_risk_mode, breaker_config


def profile_safety_default(profile: dict) -> bool:
    """Whether a profile is run with its OWN safety values (its breaker block, its layer risk mode) when the caller does not say: v1_9 and later, the profiles that carry the 13 Nov production
    limits, recognised by `hedge_faults.silent_carry_bound: below_one_lot` (a real-orders requirement no earlier profile meets). Earlier profiles keep the replay's defaults (count, no breaker), so
    their paper sessions match their replays. The day-1 run wrappers pass the same choice by profile name; a paper session reads it here."""
    return str((profile.get("hedge_faults") or {}).get("silent_carry_bound", "")) == "below_one_lot"


RESTART_POINTS = ("before_send", "after_send", "fill_before_hedge")


class ProcessKilled(Exception):
    """Step 2.4: the replay's process dies here (raised by a restart hook; caught by the event loop, which starts a new process)."""


def parse_restart_at(value: str | None) -> tuple[str, int] | None:
    """Step 2.4: None or "" = off; "never" = a plan store and no kill (the uninterrupted arm); "<point>:N" = the kill at the N-th time the point is reached (N >= 1), point in RESTART_POINTS."""
    if not value:
        return None
    if value == "never":
        return ("never", 0)
    point, _, n = value.partition(":")
    if point not in RESTART_POINTS or not n.isdigit() or int(n) < 1:
        raise ValueError(f"--restart-at must be never or <point>:N with point in {RESTART_POINTS} and N >= 1, got {value!r}")
    return (point, int(n))


def profile_session_rules(config, profile: dict, names: dict, *, hedge_policy, latency_model, layer_risk_mode: str, breaker_config, layer_route_mode: str = "count") -> dict:
    """W2a (owner 17 Nov): the TradingSession arguments that are RULES OF THE PROFILE, in one place, for the replay (`SessionReplay`) and the paper session (`live_paper_setup`) alike. Nothing here
    depends on where the events come from. A new profile rule is added HERE, once."""
    return {
        "dispatch_policy": DispatchPolicy.FILL_TRIGGERED, "maker_venues": tuple(names[v] for v in config.arb.maker_venues), "latency_model": latency_model, "hedge_policy": hedge_policy,
        "gate_on_every_event": True,          # owner 9 Nov (D7d): the session runtime is v1_5 and later; the gate is evaluated on every event, as the live service does
        "layer_route_mode": layer_route_mode, "breaker_config": breaker_config,      # owner 12 Nov (2k): the circuit breaker, off unless a config is passed
        "execution_config": getattr(config, "execution", None),      # owner 13 Nov: the layer (and so the manifest) carries the profile's own execution block, not the defaults
        "layer_risk_mode": layer_risk_mode,   # E0 step (c): count = the layer's base-ceiling gate only counts; enforce = it refuses before the OMS reserves anything
        "intent_journal": True,               # E0 step (a) (owner 10 Nov): the orders are journaled as layer intents next to the OMS plan; observation only
        "markout_horizons_s": tuple(config.markout_horizons_s),          # owner 9 Nov: forward markouts per fill, by venue and role (the core's MarkoutTracker)
        **({"markout_resolve": "exact"} if getattr(config, "markout_resolve", "touch_change") == "exact" else {}),      # W12 item 5 (OFF): only when set (identity)
        "feed_health": feed_health_from_profile(profile),             # W1 (owner 17 Nov): None (nothing built) for every profile without the block
        "dislocation": dislocation_from_profile(profile, float(config.arb.max_position_base)),      # W6 (owner decision 5): notify-only episodes; None for every profile without the block
        "session_limits": session_limits_from_profile(profile, float(config.arb.max_position_base)),      # owner 16 Nov (Order 3): None for every profile without the block
        **({"book_gate_rule": rule} if (rule := book_gate_rule_from_profile(profile)) is not None else {}),      # K3B phase 2 step 7 (owner 2 Dec, OFF): only when the profile sets it (identity)
    }


ROUTING_TEST_LIFECYCLE = "TEST"
ROUTING_TEST_LABEL = "mechanics only, inputs ASSUMED"


def replay_routing_mode_check(config, profile: dict | None) -> tuple[str | None, dict | None]:
    """(refusal, test label) for the replay's execution.routing.mode. dynamic_role and split are refused in a replay (D3 owner 25 Nov: live sessions only, no replay evidence of a dynamic route; the
    March data has no Binance depth, on-against-off economics on 29 Oct / 8 Nov are not allowed (run rule of 24 Nov), the maker model is ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED. D4 owner 26 Nov: the split
    hedge runs in a live session only; the two-venue recordings cannot carry it). Owner 3 Dec (client proof step 5a, decision (a)): a profile whose lifecycle is TEST may replay either mode, and every output
    of that run carries the label; every other profile keeps both refusals, and live sessions are not decided here. Pure."""
    mode = getattr(getattr(config, "execution", None), "routing_mode", "fixed")
    if mode not in ("dynamic_role", "split"):
        return None, None
    name = (profile or {}).get("name")
    life = profile_lifecycle(name)
    if life == ROUTING_TEST_LIFECYCLE:
        return None, {"mode": mode, "profile": name, "lifecycle": life, "label": ROUTING_TEST_LABEL,
                      "lifted_by": "owner 3 Dec (client proof 5a, decision (a)): TEST profiles only; every other profile and every live session keep the D3/D4 rule"}
    if mode == "dynamic_role":
        return "execution.routing.mode dynamic_role: refused in a replay (live sessions only; see session_replay.SessionReplay)", None
    return "execution.routing.mode split: refused in a replay (live sessions only; the recordings have two venues)", None


def own_take_query_marker(config, own_take_decisions: bool) -> str:
    """OWN-1 fix A (owner 6 Dec; switch own_take_query_marker, OFF): the validated value for the replay and paper alike. "always" (default, today) | "same_book". Refused with OWN-1 off (the query
    has no other reader) and for any other value."""
    value = getattr(config, "own_take_query_marker", "always")
    if value not in ("always", "same_book"):
        raise ValueError(f"own_take_query_marker must be 'always' (today) or 'same_book' (OWN-1 fix A), not {value!r}")
    if value != "always" and not own_take_decisions:
        raise ValueError("own_take_query_marker is read only by OWN-1's query: set own_take_decisions true, or leave it out")
    return value


class SessionReplay:
    """One replay on the session. `stream` is any iterable of `TimedEvent` built with `decimal_numbers=True` (the real feed or a synthetic list); consumed lazily."""

    def __init__(self, config, profile: dict, *, stream: Iterable | None = None, ticks: dict[str, float] | None = None, recorded: bool = False,
                 decompose_markouts: bool = False, mark_from_mid: bool = False, hedge_fault_injection: bool = False, hedge_thin_book: tuple = (), layer_risk_mode: str | None = None, reconcile_mode: str = "count", observations: bool = True, layer_route_mode: str = "count",
                 lifecycle_report: bool = False, regime_boundaries=None, breaker_config=None, profile_safety: bool = False, hedge_min_notional: float | None = None,
                 funding_rate_files: tuple = (), restart_at: str | None = None, restart_store: str | Path | None = None) -> None:
        if config.runtime != "session":
            raise ValueError("SessionReplay runs the session runtime only")
        refusal, self.routing_test_mode = replay_routing_mode_check(config, profile)
        if refusal:
            raise ValueError(refusal)
        if self.routing_test_mode:
            import sys
            print(f"ROUTING_TEST_MODE: {self.routing_test_mode['mode']} on TEST profile {self.routing_test_mode['profile']}: mechanics only, inputs ASSUMED", file=sys.stderr)
        self.config, self.profile = config, profile
        if ((getattr(config, "release_identity", None) or {}).get("lifecycle_flag")) == "ARCHIVED_PROFILE":      # owner 21 Nov (single-candidate item 2): said on every ARCHIVED replay; recorded in release_identity
            import sys
            print(f"ARCHIVED_PROFILE: {profile.get('name')} is ARCHIVED (not the candidate); its results are never candidate evidence", file=sys.stderr)
        # Safety switches from the PROFILE (owner 13 Nov): with profile_safety the layer risk gate runs in the profile's own mode (execution.risk_reservation, mandatory: enforce) and the circuit breaker is the profile's
        # `breaker` block, instead of the replay's own defaults (count, no breaker). An explicit layer_risk_mode / breaker_config still wins. Off (the default) = every earlier replay is unchanged.
        self.safety_from_profile: dict = {"profile_safety": profile_safety}
        layer_risk_mode, breaker_config = profile_safety_values(profile, profile_safety, layer_risk_mode, breaker_config)
        self.safety_from_profile.update(layer_risk_mode=layer_risk_mode, breaker=None if breaker_config is None else {k: v for k, v in dataclasses.asdict(breaker_config).items() if not (k == "count_per_maker_order" and v is False)},   # owner 3 Dec: the new switch only when on (identity)
                                        layer_route_mode=layer_route_mode, reconcile_mode=reconcile_mode,
                                        not_set_by_the_profile="layer_route_mode and reconcile_mode have no profile key (count); risk_gate_mode is off in the session")
        # Decomposed markouts (owner 11 Nov, the 09 Nov note): captured / adverse / M / fee / net per fill and horizon, from the replay's own fills, with the mid BEFORE the event that caused the fill
        # (m(t-)) and the mid in force at each horizon. Observation only; off by default, so no other run changes.
        # Lifecycle report by regime (owner 12 Nov, v1_9_TOLERANCES.md section D): off unless asked; one sample per second of the maker venue's view book (volatility, spread, touch liquidity). regime_boundaries = a dict or the path of the
        # training-day boundaries file; without it only the UTC-hour split exists.
        self.lifecycle_report = lifecycle_report
        self._regime_samples: dict[int, tuple[float, float, float]] = {}
        self._regime_prev_mid: float | None = None
        self._regime_last_sec: int | None = None
        if isinstance(regime_boundaries, (str, Path)):
            regime_boundaries = json.loads(Path(regime_boundaries).read_text())["boundaries"]
        self.regime_boundaries = regime_boundaries
        self.decomp = None
        if decompose_markouts:
            self.decomp = _decomposed_tracker(config)
        self._mid_pre: dict[str, float] = {}
        self._mid_pre_ts: dict[str, float] = {}                                 # W12 item 5: each venue's last book message (any kind), the age the rule reads
        self.markout_exact = getattr(config, "markout_resolve", "touch_change") == "exact"
        self.equity_curve: list | None = [] if getattr(config, "equity_curve", False) else None   # owner 3 Dec (OFF): curve rows
        self._equity_next_ns: int | None = None
        self._equity_fills_seen = 0
        self.equity_missing = 0
        self.equity_exclusion = None                                            # owner 3 Dec (OFF): the stale-mid exclusion of curve samples (equity_curve_exclude_unsafe)
        if getattr(config, "equity_curve_exclude_unsafe", False):
            if self.equity_curve is None:
                raise ValueError("equity_curve_exclude_unsafe needs equity_curve true")
            from crypto_stat_arb.metrics import UnsafeSampleExclusion
            self._equity_all: list[tuple[float, float]] = []                     # every sample with VALID books, UNSAFE ones included: the all-samples drawdown beside the SAFE-only one
            self.equity_exclusion = UnsafeSampleExclusion(int(getattr(config, "equity_curve_min_valid_samples", 60)), float(getattr(config, "equity_curve_min_valid_fraction", 0.5)))
        self.keepalive_notes: list | None = None                                # W12 item 7: set by the session command's --keepalive-notes (None: off, today)
        self._keepalive_pos = 0
        self.recording_quality: RecordingQuality | None = None                  # W12 item 6: set by the session command's --recording-quality (report only)
        self._decomp_pos = 0
        self.decomp_skipped_no_mid = 0
        # Phase 4 P1 (owner 3 Dec, OFF): the quote record. A second MarkoutTracker (the same class the fill markouts use) is fed at each maker quote's END (its first terminal state), with the venue mid
        # before the event that ended it, and resolved as of each horizon after: the mid path after the end. Observe-only; nothing reads it back.
        self.quote_ends = None
        if getattr(config, "quote_record", False):
            from crypto_stat_arb.simulation.latency_model import MarkoutTracker
            self.quote_ends = MarkoutTracker(tuple(config.markout_horizons_s), decompose=True)
        self._quote_pos = 0
        self._quote_end_ts: dict[str, float] = {}
        self.quote_ends_skipped_no_mid = 0
        # Phase 4 P2 (owner 3 Dec, OFF; needs quote_record): the markout views. The gaps between each venue's book messages (does the data resolve each horizon?) and the venue mids before each fill's
        # event (the hedge-completion markout); compact arrays, observe-only.
        self.markout_views = bool(getattr(config, "markout_views", False))
        if self.markout_views and self.quote_ends is None:
            raise ValueError("markout_views needs quote_record (the all-quotes view reads the quote record)")
        self._book_gaps: dict = {}
        self._fill_mids: dict[str, dict] = {}
        # Phase 4 P3 (owner 3 Dec, OFF): the cost chain. The view books (top levels, both sides, every venue) are snapshotted at the signal (OPPORTUNITY), each FILL and each HEDGE_CHAIN_OPENED (the
        # hedge intent is created in the same call), so the chain can price H0..H3 at each hedge child's own size. Observe-only; a few rows per fill.
        self.cost_chain = bool(getattr(config, "cost_chain", False))
        self._cc_pos = 0
        self._cc_snaps: dict = {}
        # User 7 Dec (execution benchmarks, with cost_chain): each venue's public prints as a running tape (arrival time s, running quantity, running notional) for the chain's VWAP windows.
        self._cc_tape: dict[str, tuple] = {}
        self._cc_tape_late: dict[str, int] = {}
        # Phase 4 P5 (owner 3 Dec, OFF; needs quote_record): the opportunity report per parent (metrics.opportunity_cost with the quote record).
        self.opportunity_report = bool(getattr(config, "opportunity_report", False))
        if self.opportunity_report and self.quote_ends is None:
            raise ValueError("opportunity_report needs quote_record (the report reads the quote record)")
        # Marks for the margin check (owner 11 Nov): the venue's own mark price from the recorded derivatives stream wins when it is present (`_derivative`). With `mark_from_mid` and no exchange mark for a venue, the
        # replay supplies the last VALID book mid as that venue's mark, at most every 100 ms, labelled MARK_FROM_MID in the manifest: a book that goes quiet for 500 ms then no longer drops its mark and trips the margin
        # check and the kill switch (every margin breach of the 2026-10-29 run sat inside a BINANCE:STALE interval). Replay only: the core's rule (fail closed on a missing mark) is unchanged.
        self.mark_from_mid = mark_from_mid
        self._exchange_mark_venues: set[str] = set()
        self.mark_ticks = {"exchange_mark": 0, "MARK_FROM_MID": 0}
        reset_files_read()                # W2a: the input files this replay opens are noted from here on (the run record hashes them)
        self.first_ns = None              # the receive time of the first event processed; with last_ns the data span of the run record
        self.wall_s = None
        self.recorded = recorded          # the input is a recorded live session (core events already): `run_recorded`; no venue-truth books (they are built from raw research events)
        venues = tuple(config.venues)
        self.venues = venues
        self.names = {v: v.upper() for v in venues}
        okx_tier = None
        if "okx" in venues:              # three-venue replay (client proof order, owner 3 Dec, step 3): OKX's fee tier is the profile's fee_presets.okx, required (never a default)
            okx_tier = getattr(config, "okx_fee_preset", None)
            if not okx_tier:
                raise ValueError("a replay with OKX needs fee_presets.okx (a core fee tier, e.g. okx_perp_regular, ASSUMED)")
        fee_specs, self.fee_rows = core_fee_specs(config.pair, config.bybit_fee_preset, config.binance_fee_preset, okx_tier)
        specs = make_venues(config.latency_preset, config.bybit_fee_preset, config.binance_fee_preset, fee_specs=fee_specs)
        self.venue_specs = {v: specs[v] for v in venues}
        if "okx" in venues and config.timing is not None and "okx" not in config.timing.venues:
            # OKX's timelines from the core OKX_LATENCY (kept apart from the presets so a two-venue run's timing is unchanged), labelled with its source; no floor (the profile's floors name other venues)
            from crypto_stat_arb.simulation.latency_model import OKX_LATENCY, OKX_LATENCY_SOURCES
            from crypto_stat_arb.simulation.timing import TimingConfig
            preset = config.latency_preset
            okx_tl = TimingConfig.from_latency_preset({"okx": OKX_LATENCY[preset]}, sources={k: "ASSUMED:okx_latency" for k in ("feed", "entry", "cancel")}).venues["okx"]
            config.timing = replace(config.timing, venues={**config.timing.venues, "okx": okx_tl})
        for v, trust in (config.trust_local_ts or {}).items():          # the profile's run-level setting, applied exactly as the backtester does
            if v in self.venue_specs:
                self.venue_specs[v] = replace(self.venue_specs[v], trust_local_ts=bool(trust))
        self.ticks = venue_ticks(ticks or dated_ticks(config.start_date), venues, config.start_date)
        size = float(config.arb.max_position_base)
        raw, self.config_notes = raw_config_from_profile(profile, pair=config.pair, venues=venues, ticks=self.ticks, quantity_steps=quantity_steps(venues) if "okx" in venues else {v: quantity_steps()[v] for v in venues}, size_base=size,
                                                         seed=config.seed, venue_cap_base=float(config.arb.max_venue_imbalance_base) or None,
                                                         min_notional_by_venue=None if hedge_min_notional is None else {v: repr(hedge_min_notional) for v in venues if v not in config.arb.maker_venues})        # owner 16 Nov: a run option, the hedge venue's minimum notional (dust cases)
        if funding_rate_files:                         # owner 29 Nov, a run option: settled funding-rate files into the core's funding.rates_path (a list); none given = the raw config is unchanged
            raw["funding"]["rates_path"] = [str(Path(f).resolve()) for f in funding_rate_files]
            self.config_notes["funding_rates"] = (f"settled funding rates from {len(funding_rate_files)} file(s) given as a run option (funding.rates_path); without the option the replay has no rates "
                                                  "and every settlement is FUNDING_RATE_MISSING")
        for f in funding_rate_files:
            note_file_read(Path(f).resolve())          # the run record hashes the funding files like every other input
        self.app_config, self.raw_config = config_from_raw(raw)
        if getattr(config.arb, "entry_size_rule", "walk_band") == "hedge_cap":         # Step 4 P2 (b) (owner 2 Dec): said in every output of a hedge_cap run
            self.config_notes["entry_size_rule"] = {"rule": "hedge_cap", "own_unrefilled_netted": False, "cap_bound_bps": config.arb.entry_hedge_depth_cap_bps, "depth_utilisation": config.arb.depth_utilisation,
                                                    "note": "EXPLORATORY; sizes on the depth inside the hedge cap bound on the price grid; our own unrefilled takes are NOT netted at the decision (only the execution walk nets them); 15 bps and 0.5 ASSUMED"}
        if "okx" in venues:               # three-venue replay (client proof order, owner 3 Dec, step 3): every OKX input says where it comes from
            from crypto_stat_arb.simulation.latency_model import OKX_LATENCY_SOURCES
            self.config_notes["three_venue"] = {
                "venues": list(venues), "okx_fee_tier": okx_tier, "okx_fee_source": "ASSUMED (core fees.FEE_TIERS; no OKX account rate read)",
                "okx_latency": OKX_LATENCY_SOURCES.get(config.latency_preset, "ASSUMED"),
                "okx_rules": published_rules()["venues"]["okx"].get("source", "not stated"),
                "okx_maker_queue": "the same queue adapter and fill model as Bybit and Binance (a fill needs a real OKX print); ASSUMED, not calibrated on OKX",
                "not_built": "split and dynamic_role stay refused in a replay (owner D3/D4); the regime sampler (lifecycle_report) reads the first maker venue only",
                "label": "MECHANICS: three venues replayed; no OKX cost input is measured, so no three-venue P&L figure is evidence"}
        self.config_notes["fees"] = "PROFILE_FEES: a replay books the profile's fee_presets; no account rates are read (a live or paper session that sends real orders refuses to start unless the account's rates equal them)"        # owner 14 Nov
        self.config_notes["funding_window"] = "evaluated only where the run has derivative data (next funding times); without it every evaluation counts funding_window_not_evaluable and nothing is blocked"
        # Owner 16 Nov (seeds, the 5 s mark rule): every manifest records the seeds the run used (a profile key from v1_10, the current defaults before) and the mark-stamp rule, frozen profiles included.
        self.config_notes["effective_seeds"] = {"run_seed": config.seed, "hedge_fault_seed": getattr(config.hedge_faults, "seed", None), "latency_seed": config.seed,
                                                "source": "profile key (seed, hedge_faults.seed)" if ("seed" in profile or "seed" in (profile.get("hedge_faults") or {})) else "code defaults (the profile sets none)"}
        self.config_notes["mark_stamp"] = getattr(self.app_config.margin, "mark_stamp", "restamp") + (" (LEGACY: a mark is re-stamped with the evaluation time and lives up to about 2 x the 5 s limit; the fix is margin.mark_stamp own_timestamp, v1_10 onward)" if getattr(self.app_config.margin, "mark_stamp", "restamp") == "restamp" else " (a mark older than the limit by its own timestamp pauses; nothing is re-stamped)")
        self.config_notes["real_order_requirements"] = check_real_order_profile(profile) or "met"     # owner 13 Nov: a profile used with real orders must meet crypto_stat_arb.config.REAL_ORDER_REQUIRED; a backtest of an older profile may not, and says so here
        self.instrument_id = self.app_config.instrument_id
        self.feed = CanonicalFeed(self.instrument_id, venue_names=self.names, delta_semantics={v: s.delta_semantics for v, s in self.venue_specs.items()},
                                  max_silence_s=None if config.timing is None else config.timing.dead_feed_s)
        self.states = {v: VenueState(v, config.venue_state) for v in venues}
        self.timing_stats: Counter = Counter()
        self._feed_state: dict[str, str] = {}
        self._last_book_ns: dict[str, int] = {}
        self._bo_since: int | None = None
        self._bo_intervals: list[tuple[int, int]] = []
        self.venue_span: dict[str, list[int]] = {}
        self.book_only_ns_by_day: dict[str, int] = {}
        self.truth = None
        self.recorded_truth = bool(recorded and getattr(config, "recorded_truth_books", False) and config.timing is not None and config.timing.truth_books)     # W12 item 2a (OFF)
        if config.timing is not None and config.timing.truth_books and (not recorded or self.recorded_truth):       # WP3 truth books, the shared rule (timing.TruthBooks): taker arrivals and PostOnly checks use the venue-truth book at the arrival's exchange time
            truth_books = {v: OrderBook(v, config.pair, self.venue_specs[v].delta_semantics, tape_repair=config.book_tape_repair, own_overlay=config.own_impact in ("overlay", "refill"),
                                        message_atomic=config.message_atomic_book) for v in venues}
            self.truth = TruthBooks(truth_books, truth_apply_recorded if recorded else self._truth_apply, message_atomic=config.message_atomic_book, aligner_of=lambda: self.latency.aligner,
                                    stats=self.timing_stats)
        # The float VIEW books the strategy reads and the maker executor is judged against: persistent, message-atomic, touch ages kept, a cross repaired at message end: the backtester's own books,
        # fed here from the converted events. The core books (below, in the session) serve the core's gates, OMS and risk.
        self.views = {v: OrderBook(v, config.pair, self.venue_specs[v].delta_semantics, tape_repair=config.book_tape_repair, own_overlay=config.own_impact in ("overlay", "refill"),
                                   message_atomic=config.message_atomic_book) for v in venues}
        if config.own_impact == "refill" and getattr(config, "impact", None) is None:
            raise ValueError("own_impact 'refill' needs an impact: block (its own_refill_tau_s is the refill constant of our own takes)")
        executor = MakerExecutor(EmpiricalFillModel(), config.maker)
        self.executor = executor
        executor.own_overlay = config.own_impact in ("overlay", "refill")
        self.adapters = {self.names[v]: QueueAwareVenueAdapter(self.names[v], executor, tick_size=self.ticks[v], maker_fee_bps=self.venue_specs[v].fees.maker_bps, pair=config.pair,
                                                               state=self.states[v], truth=self.truth, feed_venue=v, view_book=(lambda v=v: self.views[v]), driver_fed=True) for v in venues}
        if not getattr(config, "own_take_snapshot_release", True):          # B-2 (owner 29 Nov, off by default): our withheld takes are kept through a historical snapshot or resync
            for a in self.adapters.values():
                a.release_withheld_on_snapshot = False
            self.config_notes["own_take_snapshot_release"] = ("OFF (B-2 switch): a snapshot or resync no longer releases our withheld takes at once; they leave as a published level shrinks or vanishes, as on any "
                                                              "other update")
        self.own_take_release = getattr(config, "own_take_release", "reflected")
        if self.own_take_release not in ("reflected", "provably_gone"):
            raise ValueError(f"own_take_release must be 'reflected' (today) or 'provably_gone' (A2 option 2), not {self.own_take_release!r}")
        if getattr(config, "session_cancel_time_basis", False):           # W12 item 2b (OFF): the profile's cancel_time_basis on the session runtime
            for a in self.adapters.values():
                a.cancel_time_basis = config.cancel_time_basis
                a.market_first_ties = config.timing is None or config.timing.equal_time_policy == "market_first"
            self.config_notes["session_cancel_time_basis"] = f"ON: cancel_time_basis {config.cancel_time_basis} on the session runtime (exchange: a cancel takes effect before the first venue event stamped at or after it)"
        if self.recorded_truth:
            self.config_notes["recorded_truth_books"] = "ON: the venue-truth books are built from the recorded events at their exchange times (taker arrivals and PostOnly checks read them)"
        self.own_take_refresh = getattr(config, "own_take_refresh", "on_read")
        if self.own_take_refresh not in ("on_read", "on_book_event"):
            raise ValueError(f"own_take_refresh must be 'on_read' (today) or 'on_book_event' (the A2 refresh gap fix), not {self.own_take_refresh!r}")
        if self.own_take_refresh != "on_read":                             # the A2 refresh gap (owner 2 Dec, OFF): the feeder re-checks the withheld takes on every book event
            for a in self.adapters.values():
                a.own_take_refresh = self.own_take_refresh
            self.config_notes["own_take_refresh"] = ("ON_BOOK_EVENT: our withheld takes are re-checked on every book event (by the " + self.own_take_release + " rule), not only when a walk reads "
                                                     "them, so a take no longer depends on when the next walk happens; this can change fills")
        if self.own_take_release != "reflected":                           # A2 option 2 (owner 1 Dec, off by default): the execution walk only; the decision books still read public depth
            for a in self.adapters.values():
                a.own_take_rule = self.own_take_release
            self.config_notes["own_take_release"] = ("PROVABLY_GONE (A2 option 2): a withheld take of ours is released only by a trade THROUGH its price or when its level empties while a deeper level "
                                                     "is shown; a size drop, a trade at the price, a level leaving the window, a snapshot or a resync release nothing. Execution walk only: sizing, "
                                                     "C3, the edge and the hedge cap still read public depth. Every taker walk also records what today's rule would have left (own_take_release.walks)")
        # Hedge-fault injection (owner 11 Nov, the ghost hedge): OFF unless the run asks (an existing run never changes because its profile names a fault block). On, the config's hedge_faults reach the venue
        # simulators: outages (static or one per plan at the first hedge order), reject_prob, and the ghost policy (the hedge is held at the gateway and executed at the reconnect). Faults the simulator does not
        # model are refused here, not ignored.
        if reconcile_mode not in ("count", "enforce"):
            raise ValueError("reconcile_mode must be count or enforce")
        self.reconcile_mode = reconcile_mode
        self.hedge_fault_injection = hedge_fault_injection
        if hedge_fault_injection:
            hf_cfg = config.hedge_faults
            if hf_cfg is not None and hf_cfg.fast_move_reject_prob and not hf_cfg.fast_move_bps:
                raise ValueError("hedge_fault_injection: fast_move_reject_prob needs hedge_faults.fast_move_bps (the day's measured threshold; none is filed for this day): refused, not run as nothing")
            if hf_cfg is None or not hf_cfg.injects:
                raise ValueError("hedge_fault_injection needs a hedge_faults block that injects something")
            if hf_cfg.outage_on_fill_s and (hf_cfg.outage_on_fill_venue != "hedge" or hf_cfg.outage_on_fill_kind != "gateway"):
                raise ValueError("hedge_fault_injection simulates a conditional outage of the hedge venue's gateway only (outage_on_fill_venue 'hedge', kind 'gateway')")
            # Coordinator 4 Dec (STRESSED, owner "run it and show the results"): the stressed preset's faults are simulated (queue_adapter: reject_prob_by_venue, fast_move, ack_unknown, disconnects;
            # TimelinesLatencyModel: latency_scale). delay_prob, partial_prob and restart_s are still refused.
            unsupported = [n for n in ("delay_prob", "partial_prob", "restart_s") if getattr(hf_cfg, n)]
            if unsupported:
                raise ValueError(f"hedge_fault_injection does not simulate: {', '.join(unsupported)}")
            run_venues = {v.lower() for v in venues}
            off = sorted({d.venue for d in hf_cfg.disconnects if d.venue.lower() not in run_venues} | {v for v, p in hf_cfg.reject_prob_by_venue if p and v.lower() not in run_venues})
            if off:
                raise ValueError(f"hedge_fault_injection: {off} is not a venue of this run {sorted(run_venues)}")
            if hf_cfg.latency_scale != 1.0 and config.timing is None:
                raise ValueError("hedge_fault_injection: latency_scale needs the profile's timing block (the session path's latency model): refused, not ignored")
            if any(o.kind == "full" for o in hf_cfg.outages):              # W12 item 4 (owner 2 Dec): feed darkness is not simulated; until now a static 'full' outage ran as a gateway outage
                raise ValueError("hedge_fault_injection does not simulate a static outage of kind 'full' (feed darkness): refused, not run as a gateway outage")
            hedge_names = {self.names[v] for v in venues if v not in config.arb.maker_venues}
            maker_outage = [o for o in hf_cfg.outages if o.venue.lower() in {n.lower() for n in self.adapters if n not in hedge_names}]
            maker_outage += [d for d in hf_cfg.disconnects if d.venue.lower() in {n.lower() for n in self.adapters if n not in hedge_names}]      # a maker venue's disconnects: the same gateway outage
            if maker_outage and hf_cfg.outage_policy != "blackhole":
                raise ValueError("a static outage of a maker venue is simulated with outage_policy 'blackhole' only (order entry lost, fill reports held until the reconnect)")
            for name, adapter in self.adapters.items():
                adapter._fault_config = hf_cfg
                adapter.outage_on_fill_here = name in hedge_names
                adapter.maker_outage_here = name not in hedge_names and any(o.venue.lower() == name.lower() for o in maker_outage)
        # Case 2c (owner 12 Nov): attempt i of each hedge plan executes against a hedge-venue book thinned to (levels, quantity per level); (0, 0) is a zero fill. Opt-in, and only ever shows LESS depth than the capture.
        self.hedge_thin_book = tuple((int(n), float(q)) for n, q in hedge_thin_book)
        if self.hedge_thin_book:
            for name, adapter in self.adapters.items():
                if name in {self.names[v] for v in venues if v not in config.arb.maker_venues}:
                    adapter.hedge_thin_attempts = self.hedge_thin_book
        self.resync_delay_s = float(getattr(config, "resync_delay_s", 5.0))
        # Timing is a RULE, the same on both runtimes (owner 9 Nov): the profile's timing block (latency preset, floors, jitter) drives the feed delay, the clock and every order delay.
        self.latency = LatencyBook({v: s.latency for v, s in self.venue_specs.items()}, seed=config.seed)
        self.timelines = Timelines(config.timing) if config.timing is not None else None
        if self.timelines is not None:
            aligner = FixedOffsetAligner(config.timing.clock)          # what the backtester's _install_timing does
            self.latency.aligner = aligner
            for v, vl in self.latency.venues.items():
                vl.aligner = aligner
                vl.feed = self.timelines.sampler(v, "feed")
        self.latency_model = TimelinesLatencyModel(self.timelines) if self.timelines is not None else None
        if hedge_fault_injection and self.latency_model is not None and config.hedge_faults.latency_scale != 1.0:
            self.latency_model.latency_scale = float(config.hedge_faults.latency_scale)       # coordinator 4 Dec (STRESSED): the entry and cancel draws, x latency_scale; injection off = never read
        hf, hedge_cfg = config.hedge_faults, (config.execution.hedge if getattr(config, "execution", None) is not None else {})
        # client proof 5a (iii): split reaches here only for a TEST-lifecycle profile (replay_routing_mode_check above); the routing block goes to the hedge policy as on the paper path (split venues,
        # correlation groups), with the same D4 refusal of the per-pair close reservation. Every other routing mode: no routing argument, the policy exactly as before.
        split_routing = config.execution.routing if (self.routing_test_mode or {}).get("mode") == "split" else None
        if split_routing is not None and getattr(config.arb, "close_reservation", False):
            raise ValueError("execution.routing.mode split with arb.close_reservation is refused (D4): the per-pair close reservation reads fills only on the opportunity's two venues")
        hedge_policy = HedgePolicy(retry_limit=int(getattr(hf, "max_retries", 0) or 0), retry_backoff_ns=int(float(getattr(hf, "retry_backoff_s", 0.0) or 0.0) * _NS),
                                   query_attempt_limit=int(getattr(hf, "unknown_query_max_attempts", 3) or 3),
                                   **hedge_policy_fields(hedge_cfg, config.arb.max_walk_bps, breaker_net_exposure_s=None if breaker_config is None else breaker_config.net_exposure_s,
                                                         **({"routing": split_routing} if split_routing is not None else {})),
                                   **hedge_dust_fields(profile))
        # E0 step (g): the maker observation records (place / fill / hedge arrival), observation only, ported from the backtester; maker_observations.jsonl is written with the run's output
        self.obs = None
        if observations:
            from .execution.observation import ObservationLog, SessionObservations
            self.obs = ObservationLog()
            sink = SessionObservations(self.obs, self.views, lambda oid: self.session.intent_observer.layer._child_intent.get(oid, "") if self.session.intent_observer is not None else "")
            for adapter in self.adapters.values():
                adapter.observer = sink
                adapter.executor.obs_enabled = True      # the fill engine attaches its per-fill record (cause, volume offered and consumed, queue before the fill) to each fill
        # W2a (owner 17 Nov; audit A2 12.2 finding 4): the session's PROFILE RULES come from one function, `profile_session_rules`, that the paper session (`live_paper_setup`) calls too, so a paper run of a
        # profile runs the same dispatch policy, hedge policy, breaker, execution config, layer modes, intent journal, markout horizons, feed health and limits as its replay. Only what belongs to the
        # replay itself is passed here: the simulated mode and adapters, and the resync rule of a recorded stream.
        self._session_args = dict(
            execution_mode=ExecutionMode.INTERNAL_SIMULATION, adapters=self.adapters, strategies=[],
            resync_delay_ns=int(self.resync_delay_s * _NS), resync_source=self.feed.resync_snapshot,
            resync_silence_ns=None if config.timing is None else int(config.timing.dead_feed_s * _NS),
            **profile_session_rules(config, profile, self.names, hedge_policy=hedge_policy, latency_model=self.latency_model, layer_risk_mode=layer_risk_mode, breaker_config=breaker_config,
                                    layer_route_mode=layer_route_mode),
        )
        self._restart = parse_restart_at(restart_at)                       # Step 2.4 (owner 10 Dec): None = off (every run before it: no plan store, nothing below)
        if self._restart is not None:
            if restart_store is None or config.timing is None:
                raise ValueError("--restart-at needs a plan-store path (the run folder) and the profile's timing block (orders in flight to a venue are what a kill interrupts)")
            from crypto_stat_arb.plan_store import ParentPlanStore
            self._restart_store = Path(restart_store)
            self._restart_store.parent.mkdir(parents=True, exist_ok=True)
            if self._restart_store.exists():
                raise ValueError(f"--restart-at: the plan store {self._restart_store} exists already (a run starts with an empty store)")
            self._session_args["plan_store"] = ParentPlanStore(self._restart_store)
        self.session = TradingSession(self.app_config, **self._session_args)
        if self.session.feed_health is not None:                            # W1: the effective feed-health settings of the run, in the manifest only when the profile has the block
            self.config_notes["feed_health"] = feed_health_config_report(self.app_config, profile)
        if self.session._limits is not None:                                # owner 16 Nov (Order 3): recorded in the manifest only when the profile has the block
            self.config_notes["session_limits"] = {"config": self.session._limits, "tier_table": "replays keep the ASSUMED margin tiers (the account-read tiers are a real-order start-up step), labelled",
                                                   "clock_offset": "not evaluable in a replay without a measured clock: counted, never blocking", "verify_account": "a start-up step for paper and live; not run in a replay"}
        if config.arb.maker_max_age_s > 0:
            self.session.oms.order_lifetime_ns = int(config.arb.maker_max_age_s * _NS)     # the profile's MANDATORY maker order lifetime (a rule, the same on both runtimes)
        arb_cfg = config.arb
        if getattr(config, "arb_ticks_from_dataset", False):              # owner 3 Dec (OFF): the strategy's grid is the run's dated grid (the instruments'), not the profile's venue_ticks
            arb_cfg = dataclasses.replace(config.arb, venue_ticks={v: float(self.ticks[v]) for v in venues})
            self.config_notes["arb_ticks_from_dataset"] = (f"ON: the strategy rounds with the dated grid {arb_cfg.venue_ticks} (the instruments' tick), not the profile's arb.venue_ticks "
                                                           f"{dict(config.arb.venue_ticks or {})}; the S1 table's depth buckets are counted in these ticks")
        self._arb_cfg = arb_cfg                                          # Step 2.4: a restarted process builds its own strategy from the same settings
        self.strategy = CrossVenueArbStrategy(config.pair, self.venue_specs, arb_cfg)
        self.shim = ArbSessionStrategy(self.strategy, ledger=self.session.ledger, oms=self.session.oms, states=self.states, instruments=self.app_config.instruments,
                                       instrument_id=self.instrument_id, venue_names=self.names, eligibility_policy=self.session.alignment_policy, view_books=self._decision_views)
        # Order 30 Nov, A4: book events go through the shared feeder (paper's path), as trades already did. The replay's own settings: no not-ready seeding (the replay has never done it; kept so the
        # outputs are unchanged), MARK_FROM_MID when asked, and the Level 3 shift hook (set below with the overlay; Level 3 runs only through an explicit --impact, labelled EXPLORATORY: Part D, 1 Dec).
        self.feeder = SimulatedVenueFeeder(self.session, self.names, self.views, self.states, self.adapters, ets_of=self._ets, delta_uses_book_size=config.delta_uses_book_size,
                                           seed_view_from_core=False, mark_from_mid=self.mark_from_mid, exchange_mark_venues=self._exchange_mark_venues, mark_ticks=self.mark_ticks)
        if getattr(config, "rpi_flag_any_case", False):                  # W12 item 7 (OFF)
            self.feeder.rpi_any_case = True
            self.config_notes["rpi_flag_any_case"] = "ON: a print's native RPI (upper case, as recorded) marks it RPI as well as rpi"
        if getattr(config, "session_equal_time_policy", False):          # W12 item 2c (OFF): the profile's timing.equal_time_policy on the session runtime
            self.feeder.market_first_ties = config.timing is None or config.timing.equal_time_policy == "market_first"
            self.config_notes["session_equal_time_policy"] = ("ON: " + ("market_first" if self.feeder.market_first_ties else "cancel_first") + " on the session runtime (market_first: an event at t reaches the "
                                                              "venue before the timers due at t)")
        self._host_ahead: deque = deque()                                 # 12 Dec C5 (timing.host_queue, OFF): events read ahead of the loop, for the lag of a venue's book on the host
        self._host_events_src = None
        if self.latency_model is not None and self.latency_model.host is not None:
            self.feeder.market_first_ties = config.timing.host_queue["ties"] == "market_first"
            self.session.feed_lag_provider = self._host_feed_lag
            self.config_notes["timing_host_queue"] = (f"ON: one message at a time on the host; requests {config.timing.host_queue['requests']}; order {config.timing.host_queue['order']}; ties {config.timing.host_queue['ties']}; times: "
                                                      f"{config.timing.host_queue['source']}; timing.processing_ms is not added. Each message is kept at its arrival time, its orders leave later")
        live_only = [name for name, on in (("oms.order_gateway", order_gateway_from_profile(profile)), ("session.private_first", private_first_from_profile(profile)),
                                           ("oms.hedge_lag_cap", hedge_lag_cap_from_profile(profile)), ("oms.hedge_lane_early", (profile.get("oms") or {}).get("hedge_lane_early")), ("operations.skip_ioc_fee_read", (profile.get("operations") or {}).get("skip_ioc_fee_read")), ("operations.paper_markouts", (profile.get("operations") or {}).get("paper_markouts")), ("oms.session_limits.arrival_buffer_frames", ((profile.get("oms") or {}).get("session_limits") or {}).get("arrival_buffer_frames"))) if on]
        if live_only:                                                     # 12 Dec C3 and C4: the live loop's own switches
            self.config_notes["live_loop_switches"] = f"not applied in a replay: {live_only} (timing.host_queue requests: gateway replays the order gateway's effect on timing)"
        self.decision_clock = None
        if getattr(config, "session_monotonic_clock", False):            # parity diagnosis (4 Dec, OFF): the session's "now" never goes back (paper's wall clock never does)
            from crypto_stat_arb.sim_clock import SimulationClock
            self.decision_clock = SimulationClock()
            self.session.clock_ns = self.decision_clock.now_ns
            self.config_notes["session_monotonic_clock"] = ("ON: the session clock is the core SimulationClock advanced to each event's receive time, so an event received out of order "
                                                            "is evaluated at the latest receive time seen (no future_book_timestamp refusal); regressions counted")
        self.paper_times: dict[str, int] | None = None                    # parity close-out option (b) (OFF): set by attach_paper_processing_times
        self._paper_now = 0
        self._paper_counts = {"book_timed": 0, "book_untimed": 0, "trade_timed": 0, "trade_untimed": 0, "regressions": 0, "ticks_applied": 0}
        self.paper_ticks: list[int] = []                                  # paper's recorded idle-ticker runs (TICK rows), applied with the switch
        self._tick_i = 0
        if getattr(config, "session_paper_processing_clock", False) and self.decision_clock is not None:
            raise ValueError("session_paper_processing_clock and session_monotonic_clock are two clocks for the same session: set one")
        self.reject_trace: list | None = [] if getattr(config, "trace_rejects", False) else None
        if self.reject_trace is not None:
            self.strategy.rejects = TracedRejects(self.strategy.rejects, self.strategy, self.reject_trace)
        self.session.strategies.append(self.shim)
        self.session.strategy = self.shim
        steps = quantity_steps()
        for v in venues:                                                   # the venue's lot (owner 2 Dec, audit row 8): read only by the refill walk (own_impact refill, off in every profile)
            self.adapters[self.names[v]].lot_size = steps.get(v)
        if config.own_impact == "refill":                                  # step 2 (owner 15 Nov): our own takes live in a ledger per venue adapter; the taker walk reads a copy of the book with them removed (they refill as 1 - exp(-t / tau))
            for a in self.adapters.values():
                a.own_ledger = OwnTakeLedger(config.impact.own_refill_tau_s)
                a.consume_liquidity = False                              # the base adapter's own mechanism (a take is withheld until the published level shrinks or a snapshot arrives; it never refills) is REPLACED by the ledger, not added to it
            self.config_notes["own_impact"] = ("REFILL ON (ASSUMED tau " + str(config.impact.own_refill_tau_s) + " s): after an aggressive fill of ours the size taken is missing from the book the next taker walk reads, "
                                               "coming back as 1 - exp(-t / tau); a public update does not reset it; the core book is never touched")
        # OWN-1 (owner 2 Dec; switch own_take_decisions, OFF and absent in every profile): the strategy's decisions read the views, and the OMS's hedge cap and residual unwind read the core books,
        # NET of our own withheld takes (adapter.withheld: the execution rule, read on a copy, pure). The execution walk, the maker fill engine, PostOnly, the gate and valuation keep the public books.
        self.own_take_decisions = bool(getattr(config, "own_take_decisions", False))
        query_marker = own_take_query_marker(config, self.own_take_decisions)       # OWN-1 fix A (owner 6 Dec, OFF): validated here, set on the adapters below
        self._own_stats: dict = {}
        self._own_net_views = self._own_net_core = None
        if self.own_take_decisions:
            if config.own_impact == "refill" or not all(a.consume_liquidity for a in self.adapters.values()):
                raise ValueError("own_take_decisions needs the adapters' own withheld takes (consume_liquidity on); own_impact 'refill' keeps them in a ledger instead and is refused in this build")
            from crypto_stat_arb.simulation.queue_adapter import own_take_decision_books
            self._own_net_views, self._own_net_core = own_take_decision_books(          # the ONE provider, shared with paper (owner 5 Dec)
                self.adapters, self.session.books, self.instrument_id, {n: self.ticks[v] for v, n in self.names.items()},
                walk_book_of=lambda name: (self.raw_books or {}).get((name, self.instrument_id)) or self.session.books[(name, self.instrument_id)],
                dp_of=lambda name, frame: self._shift_dp(self._feed_venue(name)) if (frame == "view" or self.raw_books is not None) else Decimal(0),
                stats=self._own_stats)
            self.session.oms.net_book = self._net_core_book
            if query_marker != "always":
                for a in self.adapters.values():
                    a.own_take_query_marker = query_marker
                self.config_notes["own_take_query_marker"] = ("SAME_BOOK (OWN-1 fix A): the query applies the snapshot marker test only on the book the takes' marker came from; on another book (the "
                                                              "session book read against takes walked on a truth copy) the level tests decide alone; executions unchanged")
            self.config_notes["own_take_decisions"] = ("ON (OWN-1): sizing, C3, the edge, the hedge cap and the residual unwind read the books net of our own withheld takes, by the adapter's own rule ("
                                                       + self.own_take_release + "), read without changing it; execution, the maker fill engine, PostOnly, the gate and valuation read the public books")
            self.config_notes["own_take_decisions_counts"] = self._own_stats     # observation only (owner 5 Dec measurement): decisions, decisions_nonzero, queries, cache_hits
        self.impact = None
        self.raw_books = None                                              # A5 (impact.one_market_state): raw copies of the core books for the venue's fill walk; None = the core books are raw
        self.impact_timing = {"exchange_time": 0, "receive_time_fallback": 0}
        if getattr(config, "impact", None) is not None and config.impact.level == 3:         # step C (owner 14 Nov): the reactive overlay. Absent (None / level below 3): nothing below exists
            self.impact = ImpactOverlay(config.impact, {v: self.ticks[v] for v in venues})
            for a in self.adapters.values():
                a.impact = self.impact
            self.feeder.price_shift_of = self._impact_sync                 # A4: the feeder asks for the shift of each book event
            self._impact_dp = {v: 0.0 for v in venues}                    # the price shift (price units) each venue's feed carries now, a whole number of its own ticks
            from crypto_stat_arb.simulation.impact import CROSS_VENUE_NOTE, cross_venue_values
            self.config_notes["impact"] = ("LEVEL 3 OVERLAY ON (" + config.impact.label + "): after each aggressive order of ours the later prices of its venue move by the permanent + decaying shift of the fitted curve, the other venue by the "
                                           f"cross coefficient {json.dumps(cross_venue_values(config.impact))} ({CROSS_VENUE_NOTE}); the feed the views, the strategy and the maker fill engine read is shifted; the taker walk reads the raw book "
                                           "with its cap moved into the raw frame (A1); with one_market_state (on by default under level 3) the core books carry the same shift, otherwise they are NOT shifted")
            if config.impact.one_market_state:                            # A5 (owner 1 Dec, OFF by default): one market state
                import copy
                self.raw_books = {key: copy.deepcopy(book) for key, book in self.session.books.items()}
                self.feeder.raw_books = self.raw_books
                for a in self.adapters.values():
                    a.raw_books = self.raw_books
                self.config_notes["impact_one_market_state"] = ("ON (order 30 Nov A5): the shift is applied ONCE, in the session's core books, so the strategy, eligibility, the OMS hedge cap, PostOnly, "
                                                                "valuation at book mids and the gates read raw + shift, like the view and the venue; the fill walk reads a raw copy (our takes stay at raw "
                                                                "prices). Timed by exchange time (receive time, counted, before the clock has a sample); our own shift is visible from the fill's arrival "
                                                                "(Q-T1: 0). NOT shifted: the recorded exchange mark price stream. Each core book's last_event_id carries its shift")
        self._impact_model = CurveImpact(config.impact) if getattr(config, "impact", None) is not None and config.impact.level >= 2 else None       # step C level 2: the peak estimate journaled with each decision
        if self._impact_model is not None and self.session.oms.hedge_policy.cost_estimate == "record":     # Step 5c (8 Dec): the record-only hedge-cost estimate reads the same curve, counting nothing
            self.session.oms.impact_model = (self._impact_model, float(config.impact.depth_k_bps), config.impact.label + " (a fitted curve, a PROXY: not checked against real fills)")
        self._split_cfg = getattr(config, "split", None)                                                                                      # step E/F: the order-split evidence (observation only)
        self._outflow_ratios: tuple = ()
        if self._split_cfg is not None:
            if not getattr(config.venue_state, "depth_quality", False):
                raise ValueError("split evidence needs venue_state.depth_quality (it reads the recent depleting volume of the depth-quality tracker)")
            if self._split_cfg.volume_window_s > config.venue_state.dq_flicker_window_s + 1e-9:
                raise ValueError("split.volume_window_s must not exceed venue_state.dq_flicker_window_s")
            from .profiles import PLATFORM_DIR                          # owner 6 Dec (v1_21 split record): a relative file is read from the platform root, as a profile's other pinned files (config/...)
            p = Path(self._split_cfg.outflow_ratio_file)
            self._outflow_ratios = tuple(sorted(float(x) for x in json.loads((p if p.is_absolute() else PLATFORM_DIR / p).read_text())))
            if not self._outflow_ratios:
                raise ValueError("split.outflow_ratio_file holds no samples")
        if getattr(config.venue_state, "depth_quality", False):         # owner 14 Nov: gap depth and flicker per venue (off by default; nothing below exists with it off)
            self.session.attach_depth_quality(self.states, self._feed_venue)        # Part 3 item 2: the core session's one wiring (unchanged behaviour)
            for v, st in self.states.items():
                st.set_tick(self.ticks[v])                              # the venue's own price grid, for the thin-tick run rule (step B)
            if getattr(config.venue_state, "dq_scan_cache", False):     # HOLE RULE COST (owner 5 Dec, OFF): the scan cache's hits / misses per venue (observation only)
                self.config_notes["dq_scan_cache_counts"] = {v: st.dq_scan_cache_stats for v, st in self.states.items()}
        if (getattr(config.venue_state, "depth_quality", False) or self._impact_model is not None) and self.session.intent_observer is not None:
            self.session.intent_observer.layer.set_evidence_provider(self._routing_evidence)
        self._stream = stream
        self.restart_report: dict[str, Any] | None = None
        self.dead_sessions: list = []
        if self._restart is not None:
            if getattr(config, "own_take_decisions", False) or self.impact is not None or getattr(config, "session_paper_processing_clock", False):
                raise ValueError("--restart-at is wired for the session, its strategy, books, clock, depth quality and evidence only: own_take_decisions, an --impact level 3 overlay and "
                                 "session_paper_processing_clock hold further references to the session and are refused")
            self._restart_arm()
        self.events = {"book": 0, "trade": 0}
        self.last_ns = 0

    # -- feed --------------------------------------------------------------------------------------------------------------

    @staticmethod
    def _truth_apply(ev, tb) -> None:
        """One raw research event into a venue-truth book (the same reader as the backtester's)."""
        if ev.kind == BOOK:
            bids, asks = snapshot_levels(ev.payload)
            if bids and asks:
                tb.apply_snapshot(bids, asks, getattr(ev, "exchange_ts", None) or ev.receive_ts)
        elif ev.kind == DELTA:
            side, price, volume, event_type = delta_fields(ev.payload)
            if price > 0:
                tb.apply_delta(side, price, volume, event_type, getattr(ev, "exchange_ts", None) or ev.receive_ts)

    def _with_truth(self, raw):
        """Hold a look-ahead window of events per venue for the truth books, and bring the truth book along with every event the view receives (the backtester's `_with_lookahead` and `_truth_sync_event`)."""
        if self.truth is None:
            return raw
        window = max(t.feed.max_ms for t in self.config.timing.venues.values()) / 1000.0

        def synced():
            for ev in self.truth.with_lookahead(raw, window):
                self.truth.sync_event(ev)
                yield ev
        return synced()

    def _timed_stream(self) -> Iterable:
        if self._stream is not None:
            return self._stream
        c = self.config
        return CrossVenueFeed(
            data_root=c.data_root, pair=c.pair, venues=c.venues, start_day=c.start_date, end_day=c.end_date, latency=self.latency,
            trust_local_ts={v: s.trust_local_ts for v, s in self.venue_specs.items()}, include_deltas=c.include_deltas, quality_preflight=True, quality_report_only=_preflight_override(c) is not None,
            trade_dedupe=c.trade_dedupe, event_order=c.event_order, skip_snapshots=tuple(c.skip_snapshot_venues), decimal_numbers=True,
        )

    # -- loop --------------------------------------------------------------------------------------------------------------

    def _layer_report(self) -> dict:
        """The layer's report plus the E0 step (f) shadow reconciliation: cash, base and fees rebuilt from the fill journal alone against the ledger (None without the layer). `reconcile_mode`
        enforce raises on a mismatch; count only records it."""
        report = self.session.intent_report()
        if report is None or self.session.intent_observer is None:
            return report
        from crypto_stat_arb.ems.reconcile import reconcile_session
        fee_bps = {self.names[v]: (float(sp.fees.maker_bps), float(sp.fees.taker_bps)) for v, sp in self.venue_specs.items()}
        if self.obs is not None:
            report["observation"] = {**self.obs.summary(), "consume_liquidity_by_venue": {n: a.consume_liquidity for n, a in self.adapters.items()},
                                     "note": "observation only: nothing in the run reads these rows; consume_liquidity True = an own hedge fill removes the walked quantity from the book it walked"}
        report["exec_reconciliation"] = reconcile_session(self.session, fee_bps=fee_bps, mode=self.reconcile_mode)
        return report

    def run(self) -> dict[str, Any]:
        return self._run_events(self.feed.convert(self._with_truth(self._timed_stream())))

    def attach_paper_processing_times(self, times: dict[str, int], source: str, ticks: list[int] | None = None) -> None:
        """Parity close-out option (b) (owner 4 Dec; switch session_paper_processing_clock, OFF): the processed time paper recorded for each event id (`load_paper_processing_times`).
        The session's "now" for an event becomes that time, so the replay decides when paper decided; an event with no record keeps the latest time so far (never back). The shared
        feeder keeps each event's receive time, as paper's own feeder does."""
        if not getattr(self.config, "session_paper_processing_clock", False):
            raise ValueError("attach_paper_processing_times needs the switch session_paper_processing_clock")
        self.paper_times = dict(times)
        self.paper_ticks = sorted(ticks or [])                            # owner 4 Dec: paper's idle-ticker runs, each run as session.tick at its time, between the events around it
        self._tick_i = 0
        self.session.clock_ns = lambda: self._paper_now
        self.config_notes["session_paper_processing_clock"] = (f"ON: the session's now is paper's recorded processed time for each event ({len(self.paper_times)} recorded, from {source}); "
                                                               "an event with no record keeps the latest time so far; the feeder keeps receive times (as paper's). Paper's idle-ticker runs: "
                                                               f"{len(self.paper_ticks)} recorded (TICK rows, recordings since 4 Dec), each run as session.tick at its time; without them its timers "
                                                               "run at their due times on the next event. Not emulated: paper's live feed-control gate, and the wall clock moving on while "
                                                               "paper handles one event")

    def _paper_ticks_upto(self, upto: float) -> None:
        """Paper's recorded idle-ticker runs at or before `upto`, in order: the session's clock at the tick's time, then session.tick (the timers paper ran then)."""
        while self._tick_i < len(self.paper_ticks) and self.paper_ticks[self._tick_i] <= upto:
            tick = self.paper_ticks[self._tick_i]
            self._tick_i += 1
            self._paper_now = max(self._paper_now, tick)
            self.session.tick(tick)
            self._paper_counts["ticks_applied"] += 1

    def _paper_advance(self, event) -> None:
        recorded = self.paper_times.get(event.event_id)
        kind = "trade" if isinstance(event, TradeEvent) else "book"
        if recorded is None:
            self._paper_counts[f"{kind}_untimed"] += 1
            self._paper_ticks_upto(self._paper_now)
            return                                                        # keeps the latest time so far
        self._paper_counts[f"{kind}_timed"] += 1
        self._paper_ticks_upto(recorded)                                  # the ticks paper ran before it processed this event
        if recorded < self._paper_now:
            self._paper_counts["regressions"] += 1
            return
        self._paper_now = recorded

    def run_recorded(self, events: Iterable) -> dict[str, Any]:
        """The same loop on a recorded LIVE session's core events (`iter_recorded_events`): nothing is converted, the receive time of each event is the clock."""
        if not self.recorded:
            raise ValueError("run_recorded needs SessionReplay(..., recorded=True)")
        if getattr(self.config, "session_paper_processing_clock", False) and self.paper_times is None:
            raise ValueError("session_paper_processing_clock needs paper's recorded processed times (attach_paper_processing_times; the session command reads <recording>/paper/paper_timestamps.jsonl)")
        if self.truth is not None:                                                  # W12 item 2a (OFF): the truth books ride along with the recorded events
            window = max(t.feed.max_ms for t in self.config.timing.venues.values()) / 1000.0
            events = recorded_truth_stream(self.truth, events, lambda core: next((v for v, n in self.names.items() if n == core), None), window)
        return self._run_events(events)

    def _run_events(self, events: Iterable) -> dict[str, Any]:
        if self.session._own_lag_hedge is not None and (self.latency_model is None or self.latency_model.host is None):       # 12 Dec C2 (at the run, not the build: the live harness builds one for its config)
            raise ValueError(f"feed_health.actions.own_lag {self.session._own_lag_hedge} in a replay needs timing.host_queue: without it every message is handled at its arrival and the lag is always 0")
        replay_interlock(session=self.session)
        if self.equity_exclusion is not None and self.session.feed_health is None:      # refused before the first event, not at the first sample
            raise ValueError("equity_curve_exclude_unsafe needs the profile's feed_health block (no feed-health monitor in this session)")
        import time as _time
        wall0 = _time.perf_counter()
        try:
            return self._run_loop(events)
        finally:
            self.wall_s = _time.perf_counter() - wall0        # W2a: for the run record only (session_run_record.json); never in the result or the manifest

    def _run_loop(self, events: Iterable) -> dict[str, Any]:
        limit_ns = None if self.config.max_event_ts is None else int(self.config.max_event_ts * _NS)
        if self._host_events_src is None and self.latency_model is not None and self.latency_model.host is not None:
            events = self._host_stream(events)
        for event in events:
            if isinstance(event, DerivativeTicker):
                self._derivative(event)
                continue
            if self.config.max_events is not None and sum(self.events.values()) >= self.config.max_events:
                break
            if limit_ns is not None and event.receive_ts_ns > limit_ns:
                break
            self.last_ns = event.receive_ts_ns
            if self.decision_clock is not None:
                self.decision_clock.advance_to(event.receive_ts_ns)
            if self.paper_times is not None:
                self._paper_advance(event)
            if self.first_ns is None:
                self.first_ns = self.last_ns
            self._markout_pre_event(event)
            if self.decomp is not None and self.decomp.due(self.last_ns / _NS):
                self.decomp.resolve_asof(self.last_ns / _NS, self._mid_pre, **self._age_kw())        # the mids as they stood BEFORE this event: the mid at each target
            if self.quote_ends is not None and self.quote_ends.due(self.last_ns / _NS):
                self.quote_ends.resolve_asof(self.last_ns / _NS, self._mid_pre)                     # P1: the same as-of rule for the mid path after a quote's end
            if self.keepalive_notes is not None:
                self._keepalive_until(event.receive_ts_ns)
            if self.recording_quality is not None:
                self.recording_quality.observe(event)
            try:
                if isinstance(event, TradeEvent):
                    self._trade(event)
                else:
                    self._book(event)
            except ProcessKilled as killed:                               # Step 2.4: the process dies inside this event; a new one starts from the plan store at its time
                self._restart_process(event.receive_ts_ns, str(killed))
                if self._restart_refeed(event):                           # the event the dead process had not taken in yet: the new one takes it (the reconnect's snapshot has it)
                    if isinstance(event, TradeEvent):
                        self._trade(event)
                    else:
                        self._book(event)
            if self.cost_chain:
                self._cost_chain_after()
            if self.quote_ends is not None:
                self._quote_after(event, move_mid=self.decomp is None)                                  # P1: before _decomp_after, which moves the shared pre-event mid on
            if self.decomp is not None:
                self._decomp_after(event)
            if self.equity_curve is not None:
                self._equity_tick(event.receive_ts_ns)
            if self.lifecycle_report:
                self._regime_tick()
        if self.decision_clock is not None:
            self.config_notes["session_monotonic_clock_regressions"] = self.decision_clock.regressions
        if self.paper_times is not None:
            self._paper_ticks_upto(float("inf"))                          # the ticks after the last event
            self.config_notes["session_paper_processing_clock_counts"] = dict(self._paper_counts)
        if self._restart is not None:
            self._restart_disarm()
        self.session.drain()
        self.session.resolve_markouts(self.last_ns, finalize=True)
        if self._restart is not None:
            self.restart_report = self._restart_outcome()
        if self.decomp is not None:
            self._decomp_after(None)
            end = self.last_ns / _NS + 1e-9
            self.decomp.resolve_asof(end, self._mid_pre, **self._age_kw())
            self.decomp.resolve_asof(end, self._mid_pre, finalize=True, **self._age_kw())
        if self.quote_ends is not None:
            self._quote_after(None, move_mid=False)
            end = self.last_ns / _NS + 1e-9
            self.quote_ends.resolve_asof(end, self._mid_pre)
            self.quote_ends.resolve_asof(end, self._mid_pre, finalize=True)
        return self.result()

    # -- Step 2.4 (owner 10 Dec: "yes build 13a and 2.4 as proposed"): a kill and restart inside a replay ----------------------------------------------------------------------------------------
    # The process dies at the N-th time a point is reached; a NEW TradingSession is built from the same settings and the plan store, over the SAME simulated venues, feed and clock, and
    # OMS.reconcile_account_after_restart reads the venues' own accounts (QueueAwareVenueAdapter.account_snapshot). The points, on the maker (post-only) orders:
    #   before_send       the order leaves the OMS but never reaches the venue;
    #   after_send        the venue has the order; its answer is not delivered;
    #   fill_before_hedge the venue filled it; the fill report is not delivered (the hedge is not sent by the first process).
    # What dies with the process: its router (reports on their way to it, requests not yet sent), its timers, strategy and books. What survives: the venues (orders, fills, positions), the plan
    # store, the recorded feed. Requests already on the wire reach the venue at the kill (ASSUMED: at the kill time). The new process's books are the old ones copied (ASSUMED: a snapshot on
    # reconnect), and its marks too. Then it holds new risk until the accounts agree. "never" = the plan store only, no kill (the uninterrupted arm).
    def _restart_arm(self) -> None:
        point, n = self._restart
        if point == "never":
            return
        router, seen = self.session.router, {"n": 0, "callbacks": set()}
        maker = lambda request: request.action == OrderAction.SUBMIT and request.post_only           # noqa: E731
        self._restart_hooks = {}

        def count(why: str) -> None:
            seen["n"] += 1
            if seen["n"] == n:
                raise ProcessKilled(why)
        if point == "before_send":
            orig = router._send_in_flight

            def send(route_id, request, *a, **k):
                if maker(request):
                    count(f"before_send: maker order {request.order_id} built, not sent")
                return orig(route_id, request, *a, **k)
            self._restart_hooks["_send_in_flight"] = send
        elif point == "after_send":
            orig_arrive, orig_due, flag = router._arrive, router._deliver_due, {"why": "", "order": ""}

            def arrive(pending):
                orig_arrive(pending)
                if maker(pending.request) and not flag["why"]:
                    seen["n"] += 1
                    if seen["n"] == n:
                        flag["why"], flag["order"] = f"after_send: maker order {pending.request.order_id} at the venue, its answer not delivered", pending.request.order_id

            def due(now_ns):                                               # the kill before the step's reports go out: every arrival of the step reaches its venue, no answer is delivered
                if flag["why"]:
                    why, flag["why"] = flag["why"], ""
                    self._killed_order_answer_pending = any(item.callback.order_id == flag["order"] for item in router._deliveries)
                    raise ProcessKilled(why)
                return orig_due(now_ns)
            self._restart_hooks["_arrive"], self._restart_hooks["_deliver_due"] = arrive, due
        else:
            orig_due = router._deliver_due

            def due(now_ns):
                for item in router._deliveries:
                    cb = item.callback
                    if (item.deliver_ts_ns <= now_ns and maker(item.request) and cb.event_type in (ExecutionEventType.PARTIAL, ExecutionEventType.FILLED)
                            and cb.callback_id not in seen["callbacks"]):
                        seen["callbacks"].add(cb.callback_id)
                        count(f"fill_before_hedge: maker order {cb.order_id} filled {cb.cumulative_filled_quantity} at the venue, the report not delivered")
                return orig_due(now_ns)
            self._restart_hooks["_deliver_due"] = due
        for name, fn in self._restart_hooks.items():
            setattr(router, name, fn)
        oms, orig_advance = self.session.oms, self.session.oms.advance_time

        def advance(now_ns, *a, **k):                                      # which of the feeder's time steps a kill comes in (see _restart_refeed)
            self._restart_last_advance_ns = now_ns
            return orig_advance(now_ns, *a, **k)
        oms.advance_time = advance

    def _restart_refeed(self, event) -> bool:
        """Whether the event in hand at the kill is handed to the new process. The kill points sit in the OMS's time step, which the feeder runs FIRST for a trade and a book event (at the event's
        time, or 1 ns before it under market_first ties; nothing of the event taken in yet), in the strategy's dispatch after a book event was applied, or in the market_first SECOND time step at
        the event's time, after the event was taken in. A book event is handed on when the dead process's core book did not apply it; a trade when the kill came in the first time step."""
        if isinstance(event, TradeEvent):
            last = getattr(self, "_restart_last_advance_ns", None)
            again = not (getattr(self.feeder, "market_first_ties", False) and last == event.receive_ts_ns)
        else:
            book = self.dead_sessions[-1].books[(event.venue, event.instrument_id)]
            again = not (book.sequence is not None and book.sequence >= event.sequence)          # the book's chain had reached this event: it was applied
        self.restart_report["event_in_hand_handed_to_new_process"] = again
        return again

    def _restart_disarm(self) -> None:
        for name in getattr(self, "_restart_hooks", {}):
            self.session.router.__dict__.pop(name, None)
        self._restart_hooks = {}
        self.session.oms.__dict__.pop("advance_time", None)

    def _restart_process(self, now_ns: int, why: str) -> None:
        import copy
        from crypto_stat_arb.plan_store import ParentPlanStore
        old = self.session
        self._restart_disarm()
        wire = [p for p in old.router._pending if p.throttle_action == ThrottleAction.IN_FLIGHT]
        for pending in sorted(wire, key=lambda p: (p.release_ts_ns, p.queue_ordinal)):       # on the wire: it reaches the venue (at the kill time); its answer is lost
            old.router._execute(pending.request, pending.book, deliver=False, venue_ts_ns=max(now_ns, pending.release_ts_ns))
        lost = {"reports_not_delivered": len(old.router._deliveries), "requests_on_the_wire_delivered": len(wire),
                "requests_not_sent": sum(1 for p in old.router._pending if p.throttle_action != ThrottleAction.IN_FLIGHT)}
        old.oms.plan_store.close()
        self.dead_sessions.append(old)
        new = TradingSession(self.app_config, **{**self._session_args, "plan_store": ParentPlanStore(self._restart_store)})
        for key, book in old.books.items():                               # ASSUMED: the venue's snapshot on reconnect = the book as it stands
            new.books[key] = copy.deepcopy(book)
        new.exchange_marks.update(old.exchange_marks)
        if self.config.arb.maker_max_age_s > 0:
            new.oms.order_lifetime_ns = int(self.config.arb.maker_max_age_s * _NS)
        if self.decision_clock is not None:
            new.clock_ns = self.decision_clock.now_ns
        self.strategy = CrossVenueArbStrategy(self.config.pair, self.venue_specs, self._arb_cfg)
        if self.reject_trace is not None:
            self.strategy.rejects = TracedRejects(self.strategy.rejects, self.strategy, self.reject_trace)
        self.shim = ArbSessionStrategy(self.strategy, ledger=new.ledger, oms=new.oms, states=self.states, instruments=self.app_config.instruments,
                                       instrument_id=self.instrument_id, venue_names=self.names, eligibility_policy=new.alignment_policy, view_books=self._decision_views)
        new.strategies.append(self.shim)
        new.strategy = self.shim
        new.feed_lag_provider = old.feed_lag_provider                     # 12 Dec C2
        new.wire_request_hook()
        if self._impact_model is not None and new.oms.hedge_policy.cost_estimate == "record":
            new.oms.impact_model = old.oms.impact_model
        if getattr(self.config.venue_state, "depth_quality", False):
            new.attach_depth_quality(self.states, self._feed_venue)
        if (getattr(self.config.venue_state, "depth_quality", False) or self._impact_model is not None) and new.intent_observer is not None:
            new.intent_observer.layer.set_evidence_provider(self._routing_evidence)
        self.session = self.feeder.session = new
        replay_interlock(session=new)
        recovered = {pid: p.state.value for pid, p in new.oms.plans.items() if p.state.value != "CLOSED"}
        new.oms.hold_new_risk_until_restart_reconciled()
        report = new.oms.reconcile_account_after_restart(dict(self.adapters), now_ns, books=new.books)
        self.restart_report = {"point": self._restart[0], "n": self._restart[1], "kill_ts_ns": now_ns, "why": why, **lost,
                               **({"killed_order_answer_was_waiting": self._killed_order_answer_pending} if hasattr(self, "_killed_order_answer_pending") else {}),
                               "plans_in_store": len(new.oms.plans),
                               "books_at_restart": {f"{v}:{i}": f"{b.state.value}:{b.invalid_reason or ''}" for (v, i), b in new.books.items()},
                               "old_resync_waits": {f"{v}:{i}": str(w) for (v, i), w in old._resync_due.items()},
                               "open_plans_recovered": recovered, "reconciliation": report}

    def _restart_outcome(self) -> dict[str, Any]:
        """What the restart recovered, against what the venues did (the expected state): duplicate client order ids sent to a venue, each order's booked fill against the venue's, the ledger's
        position against the venue's, the hedge orders of each recovered plan, the residual left, and the new risk held for the reconciliation. The uninterrupted arm (`never`) reports the same."""
        if self.restart_report is None:
            self.restart_report = {"point": self._restart[0], "n": self._restart[1], "killed": False}
        sessions = [*self.dead_sessions, self.session]
        sent = Counter(r["request"]["order_id"] for s in sessions for r in s.router.trace if r.get("record_type") == "ORDER_REQUEST" and r["request"].get("action") == "SUBMIT")
        status = {oid: st for a in self.adapters.values() for oid, st in a.order_status.items()}
        booked = {o.order_id: o.filled_quantity for p in self.session.oms.plans.values() for o in p.children}
        fills_differ = {oid: {"booked": str(q), "venue": str(status[oid].cumulative_filled_quantity)} for oid, q in booked.items() if oid in status and status[oid].cumulative_filled_quantity != q}
        known = set(booked) | {o.order_id for p in self.session.oms.plans.values() for o in p.children}
        open_at_venue = sorted(oid for oid, st in status.items() if st.state in (ExecutionEventType.ACKNOWLEDGED, ExecutionEventType.PARTIAL))
        filled_unknown = {oid: str(st.cumulative_filled_quantity) for oid, st in status.items() if st.cumulative_filled_quantity > 0 and oid not in known}
        venue_pos = {f"{v}:{i}": str(q) for v, a in self.adapters.items() for i, q in a.account_snapshot(0).positions.items()}
        ledger_pos = {f"{v}:{i}": str(q) for (v, i), q in self.session.ledger.positions.items()}
        recovered = (self.restart_report.get("open_plans_recovered") or {})
        plans = {pid: {"state": self.session.oms.plans[pid].state.value, "residual_base": str(self.session.oms.plans[pid].residual_base),
                       "hedge_orders": sum(1 for o in self.session.oms.plans[pid].children if str(o.order_role).upper() == "HEDGE"),
                       "hedge_filled": str(sum((o.filled_quantity for o in self.session.oms.plans[pid].children if str(o.order_role).upper() == "HEDGE"), Decimal("0"))),
                       "maker_filled": str(sum((o.filled_quantity for o in self.session.oms.plans[pid].children if str(o.order_role).upper() == "PRIMARY"), Decimal("0")))}
                 for pid in recovered if pid in self.session.oms.plans}
        held = sum(1 for e in self.session.ledger.events if e["event_type"] == "NEW_RISK_HELD_RESTART_RECONCILIATION")
        watched = lambda t: t.startswith(("PARENT_", "RESTART_", "NEW_RISK_HELD"))          # noqa: E731
        per_process = [{"process": k + 1, "ledger_events": len(s.ledger.events), "positions": {f"{v}:{i}": str(q) for (v, i), q in s.ledger.positions.items()},
                        "events": dict(sorted(Counter(e["event_type"] for e in s.ledger.events if watched(e["event_type"])).items())),
                        "parent_slices_not_sent_by_why": dict(Counter(e.get("why", "") for e in s.ledger.events if e["event_type"] == "PARENT_SLICE" and not e.get("sent")).most_common(6))}
                       for k, s in enumerate(sessions)]
        return {**self.restart_report, "outcome": {
            "duplicate_order_ids_sent": sorted(oid for oid, k in sent.items() if k > 1), "orders_sent": len(sent),
            "orders_whose_booked_fill_differs_from_the_venue": fills_differ, "venue_positions": venue_pos, "ledger_positions_after_restart": ledger_pos,
            "recovered_plans_at_end": plans, "new_risk_held_events": held, "per_process": per_process,
            "venue_orders_open_at_end": {oid: oid in known for oid in open_at_venue}, "venue_fills_on_orders_the_last_process_does_not_know": filled_unknown,
            "gate_open_at_end": not (self.session.oms._restart_unreconciled or self.session.oms._restart_account_problems) if self.restart_report.get("reconciliation") else None,
            "problems_at_end": {k: sorted(set(v)) for k, v in self.session.oms._restart_account_problems.items()},
            "books_at_end": {f"{v}:{i}": f"{b.state.value}:{b.invalid_reason or ''}" for (v, i), b in self.session.books.items()}, "resync_log_last_process": self.session.resync_log[:10]}}

    def _regime_tick(self) -> None:
        """Once a second: the maker venue's view book as (volatility, spread, liquidity). Observation only."""
        sec = self.last_ns // _NS
        if sec == self._regime_last_sec:
            return
        book = self.views[self.config.arb.maker_venues[0]]
        if not (book.best_bid > 0 and book.best_ask > 0):
            return
        self._regime_last_sec = sec
        vol, spread, depth, mid = regime_sample(self._regime_prev_mid, book.best_bid, book.best_ask, book.best_bid_size, book.best_ask_size)
        self._regime_prev_mid = mid
        self._regime_samples[sec] = (vol, spread, depth)

    def _lifecycle_orders(self) -> list[dict[str, Any]]:
        """The maker quotes (post-only primary orders) as lifecycle rows, from the ledger's order events: when each was sent, acknowledged, asked to cancel, cancelled, and every fill (time, quantity)."""
        events = [e for e in self.session.ledger.events if e["event_type"] in ("ORDER_LIFECYCLE", "QUOTE_WITHDRAWN", "AMEND_REQUESTED")]
        quotes = {c.order_id: c for plan in self.session.oms.plans.values() for c in plan.children if c.post_only and c.order_role == "PRIMARY"}
        def entry_spread(c):
            sig = self.shim.signals.get(self.session.oms.plans[c.parent_id].opportunity.opportunity_id)
            if sig is None or not (sig.buy_price and sig.sell_price):
                return None
            return (sig.sell_price - sig.buy_price) / ((sig.sell_price + sig.buy_price) / 2.0) * 1e4         # hedge-venue price against the quote's price, bps of the mid: what the quote was entered for
        rows = {oid: {"order_id": oid, "intent_id": quotes[oid].intent_id, "entry_spread_bps": entry_spread(quotes[oid]), "sent_ts": None, "ack_ts": None, "cancel_req_ts": None, "cancel_conf_ts": None, "fills": [], "withdrawn": False, "cancel_while_sent": False, "amend_ts": []} for oid in quotes}
        cum: dict[str, Decimal] = {}
        for e in events:
            oid, ts = e.get("order_id"), e["ts_ns"] / _NS
            if oid not in rows:
                continue
            r, kind = rows[oid], e["event_type"]
            if kind == "QUOTE_WITHDRAWN":
                r["withdrawn"] = True
            elif kind == "AMEND_REQUESTED":
                r["amend_ts"].append(ts)
            else:
                ev = e.get("lifecycle_event")
                if ev == "SENT" and r["sent_ts"] is None:
                    r["sent_ts"] = ts
                elif ev == "ACKNOWLEDGED" and r["ack_ts"] is None:
                    r["ack_ts"] = ts
                elif ev == "CANCEL_REQUESTED" and r["cancel_req_ts"] is None:
                    r["cancel_req_ts"] = ts
                    r["cancel_while_sent"] = r["ack_ts"] is None and not r["fills"]
                elif ev == "CANCELLED" and r["cancel_conf_ts"] is None:
                    r["cancel_conf_ts"] = ts
                filled = Decimal(str(e.get("cumulative_filled_quantity", 0)))
                if filled > cum.get(oid, Decimal("0")):
                    r["fills"].append([ts, float(filled - cum.get(oid, Decimal("0")))])
                    cum[oid] = filled
        return [r for r in rows.values() if r["sent_ts"] is not None]

    def _ems_coverage(self) -> dict[str, Any]:
        from crypto_stat_arb.metrics import ems_path_coverage
        s = self.session
        children = [c for plan in s.oms.plans.values() for c in plan.children]
        hedge_ids = {oid for ids in s.oms._chain_children.values() for oid in ids}
        journal = list(s.intent_observer.layer.journal) if s.intent_observer is not None else []
        layer_cfg = s.intent_observer.layer.config.as_dict() if s.intent_observer is not None and hasattr(s.intent_observer.layer, "config") else None
        return ems_path_coverage(s.ledger.events, journal, children, hedge_ids, self.executor.diag, self.strategy.clip_binding, self.ticks, getattr(self, "_lifecycle_rows", []), layer_cfg)

    def _lifecycle(self, fills_rows, markout_rows) -> dict[str, Any]:
        from crypto_stat_arb.metrics import lifecycle_report, pair_economics
        journal = list(self.session.intent_observer.layer.journal) if self.session.intent_observer is not None else []
        pairs = pair_economics(fills_rows, journal)["rows"] if journal else []
        chains = [dict(c.as_record(), parent_id=pid) for pid, group in self.session.oms.hedge_chains.items() for c in group.values()]
        orders = self._lifecycle_orders()
        pnl: dict[str, float] = {}
        for p in pairs:
            if p.get("pair_net_bps") is not None:
                pnl[p["maker_intent_id"]] = pnl.get(p["maker_intent_id"], 0.0) + float(p["pair_net_bps"]) / 1e4 * float(p["qty"]) * float(p["maker_price"])
        for r in orders:
            r["net_pnl_usdt"] = pnl.get(r["intent_id"])
        self._lifecycle_rows = orders
        predictions = getattr(self, "_predictions", None)           # Step 5e: set by _cost_chain only when a hedge chain carried an estimate; None otherwise and the report is as before
        return lifecycle_report(orders, pairs, markout_rows, chains, self._regime_samples, self.regime_boundaries, **({"predictions": predictions} if predictions is not None else {}))

    def _host_stream(self, events: Iterable) -> Iterable:
        """12 Dec C5: the events, with those `_host_feed_lag` has read ahead handed out first."""
        self._host_events_src = iter(events)
        while True:
            event = self._host_ahead.popleft() if self._host_ahead else next(self._host_events_src, None)
            if event is None:
                return
            yield event

    def _host_feed_lag(self, venue: str) -> dict:
        """C5: the live feed's book_feed_lag, on the host queue: the book frames of `venue` that have arrived by the host's time and have not been handled; the lag is the wait of the oldest."""
        now = self.latency_model.host_now()
        while not self._host_ahead or self._host_ahead[-1].receive_ts_ns <= now:
            event = next(self._host_events_src, None) if self._host_events_src is not None else None
            if event is None:
                break
            self._host_ahead.append(event)
        waiting = [e.receive_ts_ns for e in self._host_ahead if isinstance(e, MarketEvent) and e.venue == venue and e.receive_ts_ns <= now]
        waiting += [j[3] for j in self.latency_model.host["jobs"] if j[0] > now and j[2] == f"book:{venue}"]          # order turns: a frame this replay has handled and the live loop would still have waiting
        return {"lag_ns": max(0, now - min(waiting)) if waiting else 0, "queued_frames": len(waiting)}

    def _derivative(self, ticker: DerivativeTicker) -> None:
        """A recorded derivatives frame (mark, index, funding): the session keeps the venue's mark for the margin check (and settles funding when it is configured). Nothing else moves."""
        if self.latency_model is not None and self.latency_model.host is not None:
            self.latency_model.host_message("derivative", ticker.receive_ts_ns, f"derivative:{ticker.venue}")
        self.session.on_derivative(ticker)
        if ticker.mark_price is not None:
            self._exchange_mark_venues.add(ticker.venue)
            self.mark_ticks["exchange_mark"] += 1

    def _equity_tick(self, now_ns: int) -> None:
        """Equity curve (OFF): a sample every 1 s of event time (ASSUMED step) and at each new fill; a sample that cannot be taken (a book not VALID) is counted, never filled in."""
        fills = self.session.ledger.events
        new_fill = False
        while self._equity_fills_seen < len(fills):
            new_fill = new_fill or fills[self._equity_fills_seen].get("event_type") == "FILL"
            self._equity_fills_seen += 1
        due = self._equity_next_ns is None or now_ns >= self._equity_next_ns
        if not (due or new_fill):
            return
        if due:
            self._equity_next_ns = (now_ns // 1_000_000_000 + 1) * 1_000_000_000
        row = self.session.equity_sample(now_ns)
        if row is None:
            self.equity_missing += 1
            return
        if self.equity_exclusion is not None:
            self._equity_all.append((row["ts"], row["equity"]))
        if self.equity_exclusion is not None and self.equity_exclusion.observe(row["ts"], self.session.equity_unsafe_books(row["positions"]), new_fill):
            return                                                              # a relevant book UNSAFE: left out, counted, never filled in
        if self.equity_exclusion is not None:
            row["book_health"] = self.session.equity_book_health()               # the per-sample flag (switch ON only: OFF rows are unchanged)
        row["at_fill"] = new_fill
        self.equity_curve.append(row)

    def equity_outputs(self) -> tuple[list, dict]:
        """The curve rows and session_equity_risk.json (drawdown, daily P&L, ratios, VaR, exposure, the pair-to-equity bridge)."""
        from crypto_stat_arb.metrics import equity_risk_report, pair_equity_bridge, pair_economics
        s = self.session
        fills = [e for e in s.ledger.events if e.get("event_type") == "FILL"]
        cap = float(sum(Decimal(str(v)) for v in (self.raw_config.get("risk", {}).get("initial_capital_by_venue") or {}).values()))
        start_ns, end_ns = (self.first_ns or 0), (self.last_ns or 0)
        exclusion = self.equity_exclusion.summary(len(self.equity_curve), self.equity_missing) if self.equity_exclusion is not None else None
        if exclusion is not None and exclusion["status"] != "OK":                # too few valid samples: say so, with no curve and no curve metrics (exposure reads the fills only)
            from crypto_stat_arb.metrics import drawdown as all_samples_drawdown, exposure_summary
            return [], {"label": "EXPLORATORY: equity curve NOT produced: too few valid samples after the UNSAFE-book exclusion (see unsafe_exclusion)", "status": exclusion["status"],
                        "samples": len(self.equity_curve), "missing_samples": self.equity_missing, "opening_capital_usdt": cap,
                        "drawdown": None, "drawdown_common_mid": None, "daily_pnl": None, "daily_max_drawdown": None, "ratios": None, "var_1min": None, "pair_equity_bridge": None,
                        "exposure": exposure_summary(fills, start_ns, end_ns), "unsafe_exclusion": exclusion,
                        # the second figure survives (coordinator spec, owner 3 Dec: "exclude must mean a second figure, not a replacement"): the all-samples drawdown is still reported
                        "drawdown_all_samples": {**all_samples_drawdown(self._equity_all, cap), "mark": "each position at its own venue's mid, UNSAFE samples INCLUDED (the curve without the exclusion)"}}
        report = equity_risk_report(self.equity_curve, opening_capital=cap, fills=fills, start_ns=start_ns, end_ns=end_ns, missing_samples=self.equity_missing)
        if exclusion is not None:
            from crypto_stat_arb.metrics import common_mid_drawdown, drawdown
            report["status"] = exclusion["status"]
            report["drawdown"]["mark"] = "each position at its own venue's mid (includes the cross-venue basis)"
            report["drawdown_common_mid"] = common_mid_drawdown(self.equity_curve, cap)
            report["drawdown_all_samples"] = {**drawdown(self._equity_all, cap), "mark": "each position at its own venue's mid, UNSAFE samples INCLUDED (the curve without the exclusion)"}
            report["unsafe_exclusion"] = exclusion
        journal = list(s.intent_observer.layer.journal) if s.intent_observer is not None else []
        links: dict = {}
        pe = pair_economics(fills, journal, links=links)
        last = self.equity_curve[-1] if self.equity_curve else None
        if last is not None:
            report["pair_equity_bridge"] = pair_equity_bridge(fills, pe["rows"], links, ledger_cash=float(sum(s.ledger.cash_deltas.values(), Decimal("0"))),
                                                              positions_end=last["positions"], mids_end=last["mids"])
            report["pair_equity_bridge"]["at"] = "the last curve sample (cash at the end of the run; positions and mids of that sample)"
        report["labels"] = {"exposure_tracker_of_the_old_engine": "net-position equity at the average mid (basis excluded): not this curve",
                            "metrics.time_weighted_return": "a PLAN-P&L return (plan net by the plan's start day), not an equity return"}
        return list(self.equity_curve), report

    def _keepalive_until(self, ts_ns: int) -> None:
        """W12 item 7 (--keepalive-notes, OFF): every recorded control frame of a book connection up to this event proves that venue's feed alive, as the live service applies it."""
        notes = self.keepalive_notes
        if notes is None:
            return
        while self._keepalive_pos < len(notes) and notes[self._keepalive_pos][0] <= ts_ns:
            ts, venue = notes[self._keepalive_pos]
            self.session.note_venue_message(venue, ts)
            self._keepalive_pos += 1

    def _markout_pre_event(self, event) -> None:
        """W12 item 5 (markout_resolve "exact", OFF): the plain tracker's horizons that have passed are resolved on the mids as they stand BEFORE this event (the mid as of each horizon)."""
        if self.markout_exact:
            self.session.resolve_markouts(event.receive_ts_ns)

    def _age_kw(self) -> dict:
        return {} if self.decomp is None else _markout_age_kw(self.decomp, self._mid_pre_ts)

    def _decomp_after(self, event) -> None:
        """Record the fills this event caused with the mid before it, then move that mid on to the state after it."""
        events = self.session.ledger.events
        while self._decomp_pos < len(events):
            e = events[self._decomp_pos]
            self._decomp_pos += 1
            if e.get("event_type") != "FILL":
                continue
            if not _record_markout_fill(self.decomp, e, e["ts_ns"] / _NS, self._mid_pre, self._mid_pre_ts):
                self.decomp_skipped_no_mid += 1
        self._move_mid_pre(event)

    CC_LEVELS = 50
    CC_PRE_VWAP_S = 300.0                    # user 7 Dec: the pre-order VWAP window (CoinRoutes' definition: the 5 minutes before the order)

    def _cost_chain_after(self) -> None:
        """Phase 4 P3: snapshot the view books at each OPPORTUNITY, FILL and HEDGE_CHAIN_OPENED ledger event booked in this event (the books as they stood when it was booked)."""
        events = self.session.ledger.events
        snap = None
        while self._cc_pos < len(events):
            e = events[self._cc_pos]
            self._cc_pos += 1
            kind = e.get("event_type")
            if kind not in ("OPPORTUNITY", "FILL", "HEDGE_CHAIN_OPENED"):
                continue
            if snap is None:
                snap = {self.names[f]: {"bid": v.levels("bid", self.CC_LEVELS), "ask": v.levels("ask", self.CC_LEVELS)} for f, v in self.views.items() if v.ready}
            if kind == "OPPORTUNITY":
                oid = (e.get("opportunity") or {}).get("opportunity_id") or e.get("opportunity_id")
                self._cc_snaps[("opp", oid)] = snap
            elif kind == "FILL":
                self._cc_snaps[("fill", e.get("fill_id"))] = snap
            else:
                self._cc_snaps[("chain", e.get("maker_order_id"), int(e["ts_ns"]))] = snap

    def _cost_chain(self, fills: list[dict], signals: list[dict], orders: list[dict]) -> dict[str, Any]:
        """Phase 4 P3: build each fully hedged pair's chain from the run's records and call metrics.shortfall_split(..., chains=)."""
        from crypto_stat_arb.metrics import pair_economics, pair_ledger, shortfall_split, window_vwap
        s = self.session
        journal = list(s.intent_observer.layer.journal) if s.intent_observer is not None else []
        links: dict = {}
        rows = pair_economics(fills, journal, links=links)["rows"] if journal else []
        fill_by = {f["fill_id"]: f for f in fills}
        sig_by = {g["opportunity_id"]: g for g in signals}
        intents = {r["intent_id"]: r for r in journal if r.get("event") == "intent"}
        first_child: dict[str, str] = {}
        for r in journal:
            if r.get("event") == "child":
                first_child.setdefault(r["intent_id"], r["order_id"])
        limit_of = {o["order_id"]: o.get("limit_price") for o in orders}
        funding_events = [{"ts": e.effective / _NS, "venue": e.venue, "amount": sum(float(p.quantity) for p in e.postings if str(p.asset).upper().startswith("USD"))}
                          for e in s.ledger.economics.events if str(e.event_type) == "FUNDING"]
        fund_by_intent: dict[str, float] = {}
        if funding_events:
            books = {v: b for (v, _i), b in s.books.items()}
            mids = {v: float((b.best_bid + b.best_ask) / 2) for v, b in books.items() if b.bids and b.asks}
            pl = pair_ledger(fills, rows, links, close_pairs=getattr(self.strategy.config, "close_pairs", "off"), funding_events=funding_events, closeout_price=lambda *a: None,
                             taker_fee_bps={}, ledger_cash=float(sum(s.ledger.cash_deltas.values(), Decimal(0))), positions_end={v: float(q) for (v, _i), q in s.ledger.positions.items()}, mids_end=mids)
            for p in pl["pairs"]:
                fund_by_intent[p["pair_id"].split(":", 1)[1]] = sum(p["funding_by_venue"].values())
        chains, signal_of, touch = {}, {}, {}
        fees = {self.names[f]: (float(sp.fees.maker_bps), float(sp.fees.taker_bps)) for f, sp in self.venue_specs.items()}
        # Build instructions of 7 Dec, Step 5f (execution.hedge.cost_estimate record; nothing below runs without such a row): the estimate written when each hedge chain opened, joined to the
        # chain's children. A child's prediction is its own venue's part of that estimate.
        est_by_chain = {e.get("chain_id"): e["estimate"] for e in s.ledger.events if e.get("event_type") == "HEDGE_CHAIN_BOOK_COST" and e.get("estimate")}
        chain_of = {oid: cid for cid, ids in s.oms._chain_children.items() for oid in ids} if est_by_chain else {}

        def predicted(kid: dict) -> dict:
            est, v = est_by_chain.get(chain_of.get(kid["order_id"])), kid["first"].get("venue")
            if est is None:
                return {}
            return {"predicted": {"venue": v, "static_walk_bps": est.get("static_walk_bps"), "arrival_bps": (est.get("arrival_bps") or {}).get(v, {"missing": f"the estimate has no row for {v}"}),
                                  "confidence": (est.get("confidence") or {}).get(v, "insufficient"), "size_max_base": (est.get("arrival_size_max_base") or {}).get(v)}}
        empty = (array("d"), array("d"), array("d"))
        vwap = lambda venue, t0, t1: window_vwap(*self._cc_tape.get(venue, empty), t0, t1)
        partial = []
        for row, (maker_ids, hedge_ids) in zip(rows, links.get("rows", [])):
            if not row.get("fully_hedged") and maker_ids and maker_ids[0] in fill_by:      # user 7 Dec: a pair not fully hedged gets realised / outstanding / marked-residual terms
                partial.append(self._partial_pair(row, fill_by[maker_ids[0]], [fill_by[h] for h in hedge_ids if h in fill_by]))
            if not (row.get("fully_hedged") and maker_ids and hedge_ids and maker_ids[0] in fill_by):
                continue
            mf = fill_by[maker_ids[0]]
            hv, side = row["hedge_venue"], ("bid" if row["maker_side"] == "buy" else "ask")
            levels = lambda snap: (snap or {}).get(hv, {}).get(side)
            sig = sig_by.get(mf.get("opportunity_id"))
            if sig is None:
                continue
            signal_of[row["maker_intent_id"]] = sig
            upd = ((mf.get("order") or {}).get("state_updates") or [{}])[-1]
            hint = intents.get(row.get("hedge_intent_id") or "", {})
            h2_ts = hint.get("created_ts")
            h2_snap = None
            for key, v in self._cc_snaps.items():
                if key[0] == "chain" and key[1] == mf["order_id"] and h2_ts is not None and abs(key[2] / _NS - h2_ts) < 1e-6:
                    h2_snap = v
                    break
            kids: dict[str, dict] = {}
            for hid in hedge_ids:
                f = fill_by.get(hid)
                if f is None:
                    continue
                k = kids.setdefault(f["order_id"], {"order_id": f["order_id"], "qty": 0.0, "notional": 0.0, "fee": 0.0, "first": f})
                q = float(f["fill_quantity"])
                k["qty"] += q
                k["notional"] += q * float(f["fill_price"])
                k["fee"] += float(f.get("fee_delta") or f.get("fee") or 0.0)
                if int(f["ts_ns"]) < int(k["first"]["ts_ns"]):
                    k["first"] = f
            children = [{"order_id": k["order_id"], "qty": k["qty"], "avg": k["notional"] / k["qty"], "fee": k["fee"], "h3_levels": levels(self._cc_snaps.get(("fill", k["first"]["fill_id"]))),
                         "h3_ts": int(k["first"]["ts_ns"]) / _NS, **predicted(k)} for k in sorted(kids.values(), key=lambda x: int(x["first"]["ts_ns"])) if k["qty"] > 0]
            pl_lim = limit_of.get(first_child.get(row["maker_intent_id"], ""))
            # User 7 Dec (execution benchmarks). Cost calculator: the hedge-side levels of every venue but the maker venue when the hedge intent was created (H2; the maker fill's books when that
            # snapshot is missing), each with its taker fee. VWAP: each leg's venue, from the signal to the pair's last hedge fill, and the CC_PRE_VWAP_S before the signal.
            mvn = row.get("maker_venue") or mf.get("venue")
            cc_snap, cc_basis, cc_ts = (h2_snap, "the strategy's view books when the hedge intent was created (H2)", h2_ts) if h2_snap else \
                (self._cc_snaps.get(("fill", mf["fill_id"])), "the strategy's view books at the maker fill (H1): none recorded at the hedge intent", int(mf["ts_ns"]) / _NS)
            t_sig = float(sig["ts"])
            t_end = max([int(fill_by[h]["ts_ns"]) for h in hedge_ids if h in fill_by] + [int(mf["ts_ns"])]) / _NS
            benchmarks = {"cost_calculator": {"basis": cc_basis, "ts": cc_ts, "venues": {v: {"taker_bps": fees[v][1], "levels": b[side]} for v, b in sorted((cc_snap or {}).items())
                                                                                         if v != mvn and v in fees and b.get(side)},
                                                 "touch": {v: [b["bid"][0][0], b["ask"][0][0]] for v, b in sorted((cc_snap or {}).items()) if b.get("bid") and b.get("ask")}},   # Step 3a (8 Dec): consolidated mid
                          "vwap": {"window": [t_sig, t_end], "pre_window": [t_sig - self.CC_PRE_VWAP_S, t_sig],
                                   **{leg: {"venue": v, "interval": vwap(v, t_sig, t_end), "pre": vwap(v, t_sig - self.CC_PRE_VWAP_S, t_sig)} for leg, v in (("maker", mvn), ("hedge", hv))}}}
            chains[row["maker_intent_id"]] = {
                "placed_limit": None if pl_lim is None else float(pl_lim), "filled_limit": None if (mf.get("order") or {}).get("limit_price") is None else float(mf["order"]["limit_price"]),
                "fill_venue_ts": (upd.get("event_ts_ns") or 0) / _NS or None, "fill_message_ts": (upd.get("observed_ts_ns") or 0) / _NS or None,
                "h0_levels": levels(self._cc_snaps.get(("opp", mf.get("opportunity_id")))), "h1_levels": levels(self._cc_snaps.get(("fill", mf["fill_id"]))), "h1_ts": int(mf["ts_ns"]) / _NS,
                "h2_levels": levels(h2_snap), "h2_ts": h2_ts, "children": children, "maker_fee": float(mf.get("fee_delta") or mf.get("fee") or 0.0),
                "funding_actual_usdt": fund_by_intent.get(row["maker_intent_id"]) if funding_events else None, "benchmarks": benchmarks}
            for snap_key, ts in ((("fill", mf["fill_id"]), int(mf["ts_ns"]) / _NS),) + tuple((("fill", c["first"]["fill_id"]), int(c["first"]["ts_ns"]) / _NS) for c in kids.values()):
                lv = levels(self._cc_snaps.get(snap_key))
                if lv:
                    touch[(hv, round(ts, 6), side)] = float(lv[0][0])
        mv = next(iter(self.strategy.config.maker_venues), None)
        mk = self.names.get(mv) if mv else None
        assumed = (fees[mk][0] + next(t for v, (_m, t) in fees.items() if v != mk)) if mk in fees else 0.0
        res = shortfall_split(rows, signal_of, lambda v, t, side: touch.get((v, round(t, 6), side)), assumed, chains=chains, reps=200)
        if est_by_chain:                                  # Step 5e: one calibration sample per hedge child with an estimate: the predicted arrival cost against the realised routing drift (H2 to H3)
            kid_of = {c["order_id"]: (c["predicted"], ch.get("h2_ts")) for ch in chains.values() for c in ch["children"] if "predicted" in c}
            self._predictions = []
            for x in res["chains"]:
                if x.get("order_id") not in kid_of:
                    continue
                pred, h2_ts = kid_of[x["order_id"]]
                arrival, size = pred["arrival_bps"], pred.get("size_max_base")
                self._predictions.append({"ts": h2_ts if h2_ts is not None else x.get("h3_ts"), "venue": pred["venue"], "size_max_base": float(size) if size is not None else None,
                                          "predicted": arrival if "missing" not in arrival else None, "realised_bps": x["routing_drift_bps"], "confidence": pred["confidence"]})
        return {"cost_chain": {"label": res["chain_label"], "assumed_fee_bps": assumed, "chain_pairs": res["chain_pairs"], "excluded": res["chain_excluded"],
                               "max_abs_residual_bps": res["chain_max_abs_residual_bps"], "plain_split_excluded": res["excluded"], "funding_observed": bool(funding_events),
                               "book_basis": "the view book (the strategy's own, with the feed delay) when the ledger event was booked",
                               "benchmarks": {"label": "EXPLORATORY: execution benchmarks beside the chain (user 7 Dec; CoinRoutes' public definitions), bps of the maker fill price, positive = cost; "
                                                       "not parts of the shortfall. Cost calculator after taker fees; the VWAPs before fees, from the public prints the replay delivered",
                                              "terms": res.get("chain_benchmarks") or {}, "pre_window_s": self.CC_PRE_VWAP_S, "time_basis": "the replay's arrival time of each print",
                                              "prints": {v: len(t[0]) for v, t in sorted(self._cc_tape.items())}, "prints_placed_at_the_later_time": dict(sorted(self._cc_tape_late.items())),
                                              "taker_bps": {v: f[1] for v, f in sorted(fees.items())}},
                               "partial_pairs": self._partial_pairs_block(partial),
                               **({"predicted": {"label": "EXPLORATORY: the hedge-cost estimate at the hedge decision beside the realised terms (predicted walk beside execution_walk, predicted "
                                                          "arrival cost beside routing_drift); record only, SIMULATED fills",
                                                 "terms": res["chain_predicted"]}} if res.get("chain_predicted") else {})},
                "_cost_chain": res["chains"]}

    def _partial_pair(self, row: dict, maker_fill: dict, hedge_fills: list[dict]) -> dict[str, Any]:
        """User 7 Dec: the terms of one pair that is not fully hedged (metrics.partial_hedge_terms), marked on the strategy's view book of the hedge venue at the last hedge fill (at the maker
        fill when nothing was hedged), on the side a hedge would hit. With no hedge venue on the row (no hedge intent), the one other venue of the snapshot; none when there are several."""
        from crypto_stat_arb.metrics import partial_hedge_terms
        side = "bid" if row["maker_side"] == "buy" else "ask"
        last = max(hedge_fills, key=lambda f: int(f["ts_ns"])) if hedge_fills else maker_fill
        snap = self._cc_snaps.get(("fill", last["fill_id"])) or {}
        venue = row.get("hedge_venue")
        if venue is None:
            others = [v for v in snap if v != (row.get("maker_venue") or maker_fill.get("venue"))]
            venue = others[0] if len(others) == 1 else None
        when = "the last hedge fill" if hedge_fills else "the maker fill (nothing hedged)"
        return partial_hedge_terms(row, hedge_fills, (snap.get(venue) or {}).get(side) if venue else None, mark_venue=venue, mark_ts=int(last["ts_ns"]) / _NS,
                                   mark_basis=f"the strategy's view book of the hedge venue at {when}" if venue else "no hedge venue on the row and not one other venue in the snapshot")

    @staticmethod
    def _partial_pairs_block(rows: list[dict]) -> dict[str, Any]:
        """User 7 Dec: the partial pairs' rows and their sums. A sum over the marked residual counts only the rows that have a mark; the rows without one are counted apart."""
        marked = [r for r in rows if r["marked_residual_usdt"] is not None]
        return {"label": "EXPLORATORY: maker fills NOT fully hedged (user 7 Dec; review section 3), USDT and bps of the maker notional, positive = money made. realised = the hedged part from "
                         "observed fills; marked_residual = the outstanding quantity at the hedge venue's view book when the hedge stopped, before the hedge fee (not a P&L line: the pair ledger "
                         "and the equity bridge carry these fills, and any unwind, as their own lines)",
                "count": len(rows), "by_case": dict(Counter(r["case"] for r in rows)), "by_mark_basis": dict(Counter(r["mark_basis"].split(" (")[0] for r in rows)),
                "qty": sum(r["qty"] for r in rows), "hedged_qty": sum(r["hedged_qty"] for r in rows), "outstanding_qty": sum(r["outstanding_qty"] for r in rows),
                "realised_usdt": sum(r["realised_usdt"] for r in rows), "marked_residual_usdt": sum(r["marked_residual_usdt"] for r in marked),
                "rows_without_a_mark": len(rows) - len(marked), "rows": rows}

    def _move_mid_pre(self, event) -> None:
        """The pre-event mid moves on to the state after `event` (a book event only)."""
        if event is not None and not isinstance(event, TradeEvent):
            if self.markout_views and event.venue in self._mid_pre_ts:
                from array import array
                self._book_gaps.setdefault(event.venue, array("d")).append(event.receive_ts_ns / _NS - self._mid_pre_ts[event.venue])
            self._mid_pre_ts[event.venue] = event.receive_ts_ns / _NS
            book = self.session.books[(event.venue, event.instrument_id)]
            if book.bids and book.asks:
                self._mid_pre[event.venue] = float((book.best_bid + book.best_ask) / 2)

    def _quote_after(self, event, move_mid: bool) -> None:
        """Phase 4 P1: each maker quote (post-only primary) that reached its first terminal state in this event is recorded at its end with the mid before the event, tag order_id; then (only when the
        decomposed markouts are off: they move the same mid) the pre-event mid moves on. Observe-only."""
        events = self.session.ledger.events
        plans = self.session.oms.plans
        while self._quote_pos < len(events):
            e = events[self._quote_pos]
            self._quote_pos += 1
            if self.markout_views and e.get("event_type") == "FILL" and e.get("fill_id") is not None:
                self._fill_mids[e["fill_id"]] = {"ts": e["ts_ns"] / _NS, "mids": dict(self._mid_pre)}       # P2: the mids before this fill's event
                continue
            if e.get("event_type") != "ORDER_STATE_UPDATE_APPLIED" or e.get("resolved_order_state") not in ("FILLED", "CANCELLED", "REJECTED", "TIMED_OUT"):
                continue
            oid = e.get("order_id")
            if oid in self._quote_end_ts:
                continue
            plan = plans.get(e.get("parent_id"))
            child = next((c for c in plan.children if c.order_id == oid), None) if plan is not None else None
            if child is None or not child.post_only or child.order_role != "PRIMARY":
                continue
            ts = e["ts_ns"] / _NS
            self._quote_end_ts[oid] = ts
            m0 = self._mid_pre.get(child.venue)
            if m0 is None or m0 <= 0 or child.limit_price is None:
                self.quote_ends_skipped_no_mid += 1
                continue
            self.quote_ends.record_fill(ts, child.venue, child.side.value.lower(), float(child.limit_price), float(child.quantity), "quote_end", mid_at_fill=m0, tags={"order_id": oid})
        if move_mid:
            self._move_mid_pre(event)

    def _feed_venue(self, core_name: str) -> str:
        return next(v for v, n in self.names.items() if n == core_name)

    def _routing_evidence(self, venue: str, side: str, now_s: float, qty: float | None = None) -> dict | None:
        """The routing evidence the layer journals with a decision, for the side the order consumes of one venue's book (steps B, C, E, F; OBSERVATION ONLY, nothing is sent from it):
          depth_quality  gap depth, survival, cancel-to-trade, spike (VenueState), when depth_quality is on
          impact         the level-2 peak estimate in bps for `qty` at the decision, when config.impact has a curve
          order_split    what the order split (Cont and Kukanov) would have chosen for `qty`: its inputs and the market and limit parts, when config.split is set"""
        fv = self._feed_venue(venue)
        view, state = self.views[fv], self.states[fv]
        out: dict = {}
        dq = state.depth_quality(view, now_s, side)
        if dq is not None:
            out["depth_quality"] = dq
        peak = None
        if self._impact_model is not None and qty:
            cfg = self.config.impact
            touch = (view.best_ask if side == "ask" else view.best_bid) if view.ready else 0.0
            dk = None
            if touch > 0:
                limit = touch * (1.0 + cfg.depth_k_bps / 1e4) if side == "ask" else touch * (1.0 - cfg.depth_k_bps / 1e4)
                dk = view.depth_within(side, limit)
            peak = self._impact_model.peak_mid_move_bps(float(qty), depth_k=dk)
            out["impact"] = {"peak_bps": peak, "form": cfg.form, "depth_k": dk, "tier": 2, "label": cfg.label + " (a fitted curve, a PROXY: not checked against real fills)"}      # tier: owner 2 Dec
        if self._split_cfg is not None and qty and dq is not None and view.ready:
            out["order_split"] = self._split_evidence(fv, view, state, side, float(qty), now_s, dq, peak)
        return out or None

    def _split_evidence(self, fv: str, view, state, consumed: str, qty: float, now_s: float, dq: dict, peak: float | None) -> dict:
        cfg, specs = self._split_cfg, self.venue_specs[fv]
        rest_side = "ask" if consumed == "bid" else "bid"                       # a limit order of ours would rest on the OTHER side of the book, at its touch
        levels = view.levels(rest_side, 1)
        queue = levels[0][1] if levels else 0.0
        recent = state.recent_volume(rest_side, now_s, cfg.volume_window_s) or 0.0
        scale = max(recent, cfg.min_recent_volume)
        samples = tuple(r * scale for r in self._outflow_ratios)
        survival = (dq["survival"][consumed] or {}).get("mean", 1.0)
        gap = dq["gap"][consumed]
        depth_k = DisplayedDepthImpact().effective_depth_within_cap(view.levels(consumed, 80), (view.best_ask if consumed == "ask" else view.best_bid) * (1.0 + (1 if consumed == "ask" else -1) * 10.0 / 1e4), consumed == "ask", survival)
        cap = min(depth_k, gap["depth"]) if gap["status"] == "GAP" and gap["depth"] is not None else depth_k
        v = SplitVenue(fv, True, queue, samples, view.spread_bps / 2.0, specs.fees.taker_bps, -specs.fees.maker_bps, cfg.adverse_bps, peak or 0.0, cap)
        d = split_single_venue(qty, v, cfg.lambda_u_bps, lambda_o_bps=cfg.lambda_o_bps)
        return {"market": d.market.get(fv, 0.0), "limit": d.limit.get(fv, 0.0), "p": d.p, "status": d.status, "method": d.method,
                "inputs": {"queue_ahead": queue, "recent_volume": recent, "outflow_samples": len(samples), "half_spread_bps": v.half_spread_bps, "taker_fee_bps": v.fee_bps, "rebate_bps": v.rebate_bps,
                           "adverse_bps": v.adverse_bps, "impact_bps": v.impact_bps, "lambda_u_bps": cfg.lambda_u_bps, "max_market_qty": cap, "survival_mean": survival, "horizon_s": cfg.horizon_s},
                "label": cfg.label + ", OBSERVATION ONLY: nothing was sent from this split"}

    def _impact_sync(self, fv: str, now_s: float, ets) -> float:
        """Level 3: the price shift (price units) venue `fv`'s feed carries at `now_s`. When the whole-tick shift changed, the view is re-seeded from its OWN current levels moved by the difference, and the maker fill engine
        is told as it is for any snapshot (a depth change moves queues, never fills an order)."""
        ov = self.impact
        if not ov.orders:
            return 0.0
        view = self.views[fv]
        mid = view.mid if view.ready else 0.0
        if mid <= 0:
            return self._impact_dp[fv]
        t = now_s
        if self.raw_books is not None:                                     # A5 (R-3): timed by when the event executed at the exchange; receive time, counted, before the clock has a sample (owner 1 Dec)
            if ets is not None:
                t = ets
                self.impact_timing["exchange_time"] += 1
            else:
                self.impact_timing["receive_time_fallback"] += 1
        k = ov.shift_ticks(fv, t, mid)
        if k != ov.applied_ticks[fv]:
            delta = round((k - ov.applied_ticks[fv]) * self.ticks[fv], 12)
            bids = [[round(p + delta, 8), q] for p, q in view.levels("bid", 100_000)]
            asks = [[round(p + delta, 8), q] for p, q in view.levels("ask", 100_000)]
            ov.applied_ticks[fv] = k
            self._impact_dp[fv] = round(k * self.ticks[fv], 12)
            if self.raw_books is not None:                                 # A5: the core book follows the same shift, re-priced from its raw copy (no event: no snapshot, no release)
                key = (self.names[fv], self.instrument_id)
                reprice_core_book(self.session.books[key], self.raw_books[key], self._impact_dp[fv])
            if bids and asks:
                view.apply_snapshot(bids, asks, now_s)
                self.states[fv].on_book(view, now_s)
                adapter = self.adapters[self.names[fv]]
                self._deliver(adapter, adapter.feed_snapshot(view, now_s, ets), int(now_s * _NS), int(now_s * _NS))
        return self._impact_dp[fv]

    def _depth_evidence(self, venue: str, side: str, now_s: float) -> dict | None:
        """The routing evidence the layer journals with a decision: the gap depth and flicker of `side` of one venue's book (the side the order consumes), from the venue's own VenueState."""
        fv = self._feed_venue(venue)
        return self.states[fv].depth_quality(self.views[fv], now_s, side)

    def _dead_feed_gate(self, now_s: float) -> bool:
        """The profile's MANDATORY timing.dead_feed_s gate on the view books' absolute age, the same rule as the backtester's `_dead_feed_blocks` (`timing.dead_feed_blocks`)."""
        cfg = self.config.timing
        if cfg is None:
            return False
        max_age = cfg.max_book_age_s if cfg.max_book_age_s is not None else self.config.arb.max_book_age_s
        return dead_feed_blocks({v: self.views[v].age_s(now_s) for v in self.venues}, max_age, cfg.dead_feed_s, self._feed_state, self.timing_stats)

    def _book_only_suspension(self, venue: str, now_ns: int) -> None:
        """Owner 8 Nov (Q-G1): suspended seconds reported BOTH ways. The session's gate measures age from the venue's last message of any kind; this counts the same blocks with age from the last BOOK
        change only (the older reading), so the part of the suspension that is only a quiet best-bid/ask feed shows."""
        self._last_book_ns[venue] = now_ns
        limit = self.session.cfg.max_book_age_ns
        blocked = any(
            (now_ns - self._last_book_ns.get(v, -10 ** 18)) > limit or self.session.books[(v, self.instrument_id)].state.value in ("SYNCING", "GAP_DETECTED", "CHECKSUM_FAILED", "INVALID_DATA", "PRICE_ANOMALY")
            for v in (self.names[x] for x in self.venues))
        if blocked and self._bo_since is None:
            self._bo_since = now_ns
        elif not blocked and self._bo_since is not None:
            self._bo_intervals.append((self._bo_since, now_ns))
            self._bo_since = None

    def _common_window_ns(self) -> tuple[int, int] | None:
        """The span in which BOTH venues have data (owner 8 Nov): from the later first message to the earlier last message. The Binance tape ends at about 17 h on 2022-01-05 and 2022-01-13."""
        if len(self.venue_span) < len(self.venues):
            return None
        return max(v[0] for v in self.venue_span.values()), min(v[1] for v in self.venue_span.values())

    def _seconds_by_day(self, intervals, clip: tuple[int, int] | None) -> dict[str, float]:
        out: dict[str, int] = {}
        for a, b in intervals:
            if clip is not None:
                a, b = max(a, clip[0]), min(b, clip[1])
            for day, ns in self.session.book_gate._segments(a, b):
                out[day] = out.get(day, 0) + ns
        return {d: ns / 1e9 for d, ns in sorted(out.items())}

    def _book_only_seconds(self, clip) -> dict[str, float]:
        """Book-change-age reading, per UTC day, including a suspension still open at the last event, clipped to the common window."""
        intervals = list(self._bo_intervals) + ([(self._bo_since, self.last_ns)] if self._bo_since is not None else [])
        return self._seconds_by_day(intervals, clip)

    def _coverage(self) -> dict:
        w = self._common_window_ns()
        spans = {v: {"first_ns": a, "last_ns": b} for v, (a, b) in self.venue_span.items()}
        if w is None:
            return {"venues": spans, "common_window_ns": None}
        excluded_after = [{"venue_with_data_until": v, "excluded_from_ns": w[1], "excluded_to_ns": span["last_ns"], "excluded_seconds": (span["last_ns"] - w[1]) / 1e9} for v, span in spans.items() if span["last_ns"] > w[1]]
        return {"venues": spans, "common_window_ns": list(w), "common_window_hours": (w[1] - w[0]) / 3.6e12, "excluded_span": excluded_after,
                "label": "DATA_LIMITATION: the span after one venue's data ends is excluded from the comparison and from the suspended seconds; it is not a suspension"}

    def _ets(self, exchange_ts_ns: int) -> float | None:
        """When the event executed at the exchange, on the host clock (the backtester's `_event_host_ts`); None until the aligner has a sample."""
        aligner = self.latency.aligner
        return aligner.to_host(exchange_ts_ns / _NS) if aligner.ready else None

    def _deliver(self, adapter, produced, now_ns: int, exchange_ts_ns: int) -> None:
        if produced:
            self.session.router._deliver_resting_fills(adapter.venue, produced, now_ns, exchange_ts_ns=exchange_ts_ns)

    def _book(self, event: MarketEvent) -> None:
        """A book event: the replay's own counts, then the shared feeder (`SimulatedVenueFeeder.on_book`: resync, OMS time, the core book, the Level 3 shift, the view book and venue state, the maker
        executor, the core session, MARK_FROM_MID), then the book-change-age suspension reading. Order 30 Nov, A4: until then this was an inline copy of the feeder's path."""
        now = event.receive_ts_ns
        self.events["book"] += 1
        span = self.venue_span.setdefault(self._feed_venue(event.venue), [now, now])
        span[1] = max(span[1], now)
        self.feeder.on_book(event)
        self._book_only_suspension(event.venue, now)

    def _trade(self, trade: TradeEvent) -> None:
        if self.impact is not None:                                           # level 3: a print on a venue the overlay has moved is printed at the moved price
            fv = self._feed_venue(trade.venue)
            dp = self._impact_sync(fv, trade.receive_ts_ns / _NS, self._ets(trade.exchange_ts_ns))
            if dp:
                trade = dataclasses.replace(trade, price=trade.price + Decimal(repr(round(dp, 12))))
        if not self.feeder.on_trade(trade):
            return
        now = trade.receive_ts_ns
        self.events["trade"] += 1
        span = self.venue_span.setdefault(self._feed_venue(trade.venue), [now, now])
        span[1] = max(span[1], now)
        if self.cost_chain:                                                    # user 7 Dec: the print tape of the chain's VWAP benchmarks (observe-only)
            tape = self._cc_tape.get(trade.venue)
            if tape is None:
                tape = self._cc_tape[trade.venue] = (array("d"), array("d"), array("d"))
            t, q = now / _NS, float(trade.quantity)
            if tape[0] and t < tape[0][-1]:                                    # a print that arrives with an earlier time than the one before it sits at the later time, and is counted
                t = tape[0][-1]
                self._cc_tape_late[trade.venue] = self._cc_tape_late.get(trade.venue, 0) + 1
            tape[0].append(t)
            tape[1].append((tape[1][-1] if tape[1] else 0.0) + q)
            tape[2].append((tape[2][-1] if tape[2] else 0.0) + q * float(trade.price))

    # -- result ------------------------------------------------------------------------------------------------------------

    def _observation_rows(self) -> list[dict]:
        """The observation rows for the file. Case 2h (owner 12 Nov): every maker_fill row also says how its order stood when it was placed (from the maker_place row of the same order): "new_level" (no displayed
        size at its price: we created the level and were first in the queue), "queued" (behind displayed size) or "unknown" (the queue was not known). Observation only: the fills, orders and ledger are untouched."""
        rows = list(self.obs.rows)
        placed = {o["order_id"]: o for o in rows if o.get("obs") == "maker_place"}
        out = []
        for row in rows:
            o = placed.get(row.get("order_id")) if row.get("obs") == "maker_fill" else None
            if o is not None:
                row = {**row, "queue_class": "unknown" if o.get("queue_unknown") else "new_level" if o.get("level_was_absent") else "queued", "queue_ahead_at_placement": o.get("queue_ahead")}
            out.append(row)
        return out

    def _shift_dp(self, venue: str):
        return Decimal(repr(round(self._impact_dp.get(venue, 0.0), 12))) if self.impact is not None else Decimal(0)

    def _decision_views(self) -> dict:
        """The books the strategy decides on: the views, or (OWN-1 on) read-only views of them net of our withheld takes (the shifted frame under Level 3)."""
        if not self.own_take_decisions:
            return self.views
        return self._own_net_views(self.views, self.names.get)

    def _net_core_book(self, book):
        """OWN-1: the OMS's core book net of our withheld takes (the core books carry the shift only under A5's one market state)."""
        return self._own_net_core(book)

    def _level3_state(self) -> dict:
        """The Level-3 state every P&L figure of the run carries when the overlay was on (owner 2 Dec): what moved later prices and how; no with-versus-without difference is claimed."""
        from crypto_stat_arb.simulation.impact import CROSS_VENUE_NOTE, cross_venue_values
        cfg = self.impact.cfg
        return {"on": True, "label": cfg.label, "form": cfg.form, "permanent_fraction": cfg.permanent_fraction, "kernel": cfg.kernel, "tau_s": cfg.tau_s,
                "one_market_state": bool(getattr(cfg, "one_market_state", False)), "cross_venue_values": cross_venue_values(cfg), "cross_venue_note": CROSS_VENUE_NOTE,
                "note": "EXPLORATORY: later prices were moved by our own simulated impact (Level 3); fills change with it, so no with-versus-without difference is claimed from one run (that needs a paired run)"}

    def _residual_at_end(self) -> dict[str, Any]:
        """Owner 11 Nov (D1): what is still open when the run ends. The residual rule does not flatten a residual inside its approved bound (and a part-lot residual cannot be sent: it is below every venue's minimum), so it is
        reported here, not left to be found in the positions: the OMS's own residual snapshot, the net position over both venues, and a flag when that net is not zero (an unhedged leg or a carried residual)."""
        snap = self.session.oms.residual_risk_snapshot()
        net = sum(self.session.ledger.positions.values(), Decimal(0))
        doc = {"net_position_base": str(net), "flag": "UNHEDGED_OR_CARRIED_RESIDUAL" if net != 0 else "FLAT_NET",
               **{k: snap[k] for k in ("carried_residual_base", "open_residual_base", "total_residual_base", "open_residual_plans", "limit_breaches")}}
        # owner 12 Nov (a): a non-zero residual at the end of the day is a WARNING, and a carried part-lot residual that reached one full hedge lot is a PERSISTENT ALARM (both keys appear only when raised)
        if net != 0 or Decimal(doc["total_residual_base"]) != 0:
            doc["warning"] = "NON_ZERO_RESIDUAL_AT_END_OF_DAY"
        if snap.get("lot_residual_alarm") is not None:
            doc["lot_residual_alarm"] = snap["lot_residual_alarm"]
        if getattr(self.session.oms, "exposure_open_not_flattened", None):          # owner 30 Nov (H04 R2, switch oms.unwind_no_venue_alarm): the key appears only when the kill switch found no unwind venue
            doc["exposure_open_not_flattened"] = {pid: {k: v for k, v in rec.items()} for pid, rec in sorted(self.session.oms.exposure_open_not_flattened.items())}
        bf = self.session.breaker_report()
        dust_seen = (bf.get("breaker") or {}).get("max_dust_residual_base")
        if bf.get("breaker_flatten", {}).get("dust_now") or dust_seen:       # owner 13 Nov: dust (below one lot / below the venue minimum) is counted and shown here, key only when there was any
            doc["breaker_dust"] = {"max_dust_residual_base": dust_seen, "flatten_dust_now": (bf.get("breaker_flatten") or {}).get("dust_now"), "counters": (bf.get("breaker_flatten") or {}).get("counters")}
        return doc

    def _quote_record(self, orders: list[dict], fills: list[dict]) -> dict[str, Any]:
        """Phase 4 P1: the quote record rows (written to session_quote_record.jsonl) and their counts (in the manifest); P2 (markout_views on): the markout views block."""
        from crypto_stat_arb.metrics import quote_record
        qr = quote_record(self._lifecycle_orders(), orders, self.quote_ends.rows, ends=self._quote_end_ts, run_end_ts=(self.last_ns or 0) / _NS, horizons_s=self.quote_ends.horizons_s,
                          after_excluded=self.quote_ends.excluded)
        out = {"quote_record": {"label": qr["label"], "counts": qr["counts"], "horizons_s": qr["horizons_s"], "ends_skipped_no_mid": self.quote_ends_skipped_no_mid,
                                "mid_basis": "the quote venue's mid before the event that ended the quote, and as of each horizon after (the decomposed markouts' rule)"},
               "_quote_record": qr["rows"]}
        if self.markout_views:
            out["markout_views"] = self._markout_views(qr, fills)
        if self.opportunity_report:
            out.update(self._opportunity_report(qr, fills))
        return out

    def _pair_ledger(self, fills: list[dict]) -> dict[str, Any]:
        """Phase 4 P4 (pair_ledger, OFF): pair-level rows reconciled to the pair-to-equity bridge. Open pairs at executable closeout on the END core books (a walk at the pair's size; UNKNOWN when the
        book is not VALID or cannot fill it); funding from the economic ledger's FUNDING events (USDT postings)."""
        from crypto_stat_arb.metrics import pair_economics, pair_equity_bridge, pair_ledger
        from crypto_stat_arb.orderbook import BookState
        s = self.session
        journal = list(s.intent_observer.layer.journal) if s.intent_observer is not None else []
        links: dict = {}
        rows = pair_economics(fills, journal, links=links)["rows"] if journal else []
        books = {v: b for (v, _i), b in s.books.items()}
        def closeout(venue, side, qty):
            b = books.get(venue)
            if b is None or b.state != BookState.VALID:
                return None
            from crypto_stat_arb.models import Side as CoreSide
            filled, avg = b.walk(CoreSide.SELL if side == "sell" else CoreSide.BUY, Decimal(repr(float(qty))), Decimal("0") if side == "sell" else Decimal("1e12"))
            return float(avg) if filled >= Decimal(repr(float(qty))) else None
        funding = []
        for e in s.ledger.economics.events:
            if str(e.event_type) == "FUNDING":
                amt = sum(float(p.quantity) for p in e.postings if str(p.asset).upper().startswith("USD"))
                funding.append({"ts": e.effective / _NS, "venue": e.venue, "amount": amt})
        mids = {v: float((b.best_bid + b.best_ask) / 2) for v, b in books.items() if b.bids and b.asks}
        positions = {v: float(q) for (v, _i), q in s.ledger.positions.items()}
        cash = float(sum(s.ledger.cash_deltas.values(), Decimal(0)))
        taker = {self.names[f]: float(sp.fees.taker_bps) for f, sp in self.venue_specs.items()}
        mode = getattr(self.strategy.config, "close_pairs", "off")
        pl = pair_ledger(fills, rows, links, close_pairs=mode, funding_events=funding, closeout_price=closeout, taker_fee_bps=taker, ledger_cash=cash, positions_end=positions, mids_end=mids)
        bridge = pair_equity_bridge(fills, rows, links, ledger_cash=cash, positions_end=positions, mids_end=mids)
        pl["reconciliation"]["bridge_equity_pnl_usdt"] = bridge["equity_pnl_usdt"]
        return {"pair_ledger": {"label": pl["label"], "lines": pl["lines"], "funding": pl["funding"], "reconciliation": pl["reconciliation"], "pairs": len(pl["pairs"])},
                "_pair_ledger": pl["pairs"]}

    def _funding_counterfactual(self, signals: list[dict]) -> dict[str, Any]:
        """Phase 4 P7 (arb.funding_counterfactual, OFF): the strategy's records of evaluations the funding rules refused, plus every signal the funding term SHRANK (its estimate's funding term above
        the configured constant: the net edge without it). COUNTERFACTUAL: nothing here was traded or decided."""
        cfg = self.strategy.config
        rows = list(self.strategy.funding_counterfactuals)
        no_estimate = 0
        for sg in signals:
            est = sg.get("estimate") or {}
            f = (est.get("terms") or {}).get("funding_holding_bps", est.get("funding_holding_bps"))      # the estimate keeps it under "terms" (W7 7.D)
            if f is None:
                no_estimate += 1
                continue
            if float(f) > cfg.funding_holding_bps:
                rows.append({"ts": sg["ts"], "kind": "shrunk_by_funding_term", "opportunity_id": sg["opportunity_id"], "net_bps": sg["net_edge_bps"], "funding_bps": float(f),
                             "funding_constant_bps": cfg.funding_holding_bps, "net_bps_without_funding_term": float(sg["net_edge_bps"]) + float(f) - cfg.funding_holding_bps,
                             "label": "COUNTERFACTUAL"})
        kinds: dict[str, int] = {}
        for r in rows:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        return {"funding_counterfactual": {"label": "COUNTERFACTUAL: what the funding rules refused or shrank, with the edge (or quote limit) without them; nothing here was traded",
                                           "by_kind": kinds, "funding_horizon": cfg.funding_horizon, "records_dropped": self.strategy.funding_counterfactuals_dropped,
                                           "signals_without_an_estimate": no_estimate},
                "_funding_counterfactual": rows}

    # ledger events that refuse a parent before any quote is sent (each carries the opportunity id)
    NO_QUOTE_EVENTS = ("QUOTE_SKIPPED_RATE_LIMIT", "RISK_GATE_REFUSED", "NEW_RISK_HELD_HEDGE_UNKNOWN", "NEW_RISK_HELD_PRIVATE_STREAM", "ROUTE_NOT_MAPPED")

    def _opportunity_report(self, qr: dict, fills: list[dict]) -> dict[str, Any]:
        """Phase 4 P5: one row per parent (signal) from the quote record, the parents' refusals before any quote, and the strategy's evaluation rejects beside it."""
        from crypto_stat_arb.metrics import opportunity_cost
        s = self.session
        signals = session_records(s, self.shim)["signals"]
        parent_of = {c.order_id: c.opportunity_id for p in s.oms.plans.values() for c in p.children}
        no_quote: dict[str, list] = {}
        for e in s.ledger.events:
            if e["event_type"] in self.NO_QUOTE_EVENTS and e.get("opportunity_id") is not None:
                no_quote.setdefault(e["opportunity_id"], []).append(e["event_type"])
        filled = {f.get("opportunity_id") for f in fills if f.get("opportunity_id") is not None}
        oc = opportunity_cost(signals, filled, quotes=qr["rows"], parent_of=parent_of, no_quote_events=no_quote, evaluation_rejects=dict(self.strategy.rejects))
        rows = oc.pop("parents")
        return {"opportunity_report": {"label": "EXPLORATORY: one row per parent (signal), Phase 4 P5; capital occupied = quantity x limit price x time resting (USDT x s)", **oc}, "_opportunity_report": rows}

    def _markout_views(self, qr: dict, fills: list[dict]) -> dict[str, Any]:
        """Phase 4 P2: horizons supported per venue (from the book-message spacing), the hedge-completion markout, and the all-quotes view beside the fills-only decomposed markouts."""
        from crypto_stat_arb.metrics import hedge_completion_markouts, markout_support, pair_economics, quote_markout_summary
        trust = getattr(self.config, "trust_local_ts", None) or {}
        basis = {core: ("receive time as recorded (the recorder's host clock)" if self.recorded else
                        "receive time MODELLED from the latency preset (the data's local stamps are not trusted)" if trust.get(feed) is False else "the data's own local stamp")
                 for feed, core in self.names.items()}
        support = markout_support(self._book_gaps, tuple(self.quote_ends.horizons_s), timestamp_basis=basis)
        journal = list(self.session.intent_observer.layer.journal) if self.session.intent_observer is not None else []
        links: dict = {}
        pairs = pair_economics(fills, journal, links=links)["rows"] if journal else []
        est_of = {r["intent_id"]: r["estimate"]["hedge_cost"] for r in journal if r.get("event") == "intent" and (r.get("estimate") or {}).get("hedge_cost") is not None}
        hc = hedge_completion_markouts(pairs, links, self._fill_mids, **({"predicted": est_of} if est_of else {}))      # Step 5f: only when a signal's estimate carries the block
        return {"label": "EXPLORATORY: markout views (Phase 4 P2); horizons are the profile's markout_horizons_s", "support": support,
                "fills_only": "markout_decomposed.by_venue_role (fills only, captured / adverse / M at each horizon)", "all_quotes": quote_markout_summary(qr["rows"], qr["horizons_s"]),
                "hedge_completion": {k: v for k, v in hc.items()}}

    def result(self) -> dict[str, Any]:
        s = self.session
        if getattr(s, "dislocation", None) is not None:
            s.dislocation_report(self.last_ns)            # W6: an episode still open at the end of the data closes END_OF_RUN before the records are read
        rec = session_records(s, self.shim)                # owner 21 Nov (item 6 b): the session-only records, the same function the paper session writes with
        orders, fills, signals = rec["orders"], rec["fills"], rec["signals"]
        mids = {}
        for (venue, instrument_id), book in s.books.items():
            if book.bids and book.asks:
                mids[venue] = (book.best_bid + book.best_ask) / 2
        positions = {f"{v}:{i}": str(q) for (v, i), q in s.ledger.positions.items()}
        cash = {v: str(c) for v, c in s.ledger.cash_deltas.items()}
        equity = sum((s.ledger.cash_deltas.get(v, Decimal(0)) for v in mids), Decimal(0)) + sum((q * mids[v] for (v, i), q in s.ledger.positions.items() if v in mids), Decimal(0))
        # Step 5e: the lifecycle report's calibration block reads the cost chain's rows, so with execution.hedge.cost_estimate record (and both reports on) the cost chain is built first. It
        # reads records only. In every other run the order of the calls below is as before, and the keys of the result keep their order either way.
        cost_chain_first = (self._cost_chain(fills, signals, orders) if self.cost_chain and self.lifecycle_report and getattr(s.oms.hedge_policy, "cost_estimate", "off") == "record"
                            else None)
        return {
            "label": "EXPLORATORY: session runtime, not a result to quote", "runtime": "session", "profile": self.profile.get("name"), "pair": self.config.pair,
            "days": [self.config.start_date, self.config.end_date], "size_base": float(self.config.arb.max_position_base), "fee_presets": self.profile.get("fee_presets"),
            "events": dict(self.events), "signals": signals, "orders": orders, "fills": fills, "positions": positions, "cash_by_venue": cash, "equity_at_book_mids": str(equity),
            **({"impact_level3": self._level3_state()} if self.impact is not None else {}),          # owner 2 Dec (tiers, Instruction 7): every P&L figure says Level 3 was on; absent when off
            "residual_at_end": self._residual_at_end(),
            **({"_restart": self.restart_report} if self.restart_report is not None else {}),        # Step 2.4: only with --restart-at
            **({"_lifecycle": self._lifecycle(fills, list(self.decomp.rows) if self.decomp is not None else [])} if self.lifecycle_report else {}),
            **({"_ems_coverage": self._ems_coverage()} if self.lifecycle_report else {}),
            **({"_dislocation_episodes": [e.record() for e in s.dislocation.episodes]} if getattr(s, "dislocation", None) is not None else {}),
            **({"participation": {"cap_on": bool(self.config.maker.participation_cap), "prints_it_binds_on": self.executor.diag.get("participation_cap_would_bind", 0.0), "excess_fill_qty": self.executor.diag.get("participation_cap_excess_qty", 0.0)}}
               if self.executor.diag.get("participation_cap_would_bind") or self.config.maker.participation_cap else {}),        # E3: only when the cap is on or something would have bound, so every earlier run's manifest is unchanged
            **({"captured_depth": captured_depth_block(self.executor.diag, getattr(self.config.maker, "captured_depth_action", "flag"))}
               if getattr(self.config.maker, "captured_depth_action", "flag") != "flag" or any(self.executor.diag.get(k) for k in CAPTURED_DEPTH_KEYS) else {}),       # item 5: written when the switch is set or anything was counted
            "ledger_event_counts": dict(Counter(e["event_type"] for e in s.ledger.events)),
            "strategy_counters": {"evaluations": self.strategy.evaluations, "signals": self.strategy.signals, "best_edge_seen_bps": None if self.strategy.best_edge_seen_bps == float("-inf") else self.strategy.best_edge_seen_bps,
                                  "rejects": {k: v for k, v in self.strategy.rejects.items() if v},
                                  **({"pairs_skipped_off_map": dict(self.strategy.pairs_skipped_off_map)} if getattr(self.strategy, "pairs_skipped_off_map", None) else {})},     # 4 Dec respect_route_map: written only when something was left out
            "reject_trace": self.reject_trace,
            "execution_layer": self._layer_report(), "intent_journal": list(s.intent_observer.layer.journal) if s.intent_observer is not None else None, "_maker_observations": self._observation_rows() if self.obs is not None else None, "_decision_events": rec["_decision_events"], "intent_fills": list(s.intent_observer.layer.fills) if s.intent_observer is not None else None,
            **({} if self.decomp is None else {"markout_decomposed": _markout_section(self.decomp, self.decomp_skipped_no_mid), "_markout_rows": list(self.decomp.rows)}),
            **({} if self.quote_ends is None else self._quote_record(orders, fills)),
            **(self._funding_counterfactual(signals) if getattr(self.strategy.config, "funding_counterfactual", False) else {}),
            **(self._pair_ledger(fills) if getattr(self.config, "pair_ledger", False) else {}),
            **((cost_chain_first if cost_chain_first is not None else self._cost_chain(fills, signals, orders)) if self.cost_chain else {}),
            "markout_summary": s.markouts.summary() if s.markouts is not None else None, "markout_by_venue_role": s.markouts.summary_by_venue_role() if s.markouts is not None else None,
            "gate_events": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in e.items() if k in ("event_type", "ts_ns", "reason", "chain_id", "parent_id")}
                            for e in s.ledger.events if e["event_type"] in ("HEDGE_DISPATCH_HELD", "TIME_INTEGRITY_BLOCK", "ORDER_LIFETIME_EXPIRED", "ORDER_REJECT_CLASSIFIED", "HEDGE_TOUCH_PAST_PLANNED_LIMIT", "HEDGE_ALARM")][:500],
            "grid_snaps": dict(self.shim.grid_snaps), "fills_by_source": {n: dict(a.fills_by_source) for n, a in self.adapters.items()},
            "manifest": {
                "requirement_scope": _requirement_scope(),      # C4 (15 Oct gap order): ECO03 / ECO04 / ECO05 labels
                "invalid_book_policy": s.book_policy_report(self.last_ns),
                "coverage": self._coverage(),
                "suspended_seconds_two_ways": {"any_message_age (the rule), common hours only": self._seconds_by_day([(a, b) for a, b, c in s.book_gate.open_intervals(self.last_ns)], self._common_window_ns()),
                                               "book_change_age_only (older reading), common hours only": self._book_only_seconds(self._common_window_ns()),
                                               "any_message_age, whole run (incl. the span after a venue's data ends: a data limitation, not a suspension)": s.book_policy_report(self.last_ns)["suspended_seconds_total_by_day"]},
                "price_sanity_core_stats": {f"{v}": {k: getattr(b.stats, k) for k in ("price_jumps", "confirmed_price_moves", "wide_spreads", "crossed_or_locked", "stale_transitions", "invalid_levels", "resyncs", "snapshots", "deltas_applied")}
                                            for (v, _), b in s.books.items()},
                "time_integrity_blocks": sum(1 for e in s.ledger.events if e["event_type"] == "TIME_INTEGRITY_BLOCK"),
                **({"dislocation": s.dislocation_report(self.last_ns)} if getattr(s, "dislocation", None) is not None else {}),      # W6: only when the profile has the block (every earlier profile: no key)
                "model_choices": {"consume_liquidity_on_own_taker_fills": {**{n: a.consume_liquidity for n, a in self.adapters.items()}, "status": "DELIBERATE_MODEL_CHOICE (owner 12 Nov): an own hedge or unwind fill removes the walked quantity from the book it walked; the public view book is not changed by it (every level on both venues, tested)"}},
                **({"hedge_fault_injection": {"faults": self.config.hedge_faults.as_dict(), "injected_by_venue": {n: dict(a.hedge_faults_injected) for n, a in self.adapters.items()},
                                              "ghost_hedges_held_at_end": {n: len(a._held) for n, a in self.adapters.items()}, "ghost_hedges_delivered": {n: len(a.ghost_delivered) for n, a in self.adapters.items()},
                                              **({"latency_scale": self.config.hedge_faults.latency_scale, "latency_scale_stages": ["entry", "cancel"]} if self.config.hedge_faults.latency_scale != 1.0 else {}),
                                              **({"disconnect_windows": {n: a.disconnect_windows(self.session.last_event_ts_ns / _NS) for n, a in self.adapters.items() if a.disconnect_windows(self.session.last_event_ts_ns / _NS)},
                                                  "disconnect_windows_rule": "every window starting before the run's last event (generated per UTC day from the seed, as the backtester's)"} if self.config.hedge_faults.disconnects else {}),
                                              **({"fault_preset": self.fault_preset} if getattr(self, "fault_preset", None) else {}),
                                              "rules": "draws are per-order hashes (seed, order id, fault); disconnect windows are the backtester's (same generator and seeds); fast move: |last mid - first mid in the window| on the venue, judged at the hedge's arrival (the backtester judges at the send); the venue reject and fast move hit hedges and retries, not reduce-only unwinds; a lost ack is resolved by the OMS's own ack timeout and status query (not unknown_resolve_s); the strategy's entry_guard is not modelled",
                                              "not_simulated": "feed darkness (outage kind 'full'), delay_prob, partial_prob, restart: refused, not ignored. A static outage or disconnect of the MAKER venue is simulated (blackhole policy: order entry lost, fill reports held until the reconnect)"}}
                   if self.hedge_fault_injection else {}),
                **({"hedge_thin_book": {"attempts_levels_x_quantity": [list(a) for a in self.hedge_thin_book], "injected_by_venue": {n: dict(a.hedge_faults_injected) for n, a in self.adapters.items()},
                                        "label": "the hedge venue's truth book shows LESS than the capture for those attempts (no depth is added)"}} if self.hedge_thin_book else {}),
                **({} if self.raw_books is None else {"impact_one_market_state": {"shift_timing": dict(self.impact_timing),
                    "label": "A5: the shift of each event by exchange time (receive time before the clock had a sample, counted); core books and views carry raw + shift"}}),
                **({} if self.own_take_refresh == "on_read" else {"own_take_refresh": {"mode": self.own_take_refresh,          # the A2 refresh gap (switch on only): the cost of the re-check
                    "by_venue": {n: {"calls": a.refresh_stats["calls"], "seconds": round(a.refresh_stats["seconds"], 6)} for n, a in sorted(self.adapters.items())}}}),
                **({} if self.own_take_release == "reflected" else {"own_take_release": {
                    "rule": self.own_take_release, "stats": {a.venue: {k: v for k, v in a.own_take_stats.items()} for a in self.adapters.values()},
                    "walks": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in row.items()} | {"venue": a.venue} for a in self.adapters.values() for row in a.own_take_observe],
                    "label": "observe only: per taker walk, filled under option 2 against filled_today_rule (the size today's rule would have left); the run itself used option 2"}}),
                **({} if not (self.mark_from_mid or self.mark_ticks["exchange_mark"]) else {"mark_source": {
                    "exchange_mark_ticks": self.mark_ticks["exchange_mark"], "MARK_FROM_MID_ticks": self.mark_ticks["MARK_FROM_MID"], "venues_with_exchange_marks": sorted(self._exchange_mark_venues),
                    "label": "the margin check marks a position with the venue's exchange mark when the recorded derivatives stream has one (age at most mark_max_age, 5 s ASSUMED), else with the last good mark or valid book mid (kept for up to 5 s; after that the price is missing and new risk is paused, not the kill switch); MARK_FROM_MID is the replay's "
                             "labelled fallback for a venue with no exchange mark (replay only; funding is not settled from it)"}}),
                "sequence_gap_counter_of_the_core_book": "NOT REPORTED: synthetic sequence, gaps NOT_MEASURED",
                "entry_gates": {"book_age_rule": "core, 500 ms, age from the last message of any kind (owner 8 Nov Q-G1)", "dead_feed_5s": "not a blocking gate; the resubscribe trigger only (Q-G2)", "price_sanity_500bps": "core, kept (Q-G3)",
                                "time_integrity": "core, host-offset correction on (Q-G4)", "circuit_breaker": ("in the core (CircuitBreaker + pre-send risk gate in TradingSession, Track A item 1, off by default); " + ("ON: the profile's breaker block (profile_safety)" if self.safety_from_profile.get("breaker") else "NOT SWITCHED ON in this replay (no breaker_config is passed)") + "; old-path trips are in the parity report")}, "feed": self.feed.manifest(), "ticks": self.ticks, "quantity_step": {"values": quantity_steps(self.venues), "label": published_rules()["label"], "fetched": published_rules()["fetched"], "sources": {v: r["source"] for v, r in published_rules()["venues"].items() if v in self.venues}},
                "config_notes": self.config_notes, "safety_from_profile": self.safety_from_profile, **({"routing_test_mode": self.routing_test_mode} if self.routing_test_mode else {}), "timing": {"latency_model": None if self.latency_model is None else self.latency_model.report(), "truth_books": dict(self.timing_stats)}, "release_identity": self.config.release_identity,
                "differences_from_backtester_loop": ["timing is shared (profile timing block through Timelines; venue-truth books built by this driver): the old text 'no timing timelines or venue-truth books' is no longer true (corrected 10 Nov)",
                                                     "STILL MISSING in the session runtime (Phase E): E0 ems/ layer (repricing, tactics, PASSIVE placements, risk gate, pairing, venue selector); E1 maker order lifetime as a timer (the OMS deadline fires only on an event or tick); "
                                                     "E2 the fault presets and the conditional scenarios other than outage_on_fill (hedge-fault injection itself is built and opt-in: hedge_fault_injection=True, ghost and partial hedge included; the manifest key hedge_fault_injection lists what it refuses); E3 participation cap and size sweep; circuit breaker: in the core but not switched on in this replay; the backtester's margin step (the core margin engine replaces it)",
                                                     "message-end cross invalidates the core book", "sequence SYNTHETIC, gaps NOT_MEASURED"],
            },
        }


DECISION_EVENTS = ("HEDGE_CAP_SIZE_AWARE", "QUOTE_WITHDRAWN")


def session_records(s: TradingSession, shim: ArbSessionStrategy) -> dict[str, Any]:
    """Owner 21 Nov (item 6 b, guard B): the session-only records of a run over (session, strategy): orders, fills, signals and decision events. A replay (`SessionReplay.result`) and a paper session
    (`paper_session_writer`) build them here, so the two runtimes write the same rows with the same fields. Reads nothing replay-only (no queue executor, no simulated adapter, no markout decomposition)."""
    orders, fills = [], []
    lifetime_ids = {e["order_id"] for e in s.ledger.events if e["event_type"] == "ORDER_LIFETIME_EXPIRED"}
    withdrawn = {e["order_id"]: e.get("reason") for e in s.ledger.events if e["event_type"] == "QUOTE_WITHDRAWN"}        # owner 12 Nov: the order file shows why a quote was cancelled (only runs with quote_withdraw on have any)
    for plan in s.oms.plans.values():
        for child in plan.children:
            terminal = [u for u in child.state_updates if str(u.get("resolved_order_state")) in ("CANCELLED", "FILLED", "REJECTED", "EXPIRED", "TIMED_OUT")]
            orders.append({"cancel_reason": child.reject_reason or (f"quote_withdrawn:{withdrawn[child.order_id]}" if child.order_id in withdrawn else None), "terminal_ts_ns": int(terminal[-1]["event_ts_ns"]) if terminal else None,
                           "lifetime_expired": child.order_id in lifetime_ids, "order_id": child.order_id, "venue": child.venue, "side": child.side.value, "quantity": str(child.quantity), "limit_price": None if child.limit_price is None else str(child.limit_price),
                           "post_only": bool(child.post_only), "state": child.state.value, "filled_quantity": str(child.filled_quantity), "average_price": str(child.average_price), "fee": str(child.fee),
                           "intent_id": child.intent_id})      # E0 step (e): the only new field in session_orders.jsonl
    for e in s.ledger.events:
        if e.get("event_type") == "FILL":
            fills.append({k: (str(v) if isinstance(v, Decimal) else v) for k, v in e.items()})
    signals = [{"opportunity_id": k, "ts": sig.ts, "buy_venue": sig.buy_venue, "sell_venue": sig.sell_venue, "qty": sig.qty, "buy_price": sig.buy_price, "sell_price": sig.sell_price,
                "net_edge_bps": sig.net_edge_bps, **({"estimate": sig.estimate} if sig.estimate is not None else {}), **({"close_trigger": sig.close_trigger} if getattr(sig, "close_trigger", None) is not None else {}), **({"sizing": sig.sizing} if getattr(sig, "sizing", None) is not None else {})} for k, sig in shim.signals.items()]      # W7 7.D: the key only when the profile asks
    return {"orders": orders, "fills": fills, "signals": signals, "_decision_events": [e for e in s.ledger.events if e["event_type"] in DECISION_EVENTS] or None}


# Owner 21 Nov (item 6 b): guard B's common set, the files every session runtime (replay with economics on, paper) writes. session_decision_events.jsonl: ABSENT MEANS NONE (owner 21 Nov, item 4): it is
# written only when the run has a decision event, so an absent file is read as zero events, never as a gap (writing an empty file would add a file to every older replay and break the frozen comparisons).
COMMON_SESSION_SET = ("session_orders.jsonl", "session_fills.jsonl", "session_signals.jsonl", "session_intent_journal.jsonl", "session_pair_economics.json", "session_pair_economics.jsonl",
                      "economic_reconciliation.json", "funding_report.json", "latency_report.json", "session_manifest.json")
ABSENT_MEANS_NONE = ("session_decision_events.jsonl",)


def common_set_problems(run_dir: Path) -> list[str]:
    """Guard B: what a run directory lacks of the common set (empty = complete). A file in ABSENT_MEANS_NONE is never a problem when absent; when present it must be JSON lines."""
    run_dir = Path(run_dir)
    problems = [f"missing {name}" for name in COMMON_SESSION_SET if not (run_dir / name).is_file()]
    for name in ABSENT_MEANS_NONE:
        path = run_dir / name
        if path.is_file():
            for n, line in enumerate(path.read_text().splitlines(), 1):
                try:
                    json.loads(line)
                except ValueError:
                    problems.append(f"{name}: line {n} is not JSON")
                    break
    return problems


def s0_audit(ledger_events: list[dict], plans: dict, reprice_counters: dict | None = None) -> dict:
    """The case-2i amend audit; the rule lives in the core (crypto_stat_arb.session_audit.amend_journal_audit, F04 owner 20 Nov), shared with real-order sessions."""
    from crypto_stat_arb.session_audit import amend_journal_audit
    return amend_journal_audit(ledger_events, plans, reprice_counters)


def participation_audit(fills: list[dict], traded: dict[tuple[str, str], float], *, tolerance: float = 1e-9) -> dict:
    """E3 check (owner 13 Nov): over a whole replay, the quantity our own PASSIVE fills took at each (venue, price level) never exceeds the public volume printed at that level (`traded`: (venue, price) -> volume, summed
    from the capture's prints). Returns the per-level table and `excess` (the levels that break the rule: it must be empty). A necessary condition only: the per-print rule is tested in the fill engine; this
    catches any print spent twice anywhere in a day."""
    from decimal import Decimal

    def key(venue, price):
        return (str(venue).upper(), format(Decimal(str(price)).normalize(), "f"))
    own: dict[tuple[str, str], float] = {}
    for row in fills:
        order = row.get("order") or {}
        if not order.get("post_only", False):
            continue
        k = key(row["venue"], row["fill_price"])
        own[k] = own.get(k, 0.0) + float(row["fill_quantity"])
    public = {key(v, p): q for (v, p), q in traded.items()}
    levels = [{"venue": k[0], "price": k[1], "own_filled": q, "public_traded": public.get(k, 0.0), "own_over_public": (q / public[k]) if public.get(k, 0.0) > 0 else None}
              for k, q in sorted(own.items())]
    excess = [lv for lv in levels if lv["own_filled"] > lv["public_traded"] + tolerance]
    return {"levels": levels, "excess": excess, "levels_checked": len(levels), "ok": not excess}


# ---- W2a (owner 17 Nov; audit A2 2.4, 2.5): the replay interlock, the run record (input and output hashes, data span, speed) and the session compare -----------------------------------
RUN_RECORD = "session_run_record.json"
# Step 9c (build instructions of 7 Dec): the output files that are decisions (orders, fills, signals, the decision and safety events, the intent journal, the route record). The run record's
# replay_hashes.decision_sha256 is one hash over these files' hashes: two runs of the same inputs must give the same value.
DECISION_FILES = ("session_orders.jsonl", "session_fills.jsonl", "session_signals.jsonl", "session_decision_events.jsonl", "session_safety_events.jsonl", "session_intent_journal.jsonl",
                  "session_route_decisions.jsonl")


def replay_interlock(session=None, out_dir=None) -> None:
    """A replay can never be mistaken for, or written over, a live session. Refused (ValueError):
      a session that is not INTERNAL_SIMULATION, or that has an adapter other than the simulated venue (`QueueAwareVenueAdapter`): a replay never reaches a venue;
      an output directory that is a live recording (it holds `live_manifest.json`, `live_part_manifest.json` or a `part-*` directory, or sits inside one): a replay never writes into a capture."""
    if session is not None:
        if session.execution_mode is not ExecutionMode.INTERNAL_SIMULATION:
            raise ValueError(f"REPLAY_INTERLOCK: a replay runs only in INTERNAL_SIMULATION, not {session.execution_mode}")
        real = sorted(v for v, a in session.router.adapters.items() if not isinstance(a, QueueAwareVenueAdapter))
        if real:
            raise ValueError(f"REPLAY_INTERLOCK: a replay runs only on the simulated venue; other adapters for {real}")
    if out_dir is not None:
        out_dir = Path(out_dir)
        if out_dir.is_dir() and any(out_dir.glob("part-*")):
            raise ValueError(f"REPLAY_INTERLOCK: {out_dir} holds part-* (a live recording): a replay never writes there")
        for d in (out_dir, *out_dir.parents[:2]):               # the directory itself, or a recording it sits inside (a recorder session holds part-N/live_part_manifest.json)
            if d.is_dir() and ((d / "live_manifest.json").exists() or (d / "live_part_manifest.json").exists()
                               or any((p / "live_part_manifest.json").exists() for p in d.glob("part-*"))):
                raise ValueError(f"REPLAY_INTERLOCK: {out_dir} is, or is inside, a live recording ({d}): a replay never writes there")


def file_sha256(path, uncompressed: bool = False) -> str:
    """sha256 of the file's bytes; with `uncompressed`, of the gzip stream's CONTENT (the recorder's part manifest hashes the file before it was compressed)."""
    import hashlib
    h = hashlib.sha256()
    with (gzip.open(path, "rb") if uncompressed else Path(path).open("rb")) as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _recorder_hash(path: Path) -> str | None:
    """The sha256 the live recorder wrote for this file in its part manifest (of the uncompressed file), or None."""
    manifest = path.parent / "live_part_manifest.json"
    if not manifest.exists():
        return None
    try:
        files = json.loads(manifest.read_text()).get("files", {})
    except (OSError, ValueError):
        return None
    return (files.get(path.name.split(".")[0]) or {}).get("sha256")


def input_file_rows(paths: Iterable, content_hash: bool = True) -> list[dict]:
    """One row per input file a run opened: bytes, sha256 of the file as it is on disk and, for a gzip file, of its content; where the recorder's part manifest has a hash for the file, that hash and
    whether the content equals it (a recording changed after it was made shows as recorder_match false)."""
    rows = []
    for p in paths:
        p = Path(p)
        if not p.exists():
            rows.append({"path": str(p), "missing": True})
            continue
        row = {"path": str(p), "bytes": p.stat().st_size, "sha256": file_sha256(p)}
        if p.suffix == ".gz" and content_hash:
            try:
                row["content_sha256"] = file_sha256(p, uncompressed=True)
            except (OSError, EOFError) as e:
                row["content_sha256"] = None
                row["content_error"] = type(e).__name__          # a truncated gzip stream: the run used what could be read (event_loader.truncation_report)
        recorded = _recorder_hash(p)
        if recorded is not None:
            row["recorder_sha256"] = recorded
            row["recorder_match"] = (row.get("content_sha256", row["sha256"]) == recorded) if content_hash or p.suffix != ".gz" else None
        rows.append(row)
    return rows


CAPTURED_DEPTH_KEYS = ("captured_depth_quotes_outside", "captured_depth_quotes_refused", "captured_depth_fills_outside", "captured_depth_fill_qty_outside", "captured_depth_taker_walks_to_end",
                       "captured_depth_taker_qty_at_edge")


def captured_depth_block(diag: dict, action: str = "flag") -> dict:
    """Item 5 (owner 20 Nov): the captured-depth counts of one run, every strategy: resting orders placed where the capture does not reach (absent level beyond the deepest captured level), those the
    switch refused, fills booked on such orders (count and quantity), and taker walks that consumed the last captured level (with the quantity at that edge)."""
    return {"action": action, **{k.removeprefix("captured_depth_"): diag.get(k, 0) for k in CAPTURED_DEPTH_KEYS},
            "definition": "outside = the level is absent and beyond the deepest captured level (MakerExecutor._inside_captured_depth, the rule behind the outside_captured_depth fill flag); a taker walk reaches "
                          "the end when it consumes every captured level of its side inside its limit; no depth is ever invented beyond the capture"}


def write_run_record(out_dir: Path, replay: "SessionReplay | None" = None, *, input_paths: Iterable | None = None, content_hash: bool = True, notes: dict | None = None) -> dict:
    """`session_run_record.json`, written LAST, next to the manifest and never inside it (a file cannot hold its own hash, and the wall time differs run to run): what went in and what came out.
      inputs: every data file the replay opened (`event_loader.files_read`), hashed; the profile's own hash is already in the manifest's release_identity.
      outputs: bytes and sha256 of every other file in the directory.
      data_start_ns / data_end_ns: the receive time of the first and last event processed; wall_s; speed_x = data seconds per wall second.
      effective_seeds, PYTHONHASHSEED and the Python version: what a second run needs to be the same run.
    The session compare leaves this file out (`compare_sessions`)."""
    import hashlib, os, platform
    out_dir = Path(out_dir)
    replay_interlock(out_dir=out_dir)
    inputs = input_file_rows(files_read() if input_paths is None else input_paths, content_hash=content_hash)
    outputs = {p.name: {"bytes": p.stat().st_size, "sha256": file_sha256(p)} for p in sorted(out_dir.iterdir()) if p.is_file() and p.name != RUN_RECORD}
    # Step 9c and 9d: one hash for the decisions, one for the accounting, and the core gate's replay of the economic events with its three views (crypto_stat_arb.economics_gate, replay=True).
    # Here, in the run record, because the record is outside every identity comparison: economics_gate.json and every other output are unchanged.
    from crypto_stat_arb.economics_gate import economics_gate
    decided, checked = sorted(n for n in DECISION_FILES if n in outputs), economics_gate(out_dir, replay=True)
    span = None
    if replay is not None and replay.first_ns is not None:
        span = (replay.last_ns - replay.first_ns) / _NS
    doc = {"label": "run record (W2a): input and output hashes, data span and speed. Not part of the identity comparison (wall time differs run to run)",
           "inputs": inputs, "inputs_sha256": hashlib.sha256(json.dumps([(r["path"].rsplit("/", 3)[-3:] if "/" in r["path"] else r["path"], r.get("sha256")) for r in inputs]).encode()).hexdigest(),
           "input_files": len(inputs), "input_bytes": sum(r.get("bytes", 0) for r in inputs), "inputs_recorder_checked": sum(1 for r in inputs if "recorder_match" in r),
           "inputs_recorder_mismatch": [r["path"] for r in inputs if r.get("recorder_match") is False], "inputs_missing": [r["path"] for r in inputs if r.get("missing")],
           "outputs": outputs, "outputs_sha256": hashlib.sha256(json.dumps(sorted((n, o["sha256"]) for n, o in outputs.items())).encode()).hexdigest(),
           "replay_hashes": {"decision_files": decided, "decision_sha256": hashlib.sha256(json.dumps([(n, outputs[n]["sha256"]) for n in decided]).encode()).hexdigest(),
                             "accounting_sha256": checked["accounting_replay"].get("accounting_sha256")},
           "accounting_replay": checked["accounting_replay"], "accounting_views": checked["accounting_views"],
           "data_start_ns": None if replay is None else replay.first_ns, "data_end_ns": None if replay is None or replay.first_ns is None else replay.last_ns,
           "data_span_s": span, "wall_s": None if replay is None else replay.wall_s,
           "speed_x": (span / replay.wall_s) if span is not None and replay.wall_s else None,
           "effective_seeds": None if replay is None else replay.config_notes.get("effective_seeds"),
           "python_hash_seed": os.environ.get("PYTHONHASHSEED", "not set (str hashes differ per process; no output may depend on set or dict-of-str order, see the contract)"),
           "python": platform.python_version(), **({"notes": notes} if notes else {}),
           # owner 21 Nov (single-candidate items 2 and 4a): which profile, its lifecycle, the effective-settings hash and the overrides with their case label, so a run with overrides is told apart here too
           "profile": None if replay is None else {k: (getattr(replay.config, "release_identity", None) or {}).get(k) for k in
                                                   ("profile", "profile_lifecycle", "lifecycle_flag", "profile_sha256", "effective_settings_sha256", "overrides", "case_label")},
           # item 4 (owner 20 Nov): the resolved value of the RPI switch in EVERY run, on or off. Here, in the run record, because the record is outside every identity comparison and every pinned
           # hash (compare_sessions skips it; the fill-model settings hash lists the switch only when on, so earlier profiles' hashes are unchanged)
           "resolved_switches": {"maker.exclude_rpi_trades": None if replay is None or getattr(getattr(replay, "config", None), "maker", None) is None
                                 else bool(getattr(replay.config.maker, "exclude_rpi_trades", False))}}
    (out_dir / RUN_RECORD).write_text(json.dumps(doc, indent=1, default=str))
    return doc


# What the identity comparison leaves out of session_manifest.json: `run` (wall time, labels of the run wrapper) and `manifest.release_identity` (git state, code hash, absolute paths). Everything else is compared.
COMPARE_MANIFEST_EXCLUDED = (("run",), ("manifest", "release_identity"))


def _effective_hash(path: Path) -> str | None:
    try:
        return ((json.loads(path.read_text()).get("manifest") or {}).get("release_identity") or {}).get("effective_settings_sha256")
    except (OSError, ValueError):
        return None


def _first_json_difference(a, b, path: str = "") -> dict | None:
    if type(a) is not type(b):
        return {"at": path or "(root)", "a": repr(a)[:200], "b": repr(b)[:200]}
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                return {"at": f"{path}.{k}" if path else str(k), "a": "(absent)" if k not in a else repr(a[k])[:200], "b": "(absent)" if k not in b else repr(b[k])[:200]}
            d = _first_json_difference(a[k], b[k], f"{path}.{k}" if path else str(k))
            if d:
                return d
        return None
    if isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            d = _first_json_difference(x, y, f"{path}[{i}]")
            if d:
                return d
        return None if len(a) == len(b) else {"at": f"{path}[{min(len(a), len(b))}]", "a": f"{len(a)} items", "b": f"{len(b)} items"}
    return None if a == b else {"at": path or "(root)", "a": repr(a)[:200], "b": repr(b)[:200]}



def _requirement_scope() -> dict:
    """C4 (15 Oct gap order, 3 Dec): the requirement scope labels, held once in profiles.REQUIREMENT_SCOPE (imported here, not at module load: profiles imports the replay's neighbours)."""
    from new_backtest.profiles import REQUIREMENT_SCOPE

    return dict(REQUIREMENT_SCOPE)

def compare_sessions(dir_a, dir_b, *, skip: Iterable[str] = (RUN_RECORD,), manifest_excluded=COMPARE_MANIFEST_EXCLUDED) -> dict:
    """Two replay output directories, file by file. A .jsonl file: rows equal as text, else the FIRST differing row (number, the first differing field, both values). A .json file: equal bytes, else the first
    differing key path; `session_manifest.json` is compared without the sections in `manifest_excluded`. Any other file: bytes, else the first differing offset. A file present on one side only is a difference.
    Returns {"equal", "files": {name: {"status": EQUAL | DIFFERENT | ONLY_A | ONLY_B | EQUAL_EXCEPT_EXCLUDED, ...}}, "different": [names]}. Read-only."""
    a, b = Path(dir_a), Path(dir_b)
    names = sorted(({p.name for p in a.iterdir() if p.is_file()} | {p.name for p in b.iterdir() if p.is_file()}) - set(skip))
    files: dict[str, dict] = {}
    for name in names:
        pa, pb = a / name, b / name
        if not pa.exists() or not pb.exists():
            files[name] = {"status": "ONLY_A" if pa.exists() else "ONLY_B"}
            continue
        ba, bb = pa.read_bytes(), pb.read_bytes()
        if ba == bb:
            files[name] = {"status": "EQUAL", "bytes": len(ba)}
            continue
        if name.endswith(".jsonl"):
            la, lb = ba.splitlines(), bb.splitlines()
            row = next((i for i, (x, y) in enumerate(zip(la, lb)) if x != y), min(len(la), len(lb)))
            diff = {"row": row + 1, "rows_a": len(la), "rows_b": len(lb)}
            if row < len(la) and row < len(lb):
                try:
                    diff["first_difference"] = _first_json_difference(json.loads(la[row]), json.loads(lb[row]))
                except ValueError:
                    diff["first_difference"] = {"a": la[row][:200].decode("utf-8", "replace"), "b": lb[row][:200].decode("utf-8", "replace")}
            files[name] = {"status": "DIFFERENT", **diff}
        elif name.endswith(".json"):
            try:
                ja, jb = json.loads(ba), json.loads(bb)
            except ValueError:
                files[name] = {"status": "DIFFERENT", "offset": next((i for i, (x, y) in enumerate(zip(ba, bb)) if x != y), min(len(ba), len(bb)))}
                continue
            excluded = []
            if name == "session_manifest.json":
                for keys in manifest_excluded:
                    for doc in (ja, jb):
                        node = doc
                        for k in keys[:-1]:
                            node = node.get(k, {}) if isinstance(node, dict) else {}
                        if isinstance(node, dict):
                            node.pop(keys[-1], None)
                    excluded.append(".".join(keys))
            d = _first_json_difference(ja, jb)
            files[name] = {"status": "EQUAL_EXCEPT_EXCLUDED", "excluded": excluded} if d is None else {"status": "DIFFERENT", "first_difference": d, **({"excluded": excluded} if excluded else {})}
        else:
            files[name] = {"status": "DIFFERENT", "offset": next((i for i, (x, y) in enumerate(zip(ba, bb)) if x != y), min(len(ba), len(bb)))}
    # Owner 21 Nov (single-candidate item 4a): release_identity is left out of the manifest comparison (git state, paths), but the effective-settings hash is compared on its own, so a run with
    # overrides never equals a plain run. Compared only when BOTH manifests carry it (every run before 21 Nov has none, so the frozen identity comparisons are unchanged).
    ea, eb = (_effective_hash(d / "session_manifest.json") for d in (a, b))
    if ea is not None and eb is not None and ea != eb:
        files["session_manifest.json#effective_settings_sha256"] = {"status": "DIFFERENT", "a": ea, "b": eb}
    different = [n for n, f in files.items() if f["status"] not in ("EQUAL", "EQUAL_EXCEPT_EXCLUDED")]
    return {"a": str(a), "b": str(b), "equal": not different, "files_compared": len(files), "different": different, "skipped": sorted(skip), "files": files}


# ---- W2a hygiene (owner 17 Nov, decision 13: no logic under out/): the evidence files the day and scenario run wrappers used to build themselves. Moved here as they were: the bytes written are the same.
SAFETY_EVENT_PREFIXES = ("BREAKER_", "LIMIT_STATE", "FEED_HEALTH", "KILL_SWITCH", "UNWIND_", "HEDGE_ALARM", "HEDGE_DUST", "HEDGE_CHAIN", "HEDGE_STATE", "MARGIN_", "NEW_RISK_HELD", "RECONCILIATION", "QUOTE_SKIPPED", "QUOTE_WITHDRAWN", "RESIDUAL_", "LAYER_RISK", "RISK_FLATTEN", "ORDER_LIFETIME", "TIME_INTEGRITY", "ORDER_TIMED_OUT", "ORDER_REJECT_CLASSIFIED")


def safety_event_text(ledger_events: list[dict], prefixes: tuple = SAFETY_EVENT_PREFIXES) -> str:
    """The ledger's safety events in full (payloads included), one JSON line each, in ledger order. Empty text when there are none."""
    safety = [e for e in ledger_events if e["event_type"].startswith(prefixes)]
    return "".join(json.dumps({k: (str(v) if not isinstance(v, (int, float, bool, type(None), list, dict)) else v) for k, v in e.items()}, sort_keys=True, default=str) + "\n" for e in safety)


def write_evidence(replay: "SessionReplay", result: dict, out_dir: Path, traded: dict | None = None) -> None:
    """After `write_result`: the files the rehearsal report reads that the result itself does not hold. The safety events in full; one file with every stop-quoting condition and every limit counter of the run,
    read from the session (counts are complete, never a truncated list); the participation samples when the run recorded any; the participation audit (own passive fills against the public volume printed
    at the same level, `traded` = {(venue, price text): quantity} summed from the capture by the caller); the impact overlay's summary when the run had one. Aggregates only."""
    import collections
    out = Path(out_dir)
    replay_interlock(out_dir=out)
    if getattr(replay, "impact", None) is not None:                     # step C: what the overlay did (aggregates only)
        ov = replay.impact
        from crypto_stat_arb.simulation.impact import CROSS_VENUE_NOTE, cross_venue_values
        (out / "session_impact.json").write_text(json.dumps({"label": "EXPLORATORY: level-3 impact overlay; the settings are in impact_settings, the label says where they come from", "impact_settings": dataclasses.asdict(ov.cfg) if hasattr(ov.cfg, "__dataclass_fields__") else {},
            "counts": ov.counts, "orders": len(ov.orders), "orders_by_venue": {v: sum(1 for o in ov.orders if o.venue == v) for v in ov.ticks}, "mean_peak_bps": (sum(o.peak_bps for o in ov.orders) / len(ov.orders)) if ov.orders else None,
            "max_peak_bps": max((o.peak_bps for o in ov.orders), default=None), "final_applied_ticks": ov.applied_ticks, "tick": ov.ticks,
            "range_label": getattr(ov.model, "range_label", None), "range_counts": getattr(ov.model, "range_counts", None), "cross_label": ov.cross_label,     # order 30 Nov B4, B5
            "cross_venue_values": cross_venue_values(ov.cfg), "cross_venue_note": CROSS_VENUE_NOTE,                                                 # owner 2 Dec, step 1b
            "tiers": ov.tier_summary()}, indent=1))                                                                                           # owner 2 Dec, TIER_DEFINITIONS.md
    sess = replay.session
    led = sess.ledger.events
    (out / "session_safety_events.jsonl").write_text(safety_event_text(led))
    lim = getattr(sess.router, "scoped_limits", None)
    rejects = getattr(replay.strategy, "rejects", None)
    doc = {"label": "EXPLORATORY: every counter of the run; counts are complete (nothing truncated)",
           "ledger_event_type_counts": dict(sorted(collections.Counter(e["event_type"] for e in led).items())),
           "stop_quoting": {"signals_blocked_by_breaker": sess.signals_blocked_by_breaker, "breaker": sess.breaker_report().get("breaker"), "breaker_alarms": list(sess.breaker_alarms), "hedge_dust_carry": sess.breaker_report().get("hedge_dust_carry"),
                            **({"close_reservation": sess.oms.close_report()} if getattr(sess.oms, "close_reservation", False) else {}),
                            **({"feed_health": {k: v for k, v in sess.breaker_report()["feed_health"].items() if k != "transition_rows"}} if sess.breaker_report().get("feed_health") is not None else {}), "session_limits": sess.breaker_report().get("session_limits"), "no_requote": sess.breaker_report().get("no_requote"), **({"close_withdraw": sess.breaker_report()["close_withdraw"]} if "close_withdraw" in sess.breaker_report() else {}), **({"stale_quote_rule": sess.breaker_report()["stale_quote_rule"]} if "stale_quote_rule" in sess.breaker_report() else {}), "amend_guard": sess.breaker_report().get("amend_guard"), "reprice_counters": dict(sess.reprice_counters), "amend_refusals": {k: v for k, v in sess.oms.realism_counters.items() if "amend" in k},
                            "margin_price_paused_at_end": sess.margin_price_paused, "signals_blocked_by_margin_price": sess.signals_blocked_by_margin_price,
                            "quotes_skipped_rate_limit": sess.quotes_skipped_rate_limit, "quotes_withdrawn": sess.quotes_withdrawn, "risk_gate_refusals_by_reason": dict(sess.gate_counts),
                            "kill_switch": bool(sess.oms.risk.kill_switch), "kill_switch_reason": getattr(sess.oms.risk, "kill_switch_reason", ""),
                            "strategy_reject_counts": (dict(rejects.counts) if hasattr(rejects, "counts") else (dict(rejects) if isinstance(rejects, dict) else None)),
                            "oms_new_risk_held": {k: v for k, v in sess.oms.realism_counters.items() if k.startswith("new_risk_held")}},
           "limits_that_bound": {"rate_limiter": None if lim is None else lim.snapshot(getattr(replay, "last_ns", None)), "risk_engine_refusals": dict(getattr(sess.oms.risk, "refusals", {}) or {}),
                                 "layer_gate": {k: v for k, v in (result.get("execution_layer", {}).get("layer", {}).get("counts", {}) or {}).items() if "risk" in k or "refus" in k},
                                 "residual_breaches": result["manifest"].get("residual_risk") if isinstance(result.get("manifest"), dict) else None,
                                 "oms_realism_counters": dict(sess.oms.realism_counters)},
           "safety_from_profile": getattr(replay, "safety_from_profile", None)}
    (out / "session_limits_and_stops.json").write_text(json.dumps(doc, indent=1, default=str))
    if replay.strategy.participation_samples:
        (out / "session_participation_samples.jsonl").write_text("".join(json.dumps({"ts": r[0], "price": r[1], "qty": r[2], "volume_in_window": r[3]}) + "\n" for r in replay.strategy.participation_samples))
    audit = participation_audit(sess.ledger_fill_rows() if hasattr(sess, "ledger_fill_rows") else [e for e in led if e["event_type"] == "FILL"], dict(traded or {}))
    (out / "session_participation_audit.json").write_text(json.dumps({"label": "EXPLORATORY: own passive fills vs the public volume printed at the same level over the day", **audit}, indent=1))
    if getattr(replay.config, "session_economics", False):
        write_economics(replay, out)
    if getattr(replay.config, "causal_intervals", False):         # Phase 3 A1 (owner 21 Nov): observe-only, its own file (never session_*), off by default
        (out / "causal_intervals.json").write_text(json.dumps(sess.causal_intervals(), indent=1, sort_keys=True, default=str))
    write_route_records(sess.intent_observer.layer if sess.intent_observer is not None else None, out, sess.ledger.events)       # Phase 3 Part 4: routing.mode shadow; dynamic_role: its decision rows (owner 5 Dec)
    if getattr(replay.config, "latency_report", False):           # owner 21 Nov (item 6 b, guard B): the core's latency report, the file paper writes; observe-only, off by default
        (out / "latency_report.json").write_text(json.dumps(replay_latency_report(sess), indent=2, sort_keys=True, default=str))


def replay_latency_report(sess: TradingSession) -> dict[str, Any]:
    """Owner 21 Nov (item 6 b): the core's `TradingSession.latency_report()` for a replay, with ONE change: `wall_clock_stages` keeps each stage's sample count and drops its timings, which are this
    host's processing times and differ from run to run (a replay file must repeat byte for byte). A paper session writes the core's report unchanged."""
    doc = sess.latency_report()
    doc["wall_clock_stages"] = {"label": "REPLAY: host wall-clock processing times omitted (not reproducible); counts only", "counts": {k: v["count"] for k, v in doc["wall_clock_stages"].items()}}
    doc["clock"] = "MODEL_DERIVED (replay): the latency model's draws and the recorded stamps, not a measurement of this host"
    return doc


ECONOMICS_FILES = ("economic_events.jsonl", "economic_reconciliation.json", "funding_report.json", "borrow_report.json", "transfers_report.json", "economics_gate.json")


def write_economics(replay: "SessionReplay", out_dir: Path) -> dict:
    """Single-candidate order, PART 2 item 5 (owner 21 Nov): the core economics of a session replay, by the core's own writer (crypto_stat_arb.runner.write_economic_artifacts, the one the core runner and the
    paper session call) and the core's economics gate (crypto_stat_arb.economics_gate). Closing marks: the mid of every session book with both sides at the end, the core runner's own rule; the account state
    is the OMS's in memory (no account_state.json is written). The gate's verdict goes to economics_gate.json; a failed gate is reported there and printed, it does not stop the run (the replay's
    data-quality waiver is the run's own label). Called by write_evidence when the profile sets session_economics. Never names a file session_* (the frozen identity check compares those by name)."""
    import sys
    from crypto_stat_arb.economics_gate import economics_gate
    from crypto_stat_arb.runner import write_economic_artifacts
    out = Path(out_dir)
    replay_interlock(out_dir=out)
    sess = replay.session
    marks = {key: (book.best_bid + book.best_ask) / Decimal("2") for key, book in sess.books.items() if book.bids and book.asks}
    account = sess.oms.recalculate_account_state(mark_prices=marks, initial_capital_by_venue=sess.cfg.initial_capital_by_venue)
    summary = write_economic_artifacts(sess, marks, account, out)
    gate = economics_gate(out)
    gate["run_dir"] = "."                # the directory that holds this file: a path would differ run to run and break the repeat comparison (found 21 Nov, A repeat)
    gate["label"] = "core economics gate over this replay's economic_reconciliation.json and funding_report.json (crypto_stat_arb.economics_gate); EXPLORATORY like every replay result"
    (out / "economics_gate.json").write_text(json.dumps(gate, indent=1, sort_keys=True, default=str))
    print(f"session economics: reconciliation {summary['status']}, gate failures {len(gate['failures'])}", file=sys.stderr)
    return {"economics": summary, "gate": gate}


def write_stage_trace(replay: "SessionReplay", result: dict, path: Path) -> int:
    """The stage trace of a run (crypto_stat_arb.metrics.stage_trace over the ledger, each signal as a `signal-trigger` row), one JSON line per row. Returns the row count."""
    from crypto_stat_arb.metrics import stage_trace
    trace = stage_trace(replay.session.ledger.events, [(s["ts"], "signal-trigger", "book") for s in result["signals"]])
    Path(path).write_text("".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in trace))
    return len(trace)


REPLAY_HEDGE_PRICE_BASIS = "simulated fill price at hedge arrival (size-aware where the venue book has depth; with best bid/ask only, as Binance in March 2024, the touch is assumed to fit the size)"


ROUTE_RECORD_FILE = "session_route_decisions.jsonl"


def write_route_records(layer, out_dir: Path, ledger_events: list[dict] | None = None) -> dict | None:
    """Phase 3 Part 4 (owner decision 3): the shadow route records, one JSON line each with their hash chain (crypto_stat_arb.ems.venue_selector.verify_route_chain checks the file as read), and, when the
    record cap was reached, a last line {"truncated": true, ...} with the number dropped. Written only with execution.routing.mode shadow or dynamic_role (every other run: no file). The run record hashes
    it like every output. dynamic_role (owner 5 Dec, "Fix only, no rerun"; the cut (i) decisions reached no file): the DYNAMIC_ROUTE_DECISION ledger rows, with their B1 inputs and reasons, one JSON line
    each, written only when the caller passes the ledger and the run has any."""
    if layer is not None and layer.cfg.routing_mode == "dynamic_role":
        text = safety_event_text(ledger_events or [], ("DYNAMIC_ROUTE_DECISION",))
        if not text:
            return None
        (Path(out_dir) / ROUTE_RECORD_FILE).write_text(text)
        return {"file": ROUTE_RECORD_FILE, "mode": "dynamic_role", "records": text.count("\n")}
    if layer is None or layer.cfg.routing_mode != "shadow":
        return None
    with (Path(out_dir) / ROUTE_RECORD_FILE).open("w") as fh:
        for rec in layer.route_records:
            fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        if layer.route_records_dropped:
            fh.write(json.dumps({"truncated": True, "records_written": len(layer.route_records), "records_dropped": layer.route_records_dropped,
                                 "label": "TRUNCATED: the record cap (ems.layer.ROUTE_RECORDS_MAX) was reached; the dropped decisions are counted here and in the manifest"}, sort_keys=True) + "\n")
    return {"file": ROUTE_RECORD_FILE, "records": len(layer.route_records), "records_dropped": layer.route_records_dropped, "chain_head": layer._route_prev}


def write_restart_processes(replay: "SessionReplay", out_dir: Path) -> None:
    """Step 2.4: the run's files above are the LAST process's (its ledger, economics, P&L, reconciliation). Each process that was killed gets its own folder, restart_process<k>/: its ledger events, and
    its economics by the core writer (write_economic_artifacts) at its books' mids at the kill. The two are not summed here."""
    from crypto_stat_arb.runner import write_economic_artifacts
    replay_interlock(out_dir=out_dir)
    for k, sess in enumerate(replay.dead_sessions, start=1):
        d = Path(out_dir) / f"restart_process{k}"
        d.mkdir(parents=True, exist_ok=True)
        with (d / "ledger_events.jsonl").open("w") as fh:
            for e in sess.ledger.events:
                fh.write(json.dumps(e, sort_keys=True, default=str) + "\n")
        marks = {key: (book.best_bid + book.best_ask) / Decimal("2") for key, book in sess.books.items() if book.bids and book.asks}
        account = sess.oms.recalculate_account_state(mark_prices=marks, initial_capital_by_venue=sess.cfg.initial_capital_by_venue)
        write_economic_artifacts(sess, marks, account, d)


def write_session_common(result: dict, out_dir: Path, *, write_intent: bool = True, hedge_price_basis: str = REPLAY_HEDGE_PRICE_BASIS) -> None:
    """Owner 21 Nov (item 6 b): the files of guard B's common set that come from the session records (signals, orders, fills, decision events, intent journal, pair economics), one writer for the replay
    (write_result) and the paper session (paper_session_writer). `write_intent` False: the paper session already streamed its intent journal per record (W2a), so it is not written twice."""
    for name in ("signals", "orders", "fills"):
        with (out_dir / f"session_{name}.jsonl").open("w") as fh:
            for row in result[name]:
                fh.write(json.dumps(row, default=str) + "\n")
    if write_intent:
        for key, name in (("intent_journal", "session_intent_journal"), ("intent_fills", "session_intent_fills")):      # E0 step (a): new log files, observation only
            if result.get(key) is not None:
                with (out_dir / f"{name}.jsonl").open("w") as fh:
                    for row in result[key]:
                        fh.write(json.dumps(row, default=str) + "\n")
    if result.get("_decision_events"):                    # owner 12 Nov: every size-aware hedge cap decision and every quote withdrawal, one line each; written only when the run produced any (absent means none)
        with (out_dir / "session_decision_events.jsonl").open("w") as fh:
            for row in result["_decision_events"]:
                fh.write(json.dumps({k: (str(v) if isinstance(v, Decimal) else v) for k, v in row.items()}, sort_keys=True, default=str) + "\n")
    if result.get("intent_journal") is not None:       # 11 Nov (09 Nov markout note): linked pair economics per maker fill, a new file; reads what the run wrote, changes nothing in it
        from crypto_stat_arb.metrics import pair_economics
        pe = pair_economics(result["fills"], result["intent_journal"], hedge_price_basis=hedge_price_basis)
        with (out_dir / "session_pair_economics.jsonl").open("w") as fh:
            for row in pe["rows"]:
                fh.write(json.dumps(row, default=str) + "\n")
        (out_dir / "session_pair_economics.json").write_text(json.dumps({"label": "EXPLORATORY: linked pair economics per maker fill, session runtime", "summary": pe["summary"], "metadata": pe["metadata"],
                                                                          **({"impact_level3": result["impact_level3"]} if "impact_level3" in result else {})}, indent=1, default=str))


# ---- the decomposed price moves after a fill: one place for the replay and the paper session (2 Jan 2027, order F22 part 2) ----------------------------------------------------------
def _decomposed_tracker(config):
    from crypto_stat_arb.simulation.latency_model import MarkoutTracker
    return MarkoutTracker(tuple(config.markout_horizons_s), decompose=True, **({"mid_max_age_s": float(config.markout_mid_max_age_s)}
                                                                                if getattr(config, "markout_mid_max_age_s", None) is not None else {}),   # W12 item 5 (OFF)
                          **({"fill_price_denominator": True} if getattr(config, "markout_fill_price_denominator", False) else {}))           # B6 (GAP02, OFF)


def _markout_age_kw(tracker, mid_ts: dict) -> dict:
    """W12 item 5: the age rule's inputs, only when markout_mid_max_age_s is set (off: the calls are exactly as before)."""
    return {} if tracker.mid_max_age_s is None else {"mid_ts": dict(mid_ts), "mid_ts_basis": "last_book_message"}


def _record_markout_fill(tracker, e: dict, ts_s: float, mids: dict, mid_ts: dict, **more) -> bool:
    """One FILL row of the ledger into the tracker, at `ts_s` on the clock of `mids`; False when its venue had no mid yet."""
    venue = e["venue"]
    m0 = mids.get(venue)
    if m0 is None or m0 <= 0:
        return False
    role = "maker" if (e.get("order") or {}).get("post_only") else "taker"
    age = {} if tracker.mid_max_age_s is None else {"mid_at_fill_ts": mid_ts.get(venue), "mid_ts_basis": "last_book_message"}
    tracker.record_fill(ts_s, venue, str(e["side"]).lower(), float(e["fill_price"]), float(e["fill_quantity"]), role, mid_at_fill=m0, fee=float(e.get("fee_delta") or 0.0), **age, **more)
    return True


def _markout_section(tracker, skipped_no_mid: int) -> dict[str, Any]:
    return {"label": "EXPLORATORY: decomposed markouts (captured C, adverse D, M = C + D, fee, net) per fill and horizon, bps of the mid at the fill, positive = good for us; mid at the fill = the mid before the event that caused it",
            "by_venue_role": tracker.decomposed_summary(by=("venue", "role")), "excluded_counts": tracker.excluded_counts(), "fills_skipped_no_mid_before": skipped_no_mid,
            "rows": len(tracker.rows), "age_rule": "off (no mid_max_age_s)" if tracker.mid_max_age_s is None else f"on: mid_max_age_s {tracker.mid_max_age_s} (last book message of any kind; W12 item 5)"}


def _write_markout_rows(rows, out_dir: Path) -> None:
    with (out_dir / "session_markouts_decomposed.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, default=str) + "\n")


def walk_markouts(tracker, events, ledger_events, *, venue_clock: bool) -> dict[str, int]:
    """A finished session's book messages (in the order it applied them) and its ledger's fills into `tracker`, by the replay's rules: the mid at a fill is the one before the event that caused it,
    and a horizon reads the book as of its time. The clock is ours (received, booked), as in a replay; with `venue_clock` it is the venue's own matching time of both the message and the fill, and each
    row says how long after the fill we booked it. Each venue is walked alone, in its own order: a venue's clock says nothing about another's, and one that goes back counts from the time before it."""
    from crypto_stat_arb.orderbook import OrderBook as CoreBook
    stamp = (lambda ev: ev.source_ts_ns or ev.exchange_ts_ns) if venue_clock else (lambda ev: ev.receive_ts_ns)
    counts = {"fills_skipped_no_mid_before": 0, "fills_skipped_no_venue_time": 0}
    fills: dict[str, list] = {}
    for e in ledger_events:
        if e.get("event_type") != "FILL":
            continue
        at = e["ts_ns"]
        if venue_clock:                                                   # the first update that reported this much filled; a later one (a cancel) repeats the amount
            at = next((u["event_ts_ns"] for u in e["order"]["state_updates"] if Decimal(str(u["cumulative_filled_quantity"])) == Decimal(str(e["cumulative_filled_quantity"])) and u["event_ts_ns"]), None)
            if at is None:
                counts["fills_skipped_no_venue_time"] += 1
                continue
        fills.setdefault(e["venue"], []).append((int(at), e))
    same_event_ns = 0 if venue_clock else 1_000                           # the OMS stamps each fill at least 1 ns after the last: a message's second fill is booked a few ns after it, and is still its fill
    end_ns = max((stamp(ev) for ev in events), default=0)
    for venue, rows in sorted(fills.items()):
        rows.sort(key=lambda row: row[0])
        books, mids, mid_ts, now, done = {}, {}, {}, 0, 0

        def record(upto: int | None) -> None:
            nonlocal done
            while done < len(rows) and (upto is None or rows[done][0] <= upto):
                at, e = rows[done]
                done += 1
                if not _record_markout_fill(tracker, e, at / _NS, mids, mid_ts, **({"tags": {"booked_after_ms": (e["ts_ns"] - at) / 1e6}} if venue_clock else {})):
                    counts["fills_skipped_no_mid_before"] += 1
        for ev in events:
            if ev.venue != venue:
                continue
            now = max(now, stamp(ev))
            record(now + same_event_ns)
            if tracker.due(now / _NS):
                tracker.resolve_asof(now / _NS, mids, **_markout_age_kw(tracker, mid_ts))
            book = books.setdefault(ev.instrument_id, CoreBook(venue, ev.instrument_id))
            book.apply(ev)
            mid_ts[venue] = now / _NS
            if book.bids and book.asks:
                mids[venue] = float((book.best_bid + book.best_ask) / 2)
        record(None)
        for finalize in (False, True):
            tracker.resolve_asof(end_ns / _NS + 1e-9, mids, finalize=finalize, **_markout_age_kw(tracker, mid_ts))
    return counts


def _paper_markouts(paper, markout_tracker) -> dict[str, Any]:
    """operations.paper_markouts (2 Jan 2027, OFF): the section for the manifest; the rows go to the replay's file. Records only, so whatever fails here is named in the section and costs nothing else."""
    venue_clock = paper.session.execution_mode == ExecutionMode.VENUE_TESTNET
    try:
        tracker = markout_tracker()
        counts = walk_markouts(tracker, paper.events, paper.session.ledger.events, venue_clock=venue_clock)
        section = _markout_section(tracker, counts["fills_skipped_no_mid_before"])
        if tracker.rows:
            _write_markout_rows(tracker.rows, paper.output_dir)
        return {**section, "fills_skipped_no_venue_time": counts["fills_skipped_no_venue_time"],
                "clock": "the venue's matching time of the fill and of each book message" if venue_clock else "our clock: the fill when booked, each book message when received (as in a replay)",
                "messages": len(paper.events), "messages_missing": paper.events_missing_from_recording + paper.dropped_from_memory}
    except Exception as exc:                                               # noqa: BLE001
        (paper.output_dir / "session_markouts_decomposed.jsonl").unlink(missing_ok=True)
        return {"status": "NOT_WORKED_OUT", "reason": f"{type(exc).__name__}: {exc}"}


def paper_session_writer(paper, markout_tracker=None) -> dict[str, Any]:
    """Owner 21 Nov (item 6 b): what a paper session (simulated or with sends) writes at its end through the shared writer: session_orders, session_fills, session_signals, session_decision_events (only
    when any), session_pair_economics and a PAPER session_manifest.json (no replay-only sections). Handed to the core's LivePaperSession by live_paper_setup, so the core imports no backtester.
    `markout_tracker` (operations.paper_markouts, OFF): makes the tracker for the price moves after each fill."""
    s = paper.session
    shim = next(x for x in s.strategies if isinstance(x, ArbSessionStrategy))
    rec = session_records(s, shim)
    journal = list(s.intent_observer.layer.journal) if s.intent_observer is not None else None
    rec["intent_journal"] = journal
    rec["intent_fills"] = list(s.intent_observer.layer.fills) if s.intent_observer is not None else None
    streamed = (paper.output_dir / "session_intent_journal.jsonl").is_file()
    write_session_common(rec, paper.output_dir, write_intent=not streamed,
                         hedge_price_basis=("venue fill price reported by the venue testnet" if s.execution_mode == ExecutionMode.VENUE_TESTNET else "simulated fill price (queue simulator on live public books)"))
    strategy = shim.strategy
    manifest = {"label": "EXPLORATORY: paper session (live public books), not a result to quote", "runtime": "paper", "execution_mode": s.execution_mode.value,
                "profile": (paper.profile_lifecycle or {}).get("profile"), "profile_lifecycle": paper.profile_lifecycle,
                "positions": {f"{v}:{i}": str(q) for (v, i), q in s.ledger.positions.items()}, "cash_by_venue": {v: str(c) for v, c in s.ledger.cash_deltas.items()},
                "ledger_event_counts": dict(Counter(e["event_type"] for e in s.ledger.events)),
                "strategy_counters": {"evaluations": strategy.evaluations, "signals": strategy.signals, "best_edge_seen_bps": None if strategy.best_edge_seen_bps == float("-inf") else strategy.best_edge_seen_bps,
                                      "rejects": {k: v for k, v in strategy.rejects.items() if v},
                                      **({"pairs_skipped_off_map": dict(strategy.pairs_skipped_off_map)} if getattr(strategy, "pairs_skipped_off_map", None) else {})},     # 4 Dec respect_route_map: written only when something was left out
                "counts": {"orders": len(rec["orders"]), "fills": len(rec["fills"]), "signals": len(rec["signals"]), "decision_events": len(rec["_decision_events"] or [])},
                "intent_journal": "streamed per record (W2a)" if streamed else ("written at the end" if journal is not None else None),
                "not_in_a_paper_manifest": "the replay-only sections (feed coverage, queue executor diagnostics, markout decomposition, ticks, hedge-fault injection)"}
    route = write_route_records(s.intent_observer.layer if s.intent_observer is not None else None, paper.output_dir, getattr(s.ledger, "events", None))     # Phase 3 Part 4: the same writer as the replay
    if route is not None:
        manifest["route_records"] = route
    if markout_tracker is not None:
        manifest["markout_decomposed"] = _paper_markouts(paper, markout_tracker)
        manifest["not_in_a_paper_manifest"] = manifest["not_in_a_paper_manifest"].replace("markout decomposition, ", "")
    (paper.output_dir / "session_manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    return {"files": sorted(p.name for p in paper.output_dir.iterdir() if p.name.startswith("session_")), **manifest["counts"],
            **({} if markout_tracker is None else {"markout_rows": manifest["markout_decomposed"].get("rows", 0)})}


def write_result(result: dict, out_dir: Path) -> None:
    replay_interlock(out_dir=out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_session_common(result, out_dir)
    if result.get("reject_trace") is not None:
        with (out_dir / "session_reject_trace.jsonl").open("w") as fh:
            for ts, reason in result["reject_trace"]:
                fh.write(json.dumps([ts, reason]) + "\n")
    if result.get("_maker_observations") is not None:       # E0 step (g): a new file, observation only
        with (out_dir / "maker_observations.jsonl").open("w") as fh:
            for row in result["_maker_observations"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_lifecycle") is not None:             # owner 12 Nov: the lifecycle report by regime, a new file next to the statistics block; only when the replay was asked for it
        (out_dir / "session_lifecycle_report.json").write_text(json.dumps(result["_lifecycle"], indent=1, default=str))
    if result.get("_restart") is not None:                # Step 2.4 (owner 10 Dec): the kill, what the restart recovered and against what the venues did; only with --restart-at
        (out_dir / "session_restart.json").write_text(json.dumps(result["_restart"], indent=1, default=str))
    if result.get("_ems_coverage") is not None:           # owner 12 Nov (section J): the EMS path coverage table, tactic and placement of every order, the per-order checks
        (out_dir / "session_ems_path_coverage.json").write_text(json.dumps(result["_ems_coverage"], indent=1, default=str))
    if result.get("manifest", {}).get("dislocation") is not None and result.get("_dislocation_episodes") is not None:       # W6: the notify-only episode records, one per closed episode
        with (out_dir / "session_dislocation_episodes.jsonl").open("w") as fh:
            for row in result["_dislocation_episodes"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_cost_chain") is not None:            # Phase 4 P3 (owner 3 Dec, OFF): one chain per hedge child
        with (out_dir / "session_cost_chain.jsonl").open("w") as fh:
            for row in result["_cost_chain"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_pair_ledger") is not None:           # Phase 4 P4 (owner 3 Dec, OFF): pair-level rows
        with (out_dir / "session_pair_ledger.jsonl").open("w") as fh:
            for row in result["_pair_ledger"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_funding_counterfactual") is not None:   # Phase 4 P7 (owner 3 Dec, OFF): COUNTERFACTUAL records
        with (out_dir / "session_funding_counterfactual.jsonl").open("w") as fh:
            for row in result["_funding_counterfactual"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_opportunity_report") is not None:    # Phase 4 P5 (owner 3 Dec, OFF): one row per parent
        with (out_dir / "session_opportunity_report.jsonl").open("w") as fh:
            for row in result["_opportunity_report"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_quote_record") is not None:          # Phase 4 P1 (owner 3 Dec, OFF): one row per maker quote
        with (out_dir / "session_quote_record.jsonl").open("w") as fh:
            for row in result["_quote_record"]:
                fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
    if result.get("_markout_rows"):
        _write_markout_rows(result["_markout_rows"], out_dir)
    (out_dir / "session_manifest.json").write_text(json.dumps({k: v for k, v in result.items() if k not in ("signals", "orders", "fills", "reject_trace", "intent_journal", "intent_fills", "_markout_rows", "_maker_observations", "_decision_events", "_lifecycle", "_ems_coverage", "_dislocation_episodes", "_quote_record", "_opportunity_report", "_funding_counterfactual", "_pair_ledger", "_cost_chain")}, indent=1, default=str))


# ---- parity (D5): v1_5 on the session against v1_4 on the backtester's loop ----------------------------------------------------------------------------------------------------
# Tolerances, written in the prompt before any run: signals equal in count and within 1 ms; orders equal in count, side and quantity with the limit price within 1 tick of the venue;
# fills equal in count, within 1 ms and 1 tick; P&L within 0.05 USDT per slice at size 1 SOL. A difference above a tolerance is a finding to classify (rounding, BUG_BACKTEST,
# BUG_CORE, BY_DESIGN), never something to tune away. Fills are compared per (venue, side) because the two paths split one fill differently (the backtester reports partial chunks).
TOLERANCES = {"signal_time_s": 1e-3, "fill_time_s": 1e-3, "price_ticks": 1.0, "pnl_usdt": 0.05}


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def _by_leg(fills: list[dict]) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    for f in fills:
        leg = out.setdefault((f["venue"], f["side"]), {"qty": 0.0, "notional": 0.0, "first_ts": f["ts"], "last_ts": f["ts"], "rows": 0, "fee": 0.0})
        leg["qty"] += f["qty"]
        leg["notional"] += f["qty"] * f["price"]
        leg["first_ts"], leg["last_ts"] = min(leg["first_ts"], f["ts"]), max(leg["last_ts"], f["ts"])
        leg["rows"] += 1
        leg["fee"] += f.get("fee", 0.0)
    for leg in out.values():
        leg["vwap"] = leg["notional"] / leg["qty"] if leg["qty"] else 0.0
    return out


def old_fills(run_dir: Path) -> list[dict]:
    """The backtester's trades.jsonl as fills: venue, side, qty, price, time (seconds), fee."""
    return [{"venue": r["venue"], "side": r["side"], "qty": float(r["qty"]), "price": float(r["price"]), "ts": float(r["ts"]), "fee": float(r.get("fee", 0.0))} for r in _rows(run_dir / "trades.jsonl")]


def new_fills(run_dir: Path) -> list[dict]:
    """The session's ledger FILL events as fills (venue names lower-cased to the feed's)."""
    out = []
    for e in _rows(run_dir / "session_fills.jsonl"):
        out.append({"venue": str(e["venue"]).lower(), "side": str(e["side"]).lower(), "qty": float(e["fill_quantity"]), "price": float(e["fill_price"]), "ts": int(e["ts_ns"]) / _NS,
                    "fee": float(e.get("fee_delta", e.get("fee", 0.0)) or 0.0)})
    return out


def compare_parity(old_dir: Path, new_dir: Path, ticks: dict[str, float], windows_ns: list[list] | None = None, until: float | None = None) -> dict:
    """Per (venue, side) leg: quantity, vwap price in ticks, first and last fill time, row counts; the signal count; every difference above a tolerance, each with whether it lies inside a
    suspension window of the session run. Classification is done by a person from this output and recorded in the run manifest (a machine cannot tell BUG_CORE from BY_DESIGN)."""
    keep = (lambda rows: rows) if until is None else (lambda rows: [r for r in rows if r['ts'] <= until])        # owner 8 Nov: only the hours where both venues have data
    o, n = _by_leg(keep(old_fills(old_dir))), _by_leg(keep(new_fills(new_dir)))
    windows = [(w[0] / _NS, w[1] / _NS) for w in (windows_ns or [])]
    inside = lambda t: any(a <= t <= b for a, b in windows)
    diffs = []
    for key in sorted(set(o) | set(n)):
        a, b = o.get(key), n.get(key)
        if a is None or b is None:
            diffs.append({"leg": key, "what": "leg present in only one run", "old": a, "new": b})
            continue
        tick = ticks[key[0]]
        if abs(a["qty"] - b["qty"]) > 1e-9:
            diffs.append({"leg": key, "what": "quantity", "old": a["qty"], "new": b["qty"]})
        if abs(a["vwap"] - b["vwap"]) > TOLERANCES["price_ticks"] * tick:
            diffs.append({"leg": key, "what": "price (ticks)", "old": a["vwap"], "new": b["vwap"], "ticks": (b["vwap"] - a["vwap"]) / tick})
        for edge in ("first_ts", "last_ts"):
            if abs(a[edge] - b[edge]) > TOLERANCES["fill_time_s"]:
                diffs.append({"leg": key, "what": f"time {edge}", "old": a[edge], "new": b[edge], "seconds": b[edge] - a[edge], "in_session_window": inside(a[edge]) or inside(b[edge])})
    old_summary = json.loads((old_dir / "summary.json").read_text()) if (old_dir / "summary.json").exists() else {}
    new_summary = json.loads((new_dir / "summary.json").read_text()) if (new_dir / "summary.json").exists() else {}
    return {"tolerances": TOLERANCES, "old_legs": {f"{k[0]}/{k[1]}": v for k, v in o.items()}, "new_legs": {f"{k[0]}/{k[1]}": v for k, v in n.items()},
            "signals": {"old": old_summary.get("signals"), "new": new_summary.get("signals")}, "differences": diffs, "windows": len(windows),
            "classification": "UNCLASSIFIED: to be classified by hand (rounding, BUG_BACKTEST, BUG_CORE, BY_DESIGN) and recorded in the run manifest"}


def order_times_old(events) -> list[dict]:
    """Per order on the backtester's loop, in send order: decision (= send; the decision is the send there), send, arrival (a passive order's `order_resting`, a taker's fill), first and last fill."""
    from types import SimpleNamespace
    rows, by_id = [], {}
    for e in events:
        if isinstance(e, dict):                                     # a row of order_events.jsonl
            e = SimpleNamespace(**e)
        if e.kind == "order_sent":
            row = {"venue": e.venue, "side": e.side, "decision": e.ts, "send": e.ts, "arrival": None, "fills": []}
            by_id[e.order_id] = row
            rows.append(row)
        elif e.kind == "order_resting" and e.order_id in by_id:
            by_id[e.order_id]["arrival"] = e.ts
        elif e.kind == "fill":
            owner = next((r for r in reversed(rows) if r["venue"] == e.venue and r["side"] == e.side and r["send"] <= e.ts), None)     # a fill belongs to the latest earlier order on its venue and side
            if owner is not None:
                owner["fills"].append(e.ts)
    return rows


def order_times_new(replay: "SessionReplay") -> list[dict]:
    """The same table from the session: decision (the opportunity's time), send (ORDER_IN_FLIGHT), arrival (ORDER_ARRIVED), fills (ledger FILL events), in send order."""
    s = replay.session
    decision = {}
    for e in s.ledger.events:
        if e["event_type"] == "OPPORTUNITY":
            decision[e.get("opportunity", {}).get("opportunity_id")] = e["ts_ns"] / _NS
    side = {c.order_id: (c.side.value.lower(), c.opportunity_id) for p in s.oms.plans.values() for c in p.children}
    rows, by_id = [], {}
    for t in s.router.trace:
        if t["record_type"] == "ORDER_IN_FLIGHT" and t["action"] == "SUBMIT":
            sd, opp = side.get(t["order_id"], ("", None))
            row = {"venue": t["venue"].lower(), "side": sd, "decision": decision.get(opp), "send": t["ts_ns"] / _NS, "arrival": t["arrival_ts_ns"] / _NS, "fills": []}
            by_id[t["order_id"]] = row
            rows.append(row)
    for e in s.ledger.events:
        if e["event_type"] == "FILL" and e.get("order_id") in by_id:
            by_id[e["order_id"]]["fills"].append(e["ts_ns"] / _NS)
    first_of: dict = {}
    for t in s.router.trace:                                  # a hedge's decision is the maker fill that triggered it (FILL_TRIGGERED), as on the backtester's loop
        if t["record_type"] == "ORDER_IN_FLIGHT" and t["action"] == "SUBMIT" and t["order_id"] in by_id:
            opp = side.get(t["order_id"], ("", None))[1]
            if opp in first_of and first_of[opp]["fills"]:
                by_id[t["order_id"]]["decision"] = first_of[opp]["fills"][0]
            first_of.setdefault(opp, by_id[t["order_id"]])
    return rows


def compare_order_times(old_rows: list[dict], new_rows: list[dict], tolerance_s: float = 1e-3) -> list[dict]:
    """Order by order (send order): each of decision, send, arrival, first and last fill with its difference and whether it is within the stated tolerance (1 ms)."""
    out = []
    for i in range(max(len(old_rows), len(new_rows))):
        a = old_rows[i] if i < len(old_rows) else None
        b = new_rows[i] if i < len(new_rows) else None
        if a is None or b is None:
            out.append({"order": i, "what": "order present in only one run", "old": a, "new": b})
            continue
        row = {"order": i, "venue": (a["venue"], b["venue"]), "side": (a["side"], b["side"])}
        for name, x, y in (("decision", a["decision"], b["decision"]), ("send", a["send"], b["send"]), ("arrival", a["arrival"] if a["arrival"] is not None else (a["fills"] or [None])[0], b["arrival"]),
                           ("first_fill", (a["fills"] or [None])[0], (b["fills"] or [None])[0]), ("last_fill", (a["fills"] or [None])[-1], (b["fills"] or [None])[-1])):
            row[name] = {"old": x, "new": y, "diff_s": None if x is None or y is None else y - x, "within_tolerance": None if x is None or y is None else abs(y - x) <= tolerance_s}
        out.append(row)
    return out


def live_paper_setup(profile_name: str, overrides=None, case_label: str | None = None) -> dict:
    """Phase D, D7d (owner 9 Nov): what `live-paper --strategy-setup new_backtest.session_replay:live_paper_setup --strategy-profile NAME` needs to run the PROFILE's strategy in a paper session: the same
    `ArbSessionStrategy` over `CrossVenueArbStrategy` the session replay builds, the profile's maker settings for the queue simulator, and the session rules the replay passes to `TradingSession`
    (fill-triggered dispatch, the maker venue, the hedge policy, the timing latency model, the maker order lifetime). Returns {"session_kwargs", "queue_simulation", "strategy_builder"}.
    The live feed supplies books and time; nothing here reads a dataset (the run-specific fields given to apply_profile are placeholders; the tick sizes come from the live config file, which `out/integration/paper_live/make_config.py` builds with the dated March ticks)."""
    from dataclasses import asdict

    from .profiles import apply_overrides, apply_profile, load_profile

    profile = apply_overrides(load_profile(profile_name), overrides, case_label)        # A2 (owner 21 Nov): a labelled paper case; no overrides = the profile as written
    cfg = apply_profile(profile, pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", data_root="", output_dir="")
    if cfg.runtime != "session":
        raise ValueError(f"profile {profile_name} does not select the session runtime")
    own_take = bool(getattr(cfg, "own_take_decisions", False))        # OWN-1 for paper (owner 5 Dec): the simulated venue is wired below; a real venue gets nothing (its feed shows our takes)
    query_marker = own_take_query_marker(cfg, own_take)                 # OWN-1 fix A (owner 6 Dec, OFF): set on the simulated venue's adapters below
    if getattr(cfg, "own_take_refresh", "on_read") != "on_read":       # the A2 refresh gap (owner 2 Dec): set on the replay's adapters only in this build
        raise ValueError("own_take_refresh is not wired for paper sessions in this build (replay only)")
    # Sprint 2b (owner 4 Dec, option A): the replay-fidelity rules (W12 items 2 and 5: truth books from the recording, the cancel time basis, the equal-time policy, the exact markout resolution)
    # describe how a REPLAY reproduces the venue; a paper session has the live venue's books and clock and applies none of them. It ACCEPTS a profile that sets them (so the candidate can carry them)
    # and lists them in its setup summary as not applied (as for the Phase 4 outputs, 3 Dec). Until 4 Dec each was refused here.
    paper_markouts = (profile.get("operations") or {}).get("paper_markouts", False)          # 2 Jan 2027 (order F22 part 2), OFF: the price moves after each fill, worked out at the session's end
    if not isinstance(paper_markouts, bool):
        raise ValueError(f"operations.paper_markouts must be true or false, got {paper_markouts!r}")
    replay_only_settings = sorted([n for n in ("recorded_truth_books", "session_cancel_time_basis", "session_equal_time_policy", "session_monotonic_clock", "session_paper_processing_clock") if getattr(cfg, n, False)]
                                  + (["markout_resolve"] if getattr(cfg, "markout_resolve", "touch_change") != "touch_change" and not paper_markouts else []))
    if cfg.timing is not None and cfg.timing.processing_ms:              # owner 9 Dec (v1_20 sets it): a paper session runs on the wall clock, so its own processing time is real already;
        replay_only_settings.append("timing.processing_ms")              # the replay's constant would count it twice. Accepted, not applied, listed.
        cfg.timing = dataclasses.replace(cfg.timing, processing_ms={}, processing_source="")
    if cfg.timing is not None and cfg.timing.host_queue:                 # 12 Dec C5: likewise: a paper session's host is real
        replay_only_settings.append("timing.host_queue")
        cfg.timing = dataclasses.replace(cfg.timing, host_queue={})
    for name in ("equity_curve", "equity_curve_exclude_unsafe"):         # P1-P5 (3 Dec): replay only in this build (the tick grid is wired below, 3 Dec)
        if getattr(cfg, name, False):
            raise ValueError(f"{name} is not wired for paper sessions in this build (replay only)")
    # Phase 4 observation outputs (owner 3 Dec, v1_19 the CANDIDATE): they add replay output files and never change a decision, so a paper session ACCEPTS a profile that sets them and says,
    # in its summary, that it does not produce them (until 3 Dec they were refused here, which would have kept the candidate out of paper and testnet).
    replay_only_outputs = [n for n in ("quote_record", "markout_views", "opportunity_report", "pair_ledger", "cost_chain") if getattr(cfg, n, False)]
    replay_only_outputs += [n for n in ("impact", "split") if getattr(cfg, n, None) is not None]   # owner 6 Dec (v1_21): the Tier 2 curve and split evidence are journaled by the replay's evidence provider only; paper accepts and names them
    # Parity (owner 4 Dec, "close these"): a feed rule the profile sets that paper's own feeder must apply too. The live Bybit trade keeps the wire item as `native`, whose RPI field is upper case,
    # so with rpi_flag_any_case paper's feeder must mark such a print RPI, as the replay of the same profile does. Until 4 Dec paper ignored it and did not say so. The mark changes a fill only
    # where the maker block's exclude_rpi_trades is on (off in v1_19 and v1_20 today: there it changes nothing).
    feed_settings_applied = ["rpi_flag_any_case"] if getattr(cfg, "rpi_flag_any_case", False) else []
    # step 7 valid_pair: refused here until 6 Dec (EMS and routing order, "close these" step 1). The rule reaches the paper session through profile_session_rules, and LivePaperSession gives the
    # live feed service's gate (the gate a paper session acts on) min_valid_books 2 for it.
    venues = tuple(cfg.venues)
    names = {v: v.upper() for v in venues}
    fee_specs, _ = core_fee_specs(cfg.pair, cfg.bybit_fee_preset, cfg.binance_fee_preset)
    specs = make_venues(cfg.latency_preset, cfg.bybit_fee_preset, cfg.binance_fee_preset, fee_specs=fee_specs)
    venue_specs = {v: specs[v] for v in venues}
    for v, trust in (cfg.trust_local_ts or {}).items():
        if v in venue_specs:
            venue_specs[v] = replace(venue_specs[v], trust_local_ts=bool(trust))
    hf, hedge_cfg = cfg.hedge_faults, (cfg.execution.hedge if getattr(cfg, "execution", None) is not None else {})
    layer_risk_mode, breaker_config = profile_safety_values(profile, profile_safety_default(profile))      # 9B: before the hedge policy, which checks a schedule against the breaker limit (pure; moved up, unchanged)
    routing = cfg.execution.routing if getattr(cfg, "execution", None) is not None else {}
    if (routing or {}).get("mode") == "split" and getattr(cfg.arb, "close_reservation", False):
        raise ValueError("execution.routing.mode split with arb.close_reservation is refused (D4): the per-pair close reservation reads fills only on the opportunity's two venues")
    hedge_policy = HedgePolicy(retry_limit=int(getattr(hf, "max_retries", 0) or 0), retry_backoff_ns=int(float(getattr(hf, "retry_backoff_s", 0.0) or 0.0) * _NS),
                               query_attempt_limit=int(getattr(hf, "unknown_query_max_attempts", 3) or 3),
                               **hedge_policy_fields(hedge_cfg, cfg.arb.max_walk_bps, breaker_net_exposure_s=None if breaker_config is None else breaker_config.net_exposure_s,
                                                     **({"routing": routing} if (routing or {}).get("mode") == "split" else {})),
                               **hedge_dust_fields(profile))
    timelines = Timelines(cfg.timing) if cfg.timing is not None else None
    # W2a (owner 17 Nov): the same rules as the replay, from the one builder. A paper session of v1_9 or later runs the PROFILE's own safety values (its breaker block and its layer risk mode, enforce;
    # `profile_safety_default`), and every paper session its execution config, the intent journal and the markout horizons: before this it ran none of them (audit A2 12.2 finding 4).
    session_kwargs = profile_session_rules(cfg, profile, names, hedge_policy=hedge_policy, latency_model=TimelinesLatencyModel(timelines) if timelines is not None else None,
                                           layer_risk_mode=layer_risk_mode, breaker_config=breaker_config)
    if paper_markouts:                                                # no paper file ever read the session's own tracker: not built, so it collects nothing while trading
        for name in ("markout_horizons_s", "markout_resolve"):
            session_kwargs.pop(name, None)

    def build(paper) -> list:
        session = paper.session
        if feed_settings_applied and getattr(paper, "feeder", None) is not None:
            paper.feeder.rpi_any_case = True                               # the shared feeder's switch, as the replay sets it (W12 item 7)
        if cfg.arb.maker_max_age_s > 0:
            session.oms.order_lifetime_ns = int(cfg.arb.maker_max_age_s * _NS)       # the profile's MANDATORY maker order lifetime, the same rule as the replay
        arb_cfg = cfg.arb
        if getattr(cfg, "arb_ticks_from_dataset", False):             # owner 3 Dec (v1_18 re-pin): the paper strategy rounds with the instruments' tick (the venue's dated grid), as the replay does
            arb_cfg = replace(cfg.arb, venue_ticks={v: float(paper.cfg.instruments.get(names[v], paper.cfg.instrument_id).tick_size) for v in venues})
        strategy = CrossVenueArbStrategy(cfg.pair, venue_specs, arb_cfg)
        views_of = lambda: {v: paper._views[names[v]] for v in venues}
        view_books = views_of
        simulated = {n: a for n, a in (getattr(session.router, "adapters", None) or {}).items() if hasattr(a, "withheld")}
        if own_take and simulated:                                    # OWN-1 (owner 5 Dec): the same provider as the replay; the paper's simulated venue has no Level 3 and no A5 copy
            from crypto_stat_arb.simulation.queue_adapter import own_take_decision_books
            ticks = {n: paper.cfg.instruments.get(n, paper.cfg.instrument_id).tick_size for n in simulated}
            net_views, net_core = own_take_decision_books(simulated, session.books, paper.cfg.instrument_id, ticks)
            for a in simulated.values():
                a.own_take_query_marker = query_marker
            session.oms.net_book = net_core
            view_books = lambda: net_views(views_of(), names.get)
        return [ArbSessionStrategy(strategy, ledger=session.ledger, oms=session.oms, states={v: paper._states[names[v]] for v in venues}, instruments=paper.cfg.instruments,
                                   instrument_id=paper.cfg.instrument_id, venue_names=names, eligibility_policy=session.alignment_policy,
                                   view_books=view_books)]

    from crypto_stat_arb.config import amend_guard_from_profile
    guard = amend_guard_from_profile(profile)
    if guard is not None:
        session_kwargs["amend_guard"] = guard             # owner 16 Nov: read by TradingSession only when it sends real orders
    from crypto_stat_arb.config import cancel_on_disconnect_from_profile, incident_capture_from_profile, hedge_lag_cap_from_profile, order_gateway_from_profile, persistent_http_from_profile, private_first_from_profile
    return {"session_kwargs": session_kwargs, "queue_simulation": asdict(cfg.maker), "strategy_builder": build,
            "real_order_problems": check_real_order_profile(profile),           # (c): empty when the profile meets every real-order requirement (v1_10 and later); a real-order session refuses otherwise
            "incident_capture": incident_capture_from_profile(profile),      # W2b: None for every profile without the block (nothing is built)
            "cancel_on_disconnect": cancel_on_disconnect_from_profile(profile),  # 15 Oct item 1: None for every profile without oms.cancel_on_disconnect (OFF)
            "order_gateway": order_gateway_from_profile(profile),             # 12 Dec C3: False for every profile without oms.order_gateway (OFF)
            "private_first": private_first_from_profile(profile), "hedge_lag_cap": hedge_lag_cap_from_profile(profile),      # 12 Dec C4: False and None for every profile without the keys (OFF)
            "persistent_http": persistent_http_from_profile(profile),         # 15 Oct item 2: False for every profile without oms.persistent_http (OFF)
            "session_writer": functools.partial(paper_session_writer, markout_tracker=lambda: _decomposed_tracker(cfg)) if paper_markouts else paper_session_writer,                           # owner 21 Nov (item 6 b): the paper session writes guard B's common set through the shared writer
            # owner 21 Nov (single-candidate item 3): paper without sends may run any profile; its summary says which lifecycle, and only the CANDIDATE's paper output is candidate evidence.
            # Paper WITH sends is refused for a non-CANDIDATE profile by the core session itself (TradingSession, VENUE_TESTNET).
            "profile_lifecycle": {"profile": profile.get("name"), "lifecycle": profile_lifecycle(profile.get("name")),
                                  **({"replay_only_outputs_not_produced_in_paper": replay_only_outputs} if replay_only_outputs else {}),
                                  **({"replay_only_settings_not_applied_in_paper": replay_only_settings} if replay_only_settings else {}),
                                  **({"feed_settings_applied_in_paper": feed_settings_applied} if feed_settings_applied else {}), "candidate_evidence": profile_lifecycle(profile.get("name")) == "CANDIDATE",
                                  "effective_settings_sha256": cfg.release_identity.get("effective_settings_sha256")}}


def _open_jsonl(path: Path):
    """Open a .jsonl or .jsonl.gz file for line-by-line reading."""
    gz = path.with_suffix(".jsonl.gz") if path.suffix == ".jsonl" else None
    if gz and gz.exists():
        note_file_read(gz)
        return gzip.open(gz, "rt")
    note_file_read(path)
    return path.open()


def iter_recorded_events(session_dir):
    """A recorded LIVE session (the recorder's directory) as a stream of core events in the recorder's own arrival order (trace.jsonl): books from canonical.jsonl, public prints from trades.jsonl. Ticker, control,
    best-bid/ask and derivative frames are not market events; the book connection's control frames are `load_keepalive_notes`. Accepts plain .jsonl and gzip-compressed .jsonl.gz files.
    One part at a time (owner 11 Nov, the 1-day replay): a day of SOLUSDT is about 4.9 million events, more than a list of them holds in memory. Every trace line of a part refers to a row of the SAME part
    (checked on the 2026-10-29 capture: 0 unresolved of 4.9 million); a reference that is not found raises, never skips."""
    for part in sorted(Path(session_dir).glob("part-*")):
        can, trades, deriv = {}, {}, None
        if (part / "derivatives.jsonl").exists() or (part / "derivatives.jsonl.gz").exists():      # the recorder's derivatives frames (mark, index, funding): yielded as DerivativeTicker; a part without the file has none
            deriv = {}
            with _open_jsonl(part / "derivatives.jsonl") as fh:
                for line in fh:
                    row = json.loads(line)
                    deriv[row["event_id"]] = row
        with _open_jsonl(part / "canonical.jsonl") as fh:
            for line in fh:
                row = json.loads(line)
                can[row["event_id"]] = row
        with _open_jsonl(part / "trades.jsonl") as fh:
            for line in fh:
                row = json.loads(line)
                trades[row["event_id"]] = row
        with _open_jsonl(part / "trace.jsonl") as fh:
            for line in fh:
                row = json.loads(line)
                if row["disposition"] == "CANONICAL":
                    yield MarketEvent.from_dict(can[row["canonical_event_id"]])
                elif row["disposition"] == "TRADE":
                    yield TradeEvent.from_dict(trades[row["canonical_event_id"]])
                elif row["disposition"] == "DERIVATIVE" and deriv is not None:
                    yield DerivativeTicker.from_dict(deriv[row["canonical_event_id"]])


def load_paper_processing_times(session_dir) -> dict[str, int]:
    """Parity close-out option (b): the processed time paper recorded for each event of a PAPER recording (<session>/paper/paper_timestamps.jsonl: EVENT rows for book frames,
    TRADE rows for prints since core c1f7741), through the core loader. A recording without that file is refused."""
    from crypto_stat_arb.runner import load_recorded_event_timing
    path = Path(session_dir) / "paper" / "paper_timestamps.jsonl"
    if not path.exists():
        raise ValueError(f"session_paper_processing_clock needs a paper recording: {path} not found")
    return load_recorded_event_timing(path, record_types=("EVENT", "TRADE"))


def load_paper_tick_times(session_dir) -> list[int]:
    """Paper's idle-ticker runs of a PAPER recording (TICK rows, since 4 Dec), through the core loader; a recording made before then has none."""
    from crypto_stat_arb.runner import load_recorded_tick_times
    return load_recorded_tick_times(Path(session_dir) / "paper" / "paper_timestamps.jsonl")


def load_recorded_events(session_dir) -> list:
    """The whole recorded session as one list (a short capture; for a day use `iter_recorded_events`)."""
    return list(iter_recorded_events(session_dir))


def load_keepalive_notes(session_dir) -> list[tuple[int, str]]:
    """(receive_ts_ns, venue) of every frame on a BOOK connection that is not a book update: Bybit pongs and acknowledgements, any non-book Binance depth-channel frame, read from the recorder's wire file.
    Applied as `TradingSession.note_venue_message`, the rule the live service uses (a frame on the book stream proves it alive; owner 9 Nov)."""
    notes = []
    for part in sorted(Path(session_dir).glob("part-*")):
        wire = part / "wire.jsonl"
        if not wire.exists() and not wire.with_suffix(".jsonl.gz").exists():
            continue
        for line in _open_jsonl(wire):
            w = json.loads(line)
            ch, fd = w["channel"], w["frame_data"]
            if w["venue"] == "BYBIT" and ch.startswith("orderbook") and '"topic":"orderbook' not in fd:
                notes.append((w["receive_ts_ns"], "BYBIT"))
            elif w["venue"] == "BINANCE" and "depth" in ch and '"e":"depthUpdate"' not in fd and '"lastUpdateId"' not in fd:
                notes.append((w["receive_ts_ns"], "BINANCE"))
    return sorted(notes)


def feed_health_config_table(profile_names: Iterable[str]) -> dict:
    """W1 (audit A1 1.1): the effective feed-health settings of each named profile, resolved through the same loaders a run uses (no data is read; the run-specific fields are placeholders).
    Report only. A profile whose runtime is `backtester` runs on the backtester's own loop, where the core time policy is NOT used: its row says so."""
    from .profiles import apply_profile, load_profile
    out = {}
    for name in profile_names:
        profile = load_profile(name)
        cfg = apply_profile(profile, dataset="mar2024", data_root="", pair="SOLUSDT", start_date="2024-03-11", end_date="2024-03-11", output_dir="/tmp/_feed_health_table")
        venues = tuple(cfg.venues)
        try:
            raw, _notes = raw_config_from_profile(profile, pair=cfg.pair, venues=venues, ticks=dated_ticks(cfg.start_date), quantity_steps={v: quantity_steps()[v] for v in venues},
                                                  size_base=float(cfg.arb.max_position_base), seed=cfg.seed)
            app, _ = config_from_raw(raw)
            row = feed_health_config_report(app, profile)
            if row["runtime"] != "session":
                row["note"] = "runtime backtester: the core time policy is not used by this profile's own runs; the values are what a session-runtime run would get"
        except Exception as exc:                 # a profile the core loader refuses (a legacy or spot profile): reported, not guessed
            row = {"runtime": str(profile.get("runtime", "backtester")), "not_resolvable_through_the_core_loader": f"{type(exc).__name__}: {exc}"[:200]}
        out[name] = row
    return out


def size_rung_metrics(run_dir, *, tiers=((50_000.0, 0.02), (500_000.0, 0.05)), burst_window_s: float = 0.05) -> dict:
    """Phase 2 F02 b (owner 20 Nov): the figures of ONE size-ladder rung, read from a replay's output directory (nothing is re-simulated). Cost: pair gross / net bps and the hedge's cost against the
    hedge-venue touch at the decision (signal estimate), as quantiles. Completion: fully hedged share, unhedged interval, hedge children per fill (a repeat is a second child). Burst: maker fills
    within `burst_window_s` (about one hedge round trip) of the previous one. Residual: the peak net position over the run (sum over venues, from the fills). Margin: the peak notional per venue and
    its initial margin at `tiers` ((max_notional, initial_rate), ASSUMED: the v1_17 table). Throughput: maker orders per second (max over 1 s windows, by order end time) and the A1 order-rate
    tokens taken / skipped. Exits: closing signals, the reservation counts, CLOSE_UNFILLED. Stops: what blocked signals. Directions: maker buys and sells apart."""
    from bisect import bisect_left as _bl
    d = Path(run_dir)

    def rows(name):
        p = d / name
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []

    def q(values, qs=(0.01, 0.1, 0.5, 0.9, 0.99)):
        if not values:
            return None
        v = sorted(values)
        return {**{f"p{round(x * 100)}": round(v[min(len(v) - 1, int((len(v) - 1) * x))], 4) for x in qs}, "n": len(v), "min": round(v[0], 4), "max": round(v[-1], 4)}

    signals = rows("session_signals.jsonl")
    pairs = rows("session_pair_economics.jsonl")
    fills = rows("session_fills.jsonl")
    orders = rows("session_orders.jsonl")
    stops = json.loads((d / "session_limits_and_stops.json").read_text()) if (d / "session_limits_and_stops.json").exists() else {}
    hedge_cost, by_dir = [], {"buy": 0, "sell": 0}
    for p in pairs:
        by_dir[p.get("maker_side", "?")] = by_dir.get(p.get("maker_side", "?"), 0) + 1
        try:
            sig = signals[int(str(p["maker_intent_id"]).split("-")[0][3:]) - 1]
        except (ValueError, IndexError, KeyError):
            continue
        touch = (sig.get("estimate") or {}).get("hedge_touch")
        if touch and p.get("hedge_avg_price"):
            sgn = 1 if p["maker_side"] == "buy" else -1                     # maker buy: the hedge SELLS: a price below the touch is a cost
            hedge_cost.append(sgn * (touch - p["hedge_avg_price"]) / touch * 1e4)
    makers = sorted(float(p["maker_fill_ts"]) for p in pairs)
    bursts, run, longest = 0, 1, 1
    for a, b in zip(makers, makers[1:]):
        if b - a <= burst_window_s:
            bursts += 1
            run += 1
            longest = max(longest, run)
        else:
            run = 1
    pos: dict = {}
    peak_net, peak_venue = 0.0, {}
    last_px = None
    for f in sorted(fills, key=lambda r: r["ts_ns"]):
        q_ = float(f["fill_quantity"]) * (1 if f["side"] == "BUY" else -1)
        pos[f["venue"]] = pos.get(f["venue"], 0.0) + q_
        last_px = float(f["fill_price"])
        peak_net = max(peak_net, abs(sum(pos.values())))
        peak_venue[f["venue"]] = max(peak_venue.get(f["venue"], 0.0), abs(pos[f["venue"]]) * last_px)

    def im(notional):
        for cap, rate in tiers:
            if notional <= cap:
                return notional * rate
        return None
    ends = sorted(int(o["terminal_ts_ns"]) for o in orders if o.get("post_only") and o.get("terminal_ts_ns"))
    max_per_s = 0
    for i, t in enumerate(ends):
        max_per_s = max(max_per_s, i - _bl(ends, t - 1_000_000_000) + 1)
    sq = stops.get("stop_quoting") or {}
    counts = stops.get("ledger_event_type_counts") or {}
    closing = [s for s in signals if s.get("close_trigger")]
    return {
        "maker_fills": len(pairs), "maker_fills_by_direction": by_dir, "maker_qty": round(sum(float(p["qty"]) for p in pairs), 6),
        "cost": {"pair_gross_bps": q([p["pair_gross_bps"] for p in pairs if p.get("pair_gross_bps") is not None]),
                 "pair_net_bps": q([p["pair_net_bps"] for p in pairs if p.get("pair_net_bps") is not None]),
                 "hedge_cost_vs_decision_touch_bps": q(hedge_cost)},
        "completion": {"fully_hedged_share": round(sum(1 for p in pairs if p.get("fully_hedged")) / len(pairs), 4) if pairs else None,
                       "unhedged_interval_s": q([p["unhedged_interval_s"] for p in pairs if p.get("unhedged_interval_s") is not None]),
                       "repeated_hedges": sum(1 for p in pairs if (p.get("hedge_children") or 0) > 1), "hedge_children_max": max([p.get("hedge_children") or 0 for p in pairs] or [0])},
        "burst_fills": {"window_s": burst_window_s, "fills_within_window_of_previous": bursts, "longest_burst": longest if makers else 0},
        "residual": {"peak_net_base": round(peak_net, 6), "end_positions": {v: round(x, 6) for v, x in sorted(pos.items())},
                     "dust_end_base": ((sq.get("hedge_dust_carry") or {}).get("balance_end"))},
        "margin": {"peak_notional_usdt": {v: round(x, 2) for v, x in sorted(peak_venue.items())}, "peak_initial_margin_usdt_at_assumed_tiers": {v: (None if im(x) is None else round(im(x), 2)) for v, x in sorted(peak_venue.items())},
                   "tiers": [list(t) for t in tiers], "tiers_label": "ASSUMED (v1_17)"},
        "throughput": {"maker_orders": len(ends), "max_maker_orders_ending_in_1s": max_per_s, "order_rate": ((sq.get("session_limits") or {}).get("order_rate"))},
        "exits": {"closing_signals": len(closing), "close_reservation": sq.get("close_reservation"), "close_unfilled_events": counts.get("CLOSE_UNFILLED", 0)},
        "stops": {k: sq.get(k) for k in ("signals_blocked_by_breaker", "signals_blocked_by_margin_price") if k in sq} | {"session_limits_blocks": (sq.get("session_limits") or {}).get("stop_quoting_reasons"),
                  "dust_bound": ((sq.get("hedge_dust_carry") or {}).get("bound"))},
        # P10 fix 7 (owner 3 Dec): the event names the core emits (the old KILL_SWITCH_ACTIVATED, RESIDUAL_BREACH, HEDGE_UNWIND_SENT, UNWIND_SUBMIT and PARTICIPATION_LIMIT_BOUND were never
        # emitted, so they always read 0); a participation cut is a strategy reject counter, not a ledger event, so it has no entry here
        "risk_events": {k: counts.get(k, 0) for k in ("KILL_SWITCH_STATE_TRANSITION", "RESIDUAL_LIMIT_BREACH", "UNWIND_INTENT", "DUST_BOUND_REACHED", "LIMIT_STATE", "LEGGING_LIMIT_BOUND")},
        "ledger_event_type_counts": counts,
    }
