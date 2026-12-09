# Optimal execution, speed against waiting risk: S2, S3 and S4 results (8-9 Dec 2026)

Order (owner, 8 Dec): "Run and close all gaps ... After closing the gaps, run these all steps". Note: "Optimal Execution: Speed, Impact Against Waiting Risk, and Dynamic Control". S1 (the controller) is built and gated: `GAPS_8DEC_RESULTS.md` batch 4. The S3 rules were fixed before any run: `S3_PREREGISTRATION.md`, including two dated notes.

Every figure: EXPLORATORY, simulated fills only, fill model unvalidated. The setup is the Step 8b parent:
- v1_22 (TEST profile), a pair parent buying USD 500k on Bybit (rests) and hedging on Binance;
- 3600 s, cost band 15 bps, 735 SOL strategy size;
- own takes refill (tau 3.5 s, ASSUMED), no price shift;
- fees: Bybit Supreme 0.00 / 3.00 bps, Binance VIP 9.

No arm is promoted from replay alone.

## S2: the controller in shadow (Mac, 29 and 30 Oct, windows w1 and w2)

Runs: `/Users/vaibhav/cmft_mac_runs_20261208/s2` (frozen tree outer 49f029e, core 3952666). Summary: `s2_summary_mac_8dec.json` (`step8b/summarize.py --baseline fixed_shadow`). Shadow sends the fixed TWAP child, so the parent's orders and fills are the twap arm's. ETA0 0.0009567 and SIGMA0 0.0041384 are the 29 Oct w1 S1 shadow medians.

| Window | Records (all ok, 0 fallback) | kappa x tau p50 / p95 | Adaptive child differs from fixed by more than a lot | Rate multiplier p5 / p50 / p95 | Spearman rate vs sigma / vs depth | sigma p50 ($/sqrt s) | eta p50 |
|---|---|---|---|---|---|---|---|
| 29 Oct w1 | 210 | 1.24 / 1.73 | 93% | 0.56 / 1.00 / 7.17 | +0.52 / +0.03 | 0.00414 | 0.00095 |
| 29 Oct w2 | 15 | 1.64 / 1.88 | 93% | 1.00 / 1.64 / 2.86 | -0.09 / +0.34 | 0.00490 | 0.00136 |
| 30 Oct w1 | 546 | 1.54 / 1.74 | 90% | 0.47 / 0.74 / 1.65 | +0.57 / -0.18 | 0.00643 | 0.00120 |
| 30 Oct w2 | 16 | 1.36 / 1.73 | 94% | 1.00 / 1.61 / 5.35 | +0.27 / +0.16 | 0.00455 | 0.00199 |

- **Run twice: identical.** In every window the `_r2` run has the same id-free orders, fills and decision hashes as the first run.
- **The inputs move.** sigma has 14 to 309 distinct values per window; eta comes from the book on every row.
- **kappa x tau sits at sqrt(3) (1.73) at the p95.** By design: when T* = sqrt(3)/kappa is shorter than the time left (delta 1), kappa x tau = sqrt(3). No row hit the kappa_tau_max clamp (5).
- **Faster when the gap is more volatile.** Over the free rows kappa rises with sigma (Spearman +0.69 to +0.81) and with depth (+0.46 to +0.71). The rate multiplier rises with sigma in three of the four windows.
- **The adaptive child would differ from TWAP's on 90 to 94% of decisions.** It front-loads in w2 (median multiplier 1.6) and slows down in 30 Oct w1 (0.74).
- For reference, the same parents' arrival cost with fees: 4.79, 4.35, 3.88 and 5.31 bps; completion 99.6%, 100%, 16.0% and 100%. 30 Oct w1 completes 16% under TWAP: post-only at the touch with a capped IOC when behind barely fills in that hour.

**Volatility spike row (pre-registration):** the day with the larger S2 shadow sigma is 30 Oct. Median sigma is 0.0064 and 0.0046 on 30 Oct, against 0.0041 and 0.0049 on 29 Oct; by the mean or the largest window, 30 Oct is higher. Its w2 window is the volatility-spike row. Note that 30 Oct w2's own median sigma (0.00455) is below 29 Oct w2's (0.00490): the "spike" is a day-level choice, as the rule says, not the most volatile window.

