# v1_18: one candidate profile with every built, relevant capability on (owner order 20 Nov)

**EXPLORATORY, mechanics only. No P&L headline.**
- Settings: 1 SOL clip, singapore latency (ASSUMED, pre-migration), hedge minimum 5 USDT, regime boundaries and the S0 audit as in the 17 Nov rehearsal.
- The 29 Oct 2026 capture is REJECTED quality and used under its waiver. The fills are simulated.

**Limits of this evidence:**
- **No live-data session on this Mac.** A live-data session here cannot quote under v1_18: the clock gate needs chrony (source `chrony`, uncertainty and offset limits 5 ms each, ASSUMED) and has no fallback. This Mac's `chronyc` does not work.
- **Runs that need the production host:**
  - paper parity on v1_18;
  - every testnet drill;
  - `ollog hostmeasure`;
  - any check of the clock gate, the monotonic session clock, arrival stamps, the account tier check, `verify_account`, incident capture and the real-order amend audit.
- **Small counts on 29 Oct:**
  - The funding trigger and the funding term cannot act: the capture has no derivative frames, so there is no next-funding time (2,099,136 evaluations counted `funding_window_not_evaluable`).
  - Feed-health blocking leaves few quotes.
- **Funding in run C:** no funding settlement falls inside the 8 Nov recording, and none is injected.

Profile: `crypto_MFT_arb_platform/profiles/perp_perp_maker_taker_v1_18.yaml`.
- sha256 `c99a7962a8b3ad2376bf0baeb8791348d243ac64f7fcf7e8ccee285c81c28d7e`.
- NOT FROZEN. **READY TO PIN**, with reasons at the end.
- It meets every row of `check_real_order_profile` (the result is an empty list), and `require_safe_profile` passes.
- Case profile: `perp_perp_maker_taker_v1_18_case_exit_triggers.yaml`, sha256 `c7efe34782261770bcad796ec70e22bc598d980a8cf726c124dafa45fbe4620b`. It is a CASE: not a candidate and not for real orders. Its two decision flags are false.

## Step 0 corrections (reported in chat; owner and coordinator answered)

- **Depth quality** (`venue_state.depth_quality`) is a REPLAY setting.
  - Only the backtester's `apply_profile` reads it, set by `run_day.py --depth-quality`; the core session and `paper_live` never read it.
  - It is NOT set in v1_18, and no run here used `--depth-quality`. G4 stays manifest-only.
- **Envelope filters:** there is no session control. `contract_master.perp_envelope_filters` only feeds the F02 envelope report, so this row is NEEDS CODE (below). The stressed-headroom key (`oms.session_limits.margin_warning.stressed_move_bps` 190, ASSUMED) is separate, and it is ON.
- **Item 7:** authorised by the owner ("yes go ahead", relayed by the coordinator) while batch 1 was running.
  - Batch 1's v1_18 run had both flags false. It is kept as `case7_flags_false`, the both-false side.
  - A was then run twice on the final file, which has both flags true.
- **Amend journal audit:** no key. It runs at the end of every real-order session (`paper_live.py`, `real_order_audit`), and in a replay as `session_s0_audit.json` with `--s0-audit` (every run here).

## Item 1. Pair close and its reservation: DONE

- `arb.close_pairs: reduce_only_quote` and `arb.close_reservation: true` are set together.
- There is no loader rule. A test on the file pins both: `tests/test_core_accounting.py::V118CandidatePairClose::test_v1_18_has_pair_close_and_the_reservation_on_together`.
- **Pair close WITHOUT the reservation keeps the older sizing rule** (|position| less resting closing quotes), which counts a pending amend twice. That is why the two keys go together.

## Item 2. Exit rules: DONE (case run D)

- v1_18 has `close_triggers: [edge]` only, and `close_unfilled_after_s: 60` (ASSUMED, report only). There is no aggressive exit.
- The CASE profile adds `time_stop` and `funding`, with `max_pair_hold_s` 3600 and `funding_close_lead_s` 300, both ASSUMED.

Run D, 29 Oct, closes by trigger and the edge at each close:

