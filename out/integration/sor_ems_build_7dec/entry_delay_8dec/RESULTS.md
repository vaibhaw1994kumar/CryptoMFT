# Hedge entry delay at 1, 5 and 10 ms (8 Dec 2026)

User, 8 Dec: "run the entry delay sensitivity at 1, 5 and 10 ms". It follows the tie measurement (`../tie_order_8dec/RESULTS.md`), which found that the hedge's exposure to a moving Binance book comes from the entry delay, not from the tie rules.

## Reuse note

- EXISTS:
  - `simulation/timing.py` (`TimingConfig.from_latency_preset`, `TimelineSpec`): the latency preset per venue and timeline.
  - `profiles.apply_profile`: the profile's `timing` block, with `floors_ms`, which can only RAISE a delay.
  - `hedge_faults.latency_scale` scales every venue's entry and cancel draws together. It would move the Bybit maker as well, so it is not one-venue, one-timeline.
  - `config.override_latency` reaches the old engine only.
  - Searched: grep of `latency_scale`, `floors_ms`, `override_latency`, `from_latency_preset` in `src/`.
- CHANGE: `profiles.apply_profile`, the timing block, gets one run setting, `timing.overrides_ms = {venue: {timeline: {mean_ms, jitter_ms}}}`.
  - It replaces the named timeline's mean and jitter after the preset is built.
  - It labels the source `ASSUMED:sensitivity timing.overrides_ms`.
  - It refuses an unknown venue, an unknown timeline, an empty mapping or any key other than mean_ms and jitter_ms.
  - Absent (every profile) = the preset, unchanged.
  - Registry row `timing.overrides_ms` (LEGACY_COMPAT: a run setting, never a profile default).
- Measurement: `../tie_order_8dec/tie_measure.py` gets a second read-only section. For each Binance taker SELL order (a hedge), it compares the average fill price with the recorded best bid just before the order was sent. It also reports the time from send to the order's end.
- NEW: none in `src/`. Run wrapper `run_entry_delay.sh` and its list. It calls `speed_s3/queue_mac.sh` with `EXTRA_SET_MORE`.

## Setup

- Parent: the S3 twap parent. Profile v1_22, USD 500k TWAP, 12 slices, 735 SOL. Bybit buys (maker), Binance sell hedges (taker).
- Windows: 29 Oct and 30 Oct, w1 and w2 each, on the Mac.
- Arms, all Binance entry (mean / jitter, lognormal, ms):
  - 1 / 0.744.
  - 5 / 3.72: the preset `tokyo_host_measured`, ASSUMED; these are the S3 twap runs.
  - 10 / 7.44.
- Jitter is scaled with the mean (jitter / mean = 0.744), so only the scale moves.
- Every other timeline is the preset's.
- EXPLORATORY, simulated fills. Fees: Bybit Supreme 0.00 / 3.00 bps; Binance VIP 9.

## Gates (`gates/entrydelay/`, tree = outer 341431a / core ee73028 plus this item's two files)

- Tests: 3153 passed and 1 failed, the a9 rotation timing (`test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`).
  - This was a timing failure under load: three S3 replays were running and the load average was about 5. One rotation took 11.1 ms; the others took about 2 ms.
  - The a9 file alone also failed once at gate time. Rerun alone on the gate tree, twice: 33 passed, 33 passed.
  - The change cannot reach that test, which covers the recorder close worker.
- v1_18 3-hour identity: 26/26 equal. G0: PASS.
- Pair (`gates/entrydelay/runs/entrydelay_summary.json`):
  - v1_20 on HEAD vs the new tree: identical, 31 files.
  - The S3 twap parent, 29 Oct w1, on the new tree: no override against an override set to the preset's own value (5.0 / 3.72). These are equal on every row apart from the ledger id:
    - 736 orders;
    - 1,078 fills;
    - 4,056 routing rows;
    - 3,636 safety rows.
  - The override is recorded in the run's `session_manifest.json`, `session_run_record.json` and `latency_report.json`.

## Results

Runs:
- Mac, tree3 = outer e7a8520 / core ee73028, 8 Dec 10:30 to 11:53 UTC. All 8 runs rc=0 and economics gate PASS.
- 0 duplicate fill ids, 0 pairs closed beyond their quantity.
- The 5 ms arm is the S3 twap run of each window (tree2, outer 715071a). The gate showed twap equal on that tree and on HEAD.
- Files: `hedge_d{1,5,10}_<window>.json` (per hedge) and `parent_summary.json` (the step8b summarizer, baseline d5, bootstrap over the 4 windows).
- EXPLORATORY.

### Per hedge: Binance taker sells against the recorded best bid just before send (qty-weighted bps; − = sold below that bid)

