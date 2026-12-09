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
- The replay ended normally: economics RECONCILED, 0 gate failures.
- 550 hedge decisions carried `plan_choice`. Every one chose `single:BINANCE@2/1` (the fixed venue, 2 bps cap, one shot), so `HEDGE_PLAN_DISPATCH` wrote 0 rows and every hedge took the ordinary path, as designed.
- `unknown_penalty_bps` appears on 1,100 rows. With no fitted arrival table every candidate carries the same penalty, so it cannot change the winner on this run.
- On two venues the chooser can only ask for chunks (`PLAN_NEEDS_CHUNKS`). The split across venues is unit-tested only, until a three-venue day is replayed.

## Batch 4 (S1): the speed controller (sor.parent.algo.adaptive)

### Reuse note

Searched: `grep -n "def schedule_urgency\|def hedge_schedule\|class AdverseFeatures\|_decision_book\|def _sor_slice\|cost_estimate"` over the core.

| Item | EXISTS | CHANGE | NEW |
|---|---|---|---|
| The speed rule | `venue_selector.hedge_schedule("slices", kappa_h=...)` cuts a fixed AC-shaped path. `schedule_urgency` says where a parent stands. | None. The new function sits beside them, and test (c) checks it against `hedge_schedule`. | Function `venue_selector.adaptive_child`: kappa, T*, tau, the discrete urgency, x_next and the child; fallback on any missing input. |
| eta from the book | `oms._decision_book` gives a book net of our own unrefilled takes (OWN-1). The 7 Dec estimate (`cost_estimate: record`) walks the hedge books. | `_sor_adaptive` merges the decision books of the hedge venue(s) the parent can reach. | Function `venue_selector.book_eta`: a linear-book slope, eta = dt / (2 rho). The 7 Dec estimate returns a cost in bps, not a slope, so it cannot be reused as is. |
| eta from the flow | The 29 Oct volume fit gives Y and delta per venue (Part C). | None. | Function `venue_selector.flow_cost_bps`: Y sigma_daily (q/V)^delta. Record only, unless `eta_source: flow`. |
| sigma, outright and gap (amendments a, b) | `strategies/edge.AdverseFeatures` keeps 30 s of 1 s mid changes (`vol_bps`). | `vol_bps` now calls a new `vol_abs` and returns the same numbers. New `on_value` samples a series that can be zero or negative (the net gap). | Methods `AdverseFeatures.on_value`, `AdverseFeatures.vol_abs`. |
| The slice | `TradingSession._sor_slice` sizes each slice from the fixed schedule, then applies the caps, the breaker hold and the risk checks. | With `adaptive` on, `_sor_adaptive` runs and its record goes on every PARENT_SLICE row. With enforce (TEST profiles only), the adaptive child less what is working becomes the size before the caps. The last decision before the deadline takes as a capped IOC. A fallback keeps the fixed schedule. `_sor_step` feeds the volatility tracker once a second. | Methods `TradingSession._sor_adaptive`, `TradingSession._sor_adaptive_check`. Keys `sor.parent.algo.adaptive` and `adaptive_settings`. |
| Settings check | `sor.parent` is `ANY` in `config_schema`; the session validates its keys (as for `passive_seek`). | Validation in `_sor_adaptive_check`, called where the algo is validated. | Tuples `ADAPTIVE_SETTINGS_REQUIRED`, `ADAPTIVE_SETTINGS_OPTIONAL`, `ADAPTIVE_RISK_BASES`, `ADAPTIVE_ETA_SOURCES`, `ADAPTIVE_MODES`, `ADAPTIVE_UNITS` in venue_selector. |

Not built in S1:
- The same replan for a scheduled hedge (`_hedge_schedule_open_due`).
- The shortfall split into impact and timing (`metrics.py`).

The note lists both as changes. The S1 steps do not ask for them. S3 can measure without them.

### Gates (`gates/s1/`)

- Tests: 3,122 passed, 1 failed (`test_live_feed_a9`, the known timing flake under load); alone 33 passed.
- v1_18 3-hour identity: 26/26 equal. G0 PASS.
- Pair (`gates/pair_s1.sh`):
  - **v1_20, switch absent, HEAD vs S1, 180 minutes of 29 Oct: identical, 31 files.** A thin check: that window has 17 orders, 10 signals and 0 fills at 1 SOL. The parent runs below carry the weight.
  - **Parent, 29 Oct w1, adaptive absent vs shadow: identical** orders (736), fills (1,078) and signals, apart from the ledger row id. All 210 PARENT_SLICE rows carry the adaptive record, all status ok; the book eta was found on every row; flow eta missing on 2.
  - Shadow medians (they become eta0 and sigma0 for S2 and S3): sigma of the net gap 0.00414 $/sqrt(s) (p5 0.00183, p95 0.00695); eta 0.000955 (p5 0.000416, p95 0.00245); kappa tau 0.72; T* 3,155 s; the adaptive child 625 SOL against the fixed 855. 196 of 210 rows differ from the fixed child by more than a lot.
  - **Enforce** (placeholder eta0 0.0075 and sigma0 0.02, so lambda is not the fitted one): 360 decisions, all enforced, none fell back; 300 rested, 60 took at the deadline. Against off (summarizer, arrival benchmark is the single open mid, older run form): completion 94.1% vs 99.6%; arrival cost with fees 1.91 vs 3.78 bps (impact 0.21 vs 1.03, fees 1.71 vs 2.75); maker share 100% vs 65%; time-weighted unhedged 0.0096 vs 0.0088 SOL; economics gate PASS; 0 duplicates; 0 pairs closed beyond quantity. **Not a gain under the pre-registered rule: the completion guard is worse.** EXPLORATORY, one window, simulated fills, placeholder settings: gate mechanics only, never a result.

## Batch 3: fault kinds (audit 2.3), the disconnect finding, the IOC liquidity (unknown-state economics FAIL), the S3 arm keys

Status: built and gated together with batch 5 (gates `gaps8b35`, below).

### Reuse note

