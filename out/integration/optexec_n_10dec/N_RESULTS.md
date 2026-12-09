# Optimal execution N-block: results (10 Dec 2026)

Order: the owner's "NEXT STEPS AFTER S1-S4 (revised 9 Dec, late)" and "OWNER DECISIONS, 9 DEC" (D1 to D5), with the paper "Optimal Execution Speed: Impact Against Waiting Risk, and Dynamic Control" (38 pages, all read). Owner, 10 Dec: "Implement all steps with your recommendation ... u can run the heavy test or replay on Tokyo VM and Singapore VM".
Every P&L and cost figure is **EXPLORATORY**: simulated fills; profile perp_perp_maker_taker_v1_22 (TEST); SOLUSDT, Bybit maker leg hedged on Binance; parent USD 500,000 over 3,600 s; Bybit Supreme 0.00 / 3.00 bps and Binance VIP 9 fees; 29 and 30 Oct 2026 recordings; own refill tau 3.5 s (ASSUMED).

## Reuse note (written before any code)
- N1:
  - EXISTS: `out/integration/sor_ems_build_7dec/speed_s3/s3_report.py` (the S3 report: refusals, verdict, bootstraps) and `step8b/summarize.py` (its bootstrap); the raw book rebuild rule of `canonical_feed._uncross`.
  - CHANGE: `s3_report.py` gains an `n1` mode (re-measure from stored run files plus one pass over each recording's raw book) and an `n1table` mode (arm minus twap).
  - NEW: functions only, inside `s3_report.py`: `recording_dir`, `book_mids_at`, `n1_needs`, `n1_run`, `n1_fill_reconcile`, `n1_main`, `n1_table`. They are needed because no existing function measures per-parent IS against the raw mid with both legs marked. No new file or class.
- D1:
  - EXISTS: `margin.venues.<v>.tiers` with `source` (A9, core `margin.py`).
  - CHANGE: none. The read table is passed as a run argument.
  - NEW: the pinned data file only.
- D2: EXISTS none (no disk tool in src). NEW: four run wrappers in `out/integration/tokyo_d2_10dec/`. They hold no reusable logic.
- N2:
  - EXISTS: `step8b/run_step8b.sh` (the S3 parent cell); OMS 9B `execution.hedge.schedule` (fast, capped_chunks, slices); `sor.parent.algo.child_tactic=ioc`.
  - CHANGE: none.
  - NEW: wrappers `run_n2.sh` and `queue_n2_tokyo.sh`, plus the list.

## N0 preflight
- Heads at start: outer `dd7e6e1` and core `e27b510`, both pushed and 0 ahead.
- Trees of the runs: S2 at outer 49f029e / core 3952666; S3 enforce at outer 715071a / core ee73028; S3 tier1m at outer e7a8520.
- Uncommitted files of other sessions were left alone: the proc-time files, and `req_gaps_15oct/item6_v1_19/gates/run_gates.sh`.
- Differences between `reports/execution_cost_liquidity_framework_v2.html` and the 9 Dec block / the code:
  1. The framework calls the time-sliced hedge "not in the session". It has been in the OMS since 25 Nov (9B `execution.hedge.schedule`), and N2 uses it.
  2. The framework's cost chain has no unexplained term. N1 adds one. It is about 1e-12 bps in all 36 runs: the terms add up exactly.
  3. The framework cites v1_20 at ab87c17. v1_20 has since been re-pinned at 53d9761c and bcf3e970.
  4. The framework calls Tier 2 an "average cost per unit, a + b(Q/D)^delta". In the code (`new_backtest/impact_fit.py`), both `fit_a` and `fit_b` fit the **peak mid move** (`peak = sign·(m_end − m0)/m0`, in bps), not an average cost per unit. The paper's description is the correct one. The framework's label is wrong; the N7 dictionary must say "peak mid move".
  5. The framework says "slicing did not pay at 100–1,000 SOL". That is a parent-slicing result (S2/S3). The hedge-leg question is still open, and N2 answers it.

## N1: re-measure of the 36 stored S3 runs (no reruns)
Files:
- `n1/n1_s3_10dec.json`: per run, the IS, the terms, tails, censoring and the fill reconciliation.
- `n1/n1_table_10dec.json`: arm minus twap.
- Code: `s3_report.py n1 | n1table`.

### a. Implementation shortfall per parent intent
- Each leg's target Q. The benchmark is each leg's raw-book mid at the parent's open.
- Fills are taken against it, with fees in.
- Unfilled quantity is marked at each leg's raw mid at the parent's end.
- For a pair parent, the unfilled part therefore costs the change in the cross-venue gap times the quantity, not one leg's move.
- Cost per completed unit (mean over opportunities) is shown beside it.

### b. Two reports
- **Exact filled-execution reconciliation:** fills against the ledger TRADE_FILL and FEE rows of the same order ids. **Exact in 36 of 36 runs** (counts, base, quote, fees).
- **Parent-policy opportunity analysis:** see c.
- Cancelled, expired, rejected and part-filled children are **censored** (counted with their unfilled quantity), never treated as filled at their limit.

### c. Cost-chain split (bps of the parent's arrival notional, + = cost)
- Delay drift (arrival to send) and quote-rest drift (post-only rest to fill) almost cancel in every rested arm, e.g. 29 w1 adaptive +2.25 / −2.22. The maker leg's rest earns back the move the parent waited through.
- Routing and notification-processing drift: ≤ 0.11 bps.
- Execution walk: 0.35–6.46 bps. Fees: 0.27–4.70 bps. Funding: 0 in these windows.
- Unexplained: |x| < 1e-11 bps in all 36 runs.
- So, in impact against timing against opportunity: the cost is the walk plus fees. Net timing is small, and opportunity is at most 0.5 bps, because both legs moved together.

### d. Tails and lifecycle (per-opportunity increment cost, bps)
Per-window values are in the JSON (p50, p95, p99, tail mean beyond p95, amount-time unhedged, escalation share, censored children, paired lifecycle P&L). Day means of arm minus twap:

| arm | IS 29 / 30 | cost per unit 29 / 30 | p95 29 / 30 | completion 29 / 30 | paired P&L USD 29 / 30 |
|---|---|---|---|---|---|
| adaptive | −0.86 / +2.84 | −0.40 / +0.98 | +0.40 / +2.82 | −0.08 / +0.23 | +39 / −107 |
| adaptive_d05 | −1.24 / +3.25 | −0.26 / +0.37 | −0.64 / +2.46 | −0.17 / +0.34 | +54 / −122 |
| adaptive_d08 | −0.85 / +2.71 | −0.45 / +1.28 | +0.39 / +2.69 | −0.07 / +0.18 | +39 / −103 |
| adaptive_lam05 | −0.75 / +2.74 | +0.16 / +0.66 | +0.44 / +2.08 | −0.08 / +0.40 | +34 / −94 |
| adaptive_lam2 | −0.97 / +3.14 | +0.47 / +0.58 | +0.41 / +2.54 | −0.16 / +0.34 | +41 / −117 |
| fixed_kappa | −0.82 / +3.16 | −0.24 / +0.56 | +0.41 / +2.74 | −0.08 / +0.41 | +37 / −114 |
| chunks | +0.60 / +0.52 | +1.92 / +1.58 | −1.43 / +0.91 | −0.12 / −0.00 | −36 / −26 |
| sweep | +3.66 / +8.11 | +3.73 / +6.55 | +0.10 / +4.68 | +0.00 / +0.42 | −183 / −361 |

Signs: for costs, + = the arm is worse than twap. For completion and P&L, + = the arm is better. There are **2 independent days**. A day-clustered interval over two clusters is not informative, so none is given. The window bootstrap in the JSON is descriptive only.

### e. Kill-switch latches (29 Oct w1 d05 and lam2, 30 Oct w1 fixed_kappa, 30 Oct w2 sweep)
- All four latched on **RMS_MARGIN "margin breach: BINANCE"** (later reasserted on Bybit). The alerts were POSITION_ABOVE_RISK_LIMIT and EXPOSURE_ABOVE_RISK_LIMIT, then MARGIN_BELOW_MAINTENANCE.
- They came from A9 `above_last_tier: breach`.
- The cause: the ASSUMED tier table's last tier is 500k, and the parent's target is USD 500k. Any small rise in the mark price takes the position above the last tier, and the maintenance margin becomes infinite.
- Latch time after the parent opened: d05 3,069 s; lam2 3,131 s; fixed_kappa 3,068 s; sweep 2.1 s.
- **Verdict: a setup confound (the tier table), not a code defect.** The rule did what it says.
- D1 removes it: Bybit's read table goes to 300M, and Binance's ASSUMED three-tier table goes to 1M. N2 and N5 use both, so no fix is needed before N5.

### f. Does the S3 verdict change?
- **No.** No arm beats twap on both days.
  - Adaptive and its variants lower IS on 29 Oct (−0.75 to −1.24 bps). On 29 Oct they also complete 7–17% less, and most have a worse p95. On 30 Oct they raise IS by 2.7–3.3 bps.
  - Chunks and sweep are worse on both days.
  - The 9 Dec rule (a gain on the mean with a loss on p95 or completion is not a gain) gives the same answer.
- **30 Oct w1 (twap completes 16%).**
  - twap's IS is 0.62 bps. 84% is unfilled, but both legs rose by the same +1.14 USD (Bybit 94.415→95.555, Binance 94.455→95.595), so the gap did not move and the unfilled part costs about 0.
  - Marked on the maker leg alone, the same unfilled part would cost 101.5 bps. That is the one-leg view, which the pair parent does not carry.
  - On cost per completed unit, twap is also lower (3.88 against adaptive's 4.98, which completes 62.6%).
  - So on 30 Oct w1 twap's non-completion was free, because the gap held. That is luck of the window, not a property of twap. A window in which the gap closed would charge it.
  - This is why the verdict rests on two days and stays "nothing adopted".

## D1 margin tiers
- `crypto_MFT_arb_platform/data/margin_tiers/bybit_risk_limit_SOLUSDT_linear_20261209.json`:
  - one public GET on 2026-12-09, about 18:52 UTC; 35 tiers from 50k (1% / 0.5%) to 300M;
  - sha256 `074f6ff710ac7d0ad9f233bf8fb1922c6bf24ab0e842a6c5eea44893ad20d392`;
  - pin file beside it, labelled "public table, read 2026-12-09; not the account's own".
- Binance keeps the ASSUMED three-tier table: 50k 2% / 1%, 500k 5% / 2.5%, 1M 10% / 5%.
- The N5 report states the same: Bybit read, Binance assumed.
- Committed at outer 69a3f33.

## D2 Tokyo disk
- See `out/integration/tokyo_d2_10dec/MANIFEST.md`.
- 10 finished folders were packed and verified on the Mac. 3.70 GB became 0.79 GB; free space went from 4.6 GB to 7.0 GB.
- **D2d, stop and report:** 7.0 GB is not enough for seven days of three-venue recording (about 70 GB). Tokyo recording is NOT STARTED.

## D3 recording
NOT STARTED, for two reasons:
- Singapore: the Mac's ssh agent has no identity loaded ("The agent has no identities"), and loading it needs the owner's passphrase. Owner action: `ssh-add` of the Singapore key.
- Tokyo: no room (D2d).
So N3's holdout and N6 cannot start until seven recorded days exist.

## N2 size ladder
- Pre-registered before any run in `N2_PREREGISTRATION.md` (outer 69a3f33).
- One dated note was added after the first smoke run and before any result (outer 9439539): every arm runs with `hedge_faults.dust_carry=off`, because the 9B schedule refuses it.
- **Main queue:** 162 cells, running on Tokyo since 19:30 UTC in `~/cmft_n2_20261209T192952` (outer 637c4b6, core e27b510; manifest checked). Up to 7 cells at a time, with a 4 GB disk guard.
- **Extension E:** 144 more single parents at 2,000 and 5,000 SOL. Dated before any cell was read: a per-bin decision with n >= 8 per arm per day, else NOT DECIDABLE. It is chained to start when the main queue ends, in `~/cmft_n2e_20261209T193827` (outer cca8a09, same core).
- **Smoke run:** 29 w1, S buy, X = 1,000, slices arm.
  - One 947.9 SOL Bybit fill was hedged in 5 front-loaded Binance pieces over 1.6 s, and the run reconciled.
  - The n2 measure gives: impact 0.67, timing 0.00 (the raw Binance mid stayed at 100.225 over the 1.6 s), fees 1.70, total 2.37 bps.
- **Recorded depth:** a 1,000-level Binance book. Base within 5 bps is p10 1,760 to 5,900 SOL, so large immediate hedges meet the 5 bps cap, not the end of the recorded book.
- **Stopped by the owner (10 Dec: "I think it has run enough on Tokyo, close it")** at 66 of 162 main cells.
  - The 7 cells in flight were moved to `aborted_inflight/` on Tokyo; nothing was deleted.
  - Extension E (144 cells) was NOT STARTED.
  - The queue ran 29 Oct first, so **all 66 finished cells are 29 Oct w1**: 36 S cells and 30 R cells; sizes 100 to 5,000 SOL; arms fast, chunks and slices; buy and sell.
- Measure (`s3_report.py n2`, committed code, run on Tokyo): `n2/n2_stopped_10dec.json`. All 66 cells measured, none in error.
- Bin verdict (`n2bins`, the dated rule): `n2/n2bins_stopped_10dec.json`.
- Per hedge on 29 Oct, sliced arm minus fast (immediate), bps of the triggered base, + = dearer. Fees are about 1.70 bps in every arm.

| Realised size (SOL) | n per arm | Fast: mean (impact) | chunks − fast [95%] | slices − fast [95%] | Status |
|---|---|---|---|---|---|
| 0-175 | 22 | 2.24 (0.54) | −0.04 [−0.28, 0.17] | −0.06 [−0.28, 0.14] | no gain |
| 175-375 | 13 | 2.21 (0.51) | −0.05 [−0.14, 0.02] | −0.04 [−0.13, 0.04] | no gain |
| 375-750 | 8 | 2.20 (0.50) | +0.11 [0.00, 0.31] | +0.13 [0.00, 0.36] | no gain (slicing dearer) |
| 750-1,500 | 9 | 2.42 (0.72) | −0.03 [−0.35, 0.28] | −0.34 [−0.84, 0.06] | no gain |
| 1,500-3,500 | 4 | 2.75 (1.05) | −0.03 | −0.22 | NOT DECIDABLE (n < 8) |
| 3,500 and up | 1 | 3.75 (2.05) | −0.36 | −0.29 | NOT DECIDABLE (n = 1) |

- **VERDICT: NOT DECIDABLE.**
  - The pre-registered rule needs both days, and 30 Oct never ran. No bin under 1,500 SOL shows a gain even on 29 Oct alone.
  - Completion is 1.0 in every cell; only slices at 375-750 is fractionally below.
- **Reading:**
  - Below 1,500 SOL, slicing a hedge buys nothing: the differences are within ±0.1 bps and every interval contains zero, except 375-750, where slicing is dearer.
  - Impact grows with size: about 0.5 bps up to 750 SOL, 0.7 at 750-1,500, 1.05 at 1,500-3,500 and 2.05 at the single 5,000 SOL hedge.
  - Slices look cheaper only at 1,500 SOL and above (−0.22 and −0.29 bps), where n is 4 and 1. That is the region extension E was designed to fill, and it was not run.
- **Consequence:** no crossover is established, so the hedge-leg controller stays NOT BUILT (order: it waits on an N2 crossover).
- A crossover can only be shown by:
  - running the 30 Oct cells of the main list, plus extension E at 2,000 and 5,000 SOL;
  - roughly 100 more Tokyo cell-hours.
- EXPLORATORY: simulated fills; v1_22 TEST; 29 Oct only (CRITICAL catalog flags); own refill 3.5 s ASSUMED.

## Not done in this batch, and why
- ~~N3~~ **DONE, except the held-out test (10 Dec)**. See `n3/N3_RESULTS.md`; the tables are pinned in `n3/n3_pins.json`. Data split: fit on 29 Oct (with its CRITICAL catalog flags), selection on 30 Oct; the held-out test is NOT RUN until D3. Every number is OBSERVATIONAL. Results:
  - **a. Binance depth form:** the free form is rejected (a < 0). With a = 0: b = 2.90 [2.07, 3.96], δ = 0.44 [0.40, 0.48]. The average cost paid is 0.18 bps at 100 SOL and 0.36 bps at 500 SOL.
  - **b. Delay drift** after a Bybit print at our quote (Binance mid): 0.23 bps at 0.1 s, 0.83 at 1 s and 1.00 at 10 s. The curve is concave, so any rate holds only for its window. The cost-chain cut conditioned on simulated fills has n = 97 and is INSUFFICIENT.
  - **c. Gap decay:** half-life 9.6 s [3.4, 15.6] in 1 s bins and 12.0 s in 5 s bins.
  - **d. Binance depth reversion:** half-life 3.6–3.9 s at 2 bps and 8.6–11 s at 5 bps.
  - **e. L2 depth persistence:** arrival depth over decision depth at 2 bps: p05 0.994 pooled (mean 0.996, 5.4% of arrivals below 1); p05 0.82 among delays above 5.2 ms. The survival-scaled depth is NOT calibrated (1.01–1.26).
  - **f. Cross-venue response:** Bybit follows a Binance run by 0.44 at once and 0.90 by 60 s.
  - **g. Own refill:** NOT IDENTIFIED from public sweeps, because withdrawal and price motion dominate. `own_refill_tau` stays 3.5 s ASSUMED.
  - **h. δ:** Binance 0.44 [0.40, 0.48]; Bybit 0.22 [0.20, 0.25], with the lower end not identified.
  - **Process breach:** three additions (`bootstrap_power`, the `refill_tau` range guard, the `depth_reversion` censoring keys) were coded before their reuse notes were written. The results file says so.
  - **Owner decisions listed, not built:** a redesign of the refill measure; spread regimes in ticks rather than bps; a bucket of its own for zero volatility.
  - Gates: `test_impact_fit` 80 passed (65 before), v1_18 3-hour identity 26/26, G0 PASS. No replay code imports these modules.
- N4: see the N4 section below (the other session released the core on 10 Dec).
- N5: waits on N4.
- N6: needs at least three fit days and two held-out days; none recorded.
- ~~N7~~ **DONE (10 Dec):** core 1ebf32a, outer 88049f0.
  - `metrics.COST_DICTIONARY` gains the N1 parent rows and the N2 hedge rows, each under a v2 framework heading. Labels only; no reader in the replay path.
  - The doc text corrects Tier 2 to "peak mid move".
  - `docs/metric_dictionary.md` is regenerated.
  - Gates: 50 targeted tests pass, the v1_18 3-hour identity is 26/26 equal (on a frozen core 33028e1 plus this file, without the other session's uncommitted files), and G0 PASSES.
  - Reuse: EXISTS `metrics.COST_DICTIONARY`, `FRAMEWORK_HEADING_OF` and `cost_dictionary_markdown` (owner, 6 Dec). CHANGE: rows and headings added. NEW: none.

## N4 controller corrections (10 Dec)

### Reuse note (written before any N4 code)
- How I searched: read `ems/venue_selector.py` (`adaptive_child`, `book_eta`, `flow_cost_bps`, `passive_seek_choice`) and `session.py` (`_sor_slice`, `_sor_adaptive`, `_sor_adaptive_check`, `_sor_passive_shadow`); grepped the core and tests for `adaptive`, `liquidity`, `arrival`, `delay_drift`, `cross_venue`.
- EXISTS:
  - `venue_selector.adaptive_child`: the controller (pure), with the paper's page-24 case already tested (`test_venue_selector.AdaptiveChildS1`).
  - `session._sor_adaptive`: its caller (sigma, eta, lambda, minimum child).
  - `session._sor_adaptive_check`: validation of `sor.parent.algo.adaptive` and `adaptive_settings`.
  - `session._sor_passive_shadow`: the PARENT_PASSIVE_SHADOW row.
  - `test_phase3._adaptive_fake`: the session-level test fixture.
  - `new_backtest/profiles.SWITCHES`: the switch registry.
  - `sor.parent` is `ANY` in `config_schema.SCHEMA`; its keys are checked in `session.py`, so the new keys are checked in `_sor_adaptive_check`.
  - Nearest for N4c: `book_eta` (the walk) and N3a's curve. For N4d: nothing in the core reads a waiting drift. For N4e: nothing records a cross-venue response on a parent.
- CHANGE:
  - `adaptive_child` gains `m` (N4b, default 1.0) and `drift` (N4d, default 0.0). With both at their defaults the arithmetic is unchanged.
  - `book_eta` gains `ratio` (N4c arrival depth, default 1.0: unchanged).
  - `_sor_adaptive` gains the measured risk term (N4a), the multiplier (N4b), the arrival ratio and the fitted form beyond displayed depth (N4c), drift record/use (N4d) and the cross-venue record (N4e). Each new field is written only when its own switch or key is set.
  - `_sor_adaptive_check` validates the new keys.
  - `_sor_passive_shadow` adds the enforced adaptive child to its row (N4g), but only when passive_seek is set and the slice was enforced.
  - `profiles.SWITCHES` gains the new keys.
- NEW: three functions in `ems/venue_selector.py`, no new file or class:
  - `liquidity_multiplier`: N4b's m with its guards.
  - `measured_waiting_sigma`: N4a, the risk term from a measured table; the gap is treated as Ornstein-Uhlenbeck.
  - `depth_form_eta`: N4c, N3a's average-cost curve as an eta.
  - Nothing existing computes these three.

### Design (my recommendation, owner order of 10 Dec; every switch absent = today)
- **a. Risk term.** `adaptive_settings.risk_source`: `settings` (absent: today) or `measured`. Under `measured`, the sigma fed to the controller comes from `adaptive_settings.risk_table` instead of the live 30 s tracker:
  - `{var_bps2_per_s, half_life_s?, status, source}`;
  - outright: sigma^2 = var;
  - gap with `half_life_s`: the variance of an OU gap over the horizon, per second, s^2 (1 - e^(-2 theta tau)) / (2 theta tau);
  - gap with no table: sigma 0, i.e. urgency zero, the even split of what is left.
  - Lambda (risk aversion) stays a setting: 3 eta0 / (sigma0^2 T0^2). T0 is now only the way the preference is typed in; it no longer sets the variance. This is my reading of "in place of normal_horizon_s"; the alternative (lambda measured) has nothing to measure it from.
  - A table whose status is not OBSERVATIONAL is refused at start.
- **b. Liquidity timing.** `sor.parent.algo.liquidity_timing = {g, m_min, m_max, half_life_s, jump_band, eta_normal?, label}`:
  - m = clamp((eta_normal / eta)^g, m_min, m_max), with eta_normal = eta0 (the fit days' median, frozen) unless given; the child is multiplied by m before the lot.
  - m = 1 when the time left is not longer than `half_life_s` (N3d) or this is the last decision (dt >= time left), so the deadline rule wins.
  - m = 1 when sigma and eta both rose by more than `jump_band` against the last slice.
  - Later slices absorb the difference, because the controller re-solves from what remains.
- **c. Eta sources.**
  - `sor.parent.algo.arrival_depth = {ratio, label}`: every displayed quantity in the book walk is multiplied by `ratio` (from N3e, the empirical arrival/decision ratio; not the uncalibrated survival scaling).
  - `adaptive_settings.eta_source = book_fit` with `depth_form {b, delta, band_bps, qd_max, status, source}`: when the walk runs past the displayed book (`book_eta` status `short`), eta comes from N3a's curve b (Q/D)^delta / (1 + delta) bps, with D the displayed depth within `band_bps`; otherwise it comes from the walk. One or the other per slice, never both, and the record says which.
  - N3a's depth form needs no volume or volatility input. The volume form stays record-only (`eta_flow`, today's per-slice V).
- **d. Delay drift.** `sor.parent.algo.delay_drift = {mode: record|use, rate_bps_per_s, window_s, bps_at_delay, delay_ms, label}`:
  - record: the expected waiting drift of this slice (rate x dt) and the per-fill delay drift at `delay_ms` (N3b's sub-100 ms cut) go into the record.
  - use: the rate enters the controller as a linear holding cost mu (the Almgren-Chriss trajectory with drift), x(t) = [(X + c) sinh(k(T - t)) + c sinh(k t)] / sinh(k T) - c, with c = mu / (2 lambda sigma^2) (k = 0: the quadratic limit). mu > 0 front-loads.
  - The rate must name its window, because N3b is concave.
- **e. Cross-venue.** `adaptive_settings.cross_venue = {coef_now, coef_10s, coef_60s, source}`: record only. The record gets the expected Bybit move per bps of the child's Binance cost.
- **f. Budgets.** Not changed. The adaptive size enters before the caps; a behind child's IOC is at the parent's own cap (`it.worst_price`, never loosened); hedges go through the hedge budget in `_dispatch`; the emergency path is untouched. A test checks that no adaptive child's IOC exceeds its cap.
- **g. Passive seek.** It stays shadow. When it is set and the slice is enforced, its row carries the enforced adaptive child.
- **h. No reaction to the price path.** None of the new terms reads a price except the bps-to-price conversion at the hedge mid. A test checks that the same sigma and eta at a different price give the same child.
- All switches that can change a decision (b, c, d `use`, a `measured`) are adaptive keys, and adaptive enforce is TEST profiles only.

### N4 gate and results (10 Dec)
- Frozen tree `~/cmft_mac_runs_20261208/tree_n4gate_04d6648_07095cc_wip`: outer 04d6648 and core 07095cc, plus the N4 working files (sha256 in its `wip_sha256.txt`; the same files are committed below).
- Tests:
  - 384 passed in `test_phase3`, `test_venue_selector`, `test_profile_config`, `test_execution_layer`, `test_metrics` and `test_config_schema`.
  - New: 7 in `test_venue_selector.ControllerCorrectionsN4` and 10 in `test_phase3`. They cover the owner's list (urgency zero for a gap with no table; m = 1 reproduces today's child to the lot; m bounded; children rescaled by m still finish by the deadline; no double count at the depth boundary; a price move with sigma and eta unchanged gives the same child; no adaptive child's IOC above its cap) plus the OU variance, the delay drift (hand-calculated, and shown to change the decision), record-only cross-venue, the passive-seek row, settings refusals and the registry rows.
  - The paper's page-24 case was already tested (`AdaptiveChildS1`).
- v1_18 3-hour identity: 26/26 equal. G0: PASS.
- **With every switch off, the 8 Dec adaptive runs reproduce.** 29 Oct w1 `adaptive`, `fixed_kappa` and `sweep` (three different branches through `adaptive_child`) are each 30/30 files equal to the stored 8 Dec runs, compared on decompressed copies.
- **Smoke run with every switch on** (arm `mr_lt_dd_ad`, 29 Oct w1; mechanics only, not an N5 result):
  - RECONCILED, 0 gate failures.
  - 245 adaptive slice decisions, all ok and enforced; each record carries the N4 keys.
  - Liquidity timing: m = 1 on the 60 last-decision rows, 0.5 (the floor) on 12, otherwise between 0.83 and 1.15.
  - The fitted depth form never fired (eta from the book walk on all 245), as the N5 pre-registration expects.
  - Measured gap sigma over the time left: about 0.06 bps/sqrt(s).
  - kappa x tau: 0.07 to 0.99.
- N5 pre-registration written before any N5 run: `N5_PREREGISTRATION.md`. Its arms are in `speed_s3/run_speed.sh` (uz_lt, mr_lt and its four sensitivity cells, mr_lt_dd_ad).

## Added in this order
- New files:
  - `out/integration/optexec_n_10dec/{N2_PREREGISTRATION.md, run_n2.sh, queue_n2_tokyo.sh, list_n2.txt, N_RESULTS.md}`: the pre-registration, run wrappers and this results file;
  - `out/integration/tokyo_d2_10dec/{d2_pack_tokyo.sh, d2_verify.py, d2_finish_tokyo.sh, d2_copy_mac.sh, d2_batch_mac.sh, MANIFEST.md}`: the D2 disk procedure (wrappers) and its manifest;
  - `crypto_MFT_arb_platform/data/margin_tiers/*`: the D1 pinned table (owner-approved download).
- Also new: `optexec_n_10dec/list_n2e.txt` (the extension E list), and a `s<seconds>` window case in `sor_ems_build_7dec/step8b/run_step8b.sh` (a wrapper; w1 and w2 are unchanged).
- New classes: none.
- New functions: in `s3_report.py`, `_jl`, `_sgn`, `recording_dir`, `book_mids_at`, `n1_needs`, `n1_run`, `n1_fill_reconcile`, `n1_main`, `n1_table`: the N1 re-measure. Also `n2_events`, `n2_run`, `n2_main`: the N2 per-hedge measure (whole-size impact, extra-unhedged-time cost and fees per hedge, against the raw mid). No existing function measures per-parent IS against the raw mid with both legs marked.
- N4 (10 Dec):
  - New files: `N5_PREREGISTRATION.md` (results folder).
  - New classes: none.
  - New functions, all in core `ems/venue_selector.py`, because nothing existing computes them:
    - `liquidity_multiplier`: N4b, m with its guards;
    - `measured_waiting_sigma`: N4a, the risk term from a measured table, OU for the gap;
    - `depth_form_eta`: N4c, N3a's curve as an eta.
  - Also new: `session.TradingSession._sor_adaptive_check_n4`, the validation of the new keys (split out of `_sor_adaptive_check` for length).
  - New constants: `ADAPTIVE_RISK_SOURCES`, `LIQUIDITY_TIMING_KEYS`, `DELAY_DRIFT_MODES`.
  - Changed:
    - `adaptive_child`: new `m` and `drift`;
    - `book_eta`: new `ratio`;
    - `_sor_adaptive`, `_sor_adaptive_check`, `_sor_slice` (passes the enforced child) and `_sor_passive_shadow` (new `adaptive`);
    - `new_backtest/profiles.SWITCHES`: three rows and a note.
  - Wrapper: the N5 arms in `run_speed.sh`.


## N5 cut short (owner, 10 Dec)
- Two cuts:
  1. "cut short N5 as well, accelerate": main arms only. The sensitivity cells (delta 0.40/0.48, lambda x0.5/x2), the stress cells (thin book, venue down) and the refill-time cells (1.5 s and 10 s) are NOT RUN.
  2. "Accelerate and cutshort N5": the whole 30 Oct w2 window was dropped.
     - twap and adaptive were stopped mid-run; their partial outputs were moved aside on Tokyo to `cut_by_owner_30w2/`, not deleted.
     - uz_lt, mr_lt and mr_lt_dd_ad never started.
- What remains: 15 cells, all five arms on 29 Oct w1, 29 Oct w2 and 30 Oct w1. Two days, both IN-SAMPLE to the N4 inputs. The 3 Dec windows were NOT RUN (D3).
- Where they ran: 9 cells on the Mac (29 Oct, except 29 w2 mr_lt_dd_ad) and 6 on Tokyo (`~/cmft_n5_<ts>`, frozen outer dd6110e = code of 1f32964 / core 1d2b768). Both used the same recordings; the 30 Oct part-000001 sha256 matches the Mac copy.
- **Third cut (owner, 10 Dec: "just cut them short"):** the five cells still running were stopped and moved aside on Tokyo to `cut_by_owner_2/`:
  - 29 w2 mr_lt_dd_ad;
  - 30 w1 adaptive and mr_lt_dd_ad;
  - 30 w1 uz_lt and mr_lt, by mistake. Both had finished (rc=0 at 23:22 UTC) and were put back.
- **Kept: 12 cells.**
  - 29 Oct w1: all five arms.
  - 29 Oct w2: twap, adaptive, uz_lt, mr_lt.
  - 30 Oct w1: twap, uz_lt, mr_lt.
- **Measure:** `s3_report.py n1` (N1a, arrival-mid IS) and `n1table`.
  - Files: `n5/n5_n1_all.json` and `n5/n5_table.json`.
  - Every cell's fills reconcile exactly.
  - Both twap cells reproduce the 8 Dec S3 figures (`n1/n1_s3_10dec.json`): 29 w1 at 4.77 bps; 30 w1 at 0.62 bps with 16% completion.

### N5 results (EXPLORATORY: v1_22 TEST, USD 500k parent, 1 h, 12 slices, Bybit Supreme / Binance VIP 9, D1 tiers, simulated fills; 29/30 Oct are IN-SAMPLE to every N4 input)
| Window | Measure | twap | adaptive | uz_lt | mr_lt | mr_lt_dd_ad |
|---|---|---|---|---|---|---|
| 29 w1 | IS, bps | 4.77 | 4.03 | 3.84 | 3.82 | 5.00 |
| 29 w1 | cost per acquired unit, bps | 3.61 | 3.35 | 3.59 | 3.56 | 3.07 |
| 29 w1 | completion | 1.00 | 0.985 | 0.923 | 0.928 | 1.00 |
| 29 w2 | IS | 4.35 | 4.24 | 5.12 | 5.10 | stopped |
| 29 w2 | cost per acquired unit | 4.16 | 4.12 | 4.92 | 4.92 | |
| 29 w2 | completion | 1.00 | 1.00 | 1.00 | 1.00 | |
| 30 w1 | IS | 0.62 | (8 Dec: 4.33) | 3.78 | 3.84 | stopped |
| 30 w1 | cost per acquired unit | 3.88 | (8 Dec: 4.98) | 4.10 | 4.13 | |
| 30 w1 | completion | 0.16 | (8 Dec: 0.626) | 0.914 | 0.918 | |

- **IS minus twap by window:**
  - uz_lt: −0.93 / +0.77 / +3.16.
  - mr_lt: −0.95 / +0.75 / +3.22.
  - adaptive: −0.74 / −0.11 (30 w1 not run in N5).
- IS is not comparable across arms here, because completion differs (Test D lesson). On 29 w1 the new arms look cheaper by IS only because they bought 92-93% of the parent. On 30 w1 twap looks cheapest because it bought 16%.
- **Per acquired unit, uz_lt and mr_lt against twap:**
  - 29 w1: about equal (−0.02 to −0.05 bps).
  - 29 w2: dearer, +0.76.
  - 30 w1: dearer, +0.22 to +0.25.
- **uz_lt and mr_lt are the same to within 0.06 bps everywhere.** The measured waiting risk adds nothing, as pre-registered: the OU variance over the time left is too small to move kappa·tau.
- mr_lt_dd_ad has one window only (29 w1). It is the cheapest per unit there (3.07), but its IS is the worst (5.00). One window, so no reading.
- **The one difference that is large:** on 30 w1 the liquidity-timing arms bought 91-92% of the parent, against twap's 16% and the 8 Dec adaptive arm's 63%. They did it at about 0.2 bps more per unit. This is completion, not cost; it is in-sample and comes from one window.
- **VERDICT:**
  - No N4 arm is cheaper than twap per acquired unit in more than one window.
  - Measured risk is indistinguishable from urgency zero.
  - Nothing is adopted, as the gate requires.
  - Intervals: two days, unequal arms per day, so no day-clustered interval is informative. The n1table bootstrap over windows is in `n5/n5_table.json` (descriptive only).
- **NOT RUN (owner's cuts):**
  - the 30 Oct w2 window;
  - 29 w2 mr_lt_dd_ad, and 30 w1 adaptive and mr_lt_dd_ad;
  - the 3 Dec windows (D3);
  - sensitivity, stress and refill cells.
- Worth a run only if the owner wants the completion finding tested out of sample: twap against uz_lt on the 3 Dec windows, once D3 gives Tokyo the room.

### Added in this order (N5)
- No source files, classes or functions.
- Run wrappers only: `list_n5.txt`, `list_n5_refill.txt`, `queue_n5_mac.sh`, `list_n5_tokyo.txt`, `queue_n5_tokyo.sh`.
- Results: `n5/`.
