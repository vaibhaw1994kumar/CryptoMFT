# Part B (B2–B5) and Part D: built 2 Dec, Level 3 OFF in every profile

**Owner.**
- "go ahead wit these and close b2,B3,B4,B5,C1-C4 and Part D (Level 3 should not refuse now)" (coordinator chat, 1 Dec). C1–C4 and the fit-code move went to the C session.
- Choices typed in this chat on 2 Dec:
  - **B2 (audit T-2):** subtract the mid move our own depletion caused.
  - **B5:** linear between horizons, holding the 60 s value after that.
  - **B4 "refuse":** stop the run.
  - **R-6:** kept. The old engine still refuses levels 2 and 3.
  - **R-2:** `one_market_state` is ON by default under Level 3, and an explicit false is kept.
  - **B2 timing:** kept as built.

**Status:** committed 2 Dec on the owner's "Yes, commit B" (core `737f10a`). Not pushed. v1_18 is unchanged: no profile sets `impact:`, and every new key is off by default.

## Items

| Item | What was built | Where |
|---|---|---|
| **B2, costs in total USDT** | `DisplayedDepthImpact.walk_cost(levels, qty)` returns a `WalkCost`: executed notional, reference (touch) notional, the extra in USDT (total and per unit), and the average bps against the touch. The total is `total_cost_usdt(reference_notional, avg_bps)`: a touch-relative rate goes with the **touch** notional. | core `simulation/impact.py` |
| **B2, no double charge (T-2)** | Before each taker walk with the overlay on, the adapter reads the levels we may take (our withheld takes removed) and the other side's best price. After the walk it computes the **mid move our own depletion leaves**. The overlay records the fitted peak **minus** that move. When the peak is no larger, the order adds no shift, and `orders_peak_within_depletion` counts it. `depletion_bps_total` is counted as well. When takes are not withheld (`consume_liquidity` off and no own-take ledger), nothing is subtracted, because the next order sees no depletion. | core `simulation/queue_adapter.py` (`_impact_levels`, `_depletion_mid_move_bps`, `_impact_record`); `ImpactOverlay.add_order(depletion_bps=)` |
| **B3, negative intercept** | **Not admissible.** The target is the peak side-signed mid move after our run, and a < 0 predicts a move against the aggressor for small orders. That comes from the 100 ms grid (audit K-9), not from the market. `curve_rejects(a_bps, b_bps, delta)` is the one check: the loader (`ImpactConfig`) refuses with the reasons, and the fit is to call the same function and report a reject. Nothing is clipped. Also refused: `delta` or `delta_volume` ≤ 0, NaN or infinite values, and `b` < 0. | core `simulation/impact.py` |
| **B4, size range** | New keys, all off by default: `calibrated_q_over_d_range` [min, max], `calibrated_q_over_v_range` [min, max], `calibrated_q_max_base` (SOL), and `out_of_range` "warn" (default) or "refuse". `CurveImpact` counts every prediction as `in_range`, `out_of_range` or `uncalibrated`. `range_label` is SCENARIO if any prediction was outside the range, UNCALIBRATED_RANGE if no range was recorded, otherwise IN_CALIBRATED_RANGE or NO_PREDICTION. The value itself is never changed. "refuse" stops the run with the size, the range and the fit's label. | core `simulation/impact.py`; `session_impact.json` gets `range_label` and `range_counts` |
| **B5, cross-venue rule** | `cross_by_horizon` = {"bybit->binance": {"0": k, "1": k, "10": k, "60": k}, "binance->bybit": {...}}. k(age) is linear between horizons and held after the last one. Each order's cross term is k(age) × that order's own term. (The fit divides the other venue's move by our venue's move **at the same horizon**, so this is the matching use.) Default None, so the scalar fields apply, which default to 0. Setting both is refused. Each direction must start at horizon 0, and coefficients must be ≥ 0. `cross_label` = **OBSERVATIONAL** whenever any cross coefficient is non-zero; no causality is claimed. | core `simulation/impact.py` (`cross_k`, `_cross_by_horizon`, `cross_label`); `session_impact.json` gets `cross_label` |
| **A5 default under Level 3** (owner 2 Dec) | `one_market_state` defaults to None, which means ON at level 3 and off at levels 0–2. An explicit true or false is kept. A Level-3 `--impact` run is therefore in one frame unless it says false. Two existing tests changed: `ReplayOverlay` now passes false explicitly (it pins the switch-off case), and `OneMarketState`'s default test now checks the new default. Revert check: with the old default, the new test fails (`b/b_default_on_revert_check.log`). | core `simulation/impact.py`; `tests/test_impact_model.py` |
| **Part D** | `refuse_unsafe_impact` no longer refuses Level 3 from an explicit `--impact` on the session runtime. **A profile's** impact block may not set Level 3 (`source="profile"`): it stays OFF in every profile. **R-6 kept:** levels 2 and 3 are still refused on the old `backtester.py` engine. The overlay's output (`session_impact.json`) is labelled EXPLORATORY, as before. `LEVEL3_REFUSED` was removed and `LEVEL3_PROFILE_REFUSED` added. The R-1 xfail had already been converted (A1). | core `simulation/impact.py`; outer `profiles.py`, `batch_backtest.py` (comments), `session_replay.py` (comment and summary keys) |

