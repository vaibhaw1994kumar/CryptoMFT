"""Price impact of our own aggressive orders: ONE interface, three levels (owner 14 Nov, execution cost model step C; core, pure Python, every level OFF by default).

  level 1  DisplayedDepthImpact: the exact VWAP cost of a size on the EFFECTIVE depth (displayed size x survival). No fit. The effective depth is what choose_tactic's `executable_depth_within_cap` (CR-LQ) reads.
  level 2  CurveImpact: a fitted curve for the PEAK impact of an order of size Q, in basis points, in two forms
             (a) depth:   cost_bps = a + b x (Q / D_k) ^ delta         D_k = depth within k bps of the touch at the decision
             (b) volume:  cost_bps = Y x sigma_daily_bps x (Q / V_daily) ^ delta
  level 3  ImpactOverlay: after each aggressive order of ours the later prices of its venue move by sign x peak x (phi + (1 - phi) x g(age)), phi = permanent fraction, g = the transient: option A, an exponential
           refill (Obizhaeva-Wang), g(u) = exp(-u / tau); option B, a propagator kernel, g(u) = (1 + u / tau) ^ -beta. The OTHER venue moves by the cross-impact coefficient x our venue's shift. Overlapping orders add.
           The overlay only COMPUTES the shift (exactly); the replay applies it (new_backtest.session_replay) and the queue adapter's taker walk reads the shifted book.
  level 1 also holds the FILL RANGE (owner 15 Nov, CR-LQ, optional): the size a market-style order can expect to get inside its cap at survival x 0.8 / 1.0 / min(1, x 1.2), less our own recent take that has not refilled (take x exp(-age / tau)); `fill_range_totals` is the one implementation, `choose_tactic` calls it.
Every number is a setting (ImpactConfig), fitted on public archives and labelled PROXY, or ASSUMED. With ImpactConfig.level 0 (the default) nothing here is built or called.
Phase 4 P9 (owner 3 Dec): a FITTED curve is labelled OBSERVATIONAL_PUBLIC_FLOW (CURVE_LABEL): it is fitted on public prints with no trader ids, an observational relation, not the proven causal
effect of our own order. With cost_bps ~ size ^ delta per unit, the TOTAL cost of an order grows with size ^ (1 + delta) (TOTAL_COST_SCALING)."""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

CURVE_LABEL = "OBSERVATIONAL_PUBLIC_FLOW"
TOTAL_COST_SCALING = "total cost ~ size ^ (1 + delta): the curve gives cost in bps ~ size ^ delta per unit, times the size"
KERNELS = ("exp", "power")
FORMS = ("depth", "volume")
OUT_OF_RANGE = ("warn", "refuse")
CROSS_DIRECTIONS = ("bybit->binance", "binance->bybit")
CROSS_LABEL = "OBSERVATIONAL"          # B5: a cross coefficient is co-movement of the other venue's mid, not our trade's causal effect
CROSS_VENUE_NOTE = "cross-venue response OBSERVATIONAL (same-moment co-movement), not our causal effect"     # owner 2 Dec, step 1b: stated in every Level 3 output


def cross_venue_values(cfg: "ImpactConfig") -> dict:
    """Owner 2 Dec, step 1b: the cross-venue values a Level 3 run uses, per direction: the horizon row as given (B5) or the scalar coefficient."""
    table = cfg.cross_by_horizon or {}
    return {"bybit->binance": table.get("bybit->binance", cfg.cross_bybit_to_binance), "binance->bybit": table.get("binance->bybit", cfg.cross_binance_to_bybit)}


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


NEGATIVE_INTERCEPT = ("a negative intercept is not admissible for the defined target (order 30 Nov B3, owner): the target is the PEAK side-signed mid move after a run of ours, and a < 0 predicts a move "
                      "AGAINST the aggressor for small orders, which the 100 ms mid grid produces (audit K-9), not the market. A fit with a < 0 is a REJECTED fit: report it, never clip it to 0")


def curve_rejects(*, a_bps, b_bps, delta) -> list[str]:
    """B3: the admissibility of a form-(a) curve, cost_bps = a + b (Q / D_k) ^ delta. ONE check for the fit (a fit that fails it is rejected and reported) and the loader (ImpactConfig refuses it).
    The reasons, one per failed parameter; [] when admissible. Nothing is ever clipped."""
    out = []
    if not _finite(a_bps):
        out.append(f"a_bps = {a_bps!r}: must be a finite number >= 0")
    elif a_bps < 0:
        out.append(f"a_bps = {a_bps!r} (B3): {NEGATIVE_INTERCEPT}")
    if not _finite(b_bps) or b_bps < 0:
        out.append(f"b_bps = {b_bps!r}: must be a finite number >= 0")
    if not _finite(delta) or delta <= 0:
        out.append(f"delta = {delta!r}: must be a finite number > 0")
    return out