## S3: arms comparison (Mac, 29 and 30 Oct, w1 and w2; result of 9 Dec)

**Verdict: no arm beats twap on the primary measure. Nothing is adopted.**
- The adaptive controller costs +0.86 bps more than twap over all windows (95% CI −0.47 to +2.19) and +1.37 bps without the in-sample window (CI −0.25 to +2.41).
- Sweep and chunks cost clearly more.
- In two of the four windows, the adaptive arms are held back by the ASSUMED margin tier table, not by the controller. That is a setup confound, shown below with a labelled post-hoc diagnostic.

Runs:
- Folder: `/Users/vaibhav/cmft_mac_runs_20261208/s3`.
- Enforce arms come from tree2 (outer 715071a / core ee73028, the ahead-check fix). twap and chunks come from tree outer 49f029e / core 3952666; the gate showed twap equal on both trees.
- One arm, 30 Oct w2 `adaptive_lam2`, was found on 9 Dec to be a late old-tree finish that the rerun queue had skipped. It was set aside in `superseded_ahead_check_8dec/` (README line) and rerun on tree2.
- Files:
  - `s3_summary_mac_9dec.json`: the step8b summarizer, baseline `fixed_twap`, 36 runs.
  - `s3_report_mac_9dec.json`: `s3_report.py`, with refusals by reason, the exercised verdict, and the bootstraps over all windows and without 29 w1.
- All 36 runs rc=0, economics gate PASS, 0 duplicate fill ids, 0 pairs closed beyond their quantity.

**Exercised rule (pre-registration plus the dated note):** every enforce arm in every window has:
- 100% of its records enforced;
- 0% of its ok rows at the clamp;
- **0 ahead refusals** (it was 75 to 95% before the fix).

So every enforce run counts.

### Per run (arrival cost and fees in bps, + = a cost; p95 = the 5th percentile of pair net, + = a gain; unhedged = time-weighted |net base|, SOL; refused = share of PARENT_SLICE rows refused by margin / by the kill switch)

