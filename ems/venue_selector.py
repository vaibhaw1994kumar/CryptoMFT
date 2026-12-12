"""Phase E (owner 9 Nov): the venue selector. Pure functions, no clock, no book, no order is touched; costs are in basis points and every rejected alternative is returned with its cost (to be logged by the caller).
Two decisions:
  assign_rest_hedge   which venue RESTS the passive leg and which HEDGES it, for one direction. Mode "fixed" (the default, today's rule: Bybit rests, Binance hedges) never changes the assignment and only REPORTS what
                      "dynamic" would have chosen and the cost difference; "dynamic" takes the cheaper one. Expected cost of an assignment per filled unit =
                      maker fee (negative = rebate) of the resting venue + taker fee of the hedge venue + expected hedge slippage + adverse selection at the resting venue's fill + miss rate x the loss of a missed hedge.
                      The fill probability is reported beside it, not folded in (a low fill probability must not make an assignment look cheap).
  split_taker         how a taker order (taker_taker legs, unwinds) is split across venues: by the marginal cost of the next unit (price moved by the taker fee), within each venue's notional limit.
A venue whose gateway is down or whose book is not valid (`available` False) is never chosen, in either mode: with a fixed assignment that touches an unavailable venue the answer is `chosen=None` with the reason.
Nothing here is wired into a strategy; there is no switch to set."""
from __future__ import annotations

from dataclasses import dataclass, field
import bisect
import math
import random


@dataclass(frozen=True)
class RestHedgeVenue:
    """What the assignment needs to know about one venue, both as a resting venue and as a hedge venue."""
    venue: str
    available: bool                  # gateway up AND book valid
    maker_bps: float                 # fee on a passive fill; negative = rebate
    taker_bps: float
    hedge_slippage_bps: float        # expected slippage when this venue hedges
    adverse_bps: float               # expected adverse selection after a passive fill here (from training days)
    miss_rate: float                 # share of hedges here that are missed (rejected, unknown)
    miss_loss_bps: float             # loss of a missed hedge
    fill_probability: float = float("nan")      # at the chosen placement; reported, not used in the cost


@dataclass(frozen=True)
class AssignmentCost:
    rest: str
    hedge: str
    cost_bps: float
    parts: dict = field(default_factory=dict)
    fill_probability: float = float("nan")


@dataclass(frozen=True)
class AssignmentDecision:
    mode: str                                    # "fixed" | "dynamic"
    chosen: AssignmentCost | None                # None: no assignment possible (the reason below)
    reason: str                                  # "FIXED", "DYNAMIC_CHEAPEST", "VENUE_UNAVAILABLE", "NO_AVAILABLE_PAIR"
    alternatives: tuple[AssignmentCost, ...]     # every other assignment considered, with its cost
    dynamic_choice: AssignmentCost | None        # what dynamic would take (equal to `chosen` in dynamic mode)
    cost_difference_bps: float                   # chosen cost minus the dynamic choice's cost (0 in dynamic mode; > 0 = fixed costs more)


def assignment_cost(rest: RestHedgeVenue, hedge: RestHedgeVenue) -> AssignmentCost:
    parts = {"maker_bps": rest.maker_bps, "hedge_taker_bps": hedge.taker_bps, "hedge_slippage_bps": hedge.hedge_slippage_bps, "adverse_bps": rest.adverse_bps, "miss_cost_bps": hedge.miss_rate * hedge.miss_loss_bps}
    return AssignmentCost(rest.venue, hedge.venue, sum(parts.values()), parts, rest.fill_probability)


def assign_rest_hedge(venues: list[RestHedgeVenue], *, mode: str = "fixed", fixed: tuple[str, str] = ("BYBIT", "BINANCE")) -> AssignmentDecision:
    """`fixed` = (resting venue, hedge venue)."""
    if mode not in ("fixed", "dynamic"):
        raise ValueError(f"mode must be fixed or dynamic, not {mode!r}")
    if len(venues) != 2 or len({v.venue for v in venues}) != 2:
        raise ValueError("two distinct venues are needed")
    a, b = venues
    every = [assignment_cost(a, b), assignment_cost(b, a)]
    usable = [c for c in every if next(v for v in venues if v.venue == c.rest).available and next(v for v in venues if v.venue == c.hedge).available]
    dynamic = min(usable, key=lambda c: (c.cost_bps, c.rest)) if usable else None
    if mode == "dynamic":
        if dynamic is None:
            return AssignmentDecision(mode, None, "NO_AVAILABLE_PAIR", tuple(every), None, 0.0)
        return AssignmentDecision(mode, dynamic, "DYNAMIC_CHEAPEST", tuple(c for c in every if c is not dynamic), dynamic, 0.0)
    want = next((c for c in every if (c.rest, c.hedge) == fixed), None)
    if want is None:
        raise ValueError(f"the fixed assignment {fixed} names a venue that is not among {[v.venue for v in venues]}")
    if want not in usable:
        return AssignmentDecision(mode, None, "VENUE_UNAVAILABLE", tuple(c for c in every if c is not want), dynamic, float("nan"))
    return AssignmentDecision(mode, want, "FIXED", tuple(c for c in every if c is not want), dynamic, want.cost_bps - dynamic.cost_bps)


@dataclass(frozen=True)
class TakerVenue:
    venue: str
    available: bool
    taker_bps: float
    levels: tuple[tuple[float, float], ...]       # (price, quantity) from the touch outward on the side the order consumes
    max_notional: float = float("inf")            # the venue's notional (and margin) limit for this order


@dataclass(frozen=True)
class SplitResult:
    side: str
    quantity: float
    allocation: dict                              # venue -> quantity
    unfilled: float
    average_effective_price: float                # price moved by the taker fee, volume weighted over the whole fill
    alternatives: dict                            # venue -> (average effective price, quantity) if that venue alone took as much as it could
    # Build instructions of 7 Dec, Step 3a: what the walk consumed (defaults, so nothing that builds or reads a SplitResult today changes)
    per_venue: dict = field(default_factory=dict)     # venue -> {"quantity", "average_price" (before fee), "taker_bps", "fee" (quote currency), "average_effective_price"}
    levels_consumed: tuple = ()                   # ((venue, price, price after fee, quantity), ...) in the order taken: the consolidated net-of-fee book the fill came from
    far_touch: float = float("nan")               # the best price on the consumed side over the available venues, before fee
    refusal: str = ""                             # "" = filled in full | NO_VENUE (no available venue had a level) | DEPTH_SHORT (the books could not fill the size)


def split_taker(side: str, quantity: float, venues: list[TakerVenue]) -> SplitResult:
    """Take the next unit from the venue where it is cheapest (price moved by the taker fee: up for a buy, down for a sell), respecting each venue's notional limit and skipping unavailable venues."""
    if side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    sign = 1.0 if side == "buy" else -1.0
    fee = lambda v: v.taker_bps / 1e4
    eff = lambda v, price: price * (1.0 + sign * fee(v))
    pool = [(eff(v, p), p, q, v) for v in venues if v.available for p, q in v.levels if q > 0]
    pool.sort(key=lambda x: (sign * x[0], x[3].venue))
    left = quantity
    got: dict[str, float] = {}
    notional: dict[str, float] = {}
    paid = 0.0
    consumed: list[tuple[str, float, float, float]] = []
    for e, p, q, v in pool:
        if left <= 1e-12:
            break
        room = (v.max_notional - notional.get(v.venue, 0.0)) / p
        take = min(q, left, max(room, 0.0))
        if take <= 1e-12:
            continue
        got[v.venue] = got.get(v.venue, 0.0) + take
        notional[v.venue] = notional.get(v.venue, 0.0) + take * p
        paid += take * e
        left -= take
        consumed.append((v.venue, p, e, take))
    filled = quantity - left
    rate = {v.venue: v.taker_bps for v in venues}
    per_venue = {n: {"quantity": q, "average_price": notional[n] / q, "taker_bps": rate[n], "fee": notional[n] * rate[n] / 1e4,
                     "average_effective_price": notional[n] / q * (1.0 + sign * rate[n] / 1e4)} for n, q in got.items()}
    touches = [v.levels[0][0] for v in venues if v.available and v.levels and v.levels[0][1] > 0]
    far = (min(touches) if side == "buy" else max(touches)) if touches else float("nan")
    refusal = "" if left <= 1e-12 else ("NO_VENUE" if not pool else "DEPTH_SHORT")
    alt = {}
    for v in venues:                                    # what each venue alone would have done, within its own notional limit
        if not v.available:
            continue
        rest, spent, used = quantity, 0.0, 0.0
        for p, q in v.levels:
            take = min(q, rest, max((v.max_notional - used) / p, 0.0))
            if take <= 1e-12:
                continue
            spent += take * eff(v, p)
            used += take * p
            rest -= take
            if rest <= 1e-12:
                break
        taken = quantity - rest
        alt[v.venue] = (spent / taken if taken > 1e-12 else float("nan"), taken)
    return SplitResult(side, quantity, got, left, paid / filled if filled > 1e-12 else float("nan"), alt, per_venue, tuple(consumed), far, refusal)


# ── order split: how much to rest and how much to cross (Cont and Kukanov, "Optimal order placement in limit order markets", arXiv 1210.1625; owner 14 Nov, step E; pure, nothing is wired to a strategy) ─────────────
@dataclass(frozen=True)
class SplitVenue:
    """One venue's inputs to the split, all in basis points per unit of size except the queue and the outflow samples.
    queue_ahead      Q_k: size ahead of a limit order at its price
    outflow          F_k: samples of the volume that leaves the level over the horizon T (trades and cancels that reach our price), from the queue model or from replays; sorted or not
    half_spread_bps  h_k      fee_bps f_k (taker fee)      rebate_bps r_k (a maker rebate; a maker fee is negative)      adverse_bps AS_k (expected adverse move per FILLED limit unit, from markouts)
    impact_bps       theta_k: the cost per unit of finishing an unfilled remainder at market later (from the impact model at that size); it adds to the underfill penalty
    max_market_qty   M_k <= the effective depth before the first gap and within the price cap (B and C level 1); max_limit_qty an optional cap on the resting size"""
    venue: str
    available: bool
    queue_ahead: float
    outflow: tuple
    half_spread_bps: float
    fee_bps: float
    rebate_bps: float
    adverse_bps: float = 0.0
    impact_bps: float = 0.0
    max_market_qty: float = float("inf")
    max_limit_qty: float = float("inf")


@dataclass(frozen=True)
class OrderSplit:
    quantity: float
    market: dict                                  # venue -> market size now
    limit: dict                                   # venue -> resting size
    expected_cost_bps_per_unit: float | None      # expected cost of the chosen split over the outflow samples (None for the closed form without a sample set)
    method: str                                   # "closed_form" | "stochastic_approximation" | "table" | "none"
    p: float | None = None                        # the closed form's quantile level
    status: str = "OK"                            # OK | NO_VENUE | INFEASIBLE_MARKET_CAP (the market caps cannot take what the limits do not)
    inputs: dict = field(default_factory=dict)


def _quantile(sorted_samples, p: float) -> float:
    """Empirical quantile with linear interpolation; p outside [0, 1] is clipped."""
    n = len(sorted_samples)
    if n == 0:
        raise ValueError("an empty outflow sample set has no quantile")
    p = min(1.0, max(0.0, p))
    x = p * (n - 1)
    lo = int(math.floor(x))
    hi = min(lo + 1, n - 1)
    return sorted_samples[lo] + (sorted_samples[hi] - sorted_samples[lo]) * (x - lo)


def split_single_venue(quantity: float, v: SplitVenue, lambda_u_bps: float, *, lambda_o_bps: float = 0.0) -> OrderSplit:
    """The closed form for one venue. With S the size, M + L = S, the expected cost per unit is d cost / dL = -(h + f) - (h + r - AS) (1 - F) + (lambda_u + theta) F, F the CDF of the filled part (outflow - Q)+;
    setting it to zero gives p = F = (2h + f + r') / (lambda_u + theta + h + r'), r' = r - AS (the rebate net of adverse selection), and L* = F^-1(p) - Q, M* = S - L*, both clipped to [0, S]. With AS 0 and theta 0
    this is (2h + f + r) / (lambda_u + h + r). The overfill penalty lambda_o is carried for the interface: with M + L = S nothing can be overfilled, so it never changes the answer."""
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    if not v.available:
        return OrderSplit(quantity, {}, {}, None, "none", None, "NO_VENUE")
    r_net = v.rebate_bps - v.adverse_bps
    denom = lambda_u_bps + v.impact_bps + v.half_spread_bps + r_net
    num = 2.0 * v.half_spread_bps + v.fee_bps + r_net
    if denom <= 0:
        raise ValueError("lambda_u + theta + h + r' must be positive")
    p = num / denom
    xs = sorted(v.outflow)
    if p <= 0.0:                                          # resting costs more than crossing at every fill probability: everything at market
        limit = 0.0
    elif p >= 1.0:                                        # resting beats crossing even when it fills: everything rests
        limit = quantity
    else:
        limit = min(max(_quantile(xs, p) - v.queue_ahead, 0.0), quantity, v.max_limit_qty)
    market = quantity - limit
    status = "OK"
    if market > v.max_market_qty + 1e-12:                 # the market part must fit the cap (the depth before the first gap, within the price cap); the rest goes back to the limit
        market = v.max_market_qty
        limit = quantity - market
        status = "MARKET_CAPPED"
    return OrderSplit(quantity, {v.venue: market} if market > 1e-12 else {}, {v.venue: limit} if limit > 1e-12 else {}, None, "closed_form", p, status,
                      {"lambda_u_bps": lambda_u_bps, "queue_ahead": v.queue_ahead, "samples": len(xs)})


def expected_split_cost(quantity: float, venues, market: dict, limit: dict, lambda_u_bps: float, lambda_o_bps: float = 0.0, *, samples: int | None = None, seed: int = 0) -> float:
    """Expected cost per unit (bps of the order's price) of a split over the venues' outflow samples (the first `samples` of each, paired by index; all of them by default): market pays (h + f) per unit,
    each FILLED limit unit gains (h + r - AS), each unfilled limit unit pays lambda_u + theta_k, anything executed beyond the quantity pays lambda_o."""
    vs = [v for v in venues if v.available]
    n = min(len(v.outflow) for v in vs) if samples is None else samples
    total = 0.0
    for i in range(n):
        executed, cost = 0.0, 0.0
        for v in vs:
            m, l = market.get(v.venue, 0.0), limit.get(v.venue, 0.0)
            filled = min(l, max(v.outflow[i] - v.queue_ahead, 0.0))
            executed += m + filled
            cost += (v.half_spread_bps + v.fee_bps) * m - (v.half_spread_bps + v.rebate_bps - v.adverse_bps) * filled + (lambda_u_bps + v.impact_bps) * (l - filled)
        cost += lambda_o_bps * max(executed - quantity, 0.0)
        total += cost
    return total / (max(n, 1) * quantity)


def _project(y, upper, total):
    """Euclidean projection of y onto {0 <= x_i <= upper_i, sum x = total} by bisection on the shift; None when the caps cannot reach `total`."""
    if sum(upper) < total - 1e-9:
        return None
    lo, hi = min(y) - max(upper) - total, max(y) + 1.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if sum(min(max(yi - mid, 0.0), ui) for yi, ui in zip(y, upper)) > total:
            lo = mid
        else:
            hi = mid
    tau = 0.5 * (lo + hi)
    return [min(max(yi - tau, 0.0), ui) for yi, ui in zip(y, upper)]


