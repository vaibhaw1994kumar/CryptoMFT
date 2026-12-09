# Metric dictionary (GAP02)

`crypto_stat_arb.metrics` defines every reported metric once. Each `DICTIONARY` entry gives:

- the formula;
- the unit, numerator and denominator;
- the sign convention;
- which reports carry the metric.

The reports compute their metrics through the module's functions: TCA slippage, maker markouts, and the plan P&L sums in the summary, monitoring and economics. A metric name therefore means the same thing in every report. Each run also writes the dictionary into `metrics_report.json`.

## Sign conventions

| Kind | Positive means | Metrics |
|---|---|---|
| Cost | cost to us | `slippage_quote`, `weighted_slippage_bps`, `implementation_shortfall`, `plan_fees` |
| Markout | favourable: the price moved our way after the fill | `markout_bps` |
| P&L | profit | `plan_net_pnl`, `strategy_equity_pnl`, `maker_mark_to_market_pnl`, `time_weighted_return` |

## Names that used to collide

- **Net P&L is three different quantities:**
  - `plan_net_pnl`: trade P&L after fees and unwind cost, with any open position valued at the mid. Shown as `net_pnl` in `summary.json`, the TCA report and monitoring.
  - `strategy_equity_pnl`: the change in account equity. It also includes funding, borrow and transfer costs.
  - `maker_mark_to_market_pnl`: from the maker simulation, which isn't booked in the ledger.
- **Fills are counted three ways:**
  - `tca_fills`: orders with any fill.
  - `monitoring_order_fills`: fully filled orders only.
  - `maker_fill_ratio`: fill events per quote. Partial fills can push it above 1.
- **TCA slippage isn't implementation shortfall.** `weighted_slippage_bps` is measured against the child order's own limit price, so for a limit order it can only be zero or negative (price improvement).

## `metrics_report.json` (new, one per run)

| Field | Definition |
|---|---|
| `fill_rates.quantity_fill_rate` | filled / ordered quantity, primary orders only. Unwinds are excluded because they are sized to the residual. |
| `fill_rates.order_fill_rate` | share of primary orders with any fill |
| `implementation_shortfall` | paper P&L at the decision prices (quantity × (sell − buy)) minus realised `plan_net_pnl`. It is split into execution cost (filled primary quantity against the decision price), fees, and the rest (unfilled quantity, unwinds, the open position). Plans that flatten exposure taken over from a liquidation are excluded. |
| `implementation_shortfall_bps` | shortfall / decision notional (quantity × decision buy price) × 10 000 |
| `time_weighted_gross_exposure_base` | time-average of Σ \|position\| over venue and instrument, rebuilt from the ledger's fill events, in base units |
| `time_weighted_net_exposure_base` | time-average of \|position summed across venues\| per instrument: the exposure left after the cross-venue hedge |
| `time_weighted_return` | daily returns compounded: product of (1 + daily `plan_net_pnl` / equity at the start of the day), minus 1. Assumes no deposits or withdrawals. |

`metrics_report.json` is a separate file. `summary.json` and its `deterministic_result_sha256` are unchanged.

## Verification

- **Unchanged reports.** The 2026-10-22 regression produced identical output from the old and the new code for `summary.json`, `tca_report.json`, `economic_reconciliation.json`, `pipeline_monitoring.json` and `account_state.json`, in all three regression cases.
- **Two-venue sample.** Paper P&L (0.60) equals gross P&L, and the shortfall (0.48024, 8.0 bps) equals the fees exactly.
- **Mutation checks.** Each of these breaks a test:
  - flipping the slippage sign or the markout sign;
  - dropping fees from the shortfall split;
  - counting unwinds in the fill rate;
  - computing net exposure as gross;
  - not compounding the return;
  - the wrong bps scale;
  - swapping the decision prices.

<!-- COST_DICTIONARY:BEGIN (generated; do not edit by hand) -->
## Cost dictionary (Phase 4 P9, generated from crypto_stat_arb.metrics.COST_DICTIONARY)

