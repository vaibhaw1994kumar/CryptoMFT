# Cross-venue dynamics: falsify, rethink, test (rules written 6 Dec 2026 BEFORE any new number)

Owner, 6 Dec (on "Not found in code: a split of order flow into market-wide and venue-specific parts, and a prediction of which way a gap closes"; "Built, off: the cross-venue coefficient inside Tier 3"): "we already have the design, falsify and rethink, build and test on the 30 oct data on Tokyo, or if u want more data to fit the curve, u can push the required codes or sync it to sngapore VM, build it there, fit, calibrate there with 700 gb of BTCUSDT and SOLUSDT data". Also: "Keep both refusals" (Tier 3 stays refused in profiles; dislocation stays notify-only).

Nothing below changes a decision of any profile. Everything is a study on public prints and books (EXPLORATORY).

## The design that exists

- The plan (Execution Cost & Liquidity Plan, section 9 and work item D): Makarov and Schoar (2020) applied to Bybit vs Binance SOL perps at 1 s / 5 s / 60 s: signed flow and returns each split into a common and a venue-specific part; the common lambda; cross-venue impact; the deviation's persistence; "does venue-specific flow predict its next move?"; three uses: the cross-impact coefficient (Tier 3), the deviation half-life (lambda_u of the split), a predictor of the delay drift.
- The code: `new_backtest/impact_fit.py` `cross_venue` (thin caller `out/integration/cost/cross_venue.py`), result `out/integration/cost/cross_venue/cross_venue.json` (14 Nov, rerun 1 Dec): the common / venue-specific split of flow and returns IS computed there (`common_lambda_bps_per_SOL`, `return_specific_vs_flow_specific`), so the framework v2 line "not found in code" is half wrong: the split exists as a STUDY, not as a runtime measure. The gap-close predictor is the regression `deviation_next_change_on_level_and_flow`.

## What the existing result already falsifies (29 Oct capture, read 14 Nov; no new number)

- Venue-specific trade flow does not predict the deviation's next change beyond the deviation's own level at 1 s: flow coefficient 95% interval [-2.98e-05, 4.94e-05] (spans 0), R2 0.03496 with the level alone, 0.03498 with flow added. At 5 s the interval excludes 0 but the R2 gain is 0.0014; at 60 s 0.0032 with the interval spanning 0.
- The flow predictor of the delay drift explains 0.04% of the mean drift during the rest (115 fills, one day, `arb_delay_drift.during_the_rest`); before the quote it correlates (0.59) with the WRONG sign of mean (share -0.46).
- The deviation mean-reverts (AR(1) 0.93 at 1 s, half-life 9.6 s; 12.0 s at 5 s).
- In March 2024 (Binance best bid/ask only) the same flow regression does add R2 at 1 s (0.020, 0.033, 0.111 on 03-01, 03-08, 03-11): the result is not stable across periods.

So the Makarov–Schoar flow predictor, as designed, is FALSIFIED on 29 Oct at our horizons. It is re-tested once on 30 Oct (H1) so that the verdict rests on two days, not one.

## Rethink: three questions, fixed now

Bins: non-overlapping bins of h = 0.1 s, 1 s and 5 s on the 100 ms grid of `impact_prep` (mid = the last book state before the bin edge; receive time of our host). Deviation dev_t = (mid_Bybit - mid_Binance) / mean mid, bps. Intervals: block bootstrap, 10-minute blocks, 1,000 draws, seed 1 (the arithmetic of `ols_block`, by per-block sums so that H2's two regressions share each draw). **Timing (predictive):** every predictor is known at the START of the predicted bin x: the deviation at edge x, and the flows and returns of bin x-1. The predicted quantity is what happens during bin x. (Found while writing the code, before any number: the 14 Nov `deviation_next_change_on_level_and_flow` pairs a bin's deviation change with the SAME bin's flow, so its flow term is contemporaneous, not a prediction. Its near-zero result is therefore an even weaker link than a predictive test; the predictive test is H1 below.) h = 1 s is the headline; 0.1 s is reported but NOT used for a verdict (at 100 ms the venues' different feed delays to our host can create a lead by themselves).