| Trigger | Closing signals | Net edge at the signal, bps (min / median / max) | Closing quotes filled | Edge at the filled closes, bps |
|---|---|---|---|---|
| edge | 18 | 1.007 / 1.06 / 1.09 | 7 maker fills | +1.0 to +1.1 (the entry threshold) |
| time_stop | 2,510 | −11.41 / −7.06 / −3.17 | 13 maker fills (9 orders) | −8.04, −7.02, −5.99, −7.03 ×4, −5.99, −7.04 ×2, −5.25 ×2, −6.67 |
| funding | 0 | – | – | cannot act on 29 Oct (no derivative frames) |

**Finding (D): time_stop and quote withdrawal work against each other.** This is a report only; nothing is fixed.
- A time_stop closing quote rests at the maker touch whatever the edge. Quote withdrawal (`arb.quote_withdraw`, ON) then cancels it as `edge_below_threshold`, and after `requote_delay_after_withdraw_s` (1 s) the trigger places it again.
- From 22:19:03 to 00:00:00 UTC (6,057 s), 2,468 closing quotes were placed and withdrawn this way. Another 32 were rejected as `postonly_would_take_liquidity`, and 9 filled.
- The order-rate limit (2/s, burst 5) was never hit (`quotes_skipped_rate_limit` 0; at most 3 time_stop signals in one second).
- Everything else was clean:
  - close reservations: 2,528 made, 2,528 released, 0 open;
  - `CLOSE_PAIR_BEYOND_FLAT` 0;
  - flat net at the end (Bybit +1.90, Binance −1.90 SOL);
  - layer reservations: 2,642 made, 2,642 released, 0 leaked.
- **What it means for your decision:** a non-edge trigger is either exempt from the withdrawal rule, or it churns. The smallest change would be for quote withdrawal to skip a closing plan whose `close_trigger` is not `edge`. This is NOT built: the order allows no core change.

## Item 3. Already on in v1_17, confirmed in v1_18: DONE

| Capability | Key | Value |
|---|---|---|
| Aggregate dust rule | `hedge_faults.dust_bound_rule` | `aggregate` (bounds `dust_max_notional_usdt` 50, `dust_max_age_s` 300, ASSUMED, unchanged) |
| Late fills after a close | `hedge_faults.late_fill_after_close` | `reopen` |
| Account tier check | `oms.session_limits.account_tier_check` | `true` |
| Clock source, offset and uncertainty limits apart | `oms.session_limits.clock_offset` | `source: chrony`, `max_uncertainty_ms: 5.0`, `max_offset_ms: 5.0` (ASSUMED), `max_age_s: 900` |
| Monotonic session clock | `oms.session_limits.clock_offset.monotonic_clock` | `{step_threshold_ms: 50.0}` (ASSUMED) |
| Arrival stamps | `oms.session_limits.feed_arrival_stamp` | `true` |
| Feed-health actions (16 Nov) | `feed_health.actions` | `block_new_quotes_on: DEGRADED`, `withdraw_quotes_on: DEGRADED`, `withdraw_quotes_scope: hedge_venue`, `unsafe: cancel_quotes_and_pause`, `own_lag: no_new_quotes` |
| Session limits | `oms.session_limits` | `order_rate {per_s 2.0, burst 5}`, `daily_loss_stop_usdt_per_sol_of_clip -5.0`, `margin_warning.free_margin_multiple 10.0`, `missing_marks_kill_s 60.0`, `tier_table read_at_start`, `verify_account {enabled, cross, leverage 10}` |
| Stressed headroom | `oms.session_limits.margin_warning.stressed_move_bps` | `190.0` (ASSUMED) |
| Envelope filters | none | NEEDS CODE (see below) |
| PostOnly amend to a crossing price | `maker.postonly_amend_cross` | `cancel_order` |
| Dust carry | `hedge_faults.dust_carry` | `next_hedge` |
| Quote withdrawal | `arb.quote_withdraw` | `true` (hysteresis 1.5 bps, requote delay 1 s) |
| S0 repricing | `execution.primary.reprice.enabled` | `true` |
| Participation limit | `arb.participation_max` / `participation_window_s` | `0.10` / `60` |
| Breaker | `breaker` block | `consecutive_failures 3`, `failure_rate 0.05 over 20`, `net_exposure_s 5`, `unknown_order_s 2`, `heartbeat_timeout_s 10` |
| Amend journal audit at the end of a real-order session | none (always on) | `paper_live.py` → `session_audit.real_order_audit` |
| RPI exclusion listed in the run record | `maker.exclude_rpi_trades` | absent = `false`; every run record lists `resolved_switches: {"maker.exclude_rpi_trades": false}` (checked in a1, a2, case7) |

