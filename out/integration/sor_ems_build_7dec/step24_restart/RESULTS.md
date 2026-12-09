# Step 2.4: kill and restart inside a replay (10 Dec 2026)

Owner, 10 Dec: **"yes build 13a and 2.4 as proposed"**. Opt-in only: the CLI flag `batch_backtest session --restart-at`. No profile can set it.

The run: `run.sh` on a frozen copy of the uncommitted source (later committed unchanged).
- Data: 29 Oct, first 60 minutes, v1_22 (a TEST profile).
- Strategy: one TWAP parent, USD 100k, 6 slices over 900 s, lookback 300 s. This is the 13a smoke's parent.
- Fills are simulated.
- EXPLORATORY: mechanics only, not a P&L figure.

Other files:
- `summary.json`: every arm's restart report.
- `join_check.py` / `join_check.json`: the ledger split and join.
- The output folders stay on disk and are not committed (60 MB).

## What a kill does

| Point (`--restart-at <point>:N`) | Where the process dies, at the N-th maker (post-only) order |
|---|---|
| `before_send` | The OMS built the order and the plan store has it as DISPATCHED. The venue never gets it. |
| `after_send` | The venue has the order. Every other arrival of that router step reaches its venue too. No report of the step is delivered (checked: the killed order's answer was still waiting). |
| `fill_before_hedge` | The venue filled the order (counted per fill report). The report is not delivered, so the first process sends no hedge for it. |

What dies with the process:
- the router, with its reports on the way and its requests not yet sent;
- the timers;
- the strategy;
- the session.

What survives:
- the simulated venues (orders, fills, positions);
- the plan store (sqlite in the run folder);
- the recorded feed.

Requests already on the wire reach their venue at the kill, and their answers are lost (ASSUMED). The new process starts as follows:
1. It is built with the same settings and the plan store, over the same venues, feeder and clock.
2. Its books are the old books copied (ASSUMED: the snapshot on reconnect).
3. It holds new risk.
4. It calls `OMS.reconcile_account_after_restart`. That function reads each venue's own account (`QueueAwareVenueAdapter.account_snapshot`, built from the venue's own order, execution and position records).

The event in hand at the kill:
- A book event goes to the new process if the dead process's book had not applied it.
- A trade goes to the new process if the kill came in the feeder's first time step.
- Without this, a dropped Binance diff left the copied book in GAP_DETECTED and every slice was refused (found on the first debug run, fixed).

## Results

| Arm | SOL bought (BYBIT) | Parent opened / ended (last process) | Orders sent | Duplicate ids | Gate at end | Resting at the venue at end |
|---|---|---|---|---|---|---|
| none (no flag) | 997.4 | 1 / 1 | 121 | n/a | n/a | n/a |
| never (store, no kill) | 997.4 | 1 / 1 | 121 | 0 | n/a | 0 |
| before_send:3 (10:07:02) | 331.7 | 1 / 0, expired | 63 | 0 | **closed** (plan_unreconciled; 182 decisions held) | 0 |
| after_send:3 (10:07:02) | **1329.3** | 1 / 1 | 266 | 0 | open | **1** (the killed order) |
| fill_before_hedge:3 (10:01:58) | **1046.9** | 1 / 1 | 127 | 0 | open | **2** |
| fill_before_hedge:20 (10:02:22) | **1069.3** | 1 / 1 | 127 | 0 | open | **2** |
| before_send:20, after_send:20 | 997.4 | 1 / 1 | 121 | 0 | n/a | 0 |

The N=20 points for before_send and after_send were never reached: the parent sends 7 post-only orders in the hour. Those two runs equal `never` (same fills).

`none` and `never` are identical on all output files except the manifest (it gains the `_restart` block) and the run record. So the plan store alone changes nothing.

### Held in every killed arm
- **No duplicate client order id** was sent to any venue.
- **Fills booked once:** every order's booked fill equals the venue's cumulative fill.
- **Position = sum of executions:** the last process's ledger position equals the venue's position (the signed sum of every fill), on both venues.
- **The hedge went out once for the recovered fill:** the recovered plan's hedge fill equals its maker fill. fill_before_hedge:3: 49.8 / 49.8 in 3 hedge orders. fill_before_hedge:20: 72.3 / 72.3 in 19. Its residual is 0.
- **Ledger split:** each killed process's ledger and economics are in `restart_process1/`.
  - before_send:3 and after_send:3: the first process's 183 economic events equal the uninterrupted run's events up to the kill, exactly.
  - fill_before_hedge: the uninterrupted run has more events up to the kill, and only these: the maker fill reports the kill dropped (3 and 2), plus, at :3, the 4 hedge fills and fees the uninterrupted run made from them. The first process has nothing the uninterrupted run lacks.
