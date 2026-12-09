"""Metric dictionary (requirement GAP02): every reported metric defined once.

Each metric has one entry in ``DICTIONARY`` (formula, unit, numerator, denominator,
sign convention, and which report carries it) and, where it is computed, one pure
function here that every report calls. Two reports printing the same name therefore
mean the same thing, and two different quantities never share a name.

Sign conventions are part of the definition and differ by design:

* **cost metrics** (slippage, implementation shortfall): positive = cost to us;
* **markouts**: positive = favourable (the price moved our way after the fill);
* **P&L**: positive = profit.

Several "net P&L" quantities exist and are kept apart (``plan_net_pnl``,
``strategy_equity_pnl``, ``maker_mark_to_market_pnl``): they differ in what they
include, and the economics reconciliation relies on that difference.

``metrics_report(...)`` gives the run-level values no other report carried (quantity
fill rate, implementation shortfall, time-weighted exposure and return); the runner
writes it to ``metrics_report.json``, a separate file, so ``summary.json`` and its
``deterministic_result_sha256`` are unchanged.
"""

from __future__ import annotations

import math
import bisect
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping

METRICS_SCHEMA_VERSION = "1.0.0"
BPS = Decimal("10000")


@dataclass(frozen=True)
class Metric:
    name: str
    unit: str
    definition: str
    numerator: str
    denominator: str
    sign: str
    reports: tuple[str, ...]
    notes: str = ""


DICTIONARY: dict[str, Metric] = {m.name: m for m in (
    # -- P&L ---------------------------------------------------------------------
    Metric("plan_gross_pnl", "quote currency",
           "sum over parent plans of gross_pnl (fill cash flows of every child, residual marked)",
           "sum(plan.gross_pnl)", "none", "positive = profit",
           ("summary.json gross_pnl", "pipeline_monitoring.json pnl.gross")),
    Metric("plan_fees", "quote currency", "sum over parent plans of fees (rebates negative)",
           "sum(plan.fees)", "none", "positive = cost",
           ("summary.json fees", "pipeline_monitoring.json pnl.fees")),
    Metric("plan_net_pnl", "quote currency",
           "sum over parent plans of net_pnl: trade P&L after fees and unwind cost, open residual "
           "marked at the mid. Excludes funding, borrow and transfer costs",
           "sum(plan.net_pnl)", "none", "positive = profit",
           ("summary.json net_pnl", "tca_report.json summary.net_pnl",
            "pipeline_monitoring.json pnl.net", "economic_reconciliation.json plan_net_pnl"),
           "named net_pnl in those reports; it is not account equity P&L"),
    Metric("strategy_equity_pnl", "reporting currency",
           "closing equity - opening equity from the economic ledger: includes fees, funding, "
           "borrow and transfer costs", "closing equity - opening equity", "none", "positive = profit",
           ("economic_reconciliation.json consolidated.strategy_equity_pnl",),
           "computed by economics.reconcile; differs from plan_net_pnl by the financing costs"),
    Metric("maker_mark_to_market_pnl", "quote currency",
           "maker harness: cash + inventory x last mid - initial inventory x first mid - fees",
           "see definition", "none", "positive = profit",
           ("maker report venues.*.mark_to_market_pnl_quote",),
           "separate harness; not booked in the ledger"),
    # -- execution cost ----------------------------------------------------------
    Metric("slippage_quote", "quote currency",
           "per child fill: (average fill - benchmark) x filled for a BUY, "
           "(benchmark - average fill) x filled for a SELL; benchmark = child limit price at dispatch",
           "see definition", "none", "positive = adverse; negative = price improvement",
           ("tca_report.json",)),
    Metric("weighted_slippage_bps", "basis points",
           "sum(slippage_quote) / sum(filled x benchmark) x 10000",
           "sum(slippage_quote)", "sum(filled_quantity x limit_price)",
           "positive = adverse; negative = price improvement", ("tca_report.json", "summary.json tca"),
           "benchmark is the limit price, so a limit child can only show <= 0: this measures "
           "price improvement against the limit, not implementation shortfall"),
    Metric("implementation_shortfall", "quote currency",
           "paper P&L of the decision - realized plan net_pnl. Paper P&L = quantity x (decision sell "
           "price - decision buy price). Split into execution cost (filled primary quantity vs decision "
           "price), fees, and the remainder (unfilled quantity, unwinds and residual marked)",
           "paper_pnl - plan.net_pnl", "none", "positive = cost", ("metrics_report.json",),
           "risk-flatten plans (inherited exposure) have no decision price and are excluded"),
    Metric("implementation_shortfall_bps", "basis points",
           "implementation_shortfall / decision notional x 10000",
           "sum(implementation_shortfall)", "sum(quantity x decision buy price)", "positive = cost",
           ("metrics_report.json",)),
    Metric("markout_bps", "basis points",
           "per fill: (mid at fill time + horizon - fill price) / fill price x 10000, negated for a SELL",
           "mid(t + h) - fill price", "fill price", "positive = favourable (adverse selection is negative)",
           ("maker report venues.*.markout_bps",), "mean over fills per horizon"),
    # -- fill rates --------------------------------------------------------------
    Metric("quantity_fill_rate", "ratio",
           "filled quantity / ordered quantity, PRIMARY children only",
           "sum(child.filled_quantity)", "sum(child.quantity)", "higher = more filled",
           ("metrics_report.json",), "unwind children are excluded: they are sized to the residual"),
    Metric("order_fill_rate", "ratio",
           "PRIMARY children with any fill / PRIMARY children", "children with filled_quantity > 0",
           "children", "higher = more filled", ("metrics_report.json",)),
    Metric("tca_fills", "count", "children (any role) with filled_quantity > 0", "count", "none", "count",
           ("tca_report.json summary.fills", "summary.json tca.fills")),
    Metric("monitoring_order_fills", "count", "children (any role) in state FILLED (fully filled)",
           "count", "none", "count", ("pipeline_monitoring.json orders.fills",),
           "differs from tca_fills by partially filled children"),
    Metric("maker_fill_ratio", "ratio", "maker harness: fill events / quotes sent",
           "fill events", "quotes", "higher = more filled", ("maker report venues.*.fill_ratio",),
           "counts fill events, not orders or quantity: partial fills can push it above 1"),
    # -- time-weighted -----------------------------------------------------------
    Metric("time_weighted_gross_exposure_base", "base units",
           "integral over the run of sum over (venue, instrument) of |position| dt / run duration; "
           "positions are step functions rebuilt from ledger FILL events",
           "integral sum|position| dt", "end - start", "none", ("metrics_report.json",)),
    Metric("time_weighted_net_exposure_base", "base units",
           "integral over the run of sum over instruments of |position summed across venues| dt / run "
           "duration (the cross-venue hedged exposure)", "integral |net position| dt", "end - start",
           "none", ("metrics_report.json",)),
    # -- linked pair economics (the 09 Nov markout note, section 2: three outputs, this is the third) ----------------------------
    Metric("pair_gross_bps", "bps of the maker fill price",
           "one row per maker fill: the price the hedge got against the price the maker leg got, on the hedged quantity (a maker buy hedged by a sell: hedge - maker; a maker sell: maker - hedge)",
           "side * (hedge_avg_price - maker_price) with side +1 for a maker buy", "maker fill price", "positive = the pair locked a gain before fees",
           ("session_pair_economics.json",), "the hedge price is the simulated fill at hedge arrival; where the venue data has only the best bid and ask the touch is assumed to fit the size"),
    Metric("pair_net_bps", "bps of the maker fill price",
           "pair_gross_bps plus the fees of both legs (a rebate is positive); only for a fully hedged maker fill",
           "pair_gross_bps - 1e4 * (maker_fee + hedge_fee) / (maker_price * qty)", "maker fill price", "positive = gain",
           ("session_pair_economics.json",), "no funding, no unwind cost: a maker fill whose hedge did not complete is counted apart"),
    Metric("pair_usdt", "USDT (quote currency)",
           "the totals of the linked pairs, each beside its notional (owner 2 Dec): gross over the hedged quantity of every hedged maker fill, net over fully hedged fills after both legs' fees",
           "gross: sum(pair_gross_bps * hedged_qty * maker_price) / 1e4; net: sum(pair_net_bps * qty * maker_price) / 1e4 over fully hedged rows", "the row's own notional", "positive = gain",
           ("session_pair_economics.json",), "no funding, no unwind cost; a total, not a per-unit figure: read it with gross_notional_usdt / net_notional_usdt"),
    Metric("unhedged_interval_s", "seconds",
           "from the maker fill to the last fill of its hedge", "t(last hedge fill) - t(maker fill)", "none", "seconds of open exposure for that fill",
           ("session_pair_economics.json",), "only fully hedged maker fills; the rest are counted as unhedged or partly hedged"),
    Metric("time_weighted_return", "ratio",
           "chain-linked daily returns: product(1 + daily plan net_pnl / equity at day start) - 1; "
           "equity at day start = initial capital + earlier plan net_pnl",
           "see definition", "see definition", "positive = profit", ("metrics_report.json",),
           "assumes no external flows; days are UTC dates of the plan's decision"),
)}


# -- cost dictionary (Phase 4 P9, owner 3 Dec) ---------------------------------------------------------------------------------------------------------------------------------------------
# Columns (owner): the review's five terms, the six shortfall_split terms (with the P3 parts), the estimate_at_decision fields; definition, unit, sign, timestamp; "framework heading" from
# FRAMEWORK_HEADING_OF (owner 6 Dec: the mapping of the Execution Cost & Liquidity Framework v2, section 2.1). Kept apart from DICTIONARY so metrics_report.json's definitions() is unchanged.
# Generated into docs/metric_dictionary.md by cost_dictionary_markdown(); a test checks every emitted field is here and has a heading.
FRAMEWORK_HEADINGS = ("Delay drift", "Hedge latency drift", "Market impact", "Fees", "Opportunity")
FRAMEWORK_HEADING_NONE = "none"
_BPS_P = "bps of the maker fill price P"
_COST = "positive = cost to us (a larger shortfall)"
COST_DICTIONARY: tuple[tuple[str, str, str, str, str, str], ...] = (
    # (name, group, definition, unit, sign, timestamp)
    ("M0-Ma", "review's five terms", "the signal's maker price against the maker fill: shortfall_split quote_price_term (amend + rest)", _BPS_P, _COST, "signal (decision) to maker fill"),
    ("H1-H0", "review's five terms", "the hedge price moved while the quote rested: delay_drift (size basis + market)", _BPS_P, _COST, "signal to maker fill (venue time; the message time beside)"),
    ("H2-H1", "review's five terms", "notification and processing: notification_processing_drift", _BPS_P, _COST, "maker fill to hedge intent created"),
    ("H3-H2", "review's five terms", "routing: routing_drift", _BPS_P, _COST, "hedge intent created to the hedge child's arrival (its first fill booked)"),
    ("He-H3", "review's five terms", "the hedge walked the book: execution_walk", _BPS_P, _COST, "hedge arrival to the hedge's average fill"),
    ("delay_drift_bps", "shortfall_split terms", "sgn x (H0 - H1) / P; H0 the signal's hedge price, H1 the hedge venue at the maker fill (VWAP at the child's size in the chain)", _BPS_P, _COST, "signal to maker fill"),
    ("hedge_latency_drift_bps", "shortfall_split terms", "sgn x (H1 - H3) / P (the plain split); the chain splits it at H2 into notification_processing_drift + routing_drift", _BPS_P, _COST, "maker fill to hedge arrival"),
    ("execution_walk_bps", "shortfall_split terms", "sgn x (H3 - He) / P, He the hedge's average fill (named hedge_impact until 3 Dec)", _BPS_P, _COST, "hedge arrival to hedge fills"),
    ("fee_diff_bps", "shortfall_split terms", "actual fees (maker share + hedge) - the fees the signal assumed", _BPS_P, _COST, "fills"),
    ("quote_price_term_bps", "shortfall_split terms", "the gross edge at the signal's quote price minus the gross edge at the fill price", _BPS_P, _COST, "signal to maker fill"),
    ("believed_allowances_bps", "shortfall_split terms", "what the believed net edge deducted beyond fees (safety buffer, expected adverse move, expected funding); enters with a minus sign", _BPS_P, "positive = a smaller shortfall", "signal"),
    ("delay_size_basis_bps", "shortfall_split chain parts (P3)", "sgn x (H0 - H0 at the child's size) / P: H0 recomputed on the signal-time book for the size actually filled", _BPS_P, _COST, "signal"),
    ("delay_market_bps", "shortfall_split chain parts (P3)", "sgn x (H0 at the child's size - H1) / P", _BPS_P, _COST, "signal to maker fill"),
    ("notification_processing_drift_bps", "shortfall_split chain parts (P3)", "sgn x (H1 - H2) / P", _BPS_P, _COST, "maker fill to hedge intent created"),
    ("routing_drift_bps", "shortfall_split chain parts (P3)", "sgn x (H2 - H3) / P", _BPS_P, _COST, "hedge intent created to hedge arrival"),
    ("quote_price_amend_bps", "shortfall_split chain parts (P3)", "sgn x (filled limit - placed limit) / P: the part of the quote-price term the amends made", _BPS_P, _COST, "placement to the last amend"),
    ("quote_price_rest_bps", "shortfall_split chain parts (P3)", "quote_price_term - quote_price_amend; the sum of the four parts below (basis, placement, improvement, unattributed)", _BPS_P, _COST, "signal to maker fill"),
    ("quote_price_basis_bps", "shortfall_split chain parts (P3)", "sgn x (H0 - M0) x (1/M0 - 1/P) x 10,000: the same gross edge counted in bps of the signal's quote price M0 against bps of the fill price P (a change of reference, not a trade cost)", _BPS_P, _COST, "signal to maker fill"),
    ("quote_price_placement_bps", "shortfall_split chain parts (P3)", "sgn x (placed limit - M0) / P: the signal's quote price to the limit sent (tick rounding and any adjustment at placement); 0 when the limits were not recorded", _BPS_P, _COST, "signal to placement"),
    ("quote_price_improvement_bps", "shortfall_split chain parts (P3)", "sgn x (P - filled limit) / P: the fill price against the order's limit at the fill (negative = filled better than the limit); 0 when the limits were not recorded", _BPS_P, _COST, "the maker fill"),
    ("quote_price_unattributed_bps", "shortfall_split chain parts (P3)", "quote_price_rest less the three parts above: about 0 when the limits were recorded; otherwise sgn x (P - M0) / P, placement and improvement together, not separable", _BPS_P, _COST, "signal to maker fill"),
    ("funding_bps", "shortfall_split chain parts (P3)", "actual funding of the pair (its share of each settlement, by quantity) minus the funding the signal expected", _BPS_P, _COST, "maker fill to end of run"),
    ("believed_allowances_ex_funding_bps", "shortfall_split chain parts (P3)", "believed_allowances less the expected funding (which moves to funding_bps)", _BPS_P, "positive = a smaller shortfall", "signal"),
    ("residual_bps", "shortfall_split chain parts (P3)", "shortfall - the sum of the parts: checks the arithmetic only (about 1e-9)", _BPS_P, "none", "n/a"),
    ("vs_cost_calculator_bps", "execution benchmarks (7 Dec)", "sgn x (cost-calculator price - the hedge child's average fill), both after the taker fee. Cost-calculator price: the hedge-side books of every venue of the session except the maker venue, as the strategy saw them when the hedge intent was created (H2), walked for the child's size taking the next unit where it is cheapest after its taker fee. Null when those books could not fill the size. With one hedge venue it equals routing_drift + execution_walk plus the hedge fee's difference from that venue's schedule", _BPS_P, _COST, "hedge intent created to the hedge's fills"),
    ("cost_calculator_routing_gain_bps", "execution benchmarks (7 Dec)", "sgn x (cost-calculator price - the price of the routed hedge venue alone on the same books), both after the taker fee: what splitting across venues would add. Never negative; 0 when the session has one hedge venue", _BPS_P, "positive = the split is better than the routed venue alone", "hedge intent created"),
    ("maker_vs_interval_vwap_bps", "execution benchmarks (7 Dec)", "sgn x (P - the maker venue's interval VWAP): public prints on the maker venue from the signal to the pair's last hedge fill, before fees. Null when the window has no print", _BPS_P, _COST, "signal to the last hedge fill"),
    ("hedge_vs_interval_vwap_bps", "execution benchmarks (7 Dec)", "sgn x (the hedge venue's interval VWAP - He): public prints on the hedge venue from the signal to the pair's last hedge fill, before fees. Null when the window has no print", _BPS_P, _COST, "signal to the last hedge fill"),
    ("maker_vs_pre_vwap_bps", "execution benchmarks (7 Dec)", "sgn x (P - the maker venue's pre-order VWAP): public prints on the maker venue in the 300 s before the signal, before fees. Null when the window has no print", _BPS_P, _COST, "300 s before the signal"),
    ("hedge_vs_pre_vwap_bps", "execution benchmarks (7 Dec)", "sgn x (the hedge venue's pre-order VWAP - He): public prints on the hedge venue in the 300 s before the signal, before fees. Null when the window has no print", _BPS_P, _COST, "300 s before the signal"),
    ("hedge_vs_far_touch_bps", "execution benchmarks (7 Dec)", "sgn x (far touch - He), before fees. Far touch (build instructions of 7 Dec, Step 3a; the plan's far-side benchmark): the best price on the side the hedge consumes over the cost calculator's venues (every venue of the session but the maker venue), from the same books as the cost calculator. Null when no such book was recorded", _BPS_P, _COST, "hedge intent created"),
    ("hedge_vs_consolidated_mid_bps", "execution benchmarks (7 Dec)", "sgn x (consolidated mid - He), before fees. Consolidated mid (Step 3a): (highest bid + lowest ask) / 2 over every venue of the session with a two-sided book in the same snapshot as the cost calculator, the maker venue included. Null when the snapshot holds no two-sided book", _BPS_P, _COST, "hedge intent created"),
    ("realised_bps", "partial pairs (7 Dec)", "a maker fill NOT fully hedged: sgn x (hedge average - P) x hedged qty - the maker fee's share (hedged / qty) - the hedge fills' fees, over P x qty; 0 when nothing was hedged", "bps of the maker notional P x qty", "positive = money made", "maker fill to the last hedge fill"),
    ("outstanding_qty", "partial pairs (7 Dec)", "the maker quantity not hedged: qty - hedged qty", "base", "none", "the last hedge fill (the maker fill when nothing was hedged)"),
    ("marked_residual_bps", "partial pairs (7 Dec)", "sgn x (mark - P) x outstanding qty - the maker fee's share, over P x qty. mark = the walk of the hedge venue's view book for the outstanding size when the hedge stopped (OBSERVED), else its touch (ESTIMATED), else null (UNKNOWN, never 0); before the hedge fee. Not a P&L line: the pair ledger and the equity bridge carry these fills and any unwind", "bps of the maker notional P x qty", "positive = money made", "the last hedge fill (the maker fill when nothing was hedged)"),
    ("realised_plus_marked_bps", "partial pairs (7 Dec)", "realised_bps + marked_residual_bps: what the pair would have been had the rest been hedged at the mark; null when the mark is unknown", "bps of the maker notional P x qty", "positive = money made", "the last hedge fill"),
    ("side", "estimate_at_decision fields", "bid or ask: the maker side quoted", "text", "none", "signal"),
    ("quote_price", "estimate_at_decision fields", "the maker quote price the signal priced", "quote currency", "none", "signal"),
    ("hedge_touch", "estimate_at_decision fields", "the hedge venue's touch the hedge would hit", "quote currency", "none", "signal"),
    ("half_spread_bps", "estimate_at_decision fields", "half the maker venue's spread over its mid", "bps of the maker mid", "positive = wider", "signal"),
    ("safety_buffer_bps", "estimate_at_decision fields", "the profile's safety buffer deducted from the edge", "bps of the edge reference", _COST, "signal"),
    ("net_edge_bps", "estimate_at_decision fields", "the net edge the gate passed", "bps of the edge reference", "positive = gain", "signal"),
    ("gross_edge_bps", "estimate_at_decision fields", "the expected gross edge before fees and deductions", "bps of the edge reference", "positive = gain", "signal"),
    ("naive_edge_bps", "estimate_at_decision fields", "the edge if the current hedge touch were locked", "bps of the edge reference", "positive = gain", "signal"),
    ("conditional_edge_bps", "estimate_at_decision fields", "the expected edge conditional on the fill, less the safety buffer", "bps of the edge reference", "positive = gain", "signal"),
    ("edge_ref", "estimate_at_decision fields", "which price the edge is measured against", "text", "none", "signal"),
    ("ref_price", "estimate_at_decision fields", "that reference price", "quote currency", "none", "signal"),
    ("fee_bps", "estimate_at_decision fields", "maker fee + hedge taker fee assumed", "bps of the edge reference", _COST, "signal"),
    ("maker_fee_bps", "estimate_at_decision fields", "the maker fee assumed (in terms)", "bps of the edge reference", _COST, "signal"),
    ("taker_fee_bps", "estimate_at_decision fields", "the hedge taker fee assumed (in terms)", "bps of the edge reference", _COST, "signal"),
    ("expected_hedge_move_bps", "estimate_at_decision fields", "the expected hedge-venue move after the fill (S1 table or run value)", "bps", "negative = adverse", "signal"),
    ("expected_hedge_slippage_bps", "estimate_at_decision fields", "the expected hedge slippage (0 under vwap entry)", "bps of the edge reference", _COST, "signal"),
    ("funding_holding_bps", "estimate_at_decision fields", "the expected funding / holding cost deducted (in terms)", "bps of the edge reference", _COST, "signal"),
    ("failure_cost_bps", "estimate_at_decision fields", "p_fail x loss_fail (in terms)", "bps of the edge reference", _COST, "signal"),
    ("hedge_walk_bps", "estimate_at_decision fields", "the hedge VWAP for the size against the touch", "bps of the hedge touch", _COST, "signal"),
    ("hedge_price_basis", "estimate_at_decision fields", "vwap_for_size or touch", "text", "none", "signal"),
    ("edge_size_base", "estimate_at_decision fields", "the size the edge was computed for", "base units", "none", "signal"),
    ("p_fail", "estimate_at_decision fields", "the profile's hedge-failure probability (ASSUMED placeholder)", "ratio", "none", "signal"),
    ("loss_fail_bps", "estimate_at_decision fields", "the profile's loss on a failed hedge (ASSUMED placeholder)", "bps", _COST, "signal"),
    ("impact_bps", "estimate_at_decision fields", "MISSING by design: the arb strategy reads no impact curve", "bps", _COST, "signal"),
    ("delay_estimate_s", "estimate_at_decision fields", "MISSING by design: the arb strategy reads no latency estimate", "seconds", "none", "signal"),
    ("p_fill", "estimate_at_decision fields", "MISSING by design: no fill-probability model is used", "ratio", "none", "signal"),
    ("opportunity_cost_bps", "estimate_at_decision fields", "MISSING by design: no fill-probability model is used", "bps", _COST, "signal"),
    ("total_cost_bps", "estimate_at_decision fields", "the sum of the terms", "bps of the edge reference", _COST, "signal"),
    ("terms", "estimate_at_decision fields", "the deductions, one by one (maker_fee_bps, taker_fee_bps, expected_hedge_slippage_bps, funding_holding_bps, failure_cost_bps, safety_buffer_bps)", "mapping", "none", "signal"),
    ("inputs_label", "estimate_at_decision fields", "where each assumed input comes from", "mapping", "none", "signal"),
    ("hedge_cost", "estimate_at_decision fields", "the hedge-cost estimate of the signal's hedge venue and size (execution.hedge.cost_estimate record): static_walk_bps, arrival_bps (p50, p75, p95), impact_bps, latency_used_s, confidence; each a number or a named reason", "mapping", "none", "signal"),
    ("predicted_static_walk_bps", "predicted columns (Step 5f, 7 Dec)", "the walk of the hedge size across the hedge-side books at the hedge decision, before fee, against the best price on that side; beside execution_walk_bps", "bps of the hedge venue's far touch", _COST, "hedge chain opened (the signal in the plain split)"),
    ("predicted_arrival_p50_bps", "predicted columns (Step 5f, 7 Dec)", "the median of the fitted arrival cost (the price move between the hedge decision and the order's arrival) for the venue, size band and regime; beside routing_drift_bps", "bps of the price at the decision", _COST, "hedge chain opened (the signal in the plain split)"),
    ("predicted_arrival_p75_bps", "predicted columns (Step 5f, 7 Dec)", "the 75th percentile of the same fitted arrival cost", "bps of the price at the decision", _COST, "hedge chain opened (the signal in the plain split)"),
    ("predicted_arrival_p95_bps", "predicted columns (Step 5f, 7 Dec)", "the 95th percentile of the same fitted arrival cost; the calibration's acceptance reads its coverage", "bps of the price at the decision", _COST, "hedge chain opened (the signal in the plain split)"),
    # N7 (owner 9 Dec, D5): the per-parent and per-hedge measures of the optimal-execution N-block (N1 re-measure, N2 size ladder; out/integration/sor_ems_build_7dec/speed_s3/s3_report.py
    # n1 / n2). Labels only: the report computes them from the run files and the RAW recorded books, nothing in the core emits them.
    ("parent_is_bps", "parent implementation shortfall (N1, 10 Dec)", "implementation shortfall of one parent intent over both legs (Perold): each leg's fills against that leg's raw mid at the parent's open, fees in, and each leg's unfilled quantity marked at its raw mid at the parent's end; for a pair parent the unfilled part therefore costs the change of the cross-venue gap times the quantity", "bps of the parent's target notional at the arrival mids", _COST, "parent open to parent end"),
    ("parent_delay_drift_bps", "parent implementation shortfall (N1, 10 Dec)", "the leg's raw mid at each child's send minus at the parent's open, times the child's filled quantity (the waiting of the schedule)", "bps of the parent's target notional at the arrival mids", _COST, "parent open to child send"),
    ("parent_quote_rest_drift_bps", "parent implementation shortfall (N1, 10 Dec)", "a post-only child only: its fill price against the leg's raw mid at its send (what resting earned or lost); about the negative of parent_delay_drift_bps when the rest earns back the wait", "bps of the parent's target notional at the arrival mids", _COST, "child send to child fill"),
    ("parent_notification_processing_drift_bps", "parent implementation shortfall (N1, 10 Dec)", "hedge leg: the hedge venue's raw mid at the hedge send minus at its maker fill", "bps of the parent's target notional at the arrival mids", _COST, "maker fill to hedge send"),
    ("parent_routing_drift_bps", "parent implementation shortfall (N1, 10 Dec)", "hedge leg: the raw mid at the hedge fill minus at its send, before the walk", "bps of the parent's target notional at the arrival mids", _COST, "hedge send to hedge fill"),
    ("parent_execution_walk_bps", "parent implementation shortfall (N1, 10 Dec)", "taker children: the fill price against the raw mid at the fill (the book walk at arrival, not a causal impact)", "bps of the parent's target notional at the arrival mids", _COST, "child fill"),
    ("parent_fees_bps", "parent implementation shortfall (N1, 10 Dec)", "every fee of the parent's children, both legs", "bps of the parent's target notional at the arrival mids", _COST, "fills"),
    ("parent_funding_bps", "parent implementation shortfall (N1, 10 Dec)", "the funding the parent's position paid (the run's consolidated funding, sign flipped)", "bps of the parent's target notional at the arrival mids", _COST, "first fill to end of run"),
    ("parent_opportunity_bps", "parent implementation shortfall (N1, 10 Dec)", "the unfilled quantity of each leg times the move of that leg's raw mid from the parent's open to its end; a pair parent's is the gap change times the unfilled quantity", "bps of the parent's target notional at the arrival mids", _COST, "parent open to parent end"),
    ("parent_opportunity_maker_leg_only_bps", "parent implementation shortfall (N1, 10 Dec)", "the same unfilled quantity marked on the maker leg alone: the one-leg view, which a pair parent does not carry; shown beside, never added", "bps of the parent's target notional at the arrival mids", _COST, "parent open to parent end"),
    ("parent_unexplained_residual_bps", "parent implementation shortfall (N1, 10 Dec)", "parent_is_bps minus the sum of the terms above, reconciled to the ledger's TRADE_FILL and FEE postings: checks the arithmetic (about 1e-12 in the 36 S3 runs)", "bps of the parent's target notional at the arrival mids", "none", "n/a"),
    ("increment_cost_bps", "parent implementation shortfall (N1, 10 Dec)", "cost per completed unit: per opportunity (one child and its hedge), the filled pair's cost against the arrival mids, fees in; its p50, p95, p99 and the mean beyond p95 are the tails", "bps of the opportunity's filled notional", _COST, "child send to the last hedge fill"),
    ("amount_time_unhedged_base_s", "parent implementation shortfall (N1, 10 Dec)", "the integral over time of the base filled on one leg and not yet on the other", "base x seconds", "positive = longer exposure", "maker fill to hedge fill"),
    ("escalation_share", "parent implementation shortfall (N1, 10 Dec)", "the share of sent slices that went out as a capped IOC (behind schedule or IOC tactic)", "ratio", "none", "parent open to parent end"),
    ("censored_children", "parent implementation shortfall (N1, 10 Dec)", "children cancelled, expired, rejected or part-filled, with their unfilled quantity: censored, never counted as filled at their limit", "count and base", "none", "parent open to parent end"),
    ("paired_lifecycle_pnl_usd", "parent implementation shortfall (N1, 10 Dec)", "the run's strategy equity P&L over the parent's whole lifecycle (both legs, fees, funding)", "USD", "positive = money made", "run start to run end"),
    ("hedge_whole_size_impact_bps", "hedge size ladder (N2, 10 Dec)", "one hedge (all HEDGE fills of one opportunity): the sum over its fills of the fill price against the hedge venue's raw mid at that piece's send, times the quantity", "bps of the triggered base at the hedge venue's raw mid at the trigger", _COST, "each piece's send to its fill"),
    ("hedge_extra_unhedged_time_bps", "hedge size ladder (N2, 10 Dec)", "the waiting cost of slicing: the sum over the pieces of the raw mid at the piece's send minus the raw mid at the trigger (the maker fill), times the quantity; about 0 for an immediate hedge", "bps of the triggered base at the hedge venue's raw mid at the trigger", _COST, "maker fill to each piece's send"),
    ("hedge_fees_bps", "hedge size ladder (N2, 10 Dec)", "the fees of the hedge's fills", "bps of the triggered base at the hedge venue's raw mid at the trigger", _COST, "hedge fills"),
    ("hedge_total_bps", "hedge size ladder (N2, 10 Dec)", "hedge_whole_size_impact_bps + hedge_extra_unhedged_time_bps + hedge_fees_bps; the crossover is read on it per realised-size bin", "bps of the triggered base at the hedge venue's raw mid at the trigger", _COST, "maker fill to the last hedge fill"),
    ("hedge_unhedged_base_s", "hedge size ladder (N2, 10 Dec)", "the integral over the hedge's life of the triggered base not yet hedged", "base x seconds", "positive = longer exposure", "maker fill to the last hedge fill"),
    ("predicted_confidence", "predicted columns (Step 5f, 7 Dec)", "fitted, stale, insufficient or assumed: only a fitted estimate is a prediction; the others are stated and may loosen no limit", "text", "none", "hedge chain opened (the signal in the plain split)"),
)