## Item 4. Observation: DONE, with one NEEDS CODE

- `dislocation.enabled: true`: notify only. `fail_closed` and `reference` are off.
- `cost_records.estimate_at_decision: true`: every signal row carries `estimate`.
- `incident_capture.enabled: true`: live sessions only, since the replay builds the configuration and captures nothing.
- **Captured-depth counter:** `MakerConfig.captured_depth_action` defaults to `flag`, and no profile sets it. Confirmed, no change.
- **Depth-quality evidence:** a replay setting (`run_day.py --depth-quality`), not set, and not used by runs A to D.
- **Every-quote records: NEEDS CODE.** Checked on a1_v118:
  - `session_signals.jsonl` (70 rows) has no order id and no end state.
  - `session_decision_events.jsonl` (75 rows) has an order id on withdrawals only, with no end state.
  - `maker_observations.jsonl` has an order id and the kinds `maker_place`, `maker_fill` and `hedge_arrival`, but no end state.
  - The end state of every quote IS on record in `session_orders.jsonl`: `state`, `cancel_reason`, `lifetime_expired` and `terminal_ts_ns` per `order_id`, joinable to `maker_observations` by `order_id`.
  - Smallest change: write one `maker_end` row per quote into `maker_observations.jsonl` (`order_id`, `state`, `cancel_reason`, `lifetime_expired`, `terminal_ts_ns`), from the same OMS terminal report that fills `session_orders.jsonl`.

## Item 5. Economics on the current profile: exchange marks DONE; the rest NEEDS CODE

- **Exchange marks from derivative frames:** on, with no key; they are used whenever the input has frames. Shown in run C.
- **Funding settlement, `funding_report.json`, `economic_reconciliation.json` and the economics gate in the session replay: NEEDS CODE.** The code exists and is not called on this path:
  - the older backtester runtime already writes both files and runs `economics_gate` (`new_backtest/backtester.py` `_core_ledger_close`);
  - the live runner has `crypto_stat_arb.runner.write_economic_artifacts`.
- Smallest change: at the end of a session replay, call `runner.write_economic_artifacts(session, closing_marks, account_state, out)`, then `economics_gate.economics_gate(out)`. The closing marks are the last exchange marks or the replay's common-timestamp mids; the starting balances are `margin.venues.*.initial_capital`. Behind a switch, default off.

## Item 6. Cross-venue eligibility on corrected exchange time: NEEDS CODE

What exists:
- the strategy's cross-venue skew gate (`arb.max_cross_venue_skew_s` 0.2, on the books' last update times);
- the time-integrity skew counters;
- the replay's `FixedOffsetAligner` (a measured host offset, 0 ASSUMED);
- the F03 clock gate's host-offset correction.

No rule judges eligibility on offset-corrected exchange time: `alignment.CrossVenueEligibilityPolicy` uses receive-time book age, and Phase 2 (F03 e) found that needs no change on the session clock anchored to the monotonic clock.

Smallest change: an opt-in corrected-age check in `CrossVenueEligibilityPolicy.evaluate`. A book is ineligible when (session clock − measured offset − its last exchange timestamp) is above `max_age_ns`, using `ClockGate.correction_of`. Default off; acts only with a valid chrony measurement.

## Item 7. Decision flags: DONE

- `decision_status.testnet_amend_drill_passed: true` and `case2i_passed: true`, in v1_18 only. v1_9 to v1_17 and the CASE profile keep them false.
- Evidence: the v1_15 drill, the five fake-venue fault tests, the dense 2i case, and N1 and N2 not on the arb path.
- **The flags certify only the v1_15 simulator rule (`postonly_amend_cross cancel_order`), the perp testnet adapters at core b00d80e, and this profile line.**
- Real-order sessions are still not started: Binance testnet leverage must be set to 10 first, and no key use or real order is authorised by this.
- **Replay equivalence, 29 Oct:** v1_18 with both flags false (`case7_flags_false`) equals v1_18 with both true (`a1_v118`), file by file: **equal, 18 of 18 compared files.** The run record is skipped; the manifest is compared without its `run` and `release_identity` sections, which carry the profile hash and the flags.