- **Ledger join:** at the restart, the second process re-books every order of the first from the plan store, as one aggregate fill per order (the first booked each increment, under other idempotency keys). So the join is checked per order. For every order of the first process, the second books the same total quantity, cash and fee. The one exception is the order whose fill reports were dropped (fill_before_hedge): there the second books the venue's full fill, which the first never received. The joined ledger is the second process's ledger. Naively concatenating the two files double-counts, so don't.

### FINDINGS (for the owner; nothing changed for them)
1. **The SOR parent restarts from zero: over-execution.**
   - The parent's progress (volume done, slices, schedule) lives in the session and the layer, not in the plan store.
   - The new process waits the lookback again, then opens the parent with its FULL target.
   - after_send:3 bought 1329.3 SOL against a 997.4 target (+331.9 = what the first process had done). fill_before_hedge:3 bought 1046.9 (+49.5). fill_before_hedge:20 bought 1069.3 (+71.9).
   - A live restart mid-parent would do the same.
   - Fix options (owner's choice): persist the parent's progress in the plan store; or on restart, reduce the target by what the store's closed plans of that parent filled.
2. **Recovered resting maker orders are left at the venue.**
   - after_send:3: the killed order's plan was reconciled as live (RESTART_PLAN_RECONCILED_LIVE). The plan ends CLOSED with no fill, but the order stays resting at the venue to the end of the run.
   - fill_before_hedge: two orders were left resting, one of them partly filled.
   - The uninterrupted run leaves none.
   - The new process knows the order ids but does not cancel or age them: their resting-life timers died with the first process.
   - Any later fill on them would arrive on a closed plan. None did in the hour.
3. **An order the venue never saw keeps new risk held to the end.**
   - before_send:3: the store has the order DISPATCHED, and the venue has no trace of it.
   - The reconciliation reports `plan_unreconciled`, and the gate stays closed for the rest of the run (182 decisions held). The parent expired with 331.7 of 997.4 done.
   - The plan itself is closed, but the problem never clears.
   - Live, an order sent while the process died would show the same.
   - Fix options (owner's choice): the reconciliation treats a DISPATCHED order with no venue trace after a wait as never placed; or an operator reset.

## Tests (written first)
`tests/test_restart_resilience.py`:
- `ReplayRestartStep24`, by hand:
  - one execution per cumulative-fill increase, priced from the two averages (1 @ 100, then 3 @ 101 average gives 2 @ 101.5);
  - the account snapshot's orders (changed since, or still open), its executions (since) and its position (all time, signed by side);
  - the `--restart-at` setting.
- `ReplayRestartDriverStep24`: the synthetic one-fill stream of `test_session_replay` (v1_9, size 1). The cases:
  - uninterrupted;
  - fill_before_hedge:1 and after_send:1: the fill is booked once, one hedge, positions equal to the venue's;
  - before_send:1: finding 3 pinned as today's behaviour;
  - a used plan store is refused.

## Fix of finding 1: resume the parent after a restart (owner 10 Dec: "Parent over-execution", then "Resume the parent", "go with your recommendation, accelerate and close")

### Reuse note (written before any code)
- EXISTS:
  - Parent open and registration: `ExecutionLayer._open_parent` (ems/layer.py). Intent ids are minted by `ExecutionLayer._create` from a per-signal counter, so the desk parent is `sig0-P1` in every process.
  - The plan-to-parent link: `IntentObserver.plan_parent`, in memory only. The parent's schedule, slices and sends are session fields (`_sor_*`) plus observer fields, also in memory.
  - Durable rows of a session: `ParentPlanStore.save_stop` / `load_stops` (the `session_stops` table: one row per name with a JSON payload; used today by the kill switch and the breaker).
  - The restart check: `OMS.hold_new_risk_until_restart_reconciled` and `OMS.reconcile_account_after_restart`. After the check, the restored plans' fills are the venue's.
  - A slice's plan carries its parent in its opportunity id: `sor-<parent id>-slice<k>-send<n>` (`TradingSession._sor_slice`).
  - Found by: grep of `parent_of_plan`, `plan_parent`, `save_stop`, `open_intent`, `_create` and `opportunity_id=f"sor-` in core.
- CHANGE:
  - `ems/layer.py`: `_create` takes an optional `intent_id` (absent = minted as today). The registration tail of `_open_parent` (admission info, priority, parent hold) moves into one helper, called by `_open_parent` (same order, same effect) and by the resume.
  - `session.py`:
    - The new switch `sor.resume_after_restart` (bool, absent = false) is checked at start. It needs a plan store and an algo on every parent (a slice's plan is found by its opportunity id).
    - `_sor_step` saves a parent's row in `session_stops` (`sor_parent:<name>`) when its state or amend changes.
    - On the first step after the restart check, `_sor_step` resumes each saved parent instead of starting it again. Until the restart check has run, it holds every parent (no fresh open).
  - `config_schema.py`: `sor.resume_after_restart`.
- NEW (functions inside existing modules; no new file, no new class, no new table):
  - `ExecutionLayer.parent_record(parent_id)`: the parent's intent record plus its admission info, priority and hold flag (JSON).
  - `ExecutionLayer.resume_parent(record, filled_qty, now)`: re-creates the parent under its saved id and creation time, re-registers it, books `filled_qty` through `note_filled`, and moves the id counter past it.
  - `ExecutionLayer._parent_register(...)`: the shared registration tail of `_open_parent`.
  - `TradingSession._sor_persist(now)`, `_sor_resume_all(now)` and `_sor_resume_one(payload, now)`.
  - `IntentObserver.resume_increment(parent_id, plan, order, now)`: a restored parent order still live at the venue becomes an increment of the resumed parent again (its rest is working; later fills roll up). Added after the first rerun (below) showed the gap, test first.
  - `session.sor_resume_problem(sor, plan_store)`: the setting's rules, a pure function beside `sor_parents_problem` (added while writing the tests, before the code).
- The amount done after a restart comes from the restored plans after the restart check (venue truth): the increment children of the plans whose opportunity id starts `sor-<parent id>-`. It never comes from a saved counter, which would miss the fills whose reports the kill dropped.
- Not in this fix: finding 2 (restored resting orders are not cancelled) and finding 3 (an order the venue never saw holds new risk). `PARENT_RESUMED` records how many restored orders may still be live.

### Tests (written first)
`tests/test_restart_resilience.py`, class `ParentResumeAfterRestartTests`, 6 hand-calculated tests:
- the layer's parent record and resume: same id `sig0-P1`, size, creation time, deadline, purpose and algo; 40 of 150 done leaves a hold of 110 on each leg; the next parent minted is `sig0-P2`; all done gives DONE;
- saved at open, resumed from the venue's fills: 6879.4 on 12 TWAP slices; restored plans with 30.0 and 12.5 maker fills give done = 42.5 (hedges and another strategy's plan not counted); same schedule and start; sends 2, last slice 2; no PARENT_OPENED in process 2;
- a restored live parent order (50.0, 5.0 filled) gives done 35.0 and working 45.0; a later venue fill to 20.0 gives the parent 50.0, with the 5.0 not counted twice;
- nothing opens while the restart check is pending; a parent saved as expired stays expired (PARENT_NOT_RESUMED); no saved row means it starts as before;
- the setting's rules (bool; needs a plan store; every parent needs an algo);
- the key passes the config schema, and no profile sets it.

### Rerun (`out/integration/sor_ems_build_7dec/step24_resume/`; 29 Oct, 60 min, v1_22 TEST profile, the same TWAP parent; EXPLORATORY: mechanics only, not a P&L figure)
`run.sh` is the wrapper, `check.py` the results reader, `summary.json` its output. The first build's runs are kept in `first_build/`.

| Arm (switch on unless said) | Parent total, SOL (target 997.4) | Before the fix | Duplicate ids | Booked = venue | Ledger = venue position |
|---|---|---|---|---|---|
| never, switch off | 997.4 | 997.4 | none | yes | yes |
| never, switch on | 997.4 | – | none | yes | yes |
| after_send:3 | **997.4** | 1329.3 | none | yes | yes |
| fill_before_hedge:3 | **997.4** | 1046.9 | none | yes | yes |
| fill_before_hedge:20 | **997.4** | 1069.3 | none | yes | yes |
| before_send:3 | 331.7 (held: finding 3) | 331.7 | none | yes | yes |

- The killed arms each show one PARENT_RESUMED and no second PARENT_OPENED. The parent ends DONE at 997.4 in the last process, and no venue order is left open at the end.
- Identity with the switch off: never (switch off) equals the earlier `step24_restart/never` on all 31 files compared.
- Switch on, no kill: equals switch off except two files: the plan store, which holds the parent's row, and the settings hash in the manifest.
- First build: it did not re-register restored live orders. fill_before_hedge:3 and :20 then bought 1109.9 and 1087.4. The slice order resting at the kill was restored live and filled on to 162.3, and the resumed parent never counted those fills. `resume_increment` fixed it; the runs in `first_build/` show the gap.
- before_send:3 is still held by finding 3: the order the venue never saw keeps `plan_unreconciled`, and the gate stays closed. The coordinator session is fixing findings 2 and 3 in its own batch.
- Side effect: with resume on, the parent's expiry also cancels the restored resting maker orders (they are its plans again). So finding 2 does not show in these arms.

### Combined rerun: all three switches on (`step24_resume/all_on/`; rebased onto core 25015f2 / outer 18416b1; 29 Oct, 25 min on the owner's "cut short the replays", v1_22, the same parent; EXPLORATORY)
On: `sor.resume_after_restart`, `oms.restart_adopt_resting_orders` and `oms.restart_never_placed_after_s 2`. `never_off` has all three off.

| Arm | Parent total, SOL (target 997.4) | Gate open at end | Venue orders open at end | Duplicate ids | Booked = venue, ledger = venue position |
|---|---|---|---|---|---|
| never, all off | 997.4 | yes | none | none | yes |
| never, all on | 997.4 | yes | none | none | yes |
| after_send:3 | **997.4** | yes | none | none | yes |
| fill_before_hedge:3 | **997.4** | yes | none | none | yes |
| fill_before_hedge:20 | **997.4** | yes | none | none | yes |
| before_send:3 | **997.4** (was held at 331.7) | yes | none | none | yes |

- Each killed arm resumes the parent once (PARENT_RESUMED, no second PARENT_OPENED). It ends DONE at 997.4, with no new risk held.
- All on with no kill equals all off, except the plan store (the parent's row) and the settings hash.
- The coordinator's four notes on the combined fix:
  - Its `parent_of_plan` entries (with adopt on) carry the same parent id as the resume. It is one dict, so there is no double entry.
  - Adopted orders' later fills roll up into the parent through `resume_increment`.
  - Sends carry on from the plan ids. The test asserts sends 2 after slice2-send2, and no arm logged a second open or a sent-but-not-sent slice.
  - This combined run is the check.
- The 60-minute all-on runs were stopped after about 3 minutes and relaunched at 25 minutes. Their partial outputs are in `step24_resume/stopped_all_on_60min/` (not results).

## Restart fixes (10 Dec)

Owner, 10 Dec: "fix the three restart defects". Coordinator, same day: finding 1 (the SOR parent restarts from zero) is DROPPED here. The owner chose another design ("resume the parent"), which another session has built and will commit after this one, so nothing about the parent's opening, target, deadline or the layer is touched here. Findings 2 and 3 are fixed behind their own switches. Each is absent = off in every profile, so today's behaviour is unchanged: v1_20 is pinned and runs with a plan store live.

### Reuse note (written before any code)

How I searched:
- grep over `src/crypto_stat_arb/` and `src/new_backtest/` for `restart`, `reconcile_account_after_restart`, `_restart_unreconciled`, `_lifetime_deadlines`, `order_lifetime_ns`, `parent_child_lifetime_ns`, `parent_of_plan`, `_report_deadlines`, `_watch_order`, `query_order` and `order unknown to venue`;
- `config.py` and `config_schema.py` for existing restart or plan-store keys (none exist; the only restart setting, `OMS.restart_default_lookback_ns`, is a constant);
- the Step 2.4 run folders' plan stores (`restart_plans.sqlite`), to see what each recovered order went through.

What the stores show (it changes finding 2):
- In the new process the recovered parent children are NOT parent children. `OMS.parent_of_plan` (the observer's `plan_parent`) starts empty.
- So the strategy's S0 repricing treats them as arb quotes and amends them. Evidence: fill_before_hedge_3 has e7302fec AMEND_REQUESTED at the kill time, then 4099ce7d amended again. after_send_3 has a1473ee3 amended 142 ms after the restart.
- Their resting life is `order_lifetime_ns`, not the parent child's. With the order acknowledged in the store, or the venue reporting a fill, nothing arms it at all.
- The ids "resting at the venue at end" are exactly the amended-away ids. The simulated venue's `order_status` keeps an amended order's OLD id as ACKNOWLEDGED or PARTIAL (the move goes under the new id). So part of that column is stale venue status, not an order in the queue. This is reported as its own finding below, and it is not changed here.

Finding 2 (recovered resting orders are left at the venue):
- EXISTS:
  - `OMS._order_lifetime_of` (the lifetime rule: `parent_child_lifetime_ns` for a plan in `parent_of_plan`, else `order_lifetime_ns`);
  - `OMS._lifetime_deadlines` with `_expire_due_orders` (the cancel at life end, ORDER_LIFETIME_EXPIRED), run by `advance_time` in the replay feeder and in `TradingSession.tick` (paper);
  - `OMS.hold_new_risk_until_restart_reconciled` (both drivers call it after building the new session, before the reconciliation);
  - `OMS.reconcile_account_after_restart` (the venue's open orders);
  - `arb_strategy._parent_rules` (S0 and the edge withdrawals skip `parent_of_plan` plans).
- CHANGE, all under `oms.restart_adopt_resting_orders` (absent = off):
  - In `hold_new_risk_until_restart_reconciled`: when parent child rules are on (`parent_child_lifetime_ns` set), every recovered plan of strategy `sor_parent` is put back into `parent_of_plan`, under its parent order id read from its opportunity id. So it gets the parent child's life and S0 leaves it alone, as in the first process.
  - At the end of `reconcile_account_after_restart`: every recovered post-only order the venue still shows open is adopted.
    - Its deadline is re-armed in `_lifetime_deadlines` from its ORIGINAL time: the first process's acknowledgement (the rule it used), else its send time.
    - A life that already ran out is armed at the restart time, so `_expire_due_orders` cancels it at once (never at a time before the restart).
    - One RESTART_ORDER_ADOPTED row per order.
- NEW: function `OMS._restart_adopt_open_orders` (the adoption above), and function `OMS._restart_order_t0` (the original time and its basis). No new class, no new file.

Finding 3 (an order the venue never saw holds new risk to the end):
- EXISTS:
  - the recovery's immediate venue query of every recovered unconfirmed order (`OMS.__init__` -> `_watch_order(immediate=True)`), answered in `check_order_deadlines`. On "unknown to venue", `_apply_venue_status` already makes the order REJECTED with zero fill, and the plan closes. That is what closed the plan in before_send_3.
  - What never happens: the plan leaves `_restart_unreconciled`, and its `plan_unreconciled:<plan>` problem is cleared. Both are written only by the reconciliation itself.
  - `OrderTimeoutPolicy` (`oms.timeouts`) holds the order report deadlines.
- CHANGE, all under `oms.restart_never_placed_after_s` (absent = off; a number of seconds = the wait):
  - In `hold_new_risk_until_restart_reconciled`: each recovered order of an unreconciled plan that was never acknowledged (SENT or CREATED, no exchange order id) has its recovery query moved to its send time plus the wait, and no earlier than the restart.
    - That query is the re-check. The existing query, not a second mechanism.
    - Its first answer then cannot come before the wait (paper ticks run before the reconciliation).
  - In `check_order_deadlines`, after the existing query has made such an order REJECTED with zero fill ("unknown to venue"):
    - one RESTART_ORDER_NEVER_PLACED row;
    - the closed plan leaves `_restart_unreconciled`;
    - its `plan_unreconciled` problem is removed, and a venue left with no problem is dropped;
    - the gate opens if nothing else holds it.
  - An order the venue's account (the reconciliation) or the query shows is never marked never placed; RESTART_ORDER_SEEN_AT_VENUE is written instead.
  - The wait: the owner's design asked for an existing ack-deadline setting. There is one, `oms.timeouts.report_timeout_ms` (2 s default), but the coordinator asked for the wait as the switch's own value. The runs below use 2 s, the report timeout.
- NEW: function `OMS._restart_never_placed_settle`; function `OMS._restart_never_acknowledged` (the one test of "DISPATCHED, never acknowledged"). No new class, no new file.

Config (both switches): profile `oms.restart_adopt_resting_orders` (true/false) and `oms.restart_never_placed_after_s` (seconds > 0). They are written into the core config's `oms.timeouts` only when the profile sets them (identity), as `restart_adopt_resting_orders` and `restart_never_placed_after_ms`, and read into two new fields of the existing `OrderTimeoutPolicy`. NEW (process slip: written into this note AFTER the function was coded): function `config._restart_fix_timeouts`, which checks the two profile values and writes them into the core config (one place for both keys; nothing existing parses `oms.*` profile keys into `oms.timeouts` with a type check).

Each also gets:
- a `config_schema.py` SCHEMA entry (`oms.timeouts`);
- a `new_backtest/profiles.py` SWITCHES row;
- a test.

Not touched: `session.py` (the other session edits it next), `session_replay.py`, `paper_live.py` (both already call `hold_new_risk_until_restart_reconciled`, `reconcile_account_after_restart` and the OMS timers), and the layer.

### Tests (written first, by hand)
In `tests/test_restart_resilience.py`, `RestartFixes10Dec` uses scripted venues:
- fix 3: a DISPATCHED order unknown to the venue is never placed after the wait, and the gate opens.
  - Sent at S. A tick at S + 1.9 s asks nothing. The reconciliation finds no trace, so new risk is held.
  - The query at S + 2 s returns unknown: REJECTED, zero fill, RESTART_ORDER_NEVER_PLACED, plan closed, no problem left, the next package goes out.
- fix 3: an order the venue's account lists before the wait is NOT marked never placed (RESTART_ORDER_SEEN_AT_VENUE; it stays ACKNOWLEDGED).
- fix 3 off: today's behaviour. Queried at once, the plan closes before the reconciliation, and the gate stays closed.
- fix 2: a recovered resting order (life 10 s, acked at A, restart at A + 3 s) gets no cancel at A + 9.9 s and one cancel at A + 10 s (basis first_process_ack).
- fix 2: a life already over (restart at A + 12 s) is cancelled at the restart time, not at A + 10 s.
- fix 2: a recovered `sor_parent` plan is under parent order sig0-P1 again and takes the parent child's 150 s life. Switch off: nothing restored.
- the switches: absent in v1_18/20/21/22, so the core config and the policy are unchanged. Set, they pass the schema and reach the policy. Bad values are refused. Both are registered in SWITCHES.

`ReplayRestartDriverStep24`:
- the before_send:1 pin is kept as the switch-OFF behaviour, plus an assertion that no restart-fix row exists;
- new: before_send:1 with `restart_never_placed_after_s 2`: one NEVER_PLACED at least 2 s after the send, the gate open at the end, no problem left, booked once, positions = the venue's;
- new: after_send:1 and fill_before_hedge:1 with both switches on keep every invariant (nothing resting at the end).

### Gates
- Tests: 857 passed, 0 failed (31 subtests); after the added paper-order test (below), test_restart_resilience 68 passed and test_profile_config + test_config_schema + test_restart_resilience 80 passed. Files: test_restart_resilience, test_phase3, test_session_replay, test_oms_amend, test_economic_ledger, test_paper_queue_sim (the only test_paper* file), test_config_schema, test_core_hedge_scenarios, test_profile_config.
  - The first full run had 1 failure: `test_session_replay::test_nothing_in_the_oms_reads_the_observer_back`. A new comment in oms.py contained the word "observer"; it was reworded, and the rerun passed.
- v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h`: EQUAL, 26 files. Frozen tree `~/cmft_mac_runs_20261208/tree_restartfix_20261209T225425Z` (git archive of outer 049746c and core 1d2b768, plus this order's working files; see its heads.txt). Output in `~/cmft_mac_runs_20261208/identity_restartfix_v118_3h`.
- G0: PASS (pass 32, fail 0).

### Step 2.4 arms again, both switches ON (`fixes_10dec/`)
How the runs were made:
- `fixes_10dec/run.sh` uses ../run.sh's arguments plus `--set oms.restart_adopt_resting_orders=true --set oms.restart_never_placed_after_s=2`.
- One arm at a time, from the frozen tree above, on 29 Oct, first 60 min, v1_22 TEST profile, TWAP parent USD 100k.
- Simulated fills. EXPLORATORY: mechanics only.

| Arm | SOL bought (BYBIT) vs 997.4 | before the fixes | Orders sent | Duplicate ids | Gate at end | New risk held | Resting at the venue at end | Fills booked once | Position = sum of executions | Restart-fix rows (last process) |
|---|---|---|---|---|---|---|---|---|---|---|
| never (store, no kill) | 997.4 | 997.4 | 121 | 0 | n/a | 0 | 0 | yes | yes | none |
| before_send:3 | **1329.3** | 331.7 (gate closed) | 265 | 0 | **open** | **0** (was 182) | 0 | yes | yes | RECHECK_SET 1, NEVER_PLACED 1 |
| after_send:3 | **1488.9** | 1329.3 | 276 | 0 | open | 0 | **0** (was 1) | yes | yes | ADOPTED 1, SEEN_AT_VENUE 1 |
| fill_before_hedge:3 | **1159.4** | 1046.9 | 181 | 0 | open | 0 | **0** (was 2) | yes | yes | ADOPTED 1, SEEN_AT_VENUE 1 |
| fill_before_hedge:20 | **1159.3** | 1069.3 | 166 | 0 | open | 0 | **0** (was 2) | yes | yes | ADOPTED 1, SEEN_AT_VENUE 1 |

Each killed arm also has RESTART_PARENT_PLANS_RESTORED 1. Both venues are hedged one for one in every arm (BINANCE = -BYBIT). Each recovered plan ends CLOSED with residual 0 and its hedge filled equal to its maker fill.

What the table says:
- Finding 3 is fixed.
  - before_send:3: the order was queried 2 s after its send, the venue did not know it, so it was never placed. Its plan left the gate, and no decision was held (182 before).
- Finding 2 is fixed.
  - Nothing rests at the venue at the end. The adopted orders were not amended (S0 leaves them alone as parent children).
  - Each rested on its original life and FILLED inside it: after_send:3's a1473ee3 filled 159.6 at 32.9 s after the restart; fill_before_hedge:3's e7302fec filled the 112.5 it had left, 89.7 s after.
  - Each fill was hedged in full.
- SOL bought is now HIGHER than before the fixes, because finding 1 is not fixed here (handed to the other session). The new parent still opens with its full target. The extra is exactly what the fixes let through:
  - before_send:3: 331.7 + 997.4 + 0.2: the gate now opens, and the parent is redone from zero.
  - after_send:3: +159.6 against before, the adopted order's fill.
  - fill_before_hedge:3: +112.5 against before.
  - Before, these were hidden by the held gate and by amends that left orders at the venue. With fixes 2 and 3 ON and finding 1 not fixed, a mid-parent restart over-executes MORE. Fixes 2 and 3 should not be turned on in a profile before the parent resume is in.
- `never` with both switches set equals the old `never` on all 32 compared files. The only difference is the manifest's effective-settings hash (the two --set keys).

### Findings for the owner (nothing changed for them)
1. **The resumed parent's slice ids collide with recovered plans.**
   - The new process's parent gets the same id (sig0-P1), and its send counter starts again at 1. So its first slice `sor-sig0-P1-slice1-send1` is the id of a recovered plan.
   - `OMS.execute` returns the existing plan, so that slice is swallowed: nothing is sent, and PARENT_SLICE records sent=True.
   - Seen in the old after_send_3 store; it belongs with finding 1 (the other session).
2. **The simulated venue's account keeps an amended order's OLD id open.**
   - `order_status` stays ACKNOWLEDGED or PARTIAL under the old client id after a REPLACE.
   - Most of the old "resting at the venue at end" column was this: the restarted process amended the recovered orders (they were not parent children), not orders left in the queue.
   - It would also affect any run whose amends reach `account_snapshot` or `_restart_outcome`.
3. **Paper, before the reconciliation.**
   - With fix 3 off, paper's ticks run before `_reconcile_after_restart`. The recovery query can close a recovered plan before the venue's account is read, and that plan then stays in the gate (fix 3 OFF test).
   - With fix 3 on, the query waits for the send time plus the wait, and an unknown answer settles the plan whichever comes first.
   - Test `test_fix3_a_tick_before_the_reconciliation_after_the_wait_settles_the_plan_and_the_gate_opens_at_the_reconciliation`: restart at S + 10 s, the first tick queries before the reconciliation, the plan is settled NEVER_PLACED, and the reconciliation opens the gate.
4. **Where the two switches act.** Only where the restart reconciliation runs: a replay with `--restart-at`, or a testnet paper session restarted from its plan store. `paper_live` calls `hold_new_risk_until_restart_reconciled` and the reconciliation only under VENUE_TESTNET with adapters, so an INTERNAL_PAPER restart never reaches either fix. The SWITCHES notes say so.
5. **Do not turn either switch on in any profile before the parent resume (finding 1) lands.**
   - The table shows a mid-parent restart over-executes MORE with them on.
   - Adopted orders keep filling on recovered plans that the new parent's count does not see.

### Added in this order
- New files: none (run wrapper `fixes_10dec/run.sh` only, no logic).
- New classes: none in src. Tests: `RestartFixes10Dec` (a test class) and `_RestartAccountVenue` (a scripted test venue).
- New functions:
  - `OMS._restart_never_acknowledged`: the one test of "DISPATCHED, never acknowledged" (fix 3).
  - `OMS._restart_order_t0`: an order's original ack or send time and its basis, from the first process's reports (fixes 2 and 3).
  - `OMS._restart_adopt_open_orders`: re-arms the resting life of the orders the venue still holds (fix 2).
  - `OMS._restart_never_placed_settle`: the never-placed or seen outcome and the gate bookkeeping (fix 3).
  - `config._restart_fix_timeouts`: the two profile switches into `oms.timeouts`, type-checked (process slip: noted after coding).
- New fields: `OrderTimeoutPolicy.restart_adopt_resting_orders`, `OrderTimeoutPolicy.restart_never_placed_after_ns`.
- New config keys: profile `oms.restart_adopt_resting_orders`, `oms.restart_never_placed_after_s`; core `oms.timeouts.restart_adopt_resting_orders`, `oms.timeouts.restart_never_placed_after_ms`. Each has a SCHEMA entry, a SWITCHES row and a test.
- New ledger rows: RESTART_PARENT_PLANS_RESTORED, RESTART_ORDER_ADOPTED, RESTART_ORDER_RECHECK_SET, RESTART_ORDER_SEEN_AT_VENUE, RESTART_ORDER_NEVER_PLACED.

### Added in this order (2.4 fix 1, parent resume)
- New files, classes or tables: none.
- New functions:
  - `ems/layer.py`: `ExecutionLayer.parent_record` (the parent as JSON for the plan store), `ExecutionLayer.resume_parent` (re-creates it under its saved id), `ExecutionLayer._parent_register` (the registration code of `_open_parent`, moved unchanged and shared), `IntentObserver.resume_increment` (a restored live parent order becomes its increment again).
  - `session.py`: `TradingSession._sor_persist`, `_sor_resume_all` and `_sor_resume_one` (save and resume), and `sor_resume_problem` (the setting's rules).
- New parameter: `ExecutionLayer._create(intent_id=)` (absent = minted as before).
- New config key: `sor.resume_after_restart` (config_schema entry; schema and no-profile test; smoke = the step24_resume arms).
- New result files: `step24_resume/` (run.sh wrapper, check.py results reader, summaries).

### Gates and commits (2.4 fix 1)
- Gate `gates/r6_24p` (tree = core 25015f2 + outer 18416b1 + this item's files): 3225 passed, 3 failed (`test_live_feed_a9` timing under load; the file passes alone, 33); v1_18 3h identity 26/26; G0 PASS. G1/G3 not run (the owner's gate rule).
- Core 7327a6e. Outer 295839b. This item's outer files (the test class, gates/r6_24p, step24_resume/, these results rows) were swept into the coordinator session's report commit 295839b while staged here. Its message calls finding 1 pending; the content is this item's. Recorded by note commit, with no history rewrite.