def _cross_table(spec) -> dict[str, tuple[tuple[float, ...], tuple[float, ...]]] | None:
    """B5: {direction: (horizons ascending, coefficients)} from cross_by_horizon; None for None. Each direction must start at horizon 0; coefficients are finite and >= 0."""
    if spec is None:
        return None
    if not isinstance(spec, dict) or not spec:
        raise ValueError(f"impact.cross_by_horizon must be a non-empty mapping of {CROSS_DIRECTIONS}, not {spec!r}")
    out = {}
    for direction, row in spec.items():
        if direction not in CROSS_DIRECTIONS:
            raise ValueError(f"impact.cross_by_horizon: unknown direction {direction!r} (one of {CROSS_DIRECTIONS})")
        if not isinstance(row, dict) or not row:
            raise ValueError(f"impact.cross_by_horizon[{direction!r}] must map horizons (s) to coefficients")
        pts = []
        for h, k in row.items():
            try:
                hf = float(h)
            except (TypeError, ValueError):
                raise ValueError(f"impact.cross_by_horizon[{direction!r}]: horizon {h!r} is not a number of seconds") from None
            if not math.isfinite(hf) or hf < 0 or not _finite(k) or k < 0:
                raise ValueError(f"impact.cross_by_horizon[{direction!r}]: horizon {h!r} -> {k!r} needs a horizon >= 0 and a coefficient >= 0")
            pts.append((hf, float(k)))
        pts.sort()
        if pts[0][0] != 0.0:
            raise ValueError(f"impact.cross_by_horizon[{direction!r}] must include horizon 0")
        out[direction] = (tuple(h for h, _ in pts), tuple(k for _, k in pts))
    return out


@dataclass
class ImpactConfig:
    """level 0 = off (the default; a profile without `impact:` has none). Level 3 builds the overlay, which takes its peak from the level-2 curve given by `form`."""
    level: int = 0
    form: str = "depth"                     # level-2 form that gives the peak of an order
    # form (a): cost_bps = a + b * (Q / D_k) ** delta
    a_bps: float = 0.0
    b_bps: float = 0.0
    delta: float = 0.5
    depth_k_bps: float = 5.0                # k of D_k (depth within k bps of the touch, on the side the order consumes)
    # form (b): cost_bps = Y * sigma_daily_bps * (Q / V_daily) ** delta_volume
    y: float = 0.0
    sigma_daily_bps: float = 0.0
    daily_volume: float = 0.0               # base units
    delta_volume: float = 0.5
    # the path after the order
    permanent_fraction: float = 0.0         # phi
    kernel: str = "exp"                     # "exp" (option A) | "power" (option B)
    tau_s: float = 10.0
    beta: float = 0.5
    cross_bybit_to_binance: float = 0.0     # the other venue's shift per unit of ours (bps per bps), by direction
    cross_binance_to_bybit: float = 0.0
    own_refill_tau_s: float = 3.5           # step 2 (owner 15 Nov): the refill constant of our own takes under own_impact "refill" (a take comes back as 1 - exp(-t / tau)); ASSUMED (the isolated-run fit of tau is 3.5 s, not identified well); read only by that mode
    one_market_state: bool | None = None    # order 30 Nov A5 (owner 1 Dec): Level 3's shift applied ONCE, in the session's core books (strategy, cap, PostOnly, valuation, gates), timed by exchange time; the venue's fill walk reads a raw copy.
                                            # None (absent) = ON under level 3, off otherwise (owner 2 Dec, R-2: a Level-3 run is in one frame unless it says false); an explicit true or false is kept
    # order 30 Nov B5 (owner 2 Dec): the other venue's move per direction and HORIZON, {"bybit->binance": {"0": k0, "1": k1, "10": k10, "60": k60}, "binance->bybit": {...}}; k(age) is linear between the
    # horizons and held after the last; each order's cross term is k(age) x that order's own term. OBSERVATIONAL (co-movement of the other venue's mid at the same horizon), not our trade's causal effect.
    # None (the default) = the scalar cross_* fields above, which default to 0. Setting both is refused (one cross rule).
    cross_by_horizon: dict | None = None
    # order 30 Nov B4 (owner 2 Dec): the size range the fit was calibrated on. Outside it a prediction is extrapolation: "warn" (the default) answers, counts it and labels the run SCENARIO; "refuse"
    # stops the run. No range recorded: every prediction is labelled UNCALIBRATED_RANGE.
    calibrated_q_over_d_range: list | tuple | None = None    # [min, max] of Q / D_k (form a), dimensionless
    calibrated_q_over_v_range: list | tuple | None = None    # [min, max] of Q / V_daily (form b), dimensionless
    calibrated_q_max_base: float | None = None               # the largest order size of the fit, base units (SOL)
    out_of_range: str = "warn"                               # "warn" | "refuse"
    label: str = "ASSUMED"                  # where the numbers come from: ASSUMED | PROXY (fitted on public archives; say which in the profile); a fitted curve's report says CURVE_LABEL (P9)

    def __post_init__(self) -> None:
        if self.level not in (0, 1, 2, 3):
            raise ValueError(f"impact.level must be 0, 1, 2 or 3, not {self.level!r}")
        if self.form not in FORMS or self.kernel not in KERNELS:
            raise ValueError(f"impact.form must be one of {FORMS} and impact.kernel one of {KERNELS}")
        rejects = curve_rejects(a_bps=self.a_bps, b_bps=self.b_bps, delta=self.delta)        # B3: the loader's check IS the fit's check (one function)
        if rejects:
            raise ValueError("impact: rejected curve: " + "; ".join(rejects))
        if not _finite(self.delta_volume) or self.delta_volume <= 0:
            raise ValueError(f"impact.delta_volume must be a finite number > 0, not {self.delta_volume!r}")
        for name in ("calibrated_q_over_d_range", "calibrated_q_over_v_range"):
            v = getattr(self, name)
            if v is None:
                continue
            if not isinstance(v, (list, tuple)) or len(v) != 2 or not all(_finite(x) for x in v) or not 0 <= v[0] <= v[1]:
                raise ValueError(f"impact.{name} must be [min, max] with 0 <= min <= max, not {v!r}")
            setattr(self, name, (float(v[0]), float(v[1])))
        if self.calibrated_q_max_base is not None and (not _finite(self.calibrated_q_max_base) or self.calibrated_q_max_base <= 0):
            raise ValueError(f"impact.calibrated_q_max_base must be a number > 0, not {self.calibrated_q_max_base!r}")
        if self.out_of_range not in OUT_OF_RANGE:
            raise ValueError(f"impact.out_of_range must be one of {OUT_OF_RANGE}, not {self.out_of_range!r}")
        self._cross_table = _cross_table(self.cross_by_horizon)
        if self._cross_table is not None and (self.cross_bybit_to_binance or self.cross_binance_to_bybit):
            raise ValueError("impact: set cross_by_horizon OR the scalar cross_* fields, not both (one cross rule)")
        for name in ("a_bps", "b_bps", "delta", "depth_k_bps", "y", "sigma_daily_bps", "daily_volume", "delta_volume", "permanent_fraction", "tau_s", "beta", "cross_bybit_to_binance", "cross_binance_to_bybit", "own_refill_tau_s"):
            v = getattr(self, name)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or math.isnan(v) or v < 0:
                raise ValueError(f"impact.{name} must be a number >= 0, not {v!r}")
        if self.one_market_state is None:
            self.one_market_state = self.level >= 3
        if not isinstance(self.one_market_state, bool):
            raise ValueError("impact.one_market_state must be true or false")
        if not 0.0 <= self.permanent_fraction <= 1.0:
            raise ValueError("impact.permanent_fraction must be in [0, 1]")
        if self.tau_s <= 0 or self.depth_k_bps <= 0 or self.own_refill_tau_s <= 0:
            raise ValueError("impact.tau_s, impact.depth_k_bps and impact.own_refill_tau_s must be positive")