# Framework heading of each COST_DICTIONARY row (owner 6 Dec). Realised chain: H0 -> H1 = Delay drift; H1 -> H2 and H2 -> H3 = Hedge latency drift; H3 -> He = Market impact (the book walk at
# arrival, not a causal impact); fee_diff = Fees. A pre-trade estimate field carries the heading of the realised term it forecasts. "none": the quote-price terms (amend and rest), funding,
# believed allowances and the arithmetic residual, which no heading covers. Opportunity has no realised column the core emits: its measures are the per-parent opportunity report and N1's parent_opportunity_bps (S3 report).
_DD, _HL, _MI, _FE, _OP = FRAMEWORK_HEADINGS
FRAMEWORK_HEADING_OF: dict[str, str] = {
    "predicted_static_walk_bps": _MI, "predicted_arrival_p50_bps": _HL, "predicted_arrival_p75_bps": _HL, "predicted_arrival_p95_bps": _HL,      # Step 5f: the heading of the realised term each forecasts
    "M0-Ma": FRAMEWORK_HEADING_NONE, "H1-H0": _DD, "H2-H1": _HL, "H3-H2": _HL, "He-H3": _MI,
    "delay_drift_bps": _DD, "hedge_latency_drift_bps": _HL, "execution_walk_bps": _MI, "fee_diff_bps": _FE,
    "quote_price_term_bps": FRAMEWORK_HEADING_NONE, "believed_allowances_bps": FRAMEWORK_HEADING_NONE,
    "delay_size_basis_bps": _DD, "delay_market_bps": _DD, "notification_processing_drift_bps": _HL, "routing_drift_bps": _HL,
    "quote_price_amend_bps": FRAMEWORK_HEADING_NONE, "quote_price_rest_bps": FRAMEWORK_HEADING_NONE, "funding_bps": FRAMEWORK_HEADING_NONE,
    "quote_price_basis_bps": FRAMEWORK_HEADING_NONE, "quote_price_placement_bps": FRAMEWORK_HEADING_NONE, "quote_price_improvement_bps": FRAMEWORK_HEADING_NONE,
    "quote_price_unattributed_bps": FRAMEWORK_HEADING_NONE,
    "believed_allowances_ex_funding_bps": FRAMEWORK_HEADING_NONE, "residual_bps": FRAMEWORK_HEADING_NONE,
    "fee_bps": _FE, "maker_fee_bps": _FE, "taker_fee_bps": _FE,
    "expected_hedge_move_bps": _HL, "delay_estimate_s": _HL,
    "expected_hedge_slippage_bps": _MI, "hedge_walk_bps": _MI, "impact_bps": _MI,
    "p_fill": _OP, "opportunity_cost_bps": _OP,
    # N7 (owner 9 Dec, D5): the N1 parent terms and the N2 hedge terms under the v2 framework's headings
    "parent_delay_drift_bps": _DD, "parent_notification_processing_drift_bps": _HL, "parent_routing_drift_bps": _HL, "parent_execution_walk_bps": _MI, "parent_fees_bps": _FE,
    "parent_opportunity_bps": _OP, "parent_opportunity_maker_leg_only_bps": _OP,
    "hedge_whole_size_impact_bps": _MI, "hedge_extra_unhedged_time_bps": _HL, "hedge_fees_bps": _FE,
}
for _name, *_rest in COST_DICTIONARY:
    FRAMEWORK_HEADING_OF.setdefault(_name, FRAMEWORK_HEADING_NONE)
del _name, _rest


def cost_dictionary_markdown() -> str:
    """The cost dictionary as a markdown table (docs/metric_dictionary.md, section "Cost dictionary")."""
    lines = ["## Cost dictionary (Phase 4 P9, generated from crypto_stat_arb.metrics.COST_DICTIONARY)", "",
             "Framework heading: the Execution Cost & Liquidity Framework v2 (6 Dec 2026), section 2.1, five headings: " + ", ".join(FRAMEWORK_HEADINGS) + ". Realised rows: H0 -> H1 is "
             "Delay drift, H1 -> H3 Hedge latency drift, H3 -> He Market impact (the book walk at arrival, not a causal impact), fee_diff Fees. A pre-trade (estimate_at_decision) row carries the "
             "heading of the realised term it forecasts. 'none': no heading covers the term (quote-price, funding, allowances, the arithmetic residual). The core emits no realised Opportunity row: its "
             "measures are the per-parent opportunity report (session_opportunity_report.jsonl) and the N1 row parent_opportunity_bps. Fitted impact curves are labelled OBSERVATIONAL_PUBLIC_FLOW; total cost grows with size ^ (1 + delta). "
             "The Tier 2 fits (new_backtest.impact_fit fit_a and fit_b) take the PEAK mid move of a run of same-side prints as their dependent variable, not an average cost per unit "
             "(N0, 10 Dec: the framework v2 report's 'average cost per unit' label is wrong). The N1 (parent) and N2 (hedge) rows are computed by the S3 report "
             "(out/integration/sor_ems_build_7dec/speed_s3/s3_report.py) from the run files and the raw recorded books; the core does not emit them.", "",
             "| Name | Group | Definition | Unit | Sign | Timestamp | Framework heading |", "|---|---|---|---|---|---|---|"]
    for name, group, definition, unit, sign, ts in COST_DICTIONARY:
        lines.append(f"| `{name}` | {group} | {definition} | {unit} | {sign} | {ts} | {FRAMEWORK_HEADING_OF[name]} |")
    return "\n".join(lines) + "\n"


def definitions() -> dict[str, dict[str, Any]]:
    return {name: asdict(metric) for name, metric in sorted(DICTIONARY.items())}


# -- P&L ------------------------------------------------------------------------
def plan_total(plans: Iterable[Any], field: str) -> Decimal:
    """``sum(plan.<field>)``: plan_gross_pnl, plan_fees, plan_net_pnl, unwind cost."""
    return sum((getattr(plan, field) for plan in plans), Decimal("0"))


# -- execution cost -------------------------------------------------------------
def slippage_per_unit(side: str, benchmark: Decimal, average_price: Decimal) -> Decimal:
    """Positive = adverse: paid more on a BUY, received less on a SELL."""
    return average_price - benchmark if side == "BUY" else benchmark - average_price


def weighted_slippage_bps(slippage_quote: Decimal, benchmark_notional: Decimal) -> Decimal:
    return slippage_quote / benchmark_notional * BPS if benchmark_notional else Decimal("0")


def markout_bps(side: str, fill_price: float, later_mid: float) -> float:
    """Positive = favourable: the mid rose after a BUY or fell after a SELL."""
    move = (later_mid - fill_price) / fill_price * 10_000
    return move if side == "BUY" else -move


