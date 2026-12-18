# One journal save before the hedge leaves (16 December 2026)

Order: the owner, 16 December: "Yes, saves first". Proposal 1 of `../c5_14dec/HEDGE_PATH_14DEC.md` only. Built OFF in every profile.

**Since 17 December it is ON in v1_20**, the owner's exception to the pin: "Turn it on". See "Turned on in v1_20" below. It stays off in every other profile.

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

`oms.fill_one_save`, default false. Set in v1_20 only, since 17 December.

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

## Measured on the Tokyo host, 16 December (13:10 to 15:33 UTC)

Six runs of 23 minutes, one after the other, on two processors, with the order journal on the real disk. Recorded market data of 3 December, stand-in venues on the same host, injected maker fills, v1_20 with the test's own lowered limits. Code: core `0aac132`, so without the later refused-quote fix. All times are from the maker fill report arriving to the hedge request leaving, queued hedges included. One run per cell, two for the gateway setup. EXPLORATORY.

**Today's setup** = v1_20's way of sending. **Gateway setup** = the order gateway (`oms.order_gateway`), hedge first and ask the venue after (`oms.stream_amended_fills` for Bybit), `oms.pair_positions` and `oms.running_totals`. All of these are off in v1_20.

### Verdict by the owner's rule: NOT MET in every setup

Limit: mean delay cost of at most 0.20 bps (20% of the 1.0 bps edge) in both columns.

| Setup | One save | Hedges | Any trade, bps | 50 SOL or more, bps | Pass rule | Median / 95% / 99%, ms | Health check (20 / 50 ms) |
|---|---|---|---|---|---|---|---|
| Gateway | off | 579 | 0.249 (0.226 to 0.265) | 0.416 (0.385 to 0.440) | **NOT MET** | 20.0 / 239.4 / 357.5 | median just inside; 95% outside |
| Gateway, second run | off | 566 | 0.249 (0.232 to 0.262) | 0.418 (0.393 to 0.437) | **NOT MET** | 21.0 / 197.8 / 357.2 | outside |
| Gateway | **on** | 587 | 0.185 (0.170 to 0.196) | 0.314 (0.292 to 0.330) | **NOT MET** | 11.5 / 125.6 / 288.6 | median inside; 95% outside |
| Gateway, second run | **on** | 595 | 0.181 (0.168 to 0.190) | 0.309 (0.290 to 0.323) | **NOT MET** | 12.1 / 112.0 / 183.8 | median inside; 95% outside |
| Today's | off | 386 | 0.344 (0.314 to 0.375) | 0.560 (0.518 to 0.606) | **NOT MET** | 43.4 / 291.0 / 536.0 | outside |
| Today's | **on** | 408 | 0.295 (0.258 to 0.333) | 0.483 (0.427 to 0.542) | **NOT MET** | 31.0 / 240.6 / 414.7 | outside |

- In brackets: the 95% range inside one run, from drawing 90-second blocks again. It does not cover other days or the table's own error.
- **The gateway setup with one save is the first to be inside the limit in the first column.** The second column is still about 55% over it, so the rule is not met.
- The table is an estimate. It does not know that slow hedges tend to come in fast markets, so it is more likely too low than too high.

### What one save changes

| | Gateway, off | Gateway, on | Today's, off | Today's, on |
|---|---|---|---|---|
| Our own path, median, ms | 16.7 and 17.1 | **7.2 and 7.5** | 23.2 | **13.5** |
| Our own path, 95% / 99%, ms | 24.0 / 26.1 and 24.1 / 27.1 | 8.9 / 14.3 and 10.6 / 15.6 | 40.3 / 51.7 | 24.1 / 35.0 |
| Steps to the disk before the hedge leaves | 7 | 1 | 7 | 1 |
| Time in those steps, median, ms | 10.3 and 10.4 | 1.8 and 1.8 | 10.4 | 1.8 |
| Steps to the disk in the whole run | 32,747 and 31,804 | 23,841 and 24,431 | 25,330 | 16,536 |
| Mean delay cost saved, any trade / 50 SOL or more | | 0.07 / 0.11 bps | | 0.05 / 0.08 bps |

