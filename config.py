from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from .instruments import InstrumentMaster
from .models import Instrument, d
from .risk import AccountRiskSnapshot, InventoryModel, InventoryPolicy, RiskLimits
from .time_integrity import TimePolicy
from .quality import QualityThresholds
from .execution import OrderTimeoutPolicy, ResidualPolicy, UnwindUrgency
from .fees import FeeSchedule, parse_effective_ns
from .orderbook import BookSanityPolicy
from .monitoring import MonitoringThresholds
from .config_schema import validate_config_keys
from .credentials import reject_plaintext_credentials


@dataclass(frozen=True, slots=True)
class AppConfig:
    strategy_id: str
    instrument_id: str
    venues: tuple[str, ...]                     # K3B phase 2 step 3 (owner 2 Dec): N venues by type; more than two are refused at session start until step 8
    quantity: Decimal
    entry_bps: Decimal
    min_net_edge_bps: Decimal
    max_book_age_ns: int
    initial_capital_by_venue: dict[str, Decimal]
    risk_limits: RiskLimits
    time_policy: TimePolicy
    quality_thresholds: QualityThresholds
    residual_policy: ResidualPolicy
    account_risk_snapshots: dict[str, AccountRiskSnapshot]
    monitoring_thresholds: MonitoringThresholds
    instruments: InstrumentMaster
    latency: dict[str, Any] | None = None
    order_timeout_policy: OrderTimeoutPolicy = OrderTimeoutPolicy()
    book_sanity: BookSanityPolicy = BookSanityPolicy()
    drain_horizon_ns: int = 10_000_000_000
    performance: dict[str, Any] = field(default_factory=dict)
    execution_mode: str = "INTERNAL_SIMULATION"
    # Where the config came from: 'profile:<name>' (raw_config_from_profile, which applies the safe-config checks) or 'config_file'. Real orders (VENUE_TESTNET) are refused for anything but a profile.
    origin: str = "config_file"
    # oms.rate_limits: scoped venue rate limits (EMS02): enabled, quote_share, quote_min_free (owner 12 Nov: new quotes use at most quote_share of each window and leave quote_min_free requests free;
    # hedges, unwinds, flattens and cancels have the whole window). Empty = defaults (enabled, 0.8, 2).
    rate_limits: dict[str, Any] = field(default_factory=dict)
    strategies: dict[str, Any] = field(default_factory=dict)
    inventory_policy: InventoryPolicy = field(default_factory=InventoryPolicy)
    # ``funding``: perpetual funding settlement (ECO02, see funding.py).
    funding: dict[str, Any] = field(default_factory=dict)
    # ``risk.borrow``: spot borrow lines and recalls (ECO03, see borrow.py).
    borrow: dict[str, Any] = field(default_factory=dict)
    # ``risk.margin``: risk tiers, collateral, cross/isolated, liquidation (ECO04, margin.py).
    margin: Any = None
    # ``risk.transfers``: inter-venue transfer routes and rebalancing (ECO05, transfers.py).
    transfers: dict[str, Any] = field(default_factory=dict)
    # K3 (owner 27 Nov, owner decision 4 as proposed): ``strategy.hedge_venues``: venues that only HEDGE (OKX demo), kept apart from ``venues`` (the strategy's pair is unchanged). Validated at load;
    # TradingSession REFUSES a non-empty list at start until the third-venue wiring and owner decision 7 exist (see TradingSession: HEDGE_VENUES_NOT_WIRED). Empty (the default): nothing changes.
    hedge_venues: tuple[str, ...] = ()
    # Coordinator queue item 5 (owner 3 Dec; B3, core fb35066): oms.private_stream.okx_postonly_cancel_source, handed to the PrivateStreamRouter (OKX cancelSource 31 = post-only reject). OFF.
    okx_postonly_cancel_source: bool = False
    # P10 / P8 (owner 3 Dec): the profile's `operations` block (alerts_outbound, operator_control, monitor_session_state, economics_open_basis; persist_stops and
    # lot_residual_alarm_blocks go to the residual policy). Empty (every profile today) = nothing changes.
    operations: dict[str, Any] = field(default_factory=dict)
    # SOR AND DESK ORDER (owner 5 Dec): the profile's `sor` block (parent order, parent residual, margin plan, venue budgets, self-trade prevention). Empty (every profile today) = nothing is built.
    sor: dict[str, Any] = field(default_factory=dict)
    # Part 3 item 2 (owner 2 Dec): `venue_state.depth_quality` in the core config, so a paper or live session builds the depth-quality tracker (VenueState) and wires the feed gap hook exactly as the
    # replay does (build_live_views; TradingSession.attach_depth_quality). False (absent, every profile): nothing is built.
    depth_quality: bool = False
    # Live-path gap (owner 5 Dec, "close it"): the profile's whole `venue_state` block, from which build_live_views builds each venue's VenueStateConfig, as the replay does. Empty (every profile
    # without the block) = VenueStateConfig's defaults, as today.
    venue_state: dict[str, Any] = field(default_factory=dict)

    @property
    def trading_venues(self) -> tuple[str, ...]:
        """The strategy's venues, then the hedge-only venues: every venue an order may go to (every per-venue start check must cover these)."""
        return tuple(self.venues) + tuple(self.hedge_venues)


def _optional_decimal(value: Any, default: str | None) -> Decimal | None:
    if value is None and default is None:
        return None
    return d(default if value is None else value)


def _inventory_policy(raw: dict) -> InventoryPolicy:
    """``risk.inventory``: ``{"model": "pre_funded", "initial_base_by_venue":
    {"BINANCE": "0.05", ...}}``. Quote balances default to
    ``risk.initial_capital_by_venue``. Missing section: UNCONSTRAINED."""
    risk = raw.get("risk", {})
    section = risk.get("inventory") or {}
    model = InventoryModel(str(section.get("model", "unconstrained")).upper())
    quote = section.get("initial_quote_by_venue", risk.get("initial_capital_by_venue", {}))
    policy = InventoryPolicy(
        model=model,
        instrument_id=str(raw["strategy"]["instrument_id"]),
        initial_base_by_venue={str(v): d(q) for v, q in (section.get("initial_base_by_venue") or {}).items()},
        initial_quote_by_venue={str(v): d(q) for v, q in quote.items()},
    )
    if model == InventoryModel.PRE_FUNDED:
        venues = set(raw["strategy"]["venues"])
        missing = venues - set(policy.initial_base_by_venue)
        if missing:
            raise ValueError(f"pre_funded inventory needs initial_base_by_venue for {sorted(missing)}")
        missing = venues - set(policy.initial_quote_by_venue)
        if missing:
            raise ValueError(f"pre_funded inventory needs quote balances for {sorted(missing)}")
    return policy


def _perpetual_fields(x: dict) -> dict[str, Any]:
    """Contract terms of a perpetual; unsupported terms fail closed at load."""
    from .funding import is_perpetual

    product_type = str(x.get("product_type", "SPOT")).upper()
    if not is_perpetual(product_type):
        return {}
    contract_type = str(x.get("contract_type", "LINEAR")).upper()
    if contract_type not in ("LINEAR", "INVERSE"):
        raise ValueError(f"{x['instrument_id']}: contract_type must be LINEAR or INVERSE")
    if contract_type == "INVERSE":
        raise ValueError(
            f"{x['instrument_id']}: inverse perpetuals are not supported yet "
            "(fill and position accounting is linear only)"
        )
    multiplier = d(x.get("contract_multiplier", "1"))
    if multiplier != 1:
        raise ValueError(
            f"{x['instrument_id']}: contract_multiplier {multiplier} is not supported yet "
            "(the trade ledger books quantity x price without a multiplier)"
        )
    interval_minutes = x.get("funding_interval_minutes")
    if interval_minutes is None and x.get("funding_interval_hours") is not None:
        interval_minutes = d(x["funding_interval_hours"]) * 60
    if interval_minutes is None or d(interval_minutes) <= 0:
        # Without a schedule a missing rate record leaves no trace, so missing
        # funding data could not be detected.
        raise ValueError(
            f"{x['instrument_id']}: a perpetual needs funding_interval_hours or "
            "funding_interval_minutes"
        )
    return {
        "contract_multiplier": multiplier,
        "inverse": False,
        "settlement_asset": str(x.get("settlement_asset") or x["quote"]),
        "funding_interval_ns": int(d(interval_minutes or 0) * 60 * 1_000_000_000),
        "funding_anchor_ns": parse_effective_ns(x.get("funding_anchor")),
        "funding_rate_cap": d(x["funding_rate_cap"]) if x.get("funding_rate_cap") not in (None, "") else None,
        "funding_rate_floor": d(x["funding_rate_floor"]) if x.get("funding_rate_floor") not in (None, "") else None,
    }


def _venue_limit_fields(x: dict) -> dict:
    """15 Oct item 3: the optional venue order limits of an instrument row (absent = None = not checked)."""
    return {k: d(x[k]) for k in ("max_quantity", "max_market_quantity", "price_band_up_ratio", "price_band_down_ratio") if x.get(k) not in (None, "")}


def load_config(path: Path) -> tuple[AppConfig, dict]:
    return config_from_raw(json.loads(path.read_text(encoding="utf-8")))


def _positive_ns(seconds: Any, name: str) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds < float("inf"):
        raise ValueError(f"{name} must be a number of seconds above 0 (absent = off), got {seconds!r}")
    return int(seconds * 1e9)


