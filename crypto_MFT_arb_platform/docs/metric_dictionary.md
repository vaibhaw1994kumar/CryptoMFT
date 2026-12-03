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

Framework heading: PENDING (the owner will supply the Execution Cost & Liquidity Framework's five headings). Fitted impact curves are labelled OBSERVATIONAL_PUBLIC_FLOW; total cost grows with size ^ (1 + delta).

| Name | Group | Definition | Unit | Sign | Timestamp | Framework heading |
|---|---|---|---|---|---|---|
| `M0-Ma` | review's five terms | the signal's maker price against the maker fill: shortfall_split quote_price_term (amend + rest) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal (decision) to maker fill | PENDING |
| `H1-H0` | review's five terms | the hedge price moved while the quote rested: delay_drift (size basis + market) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill (venue time; the message time beside) | PENDING |
| `H2-H1` | review's five terms | notification and processing: notification_processing_drift | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to hedge intent created | PENDING |
| `H3-H2` | review's five terms | routing: routing_drift | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created to the hedge child's arrival (its first fill booked) | PENDING |
| `He-H3` | review's five terms | the hedge walked the book: execution_walk | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge arrival to the hedge's average fill | PENDING |
| `delay_drift_bps` | shortfall_split terms | sgn x (H0 - H1) / P; H0 the signal's hedge price, H1 the hedge venue at the maker fill (VWAP at the child's size in the chain) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | PENDING |
| `hedge_latency_drift_bps` | shortfall_split terms | sgn x (H1 - H3) / P (the plain split); the chain splits it at H2 into notification_processing_drift + routing_drift | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to hedge arrival | PENDING |
| `execution_walk_bps` | shortfall_split terms | sgn x (H3 - He) / P, He the hedge's average fill (named hedge_impact until 3 Dec) | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge arrival to hedge fills | PENDING |
| `fee_diff_bps` | shortfall_split terms | actual fees (maker share + hedge) - the fees the signal assumed | bps of the maker fill price P | positive = cost to us (a larger shortfall) | fills | PENDING |
| `quote_price_term_bps` | shortfall_split terms | the gross edge at the signal's quote price minus the gross edge at the fill price | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | PENDING |
| `believed_allowances_bps` | shortfall_split terms | what the believed net edge deducted beyond fees (safety buffer, expected adverse move, expected funding); enters with a minus sign | bps of the maker fill price P | positive = a smaller shortfall | signal | PENDING |
| `delay_size_basis_bps` | shortfall_split chain parts (P3) | sgn x (H0 - H0 at the child's size) / P: H0 recomputed on the signal-time book for the size actually filled | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal | PENDING |
| `delay_market_bps` | shortfall_split chain parts (P3) | sgn x (H0 at the child's size - H1) / P | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | PENDING |
| `notification_processing_drift_bps` | shortfall_split chain parts (P3) | sgn x (H1 - H2) / P | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to hedge intent created | PENDING |
| `routing_drift_bps` | shortfall_split chain parts (P3) | sgn x (H2 - H3) / P | bps of the maker fill price P | positive = cost to us (a larger shortfall) | hedge intent created to hedge arrival | PENDING |
| `quote_price_amend_bps` | shortfall_split chain parts (P3) | sgn x (filled limit - placed limit) / P: the part of the quote-price term the amends made | bps of the maker fill price P | positive = cost to us (a larger shortfall) | placement to the last amend | PENDING |
| `quote_price_rest_bps` | shortfall_split chain parts (P3) | quote_price_term - quote_price_amend: tick rounding, price improvement and the M0 / P basis | bps of the maker fill price P | positive = cost to us (a larger shortfall) | signal to maker fill | PENDING |
| `funding_bps` | shortfall_split chain parts (P3) | actual funding of the pair (its share of each settlement, by quantity) minus the funding the signal expected | bps of the maker fill price P | positive = cost to us (a larger shortfall) | maker fill to end of run | PENDING |
| `believed_allowances_ex_funding_bps` | shortfall_split chain parts (P3) | believed_allowances less the expected funding (which moves to funding_bps) | bps of the maker fill price P | positive = a smaller shortfall | signal | PENDING |
| `residual_bps` | shortfall_split chain parts (P3) | shortfall - the sum of the parts: checks the arithmetic only (about 1e-9) | bps of the maker fill price P | none | n/a | PENDING |
| `side` | estimate_at_decision fields | bid or ask: the maker side quoted | text | none | signal | PENDING |
| `quote_price` | estimate_at_decision fields | the maker quote price the signal priced | quote currency | none | signal | PENDING |
| `hedge_touch` | estimate_at_decision fields | the hedge venue's touch the hedge would hit | quote currency | none | signal | PENDING |
| `half_spread_bps` | estimate_at_decision fields | half the maker venue's spread over its mid | bps of the maker mid | positive = wider | signal | PENDING |
| `safety_buffer_bps` | estimate_at_decision fields | the profile's safety buffer deducted from the edge | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `net_edge_bps` | estimate_at_decision fields | the net edge the gate passed | bps of the edge reference | positive = gain | signal | PENDING |
| `gross_edge_bps` | estimate_at_decision fields | the expected gross edge before fees and deductions | bps of the edge reference | positive = gain | signal | PENDING |
| `naive_edge_bps` | estimate_at_decision fields | the edge if the current hedge touch were locked | bps of the edge reference | positive = gain | signal | PENDING |
| `conditional_edge_bps` | estimate_at_decision fields | the expected edge conditional on the fill, less the safety buffer | bps of the edge reference | positive = gain | signal | PENDING |
| `edge_ref` | estimate_at_decision fields | which price the edge is measured against | text | none | signal | PENDING |
| `ref_price` | estimate_at_decision fields | that reference price | quote currency | none | signal | PENDING |
| `fee_bps` | estimate_at_decision fields | maker fee + hedge taker fee assumed | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `maker_fee_bps` | estimate_at_decision fields | the maker fee assumed (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `taker_fee_bps` | estimate_at_decision fields | the hedge taker fee assumed (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `expected_hedge_move_bps` | estimate_at_decision fields | the expected hedge-venue move after the fill (S1 table or run value) | bps | negative = adverse | signal | PENDING |
| `expected_hedge_slippage_bps` | estimate_at_decision fields | the expected hedge slippage (0 under vwap entry) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `funding_holding_bps` | estimate_at_decision fields | the expected funding / holding cost deducted (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `failure_cost_bps` | estimate_at_decision fields | p_fail x loss_fail (in terms) | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `hedge_walk_bps` | estimate_at_decision fields | the hedge VWAP for the size against the touch | bps of the hedge touch | positive = cost to us (a larger shortfall) | signal | PENDING |
| `hedge_price_basis` | estimate_at_decision fields | vwap_for_size or touch | text | none | signal | PENDING |
| `edge_size_base` | estimate_at_decision fields | the size the edge was computed for | base units | none | signal | PENDING |
| `p_fail` | estimate_at_decision fields | the profile's hedge-failure probability (ASSUMED placeholder) | ratio | none | signal | PENDING |
| `loss_fail_bps` | estimate_at_decision fields | the profile's loss on a failed hedge (ASSUMED placeholder) | bps | positive = cost to us (a larger shortfall) | signal | PENDING |
| `impact_bps` | estimate_at_decision fields | MISSING by design: the arb strategy reads no impact curve | bps | positive = cost to us (a larger shortfall) | signal | PENDING |
| `delay_estimate_s` | estimate_at_decision fields | MISSING by design: the arb strategy reads no latency estimate | seconds | none | signal | PENDING |
| `p_fill` | estimate_at_decision fields | MISSING by design: no fill-probability model is used | ratio | none | signal | PENDING |
| `opportunity_cost_bps` | estimate_at_decision fields | MISSING by design: no fill-probability model is used | bps | positive = cost to us (a larger shortfall) | signal | PENDING |
| `total_cost_bps` | estimate_at_decision fields | the sum of the terms | bps of the edge reference | positive = cost to us (a larger shortfall) | signal | PENDING |
| `terms` | estimate_at_decision fields | the deductions, one by one (maker_fee_bps, taker_fee_bps, expected_hedge_slippage_bps, funding_holding_bps, failure_cost_bps, safety_buffer_bps) | mapping | none | signal | PENDING |
| `inputs_label` | estimate_at_decision fields | where each assumed input comes from | mapping | none | signal | PENDING |
<!-- COST_DICTIONARY:END -->
