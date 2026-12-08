# Optimal execution, speed against waiting risk: S2, S3 and S4 results (8 Dec 2026)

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

## S3: arms comparison

**Status: the first S3 runs are NOT evidence; the enforce arms are being rerun.** See the pre-registration's dated note of about 07:45 UTC on 8 Dec.

What happened, briefly:
- In every enforce run on the first tree (adaptive, fixed_kappa, sweep and the four sensitivity arms), the OMS refused 166 to 452 slices as `PARENT_AHEAD_OF_SCHEDULE`, 75 to 95% of each run's slices.
- Cause: the OMS ahead check compared the parent's fills with the fixed TWAP schedule, while enforce had replaced that schedule with the adaptive path.
- The decisions were recorded as enforced, but most were never sent.
- Example: 29 Oct w2 sweep. The sweep took everything at once, then made 561 refused attempts to buy the 0.3 SOL left by the USD-to-SOL drift. The parent expired with that unfilled.
- Fixed in the core (below), gated, and every enforce arm rerun on the fixed committed tree.

(Results are filled in below when the reruns end.)

## S4: the learnt table

See `GAPS_8DEC_RESULTS.md`, section S4. Summary:
- Fitted on 29 Oct, held out on 30 Oct.
- In sample the table beats every constant policy.
- Held out it loses to the offline TWAP (+0.6 to +1.1 bps; every 95% interval includes zero) and cuts the p95 (10 to 36 bps against 70 to 73).
- **Not adopted.** The table stays research only and is read by nothing.

## Added in this order

- This results file. `s2_summary_mac_8dec.json` (copied from the run folder).
- Run wrappers: `queue_speed_tokyo.sh` (the VM queue of 03:38 UTC, committed, with a list file), `list_s3_rerun.txt`, `list_s3_tokyo_03dec.txt`, `gates/pair_s3fix.sh`.
- Source: see the fix's entry in `GAPS_8DEC_RESULTS.md` ("S3 finding").
