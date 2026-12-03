"""Venue presets: fees, latency profiles, tick/lot metadata.

Everything here is a *default*. Override per-run from the CLI or by passing a
modified VenueSpec into the backtester.

Fee sign convention (same as backtest/bybit_backtester.py):
    positive bps = cost paid,  negative bps = rebate earned.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from crypto_stat_arb.simulation.latency_model import BINANCE, BYBIT, DEFAULT_LATENCY_PRESET, LATENCY_PRESETS, VenueLatencySpec  # noqa: F401  (moved in Phase A; re-exported until Phase F)
from crypto_stat_arb.simulation.latency_model import OKX, preset_with_okx  # noqa: E402  (three-venue replay, owner 3 Dec)




# ── Fees ──────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class FeeSpec:
    maker_bps: float
    taker_bps: float


# Bybit spot VIP-0 is 10bps/10bps; the MM desk runs PostOnly with a rebate tier.
# Binance USD-M futures VIP-0 is 2.0/5.0, with BNB discount 1.8/4.5.
FEE_PRESETS: dict[str, FeeSpec] = {
    "bybit_perp_vip0":   FeeSpec(maker_bps=2.0,  taker_bps=5.5),
    "bybit_perp_mm":     FeeSpec(maker_bps=-0.5, taker_bps=5.5),   # MM rebate tier
    "bybit_spot_vip0":   FeeSpec(maker_bps=10.0, taker_bps=10.0),
    "bybit_spot_mm":     FeeSpec(maker_bps=-0.5, taker_bps=6.0),   # matches bybit_backtester.py
    "binance_perp_vip0": FeeSpec(maker_bps=2.0,  taker_bps=5.0),
    "binance_perp_bnb":  FeeSpec(maker_bps=1.8,  taker_bps=4.5),
    "binance_perp_mm":   FeeSpec(maker_bps=0.0,  taker_bps=3.0),   # MM program tier
    "binance_spot_vip0": FeeSpec(maker_bps=10.0, taker_bps=10.0),
}




# ── Venue ─────────────────────────────────────────────────────────────────────

@dataclass
class VenueSpec:
    name: str
    fees: FeeSpec
    latency: VenueLatencySpec
    # Tardis exchange id, used by fetch_tardis.py
    tardis_exchange: str = ""
    # If the feed carries local_ts we trust it as receive time; otherwise we
    # synthesise receive_ts = exchange_ts + feed latency sample.
    trust_local_ts: bool = True
    # Book deltas: how to interpret a "cancel" event's volume field.
    #   absolute    -> level is set to `volume`
    #   decremental -> level is reduced by `volume`
    #   hybrid      -> add/modify absolute, cancel decremental (Bybit collector)
    delta_semantics: str = "hybrid"
    # Full-snapshot resync cadence, seconds. Used to warn on book drift.
    snapshot_period_s: float = 1.0


def core_instrument_id(pair: str) -> str:
    """The core's instrument id for a backtester pair: SOLUSDT -> SOL-USDT-PERP."""
    base = pair[:-4] if pair.endswith("USDT") else pair
    return f"{base}-USDT-PERP"


def core_fee_specs(pair: str, bybit_tier: str, binance_tier: str, okx_tier: str | None = None) -> tuple[dict[str, FeeSpec], list[dict]]:
    """B2 step 4: the maker and taker rate of each venue from the core FeeSchedule (the rate that is booked, conservative policy applied), as floats for the simulator's hot path,
    and the config rows they came from. Floats are made once, here; the core stays Decimal. `okx_tier` (three-venue replay, owner 3 Dec): OKX's tier, only when OKX is a venue of the run
    (None = the two-venue rows, unchanged)."""
    from crypto_stat_arb.fees import Liquidity, schedule_for, tier_rows
    inst = core_instrument_id(pair)
    tiers = {BYBIT: bybit_tier, BINANCE: binance_tier, **({OKX: okx_tier} if okx_tier else {})}
    schedule = schedule_for(tiers, inst)
    specs = {v: FeeSpec(maker_bps=float(schedule.rate_bps(v.upper(), inst, Liquidity.MAKER)), taker_bps=float(schedule.rate_bps(v.upper(), inst, Liquidity.TAKER))) for v in tiers}
    return specs, tier_rows(tiers, inst)


