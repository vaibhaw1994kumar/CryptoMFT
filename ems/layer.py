"""ExecutionLayer: the one place that decides how an order is worked (canonical execution layer).

Sits between the strategy and the engine's sender. The strategy opens an intent; the primary exposure is checked and reserved in
one call; the intent is JOURNALED; the tactic checks the child against the intent's limits and risk rules; only then does the
engine's sender run. Everything here is deterministic and draws nothing random, so a replay with the layer routed in is identical to
one without it (gate 0).

Rules enforced here (the profile makes them MANDATORY in perp; docs/strategy_contract.md 4g, 4h):
  - every intent but unwind / flatten carries a worst_price, and every child's limit stays inside it            (price cap)
  - a hedge intent exists only for a quantity already filled on its parent, unless dispatch_mode is "simultaneous"
  - one live hedge child per hedge intent: `count` records violations, `enforce` refuses the send; a ghost child makes the
    intent `unknown` and blocks a second child until it is resolved
  - primary exposure is checked and reserved atomically, released at the terminal state                            (4h.2)
  - the intent is journaled before its first child is sent; its state moves only along the transition table       (4h.1)
  - every fill the engine books is journaled here with its intent, for the independent reconciliation             (4h.5)
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, NamedTuple

from ..hedge_lifecycle import touch_slack_price
from ..release import platform_dir          # R1 (NEW SDK BUILD, 10 Dec): the platform root, checkout or installed wheel
from .config import ExecutionConfig
from .intent import ExecutionIntent, IntentError, IntentState, RiskRefused, Role, purpose_reduces_risk
from .risk import ReservationBook, RiskLimits
from .tactics import get_tactic
from .venue_selector import ROUTE_CHAIN_GENESIS, RestHedgeVenue, _state_row, assign_rest_hedge, rank_routes, route_record, schedule_refusal, schedule_urgency

JOURNAL_MAX = 200_000
ROUTE_RECORDS_MAX = JOURNAL_MAX              # Phase 3 Part 4 (owner decision 3): no silent cap: past it a record is counted as dropped and the file ends with a TRUNCATED marker


class _Journal(list):
    """The intent journal: a list, as before, with two additions (W2a, owner 17 Nov; audit A2 0.2d and 2.1). `room()` is the old `len < JOURNAL_MAX` test and COUNTS every record that is not kept once the
    journal is full (`truncated`: until now it stopped at 200,000 silently). `sink`, when set, is called with each record as it is appended (a paper session streams the journal to disk, appended
    and flushed per record). Neither changes a record or its order."""

    def __init__(self) -> None:
        super().__init__()
        self.truncated = 0
        self.sink = None

    def room(self) -> bool:
        if len(self) < JOURNAL_MAX:
            return True
        self.truncated += 1
        return False

    def append(self, rec: dict) -> None:
        super().append(rec)
        if self.sink is not None:
            self.sink(rec)
FILLS_MAX = 2_000_000
_KIND = {"primary": "P", "hedge": "H", "unwind": "U", "rebalance": "R", "flatten": "F"}


# The hedge rules, ONCE (E0 step b, owner 10 Nov). Pure functions on purpose: the OMS hedge dispatch calls them whether or not a layer instance (the intent journal) exists in the
# session, so a run with the journal off decides exactly as one with it on. The ExecutionLayer methods below delegate to the same functions.
def touch_slack_bps(max_walk_bps: float, floor_bps: float) -> float:
    """The effective slack of the cap rule `touch_slack`: max(max_walk_bps, slack_bps_floor)."""
    return max(float(max_walk_bps), float(floor_bps))


def hedge_slack_bps(hedge_cfg: dict, max_walk_bps: float) -> float | None:
    """The slack the OMS hedge policy carries, from the profile's `execution.hedge` block: the effective slack when the cap rule is `touch_slack`, else None (the cap is the opportunity's price)."""
    if hedge_cfg.get("cap") not in ("touch_slack", "size_aware"):
        return None
    return touch_slack_bps(max_walk_bps, hedge_cfg.get("slack_bps_floor", 5.0))


_NOT_GIVEN = object()


def split_policy_fields(routing: dict | None, hedge_cfg: dict) -> dict:
    """D4: the split fields of the OMS HedgePolicy from the profile's execution.routing block ({} unless mode split, so every other profile's policy is unchanged). A split piece's planned price is the
    venue's touch when the split is made, so the cap must be re-taken from the current touch on every attempt (touch_slack, size_aware or dynamic); a fixed-limit cap (conditional_edge_breakeven,
    breakeven_plus_buffer) is priced from the opportunity's hedge venue only and is refused with split."""
    if not routing or routing.get("mode", "fixed") != "split":
        return {}
    if hedge_cfg.get("cap", "touch_slack") not in ("touch_slack", "size_aware", "dynamic"):
        raise ValueError(f"execution.routing.mode split needs a hedge cap re-taken from the touch (touch_slack, size_aware or dynamic), not {hedge_cfg.get('cap')!r}")
    block = routing["split"]
    caps = tuple((str(e["venue"]), float(e["max_notional"])) for e in block["hedge_venues"] if "max_notional" in e)
    return {"split_venues": tuple((str(e["venue"]), str(e["instrument"])) for e in block["hedge_venues"]),
            "split_groups": tuple(sorted((str(v), str(g)) for v, g in (block.get("correlation_groups") or {}).items())), **({"split_max_notional": caps} if caps else {}),
            **({"split_walk_cost": True} if block.get("walk_cost") is True else {})}


def hedge_policy_fields(hedge_cfg: dict, max_walk_bps: float, *, breaker_net_exposure_s=_NOT_GIVEN, routing: dict | None = None) -> dict:
    """The cap fields of the OMS HedgePolicy, from the profile's `execution.hedge` block (one place, read by every session constructor). cap `size_aware` (owner 12 Nov) adds its three numbers;
    max_slip_bps 15 and vol_k 0 are ASSUMED, latency_s is the hedge latency the volatility term scales with. `routing` (D4): the profile's execution.routing block; mode split adds the split fields."""
    from .config import RUNTIME_REFUSED_CAP, RUNTIME_REFUSED_SCHEDULE
    if hedge_cfg.get("cap") == "dynamic" and not hedge_cfg.get("dynamic_table"):
        raise ValueError(RUNTIME_REFUSED_CAP)                       # Phase 3 Part 3: accepted at load, refused here while no fitted table is given (every session constructor reads the hedge policy through this function)
    split = split_policy_fields(routing, hedge_cfg)
    if split:
        return {**hedge_policy_fields(hedge_cfg, max_walk_bps, breaker_net_exposure_s=breaker_net_exposure_s), **split}
    full_book = {"full_book_cost": "record"} if hedge_cfg.get("full_book_cost") == "record" else {}       # build instructions of 7 Dec, Step 3d (record only; absent = the policy as before)
    if hedge_cfg.get("cost_estimate") == "record":                  # Step 5d (record only): the hedge-cost estimate, with the arrival-cost table when one is named (read for its arrival rows alone)
        full_book = {**full_book, "cost_estimate": "record", **({"cost_table": load_dynamic_cap_table(hedge_cfg["cost_table"], platform_dir(), arrival_only=True)} if hedge_cfg.get("cost_table") else {}),
                     **({"cost_table_max_age_s": float(hedge_cfg["cost_table_max_age_days"]) * 86400.0} if "cost_table_max_age_days" in hedge_cfg else {}),
                     **({"capital_rate_bps_per_day": float(hedge_cfg["capital_rate_bps_per_day"])} if "capital_rate_bps_per_day" in hedge_cfg else {})}
    if hedge_cfg.get("plan_choice", "off") != "off":                # Step 7e: the plan chooser, shadow or enforce (absent = the policy as before)
        full_book = {**full_book, "plan_choice": str(hedge_cfg["plan_choice"]), "plan": dict(hedge_cfg["plan"])}
    if hedge_cfg.get("ioc_policy", "off") != "off":                 # Step 7d: the latency-aware IOC cap, through the runtime object the old engine built (ems.ioc_runtime.IocRuntime)
        from .ioc_runtime import IocRuntime
        path = Path(hedge_cfg["flicker_model"])
        full_book = {**full_book, "ioc_policy": str(hedge_cfg["ioc_policy"]), "ioc": IocRuntime(
            flicker_path=path if path.is_absolute() else platform_dir() / path, set_name=hedge_cfg.get("flicker_set"), v0_bps=float(hedge_cfg["v0_bps"]),
            phi=float(hedge_cfg.get("urgency_phi", 0.0)), deadline_s=float(hedge_cfg.get("deadline_s", 2.0)), attempts_cfg=hedge_cfg.get("attempts", "from_latency"), cap_buffer_bps=0.0,
            price_model=hedge_cfg.get("price_model", "limit"), max_attempts_cap=int(hedge_cfg.get("max_attempts_cap", 8)), min_p_at_cap=float(hedge_cfg.get("min_p_at_cap", 0.02)),
            venues=tuple(str(v).lower() for v in hedge_cfg.get("policy_venues", ("binance",))))}
    sched: dict = {}
    if hedge_cfg.get("schedule", "fast") != "fast":
        if breaker_net_exposure_s is _NOT_GIVEN:                     # 9B: a caller that does not say the breaker limit cannot run a schedule (the refusal checks the schedule against it)
            raise ValueError(RUNTIME_REFUSED_SCHEDULE.format(hedge_cfg.get("schedule")))
        sched = {"schedule": str(hedge_cfg["schedule"]), "schedule_round_trip_s": float(hedge_cfg["schedule_round_trip_s"]),
                 "schedule_breaker_net_exposure_s": None if breaker_net_exposure_s is None else float(breaker_net_exposure_s),
                 "schedule_chunk_qty": None if hedge_cfg.get("schedule_chunk_qty") is None else float(hedge_cfg["schedule_chunk_qty"]),
                 "schedule_chunk_interval_s": float(hedge_cfg.get("schedule_chunk_interval_s", 0.0)),
                 "schedule_slices": None if hedge_cfg.get("schedule_slices") is None else int(hedge_cfg["schedule_slices"]),
                 "schedule_horizon_s": None if hedge_cfg.get("schedule_horizon_s") is None else float(hedge_cfg["schedule_horizon_s"]),
                 "schedule_kappa_h": float(hedge_cfg.get("schedule_kappa_h", 0.0))}
    if hedge_cfg.get("adaptive_schedule", "off") != "off":          # 11 Dec: the hedge-leg controller (absent = the policy as before); like a schedule, it needs the breaker limit (its deadline reads it)
        if breaker_net_exposure_s is _NOT_GIVEN:
            raise ValueError(f"execution.hedge.adaptive_schedule {hedge_cfg['adaptive_schedule']}: only the session runtime's OMS runs the hedge-leg controller, and only when its caller passes "
                             "the breaker's net-exposure limit (its deadline reads it)")
        sched = {**sched, "adaptive_schedule": str(hedge_cfg["adaptive_schedule"]), "adaptive_settings": dict(hedge_cfg["adaptive_schedule_settings"]),
                 "adaptive_breaker_net_exposure_s": None if breaker_net_exposure_s is None else float(breaker_net_exposure_s)}
    if hedge_cfg.get("cap") == "dynamic":                           # Phase 3 C1 mechanism: the fitted table is the explicit input
        if hedge_cfg.get("max_slip_bps") is None:
            raise ValueError("execution.hedge.cap dynamic needs execution.hedge.max_slip_bps (the absolute limit; from execution.budgets.hedge.max_slippage_bps)")
        return {"touch_slack_bps": None, "cap_basis": str(hedge_cfg.get("cap_basis", "touch")), "dynamic_cap_table": load_dynamic_cap_table(hedge_cfg["dynamic_table"], platform_dir()),
                "max_slip_bps": float(hedge_cfg["max_slip_bps"]), **sched, **full_book}
    out = {"touch_slack_bps": hedge_slack_bps(hedge_cfg, max_walk_bps), "cap_basis": str(hedge_cfg.get("cap_basis", "touch"))}
    if hedge_cfg.get("cap") == "size_aware":
        out.update(size_aware=True, max_slip_bps=float(hedge_cfg.get("max_slip_bps", 15.0)), vol_k=float(hedge_cfg.get("vol_k", 0.0)), latency_s=float(hedge_cfg.get("latency_s", 0.0)))
        if hedge_cfg.get("depth_short_flag"):                       # coordinator queue item 2 (owner 3 Dec, B02-1; OFF): record only, absent = the policy as before
            out["depth_short_flag"] = True
    out.update(sched)
    out.update(full_book)
    return out


def limit_on_grid(side: str, price: Decimal, tick: Decimal) -> Decimal:
    """A limit price moved onto the venue's grid WITHOUT loosening it: a buy limit rounds down, a sell limit rounds up (owner 12 Nov). The one rounding of every IOC, hedge and unwind limit."""
    return (price / tick).to_integral_value(rounding="ROUND_FLOOR" if side.lower() == "buy" else "ROUND_CEILING") * tick


def hedge_cap_on_grid(side: str, touch: Decimal, slack_bps, tick: Decimal) -> Decimal:
    """Cap rule `touch_slack` for one hedge attempt: the CURRENT hedge touch moved against us by `slack_bps`, on the venue's price grid, never inside the cap
    (a buy rounds down, a sell rounds up). Decimal throughout; re-taken from the touch at every attempt by the caller."""
    return limit_on_grid(side, touch_slack_price(side, touch, Decimal(str(slack_bps))), tick)


def hedge_cap_size_aware(side: str, touch: Decimal, deepest: Decimal, slack_bps, vol_bps, max_slip_bps, tick: Decimal) -> tuple[Decimal, bool]:
    """Cap rule `size_aware` for one hedge attempt (owner 12 Nov). `deepest` is the price of the last level the hedge quantity reaches on the bot's VIEW of the hedge book (the touch itself when the
    touch covers the size); the cap is that level moved against us by the allowance (the slack floor plus the volatility/latency term `vol_bps`), never beyond the touch by more than the absolute
    limit max(max_slip_bps, slack_bps) (a floor on the limit keeps the touch-covers case equal to touch_slack), on the venue's grid without loosening (a buy rounds down, a sell rounds up).
    Returns (cap, the absolute limit bound it)."""
    buy = side.lower() == "buy"
    raw = touch_slack_price(side, deepest, Decimal(str(slack_bps)) + Decimal(str(vol_bps)))
    limit = touch_slack_price(side, touch, Decimal(str(max(float(max_slip_bps), float(slack_bps)))))
    binds = raw > limit if buy else raw < limit
    if binds:
        raw = limit
    return limit_on_grid(side, raw, tick), binds


# ── Phase 3 C1 mechanism (owner 23 Nov batch): cap `dynamic`. The cap is the hedge touch moved against us by a FITTED quantile of the adverse price and depth move over the measured notification +
# processing + routing delay, looked up by hedge size (and regime), never beyond the touch by more than max_slip_bps, on the venue's grid without loosening (a buy rounds down, a sell rounds up).
# The table is an explicit input (execution.hedge.dynamic_table {path, sha256}); while it is absent every runtime refuses cap dynamic (RUNTIME_REFUSED_CAP). No value is invented here: the loader
# refuses a table whose status is not FITTED. Regime: the hedge path has no regime provider (NOT BUILT), so a table may hold regime "all" rows only.
DYNAMIC_CAP_STATUS = "FITTED"
DYNAMIC_CAP_REGIMES = ("all",)


