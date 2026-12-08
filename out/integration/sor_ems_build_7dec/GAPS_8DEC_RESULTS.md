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

## Added in this order

Filled per batch.

- Batch 1: no new file or class. New functions: `OMS._regime_sample` (one regime sample per venue per second), `OMS._estimate_regime_cells` (the regime cells beside "all"), `OMS._estimate_impact` (the fitted curve's peak per venue), `CurveImpact.range_status` (pure form of the range check, so the estimate does not count). New field `DynamicCapTable.regime_boundaries`. New tests: one in `test_shortfall_split.py`, two in `test_core_hedge_scenarios.py`, one in `test_impact_fit.py`.
