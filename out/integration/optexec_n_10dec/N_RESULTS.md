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
- Results: NOT YET (the runs are in progress).

## Not done in this batch, and why
- ~~N3~~ **DONE, except the held-out test (10 Dec)**. See `n3/N3_RESULTS.md`; the tables are pinned in `n3/n3_pins.json`. Data split: fit on 29 Oct (with its CRITICAL catalog flags), selection on 30 Oct; the held-out test is NOT RUN until D3. Every number is OBSERVATIONAL. Results:
  - **a. Binance depth form:** the free form is rejected (a < 0). With a = 0: b = 2.90 [2.07, 3.96], δ = 0.44 [0.40, 0.48]. The average cost paid is 0.18 bps at 100 SOL and 0.36 bps at 500 SOL.
  - **b. Delay drift** after a Bybit print at our quote (Binance mid): 0.23 bps at 0.1 s, 0.83 at 1 s and 1.00 at 10 s. The curve is concave, so any rate holds only for its window. The cost-chain cut conditioned on simulated fills has n = 97 and is INSUFFICIENT.
  - **c. Gap decay:** half-life 9.6 s [3.4, 15.6] in 1 s bins and 12.0 s in 5 s bins.
  - **d. Binance depth reversion:** half-life 3.6–3.9 s at 2 bps and 8.6–11 s at 5 bps.
  - **e. L2 depth persistence:** arrival depth over decision depth p05 = 0.82 at 2 bps. The survival-scaled depth is NOT calibrated (1.01–1.26).
  - **f. Cross-venue response:** Bybit follows a Binance run by 0.44 at once and 0.90 by 60 s.
  - **g. Own refill:** NOT IDENTIFIED from public sweeps, because withdrawal and price motion dominate. `own_refill_tau` stays 3.5 s ASSUMED.
  - **h. δ:** Binance 0.44 [0.40, 0.48]; Bybit 0.22 [0.20, 0.25], with the lower end not identified.
  - **Process breach:** three additions (`bootstrap_power`, the `refill_tau` range guard, the `depth_reversion` censoring keys) were coded before their reuse notes were written. The results file says so.
  - **Owner decisions listed, not built:** a redesign of the refill measure; spread regimes in ticks rather than bps; a bucket of its own for zero volatility.
  - Gates: `test_impact_fit` 80 passed (65 before), v1_18 3-hour identity 26/26, G0 PASS. No replay code imports these modules.
- N4 controller corrections: core edits. Another session ([Build the six remaining SOR items]) holds the core now, and the rule is one editor at a time.
- N5: waits on N4.
- N6: needs at least three fit days and two held-out days; none recorded.
- ~~N7~~ **DONE (10 Dec):** core 1ebf32a, outer 88049f0.
  - `metrics.COST_DICTIONARY` gains the N1 parent rows and the N2 hedge rows, each under a v2 framework heading. Labels only; no reader in the replay path.
  - The doc text corrects Tier 2 to "peak mid move".
  - `docs/metric_dictionary.md` is regenerated.
  - Gates: 50 targeted tests pass, the v1_18 3-hour identity is 26/26 equal (on a frozen core 33028e1 plus this file, without the other session's uncommitted files), and G0 PASSES.
  - Reuse: EXISTS `metrics.COST_DICTIONARY`, `FRAMEWORK_HEADING_OF` and `cost_dictionary_markdown` (owner, 6 Dec). CHANGE: rows and headings added. NEW: none.

## Added in this order
- New files:
  - `out/integration/optexec_n_10dec/{N2_PREREGISTRATION.md, run_n2.sh, queue_n2_tokyo.sh, list_n2.txt, N_RESULTS.md}`: the pre-registration, run wrappers and this results file;
  - `out/integration/tokyo_d2_10dec/{d2_pack_tokyo.sh, d2_verify.py, d2_finish_tokyo.sh, d2_copy_mac.sh, d2_batch_mac.sh, MANIFEST.md}`: the D2 disk procedure (wrappers) and its manifest;
  - `crypto_MFT_arb_platform/data/margin_tiers/*`: the D1 pinned table (owner-approved download).
- Also new: `optexec_n_10dec/list_n2e.txt` (the extension E list), and a `s<seconds>` window case in `sor_ems_build_7dec/step8b/run_step8b.sh` (a wrapper; w1 and w2 are unchanged).
- New classes: none.
- New functions: in `s3_report.py`, `_jl`, `_sgn`, `recording_dir`, `book_mids_at`, `n1_needs`, `n1_run`, `n1_fill_reconcile`, `n1_main`, `n1_table`: the N1 re-measure. Also `n2_events`, `n2_run`, `n2_main`: the N2 per-hedge measure (whole-size impact, extra-unhedged-time cost and fees per hedge, against the raw mid). No existing function measures per-parent IS against the raw mid with both legs marked.