| Window | Arm | Completion % | Arrival cost, fees in | Fees | p95 | Unhedged | Refused % margin / kill | Exercised |
|---|---|---|---|---|---|---|---|---|
| 29_w1 | twap | 99.6 | 4.79 | 2.75 | -7.67 | 0.009 | 1 / 0 | - |
| 29_w1 | chunks | 75.5 | 6.25 | 4.70 | -5.71 | 0.003 | 0 / 0 | - |
| 29_w1 | sweep | 100.0 | 8.33 | 4.70 | -7.33 | 222.864 | 0 / 0 | yes |
| 29_w1 | fixed_kappa | 98.2 | 4.11 | 1.70 | -7.69 | 0.010 | 0 / 0 | yes |
| 29_w1 | adaptive | 98.5 | 4.09 | 1.70 | -7.69 | 0.009 | 1 / 0 | yes |
| 29_w1 | adaptive_d05 | 99.5 | 4.46 | 1.70 | -7.67 | 0.010 | 1 / 62 | yes |
| 29_w1 | adaptive_d08 | 98.7 | 4.14 | 1.70 | -7.69 | 0.010 | 1 / 0 | yes |
| 29_w1 | adaptive_lam05 | 97.2 | 4.07 | 1.70 | -7.69 | 0.009 | 0 / 0 | yes |
| 29_w1 | adaptive_lam2 | 99.5 | 4.26 | 1.70 | -7.69 | 0.009 | 1 / 68 | yes |
| 29_w2 | twap | 100.0 | 4.35 | 2.19 | -13.61 | 0.007 | 0 / 0 | - |
| 29_w2 | chunks | 100.0 | 5.58 | 4.69 | -6.69 | 0.006 | 0 / 0 | - |
| 29_w2 | sweep | 100.0 | 8.11 | 4.70 | -7.99 | 1.646 | 0 / 0 | yes |
| 29_w2 | fixed_kappa | 84.8 | 4.23 | 1.70 | -11.59 | 0.015 | 98 / 0 | yes |
| 29_w2 | adaptive | 85.5 | 4.10 | 1.70 | -11.59 | 0.013 | 96 / 0 | yes |
| 29_w2 | adaptive_d05 | 67.0 | 3.75 | 1.70 | -8.62 | 0.015 | 99 / 0 | yes |
| 29_w2 | adaptive_d08 | 86.4 | 4.01 | 1.70 | -11.59 | 0.014 | 98 / 0 | yes |
| 29_w2 | adaptive_lam05 | 86.4 | 4.38 | 1.70 | -11.62 | 0.014 | 89 / 0 | yes |
| 29_w2 | adaptive_lam2 | 68.9 | 4.71 | 1.70 | -11.59 | 0.016 | 99 / 0 | yes |
| 30_w1 | twap | 16.0 | 3.88 | 1.70 | -0.64 | 0.001 | 1 / 0 | - |
| 30_w1 | chunks | 16.0 | 6.35 | 4.70 | -3.57 | 0.001 | 1 / 0 | - |
| 30_w1 | sweep | 100.0 | 13.28 | 4.70 | -9.04 | 0.003 | 0 / 1 | yes |
| 30_w1 | fixed_kappa | 98.6 | 5.23 | 1.71 | -4.87 | 0.016 | 0 / 26 | yes |
| 30_w1 | adaptive | 62.6 | 6.29 | 1.70 | -8.04 | 0.011 | 99 / 0 | yes |
| 30_w1 | adaptive_d05 | 84.4 | 5.21 | 1.70 | -5.93 | 0.013 | 98 / 0 | yes |
| 30_w1 | adaptive_d08 | 52.6 | 6.48 | 1.70 | -8.04 | 0.014 | 99 / 0 | yes |
| 30_w1 | adaptive_lam05 | 96.4 | 4.94 | 1.71 | -4.87 | 0.008 | 7 / 0 | yes |
| 30_w1 | adaptive_lam2 | 83.1 | 5.34 | 1.70 | -5.93 | 0.016 | 99 / 0 | yes |
| 30_w2 | twap | 100.0 | 5.31 | 1.70 | -10.95 | 0.008 | 0 / 0 | - |
| 30_w2 | chunks | 100.0 | 5.95 | 4.70 | -5.56 | 0.006 | 0 / 0 | - |
| 30_w2 | sweep | 100.0 | 8.88 | 4.70 | -7.85 | 0.002 | 0 / 46 | yes |
| 30_w2 | fixed_kappa | 100.0 | 7.09 | 1.76 | -10.95 | 0.007 | 0 / 0 | yes |
| 30_w2 | adaptive | 100.0 | 7.27 | 1.75 | -11.98 | 0.008 | 0 / 0 | yes |
| 30_w2 | adaptive_d05 | 100.0 | 7.87 | 1.72 | -13.00 | 0.008 | 0 / 0 | yes |
| 30_w2 | adaptive_d08 | 100.0 | 7.43 | 1.75 | -11.98 | 0.007 | 0 / 0 | yes |
| 30_w2 | adaptive_lam05 | 100.0 | 6.65 | 1.80 | -13.01 | 0.009 | 0 / 0 | yes |
| 30_w2 | adaptive_lam2 | 100.0 | 7.59 | 1.73 | -13.00 | 0.007 | 0 / 0 | yes |

### Arm minus twap: mean [95% bootstrap CI over windows; descriptive, never a test]