@dataclass(frozen=True)
class FillRange:
    """Size available inside the cap at the three survival cases (base units): `low` (survival x low multiplier: the PESSIMISTIC case), `expected` (survival as measured) and `high` (survival x high multiplier, capped at 1)."""
    low: float
    expected: float
    high: float

    def expected_fill(self, qty: float) -> float:
        return min(qty, self.expected)

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.low, self.expected, self.high)


def own_unrefilled(takes, now: float, tau_s: float | None) -> float:
    """The part of our own recent aggressive takes still missing from the book at `now`: sum(qty x exp(-(now - ts) / tau)) (the part refilled is 1 - exp(-t / tau)). `takes` are (ts, qty) pairs; a take in the future of `now` is ignored. With tau None or <= 0 no refill is assumed: the whole take counts as missing."""
    total = 0.0
    for ts, qty in takes:
        age = now - ts
        if age < 0:
            continue
        total += qty if not tau_s or tau_s <= 0 else qty * math.exp(-age / tau_s)
    return total


def fill_range_totals(displayed_in_cap: float, survival: float, own_unrefilled_qty: float = 0.0, low: float = 0.8, high: float = 1.2) -> FillRange:
    """available(m) = max(0, displayed_in_cap x min(1, survival x m) - own_unrefilled_qty) at m = low, 1.0, high. Exact, no fitted parameter beyond the two multipliers (ASSUMED 0.8 and 1.2). The sum of displayed x survival over the levels inside the cap is displayed_in_cap x survival, so only the total is needed."""
    for name, v in (("displayed_in_cap", displayed_in_cap), ("own_unrefilled_qty", own_unrefilled_qty)):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or math.isnan(v) or v < 0:
            raise ValueError(f"{name} must be a number >= 0, not {v!r}")
    if not isinstance(survival, (int, float)) or isinstance(survival, bool) or not 0.0 <= survival <= 1.0:
        raise ValueError("survival must be in [0, 1]")
    if not 0.0 < low <= 1.0 <= high:
        raise ValueError("fill range multipliers need 0 < low <= 1 <= high")
    avail = lambda m: max(0.0, displayed_in_cap * min(1.0, survival * m) - own_unrefilled_qty)
    return FillRange(avail(low), avail(1.0), avail(high))