def config_from_raw(raw: dict) -> tuple[AppConfig, dict]:
    """The config file's content (already parsed) to the validated AppConfig. The one place that turns the schema into objects: a file (`load_config`) and a run profile
    (`raw_config_from_profile`) both end here."""
    reject_plaintext_credentials(raw)
    validate_config_keys(raw)
    _validate_strategy_venues(raw)
    instruments = [
        Instrument(
            instrument_id=x["instrument_id"],
            venue=x["venue"],
            symbol=x["symbol"],
            base=x["base"],
            quote=x["quote"],
            tick_size=d(x["tick_size"]),
            quantity_step=d(x["quantity_step"]),
            min_quantity=d(x["min_quantity"]),
            min_notional=d(x["min_notional"]),
            taker_fee_bps=d(x["taker_fee_bps"]),
            status=x.get("status", "TRADING"),
            product_type=str(x.get("product_type", "SPOT")).upper(),
            leverage=d(x.get("leverage", "1")),
            maker_fee_bps=(
                d(x["maker_fee_bps"]) if x.get("maker_fee_bps") is not None else None
            ),
            effective_from_ns=parse_effective_ns(x.get("effective_from")),
            borrow_applicable=bool(x.get("borrow_applicable", False)),
            **_perpetual_fields(x),
            **_venue_limit_fields(x),
        )
        for x in raw["instruments"]
    ]
    from .cross_venue import check_instrument_compatibility

    check_instrument_compatibility(instruments, raw["strategy"]["instrument_id"], raw["strategy"]["venues"])
    from .capabilities import capabilities

    for x in raw["instruments"]:
        if x["instrument_id"] == raw["strategy"]["instrument_id"] and x["venue"] in raw["strategy"]["venues"]:
            capabilities(x["venue"], str(x.get("product_type", "SPOT")))   # fails closed if unknown
    inventory = _inventory_policy(raw)
    if inventory.model == InventoryModel.PRE_FUNDED and any(
        i.settlement_asset and i.instrument_id == raw["strategy"]["instrument_id"]
        for i in instruments
    ):
        raise ValueError(
            "pre_funded spot inventory does not apply to a perpetual instrument "
            "(margin accounting is not modelled yet)"
        )
    instrument_master = InstrumentMaster(
        instruments, FeeSchedule.from_config(raw.get("fees", []))
    )
    for row in raw.get("instrument_status_events", []):
        instrument_master.apply_status(
            row["venue"], row["instrument_id"],
            effective_from_ns=parse_effective_ns(row["effective_from"]),
            source=str(row.get("source", "config")),
            status=row.get("status"),
            learned_ts_ns=parse_effective_ns(row["learned_at"]) if row.get("learned_at") else None,      # B1 (REF03): when it became known (optional)
            **{
                key: d(row[key])
                for key in ("tick_size", "quantity_step", "min_quantity", "min_notional")
                if row.get(key) is not None
            },
        )
    instrument_master.use_learned_time = bool((raw.get("instrument_revisions") or {}).get("use_learned_time", False))     # B1 (REF03) switch, OFF by default
    timeout_config = raw.get("oms", {}).get("timeouts", {})
    sanity_config = raw.get("book_sanity", {})
    risk = raw["risk"]
    time_config = raw.get("time", {})
    quality_config = raw.get("quality", {})
    residual_config = raw.get("oms", {}).get("residual", {})
    monitoring_config = raw.get("monitoring", {})
    cfg = AppConfig(
        strategy_id=raw["strategy"]["strategy_id"],
        instrument_id=raw["strategy"]["instrument_id"],
        venues=tuple(raw["strategy"]["venues"]),  # type: ignore[arg-type]
        hedge_venues=_hedge_venues(raw),
        okx_postonly_cancel_source=bool(((raw.get("oms") or {}).get("private_stream") or {}).get("okx_postonly_cancel_source", False)),
        operations=dict(raw.get("operations") or {}),
        sor=dict(raw.get("sor") or {}),
        depth_quality=bool((raw.get("venue_state") or {}).get("depth_quality", False)),
        venue_state=dict(raw.get("venue_state") or {}),
        quantity=d(raw["strategy"]["quantity"]),
        entry_bps=d(raw["strategy"]["entry_bps"]),
        min_net_edge_bps=d(raw["strategy"]["min_net_edge_bps"]),
        max_book_age_ns=int(raw["strategy"]["max_book_age_ms"]) * 1_000_000,
        initial_capital_by_venue={
            str(venue): d(amount)
            for venue, amount in risk.get("initial_capital_by_venue", {}).items()
        },
        inventory_policy=inventory,
        risk_limits=RiskLimits(
            max_order_notional=d(risk["max_order_notional"]),
            max_gross_notional=d(risk["max_gross_notional"]),
            max_residual_base=d(risk["max_residual_base"]),
            max_book_age_ns=int(raw["strategy"]["max_book_age_ms"]) * 1_000_000,
            max_position_base=d(risk.get("max_position_base", "Infinity")),
            # Defaults to the per-venue position limit, the most a single
            # failed leg could ever leave on one venue.
            max_legging_exposure_base=d(risk.get(
                "max_legging_exposure_base", risk.get("max_position_base", "Infinity")
            )),
            max_cash_reserved=d(risk.get("max_cash_reserved", "Infinity")),
            max_margin_reserved=d(risk.get("max_margin_reserved", "Infinity")),
            max_message_capacity=int(
                risk.get("max_message_capacity", 1_000_000_000)
            ),
            max_price_deviation_bps=d(
                risk.get("max_price_deviation_bps", "Infinity")
            ),
            max_strategy_package_notional=d(
                risk.get("max_strategy_package_notional", "Infinity")
            ),
            max_strategy_gross_notional=d(
                risk.get("max_strategy_gross_notional", "Infinity")
            ),
            max_strategy_net_notional=d(
                risk.get("max_strategy_net_notional", "Infinity")
            ),
            max_instrument_gross_notional=d(
                risk.get("max_instrument_gross_notional", "Infinity")
            ),
            max_venue_gross_notional=d(
                risk.get("max_venue_gross_notional", "Infinity")
            ),
            strategy_gross_limits={
                str(key): d(value)
                for key, value in risk.get("strategy_gross_limits", {}).items()
            },
            strategy_net_limits={
                str(key): d(value)
                for key, value in risk.get("strategy_net_limits", {}).items()
            },
            instrument_gross_limits={
                str(key): d(value)
                for key, value in risk.get("instrument_gross_limits", {}).items()
            },
            venue_gross_limits={
                str(key): d(value)
                for key, value in risk.get("venue_gross_limits", {}).items()
            },
        ),
        time_policy=TimePolicy(
            max_event_latency_ns=int(time_config.get("max_event_latency_ms", 60_000)) * 1_000_000,
            max_feed_age_ns=int(time_config.get("max_feed_age_ms", raw["strategy"]["max_book_age_ms"])) * 1_000_000,
            max_cross_venue_skew_ns=int(time_config.get("max_cross_venue_skew_ms", raw["strategy"]["max_book_age_ms"])) * 1_000_000,
            max_host_offset_ns=int(time_config.get("max_host_offset_ms", 100)) * 1_000_000,
            max_host_drift_ppm=float(time_config.get("max_host_drift_ppm", 500.0)),
            negative_latency_tolerance_ns=int(
                float(time_config.get("negative_latency_tolerance_ms", 0)) * 1_000_000
            ),
            correct_host_offset=bool(time_config.get("correct_host_offset", False)),
            host_offset_quantile=float(time_config.get("host_offset_quantile", 0.01)),
            host_offset_window=int(time_config.get("host_offset_window", 2_000)),
            host_offset_min_samples=int(time_config.get("host_offset_min_samples", 20)),
            max_feed_delay_ns=(
                None if time_config.get("max_feed_delay_ms") is None
                else int(float(time_config["max_feed_delay_ms"]) * 1_000_000)
            ),
        ),
        quality_thresholds=QualityThresholds(
            min_events=int(quality_config.get("min_events", 1)),
            max_gaps=int(quality_config.get("max_gaps", 0)),
            max_stale_intervals=int(quality_config.get("max_stale_intervals", 0)),
            max_crossed_books=int(quality_config.get("max_crossed_books", 0)),
            max_duplicates=int(quality_config.get("max_duplicates", 0)),
            max_out_of_order=int(quality_config.get("max_out_of_order", 0)),
            max_schema_exceptions=int(quality_config.get("max_schema_exceptions", 0)),
            max_rejected_partitions=int(quality_config.get("max_rejected_partitions", 0)),
            max_negative_latency=int(quality_config.get("max_negative_latency", 0)),
            max_impossible_latency=int(quality_config.get("max_impossible_latency", 0)),
            max_unknown_instrument_rules=int(quality_config.get("max_unknown_instrument_rules", 0)),
            max_persistence_lag_ns=int(quality_config.get("max_persistence_lag_ms", 5000)) * 1_000_000,
            max_unpersisted_bytes=int(quality_config.get("max_unpersisted_bytes", 0)),
            max_price_jumps=int(quality_config.get("max_price_jumps", 0)),
            max_wide_spreads=int(quality_config.get("max_wide_spreads", 0)),
            max_invalid_levels=int(quality_config.get("max_invalid_levels", 0)),
            max_invalid_trades=int(quality_config.get("max_invalid_trades", 0)),
            max_silent_feeds=int(quality_config.get("max_silent_feeds", 0)),
        ),
        residual_policy=ResidualPolicy(
            max_residual_base=d(
                residual_config.get("max_residual_base", risk["max_residual_base"])
            ),
            max_residual_age_ns=int(
                residual_config.get("max_residual_age_ms", 5_000)
            ) * 1_000_000,
            hedge_venue_priority=tuple(
                residual_config.get("hedge_venue_priority", raw["strategy"]["venues"])
            ),
            max_residual_base_by_venue=tuple((str(v), d(c)) for v, c in (residual_config.get("max_residual_base_by_venue") or {}).items()),   # K3B phase 2 step 2: three or more venues only
            unwind_urgency=UnwindUrgency(
                residual_config.get("unwind_urgency", "NORMAL")
            ),
            unwind_price_slippage_bps=d(
                residual_config.get("unwind_price_slippage_bps", "15")
            ),
            allow_risk_reducing_under_stop=bool(
                residual_config.get("allow_risk_reducing_under_stop", True)
            ),
            max_unwind_attempts=int(residual_config.get("max_unwind_attempts", 3)),
            max_one_sided_notional=d(
                residual_config.get("max_one_sided_notional", "Infinity")
            ),
            hold_new_risk_on_breach=bool(
                residual_config.get("hold_new_risk_on_breach", True)
            ),
            kill_after_ns=(
                int(residual_config["kill_after_ms"]) * 1_000_000
                if residual_config.get("kill_after_ms") is not None else None
            ),
            unwind_no_venue_alarm=bool(residual_config.get("unwind_no_venue_alarm", False)),      # owner 30 Nov H04 R1/R2 (2 Dec, OFF)
            aggressive_unwind_band_bps=d(residual_config["aggressive_unwind_band_bps"]) if residual_config.get("aggressive_unwind_band_bps") is not None else None,   # owner 3 Dec item 2
            exhausted_flatten=bool(residual_config.get("exhausted_flatten", False)),
            parent_max_residual_base=(d((raw.get("sor") or {})["parent_max_residual_base"]) if (raw.get("sor") or {}).get("parent_max_residual_base") is not None else None),    # SOR part 2 (OFF)
            parent_hedge_deadline_ns=(int(float((raw.get("sor") or {})["parent_hedge_deadline_s"]) * 1e9) if (raw.get("sor") or {}).get("parent_hedge_deadline_s") is not None else None),
            clock_from_venue_time=bool(residual_config.get("clock_from_venue_time", False)),                               # Step 1e, 7 Dec (OFF)
            order_purpose=bool(residual_config.get("order_purpose", False)),                                               # Step 1c, 7 Dec (OFF)
            order_identity=bool(residual_config.get("order_identity", False)),                                             # plan gap row 3, 10 Dec (OFF)
            unwind_maker_venue_first=bool(residual_config.get("unwind_maker_venue_first", False)),
            unwind_leave_closable=bool(residual_config.get("unwind_leave_closable", False)),                               # Step 8b finding, owner 7 Dec option (a) (OFF)                         # REMAINING ORDER 4 Dec, Part 1.1 (OFF)                                       # owner 3 Dec item 3
            pair_positions=str(residual_config.get("pair_positions", "recompute")),                                        # 14 Dec (OFF = recompute)
            running_totals=str(residual_config.get("running_totals", "recompute")),                                        # 14 Dec (OFF = recompute)
            fill_one_save=bool(residual_config.get("fill_one_save", False)),                                               # 16 Dec (OFF)
            message_one_save=tuple(residual_config.get("message_one_save") or ()),                                          # 23 Dec (OFF)
            hedge_lane_early=bool(residual_config.get("hedge_lane_early", False)),                                         # 23 Dec (OFF)
            hedge_records_after_send=bool(residual_config.get("hedge_records_after_send", False)),                         # 31 Dec (OFF)
            unsent_orders_final=bool(residual_config.get("unsent_orders_final", False)),                                   # 16 Dec (OFF)
            journal_outage_limit_ns=(_positive_ns(residual_config["journal_outage_limit_s"], "oms.journal_outage_limit_s") if residual_config.get("journal_outage_limit_s") is not None else None),   # 23 Dec F4b (OFF)
            events_on_change=bool(residual_config.get("events_on_change", False)),                                         # coordinator queue item 4 (owner 3 Dec)
            persist_stops=bool((raw.get("operations") or {}).get("persist_stops", False)),                                 # P10 fixes 3/5 (owner 3 Dec)
            lot_residual_alarm_blocks=bool((raw.get("operations") or {}).get("lot_residual_alarm_blocks", False)),         # P10 fix 6 (owner 3 Dec)
            decision_status=dict(residual_config.get("decision_status", {})),
            decision_notes=dict(residual_config.get("decision_notes", {})),
        ),
        account_risk_snapshots={
            str(venue): AccountRiskSnapshot(
                venue=str(venue),
                available_cash=d(row.get("available_cash", "Infinity")),
                available_margin=d(row.get("available_margin", "Infinity")),
                margin_enabled=bool(row.get("margin_enabled", False)),
                collateral_balance=d(row.get("collateral_balance", "Infinity")),
                initial_margin_rate=d(row.get("initial_margin_rate", "0")),
                maintenance_margin_rate=d(
                    row.get("maintenance_margin_rate", "0")
                ),
                liquidation_buffer_rate=d(
                    row.get("liquidation_buffer_rate", "0.25")
                ),
            )
            for venue, row in risk.get("margin_accounts", {}).items()
        },
        monitoring_thresholds=MonitoringThresholds(
            max_data_age_ns=int(monitoring_config.get(
                "max_data_age_ms", raw["strategy"]["max_book_age_ms"]
            )) * 1_000_000,
            min_partition_completeness=float(monitoring_config.get(
                "min_partition_completeness", 1.0
            )),
            max_gaps=int(monitoring_config.get("max_gaps", 0)),
            max_invalid_books=int(monitoring_config.get("max_invalid_books", 0)),
            max_schema_mismatches=int(monitoring_config.get(
                "max_schema_mismatches", 0
            )),
            min_replay_events_per_second=float(monitoring_config.get(
                "min_replay_events_per_second", 1.0
            )),
            max_reconnects=int(monitoring_config.get("max_reconnects", 5)),
            max_stale_disconnects=int(monitoring_config.get(
                "max_stale_disconnects", 0
            )),
            max_persistence_lag_ns=int(monitoring_config.get(
                "max_persistence_lag_ms", 5000
            )) * 1_000_000,
            max_order_rejects=int(monitoring_config.get("max_order_rejects", 0)),
            max_open_residual_base=float(monitoring_config.get(
                "max_open_residual_base", risk["max_residual_base"]
            )),
            max_dispatch_latency_ns=int(monitoring_config.get(
                "max_dispatch_latency_ms", 10
            )) * 1_000_000,
            max_rate_limit_utilization=float(monitoring_config.get(
                "max_rate_limit_utilization", 0.90
            )),
            max_unhealthy_connectors=int(monitoring_config.get(
                "max_unhealthy_connectors", 0
            )),
            max_active_kill_switches=int(monitoring_config.get(
                "max_active_kill_switches", 0
            )),
        ),
        instruments=instrument_master,
        latency=raw.get("latency"),
        rate_limits=dict(raw.get("oms", {}).get("rate_limits", {})),
        order_timeout_policy=OrderTimeoutPolicy(
            report_timeout_ns=int(timeout_config.get("report_timeout_ms", 2_000)) * 1_000_000,
            query_interval_ns=int(timeout_config.get("query_interval_ms", 500)) * 1_000_000,
            max_queries=int(timeout_config.get("max_queries", 3)),
            kill_on_unresolved=bool(timeout_config.get("kill_on_unresolved", True)),
            maker_ack_deadline=bool(timeout_config.get("maker_ack_deadline", False)),
            cancel_owed_resends=int(timeout_config.get("cancel_owed_resends", 0)),
            stream_amended_fills=tuple(str(v) for v in timeout_config.get("stream_amended_fills") or ()),          # 13 Dec: absent = off
            restart_adopt_resting_orders=bool(timeout_config.get("restart_adopt_resting_orders", False)),          # restart fixes (owner 10 Dec): absent = off
            restart_never_placed_after_ns=(int(timeout_config["restart_never_placed_after_ms"]) * 1_000_000 if timeout_config.get("restart_never_placed_after_ms") is not None else None),
        ),
        book_sanity=BookSanityPolicy(
            max_mid_jump_bps=_optional_decimal(
                sanity_config.get("max_mid_jump_bps", "500"), None
            ),
            max_spread_bps=_optional_decimal(
                sanity_config.get("max_spread_bps", "500"), None
            ),
            jump_confirmation_updates=int(
                sanity_config.get("jump_confirmation_updates", 3)
            ),
        ),
        drain_horizon_ns=int(
            raw.get("backtest", {}).get("drain_horizon_ms", 10_000)
        ) * 1_000_000,
        performance=dict(raw.get("performance", {})),
        execution_mode=str(raw.get("execution_mode", "INTERNAL_SIMULATION")).upper(),
        origin=str(raw.get("origin", "config_file")),
        strategies=dict(raw.get("strategies", {})),
        funding=dict(raw.get("funding", {})),
        borrow=_borrow_section(raw),
        margin=_margin_section(raw, instruments),
        transfers=_transfer_section(raw),
    )
    return cfg, raw


