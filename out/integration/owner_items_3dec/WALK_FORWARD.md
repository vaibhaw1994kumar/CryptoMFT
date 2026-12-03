# Item 4 (owner 3 Dec): walk-forward on the session path, `batch_backtest session-wf`

Built per `out/integration/w12_batch2/D_WALK_FORWARD_PLAN.md`, in `src/new_backtest/batch_backtest.py` (no new runner). EXPLORATORY.

## Command
```
PYTHONPATH=src python3.12 -m new_backtest.batch_backtest session-wf PROFILE OUT \
  --recording DIR:YYYY-MM-DD --recording DIR:YYYY-MM-DD ... --train N [--window expanding|rolling] \
  [--allow-rejected-recording REASON] --dataset none [any other `session` option, e.g. --size 1 --hedge-min-notional 5]
```
- **Folds:** chronological. Recordings are ordered by span (RECEIVE time of the first and last part, from the part manifests). Refused:
  - two recordings that overlap;
  - a TEST recording on or before a TRAIN recording's date (the profile's adverse_table rule is by date);
  - a TRAIN recording whose labels end, in exchange time, after the TEST start.
- **Per fold, ONLY the S1 adverse table is refitted:**
  - from the TRAIN recordings' market-data labels: `market_hedge_move.day_labels(recording=...)`, at the dated maker-venue tick (0.01 in 2026, so the depth buckets are in the grid the strategy uses since the v1_18 re-pin);
  - in the PINNED table's scheme (dims, depth edges 1/2/4/8, k, horizons), with the flow, vol and spread edges from TRAIN terciles;
  - no model choice per fold, because a fold has no SELECT split.
- **Each fold's TEST recording runs through `session_main`** with `--set adverse_table.file/sha256` and `--case wf_fold<k>`. The profile's own loader then checks the sha256 pin, the fitted-before-start rule and `fitted_on.source = MARKET_DATA_LABELS`.
- **Refused inputs:**
  - a label row with an order or fill field;
  - labels not read from a recording;
  - a replay output folder used as a recording;
  - `--case`, `--recording`, `--date` or `adverse_table.*` among the passed-through options.
- **Outputs:**
  - `OUT/fold<k>/`: the session's own files plus `fold.json` (TRAIN and TEST recordings, spans, quality, the fitted table's path and sha256, label tick, scheme, what was not fitted, the session argv, rc, the day's figures);
  - `OUT/tables/adverse_table_fold<k>.json`;
  - `OUT/walk_forward.json`: per TEST day and pooled fills, gross and net USDT, and markouts by horizon and by venue and role. The standard error is over TEST days and is null below 2 days.

## ASSUMED (owner to decide; plan open decisions)
1. The window defaults to expanding; rolling is behind `--window`. N has no default (`--train` is required).
2. REJECTED recordings are refused by default. `--allow-rejected-recording REASON` runs them with the reason in every fold and in the session's labels. The verdict is the recorder catalog's `quality.decision` (29 Oct: REJECTED).
3. Which recordings: the post-12 Nov full-depth recordings are on the VM; running there needs the owner's yes. Nothing was run here: the Mac has only the REJECTED October recordings.
4. S1 only. The unknown-queue fit is out of scope in this version (`fold.json` `not_fitted`).

## Also changed
- `profiles.parse_override_value`: a 64-character hex digest stays a string. Before, `--set adverse_table.sha256=9c06...` raised, because JSON tried to read it as a number.

## Tests
`tests/test_session_replay.py::SessionWalkForward`, 8 tests on hand-built inputs, written first (`wf_tests_before_build.log`: 8 failed before the build). They cover:
- fold order and windows;
- refusal of overlaps and same-date TEST recordings;
- the REJECTED rule;
- the fit (pinned scheme, TRAIN-only edges, accepted by `load_adverse_table` for a later day and refused on a TRAIN day, fill rows refused);
- refusal of replay output;
- pooled arithmetic;
- the digest override;
- the command end to end with a fake fold runner.

The span and quality reader was checked once on the real 29 Oct recording: REJECTED, 09:56:52 to 00:00:00 UTC, read only.
