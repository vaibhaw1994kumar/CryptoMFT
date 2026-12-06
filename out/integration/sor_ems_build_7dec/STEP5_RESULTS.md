# Step 5. Hedge-cost prediction (code)

Core commit and outer commit: given per item below. Profile: none edited. Switches on: none in any profile. Data window: none (unit tests with hand-calculated tables). Host: Mac.

Three predictions are kept apart and never summed into one number: the static walk (Step 3), the arrival cost (the price move between decision and fill) and the incremental impact (our own size).

## 5a. Order-flow imbalance on the venue-state tracker

### Reuse note (written before any code)

**EXISTS** (searched `simulation/venue_state.py` for `signed_volume`, `imbalance`, `on_book`; `simulation/order_book.py` for `imbalance(`):

| Job | Where |
|---|---|
| Signed trade flow over a window | `VenueState.signed_volume`, `signed_volume_within(now, window_s)` |
| Book imbalance over the best n levels | `simulation/order_book.OrderBook.imbalance(n)` |
| The tracker's book handler | `VenueState.on_book` |
| Order-flow imbalance (signed changes at the best bid and ask) | nothing |

**CHANGE**

| Where | What |
|---|---|
| `VenueStateConfig` | field `ofi_window_s: float = 0.0` (0 = off: nothing computed or stored) |
| `VenueState.on_book` | one branch: with a window set, the change of this update is added to a rolling list |
| `VenueState.signed_volume_within` | argument `source="trades"` (as today) or `"book"`: the order-flow imbalance over the window, or `None` when it is unknown |
| `config_schema.py` (`venue_state`), `new_backtest/profiles.py` | the key and one `Switch` row |

The definition is the order-flow paper's (Cont, Kukanov, Stoikov), per book update, with b and a the best bid and ask, q their sizes and a prime for the previous update:

- bid part: + q_b when the bid price did not fall, − q_b′ when it did not rise (so an unchanged price gives q_b − q_b′);
- ask part: − q_a when the ask price did not rise, + q_a′ when it did not fall.

The imbalance of a window is the sum over its updates. Positive = buying pressure. Labelled APPROXIMATE: the feed publishes every 30 to 100 ms, so several changes may arrive as one.

Unknown, never zero: `None` when the window is off, before the tracker has seen two book updates, or when the window asked for holds no update.

**NEW**: field `VenueStateConfig.ofi_window_s`. No new function, class or file.

## 5b. The arrival-cost table

### Reuse note (written before any code)

