# The USDT totals in the pair-economics summary (built 2 Dec; always on, baselines re-pinned)

**Owner:** "add the USDT total to the pair economics summary"; then "Always on, re-pin" (typed in this chat). Committed under the standing local-commit go-ahead.

## What changed
- **Core `metrics.pair_economics`:** the summary gains `pair_usdt`:
  - **gross:** the sum of each row's gross bps × its HEDGED notional (hedged qty × maker price) / 10,000, with that notional and the row count;
  - **net:** over fully hedged rows (qty × maker price), after both legs' fees, with its notional and row count;
  - a label saying the bps statistics are per unit and these are totals; funding and unwinds are not in the pair.
- **The rows are unchanged.** `metrics.DICTIONARY` defines `pair_usdt`.

## Tests
- **The new test** (`tests/test_metrics.py::...test_the_summary_carries_the_usdt_totals_with_their_notional`):
  - two rows: one fully hedged, one half hedged;
  - gross 0.11 USDT over 250 USDT; net 0.01 USDT over 200 USDT.
- **Before the build:** it failed (`pair_usdt/tests_before_build.log`). **Revert check:** fails again (`pair_usdt/revert_check.log`).
- **Related test files:** 501 passed, 3 xfailed (`pair_usdt/related_tests.log`).

## Identity, and the re-pin
- The v1_18 3-hour run and the G3 v1_9 full day ran on the new code, on a frozen copy that took the calibration session's uncommitted fit files at HEAD (`pair_usdt/gates`).
- **Each differs from `identity_baselines_28nov` ONLY in `session_pair_economics.json`, and only by `summary.pair_usdt`** (checked by a JSON comparison). Every other file is equal; no decision, order or fill changed.
- **G0:** PASS 31/31.
- **The two baseline files are re-pinned** (`identity_baselines_28nov/PIN.md`, 2 Dec section; `SHA256SUMS` verifies). The old files are in `discarded/v1.18/identity_baselines_28nov_pre_pair_usdt/`, with a `MANIFEST.md` line.
- **For the record (G3's v1_9 day, MECHANICS ONLY):** gross +0.110 USDT over 502.47 USDT hedged notional (8 rows); net −0.023 USDT over 493.66 USDT (7 rows).
- **G1:** deferred (owner).
