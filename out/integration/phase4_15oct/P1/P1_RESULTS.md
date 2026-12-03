# Phase 4 P1: the quote record (built 3 Dec 2026; switch `quote_record`, OFF; observe-only)

EXPLORATORY. Mechanics only: v1_18, 1 SOL clip, hedge minimum 5 USDT, 29 Oct 2026 capture (recorder REJECTED / CRITICAL), first 3 hours, profile fees, latency per v1_18. No profit figure.

## What was built (extends existing functions; no new source file)
- `crypto_stat_arb/metrics.py` `quote_record(...)`: pure. One row per maker quote (post-only primary):
  - `end_state`: filled | partly_filled_then_ended | cancelled | expired | rejected | timed_out_unknown | open_at_run_end;
  - `end_reason`: `quote_withdrawn:*`, `lifetime_expired`, `amend_replaced` (the old order of a confirmed amend), a reject reason, `unattributed` for a cancel with none;
  - `time_resting_s` (end minus acknowledgement, or send when never acknowledged; a live quote ends at the run's end), `time_to_first_fill_s`, `fill_ratio`;
  - `censored`: never filled (the time to fill is censored at the end);
  - `mid_after_end` per markout horizon: the quote venue's mid at the end and at end + h, `move_bps` = s x (mid_h - mid_end) / mid_end x 1e4, s = +1 bid / -1 ask, positive = the mid moved in the quote's favour; `{"missing": reason}` when not resolved.
- `new_backtest/session_replay.py`: a second `MarkoutTracker` (the class the fill markouts use, `decompose=True`) fed at each quote's first terminal state (`ORDER_STATE_UPDATE_APPLIED`) with the mid before that event, resolved as of each horizon (the decomposed markouts' rule). The pre-event mid update is now one helper (`_move_mid_pre`) shared with `_decomp_after` (same code, moved). Rows from the existing `_lifecycle_orders` plus the `session_records` order rows. `write_result` writes `session_quote_record.jsonl`; the manifest gets `quote_record` counts.
- Switch `quote_record` (profile key, `BacktestConfig` field, switch-table row); refused on the old engine and in paper.

## Tests and gates
- Tests written first (`tests/test_session_replay.py`: `QuoteRecordP1` 2, `QuoteRecordInTheReplay` 2): all 4 FAILED before the build (`tests_before_build.log`), all 4 pass after.
- Touched test files (session replay, metrics, markouts, shortfall, profile config, wp7 profiles): 220 passed, 2 failed (`touched_tests.log`). The 2 are `SessionWalkForward` tests that ANOTHER session was writing into the same test file during the run (uncommitted walk-forward work in `batch_backtest.py`); they pass when rerun alone (8/8), and the file without them passes 152/152. Not P1's.
- v1_18 3-hour identity, switch OFF: **26/26 equal** to `identity_baselines_3dec/v118_off_3h` (`gates/runs/compare_v118_off_3h.json`). Frozen copy = `git archive` of outer fe08b31 + core 8cc2595 + this item's four files (`gates/run_gates.sh`). Wall 433 s, peak RSS 160 MB.
- G0: **PASS 31/31** (`gates/g0_hashes.txt`).
- ON run, same window, `--set quote_record=true --case quote_record_on`: only `session_quote_record.jsonl` (new), the manifest's `quote_record` block and the effective-settings hash differ (`gates/runs/compare_v118_on_3h.json`).
  - The window has ONE maker quote: cancelled (`quote_withdrawn:edge_below_threshold`), censored, rested 0.055 s; mid path resolved at 1 / 5 / 30 s. Thin end-to-end evidence; the unit tests carry every end state.
- Not run: full G1 suite, G3 (owner rule of 1 Dec).

## Open
- Horizons are the replay's markout horizons (1, 5, 30 s); P2 adds the sub-second ones and the all-quotes view.
- `timed_out_unknown` and `open_at_run_end` are two states beyond the owner's five (listed so no quote is unclassed).
- Commit: waits for the owner's yes. Shared files with another session's uncommitted work (`profiles.py`, `tests/test_session_replay.py`): commit by hunk.