class OwnTakeLedger:
    """Our own aggressive takes by (book side, price), and what is still missing from the book later (owner 15 Nov, step 2: own consumption with refill). A take of `qty` at `ts` is missing qty x exp(-(now - ts) / tau) at `now` (the part refilled is 1 - exp(-t / tau)),
    summed over the takes of a price. ONE implementation: the float OrderBook (own_impact "refill") and the queue adapter's taker walk both use it, and `own_unrefilled` / `fill_range_totals` carry the same arithmetic.
    side is the side of the BOOK consumed: "ask" when we buy, "bid" when we sell. Queries move forward in time (a replay): an entry whose missing part fell below 1e-9 is dropped; a query in the past of an earlier one is answered without dropping."""

    def __init__(self, tau_s: float) -> None:
        if not isinstance(tau_s, (int, float)) or isinstance(tau_s, bool) or math.isnan(tau_s) or tau_s <= 0:
            raise ValueError(f"tau_s must be a number > 0, not {tau_s!r}")
        self.tau_s = float(tau_s)
        self._takes: dict[str, dict[float, list[tuple[float, float]]]] = {"ask": {}, "bid": {}}
        self._latest = -math.inf
        self.recorded = 0

    def record(self, side: str, price: float, qty: float, ts: float) -> None:
        if side not in self._takes:
            raise ValueError(f"side must be 'ask' or 'bid', not {side!r}")
        if qty <= 0:
            return
        self._takes[side].setdefault(float(price), []).append((float(ts), float(qty)))
        self._latest = max(self._latest, float(ts))
        self.recorded += 1

    def missing_by_price(self, side: str, now: float) -> dict[float, float]:
        """{price: size still missing at `now`} for the side of the book; a take in the future of `now` is ignored."""
        out: dict[float, float] = {}
        book = self._takes[side]
        forward = now >= self._latest
        for price in list(book):
            keep, total = [], 0.0
            for ts, qty in book[price]:
                age = now - ts
                if age < 0:
                    keep.append((ts, qty))
                    continue
                rem = qty * math.exp(-age / self.tau_s)
                total += rem
                if rem > 1e-9 or not forward:
                    keep.append((ts, qty))
            if keep:
                book[price] = keep
            else:
                del book[price]
            if total > 1e-9:
                out[price] = total
        return out

    def missing(self, side: str, price: float, now: float) -> float:
        return self.missing_by_price(side, now).get(float(price), 0.0)


def notional_usdt(qty: float, price: float) -> float:
    """The notional of `qty` base units at `price` (quote per base), in the quote currency (USDT for the SOLUSDT perps)."""
    return float(qty) * float(price)


def total_cost_usdt(notional: float, avg_bps: float) -> float:
    """Owner 29 Nov (impact audit U-3, F10): an AVERAGE cost per unit in bps times the order's notional is the order's TOTAL cost in the quote currency. A sublinear average is not a sublinear
    total: with avg = b (Q/D)^delta the total is b Q (Q/D)^delta / 1e4 x price, so doubling Q multiplies the average by 2^delta and the total by 2^(1+delta)."""
    return float(notional) * float(avg_bps) / 1e4


def avg_cost_bps_of_total(total_usdt: float, notional: float) -> float:
    """The inverse of total_cost_usdt: the average cost per unit in bps of a total cost over a notional."""
    if notional <= 0:
        raise ValueError("notional must be positive")
    return float(total_usdt) / float(notional) * 1e4


@dataclass(frozen=True)
class WalkCost:
    """B2: one walk's cost (quote currency, USDT for the SOLUSDT perps). avg_bps is against the touch, so total = total_cost_usdt(reference_notional, avg_bps) = extra_usdt; never multiply a total again."""
    executed_notional: float
    reference_notional: float
    extra_usdt: float
    extra_per_unit: float
    avg_bps: float
    tier: int = 1                           # owner 2 Dec (TIER_DEFINITIONS.md): Tier 1 = Level 1, the walk, against the touch

LEVEL3_PROFILE_REFUSED = ("impact level 3 in a profile is refused (order 30 Nov Part D, owner 1 Dec): Level 3 stays OFF in every profile and is used only through an explicit --impact, "
                          "its output labelled EXPLORATORY")
BACKTESTER_LEVEL_REFUSED = ("impact level {level} is refused on the backtester runtime (owner 29 Nov, impact audit R-6): backtester.py reads only impact.own_refill_tau_s, so a level-2 or level-3 "
                            "block would be silently ignored; levels 2 and 3 exist only on the session runtime")


def refuse_unsafe_impact(cfg: "ImpactConfig | None", *, runtime: str, source: str = "cli") -> None:
    """The startup check of every run that carries an impact block. Part D (owner 1 Dec, after A1-A5 and B2): Level 3 is no longer refused on the session runtime when it comes from an explicit
    --impact (source "cli"); a PROFILE's impact block may not set level 3 (source "profile"). Levels 2 and 3 stay refused on the backtester runtime (R-6). None, level 0 and level 1 pass, so every
    run without an impact block is unchanged."""
    if cfg is None or cfg.level < 2:
        return
    if runtime == "backtester":
        raise ValueError(BACKTESTER_LEVEL_REFUSED.format(level=cfg.level))
    if cfg.level >= 3 and source == "profile":
        raise ValueError(LEVEL3_PROFILE_REFUSED)


class ImpactModel:
    """The interface. Two quantities with separate names (owner 29 Nov, impact audit U-1):
      avg_exec_cost_bps(qty)  the AVERAGE execution cost per unit against the touch, positive = worse for the order (level 1: the VWAP walk);
      peak_mid_move_bps(qty)  the PEAK side-signed mid move a run of that size is followed by (level 2: the fitted curve; what the level-3 overlay shifts later prices by).
    A level returns None for the quantity it does not predict. `cost_bps` is kept as the old name, so nothing that reads it changes: it is avg_exec_cost_bps at level 1 and peak_mid_move_bps at level 2
    (the two meanings the audit found under one name)."""
    level = 0

    def avg_exec_cost_bps(self, qty: float, **state) -> float | None:
        return None

    def peak_mid_move_bps(self, qty: float, **state) -> float | None:
        return None

    def cost_bps(self, qty: float, **state) -> float | None:
        raise NotImplementedError


