# A failed save, and a restart between the last two saves of a plan (18 Dec 2026)

Owner, 18 Dec: "Yes, fix it" (both faults of `../one_save_16dec/RESULTS.md`, section "Found on the way, not repaired").

## Reuse note (written before the code)

How searched: the core map in CLAUDE.md, then grep for every call of `plan_store.save`, `flush`, `save_stop`, `_save_held` and the router, and for the existing "not sent" and "held" paths.

EXISTS
- `plan_store.ParentPlanStore`: `together`, `flush`, `save`: rows held back, written in order in one step, kept when the step fails (only with `oms.fill_one_save`).
- `OMS._persist`, `OMS._save_held`: every row, and the save before every hand-over to the router.
- `OMS._hedge_dispatch_refusal` and `_hedge_held`: a hedge that can't leave now waits and is tried again on every timer and book update.
- `OMS._dispatch_leg`: an order refused before it is sent is ended REJECTED through the one reducer (`self_cross_refused`); `venue_semantics_perp._ENGINE_REJECTS`: the engine's own refusals and whether a retry is allowed.
- `OMS._new_risk_hold`: the one place that holds new risk. `alerting.ALARM_EVENT_TYPES`: the alarms that leave the process.
- `OMS._release_and_close`, `OMS.__init__`: the close of a plan and the loading of the plans after a restart.

CHANGE
- The store keeps a row, or a stop, whose save failed, also with `fill_one_save` off. They are written, in order, by the next `flush`.
- `_persist` no longer raises in the middle of a report. The report is booked to its end in memory (ledger, exposure, hedge decision). Nothing is sent until every row is on the disk: that rule is unchanged.
- A hedge or quote caught by the failure just before its send ends REJECTED `journal_save_failed` (it was never sent). The hedge is tried again with a fresh price limit once the disk works. Unwinds, cancels and timers that send wait in the same way. Cancels that were asked for are sent afterwards.
- While rows wait, no new risk is taken. `JOURNAL_SAVE_FAILED` is an alarm and `JOURNAL_SAVE_RECOVERED` ends it.
- RECONCILED and CLOSED are saved in one step. A plan that an older journal left at RECONCILED is closed when it is loaded.

NEW (functions in existing modules; no file, no class)
- `OMS._journal_failed`, `OMS.journal_ready`, `OMS._one_save`, `OMS._send_owed_cancels`, `OMS.save_stop`: nothing existing knows that the journal is behind, or tries it again.

NO SWITCH. Nothing here acts unless a save fails or a journal holds a plan at RECONCILED. In both cases the old code stopped halfway or raised, so there is no old behaviour to keep. No profile file is edited.

## The two faults, reproduced before the change