Searched: `grep -n "class HedgeFaultConfig\|def _relay\|pending_cancels\|def _replace_own\|LIQUIDITY_INFERRED\|class VenueOrderStatus\|disconnects\" in hf\|def _sor_slice\|PARENT_OPENED"` over the core and `new_backtest/profiles.py`.

| Item | EXISTS | CHANGE | NEW |
|---|---|---|---|
| Duplicate fill report, cancel race, amend reject (audit 2.3: the fault arms had none of the three) | `simulation/hedge_faults.HedgeFaultConfig` holds the fault knobs; `simulation/queue_adapter.QueueAwareVenueAdapter` applies them (`_relay`, `pending_cancels`, `_replace_own`). | Three fields with validation: `duplicate_report_prob`, `cancel_race_prob` (+ `cancel_race_s`, default 0.5 s), `amend_reject_prob`. The adapter sends a fill report twice, holds a cancel and answers REJECTED "cancel target is not open" when the order ended first, and rejects an amend (the old order stays). Counters `fault:duplicate_report`, `fault:cancel_race`, `fault:cancel_race:order_ended_first`, `fault:amend_reject`. | Adapter method `_duplicated`, set `_race_cancels`. |
| The disconnect finding (both disconnect arms gave one hash; `injected_by_venue` {} on 29 and 30 Oct) | `DisconnectGen` places windows from the seed; on these days its windows fell where nothing was sent. Static `HedgeFaultConfig.outages` exists, but the profile loader passed a YAML list of dicts through unparsed. | `profiles.apply_profile` parses `hedge_faults.outages` dicts to `Outage` (as it did for `disconnects`). The windows are placed by a rule fixed before any run: four 60 s windows per day starting 1 s before maker fills more than 120 s apart (`step2_tokyo/disconnect_windows_rule_8dec.json`). `run_step2.sh` arms `f_hedge_disconnect_r`, `f_maker_stream_gap_r`, `f_duplicate_report`, `f_cancel_race`, `f_amend_reject`. | Results file `disconnect_windows_rule_8dec.json`. |
| Unknown-state arm: economics gate FAIL on "fee liquidity inferred" | `execution.VenueOrderStatus` carried no liquidity; `OMS._price_fills` marked every fill without a reported liquidity `LIQUIDITY_INFERRED`, so an IOC fill whose report was lost failed the gate. | `VenueOrderStatus.liquidity` (default ""), kept by `_remember`; `_apply_venue_status` passes it on. An unreported fill of an IOC order is a taker fill by construction: marker `LIQUIDITY_FROM_IOC`, not `LIQUIDITY_INFERRED`. A resting order keeps `LIQUIDITY_INFERRED`. | Field `VenueOrderStatus.liquidity`. |
| S3 arms that today's keys cannot express | `_sor_slice` has the behind path (price-capped IOC); `_sor_adaptive` reads measured sigma and eta. `PARENT_OPENED` carries one mean mid. | `sor.parent.algo.child_tactic: ioc` (TEST profiles only) sends every child as the behind path's capped IOC (arm chunks). `adaptive_settings.fixed_inputs: true` uses sigma0 and eta0 and still records the measured ones (arm fixed kappa). `PARENT_OPENED` gains `arrival_mids`, each venue's mid at the open (record only; the S3 benchmark). The TEST-profile check, written twice, is now one method. | Method `TradingSession._sor_require_test_profile` (the existing check of S1 moved there). Keys `sor.parent.algo.child_tactic`, `adaptive_settings.fixed_inputs`. Registry rows for both and for the four `hedge_faults` keys. |
| S3 measures | `step8b/summarize.py`: completion, pair net, p95 of pairs, residual time, maker share, id-free hashes, bootstrap over windows. | Adds the pre-registered measures: arrival cost per completed unit with fees in, its impact and fee parts, time-weighted unhedged quantity, deadline miss; `--baseline ARM` and every other arm against it. | Functions `arrival_cost`, `unhedged_time_weighted`, `_life` in the summarizer (a run wrapper; reads outputs only). |

Not built in batch 3: restart in replay (audit 2.4). The OMS already reloads plans (`plan_store`, `reconcile_plan`), but a replay restart needs a second `TradingSession` over the same adapters, with the feeder, the shim and the clock re-wired. That is a large change with no S-step depending on it; it stays open, with the reason, in the audit update.

## Batch 5: the Implementation Plan rows (section 2 of the audit)

Status: built and gated together with batch 3 (gates `gaps8b35`, below).

### Reuse note

Searched: `grep -n "missing_marks\|margin_price_paused\|BUDGET_BLOCK\|def state\|kill_switch_reason\|_dispatch_stop\|def row_for\|fit_dynamic_cap_table\|def fair_value_signal\|BENCHMARK_TERMS\|def prediction_calibration"` over the core.