class DisplayedDepthImpact(ImpactModel):
    """Level 1. `levels` are (price, size) from the touch outward on the side the order consumes; `survival` in [0, 1] scales every displayed size (use the MEAN of the survival measure, not its median, which is 1.0 on
    most books). Exact: no fitted parameter."""
    level = 1

    @staticmethod
    def effective_levels(levels, survival: float = 1.0) -> list[tuple[float, float]]:
        if not 0.0 <= survival <= 1.0:
            raise ValueError("survival must be in [0, 1]")
        return [(p, s * survival) for p, s in levels]

    def vwap(self, levels, qty: float, survival: float = 1.0) -> float | None:
        """VWAP of `qty` walked on the effective depth, None when the effective depth cannot fill it."""
        if qty <= 0:
            raise ValueError("qty must be positive")
        need, notional = qty, 0.0
        for price, size in self.effective_levels(levels, survival):
            take = min(size, need)
            notional += take * price
            need -= take
            if need <= 1e-12:
                return notional / qty
        return None

    def vwap_cost_bps(self, levels, qty: float, survival: float = 1.0) -> float | None:
        """(VWAP - touch) / touch in bps, positive = worse for the order whichever side it consumes (the touch is the first level)."""
        if not levels:
            return None
        v = self.vwap(levels, qty, survival)
        return None if v is None else abs(v - levels[0][0]) / levels[0][0] * 1e4

    def walk_cost(self, levels, qty: float, survival: float = 1.0) -> "WalkCost | None":
        """B2: the walk's cost in total USDT, in one place: executed notional (VWAP x qty) against the reference notional (touch x qty); the extra is their difference, per unit and as the average bps
        against the touch. The total is total_cost_usdt(reference_notional, avg_bps): a touch-relative rate pairs with the TOUCH notional. None when the effective depth cannot fill qty."""
        v = self.vwap(levels, qty, survival)
        if v is None:
            return None
        touch = levels[0][0]
        executed, reference = notional_usdt(qty, v), notional_usdt(qty, touch)
        extra = abs(executed - reference)
        return WalkCost(executed, reference, extra, extra / qty, avg_cost_bps_of_total(extra, reference))

    def effective_depth_within_cap(self, levels, cap_price: float, buying: bool, survival: float = 1.0) -> float:
        """Effective size resting at prices no worse than the cap (<= cap for a buy, >= cap for a sell): the `executable_depth_within_cap` of a MarketState."""
        total = 0.0
        for price, size in self.effective_levels(levels, survival):
            if (buying and price > cap_price) or (not buying and price < cap_price):
                break
            total += size
        return total

    def fill_range(self, levels, cap_price: float, buying: bool, survival: float, own_takes=(), now: float = 0.0, tau_s: float | None = None, low: float = 0.8, high: float = 1.2) -> FillRange:
        """The fill range of an order capped at `cap_price` on the DISPLAYED depth `levels`: see fill_range_totals; the own take still missing is own_unrefilled(own_takes, now, tau_s)."""
        displayed = self.effective_depth_within_cap(levels, cap_price, buying, survival=1.0)
        return fill_range_totals(displayed, survival, own_unrefilled(own_takes, now, tau_s), low, high)

    def avg_exec_cost_bps(self, qty: float, *, levels=(), survival: float = 1.0, **_) -> float | None:
        """The VWAP walk cost per unit against the touch (vwap_cost_bps)."""
        return self.vwap_cost_bps(levels, qty, survival)

    def cost_bps(self, qty: float, *, levels=(), survival: float = 1.0, **_) -> float | None:
        """Old name, kept: the average execution cost (avg_exec_cost_bps), NOT a peak."""
        return self.avg_exec_cost_bps(qty, levels=levels, survival=survival)