def make_venues(
    latency_preset: str = DEFAULT_LATENCY_PRESET,
    bybit_fee_preset: str = "bybit_perp_mm",
    binance_fee_preset: str = "binance_perp_vip0",
    fee_specs: dict[str, FeeSpec] | None = None,
    okx_fee_preset: str | None = None,
) -> dict[str, VenueSpec]:
    """`fee_specs` (B2 step 4, the core schedule's rates): when given, the presets above are not read for fees. OKX (three-venue replay, owner 3 Dec) is added only when its fee is given
    (`fee_specs` with an OKX row, or `okx_fee_preset`): its latency is the core's OKX_LATENCY for the preset (ASSUMED, labelled there), its book updates carry absolute sizes (books channel),
    and its prints are the public trades channel. Without OKX the two venues are exactly as before."""
    lat = LATENCY_PRESETS[latency_preset]
    fee_of = (lambda venue, preset: fee_specs[venue]) if fee_specs is not None else (lambda venue, preset: FEE_PRESETS[preset])
    okx = {}
    if (fee_specs is not None and OKX in fee_specs) or (fee_specs is None and okx_fee_preset):
        okx = {OKX: VenueSpec(
            name=OKX,
            fees=fee_of(OKX, okx_fee_preset),
            latency=preset_with_okx(latency_preset, (OKX,))[OKX],
            tardis_exchange="okex-swap",
            trust_local_ts=True,
            delta_semantics="absolute",      # OKX books: each level's new absolute size, 0 deletes it (core adapters.normalize_okx_books)
            snapshot_period_s=0.0,
        )}
    return {**{
        BYBIT: VenueSpec(
            name=BYBIT,
            fees=fee_of(BYBIT, bybit_fee_preset),
            latency=lat[BYBIT],
            tardis_exchange="bybit",
            trust_local_ts=True,
            delta_semantics="hybrid",
            snapshot_period_s=1.0,
        ),
        BINANCE: VenueSpec(
            name=BINANCE,
            fees=fee_of(BINANCE, binance_fee_preset),
            latency=lat[BINANCE],
            tardis_exchange="binance-futures",
            trust_local_ts=True,
            delta_semantics="absolute",
            snapshot_period_s=0.0,   # Tardis L2 is pure incremental after bootstrap
        ),
    }, **okx}


def override_latency(venues: dict[str, VenueSpec], **per_venue_ms: float) -> dict[str, VenueSpec]:
    """e.g. override_latency(v, bybit_entry_ms=12.0, binance_feed_ms=50.0)."""
    out = {k: replace(v) for k, v in venues.items()}
    for key, value in per_venue_ms.items():
        venue, _, field_name = key.partition("_")
        if venue in out and hasattr(out[venue].latency, field_name):
            out[venue].latency = replace(out[venue].latency, **{field_name: float(value)})
    return out


# ── Instrument sizing ─────────────────────────────────────────────────────────

# Per-pair max position in BASE units. Keeps notional roughly comparable
# (~USD 20-50k) across instruments so cross-pair results are on one scale.
MAX_POSITION_BASE: dict[str, float] = {
    "BTCUSDT": 0.40,     "ETHUSDT": 12.0,    "BNBUSDT": 45.0,
    "SOLUSDT": 200.0,    "XRPUSDT": 25000.0, "DOGEUSDT": 150000.0,
    "ADAUSDT": 40000.0,  "AVAXUSDT": 900.0,  "LINKUSDT": 1600.0,
    "LTCUSDT": 300.0,    "DOTUSDT": 6000.0,  "TRXUSDT": 150000.0,
    "NEARUSDT": 8000.0,  "APTUSDT": 5000.0,  "ARBUSDT": 50000.0,
    "ATOMUSDT": 6000.0,  "AAVEUSDT": 180.0,  "ENAUSDT": 60000.0,
    "FILUSDT": 8000.0,   "INJUSDT": 1500.0,  "LDOUSDT": 20000.0,
    "MNTUSDT": 30000.0,  "ONDOUSDT": 30000.0,"OPUSDT": 25000.0,
    "SUIUSDT": 15000.0,  "TONUSDT": 8000.0,  "UNIUSDT": 3000.0,
    "VVVUSDT": 5000.0,   "WLDUSDT": 20000.0, "LITUSDT": 20000.0,
}

DEFAULT_MAX_POSITION_BASE = 1000.0


def max_position_for(pair: str) -> float:
    return MAX_POSITION_BASE.get(pair.upper(), DEFAULT_MAX_POSITION_BASE)


# The 30 pairs present in data/bybit/. Binance coverage must be fetched.
ALL_PAIRS: tuple[str, ...] = (
    "AAVEUSDT", "ADAUSDT", "APTUSDT", "ARBUSDT", "ATOMUSDT", "AVAXUSDT",
    "BNBUSDT", "BTCUSDT", "DOGEUSDT", "DOTUSDT", "ENAUSDT", "ETHUSDT",
    "FILUSDT", "INJUSDT", "LDOUSDT", "LINKUSDT", "LITUSDT", "LTCUSDT",
    "MNTUSDT", "NEARUSDT", "ONDOUSDT", "OPUSDT", "SOLUSDT", "SUIUSDT",
    "TONUSDT", "TRXUSDT", "UNIUSDT", "VVVUSDT", "WLDUSDT", "XRPUSDT",
)

# Widest window with near-complete coverage across data/bybit/.
DEFAULT_START_DATE = "2026-04-16"
DEFAULT_END_DATE = "2026-04-25"
