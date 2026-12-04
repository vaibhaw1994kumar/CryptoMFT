# Recorder I/O thread: switch `recorder_io_thread` (4 Dec 2026)

**Owner, 4 Dec:** "fix the event retention first, then the I/O thread". The in-process I/O thread replaces design A's writer process. It keeps the same bounds, the same fail-closed rule, a switch that is off by default, and acceptance (a)–(f).

**Status:** EXPLORATORY. Measured on this Mac. The switch is OFF and is not in any profile.

## What it does

**Settings:** `LiveFeedSettings.recorder_io_thread` (False), `recorder_io_soft_lag_ms` 500, `recorder_io_hard_mb` 64, `recorder_io_hard_lag_seconds` 30. The defaults are the owner's bounds (design A, decision 1).

**The feed loop still does everything that decides an identity:**
- each line's text;
- `wire_ref`, the `record_hash` chain and `raw_ref`;
- part numbers, the byte-based rotation decision and `closed_ts_ns`;
- the health capture.

Its flush cadence is unchanged as well.

**What changed on the loop:**
- A line is only collected (`_QueuedFile.write`, a list append).
- At each existing bounded flush point (200 writes or 250 ms, the monitor tick, part close, shutdown), the collected lines are handed to one I/O thread (`_RecorderIo`, one FIFO).
- The thread writes, flushes and fsyncs them in order.
- It also creates each part's directory and files, so a rotation makes **no disk call on the loop**.
- It hands a closed part to the existing close worker (`_finish_part`) only after every byte of that part is written and closed.

**What the loop never does:** touch a real file handle. fsync goes through `raw_capture.fsync_handle`, which queues it.

**Bounds and failure:**

| Condition | What happens |
|---|---|
| Writer lag over 500 ms (soft) | `recorder.io_backlogged()` is true. The session holds NEW quotes at the same two gates as the feed-health hold (the arb signal loop and `_quote_new_risk_block`). Hedges, unwinds and cancels never pass those gates. Counter: `signals_blocked_by_recorder_lag`. |
| Over 64 MB handed over and not written, or 30 s of lag (hard) | `PersistenceFailure`, checked at every hand-over and at the monitor tick, so a quiet feed is caught too. It then goes through the existing fail-closed path. |
| Any exception in the thread (a disk error included) | `persistence_error` is set. The event loop is told at once (`call_soon_threadsafe`, then `_fail_closed_on_persistence`), not at the next write. The message names what was not written: lines per file, handed over or still collected, plus the first and last `wire_ref`. |

**Incident capture under the thread:**
- A mark reads the sizes the files will have once the thread has caught up (`open_sizes`, from byte counters), not a stat of a file the thread is still writing.
- A cut's copy starts only after the thread has written past the end mark.

**Persistence lag:** `max_persistence_lag_ns` now counts up to the hand-over to the thread. The writer's own lag is reported separately (`recorder_io.max_lag_ms` in the service summary) and is bounded by the hard limit. **This is a change in meaning for the owner to note.**

**Off:** today's path, byte for byte.

## Acceptance

