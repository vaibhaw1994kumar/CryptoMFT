# Part C2 results (2 Dec 2026): the fit side of the 29 Nov impact brief, Instructions 3, 8 and 2

Built on 2 Dec 2026 by the Part C session, at the coordinator's request ("close all open items of 29th Nov", the owner, typed in the coordinator chat). The build session was working on the core files at the same time, so this work used separate files.

Nothing is committed, pushed or sent to the VM, and no settings file was written or changed.

Every number below is **EXPLORATORY** and a **PROXY**. It is observational: it comes from public prints, with no trader ids. Every SELECT figure is a **second look at debugging data**: March 2024 is in the date register as debugging only, so no number here is a final score. Every cell and every comparison is observational, not causal.

## Status

| Item | Status | Where |
|---|---|---|
| Default path unchanged | **DONE.** Before and after the build, the six reference outputs are **byte-identical** to their originals. | `repro_before/compare.txt`, `repro_after/compare.txt` |
| Tests first | **DONE.** The first run had 13 new failures, as expected, and the 22 existing tests passed. After the build, 38 Part C tests and 23 adverse-table tests pass (**61 passed, 0 failed**). | `tests_before_build.log`, `tests_after_build.log` |
| Instruction 3: stratification | **DONE**, with one split not available: **BTC / market move** (no BTC data for these days). | `fit/partc2_fit.json` → `instruction_3_stratification` |
| Instruction 8: model comparison | **DONE** on Bybit (all forms) and Binance (volume forms only). Isolated runs: **INSUFFICIENT** (124 TRAIN and 173 SELECT runs, below 200). | → `instruction_8_model_comparison` |
| Instruction 2: depth band k = 2, 5, 10 bps | **DONE.** | → `instruction_2_band_sensitivity` |
| Settings | **Not changed** (report only). Recommendations for the owner are at the end. | |
| G1 | **Not run** (the owner dropped it for this work). | |

## Default path: proof that nothing moved

`run_repro.sh before` was run before any edit, and `run_repro.sh after` after the build. Each run re-ran `first_fit` and `follow` on the pinned 14 Nov grids, and `partc` on Part C's prep.

| Output | Before | After |
|---|---|---|
| `impact/impact_fit.json` | byte-identical | byte-identical |
| `impact/impact_fit_follow.json` | byte-identical | byte-identical |
| `impact_overlay_settings.json` | byte-identical | byte-identical |
| `impact_overlay_settings_upper.json` | byte-identical | byte-identical |
| `partC/fit/impact_overlay_settings_partC.json` | byte-identical | byte-identical |
| `partC/fit/impact_overlay_settings_partC_unfiltered.json` | byte-identical | byte-identical |

- `partc_fit.json` differs from Part C's copy only in the 15 raw-file sha256 pins, because the reproduction did not pass `--source`.
- Every `before` file is byte-identical to its `after` file.

## Inputs

- **Grids:** the three Part C windows were prepared again, each 2 h from 00:00 UTC: TRAIN 2024-03-01, SELECT 2024-03-08 and 2024-03-11. The new opt-in `impact_prep --touch` flag adds the best bid and ask, needed for the spread at a run's start.
  - All 34 arrays they share with `partC/prep` are **identical** in all three windows (`partc2_fit.json` → `inputs` → `same_as_partC_prep`).
  - New sha256 pins: 03-01 `9a4538cf…`, 03-08 `da49035b…`, 03-11 `1387eddb…`. The 15 raw `data/` files are pinned in `partc2_fit.json`.
- **Runs:** the 14 Nov rule (same-side prints less than 0.1 s apart, at least 1 SOL), with the C2 book-state filter.
  - For the depth forms, every validity bit, including the depth band.
  - Peak = the side-signed mid move from before the run's first print to the 100 ms grid point after its last print.
- **No holdout and no capture were read.** Spend: one look each at TRAIN and SELECT, a second look at debugging data.
- **BTC / market move: NOT AVAILABLE.** `data/` holds BTCUSDT only as Binance book files for 2026-09-28 to 2026-10-28, with no trades, nothing for March 2024 and nothing for the 29 Oct capture. Nothing was fetched.
- **ASSUMED settings:**
  - a cell needs at least **200 runs** (`MIN_CELL`); a smaller cell is INSUFFICIENT and is not fitted;
  - shrinkage pseudo-count **k = 200** (`SHRINK_K`);
  - pre-run window **60 s** (`LOOKBACK_S`);
  - no interval with fewer than **10 blocks** of 600 s (`MIN_BLOCKS_CI`).