def split_multi_venue(quantity: float, venues, lambda_u_bps: float, *, lambda_o_bps: float = 0.0, epochs: int = 5, seed: int = 0, burn_in: float = 0.1) -> OrderSplit:
    """Several venues: stochastic approximation over the outflow samples (Robbins-Monro steps a / sqrt(n), the iterates averaged after a burn-in: the averaged estimate) under M_k + L_k summing to the quantity,
    M_k <= max_market_qty and L_k <= max_limit_qty (Euclidean projection onto the capped simplex). The per-sample gradient: a market unit on k costs h_k + f_k; one more resting unit on k gains (h_k + r_k - AS_k)
    when the sample fills the whole resting size and costs lambda_u + theta_k when it does not. Deterministic for a given seed."""
    vs = [v for v in venues if v.available]
    if not vs:
        return OrderSplit(quantity, {}, {}, None, "none", None, "NO_VENUE")
    if quantity <= 0:
        raise ValueError("quantity must be positive")
    K = len(vs)
    upper = [v.max_market_qty if v.max_market_qty < float("inf") else quantity for v in vs] + [v.max_limit_qty if v.max_limit_qty < float("inf") else quantity for v in vs]
    upper = [min(u, quantity) for u in upper]
    start = _project([0.0] * K + [quantity / K] * K, upper, quantity)
    if start is None:
        return OrderSplit(quantity, {}, {}, None, "none", None, "INFEASIBLE_MARKET_CAP")
    x = list(start)
    rng = random.Random(seed)
    n_samples = min(len(v.outflow) for v in vs)
    scale = max(abs(v.half_spread_bps) + abs(v.fee_bps) + abs(v.rebate_bps) + abs(v.adverse_bps) + abs(v.impact_bps) for v in vs) + lambda_u_bps + lambda_o_bps + 1e-9
    total_steps = epochs * n_samples
    avg, count = [0.0] * (2 * K), 0
    for step in range(1, total_steps + 1):
        i = rng.randrange(n_samples)
        filled = [min(x[K + k], max(vs[k].outflow[i] - vs[k].queue_ahead, 0.0)) for k in range(K)]
        g = [0.0] * (2 * K)
        for k, v in enumerate(vs):
            g[k] = v.half_spread_bps + v.fee_bps                                                        # a market unit: crosses, executes for sure
            if x[K + k] <= max(v.outflow[i] - v.queue_ahead, 0.0):                                      # this sample fills the whole resting size: one more resting unit fills too and gains (h + r - AS)
                g[K + k] = -(v.half_spread_bps + v.rebate_bps - v.adverse_bps)
            else:                                                                                       # it fills only part: one more resting unit stays unfilled and pays the underfill penalty
                g[K + k] = lambda_u_bps + v.impact_bps
        a = quantity / (scale * math.sqrt(step))
        x = _project([xi - a * gi for xi, gi in zip(x, g)], upper, quantity) or x
        if step > burn_in * total_steps:
            count += 1
            avg = [av + (xi - av) / count for av, xi in zip(avg, x)]
    final = _project(avg, upper, quantity) or avg
    market = {vs[k].venue: final[k] for k in range(K) if final[k] > 1e-9}
    limit = {vs[k].venue: final[K + k] for k in range(K) if final[K + k] > 1e-9}
    cost = expected_split_cost(quantity, vs, market, limit, lambda_u_bps, lambda_o_bps)
    return OrderSplit(quantity, market, limit, cost, "stochastic_approximation", None, "OK", {"lambda_u_bps": lambda_u_bps, "samples": n_samples, "steps": total_steps, "seed": seed})


class SplitTable:
    """The lookup table by queue size and recent volume (single venue). The closed form's limit size is L = max(V x q_p - Q, 0) where q_p is the p-quantile of the outflow measured in units of the recent volume V
    (a normalised sample set), so for fixed costs the table is a 2-D grid over (Q, V), read by bilinear interpolation and clipped to [0, S] at the call. Built once per set of costs; no sampling at decision time."""

    def __init__(self, p: float, queues, volumes, grid) -> None:
        self.p, self.queues, self.volumes, self.grid = p, tuple(queues), tuple(volumes), grid

    @classmethod
    def build(cls, normalised_outflow, v: SplitVenue, lambda_u_bps: float, queues, volumes) -> "SplitTable":
        base = split_single_venue(1.0, SplitVenue(v.venue, True, 0.0, tuple(normalised_outflow), v.half_spread_bps, v.fee_bps, v.rebate_bps, v.adverse_bps, v.impact_bps), lambda_u_bps)
        p = base.p
        xs = sorted(normalised_outflow)
        q = _quantile(xs, p) if 0.0 < p < 1.0 else (0.0 if p <= 0 else float("inf"))
        grid = [[max(vol * q - Q, 0.0) if q != float("inf") else float("inf") for vol in volumes] for Q in queues]
        return cls(p, queues, volumes, grid)

    def limit_size(self, queue_ahead: float, recent_volume: float, quantity: float) -> float:
        def locate(axis, x):
            j = min(max(bisect.bisect_right(axis, x) - 1, 0), len(axis) - 2)
            span = axis[j + 1] - axis[j]
            return j, min(max((x - axis[j]) / span, 0.0), 1.0) if span > 0 else 0.0
        i, a = locate(self.queues, queue_ahead)
        j, b = locate(self.volumes, recent_volume)
        g = self.grid
        val = (1 - a) * ((1 - b) * g[i][j] + b * g[i][j + 1]) + a * ((1 - b) * g[i + 1][j] + b * g[i + 1][j + 1])
        return min(max(val, 0.0), quantity)


@dataclass
class SplitConfig:
    """Step E/F settings for the order split evidence. Present (not None) in a profile = the evidence is computed and journaled with every decision; it never sends anything. EVERY number is ASSUMED until measured.
    horizon_s            T: how long a resting part is given to fill before the remainder is finished at market
    lambda_u_bps         underfill penalty per unit of unfilled size: the expected cost of staying unhedged for T (ASSUMED: one standard deviation of the move over T, sigma_1s x sqrt(T), from step D)
    lambda_o_bps         overfill penalty (inert while market + limit = quantity)
    adverse_bps          adverse selection per filled limit unit (from markouts)
    volume_window_s      the recent traded volume that scales the outflow samples (must be the depth-quality flicker window)
    outflow_ratio_file   JSON list: samples of (depleting aggressor volume over the next T) / (the same side's volume over the previous volume_window_s), from public prints
    min_recent_volume    base units: the scale never falls below this"""
    horizon_s: float = 2.0
    lambda_u_bps: float = 2.6
    lambda_o_bps: float = 0.0
    adverse_bps: float = 0.0
    volume_window_s: float = 10.0
    outflow_ratio_file: str = ""
    min_recent_volume: float = 1.0
    label: str = "ASSUMED"

    def __post_init__(self) -> None:
        for name in ("horizon_s", "lambda_u_bps", "lambda_o_bps", "adverse_bps", "volume_window_s", "min_recent_volume"):
            v = getattr(self, name)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or math.isnan(v) or v < 0:
                raise ValueError(f"split.{name} must be a number >= 0, not {v!r}")
        if self.horizon_s <= 0 or self.volume_window_s <= 0 or self.min_recent_volume <= 0:
            raise ValueError("split.horizon_s, split.volume_window_s and split.min_recent_volume must be positive")


# =====================================================================================================================================================
# Phase 3 Part B (W8, owner 21 Nov): routing EVIDENCE for N venues. Pure functions beside `assign_rest_hedge` (whose two-venue rule and tests stay as they are). Nothing here is wired into a
# session yet and nothing routes differently: B4 (shadow) records the choice next to the fixed route; `dynamic_role` and `split` stay refused until Part D.
# =====================================================================================================================================================
import hashlib as _hashlib
import json as _json

# B1: the eligibility checks, in the order they are evaluated. Each one is read from an existing reader by the caller (its source is copied into the state, as of the decision time).
ELIGIBILITY_CHECKS = (
    ("contract_permitted", "CONTRACT_NOT_PERMITTED"),        # the instrument is enabled for this venue and role
    ("feed_healthy", "FEED_NOT_HEALTHY"),                    # feed health HEALTHY and the book valid (book gate)
    ("account_confirmed", "ACCOUNT_NOT_CONFIRMED"),          # account state read and as the profile expects (A8 rows); a replay has no account: NOT_EVALUABLE is the caller's label
    ("margin_reserved", "MARGIN_NOT_RESERVABLE"),            # risk reservation would succeed (risk.reserve / layer headroom)
    ("inventory_ok", "INVENTORY_NOT_AVAILABLE"),
    ("lot_tick_notional_ok", "LOT_TICK_NOTIONAL_INVALID"),   # the size and price on the venue's grid, above its minimum notional
    ("position_mode_ok", "POSITION_MODE_MISMATCH"),          # one-way mode etc. (verify_accounts_for_start)
    ("message_budget_ok", "MESSAGE_BUDGET_EXHAUSTED"),       # rate limits leave room for this order
    ("pair_owner_ok", "PAIR_OWNED_ELSEWHERE"),               # the open pair's legs belong to this assignment (a reducing order keeps its venue)
)
# 8 Dec gaps, batch 6 (Implementation Plan EMS #1, the two health inputs): evaluated only when the caller sets health_evaluated (sor.route_health); absent = the checks and records as before.
HEALTH_CHECKS = (
    ("ack_delay_ok", "ACK_DELAY_HIGH"),                       # the venue's recent median send-to-first-answer delay is at or below the bound
    ("reject_rate_ok", "REJECT_RATE_HIGH"),                   # the venue's recent share of orders answered REJECTED is at or below the bound
)


@dataclass(frozen=True)
class VenueRoleState:
    """As-of inputs for one venue in one role (`rest` or `hedge`). A check that is None was NOT_EVALUABLE (no reader for it here: a replay has no account); it never passes silently.
    `sources` names where each value was read (copied into the record)."""
    venue: str
    role: str
    contract_permitted: bool | None = None
    feed_healthy: bool | None = None
    account_confirmed: bool | None = None
    margin_reserved: bool | None = None
    inventory_ok: bool | None = None
    lot_tick_notional_ok: bool | None = None
    position_mode_ok: bool | None = None
    message_budget_ok: bool | None = None
    pair_owner_ok: bool | None = None
    sources: tuple = ()
    ack_delay_ok: bool | None = None          # batch 6: read only with health_evaluated
    reject_rate_ok: bool | None = None
    health_evaluated: bool = False


def eligible(state: VenueRoleState, *, not_evaluable_passes: tuple = ()) -> tuple[bool, tuple[str, ...]]:
    """B1: (eligible, reason codes). A False check adds its code; a None check adds `<code>:NOT_EVALUABLE` and fails unless its field is named in `not_evaluable_passes` (a replay may pass
    `account_confirmed` and `position_mode_ok` that way, and the record says so). Pure."""
    if state.role not in ("rest", "hedge"):
        raise ValueError(f"role must be rest or hedge, not {state.role!r}")
    reasons = []
    for name, code in ELIGIBILITY_CHECKS:
        value = getattr(state, name)
        if value is None:
            if name not in not_evaluable_passes:
                reasons.append(f"{code}:NOT_EVALUABLE")
        elif not value:
            reasons.append(code)
    for name, code in (HEALTH_CHECKS if state.health_evaluated else ()):         # batch 6: the same rule (None = NOT_EVALUABLE, never a silent pass)
        value = getattr(state, name)
        if value is None:
            if name not in not_evaluable_passes:
                reasons.append(f"{code}:NOT_EVALUABLE")
        elif not value:
            reasons.append(code)
    return not reasons, tuple(reasons)


def _state_row(state: "VenueRoleState") -> dict:
    """The record form of one state; without health_evaluated the three health fields are left out, so every record without sor.route_health is as before."""
    from dataclasses import asdict
    row = asdict(state)
    if not row.get("health_evaluated"):
        for k in ("ack_delay_ok", "reject_rate_ok", "health_evaluated"):
            row.pop(k, None)
    return row


# B2: the cost terms of a (rest venue, hedge venue) route, per filled unit, bps. "already_in" says where each term already lives so no term is counted twice: the hedge slippage is the walk of
# the hedge-venue book for the size (a VWAP for the size), so no separate impact term is added for the hedge venue; the adverse term is the resting venue's post-fill move from markouts.
COST_TERMS = (
    ("maker_bps", "rest", "the resting venue's maker fee (negative = rebate), crypto_stat_arb.fees"),
    ("hedge_taker_bps", "hedge", "the hedge venue's taker fee, crypto_stat_arb.fees"),
    ("hedge_slippage_bps", "hedge", "the hedge VWAP for the size against the touch: contains the depth walk (no separate impact term)"),
    ("adverse_bps", "rest", "expected adverse move after a passive fill at the resting venue (markouts / adverse table)"),
    ("miss_cost_bps", "hedge", "miss rate x loss of a missed hedge (p_fail x loss_fail_bps: SCENARIO_NOT_CALIBRATED)"),
    ("latency_drift_bps", "hedge", "expected hedge-venue move over the fill-to-hedge interval (A1 intervals; ASSUMED until measured)"),
    ("funding_bps", "pair", "expected funding over the holding time (strategy funding term), counted once for the pair"),
    ("capital_bps", "pair", "cost of the margin the route ties up"),
    ("tail_risk_bps", "pair", "CVaR penalty of the unhedged interval"),
    ("residual_risk_bps", "pair", "penalty for the residual the route can leave (lot remainders, dust)"),
    ("borrow_bps", "pair", "SOR AND DESK ORDER (owner 5 Dec) part 3: borrow interest over the holding time for a short spot leg (crypto_stat_arb.borrow lines), counted once for the pair"),
)
COST_TERM_NAMES = tuple(t[0] for t in COST_TERMS)
# Build instructions of 7 Dec, Step 7a: the weights of the plan score J, and the route cost term each one multiplies. No default value: the weights are configuration, ASSUMED until fitted.
PLAN_WEIGHTS = ("tail", "residual", "deadline")
PLAN_RISK_TERMS = ("tail_risk_bps", "residual_risk_bps", "miss_cost_bps")
HEDGE_PLAN_SCHEMA = "hedge_plan_choice/1"
OPTIONAL_COST_TERMS = ("borrow_bps",)       # listed as not evaluable only when the caller names it (sor.route_financing); absent = the route record as before


@dataclass(frozen=True)
class RouteCost:
    """The cost terms of one route as of the decision, each a number or None (NOT_EVALUABLE: left out of the total and listed). `sources`: term -> where it was read."""
    rest: str
    hedge: str
    terms: dict
    sources: dict = field(default_factory=dict)


def route_score(cost: RouteCost) -> dict:
    """B2: {"total_bps", "parts", "not_evaluable"}. Unknown term names raise (a term outside COST_TERMS would be counted with no stated home). Pure."""
    unknown = set(cost.terms) - set(COST_TERM_NAMES)
    if unknown:
        raise ValueError(f"unknown cost terms {sorted(unknown)}; the terms are {COST_TERM_NAMES}")
    parts = {k: float(cost.terms[k]) for k in COST_TERM_NAMES if cost.terms.get(k) is not None}
    return {"total_bps": sum(parts.values()), "parts": parts, "not_evaluable": [k for k in COST_TERM_NAMES if cost.terms.get(k) is None and (k in cost.terms or k not in OPTIONAL_COST_TERMS)]}