**EXISTS:** `ems/layer.fit_dynamic_cap_table` (one nearest-rank quantile of the adverse move by size, the hedge cap's table), `DynamicCapTable`, `dynamic_cap_table_from_doc`, `load_dynamic_cap_table`; the regime dimensions `metrics.REGIME_DIMS` (volatility, spread, liquidity).

**CHANGE:** `fit_dynamic_cap_table` gains three optional arguments: `arrival` ({(venue, size bound, regime): samples in bps}), `arrival_quantiles` (default p50, p75, p95) and `min_samples`. With `arrival` given the returned document gains a second output, `arrival_cost`: one row per cell with its sample count, the three nearest-rank quantiles and a status, `FITTED` or `INSUFFICIENT`. An insufficient cell carries no numbers. Without `arrival` the document is exactly as before.

The regime of a cell is `all`, or `<dimension>:<bucket>` with the dimension one of `REGIME_DIMS`.

**NEW**: nothing.

## 5c and 5d. The hedge-cost estimate, record only

### Reuse note (written before any code)

**EXISTS** (searched core for `_decision_estimate`, `estimate_for_plan`, `row_for`, `load_dynamic_cap_table`, `route_inputs_record`, `latency_s`):

| Job | Where |
|---|---|
| The pre-trade estimate of a signal; impact, delay, fill probability and opportunity cost are `{"missing": reason}` today | `strategies/arb_strategy._decision_estimate`, joined to the plan by `estimate_for_plan` |
| A fitted table read from a file with its sha256 checked, and its lookup by size and regime | `ems/layer.load_dynamic_cap_table`, `dynamic_cap_table_from_doc`, `DynamicCapTable.row_for` |
| The hedge's walk across venues at the hedge decision (the static cost) | the Step 3 row `HEDGE_CHAIN_BOOK_COST` in `OMS._hedge_open_chain` |
| The route cost record | `ems/venue_selector.route_inputs_record`, filled by `TradingSession.route_inputs` |
| The hedge latency a policy assumes | `HedgePolicy.latency_s` |

**CHANGE**

| Where | What |
|---|---|
| `ems/layer.DynamicCapTable` | field `arrival` (the arrival-cost rows) and `fit_end_ts`; `row_for` gains the argument `venue`: with it, the arrival row of that venue, regime and size |
| `ems/layer.dynamic_cap_table_from_doc`, `load_dynamic_cap_table` | read the `arrival_cost` block; argument `arrival_only` (a table used only for the estimate need not be a FITTED cap table and gives the cap no rows) |
| `hedge_lifecycle.HedgePolicy` | fields `cost_estimate: str = "off"`, `cost_table`, `cost_table_max_age_s` |
| `ems/config.py`, `ems/layer.hedge_policy_fields` | keys `execution.hedge.cost_estimate` (`off` or `record`), `cost_table` ({path, sha256}), `cost_table_max_age_days` |
| `OMS._hedge_open_chain` | the Step 3 row gains an `estimate` block when the switch says `record` (the row is then written even if `full_book_cost` is off) |
| `strategies/arb_strategy.ArbSessionStrategy.estimate_for_plan` | the signal's estimate gains a `hedge_cost` block for the signal's hedge venue and size. `_decision_estimate` itself is not changed: it belongs to the pure strategy, which has no hedge policy and no table; `estimate_for_plan` is where the estimate is joined to the plan and written, and the runner there holds the OMS and its policy |
| `ems/venue_selector.route_inputs_record`, `TradingSession.route_inputs` | the route record carries the estimate per hedge venue, beside the cost terms and outside them |
| `new_backtest/profiles.py` | one `Switch` row |

The estimate block, the same shape in all three places:

| Field | Meaning |
|---|---|
| `static_walk_bps` | the walk's average price after fee against the best price on the consumed side (Step 3); positive = worse than the touch |
| `arrival_bps` | per hedge venue: p50, p75, p95 of the fitted arrival cost for the venue, the size band and the regime; `{"missing": reason}` when there is no table, no cell, or the cell is insufficient |
| `impact_bps` | `{"missing": ...}`: no impact curve is read on the hedge path until Step 12 fits one |
| `latency_used_s` | the policy's `latency_s`, with the table's own delay basis as text |
| `confidence` | per venue and overall (the worst): `fitted`, `assumed`, `stale`, `insufficient` |

Confidence rules. `fitted`: the cell is FITTED and the table is not stale. `stale`: the table says when its fit data ends and that is older than `cost_table_max_age_days` (ASSUMED 30 days, 7 Dec). `insufficient`: no table, no cell for the size, or an INSUFFICIENT cell. `assumed`: reserved for a number taken from configuration instead of a fit; the latency is labelled so in its own field. Regime: the hedge path has no regime provider, so the lookup is `all` (as the cap table).

**An estimate cannot loosen a limit.** Nothing reads the block: it is written to records only. The route record carries it outside `terms`, so no route total changes.

**Switch.** The instructions name it `execution.hedge_cost_estimate record`. It is written `execution.hedge.cost_estimate: record`, for the reason given in Step 3. Off in every profile.

**NEW**: the fields named above. No new function, class or file.

## 5e and 5f. Predicted beside realised, and the calibration block

Written 7 Dec after the other session committed `metrics.py` (core f17ebb6, outer 160e5ec): the file has no uncommitted edit, so the wait the instructions set is over.

### Reuse note (written before any code)

**EXISTS** (searched `metrics.py` for `predicted`, `calibration`, `coverage`, `estimate`; `new_backtest/session_replay.py` for `_cost_chain`, `_lifecycle`, `hedge_completion_markouts`):

| Job | Where |
|---|---|
| Realised cost of each hedge child, term by term | `metrics.shortfall_split` (per pair) and `_cost_chains` (per hedge child): `execution_walk_bps` (hedge arrival to average fill), `routing_drift_bps` (hedge intent created to hedge arrival) |
| Markout of each leg at hedge completion | `metrics.hedge_completion_markouts` |
| The lifecycle report with its regime split (volatility, spread, liquidity terciles; hour) | `metrics.lifecycle_report`, its inner `regimes_at` |
| The replay's builders of their inputs | `SessionReplay._cost_chain`, `_lifecycle`, `_markout_views` |
| A predicted column beside a realised one | nothing |
| Coverage of a predicted quantile, mean error | nothing |

**CHANGE**

| Where | What |
|---|---|
| `metrics.shortfall_split` | a pair row gains the predicted columns when its signal's estimate carries `hedge_cost` |
| `metrics._cost_chains` | a hedge child's row gains the predicted columns when the chain input carries `predicted` for that child; the pair row carries them quantity weighted only when every child has a value; `chain_predicted` counts the children with each |
| `metrics.hedge_completion_markouts` | optional argument `predicted` (maker intent id to estimate): rows gain the predicted columns |
| `metrics.lifecycle_report` | optional argument `predictions`: with it the report gains `hedge_cost_calibration`; without it the report is exactly as before |
| `metrics.COST_DICTIONARY` | rows for the new fields; `docs/metric_dictionary.md` regenerated |
| `OMS._hedge_open_chain` | the estimate block also carries the size band of each venue's arrival row (the calibration cell needs it) |
| `SessionReplay._cost_chain`, `_lifecycle`, `_markout_views`, `result` | pass each hedge child's estimate (from the `HEDGE_CHAIN_BOOK_COST` row of its chain) and the calibration samples. `result` computes the cost chain before the lifecycle report (it reads records only; the manifest's key order is kept) |

