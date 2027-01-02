# Order F17 to F22 (31 December 2026)

## Where the order stands

| Step | State on 1 January 2027 |
|---|---|
| **F17** Ledger file | **a (report) and b to e (repair, tests): done, below. Committed on 2 January 2027 on the owner's yes** |
| F18 Stress test repair | Done before this order (outer `b08fae5`). In F15's two 2-hour runs a book was dropped 35 and 32 times; before the repair 503 times in the same recording (F14). The chains are gone |
| F19 Tokyo disk | Done before this order: reported, and 17 folders deleted on 31 December with the owner's yes |
| F21 (= F15) | Done, both days: "95% within 50 ms" NOT DECIDED (outer `3c7def9`). See `../hedge_delay_23dec/RESULTS.md` |
| F20, F22 | Not started |
| F16 | Reports a, b, c done. Built and OFF: b step 1 (fee read), a (records after the send). The fee read switch timed on Tokyo: shorter reply, no measurable change of the 95% level |

---

# F17a. What a failed write of the ledger file does (report, nothing built)

**When the ledger file (`ledger_stream.jsonl`) cannot be written, the error stops the program's work on the fill at that point. In 9 of the 25 points of a fill and its hedge, the hedge is not sent. At 4 of those 9 the fill then stays open for good, unless the venue reports it a second time. No alarm is raised.**

| | |
|---|---|
| Core / outer commit | `d2ba23c` / `e488fc4` |
| Profile, switches | the hedge settings of v1_20, `oms.fill_one_save` on, F16a's switch off. Nothing changed |
| Host, venues | The owner's Mac, stand-in venues. No order left it |

**Which sessions:** every paper and order session writes this file (on by default). A replay does not.

**Evidence**
1. **The kept result of 22 December (F8, F13):** a live-speed session with v1_20's rules. Its raw files were in a temporary folder and are gone; the printed output is kept. The ledger file failed at a fill and stayed away: Bybit 2, Binance -1, 62 errors, 3 fills booked, 1 hedge sent, no alarm, until the test's time limit at 225 s. That output does not show at which row it failed.
2. **New: the exact points.** The same fill, again and again, with the file failing at row 1, then row 2, and so on to the last. On both request paths (without and with the gateway), with one failing row and with the file away for 3 s. Measured with the repository's own test tools; the script is not in the repository.

## The exact points

One maker fill, one hedge. Rows numbered without the gateway (25 rows); the gateway has 29, and its first 9 are the same.

| The write that fails | What happens | Ends as |
|---|---|---|
| **1 to 3:** the fill's update, its order row, the fill row | Fill known to the order, no hedge planned. After rows 1 and 2 our own ledger does not have the fill either | **Open for good.** The check for leftover positions does not find it |
| **4:** the plan's change of state | Fill in the ledger, no hedge planned | **Open for good**, as above |
| **5 to 9:** hedge planned, up to "dispatch started" | The hedge exists and is never sent | Open during the outage, then closed again on the first venue (unwound), not hedged |
| 10 to 13 | Hedge sent, its answer handled late | Hedged |
| **14, 15** (gateway 18, 19): the hedge's own fill | Hedge done at the venue, **missing in our ledger** | The kill switch stops the session: our books say we are open, the venues say flat |
| 16 to 20, 22 to 25 | Hedged and booked | Closed |
| **21** (gateway 25): the plan's last change but one | Hedged and booked | The plan never closes in memory |

- **Reported a second time, points 1 to 4 are repaired** as soon as the file works again. An error in a private stream closes that connection, and the session asks the venue on reconnecting, so this is likely in a live session. It does not help while the file is still failing: that is what 22 December showed.
- A restart hedges points 1 to 4 correctly in every case. The order journal has the fill or the venue tells it.
- **One failing row is enough.** The outcome is the same as with 3 s away.
- **No alarm** at any point; at 14 and 15 only the kill switch's own row.

## The order journal at the same points (the repair of 18 December, `1ba0685`)

| | Ledger file fails | Order journal fails alone | Both fail together |
|---|---|---|---|
| Fill booked to the end | no | **yes, always** | no |
| Hedge | not sent at points 1 to 9 | waits, then goes once at a fresh price | not sent at points 1 to 9 |
| Open for good (not told again) | points 1 to 4 | **none** | points 1 to 4 |
| Ledger wrong | 1, 2, 14, 15 | **none** | 1, 2, 14, 15 |
| Alarm | none | **always** | at 22 of 25 points; none at 1, 2 and 10 |
| New risk refused | no | **yes** | yes, where the journal's failure is noticed |