| Plan row | Audit said | EXISTS (found now) | CHANGE | NEW |
|---|---|---|---|---|
| EMS #5 stop new exposure at once on missing marks | PARTIAL | **Built for strategies.** `_margin_price_step` pauses new risk the moment a mark is missing (`margin_price_paused`); signals and quotes honour it (`_quote_new_risk_block`). The kill on the `missing_marks_kill_s` timer is the second stage. **Gap found:** a desk parent's slices passed every one of these stops (only the breaker, behind `breaker_hold`). | `_sor_slice`: with `sor.parent.new_risk_hold` every stop of `_quote_new_risk_block` holds a new-risk parent's slice, `why NEW_RISK_HOLD:<stop>`, the same row and end row as the breaker hold. | Key `sor.parent.new_risk_hold`; counter `parent_slices_held_new_risk`. |
| EMS #6 separate price budgets (entry, hedge, emergency, unwind) | NOT BUILT | **Built, as the owner decided.** `config.BUDGET_BLOCK_FIELDS`: `execution.budgets.hedge` {retries, max_slippage_bps} and `emergency` {unwind_attempts, max_slippage_bps}; the emergency slippage is also the unwind price band. The entry block stays absent by the owner's decision of 21 Nov (`budget_load_problems` refuses it). | None. The audit row is corrected. | None. |
| EMS #8 named session states with recorded transitions | NOT BUILT | Flags only: kill switch (+ reason), flattening, breaker state, missing price, dust bound, margin warning, feed health, private stream. | `on_event` and `tick` call the state step when on. | Method `TradingSession._session_state_step`, tuple `SESSION_STATES` (STARTING, RUNNING, NEW_RISK_BLOCKED, FLATTENING, KILLED), row `SESSION_STATE`, key `operations.session_states`. Read only: it calls none of the stop functions (they count). |
| EMS #4 one risk verdict per order; EMS #9 book identity in the decision record | NOT BUILT | `_dispatch` names each stop in `_dispatch_stop`; the OMS rejection reason is on the plan; books keep `sequence`, `last_event_id`, `last_exchange_ts_ns`, `last_receive_ts_ns`. | `_dispatch` became a thin wrapper over the unchanged body (`_dispatch_checked`) that writes the verdict when on. The refusal expression, written three times, is now one method. | Methods `_order_verdict`, `_plan_refusal`; row `ORDER_VERDICT` (ALLOW / REFUSE, the stop, each venue book's sequence, event id, exchange and receive time, age, state; worst feed health; expected arrival); key `operations.order_verdict_record`. |
| Tier 2 cell rule (p95 needs 200 samples, p99 1,000; thin cell falls back to its parent, labelled extrapolated) | NOT BUILT | `fit_dynamic_cap_table` fits nearest-rank quantiles per cell; `row_for` answers a thin cell "insufficient". | `fit_dynamic_cap_table(quantile_min_samples=)`: a quantile below its sample count is dropped and named. `row_for(fallback_to_all=True)`: a thin or absent regime cell answers with the "all" cell, confidence `extrapolated`, `fallback_from`. The estimate's regime cells use it. `impact_prep --tier2` fits p50, p75, p90, p95, p99 with the minimums. Defaults unchanged, so every existing table reads the same. | None beyond the arguments. |
| `hedge_cost_estimate` result contract (p90/p99, completion and failure probability, residual-risk cost, capital cost, confidence per field, request contract) | PARTIAL | The Step 5c estimate (static walk, fee, arrival quantiles, impact, latency, confidence, regime cells). | p90 and p99 come from the table when it is fitted with `--tier2`. The estimate gains the fields below, all behind `cost_estimate: record` (off in every profile). The 1 s regime sample runs whenever the estimate is on, and keeps 60 one-second changes per venue for sigma. | Method `OMS._estimate_contract`: completion probability (static walk), failure probability (this session's chains, first result), residual risk z sigma sqrt(T) q P (z 1.645 ASSUMED, T the residual clock), capital cost (key `execution.hedge.capital_rate_bps_per_day`, the owner's rate; missing until set), funding (named as not applicable to a hedge of seconds), request {books, deadline, model versions; margin named as not read}. Field `HedgePolicy.capital_rate_bps_per_day`. |
| `consolidated_levels` | NOT BUILT ("no consolidated mid exists") | **The audit was wrong on the mid:** `fair_value_signal` gives the net-of-fee consolidated touch and mid (Step 11a), and the cost chain has a consolidated-mid benchmark (Step 3a). No merged ladder. | `fair_value_signal` takes its net touch from the new function (same arithmetic, same numbers; its test passes unchanged). | Function `venue_selector.consolidated_levels`: one ladder over the venues, net of each taker fee, best first. |
| `hedge_tca` against all benchmarks | PARTIAL | **Built since batch 1 (3a):** `metrics.BENCHMARK_TERMS` per hedge chain: cost calculator, interval VWAP, pre-order VWAP, far touch, consolidated mid; arrival is the chain's own H1 to H3 terms. | None. The audit row is corrected. | None. |
| `model_monitor` (drift over a period) | PARTIAL | `prediction_calibration` (coverage per cell, whole run). | `lifecycle_report` adds `hedge_cost_drift` beside the calibration. | Function `metrics.prediction_drift`: coverage per venue per hour, flags, DRIFT on two periods in a row outside the band. |
| Residual-risk term in J; Almgren–Chriss deadline weight | NOT BUILT as specified | J's residual term is the unfilled share. | The sigma-based residual cost is now in the estimate (above). The Almgren–Chriss path is S1 (`adaptive_child`) for a parent. J itself is not changed: changing it changes what the plan chooser enforces, and its sigma would come from the same 60 s sample. That change waits for S3's evidence. | None. |
| Capital cost; funding in the estimate | NOT BUILT | — | See the result-contract row. | — |
| `submit_parent` queue (EMS #7) and restart in replay (audit 2.4) | NOT BUILT / PARTIAL | `sor.strategy_parents` opens parents through the one path; the OMS reloads plans (`plan_store`, `reconcile_plan`). | Not built in this order. Both are structural (a queue with priorities and shared reservations; a second session over the same adapters). No S-step needs them. They stay open with this reason. | None. |

## Gates of batches 3 and 5 (`gates/gaps8b35/`)

Tree: committed heads (outer eaaabb7, core 6c75f1f) plus the batch 3 and 5 files (`gates/gaps8b35/tree.txt`).

- Tests (99 files, -n 4): **3,143 passed**, 4 skipped, 13 xfailed, 0 failed. The recorder timing file alone: 33 passed.
- v1_18 3-hour identity against `identity_baselines_3dec`: **26/26 equal**. G0: **PASS** (32 pass, 0 fail).
- `pair_gaps8b35.sh` (29 Oct; summary `runs/gaps8b35_summary.json`):
  - v1_20, 180 minutes, every new key absent: committed HEAD tree vs the new tree, **31 files equal**.
  - The Step 8b parent (v1_22, USD 500k TWAP, 12 slices, 735 SOL, window w1), every new key absent: HEAD tree vs new tree, orders (736), fills (1,078) and signals **equal**. The routing rows differ in one place only, as intended: `PARENT_OPENED` gains `arrival_mids`.
  - Switches on (`sor.parent.new_risk_hold`, `operations.session_states`, `operations.order_verdict_record`, `execution.hedge.cost_estimate record`, `capital_rate_bps_per_day 5`): all 12 slices held, `NEW_RISK_HOLD:margin_warning`. **Not a fault: a finding about the Step 8b setup.** Its `arb.max_venue_imbalance_base` of 8,000 SOL is beyond Bybit's last risk tier, so the strategy's margin warning (`beyond_tiers_reason`) is on from the first second; the strategy never quotes in any 8b run, and until this key a parent ignored that stop. Raising capital to USD 5M per venue does not clear it (beyond tiers is not a capital question; `pair_gaps8b35_supp.sh` run a). The SESSION_STATE rows name it: STARTING -> NEW_RISK_BLOCKED (margin_warning).
  - Fault smoke (a): `duplicate_report_prob` 0.5 and `cancel_race_prob` 1.0: injected 273 + 264 duplicate reports and 16 cancel races; 737 orders, 1,079 fills; **economics gate PASS**. The static outage of that run (600 to 660 s after the open) met no Binance order (0 injected), and no parent child is ever amended (0 amend rejects): both are shown by the supplement.
  - Fault smoke (b), the unknown-state arm that FAILED on 8 Dec (fee liquidity inferred): `ack_unknown_prob` 1.0 on hedges, resolved after 10 s: 286 injected (Binance 279, Bybit 7), **economics gate PASS** (was FAIL): the IOC fills are now `LIQUIDITY_FROM_IOC`.
- `pair_gaps8b35_supp.sh` (written after reading the pair; summary `runs/gaps8b35_supp_summary.json`):
  - (b) The switches without the hold: 198 `ORDER_VERDICT` rows (196 ALLOW, 2 REFUSE "oms:insufficient margin: BYBIT, exposure above the last risk tier"), **every row with each venue book's sequence, event id, exchange and receive time, age and state**; 538 `HEDGE_CHAIN_BOOK_COST` rows, **every one with the six contract fields** (example: completion 1.0 static walk, failure 0.0 over 268 chains, residual 0 USD at 60 samples, capital USD 0.0000285 at 5 bps a day for 5 s, funding named missing, the request). Orders and fills equal the off run (736 / 1,078). States: NEW_RISK_BLOCKED at the start, KILLED (margin breach, Binance then Bybit) at 3,718 s, after the parent's last slice (3,594 s): no slice after the kill.
  - (c) The outage placed by a rule on the pair's off run (it starts 1 s before the first Binance order ending 600 s or more after the open; 60 s): **3 injected** (`outage:gateway:blackhole`), 698 orders, 1,001 fills, economics gate PASS.
  - (d) v1_22's own strategy, 180 minutes at 1 SOL, `amend_reject_prob` 0.5: 5 amend requests, 3 confirmed, **2 rejected by the fault**, 0 fallback cancels, 0 fills booked twice, 0 two-live orders, hedged equals filled, economics gate PASS.
- Not run: G1, G3 (owner rule of 1 Dec). A replay positive control of `new_risk_hold` (a run where no stop is on and the slices go out) does not exist in the 8b setup (above); the unit test `test_new_risk_hold_holds_a_parent_slice_on_any_new_quote_stop` covers both sides.

## Step 6 refit with regime cells and Tier 2 quantiles

`step6_fit/run_fit_regimes_tier2.sh` (the replay-delays fit of 7 Dec with `--regimes --tier2`; the fit day only). Table `crypto_MFT_arb_platform/config/arrival_cost_table_2026-10-29_replay_delays_regimes_tier2.json`: 50 cells (Binance, 5 sizes x {all, 3 volatility, 3 spread, 3 liquidity terciles}), quantiles p50, p75, p90, p95, p99 with p95 needing 200 samples and p99 1,000; every cell FITTED (the smallest cell has 3,907 samples: every print is a decision). 1 SOL cells: all p95 1.04, p99 3.98 bps; spread high p95 2.03 bps, spread low 0.98; liquidity low p99 4.14, high 3.04. Boundaries (the Bybit book once a second, terciles of 50,589 seconds): volatility [0.0, 0.98] bps of 1 s mid change (the lower cut is 0: more than a third of seconds have no move), spread [0.993, 0.999] bps, liquidity [995, 1,410] SOL of bid plus ask size at the touch. The cells separate the tail (p95 and p99), not the median (p50 = 0 everywhere). EXPLORATORY, PROXY: public prints and books; every print stands for a maker fill; delays are simulator delays.

## Batch 6: Step 13c hedge-path stage, EMS #1 venue health inputs, fault-drill timing

Audit rows closed: Step 13c "the hedge path is not a timed stage", Implementation Plan EMS #1 "venue health (acknowledgement delay, reject rate) is not a route input", workstreams "fault drills with time to detect and time to a safe state".

### Reuse note

| Gap | EXISTS | CHANGE | NEW |
|---|---|---|---|
| 13c hedge path stage | `session.StageTimer` (bounded wall-clock samples per stage, MR-14) and `TradingSession.latency_report` (`wall_clock_stages`); the replay writes counts only (`session_replay.replay_latency_report`). The 13c harness (`step13c/run_burst_timing.py`) swaps the timer after start. | Key `operations.hedge_path_timing` (absent = off). On, the OMS gets a `stage_hook` (a lambda that reads `session.stage_timer` at each call, so a swapped timer is used) and times `hedge_fill_to_submit_ns`: wall clock from `HEDGE_CHAIN_OPENED` to the chain's first `HEDGE_SUBMIT` when both are in the same event; a first send at a later event (a timer or a deferred schedule) is counted, not timed (`first_sends_at_a_later_event`). The latency report gains `hedge_path` only when on. | Fields `OMS.stage_hook`, `_hedge_path_t0`, `hedge_path_deferred`. No new function. |
| EMS #1 health inputs | `ems/venue_selector.VenueRoleState` and `eligible` (the eligibility checks and their codes), `TradingSession.route_inputs.checks` (per venue and role, with sources), `OMS._classify_reject` (the place every reject passes). | Key `sor.route_health {ack_ms_max, reject_rate_max, window=200, min_answers=20, label}` (absent = off; checked at start). On, the OMS keeps each venue's last `window` first answers (any state past SENT; delay from the order's SENT row; rejected or not); the route inputs add `ack_delay_ok` (median delay <= bound) and `reject_rate_ok` (share <= bound), codes `ACK_DELAY_HIGH`, `REJECT_RATE_HIGH`; fewer than `min_answers` = not judged, passes, and the source says so. Off, the state's three new fields are left out of the record (`_state_row`, used by both writers of a state: `route_inputs_record` and the layer's route record in `ems/layer.py`), so every route record is as before. The first gate run found the layer's writer still used `dataclasses.asdict` (`health_evaluated: false` in every v1_18 route record, identity FAIL on `session_route_decisions.jsonl`); fixed before the gate was rerun, and the test now reads the layer's records on and off. | Tuple `venue_selector.HEALTH_CHECKS`; functions `venue_selector._state_row`, `OMS._venue_health_observe`, `OMS.venue_health_stats`; fields `VenueRoleState.ack_delay_ok`, `reject_rate_ok`, `health_evaluated`; `OMS.venue_health`. Thresholds are the desk's: no default. |
| Fault-drill timing | `step2_tokyo/collect.py` (the Step 2 / 8a collector: hedge-state transitions, residual breaches, unwinds) reads the same safety rows. | Function `fault_drill_timing(safety, fills)` in the collector (a run wrapper, record reading only). Faulted chain = a chain that entered a state outside MAKER_FILLED, HEDGE_PENDING, SUBMITTED, HEDGED, RECONCILED. Time to detect = that state minus the send before it. Time to new risk stopped = to the first HEDGE_ALARM, kill ACTIVE or breaker TRIPPED before the next chain opens. Time to safe = to the booked net position across venues back at zero and held until the next chain opens (an upper bound when other chains are in flight). | Function `collect.fault_drill_timing`, constant `NORMAL_HEDGE_STATES`. |

### Tests

Class `GapsBatch6_8Dec` (five) in `tests/test_phase3.py`: the stage is recorded only when on and the ledger events are identical on and off (the v1_5 test replay); the first answer and its delay are counted once, the window keeps the last N; a slow venue gets ACK_DELAY_HIGH and a rejecting one REJECT_RATE_HIGH, no answers = passes, absent = records as before; bad settings refused at start; schema and registry rows. Related files before the gate: 564 passed (test_phase3, test_impact_fit, test_queue_adapter, test_session_replay); after the layer fix: batch 6 class 5 passed, S4 class 4 passed; the full suite in the gate below.

### Fault-drill timing on the 7 and 8 Dec Mac fault arms (`step2_tokyo/fault_drill_timing_8dec.json`)

Event time, v1_20 replay, 29 and 30 Oct, EXPLORATORY simulated faults. Median seconds.

| Arm | Faulted chains | First abnormal state | Detect | New risk stopped (chains with a stop) | Safe (median / max) |
|---|---|---|---|---|---|
| 29 ghost hedge | 1 | UNKNOWN | 2.0 (the report deadline) | 1.0 (1) | 58.0 / 58.0 (the late fill re-opens the net; its flatten ends it) |
| 30 ghost hedge | 1 | UNKNOWN | 2.0 | 1.0 (1) | 58.1 / 58.1 |
| 29 unknown state | 8 | UNKNOWN | 2.0 | 0.013 (1) | 0.0 / 0.0 (resolved at the query) |
| 30 unknown state | 4 | UNKNOWN | 2.0 | 0.014 (1) | 0.0 / 0.006 |
| 29 hedge down 30 s and 5 min | 3 | REJECTED | 0.007 | 0.029 (1) | 0.002 / 0.006 (unwound) |
| 30 hedge down 30 s and 5 min | 4 | REJECTED | 0.006 | 0.007 (1) | 0.012 / 0.020 |
| 29 disconnect, maker stream gap (seed-placed: the same hash, see batch 3) | 2 | REJECTED | 0.004 | none | 0.26 / 0.26 (retried) |
| 30 maker stream gap | 7 | REJECTED | 0.006 | none | 0.26 / 0.26 |

Every faulted chain reached a safe state before the next chain opened. Detection of a lost report is the 2 s report deadline by construction; a gateway reject is seen at the venue's answer (3 to 12 ms simulated). The rule-placed outage arms of 8 Dec (`f_hedge_disconnect_r`, `f_maker_stream_gap_r`) and the three new fault kinds ran in the Mac s2s8 queue that the disk guard stopped (NOT RUN); they are read with this collector when rerun.

### Gates (`gates/gaps8b6/`)

Tree: committed heads (outer 766b876, core 3952666) plus the batch 6 files (`tree.txt`).
- Tests (99 files, -n 4): 3150 passed, 2 failed, both wall-clock timing tests in `test_live_feed_a9.py` (rotation bound 5 ms, arrival stamp) while S4, three S2 replays and the gate ran (load 8 to 10). `test_live_feed_a9.py` alone under that load: 1 failed (one rotation 7.7 ms). Alone again with my S3 replays paused (SIGSTOP, then SIGCONT; event-time replays, nothing they write depends on wall time): **33 passed** (`tests_a9_alone_quiet.out`). Batch 6 does not touch the recorder.
- v1_18 3-hour identity: **26/26 equal**. (The first gate run of this batch FAILED here: `session_route_decisions.jsonl` carried `health_evaluated: false`; see the reuse note. That run is kept outside the repo, not as a result.)
- G0: PASS.
- Pair (`pair_gaps8b6.sh`, `runs/gaps8b6_summary.json`): v1_20 off, HEAD vs new: **identical, 31 files**. The v1_22 parent (29 Oct w1) off, HEAD vs new: orders, fills, signals and routing rows **equal** apart from the ledger row id (736 orders, 1,078 fills each). The parent with `operations.hedge_path_timing`, `latency_report` and `sor.route_health` (bounds no venue can fail): orders, fills and signals **equal to off**; latency report `hedge_path` present, 538 `hedge_fill_to_submit_ns` samples, 0 first sends at a later event; 2,260 route states, all with the health fields, 0 failed; economics gate PASS on and off.
- Not run: G1, G3 (owner rule of 1 Dec).

## S4: the learnt table (offline, recorded prints)

### Reuse note

| Job | EXISTS | CHANGE | NEW |
|---|---|---|---|
| Per-second book and prints of a recorded session | `impact_prep.prep_capture(observer=)`: the walk of a recorded session that the impact fit uses. | Read through its observer. | Function `book_tape`. |
| Fill of a resting child in one period | The core's maker fill path (`simulation/queue_adapter`, `fill_engine.MakerExecutor`, queue v2) runs inside a replay, one session at a time. A learnt table needs every (state, action) pair of every period of a day evaluated, millions of evaluations: a replay per cell is not practical. | none in the core. | `s4_period`: an offline counterfactual with the same rule as the replay's: a fill needs a recorded print (a print through the price fills up to its size; a print at the price only after the displayed queue ahead at arrival); cancels never credited; the rest is taken by walking the recorded levels. Labelled as an offline approximation, not the replay's fill engine. |
| Backward induction over (time left, units left, spread, take cost) | none (S1 is a closed-form schedule, `venue_selector.adaptive_child`). | none | `s4_learnt_table`, `s4_evaluate`, `_s4_buckets`, `_tape_at`, `_walk`; CLI `impact_prep learnt-table`. |

Tests: class `S4LearntTable8Dec` (four) in `tests/test_impact_fit.py`. Run: `speed_s3/run_s4.sh` (fit 29 Oct, held out 30 Oct, 735 SOL, one hour, actions -1, 0, +1, +2, +5 ticks, fees bybit_perp_supreme_vip 0.00 / 3.00 bps, delay 5 ms ASSUMED).

**A flaw in the first version, found in its own output and fixed before any S4 result is reported.** In sample, the learnt table should cost no more than any constant policy; the first run's table cost 3.31 bps (4 steps) against 2.16 for resting at the touch, and its root value said -1.72 bps. Cause: each decision was priced against the episode's arrival mid and the next state's value was averaged over all episodes, so the price move that left a resting order unfilled was averaged away instead of being charged to the episode that waited (the adverse selection of waiting). Fix (`s4_learnt_table`): each decision is priced against the mid at that decision plus the mid's move to the next decision on the units left; summed over an episode this is the cost against the arrival mid. Test `test_the_wait_is_charged_to_the_episode_that_waited` (two kinds of episode meeting in one state): the first version pays 2.50 bps, the fix 1.50 (checked by loading the first version into the test). The first run's output is kept, renamed `speed_s3/s4_first_version_wait_not_charged*`; it is not a result.

### S4 results (`speed_s3/s4_learnt_table_29oct_fit_30oct_heldout.json`, `s4.log`)

EXPLORATORY: offline, simulated resting fills from recorded Bybit prints (fill rule unvalidated), buy 735 SOL in one hour, one episode every 600 s (episodes overlap: the hour blocks of the bootstrap are the unit), fees 0.00 / 3.00 bps, delay 5 ms ASSUMED. Cost in bps of quantity x arrival mid, fees in, + = a cost. Fit 29 Oct (77 to 78 episodes), held out 30 Oct (136 to 137). No missing next state, no decision without a book.

| Steps x levels | Table, fit | Best constant, fit | Table, held out | Offline TWAP, held out | Best constant, held out | Table p95 / TWAP p95, held out | Table - TWAP, held out (95% CI, 23 hour blocks) |
|---|---|---|---|---|---|---|---|
| 4 x 4 | 1.48 | 2.16 (rest at the touch) | 4.75 | 3.70 | 3.89 (+2 ticks) | 36.4 / 72.7 | +1.06 (-9.9, +11.9) |
| 4 x 8 | 1.72 | 2.16 | 4.75 | 3.70 | 3.89 | 36.4 / 72.7 | +1.06 (-9.9, +11.9) |
| 8 x 4 | 2.81 | 2.92 (+1 tick) | 4.30 | 3.66 | 3.97 (+1 tick) | 10.5 / 70.4 | +0.64 (-12.1, +13.5) |
| 8 x 8 | 2.83 | 2.92 | 4.28 | 3.66 | 3.97 | 10.8 / 70.4 | +0.63 (-12.1, +13.5) |

Reading: in sample the table now beats every constant policy, as backward induction should. On the held-out day it is the dearest of the passive choices: it loses to the offline TWAP and to resting one or two ticks through the touch, and every interval against TWAP includes zero. One fit day is too little; the table learnt 29 Oct's falling market (offline TWAP's -6.7 bps in sample is that fall, not skill). What it does do is cut the tail: p95 10 to 36 bps against TWAP's 70 to 73, because it does not leave a large remainder to the end of the hour. The offline TWAP is not the replay's TWAP (no behind IOC, no hedge, one venue): no like-for-like claim against S3. **Verdict: S4 is not adopted; the table stays research only, read by nothing.** A second fit day and a held-out day outside 29 and 30 Oct are the next data it needs.

