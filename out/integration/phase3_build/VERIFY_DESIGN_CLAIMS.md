# Verification of the Phase 3 design files' code claims (read-only, 21 Nov 2026)

What was checked: the claims in `out/integration/w12_phase3/` DIFFERENCE_REPORT.md (DR), BUDGET_MAPPING_REPORT.md (BM), ENTRY_LIMITS_AND_SPOT_FITS.md (EL), D3_AND_RESIDUAL_CLOCK_REPORT.md (D3), BUILD_ORDER_AND_SWITCHES.md (BO) and OWNER_DECISIONS_21NOV.md (OD). Each claim was re-grepped against the working tree at core `9a1906e` and outer `cae4c99`. Both trees are clean for the cited files.

Nothing was edited, run or committed. This file is the only one written.

Paths:
- core = `crypto_MFT_arb_platform/src/crypto_stat_arb/`
- bt = `crypto_MFT_arb_platform/src/new_backtest/`
- prof = `crypto_MFT_arb_platform/profiles/perp_perp_maker_taker_v1_18.yaml`, current sha256 `ebd077e3…`

Verdicts:
- HOLDS: unchanged at the cited line.
- MOVED: still true, at a new line or path.
- CHANGED: the code differs from the claim.
- NOT FOUND: the cited code does not exist.
- CHECKED: was UNVERIFIED in the design files; the answer is given.

v1_18 line numbers: every line after prof:89 moved down by 1, because `session_economics: true` was added at :90 in cae4c99. EL, BM and OD cite the old numbers. D3 already cites the new ones.

## Table

