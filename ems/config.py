"""The profile's `execution:` block (canonical execution layer). Phase 0 values reproduce today's behaviour exactly."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

PAIRINGS = ("maker_taker", "maker_maker", "taker_taker", "none")      # "none" (owner 13 Nov, CR-MQ part 2): a market-making quote, one post-only child and no hedge leg; never an arb profile's pairing
ONE_HEDGE_CHILD = ("off", "count", "enforce")
RISK_RESERVATION = ("off", "count", "enforce")
TACTIC_CHOICES = ("off", "market_state")        # execution.tactic_choice: off = the profile's tactics as written (every arb profile); market_state = choose_tactic (tactics/base.py), not allowed with the arb pairing maker_taker
PLACEMENTS = ("touch", "improve", "deep")
# Phase 3 B4 (owner 21 Nov): execution.routing.mode. fixed (absent: today's assignment, the first maker venue rests, the other hedges) | shadow (the same orders, plus one route record per passive
# primary and hedge decision: eligibility and cost of every (rest, hedge) pair, the best one COUNTERFACTUAL; observe-only). split: D4, below. dynamic_role is Part D: refused at load
# (dynamic_role: owner decision 7, MAKER_MODEL_NOT_PERP_CALIBRATED until Part D).
ROUTING_MODES = ("fixed", "shadow", "dynamic_role", "split")
# D4 (owner 26 Nov "Yes, build D4"): split is accepted at load only with an explicit execution.routing.split block: hedge_venues [{venue, instrument}, ...] (at least two, no venue twice) and optionally
# correlation_groups {venue: group}. The session runtime's OMS runs it (OMS._hedge_split_*); every other runtime refuses it (a replay: session_replay; the old loop: the layer). Refused with a non-fast hedge
# schedule (9B): one switch at a time. The rest of the load checks (dust carry, close reservation, the cap rule, two usable venues for every resting venue) are where those settings are known
# (ems.layer.hedge_policy_fields, the OMS, the session start).
SPLIT_KEYS = ("hedge_venues", "correlation_groups", "walk_cost")      # walk_cost: SOR AND DESK ORDER (owner 5 Dec) part 2, absent/false = the touch order (today); true = the book walk at the child's size
RUNTIME_REFUSED_SPLIT = "execution.routing.mode split: only the session runtime's OMS runs a split hedge (D4); this runtime refuses it"
# Phase 3 D3 (owner 25 Nov: "GO" for dynamic_role, overriding decision 7): dynamic_role is accepted ONLY when the config also carries the maker model's label, so it can never be read without it. The resting
# venue of each package is the one the strategy priced (ArbConfig.maker_venues empty: the edge formula of each direction), checked by the B1 eligibility of that route, with candidate reservations on both
# venues (D1) and the fixed pair as the only fallback, and only when it is eligible now (D2). A replay refuses it (session_replay): no replay evidence of a dynamic route is produced.
DYNAMIC_ROLE_MAKER_MODEL_LABEL = "ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED"
ROUTING_REFUSED = {"dynamic_role": "MAKER_MODEL_NOT_PERP_CALIBRATED: dynamic_role replays are refused until the owner decides at Part D (owner decision 7, 21 Nov)"}
PRICE_RULES = ("conditional_edge", "naive_edge")   # execution.primary.price_rule: conditional_edge (every perp profile) is the edge the signal was gated on; naive_edge is legacy_v0's, kept for that reference only
# execution.hedge.cap: touch_slack = today's rule, re-taken from the touch on every attempt; conditional_edge_breakeven = the capped_ioc_dp
# policy's cap; breakeven_plus_buffer (phase 1-lite) = ONE fixed limit for the whole hedge chain: the price at which the trade nets zero after
# maker + taker fees, moved cap_buffer_bps against us; every retry re-sends that same limit (no chasing).
# the only tactics: PASSIVE (placement touch|improve|deep), IOC_CAPPED (hedge, taker_taker), MARKET_BANDED (breaker flatten, unwinds)
SECTION_TACTIC = {"primary": "PASSIVE", "hedge": "IOC_CAPPED", "unwind": "MARKET_BANDED"}
_RENAMED = {"PASSIVE_TOUCH": "PASSIVE with placement: touch", "PASSIVE_IMPROVE": "PASSIVE with placement: improve",
            "PASSIVE_DEEP": "PASSIVE with placement: deep"}

# Phase 3 Part 3 (owner decision 1, 21 Nov): the cap values a profile may name. `dynamic` is accepted and checked at load (it needs both budget blocks' max_slippage_bps and the shared residual clock), and
# the session runtime REFUSES to run it: NOT DONE, the dynamic quantile is not fitted (it needs A1 numbers from the production host); no value is invented.
CAP_RULES = ("touch_slack", "size_aware", "conditional_edge_breakeven", "breakeven_plus_buffer", "dynamic")
# Phase 3 Part 3 (owner decision 4): execution.hedge.schedule. fast (default, also when absent; today's behaviour) | capped_chunks | slices. Absent from as_dict while fast.
# 9B (owner 25 Nov, via the coordinator: "close these open cases"): the session runtime's OMS runs capped_chunks and slices (OMS._hedge_schedule_*), with the parameters below; every other runtime (the old
# backtester loop) still REFUSES a non-fast schedule. No profile sets one: OFF everywhere. The parameters are read only with a non-fast schedule and are absent from as_dict when not written.
HEDGE_SCHEDULES = ("fast", "capped_chunks", "slices")
SCHEDULE_KEYS = ("schedule_chunk_qty", "schedule_chunk_interval_s", "schedule_slices", "schedule_horizon_s", "schedule_kappa_h", "schedule_round_trip_s")
RUNTIME_REFUSED_CAP_NOT_PRICED = ("execution.hedge.cap dynamic: this runtime does not price the hedge from the fitted table (only the session runtime's OMS does, OMS._dynamic_cap); "
                                  "refused rather than run with another cap (the old backtester loop)")
RUNTIME_REFUSED_CAP = "execution.hedge.cap dynamic is NOT DONE: the dynamic quantile is not fitted (it needs A1 timing numbers from the production host); the session runtime refuses to run it"
RUNTIME_REFUSED_SCHEDULE = ("execution.hedge.schedule {}: only the session runtime's OMS runs a hedge schedule (9B), and only when its caller passes the breaker's net-exposure limit; "
                            "this runtime runs only fast")

_SECTION_KEYS = {
    "primary": {"tactic", "placement", "deep_ticks", "max_age_s", "reprice", "price_rule"},
    "hedge": {"tactic", "cap", "cap_buffer_bps", "deadline_s", "attempts", "urgency_phi", "flicker_model", "slack_bps_floor", "cap_basis", "max_slip_bps", "vol_k", "latency_s",
              "policy", "price_model", "flicker_set", "v0_bps", "max_attempts_cap", "min_p_at_cap", "policy_venues", "schedule", "dynamic_table", "depth_short_flag", "full_book_cost", "cost_estimate", "cost_table", "cost_table_max_age_days", "capital_rate_bps_per_day", "plan_choice", "plan", "ioc_policy", "adaptive_schedule", "adaptive_schedule_settings", *SCHEDULE_KEYS},   # depth_short_flag: coordinator queue item 2 (owner 3 Dec, B02-1; OFF)
    "maker_maker": set(),        # hedge.q, maker_maker.escalate_after_s, unwind.window_s and unwind.fallback were declared here and read by nothing; no profile sets them: removed (Phase C, 8 Nov)
    "unwind": {"tactic", "child", "band_bps"},
}


class ExecutionConfigError(ValueError):
    pass


def _validate_split(routing: dict, hedge: dict) -> None:
    """D4: the split block. Present only with mode split; hedge_venues at least two {venue, instrument} entries, no venue twice; correlation_groups names only listed venues."""
    mode = routing.get("mode", "fixed")
    if "split" in routing and mode != "split":
        raise ExecutionConfigError("execution.routing.split is read only with mode split")
    if mode != "split":
        return
    block = routing.get("split")
    if not isinstance(block, dict) or set(block) - set(SPLIT_KEYS) or "hedge_venues" not in block:
        raise ExecutionConfigError(f"execution.routing.mode split needs an explicit execution.routing.split block with hedge_venues (keys {SPLIT_KEYS})")
    if "walk_cost" in block and not isinstance(block["walk_cost"], bool):
        raise ExecutionConfigError("execution.routing.split.walk_cost must be true or false")
    hv = block["hedge_venues"]
    if not isinstance(hv, list) or len(hv) < 2 or not all(isinstance(e, dict) and {"venue", "instrument"} <= set(e) <= {"venue", "instrument", "max_notional"}
                                                          and all(isinstance(e[k], str) and e[k] for k in ("venue", "instrument")) for e in hv):
        raise ExecutionConfigError("execution.routing.split.hedge_venues must list at least two {venue, instrument} entries (a split that cannot split is the fixed route under another name)")
    for e in hv:                                                       # EMS 4 Dec step 11: optional, the venue's notional limit (USDT) for one hedge order; absent = no limit
        if "max_notional" in e and (isinstance(e["max_notional"], bool) or not isinstance(e["max_notional"], (int, float)) or not e["max_notional"] > 0):
            raise ExecutionConfigError(f"execution.routing.split.hedge_venues[{e['venue']}].max_notional must be a positive number of USDT, not {e['max_notional']!r}")
    names = [e["venue"] for e in hv]
    if len(set(names)) != len(names):
        raise ExecutionConfigError("execution.routing.split.hedge_venues names a venue twice (one contract per venue)")
    groups = block.get("correlation_groups", {})
    if not isinstance(groups, dict) or not all(isinstance(k, str) and k in names and isinstance(g, str) and g for k, g in groups.items()):
        raise ExecutionConfigError("execution.routing.split.correlation_groups must be {venue: group} over the listed hedge venues")
    if hedge.get("schedule", "fast") != "fast":
        raise ExecutionConfigError("execution.routing.mode split with a hedge schedule (9B) is not built: one switch at a time")
    if hedge.get("adaptive_schedule", "off") != "off":
        raise ExecutionConfigError("execution.routing.mode split with execution.hedge.adaptive_schedule is not built (11 Dec): one switch at a time")


def _validate_schedule(hedge: dict) -> None:
    """9B: the schedule parameters. Each must be a number in range; a non-fast schedule needs schedule_round_trip_s and its own parameters; a parameter without a non-fast schedule is refused (it would be read by nothing)."""
    mode = hedge.get("schedule", "fast")
    given = [k for k in SCHEDULE_KEYS if k in hedge]
    if mode == "fast":
        if given:
            raise ExecutionConfigError(f"execution.hedge.{given[0]} is read only with a non-fast schedule")
        return
    for k in given:
        v = hedge[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            raise ExecutionConfigError(f"execution.hedge.{k} must be a number >= 0")
    need = ["schedule_round_trip_s"] + (["schedule_chunk_qty"] if mode == "capped_chunks" else ["schedule_slices", "schedule_horizon_s"])
    missing = [k for k in need if k not in hedge]
    if missing:
        raise ExecutionConfigError(f"execution.hedge.schedule {mode} needs {', '.join(missing)}")
    if not hedge["schedule_round_trip_s"] > 0:
        raise ExecutionConfigError("execution.hedge.schedule_round_trip_s must be > 0")
    if mode == "capped_chunks" and not hedge["schedule_chunk_qty"] > 0:
        raise ExecutionConfigError("execution.hedge.schedule_chunk_qty must be > 0")
    if mode == "slices" and (not isinstance(hedge["schedule_slices"], int) or hedge["schedule_slices"] < 1):
        raise ExecutionConfigError("execution.hedge.schedule_slices must be a whole number >= 1")


# Optimal-execution order of 11 Dec (owner: "build the hedge-leg controller too"; the note's scope of 8 Dec names the switch execution.hedge.adaptive_schedule): off (default, absent in every
# profile) | shadow | enforce (TEST profiles only; the session refuses it elsewhere). The settings block is given with shadow or enforce, and only then. Hedge legs are outright risk (amendment a).
HEDGE_ADAPTIVE_MODES = ("off", "shadow", "enforce")
HEDGE_ADAPTIVE_REQUIRED = ("normal_horizon_s", "eta0", "sigma0", "dt_s", "round_trip_s", "label")
HEDGE_ADAPTIVE_OPTIONAL = ("risk_basis", "kappa_tau_max", "change_band", "delta", "eta_source", "depth_form", "fixed_inputs", "max_pieces",
                           "sigma0_basis", "eta0_basis")      # owner 12 Dec: the risk sigma0 measured; G8 (Block G, 11 Dec): the basis eta0 was measured on


def _validate_hedge_adaptive(hedge: dict) -> None:
    """11 Dec: execution.hedge.adaptive_schedule and adaptive_schedule_settings. Required: normal_horizon_s (T0), eta0, sigma0 (lambda = 3 eta0 / (sigma0^2 T0^2), as the parent controller), dt_s (the
    interval between two hedge decisions), round_trip_s (the last decision plus one round trip must fit inside the hedge deadline), label (who set them, when, from which days). Optional:
    risk_basis (outright only: a hedge leg's risk), kappa_tau_max > 0, 0 <= change_band < 1, 0 < delta <= 1, eta_source book | book_fit (book_fit with depth_form {b, delta, band_bps, qd_max,
    status OBSERVATIONAL, source}), fixed_inputs (true: sigma0 and eta0 in place of the measured ones), max_pieces (a whole number >= 1: the message budget of one hedge). Not with a hedge
    split (D4) or the plan chooser's enforce_scope plan: one switch at a time."""
    mode, st = hedge.get("adaptive_schedule", "off"), hedge.get("adaptive_schedule_settings")
    if mode not in HEDGE_ADAPTIVE_MODES:
        raise ExecutionConfigError(f"execution.hedge.adaptive_schedule must be one of {HEDGE_ADAPTIVE_MODES}, not {mode!r} (enforce: a TEST profile only)")
    if (mode != "off") != (st is not None):
        raise ExecutionConfigError("execution.hedge.adaptive_schedule_settings is given with adaptive_schedule shadow or enforce, and only then")
    if st is None:
        return
    fin = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
    pos = lambda v: fin(v) and float(v) > 0
    df = st.get("depth_form") if isinstance(st, dict) else None
    if (not isinstance(st, dict) or not set(HEDGE_ADAPTIVE_REQUIRED) <= set(st) <= set(HEDGE_ADAPTIVE_REQUIRED + HEDGE_ADAPTIVE_OPTIONAL)
            or not all(pos(st[k]) for k in ("normal_horizon_s", "eta0", "sigma0", "dt_s", "round_trip_s"))
            or not isinstance(st["label"], str) or not st["label"].strip() or st.get("risk_basis", "outright") != "outright"
            or ("kappa_tau_max" in st and not pos(st["kappa_tau_max"])) or not (fin(st.get("change_band", 0.0)) and 0.0 <= float(st.get("change_band", 0.0)) < 1.0)
            or not (pos(st.get("delta", 1.0)) and float(st.get("delta", 1.0)) <= 1.0) or st.get("eta_source", "book") not in ("book", "book_fit")
            or not isinstance(st.get("fixed_inputs", False), bool)
            or ("max_pieces" in st and (isinstance(st["max_pieces"], bool) or not isinstance(st["max_pieces"], int) or st["max_pieces"] < 1))
            or (st.get("eta_source", "book") == "book_fit") != (df is not None)
            or (df is not None and (not isinstance(df, dict) or set(df) != {"b", "delta", "band_bps", "qd_max", "status", "source"} or not all(pos(df[k]) for k in ("b", "delta", "band_bps", "qd_max"))
                                    or float(df["delta"]) > 1.0 or df["status"] != "OBSERVATIONAL" or not isinstance(df["source"], str) or not df["source"].strip()))):
        raise ExecutionConfigError(f"execution.hedge.adaptive_schedule_settings must hold {HEDGE_ADAPTIVE_REQUIRED} (each number > 0; label: who set them, when, from which days) and may hold "
                                   f"{HEDGE_ADAPTIVE_OPTIONAL} (risk_basis outright only; kappa_tau_max > 0; 0 <= change_band < 1; 0 < delta <= 1; eta_source book | book_fit, book_fit with "
                                   "depth_form {b, delta, band_bps, qd_max, status: OBSERVATIONAL, source}; fixed_inputs true | false; max_pieces a whole number >= 1)")
    from .venue_selector import SIGMA0_BASES, adaptive_basis_check, eta0_basis_problem
    basis = st.get("eta0_basis")
    if basis is not None and eta0_basis_problem(basis):                  # G8 (Block G, 11 Dec)
        raise ExecutionConfigError("execution.hedge.adaptive_schedule_settings." + eta0_basis_problem(basis))
    if "sigma0_basis" in st and st["sigma0_basis"] not in SIGMA0_BASES:
        raise ExecutionConfigError(f"execution.hedge.adaptive_schedule_settings.sigma0_basis must be one of {SIGMA0_BASES} (the risk sigma0 measured)")
    if mode == "enforce":                                                # G8b/c, G1e: dt and side here, the venue at session start. side "both": a hedge leg walks either side (owner 12 Dec)
        chk = adaptive_basis_check(basis, sigma0_basis=st.get("sigma0_basis"), risk_basis="outright", dt_s=float(st["dt_s"]), venues=[basis["venue"]] if basis else [], side="both", delta=float(st.get("delta", 1.0)),
                                   eta_source=st.get("eta_source", "book"))
        if chk["enforce_refusal"]:
            raise ExecutionConfigError(f"execution.hedge.adaptive_schedule enforce refused: {chk['enforce_refusal']} (Block G, 11 Dec: G8 eta0 basis, G1e path); use shadow")
    plan = hedge.get("plan") if isinstance(hedge.get("plan"), dict) else {}
    if hedge.get("plan_choice") == "enforce" and plan.get("enforce_scope", "cap") == "plan":
        raise ExecutionConfigError("execution.hedge.adaptive_schedule with plan enforce_scope plan is not built: one switch at a time")