- **Bootstrap:** 600 s blocks, 2,000 resamples, seed 1.

## Instruction 3: stratification

**Definitions.** Features are taken before the run's first print (Instruction 4: no look-ahead).

| Split | Definition | Buckets |
|---|---|---|
| Venue | Bybit (full book) and Binance (best bid/ask only in March 2024), separately | |
| Side | Buy aggressor vs sell aggressor | |
| Horizon | Peak, then the residual move at 1, 10 and 60 s after the run | |
| Pre-run volatility | SD of 1 s mid log changes over [t₀ − 60 s, t₀), in bps | TRAIN terciles |
| Spread at start | (ask − bid) / mid at the grid point at or before t₀ | 1 tick / 2 ticks / 3 or more (fixed; see the note below) |
| Participation | Q / the venue's volume in [t₀ − 60 s, t₀) | TRAIN terciles; "missing" = no print in the window |
| Duration | t_end − t₀; descriptive, known only at the run's end | b0 = single print, then terciles of the rest |
| Prior flow | The venue's net signed volume in [t₀ − 60 s, t₀), times the run's sign | TRAIN terciles |
| Opposite-side volume | The venue's opposite-side volume in [t₀ − 60 s, t₀) | TRAIN terciles |
| Other venue's flow during the run | The other venue's net signed volume in [t₀, t_end], times the run's sign; concurrent and descriptive, not a predictor | negative / zero / positive |

Notes on the definitions:
- **Spread buckets.** The spread is one tick almost always: median 0.077 bps on both venues, with a tick of 0.001. Terciles would therefore collapse into one bucket.
- **Opposite-side volume.** It is taken from the prior window because within [t₀, t_end] the venue has no opposite-side print: a sign change ends a run.

**What each cell reports:**
- its run count;
- the mean peak and the mean residual at 1, 10 and 60 s, in bps;
- Y at the venue's pooled δ (the cell's scale), with block-bootstrap intervals;
- a free (Y, δ) fit with intervals and the share of δ on the grid edge;
- buy and sell sub-cells.

Cells below 200 runs are INSUFFICIENT. Only the participation "missing" cells are: 2 runs on Bybit and 3 on Binance.

**Shrinkage:**
- It uses the existing `fit_adverse_table` helper (`crypto_stat_arb/strategies/edge.py`), not a second implementation. It is applied to the three dimensions the helper has with the same meaning: volatility, flow and spread. Each cell is shrunk toward venue × side.
- Participation, duration, opposite-side volume and the other venue's flow are **raw**. They are not dimensions of the helper, and none was passed in under another field's name.
- Curve parameters (Y) are not shrunk, because the helper shrinks means only.
- With cells of 1,600 runs or more, the weight n/(n + 200) is 0.89 or above, so **shrinkage changes little here.**

**Results** (`partc2_fit.json` → `instruction_3_stratification`). Pooled over TRAIN + SELECT, in sample: 67,809 Bybit runs and 126,534 Binance runs.