# -- distribution statistics and their support (the 09 Nov markout note, section 7) ---------------------------------------
# Every result carries: how many rows were kept, how many left out and why, the signed mean, the median, p5 / p95 and a block-bootstrap
# interval (blocks = days by default, so rows of one day are not treated as independent). A statistic that cannot be given says WHY:
# "unavailable" (no rows) or "insufficient_support" (too few rows or blocks for the interval). Plain floats: these are report numbers.
def quantile(sorted_values: list[float], q: float) -> float:
    """Linear-interpolation quantile of an already sorted, non-empty list."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = q * (len(sorted_values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def block_bootstrap_ci(values: list[float], block_ids: list, *, reps: int = 1000, seed: int = 0, level: float = 0.95,
                       min_blocks: int = 2) -> list[float] | None:
    """Percentile interval of the mean, resampling whole BLOCKS (all rows of one block id together) with replacement; deterministic for a given seed.
    None when there are fewer than `min_blocks` blocks (one day of data cannot give a day-block interval)."""
    import random
    sums: dict = {}
    for v, b in zip(values, block_ids):
        s_n = sums.setdefault(b, [0.0, 0])
        s_n[0] += v
        s_n[1] += 1
    blocks = list(sums.values())
    if len(blocks) < min_blocks:
        return None
    rng = random.Random(seed)
    k = len(blocks)
    means = []
    for _ in range(reps):
        tot = cnt = 0
        for _ in range(k):
            sm, n = blocks[rng.randrange(k)]
            tot += sm
            cnt += n
        means.append(tot / cnt)
    means.sort()
    tail = (1.0 - level) / 2.0
    return [quantile(means, tail), quantile(means, 1.0 - tail)]


def distribution_stats(values: list[float], block_ids: list | None = None, *, reps: int = 1000, seed: int = 0, min_n: int = 1,
                       min_blocks: int = 2) -> dict[str, Any]:
    """n, signed mean, median, p5, p95 and the block-bootstrap interval of the mean, with the reason when something is missing.
    status: "ok" | "unavailable" (no rows) | "insufficient_support" (fewer than min_n rows). ci95 is None with ci_status
    "insufficient_blocks" when there are fewer than min_blocks blocks (or no block ids were given)."""
    n = len(values)
    if n == 0:
        return {"status": "unavailable", "n": 0, "reason": "no rows"}
    ordered = sorted(values)
    out: dict[str, Any] = {"status": "ok" if n >= min_n else "insufficient_support", "n": n, "mean": sum(values) / n,
                           "median": quantile(ordered, 0.5), "p5": quantile(ordered, 0.05), "p95": quantile(ordered, 0.95)}
    if n < min_n:
        out["reason"] = f"{n} rows, {min_n} needed"
    ci = block_bootstrap_ci(values, block_ids, reps=reps, seed=seed, min_blocks=min_blocks) if block_ids is not None else None
    out["blocks"] = len(set(block_ids)) if block_ids is not None else 0
    out["ci95"] = ci
    out["ci_status"] = "ok" if ci is not None else "insufficient_blocks"
    return out


def metadata_block(*, denominator: str, total: int, kept: int, excluded: dict[str, int] | None = None, splits: dict[str, Any] | None = None,
                   dependence: str = "", horizon_support: dict[str, Any] | None = None, notes: str = "") -> dict[str, Any]:
    """The table every result carries (09 Nov markout note, section 7): coverage (kept of total), the denominator in words, the rows left out by
    reason, horizon support where horizons exist, the split definitions and how dependent rows were treated."""
    return {"coverage": {"rows_total": total, "rows_kept": kept, "share_kept": kept / total if total else None},
            "denominator": denominator, "excluded_by_reason": dict(excluded or {}), "horizon_support": horizon_support, "splits": splits,
            "dependence": dependence, "notes": notes}


# ---- stage trace (owner 12 Nov, EMS note section 6): the evidence file of an acceptance case ----------------------------------------------------------------------------------------------------------------
_STAGE_OF_LIFECYCLE = {"SENT": "request_sent", "ACKNOWLEDGED": "exchange_effective_notified", "REPLACED": "amend_confirmed_notified", "CANCEL_REQUESTED": "cancel_requested", "AMEND_REQUESTED": "amend_requested",
                       "AMEND_ACCEPTED": "amend_accepted_not_confirmed", "CANCELLED": "cancel_notified", "PARTIAL": "fill_notified", "FILLED": "fill_notified", "REJECTED": "reject_notified", "TIMED_OUT": "timeout"}
_STAGE_OF_EVENT = {"OPPORTUNITY": "decision", "FILL": "fill_booked", "HEDGE_SUBMIT": "hedge_sent", "HEDGE_CAP_SIZE_AWARE": "hedge_cap_decided", "QUOTE_WITHDRAWN": "quote_withdrawn", "QUOTE_URGENT_CANCEL": "urgent_cancel",
                   "AMEND_REQUESTED": "amend_requested", "AMEND_ACCEPTED_NOT_CONFIRMED": "amend_accepted_not_confirmed", "AMEND_CONFIRMED": "amend_confirmed", "AMEND_REJECTED": "amend_rejected", "AMEND_TIMEOUT": "amend_timeout",
                   "AMEND_FALLBACK_CANCEL": "amend_fallback_cancel", "AMEND_LINEAGE_COMPLETE_CANCEL": "lineage_complete_cancel", "ORDER_UPDATE_DUPLICATE_SUPPRESSED": "duplicate_report_suppressed",
                   "NEW_RISK_HELD_RESTART_RECONCILIATION": "new_risk_held_restart", "HEDGE_ALARM": "alert", "UNWIND_EXHAUSTED_ALARM": "alert", "BREAKER_TRIP": "alert", "KILL_SWITCH_STATE_TRANSITION": "alert",
                   "MARGIN_PRICE_PAUSE": "alert", "HEDGE_CHAIN_OPENED": "hedge_chain_opened", "VENUE_ORDER_QUERY": "venue_queried"}


def stage_trace(events: Iterable[Mapping[str, Any]], market: Iterable[tuple[float, str, str]] = ()) -> list[dict[str, Any]]:
    """The timestamped stages of a case, one row each, in time order: market event received (`market` rows: (ts_s, venue, kind), supplied by the case), decision, request sent, exchange-effective and notified,
    fills in between, notification received, hedge sent, plus the alerts and the amend / withdrawal steps. Built from the ledger's events only: nothing is invented, a stage the run did not reach is simply absent."""
    rows: list[dict[str, Any]] = [{"ts": float(ts), "stage": "market_event_received", "venue": venue, "kind": kind} for ts, venue, kind in market]
    for e in events:
        kind = e["event_type"]
        stage = _STAGE_OF_LIFECYCLE.get(str(e.get("lifecycle_event"))) if kind == "ORDER_LIFECYCLE" else _STAGE_OF_EVENT.get(kind)
        if stage is None:
            continue
        row = {"ts": e["ts_ns"] / 1e9, "stage": stage, "event": kind}
        for k in ("order_id", "venue", "source", "side", "reason", "fill_quantity", "fill_price", "cumulative_filled_quantity", "replacement_order_id", "cap", "touch", "touch_covers", "net_edge_bps",
                  "confirmed_residual_base", "pending_hedge_qty", "oldest_exposure_age_s", "execution_blocked_reason"):
            if e.get(k) is not None:
                row[k] = str(e[k]) if not isinstance(e[k], (int, float, bool)) else e[k]
        rows.append(row)
    return sorted(rows, key=lambda r: (r["ts"], r["stage"]))


# ---- EMS path coverage (owner 12 Nov, v1_9_TOLERANCES.md section J) -----------------------------------------------------------------------------------------------------------------------------------------
def ems_path_coverage(events: list[Mapping[str, Any]], journal: list[Mapping[str, Any]], children: list[Any], hedge_order_ids: set[str], executor_diag: Mapping[str, float], clip_binding: Mapping[str, int],
                      ticks: Mapping[str, Any], lifecycle_rows: list[Mapping[str, Any]], layer_config: Mapping[str, Any] | None) -> dict[str, Any]:
    """The count of every EMS path that occurred in a run, from the ledger, the layer journal and the orders themselves, plus the per-order checks (tactic and placement J2, tick and non-loosening rounding J3).
    Every path is listed; a path that did not occur has count 0 and the note "not exercised in this run" (never omitted). `children` are the plans' ChildOrder objects."""
    from collections import Counter
    from decimal import Decimal
    ev = Counter(e["event_type"] for e in events)
    states = Counter(r["to"] for r in journal if r.get("event") == "state")
    hedge_to = Counter(e.get("to_state") for e in events if e["event_type"] == "HEDGE_STATE")
    makers = [c for c in children if c.post_only and c.order_role == "PRIMARY"]
    hedges = [c for c in children if c.order_id in hedge_order_ids]
    unwinds = [c for c in children if c.order_role == "UNWIND"]
    full = sum(1 for h in hedges if h.filled_quantity >= h.quantity > 0)
    zero = sum(1 for h in hedges if h.filled_quantity == 0)
    cap_events = ev.get("HEDGE_CAP_SIZE_AWARE", 0)
    paths: dict[str, Any] = {
        "intent_states": {s: states.get(s, 0) for s in ("accepted", "working", "partially_done", "done", "escalated", "failed", "unknown")},
        "maker_placed": len(makers), "maker_clipped_by_hedge_depth": clip_binding.get("depth", 0), "maker_sized_by_inventory": clip_binding.get("inventory", 0), "maker_sized_by_clip": clip_binding.get("clip", 0),
        **({"maker_sized_by_participation": clip_binding["participation"]} if "participation" in clip_binding else {}),     # Step 4 P3 (arb.sizing_record): only when counted
        "maker_withdrawn_on_event": ev.get("QUOTE_WITHDRAWN", 0), "maker_expired_at_lifetime": ev.get("ORDER_LIFETIME_EXPIRED", 0),
        "maker_cancel_while_submitted": sum(1 for r in lifecycle_rows if r.get("cancel_while_sent")),
        "hedge_ioc_full": full, "hedge_ioc_partial": len(hedges) - full - zero, "hedge_ioc_zero": zero, "hedge_retry": hedge_to.get("RETRYING", 0),
        "query_before_replace": ev.get("VENUE_ORDER_QUERY", 0), "unwind_intents": ev.get("UNWIND_INTENT", 0), "unwind_orders": len(unwinds), "flatten_market_banded": ev.get("BREAKER_FLATTEN", 0),
        "gate_refused_or_would_refuse": ev.get("RISK_GATE_REFUSED", 0) + ev.get("RISK_GATE_WOULD_REFUSE", 0), "breaker_trip": ev.get("BREAKER_TRIP", 0), "breaker_alarm": ev.get("BREAKER_ALARM", 0),
        "margin_pause": ev.get("MARGIN_PRICE_PAUSE", 0), "margin_resume": ev.get("MARGIN_PRICE_RESUME", 0), "lot_residual": ev.get("HEDGE_LOT_RESIDUAL", 0), "lot_residual_alarm": ev.get("HEDGE_LOT_RESIDUAL_ALARM", 0),
        "rate_limit_deferral": ev.get("CHILD_DISPATCH_THROTTLED", 0) + ev.get("PACKAGE_DISPATCH_THROTTLED", 0), "quote_skipped_rate_limit": ev.get("QUOTE_SKIPPED_RATE_LIMIT", 0), "duplicate_updates_suppressed": ev.get("ORDER_UPDATE_DUPLICATE_SUPPRESSED", 0),
        "late_fills_after_cancel": sum(1 for r in lifecycle_rows for f in r.get("fills", []) if r.get("cancel_conf_ts") is not None and f[0] >= r["cancel_conf_ts"]),
        "fills_during_cancel_pending": sum(1 for r in lifecycle_rows for f in r.get("fills", []) if r.get("cancel_req_ts") is not None and f[0] >= r["cancel_req_ts"] and (r.get("cancel_conf_ts") is None or f[0] < r["cancel_conf_ts"])),
        "participation_cap_would_bind": int(executor_diag.get("participation_cap_would_bind", 0)), "hedge_cap_size_aware": cap_events, "hedge_cap_touch_slack": max(0, ev.get("HEDGE_SUBMIT", 0) - cap_events),
        "amend_requested": ev.get("AMEND_REQUESTED", 0), "restart_gate_held": ev.get("NEW_RISK_HELD_RESTART_RECONCILIATION", 0), "reconciliation_disagreement": ev.get("RECONCILIATION_DISAGREEMENT", 0),
        "kill_switch_transitions": ev.get("KILL_SWITCH_STATE_TRANSITION", 0), "hedge_alarm": ev.get("HEDGE_ALARM", 0), "unwind_exhausted_alarm": ev.get("UNWIND_EXHAUSTED_ALARM", 0),
    }
    out = {"paths": paths, "not_exercised": sorted(k for k, v in paths.items() if v == 0 or (isinstance(v, dict) and not any(v.values()))), "note_zero": "count 0 = not exercised in this run (listed, never omitted)"}
    # J2: tactic and placement of every order
    tactic_rows, tactic_violations = [], []
    for c in children:
        if c.order_id in hedge_order_ids:
            tactic = "IOC_CAPPED"; ok = c.time_in_force == "IOC" and c.order_type == "LIMIT"
        elif c.order_role == "UNWIND":
            tactic = "MARKET_BANDED"; ok = True
        elif c.post_only and c.order_role == "PRIMARY":
            tactic = "PASSIVE"; ok = c.time_in_force == "GTC"
        else:
            tactic, ok = "OTHER", c.order_role != "PRIMARY"
        tactic_rows.append(tactic)
        if not ok:
            tactic_violations.append({"order_id": c.order_id, "tactic": tactic, "role": c.order_role, "tif": c.time_in_force, "type": c.order_type})
    out["tactic_by_order"] = dict(Counter(tactic_rows))
    out["tactic_violations"] = tactic_violations
    out["placement"] = (layer_config or {}).get("primary", {}).get("placement")
    out["tactic_choice"] = "refused for the arb pairing maker_taker (ExecutionConfig: tactic_choice is never set with maker_taker)"
    # J3: no off-tick price; the size-aware caps equal the non-loosening grid rule
    off_tick = []
    for c in children:
        if c.limit_price is None:
            continue
        tick = Decimal(str(ticks.get(c.venue.lower(), ticks.get(c.venue, 0)) or 0))
        if tick > 0 and Decimal(str(c.limit_price)) % tick != 0:
            off_tick.append({"order_id": c.order_id, "venue": c.venue, "price": str(c.limit_price), "tick": str(tick)})
    loosened = []
    for e in events:
        if e["event_type"] == "HEDGE_CAP_SIZE_AWARE" and e.get("cap") is not None and e.get("touch") is not None:
            cap, touch = Decimal(str(e["cap"])), Decimal(str(e["touch"]))
            if (e["side"] == "BUY" and cap < touch) or (e["side"] == "SELL" and cap > touch):
                loosened.append({"event": "cap on the wrong side of the touch", "cap": str(cap), "touch": str(touch)})
    out["checks"] = {"orders_checked": len(children), "off_tick": off_tick, "cap_on_the_wrong_side_of_touch": loosened, "pass": not off_tick and not loosened and not tactic_violations}
    return out


# ---- lifecycle report by regime (owner 12 Nov, EMS note section 6; definitions in out/integration/v1_9_TOLERANCES.md section D) ----------------------------------------------------------------------------
REGIME_DIMS = ("volatility", "spread", "liquidity")
_TERCILE = ("low", "mid", "high")


def regime_sample(prev_mid: float | None, bid: float, ask: float, bid_size: float, ask_size: float) -> tuple[float, float, float, float]:
    """One second of the maker venue's book as (volatility, spread, liquidity, mid): volatility = |mid change since the previous sample| in bps (0 for the first), spread = touch spread in bps, liquidity = bid plus ask size at the touch."""
    mid = (bid + ask) / 2.0
    vol = abs(mid - prev_mid) / prev_mid * 1e4 if prev_mid else 0.0
    return vol, (ask - bid) / mid * 1e4, bid_size + ask_size, mid


def tercile_cuts(values: list[float]) -> list[float]:
    """The two cut points (33.3rd and 66.7th percentile) of the training-set values: a value at or below the first is "low", at or below the second "mid", else "high"."""
    ordered = sorted(values)
    return [quantile(ordered, 1 / 3), quantile(ordered, 2 / 3)]


# Implementation plan, "Tier 2: the arrival table" (owner 10 Dec, "Yes, build them"): the three arrival-table features the regime terciles lack, with the plan's fixed starting buckets (ASSUMED,
# not fitted): the hedge size over the displayed depth inside the hedge cap, the hedge book's age at the decision (local receive), and the UTC hour in six four-hour blocks.
# feature -> (cuts, bucket names): a value below cuts[i] is names[i], at or above the last cut the last name.
ARRIVAL_FEATURES = {
    "size_depth": ((0.05, 0.10, 0.25), ("lt5pct", "5to10pct", "10to25pct", "gt25pct")),
    "book_age": ((0.050, 0.200), ("lt50ms", "50to200ms", "gt200ms")),
    "hour_block": ((4.0, 8.0, 12.0, 16.0, 20.0), ("h00_04", "h04_08", "h08_12", "h12_16", "h16_20", "h20_24")),
}


def arrival_feature_bucket(feature: str, value: float | None) -> str:
    """The bucket of one arrival feature (ARRIVAL_FEATURES): size_depth as a fraction (size / depth inside the cap; no depth = infinite = the top bucket), book_age in seconds, hour_block as the
    UTC hour of day (0 to 24). None or NaN = "unbucketed"."""
    if value is None or value != value:
        return "unbucketed"
    cuts, names = ARRIVAL_FEATURES[feature]
    return next((n for c, n in zip(cuts, names) if value < c), names[-1])


def arrival_features(size: float, depth_in_cap: float | None, book_age_s: float | None, ts_s: float) -> dict[str, str]:
    """The three arrival-feature buckets of one decision: size over depth inside the cap (depth None = unbucketed, 0 = the top bucket), the book's age, the UTC hour of `ts_s`."""
    ratio = None if depth_in_cap is None else (float(size) / float(depth_in_cap) if depth_in_cap > 0 else float("inf"))
    return {"size_depth": arrival_feature_bucket("size_depth", ratio), "book_age": arrival_feature_bucket("book_age", book_age_s),
            "hour_block": arrival_feature_bucket("hour_block", (float(ts_s) % 86400.0) / 3600.0)}


def regime_bucket(value: float | None, cuts: list[float] | None) -> str:
    if value is None or cuts is None:
        return "unbucketed"
    return _TERCILE[0] if value <= cuts[0] else _TERCILE[1] if value <= cuts[1] else _TERCILE[2]


