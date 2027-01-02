# Order F17 to F22 (31 December 2026)

## Where the order stands

| Step | State on 2 January 2027 |
|---|---|
| **F17** Ledger file | **a (report) and b to e (repair, tests): done, below. Committed on 2 January 2027 on the owner's yes** |
| F18 Stress test repair | Done before this order (outer `b08fae5`). In F15's two 2-hour runs a book was dropped 35 and 32 times; before the repair 503 times in the same recording (F14). The chains are gone |
| F19 Tokyo disk | Done before this order: reported, and 17 folders deleted on 31 December with the owner's yes |
| F21 (= F15) | Done, both days: "95% within 50 ms" NOT DECIDED (outer `3c7def9`). See `../hedge_delay_23dec/RESULTS.md` |
| **F20** Evidence for `paper_events_from_recording` | **Done (2 January 2027), section "F20".** Same files. Not ready for v1_20 then: a half-written last line in the recording lost the end-of-session files. **Both repairs built and committed the same day (core `c16c16c`). On in v1_20 since 2 January on the owner's yes, pinned again at `4312eb20`, section "The recording switch on in v1_20"** |
| **F22** Two reports | **Done (2 January 2027), section "F22".** Messages already received: keep the book, but the hedge must then wait. Price moves after fills: never worked out in a paper session; best done at its end. **Built the same day on the owner's yes, and on in v1_20 since, pinned again at `1f55410c`, last section** |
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
11. **Found on 2 January (F20):** on a full disk, a session longer than about 11 minutes still loses its summary and other end-of-session files: they need more than the 50 MB reserve. Orders and fills are safe in the ledger stream. **Repaired on 2 January (core `c16c16c`), section "F20 repairs".**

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

---
# F20. Evidence for `operations.paper_events_from_recording` at v1_20's rules (2 January 2027)

**Evidence only: no code, no profile changed.** The switch: a session keeps each market message's row number instead of the message, and reads the messages back from its own recording when it ends.

## Reuse note and plan (written before any run)

- **EXISTS:** the switch (`LivePaperSession._events_from_recording`, `paper_live.py`), its tests (`test_recorded_replay_order.py`: a feed of a few messages), the stress test's recorded market (`scripts/stress_feed.py --burst`), the kept two-hour runs of F14 on Tokyo. Searched by the switch's name in the source, tests, profiles, scripts and reports.
- **CHANGE:** none.
- **NEW:** none in the repository. The measuring scripts stay outside it (`~/cmft_conc/f20/`), as in F14 and F17.
- **The TEST copy:** v1_20 loaded from its file, the switch set for this run only (`--burst-set`). Not v1_21, which lacks some of v1_20's rules.
- **Code:** core `c8110d6`, outer `b84af3f`. All earlier evidence on this switch is older than F17's repair, after which a session can go on without its recording.

| Question | How |
|---|---|
| 1. Same files? | One run that keeps both: the messages as today, and the row numbers. At the end the rebuilt file is compared with today's, byte by byte. Two separate runs can't be compared: they run on the clock |
| 2. Recorder fails or lags? | Each case with the switch off and on: a half-written last line, a failure with a fill open, a failure before anything is written, a writer that hangs, a writer that is late and recovers |
| 3. Memory and pauses at the end? | Memory before the end, and its peak in each step of the end; the clean-ups in those steps; the time from stop to finish |

## Result

**Don't put the switch in v1_20 yet.** It gives the same files and much shorter pauses while trading. But when the recording ends in a half-written line, as on a full disk, or when one of its files has been moved, the session loses its summary and nearly all its end-of-session files. With the switch off it keeps them. Two small repairs would remove that (below; not built).

| Question | Answer |
|---|---|
| 1. Same files? | **Yes.** 42 files either way, in three sessions of 45 s, 17 min and 23 min |
| 2. Recorder fails or lags? | **Trading is the same. The end of the session is not:** in two kinds of failure it breaks off |
| 3. Memory and pauses at the end? | **Same peak of memory, about 3 s longer.** While trading: 318 MB instead of 822 MB, longest pause 68 ms instead of 284 ms (after 23 min) |

All on the Mac, recorded Tokyo market at live speed, simulated venues, no network. 25 sessions. P&L was not looked at.

## 1. The same files

One session keeps both the messages and the row numbers. At its end the process is copied: one copy ends with the switch on, the other with the messages kept in memory.

| Session | Messages | Fills | Files | Equal byte for byte |
|---|---|---|---|---|
| v1_20's rules, small clips and a low edge limit so that it trades | 2,345 | 62 | 42 and 42 | 38 |
| The same, 23 min | 65,842 | 536 | 42 and 42 | 38 |
| **v1_20's rules exactly**, 17 min | 50,223 | 4 | 42 and 42 | 38 |

