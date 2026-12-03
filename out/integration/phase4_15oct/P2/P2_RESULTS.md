# Phase 4 P2: markout views (built 3 Dec 2026; switch `markout_views`, OFF; needs `quote_record`; observe-only)

EXPLORATORY. Mechanics only: v1_18, 1 SOL clip, hedge minimum 5 USDT, 29 Oct 2026 capture (recorder REJECTED / CRITICAL), first 3 hours. No profit figure.

## What was built (extends existing functions; no new source file)
- `crypto_stat_arb/metrics.py`:
  - `markout_support`: per venue and horizon, the share of gaps between the venue's book messages at or under the horizon; verdict SUPPORTED (>= 90%), PARTIAL (50-90%), NOT_SUPPORTED (< 50%), NOT_EVALUABLE (no gaps). The 90 / 50 thresholds are ASSUMED. The clock basis is stated per venue.
  - `hedge_completion_markouts`: per fully hedged maker fill (pair rows + `pair_economics(..., links=)`), the markout of each leg at hedge completion (mids before each fill's event), per venue.
  - `quote_markout_summary`: the all-quotes view (mid move after every maker quote's end, filled or not, by end state), beside the fills-only decomposed markouts; at_end and missing horizons counted, left out.
- `new_backtest/session_replay.py`: book-message gaps per venue (compact arrays) and the venue mids before each fill, taken only with the switch on; `markout_views` block in the manifest.
- Switch `markout_views` (profile key, config field, switch-table row); refused without `quote_record`, on the old engine and in paper. Sub-second horizons are set with the existing `markout_horizons_s` key.

## Which horizons the 29 Oct data resolves (first 3 hours, receive time as recorded)
| Venue | Book messages | Gap p50 / p90 | 50 ms | 100 ms | 250 ms | 500 ms | 1 s | 5 s | 30 s |
|---|---|---|---|---|---|---|---|---|---|
| Bybit | 294,862 | 20 / 80 ms | PARTIAL (0.80) | SUPPORTED (0.95) | SUPPORTED | SUPPORTED | SUPPORTED | SUPPORTED | SUPPORTED |
| Binance | 101,086 | 104 / 120 ms | NOT_SUPPORTED (0.01) | NOT_SUPPORTED (0.08) | SUPPORTED (1.00) | SUPPORTED | SUPPORTED | SUPPORTED | SUPPORTED |

Binance's book arrives about every 100 ms in this capture, so 50 ms and 100 ms markouts on Binance mostly read a mid that has not been updated since the fill. The clock is the recorder's host clock, UNKNOWN for 29 Oct, and the recording is REJECTED. March 2024 replays would say "MODELLED from the latency preset" (local stamps not trusted).
- Hedge completion: the 3-hour window has no fill, so 0 rows (mechanics shown by the unit tests and the replay test with one pair).
- All-quotes view: 1 quote (cancelled, censored), as in P1.

## Tests and gates
- Tests written first (`tests/test_session_replay.py`: `MarkoutViewsP2` 3, one replay test in `QuoteRecordInTheReplay`): 4 FAILED before (`tests_before_build.log`), pass after.
- Touched test files (session replay, metrics, markouts, shortfall, profile config, wp7 profiles): **226 passed, 0 failed** (`touched_tests.log`).
- v1_18 3-hour identity, switches OFF: **26/26 equal** to `identity_baselines_3dec/v118_off_3h`. Frozen copy = `git archive` of outer 9bb6340 + core c57d616 + this item's four files (`gates/run_gates.sh`). Peak RSS 163 MB.
- G0: **PASS 31/31**.
- ON run (`quote_record`, `markout_views` true, `markout_horizons_s` [0.05, 0.1, 0.25, 0.5, 1, 5, 30], case `markout_views_on`): differs only in `session_quote_record.jsonl` (new), the effective-settings hash, and the manifest's `markout_views` and `quote_record` blocks plus the new horizon keys of `markout_summary` and `markout_decomposed.excluded_counts` (empty: no fills). Every other file equal.
- Not run: full G1, G3 (owner rule of 1 Dec).