| # | Test | Result |
|---|---|---|
| a | Every recorded file, the hash chains and every manifest, inline against the thread, on the A9 golden harness (`drive`: 300 frames, binary frames, controls and rejections, 13+ parts). Cases: per-record flush; bounded flush; durable on and off; the rotated golden; the health block from full 200k windows | **PASS: byte-identical.** The manifests are equal once the wall-clock fields are dropped. The health block's percentiles are the same (`test_live_feed_a9.RecorderIoThread`). |
| a | Incident capture under the thread: all 8 window-cut tests again with the thread on (`test_incident_capture.WindowCutUnderTheIoThread`) | **PASS:** the same rows, hashes and seeds. Disk pressure, write error and mark gap are still flagged. |
| a | Paper session with both switches on (`events_from_recording` and the thread) against the in-memory, inline path (`test_recorded_replay_order`) | **PASS:** the same files. The rebuild reads files the thread has finished. |
| b | Close on the feed path at a rotation, stress_feed, 1k books + 500 trades per second per venue, full 200k windows, health block on, `close_path_timers.py` | **8 MB parts: PASS.** Thread plus retention, 18 closes per run: p50 0.65 / 0.68 ms, max 2.82 / 3.35 ms (2 runs). The close worker alone, same load: p50 1.48 / 1.58 ms, max 4.83 / 10.06 ms. Durable on: thread max 2.52 ms against 3.56 ms. **256 MB parts: the strict bound (under 5 ms) is NOT met.** Thread: 5.92 and 9.25 ms (one close per 20 s run), and in a 300 s run 8 closes, p50 1.92, max 8.19 ms. The close worker: 10.98 ms. What is left on the loop: the health capture (up to 2.3 ms), the raw close (up to 1.7 ms), one `flush_now` hand-over (3.4 ms), and a GC pause that falls inside the close (the 9.25 ms one). The opens moved to the thread (0.02–0.13 ms, was 0.75 ms). See below. |
| c | The writer dies (an unexpected exception in the thread; a thread cannot be killed from outside, so this is the test) | **PASS:** `PersistenceFailure` at the next write, under 10 ms after the death. The event loop is also told at once through `on_io_failure`, so a quiet feed fails closed too. The message names what was not written: lines per file, and the first and last `wire_ref`. |
| d | Disk error (`OSError` ENOSPC) injected in the thread's write; a close-worker failure under the thread | **PASS:** `PersistenceFailure` naming the error; never a silent gap. |
| e | Throttled writer (4 ms per write) | **PASS:** nothing held while the writer keeps up; over the soft bound, new quotes are held from then on; at the hard lag, and in another case at the hard size, the recorder fails closed. Session side (`RecorderLagHoldInTheSession`): with the hold on from the first quote, the resting bid still fills, **its hedge still goes out**, and no second quote is sent. |
| f | Standard gates, switch off | **PASS.** Tree: committed heads outer b0725a3 and core 80c4b55, plus this batch's 8 files (sha256 in `gates/tree_frozen_at.txt`). Targeted tests (35 files that import live_feed, raw_capture, time_integrity, paper_live or session_replay): **846 passed, 0 failed**, 142 skipped (the gate tree has no March-slice data root or compiled engine; the working tree runs those). v1_18 3h identity **26/26**. G0 **PASS** (31/0). G1/G3 not run (owner rule). **Rerun on the heads that landed meanwhile** (outer 6f93ff8, core a5fa925: another session's residual_policy switch, no file in common), same 8 files, sha256 rechecked against the working copy before the commit (`gates/rebased/`): targeted **847 passed, 0 failed**, identity **26/26**, G0 **PASS**. |

## Close on the feed path (b): the runs

Load: `stress_feed`, books 1k + trades 500 per second per venue, 20 s unless stated, health block on, full 200k windows, files sink. Files `{io,cw}_part{8,256}mb*.json` with their logs.

| Run | Closes | p50 ms | max ms | Harness verdict |
|---|---|---|---|---|
| thread, 8 MB, retention on (2 runs) | 18 each | 0.65 / 0.68 | 2.82 / 3.35 | pass |
| close worker, 8 MB, retention on (2 runs) | 18 each | 1.48 / 1.58 | 4.83 / 10.06 | pass |
| thread, 8 MB, durable | 18 | 0.56 | 2.52 | pass (lag p99 23 ms) |
| close worker, 8 MB, durable | 18 | 0.75 | 3.56 | pass |
| thread, 256 MB, retention on (2 runs) | 1 each | 9.25 / 5.92 | | pass |
| thread, 256 MB, retention on, 300 s | 8 in the burst | 1.92 | 8.19 | pass |
| close worker, 256 MB, retention on | 1 | 10.98 | | pass |
| thread, 8 MB / 256 MB, retention OFF (first runs) | 18 / 1 | 0.88 / 7.25 | 5.09 | fail (GC growth from retained events, as in `../retention_fix`) |

The first durable-off 8 MB run had lag of 344–912 ms in seconds 1–3 only (a start-up transient); it did not recur in the repeats.

**Reading:** with 8 MB parts the thread meets the bound with room. With 256 MB parts each close is rarer but still does the health capture and the raw close on the loop, and a single close can land on a GC pause. Moving the health capture off the loop is the next step if the owner wants the strict bound at 256 MB; it decides an identity (`health` block in the manifest), so it needs its own design.

## New finding: the GC heap still grows (300 s, 256 MB, thread and retention on)