The predicted columns (a value, or `null` when the estimate has none; never 0):

| Column | Beside | Source |
|---|---|---|
| `predicted_static_walk_bps` | `execution_walk_bps` | the walk at the hedge decision, before fee, against the far touch |
| `predicted_arrival_p50_bps`, `_p75_bps`, `_p95_bps` | `routing_drift_bps` (per child), `hedge_latency_drift_bps` (per pair) | the fitted arrival-cost row |
| `predicted_confidence` | | `fitted`, `stale`, `insufficient` or `assumed` |

Units differ slightly and this is stated in the dictionary: the realised terms are in bps of the maker fill price, the predicted walk in bps of the hedge venue's far touch, the predicted arrival in bps of the price at the decision. The two prices differ by the edge (a few bps), so the two bps differ by a few parts in ten thousand of themselves.

**NEW** (the two functions the instructions allow, both in `metrics.py`):

| Function | Why nothing existing fits |
|---|---|
| `predicted_columns(estimate)` | one mapping from an estimate block to the predicted columns, read by three functions (`shortfall_split`, `_cost_chains`, `hedge_completion_markouts`); written once so the three cannot drift |
| `prediction_calibration(samples, ...)` | coverage of each predicted quantile (the share of realised costs at or below it), the mean error (realised minus p50), by venue, size band and regime, with counts; and the plan's acceptance per cell (p95 coverage 93% to 97% on at least 456 samples: pass, fail or insufficient). `lifecycle_report` calls it; no existing function compares a predicted quantile with a realised value |

No new class or file.

---

# Results (7 Dec 2026)

| | |
|---|---|
| Core commit before | 2fea36c (Step 3). Gated on f17ebb6 plus Steps 1, 3 and this one |
| Outer commit before | 49ef0f5 (Step 3). Gated on f5ef59b plus the same |
| Profile | `perp_perp_maker_taker_v1_22` (TEST, not edited) |
| Switches on | none in any profile. The on arm sets `execution.hedge.cost_estimate=record` and `venue_state.ofi_window_s=1` for that run, with no table |
| Data window | the 29 Oct recording, first 180 minutes; the Step 1a TWAP parent of USD 500k |
| Host | Mac |

EXPLORATORY: mechanics only, simulated fills, one window. No number here is a fitted prediction: no arrival-cost table exists until Step 6.

## What was run and what was only read

Run: the test suite, the v1_18 3-hour identity, G0, the recorder test file alone, and two replays (off and on) on the same frozen tree. Read only: nothing. Not run: G1 and G3; the fit and the held-out calibration (Step 6, Singapore).

## Gates

Frozen tree: the committed heads plus Steps 1, 3 and 5.

| Tests | v1_18 3-hour identity | G0 | Recorder file alone |
|---|---|---|---|
| 3,033 passed, 3 failed | 26/26 | PASS 31/0 | 33 passed, 0 failed |

