# DESIGN: take disk and statistics work off the trading loop (recorder writer process), 4 Dec 2026

**Status: APPROVED by the owner on 4 Dec ("Approve, my picks").** All five decisions in section 3 are as picked:
- soft and hard bounds on writer lag;
- fail closed when the writer dies;
- the new file `recorder_process.py` is allowed;
- the switch is off by default and turned on in a new v1_21;
- the close-worker patch is committed first.

No code is changed yet. The build goes to the build session.

**Update, 4 Dec: the owner changed the plan after the build session's rethink.**
- **The owner's order:** "fix the event retention first, then the I/O thread".
- **What changed it:** `out/integration/client_proof/recorder_stall/designA_rethink/RETHINK.md` found two things:
  - every step this design moves already leaves the loop free when run in a thread (worst gap 1.2 ms on the Mac);
  - a bigger stall is `LivePaperSession.events`, which keeps up to 2M events for the end-of-session file. Its garbage-collection pauses grew from 25 to 231 ms in 64 s.
- **So:**
  1. First, fix the event retention.
  2. Then, an **in-process I/O thread REPLACES the writer process.** It keeps the same bounds (section 3, decision 1), the fail-closed rule (decision 2), a switch that is off by default, and acceptance (a)–(f).
- **The VM test (g):** the new yes was given, 4 Dec: "yes, run the VM test after the I/O thread". It runs on the Singapore VM after the retention fix and the I/O thread pass (a)–(f) and are committed.
- **Decision 3** (the new file `recorder_process.py`) applies only if the thread still needs a new file.

**Update, 5 Dec: the owner restated acceptance (b) and decided the end-of-session pauses.**
- **(b), the owner's words:** "measure the loop-side close time. Pass = median under 1 ms, p99 under 10 ms. The VM run already passes. No rerun."
  - The loop-side close time is `close_pre`. `close_total` cannot pass any bound of a few ms, because it includes the natural wait for the next frame (no-close control p99 152–191 ms).
  - The VM run is the Tokyo ON arm (`client_proof/recorder_stall/vm_off_on/VM_OFF_ON_RESULTS.md`, commit 5826d52): `close_pre` p50 0.25 ms, p99 = max 5.8 ms over 67 closes. **(b) PASSES.**
- **End-of-session pauses, the owner's words:** "freeze garbage collection during the rebuild, unfreeze after. Nothing else." This is a core change in `paper_live.py` `finalize()`, for the build session. **Not built yet.**
- The owner: "Nothing changes in v1_21."

**Owner, 4 Dec:** "move the recorder, or the socket reader itself, into a separate process or host so trading can never be stalled by disk or statistics work".

**Evidence:** `out/integration/client_proof/recorder_stall/CAUSE_TEST_RESULTS.md` (commit 919921e).
- Each part close blocks the loop for about 755 ms on Tokyo with full windows.
- Most of that is the health block's percentile sort. The fixed close cost is 50–71 ms.
- A v1_19 paper session shares this loop.

## 1. Recommendation: a writer process on the same host

There are three options. I recommend **A**.

| Option | What moves | What it fixes | Cost | Pick |
|---|---|---|---|---|
| **A. Writer process** | Everything that touches disk or computes statistics goes to a child process (details below). | Disk and statistics work can no longer block trading; that is exactly the goal. | Medium. The recorder's interface is narrow: about 25 write-only calls, and trading reads back only counters. | **Yes** |
| B. Reader process | Websocket readers, parse, book and recorder go to a feed process; trading gets events over IPC. | Also keeps arrival stamps honest when trading itself is busy, which is a different problem. | Large. The session shares the `OrderBook` objects. `pre_event_listener` runs synchronously before each book update. Resync, stale-feed, cancel and venue-control callbacks run inside the reader. Every book update would gain an IPC hop and a second clock. | Later, only if a measurement asks for it |
| C. Separate host | The recorder or reader runs on another machine. | The same as A or B. | Every frame would cross the network. A separate socket set records a different stream, but parity needs the frames this bot received, with its own stamps. The standalone recorder (`run_three_venue_record.py`) already exists for market-data collection and does not replace paper's own recording. | No |