## S3 finding: the OMS ahead check refused the adaptive children

Found while checking the mechanics of the first S3 runs (see `speed_s3/S3_PREREGISTRATION.md`, dated note of about 07:45 UTC, and `speed_s3/SPEED_RESULTS.md`).
- In every enforce run, 75 to 95% of slices were refused `PARENT_AHEAD_OF_SCHEDULE`: 166 to 452 per run.
- The S1 gate had counted decisions as enforced, never sends refused, so it missed this. Its enforce smoke (completion 94.1%) was already affected.

### Reuse note

| Item | EXISTS (how found) | CHANGE | NEW |
|---|---|---|---|
| The ahead check | `grep -rn PARENT_AHEAD_OF_SCHEDULE` over the core: one place, `ems/layer.IntentObserver._parent_refusal`. It pauses every increment of a parent whose fills are ahead of the observer's fixed `schedule` (`schedule_urgency`). | When the observer holds an adaptive due, ahead = the parent's fills reach what the adaptive path has asked for (`PARENT_AHEAD_OF_ADAPTIVE_PATH`). Otherwise the fixed schedule's check runs, as before. | Field `IntentObserver.adaptive_due` (None = as before). |
| What the path asked for | `TradingSession._sor_slice` already keeps `_sor_adaptive_due` (filled + working + child at each enforced decision; None on a fallback) for its own resend rule. | Under `adaptive: enforce` the session copies it to the observer at each decision. | None. |

