# Part C results (order 30 Nov, "Simulator and accounting integrity before any impact-model work"): C1–C4 and the fit-code move

Built on 1 Dec 2026 by the Part C session, as a second writer on disjoint files. Nothing is committed, pushed or sent to the VM. No sweep was re-run (owner).

**2 Dec update (owner's 2 Dec order, item 2): the settings files now carry cross = 0.** The current fit folder is **`fit_2dec/`**. `fit/` (1 Dec) is SUPERSEDED: its settings files carry the measured 0.78 / 0.22, which are same-moment co-movement, not our causal effect. The 2 Dec re-run used the same prep npz and the same pinned inputs. Against `fit/`, the only differences are the two cross keys and the label in each settings file, plus the copy of the settings inside `partc_fit.json`. Every fit, interval and sha256 pin is identical. Both new files load into the core `ImpactConfig`, and the core `curve_rejects` rejects the same two form (a) fits as this fit's own check (a < 0).

Every fitted number below is **EXPLORATORY** and a **PROXY**: it is observational, from public prints with no trader ids. **Every window used is DEBUGGING data only (C1), so no number here is a final score.**

## Status

| Item | Status | Where |
|---|---|---|
| Move the fit code into `src/new_backtest/` | **DONE.** It reproduces the 14 Nov outputs **byte for byte** (4 of 4 files). | `repro/compare.txt` |
| C4: sweep reference, settings per run, repeat test | **DONE.** No sweep re-run. | `c4_sweep_settings_per_run.json`, `tests/test_impact_fit.py` |
| C2: definition of D, validity filter, drop counts | **DONE.** D is recorded with every fit. The filter drops 1 of 214,344 runs. The surviving prep code is not what made the March grids; the moved prep is fixed and reproduces them. | `fit_2dec/partc_fit.json` |
| C1: date register, why 3 days, leakage removed | **DONE.** Date register in the code; the 3-day choice explained (a sourcing mistake); the sigma/V leak removed. | `fit_2dec/partc_fit.json`, section C1 |
| C3: intervals and diagnostics for a, b, δ, Y | **DONE.** Intervals for a, b, δ and Y (Y across windows: none, 3 windows). Every fit is flagged weakly identified. | `fit_2dec/partc_fit.json`, section C3 |
| B3/B4 settings keys | **DONE.** Keys written. Form (a) REJECTED (a = −0.204). | `fit_2dec/impact_overlay_settings_partC*.json` |
| G1 on a frozen copy | **UNCHANGED.** 92 failed + 1 error = 93, the baseline; no new failures, none fixed. 4,427 passed, 4 skipped, 15 xfailed. | `gates/` |

## Test written first

`crypto_MFT_arb_platform/tests/test_impact_fit.py` was written before either module existed.
- **First run, before the modules:** 16 failed, 4 passed (`tests_before_build.log`). The 4 that passed are the C4 walk tests: they pin existing adapter behaviour, so they passed from the start.
- **Fixes during the build:**
  - Two test bugs were fixed. The sweep-script parser now strips a trailing `;`. The crossed-book case is now built mid-message, because the float book repairs a cross at a snapshot.
  - Two tests were added for the C2 finding: the core bits ignore the depth band, and 80 levels of a 0.001-tick book do not reach 10 bps.
- **Now:** 22 passed (`PYTHONPATH=src python3.12 -m pytest tests/test_impact_fit.py`).

## 1. The move (owner, 1 Dec)

| Before (`out/integration/cost/`) | Now | Original kept at |
|---|---|---|
| `impact_lib.py` | `src/new_backtest/impact_fit.py` (shared functions; the random generator is now an argument) | `discarded/v1.18/out_integration_cost/` |
| `impact_fit.py` | `impact_fit.first_fit` (thin caller kept in `out/`) | same |
| `impact_fit_follow.py` | `impact_fit.follow` (thin caller kept; writes NEW files only) | same |
| `cross_venue.py` | `impact_fit.cross_venue` (thin caller kept; **not re-run**) | same |
| `impact_prep.py` | `src/new_backtest/impact_prep.py` (thin caller kept) | same |
| `t1_*`, `t5_*` | **Not moved.** C1–C3 need none of them. `t1_fit.py` fits the walk cost (audit U-2), not the peak. Its per-block sufficient-statistics bootstrap idea is reused in `impact_fit.bootstrap_a/b`, re-implemented for the peak. `t5_sigma.py` runs `t5_split.py`'s text with `exec`, so neither was touched. | — |

**Reproduction, before any change.**
- Run on the pinned 14 Nov grids (`out/integration/cost/impact/data_*.npz`; sha256 in `repro/inputs_and_originals.sha256`).
- The moved code reproduces all four outputs **byte for byte** (`repro/compare.txt`): `impact/impact_fit.json`, `impact/impact_fit_follow.json`, `impact_overlay_settings.json` and `impact_overlay_settings_upper.json`.
- Each entry point starts its own seed-1 generator, matching the separate 14 Nov processes.
- **Which capture file:** `data_capture_2026-10-29.npz` (16:59) and `.before_xt.npz` are identical in all 16 shared arrays. The 16:59 file only adds `tr_xt`, so the first fit (15:22) is reproduced by either.
- **Why this is a reproduction from grids, not from raw data:**
  - the 03-08 slice that the 14 Nov prep read is gone;
  - the 03-01 and 03-11 slices were rewritten on 24 Nov;
  - the 29 Oct recording's files changed on 27 Nov (memory: K3).

  Part C instead re-prepares the three March windows from `data/` (section C2). With the filter off, their arrays equal the 14 Nov arrays.

**Repo hygiene.**
- **Back-up:** `crypto_MFT_arb_platform/_backups/partC_20261201_150604/`.
- **Originals:** copied with `cp -p`, with one MANIFEST line each in `discarded/v1.18/MANIFEST.md`.
- **`impact_lib.py`:** removed from `out/`. Its only importer was `impact_fit_follow.py`, and a copy is in `discarded/`.
- **Thin callers:** they forward to the modules and refuse to overwrite any file.

## C4. The 14 Nov impact sweep (no re-run, owner)

- **The reference is fixed.**
  - `out/integration/cost/run_impact_sweep.sh` now passes `impact_overlay_settings_first_fit.json` (sha256 `72f6eb69…755d`) to all three `--impact` runs.
  - It names the change in its header and says it must not be re-run without the owner.
  - A test pins the reference (`C4SweepScriptReference`).
- **Settings per run:** `c4_sweep_settings_per_run.json`, read from each run's own `session_impact.json`.
  - The three on-runs carry identical settings (`three_on_runs_identical_settings: true`).
  - Every field of the first-fit file matches.
  - The only additions are the `ImpactConfig` defaults for fields the file does not have: `a_bps 0`, `b_bps 0`, `delta 0.5`, `depth_k_bps 5`, `beta 0.5`.
  - All seven runs record seed 7.
- **The repeat test on fake books** (`C4RepeatOnFakeBooks`, through the replay adapter's real taker walk, `QueueAwareVenueAdapter`):
  - The book is asks 100,000 × 0.5, 100,010 × 0.7 and 100,020 × 1.0. Buying 2 gives a total of **200,023** and an average of **100,011.50** (Decimal equality).
  - A second run on a fresh book and adapter is **identical**.
- **Sources of difference between scenarios**, recorded (`c4_sweep_settings_per_run.json`, `sources_of_difference_between_scenarios`):

| Source | Finding |
|---|---|
| Reused book | **No effect.** The walk never writes into the book; our takes live in the adapter. Test: a reused book with a fresh adapter fills identically. |
| Inherited consumption | **Changes the fill.** A reused adapter withholds what it took: the same buy of 2 fills **0.2 at 100,020** (test). Each sweep run was its own process, so nothing was inherited between runs. |
| Seed | Seed 7 in all seven manifests (the config default; `run_day.py` has no seed option). The replay passes it to the latency book and the maker fill model. |
| Event order | Deterministic merge. **The 29 Oct recording changed on 27 Nov**, so a re-run today would not see the 14 Nov inputs. |
| Carried queue state | Lives in one run's adapter and views; none crosses processes. Within a run, impact on/off moves the queue (100 SOL: 414 vs 464 SOL filled). |
| Configuration | Size, gross and participation differ by design. 1,000 and 5,000 SOL fill the same 263.19 SOL (audit P-2): the print limit. |

## C2. The definition of D, and the book-validity filter

**The definition**, recorded with every fit (`impact_fit.depth_definition`, written into `fit_2dec/partc_fit.json` → `definition_of_D`, for both venues):

| Field | Value |
|---|---|
| Exchange, instrument | Bybit linear perpetual, SOLUSDT. Form (a) is Bybit only, because Binance March 2024 is best bid/ask only. |
| Side consumed | The asks for a buy-aggressor run, the bids for a sell-aggressor run. |
| Band | Within k bps of that side's touch, inclusive (k = 10 chosen on SELECT, 14 Nov). |
| Levels read | **March 2024: every level the book holds**, up to its 200-level cap. The capture: the best 80. |
| Reference price | The consumed side's touch. The impact itself is measured against the mid before the run's first print. |
| Time of measurement | The 100 ms grid point at or before the run's first print. Exchange time in March, receive time on the capture (K-9). **The simulator reads depth after the fill (R-5): a different moment.** |
| Units | **D and Q are both in SOL (base units).** |
| Stale, crossed, one-sided, incomplete | Codes 4, 2, 1 and 16 at the grid point (`impact_prep.validity_code`). A one-sided book is never sampled (14 Nov rule). |
| Sequence gaps | **Not checkable:** the March files carry no update ids. |

**Finding: the surviving 14 Nov prep code is not the code that made the March grids.**
- `impact_prep.py` reads the best 80 levels ("10 bps is about 10 levels on SOL"). That was added at 16:54 on 14 Nov, after the March grids (15:11–15:13).
- The March grids' D₁₀ equals the depth over every held level on all 215,962 grid points, on both sides. D₂ and D₅ are the same under either rule.
- On March 2024 Bybit the tick is 0.001, so 10 bps is about 130 ticks. **The 80-level rule would have truncated D₁₀ there:** only 24% of runs were complete, and D_held / D_80 was 1.20 at the median and 1.75 at the 90th percentile (`attempt_80_levels/`, kept and labelled SUPERSEDED).
- The moved `impact_prep` now reads every held level for March (`MARCH_DEPTH_LEVELS = None`) and 80 for the capture.
- With that, the re-prepared March arrays equal the 14 Nov ones **array for array, all three windows** (`reprepared_equals_14_nov: true`).
- **So the 14 Nov fit's D₁₀ was complete.** The held book reaches at least 38 bps from the touch at its 1st percentile, so 100% of runs are complete at k = 2, 5 and 10.
- **The capture's D is not checked for completeness.** It was not re-prepared: its tick is 0.01 (read from print-price steps), so 10 bps is about 10 ticks, and 80 levels (the feed sends 50) probably cover it.
- T1's D₁₀ came from a 200-level book view and is **not checked** for truncation.

**The filter and its drop counts.**
- **The sampler before:** it required only two non-empty sides.
- **The sampler now:** with `--validity` it stores, per grid point, a validity code, the book's age, each side's reach in bps, and D over every held level. Nothing is dropped at the sampler; the fit drops and counts.
- **Which checks apply to which fit:** the book-state bits (one-sided, crossed, stale over 1 s, recovering) apply to every fit. The depth-band bit applies only to form (a), because form (b) and the decay and cross fits never use D.

| Window / venue | Grid points | Invalid points (stale over 1 s / crossed / one-sided / depth band) | Runs before | Runs dropped |
|---|---|---|---|---|
| 03-01 Bybit | 71,985 | 0 / 0 / 0 / 0 | 30,377 | **0** |
| 03-01 Binance | 71,999 | 0 / 0 / 0 / n.a. | 56,346 | **0** |
| 03-08 Bybit | 71,988 | 0 / 0 / 0 / 0 | 11,968 | **0** |
| 03-08 Binance | 71,999 | 8 / 0 / 0 / n.a. | 23,171 | **0** |
| 03-11 Bybit | 71,989 | 0 / 0 / 0 / 0 | 25,464 | **0** |
| 03-11 Binance | 71,999 | 6 / 0 / 0 / n.a. | 47,018 | **1** |

- **Bybit book age** is at most about 0.18 s at the 99.9th percentile.
- **No crossed book is ever seen at a grid time.** The float book repairs a cross on arrival: 12,828, 7,115 and 12,133 repairs on the three days. Those are transient mid-message crosses, counted in the prep logs.
- **So, plainly: the filter drops 1 run of 214,344 on these windows, and changes no fitted number.** The two settings files differ only in their label.
- The filter guards future inputs. It does not change these ones.

## C1. The data split

**Date register.** It is in the code: `impact_fit.DATE_REGISTER`, with `assert_final_score_allowed` refusing any registered day, and it is recorded in every `partc_fit.json`. Every window below has already been examined, so **all of them are DEBUGGING data only** (owner, 30 Nov). No number in this report is a final score.

| Windows | Read by | Use |
|---|---|---|
| SOLUSDT 2024-03-01..07 (TRAIN) | impact fit 14 Nov (03-01 only); T1/T5 14 Nov (all 7); probe and hedge-move pin (03-01..07, v1_2 to v1_18); replays | DEBUGGING ONLY |
| SOLUSDT 2024-03-08..12 (SELECT) | impact fit (03-08, 03-11); T1/T5 (all 5); probe 03-08..11; large-size gaps 15 Nov | DEBUGGING ONLY |
| SOLUSDT 2024-03-13..15 (March HOLDOUT) | T1 and T5, once, 14 Nov (`G_RESULTS.md` line 3; `t1/march_2024-03-13.npz` written 18:26) | DEBUGGING ONLY (spent) |
| SOLUSDT 2026-10-29 capture | impact fit (holdout, first look); follow-up (second look; sigma and V into the settings, K-1); cross_venue; T1; large-size gaps; impact sweep; identity baselines | DEBUGGING ONLY (spent) |
| SOLUSDT 2026-10-30 recording (VM) | the C4 economics runs, 27–29 Nov; Part A B-2 checks | DEBUGGING ONLY (no longer fresh; the audit had proposed it as a holdout) |
| ADAUSDT and MNTUSDT 2026-04-01..13 (odd days), h00 and h13 | T1, 14–15 Nov; spot simulator step 0 | DEBUGGING ONLY |
| 2022-01-05 and 2022-01-13 | the Jan 2022 audit | DEBUGGING ONLY |
| October 2024 | — | Not usable as a book |

The register lists what the cost and impact work and the main replays read. Other ad hoc reads may exist; **a new recording must be checked against this register and the run records before it is called clean.**

**Why only 3 of the 15 March days.**
- `IMPACT_FIT_RULES.md` (14 Nov 15:04) says: "Only these three 2 h slices of SOLUSDT exist locally (out/queue_v2/slices_mar2024) … THERE IS NO MARCH HOLDOUT LOCALLY".
- **That was untrue when written.** Every March 2024 file in `data/bybit` and `data/binance` has a 4 Nov modification time, and that includes 03-13..15.
- Two hours later, the T1/T5 rules (`G_RULES.md`, 17:28) read all 15 days from `data/`.
- The fit looked only at the slice folder made for the queue_v2 runs. That folder held 03-01, 03-08 and 03-11 then; today it holds only 03-01 and 03-11, rewritten on 24 Nov.
- So the choice of days was a sourcing mistake, not a design.

**What the three windows cover.** All three are 00:00–02:00 UTC (the Asian morning); none is at another hour.

| Window | Day | Bybit mid | Move over 2 h | sigma (daily, bps) | Bybit volume, 2 h (SOL) |
|---|---|---|---|---|---|
| 03-01 (TRAIN) | Friday | 125.71–137.48 | **+8.0%** (a sharp rally) | 1,173 | 2.30 M |
| 03-08 (SELECT) | Friday | 143.35–146.71 | +0.6% (quiet) | 485 | 0.62 M |
| 03-11 (SELECT) | Monday | 135.93–144.70 | −4.0% (a sell-off) | 985 | 1.86 M |

TRAIN is a single trending window at more than twice the 29 Oct capture's volatility (547 bps). The settings pool TRAIN and SELECT (against the written rules, K-2). No weekend day, no other hour and no calm trending day is covered.

**The holdout leak is removed.**
- **Before (14 Nov):** the settings took `sigma_daily_bps` and `daily_volume` from the 29 Oct capture on Binance (`follow`; audit K-1 and K-3).
- **Now (`partc`):** sigma and V come from the windows and the venue Y was fitted on: Bybit, 03-01 + 03-08 + 03-11, pooled.
  - `check_sigma_v_source` refuses any other source, and a test checks it.
  - Nothing in `partc` reads the capture.
- This is one change. Y and δ keep the 14 Nov sample (isolated runs, TRAIN + SELECT pooled). The pooling and the venue mixing (phi, tau and cross come from Binance) stay as open items for the owner.

**A clean test waits for a new recording** that no fit, study or replay has read. None is used here.

## C3. Parameter uncertainty (a, b, δ, Y)

**How the intervals were made.**
- 95% block bootstrap: 10-minute blocks, 2,000 resamples, seed 1.
- The whole δ grid (0.2 to 1.5, step 0.01) is refitted in every resample, from per-block sums.
- The sums fit equals the plain grid fit on the full sample (`sums_fit_equals_grid_fit: true`; a unit test checks the same).

**Read every interval knowing what it rests on.**
- TRAIN is **one 2 h window (12 blocks)**, and that window was an **8% rally**. A block bootstrap inside it measures uncertainty within that window only, not across regimes.
- The spread across regimes shows only in Y per window, and **3 windows cannot carry an interval** (none is invented).

| Fit (14 Nov sample) | n | Blocks | Value | 95% interval | Diagnostics | Verdict |
|---|---|---|---|---|---|---|
| Form (a), TRAIN, all Bybit runs | 30,377 | 12 | a = **−0.204**, b = 2.585, δ = 0.34 | a [−0.415, −0.069], b [2.12, 3.27], δ [0.26, 0.43] | a < 0 in **99.9%** of resamples. δ on the grid edge in 0.05%. b fallback 0%. | **REJECTED (owner B3: a < 0), reported as fitted, not clipped.** Weakly identified (12 blocks; the a interval is wider than \|a\|). |
| Form (a), TRAIN + SELECT, isolated | 297 | 36 | a = −0.988, b = 3.215, δ = **0.20** | a [−1.75, −0.17], δ [0.20, 0.22] | δ **on the grid floor** (in 97% of resamples). a < 0 in 98.8%. | **REJECTED (a < 0).** δ not identified inside the grid. |
| Form (b), TRAIN, all runs | 30,377 | 12 | Y = 0.1132, δ = 0.44 | Y [0.092, 0.155], δ [0.41, 0.48] | No edge. | Weakly identified (one window, 12 blocks). |
| **Form (b), TRAIN + SELECT, isolated (the settings' default)** | 297 | 36 | Y = **0.0287**, δ = **0.30** | Y [0.012, 0.113], δ [0.20, 0.45] | δ on the grid edge in 7.6% of resamples. | **Weakly identified:** Y's interval is 3.5 times Y. |
| Form (b), TRAIN + SELECT, all runs (the upper bound) | 67,809 | 36 | Y = 0.422, δ = 0.54 | Y [0.091, 0.997], δ [0.42, 0.60] | No edge. | Weakly identified (Y's interval is 2.1 times Y). |

**Y per window** (at each fit's δ, no interval):

| Window | Isolated runs | All runs |
|---|---|---|
| 03-01 | 0.0251 | 0.345 |
| 03-08 | 0.0422 | 0.347 |
| 03-11 | 0.0301 | 0.547 |

**Sample coverage.**
- **Form (a) TRAIN:**
  - 14,976 buys and 15,401 sells.
  - Q from 1 to 13,784 SOL (median 14.7).
  - Q/D₁₀: median 0.0043, 99th percentile 0.32, max 5.1.
- **Form (b) isolated:**
  - 135 buys and 162 sells.
  - Q from 2.1 to 25,288 SOL (median 310).
  - Q/V: median 1.8e-5, max 1.1e-3.
- Neither form is split by side, volatility, spread or duration (K-8, unchanged).

**The other parameters in the settings** (14 Nov intervals, recomputed, isolated runs):
- **Binance φ = 1.12** [−0.25, 2.49]: **clipped to 1** in the settings.
- **Bybit φ = 0.66** [−1.87, 4.03].
- **Binance τ = 3.5 s.** **Bybit τ = 200 s: on the grid edge, not identified** (fitted to 2 horizons).
- **Cross coefficients:** Bybit→Binance 0.78 [0.62, 0.94]; Binance→Bybit 0.22 [0.16, 0.32]. These are contemporaneous co-movement, not a causal transfer (T-4). **They are NOT in the settings (owner 2 Dec, item 2):** the settings carry 0 for both, and the values above are for a labelled sensitivity case only.

**What we can and cannot say.**
- A change in δ between fits (0.30, 0.34, 0.44, 0.54) **is not, on its own, evidence of a regime change.** The intervals overlap, or δ sits on the grid edge.
- No interval was invented: Y across windows and τ have none.

## B3/B4: the settings for the build session

**Files:** `fit_2dec/impact_overlay_settings_partC.json` (the validity filter on) and `fit_2dec/impact_overlay_settings_partC_unfiltered.json` (the `fit/` copies are superseded). They are numerically identical (C2). They are new files; nothing was overwritten.

| Key | Value | Note |
|---|---|---|
| `form` | `volume` (form b) | Form (a) is REJECTED (a < 0). |
| `y`, `delta_volume` | 0.02873, 0.30 | Unchanged from 14 Nov (the isolated runs, TRAIN + SELECT pooled: K-2 open). |
| `sigma_daily_bps`, `daily_volume` | **940.1, 19.10 M** | **C1: Bybit, from the same three windows Y was fitted on.** 14 Nov: 546.8 and 37.35 M, from the capture. |
| `permanent_fraction`, `tau_s` | 1.0 (clipped from 1.12), 3.5 | Unchanged. |
| `cross_bybit_to_binance`, `cross_binance_to_bybit` | **0, 0** | Owner 2 Dec, item 2: until a causal estimate exists, a Level 3 run uses 0 unless it is a labelled sensitivity case. The measured 0.78 / 0.22 (same-moment co-movement, not causal) stay in `partc_fit.json` → `cross_isolated`. The label says so. 14 Nov: 0.247 / 0.16. |
| `calibrated_q_over_d_range` | [4.86e-5, 5.10] | The form (a) TRAIN sample. Form (a) is REJECTED, so no curve may use this range; it is kept only to fill the key. |
| `calibrated_q_over_v_range` | **[7.61e-8, 1.13e-3]** | The form (b) sample: **the guard that matters.** |
| `calibrated_q_max_base` | 25,288.4 SOL | The largest isolated run in the form (b) sample. |
| `out_of_range` | `warn` | |

**Effect of the C1 change alone.**
- The peak of form (b) is Y × σ × (Q/V)^δ. At δ = 0.30 the new σ and V give about **2.1 times** the 14 Nov default peak at every size: σ is ×1.72 and (1/V)^0.3 is ×1.22.
- EXPLORATORY. Not run in any replay.

## Files created or changed
- **Created:** `crypto_MFT_arb_platform/src/new_backtest/impact_fit.py` and `impact_prep.py` (2 modules), `crypto_MFT_arb_platform/tests/test_impact_fit.py`, `out/integration/cost/run_partc_fit.sh`, `discarded/v1.18/out_integration_cost/` (6 originals), and everything under this folder.
- **Changed:** `out/integration/cost/{impact_fit,impact_fit_follow,cross_venue,impact_prep}.py` (now thin callers), `out/integration/cost/run_impact_sweep.sh` (C4 reference), and `discarded/v1.18/MANIFEST.md` (new section).
- **Changed 2 Dec (item 2):** `impact_fit.py` (`settings_cross`, `cross_label`, `CROSS_RULE`), `tests/test_impact_fit.py` (one test added, 23 pass), `out/integration/cost/run_partc_fit.sh` (writes to `fit_2dec/`). Backup: `crypto_MFT_arb_platform/_backups/partC_cross0_*`.
- **Removed from `out/`:** `impact_lib.py` (a copy is in `discarded/`).
- **Not changed, on purpose:** `out/integration/cost/impact_overlay_settings_first_fit.json` (cross 0.247 / 0.16). It records what the 30 Nov sweep used. A re-run of `run_impact_sweep.sh` would carry non-zero cross unless the build session's run-time rule stops it.
- **Not touched:** the core, `session_replay.py`, `batch_backtest.py`, `profiles.py`, `backtester.py`, every existing test, every profile, and `data/` (read only).

## Not checked, and runs skipped
- **G1 (1 Dec, before the 2 Dec cross change):** run on a frozen copy with `gates/run_g1_frozen.sh`. The results go to `gates/g1_pytest.log` and `gates/g1_compare.txt` (baseline 93). **Result:** 92 failed + 1 error = 93, equal to the baseline; 0 new failures and 0 no longer failing (`g1_compare.txt`). 4,427 passed, 4 skipped, 15 xfailed, in 15 min 52 s. The frozen copy includes the build session's uncommitted core edits (`gates/frozen_core_status.txt`).
- **Skipped (owner):** the sweep re-run.
- **Not run:** `cross_venue` (moved only). The capture prep was not re-run (the recording changed on 27 Nov).
- **Not checked:** the capture's D completeness; T1's D₁₀ for truncation; sequence gaps (no ids in the files).
- **No refit** on more days, and no k re-selection (that is the owner's decision; the 14 Nov k choice compared complete D at all k).
- **Nothing is committed.**


