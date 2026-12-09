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
| A: internal latency | host processing charged at 1 and 5 ms per order | `p1`, `p5` (this folder's `run_processing.sh`) | RUNNING (Mac) |
| A': network one way | Binance entry 1 / 5 / 10 ms | `entry_delay_8dec` | done |
| B: venue selection and execution | plan chooser enforce, `enforce_scope plan` | Step 8b enforce, Step 8a thin book | done on 29/30 Oct (no like-for-like gain); three-venue day pending |
| C: market-state-aware | S1 adaptive speed | S3 adaptive arms | done: no gain (margin-table confound in two windows) |
| D: combined (user 9 Dec: "run Test D after Test A finishes") | C (S1 adaptive enforce) + B (plan chooser enforce, `enforce_scope plan`, caps 2/5/15, chunks 1/2, weights ASSUMED, `unknown_term_bps` 5) + processing 1 ms (`dp1`) or 5 ms (`dp5`). dp5 − p5 = B+C; dp1 − p5 = all three | `run_test_d.sh` (tree4 = outer b10df72 / core e27b510: the plan chooser needs the 9 Dec route_fallback fix); smoke of 2 minutes: settings accepted, rc 0 | QUEUED behind Test A |