### Tests

`test_s1_enforce_the_oms_ahead_check_reads_the_adaptive_path_not_the_fixed_schedule` in `tests/test_phase3.py`. A parent of 150 with 60 filled at 1 s, where the fixed schedule has 50 due:
- The adaptive child passes the OMS.
- With the observer's due cleared (the old check), the same child is refused `PARENT_AHEAD_OF_SCHEDULE`.
- With the due at 60, an increment is refused `PARENT_AHEAD_OF_ADAPTIVE_PATH`.
- A fallback and shadow leave the due unset.

Targeted run: S1, pacing and batch 6 tests, 21 passed.

### Gates (`gates/s3fix/`)

Tree: committed heads (outer 4ed6082, core 2c588f0) plus the fix's three files.
- Tests (99 files, -n 4): **3,153 passed**, 4 skipped, 13 xfailed, 0 failed. The recorder timing file alone: 33 passed.
- v1_18 3-hour identity: **26/26 equal**. G0: **PASS**.
- Pair (`pair_s3fix.sh`, `runs/s3fix_summary.json`):
  - v1_20, 180 minutes, HEAD vs new: **identical, 31 files**.
  - The S3 parent, arm twap (no enforce), 29 Oct w1, HEAD vs new: orders, fills, signals and routing rows **equal** apart from the ledger row id. So the first S3 twap and chunks runs stand.
  - Arm adaptive, 29 Oct w1:

    | | Old tree (first S3 run) | New tree |
    |---|---|---|
    | Slices | 299 | 77 |
    | Refused `PARENT_AHEAD_OF_SCHEDULE` | 232 | **0** |
    | Other refusals | 0 | 1 insufficient margin |
    | Fills | 712 | 983 |
    | Parent filled at expiry | 4,610.8 SOL | 4,913.7 SOL |
    | Economics gate | PASS | PASS |

    Every decision on both trees is enforced.
