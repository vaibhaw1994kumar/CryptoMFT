# Closing the 8 Dec audit gaps

Order (owner, 8 Dec): close every gap in `AUDIT_8DEC.md` on my recommendation, then build and run Steps S1 to S4 of "Optimal Execution: Speed, Impact Against Waiting Risk, and Dynamic Control". This file holds one section per batch: its reuse note, what it changed, the gates, and the commits.

Every new switch is OFF by default. The pinned v1_20 is not edited. All P&L figures are EXPLORATORY.

## Batch 1: 3a benchmark columns, 3c gap refusal, 5b/5c regime cells and impact in the estimate

### Reuse note

| Gap | EXISTS (how found) | CHANGE | NEW |
|---|---|---|---|
| 3a far-touch and consolidated-mid columns | `metrics._chain_benchmarks` computes the pre-VWAP benchmarks per hedge chain; `COST_DICTIONARY` and `BENCHMARK_TERMS` list them (grep `hedge_vs_pre_vwap_bps`). `session_replay` builds the cost-calculator snapshot `cc_snap`. | Two more columns in `_chain_benchmarks`: far touch (worst best price over the decision books) and consolidated mid (best bid over venues, best ask over venues). `session_replay` adds each venue's touch to the snapshot. Two dictionary rows; `docs/metric_dictionary.md` regenerated. | none |
| 3c a depth gap refuses | `oms._hedge_open_chain` already classes each venue's gap (`_dq_class`) and cuts the walk at the gap (`gap_cut`), so depth beyond a gap is never counted. | When the cut leaves the hedge short, the row's `refusal` is `DEPTH_GAP` (was `DEPTH_SHORT`) and `gap_refused` names each venue, its class and the quantity beyond the gap. | none |
| 5b regime cells in the arrival-cost fit | `impact_prep.arrival_samples` fits size cells per venue; `metrics.regime_sample`, `tercile_cuts`, `regime_bucket` and `REGIME_DIMS` exist (used by the replay's regime report). | `arrival_samples(..., regimes=True)` samples the maker book once a second, cuts terciles over the day and adds a cell per `dim:bucket`; the CLI `--regimes` writes `arrival_cost.regime_boundaries` and its basis. `DynamicCapTable` reads and validates the boundaries. | one field `DynamicCapTable.regime_boundaries` |
| 5c regime at the decision | the estimate in `_hedge_open_chain` read only `row_for(qty, "all", venue)`. | `on_book_update` keeps a once-a-second regime sample per venue when the table has boundaries; the estimate adds `regime`, `regime_sample` and `arrival_by_regime` (the cell of each dimension beside "all"). No decision reads them (record only, as 5d says). | functions `OMS._regime_sample`, `OMS._estimate_regime_cells` |
| 5c impact in the estimate | `simulation/impact.CurveImpact` is the run's fitted curve (Step 12, `impact:` block); `peak_mid_move_bps` counts range breaches. | `session_replay` hands the run's curve to the OMS when `cost_estimate: record`. The estimate's `impact_bps` gives per venue the peak, the depth within `depth_k_bps`, the range status, form and label (PROXY). `peak_mid_move_bps(count=False)` so the estimate never changes the run's range counters. | functions `CurveImpact.range_status`, `OMS._estimate_impact` |

### Gates (`gates/gaps8b1/`)

- Tests: 3103 passed, 4 skipped, 13 xfailed (99 files, `-n 4`); `test_live_feed_a9.py` alone passed.
- v1_18 3-hour identity: 26/26 equal (`runs/compare.log`). The new columns and estimate fields are written only when their switches are on.
- G0 PASS (32 pass, 0 fail).
- Not run: G1, G3 (owner rule of 1 Dec), and no replay with the switches on. The regime cells and the impact estimate have only unit tests so far; the Step 6 refit with `--regimes` is queued under the run steps.

## Batch 2: 7e enforce sends splits and chunks; the unknown-term penalty in J; 1g an admitted parent increase

### Reuse note

| Gap | EXISTS (how found) | CHANGE | NEW |
|---|---|---|---|
| 7e enforce never splits or chunks | The chooser `venue_selector.split_hedge(plans=...)` (Step 7) already prices every venue set, cap and chunk count. `oms._hedge_open_chain(bind=...)` opens a chain bound to a venue (D4 split). The 9B rows `_hedge_sched` open pieces on time (`_hedge_schedule_open_due`, `_hedge_timer_candidates`, `_fill_triggered_settled`). `_chain_plan` tightens a chain's cap. | New sub-key `execution.hedge.plan.enforce_scope: cap` (default, as before) `| plan` (enforce only). With `plan`, `_hedge_for_maker_fill` asks the chooser first (a dry pass of `_hedge_open_chain`: no chain, no record, nothing sent). If the winner needs another venue or chunks, each venue piece is cut into the plan's chunks on that venue's lot. The first chunk of each opens now, bound to its venue, at the plan's limit on that venue's grid. Later chunks are 9B rows `[due, qty, start, bind, limit]`. A winner that is the fixed venue in one shot runs the ordinary chain, as before. The 9B row guards read `sched_rows` (= 9B on, or plan scope). Dust carry (`hedge_faults.dust_carry next_hedge`, on in v1_20 to v1_22) is supported: the carried dust goes on the first venue piece, each chunk's requested quantity is counted once (a row's sixth field), and a plan whose pieces cannot sum exactly to the hedge on the lots falls back to the ordinary chain. The smoke found this: before, scope plan refused dust carry, so it could not start on v1_22. Refused with D4 split or a 9B schedule. The dispatch row carries the whole `plan_choice` (every candidate, the winner and why). | function `OMS._hedge_plan_dispatch`; `_hedge_open_chain` gains `plan_limit` and `dry`; ledger row `HEDGE_PLAN_DISPATCH`; `OMS.plan_stats` |
| J counts an unknown risk term as 0 | `rank_routes(weights=...)` lists unknown risk terms in `not_evaluable` and counts them 0; `split_hedge(plans=...)` uses the walk alone when the arrival row is not fitted. | Optional `weights.unknown_term_bps` (absent or 0 = as before). Each unknown risk term in `rank_routes` adds weight × unknown_term_bps. Each candidate with no fitted arrival row in `split_hedge` adds cost weight × unknown_term_bps. Both record `unknown_penalty_bps`. | none |
| 1g an increase is refused | `ExecutionLayer._open_parent` holds the start checks: participation, symbol cap per side, gross limit and venue room. `TradingSession._sor_step` applies `sor.parent.amend`. | The caps computation moved, unchanged, into `ExecutionLayer._parent_caps`; `_open_parent` calls it. `sor.parent.amend.increase: refuse` (default, as before) `| admit`. With `admit`, the increase runs the same checks for the time left: participation on what is still to trade, and the symbol cap, gross limit and venue room on the increase. An entry parent over a cap is reduced to fit; any other purpose is admitted whole. The leverage brackets are re-read. A parent's hold (D11) is re-sized. Journalled as `parent_increase`. | functions `ExecutionLayer._parent_caps` (moved code), `ExecutionLayer.admit_parent_increase`; field `_parent_admission` |

### Tests

Eight new tests, each hand-calculated:
- `test_venue_selector.py`: an unknown tail is priced, so the winner changes.
- `test_core_hedge_scenarios.py`:
  - an unfitted plan carries the penalty, so the fitted OKX plan wins;
  - scope plan sends the split, BINANCE 1.0 and OKX 1, at 99.0 each;
  - scope plan sends two chunks 0.5 s apart, and a one-shot fixed winner dispatches nothing;
  - a failed piece goes to the plan's unwind, and every venue nets flat;
  - scope plan with dust carry: each chunk is counted once;
  - the config checks.
- `test_phase3.py`: an increase at three participation rates: admitted, reduced, refused.

### Gates (`gates/gaps8b2/`)

- Tests: 3109 passed, 4 skipped, 13 xfailed, 2 failed (`-n 4`). Both failures are `test_live_feed_a9.py` timing tests under load; that file alone: 33 passed.
- v1_18 3-hour identity: 26/26 equal (`runs/compare.log`).
- G0 PASS (32 pass, 0 fail).
- Not run: G1, G3 (owner rule of 1 Dec).

### Smoke (29 Oct, window w1, v1_22 enforce)

Settings: `enforce_scope: plan`, `weights.unknown_term_bps: 5`, and `sor.parent.amend {at_s: 1800, target_usd: 600000, increase: admit}`.
- The profile starts with all three keys.
- The increase was admitted and reduced by the participation check: 4,989.0 to 5,007.8 SOL. The full target was 5,969 SOL at the 100.52 mid. One `PARENT_AMENDED` row, 5 slices rescaled.
- The dispatch and penalty counts are added when the replay ends.
- On two venues the chooser can only ask for chunks (`PLAN_NEEDS_CHUNKS`). The split across venues is unit-tested only, until a three-venue day is replayed.

## Added in this order

Filled per batch.

- Batch 2: no new file or class. New functions: `OMS._hedge_plan_dispatch` (sends an enforced plan's venue pieces and chunks), `ExecutionLayer._parent_caps` (the start caps, moved out of `_open_parent` unchanged), `ExecutionLayer.admit_parent_increase` (an increase passes the start checks for the time left). New ledger row `HEDGE_PLAN_DISPATCH`; new field `OMS.plan_stats`; new keys `execution.hedge.plan.enforce_scope`, `execution.hedge.plan.weights.unknown_term_bps`, `sor.parent.amend.increase`. New tests: eight (above).
- Batch 1: no new file or class. New functions: `OMS._regime_sample` (one regime sample per venue per second), `OMS._estimate_regime_cells` (the regime cells beside "all"), `OMS._estimate_impact` (the fitted curve's peak per venue), `CurveImpact.range_status` (pure form of the range check, so the estimate does not count). New field `DynamicCapTable.regime_boundaries`. New tests: one in `test_shortfall_split.py`, two in `test_core_hedge_scenarios.py`, one in `test_impact_fit.py`.
