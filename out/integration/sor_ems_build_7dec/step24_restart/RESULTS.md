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