def rank_routes(states: list[VenueRoleState], costs: list[RouteCost], *, fixed: tuple[str, str], not_evaluable_passes: tuple = (), weights: dict | None = None) -> dict:
    """B1 + B2 for N venues: every ordered (rest, hedge) pair with rest != hedge (the same contract on the same venue is never a route). Each route is INELIGIBLE (with the reasons of both
    legs) or scored. Returns {"fixed", "fixed_route", "best", "routes"}: `best` is the cheapest eligible route (ties broken by the venue names), `fixed_route` the fixed pair's entry. Pure;
    the fixed route is what trades (shadow): `best` is COUNTERFACTUAL.
    `weights` (build instructions of 7 Dec, Step 7a; None = exactly as before): {"tail", "residual", "deadline"[, "cost"]}. Each scored route gains `objective`: J = cost x (its total less its
    three risk terms) + tail x tail_risk_bps + residual x residual_risk_bps + deadline x miss_cost_bps, a risk term with no value counted as 0 and listed; `best` is then the lowest J."""
    if weights is not None:
        if any(not isinstance(weights.get(k), (int, float)) or isinstance(weights.get(k), bool) or weights[k] < 0 for k in PLAN_WEIGHTS) or float(weights.get("cost", 1.0)) < 0:
            raise ValueError(f"weights needs a number >= 0 for each of {PLAN_WEIGHTS} (and optionally cost); got {weights}")
    by = {(s.venue, s.role): s for s in states}
    cost_by = {(c.rest, c.hedge): c for c in costs}
    venues = sorted({s.venue for s in states})
    routes = []
    for rest in venues:
        for hedge in venues:
            if rest == hedge:
                continue
            reasons = []
            for venue, role in ((rest, "rest"), (hedge, "hedge")):
                st = by.get((venue, role))
                if st is None:
                    reasons.append(f"{role}:{venue}:NO_STATE")
                    continue
                ok, why = eligible(st, not_evaluable_passes=not_evaluable_passes)
                reasons += [f"{role}:{venue}:{w}" for w in why]
            c = cost_by.get((rest, hedge))
            if c is None:
                reasons.append("NO_COST_INPUTS")
            entry = {"rest": rest, "hedge": hedge, "eligible": not reasons, "reasons": reasons}
            if c is not None:
                entry["score"] = route_score(c)
                if weights is not None:
                    parts, risk = entry["score"]["parts"], dict(zip(PLAN_WEIGHTS, PLAN_RISK_TERMS))
                    plain = entry["score"]["total_bps"] - sum(parts.get(t, 0.0) for t in PLAN_RISK_TERMS)
                    entry["objective"] = {"j_bps": float(weights.get("cost", 1.0)) * plain + sum(float(weights[w]) * parts.get(t, 0.0) for w, t in risk.items()), "unweighted_bps": plain,
                                          "risk_terms": {t: parts.get(t) for t in PLAN_RISK_TERMS}, "not_evaluable": [t for t in PLAN_RISK_TERMS if t not in parts]}
                    unknown = float(weights.get("unknown_term_bps", 0.0))
                    if unknown > 0 and entry["objective"]["not_evaluable"]:      # 8 Dec gap (plan: "unknown is never zero"): a risk term with no value is priced at unknown_term_bps (ASSUMED)
                        pen = sum(float(weights[w]) * unknown for w, t in risk.items() if t not in parts)
                        entry["objective"] = {**entry["objective"], "j_bps": entry["objective"]["j_bps"] + pen, "unknown_penalty_bps": pen}
            routes.append(entry)
    usable = [r for r in routes if r["eligible"]]
    best = min(usable, key=lambda r: (r["objective"]["j_bps"] if weights is not None else r["score"]["total_bps"], r["rest"], r["hedge"])) if usable else None
    fixed_route = next((r for r in routes if (r["rest"], r["hedge"]) == tuple(fixed)), None)
    return {"fixed": list(fixed), "fixed_route": fixed_route, "best": None if best is None else {"rest": best["rest"], "hedge": best["hedge"]},
            "best_differs_from_fixed": best is not None and (best["rest"], best["hedge"]) != tuple(fixed), "routes": routes, "label": "COUNTERFACTUAL: the fixed route trades",
            **({"objective_weights": dict(weights)} if weights is not None else {})}



# SOR AND DESK ORDER, owner 6 Dec ("build R, the router step per slice"): Ariel 4.2, the algo hands over (urgency, size, price limit) and the router picks the venue (or a split), the size on each,
# the price limit and the tactic. Candidates are fixed (rest, hedge) pairs of the route map (a venue never rests in one child and hedges in another: the children would offset).
ROUTE_SLICE_SCHEMA = "route_slice/1"


BEHIND_COST_MODES = ("taker_fee", "route")          # user 7 Dec (items 9, 11): what a behind route costs (taker_fee = today)
BEHIND_NO_DEPTH_MODES = ("none", "ioc_at_limit")    # user 7 Dec (item 10): a behind slice with no level within the limit (none = today)
REST_PASSIVE_TERMS = ("maker_bps", "adverse_bps")   # the B2 parts that belong to a RESTING fill on the rest venue; an IOC rest leg pays its taker fee instead


def route_slice(*, urgency: str, size: float, side: str, limit: float | None, behind_ioc: bool, candidates: list[dict], ranked: dict, takers: dict | None = None,
                behind_cost: str = "taker_fee", behind_no_depth: str = "none") -> dict:
    """The router step of one parent slice. `candidates`: [{"rest", "hedge", "room" (None = no venue cap), "lot", "hedge_room" (optional: the hedge leg's own room; a hedge venue shared by
    two routes spends one room across the children)}], rooms in parent units (layer.leg_venue_rooms); `ranked`: rank_routes(...) of this slice's route_inputs (only its "routes" are
    read); `takers`: rest venue -> {"taker_bps", "levels": [[price, qty], ...] from the touch outward on the side a taker of `side` consumes} (read only for the behind IOC).
    on_schedule, or behind with behind_ioc off: the cheapest eligible candidate (B2 total, ties by venue names) with room >= one lot, post-only, qty = min(size, room) on its lot.
    behind with behind_ioc on: split_taker across the eligible candidates with room, levels up to `limit` (never beyond), each venue's room as its limit; one IOC_CAPPED child per venue.
    Returns {"schema", "action" SEND|NONE, "reason", "children": [{"rest", "hedge", "qty", "tactic", "limit"}], "choices": [per candidate]}. A candidate with no ranked entry reads BELOW_ONE_LOT when its
    `eligibility_qty` is below its lot (user 6 Dec; NO_RANKED_ROUTE before), NO_RANKED_ROUTE otherwise. Pure.
    User 7 Dec, both OFF by default (the result byte for byte as before): `behind_cost` "route" (items 9, 11): a behind route costs its rest venue's taker fee plus the route's B2 parts other
    than REST_PASSIVE_TERMS (the hedge and pair terms), recorded per usable choice as `behind_bps`; split_taker prices each rest venue at that cost and a shared hedge room is spent cheapest
    route first. `behind_no_depth` "ioc_at_limit" (item 10): no level within the limit still sends ONE IOC_CAPPED child at the limit on the cheapest usable route (its room and hedge room),
    as the fixed path does (reason IOC_AT_LIMIT_NO_VISIBLE_DEPTH)."""
    if behind_cost not in BEHIND_COST_MODES:
        raise ValueError(f"behind_cost must be one of {BEHIND_COST_MODES}, got {behind_cost!r}")
    if behind_no_depth not in BEHIND_NO_DEPTH_MODES:
        raise ValueError(f"behind_no_depth must be one of {BEHIND_NO_DEPTH_MODES}, got {behind_no_depth!r}")
    by = {(r["rest"], r["hedge"]): r for r in ranked.get("routes", ())}
    floor = lambda q, lot: math.floor(max(0.0, q) / lot + 1e-9) * lot
    choices = []
    for c in candidates:
        r = by.get((c["rest"], c["hedge"]))
        room = None if c.get("room") is None else float(c["room"])
        choices.append({"rest": c["rest"], "hedge": c["hedge"], "eligible": bool(r and r["eligible"]), "reasons": list(r["reasons"]) if r else (["BELOW_ONE_LOT"] if c.get("eligibility_qty") is not None and float(c["eligibility_qty"]) < float(c["lot"]) - 1e-12 else ["NO_RANKED_ROUTE"]),
                        "total_bps": r["score"]["total_bps"] if r and "score" in r else None, "room": room, "lot": float(c["lot"]),
                        "has_room": room is None or floor(room, float(c["lot"])) >= float(c["lot"]) - 1e-12})
    out = {"schema": ROUTE_SLICE_SCHEMA, "urgency": urgency, "choices": choices, "children": []}
    usable = [c for c in choices if c["eligible"] and c["has_room"]]
    if not any(c["has_room"] for c in choices):                       # owner 6 Dec fix: no route has room is reported first (a route without room is not evaluated by the session)
        return {**out, "action": "NONE", "reason": "VENUE_CAP_NOTHING_LEFT"}
    if not usable:
        return {**out, "action": "NONE", "reason": "NO_ELIGIBLE_ROUTE"}
    cap = lambda c, q: q if c["room"] is None else min(q, c["room"])
    if urgency == "behind" and behind_ioc:
        if limit is None:
            raise ValueError("a behind IOC needs the parent's price limit")
        sign = 1.0 if side == "buy" else -1.0

        def cost(c):                                   # what this route costs when its rest leg takes (behind_cost): the taker fee alone (today), or with the route's hedge and pair terms
            t = (takers or {}).get(c["rest"])
            if t is None:
                return float("inf")
            if behind_cost == "taker_fee":
                return float(t["taker_bps"])
            parts = (by[(c["rest"], c["hedge"])].get("score") or {}).get("parts") or {}
            return float(t["taker_bps"]) + sum(float(v) for k, v in parts.items() if k not in REST_PASSIVE_TERMS)
        if behind_cost == "route":
            for c in usable:
                c["behind_bps"] = round(cost(c), 9)
            usable = sorted(usable, key=lambda c: (cost(c), c["rest"], c["hedge"]))     # a shared hedge room goes to the cheapest route first
        venues = []
        for c in usable:
            t = (takers or {}).get(c["rest"])
            if t is None:
                continue
            lv = tuple((float(p), float(q)) for p, q in t["levels"] if sign * (float(p) - float(limit)) <= 1e-12)
            venues.append(TakerVenue(c["rest"], True, cost(c), lv, float("inf") if c["room"] is None else c["room"] * float(limit)))
        split = split_taker(side, float(size), venues) if venues else None
        kids, hedge_left = [], {}
        for c, cand in zip(usable, [next(x for x in candidates if (x["rest"], x["hedge"]) == (c["rest"], c["hedge"])) for c in usable]):
            q = cap(c, (split.allocation if split else {}).get(c["rest"], 0.0))
            if cand.get("hedge_room") is not None:
                q = min(q, hedge_left.setdefault(c["hedge"], float(cand["hedge_room"])))
            q = floor(q, c["lot"])
            if q >= c["lot"] - 1e-12:
                kids.append({"rest": c["rest"], "hedge": c["hedge"], "qty": round(q, 9), "tactic": "IOC_CAPPED", "limit": float(limit)})
                if c["hedge"] in hedge_left:
                    hedge_left[c["hedge"]] -= q
        if not kids and behind_no_depth == "ioc_at_limit" and not any(v.levels for v in venues):         # no level within the limit on any rest venue (not: rooms below one lot)
            pick = min((c for c in usable if (takers or {}).get(c["rest"]) is not None), key=lambda c: (cost(c), c["rest"], c["hedge"]), default=None)
            if pick is not None:
                cand = next(x for x in candidates if (x["rest"], x["hedge"]) == (pick["rest"], pick["hedge"]))
                q = cap(pick, float(size))
                if cand.get("hedge_room") is not None:
                    q = min(q, float(cand["hedge_room"]))
                q = floor(q, pick["lot"])
                if q >= pick["lot"] - 1e-12:
                    return {**out, "action": "SEND", "reason": "IOC_AT_LIMIT_NO_VISIBLE_DEPTH", "unfilled": float(size),
                            "children": [{"rest": pick["rest"], "hedge": pick["hedge"], "qty": round(q, 9), "tactic": "IOC_CAPPED", "limit": float(limit)}]}
        if not kids:
            return {**out, "action": "NONE", "reason": "NO_DEPTH_WITHIN_LIMIT"}
        return {**out, "action": "SEND", "reason": "SPLIT_TAKER" if len(kids) > 1 else "TAKER_ONE_VENUE", "children": kids, "unfilled": round(split.unfilled, 9) if split else float(size)}
    best = min(usable, key=lambda c: (c["total_bps"] if c["total_bps"] is not None else float("inf"), c["rest"], c["hedge"]))
    q = floor(cap(best, float(size)), best["lot"])
    if q < best["lot"] - 1e-12:
        return {**out, "action": "NONE", "reason": "SIZE_BELOW_LOT"}
    return {**out, "action": "SEND", "reason": "CHEAPEST_ELIGIBLE_WITH_ROOM", "children": [{"rest": best["rest"], "hedge": best["hedge"], "qty": round(q, 9),
                                                                                            "tactic": "PASSIVE" if urgency == "on_schedule" else "PASSIVE_BEHIND_IOC_OFF", "limit": None}]}

# ── Phase 3 D2 (owner 23 Nov batch; fake venues only, read by no runtime). What a dynamic route may fall back to, and the per-order checks every hedge must pass.
HEDGE_TIME_IN_FORCE = ("IOC",)


def route_fallback(dynamic_choice: dict | None, dynamic_failure: str, fixed_route_now: dict | None) -> dict:
    """D2: the route a dynamic decision ends with. `dynamic_choice` {rest, hedge} is what the dynamic rule picked; `dynamic_failure` is why it cannot be taken now ('' = it can: revalidation
    at fill time passed); `fixed_route_now` is rank_routes(...)["fixed_route"] evaluated NOW. The fixed pair is the fallback only if it is eligible now (every B1 check); else NO_ROUTE: block
    new entries and leave the reduction path (unwinds, the breaker) to run. Pure."""
    if dynamic_choice is not None and not dynamic_failure:
        return {"action": "ROUTE", "rest": dynamic_choice["rest"], "hedge": dynamic_choice["hedge"], "reason": "DYNAMIC_CHOICE"}
    failure = dynamic_failure or "NO_DYNAMIC_CHOICE"
    if fixed_route_now is not None and fixed_route_now["eligible"]:
        return {"action": "ROUTE", "rest": fixed_route_now["rest"], "hedge": fixed_route_now["hedge"], "reason": "FALLBACK_FIXED_HEALTHY", "dynamic_failure": failure}
    return {"action": "NO_ROUTE", "rest": None, "hedge": None, "reason": "FIXED_NOT_HEALTHY", "dynamic_failure": failure, "block_new_entries": True,
            "fixed_reasons": ["NO_FIXED_ROUTE"] if fixed_route_now is None else list(fixed_route_now["reasons"])}


# EMS 4 Dec step 10: the dynamic_role decision as ONE pure function of its recorded inputs. The session copies the B1/B2 inputs of the chosen route (and of the fixed pair when it is consulted) into
# the DYNAMIC_ROUTE_DECISION record and decides FROM that copy, so reproduce_dynamic_route(record) rebuilds the same decision from the record alone. ROUTE / FALLBACK_FIXED_HEALTHY is never final here:
# the fixed pair is consulted only when it is this opportunity's pair, so a healthy fallback either is the chosen route (then it failed too: NO_ROUTE) or rests on the other venue (SKIP).
DYNAMIC_DECISION_SCHEMA = "dynamic_route_inputs/1"
NO_MAKER_VENUE_REASON = "the strategy names no maker venue of this opportunity"
SKIP_OTHER_DIRECTION = "FALLBACK_FIXED_HEALTHY_BUT_SIGNAL_PRICED_FOR_THE_OTHER_DIRECTION"


def route_inputs_record(got: dict) -> dict:
    """The record form of a route_inputs(...) result: plain dicts and lists, copied as of the decision."""
    from dataclasses import asdict
    return {"states": [_state_row(s) for s in got["states"]], "costs": [asdict(c) for c in got["costs"]], "not_evaluable_passes": list(got.get("not_evaluable_passes", ())),
            **({"hedge_cost_estimate": got["hedge_cost_estimate"]} if "hedge_cost_estimate" in got else {})}      # Step 5c (7 Dec): beside the cost terms, never in them; absent = the record as before


def _route_inputs_from_record(rec: dict) -> tuple[list, list, tuple]:
    states = [VenueRoleState(**{**s, "sources": tuple(s.get("sources") or ())}) for s in rec["states"]]
    costs = [RouteCost(rest=c["rest"], hedge=c["hedge"], terms=dict(c["terms"]), sources=dict(c.get("sources") or {})) for c in rec["costs"]]
    return states, costs, tuple(rec.get("not_evaluable_passes") or ())


def dynamic_route_failure(chosen: str, other: str, fixed, mine: dict) -> tuple[str, dict]:
    """('' or why the chosen route cannot be taken now, the ranking of `mine`). Pure."""
    states, costs, nep = _route_inputs_from_record(mine)
    ranked = rank_routes(states, costs, fixed=tuple(fixed) if fixed else (chosen, other), not_evaluable_passes=nep)
    route = next((r for r in ranked["routes"] if (r["rest"], r["hedge"]) == (chosen, other)), None)
    failure = "" if route is not None and route["eligible"] else ("NO_ROUTE_ENTRY" if route is None else "NOT_ELIGIBLE:" + ";".join(route["reasons"]))
    return failure, ranked


def dynamic_route_needs_fixed(failure: str, fixed, venues) -> bool:
    """The fixed pair is consulted only when the chosen route failed and the fixed pair is this opportunity's pair."""
    return bool(failure) and fixed is not None and set(fixed) == set(venues)