| Bybit, both sides | n | Mean peak, bps [95%] | Y at pooled δ = 0.54 [95%] | Free δ [95%] |
|---|---|---|---|---|
| All | 67,809 | 0.24 [0.17, 0.32] | 0.42 [0.31, 0.54] | 0.54 |
| Buy aggressor | 34,506 | −0.16 [−1.02, 0.45] | 0.20 [−0.09, 0.45] | |
| Sell aggressor | 33,303 | 0.64 [0.11, 1.41] | 0.65 [0.25, 1.13] | |
| Volatility, low / mid / high | 29,797 / 17,285 / 20,244 | 0.30 / 0.28 / 0.11 | 0.41 / 0.33 / 0.50 [0.18, 0.75] | 0.44 / 0.42 / 0.66 |
| Spread, 1 / 2 / 3+ ticks | 51,933 / 1,600 / 14,276 | 0.30 / 0.21 / −0.00 | 0.37 / 0.34 / 0.62 [0.21, 0.84] | 0.41 / 0.52 / 0.73 |
| Participation, low / mid / high | 21,668 / 20,980 / 25,159 | −0.20 / 0.24 / 0.61 | −0.70 [−1.20, 0.54] / 0.58 / 0.44 | 0.50 (44% at the grid edge) / 0.92 / 0.45 |
| Duration, single print / short / mid / long | 34,905 / 12,252 / 10,558 / 10,094 | 0.19 / −0.44 / 0.42 / 1.03 [0.91, 1.15] | 0.46 / 0.13 / 0.30 / 0.74 | 0.60 / 0.95 / 0.31 / 0.35 |
| Prior flow, against / neutral / with | 19,690 / 28,758 / 19,361 | −0.90 / 0.29 / 1.30 | −0.16 / 0.42 / 0.81 | 0.20 (edge) / 0.46 / 0.20 (edge) |
| Other venue during the run, against / zero / with | 5,603 / 51,447 / 10,759 | −0.70 / 0.12 / 1.28 [1.04, 1.53] | −0.07 / 0.32 / 0.73 | |

| Binance, both sides | n | Mean peak, bps | Y at pooled δ = 0.66 | Free δ |
|---|---|---|---|---|
| All | 126,534 | 0.29 [0.26, 0.33] | 4.12 [3.70, 4.62] | 0.66 |
| Buy / sell | 63,944 / 62,590 | 0.27 / 0.32 | 4.07 / 4.17 | |
| Participation, low / mid / high | 37,214 / 40,399 / 48,918 | −0.35 [−0.51, −0.20] / 0.07 / 0.96 | −13.8 / 2.7 / 4.2 | 0.20 (86% at the edge) / 1.46 (45% at the edge) / 0.60 |
| Duration, single print / short / mid / long | 72,046 / 19,921 / 16,874 / 17,693 | −0.12 / 0.59 / 0.70 / 1.25 | 2.34 / 4.10 / 4.30 / 4.80 | 0.88 / 0.65 / 0.63 / 0.50 |
| Other venue during the run, against / zero / with | 7,426 / 104,941 / 14,167 | 0.21 / 0.10 / 1.77 [1.60, 1.90] | 3.07 / 3.27 / 5.47 | |

**What this shows.** Observational, not causal.

1. **The response is not one curve.**
   - On both venues the smallest-participation third and single-print runs have a **negative or near-zero mean peak**: Bybit −0.20 bps, Binance −0.35 bps [−0.51, −0.20].
   - Their Y at the pooled δ is negative, and their free δ sits on the grid edge.
   - This is the 100 ms grid's small-order artifact (audit K-9), visible again by stratum. It is not a property of impact.
2. **Concurrent and prior flow dominate the larger cells.**
   - Runs with the other venue moving the same way during the run have a mean peak of 1.28 bps on Bybit and 1.77 bps on Binance. Runs with the other venue still have 0.12 and 0.10 bps.
   - Prior flow shows the same pattern on Bybit: −0.90 against, +1.30 with.
   - These are market moves that coincide with the run. A curve fitted without them attributes part of the market's move to the run.
3. **The Bybit buy/sell asymmetry comes from one window, in wide-spread states.**
   - By window, Bybit buy versus sell mean peak is +0.53 / +0.07 (03-01), +0.12 / +0.20 (03-08) and **−1.09 / +1.54 (03-11)**.
   - On 03-11, SOL fell 4.1% in the 2 h. Bybit's spread was 3 ticks or more at 15.8% of grid points (8,771 of 25,464 runs started there). After those runs the mid fell **3.53 bps on average, unsigned** (`diag_wide_spread.txt`). By side, the 3-or-more-tick stratum (all windows) shows buys −1.94 and sells +2.01 bps once signed: the mid falls after both. The diagnostic itself gives one figure for both sides together, not a split by side.
   - Binance, on its own feed, fell the same way that day: −0.77 bps after runs in its wide-spread states. A move on both venues makes a real market move more likely than a Bybit book artifact.
   - On 03-01, an 8% rally, the same states moved +0.53 bps.
   - This is the market moving fast while the spread is wide, not the run's own impact. The pooled "sell > buy" on Bybit is this effect. Binance's sides agree within their intervals.