| Window | Hedges | Delay | Send to end, p50 / p95 (ms) | Total slip | Touch move during the delay | Fill vs touch at the end | Hedges whose touch moved (adverse) |
|---|---|---|---|---|---|---|---|
| 29 Oct w1 | 537-538 | 1 ms | 0.80 / 2.14 | −0.428 | −0.000 | −0.428 | 6 (6) |
| | | 5 ms | 4.00 / 10.70 | −0.431 | −0.016 | −0.415 | 17 (17) |
| | | 10 ms | 8.01 / 21.41 | −0.431 | −0.029 | −0.402 | 22 (22) |
| 29 Oct w2 | 595 | 1 ms | 0.80 / 2.17 | −0.139 | −0.001 | −0.138 | 2 (2) |
| | | 5 ms | 3.97 / 10.85 | −0.151 | −0.031 | −0.120 | 34 (34) |
| | | 10 ms | 7.95 / 21.71 | −0.167 | −0.118 | −0.049 | 49 (49) |
| 30 Oct w1 | 131 | 1 ms | 0.81 / 2.14 | −0.951 | −0.003 | −0.948 | 1 (1) |
| | | 5 ms | 4.04 / 10.70 | −0.955 | −0.011 | −0.944 | 8 (8) |
| | | 10 ms | 8.08 / 21.41 | −0.955 | −0.011 | −0.944 | 9 (9) |
| 30 Oct w2 | 969 | 1 ms | 0.79 / 2.37 | −0.760 | −0.002 | −0.758 | 6 (6) |
| | | 5 ms | 3.94 / 11.84 | −0.764 | −0.022 | −0.743 | 19 (19) |
| | | 10 ms | 7.87 / 23.69 | −0.828 | −0.039 | −0.789 | 35 (35) |

All hedges filled in every arm (state FILLED). The order counts are equal across delays apart from one hedge in 29 Oct w1.

### Per parent (step8b summarizer; arrival cost + = a cost, pair net + = a gain; bootstrap over the 4 windows, 10,000 resamples)

| Difference against 5 ms | Per window (29 w1, 29 w2, 30 w1, 30 w2) | Mean | 95% CI |
|---|---|---|---|
| 1 ms: arrival cost, fees in (bps) | −0.003, −0.012, −0.004, −0.005 | −0.006 | −0.010 to −0.004 |
| 1 ms: pair net (bps) | +0.018, +0.015, +0.037, +0.007 | +0.019 | +0.009 to +0.031 |
| 1 ms: residual time p95 (s) | −0.0085 to −0.0091 | −0.0087 | |
| 10 ms: arrival cost, fees in (bps) | +0.000, +0.016, +0.000, +0.064 | +0.020 | +0.0003 to +0.048 |
| 10 ms: pair net (bps) | −0.004, −0.010, −0.023, −0.012 | −0.012 | −0.019 to −0.006 |
| 10 ms: residual time p95 (s) | +0.0105 to +0.0114 | +0.0108 | |
| Completion, either arm | 0 in every window (30 Oct w1 is 16% in all three arms) | 0 | |

Levels at 5 ms:
- Arrival cost, fees in, in bps: 4.79, 4.35, 3.88, 5.31.
- Of that, fees: 2.75, 2.19, 1.70, 1.70.

## Reading

- **The entry delay costs little in these windows, and it always goes one way.**
  - From 1 to 10 ms, the parent's arrival cost rises by about 0.026 bps, about $1.3 on the $500k parent. Pair net falls by about 0.03 bps.
  - The ordering is the same in all four windows.
  - Every touch move seen during a delay was adverse: 208 of 208 across the 12 runs.
- **The hedge's cost is walking the depth, not the delay.** About 0.1 to 0.95 bps per window is the fill against the touch at arrival: the clip is larger than the touch.
  - The move during the delay adds 0.000 to 0.003 bps at 1 ms, 0.011 to 0.031 at 5 ms and 0.011 to 0.118 at 10 ms.
  - So hedge cost will respond more to the clip size and the hedge venue's depth than to a faster path.
- **The split between move and walk is not additive per hedge.** When the touch drops, the fill against the new touch looks better (29 Oct w2: at 10 ms the move is −0.118 and the walk only −0.049). Read the total slip column as the result.
- **Limits:**
  - The 5 ms preset itself is ASSUMED, not measured on mainnet.
  - The lognormal shape is kept; only the scale moves.
  - Tail events slower than the p95 of about 22 ms at 10 ms are not modelled beyond the lognormal tail (max 2000 ms).
  - These are four 1-hour windows on two days with simulated maker fills.
  - The earlier Step 6 finding stands: slow hedge children (over 20 ms) carry most of the drift. That tail is what a faster path would buy, not the median.
- No decision follows from this run: v1_20 is pinned and keeps the preset. A different Binance entry in a profile would need the owner's exception.

## Added in this order

- Source: the run setting `timing.overrides_ms` in `profiles.apply_profile`, and its registry row. These are not a new function or class.
- Test: `test_timing_overrides_ms_replaces_only_the_named_timeline_labels_it_and_refuses_bad_input` in `tests/test_audit_decision_a.py`.
- Wrappers, not logic:
  - `gates/pair_entrydelay.sh`.
  - `entry_delay_8dec/run_entry_delay.sh` and `list_entry_delay.txt`.
  - The hedge-against-bid-at-send section of `tie_order_8dec/tie_measure.py`.