class DynamicCapTable(NamedTuple):
    sha256: str
    source: str            # where and from what it was fitted (host, capture, dates)
    delay_basis: str       # the delay the quantile spans (notification + processing + routing, and where it was measured)
    quantile: float        # the quantile fitted (0 < q < 1)
    rows: tuple            # ((regime, size_max_base: Decimal, cap_bps: float), ...): regime then size ascending
    arrival: tuple = ()    # build instructions of 7 Dec, Step 5c: ((venue, regime, size_max_base: Decimal, status, samples, {"p50": bps, ...}), ...), venue, regime then size ascending; () = no arrival rows
    fit_end_ts: float | None = None      # epoch seconds of the last sample the table was fitted from, when the document says (the stale test); None = not said
    regime_boundaries: dict | None = None  # Step 5b/5c (8 Dec): {dimension: [c1, c2]} tercile cuts of the fit day's maker-venue seconds (impact_prep --regimes); None = the table has no regime cells to look up

    def row_for(self, qty: Decimal, regime: str = "all", venue: str | None = None, *, now_s: float | None = None, max_age_s: float | None = None, fallback_to_all: bool = False):
        """The first row of `regime` whose size bound covers `qty`; None when `qty` is above every bound (the caller then caps at the absolute limit and records it).
        With `venue` (Step 5c) the answer is the ARRIVAL-COST estimate of that venue, regime and size instead, as a dict: {"arrival_bps": the cell's quantiles or {"missing": why},
        "confidence": fitted | stale | insufficient, "samples", "size_max_base"}. insufficient = no cell covers it or the cell holds too few samples (then no number is given);
        stale = the table says when its fit data ends and that is more than `max_age_s` before `now_s`. Record only: no cap, size or route reads this answer."""
        if venue is None:
            return next((r for r in self.rows if r[0] == regime and qty <= r[1]), None)
        row = next((r for r in self.arrival if r[0] == venue and r[1] == regime and qty <= r[2]), None)
        if fallback_to_all and regime != "all" and (row is None or row[3] != "FITTED"):
            # 8 Dec gaps, batch 5 (plan Tier 2): a thin or absent regime cell falls back to its parent cell (regime all), labelled extrapolated; never a number from nothing
            up = self.row_for(qty, "all", venue, now_s=now_s, max_age_s=max_age_s)
            if up["confidence"] in ("fitted", "stale"):
                return {**up, "confidence": "extrapolated", "fallback_from": regime, "fallback_reason": "no cell" if row is None else f"insufficient samples in the cell ({row[4]})"}
        if row is None:
            return {"arrival_bps": {"missing": f"no arrival-cost cell for {venue}, regime {regime}, size {qty}"}, "confidence": "insufficient"}
        if row[3] != "FITTED":
            return {"arrival_bps": {"missing": f"insufficient samples in the cell ({row[4]})"}, "samples": row[4], "size_max_base": str(row[2]), "confidence": "insufficient"}
        stale = self.fit_end_ts is not None and now_s is not None and max_age_s is not None and now_s - self.fit_end_ts > max_age_s
        return {"arrival_bps": dict(row[5]), "samples": row[4], "size_max_base": str(row[2]), "confidence": "stale" if stale else "fitted"}


def dynamic_cap_table_from_doc(doc: dict, sha256: str, *, arrival_only: bool = False) -> DynamicCapTable:
    """A DynamicCapTable from its JSON document (already read and its sha256 verified by the caller). Refuses anything not FITTED, any regime the hedge path cannot look up, and bad rows.
    `arrival_only` (build instructions of 7 Dec, Step 5c): the document is read for its `arrival_cost` block alone, for the record-only hedge-cost estimate. Its status need not be FITTED and
    its cap rows are NOT loaded, so such a table can never set a cap. The arrival rows, when present, are loaded either way."""
    import math
    arrival = []
    for r in (doc.get("arrival_cost") or {}).get("rows") or []:
        venue, regime, size, status, n = r.get("venue"), r.get("regime"), r.get("size_max_base"), r.get("status"), r.get("samples")
        if not isinstance(venue, str) or not venue or not isinstance(regime, str) or not regime or status not in ("FITTED", "INSUFFICIENT") or isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise ValueError(f"arrival-cost row {r!r}: venue, regime, status (FITTED or INSUFFICIENT) and samples are needed")
        if isinstance(size, bool) or not isinstance(size, (int, float, str)) or Decimal(str(size)) <= 0:
            raise ValueError("arrival-cost row: size_max_base must be a positive size")
        qs = {k: float(v) for k, v in r.items() if k[:1] == "p" and k[1:2].isdigit()}
        if (status == "FITTED") != bool(qs) or any(not math.isfinite(v) for v in qs.values()):
            raise ValueError(f"arrival-cost row {venue}/{regime}/{size}: a FITTED cell carries finite quantiles and an INSUFFICIENT cell carries none")
        arrival.append((venue, regime, Decimal(str(size)), status, n, qs))
    arrival.sort(key=lambda x: (x[0], x[1], x[2]))
    end = doc.get("fit_end_ts")
    end = float(end) if isinstance(end, (int, float)) and not isinstance(end, bool) else None
    bounds = (doc.get("arrival_cost") or {}).get("regime_boundaries")
    if bounds is not None:                                         # Step 5c (8 Dec): the cuts a run buckets its own decision with
        from ..metrics import REGIME_DIMS
        if not isinstance(bounds, dict) or any(d not in REGIME_DIMS or not isinstance(c, list) or len(c) != 2 or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in c)
                                               for d, c in bounds.items()):
            raise ValueError(f"arrival-cost regime_boundaries must be {{dimension of {REGIME_DIMS}: [c1, c2]}}")
        bounds = {d: [float(x) for x in c] for d, c in bounds.items()} or None
    if arrival_only:
        if not arrival:
            raise ValueError("arrival-cost table: no arrival_cost rows")
        return DynamicCapTable(sha256, str(doc.get("source") or ""), str(doc.get("delay_basis") or ""), float(doc.get("quantile") or 0.0), (), tuple(arrival), end, bounds)
    if doc.get("status") != DYNAMIC_CAP_STATUS:
        raise ValueError(f"cap dynamic table: status must be {DYNAMIC_CAP_STATUS!r} (a fitted table), got {doc.get('status')!r}: no value is invented")
    for k in ("source", "delay_basis"):
        if not isinstance(doc.get(k), str) or not doc[k].strip():
            raise ValueError(f"cap dynamic table: {k} must say where the table comes from")
    q = doc.get("quantile")
    if isinstance(q, bool) or not isinstance(q, (int, float)) or not 0.0 < float(q) < 1.0:
        raise ValueError("cap dynamic table: quantile must be a number in (0, 1)")
    rows = []
    for r in doc.get("rows") or []:
        regime, size, bps = r.get("regime"), r.get("size_max_base"), r.get("cap_bps")
        if regime not in DYNAMIC_CAP_REGIMES:
            raise ValueError(f"cap dynamic table: regime {regime!r} cannot be looked up (the hedge path has no regime provider: NOT BUILT); rows must use {DYNAMIC_CAP_REGIMES}")
        if isinstance(size, bool) or not isinstance(size, (int, float, str)) or Decimal(str(size)) <= 0:
            raise ValueError("cap dynamic table: size_max_base must be a positive size")
        if isinstance(bps, bool) or not isinstance(bps, (int, float)) or not (float(bps) >= 0.0 and math.isfinite(float(bps))):
            raise ValueError("cap dynamic table: cap_bps must be a finite number >= 0")
        rows.append((regime, Decimal(str(size)), float(bps)))
    if not rows:
        raise ValueError("cap dynamic table: no rows")
    for regime in {r[0] for r in rows}:
        sizes = [r[1] for r in rows if r[0] == regime]
        if sizes != sorted(sizes) or len(set(sizes)) != len(sizes):
            raise ValueError(f"cap dynamic table: regime {regime!r} sizes must be strictly increasing")
    return DynamicCapTable(sha256, doc["source"], doc["delay_basis"], float(q), tuple(rows), tuple(arrival), end, bounds)


def fit_dynamic_cap_table(moves_bps_by_size: dict, quantile: float, *, status: str, source: str, delay_basis: str, arrival: dict | None = None,
                          arrival_quantiles: tuple = (0.5, 0.75, 0.95), min_samples: int = 30, quantile_min_samples: dict | None = None) -> dict:
    """Phase 3 C1 (owner 25 Nov: "fit it only from timings you really have"): the fitting procedure. `moves_bps_by_size` {size_max_base: [adverse moves of the hedge touch over the measured delay,
    in bps, one per sample]}; each row's cap_bps is the `quantile` of its samples (nearest-rank, no interpolation). `status` says what the table is fitted from: only a table fitted from production
    send-to-fill timings may be called FITTED (the loader refuses any other status, so a table fitted from testnet timings never turns the cap on). Returns the table document (JSON-ready). Pure."""
    import math
    if not 0.0 < float(quantile) < 1.0:
        raise ValueError("quantile must be in (0, 1)")
    rows = []
    for size in sorted(moves_bps_by_size, key=lambda x: Decimal(str(x))):
        xs = sorted(float(x) for x in moves_bps_by_size[size])
        if not xs:
            raise ValueError(f"no samples for size {size}: no value is invented")
        k = max(0, min(len(xs) - 1, math.ceil(float(quantile) * len(xs)) - 1))
        rows.append({"regime": "all", "size_max_base": str(size), "cap_bps": round(max(xs[k], 0.0), 4), "samples": len(xs)})
    doc = {"status": status, "source": source, "delay_basis": delay_basis, "quantile": float(quantile), "rows": rows}
    if arrival is not None:
        # Build instructions of 7 Dec, Step 5b: the second output, the arrival-cost table. `arrival` {(venue, size_max_base, regime): [signed arrival cost in bps, + = against us, one per sample]};
        # regime "all" or "<dimension>:<bucket>" with the dimension one of metrics.REGIME_DIMS. Each cell: the same nearest-rank quantiles (the sign is kept: a favourable move is not floored), or
        # INSUFFICIENT with no numbers when it holds fewer than `min_samples` (ASSUMED 30 unless the caller says). Absent `arrival`: the document exactly as before.
        from ..metrics import ARRIVAL_FEATURES, REGIME_DIMS
        if isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples < 1:
            raise ValueError("min_samples must be a whole number >= 1")
        qs = [float(x) for x in arrival_quantiles]
        if not qs or any(not 0.0 < x < 1.0 for x in qs):
            raise ValueError("arrival_quantiles must be numbers in (0, 1)")
        cells = []
        for (venue, size, regime) in sorted(arrival, key=lambda k: (str(k[0]), Decimal(str(k[1])), str(k[2]))):
            dim, _, bucket = str(regime).partition(":")
            if regime != "all" and (dim not in REGIME_DIMS + tuple(ARRIVAL_FEATURES) or not bucket or (dim in ARRIVAL_FEATURES and bucket not in ARRIVAL_FEATURES[dim][1])):
                raise ValueError(f"arrival cell regime {regime!r}: must be 'all' or '<dimension>:<bucket>' with the dimension one of {REGIME_DIMS} or of metrics.ARRIVAL_FEATURES "
                                 "(10 Dec, plan Tier 2: then one of its own buckets)")
            xs = sorted(float(x) for x in arrival[(venue, size, regime)])
            cell = {"venue": str(venue), "size_max_base": str(size), "regime": str(regime), "samples": len(xs), "status": "FITTED" if len(xs) >= min_samples else "INSUFFICIENT"}
            if cell["status"] == "FITTED":
                for x in qs:
                    key, need = "p" + format(x * 100, "g").replace(".", "_"), int((quantile_min_samples or {}).get(x, 0))
                    if len(xs) < need:                # 8 Dec gaps, batch 5 (plan Tier 2): a tail quantile needs its own sample count (p95 200, p99 1,000); below it the number is not given
                        cell.setdefault("quantiles_dropped", {})[key] = f"needs {need} samples, the cell has {len(xs)}"
                        continue
                    cell[key] = round(xs[max(0, min(len(xs) - 1, math.ceil(x * len(xs)) - 1))], 4)
            cells.append(cell)
        doc["arrival_cost"] = {"quantiles": qs, "min_samples": min_samples, "rows": cells, **({"quantile_min_samples": {format(k, "g"): int(v) for k, v in quantile_min_samples.items()}}
                                                                                              if quantile_min_samples else {})}
    return doc


def load_dynamic_cap_table(spec: dict, base_dir=None, *, arrival_only: bool = False) -> DynamicCapTable:
    """Read execution.hedge.dynamic_table {path, sha256}: the file's sha256 must match, then dynamic_cap_table_from_doc."""
    import hashlib
    import json
    from pathlib import Path
    path = Path(spec["path"])
    if not path.is_absolute() and base_dir is not None:
        path = Path(base_dir) / path
    data = path.read_bytes()
    got = hashlib.sha256(data).hexdigest()
    if got != spec["sha256"]:
        raise ValueError(f"cap dynamic table {path}: sha256 {got} does not match the profile's {spec['sha256']}")
    return dynamic_cap_table_from_doc(json.loads(data), got, arrival_only=arrival_only)


def hedge_cap_dynamic(side: str, touch: Decimal, qty: Decimal, table: DynamicCapTable, max_slip_bps, tick: Decimal, regime: str = "all") -> tuple[Decimal, bool, tuple | None]:
    """Cap rule `dynamic` for one hedge attempt: (cap, the absolute limit bound it, the table row used or None when the size is beyond the table)."""
    row = table.row_for(qty, regime)
    want = float(max_slip_bps) if row is None else row[2]
    binds = row is None or want > float(max_slip_bps)
    bps = min(want, float(max_slip_bps))
    return limit_on_grid(side, touch_slack_price(side, touch, Decimal(str(bps))), tick), binds, row


class HedgeRetry(NamedTuple):
    retry: bool
    due_ns: int | None         # when the retry is due (None = no retry)
    why_not: str               # "" when retrying


def hedge_retry_decision(retries: int, retry_limit: int, permitted: bool, backoff_ns: int, ts_ns: int) -> HedgeRetry:
    """Retry rule of a hedge chain: a retry is sent after the backoff when the reject (or the IOC remainder) permits one and the budget is not used; else the chain is unwound.
    The chain's own limit check (HedgeLifecycle) stays as the second line."""
    if permitted and retries < retry_limit:
        return HedgeRetry(True, ts_ns + backoff_ns, "")
    return HedgeRetry(False, None, "reject not retryable" if not permitted else f"retry budget {retry_limit} used")


