"""Config key validation (requirement SDK02): an unknown key is an error, not a silent default.

``load_config`` checks the raw document against ``SCHEMA`` before building anything,
so a misspelt key (``entry_bpz``) or a section the platform does not read fails at load
with its full path and the nearest known key, instead of quietly running on a default.

Schema forms
    ``ANY``            the value is not checked here (a leaf, or data with its own validator)
    ``{key: schema}``  an object whose keys must all be listed
    ``Map(schema)``    an object keyed by data (venue, instrument or strategy ids)
    ``ListOf(schema)`` a list whose items match ``schema``
    ``Either(a, b)``   an object (``a``) or a list (``b``), as some sections accept both

Keys whose name starts with ``_`` are comments and are allowed anywhere. The schema lists
exactly what the loader and the subsystems it configures read; a new config key needs an
entry here (the error says so).
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
from typing import Any


ANY = object()


@dataclass(frozen=True)
class Map:
    values: Any


@dataclass(frozen=True)
class ListOf:
    item: Any


@dataclass(frozen=True)
class Either:
    as_object: Any
    as_list: Any


_DISTRIBUTION = {f"{name}_{unit}": ANY for name in ("base", "jitter", "tail", "std", "min", "max")
                 for unit in ("ms", "ns")} | {"tail_probability": ANY, "model": ANY}
_LATENCY_STAGES = ("market_data", "strategy", "risk", "entry", "submit_ack", "fill", "cancel")
_MARGIN_TIER = {"max_notional": ANY, "maintenance_rate": ANY, "initial_rate": ANY,
                "maintenance_deduction": ANY, "initial_deduction": ANY}

SCHEMA: dict[str, Any] = {
    "strategy": {"strategy_id": ANY, "instrument_id": ANY, "venues": ANY, "single_venue": ANY, "hedge_venues": ANY, "quantity": ANY,
                 "entry_bps": ANY, "min_net_edge_bps": ANY, "max_book_age_ms": ANY},
    "execution_mode": ANY,
    "origin": ANY,                       # set by raw_config_from_profile ('profile:<name>', the route with the safe-config checks); a plain config file has none
    "instruments": ListOf({
        "instrument_id": ANY, "venue": ANY, "symbol": ANY, "base": ANY, "quote": ANY, "tick_size": ANY,
        "quantity_step": ANY, "min_quantity": ANY, "min_notional": ANY, "taker_fee_bps": ANY,
        "maker_fee_bps": ANY, "status": ANY, "product_type": ANY, "leverage": ANY, "effective_from": ANY,
        "borrow_applicable": ANY, "contract_type": ANY, "contract_multiplier": ANY,
        "settlement_asset": ANY, "funding_interval_minutes": ANY, "funding_interval_hours": ANY,
        "funding_anchor": ANY, "funding_rate_cap": ANY, "funding_rate_floor": ANY,
        "max_quantity": ANY, "max_market_quantity": ANY, "price_band_up_ratio": ANY, "price_band_down_ratio": ANY,     # 15 Oct item 3 (absent = not checked)
    }),
    "fees": ListOf({"venue": ANY, "instrument_id": ANY, "effective_from": ANY, "tier": ANY,
                    "maker_fee_bps": ANY, "taker_fee_bps": ANY, "fee_asset": ANY, "fee_source": ANY,
                    "conservative_unverified": ANY}),
    "instrument_status_events": ListOf({"venue": ANY, "instrument_id": ANY, "effective_from": ANY,
                                        "source": ANY, "status": ANY, "tick_size": ANY,
                                        "quantity_step": ANY, "min_quantity": ANY, "min_notional": ANY, "learned_at": ANY}),
    "instrument_revisions": {"use_learned_time": ANY},    # B1 (15 Oct gap order, REF03): OFF unless set; a lookup at a decision time uses only revisions learned by then
    "risk": {
        "max_order_notional": ANY, "max_gross_notional": ANY, "max_position_base": ANY,
        "max_residual_base": ANY, "max_price_deviation_bps": ANY, "max_cash_reserved": ANY,
        "max_margin_reserved": ANY, "max_message_capacity": ANY, "max_instrument_gross_notional": ANY,
        "max_strategy_gross_notional": ANY, "max_strategy_net_notional": ANY,
        "max_strategy_package_notional": ANY, "max_venue_gross_notional": ANY,
        "initial_capital_by_venue": Map(ANY), "instrument_gross_limits": Map(ANY),
        "strategy_gross_limits": Map(ANY), "strategy_net_limits": Map(ANY), "venue_gross_limits": Map(ANY),
        "margin_accounts": Map({"available_cash": ANY, "available_margin": ANY, "margin_enabled": ANY,
                                "collateral_balance": ANY, "initial_margin_rate": ANY,
                                "maintenance_margin_rate": ANY, "liquidation_buffer_rate": ANY}),
        "inventory": {"model": ANY, "initial_base_by_venue": Map(ANY), "initial_quote_by_venue": Map(ANY)},
        "margin": {
            "evaluate_interval_ms": ANY, "flatten_after_liquidation": ANY, "mark_max_age_s": ANY, "missing_price_action": ANY, "mark_stamp": ANY,
            "venues": Map({
                "mode": ANY, "reported_tolerance": ANY, "isolated_margin": Map(ANY),
                "collateral": ListOf({"asset": ANY, "haircut": ANY, "eligible": ANY}),
                "liquidation": {"enabled": ANY, "fee_rate": ANY, "source": ANY},
                "tiers": Map(Either({"source": ANY, "tiers": ListOf(_MARGIN_TIER)}, ListOf(_MARGIN_TIER))),
            }),
        },
        "borrow": {
            "settle_lag_ms": ANY, "forced_close_fee_bps": ANY, "repay_policy": ANY,
            "lines": ListOf({"venue": ANY, "asset": ANY, "authorized": ANY, "limit": ANY, "interval_hours": ANY,
                             "rate_per_interval": ANY, "daily_rate": ANY, "basis": ANY, "anchor": ANY,
                             "charge_on_open": ANY, "source": ANY,
                             "rate_changes": ListOf({"effective_from": ANY, "rate_per_interval": ANY,
                                                     "daily_rate": ANY}),
                             "limit_changes": ListOf({"effective_from": ANY, "limit": ANY})}),
            "recalls": ListOf({"recall_id": ANY, "venue": ANY, "asset": ANY, "effective_from": ANY,
                               "deadline": ANY, "deadline_ms": ANY, "quantity": ANY,
                               "forced_close_price": ANY, "source": ANY}),
        },
        "transfers": {
            "routes": ListOf({"from": ANY, "to": ANY, "asset": ANY, "delay_ms": ANY, "fee": ANY,
                              "min_quantity": ANY, "fee_refunded_on_failure": ANY, "outcomes": ANY,
                              "source": ANY}),
            "rebalance": {"enabled": ANY, "cooldown_ms": ANY,
                          "assets": Map({"low_watermark": ANY, "target": ANY})},
        },
    },
    "oms": {
        "timeouts": {"report_timeout_ms": ANY, "query_interval_ms": ANY, "max_queries": ANY,
                     "kill_on_unresolved": ANY, "maker_ack_deadline": ANY, "cancel_owed_resends": ANY,
                     "restart_adopt_resting_orders": ANY, "restart_never_placed_after_ms": ANY, "stream_amended_fills": ANY},          # restart fixes (owner 10 Dec), absent = off
        "rate_limits": {"enabled": ANY, "quote_share": ANY, "quote_min_free": ANY, "poll_limited": ANY, "poll_share": ANY, "poll_min_free": ANY},
        "private_stream": {"okx_postonly_cancel_source": ANY},          # queue item 5 (owner 3 Dec, B3)
        "residual": {"max_residual_base": ANY, "max_residual_age_ms": ANY, "max_one_sided_notional": ANY,
                     "hedge_venue_priority": ANY, "max_residual_base_by_venue": ANY, "hold_new_risk_on_breach": ANY,
                     "allow_risk_reducing_under_stop": ANY, "max_unwind_attempts": ANY,
                     "unwind_price_slippage_bps": ANY, "unwind_urgency": ANY, "kill_after_ms": ANY,
                     "message_one_save": ANY, "hedge_lane_early": ANY, "hedge_records_after_send": ANY, "unwind_no_venue_alarm": ANY, "aggressive_unwind_band_bps": ANY, "exhausted_flatten": ANY, "events_on_change": ANY, "unwind_maker_venue_first": ANY, "unwind_leave_closable": ANY, "clock_from_venue_time": ANY, "order_purpose": ANY, "order_identity": ANY, "pair_positions": ANY, "running_totals": ANY, "fill_one_save": ANY, "unsent_orders_final": ANY, "journal_outage_limit_s": ANY, "decision_status": ANY, "decision_notes": ANY},
    },
    "sor": {"route_health": ANY, "parent": ANY, "parent_max_residual_base": ANY, "parent_hedge_deadline_s": ANY, "margin": ANY, "venue_budgets": ANY, "stp": ANY, "private_account_events": ANY, "route_financing": ANY,
            "self_cross_preference": ANY, "symbol_cap_usd": ANY, "route_checks": ANY, "strategy_parents": ANY, "parents": ANY, "resume_after_restart": ANY},   # resume_after_restart: 2.4 fix 1 (owner 10 Dec), absent = off   # parents: Step 13a (owner 10 Dec), several parents   # SOR AND DESK ORDER (owner 5 Dec); D9 self_cross_preference and D12 symbol_cap_usd (owner's answers 5 Dec)
    "operations": {"alerts_outbound": ANY, "operator_control": ANY, "monitor_session_state": ANY, "economics_open_basis": ANY, "persist_stops": ANY, "lot_residual_alarm_blocks": ANY, "okx_account_tiers": ANY, "fee_normaliser": ANY, "skip_ioc_fee_read": ANY, "economics_plan_tolerance": ANY, "venue_max_size_from": ANY, "testnet_three_venues": ANY, "paper_events_from_recording": ANY, "paper_markouts": ANY, "session_states": ANY, "order_verdict_record": ANY, "hedge_path_timing": ANY, "hedge_contention_record": ANY, "disk_space": {"warn_mb": ANY, "hold_mb": ANY, "every_s": ANY}},   # P10 / P8 (owner 3 Dec)
    "book_sanity": {"max_mid_jump_bps": ANY, "max_spread_bps": ANY, "jump_confirmation_updates": ANY},
    "time": {"max_event_latency_ms": ANY, "max_feed_age_ms": ANY, "max_cross_venue_skew_ms": ANY,
             "max_host_offset_ms": ANY, "max_host_drift_ppm": ANY, "negative_latency_tolerance_ms": ANY,
             "correct_host_offset": ANY, "host_offset_quantile": ANY, "host_offset_window": ANY,
             "host_offset_min_samples": ANY, "max_feed_delay_ms": ANY},
    "quality": {key: ANY for key in (
        "min_events", "max_gaps", "max_stale_intervals", "max_crossed_books", "max_duplicates",
        "max_out_of_order", "max_schema_exceptions", "max_rejected_partitions", "max_negative_latency",
        "max_impossible_latency", "max_unknown_instrument_rules", "max_persistence_lag_ms",
        "max_unpersisted_bytes", "max_price_jumps", "max_wide_spreads", "max_invalid_levels",
        "max_invalid_trades", "max_silent_feeds")},
    "monitoring": {key: ANY for key in (
        "max_data_age_ms", "min_partition_completeness", "max_gaps", "max_invalid_books",
        "max_schema_mismatches", "min_replay_events_per_second", "max_reconnects", "max_stale_disconnects",
        "max_persistence_lag_ms", "max_order_rejects", "max_open_residual_base", "max_dispatch_latency_ms",
        "max_rate_limit_utilization", "max_unhealthy_connectors", "max_active_kill_switches")},
    "latency": {"enabled": ANY, "seed": ANY, "preset": ANY,
                "profiles": Map({stage: _DISTRIBUTION for stage in _LATENCY_STAGES} | {"venue": ANY})},
    "backtest": {"drain_horizon_ms": ANY},
    "performance": {"max_feed_to_strategy_p99_ms": ANY, "max_paper_frame_overhead_p99_ms": ANY,
                    "max_route_decision_p99_ms": ANY, "min_replay_events_per_second": ANY},
    "strategies": {
        "cross_venue_arb": {"enabled": ANY},
        "maker_simulation": {"enabled": ANY, "venues": ANY, "quote_size": ANY, "quote_interval_ms": ANY,
                             "max_inventory": ANY, "seed": ANY, "depth": ANY, "engine": ANY,
                             "feed_lag_ms": ANY, "queue_position_frac": ANY, "replay_tie_priority": ANY},
        "mean_reversion": {"enabled": ANY, "strategy_id": ANY, "quantity": ANY, "window": ANY,
                           "min_samples": ANY, "sample_interval_ms": ANY, "entry_z": ANY, "exit_z": ANY,
                           "stop_z": ANY, "min_deviation_bps": ANY, "max_holding_ms": ANY, "cooldown_ms": ANY},
    },
    # Part 3 item 2 (owner 2 Dec): the depth-quality tracker on the live decision path. Live-path gap (owner 5 Dec, "close it"): every VenueStateConfig field, so a paper or live session builds
    # its trackers from the profile's whole block, as the replay does (a test keeps this list equal to the dataclass fields).
    "venue_state": {"ofi_window_s": ANY, "flow_window_s": ANY, "depth_baseline_alpha": ANY, "vol_alpha": ANY, "burst_window_s": ANY, "lambda_update_interval_s": ANY, "depth_quality": ANY, "dq_top_levels": ANY, "dq_flicker_window_s": ANY, "dq_match_window_s": ANY, "dq_flicker_min_volume": ANY, "dq_gap_stretch_bps": ANY, "dq_gap_level_size": ANY, "dq_gap_scan_levels": ANY, "dq_feed_fault_window_s": ANY, "dq_thin_ratio": ANY, "dq_gap_min_ticks": ANY, "dq_gap_min_bps": ANY, "dq_gap_within_bps": ANY, "dq_gap_eval_s": ANY, "dq_median_every_s": ANY, "dq_median_eta": ANY, "dq_median_min_samples": ANY, "dq_survival_levels": ANY, "dq_survival_window_s": ANY, "dq_survival_min_samples": ANY, "dq_baseline_tau_s": ANY, "dq_baseline_every_s": ANY, "dq_spike_z": ANY, "dq_scan_cache": ANY},
    "funding": {"rates": ANY, "rates_path": ANY, "mark_fallback": ANY, "max_abs_rate": ANY,
                "max_mark_age_ms": ANY, "max_rate_age_ms": ANY, "settle_lag_ms": ANY,
                "schedule_tolerance_ms": ANY},
    # Free text for the people running the watcher; read by nothing.
    "watch_notes": ANY,
}


def unknown_keys(document: Any, schema: Any = None, path: str = "") -> list[str]:
    """Every key in ``document`` the schema does not know, with a suggestion where one is close."""
    schema = SCHEMA if schema is None else schema
    if schema is ANY:
        return []
    if isinstance(schema, Either):
        return unknown_keys(document, schema.as_list if isinstance(document, list) else schema.as_object, path)
    if isinstance(schema, ListOf):
        if not isinstance(document, list):
            return []                                   # type errors are the loader's job
        return [problem for index, item in enumerate(document)
                for problem in unknown_keys(item, schema.item, f"{path}[{index}]")]
    if not isinstance(document, dict):
        return []
    problems = []
    for key, value in document.items():
        child = f"{path}.{key}" if path else str(key)
        if isinstance(schema, Map):
            problems += unknown_keys(value, schema.values, child)
        elif str(key).startswith("_"):
            continue                                    # a comment
        elif key not in schema:
            near = difflib.get_close_matches(str(key), list(schema), n=1)
            problems.append(child + (f" (did you mean '{near[0]}'?)" if near else ""))
        else:
            problems += unknown_keys(value, schema[key], child)
    return problems


def validate_config_keys(document: dict) -> None:
    problems = unknown_keys(document)
    if problems:
        raise ValueError(
            "unknown config key(s): " + "; ".join(problems)
            + " (a key the platform does not read would silently fall back to a default; "
              "fix the name, or add it to crypto_stat_arb.config_schema.SCHEMA if it is new)"
        )