# -- Safe-config checks (Track A item 4, owner 11 Nov): the rules that refuse an unsafe run live HERE, once. The backtester's profile loader and the live and paper builder
# (`raw_config_from_profile` below) both call them, so a live or paper run refuses what the backtest refuses. -----------------------------------------------------------------------------------------
class UnsafeConfigError(ValueError):
    """A profile disables a MANDATORY control or asks for a physically impossible setup outside a labelled sensitivity run."""


@dataclass(frozen=True)
class MandatoryControl:
    key: str                  # dotted path into the profile document
    forbidden: tuple = ()     # the values that count as "disabled" (rejected outside legacy_v0)
    note: str = ""


MANDATORY_CONTROLS: tuple[MandatoryControl, ...] = (
    MandatoryControl('arb.dispatch_mode', ('simultaneous',), 'the hedge waits for the maker fill (Method A)'),
    MandatoryControl('valuation', ('last_mark',), 'R11: open position marked at the common timestamp [OLD ENGINE ONLY (W12 item 2, 2 Dec): the session runtime does not read this key]'),
    MandatoryControl('equity_bridge', ('off', None), 'ledger identity checked at the end of every run [OLD ENGINE ONLY (W12 item 2, 2 Dec): the session runtime does not read this key]'),
    MandatoryControl('enforce_book_state', (False,), 'no pricing or fills from a non-valid book (WP4)'),
    MandatoryControl('trade_dedupe', ('off', None), 'trades de-duplicated (native id when present)'),
    MandatoryControl('delta_uses_book_size', (False,), 'depth-size fix'),
    MandatoryControl('maker.share_trade_volume', (False,), 'one print fills own orders once in total'),
    MandatoryControl('maker.dedupe_trade_depth', (False,), 'the same execution is charged once'),
    MandatoryControl('maker.exchange_time_eligibility', (False,), 'causal fills: nothing executed before arrival fills us'),
    MandatoryControl('arb.count_pending_exposure', (False,), 'in-flight / pending exposure counts toward the limits'),
    MandatoryControl('arb.count_unknown_exposure', (False,), 'UNKNOWN orders count toward the limits'),
    MandatoryControl('arb.maker_max_age_s', (0, 0.0, None), 'order lifetime set'),
    MandatoryControl('timing.dead_feed_s', (None, 0, 0.0), 'dead-feed gate (WP3)'),
    MandatoryControl('breaker', (None, False), 'circuit breaker configured'),
    MandatoryControl('hedge_faults.response', ('legacy',), 'recovery policy, not the latency-free oracle'),
    MandatoryControl('cancel_time_basis', ('receive',), 'cancels take effect on exchange time (D-03)'),
    MandatoryControl('timing.truth_books', (False,), 'venue-truth books for arrivals (WP3)'),
    MandatoryControl('arb.net_ceiling_multiple', (), '1.0 in the perp profile — DECISION_PENDING (1x vs fill headroom)'),
    MandatoryControl('margin', (None,), 'margin model configured in a perp profile'),
    MandatoryControl('postonly_reject_model', ('off', None), 'perp profile: PostOnly would-cross orders are rejected at exchange arrival time (lifecycle task 5); perp profiles only [OLD ENGINE ONLY (W12 item 2, 2 Dec): the session runtime does not read this key]'),
    MandatoryControl('product_fee_consistency', (False,), "fee preset must match the venue's product"),
    MandatoryControl('execution.one_hedge_child', ('off',), 'execution layer: one live hedge child per hedge intent (counted, or refused in enforce mode)'),
    MandatoryControl('execution.risk_reservation', ('off',), 'execution layer: primary exposure is checked and reserved in one call and released at the terminal state (counted, or refused in enforce mode)'),
)
MANDATORY_BY_KEY = {c.key: c for c in MANDATORY_CONTROLS}


@dataclass(frozen=True)
class RealOrderRequirement:
    key: str                  # dotted path into the profile document
    required: tuple           # the values a profile used with real orders may have
    note: str = ""


# Owner 13 Nov: switches that are OFF in the older reference profiles (so they cannot sit in MANDATORY_CONTROLS, which every non-legacy profile must pass) but that any profile used with
# REAL orders (live, paper against a venue, testnet drills) must have ON. Backtests of the older profiles are unaffected; v1_9 and every later profile meet them.
REAL_ORDER_REQUIRED: tuple[RealOrderRequirement, ...] = (
    RealOrderRequirement('oms.maker_ack_deadline', (True,), 'a sent PostOnly quote is watched from the send: an unanswered submit is queried, timed out and the kill switch trips (case 2l)'),
    RealOrderRequirement('oms.rate_limits.quote_share', (0.7,), 'new quotes use at most 70% of each rate-limit window (owner 13 Nov; ASSUMED share: no venue data); hedges, unwinds and flattens never wait behind a quote and are never refused by the limiter, cancels are unrestricted'),
    RealOrderRequirement('oms.rate_limits.quote_min_free', (2,), 'a new quote always leaves at least 2 requests of the window free (owner 13 Nov; ASSUMED)'),
    RealOrderRequirement('oms.account_fee_check', (True,), "at live/paper start-up the account's own SOLUSDT maker/taker rate is read on both venues and the session refuses to start if one differs from the profile's fee_presets or cannot be read (owner 13 Nov; crypto_stat_arb.fees.verify_account_fee_rates, LivePaperSession). The headline VIP 5 / VIP 9 presets are PUBLIC_SCHEDULE_UNVERIFIED: expect a refusal until the presets equal the account's rates"),
    RealOrderRequirement('hedge_faults.silent_carry_bound', ('below_one_lot',), 'a failed hedge always unwinds whatever its size; only a remainder below one hedge-venue lot is carried silently'),
    RealOrderRequirement('arb.requote_delay_after_withdraw_s', (1.0,), 'owner 16 Nov (limit A7): a quote withdrawn by validity is not placed again on the same venue and side for 1 s (ASSUMED), so a flickering edge cannot become a stream of orders'),
    RealOrderRequirement('oms.session_limits.order_rate.per_s', (2.0,), 'owner 16 Nov (limit A1): at most 2 new maker orders or amends per second per venue sustained (token bucket), skipped and never queued; hedges, unwinds and cancels are never refused'),
    RealOrderRequirement('oms.session_limits.order_rate.burst', (5,), 'owner 16 Nov (limit A1): bursts of up to 5'),
    RealOrderRequirement('oms.session_limits.daily_loss_stop_usdt_per_sol_of_clip', (-5.0,), 'owner 16 Nov (limit A2): realised plus marked P&L since 00:00 UTC (or the session start) at or below -5 USDT per SOL of clip trips a latched kill switch: quotes cancelled, no new risk, hedges in flight finish'),
    RealOrderRequirement('oms.session_limits.clock_offset.max_uncertainty_ms', (5.0,), 'owner 16 Nov (limit A3): no new quotes while the clock offset is unknown or its uncertainty is above 5 ms (server-time probe); hedges continue; a real-order session refuses to start without a clock source'),
    RealOrderRequirement('oms.session_limits.margin_warning.free_margin_multiple', (10.0,), 'owner 16 Nov (limit A4): no new quotes in a margin WARNING (not a missing price) or with free margin below 10x the initial margin at the hard cap; resumes after recovery with hysteresis'),
    RealOrderRequirement('oms.session_limits.missing_marks_kill_s', (60.0,), 'owner 16 Nov (limit A5): a margin price pause longer than 60 s trips a latched kill switch'),
    RealOrderRequirement('oms.session_limits.tier_table', ('read_at_start',), "owner 16 Nov (limit A6): each account's own risk-limit / leverage brackets are read at start-up and replace the ASSUMED margin tiers; the session refuses to start if they cannot be read"),
    RealOrderRequirement('oms.session_limits.feed_arrival_stamp', (True,), 'owner 17 Nov (A9 fix b): each book frame is stamped at ARRIVAL, so a processor that falls behind shows as book age and the staleness gate and a backlog beyond the book age limit resynchronises the connection; with it off the receive time is taken when the frame is processed and a backlog is invisible'),
    RealOrderRequirement('oms.session_limits.verify_account.enabled', (True,), 'owner 16 Nov (limit A8): at paper/live start-up the account must be in one-way mode with the expected margin mode and leverage, and reduce-only orders must be accepted; the session refuses to start otherwise'),
    RealOrderRequirement('hedge_faults.dust_carry', ('next_hedge',), 'owner 16 Nov: a hedge chunk below the hedge venue\'s minimum is carried (one signed balance per venue and instrument, added to the next hedge, sent alone as soon as it reaches the minimum, age alarm after dust_alarm_after_s), never refused and left open. v1_10 and later'),
)


SESSION_LIMIT_DEFAULT_KEYS = ("order_rate", "daily_loss_stop_usdt_per_sol_of_clip", "clock_offset", "margin_warning", "missing_marks_kill_s", "tier_table", "verify_account", "feed_arrival_stamp", "account_tier_check", "trade_arrival_stamp", "loss_stop_last_mid_s", "cancel_sweep_live_only", "loss_stop_abs_usdt", "arrival_buffer_frames")


def book_gate_rule_from_profile(profile: dict) -> str | None:
    """K3B phase 2 step 7 (owner 2 Dec): `oms.book_gate_rule`. None when absent (every profile: the session's default, every venue must be valid). "every_venue" = today; "valid_pair" = an invalid
    book is hidden from the strategy while at least two books are valid (owner: hide invalid books; a quote hedged on a hidden venue is withdrawn)."""
    rule = (profile.get("oms") or {}).get("book_gate_rule")
    if rule is None:
        return None
    if rule not in ("every_venue", "valid_pair"):
        raise ValueError(f"oms.book_gate_rule must be every_venue or valid_pair, got {rule!r}")
    return str(rule)