## Tests, written first (`tests/test_impact_model.py`: `BCorrectness` 8, `PartDLevel3Gate` 2)
- **Before the build:** 10/10 failed (`b/b_tests_before_build.log`).
- **After the build:** 10/10 pass.
- **Revert check:** with the old core and outer files put back, 10/10 fail (`b/b_revert_check.log`).

**B2, exact case:**
- Asks 200.00 × 40, 200.10 × 30 and 200.20 × 30; buy 100 SOL.
- Results: executed notional 20,009; reference 20,000; extra 9 USDT in total; 0.09 per SOL; 4.5 bps.
- `total_cost_usdt(20,000, 4.5)` = 9. The wrong pairing, `total_cost_usdt(20,009, 4.5)` = 9.0045, is shown not to equal 9.

**B2, T-2:**
- Book: bid 199.90 × 100; asks 200.00 × 40, 200.10 × 30 and 200.20 × 30.
- Buy 70. The mid moves 199.95 → 200.05, so the subtracted depletion is 5.0013 bps.
  - A peak of 8 bps leaves 2.9987 bps, which is 6 ticks at 200.20, against 16 ticks without the rule.
  - A peak of 4 bps gives no shift, and the order is counted.
- Buy 20 (inside the touch level): nothing is subtracted.
- With `consume_liquidity` off: nothing is subtracted.

**B3:**
- A negative intercept is refused with the B3 reason; 0 and 1e-12 are accepted.
- Invalid values are refused.
- `curve_rejects` returns one reason per failed parameter.

**B4:**
- Form (a): in range is counted; outside Q/D and above Q max are counted as SCENARIO, and the value is unchanged; "refuse" raises.
- Form (b): Q/V range.
- With no range recorded: UNCALIBRATED_RANGE.
- Invalid settings are refused.

**B5:**
- The coefficient at ages 0.5, 5, 10, 35, 100 and 5,000 s, per direction.
- 40 orders: the fast sum equals the exact sum.
- Invalid settings are refused: an unknown direction, no horizon 0, a negative coefficient, both rules set, or a non-numeric horizon.

**Part D:**
- `refuse_unsafe_impact`: level 3 passes from `--impact`, is refused from a profile, and R-6 still applies.
- The session command with a Level-3 `--impact` runs and writes `session_impact.json` labelled EXPLORATORY, with `range_label` and `cross_label`.

**Changed existing tests:**
- `UnsafeLevelsRefusedAtStartup`: the two level-3 refusal tests are replaced by the Part D rule. The R-6 tests are kept.
- `Overlay`: the counts dict has two new keys.

## Checks
- **Related test files:** 326 passed, plus the 4 known xfails (`b/b_related_tests.log`). The files are `test_impact_model`, `test_queue_adapter`, `test_session_replay`, `test_paper_queue_sim`, `test_profile_config`, `test_no_duplicate_definitions` and `test_execution_realism`.
- **Gates, frozen copy (`b/gates`):** G1 with `-n 8`, the v1_18 3-hour switch-off identity, and G0. Results below. G3 not run (owner: "just accelerate").