| Scope | Arm | Arrival cost, fees in | Impact | Fees | Completion (pp) | p95 (+ = better) | Unhedged |
|---|---|---|---|---|---|---|---|
| all windows | chunks | +1.45 [+0.85, +2.16] | -1.16 [-1.90, -0.51] | +2.61 [+2.21, +3.00] | -6.03 [-18.08, -0.00] | +2.84 [-0.85, +6.16] | -0.00 [-0.00, -0.00] |
| all windows | sweep | +5.07 [+3.56, +7.94] | +2.45 [+0.83, +5.11] | +2.61 [+2.21, +3.00] | +21.09 [-0.01, +63.00] | +0.17 [-5.52, +4.36] | +56.12 [-0.00, +167.14] |
| all windows | fixed_kappa | +0.58 [-0.40, +1.56] | +0.95 [+0.37, +1.53] | -0.37 [-0.79, +0.03] | +16.50 [-11.44, +61.66] | -0.56 [-3.17, +1.51] | +0.01 [+0.00, +0.01] |
| all windows | adaptive | +0.86 [-0.47, +2.19] | +1.23 [+0.30, +2.16] | -0.37 [-0.79, +0.03] | +7.76 [-10.86, +34.71] | -1.61 [-5.55, +1.26] | +0.00 [+0.00, +0.01] |
| all windows | adaptive_d05 | +0.74 [-0.46, +1.95] | +1.12 [+0.25, +2.09] | -0.38 [-0.79, +0.01] | +8.83 [-24.74, +51.27] | -0.59 [-3.97, +3.22] | +0.01 [+0.00, +0.01] |
| all windows | adaptive_d08 | +0.93 [-0.49, +2.36] | +1.31 [+0.28, +2.33] | -0.37 [-0.79, +0.02] | +5.53 [-10.22, +27.26] | -1.61 [-5.55, +1.26] | +0.01 [+0.00, +0.01] |
| all windows | adaptive_lam05 | +0.43 [-0.34, +1.20] | +0.79 [+0.43, +1.14] | -0.36 [-0.79, +0.05] | +16.12 [-10.17, +59.74] | -1.08 [-3.18, +0.98] | +0.00 [+0.00, +0.01] |
| all windows | adaptive_lam2 | +0.89 [-0.08, +1.87] | +1.27 [+0.69, +1.90] | -0.38 [-0.79, +0.02] | +8.95 [-23.35, +50.29] | -1.33 [-3.97, +1.00] | +0.01 [-0.00, +0.01] |
| without 29 w1 | chunks | +1.45 [+0.64, +2.47] | -1.39 [-2.36, -0.53] | +2.83 [+2.50, +3.00] | -0.00 [-0.00, -0.00] | +3.13 [-2.93, +6.91] | -0.00 [-0.00, -0.00] |
| without 29 w1 | sweep | +5.58 [+3.57, +9.40] | +2.74 [+0.57, +6.40] | +2.84 [+2.51, +3.00] | +28.00 [-0.01, +84.00] | +0.11 [-8.39, +5.62] | +0.54 [-0.01, +1.64] |
| without 29 w1 | fixed_kappa | +1.00 [-0.12, +1.78] | +1.14 [+0.37, +1.72] | -0.14 [-0.49, +0.06] | +22.48 [-15.25, +82.69] | -0.74 [-4.23, +2.02] | +0.01 [-0.00, +0.01] |
| without 29 w1 | adaptive | +1.37 [-0.25, +2.41] | +1.52 [+0.24, +2.40] | -0.15 [-0.49, +0.05] | +10.72 [-14.48, +46.65] | -2.14 [-7.40, +2.02] | +0.01 [+0.00, +0.01] |
| without 29 w1 | adaptive_d05 | +1.10 [-0.60, +2.56] | +1.25 [-0.11, +2.54] | -0.15 [-0.49, +0.02] | +11.80 [-32.99, +68.40] | -0.79 [-5.29, +4.98] | +0.01 [+0.00, +0.01] |
| without 29 w1 | adaptive_d08 | +1.46 [-0.34, +2.59] | +1.61 [+0.15, +2.59] | -0.15 [-0.49, +0.05] | +7.68 [-13.63, +36.67] | -2.14 [-7.40, +2.02] | +0.01 [-0.00, +0.01] |
| without 29 w1 | adaptive_lam05 | +0.81 [+0.04, +1.34] | +0.94 [+0.53, +1.24] | -0.13 [-0.49, +0.09] | +22.30 [-13.57, +80.47] | -1.43 [-4.23, +1.98] | +0.01 [+0.00, +0.01] |
| without 29 w1 | adaptive_lam2 | +1.37 [+0.36, +2.28] | +1.52 [+0.85, +2.25] | -0.15 [-0.49, +0.03] | +11.99 [-31.13, +67.10] | -1.77 [-5.29, +2.02] | +0.01 [-0.00, +0.01] |