class CurveImpact(ImpactModel):
    """Level 2: the fitted peak curve of ImpactConfig.form. None when an input the form needs is missing or not positive."""
    level = 2

    def __init__(self, cfg: ImpactConfig) -> None:
        self.cfg = cfg
        self.range_counts = {"in_range": 0, "out_of_range": 0, "uncalibrated": 0}     # B4: every prediction made, by where its size lies against the fit's recorded range

    @property
    def range_label(self) -> str:
        """B4: SCENARIO when any prediction was outside the calibrated range (extrapolation, not an estimate); UNCALIBRATED_RANGE when the fit records no range; IN_CALIBRATED_RANGE; NO_PREDICTION."""
        c = self.range_counts
        if c["out_of_range"]:
            return "SCENARIO"
        if c["uncalibrated"]:
            return "UNCALIBRATED_RANGE"
        return "IN_CALIBRATED_RANGE" if c["in_range"] else "NO_PREDICTION"

    def range_status(self, qty: float, ratio: float) -> str:
        """Where an order lies against the fit's recorded range: in_range, out_of_range or uncalibrated. Pure: counts nothing (build instructions of 7 Dec, Step 5c, 8 Dec: the record-only
        hedge-cost estimate reads the curve without touching the run's range counts or its refuse rule)."""
        c = self.cfg
        rng = c.calibrated_q_over_d_range if c.form == "depth" else c.calibrated_q_over_v_range
        if rng is None and c.calibrated_q_max_base is None:
            return "uncalibrated"
        outside = (rng is not None and not rng[0] <= ratio <= rng[1]) or (c.calibrated_q_max_base is not None and qty > c.calibrated_q_max_base)
        return "out_of_range" if outside else "in_range"

    def _check_range(self, qty: float, ratio: float) -> None:
        c = self.cfg
        rng, name = (c.calibrated_q_over_d_range, "Q/D_k") if c.form == "depth" else (c.calibrated_q_over_v_range, "Q/V_daily")
        status = self.range_status(qty, ratio)
        if status == "uncalibrated":
            self.range_counts["uncalibrated"] += 1
            return
        if status == "in_range":
            self.range_counts["in_range"] += 1
            return
        if c.out_of_range == "refuse":
            raise ValueError(f"impact: an order of {qty!r} base ({name} = {ratio:.6g}) is outside the calibrated range of this fit ({name} in {rng}, Q <= {c.calibrated_q_max_base}; label "
                             f"{c.label!r}); out_of_range 'refuse' stops the run (order 30 Nov B4)")
        self.range_counts["out_of_range"] += 1

    def cost_bps(self, qty: float, *, depth_k: float | None = None, daily_volume: float | None = None, sigma_daily_bps: float | None = None, **_) -> float | None:
        """Old name, kept: the fitted PEAK mid move (peak_mid_move_bps), NOT an average execution cost."""
        return self.peak_mid_move_bps(qty, depth_k=depth_k, daily_volume=daily_volume, sigma_daily_bps=sigma_daily_bps)

    def peak_mid_move_bps(self, qty: float, *, depth_k: float | None = None, daily_volume: float | None = None, sigma_daily_bps: float | None = None, count: bool = True, **_) -> float | None:
        """The peak side-signed mid move after a run of `qty` (IMPACT_FIT_RULES.md: "This is the PEAK"), in bps. `count` False (Step 5c, 8 Dec): no range count and no refusal; the caller
        reads range_status itself."""
        c = self.cfg
        if qty <= 0:
            raise ValueError("qty must be positive")
        if c.form == "depth":
            if not depth_k or depth_k <= 0:
                return None
            if count:
                self._check_range(qty, qty / depth_k)
            return c.a_bps + c.b_bps * (qty / depth_k) ** c.delta
        vol = daily_volume or c.daily_volume
        sig = sigma_daily_bps or c.sigma_daily_bps
        if not vol or vol <= 0 or not sig or sig <= 0:
            return None
        if count:
            self._check_range(qty, qty / vol)
        return c.y * sig * (qty / vol) ** c.delta_volume

    def size_for_peak_bps(self, target_bps: float, *, depth_k: float | None = None, daily_volume: float | None = None, sigma_daily_bps: float | None = None) -> float | None:
        """The order size whose predicted peak equals `target_bps` (invert the form); None when it cannot be inverted (a zero slope or a missing input)."""
        c = self.cfg
        if c.form == "depth":
            if not depth_k or c.b_bps <= 0 or target_bps <= c.a_bps:
                return None
            return depth_k * ((target_bps - c.a_bps) / c.b_bps) ** (1.0 / c.delta)
        vol = daily_volume or c.daily_volume
        sig = sigma_daily_bps or c.sigma_daily_bps
        if not vol or not sig or c.y <= 0:
            return None
        return vol * (target_bps / (c.y * sig)) ** (1.0 / c.delta_volume)


@dataclass
class _Order:
    venue: str
    ts: float
    sign: int
    peak_bps: float