`io_part256mb_ret_300s.json`, EXPLORATORY.
- Gen-2 pauses during the burst, about every 20 s: 22.9, 33.8, 43.2, 126.4, 104.7, 82.7, 166.8, 133.2, 76.1, 201.5, 87.0, 118.3, 105.5, 155.0, 116.1, 190.1 ms. They grow, though more slowly than with retention off.
- **Every second with book lag over 100 ms (61, 81, 121, 140, 180, 219, 239, 259, 278–279, 298) holds a gen-2 pause.** The thread is not the cause.
- So something other than the paper events still grows the GC-tracked heap. NOT ATTRIBUTED. Candidates: structured log records kept in memory (about 240k seen at a session end earlier), the harness's own per-frame lists, ledger and session history.
- After the burst (end of session): gen-2 pauses up to 3,486 ms, the event rebuild 11.0 s for 600,001 events, max RSS 2.09 GB. This is off the trading path but large; at the 2M cap it would be longer.

This needs its own attribution run (a heap census by type at 60 / 180 / 300 s). It is a follow-up for the owner, not part of this batch.

## Not done

- Not measured on the VM. The VM test (g) has the owner's yes (4 Dec) but needs a profile that turns the switch on; which profile is an owner decision.
- Not in any profile.

## Owner items of 4 Dec, 21:30 ("WHAT IS LEFT")

**Item 2, commit the I/O-thread batch: DONE.** Core 0af3916, outer 6e84e64. Local only, not pushed.

**Item 3, test (b) at 256 MB parts: the close is NOT under 5 ms.**
- What is still on the loop at a close: the health capture (1–2.3 ms), the raw close (up to 1.7 ms), one `flush_now` hand-over (up to 3.4 ms), and any GC pause that lands inside the close.
- Bringing it under 5 ms means moving the health capture off the loop. The capture decides an identity (the `feed_health` block in the part manifest), so it needs its own design, and it is not in this batch.
- The I/O thread is about 2× faster than the close worker alone at 256 MB (max 8–9 ms against 11 ms). At 8 MB it meets the bound with room (max 3.4 ms).
- **Proposal for the owner:** accept about 10 ms at 256 MB, and run with small parts (8 MB).
  - Today the part size is NOT a profile key. It is `LiveFeedSettings.rotate_bytes`: the `--rotate-bytes` CLI option, default 256 MB. The recording wrapper takes it as its 5th argument (default now 64 MB).
  - Making "the profile sets small parts" true needs a new profile key, for example `feed_health.recorder_part_mb`. That would be a fifth switch in v1_21, which the owner has not listed, so it is NOT built.
  - Until then, the 8 MB size is set on the command line (the VM test (g) uses `--rotate-bytes 8388608`).

**Item 6, does restart recovery read any file the I/O thread now writes? NO (from the code, 4 Dec).**
- **The thread writes only the recorder's part files:** `raw`, `wire.jsonl`, `canonical.jsonl`, `trades`, `trace`, `quarantine` and the derivative streams of each `part-*` folder.
- **The paper journals are NOT moved to the thread.** `paper_live.py` still writes them on its own handles: `ledger_stream.jsonl`, `session_intent_journal.jsonl`, `paper_timestamps.jsonl` and `journal_manifest.json` (lines 337, 397, 402).
- **What restart recovery reads:**
  - the plan store `ParentPlanStore`: SQLite WAL, outside the session folder (`paper_live.py` 255–260);
  - the owner lease: `resilience.RestartCoordinator`, a SQLite file;
  - the venues' own accounts, over REST (`OMS.reconcile_account_after_restart`).
  - None of these is a recorder part file.
- **A restart never resumes a recording.** The recorder refuses an existing session folder (`live_feed.py` 636, `part.mkdir(exist_ok=False)`), so a restarted session uses a new session id.
- **Who does read the thread's files, and when:**
  - the close worker (`_finish_part`): only after every byte of that part is written (`call_after_writes`);
  - an incident cut: after the writer has passed the end mark (`after_writes`, `wait_for_writes`);
  - the `events_from_recording` rebuild: after `io.stop()` at the close;
  - the offline CLI commands: after the session.
- **What a kill loses:** up to the hard bound (64 MB or 30 s) of lines already handed to the thread may be missing from the recording. Without the thread, a kill loses the buffered lines since the last flush. Recovery reads neither.
