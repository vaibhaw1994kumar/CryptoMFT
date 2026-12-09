# Fill-to-hedge pipeline: where the delay is, and what it costs (9 Dec 2026)

User, 9 Dec (a pasted plan): first find where the fill-to-hedge delay occurs ("don't assume the entire problem is network latency"), then compare Baseline and Tests A (internal latency), B (venue selection and execution), C (market-state-aware hedge policy) and D (combined) on the same recordings, measuring net P&L after fees, hedge slippage, p95/p99 fill-to-hedge latency, residual exposure and worst-case losses.

All figures EXPLORATORY: simulated fills, recorded books. No mainnet order has been sent, so no figure here is a live measurement.

## Reuse note (written before any run)

- EXISTS:
  - Host time of the hedge path: `operations.hedge_path_timing` (stage `hedge_fill_to_submit_ns`, OMS `_hedge_open_chain` to the first HEDGE_SUBMIT in `_hedge_try_dispatch`), measured in Step 13c (`step13c/STEP13C_RESULTS.md`).
  - Host processing time IN the simulation: `batch_backtest session --processing-strategy-ms / --processing-risk-ms` (`simulation/timing.py` `processing_ns`, owner 12 Nov): a constant the router adds to every order it sends (quotes, cancels and hedges). Every replay so far left it at 0, so the measured host time has never been charged.
  - Network one-way to the venue: `timing.overrides_ms` (8 Dec) and the 1/5/10 ms entry-delay runs (`entry_delay_8dec/RESULTS.md`).
  - Cost attribution per hedge: `tie_order_8dec/tie_measure.py` (touch move during the delay against the walk through depth).
  - Test B: the plan chooser (`execution.hedge.plan_choice` shadow/enforce, `enforce_scope plan`), the route map and venue selector (`ems/venue_selector.py`), Steps 7, 8a, 8b.
  - Test C: the speed controller S1 (`sor.parent.algo.adaptive`, S3), `arb.entry_hedge_depth_check refuse_short` and `arb.entry_size_rule hedge_cap` (in v1_20), the cost estimate (`execution.hedge.cost_estimate`, record only).
  - Item 5 (exposure limits and escalation): residual policy (`max_residual_age`, unwind attempts, aggressive unwind band), breaker, kill switch, unknown-state reconciliation, `oms.unwind_leave_closable` (on in v1_20 since 9 Dec).
  - Run wrappers: `speed_s3/queue_mac.sh` and `run_speed.sh` (the S3 twap parent, four Mac windows), `step8b/summarize.py`.
- CHANGE: none in `src/`.
- NEW: this folder: run wrappers (no logic) and a read-only profile reader.

## The five proposals against what exists