class ImpactOverlay:
    """Level 3: the shift of every later price, in bps, by venue and time. Pure arithmetic over the recorded orders; it never reads a book.
      own(v, t)   = sum over our orders i on v with ts_i < t of sign_i x peak_i x (phi + (1 - phi) x g(t - ts_i))
      shift(v, t) = own(v, t) + cross(w -> v) x own(w, t)          w the other venue
    A buy has sign +1 (prices rise), a sell -1. An order's own path starts strictly AFTER its time (the order itself fills at the price it found). Orders add.
    Speed: while queries only move forward in time and lie after every recorded order (the replay), the permanent part is a running sum and an order whose transient fell below 1e-9 bps is dropped from the live list;
    any other query is answered exactly from all the orders."""

    def __init__(self, cfg: ImpactConfig, ticks: dict[str, float], model: ImpactModel | None = None) -> None:
        self.cfg = cfg
        self.ticks = dict(ticks)
        self.model = model if model is not None else CurveImpact(cfg)
        if self.model.level < 2:            # owner 29 Nov (audit U-1): the overlay shifts prices by a PEAK mid move; a level-1 model gives an average execution cost, which is not one
            raise ValueError("ImpactOverlay needs a model that predicts a peak mid move (level 2); a level-1 model gives an average execution cost")
        self._perm: dict[str, float] = {v: 0.0 for v in ticks}              # the permanent part of every order so far, bps (never decays)
        self._live: dict[str, list[_Order]] = {v: [] for v in ticks}        # orders whose transient is still material
        self._last_ts: dict[str, float] = {v: -math.inf for v in ticks}
        self._last_q: dict[str, float] = {v: -math.inf for v in ticks}
        self.orders: list[_Order] = []
        self.applied_ticks: dict[str, int] = {v: 0 for v in ticks}          # the whole-tick shift the replay's feed of each venue carries NOW (set by the driver at each event; the taker walk reads it, so both see one world)
        self.counts = {"orders": 0, "orders_without_peak": 0, "orders_peak_within_depletion": 0, "depletion_bps_total": 0.0}
        # Tiers (owner 2 Dec, impact_audit_29nov/TIER_DEFINITIONS.md): Tier 1 = the walk of each aggressive order of ours, against the touch at arrival (recorded by the venue adapter; the half-spread
        # at arrival is its own line); Tier 2 = the response beyond the walk (Levels 2 and 3): per order the fitted peak, the depletion subtracted (B2) and the part used, split persistent / temporary.
        self.tier1: list[dict] = []
        self.tier2: list[dict] = []
        self._sorted = True                 # orders were added in time order (the replay): the B5 horizon sum may stop at the first order older than the last horizon

    def g(self, age_s: float) -> float:
        c = self.cfg
        return math.exp(-age_s / c.tau_s) if c.kernel == "exp" else (1.0 + age_s / c.tau_s) ** (-c.beta)

    def add_order(self, venue: str, ts: float, side: str, qty: float, peak_bps: float | None = None, depletion_bps: float = 0.0, **state) -> float | None:
        """Record an aggressive order of ours that filled `qty` on `venue` at `ts`. The peak is given, or comes from the model with the decision-time `state` (depth_k, daily_volume, ...). Returns the peak used, None
        (and counts it) when no peak can be computed: such an order moves nothing.
        B2 (audit T-2, owner 2 Dec): `depletion_bps` is the mid move our own walk's withheld depletion already leaves on the book the next order sees (Level 1's charge). The fitted peak contains it, so
        the overlay records peak - depletion; when the peak is no larger, the order adds no shift (counted)."""
        if venue not in self.ticks:
            raise ValueError(f"unknown venue {venue!r}")
        peak = peak_bps if peak_bps is not None else self.model.peak_mid_move_bps(qty, **state)
        self.counts["orders"] += 1
        if peak is None or peak <= 0:
            self.counts["orders_without_peak"] += 1
            return None
        used = max(0.0, float(peak) - max(0.0, float(depletion_bps or 0.0)))            # Tier 2 handoff: max(0, peak - depletion_bps), continuous in both
        phi = self.cfg.permanent_fraction
        self.tier2.append({"tier": 2, "venue": venue, "ts": float(ts), "side": "buy" if str(side).lower().startswith("b") else "sell", "qty": float(qty), "peak_fitted_bps": float(peak),
                           "depletion_bps": max(0.0, float(depletion_bps or 0.0)), "peak_used_bps": used, "persistent_bps": used * phi, "temporary_bps": used * (1.0 - phi)})
        if depletion_bps and depletion_bps > 0:
            self.counts["depletion_bps_total"] += float(depletion_bps)
            peak -= float(depletion_bps)
            if peak <= 0:
                self.counts["orders_peak_within_depletion"] += 1
                return None
        o = _Order(venue, float(ts), 1 if str(side).lower().startswith("b") else -1, float(peak))
        if self.orders and o.ts < self.orders[-1].ts:
            self._sorted = False
        self.orders.append(o)
        self._last_ts[venue] = max(self._last_ts[venue], o.ts)
        phi = self.cfg.permanent_fraction
        self._perm[venue] += o.sign * o.peak_bps * phi
        if phi < 1.0:
            self._live[venue].append(o)
        return o.peak_bps

    def record_tier1(self, venue: str, ts: float, side: str, qty: float, *, avg_bps: float, total_usdt: float, reference_notional: float, half_spread_bps: float | None) -> None:
        """Tier 1 of one aggressive order of ours (the venue adapter's walk): the average cost in bps against the touch at arrival, the extra in USDT and its touch notional, and the half-spread at
        arrival as its own figure (never added into Tier 1: the reference is the touch)."""
        self.tier1.append({"tier": 1, "venue": venue, "ts": float(ts), "side": side, "qty": float(qty), "avg_bps": float(avg_bps), "total_usdt": float(total_usdt),
                           "reference_notional": float(reference_notional), "half_spread_bps": None if half_spread_bps is None else float(half_spread_bps)})

    def tier_summary(self) -> dict:
        """The run's tiers, each line separate (owner 2 Dec): Tier 1 average bps (its total over the touch notional) and total USDT; the half-spread at arrival; Tier 2's persistent and temporary
        parts at the order (bps). No P&L with-versus-without Tier 2 is claimed from one run: fills change with Level 3, so that needs a paired run."""
        t1, t2 = self.tier1, self.tier2
        notional = sum(r["reference_notional"] for r in t1)
        usdt = sum(r["total_usdt"] for r in t1)
        hs = [r["half_spread_bps"] for r in t1 if r["half_spread_bps"] is not None]
        mean = lambda xs: (sum(xs) / len(xs)) if xs else None
        return {"mapping": "Tier 1 = Level 1 (the walk, against the touch at arrival); Tier 2 = Levels 2 and 3 (the response beyond the walk: max(0, peak - depletion_bps))",
                "tier_1": {"orders": len(t1), "reference_notional_usdt": notional, "total_usdt": usdt, "avg_bps": (usdt / notional * 1e4) if notional > 0 else None,
                           "label": "exact on the displayed book (the adapter's walk, our withheld takes removed); fees, funding and the hedge venue are not in it"},
                "half_spread": {"orders": len(hs), "mean_bps": mean(hs), "label": "at arrival, its own line: Tier 1's reference is the touch, so the half-spread is not inside it"},
                "tier_2": {"orders": len(t2), "peak_fitted_bps_mean": mean([r["peak_fitted_bps"] for r in t2]), "depletion_subtracted_bps_mean": mean([r["depletion_bps"] for r in t2]),
                           "persistent_bps_mean": mean([r["persistent_bps"] for r in t2]), "temporary_bps_mean": mean([r["temporary_bps"] for r in t2]),
                           "persistent_bps_sum": sum(r["persistent_bps"] for r in t2), "temporary_bps_sum": sum(r["temporary_bps"] for r in t2),
                           "permanent_fraction": self.cfg.permanent_fraction, "label": CURVE_LABEL + ": a curve fitted on public prints (no trader ids), not our order's proven causal effect; temporary = the decaying part at the order",
                           "total_cost_scaling": TOTAL_COST_SCALING},
                "handoff_limit": "accepted as flagged (owner 2 Dec), not fixed: the depletion is subtracted once, for the shift's whole life; after a withheld take is released the response is under-charged"}

    def own_shift_bps(self, venue: str, t: float) -> float:
        if venue not in self._perm:
            return 0.0
        phi = self.cfg.permanent_fraction
        if t > self._last_ts[venue] and t >= self._last_q[venue]:            # fast path: every order is in the past and time moves forward
            self._last_q[venue] = t
            total, keep = self._perm[venue], []
            for o in self._live[venue]:
                term = o.sign * o.peak_bps * (1.0 - phi) * self.g(t - o.ts)
                total += term
                if abs(term) > 1e-9:
                    keep.append(o)
            self._live[venue] = keep
            return total
        return sum(o.sign * o.peak_bps * (phi + (1.0 - phi) * self.g(t - o.ts)) for o in self.orders if o.venue == venue and o.ts < t)

    def cross_coefficient(self, from_venue: str, to_venue: str) -> float:
        c = self.cfg
        if (from_venue, to_venue) == ("bybit", "binance"):
            return c.cross_bybit_to_binance
        if (from_venue, to_venue) == ("binance", "bybit"):
            return c.cross_binance_to_bybit
        return 0.0

    def _horizon_row(self, from_venue: str, to_venue: str):
        table = getattr(self.cfg, "_cross_table", None)
        return table.get(f"{from_venue}->{to_venue}") if table else None

    def cross_k(self, from_venue: str, to_venue: str, age_s: float) -> float:
        """The cross coefficient at an order's age: B5's horizon row (linear between horizons, held after the last) or, without one, the scalar coefficient."""
        row = self._horizon_row(from_venue, to_venue)
        if row is None:
            return self.cross_coefficient(from_venue, to_venue)
        hs, ks = row
        if age_s >= hs[-1]:
            return ks[-1]
        i = bisect.bisect_right(hs, age_s) - 1
        if i < 0:
            return ks[0]
        return ks[i] + (ks[i + 1] - ks[i]) * (age_s - hs[i]) / (hs[i + 1] - hs[i])

    @property
    def cross_label(self) -> str | None:
        """B5: OBSERVATIONAL when any cross coefficient is non-zero (co-movement, not a causal effect of our trade); None when the other venue never moves."""
        table = getattr(self.cfg, "_cross_table", None) or {}
        nonzero = any(any(ks) for _hs, ks in table.values()) or self.cfg.cross_bybit_to_binance or self.cfg.cross_binance_to_bybit
        return CROSS_LABEL if nonzero else None

    def _cross_by_horizon(self, w: str, venue: str, t: float, row) -> float:
        """sum over our orders i on w before t of k(t - ts_i) x term_i(t) = k_last x own(w, t) + sum over the orders younger than the last horizon of (k(age) - k_last) x term_i(t)."""
        hs, ks = row
        k_last, h_last = ks[-1], hs[-1]
        total = k_last * self.own_shift_bps(w, t) if k_last else 0.0
        phi = self.cfg.permanent_fraction
        for o in reversed(self.orders):
            age = t - o.ts
            if age >= h_last:
                if self._sorted:
                    break
                continue
            if o.venue != w or age <= 0:
                continue
            total += (self.cross_k(w, venue, age) - k_last) * o.sign * o.peak_bps * (phi + (1.0 - phi) * self.g(age))
        return total

    def shift_bps(self, venue: str, t: float) -> float:
        total = self.own_shift_bps(venue, t)
        for w in self.ticks:
            if w != venue:
                row = self._horizon_row(w, venue)
                if row is not None:
                    total += self._cross_by_horizon(w, venue, t, row)
                    continue
                k = self.cross_coefficient(w, venue)
                if k:
                    total += k * self.own_shift_bps(w, t)
        return total

    def shift_ticks(self, venue: str, t: float, ref_price: float) -> int:
        """The shift as a whole number of the venue's OWN ticks at `ref_price`: the nearest tick, an exact half rounds TOWARD ZERO (owner 2 Dec), the same for buys and sells: 0.5, 1.5, 2.5 ticks
        -> 0, 1, 2 (Python's round() sent a tie to the even tick: 1.5 -> 2). A 1e-9 tick tolerance keeps a float-exact half a half."""
        x = self.shift_bps(venue, t) * ref_price / 1e4 / self.ticks[venue]
        n = math.ceil(abs(x) - 0.5 - 1e-9)
        return int(n if x >= 0 else -n)