def decide_dynamic_route(*, chosen: str, other: str, fixed, venues, mine: dict, fixed_inputs: dict | None = None) -> dict:
    """The dynamic_role decision (D2 fallback + the other-direction SKIP) from record-form inputs. Returns the route_fallback dict (action, reason, rest, hedge, ...) with `failure` and `best`. Pure."""
    failure, ranked = dynamic_route_failure(chosen, other, fixed, mine)
    fixed_now = None
    if dynamic_route_needs_fixed(failure, fixed, venues):
        if fixed_inputs is None:
            raise ValueError("the fixed pair was consulted and its inputs are not given")
        states, costs, nep = _route_inputs_from_record(fixed_inputs)
        fixed_now = rank_routes(states, costs, fixed=tuple(fixed), not_evaluable_passes=nep)["fixed_route"]
    decision = route_fallback({"rest": chosen, "hedge": other}, failure, fixed_now)
    if decision["action"] == "ROUTE" and decision.get("rest") != chosen:
        decision = {**decision, "action": "SKIP", "reason": SKIP_OTHER_DIRECTION}
    return {**decision, "failure": failure, "best": ranked.get("best")}


def reproduce_dynamic_route(record: dict) -> dict:
    """Rebuild a DYNAMIC_ROUTE_DECISION from the record alone (its `inputs`). Refuses a record without them (written before 4 Dec)."""
    inp = record.get("inputs")
    if not isinstance(inp, dict) or inp.get("schema") != DYNAMIC_DECISION_SCHEMA:
        raise ValueError(f"the record carries no {DYNAMIC_DECISION_SCHEMA} inputs (a record written before 4 Dec cannot be reproduced)")
    if inp.get("chosen") is None:
        return {"action": "NO_ROUTE", "reason": NO_MAKER_VENUE_REASON, "rest": None, "hedge": None}
    return decide_dynamic_route(chosen=inp["chosen"], other=inp["other"], fixed=tuple(inp["fixed"]) if inp.get("fixed") else None, venues=tuple(inp["venues"]), mine=inp["mine"],
                                fixed_inputs=inp.get("fixed_inputs"))


def hedge_order_problems(*, rest_venue: str, rest_instrument: str, hedge_venue: str, hedge_instrument: str, order_type: str, time_in_force: str, limit_price) -> list[str]:
    """D2: the per-order checks of a hedge child. [] = it may go. The maker and the hedge are never the same contract on the same venue (the pair would net on one book: no hedge); a hedge is
    a capped IOC (a limit price, time in force IOC), never GTC and never uncapped. Pure."""
    problems = []
    if rest_venue == hedge_venue and rest_instrument == hedge_instrument:
        problems.append("HEDGE_SAME_CONTRACT_SAME_VENUE")
    if str(order_type).upper() != "LIMIT" or limit_price is None:
        problems.append("HEDGE_NOT_CAPPED")
    if str(time_in_force).upper() not in HEDGE_TIME_IN_FORCE:
        problems.append(f"HEDGE_TIME_IN_FORCE_{str(time_in_force).upper()}")
    return problems


# ── Phase 3 D4 (owner 25 Nov "GO"; wired 26 Nov, owner "Yes, build D4"): the split hedge with correlated failures and ONE parent residual across venues. The OMS runs it under
# execution.routing.mode split (OMS._hedge_split_*), OFF in every profile; a replay refuses it. A split needs at least two hedge venues besides the resting contract (three venues; the testnets have two).
def _floor_lot(q: float, lot: float) -> float:
    if lot <= 0:
        return q
    return round(math.floor(q / lot + 1e-9) * lot, 12)


def _fit_split_to_rules(pieces: dict[str, float], order: list[str], rules: dict[str, tuple[float, float, float]], price: dict[str, float], extra: float,
                        caps: dict[str, float] | None = None) -> tuple[dict[str, float], float]:
    """D4: every piece on its own venue's lot and at or above its minimum quantity and notional. A piece's part-lot remainder, a piece below its venue's minimum, and `extra` (what the books could not
    place) go to the cheapest venue (`order`) that can take them on its lot and above its minimum. Returns (pieces, what no venue can take: the lot residual)."""
    lot = {v: float(rules[v][0]) for v in order}
    below = lambda v, q: q < float(rules[v][1]) - 1e-12 or q * price[v] < float(rules[v][2]) - 1e-9
    out, carry = {}, float(extra)
    for v in order:
        q = pieces.get(v, 0.0)
        f = _floor_lot(q, lot[v])
        carry += q - f
        out[v] = f
    for v in order:                                                       # a piece under its venue's minimum is never sent: it moves on
        if out[v] > 0 and below(v, out[v]):
            carry += out[v]
            out[v] = 0.0
    for v in order:                                                       # the cheapest venue that can take what moved, on its lot and above its minimum
        take = _floor_lot(carry, lot[v])
        if caps and v in caps and price[v] > 0:                          # EMS 4 Dec step 11: what moved never takes a venue past its notional limit
            take = min(take, _floor_lot(max(caps[v] / price[v] - out[v], 0.0), lot[v]))
        if take > 1e-12 and not below(v, out[v] + take):
            out[v] = round(out[v] + take, 12)
            carry -= take
    return {v: q for v, q in out.items() if q > 1e-12}, max(round(carry, 12), 0.0)


def plan_risk_pricing(rp: dict | None, deadline_s: float) -> tuple[float | None, float, dict | None]:
    """The implementation plan's "decision objective" (owner 10 Dec, "Yes, build them"): the price of the plan score's residual and deadline terms. `rp` {z, half_life_s, age_s and either
    sigma_bps_per_sqrt_s or missing (why no sigma)}. The unit is what an open unit of exposure is expected to cost in bps at the z quantile over the deadline, z x sigma x sqrt(deadline):
    residual_bps = residual share x unit; deadline_bps = P(miss) x unit x 2^(age / half_life) (the older the exposure, the more completion weighs; the Almgren-Chriss half-life form).
    Returns (unit or None, the age factor, the record or None). None `rp` = (None, 1.0, None): the score exactly as before; no sigma = the unpriced terms, said in the record."""
    import math
    if rp is None:
        return None, 1.0, None
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    if not isinstance(rp, dict) or not (num(rp.get("z")) and rp["z"] >= 0 and num(rp.get("half_life_s")) and rp["half_life_s"] > 0 and num(rp.get("age_s")) and rp["age_s"] >= 0) \
            or ("sigma_bps_per_sqrt_s" in rp) == ("missing" in rp) or ("sigma_bps_per_sqrt_s" in rp and not (num(rp["sigma_bps_per_sqrt_s"]) and rp["sigma_bps_per_sqrt_s"] >= 0)):
        raise ValueError("plans.risk_pricing needs z >= 0, half_life_s > 0, age_s >= 0 and either sigma_bps_per_sqrt_s >= 0 or missing (why there is no sigma)")
    grow = 2.0 ** (float(rp["age_s"]) / float(rp["half_life_s"]))
    rec = {k: rp[k] for k in ("z", "half_life_s", "age_s")}
    if "missing" in rp:
        return None, 1.0, {**rec, "missing": str(rp["missing"]), "applied": False, "note": "no sigma: the residual and deadline terms are the unpriced share and P(miss), as before"}
    unit = float(rp["z"]) * float(rp["sigma_bps_per_sqrt_s"]) * math.sqrt(float(deadline_s))
    return unit, grow, {**rec, "sigma_bps_per_sqrt_s": rp["sigma_bps_per_sqrt_s"], "unit_bps": unit, "age_factor": grow, "applied": True}


def split_hedge(maker_venue: str, maker_instrument: str, side: str, quantity: float, venues: list[TakerVenue], instruments: dict[str, str] | None = None,
                rules: dict[str, tuple[float, float, float]] | None = None, *, walk_cost: bool = False, plans: dict | None = None) -> dict:
    """D4: the pieces of one hedge across the hedge venues, by the split_taker rule (the next unit from the venue where it is cheapest after the taker fee, within each venue's notional limit).
    The resting venue's own contract is never a hedge venue (the pair would net on one book). Returns {"pieces": {venue: qty}, "unplaced": qty no venue could take, "excluded": [...]}.
    `rules` {venue: (lot, min_qty, min_notional)} (the OMS passes them): every piece is put on its venue's lot and minimums (_fit_split_to_rules); what the books could not place goes to the cheapest venue
    too (an IOC finds what it finds and the chain's retries handle the rest), and `unplaced` is then only what no venue can take on its lot and minimum."""
    instruments = instruments or {}
    excluded = [v.venue for v in venues if v.venue == maker_venue and instruments.get(v.venue, maker_instrument) == maker_instrument]
    usable = [v for v in venues if v.venue not in excluded and v.available]
    choice = {}
    if plans is not None:
        # Build instructions of 7 Dec, Step 7a to 7c (taking only; None = the answer exactly as before). The candidate plans of this hedge: each usable venue alone and all of them together, at
        # each price cap of plans["caps_bps"] (two or three, bps through the best price on the consumed side over the venues with a book, before fees: one reference for every candidate), in one
        # shot or in n equal chunks (plans["chunks"]). Each is scored, in bps of the reference, lower = better:
        #     J = cost x expected cost + tail x tail cost + residual x expected unhedged residual + deadline x P(miss the deadline)
        # expected cost = the walk inside the cap after each venue's taker fee, plus the fitted arrival p50 by quantity share when EVERY venue used has a fitted row, never above the ceiling;
        # ceiling = what an IOC at the cap pays at most (cap and fee, by quantity share); tail cost = min(walk + arrival p95, ceiling) - expected cost when fitted, else ceiling - expected cost
        # (BOUND); residual = the share the books inside the cap cannot fill (on each venue's lot and minimums when `rules` is given) plus, for chunks, the mean share still open while waiting as a
        # fraction of the deadline, interval x (n - 1) / (2 x deadline); P(miss) = 1 when the schedule plus the slowest venue's latency is past the deadline, else 0 (ASSUMED: timing only, no
        # fitted completion model). A chunk is priced on the book as displayed now (ASSUMED: the book refills between chunks). plans["dropped"] {venue: reasons} (7c: the risk checks decide) is in
        # no candidate. The answer's pieces, unplaced and reason do not change: `plan_choice` is beside them.
        caps, chunks, w = list(plans.get("caps_bps") or ()), list(plans.get("chunks") or (1,)), plans.get("weights") or {}
        deadline, interval = float(plans.get("deadline_s") or 0.0), float(plans.get("chunk_interval_s") or 0.0)
        if not 2 <= len(caps) <= 3 or any(c < 0 for c in caps):
            raise ValueError("plans.caps_bps needs two or three price caps, each >= 0 bps")
        if any(int(n) != n or n < 1 for n in chunks):
            raise ValueError("plans.chunks needs whole numbers >= 1")
        if deadline <= 0 or interval < 0:
            raise ValueError("plans.deadline_s must be > 0 and plans.chunk_interval_s >= 0")
        if any(not isinstance(w.get(k), (int, float)) or isinstance(w.get(k), bool) or w[k] < 0 for k in PLAN_WEIGHTS) or float(w.get("cost", 1.0)) < 0 or float(w.get("unknown_term_bps", 0.0)) < 0:
            raise ValueError(f"plans.weights needs a number >= 0 for each of {PLAN_WEIGHTS} (and optionally cost and unknown_term_bps)")
        sign, dropped, arrival, lat = (1.0 if side == "buy" else -1.0), dict(plans.get("dropped") or {}), plans.get("arrival") or {}, plans.get("latency_s") or 0.0
        unit, grow, priced = plan_risk_pricing(plans.get("risk_pricing"), deadline)
        touches = [v.levels[0][0] for v in usable if v.levels and v.levels[0][1] > 0]
        ref = (min(touches) if side == "buy" else max(touches)) if touches else float("nan")
        scored = [v for v in usable if v.venue not in dropped and v.levels]
        sets = [("single:" + v.venue, [v]) for v in sorted(scored, key=lambda v: v.venue)] + ([("split", scored)] if len(scored) > 1 else [])
        cands = []
        for kind, members in sets:
            for cap in caps:
                limit = ref * (1.0 + sign * cap / 1e4)
                inside = [TakerVenue(v.venue, True, v.taker_bps, tuple((p, q) for p, q in v.levels if sign * p <= sign * limit + 1e-12), v.max_notional) for v in members]
                for n in sorted(set(int(n) for n in chunks)):
                    c = {"name": f"{kind}@{cap:g}/{n}", "venues": [v.venue for v in members], "cap_bps": float(cap), "limit_price": limit, "chunks": n, "eligible": False}
                    got = split_taker(side, quantity / n, inside).allocation
                    if rules is not None:                         # each piece on its own venue's lot, and none below its venue's minimum quantity or notional
                        got = {v: _floor_lot(q, float(rules[v][0])) for v, q in got.items()}
                        got = {v: q for v, q in got.items() if q >= float(rules[v][1]) - 1e-12 and q * ref >= float(rules[v][2]) - 1e-9}
                    got = {v: q for v, q in sorted(got.items()) if q > 1e-12}
                    filled = sum(got.values())
                    if filled <= 1e-12 or ref != ref:
                        cands.append({**c, "reason": "nothing can be sent inside the cap (no level, or under the venue's lot or minimum)" if ref == ref else "no venue has a book"})
                        continue
                    by = {v.venue: v for v in inside}
                    paid = sum(split_taker(side, q, [by[v]]).average_effective_price * q for v, q in got.items())     # each venue's own walk for its piece (a venue's take is always a prefix of its levels)
                    walk = sign * (paid / filled - ref) / ref * 1e4 + 0.0
                    ceiling = sum(q * (cap + by[v].taker_bps + sign * cap * by[v].taker_bps / 1e4) for v, q in got.items()) / filled     # a buy at the cap pays ref (1 + cap)(1 + fee); a sell receives ref (1 - cap)(1 - fee)
                    rows = {v: arrival.get(v) or {} for v in got}
                    fitted = all(r.get("confidence") == "fitted" and isinstance(r.get("arrival_bps"), dict) and all(isinstance(r["arrival_bps"].get(k), (int, float)) for k in ("p50", "p95"))
                                 for r in rows.values())
                    expected = min(walk + sum(q * rows[v]["arrival_bps"]["p50"] for v, q in got.items()) / filled, ceiling) if fitted else walk
                    tail = (min(walk + sum(q * rows[v]["arrival_bps"]["p95"] for v, q in got.items()) / filled, ceiling) if fitted else ceiling) - expected
                    residual = max(1.0 - filled * n / quantity, 0.0) + interval * (n - 1) / (2.0 * deadline)
                    slowest = max((float(lat.get(v, 0.0)) if isinstance(lat, dict) else float(lat)) for v in got)
                    miss = 1.0 if (n - 1) * interval + slowest > deadline + 1e-12 else 0.0
                    risk = {} if unit is None else {"residual_bps": residual * unit, "deadline_bps": miss * unit * grow}     # 10 Dec (plan, "The decision objective"): priced in bps
                    j = float(w.get("cost", 1.0)) * expected + float(w["tail"]) * tail + float(w["residual"]) * risk.get("residual_bps", residual) + float(w["deadline"]) * risk.get("deadline_bps", miss)
                    unknown = {} if fitted or not float(w.get("unknown_term_bps", 0.0)) > 0 else {"unknown_penalty_bps": float(w.get("cost", 1.0)) * float(w["unknown_term_bps"])}
                    j += unknown.get("unknown_penalty_bps", 0.0)          # 8 Dec gap: with no fitted arrival row the arrival term is unknown, priced at unknown_term_bps (ASSUMED; absent or 0 = as before)
                    cands.append({**c, **unknown, **risk, "eligible": True, "pieces": {v: round(q * n, 12) for v, q in got.items()}, "filled": round(filled * n, 12), "walk_bps": walk, "expected_cost_bps": expected,
                                  "ceiling_bps": ceiling, "tail_bps": tail, "tail_basis": "FITTED" if fitted else "BOUND", "residual_share": residual, "p_miss_deadline": miss, "j_bps": j,
                                  "assumed": ("the book refills between chunks; " if n > 1 else "") + "P(miss the deadline) from timing only"})
        cands.sort(key=lambda c: (0, c["j_bps"], -c["filled"], len(c["pieces"]), c["name"]) if c["eligible"] else (1, 0.0, 0.0, 0, c["name"]))
        ok = [c for c in cands if c["eligible"]]
        if not ok:
            why = "no eligible candidate (" + ("every hedge venue was dropped or has no book" if not cands else "no level inside any cap") + "): the caller falls back to the fixed pair"
        elif len(ok) == 1:
            why = f"{ok[0]['name']} is the only eligible candidate (J {ok[0]['j_bps']:.4f} bps)"
        else:
            why = f"{ok[0]['name']} has the lowest J ({ok[0]['j_bps']:.4f} bps); next {ok[1]['name']} ({ok[1]['j_bps']:.4f} bps), {ok[1]['j_bps'] - ok[0]['j_bps']:.4f} bps worse"
        choice = {"plan_choice": {"schema": HEDGE_PLAN_SCHEMA, "side": side, "quantity": float(quantity), "reference_price": ref, "weights": dict(w), "deadline_s": deadline,
                                  "chunk_interval_s": interval, "dropped": {v: list(r) for v, r in sorted(dropped.items())}, "candidates": cands, "chosen": ok[0]["name"] if ok else None,
                                  "margin_bps": ok[1]["j_bps"] - ok[0]["j_bps"] if len(ok) > 1 else None, "why": why, **({"risk_pricing": priced} if priced is not None else {})}}
        fixed_hedge = plans.get("fixed_hedge")
        if fixed_hedge is not None:
            # 7c and 7e: what the plan means for the pair that trades. This build can apply a plan only when it is the fixed hedge venue alone, in one shot (its price cap); a winner that needs
            # another venue or chunks, and no winner at all, fall back to the fixed pair (route_fallback), which must itself be usable now. The chooser never stops a hedge: it reduces risk.
            top = ok[0] if ok else None
            failure = "NO_ELIGIBLE_PLAN" if top is None else "PLAN_NEEDS_CHUNKS" if top["chunks"] > 1 else "" if set(top["pieces"]) == {fixed_hedge} else "PLAN_NEEDS_OTHER_VENUES"
            # 9 Dec (Tokyo Step 8a, 30 Oct stressed enforce crashed twice with KeyError 'reasons'): the fixed pair's entry names why its hedge venue is not usable now, as rank_routes does
            fixed_ok = any(v.venue == fixed_hedge for v in scored)
            fixed_why = [] if fixed_ok else ([f"DROPPED:{r}" for r in dropped[fixed_hedge]] if fixed_hedge in dropped
                                             else ["NO_BOOK"] if any(v.venue == fixed_hedge for v in usable) else ["NOT_AVAILABLE"])
            choice["plan_choice"]["on_fixed_pair"] = route_fallback({"rest": maker_venue, "hedge": fixed_hedge} if top is not None else None, failure,
                                                                    {"rest": maker_venue, "hedge": fixed_hedge, "eligible": fixed_ok, "reasons": fixed_why})
    if not usable:
        return {"pieces": {}, "unplaced": float(quantity), "excluded": excluded, "reason": "NO_HEDGE_VENUE", **choice}
    res = split_taker(side, quantity, usable)
    pieces, unplaced = {k: q for k, q in res.allocation.items() if q > 1e-12}, res.unfilled
    if rules is not None:
        sign = 1.0 if side == "buy" else -1.0
        touch = {v.venue: (v.levels[0][0] if v.levels else float("nan")) for v in usable}
        order = sorted((v.venue for v in usable if v.levels), key=lambda n: (sign * touch[n] * (1.0 + sign * next(u.taker_bps for u in usable if u.venue == n) / 1e4), n))
        if walk_cost:                                                     # SOR AND DESK ORDER (owner 5 Dec) part 2: the venue order is the book walk at the child's size (split_taker's own walk, fee in), not the touch
            walk = {n: a[0] for n, a in res.alternatives.items() if a[1] > 1e-12 and a[0] == a[0]}
            order = sorted(order, key=lambda n: (0 if n in walk else 1, sign * walk.get(n, 0.0), n))
        pieces, unplaced = _fit_split_to_rules(pieces, order, rules, touch, unplaced, {v.venue: v.max_notional for v in usable if math.isfinite(v.max_notional)})
    return {"pieces": pieces, "unplaced": unplaced, "excluded": excluded, "reason": "SPLIT" if len(pieces) > 1 else "ONE_VENUE",
            "average_effective_price": res.average_effective_price, **choice}


