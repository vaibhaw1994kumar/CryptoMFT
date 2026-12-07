# Step 12. Impact calibration in replay

Core commit: unchanged by this step. Outer commit: the commit that adds this file (see `git log -- out/integration/sor_ems_build_7dec/STEP12_RESULTS.md`). Profile: none. Switches on: none (`compare_forms(imbalance_form=)` and `partc2 --imbalance-form` are off by default). Data window: none on the Mac (unit tests, hand-calculated). Host: Mac.

Every impact number is EXPLORATORY and a PROXY (public prints, no trader ids). Simulated: nothing here is validated against own fills.

## 12.1 The order-flow impact form beside the existing curve (Mac)

### Reuse note (written before any code)

`new_backtest/impact_fit.py` had another session's uncommitted edits when the instructions were written. On 7 Dec it is committed (last commit efb8eb9, 6 Dec; `git status` clean for the file), so it may be changed.

**EXISTS** (searched `new_backtest/impact_fit.py` for `compare_forms`, `fit_power`, `fit_a`, `fit_b`, `_mae_row`; `simulation/venue_state.py` for `_ofi`):

| Job | Where |
|---|---|
| The existing curve with a fitted exponent: peak move = b (Q/D)^delta, and the forms with delta fixed at 1 and 0.5 | `fit_power`, `fit_a_nonneg`, compared in `compare_forms` (`power_depth`, `linear_depth`, `sqrt_depth`) |
| Every form fitted on TRAIN and scored on SELECT against the null, with a block-bootstrap interval | `compare_forms`, `_mae_row`, `boot_mean_diff` |
| Order-flow imbalance at the best quotes, live | `VenueStateTracker._ofi` (Step 5). Not in the prepared impact inputs |
| Price change = beta x imbalance with beta falling in depth as its own exponent | nothing. `linear_depth` is the special case beta = b / D (depth exponent fixed at 1) |

**CHANGE**

| Where | What |
|---|---|
| `compare_forms` | optional argument `imbalance_form` (default False: the answer is exactly as before). With it the answer gains `imbalance_beta_depth`: peak move = beta(D) x Q with beta(D) = c / D^lambda, c >= 0 by least squares and lambda on a grid (0 to 2 in steps of 0.05), fitted on TRAIN and scored on SELECT like every other form, with beta reported at TRAIN's depth quartiles. It draws from its own generator (seed `SEED`), so every existing number and interval is unchanged with or without it, and it is not in `ranking_by_mae` (the existing exponent fit stays as it is; both are reported) |
| `partc2`, `main` | `imbalance_form` passed through; CLI flag `--imbalance-form` |

**What Q is.** The prepared inputs hold public prints and sampled depth, not every change at the best quotes. Q is the signed quantity of an aggressor run (a TRADE imbalance), not the paper's order-flow imbalance built from quote changes. The form is the paper's; the regressor is the nearest thing the inputs hold. Said in the output label.

**NEW**: no function, class or file. Constant `IMBALANCE_LAMBDAS` (the grid).

### Result on data (Mac, 7 Dec)

Run on the same pinned March grids as Part C2 of 2 Dec (TRAIN 2024-03-01, SELECT 2024-03-08 and 2024-03-11, two-hour windows; `step12_fit/run_fit.sh`, output `step12_fit/fit/partc2_fit.json`). SELECT is a second look, not a clean held-out set (it chose dt and k on 14 Nov).

Bybit, all runs (30,377 TRAIN runs, 37,432 SELECT runs). MAE on SELECT in bps; "against null" is the form's MAE less the null's, with a block-bootstrap 95% interval.