4. **δ differs between cells (0.31 to 0.95 where identified, and on the grid edge in several).** As the brief says, a change in δ is not, on its own, evidence of a regime change. The intervals overlap, or δ sits on the grid edge.
5. **Volatility and spread:**
   - The high-volatility and 3-or-more-tick cells have a higher Y with wide intervals: Bybit Y 0.50 [0.18, 0.75] and 0.62 [0.21, 0.84].
   - Their mean peak is lower, because these are the 03-11 states above.
   - The 2-tick cell is small (1,600 runs on Bybit).

## Instruction 8: model comparison

The forms are fitted on TRAIN (03-01) and scored on SELECT (03-08 and 03-11), in date order.
- **Score:** mean absolute error (MAE) of the peak in bps.
- **Null:** TRAIN's mean peak.
- **Interval:** a 95% block-bootstrap interval of (form MAE − null MAE). A form "beats the null" only when that interval lies entirely below 0.

SELECT chose dt and k for the depth forms on 14 Nov, so SELECT is not a clean held-out set for them.

**Bybit, all runs** (n TRAIN 30,377, SELECT 37,432; null = 0.299 bps, null MAE 2.0992):

| Form | TRAIN fit | SELECT MAE | MAE − null [95%] | Beats null |
|---|---|---|---|---|
| a + b(Q/D)^δ, free: **REJECTED** (a < 0, owner B3), reference only | a −0.204, b 2.585, δ 0.34 | 2.0670 | −0.032 [−0.063, −0.009] | (not a candidate) |
| a + b(Q/D)^δ with a ≥ 0: **the bound binds (a = 0), so it is the b(Q/D)^δ row below** | a 0, b 2.673, δ 0.46 | 2.0768 | same row | same row |
| b(Q/D)^δ | b 2.673, δ 0.46 | 2.0768 | −0.022 [−0.053, −0.000] | **Borderline** |
| Linear b·Q/D | b 3.428 | 2.1465 | +0.047 [−0.117, +0.219] | No |
| Square root b·(Q/D)^0.5 | b 2.928 | 2.0729 | −0.026 [−0.061, +0.001] | No |
| Volume Y·σ·(Q/V)^δ, SELECT's own σ and V (contemporaneous) | Y 0.1132, δ 0.44 | 2.0541 | −0.045 [−0.062, −0.035] | **Yes** |
| The same fit with TRAIN's σ and V (causal: a pure size curve) | Y 0.1132, δ 0.44 | 2.0681 | −0.031 [−0.040, −0.026] | **Yes** |
| Square-root volume Y·σ·(Q/V)^0.5, SELECT's own σ and V | Y 0.2234 | 2.0489 | −0.050 [−0.069, −0.039] | **Yes** |

- **Best by MAE:** square-root volume. It beats the free-δ volume form by [−0.0074, −0.0037] bps. **Both use SELECT's own σ and V (contemporaneous),** so this ranking is not a causal one. Among causal forms, the volume form with TRAIN's σ and V is the one that beats the null.
- **Borderline b(Q/D)^δ:** the interval's upper end is −0.00002 here. In another bootstrap draw of the same form (Instruction 2, k = 10) it is +0.0017, so **it does not clearly beat the null.**

**Binance, all runs, volume forms only** (best bid/ask only, so no D). n 56,346 / 70,188, null MAE 1.2761:

| Form | TRAIN fit | MAE − null [95%] | Beats null |
|---|---|---|---|
| Volume, SELECT's own σ and V | Y 4.460, δ 0.68 | −0.139 [−0.149, −0.131] | **Yes** |
| Volume, TRAIN's σ and V (causal) | same | −0.140 [−0.150, −0.132] | **Yes** |
| Square-root volume | Y 0.556 | −0.121 [−0.131, −0.113] | **Yes** |

**Isolated runs: INSUFFICIENT** (Bybit 124 TRAIN and 173 SELECT runs, below 200). No comparison was made.