| Proposal | What exists | State |
|---|---|---|
| 1. Cut internal processing on the fill-to-hedge path | Stage timer `hedge_fill_to_submit_ns` (13c): 5.12 ms median, 13.3 ms largest of 84 on the Tokyo host, v1_20 base. The record switches add 7 to 19 ms (off in v1_20). | Attribution by step: the profile below. The replay has never charged this time (`processing_ms` 0): Test A below charges it. |
| 2. Route to the best expected net cost across venues | Venue selector, route map, plan chooser (cost, tail, residual, deadline terms; enforce sends the plan's pieces and chunks since 8 Dec). | Steps 8a/8b: no like-for-like cost gain on 29/30 Oct, where Binance is the only hedge venue; one 30 Oct thin-book window was 65.8 USDT cheaper under enforce. The three-venue day (3 Dec) is in the Tokyo requeue. The cost inputs are ASSUMED and the cost table is INSUFFICIENT (Step 6). |
| 3. Hedge now against wait, from market state; stop new exposure if the hedge cannot be done in budget | v1_20: `arb.entry_hedge_depth_check refuse_short` (no entry when the hedge book is too thin), `arb.entry_size_rule hedge_cap` (entry sized to hedgeable depth); the hedge never waits (capped IOC at once, retries, then unwind); breaker and kill switch stop new exposure. S1 speed controller for parents. | S3: no speed arm beats twap. A "wait briefly" hedge rule does not exist and is not recommended on this evidence (every touch move seen after a fill was adverse). |
| 4. Feed predicted hedge cost into quote selection | The edge is computed at the hedgeable size (`arb.edge_size final`); the cost estimate at decision is recorded (`cost_records.estimate_at_decision`, `execution.hedge.cost_estimate` record), not used. | Not built: the only fitted table predicts 0.0 bps at p50/p95 in every cell and its held-out cells are INSUFFICIENT (Step 6). A predictor that says 0 cannot change a quote. |
| 5. Hard exposure limits, deadline, tested escalation, reconcile before retry | Residual bound and age, unwind attempts and band, breaker, latched kill switch, unknown-state query before any retry (the reducer), duplicate-fill suppression, `oms.unwind_leave_closable` and `oms.residual_events_on_change` (on in v1_20 since 9 Dec). | Built and drilled (Step 2 fault arms; Step 10 testnet restart-reconcile PASS). |

## Baseline and Tests A to D on the same recordings

Same parent and windows as S3 (v1_22 TEST, USD 500k TWAP, 29 and 30 Oct w1 and w2), so every test is a difference against one baseline, bootstrapped over windows.

| Test | Change | Arms | State |
|---|---|---|---|
| Baseline | today's pipeline, host processing 0 (not charged), Binance entry 5 ms (ASSUMED) | S3 `twap` | done (S3) |
| A: internal latency | host processing charged at 1 and 5 ms per order | `p1`, `p5` (this folder's `run_processing.sh`) | DONE: −3.00 / −3.17 USDT over four windows, mostly quote timing (section Test A) |
| A': network one way | Binance entry 1 / 5 / 10 ms | `entry_delay_8dec` | done |
| B: venue selection and execution | plan chooser enforce, `enforce_scope plan` | Step 8b enforce, Step 8a thin book | done on 29/30 Oct (no like-for-like gain); three-venue day pending |
| C: market-state-aware | S1 adaptive speed | S3 adaptive arms | done: no gain (margin-table confound in two windows) |
| D: combined (user 9 Dec: "run Test D after Test A finishes") | C (S1 adaptive enforce) + B (plan chooser enforce, `enforce_scope plan`, caps 2/5/15, chunks 1/2, weights ASSUMED, `unknown_term_bps` 5) + processing 1 ms (`dp1`) or 5 ms (`dp5`). dp5 − p5 = B+C; dp1 − p5 = all three | `run_test_d.sh` (tree4 = outer b10df72 / core e27b510: the plan chooser needs the 9 Dec route_fallback fix); smoke of 2 minutes: settings accepted, rc 0 | RUNNING (started when Test A ended) |

## Where the hedge-path time goes (cProfile, 30 Oct w2, S3 twap parent, v1_22 TEST, tree3)

The 13c stage timer (`hedge_fill_to_submit_ns`) runs from the maker fill's hedge chain opening (`oms._hedge_open_chain`) to `HEDGE_SUBMIT` in `oms._hedge_try_dispatch`. Measured on the Tokyo host it is 5.12 ms at the median. Here the same window is broken down under cProfile on the Mac, with 969 hedge chains. cProfile inflates the absolute times (7.4 ms per hedge here), so read the SHARES. File: `profile_30_w2_twap_breakdown.json`.

| Part of the window | ms per hedge under cProfile | Share | Runs in a live session? |
|---|---|---|---|
| Execution layer, `chain_opened` (open the hedge intent) | 3.00 | 40% | the intent: yes. Its evidence: NO (below) |
| Execution layer, `hedge_child` (journal the child) | 2.84 | 38% | the same |
| ... of which the routing evidence, `session_replay._routing_evidence` → `VenueState.depth_quality`, computed twice per hedge | 5.64 | **76%** | **NO.** Only the replay attaches it (`session_replay.py:715`, when depth_quality or an impact curve is set; v1_20 sets depth_quality). Paper and live never do. It is observation only: it is journalled with the intent and decides nothing |
| `_hedge_cap_value` (size-aware cap: `orderbook.reach` walks the book) | 1.00 | 14% | yes |
| Everything else (touch read, state moves, ledger rows, checks) | 0.58 | 8% | yes (ledger rows: yes, written live too) |

Reading:
1. The delay is not the network and not the strategy. About three quarters of what 13c timed is the replay's own observation work: depth-quality evidence journalled with each hedge intent and child. A live session does not do it.
2. What a live session does do on this path is about a quarter: the size-aware cap's book walk (about 14%) and the bookkeeping (about 8%). On the 13c Tokyo figure that is roughly 5.12 × 0.24 ≈ 1.2 ms. This is an ESTIMATE from cProfile shares, which inflate pure-Python loops unevenly.
3. Check, running: v1_20, 29 Oct full day (the 13c arguments), with and without the evidence provider, both at once on the Mac (`run_evidence_ab.sh`, `noev_timing.py`). The ratio of the two hedge-path medians replaces the cProfile share.
4. Consequence for the replays: the record switches measured in 13c (fbc, est, plan) add 7 to 19 ms. Their cost too may sit partly in replay-only observation; not checked.
5. Consequence for Test A: its 5 ms arm charges the replay-host figure, which overstates the live path; the 1 ms arm is close to the live estimate.

## Test A: our processing time charged (run 9 Dec, tree3 = outer e7a8520 / core ee73028)

Same four windows and parent as Baseline (the S3 twap runs: v1_22 TEST, USD 500k TWAP, 12 slices, behind_ioc; Bybit maker buys, Binance IOC sell hedges; latency preset tokyo_host_measured; Binance entry 5 ms ASSUMED). Test A adds `--processing-strategy-ms 1` (p1) or `5` (p5). That setting (before today's `ioc` key) charges the SAME constant to EVERY order: quotes, cancels and hedges. Net P&L is `consolidated.strategy_equity_pnl` (RECONCILED in every run); it is the cost of buying the parent, with simulated fills, not a strategy P&L. EXPLORATORY. File: `test_a_summary.json`.

| Window | Arm | Net P&L (USDT) | vs base | Pairs | Pair net, qty-weighted (bps) | Pair net p1 (bps) | Worst pair (USDT) | Not fully hedged | Fill to first hedge fill p50 / p95 / p99 (ms) | Max unhedged (ms) |
|---|---|---|---|---|---|---|---|---|---|---|
| 29 Oct w1 | base | -188.65 |  | 540 | -3.749 | -7.69 | -75.27 | 11 | 4.0 / 10.7 / 15.8 | 23.7 |
| 29 Oct w1 | p1 | -188.63 | +0.02 | 533 | -3.748 | -7.69 | -75.27 | 11 | 5.0 / 11.7 / 16.8 | 24.7 |
| 29 Oct w1 | p5 | -188.63 | +0.02 | 533 | -3.746 | -7.69 | -75.27 | 11 | 9.0 / 15.7 / 20.8 | 28.7 |
| 29 Oct w2 | base | -217.43 |  | 595 | -4.302 | -15.59 | -23.04 | 4 | 4.0 / 10.9 / 15.8 | 23.7 |
| 29 Oct w2 | p1 | -217.43 | -0.00 | 595 | -4.302 | -15.59 | -23.04 | 4 | 5.0 / 11.9 / 16.8 | 24.7 |
| 29 Oct w2 | p5 | -217.55 | -0.12 | 595 | -4.304 | -15.59 | -23.04 | 4 | 9.0 / 15.9 / 20.8 | 28.7 |
| 30 Oct w1 | base | -14.07 |  | 131 | 0.353 | -0.64 | -0.54 | 0 | 4.0 / 10.7 / 21.4 | 23.7 |
| 30 Oct w1 | p1 | -14.07 | +0.00 | 131 | 0.353 | -0.64 | -0.54 | 0 | 5.0 / 11.7 / 22.4 | 24.7 |
| 30 Oct w1 | p5 | -14.07 | -0.00 | 131 | 0.353 | -0.64 | -0.54 | 0 | 9.0 / 15.7 / 26.4 | 28.7 |
| 30 Oct w2 | base | -316.81 |  | 970 | -4.249 | -15.06 | -10.53 | 9 | 3.9 / 11.8 / 17.6 | 24.2 |
| 30 Oct w2 | p1 | -319.83 | -3.02 | 970 | -4.310 | -15.06 | -11.35 | 9 | 4.9 / 12.8 / 18.6 | 25.2 |
| 30 Oct w2 | p5 | -319.88 | -3.06 | 970 | -4.319 | -15.06 | -11.35 | 9 | 8.9 / 16.8 / 22.6 | 29.2 |

Over the four windows: p1 -3.00 USDT, p5 -3.16 USDT against base.

Reading:
1. **The hedge path:** fill to first hedge fill moves by exactly the setting at every percentile (median 4.0 → 5.0 → 9.0 ms), and the longest unhedged interval by the same amount. The hedge price barely moves: the qty-weighted pair net changes by at most 0.07 bps.
2. **Net P&L:** p5 costs 3.17 USDT over four hours of buying USD 500k each, and p1 3.00. Almost all of it is 30 Oct w2 (−3.02 / −3.07). It is not proportional to the delay, so most of it does not come from the hedge waiting longer.
3. **Why p1 already costs as much as p5:** the setting also delays every QUOTE and cancel by the same amount. In 29 Oct w1 the pairs fall from 540 to 533 at 1 ms and at 5 ms: the maker side fills differently. In 30 Oct w2 the worst pair moves from −10.53 to −11.35 USDT in both arms. So Test A measures quote timing and hedge timing together. This is why today's v1_20 change charges the hedge path (`ioc`) and the quote path (`strategy`) separately.
4. **Worst case and residual:** pair net p1 and the pairs not fully hedged are unchanged in every window. The worst pair is unchanged except 30 Oct w2 (above).
5. **What to charge:** the profile above puts the live hedge path near 1.2 ms (to be confirmed by the evidence on/off timing), so p1 is the closer arm and p5 is pessimistic. Both cost about the same here.
6. **Bootstrap:** not run. Four windows and differences of a few USDT, of one sign only in one window: an interval would not say more than the table.
