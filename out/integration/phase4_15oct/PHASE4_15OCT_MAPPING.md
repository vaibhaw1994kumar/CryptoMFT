# Phase 4 + open 15 Oct items: map onto existing code (read-only, 3 Dec 2026, 10:58 IST)

Status: NOTHING BUILT. Another session was staging core edits while this was written (core index: cli.py, live_feed.py, models.py, paper_live.py, resilience.py, tests/test_restart_resilience.py; owner-lease code, `out/integration/req_gaps_15oct/A1_lease/`). Owner's choice: wait until it commits and stops, then build in order. Every item below: observe-only, behind a switch, OFF in v1_18, extend the named function, one commit per item after the owner's yes.
Line numbers are from 3 Dec 10:58 and drift; function names are the anchors.

## Phase 4

| Item | Extend (core unless B/) | Switch (proposed) | Notes / limits |
|---|---|---|---|
| P1 quote record | `B/session_replay.py` `result()` (session_orders rows already carry `cancel_reason`, `terminal_ts_ns`, `lifetime_expired`, `state`, `filled_quantity`); end-state classes from `state` + fills + `reject_reason` + `quote_withdrawn:*`; mid path after the end from the decomposed tracker's as-of resolve (`simulation/latency_model.py` `MarkoutTracker.record_fill/resolve_asof`, used with the quote's end time instead of a fill) | `quote_record` | Unfilled quotes = censored (flag, end time, no outcome after censoring). One row per PostOnly child. |
| P2 markouts | `MarkoutTracker` horizons: arb default (1, 5, 30) s (`B/backtester.py:169`), profile carries no key today; add 0.05/0.1/0.25/0.5 s; hedge-completion horizon = per-row target `maker_fill_ts + unhedged_interval_s` | `markouts.horizons_s`, `markouts.all_quotes` | Sub-second supported only where the data resolves it: March Bybit receive time is constructed, Binance best bid/ask; 100 ms archives (ADA/MNT) give the next snapshot (R41). Report "supported / not" per venue from the event spacing, not assumed. All-quotes view = P1 rows at the same horizons. |
| P3 cost chain | `metrics.shortfall_split` (:572): today delay (H0->H1), latency (H1->H3), impact (H3->He), fee_diff, quote_price_term, allowances, residual. Add H2 (hedge touch at notification = the hedge intent's `created_ts`), rename `hedge_impact` -> `execution_walk`, add `maker_term` (M0-Ma), `unexplained` line; call from `batch_backtest session` / `session_replay.write_result` | `cost_chain` | Rename changes the existing key: keep `hedge_impact_bps` only under the old switch-off path (no run calls the split today, so no pinned file has it: verify). Needs hedge-venue touches at four times: sample them in the replay at maker fill (obs row), at hedge intent creation, at hedge arrival (obs row). Test: exact sum (residual 0 within float). |
| P4 pairs entry-to-close | `metrics.pair_economics` (:481) + `pair_equity_bridge` (:851) | `pair_close_rows` | A pair "closes" only with `arb.close_pairs: reduce_only_quote` (Order 3 B) or an unwind; v1_18's close setting UNVERIFIED. Four fees = maker/hedge at entry and close; funding per venue from ledger FUNDING events. Open pairs at executable closeout = walk the current book at the open size (`strategies/arb_strategy.py` `_hedge_vwap_view`), UNKNOWN when the book is not VALID / stale / cannot fill. Identity: rows + open value == bridge `equity_pnl_usdt`. |
| P5 opportunity per parent | `metrics.opportunity_cost` (:625) | `opportunity_report` | Rejects by reason come from `strategy.rejects` (counters, not per parent) and the reject trace (`trace_rejects`, per evaluation): per-parent needs the parent id on the trace row. Fill probability = empirical filled/quoted (descriptive, never a model trained on simulator fills). Capital occupied = notional x resting time from P1. |
| P6 funding horizon | `arb_strategy.py` `_funding_holding_bps` (holding_s x rate per second, linear), `on_derivative` (8.0 h fallback at ~:1955), `observe_funding_rate` | `arb.funding_horizon: settlements` + `arb.planned_holding_s` (ASSUMED) | Settlement count within [now, now + planned holding] from the instrument's own `next_funding_ts` and interval; missing interval/next time -> NOT_EVALUABLE counted, no 8 h default. |
| P7 funding counterfactual | same file; the reject sites `funding_window` (~:1033), `funding_term_unavailable` (~:728), and the size path when funding shrinks a quote | `funding_counterfactual` | Row per refused/shrunk signal: edge with and without the funding term, label COUNTERFACTUAL. Must not change the decision (record only). |
| P8 plan vs equity tolerance | `economics.reconcile` check `plan_net_pnl_matches_equity_pnl` (`plan_tolerance=Decimal("1")`) | none (report) | Report the parts (funding, fees, open mark, rounding) on existing run dirs; propose tolerance = a + b x notional. Report only. |
| P9 labels, dictionary | `simulation/impact.py` / `B/impact_fit.py` curve labels -> OBSERVATIONAL_PUBLIC_FLOW; doc: total cost ~ size^(1+d); `docs/metric_dictionary.md` every field -> the review's five headings | none | The five headings are NOT in the repo (grep): OWNER to give them. |
| P10 F16/F17 | `alerting.py` (ownership only per R29), `monitoring.py` | none (report) | Report: channel today (none delivers outside the process, per W1 results) and recipient; failure disposition per alarm name (grep every `*_ALARM` / `KILL_SWITCH` / `LIMIT_STATE` ledger event). |

## 15 Oct items (build in order, after Phase 4)

| # | Item | Where | Notes |
|---|---|---|---|
| 1 | Cancel on disconnect, three venues | `resilience.py` / venue adapters (the other session is editing `resilience.py`, `paper_live.py` NOW) | Venue mechanisms (Bybit DCP, Binance countdown cancel-all, OKX cancel-all-after) must be checked against venue docs: needs network, or the owner's confirmation; testnet use needs a yes. |
| 2 | Persistent connection per venue | adapters / `sdk.py` HTTP session | Same files as the other session's work. |
| 3 | Venue max size and price band | `instruments.py` `Instrument`, `oms.py` `validate_order` | Values from venue filters (`contract_master.py`); price band needs a reference price (mark/index). |
| 4 | Venue-fee normaliser (report first) | `fees.py` | Report the three venues' fee representations first. |
| 5 | OKX | REST cross-check: DONE (core 212940f, outer 3c71d13); tier reader: OWNER decision; post-only switch settable: OKX adapter | |
| 6 | v1_19 candidate | new profile = v1_18 + which switches | OWNER names the switches that go ON. |

## Questions only the owner can answer (blocking the item shown)
1. P9: the review's five headings (text).
2. P3: confirm the reading M0 = the signal's maker quote price, Ma = the maker fill price; H0 = the signal's hedge price, H1 at the maker fill, H2 at notification (hedge intent created), H3 at hedge arrival, He = hedge average fill.
3. P4: what "close" means when `close_pairs` is off (only unwinds and the end-of-run open value).
4. Item 6: which switches are ON in v1_19.
5. Item 5: tier reader decision; item 1: venue disconnect-cancel facts (network or testnet needs a yes).