# 15 Oct item 1 (owner 3 Dec, "Yes, build it that way"): cancel on disconnect, per venue. The venue facts (read from the venues' public API docs on 3 Dec, or UNVERIFIED):
#   BINANCE  POST /fapi/v1/countdownCancelAll, per symbol, countdownTime in ms (0 stops it), re-armed as a heartbeat (docs: call every 30 s with 120 s)
#   BYBIT    POST /v5/order/disconnected-cancel-all, account level, timeWindow 3-300 s, product DERIVATIVES; "only available for Ins clients", enabled through the client manager,
#            and it triggers on a PRIVATE WEBSOCKET disconnect with the "dcp" topic subscribed (this build does not subscribe the topic: a drill on an eligible account must confirm)
#   OKX      POST /api/v5/trade/cancel-all-after, timeOut in s (0 stops it); range 10-120 s ASSUMED; UNVERIFIED (the docs page could not be read; a demo drill confirms it)
CANCEL_ON_DISCONNECT_KEYS = ("window_s", "refresh_s", "venues", "bybit_account_dcp")
CANCEL_ON_DISCONNECT_WINDOW_S = {"BINANCE": (1.0, 86_400.0), "BYBIT": (3.0, 300.0), "OKX": (10.0, 120.0)}
CANCEL_ON_DISCONNECT_LABELS = {
    "BINANCE": "countdownCancelAll per symbol (docs read 3 Dec); re-armed every refresh_s",
    "BYBIT": "DCP, account level, DERIVATIVES (docs read 3 Dec): institutional accounts only (declared by the profile); triggers on a private-websocket disconnect with the dcp topic, "
             "which this build does NOT subscribe: UNVERIFIED until a drill on an eligible account",
    "OKX": "cancel-all-after, timeOut in seconds: UNVERIFIED (docs page not read; range 10-120 s ASSUMED); a demo drill from the VM confirms it",
}


def order_gateway_from_profile(profile: dict) -> bool:
    """12 Dec C3: the profile's `oms.order_gateway` (order requests made by worker threads, one reserved and one quote connection per venue); absent = False (every profile: OFF)."""
    value = (profile.get("oms") or {}).get("order_gateway", False)
    if not isinstance(value, bool):
        raise ValueError(f"oms.order_gateway must be true or false, got {value!r}")
    return value