## OFF in v1_18, each with its reason

| Capability | State | Reason |
|---|---|---|
| Level 3 ImpactOverlay price shift | no `impact` block | OFF BY DECISION. `own_impact: overlay` (the shadow book of our own taker consumption) is as in v1_17 |
| `arb.block_on_toxic` | `false` | did not pass the 10 Nov holdout |
| Dislocation `fail_closed`, `reference` | `false` | no false-alarm rate yet |
| Fill-range rule, gap-aware tactic choice | no profile key (`TacticChoiceConfig` defaults false) | ASSUMED thresholds; the arb hedge does not use them |
| Dynamic or split routing | no `split` block; `layer_route_mode` has no profile key (count) | not connected to live decisions |
| Captured-depth refusal mode | `flag` (default) | flag first, refuse later |

## Runs

**Run A: DONE.**
- The full 29 Oct day on v1_18, twice in separate processes (`a1_v118`, `a2_v118`).
- **Equal, 18 of 18 compared files.** The run record (wall time, PIDs) is skipped; the manifest is compared without `run` (wall time) and `release_identity`.

**Run B: DONE.** v1_18 against v1_17 on the same day. This is an on/off table, not an identity gate.

| | v1_17 (`b_v117`) | v1_18 (`a1_v118`) |
|---|---|---|
| Signals (opening / closing) | 39 (39 / 0) | 70 (52 / 18) |
| Quotes placed (post-only orders) | 39 | 73 |
| Quote end states | 33 cancelled, 2 expired, 2 rejected, 2 filled | 59 cancelled, 2 expired, 6 rejected, 6 filled |
| Withdrawals by reason | edge 31, feed-health DEGRADED Binance 2 | edge 53, feed-health DEGRADED Binance 4 |
| Amends (requested / confirmed / rejected / timed out) | 0 / 0 / 0 / 0 | 3 / 2 / 1 / 0 |
| Fills (maker / hedge / unwind) | 2 / 2 / 0 | 19 / 18 / 0 |
| Hedges submitted | 2 | 18 |
| Unwinds | 0 | 0 |
| Closes by trigger | – | edge 18 |
| Close reservations (made / released / open at end) | 0 / 0 / 0 | 18 / 18 / 0 |
| `CLOSE_PAIR_BEYOND_FLAT` | 0 | **0** |
| `CLOSE_UNFILLED` | 0 | 0 |
| Dust events | none | `HEDGE_DUST_INCLUDED` 1, `HEDGE_DUST_CARRIED` 2, `HEDGE_DUST_ALARM` 1, `DUST_AGE_REACHED` 1 |
| Blocks by reason | signals blocked by margin price 53; breaker 0; rate limit 0; risk gate 0; kill switch no | the same (53 / 0 / 0 / 0 / no) |
| End position per venue (SOL) | Bybit +2.0, Binance −2.0 | Bybit +2.0, Binance −1.99 |
| Unhedged residual at the end | 0 (FLAT_NET) | 0.01 SOL, the carried dust: one Binance lot is unsendable below the 5 USDT minimum (`NON_ZERO_RESIDUAL_AT_END_OF_DAY`, 0 breaches) |
| Layer reservations (made / released / leaked) | 39 / 39 / 0 | 70 / 70 / 0 |

The v1_18 counts equal those of Phase 2's pair-close run on v1_17 (`out/integration/phase2/f06_close_on_v117b`), with the same overrides.

**Run C: DONE.** The 8 Nov live-paper recording (`out/integration/paper_live/run2/d7d-run2`) on v1_18. Output: `out/integration/v118/c_recording_v118/`.
- **Read-only:**
  - All 35 data files of the 5 parts match their `live_part_manifest.json`, with 0 mismatches. The manifest hashes the uncompressed `.jsonl`, so each `.jsonl.gz` was hashed through gzip.
  - The recording directory's listing (82 files, size and mtime) was identical before and after.
- **Marks:** `exchange_mark` ticks **32,064** (both venues) against `MARK_FROM_MID` ticks **3**: the book-mid fallback supplied 3 marks in the whole recording.
- **Funding term:**
  - `funding_window_not_evaluable` 24 and `funding_term_unavailable` 24, of 151,214 evaluations; the term and the window were evaluable in all others.
  - Next funding seen on both venues: 2026-11-09 00:00 UTC.