The three failures in the suite run are the recorder timing tests in `tests/test_live_feed_a9.py` that fail under machine load (`ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing`, `RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, `RecorderIoThread::test_d_a_close_worker_failure_under_the_thread_is_loud`). Run alone a few minutes later, the same file passed 33 of 33.

## The pairs

**Off arm against the Step 1a off run** (same arguments, earlier tree): 29 files compared, one differs, the manifest, by `cost_chain.partial_pairs`. That block is another session's change (outer 160e5ec). With every Step 5 switch off this code changes nothing.

**On against off, same tree:**

| Check | Result |
|---|---|
| Orders, signals | equal |
| Fills (554), without `ledger_event_id` | equal |
| `HEDGE_CHAIN_BOOK_COST` rows | 277, one per hedge chain, every one with an `estimate` block |
| Confidence | `insufficient` on all 277: no table is configured, so every arrival field says missing |
| Static walk, bps against the far touch | median 0.0, p95 0.0, largest 0.66 |
| New files in the on arm | `session_lifecycle_report.json`, `session_ems_path_coverage.json` (the on arm passes `--regime-boundaries`, which turns the lifecycle report on) |

As in Step 3, `ledger_event_id` moves in the fills and decision files because each added ledger row moves the ids after it, and the route record's hashes move because the switch is part of the execution config.

## What this window did NOT exercise

1. **5f, predicted beside realised.** `session_cost_chain.jsonl` is empty in both arms (0 rows): this run's fills come from a parent order and produce no cost-chain row. So no real row carries the predicted columns. They are covered by unit tests only (hand-calculated), and by one small recorded replay in `tests/test_session_replay.py` with a SYNTHETIC table.
2. **5e, the calibration block.** 0 samples, 0 cells, for the same reason. `metrics.prediction_calibration` is covered by unit tests only.
3. **A fitted table.** None exists. `fitted` and `stale` confidence, and every arrival number, have unit-test evidence only.
4. **Order-flow imbalance.** The window is computed (`ofi_window_s=1`) and nothing reads it yet in a decision; its relation to the mid move is Step 6.

The first real evidence for 5e and 5f is the full-day run of v1_20 (which does write cost-chain rows) and Step 6.

## How this differs from the instructions, and why

| Instruction | What was built | Why |
|---|---|---|
| Switch `execution.hedge_cost_estimate record` | `execution.hedge.cost_estimate: record` | the hedge policy is read from the `execution.hedge` block in one place |
| CHANGE `_decision_estimate` | `estimate_for_plan` carries the `hedge_cost` block; `_decision_estimate` is unchanged | `_decision_estimate` belongs to the pure strategy, which has no hedge policy and no table |
| Regime of the lookup | `all` | the hedge path has no regime provider; the calibration block splits by regime afterwards |

With the switch on, later `ledger_event_id` values shift. A comparison of an on run with an off run must leave that field out.

## Added in this order

| Kind | Added | Reason |
|---|---|---|
| New source files, classes | none | |
| New functions (the two the instructions allow, both in `metrics.py`) | `predicted_columns`, `prediction_calibration` | see the 5e and 5f reuse note |
| New constant | `metrics.PREDICTED_TERMS` | the four predicted column names, in one place |
| New fields | `VenueStateConfig.ofi_window_s`; `HedgePolicy.cost_estimate`, `cost_table`, `cost_table_max_age_s`; `DynamicCapTable.arrival`, `fit_end_ts` | 5a, 5c, 5d |
| New arguments | `signed_volume_within(source=)`; `fit_dynamic_cap_table(arrival=, arrival_quantiles=, min_samples=)`; `row_for(venue=)`; `load_dynamic_cap_table(arrival_only=)`; `hedge_completion_markouts(predicted=)`; `lifecycle_report(predictions=)` | each extends an existing function |
| New config keys (all off by default) | `venue_state.ofi_window_s`, `execution.hedge.cost_estimate`, `execution.hedge.cost_table`, `execution.hedge.cost_table_max_age_days` | |
| Dictionary rows | `hedge_cost`, the four predicted terms, `predicted_confidence`; `docs/metric_dictionary.md` regenerated | |
| Registry row | `Switch("sor.parent.child_caps")` | missed in the Step 1a commit; added here and said so in its note |
| Tests | 19, hand-calculated | |
