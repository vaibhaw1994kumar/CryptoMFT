# RECORDER STALL steps 2, 3 and 5: results (4 Dec 2026)

**Status:** EXPLORATORY. Measured on this Mac (M-series, Python 3.12) with uncommitted code. No VM run, and no recorder touched or restarted.

**Owner, 4 Dec:** "I think we have enough recording on Singapore VM, unpark these and go ahead". This replaces the hold described in `STEP2_3_PARKED.md`.

**Commits:** none. The batch waits for the owner's yes, which is the recorder-stall rule.

## What changed (switch `recorder_close_worker`, OFF in every profile)

**Step 2, the parked patch, reapplied unchanged.**
- On the feed path, a part close only flushes, closes and swaps the handles. It stamps the manifest times and copies the latency windows, which are numpy rings under the switch.
- One worker thread then does the rest: fsync, line counts, sha256, the percentiles (numpy partition) and the manifests.
- A worker failure sets `persistence_error`, so the next write raises.

**New in this pass: the worker's line count** (`RotatingLiveRecorder._line_count_fast`, `live_feed.py`).
- It reads 64 KB blocks instead of 1 MB.
- A substring pre-filter (`_maybe_blank_line`) replaces the regex for the common case. The pre-filter is exact: a whitespace-only line is either empty or starts with a whitespace byte.
- The worker sleeps 0.2 ms after each block (`_WORKER_YIELD_SECONDS`).
- The value is unchanged. A new test compares it with the inline `_line_count` on 120 files full of empty and whitespace-only lines, across block edges.

**Why the line count needed changing:**
- The first worker version stalled the feed loop after a 256 MB part close: book lag 911–1,013 ms in the second after the close.
- Timing each phase put it on one `_line_count_fast` call that ran 1,027 ms over exactly that second (`step3_recheck/rate1000_part256mb_on_phases.json`).
- **The cause is the interpreter lock**, not the CPU.
  - The worker held the lock through its concatenation, slicing and regex steps, which have no switch point.
  - The feed loop gives the lock up at every file write. After each write it waited for the worker.
- Each fix measured on its own, 256 MB parts at 1k/s:
  - pre-filter only: line count 501 ms, lag still 445 ms;
  - pre-filter plus yield: lag 14 ms.
- **PROVEN** (Mac): the yield is what removes the stall. The pre-filter halves the worker's CPU.

**Harness `scripts/stress_feed.py`** (extended; not a new file):
- `--trade-rate` sends public-trade frames through the real `_process_trade_frame` path, with trade arrival stamps on as on the rec3v recorder.
- `--profile` runs cProfile over the whole burst and splits own time into stages:
  - helpers are charged to their callers;
  - the kqueue wait is counted as idle.
- The report now also has:
  - the worst book lag per second;
  - the close-worker phase times;
  - every GC pause, by generation.

## Step 3: rotation, final code (`final/`, 3 windows prefilled to 200k, health block on)

| Books/s per venue, part size | Arm | Close on feed path p50 / max (ms) | Book lag p99 in the 1 s after a close (ms) | Book lag p99 elsewhere (ms) | Verdict |
|---|---|---|---|---|---|
| 1k, 8 MB (18 closes) | OFF | 198 / 218 | 194 | 43 | fail (lag) |
| 1k, 8 MB | **ON** | **7.8 / 20.5** | **35** | 7.9 | **PASS** |
| 1k, 256 MB (1 close) | OFF | 472 | 470 | 46 | fail (lag) |
| 1k, 256 MB | **ON** | **16.7** | **14** | 51 | **PASS** |
| 2k, 8 MB (24 closes) | OFF | 181 / 189 | 188 | 8.1 | fail (lag) |
| 2k, 8 MB | **ON** | **3.0 / 39.7** | **54** | 6.8 | **PASS** |

**Reading the table:**
- The OFF close cost here is the health block's sort of the three full windows. It matches the cause test on the recordings (`CAUSE_TEST_RESULTS.md`, outer 919921e).
- No frames were dropped in any run.

**Capacity runs: 3k and 10k books/s per venue** (first pass, with the 1 MB worker, in `step3/`).
- Every run fails, OFF and ON alike: the loop is saturated (CPU 0.95–0.98 of one core) and the lag reaches about 1 s.
- **The switch does not raise capacity.** These rates measure the Mac's ceiling with recording, about 2,000 events/s per venue (A9), not the rotation.

## Step 5: trades included (`final/`, books 1k/s per venue, 8 MB parts)

