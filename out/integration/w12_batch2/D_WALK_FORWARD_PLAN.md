# W12 batch 2, item D: a walk-forward on the session path (PLAN ONLY: nothing built; the owner decides)

**Why:** the only walk-forward today is `batch_backtest.run_pair` on the OLD engine (`--wf-window-days`). It fits FillModelV2 on the simulator's own fills, which the project rule forbids ("never train a model on the simulator's own fills"). The session path (`batch_backtest session`) has none.

## Shape (extend `batch_backtest.py`; no new runner)
- **A new subcommand `batch_backtest session-wf`** in `batch_backtest.py`, reusing `build_session_arg_parser`'s options and the existing session replay per fold.
- **Input:** an ordered list of recordings (`--recording DIR:DATE`, repeatable) and a fold rule: `--train N --test 1`, expanding or rolling.
- **Folds:** chronological only. A fold's TEST recording starts after every TRAIN recording has ended, checked on the recordings' exchange-time spans (item F's `exchange_span_ns`).

## What is fitted per fold: market-data labels only, never a simulator fill
| Fitted | From | Existing code |
|---|---|---|
| S1 adverse table (the hedge move by depth and flow, at the profile's horizons; S0 reads its 1 s table) | the TRAIN recordings' public prints and books | `market_hedge_move.day_labels(recording=...)` (item F) plus the table builder that produced `adverse_table_mar2024_...json` |
| Unknown-queue distribution (`maker.unknown_queue_fit`) | the TRAIN recordings' books (the depth a new level shows) | the per-day fit file the old runner supplies (`unknown_queue_dist` fitted, floor 0, fallback 25) |
| Nothing else | | the profile's other numbers stay as pinned; each fold's manifest names its fitted files by sha256 |

- **Refused:** FillModelV2 or any model fitted on simulated fills, and any fit that reads the TEST recording.

## Per fold and pooled outputs
- **Per fold:** the session replay's own files, plus `fold.json` with the TRAIN and TEST recordings, the fitted files and their sha256, and the identity of the profile and the fit.
- **Pooled:** fills, pair rows, gross and net USDT, markouts by horizon and role. Each with day clusters: the statistics are computed per TEST day, and the pooled mean has a standard error over days (not over fills), so one busy day cannot dominate.
- **Labels:** EXPLORATORY, with profile, size, days and fees.

## Data quality
- **A fold refuses a recording whose quality is REJECTED.** Today's recorder labels 29 Oct "recorder quality REJECTED" (see `run_day.py` labels), so that rule would exclude it.
- **The owner decides** whether to refuse it or run it labelled (the session command's `--recording-quality` report, item 6, gives the gap counts).
  - **Proposed:** refuse by default; a `--allow-rejected-recording REASON` flag runs it labelled, as `--allow-preflight-failure` does today.

## Open decisions for the owner
1. Expanding or rolling TRAIN windows, and N.
2. The rule for a REJECTED recording (above).
3. Which recordings: the post-12 Nov recordings with full Binance depth are on the VM; running there needs the owner's yes.
4. Whether the unknown-queue fit is in scope for the first version (S1 only is the smaller first step).