def _log_violation(rec: dict, mode: str) -> None:
    """Opt-in measurement (EXEC_VIOLATION_LOG=<file>): append every one-hedge-child violation as a JSON line, so a test-suite or
    scenario run can be counted before the rule is switched to `enforce`. Never read by the engine."""
    import os
    path = os.environ.get("EXEC_VIOLATION_LOG")
    if path:
        import json
        with open(path, "a") as f:
            f.write(json.dumps({"test": os.environ.get("PYTEST_CURRENT_TEST", ""), "mode": mode, **rec}) + "\n")


class ExecutionLayer:
    def __init__(self, cfg: ExecutionConfig | None, *, instrument: str, dispatch_mode: str = "fill_triggered", oms_prices_dynamic_cap: bool = False, oms_runs_schedule: bool = False,
                 oms_runs_split: bool = False) -> None:
        self.cfg = cfg or ExecutionConfig()
        from .config import RUNTIME_REFUSED_CAP, RUNTIME_REFUSED_CAP_NOT_PRICED, RUNTIME_REFUSED_SCHEDULE, RUNTIME_REFUSED_SPLIT
        if self.cfg.routing_mode == "split" and not oms_runs_split:
            raise ValueError(RUNTIME_REFUSED_SPLIT)                 # D4: only the session runtime's OMS runs a split hedge; any other caller (the old loop) refuses
        if self.cfg.hedge.get("cap") == "dynamic" and not self.cfg.hedge.get("dynamic_table"):
            raise ValueError(RUNTIME_REFUSED_CAP)                   # Phase 3 Part 3: no runtime (session, paper or the old loop) runs cap dynamic without a fitted table (C1 mechanism)
        if self.cfg.hedge.get("cap") == "dynamic" and not oms_prices_dynamic_cap:
            raise ValueError(RUNTIME_REFUSED_CAP_NOT_PRICED)        # C1: only the session runtime's OMS prices from the table (OMS._dynamic_cap); any other caller (the old loop) would use another cap
        if self.cfg.hedge.get("schedule", "fast") != "fast" and not oms_runs_schedule:
            raise ValueError(RUNTIME_REFUSED_SCHEDULE.format(self.cfg.hedge.get("schedule")))      # 9B: only the session runtime's OMS runs a schedule; any other caller (the old loop) refuses
        self.instrument = instrument
        self.dispatch_mode = dispatch_mode
        self.intents: dict[str, ExecutionIntent] = {}
        self.journal: _Journal = _Journal()
        self.fills: list[dict] = []                          # every fill the engine booked (4h.5); not capped by JOURNAL_MAX
        self._serial: Counter = Counter()
        self._tactics: dict[str, object] = {}
        self._live: dict[str, set[int]] = {}               # hedge intent id -> child order ids still open
        self._child_intent: dict[int, str] = {}
        self._child_cap: dict[int, float | None] = {}      # order id -> the cap the child was sent with
        self._ghost: set[int] = set()
        self._ghost_release: dict[int, float] = {}
        self._by_signal: dict[int, list[str]] = {}
        self.intent_of_origin: dict[tuple[int, str], str] = {}      # (origin order id, role) -> intent id (retries find their intent)
        self.counts: Counter = Counter()
        self.split_holds: dict[str, str] = {}               # D4: primary intent id -> the key of its split-hedge reservation (every split venue), released when the plan closes
        self.parent_holds: dict[str, str] = {}              # owner 5 Dec D11: parent intent id -> the key of its capacity hold ("parent-hold:<id>"); empty unless sor.parent.reserve_at_admission
        self._parent_hold_legs: dict[str, list[tuple[str, str, str, float]]] = {}   # D11: parent id -> its hold legs (key, venue, side, ratio): the maker leg (ratio 1) and, hedged, the hedge leg (|hedge_ratio|)
        self._parent_hold_view: dict[str, list[dict]] = {}   # owner 5 Dec B: parent id -> per hold leg {venue, side, wanted, held} at its last sync (kept after release, for the parent's records)
        self.strategy_parents = False                        # Step 13a (owner 7 Dec "parents should come from strategies"; session sets it from sor.strategy_parents): a parent naming a strategy_id is refused while False
        self._parent_admission: dict[str, dict] = {}         # 8 Dec gap 1g: parent id -> the inputs its start checks used (hedge ratio, venues, legs, which limits), for an admitted increase
        self._parent_priority: dict[str, int] = {}           # Step 13a: parent id -> its priority (lower first; 0 when not given); read only when two or more parents hold room
        self._last_now: float | None = None                 # the latest time a fill or an expiry was seen (the hold is released once the parent's deadline is past)
        self.violations: list[dict] = []
        self.refusals: list[dict] = []
        self._routing: tuple[str, str] | None = None
        self._routing_map: dict[str, str] = {}                 # K3B phase 2 step 5 (three or more venues, execution.routing.hedge_venue_of): maker venue -> its hedge venue
        self.route_map_waived = False                          # coordinator 4 Dec: set by the session for dynamic_role / split in a TEST-lifecycle profile (the map is each decision's fallback pair only)
        self.reservations = ReservationBook()
        self._limits_fn: Callable[[], RiskLimits] | None = None
        self._base_fn: Callable[[], dict[str, float]] | None = None
        # Phase 3 B4 (owner 21 Nov): shadow routing. With execution.routing.mode shadow and an inputs provider set (the session's route_inputs), every passive primary and hedge decision adds one
        # route record (B1 eligibility and B2 cost of every (rest, hedge) pair, B3 hash chain); the decision itself is unchanged (the fixed route trades). Off: nothing is built or called.
        self.route_records: list[dict] = []
        self._route_inputs_fn: Callable[..., dict] | None = None
        self.after_send: Callable[[str, int, Callable[[], None]], None] | None = None      # 31 Dec (oms.hedge_records_after_send, OFF): takes the write of a hedge's route record, for after the hand-over
        self._route_rooms_fn: Callable[[int], dict[str, bool]] | None = None              # the inputs the hand-over itself changes: {venue: room for a quote in the rate limit}
        self._route_prev = ROUTE_CHAIN_GENESIS
        self.route_record_errors = 0
        self.route_record_first_error: str | None = None
        self.route_best_differs = 0
        self.route_records_dropped = 0
        self._evidence_fn: Callable[..., dict | None] | None = None      # routing evidence (owner 14 Nov, steps B, C, E, F): (venue, side the order consumes, now, qty) -> {evidence name: value} or None. None: nothing is added to any journal record

    def set_evidence_provider(self, fn: Callable[..., dict | None] | None) -> None:
        """Routing evidence: with a provider set, every intent and every child the journal records also carries, for each evidence name the provider returns, `rec[name] = {venue: value}` (for example `depth_quality`,
        `impact`, `order_split`), computed at the decision from what the venue's book showed. Observation only: nothing reads it back and nothing is sent from it. With no provider the records have no such key at all,
        so every existing journal is unchanged."""
        self._evidence_fn = fn

    def _evidence(self, venues, side: str, now: float, qty: float | None = None) -> dict | None:
        if self._evidence_fn is None:
            return None
        consumed = "ask" if side == "buy" else "bid"                       # a buy takes the asks, a sell the bids
        out: dict = {}
        for v in venues:
            for name, value in (self._evidence_fn(v, consumed, now, qty) or {}).items():
                if value is not None:
                    out.setdefault(name, {})[v] = value
        return out or None

    def suggest_tactic(self, state, cfg=None):
        """Gap F: the tactic choose_tactic picks for this market state, or None while execution.tactic_choice is off (it never changes what the layer sends; the caller decides what to do with the answer)."""
        if self.cfg.tactic_choice == "off":
            return None
        from .tactics.base import choose_tactic
        return choose_tactic(state, cfg, allow_market_banded=self.cfg.pairing == "maker_maker")      # MARKET_BANDED is for the market-making pairing only, and then only for its emergency reasons

    # ── routing decision (E0 step (d), owner 12 Nov) ─────────────────────────
    def set_routing(self, rest_venue: str, hedge_venue: str) -> None:
        """The fixed assignment: `rest_venue` rests the passive leg, `hedge_venue` hedges it (the venue selector in `fixed` mode; `dynamic` would only be reported, and no cost inputs exist here, so it is not computed)."""
        if rest_venue == hedge_venue:
            raise ValueError("the resting venue and the hedge venue must differ")
        decision = assign_rest_hedge([RestHedgeVenue(rest_venue, True, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0), RestHedgeVenue(hedge_venue, True, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)], mode="fixed", fixed=(rest_venue, hedge_venue))
        self._routing = (decision.chosen.rest, decision.chosen.hedge)

    def set_routing_map(self, mapping: dict[str, str]) -> None:
        """K3B phase 2 step 5 (owner 2 Dec): with three or more venues, each maker venue rests its own passive leg and is hedged on its mapped venue. A hedge child on another venue is refused
        (route_venue: REFUSED:ROUTE_HEDGE_MISMATCH, owner), never re-routed."""
        if any(rest == hedge for rest, hedge in mapping.items()):
            raise ValueError("the resting venue and the hedge venue must differ")
        self._routing_map = dict(mapping)

    def set_route_inputs_provider(self, fn: Callable[..., dict] | None) -> None:
        """Phase 3 B4: `fn(role="rest"|"hedge", side, qty, now_ns) -> {"states": [VenueRoleState], "costs": [RouteCost], "not_evaluable_passes": (...), "context": {...}}`, read only when
        execution.routing.mode is shadow."""
        self._route_inputs_fn = fn

    def _shadow_route(self, *, role, passive: bool, side: str | None, qty: float | None, now_ns: int | None, order_id, decision: "RouteDecision", fixed: tuple[str, str] | None = None,
                      rooms: dict[str, bool] | None = None) -> None:
        """Phase 3 B4: one route record for this decision (observe-only). A provider error is counted, never raised into the dispatch. `fixed` (three or more venues, the step 5 map): this
        decision's own fixed pair (rest = the maker venue, hedge = map[maker]); with two venues the one fixed pair (`_routing`)."""
        fixed = fixed if fixed is not None else self._routing
        if self.cfg.routing_mode != "shadow" or self._route_inputs_fn is None or fixed is None:
            return
        if not ((role == Role.PRIMARY and passive) or role == Role.HEDGE):
            self.counts["route_shadow_skipped_own_venue"] += 1             # a taker primary, an unwind or a flatten keeps its venue (a reduce-only order belongs to the venue holding the position)
            return
        if self.after_send is not None and role == Role.HEDGE and rooms is None:
            now = int(now_ns or 0)
            try:
                rooms = self._route_rooms_fn(now)
            except Exception as exc:                                  # as below: counted, never raised into the dispatch
                self._note_route_record_error(exc)
                return
            self.after_send("route", now, partial(self._shadow_route, role=role, passive=passive, side=side, qty=qty, now_ns=now_ns, order_id=order_id, decision=decision, fixed=fixed, rooms=rooms))
            return
        if len(self.route_records) >= ROUTE_RECORDS_MAX:
            self.route_records_dropped += 1                                    # counted, and the file ends with a TRUNCATED marker (owner decision 3)
            return
        try:
            import dataclasses
            leg = "rest" if role == Role.PRIMARY else "hedge"
            got = self._route_inputs_fn(role=leg, side=side, qty=qty, now_ns=now_ns, **({"rooms": rooms} if rooms is not None else {}))
            passes = tuple(got.get("not_evaluable_passes", ()))
            ranked = rank_routes(got["states"], got["costs"], fixed=fixed, not_evaluable_passes=passes)
            inputs = {"states": [_state_row(s) for s in got["states"]], "costs": [dataclasses.asdict(c) for c in got["costs"]], "fixed": list(fixed),      # batch 6: health fields only when evaluated
                      "not_evaluable_passes": list(passes), "context": got.get("context", {}),
                      "order": {"order_id": order_id, "leg": leg, "side": side, "qty": qty, "decided_venue": decision.venue, "reason": decision.reason}}
            versions = {"execution_config_sha256": self.cfg.sha256(), "model": "crypto_stat_arb.ems.venue_selector rank_routes (B1 eligibility, B2 cost terms)",
                        "label": "COUNTERFACTUAL: the fixed route trades; best is what the score would pick"}
            plan = got.get("hedge_plan") if leg == "hedge" else None
            if plan is not None:                                    # Step 7b: this hedge's candidate plans, scores, winner and why, with the books they were scored on (the record reproduces them)
                ranked, inputs = {**ranked, "plan_choice": plan["choice"]}, {**inputs, "hedge_plan": plan["inputs"]}
                versions = {**versions, "plan_model": "crypto_stat_arb.ems.venue_selector split_hedge(plans): taking only; weights ASSUMED"}
            rec = route_record(len(self.route_records), int(now_ns or 0), ranked, inputs, versions, self._route_prev)
            self.route_records.append(rec)
            self._route_prev = rec["hash"]
            if ranked.get("best") is not None and (ranked["best"]["rest"], ranked["best"]["hedge"]) != tuple(fixed):
                self.route_best_differs += 1
        except Exception as exc:
            self._note_route_record_error(exc)

    def _note_route_record_error(self, exc: Exception) -> None:
        self.route_record_errors += 1
        if self.route_record_first_error is None:
            self.route_record_first_error = f"{type(exc).__name__}: {exc}"

    def decide_route(self, *, role: str, passive: bool, order_venue: str) -> "RouteDecision":
        """The ONE place a child's venue is decided; the router (StrategyDirectedRouter) only executes it. Fixed mode: a passive primary leg goes to the resting venue, a hedge to the hedge venue; a taker primary leg
        and an unwind or flatten keep the venue they were built for (a reduce-only order belongs to the venue that holds the position). With no assignment configured the decision is the order's own venue."""
        if self._routing_map and self.cfg.routing_mode in ("fixed", "shadow"):     # step 5: the map (three or more venues); a mismatched hedge was already refused in route_venue
            decision = RouteDecision(order_venue, "MAPPED_REST" if role == Role.PRIMARY and passive else "MAPPED_HEDGE" if role == Role.HEDGE else "OWN_VENUE")
        elif self._routing is None and not self._routing_map:
            decision = RouteDecision(order_venue, "NO_ROUTING_RULE")
        elif self.cfg.routing_mode == "dynamic_role" and ((role == Role.PRIMARY and passive) or role == Role.HEDGE):
            # Phase 3 D3 (owner 25 Nov): the session chose the resting venue (TradingSession._dynamic_route) and the OMS built the hedge on the other venue of the package: each keeps its own venue
            decision = RouteDecision(order_venue, "DYNAMIC_REST" if role == Role.PRIMARY else "DYNAMIC_HEDGE")
        elif self.cfg.routing_mode == "split" and role == Role.HEDGE:
            decision = RouteDecision(order_venue, "SPLIT_HEDGE")             # D4: each piece of a split hedge was built by the OMS for its own split venue
        elif self._routing is None:                                          # coordinator 4 Dec: the map under dynamic_role or split (three or more venues); any other order keeps its venue
            decision = RouteDecision(order_venue, "OWN_VENUE")
        elif role == Role.PRIMARY and passive:
            decision = RouteDecision(self._routing[0], "FIXED_REST")
        elif role == Role.HEDGE:
            decision = RouteDecision(self._routing[1], "FIXED_HEDGE")
        else:
            decision = RouteDecision(order_venue, "OWN_VENUE")
        self.counts["route_decisions"] += 1
        return decision

    # ── risk wiring ──────────────────────────────────────────────────────────
    def set_risk(self, limits_fn: Callable[[], RiskLimits], base_fn: Callable[[], dict[str, float]]) -> None:
        self._limits_fn, self._base_fn = limits_fn, base_fn

    def _risk_gate(self, legs: list[tuple[str, str, float]], signal_id: int, own_parent: str = "", reducing: bool = False) -> None:
        """Check ONLY (pure). Raises RiskRefused in `enforce`; in `count` it records what would have been refused. E0 step (c): this is gate 1 of the two atomic gates (the layer's base ceiling over filled +
        reserved exposure); the core's notional / margin / residual reservation (`risk.reserve`) is gate 2. Both are decided before anything is written; the layer's check runs first."""
        if self.cfg.pairing == "none":                                    # a market-making quote (owner 13 Nov): the per-pair inventory cap, beside the other reservations; there is no arb ceiling
            if self.cfg.risk_reservation == "off" or self._base_fn is None:
                return
            why = self.reservations.quote_breach(float(self.cfg.quote["inventory_cap_base"]), legs, sum(self._base_fn().values()))
        elif self.cfg.risk_reservation == "off" or self._limits_fn is None or self._base_fn is None:
            return
        else:
            with self._own_hold_aside(own_parent, every=reducing):
                why = self.reservations.headroom_breach(self._limits_fn(), legs, self._base_fn())
        if not why:
            return
        self.counts["risk_would_refuse"] += 1
        if len(self.refusals) < 50:
            self.refusals.append({"signal_id": signal_id, "why": why, "legs": [list(l) for l in legs]})
        if self.cfg.risk_reservation == "enforce":
            self.counts["risk_refusals"] += 1
            raise RiskRefused(f"signal {signal_id}: {why}")

    @contextmanager
    def _own_hold_aside(self, own_parent: str, every: bool = False):
        """Owner 5 Dec D11: a parent's hold is its own future increments, so it never blocks one of them (it blocks every OTHER intent). Every check of the parent's own increment (the layer's gate, the
        dynamic_role candidate venues, the split hedge venues) runs inside this: each hold leg is lowered to 0 for the check and restored after, whatever the check raises.
        `every` (owner 5 Dec, D11 answer: "Never blocks a hedge, exit or residual order of any parent"): a risk-reducing primary sets EVERY parent's hold aside, not only its own parent's."""
        legs = [leg for p_legs in self._parent_hold_legs.values() for leg in p_legs] if every else (self._parent_hold_legs.get(own_parent, []) if own_parent else [])
        held = [r for key, _v, _s, _k in legs if (r := self.reservations.held.get(key)) is not None]
        lowered = [r.remaining for r in held]
        for r in held:
            r.remaining = 0.0
        try:
            yield
        finally:
            for r, q in zip(held, lowered):
                r.remaining += q

    # ── intents ──────────────────────────────────────────────────────────────
    def _create(self, *, role: str, side: str, qty: float, venues: tuple[str, ...], worst_price: float | None, now: float,
                signal_id: int, parent: ExecutionIntent | None, parent_filled_qty: float, urgency: str, deadline_ts: float | None,
                reason: str, tactic_hint: str, dust_included: float = 0.0, estimate: dict | None = None, sor: dict | None = None, intent_id: str | None = None) -> ExecutionIntent:
        kind = _KIND[role]
        if intent_id is None:
            self._serial[(signal_id, kind)] += 1
            iid = f"sig{signal_id}-{kind}{self._serial[(signal_id, kind)]}"
        else:                                                           # 2.4 fix 1 (sor.resume_after_restart): a parent re-created under its saved id; the counter moves past it, so no later id repeats it
            iid, tail = intent_id, intent_id.removeprefix(f"sig{signal_id}-{kind}")
            if tail.isdigit():
                self._serial[(signal_id, kind)] = max(self._serial[(signal_id, kind)], int(tail))
        it = ExecutionIntent(intent_id=iid, role=role, instrument=self.instrument, side=side, qty=qty, venues=tuple(venues),
                             worst_price=worst_price, urgency=urgency, deadline_ts=deadline_ts, tactic_hint=tactic_hint, reason=reason,
                             parent_id=parent.intent_id if parent is not None else "", parent_filled_qty=parent_filled_qty,
                             signal_id=signal_id, created_ts=now, dust_included=dust_included, estimate=estimate, **(sor or {}))
        self.intents[iid] = it
        self._by_signal.setdefault(signal_id, []).append(iid)
        if self.journal.room():
            rec = {"seq": len(self.journal), "event": "intent", **it.as_record()}
            ev = self._evidence(venues, side, now, qty)
            if ev is not None:
                rec.update(ev)                                         # routing evidence (owner 14 Nov): present only when a provider is set
            self.journal.append(rec)
        self.counts["intents_" + role] += 1
        if role == Role.HEDGE:
            self._live[iid] = set()
        return it

    def _validate_open(self, role: str, qty: float, worst_price: float | None, signal_id: int, parent, parent_filled_qty: float, dust_only: bool = False) -> None:
        if role == Role.HEDGE:
            if parent is None and not dust_only:
                raise IntentError("a hedge intent needs its parent intent")
            if parent_filled_qty < qty - 1e-9 and self.dispatch_mode != "simultaneous" and not dust_only:
                raise IntentError(f"hedge for {qty} opened with only {parent_filled_qty} filled on {parent.intent_id} "
                                  f"(a hedge exists only after the maker fill)")
        if worst_price is None and self.cfg.price_cap_required and role not in (Role.UNWIND, Role.FLATTEN):
            raise IntentError(f"{role} intent for signal {signal_id} has no worst_price (price cap is mandatory)")

    def open_intent(self, *, role: str, side: str, qty: float, venues: tuple[str, ...], worst_price: float | None, now: float,
                    signal_id: int, parent: ExecutionIntent | None = None, parent_filled_qty: float = 0.0, urgency: str = "normal",
                    deadline_ts: float | None = None, reason: str = "", tactic_hint: str = "", dust_included: float = 0.0, dust_only: bool = False,
                    sor: dict | None = None) -> ExecutionIntent:
        if role == Role.PRIMARY:
            return self.open_primary_group([dict(side=side, qty=qty, venues=venues, worst_price=worst_price, urgency=urgency,
                                                 deadline_ts=deadline_ts, reason=reason, tactic_hint=tactic_hint, **({"sor": sor} if sor else {}))],
                                           now=now, signal_id=signal_id)[0]
        self._validate_open(role, qty, worst_price, signal_id, parent, parent_filled_qty, dust_only)
        it = self._create(role=role, side=side, qty=qty, venues=venues, worst_price=worst_price, now=now, signal_id=signal_id,
                          parent=parent, parent_filled_qty=parent_filled_qty, urgency=urgency, deadline_ts=deadline_ts,
                          reason=reason, tactic_hint=tactic_hint, dust_included=dust_included, sor=sor)
        return it

    def open_primary_group(self, specs: list[dict], *, now: float, signal_id: int, gated: bool = False) -> list[ExecutionIntent]:
        """All primary legs of one signal: validate, check the worst-case exposure with every leg added, then create and reserve
        them — all or none, in one call (4h.2). A refusal leaves the layer exactly as it was."""
        for sp in specs:
            self._validate_open(Role.PRIMARY, sp["qty"], sp["worst_price"], signal_id, None, 0.0)
        if any((sp.get("sor") or {}).get("is_parent") for sp in specs):
            return [self._open_parent(sp, now=now, signal_id=signal_id) for sp in specs]
        for sp in specs:                                                   # owner 5 Dec part 1: an increment needs its parent open and inside the parent's remaining target
            po = (sp.get("sor") or {}).get("parent_order")
            if po:
                parent = self.intents.get(po)
                if parent is None or not parent.is_parent or parent.terminal:
                    raise IntentError(f"increment of {po!r}: no open parent order")
                if parent.deadline_ts is not None and now > parent.deadline_ts:
                    raise RiskRefused(f"PARENT_EXPIRED: {po} expired at {parent.deadline_ts}")
                if sp["side"] != parent.side or sp["qty"] > parent.qty - parent.filled_qty - self._parent_working(po) + 1e-9:
                    raise IntentError(f"increment of {po}: side or size outside the parent's remaining target")
        legs = [(sp["venues"][0], sp["side"], sp["qty"]) for sp in specs]
        own = next(((sp.get("sor") or {}).get("parent_order", "") for sp in specs), "")
        reducing = bool(self._parent_hold_legs) and any(                  # D11 (owner 5 Dec): a hedge, exit or residual primary (its purpose, else its parent's) is never blocked by any parent's hold
            purpose_reduces_risk((sp.get("sor") or {}).get("purpose") or getattr(self.intents.get((sp.get("sor") or {}).get("parent_order", "")), "purpose", ""), False) for sp in specs)
        if not gated:                                                     # `gated`: the caller already ran this check (IntentObserver.admit) and must not count it twice
            self._risk_gate(legs, signal_id, own_parent=own, reducing=reducing)   # may raise; nothing written yet
        for sp in specs:                                                   # Phase 3 D1 (owner 25 Nov, dynamic_role only): every candidate venue must fit, checked before anything is written
            if sp.get("candidates") and self.cfg.risk_reservation != "off" and self._limits_fn is not None:
                with self._own_hold_aside(own, every=reducing):           # D11: the parent's own hold steps aside here too (the 5 Dec Tokyo parent cut: it refused every slice of its own parent)
                    breaches = {v: self.reservations.headroom_breach(self._limits_fn(), [(v, sd, sp["qty"])], self._base_fn()) for v, sd in sp["candidates"].items()}
                bad = {v: w for v, w in breaches.items() if w}
                if bad:
                    self.counts["candidate_reservation_refusals"] += 1
                    if self.cfg.risk_reservation == "enforce":
                        raise RiskRefused("candidate_reservation:" + ";".join(f"{v}:{w}" for v, w in sorted(bad.items())))
        split_ok: dict[int, bool] = {}
        for i, sp in enumerate(specs):                                     # D4 (split only): the hedge leg must fit at its FULL size on EVERY split venue, all or none, checked before anything is written
            if sp.get("split_hedge") and self.cfg.risk_reservation != "off" and self._limits_fn is not None:
                with self._own_hold_aside(own, every=reducing):
                    breaches = {v: self.reservations.headroom_breach(self._limits_fn(), [(v, sd, sp["qty"])], self._base_fn()) for v, sd in sp["split_hedge"].items()}
                bad = {v: w for v, w in breaches.items() if w}
                split_ok[i] = not bad
                if bad:
                    self.counts["split_hedge_reservation_refusals"] += 1
                    if self.cfg.risk_reservation == "enforce":
                        raise RiskRefused("split_hedge_reservation:" + ";".join(f"{v}:{w}" for v, w in sorted(bad.items())))
        out = []
        for sp in specs:
            it = self._create(role=Role.PRIMARY, side=sp["side"], qty=sp["qty"], venues=sp["venues"], worst_price=sp["worst_price"],
                              now=now, signal_id=signal_id, parent=None, parent_filled_qty=0.0, urgency=sp.get("urgency", "normal"),
                              deadline_ts=sp.get("deadline_ts"), reason=sp.get("reason", ""), tactic_hint=sp.get("tactic_hint", ""), estimate=sp.get("estimate"),
                              sor=sp.get("sor"))
            if it.parent_order:
                parent = self.intents[it.parent_order]
                if parent.state == IntentState.ACCEPTED:
                    self._move(parent, IntentState.WORKING, now, "first increment")
                self.counts["parent_increments"] += 1
            cand = sp.get("candidates")
            if cand and self._limits_fn is not None:
                why, _ = self.reservations.reserve_candidates(it.intent_id, cand, sp["qty"], sorted(cand), self._limits_fn(), self._base_fn())
                if why:                                                    # count mode, a candidate breaches: the chosen venue alone is reserved (as fixed mode); counted
                    self.counts["candidate_reservations_partial"] += 1
                    self.reservations.reserve(it.intent_id, sp["venues"][0], sp["side"], sp["qty"])
                else:
                    self.counts["candidate_reservations_made"] += 1
            else:
                self.reservations.reserve(it.intent_id, sp["venues"][0], sp["side"], sp["qty"])
            split = sp.get("split_hedge")
            if split and self._limits_fn is not None and split_ok.get(len(out), True):
                key = it.intent_id + ":split_hedge"                         # D4: held under its own key until the plan closes (IntentObserver.plan_closed); over-reserving is safe, under-reserving is not
                why, _ = self.reservations.reserve_candidates(key, split, sp["qty"], sorted(split), self._limits_fn(), self._base_fn())
                if why:
                    self.counts["split_hedge_reservations_not_made"] += 1
                else:
                    self.split_holds[it.intent_id] = key
                    self.counts["split_hedge_reservations_made"] += 1
            out.append(it)
        self.counts["reservations_made"] += len(out)
        if self.parent_holds:                                             # owner 5 Dec B: any reservation change moves every venue room: every parent hold is re-set
            self._parent_holds_sync_all()
        return out

    def _parent_working(self, parent_id: str) -> float:
        """The unfilled quantity of a parent's increments that are still open (they may still fill)."""
        return sum(i.qty - i.filled_qty for i in self.intents.values() if i.parent_order == parent_id and not i.terminal)

    def _parent_hold_sync(self, parent_id: str) -> None:
        """Owner 5 Dec D11 (switch sor.parent.reserve_at_admission): the parent's hold = its remaining capacity, qty - filled - working, booked PER LEG: the parent's side on its maker venue and, for a
        hedged parent, the opposite side x |hedge_ratio| on its hedge venue (so a hedged parent holds venue room on both venues and adds ~0 to the net). Re-set on every increment admit, fill and close;
        released when the parent ends or expires. (5 Dec Tokyo parent cut: the first build booked the whole remainder as a net buy on a pseudo-venue PARENT, larger than the net ceiling for a hedged parent.)"""
        key = self.parent_holds.get(parent_id)
        if key is None:
            return
        p = self.intents[parent_id]
        legs = self._parent_hold_legs.get(parent_id, [])
        if p.terminal or (p.deadline_ts is not None and self._last_now is not None and self._last_now > p.deadline_ts):
            for k, _v, _s, _r in legs:
                self.reservations.release(k)
            del self.parent_holds[parent_id]
            self._parent_hold_legs.pop(parent_id, None)
            self.counts["parent_holds_released"] += 1
            return
        left = max(0.0, p.qty - p.filled_qty - self._parent_working(parent_id))
        rooms = self.leg_venue_rooms([(venue, side, ratio) for _k, venue, side, ratio in legs], own_parent=parent_id)     # owner 5 Dec B: each leg held at most at its venue room
        view = []
        for i, (k, venue, side, ratio) in enumerate(legs):
            want = left * ratio
            held = want if rooms is None else min(want, rooms[i] * ratio)
            view.append({"venue": venue, "side": side, "wanted": round(want, 9), "held": round(held, 9)})
            r = self.reservations.held.get(k)
            if r is None:
                self.reservations.reserve(k, venue, side, held)
            else:
                r.remaining = held
        self._parent_hold_view[parent_id] = view

    def _parent_holds_sync_all(self) -> None:
        """Owner 5 Dec B: a capped hold depends on every venue room, which any reserve, fill or release moves: re-set every open parent hold (an uncapped hold is unchanged by a re-set).
        Step 13a (7 Dec), the priority order among parents: with two or more holds, every hold is set to zero first and then re-set in order (risk-reducing purpose first, then the lower
        priority number, then the earlier parent), so an earlier parent in that order takes the venue room first. One hold (every run before 13a): the same as before."""
        order = list(self.parent_holds)
        if len(order) > 1:
            order.sort(key=lambda pid: (not purpose_reduces_risk(self.intents[pid].purpose, False), self._parent_priority.get(pid, 0), self.intents[pid].created_ts, pid))
            for pid in order:
                for k, _v, _s, _r in self._parent_hold_legs.get(pid, []):
                    r = self.reservations.held.get(k)
                    if r is not None:
                        r.remaining = 0.0
        for pid in order:
            self._parent_hold_sync(pid)

    def parent_expired(self, parent_id: str, now: float) -> None:
        """The session's expiry of a parent: its hold (D11) is released at once; the parent's increments end as their orders end."""
        self._last_now = now
        self._parent_hold_sync(parent_id)

    def _parent_caps(self, side: str, purpose: str, hr: float, hv_given: dict, leg_venues: list, chk: dict, admission_limits: bool, admission_venue_room: bool) -> dict:
        """The start-check caps of a parent (participation; with admission_limits the symbol cap per side and the gross limit; with admission_venue_room the venues' room), in parent units.
        Moved out of _open_parent as it was (8 Dec gap 1g), so an admitted increase of a parent runs the same checks (admit_parent_increase)."""
        mid, cap, opp = chk.get("mid"), chk.get("participation_qty"), ("sell" if side == "buy" else "buy")
        caps = {"participation": cap} if cap is not None else {}
        if admission_limits:                                              # D12 (owner's answer 5 Dec): the symbol cap per side and the gross limit, in the SAME minimum as the participation cap
            if chk.get("symbol_cap_usd") is None:
                raise ValueError("sor.parent.admission_limits needs the symbol cap (sor.symbol_cap_usd for the parent's underlying) in the start check")
            if not purpose_reduces_risk(purpose, False) and mid and self._base_fn is not None:
                base = self._base_fn()                                    # one USD cap per underlying, NOT scaled by the venue count; each side at or under it; converted at the admission mid
                buys, sells = self.reservations.totals()
                cap_base = float(chk["symbol_cap_usd"]) / float(mid)
                side_now = {"buy": sum(max(0.0, b) for b in base.values()) + sum(buys.values()), "sell": sum(max(0.0, -b) for b in base.values()) + sum(sells.values())}
                ratio = {side: 1.0, opp: abs(hr)}                   # the parent's long and short legs per unit (a hedged parent adds |hedge_ratio| on the other side)
                for sd, name in (("buy", "symbol_cap_long"), ("sell", "symbol_cap_short")):
                    if ratio[sd] > 1e-9:
                        caps[name] = max(0.0, cap_base - side_now[sd]) / ratio[sd]
            g_lim, g_now = chk.get("gross_limit_usd"), chk.get("gross_now_usd")
            if g_lim is not None and g_now is not None and mid:
                caps["gross"] = max(0.0, float(g_lim) - float(g_now)) / (float(mid) * (1.0 + abs(hr)))
        if admission_venue_room:                                          # owner 6 Dec (Ariel 3; desk 5): what the parent's venues can hold, both legs: min(sum of the rest set's rooms, sum of the hedge set's / |ratio|)
            rests = [str(v).upper() for v in (hv_given.get("rests") or [leg_venues[0][0]])]
            hedges = [str(v).upper() for v in (hv_given.get("hedges") or ([hv_given["hedge"]] if hv_given.get("hedge") else []))]
            rr = self.leg_venue_rooms([(v, side, 1.0) for v in rests])
            hr_rooms = self.leg_venue_rooms([(v, opp, abs(hr)) for v in hedges]) if hedges and abs(hr) > 1e-9 else []
            if rr is not None and hr_rooms is not None:
                caps["venue_room"] = min([sum(rr)] + ([sum(hr_rooms)] if hr_rooms else []))
        return caps

    def admit_parent_increase(self, intent: ExecutionIntent, new_qty: float, chk: dict, *, now: float) -> float:
        """8 Dec audit gap 1g (sor.parent.amend.increase admit): a larger target for an open parent passes the checks a new parent passes, for the time left. The parent's quantity still to
        trade (new target less filled) is checked against the participation quantity over the time left; the INCREASE is checked against the symbol cap per side, the gross limit and the
        venues' room when the parent was admitted with them. An entry parent over a cap is reduced to fit (as at admission), any other purpose is admitted whole (stretch). The business minimum
        is not asked again (the parent passed it). Returns the admitted target on the parent's lot; raises RiskRefused when nothing can be added. Journalled as parent_increase."""
        adm = self._parent_admission.get(intent.intent_id)
        if adm is None or intent.terminal:
            raise RiskRefused(f"parent {intent.intent_id} has no admission record or has ended")
        add = new_qty - intent.qty
        caps = self._parent_caps(intent.side, intent.purpose, adm["hr"], adm["hv"], adm["legs"], {**chk, "participation_qty": None}, adm["limits"], adm["venue_room"])
        part = chk.get("participation_qty")
        if part is not None:                                              # participation is on what is left to trade, not on the increase alone
            caps["participation"] = max(0.0, float(part) - (intent.qty - intent.filled_qty))
        binding = min(caps, key=caps.get) if caps else ""
        verdict = "PASS"
        if caps and add > caps[binding] + 1e-12:
            if intent.purpose == "entry" or binding.startswith("symbol_cap"):
                add, verdict = caps[binding], "REDUCE"
            else:
                verdict = "STRETCH"
        if chk.get("lot") and add > 0:
            import math
            lot = float(chk["lot"])
            add = float(Decimal(str(chk["lot"])) * math.floor(add / lot + 1e-9))
        rec = {"event": "parent_increase", "intent_id": intent.intent_id, "qty_from": intent.qty, "requested_qty": new_qty, "admitted_qty": intent.qty + max(add, 0.0) if add > 0 else intent.qty,
               "verdict": verdict if add > 0 else "DECLINE", "caps": {k: round(v, 9) for k, v in caps.items()}, "binding_cap": binding, "ts": now}
        if self.journal.room():
            self.journal.append({"seq": len(self.journal), **rec})
        if add <= 0:
            self.counts["parent_increases_refused"] += 1
            raise RiskRefused(f"{(binding or 'participation').upper()}_NOTHING_LEFT: no room for an increase ({rec['caps']})")
        self.counts["parent_increases_" + verdict.lower()] += 1
        return round(intent.qty + add, 12)

    def _open_parent(self, sp: dict, *, now: float, signal_id: int) -> ExecutionIntent:
        """SOR AND DESK ORDER (owner 5 Dec) part 1: open a parent order. It reserves nothing and sends nothing (each increment reserves for itself). The start checks (schedule_refusal): the USD business
        minimum (ENTRY only) and participation to expiry: an ENTRY parent larger than the participation quantity is REDUCED to it, then declined if it is under the minimum; any other purpose is never
        declined for size (a parent larger than the participation quantity is admitted whole and counted parents_stretch)."""
        sor = dict(sp["sor"])
        chk = sor.pop("start_check", {}) or {}                           # {"mid", "participation_qty", "entry_min_usd"}: the caller's inputs (the volume forecast is the caller's, ASSUMED)
        reserve_at_admission = bool(sor.pop("reserve_at_admission", False))   # owner 5 Dec D11 (OFF unless the profile's sor.parent says so)
        admission_limits = bool(sor.pop("admission_limits", False))           # owner 5 Dec D12 (OFF unless the profile's sor.parent says so)
        admission_venue_room = bool(sor.pop("admission_venue_room", False))   # owner 6 Dec (Ariel 3, the feasibility result): OFF unless sor.parent says so
        hv_given = dict(sor.pop("hold_venues", None) or {})                 # {"maker", "hedge"}: the parent's venues for D11 and D12 (the session's algo venues); maker defaults to the first venue
        priority = sor.pop("priority", 0)                                   # Step 13a (7 Dec): the parent's priority among parents (lower first); not an intent field
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise IntentError(f"a parent's priority must be an integer (lower goes first), got {priority!r}")
        if sor.get("strategy_id") and not self.strategy_parents:            # Step 13a: a strategy's parent needs the switch (sor.strategy_parents); the desk's parent (no strategy_id) is unchanged
            self.counts["parents_refused_strategy_off"] += 1
            raise RiskRefused(f"STRATEGY_PARENT_OFF: a parent from strategy {sor['strategy_id']!r} while sor.strategy_parents is off")
        hr = float(sor.get("hedge_ratio", 0.0) or 0.0)
        opp = "sell" if sp["side"] == "buy" else "buy"
        leg_venues = [(str(hv_given.get("maker") or sp["venues"][0]).upper(), sp["side"], 1.0)]
        if hv_given.get("hedge") and abs(hr) > 1e-9:
            leg_venues.append((str(hv_given["hedge"]).upper(), opp, abs(hr)))
        qty, mid = sp["qty"], chk.get("mid")
        caps = self._parent_caps(sp["side"], sor.get("purpose", ""), hr, hv_given, leg_venues, chk, admission_limits, admission_venue_room)
        binding = min(caps, key=caps.get) if caps else ""
        cap = caps[binding] if caps else None
        if admission_limits or admission_venue_room:
            chk = {**chk, "caps": {k: round(v, 9) for k, v in caps.items()}, "binding_cap": binding}
        verdict = "PASS"
        if cap is not None and qty > cap + 1e-12:
            if sor.get("purpose") == "entry" or binding.startswith("symbol_cap"):      # D12: a new-risk parent over the symbol cap is reduced to fit (risk-reducing purposes never meet it)
                qty, verdict = cap, "REDUCE"
            else:
                verdict = "STRETCH"
                self.counts["parents_stretch"] += 1
        lot_floor = None
        if chk.get("lot") and qty > 0:                                    # user 6 Dec ("round the parent to a tradable step at open"): the admitted size on the step the schedule uses (the session's
            import math                                                   # start check; the layer has no instrument master), after the caps; the floored-off amount is journalled
            lot = float(chk["lot"])
            floored = float(Decimal(str(chk["lot"])) * math.floor(qty / lot + 1e-9))          # Decimal: 6879.4, not 6879.400000000001
            lot_floor, qty = round(qty - floored, 12), floored
        why = schedule_refusal(None, purpose=sor.get("purpose", ""), notional_usd=(qty * mid if mid else None), participation_qty=cap, requested_qty=qty,
                               entry_min_usd=chk.get("entry_min_usd", 20000.0)) if qty > 0 else ("BELOW_ONE_LOT" if lot_floor else (binding or "participation").upper() + "_NOTHING_LEFT")
        rec = {"event": "parent_start", "requested_qty": sp["qty"], "admitted_qty": qty if not why else 0.0, "verdict": "DECLINE" if why else verdict, "why": why or "", "ts": now, **chk,
               **({"lot_floor": lot_floor} if lot_floor is not None else {})}
        if why:
            self.counts["parents_declined"] += 1
            if self.journal.room():
                self.journal.append({"seq": len(self.journal), **rec})
            raise RiskRefused(why)
        sor["is_parent"] = True
        if mid and not sor.get("target_usd"):
            sor["target_usd"] = qty * mid
        it = self._create(role=Role.PRIMARY, side=sp["side"], qty=qty, venues=sp["venues"], worst_price=sp["worst_price"], now=now, signal_id=signal_id, parent=None,
                          parent_filled_qty=0.0, urgency=sp.get("urgency", "normal"), deadline_ts=sp.get("deadline_ts"), reason=sp.get("reason", ""),
                          tactic_hint=sp.get("tactic_hint", ""), sor=sor)
        if self.journal.room():
            self.journal.append({"seq": len(self.journal), **rec, "intent_id": it.intent_id})
        if verdict != "STRETCH":
            self.counts["parents_" + verdict.lower()] += 1
        self.counts["parents_opened"] += 1
        return self._parent_register(it, hr, hv_given, leg_venues, admission_limits, admission_venue_room, priority, reserve_at_admission, now)

    def _parent_register(self, it: ExecutionIntent, hr: float, hv_given: dict, leg_venues: list, admission_limits: bool, admission_venue_room: bool, priority: int,
                         reserve_at_admission: bool, now: float) -> ExecutionIntent:
        """A parent's admission info, priority and hold (D11), as _open_parent sets them; also the resume of a parent after a restart (resume_parent)."""
        self._parent_admission[it.intent_id] = {"hr": hr, "hv": hv_given, "legs": leg_venues, "limits": admission_limits, "venue_room": admission_venue_room}      # 8 Dec gap 1g
        if priority:
            self._parent_priority[it.intent_id] = priority
        if reserve_at_admission:
            self.parent_holds[it.intent_id] = "parent-hold:" + it.intent_id
            self._parent_hold_legs[it.intent_id] = [("parent-hold:" + it.intent_id + ("" if i == 0 else ":hedge"), v, sd, ratio) for i, (v, sd, ratio) in enumerate(leg_venues)]
            self._last_now = now
            if len(self.parent_holds) > 1:                                # Step 13a: a second parent's hold is placed by the priority order (every hold re-set)
                self._parent_holds_sync_all()
            else:
                self._parent_hold_sync(it.intent_id)
            self.counts["parent_holds_made"] += 1
        return it

    def parent_record(self, parent_id: str) -> dict:
        """2.4 fix 1 (owner 10 Dec, sor.resume_after_restart): what resume_parent needs to re-create a parent in a new process, as JSON: the intent record (with the parent fields), its
        admission info, priority and whether it holds venue room (D11). Its fills are NOT here: after a restart they come from the venue (the restored plans after the restart check)."""
        it = self.intents[parent_id]
        adm = self._parent_admission.get(parent_id, {})
        return {**it.as_record(), "admission": {"hr": adm.get("hr", 0.0), "hv": dict(adm.get("hv") or {}), "legs": [list(x) for x in adm.get("legs") or ()],
                                                "limits": bool(adm.get("limits")), "venue_room": bool(adm.get("venue_room"))},
                "priority": self._parent_priority.get(parent_id, 0), "reserve_at_admission": parent_id in self.parent_holds}

    def resume_parent(self, rec: dict, filled_qty: float, now: float) -> ExecutionIntent:
        """2.4 fix 1: re-create a parent from parent_record after a restart, under its saved id, creation time, deadline, size and price cap; none of the start checks run again (it was
        admitted before the restart). Registered as _open_parent registers it; then `filled_qty` (what the venue confirms done) is booked through note_filled, which sets its state and hold."""
        from .intent import PARENT_FIELDS
        sor = {k: rec[k] for k in PARENT_FIELDS if k in rec}
        sor["is_parent"] = True
        it = self._create(role=rec["role"], side=rec["side"], qty=float(rec["qty"]), venues=tuple(rec["venues"]), worst_price=rec["worst_price"], now=float(rec["created_ts"]),
                          signal_id=int(rec["signal_id"]), parent=None, parent_filled_qty=0.0, urgency=rec.get("urgency", "normal"), deadline_ts=rec["deadline_ts"],
                          reason=rec.get("reason", ""), tactic_hint=rec.get("tactic_hint", ""), sor=sor, intent_id=rec["intent_id"])
        adm = rec.get("admission") or {}
        self.counts["parents_resumed"] += 1
        self._parent_register(it, float(adm.get("hr", 0.0)), dict(adm.get("hv") or {}), [tuple(x) for x in adm.get("legs") or ()], bool(adm.get("limits")),
                              bool(adm.get("venue_room")), int(rec.get("priority", 0)), bool(rec.get("reserve_at_admission")), now)
        if self.journal.room():
            self.journal.append({"seq": len(self.journal), "event": "parent_resumed", "intent_id": it.intent_id, "filled_qty": filled_qty, "ts": now})
        if filled_qty > 0:
            self._move(it, IntentState.WORKING, now, "resumed after a restart")      # its increments had been sent before the restart (accepted -> working, as on the first increment)
            self.note_filled(it, float(filled_qty), now)
        return it

    def leg_venue_rooms(self, legs: list[tuple[str, str, float]], own_parent: str = "") -> list[float] | None:
        """Owner 5 Dec ("Fix only, no rerun", the cut (i) slice clip; and B, "cap the hold at each venue's room"): the ONE venue-room computation. Each leg's room under the venue cap, in parent units:
        `legs` = (venue, side, ratio); a buy leg's room is cap - (base + buy reservations), a sell leg's cap + (base - sell reservations), each / its ratio. The per-leg loop 71cd0c1 removed from
        _open_parent, moved here as it was. The parent's own hold (D11) is set aside, as for every check of its own increment. The slice clip takes the min; the hold takes each leg's own.
        None = no limits or positions wired (nothing to clip)."""
        if self._limits_fn is None or self._base_fn is None or not legs:
            return None
        with self._own_hold_aside(own_parent):
            lim, base = self._limits_fn(), self._base_fn()
            buys, sells = self.reservations.totals()
            rooms = []
            for v, sd, ratio in legs:
                room = lim.venue_cap - (base.get(v, 0.0) + buys.get(v, 0.0)) if sd == "buy" else lim.venue_cap + (base.get(v, 0.0) - sells.get(v, 0.0))
                rooms.append(max(0.0, room) / ratio)
        return rooms

    def parent_status(self, parent_id: str) -> dict:
        """What the OMS and the desk see of a parent: its state and fills (owner 5 Dec part 1); the increments are the layer's."""
        p = self.intents[parent_id]
        return {"parent_id": parent_id, "purpose": p.purpose, "state": p.state.value, "target": p.qty, "filled": p.filled_qty, "working": self._parent_working(parent_id),
                "remaining": max(0.0, p.qty - p.filled_qty), "expiry": p.deadline_ts,
                **({"hold_legs": self._parent_hold_view[parent_id]} if parent_id in self._parent_hold_view else {})}      # owner 5 Dec B: the capped hold per leg (a parent with a hold only)

    def _move(self, it: ExecutionIntent, to: IntentState, now: float | None, why: str) -> None:
        if it.state == to:
            return
        frm = it.state
        it.move(to)
        if self.journal.room():
            self.journal.append({"seq": len(self.journal), "event": "state", "intent_id": it.intent_id, "from": frm.value,
                                 "to": to.value, "why": why, "ts": now})

    def retarget(self, intent: ExecutionIntent, worst_price: float | None, *, qty: float, reason: str,
                 touch: float | None = None, max_walk_bps: float | None = None) -> None:
        """A retry or a repeated unwind attempt re-prices the cap from the then-current book (cap rule `touch_slack`, and the
        unwind band): the cap moves with the touch, never past what the cap rule allows (4h.3). A fixed cap (phase 1:
        conditional break-even) refuses retargeting. The retry covers the unfilled remainder only.
        Owner 5 Dec part 1: on a PARENT order it is the amend in place: the new target qty (not below what is filled) and price cap, same parent id (a market-making quote is one standing parent)."""
        if intent.is_parent:
            if qty < intent.filled_qty - 1e-9 or intent.terminal:
                raise IntentError(f"parent {intent.intent_id}: amend to {qty} below its filled {intent.filled_qty} or after it ended")
            old, old_q = intent.worst_price, intent.qty
            intent.worst_price, intent.qty = worst_price, qty
            self.counts["parent_amends"] += 1
            if self.journal.room():
                self.journal.append({"seq": len(self.journal), "event": "retarget", "intent_id": intent.intent_id, "from": old, "to": worst_price, "qty_from": old_q, "qty_to": qty, "reason": reason})
            return
        cap_rule = self.cfg.hedge.get("cap", "touch_slack")
        if intent.role == Role.HEDGE and cap_rule not in ("touch_slack", "size_aware"):      # size_aware re-prices from the then-current book at every attempt, like touch_slack
            raise IntentError(f"hedge intent {intent.intent_id}: cap rule {self.cfg.hedge.get('cap')!r} is fixed for the intent")
        remaining = intent.qty - intent.filled_qty
        if qty > intent.qty + 1e-9:
            raise IntentError(f"retry qty {qty} exceeds intent qty {intent.qty}")
        if qty > remaining + 1e-9:
            self.counts["retry_exceeds_remaining"] += 1
            if self.cfg.one_hedge_child == "enforce" and intent.role == Role.HEDGE:
                raise IntentError(f"retry qty {qty} exceeds the unfilled remainder {remaining} of {intent.intent_id}")
        if worst_price is None and self.cfg.price_cap_required and intent.role not in (Role.UNWIND, Role.FLATTEN):
            raise IntentError(f"intent {intent.intent_id}: retarget without a worst_price")
        if (intent.role == Role.HEDGE and cap_rule == "touch_slack" and touch is not None and max_walk_bps is not None and worst_price is not None):      # a size_aware cap may span levels: the touch_slack bound is not its rule
            rule = self.touch_slack_cap(intent.side, touch, max_walk_bps)
            tol = abs(rule) * 1e-12
            if (intent.side == "buy" and worst_price > rule + tol) or (intent.side == "sell" and worst_price < rule - tol):
                raise IntentError(f"intent {intent.intent_id}: retargeted cap {worst_price} is looser than the touch_slack rule {rule}")
        old = intent.worst_price
        intent.worst_price = worst_price
        self.counts["retargets"] += 1
        if self.journal.room():
            self.journal.append({"seq": len(self.journal), "event": "retarget", "intent_id": intent.intent_id, "from": old,
                                 "to": worst_price, "reason": reason})

    def touch_slack_cap(self, side: str, touch: float, max_walk_bps: float) -> float:
        """Cap rule `touch_slack`: the hedge-venue touch moved against us by max(max_walk_bps, slack_bps_floor) bps."""
        return touch_slack_price(side, touch, touch_slack_bps(max_walk_bps, self.cfg.hedge.get("slack_bps_floor", 5.0)))

    def tactic_name(self, intent: ExecutionIntent, leg) -> str:
        if intent.role == Role.HEDGE:
            return self.cfg.hedge.get("tactic", "IOC_CAPPED")
        if intent.role in (Role.UNWIND, Role.FLATTEN):
            return self.cfg.unwind.get("tactic", "MARKET_BANDED")
        if leg.is_taker:                                       # taker_taker legs
            return "IOC_CAPPED"
        return "PASSIVE"

    def passive_price(self, side: str, best_bid: float, best_ask: float, tick: float, edge_price: float) -> float | None:
        """The resting price for the configured placement, or None when the strategy's own price is to be sent unchanged (`deep`)."""
        tac = self._tactics.get("PASSIVE")
        if tac is None:
            tac = self._tactics["PASSIVE"] = get_tactic("PASSIVE", self.cfg)
        return tac.price(side, best_bid, best_ask, tick, edge_price) if tac.reprices else None

    def hedge_blocked(self, intent: ExecutionIntent) -> bool:
        """True while the intent has a live child (a ghost, or one in flight): the contract allows no second one (4h.4)."""
        return intent.role == Role.HEDGE and self.cfg.one_hedge_child != "off" and bool(self._live.get(intent.intent_id))

    def ghost_children(self, intent: ExecutionIntent) -> list[int]:
        return sorted(self._live.get(intent.intent_id, set()) & self._ghost)

    def ghost_release_ts(self, intent: ExecutionIntent) -> float | None:
        ts = [self._ghost_release[o] for o in self.ghost_children(intent) if o in self._ghost_release]
        return max(ts) if ts else None

    def check(self, intent: ExecutionIntent, leg) -> str:
        """Run the tactic's and the layer's pre-send checks for one child. Raises IntentError; returns the tactic name."""
        name = self.tactic_name(intent, leg)
        tac = self._tactics.get(name)
        if tac is None:
            tac = self._tactics[name] = get_tactic(name, self.cfg)
        tac.check_child(intent, leg)
        if intent.terminal:
            raise IntentError(f"intent {intent.intent_id} is {intent.state.value}: no further child")
        if intent.role == Role.HEDGE and self.cfg.one_hedge_child != "off":
            live = self._live.get(intent.intent_id) or set()
            if live:
                self.counts["one_hedge_child_violations"] += 1
                rec = {"intent_id": intent.intent_id, "live_children": sorted(live), "ghost": sorted(live & self._ghost)}
                if len(self.violations) < 50:
                    self.violations.append(rec)
                _log_violation(rec, self.cfg.one_hedge_child)
                if self.cfg.one_hedge_child == "enforce":
                    raise IntentError(f"hedge intent {intent.intent_id} already has a live child {sorted(live)}")
        return name

    # ── children ─────────────────────────────────────────────────────────────
    def child_sent(self, intent: ExecutionIntent, order_id: int, origin_id: int, tactic: str, now: float) -> None:
        """Called by the engine's sender once the order exists. The intent was journaled in open_intent, i.e. before this call."""
        intent.children.append(order_id)
        self._child_intent[order_id] = intent.intent_id
        self._child_cap[order_id] = intent.worst_price
        if intent.state in (IntentState.ACCEPTED, IntentState.UNKNOWN):
            self._move(intent, IntentState.WORKING, now, "first child sent" if intent.state == IntentState.ACCEPTED else "child sent")
        self.intent_of_origin[(origin_id or order_id, intent.role)] = intent.intent_id
        self.counts["children"] += 1
        self.counts["children_" + tactic] += 1
        if self.journal.room():
            rec = {"seq": len(self.journal), "event": "child", "intent_id": intent.intent_id, "order_id": order_id, "tactic": tactic, "ts": now}
            ev = self._evidence(intent.venues, intent.side, now, intent.qty)
            if ev is not None:
                rec.update(ev)
            self.journal.append(rec)
        if intent.role == Role.HEDGE:
            live = self._live[intent.intent_id]
            live.add(order_id)
            self.counts["max_live_hedge_children"] = max(self.counts["max_live_hedge_children"], len(live))

    def child_closed(self, order_id: int) -> None:
        iid = self._child_intent.get(order_id)
        if iid is not None and iid in self._live:
            self._live[iid].discard(order_id)
            was_ghost = order_id in self._ghost
            self._ghost.discard(order_id)
            self._ghost_release.pop(order_id, None)
            it = self.intents[iid]
            if was_ghost and it.state == IntentState.UNKNOWN and not (self._live[iid] & self._ghost):
                self._move(it, IntentState.PARTIALLY_DONE if it.filled_qty > 1e-9 else IntentState.WORKING, None, "ghost resolved")
                self.counts["ghosts_resolved"] += 1

    def child_ghosted(self, order_id: int, release_ts: float | None = None) -> None:
        """The strategy gave the order up but a copy is still delivered at reconnect: it is live at the venue until it executes.
        The intent is `unknown` until the copy is resolved (4h.1)."""
        iid = self._child_intent.get(order_id)
        if iid is not None and iid in self._live:
            self._live[iid].add(order_id)
            self._ghost.add(order_id)
            if release_ts is not None:
                self._ghost_release[order_id] = release_ts
            self.counts["ghost_children"] += 1
            it = self.intents[iid]
            if not it.terminal:
                self._move(it, IntentState.UNKNOWN, release_ts, "child given up but still live at the venue")

    def bind_origin(self, origin_id: int, role: str, intent: ExecutionIntent) -> None:
        """A chain whose first attempt was never sent (the cap was unreachable) still belongs to its intent when it is retried."""
        self.intent_of_origin[(origin_id, role)] = intent.intent_id

    def intent_for(self, origin_id: int, role: str) -> ExecutionIntent | None:
        iid = self.intent_of_origin.get((origin_id, role))
        return self.intents.get(iid) if iid else None

    # ── fills, settlement, reservations ──────────────────────────────────────
    def note_filled(self, intent: ExecutionIntent | None, qty: float, now: float | None = None) -> None:
        if intent is None:
            return
        if intent.terminal or intent.filled_qty + qty > intent.qty + 1e-9:
            # a fill the intent has no room for: reported (a ghost over-hedge, a late fill after the intent closed); never a transition
            self.counts["overfills"] += 1
            self.counts["overfill_qty"] += max(0.0, min(qty, intent.filled_qty + qty - intent.qty))
        intent.filled_qty += qty
        if now is not None:
            self._last_now = now
        if intent.parent_order and intent.parent_order in self.intents:     # owner 5 Dec part 1: an increment's fill is the parent's fill
            self.note_filled(self.intents[intent.parent_order], qty, now)
        if self.reservations.candidates_of(intent.intent_id):            # Phase 3 D1: the first fill decides: the chosen venue is checked again NOW, keeps its reservation, the others are released
            chosen = intent.venues[0]
            why = self.reservations.revalidate_candidate(intent.intent_id, chosen, self._limits_fn(), self._base_fn()) if self._limits_fn is not None else "not_evaluated"
            self.counts["candidate_revalidation_" + ("passed" if not why else "breached")] += 1
            if chosen in self.reservations.candidates_of(intent.intent_id):
                self.counts["candidate_qty_released"] += self.reservations.keep_candidate(intent.intent_id, chosen)
        self.reservations.consume(intent.intent_id, qty)
        if intent.terminal:
            return
        to = IntentState.DONE if intent.filled_qty >= intent.qty - 1e-9 else IntentState.PARTIALLY_DONE
        if intent.state == IntentState.ESCALATED and to == IntentState.PARTIALLY_DONE:
            return                                                  # stays escalated until it settles
        self._move(intent, to, now, "fill")
        if to == IntentState.DONE:
            self.reservations.release(intent.intent_id)
        if self.parent_holds:                                             # D11: the hold follows the parent's fills; B: any fill moves a venue room, so every parent hold is re-set
            self._parent_holds_sync_all()

    def escalate(self, intent: ExecutionIntent | None, now: float, why: str) -> None:
        if intent is not None and not intent.terminal and intent.state != IntentState.ESCALATED:
            if intent.state == IntentState.ACCEPTED and not self._live.get(intent.intent_id):
                # The intent never reached `working`: nothing was sent (a hedge refused by an instrument rule such as a minimum notional before any order existed), so there is nothing to escalate. It fails
                # as not sent; the unwind that follows is its own intent. (Found by the 25 SOL sweep run: the illegal accepted -> escalated move ended the whole session.)
                self.settle(intent, now, "refused before send: " + why)
                return
            self._move(intent, IntentState.ESCALATED, now, why)

    def settle(self, intent: ExecutionIntent | None, now: float | None, why: str = "") -> None:
        """The only way to a terminal state besides a full fill: done if the filled quantity covers the intent, else failed.
        A no-op while a child is live — then the intent is `unknown` and is settled when the child is resolved."""
        if intent is None or intent.terminal:
            return
        if self._live.get(intent.intent_id):
            if intent.state != IntentState.UNKNOWN:
                self._move(intent, IntentState.UNKNOWN, now, why or "settle with a live child")
            return
        done = intent.filled_qty >= intent.qty - 1e-9
        if intent.state == IntentState.ACCEPTED and done:
            self._move(intent, IntentState.WORKING, now, "settle")
        self._move(intent, IntentState.DONE if done else IntentState.FAILED, now, why or "settled")
        self.reservations.release(intent.intent_id)
        if self.parent_holds:                                             # D11: an increment closed (the hold grows back) or the parent ended (released); B: every parent hold is re-set
            self._parent_holds_sync_all()
        if self.reservations.candidates_of(intent.intent_id):
            self.counts["candidate_releases_unfilled"] += 1
            self.reservations.release_candidates(intent.intent_id)            # Phase 3 D1: no fill, no route taken: every candidate is released

    def settle_signal(self, signal_id: int, now: float | None, why: str = "signal resolved") -> None:
        for iid in self._by_signal.get(signal_id, ()):
            self.settle(self.intents[iid], now, why)

    def finalize(self, now: float | None) -> None:
        """End of data: whatever is not settled is settled or stays unknown; reservations of terminal intents must be gone."""
        for it in list(self.intents.values()):
            self.settle(it, now, "end of data")
        self.counts["reservations_open_at_end"] = len(self.reservations.held)

    def leaked_reservations(self) -> list[str]:
        # D4: a split-hedge hold is keyed "<intent id>:split_hedge@<venue>", not by an intent id; it ends with its PLAN (IntentObserver.plan_closed), not with the intent, so a plan still open at
        # the end of data keeps it held: counted in reservations_open and split_hedge_holds_open, never a leak (and never a KeyError; client proof 5a iii found it on the first split replay)
        return [iid for iid in self.reservations.held if iid in self.intents and self.intents[iid].terminal]

    def note_fill(self, rec: dict) -> None:
        """Journal one booked fill (record-only: nothing the engine does depends on it)."""
        if len(self.fills) < FILLS_MAX:
            rec["seq"] = len(self.fills)
            rec["cap"] = self._child_cap.get(rec.get("child_id")) if rec.get("intent_id") and rec.get("child_id") else None
            self.fills.append(rec)
        else:
            self.counts["fills_truncated"] += 1

    def note_instant(self, *, role: str, side: str, qty: float, venue: str, now: float, signal_id: int, reason: str) -> None:
        """A latency-free flatten that bypasses the sender (legacy oracle _unwind): journaled, not routed."""
        self.counts["instant_flattens"] += 1
        if self.journal.room():
            self.journal.append({"seq": len(self.journal), "event": "instant", "role": role, "side": side, "qty": qty, "venue": venue,
                                 "ts": now, "signal_id": signal_id, "reason": reason, "tactic": "MARKET_BANDED"})

    # ── report ───────────────────────────────────────────────────────────────
    def report(self) -> dict:
        by_state = Counter(i.state.value for i in self.intents.values())
        return {"config": self.cfg.as_dict(), "config_sha256": self.cfg.sha256(), "intents": len(self.intents),
                "intents_by_state": dict(by_state), "counts": dict(self.counts), "journal_entries": len(self.journal), **({"journal_truncated": True, "journal_records_dropped": self.journal.truncated} if self.journal.truncated else {}),
                "fills_journaled": len(self.fills),
                "one_hedge_child_mode": self.cfg.one_hedge_child, "risk_reservation_mode": self.cfg.risk_reservation,
                "violations": list(self.violations), "risk_refusals": list(self.refusals),
                "reservations_open": len(self.reservations.held), "reservations_released": self.reservations.released, **({"split_hedge_holds_open": len(self.split_holds)} if self.split_holds else {}),
                "reservations_leaked": self.leaked_reservations(),
                **({"parents": [self.parent_status(i.intent_id) for i in self.intents.values() if i.is_parent]} if any(i.is_parent for i in self.intents.values()) else {}),
                **({"routing": {"mode": "shadow", "label": "observe-only: the fixed route trades; best is COUNTERFACTUAL", "route_records": len(self.route_records),
                                "route_chain_head": self._route_prev, "best_differs_from_fixed": self.route_best_differs, "route_record_errors": self.route_record_errors,
                                "route_records_dropped": self.route_records_dropped, "truncated": self.route_records_dropped > 0, "record_file": "session_route_decisions.jsonl",
                                **({"first_error": self.route_record_first_error} if self.route_record_first_error else {})}} if self.cfg.routing_mode == "shadow" else {})}