**What A moves to the child:**
- the file writes, flushes and fsyncs;
- rotation, line counts and sha256;
- the manifests;
- the health-block percentiles;
- incident cuts.

**Why B can wait.** Outside rotations there is no case for it yet. On Tokyo rec3v, Bybit had 0 books over 500 ms and OKX had 7. Binance's burst-hour delays are a feed capacity limit, which B would not fix by itself.

## 2. Design A

**Trading process (unchanged):**
- the websocket readers;
- arrival stamps;
- parse and normalise;
- the `OrderBook`;
- every listener and callback;
- `time_monitor.observe`, the online feed-health rules and the clock offset.

**Trading process, new.** The recorder object becomes a thin channel with the same methods.
- **It keeps everything that determines identities**, so `MarketEvent.raw_ref` and `wire_ref` stay as they are:
  - building each line's text;
  - `wire_ref`, `record_hash`, the hash chain and `raw_ref`;
  - part numbers and the byte-based rotation decision;
  - `closed_ts_ns`.
- **This is CPU work, not disk.** How much of the measured 0.15–0.6 ms per frame it is has NOT been measured. Step 1 measures it before anything else.
- **How lines reach the writer.**
  - Ready lines are appended to an in-memory batch.
  - Once per loop iteration, the batch goes out in a single non-blocking `os.write` to a pipe (about 5–10 µs; on Linux the pipe can be raised to 1 MB).
  - If the pipe is full, the batch waits in a bounded userspace buffer and the loop never blocks.
- **Health-window samples.** Each latency sample that feeds the health window is sent once with its frame (one int). The writer keeps the 200k windows itself.
- **Order.** One FIFO, so at each close the window holds exactly the samples the inline path would hold.

**Writer process** (spawned once at session start; it reads the pipe and nothing else). It runs what `_close_part` / `_finish_part` (the parked close-worker split) do today:
- write;
- flush, at the same bounded flush cadence;
- fsync when `durable` is set;
- at a close message: line counts, sha256, the health-block percentiles and the manifest.

It also does the incident cuts:
- trading sends `mark` messages (with the book copies it already makes) and `trigger` messages;
- the writer takes the file sizes and copies the ranges, so the sizes are always consistent with what was written.

**What comes back.** A status pipe, read by `loop.add_reader`, reports:
- `last_persisted_receive_ts_ns`, `max_persistence_lag_ns` and part results, about every 100 ms;
- any error, at once.

The persistence lag now means "written by the writer". It is still measured on the same wall clock.

**Other disk writes on the trading loop today, and what happens to each:**

| Write | Today | In A |
|---|---|---|
| Recorder wire/raw/canonical/trade/trace/derivative files, with fsync on each flush when durable | on the loop | **moved** (step 2) |
| Part close: line counts, sha256, manifest | on the loop | **moved** (step 2) |
| Health percentiles at close | on the loop | **moved** (step 2) |
| Incident marks (flush + stat) and cuts | on the loop or a thread | **moved** (step 3) |
| `paper_timestamps.jsonl`, `ledger_stream.jsonl`, intent journal, with `os.fsync` every interval when durable (`paper_live.py:408-419`) | on the loop | **moved** (step 4): the same channel, by stream name |
| `monitoring.jsonl` (1 s), structured log, `session_writer` outputs | on the loop, buffered | **moved** (step 4) |
| Final summary and manifests at session end | on the loop, once | stays: off the trading path |

Until step 4 is in, the claim is limited to "recorder and statistics off the loop", not "all disk off the loop".

## 3. Decisions for the owner (my pick first)