| Trades/s per venue | Arm | Trade lag p99 / max (ms) | Trade backlog max (frames) | Book lag p99 after a close (ms) | Verdict |
|---|---|---|---|---|---|
| 500 | OFF | 189 / 203 | 100 | 194 | fail |
| 500 | **ON** | **22 / 76** | 37 | 28 | **PASS** |
| 1,500 (5,000 rows/s in all) | OFF | 947 / 968 | 1,451 | 194 | fail |
| 1,500 | **ON** | **57 / 78** | 116 | 38 | **PASS** |

**How the backlog builds.**
- With the close worker OFF, every close stops the trade queue as well, and at 1,500/s the backlog does not drain before the next close.
- This is the rec3v pattern: a 19 s queue with a backlog of 10,630 frames, at a larger scale.
- Processing a trade frame costs 0.1–0.2 ms p50. That is cheaper than a book frame, so it is the stalls, not the per-row cost, that build the backlog.
- **PROVEN** on the Mac harness. On the VM it is NOT PROVEN (the VM is about 3x slower per part; step 4).

**Where a row's time goes.** Profiled run, ON, books 1k plus trades 500 per venue, 15 s. These are shares of busy time on the loop thread, an ordering rather than exact costs (cProfile inflates Python-heavy code).

| Stage | Share of busy time |
|---|---|
| **Writing the record: 41% in all** | |
| JSON encoding of the record rows | 19.6% |
| Recorder capture (raw_capture append, capture_wire, record_event) | 11.8% |
| uuid5 ids | 3.9% |
| File write and flush | 3.2% |
| Hash chain | 2.8% |
| **Feed handling: 34% in all** | |
| Frame handling in live_feed (frame body, envelope stamps, event fields) | 20.6% |
| Event loop (asyncio) | 9.1% |
| Time integrity | 3.9% (OFF arm: 18%, the window sort) |
| **The rest** | |
| Session, strategy, OMS, paper rows | 6.5% |
| Normalisation (adapters) | 6.5% |
| Book and gate | 4.4% |
| JSON parse | 1.5% |

- **Recording costs as much as all the rest of the feed.** About 41% of the loop's busy time goes to writing the record, and JSON encoding is the largest single item.
- That is why the Mac's live path with recording sustains only about 2,000 events/s per venue.
- **Not addressed in this batch.** Reducing that cost would be a separate change: a faster encoder, or fewer record streams.

## Another source of stalls: GC pauses, NOT PROVEN for the live recorder

- **What the runs show.** Generation-2 garbage collections pause the loop for 120–265 ms, every 5–12 s. This happens in both arms and has nothing to do with rotation.
- **Spikes away from closes.** All the remaining lag spikes away from closes line up with these pauses, second by second.
- **The harness inflates them.** It keeps its own large lists of lags in memory, which every collection has to scan. So this pause size is NOT PROVEN for the live recorder.
- **Next check, read-only.** Look for GC pauses on rec3v through its trace-row gaps.
- **Possible fix** (not built): `gc.freeze()` after start-up, or tuned thresholds.

## Not done

- **Step 4:** restart the recorder with the switch, and the labels. This needs disk and the owner's yes.
- **No VM measurement.** The Tokyo and Singapore per-part costs are about 2–3x the Mac's (cause test: 103–228 ms per full window).
- **GC pauses:** not addressed.

## Files

**Code** (uncommitted):
- core `live_feed.py`, `raw_capture.py`, `time_integrity.py`;
- outer `scripts/stress_feed.py`, `tests/test_live_feed_a9.py`.

**Backups:**
- `_backups/recorder_unpark_20261204_170402/` (committed versions);
- `_backups/recorder_worker_blocks_20261204_173339/` (before the line-count change).

**Results:**
- `final/`: final code. The tables above come from here.
- `step3/`, `step5/`: the first pass, with the 1 MB regex worker.
- `step3_recheck/`: the 256 MB diagnosis (phases, pre-filter with and without the yield).

**Gates:** `gates/` (results below).

## Gates (4 Dec, 12:21 UTC)

**Tree:** committed heads, outer 71f9045 and core cd47cd1, from git archive. Outer 919921e changes nothing under `crypto_MFT_arb_platform/`. This batch's 5 files are overlaid.

| Gate | Result |
|---|---|
| Targeted tests (30 files that import live_feed, raw_capture or time_integrity) | 607 passed, 20 skipped, 69 subtests passed |
| v1_18 3h identity | equal, 26/26 |
| G0 | PASS (31 pass, 0 fail) |
| G1, G3 | not run (owner rule) |

The 20 skips come from the gate tree's setup: it has no data root for the March slices and no compiled C++ engine. The working tree runs all of them: 627 passed (626 plus the new test).