class RouteDecision(NamedTuple):
    venue: str
    reason: str                                 # FIXED_REST | FIXED_HEDGE | OWN_VENUE | NO_ROUTING_RULE


class IntentObserver:
    """E0 steps (a) to (d): the session runtime's orders, journaled as intents next to the OMS plan, AND the layer's gates on them.
    Not observation only (corrected 6 Dec, EMS and SOR review): `oms.execute` reads four answers back.

    Read back by the OMS:
    - `admit` (gate 1 of 2, before the OMS reserves anything): the layer's base ceiling (`ExecutionLayer._risk_gate` on
      `ems/risk.ReservationBook`). It refuses the package in `enforce` and only counts in `count`. A replay or paper session of a
      profile that carries the 13 Nov limits (v1_9 and later, `session_replay.profile_safety_default`) runs the profile's own
      `execution.risk_reservation`: `enforce` in v1_20. With a parent order open (v1_22 `sor.parent`), the parent rules refuse
      whatever the mode.
    - `plan_opened` (gate 2, after the OMS reserved): opens the intents; a refusal here makes the OMS roll the plan back.
    - `route_venue` (step d): the layer's venue for each child. Under the session's `layer_route_mode` `count` (the default; no
      profile key sets it) a different venue is only counted and the order keeps its own venue; `enforce` rejects the order. A hedge
      off the route map (`execution.routing.hedge_venue_of`) is refused in either mode.
    - `pairing`: read once, so that a market-making quote is admitted only under pairing none.
    Only recorded: hedge chains and their children, unwinds, amends, order changes and fills. The layer's `check` violations and
    over-fills are counted, and a rule refusal (IntentError) is counted and kept in `errors`, never raised into the engine; so
    `execution.one_hedge_child: enforce` counts here, and the guard against a second live hedge child is the OMS chain state machine.
    Hedges, unwinds and split-hedge pieces never pass `admit` or `plan_opened` (the risk-reducing path).
    One OMS parent plan = the primary intent of each of its children; one hedge chain = one HEDGE intent; one unwind child = one UNWIND intent.
    Until step (b) the hedge cap is read from the child itself, so the layer's price-cap check cannot fail on the hedge;
    `cap_looser_than_opportunity_price` counts the hedge children whose limit is beyond the opportunity's price (the touch_slack rule moves the cap)."""

    def __init__(self, layer: "ExecutionLayer") -> None:
        self.layer = layer
        self.estimate_fn = None                            # W7 7.D: plan -> the signal's pre-trade estimate (set by the strategy shim when the profile asks); None: no intent record gains the key
        self.errors: list[dict] = []
        self.error_counts: Counter = Counter()
        self.counts: Counter = Counter()
        self._signal: dict[str, int] = {}
        self._by_order: dict[str, ExecutionIntent] = {}
        self._by_chain: dict[str, ExecutionIntent] = {}
        self._spec_price: dict[str, float] = {}
        self._first_child: dict[str, str] = {}
        self._filled: dict[str, float] = {}
        self._closed: set[str] = set()
        self._admitted: set[str] = set()                # plans whose layer gate ran in admit()
        self.one_leg_parents: set[str] = set()          # 11 Dec (sor.parent.one_leg): parent ids that are one-leg; their increments are one-leg children only (and a one-leg child joins only them)
        self.parent_mode = False                        # SOR AND DESK ORDER (owner 5 Dec) part 2: True = every package must be an increment of the open parent (none open yet: refused)
        self.parent_order = ""                          # SOR AND DESK ORDER (owner 5 Dec) part 2: the open parent order this session works ("" = none, every session today)
        self.child_caps: dict[str, float] = {}          # owner 5 Dec part 2/4: caps on one increment (base) the session keeps current (margin_room at the 50% plan); empty = none
        self.plan_parent: dict[str, str] = {}           # plan parent_id -> parent order (the OMS's parent_of_plan, shared by the session)
        self.schedule: list[tuple[float, float]] = []   # owner 5 Dec part 7 fix: an algo parent's schedule [(offset_s, qty)] from its start (empty = no pacing: the part 2 path)
        self.schedule_t0: float = 0.0                   # the schedule's start (s)
        self.adaptive_due: float | None = None          # S1 enforce (8 Dec fix, found in S3): what the adaptive path has asked for so far (base); set = the ahead check reads it, not the fixed schedule
        self.live_cap: dict | None = None               # vwap (Ariel 7.2): {"share": 0.05, "bucket_s", "bucket", "volume", "sent"}: per bucket, sends stay under share x the bucket's LIVE prints

    def pairing(self) -> str:
        """The layer's execution.pairing: the OMS reads it once, to admit a market-making quote only under pairing none (execute_quote)."""
        return self.layer.cfg.pairing

    def _guard(self, what: str, fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except IntentError as exc:
            self.error_counts[what] += 1
            if len(self.errors) < 50:
                self.errors.append({"call": what, "why": str(exc)})
            return None

    @staticmethod
    def _px(v) -> float | None:
        return None if v is None else float(v)

    def _child(self, intent: ExecutionIntent, order, now: float, passive: bool) -> None:
        leg = SimpleNamespace(venue=order.venue, side=order.side.value.lower(), qty=float(order.quantity), limit_price=self._px(order.limit_price), is_taker=not passive)
        name = self._guard("check", self.layer.check, intent, leg)
        if name is None:
            name = "PASSIVE" if passive else ("MARKET_BANDED" if intent.role in (Role.UNWIND, Role.FLATTEN) else "IOC_CAPPED")
        self._by_order[order.order_id] = intent
        order.intent_id = intent.intent_id                          # E0 step (e): every order carries its intent id, journaled before this first child (open_intent writes the intent record first)
        origin = self._first_child.setdefault(intent.intent_id, order.order_id)
        self.layer.child_sent(intent, order.order_id, origin, name, now)

    def admit(self, plan, now: float) -> str | None:
        """E0 step (c), gate 1 of 2, BEFORE the OMS reserves anything: the layer's base-ceiling check for the package's legs. Returns the refusal reason in `enforce` (the OMS then rejects the plan with
        nothing reserved and nothing written), None otherwise (`count` only counts what would have been refused). Pure: it writes nothing but the layer's counters.
        Owner 5 Dec part 2: with a parent order open, a package is one increment of it: refused (whatever the gate mode) when its resting leg is on the other side, larger than what is left of the
        parent, or after the parent's expiry."""
        if self.parent_mode:
            why = self._parent_refusal(plan, now)
            if why:
                self.counts["parent_" + why.split(":")[0].lower()] += 1
                return why
            if self.live_cap is not None:                                 # the increment is admitted: it counts against its bucket's live-volume cap
                rest = next((c for c in plan.children if c.post_only), None) or (plan.children[0] if plan.children else None)
                self.live_cap["sent"] += float(rest.quantity) if rest is not None else 0.0
        if self.layer.cfg.risk_reservation == "off":
            return None
        sid = self._signal.setdefault(plan.parent_id, len(self._signal) + 1)
        legs = [(c.venue, c.side.value.lower(), float(c.quantity)) for c in plan.children]
        p = self.layer.intents.get(self.parent_order) if self.parent_mode and self.parent_order else None
        reducing = bool(self.layer._parent_hold_legs) and (any(getattr(c, "reduce_only", False) for c in plan.children)        # D11 (owner 5 Dec): a closing package (reduce-only legs) or an
                                                           or (p is not None and purpose_reduces_risk(p.purpose, False)))   # increment of a hedge / exit / residual parent: no parent's hold blocks it
        try:
            self.layer._risk_gate(legs, sid, own_parent=self.parent_order if self.parent_mode else "", reducing=reducing)
        except RiskRefused as exc:
            return str(exc)
        self._admitted.add(plan.parent_id)
        return None

    def _parent_refusal(self, plan, now: float) -> str:
        if not self.parent_order:
            return "PARENT_NOT_OPEN: no parent order is open (waiting for its start, or declined, or expired)"
        p = self.layer.intents[self.parent_order]
        rest = next((c for c in plan.children if c.post_only), None) or (plan.children[0] if plan.children else None)
        if rest is None:
            return ""
        if p.terminal:
            return "PARENT_DONE: the parent order has ended"
        if p.deadline_ts is not None and now > p.deadline_ts:
            return f"PARENT_EXPIRED: at {p.deadline_ts}"
        if rest.side.value.lower() != p.side:
            return "PARENT_OTHER_DIRECTION: the resting leg is on the other side of the parent"
        if self.one_leg_parents:                                          # 11 Dec: a hedged package (a strategy's) would be hedged anyway: never an increment of a one-leg parent, and the reverse
            one_leg_form = len(plan.children) == 1 and plan.opportunity.buy_venue == plan.opportunity.sell_venue
            if one_leg_form != (self.parent_order in self.one_leg_parents):
                return ("PARENT_ONE_LEG: a hedged package is not an increment of a one-leg parent" if one_leg_form is False
                        else "PARENT_ONE_LEG: a one-leg child is an increment of a one-leg parent only")
        caps = {**self.child_caps, **({"child_ceiling": p.child_ceiling} if p.child_ceiling else {})}
        for name, cap in sorted(caps.items()):
            if float(rest.quantity) > cap + 1e-9:
                return f"PARENT_CHILD_CAP: increment {float(rest.quantity):g} > {name} {cap:g}"
        left = p.qty - p.filled_qty - self.layer._parent_working(p.intent_id)
        if float(rest.quantity) > left + 1e-9:
            return f"PARENT_REMAINING: increment {float(rest.quantity):g} > {left:g} left"
        if self.adaptive_due is not None:                                 # S1 enforce (8 Dec fix): the adaptive path IS the schedule. Before, its children were checked against the fixed
            if p.filled_qty >= self.adaptive_due - 1e-9:                  # schedule and refused as ahead on 75-95% of the S3 slices (the controller never acted). Ahead = filled reaches what
                return f"PARENT_AHEAD_OF_ADAPTIVE_PATH: filled {p.filled_qty:g}, asked {self.adaptive_due:g}"     # the path asked for (any increment, the strategy's too)
        elif self.schedule:                                               # owner 5 Dec part 7 fix (Ariel 7.1): ahead of the schedule = pause (every increment, the strategy's too)
            u = schedule_urgency(self.schedule, now - self.schedule_t0, p.filled_qty)
            if u == "ahead":
                return f"PARENT_AHEAD_OF_SCHEDULE: filled {p.filled_qty:g} at {now - self.schedule_t0:.0f} s"
        if self.live_cap is not None:                                     # Ariel 7.2: the bucket's sends stay under share x its live prints; the child caps above still apply (the smaller wins)
            lc = self.live_cap
            room = lc["share"] * lc["volume"] - lc["sent"]
            if float(rest.quantity) > room + 1e-9:
                return f"PARENT_LIVE_VOLUME_CAP: increment {float(rest.quantity):g} > {max(0.0, room):g} room ({lc['share']:g} of {lc['volume']:g} printed in the bucket, {lc['sent']:g} sent)"
        return ""

    def route_venue(self, plan, order, passive: bool, now: float) -> str:
        """E0 step (d): the venue the layer decides for this order (the OMS builds the router's instruction from it, and the router may not send anywhere else)."""
        it = self._by_order.get(order.order_id)
        role = it.role if it is not None else (order.order_role or Role.PRIMARY)
        role = {"PRIMARY": Role.PRIMARY, "HEDGE": Role.HEDGE, "UNWIND": Role.UNWIND, "FLATTEN": Role.FLATTEN}.get(str(role).upper(), role)
        if self.layer._routing_map and role == Role.HEDGE:                 # K3B phase 2 step 5 (owner 2 Dec): a hedge on another venue than its maker venue's mapped one is refused, with an alarm
            rest = next((c for c in plan.children if c.order_role == "PRIMARY"), None)
            want = self.layer._routing_map.get(rest.venue if rest is not None else "")
            if order.venue != want and self.layer.route_map_waived:          # coordinator 4 Dec: dynamic_role / split in a TEST-lifecycle profile: the map is the fallback pair only; counted, not refused
                self.layer.counts["route_hedge_mismatch_waived"] += 1
            elif order.venue != want:
                self.layer.counts["route_hedge_mismatch"] += 1
                if self.layer.journal.room():
                    self.layer.journal.append({"seq": len(self.layer.journal), "event": "route_hedge_mismatch", "order_id": order.order_id, "order_venue": order.venue, "mapped": want, "ts": now})
                return f"REFUSED:ROUTE_HEDGE_MISMATCH:{want or ''}"
        decision = self.layer.decide_route(role=role, passive=passive, order_venue=order.venue)
        if self.layer.cfg.routing_mode in ("dynamic_role", "split") and role == Role.HEDGE:      # Phase 3 D2 (and D4 split): the per-order checks of every hedge child; a failure is a refusal (enforce: the OMS rejects it)
            from .venue_selector import hedge_order_problems
            rest = next((c for c in plan.children if c.order_role == "PRIMARY"), None)
            problems = hedge_order_problems(rest_venue=rest.venue if rest is not None else "", rest_instrument=rest.instrument_id if rest is not None else "", hedge_venue=order.venue,
                                            hedge_instrument=order.instrument_id, order_type=order.order_type, time_in_force=order.time_in_force, limit_price=order.limit_price)
            if problems:
                self.layer.counts["hedge_order_refused"] += 1
                if self.layer.journal.room():
                    self.layer.journal.append({"seq": len(self.layer.journal), "event": "hedge_order_refused", "order_id": order.order_id, "problems": problems, "ts": now})
                return "REFUSED:" + ",".join(problems)
        # Phase 3 B4: the shadow route record of this decision (observe-only; nothing when routing.mode is fixed). Its time is the dispatch time the OMS passes, in seconds, as ns (rounded).
        shadow_fixed = None
        if self.layer._routing_map and self.layer.cfg.routing_mode == "shadow":        # three or more venues (client proof step 3, 3 Dec): this decision's pair from the map
            rest_venue = order.venue if role == Role.PRIMARY else next((c.venue for c in plan.children if c.order_role == "PRIMARY"), None)
            if rest_venue in self.layer._routing_map:
                shadow_fixed = (rest_venue, self.layer._routing_map[rest_venue])
        self.layer._shadow_route(role=role, passive=passive, side=order.side.value.lower(), qty=float(order.quantity), now_ns=int(round(now * 1e9)), order_id=order.order_id, decision=decision,
                                 **({"fixed": shadow_fixed} if shadow_fixed is not None else {}))
        if decision.venue != order.venue:
            self.layer.counts["route_decision_differs_from_order_venue"] += 1
        if decision.venue != order.venue and self.layer.journal.room():
            self.layer.journal.append({"seq": len(self.layer.journal), "event": "route_decision_differs", "order_id": order.order_id, "order_venue": order.venue, "decided": decision.venue, "reason": decision.reason, "ts": now})
        return decision.venue

    def route_rejected(self, plan, order, reason: str, now: float) -> None:
        """A route check failed at the router: the order goes back to the layer as a rejection. It is never sent to another venue (one eligible venue, no reroute)."""
        self.counts["route_rejected_back_to_layer"] += 1
        if self.layer.journal.room():
            self.layer.journal.append({"seq": len(self.layer.journal), "event": "route_rejected", "order_id": order.order_id, "venue": order.venue, "reason": reason, "ts": now})

    def plan_opened(self, plan, now: float) -> str | None:
        sid = self._signal.setdefault(plan.parent_id, len(self._signal) + 1)
        specs = [dict(side=c.side.value.lower(), qty=float(c.quantity), venues=(c.venue,), worst_price=self._px(c.limit_price),
                      reason="maker leg" if c.post_only else "taker leg") for c in plan.children]
        if self.layer.cfg.routing_mode == "dynamic_role":                 # Phase 3 D1: the resting leg reserves on BOTH venues of the package (a bid on the buy venue, an ask on the sell venue)
            for c, sp in zip(plan.children, specs):
                if c.post_only:
                    sp["candidates"] = {plan.opportunity.buy_venue: "buy", plan.opportunity.sell_venue: "sell"}
        if self.layer.cfg.routing_mode == "split":                         # D4: the hedge of the resting leg reserves on EVERY split venue (the maker's own contract excluded), at its full size (a closing quote too: over-reserving is safe)
            for c, sp in zip(plan.children, specs):
                if c.post_only:
                    hedge_side = "sell" if c.side.value.lower() == "buy" else "buy"
                    sp["split_hedge"] = {e["venue"]: hedge_side for e in self.layer.cfg.routing["split"]["hedge_venues"]
                                         if not (e["venue"] == c.venue and e["instrument"] == c.instrument_id)}
        if self.parent_order:                                               # owner 5 Dec part 2: the resting leg is an increment of the parent; its fills roll up into it
            for c, sp in zip(plan.children, specs):
                if c.post_only or len(plan.children) == 1:
                    sp["sor"] = {"parent_order": self.parent_order, "purpose": self.layer.intents[self.parent_order].purpose}
            self.plan_parent[plan.parent_id] = self.parent_order
        est = self.estimate_fn(plan) if self.estimate_fn is not None else None
        if est is not None:
            for c, sp in zip(plan.children, specs):
                if c.post_only:
                    sp["estimate"] = est                   # the maker leg's intent carries it; the hedge intent joins through parent_id
        try:
            intents = self.layer.open_primary_group(specs, now=now, signal_id=sid, gated=plan.parent_id in self._admitted)
        except RiskRefused as exc:                         # only when the layer's state moved between admit and here (cannot happen inside one OMS call): the OMS rolls the plan back
            self.counts["refused_after_reserve"] += 1
            return str(exc)
        except IntentError as exc:
            self.error_counts["open_primary"] += 1
            if len(self.errors) < 50:
                self.errors.append({"call": "open_primary", "why": str(exc)})
            intents = None
        for c, it in zip(plan.children, intents or []):
            self._child(it, c, now, passive=bool(c.post_only))
            self.counts["primary_children"] += 1
        return None

    def chain_opened(self, plan, chain_id: str, maker, spec: dict, qty, now: float, dust_included: float = 0.0) -> None:
        sid = self._signal.setdefault(plan.parent_id, len(self._signal) + 1)
        px = self._px(spec["limit_price"])
        if maker is None:                      # the hedge of the carried dust alone (owner 16 Nov): no maker, no parent intent; the dust was filled earlier
            it = self._guard("open_hedge", self.layer.open_intent, role=Role.HEDGE, side=spec["side"].value.lower(), qty=float(qty), venues=(spec["venue"],), worst_price=px, now=now,
                             signal_id=sid, parent=None, parent_filled_qty=float(qty), urgency="urgent", reason="hedge of carried dust", dust_included=dust_included, dust_only=True)
        else:
            extra = {"dust_included": dust_included} if dust_included else {}
            it = self._guard("open_hedge", self.layer.open_intent, role=Role.HEDGE, side=spec["side"].value.lower(), qty=float(qty), venues=(spec["venue"],),
                             worst_price=px, now=now, signal_id=sid, parent=self._by_order.get(maker.order_id),
                             parent_filled_qty=float(maker.filled_quantity) + dust_included, urgency="urgent", reason="hedge after maker fill", **extra)
        if it is not None:
            self._by_chain[chain_id] = it
            self._spec_price[it.intent_id] = px

    def hedge_child(self, chain_id: str, order, now: float) -> None:
        it = self._by_chain.get(chain_id)
        if it is None:
            return
        px, spec_px = self._px(order.limit_price), self._spec_price.get(it.intent_id)
        if it.children:
            self._guard("retarget", self.layer.retarget, it, px, qty=float(order.quantity), reason="retry reprice")
        else:
            it.worst_price = px                     # the first child's cap, as sent (see the class note)
        if spec_px is not None and px is not None and ((it.side == "buy" and px > spec_px) or (it.side == "sell" and px < spec_px)):
            self.counts["cap_looser_than_opportunity_price"] += 1
        self._child(it, order, now, passive=False)
        self.counts["hedge_children"] += 1

    def amend_child(self, plan, old, new, now: float) -> None:
        """An amend's replacement order belongs to the SAME intent as the order it replaces (owner 13 Nov): its fills are journaled and consume the intent's reservation, so the layer's fill total and the
        inventory-cap arithmetic count each fill once."""
        it = self._by_order.get(old.order_id)
        if it is not None:
            self._child(it, new, now, passive=bool(new.post_only))

    def resume_increment(self, parent_id: str, plan, order, now: float) -> ExecutionIntent:
        """2.4 fix 1 (sor.resume_after_restart): a parent order restored after a restart that may still be live at the venue becomes an increment of the resumed parent again: its rest counts as
        the parent's working quantity, and fills after the restart roll up into the parent (order_changed). What it had filled is already in the parent's done (resume_parent), so it is not
        booked again: the order's fill so far is this increment's start."""
        sid = self._signal.setdefault(plan.parent_id, len(self._signal) + 1)
        p = self.layer.intents[parent_id]
        it = self.layer._create(role=Role.PRIMARY, side=order.side.value.lower(), qty=float(order.quantity), venues=(order.venue,), worst_price=self._px(order.limit_price), now=now,
                                signal_id=sid, parent=None, parent_filled_qty=0.0, urgency="normal", deadline_ts=p.deadline_ts, reason="resumed after a restart", tactic_hint="",
                                sor={"parent_order": parent_id, "purpose": p.purpose})
        filled = float(order.filled_quantity)
        self._by_order[order.order_id] = it
        self._filled[order.order_id] = filled
        self._first_child.setdefault(it.intent_id, order.order_id)
        self.layer.child_sent(it, order.order_id, order.order_id, "PASSIVE", now)
        if filled > 1e-12:
            it.filled_qty = filled
            self.layer._move(it, IntentState.PARTIALLY_DONE, now, "filled before the restart")
        self.counts["increments_resumed"] += 1
        return it

    def unwind_child(self, plan, order, now: float) -> None:
        sid = self._signal.setdefault(plan.parent_id, len(self._signal) + 1)
        it = self._guard("open_unwind", self.layer.open_intent, role=Role.UNWIND, side=order.side.value.lower(), qty=float(order.quantity), venues=(order.venue,),
                         worst_price=self._px(order.limit_price), now=now, signal_id=sid, urgency="urgent", reason="unwind of a residual")
        if it is not None:
            self._child(it, order, now, passive=bool(order.post_only))
            self.counts["unwind_children"] += 1

    def chain_escalated(self, chain_id: str, now: float, why: str) -> None:
        it = self._by_chain.get(chain_id)
        if it is not None:
            self.layer.escalate(it, now, why)

    def order_changed(self, plan, order, terminal: bool, timed_out: bool, now: float) -> None:
        """After the OMS reducer applied an update: book the new fill quantity once, and tell the layer when the child is over."""
        it = self._by_order.get(order.order_id)
        if it is None:
            return
        done = float(order.filled_quantity)
        delta = done - self._filled.get(order.order_id, 0.0)
        if delta > 1e-12:
            self._filled[order.order_id] = done
            price = float(order.average_price) if order.average_price else None      # the cumulative average: exact when the first fill is the only one, else a close reference
            self.layer.note_filled(it, delta, now)
            self.layer.note_fill({"ts": now, "order_id": order.order_id, "child_id": order.order_id, "intent_id": it.intent_id, "role": it.role, "venue": order.venue,
                                  "side": it.side, "qty": delta, "cum_avg_price": price})
        if timed_out and order.order_id not in self._closed:
            self.layer.child_ghosted(order.order_id, now)
        elif terminal and order.order_id not in self._closed:
            self._closed.add(order.order_id)
            self.layer.child_closed(order.order_id)

    def plan_closed(self, plan, now: float) -> None:
        sid = self._signal.get(plan.parent_id)
        if sid is not None:
            self.layer.settle_signal(sid, now, "plan closed")
            for iid in self.layer._by_signal.get(sid, ()):                 # D4: the split-hedge reservation on every split venue ends with the plan
                key = self.layer.split_holds.pop(iid, None)
                if key is not None:
                    self.layer.counts["split_hedge_qty_released"] += self.layer.reservations.release_candidates(key)

    def finalize(self, now: float) -> None:
        self.layer.finalize(now)

    def orders_without_intent(self, plans) -> list[str]:
        """E0 step (e): orders that were sent (state beyond CREATED) without an intent id. Must be empty."""
        return [o.order_id for plan in plans for o in plan.children if not o.intent_id and o.state.value != "CREATED" and not getattr(o, "never_sent", False)]

    def report(self, plans=None) -> dict:
        if plans is not None:
            missing = self.orders_without_intent(plans)
            self.counts["orders_without_intent"] = len(missing)
        return {"layer": self.layer.report(), "observer_counts": dict(self.counts), "layer_rule_errors": dict(self.error_counts), "layer_rule_error_samples": list(self.errors),
                "observation_only": True}
