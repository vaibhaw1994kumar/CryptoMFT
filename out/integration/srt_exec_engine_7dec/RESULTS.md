# SRT execution engine: what the 7 Dec note and CoinRoutes ask for, against the code (owner, 7 Dec: "Implement all what is missing")

The owner's words: "Implement all what is missing with respect to coinroutes and the the content I pasted earlier". The content pasted earlier is the note "SRT EMS/SOR: building an institutional liquidity-seeking and liquidity-taking execution system" (sections 1 to 13). CoinRoutes' pages were read on 7 Dec (`out/integration/exec_benchmarks_7dec/RESULTS.md` has the source of the benchmark definitions).

**Superseded as the working plan (7 Dec):** the owner's build instructions of 7 Dec (Steps 0 to 13) replaced this list. The work and its results are in `out/integration/sor_ems_build_7dec/` (one results file per step). This file stays as the map of what was asked against what existed.

Rules this order is built under (CLAUDE.md): extend the existing module, never a second function for one job; a new source file or class needs the owner's yes; every new behaviour is behind a switch that is OFF; no model is trained on the simulator's own fills; no synthetic depth; one change at a time, measured.

## 1. The map: each item of the note, where it already is, what is missing

Status words: HAVE = built and on the candidate's path. BUILT OFF = built, no profile or only a TEST profile uses it. PART = some of it. MISSING = nothing does this job. NEEDS DATA = cannot be built honestly from what is recorded.

### Note section 3 and 4: the three things to predict, and the three tiers

| Item | Where it is | Status | Missing |
|---|---|---|---|
| Tier 1: book walk for the size, one venue | `orderbook.walk`, `metrics._vwap_levels`, `simulation/impact.DisplayedDepthImpact.walk_cost` / `effective_depth_within_cap`; the hedge cap `size_aware` uses it | HAVE | nothing |
| Tier 1: several venues, fee-aware, notional limits, lot and minimum rules, unfilled quantity | `ems/venue_selector.split_taker`, `split_hedge`, `_fit_split_to_rules` | BUILT OFF (called from `oms.py` only with `hedge_venues`; one hedge venue in v1_20) | one answer that gives, for several price caps at once, the quantity inside the cap, the price after fees and what stays unfilled |
| Tier 1: stale or missing book is "unavailable", never a price | book gate (`book_gate.py`), `VenueRoleState.feed_healthy`, the chain's `basis` labels | HAVE | nothing |
| Tier 2: will the displayed size still be there (survival, cancel-to-trade, flicker, gap depth, spike) | `simulation/venue_state.VenueState.depth_quality`; `impact.fill_range_totals` (pessimistic / expected / optimistic size in the cap) | PART: computed and journaled as routing evidence; on in v1_20 for the entry depth check only | a cost **distribution** at arrival (p50, p90, p95, p99) and a completion probability, conditional on the latency |
| Tier 2: fill probability of an IOC by distance through the price, with a deadline | `ems/ioc_policy` (the flicker law and the attempt programme), `ems/ioc_runtime` | BUILT OFF (old engine only; the session never builds it) | wiring to the session; a law fitted on the recorded days |
| Latency cost kept apart from impact | cost chain: `delay_market`, `notification_processing_drift`, `routing_drift` against `execution_walk` | HAVE (realised). The decision reads a fixed table (`expected_hedge_move_bps`, March 2024) | a table from the recorded days; `delay_estimate_s` at the decision |
| Tier 3: incremental impact beyond the walk | `simulation/impact.CurveImpact` (level 2), `ImpactOverlay` (level 3), `new_backtest/impact_fit.py` | BUILT OFF; the fit is a proxy from public flow on one day | NEEDS DATA: our own fills on mainnet. Public flow cannot identify our own impact |
| No double count between walk and impact | `impact.WalkCost`, the tier summary (`record_tier1`) | HAVE | nothing |

### Note section 5: the hedge-cost prediction service and the objective