def stream_amended_fills_from_profile(profile: dict) -> list[str]:
    """13 Dec: the profile's `oms.stream_amended_fills`: the venues whose private-stream fill of an amended quote is booked and hedged first, the venue asked after; absent = none (every profile: OFF)."""
    value = (profile.get("oms") or {}).get("stream_amended_fills", [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"oms.stream_amended_fills must be a list of venue names, got {value!r}")
    return list(value)


def private_first_from_profile(profile: dict) -> bool:
    """12 Dec C4a: the profile's `session.private_first` (a private venue message is applied before the next market frame is processed); absent = False (every profile: OFF)."""
    block = profile.get("session") or {}
    if not isinstance(block, dict) or set(block) - {"private_first"}:
        raise ValueError(f"the profile's session block takes only private_first, got {block!r}")
    value = block.get("private_first", False)
    if not isinstance(value, bool):
        raise ValueError(f"session.private_first must be true or false, got {value!r}")
    return value


def hedge_lag_cap_from_profile(profile: dict) -> dict | None:
    """12 Dec C4b: the profile's `oms.hedge_lag_cap`, validated; None when absent (every profile: OFF). {budget_ms: time the hedge may spend applying queued frames of its venue's book first;
    table: [[lag_ms, bps], ...]: the fitted drift quantile by remaining lag, both columns rising; quantile and source: where the table comes from}."""
    raw = (profile.get("oms") or {}).get("hedge_lag_cap")
    if raw is None:
        return None
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")
    if not isinstance(raw, dict) or set(raw) != {"budget_ms", "table", "quantile", "source"}:
        raise ValueError("oms.hedge_lag_cap needs exactly budget_ms, table, quantile, source")
    if not num(raw["budget_ms"]) or raw["budget_ms"] < 0 or not num(raw["quantile"]) or not 0 < raw["quantile"] < 1 or not str(raw["source"]).strip():
        raise ValueError("oms.hedge_lag_cap: budget_ms >= 0, quantile between 0 and 1, and a source")
    table = raw["table"]
    if not isinstance(table, list) or not table or not all(isinstance(r, (list, tuple)) and len(r) == 2 and all(num(x) and x >= 0 for x in r) for r in table) \
            or any(b[0] <= a[0] or b[1] < a[1] for a, b in zip(table, table[1:])):
        raise ValueError("oms.hedge_lag_cap.table: [[lag_ms, bps], ...] with rising lag and bps that never fall")
    return {"budget_ns": int(raw["budget_ms"] * 1e6), "table": tuple((float(a) * 1e6, float(b)) for a, b in table), "quantile": float(raw["quantile"]), "source": str(raw["source"])}


def persistent_http_from_profile(profile: dict) -> bool:
    """15 Oct item 2: the profile's `oms.persistent_http` (one kept-alive connection per venue host for the venue REST calls); absent = False (every profile today: OFF)."""
    value = (profile.get("oms") or {}).get("persistent_http", False)
    if not isinstance(value, bool):
        raise ValueError(f"oms.persistent_http must be true or false, got {value!r}")
    return value


def cancel_on_disconnect_from_profile(profile: dict) -> dict | None:
    """15 Oct item 1: the profile's `oms.cancel_on_disconnect` block, validated; None when absent (every profile today: OFF). Keys: window_s (the venue's cancel window), refresh_s (the
    re-arm interval; at least three re-arms must fit in the window, ASSUMED margin), venues (core venue names), bybit_account_dcp (the owner's declaration that the Bybit account has DCP)."""
    block = (profile.get("oms") or {}).get("cancel_on_disconnect")
    if not block:
        return None
    unknown = sorted(set(block) - set(CANCEL_ON_DISCONNECT_KEYS))
    if unknown:
        raise ValueError(f"oms.cancel_on_disconnect: unknown key(s) {unknown}")
    window, refresh = float(block["window_s"]), float(block["refresh_s"])
    venues = tuple(str(v).upper() for v in block.get("venues") or ())
    if not venues:
        raise ValueError("oms.cancel_on_disconnect: venues must name at least one venue")
    if not 0 < refresh <= window / 3.0:
        raise ValueError(f"oms.cancel_on_disconnect: refresh_s {refresh} must be > 0 and at most window_s / 3 ({window / 3.0}): at least three re-arms inside the window")
    for v in venues:
        if v not in CANCEL_ON_DISCONNECT_WINDOW_S:
            raise ValueError(f"oms.cancel_on_disconnect: no cancel-on-disconnect mechanism is built for venue {v}")
        lo, hi = CANCEL_ON_DISCONNECT_WINDOW_S[v]
        if not lo <= window <= hi:
            raise ValueError(f"oms.cancel_on_disconnect: window_s {window} is outside {v}'s range [{lo}, {hi}]")
    if "BYBIT" in venues and block.get("bybit_account_dcp") is not True:
        raise ValueError("oms.cancel_on_disconnect: Bybit DCP is only available to institutional accounts (Bybit docs); set bybit_account_dcp: true only once the account has it")
    return {"window_s": window, "refresh_s": refresh, "venues": venues, "labels": {v: CANCEL_ON_DISCONNECT_LABELS[v] for v in venues}}


def session_limits_from_profile(profile: dict, clip_base: float | None = None) -> dict | None:
    """Owner 16 Nov (Order 3, limits A1-A6, A8): the profile's `oms.session_limits` block, validated and normalised for TradingSession; None when the profile has none (every earlier profile: the session then
    builds nothing, writes nothing and its outputs are byte-identical). `clip_base` is the run's clip in SOL (arb.max_position_base): the daily loss stop is stated per SOL of clip and scales with it."""
    block = (profile.get("oms") or {}).get("session_limits")
    if not block:
        return None
    unknown = sorted(set(block) - set(SESSION_LIMIT_DEFAULT_KEYS))
    if unknown:
        raise ValueError(f"oms.session_limits: unknown key(s) {unknown}")
    out: dict[str, Any] = {"clip_base": float(clip_base) if clip_base is not None else 1.0}
    rate = block.get("order_rate")
    if rate is not None:
        per_s, burst = float(rate["per_s"]), int(rate["burst"])
        if per_s <= 0 or burst < 1:
            raise ValueError("oms.session_limits.order_rate needs per_s > 0 and burst >= 1")
        out["order_rate"] = {"per_s": per_s, "burst": burst}
    loss = block.get("daily_loss_stop_usdt_per_sol_of_clip")
    if loss is not None:
        if float(loss) >= 0:
            raise ValueError("oms.session_limits.daily_loss_stop_usdt_per_sol_of_clip must be negative (a loss)")
        out["daily_loss_stop"] = {"usdt_per_sol_of_clip": float(loss), "limit_usdt": float(loss) * out["clip_base"]}
    if block.get("loss_stop_last_mid_s") is not None:              # K3B phase 2 step 7 (owner 2 Dec, OFF when absent): the loss stop's last-valid-mid hold, 5 s ASSUMED
        if float(block["loss_stop_last_mid_s"]) <= 0:
            raise ValueError("oms.session_limits.loss_stop_last_mid_s must be positive")
        out["loss_stop_last_mid_s"] = float(block["loss_stop_last_mid_s"])
    if block.get("loss_stop_abs_usdt") is not None:                # Build instructions of 7 Dec, Step 1f (OFF when absent; no default value: the owner sets the figures)
        a = block["loss_stop_abs_usdt"]
        per = a.get("per_venue") if isinstance(a, dict) else None
        number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0
        if (not isinstance(a, dict) or not a or set(a) - {"session", "per_venue"} or ("session" in a and not number(a["session"]))
                or ("per_venue" in a and (not isinstance(per, dict) or not per or not all(number(v) for v in per.values())))):
            raise ValueError("oms.session_limits.loss_stop_abs_usdt must be {session: a negative USDT figure, per_venue: {venue: a negative USDT figure}} with at least one of the two")
        out["loss_stop_abs"] = {"session_usdt": float(a["session"]) if "session" in a else None, "per_venue_usdt": {str(v).upper(): float(x) for v, x in (per or {}).items()}}
    clock = block.get("clock_offset")
    if clock is not None:
        if float(clock["max_uncertainty_ms"]) <= 0:
            raise ValueError("oms.session_limits.clock_offset.max_uncertainty_ms must be positive")
        out["clock_offset"] = {"max_uncertainty_ms": float(clock["max_uncertainty_ms"]), "max_age_s": float(clock.get("max_age_s", 900.0))}
        if clock.get("max_offset_ms") is not None:                       # Phase 2 F03 (owner 20 Nov): the offset limit, checked apart from the uncertainty (ASSUMED, the owner sets it); absent = A3 as before
            if float(clock["max_offset_ms"]) <= 0:
                raise ValueError("oms.session_limits.clock_offset.max_offset_ms must be positive")
            out["clock_offset"]["max_offset_ms"] = float(clock["max_offset_ms"])
        if clock.get("source") is not None:                              # Phase 2 F03 a: the production clock source; server_time stays the cross-check under chrony
            if clock["source"] not in ("server_time", "chrony"):
                raise ValueError("oms.session_limits.clock_offset.source must be server_time or chrony")
            out["clock_offset"]["source"] = str(clock["source"])
            if clock.get("chrony_every_s") is not None:
                out["clock_offset"]["chrony_every_s"] = float(clock["chrony_every_s"])
        mono = clock.get("monotonic_clock")
        if mono is not None:                                             # Phase 2 F03 b: the live session runs on a monotonic-anchored clock; a wall-clock step above the threshold is recorded
            out["clock_offset"]["monotonic_clock"] = {"step_threshold_ms": float((mono or {}).get("step_threshold_ms", 50.0))}
    warn = block.get("margin_warning")
    if warn is not None:
        if float(warn["free_margin_multiple"]) <= 0:
            raise ValueError("oms.session_limits.margin_warning.free_margin_multiple must be positive")
        out["margin_warning"] = {"free_margin_multiple": float(warn["free_margin_multiple"]), "resume_hysteresis_s": float(warn.get("resume_hysteresis_s", 5.0))}
        if warn.get("stressed_move_bps") is not None:                    # Phase 2 F02 c (owner 20 Nov): per-venue headroom for a stressed fill and its exit, funded on each venue without a transfer
            if float(warn["stressed_move_bps"]) <= 0:
                raise ValueError("oms.session_limits.margin_warning.stressed_move_bps must be positive")
            out["margin_warning"]["stressed_move_bps"] = float(warn["stressed_move_bps"])
        for flag in ("resting_live_only", "beyond_tiers_reason"):            # SOR open items 5 and 6 (owner 5 Dec "fix all these"): OFF unless set; only written when true (identity)
            if flag in warn and not isinstance(warn[flag], bool):
                raise ValueError(f"oms.session_limits.margin_warning.{flag} must be true or false")
            if warn.get(flag):
                out["margin_warning"][flag] = True
    if block.get("missing_marks_kill_s") is not None:
        if float(block["missing_marks_kill_s"]) <= 0:
            raise ValueError("oms.session_limits.missing_marks_kill_s must be positive")
        out["missing_marks_kill_s"] = float(block["missing_marks_kill_s"])
    if block.get("tier_table") is not None:
        if block["tier_table"] != "read_at_start":
            raise ValueError("oms.session_limits.tier_table must be 'read_at_start'")
        out["tier_table"] = "read_at_start"
    if block.get("feed_arrival_stamp") is not None:
        out["feed_arrival_stamp"] = bool(block["feed_arrival_stamp"])
    if "cancel_sweep_live_only" in block:                                  # owner 6 Dec (cancel sweep, live risk): OFF unless set; written only when true (identity)
        if not isinstance(block["cancel_sweep_live_only"], bool):
            raise ValueError("oms.session_limits.cancel_sweep_live_only must be true or false")
        if block["cancel_sweep_live_only"]:
            out["cancel_sweep_live_only"] = True
    if block.get("trade_arrival_stamp") is not None:                   # owner 22 Nov (A1 follow-up): observe-only; live feed only (a replay has no live feed), absent in every profile
        out["trade_arrival_stamp"] = bool(block["trade_arrival_stamp"])
    if block.get("arrival_buffer_frames") is not None:                 # owner 12 Dec (concurrency additions, 2): the hard count limit of the live feed's arrival queues; absent in every profile
        frames = block["arrival_buffer_frames"]
        if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1:
            raise ValueError("oms.session_limits.arrival_buffer_frames must be a whole number of frames, at least 1")
        if not (block.get("feed_arrival_stamp") or block.get("trade_arrival_stamp")):
            raise ValueError("oms.session_limits.arrival_buffer_frames needs feed_arrival_stamp or trade_arrival_stamp: without them there is no arrival queue to limit")
        out["arrival_buffer_frames"] = frames
    if block.get("account_tier_check") is not None:                    # F07 (owner 20 Nov): at start-up the account's effective tier must match the engine's tier table, or the session refuses
        out["account_tier_check"] = bool(block["account_tier_check"])
    va = block.get("verify_account")
    if va is not None:
        out["verify_account"] = {"enabled": bool(va.get("enabled", True)), "margin_mode": str(va.get("margin_mode", "cross")).lower(), "leverage": int(va["leverage"]) if va.get("leverage") is not None else None}
    return out


FEED_HEALTH_KEYS = ("delay_degraded_ms", "delay_unsafe_ms", "silence_degraded_ms", "silence_unsafe_ms", "own_lag_ms", "recover_s", "burst_window_ms", "burst_count", "feed_delayed_ms", "actions", "recorder_health_block", "recorder_close_worker", "recorder_io_thread")
FEED_HEALTH_ACTION_LEVELS = ("none", "UNSAFE", "DEGRADED")


def dislocation_from_profile(profile: dict, size_base: float | None = None) -> dict | None:
    """W6 (owner decision 5, 16 Nov): the profile's `dislocation` block as the monitor's policy, or None (absent or not enabled: nothing is built). NOTIFY-ONLY; `fail_closed.enabled` is refused."""
    from .cross_venue import dislocation_policy
    return dislocation_policy(profile.get("dislocation"), size_base=size_base)


def incident_capture_from_profile(profile: dict) -> dict | None:
    """W2b (owner 17 Nov): the profile's `incident_capture` block as the validated policy the live feed service takes (live_feed.incident_policy), or None when the profile has none or it says
    `enabled: false` (every profile up to v1_11: nothing is built). It records windows of the live recording; it changes no decision, and a replay never reads it."""
    block = profile.get("incident_capture")
    if not block:
        return None
    from .live_feed import incident_policy
    return incident_policy(dict(block))


OWN_LAG_HEDGE_VENUE_ACTIONS = ("no_new_quotes_hedge_venue", "withdraw_quotes")      # 12 Dec C2: the own_lag actions that read the hedge venue's lag


def feed_health_from_profile(profile: dict) -> dict | None:
    """W1 (owner 17 Nov): the profile's `feed_health` block, validated and normalised; None when the profile has none (every profile up to v1_10: nothing is built and nothing is written).
    The state model, the rollups and the report are OBSERVATION. The two actions are switches that are `none` unless the profile says otherwise, and each waits for an owner decision:
    `block_new_quotes_on` and `withdraw_quotes_on` take none | UNSAFE | DEGRADED (the level from which the action applies). `feed_delayed_ms` turns the existing blocking FEED_DELAYED flag on."""
    block = profile.get("feed_health")
    if not block:
        return None
    unknown = sorted(set(block) - set(FEED_HEALTH_KEYS))
    if unknown:
        raise ValueError(f"feed_health: unknown key(s) {unknown}")
    need = ("delay_degraded_ms", "delay_unsafe_ms", "silence_degraded_ms", "silence_unsafe_ms", "own_lag_ms", "recover_s")
    missing = [k for k in need if block.get(k) is None]
    if missing:
        raise ValueError(f"feed_health: missing {missing} (every threshold is stated in the profile; none is defaulted)")
    actions = dict(block.get("actions") or {})
    bad = sorted(set(actions) - {"block_new_quotes_on", "withdraw_quotes_on", "withdraw_quotes_scope", "unsafe", "own_lag"})
    if bad:
        raise ValueError(f"feed_health.actions: unknown key(s) {bad}")
    out_actions = {}
    for name in ("block_new_quotes_on", "withdraw_quotes_on"):
        level = str(actions.get(name, "none"))
        if level not in FEED_HEALTH_ACTION_LEVELS:
            raise ValueError(f"feed_health.actions.{name} must be one of {FEED_HEALTH_ACTION_LEVELS}, got {level!r}")
        out_actions[name] = level
    # Owner decisions of 16 Nov (queue item d): which feed's DEGRADED withdraws resting quotes (any feed, or only the hedge venue's), what UNSAFE does (cancel every resting quote and pause new
    # ones), and what OWN_LAG does (no new quotes). Each default is the W1 behaviour (any / none / none), so a block without these keys acts as before.
    # 12 Dec (concurrency order, C2; in no profile): own_lag no_new_quotes_hedge_venue reads the HEDGE venue's own lag instead of the last message of any feed; withdraw_quotes does the same and also
    # withdraws the quotes resting against that venue. Both use own_lag_ms.
    for name, allowed, default in (("withdraw_quotes_scope", ("any", "hedge_venue"), "any"), ("unsafe", ("none", "cancel_quotes_and_pause"), "none"), ("own_lag", ("none", "no_new_quotes", *OWN_LAG_HEDGE_VENUE_ACTIONS), "none")):
        value = str(actions.get(name, default))
        if value not in allowed:
            raise ValueError(f"feed_health.actions.{name} must be one of {allowed}, got {value!r}")
        out_actions[name] = value
    return {"delay_degraded_ms": float(block["delay_degraded_ms"]), "delay_unsafe_ms": float(block["delay_unsafe_ms"]), "silence_degraded_ms": float(block["silence_degraded_ms"]),
            "silence_unsafe_ms": float(block["silence_unsafe_ms"]), "own_lag_ms": float(block["own_lag_ms"]), "recover_s": float(block["recover_s"]),
            "burst_window_ms": float(block.get("burst_window_ms", 100.0)), "burst_count": int(block.get("burst_count", 200)),
            "feed_delayed_ms": None if block.get("feed_delayed_ms") is None else float(block["feed_delayed_ms"]), "actions": out_actions,
            "recorder_health_block": bool(block.get("recorder_health_block", True)),
            # Owner 4 Dec (recorder stall: "Yes, turn it on" for the close worker; the I/O thread for the VM test): the live recorder's two switches, LiveFeedSettings.recorder_close_worker
            # (core 0617b77) and recorder_io_thread (core 0af3916). In the dict ONLY when the profile sets them, so every earlier profile's resolved block is unchanged. Live only; a replay has no recorder.
            **{k: _feed_health_bool(block, k) for k in ("recorder_close_worker", "recorder_io_thread") if k in block}}


def _feed_health_bool(block: dict, key: str) -> bool:
    value = block[key]
    if not isinstance(value, bool):
        raise ValueError(f"feed_health.{key} must be true or false, got {value!r}")
    return value


def feed_health_config_report(app_config: "AppConfig", profile: dict) -> dict:
    """W1 (audit A1 1.1): the effective feed-health settings of a profile-derived config in one place, with where each comes from. Report only: read from the resolved config, it decides nothing.
    A profile on the backtester's own loop (runtime backtester) does not use the core time policy at all; the values are what a session-runtime run of it would get, and the caller says which it is."""
    tp = app_config.time_policy
    ms = lambda ns: None if ns is None else ns / 1e6
    return {
        "runtime": str(profile.get("runtime", "backtester")),
        "time_policy": {"correct_host_offset": tp.correct_host_offset, "max_feed_delay_ms (FEED_DELAYED, blocking)": ms(tp.max_feed_delay_ns), "max_feed_age_ms (STALE_FEED, not blocking)": ms(tp.max_feed_age_ns),
                        "max_cross_venue_skew_ms (report only)": ms(tp.max_cross_venue_skew_ns), "max_host_offset_ms": ms(tp.max_host_offset_ns), "max_host_drift_ppm": tp.max_host_drift_ppm,
                        "negative_latency_tolerance_ms": ms(tp.negative_latency_tolerance_ns), "host_offset_quantile": tp.host_offset_quantile, "host_offset_window": tp.host_offset_window,
                        "host_offset_min_samples": tp.host_offset_min_samples, "source": "core defaults chosen in raw_config_from_profile except where the profile's feed_health block sets feed_delayed_ms"},
        "book_gate_max_book_age_ms": ms(app_config.max_book_age_ns),
        "dead_feed_s (resubscribe trigger)": (profile.get("timing") or {}).get("dead_feed_s"),
        "resync_delay_s": profile.get("resync_delay_s"),
        "trust_local_ts": profile.get("trust_local_ts"),
        "breaker_heartbeat_timeout_s": (profile.get("breaker") or {}).get("heartbeat_timeout_s"),
        "feed_health_block": feed_health_from_profile(profile) or "absent (no feed-health state model; nothing is built)",
        "session_limits_feed_arrival_stamp": ((profile.get("oms") or {}).get("session_limits") or {}).get("feed_arrival_stamp"),
    }


AMEND_GUARD_FLAGS = ("case2i_passed", "testnet_amend_drill_passed")


def amend_guard_from_profile(profile: dict) -> dict | None:
    """Owner 16 Nov: with real orders (paper with sends, testnet, mainnet) a profile that amends refuses to send an amend until `decision_status` records BOTH case2i_passed and testnet_amend_drill_passed as true;
    until then every reprice is a cancel followed by a fresh quote through all the gates (counted and labelled). None when the profile does not reprice by amend (nothing to guard); every flag absent or false = blocked.
    Withdrawal (quote validity) is not restricted."""
    reprice = (((profile.get("execution") or {}).get("primary") or {}).get("reprice")) or {}
    if not reprice.get("enabled") or not reprice.get("amend_first", True):
        return None
    status = profile.get("decision_status") or {}
    return {"required": list(AMEND_GUARD_FLAGS), "recorded": {k: status.get(k) is True for k in AMEND_GUARD_FLAGS}}


def hedge_dust_fields(profile: dict) -> dict:
    """The dust-carry fields of the OMS HedgePolicy from the profile's `hedge_faults` block (owner 16 Nov). Empty when the profile does not set them, so every older profile builds the policy it always built."""
    hf = profile.get("hedge_faults") or {}
    out: dict = {}
    if "dust_carry" in hf:
        mode = str(hf["dust_carry"])
        if mode not in ("off", "next_hedge"):
            raise ValueError(f"hedge_faults.dust_carry must be off or next_hedge, got {mode!r}")
        out["dust_carry"] = mode
    if "dust_alarm_after_s" in hf:
        out["dust_alarm_after_s"] = float(hf["dust_alarm_after_s"])
    if "late_fill_after_close" in hf:                                      # F06 c (owner 20 Nov): what a fill reported after its plan closed gets
        mode = str(hf["late_fill_after_close"])
        if mode not in ("refuse", "reopen"):
            raise ValueError(f"hedge_faults.late_fill_after_close must be refuse or reopen, got {mode!r}")
        out["late_fill_after_close"] = mode
    if "dust_bound_rule" in hf:                                            # Phase 2 F06 change (owner 20 Nov): latch (v1_16) or aggregate (v1_17)
        rule = str(hf["dust_bound_rule"])
        if rule not in ("latch", "aggregate"):
            raise ValueError(f"hedge_faults.dust_bound_rule must be latch or aggregate, got {rule!r}")
        if out.get("dust_carry", "off") != "next_hedge":
            raise ValueError("hedge_faults.dust_bound_rule needs hedge_faults.dust_carry next_hedge")
        out["dust_bound_rule"] = rule
    for key in ("dust_max_notional_usdt", "dust_max_age_s"):               # F06 (owner 20 Nov): the aggregate dust bound; absent = no bound (every earlier profile)
        if hf.get(key) is not None:
            value = float(hf[key])
            if value <= 0:
                raise ValueError(f"hedge_faults.{key} must be positive, got {value}")
            if out.get("dust_carry", "off") != "next_hedge":
                raise ValueError(f"hedge_faults.{key} needs hedge_faults.dust_carry next_hedge")
            out[key] = value
    return out


def check_real_order_profile(doc: dict) -> list[str]:
    """What a profile intended for real orders is missing (empty when it meets every REAL_ORDER_REQUIRED row)."""
    return [f"{r.key}={_profile_get(doc, r.key, None)!r} is not allowed with real orders (needs {r.required}): {r.note}"
            for r in REAL_ORDER_REQUIRED if _profile_get(doc, r.key, None) not in r.required]


# Single-candidate order, PART 2 item 2 (owner 21 Nov): the LIFECYCLE of every profile file, a field of its own. It does not replace the backtester's REFERENCE / CONTROL statuses
# (the backtester profile module's REFERENCE_PROFILES and CONTROL_PROFILES: the accounting route), which keep their meaning and members; v1_1 stays the CONTROL.
#   CANDIDATE        the one production candidate: the only profile a session that sends orders (paper with sends, testnet; mainnet has no path) may start from
#   FROZEN_BASELINE  the two profiles with a freeze file (profiles/*.freeze.json)
#   ARCHIVED         every other arb profile: replays still run and say ARCHIVED_PROFILE; never cited as candidate evidence
#   OUT_OF_SCOPE     legacy_v0 and the two spot profiles
#   TEST             owner 3 Dec (client proof 5a, decision (a)): a profile that exists only to exercise mechanics (the routing modes dynamic_role and split on a replay:
#                    the replay runner's routing-mode check); every output is labelled "mechanics only, inputs ASSUMED"; never the candidate, never sends orders
# No new numbered or case profile files (owner 21 Nov, item 3): a file that is not listed here fails the registry test.
CANDIDATE, FROZEN_BASELINE, ARCHIVED, OUT_OF_SCOPE, TEST = "CANDIDATE", "FROZEN_BASELINE", "ARCHIVED", "OUT_OF_SCOPE", "TEST"
PROFILE_LIFECYCLE: dict[str, str] = {
    "perp_perp_test_routing_dynamic_role": TEST,                  # owner 3 Dec (client proof 5a iii): v1_19 + routing mode dynamic_role; mechanics only, inputs ASSUMED; two venues as written (three venues by run-time overrides, start rule option A, owner 3 Dec)
    "perp_perp_test_routing_split": TEST,                         # owner 3 Dec (client proof 5a iii, option A): v1_19 + three venues + split hedge over BINANCE and OKX, close_reservation off; mechanics only, inputs ASSUMED
    "perp_perp_maker_taker_v1_22": TEST,                          # owner 5 Dec (SOR AND DESK ORDER): "v1_21 + sor (Recommended)"; the sor block ON, sor.parent a run input; replay and testnet drills only, never the candidate
    "perp_perp_maker_taker_v1_21": TEST,                          # owner 4 Dec (recorder stall): v1_20 + feed_health.recorder_close_worker ("Yes, turn it on") + recorder_io_thread (the VM paper test, acceptance g); live recorder only, a replay equals v1_20; TEST until the owner gives it another lifecycle
    "perp_perp_maker_taker_v1_20": CANDIDATE,                     # owner 4 Dec (EMS and routing order, decision 2: "yes"): v1_20 becomes the CANDIDATE; v1_19 ARCHIVED; not frozen or pinned until the owner says
    "perp_perp_maker_taker_v1_19": ARCHIVED,                      # owner 3 Dec CANDIDATE, ARCHIVED 4 Dec by v1_20
    "perp_perp_maker_taker_v1_2": FROZEN_BASELINE, "perp_perp_maker_taker_v1_9": FROZEN_BASELINE,
    **{f"perp_perp_maker_taker_v1{s}": ARCHIVED for s in ("", "_1", "_3", "_4", "_5", "_6", "_7", "_8", "_9s", "_10", "_11", "_12", "_13", "_14", "_15", "_16", "_17", "_18", "_18_case_exit_triggers")},
    "legacy_v0": OUT_OF_SCOPE, "spot_perp_basis_v1": OUT_OF_SCOPE, "spot_spot_maker_taker_v1": OUT_OF_SCOPE,
}


def profile_lifecycle(name: str | None) -> str:
    """The lifecycle of a profile name: CANDIDATE | FROZEN_BASELINE | ARCHIVED | OUT_OF_SCOPE | TEST, or UNREGISTERED for a name not in PROFILE_LIFECYCLE (a test config, a plain config file)."""
    return PROFILE_LIFECYCLE.get(str(name), "UNREGISTERED") if name is not None else "UNREGISTERED"


def order_sending_lifecycle_problem(name: str | None) -> str | None:
    """Owner 21 Nov (item 3): why a session that SENDS orders (paper with sends, testnet; mainnet has no path today) must not start from this profile, or None for the CANDIDATE."""
    life = profile_lifecycle(name)
    if life == CANDIDATE:
        return None
    return (f"profile {name} is {life}: a session that sends orders starts only from the CANDIDATE profile "
            f"({sorted(k for k, v in PROFILE_LIFECYCLE.items() if v == CANDIDATE)}); paper without sends may run any profile and says so in its summary")
# Latency presets that cannot exist in production (nobody is co-located with both venues): refused unless the run is labelled a sensitivity run.
SENSITIVITY_ONLY_LATENCY = ("colocated_both",)


def _profile_get(doc: dict, dotted: str, default=None):
    cur: Any = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def check_mandatory(doc: dict) -> list[str]:
    """Which MANDATORY controls the profile disables. Empty for a valid non-legacy profile; legacy_v0 is exempt (and says so)."""
    if doc.get("name") == "legacy_v0":
        return []
    bad = []
    for key, sw in MANDATORY_BY_KEY.items():
        val = _profile_get(doc, key, None) if key != "product_fee_consistency" else doc.get("product_fee_consistency", True)
        if key == "breaker":
            val = doc.get("breaker")
        if key == "margin":
            val = doc.get("margin")
        if val in sw.forbidden or (val is None and key in ("timing.dead_feed_s", "breaker", "margin", "postonly_reject_model") and doc.get("product", "perp") == "perp"):
            if key in ("margin", "postonly_reject_model") and doc.get("product") != "perp":
                continue
            bad.append(f"{key}={val!r} disables a MANDATORY control: {sw.note}")
    return bad


def latency_preset_problem(doc: dict, latency_preset, timing_preset, sensitivity) -> str | None:
    """The reason a non-legacy profile refuses its latency preset, or None. `sensitivity` is the label of a declared sensitivity run."""
    if doc.get("name") == "legacy_v0":              # the frozen comparison baseline keeps its historical preset
        return None
    used = sorted({p for p in (latency_preset, timing_preset) if p in SENSITIVITY_ONLY_LATENCY})
    if used and not (isinstance(sensitivity, str) and sensitivity.strip()):
        return (f"latency preset {', '.join(used)} is physically impossible and allowed only in a sensitivity run; "
                f"label the run with a latency_sensitivity reason, or use singapore / tokyo / neutral")
    return None


def require_safe_profile(doc: dict, *, latency_sensitivity: str | None = None) -> None:
    """Refuse a profile that disables a MANDATORY control or uses a sensitivity-only latency preset without saying so. Raises `UnsafeConfigError` with every reason."""
    reasons = check_mandatory(doc)
    timing = doc.get("timing") if isinstance(doc.get("timing"), dict) else {}
    problem = latency_preset_problem(doc, doc.get("latency_preset"), timing.get("from_latency_preset") or doc.get("latency_preset"), latency_sensitivity)
    if problem:
        reasons.append(problem)
    if reasons:
        raise UnsafeConfigError(f"profile {doc.get('name')}: " + "; ".join(reasons))


# ---- Phase 3 Part 2 (owner 21 Nov; key path execution.budgets: coordinator 21 Nov, an engineering call inside the owner's decisions, reversible while the blocks are off) ------------------------------
# The hedge and emergency budget blocks carry limits the core ALREADY has, one to one; no new counter and no invented number. Blocks off (absent): the old keys rule. Blocks on: each field set in a block
# rules, and is written into its old key (one source of truth, so every downstream reader sees one value); an old key written in the profile with a DIFFERENT value refuses at load, naming both. A field left
# out of a block is not set by the block (its old key, or the old key's default, still applies, as before). The entry block stays absent (owner 21 Nov). The blocks do not own the deadlines: they display the
# shared residual clock (oms.residual.max_residual_age_ms) and the kill time (kill_after_ms) that govern them.
BUDGET_BLOCK_FIELDS = {
    # (block, field): (old key path, default when the old key is absent, type, what it governs)
    ("hedge", "retries"): (("hedge_faults", "max_retries"), 0, int, "HedgePolicy.retry_limit: hedge children after the first, for a retryable reject, a query that did not find the order, "
                                                                     "a partly filled remainder, or a child filled short of the chain's exposure"),
    ("hedge", "max_slippage_bps"): (("execution", "hedge", "max_slip_bps"), 15.0, float, "the size_aware hedge cap's bound on the walk, per attempt, from the touch at send time (slack_bps_floor stays its own key)"),
    ("emergency", "unwind_attempts"): (("hedge_faults", "unwind_max_attempts"), 3, int, "ResidualPolicy.max_unwind_attempts: the PLAN counter of unwind orders (FLATTEN_MAX_ATTEMPTS 20 and the breaker's tripped_unwind_retries stay outside)"),
    ("emergency", "max_slippage_bps"): (("hedge_faults", "unwind_band_bps"), 15.0, float, "ResidualPolicy.unwind_price_slippage_bps, which sets THREE things: the OMS unwind price, the breaker flatten band and "
                                                                                        "the risk-gate band"),
}
BUDGET_BLOCKS = ("hedge", "emergency")
RESIDUAL_CLOCK_DEFAULT_MS = 5_000
KILL_AFTER_MS = 30_000


class BudgetBlockError(ValueError):
    pass


def _path_get(doc: dict, path: tuple):
    cur: Any = doc
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return None, False
        cur = cur[k]
    return cur, True


def residual_clock_ms(profile: dict) -> tuple[int, bool]:
    """(the shared residual clock in ms, True when the profile sets it): `oms.residual.max_residual_age_ms`, default 5,000 when absent (every existing profile and hash unchanged)."""
    res = ((profile.get("oms") or {}).get("residual") or {})
    if set(res) - {"max_residual_age_ms"}:
        raise BudgetBlockError(f"oms.residual: unknown key(s) {sorted(set(res) - {'max_residual_age_ms'})} (only max_residual_age_ms is a profile key)")
    if "max_residual_age_ms" not in res:
        return RESIDUAL_CLOCK_DEFAULT_MS, False
    v = res["max_residual_age_ms"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0 or int(v) != v:
        raise BudgetBlockError(f"oms.residual.max_residual_age_ms must be a whole number of ms > 0, got {v!r}")
    return int(v), True


def budget_load_problems(profile: dict) -> list[str]:
    """Every load-time refusal of the budget blocks, the residual clock and cap dynamic (empty = loads). Pure."""
    problems = []
    try:
        clock, clock_set = residual_clock_ms(profile)
    except BudgetBlockError as exc:
        return [str(exc)]
    breaker = profile.get("breaker") or {}
    if breaker.get("net_exposure_s") is not None and clock > float(breaker["net_exposure_s"]) * 1000:
        problems.append(f"oms.residual.max_residual_age_ms {clock} is longer than the breaker's net_exposure_s ({float(breaker['net_exposure_s']) * 1000:g} ms): the breaker would trip before the residual clock acts")
    budgets = (profile.get("execution") or {}).get("budgets")
    if budgets is not None:
        if not isinstance(budgets, dict):
            return problems + ["execution.budgets must be a mapping of blocks"]
        if "entry" in budgets:
            problems.append("execution.budgets.entry: the entry block stays absent (owner 21 Nov; the entry-side limits that apply are listed in the contract, not copied)")
        bad = sorted(set(budgets) - set(BUDGET_BLOCKS) - {"entry"})
        if bad:
            problems.append(f"execution.budgets: unknown block(s) {bad}; the blocks are {list(BUDGET_BLOCKS)}")
        for block in BUDGET_BLOCKS:
            fields = budgets.get(block)
            if fields is None:
                continue
            if not isinstance(fields, dict):
                problems.append(f"execution.budgets.{block} must be a mapping")
                continue
            allowed = [f for (b, f) in BUDGET_BLOCK_FIELDS if b == block]
            for f in sorted(set(fields) - set(allowed)):
                problems.append(f"execution.budgets.{block}.{f} is not a field (the {block} block has {allowed}; max_seconds is not a field: the shared residual clock governs)")
            for f in allowed:
                if f not in fields:
                    continue
                path, _default, kind, _what = BUDGET_BLOCK_FIELDS[(block, f)]
                v = fields[f]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or (kind is int and int(v) != v) or (f == "unwind_attempts" and v < 1):
                    problems.append(f"execution.budgets.{block}.{f} must be a {'whole number' if kind is int else 'number'} >= {1 if f == 'unwind_attempts' else 0}, got {v!r}")
                    continue
                old, present = _path_get(profile, path)
                if present and kind(old) != kind(v):
                    problems.append(f"execution.budgets.{block}.{f} = {v!r} and its old key {'.'.join(path)} = {old!r} disagree: one source of truth, set one of them (or both to the same value)")
    hedge = (profile.get("execution") or {}).get("hedge") or {}
    if hedge.get("cap") == "dynamic":
        b = budgets or {}
        for block in BUDGET_BLOCKS:
            if "max_slippage_bps" not in (b.get(block) or {}):
                problems.append(f"execution.hedge.cap dynamic needs execution.budgets.{block}.max_slippage_bps (owner decision 2a)")
        if not clock_set:
            problems.append("execution.hedge.cap dynamic needs the shared residual clock set: oms.residual.max_residual_age_ms (owner 21 Nov, addendum 2)")
    return problems


def apply_budget_blocks(profile: dict) -> tuple[dict, dict | None]:
    """(profile, report). Refuses (BudgetBlockError) on any load problem. With no budget block: the profile unchanged and report None. With blocks: a copy in which every field set in a block is written
    into its old key and `execution.budgets` is removed (so the execution settings hash and every reader see the old keys, one value each), and the report for the manifest: each field's value and
    source, and the governing deadlines. Idempotent."""
    problems = budget_load_problems(profile)
    if problems:
        raise BudgetBlockError(f"profile {profile.get('name')}: " + "; ".join(problems))
    budgets = (profile.get("execution") or {}).get("budgets")
    if budgets is None:
        return profile, None
    import copy
    doc = copy.deepcopy(profile)
    report: dict = {"label": "execution.budgets ON (Phase 3 Part 2): the block fields rule and are written into their old keys; a field left out keeps its old key", "fields": {}}
    for (block, f), (path, default, kind, what) in BUDGET_BLOCK_FIELDS.items():
        old, present = _path_get(profile, path)
        if f in (budgets.get(block) or {}):
            v = kind(budgets[block][f])
            cur = doc
            for k in path[:-1]:
                cur = cur.setdefault(k, {})
            cur[path[-1]] = v
            report["fields"][f"{block}.{f}"] = {"value": v, "source": f"execution.budgets.{block}.{f}", "old_key": ".".join(path), "governs": what}
        else:
            report["fields"][f"{block}.{f}"] = {"value": kind(old) if present else default, "source": ".".join(path) if present else f"default of {'.'.join(path)}",
                                                "old_key": ".".join(path), "governs": what, "note": "not set in the block"}
    clock, clock_set = residual_clock_ms(profile)
    report["governing_deadlines"] = {"oms.residual.max_residual_age_ms": {"value": clock, "source": "profile" if clock_set else "default (absent)",
                                                                          "uses": ["hedge chain age (ESCALATED at the limit)", "plan residual duration bound", "unwind urgency (AGGRESSIVE past it)",
                                                                                   "working-unwind wait", "reported in the OMS policy report"]},
                                     "kill_after_ms": {"value": KILL_AFTER_MS, "source": "FIXED_IN_CODE (raw_config_from_profile)", "uses": ["kill switch after a residual breach lasted this long"]}}
    del doc["execution"]["budgets"]
    return doc, report


def _restart_fix_timeouts(oms_block: dict) -> dict:
    """Restart fixes (owner 10 Dec, Step 2.4 findings 2 and 3): the profile's oms.restart_adopt_resting_orders (true/false) and oms.restart_never_placed_after_s (seconds > 0) as the core config's
    oms.timeouts keys. Absent (every profile): nothing is written, so the core config is unchanged."""
    import math
    out: dict = {}
    if "restart_adopt_resting_orders" in oms_block:
        if not isinstance(oms_block["restart_adopt_resting_orders"], bool):
            raise ValueError("oms.restart_adopt_resting_orders must be true or false (absent = off)")
        out["restart_adopt_resting_orders"] = oms_block["restart_adopt_resting_orders"]
    if "restart_never_placed_after_s" in oms_block:
        s = oms_block["restart_never_placed_after_s"]
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s)) or float(s) <= 0:
            raise ValueError(f"oms.restart_never_placed_after_s must be a number of seconds > 0 (absent = off), got {s!r}")
        out["restart_never_placed_after_ms"] = int(round(float(s) * 1000))
    return out