What `1ba0685` does and the ledger file does not: it catches the error, keeps the row in memory, finishes the work, raises one alarm, holds new risk and tries again every 100 ms. **Its own alarm is a ledger row, so with both files failing the alarm itself raises the error.**

## What I propose for b to d (not built)

**Reuse note (draft).**
- **EXISTS:** `LivePaperSession._write_waiting_rows` (since F16a every row goes to the files through one queue in memory), `OMS.journal_hold` (the one question before new risk), `OMS._journal_failed` / `journal_ready` (alarm once, try again every 100 ms), `FinancingJournal`, `alerting.py` (outbound alarms run before the file is written, so they work when it fails).
- **CHANGE:** those. A row that cannot be written stays in the queue, in order; the error goes no further; one alarm `LEDGER_FILE_FAILED`; `journal_hold` refuses new risk until the rows are written. A half-written line is cut off before the next try. The financing journal keeps its rows the same way.
- **NEW:** no file, no class. A few functions inside those modules, listed when written.

**Three things only the owner can decide**

1. **With a switch or without?** The order says a switch, OFF, unless excepted in writing. With a switch v1_20 keeps the fault until it is pinned again. The repair of 18 December went in without one. **I suggest the same here:** it acts only after a failed write.
2. **A disk that stays full.** The hedge must be saved before it is sent (F7: otherwise a restart can hedge twice). So with both files failing, a repaired ledger file still leaves the hedge waiting until there is space. "Hedged or flattened" then needs one more thing. **I suggest a reserve:** a file of about 50 MB (ASSUMED) made at the start and deleted when a save fails for lack of space, so that open fills can be hedged and saved. It helps against a full disk, not against a broken one; there the alarm repeats every minute.
3. **The limit for a save that blocks (d).** The disk's own longest was 30 ms in 262,405 saves. Memory clean-ups during a save look the same from outside and reach 2.9 s. **I suggest 1 s, with the clean-up's time taken out** (ASSUMED until the owner sets it).

## Added in this order (F17a)
- Files, classes, functions, switches, tests in the repository: none, apart from this report.

---

# F17b to e. The repair (core and tests, committed 2 January 2027)

**Owner, 31 December: "Yes, no switch".** The written exception to the switch rule. The 50 MB reserve and the 1 s limit for a blocked save are my suggestions, used as announced and **ASSUMED** until the owner sets them.

## Reuse note (written before the code)

**How searched:** every `.write(`, `.flush(`, `open(` and `fsync` in the paper session, the session, the order manager, the alerting module and the recorder; the callers of `journal_hold`, `_journal_failed`, `request_stop`, `append_event` and `save_state`; the kept output of the 22 December runs.

**One finding changed the plan.** On 22 December, with every file failing, the session ended 0.4 s after the first failure with Bybit 2 and Binance -1. The **recorder** stops the session at once when it cannot write, whatever is open. Repairing the ledger file and the journal alone would not have helped on a full disk.

| | EXISTS | CHANGE | NEW (functions only) |
|---|---|---|---|
| Ledger, intent and timestamp files | `LivePaperSession._row_to_file`, `_write_waiting_rows` (one queue since F16a), `_write_row` | A row leaves the queue only when it is written; a half-written line is cut off before the next try; the error goes no further | the failure, the next try and the append |
| No new risk | `OMS.journal_hold`, asked by every way to new risk | It also answers for the other files. It never stops a hedge or a cancel | none |
| Full disk | `ParentPlanStore.free_bytes`, `OMS._journal_failed`, `_save_held` | After a "full" error the reserve is freed and the save tried again at once | make the reserve, free the reserve |
| Recorder | `LiveFeedService._fail_closed_on_persistence`, `cancel_quotes_for_shutdown`, the session's ticker | With something open: no recording any more, quotes cancelled, no new risk, and the stop comes when nothing is open. With nothing open: as before | the recorder lets go of its files; the question "is something open" |
| Financing journal | `FinancingJournal`, `PeriodicSettlement.checkpoint` | Rows are kept in memory and written later in one step, events before the checkpoint | the failure and the next try |
| Alarms | `alerting.ALARM_EVENT_TYPES`, `OutboundAlerts` | New names; an alarm the alert file cannot take also goes to the error output | none |
| Blocked save | none for a save; the stress test has a clean-up timer | | one timer around each save |

No new file, no new class.

## What was built

**A failed write no longer stops the work on a fill.**

