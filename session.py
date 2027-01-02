"""One trading stack shared by backtest replay, live paper and the benchmark.

The same books, integrity gate, time monitor, strategy, OMS/EMS, latency
model and risk engine are used in every mode; only the event source and the
venue adapters change. The execution mode is explicit and checked at start-up
so a paper fill can never be labelled as a venue fill (and vice versa).
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import asdict, dataclass, field, replace as dataclass_replace
from enum import StrEnum
from decimal import Decimal
import functools
import math
import sqlite3
import time
from typing import Any, Callable

from .alignment import CrossVenueEligibilityPolicy
from .book_gate import BookIntegrityGate
from .config import AppConfig, OWN_LAG_HEDGE_VENUE_ACTIONS
from .execution import DispatchPolicy, StrategyDirectedRouter, VenueExecutionAdapter
from .latency import LatencyModel, latency_model_from_config
from .economics import opening_balance_events
from .borrow import BorrowEngine, BorrowLine, BorrowRecall
from .financing_journal import FinancingJournal
from .funding import FundingEngine, FundingRateBook, FundingSpec, is_perpetual
from .margin import LiquidationEngine, MarginConfig
from .transfers import RebalanceRule, TransferEngine, TransferRoute
from .risk import InventoryModel
from .ledger import Ledger
from .models import BookState, EventType, MarketEvent, Opportunity, OrderState, PlanState, Side, TradeEvent
from .oms import LIVE_ORDER_STATES, OMS, instrument_assets, order_may_be_live
from .circuit_breaker import CircuitBreaker, CircuitBreakerConfig
from .hedge_lifecycle import HedgeState
from .ems.risk import RestingChild, plan_flatten_on_trip
from .ems.config import DYNAMIC_ROLE_MAKER_MODEL_LABEL as DYNAMIC_LABEL
from .ems.risk_gate import ExposureView, GateChild, GateContext, GateLimits, evaluate as gate_evaluate
from .ems.intent import purpose_reduces_risk
from .orderbook import OrderBook
from .plan_store import ParentPlanStore
from .risk import RiskEngine
from .strategy import AmendQuote, CancelQuote, CrossVenueSpreadStrategy, ExitInventory, PlaceQuote
from .mean_reversion import CrossVenueMeanReversionStrategy, MeanReversionConfig
from .feed_health import FeedHealthMonitor, FeedHealthPolicy
from .time_integrity import ClockGate, ClockMeasurement, TimeIntegrityMonitor
from .rate_limits import OrderRateBucket


class ExecutionMode(StrEnum):
    INTERNAL_SIMULATION = "INTERNAL_SIMULATION"  # recorded data, simulated venue
    INTERNAL_PAPER = "INTERNAL_PAPER"            # live data, simulated venue
    VENUE_TESTNET = "VENUE_TESTNET"              # live data, real testnet orders


def assert_execution_mode(
    mode: ExecutionMode, *, live_data: bool,
    adapters: dict[str, VenueExecutionAdapter] | None, venues: tuple[str, ...],
) -> None:
    """Fail closed on combinations that would mislabel fills."""
    if mode == ExecutionMode.VENUE_TESTNET:
        if not live_data:
            raise ValueError("VENUE_TESTNET requires a live market-data feed")
        if set(adapters or {}) != set(venues):
            raise ValueError("VENUE_TESTNET requires one testnet adapter per venue")
    elif adapters and any(
        type(adapter).__name__.lower().startswith("testnet")
        for adapter in adapters.values()
    ):
        raise ValueError(f"{mode.value} must not use testnet venue adapters")
    if mode == ExecutionMode.INTERNAL_SIMULATION and live_data:
        raise ValueError("live data must run as INTERNAL_PAPER or VENUE_TESTNET")
    if mode == ExecutionMode.INTERNAL_PAPER and not live_data:
        raise ValueError("INTERNAL_PAPER requires live data; replay uses INTERNAL_SIMULATION")


def _one_save_per_message(kind: str) -> Callable:
    """23 Dec (oms.message_one_save, OFF): the rows of the plan store that one message of the event loop makes go to the disk in one step at its end, and before every hand-over of a request (OMS._save_held),
    instead of one step per row. The same rows in the same order. `kind`: market (a book, a trade, a timer tick) or venue (a request's reply, a private stream message)."""
    def wrap(entry: Callable) -> Callable:
        @functools.wraps(entry)
        def one_step(self, *args, **kwargs):
            oms = self.oms
            if kind not in oms.residual_policy.message_one_save or oms.plan_store is None or oms.plan_store.holding:
                return entry(self, *args, **kwargs)
            out = failed = None
            with oms._one_save():
                try:
                    out = entry(self, *args, **kwargs)
                except sqlite3.Error as exc:                      # not a failed save (those never leave the OMS): raised as without the switch, not taken for one by _one_save
                    failed = exc
            if failed is not None:
                raise failed
            return out
        return one_step
    return wrap


class StageTimer:
    """Bounded wall-clock samples per processing stage (MR-14)."""

    def __init__(self, max_samples: int = 200_000) -> None:
        self._samples: dict[str, deque[int]] = {}
        self._counts: dict[str, int] = {}
        self.max_samples = max_samples

    def add(self, stage: str, value_ns: int) -> None:
        store = self._samples.get(stage)
        if store is None:
            store = self._samples[stage] = deque(maxlen=self.max_samples)
        store.append(max(0, int(value_ns)))
        self._counts[stage] = self._counts.get(stage, 0) + 1

    def report(self) -> dict[str, Any]:
        result = {}
        for stage, values in sorted(self._samples.items()):
            ordered = sorted(values)
            count = len(ordered)
            result[stage] = {
                "count": self._counts[stage],
                "p50_ns": ordered[count // 2],
                "p95_ns": ordered[min(count - 1, int(count * 0.95))],
                "p99_ns": ordered[min(count - 1, int(count * 0.99))],
                "max_ns": ordered[-1],
                "mean_ns": sum(ordered) // count,
            }
        return result


def funding_engine(cfg: AppConfig, ledger: Ledger) -> FundingEngine:
    """FUNDING generator for the configured perpetual venues (none for spot)."""
    section = cfg.funding or {}
    specs = []
    for venue in cfg.venues:
        spec = cfg.instruments.get(venue, cfg.instrument_id)
        if is_perpetual(spec.product_type):
            specs.append(FundingSpec(
                venue=venue, instrument_id=spec.instrument_id,
                contract_asset=spec.instrument_id,
                settlement_asset=spec.settlement_asset or spec.quote,
                multiplier=spec.contract_multiplier, inverse=spec.inverse,
                interval_ns=spec.funding_interval_ns, anchor_ns=spec.funding_anchor_ns,
                rate_cap=spec.funding_rate_cap, rate_floor=spec.funding_rate_floor,
            ))
    rates = FundingRateBook()
    paths = section.get("rates_path")
    if paths:                                                # one path, or (owner 29 Nov) a list of paths, e.g. one settled-rate file per venue: all into the one book
        from pathlib import Path
        for path in ([paths] if isinstance(paths, (str, Path)) else paths):
            rates.load_jsonl(Path(path))
    for number, row in enumerate(section.get("rates", []), 1):
        rates.add_row(row, f"config funding.rates[{number}]")
    max_age = section.get("max_rate_age_ms")
    return FundingEngine(
        ledger, specs, rates,
        settle_lag_ns=int(section.get("settle_lag_ms", 5_000)) * 1_000_000,
        max_rate_age_ns=None if max_age is None else int(max_age) * 1_000_000,
        mark_fallback=str(section.get("mark_fallback", "none")),
        max_abs_rate=Decimal(str(section.get("max_abs_rate", "0.05"))),
        max_mark_age_ns=int(section.get("max_mark_age_ms", 60_000)) * 1_000_000,
        schedule_tolerance_ns=int(section.get("schedule_tolerance_ms", 1_000)) * 1_000_000,
    )


def borrow_engine(cfg: AppConfig, ledger: Ledger, on_forced_close=None) -> BorrowEngine:
    """Spot borrow lines (ECO03); with no lines, every spot short is refused."""
    section = cfg.borrow or {}
    spot: dict[tuple[str, str], tuple[str, str]] = {}
    eligible: dict[tuple[str, str], bool] = {}
    for venue in cfg.venues:
        spec = cfg.instruments.get(venue, cfg.instrument_id)
        if not is_perpetual(spec.product_type):
            spot[(venue, spec.instrument_id)] = (spec.base, spec.quote)
            eligible[(venue, spec.base)] = spec.borrow_applicable
    return BorrowEngine(
        ledger, [BorrowLine.from_config(row) for row in section.get("lines", [])],
        spot_instruments=spot, eligible=eligible,
        recalls=[BorrowRecall.from_config(row) for row in section.get("recalls", [])],
        repay_policy=str(section.get("repay_policy", "auto_on_buy")),
        forced_close_fee_bps=Decimal(str(section.get("forced_close_fee_bps", "0"))),
        settle_lag_ns=int(section.get("settle_lag_ms", 5_000)) * 1_000_000,
        on_forced_close=on_forced_close,
        # The legacy unconstrained model sells base it does not hold by design;
        # report those shorts as unfinanced instead of failing the run.
        unfinanced_short_policy=(
            "NOTE" if cfg.inventory_policy.model == InventoryModel.UNCONSTRAINED else "FAIL"
        ),
    )


# K3 (owner 27 Nov): a hedge-only venue (OKX demo) is accepted by the config and by the split check (_check_split_venues), but a session that lists one is REFUSED at start, before anything is
# built, because these per-venue paths still read the strategy's two venues only, so a third venue would trade without them (fail open): its books and the book gate; the latency model; the margin
# and risk sections; the account check, fee check, tier read and clock probe at paper/testnet start (paper_live); the restart reconciliation; the breaker and flatten (two venues); the session's
# private-stream router and the paper/testnet adapter factory; and owner decision 7, who closes the OKX position (split pieces build inventory there that no closing plan reduces).
# K3B (owner 28 Nov): OKX becomes a full venue in `strategy.venues` and the strategy closes positions; this refusal stays until phase 2 makes every per-venue path cover N venues.
PHASE2_NOT_COMPLETE = ("more than two strategy venues refused at start: K3B phase 2 not complete (owner 2 Dec, okx_phase2_plan/PHASE2_PLAN_CHECK.md step 0): the session's start checks, routing, "
                       "breaker, residual unwind and strategy still assume two venues in places a third would be skipped silently; lifted in step 8 with the owner's yes")
def n_venue_start_problems(venues, *, route_map, book_gate_rule: str, strategies_given: bool, maker_venues=()) -> list[str]:
    """Coordinator queue item 7 (owner 3 Dec; PHASE2_PLAN_CHECK step 8): what a session with MORE than two strategy venues still lacks. Empty for two venues (the step 0 refusal never fired there)
    and for three or more with every N-venue rule set: book_gate_rule valid_pair (step 7), explicit strategies (the built-in CrossVenueSpreadStrategy is two-venue) and
    execution.routing.hedge_venue_of mapping every maker venue (step 5; `route_map` None = not known yet, checked once the execution layer is built)."""
    if len(tuple(venues)) <= 2:
        return []
    out = []
    if book_gate_rule != "valid_pair":
        out.append("oms.book_gate_rule valid_pair (step 7) is not set")
    if not strategies_given:
        out.append("explicit strategies are not given (the built-in CrossVenueSpreadStrategy is two-venue)")
    if route_map is not None and (not route_map or set(maker_venues) - set(route_map)):
        out.append(f"execution.routing.hedge_venue_of (step 5) does not map every maker venue {list(maker_venues)} (got {dict(route_map or {})})")
    return out


CHILD_CAP_VALUES = ("band_usd", "printed_window_s", "printed_share", "depth_share")


def child_caps_problem(desk) -> str | None:
    """Step 1a (owner 7 Dec) and the plan's gap row 2 (owner 10 Dec, "Yes, build them": "caps are settings per instrument and purpose"): what is wrong with sor.parent.child_caps, or None.
    {band_usd > 0, printed_window_s > 0[, printed_share in (0, 1]][, depth_share in (0, 1]][, overrides: [{instrument?, purpose?, any of the four values}]]}. An override names an instrument,
    a purpose (ems.intent.PURPOSES) or both; one pair once."""
    from .ems.intent import PURPOSES
    def bad_values(d, need):
        for k in CHILD_CAP_VALUES:
            if k not in d:
                if k in need:
                    return f"{k} is needed"
                continue
            v = d[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not v > 0 or (k.endswith("_share") and v > 1):
                return f"{k} must be a number > 0" + (" and <= 1" if k.endswith("_share") else "")
        return None
    if not isinstance(desk, dict) or set(desk) - set(CHILD_CAP_VALUES) - {"overrides"}:
        return "keys are band_usd, printed_window_s, printed_share, depth_share and overrides"
    why = bad_values(desk, ("band_usd", "printed_window_s"))
    if why:
        return why
    if desk.get("overrides") is not None and not isinstance(desk["overrides"], list):
        return "overrides must be a list"
    seen = set()
    for o in desk.get("overrides") or ():
        if not isinstance(o, dict) or set(o) - set(CHILD_CAP_VALUES) - {"instrument", "purpose"} or not (set(o) & {"instrument", "purpose"}) or not (set(o) & set(CHILD_CAP_VALUES)):
            return f"override {o!r}: names an instrument and/or a purpose and sets at least one of {CHILD_CAP_VALUES}"
        if "purpose" in o and o["purpose"] not in PURPOSES:
            return f"override {o!r}: purpose must be one of {PURPOSES}"
        if "instrument" in o and (not isinstance(o["instrument"], str) or not o["instrument"]):
            return f"override {o!r}: instrument must be an instrument id"
        why = bad_values(o, ())
        if why:
            return f"override {o!r}: {why}"
        pair = (o.get("instrument"), o.get("purpose"))
        if pair in seen:
            return f"override for instrument {pair[0]!r} and purpose {pair[1]!r} is given twice"
        seen.add(pair)
    return None


def child_caps_setting(desk: dict, instrument: str, purpose: str) -> dict:
    """The child-cap setting of one parent (pure): the base values with the most specific override laid over them. Most specific first: instrument and purpose, then purpose, then instrument;
    a tie goes to the first listed. The shares default to ems.venue_selector.CHILD_MARKET_SHARE (10% each, as before). `override` = the index of the override used (absent: the base alone)."""
    from .ems.venue_selector import CHILD_MARKET_SHARE
    out = {"band_usd": float(desk["band_usd"]), "printed_window_s": float(desk["printed_window_s"]),
           "printed_share": float(desk.get("printed_share", CHILD_MARKET_SHARE["printed_volume"])), "depth_share": float(desk.get("depth_share", CHILD_MARKET_SHARE["depth_in_cap"]))}
    best, rank = None, 0
    for i, o in enumerate(desk.get("overrides") or ()):
        if ("instrument" in o and o["instrument"] != instrument) or ("purpose" in o and o["purpose"] != purpose):
            continue
        r = (2 if "purpose" in o else 0) + (1 if "instrument" in o else 0)
        if r > rank:
            best, rank = i, r
    if best is not None:
        out.update({k: float(v) for k, v in desk["overrides"][best].items() if k in CHILD_CAP_VALUES})
        out["override"] = best
    return out


def child_caps_window_s(desk: dict) -> float:
    """The longest printed window over the base and every override: the prints kept for the printed-volume cap (each parent then counts its own window)."""
    return max([float(desk["printed_window_s"])] + [float(o["printed_window_s"]) for o in desk.get("overrides") or () if "printed_window_s" in o])


# Step 13a (owner 10 Dec: "yes build 13a and 2.4 as proposed"): several desk parents in one session (sor.parents, a list; absent = sor.parent, ONE parent, exactly as before). The session works
# ONE parent through its _sor_* fields and the layer's observer (parent_order, schedule, schedule_t0, adaptive_due, live_cap). With sor.parents each parent's copy of those fields lives in a
# SorParentRun; _sor_step and sor_note_trade load a run, run the one-parent code unchanged, and save it back, parent by parent in priority order. Shared over all parents: the margin room
# (observer.child_caps), the plan -> parent map, the breaker, the risk gate and the layer's holds (placed in the same priority order).
SOR_RUN_SESSION_FIELDS = ("parent_cfg", "parent_state", "volume", "first_ns", "parent_id", "amended", "profile", "prints", "algo", "slice_k", "expiring_since", "last_send_ns", "sends",
                          "breaker_held", "adaptive_vol", "adaptive_dt", "adaptive_prev", "adaptive_due", "room_out", "below_min", "start_after_ns", "anchor_ns")
SOR_RUN_OBSERVER_FIELDS = ("parent_order", "schedule", "schedule_t0", "adaptive_due", "live_cap")
SOR_RUN_ACTIVE = ("waiting", "open", "expiring")


@dataclass
class SorParentRun:
    """One desk parent of sor.parents (Step 13a): its name, priority and place in the list, and its own copy of the session's one-parent fields (session `_sor_<name>`) and of the observer's
    (`obs_<name>`). Defaults = the session's at start (no parent)."""
    name: str = ""
    priority: int = 0
    index: int = 0
    parent_cfg: dict = field(default_factory=dict)
    parent_state: str = ""
    volume: float = 0.0
    first_ns: int | None = None
    parent_id: str = ""
    amended: bool = False
    profile: dict | None = None
    prints: deque = field(default_factory=deque)
    algo: dict | None = None
    slice_k: int = 0
    expiring_since: int | None = None
    last_send_ns: int = 0
    sends: int = 0
    breaker_held: dict | None = None
    adaptive_vol: Any = None
    adaptive_dt: float = 0.0
    adaptive_prev: Any = None
    adaptive_due: float | None = None
    room_out: bool = False
    below_min: tuple | None = None
    start_after_ns: int = 0
    anchor_ns: int | None = None
    obs_parent_order: str = ""
    obs_schedule: list = field(default_factory=list)
    obs_schedule_t0: float = 0.0
    obs_adaptive_due: float | None = None
    obs_live_cap: dict | None = None
    lifetime_ns: int | None = None              # the resting life this parent's setup gave its children (one for all parents; checked at start)

    def load_into(self, session) -> None:
        for f in SOR_RUN_SESSION_FIELDS:
            setattr(session, "_sor_" + f, getattr(self, f))
        for f in SOR_RUN_OBSERVER_FIELDS:
            setattr(session.intent_observer, f, getattr(self, "obs_" + f))

    def save_from(self, session) -> None:
        for f in SOR_RUN_SESSION_FIELDS:
            setattr(self, f, getattr(session, "_sor_" + f))
        for f in SOR_RUN_OBSERVER_FIELDS:
            setattr(self, "obs_" + f, getattr(session.intent_observer, f))

    def order_key(self) -> tuple:
        """The layer's order among parents (ExecutionLayer._parent_holds_sync_all): a risk-reducing purpose first, then the lower priority number, then the earlier in the list."""
        return (not purpose_reduces_risk(str(self.parent_cfg.get("purpose", "")), False), self.priority, self.index)


def sor_resume_problem(sor: dict, plan_store) -> str | None:
    """2.4 fix 1 (owner 10 Dec: "Resume the parent"): what is wrong with sor.resume_after_restart, or None (absent / false = off). On: each parent's row is saved in the plan store
    (session_stops, sor_parent:<name>) and a restarted process resumes it; so a plan store is needed, and every parent needs an algo (its slices' plans are found by their opportunity id)."""
    v = sor.get("resume_after_restart", False)
    if not isinstance(v, bool):
        return "must be true or false (absent = false)"
    if not v:
        return None
    if plan_store is None:
        return "needs the plan store (each parent's row is saved there): a replay with --restart-at, or a session with a plan store"
    blocks = list(sor.get("parents") or ([sor["parent"]] if sor.get("parent") else []))
    if not blocks:
        return "needs a parent (sor.parent or sor.parents)"
    if any(not isinstance(b, dict) or not b.get("algo") for b in blocks):
        return "every parent needs an algo (a slice's plan is found by its opportunity id, sor-<parent>-slice<k>-send<n>)"
    return None


def sor_parents_problem(sor: dict) -> str | None:
    """Step 13a: what is wrong with sor.parents, or None (absent is fine). A list of one or more parent blocks, each a sor.parent block with a unique name and an integer priority (optional,
    lower first). Two or more parents: each sends its own slices (algo), since a strategy's package can be an increment of one parent only; and their children follow one rule (child_rules
    alike; the resting life, child_max_age_s, is checked at start once each parent's default is known: the OMS keeps one resting life for every parent child)."""
    ps = sor.get("parents")
    if ps is None:
        return None
    if sor.get("parent") is not None:
        return "give sor.parent (one parent) or sor.parents (several), not both"
    if not isinstance(ps, list) or not ps or not all(isinstance(p, dict) for p in ps):
        return "sor.parents must be a non-empty list of parent blocks"
    names = [p.get("name") for p in ps]
    if not all(isinstance(n, str) and n.strip() for n in names) or len(set(names)) != len(names):
        return f"every parent needs a unique name, got {names}"
    for p in ps:
        pr = p.get("priority", 0)
        if isinstance(pr, bool) or not isinstance(pr, int):
            return f"parent {p['name']!r}: priority must be an integer (lower goes first), got {pr!r}"
    if len(ps) > 1:
        no_algo = [p["name"] for p in ps if not p.get("algo")]
        if no_algo:
            return f"with two or more parents every parent sends its own slices (algo); without one: {no_algo}"
        rules = [p["algo"].get("child_rules", "parent") for p in ps]
        if len(set(rules)) > 1:
            return f"every parent's children follow one rule: child_rules must be alike, got {rules}"
    return None


HEDGE_VENUES_NOT_WIRED = ("strategy.hedge_venues refused at start: a hedge-only third venue is not wired into the session yet (books and book gate, latency, margin and risk, the start-up account, fee, "
                          "tier and clock checks, restart reconciliation, breaker and flatten, private streams, the adapter factory) and owner decision 7 (who closes the OKX position) is open")


class TradingSession:
    def __init__(
        self,
        cfg: AppConfig,
        *,
        execution_mode: ExecutionMode = ExecutionMode.INTERNAL_SIMULATION,
        live_data: bool = False,
        adapters: dict[str, VenueExecutionAdapter] | None = None,
        latency_model: LatencyModel | None = None,
        books: dict[tuple[str, str], OrderBook] | None = None,
        plan_store: ParentPlanStore | None = None,
        clock_ns: Callable[[], int] | None = None,
        wall_ns: Callable[[], int] = time.perf_counter_ns,
        strategies: list[Any] | None = None,
        dispatch_policy: DispatchPolicy = DispatchPolicy.DETERMINISTIC_SEQUENTIAL,
        maker_venues: tuple[str, ...] = (),
        hedge_policy=None,
        resync_silence_ns: int | None = None,
        resync_delay_ns: int | None = None,
        resync_source: Callable[[str, str, int], MarketEvent | None] | None = None,
        gate_on_every_event: bool = False,
        book_gate_rule: str = "every_venue",
        markout_horizons_s: tuple[float, ...] | None = None,
        markout_resolve: str = "touch_change",
        intent_journal: bool = False,
        breaker_config: CircuitBreakerConfig | None = None,
        risk_gate_mode: str = "off",
        gate_limits: GateLimits | None = None,
        layer_risk_mode: str = "count",
        layer_route_mode: str = "count",
        execution_config: Any = None,
        amend_guard: dict | None = None,
        session_limits: dict | None = None,
        clock_measurement: ClockMeasurement | None = None,
        feed_health: dict | None = None,
        dislocation: dict | None = None,
    ) -> None:
        execution_mode = ExecutionMode(execution_mode)
        if getattr(cfg, "hedge_venues", ()):
            raise ValueError(HEDGE_VENUES_NOT_WIRED + f" (strategy.hedge_venues: {list(cfg.hedge_venues)})")
        n_venue = n_venue_start_problems(tuple(getattr(cfg, "venues", ())), route_map=None, book_gate_rule=book_gate_rule, strategies_given=strategies is not None)
        if n_venue:                                                            # step 0 (owner 2 Dec), lifted in step 8 (queue item 7, owner 3 Dec) for a session with the N-venue rules; never fires with two venues
            raise ValueError(PHASE2_NOT_COMPLETE + f" (strategy.venues: {list(cfg.venues)}; missing: {'; '.join(n_venue)})")
        assert_execution_mode(
            execution_mode, live_data=live_data, adapters=adapters, venues=cfg.venues
        )
        if execution_mode == ExecutionMode.VENUE_TESTNET and not str(cfg.origin).startswith("profile:"):
            # Owner 11 Nov: real orders start only from a profile, the route that applies the safe-config checks (config.raw_config_from_profile). A plain config/*.json is for replay and paper.
            raise ValueError(f"{execution_mode.value} sends real orders and needs a config built from a profile (config.raw_config_from_profile); this config's origin is {cfg.origin!r}")
        if execution_mode == ExecutionMode.VENUE_TESTNET:
            # Owner 21 Nov (single-candidate order, item 3): every session that sends orders passes here, so the lifecycle rule lives here once: the CANDIDATE profile only.
            from .config import order_sending_lifecycle_problem
            problem = order_sending_lifecycle_problem(str(cfg.origin)[len("profile:"):])
            if problem:
                raise ValueError(f"{execution_mode.value} refused: {problem}")
        self.cfg = cfg
        self.execution_mode = execution_mode
        self._route_map: dict[str, str] = {}          # K3B phase 2 step 5 (three or more venues, execution.routing.hedge_venue_of): maker venue -> hedge venue; empty = today
        self._route_map_waived = False                # coordinator 4 Dec: dynamic_role / split in a TEST-lifecycle profile: the map is each decision's fallback pair, ROUTE_NOT_MAPPED is counted, not refused
        self.route_not_mapped = 0
        self.maker_venues = tuple(maker_venues)      # Phase D: under FILL_TRIGGERED the maker leg rests on the first of these venues that the opportunity trades on (the profile's arb.maker_venues)
        # Replay book policy (Phase D, owner 8 Nov): see `_schedule_resync`. None = off (live and every existing caller: the book stays invalid until the venue's own next snapshot).
        if (resync_delay_ns is None) != (resync_source is None):
            raise ValueError("a resync delay and a resync source go together")
        self.resync_delay_ns = resync_delay_ns
        # Owner 9 Nov (D7d): the live service evaluates the book gate on EVERY book event, before the session sees it. With this on, a replay does the same: `on_event` applies the book and evaluates the gate first, so the gate is not skipped when the event is
        # time-integrity-blocked and its feed-control, kill-switch and margin events are stamped as live stamps them. Off = every existing caller, byte for byte.
        self.gate_on_every_event = gate_on_every_event
        if book_gate_rule not in ("every_venue", "valid_pair"):
            raise ValueError(f"book_gate_rule must be every_venue or valid_pair, got {book_gate_rule!r}")
        self.book_gate_rule = book_gate_rule                 # K3B phase 2 step 7 (owner 2 Dec, OFF): valid_pair hides an invalid book while two are valid
        # Forward price markouts per fill (owner 9 Nov, ported from the backtester's `markout_by_venue_role`): the core's own `MarkoutTracker`, fed by the ledger's trade fills and resolved on market-data time. Off (None) for every caller
        # that does not pass horizons: the session replay passes the profile's `markout_horizons_s`. It reads the books and the ledger; it changes no decision.
        self.markouts = None
        self._markout_horizons_s = markout_horizons_s
        if markout_resolve not in ("touch_change", "exact"):
            raise ValueError(f"markout_resolve must be touch_change or exact, got {markout_resolve!r}")
        self._markout_resolve = markout_resolve                  # W12 item 5 (OFF = touch_change): "exact" = the driver resolves before each event, at the horizons
        self._intent_journal = intent_journal           # E0 step (a) (owner 10 Nov): journal the OMS's orders as execution-layer intents; observation only, read by nothing
        self.intent_observer = None
        self._markout_touch: dict[str, tuple] = {}
        self.resync_silence_ns = resync_silence_ns           # a venue silent this long (any message) is treated as a dropped feed: resubscribe after the same delay (Q-G2: the 5 s is a resubscribe trigger, not a blocking gate)
        self.resync_unavailable = 0
        self.resync_source = resync_source
        self._resync_due: dict[tuple[str, str], tuple[int, int, str]] = {}      # (venue, instrument) -> (due ns, invalid since ns, reason)
        self.resync_log: list[dict[str, Any]] = []
        self.live_data = live_data
        self.clock_ns = clock_ns
        self.wall_ns = wall_ns
        self.ledger = Ledger()
        # Opening balances are economic events (not dict lookups), booked
        # before the OMS can rebuild recovered fills, so as-of balances and
        # the equity reconciliation are reproducible from events alone.
        quote_opening = cfg.inventory_policy.initial_quote_by_venue or cfg.initial_capital_by_venue
        opening_rows = []
        for venue in cfg.venues:
            spec = cfg.instruments.get(venue, cfg.instrument_id)
            opening_rows.append((venue, spec.quote, quote_opening.get(venue, Decimal("0"))))
            if is_perpetual(spec.product_type):
                continue  # no pre-funded contract positions
            opening_rows.append((
                venue, spec.base, cfg.inventory_policy.initial_base_by_venue.get(venue, Decimal("0")),
            ))
        for opening_event in opening_balance_events(opening_rows):
            self.ledger.economics.apply(opening_event)
        # First valid mid per book: the opening marks for equity reconciliation.
        self.opening_marks: dict[tuple[str, str], Decimal] = {}
        self.risk = RiskEngine(
            cfg.risk_limits, cfg.account_risk_snapshots, inventory=cfg.inventory_policy
        )
        self.alignment_policy = CrossVenueEligibilityPolicy(
            cfg.venues, cfg.instrument_id, cfg.max_book_age_ns
        )
        self.latency_model = (
            latency_model if latency_model is not None
            else latency_model_from_config(cfg.latency, cfg.venues)
        )
        # Testnet orders already experience real network latency; the model
        # must not delay them a second time.
        router_latency = (
            None if execution_mode == ExecutionMode.VENUE_TESTNET
            else self.latency_model
        )
        self.measured_latency = LatencyModel(source="measured")
        self.router = StrategyDirectedRouter(
            cfg.instruments, adapters=adapters, latency_model=router_latency
        )
        # Each route carries only what its venue and adapter support (REF05).
        from .capabilities import configure_route
        from .execution import VenueRouteStatus

        for venue in cfg.venues:
            configure_route(
                self.router.route_status.setdefault(venue, VenueRouteStatus()), venue,
                cfg.instruments.get(venue, cfg.instrument_id).product_type,
                testnet=execution_mode == ExecutionMode.VENUE_TESTNET,
            )
        # Scoped venue rate limits with capacity kept for cancels (EMS02).
        rate_settings = {"enabled": True, **(cfg.rate_limits or {})}
        if rate_settings["enabled"]:
            from .capabilities import scoped_rate_limiter

            self.router.scoped_limits = scoped_rate_limiter(
                {venue: cfg.instruments.get(venue, cfg.instrument_id).product_type for venue in cfg.venues},
                quote_share=float(rate_settings.get("quote_share", 0.8)),
                quote_min_free=int(rate_settings.get("quote_min_free", 2)),
                poll_share=float(rate_settings.get("poll_share", min(0.5, float(rate_settings.get("quote_share", 0.8))))),
                poll_min_free=int(rate_settings.get("poll_min_free", max(4, int(rate_settings.get("quote_min_free", 2))))),
            )
        # Financing engines and their journal come before the OMS: on a restart
        # the OMS re-reserves risk for open plans, and a sell leg financed by a
        # borrow needs the loan (journal) and the borrow line (engine) to exist.
        self.funding = funding_engine(cfg, self.ledger)
        self.borrow = borrow_engine(cfg, self.ledger, self._borrow_forced_close)
        self.risk.borrow = self.borrow
        self.transfers = self._transfer_engine(cfg)
        if self.transfers.configured:
            self.risk.unavailable_provider = self.transfers.in_transit_out
            self.risk.rebalancing = self.transfers.rebalance_enabled
        self.financing_journal: FinancingJournal | None = None
        if plan_store is not None:
            # Journal fills (buy-ins, liquidations) need the same asset mapping
            # the OMS installs, before the OMS exists.
            self.ledger.asset_resolver = lambda venue, instrument_id: instrument_assets(
                cfg.instruments, venue, instrument_id
            )
            self.financing_journal = FinancingJournal(plan_store)
            self.financing_journal.replay(self.ledger)
            for engine in (self.funding, self.borrow):
                engine.journal = self.financing_journal
                engine.restore(self.ledger.economics.events)
            self.transfers.restore(self.ledger.economics.events)
        # Fills rebuilt from the plan store are history, not new fills: the
        # engines must not open loans or rebook settlements for them again.
        listeners, self.ledger.trade_fill_listeners = self.ledger.trade_fill_listeners, []
        try:
            self.oms = OMS(
                cfg.instruments, self.risk, self.ledger,
                eligibility_policy=self.alignment_policy, router=self.router,
                residual_policy=cfg.residual_policy, plan_store=plan_store,
                order_timeout_policy=cfg.order_timeout_policy, dispatch_policy=dispatch_policy, hedge_policy=hedge_policy,
            )
            self.risk.alert_context = self.alert_context            # owner 12 Nov: a kill-switch activation carries the alert fields
        finally:
            # Keep what the OMS registered (reservation consumption) after the
            # engines' listeners, which were held back during the rebuild.
            registered = [l for l in self.ledger.trade_fill_listeners if l not in listeners]
            self.ledger.trade_fill_listeners = listeners + registered
        if self.oms.split_on:
            self._check_split_venues(cfg)
        if layer_risk_mode not in ("count", "enforce"):
            raise ValueError("layer_risk_mode must be count or enforce")
        if layer_risk_mode == "enforce" and not self._intent_journal:
            raise ValueError("layer_risk_mode='enforce' needs the execution layer (intent_journal=True): refusing to run without the gate")
        self.layer_risk_mode = layer_risk_mode
        self.quotes_skipped_rate_limit = 0
        self.quotes_withdrawn = 0
        if layer_route_mode not in ("count", "enforce"):
            raise ValueError("layer_route_mode must be count or enforce")
        if layer_route_mode == "enforce" and not self._intent_journal:
            raise ValueError("layer_route_mode='enforce' needs the execution layer (intent_journal=True): refusing to run without it")
        self.layer_route_mode = layer_route_mode
        if self._intent_journal:
            from .ems.config import ExecutionConfig
            from .ems.layer import ExecutionLayer, IntentObserver

            # the layer's config is the profile's own `execution:` block when the caller has it (the manifest then reports what the run used); the gate mode stays the session's layer_risk_mode.
            # The layer only observes: nothing the OMS decides reads it back, so this changes the report and the layer's own counters, never an order.
            layer_cfg = dataclass_replace(execution_config, risk_reservation=layer_risk_mode) if execution_config is not None else ExecutionConfig(risk_reservation=layer_risk_mode)
            self.intent_observer = IntentObserver(ExecutionLayer(
                layer_cfg, instrument=cfg.instrument_id,
                dispatch_mode="fill_triggered" if self.oms.dispatch_policy == DispatchPolicy.FILL_TRIGGERED else "simultaneous",
                **({"oms_prices_dynamic_cap": True} if self.oms.hedge_policy.dynamic_cap_table is not None else {}),      # C1: this OMS prices cap dynamic from its fitted table
                **({"oms_runs_schedule": True} if self.oms.hedge_policy.schedule != "fast" else {}),                    # 9B: this OMS runs the hedge schedule
                **({"oms_runs_split": True} if self.oms.split_on else {})))                                                # D4: this OMS runs the split hedge
            self.oms.observer = self.intent_observer
            self.oms.route_mode = layer_route_mode
            hv = (layer_cfg.routing or {}).get("hedge_venue_of")
            if hv:                                                          # K3B phase 2 step 5 (owner 2 Dec, OFF when absent)
                mapping = {str(k).upper(): str(v).upper() for k, v in hv.items()}
                if not (set(mapping) | set(mapping.values())) <= set(cfg.venues) or not set(mapping) <= set(self.maker_venues):
                    raise ValueError(f"execution.routing.hedge_venue_of must map maker venues {list(self.maker_venues)} to venues of the session {list(cfg.venues)}, got {mapping}")
                if len(cfg.venues) == 2:
                    if not self.maker_venues or mapping != {self.maker_venues[0]: next(v for v in cfg.venues if v != self.maker_venues[0])}:
                        raise ValueError("execution.routing.hedge_venue_of must agree with the fixed pair with two venues (the first maker venue rests, the other venue hedges)")
                else:
                    self._route_map = mapping
                    self.intent_observer.layer.set_routing_map(mapping)
                    if layer_cfg.routing_mode == "shadow":                  # client proof step 3 (3 Dec): shadow route records with three or more venues (each decision's pair from the map)
                        self.intent_observer.layer.set_route_inputs_provider(self.route_inputs)
                    if layer_cfg.routing_mode in ("dynamic_role", "split"):  # coordinator 4 Dec (owner "run it and show the results"): the waiver is for TEST-lifecycle profiles only (replay-only, never sends orders)
                        from .config import TEST, profile_lifecycle
                        origin = str(getattr(cfg, "origin", ""))
                        self._route_map_waived = profile_lifecycle(origin[len("profile:"):] if origin.startswith("profile:") else None) == TEST
                        self.intent_observer.layer.route_map_waived = self._route_map_waived
            if len(self.maker_venues) >= 1 and len(cfg.venues) == 2 and self.maker_venues[0] in cfg.venues:          # E0 step (d): fixed assignment, the first maker venue rests and the other venue hedges
                self.intent_observer.layer.set_routing(self.maker_venues[0], next(v for v in cfg.venues if v != self.maker_venues[0]))
                if layer_cfg.routing_mode == "shadow":
                    self.intent_observer.layer.set_route_inputs_provider(self.route_inputs)      # Phase 3 B4: shadow route records read this session's own state (one rule for replay, paper and live)
            if self.oms.residual_policy.hedge_records_after_send:       # 31 Dec (OFF): a hedge's route record is written after its hand-over
                self.intent_observer.layer.after_send = lambda name, ts_ns, write: self.oms._after_send.append((name, ts_ns, write))
                self.intent_observer.layer._route_rooms_fn = lambda now_ns: {v: bool(self.oms.router.quote_has_room(v, cfg.instrument_id, now_ns)) for v in cfg.venues}
            self.intent_observer.layer.set_risk(self._layer_limits, self._base_by_venue)       # E0 step (c): the layer's reservation gate reads the session's own limits and positions (one rule, not a second mapping)
        # Build instructions of 7 Dec, Step 7 (execution.hedge.plan_choice, execution.hedge.ioc_policy; both off in every profile). enforce is for TEST profiles only (they may never send
        # orders): any other profile is refused here, at start. With the plan chooser on, the OMS reads this session's hedge-role checks of each venue (7c: the risk checks decide which
        # venues a plan may use) through the same route inputs the route record uses.
        hp = self.oms.hedge_policy
        if "enforce" in (getattr(hp, "plan_choice", "off"), getattr(hp, "ioc_policy", "off"), getattr(hp, "adaptive_schedule", "off")):     # 11 Dec: the hedge-leg controller too
            from .config import TEST, profile_lifecycle
            origin = str(getattr(cfg, "origin", ""))
            if profile_lifecycle(origin[len("profile:"):] if origin.startswith("profile:") else None) != TEST:
                raise ValueError("execution.hedge.plan_choice / ioc_policy / adaptive_schedule enforce is allowed in a TEST profile only (build instructions of 7 Dec, Step 7e; 11 Dec); use shadow")
        if getattr(hp, "adaptive_schedule", "off") == "enforce":          # G8c (Block G, 11 Dec): the eta0 basis venue must be the venue every hedge walks (dt and side: ems/config, OMS)
            rm = getattr(self, "_route_map", None) or {}
            hvs = sorted(set(rm.values())) if rm else sorted(v for v in cfg.venues if not self.maker_venues or v != self.maker_venues[0])
            bv = str(((hp.adaptive_settings or {}).get("eta0_basis") or {}).get("venue", "")).upper()
            if not hvs or any(str(v).upper() != bv for v in hvs):
                raise ValueError(f"execution.hedge.adaptive_schedule enforce refused: eta0_basis venue {bv or 'not stated'} is not the hedge venue(s) {hvs} (Block G, 11 Dec: G8c); use shadow")
        if getattr(hp, "plan_choice", "off") != "off":
            from .ems.venue_selector import eligible
            self.oms.hedge_venue_reasons = lambda side, qty, now_ns: (lambda got: {s.venue: list(eligible(s, not_evaluable_passes=tuple(got["not_evaluable_passes"]))[1])
                                                                                    for s in got["states"] if s.role == "hedge"})(self.route_inputs(role="hedge", side=side, qty=qty, now_ns=now_ns))
        # SOR AND DESK ORDER (owner 5 Dec) part 2: one desk PARENT order (profile sor.parent). Every package is an increment of it (IntentObserver._parent_refusal); its fills roll up into the parent;
        # the purpose goes on every request (rate tier); one residual ledger per parent (ResidualPolicy.parent_*). It opens once `lookback_s` of public prints has been seen: the volume forecast to
        # expiry is that printed rate times `duration_s` (ASSUMED), and the start check takes `participation` (5%) of it. At expiry the resting increments are cancelled (their fills are hedged by the
        # fill-triggered path, as always) and the remainder is reported (PARENT_EXPIRED). Absent (every profile): nothing here runs.
        self._sor_parent_cfg = dict((getattr(cfg, "sor", None) or {}).get("parent") or {})
        self._sor_parent_state = ""                    # "" (off) | waiting | open | declined | expired
        self._sor_volume, self._sor_first_ns, self._sor_parent_id = 0.0, None, ""
        self._sor_amended, self._sor_profile = False, None      # Step 1g (7 Dec): sor.parent.amend applied once; the VWAP profile loaded from sor.parent.algo.profile_sessions (days, prints)
        self._sor_prints: deque = deque()              # Step 1a (sor.parent.child_caps): (ns, quantity) of the prints inside the printed-volume window
        self._sor_algo: dict | None = None             # owner 5 Dec part 7 fix: sor.parent.algo with its maker and hedge venue (None = no algo)
        self._sor_slice_k, self._sor_expiring_since, self._sor_last_send_ns, self._sor_sends = 0, None, 0, 0
        self._sor_breaker_held: dict | None = None     # owner 8 Dec (sor.parent.breaker_hold): the open hold (since, first / last slice, slices held); None = no hold
        self.parent_slices_held_by_breaker = 0          # owner 8 Dec: slice times a PAUSED or TRIPPED breaker held (sor.parent.breaker_hold)
        self.parent_slices_held_new_risk = 0            # 8 Dec gaps, batch 5: slice times another new-risk stop held (sor.parent.new_risk_hold)
        # Optimal-execution note of 8 Dec, S1 (sor.parent.algo.adaptive, absent = off): the 30 s volatility tracker of the hedge mid and the net gap, the slice interval, the last kappa inputs
        # (change band) and, under enforce, the quantity the adaptive path has asked for so far. None / 0 when off.
        self._sor_adaptive_vol, self._sor_adaptive_dt, self._sor_adaptive_prev, self._sor_adaptive_due = None, 0.0, None, None
        self._sor_room_out = False                     # owner 5 Dec ("Fix only, no rerun"): the venue-cap room clipped the slice to nothing and that was recorded once (cleared when the room is back)
        self._sor_below_min: tuple | None = None       # user 6 Dec (record-only): (slice, shortfall) last written as SHORTFALL_BELOW_MINIMUM (once per slice and amount; still evaluated each time)
        self._dispatch_stop = ""                       # why the last _dispatch call returned no plan ("" = it returned one); read only by the parent slice's record
        if not isinstance((getattr(cfg, "sor", None) or {}).get("self_cross_preference", False), bool):
            raise ValueError("sor.self_cross_preference must be true or false (owner 5 Dec D9: prefer a price that does not cross our own resting quote; absent = false)")
        strategy_parents = (getattr(cfg, "sor", None) or {}).get("strategy_parents", False)     # Step 13a (owner 7 Dec "parents should come from strategies"; absent = false)
        if not isinstance(strategy_parents, bool):
            raise ValueError("sor.strategy_parents must be true or false (Step 13a: the layer admits a parent that names a strategy_id; absent = false)")
        if strategy_parents and self.intent_observer is None:
            raise ValueError("sor.strategy_parents needs the execution layer (intent_journal)")
        if self.intent_observer is not None:
            self.intent_observer.layer.strategy_parents = strategy_parents
        sor_cfg = dict(getattr(cfg, "sor", None) or {})
        bad = sor_parents_problem(sor_cfg)                                     # Step 13a (owner 10 Dec): several parents; absent = sor.parent, one parent, as before
        if bad:
            raise ValueError(f"sor.parents: {bad}")
        self._sor_runs: list[SorParentRun] | None = None
        if sor_cfg.get("parents"):
            if self.intent_observer is None:
                raise ValueError("sor.parents needs the execution layer (intent_journal) and fill-triggered dispatch (each maker fill hedged at once)")
            runs = []
            for i, block in enumerate(sor_cfg["parents"]):
                run = SorParentRun(name=block["name"], priority=int(block.get("priority", 0)), index=i)
                SorParentRun().load_into(self)                                  # this parent's fields start from the session's defaults
                self._sor_parent_cfg = {k: v for k, v in block.items() if k != "name"}
                self.oms.parent_child_lifetime_ns = None
                TradingSession._sor_parent_setup(self, cfg)
                run.save_from(self)
                run.lifetime_ns = self.oms.parent_child_lifetime_ns
                runs.append(run)
            lives = {r.lifetime_ns for r in runs}
            if len(lives) > 1:
                raise ValueError(f"sor.parents: every parent's children keep one resting life (child_max_age_s, default one slice interval); got {sorted(lives, key=str)} ns")
            self.oms.parent_child_lifetime_ns = lives.pop()
            self._sor_runs = sorted(runs, key=SorParentRun.order_key)
            TradingSession._sor_load_front(self)
        elif self._sor_parent_cfg:
            TradingSession._sor_parent_setup(self, cfg)
        bad = sor_resume_problem(sor_cfg, self.oms.plan_store)                  # 2.4 fix 1 (owner 10 Dec: "Resume the parent"; absent = off): a restarted process resumes each saved parent
        if bad:
            raise ValueError(f"sor.resume_after_restart: {bad}")
        self._sor_resume = bool(sor_cfg.get("resume_after_restart", False))
        self._sor_resume_pending, self._sor_persisted = self._sor_resume, {}       # pending: the first step after the restart check reads the saved rows; parent name -> the saved (state, amended, id)
        n_venue = n_venue_start_problems(tuple(cfg.venues), route_map=self._route_map, book_gate_rule=book_gate_rule, strategies_given=strategies is not None, maker_venues=self.maker_venues)
        if n_venue:                                                            # step 8: the route map is known only once the execution layer is built
            raise ValueError(PHASE2_NOT_COMPLETE + f" (strategy.venues: {list(cfg.venues)}; missing: {'; '.join(n_venue)})")
        # S0 quote repricing in the session runtime (owner 14 Nov): ONE controller per resting quote, on every book update after the quote-validity withdrawals. The RULE is the layer's pure decide_reprice
        # (ems/tactics/passive.py), the TARGET is the strategy's requote_target, the TRANSPORT is oms.request_amend. Off (execution.primary.reprice "none", the default): nothing is built or called.
        from .ems.tactics.passive import RepriceConfig
        self._reprice_cfg = RepriceConfig.parse(((execution_config.primary if execution_config is not None else {}) or {}).get("reprice"))
        self._reprice_states: dict[str, Any] = {}                    # plan (parent) id -> RepriceState: one quote, its start time kept across amends
        self._reprice_pending: dict[str, tuple[str, str]] = {}       # plan id -> (the order id the request was made on, "AMEND" | "CANCEL")
        self.reprice_counters: dict[str, int] = {}
        self.feed_gap_hook = None                                   # depth quality (owner 14 Nov): called (venue, now_s) when a venue's core book counts a new sequence gap; whoever owns the VenueStates sets it. None: nothing happens
        self._seen_gaps: dict[tuple, int] = {}
        if self._reprice_cfg.enabled:
            self.oms.amend_enabled = True
        # Owner 16 Nov (real-order amend guard): a session that sends real orders (testnet, mainnet, paper with sends) does not amend until the profile records case2i_passed AND testnet_amend_drill_passed;
        # until then every reprice is a cancel and a fresh quote through all the gates (amend_first false), counted and labelled. Replays and paper without sends are not restricted. Withdrawal is not restricted.
        self.amend_guard_state: dict[str, Any] | None = None
        self._apply_amend_guard(amend_guard, execution_mode)
        self._init_limits(session_limits, live_data, clock_measurement)
        if (getattr(cfg, "sor", None) or {}).get("margin") and not (session_limits or {}).get("margin_warning"):
            raise ValueError("sor.margin runs inside the margin-warning step: it needs session_limits.margin_warning (its stop, resume and hysteresis)")
        self.account_facts: dict[str, dict] | None = None      # Step 1b (7 Dec, sor.route_checks): venue -> the start-up account verification row a paper or testnet session hands in; None in a replay
        self._margin_last = None                    # Step 1b: the margin report of the last evaluation, kept only with sor.route_checks (route_inputs reads each venue's free margin from it)
        self.account_tier_readers = None            # SOR part 4: the account readers a paper or testnet session hands in (the parent re-reads the leverage brackets through them); None in a replay
        self.ledger.journal = self.oms.financing_journal = self.financing_journal
        if self.financing_journal is not None:              # 31 Dec (order F17c): from here on a failed write waits in memory
            self.financing_journal.on_failure = self.oms.financing_failed
            self.financing_journal.trying = lambda: "financing_journal_failed" not in self.oms.file_holds
        # Margin is evaluated during the session, not only at the end (ECO04):
        # on market-data time every ``evaluate_interval_ms`` and after any fill
        # on a margin venue; only where margin applies, so spot runs are unchanged.
        self.margin_config: MarginConfig = cfg.margin or MarginConfig()
        self.risk.margin_config = self.margin_config if self.margin_config.configured else None
        self.margin_venues = {
            venue for venue in cfg.venues
            if venue in self.margin_config.venues
            or is_perpetual(cfg.instruments.get(venue, cfg.instrument_id).product_type)
            or self.risk._account(venue).margin_enabled
        }
        self._margin_due_ns: int | None = None
        self._margin_dirty = False

        self.liquidation = LiquidationEngine(
            self.ledger, self.margin_config,
            adapter_for=self._venue_adapter, on_liquidation=self._liquidation_stop,
        )
        if self.margin_venues:
            self.ledger.trade_fill_listeners.append(self._margin_fill)
            self.liquidation.restore(self.ledger)
        if self._markout_horizons_s:
            from .simulation.latency_model import MarkoutTracker

            self.markouts = MarkoutTracker(tuple(self._markout_horizons_s))
            self.ledger.trade_fill_listeners.append(self._markout_fill)
        settings = cfg.strategies or {}
        if strategies is None:
            strategies = []
            if len(set(cfg.venues)) < 2:                     # 2i item 7: a one-venue session (strategy.single_venue) runs only the strategies it is given; the default cross-venue strategies need two venues
                raise ValueError("a single-venue session has no default strategy: pass the strategies (a quote-book strategy) explicitly")
            if settings.get("cross_venue_arb", {}).get("enabled", True):
                strategies.append(CrossVenueSpreadStrategy(
                    cfg.strategy_id, cfg.instrument_id, cfg.venues, cfg.quantity,
                    cfg.entry_bps, cfg.max_book_age_ns, cfg.min_net_edge_bps,
                    cfg.instruments, self.alignment_policy,
                ))
            mean_reversion = settings.get("mean_reversion", {})
            if mean_reversion.get("enabled", False):
                strategies.append(CrossVenueMeanReversionStrategy(
                    MeanReversionConfig.from_config(mean_reversion),
                    cfg.instrument_id, cfg.venues, cfg.instruments,
                    self.alignment_policy,
                ))
        self.strategies = list(strategies)
        for strategy in self.strategies:                                    # F05 (d): the margin_limit close trigger reads the A4 margin stop (only a strategy with that trigger asks)
            inner = getattr(strategy, "strategy", None)
            if inner is not None and "margin_limit" in tuple(getattr(getattr(inner, "config", None), "close_triggers", ()) or ()):
                inner.margin_limit_active = lambda: bool(getattr(self, "_margin_warn_active", False))
        self.strategy = self.strategies[0] if self.strategies else None
        self.books = books if books is not None else {
            (venue, cfg.instrument_id): cfg.book_sanity.new_book(venue, cfg.instrument_id)
            for venue in cfg.venues
        }
        self.book_gate = BookIntegrityGate(
            cfg.max_book_age_ns, self.oms.cancel_open_orders,
            venue_control_callback=self.oms.apply_feed_control,
            **({"min_valid_books": 2} if self.book_gate_rule == "valid_pair" else {}),
        )
        self.time_monitor = TimeIntegrityMonitor(cfg.time_policy, cfg.venues)
        self._init_feed_health(feed_health)
        self._init_dislocation(dislocation)
        self.private_stream = None              # owner 23 Nov: the venues' private order streams (private_stream.py), attached only by a real-order session; None everywhere else (nothing changes)
        self.stage_timer = StageTimer()
        self.timestamp_sink: Callable[[dict[str, Any]], None] | None = None
        self.events_processed = 0
        self.opportunities = 0
        self.last_event_ts_ns = 0
        self.last_seen_ts_by_venue: dict[str, int] = {}
        self.opportunities_by_strategy: dict[str, int] = {}
        self._tracked_plans: dict[str, Any] = {}
        self._quote_book: dict[str, dict[str, Any]] = {}        # CR-MQ part 3: quote id -> {strategy, parent_id, kind, venue, side, qty, acked, closed, cancel_requested}; empty unless a strategy has `quote_book = True`
        self._quote_open: dict[str, dict[str, Any]] = {}        # 2i item 6: the subset of _quote_book not closed yet, in the same order
        self._quote_by_parent: dict[str, str] = {}
        self._quote_pos = 0                                       # cursor into the ledger events for the fill callbacks
        self.quote_book_counters: dict[str, int] = {}
        self.flattening = False
        # Track A item 1 (owner 11 Nov): the circuit breaker (pause versus trip, flatten on trip, manual reset) and the pre-send risk gate on the session. Both OFF by default: with breaker_config None and
        # risk_gate_mode "off" nothing below runs and every result is as before. The rules are the pure modules circuit_breaker.py, ems/risk.py (plan_flatten_on_trip) and ems/risk_gate.py.
        if risk_gate_mode not in ("off", "count", "enforce"):
            raise ValueError("risk_gate_mode must be off, count or enforce")
        if breaker_config is not None and len(cfg.venues) < 2:                 # K3B phase 2 step 3 (owner 2 Dec): one monitor per venue; fewer than two venues refused
            raise ValueError("the circuit breaker needs at least two venues")
        self.breaker: CircuitBreaker | None = CircuitBreaker(breaker_config, tuple(cfg.venues)) if breaker_config is not None else None
        holds = [r.parent_cfg.get("breaker_hold", False) for r in self._sor_runs] if self._sor_runs else [(self._sor_parent_cfg or {}).get("breaker_hold", False)]   # Step 13a: every parent
        if any(not isinstance(hold, bool) or (hold and self.breaker is None) for hold in holds):
            raise ValueError("sor.parent.breaker_hold must be true or false, and true needs the session's circuit breaker (a PAUSED or TRIPPED breaker holds the parent's new-risk slices); absent = off")
        ops = dict(getattr(cfg, "operations", None) or {})                    # 8 Dec gaps, batch 5 (EMS #8 and #4 / #9): record only, absent = off
        for key in ("session_states", "order_verdict_record", "hedge_path_timing", "hedge_contention_record"):
            if not isinstance(ops.get(key, False), bool):
                raise ValueError(f"operations.{key} must be true or false; absent = off")
        self._session_state: str | None = "STARTING" if ops.get("session_states") else None
        self._session_state_why, self.session_state_transitions = "a venue's book is not valid yet", 0
        self._order_verdicts = bool(ops.get("order_verdict_record"))
        if ops.get("hedge_path_timing"):                     # 8 Dec gaps, batch 6 (Step 13c): the stage hedge_fill_to_submit_ns in the wall-clock stages; record only, absent = off
            self.oms.stage_hook = lambda stage, ns: self.stage_timer.add(stage, ns)     # read at each call: a harness may replace the timer after start (step13c/run_burst_timing.py)
        self.feed_lag_provider: Callable[[str], dict[str, Any]] | None = None         # the paper session sets it to the live feed's book_feed_lag; a replay has no live queue (None)
        self._last_request: dict[str, Any] | None = None
        if ops.get("hedge_contention_record"):               # concurrency order of 12 Dec, C1: record only, absent = off. Rows go to timestamp_sink (paper_timestamps.jsonl), totals to the stage timer
            self.oms.contention_hook = self._note_hedge_contention
        self._contention_record = bool(ops.get("hedge_contention_record"))
        self.loop_block_hook: Callable[[int], None] | None = None                        # C2: the paper session sets it to the live feed's note_loop_block, so a lag read after a request is not read low
        self.wire_request_hook()
        self.order_verdicts: dict[str, int] = {}
        rh = (getattr(cfg, "sor", None) or {}).get("route_health")                # 8 Dec gaps, batch 6 (EMS #1 health inputs): absent = off (the checks and records as before)
        self._route_health = None
        if rh is not None:
            num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
            if not isinstance(rh, dict) or set(rh) - {"ack_ms_max", "reject_rate_max", "window", "min_answers", "label"} or not num(rh.get("ack_ms_max")) or rh["ack_ms_max"] <= 0 \
                    or not num(rh.get("reject_rate_max")) or not 0 <= rh["reject_rate_max"] <= 1 or not isinstance(rh.get("window", 200), int) or isinstance(rh.get("window", 200), bool) \
                    or rh.get("window", 200) < 1 or not isinstance(rh.get("min_answers", 20), int) or isinstance(rh.get("min_answers", 20), bool) or rh.get("min_answers", 20) < 1:
                raise ValueError("sor.route_health: {ack_ms_max > 0, reject_rate_max in [0, 1], window (answers, default 200), min_answers (default 20), label}; absent = off")
            self._route_health = {"window": 200, "min_answers": 20, **rh}
            self.oms.venue_health, self.oms._venue_health_window = {}, int(self._route_health["window"])
        if any(not isinstance(c.get("new_risk_hold", False), bool) for c in ([r.parent_cfg for r in self._sor_runs] if self._sor_runs else [self._sor_parent_cfg or {}])):     # 8 Dec gaps, batch 5 (EMS #5): absent = off
            raise ValueError("sor.parent.new_risk_hold must be true or false (true: every stop that blocks a new quote, _quote_new_risk_block, also holds a new-risk parent's slices); absent = off")
        self.risk_gate_mode = risk_gate_mode
        self.hedge_gate_would_refuse: dict[str, int] = {}
        if risk_gate_mode != "off":
            self.oms.hedge_gate = self._hedge_gate_observe
        self.gate_limits = gate_limits
        self.gate_counts: dict[str, int] = {}
        self.breaker_alarms: list[dict[str, Any]] = []
        if self.breaker is not None and self.oms.plan_store is not None and self.oms.residual_policy.persist_stops:
            self._restore_breaker()                                            # P10 fix 3 (owner 3 Dec, OFF): a trip saved before a restart comes back TRIPPED
            self.ledger.extra_event_listeners.append(self._save_breaker_state)
        self._breaker_pos = 0
        self._breaker_seeded = False
        self._breaker_state_logged = "OK"
        self._breaker_chains: set[str] = set()
        self._breaker_parents: dict[str, str] = {}      # owner 3 Dec (count_per_maker_order): parent -> the outcome already counted for it
        self._breaker_unknown: dict[str, int] = {}
        self._breaker_trip_handled = False
        self._breaker_attempt = 0
        self._breaker_last_attempt_ns = 0
        self._breaker_alarmed: set[str] = set()
        self._breaker_unavailable_streak = 0
        self._breaker_backoff_ns = 1_000_000_000          # owner 13 Nov: a flatten retry because a venue is unavailable waits 1 s, doubling to 30 s (reset by any other outcome)
        self._breaker_dust: dict[str, Any] | None = None  # the flatten remainder below the venue's minimum (owner 13 Nov): recorded once, never retried, the trip stays latched until a manual reset
        self.breaker_dust_events: list[dict[str, Any]] = []
        self.breaker_flatten_counters: dict[str, int] = {"dust_recorded": 0, "unavailable_retries": 0}
        self.signals_blocked_by_breaker = 0
        self._last_good_marks: dict[tuple[str, str], tuple[int, Decimal]] = {}
        self.margin_price_paused = False                  # a missing margin price pauses new risk (margin.missing_price_action 'pause'); resumes when the price is back
        self.signals_blocked_by_margin_price = 0
        self.signals_blocked_by_limits = 0
        # RECORDER I/O THREAD (owner 4 Dec; switch recorder_io_thread, OFF): the live session sets this to the recorder's soft bound (writer lag over 500 ms). While it returns True no NEW
        # quote goes out, at the same two gates as the feed-health hold; hedges, unwinds and cancels never pass these gates. None (replay, and every session without the switch): no check.
        self.recorder_lag_hold: Callable[[], bool] | None = None
        self.signals_blocked_by_recorder_lag = 0
        self.exchange_marks: dict[tuple[str, str], tuple[int, Decimal]] = {}       # (venue, instrument) -> (receive ts, mark price) from the derivatives stream, or the replay's labelled MARK_FROM_MID
        # 15 Oct item 3: the price-band reference for validate_order, set only when an instrument carries a band (none today): the venue's own mark when one has arrived, else the
        # mid of a VALID book; None otherwise (the check is then counted not evaluable, never guessed).
        if any(i.price_band_up_ratio is not None or i.price_band_down_ratio is not None for i in cfg.instruments._items.values()):
            cfg.instruments.band_reference = self._band_reference

    def _now(self, event: MarketEvent, now_ns: int | None) -> int:
        if now_ns is not None:
            return now_ns
        if self.clock_ns is not None:
            return int(self.clock_ns())
        return event.receive_ts_ns

    @_one_save_per_message("market")
    def on_event(
        self, event: MarketEvent, *, now_ns: int | None = None,
        apply_book: bool = True, gate_allowed: bool | None = None,
    ) -> Opportunity | None:
        wall_start = self.wall_ns()
        now = self._now(event, now_ns)
        if self.gate_on_every_event and gate_allowed is None and event.event_type in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA):
            # As the live service does: apply the book, evaluate the gate, then hand the event to the session (the gate is not skipped by the early returns below).
            if apply_book:
                self.books[(event.venue, event.instrument_id)].apply(event)
                apply_book = False
            gate_allowed = self.book_gate.allow(tuple(self.books[(venue, self.cfg.instrument_id)] for venue in self.cfg.venues), now)
        if self.resync_delay_ns is not None:
            self._resync_due_books(now)
        self.events_processed += 1
        self.last_event_ts_ns = max(self.last_event_ts_ns, now)
        self.last_seen_ts_by_venue[event.venue] = event.receive_ts_ns
        if self.breaker is not None and event.venue in self.breaker.connectivity:
            self.breaker.connectivity[event.venue].record_heartbeat(event.receive_ts_ns / 1e9)       # any message from a venue proves its gateway reachable
        assessment = self.time_monitor.observe(event, now_ns=now)
        if self.feed_health is not None:
            self._feed_health_observe(event.venue, event.instrument_id, "book" if event.event_type in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA) else event.event_type.value.lower(),
                                      event.receive_ts_ns, now, assessment.latency_ns - (self.time_monitor.clock_offset_estimate_ns or 0))
        if assessment.blocking:
            self.ledger.record(
                "TIME_INTEGRITY_BLOCK", event.receive_ts_ns,
                event_id=event.event_id, flags=assessment.flags,
            )
            # A timestamp anomaly blocks *decisions* on this event, not the
            # sequenced book data: live, the feed service applies every delta
            # before the session sees it. Skipping the delta here would open a
            # sequence gap that keeps the replay book invalid until the venue's
            # next snapshot (minutes on Bybit), so replay must apply it too.
            if apply_book and event.event_type in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA):
                self.books[(event.venue, event.instrument_id)].apply(event)
            self._schedule_resync(now)
            if getattr(self, "dislocation", None) is not None and event.event_type in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA):
                self._dislocation_after_book(event, assessment.flags)          # W6: a blocked event still moved the book
            return None
        if event.event_type not in (EventType.BOOK_SNAPSHOT, EventType.BOOK_DELTA):
            return None
        feed_latency = assessment.latency_ns - (
            self.time_monitor.clock_offset_estimate_ns or 0
        )
        if feed_latency >= 0:
            self.measured_latency.observe(event.venue, "market_data", feed_latency)
        self.oms.advance_time(now, self.books)
        if apply_book:
            self.books[(event.venue, event.instrument_id)].apply(event)
        self._schedule_resync(now)                      # also when the caller applied the book itself (apply_book=False)
        if getattr(self, "dislocation", None) is not None:
            self._dislocation_after_book(event, assessment.flags)              # W6: notify-only, reads the books and health, decides nothing
        if self.feed_gap_hook is not None:
            gaps = self.books[(event.venue, event.instrument_id)].stats.gaps
            if gaps > self._seen_gaps.get((event.venue, event.instrument_id), 0):
                self._seen_gaps[(event.venue, event.instrument_id)] = gaps
                self.feed_gap_hook(event.venue, now / 1e9)
        self.oms.on_book_update(event.venue, event.instrument_id, now)
        if self.markouts is not None and getattr(self, "_markout_resolve", "touch_change") == "touch_change":                    # the backtester's trigger: resolve when THIS venue's touch changed (not on every update), so both read the same mid at the same moments
            mb = self.books[(event.venue, event.instrument_id)]
            touch = (mb.best_bid, mb.best_ask) if mb.bids and mb.asks else None
            if touch is not None and touch != self._markout_touch.get(event.venue):
                self._markout_touch[event.venue] = touch
                self.resolve_markouts(now)
        book_key = (event.venue, event.instrument_id)
        if book_key not in self.opening_marks:
            book = self.books.get(book_key)
            if book is not None and book.state.value == "VALID" and book.bids and book.asks:
                self.opening_marks[book_key] = (book.best_bid + book.best_ask) / Decimal("2")
        if self.funding.configured:
            book = self.books.get(book_key)
            mid = (
                (book.best_bid + book.best_ask) / Decimal("2")
                if book is not None and book.state.value == "VALID" and book.bids and book.asks
                else None
            )
            self.funding.observe(event.venue, event.instrument_id, now, mid)
            self.funding.settle_until(now)
        book = self.books.get(book_key)
        if book is not None and book.state.value == "VALID" and book.bids and book.asks:
            self.borrow.observe(
                event.venue, event.instrument_id, now,
                (book.best_bid + book.best_ask) / Decimal("2"), book.best_ask,
            )
        else:
            self.borrow.observe(event.venue, event.instrument_id, now, None)
        if self.borrow.configured:
            self.borrow.process(now)
            self.borrow.settle_until(now)
        if self.transfers.configured:
            self.transfers.process(now)
        if self.margin_venues:
            self.oms.retry_flatten(event.venue, now)
            if (event.venue, event.instrument_id) in self.liquidation.active:
                # A new book update: keep liquidating the residual until flat.
                result = self.liquidation.liquidate(
                    event.venue, event.instrument_id, self.books.get(book_key), now,
                    reason="continuing liquidation of the residual",
                )
                if result is not None:
                    self._margin_dirty = True
                    self._flatten_surviving_leg(result, now)
            self._evaluate_margin(now)
        self._notify_closed_plans()
        self._pump_quote_callbacks(now)
        self._breaker_step(now)
        if self._sor_parent_state in ("waiting", "open", "expiring"):
            self._sor_step(now)
        if self._limits is not None:
            self._limits_step(now)
        if self._session_state is not None:
            self._session_state_step(now)
        if gate_allowed is None:
            required = tuple(
                self.books[(venue, self.cfg.instrument_id)] for venue in self.cfg.venues
            )
            gate_allowed = self.book_gate.allow(required, now)
        if not gate_allowed:
            return None
        if getattr(self, "book_gate_rule", "every_venue") == "valid_pair":
            for strategy in self.strategies:              # step 7: the strategy reads only the visible books and withdraws a quote whose hedge venue is hidden
                if hasattr(strategy, "hidden_venues"):
                    strategy.hidden_venues = self._hidden_venues
            if getattr(self, "oms", None) is not None:
                self.oms.hidden_venues = self._hidden_venues       # the OMS's eligibility re-check sees the same books as the strategy
        wall_strategy = self.wall_ns()
        self.stage_timer.add("feed_to_strategy_ns", wall_strategy - wall_start)
        if self._own_lag_hedge == "withdraw_quotes":
            self._withdraw_for_own_lag(now)         # 12 Dec C2 (feed_health.actions.own_lag, OFF): first, the rules below would price the quote on a book that is behind
        self._withdraw_invalid_quotes(now)          # quote validity (default off: a strategy without `quotes_to_withdraw`, or with it switched off, returns nothing)
        self._reprice_quotes(now)                   # S0 (default off): only for a quote validity did not just withdraw
        last: Opportunity | None = None
        for strategy in self.strategies:
            if getattr(strategy, "quote_book", False) is True:       # CR-MQ part 3: a market-making strategy is asked for its quote actions here, after the timers, the book and the gate; an arb strategy never reaches this branch
                self._run_quote_strategy(strategy, now)
                continue
            if self.flattening and not hasattr(strategy, "force_exit"):
                continue
            if self.breaker is not None and not self.breaker.allow_signal(now / 1e9, self._net_abs()) and not hasattr(strategy, "force_exit"):
                self.signals_blocked_by_breaker += 1           # PAUSED or TRIPPED: no new risk (a force_exit strategy still closes)
                continue
            if self.margin_price_paused and not hasattr(strategy, "force_exit"):
                self.signals_blocked_by_margin_price += 1       # no price for the margin check: no new risk until it is back
                continue
            dust_gate = getattr(self.oms, "dust_bound", None) is not None and not hasattr(strategy, "force_exit")
            if dust_gate and not getattr(self.oms, "dust_aggregate", False):
                self.oms.dust_bound_stats["signals_blocked"] += 1     # F06 (owner 20 Nov): the aggregate dust bound is reached: no new risk; hedges, unwinds and closing quotes continue
                continue
            if self.feed_health is not None and not hasattr(strategy, "force_exit") and self._feed_health_blocks(now):
                continue                                           # W1 action (off unless the profile turns it on): no new quotes while a feed is at or above the configured level
            if self.recorder_lag_hold is not None and not hasattr(strategy, "force_exit") and self.recorder_lag_hold():
                self.signals_blocked_by_recorder_lag += 1         # the recorder's I/O thread is past its soft bound: no new quotes until it catches up
                continue
            if self._limits is not None and not hasattr(strategy, "force_exit") and self._new_quote_stop(now) is not None:
                self.signals_blocked_by_limits += 1             # owner 16 Nov (A3, A4): the clock gate or a margin WARNING: no new quotes; hedges and cancels continue
                continue
            started = self.wall_ns()
            opportunity = strategy.evaluate(self.books, now)
            decided = self.wall_ns()
            self.stage_timer.add("strategy_eval_ns", decided - started)
            if dust_gate:                                          # Phase 2 F06 (aggregate): only a quote whose hedge reduces the carried dust goes out while the notional bound is active
                agg = self.oms.dust_agg_stats
                agg["loop_passes_while_active"] += 1
                if opportunity is not None:
                    if self._dust_reducing(opportunity):
                        agg["dust_reducing_allowed"] += 1
                    else:
                        agg["opportunities_blocked"] += 1
                        continue
            if opportunity is None:
                continue
            self._dispatch(strategy, opportunity, now, decided, event)
            last = opportunity
        return last

    # Book states that only a new snapshot can leave. PRICE_ANOMALY and STALE end by themselves (the next sane update); SYNCING before the first snapshot is the start-up wait.
    _NEEDS_SNAPSHOT = (BookState.GAP_DETECTED, BookState.CHECKSUM_FAILED, BookState.INVALID_DATA)

    def _schedule_resync(self, now: int) -> None:
        """The one replay rule for a book that went invalid with no snapshot in the data to repair it: trading stays suspended (the book gate blocks on the invalid book) and, after
        `resync_delay_ns` (ASSUMED: the live feed's reconnect backoff plus a snapshot round trip), the venue is resubscribed and a fresh snapshot of the exchange state is applied. The
        snapshot comes from `resync_source(venue, instrument_id, now_ns)`, which the replay feed answers from the data's own state at `now` (no later information); None = nothing to
        resync from, the wait is repeated. A snapshot of the data itself that arrives first ends the wait. Nothing waits for a snapshot the data does not have."""
        if self.resync_delay_ns is None:
            return
        for venue in self.cfg.venues:
            key = (venue, self.cfg.instrument_id)
            book = self.books[key]
            silent = (self.resync_silence_ns is not None and book.last_receive_ts_ns is not None and now - book.last_receive_ts_ns >= self.resync_silence_ns)
            if book.state in self._NEEDS_SNAPSHOT or silent:
                if key not in self._resync_due:
                    self._resync_due[key] = (now + self.resync_delay_ns, now, f"{book.state.value}:{book.invalid_reason}" if book.state in self._NEEDS_SNAPSHOT else f"FEED_SILENT:{(now - book.last_receive_ts_ns) / 1e9:.1f}s")
            elif key in self._resync_due and book.state == BookState.VALID:
                due, since, reason = self._resync_due.pop(key)
                self.resync_log.append({"venue": venue, "invalid_since_ns": since, "resync_at_ns": now, "wait_ns": now - since, "reason": reason, "by": "DATA_SNAPSHOT", "state_after": book.state.value})

    def note_venue_message(self, venue: str, ts_ns: int) -> None:
        """A message of any kind from a venue (a trade print, a heartbeat) proves its feed alive: its books' age is measured from it (Q-G1)."""
        for (v, _), book in self.books.items():
            if v == venue:
                book.note_venue_message(ts_ns)
        if self.breaker is not None and venue in self.breaker.connectivity:
            self.breaker.connectivity[venue].record_heartbeat(ts_ns / 1e9)

    def resync_if_due(self, now_ns: int) -> None:
        """For a caller that applies books itself: resync any book whose wait is over BEFORE applying the next event (`on_event` does the same at its start)."""
        if self.resync_delay_ns is not None:
            self._resync_due_books(now_ns)

    def _resync_due_books(self, now: int) -> None:
        for key, (due, since, reason) in list(self._resync_due.items()):
            if now < due:
                continue
            venue, instrument_id = key
            snapshot = self.resync_source(venue, instrument_id, now)
            if snapshot is None:
                self._resync_due[key] = (now + self.resync_delay_ns, since, reason)
                self.resync_unavailable += 1
                if self.resync_unavailable <= 50:                      # a long outage repeats every delay: the first 50 are logged, all are counted
                    self.resync_log.append({"venue": venue, "invalid_since_ns": since, "resync_at_ns": now, "wait_ns": now - since, "reason": reason, "by": "UNAVAILABLE", "state_after": self.books[key].state.value})
                continue
            book = self.books[key]
            del self._resync_due[key]
            book.start_resync("replay_resubscribe")
            book.apply(snapshot)
            self.resync_log.append({"venue": venue, "invalid_since_ns": since, "resync_at_ns": now, "wait_ns": now - since, "reason": reason, "by": "RESYNC_SOURCE_ASSUMED_DELAY", "state_after": book.state.value})

    def _hidden_venues(self) -> tuple[str, ...]:
        """Step 7 (book_gate_rule valid_pair): the venues whose book is not valid now, hidden from the strategy. Always empty under every_venue (today: an invalid book suspends instead)."""
        if getattr(self, "book_gate_rule", "every_venue") != "valid_pair":
            return ()
        return tuple(v for v in self.cfg.venues if not (lambda b: b is not None and b.state == BookState.VALID and bool(b.bids) and bool(b.asks))(self.books.get((v, self.cfg.instrument_id))))

    def book_policy_report(self, now_ns: int) -> dict[str, Any]:
        """For the run manifest: the book policy, every resync, and the suspended seconds per UTC day and cause (any reason the book gate blocked, start-up included)."""
        by_day = self.book_gate.suspended_seconds_by_day(now_ns)
        return {
            "invalid_book_policy": "RESUBSCRIBE_AFTER_ASSUMED_DELAY" if self.resync_delay_ns is not None else "WAIT_FOR_DATA_SNAPSHOT",
            "resync_delay_s": None if self.resync_delay_ns is None else self.resync_delay_ns / 1e9,
            "resync_delay_label": "ASSUMED" if self.resync_delay_ns is not None else None,
            "resyncs": list(self.resync_log),
            "resync_unavailable_count": self.resync_unavailable,
            "resyncs_by_source": {by: sum(1 for r in self.resync_log if r["by"] == by) for by in sorted({r["by"] for r in self.resync_log})},
            "suspension_intervals_ns": [list(w) for w in self.book_gate.open_intervals(now_ns)],
            "suspended_seconds_by_day": by_day,
            "suspended_seconds_total_by_day": {day: round(sum(causes.values()), 9) for day, causes in by_day.items()},     # a cause that changes mid-suspension splits it across keys: the total is the number to quote
            **({"book_gate_rule": "valid_pair", "hidden_seconds_by_day": self.book_gate.hidden_seconds_by_day(now_ns)} if getattr(self, "book_gate_rule", "every_venue") == "valid_pair" else {}),     # step 7: only when the switch is on
        }

    @_one_save_per_message("market")
    def on_trade(self, trade: TradeEvent, *, now_ns: int | None = None) -> int:
        """Phase D (D2): a public trade print reaches the venue simulator (queue fills come from trades, never from a book update). It does not feed the book gate, the time monitor or the strategy; a venue adapter without an ``on_trade`` hook ignores it. Applies even when the last book event was blocked on its timestamps: the venue matches whatever our clock says."""
        self.note_venue_message(trade.venue, trade.receive_ts_ns)          # a print proves the feed alive (age is measured from the last message of any kind)
        now = trade.receive_ts_ns if now_ns is None else now_ns
        if self.clock_ns is not None and now_ns is None:
            now = int(self.clock_ns())
        if self.feed_health is not None:
            self.feed_health_trade(trade, now)
        if self._sor_parent_state:
            self.sor_note_trade(trade, now)
        self.oms.advance_time(now, self.books)
        produced = self.oms.on_trade(trade.venue, trade, now)
        if produced:
            self.last_event_ts_ns = max(self.last_event_ts_ns, now)
            self._notify_closed_plans()
            self._pump_quote_callbacks(now)
        return produced

    def _dispatch(
        self, strategy: Any, opportunity: Opportunity, now: int,
        wall_decision: int, event: MarketEvent | None = None, primary_ioc_cap: Decimal | None = None, rest_venue: str | None = None, one_leg_side: Side | None = None,
    ):
        plan = self._dispatch_checked(strategy, opportunity, now, wall_decision, event, primary_ioc_cap, rest_venue, one_leg_side)
        if self._order_verdicts:
            self._order_verdict(opportunity, plan, now)
        return plan

    def _plan_refusal(self, plan: Any) -> str:
        """The stop that refused a package: the _dispatch stop when no plan came back, the OMS / layer rejection reason of a REJECTED plan, else "" (owner 5 Dec; one place since 8 Dec)."""
        if plan is None:
            return self._dispatch_stop
        return "oms:" + next((t["reason"] for t in reversed(plan.transitions) if t["state"] == "REJECTED"), "") if plan.terminal_outcome == "REJECTED" else ""

    def _order_verdict(self, opportunity: Opportunity, plan: Any, now: int) -> None:
        """8 Dec gaps, batch 5 (Implementation Plan EMS #4 and #9; operations.order_verdict_record, absent = off): ONE verdict row per package the session decided (ORDER_VERDICT): ALLOW or
        REFUSE with the stop that refused it (a session stop of _dispatch, or the OMS / layer rejection of its plan), and the identity of every venue book the decision read: sequence, last event id,
        exchange and receive times, its age, its state; the worst feed-health state and the expected arrival (the drawn strategy + risk latency, when the replay draws one). Record only."""
        refused = TradingSession._plan_refusal(self, plan)
        verdict = "REFUSE" if refused else "ALLOW"
        self.order_verdicts[verdict] = self.order_verdicts.get(verdict, 0) + 1
        books = {}
        for v in sorted({opportunity.buy_venue, opportunity.sell_venue}):
            b = self.books.get((v, opportunity.instrument_id))
            if b is not None:
                rcv = getattr(b, "last_receive_ts_ns", None)
                books[v] = {"sequence": getattr(b, "sequence", None), "event_id": getattr(b, "last_event_id", None), "exchange_ts_ns": getattr(b, "last_exchange_ts_ns", None),
                            "receive_ts_ns": rcv, "age_ms": round((now - rcv) / 1e6, 3) if rcv is not None else None, "state": getattr(getattr(b, "state", None), "value", None)}
        arrival = getattr(self, "_last_dispatch_ts", None)
        self.ledger.record("ORDER_VERDICT", now, opportunity_id=opportunity.opportunity_id, strategy_id=opportunity.strategy_id, verdict=verdict, stop=refused,
                           plan_state=plan.state.value if plan is not None else "", books=books,
                           feed_health=self.feed_health.worst()[0] if self.feed_health is not None else None,
                           expected_arrival_ms=round((arrival - now) / 1e6, 3) if arrival is not None else None)

    def _dispatch_checked(
        self, strategy: Any, opportunity: Opportunity, now: int,
        wall_decision: int, event: MarketEvent | None = None, primary_ioc_cap: Decimal | None = None, rest_venue: str | None = None, one_leg_side: Side | None = None,
    ):
        """`one_leg_side` (11 Dec, sor.parent.one_leg; None = every other call, unchanged): a one-leg parent's child on `opportunity.buy_venue` (= sell_venue): the risk gate reads this side,
        the route map is not asked (there is no pair), and the OMS sends it on its one-leg path (no hedge)."""
        self.opportunities += 1
        strategy_id = opportunity.strategy_id
        self.opportunities_by_strategy[strategy_id] = (
            self.opportunities_by_strategy.get(strategy_id, 0) + 1
        )
        decision_ts = self.clock_ns() if self.clock_ns is not None else now
        self.ledger.record("OPPORTUNITY", now, opportunity=asdict(opportunity))
        dispatch_ts = None
        if (
            self.execution_mode == ExecutionMode.INTERNAL_SIMULATION
            and self.latency_model is not None
        ):
            dispatch_ts = (
                now
                + self.latency_model.draw(opportunity.buy_venue, "strategy")
                + self.latency_model.draw(opportunity.buy_venue, "risk")
            )
        maker_venue = None
        self._last_dispatch_ts = dispatch_ts             # 8 Dec gaps, batch 5: the expected arrival, read only by the ORDER_VERDICT row
        self._dispatch_stop = ""                         # owner 5 Dec ("Fix only, no rerun"): each None return below names its stop here (read by the parent slice's record only)
        if self.oms.dispatch_policy == DispatchPolicy.FILL_TRIGGERED and self._dynamic_role:
            maker_venue = self._dynamic_route(strategy, opportunity, now)        # Phase 3 D3 (owner 25 Nov): the strategy's priced roles, checked; None = no route now (on record)
            if maker_venue is None:
                return None                              # _dynamic_route named the stop
            if self._route_not_mapped(opportunity, maker_venue, now):
                self._dispatch_stop = "route_not_mapped"
                return None
        elif self.oms.dispatch_policy == DispatchPolicy.FILL_TRIGGERED:
            maker_venue = rest_venue if rest_venue in (opportunity.buy_venue, opportunity.sell_venue) else next((v for v in self.maker_venues if v in (opportunity.buy_venue, opportunity.sell_venue)), None)   # rest_venue: the parent router's pick (owner 6 Dec R)
            if maker_venue is None:
                raise ValueError(f"FILL_TRIGGERED needs a maker venue: none of maker_venues {self.maker_venues} is a venue of the opportunity ({opportunity.buy_venue}, {opportunity.sell_venue})")
            if one_leg_side is None and self._route_not_mapped(opportunity, maker_venue, now):
                self._dispatch_stop = "route_not_mapped"
                return None
        if self.risk_gate_mode != "off" and not self._risk_gate_allows(opportunity, maker_venue, now, **({"side": one_leg_side.value.lower()} if one_leg_side is not None else {})):
            return None                                  # _risk_gate_allows named the stop
        if maker_venue is not None and not self.oms.router.quote_has_room(maker_venue, opportunity.instrument_id, now):
            self.quotes_skipped_rate_limit += 1          # owner 12 Nov (the 2f finding): the quote share of the rate-limit window is used up: this quote is SKIPPED (no plan, nothing queued, nothing retried); hedges, unwinds, flattens and cancels keep the whole window
            if self.quotes_skipped_rate_limit <= 200:
                self.ledger.record("QUOTE_SKIPPED_RATE_LIMIT", now, opportunity_id=opportunity.opportunity_id, venue=maker_venue)
            self._dispatch_stop = "quote_rate_limit"
            return None
        if maker_venue is not None and not self._order_rate_ok(maker_venue, now, "quote"):
            self._dispatch_stop = "order_rate"
            return None                                  # owner 16 Nov (A1): the per-venue order rate is used up: this quote is SKIPPED (counted, never queued); hedges, unwinds, flattens and cancels never pass this test
        journal = self.oms.journal_hold(now, closing=opportunity.opportunity_id in (getattr(strategy, "close_pair_ids", None) or ()))
        if journal is not None:
            self._dispatch_stop = journal
            return None                                  # 18 Dec: the order journal can't be written, so nothing could be sent: no plan is made (OMS._new_risk_hold holds every other caller)
        if self.private_stream is not None and self._private_stream_blocks((opportunity.buy_venue, opportunity.sell_venue), now, opportunity.opportunity_id):
            self._dispatch_stop = "private_stream"
            return None                                  # owner 23 Nov: a venue's private stream is down or its gap is open: no new package (both legs' venues must be heard)
        close_ids = getattr(strategy, "close_pair_ids", None)
        plan = (self.oms.execute(opportunity, self.books, dispatch_ts_ns=dispatch_ts, maker_venue=maker_venue, close_pair=True)
                if close_ids and opportunity.opportunity_id in close_ids and maker_venue is not None          # Order 3 B: a closing quote: reduce-only quote and hedge (every other call is the unchanged one)
                else self.oms.execute(opportunity, self.books, dispatch_ts_ns=dispatch_ts, maker_venue=maker_venue,
                                      **({"primary_ioc_cap": primary_ioc_cap} if primary_ioc_cap is not None else {}),
                                      **({"quote_side": one_leg_side, "one_leg": True} if one_leg_side is not None else {})))      # 11 Dec: a one-leg parent's child      # D4 (owner 5 Dec): only a SOR slice behind schedule passes a cap
        if hasattr(strategy, "on_plan_closed"):
            self._tracked_plans[plan.parent_id] = strategy
        wall_routed = self.wall_ns()
        self.stage_timer.add("route_decision_ns", wall_routed - wall_decision)
        route_ts = self.clock_ns() if self.clock_ns is not None else (dispatch_ts or now)
        receive_ts = event.receive_ts_ns if event is not None else now
        if self.live_data:
            self.measured_latency.observe(
                opportunity.buy_venue, "strategy", max(0, decision_ts - receive_ts)
            )
            self.measured_latency.observe(
                opportunity.buy_venue, "risk", max(0, route_ts - decision_ts)
            )
        if self.timestamp_sink is not None:
            self.timestamp_sink({
                "record_type": "DECISION",
                "execution_mode": self.execution_mode.value,
                "strategy_id": strategy_id,
                "event_id": event.event_id if event is not None else None,
                "venue": event.venue if event is not None else opportunity.buy_venue,
                "exchange_ts_ns": event.exchange_ts_ns if event is not None else None,
                "receive_ts_ns": receive_ts,
                "decision_ts_ns": decision_ts,
                "route_decision_ts_ns": route_ts,
                "opportunity_id": opportunity.opportunity_id,
                "parent_id": plan.parent_id,
                "plan_state": plan.state.value,
                "buy_venue": opportunity.buy_venue,
                "sell_venue": opportunity.sell_venue,
                "quantity": str(opportunity.quantity),
                "expected_net_edge_bps": str(opportunity.estimated_net_edge_bps),
            })
        self._notify_closed_plans()
        return plan

    # -- the market-making quote interface (owner 13 Nov, CR-MQ part 3) ---------------------------------------------------------------------------------------------------------------------------------
    def _quote_count(self, name: str) -> None:
        self.quote_book_counters[name] = self.quote_book_counters.get(name, 0) + 1

    def _quote_cb(self, rec: dict[str, Any], name: str, *args: Any) -> None:
        fn = getattr(rec["strategy"], name, None)
        if fn is not None:
            fn(*args)

    def _dust_reducing(self, opportunity: Opportunity) -> bool:
        """Phase 2 F06 (aggregate): the hedge of this opportunity's maker fill (maker = the first of maker_venues it trades on; it buys there, so the hedge SELLS, and the other way round) reduces the
        carried dust of a direction at the bound. No maker venue (both legs taker): not a dust-reducing quote."""
        maker = next((v for v in self.maker_venues if v in (opportunity.buy_venue, opportunity.sell_venue)), None)
        if maker is None:
            return False
        return self.oms.dust_reduces(opportunity.instrument_id, Side.SELL if maker == opportunity.buy_venue else Side.BUY)

    SESSION_STATES = ("STARTING", "RUNNING", "NEW_RISK_BLOCKED", "FLATTENING", "KILLED")

    def _session_state_step(self, now: int) -> None:
        """8 Dec gaps, batch 5 (Implementation Plan EMS #8; operations.session_states, absent = off): one named session state, recorded as a SESSION_STATE row (from, to, why) at each change.
        Read only: it reads the flags the stops already keep (kill switch, flattening, breaker state, missing margin price, dust bound, margin warning, feed health, private stream) and calls none of
        the stop functions, which count. STARTING lasts until every venue's book is VALID and two-sided; NEW_RISK_BLOCKED names every stop that holds new risk (hedges, unwinds and cancels go on)."""
        risk = self.oms.risk
        if getattr(risk, "kill_switch", False):
            st, why = "KILLED", str(getattr(risk, "kill_switch_reason", "") or "")
        elif self.flattening:
            st, why = "FLATTENING", ""
        elif self._session_state == "STARTING" and not all((b := self.books.get((v, self.cfg.instrument_id))) is not None and b.bids and b.asks and b.state.value == "VALID"
                                                           for v in self.cfg.venues):
            st, why = "STARTING", "a venue's book is not valid yet"
        else:
            stops = []
            if self.breaker is not None and self.breaker.state() != "OK":
                stops.append("breaker_" + self.breaker.state().lower())
            if self.margin_price_paused:
                stops.append("margin_price_missing")
            if getattr(self.oms, "dust_bound", None) is not None:
                stops.append("dust_bound")
            if getattr(self, "_margin_warn_active", False):
                stops.append("margin_warning")
            if self.feed_health is not None and self.feed_health.worst()[0] == "UNSAFE":
                stops.append("feed_unsafe")
            if self.private_stream is not None and any(self.private_stream.blocks_new_risk(v) for v in self.private_stream.venues):
                stops.append("private_stream")
            if self.oms.journal_hold(now) is not None:
                stops.append(self.oms.journal_hold(now))
            st, why = ("NEW_RISK_BLOCKED", ",".join(stops)) if stops else ("RUNNING", "")
        if (st, why) != (self._session_state, self._session_state_why):
            self.ledger.record("SESSION_STATE", now, previous=self._session_state, state=st, why=why)
            self._session_state, self._session_state_why = st, why
            self.session_state_transitions += 1

    def _quote_new_risk_block(self, now: int) -> str | None:
        """Why a NEW quote may not go out now (the stops an arb strategy honours): flattening, a paused or tripped breaker, a missing margin price. Cancels, amends and exits are never blocked by these."""
        if self.flattening:
            return "flattening"
        if self.breaker is not None and not self.breaker.allow_signal(now / 1e9, self._net_abs()):
            return "breaker"
        if self.margin_price_paused:
            return "margin_price_missing"
        if getattr(self.oms, "dust_bound", None) is not None:
            return "dust_bound"
        if self.feed_health is not None and self._feed_health_blocks(now):
            return "feed_health"
        if self.recorder_lag_hold is not None and self.recorder_lag_hold():
            self.signals_blocked_by_recorder_lag += 1
            return "recorder_lag"
        if self.oms.journal_hold(now) is not None:
            return self.oms.journal_hold(now)
        if self.private_stream is not None and self._private_stream_blocks(self.private_stream.venues, now):
            return "private_stream"
        return self._new_quote_stop(now)

    def _run_quote_strategy(self, strategy: Any, now: int) -> None:
        actions = strategy.quotes(self.books, now) or ()
        blocked = self._quote_new_risk_block(now)
        for action in actions:
            self._apply_quote_action(strategy, action, now, blocked)
        self._pump_quote_callbacks(now)

    def _quote_head_order(self, plan: Any) -> Any:
        """The live order of a quote's amend lineage (the quote itself, or its newest replacement)."""
        live = [o for o in plan.children if o.state in LIVE_ORDER_STATES and o.state != OrderState.CREATED]
        return live[-1] if live else None

    def _apply_quote_action(self, strategy: Any, action: Any, now: int, blocked: str | None) -> None:
        instrument_id = self.cfg.instrument_id
        if isinstance(action, (PlaceQuote, ExitInventory)):
            qid = action.quote_id
            if qid in self._quote_book:
                self._quote_count("duplicate_quote_id_ignored")
                return
            rec = {"strategy": strategy, "parent_id": None, "kind": "exit" if isinstance(action, ExitInventory) else "quote", "venue": action.venue, "side": action.side.lower(),
                   "qty": action.qty, "acked": False, "closed": False, "cancel_requested": False}
            self._quote_book[qid] = rec
            self._quote_open[qid] = rec                            # 2i item 6: the pump reads the quotes still open only (insertion order, as the book)
            is_quote = isinstance(action, PlaceQuote)
            reason = None
            if is_quote and blocked is not None:
                reason = f"blocked:{blocked}"
            elif is_quote and self._limits is not None and not self._order_rate_ok(action.venue, now, "quote"):
                reason = "order_rate_skipped"                      # owner 16 Nov (A1): skipped, never queued
            elif is_quote and not self.oms.router.quote_has_room(action.venue, instrument_id, now):
                reason = "rate_limit_skipped"                      # the quote share of the window is used up: skipped, never queued (an exit is risk reducing and is never refused by the limiter)
                self.quotes_skipped_rate_limit += 1
                if self.quotes_skipped_rate_limit <= 200:
                    self.ledger.record("QUOTE_SKIPPED_RATE_LIMIT", now, opportunity_id=qid, venue=action.venue)
            if reason is not None:
                self._quote_count(reason.split(":")[0])
                rec["acked"] = rec["closed"] = True
                self._quote_cb(rec, "on_quote_ack", qid, False, reason, now)
                self._quote_cb(rec, "on_quote_closed", qid, reason, now)
                return
            side = Side.BUY if action.side.lower() == "buy" else Side.SELL
            if is_quote:
                plan = self.oms.execute_quote(quote_id=qid, strategy_id=getattr(strategy, "strategy_id", "mm"), instrument_id=instrument_id, venue=action.venue, side=side, price=Decimal(action.price),
                                              quantity=Decimal(action.qty), books=self.books, observed_ts_ns=now)
            else:
                plan = self.oms.execute_exit(exit_id=qid, strategy_id=getattr(strategy, "strategy_id", "mm"), instrument_id=instrument_id, venue=action.venue, side=side, cap_price=Decimal(action.cap_price),
                                             quantity=Decimal(action.qty), books=self.books, observed_ts_ns=now)
            rec["parent_id"] = plan.parent_id
            self._quote_by_parent[plan.parent_id] = qid
            self._quote_count("exits_sent" if not is_quote else "quotes_sent")
            return
        rec = self._quote_book.get(action.quote_id)
        if rec is None or rec["closed"]:
            self._quote_cb(rec or {"strategy": strategy}, "on_quote_closed", action.quote_id, "amend_refused:unknown_or_closed_quote" if isinstance(action, AmendQuote) else "cancel_refused:unknown_or_closed_quote", now)
            self._quote_count("action_on_unknown_quote")
            return
        plan = self.oms.plans.get(rec["parent_id"])
        head = None if plan is None else self._quote_head_order(plan)
        if isinstance(action, AmendQuote):
            if head is None:
                self._quote_cb(rec, "on_quote_closed", action.quote_id, "amend_refused:no_live_order", now)
                return
            if action.qty is not None and Decimal(action.qty) != rec["qty"]:
                self._quote_cb(rec, "on_quote_amend_refused", action.quote_id, "quantity_change_not_supported", now)
                self._quote_count("amend_refused")
                return
            if self._limits is not None and not self._order_rate_ok(head.venue, now, "amend"):
                self._quote_count("amend_refused")
                self._quote_cb(rec, "on_quote_amend_refused", action.quote_id, "order_rate_skipped", now)
                return
            result = self.oms.request_amend(head.order_id, Decimal(action.price), now, reason="strategy amend")
            if result.startswith("REFUSED"):
                self._quote_count("amend_refused")
                self._quote_cb(rec, "on_quote_amend_refused", action.quote_id, result.removeprefix("REFUSED:"), now)
            else:
                self._quote_count("amends_sent" if result == "REQUESTED" else "amend_fallback_cancel")
                rec["cancel_requested"] = rec["cancel_requested"] or result == "FALLBACK_CANCEL"
        elif isinstance(action, CancelQuote):
            if head is not None:
                rec["cancel_requested"] = True
                self.oms.urgent_cancel(head.order_id, now, "strategy cancel")
                self._quote_count("cancels_sent")

    def _quote_closed_reason(self, rec: dict[str, Any], plan: Any) -> str:
        outcome = plan.terminal_outcome
        if plan.children and plan.children[0].state == OrderState.CREATED:
            return "rejected:" + next((t["reason"] for t in plan.transitions if t["state"] == "REJECTED" and t["reason"]), "not sent")
        if outcome == "QUOTE_FILLED":
            return "filled"
        rejected = next((o for o in plan.children if o.state == OrderState.REJECTED and not o.replaces_order_id), None)
        filled = any(o.filled_quantity > 0 for o in plan.children)
        if rejected is not None and not filled:
            return "rejected:" + (rejected.reject_reason or "rejected by the venue")
        if rec["kind"] == "exit":
            return "ioc_partial_fill" if filled else "ioc_not_filled"
        if filled:
            return "cancelled_after_partial_fill"
        return "cancelled" if rec["cancel_requested"] else "ended_unfilled"

    def _pump_quote_callbacks(self, now: int) -> None:
        """Acks, fills and closings of the strategy's quotes, once each, in that order: fills come from the ledger's FILL events (already de-duplicated by the OMS reducer, so a repeated report or the old order's
        late fill during an amend is one callback), mapped to the quote id through the plan (an amend's replacement order belongs to the same plan)."""
        if not self._quote_book:
            return
        events = self.ledger.events
        while self._quote_pos < len(events):
            e = events[self._quote_pos]
            self._quote_pos += 1
            if e["event_type"] == "AMEND_CONFIRMED":                 # 2i item 7 (owner 17 Nov; MM C5): the venue confirmed the amend: the quote rests at the new price (a strategy without the method is not called)
                qid = self._quote_by_parent.get(e.get("parent_id"))
                rec = self._quote_book.get(qid) if qid is not None else None
                if rec is not None:
                    self._quote_cb(rec, "on_quote_amended", qid, Decimal(str(e["new_price"])), int(e["ts_ns"]))
                continue
            if e["event_type"] != "FILL":
                continue
            qid = self._quote_by_parent.get(e.get("parent_id"))
            rec = self._quote_book.get(qid) if qid is not None else None
            if rec is None:
                continue
            if not rec["acked"]:
                rec["acked"] = True
                self._quote_cb(rec, "on_quote_ack", qid, True, "", int(e["ts_ns"]))
            liquidity = str((e.get("order") or {}).get("liquidity", "")).upper()
            self._quote_cb(rec, "on_quote_fill", qid, Decimal(str(e["fill_quantity"])), Decimal(str(e["fill_price"])), Decimal(str(e.get("fee_delta", e["fee"]))), liquidity, int(e["ts_ns"]))      # 2i item 5: THIS fill's fee (fee_delta), not the order's running total
        for qid, rec in list(self._quote_open.items()):          # 2i item 6 (owner 17 Nov): open quotes only; until 17 Nov every quote ever placed was scanned at every event
            if rec["closed"]:
                del self._quote_open[qid]
                continue
            if rec["parent_id"] is None:
                continue
            plan = self.oms.plans.get(rec["parent_id"])
            if plan is None:
                continue
            if not rec["acked"]:
                if any(o.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL, OrderState.FILLED, OrderState.AMEND_PENDING, OrderState.CANCEL_PENDING) for o in plan.children):
                    rec["acked"] = True
                    self._quote_cb(rec, "on_quote_ack", qid, True, "", now)
                elif plan.state == PlanState.CLOSED or any(o.state == OrderState.REJECTED for o in plan.children):
                    rec["acked"] = True
                    why = self._quote_closed_reason(rec, plan) if plan.state == PlanState.CLOSED else "rejected:" + next((o.reject_reason or "" for o in plan.children if o.state == OrderState.REJECTED), "")
                    self._quote_cb(rec, "on_quote_ack", qid, False, why.removeprefix("rejected:"), now)
            if plan.state == PlanState.CLOSED:
                rec["closed"] = True
                del self._quote_open[qid]
                self._quote_cb(rec, "on_quote_closed", qid, self._quote_closed_reason(rec, plan), now)

    def _notify_closed_plans(self) -> None:
        if not self._tracked_plans:
            return
        for parent_id, strategy in list(self._tracked_plans.items()):
            plan = self.oms.plans.get(parent_id)
            if plan is None or plan.state != PlanState.CLOSED:
                continue
            del self._tracked_plans[parent_id]
            strategy.on_plan_closed(plan)

    # -- circuit breaker and risk gate (Track A item 1, owner 11 Nov) -------------------------------------------------------------------------------------------------------------------------
    def _net_abs(self) -> float:
        if self.oms.dust_on:                                         # owner 16 Nov: carried hedge dust is recorded exposure (a balance the next hedge takes in); the net-exposure trigger reads what is NOT carried
            return abs(float(sum(self.ledger.positions.values(), Decimal(0)) - self.oms.dust_balance_total()))
        return abs(float(sum(self.ledger.positions.values(), Decimal(0))))

    def _base_by_venue(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for (venue, _), qty in self.ledger.positions.items():
            out[venue] = out.get(venue, 0.0) + float(qty)
        return out

    def _breaker_inputs(self) -> tuple[float, int, int, bool]:
        """(|net base|, hedge chains not yet settled, our orders resting or in flight, True when no hedge chain is UNKNOWN: the open orders are reconciled)."""
        pending = unknown = 0
        for plan in self.oms.live_plans():
            for chain in self.oms.hedge_chains.get(plan.parent_id, {}).values():
                if chain.state not in (HedgeState.HEDGED, HedgeState.RECONCILED, HedgeState.FAILED):
                    pending += 1
                if chain.state == HedgeState.UNKNOWN:
                    unknown += 1
        open_orders = sum(1 for plan in self.oms.live_plans() for order in plan.children if order.state in LIVE_ORDER_STATES)
        return self._net_abs(), pending, open_orders, unknown == 0

    def attach_depth_quality(self, states: dict, name_of=None) -> None:
        """Part 3 item 2 (owner 2 Dec): the ONE wiring of the depth-quality tracker to the core books, for the replay, paper and live alike: a sequence gap a venue's core book counts is told to that
        venue's VenueState (note_feed_gap), so a depth gap seen within its window is FEED_FAULT, never a hole. `states` is keyed by the feed's venue name, or by `name_of(venue)`."""
        key = name_of if name_of is not None else (lambda v: v)
        self.feed_gap_hook = lambda venue, now_s: states[key(venue)].note_feed_gap(now_s)

    def _breaker_ingest(self, net: float, pending: int) -> None:
        """Feed the breaker from the ledger events written since the last step: a hedge chain's first outcome (success or failure), a hedge going UNKNOWN and being resolved, a failed unwind."""
        b = self.breaker
        events = self.ledger.events
        while self._breaker_pos < len(events):
            e = events[self._breaker_pos]
            self._breaker_pos += 1
            kind, ts = e["event_type"], e["ts_ns"] / 1e9
            if kind == "HEDGE_STATE":
                chain, to, frm = e["chain_id"], e["to_state"], e["from_state"]
                if chain not in self._breaker_chains and to in ("HEDGED", "RECONCILED", "REJECTED", "UNKNOWN", "ESCALATED", "FAILED"):
                    self._breaker_chains.add(chain)           # the first outcome of a chain: a retry that later succeeds is still the failure it was
                    failed, count = to not in ("HEDGED", "RECONCILED"), True
                    if getattr(b.config, "count_per_maker_order", False) and e.get("parent_id"):
                        # owner 3 Dec (coordinator decision 1, OFF): the partial-fill chains of ONE maker order count once: its first failure, or its success while nothing is counted yet
                        seen = self._breaker_parents.get(e["parent_id"])
                        count = not (seen == "failed" or (seen == "ok" and not failed))
                        if count:
                            self._breaker_parents[e["parent_id"]] = "failed" if failed else "ok"
                    if count:
                        b.on_hedge_result(ts, failed, net, pending)
                if to == "UNKNOWN":
                    key = self._breaker_unknown.setdefault(chain, len(self._breaker_unknown) + 1)
                    b.on_unknown_order(key, ts, "")
                elif frm == "UNKNOWN" and chain in self._breaker_unknown:
                    b.on_order_resolved(self._breaker_unknown[chain])
            elif kind in ("UNWIND_EXHAUSTED_ALARM", "UNWIND_NO_VENUE_ALARM"):      # owner 30 Nov (H04 R1): no unwind venue also trips the failed-unwind rule
                b.on_failed_unwind(ts, net, pending)

    def _breaker_step(self, now_ns: int) -> None:
        """One breaker cycle on the session's clock: feed it, let it decide, and on a trip cancel the resting quotes and flatten the net (see `_breaker_on_trip`)."""
        b = self.breaker
        if b is None:
            return
        now = now_ns / 1e9
        if not self._breaker_seeded:
            self._breaker_seeded = True
            for mon in b.connectivity.values():
                mon.record_heartbeat(now)                      # start-up grace: a venue is not 'down' before its first message
        net, pending, open_orders, reconciled = self._breaker_inputs()
        self._breaker_ingest(net, pending)
        b.on_net_update(now, net, pending, dust_below=self._hedge_venue_lot(now_ns))
        b.check_unknown_orders(now, net, pending)
        b.on_gateway_status(now, net, pending, open_orders, reconciled)
        b.maybe_simulated_operator_reset(now, net, pending, open_orders)
        state = b.state()
        if state != self._breaker_state_logged:
            self.ledger.record("BREAKER_STATE_TRANSITION", now_ns, previous_state=self._breaker_state_logged, state=state,
                               cause=(b.trips[-1].cause if state == "TRIPPED" and b.trips else (b.pauses[-1].cause if state == "PAUSED" and b.pauses else "")))
            self._breaker_state_logged = state
        if state == "TRIPPED":
            self._breaker_on_trip(now_ns, net)
        elif self._breaker_trip_handled:
            self._breaker_trip_handled, self._breaker_attempt = False, 0

    def _hedge_venue_lot(self, now_ns: int) -> float:
        """One lot of the hedge venue (the venue that is not the maker venue): a net exposure below it is untradeable dust (owner 13 Nov). 0.0 when the venue pair or the instrument is not known."""
        venues = [v for v in self.cfg.venues if v not in self.maker_venues] or list(self.cfg.venues[-1:])
        try:
            if len(self.cfg.venues) > 2:
                # K3B phase 2 step 2 (owner 2 Dec): the net is session-wide, so no one plan's hedge venue applies; the smallest hedge-venue lot (ASSUMED): a net of at least that size can still be
                # sent on some hedge venue, so it is not dust. Two venues: unchanged.
                return min(float(self.oms.instruments.get(v, self.cfg.instrument_id, now_ns).quantity_step) for v in venues)
            return float(self.oms.instruments.get(venues[0], self.cfg.instrument_id, now_ns).quantity_step)
        except (KeyError, ValueError, IndexError):
            return 0.0

    def _breaker_on_trip(self, now_ns: int, net: float) -> None:
        """A TRIP: new risk is already blocked. Cancel every resting PASSIVE order (the hedge and unwind children stay), then flatten the NET base with a risk-flatten plan that the OMS prices at the touch plus the
        unwind band and retries on every new book; when the retry budget is gone with exposure open the plan becomes a persistent ALARM (no more sends). A manual `reset_breaker` is the only way out."""
        b = self.breaker
        first = not self._breaker_trip_handled
        if self.oms.residual_policy.exhausted_flatten:                     # owner 3 Dec (item 3): this trip's net flatten includes every exhausted residual: the kill path will not send a second one
            self.oms.mark_exhausted_flatten_owner("breaker", now_ns)
        if first:
            self._breaker_trip_handled = True
            trip = b.trips[-1] if b.trips else None
            escalated = self.oms.escalate_open_chains(now_ns, "breaker trip")          # a chain with no order in flight unwinds NOW through its own path; the flatten below covers only what no open plan manages
            self.ledger.record("BREAKER_TRIP", now_ns, cause=trip.cause if trip else "", net_base=net, flatten_mode="net", chains_escalated=len(escalated), **self.alert_context(now_ns),
                               **({"dust_residual_base": b.dust_base} if b.dust_base > 0 else {}))
        managed = self.oms.open_plan_position_by_venue()
        net_d = sum(self.ledger.positions.values(), Decimal(0)) - sum(managed.values(), Decimal(0))      # the net no open plan manages: the only exposure the breaker flattens
        if self.oms.dust_on:
            net_d += self.oms.dust_adj_closed()                       # carried dust is not flattened (below the venue minimum it could not be sent; the next hedge takes it in)
        net = abs(float(net_d))
        if not first:
            flatten_open = any(p.inherited_base and p.state != PlanState.CLOSED for p in self.oms.live_plans())
            if net <= 1e-10 or flatten_open or now_ns - self._breaker_last_attempt_ns < self._breaker_backoff_ns:
                return
            if self._breaker_dust is not None and abs(net - self._breaker_dust["net_base"]) < 1e-12:
                return                                                     # the remainder is dust and has not changed: recorded once, not retried
            self._breaker_attempt += 1
        self._breaker_last_attempt_ns = now_ns
        resting = [RestingChild(o.order_id, o.venue, "PASSIVE") for plan in self.oms.plans.values() for o in plan.children
                   if o.order_role == "PRIMARY" and not o.reduce_only and o.state in LIVE_ORDER_STATES]
        mid, touch, available = {}, {}, {}
        for venue in self.cfg.venues:
            book = self.books.get((venue, self.cfg.instrument_id))
            ok = book is not None and book.state == BookState.VALID and bool(book.bids) and bool(book.asks)
            available[venue] = ok
            if ok:
                touch[venue] = (float(book.best_bid), float(book.best_ask))
                mid[venue] = (touch[venue][0] + touch[venue][1]) / 2
        base_unmanaged = {v: q - float(managed.get(v, Decimal(0))) for v, q in self._base_by_venue().items()}
        steps = plan_flatten_on_trip(resting, base_unmanaged, mid, band_bps=float(self.oms.residual_policy.unwind_price_slippage_bps), attempt=self._breaker_attempt,
                                     retry_budget=b.config.tripped_unwind_retries, available=available, touch=touch)
        if any(step.kind == "CANCEL" for step in steps):
            self.oms._cancel_orders("breaker trip", now_ns, venue=None, preserve_risk_reducing=True, ledger_event="BREAKER_TRIP_CANCEL")
        if any(step.kind == "ALARM" and step.reason in ("VENUE_DOWN_CANNOT_FLATTEN", "NO_AVAILABLE_VENUE_TO_FLATTEN_ON") for step in steps):
            self._breaker_backoff_ns = min(30_000_000_000, 1_000_000_000 * 2 ** self._breaker_unavailable_streak)      # the venue is unavailable: the next retry waits 1 s, then 2, 4, ... capped at 30 s (not every event)
            self._breaker_unavailable_streak += 1
            self.breaker_flatten_counters["unavailable_retries"] += 1
        else:
            self._breaker_backoff_ns, self._breaker_unavailable_streak = 1_000_000_000, 0
        for step in steps:
            if step.kind == "FLATTEN":
                qty = net_d if abs(float(net_d) - step.qty) < 1e-9 else Decimal(str(step.qty))
                if self._flatten_is_dust(step, qty, touch, now_ns, net):
                    continue
                exposure = abs(qty) if step.side == "sell" else -abs(qty)
                self.ledger.record("BREAKER_FLATTEN", now_ns, venue=step.venue, side=step.side, quantity=abs(qty), tactic=step.tactic, worst_price=step.worst_price, attempt=self._breaker_attempt)
                self.oms.open_flatten_plan(step.venue, self.cfg.instrument_id, exposure, now_ns, reason="circuit breaker trip: flatten the net", shadow=True)
            elif step.kind == "ALARM" and step.reason not in self._breaker_alarmed:
                self._breaker_alarmed.add(step.reason)
                alarm = {"ts_ns": now_ns, "reason": step.reason, "venue": step.venue, "quantity": step.qty,
                         **({"dust": {k: str(v) for k, v in self._breaker_dust.items()}} if self._breaker_dust is not None else {})}
                self.breaker_alarms.append(alarm)
                self.ledger.record("BREAKER_ALARM", now_ns, **{k: v for k, v in alarm.items() if k != "ts_ns"}, **self.alert_context(now_ns))

    def _flatten_is_dust(self, step, qty: Decimal, touch: dict[str, tuple[float, float]], now_ns: int, net: float) -> bool:
        """Owner 13 Nov: a flatten remainder below the venue's minimum quantity or notional cannot be sent. It is marked DUST and recorded ONCE (BREAKER_FLATTEN_DUST, with the minimums and the lot); it is not
        retried, and the trip stays latched until the manual reset. Counted in the exposure and shown in the alarm payload and the end-of-day report."""
        instrument_id = self.cfg.instrument_id
        rounded = self.oms.instruments.round_quantity(step.venue, instrument_id, abs(qty), now_ns)
        spec = self.oms.instruments.get(step.venue, instrument_id, now_ns)
        px = touch.get(step.venue, (0.0, 0.0))[1 if step.side == "buy" else 0]
        if not (rounded < spec.min_quantity or rounded * Decimal(str(px)) < spec.min_notional):
            self._breaker_dust = None
            return False
        if self._breaker_dust is None or abs(net - self._breaker_dust["net_base"]) >= 1e-12:
            self._breaker_dust = {"venue": step.venue, "side": step.side, "residual_base": abs(qty), "tradeable_quantity": rounded, "min_quantity": spec.min_quantity, "min_notional": spec.min_notional,
                                  "lot": spec.quantity_step, "net_base": net, "since_ts_ns": now_ns}
            self.breaker_flatten_counters["dust_recorded"] += 1
            record = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in self._breaker_dust.items() if k != "since_ts_ns"}
            if len(self.breaker_dust_events) < 100:
                self.breaker_dust_events.append({"ts_ns": now_ns, **record})
            self.ledger.record("BREAKER_FLATTEN_DUST", now_ns, **record, note="below the venue minimum: DUST, counted in the exposure, not retried; the trip stays latched until a manual reset")
        return True

    def _restore_breaker(self) -> None:
        row = self.oms.plan_store.load_stops().get("breaker")
        if not row or not row["active"]:
            return
        ts = int(row["ts_ns"])
        self.breaker.restore_tripped(ts / 1e9, str(row["payload"].get("cause", "")))
        self.ledger.record("STOP_RESTORED_AFTER_RESTART", ts, stop="breaker", cause=row["payload"].get("cause", ""))

    def _save_breaker_state(self, row: dict[str, Any]) -> None:
        kind = row.get("event_type")
        if kind == "BREAKER_STATE_TRANSITION" and row.get("state") in ("TRIPPED", "OK"):
            self.oms.save_stop("breaker", row.get("state") == "TRIPPED", int(row["ts_ns"]), {"cause": row.get("cause", "")})
        elif kind == "BREAKER_RESET":
            self.oms.save_stop("breaker", False, int(row["ts_ns"]), {"operator_id": row.get("operator_id", "")})

    OPERATOR_ACTIONS = ("reset_kill_switch", "reset_breaker", "reset_unwind_exhausted_alarm", "clear_liquidation_alarm", "activate_kill_switch", "flatten")

    def operator_action(self, action: str, *, operator_id: str, reason: str, now_ns: int, parent_id: str | None = None) -> dict[str, Any]:
        """P10 fix 2 + the coordinator's rules (owner 3 Dec): one of the operator resets (three, and since Step 1d of 7 Dec the liquidation alarm's clear), recorded with who / when / why (OPERATOR_ACTION) and REFUSED while its trigger still
        holds: a breaker reset while a net position or an unknown order is open; an unwind-alarm reset while that plan's residual is open; a kill-switch reset whose reconciliation
        is not approved (risk.reset_kill_switch's own checks). Returns {action, result: done | refused, why}."""
        if not str(operator_id or "").strip():
            raise ValueError("an operator must be named for an operator action")
        if action not in self.OPERATOR_ACTIONS:
            raise ValueError(f"unknown operator action {action!r}; one of {list(self.OPERATOR_ACTIONS)}")
        why, result = "", "done"
        if action == "reset_breaker":
            net = sum((q for (v, i), q in self.ledger.positions.items() if i == self.cfg.instrument_id), Decimal("0"))
            if self.breaker is None or self.breaker.state() != "TRIPPED":
                result, why = "refused", f"the breaker is not tripped (state {self.breaker.state() if self.breaker is not None else 'none'})"
            elif net != 0:
                result, why = "refused", f"net position {net} still open: flatten first"
            elif self.breaker._unknown_orders:
                result, why = "refused", f"{len(self.breaker._unknown_orders)} order(s) still UNKNOWN"
            else:
                self.reset_breaker(now_ns, operator_id=operator_id)
        elif action == "reset_kill_switch":
            if not self.oms.risk.kill_switch:
                result, why = "refused", "the kill switch is not active"
            else:
                try:
                    self.oms.recover_kill_switch(now_ns=now_ns, operator_id=operator_id)
                except Exception as exc:                                            # noqa: BLE001  the reset's own checks: reconciliation, suspended venues, exposure, margin
                    result, why = "refused", f"{type(exc).__name__}: {exc}"
                if result == "done" and self.oms.risk.kill_switch:
                    result, why = "refused", "the kill switch stayed active after the reset attempt"
        elif action == "activate_kill_switch":
            # Build instructions of 7 Dec, Step 9b (the kill runbook's command): the operator latches the existing kill switch on a running session. Before this the only outside stop was a
            # signal, which also ends the process. Recovery is the existing reset_kill_switch, with its reconciliation.
            if self.oms.risk.kill_switch:
                result, why = "refused", "the kill switch is already active"
            else:
                self.oms.activate_kill_switch(reason=f"operator {operator_id}: {reason}", now_ns=now_ns, operator_id=operator_id, source="OPERATOR")
        elif action == "flatten":
            # Step 9b (the flatten runbook's command): the session's own flatten (entries stopped, every strategy asked to close its stance), with the session left running. Entries stay
            # stopped for the rest of the session: quoting again needs a restart.
            if self.flattening:
                result, why = "refused", "the session is already flattening"
            else:
                why = f"{self.enter_flatten(now_ns)} closing order(s) sent; entries stay stopped until the session is restarted"
        elif action == "clear_liquidation_alarm":
            # Build instructions of 7 Dec, Step 1d: the liquidation block of the private stream (PrivateStreamRouter.clear_liquidation_alarm) gets its operator command. Refused while the
            # instrument's net position is open, the breaker reset's rule (ASSUMED, build session 7 Dec: a liquidation leaves the pair one-legged, so the operator flattens first).
            net = sum((q for (v, i), q in self.ledger.positions.items() if i == self.cfg.instrument_id), Decimal("0"))
            if self.private_stream is None:
                result, why = "refused", "no private stream is attached to this session"
            elif not self.private_stream.liquidation_alarms:
                result, why = "refused", "no liquidation alarm is held"
            elif net != 0:
                result, why = "refused", f"net position {net} still open: flatten first"
            else:
                self.private_stream.clear_liquidation_alarm(now_ns, operator_id)
        else:
            held = sorted(self.oms.unwind_exhausted_alarms) if parent_id is None else ([parent_id] if parent_id in self.oms.unwind_exhausted_alarms else [])
            still_open = [pid for pid in held if pid in self.oms.plans and getattr(self.oms.plans[pid], "residual_base", 0) != 0]
            if not held:
                result, why = "refused", "no unwind alarm is held" + (f" for {parent_id}" if parent_id else "")
            elif still_open:
                result, why = "refused", f"residual still open on {still_open}"
            else:
                for pid in held:
                    self.oms.reset_unwind_exhausted_alarm(now_ns, operator_id, pid)
        if self.oms._journal_down is not None and result == "done":
            self.oms._journal_down["operator"] = action                   # 23 Dec (F4b): an operator has acted: the outage alarm is not repeated
        self.ledger.record("OPERATOR_ACTION", now_ns, action=action, operator_id=operator_id, reason=reason, result=result, why=why, **({"parent_id": parent_id} if parent_id else {}))
        return {"action": action, "result": result, "why": why}

    def monitor_state(self) -> dict[str, Any]:
        """P10 fix 4 (owner 3 Dec): the kill switch, the breaker and the open residual for the live 1 s monitor (the strategy_execution block of pipeline_monitoring.json). Read only."""
        res = self.oms.residual_risk_snapshot()
        return {"kill_switch": self.oms.kill_switch_snapshot(),
                "breaker": {"state": self.breaker.state() if self.breaker is not None else "NONE", "trips": len(self.breaker.trips) if self.breaker is not None else 0},
                "residual": {k: res.get(k) for k in ("open_residual_base", "total_residual_base", "open_residual_plans", "lot_residual_alarm")},
                "alarms_held": sorted(self.oms.unwind_exhausted_alarms)}

    def incident_risk_state(self, now_ns: int) -> dict[str, Any]:
        """User 7 Dec (status item 15): what an incident capture keeps of the session at each mark of its ring and at the trigger (live_feed.IncidentCapture.risk_state, read only with
        incident_capture.risk_state): monitor_state() plus the alert context, the position per venue and the count of orders that may still be live per venue. Aggregates only, no order ids. Read only."""
        positions = {v: str(sum((q for (pv, _i), q in self.ledger.positions.items() if pv == v), Decimal("0"))) for v in self.cfg.venues}
        live = Counter(order.venue for plan in self.oms.live_plans() for order in plan.children if order_may_be_live(plan, order))
        return {"sampled_ts_ns": int(now_ns), **self.monitor_state(), "alert_context": self.alert_context(now_ns), "positions_base": positions,
                "open_orders": {"total": sum(live.values()), "by_venue": dict(sorted(live.items()))}}

    def reset_breaker(self, now_ns: int, operator_id: str = "") -> None:
        """The manual reset, an operator action: the only way a TRIPPED breaker (or a persistent flatten alarm) is cleared."""
        if self.breaker is None:
            raise ValueError("no circuit breaker is configured")
        self.breaker.reset()
        self.ledger.record("BREAKER_RESET", now_ns, operator_id=operator_id)
        self._breaker_state_logged = "OK"
        self._breaker_trip_handled, self._breaker_attempt = False, 0
        self._breaker_alarmed.clear()
        self._breaker_dust, self._breaker_backoff_ns, self._breaker_unavailable_streak = None, 1_000_000_000, 0

    def alert_context(self, now_ns: int) -> dict[str, object]:
        """The OMS's alert context (confirmed residual, pending hedge quantity, oldest exposure age, why execution is blocked) with the session's own blockers put first: a tripped or paused breaker, the margin price pause."""
        ctx = self.oms.alert_context(now_ns)
        if getattr(self, "breaker", None) is not None and self.breaker.state() != "OK":
            ctx["execution_blocked_reason"] = f"breaker:{self.breaker.state()}"
        elif getattr(self, "margin_price_paused", False):
            ctx["execution_blocked_reason"] = "margin_price_missing"
        return ctx

    def _withdraw_invalid_quotes(self, now_ns: int) -> None:
        for strategy in self.strategies:
            quotes = getattr(strategy, "quotes_to_withdraw", None)
            if quotes is None:
                continue
            slices = {o.order_id for pl in self.oms.plans.values() if pl.opportunity.strategy_id == "sor_parent" for o in pl.children} if getattr(self, "_sor_algo", None) else set()
            for q in quotes(self.books, now_ns):
                if q["order_id"] in slices:                               # an algo parent's own slice has no arb edge: its limit is the parent's cost band, not the strategy's edge rule
                    continue
                if self.oms.withdraw_quote(q["order_id"], now_ns, q["reason"], q["net_bps"], **({"detail": {"book_ages_ms": q["book_ages_ms"]}} if "book_ages_ms" in q else {})):   # C4: ages only on a stale-rule record
                    self.quotes_withdrawn += 1
                    note = getattr(strategy, "note_quote_withdrawn", None)
                    if note is not None and q.get("side") is not None:
                        note(q, now_ns)                               # owner 16 Nov: the 1 s no-requote after a validity withdrawal (a strategy that keeps no such rule has no hook)

    def _apply_amend_guard(self, amend_guard: dict | None, execution_mode: ExecutionMode) -> None:
        if amend_guard is None or not self._reprice_cfg.enabled or execution_mode in (ExecutionMode.INTERNAL_SIMULATION, ExecutionMode.INTERNAL_PAPER):
            return
        missing = sorted(k for k in amend_guard["required"] if not amend_guard["recorded"].get(k))
        if missing:
            self._reprice_cfg = dataclass_replace(self._reprice_cfg, amend_first=False)
            self.oms.amend_blocked = "REFUSED:amend_guard:" + "+".join(missing)
            self.amend_guard_state = {"label": "REAL_ORDER_AMEND_GUARD", "active": True, "missing": missing, "effect": "every reprice is a cancel and a fresh quote; no amend is sent"}

    # ---- Order 3 limits (owner 16 Nov): order rate (A1), daily loss stop (A2), clock-offset gate (A3), margin WARNING stop (A4), missing marks (A5). Off unless the profile has oms.session_limits: with it off nothing below
    # is built, counted or written, so every earlier profile is byte-identical. Each limit has a counter and a LIMIT_STATE event recorded ONCE per state change (ACTIVE / CLEARED). The stops that only hold back NEW quotes
    # (A3, A4) never touch hedges, unwinds or cancels; the two kills (A2, A5) cancel the quotes, let hedges in flight finish, and stay latched until a logged manual reset (`oms.recover_kill_switch`).
    def _init_limits(self, limits: dict | None, live_data: bool, clock_measurement: ClockMeasurement | None) -> None:
        self._limits = limits
        if (limits or {}).get("cancel_sweep_live_only"):
            self.oms.cancel_live_only = True                    # owner 6 Dec: the cancel sweep routes nothing for a never-sent CREATED child of a closed plan (oms.order_may_be_live)
        self.limit_state: dict[str, bool] = {}
        self.limit_counters: dict[str, int] = {}
        self.limit_blocks: dict[str, int] = {}
        self.limit_events: list[dict[str, Any]] = []
        self._order_rate: dict[str, OrderRateBucket] = {}
        self._limit_kills: dict[str, dict[str, Any]] = {}
        self._loss_baseline: Decimal | None = None
        self._loss_day: int | None = None
        self._loss_due_ns = 0
        self._loss_min_pnl: Decimal | None = None
        self._loss_min_at: dict[str, Any] | None = None       # when the low point was, the two mids and the positions then (aggregates)
        self._equity_mids: dict[str, Decimal] = {}
        self._loss_abs_base: tuple[Decimal, dict[str, Decimal]] | None = None      # Step 1f (loss_stop_abs): the session's equity and each venue's at the first evaluation (taken again only after an operator reset)
        self._loss_abs_min: dict[str, Decimal] = {}                               # Step 1f: the lowest P&L seen, "session" and each venue
        self._loss_last_mid: dict[str, tuple[int, Decimal]] = {}      # step 7 (loss_stop_last_mid_s): each venue's last valid mid and its receive time
        self._loss_mid_block: dict[str, Any] | None = None             # step 7: a held venue with no mid beyond the hold: new entries blocked
        self._price_pause_since: int | None = None
        self._margin_warn_active = False
        self._margin_warn_ok_since: int | None = None
        self._sor_im_use: dict[str, str | None] = {}            # SOR part 4: each venue's initial-margin use incl. pending fills at the last check
        self._sor_drifting: set[str] = set()                      # SOR part 4: venues off their budget by more than drift_points
        self._stressed_need: dict[str, str | None] = {}         # Phase 2 F02 c: the stressed headroom each venue needed at the last check (USDT)
        self.clock_gate: ClockGate | None = None
        if limits is None:
            return
        c = limits.get("clock_offset")
        if c is not None:
            self.clock_gate = ClockGate(int(c["max_uncertainty_ms"] * 1e6), int(c["max_age_s"] * 1e9), replay=not live_data, measurement=clock_measurement)
            if c.get("max_offset_ms") is not None:                  # Phase 2 F03: the offset limit; with the host-offset correction on, it applies to the residual after it (the manifest says so)
                self.clock_gate.max_offset_ns = int(c["max_offset_ms"] * 1e6)
                if self.cfg.time_policy.correct_host_offset:
                    self.clock_gate.correction_of = lambda: getattr(getattr(self, "time_monitor", None), "clock_offset_estimate_ns", None)

    def _limit_count(self, key: str, n: int = 1) -> None:
        self.limit_counters[key] = self.limit_counters.get(key, 0) + n

    def _limit_edge(self, name: str, active: bool, now: int, **ctx: Any) -> None:
        if self.limit_state.get(name, False) == active:
            return
        self.limit_state[name] = active
        if active:
            self._limit_count(f"{name}_episodes")
        self.ledger.record("LIMIT_STATE", now, limit=name, state="ACTIVE" if active else "CLEARED", **ctx)
        if len(self.limit_events) < 500:
            self.limit_events.append({"limit": name, "state": "ACTIVE" if active else "CLEARED", "ts_ns": now, **{k: v for k, v in ctx.items() if isinstance(v, (int, float, str, bool))}})

    def _order_rate_ok(self, venue: str, now: int, kind: str) -> bool:
        """A1: one token for a new maker order or an amend of `venue`. False = skipped (counted, nothing queued)."""
        cfg = None if self._limits is None else self._limits.get("order_rate")
        if cfg is None:
            return True
        bucket = self._order_rate.get(venue)
        if bucket is None:
            bucket = self._order_rate[venue] = OrderRateBucket(cfg["per_s"], cfg["burst"])
        if bucket.take(now):
            if self.limit_state.get(f"order_rate:{venue}", False):
                self._limit_edge(f"order_rate:{venue}", False, now, venue=venue, per_s=cfg["per_s"], burst=cfg["burst"])
            return True
        self._limit_count(f"order_rate_skipped_{kind}")
        self._limit_edge(f"order_rate:{venue}", True, now, venue=venue, per_s=cfg["per_s"], burst=cfg["burst"], kind=kind)
        return False

    def _new_quote_stop(self, now: int) -> str | None:
        """Why a NEW quote may not go out now because of a session limit: the clock gate (A3) or a margin WARNING (A4). None = no stop. Hedges, unwinds and cancels never ask."""
        reason = None
        gate = self.clock_gate
        if gate is not None:
            state, detail = gate.evaluate(now)
            if state == "not_evaluable":
                self._limit_count("clock_not_evaluable")               # a replay with no measured clock: counted, never blocked
            elif state != "ok":
                reason = "clock_" + state
            numbers = {} if gate.max_offset_ns is None or gate.last is None else {"offset_ms": gate.last["offset_ms"], "uncertainty_ms": gate.last["uncertainty_ms"]}
            self._limit_edge("clock_offset", reason is not None, now, detail=detail, **numbers)
        if reason is None and self._margin_warn_active:
            reason = "margin_warning"
        if reason is None and getattr(self, "_loss_mid_block", None) is not None:
            reason = "loss_stop_mid_missing"                           # step 7: a venue holding a position has had no valid mid beyond the hold
        if reason is not None:
            self.limit_blocks[reason] = self.limit_blocks.get(reason, 0) + 1
        return reason

    def equity_sample(self, now_ns: int) -> dict[str, Any] | None:
        """Equity curve task (owner 3 Dec; the replay's equity_curve switch, OFF): one curve row, only when EVERY venue's book is VALID (None otherwise: the caller counts it, never fills
        it in). Equity = the cash of every venue + each position at its venue's mid. The basis term (two venues): the hedged inventory (the smaller of the two opposite positions) times the
        maker venue's mid minus the hedge venue's, signed by the maker position: the part of the equity that is the cross-venue basis, not captured spread. Observe-only."""
        mids: dict[str, float] = {}
        for venue in self.cfg.venues:
            book = self.books.get((venue, self.cfg.instrument_id))
            if book is None or book.state.value != "VALID" or not book.bids or not book.asks:
                return None
            mids[venue] = float((book.best_bid + book.best_ask) / 2)
        pos = {v: float(sum((q for (pv, _i), q in self.ledger.positions.items() if pv == v), Decimal("0"))) for v in self.cfg.venues}
        cash = float(sum((self.ledger.cash_deltas.get(v, Decimal("0")) for v in self.cfg.venues), Decimal("0")))
        net_notional = sum(pos[v] * mids[v] for v in self.cfg.venues)
        basis = None
        if len(self.cfg.venues) == 2:
            maker = next((v for v in self.maker_venues if v in self.cfg.venues), self.cfg.venues[0])
            hedge = next(v for v in self.cfg.venues if v != maker)
            pm, ph = pos[maker], pos[hedge]
            hedged = min(abs(pm), abs(ph)) if pm * ph < 0 else 0.0
            basis = hedged * (mids[maker] - mids[hedge]) * (1.0 if pm > 0 else -1.0) if hedged else 0.0
        return {"ts": now_ns / 1e9, "equity": cash + net_notional, "cash": cash, "positions": pos, "mids": mids, "gross_base": round(sum(abs(q) for q in pos.values()), 12),
                "net_base": round(sum(pos.values()), 12), "net_notional_usdt": net_notional, "basis_usdt": basis}

    def equity_book_health(self) -> dict[str, str]:
        """Each venue's book-feed state now (HEALTHY / DEGRADED / UNSAFE, or UNSEEN before its first message): the per-sample flag of the equity curve under equity_curve_exclude_unsafe."""
        if self.feed_health is None:
            raise ValueError("equity_curve_exclude_unsafe needs the profile's feed_health block (no feed-health monitor in this session)")
        out = {}
        for venue in self.cfg.venues:
            st = self.feed_health.stream_state(venue, self.cfg.instrument_id, "book")
            out[venue] = "UNSEEN" if st is None else st[0]
        return out

    def equity_unsafe_books(self, positions: dict[str, float]) -> list[tuple[str, str]]:
        """Stale-mid exclusion (owner 3 Dec; the replay's equity_curve_exclude_unsafe switch, OFF): the (venue, cause) of every RELEVANT book whose feed-health state is UNSAFE now.
        Relevant = a venue holding a non-zero position, the only venues whose mid moves the equity (a flat venue adds 0 x mid). Empty list = the sample stands."""
        if self.feed_health is None:
            raise ValueError("equity_curve_exclude_unsafe needs the profile's feed_health block (no feed-health monitor in this session)")
        out = []
        for venue in self.cfg.venues:
            if not positions.get(venue):
                continue
            st = self.feed_health.stream_state(venue, self.cfg.instrument_id, "book")
            if st is not None and st[0] == "UNSAFE":
                out.append((venue, st[1] or "unknown"))
        return out

    def _equity_at_mids(self) -> Decimal | None:
        """Cash plus positions at the book mids of every venue: the figure the replay reports as equity_at_book_mids. None when a venue has no valid book."""
        mids: dict[str, Decimal] = {}
        for (venue, _instrument), book in self.books.items():
            if book.state.value == "VALID" and book.bids and book.asks:
                mids[venue] = (book.best_bid + book.best_ask) / Decimal("2")
        if len(mids) < len(self.cfg.venues):
            return None
        self._equity_mids = mids                              # the mids this figure was taken at (the loss stop's low point reports them)
        return (sum((self.ledger.cash_deltas.get(v, Decimal("0")) for v in mids), Decimal("0"))
                + sum((q * mids[v] for (v, _i), q in self.ledger.positions.items() if v in mids), Decimal("0")))

    def _loss_equity(self, now: int, hold_s: float) -> Decimal | None:
        """K3B phase 2 step 7 (owner 2 Dec; oms.session_limits.loss_stop_last_mid_s, OFF when absent): the daily loss stop's equity with a venue's book invalid. Cash of EVERY venue plus each held position at
        its venue's valid mid; a venue holding a position with no valid mid uses its last valid mid (aged from that book's last receive time, event time) for up to `hold_s` (5 s, ASSUMED). A venue
        with zero position needs no mid (owner). Beyond the hold the mid is missing: None (no evaluation), the skip is counted, and new entries are blocked (LIMIT_STATE loss_stop_mid) until it is back.
        The missing-marks kill is its own rule, unchanged. `_equity_at_mids` (the reset baseline, the report) is not changed."""
        hold_ns = int(hold_s * 1e9)
        mids: dict[str, Decimal] = {}
        for (venue, _instrument), book in self.books.items():
            if book.state.value == "VALID" and book.bids and book.asks:
                mids[venue] = (book.best_bid + book.best_ask) / Decimal("2")
                self._loss_last_mid[venue] = (book.last_receive_ts_ns if book.last_receive_ts_ns is not None else now, mids[venue])
        held: dict[str, Decimal] = {}
        for (venue, _instrument), qty in self.ledger.positions.items():
            held[venue] = held.get(venue, Decimal("0")) + qty
        used, missing = [], []
        for venue in self.cfg.venues:
            if venue in mids or held.get(venue, Decimal("0")) == 0:
                continue
            last = self._loss_last_mid.get(venue)
            if last is not None and now - last[0] <= hold_ns:
                mids[venue] = last[1]
                used.append(venue)
            else:
                missing.append(venue)
        if used:
            self._limit_count("loss_stop_last_mid_used")
        if missing:
            if self._loss_mid_block is None:
                self._loss_mid_block = {"since_ns": now, "venues": list(missing)}
            self._limit_edge("loss_stop_mid", True, now, reason="no valid mid beyond the hold for a venue holding a position", venues=",".join(missing), hold_s=hold_s, **self.alert_context(now))
            self._limit_count("loss_stop_skipped_evaluations")
            return None
        if self._loss_mid_block is not None:
            self._loss_mid_block = None
            self._limit_edge("loss_stop_mid", False, now, reason="valid mid back")
        self._equity_mids = mids
        return (sum((self.ledger.cash_deltas.get(v, Decimal("0")) for v in self.cfg.venues), Decimal("0"))
                + sum((q * mids[v] for (v, _i), q in self.ledger.positions.items() if q != 0), Decimal("0")))

    def _limit_trip(self, name: str, now: int, reason: str, **ctx: Any) -> None:
        """A2 / A5: the latched kill switch. Quotes are cancelled, hedges and unwinds in flight finish, new risk stops; it stays until a logged manual reset."""
        if name in self._limit_kills:
            return
        self._limit_kills[name] = {"ts_ns": now, "reason": reason, **{k: v for k, v in ctx.items() if isinstance(v, (int, float, str, bool))}}
        self._limit_count(f"{name}_trips")
        self._limit_edge(name, True, now, reason=reason, action="kill_switch", **ctx)
        if not self.risk.kill_switch:
            self.oms.activate_kill_switch(reason=reason, now_ns=now, operator_id="session-limits", source="LIMIT_" + name.upper(), keep_risk_reducing=True)

    def _limits_step(self, now: int) -> None:
        L = self._limits
        for name in tuple(self._limit_kills):                           # a manual reset (recover_kill_switch) ends the latch: logged, and the daily baseline is re-based at the reset
            if not self.risk.kill_switch:
                del self._limit_kills[name]
                self._limit_edge(name, False, now, reason="manual_reset")
                if name == "daily_loss_stop":
                    self._loss_baseline = self._equity_at_mids()
                if name in ("session_loss_stop", "venue_loss_stop"):
                    self._loss_abs_base = None                                # Step 1f: taken again at the next evaluation
        loss, loss_abs = L.get("daily_loss_stop"), L.get("loss_stop_abs")
        if (loss is not None or loss_abs is not None) and now >= self._loss_due_ns:
            self._loss_due_ns = now + 1_000_000_000
            equity = self._loss_equity(now, L["loss_stop_last_mid_s"]) if "loss_stop_last_mid_s" in L else self._equity_at_mids()
            if equity is not None and loss_abs is not None:
                # Build instructions of 7 Dec, Step 1f: the loss stop in USDT beside the per-SOL stop below, on the same equity figure and mids. Session = against the session's first evaluation
                # (never taken again at 00:00 UTC); a venue = its cash plus its position at its mid against the same first evaluation. One leg's loss is the other leg's gain, so a venue's
                # figure moves with the price while the pair is flat: that is the loss that venue's account sees.
                mids = self._equity_mids
                per = {v: self.ledger.cash_deltas.get(v, Decimal("0")) + sum((q * mids[v] for (pv, _i), q in self.ledger.positions.items() if pv == v and q != 0), Decimal("0")) for v in self.cfg.venues}
                if self._loss_abs_base is None:
                    self._loss_abs_base = (equity, per)
                pnl_by = {"session": equity - self._loss_abs_base[0], **{v: per[v] - self._loss_abs_base[1].get(v, Decimal("0")) for v in self.cfg.venues}}
                for key, value in pnl_by.items():
                    if key not in self._loss_abs_min or value < self._loss_abs_min[key]:
                        self._loss_abs_min[key] = value
                limit = loss_abs["session_usdt"]
                if limit is not None and pnl_by["session"] <= Decimal(str(limit)):
                    self._limit_trip("session_loss_stop", now, "session loss stop (absolute)", pnl_usdt=str(pnl_by["session"]), limit_usdt=limit)
                for venue, limit in sorted(loss_abs["per_venue_usdt"].items()):
                    if venue in pnl_by and pnl_by[venue] <= Decimal(str(limit)):
                        self._limit_trip("venue_loss_stop", now, "venue loss stop (absolute)", venue=venue, pnl_usdt=str(pnl_by[venue]), limit_usdt=limit)
            if equity is not None and loss is not None:
                day = now // 86_400_000_000_000
                if self._loss_baseline is None or self._loss_day != day:
                    self._loss_baseline, self._loss_day = equity, day      # 00:00 UTC, or the session start for the first evaluation
                pnl = equity - self._loss_baseline
                if self._loss_min_pnl is None or pnl < self._loss_min_pnl:
                    self._loss_min_pnl = pnl
                    self._loss_min_at = {"ts_ns": now, "mids": {v: str(m) for v, m in sorted(self._equity_mids.items())}, "positions": {f"{v}": str(q) for (v, _i), q in sorted(self.ledger.positions.items())}}
                if pnl <= Decimal(str(loss["limit_usdt"])) and "daily_loss_stop" not in self._limit_kills:
                    self._limit_trip("daily_loss_stop", now, "daily loss stop", pnl_usdt=str(pnl), limit_usdt=loss["limit_usdt"])
        kill_s = L.get("missing_marks_kill_s")
        if kill_s is not None and self._price_pause_since is not None and now - self._price_pause_since > int(kill_s * 1e9):
            self._limit_trip("missing_marks", now, "missing marks", paused_s=(now - self._price_pause_since) / 1e9, limit_s=kill_s)

    def _margin_warning_step(self, report: Any, marks: dict, now: int) -> None:
        """A4: a venue in a real margin WARNING (a buffer below its requirement; a WARNING that only means a missing price is the pause's business and A5's, not counted here), or free margin below
        `free_margin_multiple` x the initial margin at the hard cap, stops NEW quotes. It resumes after the condition has been clear for `resume_hysteresis_s` of event time."""
        cfg = self._limits.get("margin_warning")
        if cfg is None:
            return
        bad: list[str] = []
        cap = Decimal(str(self._gate_limits().venue_cap))
        sor_m = (getattr(self.cfg, "sor", None) or {}).get("margin")         # SOR AND DESK ORDER (owner 5 Dec) part 4 (OFF when absent)
        if sor_m:
            self._sor_margin_step(report, marks, now, sor_m, bad)
        for row in report.venues:
            if not row.margin_enabled:
                continue
            if sor_m and f"{row.venue}:im_use_pause" in bad:
                continue
            if row.state.value == "WARNING" and not row.details.get("price_missing"):
                bad.append(f"{row.venue}:WARNING")
                continue
            vc = self.margin_config.venues.get(row.venue)
            mark = marks.get((row.venue, self.cfg.instrument_id))
            if vc is None or mark is None or row.available_margin is None:
                continue
            schedule = vc.tiers.get(self.cfg.instrument_id)
            if schedule is None:
                continue
            initial_at_cap = schedule.initial(cap * mark)
            if initial_at_cap is None and cfg.get("beyond_tiers_reason"):     # SOR open item 6: the hard cap's notional is past the tier table: the same stop, its own reason (not a free-margin shortfall)
                bad.append(f"{row.venue}:cap_beyond_tier_table")
                continue
            if initial_at_cap is None or row.available_margin < Decimal(str(cfg["free_margin_multiple"])) * initial_at_cap:
                bad.append(f"{row.venue}:free_margin")
                continue
            if cfg.get("stressed_move_bps") is not None:
                # Phase 2 F02 c: the stressed case funded on THIS venue without a transfer: the hard cap plus every resting maker quote filling during a cancel (the worst outstanding fill), at the
                # initial margin of that notional, plus its exit at the stressed move (ASSUMED: the largest 60 s move of the reference day). Below it: no new entry (the A4 stop).
                live_only = bool(cfg.get("resting_live_only"))                  # SOR open item 5: a CREATED child of a CLOSED plan was never sent (oms.order_may_be_live); OFF = as before
                resting = sum((o.quantity - o.filled_quantity for p in self.oms.live_plans() for o in p.children
                               if o.order_role == "PRIMARY" and o.post_only and (order_may_be_live(p, o) if live_only else o.state in LIVE_ORDER_STATES)), Decimal("0"))
                notional = (cap + resting) * mark
                need = schedule.initial(notional)
                need = None if need is None else need + notional * Decimal(str(cfg["stressed_move_bps"])) / Decimal("10000")
                self._stressed_need[row.venue] = None if need is None else str(need)
                if need is None or row.available_margin < need:
                    bad.append(f"{row.venue}:stressed_headroom")
        if bad:
            self._margin_warn_ok_since = None
            if not self._margin_warn_active:
                self._margin_warn_active = True
                self._limit_edge("margin_warning", True, now, venues=",".join(bad))
        elif self._margin_warn_active:
            if self._margin_warn_ok_since is None:
                self._margin_warn_ok_since = now
            if now - self._margin_warn_ok_since >= int(cfg["resume_hysteresis_s"] * 1e9):
                self._margin_warn_active = False
                self._margin_warn_ok_since = None
                self._limit_edge("margin_warning", False, now, reason="recovered")

    def _sor_margin_step(self, report: Any, marks: dict, now: int, m: dict, bad: list[str]) -> None:
        """SOR part 4, inside the margin-warning step: per venue the initial-margin use INCLUDING the pending fills (every resting maker quote filling); above `pause` (0.6) new risk stops through
        the margin-warning stop (the same stop, resume and hysteresis); the room a new child has at `plan` (0.5) is handed to the parent's child caps (margin_room). Venue budgets: a venue more
        than `drift_points` (5) NAV points off its budget is recorded once per crossing (report only; a hedge never waits for a transfer)."""
        from .margin import initial_margin_use, margin_room_base, venue_budget_drift
        plan, pause = Decimal(str(m.get("plan", 0.5))), Decimal(str(m.get("pause", 0.6)))
        resting: dict[str, Decimal] = {}
        for p in self.oms.live_plans():
            for o in p.children:
                if o.order_role == "PRIMARY" and o.post_only and order_may_be_live(p, o):      # a child refused before sending is not a pending fill (5 Dec Tokyo parent cut: it took the margin room to 0)
                    resting[o.venue] = resting.get(o.venue, Decimal("0")) + (o.quantity - o.filled_quantity)
        rooms, nav = {}, {}
        for row in report.venues:
            nav[row.venue] = row.effective_margin_balance
            vc = self.margin_config.venues.get(row.venue) if self.margin_config is not None else None
            mark = marks.get((row.venue, self.cfg.instrument_id))
            if not row.margin_enabled or vc is None or mark is None:
                continue
            schedule = vc.tiers.get(self.cfg.instrument_id)
            use = initial_margin_use(schedule, row.gross_notional, resting.get(row.venue, Decimal("0")) * mark, row.effective_margin_balance)
            self._sor_im_use[row.venue] = None if use is None else str(use)
            if use is None or use > pause:
                bad.append(f"{row.venue}:im_use_pause")
            room = margin_room_base(schedule, row.gross_notional, resting.get(row.venue, Decimal("0")) * mark, row.effective_margin_balance, mark, plan)
            rooms[row.venue] = None if room is None else float(room)
        if self.intent_observer is not None:
            known = [r for r in rooms.values() if r is not None]
            self.intent_observer.child_caps["margin_room"] = min(known) if known and len(known) == len(rooms) else 0.0      # not evaluable on a venue: no room (fail closed)
        budgets = m.get("venue_budgets") or (getattr(self.cfg, "sor", None) or {}).get("venue_budgets")
        if budgets:
            drift = venue_budget_drift(nav, budgets, float(m.get("drift_points", 5.0)))
            for v in sorted(set(drift) - set(self._sor_drifting)):
                self.ledger.record("VENUE_BUDGET_DRIFT", now, venue=v, **{k: str(x) for k, x in drift[v].items()})
            for v in sorted(set(self._sor_drifting) - set(drift)):
                self.ledger.record("VENUE_BUDGET_DRIFT_CLEARED", now, venue=v)
            self._sor_drifting = set(drift)

    def limits_report(self) -> dict[str, Any]:
        """Every limit of Order 3, whether it bound, and why quoting stopped (aggregates only)."""
        L = self._limits or {}
        return {
            "config": {k: v for k, v in L.items()},
            "order_rate": {v: b.snapshot() for v, b in sorted(self._order_rate.items())},
            "counters": dict(sorted(self.limit_counters.items())),
            "stop_quoting_reasons": dict(sorted(self.limit_blocks.items())),
            "signals_blocked_by_limits": self.signals_blocked_by_limits,
            "daily_loss": {"limit_usdt": (L.get("daily_loss_stop") or {}).get("limit_usdt"), "min_pnl_usdt": None if self._loss_min_pnl is None else str(self._loss_min_pnl), "min_pnl_at": self._loss_min_at},
            "kills": {k: dict(v) for k, v in self._limit_kills.items()},
            **({"absolute_loss": {"label": "limits ASSUMED until the owner sets them",
                                  "session": {"limit_usdt": L["loss_stop_abs"]["session_usdt"], "min_pnl_usdt": None if "session" not in self._loss_abs_min else str(self._loss_abs_min["session"])},
                                  "per_venue": {v: {"limit_usdt": L["loss_stop_abs"]["per_venue_usdt"].get(v), "min_pnl_usdt": None if v not in self._loss_abs_min else str(self._loss_abs_min[v])} for v in self.cfg.venues}}}
               if L.get("loss_stop_abs") else {}),
            **({"stressed_headroom_need_usdt": dict(sorted(self._stressed_need.items())), "stressed_move_bps": (L.get("margin_warning") or {}).get("stressed_move_bps"), "stressed_label": "ASSUMED"}
               if (L.get("margin_warning") or {}).get("stressed_move_bps") is not None else {}),
            "clock_gate": None if self.clock_gate is None else {"replay": self.clock_gate.replay, "measurement": None if self.clock_gate.measurement is None else {
                "offset_ms": self.clock_gate.measurement.offset_ns / 1e6, "uncertainty_ms": self.clock_gate.measurement.uncertainty_ns / 1e6, "source": self.clock_gate.measurement.source},
                **({"offset_limit": self.clock_gate.report()} if self.clock_gate.max_offset_ns is not None else {})},
            "state_changes": list(self.limit_events),
        }

    # ---- W1 feed health (owner 17 Nov). Observation unless an action switch is on; built only when the profile has a `feed_health` block (v1_11 onward), so every earlier profile is byte-identical.
    # One FEED_HEALTH_STATE ledger event per transition (venue, stream, previous, state, cause, own_lag); a worsening carries the alert context. Two actions, both `none` unless the profile says
    # otherwise and both waiting for an owner decision: `block_new_quotes_on` (no new quotes while any feed is at or above the level; hedges, unwinds and cancels are never held) and
    # `withdraw_quotes_on` (at a transition to that level or worse, every resting maker quote is withdrawn, once per transition).
    # ---- W6 (owner decision 5, 16 Nov): dislocation episodes, NOTIFY-ONLY. Built only when the profile has the `dislocation` block (every earlier profile: nothing, byte-identical). The monitor reads
    # the books, the feed-health monitor and the clock read-only; nothing reads its episodes back (no quote, hedge, risk or kill-switch decision), and it writes nothing to the ledger.
    def _init_dislocation(self, cfg: dict | None) -> None:
        self.dislocation = None
        self._dislocation_flags: tuple = ()
        every_pair = cfg is not None and cfg.get("pairs") == "every_pair" and len(self.cfg.venues) > 2      # K3B phase 2 step 4 (owner 2 Dec, OFF): one monitor per venue pair
        if cfg is None or (len(self.cfg.venues) != 2 and not every_pair):
            return
        from .cross_venue import DislocationMonitor, DislocationPairs
        from .fees import Liquidity
        taker = {v: float(self.cfg.instruments.fee_bps(v, self.cfg.instrument_id, Liquidity.TAKER)) for v in self.cfg.venues}
        self.dislocation = (DislocationPairs if every_pair else DislocationMonitor)(tuple(self.cfg.venues), cfg, taker_bps=taker)

    def _dislocation_health(self) -> dict:
        fh = self.feed_health
        clock = getattr(getattr(self.time_monitor, "host_clock", None), "state", None)
        return {"feed_health_monitor": fh is not None, "feed_not_healthy": fh is not None and fh.worst()[0] != "HEALTHY", "clock_not_synced": clock == "UNSYNCED",
                "own_lag": bool(fh is not None and fh.own_lag_active), "feed_delayed": "FEED_DELAYED" in self._dislocation_flags}

    def _dislocation_after_book(self, event: MarketEvent, flags: tuple = ()) -> None:
        self._dislocation_flags = tuple(flags)
        books = {venue: self.books[(venue, self.cfg.instrument_id)] for venue in self.cfg.venues}
        self.dislocation.observe(books, event.venue, event.receive_ts_ns, self._dislocation_health)

    def dislocation_report(self, now_ns: int | None = None) -> dict:
        if self.dislocation is None:
            return {}
        if now_ns is not None and self.dislocation.open is not None:
            books = {venue: self.books[(venue, self.cfg.instrument_id)] for venue in self.cfg.venues}
            self.dislocation.finish(now_ns, books, self._dislocation_health)
        return self.dislocation.report()

    _own_lag_hedge: str | None = None

    def _init_feed_health(self, cfg: dict | None) -> None:
        self.feed_health: FeedHealthMonitor | None = None
        self._feed_health_cfg = cfg
        self.feed_health_counters: dict[str, int] = {}
        own_lag = None if cfg is None else cfg["actions"].get("own_lag")
        self._own_lag_hedge = own_lag if own_lag in OWN_LAG_HEDGE_VENUE_ACTIONS else None      # 12 Dec C2: the action reads the hedge venue's lag; None (every profile) = as before
        if cfg is None:
            return
        ms = lambda key: int(cfg[key] * 1_000_000)
        self.feed_health = FeedHealthMonitor(FeedHealthPolicy(ms("delay_degraded_ms"), ms("delay_unsafe_ms"), ms("silence_degraded_ms"), ms("silence_unsafe_ms"), ms("own_lag_ms"), int(cfg["recover_s"] * 1e9),
                                                              burst_window_ns=ms("burst_window_ms"), burst_count=int(cfg["burst_count"])), self.time_monitor.host_clock)

    def _feed_health_observe(self, venue: str, instrument_id: str, stream: str, receive_ts_ns: int, now: int, corrected_delay_ns: int | None, check_silence: bool = True) -> None:
        rows = self.feed_health.observe(venue, instrument_id, stream, receive_ts_ns=receive_ts_ns, now_ns=now, corrected_delay_ns=corrected_delay_ns, check_silence=check_silence)
        if rows:
            self._feed_health_changed(rows, now)

    def feed_health_trade(self, trade: TradeEvent, now: int) -> None:
        """The trade stream's delay and rate (its silence is not a fault: nobody may be trading). Called by on_trade and by the simulated venue feeder."""
        exchange = getattr(trade, "exchange_ts_ns", None)
        self._feed_health_observe(trade.venue, trade.instrument_id, "trade", trade.receive_ts_ns, now,
                                  None if not exchange else trade.receive_ts_ns - exchange - (self.time_monitor.clock_offset_estimate_ns or 0), check_silence=False)

    def _feed_health_changed(self, rows: list, now: int) -> None:
        if not rows:
            return
        order = {"HEALTHY": 0, "DEGRADED": 1, "UNSAFE": 2}
        actions = self._feed_health_cfg["actions"]
        withdraw_level = actions["withdraw_quotes_on"]
        hedge_venues = self._hedge_venues()
        for row in rows:
            worse = order[row["state"]] > order[row["previous"]]
            self.feed_health_counters[f"to_{row['state']}"] = self.feed_health_counters.get(f"to_{row['state']}", 0) + 1
            self.ledger.record("FEED_HEALTH_STATE", now, venue=row["venue"], instrument_id=row["instrument_id"], stream=row["stream"], previous=row["previous"], state=row["state"], cause=row["cause"],
                               own_lag=row["own_lag"], **(self.alert_context(now) if worse else {}))
            # owner 16 Nov (d): DEGRADED withdraws only on the hedge venue's feed when the scope says so; UNSAFE on ANY feed cancels every resting quote (and new ones pause through the block)
            in_scope = actions.get("withdraw_quotes_scope", "any") == "any" or row["venue"] in hedge_venues
            by_level = withdraw_level != "none" and order[row["state"]] >= order[withdraw_level] and in_scope
            by_unsafe = actions.get("unsafe", "none") == "cancel_quotes_and_pause" and row["state"] == "UNSAFE"
            if worse and (by_level or by_unsafe):
                withdrawn = 0
                for plan in list(self.oms.live_plans()):
                    for child in plan.children:
                        if child.post_only and child.order_role == "PRIMARY" and child.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL) and child.quantity - child.filled_quantity > 0:
                            if self.oms.withdraw_quote(child.order_id, now, f"feed_health:{row['state']}:{row['venue']}:{row['stream']}", None):
                                withdrawn += 1
                self.quotes_withdrawn += withdrawn
                self.feed_health_counters["quotes_withdrawn_by_feed_health"] = self.feed_health_counters.get("quotes_withdrawn_by_feed_health", 0) + withdrawn
                self.feed_health_counters["withdraw_actions"] = self.feed_health_counters.get("withdraw_actions", 0) + 1

    def _hedge_venues(self) -> set:
        return {v for v in self.cfg.venues if v not in self.maker_venues} if self.maker_venues else set(self.cfg.venues)

    def _own_lag_behind(self, venue: str) -> bool:
        """12 Dec C2: is our processing of this venue's book more than own_lag_ms behind? Live (and a replay with timing.host_queue): the wait of the oldest frame not handled yet, read now; without
        such a source the lag of the venue's last handled book message."""
        lag = self._feed_lag(venue)["lag_ns"]
        return (self.feed_health.own_lag_book_ns.get(venue, 0) if lag is None else lag) > self.feed_health.policy.own_lag_ns

    def _withdraw_for_own_lag(self, now: int) -> None:
        """12 Dec C2 (feed_health.actions.own_lag withdraw_quotes): every resting maker quote that would be hedged on a venue whose book is behind is withdrawn. Hedges, unwinds and exits are never held."""
        behind = {v for v in self._hedge_venues() if self._own_lag_behind(v)}
        if not behind:
            return
        for plan in list(self.oms.live_plans()):
            if plan.state == PlanState.CLOSED:
                continue
            for child in plan.children:
                venue = self._other_leg(plan, child)
                if venue in behind and child.post_only and child.order_role == "PRIMARY" and child.state in (OrderState.ACKNOWLEDGED, OrderState.PARTIAL) and child.quantity > child.filled_quantity:
                    if self.oms.withdraw_quote(child.order_id, now, f"feed_health:own_lag:{venue}", None):
                        self.quotes_withdrawn += 1
                        self.feed_health_counters["quotes_withdrawn_by_own_lag"] = self.feed_health_counters.get("quotes_withdrawn_by_own_lag", 0) + 1

    @staticmethod
    def _other_leg(plan, child) -> str:
        o = plan.opportunity
        return o.sell_venue if child.venue == o.buy_venue else o.buy_venue

    def _feed_health_blocks(self, now: int) -> bool:
        actions = self._feed_health_cfg["actions"]
        if actions.get("own_lag", "none") == "no_new_quotes" and self.feed_health.own_lag_active:           # owner 16 Nov (d): our own processing is behind: throttle, no new quotes
            self.feed_health_counters["signals_blocked_by_own_lag"] = self.feed_health_counters.get("signals_blocked_by_own_lag", 0) + 1
            return True
        if self._own_lag_hedge is not None and any(self._own_lag_behind(v) for v in self._hedge_venues()):     # 12 Dec C2 (OFF): the hedge venue's book is behind, whatever the other feeds say
            self.feed_health_counters["signals_blocked_by_own_lag"] = self.feed_health_counters.get("signals_blocked_by_own_lag", 0) + 1
            return True
        level = actions["block_new_quotes_on"]
        if actions.get("unsafe", "none") == "cancel_quotes_and_pause" and level == "none":
            level = "UNSAFE"                                                                                   # UNSAFE pauses new quotes even with no block level of its own
        if level == "none":
            return False
        worst, _where = self.feed_health.worst()
        order = {"HEALTHY": 0, "DEGRADED": 1, "UNSAFE": 2}
        if order[worst] >= order[level]:
            self.feed_health_counters["signals_blocked_by_feed_health"] = self.feed_health_counters.get("signals_blocked_by_feed_health", 0) + 1
            return True
        return False

    def feed_health_report(self, now_ns: int | None = None) -> dict[str, Any]:
        return {"label": "OBSERVATION unless an action below is not 'none'", "actions": dict(self._feed_health_cfg["actions"]), "feed_delayed_ms": self._feed_health_cfg["feed_delayed_ms"],
                "counters": dict(sorted(self.feed_health_counters.items())), **self.feed_health.report(now_ns)}

    def _count_reprice(self, key: str) -> None:
        self.reprice_counters[key] = self.reprice_counters.get(key, 0) + 1

    def _reprice_quotes(self, now_ns: int) -> None:
        """S0 controller, per resting quote, in this order: (a) quote validity has already withdrawn what lost its edge (a quote with a cancel in flight is not offered here); (b) the strategy's target for the quote at the
        CURRENT hedge-venue VWAP for its size, the layer's decide_reprice (stickiness band, min_interval, the 15 s lifetime stays the OMS backstop), then amend first through the OMS, cancel-and-replace as the fallback
        (the OMS sends NOTHING in place of a cancelled quote: the replacement is a fresh signal through the quote-validity and risk-gate checks); (c) else keep. A request is a REQUEST: the quote counts as repriced only
        when the OMS sees the venue's confirmation (a replacement order live); until then the old order is live at the old price and its fills count (oms.request_amend, AMEND_PENDING)."""
        cfg = self._reprice_cfg
        if not cfg.enabled:
            return
        from .ems.tactics.passive import AMEND, CANCEL, CANCEL_REPLACE, RepriceState, after_amend_rejected, decide_reprice
        now = now_ns / 1_000_000_000
        for strategy in self.strategies:
            hook = getattr(strategy, "quote_targets", None)
            if hook is None:
                continue
            for c in hook(self.books, now_ns):
                pid = c["parent_id"]
                st = self._reprice_states.get(pid)
                if st is None:
                    st = self._reprice_states[pid] = RepriceState(quote_start_ts=now)
                if c["hedge_px"] > 0:
                    st.observe_hedge(cfg, now, c["hedge_px"])
                pending = self._reprice_pending.pop(pid, None)
                if pending is not None:                             # the quote is offered again: the request resolved (a confirmed amend shows as a NEW order id, a rejected or refused one as the SAME id)
                    st.pending = False
                    if pending[0] == c["order_id"] and pending[1] == "AMEND":
                        self._count_reprice("amend_not_effective_same_order_live")
                        d = after_amend_rejected(cfg, c["target"], False)           # never resend the same amend blindly: the target is read again and the answer is cancel or a fresh replace
                        if d.action == CANCEL:
                            self._cancel_for_reprice(c, now_ns, "amend_rejected_no_target")
                        else:
                            self._cancel_for_reprice(c, now_ns, "amend_rejected")
                        continue
                    if pending[0] != c["order_id"]:
                        self._count_reprice("amends_confirmed")
                if c["why"] in ("stale_hedge_touch", "no_hedge_price"):
                    self._count_reprice("hold_" + c["why"])             # never act on a touch we cannot trust
                    continue
                if c["target"] is None and c.get("validity_checked"):
                    # quote validity ran first on this very update and left the quote standing: its CURRENT price still clears the edge (within the hysteresis). No price clears at the target's depth (a quote that
                    # rests ON the touch has none: a deeper price sits behind the queue where the S1 table predicts a larger move), so there is nothing to move it to: keep it. Without validity (v1_9 with S0 alone) a quote
                    # with no target is cancelled as the rule says.
                    self._count_reprice("hold_no_target_but_valid")
                    continue
                d = decide_reprice(cfg, c["side"], c["price"], c["target"], now, st, c["queue_ahead"])
                if d.action == "HOLD":
                    self._count_reprice("hold_" + d.reason)
                elif d.action == CANCEL:
                    self._cancel_for_reprice(c, now_ns, d.reason)
                elif d.action == CANCEL_REPLACE:
                    if self.amend_guard_state is not None:
                        self._count_reprice("amend_guard_cancel_instead")          # labelled: the amend is refused with real orders until the two proofs are recorded
                    self._cancel_for_reprice(c, now_ns, d.reason)
                else:
                    self._amend_for_reprice(c, st, now, now_ns, d)

    def _cancel_for_reprice(self, c: dict, now_ns: int, reason: str) -> None:
        if self.oms.withdraw_quote(c["order_id"], now_ns, "reprice:" + reason, None):
            self._count_reprice("cancels_" + reason)
            self.quotes_withdrawn += 1

    def _amend_for_reprice(self, c: dict, st, now: float, now_ns: int, d) -> None:
        if not self.router.quote_has_room(c["venue"], c["instrument_id"], now_ns):       # an amend is quote-tier traffic (at most quote_share of each window, quote_min_free left free): skipped, never queued; cancels and hedges are never refused
            self._count_reprice("amend_skipped_rate_limit")
            return
        if self._limits is not None and not self._order_rate_ok(c["venue"], now_ns, "amend"):
            self._count_reprice("amend_skipped_order_rate")     # owner 16 Nov (A1): skipped, never queued; the controller asks again on the next book update
            return
        new_price = Decimal(repr(round(d.price, 10)))
        tick = self.oms.instruments.get(c["venue"], c["instrument_id"], now_ns).tick_size
        if new_price % tick:                                         # the target is a float price: onto the venue's grid without loosening it (a bid rounds down, an ask up). Found by case 2i on v1_10: the first amend of the arb on the capture was refused 'price violates tick'
            from .ems.layer import limit_on_grid
            new_price = limit_on_grid(c["side"], new_price, tick)
            self._count_reprice("amend_price_snapped_to_tick")
        outcome = self.oms.request_amend(c["order_id"], new_price, now_ns, "reprice:" + d.reason)
        st.last_request_ts = now
        if outcome == "REQUESTED":
            st.pending = True
            st.reprices += 1
            self._reprice_pending[c["parent_id"]] = (c["order_id"], "AMEND")
            self._count_reprice("amend_requests")
        elif outcome == "FALLBACK_CANCEL":
            st.pending = True
            self._reprice_pending[c["parent_id"]] = (c["order_id"], "CANCEL")
            self._count_reprice("amend_fallback_cancel")
        else:
            self._count_reprice("amend_" + outcome.replace(":", "_").lower())          # REFUSED:<why>: counted, never retried blindly (min_interval holds the next one)
            if outcome == "REFUSED:journal_save_failed" and d.reason == "adverse_move":          # 23 Dec (F4a): no amend leaves in an outage, and a quote the hedge venue moved against is stale: it is withdrawn
                self._cancel_for_reprice(c, now_ns, d.reason)

    # Phase 3 B4 (owner 21 Nov): the as-of inputs of a shadow route record. Each eligibility check names where it was read; a check this session cannot read is None (NOT_EVALUABLE) and is passed only
    # when it is listed in `not_evaluable_passes`, which the record carries. Cost terms with no reader here are None and are listed as not evaluable by the score.
    ROUTE_NOT_EVALUABLE_PASSES = ("account_confirmed", "position_mode_ok", "margin_reserved")

    def route_inputs(self, *, role: str, side: str | None, qty: float | None, now_ns: int | None, rooms: dict[str, bool] | None = None) -> dict:
        """B1/B2 inputs for every venue in both roles and every ordered (rest, hedge) pair, from this session's books, fee schedule, rate limiter, feed health and positions. `role`, `side`: the leg
        being decided (`rest` = the passive primary, whose side is `side`; `hedge` = the hedge, whose side is `side`, so the resting side is the opposite). Read-only.
        `rooms` (31 Dec, oms.hedge_records_after_send): each venue's room for a quote as it was before the hedge was handed over; None = asked now."""
        from .ems.venue_selector import RouteCost, VenueRoleState
        from .fees import Liquidity
        inst = self.cfg.instrument_id
        rest_side = side if role == "rest" else ("sell" if side == "buy" else "buy")
        hedge_side = "sell" if rest_side == "buy" else "buy"
        q = Decimal(str(qty or 0))
        now_ns = int(now_ns or 0)
        base = self._base_by_venue()
        cap = float(self._gate_limits().venue_cap)
        venues = tuple(self.cfg.venues)
        evaluate = bool((getattr(self.cfg, "sor", None) or {}).get("route_checks"))      # Build instructions of 7 Dec, Step 1b (OFF): the three checks passed unevaluated and the pair owner are read
        pair_legs = self.oms.pair_positions(inst) if evaluate else {}
        margin_rows = {row.venue: row for row in getattr(self._margin_last, "venues", ())} if evaluate else {}

        def book(v):
            return self.books.get((v, inst))

        def touch(v, s):                                            # the price a taker on side s starts at (a buy takes the best ask)
            b = book(v)
            if b is None or not b.bids or not b.asks:
                return None
            return b.best_ask if s == "buy" else b.best_bid

        def checks(v, r):
            s = rest_side if r == "rest" else hedge_side
            b = book(v)
            out, src = {}, []
            try:
                spec = self.cfg.instruments.get(v, inst, now_ns)
                out["contract_permitted"] = spec.status == "TRADING"
            except Exception:
                spec, out["contract_permitted"] = None, False
            src.append(("contract_permitted", "instrument master status"))
            fh = self.feed_health.state(v, inst) if self.feed_health is not None else None
            out["feed_healthy"] = b is not None and b.state == BookState.VALID and fh != "UNSAFE"
            src.append(("feed_healthy", "book state VALID" + (" and feed health not UNSAFE" if self.feed_health is not None else " (no feed-health monitor)")))
            px = touch(v, s)
            if spec is not None and px is not None and q > 0:
                out["lot_tick_notional_ok"] = q >= spec.min_quantity and q % spec.quantity_step == 0 and q * px >= spec.min_notional
            src.append(("lot_tick_notional_ok", "instrument master minimum, step and minimum notional at the touch"))
            signed = float(q) if s == "buy" else -float(q)
            out["inventory_ok"] = abs(base.get(v, 0.0) + signed) <= cap + 1e-12
            src.append(("inventory_ok", "position on the venue plus this leg against the gate's venue cap"))
            out["message_budget_ok"] = (bool(self.oms.router.quote_has_room(v, inst, now_ns)) if rooms is None else rooms[v]) if r == "rest" else True
            src.append(("message_budget_ok", "router quote share of the rate-limit window (read-only)" if r == "rest" else "a hedge keeps the whole rate-limit window"))
            out["pair_owner_ok"] = True
            src.append(("pair_owner_ok", "only opening primaries and hedges are recorded; a reducing order keeps its venue"))
            if evaluate:
                # Step 1b: a check whose input is missing stays None; with not_evaluable_passes empty (below) `eligible` then refuses the venue with <code>:NOT_EVALUABLE.
                held = Decimal(str(base.get(v, 0.0)))
                reduces = q > 0 and held != 0 and (held > 0) != (s == "buy")                 # the leg takes the venue's position toward zero
                facts = (self.account_facts or {}).get(v)
                if facts is not None:
                    out["account_confirmed"] = True
                    if facts.get("position_mode") is not None:
                        out["position_mode_ok"] = str(facts["position_mode"]).upper() == "ONE_WAY"
                src += [("account_confirmed", "the start-up account verification row of the venue (none in a replay)"), ("position_mode_ok", "position_mode of that row is ONE_WAY")]
                row, vc = margin_rows.get(v), (self.margin_config.venues.get(v) if self.margin_config is not None else None)
                schedule = vc.tiers.get(inst) if vc is not None else None
                if reduces and q <= abs(held):
                    out["margin_reserved"] = True
                elif row is not None and row.margin_enabled and row.available_margin is not None and schedule is not None and px is not None and q > 0:
                    before, after = schedule.initial(row.gross_notional), schedule.initial(row.gross_notional + q * px)
                    out["margin_reserved"] = after is not None and before is not None and row.available_margin >= after - before
                src.append(("margin_reserved", "a reducing leg needs none; else free margin at the last margin evaluation against the leg's extra initial margin at the touch (tier table)"))
                if reduces:
                    mine = sum((abs(leg.get(v, Decimal("0"))) for leg in pair_legs.values() if leg.get(v, Decimal("0")) != 0 and (leg.get(v, Decimal("0")) > 0) == (held > 0)), Decimal("0"))
                    out["pair_owner_ok"] = mine >= min(q, abs(held))
                src[next(i for i, x in enumerate(src) if x[0] == "pair_owner_ok")] = ("pair_owner_ok", "a leg that adds is free; a reducing leg needs the open pairs (oms.pair_positions) to hold that quantity on this venue")
            rh = self._route_health
            if rh is not None:                                      # batch 6 (EMS #1): the venue's last answers; fewer than min_answers = not judged (passes, and the source says so)
                st = self.oms.venue_health_stats(v)
                thin = st["answers"] < rh["min_answers"]
                out["ack_delay_ok"] = True if thin or st["ack_p50_ms"] is None else st["ack_p50_ms"] <= rh["ack_ms_max"]
                out["reject_rate_ok"] = True if thin else st["reject_rate"] <= rh["reject_rate_max"]
                out["health_evaluated"] = True
                why = f"{st['answers']} answers" + (f" (< {rh['min_answers']}: not judged, passes)" if thin else f", median {st['ack_p50_ms']} ms, rejected {st['reject_rate']}")
                src += [("ack_delay_ok", f"the venue's last {rh['window']} first answers (oms.venue_health_stats): {why}; bound {rh['ack_ms_max']} ms"),
                        ("reject_rate_ok", f"the same answers: rejected share against {rh['reject_rate_max']}")]
            return VenueRoleState(v, r, **out, sources=tuple(src))

        def bps(x):
            return None if x is None else float(x)

        states = [checks(v, r) for v in venues for r in ("rest", "hedge")]
        fees = self.cfg.instruments.fee_schedule
        costs = []
        for rv in venues:
            for hv in venues:
                if rv == hv:
                    continue
                slip = None
                hb, start = book(hv), touch(hv, hedge_side)
                if hb is not None and start is not None and q > 0:
                    limit = Decimal("Infinity") if hedge_side == "buy" else Decimal(0)
                    filled, vwap = hb.walk(Side.BUY if hedge_side == "buy" else Side.SELL, q, limit)
                    if filled >= q and start > 0:
                        slip = float((vwap - start) / start * 10_000) * (1 if hedge_side == "buy" else -1) + 0.0      # >= 0: what the walk costs against the touch (+ 0.0: no -0.0)
                fin = self._route_financing_bps(rv, hv, rest_side, inst, now_ns) if (getattr(self.cfg, "sor", None) or {}).get("route_financing") else None
                costs.append(RouteCost(rv, hv, {"maker_bps": bps(fees.raw_rate_bps(rv, inst, Liquidity.MAKER, now_ns)), "hedge_taker_bps": bps(fees.raw_rate_bps(hv, inst, Liquidity.TAKER, now_ns)),
                                                "hedge_slippage_bps": slip, "adverse_bps": None, "miss_cost_bps": None, "latency_drift_bps": None, "funding_bps": fin["funding_bps"] if fin else None,
                                                "capital_bps": None, "tail_risk_bps": None, "residual_risk_bps": None, **({"borrow_bps": fin["borrow_bps"]} if fin else {})},
                                       {"maker_bps": "fee schedule (configured rate)", "hedge_taker_bps": "fee schedule (configured rate)",
                                        "hedge_slippage_bps": "VWAP walk of the hedge venue's book for the size against its touch (None: too thin or no book)", **(fin["sources"] if fin else {})}))
        context = {"rest_side": rest_side, "qty": float(q), "execution_mode": self.execution_mode.value,
                   "not_evaluable_label": ("sor.route_checks: account, position mode, margin reservation and pair owner are evaluated; a check with no input refuses the venue" if evaluate else
                                           "account, position mode and margin reservation have no reader for a counterfactual route here: passed and listed (not_evaluable_passes)")}
        extra = {}
        pol = self.oms.hedge_policy
        if getattr(pol, "cost_estimate", "off") == "record":     # Build instructions of 7 Dec, Step 5c (record only): the estimate per hedge venue, outside the terms, so no route total changes
            walk = {c.hedge: c.terms["hedge_slippage_bps"] for c in costs}
            est = {}
            for hv in venues:
                got = (pol.cost_table.row_for(q, "all", hv, now_s=now_ns / 1e9, max_age_s=pol.cost_table_max_age_s) if pol.cost_table is not None
                       else {"arrival_bps": {"missing": "no arrival-cost table is configured"}, "confidence": "insufficient"})
                est[hv] = {"static_walk_bps": walk[hv] if walk.get(hv) is not None else {"missing": "the hedge venue's book cannot fill the size (or no book)"}, **got,
                           "impact_bps": {"missing": "no impact curve is read on the hedge path (build instructions Step 12 fits one)"},
                           "latency_used_s": ({"value": pol.latency_s, "status": "assumed"} if pol.latency_s > 0 else {"missing": "execution.hedge.latency_s is not set"})}
            extra = {"hedge_cost_estimate": est}
        if role == "hedge" and getattr(self.oms, "hedge_plan_now", None) is not None:      # Step 7b: the plan choice of the hedge chain being routed now (candidates, scores, winner, and the books they were scored on)
            extra = {**extra, "hedge_plan": self.oms.hedge_plan_now}
        return {"states": states, "costs": costs, "not_evaluable_passes": () if evaluate else self.ROUTE_NOT_EVALUABLE_PASSES, "context": context, **extra}

    def _route_financing_bps(self, rv: str, hv: str, rest_side: str, inst: str, now_ns: int) -> dict:
        """SOR AND DESK ORDER (owner 5 Dec) part 3 (switch sor.route_financing, OFF): the funding and borrow terms of the route (rest rv, hedge hv) over `holding_s` (ASSUMED, profile).
        Funding: the last rate known at now_ns per venue (a predicted rate published by now, else the last SETTLED rate at or before now: never a later settlement), long pays +rate, short pays
        -rate, scaled by holding / the venue's funding interval; None when a venue has no rate or no schedule. Borrow: a SPOT sell leg pays its borrow line's rate per interval over the holding
        (the whole leg counted as borrowed: conservative, inventory not netted); 0 when no leg sells spot; None when a spot sell leg has no borrow line."""
        hold_s = float((self.cfg.sor.get("route_financing") or {}).get("holding_s", 3600.0)) if isinstance(self.cfg.sor.get("route_financing"), dict) else 3600.0
        long_v, short_v = (rv, hv) if rest_side == "buy" else (hv, rv)

        def rate(v):
            spec = self.funding.specs.get((v, inst))
            if spec is None or spec.interval_ns <= 0:
                return None
            pred = self.funding.rates.predicted.get((v, inst))
            if pred is not None and (pred.asof_ns or 0) <= now_ns:
                return float(pred.rate), spec.interval_ns
            past = [r for (rv_, ri, ts), r in self.funding.rates.realized.items() if rv_ == v and ri == inst and ts <= now_ns]
            return (float(max(past, key=lambda r: r.funding_ts_ns).rate), spec.interval_ns) if past else None

        rl, rs = rate(long_v), rate(short_v)
        funding = None if rl is None or rs is None else (rl[0] * hold_s * 1e9 / rl[1] - rs[0] * hold_s * 1e9 / rs[1]) * 1e4
        borrow, src = 0.0, "no leg sells spot"
        sell_v = short_v
        spec = self.cfg.instruments.get(sell_v, inst, now_ns)
        if getattr(spec, "product_type", "") == "SPOT":
            asset = self.ledger.asset_resolver(sell_v, inst)[0]
            line = self.borrow.lines.get((sell_v, asset))
            borrow = None if line is None else float(line.rate_at(now_ns)) * hold_s * 1e9 / line.interval_ns * 1e4
            src = f"borrow line {sell_v}/{asset}" if line is not None else f"no borrow line {sell_v}/{asset}"
        return {"funding_bps": funding, "borrow_bps": borrow,
                "sources": {"funding_bps": f"last known funding rate at decision time, long {long_v} short {short_v}, over {hold_s:g} s (ASSUMED holding)", "borrow_bps": src}}

    def _layer_limits(self):
        """The limits of the layer's reservation gate: the session's own gate limits, so the base ceiling is one rule (E0 step (c))."""
        from .ems.risk import RiskLimits as LayerLimits
        gl = self._gate_limits()
        return LayerLimits(venue_cap=gl.venue_cap, net_ceiling=gl.net_ceiling + gl.fill_headroom)

    def _hedge_gate_observe(self, child: ChildOrder, ts_ns: int) -> None:
        """E0 step (c): a hedge child is evaluated against the risk gate and NEVER blocked (a refused hedge would leave naked exposure): the reasons it would have been refused are counted and logged."""
        decision = self.gate_child(GateChild("HEDGE", "IOC_CAPPED", child.venue, child.side.value.lower(), float(child.quantity), child.order_id, limit_price=float(child.limit_price)))
        if decision.allowed:
            return
        self.hedge_gate_would_refuse[decision.reason] = self.hedge_gate_would_refuse.get(decision.reason, 0) + 1
        self.ledger.record("RISK_GATE_WOULD_REFUSE", ts_ns, role="HEDGE", reason=decision.reason, detail=decision.detail, venue=child.venue, side=child.side.value.lower(),
                           quantity=str(child.quantity), never_blocked=True)

    def _gate_limits(self) -> GateLimits:
        if self.gate_limits is not None:
            return self.gate_limits
        cap = float(self.oms.risk.limits.max_position_base)      # the profile config puts the net ceiling plus the fill headroom here
        return GateLimits(net_ceiling=cap, fill_headroom=0.0, venue_cap=cap, band_bps=float(self.oms.residual_policy.unwind_price_slippage_bps))

    def _risk_gate_allows(self, opportunity: Opportunity, maker_venue: str | None, now_ns: int, side: str | None = None) -> bool:
        """The pre-send gate for the new-risk (maker) leg of an opportunity. `count`: evaluate and log what it would refuse, send anyway; `enforce`: refuse. (The hedge children are the OMS's and the
        execution layer's: they reach the same rule through `gate_child`, wired in E0 step (c).) `side` (11 Dec, a one-leg child: both venues of the record are the same): the child's side."""
        venue = maker_venue or opportunity.buy_venue
        buy = (side == "buy") if side is not None else venue == opportunity.buy_venue
        price = opportunity.buy_price if buy else opportunity.sell_price
        child = GateChild("PRIMARY", "PASSIVE", venue, "buy" if buy else "sell", float(opportunity.quantity), opportunity.opportunity_id, limit_price=float(price))
        decision = self.gate_child(child)
        if decision.allowed:
            return True
        self.gate_counts[decision.reason] = self.gate_counts.get(decision.reason, 0) + 1
        enforced = self.risk_gate_mode == "enforce"
        self.ledger.record("RISK_GATE_REFUSED" if enforced else "RISK_GATE_WOULD_REFUSE", now_ns, opportunity_id=opportunity.opportunity_id, reason=decision.reason, detail=decision.detail,
                           venue=venue, side=child.side, quantity=child.qty)
        if enforced:
            self._dispatch_stop = f"risk_gate:{decision.reason}"
        return not enforced

    def gate_child(self, child: GateChild):
        """Evaluate one child order against the session's state: the breaker, the reachable exposure (filled + resting primary orders + hedge children in UNKNOWN), the limits, the bands from the touch."""
        resting: dict[tuple[str, str], float] = {}
        unknown: dict[tuple[str, str], float] = {}
        for plan in self.oms.live_plans():
            for order in plan.children:
                if order.state not in LIVE_ORDER_STATES and order.state.value != "TIMED_OUT":      # TIMED_OUT = UNKNOWN: it may still be live at the venue, so it counts
                    continue
                kind = unknown if order.state.value == "TIMED_OUT" else resting if order.order_role == "PRIMARY" else None
                if kind is not None:
                    key = (order.venue, order.side.value.lower())
                    kind[key] = kind.get(key, 0.0) + float(order.quantity - order.filled_quantity)
        touch, mid = {}, {}
        for venue in self.cfg.venues:
            book = self.books.get((venue, self.cfg.instrument_id))
            if book is not None and book.state == BookState.VALID and book.bids and book.asks:
                touch[venue] = (float(book.best_bid), float(book.best_ask))
                mid[venue] = (touch[venue][0] + touch[venue][1]) / 2
        ctx = GateContext(breaker_state=self.breaker.state() if self.breaker is not None else "OK",
                          exposure=ExposureView(filled=self._base_by_venue(), resting=resting, unknown=unknown), limits=self._gate_limits(), mid=mid, touch=touch)
        return gate_evaluate(child, ctx)

    def breaker_report(self) -> dict[str, Any]:
        return {"breaker": self.breaker.summary() if self.breaker is not None else None, "breaker_alarms": list(self.breaker_alarms), "signals_blocked_by_breaker": self.signals_blocked_by_breaker,
                **({"no_requote": {"withdrawn_by_validity": sum(getattr(s, "withdrawn_by_validity", 0) for s in self.strategies), "requote_blocked_after_withdraw": sum(getattr(s, "requote_blocked_after_withdraw", 0) for s in self.strategies)}}
                   if any(getattr(getattr(getattr(s, "strategy", None), "config", None), "requote_delay_after_withdraw_s", 0) > 0 for s in self.strategies) else {}),
                **({"close_withdraw": {"mode": "edge_closes_only", "label": "item 6 c: non-edge closing quotes are not withdrawn",
                                       "exempt_checks": sum(getattr(s, "withdraw_exempt_checks", 0) for s in self.strategies),
                                       "exempt_orders": sum(len(getattr(s, "withdraw_exempt_orders", ())) for s in self.strategies)}}
                   if any(getattr(getattr(getattr(s, "strategy", None), "config", None), "close_withdraw", "all") != "all" for s in self.strategies) else {}),
                **({"stale_quote_rule": {"mode": "entry_checks", "label": "C4: a resting quote is withdrawn when an entry check would refuse it now (thresholds = the entry's own)",
                                         "withdrawn_by_reason": dict(sorted(Counter(r for s in self.strategies for r, n in getattr(s, "stale_rule_withdrawals", {}).items() for _ in range(n)).items())),
                                         "withdrawn": sum(sum(getattr(s, "stale_rule_withdrawals", {}).values()) for s in self.strategies)}}
                   if any(getattr(getattr(getattr(s, "strategy", None), "config", None), "stale_quote_rule", "off") != "off" for s in self.strategies) else {}),
                **({"amend_guard": dict(self.amend_guard_state)} if self.amend_guard_state is not None else {}),
                **({"session_limits": self.limits_report()} if self._limits is not None else {}),
                **({"feed_health": self.feed_health_report(getattr(self, "last_event_ts_ns", None) or None)} if self.feed_health is not None else {}),
                **({"hedge_dust_carry": self.oms.dust_report(getattr(self.oms, "_last_execution_ts_ns", None),
                                                             **({"end_ns": getattr(self, "last_event_ts_ns", None) or None} if getattr(self.oms, "dust_aggregate", False) else {}))} if self.oms.dust_on else {}),
                **({"breaker_flatten": {"counters": dict(self.breaker_flatten_counters), "dust_events": list(self.breaker_dust_events), "dust_now": None if self._breaker_dust is None else {k: str(v) for k, v in self._breaker_dust.items()}}}
                   if (self.breaker_flatten_counters["dust_recorded"] or self.breaker_flatten_counters["unavailable_retries"]) else {}),
                "margin_price_paused": self.margin_price_paused, "signals_blocked_by_margin_price": self.signals_blocked_by_margin_price,
                "risk_gate_mode": self.risk_gate_mode, "risk_gate_refusals_by_reason": dict(sorted(self.gate_counts.items())),
                "layer_risk_mode": self.layer_risk_mode, "layer_route_mode": self.layer_route_mode, "hedge_gate_would_refuse_by_reason": dict(sorted(self.hedge_gate_would_refuse.items()))}

    @_one_save_per_message("market")
    def tick(self, now_ns: int) -> int:
        """Run due timers without a market event (live idle periods)."""
        steps = self.oms.advance_time(now_ns, self.books)
        if self.private_stream is not None:
            self.private_stream.step(now_ns)             # a reconnect gap closes once every owed query has answered
        self._notify_closed_plans()
        self._breaker_step(now_ns)
        if self._sor_parent_state in ("waiting", "open", "expiring"):
            self._sor_step(now_ns)
        if self._limits is not None:
            self._limits_step(now_ns)
        if self._session_state is not None:
            self._session_state_step(now_ns)
        if self.feed_health is not None:
            self._feed_health_changed(self.feed_health.tick(now_ns), now_ns)
        if self.flattening:
            self.flatten_strategies(now_ns)
        return steps

    def _sor_parent_setup(self, cfg) -> None:
        """The one-parent setup of sor.parent (validation, algo, caps, limits; the parent waits for its lookback). Step 13a: run once per parent of sor.parents, on that parent's fields."""
        if self.intent_observer is None or self.oms.dispatch_policy != DispatchPolicy.FILL_TRIGGERED:
            raise ValueError("sor.parent needs the execution layer (intent_journal) and fill-triggered dispatch (each maker fill hedged at once)")
        missing = {"side", "target_usd", "purpose", "duration_s", "lookback_s", "cost_band_bps"} - set(self._sor_parent_cfg)
        if missing:
            raise ValueError(f"sor.parent needs {sorted(missing)}")
        one_leg = self._sor_parent_cfg.get("one_leg", False)            # 11 Dec (owner: "One-leg parent orders"; absent = false = today's refusal below, unchanged)
        if not isinstance(one_leg, bool):
            raise ValueError("sor.parent.one_leg must be true or false (true: the parent buys or sells an outright quantity on one venue, no hedge leg; hedge_ratio 0 and an algo)")
        if one_leg:
            if float(self._sor_parent_cfg.get("hedge_ratio", -1.0)) != 0.0 or self._sor_parent_cfg.get("algo") is None:
                raise ValueError("sor.parent.one_leg needs hedge_ratio 0 and sor.parent.algo (twap or vwap): the parent sends its own one-leg slices (a strategy's package is a hedged pair)")
        elif float(self._sor_parent_cfg.get("hedge_ratio", -1.0)) != -1.0:     # owner 6 Dec (rethink): every increment is a hedged pair (one for one); a one-leg parent is not built
            raise ValueError("sor.parent.hedge_ratio must be -1.0: every increment is a hedged pair (the OMS hedges each fill one for one); a one-leg parent is not built")
        amend = self._sor_parent_cfg.get("amend")                   # Step 1g (7 Dec; absent = off): one change of the parent's target, at_s seconds after it opened (ExecutionLayer.retarget)
        if amend is not None and not (isinstance(amend, dict) and {"at_s", "target_usd"} <= set(amend) <= {"at_s", "target_usd", "increase"}
                                      and all(isinstance(amend[k], (int, float)) and not isinstance(amend[k], bool) for k in ("at_s", "target_usd"))
                                      and amend["at_s"] >= 0 and amend["target_usd"] > 0 and amend.get("increase", "refuse") in ("refuse", "admit")):
            raise ValueError("sor.parent.amend must be {at_s: >= 0, target_usd: > 0[, increase: refuse|admit]}: one change of the parent's target, applied once; absent = off. "
                             "increase admit (8 Dec gap 1g): a larger target passes the admission checks of a new parent for the time left (ExecutionLayer.admit_parent_increase)")
        algo = self._sor_parent_cfg.get("algo")                     # owner 5 Dec part 7 fix: the parent sends its own slices (absent = the part 2 path: strategy packages are the increments)
        if algo is not None:
            name = str(algo.get("name", ""))
            if name not in ("twap", "vwap"):
                raise ValueError(f"sor.parent.algo.name must be twap or vwap, got {name!r}")
            if not isinstance(algo.get("behind_ioc", False), bool):
                raise ValueError("sor.parent.algo.behind_ioc must be true or false (owner 5 Dec D4: a slice more than one behind takes as an IOC at the parent's price cap)")
            if name == "twap" and not int(algo.get("slices", 0)) >= 1:
                raise ValueError("sor.parent.algo twap needs slices >= 1")
            if name == "vwap" and algo.get("profile_sessions") is not None:
                # Build instructions of 7 Dec, Step 1g: the VWAP profile is loaded here from recorded EARLIER days (venue_selector.volume_profile reads them); the parent's open refuses a
                # profile that holds its own day (look-ahead). Absent = profile_shares given in the configuration, as before.
                if algo.get("profile_shares"):
                    raise ValueError("sor.parent.algo: give profile_shares or profile_sessions, not both")
                from .ems.venue_selector import volume_profile
                prof = volume_profile((), float(algo.get("bucket_s", 300.0)), sessions=list(algo["profile_sessions"]), instrument_id=cfg.instrument_id)
                algo = {**algo, "profile_shares": prof["shares"]}
                self._sor_profile = {k: prof[k] for k in ("days", "day_first", "day_last", "prints", "prints_per_venue", "funding_buckets")}
            if name == "vwap":
                shares, bs = algo.get("profile_shares"), float(algo.get("bucket_s", 300.0))
                if not shares or len(shares) != int(86400 // bs) or sum(float(x) for x in shares) <= 0:
                    raise ValueError("sor.parent.algo vwap needs profile_shares: one share per bucket of the UTC day (venue_selector.volume_profile over EARLIER days), bucket_s dividing the day")
            mv = str(algo.get("maker_venue", "") or next((v for v in self.maker_venues if v in (self._sor_parent_cfg.get("venues") or cfg.venues)), "")).upper()
            hv = "" if one_leg else (self._route_map.get(mv) or (next((v for v in cfg.venues if v != mv), "") if len(cfg.venues) == 2 else ""))
            if mv not in cfg.venues or not (hv or one_leg):
                raise ValueError(f"sor.parent.algo needs a maker venue of the session with a hedge venue (route map or the fixed pair), got {mv!r} -> {hv!r}")
            self._sor_algo = {**dict(algo), "maker_venue": mv, "hedge_venue": hv, **({"one_leg": True} if one_leg else {})}     # one_leg: the maker venue is the execution venue, no hedge venue
            router = algo.get("router")                             # owner 6 Dec ("build R"): absent / fixed = the fixed pair above; per_slice = the router picks each slice's route(s)
            if router not in (None, "fixed", "per_slice"):
                raise ValueError(f"sor.parent.algo.router must be fixed or per_slice, got {router!r}")
            if one_leg and router == "per_slice":
                raise ValueError("sor.parent.one_leg with algo.router per_slice is refused: the router's routes are pairs (rest venue, hedge venue)")
            if router == "per_slice":
                if self._dynamic_role:
                    raise ValueError("sor.parent.algo.router per_slice is refused under execution.routing.mode dynamic_role (one decider per slice)")
                rests = [str(v).upper() for v in (algo.get("rest_venues") or self.maker_venues)]
                if not self._route_map or len(rests) < 2 or any(v not in self._route_map for v in rests):
                    raise ValueError(f"sor.parent.algo.router per_slice needs the route map (execution.routing.hedge_venue_of, three or more venues) and at least two rest venues each mapped "
                                     f"to a hedge venue, got rest venues {rests} and map {self._route_map}")
                if set(rests) & {self._route_map[v] for v in rests}:
                    raise ValueError(f"sor.parent.algo.router per_slice: a venue may not be both a rest venue and a hedge venue (children would offset), got {rests} -> {self._route_map}")
                self._sor_algo["routes"] = [(v, self._route_map[v]) for v in rests]
            # owner 6 Dec ("fix all the open items ... follow Ariel's doc and SOR answers doc"): Ariel 7.1 defaults for an algo parent; each still settable
            for key in ("behind_ioc", "jitter"):
                if not isinstance(algo.get(key, True), bool):
                    raise ValueError(f"sor.parent.algo.{key} must be true or false")
            self._sor_algo["behind_ioc"] = bool(algo.get("behind_ioc", True))           # behind by more than one slice -> price-capped IOC (Ariel 7.1); false keeps the old rest
            ct = algo.get("child_tactic", "rest")                   # optimal-execution note of 8 Dec, S3 arm "chunks" (absent = rest, today): ioc sends every child as the behind path's
            if ct not in ("rest", "ioc"):                           # price-capped IOC; it changes what is sent, so TEST profiles only
                raise ValueError(f"sor.parent.algo.child_tactic must be rest or ioc, got {ct!r}")
            if ct == "ioc":
                TradingSession._sor_require_test_profile(cfg, "sor.parent.algo.child_tactic ioc")
            self._sor_algo["child_tactic"] = ct
            rules = algo.get("child_rules", "parent")
            if rules not in ("parent", "strategy"):
                raise ValueError(f"sor.parent.algo.child_rules must be parent or strategy, got {rules!r}")
            interval = float(self._sor_parent_cfg["duration_s"]) / int(algo["slices"]) if name == "twap" else float(algo.get("bucket_s", 300.0))
            age = algo.get("child_max_age_s", interval)
            if isinstance(age, bool) or not isinstance(age, (int, float)) or not float(age) > 0:
                raise ValueError("sor.parent.algo.child_max_age_s must be a number of seconds > 0 (default: one slice interval)")
            self._sor_algo["child_rules"], self._sor_algo["child_max_age_s"] = rules, float(age)
            from .ems.venue_selector import BEHIND_COST_MODES, BEHIND_NO_DEPTH_MODES       # user 7 Dec (items 9, 10, 11): the router's behind path; OFF (today) unless set
            for key, modes in (("behind_cost", BEHIND_COST_MODES), ("behind_no_depth", BEHIND_NO_DEPTH_MODES)):
                if key in algo and algo[key] not in modes:
                    raise ValueError(f"sor.parent.algo.{key} must be one of {modes}, got {algo[key]!r}")
                if key in algo and router != "per_slice":
                    raise ValueError(f"sor.parent.algo.{key} is read by the router only (router per_slice)")
            ps = algo.get("passive_seek")                           # Build instructions of 7 Dec, Step 11 (absent = off): shadow only; nothing sent changes
            if ps is not None:
                from .ems.venue_selector import PASSIVE_SEEK_KEYS
                nums = ("fill_prob", "wait_cost_bps", "favour_bps", "deadline_s")
                if (not isinstance(ps, dict) or set(ps) != set(PASSIVE_SEEK_KEYS) or ps["mode"] != "shadow"
                        or any(isinstance(ps[k], bool) or not isinstance(ps[k], (int, float)) or not math.isfinite(float(ps[k])) for k in nums)
                        or not 0.0 <= float(ps["fill_prob"]) <= 1.0 or float(ps["deadline_s"]) < 0.0):
                    raise ValueError("sor.parent.algo.passive_seek must be {mode: shadow, fill_prob: 0..1 (UNVALIDATED), wait_cost_bps, favour_bps, deadline_s: >= 0}; "
                                     "shadow is the only mode (the Step 11 gate needs own fills)")
            TradingSession._sor_adaptive_check(self, cfg, algo, interval)
            if rules == "parent":                                   # a parent's child follows the parent (Ariel 4.2 / 7.1 / 9; desk 9): no arb reprice or edge withdrawal, one slice of resting life
                self.oms.parent_child_lifetime_ns = int(round(float(age) * 1e9))
        desk = self._sor_parent_cfg.get("child_caps")               # Step 1a (owner 7 Dec): the desk's three market caps at dispatch; both numbers are the desk's, no default
        if desk is not None and child_caps_problem(desk):           # 10 Dec (plan gap row 2): shares and per-instrument / per-purpose overrides, optional; the base as before
            raise ValueError("sor.parent.child_caps must be {band_usd: > 0, printed_window_s: > 0[, printed_share, depth_share in (0, 1]][, overrides: [{instrument?, purpose?, values}]]} "
                             f"(the largest child in USD; the window of the printed-volume cap); absent = off: {child_caps_problem(desk)}")
        if not isinstance(self._sor_parent_cfg.get("admission_venue_room", False), bool):
            raise ValueError("sor.parent.admission_venue_room must be true or false (owner 6 Dec, Ariel 3: admission reduces a new entry to what the rest and hedge venues can hold)")
        if self._sor_parent_cfg.get("admission_limits"):            # owner 5 Dec D12 answer: one USD symbol cap per underlying, set in the profile (sor.symbol_cap_usd); no cap = refused, never "no cap"
            und = str(self._sor_parent_cfg.get("underlying") or str(cfg.instrument_id).split("-")[0]).upper()
            caps_usd = {str(k).upper(): v for k, v in dict((getattr(cfg, "sor", None) or {}).get("symbol_cap_usd") or {}).items()}
            if not isinstance(caps_usd.get(und), (int, float)) or isinstance(caps_usd.get(und), bool) or float(caps_usd[und]) <= 0:
                raise ValueError(f"sor.parent.admission_limits needs sor.symbol_cap_usd.{und} > 0 (USD, one cap per underlying; owner 5 Dec D12)")
            self._sor_parent_cfg["symbol_cap_usd"] = float(caps_usd[und])
        self.intent_observer.parent_mode = True
        self.oms.parent_of_plan = self.intent_observer.plan_parent                     # one dict: the observer writes it, the OMS's parent residual ledger reads it
        self.oms.purpose_of = self._sor_purpose_of
        sa = self._sor_parent_cfg.get("start_after_s", 0.0)            # Step 8b (7 Dec; absent = 0 = unchanged): the parent's lookback starts start_after_s after the first print it sees (a window inside a recording)
        if isinstance(sa, bool) or not isinstance(sa, (int, float)) or not math.isfinite(float(sa)) or float(sa) < 0.0:
            raise ValueError(f"sor.parent.start_after_s must be a finite number of seconds, 0 or more (got {sa!r})")
        self._sor_start_after_ns, self._sor_anchor_ns = int(float(sa) * 1e9), None
        self._sor_parent_state = "waiting"

    def _sor_bracket_refusal(self, venues: tuple, now: int) -> str:
        """SOR part 4: before a parent is admitted the leverage brackets are read again from the accounts (margin.read_account_tiers) and compared with the table the margin engine uses; a
        difference declines the parent (BRACKETS_CHANGED). No reader (a replay, a paper session without keys): recorded as not re-read, the parent goes on with the configured table."""
        if self.account_tier_readers is None:
            self.ledger.record("PARENT_BRACKETS_NOT_REREAD", now, reason="no account reader (replay or paper without keys): the configured tier table is used")
            return ""
        from .margin import read_account_tiers
        try:
            tiers = read_account_tiers(self.account_tier_readers, tuple(venues), self.cfg.instrument_id)
        except Exception as exc:                                          # AccountTierReadError and transport errors: fail closed
            return f"BRACKETS_UNREADABLE: {type(exc).__name__}: {exc}"[:300]
        key = lambda sched: None if sched is None else [(t.max_notional, t.initial_rate, t.maintenance_rate) for t in sched.tiers]
        changed = sorted(v for v, t in tiers.items() if self.margin_config is None or v not in self.margin_config.venues
                         or key(self.margin_config.venues[v].tiers.get(self.cfg.instrument_id)) != key(t))
        self.ledger.record("PARENT_BRACKETS_REREAD", now, venues=sorted(tiers), changed=changed)
        return f"BRACKETS_CHANGED: {changed}" if changed else ""

    def _sor_inventory_refusal(self, inv: dict, qty: float, now: int) -> str:
        """SOR part 3: the parent's inventory or loan dependency, checked through the existing engines before the parent opens: kind inventory = the venue holds the base (risk.held_base);
        kind borrow = the borrow engine confirms the line (BorrowEngine.require: eligible, authorized, not recalled, inside its limit). "" = confirmed."""
        venue, need = str(inv["venue"]), Decimal(str(inv.get("qty", qty)))
        if inv.get("kind") == "inventory":
            held = self.risk.held_base(venue)
            return "" if held >= need else f"NO_CONFIRMED_INVENTORY: {venue} holds {held}, the parent needs {need}"
        if inv.get("kind") == "borrow":
            try:
                self.borrow.require(venue, str(inv["asset"]), need, reserved=self.risk.reserved_borrow.get(venue, Decimal("0")))
            except ValueError as exc:
                return f"NO_CONFIRMED_BORROW: {exc}"
            return ""
        return f"UNKNOWN_INVENTORY_KIND: {inv.get('kind')!r}"

    def _sor_purpose_of(self, plan, order) -> str:
        if plan.parent_id not in self.oms.parent_of_plan:
            return ""
        c = self._sor_parent_cfg
        if getattr(self, "_sor_runs", None):                                # Step 13a: the purpose of the plan's own parent
            pid = self.oms.parent_of_plan[plan.parent_id]
            c = c if pid == self._sor_parent_id else next((r.parent_cfg for r in self._sor_runs if r.parent_id == pid), c)
        return {"PRIMARY": c["purpose"], "HEDGE": "hedge"}.get(str(order.order_role).upper(), "residual")

    def _sor_load_front(self) -> None:
        """Step 13a: between steps the session holds the FRONT parent (the first open one in the order, else the first waiting or expiring one, else the last): its fields are what a
        strategy's package is checked against (the observer's parent_order, schedule, live cap) and what the session's checks read (_sor_parent_state: any parent still working)."""
        runs = self._sor_runs
        front = (next((r for r in runs if r.parent_state == "open"), None) or next((r for r in runs if r.parent_state in SOR_RUN_ACTIVE), None) or runs[-1])
        front.load_into(self)

    def _sor_step(self, now: int) -> None:
        """SOR part 2 (one parent, sor.parent): _sor_step_one. Step 13a (sor.parents): each working parent in the order, on its own fields, then the front parent is held again.
        2.4 fix 1 (sor.resume_after_restart): no parent opens before the restart check has run; the first step after it resumes each saved parent; each parent's row is saved on change."""
        resume = getattr(self, "_sor_resume", False)
        if resume and self._sor_resume_pending:
            if "restart_reconciliation_pending" in (getattr(self.oms, "_restart_account_problems", {}).get("ALL") or ()):
                return
            TradingSession._sor_resume_all(self, now)
        runs = getattr(self, "_sor_runs", None)
        if not runs:
            TradingSession._sor_step_one(self, now)
            if resume:
                TradingSession._sor_persist(self, "", now)
            return
        for run in runs:
            if run.parent_state in SOR_RUN_ACTIVE:
                run.load_into(self)
                TradingSession._sor_step_one(self, now)
                if resume:
                    TradingSession._sor_persist(self, run.name, now)
                run.save_from(self)
        TradingSession._sor_load_front(self)

    def _sor_persist(self, name: str, now: int) -> None:
        """2.4 fix 1: the loaded parent's row in the plan store (session_stops, sor_parent:<name>), written when its state, amend or id changes: the layer's parent record, the schedule and its
        start, the live cap, the lookback. Its fills are not saved: after a restart they come from the venue."""
        st, pid = self._sor_parent_state, self._sor_parent_id
        key = (st, bool(self._sor_amended), pid)
        if st in ("", "waiting") or self._sor_persisted.get(name) == key:
            return
        obs = self.intent_observer
        payload = {"name": name, "state": st, "amended": bool(self._sor_amended), "first_ns": self._sor_first_ns, "volume": float(self._sor_volume)}
        if pid and pid in obs.layer.intents:
            payload.update(layer=obs.layer.parent_record(pid), schedule=[list(x) for x in obs.schedule], schedule_t0=obs.schedule_t0, live_cap=obs.live_cap)
        self.oms.save_stop("sor_parent:" + name, st in SOR_RUN_ACTIVE, now, payload)
        self._sor_persisted[name] = key

    def _sor_resume_all(self, now: int) -> None:
        """2.4 fix 1: after the restart check, each parent with a saved row is resumed (_sor_resume_one); a parent with none starts as before (waiting, then opens)."""
        self._sor_resume_pending = False
        rows = self.oms.plan_store.load_stops()
        runs = getattr(self, "_sor_runs", None)
        if not runs:
            row = rows.get("sor_parent:")
            if row:
                TradingSession._sor_resume_one(self, row["payload"], now)
            return
        for run in runs:
            row = rows.get("sor_parent:" + run.name)
            if row:
                run.load_into(self)
                TradingSession._sor_resume_one(self, row["payload"], now)
                run.save_from(self)
        TradingSession._sor_load_front(self)

    def _sor_resume_one(self, payload: dict, now: int) -> None:
        """2.4 fix 1: one saved parent. Ended (declined, expired): it stays ended (PARENT_NOT_RESUMED); nothing opens again. Open or expiring: re-created in the layer under its saved id,
        creation time, deadline, size and schedule; done = the PRIMARY fills of the restored plans whose opportunity id is sor-<parent>-... (after the restart check: the venue's fills); those
        plans map to the parent again; the send count and last slice continue from their ids, so no opportunity (plan) id repeats."""
        import re
        st, name, obs = str(payload["state"]), str(payload.get("name", "")), self.intent_observer
        rec = payload.get("layer") or {}
        pid = str(rec.get("intent_id", ""))
        if st not in ("open", "expiring") or not rec.get("qty"):
            self._sor_parent_state, self._sor_parent_id = st, pid
            self._sor_persisted[name] = (st, bool(payload.get("amended")), pid)
            self.ledger.record("PARENT_NOT_RESUMED", now, parent_order=pid, state=st, reason="the parent had ended before the restart: it is not opened again")
            return
        prefix = f"sor-{pid}-"
        plans = sorted((p for p in self.oms.plans.values() if p.opportunity.opportunity_id.startswith(prefix)), key=lambda p: p.opportunity.observed_ts_ns)
        done = round(sum(float(c.filled_quantity) for p in plans for c in p.children if str(c.order_role).upper() == "PRIMARY"), 12)
        it = obs.layer.resume_parent(rec, done, now / 1e9)
        increments = 0
        for p in plans:
            obs.plan_parent[p.parent_id] = pid
            for c in p.children:                                        # a restored parent order still live at the venue: an increment again (its rest is working, later fills count)
                if str(c.order_role).upper() == "PRIMARY" and order_may_be_live(p, c):
                    obs.resume_increment(pid, p, c, now / 1e9)
                    increments += 1
        obs.parent_order = pid
        if (getattr(self, "_sor_algo", None) or {}).get("one_leg"):
            obs.one_leg_parents.add(pid)                               # 11 Dec: a resumed one-leg parent stays one-leg
        obs.schedule = [tuple(x) for x in payload.get("schedule") or ()]
        obs.schedule_t0, obs.live_cap = float(payload.get("schedule_t0", 0.0)), payload.get("live_cap")
        self._sor_parent_id, self._sor_parent_state, self._sor_amended = pid, st, bool(payload.get("amended"))
        self._sor_first_ns, self._sor_volume = payload.get("first_ns"), float(payload.get("volume", 0.0))
        sends = [(int(m.group(1)), int(m.group(2))) for p in plans if (m := re.search(r"-slice(\d+)-send(\d+)$", p.opportunity.opportunity_id))]
        self._sor_sends, self._sor_slice_k = max((n for _k, n in sends), default=0), max((k for k, _n in sends), default=0)
        self._sor_last_send_ns = max((p.opportunity.observed_ts_ns for p in plans), default=0)
        if st == "expiring":
            obs.layer.parent_expired(pid, now / 1e9)
            self._sor_expiring_since = now
        self._sor_persisted[name] = (st, self._sor_amended, pid)
        self.ledger.record("PARENT_RESUMED", now, parent_order=pid, state=st, qty=str(it.qty), filled=str(done), plans=len(plans), sends=self._sor_sends, slice_k=self._sor_slice_k,
                           restored_orders_maybe_live=sum(1 for p in plans for c in p.children if order_may_be_live(p, c)), increments_resumed=increments, deadline_ns=int(it.deadline_ts * 1e9))

    def _sor_step_one(self, now: int) -> None:
        """SOR part 2: open the parent after the lookback, expire it at its deadline. Called on every book event and tick."""
        c, layer = self._sor_parent_cfg, self.intent_observer.layer
        if getattr(self, "_sor_adaptive_vol", None) is not None:       # S1 (adaptive on): once a second, the hedge venue(s)' mid and the net gap, maker mid less hedge mid (amendment b, record only)
            a, inst = self._sor_algo, self.cfg.instrument_id
            mids = {}
            for v in {a["maker_venue"], a["hedge_venue"], *(h for _r, h in a.get("routes") or ())}:
                b = self.books.get((v, inst))
                if b is not None and b.bids and b.asks:
                    mids[v] = float((b.best_bid + b.best_ask) / 2)
            for v, m in mids.items():
                self._sor_adaptive_vol.on_mid(v, now / 1e9, m)
            if a["maker_venue"] in mids and a["hedge_venue"] in mids:
                self._sor_adaptive_vol.on_value("gap", now / 1e9, mids[a["maker_venue"]] - mids[a["hedge_venue"]])
        if self._sor_parent_state == "waiting":
            if self._sor_first_ns is None or now - self._sor_first_ns < float(c["lookback_s"]) * 1e9:
                return
            venues = tuple(c.get("venues") or self.cfg.venues)
            mids = [float((b.best_bid + b.best_ask) / 2) for v in venues for (bv, _i), b in self.books.items() if bv == v and b.bids and b.asks]
            if not mids:
                return
            mid = sum(mids) / len(mids)
            forecast = self._sor_volume / float(c["lookback_s"]) * float(c["duration_s"])
            band = float(c["cost_band_bps"]) / 1e4
            side = str(c["side"]).lower()
            start = {"mid": mid, "participation_qty": float(c.get("participation", 0.05)) * forecast, "entry_min_usd": float(c.get("entry_min_usd", 20000.0)),
                     "forecast_qty": forecast, "lookback_volume": self._sor_volume}
            prof = getattr(self, "_sor_profile", None)                  # Step 1g: a loaded VWAP profile must come from EARLIER days only
            if prof:
                if prof["day_last"] >= int(now / 1e9 // 86400):
                    self._sor_parent_state = "declined"
                    self.ledger.record("PARENT_DECLINED", now, reason=f"VWAP profile look-ahead: it holds prints of UTC day {prof['day_last']}, the parent opens on day {int(now / 1e9 // 86400)}", **{k: str(v) for k, v in start.items()})
                    return
                self.ledger.record("PARENT_PROFILE_LOADED", now, **prof)
            if c.get("admission_limits"):                               # owner 5 Dec D12: the gross limit (the core risk engine's) and the gross notional now, at the mean mid
                start["gross_limit_usd"] = float(self.oms.risk.limits.max_gross_notional)
                start["gross_now_usd"] = sum(abs(b) for b in self._base_by_venue().values()) * mid
                start["symbol_cap_usd"] = c["symbol_cap_usd"]           # D12 answer: converted to base at this mid by ExecutionLayer._open_parent
            inst = self.cfg.instrument_id                               # user 6 Dec ("round the parent to a tradable step at open"): the step the schedule uses (the maker venue's; no algo: the largest
            start["lot"] = (float(self.cfg.instruments.get(self._sor_algo["maker_venue"], inst).quantity_step) if self._sor_algo     # of the parent's venues); the layer floors the
                            else max(float(self.cfg.instruments.get(v, inst).quantity_step) for v in venues))                  # admitted size to it
            from .ems.intent import RiskRefused, Role
            why = self._sor_bracket_refusal(venues, now)            # part 4: re-read the leverage brackets before the parent is admitted
            if why:
                self._sor_parent_state = "declined"
                self.ledger.record("PARENT_DECLINED", now, reason=why, **{k: str(v) for k, v in start.items()})
                return
            inv = c.get("inventory")
            why = self._sor_inventory_refusal(inv, float(c["target_usd"]) / mid, now) if inv else ""
            if why:                                                     # part 3: a short spot sale needs confirmed inventory or a confirmed borrow BEFORE any quote goes out
                self._sor_parent_state = "declined"
                self.ledger.record("PARENT_DECLINED", now, reason=why, **{k: str(v) for k, v in start.items()})
                return
            try:
                it = layer.open_intent(role=Role.PRIMARY, side=side, qty=float(c["target_usd"]) / mid, venues=venues, worst_price=mid * (1 + band if side == "buy" else 1 - band),
                                       now=now / 1e9, signal_id=0, deadline_ts=now / 1e9 + float(c["duration_s"]), reason="desk parent order",
                                       sor={"is_parent": True, "purpose": c["purpose"], "underlying": c.get("underlying", ""), "product": c.get("product", "linear_perp"),
                                            "hedge_ratio": float(c.get("hedge_ratio", -1.0)), "strategy_id": c.get("strategy_id", ""), "target_usd": float(c["target_usd"]),
                                            "cost_band_bps": float(c["cost_band_bps"]), "child_ceiling": c.get("child_ceiling"),
                                            "residual_max_base": c.get("residual_max_base"), "residual_deadline_s": c.get("residual_deadline_s"), "start_check": start,
                                            **({"algo": {k: v for k, v in self._sor_algo.items() if k != "profile_shares"}} if self._sor_algo else {}),
                                            **({"reserve_at_admission": True} if c.get("reserve_at_admission") else {}),
                                            **({"hold_venues": {"maker": self._sor_algo["maker_venue"], "hedge": self._sor_algo["hedge_venue"],
                                                                **({"rests": [r for r, _h in self._sor_algo["routes"]], "hedges": sorted({h for _r, h in self._sor_algo["routes"]})}
                                                                   if self._sor_algo.get("routes") else {})}}
                                               if self._sor_algo and (c.get("reserve_at_admission") or c.get("admission_limits") or c.get("admission_venue_room")) else {}),
                                            **({"admission_limits": True} if c.get("admission_limits") else {}),
                                            **({"admission_venue_room": True} if c.get("admission_venue_room") else {}),
                                            **({"priority": c["priority"]} if "priority" in c else {})})       # Step 13a: sor.parents' priority (the layer's hold order)
            except RiskRefused as exc:
                self._sor_parent_state = "declined"
                self.ledger.record("PARENT_DECLINED", now, reason=str(exc), **{k: str(v) for k, v in start.items()})
                return
            self._sor_parent_id = self.intent_observer.parent_order = it.intent_id
            self._sor_parent_state = "open"
            one_leg = bool(self._sor_algo and self._sor_algo.get("one_leg"))
            if one_leg:
                self.intent_observer.one_leg_parents.add(it.intent_id)     # 11 Dec: its increments are one-leg children only
            arrival = {v: str((b.best_bid + b.best_ask) / 2) for v in venues for (bv, _i), b in self.books.items() if bv == v and b.bids and b.asks}
            self.ledger.record("PARENT_OPENED", now, parent_order=it.intent_id, purpose=it.purpose, side=side, qty=str(it.qty), target_usd=str(c["target_usd"]),
                               expiry_ns=int(it.deadline_ts * 1e9), arrival_mids=arrival, **{k: str(v) for k, v in start.items()}, **({"one_leg": True} if one_leg else {}))   # S3 (8 Dec, record only): each venue's mid at the open, the benchmark
            if self._sor_algo:                                          # part 7 fix: the schedule, fixed at the start (twap jitter seeded; vwap shares from EARLIER days, sliced by time of day)
                from .ems.venue_selector import hedge_schedule
                a, h = self._sor_algo, float(c["duration_s"])
                lot = float(self.cfg.instruments.get(a["maker_venue"], self.cfg.instrument_id).quantity_step)
                q = round(math.floor(it.qty / lot + 1e-9) * lot, 12)            # whole lots (since 6 Dec the parent is admitted on this step, so this is a guard: q == it.qty)
                seed = a.get("jitter_seed")
                if a["name"] == "twap" and seed is None and a.get("jitter", True):        # owner 6 Dec (Ariel 7.1): every TWAP varies; the seed from the parent id (replay = live); jitter false: even slices
                    from .ems.venue_selector import parent_jitter_seed
                    seed = parent_jitter_seed(it.intent_id)
                if a["name"] == "twap":
                    sched = hedge_schedule(q, "twap", lot=lot, slices=int(a["slices"]), horizon_s=h, expiry_s=h, jitter_seed=seed,
                                           time_jitter=float(a.get("time_jitter", 0.2)), size_jitter=float(a.get("size_jitter", 0.1)))
                else:
                    bs = float(a.get("bucket_s", 300.0))
                    shares = [float(x) for x in a["profile_shares"]]
                    phase = (now / 1e9) % bs                                       # owner 6 Dec (rethink): pieces on the UTC buckets the profile and the live cap use
                    i0, n = int((now / 1e9 % 86400) // bs), max(1, math.ceil((phase + h) / bs - 1e-9))
                    sched = hedge_schedule(q, "vwap", lot=lot, horizon_s=h, expiry_s=h, volume_profile=[shares[(i0 + k) % len(shares)] for k in range(n)], bucket_s=bs, phase_s=phase)
                    self.intent_observer.live_cap = {"share": float(a.get("live_share", 0.05)), "bucket_s": bs, "bucket": int(now / 1e9 // bs), "volume": 0.0, "sent": 0.0}
                self.intent_observer.schedule, self.intent_observer.schedule_t0 = sched, now / 1e9
                self.ledger.record("PARENT_SCHEDULE", now, parent_order=it.intent_id, algo=a["name"], slices=len(sched), maker_venue=a["maker_venue"], hedge_venue=a["hedge_venue"],
                                   jitter_seed=seed if a["name"] == "twap" else None, behind_ioc=a.get("behind_ioc", True), child_rules=a.get("child_rules", "parent"),
                                   child_max_age_s=a.get("child_max_age_s"), **({"one_leg": True} if a.get("one_leg") else {}),
                                   first=[[round(o, 3), q] for o, q in sched[:3]], last=[[round(o, 3), q] for o, q in sched[-1:]], total=sum(q for _o, q in sched))
        elif self._sor_parent_state == "open":
            it = layer.intents[self._sor_parent_id]
            am = c.get("amend")
            if am and not self._sor_amended and not it.terminal and now / 1e9 - it.created_ts >= float(am["at_s"]):
                # Build instructions of 7 Dec, Step 1g: the desk changes the parent's target once. Only a REDUCTION is applied: ExecutionLayer.retarget runs none of the admission checks a new
                # parent passes (venue room, gross and symbol limits, participation, brackets), so an increase is refused and recorded. The slices not yet due are rescaled to end at the new
                # quantity; slices already due are kept, capped at it.
                self._sor_amended = True
                venues, obs = tuple(c.get("venues") or self.cfg.venues), self.intent_observer
                mids = [float((b.best_bid + b.best_ask) / 2) for v in venues for (bv, _i), b in self.books.items() if bv == v and b.bids and b.asks]
                lot = (float(self.cfg.instruments.get(self._sor_algo["maker_venue"], self.cfg.instrument_id).quantity_step) if self._sor_algo
                       else max(float(self.cfg.instruments.get(v, self.cfg.instrument_id).quantity_step) for v in venues))
                mid = sum(mids) / len(mids) if mids else None
                new_q = round(math.floor(float(am["target_usd"]) / mid / lot + 1e-9) * lot, 12) if mid else None
                why = ("no two-sided book to convert the new target" if new_q is None
                       else f"an increase ({it.qty} to {new_q}) needs the admission checks of a new parent: not applied" if new_q > it.qty + 1e-9 and am.get("increase", "refuse") != "admit"
                       else f"the new target {new_q} is below the {it.filled_qty} already filled" if new_q < it.filled_qty - 1e-9 else "")
                if not why and new_q > it.qty + 1e-9:          # 8 Dec gap 1g (sor.parent.amend.increase admit): the increase passes the checks a new parent passes, for the time left
                    from .ems.intent import RiskRefused
                    left = max(0.0, it.deadline_ts - now / 1e9)
                    chk = {"mid": mid, "lot": lot, "entry_min_usd": float(c.get("entry_min_usd", 20000.0)),
                           "participation_qty": float(c.get("participation", 0.05)) * self._sor_volume / float(c["lookback_s"]) * left, "time_left_s": left}
                    if c.get("admission_limits"):
                        chk.update(gross_limit_usd=float(self.oms.risk.limits.max_gross_notional), gross_now_usd=sum(abs(b) for b in self._base_by_venue().values()) * mid,
                                   symbol_cap_usd=c["symbol_cap_usd"])
                    why = self._sor_bracket_refusal(venues, now)
                    if not why:
                        try:
                            new_q = layer.admit_parent_increase(it, new_q, chk, now=now / 1e9)
                        except RiskRefused as exc:
                            why = f"increase refused by the admission checks: {exc}"
                if why:
                    self.ledger.record("PARENT_AMEND_REFUSED", now, parent_order=it.intent_id, reason=why, target_usd=str(float(am["target_usd"])))
                else:
                    old_q, rescaled = it.qty, 0
                    layer.retarget(it, it.worst_price, qty=new_q, reason="parent amend (sor.parent.amend)")
                    if new_q > old_q + 1e-9 and it.intent_id in layer.parent_holds:
                        layer._parent_hold_sync(it.intent_id)                 # 8 Dec gap 1g: an admitted increase re-sizes the parent's hold (D11) to its new target
                    if obs.schedule:
                        elapsed = now / 1e9 - obs.schedule_t0
                        k = sum(1 for o, _q in obs.schedule if o <= elapsed + 1e-9)
                        due, rest = sum(q for _o, q in obs.schedule[:k]), sum(q for _o, q in obs.schedule[k:])
                        factor = max(0.0, new_q - due) / rest if rest > 1e-12 else 0.0
                        cum_old = cum_new = 0.0
                        out = []
                        for i, (o, q) in enumerate(obs.schedule):
                            cum_old += q
                            target = min(cum_old, new_q) if i < k else min(due, new_q) + (cum_old - due) * factor
                            target = new_q if i == len(obs.schedule) - 1 else round(math.floor(target / lot + 1e-9) * lot, 12)
                            piece = round(max(0.0, target - cum_new), 12)
                            rescaled += int(i >= k and abs(piece - q) > 1e-12)
                            out.append((o, piece))
                            cum_new += piece
                        obs.schedule = out
                    self.ledger.record("PARENT_AMENDED", now, parent_order=it.intent_id, qty_from=str(old_q), qty_to=str(new_q), mid=str(mid), target_usd=str(float(am["target_usd"])), slices_rescaled=rescaled)
            if now / 1e9 <= it.deadline_ts and not it.terminal:
                if self._sor_algo:
                    self._sor_slice(it, now)
                return
            plans = self.oms.parent_of_plan
            cancelled = self.oms._cancel_orders("parent order expiry", now, venue=None, preserve_risk_reducing=True, ledger_event="PARENT_EXPIRY_CANCEL",
                                                keep=lambda plan, order: not (plan.parent_id in plans and order.post_only))
            layer.parent_expired(it.intent_id, now / 1e9)                # D11: the capacity hold ends with the parent
            self._sor_parent_state, self._sor_expiring_since = "expiring", now
            self.ledger.record("PARENT_EXPIRY_PENDING", now, cancelled=cancelled, ended=it.terminal, **{k: (str(v) if not isinstance(v, str) else v) for k, v in layer.parent_status(it.intent_id).items()})
        if self._sor_parent_state == "expiring":                          # part 7 fix D7 (Ariel 7.3): report only once every order of the parent's plans has a final state
            self._sor_expiry_report(now, final=False)

    def sor_note_trade(self, trade: TradeEvent, now: int) -> None:
        """One parent: _sor_note_trade_one. Step 13a (sor.parents): every parent counts the print on its own fields (its lookback, its child-cap window, its vwap bucket)."""
        runs = getattr(self, "_sor_runs", None)
        if not runs:
            return TradingSession._sor_note_trade_one(self, trade, now)
        for run in runs:
            if run.parent_state:
                run.load_into(self)
                TradingSession._sor_note_trade_one(self, trade, now)
                run.save_from(self)
        TradingSession._sor_load_front(self)

    def _sor_note_trade_one(self, trade: TradeEvent, now: int) -> None:
        """SOR parent prints, ONE place for on_trade and the replay / paper feeder (SimulatedVenueFeeder.on_trade, which does not call on_trade; found 5 Dec: before this the parent never
        opened in a replay). Waiting: the volume forecast (public prints on every venue of the session). Open with vwap (Ariel 7.2): the LIVE prints of the bucket, on the parent's venues."""
        desk = self._sor_parent_cfg.get("child_caps")                      # Step 1a: the prints of the last printed_window_s on the parent's venues (read by _sor_slice)
        if desk and self._sor_parent_state in ("waiting", "open") and trade.venue in (self._sor_parent_cfg.get("venues") or self.cfg.venues):
            self._sor_prints.append((now, float(trade.quantity)))
            floor_ns = now - int(child_caps_window_s(desk) * 1e9)         # 10 Dec: the longest window of the base and the overrides (each parent counts its own)
            while self._sor_prints and self._sor_prints[0][0] <= floor_ns:
                self._sor_prints.popleft()
        if self._sor_parent_state == "waiting":
            after = getattr(self, "_sor_start_after_ns", 0)
            if after:                                                       # Step 8b: prints before the window start count for nothing (not the lookback, not the forecast)
                self._sor_anchor_ns = now if self._sor_anchor_ns is None else self._sor_anchor_ns
                if now - self._sor_anchor_ns < after:
                    return
            self._sor_first_ns = now if self._sor_first_ns is None else self._sor_first_ns
            self._sor_volume += float(trade.quantity)
        elif self._sor_parent_state == "open" and self.intent_observer.live_cap is not None:
            lc = self.intent_observer.live_cap
            b = int(now / 1e9 // lc["bucket_s"])
            if b != lc["bucket"]:
                lc.update(bucket=b, volume=0.0, sent=0.0)
            if trade.venue in (self._sor_parent_cfg.get("venues") or self.cfg.venues):
                lc["volume"] += float(trade.quantity)

    def _sor_expiry_report(self, now: int, final: bool) -> None:
        """D7: PARENT_EXPIRED (PARENT_ENDED when the parent filled first) with the CONFIRMED fills and the remainder, written once no order of the parent's plans is live; after expiry_wait_s
        (ASSUMED 30 s) or at the end of the session it is written anyway, with final_states_confirmed false."""
        it = self.intent_observer.layer.intents[self._sor_parent_id]
        pid = self._sor_parent_id
        live = sum(1 for plan_id, porder in self.oms.parent_of_plan.items() if porder == pid and plan_id in self.oms.plans
                   for o in self.oms.plans[plan_id].children if order_may_be_live(self.oms.plans[plan_id], o))     # a child refused before sending is not live (5 Dec Tokyo parent cut)
        waited = (now - self._sor_expiring_since) / 1e9
        if live and not final and waited <= float(self._sor_parent_cfg.get("expiry_wait_s", 30.0)):
            return
        self._sor_parent_state = "expired"
        self.ledger.record("PARENT_EXPIRED" if not it.terminal else "PARENT_ENDED", now, final_states_confirmed=not live, live_orders=live,
                           waited_s=round(waited, 3), **{k: (str(v) if not isinstance(v, str) else v) for k, v in self.intent_observer.layer.parent_status(pid).items()},
                           **({"one_leg": True} if (getattr(self, "_sor_algo", None) or {}).get("one_leg") else {}))      # 11 Dec: the remainder of a one-leg parent is its unfilled outright quantity (no hedge residual)

    def _sor_slice(self, it, now: int) -> None:
        """Part 7 fix (Ariel 7.1 / 7.2): at each slice time, ONE increment of what is due less what is filled and working, clipped to the child caps (and, vwap, the bucket's live-volume room).
        on_schedule: post-only at the maker venue's touch (PASSIVE); behind (more than one slice short): IOC_CAPPED at the parent's price cap; ahead: nothing (pause). Through _dispatch, so every
        session guard (risk gate, rate limits, private stream, route) applies as to a strategy package; the OMS admits it as an increment (IntentObserver._parent_refusal)."""
        from types import SimpleNamespace
        from .ems.venue_selector import schedule_urgency
        obs, a = self.intent_observer, self._sor_algo
        elapsed = now / 1e9 - obs.schedule_t0
        k = sum(1 for o, _q in obs.schedule if o <= elapsed + 1e-9)
        working = obs.layer._parent_working(it.intent_id)
        due = sum(q for _o, q in obs.schedule[:k])
        pcfg = self._sor_parent_cfg or {}
        if (pcfg.get("breaker_hold") or pcfg.get("new_risk_hold")) and not purpose_reduces_risk(it.purpose, False):
            # Owner 8 Dec ("Yes, hold them"; sor.parent.breaker_hold, absent = off): a PAUSED or TRIPPED breaker (allow_signal, as for a strategy signal and a new quote) holds a new-risk parent's
            # slices. Checked BEFORE the slice index is marked handled, so nothing is lost; one row per slice time held, one end row when the breaker allows again. Hedges, unwinds and flattens
            # of the parent's fills are the OMS's and never pass here; a risk-reducing parent (ems/intent.PURPOSE_REDUCES_RISK) is never held.
            # 8 Dec gaps, batch 5 (EMS #5; sor.parent.new_risk_hold, absent = off): every stop that blocks a new quote (_quote_new_risk_block: flattening, breaker, a missing margin price, the
            # dust bound, feed health, recorder lag, a private stream gap, the session stops) holds the slice the same way, named NEW_RISK_HOLD:<stop>. Before, a parent slice passed them all.
            b, h = self.breaker, self._sor_breaker_held
            why = "BREAKER_HOLD" if pcfg.get("breaker_hold") and b is not None and not b.allow_signal(now / 1e9, self._net_abs()) else ""
            if not why and pcfg.get("new_risk_hold"):
                stop = TradingSession._quote_new_risk_block(self, now)
                why = f"NEW_RISK_HOLD:{stop}" if stop else ""
            if why:
                if h is None or h["last_slice"] != k:
                    if h is None:
                        h = self._sor_breaker_held = {"since_ns": now, "first_slice": k, "last_slice": k, "slices_held": 0, "state_at_start": b.state() if b is not None else ""}
                    h["last_slice"], h["slices_held"] = k, h["slices_held"] + 1
                    if why == "BREAKER_HOLD":
                        self.parent_slices_held_by_breaker += 1
                    else:
                        self.parent_slices_held_new_risk = getattr(self, "parent_slices_held_new_risk", 0) + 1
                    self.ledger.record("PARENT_SLICE", now, sent=False, why=why, breaker_state=b.state() if b is not None else "", parent_order=it.intent_id, slice=k, due=round(due, 9),
                                       filled=round(it.filled_qty, 9))
                return
            if h is not None:
                self._sor_breaker_held = None
                self.ledger.record("PARENT_BREAKER_HOLD_END", now, parent_order=it.intent_id, held_s=round((now - h["since_ns"]) / 1e9, 3), breaker_state=b.state() if b is not None else "",
                                   **{x: h[x] for x in ("first_slice", "last_slice", "slices_held", "state_at_start")})
        if k <= self._sor_slice_k:                                         # between slice times: re-send what is due only when nothing of the parent rests (the maker order lifetime,
            gap = float(a.get("resend_s", 5.0)) * 1e9                       # MANDATORY, ends a resting slice) and resend_s (ASSUMED 5 s) has passed since the last attempt
            asked = due if getattr(self, "_sor_adaptive_due", None) is None else self._sor_adaptive_due   # S1 enforce: what the adaptive path asked for so far, in place of the fixed schedule's due
            if working > 1e-9 or asked - it.filled_qty <= 1e-9 or now - self._sor_last_send_ns < gap:
                return
        self._sor_slice_k, self._sor_last_send_ns = k, now
        u = schedule_urgency(obs.schedule, elapsed, it.filled_qty)
        size = due - it.filled_qty - working
        ad = None
        if getattr(self, "_sor_adaptive_vol", None) is not None:          # S1 (optimal-execution note of 8 Dec): the adaptive child of this slice, re-solved from where the parent stands
            lot_a = (min(float(self.cfg.instruments.get(rv, self.cfg.instrument_id).quantity_step) for rv, _hv in a["routes"]) if a.get("router") == "per_slice"
                     else float(self.cfg.instruments.get(a["maker_venue"], self.cfg.instrument_id).quantity_step))
            ad = TradingSession._sor_adaptive(self, it, now, k, max(0.0, size), lot_a, working)
            if a["adaptive"] == "enforce" and ad["status"] == "ok":        # enforce (TEST profiles only): the adaptive child less what works is the size BEFORE the caps (the caps, the breaker
                size = max(0.0, ad["child"] - working)                    # hold and the risk checks are unchanged); the last decision before the deadline takes (behind: IOC at the cap),
                u = "behind" if ad["time_left_s"] <= ad["dt_s"] + 1e-9 else "on_schedule"     # otherwise the child rests; never "ahead" (the re-solve already spreads a lead or a lag)
                self._sor_adaptive_due = it.filled_qty + working + size
                ad["enforced"] = True
            elif a["adaptive"] == "enforce":
                self._sor_adaptive_due, ad["enforced"] = None, False      # fallback: the fixed schedule, as before
            if a["adaptive"] == "enforce":                                # 8 Dec fix (S3): the OMS's ahead check reads the same path (None = the fixed schedule, as before)
                obs.adaptive_due = self._sor_adaptive_due
        if a.get("child_tactic") == "ioc" and u != "ahead":                # S3 arm chunks (TEST profiles only): every child takes, as the behind path's price-capped IOC
            u = "behind"
        caps = {**obs.child_caps, **({"child_ceiling": it.child_ceiling} if it.child_ceiling else {})}
        if obs.live_cap is not None:
            caps["live_volume"] = obs.live_cap["share"] * obs.live_cap["volume"] - obs.live_cap["sent"]
        hr = abs(float(getattr(it, "hedge_ratio", 0.0) or 0.0))                  # owner 6 Dec (rethink): the parent's own hedge ratio (set once by _sor_step, default -1.0), as D11 / D12 read it; owner 5 Dec ("Fix only, no rerun"): the slice fits under the venue cap on both legs (cut (i): 595 slices asked for the whole gap)
        per_slice = a.get("router") == "per_slice"                               # owner 6 Dec R: the router clips each route to its own room (route_slice); absent = the fixed pair, as before
        legs = [(a["maker_venue"], it.side, 1.0)] + ([(a["hedge_venue"], "sell" if it.side == "buy" else "buy", hr)] if hr > 1e-9 else [])
        rooms = obs.layer.leg_venue_rooms(legs, own_parent=it.intent_id) if not per_slice else None
        room = min(rooms) if rooms is not None else None
        if room is not None:
            caps["venue_cap_room"] = room
        desk = (self._sor_parent_cfg or {}).get("child_caps")              # Step 1a (owner 7 Dec; sor.parent.child_caps, absent = off): the three PARENT_CHILD_CAPS no running code applied (band, 10% of
        if desk:                                                           # printed volume, 10% of depth inside the cap), from the books and prints as they are at dispatch
            inst, band = self.cfg.instrument_id, float(self._sor_parent_cfg["cost_band_bps"]) / 1e4
            setting = child_caps_setting(desk, inst, str(getattr(it, "purpose", "") or ""))      # 10 Dec (plan gap row 2): per instrument and purpose; the base alone = as before
            buy, hedge_takes = it.side == "buy", (Side.SELL if it.side == "buy" else Side.BUY)

            def depth_cap(rv, hv):                                         # what one child would take inside its price cap: the hedge leg always; a behind child (an IOC) on the rest venue too
                hb, rb = self.books.get((hv, inst)), self.books.get((rv, inst))
                if a.get("one_leg"):                                       # 11 Dec: no hedge leg; only a behind child (an IOC) takes, on the execution venue inside the parent's cap
                    if u != "behind" or rb is None or not (rb.bids and rb.asks) or it.worst_price is None:
                        return None
                    return float(rb.available(Side.BUY if buy else Side.SELL, Decimal(str(it.worst_price))))
                if hb is None or not (hb.bids and hb.asks) or (u == "behind" and (rb is None or not (rb.bids and rb.asks))):
                    return None
                limit = hb.best_bid * Decimal(str(1.0 - band)) if buy else hb.best_ask * Decimal(str(1.0 + band))
                d = float(hb.available(hedge_takes, limit)) / hr if hr > 1e-9 else float("inf")
                if u == "behind" and a.get("behind_ioc", True) and it.worst_price is not None:
                    d = min(d, float(rb.available(Side.BUY if buy else Side.SELL, Decimal(str(it.worst_price)))))
                return d
            routes = list(a["routes"]) if per_slice else [(a["maker_venue"], a["hedge_venue"])]
            depths = [d for d in (depth_cap(rv, hv) for rv, hv in routes) if d is not None]
            touches = [float(b.best_ask if buy else b.best_bid) for b in (self.books.get((rv, inst)) for rv, _hv in routes) if b is not None and b.bids and b.asks]
            floor_ns = now - int(setting["printed_window_s"] * 1e9)
            mine = {"printed_volume": setting["printed_share"] * sum(q for ts, q in self._sor_prints if ts > floor_ns)}
            if touches:
                mine["band"] = setting["band_usd"] / (max(touches) if buy else min(touches))
            if depths:
                mine["depth_in_cap"] = setting["depth_share"] * max(depths)      # the router: the largest over the routes (it clips each route itself)
            caps.update(mine)
        lot = (min(float(self.cfg.instruments.get(rv, self.cfg.instrument_id).quantity_step) for rv, _hv in a["routes"]) if per_slice
               else float(self.cfg.instruments.get(a["maker_venue"], self.cfg.instrument_id).quantity_step))
        binding = min(caps, key=caps.get) if caps and min(caps.values()) < size else ""
        size = math.floor(max(0.0, min([size, *caps.values()])) / lot + 1e-9) * lot
        rec = {"parent_order": it.intent_id, "slice": k, "urgency": u, "due": round(due, 9), "filled": round(it.filled_qty, 9), "size": round(size, 9), "binding_cap": binding,
               **({"adaptive": ad} if ad is not None else {})}
        if desk:
            rec["desk_caps"] = {name: round(caps[name], 9) for name in ("band", "printed_volume", "depth_in_cap") if name in caps}
            if set(desk) != {"band_usd", "printed_window_s"}:              # 10 Dec: the setting this parent used, only when shares or overrides are given (the record as before otherwise)
                rec["desk_caps_setting"] = setting
        if u != "ahead" and size <= 0 and binding == "venue_cap_room":       # nothing left under the venue cap: recorded ONCE, then no row and no send until the room is back
            if not self._sor_room_out:
                self._sor_room_out = True
                self.ledger.record("PARENT_SLICE", now, sent=False, why="VENUE_CAP_NOTHING_LEFT", room=round(room, 9), legs=[list(l) for l in legs], **rec)
            return
        if not per_slice:
            self._sor_room_out = False
        short = round(due - it.filled_qty, 9)                             # user 6 Dec (record-only): what is due and unfilled, with nothing working and no cap clipping it, floors below one lot:
        if u != "ahead" and not binding and working <= 1e-9 and short > 1e-9 and size <= 0:     # it cannot be sent until the next slice adds more, so it is written once per slice and amount
            if getattr(self, "_sor_below_min", None) != (k, short):         # (before: "nothing due after fills, working and caps" every resend_s); still evaluated each time
                self._sor_below_min = (k, short)
                self.ledger.record("PARENT_SLICE", now, sent=False, why="SHORTFALL_BELOW_MINIMUM", shortfall=short, lot=lot, **rec)
            return
        if not per_slice:
            self._sor_below_min = None
        if u == "ahead" or size <= 0:
            self.ledger.record("PARENT_SLICE", now, sent=False, why="ahead: pause" if u == "ahead" else "nothing due after fills, working and caps", **rec)
            return
        if a.get("passive_seek"):                                         # Step 11 (shadow): what the passive-seeking rule would do, beside what is done
            TradingSession._sor_passive_shadow(self, it, now, u, k, size, adaptive=ad if (ad is not None and ad.get("enforced")) else None)
        if per_slice:
            return TradingSession._sor_route_children(self, it, now, u, size, k, rec)
        mv, hv = a["maker_venue"], a["hedge_venue"]
        one_leg = bool(a.get("one_leg"))
        mb, hb = self.books.get((mv, self.cfg.instrument_id)), self.books.get((hv, self.cfg.instrument_id))
        if one_leg:                                                       # 11 Dec: one venue, one book
            hb = mb
            rec["one_leg"] = True
        if mb is None or hb is None or not (mb.bids and mb.asks and hb.bids and hb.asks):
            self.ledger.record("PARENT_SLICE", now, sent=False, why="no two-sided book on the maker or hedge venue" if not one_leg else "no two-sided book on the execution venue", **rec)
            return
        fingerprint = ""
        if self.oms.eligibility_policy is not None:                        # the same two-book alignment a strategy signal carries (the OMS checks it again at send)
            hidden = self.oms.hidden_venues() if self.oms.hidden_venues is not None else ()
            decision = self.oms.eligibility_policy.evaluate(self.books, now, **({"exclude": tuple(hidden)} if hidden else {}))
            if not decision.eligible:
                self.ledger.record("PARENT_SLICE", now, sent=False, why="books not eligible: " + ",".join(decision.reasons), **rec)
                return
            fingerprint = decision.fingerprint
        buy = it.side == "buy"
        self._sor_sends += 1
        opp = Opportunity(opportunity_id=f"sor-{it.intent_id}-slice{k}-send{self._sor_sends}", strategy_id="sor_parent", instrument_id=self.cfg.instrument_id, observed_ts_ns=now, eligibility_fingerprint=fingerprint,
                          buy_venue=mv if buy else hv, sell_venue=hv if buy else mv,
                          buy_price=mb.best_bid if buy else hb.best_ask, sell_price=hb.best_bid if buy else mb.best_ask,
                          quantity=Decimal(str(round(size / lot) * lot)).quantize(Decimal(str(lot))), gross_edge_bps=Decimal("0"), estimated_net_edge_bps=Decimal("0"),
                          source_event_ids=(mb.last_event_id or "", hb.last_event_id or ""))
        cap = None
        if u == "on_schedule":
            tactic = "PASSIVE"
        elif a.get("behind_ioc", True):                                    # D4 (owner 5 Dec, option a); ON unless set false (owner 6 Dec, Ariel 7.1): behind takes as an IOC at the parent's price cap, on the maker venue's grid (never loosened)
            from .ems.layer import limit_on_grid
            tick = self.cfg.instruments.get(mv, self.cfg.instrument_id).tick_size
            cap = TradingSession._sor_self_cross_cap(self, it, mv, limit_on_grid(it.side, Decimal(str(it.worst_price)), tick), tick, now)
            tactic = "IOC_CAPPED"
        else:
            tactic = "PASSIVE_BEHIND_IOC_OFF"                             # behind_ioc off: behind still rests post-only (the IOC is built; switched off). Before 6 Dec: PASSIVE_IOC_CAPPED_NOT_BUILT
        if one_leg:                                                       # 11 Dec: one venue on both sides of the record; the child's side is passed (the OMS's quote path, no hedge)
            opp = dataclass_replace(opp, buy_venue=mv, sell_venue=mv, buy_price=mb.best_bid if buy else mb.best_ask, sell_price=mb.best_bid if buy else mb.best_ask,
                          source_event_ids=(mb.last_event_id or "", mb.last_event_id or ""))
        plan = self._dispatch(SimpleNamespace(strategy_id="sor_parent", maker_venue_of=lambda _oid: mv), opp, now, self.wall_ns(), primary_ioc_cap=cap,
                              **({"one_leg_side": Side.BUY if buy else Side.SELL} if one_leg else {}))
        refused = TradingSession._plan_refusal(self, plan)                   # owner 5 Dec: the stop that refused this slice (the _dispatch stop, or the OMS / layer rejection of its plan)
        self.ledger.record("PARENT_SLICE", now, sent=plan is not None, tactic=tactic, maker_venue=mv, hedge_venue=hv,
                           plan_state=plan.state.value if plan is not None else "", **({"ioc_cap": str(cap)} if cap is not None else {}), **({"refused_by": refused} if refused else {}), **rec)

    def _sor_adaptive(self, it, now: int, k: int, fixed_size: float, lot: float, working: float = 0.0) -> dict:
        """Optimal-execution note of 8 Dec, Step S1 (sor.parent.algo.adaptive shadow | enforce): the adaptive child of this slice, re-solved from where the parent stands. Reads only.
        remaining = the parent's quantity less its fills; time left = to the parent's deadline; dt = the slice interval (twap: duration / slices, vwap: bucket_s; adaptive_settings.dt_s overrides).
        sigma (amendment a/b): the standard deviation of 1 s changes over 30 s (strategies/edge.AdverseFeatures, fed by _sor_step) of the hedge venue's mid (risk_basis outright) or of the net
        cross-venue gap, maker mid less hedge mid (gap); price units per square root of a second. eta (step 5, amendment d): venue_selector.book_eta on the hedge side of the consolidated book of the
        hedge venue(s) the router can reach, net of our own unrefilled takes (OMS._decision_book), at the fixed child size; eta_flow (record only unless eta_source flow): Y sigma_daily (q/V)^delta
        with V the expected volume in one slice from the lookback. lambda (amendment c) = 3 eta0 / (sigma0^2 T0^2) from the settings. Minimum child (amendment e): one lot, the minimum notional and
        the message budget. A funding time inside the horizon (8 h UTC grid, ASSUMED) and dt below own_refill_tau_s are recorded. Returns the record; the child is in it when status is ok."""
        from .ems.venue_selector import adaptive_child, adaptive_estimates, book_eta, depth_form_eta, flow_cost_bps, liquidity_multiplier, measured_waiting_sigma
        a = self._sor_algo
        st, inst, now_s, buy = a["adaptive_settings"], self.cfg.instrument_id, now / 1e9, it.side == "buy"
        mv, hv = a["maker_venue"], a["hedge_venue"]
        one_leg = bool(a.get("one_leg"))
        if one_leg:                                                      # 11 Dec: a one-leg parent: outright risk of the execution venue's mid, eta from the side its own child takes
            hv = mv
        hvs = sorted({h for _r, h in a["routes"]}) if a.get("routes") else [hv]
        dt = float(st.get("dt_s") or self._sor_adaptive_dt)
        remaining, left = max(0.0, float(it.qty) - float(it.filled_qty)), it.deadline_ts - now_s
        tracker = self._sor_adaptive_vol
        if st["risk_basis"] == "gap":
            sigma, sigma_src = tracker.vol_abs("gap"), f"net gap {mv} mid - {hv} mid, 1 s changes over 30 s"
        else:
            sigma, sigma_src = tracker.vol_abs(hv), f"{hv} mid, 1 s changes over 30 s"
        merged: dict = {}
        for v in hvs:                                                    # the hedge leg of a buy parent sells into bids; of a sell parent buys from asks
            b = self.oms._decision_book(self.books.get((v, inst)))
            if b is not None and b.bids and b.asks:
                for p, x in (((b.asks if buy else b.bids) if one_leg else (b.bids if buy else b.asks))).items():     # one-leg: a buy child takes asks
                    merged[p] = merged.get(p, Decimal("0")) + x
        bids_side = (not buy) if one_leg else buy                        # the side walked is bids (best = highest) or asks (best = lowest)
        levels = sorted(merged.items(), key=lambda px: -px[0] if bids_side else px[0])
        q = max(float(fixed_size), lot)
        arrival = a.get("arrival_depth")                                 # N4c (10 Dec): the displayed book scaled to the depth expected at arrival (N3e); absent = today
        eb = book_eta(levels, q, dt, ratio=float(arrival["ratio"])) if arrival else book_eta(levels, q, dt)
        mid = None
        hb = self.books.get((hv, inst))
        if hb is not None and hb.bids and hb.asks:
            mid = float((hb.best_bid + hb.best_ask) / 2)
        lookback = float(self._sor_parent_cfg["lookback_s"])
        vol_slice = self._sor_volume / lookback * dt if lookback > 0 else None
        fy = (st.get("flow_y") or {}).get(hv) or {}
        sd_bps = (tracker.vol_abs(hv) / mid * 1e4 * math.sqrt(86400.0)) if (tracker.vol_abs(hv) is not None and mid) else None
        ef = flow_cost_bps(fy.get("y"), sd_bps, q, vol_slice, fy.get("delta"))
        n4 = {}                                                          # N4 (10 Dec): each key written only when its own switch or setting is given
        if st.get("eta_source", "book") == "flow":
            eta = (ef["cost_bps"] / 1e4 * mid * dt / q) if ef["status"] == "ok" and mid else None
        elif st.get("eta_source") == "book_fit" and eb.get("status") == "short":   # N4c: past the displayed book only, N3a's depth form; never both
            df = st["depth_form"]
            fe = depth_form_eta(levels, q, dt, mid, b=float(df["b"]), delta=float(df["delta"]), band_bps=float(df["band_bps"]), qd_max=float(df["qd_max"]))
            eta, n4["eta_from"], n4["depth_form"] = fe.get("eta"), "depth_form", fe
        else:
            eta = eb.get("eta")
            if st.get("eta_source") == "book_fit":
                n4["eta_from"] = "book_walk"
        if st.get("fixed_inputs"):                                       # S3 arm fixed kappa: the settings' sigma0 and eta0 in place of the measured ones (both still recorded)
            sigma, eta, sigma_src = float(st["sigma0"]), float(st["eta0"]), f"sigma0 (fixed_inputs; measured {sigma_src}: {sigma})"
        if st.get("risk_source", "settings") == "measured":             # N4a: the waiting risk from the measured table (N3b / N3c), the live sigma kept in the record
            ms = measured_waiting_sigma(st.get("risk_table"), st["risk_basis"], left, mid)
            n4["risk_measured"] = {**ms, "live_sigma": sigma}
            sigma, sigma_src = ms["sigma"], f"measured table ({ms['why']})"
        lam = 3.0 * float(st["eta0"]) / (float(st["sigma0"]) ** 2 * float(st["normal_horizon_s"]) ** 2)
        min_notional = float(st.get("min_notional_usd", 0.0))
        min_child = lot
        if min_notional > 0 and mid:
            min_child = max(min_child, math.ceil(min_notional / mid / lot - 1e-9) * lot)
        budget = st.get("max_children")
        if budget:
            left_msgs = max(1, int(budget) - self._sor_sends)
            min_child = max(min_child, math.ceil(remaining / left_msgs / lot - 1e-9) * lot)
        extra = {}
        lt = a.get("liquidity_timing")                                    # N4b: Almgren 2012 liquidity timing
        if lt:
            lm = liquidity_multiplier(eta, float(lt.get("eta_normal", st["eta0"])), float(lt["g"]), float(lt["m_min"]), float(lt["m_max"]), time_left_s=left, dt_s=dt,
                                      half_life_s=float(lt["half_life_s"]), sigma=sigma, prev=self._sor_adaptive_prev, jump_band=float(lt["jump_band"]))
            n4["liquidity_timing"], extra["m"] = lm, lm["m"]
        dd = a.get("delay_drift")                                         # N4d: record, or use as a linear holding cost (the rate with its window, N3b is concave)
        if isinstance(dd, dict) and dd["mode"] != "off":
            mu = float(dd["rate_bps_per_s"]) / 1e4 * mid if mid else None
            n4["delay_drift"] = {"mode": dd["mode"], "rate_bps_per_s": float(dd["rate_bps_per_s"]), "window_s": float(dd["window_s"]), "expected_wait_drift_bps": float(dd["rate_bps_per_s"]) * dt,
                                 "per_fill_delay_drift_bps": float(dd["bps_at_delay"]), "delay_ms": float(dd["delay_ms"]), "mu_price_per_unit_s": mu, "label": dd["label"]}
            if dd["mode"] == "use" and mu:
                extra["drift"] = mu
        r = adaptive_child(remaining, left, dt, sigma, eta, lam, float(st.get("delta", 1.0)), kappa_tau_max=st.get("kappa_tau_max"), lot=lot, min_child=min_child,
                           prev=self._sor_adaptive_prev, change_band=float(st.get("change_band", 0.0)), path=st.get("path"), **extra)
        if r["status"] == "ok":
            self._sor_adaptive_prev = {"sigma": r["inputs"]["sigma"], "eta": r["inputs"]["eta"], "kappa": r["kappa"]}
        grid = 8 * 3600
        nxt = (int(now_s) // grid + 1) * grid
        horizon = r.get("tau_s", left)
        rec = {"mode": a["adaptive"], "status": r["status"], **({"reason": r["reason"]} if "reason" in r else {}), "risk_basis": st["risk_basis"], "sigma": sigma, "sigma_source": sigma_src,
               "eta_used": eta, "eta_source": st.get("eta_source", "book"), "eta_book": eb, "eta_flow": ef, "lambda": lam, "lambda_from": {k: st[k] for k in ("eta0", "sigma0", "normal_horizon_s", "label")},
               "remaining": round(remaining, 9), "time_left_s": round(left, 6), "dt_s": dt, "fixed_child": round(float(fixed_size), 9), "min_child": round(min_child, 9),
               "funding_in_horizon": ({"at_s": nxt, "basis": "8 h UTC grid, ASSUMED"} if nxt <= now_s + horizon else None), "units": r["units"]}
        bc = TradingSession._sor_adaptive_basis(self, st, dt, it.side)              # G8 / G1e (Block G, 11 Dec): the eta0 basis against this slice's own, and the path
        rec["eta0_basis"] = {"stated": st.get("eta0_basis"), "own": bc["own"], "check": bc["check"], **({"mismatch": bc["mismatch"]} if bc["mismatch"] else {})}
        rec["sigma0_basis"] = {"stated": st.get("sigma0_basis"), "own": st["risk_basis"], "check": bc["sigma0_check"]}      # owner 12 Dec
        rec["path"] = bc["path"]
        eta_from = "settings" if st.get("fixed_inputs") else n4.get("eta_from", {"flow": "flow"}.get(st.get("eta_source", "book"), "book_walk"))
        rec["estimates"] = adaptive_estimates(st, eta=eta, eta_source=eta_from, sigma=sigma, sigma_source=sigma_src, risk_basis=st["risk_basis"], lam=lam, own=bc["own"], extras=a)    # G3a
        if st.get("own_refill_tau_s") is not None:
            rec["dt_below_own_refill_tau"] = dt < float(st["own_refill_tau_s"])
        if arrival:
            n4["arrival_ratio"] = float(arrival["ratio"])
        cv = st.get("cross_venue")                                         # N4e: record only; the expected move of the maker venue per the child's hedge-venue cost (N3f)
        if cv:
            cost_bps = (eta * q / dt / mid * 1e4) if (eta and mid) else None
            n4["cross_venue"] = {"child_cost_bps": cost_bps, **{f"maker_move_{h}_bps": (float(cv[f"coef_{h}"]) * cost_bps if cost_bps is not None else None) for h in ("now", "10s", "60s")},
                                 "source": cv["source"], "label": "record only"}
        rec.update(n4)
        if r["status"] == "ok":
            rec.update({key: r[key] for key in ("kappa", "k_discrete", "T_star_s", "tau_s", "kappa_tau", "child", "notes")})
            rec["T_star_s"] = None if math.isinf(r["T_star_s"]) else r["T_star_s"]
            rec["increment"] = round(max(0.0, r["child"] - working), 9)    # the child less what of the parent already works: what this slice would add (the fixed path's size is fixed_child)
            rec["differs_by_more_than_a_lot"] = abs(rec["increment"] - float(fixed_size)) > lot + 1e-9
        return rec

    def _sor_adaptive_check(self, cfg, algo: dict, interval: float) -> None:
        """S1 (optimal-execution note of 8 Dec): validate sor.parent.algo.adaptive (off | shadow | enforce; absent = off) and adaptive_settings, given with shadow or enforce and only then.
        enforce is for TEST profiles only (they may never send orders), as execution.hedge.plan_choice enforce. Sets the volatility tracker and the slice interval when on."""
        from .ems.venue_selector import ADAPTIVE_ETA_SOURCES, ADAPTIVE_MODES, ADAPTIVE_RISK_BASES, ADAPTIVE_SETTINGS_OPTIONAL, ADAPTIVE_SETTINGS_REQUIRED
        mode, st = algo.get("adaptive", "off"), algo.get("adaptive_settings")
        if mode not in ADAPTIVE_MODES:
            raise ValueError(f"sor.parent.algo.adaptive must be one of {ADAPTIVE_MODES}, got {mode!r}")
        n4_keys = [k for k in ("liquidity_timing", "arrival_depth", "delay_drift") if algo.get(k) not in (None, "off")]
        if mode == "off":
            if st is not None:
                raise ValueError("sor.parent.algo.adaptive_settings is given with adaptive shadow or enforce, and only then")
            if n4_keys:
                raise ValueError(f"sor.parent.algo.{n4_keys[0]} acts on the adaptive child: it needs sor.parent.algo.adaptive shadow or enforce")
            return
        pos = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and float(v) > 0
        flow = (st or {}).get("flow_y") if isinstance(st, dict) else None
        if (not isinstance(st, dict) or not set(ADAPTIVE_SETTINGS_REQUIRED) <= set(st) <= set(ADAPTIVE_SETTINGS_REQUIRED + ADAPTIVE_SETTINGS_OPTIONAL)
                or st["risk_basis"] not in ADAPTIVE_RISK_BASES or not all(pos(st[k]) for k in ("normal_horizon_s", "eta0", "sigma0"))
                or not isinstance(st["label"], str) or not st["label"].strip()
                or any(k in st and not pos(st[k]) for k in ("kappa_tau_max", "dt_s", "min_notional_usd", "own_refill_tau_s"))
                or not (0.0 <= float(st.get("change_band", 0.0)) < 1.0) or isinstance(st.get("change_band"), bool)
                or not (pos(st.get("delta", 1.0)) and float(st.get("delta", 1.0)) <= 1.0)
                or st.get("eta_source", "book") not in ADAPTIVE_ETA_SOURCES
                or ("max_children" in st and (isinstance(st["max_children"], bool) or not isinstance(st["max_children"], int) or st["max_children"] < 1))
                or (flow is not None and not (isinstance(flow, dict) and all(isinstance(r, dict) and set(r) == {"y", "delta"} and pos(r["y"]) and pos(r["delta"]) and float(r["delta"]) <= 1.0
                                                                              for r in flow.values())))
                or (st.get("eta_source") == "flow" and not flow)):
            raise ValueError(f"sor.parent.algo.adaptive_settings must hold {ADAPTIVE_SETTINGS_REQUIRED} (risk_basis {ADAPTIVE_RISK_BASES}; normal_horizon_s, eta0, sigma0 > 0 in "
                             f"venue_selector.ADAPTIVE_UNITS; label: who set them, when, from which days) and may hold {ADAPTIVE_SETTINGS_OPTIONAL} (kappa_tau_max, dt_s, min_notional_usd, "
                             f"own_refill_tau_s > 0; 0 <= change_band < 1; 0 < delta <= 1; eta_source {ADAPTIVE_ETA_SOURCES}, flow needs flow_y; max_children an integer >= 1; "
                             "flow_y {VENUE: {y: > 0, delta: 0..1}})")
        if "fixed_inputs" in st and not isinstance(st["fixed_inputs"], bool):
            raise ValueError("sor.parent.algo.adaptive_settings.fixed_inputs must be true or false (true: sigma0 and eta0 in place of the measured sigma and eta; S3 arm fixed kappa)")
        TradingSession._sor_adaptive_check_n4(algo, st)
        one_leg = bool((getattr(self, "_sor_algo", None) or {}).get("one_leg"))     # amendment a, checked here for both kinds of parent (G5, Block G 11 Dec: the pair rule is new, no switch)
        if one_leg and st["risk_basis"] != "outright":
            raise ValueError("sor.parent.one_leg: the adaptive controller's risk_basis must be outright (amendment a: a one-leg order carries outright risk; there is no gap)")
        if not one_leg and st["risk_basis"] != "gap":
            raise ValueError("sor.parent.algo.adaptive on a pair parent: risk_basis must be gap (amendment a: unexecuted quantity of a hedged pair risks the cross-venue gap, not the price)")
        from .ems.venue_selector import ADAPTIVE_PATHS, SIGMA0_BASES, eta0_basis_problem
        if "eta0_basis" in st and eta0_basis_problem(st["eta0_basis"]):        # G8 (Block G, 11 Dec): the basis eta0 was measured on
            raise ValueError("sor.parent.algo.adaptive_settings." + eta0_basis_problem(st["eta0_basis"]))
        if "sigma0_basis" in st and st["sigma0_basis"] not in SIGMA0_BASES:      # owner 12 Dec: the risk sigma0 measured
            raise ValueError(f"sor.parent.algo.adaptive_settings.sigma0_basis must be one of {SIGMA0_BASES} (the risk sigma0 measured)")
        if "path" in st:                                                         # G1d (Block G, 12 Dec): the exact path; one correction of the path at a time
            if st["path"] not in ADAPTIVE_PATHS:
                raise ValueError("sor.parent.algo.adaptive_settings.path must be exact (absent: the sinh path)")
            dd = algo.get("delay_drift")
            other = [k for k in ("kappa_tau_max", "change_band") if st.get(k)] + (["eta_source " + st["eta_source"]] if st.get("eta_source", "book") != "book" else []) + \
                (["liquidity_timing"] if algo.get("liquidity_timing") else []) + (["delay_drift use"] if isinstance(dd, dict) and dd["mode"] == "use" else [])
            if other:
                raise ValueError(f"sor.parent.algo.adaptive_settings.path exact is not built with {', '.join(other)}")
        if mode == "enforce":
            TradingSession._sor_require_test_profile(cfg, "sor.parent.algo.adaptive enforce")
            chk = TradingSession._sor_adaptive_basis(self, st, float(st.get("dt_s") or interval))
            if chk["enforce_refusal"]:                                           # G8b/c and G1e: shadow records the same check on every slice and is allowed
                raise ValueError(f"sor.parent.algo.adaptive enforce refused: {chk['enforce_refusal']} (Block G, 11 Dec: G8 eta0 basis, G1e path); use shadow")
        from .strategies.edge import AdverseFeatures
        self._sor_adaptive_vol, self._sor_adaptive_dt = AdverseFeatures(30.0), float(interval)

    def _sor_adaptive_basis(self, st: dict, dt: float, parent_side: str | None = None) -> dict:
        """G8 / G1e (Block G, 11 Dec): venue_selector.adaptive_basis_check on this parent's own basis: dt = the controller's decision interval; venues = the hedge venue(s) its eta walks (a one-leg
        parent: its execution venue); side = the book side walked (a pair buy parent's hedge sells into bids; a one-leg buy takes asks). Unknown venues (no parent set up) never match."""
        from .ems.venue_selector import adaptive_basis_check
        a = getattr(self, "_sor_algo", None) or {}
        one_leg = bool(a.get("one_leg"))
        venues = [a.get("maker_venue")] if one_leg else ([h for _r, h in a["routes"]] if a.get("routes") else [a.get("hedge_venue")])
        buy = str(parent_side or (getattr(self, "_sor_parent_cfg", None) or {}).get("side", "")).lower() == "buy"     # the slice's parent side, else the configured one
        side = ("ask" if buy else "bid") if one_leg else ("bid" if buy else "ask")
        return adaptive_basis_check(st.get("eta0_basis"), sigma0_basis=st.get("sigma0_basis"), risk_basis=st["risk_basis"], dt_s=dt, venues=venues, side=side, delta=float(st.get("delta", 1.0)),
                                    eta_source=st.get("eta_source", "book"), path=st.get("path"))

    @staticmethod
    def _sor_adaptive_check_n4(algo: dict, st: dict) -> None:
        """N4 (10 Dec): validate the controller corrections; each absent = today. adaptive_settings: risk_source settings | measured with risk_table {var_bps2_per_s > 0,
        half_life_s > 0 (optional), status OBSERVATIONAL, source} (outright needs it; gap without it = urgency zero; not with fixed_inputs); eta_source book_fit with depth_form
        {b > 0, 0 < delta <= 1, band_bps > 0, qd_max > 0, status OBSERVATIONAL, source}; cross_venue {coef_now, coef_10s, coef_60s >= 0, source} (record only). sor.parent.algo:
        liquidity_timing {g > 0, 0 < m_min <= 1 <= m_max, half_life_s > 0, jump_band > 0, label, eta_normal > 0 optional}; arrival_depth {ratio in (0, 1], label};
        delay_drift {mode off | record | use, rate_bps_per_s >= 0, window_s > 0, bps_at_delay >= 0, delay_ms >= 0, label}. A table must be OBSERVATIONAL to steer anything."""
        from .ems.venue_selector import ADAPTIVE_RISK_SOURCES, DELAY_DRIFT_MODES, LIQUIDITY_TIMING_KEYS
        fin = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
        pos = lambda v: fin(v) and float(v) > 0
        text = lambda v: isinstance(v, str) and v.strip() != ""
        rs, rt = st.get("risk_source", "settings"), st.get("risk_table")
        if rs not in ADAPTIVE_RISK_SOURCES:
            raise ValueError(f"sor.parent.algo.adaptive_settings.risk_source must be one of {ADAPTIVE_RISK_SOURCES}, got {rs!r}")
        if rt is not None and (rs != "measured" or not isinstance(rt, dict) or not {"var_bps2_per_s", "status", "source"} <= set(rt) <= {"var_bps2_per_s", "half_life_s", "status", "source"}
                               or not pos(rt["var_bps2_per_s"]) or ("half_life_s" in rt and not pos(rt["half_life_s"])) or rt["status"] != "OBSERVATIONAL" or not text(rt["source"])):
            raise ValueError("sor.parent.algo.adaptive_settings.risk_table goes with risk_source measured and is {var_bps2_per_s: > 0, half_life_s: > 0 (optional), status: OBSERVATIONAL, "
                             "source: the table and its sha256}")
        if rs == "measured" and (st.get("fixed_inputs") or (st["risk_basis"] == "outright" and rt is None)):
            raise ValueError("sor.parent.algo.adaptive_settings.risk_source measured: not with fixed_inputs; risk_basis outright needs a risk_table (gap without one = urgency zero)")
        df = st.get("depth_form")
        if (st.get("eta_source") == "book_fit") != (df is not None) or (df is not None and (
                not isinstance(df, dict) or set(df) != {"b", "delta", "band_bps", "qd_max", "status", "source"} or not all(pos(df[k]) for k in ("b", "delta", "band_bps", "qd_max"))
                or float(df["delta"]) > 1.0 or df["status"] != "OBSERVATIONAL" or not text(df["source"]))):
            raise ValueError("sor.parent.algo.adaptive_settings.eta_source book_fit goes with depth_form {b: > 0, delta: 0..1, band_bps: > 0, qd_max: > 0, status: OBSERVATIONAL, source}, "
                             "and depth_form only with it")
        cv = st.get("cross_venue")
        if cv is not None and (not isinstance(cv, dict) or set(cv) != {"coef_now", "coef_10s", "coef_60s", "source"}
                               or not all(fin(cv[k]) and float(cv[k]) >= 0 for k in ("coef_now", "coef_10s", "coef_60s")) or not text(cv["source"])):
            raise ValueError("sor.parent.algo.adaptive_settings.cross_venue must be {coef_now, coef_10s, coef_60s: >= 0, source} (record only)")
        lt = algo.get("liquidity_timing")
        if lt is not None and (not isinstance(lt, dict) or not set(LIQUIDITY_TIMING_KEYS) <= set(lt) <= set(LIQUIDITY_TIMING_KEYS) | {"eta_normal"}
                               or not all(pos(lt[k]) for k in ("g", "m_min", "m_max", "half_life_s", "jump_band")) or not float(lt["m_min"]) <= 1.0 <= float(lt["m_max"])
                               or ("eta_normal" in lt and not pos(lt["eta_normal"])) or not text(lt["label"])):
            raise ValueError("sor.parent.algo.liquidity_timing must be {g: > 0, m_min: (0, 1], m_max: >= 1, half_life_s: > 0, jump_band: > 0, label[, eta_normal: > 0]} (g, m_min, m_max ASSUMED)")
        ad = algo.get("arrival_depth")
        if ad is not None and (not isinstance(ad, dict) or set(ad) != {"ratio", "label"} or not pos(ad["ratio"]) or float(ad["ratio"]) > 1.0 or not text(ad["label"])):
            raise ValueError("sor.parent.algo.arrival_depth must be {ratio: (0, 1], label} (N3e arrival-to-decision depth ratio)")
        dd = algo.get("delay_drift")
        if dd is not None and dd != "off" and (not isinstance(dd, dict) or set(dd) != {"mode", "rate_bps_per_s", "window_s", "bps_at_delay", "delay_ms", "label"}
                                                or dd["mode"] not in DELAY_DRIFT_MODES or not all(fin(dd[k]) and float(dd[k]) >= 0 for k in ("rate_bps_per_s", "bps_at_delay", "delay_ms"))
                                                or not pos(dd["window_s"]) or not text(dd["label"])):
            raise ValueError(f"sor.parent.algo.delay_drift must be off or {{mode: {DELAY_DRIFT_MODES}, rate_bps_per_s: >= 0, window_s: > 0 (the rate's window; N3b is concave), "
                             "bps_at_delay: >= 0, delay_ms: >= 0, label}")

    @staticmethod
    def _sor_require_test_profile(cfg, what: str) -> None:
        """A parent setting that changes what is sent outside today's rules (S1 adaptive enforce, S3 child_tactic ioc) is allowed in a TEST profile only (config.PROFILE_LIFECYCLE)."""
        from .config import TEST, profile_lifecycle
        origin = str(getattr(cfg, "origin", ""))
        if profile_lifecycle(origin[len("profile:"):] if origin.startswith("profile:") else None) != TEST:
            raise ValueError(f"{what} is allowed in a TEST profile only (optimal-execution note of 8 Dec); use shadow or leave it off")

    def _sor_passive_shadow(self, it, now: int, u: str, k: int, size: float, adaptive: dict | None = None) -> None:
        """Build instructions of 7 Dec, Step 11 (shadow): one PARENT_PASSIVE_SHADOW row per slice about to be sent. Fair value = the net-of-fee consolidated mid over the parent's venues with a
        valid two-sided book (venue_selector.fair_value_signal); costs in bps against it, fees in: take = the maker venue's far touch at its taker fee, passive = its near touch at its maker
        fee; the rule is venue_selector.passive_seek_choice. Reads the books and fees only; sends nothing and changes nothing (p is configured, UNVALIDATED)."""
        from .ems.venue_selector import fair_value_signal, passive_seek_choice
        from .fees import Liquidity
        a, inst = self._sor_algo, self.cfg.instrument_id
        ps, mv = a["passive_seek"], a["maker_venue"]
        fees = self.cfg.instruments.fee_schedule
        books, taker = {}, {}
        for v in (self._sor_parent_cfg.get("venues") or self.cfg.venues):
            b = self.books.get((v, inst))
            if b is not None and b.bids and b.asks and b.state == BookState.VALID:
                books[v] = (b.best_bid, b.best_ask)
                taker[v] = float(fees.raw_rate_bps(v, inst, Liquidity.TAKER, now))
        sig = fair_value_signal(books, mv, taker)
        actual = "PASSIVE" if u == "on_schedule" else ("IOC_CAPPED" if a.get("behind_ioc", True) else "PASSIVE_BEHIND_IOC_OFF")
        row = {"parent_order": it.intent_id, "slice": k, "urgency": u, "size": round(size, 9), "actual_tactic": actual, "router": a.get("router") or "fixed",
               "label": "SHADOW; fill_prob ASSUMED and UNVALIDATED (no own fills); C_take_later = C_take now (no drift, ASSUMED)",
               **({"adaptive_enforced": {"child": adaptive.get("child"), "increment": adaptive.get("increment"), "kappa_tau": adaptive.get("kappa_tau")}} if adaptive else {})}   # N4g
        if sig is None:
            self.ledger.record("PARENT_PASSIVE_SHADOW", now, would="UNKNOWN", why="no valid two-sided book on the maker venue", **row)
            return
        fv, (bid, ask) = sig["fair_value"], (float(books[mv][0]), float(books[mv][1]))
        maker = float(fees.raw_rate_bps(mv, inst, Liquidity.MAKER, now))
        if it.side == "buy":
            c_take, c_passive = (ask * (1 + taker[mv] / 1e4) - fv) / fv * 1e4, (bid * (1 + maker / 1e4) - fv) / fv * 1e4
        else:
            c_take, c_passive = (fv - bid * (1 - taker[mv] / 1e4)) / fv * 1e4, (fv - ask * (1 - maker / 1e4)) / fv * 1e4
        choice = passive_seek_choice(side=it.side, urgency=u, time_left_s=it.deadline_ts - now / 1e9, deadline_s=float(ps["deadline_s"]), signal_bps=sig["signal_bps"],
                                     favour_bps=float(ps["favour_bps"]), fill_prob=float(ps["fill_prob"]), c_passive_bps=c_passive, c_take_bps=c_take, c_wait_bps=float(ps["wait_cost_bps"]))
        self.ledger.record("PARENT_PASSIVE_SHADOW", now, would=choice["action"], why=choice["why"], fair_value=round(fv, 9), signal_bps=round(sig["signal_bps"], 6),
                           venues=sig["venues"], maker_mid=round(sig["maker_mid"], 9), maker_bid=bid, maker_ask=ask, taker_bps=round(taker[mv], 6), maker_bps=round(maker, 6),
                           **{x: round(choice[x], 6) for x in ("e_rest_bps", "c_take_bps", "c_passive_bps", "c_wait_bps", "fill_prob")}, favours_wait=choice["favours_wait"],
                           agrees=(choice["action"] == "POST") == (actual.startswith("PASSIVE")), **row)

    def _sor_route_children(self, it, now: int, u: str, size: float, k: int, rec: dict) -> None:
        """Owner 6 Dec ("build R, the router step per slice"; Ariel 4.2): the algo hands over (urgency, size, price limit); venue_selector.route_slice picks the route(s), size and tactic from this
        slice's route_inputs (rank_routes: B1 eligibility, B2 cost), each route's room under the venue cap (leg_venue_rooms, both legs) and, for the behind IOC, each rest venue's taker fee and
        book. One PARENT_ROUTE_DECISION row holds route_slice's inputs and result (rank_routes is rebuilt from route_inputs, so the record alone reproduces it); one PARENT_SLICE row per child.
        Each child is a hedged pair on its route (rest venue -> mapped hedge venue), dispatched with rest_venue so the OMS rests it there."""
        from types import SimpleNamespace
        from .ems.layer import limit_on_grid
        from .ems.venue_selector import _route_inputs_from_record, rank_routes, route_inputs_record, route_slice
        from .fees import Liquidity
        obs, a, inst = self.intent_observer, self._sor_algo, self.cfg.instrument_id
        buy, other = it.side == "buy", ("sell" if it.side == "buy" else "buy")
        hr = abs(float(getattr(it, "hedge_ratio", 0.0) or 0.0))
        cands, inputs, routes = [], {}, []
        fixed = tuple(a["routes"][0])
        for rv, hv in a["routes"]:
            rooms = obs.layer.leg_venue_rooms([(rv, it.side, 1.0)] + ([(hv, other, hr)] if hr > 1e-9 else []), own_parent=it.intent_id)
            lot = max(float(self.cfg.instruments.get(rv, inst).quantity_step), float(self.cfg.instruments.get(hv, inst).quantity_step))   # owner 6 Dec fix 2: valid on both legs
            room = None if rooms is None else round(min(rooms), 9)
            q = math.floor(max(0.0, size if room is None else min(size, room)) / lot + 1e-9) * lot      # owner 6 Dec fix 1: B1 at what this route can take, not the whole slice
            cands.append({"rest": rv, "hedge": hv, "room": room, "lot": lot, "eligibility_qty": round(q, 9),
                          **({"hedge_room": round(rooms[1], 9)} if rooms is not None and len(rooms) > 1 else {})})     # a hedge venue shared by two routes: one room across the children
            if q >= lot - 1e-12:                                               # below one lot: not evaluated (route_slice reads no ranked entry: BELOW_ONE_LOT; NO_RANKED_ROUTE before 6 Dec)
                key = f"{rv}>{hv}"
                inputs[key] = route_inputs_record(self.route_inputs(role="rest", side=it.side, qty=round(q, 9), now_ns=now))
                st, co, nep = _route_inputs_from_record(inputs[key])
                routes += [r for r in rank_routes(st, co, fixed=fixed, not_evaluable_passes=nep)["routes"] if (r["rest"], r["hedge"]) == (rv, hv)]
        behind_ioc = bool(a.get("behind_ioc", True))                                # owner 6 Dec (Ariel 7.1): ON unless set false
        takers = None
        if u == "behind" and behind_ioc:
            takers = {}
            for c in cands:
                b = self.books.get((c["rest"], inst))
                if b is None or not b.bids or not b.asks:
                    continue
                lv = sorted(b.asks.items())[:20] if buy else sorted(b.bids.items(), reverse=True)[:20]
                takers[c["rest"]] = {"taker_bps": float(self.cfg.instruments.fee_schedule.raw_rate_bps(c["rest"], inst, Liquidity.TAKER, now)), "levels": [[float(p), float(q)] for p, q in lv]}
        args = {"urgency": u, "size": round(size, 9), "side": it.side, "limit": float(it.worst_price) if (u == "behind" and behind_ioc) else None, "behind_ioc": behind_ioc,
                "candidates": cands, "takers": takers,
                **{key: a[key] for key in ("behind_cost", "behind_no_depth") if key in a}}          # user 7 Dec (items 9, 10, 11): only when set, so the record is unchanged when off
        decision = route_slice(**args, ranked={"routes": routes})
        if decision["action"] == "NONE" and decision["reason"] == "VENUE_CAP_NOTHING_LEFT":
            if self._sor_room_out:                                             # recorded once, then no row and no send until a route has room again (as the fixed path)
                return
            self._sor_room_out = True
        else:
            self._sor_room_out = False
        # user 6 Dec (record-only): what is due and unfilled is below every route's minimum order (each candidate fails only on LOT_TICK_NOTIONAL_INVALID or is BELOW_ONE_LOT; nothing working, no cap
        # clipped): written once per slice and amount, as VENUE_CAP_NOTHING_LEFT; it is still evaluated each time, and any other outcome clears it
        below_min = (decision["action"] == "NONE" and decision["reason"] == "NO_ELIGIBLE_ROUTE" and not rec.get("binding_cap") and obs.layer._parent_working(it.intent_id) <= 1e-9
                     and all(c["reasons"] and all(r == "BELOW_ONE_LOT" or r.endswith(":LOT_TICK_NOTIONAL_INVALID") for r in c["reasons"]) for c in decision["choices"]))
        if below_min:
            key = (k, round(float(rec["due"]) - it.filled_qty, 9))
            if getattr(self, "_sor_below_min", None) == key:
                return
            self._sor_below_min = key
        else:
            self._sor_below_min = None
        self.ledger.record("PARENT_ROUTE_DECISION", now, parent_order=it.intent_id, slice=k, route_inputs=inputs, fixed=list(a["routes"][0]), **args,
                           decision={x: decision[x] for x in ("schema", "action", "reason", "children", "choices")})
        if decision["action"] == "NONE":
            self.ledger.record("PARENT_SLICE", now, sent=False, why="router: " + ("SHORTFALL_BELOW_MINIMUM" if below_min else decision["reason"]), router="per_slice",
                               **({"shortfall": self._sor_below_min[1]} if below_min else {}), **rec)
            return
        fingerprint = ""
        if self.oms.eligibility_policy is not None:                        # the same two-book alignment a strategy signal carries (the OMS checks it again at send)
            hidden = self.oms.hidden_venues() if self.oms.hidden_venues is not None else ()
            elig = self.oms.eligibility_policy.evaluate(self.books, now, **({"exclude": tuple(hidden)} if hidden else {}))
            if not elig.eligible:
                self.ledger.record("PARENT_SLICE", now, sent=False, why="books not eligible: " + ",".join(elig.reasons), router="per_slice", **rec)
                return
            fingerprint = elig.fingerprint
        lots = {c["rest"]: c["lot"] for c in cands}
        for i, ch in enumerate(decision["children"]):
            rv, hv = ch["rest"], ch["hedge"]
            crec = {**rec, "size": ch["qty"], "router": "per_slice", "route_reason": decision["reason"], "child": i}
            rb, hb = self.books.get((rv, inst)), self.books.get((hv, inst))
            if rb is None or hb is None or not (rb.bids and rb.asks and hb.bids and hb.asks):
                self.ledger.record("PARENT_SLICE", now, sent=False, why="no two-sided book on the rest or hedge venue", maker_venue=rv, hedge_venue=hv, **crec)
                continue
            lot = lots[rv]
            self._sor_sends += 1
            opp = Opportunity(opportunity_id=f"sor-{it.intent_id}-slice{k}-send{self._sor_sends}", strategy_id="sor_parent", instrument_id=inst, observed_ts_ns=now, eligibility_fingerprint=fingerprint,
                              buy_venue=rv if buy else hv, sell_venue=hv if buy else rv,
                              buy_price=rb.best_bid if buy else hb.best_ask, sell_price=hb.best_bid if buy else rb.best_ask,
                              quantity=Decimal(str(round(ch["qty"] / lot) * lot)).quantize(Decimal(str(lot))), gross_edge_bps=Decimal("0"), estimated_net_edge_bps=Decimal("0"),
                              source_event_ids=(rb.last_event_id or "", hb.last_event_id or ""))
            cap = None
            if ch["tactic"] == "IOC_CAPPED":                                   # the parent's price cap on THIS venue's grid (never loosened), then D9 against our own quotes on this venue
                tick = self.cfg.instruments.get(rv, inst).tick_size
                cap = TradingSession._sor_self_cross_cap(self, it, rv, limit_on_grid(it.side, Decimal(str(it.worst_price)), tick), tick, now)
            plan = self._dispatch(SimpleNamespace(strategy_id="sor_parent", maker_venue_of=lambda _oid, v=rv: v), opp, now, self.wall_ns(), primary_ioc_cap=cap, rest_venue=rv)
            refused = TradingSession._plan_refusal(self, plan)
            self.ledger.record("PARENT_SLICE", now, sent=plan is not None, tactic=ch["tactic"], maker_venue=rv, hedge_venue=hv, plan_state=plan.state.value if plan is not None else "",
                               **({"ioc_cap": str(cap)} if cap is not None else {}), **({"refused_by": refused} if refused else {}), **crec)

    def _sor_self_cross_cap(self, it, venue: str, cap: Decimal, tick, now: int) -> Decimal:
        """D9 (owner 5 Dec, switch sor.self_cross_preference): prefer a price that does not reach our own resting quote on the other side of `venue`; preference, never a refusal. Moved out of
        _sor_slice unchanged (owner 6 Dec R) so the fixed path and the router path share it."""
        if not (getattr(self.cfg, "sor", None) or {}).get("self_cross_preference"):
            return cap
        buy = it.side == "buy"
        own = [o.limit_price for pl in self.oms.live_plans() for o in pl.children
               if o.venue == venue and o.limit_price is not None and str(o.time_in_force).upper() != "IOC" and o.side.value.lower() != it.side and order_may_be_live(pl, o)]
        if own:
            mine = min(own) if buy else max(own)
            if (buy and cap >= mine) or (not buy and cap <= mine):
                to = mine - Decimal(str(tick)) if buy else mine + Decimal(str(tick))
                self.oms.realism_counters["self_cross_preference"] = self.oms.realism_counters.get("self_cross_preference", 0) + 1
                self.ledger.record("SELF_CROSS_PREFERENCE", now, parent_order=it.intent_id, venue=venue, side=it.side, own_price=str(mine), from_cap=str(cap), to_cap=str(to),
                                   note="the cap moved one tick inside our own resting quote; still sent (no other venue for a parent slice); the venue's STP mode is the backstop")
                return to
        return cap

    def _check_split_venues(self, cfg) -> None:
        """D4: refused at start unless every split venue is a venue of this session (its book and trades come in, it holds capital) with an instrument record (and a margin section when margin is
        configured), the dispatch is fill-triggered, and every venue the strategy can rest on leaves at least two usable split venues once its own contract is excluded. On testnet each venue's private
        stream is the router's (checked per order at send, as for every venue)."""
        split = self.oms.hedge_policy.split_venues
        if self.oms.dispatch_policy != DispatchPolicy.FILL_TRIGGERED:
            raise ValueError("execution.routing.mode split runs only under fill-triggered dispatch (the hedge follows the maker fill)")
        margin_venues = set(getattr(cfg.margin, "venues", {}) or {}) if cfg.margin is not None else set()
        session_venues = tuple(cfg.venues) + tuple(getattr(cfg, "hedge_venues", ()) or ())          # K3: a hedge-only venue counts (the session start refuses hedge_venues until it is wired)
        for v, i in split:
            if v not in session_venues:
                raise ValueError(f"execution.routing.split names {v}, which is not a venue of this session (no book, no trades, no capital)")
            cfg.instruments.get(v, i)                                         # raises: unknown instrument
            if v not in cfg.initial_capital_by_venue:
                raise ValueError(f"execution.routing.split names {v}, which holds no capital in this session")
            if margin_venues and v not in margin_venues:
                raise ValueError(f"execution.routing.split names {v}, which has no margin section while margin is configured")
        resting = [m for m in self.maker_venues if m in cfg.venues] or list(cfg.venues)
        for m in resting:
            usable = [(v, i) for v, i in split if not (v == m and i == cfg.instrument_id)]
            if len(usable) < 2:
                raise ValueError(f"execution.routing.mode split refused: resting on {m} leaves {len(usable)} usable split venue(s); a split needs two (a split that cannot split is the fixed route)")

    # ---- Phase 3 D3 + D2 (owner 25 Nov "GO"): dynamic_role. OFF unless execution.routing.mode is dynamic_role (which needs the maker model's label). ------------------------------------------------------------
    @property
    def _dynamic_role(self) -> bool:
        obs = getattr(self, "intent_observer", None)
        return obs is not None and obs.layer.cfg.routing_mode == "dynamic_role"

    def _route_not_mapped(self, opportunity: Opportunity, maker_venue: str, now: int) -> bool:
        """K3B phase 2 step 5 (owner 2 Dec: refuse at dispatch): with three or more venues the opportunity's venues must be a mapped maker-to-hedge pair; True = refused (ROUTE_NOT_MAPPED).
        Coordinator 4 Dec: under dynamic_role / split in a TEST-lifecycle profile the map is the fallback pair only: an unmapped pair is counted (ROUTE_NOT_MAPPED_WAIVED) and dispatched."""
        route_map = getattr(self, "_route_map", None)
        if not route_map:
            return False
        hedge = opportunity.sell_venue if maker_venue == opportunity.buy_venue else opportunity.buy_venue
        if route_map.get(maker_venue) == hedge:
            return False
        if self._route_map_waived:
            self.route_not_mapped_waived = getattr(self, "route_not_mapped_waived", 0) + 1
            if self.route_not_mapped_waived <= 200:
                self.ledger.record("ROUTE_NOT_MAPPED_WAIVED", now, opportunity_id=opportunity.opportunity_id, maker_venue=maker_venue, hedge_venue=hedge, mapped_hedge_venue=route_map.get(maker_venue))
            return False
        self.route_not_mapped += 1
        self.ledger.record("ROUTE_NOT_MAPPED", now, opportunity_id=opportunity.opportunity_id, maker_venue=maker_venue, hedge_venue=hedge, mapped_hedge_venue=route_map.get(maker_venue))
        return True

    def _dynamic_route(self, strategy: Any, opportunity: Opportunity, now: int) -> str | None:
        """The resting venue of this package under dynamic_role. The ROLE is the one the strategy priced (its signal names the maker venue: the edge formula of that direction, fees, hedge VWAP); this
        step checks that route's B1 eligibility now (route_inputs + rank_routes) and applies D2: the fixed pair is the only fallback, and only when it is eligible NOW; a fallback to the fixed pair
        when the signal was priced for the other direction is not taken (the price would be wrong): the signal is skipped and the strategy evaluates the fixed direction on the next event.
        One DYNAMIC_ROUTE_DECISION per call, with the reasons. The maker model is labelled ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED."""
        from .ems.venue_selector import (DYNAMIC_DECISION_SCHEMA, NO_MAKER_VENUE_REASON, decide_dynamic_route, dynamic_route_failure, dynamic_route_needs_fixed,
                                         route_inputs_record)
        layer = self.intent_observer.layer
        pick = getattr(strategy, "maker_venue_of", None)
        chosen = pick(opportunity.opportunity_id) if pick is not None else None
        venues = (opportunity.buy_venue, opportunity.sell_venue)
        self.dynamic_route_counts = getattr(self, "dynamic_route_counts", {})

        def count(key: str) -> None:
            self.dynamic_route_counts[key] = self.dynamic_route_counts.get(key, 0) + 1
        if chosen not in venues:
            count("refused_no_maker_venue_from_strategy")
            self.ledger.record("DYNAMIC_ROUTE_DECISION", now, opportunity_id=opportunity.opportunity_id, action="NO_ROUTE", reason=NO_MAKER_VENUE_REASON, maker_model=DYNAMIC_LABEL,
                               inputs={"schema": DYNAMIC_DECISION_SCHEMA, "chosen": None, "venues": list(venues)})
            self._dispatch_stop = "route:NO_ROUTE:no maker venue from the strategy"
            return None
        other = venues[1] if chosen == venues[0] else venues[0]
        fixed = layer._routing                                         # the fixed pair (the profile's first maker venue rests): the only fallback
        if fixed is None and self._route_map:                          # coordinator 4 Dec: three or more venues: this decision's pair from the map (rest = the profile's maker venue in this opportunity, hedge = map[it])
            m = next((v for v in self.maker_venues if v in venues), None)
            fixed = (m, self._route_map[m]) if m in self._route_map else None

        def inputs_for(rest: str) -> dict:
            side = "buy" if rest == opportunity.buy_venue else "sell"   # the resting side on that venue: the buy venue rests a bid, the sell venue an ask
            return route_inputs_record(self.route_inputs(role="rest", side=side, qty=float(opportunity.quantity), now_ns=now))
        mine = inputs_for(chosen)                                       # EMS 4 Dec step 10: decided FROM the record form, so the record alone reproduces it (venue_selector.reproduce_dynamic_route)
        failure, _ = dynamic_route_failure(chosen, other, fixed, mine)
        fixed_inputs = inputs_for(fixed[0]) if dynamic_route_needs_fixed(failure, fixed, venues) else None
        decision = decide_dynamic_route(chosen=chosen, other=other, fixed=fixed, venues=venues, mine=mine, fixed_inputs=fixed_inputs)
        count(decision["reason"])
        self.ledger.record("DYNAMIC_ROUTE_DECISION", now, opportunity_id=opportunity.opportunity_id, action=decision["action"], reason=decision["reason"], chosen_rest=chosen, chosen_hedge=other,
                           fixed=list(fixed) if fixed else None, failure=decision["failure"] or None, fixed_reasons=decision.get("fixed_reasons"), best=decision.get("best"),
                           maker_model=DYNAMIC_LABEL, inputs={"schema": DYNAMIC_DECISION_SCHEMA, "chosen": chosen, "other": other, "fixed": list(fixed) if fixed else None,
                                                              "venues": list(venues), "mine": mine, "fixed_inputs": fixed_inputs})
        if decision["action"] != "ROUTE":
            self._dispatch_stop = f"route:{decision['action']}:{decision['reason']}" + (f":{decision['failure']}" if decision.get("failure") else "")
        return chosen if decision["action"] == "ROUTE" else None

    # ---- private order streams (owner 23 Nov; private_stream.py) --------------------------------------------------------------------------------------------------------------
    def attach_private_stream(self, router) -> None:
        """Attach a PrivateStreamRouter (only a session that sends real orders; the stream clients call the three methods below on this session's event loop)."""
        if self.execution_mode != ExecutionMode.VENUE_TESTNET:
            raise ValueError("private order streams belong to a VENUE_TESTNET session only")
        self.private_stream = router

    @_one_save_per_message("venue")
    def on_private_stream_message(self, venue: str, raw: dict, now_ns: int) -> int:
        """One venue stream message: the OMS timers first (as for every venue answer), then the message, then what a tick runs after a venue answer (closed plans, quote callbacks)."""
        self.oms.advance_time(now_ns, self.books)
        applied = self.private_stream.deliver(venue, raw, now_ns)
        self.private_stream.step(now_ns)
        if applied:
            self.last_event_ts_ns = max(self.last_event_ts_ns, now_ns)
        self._notify_closed_plans()
        self._pump_quote_callbacks(now_ns)
        return applied

    def start_order_gateway(self, loop, clock_ns: Callable[[], int]) -> None:
        """12 Dec C3 (oms.order_gateway): order requests leave the event loop from here on (execution.StrategyDirectedRouter.start_gateway)."""
        self.oms.quote_retest = self._quote_retest
        self.router.start_gateway(loop, clock_ns, self.on_gateway_reply, hedge_early=self.oms.residual_policy.hedge_lane_early)

    def _quote_retest(self, request, now_ns: int) -> str | None:
        if self._own_lag_hedge is not None and (plan := self.oms.plans.get(request.parent_order_id)) is not None and self._own_lag_behind(venue := self._other_leg(plan, request)):
            return f"feed_health:own_lag:{venue}"
        for strategy in self.strategies:
            check = getattr(strategy, "quote_still_valid", None)
            why = check(request, now_ns, self.books) if check is not None else None
            if why is not None:
                return why
        return None

    @_one_save_per_message("venue")
    def on_gateway_reply(self, now_ns: int) -> None:
        """A venue answered a request of the order gateway: the OMS takes it as it takes a late report, then what a tick runs after a venue answer (closed plans, quote callbacks)."""
        self.oms.gateway_answered(now_ns)
        self.oms.advance_time(now_ns, self.books)
        self.last_event_ts_ns = max(self.last_event_ts_ns, now_ns)
        self._notify_closed_plans()
        self._pump_quote_callbacks(now_ns)

    def private_stream_up(self, venue: str, now_ns: int) -> None:
        self.oms.advance_time(now_ns, self.books)
        self.private_stream.on_up(venue, now_ns)

    def private_stream_down(self, venue: str, now_ns: int, why: str) -> None:
        self.oms.advance_time(now_ns, self.books)
        self.private_stream.on_down(venue, now_ns, why)

    def _private_stream_blocks(self, venues, now: int, opportunity_id: str = "") -> bool:
        """New risk is refused while a venue's private stream is down or its reconnect gap is open (hedges, unwinds and cancels never ask)."""
        if self.private_stream is None:
            return False
        blocked = sorted({v for v in venues if v is not None and self.private_stream.blocks_new_risk(v)})
        if blocked:
            self.limit_blocks["private_stream"] = self.limit_blocks.get("private_stream", 0) + 1
            if self.limit_blocks["private_stream"] <= 200:
                self.ledger.record("NEW_RISK_HELD_PRIVATE_STREAM", now, opportunity_id=opportunity_id, venues=",".join(blocked))
        return bool(blocked)

    def enter_flatten(self, now_ns: int) -> int:
        """Stop new entries and close open strategy stances (before shutdown)."""
        self.flattening = True
        for strategy in self.strategies:
            if hasattr(strategy, "allow_entries"):
                strategy.allow_entries = False
        return self.flatten_strategies(now_ns)

    def flatten_strategies(self, now_ns: int) -> int:
        sent = 0
        for strategy in self.strategies:
            force_exit = getattr(strategy, "force_exit", None)
            if force_exit is None:
                continue
            opportunity = force_exit(self.books, now_ns)
            if opportunity is not None:
                self._dispatch(strategy, opportunity, now_ns, self.wall_ns())
                sent += 1
        return sent

    def strategy_report(self) -> dict[str, Any]:
        report: dict[str, Any] = {}
        for strategy in self.strategies:
            strategy_id = strategy.strategy_id
            plans = [
                plan for plan in self.oms.plans.values()
                if plan.opportunity.strategy_id == strategy_id
            ]
            outcomes: dict[str, int] = {}
            for plan in plans:
                key = plan.terminal_outcome or plan.state.value
                outcomes[key] = outcomes.get(key, 0) + 1
            summary = (
                strategy.summary() if hasattr(strategy, "summary")
                else {"type": type(strategy).__name__}
            )
            report[strategy_id] = {
                "type": summary.get("type", type(strategy).__name__),
                "opportunities": self.opportunities_by_strategy.get(strategy_id, 0),
                "plans": len(plans),
                "closed_plans": sum(plan.state == PlanState.CLOSED for plan in plans),
                "outcomes": dict(sorted(outcomes.items())),
                "gross_pnl": str(sum((plan.gross_pnl for plan in plans), start=0)),
                "fees": str(sum((plan.fees for plan in plans), start=0)),
                "net_pnl": str(sum((plan.net_pnl for plan in plans), start=0)),
                "summary": summary,
            }
        out: dict[str, Any] = {"flattening": self.flattening, "strategies": report}
        if self.breaker is not None or self.risk_gate_mode != "off":
            out["breaker_and_gate"] = self.breaker_report()
        return out

    def drain(self, horizon_ns: int | None = None) -> dict[str, Any]:
        horizon = self.cfg.drain_horizon_ns if horizon_ns is None else horizon_ns
        result = self.oms.drain(self.last_event_ts_ns + horizon)
        for run in (getattr(self, "_sor_runs", None) or ()):               # Step 13a: every parent still expiring, on its own fields
            if run.parent_state == "expiring":
                run.load_into(self)
                self._sor_expiry_report(self.last_event_ts_ns + horizon, final=True)
                run.save_from(self)
        if getattr(self, "_sor_runs", None):
            TradingSession._sor_load_front(self)
        elif self._sor_parent_state == "expiring":                        # D7: the session ends before every final state was seen: reported, unconfirmed
            self._sor_expiry_report(self.last_event_ts_ns + horizon, final=True)
        self.finalize_funding()
        return result

    def intent_report(self) -> dict[str, Any] | None:
        """The execution-layer journal of this session (E0 step a), or None when it is off."""
        if self.intent_observer is None:
            return None
        self.intent_observer.finalize(self.last_event_ts_ns / 1e9)
        return self.intent_observer.report(self.oms.plans.values())

    def finalize_funding(self) -> None:
        """Settle everything up to the last market event, never beyond the data."""
        if self.last_event_ts_ns:
            self.funding.settle_until(self.last_event_ts_ns, final=True)
            if self.borrow.configured:
                self.borrow.process(self.last_event_ts_ns)
                self.borrow.settle_until(self.last_event_ts_ns, final=True)
            if self.transfers.configured:
                self.transfers.process(self.last_event_ts_ns)   # never confirmed past the data

    # -- transfers (ECO05) ----------------------------------------------------------
    def _transfer_engine(self, cfg: AppConfig) -> TransferEngine:
        section = cfg.transfers or {}
        rebalance = section.get("rebalance") or {}
        return TransferEngine(
            self.ledger, [TransferRoute.from_config(row) for row in section.get("routes", [])],
            free_balance=lambda venue, asset: self.risk.balance_view(venue, asset)["free"],
            rebalance=[
                RebalanceRule(str(asset), Decimal(str(rule["low_watermark"])), Decimal(str(rule["target"])))
                for asset, rule in (rebalance.get("assets") or {}).items()
            ],
            rebalance_enabled=bool(rebalance.get("enabled", False)),
            cooldown_ns=int(rebalance.get("cooldown_ms", 60_000)) * 1_000_000,
            price=self._asset_mid,
        )

    def _asset_mid(self, venue: str, asset: str) -> Decimal | None:
        for (book_venue, instrument_id), book in self.books.items():
            if book_venue != venue or not (book.bids and book.asks):
                continue
            spec = self.cfg.instruments.get(venue, instrument_id)
            if spec.base == asset and spec.quote == "USDT":
                return (book.best_bid + book.best_ask) / Decimal("2")
        return None

    # -- margin (ECO04) -------------------------------------------------------------
    def _venue_adapter(self, venue: str):
        from .execution import DeterministicVenueAdapter

        return self.router.adapters.setdefault(venue, DeterministicVenueAdapter(venue))

    def _markout_fill(self, event) -> None:
        """One trade fill into the markout tracker: venue, side and role (maker or taker, as the ledger booked it), price and quantity of THIS fill (not the cumulative), time in seconds."""
        details = dict(event.details)
        quote = self.cfg.instruments.get(event.venue, event.instrument_id).quote
        qty = abs(next((p.quantity for p in event.postings if p.account == "main" and p.asset != quote), Decimal("0")))          # the position leg: the base asset on spot, the contract on a perpetual
        self.markouts.record_fill(event.ts_ns / 1e9, event.venue.lower(), str(details.get("side", "")).lower(), float(event.valuation_price), float(qty), str(details.get("liquidity", "")).lower() or "maker")

    def _markout_mids(self) -> dict[str, float]:
        return {venue.lower(): float((book.best_bid + book.best_ask) / 2) for (venue, _), book in self.books.items() if book.bids and book.asks}

    def resolve_markouts(self, now_ns: int, finalize: bool = False) -> None:
        """Resolve the markouts whose horizon has passed against the books' mids now (all of them against the last mids when `finalize`)."""
        if self.markouts is not None and (finalize or self.markouts.due(now_ns / 1e9)):
            self.markouts.resolve(now_ns / 1e9, self._markout_mids(), finalize=finalize)

    def _margin_fill(self, event) -> None:
        if event.venue in self.margin_venues:
            self._margin_dirty = True

    def _liquidation_stop(self, reason: str, now_ns: int) -> None:
        if not self.risk.kill_switch:
            self.oms.activate_kill_switch(
                reason=reason, now_ns=now_ns, operator_id="liquidation-engine", source="LIQUIDATION",
            )

    def _margin_marks(self, now: int) -> dict[tuple[str, str], Decimal]:
        """Marks for the margin check (owner 11 Nov): a venue's own mark price when it arrived within `mark_max_age`, else the book mid of a VALID book. Every mark seen this way is remembered as the last good mark
        and stays usable for up to `margin_config.mark_max_age_ns` (ASSUMED 5 s, stamped when the evaluation saw it, so up to one evaluation interval generous); only after that is the price missing.
        Without this a book that goes quiet for 500 ms (STALE) lost its mark, the position was priced as missing, the venue went into margin BREACH and the kill switch tripped (2026-10-29 capture: every breach sat inside a BINANCE:STALE interval)."""
        max_age = self.margin_config.mark_max_age_ns
        if self.margin_config.mark_stamp == "own_timestamp":
            return self._margin_marks_own_timestamp(now, max_age)
        fresh = {
            key: (book.best_bid + book.best_ask) / Decimal("2")
            for key, book in self.books.items()
            if book.state.value == "VALID" and book.bids and book.asks
        }
        for key, (ts, price) in self.exchange_marks.items():
            if now - ts <= max_age:
                fresh[key] = price
        for key, price in fresh.items():
            self._last_good_marks[key] = (now, price)
        marks = dict(fresh)
        for key, (ts, price) in self._last_good_marks.items():
            if key not in marks and now - ts <= max_age:
                marks[key] = price
        return marks

    def _margin_marks_own_timestamp(self, now: int, max_age: int) -> dict[tuple[str, str], Decimal]:
        """The 5 s mark rule as the owner decided it (16 Nov, v1_10 onward): every mark keeps its OWN timestamp (an exchange mark its receive time, a book mid the book's last receive time) and nothing is re-stamped
        with the time this evaluation saw it. A mark whose own age is more than mark_max_age is missing (the pause); an age of exactly mark_max_age still counts. A VALID book's mid is the book's own."""
        cands: dict[tuple[str, str], tuple[int, Decimal]] = {}
        for key, book in self.books.items():
            if book.state.value == "VALID" and book.bids and book.asks:
                cands[key] = (book.last_receive_ts_ns if book.last_receive_ts_ns is not None else now, (book.best_bid + book.best_ask) / Decimal("2"))
        for key, (ts, price) in self.exchange_marks.items():               # the venue's own mark is preferred when it is within the limit
            if now - ts <= max_age:
                cands[key] = (ts, price)
        for key, (ts, price) in cands.items():
            old = self._last_good_marks.get(key)
            if old is None or ts >= old[0]:
                self._last_good_marks[key] = (ts, price)
        return {key: price for key, (ts, price) in self._last_good_marks.items() if now - ts <= max_age}

    def _margin_price_step(self, report, now: int) -> None:
        """A missing price pauses new risk and resumes by itself when a fresh price is back; it never trips the kill switch (a real shortfall with a fresh price still does, through the margin BREACH)."""
        missing = sorted(row.venue for row in report.venues if row.details.get("price_missing"))
        if bool(missing) == self.margin_price_paused:
            return
        self.margin_price_paused = bool(missing)
        if self._limits is not None:
            self._price_pause_since = now if missing else None          # owner 16 Nov (A5): how long the pause has lasted
        self.ledger.record("MARGIN_PRICE_PAUSE" if missing else "MARGIN_PRICE_RESUME", now, venues=missing, mark_max_age_s=self.margin_config.mark_max_age_ns / 1e9,
                           **(self.alert_context(now) if missing else {}))      # owner 12 Nov: the pause is an alert, the resume is not

    def _evaluate_margin(self, now: int) -> None:
        due = self._margin_due_ns is None or now >= self._margin_due_ns
        if not (due or self._margin_dirty):
            return
        self._margin_dirty = False
        self._margin_due_ns = now + self.margin_config.evaluate_interval_ns
        marks = self._margin_marks(now)
        report = self.oms.evaluate_margin(
            now_ns=now, mark_prices=marks, initial_capital_by_venue=self.cfg.initial_capital_by_venue,
        )
        if (getattr(self.cfg, "sor", None) or {}).get("route_checks"):
            self._margin_last = report                    # Step 1b: route_inputs reads each venue's free margin as of this evaluation
        if self.margin_config.missing_price_action == "pause":
            self._margin_price_step(report, now)
        if self._limits is not None:
            self._margin_warning_step(report, marks, now)
        for row in report.venues:
            if row.state.value != "BREACH" or row.venue not in self.margin_config.venues:
                continue
            for instrument_id in row.details.get("breached_positions", []):
                result = self.liquidation.liquidate(
                    row.venue, instrument_id, self.books.get((row.venue, instrument_id)), now,
                    reason=f"margin {row.state.value}: {','.join(row.alert_codes)}",
                )
                if result is not None:
                    self._margin_dirty = True
                    self._flatten_surviving_leg(result, now)
            last = next((e for e in reversed(self.liquidation.events) if e["venue"] == row.venue), None)
            if last is not None and last["code"] != "BANKRUPTCY_DEFICIT":
                # Checked once per liquidation episode: after the latest
                # liquidation on this venue, not on every later evaluation.
                after = self.risk.evaluate_margin(
                    ledger=self.ledger, now_ns=now, mark_prices=marks,
                    open_orders=self.oms.open_risk_orders(), dry_run=True,
                )
                venue_after = next((r for r in after.venues if r.venue == row.venue), None)
                if venue_after is not None and venue_after.effective_margin_balance < 0:
                    self.liquidation.events.append({
                        "venue": row.venue, "ts_ns": now, "code": "BANKRUPTCY_DEFICIT",
                        "deficit": str(-venue_after.effective_margin_balance),
                        "detail": "equity below zero after liquidation; insurance fund and ADL are UNSUPPORTED",
                    })

    def _flatten_surviving_leg(self, liquidation: dict, now: int) -> None:
        """A liquidation closed one leg of a cross-venue hedge: close the other.

        Each liquidation fill flattens the same quantity of the opposite
        position on the other venues (never more than is still open there),
        through a risk-flatten plan that may trade under the kill switch.
        Perpetuals only: after a spot borrow buy-in nothing is flattened.
        """
        filled = Decimal(liquidation.get("filled", "0"))
        if not self.margin_config.flatten_after_liquidation or filled <= 0:
            return
        venue, instrument_id = liquidation["venue"], liquidation["instrument_id"]
        closed_long = liquidation["side"] == "SELL"
        remaining = filled
        for other in self.cfg.venues:
            if other == venue or remaining <= 0:
                continue
            position = self.ledger.positions.get((other, instrument_id), Decimal("0"))
            if position == 0 or (position > 0) == closed_long:
                continue                      # no opposite exposure here
            # Still to be closed by flatten plans already open on that venue
            # (what they have filled is already out of ``position``).
            outstanding = sum((
                abs(plan.residual_base) for plan in self.oms.plans.values()
                if plan.inherited_base and plan.state.value != "CLOSED"
                and (plan.opportunity.buy_venue, plan.opportunity.instrument_id) == (other, instrument_id)
            ), Decimal("0"))
            size = min(remaining, abs(position) - outstanding)
            if size <= 0:
                continue
            exposure = size if position > 0 else -size
            remaining -= size
            self.oms.open_flatten_plan(
                other, instrument_id, exposure, now,
                reason=f"liquidation of {venue} {instrument_id} ({liquidation['code']}) left this leg unhedged",
            )

    def _band_reference(self, venue: str, instrument_id: str) -> Decimal | None:
        """15 Oct item 3: the reference price of a venue's price band: its own mark when one has arrived, else the mid of its VALID book, else None."""
        mark = self.exchange_marks.get((venue, instrument_id))
        if mark is not None:
            return mark[1]
        book = self.books.get((venue, instrument_id))
        if book is not None and book.state == BookState.VALID and book.bids and book.asks:
            return (book.best_bid + book.best_ask) / 2
        return None

    def on_derivative(self, ticker) -> None:
        """Venue mark/index/funding (derivatives stream): the exchange mark for
        settlements and the predicted rate for funding forecasts, never realised funding."""
        for strategy in self.strategies:                  # owner 13 Nov: a strategy that wants the funding stream (the arb's expected funding term) gets every tick; one without the hook is never called
            hook = getattr(strategy, "on_derivative", None)
            if hook is not None:
                hook(ticker)
        if getattr(self, "dislocation", None) is not None:
            self.dislocation.on_derivative(ticker)                              # W6: the venue's mark, the only venue-side signal (VENUE_EVENT needs one)
        if ticker.mark_price is not None:
            self.exchange_marks[(ticker.venue, ticker.instrument_id)] = (ticker.receive_ts_ns, Decimal(ticker.mark_price))      # the margin check prefers a fresh exchange mark to a book mid (see _margin_marks)
        if not self.funding.configured:
            return
        if ticker.mark_price is not None:
            self.funding.observe_exchange_mark(ticker.venue, ticker.instrument_id, ticker.receive_ts_ns,
                                               ticker.mark_price)
        if ticker.funding_rate is not None and ticker.next_funding_ts_ns:
            self.funding.observe_prediction(ticker.venue, ticker.instrument_id, ticker.funding_rate,
                                            ticker.next_funding_ts_ns, ticker.receive_ts_ns, ticker.mark_price)
        self.derivative_ticks = getattr(self, "derivative_ticks", 0) + 1

    def _borrow_forced_close(self, reason: str, now_ns: int) -> None:
        """A venue buy-in leaves the other leg unhedged: stop trading."""
        self.oms.activate_kill_switch(
            reason=reason, now_ns=now_ns, operator_id="borrow-engine", source="BORROW",
        )

    def silent_feeds(self) -> list[str]:
        """Configured venues with no data, or silent while others kept publishing."""
        latest = self.last_event_ts_ns
        max_age = self.cfg.time_policy.max_feed_age_ns
        return sorted(
            venue for venue in self.cfg.venues
            if venue not in self.last_seen_ts_by_venue
            or latest - self.last_seen_ts_by_venue[venue] > max_age
        )

    def order_timestamps(self) -> list[dict[str, Any]]:
        """Send / arrival / report timestamps per order from the EMS trace."""
        rows: dict[str, dict[str, Any]] = {}
        for record in self.router.trace:
            kind = record["record_type"]
            if kind == "ORDER_IN_FLIGHT" and record["action"] == "SUBMIT":
                rows.setdefault(record["order_id"], {
                    "order_id": record["order_id"], "venue": record["venue"],
                })["order_send_ts_ns"] = record["ts_ns"]
            elif kind == "ORDER_ARRIVED" and record["action"] == "SUBMIT":
                rows.setdefault(record["order_id"], {
                    "order_id": record["order_id"], "venue": record["venue"],
                })["venue_match_ts_ns"] = record["ts_ns"]
            elif kind == "EXECUTION_CALLBACK_DELIVERED":
                row = rows.setdefault(record["order_id"], {
                    "order_id": record["order_id"], "venue": record["venue"],
                })
                key = (
                    "fill_observed_ts_ns"
                    if record["callback_type"] in {"PARTIAL", "FILLED"}
                    else "ack_observed_ts_ns"
                )
                row.setdefault(key, record["ts_ns"])
        return [rows[key] for key in sorted(rows)]

    # Phase 3 A1 (owner 21 Nov): per-chain causal intervals, joined from the router trace (order_timestamps), the ledger's OPPORTUNITY and HEDGE_CHAIN_OPENED events and the OMS hedge chains.
    # Read-only over the run's own records; it changes nothing and nothing calls it unless a caller asks (the replay writes it only behind its switch).
    CAUSAL_INTERVALS = (
        ("decision_to_maker_send", "LOCAL"), ("maker_send_to_ack", "LOCAL"), ("maker_ack_to_fill", "LOCAL"), ("maker_fill_to_hedge_send", "LOCAL"),
        ("hedge_send_to_hedge_fill", "LOCAL"), ("maker_send_to_venue_match", "CROSS"), ("hedge_send_to_venue_match", "CROSS"))

    def causal_intervals(self, *, host: str = "NOT_RECORDED", network_path: str = "NOT_RECORDED") -> dict[str, Any]:
        """Per hedge chain: decision -> maker send -> ack -> maker fill -> first hedge send -> last hedge fill, all observed on this session's clock (LOCAL), and send -> venue match (CROSS: a
        venue-side time). With count, p50, p99, min and max in ms per interval. In a replay every time is the replay's simulated clock and latency model (clock MODEL_DERIVED); in a live session
        LOCAL is the host's session clock and CROSS needs a synced clock (MonotonicSessionClock, the A3 clock gate). Host and network path are NOT_RECORDED unless the caller gives a recorded value.
        A chain with no maker order (carried dust) has no maker intervals; a missing stamp leaves that interval None and is counted as missing."""
        ts = {row["order_id"]: row for row in self.order_timestamps()}
        decision: dict[str, int] = {}
        opened: dict[str, dict[str, Any]] = {}
        for e in self.ledger.events:
            if e["event_type"] == "OPPORTUNITY":
                decision.setdefault(str((e.get("opportunity") or {}).get("opportunity_id")), int(e["ts_ns"]))
            elif e["event_type"] == "HEDGE_CHAIN_OPENED":
                opened.setdefault(e["chain_id"], e)

        def gap(a, b):
            return None if a is None or b is None else int(b) - int(a)
        rows: list[dict[str, Any]] = []
        for parent_id, chains in sorted(self.oms.hedge_chains.items()):
            plan = self.oms.plans.get(parent_id)
            dec = decision.get(str(plan.opportunity.opportunity_id)) if plan is not None and getattr(plan, "opportunity", None) is not None else None
            for chain_id, chain in sorted(chains.items()):
                maker_id = (opened.get(chain_id) or {}).get("maker_order_id") or None
                m = ts.get(maker_id, {}) if maker_id else {}
                hedges = [ts.get(o, {}) for o in self.oms._chain_children.get(chain_id, [])]
                first_send = min((h["order_send_ts_ns"] for h in hedges if "order_send_ts_ns" in h), default=None)
                first_hedge = next((h for h in hedges if h.get("order_send_ts_ns") == first_send), {}) if first_send is not None else {}
                last_fill = max((h["fill_observed_ts_ns"] for h in hedges if "fill_observed_ts_ns" in h), default=None)
                values = {
                    "decision_to_maker_send": gap(dec, m.get("order_send_ts_ns")) if maker_id else None,
                    "maker_send_to_ack": gap(m.get("order_send_ts_ns"), m.get("ack_observed_ts_ns")),
                    "maker_ack_to_fill": gap(m.get("ack_observed_ts_ns"), m.get("fill_observed_ts_ns")),
                    "maker_fill_to_hedge_send": gap(m.get("fill_observed_ts_ns"), first_send),
                    "hedge_send_to_hedge_fill": gap(first_send, last_fill),
                    "maker_send_to_venue_match": gap(m.get("order_send_ts_ns"), m.get("venue_match_ts_ns")),
                    "hedge_send_to_venue_match": gap(first_send, first_hedge.get("venue_match_ts_ns")),
                }
                rows.append({"chain_id": chain_id, "parent_id": parent_id, "maker_order_id": maker_id, "maker_venue": m.get("venue"), "hedge_children": len(hedges),
                             "hedge_venue": first_hedge.get("venue"), "chain_state": chain.state.value, "intervals_ns": values})

        def pct(sorted_vals: list[int], q: float) -> float:
            k = max(0, min(len(sorted_vals) - 1, int(-(-q * len(sorted_vals) // 1)) - 1))          # nearest rank
            return sorted_vals[k] / 1e6
        summary = {}
        for name, kind in self.CAUSAL_INTERVALS:
            vals = sorted(r["intervals_ns"][name] for r in rows if r["intervals_ns"][name] is not None)
            summary[name] = {"kind": kind, "count": len(vals), "missing": len(rows) - len(vals),
                             **({"p50_ms": pct(vals, 0.50), "p99_ms": pct(vals, 0.99), "min_ms": vals[0] / 1e6, "max_ms": vals[-1] / 1e6} if vals else {})}
        clock = "HOST_SESSION_CLOCK (LOCAL); CROSS needs the synced clock (A3 clock gate)" if self.live_data else "MODEL_DERIVED: the replay's simulated clock and latency model, not a measurement"
        return {"label": "Phase 3 A1: per-chain causal intervals; EXPLORATORY", "clock": clock, "host": host, "network_path": network_path, "execution_mode": self.execution_mode.value,
                "chains": len(rows), "intervals": summary, "rows": rows,
                "limitations": ["CROSS intervals use a venue-side time; in a replay it is the latency model's, never measured",
                                "the core latency report (latency_report.json, order_timestamps.jsonl) is written on the paper and run_backtest paths only; this file is built from the same router trace"]}

    def _note_order_request(self, row: dict[str, Any]) -> None:
        """C1: one order request (place, amend, cancel, query) as the event loop saw it. With only an own-lag action or oms.hedge_lag_cap on, nothing is recorded: the live feed is told how long the loop was held."""
        if self.loop_block_hook is not None:
            self.loop_block_hook(row["blocked_ns"])
        if not self._contention_record:
            return
        self._last_request = row
        self.stage_timer.add(f"order_request_blocked_ns:{row['venue']}:{row['action']}", row["blocked_ns"])
        if self.timestamp_sink is not None:
            self.timestamp_sink({"record_type": "ORDER_REQUEST_TIMING", **row})

    def wire_request_hook(self) -> None:
        """12 Dec C1 and C2: the router tells this session how long each order request held the loop, when something reads it (the record, an own-lag action on the hedge venue, oms.hedge_lag_cap)."""
        if self._contention_record or self._own_lag_hedge is not None or self.oms.hedge_lag_cap is not None:
            self.oms.router.request_hook = self._note_order_request

    def _feed_lag(self, venue: str) -> dict[str, Any]:
        return self.feed_lag_provider(venue) if self.feed_lag_provider is not None else {"lag_ns": None, "queued_frames": None}

    def _note_hedge_contention(self, plan, chain, child, attempt: int, ts_ns: int) -> None:
        """C1: one hedge, when its cap has been computed and before it is sent: the hedge venue's lag and queued frames as this process sees them, and the request that ended last."""
        lag = self._feed_lag(child.venue)
        last = self._last_request
        self.stage_timer.add("hedge_cap_feed_lag_ns", lag["lag_ns"] or 0)
        if self.timestamp_sink is not None:
            self.timestamp_sink({"record_type": "HEDGE_CONTENTION", "ts_ns": ts_ns, "parent_id": plan.parent_id, "chain_id": chain.chain_id, "order_id": child.order_id, "venue": child.venue,
                                 "attempt": attempt, "cap_perf_ns": time.perf_counter_ns(), "hedge_feed_lag_ns": lag["lag_ns"], "hedge_feed_queued_frames": lag["queued_frames"],
                                 "last_request": None if last is None else {k: last[k] for k in ("venue", "action", "start_ns", "end_ns", "blocked_ns")}})

    def latency_report(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0.0",
            "execution_mode": self.execution_mode.value,
            "model": self.latency_model.report() if self.latency_model else None,
            "measured": self.measured_latency.report(),
            "wall_clock_stages": self.stage_timer.report(),
            **({"hedge_path": {"stage": "hedge_fill_to_submit_ns: host wall clock from a maker fill's hedge chain opening to its first hedge send, both in the same event",
                               "first_sends_at_a_later_event": self.oms.hedge_path_deferred}} if self.oms.stage_hook is not None else {}),
            "limitations": [
                "Market-data latency is measured from recorded receive and "
                "exchange timestamps after host-offset correction; it is not "
                "re-drawn during replay.",
                "Resting orders fill only when the book trades through them; "
                "queue-position fills are modelled in the advanced SDK backtester.",
            ],
        }