- **The other four files** (`data_quality_defects.jsonl`, `data_quality_report.json`, `time_integrity_report.json`, `paper_summary.json`) differ only in the time they were created, the checksums over that time, and the switch's own line in the summary.
- `canonical_events.jsonl`, the file the switch rebuilds, is equal in all three.
- **Why the switch was taken out of v1_20 on 10 December:** one test (GuardB) failed. It still fails with the switch on, but only because the test hands messages to the session without the recorder. A real session can't do that: every message reaches it through the recorder.

## 2. The recorder fails or lags

| Case | Off: files, summary | On: files, summary | On: messages missing in the end file |
|---|---|---|---|
| Half-written last line, just after a fill and its hedge (two cases) | 42, yes | **5, none** | all |
| Half-written line in the very first write | 39, yes | **5, none** | all |
| **A really full disk** (disk image of 80 MB) | 42, yes | **5, none** | all |
| Write refused, no byte written | 42, yes | 42, yes | 14 of 744 |
| Recorder hangs 3 s, then recovers | 42, yes | 42, yes | 0 |
| Recorder hangs 34 s: the session stops at the 30 s limit | 42, yes | 42, yes | 0: it caught up before the end |
| Recorder hangs 70 s: the same stop | 42, yes | 42, yes | **1,593 of 2,196** |
| A recording file moved or renamed during the session | 42, yes | **5, none** | all |

- **Cause of the first group:** `_events_from_recording` reads each line with `json.loads` and no guard. A full disk cuts the last line, the read fails, and the session's end breaks off there. It doesn't happen on every full disk: in the run with a small reserve below, no line was cut.
- **Cause of the last case:** a missing row is an error by design, and the error comes before the summary is written. Nothing in the platform moves a live session's files; an outside job that compresses finished recording files would.
- **What is left with five files:** the ledger stream (every order and fill), the intent journal, the time stamps, the alarms and the journal's manifest, plus the recording up to the failure. Rebuilding the rest from them was not tried.
- **Trading:** in every case, off and on, the two venues' positions were equal and opposite at the end. A late recorder held new quotes the same way (3 s hang: 129 and 128 times).
- A recording that fails loses its last messages from `canonical_events.jsonl` with the switch on, because they were written nowhere. With it off they are there. The summary states the number.

### A gap in the F17 repair, with the switch off too

*(Repaired on 2 January, see the last section. This is how it was.)*

**On a full disk, a longer session loses its summary either way.** At the end the 50 MB reserve is given back, but the end-of-session files need more: 105 MB for `canonical_events.jsonl` alone after 23 minutes. That file passes 50 MB after about 11 minutes at this recording's rate.

Shown with a 3 MB reserve and a 48 s session: "No space left on device", no summary, off and on. Orders and fills are safe in the ledger stream. F17's own full-disk runs were all short, so they did not show it (now limit 11 there).

## 3. Memory and pauses at the end

Side by side, 23 minutes, 65,840 messages, 476 fills (off) and 524 (on):

| | Off | On |
|---|---|---|
| Memory just before the end | 822 MB | **318 MB** |
| **Peak of memory at the end** | **954 MB** | **993 MB** |
| From stop to finished | 10.5 s | 13.1 s |
| of this, reading the recording back | none | 2.4 s |
| Full clean-ups at the end | 1: 373 ms | 12: eleven of 9 to 174 ms, then one of 335 ms |
| Full clean-ups while trading | 14, longest **284 ms** | 10, longest **68 ms** |