| Item | Where it is | Status | Missing |
|---|---|---|---|
| One request and one response for the cost of a hedge action | three partial places: `strategies/arb_strategy._decision_estimate` (the signal's estimate, 4 fields "missing"), `session_replay._routing_evidence` (depth quality, impact, split), `session._route_inputs` (`RouteCost`, 7 of 10 terms None) | PART | ONE function that all three read, so no caller holds its own estimate |
| Response fields: static cost, arrival cost, impact, fees, completion, quantiles, failure probability, residual-risk cost, confidence status | static cost, fees, impact (when a curve is set), `p_fail x loss_fail` (ASSUMED placeholders) exist; | PART | arrival cost, completion, quantiles, residual-risk cost, a status per field (validated / provisional / extrapolated / unavailable) |
| Objective J(a) = expected cost + tail + residual + deadline weights | `venue_selector.route_score` adds the evaluable terms; `ioc_policy.solve` has the deadline and inventory penalty (phi) | PART | the tail and residual terms have no value (`tail_risk_bps`, `residual_risk_bps` are None) |
| Hard limits stay with the risk engine | `ems/risk.py`, `risk.py`, `one_hedge_child`, `risk_reservation` | HAVE | nothing |

### Note section 6: the five algorithms

| Algorithm | Where it is | Status | Missing |
|---|---|---|---|
| A. Liquidity-taking hedge optimiser (venue, size, cap, split; retry only the remainder) | `IOC_CAPPED` with the size-aware cap; `hedge_lifecycle.py` retries the actual remainder; `split_hedge` + `settle_split_hedge`; `route_slice` | HAVE for one venue; BUILT OFF for several (v1_22, TEST) | choosing among caps and plans by the cost distribution, not by the walk alone |
| No blind parallel IOCs; central reconcile | `one_hedge_child: enforce`, `settle_split_hedge`, bounded pieces | HAVE | nothing |
| B. Liquidity-seeking hedge (rest, wait, reprice, switch, stop) | `ems/tactics/passive.py` (the maker leg only); `split_single_venue` (rest against cross, Cont and Kukanov; record-only); `new_backtest/fill_model_queue.py`, `fill_label.py` | PART: nothing rests a **hedge** | a resting hedge order with a deadline in the OMS; a fill-probability and wait-cost input. NEEDS DATA for calibration: passive fills of our own |
| C. Adaptive maker/taker controller | `ems/tactics/base.choose_tactic` (9 rules, liquidity-aware and fill-range options) | BUILT OFF, and refused with pairing `maker_taker` (`ems/config.py`) | allowing it on the arb hedge; `expected_wait_cost_bps` and `expected_fill_time_s` have no feeder |
| D. Multi-venue allocator with shared capacity | `split_hedge`, `layer.leg_venue_rooms`, `ems/risk.py` reservations, `sor.venue_budgets`, parent child rules | BUILT OFF (v1_22) | nothing structural; it has never run against real three-venue fills |
| E. Residual and emergency controller | `hedge_lifecycle.py`, `oms.py` (query before replace, unwind band, 3 attempts, persistent alarm), residual hold 5 s / kill 30 s, `unwind_maker_venue_first`, incident capture | HAVE | switching the hedge to another venue after a venue failure exists only with `hedge_venues` |

### Note sections 8, 9, 12: data, measurement, evaluation

| Item | Where it is | Status | Missing |
|---|---|---|---|
| One chain from the maker fill to every hedge child, with the books at each step | intent journal, `session_cost_chain.jsonl`, `session_route_decisions.jsonl` (hash-chained) | HAVE in the replay; paper and live do not write the chain | the chain in paper sessions |
| A. Execution shortfall | `metrics.shortfall_split`, the chain | HAVE | nothing |
| B. Book-walk prediction error (decision against arrival) | chain: H0 at the filled size to H3 | HAVE | nothing |
| C. Markouts at several horizons | `markout_views` (0.05 to 30 s), `hedge_completion_markouts` | HAVE | nothing |
| D. Incremental impact with a counterfactual | `impact_fit.py` (public flow, labelled OBSERVATIONAL_PUBLIC_FLOW) | PART | NEEDS DATA |
| E. End-to-end hedge cost | pair ledger, pair economics, the chain | HAVE | p95 / p99 of it as one reported table |
| CoinRoutes' five benchmarks | cost calculator, interval VWAP, pre-order VWAP: built 7 Dec (`exec_benchmarks_7dec`) | PART | far side and mid across venues |
| CoinRoutes' liquidity metric (cost at a large size less cost at a small size) | none | MISSING | a function and a per-run series |
| Section 12 table (completion ratio, time to hedge, unhedged notional-time, partial and timeout rate, predicted against realised, per-venue net cost, escalation frequency) | spread over `lifecycle_report`, `pair_economics`, `ems_path_coverage`, `cost_records` | PART | one table per run with these twelve rows |
| Predicted against realised, drift alarm (the note's ExecutionTCA and ModelMonitor) | `metrics._cost_chains` (believed against realised), `calibration.py` (latency), `tca.BasicTCA` | PART | a per-term error table and thresholds |
| Three datasets, chronological split, walk-forward | `fill_label.WalkForwardCalibrator`, `session-wf` | PART | NEEDS DATA: two recorded days are not a training, calibration and holdout period |
| Four baselines on the same periods | fixed route (v1_20), dynamic role and split (v1_22) | PART | the comparison run, once the optimiser exists |

### CoinRoutes rows not already covered above

| Item | Status | Missing |
|---|---|---|
| One merged fee-adjusted book across venues | PART: `split_taker` merges levels by price after fee for one walk | a consolidated best bid and offer as a reported quantity (it comes with the far-side and mid benchmarks) |
| A short-term signal for where to post | MISSING | a design decision: no signal has been specified or validated |
| Opportunity cost of unfilled size in the shortfall | PART: `metrics.opportunity_cost` per parent; the chain skips pairs not fully hedged | the unhedged part in the chain |

## 2. Build order (the note's own phases)

| Batch | What | Changes a decision? | Needs |
|---|---|---|---|
| 1 | Cost calculator, interval and pre-order VWAP benchmarks | no | built 7 Dec (core 2b75d78, outer 88deb99) |
| 2 | Measurement: far side and mid benchmarks, the liquidity metric, the section 12 table | no | nothing |
| 3 | The single hedge-cost answer (note section 5), record-only: every field with a value or a named reason it has none; the route record reads it | no (OFF) | nothing |
| 4 | Arrival-cost distribution and completion probability from the recorded books | no (a fit, status PROVISIONAL) | the owner's word on which recorded days may be used for a fit |
| 5 | Taking optimiser: choose cap and plan by the distribution (objective J) | yes, behind a switch that is OFF | batch 4; the owner's weights for tail, residual and deadline |
| 6 | Seeking and the adaptive controller on the arb hedge | yes, behind a switch that is OFF | a design the owner approves (a resting hedge changes the strategy contract) |
| 7 | Impact calibration and the four-baseline comparison | no | mainnet fills |

Reuse notes for each batch are written below, before its code.

## 3. Batch 2: measurement (no decision reads it)

### Reuse note (written before any code)

**EXISTS**

| Job | Where |
|---|---|
| The benchmark fields of a hedge child and their inputs | `metrics._chain_benchmarks`, `session_replay._cost_chain` (batch 1, 7 Dec) |
| Quantiles of a list with a status | `metrics.distribution_stats`, `metrics.quantile` |
| Hedge completion, unhedged-interval distribution, chains by final state, retries, residual exposure, markouts | `metrics.lifecycle_report`, `metrics.pair_economics` |
| Believed against realised per hedge child | `metrics._cost_chains` (`believed_net_bps`, `realised_net_bps`, `shortfall_bps`, each term) |
| A per-second sample of the books in the replay | `session_replay` (`regime_sample`, one row per second of the maker book) |
| A walk of several venues' levels after fees | `ems/venue_selector.split_taker` |
| A measure of the cost of depth (large size against small size) | none found (searched `liquidity_metric`, `depth_cost`, `cost_to_trade`) |

**CHANGE**

1. `metrics._chain_benchmarks`: two more fields, completing CoinRoutes' five: `hedge_vs_far_side_bps` (the best hedge-side touch over the cost-calculator venues at H2) and `hedge_vs_mid_bps` (the mid of the best bid and best ask over the same venues at H2). `BENCHMARK_TERMS` grows from six to eight; two `COST_DICTIONARY` rows.
2. `metrics._cost_chains`: the result gains `chain_hedge_quality`, the note's section 12 rows that the chain can answer, each from `distribution_stats` with p99 beside: hedge cost from the maker fill (`hedge_latency_drift + execution_walk + the hedge fee`), cost against the decision-time walk, cost against the arrival-time book (`execution_walk`), predicted less realised (`shortfall`), time to hedge, and the same by hedge venue; plus the unhedged notional-time. The rows that `lifecycle_report` already gives (completion, final states, retries, markouts) are named there, not recomputed.
3. `session_replay`: passes both touches of each cost-calculator venue; writes `chain_hedge_quality` into the manifest's `cost_chain` block; and, with the new switch below, samples the liquidity metric once a second.
4. `distribution_stats` is not changed: the p99 beside each row is read with the existing `metrics.quantile`.

**NEW**

- Function `metrics.liquidity_metric(venues, small_usd, large_usd)`: the cost in bps of taking `large_usd` less the cost of taking `small_usd`, each side, over the given venues' levels after taker fees (`split_taker` does the walk). Null when the levels cannot fill the large size. Nothing existing measures this.
- Switch `liquidity_metric` (a block: `small_usd`, `large_usd`; absent = off, no profile sets it): the replay writes `session_liquidity_metric.jsonl`, one row per second. A new output file needs its own switch.
- No new file in `src/`, no new class.

**Limits stated before building**

- The view books hold the levels the feed carries. If they cannot fill `large_usd` the row says so; the default sizes are CoinRoutes' (USD 25,000 and 1,000,000) and are ASSUMED for SOL.
- "Predicted against realised" compares the signal's believed net edge with the realised one. It is not a test of a cost model: the decision has no arrival or impact model yet (batches 3 and 4).

**Order of work changed (7 Dec):** another session is editing core `metrics.py` and outer `session_replay.py` (its own order: pairs not fully hedged in the cost chain). One session edits a file at a time, so batch 2 waits for its commit. The parts of batches 3 to 5 that live in other files are built first.

## 4. Batches 3 to 5, the pure parts: one hedge-cost answer, the arrival table, the plan chooser

Note section 5 asks for one answer to "what does this hedge action cost, how uncertain is it, and what if it fails", with a status on every field, and section 6 A asks the router to compare complete plans at several price caps. Nothing here is read by a decision: these are pure functions, and no session calls them until a switch is added (a later batch, with its own note).

### Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` and `src/new_backtest` for `hedge_cost`, `arrival`, `quantile`, `completion`, `p_complete`, `cap`, `objective`, and read `ems/venue_selector.py`, `simulation/impact.py`, `new_backtest/impact_prep.py`, `impact_fit.py`):

| Job | Where it already is |
|---|---|
| Fee-aware walk of several venues' levels, with what stays unfilled | `ems/venue_selector.split_taker` (`TakerVenue`, `SplitResult`). **The walk is not written again**: the new answer calls it once per price cap |
| The cost terms of a route and their sum | `venue_selector.COST_TERMS`, `RouteCost`, `route_score`: four of the terms the note asks for (`latency_drift_bps`, `miss_cost_bps`, `tail_risk_bps`, `residual_risk_bps`) have a name there and no value. The new answer is what can give them one |
| Size inside a cap under a survival number | `simulation/impact.fill_range_totals` (three ASSUMED multipliers, not a measured distribution) |
| A walk of a recorded live session through the replay's view books, sampling both venues | `new_backtest/impact_prep.prep_capture` (100 ms grid of mid and depth, and every print) |
| A fit from those samples, with bootstrap and a holdout rule | `new_backtest/impact_fit.py` (the impact fit of 1 Dec; public flow) |
| The IOC attempt programme with a deadline | `ems/ioc_policy.py` (built only by the old engine). It chooses how far through the price to go from a flicker law; it has no cost distribution and no venues |
| A distribution of the hedge cost when the order ARRIVES (after the latency), and the chance the size is still inside the cap | none found |
| One function that returns static cost, arrival cost, fees, completion, quantiles, failure, residual and a status per field | none found: three partial places (`arb_strategy._decision_estimate`, `session_replay._routing_evidence`, `session._route_inputs`) |
| A choice among plans by expected cost plus tail, residual and deadline weights | none found (`route_score` adds the terms that have a value; no weights) |

**CHANGE**

1. `src/crypto_stat_arb/ems/venue_selector.py`: three new pure functions (below). Nothing existing changes.
2. `src/new_backtest/impact_prep.py`: the loop of `prep_capture` that feeds a recorded session into the view books moves into a generator, `iter_capture`, so a second reader of a recorded session does not copy it. `prep_capture` returns the same arrays (its tests pin them). A new mode `arrival` collects the arrival samples.
3. `src/new_backtest/impact_fit.py`: a new mode `arrival` builds the table from the samples of the fit days and checks it on a later day.
4. Tests: `tests/test_venue_selector.py`, `tests/test_impact_fit.py`.

**NEW** (functions in existing modules; no new file in `src/`, no new class)

- `venue_selector.hedge_cost(side, quantity, venues, caps_bps, ...)`: the single answer. For each price cap: the allocation (`split_taker` on the levels inside the cap), filled and unfilled quantity, the static cost split into walk and fee, the static cost of the part beyond the cap; then, from an arrival table, the expected cost at arrival, p50 / p90 / p95 / p99, the completion probability and the expected fill; then failure probability, residual-risk cost and incremental impact. Every field is a number with a status (`validated`, `provisional`, `extrapolated`) or `unavailable` with the reason. Nothing is filled with 0.
- `venue_selector.arrival_lookup(table, venue, side, quantity, delay_s)`: the table cell for a size and a latency: the next fitted size and delay at or above (the conservative neighbour, never an interpolation); beyond the fitted range the last cell, marked `extrapolated`.
- `venue_selector.choose_hedge_plan(answer, tail_weight, residual_weight, deadline_weight)`: the note's objective J over the plans of one answer. A term that some plan cannot evaluate is left out for every plan and listed, so plans are compared on the same terms. The weights have no default: the caller names them (they are the owner's policy, not constants).
- `impact_prep.iter_capture` and `impact_prep.prep_arrival`: after a public print on the maker venue (the event that fills a resting quote), the hedge venue's book on the side the hedge would hit, at the print and again at each delay after it. Per size: the walk cost at the print and at arrival against the touch at the print. Per cap: how much of the size is inside the cap at arrival.
- `impact_fit.arrival_table` and `impact_fit.arrival_check`: quantiles per (venue, side, size, delay) and completion per cap; and, on a day the table was not fitted on, how often the cost passes the table's p90 / p95 / p99 (10%, 5% and 1% if the table holds).

**What the arrival table is and is not**

- It is fitted on recorded public books and prints, never on the simulator's fills.
- It is conditioned on a public print on the maker venue, not on our own fills. Our own fills happen when our queue position is reached, which can be a worse moment. Label: OBSERVATIONAL_PUBLIC_FLOW. Status: `provisional`.
- It holds no impact of our own order (Tier 3). That field stays `unavailable` until there are mainnet fills.
- Recorded days are few (29 and 30 Oct on the Mac, 3 Dec on the VM). A fit day and one check day are not a training, calibration and holdout period (note 8.3); the status cannot be `validated` on this data.

**Definitions fixed here** (stated so they can be challenged)

- Costs are bps of the reference price, positive = cost. The reference is the best touch over the available venues on the side the hedge consumes, before fees, unless the caller gives one.
- Static cost of a plan = walk (the fill's average price against the reference) + fee. Both are exact arithmetic on the levels given.
- Arrival cost = static cost + the table's drift (walk cost at arrival less walk cost at the decision, same reference), never above the cap plus the fee (an IOC cannot pay more than its cap). With several venues the venues' drift quantiles are added by quantity share (as if the venues move together: the cautious assumption).
- Completion of a plan with several venues = the lower bound max(0, sum of the venues' probabilities - (venues - 1)): no independence is assumed.
- Failure probability = 1 - (1 - reject probability) x completion probability. With no reject probability given it is 1 - completion, and says rejection and timeout are not in it.
- Residual-risk cost = the share expected to stay unfilled x sigma x sqrt(horizon): one standard deviation of the price over the time until the next attempt, on the part left open. Sigma and the horizon are inputs with their own status.
- J(plan) = expected cost of the whole quantity (the filled share at the arrival cost, the unfilled share at the static cost of the levels beyond the cap plus the drift) + tail weight x (tail quantile - expected) + residual weight x residual-risk cost + deadline weight x failure probability x the loss of a missed hedge.
