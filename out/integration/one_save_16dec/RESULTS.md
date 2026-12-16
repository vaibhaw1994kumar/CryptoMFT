# One journal save before the hedge leaves (16 December 2026)

Order: the owner, 16 December: "Yes, saves first". Proposal 1 of `../c5_14dec/HEDGE_PATH_14DEC.md` only. OFF in every profile.

## Reuse note (written before the code)

**EXISTS** (searched `plan_store`, `_persist`, `sqlite3`, `commit`, `with self.connection`, `router.route`, `_gateway_` in `src/crypto_stat_arb`, `src/new_backtest` and `scripts`)
- `plan_store.ParentPlanStore.save`: writes one row of the order journal and the plan's full text, each in its own step to the disk. It is the only place that writes them.
- `oms.OMS._persist`: the only caller of `save`.
- `oms.OMS.ingest_order_update`: the one door for every fill report (stream, answer, question, timer). The seven saves and the hedge's send all happen inside one call of it.
- `oms.OMS.route_strategy_order` and `route_order`: the two doors through which an order goes to the router, for the loop and for the gateway. Two other places call the router themselves: the cancel-everything path and the release of throttled orders.
- A failed send is already handled in `_dispatch_leg`: the order is kept, the venue is asked, and it is never sent again blind.
- A restart already books a fill it does not know from the venue's account and hedges it (`reconcile_plan`).
- `financing_journal.py` uses the same database, with steps of its own. Not touched.

**CHANGE**
- `plan_store.py`: `save` can hold rows back and write them together. The row's content is fixed when it is made, as today. The plan's text is written once per plan. `synchronous=FULL` stays.
- `oms.py`: with the switch on, a report with a fill is handled with the rows held back. They are written before anything goes to the router and at the end of the report.
- `execution.ResidualPolicy`, `config.py`, `config_schema.py`, `new_backtest/profiles.py`: the switch `oms.fill_one_save`, default false, next to `oms.pair_positions`.

**NEW** (functions in existing modules; no new source file, no new class)
- `ParentPlanStore.together`: holds rows back for the length of one report.
- `ParentPlanStore.flush`: writes what is held back, in one step.
- `ParentPlanStore._write`: the database step of `save`, moved out so that one row and many rows use the same code.

Additions to the note while building: `ParentPlanStore.holding` (is anything being held back now) and `OMS._save_held` (one line in front of every hand-over to the router). Both in existing modules.

## What the switch does

`oms.fill_one_save`, default false, set in no profile.

**Off:** as before. Every row is its own step to the disk; seven of them stand between a fill and its hedge.

**On:**
- A report that carries a fill is handled with its rows held back.
- They are written in one step to the disk before any request is handed over. This holds for an order on the event loop, a request put in the gateway's queue, a cancel, and a throttled order being released.
- What comes after the hand-over is written in one more step at the end of the report.
- The rows, their order, their version numbers and their contents are the same as with the switch off. Each step is as safe against a power cut as today (`synchronous=FULL` unchanged).
- A report without a fill is written as today.

**Not held back:** a kill switch or breaker stop is written at once, as today.

**When a save fails:** nothing leaves. The held rows stay in memory and go first at the next save. The error is raised to the caller, as today.

## Tests

New, all pass; every case runs on both request paths (event loop and gateway):

| Case | Result |
|---|---|
| The process stops after every row, every step to the disk and every request, then restarts on that copy of the disk with the venues as they were; 50 ms and 30 s later | Flat at the venues every time, never two hedges, none lost, everything booked. Off and on |
| The save fails | No hedge leaves, nothing is half on the disk, a restart hedges the fill once. With the disk back, the held rows are written first and in their place |
| A fill that leads to no hedge (no book for the hedge venue) | On the disk at the end of its report |
| Two fills in one message | Each hedge leaves after its own save |
| A second fill while the rows of the first are held | Both hedged once, the version numbers unbroken |
| Another error inside the report | The booked fill is on the disk, as today |
| The whole database after three fill reports | Equal row for row, off against on |
| The moment the hedge is handed over, read through a second connection | The fill, the hedge chain and the hedge are on the disk |

The tests were tried against broken code: without the write before the send, 40 cases fail; without holding rows back, 20 fail.

**All older tests that use the plan store, with the switch forced on:** 18 files pass, the same as off. In this mode a guard also stopped the test if any request left while a row was held. It looked at every request in those files and never fired. The only failures in this mode were the new tests that need the switch off for one half.

**Real run, one minute, Mac:** 42 fills, 42 hedges, all checks pass, off and on. The same 2,259 rows, in 2,259 steps to the disk off and 1,681 on.

**Gates (frozen copy):** 26 targeted test files pass, 0 fail. G0 PASS (32 pass, 0 fail). v1_18 3-hour identity 26 of 26 files. **The identity does not exercise this code:** a replay keeps no plan store. It shows only that nothing else moved; the off-against-on tests are the real check.

**Not run:** the full test suite, G1 and G3.

## Found on the way, not repaired (outside this order)

1. **A restart can fail on a plan that was just closing.** The last two saves of a finished plan are RECONCILED, then CLOSED. If the process stops between them, the restart raises `illegal parent transition RECONCILED -> FILLED` and does not get past that plan. Nothing is open at the venues at that moment. It is in the code as it is today. With the switch on, the two saves are one step when the hedge's own fill report closes the plan. A plan closed by a timer or a question still has the gap, so the switch is not the repair.
2. **After a failed save today, a process that goes on leaves the position open.** In the test, with the switch off, the fill is booked in memory, the hedge is never decided and no timer picks it up in the next 12 seconds. A restart does repair it. With the switch on, the timers closed the position in that test. Whether a live session goes on after such an error was not checked.

## Added in this order

- New source files: none. New classes in the source: none.
- New functions: `plan_store.together`, `flush`, `_write`, `holding` (reasons in the note); `oms._save_held` (one line in front of every hand-over).
- New setting: `oms.fill_one_save`, off.
- New tests, in existing files: `OneSavePerFill` and `OneSavePerFillOnTheLoop` with their stand-in venues `_World` and `_WorldVenue` (`test_private_stream.py`); `RowsTogether16Dec` (`test_plan_store.py`); one test in `test_core_hedge_scenarios.py`. The existing `_RestartAccountVenue` was not used because it does not remember what the venue held before the stop.
- This results file.