NON_RETRYABLE_SPLIT_FAILURES = frozenset({"margin_insufficient", "reduce_only_reject", "position_mode_reject", "min_order_value_reject", "reject_other", "unclassified", "venue_down"})


def settle_split_hedge(parent_qty: float, outcomes: dict[str, dict], *, correlation_groups: dict[str, str] | None = None, hedge_venues: list[str] | None = None, tolerance: float = 1e-9) -> dict:
    """D4: settle one split hedge. `outcomes` {venue: {"sent": q, "filled": q, "failure": "" | label}}. ONE parent residual: parent_qty less every venue's fill (the maker fill is hedged as a whole,
    never venue by venue). Correlated failures: a failed venue takes every venue of its correlation group out of the retry (the same cause would hit them: one cloud region, one clearing, one
    account); two or more venues failing with the same non-retryable label count as correlated even without groups. What is left is retried only on venues neither failed nor correlated with a
    failure; when none is left the residual goes to the unwind (on the resting venue). Returns {"filled", "residual", "action": HEDGED | RETRY | UNWIND, "retry_venues", "excluded": {venue: why},
    "correlated": bool}."""
    groups = correlation_groups or {}
    filled = sum(float(o.get("filled", 0.0)) for o in outcomes.values())
    residual = float(parent_qty) - filled
    failed = {v: str(o.get("failure") or "") for v, o in outcomes.items() if o.get("failure")}
    excluded: dict[str, str] = {v: f"FAILED:{why}" for v, why in failed.items()}
    failed_groups = {groups[v] for v in failed if v in groups}
    pool = list(hedge_venues) if hedge_venues is not None else list(outcomes)
    for v in pool:
        if v not in excluded and groups.get(v) in failed_groups:
            excluded[v] = f"CORRELATED:{groups[v]}"
    labels = [w for w in failed.values() if w in NON_RETRYABLE_SPLIT_FAILURES]
    same_cause = len(labels) >= 2 and len(set(labels)) == 1
    correlated = bool(failed_groups) or same_cause
    if same_cause:
        for v in pool:
            excluded.setdefault(v, f"CORRELATED_SAME_CAUSE:{labels[0]}")
    retry = [v for v in pool if v not in excluded]
    if residual <= tolerance:
        action = "HEDGED"
    elif retry:
        action = "RETRY"
    else:
        action = "UNWIND"
    return {"filled": filled, "residual": max(residual, 0.0), "over_hedged": max(-residual, 0.0), "action": action, "retry_venues": retry if action == "RETRY" else [], "excluded": excluded,
            "correlated": correlated}


# B3: the route decision record. Every input is copied in as of the decision (no later lookup), and each record carries the hash of the previous one: a changed, removed or reordered record
# breaks `verify_route_chain`. This is TAMPER-EVIDENT, not tamper-proof (whoever can rewrite the whole file can rewrite the chain).
ROUTE_RECORD_SCHEMA = "route_decision/1"
ROUTE_CHAIN_GENESIS = "0" * 64


def _canonical(obj) -> str:
    return _json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def route_record(seq: int, ts_ns: int, decision: dict, inputs: dict, versions: dict, prev_hash: str) -> dict:
    """One record: seq, decision time, the decision (rank_routes output), the as-of inputs (states and costs as plain data), model and config versions, prev_hash and this record's hash."""
    body = {"schema": ROUTE_RECORD_SCHEMA, "seq": int(seq), "ts_ns": int(ts_ns), "decision": decision, "inputs": inputs, "versions": versions, "prev_hash": prev_hash}
    return {**body, "hash": _hashlib.sha256(_canonical(body).encode()).hexdigest()}


def verify_route_chain(records: list[dict]) -> dict:
    """{"ok", "records", "first_bad_seq", "why"}: every hash recomputes from its record and links to the previous one, starting at the genesis hash, seq 0, 1, 2, ... A TRUNCATED marker
    (a record with "truncated": true) may only be last."""
    prev = ROUTE_CHAIN_GENESIS
    for i, rec in enumerate(records):
        if rec.get("truncated"):
            if i != len(records) - 1:
                return {"ok": False, "records": len(records), "first_bad_seq": i, "why": "TRUNCATED marker before the end"}
            continue
        body = {k: v for k, v in rec.items() if k != "hash"}
        if rec.get("seq") != i:
            return {"ok": False, "records": len(records), "first_bad_seq": i, "why": "seq out of order (a record was removed or moved)"}
        if rec.get("prev_hash") != prev:
            return {"ok": False, "records": len(records), "first_bad_seq": i, "why": "prev_hash does not link"}
        if _hashlib.sha256(_canonical(body).encode()).hexdigest() != rec.get("hash"):
            return {"ok": False, "records": len(records), "first_bad_seq": i, "why": "hash does not recompute (the record was changed)"}
        prev = rec["hash"]
    return {"ok": True, "records": len(records), "first_bad_seq": None, "why": ""}


def reproduce_route_decision(record: dict) -> dict:
    """Re-run rank_routes from the record's own inputs alone (no later data): used to prove the record reproduces its decision."""
    inp = record["inputs"]
    states = [VenueRoleState(**{**s, "sources": tuple(map(tuple, s.get("sources", ())))}) for s in inp["states"]]
    costs = [RouteCost(c["rest"], c["hedge"], dict(c["terms"]), dict(c.get("sources", {}))) for c in inp["costs"]]
    out = rank_routes(states, costs, fixed=tuple(inp["fixed"]), not_evaluable_passes=tuple(inp.get("not_evaluable_passes", ())))
    hp = inp.get("hedge_plan")
    if hp is not None:                                            # Step 7b: the plan choice of a hedge, from the record's own books, rules and plan settings
        takers = [TakerVenue(v["venue"], True, float(v["taker_bps"]), tuple((float(p), float(q)) for p, q in v["levels"]), float("inf") if v.get("max_notional") is None else float(v["max_notional"]))
                  for v in hp["venues"]]
        out = {**out, "plan_choice": split_hedge(hp["maker_venue"], hp["maker_instrument"], hp["side"], float(hp["quantity"]), takers, None, {v: tuple(r) for v, r in hp["rules"].items()},
                                                 plans=hp["plans"])["plan_choice"]}
    return out


# ---- Phase 3 C5 (owner decisions 4 and 6, 21 Nov): the hedge schedule, PURE, beside the split functions. Nothing in a session calls it: the session runtime runs `fast` only (scheduled slices in the
# OMS are NOT APPROVED). The harness (new_backtest.hedge_schedule_study) evaluates schedules with it. The parameters are the caller's arguments, not profile keys (no number is invented in a profile).
HEDGE_POLICY_SCHEDULES = ("fast", "capped_chunks", "slices")      # the modes the OMS hedge path runs (unchanged); parent / twap / vwap (SOR 5 Dec) are called by the parent code only
SCHEDULE_MODES = HEDGE_POLICY_SCHEDULES + ("parent", "twap", "vwap")
# SOR AND DESK ORDER (owner 5 Dec) part 2: mode `parent` cuts a PARENT order into increments. Each increment is the smallest of the child caps (owner: child band, venue max, margin room, 10% of printed
# volume, 10% of depth inside the price cap); the two market caps are passed raw and taken at CHILD_MARKET_SHARE. Keys of `child_caps`:
PARENT_CHILD_CAPS = ("band", "venue_max", "margin_room", "printed_volume", "depth_in_cap")
CHILD_MARKET_SHARE = {"printed_volume": 0.10, "depth_in_cap": 0.10}


def _lot_split(total: float, weights: list[float], lot: float) -> list[float]:
    """Split `total` (a whole number of lots) by `weights` into lot multiples that sum exactly to `total`: largest remainder."""
    lots = round(total / lot)
    if abs(lots * lot - total) > 1e-9 * max(1.0, total):
        raise ValueError(f"quantity {total} is not a whole number of lots of {lot}")
    s = sum(weights)
    raw = [lots * w / s for w in weights]
    base = [math.floor(r + 1e-12) for r in raw]
    left = lots - sum(base)
    for i in sorted(range(len(raw)), key=lambda i: (-(raw[i] - base[i]), i))[:left]:
        base[i] += 1
    return [b * lot for b in base]