| # | Src | Claim (short) | Now | Verdict |
|---|---|---|---|---|
| 1 | DR X1 | `_SECTION_KEYS` lists the hedge sub-keys (ems/config.py:24) | core ems/config.py:24-25 | HOLDS |
| 2 | DR X1 | `quote` and `tactic_choice` are left out of `as_dict` while off | ems/config.py:106-109 | HOLDS |
| 3 | DR X1, OD 4 | a new hedge sub-key can be left out of `as_dict` while off | `as_dict` copies `self.hedge` whole (ems/config.py:103). A key such as `schedule: fast` written in a profile WOULD change the hash. An explicit drop is needed | CHANGED |
| 4 | DR X1 / mode | `execution.routing` is not whitelisted and not a dataclass field | ems/config.py:22-28, :36-48. No `routing` key in src or profiles | HOLDS |
| 5 | DR X2 | `profile_hashes_before.txt` records the v1_18 sha256 | out/integration/v118/profile_hashes_before.txt has 9 lines, v1_9..v1_17, and no v1_18. The v1_18 hash `ebd077e3` is in out/integration/GATES.md:43, :119 and equals the current file | CHANGED |
| 6 | DR X3 | the manifest's assumed-items mechanism: `_production_limits_approved_13nov`, `decision_status` | prof:350; `decision_status` block prof ~:60-83; manifest `release_identity.decision_status` | HOLDS |
| 7 | DR X5 | `assign_rest_hedge` raises unless there are exactly 2 distinct venues | core ems/venue_selector.py:56, raise at :60-61 | HOLDS |
| 8 | DR X5 | session.py:351 calls `set_routing` only when `len(cfg.venues) == 2` | session.py:358-359 | MOVED |
| 9 | DR X5 | OKX: the only core hit is tests/test_execution_realism.py; testnet.py has no OKX transport | No OKX in non-test core code and none in testnet.py. But core tests/platform_kit/*.py (since 12 Oct) also mention OKX | CHANGED |
| 10 | DR X5 | `split_taker`, `split_single_venue` and `split_multi_venue` already handle N venues | venue_selector.py:97, :187, :251 | HOLDS |
| 11 | DR X5 | `tests/test_venue_selector.py` pins the two-venue behaviour | crypto_MFT_arb_platform/tests/test_venue_selector.py (outer tests, not core tests) | MOVED |
| 12 | DR A1 | `latency_report` at session.py:1991 | session.py:1997 | MOVED |
| 13 | DR A1 | `measured_latency` LatencyModel(source="measured") at :534, :778, :781 | created at session.py:271; observed at :540, :784, :787 | MOVED |
| 14 | DR A1 | `StageTimer` at session.py:74 | session.py:74 | HOLDS |
| 15 | DR A1 | `order_timestamps` at session.py:1966, built per order | session.py:1972 | MOVED |
| 16 | DR A1 | order_timestamps.jsonl is written at runner.py:302; the testnet file at paper_live.py:541 and read at calibration.py:124 | core runner.py:302, paper_live.py:541, calibration.py:124 | HOLDS |
| 17 | DR A1, BO | the session-replay path writes neither order_timestamps.jsonl nor latency_report.json | No hit in bt session_replay.py or batch_backtest.py. Both files are written by `runner.write_session_artifacts` (runner.py:255, :298-302), which `run_backtest` (:700) and paper_live (import at :45) use | CHECKED |
| 18 | DR A1 | monotonic clock class ~:556 with `step_threshold_ns` | time_integrity.py: class `MonotonicSessionClock` :551, `__init__` :556 | HOLDS |
| 19 | DR A1/A5 | `ClockGate` at :365, `read_chrony` at :531, and `ClockMeasurement`, `best_probe`, `parse_chronyc_tracking`, `chrony_measurement` | time_integrity.py:365, :531, :346, :355, :463, :520 | HOLDS |
| 20 | DR A1 | `latency_measurements` ASSUMED at profile line 374 | prof:375 | MOVED |
| 21 | DR A2 | `compare_sessions` :1112, `compare_parity` :1305, `live_paper_setup` :1430 | bt session_replay.py:1125, :1350, :1443 | MOVED |
| 22 | DR A2 | `compare_runs` at calibration.py:266 | calibration.py:266 | HOLDS |
| 23 | DR A2 | no single command runs paper and writes the comparison | Still none. `batch_backtest session` is a replay command: `require_runtime(engine="session")`, batch_backtest.py:654-672 | HOLDS |
| 24 | DR A3 | `build_testnet_adapters` :1108, `verify_accounts_for_start` :1157 | testnet.py:1108, :1157 | HOLDS |
| 25 | DR A3/A4 | scripts/testnet_amend_drill.py, RESULTS_E_DRILL.md and docs/requirements_traceability.md exist | all three exist (RESULTS_E_DRILL.md in out/integration/testnet_drill/) | HOLDS |
| 26 | DR A5 | `clock_offset.max_uncertainty_ms` 5.0 and offset 5.0 (ASSUMED); "UNVERIFIED parse" at profile line 373 | prof:268; the "UNVERIFIED parse" text is at prof:374 | MOVED |
| 27 | DR A5 | no ambiguity function exists | no hit for `ambiguous` or `ambiguity` in time_integrity.py or session.py | HOLDS |
| 28 | DR B1 | stale-venue check by `max_age`, session.py ~:1960 | session.py:1965-1969 | MOVED |
| 29 | DR B1 | testnet.py `account_rules_*` | testnet.py:339, :363 | HOLDS |
| 30 | DR B2 | `set_routing` builds two all-zero `RestHedgeVenue` and keeps `chosen` | ems/layer.py:182-187 | HOLDS |
| 31 | DR B2 | `_routing_evidence` ~:584, installed in replay only | bt session_replay.py:588, installed at :340 | MOVED |
| 32 | DR B2 | `impact.py` in the core: UNVERIFIED | core simulation/impact.py (ImpactOverlay :249, DisplayedDepthImpact :157, CurveImpact :206). There is no top-level core impact.py | CHECKED |
| 33 | DR B2 | fees.py, economics.py and edge.py exist in the core | core fees.py and economics.py exist. edge.py is at core strategies/edge.py; bt edge.py is a re-export shim | MOVED |
| 34 | DR B2 | `RestHedgeVenue` fields: maker_bps … fill_probability; no latency, funding, CVaR or residual field | venue_selector.py:19-30 | HOLDS |
| 35 | DR B3 | `_Journal`, `JOURNAL_MAX` 200000, `room()` | ems/layer.py:34, :31, :44 | HOLDS |
| 36 | DR B4 | the hedge is dispatched by `_hedge_for_maker_fill` and `_hedge_try_dispatch` | oms.py:4140, :4648 | HOLDS |
| 37 | DR B4 | `IntentObserver` "only observes", session.py ~:345 | session.py:348-353 (comment at :351) | MOVED |
| 38 | DR B4 | `decide_route` is called per child order and not from the OMS hedge path | its only caller is ems/layer.py:599 (IntentObserver) | HOLDS |
| 39 | DR unwinds | an unwind keeps its own venue (`OWN_VENUE`) | ems/layer.py:199 | HOLDS |
| 40 | DR C1 | cap values at ems/config.py:14-15, :75, :95 and ems/layer.py:67 | Lines hold: :14-16 is a comment, :75 and :95 are per-value checks, layer.py:67 is a tuple. But there is NO list of allowed cap values: an unknown value is accepted silently. See answer 8 | CHANGED |
| 41 | DR C1 | v1_18: `size_aware`, `max_slip_bps` 15, `vol_k` 0, `latency_s` 0 | prof:339, :341-343 | HOLDS |
| 42 | DR C1 | the `vol_k`/`latency_s` slot at oms.py:4611 | oms.py:4611-4612 | HOLDS |
| 43 | DR C1, OD map | `hedge_cap_size_aware(...)` at oms.py:4616 | defined at ems/layer.py:92; oms.py:4616 is the call inside `_size_aware_cap` (:4602) | MOVED |
| 44 | DR C1 | the rounding direction in `hedge_cap_size_aware`: UNVERIFIED | buy rounds down (ROUND_FLOOR), sell rounds up (ROUND_CEILING): ems/layer.py:81-83, applied at :104. See answer 1 | CHECKED |
| 45 | DR C2 | `tripped_unwind_retries` budget at ems/risk.py:117 and session.py:1109 | ems/risk.py:117 HOLDS; session.py:1114-1115 | MOVED |
| 46 | DR C2 | `unwind_attempt_limit` at hedge_lifecycle.py:190 | hedge_lifecycle.py:189-190 (field :123) | HOLDS |
| 47 | DR C2 | rate_limits.py: new quotes use at most 70% of a window | the code default is 0.8 (rate_limits.py:10, :110); the 0.7 comes from prof:263 | CHANGED |
| 48 | DR C2 | `hold_new_risk_on_breach` at oms.py:3313 and execution.py:66 | oms.py:3313, execution.py:66 | HOLDS |
| 49 | DR C2 | breaker `net_exposure_s` 5.0 in circuit_breaker.py | core circuit_breaker.py:258-260; prof:206 | HOLDS |
| 50 | DR C2 | ESCALATED → UNWINDING → FAILED (hedge_lifecycle.py:11) | hedge_lifecycle.py:11 | HOLDS |
| 51 | DR C2 | `deadline_s` is whitelisted (ems/config.py:24) | ems/config.py:24 | HOLDS |
| 52 | DR C2 | `plan_flatten_on_trip` ALARM after the retry budget (ems/risk.py:117-146) | ems/risk.py:117, ALARM at :146-147 | HOLDS |
| 53 | DR C2 | `unknown_query_budget` at oms.py:3936; H16 at hedge_lifecycle.py:37 | oms.py:3936; hedge_lifecycle.py:37 | HOLDS |
| 54 | DR C2, BM 5 | `one_hedge_child: enforce` raises at ems/layer.py:370-378 and :314; `_guard` at :557 swallows it | ems/layer.py:314, :370-379, :557-560 | HOLDS |
| 55 | DR C2 | `TRANSITIONS` has no SUBMITTED → SUBMITTED | hedge_lifecycle.py:44 | HOLDS |
| 56 | DR C3 | the entry has no depth check against the hedge book: UNVERIFIED | The entry caps quote size at the tradeable hedge depth at the hedge price (strategies/arb_strategy.py:1111-1121, `depth_limited` :1175) and prices the edge at the size VWAP (:1048, :1087). It has no budget-based refusal | CHECKED |
| 57 | DR C4 | `decide_reprice`, `RepriceConfig`, `requote.py` | ems/tactics/passive.py:101, :29; bt requote.py:12, :46 | HOLDS |
| 58 | DR C4 | `min_interval_ms` 1000 ASSUMED, `max_age_s` 15 | prof:333-334 | HOLDS |
| 59 | DR C4 | `_withdraw_invalid_quotes` ~:1179 runs before `_reprice_quotes` (~:612-613), default off | session.py:1179, :612-613. The core default is off, but v1_18 sets `arb.quote_withdraw: true` (prof:132) | CHANGED |
| 60 | DR C4 | an urgent cancel bypasses `min_interval`: UNVERIFIED | partly true: answer 5 | CHECKED |
| 61 | DR C4 | which triggers `quotes_to_withdraw` covers: UNVERIFIED | answer 6 | CHECKED |
| 62 | DR C5, BO | no `hedge_schedule` function, no harness, no `causal_intervals` or `session_route_decisions` | grep of src and profiles: none; bt/hedge_schedule_study.py absent | HOLDS |
| 63 | DR D1 | `reservations.headroom_breach` (gate 1), `risk.reserve` (gate 2), "both decided before anything is written" | ems/layer.py:209, :217 | HOLDS |
| 64 | DR D2 | `set_routing` raises if rest == hedge (ems/layer.py:182) | def at :182, raise at :184-185 | MOVED |
| 65 | DR D2 | `price_cap_required` is mandatory; the hedge tactic is `IOC_CAPPED` | ems/config.py:43-44, :18 | HOLDS |
| 66 | DR D2 | `assign_rest_hedge` returns `VENUE_UNAVAILABLE` | venue_selector.py:74 | HOLDS |
| 67 | DR note | uncommitted W2b edits in core; outer has uncommitted strategy_contract.md, test_core_accounting.py, run_day.py | Core is clean (only untracked .so and .vscode). The three outer files are committed (cae4c99) | CHANGED |
| 68 | DR note | v1_18 and the CANDIDATE registry do not exist as a registry yet | core config.py:715 `PROFILE_LIFECYCLE`, :723-725 `profile_lifecycle()`; used in bt session_replay.py:30, :1494 | CHANGED |
| 69 | DR X6 | `--set` is being moved into src | done: batch_backtest.py:632-633 (`--set` needs `--case`); profiles.py:358 `apply_overrides` | CHANGED |
| 70 | DR/D3 | `W8_W9_W12_design.md` exists | out/integration/designs/W8_W9_W12_design.md | HOLDS |
| 71 | BM 1 | `_hedge_child_changed` ~:4712-4768 (IOC remainder → PARTIALLY_FILLED → `_hedge_after_reject`) | oms.py:4712-4772 (remainder at :4760-4763) | HOLDS |
| 72 | BM 1 | `_hedge_after_reject` :4788: a partial fill is always permitted | oms.py:4788-4790 | HOLDS |
| 73 | BM 1 | `hedge_retry_decision` at ems/layer.py ~:113 (docstring names the IOC remainder) | ems/layer.py:112-113 | HOLDS |
| 74 | BM 1 | `retries += 1` on entry into RETRYING (hedge_lifecycle.py:222) | hedge_lifecycle.py:221-222 | HOLDS |
| 75 | BM 1 | `_hedge_try_dispatch` at :4648 | oms.py:4648 | HOLDS |
| 76 | BM 1 | `unwind_attempts += 1` on entry into UNWINDING (:224) | hedge_lifecycle.py:223-224 | HOLDS |
| 77 | BM 1 | the `retry_limit` comment at :90 leaves out the partial remainder | hedge_lifecycle.py:90, unchanged | HOLDS |
| 78 | BM 2 | `unwind_attempt_limit = max(1, max_unwind_attempts)` at oms.py:4174 | oms.py:4174 | HOLDS |
| 79 | BM 2 | `unwind_max_attempts: 3` at profile line 291 | prof:292 | MOVED |
| 80 | BM 2 | plan counter `_unwind_attempts_allowed` at oms.py:1470, :1486, :1567 | oms.py:1470, :1486-1487, :1567-1570; incremented per unwind send at :1616 | HOLDS |
| 81 | BM 2 | `max_unwind_attempts` at config.py:823 | profile map config.py:853; core reader :329 | MOVED |
| 82 | BM 2 | chain entries into UNWINDING equal unwind sends one for one: UNVERIFIED | NO: the chain counts state entries (hedge_lifecycle.py:224), the plan counts sends (oms.py:1616) | CHECKED |
| 83 | BM 2 | the value of `FLATTEN_MAX_ATTEMPTS`: UNVERIFIED | 20 (oms.py:862) | CHECKED |
| 84 | BM 3 | `max_residual_age_ms` 5,000 at config.py:315 | config.py:314-316 | HOLDS |
| 85 | BM 3 / D3 2 | residual-clock uses: MAX_RESIDUAL_DURATION ~:1341, AGGRESSIVE ~:1564, working-unwind ~:1892, `residual_since` ~:1205 | oms.py:1341-1342, :1564, :1892, :1205-1207 | HOLDS |
| 86 | BM 3 | breaker `net_exposure_s` at profile line 205; circuit_breaker.py:258-260; dust below one lot at :245 | prof:206; circuit_breaker.py:258-260, :244-245 | MOVED |
| 87 | BM 3 | `kill_after_ms` 30,000 at config.py:337, :823 | core reader config.py:336-339; profile map :853 | MOVED |
| 88 | BM 3 | `_escalate_residual_breach` ~:2295-2312, called at ~:1924 after `not bounded` | oms.py:2295-2312, call at :1924 in `_finalize_plan_body` (:1814), `bounded` at :1904 | HOLDS |
| 89 | BM 3 | what makes `_execute_residual_unwind` return False: UNVERIFIED | oms.py:1537. False when the kill switch is on and risk reduction is disallowed (:1552), the unwind is throttled (:1707), or an unwind order is still live (:1749). Implicit None when the loop ends unbounded (:1757) | CHECKED |
| 90 | BM 3 | breach clock set ~:499 on recovery, cleared ~:1928 | oms.py:499, :1928 | HOLDS |
| 91 | BM 4 | `HedgePolicy(retry_limit=int(hf.max_retries))` at session_replay.py:269 and :1420; the core default is 0 | bt session_replay.py:272, :1465; core hedge_lifecycle.py:90 | MOVED |
| 92 | BM 4 | `max_retries` at profile line 280 | prof:281 | MOVED |
| 93 | BM 4 | `unwind_band_bps` 15.0 at profile line 283 | prof:284 | MOVED |
| 94 | BM 4 | `slack_bps_floor` 5.0 and `max_slip_bps` 15.0 | prof:340, :341 | HOLDS |
| 95 | BM 5 | `_hedge_dispatch_refusal` ~:4588 is a hedge-book usability test | oms.py:4588-4600 | HOLDS |
| 96 | BM 5 | the contract line saying `count` is stale against v1_18's `enforce` | fixed in cae4c99: docs/strategy_contract.md:292 now says `enforce` counts in the arb session | CHANGED |
| 97 | BM upd | `tripped_unwind_retries` is 10 in all 23 profiles that have a breaker | 24 yaml files, 23 with a breaker block (none in legacy_v0), all 10; core default 10 (circuit_breaker.py:74) | HOLDS |
| 98 | EL A | `net_ceiling_multiple` 1.0 at line 121 | prof:122 | MOVED |
| 99 | EL A | `max_venue_imbalance_base` 2.0 at line 122 | prof:123 | MOVED |
| 100 | EL A | `fill_headroom_base` 0.25 at line 123 | prof:124 | MOVED |
| 101 | EL A | `participation_max` 0.10 and `participation_window_s` 60 at lines 129-130 | prof:130-131 | MOVED |
| 102 | EL A | `maker.participation_cap` true at line 170 | prof:171 | MOVED |
| 103 | EL A | the `arb.max_position_base` key line: UNVERIFIED | no `max_position_base:` key in v1_18 (it is a run setting); text only at prof:352 | CHECKED |
| 104 | EL A | order rate `oms.rate_limits.order_rate` 2/s, burst 5, at line 265 | the key is `oms.session_limits.order_rate`, at prof:266 | CHANGED |
| 105 | EL A | rate-limit shares at line 260 and approved text at ~361 | prof:261-264; text at prof:362 | MOVED |
| 106 | EL A | one open quote per venue ~357: UNVERIFIED | `open_quotes: "1 per venue"` at prof:356 | CHECKED |
| 107 | EL A | dust 50 USDT at :287, 300 s at :290, `dust_bound_rule` aggregate | prof:288, :290, :291 | MOVED |
| 108 | EL A | `_new_risk_hold` holds: restart reconciliation, residual breach, unknown hedge, unwind alarm | oms.py:3302-3340 | HOLDS |
| 109 | EL D | FillModelV2 is read by the old loop (`fill_model_v1_path`), not by session_replay | bt backtester.py:155, :664; session_replay.py imports only `EmpiricalFillModel` (:50) | HOLDS |
| 110 | EL D | the spot-fit files exist (superseded v2 jsons, E_STATUS.json, HANDOFF_integration.md, step3_fill_model.json, TOLERANCES.md) | all 6 paths exist | HOLDS |
| 111 | D3 1 | maker block prof:156-183; cohort note :181-183; `cancel_model` :163; per-day fit :159-162; fallback 25.0 | prof:156, :181, :163, :159-162 (current numbering) | HOLDS |
| 112 | D3 1 | depth_aware rule at fill_engine.py ~:283-296 | core simulation/fill_engine.py:283-296 (bt fill_engine.py is a shim) | MOVED |
| 113 | D3 1 | contract line 124 (depth_aware) | docs/strategy_contract.md:124 | HOLDS |
| 114 | D3 1 | profiles.py ~:123 note "pending calibration (WP4)" | bt profiles.py:123 | HOLDS |
| 115 | D3 1 | the manifest records only the `PER_DAY_FILE_FROM_STRICTLY_EARLIER_DAYS` label | a1_v118/session_manifest.json `manifest.release_identity.decision_status.unknown_queue_fit` | HOLDS |
| 116 | D3 2 | `raw_config_from_profile` ~:788; `oms.residual` dict ~:852 hard-codes 5_000, 30_000, True; the profile supplies only `maker_ack_deadline` and `rate_limits` | config.py:788, :851-854 | HOLDS |
| 117 | D3 2 | the v1_18 `oms:` block holds rate_limits, session_limits, maker_ack_deadline, account_fee_check | prof:261, :265, :275, :276 | HOLDS |
| 118 | D3 2 | the core reader accepts `oms.residual.max_residual_age_ms` (config.py ~:314-316; config_schema.py ~:115) | config.py:314-316; config_schema.py:115 | HOLDS |
| 119 | D3 2 | OMS fallback of 5e9 ns at ~:293 | oms.py:293 | HOLDS |
| 120 | D3 2 | `_assess_legging_risk` ~:1341; unwind events at ~:1877, ~:1897, ~:1920 | oms.py:1325/:1342; :1877, :1897, :1920 | HOLDS |
| 121 | D3 2 | `_hedge_open_chain` ~:4174; `residual_age_breached` ~:158-160; timers ~:4832-4834 | oms.py:4168/:4174; hedge_lifecycle.py:158-160; oms.py:4832-4834; ESCALATED at :4860-4864 | HOLDS |
| 122 | D3 2 | reported at ~:1131 and in the policy report ~:3929 | oms.py:1131, :3929 | HOLDS |
| 123 | D3 2 | `execution.py` ~:57-75 holds the field and its check | execution.py:53-82 (`ResidualPolicy`) | HOLDS |
| 124 | D3 2 | whether the `oms:` block is key-validated: UNVERIFIED | Only the `oms.session_limits` sub-keys are refused if unknown (config.py:516). No other check was found, and `oms.residual` is not read from a profile today | CHECKED |
| 125 | D3 2 | all 23 profiles: residual 5.0 s; `net_exposure_s` 5.0 in 22 of them | 24 yaml files, 23 with a breaker block, all 5.0. The 24th file (case profile) was already there at 1a21a8f, so the new commits did not cause this. It contradicts BM's "23 profiles that have one" | CHANGED |
| 126 | OD 1 | `ems/config.py` cap validation and the `ems/layer.py:67` list gain `dynamic` | There is no cap validation list in ems/config.py and no cap check in bt profiles.py. layer.py has TWO tuples, :67 (`hedge_slack_bps`) and :307 (retarget check), both (touch_slack, size_aware) | CHANGED |
| 127 | OD 3 | which list `write_run_record` hashes: UNVERIFIED | bt session_replay.py:1057, :1068: every file in the run dir except the run record, so a new `session_route_decisions.jsonl` would be hashed automatically | CHECKED |
| 128 | OD 4 | whitelist `schedule` in `_SECTION_KEYS["hedge"]` and leave it out of `as_dict` while `fast` | The whitelist step is right. Leaving it out of `as_dict` needs new code (see row 3) | CHANGED |
| 129 | OD 6 | batch_backtest.py (last commit d35878d) has no session command | the session command exists since cae4c99: `build_session_arg_parser` :623, `session_main` :654, `main` dispatch :730 | CHANGED |
| 130 | OD map | hedge `max_children` ← `max_retries` at line 280, section UNVERIFIED | under `hedge_faults:` (prof:277), line prof:281 | CHECKED |
| 131 | OD map | hedge chain retry limit at oms.py:4789 | oms.py:4791 (`hedge_retry_decision` in `_hedge_after_reject`) | MOVED |
| 132 | OD map | `oms.py:3313`, `circuit_breaker.py:258`; `net_exposure_s` at line 205 | oms.py:3313; circuit_breaker.py:258; prof:206 | MOVED |
| 133 | OD map | the `hedge_faults.unwind_band_bps` path: UNVERIFIED | answer 2 | CHECKED |
| 134 | OD map | `unwind_max_attempts` at :291; `tripped_unwind_retries` at :209; hedge_lifecycle.py:190; ems/risk.py:117 | prof:292, :210; hedge_lifecycle.py:190; ems/risk.py:117 | MOVED |
| 135 | OD map | kill after 30 s: profile ~356, oms line UNVERIFIED | prof:357; oms.py:2295-2312 | CHECKED |
| 136 | OD add 2 | `FLATTEN_MAX_ATTEMPTS` = 20 | oms.py:862 | HOLDS |
| 137 | OD add 2/4 | the one_hedge_child profile comment and contract text are drafted but NOT applied | applied in cae4c99: prof:320 comment, docs/strategy_contract.md:292 | CHANGED |
| 138 | OD add 3 | `max_residual_age_ms` is not a profile key (proposal not built) | config.py:852 still hard-coded | HOLDS |
| 139 | OD add 1 | `retry_limit` is 2 today and `unwind_attempt_limit` is 3 today | prof:281 `max_retries: 2`; prof:292 `unwind_max_attempts: 3` | HOLDS |
| 140 | BO step 3 | the existing CLI entry for A2: UNVERIFIED which | `python -m new_backtest.batch_backtest session` (batch_backtest.py:727-730 → `session_main` :654) is a replay command. There is no paper subcommand | CHECKED |
| 141 | BO step 7 | the `_routing_evidence` provider is replay-only | bt session_replay.py:340, :588 | HOLDS |
| 142 | BO | `profile_lifecycle` in bt session_replay.py is uncommitted; V118_RESULTS.md exists | committed in cae4c99 (session_replay.py:30, :1494); out/integration/v118/V118_RESULTS.md exists | CHANGED |
| 143 | BO G2 | `compare_baselines.py hashes` | crypto_MFT_arb_platform/scripts/compare_baselines.py:342 | HOLDS |

Counts: HOLDS 76, MOVED 33, CHANGED 17, NOT FOUND 0, CHECKED 17 (143 rows).

## Answers to the 10 points

1. **`hedge_cap_size_aware` rounding.** The function is defined at core ems/layer.py:92 (oms.py:4616 is only the call, in `_size_aware_cap`). It moves the deepest reached level by slack + vol_bps (:99), clamps to the absolute limit max(max_slip, slack) from the touch (:100-103), then calls `limit_on_grid` (:104). `limit_on_grid` (:81-83) rounds a buy DOWN (ROUND_FLOOR) and a sell UP (ROUND_CEILING). So yes: buy rounds down, sell rounds up, never loosened. The touch_slack rule (`hedge_cap_on_grid` :86-89) and the unwind limit (oms.py:1408-1411) use the same rule.

2. **`unwind_band_bps` and `unwind_max_attempts` in the session path.**
   - Band: bt session_replay.py:192 calls `raw_config_from_profile`, which maps `hedge_faults.unwind_band_bps` (default 15.0) to `oms.residual.unwind_price_slippage_bps` (config.py:852). The core reader turns that into `ResidualPolicy.unwind_price_slippage_bps` (config.py:323-325).
   - That one value has three consumers: the OMS unwind limit price (oms.py:1408), the breaker flatten band (session.py:1114) and the risk-gate band (session.py:1608). One key therefore moves several things.
   - A second, separate band key exists: `execution.unwind.band_bps` (ems/config.py:27, read by ems/tactics/market_banded.py:16). v1_18 does not set it (prof:344-345).
   - The core `HedgeFaults.unwind_band_bps` dataclass default is 0.0 (simulation/hedge_faults.py:172), while the config mapping falls back to 15.0.
   - Attempts: `hedge_faults.unwind_max_attempts` maps to `oms.residual.max_unwind_attempts` (config.py:853), then to `ResidualPolicy.max_unwind_attempts` (config.py:329). That one value feeds BOTH the chain `unwind_attempt_limit = max(1, …)` (oms.py:4174, counting entries into UNWINDING, hedge_lifecycle.py:224) AND the plan counter `plan.unwind_attempts` via `_unwind_attempts_allowed` (oms.py:1470-1477, incremented per unwind send at :1616, alarm at :1479-1487). Flatten plans use max(it, `FLATTEN_MAX_ATTEMPTS` = 20).

3. **`kill_after_ms`.**
   - It is enforced in `_escalate_residual_breach` (oms.py:2295-2312): kill switch, cancel of all non-risk-reducing orders, ledger `RESIDUAL_BREACH_KILL_ESCALATION`.
   - It is called only from `_finalize_plan_body` (oms.py:1924), when `_execute_residual_unwind` returned not bounded (:1904).
   - The clock starts at the first such call (`_residual_breach_since.setdefault`, :2296), or at recovery for plans in HEDGE_UNWIND (:499). It is cleared when the plan is bounded (:1928).
   - The value comes from config.py:852-853 (hard-coded 30_000), read at :336-339.

4. **`max_retries` → `retry_limit`.**
   - bt session_replay.py:272 (replay) and :1465 (`live_paper_setup`) build `HedgePolicy(retry_limit=int(hedge_faults.max_retries))`. That policy reaches `TradingSession` (session.py:180, :326) and the OMS, and then each chain (oms.py:4173).
   - The core alone never maps it: `TradingSession(hedge_policy=None)` gives `HedgePolicy()` with `retry_limit` 0 (oms.py:313, hedge_lifecycle.py:90). A core-only run that does not go through these bt helpers has retries off.
   - It counts sends AFTER the first. `retries += 1` happens only on a move into RETRYING (hedge_lifecycle.py:221-222), the first child goes from HEDGE_PENDING, and `retries < retry_limit` is the gate (ems/layer.py:116). With 2 that is at most 3 sends per chain.

5. **Urgent cancel vs `min_interval`.** Only partly. In `decide_reprice` a quote with no target (edge gone) is cancelled with no interval check (passive.py:113-114, "no interval delays a cancel"). But it is still held while a request is pending (:110-111). The `max_age`, adverse-move and favourable-move paths are all held by `min_interval` (:115-129). The quote-validity withdrawal (session.py:612, `_withdraw_invalid_quotes` :1179) and the dust and kill-switch cancels (oms.py:4374, :4436, :2305) never go through `decide_reprice`, so no interval applies to them. There is no general "urgent" bypass flag.

6. **`quotes_to_withdraw` triggers today** (strategies/arb_strategy.py:1564-1589): two triggers only.
   - (a) The funding window is "blocked": every resting primary quote is withdrawn, even with `quote_withdraw` off (:1568-1571).
   - (b) With `arb.quote_withdraw` on (v1_18 prof:132: true): `edge_below_threshold`, where the net edge is recomputed at the current hedge-size VWAP and is below the threshold minus the hysteresis (:1586-1588 → `quote_validity` :579-606).
   - Unmeasurable cases never withdraw: `no_hedge_price`, `stale_hedge_touch`, `hedge_depth_unknown` (:592-598, :601-602).
   - No adverse-selection, hedge-availability, fill or risk trigger exists there.

7. **impact.py.** There is no top-level `crypto_stat_arb/impact.py`. It is at core `simulation/impact.py` (ImpactConfig :22, DisplayedDepthImpact :157, CurveImpact :206, ImpactOverlay :249).

8. **ems/config.py and ems/layer.py.**
   - `_SECTION_KEYS["hedge"]` (ems/config.py:24-25) = tactic, cap, cap_buffer_bps, deadline_s, attempts, urgency_phi, flicker_model, slack_bps_floor, cap_basis, max_slip_bps, vol_k, latency_s, policy, price_model, flicker_set, v0_bps, max_attempts_cap, min_p_at_cap, policy_venues.
   - There is NO list of cap values in ems/config.py. Line :14-16 is a comment naming touch_slack, conditional_edge_breakeven and breakeven_plus_buffer. Only `size_aware` (:75-81) and `breakeven_plus_buffer` (:95-100) get value-specific checks, so an unknown value such as `dynamic` loads silently.
   - `as_dict` (:102-110) copies primary, hedge, maker_maker and unwind whole. It leaves out only `quote` while empty (:106-107) and `tactic_choice` while "off" (:108-109). Any hedge sub-key written in a profile is in the hash.
   - ems/layer.py holds two cap tuples, both ("touch_slack", "size_aware"): :67 (`hedge_slack_bps`) and :307 (the retarget check). Neither is a validation list.

9. **Profile YAML count.** 24 `*.yaml` files in profiles/ (plus 2 `*.freeze.json`). 23 have a `breaker:` block (all except legacy_v0). The design files' "23" (and D3's "22 with breaker") is one short. The case profile `v1_18_case_exit_triggers.yaml` was added with v1_18 in 1a21a8f, so the new commits did not cause this.

10. **The session command.** Confirmed in bt batch_backtest.py:
    - `build_session_arg_parser()` :623 (`--set` :632, `--case` :633)
    - `session_main(argv)` :654 (`apply_overrides`, `load_profile`, `require_runtime(engine="session")` :663-672)
    - `main()` :727, which dispatches `argv[:1] == ["session"]` at :730.
    - out/integration/day1/run_day.py is now a wrapper over `batch_backtest.main` (:7, :17).

## Statements now stale because of 9a1906e / cae4c99

1. D3 "Decision records" and OD addendum 3 item 4: "the single-candidate order has NOT reported: PART 2 is uncommitted". PART 2 is committed, with out/integration/single_candidate/PART1_REPORT.md and PART2_REPORT.md.
2. D3 decision records and OD item 6: "`batch_backtest.py` … last commit d35878d … no session command", and "C5 harness cannot start yet / stop rule applies". The command exists (answer 10), so this blocker is gone. Its gates are reported in PART2_REPORT.md; whether they satisfy the owner is the owner's call.
3. OD "What stays blocked": "C5 harness: blocked on the batch_backtest session command". The command now exists. The harness file still needs the owner's go.
4. DR working-tree note: "the core tree has uncommitted W2b edits … outer tree has uncommitted edits (strategy_contract.md, test_core_accounting.py, run_day.py)". Both are clean for these.
5. DR working-tree note: "v1_18 and the CANDIDATE registry do not exist yet as a registry". `PROFILE_LIFECYCLE` is at core config.py:715.
6. DR X6: "The `--set` option is being moved into src". Done (batch_backtest.py:632-633).
7. BO status paragraph: "uncommitted candidate-registry code (`profile_lifecycle` in session_replay.py)", "cannot tell whether that order has reported", and "Start only after the single-candidate order has reported". It is committed and has reported. The owner's go is still needed.
8. BO "Dependencies": "The single-candidate order adds the registry, `--set`, and economics in the session replay … so wait for it". All three have landed (`session_economics`: bt backtester.py:164, session_replay.py:1227; prof:90 true).
9. BO step 3: "CLI entry that already exists (UNVERIFIED which)". It is `batch_backtest session`, for replay only.
10. BM section 5 and OD addendum 1 "Consequences": "The contract line that says `count` today is stale". It is fixed (contract :292).
11. OD addendum 2 item 2(b) and addendum 4 item 1: "correct the profile comment and the contract now (drafted, NOT applied)". Both are applied (prof:320, contract :292).
12. DR X2: the v1_18 sha256 "recorded" in `profile_hashes_before.txt`. It never was. The v1_18 hash is now pinned as READY TO PIN `ebd077e3…` in GATES.md:43, :119. Any switch turned ON in v1_18 changes that hash.
13. Every v1_18 line number after prof:89 cited in EL, BM and OD (121-123, 129-130, 170, 205, 209, 260, 265, 280, 283, 287, 291, 339-340, ~351, ~356, ~357, ~361, 373, 374) is now +1, because `session_economics` was added at prof:90.
14. Core line numbers moved by the new commits:
    - config.py after ~:715 is +30 (`PROFILE_LIFECYCLE`): 823 → 853, and kill_after_ms "823" → 853.
    - session.py after ~:200 is +6 (VENUE_TESTNET refusal): 1109 → 1115, 1960 → 1965, 1966 → 1972, 1991 → 1997, 351 → 358, 345 → 348.
    - bt session_replay.py moved by the PART 2 code: 269 → 272, 1112 → 1125, 1305 → 1350, 1420 → 1465, 1430 → 1443, 584 → 588.
15. Profile counts. "23 profiles" (BM update, D3 section 2, OD addendum 3 item 2) and "22 with breaker" (D3) are inaccurate: 24 / 23. This predates the new commits (it was already true at 1a21a8f).