Framework heading: the Execution Cost & Liquidity Framework v2 (6 Dec 2026), section 2.1, five headings: Delay drift, Hedge latency drift, Market impact, Fees, Opportunity. Realised rows: H0 -> H1 is Delay drift, H1 -> H3 Hedge latency drift, H3 -> He Market impact (the book walk at arrival, not a causal impact), fee_diff Fees. A pre-trade (estimate_at_decision) row carries the heading of the realised term it forecasts. 'none': no heading covers the term (quote-price, funding, allowances, the arithmetic residual). The core emits no realised Opportunity row: its measures are the per-parent opportunity report (session_opportunity_report.jsonl) and the N1 row parent_opportunity_bps. Fitted impact curves are labelled OBSERVATIONAL_PUBLIC_FLOW; total cost grows with size ^ (1 + delta). The Tier 2 fits (new_backtest.impact_fit fit_a and fit_b) take the PEAK mid move of a run of same-side prints as their dependent variable, not an average cost per unit (N0, 10 Dec: the framework v2 report's 'average cost per unit' label is wrong). The N1 (parent) and N2 (hedge) rows are computed by the S3 report (out/integration/sor_ems_build_7dec/speed_s3/s3_report.py) from the run files and the raw recorded books; the core does not emit them.

| Name | Group | Definition | Unit | Sign | Timestamp | Framework heading |
|---|---|---|---|---|---|---|
| `M0-Ma` | review's five terms | the signal's maker price against the maker fill: shortfall_split quote_price_term (amend + rest) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal (decision) to maker fill | none |
| `H1-H0` | review's five terms | the hedge price moved while the quote rested: delay_drift (size basis + market) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill (venue time; the message time beside) | Delay drift |
| `H2-H1` | review's five terms | notification and processing: notification_processing_drift | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to hedge intent created | Hedge latency drift |
| `H3-H2` | review's five terms | routing: routing_drift | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created to the hedge child's arrival (its first fill booked) | Hedge latency drift |
| `He-H3` | review's five terms | the hedge walked the book: execution_walk | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge arrival to the hedge's average fill | Market impact |
| `delay_drift_bps` | shortfall_split terms | sgn x (H0 - H1) / P; H0 the signal's hedge price, H1 the hedge venue at the maker fill (VWAP at the child's size in the chain) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | Delay drift |
| `hedge_latency_drift_bps` | shortfall_split terms | sgn x (H1 - H3) / P (the plain split); the chain splits it at H2 into notification_processing_drift + routing_drift | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to hedge arrival | Hedge latency drift |
| `execution_walk_bps` | shortfall_split terms | sgn x (H3 - He) / P, He the hedge's average fill (named hedge_impact until 3 Dec) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge arrival to hedge fills | Market impact |
| `fee_diff_bps` | shortfall_split terms | actual fees (maker share + hedge) - the fees the signal assumed | bps of the maker fill price P | positive = cost to us (a larger shortfall) | fills | Fees |
| `quote_price_term_bps` | shortfall_split terms | the gross edge at the signal's quote price minus the gross edge at the fill price | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | none |
| `believed_allowances_bps` | shortfall_split terms | what the believed net edge deducted beyond fees (safety buffer, expected adverse move, expected funding); enters with a minus sign | bps of the maker fill price P | positive = a smaller shortfall | signal | none |
| `delay_size_basis_bps` | shortfall_split chain parts (P3) | sgn x (H0 - H0 at the child's size) / P: H0 recomputed on the signal-time book for the size actually filled | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal | Delay drift |
| `delay_market_bps` | shortfall_split chain parts (P3) | sgn x (H0 at the child's size - H1) / P | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | Delay drift |
| `notification_processing_drift_bps` | shortfall_split chain parts (P3) | sgn x (H1 - H2) / P | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to hedge intent created | Hedge latency drift |
| `routing_drift_bps` | shortfall_split chain parts (P3) | sgn x (H2 - H3) / P | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created to hedge arrival | Hedge latency drift |
| `quote_price_amend_bps` | shortfall_split chain parts (P3) | sgn x (filled limit - placed limit) / P: the part of the quote-price term the amends made | bps of the maker fill price P | positive = cost to us (a larger shortfall) | placement to the last amend | none |
| `quote_price_rest_bps` | shortfall_split chain parts (P3) | quote_price_term - quote_price_amend; the sum of the four parts below (basis, placement, improvement, unattributed) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | none |
| `quote_price_basis_bps` | shortfall_split chain parts (P3) | sgn x (H0 - M0) x (1/M0 - 1/P) x 10,000: the same gross edge counted in bps of the signal's quote price M0 against bps of the fill price P (a change of reference, not a trade cost) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | none |
| `quote_price_placement_bps` | shortfall_split chain parts (P3) | sgn x (placed limit - M0) / P: the signal's quote price to the limit sent (tick rounding and any adjustment at placement); 0 when the limits were not recorded | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to placement | none |
| `quote_price_improvement_bps` | shortfall_split chain parts (P3) | sgn x (P - filled limit) / P: the fill price against the order's limit at the fill (negative = filled better than the limit); 0 when the limits were not recorded | bps of the maker fill price P | positive = cost to us (a larger shortfall) | the maker fill | none |
| `quote_price_unattributed_bps` | shortfall_split chain parts (P3) | quote_price_rest less the three parts above: about 0 when the limits were recorded; otherwise sgn x (P - M0) / P, placement and improvement together, not separable | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | none |
| `funding_bps` | shortfall_split chain parts (P3) | actual funding of the pair (its share of each settlement, by quantity) minus the funding the signal expected | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to end of run | none |
| `believed_allowances_ex_funding_bps` | shortfall_split chain parts (P3) | believed_allowances less the expected funding (which moves to funding_bps) | bps of the maker fill price P | positive = a smaller shortfall | signal | none |
| `residual_bps` | shortfall_split chain parts (P3) | shortfall - the sum of the parts: checks the arithmetic only (about 1e-9) | bps of the maker fill price P | none | n/a | none |
| `vs_cost_calculator_bps` | execution benchmarks (7 Dec) | sgn x (cost-calculator price - the hedge child's average fill), both after the taker fee. Cost-calculator price: the hedge-side books of every venue of the session except the maker venue, as the strategy saw them when the hedge intent was created (H2), walked for the child's size taking the next unit where it is cheapest after its taker fee. Null when those books could not fill the size. With one hedge venue it equals routing_drift + execution_walk plus the hedge fee's difference from that venue's schedule | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created to the hedge's fills | none |
| `cost_calculator_routing_gain_bps` | execution benchmarks (7 Dec) | sgn x (cost-calculator price - the price of the routed hedge venue alone on the same books), both after the taker fee: what splitting across venues would add. Never negative; 0 when the session has one hedge venue | bps of the maker fill price P | positive = the split is better than the routed venue alone | hedge intent created | none |
| `maker_vs_interval_vwap_bps` | execution benchmarks (7 Dec) | sgn x (P - the maker venue's interval VWAP): public prints on the maker venue from the signal to the pair's last hedge fill, before fees. Null when the window has no print | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to the last hedge fill | none |
| `hedge_vs_interval_vwap_bps` | execution benchmarks (7 Dec) | sgn x (the hedge venue's interval VWAP - He): public prints on the hedge venue from the signal to the pair's last hedge fill, before fees. Null when the window has no print | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to the last hedge fill | none |
| `maker_vs_pre_vwap_bps` | execution benchmarks (7 Dec) | sgn x (P - the maker venue's pre-order VWAP): public prints on the maker venue in the 300 s before the signal, before fees. Null when the window has no print | bps of the maker fill price P | positive = cost to us (a larger shortfall) | 300 s before the signal | none |
| `hedge_vs_pre_vwap_bps` | execution benchmarks (7 Dec) | sgn x (the hedge venue's pre-order VWAP - He): public prints on the hedge venue in the 300 s before the signal, before fees. Null when the window has no print | bps of the maker fill price P | positive = cost to us (a larger shortfall) | 300 s before the signal | none |
| `hedge_vs_far_touch_bps` | execution benchmarks (7 Dec) | sgn x (far touch - He), before fees. Far touch (build instructions of 7 Dec, Step 3a; the plan's far-side benchmark): the best price on the side the hedge consumes over the cost calculator's venues (every venue of the session but the maker venue), from the same books as the cost calculator. Null when no such book was recorded | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created | none |
| `hedge_vs_consolidated_mid_bps` | execution benchmarks (7 Dec) | sgn x (consolidated mid - He), before fees. Consolidated mid (Step 3a): (highest bid + lowest ask) / 2 over every venue of the session with a two-sided book in the same snapshot as the cost calculator, the maker venue included. Null when the snapshot holds no two-sided book | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created | none |
| `realised_bps` | partial pairs (7 Dec) | a maker fill NOT fully hedged: sgn x (hedge average - P) x hedged qty - the maker fee's share (hedged / qty) - the hedge fills' fees, over P x qty; 0 when nothing was hedged | bps of the maker notional P x qty | positive = money made | maker fill to the last hedge fill | none |
| `outstanding_qty` | partial pairs (7 Dec) | the maker quantity not hedged: qty - hedged qty | base | none | the last hedge fill (the maker fill when nothing was hedged) | none |
| `marked_residual_bps` | partial pairs (7 Dec) | sgn x (mark - P) x outstanding qty - the maker fee's share, over P x qty. mark = the walk of the hedge venue's view book for the outstanding size when the hedge stopped (OBSERVED), else its touch (ESTIMATED), else null (UNKNOWN, never 0); before the hedge fee. Not a P&L line: the pair ledger and the equity bridge carry these fills and any unwind | bps of the maker notional P x qty | positive = money made | the last hedge fill (the maker fill when nothing was hedged) | none |
| `realised_plus_marked_bps` | partial pairs (7 Dec) | realised_bps + marked_residual_bps: what the pair would have been had the rest been hedged at the mark; null when the mark is unknown | bps of the maker notional P x qty | positive = money made | the last hedge fill | none |
| `side` | estimate_at_decision fields | bid or ask: the maker side quoted | text | none | signal | none |
| `quote_price` | estimate_at_decision fields | the maker quote price the signal priced | quote currency | none | signal | none |
| `hedge_touch` | estimate_at_decision fields | the hedge venue's touch the hedge would hit | quote currency | none | signal | none |
| `half_spread_bps` | estimate_at_decision fields | half the maker venue's spread over its mid | bps of the maker mid | positive = wider | signal | none |
| `safety_buffer_bps` | estimate_at_decision fields | the profile's safety buffer deducted from the edge | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | none |
| `net_edge_bps` | estimate_at_decision fields | the net edge the gate passed | bps of the edge reference | positive = gain | signal | none |
| `gross_edge_bps` | estimate_at_decision fields | the expected gross edge before fees and deductions | bps of the edge reference | positive = gain | signal | none |
| `naive_edge_bps` | estimate_at_decision fields | the edge if the current hedge touch were locked | bps of the edge reference | positive = gain | signal | none |
| `conditional_edge_bps` | estimate_at_decision fields | the expected edge conditional on the fill, less the safety buffer | bps of the edge reference | positive = gain | signal | none |
| `edge_ref` | estimate_at_decision fields | which price the edge is measured against | text | none | signal | none |
| `ref_price` | estimate_at_decision fields | that reference price | quote currency | none | signal | none |
| `fee_bps` | estimate_at_decision fields | maker fee + hedge taker fee assumed | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | Fees |
| `maker_fee_bps` | estimate_at_decision fields | the maker fee assumed (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | Fees |
| `taker_fee_bps` | estimate_at_decision fields | the hedge taker fee assumed (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | Fees |
| `expected_hedge_move_bps` | estimate_at_decision fields | the expected hedge-venue move after the fill (S1 table or run value) | bps | negative = adverse | signal | Hedge latency drift |
| `expected_hedge_slippage_bps` | estimate_at_decision fields | the expected hedge slippage (0 under vwap entry) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | Market impact |
| `funding_holding_bps` | estimate_at_decision fields | the expected funding / holding cost deducted (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | none |
| `failure_cost_bps` | estimate_at_decision fields | p_fail x loss_fail (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | none |
| `hedge_walk_bps` | estimate_at_decision fields | the hedge VWAP for the size against the touch | bps of the hedge touch | positive = cost to us (a larger shortfall) | signal | Market impact |
| `hedge_price_basis` | estimate_at_decision fields | vwap_for_size or touch | text | none | signal | none |
| `edge_size_base` | estimate_at_decision fields | the size the edge was computed for | base units | none | signal | none |
| `p_fail` | estimate_at_decision fields | the profile's hedge-failure probability (ASSUMED placeholder) | ratio | none | signal | none |
| `loss_fail_bps` | estimate_at_decision fields | the profile's loss on a failed hedge (ASSUMED placeholder) | bps | positive = cost to us (a larger shortfall) | signal | none |
| `impact_bps` | estimate_at_decision fields | MISSING by design: the arb strategy reads no impact curve | bps | positive = cost to us (a larger shortfall) | signal | Market impact |
| `delay_estimate_s` | estimate_at_decision fields | MISSING by design: the arb strategy reads no latency estimate | seconds | none | signal | Hedge latency drift |
| `p_fill` | estimate_at_decision fields | MISSING by design: no fill-probability model is used | ratio | none | signal | Opportunity |
| `opportunity_cost_bps` | estimate_at_decision fields | MISSING by design: no fill-probability model is used | bps | positive = cost to us (a larger shortfall) | signal | Opportunity |
| `total_cost_bps` | estimate_at_decision fields | the sum of the terms | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | none |
| `terms` | estimate_at_decision fields | the deductions, one by one (maker_fee_bps, taker_fee_bps, expected_hedge_slippage_bps, funding_holding_bps, failure_cost_bps, safety_buffer_bps) | mapping | none | signal | none |
| `inputs_label` | estimate_at_decision fields | where each assumed input comes from | mapping | none | signal | none |
| `hedge_cost` | estimate_at_decision fields | the hedge-cost estimate of the signal's hedge venue and size (execution.hedge.cost_estimate record): static_walk_bps, arrival_bps (p50, p75, p95), impact_bps, latency_used_s, confidence; each a number or a named reason | mapping | none | signal | none |
| `predicted_static_walk_bps` | predicted columns (Step 5f, 7 Dec) | the walk of the hedge size across the hedge-side books at the hedge decision, before fee, against the best price on that side; beside execution_walk_bps | bps of the hedge venue's far touch | positive = cost to us (a larger shortfall) | hedge chain opened (the signal in the plain split) | Market impact |
| `predicted_arrival_p50_bps` | predicted columns (Step 5f, 7 Dec) | the median of the fitted arrival cost (the price move between the hedge decision and the order's arrival) for the venue, size band and regime; beside routing_drift_bps | bps of the price at the decision | positive = cost to us (a larger shortfall) | hedge chain opened (the signal in the plain split) | Hedge latency drift |
| `predicted_arrival_p75_bps` | predicted columns (Step 5f, 7 Dec) | the 75th percentile of the same fitted arrival cost | bps of the price at the decision | positive = cost to us (a larger shortfall) | hedge chain opened (the signal in the plain split) | Hedge latency drift |
| `predicted_arrival_p95_bps` | predicted columns (Step 5f, 7 Dec) | the 95th percentile of the same fitted arrival cost; the calibration's acceptance reads its coverage | bps of the price at the decision | positive = cost to us (a larger shortfall) | hedge chain opened (the signal in the plain split) | Hedge latency drift |
| `parent_is_bps` | parent implementation shortfall (N1, 10 Dec) | implementation shortfall of one parent intent over both legs (Perold): each leg's fills against that leg's raw mid at the parent's open, fees in, and each leg's unfilled quantity marked at its raw mid at the parent's end; for a pair parent the unfilled part therefore costs the change of the cross-venue gap times the quantity | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | parent open to parent end | none |
| `parent_delay_drift_bps` | parent implementation shortfall (N1, 10 Dec) | the leg's raw mid at each child's send minus at the parent's open, times the child's filled quantity (the waiting of the schedule) | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | parent open to child send | Delay drift |
| `parent_quote_rest_drift_bps` | parent implementation shortfall (N1, 10 Dec) | a post-only child only: its fill price against the leg's raw mid at its send (what resting earned or lost); about the negative of parent_delay_drift_bps when the rest earns back the wait | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | child send to child fill | none |
| `parent_notification_processing_drift_bps` | parent implementation shortfall (N1, 10 Dec) | hedge leg: the hedge venue's raw mid at the hedge send minus at its maker fill | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | maker fill to hedge send | Hedge latency drift |
| `parent_routing_drift_bps` | parent implementation shortfall (N1, 10 Dec) | hedge leg: the raw mid at the hedge fill minus at its send, before the walk | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | hedge send to hedge fill | Hedge latency drift |
| `parent_execution_walk_bps` | parent implementation shortfall (N1, 10 Dec) | taker children: the fill price against the raw mid at the fill (the book walk at arrival, not a causal impact) | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | child fill | Market impact |
| `parent_fees_bps` | parent implementation shortfall (N1, 10 Dec) | every fee of the parent's children, both legs | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | fills | Fees |
| `parent_funding_bps` | parent implementation shortfall (N1, 10 Dec) | the funding the parent's position paid (the run's consolidated funding, sign flipped) | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | first fill to end of run | none |
| `parent_opportunity_bps` | parent implementation shortfall (N1, 10 Dec) | the unfilled quantity of each leg times the move of that leg's raw mid from the parent's open to its end; a pair parent's is the gap change times the unfilled quantity | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | parent open to parent end | Opportunity |
| `parent_opportunity_maker_leg_only_bps` | parent implementation shortfall (N1, 10 Dec) | the same unfilled quantity marked on the maker leg alone: the one-leg view, which a pair parent does not carry; shown beside, never added | bps of the parent's target notional at the arrival mids | positive = cost to us (a larger shortfall) | parent open to parent end | Opportunity |
| `parent_unexplained_residual_bps` | parent implementation shortfall (N1, 10 Dec) | parent_is_bps minus the sum of the terms above, reconciled to the ledger's TRADE_FILL and FEE postings: checks the arithmetic (about 1e-12 in the 36 S3 runs) | bps of the parent's target notional at the arrival mids | none | n/a | none |
| `increment_cost_bps` | parent implementation shortfall (N1, 10 Dec) | cost per completed unit: per opportunity (one child and its hedge), the filled pair's cost against the arrival mids, fees in; its p50, p95, p99 and the mean beyond p95 are the tails | bps of the opportunity's filled notional | positive = cost to us (a larger shortfall) | child send to the last hedge fill | none |
| `amount_time_unhedged_base_s` | parent implementation shortfall (N1, 10 Dec) | the integral over time of the base filled on one leg and not yet on the other | base x seconds | positive = longer exposure | maker fill to hedge fill | none |
| `escalation_share` | parent implementation shortfall (N1, 10 Dec) | the share of sent slices that went out as a capped IOC (behind schedule or IOC tactic) | ratio | none | parent open to parent end | none |
| `censored_children` | parent implementation shortfall (N1, 10 Dec) | children cancelled, expired, rejected or part-filled, with their unfilled quantity: censored, never counted as filled at their limit | count and base | none | parent open to parent end | none |
| `paired_lifecycle_pnl_usd` | parent implementation shortfall (N1, 10 Dec) | the run's strategy equity P&L over the parent's whole lifecycle (both legs, fees, funding) | USD | positive = money made | run start to run end | none |
| `hedge_whole_size_impact_bps` | hedge size ladder (N2, 10 Dec) | one hedge (all HEDGE fills of one opportunity): the sum over its fills of the fill price against the hedge venue's raw mid at that piece's send, times the quantity | bps of the triggered base at the hedge venue's raw mid at the trigger | positive = cost to us (a larger shortfall) | each piece's send to its fill | Market impact |
| `hedge_extra_unhedged_time_bps` | hedge size ladder (N2, 10 Dec) | the waiting cost of slicing: the sum over the pieces of the raw mid at the piece's send minus the raw mid at the trigger (the maker fill), times the quantity; about 0 for an immediate hedge | bps of the triggered base at the hedge venue's raw mid at the trigger | positive = cost to us (a larger shortfall) | maker fill to each piece's send | Hedge latency drift |
| `hedge_fees_bps` | hedge size ladder (N2, 10 Dec) | the fees of the hedge's fills | bps of the triggered base at the hedge venue's raw mid at the trigger | positive = cost to us (a larger shortfall) | hedge fills | Fees |
| `hedge_total_bps` | hedge size ladder (N2, 10 Dec) | hedge_whole_size_impact_bps + hedge_extra_unhedged_time_bps + hedge_fees_bps; the crossover is read on it per realised-size bin | bps of the triggered base at the hedge venue's raw mid at the trigger | positive = cost to us (a larger shortfall) | maker fill to the last hedge fill | none |
| `hedge_unhedged_base_s` | hedge size ladder (N2, 10 Dec) | the integral over the hedge's life of the triggered base not yet hedged | base x seconds | positive = longer exposure | maker fill to the last hedge fill | none |
| `predicted_confidence` | predicted columns (Step 5f, 7 Dec) | fitted, stale, insufficient or assumed: only a fitted estimate is a prediction; the others are stated and may loosen no limit | text | none | hedge chain opened (the signal in the plain split) | none |