- **H1 (the design, re-tested):** Δdev_{t+1} on dev_t and the venue-specific flow (f_Bybit - f_Binance)/2 in bin t. SURVIVES on a day only if the flow coefficient's interval excludes 0 AND the R2 gain over the level alone is at least 0.005. Otherwise FALSIFIED on that day.
- **H2 (rethink: which venue closes the gap):** r_Bybit(t+1) = a + α_Y dev_t + controls, r_Binance(t+1) = a + α_B dev_t + controls (controls: both venues' returns in bin t). Bybit's closing share s_Y = -α_Y / (-α_Y + α_B) (the share of a gap's closing done by Bybit's own move; Gonzalo–Granger weights). Interval of s_Y by the same block bootstrap (both regressions on the same draw). Verdict per day: BYBIT CLOSES if the interval of s_Y lies above 0.5, BINANCE CLOSES if below, BOTH otherwise. The result is USABLE only if the verdict at h = 1 s is the same on 29 Oct and 30 Oct and not BOTH. Why it matters: the maker rests on Bybit and is hedged on Binance; if Bybit closes the gap, the deviation at quote time predicts the Bybit mid's move during the rest (the delay drift).
- **H3 (rethink: book flow instead of trade flow, Cont, Kukanov and Stoikov):** the book-flow proxy per venue and bin = Δ(depth within 2 bps on the bid) - Δ(depth within 2 bps on the ask) (from the grid's `dbid` / `dask`; a PROXY: grid samples, not every book event). Δdev_{t+1} on dev_t, the trade-flow term and the venue-specific book flow (b_Bybit - b_Binance)/2. SURVIVES on a day only if the book-flow interval excludes 0 AND its R2 gain over H1's model is at least 0.005.
- **H4 (Tier 3's cross coefficient: transfer or co-movement?):** Part C's cross coefficients (0.780 Bybit→Binance, 0.222 Binance→Bybit) are contemporaneous co-movement (audit T-4). Lagged test: r_Binance(t+1) on r_Bybit(t) and r_Binance(t) (and the mirror). A transfer exists at h only if the lagged cross coefficient's interval excludes 0 on both days with the same sign. Reported beside 0.780 / 0.222; the Tier 3 refusal in profiles is unchanged whatever the result.

A hypothesis that survives on 29 Oct and fails on 30 Oct is reported as NOT STABLE and is not used.

## Data and labels

- Build: the 29 Oct 2026 capture's 100 ms grid (`out/integration/cost/impact/data_capture_2026-10-29.npz`, the pinned 14 Nov input), local.
- Test, read once: the 30 Oct 2026 recording on the Tokyo VM (`~/data/live_sessions/solusdt/2026-10-30`, read only), gridded there by the code already synced to the VM (`python -m new_backtest.impact_prep capture <dir> <out> --validity`, no code change), the npz copied back into this folder. The capture command has no day option: it reads the 2026 tick grid from its 29 Oct default, which equals 30 Oct's (0.01).
- Both days are in `impact_fit.DATE_REGISTER` as DEBUGGING ONLY (30 Oct was examined by the C4 economics runs; no cross-venue study has read it). No final score is claimed; every number here is EXPLORATORY DEBUGGING.
- Both recordings: REJECTED quality, host clock UNKNOWN (29 Oct, Mac; 30 Oct, the VM clock as recorded then).
- More data (the 737 GiB BTC and SOL archive on the Singapore side): listing it needs the owner's yes (OPEN_ITEMS item 13), and the Singapore key needs the owner's `ssh-add`. Not used in this pass.

## What would be built after a pass (not before)

Only a hypothesis USABLE on both days becomes a runtime measure: a record-only function in core `crypto_stat_arb/cross_venue.py` (the dislocation monitor's module), written into the episode records, deciding nothing. A new class needs the owner's yes. Nothing is built for a falsified hypothesis.

## Added in this order

- Files: this file and the results file of this folder. Source: one new study function in the existing `new_backtest/impact_fit.py` (named in the results), reusing `_cv_bins` and `ols_block`.

## ADDENDUM 1 (6 Dec 2026, after the 29 Oct build numbers, BEFORE any 30 Oct number exists)

The 29 Oct build gave H2 "BINANCE CLOSES" and an H4 lead of Bybit over Binance at receive time. A post-hoc check of the same file: prints reach the recording host later from Binance than from Bybit (receive minus exchange time, median 72 ms vs 24 ms; p90 1,145 vs 820 ms; p99 23.7 s vs 5.2 s), so a receive-time lead of Bybit can be the feed's delay, not the market. Added, for BOTH days, before 30 Oct is read:
- **Exchange-time arm:** H1, H2 and H4 rerun with each venue's price = the last trade price stamped with the VENUE's time (`tr_xt`), and flows on the same clock. H3 is not run on this arm (the grid's depth has no exchange time). Trade prices bounce between bid and ask; that noise is accepted (it biases the coefficients toward 0, not toward a venue).
- **Changed verdict rule for H2:** USABLE only if the h = 1 s verdict is the same on both days AND on both clocks, and not BOTH. Disagreement between the clocks = the lead is a feed artefact on that day, reported as such.
- The thresholds and every other rule are unchanged. The original file's sha256 before this addendum is in the results.
