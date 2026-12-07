# Step 6. Phase 2b: the arrival-cost table, fitted on one day and checked on held-out days

Core commit: f5c69f7 (unchanged by this step). Outer commit: the commit that adds this file. Profile: v1_20 (the in-sample day before the 7 Dec pin; the 30 Oct held-out day on the PINNED v1_20; replay only), v1_21 TEST (the three-venue 3 Dec held-out day, after the same fee change). Switches on, per run only: `execution.hedge.cost_estimate=record` with `execution.hedge.cost_table`, `venue_state.ofi_window_s=1`. Data window: fit 29 Oct 2026; held out 30 Oct 2026 and 3 Dec 2026. Host: Mac (the fit, the in-sample check); Tokyo (the held-out replays; the Singapore host cannot be reached).

All figures EXPLORATORY. The table is fitted from recorded public books and prints, never from simulated fills. The check on held-out days compares it with SIMULATED hedge fills (a replay): say so wherever a coverage figure is quoted.

## Reuse note (written before any code)

Owner, 7 Dec 2026, to the question "May I add one new function to build Step 6 samples from recorded hedge-venue books?": "Yes, add it".

**What the table must predict.** Step 5 compares the table's p50, p75 and p95 with the cost chain's `routing_drift_bps` of each hedge child: `sgn x (H2 - H3) / P x 10,000`, where H2 is the hedge venue's price for the child's size (the VWAP of the levels on the side the hedge hits) when the hedge intent is created, H3 the same when the order arrives, P the maker fill price, and sgn +1 for a maker buy. A sample for the fit must be that same quantity.

**EXISTS** (searched `src/` for `fit_dynamic_cap_table`, `arrival`, `routing_drift`, `iter_recorded_events`, `_vwap_levels`, `validity_code`; `out/` for earlier fits):