def hedge_schedule(quantity: float, mode: str = "fast", *, lot: float, min_qty: float = 0.0, chunk_qty: float | None = None, chunk_interval_s: float = 0.0,
                   slices: int | None = None, horizon_s: float | None = None, kappa_h: float = 0.0, child_caps: dict | None = None,
                   expiry_s: float | None = None, volume_profile: list[float] | tuple[float, ...] | None = None, jitter_seed: int | None = None,
                   time_jitter: float = 0.2, size_jitter: float = 0.1, bucket_s: float | None = None, phase_s: float = 0.0) -> list[tuple[float, float]]:
    """[(offset_s, qty)] for one hedge of `quantity` (lot multiples that sum exactly to it; a piece below `min_qty` is merged into the NEXT piece, the last into the previous one).
    fast: [(0, quantity)], today's single hedge. capped_chunks: pieces of `chunk_qty` (the last takes the rest), one every `chunk_interval_s`. slices: `slices` pieces over `horizon_s`, piece i at
    i * horizon_s / slices, sized from the trajectory x_i = Q sinh(kappa_h (1 - i/N)) / sinh(kappa_h) (linear, x_i = Q (1 - i/N), at kappa_h 0): an AC-SHAPED trajectory with kappa_h set by the
    caller, not Almgren-Chriss fitted from risk aversion, volatility and impact. Pure.
    parent (owner 5 Dec part 2): increments of the child size = min over `child_caps` (PARENT_CHILD_CAPS; printed_volume and depth_in_cap at CHILD_MARKET_SHARE), floored to the lot, one every
    `chunk_interval_s`, while the send time is inside `horizon_s` (the parent's time to expiry). Unlike the other modes the pieces may sum to LESS than `quantity`: what does not fit before the
    expiry is the parent's remainder (reported, never sent). A child size below `min_qty` (the child band's floor) gives no piece: [].
    twap / vwap (owner 5 Dec part 7; built to requirements_checklist row SCHEDULED, Ariel's section 7 not read): over min(horizon_s, expiry_s), so a schedule never runs past the signal's expiry;
    twap = `slices` equal pieces, piece i at i * H / slices; vwap = one piece per bucket of `volume_profile` (the expected volume per bucket, from EARLIER data only: the caller's), sized in
    proportion to it, bucket i at i * H / len(profile). The pieces sum exactly to `quantity`; what is unfilled at the deadline is the caller's IOC_CAPPED remainder.
    twap with `jitter_seed` (owner 5 Dec part 7 fix, Ariel 7.1): each slice's time moves by up to +-`time_jitter` of one slice interval and its size by up to +-`size_jitter`, drawn from a LOCAL
    random.Random(jitter_seed) (never the module's random: no other seeded path moves), so replay and live draw the same schedule. Offsets stay in [0, H) and in order; the sum stays exact.
    vwap with `bucket_s` (owner 6 Dec rethink, Ariel 7.2): the profile's buckets are UTC clock buckets and the window starts `phase_s` into the first one; piece i starts at that bucket's start
    (max(0, i * bucket_s - phase_s)) and is weighted by the part of the bucket inside the window, so the schedule, the profile and the live-volume cap use the same buckets. The profile must hold
    exactly the buckets the window touches. Absent: bucket i at i * H / len(profile), as before."""
    if mode not in SCHEDULE_MODES:
        raise ValueError(f"schedule mode must be one of {SCHEDULE_MODES}, not {mode!r}")
    if not quantity > 0 or not lot > 0:
        raise ValueError("quantity and lot must be > 0")
    if mode == "fast":
        _lot_split(quantity, [1.0], lot)
        return [(0.0, quantity)]
    if mode == "parent":
        caps = dict(child_caps or {})
        if not caps or set(caps) - set(PARENT_CHILD_CAPS) or horizon_s is None or horizon_s < 0 or chunk_interval_s <= 0:
            raise ValueError(f"parent needs child_caps (keys of {PARENT_CHILD_CAPS}), horizon_s >= 0 and chunk_interval_s > 0")
        size = min(float(v) * CHILD_MARKET_SHARE.get(k, 1.0) for k, v in caps.items())
        size = math.floor(min(size, quantity) / lot + 1e-9) * lot
        if size <= 0 or size < min_qty - 1e-12:
            return []
        out, left, t = [], quantity, 0.0
        while left >= size - 1e-12 and t <= horizon_s + 1e-12:
            out.append((t, round(size / lot) * lot))
            left -= size
            t += chunk_interval_s
        last = math.floor(left / lot + 1e-9) * lot                    # the last part-size increment, if it is still inside the band floor and the horizon
        if last > 1e-12 and last >= min_qty - 1e-12 and t <= horizon_s + 1e-12:
            out.append((t, round(last / lot) * lot))
        return out
    if mode in ("twap", "vwap"):
        if horizon_s is None or horizon_s < 0 or (expiry_s is not None and expiry_s < 0):
            raise ValueError(f"{mode} needs horizon_s >= 0 (and expiry_s >= 0 when given)")
        h = horizon_s if expiry_s is None else min(horizon_s, expiry_s)
        if mode == "twap":
            if not slices or slices < 1:
                raise ValueError("twap needs slices >= 1")
            weights, n = [1.0] * slices, slices
            if jitter_seed is not None:
                if not (0.0 <= time_jitter < 0.5 and 0.0 <= size_jitter < 1.0):
                    raise ValueError("twap jitter needs 0 <= time_jitter < 0.5 and 0 <= size_jitter < 1")
                rng = random.Random(jitter_seed)
                draws = [(rng.uniform(-1.0, 1.0), rng.uniform(-1.0, 1.0)) for _ in range(n)]
                mean_b = sum(b for _a, b in draws) / n                    # zero-mean size draws, scaled back inside [-1, 1]: the weights average 1, so no slice moves past +-size_jitter
                cs = [b - mean_b for _a, b in draws]
                top = max((abs(c) for c in cs), default=0.0)
                weights = [1.0 + size_jitter * (c / top if top > 1.0 else c) for c in cs]
                step = h / n
                offsets = [min(max(0.0, (i + time_jitter * a) * step), max(0.0, h - 1e-9)) if i else 0.0 for i, (a, _b) in enumerate(draws)]
            else:
                offsets = [i * h / n for i in range(n)]
        else:
            prof = [float(x) for x in (volume_profile or ())]
            if not prof or any(x < 0 for x in prof) or sum(prof) <= 0:
                raise ValueError("vwap needs a volume_profile of non-negative numbers with a positive sum")
            n = len(prof)
            if bucket_s is None:
                weights, offsets = prof, [i * h / n for i in range(n)]
            else:
                if not bucket_s > 0 or not 0.0 <= phase_s < bucket_s:
                    raise ValueError("vwap bucket_s must be > 0 and 0 <= phase_s < bucket_s")
                need = max(1, math.ceil((phase_s + h) / bucket_s - 1e-9))
                if n != need:
                    raise ValueError(f"vwap with bucket_s needs one share per bucket the window touches: {need}, got {n}")
                offsets = [max(0.0, i * bucket_s - phase_s) for i in range(n)]
                weights = [w * max(0.0, min(h, (i + 1) * bucket_s - phase_s) - offsets[i]) / bucket_s for i, w in enumerate(prof)]
                if sum(weights) <= 0:
                    raise ValueError("vwap needs a positive expected volume inside the window")
        keep = [i for i, w in enumerate(weights) if w > 0]            # an empty bucket gets no piece
        weights, offsets = [weights[i] for i in keep], [offsets[i] for i in keep]
    elif mode == "capped_chunks":
        if chunk_qty is None or not chunk_qty > 0 or chunk_interval_s < 0:
            raise ValueError("capped_chunks needs chunk_qty > 0 and chunk_interval_s >= 0")
        n = max(1, math.ceil(quantity / chunk_qty - 1e-12))
        weights = [min(chunk_qty, quantity - i * chunk_qty) for i in range(n)]
        offsets = [i * chunk_interval_s for i in range(n)]
    elif mode == "slices":
        if not slices or slices < 1 or horizon_s is None or horizon_s < 0 or kappa_h < 0:
            raise ValueError("slices needs slices >= 1, horizon_s >= 0 and kappa_h >= 0")
        traj = [(1 - i / slices) if kappa_h == 0 else math.sinh(kappa_h * (1 - i / slices)) / math.sinh(kappa_h) for i in range(slices + 1)]
        weights = [traj[i] - traj[i + 1] for i in range(slices)]
        offsets = [i * horizon_s / slices for i in range(slices)]
    qtys = _lot_split(quantity, weights, lot)
    pieces = [[o, q] for o, q in zip(offsets, qtys)]
    merged: list[list[float]] = []
    carry = 0.0
    for o, q in pieces:                                   # a piece below the minimum (or zero) goes into the next piece
        q += carry
        if q < min_qty - 1e-12 or q <= 0:
            carry = q
            continue
        merged.append([o, q])
        carry = 0.0
    if carry > 0:
        if merged:
            merged[-1][1] += carry
        else:
            merged.append([0.0, carry])
    return [(float(o), round(q / lot) * lot) for o, q in merged]


def schedule_urgency(schedule: list[tuple[float, float]], elapsed_s: float, filled_qty: float) -> str:
    """Owner 5 Dec part 7 fix (Ariel 7.1 / 4.2): where a parent stands against its schedule [(offset_s, qty)]. due = the quantity of every piece with offset <= elapsed_s.
    behind: more than one slice short (due - filled > the largest piece due so far) -> the caller's IOC_CAPPED to the price cap; ahead: filled beyond what is due -> pause;
    on_schedule otherwise -> post-only. Pure."""
    due_pieces = [q for o, q in schedule if o <= elapsed_s + 1e-9]
    due = sum(due_pieces)
    if filled_qty > due + 1e-9:
        return "ahead"
    if due_pieces and due - filled_qty > max(due_pieces) + 1e-9:
        return "behind"
    return "on_schedule"


# ---- Optimal-execution note of 8 Dec, Step S1 (switch sor.parent.algo.adaptive: off | shadow | enforce, default off): the speed of a parent, re-solved at each slice. Pure; the session
# (_sor_adaptive) supplies the inputs and records them.
ADAPTIVE_MODES = ("off", "shadow", "enforce")
# sor.parent.algo.adaptive_settings (shadow / enforce only). Required: risk_basis outright | gap (amendment a: pair parents gap, hedge legs outright); normal_horizon_s (T0), eta0 and sigma0
# (amendment c: lambda = 3 eta0 / (sigma0^2 T0^2), never typed in; eta0 and sigma0 the medians of the fit days, in ADAPTIVE_UNITS); label (who set them, when, from which days).
ADAPTIVE_SETTINGS_REQUIRED = ("risk_basis", "normal_horizon_s", "eta0", "sigma0", "label")
ADAPTIVE_SETTINGS_OPTIONAL = ("kappa_tau_max", "change_band", "delta", "eta_source", "flow_y", "dt_s", "min_notional_usd", "max_children", "own_refill_tau_s", "fixed_inputs",
                              "risk_source", "risk_table", "depth_form", "cross_venue",       # N4 a, c, e (10 Dec; absent = today)
                              "path",                                                         # G1d (12 Dec): exact = the exact path (adaptive_child); absent = the sinh path
                              "sigma0_basis", "eta0_basis")                                                     # G8 (11 Dec): the basis eta0 was measured on (eta0_basis_problem, adaptive_basis_check)
ADAPTIVE_RISK_BASES = ("outright", "gap")
ADAPTIVE_ETA_SOURCES = ("book", "flow", "book_fit")                 # N4c (10 Dec): book_fit = the book walk inside the displayed book, N3a's depth form only past it (depth_form_eta)
ADAPTIVE_RISK_SOURCES = ("settings", "measured")                     # N4a (10 Dec): settings = today (the live 30 s sigma); measured = adaptive_settings.risk_table (measured_waiting_sigma)
LIQUIDITY_TIMING_KEYS = ("g", "m_min", "m_max", "half_life_s", "jump_band", "label")   # N4b (10 Dec), sor.parent.algo.liquidity_timing; optional eta_normal (default eta0)
DELAY_DRIFT_MODES = ("off", "record", "use")                         # N4d (10 Dec), sor.parent.algo.delay_drift.mode
# G8 (Block G, 11 Dec): eta0_basis = the basis eta0 (and sigma0) was measured on. book_eta is proportional to dt and depends on the quantity walked, so lambda = 3 eta0 / (sigma0^2 T0^2) gives
# T* = T0 only when eta is measured on the same basis as eta0. side = the side of the book WALKED (bid | ask; both = pooled over both sides), not buy or sell: a pair buy parent's hedge walks
# bids, a one-leg buy walks asks, a hedge leg walks either (per maker fill). days = the dates (YYYY-MM-DD) of the fit.
ETA0_BASIS_REQUIRED = ("dt_s", "venue", "side", "quantity_rule", "days")
ETA0_BASIS_SIDES = ("bid", "ask", "both")
SIGMA0_BASES = ("outright", "gap")            # owner 12 Dec: the risk sigma0 measured: one venue's mid, or the cross-venue gap
NONLINEAR_PATH_NOTE = "sinh path, non-linear horizon"


def eta0_basis_problem(basis) -> str:
    """G8 (11 Dec): what is wrong with an eta0_basis block ("" when it is well formed): {dt_s > 0, venue (a name), side bid | ask | both (the book side walked), quantity_rule (how the
    walked quantity was chosen, text), days (a non-empty list of YYYY-MM-DD dates of the fit)}. Pure."""
    if not isinstance(basis, dict) or set(basis) != set(ETA0_BASIS_REQUIRED):
        return f"eta0_basis must hold exactly {ETA0_BASIS_REQUIRED}"
    dt = basis["dt_s"]
    if isinstance(dt, bool) or not isinstance(dt, (int, float)) or not math.isfinite(float(dt)) or not float(dt) > 0:
        return "eta0_basis.dt_s must be a number of seconds > 0 (the slice interval of the run eta0 was measured on)"
    if not isinstance(basis["venue"], str) or not basis["venue"].strip():
        return "eta0_basis.venue must be a venue name"
    if basis["side"] not in ETA0_BASIS_SIDES:
        return f"eta0_basis.side must be one of {ETA0_BASIS_SIDES} (the side of the book walked)"
    if not isinstance(basis["quantity_rule"], str) or not basis["quantity_rule"].strip():
        return "eta0_basis.quantity_rule must say how the walked quantity was chosen"
    days = basis["days"]
    if not isinstance(days, (list, tuple)) or not days or not all(isinstance(d, str) and len(d) == 10 and d[4] == "-" and d[7] == "-" and d.replace("-", "").isdigit() for d in days):
        return "eta0_basis.days must be a non-empty list of YYYY-MM-DD dates"
    return ""


def adaptive_basis_check(basis: dict | None, *, sigma0_basis: str | None, risk_basis: str, dt_s: float, venues, side: str, delta: float = 1.0, eta_source: str = "book",
                         path: str | None = None) -> dict:
    """G8 and G1e (Block G, 11 Dec): compare the stated eta0 basis with the controller's own (its decision interval dt_s, the venue(s) its eta is walked on, the book side it walks: bid | ask |
    both, where both = a hedge leg, which walks either side) and say whether enforce may run. Returns {"check": "matches" | "eta0 basis not stated" | "mismatch", "mismatch": [...], "own": {...},
    "path": "sinh" | NONLINEAR_PATH_NOTE, "sigma0_check": "matches" | why not, "enforce_refusal": "" or why}. A basis side "both" (pooled) matches either side; an own side "both" (a hedge leg)
    is matched only by "both": the hedge checks at start pass "both", so a one-sided basis never enforces there (owner 12 Dec). sigma0_basis (SIGMA0_BASES, owner 12 Dec) is the risk sigma0
    measured, risk_basis the risk this controller carries: lambda = 3 eta0 / (sigma0^2 T0^2) is at the normal horizon only when they are the same.
    Enforce is refused when either basis is absent or differs (G8b/c), and when delta != 1 or eta_source is book_fit (G1e: the code's path is the sinh path, exact only for linear impact; the
    exact non-linear path is measured first, G1). `path` exact (G1d, 12 Dec; the parent block only) lifts the refusal for delta, not for book_fit. Pure."""
    vs = sorted({str(v).upper() for v in venues if v})
    own = {"dt_s": float(dt_s), "venues": vs, "side": side}
    nonlinear = (float(delta) != 1.0 and path != "exact") or eta_source == "book_fit"
    out = {"own": own, "path": NONLINEAR_PATH_NOTE if nonlinear else path or "sinh", "mismatch": []}
    if basis is None:
        out["check"] = "eta0 basis not stated"
    else:
        bdt = float(basis["dt_s"])
        if abs(bdt - own["dt_s"]) > 1e-9 * max(1.0, abs(bdt)):
            out["mismatch"].append(f"dt_s {bdt:g} (basis) vs {own['dt_s']:g} (controller): book eta is proportional to dt")
        bv = str(basis["venue"]).upper()
        if not vs or any(v != bv for v in vs):
            out["mismatch"].append(f"venue {bv} (basis) vs {','.join(vs) or 'unknown'} (controller)")
        if basis["side"] != "both" and basis["side"] != side:
            out["mismatch"].append(f"side {basis['side']} (basis) vs {side} (controller; the book side walked)")
        out["check"] = "mismatch" if out["mismatch"] else "matches"
    out["sigma0_check"] = ("sigma0 basis not stated" if sigma0_basis is None else "matches" if sigma0_basis == risk_basis else
                           f"sigma0 basis {sigma0_basis} (stated) vs {risk_basis} (controller)")
    why = []
    if out["check"] != "matches":
        why.append(out["check"] + ("" if not out["mismatch"] else ": " + "; ".join(out["mismatch"])))
    if out["sigma0_check"] != "matches":
        why.append(out["sigma0_check"])
    if nonlinear:
        why.append(f"{NONLINEAR_PATH_NOTE} (delta {float(delta):g}, eta_source {eta_source}): enforce waits on G1's measure of the exact path")
    out["enforce_refusal"] = "; ".join(why)
    return out
ADAPTIVE_UNITS = {"remaining": "base units", "time_left_s": "seconds", "dt_s": "seconds (time to the next decision)", "sigma": "price units per square root of a second",
                  "eta": "price units per unit, per unit of trading rate (base per second): c(q) x dt / q", "lambda": "one over the quote currency", "kappa": "one over seconds",
                  "T_star_s": "seconds", "child": "base units"}


NOT_STATED = "not stated"