### Reading

- **Primary measure.** Every arm costs more than twap on average.
  - The adaptive family: +0.4 to +0.9 bps over all windows (every CI includes zero) and +0.8 to +1.5 without 29 w1 (lam05 and lam2 CIs exclude zero).
  - **chunks: +1.45 bps.** CI excludes zero: IOC at every slice saves impact (−1.2) but pays the taker fee on both legs (+2.6).
  - **sweep: +5.1 bps.** CI excludes zero; it also carries 223 SOL unhedged time-weighted in 29 w1.
- **Fees apart.**
  - The adaptive arms pay about 0.37 bps LESS in fees: fewer behind-IOCs on Bybit.
  - They pay about 1.2 bps MORE in impact: they front-load into the touch.
- **Guards.**
  - p95 is worse for every adaptive arm on average (−0.6 to −2.1).
  - Unhedged is slightly higher: +0.00 to +0.01 SOL time-weighted, tiny in size.
  - Completion is higher on average but spread widely (CIs from −25 to +80 pp).
  - Under the pre-registration, a cost gain with a guard loss is not a gain. Here there is no cost gain to begin with.
- **Confound 1, the ASSUMED margin tier table.**
  - In 29 Oct w2 and 30 Oct w1, 89 to 99% of the adaptive and fixed_kappa slices are refused with `insufficient margin: BYBIT (exposure above the last risk tier)`.
  - The ASSUMED table's last tier ends at USD 500,000, the parent's own target. The check counts position, open orders, reserved legs and the new child together.
  - A front-loaded adaptive child near the end crosses 500k, while TWAP's small slices fit.
  - So in those windows the controller is cut by the tier table, and its completion (53 to 86%) is not the controller's.
  - **Post-hoc diagnostic, NOT pre-registered.** `s3_tier1m_summary_9dec.json` and `s3_tier1m_report_9dec.json`; runs in `/Users/vaibhav/cmft_mac_runs_20261208/s3_tier1m`, tree3 = outer e7a8520. Setup: a third ASSUMED tier up to USD 1M (initial 10%, maintenance 5%) on both venues; twap, adaptive and fixed_kappa in 29 w2 and 30 w1.
    - Margin refusals drop to 0, and adaptive completes 100% and 98.5%; twap is unchanged.
    - 29 w2: adaptive 4.24 bps against twap 4.35 (−0.11), p95 −11.59 against −13.61 (better), unhedged 0.015 against 0.007 (worse).
    - 30 w1: no cost comparison, because twap completes only 16%.
    - The real Bybit SOLUSDT brackets go well above USD 500k. A real-order session reads the account's own brackets at start (`tier_table: read_at_start`). A rerun of S3 on read brackets needs the owner.
- **Confound 2, the cost band in 30 Oct w1.** twap and chunks complete 16%: all 542 capped Bybit IOC children were cancelled at 94.57, 16 bps above the arrival mid (94.415), after the price ran up. That is the band working.
  - Arms that front-load (sweep, fixed_kappa, adaptive_lam05) bought before the run-up. They complete 96 to 100% at a higher cost per unit, because they buy what twap never buys.
  - Cost per completed unit is not comparable across such different completions; the window says more about the band than about speed.
- **The kill switch.** It refused 26 to 68% of slices in several sweep and sensitivity runs: 29 w1 d05 and lam2, 30 w1 fixed_kappa, 30 w2 sweep. Why it latched in each run is NOT traced in this report; the slices it refused were not sent.
  - `sor.parent.breaker_hold` was off in S3, as pre-registered.