1. **Failed save.** The fill was booked on the order and the save then raised, before the ledger, the exposure and the hedge decision.
   - With one save per row, the fill was never in the ledger and never hedged (60 s watched), with no alarm. A second report of the same fill was ignored as a repeat.
   - With the single save (v1_20's setting), the hedge had been decided but not sent. It was asked for at the venue after the deadline, given up and unwound: 7.2 s.
2. **Restart.** A journal that stops at RECONCILED made the restart raise `illegal parent transition RECONCILED -> FILLED`.

The open question of 16 December (does a live session go on after such an error?) is answered by the runs below: it either ends or stays up with dead price feeds.

## What happens now

- The report is booked to its end in memory. Nothing is sent until every waiting row is on the disk.
- The disk is tried again every 100 ms (ASSUMED, the interval of the residual check). When it works, the rows go first, in order, then the hedge, at a fresh price limit.
- Meanwhile: `JOURNAL_SAVE_FAILED` (an outbound alarm), no new risk, unwinds use up none of their attempts, cancels are kept and sent afterwards. The kill switch latches in memory at once and its row is written later.
- A position that outlives the 5 s residual clock is unwound once the disk is back, as with any hedge that could not go.
- Not changed, the owner's to decide: no hedge and no cancel is sent while the journal can't be written. A fill stays unhedged for as long as the disk is away.

## Checks

**Tests.** The disk fails at each save in turn, for 0.1, 3 and 12 s, with the switch off and on, with and without the order gateway; also at each save of a quote, an amend and a refused hedge. Each time: flat at the venues, each order there once, the ledger, the disk and the venues agree. Every new test fails on the old core (checked one by one, except the one added last: a start on a disk that refuses).

**Live speed, 45 s, v1_20, stand-in venues, injected fills, lowered edge and size limits.** The disk is taken away for 2 s at the save of a fill. Mac. EXPLORATORY, mechanics only.

| code | fills | hedged exactly | what happened |
|---|---|---|---|
| old | 8 | 7 | one fill never hedged (Bybit +0.4, Binance -0.2), no kill switch; both price feeds stopped and did not come back; the run had to be interrupted |
| new, v1_20 | 26 | 26 | 2 hedges waited, the journal was back after 2.1 s, all checks pass |
| new, `fill_one_save` off | 22 | 22 | 1 hedge waited, back after 2.1 s, all checks pass |

With the disk away for 8 s at a fixed time (no fill in it): the old process ended with the error; the new one went on, 17 of 17 hedged. The price feeds stayed connected in all three new runs. The numbers of fills differ because these runs use the real clock.

**Gates (frozen copy of this code):** 83 targeted test files, 2,869 passed, 0 failed (212 skipped, 13 expected failures). v1_18 3-hour identity 26 of 26; it keeps no journal, so it shows only that nothing else moved. G0: after the commit, before the push. Not run: the full suite, G1, G3, Tokyo, any paper or testnet session.

## Known limits

- Rows that wait are in memory only: a process that dies meanwhile loses them. A restart then takes the fills from the venues' account (tested).
- A session does not start on a journal it can't write: it stops with the disk's error, nothing sent and nothing lost, and the next start works (tested). Kept on purpose.
- The recorder and the financing journal write their own files. Their errors are not covered here.
- A profile without `oms.unsent_orders_final` (v1_21, v1_22) still stops quoting if an opening quote is refused before its send, for this reason as for any other.

## Added in this order

- New source files: none. New classes in the source: none.
- New functions in `oms.py`: `_journal_failed` (alarm and state), `journal_ready` (try again, or not yet), `_one_save` (rows in one step, a failure contained), `_send_owed_cancels`, `save_stop` (one door for the three kinds of stop).
- New in `plan_store.py`: `waiting` and `_held_stops` (two attributes). New reject label: `journal_save_failed`, retry allowed.
- No new setting. `JOURNAL_RETRY_NS` is a constant.
- New tests in `test_private_stream.py`: 11; changed: 2 there, 2 in `test_phase3.py`, 2 stand-ins in `test_restart_resilience.py`.
- This results file. The run wrapper is not in the repository.

---

# Follow-up order (F1 to F9)

Owner's order "FAILED SAVE AND ONE SAVE, FOLLOW-UP", carried out in its order from 23 December. Nothing is switched on in any profile. EXPLORATORY, mechanics only.

## Reuse note (written before the code)

How searched: the core map in CLAUDE.md; every caller of `_cancel_orders`, `_cancel_working_orders`, `route_order`, `_save_held`, `journal_ready`; grep for `disk_usage` and `statvfs` in the core (none); `alerting.py`, `session.operator_action`, `paper_live`'s `operations` settings.

EXISTS
- F4: `OMS._cancel_orders` (every sweep: kill switch, feed health, breaker, shutdown), `OMS._cancel_working_orders` (one order: stale quote, maximum age, amend lineage), `OMS._expire_due_orders` (maximum age), `OMS.journal_ready` (is the journal behind), `alerting.ALARM_EVENT_TYPES` and `ALERT_REPEAT_S` (the operator channel), `session.operator_action`.
- F5: `OMS._new_risk_hold` and the session's three checks of `journal_ready` (they hold new risk); no free-space check anywhere.
- F3, F6, F7: `OneSavePerFill` in `test_private_stream.py`, with its stand-in venues and `restart_from`; `scripts/stress_feed.py --burst` for live speed.

CHANGE
- F4a: a cancel no longer waits for the journal. Its rows are kept and written first when the disk is back. The two lists of cancels to send later (`_journal_cancels`, `_journal_sweeps`) and `_send_owed_cancels` go: nothing is owed any more. During an outage the maximum age still runs. (A cancel never waits in the rate limiter: it takes the direct path.)
- F4b: new setting `oms.journal_outage_limit_s` (absent in every profile = today's behaviour).
- F5: new setting `operations.disk_space` (absent in every profile = no check). Read by paper and order sessions only: a replay must not depend on the free space of the machine it runs on.

NEW (functions in existing modules; no file, no class)
- `OMS._journal_outage_step`: the limit, the quotes and the repeated alarm. Nothing existing looks at how long the journal has been behind.
- `ParentPlanStore.free_bytes` and `OMS._disk_space_step`: nothing existing reads the free space.
- `OMS.journal_hold`: one answer for the four places that ask whether the journal allows new risk (behind, or too little space).

## F1. Evidence on the current core (outer 6e74598, core 1ba0685)

| gate | result |
|---|---|
| Full suite (G1) | **4,800 passed, 0 failed**, 10 skipped, 14 expected failures, 8 min 13 s, nothing else running |
| G3 (v1_9, full 29 October day) | **14 of 14 files equal** to `identity_baselines_28nov/g3_v19_1sol` |

- The first full run had 1 failure: `test_live_feed_a9.py::RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, 10.0 ms against its 5 ms limit. It is a stopwatch test of the recorder, which 1ba0685 does not touch, and the G3 replay ran beside it. Alone it passes 3 of 3, and it passes in the quiet full run above.
- That first run also skipped about 200 tests, because the frozen copy did not see the March data. They ran in the second one.
- The 93 known failures of the G1 list are gone: `tests/platform_kit` was retired on 10 December (1c82a86). `compare_baselines.py tests` therefore no longer prints `UNCHANGED: true`; the list itself is out of date.
- Not run in the suite: the compiled engine (3 tests), and tests that need the January 2022 data, a contract-master dump or a queue fit file.

## F2. The exception to the switch rule: to be confirmed by the owner

1. The project's rule is that a change of behaviour comes with a switch, default off. 1ba0685 has none.
2. It acts only when a save has already failed, or when a journal was left at RECONCILED. There the old code left a fill unhedged with no alarm, or refused to restart. A switch would make exactly that selectable.
3. No profile and no healthy run changes: 4,800 tests pass, G3 is 14 of 14 and the v1_18 identity is 26 of 26.

**Owner's answer:** open.

Where it will be noted: here and in the v1_20 row of `GATES.md`. A line inside `perp_perp_maker_taker_v1_20.yaml` would change its pinned hash, so that needs its own yes.

## F3. A disk that hangs (on 1ba0685; report only)

**While a save blocks, the whole process stands still. Nothing is received, sent, cancelled or answered until the save returns.** The save runs on the event loop.

Live speed: 45 s of the recorded market, v1_20, stand-in exchanges in the same process. One save blocks, the one that comes with a fill.

| save blocks for | loop frozen | feed / report / timer steps during it | same, in the second before | hedge left after its fill |
|---|---|---|---|---|
| 0.5 s | 0.65 s | 0 / 0 / 0 | 96 / 2 / 62 | 0.58 s |
| 2 s | 2.17 s | 0 / 0 / 0 | 96 / 2 / 62 | 2.08 s |
| 10 s | 10.18 s | 0 / 0 / 0 | 96 / 2 / 62 | 10.09 s |
| 0.5 s at every save for 6 s | 6.23 s: 12 saves in a row | 0 / 0 / 0 | 96 / 2 / 62 | 0.58 s |

- **What is unhedged:** the whole fill (1 SOL here), for as long as the save blocks plus about 80 ms. A second fill in that time is not even seen until the save returns. Every fill was hedged once afterwards.
- **Cancels and heartbeats:** none leave and none are answered, the kill switch included. F4 does not help here: a cancel sent "at once" still needs a running loop.
- **Afterwards:** the messages that waited are worked off in a burst (411 feed messages in the first second after 2 s, against 96). They are as old as the block was long.
- **Do the feeds disconnect?** Not in these runs, but there the exchanges freeze with us. So I tested a real websocket server in its own process, with our settings (ping every 20 s, 20 s to answer): after 0.5, 2 and 10 s it stayed connected and lost no message. After 45 s it was cut off (ping time-out). Real exchanges may cut off sooner. Not tested.
- No alarm says that a save is slow. The failed-save alarm needs an error, and a hang gives none.

**Proposal (not built).** One writer thread owns the journal. The loop hands it the rows and goes on. A hedge is released by the message that its rows are on the disk, so the rule "on disk before it is sent" stays. A save not back within a limit counts as a failed save, and the F4 rules start: wanted cancels leave, the other quotes go after the limit, the alarm is raised. To check first: the hand-over's cost on the hedge path, and the order of rows from the financing journal, which shares the connection.

## F4. Cancels during an outage

**(a) Built, no switch (a correction to 1ba0685).** A cancel the system wants is sent at once. Its row is kept and written first when the disk is back. This covers the kill switch, feed health, a stale quote, the maximum age and a quote whose amend is out.
- The maximum age did not run at all in an outage before. Now it does.
- An unwind's own cancel still waits, because its replacement could not follow.
- An amend is still refused in an outage. If the hedge venue moved against the quote, the quote is now cancelled instead. If the amend would only improve it, it stays.
- **A fault of my first version, found and repaired before any commit:** the timers now run in an outage, so a fill became known early, its 5 s residual clock ran out before the disk was back, and the hedge turned into an unwind. With an amend that was never confirmed, that unwind never comes (see below). After 12 s away the old core hedged in three of four cases, my first version in none. Now a hedge that waits for the disk stays first in line, and all four are hedged once (3 s and 12 s, amend timed out before or during the outage). The same holds if the breaker trips meanwhile. Without an unconfirmed amend a breaker trip still orders the unwind, as before; it leaves when the disk is back.
- **Time stamps:** a hedge released by the disk's return was stamped with its old due time (5.0 s for one that left at 12.0 s; 1ba0685 does the same). It is now stamped when it leaves, so the ledger shows the real wait.

**(b) Built, off.** `oms.journal_outage_limit_s`: after an outage longer than this, every resting maker quote is cancelled. `JOURNAL_OUTAGE_ALARM` goes to the operator channel with the open quantity and its age, again every 61 s (the channel drops a repeat within 60 s) until the disk is back or an operator action is done. Hedges and unwinds wait. The operator channel itself (`operations.alerts_outbound`) is off in v1_20, so today the alarm reaches only the ledger.

| test | on 1ba0685 | now |
|---|---|---|
| kill switch in an outage cancels every quote at once | fails: no cancel sent | passes |
| withdrawn quote, sweep, maximum age, amend out | fails: no cancel sent | passes |
| 100 ms outage cancels nothing, also after a quiet spell longer than the limit | fails: no such setting | passes |
| outage past the limit leaves no quote; alarm, exposure, age, repeats | fails: no such setting | passes |
| fill before the cancel is confirmed: hedged once when the disk is back | fails: no such setting | passes |
| restart in the middle: no unknown order | fails: no such setting | passes |

With the unknown setting taken out of the tests, the old core was run again. The last three rows then fail on behaviour: the quotes are not cancelled. The 100 ms row passes there, as it should: the old core cancels nothing in an outage. The first version of the code was drafted before its tests; the tests for the two later repairs (stale amend, waiting hedge) were written first and failed first.

**Live speed, 12 s outage, limit 3 s: eight sessions in today's setup, one with the gateway.** Every quote still resting at 3.0 s was cancelled then. The two alarms I read named 1 SOL, 3.0 s old. In five sessions a fill came with the cancel, and each was closed once after recovery. The test feed injects such fills on purpose, so five is not a natural rate. In two sessions (both seed 41) the fill that came with the failed save stayed open. That was before the two repairs above. On the final code seed 41 was run once in each setup: flat both times, every fill hedged once, 12.1 s after the save failed.

## Found on the way: a fill that stays open for good (older than this order, not repaired)

**After an amend the venue never confirmed, one refused hedge leaves the fill open for good, without an alarm.**
- The replacement order stays "timed out, unconfirmed", and the plan refuses to unwind while that is so (`_finalize_plan_body`, `ORDER_TIMED_OUT_UNCONFIRMED`). Nobody asks the venue about the replacement.
- Same result on 1ba0685 and now, in the test rig and at live speed.
- **It needs no outage.** One hedge refused by the venue ("margin is insufficient") is enough: after 60 s the position is open, no kill switch, no alarm. An outage longer than the 5 s residual limit did the same; that part is repaired (F4a).
- At live speed the breaker tripped at 17 s, which stops new risk, but the position stayed open to the end.
- It follows from a rule of 20 November (N2: for the arb an unconfirmed replacement is never assumed gone), so I did not change it.
- Proposed: when the old order is known to be filled in full or ended, ask the venue about the replacement and settle it; and an alarm when an unwind is put off longer than the residual limit.

## F5. Disk space before it runs out

**Built, off.** `operations.disk_space: {warn_mb, hold_mb, every_s}`: the free space of the journal's volume is recorded at the start and every `every_s` seconds. Below `warn_mb` a warning, below `hold_mb` no new risk. Hedges, unwinds, cancels and closing quotes go on. Paper and order sessions only.

**A full disk behaves as any failed save for the journal alone.** Tested with sqlite's own "database or disk is full": no hedge, the fill in the ledger, and one hedge once there is room.

**Not met for a disk that is full for every file,** which is the real case, since all files share it. See F8.

## F6. A stop with the hedge partly filled

It was not covered: the stand-in venue filled every hedge whole. Added: the hedge fills 0.006 of 0.010 and the rest is cancelled. The process is stopped at every point, then restarted after 50 ms and after 30 s, one save on and off, gateway and loop. **Flat after every restart, one hedge for the remaining 0.004, nothing booked twice.** No code change was needed.

## F7. Is the wait needed? Yes

A test-only path lets the hedge go while the save fails, then the process stops and restarts.

| at the stop | hedged by the restart | left open, the other way |
|---|---|---|
| hedge filled in full (0.010) | 0.010 again | 0.010 |
| hedge partly filled (0.006) | 0.010 again | 0.006 |
| answer unknown, filled at the venue | 0.010 again | 0.010 |

- The same in all 24 cases (gap 50 ms or 30 s, both request paths, a venue that refuses a used order id and one that takes it again). Where the id is refused, the restart sends a new one.
- The restart reports the difference (an account problem on BINANCE, new risk held). Nothing closes it.
- **So sending without the save swaps an open fill of known size for a possible double hedge after a crash.** It is only safe if the restart first matches the venue's own hedge orders to the fill. That is not built.

**Option only: a second journal on another volume.** When the first save fails, the rows go to the second and the hedge leaves. It keeps "on disk before it is sent". It needs a second volume that does not fail with the first (Tokyo has one disk), and a restart that reads both. It does not help against a hang unless F3's writer thread is there too.

## F8. The other files (report only)

The live runs used the changed code, before the two later repairs of F4a, with v1_20. The recorder's result depends on its own I/O thread, which v1_20 switches on.

| file | its write fails | its write blocks | can a fill stay unhedged? |
|---|---|---|---|
| **Ledger file** (`ledger_stream.jsonl`; also the intent and timestamp files) | the error is raised in the middle of the work that wrote the row | the loop freezes, as in F3 (2 s: 2.19 s frozen, nothing handled) | **Yes, seen.** Bybit 2, Binance -1: the fill was booked, no hedge was sent, no alarm, and the session went on raising errors for 3.5 minutes until the test's time limit |
| **Recorder** | its own thread; the session closes itself (seen: ended within about 1 s, every fill hedged) | the loop goes on (2 s: 341 feed messages handled); more than 30 s closes the session | Not seen. A fill in the moment of closing has no valid book to hedge on (from reading) |
| **Financing journal** | the error is raised out of the funding step at each market event of the outage (test: 6 times over 100 minutes with two events each 10 minutes), then it stops by itself. **The funding booked meanwhile is right in the running session and lost at the next restart, without a warning** (test: 4 of 6 funding events left, 1.44 instead of 2.16 per venue) | the loop freezes: same connection as the order journal (from reading) | Possible (from reading): the work of that market event is cut off |
| **All files, one full disk** | the ledger file raises first | | **Yes, seen.** Bybit 2, Binance -1 |

**So the repair of 18 December covers a journal that fails alone, not a full disk.** `Ledger.record` writes the file inline, and the failed-save alarm is itself a ledger row. The financing journal needs its rows kept and written later, as the order journal does since 18 December. Proposed: a ledger file that can't be written keeps its rows in memory, raises one alarm, holds new risk, and never stops a hedge. The order journal stays the file a restart reads.

## F9. The hedge path on Tokyo, one save on

Done, 22 December 19:56 to 23 December 01:41 UTC. EXPLORATORY, mechanics only: no profit or loss is read, no order left the host.

### Result

1. **Our own part of a hedge is 7.1 ms typically in the gateway setup and 13.0 ms in today's.** On 14 December, with seven saves, it was 16.7 and 22.5.
2. **The gateway setup stays level for two hours; today's setup doubles** (11.9 ms in the first quarter, 23.9 in the last). The largest part of today's path, measured in the 23-minute run, is the exposure check (39%): it reads the whole history again each time. The two-hour run has no parts table.
3. **The clean-up pauses keep growing in both setups, and everything stands still during one.** The longest is 1.0 s after 23 minutes, 3.9 s (gateway) and 5.8 s (today) after two hours. Nothing in this order changes that.
4. **In the second hour today's setup nearly stopped trading: 24 hedges against 334 with the gateway, on the same recording.** It kept losing its order books: 1,788 book connections against 508. Its slower, growing handling fits this, but the cause was not isolated.
5. Every fill was hedged, once and in the exact quantity, in all six runs (2,978 fills).

### How it was measured

- Committed core `1ba0685`, so **without the F4 and F5 changes**. Files on the real disk. One run at a time, nothing else on the host (load below 1.0).
- v1_20, which has the single save on. Four settings are loosened so that it trades often enough to measure (clip 0.2, smallest clip 6, smallest edge -4.5 bps, no participation limit). History therefore builds up faster than in v1_20 itself, and so do the growth figures.
- "Gateway" also has `order_gateway`, `stream_amended_fills`, `pair_positions` and `running_totals` on. "Today" is v1_20 without them.
- The 23-minute runs use the 8 November recording, the two-hour runs a longer and quieter one. Do not compare the two lengths directly. Seed 41, one run per cell.
- The path runs from "fill report taken up" to "handed to the gateway" (today: to the start of the request).

### The whole path

Milliseconds, typical / 95% / 99% / maximum (number of hedges). Hedges that did not leave directly from a fill report are not in the path rows.

| | Gateway | Today |
|---|---|---|
| Own path, timers off, 23 min | **7.12 / 9.37 / 15.29 / 71.52** (485) | **13.02 / 25.51 / 35.23 / 155.83** (361) |
| Own path, timers on, 23 min | 7.62 / 9.75 / 14.78 / 17.10 (460) | 12.99 / 21.53 / 35.04 / 42.56 (349) |
| Own path, timers off, 2 hours | 7.00 / 11.21 / 14.71 / 17.30 (570) | 14.24 / 35.62 / 45.15 / 872.53 (199) |
| Fill to request, waiting included, all hedges, 23 min | 11.38 / 105.10 / 193.34 / 784.66 (585) | 30.76 / 256.46 / 601.57 / 1,463.57 (423) |
| Fill to request, waiting included, all hedges, 2 hours | 11.26 / 135.61 / 250.42 / 3,230.91 (716) | 34.72 / 323.15 / 846.91 / 3,444.22 (283) |

The maxima 71.5, 155.8 and 872.5 ms each hold one clean-up pause (64, 141 and 853 ms).

**The gateway's wait, not in the path above** (ms, 23 min, timers off, 485 hedges):

| Wait | typical / 95% / 99% / maximum |
|---|---|
| In the gateway's queue | 0.04 / 0.05 / 0.07 / 0.66 |
| Until the worker starts | 1.80 / 2.17 / 2.69 / 2.91 |

No hedge in the path rows waited over 1 ms in the queue, also not in the two-hour run (570 hedges).

### By part

23-minute runs with the timers on: 460 hedges (gateway), 349 (today). Typical / 95% / 99% / maximum. "Calls" is per hedge, "share" is of the mean.

| Part | Calls, gateway / today | Gateway, ms | Share | Today, ms | Share |
|---|---|---|---|---|---|
| Journal: database step to disk | 1.0 / 1.0 | 1.58 / 1.78 / 4.15 / 9.24 | 20.8% | 1.54 / 1.72 / 2.82 / 8.62 | 11.4% |
| Hedge decision: open the chain | 1.0 / 1.0 | 1.08 / 1.58 / 1.87 / 1.99 | 13.8% | 0.89 / 1.40 / 1.57 / 1.63 | 6.8% |
| Record: ledger row to file | 11.1 / 11.1 | 0.49 / 0.71 / 7.00 / 7.21 | 8.8% | 0.50 / 0.72 / 7.10 / 7.33 | 5.1% |
| Record: venue state for the routing row | 1.0 / 1.0 | 0.46 / 0.68 / 1.13 / 2.27 | 6.3% | 0.40 / 0.53 / 1.08 / 2.36 | 3.1% |
| Record: shadow route | 1.0 / 1.0 | 0.33 / 0.46 / 1.00 / 2.38 | 4.6% | 0.33 / 0.63 / 1.08 / 2.34 | 2.6% |
| Hedge decision: price cap | 3.0 / 3.0 | 0.32 / 0.62 / 0.69 / 0.72 | 4.6% | 0.28 / 0.49 / 0.54 / 0.57 | 2.2% |
| Record: plan economics | 2.0 / 2.0 | 0.31 / 0.42 / 0.46 / 0.49 | 4.1% | 0.27 / 0.35 / 0.36 / 0.44 | 2.0% |
| Record: ledger row | 11.1 / 11.1 | 0.29 / 0.34 / 0.37 / 0.89 | 3.8% | 0.30 / 0.37 / 0.42 / 0.51 | 2.2% |
| Journal: plan to text (all rows) | 1.0 / 1.0 | 0.25 / 0.38 / 0.88 / 1.09 | 3.6% | 0.26 / 0.37 / 0.86 / 1.00 | 2.0% |
| Exposure check after the booking | 2.0 / 2.0 | 0.26 / 0.39 / 0.42 / 0.46 | 3.4% | 5.25 / 11.19 / 12.17 / 14.97 | 38.8% |
| Book the fill: order state | 3.0 / 3.0 | 0.20 / 0.24 / 0.26 / 0.50 | 2.6% | 0.38 / 0.59 / 0.64 / 1.15 | 2.8% |
| Book the fill: ledger | 2.0 / 2.0 | 0.19 / 0.23 / 0.53 / 1.82 | 2.5% | 0.18 / 0.22 / 0.24 / 0.26 | 1.3% |
| Hedge decision: build the order | 1.0 / 1.0 | 0.18 / 0.28 / 0.36 / 0.45 | 2.4% | 0.16 / 0.24 / 0.27 / 6.59 | 1.3% |
| Router: venue checks and choice | 1.0 / 1.0 | 0.16 / 0.19 / 0.79 / 2.31 | 2.2% | 0.21 / 0.27 / 0.81 / 1.03 | 1.7% |
| Record: intent row to file | 4.0 / 4.0 | 0.10 / 0.14 / 0.41 / 0.80 | 1.4% | 0.12 / 0.16 / 0.47 / 6.69 | 1.1% |
| Hedge decision: carried dust | 2.0 / 2.0 | 0.10 / 0.15 / 0.18 / 0.19 | 1.4% | 0.11 / 0.15 / 0.16 / 0.17 | 0.8% |
| Execution layer: intent | 5.0 / 5.0 | 0.08 / 0.10 / 0.12 / 0.22 | 1.1% | 0.09 / 0.11 / 0.14 / 0.21 | 0.7% |
| Check: request rate limits | 3.0 / 3.0 | 0.08 / 0.10 / 0.11 / 0.65 | 1.1% | 0.08 / 0.09 / 0.10 / 0.61 | 0.6% |
| Journal: HEDGE_CHAIN | 2.0 / 2.0 | 0.08 / 0.10 / 0.12 / 0.81 | 1.1% | 0.08 / 0.09 / 0.11 / 0.55 | 0.6% |
| Private stream: match the report to the order | 1.0 / 1.0 | 0.07 / 0.13 / 0.15 / 0.17 | 1.1% | 0.08 / 0.10 / 0.12 / 0.13 | 0.6% |
| Execution layer: reservation and limits | 2.0 / 2.0 | 0.07 / 0.08 / 0.54 / 0.81 | 1.0% | 0.07 / 0.08 / 0.13 / 0.72 | 0.5% |
| Dispatch: the order's own steps | 1.0 / 1.0 | 0.07 / 0.09 / 0.11 / 0.13 | 1.0% | 0.08 / 0.09 / 0.11 / 0.12 | 0.6% |
| Gateway: queue and pick | 2.0 / 0.0 | 0.07 / 0.08 / 0.11 / 0.69 | 1.0% | none |  |
| Hedge chain state | 2.0 / 2.0 | 0.07 / 0.09 / 0.10 / 0.19 | 0.9% | 0.06 / 0.09 / 0.10 / 0.11 | 0.5% |
| Book the fill: money ledger | 1.0 / 1.0 | 0.06 / 0.07 / 0.09 / 0.10 | 0.7% | 0.05 / 0.06 / 0.08 / 0.11 | 0.4% |
| Timers due before the report | 1.0 / 1.0 | 0.04 / 0.09 / 0.10 / 0.15 | 0.7% | 0.16 / 0.41 / 18.94 / 24.46 | 6.1% |
| Parse the report | 1.0 / 1.0 | 0.04 / 0.05 / 0.07 / 0.08 | 0.5% | 0.04 / 0.04 / 0.06 / 0.07 | 0.3% |
| Journal: ORDER_STATE_UPDATE_APPLIED | 1.0 / 1.0 | 0.03 / 0.04 / 0.06 / 0.07 | 0.4% | 0.05 / 0.06 / 0.07 / 0.12 | 0.3% |
| Build and sign the request | 1.0 / 1.0 | 0.03 / 0.04 / 0.06 / 0.54 | 0.4% | 0.03 / 0.03 / 0.04 / 0.07 | 0.2% |
| Record: full-book cost | 1.0 / 1.0 | 0.03 / 0.04 / 0.06 / 0.78 | 0.4% | 0.03 / 0.04 / 0.06 / 0.08 | 0.2% |
| Hedge decision: size | 1.0 / 1.0 | 0.03 / 0.03 / 0.05 / 0.07 | 0.4% | 0.03 / 0.04 / 0.05 / 0.06 | 0.2% |
| Journal: ORDER_LIFECYCLE | 1.0 / 1.0 | 0.02 / 0.03 / 0.04 / 0.06 | 0.3% | 0.02 / 0.03 / 0.05 / 0.05 | 0.2% |
| Execution layer: route decision | 1.0 / 1.0 | 0.02 / 0.03 / 0.03 / 0.04 | 0.3% | 0.02 / 0.03 / 0.04 / 0.05 | 0.2% |
| Journal: DUST_ADJUST | 1.0 / 1.0 | 0.02 / 0.03 / 0.03 / 0.07 | 0.3% | 0.02 / 0.03 / 0.03 / 0.04 | 0.2% |
| Check: own resting order | 1.0 / 1.0 | 0.02 / 0.03 / 0.03 / 0.08 | 0.3% | 0.24 / 0.57 / 0.63 / 1.05 | 1.9% |
| Check: request complete | 2.0 / 2.0 | 0.02 / 0.02 / 0.03 / 0.05 | 0.2% | 0.01 / 0.02 / 0.02 / 0.05 | 0.1% |
| Book the fill: plan state | 1.0 / 1.0 | 0.01 / 0.02 / 0.02 / 0.02 | 0.2% | 0.01 / 0.02 / 0.02 / 0.04 | 0.1% |
| Journal: CHILD_DISPATCH_STARTED | 1.0 / 1.0 | 0.01 / 0.02 / 0.02 / 0.04 | 0.2% | 0.01 / 0.01 / 0.03 / 0.04 | 0.1% |
| Check: lot, tick, minimum | 2.0 / 2.0 | 0.01 / 0.01 / 0.01 / 0.04 | 0.1% | 0.01 / 0.01 / 0.01 / 0.01 | 0.1% |
| Journal: PLAN_PARTIAL | 1.0 / 1.0 | 0.01 / 0.02 / 0.02 / 0.04 | 0.1% | 0.01 / 0.02 / 0.02 / 0.02 | 0.1% |
| Rest | 0.0 / 0.0 | 0.01 / 0.01 / 0.01 / 0.03 | 0.1% | 0.01 / 0.01 / 0.01 / 0.05 | 0.1% |
| Check: hedge book fresh and tradable | 2.0 / 2.0 | 0.01 / 0.01 / 0.01 / 0.04 | 0.1% | 0.01 / 0.01 / 0.01 / 0.02 | 0.1% |
| Hedge decision: book net of own takes | 3.0 / 3.0 | 0.00 / 0.00 / 0.01 / 0.03 | 0.1% | 0.00 / 0.00 / 0.01 / 0.01 | 0.0% |
| Check: reduces risk | 1.0 / 1.0 | 0.00 / 0.00 / 0.00 / 0.01 | 0.0% | 0.00 / 0.00 / 0.01 / 0.02 | 0.0% |
| Check: reduce only | 0.4 / 0.5 | 0.00 / 0.01 / 0.01 / 0.01 | 0.0% | 0.00 / 0.01 / 0.01 / 0.01 | 0.0% |

Together: the journal 2.03 / 2.46 / 4.58 / 10.56 ms (gateway) and 1.99 / 2.56 / 3.31 / 9.09 (today); it was 9.0 typically without the text on 14 December. All records 2.09 / 3.01 / 8.77 / 9.24 and 1.97 / 3.69 / 8.61 / 9.47.

### Two hours, by quarter

Each quarter is 30.4 minutes. Own path in ms, typical / 95% / 99% / maximum (hedges).

| Quarter | Gateway | Longest pause | Today | Longest pause |
|---|---|---|---|---|
| 1 | 6.82 / 10.44 / 13.73 / 15.39 (174) | 0.80 s | 11.89 / 30.16 / 38.71 / 872.53 (130) | 0.85 s |
| 2 | 7.14 / 13.09 / 14.72 / 15.73 (133) | 1.53 s | 16.95 / 41.08 / 45.15 / 45.15 (55) | 2.29 s |
| 3 | 6.84 / 11.10 / 15.64 / 15.64 (100) | 3.27 s | 20.78 / 35.81 / 35.81 / 35.81 (**9**) | 4.52 s |
| 4 | 7.19 / 10.76 / 14.71 / 17.30 (163) | 3.93 s | 23.85 / 28.54 / 28.54 / 28.54 (**5**) | 5.84 s |

Today's last two quarters hold 9 and 5 hedges: too few for more than a direction. One save takes 1.4 to 1.6 ms typically in every quarter of both runs, so the journal does not slow down as it grows.

### Clean-up pauses by length

Number of pauses during the run (those while starting and closing are left out).

| Length | Gateway, 23 min | Today, 23 min | Gateway, 2 h | Today, 2 h |
|---|---|---|---|---|
| under 1 ms | 4,395 | 4,306 | 13,645 | 13,878 |
| 1 to 10 ms | 405 | 429 | 1,599 | 2,641 |
| 10 to 100 ms | 3 | 3 | 51 | 140 |
| 0.1 to 0.5 s | 8 | 7 | 8 | 8 |
| 0.5 to 1 s | 3 | 4 | 4 | 3 |
| 1 to 2 s | 1 | 0 | 3 | 3 |
| over 2 s | 0 | 0 | 3 | 5 |
| **Longest** | 1.01 s | 0.86 s | 3.93 s | 5.84 s |
| **All full clean-ups together** | 5.4 s in 15 | 4.5 s in 14 | 19.8 s in 20 | 29.9 s in 21 |

Full clean-ups come less often as the run goes on, and each takes longer.

### Every hedge held for a stale book

| Run | At second | Held | A clean-up pause ended just before |
|---|---|---|---|
| gateway, 23 min, timers off | none | | |
| gateway, 23 min, timers on | 1,093 | 1.66 s | yes, 0.9 s long |
| today, 23 min, timers off | 388 | 1.37 s | no |
| today, 23 min, timers on | 388 | 1.39 s | no |
| today, 23 min, timers on | 765 | 1.76 s, two hedges | yes, 0.6 s long |
| gateway, 2 hours | 5,277 | 2.86 s | yes, 3.3 s long |
| today, 2 hours | 5,730 | 3.19 s | no |

Seven hedges in all; all were sent afterwards. Four of them follow a pause directly.

### What follows (not built)

- The growing pauses are now the largest single delay a hedge can meet. They need a repair of their own: find what the session keeps in memory, and let it go.
- `running_totals` and `pair_positions` remove the growth of the path. Both are off in v1_20 and wait for the owner.
- Before a long session in today's setup, the lost order books of the second hour need an explanation.

## Gates on the changed code

| gate | result |
|---|---|
| Targeted tests, 70 files | 2,661 passed, 0 failed, 3 skipped, 7 expected failures. On the first run two tests in `test_phase3.py` failed: stand-in objects without the renamed method, corrected |
| v1_18, 3-hour identity | equal, 26 of 26 files |
| G0 pins | PASS 32 / 0, self-test 15 of 15 |
| G3 | passed on the old core (F1). Stopped on the changed code: the owner asked to cut the full gates short |
| Full suite (G1) | passed on the old core (F1); not repeated, for the same reason |
| Order sessions, paper with real feeds, testnet | not run |

Committed on 23 December after the owner's yes ("Commit and push"): core `264a310`.

## For the owner

1. F2: is the exception to the switch rule confirmed? It would now also cover F4a (wanted cancels are sent at once).
2. Commit and push of F4 to F7: **yes, 23 December, done.**
3. The values, before anything is switched on: the outage limit, and the two space levels.
4. Which repair first: the fill that stays open after an unconfirmed amend, the ledger file that can't be written, the funding lost at a restart, the hanging save, or (F9) the growing clean-up pauses.

## Added in this order (follow-up)

- New files: none. New classes: none.
- `OMS.journal_hold`: one answer for the four places that ask whether the journal allows new risk.
- `OMS._journal_outage_step`: the outage limit, the quotes and the repeated alarm.
- `OMS._disk_space_step`, `ParentPlanStore.free_bytes`: the free space.
- `config._positive_ns`: refuses a limit that is not a number of seconds above 0.
- Settings, absent in every profile: `oms.journal_outage_limit_s`, `operations.disk_space`.
- Removed: `OMS._send_owed_cancels` and its two lists.
- Tests: 15 new in `test_private_stream.py` (each runs with and without the gateway), 1 rewritten there, 1 new in `test_core_hedge_scenarios.py`, 2 new in `test_session_breaker.py`; extended: `test_feed_health.py`, `test_phase3.py`.