- **The saving is 9 to 10 ms per hedge**, as estimated on 14 December (9.2 ms). On the fills that both runs of a pair have, the typical fill-to-hedge time falls by 8.7, 8.6 and 10.8 ms.
- "Our own path" holds the hedges whose fill came in a report (about 8 in 10), not those found by asking the venue.
- Queued hedges gain more than that, because each hedge in front of them is faster too.
- **In today's setup the path still grows during the run:** from 8 ms in the first fifth to 19 ms in the last with one save, and from 18 to 28 ms without. In the gateway setup it stays flat. These runs do not separate the cause, because the two setups differ in more than one switch. The 14 December runs do: the growth goes away when the two running sums are switched on (`../c5_14dec/HEDGE_PATH_14DEC.md`).

### Are all hedges and checks the same?

- **Every fill was hedged, once and for the exact size, in all six runs:** 579, 566, 587, 595, 386 and 408 fills, none without a hedge, none too large or too small.
- All checks pass in all six: our copy of each order book equals the recorded one at 214 to 277 check points, our order quantities equal the venues', no order at a venue that we do not know, the restart check at the start passes, no kill switch.
- **The runs do not have the same list of fills, off against on, and cannot have it.** They run on the real clock: a faster process quotes at slightly different moments. Two runs with the same setting differ in the same way (579 against 566). That the switch changes no decision and no row is shown by the row-for-row tests above, not by these runs.

### What the slow hedges wait for

The slowest 5% of the hedges, mean time in ms:

| Setup | Hedges | Mean | Behind another hedge's request | Before the fill is taken up | Asking the venue | Our own path |
|---|---|---|---|---|---|---|
| Gateway, off | 29 | 317 | 191 (60%) | 110 (35%) | 0 | 17 (5%) |
| Gateway, on | 30 | 282 | 154 (55%) | 120 (42%) | 0 | 8 (3%) |
| Gateway, on, second run | 30 | 247 | 104 (42%) | 136 (55%) | 0 | 8 (3%) |
| Today's, off | 20 | 419 | 0 | 393 (94%) | 2 (0%) | 24 (6%) |
| Today's, on | 21 | 338 | 1 (0%) | 300 (89%) | 6 (2%) | 31 (9%) |

- 27 of the slowest 30 in the gateway setup with one save come soon after another fill: fills in a bunch, not a slow single hedge.
- With one save in the gateway setup, 14% to 16% of the hedges take more than 50 ms, and they carry 35% to 39% of the cost. In today's setup with one save it is 38% of the hedges and 63% of the cost.
- **What a queued hedge waits for**, with one save: the previous hedge's answer being worked through 45% to 47%, that hedge being at the venue 29% to 32%, its answer waiting for our loop 23%.

### What would be enough (the gateway setup with one save, estimate only)

| If this were gone | Any trade, bps | 50 SOL or more, bps |
|---|---|---|
| Nothing (as measured) | 0.185 and 0.181 | 0.314 and 0.309 |
| The wait while the previous answer is worked through | 0.168 and 0.165 | 0.289 and 0.284 |
| The whole wait behind another request | 0.139 and 0.140 | 0.243 and 0.245 |
| The wait before the fill is taken up | 0.149 and 0.145 | 0.255 and 0.250 |
| Both waits | 0.085 and 0.089 | 0.151 and 0.157 |

These are upper bounds: nothing else is assumed to change. **No single step is enough for the second column; both waits have to fall.**

**Proposal, not built, needs the owner's yes:** when the previous hedge's answer arrives, send the hedge that is already waiting first, and only then work through the answer. Today it is the other way round, and the code says why: the answer may end a question that waits, or bring a hedge that goes first. The change would therefore apply only to a hedge that is already waiting, and tests must show that the order of hedges and the limits hold. It is worth at most about 0.02 bps in the first column and 0.025 in the second, so it is not enough by itself.

### Long pauses from Python's memory clean-up

- Each run has 13 or 14 full clean-ups (known since `../c5_14dec/D0_TO_D6_RESULTS.md`, D0d). Nothing else runs meanwhile. They grow from 65 ms to 0.9 to 1.0 s in 23 minutes, the same off and on.
- **New here: the pause can cost more than its own length.** After a long one the hedge venue's order book counts as stale and is loaded again, and the hedge is held until the book is back. The two longest hedges of all runs, 2,340 and 2,117 ms, are this. Both happened in runs with one save on, one in each; in the four other runs no hedge was held for this. I read it as chance and not as an effect of the switch, for three reasons: the clean-ups are as many and as long without it; the runs without it also had fills inside long clean-ups (three in one of 842 ms, one in one of 1,020 ms), hedged after 346 to 1,040 ms; and the recorded reason for the hold is the stale order book, which the switch has no part in. Two cases are too few to prove it by counting.
- The share of the cost is small: hedges inside a clean-up or the 3 seconds after it carry at most 5%.
- ASSUMED, not measured: part of the growth comes from the test, which keeps all its own records in memory. How long the pauses get in a real session of many hours was not measured.