| Job | Where |
|---|---|
| The fit itself: nearest-rank p50, p75, p95 per (venue, size, regime), INSUFFICIENT below a sample count | `ems/layer.fit_dynamic_cap_table(arrival=)` (Step 5b) |
| Reading the table with its sha256, the lookup, the stale rule | `ems/layer.load_dynamic_cap_table(arrival_only=True)`, `DynamicCapTable.row_for(venue=)` (Step 5c) |
| The estimate on each hedge and the calibration block (coverage by venue, size band and regime, the 93% to 97% on 456 samples rule) | `execution.hedge.cost_estimate record`, `metrics.prediction_calibration` (Step 5d to 5f) |
| Walking a recorded session through the replay's own float view books | `new_backtest/impact_prep.prep_capture` |
| The VWAP of a list of levels for a size (the cost chain's own helper) | `metrics._vwap_levels` |
| Whether a book is usable at a moment | `impact_prep.validity_code` |
| The nearest earlier fit | `out/integration/phase3_gaps_25nov/c1_fit/measure_moves.py` (25 Nov): the touch move over a delay on a time grid, as a script in `out/`. It measures the touch, not a size, on a grid, not at a maker fill, and its logic sits in `out/`, which the rules no longer allow. Not reused. |
| A builder of arrival samples from a recording | none |

**CHANGE:**

- `impact_prep.prep_capture`: one optional argument `observer` (default None: nothing changes). It is called with each recorded event before the event is applied to the books. This lets the new function use the one existing loop that walks a recording, so no second copy of that loop is written.
- `impact_prep` command line: a subcommand `arrival-table` that calls the new function and `fit_dynamic_cap_table`, and writes the table as a NEW file (never over an existing one).

**NEW (the one function the owner approved):** `impact_prep.arrival_samples(session_dir, sizes, delay_s, maker=, hedge=, day=)`.

- One decision per public print on the maker venue. A taker sell there is a resting buy filled, so the hedge sells on the hedge venue; a taker buy is the mirror. Prints of one side received at the same instant count once (one taker order).
- H2 = the hedge venue's VWAP for the size on the side the hedge hits, at the print's receive time. H3 = the same `delay_s` later, from the book as it stood then. Sample = `sgn x (H2 - H3) / P x 10,000` with P the print's price. The sign is kept: a favourable move is negative.
- A sample is kept only when the hedge book is valid at both moments and can fill the size at both. Everything else is counted by reason and never filled in.
- Why at maker prints and not on a time grid: a hedge always follows a maker fill, and the hedge venue tends to move the same way as the print that filled us. A time grid would leave that out.
- Why a new function: nothing builds these samples. Fitting from a replay's own hedge fills would train on the simulator's fills, which the rules forbid.

**Stated limits of the design, before any number:**

1. `delay_s` is one number. The replay draws each hedge's delay from the latency preset. The table uses the preset's entry latency. (Corrected after the note was written: the note first named the `singapore` preset, 40 ms. v1_20 runs with `tokyo_host_measured`, Binance entry 5 ms and jitter 3 ms, ASSUMED, and the table is fitted at 5 ms. See 6.2.)
2. The decision moment is a public print's receive time. A real hedge decision comes after the private fill message and the strategy's own processing.
3. Regime: `all` only. The hedge path has no regime provider (stated in Step 5).
4. Every public print is treated as if it had filled us. Our own queue position is not in it.

## 6.1 The recorded days and the split

| Day | Venues | Recorded span | Known gaps and quality | Use |
|---|---|---|---|---|
| 29 Oct 2026 | Bybit, Binance | 14.05 h | recording quality REJECTED for recorder backlog (6 Dec finding: prints reach the host later from Binance than from Bybit); book valid on 99.7% and 99.6% of the 100 ms grid | FIT |
| 30 Oct 2026 | Bybit, Binance | 24.0 h | one feed gap 00:18:45 to 00:20:08 UTC (28 Nov finding); book valid on 99.9% and 99.8% of the grid | HELD OUT |
| 2 to 3 Dec 2026 | Bybit, Binance, OKX | 22.4 h | the recorder stalls about 0.75 s at each file rotation (6 Dec finding) | HELD OUT |

The fit day comes first and both held-out days are later. No day is in both. There is one fit day, so the table cannot be checked for stability across fit days.

## 6.2 The fit (Mac, 7 Dec)

`impact_prep arrival-table` on the 29 Oct recording (wrapper `step6_fit/run_fit.sh`). Table: `crypto_MFT_arb_platform/config/arrival_cost_table_2026-10-29_5ms.json`, sha256 `4e3baf5f579d626f…`.

Delay: 5 ms. It is the entry latency to Binance of the latency preset v1_20 runs with (`tokyo_host_measured`: 5 ms, jitter 3 ms, ASSUMED, not measured on mainnet). In an existing v1_20 replay of 29 Oct at 100 SOL (`out/integration/v1_20_lot_floor_7dec/before_100`, 97 hedge children) the median time from hedge intent to arrival is 5.2 ms, and 14 of the 97 took more than 20 ms (up to 518 ms).

| | Count |
|---|---|
| Decisions (maker-venue print messages, by side) | 153,130 |
| Dropped: hedge book not valid at the decision | 10,133 |
| Dropped: hedge book not valid at arrival | 40 |
| Dropped: size not fillable (at the decision or at arrival) | 0 |
| Dropped: no data after the decision | 0 |
| Kept, per size | 142,957 |

| Venue | Size up to (SOL) | Regime | Samples | p50 (bps) | p75 (bps) | p95 (bps) | Cell |
|---|---|---|---|---|---|---|---|
| Binance | 1 | all | 142,957 | 0.0 | 0.0 | 0.0 | FITTED |
| Binance | 5 | all | 142,957 | 0.0 | 0.0 | 0.0 | FITTED |
| Binance | 20 | all | 142,957 | 0.0 | 0.0 | 0.0 | FITTED |
| Binance | 100 | all | 142,957 | 0.0 | 0.0 | 0.0 | FITTED |
| Binance | 500 | all | 142,957 | 0.0 | 0.0 | 0.0 | FITTED |

No cell is insufficient. Every quantile is zero.

**What that means.** In at least 95% of the samples the recorded Binance book does not change in the 5 ms after a Bybit print, at any size up to 500 SOL. The table therefore predicts "no arrival cost" up to p95. That is a true statement about a 5 ms delay on this recording. It is also why the table is unlikely to pass the held-out check: in the existing replay above, 83 of 97 hedge children had zero routing drift and the other 14 (the slow ones) had a drift against us, up to 11.3 bps. A table built on one fixed 5 ms delay cannot cover children that arrive 250 to 500 ms later. Nothing was adjusted to change this.

**Delay sensitivity** (`step6_fit/sensitivity.py`, Mac, 7 Dec; the same samples at four delays; a report beside the table, read by no run, and no table is written from it; Binance, regime `all`; bps, positive = against us):

| Delay | Size up to (SOL) | Samples | Zero | Against us | Mean | p50 | p75 | p95 | p99 | p99.9 | Max |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 ms | 1 | 142,957 | 96.0% | 3.1% | 0.031 | 0.00 | 0.00 | 0.00 | 1.96 | 4.10 | 12.34 |
| 5 ms | 100 | 142,957 | 95.8% | 3.2% | 0.031 | 0.00 | 0.00 | 0.00 | 1.95 | 4.10 | 12.34 |
| 5 ms | 500 | 142,957 | 94.7% | 3.9% | 0.033 | 0.00 | 0.00 | 0.00 | 1.80 | 4.13 | 12.34 |
| 40 ms | 1 | 142,760 | 82.2% | 14.2% | 0.167 | 0.00 | 0.00 | 1.96 | 3.11 | 8.21 | 15.34 |
| 40 ms | 100 | 142,760 | 81.0% | 15.1% | 0.171 | 0.00 | 0.00 | 1.95 | 3.12 | 7.82 | 15.42 |
| 40 ms | 500 | 142,760 | 75.1% | 18.8% | 0.180 | 0.00 | 0.00 | 1.80 | 3.32 | 8.12 | 15.63 |
| 250 ms | 1 | 141,931 | 50.7% | 38.9% | 0.550 | 0.00 | 1.03 | 3.11 | 6.18 | 11.33 | 17.94 |
| 250 ms | 100 | 141,931 | 48.8% | 40.2% | 0.550 | 0.00 | 1.03 | 3.11 | 6.18 | 11.34 | 17.94 |
| 250 ms | 500 | 141,931 | 37.6% | 46.6% | 0.546 | 0.00 | 1.05 | 3.26 | 6.11 | 11.29 | 18.08 |
| 500 ms | 1 | 141,313 | 40.7% | 44.7% | 0.680 | 0.00 | 1.96 | 4.15 | 7.26 | 13.45 | 17.94 |
| 500 ms | 100 | 141,313 | 39.3% | 45.5% | 0.678 | 0.00 | 1.95 | 4.15 | 7.28 | 13.51 | 18.40 |
| 500 ms | 500 | 141,313 | 29.8% | 50.6% | 0.663 | 0.02 | 1.67 | 4.26 | 7.59 | 13.64 | 19.98 |

Sizes 5 and 20 are within 0.01 bps of size 1 at every quantile and are left out of the table (they are in the JSON). Dropped for a book not valid at arrival: 5 ms 40, 40 ms 237, 250 ms 1,064, 500 ms 1,681; at the decision 10,133 at every delay.

**What it shows.** The p95 grows with the delay: 0.00 bps at 5 ms, 1.96 at 40 ms, 3.11 at 250 ms, 4.15 at 500 ms. The share of samples against us is larger than the share in our favour at every delay, and the mean is positive (0.03 bps at 5 ms, 0.68 at 500 ms): after a Bybit print the Binance book tends to move the same way, which is the cost a late hedge pays. Size hardly matters up to 100 SOL. At 500 SOL more samples move at all, because a deeper fill reaches levels that change more often. A replay hedge child whose arrival takes 250 to 500 ms faces a p95 of 3 to 4 bps, while the 5 ms table predicts 0. This is the gap named in limit 1. It is a fact about the table, not a reason to refit it: no delay was chosen from these numbers.

## 6.2b In-sample check (29 Oct, the fit day; Mac, 7 Dec): NOT an acceptance test

Run: `step6_fit/run_insample.sh` on the gate tree of this step (outer f6d7955 / core f5c69f7 plus the Step 6 files). v1_20, 29 Oct full recording, 100 SOL clip (500 SOL gross, 25,000 USDT per venue), funding files of 29 Oct, `execution.hedge.cost_estimate=record` with the 29 Oct table, `venue_state.ofi_window_s=1`. Wall time 2,843 s. Run once (an in-sample check needs no hash pair). SIMULATED fills, EXPLORATORY.

| | Figure |
|---|---|
| Orders, fills, signals | 270, 221, 114 |
| Hedge chains | 110, all closed (HEDGED then RECONCILED); 15 hedge sends rejected and retried; none over the 2 s deadline |
| Hedge children in the cost chain (calibration samples) | 97, every one with a prediction (confidence `fitted`) |
| Decision-to-arrival delay | median 5.24 ms, mean 68.6 ms, max 518 ms; 14 children over 20 ms |
| Routing drift (realised) | 0.0 bps in 83 children, against us in 14, none in our favour; mean 1.46, p95 11.28, max 11.28 |
| p95 coverage, all 97 children | 83 of 97 = 85.6% (band 93 to 97%) |

Coverage per cell (regime `all`; the replay also cuts each cell by its own liquidity, spread and volatility labels, which are in the run's lifecycle report; the table itself has regime `all` only):

| Venue | Size up to (SOL) | Samples | p50 / p75 / p95 coverage | Mean error (bps) | Acceptance |
|---|---|---|---|---|---|
| Binance | 1 | 39 | 89.7% / 89.7% / 89.7% | 0.75 | insufficient |
| Binance | 5 | 2 | 100% / 100% / 100% | 0.00 | insufficient |
| Binance | 20 | 27 | 63.0% / 63.0% / 63.0% | 4.18 | insufficient |
| Binance | 100 | 29 | 100% / 100% / 100% | 0.00 | insufficient |

The three coverages are equal in every cell because the table's three quantiles are all 0.0: a child is covered at every quantile when its drift is zero and at none when it is not. Every cell is insufficient (largest 39 samples against 456). On the size-20 cell the misses sit in the replay's `liquidity:mid` label (10 of 10 missed, mean error 11.3 bps); the 1-SOL cell's four misses are also all in `liquidity:mid`. The split by arrival delay is clean: all 14 missed children arrived 256 to 518 ms after the hedge decision (H3 time less H2 time in the cost chain), and all 83 covered children within 9.7 ms.

**Reading.** Even on the day the table was fitted on, p95 coverage is 85.6%, below the band. The table is right about what it measures (a hedge that arrives 5 ms after the decision almost never meets a changed Binance book) and wrong about what the replay does: 14 of 97 children arrive 20 to 518 ms late, and those carry all of the drift (see the sensitivity above: p95 3.1 bps at 250 ms, 4.2 at 500 ms). The held-out days cannot do better on this design; they are run because the step requires them and to report the errors by venue, size and regime.

**Record mode changes no decision.** Against the existing v1_20 run of the same day and size (`out/integration/v1_20_lot_floor_7dec/before_100`, estimate off): `session_orders.jsonl` and `session_signals.jsonl` are byte-identical; the fills and decision events are identical except `ledger_event_id` (renumbered because this run books 110 more record events, `HEDGE_CHAIN_BOOK_COST`); the intent journal differs only in `estimate.hedge_cost` (the recorded prediction); the route decisions differ only in the settings hash and the hash chain built on it. So the two runs' decision hashes differ (`ed3922cd…` here, `10d433a4…` there) only through the record itself.

## 6.3 and 6.4 The held-out days, on the PINNED v1_20: 30 Oct DONE, 3 Dec DONE

Owner 7 Dec: "Yes, rerun the held-out days on pinned v1_20". v1_20 was pinned on 7 Dec at outer 8f4e728 with the Bybit Supreme fee tier and `maker.fill_lot_floor` (the fee feeds the edge gate, so decisions differ from the earlier v1_20).

- **Superseded:** the first held-out queue (Tokyo folder `cmft_step6_20261207T071644`, outer a5d80d8, v1_20 and v1_21 before the pin) was stopped at 09:45 UTC after about 2.5 hours (rc 143 on three arms; the fourth had not started). Partial outputs, not results; the folder holds `SUPERSEDED.txt` and is kept.
- **Running:** Tokyo folder `cmft_step6p_20261207T094606`, frozen archive of outer a04351d (pinned v1_20, these tables) / core f5c69f7. 30 Oct on v1_20 and the three-venue 3 Dec day on v1_21 TEST (same fee change), each twice for equal decision hashes, 100 SOL clip, `execution.hedge.cost_estimate=record` with the replay-delay table (6.6; the only table whose p95 is not 0, so the replay's regime cuts are the informative ones). Both 2-minute dry runs passed (rc 0, reconciled). Queue started 09:48 UTC behind the host cap of 8 replays.
- **Slots freed** (owner 7 Dec: "Yes, stop them"): at 09:57 UTC the pre-pin Step 2 queue (`cmft_step2_20261207T052812`) and Step 8a queue (`cmft_step8_20261207T062015`) were stopped with their running arms (Step 2: out_29_on_1f, on_1b, on_3, p_off; Step 8a: out_29_thin_book_fixed, out_29_stressed_fixed; rc 143). Kept, with `SUPERSEDED.txt` in each folder: Step 2's four finished pre-pin arms (out_29_off, all_on, on_1c, on_1e; rc 0) and Step 8a's two fast-move threshold files (fast_move_29.json, fast_move_30.json: measurements of the recordings, still usable). Step 4 (out_step4_r1, r2, three-venue 3 Dec) was NOT stopped. All four held-out replays started at 09:57 to 09:58 UTC; six replays then shared the 8 vCPUs.
- **Requeued** (owner 7 Dec: "Yes, after held-out"): Step 2 and Step 8a on the pinned v1_20 wait on Tokyo for this queue's `all.done` (folders and arms in `STEP2_STEP8A_RESULTS.md`). By 17:15 UTC both 30 Oct held-out replays and both Step 4 replays had ended with rc 0.
- The other two tables are scored on the same runs offline (6.8), which is valid because the estimate is record only. Coverage is reported per row and per distinct hedge order.
- The fit day's tables were fitted with delays from the pre-pin in-sample run (the latency preset and the retry rule did not change at the pin; the fee did). Not refitted.

### 30 Oct (held-out day 1), v1_20 pinned: DONE 7 Dec 17:07 UTC

- **Runs:** r1 and r2, both rc 0, economics gate PASS with 0 failures. Decision hashes EQUAL (`37da5aed…`).
  - 735 orders, 293 fills, 152 hedge chains, 0 over the 2 s deadline, 1 residual-limit breach.
  - Equity at book mids +0.616 USDT (EXPLORATORY, 100 SOL clip, Bybit Supreme 0 / 3.0 bps, Binance VIP 9 0 / 1.7 bps).
- **Files** in `step6_tokyo/heldout_pinned/`: `collect_30oct.json`, `calibration_30oct_r1.json` and `_r2.json` (the replay's own block with regime cuts; r1 and r2 byte-identical), `score_30_r1.json` and `_r2.json` (offline, all three tables, per row and per distinct hedge order).
- **Hedge sends:** 140 cost-chain rows, 30 distinct hedge orders, 15 hedge sends rejected in the run.

**The three tables score the same.** The 5 ms table (p95 0.0), the replay-delay table (p95 1.04 bps, 1.36 at 500) and the reject-rule table (p95 0.0) give identical coverage. Every miss realised more than 1.36 bps, and every hit realised 0 or less, so the tables' small differences never decide a sample.

Coverage of p95 by size band, regime "all", all Binance:

| Size band (SOL) | Rows | p95 coverage (rows) | Distinct hedge orders | p95 coverage (orders) | Acceptance |
|---|---|---|---|---|---|
| up to 1 | 23 | 91.3% | 9 | 77.8% | insufficient |
| up to 5 | 58 | 100% | 8 | 100% | insufficient |
| up to 20 | 43 | 93.0% | 9 | 77.8% | insufficient |
| up to 100 | 16 | 81.3% | 4 | 75.0% | insufficient |
| **all** | **140** | **94.3%** (132) | **30** | **83.3%** (25) | no cell has 456 |

- **p50 and p75** have the same coverage as p95 in every cell, because all three quantiles of these tables are equal in each cell (0.0, or 1.04/1.36).
- **By hedge send** (offline label from the run's safety events):
  - after_reject: 3 rows (1 order) at up to 100 SOL. Coverage 0%, mean error 10.5 bps.
  - first_fill: 137 rows. At up to 100 SOL, first_fill coverage is 100%. The misses at 1 and 20 SOL are first sends that still drifted.
- **By the replay's regime cuts** (per row), for example:
  - up to 20 SOL: volatility high 88.5% (26 rows), volatility low 100% (17);
  - up to 1 SOL: volatility low 80% (5), high 94.4% (18).
  - Every cut is insufficient; the full list is in `calibration_30oct_r1.json`.
- **Reading:**
  - Per row, the day's total (94.3%) falls inside the 93–97% band. That is an accident of counting: per distinct hedge order it is 83.3%, below the band, as on the fit day (89.5%).
  - Every cell is far below 456 samples, so no cell passes or fails: all are INSUFFICIENT.
  - The misses are the slow hedges: a rejected first send, or a long decision-to-arrival delay. As in 6.2b, nothing was tuned.

### 3 Dec three-venue (held-out day 2), v1_21 TEST: DONE 7 Dec 21:35 UTC

**Runs:**
- r1 and r2, both rc 0, economics gate PASS with 0 failures.
- Decision hashes EQUAL (`af2c6e98…`).
- 715 orders, 391 fills, 194 hedge chains: 193 hedged, 1 unwound, 0 opened twice, 0 over the 2 s deadline, 0 open at the end.
- 4 hedge sends rejected. 1 residual-limit breach: 3.39 SOL for 28 ms.
- Net position at the end: 0.002 SOL (dust).
- Equity at book mids: +10.95 USDT. EXPLORATORY: 100 SOL clip, Bybit Supreme 0 / 3.0 bps, Binance VIP 9 0 / 1.7 bps, OKX fee ASSUMED.

**Full-book cost record:**
- 194 rows, each over two venues.
- 0 refusals, 0 rows with an unfilled remainder.
- Consumed depth above displayed depth: 0.

**Files** in `step6_tokyo/heldout_pinned/`:
- `collect_3dec.json`: aggregates.
- `calibration_3dec_r1.json` and `_r2.json`: the replay's own block, with regime cuts; r1 and r2 are byte-identical.
- `score_3dec_r1.json` and `_r2.json`: offline, all three tables; equal apart from the run name.

**Hedges on another venue:**
- One cost-chain row (one hedge order) went to OKX. The tables were fitted on Binance only, so it has no cell.
- The replay's block counts it as `without_prediction` (1 of 171). The offline scorer counts it apart (`rows_on_other_venues_not_scored`) and does not score it.
- To allow that, `step6_fit/score_offline.py` now counts a non-Binance row apart instead of stopping on it. On 30 Oct every row is Binance, so that day's scores are unchanged.

**Confidence label:** every prediction in the replay's block is labelled `stale`. The table's fit data ends on 29 Oct, more than its stated maximum age before 3 Dec. Record only, as designed: a stale estimate cannot loosen any limit.

| Table | p95 coverage, rows (170 Binance rows) | p95 coverage, distinct hedge orders (42) |
|---|---|---|
| 5 ms (`..._5ms.json`, every quantile 0.0) | 159 of 170 = 93.5% | 38 of 42 = 90.5% |
| replay delays (`..._replay_delays.json`, p95 1.04 / 1.36 bps) | 166 of 170 = 97.6% | 39 of 42 = 92.9% |
| rejection rule (`..._reject_rule.json`, all 0.0) | 159 of 170 = 93.5% | 38 of 42 = 90.5% |

By size band (rows; the 5 ms and rejection-rule tables, then the replay-delay table where it differs):

| Size up to (SOL) | Rows | p95 coverage | Mean error (bps) | Orders | p95 coverage (orders) | Acceptance |
|---|---|---|---|---|---|---|
| 1 | 35 | 100% | 0.00 | 8 | 100% | insufficient |
| 5 | 18 | 83.3% | 1.03 | 12 | 83.3% | insufficient |
| 20 | 90 | 91.1% (replay delays 98.9%) | 0.06 | 9 | 77.8% (replay delays 88.9%) | insufficient |
| 100 | 27 | 100% | 0.00 | 13 | 100% | insufficient |

- **After a rejection:** 3 rows (2 orders), all missed (8.52 and 1.53 bps). The first sends that filled carry almost all of the coverage. This is the same pattern as 29 and 30 Oct: the misses are slow or retried hedges.
- **Regime cuts** (the replay's block): every cut is insufficient. The largest is the up-to-20 SOL cell at `spread:high`, with 90 rows.
- **The replay-delay table** is the only one that differs on this day. It covers 7 more rows in the 20 SOL band, where the drift was between 0 and 1.04 bps. It is still below 456 samples in every cell.

### 6.9 Both held-out days together (Phase 2 exit)

| Day | Table | p95 coverage, rows | p95 coverage, distinct hedge orders | Largest cell (rows) |
|---|---|---|---|---|
| 30 Oct | all three (equal) | see the size table above (81.3% to 100% by band) | 75.0% to 100% by band | 58 |
| 3 Dec | 5 ms / rejection rule | 93.5% | 90.5% | 90 |
| 3 Dec | replay delays | 97.6% | 92.9% | 90 |

**GATE (Phase 2 exit): NOT MET (INSUFFICIENT).**
- No cell on either held-out day reaches 456 samples. The largest has 90 rows, or 13 distinct hedge orders.
- So no cell can pass or fail under the stated rule.
- The overall figures fall inside the 93% to 97% band on 3 Dec for two tables, counted by rows. Counted by distinct hedge orders they do not. Neither count is an acceptance under the rule.
- Nothing was adjusted to make a cell pass.
- Simulated hedge fills.

## 6.5 Order-flow imbalance: its same-window relation to the price move, and the next window

Only read; nothing new was run for this item.

- **Same window, per venue** (Step 12.2 of this build, 29 Oct fitted and 30 Oct scored): the peak mid move during an aggressor run against the run's signed quantity over depth. Slope (beta at the day's median depth, bps per SOL): Bybit 0.00035 and 0.00071, Binance 0.00028 and 0.00045. R squared: Binance 0.00 to 0.01, Bybit -0.12 to -0.16. The relation lowers the typical error and explains almost none of the variance. It is a TRADE imbalance, not the paper's order-flow imbalance from quote changes.
- **Next window** (`out/integration/cross_venue_6dec/CROSS_VENUE_RESULTS.md`, 29 and 30 Oct, horizons 0.1 s, 1 s and 5 s): neither trade flow nor book flow predicts the next change of the cross-venue gap beyond the gap's own level. Trade flow: R squared gain at most 0.0022, fails on both days. Book flow: passes on one day at one horizon by 0.0007 over the bar, NOT STABLE. Said plainly: on this data, order flow does not predict the next window.
- **Not measured:** the paper's own order-flow imbalance (from quote changes, fixed windows) against each venue's own mid move. The next-window result above is for the gap between the venues, not for one venue's mid.

## 6.6 Owner change, 7 Dec: fit the table at the replay's measured delay distribution

Owner, 7 Dec 2026, after the in-sample result above: "Fit the table at the replay's measured delay distribution".

**Reuse note (written before any code).** Searched `impact_prep.py`, `impact_fit.py`, `metrics.py`, `ems/layer.py` and `new_backtest/` for a reader of decision-to-arrival delays and for a sampler with a variable delay (grep `h3_ts`, `h2_ts`, `delay`).

| | |
|---|---|
| EXISTS | `impact_prep.arrival_samples` (Step 6) builds the samples, with one fixed `delay_s`. `ems/layer.fit_dynamic_cap_table` fits the table, `load_dynamic_cap_table` reads it, `metrics.prediction_calibration` scores it inside a replay. The delay of each hedge child is in the run's `session_cost_chain.jsonl` (`h3_ts - h2_ts`); in `src/` nothing reads it (only the run wrapper `step2_tokyo/collect.py` in `out/`, which holds no reusable logic). |
| CHANGE | `arrival_samples(delay_s=)` also takes a list of delays: the k-th decision that is queued waits `delays[k mod n]`, so over the day's 140,000-odd decisions each measured delay is used equally often and the run stays deterministic (no random draw). The pending queue becomes a heap ordered by arrival time, because arrival times are no longer in decision order. With one number, or a list of one, the samples are the same as before (a test pins it). The `arrival-table` command takes `--delays-from <a run's session_cost_chain.jsonl>` in place of `--delay-s` and writes the delays it used into the table. |
| NEW | One function, `impact_prep.replay_arrival_delays(cost_chain_path)`: the decision-to-arrival delays, in seconds and file order, of a replay's hedge children. Nothing in `src/` reads them. A new function in an existing module needs no separate yes (CLAUDE.md); it is listed here. No new file, no new class. A new table file in `config/` (data). |

**Which delays.** The 97 hedge children of the in-sample replay of 29 Oct (section 6.2b): the fit day, never a held-out day. Median 5.2 ms; 14 of 97 at 256 to 518 ms.

**What this changes in what the table means, stated before any number.**

1. The cost samples are still read only from recorded books and prints. The delays are a simulator output: the latency preset `tokyo_host_measured` (ASSUMED) and the simulated reject-and-retry path. The table now depends on the simulator's latency model as well as on the recording.
2. The change was made after the in-sample result had been seen. The in-sample check of the new table is therefore weaker still (its delays come from the same run). Only the held-out days say anything.
3. One delay per decision, by turn: a decision's delay does not depend on the market state at that moment. In the replay it does. Checked in the in-sample run (its safety events against its cost chain): all 14 slow children had a hedge send rejected between decision and arrival, every one with "IOC found nothing inside its cap" (15 rejections in the day), and none of the 83 fast children had one. A long delay therefore happens exactly when the Binance book has already moved away from the cap. Spreading the long delays evenly over all decisions puts most of them at calm moments, so this table is expected to understate the cost of the children that are actually slow.

**Result (Mac, 7 Dec).** Table `config/arrival_cost_table_2026-10-29_replay_delays.json` (sha256 `3663861bd6fc4567…`; wrapper `step6_fit/run_fit_replay_delays.sh`). Delays: the 97 rows of the in-sample cost chain (sha256 of the file `b5f3f1cf…` in the table), median 5.2 ms, 14 over 20 ms. 153,130 decisions; 142,730 samples per size; dropped: 10,133 book not valid at the decision, 267 at arrival.

| Venue | Size up to (SOL) | Samples | p50 | p75 | p95 | Cell |
|---|---|---|---|---|---|---|
| Binance | 1 | 142,730 | 0.00 | 0.00 | 1.04 | FITTED |
| Binance | 5 | 142,730 | 0.00 | 0.00 | 1.04 | FITTED |
| Binance | 20 | 142,730 | 0.00 | 0.00 | 1.04 | FITTED |
| Binance | 100 | 142,730 | 0.00 | 0.00 | 1.04 | FITTED |
| Binance | 500 | 142,730 | 0.00 | 0.00 | 1.36 | FITTED |

In-sample score, OFFLINE (`step6_fit/score_offline.py`, below in 6.8): the same coverage as the 5 ms table in every cell, 83 of 97 rows. Every row that missed has a realised drift of 7.33 or 11.28 bps, above 1.04 bps, so a p95 of 1.04 changes nothing on this day.

## 6.7 Owner change, 7 Dec: a table conditioned on rejections

Owner, 7 Dec 2026: "Also fit a table conditioned on rejections" (after the finding in 6.6, point 3, that every slow hedge child had its first IOC rejected).

**How v1_20 rejects and retries a hedge** (read from the profile and the OMS, not assumed): cap `size_aware` (`ems/layer.hedge_cap_size_aware`): the price of the deepest level the hedge size reaches on the view book, moved against us by the 5 bps slack floor, never more than 15 bps past the touch (`max_slip_bps`, ASSUMED), on the 0.01 grid without loosening; `vol_k` 0, so no volatility term. The IOC runs against the venue-truth book at its arrival (`hedge_arrival_book: truth`). Nothing inside the cap: REJECTED, "IOC found nothing inside its cap"; a retry is sent after `hedge_faults.retry_backoff_s` 0.25 s with the cap re-taken from the book at that moment, at most `hedge_faults.max_retries` 2 times.

**Reuse note (written before any code).**

| | |
|---|---|
| EXISTS | `impact_prep.arrival_samples` (6.6: a list of delays, used in turn). `ems/layer.hedge_cap_size_aware` (the cap rule, the one copy the OMS uses). `ems/layer.fit_dynamic_cap_table` (the fit). `metrics.prediction_calibration` (coverage by any label dimension a sample carries). `replay_arrival_delays` (6.6). |
| CHANGE | `arrival_samples(reject_rule=)`: with the rule, each decision and size follows the replay's path on the RECORDED book: the cap at the decision, the first IOC at its arrival, and if nothing in the hedge book is inside the cap, a retry after the backoff with a new cap, up to the retry limit. The sample is the routing drift at the arrival of the send that fills (H2 at the decision, H3 at that arrival, as the cost chain defines it), kept under `all` and under its condition, first send or after a rejection. Every send waits the next delay of the list. `replay_arrival_delays(max_s=)` keeps only delays up to a bound, so the send delays come from the replay's children that were not retried. The `arrival-table` command takes `--reject-rule-from <profile>` (it reads the five values above from the profile and refuses a cap rule other than `size_aware` or a `vol_k` other than 0) and `--delays-max-s`. The table keeps the `all` rows where the replay reads them and writes the two conditions in a separate block, `arrival_cost_by_hedge_send`, fitted by the same function; the loader does not read that block. |
| NEW | None: no new function, file or class. A new table file in `config/` (data). |

**Stated limits, before any number.**

1. A partial fill inside the cap is treated as a rejection: the whole size is retried. In the replay the filled part stays and only the rest is retried. The in-sample day had 15 rejections and all were "found nothing".
2. The time for the reject to come back is left out: a retry is sent the backoff after the first arrival. In the replay it is the backoff after the reject is received, a few ms later.
3. The replay predicts once per hedge, at intent creation, before it can know whether the send will be rejected, and looks up `all` only. The conditional rows cannot be read by the replay as it stands. They are scored here offline with `metrics.prediction_calibration`, labelling each in-sample child by whether a rejection happened between its decision and its arrival (the check in 6.6).
4. Every public print still stands for a maker fill, at the recording host's receive time.

**Result (Mac, 7 Dec).** Table `config/arrival_cost_table_2026-10-29_reject_rule.json` (sha256 `1e7d2a3c4ba0e8bf…`; wrapper `step6_fit/run_fit_reject_rule.sh`). Rule read from v1_20: slack 5 bps, limit 15 bps, 2 retries, 0.25 s backoff, tick 0.01. Send delays: the 83 in-sample cost-chain rows up to 20 ms (median 5.2 ms, max 9.7 ms).

| Count | |
|---|---|
| Decisions | 153,130 (10,133 with no valid hedge book) |
| Sends that would fill on the first try (samples per size about 142,870) | 99.93% |
| Sends rejected (nothing, or not the whole size, inside the cap) | 468 of 714,774 |
| Filled after a rejection | 468 |
| Still rejected after the last retry | 0 |

| Cells | Size up to (SOL) | Samples | p50 / p75 / p95 (bps) | Cell |
|---|---|---|---|---|
| all (what the replay reads) | 1, 5, 20, 100, 500 | 142,953 to 142,956 | 0.00 / 0.00 / 0.00 | FITTED |
| first send filled | 1, 5, 20, 100, 500 | 142,821 to 142,873 | 0.00 / 0.00 / 0.00 | FITTED |
| after a rejection | 1 / 5 / 20 / 100 / 500 | 83 / 84 / 82 / 87 / 132 | none | INSUFFICIENT (fewer than 456) |

In-sample score, OFFLINE (6.8): the same as the 5 ms table in every cell.

**What it shows.** Following v1_20's own cap rule on the recorded Binance book, a hedge sent 5 ms after a Bybit print is rejected in 0.07% of sends. In the in-sample replay it was rejected for 2 of 19 distinct hedge orders, about 10%. So the replay's hedges hit a rejection about 150 times more often than a hedge after a random print. Two causes can be named; neither is measured yet:

1. Selection: a print fills OUR resting quote when the price runs through it, so our fills cluster in fast moves. A sample at every print mostly samples calm moments.
2. View against truth: the replay sets the cap from its VIEW of the hedge book (the recording, delayed by the latency model) and runs the IOC against the TRUTH book at arrival. In a fast move the cap is already stale when the order arrives. The fit here uses one book for both.

The cells after a rejection cannot be fitted from this day (too few samples), and no rule was relaxed to fill them. A table that predicts the replay's slow hedges would have to sample decisions the way our fills happen, not at every print. That is a design question for the owner, not a fit.

## 6.8 Counting: the calibration counts maker fills, not hedge orders (found 7 Dec)

The cost chain (`session_cost_chain.jsonl`) has one row per maker fill. When one hedge order covers several maker fills, each row repeats the same hedge measurement: size, H2, H3, delay and routing drift (only the fee, net, residual and shortfall terms differ). One 13.77 SOL Binance sell appears as 10 rows. The replay's calibration (`metrics.prediction_calibration`, fed from those rows) therefore counts rows.

In the in-sample run: 97 rows, 19 distinct hedge orders. The "14 slow children" of 6.2b and 6.6 are 2 hedge orders, 4 and 10 rows; the two rejections at 21:05:25 and 21:19:03 UTC. Per distinct hedge order the 5 ms table covers 17 of 19 (89.5%) at every quantile, against 83 of 97 (85.6%) per row.

This changes no decision (it is the record only). It does mean every calibration sample count of Step 5 and Step 6 is about five times the number of independent hedge measurements. The acceptance rule's 456 samples per cell should be read against distinct hedge orders. Not fixed: changing what `prediction_calibration` counts is a change to the core metrics, so it waits for the owner.

**Offline score** (`step6_fit/score_offline.py`, output `step6_fit/insample_29oct_offline_scores.json`): each table scored on the in-sample run's own hedge children with the core `metrics.prediction_calibration`, per row and per distinct hedge order, cut by hedge send (a rejection between decision and arrival, from the run's safety events). Valid without a replay because the estimate is record only (6.2b). For the 5 ms table it reproduces the replay's own calibration block cell for cell. The replay's regime cuts are not reproduced.

| Table | p95 coverage per row | per distinct hedge order | After a rejection (orders) | First send filled (orders) |
|---|---|---|---|---|
| 5 ms | 83 / 97 = 85.6% | 17 / 19 = 89.5% | 0 / 2 | 17 / 17 |
| replay delays | 83 / 97 = 85.6% | 17 / 19 = 89.5% | 0 / 2 | 17 / 17 |
| conditioned on rejections | 83 / 97 = 85.6% | 17 / 19 = 89.5% | 0 / 2 | 17 / 17 |

Every cell is insufficient (largest: 39 rows, 6 orders).

## What was run and what was only read

- Run: the 5 new tests (written before the code) and the two impact test files (191 passed); the gate suite, the v1_18 3-hour identity, G0 and the recorder timing file on the gate tree; the fit on the 29 Oct recording; a 180-minute smoke of the run arguments with the table (it loads; that window holds no v1_20 order).
- Only read: the 6 Dec cross-venue results; the 7 Dec v1_20 replay used for the delay figures; Step 12.2's results.
- Run afterwards: the delay sensitivity and the in-sample day (Mac, 7 Dec).
- Run for 6.6 to 6.8 (Mac, 7 Dec): 10 new tests (written first, failing before the code; impact tests 58 passed); gates 6d and 6e; the two fits on the 29 Oct recording; the offline score of the three tables on the in-sample run.
- Held-out replays on the pinned v1_20, Tokyo (6.3): 30 Oct done 17:08 UTC, 3 Dec done 21:35 UTC on 7 Dec; collected and scored on the Mac (6.3, 6.9).
- NOT RUN: G1 and G3; a second fit day (there is none); the Singapore host.

**Gates** (tree: outer f6d7955 / core f5c69f7 plus the two files of this change; `gates/6/`): tests (99 files, `-n 4`): 3071 passed, 4 skipped, 13 xfailed, 46 warnings, 159 subtests passed in 75.59s (0:01:15), no failure; the recorder timing file alone: 33 passed in 47.65s; v1_18 3-hour identity: `v118_off_3h True 26 []`; G0: `SUMMARY pass=31 fail=0 not_checked=101 info=5 | goldens 0/101 checked | G0 PASS`. G1 and G3: NOT RUN.

**Gate 6d** (the delay list; tree outer ac1dda1 / core f5c69f7 plus the two files; `gates/6d/`): 3,075 passed, 1 failed: `test_live_feed_a9.py::RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows` (a recorder timing test; a 14.2 ms rotation against the 5 ms bound while the fit ran beside it); that file alone: 33 passed. v1_18 3-hour identity `v118_off_3h True 26 []`; G0 PASS 32/0.

**Gate 6e** (both changes; tree outer e8e3c6a, the pinned v1_20, / core f5c69f7 plus the two files; `gates/6e/`): 3,081 passed, 0 failed; the recorder timing file alone 33 passed; v1_18 3-hour identity `v118_off_3h True 26 []`; G0 PASS 32/0. G1 and G3: NOT RUN.

## Limits

1. The 5 ms table uses one fixed delay. The replay draws a delay per order, and its retries arrive much later (6.6 and 6.7 try two remedies; neither changes the in-sample coverage).
2. Every public print stands for a maker fill. Our own queue position is not in it.
3. Receive time of the recording host, on a day whose recording is REJECTED for recorder backlog. A 5 ms step in receive time is not a 5 ms step at the venue.
4. One fit day. Regime `all` only.
5. The held-out check compares the table with SIMULATED hedge fills. A day at 100 SOL has about 100 hedge children, far below the 456 the acceptance rule needs per cell, so cells will read insufficient whatever the coverage is.
6. The 3 Dec day is 35 days after the fit day, so its predictions are marked stale (limit 30 days, ASSUMED).

## Added in this order

- New files in `src/`: none. New config file: `config/arrival_cost_table_2026-10-29_5ms.json` (the fitted table; a data file, read only by a run that names it with its sha256).
- New classes: none.
- New function (owner 7 Dec: "Yes, add it"): `impact_prep.arrival_samples`: the arrival-cost samples from a recording's books and prints.
- New argument: `impact_prep.prep_capture(observer=)`: lets the new function use the one existing walk of a recording.
- New constant: `impact_prep.ARRIVAL_TABLE_STATUS`: the status of a table that carries arrival rows only.
- New command: `impact_prep arrival-table`.
- New tests: 5 (`Step6ArrivalSamples`).
- Owner 7 Dec, 6.6 ("Fit the table at the replay's measured delay distribution"): new function `impact_prep.replay_arrival_delays` (a replay's decision-to-arrival delays from its cost chain; nothing in `src/` read them); `arrival_samples(delay_s=)` takes a list; command option `--delays-from`; new config file `config/arrival_cost_table_2026-10-29_replay_delays.json`; 5 tests.
- Owner 7 Dec, 6.7 ("Also fit a table conditioned on rejections"): no new function, file or class. `arrival_samples(reject_rule=)`; `replay_arrival_delays(max_s=)`; command options `--delays-max-s`, `--reject-rule-from`; new config file `config/arrival_cost_table_2026-10-29_reject_rule.json`; 5 tests.
- Run wrappers in `out/` (no logic): `step6_fit/run_fit.sh`, `step6_fit/run_insample.sh`, `step6_fit/sensitivity.py`, `step6_tokyo/run_step6.sh`, `step6_tokyo/launch6.sh`; `step2_tokyo/collect.py` gained the estimate, calibration and routing-delay figures. For 6.6 to 6.8: `step6_fit/run_fit_replay_delays.sh`, `step6_fit/run_fit_reject_rule.sh`, `step6_fit/score_offline.py` (composes `load_dynamic_cap_table` and `metrics.prediction_calibration`); the table name and sha became settings of `run_insample.sh`, `run_step6.sh` and `launch6.sh`.