def raw_config_from_profile(
    profile: dict, *, pair: str, venues: tuple[str, ...], ticks: dict[str, str | float], quantity_steps: dict[str, str | float], size_base: float,
    seed: int = 7, max_book_age_s: float = 0.5, latency_sensitivity: str | None = None, venue_cap_base: float | None = None, min_notional_by_venue: dict[str, str] | None = None,
) -> tuple[dict, dict[str, str]]:
    """The run profile (a plain mapping: the YAML after any dataset settings and run overrides were merged) as the raw config the core reads, so a replay and a live run build
    their `AppConfig` from the same profile through `config_from_raw`. Returns (raw, notes): `notes` names every value that the profile does not state and that was chosen here,
    with its source, for the run manifest. Nothing here imports the backtester. `ticks` and `quantity_steps` are per lower-case venue and are the dated grid of the dataset
    (Bybit 0.005 in January 2022, 0.001 in March 2024); `size_base` is the run's clip (max position base at the profile's net ceiling multiple). `venue_cap_base` (owner 11 Nov, a run option, None = the ceiling as before)
    raises the risk engine's per-venue position limit above the net ceiling, for a run that holds a larger gross position per venue with a small net.
    `min_notional_by_venue` (owner 16 Nov, a run option, None = every venue keeps the replay's "1"): the minimum notional of the named lower-case venues for this run only, so a replay can model the real
    Binance SOLUSDT minimum (5 USDT, read from the live instrument rules there) for the hedge dust cases. The default is unchanged, so no golden moves."""
    from .fees import tier_rows

    require_safe_profile(profile, latency_sensitivity=latency_sensitivity)          # live and paper refuse what the backtest refuses (Track A item 4)
    profile, budget_report = apply_budget_blocks(profile)                            # Phase 3 Part 2: blocks off = unchanged; on = the fields written into their old keys (one source of truth)
    residual_clock, _clock_set = residual_clock_ms(profile)
    base, quote = pair[:-4], pair[-4:]
    instrument_id = f"{base}-{quote}-PERP"
    names = tuple(v.upper() for v in venues)
    arb, hedge, margin, notes = profile.get("arb") or {}, profile.get("hedge_faults") or {}, profile.get("margin") or {}, {}
    tiers = {names[i]: (profile.get("fee_presets") or {})[venues[i]] for i in range(len(venues))}
    fee_rows = tier_rows(tiers, instrument_id)
    taker = {row["venue"]: row["taker_fee_bps"] for row in fee_rows}
    size = str(size_base)
    # Owner 13 Nov: the bound a residual may be carried under without an unwind. 'position_size' (v1_9's predecessors): the position size. 'below_one_lot': one hedge-venue lot, so
    # anything the venue can still be sent is unwound and only a remainder below one lot (which cannot be sent) is carried, with the end-of-day warning.
    carry = str(hedge.get("silent_carry_bound", "position_size"))
    if carry not in ("position_size", "below_one_lot"):
        raise ValueError(f"hedge_faults.silent_carry_bound must be position_size or below_one_lot, got {carry!r}")
    makers = {str(v).upper() for v in (arb.get("maker_venues") or ())}
    if len(names) <= 2:                                                                       # two venues: the literal expressions, unchanged (identity)
        residual_cap = str(quantity_steps[venues[-1]]) if carry == "below_one_lot" else size
        priority, cap_by_venue = [names[-1], names[0]], None
        notes["silent_carry_bound"] = f"{carry}: residual bound {residual_cap} base (risk.max_residual_base and oms.residual.max_residual_base)"
    else:
        # K3B phase 2 step 2 (owner 2 Dec): every venue is listed, the non-maker venues first, then the maker venues (the OMS unwinds a plan only on its own two venues). Under below_one_lot each venue's
        # bound is one lot of that venue, read by the plan's hedge venue by name; the single bound (the risk engine's carried-residual check, and a plan with no hedge child) is the SMALLEST hedge-venue lot,
        # ASSUMED (the cautious side: a remainder of at least that size can still be sent on some hedge venue).
        priority = [n for n in names if n not in makers] + [n for n in names if n in makers]
        hedge_lots = [quantity_steps[v] for v, n in zip(venues, names) if n not in makers] or [quantity_steps[v] for v in venues]
        residual_cap = str(min(hedge_lots, key=float)) if carry == "below_one_lot" else size
        cap_by_venue = {n: str(quantity_steps[v]) for v, n in zip(venues, names)} if carry == "below_one_lot" else None
        notes["silent_carry_bound"] = (f"{carry}: residual bound {residual_cap} base (risk.max_residual_base and oms.residual.max_residual_base"
                                       + (f"; the smallest hedge-venue lot, ASSUMED; per plan, its hedge venue's lot: {cap_by_venue})" if cap_by_venue else ")"))
    ceiling = float(arb.get("net_ceiling_multiple", 1.0)) * size_base + float(arb.get("fill_headroom_base", 0.0)) * size_base
    capital = {v.upper(): str((margin.get("venues") or {}).get(v, {}).get("initial_capital", 1000.0)) for v in venues}
    margin_venues = {}
    for v in venues:
        row = (margin.get("venues") or {}).get(v)
        if row is None:
            continue
        mode = str(row.get("mode", "cross")).upper()                  # F07 (found 20 Nov): the profile's own margin mode (every profile says cross, so nothing changes for them); it was hard-coded CROSS
        if mode not in ("CROSS", "ISOLATED"):
            raise ValueError(f"margin.venues.{v}.mode must be cross or isolated, got {row.get('mode')!r}")
        margin_venues[v.upper()] = {"mode": mode, "liquidation": {"enabled": False}, "tiers": {instrument_id: {"source": str(row.get("source", "ASSUMED")), "tiers": [
            {"max_notional": repr(t["max_notional"]), "maintenance_rate": repr(t["maintenance_rate"]), "initial_rate": repr(t["initial_rate"])} for t in row["tiers"]]}}}
    for key, why in (("book_sanity", "core defaults (500 bps mid jump and spread), KEPT (owner 8 Nov, Q-G3); the backtester has no price-sanity gate; triggers are counted in the manifest"),
                     ("time", "core defaults except feed age = max_book_age_s and correct_host_offset true (owner 8 Nov, Q-G4); replay receive stamps are the backtester's"), ("quality", "core defaults (preflight limits are not used by the session)"),
                     ("monitoring", "core defaults"), ("oms.timeouts", "core defaults"), ("risk.limits", "notional and gross limits set far above any clip: the backtester's own limits are position and margin based")):
        notes[key] = why
    raw = {
        "strategy": {"strategy_id": str(profile.get("name", "profile")), "instrument_id": instrument_id, "venues": list(names), "quantity": size, "entry_bps": "0",
                     "min_net_edge_bps": str(arb.get("min_net_edge_bps", 0)), "max_book_age_ms": int(round(max_book_age_s * 1000))},
        "execution_mode": "INTERNAL_SIMULATION",
        "origin": f"profile:{profile.get('name', 'profile')}",
        "latency": {"enabled": True, "seed": seed, "preset": str(profile.get("latency_preset", "singapore")), "profiles": {}},
        "backtest": {"drain_horizon_ms": 10_000},
        "time": {"correct_host_offset": True,           # owner 8 Nov (Q-G4): the time-integrity monitor stays, with host-offset correction
                 **({"max_feed_delay_ms": float((profile.get("feed_health") or {})["feed_delayed_ms"])} if (profile.get("feed_health") or {}).get("feed_delayed_ms") is not None else {})},      # W1: FEED_DELAYED on only when a profile sets feed_health.feed_delayed_ms (PENDING the owner's 1000 vs 2000 ms decision; null in v1_11)
        "fees": fee_rows,
        "risk": {
            "initial_capital_by_venue": capital, "max_order_notional": "1000000000", "max_gross_notional": "1000000000", "max_residual_base": residual_cap,
            "max_position_base": str(ceiling if venue_cap_base is None else max(ceiling, venue_cap_base)), "inventory": {"model": "unconstrained"},
            "margin": {"evaluate_interval_ms": int(float(margin.get("check_every_s", 1.0)) * 1000), "flatten_after_liquidation": bool(margin.get("flatten_other_venue", True)), "venues": margin_venues,
                       "mark_max_age_s": float(margin.get("mark_max_age_s", 5.0)), "missing_price_action": str(margin.get("missing_price_action", "pause")),
                       **({"mark_stamp": str(margin["mark_stamp"])} if "mark_stamp" in margin else {})},   # owner 11 Nov: a missing price pauses new risk, it never trips the kill switch
            "margin_accounts": {v: {"margin_enabled": True} for v in margin_venues},
        },
        "oms": {"timeouts": {"maker_ack_deadline": bool((profile.get("oms") or {}).get("maker_ack_deadline", False)),
                             **({"cancel_owed_resends": int((profile.get("oms") or {})["cancel_owed_resends"])} if "cancel_owed_resends" in (profile.get("oms") or {}) else {}),   # owner 23 Nov: only when the profile sets it (identity)
                             **({"stream_amended_fills": stream_amended_fills_from_profile(profile)} if "stream_amended_fills" in (profile.get("oms") or {}) else {}),   # 13 Dec: only when the profile sets it (identity)
                             **_restart_fix_timeouts(profile.get("oms") or {})},   # restart fixes (owner 10 Dec): only when the profile sets them (identity)
                "residual": {"max_residual_base": residual_cap, "max_residual_age_ms": residual_clock, "hedge_venue_priority": priority, **({"max_residual_base_by_venue": cap_by_venue} if cap_by_venue else {}), "unwind_price_slippage_bps": str(hedge.get("unwind_band_bps", 15.0)),
                             "max_unwind_attempts": int(hedge.get("unwind_max_attempts", 3)), "hold_new_risk_on_breach": True, "kill_after_ms": KILL_AFTER_MS,
                             **({"unwind_no_venue_alarm": bool((profile.get("oms") or {})["unwind_no_venue_alarm"])} if "unwind_no_venue_alarm" in (profile.get("oms") or {}) else {}),   # owner 30 Nov H04 R1/R2: only when the profile sets it (identity)
                             **({"aggressive_unwind_band_bps": str((profile.get("oms") or {})["aggressive_unwind_band_bps"])} if "aggressive_unwind_band_bps" in (profile.get("oms") or {}) else {}),   # owner 3 Dec items 2-3: only when the profile sets them (identity)
                             **({"exhausted_flatten": bool((profile.get("oms") or {})["exhausted_flatten"])} if "exhausted_flatten" in (profile.get("oms") or {}) else {}),
                             **({"clock_from_venue_time": bool((profile.get("oms") or {})["hedge_clock_venue_time"])} if "hedge_clock_venue_time" in (profile.get("oms") or {}) else {}),   # Step 1e: only when set (identity)
                             **({"order_purpose": bool((profile.get("oms") or {})["order_purpose"])} if "order_purpose" in (profile.get("oms") or {}) else {}),   # Step 1c: only when set (identity)
                             **({"order_identity": bool((profile.get("oms") or {})["order_identity"])} if "order_identity" in (profile.get("oms") or {}) else {}),   # plan gap row 3 (10 Dec): only when set (identity)
                             **({"unwind_maker_venue_first": bool((profile.get("oms") or {})["unwind_maker_venue_first"])} if "unwind_maker_venue_first" in (profile.get("oms") or {}) else {}),   # Part 1.1: only when set (identity)
                             **({"unwind_leave_closable": bool((profile.get("oms") or {})["unwind_leave_closable"])} if "unwind_leave_closable" in (profile.get("oms") or {}) else {}),   # Step 8b finding (a): only when set (identity)
                             **{k: str(profile["oms"][k]) for k in ("pair_positions", "running_totals") if k in (profile.get("oms") or {})},   # 14 Dec: only when set (identity)
                             **{k: bool(profile["oms"][k]) for k in ("fill_one_save", "unsent_orders_final", "hedge_lane_early", "hedge_records_after_send") if k in (profile.get("oms") or {})},   # 16 and 23 Dec: only when set (identity)
                             **({"message_one_save": list(profile["oms"]["message_one_save"])} if (profile.get("oms") or {}).get("message_one_save") else {}),   # 23 Dec: only when set (identity)
                             **({"journal_outage_limit_s": profile["oms"]["journal_outage_limit_s"]} if (profile.get("oms") or {}).get("journal_outage_limit_s") is not None else {}),   # 23 Dec: only when set (identity)
                             **({"events_on_change": bool((profile.get("oms") or {})["residual_events_on_change"])} if "residual_events_on_change" in (profile.get("oms") or {}) else {})},   # queue item 4: only when set (identity)
                **({"rate_limits": dict((profile.get("oms") or {})["rate_limits"])} if (profile.get("oms") or {}).get("rate_limits") else {}),
                **({"private_stream": {"okx_postonly_cancel_source": bool((profile.get("oms") or {})["okx_postonly_cancel_source"])}}
                   if "okx_postonly_cancel_source" in (profile.get("oms") or {}) else {})},          # queue item 5 (owner 3 Dec, B3): only when the profile sets it (identity)
        **({"operations": dict(profile["operations"])} if profile.get("operations") else {}),
        **({"sor": dict(profile["sor"])} if profile.get("sor") else {}),       # SOR AND DESK ORDER (owner 5 Dec): only when the profile sets it (identity)     # P10 / P8 (owner 3 Dec): only when the profile sets it (identity)
        **({"venue_state": dict(profile["venue_state"])} if profile.get("venue_state") else {}),       # Part 3 item 2: only when the profile sets it (identity); live-path gap (owner 5 Dec): the whole block, as the replay reads it      # owner 13 Nov: oms.rate_limits (quote_share, quote_min_free) from the profile; absent = the core defaults, so every older profile is unchanged
        "instruments": [{"instrument_id": instrument_id, "venue": n, "symbol": f"{base}-{quote}-SWAP" if n == "OKX" else pair, "base": base, "quote": quote, "tick_size": str(ticks[v]), "quantity_step": str(quantity_steps[v]),      # EMS 4 Dec step 12: OKX's symbol is its own instId (the testnet factory verifies it against OKX's listing)
                         "min_quantity": str(quantity_steps[v]), "min_notional": str((min_notional_by_venue or {}).get(v, "1")), "taker_fee_bps": str(taker[n]), "product_type": "PERP", "leverage": "10", "contract_type": "LINEAR",
                         "settlement_asset": quote, "funding_interval_hours": 8, "funding_anchor": "1970-01-01T00:00:00Z"} for v, n in zip(venues, names)],
        "funding": {"rates": [], "settle_lag_ms": 5000, "mark_fallback": "exchange_mark", "max_mark_age_ms": 60000, "max_abs_rate": "0.03"},
    }
    notes["tick_and_step"] = "the dated grid passed by the caller (not read from the profile's venue_ticks)"
    dump = (profile.get("operations") or {}).get("venue_max_size_from")
    if dump:                                                                   # close-out order item 3 (owner 3 Dec, OFF): venue maximum sizes from a contract-master dump
        from .contract_master import perp_envelope_filters
        from .release import platform_dir
        root = Path(dump) if Path(dump).is_absolute() else platform_dir() / dump
        limits = perp_envelope_filters(root, [pair]).get(pair) or {}
        filled, unchecked = [], []
        for row in raw["instruments"]:
            lim = limits.get(row["venue"])
            if not lim:
                unchecked.append(row["venue"])
                continue
            row.update({k: str(lim[src]) for k, src in (("max_quantity", "max_limit_qty"), ("max_market_quantity", "max_market_qty")) if lim.get(src) not in (None, "")})
            filled.append(row["venue"])
        notes["venue_max_size"] = (f"from the contract master dump {root.name} (the venues' own rules at the dump time, not historical): max_quantity / max_market_quantity for {filled}; "
                                   f"NOT checked (not in the dump): {unchecked}; price bands not set (source UNVERIFIED)")
    if budget_report is not None:
        notes["budget_blocks"] = budget_report                                       # Phase 3 Part 2: the manifest states the source of every budget value (only when a block is set)
    notes["resync_delay_s"] = f"{profile.get('resync_delay_s', 5.0)} ASSUMED (profile setting; read by the replay driver, not part of AppConfig)"
    return raw, notes