- Not run: G1, G3 (owner rule of 1 Dec).

## Tokyo finding of 9 Dec: the plan record crashed when the fixed hedge venue was refused

Found while collecting the Tokyo Step 8a queue (folder `~/cmft_step8p_20261207T171734`, core f5c69f7).
- The arm 30 Oct `stressed_enforce` ended rc=1 twice, the run and its `_r2`, with `KeyError: 'reasons'`.
- The path: `oms._hedge_open_chain`, then `venue_selector.split_hedge`, then `route_fallback`.

Cause:
- `split_hedge` (7c/7e, the plan's record of what it means for the fixed pair) passed `route_fallback` a fixed-pair entry with only `rest`, `hedge` and `eligible`.
- When the fixed hedge venue was not scored at that moment (refused by the risk checks under the stressed faults), `route_fallback` took the NO_ROUTE branch. That branch reads `fixed_route_now["reasons"]`, and the replay stopped.
- The same function exists unchanged at HEAD (core ee73028), so any plan_choice run where the checks refuse the fixed hedge venue would crash.

Reuse note:
- EXISTS: `ems/venue_selector.route_fallback` (D2) and `rank_routes`, whose route entries carry `reasons`. `split_hedge` builds the only entry without them (searched: `grep route_fallback(` in `src/crypto_stat_arb`, three call sites).
- CHANGE: `split_hedge` gives the entry `reasons`:
  - `DROPPED:<reason>` for each reason the checks gave;
  - `NO_BOOK` when the venue is usable but has no levels;
  - `NOT_AVAILABLE` otherwise.
  It is empty when the venue is scored, so a healthy fixed pair is recorded as before.
- NEW: none (one test).

Test: `Step7PlanChoiceAtTheHedge.test_the_fixed_hedge_venue_refused_by_the_checks_is_recorded_not_a_crash`. It fails without the change and passes with it. The 28 plan tests of that class pass.

The same queue also showed the disk guard at work, which is not a code change:
- At 20:17 to 20:18 UTC on 8 Dec, Tokyo's free disk fell below 4 GB, and every queue's guard stopped its runs (rc=143):
  - Step 8a: 6 runs;
  - Step 2: 4 runs;
  - Step 4: the 100 SOL arm;
  - the 3 Dec S3 queue.
- The cause was one run, Step 8a 30 Oct `stressed_fixed`. Its `session_safety_events.jsonl` reached 4.36 GB.
- What flooded the log: in the first 300 MB, UNWIND_VENUE_SKIPPED and UNWIND_VENUE_AVAILABLE about 388k times each, and RESIDUAL_DETECTED about 194k times, on a 0.01 SOL residual.
- This is the one-lot residual of the 7 Dec 8b finding: below Binance's minimum and unclosable on Bybit. The fix there is `oms.unwind_leave_closable`, OFF in v1_22; turning it on in a profile needs the owner. The records are written at every evaluation, with no rate limit. An existing switch already limits them: `oms.residual_events_on_change` (owner 3 Dec, queue item 4), a row only on a state change, repeats counted; it is OFF in v1_20, v1_21 and v1_22. Turning it on in the pinned v1_20 needs the owner's exception (added 9 Dec).

## Added in this order

Filled per batch.

- S3 finding: no new source file, class or function. New field `IntentObserver.adaptive_due`; new refusal text `PARENT_AHEAD_OF_ADAPTIVE_PATH`. One test. Run wrappers `gates/pair_s3fix.sh`, `speed_s3/queue_speed_tokyo.sh`, `speed_s3/list_s3_rerun.txt`, `speed_s3/list_s3_tokyo_03dec.txt`. Results `speed_s3/SPEED_RESULTS.md`, `speed_s3/s2_summary_mac_8dec.json`.

- Batch 6 and S4: no new source file or class.
  - Batch 6: functions `venue_selector._state_row`, `OMS._venue_health_observe`, `OMS.venue_health_stats`; tuple `venue_selector.HEALTH_CHECKS`; fields `VenueRoleState.ack_delay_ok`, `reject_rate_ok`, `health_evaluated`, `OMS.stage_hook`, `OMS._hedge_path_t0`, `OMS.hedge_path_deferred`, `OMS.venue_health`; keys `operations.hedge_path_timing`, `sor.route_health` (schema, registry); codes `ACK_DELAY_HIGH`, `REJECT_RATE_HIGH`; stage `hedge_fill_to_submit_ns`. Run-wrapper function `step2_tokyo/collect.fault_drill_timing` (records only). Tests: class `GapsBatch6_8Dec` (five). Wrappers `gates/pair_gaps8b6.sh`, `speed_s3/outages_s3.py` (S3 venue-down windows), `speed_s3/list_s3_stress.txt`; `run_speed.sh` gains the stress arms `<arm>_thin`, `<arm>_down`. Results `step2_tokyo/fault_drill_timing_8dec.json`.
  - S4: functions `impact_prep.book_tape`, `_tape_at`, `_walk`, `s4_period`, `_s4_buckets`, `s4_learnt_table`, `s4_evaluate`, CLI `learnt-table` (an offline counterfactual; see the S4 reuse note for why not the replay's fill engine). Tests: class `S4LearntTable8Dec` (four). Wrapper `speed_s3/run_s4.sh`.

- Batches 3 and 5: no new source file or class.
  - Batch 3 functions: adapter method `_duplicated` and set `_race_cancels` (fault kinds), `TradingSession._sor_require_test_profile` (the TEST-profile check, written twice before, now one). Summarizer functions `arrival_cost`, `unhedged_time_weighted`, `_life` (step8b/summarize.py, a run wrapper). Fields `HedgeFaultConfig.duplicate_report_prob`, `cancel_race_prob`, `cancel_race_s`, `amend_reject_prob`; `VenueOrderStatus.liquidity`; marker `LIQUIDITY_FROM_IOC`. Keys `sor.parent.algo.child_tactic`, `adaptive_settings.fixed_inputs` (registry rows, and rows for the four fault keys and `hedge_faults.outages`). Record field `PARENT_OPENED.arrival_mids`.
  - Batch 5 functions: `TradingSession._session_state_step`, `_order_verdict`, `_plan_refusal` (three copies became one), `_dispatch_checked` (the old `_dispatch` body, renamed; `_dispatch` wraps it); `OMS._estimate_contract`; `venue_selector.consolidated_levels`; `metrics.prediction_drift`. Tuple `SESSION_STATES`; rows `SESSION_STATE`, `ORDER_VERDICT`; keys `sor.parent.new_risk_hold`, `operations.session_states`, `operations.order_verdict_record`, `execution.hedge.capital_rate_bps_per_day`; field `HedgePolicy.capital_rate_bps_per_day`; arguments `fit_dynamic_cap_table(quantile_min_samples=)`, `row_for(fallback_to_all=)`; `impact_prep arrival-table --tier2`.
  - Tests: class `FaultKinds8Dec` (four) in test_queue_adapter.py, one in test_economic_ledger.py, one in test_session_replay.py, four S3 tests in test_phase3.py, class `GapsBatch5_8Dec` (nine) in test_phase3.py; the regime-cell test in test_core_hedge_scenarios.py now expects the Tier 2 fallback.
  - Run wrappers and results: `gates/pair_gaps8b35.sh`, `gates/pair_gaps8b35_supp.sh`, `step6_fit/run_fit_regimes_tier2.sh`, `speed_s3/run_speed.sh`, `speed_s3/queue_mac.sh`, `speed_s3/list_s2.txt`, `speed_s3/list_s3.txt`, `step2_tokyo/disconnect_windows_rule_8dec.json`; env hooks `XARGS` (step8b/run_step8b.sh) and `OBS_KEEP_EXTRA` (sor_desk_5dec/tokyo_part9/run_obs_ems.py), both unchanged when absent. Table `config/arrival_cost_table_2026-10-29_replay_delays_regimes_tier2.json`.

- Tokyo finding of 9 Dec: no new file, class or function; one test (`test_the_fixed_hedge_venue_refused_by_the_checks_is_recorded_not_a_crash`).
- Batch 4 (S1): no new source file or class. New functions: `venue_selector.adaptive_child` (the speed rule), `venue_selector.book_eta` (eta from the book), `venue_selector.flow_cost_bps` (the flow cost law, record only), `AdverseFeatures.on_value` and `AdverseFeatures.vol_abs` (the net-gap series and its sigma), `TradingSession._sor_adaptive` (the child of a slice), `TradingSession._sor_adaptive_check` (the settings). New tuples `ADAPTIVE_*` in venue_selector. New keys `sor.parent.algo.adaptive`, `sor.parent.algo.adaptive_settings` (registry rows). New run wrapper `gates/pair_s1.sh`. New tests: class `AdaptiveChildS1` in test_venue_selector.py (seven), five in test_phase3.py.
- Batch 2: no new file or class. New functions: `OMS._hedge_plan_dispatch` (sends an enforced plan's venue pieces and chunks), `ExecutionLayer._parent_caps` (the start caps, moved out of `_open_parent` unchanged), `ExecutionLayer.admit_parent_increase` (an increase passes the start checks for the time left). New ledger row `HEDGE_PLAN_DISPATCH`; new field `OMS.plan_stats`; new keys `execution.hedge.plan.enforce_scope`, `execution.hedge.plan.weights.unknown_term_bps`, `sor.parent.amend.increase`. New tests: eight (above).
- Batch 1: no new file or class. New functions: `OMS._regime_sample` (one regime sample per venue per second), `OMS._estimate_regime_cells` (the regime cells beside "all"), `OMS._estimate_impact` (the fitted curve's peak per venue), `CurveImpact.range_status` (pure form of the range check, so the estimate does not count). New field `DynamicCapTable.regime_boundaries`. New tests: one in `test_shortfall_split.py`, two in `test_core_hedge_scenarios.py`, one in `test_impact_fit.py`.