- **Sensitivity (delta 0.5 / 0.8, lambda x0.5 / x2):** the spread of the mean difference is 0.43 to 0.93 bps (all windows). No setting turns the sign.

### Stress (`s3_stress_summary_9dec.json`; 29 and 30 Oct w1; validity per the pre-registration)

| Run | Completion % | Arrival cost | Residual time p95 (s) | Unhedged | Duplicates | Depth used twice | Injected |
|---|---|---|---|---|---|---|---|
| 29 w1 twap / thin / down | 99.6 / 99.9 / 45.3 | 4.79 / 4.59 / 4.35 | 0.011 / 0.017 / 0.013 | 0.009 / 0.281 / 0.044 | 0 | 0 | down: 10 Binance requests blackholed |
| 29 w1 adaptive / thin / down | 98.5 / 98.5 / 76.9 | 4.09 / 4.27 / 3.89 | 0.011 / 0.017 / 0.011 | 0.009 / 0.059 / 0.046 | 0 | 0 | down: 10 |
| 30 w1 twap / thin | 16.0 / 16.0 | 3.88 / 3.92 | 0.011 / 0.013 | 0.001 / 0.002 | 0 | 0 | - |
| 30 w1 adaptive / thin | 62.6 / 62.6 | 6.29 / 6.30 | 0.011 / 0.013 | 0.011 / 0.013 | 0 | 0 | - |

- Every stress run is valid: duplicates 0, depth used twice 0, economics PASS, residual bounded (p95 at most 17 ms).
- Thin book (`--hedge-thin-book 1:0.5,0:0`) raises the time-weighted unhedged quantity: twap 0.009 to 0.281 SOL, adaptive to 0.059. The cost moves by less than 0.2 bps.
- Venue down (four 60 s Binance gateway outages) cuts completion: twap 99.6 to 45.3%, adaptive 98.5 to 76.9%.
- **30 Oct w1 venue down NOT RUN.** The pre-registered rule places each outage 1 s before the first Binance order after open + 600 s, and that twap parent sends none (it stops at 16%). The rule gives 0 windows and the run refuses to start without a fault (rc=1). The rule was not changed.
- Volatility spike = the 30 Oct w2 rows above (pre-registration). Every adaptive arm costs more than twap there (+1.3 to +2.6 bps) at equal completion.

### 3 Dec windows (Tokyo)

Tokyo `~/cmft_speed_20261208T075413` (tree2) finished 4 of 22 runs (shadow and twap, w1 and w2) before the disk guard stopped the queue at 20:17 UTC on 8 Dec (see `GAPS_8DEC_RESULTS.md`, Tokyo finding of 9 Dec). The enforce arms on 3 Dec are NOT RUN in this report.

**Update 10 Dec: all 22 runs finished.**
- The 9 Dec requeue ran the 18 runs that were left. Every run exited 0. They used the same tree as the 8 Dec queue: outer 715071a / core ee73028, which includes the ahead-check fix.
- Measured with the N1 measure (`s3_report.py n1`, on Tokyo, read-only): `n1_03dec_10dec.json` and `n1table_03dec_10dec.json`.
- The fills of all 22 runs reconcile exactly.
- shadow and shadow_r2 equal twap in both windows (same IS to the last digit).
- 3 Dec is the only day held out from every S1 input.
- EXPLORATORY: v1_22 TEST, USD 500k parent over 1 h, 12 slices; S3 settings with the ASSUMED margin tiers, as on 29 and 30 Oct; simulated fills.