def lifecycle_report(orders: list[Mapping[str, Any]], pairs: list[Mapping[str, Any]], markouts: list[Mapping[str, Any]], chains: list[Mapping[str, Any]], per_second: Mapping[int, tuple[float, float, float]],
                     boundaries: Mapping[str, Any] | None, *, min_bucket: int = 30, predictions: Iterable[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """The lifecycle report, in full and split by regime. Every split is a PARTITION of the run (the cells add up to the totals; checked and reported in `partition_check`); a cell with fewer than `min_bucket`
    quotes prints its counts and no rate.
    orders      maker quotes: {order_id, sent_ts, ack_ts, cancel_req_ts, cancel_conf_ts, fills: [[ts, qty]...], withdrawn, cancel_while_sent, amends}
    pairs       linked pair rows (pair_economics rows): maker_fill_ts, unhedged_interval_s, fully_hedged, hedge_children
    markouts    decomposed markout rows (maker role): ts, horizon_s, m_bps
    chains      hedge chain records (state at the end, retries)
    per_second  second -> (volatility, spread, liquidity) of the maker venue's book
    boundaries  {"volatility": [c1, c2], "spread": [...], "liquidity": [...]} from the TRAINING days only, or None (then only the hour split exists)
    predictions (Step 5e, 7 Dec; None = the report as before) hedge-cost samples {ts, venue, size_max_base, predicted: {p50, p75, p95} | None, realised_bps, confidence}: the report gains
                `hedge_cost_calibration` (prediction_calibration), each sample in the regime of its own second (the maker venue's book, as every split here)"""
    def regimes_at(ts: float | None) -> dict[str, str]:
        out = {d: "unbucketed" for d in REGIME_DIMS}
        if ts is None:
            return {**out, "utc_hour": "unbucketed"}
        sample = per_second.get(int(ts))
        if sample is not None and boundaries:
            for d, v in zip(REGIME_DIMS, sample):
                out[d] = regime_bucket(v, boundaries.get(d))
        hour = int(ts // 3600) % 24
        return {**out, "utc_hour": f"{hour:02d}"}

    def cell_of(rows: list[Mapping[str, Any]], ts_of) -> dict[str, dict[str, list]]:
        cells: dict[str, dict[str, list]] = {d: {} for d in (*REGIME_DIMS, "utc_hour")}
        for r in rows:
            for d, b in regimes_at(ts_of(r)).items():
                cells[d].setdefault(b, []).append(r)
        return cells

    def quote_stats(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        filled = sum(1 for r in rows if r.get("fills"))
        races_a = sum(1 for r in rows for f in r.get("fills", []) if r.get("cancel_req_ts") is not None and f[0] >= r["cancel_req_ts"] and (r.get("cancel_conf_ts") is None or f[0] < r["cancel_conf_ts"]))
        races_c = sum(1 for r in rows for f in r.get("fills", []) if r.get("cancel_conf_ts") is not None and f[0] >= r["cancel_conf_ts"])
        spreads = sorted(float(r["entry_spread_bps"]) for r in rows if r.get("entry_spread_bps") is not None)
        pnl = [float(r["net_pnl_usdt"]) for r in rows if r.get("net_pnl_usdt") is not None]
        extra = {"matched_entry_spread_bps": ({"n": len(spreads), "p50": quantile(spreads, 0.5), "min": spreads[0], "max": spreads[-1]} if spreads else {"n": 0}),
                 "lifecycle_net_pnl_usdt": {"n_quotes_with_pnl": len(pnl), "sum": sum(pnl) if pnl else None}, "label_pnl": "EXPLORATORY, mechanics only: mark = mid, no funding"}
        return {**extra, "quotes_placed": n, "quotes_filled": filled, "fill_rate": (filled / n) if n >= min_bucket else None, "withdrawn": sum(1 for r in rows if r.get("withdrawn")),
                "fills_during_cancel_pending": races_a, "cancel_while_submitted": sum(1 for r in rows if r.get("cancel_while_sent")), "late_fills_after_cancel": races_c,
                **({} if n >= min_bucket else {"note": f"n < {min_bucket}: counts only, no rate"})}

    def dist(values: list[float]) -> dict[str, Any]:
        if not values:
            return {"n": 0}
        o = sorted(values)
        return {"n": len(o), "p50": quantile(o, 0.5), "p99": quantile(o, 0.99), "max": o[-1]}

    # quotes and races, by the regime at placement
    q_cells = cell_of(list(orders), lambda r: r.get("sent_ts"))
    # residual exposure and hedge completion, by the regime at the maker fill
    p_cells = cell_of(list(pairs), lambda r: r.get("maker_fill_ts"))
    # adverse tails, by the regime at the fill
    m_cells = cell_of([m for m in markouts if m.get("role", "maker") == "maker"], lambda r: r.get("ts"))
    # message load per minute, the regime of a minute = the regime of its mean second
    minute_events: dict[int, dict[str, int]] = {}
    for r in orders:
        if r.get("sent_ts") is not None:
            minute_events.setdefault(int(r["sent_ts"] // 60), {"orders": 0, "cancels": 0, "amends": 0})["orders"] += 1
        if r.get("cancel_req_ts") is not None:
            minute_events.setdefault(int(r["cancel_req_ts"] // 60), {"orders": 0, "cancels": 0, "amends": 0})["cancels"] += 1
        for a_ts in r.get("amend_ts", []):
            minute_events.setdefault(int(a_ts // 60), {"orders": 0, "cancels": 0, "amends": 0})["amends"] += 1
    minute_rows = [{"minute": m, "ts": m * 60.0, **v} for m, v in sorted(minute_events.items())]

    def message_load(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
        return {k: dist([float(r[k]) for r in rows]) for k in ("orders", "cancels", "amends")}

    def block(q_rows, p_rows, m_rows, load_rows) -> dict[str, Any]:
        unhedged = [float(p["unhedged_interval_s"]) for p in p_rows if p.get("unhedged_interval_s") is not None]
        by_h = {}
        for h in sorted({float(m["horizon_s"]) for m in m_rows}):
            vals = sorted(float(m["m_bps"]) for m in m_rows if float(m["horizon_s"]) == h and m.get("m_bps") is not None)
            by_h[f"{h:g}s"] = {"n": len(vals), **({"p5": quantile(vals, 0.05), "p95": quantile(vals, 0.95)} if len(vals) >= 2 else {})}
        return {"quotes": quote_stats(q_rows), "message_load_per_minute": message_load(load_rows),
                "residual_exposure": {"unhedged_interval_s": dist(unhedged), "oldest_exposure_age_s": max(unhedged) if unhedged else None},
                "hedge_completion": {"maker_fills": len(p_rows), "fully_hedged": sum(1 for p in p_rows if p.get("fully_hedged")), "with_retry_or_split": sum(1 for p in p_rows if int(p.get("hedge_children") or 0) > 1)},
                "adverse_tails_markout_bps": by_h}

    # minutes get the regime of their mean second
    minute_cell: dict[str, dict[str, list]] = {d: {} for d in (*REGIME_DIMS, "utc_hour")}
    for row in minute_rows:
        secs = [per_second[s] for s in range(int(row["ts"]), int(row["ts"]) + 60) if s in per_second]
        mean = tuple(sum(x[i] for x in secs) / len(secs) for i in range(3)) if secs else None
        out = {d: "unbucketed" for d in REGIME_DIMS}
        if mean is not None and boundaries:
            for d, v in zip(REGIME_DIMS, mean):
                out[d] = regime_bucket(v, boundaries.get(d))
        out["utc_hour"] = f"{int(row['ts'] // 3600) % 24:02d}"
        for d, b in out.items():
            minute_cell[d].setdefault(b, []).append(row)
    total = block(list(orders), list(pairs), [m for m in markouts if m.get("role", "maker") == "maker"], minute_rows)
    by_regime: dict[str, dict[str, Any]] = {}
    check: dict[str, Any] = {}
    for d in (*REGIME_DIMS, "utc_hour"):
        keys = sorted(set(q_cells[d]) | set(p_cells[d]) | set(m_cells[d]) | set(minute_cell[d]))
        by_regime[d] = {k: block(q_cells[d].get(k, []), p_cells[d].get(k, []), m_cells[d].get(k, []), minute_cell[d].get(k, [])) for k in keys}
        check[d] = {"quotes": sum(len(v) for v in q_cells[d].values()) == len(orders), "maker_fills": sum(len(v) for v in p_cells[d].values()) == len(pairs),
                    "markouts": sum(len(v) for v in m_cells[d].values()) == sum(1 for m in markouts if m.get("role", "maker") == "maker"),
                    "minutes": sum(len(v) for v in minute_cell[d].values()) == len(minute_rows)}
    hedge_end = {}
    for c in chains:
        hedge_end[str(c.get("state"))] = hedge_end.get(str(c.get("state")), 0) + 1
    return {"label": "EXPLORATORY: lifecycle report by regime (definitions: v1_9_TOLERANCES.md section D)", "total": total, "by_regime": by_regime, "hedge_chains_by_final_state": hedge_end,
            "regime_boundaries": dict(boundaries) if boundaries else None, "partition_check": check, "partition_ok": all(all(v.values()) for v in check.values()), "min_bucket": min_bucket,
            **({"hedge_cost_calibration": prediction_calibration([{**p, "regime": {d: b for d, b in regimes_at(p.get("ts")).items() if d in REGIME_DIMS}} for p in predictions]),
                "hedge_cost_drift": prediction_drift(predictions)}
               if predictions is not None else {})}


def _fill_fee(fill: Mapping[str, Any]) -> Any:
    """The fee of THIS fill: the ledger row carries `fee` (cumulative on the order) and `fee_delta` (this fill); a row without fee_delta is taken as a single fill."""
    value = fill.get("fee_delta")
    return value if value not in (None, "") else (fill.get("fee") or 0.0)


def pair_economics(fills: list[Mapping[str, Any]], journal: list[Mapping[str, Any]], *, block_s: float = 86_400.0, reps: int = 1000, seed: int = 0,
                   hedge_price_basis: str = "simulated fill price at hedge arrival", links: dict | None = None) -> dict[str, Any]:
    """Linked pair economics, one row per maker fill: the Bybit-style maker fill against the hedge fills of the intent opened for it, from the
    ledger FILL rows (`ts_ns`, `order_id`, `venue`, `side`, `fill_quantity`, `fill_price`, `fee_delta`, else `fee`) and the intent journal (`intent` rows with role, parent_id,
    qty, created_ts, reason; `child` rows with order_id, ts). Nothing here changes a run: it reads what the run wrote.
    A maker fill with no hedge intent, or whose hedge did not fill, is a row with hedged_qty 0; one hedged only in part has fully_hedged False and no net."""
    intents = {r["intent_id"]: r for r in journal if r.get("event") == "intent"}
    children: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for r in journal:
        if r.get("event") == "child":
            children[r["intent_id"]].append((r["order_id"], float(r["ts"])))
    fills_by_order: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for f in fills:
        fills_by_order[f["order_id"]].append(f)
    hedges_of: dict[str, list[dict]] = defaultdict(list)
    for iid, it in intents.items():
        if it.get("role") == "hedge":
            hedges_of[it["parent_id"]].append(it)
    rows: list[dict[str, Any]] = []
    for iid, it in intents.items():
        if it.get("role") != "primary" or it.get("reason") not in ("maker leg", "taker leg"):     # SOR open item 8 (owner 5 Dec): a taker primary (the D4 IOC slice) pairs with its hedge too
            continue
        taker_primary = it.get("reason") == "taker leg"
        used: set[str] = set()
        maker_fills = sorted((f for oid, _ in children.get(iid, ()) for f in fills_by_order.get(oid, ())), key=lambda f: int(f["ts_ns"]))
        for mf in maker_fills:
            ts = int(mf["ts_ns"]) / 1e9
            qty, price, fee = float(mf["fill_quantity"]), float(mf["fill_price"]), float(_fill_fee(mf))
            hedge = next((h for h in sorted(hedges_of.get(iid, ()), key=lambda h: h["created_ts"])
                          if h["intent_id"] not in used and abs(float(h["created_ts"]) - ts) < 1e-4), None)
            if links is not None and hedge is None and any(h["intent_id"] not in used and float(h["created_ts"]) - ts >= 1e-4 for h in hedges_of.get(iid, ())):
                links["late_hedge_intents"] = links.get("late_hedge_intents", 0) + 1     # equity curve task (3 Dec): a hedge intent created after the 1e-4 s link window: this fill drops out of the pair net
            link_hf: list = []
            row: dict[str, Any] = {"signal_id": it.get("signal_id"), "maker_intent_id": iid, "maker_venue": mf["venue"], "maker_side": str(mf["side"]).lower(), "maker_fill_ts": ts,
                                   "qty": qty, "maker_price": price, "maker_fee": fee, "hedge_intent_id": None, "hedge_venue": None, "hedged_qty": 0.0,
                                   "fully_hedged": False, "hedge_avg_price": None, "hedge_cap": None, "hedge_children": 0, "hedge_send_delay_s": None,
                                   "first_hedge_fill_delay_s": None, "unhedged_interval_s": None, "pair_gross_bps": None, "pair_net_bps": None, "hedge_price_basis": hedge_price_basis}
            if taker_primary:
                row["primary_liquidity"] = "taker"                                 # only on taker rows (a maker-only run's rows are unchanged); the maker_* fields then describe the taker primary fill
            if hedge is not None:
                used.add(hedge["intent_id"])
                hid = hedge["intent_id"]
                kids = children.get(hid, [])
                hf = sorted((f for oid, _ in kids for f in fills_by_order.get(oid, ())), key=lambda f: int(f["ts_ns"]))
                link_hf = hf
                hq = sum(float(f["fill_quantity"]) for f in hf)
                row.update({"hedge_intent_id": hid, "hedge_venue": hedge["venues"][0] if hedge.get("venues") else None, "hedge_cap": hedge.get("worst_price"),
                            "hedge_children": len(kids), "hedged_qty": hq, "hedge_send_delay_s": (min(t for _, t in kids) - ts) if kids else None})
                if hf and hq > 0:
                    avg = sum(float(f["fill_quantity"]) * float(f["fill_price"]) for f in hf) / hq
                    hfee = sum(float(_fill_fee(f)) for f in hf)
                    row.update({"hedge_avg_price": avg, "first_hedge_fill_delay_s": int(hf[0]["ts_ns"]) / 1e9 - ts,
                                "fully_hedged": hq >= qty - 1e-9,
                                # a maker BUY is hedged by a SELL: the gain is hedge - maker; a maker SELL: maker - hedge
                                "pair_gross_bps": (avg - price) / price * BPS_F * (1.0 if row["maker_side"] == "buy" else -1.0)})
                    if row["fully_hedged"]:
                        row["unhedged_interval_s"] = int(hf[-1]["ts_ns"]) / 1e9 - ts
                        row["pair_net_bps"] = row["pair_gross_bps"] - (fee + hfee) / (price * qty) * BPS_F
            rows.append(row)
            if links is not None:                                                  # the fills of each row, for the pair-to-equity bridge (the rows themselves are unchanged)
                links.setdefault("rows", []).append(([mf.get("fill_id")], [f.get("fill_id") for f in link_hf]))
    if links is not None:
        links.setdefault("rows", [])
        links.setdefault("late_hedge_intents", 0)
    blocks = [int(r["maker_fill_ts"] // block_s) for r in rows]
    def col(name, only_full=False):
        idx = [i for i, r in enumerate(rows) if r[name] is not None and (r["fully_hedged"] or not only_full)]
        return [rows[i][name] for i in idx], [blocks[i] for i in idx]
    stats = {}
    for name, full in (("pair_gross_bps", False), ("pair_net_bps", True), ("unhedged_interval_s", True), ("hedge_send_delay_s", False), ("first_hedge_fill_delay_s", False)):
        v, b = col(name, full)
        stats[name] = distribution_stats(v, b, reps=reps, seed=seed)
    # Owner 2 Dec ("add the USDT total to the pair economics summary"): a bps figure never stands without its notional. gross: each row's gross bps x its HEDGED notional (hedged qty x maker price);
    # net: fully hedged rows only (qty x maker price), gross minus both legs' fees. Totals over the rows; funding and unwinds are not in the pair.
    g = [(r["pair_gross_bps"], r["hedged_qty"] * r["maker_price"]) for r in rows if r["pair_gross_bps"] is not None]
    n = [(r["pair_net_bps"], r["qty"] * r["maker_price"]) for r in rows if r["pair_net_bps"] is not None and r["fully_hedged"]]
    stats["pair_usdt"] = {"gross_usdt_total": sum(b * x / BPS_F for b, x in g), "gross_notional_usdt": sum(x for _, x in g), "rows_gross": len(g),
                          "net_usdt_total": sum(b * x / BPS_F for b, x in n), "net_notional_usdt": sum(x for _, x in n), "rows_net": len(n),
                          "label": "USDT = each row's bps x its notional / 10,000 (gross: hedged qty x maker price; net: fully hedged rows, qty x maker price, after both legs' fees); "
                                   "the bps statistics above are per unit, these are totals; funding and unwinds are not in the pair"}
    n_hedge_intent = sum(1 for r in rows if r["hedge_intent_id"] is not None)
    excluded = {"no_hedge_intent": len(rows) - n_hedge_intent, "hedge_intent_but_no_fill": sum(1 for r in rows if r["hedge_intent_id"] and not r["hedged_qty"]),
                "partly_hedged": sum(1 for r in rows if r["hedged_qty"] and not r["fully_hedged"])}
    kept = sum(1 for r in rows if r["fully_hedged"])
    n_taker = sum(1 for r in rows if r.get("primary_liquidity") == "taker")
    meta = metadata_block(denominator="maker fills (one row per maker fill; bps over the maker fill price); net and interval only for fully hedged fills"
                          + (f"; {n_taker} rows are TAKER primary fills (primary_liquidity taker: the SOR parent's IOC slice), their maker_* fields describe the taker fill" if n_taker else ""),
                          total=len(rows), kept=kept,
                          excluded=excluded, splits={"block_s": block_s, "blocks": len(set(blocks)), "days": sorted({time_day(r["maker_fill_ts"]) for r in rows})},
                          dependence="rows of one block (a day by default) are resampled together in the bootstrap interval; no fill is treated as independent of its day",
                          notes=hedge_price_basis + "; the pair leaves out funding and the cost of an unwind")
    return {"rows": rows, "summary": stats, "metadata": meta}


BPS_F = 10_000.0


# Build instructions of 7 Dec, Step 5e and 5f: the hedge-cost prediction beside the realised cost. The predicted walk is in bps of the hedge venue's far touch, the predicted arrival cost in bps of the
# price at the decision; the realised terms are in bps of the maker fill price (the two prices differ by the edge, a few bps, so the units differ by a few parts in ten thousand). Positive = cost.
PREDICTED_TERMS = ("predicted_static_walk_bps", "predicted_arrival_p50_bps", "predicted_arrival_p75_bps", "predicted_arrival_p95_bps")


def predicted_columns(estimate: Mapping[str, Any] | None) -> dict[str, Any]:
    """The predicted columns of one hedge-cost estimate block ({static_walk_bps, arrival_bps: {p50, p75, p95} | {"missing": why}, confidence}; one venue). A field with no number is None, never 0.
    Read by shortfall_split, the cost chains and hedge_completion_markouts, so the three write the same columns. Pure."""
    est = estimate or {}
    number = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None      # noqa: E731
    arrival = est.get("arrival_bps") if isinstance(est.get("arrival_bps"), Mapping) else {}
    return {"predicted_static_walk_bps": number(est.get("static_walk_bps")), **{f"predicted_arrival_{q}_bps": number(arrival.get(q)) for q in ("p50", "p75", "p95")},
            "predicted_confidence": est.get("confidence") if isinstance(est.get("confidence"), str) else None}


def prediction_calibration(samples: Iterable[Mapping[str, Any]], *, quantiles: tuple[str, ...] = ("p50", "p75", "p95"), min_samples: int = 456, band: tuple[float, float] = (0.93, 0.97),
                           acceptance_quantile: str = "p95") -> dict[str, Any]:
    """Predicted quantiles against realised cost, by venue, size band and regime, with counts (the calibration block of lifecycle_report). A sample is {venue, size_max_base, regime: {dimension:
    bucket}, predicted: {p50, p75, p95} | None, realised_bps, confidence}. Per cell (the regime "all" and one cell per "<dimension>:<bucket>"): samples (those with a prediction and a realised
    value), without_prediction, coverage per quantile (the share of realised values at or below the predicted quantile), mean_error_bps (realised minus the p50), the confidence counts, and the
    acceptance the plan states: the `acceptance_quantile` coverage inside `band` on at least `min_samples` samples: pass, fail, or insufficient (too few samples to say). Nothing is adjusted. Pure."""
    cells: dict[tuple, list] = {}
    total = bare = 0
    for smp in samples:
        total += 1
        for regime in ("all", *(f"{d}:{b}" for d, b in sorted((smp.get("regime") or {}).items()))):
            cells.setdefault((str(smp.get("venue")), smp.get("size_max_base"), regime), []).append(smp)
    out = []
    for (venue, size, regime), rows in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1] is None, kv[0][1] or 0.0, kv[0][2] != "all", kv[0][2])):
        have = [r for r in rows if isinstance(r.get("predicted"), Mapping) and r.get("realised_bps") is not None and all(isinstance(r["predicted"].get(q), (int, float)) for q in quantiles)]
        n = len(have)
        if regime == "all":
            bare += len(rows) - n
        coverage = {q: sum(1 for r in have if float(r["realised_bps"]) <= float(r["predicted"][q])) / n for q in quantiles} if n else None
        confidence: dict[str, int] = {}
        for r in rows:
            confidence[str(r.get("confidence"))] = confidence.get(str(r.get("confidence")), 0) + 1
        out.append({"venue": venue, "size_max_base": size, "regime": regime, "samples": n, "without_prediction": len(rows) - n, "coverage": coverage,
                    "mean_error_bps": (sum(float(r["realised_bps"]) - float(r["predicted"][quantiles[0]]) for r in have) / n) if n else None, "confidence": dict(sorted(confidence.items())),
                    "acceptance": "insufficient" if n < min_samples else ("pass" if band[0] <= coverage[acceptance_quantile] <= band[1] else "fail")})
    return {"label": "EXPLORATORY: predicted hedge-cost quantiles against the realised cost (SIMULATED fills); coverage = the share of realised values at or below the predicted quantile",
            "quantiles": list(quantiles), "acceptance_rule": f"{acceptance_quantile} coverage between {band[0]:.0%} and {band[1]:.0%} on at least {min_samples} samples per cell (the plan's rule)",
            "samples": total, "without_prediction": bare, "cells": out}


def prediction_drift(samples: Iterable[Mapping[str, Any]], *, period_s: float = 3_600.0, quantile: str = "p95", band: tuple[float, float] = (0.93, 0.97), min_samples: int = 30) -> dict[str, Any]:
    """8 Dec gaps, batch 5 (the Implementation Plan's model_monitor): the hedge-cost prediction over time, per venue and period of `period_s` (by the sample's ts): samples, the `quantile`
    coverage (the share of realised values at or below it), the mean error against p50, and a flag per period: low / high when the coverage is outside `band`, thin below `min_samples`.
    DRIFT is named when two periods in a row are outside the band on enough samples. Same samples as prediction_calibration. Nothing is adjusted. Pure."""
    by: dict[tuple, list] = {}
    for smp in samples:
        p = smp.get("predicted")
        if smp.get("ts") is None or smp.get("realised_bps") is None or not isinstance(p, Mapping) or not isinstance(p.get(quantile), (int, float)) or not isinstance(p.get("p50"), (int, float)):
            continue
        by.setdefault((str(smp.get("venue")), int(float(smp["ts"]) // period_s)), []).append(smp)
    out: dict[str, list] = {}
    for (venue, k), rows in sorted(by.items()):
        n = len(rows)
        cov = sum(1 for r in rows if float(r["realised_bps"]) <= float(r["predicted"][quantile])) / n
        out.setdefault(venue, []).append({"period_start_ts": k * period_s, "samples": n, "coverage": cov,
                                          "mean_error_bps": sum(float(r["realised_bps"]) - float(r["predicted"]["p50"]) for r in rows) / n,
                                          "flag": "thin" if n < min_samples else ("low" if cov < band[0] else "high" if cov > band[1] else "ok")})
    drift = {v: any(a["flag"] in ("low", "high") and b["flag"] in ("low", "high") and b["period_start_ts"] - a["period_start_ts"] == period_s for a, b in zip(rows, rows[1:]))
             for v, rows in out.items()}
    return {"label": f"EXPLORATORY: {quantile} coverage of the hedge-cost prediction per {period_s:g} s period (SIMULATED fills); DRIFT = two periods in a row outside {band[0]:.0%} to {band[1]:.0%}",
            "periods": out, "drift": drift}


def shortfall_split(rows: Iterable[Mapping[str, Any]], signal_of: Mapping[str, Mapping[str, Any]], touch_at: Callable[[str, float, str], float | None],
                    assumed_fee_bps: float, *, block_s: float = 3_600.0, reps: int = 1000, seed: int = 0, chains: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Implementation-shortfall split (Perold) of each fully hedged arb fill: believed net edge minus realised net, in basis points of the maker fill price. Pure: it reads pair_economics rows, the signal each
    maker intent was quoted from (`signal_of`: maker_intent_id -> {buy_price, sell_price, net_edge_bps, ...}) and a touch lookup, and changes nothing. Never called by a run (off by default).
    For a maker BUY hedged by a SELL (sgn +1; the mirror for a maker SELL, sgn -1), with H the hedge venue's touch on the side the hedge hits, P the maker fill price, avg the hedge's average fill:
      delay_drift          sgn * (H(quote)  - H(maker fill))     / P   the hedge venue's price moved while the quote rested (H(quote) is the signal's own hedge price)
      hedge_latency_drift  sgn * (H(maker fill) - H(hedge arrival)) / P   it moved while the hedge was in flight
      execution_walk       sgn * (H(hedge arrival) - avg)        / P   the hedge walked the book (named hedge_impact until 3 Dec, owner: renamed)
      fee_diff             actual fees - assumed fees (actual = gross - net of the pair row)
    These telescope: delay + latency + impact = sgn * (H(quote) - avg) / P. The rest of believed - realised is named, not hidden:
      quote_price_term     the signal priced the gross edge at the QUOTE price, the fill is at P (a tick-rounded or improved fill)
      believed_allowances  what the believed net edge already deducted beyond fees (safety buffer, expected adverse move); it makes the shortfall SMALLER, so it enters with a minus sign
    shortfall = delay + latency + impact + fee_diff + quote_price_term - believed_allowances; `residual` is what is left (about 1e-9: it only checks the arithmetic). The opportunity part (unfilled quotes) is not per fill:
    see `opportunity_cost`. Rows that are not fully hedged, have no signal, or whose touch is unknown are counted in `excluded` and left out.
    Phase 4 P3 (owner 3 Dec), only with `chains` (maker_intent_id -> the run's own records, see _cost_chain): ONE CHAIN PER HEDGE CHILD, then the pair QUANTITY WEIGHTED (`chains`, `chain_pairs`).
    M0, H0 = the signal's maker and hedge prices; H1 (maker fill), H2 (hedge intent created), H3 (the child's arrival) = the VWAP of the hedge venue's book for the child's size, the touch beside;
    He = the child's average fill. Terms (bps of P): delay = H0 -> H1 (= size basis H0 -> H0 recomputed at the child's size, + market), notification_processing_drift H1 -> H2,
    routing_drift H2 -> H3, execution_walk H3 -> He, fee_diff (the child's own and its share of the maker fee), quote_price_term = amend (placed limit -> filled limit) + rest (tick rounding,
    price improvement, the M0 / P basis), believed_allowances_ex_funding (the allowances less the expected funding), funding = actual (the pair's settlements, its share by quantity) minus expected
    (the signal's estimate). Anything not observed is ESTIMATED and said so in `basis`; the sum is exact (residual about 1e-9). Also the maker fill's venue time and message time."""
    out, excluded = [], Counter()
    for r in rows:
        if not r.get("fully_hedged") or r.get("pair_net_bps") is None or r.get("hedge_avg_price") is None:
            excluded["not_fully_hedged"] += 1
            continue
        sig = signal_of.get(r["maker_intent_id"])
        if sig is None:
            excluded["no_signal"] += 1
            continue
        buy = r["maker_side"] == "buy"
        sgn, hedge_side = (1.0, "bid") if buy else (-1.0, "ask")
        price, avg = float(r["maker_price"]), float(r["hedge_avg_price"])
        quote_px, h_q = (float(sig["buy_price"]), float(sig["sell_price"])) if buy else (float(sig["sell_price"]), float(sig["buy_price"]))
        t_fill = float(r["maker_fill_ts"])
        t_arr = t_fill + float(r["first_hedge_fill_delay_s"])
        h_fill, h_arr = touch_at(r["hedge_venue"], t_fill, hedge_side), touch_at(r["hedge_venue"], t_arr, hedge_side)
        if not h_fill or not h_arr:
            excluded["touch_unknown"] += 1
            continue
        k = BPS_F / price
        delay, latency, impact = sgn * (h_q - h_fill) * k, sgn * (h_fill - h_arr) * k, sgn * (h_arr - avg) * k
        actual_fee = float(r["pair_gross_bps"]) - float(r["pair_net_bps"])
        fee_diff = actual_fee - assumed_fee_bps
        believed, realised = float(sig["net_edge_bps"]), float(r["pair_net_bps"])
        gross_sig = sgn * (h_q - quote_px) / quote_px * BPS_F
        gross_at_fill = sgn * (h_q - price) * k
        quote_price_term = gross_sig - gross_at_fill
        allowances = gross_sig - believed - assumed_fee_bps
        shortfall = believed - realised
        residual = shortfall - (delay + latency + impact + fee_diff + quote_price_term - allowances)
        out.append({"maker_intent_id": r["maker_intent_id"], "maker_fill_ts": t_fill, "qty": r["qty"], "maker_side": r["maker_side"], "believed_net_bps": believed, "realised_net_bps": realised,
                    "shortfall_bps": shortfall, "delay_drift_bps": delay, "hedge_latency_drift_bps": latency, "execution_walk_bps": impact, "fee_diff_bps": fee_diff,
                    "quote_price_term_bps": quote_price_term, "believed_allowances_bps": allowances, "residual_bps": residual,
                    **(predicted_columns(sig["estimate"]["hedge_cost"]) if (sig.get("estimate") or {}).get("hedge_cost") is not None else {})})      # Step 5f: beside the realised terms
    parts = ("believed_net_bps", "realised_net_bps", "shortfall_bps", "delay_drift_bps", "hedge_latency_drift_bps", "execution_walk_bps", "fee_diff_bps", "quote_price_term_bps", "believed_allowances_bps", "residual_bps")
    blocks = [int(r["maker_fill_ts"] // block_s) for r in out]
    summary = {p: distribution_stats([r[p] for r in out], blocks, reps=reps, seed=seed) for p in parts}
    result = {"rows": out, "summary": summary, "excluded": dict(excluded), "max_abs_residual_bps": max((abs(r["residual_bps"]) for r in out), default=0.0)}
    if chains is not None:
        result.update(_cost_chains(rows, signal_of, touch_at, assumed_fee_bps, chains))
    return result


def _vwap_levels(levels, qty: float) -> tuple[float | None, float | None]:
    """(VWAP for `qty` walking `levels` best first, the touch); VWAP None when the levels cannot fill qty, both None with no levels."""
    if not levels:
        return None, None
    left, notional = qty, 0.0
    for px, q in levels:
        take = min(left, float(q))
        notional += take * float(px)
        left -= take
        if left <= 1e-12:
            return notional / qty, float(levels[0][0])
    return None, float(levels[0][0])


def partial_hedge_terms(row: Mapping[str, Any], hedge_fills: Iterable[Mapping[str, Any]], mark_levels, *, mark_venue: str | None, mark_ts: float | None,
                        mark_basis: str) -> dict[str, Any]:
    """User 7 Dec (review section 3: "partial or failed hedges get separate realised, outstanding and marked-residual terms"): one pair_economics row that is NOT fully hedged, in USDT and in
    bps of the maker notional (P x qty), positive = money made. Pure; reads the row, its hedge fills and the hedge venue's levels on the side a hedge would hit.
      realised         the hedged part, from observed fills: sgn x (hedge average - P) x hedged qty - the maker fee's share (hedged / qty) - the hedge fills' fees. 0 when nothing was hedged
      outstanding_qty  qty - hedged qty
      marked_residual  the outstanding quantity valued at `mark_levels` (the hedge venue's view book when the hedge stopped), before the hedge fee: sgn x (mark - P) x outstanding - the maker
                       fee's share. mark = the walk of the levels for the outstanding size (OBSERVED), else the touch (ESTIMATED: the book could not fill it), else None (UNKNOWN, never 0)
    These are not P&L lines: the pair ledger and the equity bridge still carry these fills as `not_in_a_pair` / `maker_fills_without_a_full_hedge`, and an unwind of the residual is its own line there.
    The marked residual says what hedging the rest at that moment would have given."""
    s = 1.0 if row["maker_side"] == "buy" else -1.0
    P, qty = float(row["maker_price"]), float(row["qty"])
    hq = min(float(row.get("hedged_qty") or 0.0), qty)
    mfee = float(row.get("maker_fee") or 0.0)
    hfee = sum(float(_fill_fee(f)) for f in hedge_fills)
    realised = (s * (float(row["hedge_avg_price"]) - P) * hq - mfee * hq / qty - hfee) if hq > 0 and row.get("hedge_avg_price") is not None else 0.0
    out_q = qty - hq
    vwap, touch = _vwap_levels(mark_levels, out_q) if out_q > 1e-12 else (None, None)
    mark, basis = (vwap, "OBSERVED (walk of the hedge venue's view book for the outstanding size)") if vwap is not None else \
        (touch, "ESTIMATED (the book could not fill the outstanding size: the touch)") if touch is not None else \
        (None, "UNKNOWN (no hedge-side book recorded)" if out_q > 1e-12 else "nothing outstanding")
    marked = (s * (mark - P) * out_q - mfee * out_q / qty) if mark is not None else None
    bps = lambda usdt: None if usdt is None else usdt / (P * qty) * BPS_F            # noqa: E731
    return {"maker_intent_id": row.get("maker_intent_id"), "maker_venue": row.get("maker_venue"), "hedge_venue": row.get("hedge_venue"), "maker_side": row["maker_side"],
            "maker_fill_ts": row.get("maker_fill_ts"), "qty": qty, "maker_price": P, "hedged_qty": hq, "outstanding_qty": out_q,
            "case": "no_hedge_fill" if hq <= 0 else "partly_hedged", "hedge_children": row.get("hedge_children", 0),
            "realised_usdt": realised, "realised_bps": bps(realised), "hedge_fees_usdt": hfee, "maker_fee_usdt": mfee,
            "mark_venue": mark_venue, "mark_ts": mark_ts, "mark_price": mark, "mark_basis": basis, "mark_book": mark_basis,
            "marked_residual_usdt": marked, "marked_residual_bps": bps(marked),
            "realised_plus_marked_usdt": None if marked is None else realised + marked, "realised_plus_marked_bps": None if marked is None else bps(realised + marked)}


CHAIN_TERMS = ("delay_size_basis_bps", "delay_market_bps", "notification_processing_drift_bps", "routing_drift_bps", "execution_walk_bps", "fee_diff_bps", "quote_price_amend_bps",
               "quote_price_rest_bps", "funding_bps")
# User 7 Dec (status item 10): the parts of quote_price_rest_bps. They sum to it exactly (the last is the remainder), so CHAIN_TERMS, the shortfall and residual_bps are unchanged.
QUOTE_PRICE_REST_PARTS = ("quote_price_basis_bps", "quote_price_placement_bps", "quote_price_improvement_bps", "quote_price_unattributed_bps")
# User 7 Dec ("Yes, add them"): three execution benchmarks beside the chain, as CoinRoutes' public benchmark list defines them (cost calculator, interval VWAP, pre-order VWAP). Comparisons, not
# parts of the shortfall: CHAIN_TERMS, every existing value and residual_bps are unchanged. Emitted only for a chain that carries `benchmarks` inputs (the replay's, see session_replay._cost_chain).
BENCHMARK_TERMS = ("vs_cost_calculator_bps", "cost_calculator_routing_gain_bps", "maker_vs_interval_vwap_bps", "hedge_vs_interval_vwap_bps", "maker_vs_pre_vwap_bps", "hedge_vs_pre_vwap_bps",
                   "hedge_vs_far_touch_bps", "hedge_vs_consolidated_mid_bps")      # Step 3a (8 Dec): far touch and consolidated mid


def window_vwap(ts, cum_qty, cum_notional, t0: float, t1: float) -> dict[str, Any]:
    """The public prints in (t0, t1] of a running tape (`ts` ascending; `cum_qty` and `cum_notional` the running totals after each print): {"vwap", "qty", "prints"}. vwap is None when the
    window holds no print (never 0). Pure."""
    i, j = bisect.bisect_right(ts, t0), bisect.bisect_right(ts, t1)
    if j <= i:
        return {"vwap": None, "qty": 0.0, "prints": 0}
    q = cum_qty[j - 1] - (cum_qty[i - 1] if i else 0.0)
    n = cum_notional[j - 1] - (cum_notional[i - 1] if i else 0.0)
    return {"vwap": (n / q) if q > 0 else None, "qty": q, "prints": j - i}


def _chain_benchmarks(bench: Mapping[str, Any], *, sgn: float, k: float, P: float, he: float, q: float, hedge_fee: float, hedge_venue: str | None) -> dict[str, Any]:
    """User 7 Dec: the BENCHMARK_TERMS of one hedge child (bps of P, positive = cost) and their detail under "benchmarks". Pure. `bench`:
      cost_calculator  {"basis", "ts", "venues": {venue: {"taker_bps", "levels"}}, "touch": {venue: [best bid, best ask]} (Step 3a, 8 Dec; absent = no consolidated mid)}: the hedge-side levels of every venue but the maker venue when the hedge was sent; walked for the child's
                       size by ems.venue_selector.split_taker (the next unit from the venue where it is cheapest after its taker fee), against the child's average fill after its own fee
      vwap             {"window", "pre_window", "maker": {"venue", "interval", "pre"}, "hedge": {...}} with window_vwap results: prices before fees
    A term with nothing observed is None, never 0."""
    from .ems.venue_selector import TakerVenue, split_taker
    out: dict[str, Any] = {t: None for t in BENCHMARK_TERMS}
    cc = bench.get("cost_calculator") or {}
    venues = [TakerVenue(v, True, float(d["taker_bps"]), tuple((float(p), float(x)) for p, x in d["levels"])) for v, d in sorted((cc.get("venues") or {}).items()) if d.get("levels")]
    he_net = he - sgn * hedge_fee / q                                                    # a hedge sell (maker buy) keeps the price less the fee; a hedge buy pays the price plus the fee
    detail_cc: dict[str, Any] = {"basis": cc.get("basis"), "ts": cc.get("ts"), "venues": [v.venue for v in venues], "hedge_price_after_fee": he_net}
    if venues:
        res = split_taker("sell" if sgn > 0 else "buy", q, venues)
        full = res.unfilled <= 1e-12
        alone_px, alone_q = res.alternatives.get(hedge_venue, (None, 0.0))
        alone = alone_px if (alone_px is not None and alone_q >= q - 1e-12) else None
        detail_cc.update(allocation=res.allocation, unfilled=res.unfilled, price_after_fee=res.average_effective_price if full else None, routed_venue_alone_after_fee=alone)
        if full:
            out["vs_cost_calculator_bps"] = sgn * (res.average_effective_price - he_net) * k
            if alone is not None:
                out["cost_calculator_routing_gain_bps"] = sgn * (res.average_effective_price - alone) * k
        else:
            detail_cc["basis"] = f"NOT OBSERVED (the recorded levels could not fill the size); {cc.get('basis')}"
    else:
        detail_cc["basis"] = "NOT OBSERVED (no book recorded when the hedge was sent)"
    if venues:                                                                           # Step 3a (8 Dec): the far touch, the best hedge-side price over the same venues, before fee
        far = (max if sgn > 0 else min)(v.levels[0][0] for v in venues)
        detail_cc["far_touch"] = far
        out["hedge_vs_far_touch_bps"] = sgn * (far - he) * k
    touch = cc.get("touch") or {}                                                        # Step 3a (8 Dec): {venue: [best bid, best ask]} of every two-sided book in the same snapshot
    bids, asks = [float(b) for b, a in touch.values()], [float(a) for b, a in touch.values()]
    if bids and asks:
        mid = (max(bids) + min(asks)) / 2.0
        detail_cc["consolidated_mid"] = {"mid": mid, "venues": sorted(touch)}
        out["hedge_vs_consolidated_mid_bps"] = sgn * (mid - he) * k
    vw = bench.get("vwap") or {}
    for leg, mine, s in (("maker", P, 1.0), ("hedge", he, -1.0)):                         # maker: sgn x (P - VWAP); hedge: sgn x (VWAP - He)
        for name in ("interval", "pre"):
            v = ((vw.get(leg) or {}).get(name) or {}).get("vwap")
            if v is not None:
                out[f"{leg}_vs_{name}_vwap_bps"] = sgn * s * (mine - float(v)) * k
    return {**out, "benchmarks": {"cost_calculator": detail_cc, "vwap": dict(vw)}}


def _cost_chains(rows, signal_of, touch_at, assumed_fee_bps: float, chains: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Phase 4 P3: the per-hedge-child chain of shortfall_split (see its docstring). Pure."""
    out, pairs, excluded = [], [], Counter()
    for r in rows:
        ch = chains.get(r.get("maker_intent_id"))
        sig = signal_of.get(r.get("maker_intent_id"))
        if not r.get("fully_hedged") or r.get("pair_net_bps") is None or ch is None or sig is None or not ch.get("children"):
            excluded["no_chain"] += 1
            continue
        buy = r["maker_side"] == "buy"
        sgn, hedge_side = (1.0, "bid") if buy else (-1.0, "ask")
        P, qty = float(r["maker_price"]), float(r["qty"])
        k = BPS_F / P
        m0, h0 = (float(sig["buy_price"]), float(sig["sell_price"])) if buy else (float(sig["sell_price"]), float(sig["buy_price"]))
        believed = float(sig["net_edge_bps"])
        gross_sig = sgn * (h0 - m0) / m0 * BPS_F
        allowances = gross_sig - believed - assumed_fee_bps
        est = sig.get("estimate") or {}
        exp_f = (est.get("terms") or {}).get("funding_holding_bps", est.get("funding_holding_bps"))       # the estimate keeps it under "terms" (W7 7.D)
        exp_basis = "OBSERVED (the signal's estimate)" if exp_f is not None else "ESTIMATED (0: no estimate on the signal)"
        exp_f = float(exp_f) if exp_f is not None else 0.0
        act_cash = ch.get("funding_actual_usdt")
        act_basis = "OBSERVED" if act_cash is not None else "ESTIMATED (0: not observed)"
        placed, filled_lim = ch.get("placed_limit"), ch.get("filled_limit")
        amend_basis = "OBSERVED" if (placed is not None and filled_lim is not None) else "ESTIMATED (0: limits not recorded)"
        amend = sgn * (float(filled_lim) - float(placed)) * k if amend_basis == "OBSERVED" else 0.0
        gross_p = sgn * (h0 - P) * k
        qp = gross_sig - gross_p
        # qp = [sgn (H0 - M0)(1/M0 - 1/P) 1e4] + sgn (placed - M0) k + sgn (filled limit - placed) k + sgn (P - filled limit) k: reference basis, placement, amend, price improvement.
        qp_basis = sgn * (h0 - m0) * (1.0 / m0 - 1.0 / P) * BPS_F
        split_observed = amend_basis == "OBSERVED"
        qp_place = sgn * (float(placed) - m0) * k if split_observed else 0.0
        qp_improve = sgn * (P - float(filled_lim)) * k if split_observed else 0.0
        qp_unattributed = (qp - amend) - qp_basis - qp_place - qp_improve                   # the remainder: about 0 with the limits, else placement + improvement together
        split_basis = "OBSERVED" if split_observed else "ESTIMATED (limits not recorded: placement and improvement are together in quote_price_unattributed_bps)"
        kids = ch["children"]
        tq = sum(float(c["qty"]) for c in kids)
        rows_here = []
        for c in kids:
            q = float(c["qty"])
            basis = {"funding_actual": act_basis, "funding_expected": exp_basis, "quote_price_amend": amend_basis, "quote_price_split": split_basis}
            def at(name, levels, ts):
                v, t = _vwap_levels(levels, q)
                if v is not None:
                    basis[name] = "OBSERVED (VWAP for the child's size)"
                    return v, t
                if t is not None:
                    basis[name] = "ESTIMATED (the book could not fill the size: the touch)"
                    return t, t
                lk = touch_at(r["hedge_venue"], ts, hedge_side) if ts is not None else None
                basis[name] = "ESTIMATED (no book recorded: the touch lookup)" if lk else "ESTIMATED (nothing recorded: the previous price)"
                return lk, lk
            h0f, h0t = at("h0_at_filled_size", ch.get("h0_levels"), None)
            h0f = h0 if h0f is None else h0f
            h1, h1t = at("h1", ch.get("h1_levels"), ch.get("h1_ts"))
            h1 = h0f if h1 is None else h1
            h2, h2t = at("h2", ch.get("h2_levels"), ch.get("h2_ts"))
            h2 = h1 if h2 is None else h2
            h3, h3t = at("h3", c.get("h3_levels"), c.get("h3_ts"))
            h3 = h2 if h3 is None else h3
            he = float(c["avg"])
            fee_cash = float(ch.get("maker_fee") or 0.0) * q / qty + float(c.get("fee") or 0.0)
            fee_bps = fee_cash / (P * q) * BPS_F
            act_f = (-float(act_cash) * q / tq) / (P * q) * BPS_F if act_cash is not None else 0.0
            realised = sgn * (he - P) * k - fee_bps - act_f
            row = {"maker_intent_id": r["maker_intent_id"], "order_id": c.get("order_id"), "qty": q, "maker_side": r["maker_side"], "maker_price": P, "m0": m0,
                   "placed_limit": placed, "filled_limit": filled_lim, "h0": h0, "h0_at_filled_size": h0f, "h0_touch": h0t, "h1_vwap": h1, "h1_touch": h1t, "h1_ts": ch.get("h1_ts"),
                   "h2_vwap": h2, "h2_touch": h2t, "h2_ts": ch.get("h2_ts"), "h3_vwap": h3, "h3_touch": h3t, "h3_ts": c.get("h3_ts"), "he": he,
                   "fill_venue_ts": ch.get("fill_venue_ts"), "fill_message_ts": ch.get("fill_message_ts"),
                   "fill_message_delay_s": (ch["fill_message_ts"] - ch["fill_venue_ts"]) if (ch.get("fill_message_ts") is not None and ch.get("fill_venue_ts") is not None) else None,
                   "believed_net_bps": believed, "realised_net_bps": realised, "shortfall_bps": believed - realised,
                   "delay_drift_bps": sgn * (h0 - h1) * k, "delay_size_basis_bps": sgn * (h0 - h0f) * k, "delay_market_bps": sgn * (h0f - h1) * k,
                   "notification_processing_drift_bps": sgn * (h1 - h2) * k, "routing_drift_bps": sgn * (h2 - h3) * k, "execution_walk_bps": sgn * (h3 - he) * k,
                   "fee_diff_bps": fee_bps - assumed_fee_bps, "quote_price_term_bps": qp, "quote_price_amend_bps": amend, "quote_price_rest_bps": qp - amend,
                   "quote_price_basis_bps": qp_basis, "quote_price_placement_bps": qp_place, "quote_price_improvement_bps": qp_improve, "quote_price_unattributed_bps": qp_unattributed,
                   "believed_allowances_ex_funding_bps": allowances - exp_f, "funding_actual_bps": act_f, "funding_expected_bps": exp_f, "funding_bps": act_f - exp_f, "basis": basis}
            row["residual_bps"] = row["shortfall_bps"] - (sum(row[t] for t in CHAIN_TERMS) - row["believed_allowances_ex_funding_bps"])
            if ch.get("benchmarks") is not None:                                         # user 7 Dec: beside the chain, never in its sum
                row.update(_chain_benchmarks(ch["benchmarks"], sgn=sgn, k=k, P=P, he=he, q=q, hedge_fee=float(c.get("fee") or 0.0), hedge_venue=r.get("hedge_venue")))
            if c.get("predicted") is not None:                                           # Step 5f: this child's estimate at the hedge decision, beside execution_walk and routing_drift
                row.update(predicted_columns(c["predicted"]))
            rows_here.append(row)
        out.extend(rows_here)
        pair = {"maker_intent_id": r["maker_intent_id"], "qty": tq, "children": len(rows_here)}
        for t in (*CHAIN_TERMS, *QUOTE_PRICE_REST_PARTS, "believed_allowances_ex_funding_bps", "shortfall_bps", "realised_net_bps", "believed_net_bps", "residual_bps", "delay_drift_bps", "quote_price_term_bps"):
            pair[t] = sum(x[t] * x["qty"] for x in rows_here) / tq
        if ch.get("benchmarks") is not None:                                             # a pair's benchmark is its children's, quantity weighted, only when every child has one
            for t in BENCHMARK_TERMS:
                pair[t] = (sum(x[t] * x["qty"] for x in rows_here) / tq) if all(x.get(t) is not None for x in rows_here) else None
        if any("predicted_confidence" in x for x in rows_here):                          # Step 5f: as the benchmarks, quantity weighted only when every child has a value
            for t in PREDICTED_TERMS:
                pair[t] = (sum(x[t] * x["qty"] for x in rows_here) / tq) if all(x.get(t) is not None for x in rows_here) else None
        pairs.append(pair)
    result = {"chains": out, "chain_pairs": pairs, "chain_excluded": dict(excluded), "chain_max_abs_residual_bps": max((abs(x["residual_bps"]) for x in out), default=0.0),
              "chain_label": "EXPLORATORY: one chain per hedge child (Phase 4 P3), bps of the maker fill price, positive = cost; H1-H3 = VWAP for the child's size on the hedge venue's view book"}
    with_bench = [x for x in out if "benchmarks" in x]
    if with_bench:                                                                       # user 7 Dec: how many children have each benchmark, and its quantity-weighted mean over those
        summary = {}
        for t in BENCHMARK_TERMS:
            have = [x for x in with_bench if x[t] is not None]
            hq = sum(x["qty"] for x in have)
            summary[t] = {"children": len(have), "of": len(with_bench), "qty": hq, "qty_weighted_mean_bps": (sum(x[t] * x["qty"] for x in have) / hq) if hq > 0 else None}
        result["chain_benchmarks"] = summary
    with_pred = [x for x in out if "predicted_confidence" in x]
    if with_pred:                                                                        # Step 5f: how many children have each predicted value, and its quantity-weighted mean over those
        summary = {}
        for t in PREDICTED_TERMS:
            have = [x for x in with_pred if x[t] is not None]
            hq = sum(x["qty"] for x in have)
            summary[t] = {"children": len(have), "of": len(with_pred), "qty": hq, "qty_weighted_mean_bps": (sum(x[t] * x["qty"] for x in have) / hq) if hq > 0 else None}
        result["chain_predicted"] = summary
    return result


def opportunity_cost(signals: Iterable[Mapping[str, Any]], filled_opportunity_ids: set[str], *, quotes: Iterable[Mapping[str, Any]] | None = None,
                     parent_of: Mapping[str, str] | None = None, no_quote_events: Mapping[str, list] | None = None, evaluation_rejects: Mapping[str, int] | None = None) -> dict[str, Any]:
    """The opportunity part of the shortfall: quotes (signals) that never produced a fill, with the edge they believed. Pure; `filled_opportunity_ids` are the opportunity ids that have at least one fill.
    believed_edge_quote_ccy = sum of net_edge_bps x qty x quote price / 10,000 over the unfilled signals (what the quotes believed they would earn, not a loss that was incurred).
    Phase 4 P5 (owner 3 Dec), only when `quotes` (quote_record rows) and `parent_of` (order id -> opportunity id) are given; the keys above are unchanged. `parents`: one row per signal with
      outcome            filled | partly_filled | the last quote's end state when nothing filled (cancelled, expired, rejected, timed_out_unknown, open_at_run_end) | no_quote (refused before any quote)
      quotes, cancels, expiries, rejects_by_reason, end_reasons   from its quotes (an amend's old order is a cancel with reason amend_replaced)
      no_quote_reason    the first ledger event that refused it before a quote (`no_quote_events`: opportunity id -> event types), else no_order_recorded
      fill_probability   filled / signal qty (OBSERVED in this run: descriptive, never a model, and from simulated fills in a replay)
      capital_occupied_usdt_s   sum over its quotes of quantity x limit price x time resting
    `parent_summary`: counts by outcome, the observed fill probability (share of parents filled; qty-weighted), rejects by reason, capital occupied, quotes with no parent, and the strategy's
    evaluation rejects (`evaluation_rejects`: evaluations that ended before any parent existed), reported beside, never added to the parents."""
    signals = list(signals)
    n = nf = 0
    bps, ccy = [], 0.0
    for s in signals:
        n += 1
        if s["opportunity_id"] in filled_opportunity_ids:
            continue
        nf += 1
        bps.append(float(s["net_edge_bps"]))
        ccy += float(s["net_edge_bps"]) * float(s["qty"]) * float(s["buy_price"]) / BPS_F
    out: dict[str, Any] = {"signals": n, "unfilled": nf, "unfilled_share": (nf / n) if n else None, "mean_believed_edge_bps_unfilled": (sum(bps) / len(bps)) if bps else None,
                           "believed_edge_quote_ccy_unfilled": ccy}
    if quotes is None or parent_of is None:
        return out
    by_parent: dict[str, list] = defaultdict(list)
    orphans = 0
    for q in quotes:
        pid = parent_of.get(q["order_id"])
        if pid is None:
            orphans += 1
        else:
            by_parent[pid].append(q)
    rows, outcomes, rejects = [], Counter(), Counter()
    filled_qty_all = qty_all = capital_all = 0.0
    for s in signals:
        oid, qs = s["opportunity_id"], by_parent.get(s["opportunity_id"], [])
        qty = float(s["qty"])
        filled = sum(float(q.get("filled_qty") or 0.0) for q in qs)
        rej = Counter(str(q.get("end_reason")) for q in qs if q["end_state"] == "rejected")
        no_quote_reason = None
        if filled >= qty - 1e-9 and qty > 0:
            outcome = "filled"
        elif filled > 0:
            outcome = "partly_filled"
        elif qs:
            live = [q for q in qs if q["end_state"] == "open_at_run_end"]
            outcome = (live or qs)[-1]["end_state"]
        else:
            outcome = "no_quote"
            no_quote_reason = ((no_quote_events or {}).get(oid) or ["no_order_recorded"])[0]
            rej[no_quote_reason] += 1
        capital = sum(float(q.get("quantity") or 0.0) * float(q.get("limit_price") or 0.0) * float(q.get("time_resting_s") or 0.0) for q in qs)
        row = {"opportunity_id": oid, "ts": s.get("ts"), "qty": qty, "net_edge_bps": s.get("net_edge_bps"), "outcome": outcome, "quotes": len(qs), "filled_qty": filled,
               "fill_probability": min(1.0, filled / qty) if qty > 0 else None,
               "cancels": sum(1 for q in qs if q["end_state"] == "cancelled" or (q["end_state"] == "partly_filled_then_ended" and q.get("end_reason") != "lifetime_expired")),
               "expiries": sum(1 for q in qs if q["end_state"] == "expired" or q.get("end_reason") == "lifetime_expired"),
               "rejects_by_reason": dict(sorted(rej.items())), "end_reasons": dict(sorted(Counter(str(q.get("end_reason")) for q in qs if q.get("end_reason")).items())),
               "no_quote_reason": no_quote_reason, "capital_occupied_usdt_s": capital,
               "believed_edge_quote_ccy_if_unfilled": None if oid in filled_opportunity_ids else float(s["net_edge_bps"]) * qty * float(s["buy_price"]) / BPS_F}
        rows.append(row)
        outcomes[outcome] += 1
        rejects.update(rej)
        filled_qty_all += min(filled, qty)
        qty_all += qty
        capital_all += capital
    out["parents"] = rows
    out["parent_summary"] = {"parents": len(rows), "by_outcome": dict(sorted(outcomes.items())), "fill_probability_parents": (outcomes["filled"] / len(rows)) if rows else None,
                             "fill_probability_qty_weighted": (filled_qty_all / qty_all) if qty_all > 0 else None,
                             "fill_probability_note": "observed share in this run (descriptive), never a model; in a replay the fills are the simulator's",
                             "rejects_by_reason": dict(sorted(rejects.items())), "capital_occupied_usdt_s": capital_all,
                             "capital_occupied_per_filled_base_usdt_s": (capital_all / filled_qty_all) if filled_qty_all > 0 else None, "quotes_without_a_parent": orphans,
                             "evaluation_rejects_no_parent": dict(sorted((k, v) for k, v in (evaluation_rejects or {}).items() if v))}
    return out


QUOTE_END_STATES = ("filled", "partly_filled_then_ended", "cancelled", "expired", "rejected", "timed_out_unknown", "open_at_run_end")


def quote_record(quotes: Iterable[Mapping[str, Any]], orders: Iterable[Mapping[str, Any]], after_rows: Iterable[Mapping[str, Any]], *, ends: Mapping[str, float], run_end_ts: float,
                 horizons_s: Iterable[float], after_excluded: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Phase 4 P1 (owner 3 Dec): one row per maker quote. Pure: reads the quote lifecycle rows (`SessionReplay._lifecycle_orders`: sent / ack / fills / amend times), the order rows (`session_records`: state,
    quantities, cancel reason, lifetime flag), the quote-end markout rows (a MarkoutTracker fed at each quote's end, tag `order_id`) and `ends` (order id -> the time its first terminal state was applied).
      end_state       filled | partly_filled_then_ended | cancelled | expired | rejected | timed_out_unknown (no venue answer in time; a later answer may revise it) | open_at_run_end
      end_reason      the cancel / reject reason when the run recorded one: quote_withdrawn:*, lifetime_expired, amend_replaced (the venue replaced it with the amend), a reject reason; "unattributed" for a cancel with none
      time_resting_s  end - acknowledgement (end - send when never acknowledged); a quote live at the end of the run ends at run_end_ts
      censored        True when the quote never filled: its time to fill is censored at its end (an unfilled quote is an observation, not a zero)
      mid_after_end   per horizon: the quote venue's mid at the end and at end + h (as of, before the event at the target), move_bps = s x (mid_h - mid_end) / mid_end x 1e4 with s = +1 for a bid, -1 for an ask:
                      positive = the mid moved in the quote's favour after it ended. {"missing": reason} when not resolved."""
    by_id = {o["order_id"]: o for o in orders}
    path: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in after_rows:
        path[r["order_id"]][f"{float(r['horizon_s']):g}s"] = {"mid_at_end": r["mid_at_fill"], "mid_at_h": r["mid_at_h"], "move_bps": r["adverse_bps"], "at_end": r["at_end"]}
    for x in after_excluded:
        path[x["order_id"]].setdefault(f"{float(x['horizon_s']):g}s", {"missing": x["reason"]})
    hs = [f"{float(h):g}s" for h in horizons_s]
    rows, states, reasons = [], Counter(), Counter()
    for q in quotes:
        oid = q["order_id"]
        o = by_id.get(oid, {})
        state = str(o.get("state") or "")
        qty, filled = float(o.get("quantity") or 0.0), float(o.get("filled_quantity") or 0.0)
        reason = o.get("cancel_reason")
        detail = reason
        if isinstance(reason, str) and reason.startswith("replaced by"):
            reason = "amend_replaced"                                         # the old order of a confirmed amend: one class; the replacement's id stays in end_reason_detail
        if state == "FILLED":
            end_state, reason = "filled", None
        elif state in ("CANCELLED", "REJECTED", "TIMED_OUT") and filled > 0:
            end_state = "partly_filled_then_ended"
            reason = reason or ("lifetime_expired" if o.get("lifetime_expired") else "amend_replaced" if q.get("amend_ts") else state.lower())
        elif state == "CANCELLED":
            if o.get("lifetime_expired"):
                end_state, reason = "expired", "lifetime_expired"
            else:
                end_state, reason = "cancelled", reason or ("amend_replaced" if q.get("amend_ts") else "unattributed")
        elif state == "REJECTED":
            end_state = "rejected"
        elif state == "TIMED_OUT":
            end_state, reason = "timed_out_unknown", None
        else:
            end_state, reason = "open_at_run_end", None
        end_ts = run_end_ts if end_state == "open_at_run_end" else ends.get(oid, (o.get("terminal_ts_ns") or 0) / 1e9 or run_end_ts)
        start = q.get("ack_ts") if q.get("ack_ts") is not None else q.get("sent_ts")
        first_fill = min((f[0] for f in q.get("fills") or ()), default=None)
        row = {"order_id": oid, "intent_id": q.get("intent_id"), "venue": o.get("venue"), "side": str(o.get("side") or "").lower(), "limit_price": o.get("limit_price"), "quantity": qty,
               "filled_qty": filled, "fill_ratio": (filled / qty) if qty > 0 else None, "entry_spread_bps": q.get("entry_spread_bps"), "sent_ts": q.get("sent_ts"), "ack_ts": q.get("ack_ts"),
               "end_ts": end_ts, "end_state": end_state, "end_reason": reason, "end_reason_detail": detail if detail != reason else None, "time_resting_s": (end_ts - start) if start is not None else None,
               "time_to_first_fill_s": (first_fill - start) if (first_fill is not None and start is not None) else None, "censored": filled <= 0,
               "amends": len(q.get("amend_ts") or ()), "withdrawn": bool(q.get("withdrawn")),
               "mid_after_end": {h: path.get(oid, {}).get(h, {"missing": "not_resolved"}) for h in hs}}
        rows.append(row)
        states[end_state] += 1
        if reason:
            reasons[reason] += 1
    return {"label": "EXPLORATORY: one row per maker quote (Phase 4 P1); an unfilled quote is censored at its end; mid_after_end move_bps: positive = the mid moved in the quote's favour after it ended",
            "rows": rows, "counts": {"quotes": len(rows), "end_state": {s: states[s] for s in QUOTE_END_STATES if states[s]}, "end_reason": dict(sorted(reasons.items())),
                                     "censored": sum(1 for r in rows if r["censored"])}, "horizons_s": hs}


MARKOUT_SUPPORT_RULE = ("ASSUMED: a horizon is SUPPORTED on a venue when at least 90% of the gaps between its book messages are at or under it, PARTIAL at 50% to 90%, NOT_SUPPORTED below "
                        "50% (most markouts at that horizon would read a mid that has not been updated since the fill); NOT_EVALUABLE with no gaps")


def markout_support(gaps: Mapping[str, Iterable[float]], horizons_s: Iterable[float], *, timestamp_basis: Mapping[str, str]) -> dict[str, Any]:
    """Phase 4 P2 (owner 3 Dec): is each markout horizon resolved by the data on each venue? `gaps` = the seconds between consecutive book messages of a venue (the replay's own clock, the
    pre-event mid's time). Per venue and horizon: the share of gaps at or under the horizon and a verdict by MARKOUT_SUPPORT_RULE; the gap p50 / p90 / max; `timestamp_basis` says what the clock
    is (receive time recorded, or modelled from the latency preset when the data's local stamps are not trusted): a horizon below the clock's own resolution is not a measurement whatever the spacing."""
    out = {}
    hs = sorted(float(h) for h in horizons_s)
    for venue, g in gaps.items():
        v = sorted(float(x) for x in g)
        n = len(v)
        cell: dict[str, Any] = {"messages": n + 1 if n else 0, "gap_p50_s": quantile(v, 0.5) if n else None, "gap_p90_s": quantile(v, 0.9) if n else None, "gap_max_s": v[-1] if n else None,
                                "timestamp_basis": timestamp_basis.get(venue, "UNKNOWN")}
        for h in hs:
            if not n:
                cell[f"{h:g}s"] = {"share_of_gaps_within": None, "verdict": "NOT_EVALUABLE"}
                continue
            share = bisect.bisect_right(v, h + 1e-12) / n
            cell[f"{h:g}s"] = {"share_of_gaps_within": share, "verdict": "SUPPORTED" if share >= 0.9 else "PARTIAL" if share >= 0.5 else "NOT_SUPPORTED"}
        out[venue] = cell
    return {"rule": MARKOUT_SUPPORT_RULE, "venues": out}


def hedge_completion_markouts(pair_rows: list[Mapping[str, Any]], links: Mapping[str, Any], fill_mids: Mapping[str, Mapping[str, Any]], *, block_s: float = 86_400.0, reps: int = 1000,
                              seed: int = 0, predicted: Mapping[str, Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Phase 4 P2: the markout at HEDGE COMPLETION, one row per fully hedged maker fill. `links` = pair_economics(..., links=) (the fill ids of each row), `fill_mids` = fill id -> {"ts", "mids": the venue
    mids before the event of that fill}. maker_leg_bps = s x (maker-venue mid at the last hedge fill - maker-venue mid before the maker fill) / the latter x 1e4, s = +1 for a maker buy;
    hedge_leg_bps = the hedge's side sign x (hedge-venue mid at the last hedge fill - hedge-venue mid before the first hedge fill) / the latter x 1e4 (0 for a single hedge fill); positive = good for
    that leg. completion_s = last hedge fill - maker fill. Rows not fully hedged or with a mid missing are counted in `excluded`. Step 5f (7 Dec): with `predicted` (maker intent id -> the hedge-cost
    estimate block) each row also carries the predicted columns (null when that pair has no estimate); without it the rows are as before."""
    rows, excluded = [], Counter()
    for row, (maker_ids, hedge_ids) in zip(pair_rows, links.get("rows", [])):
        if not row.get("fully_hedged") or not hedge_ids or not maker_ids:
            excluded["not_fully_hedged"] += 1
            continue
        mk = fill_mids.get(maker_ids[0])
        hs = sorted((fill_mids[h] for h in hedge_ids if h in fill_mids), key=lambda x: x["ts"])
        mv, hv = row["maker_venue"], row["hedge_venue"]
        if mk is None or len(hs) != len(hedge_ids) or not all(x["mids"].get(mv) for x in (mk, hs[-1])) or not all(x["mids"].get(hv) for x in (hs[0], hs[-1])):
            excluded["mid_missing"] += 1
            continue
        s = 1.0 if row["maker_side"] == "buy" else -1.0
        m0, mc = float(mk["mids"][mv]), float(hs[-1]["mids"][mv])
        h0, hc = float(hs[0]["mids"][hv]), float(hs[-1]["mids"][hv])
        rows.append({"maker_venue": mv, "hedge_venue": hv, "maker_side": row["maker_side"], "maker_fill_ts": mk["ts"], "completion_s": hs[-1]["ts"] - mk["ts"],
                     "maker_leg_bps": s * (mc - m0) / m0 * BPS_F, "hedge_leg_bps": -s * (hc - h0) / h0 * BPS_F,
                     **(predicted_columns(predicted.get(row.get("maker_intent_id"))) if predicted is not None else {})})
    by_venue: dict[str, Any] = {}
    for key, col, venue_of in (("maker", "maker_leg_bps", "maker_venue"), ("hedge", "hedge_leg_bps", "hedge_venue")):
        for v in sorted({r[venue_of] for r in rows}):
            sel = [r for r in rows if r[venue_of] == v]
            by_venue[f"{v}/{key}"] = distribution_stats([r[col] for r in sel], [int(r["maker_fill_ts"] // block_s) for r in sel], reps=reps, seed=seed)
    return {"label": "EXPLORATORY: markout of each leg at hedge completion (bps, positive = good for that leg); mids before the event of each fill", "rows": rows, "by_venue": by_venue,
            "completion_s": distribution_stats([r["completion_s"] for r in rows]), "excluded": dict(excluded)}


def quote_markout_summary(quote_rows: Iterable[Mapping[str, Any]], horizons: Iterable[str]) -> dict[str, Any]:
    """Phase 4 P2: the ALL-QUOTES view (beside the fills-only decomposed markouts): the mid move after each maker quote's end (quote_record's move_bps, positive = in the quote's favour) per horizon,
    over all quotes and by end state. A horizon resolved only at the run's end (at_end) or not resolved (missing) is left out and counted."""
    hs = list(horizons)
    allv: dict[str, list] = {h: [] for h in hs}
    by: dict[str, dict[str, list]] = defaultdict(lambda: {h: [] for h in hs})
    left: dict[str, Counter] = {h: Counter() for h in hs}
    for r in quote_rows:
        for h in hs:
            c = (r.get("mid_after_end") or {}).get(h) or {"missing": "not_resolved"}
            if "missing" in c:
                left[h]["missing"] += 1
            elif c.get("at_end"):
                left[h]["at_end"] += 1
            else:
                allv[h].append(float(c["move_bps"]))
                by[r["end_state"]][h].append(float(c["move_bps"]))
    return {"label": "EXPLORATORY: all quotes (filled and not), the mid move after each quote's end, bps, positive = in the quote's favour; the fills-only view is the decomposed markouts",
            "all_quotes": {h: distribution_stats(allv[h]) for h in hs}, "by_end_state": {k: {h: distribution_stats(v[h]) for h in hs} for k, v in sorted(by.items())},
            "left_out": {h: dict(left[h]) for h in hs}}




def time_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def implementation_shortfall(plan: Any) -> dict[str, Decimal] | None:
    """Shortfall of one parent plan against its decision prices; None for a risk-flatten plan."""
    if plan.inherited_base:
        return None
    opportunity = plan.opportunity
    paper_pnl = opportunity.quantity * (opportunity.sell_price - opportunity.buy_price)
    execution = Decimal("0")
    for order in plan.children:
        if order.order_role != "PRIMARY" or not order.filled_quantity:
            continue
        decision = opportunity.buy_price if order.side == "BUY" else opportunity.sell_price
        execution += slippage_per_unit(order.side, decision, order.average_price) * order.filled_quantity
    shortfall = paper_pnl - plan.net_pnl
    return {
        "paper_pnl": paper_pnl,
        "realized_net_pnl": plan.net_pnl,
        "implementation_shortfall": shortfall,
        "execution_cost": execution,
        "fees": plan.fees,
        "unfilled_unwind_and_residual_cost": shortfall - execution - plan.fees,
        "decision_notional": opportunity.quantity * opportunity.buy_price,
    }


# -- fill rates -----------------------------------------------------------------
def ratio(numerator: Decimal | int, denominator: Decimal | int) -> Decimal | None:
    return Decimal(numerator) / Decimal(denominator) if denominator else None


def fill_rates(plans: Iterable[Any]) -> dict[str, Any]:
    primary = [order for plan in plans for order in plan.children if order.order_role == "PRIMARY"]
    ordered = sum((order.quantity for order in primary), Decimal("0"))
    filled = sum((order.filled_quantity for order in primary), Decimal("0"))
    with_fill = sum(bool(order.filled_quantity) for order in primary)
    return {
        "primary_children": len(primary), "primary_children_with_fill": with_fill,
        "ordered_quantity": ordered, "filled_quantity": filled,
        "quantity_fill_rate": ratio(filled, ordered),
        "order_fill_rate": ratio(with_fill, len(primary)),
    }


# -- time-weighted --------------------------------------------------------------
def time_weighted_average(steps: Iterable[tuple[int, Decimal]], start_ns: int, end_ns: int) -> Decimal | None:
    """Average of a step function over [start, end]: 0 before the first step, each
    ``(ts, value)`` holding until the next. None for an empty interval."""
    if end_ns <= start_ns:
        return None
    area = Decimal("0")
    current, since = Decimal("0"), start_ns
    for ts_ns, value in sorted(steps, key=lambda step: step[0]):
        ts_ns = min(max(ts_ns, start_ns), end_ns)
        area += current * (ts_ns - since)
        current, since = value, ts_ns
    area += current * (end_ns - since)
    return area / (end_ns - start_ns)


def exposure_steps(fills: Iterable[Mapping[str, Any]]) -> tuple[list[tuple[int, Decimal]], list[tuple[int, Decimal]]]:
    """(gross, net) exposure step functions from ledger FILL rows, in base units."""
    positions: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    gross, net = [], []
    for row in sorted(fills, key=lambda row: int(row["ts_ns"])):
        quantity = Decimal(str(row["fill_quantity"]))
        positions[(row["venue"], row["instrument_id"])] += quantity if row["side"] == "BUY" else -quantity
        by_instrument: dict[str, Decimal] = defaultdict(Decimal)
        for (_, instrument_id), position in positions.items():
            by_instrument[instrument_id] += position
        ts_ns = int(row["ts_ns"])
        gross.append((ts_ns, sum((abs(p) for p in positions.values()), Decimal("0"))))
        net.append((ts_ns, sum((abs(p) for p in by_instrument.values()), Decimal("0"))))
    return gross, net


def time_weighted_return(daily_pnl: Mapping[str, Decimal], initial_capital: Decimal) -> Decimal | None:
    """Chain-linked daily returns; None without positive starting equity. LABEL (3 Dec, equity curve task): the callers pass PLAN net P&L by the plan's start day, so this is a PLAN-P&L return,
    not an equity return (funding and the marks of open positions are not in it). The name and its output key are kept (renaming would change outputs: the owner's call)."""
    if initial_capital <= 0:
        return None
    equity, growth = initial_capital, Decimal("1")
    for _, pnl in sorted(daily_pnl.items()):
        if equity <= 0:
            return None
        growth *= 1 + pnl / equity
        equity += pnl
    return growth - 1


# ---- Equity curve, drawdown and risk (owner 3 Dec, "Yes, send it": the design session's task; observe-only, the session replay's switch equity_curve, OFF) ------------------------------------
# A curve is a list of (ts seconds, equity USDT) in time order. Nothing here is read by a decision.

def drawdown(curve: list[tuple[float, float]], opening_capital: float | None) -> dict[str, Any]:
    """Peak-to-trough drawdown from a running peak: the largest drop, its start (the peak's time), trough and recovery (the first later sample back at that peak; None = never),
    its duration (to the recovery, else to the last sample), and the total time under water (between samples while below the running peak)."""
    if not curve:
        return {"max_drawdown_usdt": None, "samples": 0}
    peak, peak_ts = curve[0][1], curve[0][0]
    best = {"dd": 0.0, "start": None, "trough": None, "peak_value": None, "recovery": None}
    under = 0.0
    prev_ts, prev_below = curve[0][0], False
    for ts, eq in curve[1:]:
        if prev_below:
            under += ts - prev_ts
        if eq >= peak:
            if best["start"] is not None and best["recovery"] is None and eq >= best["peak_value"] and ts > best["trough"]:
                best["recovery"] = ts
            peak, peak_ts = eq, ts
            prev_below = False
        else:
            if peak - eq > best["dd"]:
                best.update(dd=peak - eq, start=peak_ts, trough=ts, peak_value=peak, recovery=None)
            prev_below = True
        prev_ts = ts
    last = curve[-1][0]
    start = best["start"]
    return {"max_drawdown_usdt": best["dd"], "max_drawdown_pct_of_opening_capital": (best["dd"] / opening_capital * 100.0) if opening_capital else None,
            "start_ts": start, "trough_ts": best["trough"], "recovery_ts": best["recovery"],
            "duration_s": None if start is None else ((best["recovery"] if best["recovery"] is not None else last) - start), "time_under_water_s": under, "samples": len(curve)}


def _day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def daily_pnl(curve: list[tuple[float, float]]) -> dict[str, float]:
    """Each UTC day's P&L from the curve: its last equity minus the previous day's last (the first day: minus the first sample)."""
    out: dict[str, float] = {}
    last_of: dict[str, float] = {}
    for ts, eq in curve:
        last_of[_day_of(ts)] = eq
    prev = curve[0][1] if curve else 0.0
    for day in sorted(last_of):
        out[day] = last_of[day] - prev
        prev = last_of[day]
    return out


def daily_max_drawdown(curve: list[tuple[float, float]]) -> dict[str, float]:
    """The largest drawdown inside each UTC day (running peak restarted each day)."""
    by_day: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for ts, eq in curve:
        by_day[_day_of(ts)].append((ts, eq))
    return {d: drawdown(rows, None)["max_drawdown_usdt"] for d, rows in sorted(by_day.items())}


def sharpe_sortino(daily: Mapping[str, float], *, min_days: int = 20, periods_per_year: int = 365) -> dict[str, Any]:
    """Sharpe and Sortino from DAILY P&L only (never intraday returns annualised), and only with at least `min_days` days (ASSUMED 20); below that, "insufficient_support".
    In USDT P&L units: mean / standard deviation x sqrt(periods_per_year) (crypto trades every day: 365)."""
    values = [float(v) for _, v in sorted(daily.items())]
    base = {"days": len(values), "min_days": min_days, "min_days_label": "ASSUMED", "basis": "daily P&L only", "annualisation": f"sqrt({periods_per_year})"}
    if len(values) < min_days:
        return {**base, "sharpe": "insufficient_support", "sortino": "insufficient_support"}
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
    down = [min(v, 0.0) for v in values]
    dd = math.sqrt(sum(v * v for v in down) / len(values))
    k = math.sqrt(periods_per_year)
    return {**base, "sharpe": (mean / sd * k) if sd > 0 else None, "sortino": (mean / dd * k) if dd > 0 else None}


def minute_var_cvar(curve: list[tuple[float, float]], *, level: float = 0.95, step_s: float = 60.0) -> dict[str, Any]:
    """Historical VaR and CVaR of the equity's changes over `step_s` (the equity at each step is the last sample at or before it). EXPLORATORY: one run's minutes are neither independent nor
    many; positive = a loss."""
    if len(curve) < 2:
        return {"label": "EXPLORATORY", "samples": 0, "var_usdt": None, "cvar_usdt": None}
    t0, t1 = curve[0][0], curve[-1][0]
    grid, i, last = [], 0, curve[0][1]
    t = t0
    while t <= t1 + 1e-9:
        while i < len(curve) and curve[i][0] <= t + 1e-9:
            last = curve[i][1]
            i += 1
        grid.append(last)
        t += step_s
    changes = sorted(b - a for a, b in zip(grid, grid[1:]))
    if not changes:
        return {"label": "EXPLORATORY", "samples": 0, "var_usdt": None, "cvar_usdt": None}
    cut = quantile(changes, 1.0 - level)
    tail = [c for c in changes if c <= cut]
    return {"label": f"EXPLORATORY: historical VaR / CVaR of {step_s:g} s equity changes at {level:g}; one run's intervals are neither independent nor many", "samples": len(changes),
            "level": level, "var_usdt": -cut, "cvar_usdt": -(sum(tail) / len(tail))}


def exposure_summary(fills: list[Mapping[str, Any]], start_ns: int, end_ns: int) -> dict[str, Any]:
    """Time-weighted gross and net exposure (base units) over the run from the fills (exposure_steps, time_weighted_average), the peaks, and the longest interval with a net position."""
    gross, net = exposure_steps(fills)
    longest, since = 0, None
    for ts, value in net:
        if value != 0 and since is None:
            since = ts
        elif value == 0 and since is not None:
            longest, since = max(longest, ts - since), None
    if since is not None:
        longest = max(longest, end_ns - since)
    tw = lambda steps: time_weighted_average(steps, start_ns, end_ns)                     # noqa: E731
    return {"time_weighted_gross_base": None if tw(gross) is None else float(tw(gross)), "time_weighted_net_base": None if tw(net) is None else float(tw(net)),
            "peak_gross_base": float(max((v for _, v in gross), default=0)), "peak_net_base": float(max((v for _, v in net), default=0)), "longest_net_nonzero_s": longest / 1e9,
            "steps": len(gross)}


def _fill_cash(f: Mapping[str, Any]) -> float:
    q, px = float(f["fill_quantity"]), float(f["fill_price"])
    return (q * px if str(f["side"]).upper() == "SELL" else -q * px) - float(_fill_fee(f))


def pair_equity_bridge(fills: list[Mapping[str, Any]], pair_rows: list[Mapping[str, Any]], links: Mapping[str, Any], *, ledger_cash: float,
                       positions_end: Mapping[str, float], mids_end: Mapping[str, float]) -> dict[str, Any]:
    """The pair net (session_pair_economics' USDT total) against the equity P&L (all cash plus the open positions at the end mids), in parts that sum EXACTLY: every fill is counted once.
      hedge_beyond_the_maker_fill        a pair's hedge quantity above its maker fill (carried dust taken in): its cash
      maker_fills_without_a_full_hedge   maker fills with no hedge, or one not fully hedged, with their partial hedges
      hedge_fills_not_in_a_pair          hedge fills not linked to any pair (a hedge created after the 1e-4 s link window, a held or carried hedge)
      unwinds                            UNWIND / FLATTEN fills
      funding_and_other_cash             ledger cash that is not a fill (funding)
      open_position_mark                 the positions at the end, at the end mids
      pair_net_float_rounding            the pair's exact cash against its bps total
      unexplained                        what is left (0 when every fill is classified)"""
    cash_of = {f.get("fill_id"): _fill_cash(f) for f in fills}
    assigned: set = set()
    pair_net = beyond = unhedged = rounding = 0.0
    for row, (maker_ids, hedge_ids) in zip(pair_rows, links.get("rows", [])):
        mcash = sum(cash_of.get(i, 0.0) for i in maker_ids)
        hcash = sum(cash_of.get(i, 0.0) for i in hedge_ids)
        assigned.update(maker_ids)
        assigned.update(hedge_ids)
        if row.get("fully_hedged") and row.get("pair_net_bps") is not None:
            reported = row["pair_net_bps"] * row["qty"] * row["maker_price"] / 1e4
            s = 1.0 if row["maker_side"] == "buy" else -1.0
            hedge_fees = -hcash + s * row["hedge_avg_price"] * row["hedged_qty"]                    # what the hedge fills paid in fees
            exact = s * (row["hedge_avg_price"] - row["maker_price"]) * row["qty"] - row["maker_fee"] - hedge_fees
            pair_net += reported
            rounding += exact - reported
            beyond += (mcash + hcash) - exact
        else:
            unhedged += mcash + hcash
    unwind_ids = {f.get("fill_id") for f in fills if f.get("fill_id") not in assigned and str((f.get("order") or {}).get("order_role", "")).upper() in ("UNWIND", "FLATTEN")}
    unwinds = sum(cash_of[i] for i in unwind_ids)
    other = sum(c for i, c in cash_of.items() if i not in assigned and i not in unwind_ids)
    funding = ledger_cash - sum(cash_of.values())
    mark = sum(float(q) * float(mids_end[v]) for v, q in positions_end.items() if float(q) != 0)
    equity_pnl = ledger_cash + mark
    parts = {"hedge_beyond_the_maker_fill": beyond, "maker_fills_without_a_full_hedge": unhedged, "hedge_fills_not_in_a_pair": other, "unwinds": unwinds,
             "funding_and_other_cash": funding, "open_position_mark": mark, "pair_net_float_rounding": rounding}
    parts["unexplained"] = equity_pnl - pair_net - sum(parts.values())
    return {"label": "the pair net against the equity P&L, in parts that sum exactly (each fill counted once); positive parts add to the equity", "pair_net_usdt": pair_net,
            "equity_pnl_usdt": equity_pnl, "parts": parts, "hedge_intents_created_after_the_link_window": links.get("late_hedge_intents", 0),
            "late_hedge_note": "a maker fill whose hedge intent was created more than 1e-4 s after it is not linked: it leaves the pair net, and its hedge is in hedge_fills_not_in_a_pair"}


def pair_ledger(fills: list[Mapping[str, Any]], pair_rows: list[Mapping[str, Any]], links: Mapping[str, Any], *, close_pairs: str, funding_events: Iterable[Mapping[str, Any]],
                closeout_price: Callable[[str, str, float], float | None], taker_fee_bps: Mapping[str, float], ledger_cash: float, positions_end: Mapping[str, float],
                mids_end: Mapping[str, float]) -> dict[str, Any]:
    """Phase 4 P4 (owner 3 Dec): pair-level rows that reconcile EXACTLY to pair_equity_bridge's equity total. Pure; reads what the run wrote.
      entry pairs      a fully hedged pair row (its maker fill and hedge fills, `links`); cash = the pair's exact cash (the hedge beyond the maker fill is the carried-dust line)
      matching         close_pairs reduce_only_quote: a later pair in the opposite maker direction on the same venues closes the OLDEST open pairs first, by quantity (closing plans and reverse
                       entries alike); close_pairs off: NOTHING closes, no synthetic close
      fees             maker_entry, hedge_entry (OBSERVED); maker_close, hedge_close: the closing pair's fees by quantity (OBSERVED), else the taker fee at closeout (ESTIMATED)
      funding          each settlement (funding_events: ts, venue, amount) split over the positions held at that moment by quantity, signed: a pair's share = amount x its leg / the venue's net
                       position; the rest (dust, unpaired, unwinds) is `funding.unallocated_usdt`
      open pairs       valued at executable closeout: closeout_price(venue, side, qty) (the walk of the end book; None when the book is stale or cannot fill it: UNKNOWN, valued at the end mid instead)
                       less ESTIMATED taker fees; `value_at_end_mid_usdt` beside it
      lines            unwind (one per plan, its own row type), carried_dust, not_in_a_pair (maker fills without a full hedge, hedge fills linked to no pair), positions_not_in_pairs_at_end_mid
      reconciliation   total = sum of pair cash + pair funding + pair legs at the end mid + every line + unallocated funding = ledger cash + positions at the end mids (the bridge's equity P&L);
                       closeout_vs_end_mid_usdt = what valuing open pairs at closeout instead of the end mid changes (reported, not in the total)"""
    cash_of = {f.get("fill_id"): _fill_cash(f) for f in fills}
    fill_by = {f.get("fill_id"): f for f in fills}
    def sgn(f):
        return 1.0 if str(f["side"]).upper() == "BUY" else -1.0
    pairs, assigned, dust_cash = [], set(), 0.0
    dust_pos: dict[str, list] = defaultdict(list)                       # venue -> [(ts, signed qty)] of the hedge quantity beyond a maker fill
    for idx, (row, (maker_ids, hedge_ids)) in enumerate(zip(pair_rows, links.get("rows", []))):
        if not (row.get("fully_hedged") and row.get("pair_net_bps") is not None and maker_ids and hedge_ids):
            continue
        assigned.update(maker_ids)
        assigned.update(hedge_ids)
        s = 1.0 if row["maker_side"] == "buy" else -1.0
        mcash = sum(cash_of.get(i, 0.0) for i in maker_ids)
        hcash = sum(cash_of.get(i, 0.0) for i in hedge_ids)
        hedge_fee = sum(float(_fill_fee(fill_by[i])) for i in hedge_ids if i in fill_by)
        qty, hq = float(row["qty"]), float(row["hedged_qty"])
        exact = s * (float(row["hedge_avg_price"]) - float(row["maker_price"])) * qty - float(row["maker_fee"]) - hedge_fee * (qty / hq if hq > 0 else 1.0)
        dust_cash += (mcash + hcash) - exact
        if hq > qty + 1e-12:
            ts = float(row["maker_fill_ts"])
            dust_pos[row["hedge_venue"]].append((ts, -s * (hq - qty)))
        pairs.append({"pair_id": f"pair{idx + 1}:{row['maker_intent_id']}", "entry_ts": float(row["maker_fill_ts"]), "maker_venue": row["maker_venue"], "hedge_venue": row["hedge_venue"],
                      "maker_side": row["maker_side"], "qty": qty, "maker_price": float(row["maker_price"]), "hedge_avg_price": float(row["hedge_avg_price"]), "entry_cash_usdt": exact,
                      "fees": {"maker_entry": {"usdt": float(row["maker_fee"]), "basis": "OBSERVED"}, "hedge_entry": {"usdt": hedge_fee * (qty / hq if hq > 0 else 1.0), "basis": "OBSERVED"}},
                      "open_qty": qty, "closed_qty": 0.0, "closes": [], "closed_by": [], "_s": s, "_close_cash": 0.0, "_close_mfee": 0.0, "_close_hfee": 0.0})
    pairs.sort(key=lambda p: p["entry_ts"])
    if close_pairs != "off":                                               # oldest first, by quantity; a pair that closes others keeps only its remainder open
        for p in pairs:
            for q in pairs:
                if q is p or q["entry_ts"] > p["entry_ts"] or q["open_qty"] <= 1e-12 or p["open_qty"] <= 1e-12:
                    continue
                if q["_s"] == p["_s"] or q["maker_venue"] != p["maker_venue"] or q["hedge_venue"] != p["hedge_venue"]:
                    continue
                take = min(q["open_qty"], p["open_qty"])
                share = take / p["qty"]
                q["open_qty"] -= take
                q["closed_qty"] += take
                q["closed_by"].append(p["pair_id"])
                q.setdefault("_close_events", []).append((p["entry_ts"], take))
                p["open_qty"] -= take
                p["closes"].append(q["pair_id"])
                q["_close_cash"] += p["entry_cash_usdt"] * share
                q["_close_mfee"] += p["fees"]["maker_entry"]["usdt"] * share
                q["_close_hfee"] += p["fees"]["hedge_entry"]["usdt"] * share
                p["_given"] = p.get("_given", 0.0) + p["entry_cash_usdt"] * share
    # funding: each settlement over the positions held then (fills strictly before it), signed by quantity
    def leg_at(p, venue, ts):
        """The pair's signed position on `venue` at `ts`: its quantity from its entry, less what later pairs closed by then (a closing pair holds only its remainder from its own entry)."""
        if ts < p["entry_ts"] or venue not in (p["maker_venue"], p["hedge_venue"]):
            return 0.0
        held = (p["open_qty"] + p["closed_qty"]) if p["closes"] else p["qty"]
        held -= sum(take for t, take in p.get("_close_events", ()) if t <= ts)
        return (p["_s"] if venue == p["maker_venue"] else -p["_s"]) * max(0.0, held)
    unalloc = 0.0
    for p in pairs:
        p["funding_by_venue"] = {}
    for e in funding_events:
        ts, venue, amt = float(e["ts"]), e["venue"], float(e["amount"])
        net = sum(sgn(f) * float(f["fill_quantity"]) for f in fills if f["venue"] == venue and int(f["ts_ns"]) / 1e9 < ts)
        if abs(net) < 1e-12:
            unalloc += amt
            continue
        given = 0.0
        for p in pairs:
            leg = leg_at(p, venue, ts)
            if leg:
                part = amt * leg / net
                p["funding_by_venue"][venue] = p["funding_by_venue"].get(venue, 0.0) + part
                given += part
        unalloc += amt - given
    # values
    total_pairs = closeout_shift = 0.0
    pair_pos: dict[str, float] = defaultdict(float)
    for p in pairs:
        s, oq = p["_s"], p["open_qty"]
        fee_m = taker_fee_bps.get(p["maker_venue"], 0.0) / 1e4
        fee_h = taker_fee_bps.get(p["hedge_venue"], 0.0) / 1e4
        if p["closed_qty"] > 0:
            p["fees"]["maker_close"] = {"usdt": p["_close_mfee"], "basis": "OBSERVED"}
            p["fees"]["hedge_close"] = {"usdt": p["_close_hfee"], "basis": "OBSERVED"}
        else:
            p["fees"]["maker_close"] = {"usdt": None, "basis": "ESTIMATED (taker fee at closeout)"}
            p["fees"]["hedge_close"] = {"usdt": None, "basis": "ESTIMATED (taker fee at closeout)"}
        at_mid = (s * oq * float(mids_end.get(p["maker_venue"], 0.0)) - s * oq * float(mids_end.get(p["hedge_venue"], 0.0))) if oq > 1e-12 else 0.0
        pair_pos[p["maker_venue"]] += s * oq
        pair_pos[p["hedge_venue"]] -= s * oq
        p["value_at_end_mid_usdt"] = at_mid
        if oq > 1e-12:
            pm = closeout_price(p["maker_venue"], "sell" if s > 0 else "buy", oq)
            ph = closeout_price(p["hedge_venue"], "buy" if s > 0 else "sell", oq)
            if pm is None or ph is None:
                p["closeout"], p["closeout_value_usdt"] = "UNKNOWN", None
            else:
                fm, fh = pm * oq * fee_m, ph * oq * fee_h
                p["closeout"] = "EXECUTABLE"
                p["closeout_value_usdt"] = s * oq * pm - s * oq * ph - fm - fh
                closeout_shift += p["closeout_value_usdt"] - at_mid
                if p["closed_qty"] <= 0:
                    p["fees"]["maker_close"]["usdt"], p["fees"]["hedge_close"]["usdt"] = fm, fh
        else:
            p["closeout"], p["closeout_value_usdt"] = "CLOSED", 0.0
        own_cash = p["entry_cash_usdt"] - p.get("_given", 0.0)              # a closing pair hands the closed share of its cash to the pairs it closed
        p["realised_usdt"] = (p["_close_cash"] + p["entry_cash_usdt"] * (p["closed_qty"] / p["qty"])) if p["closed_qty"] > 0 else 0.0
        p["cash_attributed_usdt"] = own_cash + p["_close_cash"]
        p["status"] = ("CLOSING" if p["closes"] and oq <= 1e-12 else "CLOSED" if p["closed_qty"] >= p["qty"] - 1e-12 else "PARTLY_CLOSED" if p["closed_qty"] > 0 else "OPEN")
        total_pairs += p["cash_attributed_usdt"] + sum(p["funding_by_venue"].values()) + at_mid
        for k in ("_s", "_close_cash", "_close_mfee", "_close_hfee", "_given", "_close_events"):
            p.pop(k, None)
    lines = []
    unwind_plans: dict[str, float] = defaultdict(float)
    other = 0.0
    for fid, c in cash_of.items():
        if fid in assigned:
            continue
        f = fill_by[fid]
        if str((f.get("order") or {}).get("order_role", "")).upper() in ("UNWIND", "FLATTEN"):
            unwind_plans[str(f.get("parent_id"))] += c
        else:
            other += c
    for plan, c in sorted(unwind_plans.items()):
        lines.append({"row_type": "unwind", "plan": plan, "cash_usdt": c})
    lines.append({"row_type": "carried_dust", "cash_usdt": dust_cash, "note": "the hedge quantity beyond each maker fill (carried dust taken in)"})
    lines.append({"row_type": "not_in_a_pair", "cash_usdt": other, "note": "maker fills without a full hedge and hedge fills linked to no pair"})
    mark_all = sum(float(q) * float(mids_end[v]) for v, q in positions_end.items() if float(q) != 0)
    mark_pairs = sum(q * float(mids_end.get(v, 0.0)) for v, q in pair_pos.items())
    lines.append({"row_type": "positions_not_in_pairs_at_end_mid", "value_usdt": mark_all - mark_pairs})
    funding_total = ledger_cash - sum(cash_of.values())
    funding_listed = sum(float(e["amount"]) for e in funding_events)
    lines.append({"row_type": "funding_and_other_cash_not_listed", "cash_usdt": funding_total - funding_listed, "note": "ledger cash that is not a fill and not a listed settlement"})
    total = total_pairs + sum(r.get("cash_usdt", r.get("value_usdt", 0.0)) for r in lines) + unalloc
    equity_pnl = ledger_cash + mark_all
    return {"label": "EXPLORATORY: pair-level rows (Phase 4 P4); close_pairs " + close_pairs + (": NOTHING closes, open pairs at executable closeout" if close_pairs == "off" else ": oldest first, by quantity"),
            "pairs": pairs, "lines": lines, "funding": {"listed_usdt": funding_listed, "unallocated_usdt": unalloc},
            "reconciliation": {"total_usdt": total, "equity_pnl_usdt": equity_pnl, "difference_to_bridge_usdt": total - equity_pnl, "closeout_vs_end_mid_usdt": closeout_shift,
                               "open_pairs_unknown_closeout": sum(1 for p in pairs if p.get("closeout") == "UNKNOWN")}}


def equity_risk_report(curve_rows: list[Mapping[str, Any]], *, opening_capital: float, fills: list[Mapping[str, Any]], start_ns: int, end_ns: int, missing_samples: int,
                       min_days: int = 20) -> dict[str, Any]:
    """The run's equity curve summary: drawdown, daily P&L and daily drawdown, Sharpe/Sortino (daily, min days), 1-minute VaR/CVaR, exposure. Observe-only."""
    curve = [(float(r["ts"]), float(r["equity"])) for r in curve_rows]
    daily = daily_pnl(curve)
    return {"label": "EXPLORATORY: equity at book mids (cash + positions x mid), sampled every 1 s (ASSUMED) and at each fill, only when every venue's book is VALID (a missing sample is counted, "
                     "never filled in); observe-only", "samples": len(curve), "missing_samples": missing_samples, "opening_capital_usdt": opening_capital,
            "drawdown": drawdown(curve, opening_capital), "daily_pnl": daily, "daily_max_drawdown": daily_max_drawdown(curve), "ratios": sharpe_sortino(daily, min_days=min_days),
            "var_1min": minute_var_cvar(curve), "exposure": exposure_summary(fills, start_ns, end_ns)}


def common_mid_drawdown(curve_rows: list[Mapping[str, Any]], opening_capital: float | None) -> dict[str, Any]:
    """The drawdown with every position marked at ONE common mid per sample (the mean of the venues' mids), so the cross-venue basis drops out of a hedged inventory's mark.
    Reported beside the venue-mid drawdown (each position at its own venue's mid) under equity_curve_exclude_unsafe (owner 3 Dec, OFF). Observe-only."""
    curve = []
    for r in curve_rows:
        mids = [float(m) for m in r["mids"].values()]
        common = sum(mids) / len(mids)
        curve.append((float(r["ts"]), float(r["cash"]) + sum(float(q) for q in r["positions"].values()) * common))
    out = drawdown(curve, opening_capital)
    out["mark"] = "every position at the mean of the venues' mids (basis excluded)"
    return out


class UnsafeSampleExclusion:
    """Stale-mid exclusion of equity-curve samples (owner 3 Dec; switch equity_curve_exclude_unsafe, OFF). A sample taken while a relevant book (a venue holding a position) is UNSAFE
    in feed health is left out of the curve, never filled in. Records how many, why (venue, stream, state, cause), and each run of consecutive excluded samples as a time window.
    The sufficiency rule: the curve stands only when the valid samples reach BOTH the minimum count and the minimum share of all attempted samples (valid + excluded + missing)."""

    WINDOWS_KEPT = 500

    def __init__(self, min_valid_samples: int, min_valid_fraction: float):
        if min_valid_samples < 2 or not 0.0 < min_valid_fraction <= 1.0:
            raise ValueError("equity_curve_min_valid_samples must be >= 2 and equity_curve_min_valid_fraction in (0, 1]")
        self.min_valid_samples, self.min_valid_fraction = int(min_valid_samples), float(min_valid_fraction)
        self.excluded = 0
        self.excluded_fill_samples = 0
        self.reasons: Counter = Counter()
        self.windows: list[dict[str, Any]] = []
        self.window_count = 0
        self._open: dict[str, Any] | None = None
        self._last_excluded_ts: float | None = None

    def observe(self, ts: float, unsafe: list[tuple[str, str]], at_fill: bool) -> bool:
        """One sample: True = exclude it (a relevant book is UNSAFE), False = it stands (and closes any open window)."""
        if not unsafe:
            self._open = None
            return False
        self.excluded += 1
        self._last_excluded_ts = ts
        self.excluded_fill_samples += 1 if at_fill else 0
        for venue, cause in unsafe:
            self.reasons[f"{venue}:book:UNSAFE:{cause}"] += 1
        w = self._open
        if w is None:
            self.window_count += 1
            w = {"start_ts": ts, "end_ts": ts, "samples": 0, "fill_samples": 0, "venues": set()}
            self._open = w
            if len(self.windows) < self.WINDOWS_KEPT:
                self.windows.append(w)
        w["end_ts"] = ts
        w["samples"] += 1
        w["fill_samples"] += 1 if at_fill else 0
        w["venues"].update(v for v, _c in unsafe)
        return True

    def summary(self, valid_samples: int, missing_samples: int) -> dict[str, Any]:
        attempted = valid_samples + self.excluded + missing_samples
        fraction = valid_samples / attempted if attempted else 0.0
        sufficient = valid_samples >= self.min_valid_samples and fraction >= self.min_valid_fraction
        iso = lambda ts: datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds")
        windows = [{"start_ts": w["start_ts"], "end_ts": w["end_ts"], "start_utc": iso(w["start_ts"]), "end_utc": iso(w["end_ts"]), "samples": w["samples"],
                    "fill_samples": w["fill_samples"], "venues": sorted(w["venues"])} for w in self.windows]
        return {"switch": "equity_curve_exclude_unsafe",
                "rule": "a sample is excluded when a venue holding a position has its book feed UNSAFE in feed health at that sample (flat venues do not move the equity); never filled in",
                "status": "OK" if sufficient else "INSUFFICIENT_VALID_DATA",
                "excluded_samples": self.excluded, "excluded_fill_samples": self.excluded_fill_samples, "reasons": dict(sorted(self.reasons.items())),
                "valid_samples": valid_samples, "missing_samples_book_not_valid": missing_samples, "attempted_samples": attempted, "valid_fraction": fraction,
                "min_valid_samples": self.min_valid_samples, "min_valid_fraction": self.min_valid_fraction, "minimums_label": "ASSUMED",
                "window_count": self.window_count, "windows_kept": len(windows), "windows": windows,
                "longest_window": max(windows, key=lambda w: (w["end_ts"] - w["start_ts"], w["samples"])) if windows else None,
                "first_excluded_utc": windows[0]["start_utc"] if windows else None, "last_excluded_utc": iso(self._last_excluded_ts) if self._last_excluded_ts is not None else None}


def _utc_date(ts_ns: int) -> str:
    return datetime.fromtimestamp(ts_ns / 1_000_000_000, timezone.utc).date().isoformat()


def _text(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {key: _text(item) for key, item in value.items()}
    return value


def metrics_report(
    *, plans: Iterable[Any], ledger_events: Iterable[Mapping[str, Any]], start_ns: int, end_ns: int,
    initial_capital: Decimal,
) -> dict[str, Any]:
    plans = sorted(plans, key=lambda plan: (plan.opportunity.observed_ts_ns, plan.parent_id))
    shortfalls = {plan.parent_id: implementation_shortfall(plan) for plan in plans}
    measured = [row for row in shortfalls.values() if row is not None]
    total_shortfall = sum((row["implementation_shortfall"] for row in measured), Decimal("0"))
    decision_notional = sum((row["decision_notional"] for row in measured), Decimal("0"))
    fills = [row for row in ledger_events if row.get("event_type") == "FILL"]
    gross_steps, net_steps = exposure_steps(fills)
    daily: dict[str, Decimal] = defaultdict(Decimal)
    for plan in plans:
        daily[_utc_date(plan.opportunity.observed_ts_ns)] += plan.net_pnl
    return _text({
        "schema_version": METRICS_SCHEMA_VERSION,
        "period": {"start_ts_ns": start_ns, "end_ts_ns": end_ns},
        "pnl": {"plan_gross_pnl": plan_total(plans, "gross_pnl"), "plan_fees": plan_total(plans, "fees"),
                "plan_net_pnl": plan_total(plans, "net_pnl")},
        "fill_rates": fill_rates(plans),
        "implementation_shortfall": {
            "plans_measured": len(measured),
            "plans_excluded_risk_flatten": len(shortfalls) - len(measured),
            "implementation_shortfall": total_shortfall,
            "decision_notional": decision_notional,
            "implementation_shortfall_bps": (total_shortfall / decision_notional * BPS
                                             if decision_notional else None),
            "execution_cost": sum((row["execution_cost"] for row in measured), Decimal("0")),
            "fees": sum((row["fees"] for row in measured), Decimal("0")),
            "unfilled_unwind_and_residual_cost": sum(
                (row["unfilled_unwind_and_residual_cost"] for row in measured), Decimal("0")),
            "by_plan": {parent_id: row for parent_id, row in shortfalls.items() if row is not None},
        },
        "time_weighted": {
            "time_weighted_gross_exposure_base": time_weighted_average(gross_steps, start_ns, end_ns),
            "time_weighted_net_exposure_base": time_weighted_average(net_steps, start_ns, end_ns),
            "time_weighted_return": time_weighted_return(daily, initial_capital),
            "initial_capital": initial_capital,
            "daily_plan_net_pnl": dict(sorted(daily.items())),
        },
        "definitions": definitions(),
    })