- **G1 (`b/gates/g1_compare.txt`, `G1_NOTE.txt`):** 95 failures against the 93 baseline. The 2 extra are both `platform_kit/test_minreq_execution.py::test_performance_limits_are_enforced_on_the_target_platform_only` ("feature_overhead_us above threshold"), a microsecond timing threshold measured while 8 workers and the 3-hour replay ran. **Rerun alone on the same frozen copy, both pass** (`minreq_rerun_alone.log`). So the failure set equals the 93 baseline, with those 2 load-timed tests rerun. 4,412 passed, 15 xfailed.
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov`.
- **G0:** **PASS 31/31.**
- **Stopped runs:** two earlier gate runs were stopped by PID and are not results: `b/gates_superseded` (before the `one_market_state` default change) and `b/gates_superseded_2` (while the relayed 2 Dec order was being considered; the owner then kept B as built).

## B3 applied to the existing fits (read only, no fit run)
- **All five settings files in `out/integration/cost/` still load**, with no new refusal (`impact_level2_settings`, `impact_overlay_settings`, `_first_fit`, `_phi1`, `_upper`).
- **Form-(a) curves in `impact/impact_fit.json`** checked with `curve_rejects`. **Every one is REJECTED under B3 (a < 0), except the small-size band:**
  - `train_fit.form_a`: a = −0.204;
  - `train_fit.form_a_by_size_band.large`: a = −0.432;
  - `capture_binance_in_sample_form_a`: a = −0.395;
  - the 6 `selection.grid` fits: a from −0.204 to −0.813.
  - **Admissible:** `form_a_by_size_band.small` (a = 0.008, b = 867.7, δ = 1.5).
- **No settings file uses form (a):** the overlay settings use form (b), and the first fit has `"form": "volume"`. So no run used a rejected curve.
- **The C session's `tests/test_impact_fit.py`** (untracked, theirs) passes against the new `impact.py`: 22 passed.

## Not done, and open
- **Part D's own condition:** "after A1 to A7, B1 to B5 and the C4 repeat test".
  - A1 to A5: done.
  - A6: covered (owner, "already handled").
  - A7: done, except the items listed as not covered in `PARTA_RESULTS.md`.
  - B1: done, earlier.
  - B2 to B5: this batch.
  - C4: the C session's work, not checked here.
  - The owner lifted the refusal on 1 Dec regardless.
- **The Part D CLI test depends on an older defect:** a missing recording path exits 0. When that defect is fixed, the test should point at a real synthetic stream.
- **R-2 applies only when a Level-3 run sets `one_market_state: false` explicitly.**
- **B2 timing (kept as built, owner 2 Dec).** The depletion is subtracted **once, when the order is recorded**, for the shift's whole life, including the permanent part. After the withheld take is released, the subtraction under-charges every later order. The withheld depletion and the overlay's decay then evolve separately: under today's `reflected` rule the take comes back at the next public update, while the shift decays with tau. A walk that empties every level shown keeps the last level as the touch, which understates the depletion. Neither is measured.
- **B4/B5 values:** none are set in any settings file. The fit has to write the ranges (the C session's contract keys) and, if wanted, `cross_by_horizon`. The existing `impact_overlay_settings_first_fit.json` still has the scalar h = 0 cross values.
- **Found in passing, not changed:** `batch_backtest session` with a `--recording` path that does not exist runs an empty session and exits 0, instead of failing.

## Files changed
- **Core:**
  - `simulation/impact.py`: `curve_rejects`, `WalkCost` and `walk_cost`, the B4 keys and `range_label`, `cross_by_horizon`, `cross_k` and `cross_label`, `add_order(depletion_bps=)`, and the Part D rule;
  - `simulation/queue_adapter.py`: the depletion measure, plus a comment.
- **Outer:**
  - `new_backtest/profiles.py`: `source="profile"`;
  - `new_backtest/batch_backtest.py`: a comment;
  - `new_backtest/session_replay.py`: a comment, plus `range_label`, `range_counts` and `cross_label` in `session_impact.json`;
  - `tests/test_impact_model.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/b_group_20261201_225345/`.