| What fails | Now |
|---|---|
| **Ledger, intent or timestamps file** | The row stays in memory, in order, and is written at the next run of the ticker once the file works again, normally within 100 ms. Half a row is cut off. **The hedge doesn't wait for this file.** Alarm `LEDGER_FILE_FAILED`, repeated every 61 s; no new risk until the rows are down (and, with `durable`, synced) |
| **Order journal** | As since 18 December: the hedge waits for the save, then goes once; too old, it is closed on the first venue |
| **Full disk** | The 50 MB reserve is deleted and the save tried again at once, so **the hedge leaves during the outage.** Alarm `DISK_RESERVE_USED`. No new risk until a restart. The recording ends, so that it does not fill the space again, and **the session stops once nothing is open** |
| **Recording** | Something open: it goes on without a recording, quotes are cancelled, no new order but what closes, and it stops when nothing is open. Nothing open: it stops at once, as before. Alarm `RECORDING_FAILED` in both cases |
| **Financing journal** | Funding, loans and forced fills wait in memory and are written in one step, events before the checkpoint. Alarm `FINANCING_JOURNAL_FAILED`; no new risk |
| **A save over 1 s** | Alarm `SAVE_BLOCKED` after it. Python's clean-ups are taken out |

**What acts in normal operation too, without a switch** (the rest only after a failure). F17a said the repair "acts only after a failed write"; these four go beyond that, so the owner's yes to the commit has to cover them:
1. The 50 MB reserve beside the order journal, made at the start of a session that has one (0.2 s on the Mac), deleted at a clean end. With no room for it: alarm `DISK_RESERVE_MISSING` and no new risk in that session.
2. The funding engine's start time goes into the journal with its first checkpoint, not with the first settlement. A stop before that lost what had been booked in between.
3. The three files are written without Python's buffer. The same rows, in the same order. A ledger row costs about 7 microseconds instead of 5, about 0.05 ms for a fill and its hedge.
4. A timer on Python's memory clean-ups and around each save.

**The recorder part was not in the text the owner said yes to.** It follows from "all files failing together" in the order, and it acts only after a failed recording.

**No entry goes out after a failed write.** The hold on new risk was asked only before the entry's own rows were written. When one of those rows was the write that failed, the entry still went out. It is now asked again at the last step before the order is handed over, and for a quote that waited in a queue. Hedges, unwinds, closing quotes and the second leg of a package that is already out do not ask.

**Two threads.** The cancel-on-disconnect heartbeat runs in a worker thread and writes rows of its own. A lock keeps each row whole and written once. No other lock is on the way from the ledger to the files, so the two threads can't block each other. This was always possible; the new queue of waiting rows made it matter.

## Tests (seen failing first)

- **Every point of a fill and its hedge**, at the pinned profiles' own hedge settings (v1_9s, v1_15, v1_16, v1_20), with and without the gateway: the ledger file failing once, for 3 s, and together with the order journal. Each time one hedge, flat at the venues, ledger the same as the venues, the plan closed, one alarm, a new entry refused, and afterwards the file holds every ledger row once, in order. The journal alone: the tests of 18 and 23 December.
- **Every step of an entry**, for the ledger file alone, a full disk with the reserve, and the order journal finding the disk full: an order is handed over only before the failure, never after it. Before the fix it went out at 84 of the failing steps, over all profiles.
- Two threads writing 1,500 rows each to both files: every row once, whole, in order. Without the lock this test fails.
- A real fault, not a stand-in: a process that may not make its files larger. And a disk that takes the rows but fails at the sync.
- The reserve: used for a full disk, not for a broken one.
- Funding booked in an outage, with a restart before and after the first checkpoint: every settlement once, the same amounts.
- The recorder, with and without its own thread, and the service's log: market data goes on until nothing is open.

**Live speed, the 22 December case again** (45 s of recorded market, v1_20, files failing at the first fill after 12 s; "broken" = every file for 6 s):

| Case | Fills | End at the venues | Alarms |
|---|---|---|---|
| No fault | 66 | Bybit 1.9, Binance -1.9 | none |
| Ledger file, 6 s | 42 | 1.0, -1.0; a quote already resting was filled at 0.5 s and hedged at once | failed at 0 s, recovered at 6.1 s |
| Order journal, 6 s | 2 | flat | failed at 0 s, recovered at 6.1 s |
| Recorder | 2 | 0.2, -0.2, then stopped | recording failed |
| **Full disk** | 2 | **0.2, -0.2: hedged at once**, then stopped | reserve used, ledger file failed and recovered, recording failed |
| **Every file broken, 6 s** | 2 | **flat: closed after 6 s**, then stopped | all three, and both recoveries |

