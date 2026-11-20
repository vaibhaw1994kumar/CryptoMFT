# PART 1 d: every capability key, its value in v1_18 and its state

Generated from `new_backtest.profiles.SWITCHES` (92 registered switches) and the dataclass fields of the profile's nested blocks that are accepted but NOT registered. REPORT ONLY.

## Registered switches (92)

| Key | Class | v1_18 | State |
|---|---|---|---|
| `arb.profile` | LEGACY_COMPAT | `"perp_perp_maker_taker_v1"` | ON |
| `arb.dispatch_mode` | MANDATORY | `"fill_triggered"` | ON (MANDATORY control) |
| `valuation` | MANDATORY | `"common_timestamp"` | ON (MANDATORY control) |
| `equity_bridge` | MANDATORY | `"raise"` | ON (MANDATORY control) |
| `enforce_book_state` | MANDATORY | `true` | ON (MANDATORY control) |
| `trade_dedupe` | MANDATORY | `"multiset"` | ON (MANDATORY control) |
| `delta_uses_book_size` | MANDATORY | `true` | ON (MANDATORY control) |
| `maker.share_trade_volume` | MANDATORY | `true` | ON (MANDATORY control) |
| `maker.dedupe_trade_depth` | MANDATORY | `true` | ON (MANDATORY control) |
| `maker.exchange_time_eligibility` | MANDATORY | `true` | ON (MANDATORY control) |
| `arb.count_pending_exposure` | MANDATORY | `true` | ON (MANDATORY control) |
| `arb.count_unknown_exposure` | MANDATORY | `true` | ON (MANDATORY control) |
| `arb.maker_max_age_s` | MANDATORY | `15.0` | ON (MANDATORY control) |
| `timing.dead_feed_s` | MANDATORY | `5.0` | ON (MANDATORY control) |
| `breaker` | MANDATORY | `(block, 9 keys)` | ON (MANDATORY control) |
| `hedge_faults.response` | MANDATORY | `"retry_unwind"` | ON (MANDATORY control) |
| `cancel_time_basis` | MANDATORY | `"exchange"` | ON (MANDATORY control) |
| `timing.equal_time_policy` | LEGACY_COMPAT | `"market_first"` | ON |
| `timing.truth_books` | MANDATORY | `true` | ON (MANDATORY control) |
| `maker.cancel_model` | CALIBRATED | `"proportional"` | ON |
| `maker.unknown_queue_model` | CALIBRATED | `"depth_aware"` | ON |
| `maker.vanish_clears_queue` | LEGACY_COMPAT | `false` | OFF BY DECISION (v1.1 step 7 (owner): a vanished level alone never fills an order) |
| `maker.fill_evidence` | CALIBRATED | `"trade_confirm"` | ON |
| `maker.level_creator_trade_only` | LEGACY_COMPAT | `false` | UNDECIDED (opt-in simulator rule, no recorded decision) |
| `maker.opposite_cross_fills` | CALIBRATED | `true` | ON |
| `maker.opposite_cross_confirm_ms` | CALIBRATED | `500.0` | ON |
| `maker.opposite_cross_cap_to_print` | CALIBRATED | `true` | ON |
| `arb.round_quotes_to_tick` | LEGACY_COMPAT | `true` | ON |
| `message_atomic_book` | LEGACY_COMPAT | `true` | ON |
| `arb.join_touch_on_tick_rounding` | LEGACY_COMPAT | `true` | ON |
| `hedge_arrival_book` | LEGACY_COMPAT | `"truth"` | ON |
| `arb.net_ceiling_multiple` | MANDATORY | `1.0` | ON (MANDATORY control) |
| `arb.p_fail` | CALIBRATED | `0.07` | UNDECIDED (decision_status p_fail SCENARIO_NOT_CALIBRATED) |
| `arb.loss_fail_bps` | CALIBRATED | `7.8` | UNDECIDED (decision_status loss_fail_bps SCENARIO_NOT_CALIBRATED) |
| `arb.expected_hedge_move_bps_bid` | CALIBRATED | `0.0` | ON |
| `adverse_table` | CALIBRATED | `(block, 4 keys)` | ON |
| `maker.participation_cap` | CALIBRATED | `true` | ON |
| `arb.entry_hedge_price` | CALIBRATED | `"vwap"` | ON |
| `arb.funding_expected_holding_s` | CALIBRATED | `28800` | ON |
| `arb.funding_window_s` | CALIBRATED | `30` | ON |
| `arb.participation_max` | CALIBRATED | `0.1` | ON |
| `arb.quote_withdraw` | CALIBRATED | `true` | ON |
| `do_not_quote` | CALIBRATED | `"<absent>"` | UNDECIDED (absent in EVERY profile file; the registry note says v1_7 pins it: registry and files disagree) |
| `latency_preset` | CALIBRATED | `"singapore"` | ON |
| `margin` | MANDATORY | `(block, 5 keys)` | ON (MANDATORY control) |
| `postonly_reject_model` | MANDATORY | `"on"` | ON (MANDATORY control) |
| `product_fee_consistency` | MANDATORY | `true` | ON (MANDATORY control) |
| `book_tape_repair` | LEGACY_COMPAT | `false` | OFF BY DECISION (v1.1 step 5 (owner): no double depletion from the trade tape) |
| `own_impact` | LEGACY_COMPAT | `"overlay"` | ON |
| `maker.ledger_epoch` | LEGACY_COMPAT | `true` | ON |
| `execution.primary.reprice` | CALIBRATED | `(block, 10 keys)` | ON |
| `placement_book` | LEGACY_COMPAT | `"view"` | ON |
| `fee_source` | LEGACY_COMPAT | `"core"` | ON |
| `funding_source` | LEGACY_COMPAT | `"core"` | ON |
| `margin_source` | LEGACY_COMPAT | `"core"` | ON |
| `ledger_source` | LEGACY_COMPAT | `"core"` | ON |
| `resync_delay_s` | LEGACY_COMPAT | `5.0` | ON |
| `runtime` | LEGACY_COMPAT | `"session"` | ON |
| `trust_local_ts` | CALIBRATED | `{"bybit": false, "binance": false}` | ON |
| `maker.fill_through_prints` | LEGACY_COMPAT | `false` | OFF BY DECISION (owner 7 Nov: not part of v1_2; turn on only together with through_print_volume_limited on the owner's instruction) |
| `maker.through_print_volume_limited` | LEGACY_COMPAT | `false` | OFF BY DECISION (owner 7 Nov: on only together with fill_through_prints, on the owner's instruction) |
| `maker.depletion_ledger` | LEGACY_COMPAT | `true` | ON |
| `maker.unknown_queue_dist` | CALIBRATED | `"fitted"` | ON |
| `dislocation` | LEGACY_COMPAT | `(block, 13 keys)` | ON |
| `cost_records` | LEGACY_COMPAT | `{"estimate_at_decision": true}` | ON |
| `incident_capture` | LEGACY_COMPAT | `(block, 8 keys)` | ON |
| `feed_health` | LEGACY_COMPAT | `(block, 9 keys)` | ON |
| `oms.session_limits` | LEGACY_COMPAT | `(block, 9 keys)` | ON |
| `oms.account_fee_check` | LEGACY_COMPAT | `true` | ON |
| `oms.maker_ack_deadline` | LEGACY_COMPAT | `true` | ON |
| `arb.close_reservation` | LEGACY_COMPAT | `true` | ON |
| `arb.close_triggers` | LEGACY_COMPAT | `["edge"]` | ON for edge; time_stop / funding / inventory_limit / margin_limit / end_of_session UNDECIDED (owner decision pending; run D) |
| `arb.max_pair_hold_s` | LEGACY_COMPAT | `3600.0` | UNDECIDED (inert (time_stop not listed); time_stop waits for the owner's decision (run D churn finding)) |
| `arb.funding_close_lead_s` | LEGACY_COMPAT | `300.0` | UNDECIDED (inert (funding trigger not listed); waits for the owner's decision) |
| `arb.end_of_session_utc_s` | LEGACY_COMPAT | `-1.0` | UNDECIDED (-1 = the end_of_session close trigger off; no decision recorded (not in the 20 Nov order)) |
| `arb.close_unfilled_after_s` | LEGACY_COMPAT | `60.0` | ON |
| `arb.close_pairs` | LEGACY_COMPAT | `"reduce_only_quote"` | ON |
| `arb.requote_delay_after_withdraw_s` | CALIBRATED | `1.0` | ON |
| `margin.mark_stamp` | LEGACY_COMPAT | `"own_timestamp"` | ON |
| `trace_rejects` | LEGACY_COMPAT | `"<absent>"` | UNDECIDED (diagnostic reject trace (observation only); no recorded decision) |
| `seed` | LEGACY_COMPAT | `7` | ON |
| `hedge_faults.seed` | LEGACY_COMPAT | `11` | ON |
| `hedge_faults.dust_carry` | LEGACY_COMPAT | `"next_hedge"` | ON |
| `hedge_faults.dust_alarm_after_s` | LEGACY_COMPAT | `60.0` | ON |
| `hedge_faults.dust_max_notional_usdt` | LEGACY_COMPAT | `50.0` | ON |
| `hedge_faults.late_fill_after_close` | LEGACY_COMPAT | `"reopen"` | ON |
| `hedge_faults.dust_bound_rule` | LEGACY_COMPAT | `"aggregate"` | ON |
| `hedge_faults.dust_max_age_s` | LEGACY_COMPAT | `300.0` | ON |
| `hedge_faults.silent_carry_bound` | LEGACY_COMPAT | `"below_one_lot"` | ON |
| `execution.price_cap_required` | CALIBRATED | `true` | ON |
| `execution.one_hedge_child` | MANDATORY | `"enforce"` | ON (MANDATORY control) |
| `execution.risk_reservation` | MANDATORY | `"enforce"` | ON (MANDATORY control) |

## Accepted by the profile loader but not in the registry (116 fields of arb, maker, venue_state, agent_flow, ack_latency; `impact` and `split` blocks absent = OFF BY DECISION)

| Key | Registered | v1_18 | State |
|---|---|---|---|
| `arb.mode` | not registered | `"maker_taker"` | ON (set in the file) |
| `arb.min_net_edge_bps` | not registered | `1.0` | VALUE (parameter, set in the file) |
| `arb.safety_buffer_bps` | not registered | `0.5` | VALUE (parameter, default) |
| `arb.quote_withdraw_hysteresis_bps` | not registered | `1.5` | VALUE (parameter, set in the file) |
| `arb.max_book_age_s` | not registered | `0.5` | VALUE (parameter, default) |
| `arb.max_touch_age_s` | not registered | `0.3` | VALUE (parameter, default) |
| `arb.max_spread_bps` | not registered | `50.0` | VALUE (parameter, default) |
| `arb.block_on_toxic` | not registered | `false` | OFF BY DECISION (did not pass the 10 Nov holdout) |
| `arb.toxic_trade_sign` | not registered | `0.75` | VALUE (parameter, default) |
| `arb.toxic_depth_collapse` | not registered | `0.6` | VALUE (parameter, default) |
| `arb.max_clip_base` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.max_clip_notional` | not registered | `25000.0` | VALUE (parameter, default) |
| `arb.max_walk_bps` | not registered | `2.0` | VALUE (parameter, default) |
| `arb.min_clip_notional` | not registered | `50.0` | VALUE (parameter, default) |
| `arb.depth_utilisation` | not registered | `0.5` | VALUE (parameter, default) |
| `arb.max_position_base` | not registered | `1.0` | VALUE (parameter, default) |
| `arb.max_venue_imbalance_base` | not registered | `2.0` | VALUE (parameter, set in the file) |
| `arb.max_net_base_hard` | not registered | `null` | UNDECIDED (not set: no hard net cap beyond the ceiling) |
| `arb.fill_headroom_base` | not registered | `0.25` | VALUE (parameter, set in the file) |
| `arb.max_gross_long_base` | not registered | `null` | UNDECIDED (not set) |
| `arb.max_gross_short_base` | not registered | `null` | UNDECIDED (not set) |
| `arb.mark_inventory_venue` | not registered | `null` | UNDECIDED (default None, no recorded decision) |
| `arb.max_common_staleness_s` | not registered | `1.0` | VALUE (parameter, default) |
| `arb.maker_max_live_orders` | not registered | `1` | VALUE (parameter, default) |
| `arb.maker_count_inflight` | not registered | `true` | ON (default) |
| `arb.maker_passive_side` | not registered | `"bid"` | ON (set in the file) |
| `arb.estimate_at_decision` | not registered | `true` | ON (set through cost_records.estimate_at_decision) |
| `arb.expected_hedge_move_bps_ask` | not registered | `-0.14602462230064214` | VALUE (parameter, set in the file) |
| `arb.adverse_table` | not registered | `"<crypto_stat_arb.strategies.edge.AdverseTable object at 0x1...` | VALUE (parameter, default) |
| `arb.do_not_quote` | not registered | `null` | UNDECIDED (default None, no recorded decision) |
| `arb.adverse_horizon_s` | not registered | `0.05` | VALUE (parameter, default) |
| `arb.adverse_requote_horizon_s` | not registered | `1.0` | VALUE (parameter, default) |
| `arb.expected_hedge_slippage_bps` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.funding_holding_bps` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.funding_credit` | not registered | `"floor_zero"` | ON (floor_zero, owner 14 Nov) |
| `arb.funding_rate_max_age_s` | not registered | `600.0` | VALUE (parameter, default) |
| `arb.participation_window_s` | not registered | `60` | VALUE (parameter, set in the file) |
| `arb.funding_window_after_s` | not registered | `30.0` | VALUE (parameter, default) |
| `arb.min_resignal_gap_s` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.min_fill_prob` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.fill_gate_horizon_s` | not registered | `5` | VALUE (parameter, set in the file) |
| `arb.fill_gate_queue_floor` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.max_adverse_prob` | not registered | `1.0` | VALUE (parameter, default) |
| `arb.max_ttf_s` | not registered | `0.0` | VALUE (parameter, default) |
| `arb.max_cross_venue_skew_s` | not registered | `0.2` | VALUE (parameter, set in the file) |
| `arb.venue_ticks` | not registered | `{"bybit": 0.001, "binance": 0.001}` | VALUE (parameter, set in the file) |
| `arb.maker_venues` | not registered | `["bybit"]` | VALUE (parameter, set in the file) |
| `maker.trade_fill_share` | not registered | `1.0` | VALUE (parameter, default) |
| `maker.delta_fill_share` | not registered | `0.15` | VALUE (parameter, default) |
| `maker.snapshot_fill_share` | not registered | `0.05` | VALUE (parameter, default) |
| `maker.queue_stress_multiplier` | not registered | `1.0` | VALUE (parameter, default) |
| `maker.fill_horizons_s` | not registered | `[1, 5, 15]` | VALUE (parameter, default) |
| `maker.min_queue_ahead` | not registered | `25.0` | VALUE (parameter, set in the file) |
| `maker.unknown_queue_fit` | not registered | `""` | ON (set in the file) |
| `maker.unknown_queue_fallback` | not registered | `25.0` | VALUE (parameter, set in the file) |
| `maker.unknown_queue_floor` | not registered | `0.0` | VALUE (parameter, set in the file) |
| `maker.unknown_queue_median` | not registered | `0.0` | VALUE (parameter, default) |
| `maker.unknown_queue_sigma` | not registered | `0.0` | VALUE (parameter, default) |
| `maker.unknown_queue_seed` | not registered | `7` | VALUE (parameter, default) |
| `maker.dedupe_window_s` | not registered | `0.15` | VALUE (parameter, default) |
| `maker.dedupe_time_basis` | not registered | `"exchange"` | ON (default exchange) |
| `maker.snapshot_trade_explain` | not registered | `true` | ON (default) |
| `maker.cancel_power_n` | not registered | `1.0` | VALUE (parameter, default) |
| `maker.evidence_window_ms` | not registered | `50.0` | VALUE (parameter, set in the file) |
| `maker.evidence_fill_fraction` | not registered | `0.15` | VALUE (parameter, default) |
| `maker.queue_model` | not registered | `"scalar"` | UNDECIDED (default scalar; no recorded decision on the alternatives) |
| `maker.cohort_age` | not registered | `"uniform"` | UNDECIDED (default uniform) |
| `maker.cohort_hazard_theta` | not registered | `1.0` | VALUE (parameter, default) |
| `maker.cohort_unknown_age_s` | not registered | `30.0` | VALUE (parameter, default) |
| `maker.queue_empty_threshold` | not registered | `"absolute"` | UNDECIDED (default absolute) |
| `maker.queue_empty_lot` | not registered | `0.0` | VALUE (parameter, default) |
| `maker.queue_empty_frac` | not registered | `0.05` | VALUE (parameter, default) |
| `maker.exclude_rpi_trades` | not registered | `false` | UNDECIDED (built 20 Nov, off by default; listed in every run record) |
| `maker.captured_depth_action` | not registered | `"flag"` | ON in flag mode; refuse mode OFF BY DECISION (flag first, refuse later, 20 Nov) |
| `maker.postonly_amend_cross` | not registered | `"cancel_order"` | ON (cancel_order, v1_15, owner 18 Nov) |
| `venue_state.flow_window_s` | not registered | `2.0` | VALUE (parameter, default) |
| `venue_state.depth_baseline_alpha` | not registered | `0.02` | VALUE (parameter, default) |
| `venue_state.vol_alpha` | not registered | `0.05` | VALUE (parameter, default) |
| `venue_state.burst_window_s` | not registered | `1.0` | VALUE (parameter, default) |
| `venue_state.lambda_update_interval_s` | not registered | `0.25` | VALUE (parameter, default) |
| `venue_state.depth_quality` | not registered | `false` | REPLAY SETTING (run_day.py --depth-quality); not read by the core session; UNDECIDED as a candidate key |
| `venue_state.dq_top_levels` | not registered | `5` | VALUE (parameter, default) |
| `venue_state.dq_flicker_window_s` | not registered | `10.0` | VALUE (parameter, default) |
| `venue_state.dq_match_window_s` | not registered | `0.05` | VALUE (parameter, default) |
| `venue_state.dq_flicker_min_volume` | not registered | `1.0` | VALUE (parameter, default) |
| `venue_state.dq_gap_stretch_bps` | not registered | `3.0` | VALUE (parameter, default) |
| `venue_state.dq_gap_level_size` | not registered | `0.0` | VALUE (parameter, default) |
| `venue_state.dq_gap_scan_levels` | not registered | `200` | VALUE (parameter, default) |
| `venue_state.dq_feed_fault_window_s` | not registered | `2.0` | VALUE (parameter, default) |
| `venue_state.dq_thin_ratio` | not registered | `0.25` | VALUE (parameter, default) |
| `venue_state.dq_gap_min_ticks` | not registered | `3` | VALUE (parameter, default) |
| `venue_state.dq_gap_min_bps` | not registered | `0.0` | VALUE (parameter, default) |
| `venue_state.dq_gap_within_bps` | not registered | `10.0` | VALUE (parameter, default) |
| `venue_state.dq_gap_eval_s` | not registered | `0.1` | VALUE (parameter, default) |
| `venue_state.dq_median_every_s` | not registered | `1.0` | VALUE (parameter, default) |
| `venue_state.dq_median_eta` | not registered | `0.02` | VALUE (parameter, default) |
| `venue_state.dq_median_min_samples` | not registered | `50` | VALUE (parameter, default) |
| `venue_state.dq_survival_levels` | not registered | `3` | VALUE (parameter, default) |
| `venue_state.dq_survival_window_s` | not registered | `10.0` | VALUE (parameter, default) |
| `venue_state.dq_survival_min_samples` | not registered | `20` | VALUE (parameter, default) |
| `venue_state.dq_baseline_tau_s` | not registered | `600.0` | VALUE (parameter, default) |
| `venue_state.dq_baseline_every_s` | not registered | `1.0` | VALUE (parameter, default) |
| `venue_state.dq_spike_z` | not registered | `4.0` | VALUE (parameter, default) |
| `agent_flow.taker_rate_per_s` | not registered | `2.0` | VALUE (parameter, default) |
| `agent_flow.typical_size_usdt` | not registered | `50.0` | VALUE (parameter, default) |
| `agent_flow.buy_fraction` | not registered | `0.5` | VALUE (parameter, default) |
| `agent_flow.size_cv` | not registered | `1.0` | VALUE (parameter, default) |
| `agent_flow.seed` | not registered | `null` | UNDECIDED (default None, no recorded decision) |
| `agent_flow.enabled` | not registered | `false` | UNDECIDED (background agent model, off by default; no recorded decision) |
| `ack_latency.source` | not registered | `"empirical"` | UNDECIDED (default 'empirical', no recorded decision) |
| `ack_latency.fixed_ms` | not registered | `0.0` | VALUE (parameter, default) |
| `ack_latency.calibration_path` | not registered | `"/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform...` | UNDECIDED (default '/Users/vaibhav/Documents/Newproject/crypto_MFT_arb_platform/config/lifecycle_calibration_perp_bybit.json', no recorded decision) |
| `ack_latency.period` | not registered | `"all"` | UNDECIDED (default 'all', no recorded decision) |
| `ack_latency.scale` | not registered | `1.0` | VALUE (parameter, default) |
| `ack_latency.max_ms` | not registered | `2000.0` | VALUE (parameter, default) |
| `ack_latency.seed` | not registered | `5` | VALUE (parameter, default) |