def adaptive_estimates(st: dict, *, eta: float | None, eta_source: str, sigma: float | None, sigma_source: str, risk_basis: str, lam: float, own: dict, extras: dict | None = None) -> dict:
    """G3a (Block G, 11 Dec): the contract of every estimate one controller decision read: {name: {value, unit, source, fit_days, interval, status, basis}}. Record only: nothing reads it back.
    A live input (the book walk, the 30 s tracker) has status LIVE and no fit days. A setting carries what its block states; what the block does not state is NOT_STATED, never filled in here
    (today no settings block has a key for an interval). `own` = adaptive_basis_check's own basis (where the live eta was walked); `extras` = the parent's algo blocks (arrival_depth, delay_drift,
    liquidity_timing). Pure."""
    def row(value, unit, source, *, days=NOT_STATED, interval=NOT_STATED, status=NOT_STATED, basis=NOT_STATED):
        return {"value": value, "unit": unit, "source": source, "fit_days": days, "interval": interval, "status": status, "basis": basis}
    live = {"days": "none (live)", "interval": "none (live)", "status": "LIVE"}
    b = st.get("eta0_basis")
    days = list(b["days"]) if b else NOT_STATED
    s0 = {"risk_basis": st["sigma0_basis"]} if st.get("sigma0_basis") else NOT_STATED
    fixed, measured = bool(st.get("fixed_inputs")), st.get("risk_source") == "measured"
    df, rt, x = st.get("depth_form"), st.get("risk_table"), extras or {}
    out = {"eta0": row(st["eta0"], ADAPTIVE_UNITS["eta"], st["label"], days=days, basis=b or NOT_STATED),
           "sigma0": row(st["sigma0"], ADAPTIVE_UNITS["sigma"], st["label"], days=days, basis=s0),
           "lambda": row(lam, ADAPTIVE_UNITS["lambda"], "3 eta0 / (sigma0^2 T0^2)", days=days, basis={"normal_horizon_s": st["normal_horizon_s"]}),
           "eta": (row(eta, ADAPTIVE_UNITS["eta"], "settings eta0 (fixed_inputs)", days=days, basis=b or NOT_STATED) if fixed
                   else row(eta, ADAPTIVE_UNITS["eta"], f"depth_form: {df['source']}", status=df["status"], basis=own) if eta_source == "depth_form"
                   else row(eta, ADAPTIVE_UNITS["eta"], eta_source, basis=own, **live)),
           "sigma": (row(sigma, ADAPTIVE_UNITS["sigma"], "settings sigma0 (fixed_inputs)", days=days, basis=s0) if fixed
                     else row(sigma, ADAPTIVE_UNITS["sigma"], (rt or {}).get("source", "gap with no measured table: 0"), status=(rt or {}).get("status", NOT_STATED), basis={"risk_basis": risk_basis})
                     if measured else row(sigma, ADAPTIVE_UNITS["sigma"], sigma_source, basis={"risk_basis": risk_basis}, **live))}
    if df:
        out["depth_form"] = row({k: df[k] for k in ("b", "delta", "band_bps", "qd_max")}, "bps of price against Q/D (peak mid move b (Q/D)^delta)", df["source"], status=df["status"])
    if rt:
        out["risk_table"] = row({k: rt[k] for k in ("var_bps2_per_s", "half_life_s") if k in rt}, "bps^2 per second; seconds", rt["source"], status=rt["status"], basis={"risk_basis": risk_basis})
    if st.get("flow_y"):
        out["flow_y"] = row(st["flow_y"], "bps of price: Y sigma_daily (q/V)^delta", st["label"])
    if st.get("cross_venue"):
        cv = st["cross_venue"]
        out["cross_venue"] = row({k: v for k, v in cv.items() if k != "source"}, "maker-venue bps per bps of hedge-venue cost", cv["source"])
    for k, unit in (("arrival_depth", "arrival over decision depth"), ("delay_drift", "rate bps per second; per-fill bps"), ("liquidity_timing", "multiplier m settings")):
        if isinstance(x.get(k), dict):
            out[k] = row({n: v for n, v in x[k].items() if n != "label"}, unit, x[k]["label"])
    return out


def adaptive_child(remaining: float, time_left_s: float, dt_s: float, sigma: float | None, eta: float | None, lam: float | None, delta: float | None = 1.0, *,
                   kappa_tau_max: float | None = None, discrete: bool = True, lot: float = 0.0, min_child: float = 0.0, prev: dict | None = None,
                   change_band: float = 0.0, m: float = 1.0, drift: float = 0.0, path: str | None = None) -> dict:
    """Optimal-execution note of 8 Dec, Step S1: the speed of a parent, re-solved at every slice from where it stands (Almgren-Chriss used as feedback; only the first step is sent). Pure.
    kappa = sqrt(lambda sigma^2 / eta); the horizon is tau = min(T*, time left), T* = (3 delta eta X^(delta-1) / (lambda sigma^2))^(1/(1+delta)) (delta 1: sqrt(3 eta / (lambda sigma^2)); the
    concave form is the note's own derivation, checked only at delta 1). What should remain after this slice: x_next = x sinh(k (tau - dt)) / sinh(k tau), with k the DISCRETE urgency
    (cosh(k dt) = 1 + kappa^2 dt^2 / 2, amendment f) unless `discrete` is False; the child is x - x_next. At kappa 0 (lambda 0, or no volatility) the child is x dt / tau: the even split of what is
    left over the time left. A slice at or past the horizon takes the rest.
    Safety (the note's rules): any input missing, not a finite number, or out of range gives status "fallback" and no child (the caller keeps its fixed schedule; unknown is never zero).
    kappa x tau is clamped to `kappa_tau_max` (status note "clamped"); with `prev` ({"sigma", "eta", "kappa"} of the last slice) and `change_band` > 0 kappa is kept when sigma and eta each moved
    by less than that fraction (no flicker). The child is rounded to the nearest `lot` and never below `min_child` (minimum notional, lot and message budget, the caller's: amendment e/g) unless what is
    left is smaller, then it is all of it. Units: ADAPTIVE_UNITS (the caller keeps them consistent).
    N4 (10 Dec; both off at their defaults, the arithmetic then unchanged): `m` (liquidity timing, liquidity_multiplier) multiplies the child before the lot, except on the last decision
    (dt >= tau takes the rest); `drift` (delay drift "use") is a linear holding cost mu in price units per unit per second: the trajectory solves x'' = k^2 x + mu / (2 eta), so
    x(t) = [(X + c) sinh(k (tau - t)) + c sinh(k t)] / sinh(k tau) - c with c = mu / (2 eta k^2) (k tau ~ 0: x(t) = X (tau - t) / tau - mu t (tau - t) / (4 eta)), x_next clamped to [0, X].
    mu > 0 front-loads. T* is not changed by the drift.
    G1d (12 Dec; None = today, the arithmetic unchanged): `path` "exact" takes x_next from exact_path_rate over the whole time left, with no T* cut (T* is still returned). `eta` stays the book's
    straight line; the curve eta_d v^delta is set to agree with it at the average rate: eta_d = eta (x / time left)^(1 - delta) (ASSUMED, as G1c's table). Not with m, drift, kappa_tau_max or
    change_band (the session refuses them together). A deadline too long against the risk to solve: "fallback"."""
    out = {"status": "fallback", "units": ADAPTIVE_UNITS}
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
    named = {"remaining": remaining, "time_left_s": time_left_s, "dt_s": dt_s, "sigma": sigma, "eta": eta, "lambda": lam, "delta": delta, **({"m": m} if m != 1.0 else {}),
             **({"drift": drift} if drift else {})}
    missing = [k for k, v in named.items() if not num(v)]
    if missing:
        return {**out, "reason": "missing or not a number: " + ", ".join(missing)}
    x, left, dt, sigma, eta, lam, delta = (float(v) for v in (remaining, time_left_s, dt_s, sigma, eta, lam, delta))
    bad = [n for n, ok in (("remaining", x > 0), ("time_left_s", left > 0), ("dt_s", dt > 0), ("sigma", sigma >= 0), ("eta", eta > 0), ("lambda", lam >= 0), ("delta", 0 < delta <= 1),
                           ("m", float(m) > 0), ("drift", float(drift) >= 0))
           if not ok]
    if bad:
        return {**out, "reason": "out of range: " + ", ".join(bad)}
    if path is not None and path not in ADAPTIVE_PATHS:
        return {**out, "reason": f"path must be one of {ADAPTIVE_PATHS}"}
    risk = lam * sigma * sigma
    kappa = math.sqrt(risk / eta)
    t_star = (3.0 * delta * eta * x ** (delta - 1.0) / risk) ** (1.0 / (1.0 + delta)) if risk > 0 else math.inf
    notes = []
    if prev and change_band > 0 and num(prev.get("kappa")) and all(num(prev.get(k)) and prev[k] > 0 for k in ("sigma", "eta")):
        if abs(sigma / prev["sigma"] - 1.0) < change_band and abs(eta / prev["eta"] - 1.0) < change_band:
            kappa, notes = float(prev["kappa"]), notes + ["held: sigma and eta inside the change band"]
    tau = left if path == "exact" else min(t_star, left)
    if kappa_tau_max is not None and kappa * tau > kappa_tau_max:
        kappa, notes = kappa_tau_max / tau, notes + [f"clamped: kappa x tau {kappa * tau:.6g} > {kappa_tau_max:g}"]
    k = math.acosh(1.0 + kappa * kappa * dt * dt / 2.0) / dt if discrete else kappa
    if dt >= tau:
        x_next = 0.0
    elif path == "exact":                                              # G1d: the exact path (docstring)
        try:
            x_next = exact_path_rate(x, left, dt, sigma, eta * (x / left) ** (1.0 - delta), lam, delta, steps=1)["path"][1]
        except ValueError as e:
            return {**out, "reason": str(e)}
    elif drift:                                                       # N4d use: the trajectory with a linear holding cost (docstring)
        mu = float(drift)
        if k * tau < 1e-9:
            x_next = x * (tau - dt) / tau - mu * dt * (tau - dt) / (4.0 * eta)
        else:
            c = mu / (2.0 * eta * k * k)
            x_next = ((x + c) * math.sinh(k * (tau - dt)) + c * math.sinh(k * dt)) / math.sinh(k * tau) - c
        x_next = min(max(x_next, 0.0), x)
        notes = notes + [f"delay drift used: mu {mu:.6g} price units per unit per second"]
    elif k * tau < 1e-9:
        x_next = x * (tau - dt) / tau
    else:
        x_next = x * math.sinh(k * (tau - dt)) / math.sinh(k * tau)
    child = x - x_next
    if m != 1.0 and dt < tau:                                         # N4b: the liquidity multiplier; never on the last decision (it takes the rest)
        child, notes = min(child * float(m), x), notes + [f"liquidity timing m {float(m):.6g}"]
    if lot > 0:                                                       # to the NEAREST lot: a floor would lag the path by half a lot a slice on average and push it all into the last slice
        child = math.floor(child / lot + 0.5) * lot
    if min_child > 0 and child < min_child - 1e-12:
        child, notes = min(min_child, x), notes + ["raised to the minimum child" if x >= min_child - 1e-12 else "what is left is below the minimum child: all of it"]
    child = min(round(child, 12), x)
    return {**out, "status": "ok", "kappa": kappa, "k_discrete": k, "T_star_s": t_star, "tau_s": tau, "kappa_tau": kappa * tau, "x_next": x_next, "child": child, "notes": notes,
            "inputs": {"remaining": x, "time_left_s": left, "dt_s": dt, "sigma": sigma, "eta": eta, "lambda": lam, "delta": delta}}


# ---- Block G, 12 Dec (G1a, G1d; switch sor.parent.algo.adaptive_settings.path: exact; absent = the sinh path): the exact path at delta below 1
ADAPTIVE_PATHS = ("exact",)


def exact_path_rate(x: float, time_left_s: float, dt_s: float, sigma: float, eta: float, lam: float, delta: float, steps: int | None = None) -> dict:
    """G1a: the exact path of the note's problem, minimise the integral of eta v^(1 + delta) + lam sigma^2 x^2 with all of x sent in time_left_s. Its first integral (Beltrami) gives the rate
    v(x) = ((lam sigma^2 x^2 + c) / (delta eta))^(1 / (1 + delta)), c > 0 the one constant for which the integral of dx / v(x) from 0 to x is the time left. With a = lam sigma^2 and
    x = sqrt(c / a) sinh(s) that integral is sqrt(c / a) (delta eta / c)^(1 / (1 + delta)) I(S), I(S) = integral of cosh(s)^((delta - 1) / (1 + delta)) from 0 to S, sinh(S) = x sqrt(a / c):
    smooth, and at delta 1 I(S) = S, the sinh path. S is found by bisection (c falls as S rises), each later position the same way from the time then left.
    Returns {"c", "rate0", "path": what is left at 0, dt, 2 dt, ... and the end, "children"}; the last slice is shorter when dt does not divide the time left. `steps` stops after that many
    positions (the controller needs one). eta is the price of v^delta, not the book's straight line. No risk: the even rate, c None. Pure."""
    import numpy as np
    X, H, a = float(x), float(time_left_s), float(lam) * float(sigma) ** 2
    if not (X > 0 and H > 0 and dt_s > 0 and eta > 0 and 0 < delta <= 1 and a >= 0 and math.isfinite(X * H * a * eta)):
        raise ValueError("exact_path_rate needs x, time_left_s, dt_s, eta > 0, lam sigma^2 >= 0 and 0 < delta <= 1")
    n = max(1, math.ceil(H / dt_s - 1e-9))
    left = ([H - i * dt_s for i in range(n)] + [0.0])[:None if steps is None else steps + 1]
    if a == 0.0:
        path, c, rate0 = [X * h / H for h in left], None, X / H
    else:
        p, e = 1.0 / (1.0 + delta), (delta - 1.0) / (1.0 + delta)
        nodes, weights = np.polynomial.legendre.leggauss(24)

        def integral(s):                                                 # Gauss-Legendre on panels no wider than 1: the integrand is smooth on that scale
            m = max(1, math.ceil(s)); w = s / m
            u = (np.arange(m)[:, None] + (nodes + 1.0) / 2.0) * w
            return float((np.cosh(u) ** e @ weights).sum() * w / 2.0)

        def bisect(f, lo, hi):                                           # f rises; its root to the last bit
            while True:
                mid = (lo + hi) / 2.0
                if mid <= lo or mid >= hi:
                    return mid
                lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
        duration = lambda s: (delta * eta / a) ** p * (math.sinh(s) / X) ** (2.0 * p - 1.0) * integral(s)      # the docstring's integral, powers of sinh(s) / X put together (no overflow)
        hi = 1.0
        while duration(hi) < H:
            hi *= 2.0
            if hi > 700.0:
                raise ValueError("exact_path_rate: the deadline is too long against the risk (sinh overflows)")
        S = bisect(lambda s: duration(s) - H, 1e-12, hi)
        c = a * (X / math.sinh(S)) ** 2
        whole = integral(S)
        path = [X] + [X * math.sinh(bisect(lambda s, h=h: integral(s) - whole * h / H, 0.0, S)) / math.sinh(S) if h > 0 else 0.0 for h in left[1:]]
        rate0 = ((a * X * X + c) / (delta * eta)) ** p
    return {"c": c, "rate0": rate0, "path": path, "children": [u - v for u, v in zip(path, path[1:])]}


def book_eta(levels, q: float, dt_s: float, ratio: float = 1.0) -> dict:
    """S1 step 5 / amendment d: eta from a book walk, in price units per unit, per unit of trading rate (ADAPTIVE_UNITS). `levels` = [(price, quantity)] of the side a take consumes, best first, already
    consolidated over the venues the router can reach and net of our own unrefilled takes (the caller's). A linear book with density rho (units per price unit) costs q / (2 rho) per unit to take q,
    so c(q) dt / q = dt / (2 rho). rho = the quantity ahead of the first level the walk of q does not reach, over that level's distance from the touch (a book shorter than q: all of it over the last
    level's distance, status "short"). Fewer than two price levels, or no quantity: status "missing" and no eta (unknown is never zero). Pure.
    N4c (10 Dec, sor.parent.algo.arrival_depth): `ratio` (0 < ratio <= 1; default 1 = today) multiplies every displayed quantity: the depth expected at arrival, from N3e's
    arrival-to-decision ratio (L2 depth persistence; not order survival)."""
    lv = [(float(p), float(x) * ratio) for p, x in levels if float(x) > 0]
    if len(lv) < 2 or not q > 0 or not dt_s > 0:
        return {"status": "missing", "reason": "fewer than two price levels on the side taken" if len(lv) < 2 else "no child size or no slice interval"}
    p0, ahead, status = lv[0][0], 0.0, "ok"
    for j, (p, x) in enumerate(lv):
        if j and ahead >= q - 1e-12:
            break
        ahead += x
    else:
        j, status = len(lv) - 1, "short"
        ahead -= lv[-1][1]                                            # the quantity ahead of the last level, as for a reached level
    dist, qty = abs(lv[j][0] - p0), ahead
    if not dist > 0 or not qty > 0 or not math.isfinite(dist):
        return {"status": "missing", "reason": "no price distance in the levels walked"}
    rho = qty / dist
    return {"status": status, "eta": dt_s / (2.0 * rho), "density_units_per_price": rho, "levels_used": j + 1, "distance": dist, "quantity_ahead": qty,
            "basis": "linear book: c(q) = q / (2 rho), eta = c(q) dt / q"}


