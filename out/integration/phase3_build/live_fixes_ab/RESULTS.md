# Live-session fixes (a) and (b) (owner 23 Nov, "Yes, start (a) and (b)"): results

Build and test only: no testnet run, no VM copy, no commit. Testnet (`venue_testnet` with venue adapters) only: internal paper with the queue simulator and every replay take none of the new paths (identity below). v1_18 is unchanged (f2f2f096).

Backups:
- `crypto_MFT_arb_platform/_backups/restart_reconcile_a_20261123_035747/`
- `crypto_MFT_arb_platform/_backups/signal_cancel_b_20261123_040242/`

## (a) A restarted live session finds and manages a quote a killed one left
- **Found while building:**
  - the live session had NO plan store, so a restart began with no plans;
  - `OMS.reconcile_account_after_restart` had no caller ("no caller before the live runtime restarts anything").
- **Plan store** (`paper_live.LivePaperSession`):
  - a testnet session keeps its plans in `<--output-dir>/plan_store.sqlite`, or `--plan-store PATH`;
  - it sits outside the session folder because the recorder refuses an existing session folder, so a restart needs a new `--session-id`;
  - a restart with the same output root reloads the killed session's open plans, which start "unreconciled".
- **New risk held from construction:** `OMS.hold_new_risk_until_restart_reconciled` closes the restart gate before the feed starts, with a `restart_reconciliation_pending` marker. Every new-risk entry goes through `_new_risk_hold` (arb `execute` and `execute_quote`).
- **Reconciliation, once, when every book is first valid** (a missed maker fill's hedge needs the hedge book): `reconcile_account_after_restart(adapters, now, books)`.
  - A quote the venue still holds is adopted into its plan; the new session manages it (validity or its lifetime can end it).
  - A venue order no plan knows is flagged and holds new risk; it is never cancelled here.
  - A fetch that fails keeps the gate closed.
- **Records:**
  - the paper row `RESTART_RECONCILIATION` (local file) holds the report;
  - the summary and the printed testnet summary (`restart_reconciliation`) hold counts only: plan store path, ran, gate_open, recovered open plans, venues fetched, since basis, gap hours, problem counts by kind.
- **Plan-store write cost** (`synchronous=FULL`): p50 0.15 ms, p99 0.45 ms, max 1.19 ms over 300 saves on the Mac's SSD. The VM's EBS disk is NOT measured.
- **Tests** (`tests/test_paper_queue_sim.py::RestartReconciliationAtStart`, 4, fake venues):
  - the store sits at the output root and new risk is held until the reconciliation (a clean account opens the gate);
  - today's rule: a CANCELLED order no plan knows keeps new risk held;
  - a restarted session (new session id) reloads the killed session's resting quote, adopts it with no second order, and can withdraw it;
  - an internal paper session builds no store and holds nothing.
- **NOT verified:**
  - **on Bybit:** the 23 Nov drill showed Bybit's ACCOUNT_SNAPSHOT returning 0 of 6 orders it had just cancelled. Bybit's v5 docs say closed orders reach `/v5/order/history` asynchronously ("may delay"), and a zero-fill cancelled order is kept 24 h. So on Bybit a plan whose order ended while the session was down may not be matched (it stays unreconciled and holds new risk: conservative). A candidate fix, reading `/v5/order/realtime` with `openOnly=1` (the last 500 closed orders), is NOT built; checking it needs a read-only testnet call (owner's yes);
  - on a real restart (no testnet run).
- **Owner decision:** with an empty store, an order on the account within the 24 h lookback that the platform did not place (for example the drill's 6 cancelled Binance orders) holds new risk until it is 24 h old: today's rule, kept. The alternative: only open unknown orders and executions for unknown orders hold, and closed unfilled ones are reported only.

## (b) SIGINT / SIGTERM cancel the resting quotes before the session exits
- **Found while building:** the run-length stop did not cancel quotes explicitly either. `enter_flatten` stops new entries and asks strategies to force-exit; `ArbSessionStrategy` has no `force_exit`, so resting quotes ended only by their 15 s lifetime (or validity).
- **Now, for a testnet session** (`LivePaperSession.request_graceful_stop`, `_begin_shutdown`, `_stop_steps`):
  - the first signal flattens as before;
  - it cancels every resting post-only quote, opening and closing (`OMS.cancel_quotes_for_shutdown`: the kill-switch sweep that keeps non-post-only hedges and unwinds, which finish);
  - it drains, keeping the loop running (the OMS keeps querying and re-sending owed cancels) until no post-only quote is live and no cancel is owed, or `--flatten-lead-seconds` (20 s) passes;
  - it then stops and reads each venue's open orders (read-only, counts only) into the summary (`shutdown`).
  - A second signal stops at once (the operator's override). SIGKILL cannot be caught: that is what (a) covers.
  - The run-length bound now also cancels the quotes explicitly at the flatten lead (the feed still stops itself at the run length).
- **Internal paper:** `request_graceful_stop` stops at once, as before, and the CLI passes the new handler only for a testnet session, so the internal paper call is exactly the old one.
- **Tests** (`tests/test_paper_queue_sim.py::GracefulStopCancelsQuotes`, 5, fake venues):
  - a signal cancels the resting quote, drains, then stops;
  - a quote the venue will not cancel is waited on until the bound, then reported (OMS and venue both show 1);
  - a second signal stops at once;
  - the run-length bound cancels the quotes explicitly;
  - an internal paper session stops at once as before.
- **NOT verified** on a real testnet session (no run).

## Gates
| Gate | Result |
|---|---|
| Related suites (live feed, paper, OMS amend, restart resilience, failure injection, status poll) | 481 passed + the 3 status-poll tests after the CLI fix; the two edited files 52 passed |
| G1, first run | 94 against 93: ONE new failure, `test_live_feed_a9::RecorderWriteTimerAndTradeArrival::test_the_paper_row_carries_the_write_time_of_its_event`. Its hand-built stand-in for the paper session lacked the new `restart_reconcile` attribute that `_on_event` now reads. Fixed in the test (the stand-in gets `restart_reconcile=False`, as every real internal paper session has); production code unchanged. |
| G1, rerun after the fix | **UNCHANGED** (93: 92 failed + 1 error; 4,150 passed = 4,141 + 9 new), 928 s; `g1_rerun.log`, `g1_rerun_compare.txt` |
| 3-hour switch-off identity, v1_18 from the frozen snapshot against `cancel_owed/runs/v118_off_3h` | **26/26 equal** (`runs/compare_off_3h.json`): replays unchanged |
