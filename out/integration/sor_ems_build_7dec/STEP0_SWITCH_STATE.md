# Switch state of the four profiles (Step 0 item 3)

Read with `new_backtest.profiles.switch_table` from the working tree at outer 88deb99 / core 2b75d78 on 7 Dec. "off (not set)" = the profile does not set the key, so the engine default applies. v1_20's `maker.fill_lot_floor: true` is another session's uncommitted edit of the profile (owner 7 Dec).

| Switch | Class | v1_18 | v1_20 | v1_21 | v1_22 |
|---|---|---|---|---|---|
| `arb.profile` | LEGACY_COMPAT | perp_perp_maker_taker_v1 | perp_perp_maker_taker_v1 | perp_perp_maker_taker_v1 | perp_perp_maker_taker_v1 |
| `arb.dispatch_mode` | MANDATORY | fill_triggered | fill_triggered | fill_triggered | fill_triggered |
| `valuation` | MANDATORY | common_timestamp | common_timestamp | common_timestamp | common_timestamp |
| `equity_bridge` | MANDATORY | raise | raise | raise | raise |
| `enforce_book_state` | MANDATORY | True | True | True | True |
| `trade_dedupe` | MANDATORY | multiset | multiset | multiset | multiset |
| `delta_uses_book_size` | MANDATORY | True | True | True | True |
| `maker.share_trade_volume` | MANDATORY | True | True | True | True |
| `maker.dedupe_trade_depth` | MANDATORY | True | True | True | True |
| `maker.exchange_time_eligibility` | MANDATORY | True | True | True | True |
| `arb.count_pending_exposure` | MANDATORY | True | True | True | True |
| `arb.count_unknown_exposure` | MANDATORY | True | True | True | True |
| `arb.maker_max_age_s` | MANDATORY | 15.0 | 15.0 | 15.0 | 15.0 |
| `timing.dead_feed_s` | MANDATORY | 5.0 | 5.0 | 5.0 | 5.0 |
| `breaker` | MANDATORY | set: consecutive_failures, failure_rate_thresh, failure_rate_window_n, hear | set: consecutive_failures, count_per_maker_order, failure_rate_thresh, fail | set: consecutive_failures, count_per_maker_order, failure_rate_thresh, fail | set: consecutive_failures, count_per_maker_order, failure_rate_thresh, fail |
| `hedge_faults.response` | MANDATORY | retry_unwind | retry_unwind | retry_unwind | retry_unwind |
| `cancel_time_basis` | MANDATORY | exchange | exchange | exchange | exchange |
| `timing.equal_time_policy` | LEGACY_COMPAT | market_first | market_first | market_first | market_first |
| `timing.truth_books` | MANDATORY | True | True | True | True |
| `maker.cancel_model` | CALIBRATED | proportional | proportional | proportional | proportional |
| `maker.unknown_queue_model` | CALIBRATED | depth_aware | depth_aware | depth_aware | depth_aware |
| `maker.vanish_clears_queue` | LEGACY_COMPAT | False | False | False | False |
| `maker.fill_evidence` | CALIBRATED | trade_confirm | trade_confirm | trade_confirm | trade_confirm |
| `maker.level_creator_trade_only` | LEGACY_COMPAT | False | False | False | False |
| `maker.opposite_cross_fills` | CALIBRATED | True | True | True | True |
| `maker.opposite_cross_confirm_ms` | CALIBRATED | 500.0 | 500.0 | 500.0 | 500.0 |
| `maker.opposite_cross_cap_to_print` | CALIBRATED | True | True | True | True |
| `arb.cross_venue_skew_clock` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.round_quotes_to_tick` | LEGACY_COMPAT | True | True | True | True |
| `message_atomic_book` | LEGACY_COMPAT | True | True | True | True |
| `arb.join_touch_on_tick_rounding` | LEGACY_COMPAT | True | True | True | True |
| `hedge_arrival_book` | LEGACY_COMPAT | truth | truth | truth | truth |
| `arb.net_ceiling_multiple` | MANDATORY | 1.0 | 1.0 | 1.0 | 1.0 |
| `arb.p_fail` | CALIBRATED | 0.07 | 0.07 | 0.07 | 0.07 |
| `arb.loss_fail_bps` | CALIBRATED | 7.8 | 7.8 | 7.8 | 7.8 |
| `arb.expected_hedge_move_bps_bid` | CALIBRATED | 0.0 | 0.0 | 0.0 | 0.0 |
| `adverse_table` | CALIBRATED | set: file, horizon_s, requote_horizon_s, sha256 | set: file, horizon_s, requote_horizon_s, sha256 | set: file, horizon_s, requote_horizon_s, sha256 | set: file, horizon_s, requote_horizon_s, sha256 |
| `maker.participation_cap` | CALIBRATED | True | True | True | True |
| `arb.entry_hedge_price` | CALIBRATED | vwap | vwap | vwap | vwap |
| `arb.funding_expected_holding_s` | CALIBRATED | 28800 | 28800 | 28800 | 28800 |
| `arb.funding_window_s` | CALIBRATED | 30 | 30 | 30 | 30 |
| `arb.participation_max` | CALIBRATED | 0.1 | 0.1 | 0.1 | 0.1 |
| `arb.quote_withdraw` | CALIBRATED | True | True | True | True |
| `do_not_quote` | CALIBRATED | off (not set) | off (not set) | off (not set) | off (not set) |
| `latency_preset` | CALIBRATED | tokyo_host_measured | tokyo_host_measured | tokyo_host_measured | tokyo_host_measured |
| `margin` | MANDATORY | set: above_last_tier, check_every_s, flatten_other_venue, mark_stamp, venue | set: above_last_tier, check_every_s, flatten_other_venue, mark_stamp, venue | set: above_last_tier, check_every_s, flatten_other_venue, mark_stamp, venue | set: above_last_tier, check_every_s, flatten_other_venue, mark_stamp, venue |
| `postonly_reject_model` | MANDATORY | on | on | on | on |
| `product_fee_consistency` | MANDATORY | True | True | True | True |
| `book_tape_repair` | LEGACY_COMPAT | False | False | False | False |
| `own_impact` | LEGACY_COMPAT | overlay | overlay | overlay | overlay |
| `equity_curve` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `equity_curve_exclude_unsafe` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `equity_curve_min_valid_samples` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `equity_curve_min_valid_fraction` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `quote_record` | LEGACY_COMPAT | off (not set) | True | True | True |
| `markout_views` | LEGACY_COMPAT | off (not set) | True | True | True |
| `opportunity_report` | LEGACY_COMPAT | off (not set) | True | True | True |
| `pair_ledger` | LEGACY_COMPAT | off (not set) | True | True | True |
| `cost_chain` | LEGACY_COMPAT | off (not set) | True | True | True |
| `arb_ticks_from_dataset` | LEGACY_COMPAT | True | True | True | True |
| `markout_resolve` | LEGACY_COMPAT | off (not set) | exact | exact | exact |
| `markout_fill_price_denominator` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `markout_mid_max_age_s` | LEGACY_COMPAT | off (not set) | 2.0 | 2.0 | 2.0 |
| `rpi_flag_any_case` | LEGACY_COMPAT | off (not set) | True | True | True |
| `recorded_truth_books` | LEGACY_COMPAT | off (not set) | True | True | True |
| `session_cancel_time_basis` | LEGACY_COMPAT | off (not set) | True | True | True |
| `session_equal_time_policy` | LEGACY_COMPAT | off (not set) | True | True | True |
| `session_paper_processing_clock` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `session_monotonic_clock` | LEGACY_COMPAT | off (not set) | True | True | True |
| `own_take_refresh` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `own_take_decisions` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `own_take_query_marker` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `own_take_release` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `own_take_snapshot_release` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.ledger_epoch` | LEGACY_COMPAT | True | True | True | True |
| `execution.primary.reprice` | CALIBRATED | set: amend_first, band_down_bps, band_up_bps, debounce_ms, enabled, jump_bp | set: amend_first, band_down_bps, band_up_bps, debounce_ms, enabled, jump_bp | set: amend_first, band_down_bps, band_up_bps, debounce_ms, enabled, jump_bp | set: amend_first, band_down_bps, band_up_bps, debounce_ms, enabled, jump_bp |
| `placement_book` | LEGACY_COMPAT | view | view | view | view |
| `fee_source` | LEGACY_COMPAT | core | core | core | core |
| `funding_source` | LEGACY_COMPAT | core | core | core | core |
| `margin_source` | LEGACY_COMPAT | core | core | core | core |
| `ledger_source` | LEGACY_COMPAT | core | core | core | core |
| `resync_delay_s` | LEGACY_COMPAT | 5.0 | 5.0 | 5.0 | 5.0 |
| `runtime` | LEGACY_COMPAT | session | session | session | session |
| `trust_local_ts` | CALIBRATED | set: binance, bybit | set: binance, bybit | set: binance, bybit | set: binance, bybit |
| `maker.fill_through_prints` | LEGACY_COMPAT | False | False | False | False |
| `maker.through_print_volume_limited` | LEGACY_COMPAT | False | False | False | False |
| `maker.depletion_ledger` | LEGACY_COMPAT | True | True | True | True |
| `maker.unknown_queue_dist` | CALIBRATED | fitted | fitted | fitted | fitted |
| `dislocation` | LEGACY_COMPAT | set: baseline_window_s, close_bps, close_hold_s, data_lookback_s, enabled,  | set: baseline_window_s, close_bps, close_hold_s, data_lookback_s, enabled,  | set: baseline_window_s, close_bps, close_hold_s, data_lookback_s, enabled,  | set: baseline_window_s, close_bps, close_hold_s, data_lookback_s, enabled,  |
| `cost_records` | LEGACY_COMPAT | set: estimate_at_decision | set: estimate_at_decision | set: estimate_at_decision | set: estimate_at_decision |
| `incident_capture` | LEGACY_COMPAT | set: cooldown_seconds, enabled, mark_seconds, max_captures, min_free_bytes, | set: cooldown_seconds, enabled, mark_seconds, max_captures, min_free_bytes, | set: cooldown_seconds, enabled, mark_seconds, max_captures, min_free_bytes, | set: cooldown_seconds, enabled, mark_seconds, max_captures, min_free_bytes, |
| `feed_health` | LEGACY_COMPAT | set: actions, delay_degraded_ms, delay_unsafe_ms, feed_delayed_ms, own_lag_ | set: actions, delay_degraded_ms, delay_unsafe_ms, feed_delayed_ms, own_lag_ | set: actions, delay_degraded_ms, delay_unsafe_ms, feed_delayed_ms, own_lag_ | set: actions, delay_degraded_ms, delay_unsafe_ms, feed_delayed_ms, own_lag_ |
| `oms.residual.max_residual_age_ms` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `execution.budgets` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `execution.hedge.schedule` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `execution.hedge.depth_short_flag` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.clip_binding_counters` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `oms.residual_events_on_change` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `oms.okx_postonly_cancel_source` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `operations` | LEGACY_COMPAT | off (not set) | set: economics_open_basis, monitor_session_state, operator_control, persist | set: economics_open_basis, monitor_session_state, paper_events_from_recordi | set: economics_open_basis, monitor_session_state, paper_events_from_recordi |
| `breaker.count_per_maker_order` | LEGACY_COMPAT | off (not set) | True | True | True |
| `oms.book_gate_rule` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `oms.session_limits` | LEGACY_COMPAT | set: account_tier_check, clock_offset, daily_loss_stop_usdt_per_sol_of_clip | set: account_tier_check, cancel_sweep_live_only, clock_offset, daily_loss_s | set: account_tier_check, cancel_sweep_live_only, clock_offset, daily_loss_s | set: account_tier_check, cancel_sweep_live_only, clock_offset, daily_loss_s |
| `oms.cancel_on_disconnect` | LEGACY_COMPAT | off (not set) | set: refresh_s, venues, window_s | set: refresh_s, venues, window_s | set: refresh_s, venues, window_s |
| `oms.persistent_http` | LEGACY_COMPAT | off (not set) | True | True | True |
| `oms.account_fee_check` | LEGACY_COMPAT | True | True | True | True |
| `oms.cancel_owed_resends` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `oms.aggressive_unwind_band_bps` | LEGACY_COMPAT | 30.0 | 30.0 | 30.0 | 30.0 |
| `oms.exhausted_flatten` | LEGACY_COMPAT | True | True | True | True |
| `oms.unwind_no_venue_alarm` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `sor` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | set: margin, parent_hedge_deadline_s, parent_max_residual_base, private_acc |
| `oms.unwind_maker_venue_first` | LEGACY_COMPAT | off (not set) | True | True | True |
| `oms.maker_ack_deadline` | LEGACY_COMPAT | True | True | True | True |
| `arb.close_reservation` | LEGACY_COMPAT | True | True | True | True |
| `arb.close_triggers` | LEGACY_COMPAT | ['edge'] | ['edge'] | ['edge'] | ['edge'] |
| `arb.max_pair_hold_s` | LEGACY_COMPAT | 3600.0 | 3600.0 | 3600.0 | 3600.0 |
| `arb.funding_close_lead_s` | LEGACY_COMPAT | 300.0 | 300.0 | 300.0 | 300.0 |
| `arb.end_of_session_utc_s` | LEGACY_COMPAT | -1.0 | -1.0 | -1.0 | -1.0 |
| `arb.close_unfilled_after_s` | LEGACY_COMPAT | 60.0 | 60.0 | 60.0 | 60.0 |
| `arb.close_withdraw` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.entry_hedge_depth_check` | LEGACY_COMPAT | off (not set) | refuse_short | refuse_short | refuse_short |
| `arb.entry_size_rule` | LEGACY_COMPAT | off (not set) | hedge_cap | hedge_cap | hedge_cap |
| `arb.respect_route_map` | LEGACY_COMPAT | off (not set) | True | True | True |
| `arb.edge_size` | LEGACY_COMPAT | off (not set) | final | final | final |
| `arb.sizing_record` | LEGACY_COMPAT | off (not set) | True | True | True |
| `arb.entry_hedge_depth_cap_bps` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.stale_quote_rule` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.close_pairs` | LEGACY_COMPAT | reduce_only_quote | reduce_only_quote | reduce_only_quote | reduce_only_quote |
| `arb.requote_delay_after_withdraw_s` | CALIBRATED | 1.0 | 1.0 | 1.0 | 1.0 |
| `margin.mark_stamp` | LEGACY_COMPAT | own_timestamp | own_timestamp | own_timestamp | own_timestamp |
| `trace_rejects` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `seed` | LEGACY_COMPAT | 7 | 7 | 7 | 7 |
| `hedge_faults.seed` | LEGACY_COMPAT | 11 | 11 | 11 | 11 |
| `hedge_faults.dust_carry` | LEGACY_COMPAT | next_hedge | next_hedge | next_hedge | next_hedge |
| `hedge_faults.dust_alarm_after_s` | LEGACY_COMPAT | 60.0 | 60.0 | 60.0 | 60.0 |
| `hedge_faults.dust_max_notional_usdt` | LEGACY_COMPAT | 50.0 | 50.0 | 50.0 | 50.0 |
| `hedge_faults.late_fill_after_close` | LEGACY_COMPAT | reopen | reopen | reopen | reopen |
| `hedge_faults.dust_bound_rule` | LEGACY_COMPAT | aggregate | aggregate | aggregate | aggregate |
| `hedge_faults.dust_max_age_s` | LEGACY_COMPAT | 300.0 | 300.0 | 300.0 | 300.0 |
| `hedge_faults.silent_carry_bound` | LEGACY_COMPAT | below_one_lot | below_one_lot | below_one_lot | below_one_lot |
| `execution.routing.mode` | LEGACY_COMPAT | shadow | shadow | shadow | shadow |
| `execution.price_cap_required` | CALIBRATED | True | True | True | True |
| `execution.one_hedge_child` | MANDATORY | enforce | enforce | enforce | enforce |
| `execution.risk_reservation` | MANDATORY | enforce | enforce | enforce | enforce |
| `arb.mode` | LEGACY_COMPAT | maker_taker | maker_taker | maker_taker | maker_taker |
| `arb.block_on_toxic` | CALIBRATED | False | False | False | False |
| `arb.max_net_base_hard` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.max_gross_long_base` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.max_gross_short_base` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.mark_inventory_venue` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.maker_count_inflight` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.maker_passive_side` | LEGACY_COMPAT | bid | bid | bid | bid |
| `arb.estimate_at_decision` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.do_not_quote` | CALIBRATED | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.funding_credit` | CALIBRATED | floor_zero | floor_zero | floor_zero | floor_zero |
| `arb.funding_horizon` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.planned_holding_s` | CALIBRATED | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.funding_counterfactual` | LEGACY_COMPAT | off (not set) | True | True | True |
| `maker.unknown_queue_fit` | CALIBRATED |  |  |  |  |
| `maker.dedupe_time_basis` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.snapshot_trade_explain` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.queue_model` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.cohort_age` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.queue_empty_threshold` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.exclude_rpi_trades` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.captured_depth_action` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `maker.fill_lot_floor` | LEGACY_COMPAT | off (not set) | True | off (not set) | off (not set) |
| `maker.postonly_amend_cross` | LEGACY_COMPAT | cancel_order | cancel_order | cancel_order | cancel_order |
| `venue_state.depth_quality` | LEGACY_COMPAT | off (not set) | True | True | True |
| `venue_state.dq_scan_cache` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `arb.hole_policy` | LEGACY_COMPAT | off (not set) | size_to_gap | size_to_gap | size_to_gap |
| `arb.hole_persistence_s` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `agent_flow.seed` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `agent_flow.enabled` | LEGACY_COMPAT | off (not set) | off (not set) | off (not set) | off (not set) |
| `ack_latency.source` | CALIBRATED | off (not set) | off (not set) | off (not set) | off (not set) |
| `ack_latency.calibration_path` | CALIBRATED | off (not set) | off (not set) | off (not set) | off (not set) |
| `ack_latency.period` | CALIBRATED | off (not set) | off (not set) | off (not set) | off (not set) |
| `session_economics` | LEGACY_COMPAT | True | True | True | True |
| `causal_intervals` | LEGACY_COMPAT | True | True | True | True |
| `latency_report` | LEGACY_COMPAT | True | True | True | True |

Switches where v1_20, v1_21 and v1_22 differ: `operations`, `sor`, `maker.fill_lot_floor`.