1. **The writer falls behind** (the buffer grows).
   - My pick: **hold new quotes at a soft bound and fail closed at a hard bound.**
     - Soft bound: writer lag over 500 ms, the same as `delay_degraded_ms`. New quotes are held through the existing hold, and hedges, unwinds and cancels are never held.
     - Hard bound: over 64 MB buffered or 30 s of lag. This is `PersistenceFailure`, handled as today.
   - Blocking would bring the stall back. Dropping frames would break "never a silent gap".
2. **The writer dies or hits an OSError.**
   - The trading side learns at once, through the process sentinel or the status pipe, and raises `PersistenceFailure` on its next write, which is today's fail-closed path. This happens within a few ms instead of synchronously.
   - Frames still in flight at that moment are named in the session summary, so there is no silent gap.
3. **A new source file `src/crypto_stat_arb/recorder_process.py`** (the writer's main loop, the message format and the trading-side channel).
   - My pick: **yes**.
   - The spawned child should import a small module, not `live_feed.py` (3,685 lines).
   - CLAUDE.md requires your yes for a new file.
4. **The switch and the profile.**
   - Add `LiveFeedSettings.recorder_process`, default **False**. Off means today's inline path, byte for byte, so legacy_v0, the reference profiles and v1_18's identity are unchanged.
   - It is turned on in a new profile `v1_21` = v1_20 + `feed.recorder_process: true`. The other choice is to put it in v1_20, the candidate, directly.
5. **The parked close-worker patch** (uncommitted in core `live_feed.py`, `raw_capture.py`, `time_integrity.py`).
   - My pick: **commit it first, as its own batch behind its existing switch**, then build A on its `_close_part_deferred` / `_finish_part` split. The writer runs `_finish_part`'s body.
   - The patch's numpy windows become unneeded once the writer keeps the windows, but they do no harm.

## 4. Build steps (build session; one at a time, each gated)

**Order of work:**
1. **Measure.** Split the per-frame recorder time into serialisation and hashing (stays) versus write and flush (moves), on `stress_feed` locally. If serialisation dominates, report it before going on: A would then cut the per-frame cost less than hoped.
2. **Writer process for the recorder files, part close and health block.** Behind `recorder_process`.
3. **Incident capture into the writer.**
4. **Paper journals, monitoring and structured log through the same channel.**
5. **Profile v1_21,** if decision 4 says so.

**Acceptance:**

| # | Test | Passes when |
|---|---|---|
| a | Scripted feed (`stress_feed` / `load_test`), injected clock, inline vs process path | Every recorded file, the hash chain and every manifest are **byte-identical**, including the health block's p50/p95. |
| b | Loop block at rotation, `stress_feed` locally, full 200k windows, at 8 MB and at 256 MB parts ~~`close_total` (the `stall_measure.py` method) p99 under 5 ms, against 755 ms today.~~ **Restated by the owner, 5 Dec:** the loop-side close time (`close_pre`), median under 1 ms and p99 under 10 ms. Passed on the Tokyo VM ON arm (p50 0.25, p99 5.8 ms); no rerun. |
| c | Kill the writer mid-run | The trading side fails closed within 10 ms; the summary names the in-flight frames. |
| d | Disk error injected in the writer | `PersistenceFailure` on the trading side; no silent gap. |
| e | Throttled writer | New quotes held at the soft bound and fail closed at the hard bound; hedges never held (unit test). |
| f | Standard gates | Targeted tests, v1_18 3-hour identity 26/26 and G0 pass, with the switch off. |
| g | **Owner yes, 4 Dec: "yes, run the VM paper test after build".** A 30-minute v1_21 paper session on the Singapore VM, run after (a)–(f) pass and are committed | Re-run `rot_delay.py`. Books over 500 ms no longer cluster in the 2 s after a part close. |

**Not covered by A:**
- the trade-burst backlog and Binance's burst-hour delays (`STEP1_RESULTS.md` section 2);
- arrival stamps during blocks caused by trading's own work. That is option B, to be decided after (g).