def _transfer_section(raw: dict) -> dict[str, Any]:
    """Validate ``risk.transfers`` at load: positive delays, known venues, one route per leg."""
    from .transfers import TransferRoute

    section = dict(raw.get("risk", {}).get("transfers") or {})
    routes = [TransferRoute.from_config(row) for row in section.get("routes", [])]
    venues = set(raw["strategy"]["venues"])
    for route in routes:
        if {route.source, route.destination} - venues:
            raise ValueError(f"transfer route {route.source}->{route.destination} names a venue outside the strategy")
    keys = [route.key for route in routes]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate transfer route")
    return section


def _hedge_venues(raw: dict) -> tuple[str, ...]:
    """K3: ``strategy.hedge_venues`` (absent = ()). Each is a distinct venue, not one of ``venues``, with an instrument row for the strategy's instrument and capital in ``risk``. A list that does
    not hold is refused at load, before any session exists."""
    listed = raw["strategy"].get("hedge_venues") or []
    if not isinstance(listed, (list, tuple)) or not all(isinstance(v, str) and v for v in listed):
        raise ValueError("strategy.hedge_venues must be a list of venue names")
    venues = set(raw["strategy"]["venues"])
    if len(set(listed)) != len(listed):
        raise ValueError(f"strategy.hedge_venues lists a venue twice: {list(listed)}")
    if venues & set(listed):
        raise ValueError(f"strategy.hedge_venues repeats a strategy venue: {sorted(venues & set(listed))}")
    instrument_id = raw["strategy"]["instrument_id"]
    rows = {(x.get("venue"), x.get("instrument_id")) for x in raw.get("instruments", [])}
    capital = (raw.get("risk") or {}).get("initial_capital_by_venue") or {}
    for v in listed:
        if (v, instrument_id) not in rows:
            raise ValueError(f"strategy.hedge_venues names {v}, which has no instrument row for {instrument_id}")
        if v not in capital:
            raise ValueError(f"strategy.hedge_venues names {v}, which holds no capital (risk.initial_capital_by_venue)")
    return tuple(listed)