On 22 December the full case ended at Bybit 2, Binance -1 with no alarm.

**On a disk image that was really full** (60 MB, the Mac; the journal emptied first, so that a save needs new space): the database says "database or disk is full", as assumed. With the reserve: reserve given back, rows written, fill booked, hedge sent 1 ms later, next entry refused. Without it the disk still had room for the hedge's own save; both alarms came just after, and the next entry was refused. So this run shows that the reserve works, **not** that the hedge would have been stuck without it; the tests show that.

## Limits

1. **An alarm in v1_20 is a line in a file** (`alerts.jsonl`) and, when that fails, on the error output. Nobody is called. The Telegram sink exists and is off.
2. **A broken disk that isn't full:** the hedge waits for the order journal (a hedge that is not saved can be sent twice after a restart). The reserve can't help.
3. **A save that never returns raises nothing:** the program stands still. Only something outside it can see that.
4. **No time limit without a recording.** A fill that can't be closed keeps the session alive, with an alarm every 61 s, until the operator or the run length ends it.
5. **A kill during the outage** loses the rows in memory. The order journal and the venues still give the right position; funding is worked out again; **a forced fill held only in memory is lost.**
6. After a failed sync Linux may drop data it had accepted. A later sync that works does not prove those rows are on the disk.
7. **Quotes that already rest stay out while only the ledger file fails.** They keep following the market (an amend is stopped by a failed order journal, not by this file), can be filled, and those fills are hedged. No new quote goes out. Cancelling them would be a further change, for the owner to decide.
8. In an outage longer than 50,000 market rows, further market rows of `paper_timestamps.jsonl` are dropped and counted. Ledger rows never are.
9. With the order journal away for 5 s the hedge can't leave, so the circuit breaker trips and no entry follows after the recovery either. That is why the journal case has 2 fills. The old code does the same.
10. Simulated venues, on the Mac. Not run on Tokyo; no order left the host.

## Gates

On core `d2ba23c` and outer `3c7def9` plus the uncommitted changes of F17, from a frozen copy. No file in `src` or `tests` changed until the last check.

| Gate | Result |
|---|---|
| G0 | PASS, 32 passed, 0 failed |
| v1_18 3-hour identity | 26 of 26 files the same |
| G1, full suite | 5,879 passed, 0 failed, 4 skipped, 14 expected failures |
| G3, v1_9 on 29 October | 14 of 14 files the same |
| 54 test files that touch the changed modules, run before | 3,230 passed, 0 failed, 2 skipped |

- **The two replays had to be started a second time.** The first time the frozen copy lacked the `profiles` folder and they ended at once. Same code both times.
- **One timing test failed once** in a smaller targeted run: the recorder's rotation took 8.1 ms once, against a limit of 5; the eleven others took 1.0 to 1.2. It passed in the full suite and then 10 of 10 times each on the old and the new code.
- A replay does not write these files while it runs, so the identity runs show that nothing else changed. They do not test the repair; the tests and the live-speed cases do.

## Added in this order (F17b to e)
- New files, new classes, switches, profile keys: **none.**
- **Functions.** `paper_live.py`: `_new_file`, `_row_bytes`, `_append`, `_write_in_order`, `_stamps_to_file` (the files), `_file_failed`, `_retry_files`, `_files_step`, `_sync_files` (the outage), `_on_recording_lost`, `_save_timer`, `_gc_timer`, `_guard_the_disk`. `live_feed.py`: recorder `_goes_on`, `give_up`; service `_write_failed`, `_recording_goes_on`, `stop_when_closed`, `_recorder_thread_failed`. `oms.py`: `disk_full`, `financing_failed`, `_financing_step`, `work_open`. `plan_store.py`: `reserve_path`, `make_reserve`, `free_reserve`. `financing_journal.py`: `waiting`, `_write`, `flush`, `_put`. Each does one step of the table above; the functions named in the reuse note are changed, not copied.
- **Alarm names:** `LEDGER_FILE_FAILED`, `LEDGER_FILE_RECOVERED`, `FINANCING_JOURNAL_FAILED`, `FINANCING_JOURNAL_RECOVERED`, `DISK_RESERVE_USED`, `DISK_RESERVE_MISSING`, `RECORDING_FAILED`, `SAVE_BLOCKED`.
- **ASSUMED values:** 50 MB, 1 s, 50,000 market rows.
- **Tests:** in `test_private_stream.py`, `test_paper_queue_sim.py`, `test_feed_failures.py` and `test_financing_restart.py`, in the classes that were there.