def liquidity_multiplier(eta: float | None, eta_normal: float, g: float, m_min: float, m_max: float, *, time_left_s: float, dt_s: float, half_life_s: float,
                         sigma: float | None = None, prev: dict | None = None, jump_band: float | None = None) -> dict:
    """N4b (10 Dec; Almgren 2012 liquidity timing; sor.parent.algo.liquidity_timing): m = clamp((eta_normal / eta)^g, m_min, m_max): faster when the book is cheaper than normal,
    slower when dearer. m = 1 (and why) when: eta is unknown; this is the last decision (dt >= time left: the deadline rule takes the rest); the time left is not longer than the
    depth's reversion half-life (N3d: waiting cannot outlast a thin book); sigma and eta both rose by more than jump_band against the last slice (`prev` {"sigma", "eta"}: a stress
    jump, where slowing would only add risk). g, m_min, m_max ASSUMED (the caller's settings). Pure; reads no price."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and float(v) > 0
    if not num(eta):
        return {"m": 1.0, "why": "eta unknown"}
    if dt_s >= time_left_s:
        return {"m": 1.0, "why": "last decision: the deadline rule takes the rest"}
    if time_left_s <= half_life_s:
        return {"m": 1.0, "why": "time left not longer than the reversion half-life"}
    if (jump_band is not None and prev and num(sigma) and num(prev.get("sigma")) and num(prev.get("eta"))
            and float(sigma) / float(prev["sigma"]) - 1.0 > jump_band and float(eta) / float(prev["eta"]) - 1.0 > jump_band):
        return {"m": 1.0, "why": "sigma and eta jumped together"}
    raw = (float(eta_normal) / float(eta)) ** float(g)
    m = min(max(raw, float(m_min)), float(m_max))
    return {"m": m, "raw": raw, "why": "clamped" if m != raw else "in range"}


def measured_waiting_sigma(table: dict | None, basis: str, horizon_s: float, mid: float | None) -> dict:
    """N4a (10 Dec; adaptive_settings.risk_source measured): the waiting risk from measurement in place of the live 30 s sigma. `table` = {var_bps2_per_s, half_life_s?, status,
    source} (N3b outright, N3c gap). outright: sigma^2 = var. gap with half_life_s: the gap is mean-reverting (Ornstein-Uhlenbeck, theta = ln 2 / half-life), so the variance of
    waiting over the horizon, per second, is s^2 (1 - e^(-2 theta H)) / (2 theta H). gap with no table: sigma 0 (urgency zero: the even split of what is left). Converted from bps
    to price units at `mid`. Pure."""
    if basis == "gap" and not table:
        return {"status": "ok", "sigma": 0.0, "why": "gap with no measured table: urgency zero"}
    if not table or mid is None or not mid > 0 or not horizon_s > 0:
        return {"status": "missing", "sigma": None, "why": "no table, no mid or no horizon"}
    var = float(table["var_bps2_per_s"])
    hl = table.get("half_life_s")
    if basis == "gap" and hl:
        theta = math.log(2.0) / float(hl)
        var = var * (1.0 - math.exp(-2.0 * theta * horizon_s)) / (2.0 * theta * horizon_s)
    sigma_bps = math.sqrt(var)
    return {"status": "ok", "sigma": sigma_bps / 1e4 * float(mid), "sigma_bps_per_sqrt_s": sigma_bps, "var_bps2_per_s_used": var, "horizon_s": horizon_s,
            "why": "OU gap over the horizon" if basis == "gap" and hl else ("measured variance" if basis == "outright" else "gap, no half-life: the variance as given"),
            "table_status": table.get("status"), "source": table.get("source")}


def depth_form_eta(levels, q: float, dt_s: float, mid: float | None, *, b: float, delta: float, band_bps: float, qd_max: float) -> dict:
    """N4c (10 Dec; eta_source book_fit, used only where the book walk runs past the displayed book): N3a's admissible average-cost curve, b (Q/D)^delta / (1 + delta) bps (the
    peak curve converted to the average paid over the take), with D the displayed quantity within band_bps of the touch of the side consumed (`levels` best first). As an eta
    (ADAPTIVE_UNITS): cost per unit (price) x dt / q. Q/D above qd_max (outside the calibrated range) or no depth: status "missing" (unknown is never zero). Pure."""
    lv = [(float(p), float(x)) for p, x in levels if float(x) > 0]
    if not lv or not q > 0 or not dt_s > 0 or mid is None or not mid > 0:
        return {"status": "missing", "reason": "no levels, child, slice interval or mid"}
    p0 = lv[0][0]
    d = sum(x for p, x in lv if abs(p - p0) / p0 * 1e4 <= band_bps + 1e-12)
    qd = q / d if d > 0 else math.inf
    if not qd <= qd_max:
        return {"status": "missing", "reason": f"Q/D {qd:.6g} outside the calibrated range (<= {qd_max:g})", "depth_in_band": d}
    cost_bps = float(b) * qd ** float(delta) / (1.0 + float(delta))
    return {"status": "ok", "eta": cost_bps / 1e4 * float(mid) * dt_s / q, "avg_cost_bps": cost_bps, "q_over_d": qd, "depth_in_band": d,
            "basis": "N3a b (Q/D)^delta / (1 + delta), a = 0; OBSERVATIONAL proxy (public runs)"}


def flow_cost_bps(y: float | None, sigma_daily_bps: float | None, q: float, volume: float | None, delta: float | None) -> dict:
    """S1 step 5: the volume-rate cost Y sigma_daily (q / V)^delta, in bps of price, with the participation q / V and the cost per unit of participation (bps). Record only. Pure."""
    vals = {"y": y, "sigma_daily_bps": sigma_daily_bps, "volume": volume, "delta": delta}
    bad = [k for k, v in vals.items() if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(float(v)) or float(v) <= 0]
    if bad or not q > 0:
        return {"status": "missing", "reason": "missing or not > 0: " + ", ".join(bad or ["q"])}
    part = q / float(volume)
    cost = float(y) * float(sigma_daily_bps) * part ** float(delta)
    return {"status": "ok", "participation": part, "cost_bps": cost, "bps_per_participation": cost / part, "units": "bps of price; participation = child / expected volume in one slice"}


def fair_value_signal(books: dict, maker_venue: str, taker_bps: dict) -> dict | None:
    """Build instructions of 7 Dec, Step 11a (shadow): the net-of-fee consolidated mid and the maker venue's signal. `books` = {venue: (best_bid, best_ask)} of the ELIGIBLE venues (two-sided,
    valid; the caller decides), `taker_bps` = {venue: taker fee in bps}. Net of fee, a seller on venue v receives bid * (1 - fee) and a buyer pays ask * (1 + fee); the consolidated net bid is
    the best of the first over the venues, the net ask the best of the second, and the fair value is their mean. signal_bps = (maker venue's mid - fair value) / fair value * 1e4: positive when
    the maker venue is rich against the consolidated price. None when the maker venue or every other input is missing. Pure."""
    rows = {v: (float(b), float(a)) for v, (b, a) in books.items() if b is not None and a is not None and float(a) >= float(b) > 0 and v in taker_bps}
    if maker_venue not in rows:
        return None
    net_bid = consolidated_levels({v: [(b, 1.0)] for v, (b, _a) in rows.items()}, "sell", taker_bps)[0][0]      # the consolidated net touch (one place since 8 Dec, batch 5)
    net_ask = consolidated_levels({v: [(a, 1.0)] for v, (_b, a) in rows.items()}, "buy", taker_bps)[0][0]
    fv = (net_bid + net_ask) / 2.0
    mb, ma = rows[maker_venue]
    mid = (mb + ma) / 2.0
    return {"fair_value": fv, "net_bid": net_bid, "net_ask": net_ask, "venues": sorted(rows), "maker_mid": mid, "signal_bps": (mid - fv) / fv * 1e4}


def consolidated_levels(ladders: dict, side: str, taker_bps: dict) -> list:
    """8 Dec gaps, batch 5 (the Implementation Plan's consolidated_levels): one merged ladder over the venues, net of each venue's taker fee, best first. `ladders` = {venue: [(price, qty), ...]}
    of the side a taker consumes (asks for a buy, bids for a sell); `taker_bps` = {venue: fee}. A buyer pays price * (1 + fee), a seller receives price * (1 - fee). Returns
    [(net_price, qty, venue, price), ...]; ties keep the venue order by name. A venue without a fee is left out (never priced at zero fee). The consolidated net touch of both sides is
    fair_value_signal's net_bid / net_ask. Pure."""
    buy = side == "buy"
    rows = [((float(p) * (1.0 + float(taker_bps[v]) / 1e4)) if buy else (float(p) * (1.0 - float(taker_bps[v]) / 1e4)), float(q), v, float(p))
            for v, lv in sorted(ladders.items()) if v in taker_bps for p, q in lv if float(q) > 0]
    return sorted(rows, key=lambda r: (r[0] if buy else -r[0], r[2]))


PASSIVE_SEEK_KEYS = ("mode", "fill_prob", "wait_cost_bps", "favour_bps", "deadline_s")


def passive_seek_choice(*, side: str, urgency: str, time_left_s: float, deadline_s: float, signal_bps: float, favour_bps: float, fill_prob: float,
                        c_passive_bps: float, c_take_bps: float, c_wait_bps: float, c_take_later_bps: float | None = None) -> dict:
    """Build instructions of 7 Dec, Step 11b (shadow): post or take for one parent slice. Costs are in bps against the fair value, positive = a cost to us, fees included.
        E[C_rest] = p * C_passive + (1 - p) * C_take_later + C_wait
    with p the fill probability of the resting child (UNVALIDATED until own fills exist) and C_take_later = C_take now unless given (no drift: ASSUMED).
    Rule: behind schedule -> TAKE; time left <= deadline_s -> TAKE; ahead -> NONE; the signal favours waiting (a buy on a rich venue: side_sign * signal_bps > favour_bps) and
    E[C_rest] < C_take -> POST; else TAKE. Pure."""
    sign = 1.0 if side == "buy" else -1.0
    later = c_take_bps if c_take_later_bps is None else c_take_later_bps
    e_rest = fill_prob * c_passive_bps + (1.0 - fill_prob) * later + c_wait_bps
    favours_wait = sign * signal_bps > favour_bps
    if urgency == "ahead":
        action, why = "NONE", "AHEAD"
    elif urgency == "behind":
        action, why = "TAKE", "BEHIND_SCHEDULE"
    elif time_left_s <= deadline_s:
        action, why = "TAKE", "NEAR_DEADLINE"
    elif favours_wait and e_rest < c_take_bps:
        action, why = "POST", "SIGNAL_FAVOURS_WAITING"
    else:
        action, why = "TAKE", ("REST_COSTS_MORE" if favours_wait else "SIGNAL_AGAINST_WAITING")
    return {"action": action, "why": why, "e_rest_bps": e_rest, "c_take_bps": c_take_bps, "c_take_later_bps": later, "c_passive_bps": c_passive_bps, "c_wait_bps": c_wait_bps,
            "fill_prob": fill_prob, "favours_wait": favours_wait}


def parent_jitter_seed(parent_id: str) -> int:
    """Owner 6 Dec (SOR open items, Ariel 7.1: "vary each slice ... so the pattern is not predictable"): the TWAP jitter seed of a parent that names none: the first 8 bytes of sha256(parent id), big-endian.
    Stable across processes, so replay and live draw the same schedule (never Python's hash(), which is salted per process). Pure."""
    import hashlib
    return int.from_bytes(hashlib.sha256(str(parent_id).encode()).digest()[:8], "big")


def volume_profile(trades, bucket_s: float = 300.0, funding_times_s=(), *, sessions=None, instrument_id: str | None = None) -> dict:
    """Owner 5 Dec part 7 fix (Ariel 7.2): the VWAP profile from EARLIER days' public prints, summed over the venues the caller passes (an iterable of (ts_s, qty), UTC epoch seconds).
    Returns {"bucket_s", "shares": one share per bucket of the UTC day (sum 1), "funding_buckets": the indices holding a funding time, "days": the number of days seen}. A funding bucket is
    measured from its own prints only (never pooled with its neighbours); it is flagged so the caller can treat it apart. Pure; raises when there is no volume.
    Build instructions of 7 Dec, Step 1g (the runtime load): with `sessions` (recorded session folders) and `instrument_id` it also reads the TRADE rows of that instrument from each folder's
    part-*/trades.jsonl(.gz) itself (it then reads files: not pure), the funding times default to 00:00, 08:00 and 16:00 UTC of each day seen (ASSUMED 8-hour funding), and the result also
    carries day_first / day_last (UTC day numbers), prints and prints_per_venue, so the caller can refuse a profile that holds its own day. Without `sessions` nothing changes."""
    if not bucket_s > 0 or 86400 % bucket_s:
        raise ValueError("bucket_s must be > 0 and divide one day")
    n = int(86400 // bucket_s)
    vol, days = [0.0] * n, set()
    for ts, qty in trades:
        if qty < 0:
            raise ValueError("a print quantity cannot be negative")
        vol[int((ts % 86400) // bucket_s)] += float(qty)
        days.add(int(ts // 86400))
    per_venue: dict[str, int] = {}
    if sessions is not None:
        if not instrument_id:
            raise ValueError("volume_profile(sessions=...) needs instrument_id")
        import gzip
        from pathlib import Path
        for folder in sessions:
            files = [f for part in sorted(Path(folder).glob("part-*")) for f in (part / "trades.jsonl", part / "trades.jsonl.gz") if f.exists()]
            if not files:
                raise ValueError(f"volume_profile: no part-*/trades.jsonl(.gz) under {folder}")
            for f in files:
                with (gzip.open(f, "rt") if f.suffix == ".gz" else f.open()) as fh:
                    for line in fh:
                        row = _json.loads(line)
                        if row.get("event_type") != "TRADE" or row.get("instrument_id") != instrument_id:
                            continue
                        ts, qty = int(row["exchange_ts_ns"]) / 1e9, float(row["quantity"] if "quantity" in row else row["qty"])
                        if qty < 0:
                            raise ValueError("a print quantity cannot be negative")
                        vol[int((ts % 86400) // bucket_s)] += qty
                        days.add(int(ts // 86400))
                        per_venue[str(row.get("venue", "")).upper()] = per_venue.get(str(row.get("venue", "")).upper(), 0) + 1
        if not funding_times_s:
            funding_times_s = [d * 86400 + h * 3600 for d in days for h in (0, 8, 16)]
    total = sum(vol)
    if total <= 0:
        raise ValueError("volume_profile needs prints with a positive total")
    funding = sorted({int((t % 86400) // bucket_s) for t in funding_times_s})
    return {"bucket_s": bucket_s, "shares": [v / total for v in vol], "funding_buckets": funding, "days": len(days),
            **({"day_first": min(days), "day_last": max(days), "prints": sum(per_venue.values()), "prints_per_venue": dict(sorted(per_venue.items()))} if sessions is not None else {})}


def schedule_refusal(schedule: list[tuple[float, float]] | None, *, round_trip_s: float | None = None, residual_clock_s: float | None = None, breaker_net_exposure_s: float | None = None,
                     purpose: str = "", notional_usd: float | None = None, participation_qty: float | None = None, requested_qty: float | None = None,
                     entry_min_usd: float = 20000.0) -> str | None:
    """Why a schedule must not start (checked before the first send), or None: the last piece's send time plus one round trip must fit inside the shorter of the shared residual clock and the breaker's
    net-exposure limit (both act on the same exposure; at 5 s each in v1_18). Pure.
    SOR AND DESK ORDER (owner 5 Dec) part 1-2, the start checks of a PARENT order (only when `purpose` is given; `schedule` may then be None): an ENTRY parent under the USD business minimum
    (`entry_min_usd`, 20k) is declined, and so is an ENTRY parent larger than `participation_qty` (5% of the volume forecast to expiry: the caller reduces it to that first, ExecutionLayer._open_parent).
    Hedge, exit, residual (any purpose but entry) are NEVER declined for size."""
    if purpose:
        if purpose == "entry":
            if notional_usd is not None and notional_usd < entry_min_usd - 1e-9:
                return f"BELOW_BUSINESS_MINIMUM: USD {notional_usd:,.0f} < {entry_min_usd:,.0f} (entry parents only)"
            if participation_qty is not None and requested_qty is not None and requested_qty > participation_qty + 1e-12:
                return f"PARTICIPATION_INFEASIBLE: {requested_qty:g} > {participation_qty:g} (participation cap to expiry)"
        if schedule is None:
            return None
    limit = residual_clock_s if breaker_net_exposure_s is None else min(residual_clock_s, breaker_net_exposure_s)
    finish = max(o for o, _ in schedule) + round_trip_s
    if finish > limit:
        return f"SCHEDULE_CANNOT_FINISH: last piece at {max(o for o, _ in schedule):g} s + round trip {round_trip_s:g} s = {finish:g} s > the {limit:g} s limit (min of residual clock and breaker net_exposure_s)"
    return None
