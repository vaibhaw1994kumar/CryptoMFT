# BOOK SANITY item 4: daily book-health summary per venue (owner 3 Dec)

Built by the W12 review session in a worktree, on the owner's "Yes, use a worktree" (3 Dec):
- outer branch `w12-equity-risk` from `6f0caf4`;
- core branch `w12-equity-risk-core` from `ba2ba1a`.

Report only: the summary reads the recorder's sealed manifests and writes a page. It changes no recording, run or decision.

## What it does
- Command: `python -m crypto_stat_arb.cli book-health --root <recording root> --date YYYY-MM-DD --output <folder>`.
- It reads every `live_manifest.json` below the root. A copied recording that carries the same document as `catalog.json` is read too.
- It keeps the sessions that started on that UTC date and sums each venue's counters from the manifest's `service` block:
  - **connections:** attempts, disconnects, reconnects, stale disconnects, book syncs, resyncs, delayed events, parse, normalization and validation errors;
  - **book stats:** snapshots, resyncs, sequence gaps, checksum failures, crossed or locked books, out of order, duplicates, stale transitions;
  - **REST cross-check:** exact matches, mismatches, deep-level differences, fetch errors, skipped checks.
- **Longest book gap:** read from `agreement.coverage` when the manifest has it.
- **Flags:** a venue is CHECK when it had sequence gaps, checksum failures, crossed books, REST mismatches or fetch errors, disconnects, parse or validation errors, or a book that ended not VALID. Otherwise it is OK.
- **Output:** `BOOK_HEALTH_<date>.md` (one page) and `book_health_<date>.json`.
- **Code:** core `cycle_report.py` (`book_health`, `render_book_health_markdown`, `write_book_health`) and core `cli.py` (subcommand `book-health`). No new source file.

## What it cannot say
- **REST cross-check interval:** the recorder's manifest does not carry `rest_reconcile_seconds`, so the interval is NOT_RECORDED. "Ran" or "no checks recorded" comes from the counters only. Item 2 (the VM report) needs the interval: adding it to the recorder's service summary (`live_feed.py`) belongs with item 1, which the build session has.
- **Time to recover:** time until a book is valid again after a disconnect is not in the manifest. Item 3's drill measures it.

## Sample: the local 29 Oct recording
- Output is in this folder: `BOOK_HEALTH_2026-10-29.md`.
- One session, 14.05 h.
- **Disconnects:** Binance 3 (4 connections), Bybit 2 (3 connections), all reconnected.
- **Book quality:** no sequence gaps, checksum failures or crossed books. Both books ended VALID.
- **Longest book gap:** 9.3 s on Binance, 8.4 s on Bybit.
- **REST cross-check:** no checks recorded on either venue; it was off that day.
- **Quality decision:** REJECTED (STALE_INTERVALS, SCHEMA_EXCEPTIONS, INVALID_TRADES).

## Tests and gates
- **Tests:** `tests/test_feed_health.py::BookHealthSummary` (2): per-venue sums over two sessions of one date (one `live_manifest.json`, one `catalog.json`), the date filter, the flags, the "ran" rule for the cross-check, and the page text. A quiet day is OK.
- **Targeted:** `test_feed_health.py` and `test_metrics.py` 56 passed. The CLI-importing test files: 36 passed. The main tree's 45 for the same files are newer tests added after the branch point (counted per file).
- **v1_18 3-hour identity and G0:** see `gates.txt` in this folder.
- **G1 and G3:** deferred (owner rule).

## Dropped
The equity curve / drawdown / risk task was also built here first. The build session had already built and committed the same task (core `d922b88`, outer `8be1d4d`), so this branch drops it rather than add a duplicate. The dropped diff is kept as a patch in the worktree's `crypto_MFT_arb_platform/_backups/w12_equity_risk_20261203/` (git-ignored).