**In plain words:**
- **On Bybit, only the volume forms beat the null by more than their interval,** including the causal version with TRAIN's σ and V, which is a pure size curve, Q^0.44.
- The gain is small: 1.5% to 2.4% of the null's MAE.
- **No depth form clearly beats the null, while the size-only causal volume curve does.** Depth forms and volume forms were not compared head to head: no pairwise interval was computed between them.
- On Binance the volume forms beat the null by about 11%.
- In every case the null's MAE (2.10 bps on Bybit) is about 7 times the mean peak. The curve explains little of the run-to-run variation, and most of it is the concurrent market move shown in Instruction 3.

## Instruction 2: depth band k = 2, 5, 10 bps

- **Sample:** the same Bybit runs at every k (D_k finite and > 0 at all three). TRAIN 30,377 runs, SELECT 37,432.
- **Depth band complete at the run's start: 100%** at every k, on both TRAIN and SELECT. The held book reaches past 10 bps.
- **Ticks** are converted to bps at TRAIN's median mid of 131.88:
  - 0.001, the March 2024 Bybit tick: **0.076 bps**;
  - 0.01, the tick on the 29 Oct capture: **0.758 bps**.

| k | Median D_k (TRAIN), SOL | Free a (REJECTED) | Fit with a ≥ 0 (= b(Q/D)^δ; the bound binds at every k) | SELECT MAE | MAE − null [95%] | Calibration slope / intercept | Size reaching 0.001 tick | Size reaching 0.01 tick | MAE − MAE at k = 10 [95%] |
|---|---|---|---|---|---|---|---|---|---|
| 2 | 172.7 | −0.615 (δ 0.20, grid edge) | b 0.612, δ 0.32 | 2.0815 | −0.018 [−0.039, −0.003] | **1.04** / −0.22 | 0.25 SOL | 338 SOL | +0.006 [−0.005, +0.018] |
| 5 | 986.9 | −0.334 | b 1.366, δ 0.42 | 2.0833 | −0.016 [−0.048, +0.010] | 0.87 / −0.16 | 1.01 SOL | 243 SOL | +0.006 [+0.002, +0.010] |
| 10 | 3,485.2 | −0.204 | b 2.673, δ 0.46 | 2.0768 | −0.022 [−0.052, +0.002] | 1.37 / −0.35 | 1.51 SOL | 225 SOL | 0 |

- **Calibration** is the least-squares line of observed on predicted over SELECT; 1 / 0 would be calibrated. The decile tables are in the JSON.
- **Every k:**
  - the free intercept is negative and REJECTED (owner B3);
  - the a ≥ 0 fit lands on a = 0;
  - SELECT is over-predicted on average by +0.21 bps, because SELECT's mean peak is below TRAIN's;
  - the lowest deciles observe negative peaks (−0.1 to −0.4 bps), the K-9 grid artifact again.
- **Error:** k = 10 has the lowest MAE. It beats k = 5 by [0.002, 0.010] bps and is not distinguishable from k = 2. Only k = 2's interval against the null lies below 0, by 0.003.
- **Calibration: no band is well calibrated, and calibration does not clearly separate them.**
  - Every band under-predicts its top decile: predicted 1.20 / 1.49 / 1.60 bps against observed 1.42 / 1.88 / 2.00 at k = 2 / 5 / 10 (observed over predicted about 1.18, 1.26, 1.25).
  - In every band the lower deciles observe negative peaks.
  - The least-squares slopes (1.04, 0.87, 1.37) are driven by a few extreme predictions, because the errors are heavy-tailed (MAE about 2 bps against a mean of 0.3). They don't rank the bands.
- **The size that reaches one tick depends on the band:**
  - at the 0.01 tick, 338 → 225 SOL from k = 2 to k = 10 (×1.5);
  - at the 0.001 tick, 0.25 → 1.51 SOL (×6).

  δ moves with k (0.32, 0.42, 0.46). This is the band changing what D measures, not a regime change. No one-tick size is degenerate, because a = 0 is below either tick at every k.

## For the owner (settings unchanged; recommendations only)

1. **Keep form (b), the volume form, which the settings already use.** It is the only family that beats the null on both venues by more than its interval. The causal version, with σ and V from the fit windows, also beats it. No depth form clearly does.
2. **Don't switch the band for any depth form yet.**
   - Neither error nor calibration separates the bands: k = 10's MAE is not distinguishable from k = 2's, and every band under-predicts its top decile alike.
   - The one-tick size changes by a factor of 1.5 at the current tick.
   - A k for a depth form should be chosen on a clean held-out set, which waits for a new recording (C1).