| Form | Fitted on TRAIN | MAE | Against null | Beats the null |
|---|---|---|---|---|
| null (TRAIN's mean peak) | | 2.0992 | | |
| existing: b (Q/D)^delta, delta free | b 2.673, delta 0.46 | 2.0768 | −0.0224 | yes |
| existing: delta fixed at 0.5 | b 2.927 | 2.0729 | −0.0263 | no |
| existing: delta fixed at 1 | b 3.428 | 2.1465 | +0.0473 | no |
| existing: volume form | delta 0.44 | 2.0541 | −0.0451 | yes |
| **new: beta(D) x Q, beta = c / D^lambda** | c 1.553, lambda 0.90 | 2.0863 | −0.0129, interval −0.116 to +0.083 | **no: the interval includes zero** |

Beta at TRAIN's depth quartiles (bps per SOL of run size): 0.00127 at 2,702 SOL of depth, 0.00101 at 3,485, 0.00082 at 4,402. Beta falls with depth, close to 1/D.

- The new form does not beat the null on SELECT. It is linear in size; the data prefer a concave curve (exponent 0.46), as on 2 Dec.
- Every other number in the file equals the 2 Dec file (`sim_integrity_30nov/partC2/fit/partc2_fit.json`), checked key by key.
- Binance March has best bid and ask only: no depth, so the form is NOT AVAILABLE there.
- Isolated runs: no block (the existing cell rule).

Tests: 1 new (`test_the_imbalance_form_recovers_c_and_lambda_and_changes_no_other_number`, hand-calculated), written before the code. `tests/test_impact_fit.py` and `tests/test_impact_model.py`: 183 passed, 3 xfailed.

## 12.2 Fit day and held-out day (run on the Mac, not on Singapore)

The Singapore host cannot be reached from the Mac (its key is not loaded in the agent; the owner must run `ssh-add`). Two recorded days can be read on the Mac instead, so the step runs here on those two: 29 Oct (fit) and 30 Oct (held out). The three-venue 3 Dec day is not in it (OKX is not a venue of the prepared grids).

### Reuse note (written before any code)

**EXISTS** (searched `new_backtest/impact_prep.py` and `impact_fit.py` for `capture`, `windows_train`, `require_valid`; `out/` and `discarded/` for `data_capture*.npz`):

- `impact_prep.prep_capture(session_dir, out_npz, validity, day=)`: the 100 ms grid of a recorded session, both venues with depth. Its command (`capture`) has no `--day`, so it can only name 29 Oct.
- `impact_fit.partc2(windows_train=, windows_select=)`: the fit already takes any registered windows, but its command fixes them to the March days. It blanks Binance's depth, because March Binance has best bid and ask only.
- `impact_fit.compare_forms(imbalance_form=)`: Step 12.1.
- A 30 Oct grid with validity flags: `discarded/v1.18/out_integration_cross_venue_6dec/data_capture_2026-10-30.npz` (built on the Tokyo host on 6 Dec; sha256 in that folder's MANIFEST). Read only.
- The 14 Nov grid of 29 Oct (`out/integration/cost/impact/`) has no validity flags, so `require_valid` refuses it. A new grid of 29 Oct is prepared with the existing command and `--validity`.

**CHANGE:**

- `partc2`: argument `binance_depth` (default False). With it the report gains `binance_all_runs_with_depth`: every form, the depth forms and the imbalance form included, on Binance runs with a valid book. It has its own generator and is computed last, so no existing number moves. A window named in both TRAIN and SELECT is refused. The note line names the windows when they are not the March defaults.
- `compare_forms`, the imbalance row only: two more keys, R squared on TRAIN and on SELECT (against TRAIN's mean). The instructions ask for R squared.
- Commands: `partc2 --train W --select W --binance-depth`; `capture --day`.

**NEW:** none (no file, class or function).

### Result on the two recorded days (Mac, 7 Dec)

Core commit: unchanged by this step (f5c69f7). Outer commit: the commit that adds this section. Profile: none (the fit reads prepared grids, not a replay). Switches on: `--imbalance-form`, `--binance-depth` (both off by default). Data window: 29 Oct 2026 (14.05 h recorded) and 30 Oct 2026 (24 h recorded), SOLUSDT perps on Bybit and Binance, public prints and books at the recording host's receive time. Host: Mac.

EXPLORATORY, PROXY: other takers' prints against the recorded book, not our own orders. Both days are in the date register as DEBUGGING ONLY (examined before), so no number here is a final score. One fit day and one scored day: a single split, not a cross-validation.

What is predicted: the peak mid move during an aggressor run (same-side prints less than 0.1 s apart), in bps, from the run's quantity Q and the depth D within 10 bps of the touch just before it. The null predicts the fit day's mean peak for every run.

**29 Oct fitted, 30 Oct scored (forward).** TRAIN capture_2026-10-29 fit, SELECT capture_2026-10-30 scored. A change in delta between forms or samples is not evidence of a regime change.

| Venue | Form | Fitted | MAE on the scored day (bps) | Less the null | 95% interval | Beats the null |
|---|---|---|---|---|---|---|
| Bybit | null (the fit day's mean peak, 0.4902 bps); runs: 61,029 fit, 77,937 scored | | 0.8721 | | | |
| Bybit | `power_depth` | a 0, b 2.074, delta 0.22 | 0.8227 | -0.0494 | -0.0531 to -0.0457 | yes |
| Bybit | `linear_depth` | a 0, b 4.367, delta 1 | 0.7756 | -0.0965 | -0.1106 to -0.0837 | yes |
| Bybit | `sqrt_depth` | a 0, b 5.248, delta 0.5 | 0.7747 | -0.0974 | -0.1072 to -0.0879 | yes |
| Bybit | `volume` | delta 0.23, Y 0.01991 | 0.8260 | -0.0461 | -0.0499 to -0.0424 | yes |
| Bybit | `sqrt_volume` | delta 0.5, Y 0.3138 | 0.7854 | -0.0867 | -0.0956 to -0.0788 | yes |
| Bybit | imbalance: beta(D) = c / D^lambda | c 0.0848, lambda 0.55 | 0.7737 | -0.0984 | -0.1120 to -0.0857 | yes |
| Binance | null (the fit day's mean peak, 0.1743 bps); runs: 129,194 fit, 195,140 scored | | 0.5105 | | | |
| Binance | `power_depth` | a 0, b 2.898, delta 0.44 | 0.4583 | -0.0522 | -0.0571 to -0.0462 | yes |
| Binance | `linear_depth` | a 0, b 6.233, delta 1 | 0.4002 | -0.1104 | -0.1152 to -0.1051 | yes |
| Binance | `sqrt_depth` | a 0, b 3.532, delta 0.5 | 0.4450 | -0.0655 | -0.0705 to -0.0591 | yes |
| Binance | `volume` | delta 0.43, Y 0.1301 | 0.4630 | -0.0476 | -0.0508 to -0.0437 | yes |
| Binance | `sqrt_volume` | delta 0.5, Y 0.2763 | 0.4484 | -0.0621 | -0.0661 to -0.0579 | yes |
| Binance | imbalance: beta(D) = c / D^lambda | c 1.489, lambda 0.85 | 0.4003 | -0.1103 | -0.1149 to -0.1051 | yes |

**30 Oct fitted, 29 Oct scored (reverse: stability only).** TRAIN capture_2026-10-30 fit, SELECT capture_2026-10-29 scored. A change in delta between forms or samples is not evidence of a regime change.

| Venue | Form | Fitted | MAE on the scored day (bps) | Less the null | 95% interval | Beats the null |
|---|---|---|---|---|---|---|
| Bybit | null (the fit day's mean peak, 0.5839 bps); runs: 77,937 fit, 61,029 scored | | 0.8875 | | | |
| Bybit | `power_depth` | a 0, b 3.305, delta 0.26 | 0.8546 | -0.0329 | -0.0530 to -0.0123 | yes |
| Bybit | `linear_depth` | a 0, b 12.92, delta 1 | 0.7579 | -0.1296 | -0.1522 to -0.1103 | yes |
| Bybit | `sqrt_depth` | a 0, b 8.647, delta 0.5 | 0.8164 | -0.0711 | -0.1026 to -0.0419 | yes |
| Bybit | `volume` | delta 0.25, Y 0.03114 | 0.8552 | -0.0323 | -0.0432 to -0.0226 | yes |
| Bybit | `sqrt_volume` | delta 0.5, Y 0.3816 | 0.7947 | -0.0928 | -0.1077 to -0.0811 | yes |
| Bybit | imbalance: beta(D) = c / D^lambda | c 0.7223, lambda 0.70 | 0.7531 | -0.1344 | -0.1548 to -0.1167 | yes |
| Binance | null (the fit day's mean peak, 0.1840 bps); runs: 195,140 fit, 129,194 scored | | 0.5583 | | | |
| Binance | `power_depth` | a 0, b 3.996, delta 0.46 | 0.5281 | -0.0302 | -0.0450 to -0.0141 | yes |
| Binance | `linear_depth` | a 0, b 9.644, delta 1 | 0.4564 | -0.1019 | -0.1138 to -0.0896 | yes |
| Binance | `sqrt_depth` | a 0, b 4.619, delta 0.5 | 0.5193 | -0.0390 | -0.0546 to -0.0221 | yes |
| Binance | `volume` | delta 0.46, Y 0.2263 | 0.5298 | -0.0285 | -0.0375 to -0.0189 | yes |
| Binance | `sqrt_volume` | delta 0.5, Y 0.3453 | 0.5188 | -0.0395 | -0.0486 to -0.0295 | yes |
| Binance | imbalance: beta(D) = c / D^lambda | c 1.376, lambda 0.80 | 0.4560 | -0.1023 | -0.1131 to -0.0915 | yes |

**Beta by venue and depth band, and R squared** (imbalance form; depth band = quartile of the fit day's depth within 10 bps of the touch; beta in bps of peak move per SOL of run):

| Venue | Fit day | c | lambda | Depth q25 / q50 / q75 (SOL) | Beta at q25 / q50 / q75 | R squared, fit day | R squared, scored day (against the fit day's mean) |
|---|---|---|---|---|---|---|---|
| Bybit | 29 Oct | 0.0848 | 0.55 | 12,568 / 21,431 / 31,102 | 0.00047 / 0.00035 / 0.00029 | -0.1187 | -0.1645 |
| Bybit | 30 Oct | 0.7223 | 0.70 | 16,148 / 19,967 / 26,688 | 0.00082 / 0.00071 / 0.00058 | -0.1579 | -0.1514 |
| Binance | 29 Oct | 1.489 | 0.85 | 16,509 / 24,419 / 30,998 | 0.00039 / 0.00028 / 0.00023 | 0.0042 | 0.0063 |
| Binance | 30 Oct | 1.376 | 0.80 | 18,524 / 22,701 / 27,367 | 0.00053 / 0.00045 / 0.00039 | 0.0115 | -0.0047 |

**Stability across the two days** (the same form fitted on each day separately):

| Venue | Number | Fitted on 29 Oct | Fitted on 30 Oct |
|---|---|---|---|
| Bybit | `power_depth` b | 2.074 | 3.305 |
| Bybit | `power_depth` delta | 0.22 | 0.26 |
| Bybit | `sqrt_volume` Y | 0.3138 | 0.3816 |
| Bybit | imbalance c | 0.0848 | 0.7223 |
| Bybit | imbalance lambda | 0.55 | 0.70 |
| Bybit | imbalance beta at the day's median depth | 0.00035 | 0.00071 |
| Bybit | forms that beat the null on the other day | sqrt_depth, linear_depth, sqrt_volume, power_depth, volume_sigma_v_from_train, volume | linear_depth, sqrt_volume, sqrt_depth, power_depth, volume, volume_sigma_v_from_train |
| Binance | `power_depth` b | 2.898 | 3.996 |
| Binance | `power_depth` delta | 0.44 | 0.46 |
| Binance | `sqrt_volume` Y | 0.2763 | 0.3453 |
| Binance | imbalance c | 1.489 | 1.376 |
| Binance | imbalance lambda | 0.85 | 0.80 |
| Binance | imbalance beta at the day's median depth | 0.00028 | 0.00045 |
| Binance | forms that beat the null on the other day | linear_depth, sqrt_depth, sqrt_volume, power_depth, volume, volume_sigma_v_from_train | linear_depth, sqrt_volume, sqrt_depth, power_depth, volume, volume_sigma_v_from_train |

Inputs (sha256, first 16): `data_capture_2026-10-29.npz` ca81e75a9605d07e; `data_capture_2026-10-30.npz` 2a07dc2b27896a83.


**How to read it.**

1. On recorded days every form beats the null on the other day, on both venues and in both directions. On the March grids the imbalance form did not (12.1 above). The recorded days have a full Binance book and more runs.
2. The imbalance form (beta falling with depth) has the lowest error on Bybit and equals `linear_depth` on Binance, where its fitted depth exponent is 0.80 to 0.85, close to 1. Its lead over `linear_depth` and `sqrt_depth` is smaller than the intervals, so the three are not told apart. The gain over the null is small in absolute terms: 0.10 to 0.13 bps of a 0.87 to 0.89 bps null error on Bybit, and 0.10 to 0.11 of 0.51 to 0.56 on Binance.
3. R squared is about zero on Binance (0.00 to 0.01) and negative on Bybit (-0.12 to -0.16: in squared error the form is worse than the day's mean). The form lowers the typical error but explains almost none of the variance of the peak move: a few large moves dominate the squared error, and size over depth does not predict them. Say this whenever the form is quoted.
4. Stability. The exponents of the existing curve barely move between the days (Bybit 0.22 and 0.26; Binance 0.44 and 0.46). Its scale moves by 40% to 60%. The imbalance form's beta at the day's median depth moves by a factor of 1.6 (Binance) to 2.0 (Bybit). On Bybit c and lambda are not stable one by one (0.085 and 0.55, against 0.72 and 0.70): they trade off against each other. Two days cannot say whether the scale difference is a regime or noise.
5. Nothing reads these numbers. No settings file was written and no profile was changed. The Level 3 settings of Part C are as they were.

**Not done.** The three-venue 3 Dec day (OKX is not in the prepared grids). Any further day: the other recorded days are on the VMs. Beta from quote changes (the paper's order-flow imbalance): the grids hold prints and sampled depth only. A fit on our own fills (never: the rule is not to train on the simulator's own fills).

**Gates** (tree: outer adeadaf / core f5c69f7 plus the three files of this change; `gates/12b/`): tests (99 files, `-n 4`): 3066 passed, 4 skipped, 13 xfailed, 46 warnings, 159 subtests passed in 79.43s (0:01:19), no failure; the recorder timing file alone: 33 passed in 46.87s; v1_18 3-hour identity: `v118_off_3h True 26 []`; G0: `SUMMARY pass=31 fail=0 not_checked=101 info=5 | goldens 0/101 checked | G0 PASS`. G1 and G3: NOT RUN.

## 12.3 Impact-consistent comparison: EXISTS, only read

Each replay already applies its own takes to its own later books: `simulation/impact.OwnTakeLedger` (a take is missing from the book and refills with time constant tau), used by the float view book (`own_impact`) and by the queue adapter's taker walk. Two policies replayed separately therefore each see their own consumption. Nothing was changed. Not measured here: a two-policy comparison with it (Step 8b).

## 12.4 Level 3 stays refused in profiles: EXISTS, only read

`simulation/impact.refuse_unsafe_impact`: a profile's impact block may not set level 3; a run may, with `--impact` and a `--case` label (`batch_backtest` refuses `--impact` without `--case`). Nothing was changed.

## What was run and what was only read

- Run: the new test; the two impact test files; Part C2 with `--imbalance-form` on the pinned March grids; the key-by-key comparison with the 2 Dec file.
- Only read: `simulation/impact.py`, `batch_backtest.py` (12.3, 12.4).
- Run for 12.2: the three new tests and the extended imbalance test (written before the code); the two impact test files (186 passed); the March fit again with the edited code (every number equal to the committed 12.1 file, two R squared keys added); the March fit with `--binance-depth` (INSUFFICIENT, as it must be: March Binance has no book); the 29 Oct grid (`impact_prep capture --validity`, existing command, from the frozen committed tree); the two recorded-day fits; the gate suite, the v1_18 3-hour identity, G0 and the recorder timing file.
- Only read for 12.2: the 30 Oct grid in `discarded/` (an input; not moved, not changed).
- NOT RUN: 12.2 on the Singapore host or on any day beyond 29 and 30 Oct; G1 and G3; the gate suite for 12.1 alone (it is in the Step 9c-9e gate tree; see that commit).

## Added in this order

- New files: none in `src/`. Results: this file, `step12_fit/run_fit.sh`, `step12_fit/fit/`.
- New classes: none.
- New functions: none.
- New arguments: `compare_forms(imbalance_form=)`, `partc2(imbalance_form=)`, CLI `partc2 --imbalance-form`.
- New constant: `impact_fit.IMBALANCE_LAMBDAS` (the grid of the depth exponent).
- New tests: 1.

12.2:

- New files: none in `src/`. Results: `step12_capture/run_fit.sh`, `step12_capture/fit_29_to_30/partc2_fit.json`, `step12_capture/fit_30_to_29/partc2_fit.json` and their logs. The prepared 29 Oct grid (`step12_capture/prep/`, 60 MB of public market data) stays local and is not committed.
- New classes: none. New functions: none.
- New arguments: `partc2(binance_depth=)`; commands `partc2 --train --select --binance-depth` and `capture --day`.
- New output keys, imbalance row only: `r2_select_against_train_mean`, `fit.r2_train`. New report block (only with `--binance-depth`): `binance_all_runs_with_depth`.
- New tests: 3 (`Step12RecordedDays`), and two hand-calculated assertions added to the 12.1 test.