def _validate_strategy_venues(raw: dict) -> None:
    """The cross-venue strategy reads ``venues[0]`` and ``venues[1]``: require two distinct venues. 2i item 7 (owner 17 Nov): `strategy.single_venue: true` declares a one-venue session (a market-making
    quote book on one venue, which until now had to carry a dormant second venue); it then needs EXACTLY one venue, and a cross-venue strategy cannot run in it."""
    venues = list(raw["strategy"]["venues"])
    if raw["strategy"].get("single_venue"):
        if len(set(venues)) != 1:
            raise ValueError(f"strategy.single_venue needs exactly one venue, got {venues}")
        return
    if len(set(venues)) < 2:
        raise ValueError(
            f"strategy.venues must list at least two distinct venues for the "
            f"cross-venue strategy, got {venues}"
        )


def _margin_section(raw: dict, instruments: list[Instrument]):
    from .margin import MarginConfig

    config = MarginConfig.from_config(raw.get("risk", {}).get("margin"))
    known = {(i.venue, i.instrument_id) for i in instruments}
    for venue, row in config.venues.items():
        if venue not in raw["strategy"]["venues"]:
            raise ValueError(f"margin config for {venue}, which is not a strategy venue")
        for instrument_id in row.tiers:
            if (venue, instrument_id) not in known:
                raise ValueError(f"margin tiers for unknown instrument {venue}:{instrument_id}")
    return config


def _borrow_section(raw: dict) -> dict[str, Any]:
    """Validate ``risk.borrow`` at load so bad terms fail before a run starts."""
    from .borrow import BorrowLine, BorrowRecall

    section = dict(raw.get("risk", {}).get("borrow") or {})
    lines = [BorrowLine.from_config(row) for row in section.get("lines", [])]
    keys = [(line.venue, line.asset) for line in lines]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate borrow line for a venue/asset")
    for row in section.get("recalls", []):
        recall = BorrowRecall.from_config(row)
        if (recall.venue, recall.asset) not in keys:
            raise ValueError(f"recall {recall.recall_id} has no borrow line")
    return section
