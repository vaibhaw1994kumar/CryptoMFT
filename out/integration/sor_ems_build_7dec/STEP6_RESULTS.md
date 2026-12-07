# Step 6. Phase 2b: the arrival-cost table, fitted on one day and checked on held-out days

Core commit: f5c69f7 (unchanged by this step). Outer commit: the commit that adds this file. Profile: v1_20 (the in-sample day and the 30 Oct held-out day; replay only), v1_21 TEST (the three-venue 3 Dec held-out day). Switches on, per run only: `execution.hedge.cost_estimate=record` with `execution.hedge.cost_table`, `venue_state.ofi_window_s=1`. Data window: fit 29 Oct 2026; held out 30 Oct 2026 and 3 Dec 2026. Host: Mac (the fit, the in-sample check); Tokyo (the held-out replays; the Singapore host cannot be reached).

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

**Delay sensitivity:** RUNNING when this was written (`step6_fit/sensitivity.py`: the same samples at 5, 40, 250 and 500 ms; a report beside the table, read by no run).

## 6.3 and 6.4 The held-out days: RUNNING, no result yet

Four replays are queued on the Tokyo host (`step6_tokyo/`): 30 Oct on v1_20 and the three-venue 3 Dec day on v1_21, each twice for equal decision hashes, all at the 100 SOL clip of the 6 Dec size sweep, with the estimate in record mode and the table above. A full day takes 5 to 12 hours there and the host is busy with Steps 2, 4 and 8a.

The in-sample day (29 Oct on the Mac, about two hours) is also running. It is not an acceptance test.

To be filled when they finish: coverage of p50, p75 and p95 by venue, size band and regime; pass, fail or insufficient per cell; the two decision hashes per day.

## 6.5 Order-flow imbalance: its same-window relation to the price move, and the next window

Only read; nothing new was run for this item.

- **Same window, per venue** (Step 12.2 of this build, 29 Oct fitted and 30 Oct scored): the peak mid move during an aggressor run against the run's signed quantity over depth. Slope (beta at the day's median depth, bps per SOL): Bybit 0.00035 and 0.00071, Binance 0.00028 and 0.00045. R squared: Binance 0.00 to 0.01, Bybit -0.12 to -0.16. The relation lowers the typical error and explains almost none of the variance. It is a TRADE imbalance, not the paper's order-flow imbalance from quote changes.
- **Next window** (`out/integration/cross_venue_6dec/CROSS_VENUE_RESULTS.md`, 29 and 30 Oct, horizons 0.1 s, 1 s and 5 s): neither trade flow nor book flow predicts the next change of the cross-venue gap beyond the gap's own level. Trade flow: R squared gain at most 0.0022, fails on both days. Book flow: passes on one day at one horizon by 0.0007 over the bar, NOT STABLE. Said plainly: on this data, order flow does not predict the next window.
- **Not measured:** the paper's own order-flow imbalance (from quote changes, fixed windows) against each venue's own mid move. The next-window result above is for the gap between the venues, not for one venue's mid.

## What was run and what was only read

- Run: the 5 new tests (written before the code) and the two impact test files (191 passed); the gate suite, the v1_18 3-hour identity, G0 and the recorder timing file on the gate tree; the fit on the 29 Oct recording; a 180-minute smoke of the run arguments with the table (it loads; that window holds no v1_20 order).
- Only read: the 6 Dec cross-venue results; the 7 Dec v1_20 replay used for the delay figures; Step 12.2's results.
- RUNNING when this was written: the in-sample day on the Mac; the four held-out replays on Tokyo; the delay sensitivity on the Mac.
- NOT RUN: G1 and G3; a second fit day (there is none); the Singapore host.

**Gates** (tree: outer f6d7955 / core f5c69f7 plus the two files of this change; `gates/6/`): tests (99 files, `-n 4`): 3071 passed, 4 skipped, 13 xfailed, 46 warnings, 159 subtests passed in 75.59s (0:01:15), no failure; the recorder timing file alone: 33 passed in 47.65s; v1_18 3-hour identity: `v118_off_3h True 26 []`; G0: `SUMMARY pass=31 fail=0 not_checked=101 info=5 | goldens 0/101 checked | G0 PASS`. G1 and G3: NOT RUN.

## Limits

1. One fixed delay. The replay draws a delay per order, and later children of a chain and retries arrive much later. This is the largest gap between the table and what it is checked against.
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
- Run wrappers in `out/` (no logic): `step6_fit/run_fit.sh`, `step6_fit/run_insample.sh`, `step6_fit/sensitivity.py`, `step6_tokyo/run_step6.sh`, `step6_tokyo/launch6.sh`; `step2_tokyo/collect.py` gained the estimate, calibration and routing-delay figures.