### The price's own move, for context only

Binance's last trade on the hedge side, from the fill report to the hedge leaving, moved against us by 0.04 to 0.07 bps on average (95% ranges up to 0.11). That is far less than the table says. It does not change the verdict: the side of each fill is taken from a matched Bybit trade (ASSUMED), it is one window of 23 minutes, and these are injected fills, not our own.

### Limits

- One recorded window, one host, stand-in venues without network delay to the real exchanges.
- Injected fills come more often than real ones, so there are more bunches and more queued hedges than in a normal session.
- A trace was running in all six. Two of them also timed the journal.
- The refused-quote fix (core `bffb8b4`) is not in these runs. It acts only after a refused order.

## Turned on in v1_20 (17 December, the owner: "Turn it on")

An approved exception to the pin. One line in the profile, `oms.fill_one_save: true`, and a dated header line. Pin `ea702255` -> `1e91465e`. No change to the core. v1_21, v1_22 and every other profile are unchanged.

**Reuse note.** EXISTS: the switch, built 16 December. CHANGE: the profile, the switch's description and the two tests that say which profile sets it. NEW: nothing.

**Where it acts:** a session that keeps a plan store (paper and order sessions). A replay has none unless it is run with `--restart-at`, so v1_20's replay results do not change.

**One minute at live speed with the profile itself**, not with an override of the switch. Mac, stand-in venues, injected fills, the same lowered edge and size limits as in the runs above. EXPLORATORY, mechanics only.

| v1_20 | fills | hedged exactly | saves to the disk between a fill and its hedge | all checks |
|---|---|---|---|---|
| old (`ea702255`) | 42 | 42 | 7 | pass |
| new (`1e91465e`) | 36 | 36 | 1 | pass |

The number of fills differs because these runs use the real clock. The equal rows, off against on, are shown by the switch's own tests.

**What to expect on Tokyo** is the "v1_20's way of sending" pair measured above: own processing 23 -> 13.5 ms, fill to hedge 43 -> 31 ms typical, delay cost 0.34 -> 0.30 and 0.56 -> 0.48 bps. The cost rule stays NOT MET.

Gates: 36 targeted test files pass (1,992 tests), 0 fail. The v1_18 3-hour identity was not repeated: the core is the one that gave 26 of 26 (`bffb8b4`), and v1_18 is not touched. `compare_baselines.py hashes-selftest`: 15 of 15. G0 compares with the last commit, so it runs after the commit and before the push. Not run: the full test suite, G1, G3, any paper or testnet session.

## Found on the way, not repaired (outside this order)

**Both repaired on 18 December** (owner: "Yes, fix it"): `../failed_save_18dec/RESULTS.md`.

1. **A restart can fail on a plan that was just closing.** The last two saves of a finished plan are RECONCILED, then CLOSED. If the process stops between them, the restart raises `illegal parent transition RECONCILED -> FILLED` and does not get past that plan. Nothing is open at the venues at that moment. It is in the code as it is today. With the switch on, the two saves are one step when the hedge's own fill report closes the plan. A plan closed by a timer or a question still has the gap, so the switch is not the repair.
2. **After a failed save today, a process that goes on leaves the position open.** In the test, with the switch off, the fill is booked in memory, the hedge is never decided and no timer picks it up in the next 12 seconds. A restart does repair it. With the switch on, the timers closed the position in that test. Whether a live session goes on after such an error was not checked.

## Added in this order

- New source files: none. New classes in the source: none.
- New functions: `plan_store.together`, `flush`, `_write`, `holding` (reasons in the note); `oms._save_held` (one line in front of every hand-over).
- New setting: `oms.fill_one_save`, default off; on in v1_20 only since 17 December. Turning it on added no file, class or function.
- New tests, in existing files: `OneSavePerFill` and `OneSavePerFillOnTheLoop` with their stand-in venues `_World` and `_WorldVenue` (`test_private_stream.py`); `RowsTogether16Dec` (`test_plan_store.py`); one test in `test_core_hedge_scenarios.py`. The existing `_RestartAccountVenue` was not used because it does not remember what the venue held before the stop.
- The Tokyo measurement added nothing to the source. Its reading scripts stay outside the repository.
- This results file.