- **Predicted funding** (funding report, status `PREDICTED (not booked)`, 32,064 predictions observed): Bybit rate +0.00007502 at mark 87.000; Binance −0.00003169 at mark 87.0289. Predicted amounts are 0 because the position is 0.
- **No funding settlement falls inside the recording** (closed 23:10 UTC on 8 Nov); none was injected.
- Strategy: 1 signal, 1 quote, 0 fills.

**Run D: DONE.** See item 2.

## E. Every capability

| Capability | State |
|---|---|
| Pair close + reservation | ON AND SHOWN IN A (18 closes, 18 reservations made and released, 0 beyond flat) |
| Exit rule edge | ON AND SHOWN IN A |
| `close_unfilled_after_s` 60 | ON BUT INACTIVE (no closing quote rested 60 s on 29 Oct; `CLOSE_UNFILLED` 0) |
| time_stop / funding triggers | OFF BY DECISION (wait for the owner; time_stop shown in the CASE run D, with the churn finding) |
| Aggregate dust rule | ON AND SHOWN IN A (`DUST_AGE_REACHED` 1, 0 signals blocked) |
| Late fills after a close | ON BUT INACTIVE (no late fill on 29 Oct) |
| Account tier check, `tier_table`, `verify_account` | ON BUT INACTIVE (real-order start-up only) |
| Clock gate (chrony, offset and uncertainty apart) | ON BUT INACTIVE in a replay (not evaluable, counted, blocks nothing); a live-data session needs a host with chrony |
| Monotonic session clock | ON BUT INACTIVE (live sessions only) |
| Arrival stamps | ON BUT INACTIVE (live sessions only) |
| Feed-health actions | ON AND SHOWN IN A (4 withdrawals for Binance DEGRADED) |
| Session limits (order rate, daily loss, margin warning, missing marks) | ON AND SHOWN IN A (margin price pause blocked 53 signals; no limit tripped) |
| Stressed headroom (190 bps) | ON AND SHOWN IN A (in `session_limits_and_stops.json`; nothing blocked) |
| Envelope filters | NEEDS CODE (startup check against the envelope table) |
| `postonly_amend_cross cancel_order` | ON BUT INACTIVE (`amends_ended_by_crossing` 0 on 29 Oct) |
| Dust carry | ON AND SHOWN IN A (`HEDGE_DUST_CARRIED` 2) |
| Quote withdrawal | ON AND SHOWN IN A (57 withdrawals); ON AND SHOWN IN C |
| S0 repricing | ON AND SHOWN IN A (3 amends: 2 confirmed, 1 rejected) |
| Participation limit | ON AND SHOWN IN A (40 refusals, 41 size caps); ON AND SHOWN IN C (5 / 5) |
| Breaker | ON BUT INACTIVE (no trip) |
| Amend journal audit at the end of a real-order session | ON BUT INACTIVE (real-order sessions only); its replay form is shown in A (`session_s0_audit.json`: 0 booked twice, 0 overfill, 0 two live orders) |
| RPI exclusion listed in the run record | ON AND SHOWN IN A (`false` listed) |
| Dislocation episodes (notify only) | ON AND SHOWN IN A (`session_dislocation_episodes.jsonl`) |
| Pre-trade estimate per order | ON AND SHOWN IN A (`estimate` on every signal) |
| Incident capture | ON BUT INACTIVE (live sessions only) |
| Captured-depth counter (flag) | ON BUT INACTIVE (no taker walk reached the end of the captured depth on 29 Oct: the manifest's `captured_depth` block is written only when something is counted, and none is) |
| Depth-quality evidence | REPLAY SETTING, not a profile key (`run_day.py --depth-quality`); not used in runs A to D |
| Every-quote records with end state | NEEDS CODE (the end state is in `session_orders.jsonl`, not in the named files) |
| Exchange marks from derivative frames | ON AND SHOWN IN C (32,064 exchange-mark ticks) |
| Funding term and predicted funding | ON AND SHOWN IN C |
| Funding settlement and reconciliation in the session replay | NEEDS CODE |
| Cross-venue eligibility on corrected exchange time | NEEDS CODE |
| Decision flags | ON (owner 20 Nov); shown to change nothing on a replay |
| ImpactOverlay level 3, `block_on_toxic`, dislocation `fail_closed` / `reference`, fill range / gap-aware, dynamic / split routing, captured-depth refusal | OFF BY DECISION (reasons in the OFF table) |

## Gates (fresh numbers)

- **G1 (full suite, serially, alone, against the 93 baseline):** **UNCHANGED, 93 = 93**: 92 failed + 1 collection error (`tests/platform_kit/test_native_ems.py`), 4,054 passed (4,051 before + the 3 new v1_18 tests), 4 skipped, 11 xfailed, 125 subtests passed, in 912 s. No new failures, none fixed (`g1_serial.log`, `g1_compare.txt`).
- **G0 (pinned hashes):** PASS, 30 of 30, 0 failures (`scripts/compare_baselines.py hashes --no-head`). In the machine-read pin block the CASE profile is listed as NOT_FROZEN, because the checker has no CASE status; the human table above it says CASE.
- **G3 (v1_9 identity):** **equal, 14 of 14** (`g3_v19` against `out/integration/w1d/identity_1sol_v19`).
- **G4:** v1_18 with pair close off, the reservation off and `close_unfilled_after_s` 0 (`g4_v118_closeoff`), against v1_17 (`b_v117`), on the full 29 Oct day.
  - **17 of 18 files byte-equal; only `session_manifest.json` differs.**
  - The differences are profile identity only: `profile`, `release_identity.profile`, `profile_path`, `profile_sha256`, `decision_status.{case2i_passed, testnet_amend_drill_passed}` (false → true), and `git.outer.tracked_files_changed` (2 → 3, the working tree as the runs launched).
- **Profile hashes v1_9 to v1_17: unchanged** (`profile_hashes_before.txt`, checked after every run).
- **Launched from:** core unchanged (no core edit in this order). The outer `src/` is unchanged. The runs used the working tree, whose only edits are the two new profiles, `run_day.py`'s profile list, the test file and the contract.

## READY TO PIN: v1_18

- Every gate passes: G0 30/30, G1 unchanged (93), G3 14/14, G4 manifest only, A 18/18.
- Every real-order row is met.
- Every value without data is labelled ASSUMED.
- The two decision flags are set by the owner.

Not blocking the pin, but open:
- the NEEDS CODE items below;
- the time_stop churn finding (it only concerns the CASE triggers, which are off in v1_18);
- the clock gate, which keeps a live-data session from quoting until the production host has chrony.

## NEEDS CODE, smallest change each

1. **Envelope filters as a session control:** a start-up check that refuses a symbol or a size outside the envelope table, calling the existing `contract_master.perp_envelope_filters`.
2. **Every-quote end state:** one `maker_end` row per quote in `maker_observations.jsonl` (`order_id`, `state`, `cancel_reason`, `lifetime_expired`, `terminal_ts_ns`), from the OMS terminal report that already fills `session_orders.jsonl`.
3. **Economics in the session replay:** call `crypto_stat_arb.runner.write_economic_artifacts` and `crypto_stat_arb.economics_gate.economics_gate` at the end of a session replay, with the closing marks and the profile's starting balances, behind a switch, default off. The older backtester runtime already does this (`_core_ledger_close`).
4. **Cross-venue eligibility on corrected exchange time:** an opt-in corrected-age check in `alignment.CrossVenueEligibilityPolicy.evaluate`, using `ClockGate.correction_of`, default off.
5. **Not ordered, found in run D:** quote withdrawal should skip a closing quote sent by a non-edge trigger, or time_stop and funding churn.

## DONE / NOT DONE

| Item or run | State |
|---|---|
| Step 0 | DONE (reported; the two differences answered) |
| 1 | DONE |
| 2 | DONE |
| 3 | DONE (envelope row NEEDS CODE) |
| 4 | DONE (every-quote end state NEEDS CODE) |
| 5 | DONE for the exchange marks; settlement, reports and gate NEEDS CODE |
| 6 | NEEDS CODE |
| 7 | DONE |
| OFF list | DONE |
| Run A | DONE |
| Run B | DONE |
| Run C | DONE |
| Run D | DONE |
| Table E | DONE |
| G1 | DONE, unchanged (93) |
| G0 | DONE, 30 / 30 |
| G3 | DONE, 14 / 14 |
| G4 | DONE, manifest only |
| Profile hashes | DONE, unchanged |
| GATES.md | DONE |