@dataclass
class ExecutionConfig:
    pairing: str = "maker_taker"
    primary: dict = field(default_factory=lambda: {"tactic": "PASSIVE", "placement": "deep", "price_rule": "conditional_edge", "reprice": "none"})
    # cap: touch_slack = today's rule (touch +/- max(max_walk_bps, slack_bps_floor) bps); phase 1 adds conditional_edge_breakeven
    hedge: dict = field(default_factory=lambda: {"tactic": "IOC_CAPPED", "cap": "touch_slack", "slack_bps_floor": 5.0})
    maker_maker: dict = field(default_factory=dict)
    unwind: dict = field(default_factory=lambda: {"tactic": "MARKET_BANDED"})
    # MANDATORY in a perp profile (profiles.SWITCHES): False / "off" is refused at startup there
    price_cap_required: bool = True
    one_hedge_child: str = "count"
    risk_reservation: str = "count"             # MANDATORY in perp: atomic check-and-reserve of primary exposure (4h.2)
    quote: dict = field(default_factory=dict)    # pairing "none" only: {"inventory_cap_base": N}, the largest |net base| of the pair the quotes may build (filled plus resting, per side); absent from as_dict while empty
    routing: dict = field(default_factory=dict)  # Phase 3 B4: {"mode": fixed | shadow}; absent from as_dict (and so from the hash) while fixed
    tactic_choice: str = "off"                  # Gap F: "market_state" lets ExecutionLayer.suggest_tactic answer from the market state; refused with pairing maker_taker; absent from as_dict (and so from the hash) while off

    def __post_init__(self) -> None:
        if self.pairing not in PAIRINGS:
            raise ExecutionConfigError(f"execution.pairing must be one of {PAIRINGS}, not {self.pairing!r}")
        if self.one_hedge_child not in ONE_HEDGE_CHILD:
            raise ExecutionConfigError(f"execution.one_hedge_child must be one of {ONE_HEDGE_CHILD}")
        if self.risk_reservation not in RISK_RESERVATION:
            raise ExecutionConfigError(f"execution.risk_reservation must be one of {RISK_RESERVATION}")
        if set(self.routing) - {"mode", "maker_model_label", "split", "hedge_venue_of"}:
            raise ExecutionConfigError(f"execution.routing: unknown key(s) {sorted(set(self.routing) - {'mode', 'maker_model_label', 'split', 'hedge_venue_of'})}")
        mode = self.routing.get("mode", "fixed")
        if "hedge_venue_of" in self.routing:      # K3B phase 2 step 5 (owner 2 Dec, OFF when absent): each maker venue's hedge venue (fixed; shadow: the fixed route trades, client proof step 3, 3 Dec;
            hv = self.routing["hedge_venue_of"]   # dynamic_role and split: each decision's FALLBACK pair, coordinator 4 Dec on the owner's "run it and show the results")
            if not isinstance(hv, dict) or not hv or any(not isinstance(k, str) or not isinstance(v, str) or k.upper() == v.upper() for k, v in hv.items()):
                raise ExecutionConfigError("execution.routing.hedge_venue_of must map each maker venue to a different hedge venue (names, non-empty)")
        if "maker_model_label" in self.routing and mode != "dynamic_role":
            raise ExecutionConfigError("execution.routing.maker_model_label is read only with mode dynamic_role")
        if mode == "dynamic_role":
            if self.routing.get("maker_model_label") != DYNAMIC_ROLE_MAKER_MODEL_LABEL:
                raise ExecutionConfigError(f"execution.routing.mode dynamic_role refused: {ROUTING_REFUSED['dynamic_role']} (accepted only with maker_model_label: {DYNAMIC_ROLE_MAKER_MODEL_LABEL})")
        elif mode in ROUTING_REFUSED:
            raise ExecutionConfigError(f"execution.routing.mode {mode} refused: {ROUTING_REFUSED[mode]}")
        if mode not in ROUTING_MODES:
            raise ExecutionConfigError(f"execution.routing.mode must be one of {ROUTING_MODES}, not {mode!r}")
        _validate_split(self.routing, self.hedge)
        if self.tactic_choice not in TACTIC_CHOICES:
            raise ExecutionConfigError(f"execution.tactic_choice must be one of {TACTIC_CHOICES}")
        if self.tactic_choice != "off" and self.pairing == "maker_taker":
            raise ExecutionConfigError("execution.tactic_choice is never set with the arb pairing maker_taker (the arb profiles keep their tactics as written)")
        if self.pairing == "none":
            cap = self.quote.get("inventory_cap_base")
            if set(self.quote) - {"inventory_cap_base"} or isinstance(cap, bool) or not isinstance(cap, (int, float, str)) or not float(cap) > 0:
                raise ExecutionConfigError("execution.pairing none needs execution.quote.inventory_cap_base > 0 (the per-pair inventory cap; no other quote key exists)")
        elif self.quote:
            raise ExecutionConfigError("execution.quote is only valid with pairing none")
        for name, want in SECTION_TACTIC.items():
            t = getattr(self, name).get("tactic", want)
            if t in _RENAMED:
                raise ExecutionConfigError(f"execution.{name}.tactic {t!r} no longer exists: use {_RENAMED[t]}")
            if t != want:
                raise ExecutionConfigError(f"execution.{name}.tactic must be {want!r} (the only tactics are PASSIVE, IOC_CAPPED, MARKET_BANDED), not {t!r}")
        if self.hedge.get("cap", "touch_slack") not in CAP_RULES:
            raise ExecutionConfigError(f"execution.hedge.cap must be one of {CAP_RULES}, not {self.hedge.get('cap')!r}")
        if self.hedge.get("schedule", "fast") not in HEDGE_SCHEDULES:
            raise ExecutionConfigError(f"execution.hedge.schedule must be one of {HEDGE_SCHEDULES}, not {self.hedge.get('schedule')!r}")
        _validate_schedule(self.hedge)
        _validate_hedge_adaptive(self.hedge)
        if "dynamic_table" in self.hedge:
            # Phase 3 C1 mechanism (owner 23 Nov batch): the FITTED table cap dynamic reads, named by path and sha256 (verified when a runtime loads it); only with cap dynamic
            t = self.hedge["dynamic_table"]
            if self.hedge.get("cap") != "dynamic":
                raise ExecutionConfigError("execution.hedge.dynamic_table is read only with cap dynamic")
            if not isinstance(t, dict) or set(t) != {"path", "sha256"} or not all(isinstance(t[k], str) and t[k] for k in ("path", "sha256")):
                raise ExecutionConfigError("execution.hedge.dynamic_table must be {path, sha256} (the fitted table and its sha256)")
        if self.hedge.get("cap") == "dynamic":
            v = self.hedge.get("max_slip_bps")
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
                raise ExecutionConfigError("execution.hedge.max_slip_bps must be a number >= 0 (cap dynamic)")
        if self.hedge.get("cap_basis", "touch") not in ("touch", "size_vwap"):
            raise ExecutionConfigError(f"execution.hedge.cap_basis must be touch or size_vwap, not {self.hedge.get('cap_basis')!r}")
        if self.hedge.get("cap") == "size_aware":
            for k in ("max_slip_bps", "vol_k", "latency_s"):
                v = self.hedge.get(k, 0.0)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                    raise ExecutionConfigError(f"execution.hedge.{k} must be a number >= 0 (cap size_aware)")
            if self.hedge.get("cap_basis", "touch") != "touch":
                raise ExecutionConfigError("execution.hedge.cap size_aware builds its own base: cap_basis stays touch")
        if "depth_short_flag" in self.hedge and (not isinstance(self.hedge["depth_short_flag"], bool) or (self.hedge["depth_short_flag"] and self.hedge.get("cap") != "size_aware")):
            raise ExecutionConfigError("execution.hedge.depth_short_flag is true or false and records only the size_aware cap (cap size_aware)")
        if self.hedge.get("full_book_cost", "off") not in ("off", "record"):            # build instructions of 7 Dec, Step 3d
            raise ExecutionConfigError("execution.hedge.full_book_cost must be off or record (record only: nothing enforces it)")
        if self.hedge.get("cost_estimate", "off") not in ("off", "record"):             # Step 5d
            raise ExecutionConfigError("execution.hedge.cost_estimate must be off or record (record only: nothing sizes or routes on it)")
        mode, block = self.hedge.get("plan_choice", "off"), self.hedge.get("plan")      # Step 7e: the plan chooser (taking only). No value has a default: every number is the profile's, ASSUMED until fitted
        if mode not in ("off", "shadow", "enforce"):
            raise ExecutionConfigError("execution.hedge.plan_choice must be off, shadow or enforce (enforce: a TEST profile only)")
        if (mode != "off") != (block is not None):
            raise ExecutionConfigError("execution.hedge.plan (caps_bps, chunks, chunk_interval_s, deadline_s, weights) is given with plan_choice shadow or enforce, and only then")
        if block is not None:
            number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
            w = block.get("weights") if isinstance(block, dict) else None
            rp = block.get("risk_pricing") if isinstance(block, dict) else None           # 10 Dec (plan, "The decision objective"): optional; absent = the score as before
            if rp is not None and (not isinstance(rp, dict) or set(rp) != {"z", "half_life_s", "label"} or not (number(rp["z"]) and rp["z"] >= 0)
                                   or not (number(rp["half_life_s"]) and rp["half_life_s"] > 0) or not isinstance(rp["label"], str) or not rp["label"].strip()):
                raise ExecutionConfigError("execution.hedge.plan.risk_pricing needs exactly z >= 0, half_life_s > 0 and label (who assumed them and when)")
            if (not isinstance(block, dict) or set(block) - {"caps_bps", "chunks", "chunk_interval_s", "deadline_s", "weights", "enforce_scope", "risk_pricing"}
                    or not isinstance(block.get("caps_bps"), list) or not 2 <= len(block["caps_bps"]) <= 3 or not all(number(c) and c >= 0 for c in block["caps_bps"])
                    or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in block.get("chunks", [1])) or not isinstance(block.get("chunks", [1]), list)
                    or not number(block.get("chunk_interval_s", 0.0)) or block.get("chunk_interval_s", 0.0) < 0 or not number(block.get("deadline_s")) or block["deadline_s"] <= 0
                    or not isinstance(w, dict) or set(w) - {"cost", "tail", "residual", "deadline", "label", "unknown_term_bps"} or not all(number(w.get(k)) and w[k] >= 0 for k in ("tail", "residual", "deadline"))
                    or not (number(w.get("cost", 1.0)) and w.get("cost", 1.0) >= 0) or not (number(w.get("unknown_term_bps", 0.0)) and w.get("unknown_term_bps", 0.0) >= 0)
                    or not isinstance(w.get("label"), str) or not w["label"].strip()
                    or block.get("enforce_scope", "cap") not in ("cap", "plan") or (block.get("enforce_scope", "cap") == "plan" and mode != "enforce")):
                raise ExecutionConfigError("execution.hedge.plan needs caps_bps (two or three numbers >= 0), deadline_s > 0, weights {tail, residual, deadline >= 0, label: who assumed them and "
                                           "when[, cost, unknown_term_bps >= 0]}, and optionally chunks (whole numbers >= 1), chunk_interval_s >= 0 and enforce_scope cap|plan (plan: with "
                                           "plan_choice enforce only); no other key")
        ioc = self.hedge.get("ioc_policy", "off")                                       # Step 7d: the latency-aware IOC cap on the session hedge path
        if ioc not in ("off", "shadow", "enforce"):
            raise ExecutionConfigError("execution.hedge.ioc_policy must be off, shadow or enforce (enforce: a TEST profile only)")
        if ioc != "off" and (not self.hedge.get("flicker_model") or "v0_bps" not in self.hedge):
            raise ExecutionConfigError("execution.hedge.ioc_policy needs flicker_model (the fitted flicker law file) and v0_bps (the value when the attempts are used up)")
        if "capital_rate_bps_per_day" in self.hedge:                                     # 8 Dec gaps, batch 5 (plan: capital cost in the estimate); the owner's rate, no default
            r = self.hedge["capital_rate_bps_per_day"]
            if self.hedge.get("cost_estimate") != "record" or isinstance(r, bool) or not isinstance(r, (int, float)) or r < 0:
                raise ExecutionConfigError("execution.hedge.capital_rate_bps_per_day is a number >= 0 (bps of the hedge notional per day held), read only with cost_estimate record")
        if "cost_table" in self.hedge or "cost_table_max_age_days" in self.hedge:
            if self.hedge.get("cost_estimate") != "record":
                raise ExecutionConfigError("execution.hedge.cost_table and cost_table_max_age_days are read only with cost_estimate record")
            t = self.hedge.get("cost_table")
            if t is not None and (not isinstance(t, dict) or set(t) != {"path", "sha256"} or not all(isinstance(t[k], str) and t[k] for k in t)):
                raise ExecutionConfigError("execution.hedge.cost_table must be {path, sha256} (the arrival-cost table and its sha256)")
            d = self.hedge.get("cost_table_max_age_days")
            if d is not None and (isinstance(d, bool) or not isinstance(d, (int, float)) or d <= 0):
                raise ExecutionConfigError("execution.hedge.cost_table_max_age_days must be a number > 0")
        pl = self.primary.get("placement", "deep")
        if pl not in PLACEMENTS:
            raise ExecutionConfigError(f"execution.primary.placement must be one of {PLACEMENTS}, not {pl!r}")
        pr = self.primary.get("price_rule", "conditional_edge")
        if pr not in PRICE_RULES:
            raise ExecutionConfigError(f"execution.primary.price_rule must be one of {PRICE_RULES}, not {pr!r}")
        dt = self.primary.get("deep_ticks")
        if dt is not None and (pl != "deep" or not isinstance(dt, int) or isinstance(dt, bool) or dt < 1):
            raise ExecutionConfigError("execution.primary.deep_ticks is a positive integer and only valid with placement: deep")
        for name, keys in _SECTION_KEYS.items():
            bad = sorted(set(getattr(self, name)) - keys)
            if bad:
                raise ExecutionConfigError(f"execution.{name}: unknown key(s) {bad}")
        if self.hedge.get("cap") == "breakeven_plus_buffer":
            if self.hedge.get("policy") is not None:
                raise ExecutionConfigError("execution.hedge.cap breakeven_plus_buffer is the fixed limit (phase 1-lite): it takes no policy")
            b = self.hedge.get("cap_buffer_bps")
            if isinstance(b, bool) or not isinstance(b, (int, float)) or b < 0:
                raise ExecutionConfigError("execution.hedge.cap breakeven_plus_buffer needs cap_buffer_bps >= 0 (bps given up against the break-even price)")

    def as_dict(self) -> dict:
        hedge = dict(self.hedge)
        if hedge.get("schedule") == "fast":
            del hedge["schedule"]                                   # fast written = absent: the hash does not move
        if hedge.get("adaptive_schedule") == "off":
            del hedge["adaptive_schedule"]                          # 11 Dec: off written = absent: the hash does not move
        out = {"pairing": self.pairing, "primary": dict(self.primary), "hedge": hedge, "maker_maker": dict(self.maker_maker),
               "unwind": dict(self.unwind), "price_cap_required": self.price_cap_required, "one_hedge_child": self.one_hedge_child,
               "risk_reservation": self.risk_reservation}
        if self.quote:
            out["quote"] = dict(self.quote)                    # only when set, so every arb profile's identity is unchanged
        if self.tactic_choice != "off":
            out["tactic_choice"] = self.tactic_choice          # only when on, so every existing profile's identity is unchanged
        if self.routing_mode != "fixed" or "hedge_venue_of" in self.routing:
            out["routing"] = dict(self.routing)                # only when not fixed or the step 5 map is set, so every existing profile's identity is unchanged
        return out

    @property
    def routing_mode(self) -> str:
        return self.routing.get("mode", "fixed")

    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.as_dict(), sort_keys=True, default=str).encode()).hexdigest()