3. **The square-root volume form, δ fixed at 0.5,** scores best on Bybit, but only with SELECT's own σ and V. Its causal version was not run, so I am not recommending it as a default.
4. **The strata say the pooled curve mixes the run's own effect with concurrent market moves:** prior flow, the other venue's flow during the run, and wide-spread fast markets. Separating them needs a design decision, for example conditioning on prior flow or excluding wide-spread states. That is for the owner. Nothing here is causal.

## Files created or changed

- **Changed in `crypto_MFT_arb_platform/src/new_backtest/impact_fit.py` (additive).** A new Part C2 section:
  - `MIN_CELL`, `SHRINK_K`, `LOOKBACK_S`, `MIN_BLOCKS_CI` (all ASSUMED);
  - `pre_run_features`, `bucket`, `edges_from_train`, `duration_edges`, `sign_edges`, `spread_edges`;
  - `cell_summary`, `shrunk_cells` (which calls the existing `fit_adverse_table`);
  - `fit_a_nonneg`, `fit_power`, `fit_b_fixed`, `one_tick_size`, `compare_forms`, `calibration`, `band_sensitivity`, `stratify`, `partc2`;
  - the `partc2` CLI subcommand.

  Two other changes in that file:
  - `load()` also reads `bid` and `ask` when a grid has them. The 14 Nov and Part C grids don't, so nothing changes for them.
  - The module docstring has one line added.

  No existing function's logic changed.
- **Changed in `crypto_MFT_arb_platform/src/new_backtest/impact_prep.py` (additive):** an opt-in `touch` option on `Sampler` and `prep_march`, and a `--touch` flag. Without it, the arrays are unchanged, which the reproduction shows.
- **Changed in `crypto_MFT_arb_platform/tests/test_impact_fit.py`:** 16 tests added, in `C2PrepTouch`, `C2Instruction3Stratification`, `C2Instruction8ModelComparison` and `C2Instruction2Band`. Two of the new tests were corrected during the build; each was a test bug:
  - The touch test expected the wrong grid state: each call passes the state held before its event.
  - The look-ahead test used a 60 s look-back on a 60 s synthetic window, so the volatility was NaN; it now uses 10 s.
- **Created in this folder (`out/integration/sim_integrity_30nov/partC2/`):**
  - run wrappers: `run_repro.sh`, `run_prep_touch.sh`, `run_partc2.sh`;
  - `prep/`: 3 npz files (about 21 MB, pinned above) and their logs;
  - `fit/partc2_fit.json` (sha256 `8bd38705…`);
  - `repro_before/` and `repro_after/`;
  - `diag_wide_spread.txt` (the diagnostic's code and output);
  - the two test logs and this report.
- **Backup:** `crypto_MFT_arb_platform/_backups/partC2_20261202_195443/`.
- **Not touched:**
  - anything in `src/crypto_stat_arb/`;
  - `session_replay.py`, `batch_backtest.py`, `profiles.py` and `test_impact_model.py`;
  - every profile;
  - every settings file;
  - `data/`, which was only read;
  - the `out/integration/cost/` callers, which didn't need a change.

## Not checked, and limits

- **G1** was not run (the owner dropped it). Only the Part C and adverse-table tests were run: 61 passed.
- **BTC / market move** is not available for these windows.
- **The sample is 3 windows of 2 h** (TRAIN 1, SELECT 2): about 36 blocks in all.
  - TRAIN is one 8% rally; SELECT is one quiet window (03-08) and one 4% fall (03-11).
  - Intervals measure variation within these windows, not across regimes.
- **Not evaluated:**
  - the square-root volume form with causal σ and V;
  - a form that conditions on flow or spread;
  - any check on a clean holdout (none exists until a new recording, C1).
- **Isolated runs:** too few for the comparison or the band study (fewer than 200). Their stratification cells were not split out.
- **The peak's 100 ms grid artifact (K-9) is still in every figure.** The small-participation and single-print cells show it.
- **Sequence gaps** can't be checked: the March files carry no update ids.
- Nothing is committed. A commit needs the owner's yes typed in this chat.