| 3 Dec | twap | adaptive | adaptive lam05 | adaptive lam2 | adaptive d05 | adaptive d08 | fixed_kappa | chunks | sweep |
|---|---|---|---|---|---|---|---|---|---|
| w1 IS, bps | 4.85 | 4.33 | 4.03 | 4.30 | 5.30 | 4.42 | 3.46 | 6.56 | 11.83 |
| w1 cost per completed unit | 3.82 | 3.48 | 3.32 | 3.15 | 4.02 | 3.47 | 3.04 | 6.38 | 11.83 |
| w1 increment p95 | 7.51 | 7.37 | 6.09 | 6.09 | 11.23 | 7.65 | 6.09 | 7.50 | 11.83 |
| w2 IS | 6.12 | 5.43 | 5.34 | 5.49 | 5.50 | 5.45 | 4.16 | 7.47 | 11.53 |
| w2 cost per completed unit | 4.80 | 4.49 | 4.50 | 4.46 | 4.50 | 4.48 | 4.18 | 7.47 | 11.53 |
| w2 increment p95 | 8.24 | 6.75 | 6.75 | 6.75 | 6.75 | 6.75 | 6.38 | 8.74 | 11.53 |

- Completion is 1.00 in every 3 Dec run, so IS and cost per completed unit compare like for like.
- **On 3 Dec, every adaptive arm except d05 w1 beats twap in both windows,** without a worse p95:
  - IS minus twap: −0.4 to −0.8 bps;
  - fixed_kappa: −1.4 and −2.0.
- chunks and sweep are dearer, as on 29 and 30 Oct.

**Six windows (29 Oct, 30 Oct, 3 Dec; `n1_s3_6win.json`, `n1table_6win.json`), arm minus twap by day:**

| Arm | 29 Oct | 30 Oct | 3 Dec | Mean of 6 windows [bootstrap over windows, descriptive] |
|---|---|---|---|---|
| adaptive, IS | −0.86 | +2.84 | −0.60 | +0.46 [−0.78, 1.97] |
| adaptive, cost per completed unit | −0.40 | +0.98 | −0.32 | |
| fixed_kappa, IS | −0.82 | +3.16 | −1.68 | +0.22 [−1.33, 2.18] |
| fixed_kappa, cost per completed unit | −0.24 | +0.56 | −0.70 | |
| adaptive lam05, IS | −0.75 | +2.74 | −0.80 | +0.39 [−0.79, 2.03] |
| chunks, IS | +0.60 | +0.52 | +1.53 | +0.88 [0.40, 1.35] |
| sweep, IS | +3.66 | +8.11 | +6.20 | +5.99 [3.91, 8.74] |

**Verdict unchanged: nothing adopted.**
- The adaptive arms gain on 29 Oct and on the held-out 3 Dec, and lose on 30 Oct, by IS, by cost per completed unit and by p95. So no arm beats twap on every day. The interval over six windows contains zero.
- On 30 Oct, part of the IS loss is completion luck: twap completed 16% in w1 while the gap held (N1f). But 30 Oct w2 completes equally and still loses about 0.9 bps per unit.
- The held-out day leans towards the controller. Three days cannot decide it: it needs the D3 recording days.

## S4: the learnt table

See `GAPS_8DEC_RESULTS.md`, section S4. Summary:
- Fitted on 29 Oct, held out on 30 Oct.
- In sample the table beats every constant policy.
- Held out it loses to the offline TWAP (+0.6 to +1.1 bps; every 95% interval includes zero) and cuts the p95 (10 to 36 bps against 70 to 73).
- **Not adopted.** The table stays research only and is read by nothing.

## Added in this order

- This results file. `s2_summary_mac_8dec.json` (copied from the run folder).
- `s3_report.py` (read-only: refusals by reason, the exercised verdict, the bootstraps with and without 29 w1) and its outputs `s3_summary_mac_9dec.json`, `s3_report_mac_9dec.json`, `s3_stress_summary_9dec.json`, `s3_tier1m_summary_9dec.json`, `s3_tier1m_report_9dec.json`.
- Run wrappers: `queue_speed_tokyo.sh` (the VM queue of 03:38 UTC, committed, with a list file), `list_s3_rerun.txt`, `list_s3_tokyo_03dec.txt`, `gates/pair_s3fix.sh`.
- Source: see the fix's entry in `GAPS_8DEC_RESULTS.md` ("S3 finding").
