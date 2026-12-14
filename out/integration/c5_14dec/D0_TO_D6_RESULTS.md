# C5, orders D0 to D6 (14 December)

## Reuse note 1: the rest of the slowdown (D0), written before any code

Searched: every loop over `oms.plans`, `hedge_chains` and `ledger.events`, every write of an order, plan or chain state, the profiles of 14 Dec (early against late in one run).

- EXISTS: `Ledger.recalculate_account_state` and `funding_received_by_venue` (read every event), `RiskEngine._exposure_values` (every plan and every event), `RiskEngine.reconcile`, `OMS.residual_risk_snapshot` (counts over every event), and the loops over every plan in the breaker, the hedge timers, the quote
  checks and the margin step. `Ledger.audit_order_fills` already reads only new events (17 Nov), and `oms.pair_positions` already keeps the pairs' legs (14 Dec): the same pattern is used here.
- CHANGE: the body of each sum stays as it is; it is moved into one function that can start from a kept position. The loops that only look for unfinished plans ask for the list of unfinished plans.
- NEW: functions only. `Ledger._fold_events`, `Ledger._sums`, `Ledger.count_events`; `RiskEngine._exposure_sums`; `OMS.live_plans`, `OMS._plan_settled`, `OMS._plans_with` (one lookup in place of six copies), `OMS._live_chain_plans`, `ledger._checked_total` and `RiskEngine._add_fill` (small helpers of the above). One setting, `oms.running_totals`: absent or `recompute` (today), `incremental`, `check` (both, stops on a
  difference). The marks of `oms.pair_positions` (`_pair_touch`) are used, with a few more places. No class, no file.

## The slowdown test, fixed before any run it judges (D0b)

- **Runs:** Tokyo, idle, one at a time, the calibration part (8 November run 2, seconds 2 to 1370, 22.8 minutes, the same length as the earlier run), seed 41, with `oms.pair_positions=incremental` and `oms.running_totals=incremental`. One run with the requests on the loop, one through the gateway. The same two runs give the
  calibration timings of D3, so no H1 timer is on in them.
- **Cut:** ten equal parts of the run's time.
- **Two numbers per part and run:** (1) the median handling time of a book message that sends no request; (2) for the plain path (a fill of a quote that was never amended), the median time from the start of the fill's message to its hedge request. The wait before the message is taken up is shown beside it and not tested, because it
  depends on how close together the fills come.
- **Test:** Mann-Kendall on the ten medians, one-sided (upward), exact. **PASS = p is 0.05 or more in all four rows.** The medians, the Theil-Sen slope and last part against first part are shown whatever the outcome.
- With four rows, pure chance gives at least one false "trend" in about one campaign in five. If a row fails, the cause is looked for and named first; the run is not simply repeated.
- **Attempt 1** (14 December, pair fix only): NOT passed. The plain path rose from 9.3 to 21.0 ms over the run.

## D0a: the change, its tests and gates (setting off in every profile)

- **What it does:** the account sums, the exposure sums, the counts of ledger rows and the list of unfinished plans are kept and only new rows and touched plans are read. Order lookups look at the unfinished plans first.
- **Same answers:** 12 random sessions of 60 steps (entries, part fills, amended quotes, closes, failed and part-filled hedges, unwinds, late fills, a restart), run three ways: every answer read after every step, and every ledger row, is the same. A second pass forces `check` on every order manager built in 49 test files: 1,923 of them,
  compared at 236,907 points, no difference. 13 tests could not run that way because they use a stand-in order manager or set a plan's state by hand; 8 of those stand-ins were given the new call, no expected value was changed.
- **Cost:** once the sums are kept, a second read reads 0 old rows and looks at 0 finished plans, with 5 or with 20 pairs behind it.
- **Deliberate breaks:** 21 of 22 caught. The last one (a new hedge order does not mark its plan) changes nothing: a plan that gets a hedge is already in the list.
- **Found on the way, not from this work:** the first version of the random test filled an amended quote for more than its size, and the order manager stopped with an "illegal transition" error, with the setting off too. An exchange cannot do that, so the test was corrected.
- **Gates on the final code:** 19 targeted test files: 1,209 passed, 0 failed, 1 skipped, 6 expected failures, after the SDK pages were written again. `test_core_hedge_scenarios.py`: 182 tests. v1_18, 3 hours: 26 of 26 files the same. G0 PASS (32 pass, 0 fail). **Not run:** the full suite, G1, G3.
