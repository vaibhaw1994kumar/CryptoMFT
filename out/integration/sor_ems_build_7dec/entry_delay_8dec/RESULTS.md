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

(filled below when run)

## Added in this order

- Source: the run setting `timing.overrides_ms` in `profiles.apply_profile`, and its registry row. These are not a new function or class.
- Test: `test_timing_overrides_ms_replaces_only_the_named_timeline_labels_it_and_refuses_bad_input` in `tests/test_audit_decision_a.py`.
- Wrappers, not logic:
  - `gates/pair_entrydelay.sh`.
  - `entry_delay_8dec/run_entry_delay.sh` and `list_entry_delay.txt`.
  - The hedge-against-bid-at-send section of `tie_order_8dec/tie_measure.py`.