**Two hours** (the kept Tokyo runs of F14, both without the test's own records: 272,000 messages off, 262,000 on; older core `d4b3807`, the reading-back unchanged since):

| | Off | On |
|---|---|---|
| Memory after 120 minutes | 2,917 MB | 1,009 MB |
| Peak of the whole run, end included | 3.4 GB | 3.5 GB |
| Full clean-ups at the end | 1: 4.7 s | 18: seventeen of 27 ms to 1.6 s (8 s together), then one of 3.4 s |
| Last of them over, after the stop | about 42 s | about 61 s |

- **The switch does not lower the memory a host needs.** At the end the whole list comes back. About 13 KB a message; at the limit of 2,000,000 messages (about 15 hours) that is more than 20 GB either way (estimate).
- **The pauses at the end reach no order:** the feeds, the orders and the private streams are closed by then. They only delay the moment the session has finished and can be started again.
- **What the switch is for is the time before:** in F14, after about 53 minutes, a pause of 1.5 s without it and 0.2 s with it.

## Proposal (built the same day, see the last section)

1. **Half-written line:** when the recording has failed, stop reading at the first line that can't be read and count the rest as missing, as is done now for lines that are absent. A few lines in `_events_from_recording`, no switch value changes, a test with a cut line.
2. **The end never loses the summary:** if the messages can't be read back, or the message file can't be written (moved file, full disk), record an alarm, go on without that file, and write the summary and the others, smallest first. This also closes the gap above for the switch off.
3. Then the owner decides on the switch in v1_20 and the new pin.

Not proposed: a larger reserve. The end-of-session files grow with the session, so no fixed size is enough.

## Limits

- Simulated venues, the Mac, recorded market. Longest run here 23 minutes: the recording has a reconnection after that, which the stress test can't cross.
- Memory and pauses at two hours are from F14, which did not time each step of the end.
- Off and on are separate sessions in parts 2 and 3, so their fills differ a little.
- Moved files were tested by renaming the file just before the end.

## Added in this order (F20)

- Files, classes, functions, switches, tests in the repository: none.
- Outside it: `~/cmft_conc/f20/` (`f20.py`, `cmp.py`, `run.sh`, `faults.sh`, `disk.sh`, `big.sh`, `out/`).

---
# F20 repairs: the end of a session keeps its summary (2 January 2027, committed on the owner's yes, core `c16c16c`)

Owner, 2 January: "Build the repairs" (the two of F20's proposal).

## Reuse note (written before any code)

- **EXISTS:** `LivePaperSession._events_from_recording` and `finalize` (`paper_live.py`), `write_session_artifacts` (`runner.py`, one writer for replay and paper), F17's reserve and alarms (`alerting.py`). Searched: every writer and reader of the end-of-session files in the core, `new_backtest`, the tests and the scripts.
- **CHANGE:**
  - `_events_from_recording`: reading stops at the first line, file or folder that can't be read; the rest is counted. Its option `strict` goes: what was an error that ended the session's end is now an alarm.
  - `finalize`: the large files are written through one guard; the summary follows in every case.
  - `write_session_artifacts`: takes that guard as an option. Without it (every replay) nothing changes.
  - `alerting.py`: one alarm name more. `cli.py`: a session with an incomplete end leaves with an error code, as it did when it broke off.
- **NEW:** three small methods in `LivePaperSession`. `_end_file` writes one end-of-session file or step and survives a failure; `_end_problem` records what is missing; `_write_summary` writes the summary last, with that list in it. Nothing existing fits: F17's `_file_failed` keeps rows and tries again, which is no use for a file written once at the end.
- **The order of the files stays.** "Smallest first" would change the normal path and the replays. Instead a large file that fails, or that leaves almost no space, is removed, so the small files and the summary have room.
- **No new file, no new class, no switch.** F17's repair has the owner's written exception ("Yes, no switch"), and the second repair is its gap. It acts only when a file can't be read or written, or when almost no space is left.

## Result

**Every one of the 22 failure sessions now keeps its summary, and every session still ended with equal and opposite positions.** A normal session's end files are the same as before.

| Case | Switch off: before, now | Switch on: before, now | On: messages missing in the end file |
|---|---|---|---|
| Half-written last line (two cases) | 42 files, 42 | **5 and no summary, 42** | 3 of 740; 1 of 1,843 |
| Half-written line in the very first write | 39, 39 | **5 and no summary, 39** | 3 of 5 |
| A recording file moved away | 42, 42 | **5 and no summary, 42** | all 1,595 |
| Write refused, no byte written | 42, 42 | 42, 42 | 14 of 746 |
| Recorder hangs 3 s or 34 s | 42, 42 | 42, 42 | none |
| Recorder hangs 70 s | 42, 42 | 42, 42 | 1,593 of 2,196 |
| **A really full disk, 80 MB** | 42, 42 | **5 and no summary, 42** | 3 of 2,517 |
| **A really full disk, 33 MB**, reserve 3 MB: a long session's end at a short session's size | **no summary, 37** | **no summary, 37** | not written |

On the 33 MB disk the files not written are the large ones: `canonical_events.jsonl`, `ledger.jsonl` and the three files of the structured logs. `ledger_stream.jsonl` holds the same rows as `ledger.jsonl`.

## What changed

1. **The recording is read back as far as it can be.** At the first line, file or part that is missing or can't be read, reading stops and the rest is counted. It also checks that the parts are numbered without a gap and hold as many rows as were recorded. Otherwise a part missing in the middle would shift the count, and the session would take other messages for its own without a word.
2. **A large file never costs the summary.** If one can't be written, it is removed and the end goes on. It is also removed when it leaves too little room for the files after it: less than 1 MB and twice the ledger's size.
3. **If the reports themselves can't be written,** the large files go, and the summary is written with what the session knows: orders, profit and loss, fees, positions, cash and the kill switch. Its status is then `REPORTS_NOT_WRITTEN`.
4. **It is never silent.** One alarm (`END_OF_SESSION_INCOMPLETE`) for each thing missing, a list in the summary, error code 2 from the command, and FAIL in the session audit.

**Without a switch.** The owner's "Yes, no switch" was given for F17; this extends it. Nothing here runs while the session trades. In one case it acts although no write failed: point 2, on an almost full disk.

## Checks

- **Normal end, the code of `c8110d6` against this one:** the same deterministic session four times, switch off and on, 152 files: 128 equal byte for byte, 24 differ only in clock times.
- **Tests:** 7 new, in existing classes, each seen to fail before the code that it checks. Two more runs in the existing off and on comparison, with a new recording part after every message.
- **Changed expectation:** a message that the recording doesn't hold was an error that broke off the end (`RuntimeError`). It is an alarm and error code 2 now.
- **Gates, all on the committed code:** G0 PASS (32 checks); v1_18, 3 hours: 26 of 26 files identical; G1 (all tests): 5,885 passed, 0 failed; G3 (v1_9, 29 October): 14 of 14 files identical.

## Limits

1. **"1 MB" is ASSUMED.** In 18 sessions of 0.5 s to 23 minutes the small files took at most the ledger's size and 0.25 MB. If it is too little, point 3 still saves the summary.
2. **After a lost recording, `canonical_events.jsonl` may be the only copy of the last market messages** (switch off). On a full disk it still goes, for the summary. Orders and fills are in the ledger stream.
3. Large files that fit and are then removed, and the status `REPORTS_NOT_WRITTEN`, are shown by tests only. In the runs on a full disk the largest file never fitted.
4. A disk that refuses even the summary after the large files are gone still ends the session with an error.
5. If the reports fail, the one being written may be left cut off. The summary names the step, not the file.
6. Runs on the owner's Mac, recorded market, simulated venues. No order left it. Not synced to the VMs.

## Proposal

`paper_events_from_recording` in v1_20: what F20 found against it is repaired. It would save about 500 MB and shorten the longest pause from 284 to 68 ms after 23 minutes. What stays: after a recorder failure, the end files lack the messages that were not written. It needs the owner's yes, as an exception to the pin, and a new pin.

## Added in this order (repairs)

- **New files, new classes:** none.
- **New functions, `paper_live.py`:** `_end_file` (one step of the end, survives a failure), `_end_problem` (the list and the alarm), `_write_summary` (the summary last, with the list).
- **Changed:** `_events_from_recording` (stops and counts, no `strict`), `finalize`; `runner.write_session_artifacts` (options `large_file` and `period_ns`, used by paper sessions only); one alarm name; the command's error code; one check in the session audit.
- **Tests:** in `test_recorded_replay_order.py` and `test_session_audit_inputs.py`.

---
# The recording switch on in v1_20 (2 January 2027)

Owner, 2 January, in this session, to "Turn paper_events_from_recording on in v1_20 alone, and pin it again?": "Yes, turn it on". An approved exception to the pin.

## Reuse note (written before the change)

- **EXISTS:** the switch `operations.paper_events_from_recording` (built 4 December, in v1_21 and v1_22), its schema entry and its tests; the pin block in `GATES.md` and the G0 check.
- **CHANGE:** one line in `profiles/perp_perp_maker_taker_v1_20.yaml`; the pin; the switch's note in `new_backtest/profiles.py`; the tests that say where the switch is on.
- **NEW:** nothing. No core code changes.

## Result

**On in v1_20, pinned again: `1e91465e` -> `4312eb20`** (`4312eb204a73b457d22dca6877006bdb149ae34e7365dc7948a06ea9314c2665`). One setting was added; every other value of the profile is the same. No other profile and no core code changed.

- **What it does:** F20, above. After 23 minutes on the Mac: 318 MB instead of 822 MB, longest pause 68 ms instead of 284 ms. No trading decision reads it. A replay never reads it, so v1_20's replay results stay valid.
- **What stays:** after a recorder failure, the end files lack the messages that were not written. The session says so.

## Checks

- **A live-speed session from the profile file as it stands** (recorded market, simulated venues, the Mac): switch on, 61 s, 80 fills, 3,059 messages and all 3,059 read back at the end, 42 files, nothing missing, equal and opposite positions.
- **G0:** before the commit it reports one row: the last commit still holds the old pin. Its own test: 15 of 15.
- **v1_18, 3 hours:** 26 of 26 files identical.
- **Targeted tests** (every test file that reads a profile, and the read-back tests): 3,604 passed, 0 failed.
- **Not run:** G1 (all tests) and G3. The core code is the one that passed both the same day (`c16c16c`).

**Changed tests:** where the switch is on (v1_20, v1_21, v1_22). One guard test fed its session without the recorder; with the switch on it would have passed with an incomplete end. It now records its messages and checks that the end is complete.

## Limits

1. Measured on the Mac with simulated venues, not on Tokyo.
2. The VMs don't have this pin until the next sync. Until then v1_20 there is the one of `1e91465e`.

## Added in this order (switch on)

None: no new file, class or function.

---

# F22. Two reports, nothing built (2 January 2027)

| | |
|---|---|
| Core / outer commit | `c16c16c` / `c41c3b8`. No code changed |
| Profile, switches | v1_20 as pinned (`4312eb20`), with the trading settings of F20's tests so that it trades often: maximum size 0.2, minimum notional 6, minimum edge -4.5 bps, participation limit off. **Mechanics only: no profit or loss is read** |
| Host, venues | The owner's Mac, recorded Tokyo market at live speed, **simulated venues**. No order left the host |
| Kind of session | **An order session** (the kind used for testnet) against stand-in venues, not a session with the queue simulator. The two share the code examined here, except for a fill's time: see part 2 |
| Test scripts | `~/cmft_conc/f22/`, outside the repository |

## Part 1. Reading the messages already received before a book is judged stale

**It works, but not alone. If the book is kept after a pause, the hedge leaves at once on the old book: up to 40 messages behind, 11.6 bps off in the worst case. If the hedge also waits until those messages are in the book, it leaves after 0.1 s instead of 1.1 s, at most 4 messages behind. One gap stays even then: when the venue itself goes quiet during the pause. In v1_20 such pauses should now come only after about 13 hours, so this is not urgent.**

**Reuse note.** EXISTS: `_arrival_reader`, `_refuse_backlog`, `_book_ages`, `note_loop_block` and `book_feed_lag` in `live_feed.py`; `_hedge_dispatch_refusal` in `oms.py`; the clean-up timer `_gc_timer` in `paper_live.py` (F17); the stress test. CHANGE: none. NEW: none in the repository.

### Where a book's age is judged today (limit 500 ms)

| Place | What it does after a pause | Lasting? |
|---|---|---|
| 1. The reader's timer (`_arrival_reader`) | Calls the connection silent without looking at what waits: drops it, waits 1 s, reconnects, new book | **Yes, about 1.1 s** |
| 2. The queue of received messages (`_refuse_backlog`) | If one message was already taken before the pause, it is now too old: the whole queue is thrown away, then as 1 | **Yes, about 1.1 s** |
| 3. The gate (`_book_ages`) | The first message of one venue marks the other venue's book stale and cancels its orders | No, until that venue's next message |
| 4. The strategy's two-book check and the risk check | No new quote on an old book | No, as 3 |
| 5. The hedge (`_hedge_dispatch_refusal`) | Held while the book is marked stale. **It does not look at the age itself** | As long as the mark |

F14 named only the first. Place 2 alone still loses books, and place 5 has a gap today: if the fill report is handled before anything marks the book, the hedge leaves on the old book.

### Four rules compared

Pauses of 0.3, 0.45, 0.6, 1, 2 and 4 s, twelve of each, in the same 11 minutes of market. The table counts the 60 pauses of 0.45 s and more; at 0.3 s no rule loses a book.

| | Today | Look first (place 1 only) | The pause doesn't count (1, 2, 3) | **The same, and the hedge waits** |
|---|---|---|---|---|
| Pauses that lost a book | **57 of 60** | 5 | 0 | 1 (see below) |
| Books lost | 100 of 120 | 6 | 0 | 1 |
| Hedges due within 0.3 s after a pause | 20 | 18 | 19 | 15 |
| of these, held: median, longest | 15: **1.08 s, 1.18 s** | 2: 0.02, 0.03 s | 0 | 14: **0.10 s, 0.18 s** |
| **Sent two or more messages behind** | **5** (up to 39) | **18** (up to 40) | **19** (up to 40) | 4 (up to 4) |
| of these, best price not the market's | 2, up to 3.5 bps | 11, up to 11.6 bps | 12, up to 11.6 bps | 1, 1.2 bps (and one with a single message behind: 3.5 bps) |
| Resting orders cancelled by the gate | 20 | 3 | 0 | 0 |

- **"The pause doesn't count"** means: a silence, a waiting message and a book's age count only the time in which the session could listen.
- **"The hedge waits"** means: after a pause over the same 500 ms, until what the venue had already sent is in the book. The program can already read that (`book_feed_lag`).
- **A hedge is never exactly up to date:** in the whole run under the last rule, 20 of 310 hedges left at a best price other than the market's, 15 of them not after a pause, 16 with just one message behind.
- **The one loss in the last column** came 0.5 s after a 1 s pause, in a burst of the market: the burst and the pause's own backlog together. Under the third rule one book was lost 5 s after a pause, by the burst alone. In both the session itself was over half a second behind, and dropping the book is right there.
- **Pauses a little under 500 ms already lose books** (10 of 24 at 0.45 s): the last message came up to 0.1 s before the pause.

### What changes in the stale rule

| | Today | With the last rule |
|---|---|---|
| A connection that is really silent, no pause (10 each) | dropped after 0.45 s | after 0.51 s |
| Silent, and a 1 s pause begins 0.3 s later (10 each) | at the end of the pause | 0.16 s after it |
| **Silent from 0.3 s after a 1 s pause began** (10 each) | at the end of the pause | **0.55 s after it** |
| What "500 ms" means | no message for 500 ms of clock time | no message for 500 ms while the session could listen |
| What is no longer seen | | After a pause the waiting messages are stamped with the time they are read, so the book looks new while it is still catching up. Only the venue's own time in the message shows its real age |
| What still protects | | Quotes: withdrawn or blocked when a message is over 500 ms old by the venue's time (feed health), all decisions over 1,000 ms. **Hedges: nothing today, hence the waiting** |

Every real silence was caught under every rule (30 of 30 each), except with "look first": there the gate closed in all 30 but 4 connections were kept. Without a pause the new rule does nothing different, so 0.45 against 0.51 s is the difference between runs.

**The gap that stays: the venue goes quiet during the pause.** The few waiting messages are read, count as new, and nothing waits any more. So the hedge may leave until the connection is dropped. In the 20 silences with a pause, **8 hedges left on a book 0.8 to 1.4 s old, against 1 today.** The rule needs one more condition: after a pause, the hedge also waits for one message that arrived after it, or for the drop. **Not tested.**

- **No message is lost.** With the session's own connection settings against a local server, 15 pauses of 0.3 to 4 s: nothing missing, and up to 190 waiting messages read in 1 to 10 ms.
- **Two traps for whoever builds this.** Asking with a wait of zero returns nothing although messages wait. And the existing mark for a pause (`note_loop_block`) lasts 3 turns of the loop: on a real connection that was enough up to 1 s, but after 2 to 4 s the last message came in turn 3 to 5. It must last until the reader has caught up.
- **The session must know that it was paused.** The timer of F17 already sees memory clean-ups. One can also run in the recorder's thread, where the mark can't be set directly. A pause with another cause, such as a host that stands still, would be judged as today, which is the safe side.

### How often it matters now

- The pauses came from the message list, which v1_20 no longer keeps. With the recording switch on: 68 ms after 23 minutes on the Mac (F20), 0.2 s after an hour on Tokyo (F14), over 0.4 s after about 13 hours (estimate).
- The longest disk save in 262,405 was 30 ms.

**Recommendation: build it as one switch, OFF, before the first session of more than about 12 hours or the first with real money; not now.** All of it or nothing, with the untested condition above: keeping the book without the hedge's wait is worse than today.

## Part 2. The price move after each fill, in a paper session

**A paper session of v1_20 never works it out: 1,750 of 1,750 values were still waiting at the end of a four-minute session. Nothing would write them either. The best repair is at the end of the session, from its own files: it costs the trading nothing and also gives the split into price captured and price lost.** Records only; no order is touched.

**Reuse note.** EXISTS: `MarkoutTracker` (`simulation/latency_model.py`), with the split the replay uses; `session.resolve_markouts`; `paper_session_writer` (`session_replay.py`), which writes a paper session's files at its end. CHANGE: none. NEW: none in the repository.

### Why nothing comes out

1. `markout_resolve: exact` switches the session's own method off and leaves the work to the replay. The paper session has no such call. Its summary lists the setting as "not applied", but it is applied that far.
2. **No paper file has a place for the result.** So a profile with the older setting, such as v1_18, would work the values out and lose them at the end (read in the code, not run).

### Three ways to repair it, worked out side by side

| | A. The older method | B. At each message, as the replay does | **C. At the end, from the files** |
|---|---|---|---|
| Work while trading | small | 1.4 µs per message in the middle, 0.14 ms at the 99% level; 0.04% of the time | **none** |
| Exact at the chosen time | no: at the next price change | yes | **yes, the same values as B** at all 14 places in the session without a pause |
| Captured and lost, separately | no | no | **yes** |
| A book that is missing, as after a reconnection | 18 of 966 values dropped without a word | 14 dropped without a word | **left out and counted, or read from the last price** |
| Values whose time had not come at the end | mixed in | mixed in | **marked** |
| Time at the end | none | none | about 1 s for four minutes; for two hours 20 to 40 s (estimate) |
| The messages can't be read back (full disk) | no effect | no effect | **no values: it must say so and never cost the summary** |

### Which clock: it decides the short times

The same 125 fills of each kind, average price move in bps (plus = in our favour). **Not a result to quote.**

| After | Maker fill: our clock | venue's time for the fill, ours for the book | venue's time for both | Hedge: our clock | venue's time for both |
|---|---|---|---|---|---|
| 0.05 s | 0.14 | 0.32 | 0.05 | **-0.45** | **0.07** |
| 0.1 s | -0.04 | 0.17 | 0.03 | -0.14 | 0.11 |
| 0.25 s | -0.11 | -0.02 | -0.04 | 0.10 | 0.17 |
| 1 s | -0.21 | -0.12 | -0.11 | 0.19 | 0.21 |
| 30 s (109 fills) | -0.27 | -0.32 | -0.35 | 0.18 | 0.16 |

- **The ledger's time is not the fill's time.** A maker fill is booked when its report arrives, 5.5 ms later in the middle. A hedge is booked with the time it was decided, 6.6 ms before the venue filled it.
- **A fill found by asking the venue is booked late:** 10 of 125 and 8 of 69 maker fills in this test, by 0.06 to 11 s. On our clock its short times say nothing.
- **So below 0.25 s the clock makes the number.** The fill and the book must be read on the same clock. Which one depends on the session:

| Session | Time the fill carries | Use for both |
|---|---|---|
| Orders sent (testnet) | the venue's own | the venue's time: it is in both files, and needs no correction of our clock |
| Queue simulator | **ours:** when the trade that filled it was received (`_deliver_resting_fills` in `execution.py`; read in the code) | our receive time |

**Recommendation: build C.** In `paper_session_writer`, with the existing tracker and the replay's file name, on the clock named above for each kind of session, and with the clock written in the file. The session should then stop collecting values nobody works out. It needs the owner's yes, and a switch or a written exception.

## Not covered (F22)

- One run per rule, on one stretch of market. 15 to 20 hedges per rule fell just after a pause: the direction is clear, the sizes are not exact.
- The pauses were made with a sleep, and the simulated venues stand still during one. In a live session more reports may be waiting.
- No live venue. The local server sent 50 messages a second on one connection.
- No session with the queue simulator was run for part 2. That nothing is worked out there either follows from the shared code.
- The clocks of the recorded market and the simulated fills agree only to within a few milliseconds, so the values at 0.05 s are uncertain on any clock.
- No tests, identity run or gate: no code changed.

## Added in this order (F22)

- Files, classes, functions, switches, tests in the repository: none.

---

# The price move after each fill, in a paper session: build (2 January 2027)

The owner's yes ("Yes, build it") to option C of F22, part 2. Behind a switch, OFF: `operations.paper_markouts`, in no profile.

**Reuse note (written before the code).** Searched: `MarkoutTracker`, `decomp`, `markout`, `session_writer` in `src/crypto_stat_arb` and `src/new_backtest`.

- **EXISTS:**
  - `MarkoutTracker(decompose=True)` (`simulation/latency_model.py`) works out the values, with captured and lost apart.
  - `SessionReplay._decomp_after` and `_move_mid_pre` feed it in a replay. `result()` makes the section `markout_decomposed` and `write_result` the file `session_markouts_decomposed.jsonl`.
  - `paper_session_writer` writes a paper session's files at its end, and `write_session_common` the files both kinds of session share.
  - `LivePaperSession._events_from_recording` (F20) reads the messages back. `_end_file` protects the steps of the end from a full disk.
- **CHANGE** (in `new_backtest/session_replay.py`; the switch is declared in `config_schema.py` and described in `profiles.py`, and the SDK documents are generated again):
  - The part of `_decomp_after` that records one fill, the section and the file writer move to where both kinds of session use them. A replay's output stays the same byte for byte.
  - `paper_session_writer` gets the section and the file.
  - `live_paper_setup` reads the switch. With it on, the session's own tracker, which nobody reads in a paper session, isn't built, and `markout_resolve` leaves the list of settings that are not applied.
- **NEW:** one function in `session_replay.py` that walks the messages and the fills. Nothing that exists fits: the replay's walk is its event loop, on our clock only. No new file, no new class. (In the end a second small one around it, which keeps a failure away from the rest: see "Added".)

**A paper session now writes the price move after each of its fills, when the switch is on. In four trial sessions of both kinds all 4,494 values agree with a second, separate calculation. Trading isn't touched: the work is done after the session has stopped.**

### What the switch does

| | Off (every profile) | On |
|---|---|---|
| While trading | The session's own tracker collects values nobody works out | Not built: nothing is collected |
| At the end | Nothing | `session_markouts_decomposed.jsonl`, one row per fill and time, as a replay writes it, and the section `markout_decomposed` in `session_manifest.json` |
| The list of settings not applied | names `markout_resolve` | doesn't name it: it is applied |
| A replay | writes its own, as before | the same, and lists the switch as not applied |

### The rules

- **The price at a fill** is the one before the message that caused it, and the price at a later time is the book as of that time: the replay's own rules, in the same code.
- **The clock** is written in the section. Orders sent: the venue's matching time of both the fill and the book. Simulated venues: ours, as in a replay, with the fill at the time it was booked. (F22 said the time the trade was received. The replay uses the booking time, so that is what makes the two comparable.)
- **F22's trial used the time at which the venue sent its book messages.** The matching time is a few milliseconds earlier and is the one a fill carries, so the values here differ a little from F22's table.
- Each venue is walked alone and in its own order. In an order session each row also says how long after the fill it was booked.
- **Left out and counted, never mixed in:** a price older than 2 seconds (v1_20's own limit, ASSUMED), a fill before the first book, a fill without a venue time, a time that had not come when the session ended.
- **If messages are missing** (a broken recording, a full disk, or over 2,000,000 messages) the values go as far as the messages do, and the section says how many are missing. F22 had proposed no values at all.
- **If it fails,** the section says so and why. The other files and the summary are written as usual.

### Trials

The same tests as in F22: the Mac, recorded Tokyo market at live speed, settings that make it trade often. **Mechanics only.**

| Session | Fills | Rows | Different from the second calculation | Time at the end |
|---|---|---|---|---|
| Order session, 4 minutes | 252 | 1,764 | 0 | 0.57 s |
| Order session, 2 minutes, with a 1 s pause | 138 | 966 | 0 | 0.27 s |
| Queue simulator, 4 minutes | 186 | 1,302 | 0 | 0.57 s |
| Queue simulator, 40 seconds | 66 | 462 | 0 | not measured |

- **The second calculation found one fault, now repaired and tested.** One message can fill several simulated orders. The order manager books each at least a nanosecond after the last, so all but the first got the price after the message. The 40-second session was worked out again from its files after the repair.
- In 8 of 4,494 values a book message and the time asked for fell on the same moment. Rounding then decides which of the two books counts, as in a replay. They are accepted either way.
- The file was about 12% of the ledger's size. The room F20 keeps free at the end covers it.

### Checks

| Check | Result |
|---|---|
| The 36 test files that touch the changed code | 3,207 passed, 1 skipped, 3 expected failures |
| v1_18, three hours, against its reference | 26 of 26 files equal |
| G0 (frozen and pinned profiles) | PASS, 32 of 32 |
| Full suite, G1, G3 | not run |

- **The usual three-hour identity run has no fills,** so it says nothing about the code that was moved. For that, v1_20 was replayed over 20 minutes of 29 October with the trading settings above, with the old and the new code: 36 fills, 252 rows, **every result the same byte for byte.** Only the run's own records differ (folder names, code checksum, run time).

### Not covered

- No live venue and no testnet. The venue times of the fills came from stand-ins.
- If a real venue left the time out of a report and our own were put in its place, the rows would not show it.
- A session of hours: not run. The time grows with the messages: 12,000 took 0.57 s, so two hours (about 360,000 at this rate) would take about 17 s, before the summary is written (estimate).

### Added in this order (price move after each fill)

- Files, classes: none. Switch: `operations.paper_markouts`, OFF, in no profile.
- Functions in `session_replay.py`, new: `walk_markouts` (the messages and the fills into the tracker), `_paper_markouts` (the section and the file; keeps a failure away from the rest).
- Functions there, taken out of the replay's code so that both kinds of session use them: `_decomposed_tracker`, `_markout_age_kw`, `_record_markout_fill`, `_markout_section`, `_write_markout_rows`.
- Tests: 10 in `test_session_replay.py` and `test_single_candidate.py`.

---

# The price moves on in v1_20 (2 January 2027)

Owner, 2 January, in this session, to "Turn it on in v1_20 and pin the profile again?": "Yes, turn it on". An approved exception to the pin.

**Reuse note (written before the change).** EXISTS: the switch `operations.paper_markouts` (built the same day, core `eccaa6b`, outer `614f860`), its schema entry and tests; the pin block in `GATES.md` and the G0 check. CHANGE: one line in `profiles/perp_perp_maker_taker_v1_20.yaml`; the pin; the switch's note in `new_backtest/profiles.py`; the tests that say where the switch is on. NEW: nothing. No core code changes.

**On in v1_20, pinned again: `4312eb20` -> `1f55410c`** (`1f55410c56c4d13d4b635fc828287ab1a414db28c0807403129146b0be143278`). One setting was added; every other value of the profile is the same. No other profile and no core code changed.

- **No trading decision reads it.** The work is done after trading has stopped. v1_20's earlier replay results stay valid: a replay writes its own values as before, and its manifest now names this switch as not applied.
- **The end of a session takes longer:** about 17 s after two hours (estimate, see the build section).

## Checks

| Check | Result |
|---|---|
| A live-speed session with the switch from the profile file (recorded market, simulated venues, the Mac, settings that make it trade often), 60 s | 84 fills, 588 values, none different from the separate calculation; 3,059 messages, none missing; equal and opposite positions |
| The 56 test files that read a profile or touch this code | 3,788 passed, 3 skipped, 13 expected failures |
| v1_18, three hours | 26 of 26 files equal |
| G0 | before the commit one row fails, because the last commit still holds the old pin; run again after the commit and before the push |
| Full suite, G1, G3 | not run |

**Changed tests:** five that name what v1_20 sets or switch it off and on.

## Limits

1. Measured on the Mac with simulated venues, not on Tokyo.
2. The VMs don't have this pin until the next sync.

## Added in this order (price moves on in v1_20)

None: no new file, class or function.
