# Step 1 (owner, 2 Dec): additions (a)–(c) to the B batch, gated together with Part C

**Owner.**
- The revised 2 Dec instructions were relayed by the option2-tier1-holes session and **confirmed in this chat** ("Yes, follow-up commit").
- The 1 Dec decisions stand: Level 3 is allowed per run with `--impact`; the fitted cross-venue values are kept; gates follow "just accelerate".
- The B batch was already committed (core `737f10a`, outer `04698f7`), so these additions and Part C go in as a **follow-up commit**.

**Status:** committed 2 Dec on the owner's "Yes, commit step 1": core `bc10d97`, then four outer commits (the a–c additions, then Part C code and test, wrappers and discarded, results). Not pushed.

## (a) An `--impact` run needs `--case`; the settings file is in the run identity
- `batch_backtest session --impact FILE` without `--case LABEL` is refused before anything runs or is written: "an --impact run needs a case label (--case LABEL)".
- With `--case`, `release_identity.impact_settings` = {`path` (absolute), `sha256` of the file's bytes, `case_label`}. It lands in `session_manifest.json`.
- The identity comparison leaves `release_identity` out, so v1_18 runs (no `--impact`) are unchanged.
- File: outer `new_backtest/batch_backtest.py`.

## (b) Every Level 3 output names the cross-venue values and says they are not causal
- `session_impact.json` gets:
  - `cross_venue_values` per direction (the scalar coefficient, or the B5 horizon row as given);
  - `cross_venue_note`: "cross-venue response OBSERVATIONAL (same-moment co-movement), not our causal effect".
- The manifest's `config_notes.impact` line gives the same values and sentence.
- That note also had a stale description (it said "the taker walk reads a shifted copy"). It now describes A1 and A5.
- Files: core `simulation/impact.py` (`CROSS_VENUE_NOTE`, `cross_venue_values`); outer `new_backtest/session_replay.py`.

## (c) A7: cross-venue values in the Level 3 round-trip tests
- **The existing Level-3 round-trip test** (`test_level3_round_trip_money_does_not_depend_on_shift_changes`) uses **0 / 0**: the `ImpactConfig(level=3)` defaults. It trades one venue only, so the cross rule cannot enter. Its docstring now says so.
- **The new buy-then-reverse test** (`test_level3_buy_then_reverse_at_cross_zero_and_at_the_fitted_values`):
  - fake books, no run;
  - both venues' taker walks share one Level-3 overlay, with a fixed peak of 20 bps and φ = 1;
  - 30 SOL; taker fee 1.7 bps on both legs;
  - both books: bids 100.00 × 50, 99.99 × 100, 99.80 × 100; asks 100.02 × 50, 100.03 × 100.
  - The buy fills at 100.02 in every case (30 of the 50 at the touch, so B2's depletion is 0).

| Case | Cross Bybit→Binance / Binance→Bybit | Reverse sell | Round-trip P&L, USDT after fees |
|---|---|---|---|
| Buy and reverse on Bybit | 0 / 0 | 100.20 (+20 ticks) | **+4.378878** |
| Buy and reverse on Bybit | 0.78 / 0.22 | 100.20 | **+4.378878** (the cross does not enter one venue) |
| Buy Bybit, reverse on Binance | 0 / 0 | 100.00 | **−1.620102** |
| Buy Bybit, reverse on Binance | 0.78 / 0.22 | 100.16 (0.78 × 20 bps = 16 ticks) | **+3.179082** |
| Buy Binance, reverse on Bybit | 0 / 0 | 100.00 | **−1.620102** |
| Buy Binance, reverse on Bybit | 0.78 / 0.22 | 100.04 (0.22 × 20 bps = 4 ticks) | **−0.420306** |

- **Reading.** The cross value alone moves a cross-venue round trip by 30 × 16 ticks = **4.80 USDT** (at 0.78) and 30 × 4 ticks = **1.20 USDT** (at 0.22).
  - That is an assumed effect of our own trade on the other venue, not a measured one: the values are same-moment co-movement.
  - At the fitted values, a Bybit buy reversed on Binance turns a −1.62 loss into a +3.18 gain. That is how much a Level-3 result can lean on this one setting.
- **SYNTHETIC; not a profit figure.**

## Tests, written first
- **Before the build:** (a) and (b) failed (`step1/step1_tests_before_build.log`). (c) is a report test of existing behaviour and passes on the existing code.
- **First draft of (c):** its hand-computed P&L figures were wrong (the fees were mis-summed). The prices were right. The figures were corrected to the exact values above.
- **After the build:** `tests/test_impact_model.py` 112 passed, 4 xfailed.
- **Revert check:** with the old `impact.py`, `batch_backtest.py` and `session_replay.py` put back, the (a) and (b) tests fail (`step1/step1_revert_check.log`).
- **Related files, including Part C's `test_impact_fit.py`:** 350 passed, plus the 4 known xfails (`step1/step1_related_tests.log`).

## Gates (frozen copy of the tree including Part C's three source files: `step1/gates`)
- **Order:** G1 with `-n 8` first, alone; then the v1_18 3-hour switch-off identity; then G0. No G3 (owner).

- **G1, `-n 8`, alone (`step1/gates/g1_compare.txt`, `G1_NOTE.txt`):** 95 failures against the 93 baseline; 4,436 passed, 15 xfailed. The 2 extra are timing tests:
  - `platform_kit/test_minreq_execution.py::test_performance_limits_…[Linux-False]`;
  - `test_live_feed_a9.py::ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing`.
  Rerun alone on the same frozen copy, **all 4 cases pass** (`timing_rerun_alone.log`). So the failure set equals the 93 baseline with those two rerun alone. Both are load-sensitive under 8 workers.
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov`.
- **G0:** **PASS 31/31.**

## Files for the commit (owner's yes, by file)
**Core repo** (`src/crypto_stat_arb`):
- `simulation/impact.py`: (b).

**Outer repo, the (a)–(c) additions:**
- `crypto_MFT_arb_platform/src/new_backtest/batch_backtest.py`: (a).
- `crypto_MFT_arb_platform/src/new_backtest/session_replay.py`: (b).
- `crypto_MFT_arb_platform/tests/test_impact_model.py`: tests for (a)–(c).
- `out/integration/sim_integrity_30nov/STEP1_RESULTS.md`: this report.
- `out/integration/sim_integrity_30nov/step1/` with `-f`:
  - `step1_tests_before_build.log`, `step1_revert_check.log`, `step1_related_tests.log`;
  - in `gates/`: `run_gates.sh`, `g1_compare.txt`, `g1_pytest.log`, `G1_NOTE.txt`, `timing_rerun_alone.log`, `g0_hashes.txt`, `runs/compare.log`, `runs/compare_v118_off_3h.json`.

**Outer repo, Part C:** the C session's list, `partC/PARTC_FILES.md`, sections 1–5.
- **Code:**
  - `crypto_MFT_arb_platform/src/new_backtest/impact_fit.py`
  - `crypto_MFT_arb_platform/src/new_backtest/impact_prep.py`
- **Test:** `crypto_MFT_arb_platform/tests/test_impact_fit.py`
- **Run wrappers in `out/integration/cost/`:**
  - modified: `impact_fit.py`, `impact_fit_follow.py`, `cross_venue.py`, `impact_prep.py`, `run_impact_sweep.sh`;
  - deleted: `impact_lib.py` (a copy is in `discarded/`);
  - new: `run_partc_fit.sh`.
- **Discarded:**
  - `discarded/v1.18/MANIFEST.md`;
  - `discarded/v1.18/out_integration_cost/`: 6 files;
  - `discarded/v1.18/partC_cross0_2dec/`: 9 files, not the optional log.
- **Results, `out/integration/sim_integrity_30nov/partC/`:**
  - `PARTC_RESULTS.md`, `PARTC_FILES.md`, `c4_sweep_settings_per_run.json`, `partc.done`, `run_partc_fit.out`;
  - `fit/*.json` (3);
  - `repro/` (7 non-log files);
  - `gates/` (8 non-log files);
  - `attempt_80_levels/README.md`, its `run_partc_fit.out` and its `fit/*.json` (3).
- **With `-f`, because the report cites them:**
  - `partC/tests_before_build.log`
  - `partC/gates/g1_pytest.log`
  - `partC/prep/prep_2024-03-01.log`, `prep_2024-03-08.log`, `prep_2024-03-11.log`

**Left out unless the owner says otherwise:**
- the six `.npz` files (42 MB): `partc_fit.json` pins each by sha256, and `run_partc_fit.sh` rebuilds them from `data/`;
- the optional run logs (`fit/partc.log`, `repro/*.log`, `attempt_80_levels/**/*.log`, `fit_2dec/partc.log`);
- the files the C session lists as not Part C.

**The CLAUDE.md Core-map row for price impact** still says the fit scripts are in `out/`. It changes only on the owner's yes typed in this chat.

## Not checked
- **Part C's fit reproduction and C1–C4 content:** the C session's work. Only its test file and the frozen-tree G1 cover it here.
- **No Level-3 replay was run.** The (b) output was checked on the empty-recording run in the Part D test.
- **`impact_overlay_settings_first_fit.json`** (0.247 / 0.16, the 30 Nov sweep) is unchanged. Under the 1 Dec decision, fitted cross values are kept, and every Level-3 output now names the values it used.
