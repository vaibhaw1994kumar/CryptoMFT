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

## 12.2 Fit days and held-out days (Singapore): NOT RUN

The Singapore host cannot be reached from the Mac (its key is not loaded in the agent; the owner must run `ssh-add`). Beta by venue and depth band on fit days, R squared and stability across days are not measured. The Mac result above is one TRAIN day and two SELECT days of March 2024, Bybit only.

## 12.3 Impact-consistent comparison: EXISTS, only read

Each replay already applies its own takes to its own later books: `simulation/impact.OwnTakeLedger` (a take is missing from the book and refills with time constant tau), used by the float view book (`own_impact`) and by the queue adapter's taker walk. Two policies replayed separately therefore each see their own consumption. Nothing was changed. Not measured here: a two-policy comparison with it (Step 8b).

## 12.4 Level 3 stays refused in profiles: EXISTS, only read

`simulation/impact.refuse_unsafe_impact`: a profile's impact block may not set level 3; a run may, with `--impact` and a `--case` label (`batch_backtest` refuses `--impact` without `--case`). Nothing was changed.

## What was run and what was only read

- Run: the new test; the two impact test files; Part C2 with `--imbalance-form` on the pinned March grids; the key-by-key comparison with the 2 Dec file.
- Only read: `simulation/impact.py`, `batch_backtest.py` (12.3, 12.4).
- NOT RUN: 12.2; the gate suite for this item alone (it is in the Step 9c-9e gate tree; see that commit).

## Added in this order

- New files: none in `src/`. Results: this file, `step12_fit/run_fit.sh`, `step12_fit/fit/`.
- New classes: none.
- New functions: none.
- New arguments: `compare_forms(imbalance_form=)`, `partc2(imbalance_form=)`, CLI `partc2 --imbalance-form`.
- New constant: `impact_fit.IMBALANCE_LAMBDAS` (the grid of the depth exponent).
- New tests: 1.
