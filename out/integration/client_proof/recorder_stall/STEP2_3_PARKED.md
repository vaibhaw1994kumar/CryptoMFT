> SUPERSEDED (4 Dec): the owner unparked this work ("unpark these and go ahead"); the patches were reapplied and measured. Results: `STEP2_5_RESULTS.md`.

# RECORDER STALL steps 2–3: built, then PARKED (4 Dec 2026)

**Why parked.** The owner's decision on 4 Dec, relayed by the coordinator: recorder fixes stay on hold until the Singapore 24 h recording result has been reviewed (it ends about 18:01 UTC on 4 Dec).
- The work had been started from the step 1 hand-over. It is saved and taken out of the tree.
- `live_feed.py`, `time_integrity.py`, `raw_capture.py`, `tests/test_live_feed_a9.py` and `scripts/stress_feed.py` are back at their committed versions.
- **Nothing committed, nothing run on a VM, no recorder touched.**

**Where the work is:** `crypto_MFT_arb_platform/_backups/recorder_close_worker_PARKED_20261204_150708/`
- `core.patch`: `live_feed.py`, `time_integrity.py`, `raw_capture.py`.
- `outer.patch`: the tests and the stress harness.
- `files/`: full copies.
- Both patches applied cleanly to HEAD on 4 Dec: core a2f8ff4, outer at the time.

## What it does

Switch `recorder_close_worker` (`LiveFeedSettings`, OFF).

**On the feed path:**
- A part close only flushes, closes and swaps the handles.
- It stamps what the manifests carry: `closed_ts_ns`, the raw manifest's `closed_at_utc`, and the health block's `created_at`.
- It copies the time monitor's latency windows. These become numpy ring buffers under the switch, so the copy is one memcpy.

**On one worker thread, in part order:**
- fsync;
- line counts (C-level);
- sha256 passes;
- the percentiles (numpy partition: identical values, and the interpreter lock is not held while it runs);
- both manifest writes.

**Failure handling:** a worker failure sets `persistence_error`, so the next write and `close()` raise `PersistenceFailure`.

## What was measured (this Mac, uncommitted code, EXPLORATORY)

- **Unit test, three 200k windows:** a rotation on the feed path took **150 ms p50 inline**, against **1.3 ms p50 (max 3.2) with the worker**. The health block values were identical.
- **Files and manifests:** identical to the inline close (wall-clock fields aside). The rotated golden still holds.
- **Tests:** 6 new tests (5 in `RecorderCloseWorker`, 1 service-level), all passing. Of the existing suites, 624 tests pass, plus 75 subtests.
- **Harness smoke** (3,000 events/s per venue, 8 MB parts, full windows):
  - close on the feed path: 194 ms p50 OFF, against **2.5 ms p50 (max 6.1) ON**;
  - end-to-end lag stayed about 0.5–1 s either way, because this Mac's live path with recording sustains only 2,000 events/s per venue (A9, dbf0c56).
  - So the owner's 3k and 10k rates measure capacity, not the rotation. The rotation effect needs the sustainable 1k and 2k rates (wrapper `step3/run_step3.sh`; the matrix was stopped before any run finished).

## Not done

- **Step 3:** the full matrix.
- **Step 5:** a profile of where the time goes. The harness drives book frames only; rec3v's long queues were in trade processing.
- **Step 4:** the restart and the labels. These need the disk and the owner's yes.
- **Gates:** the v1_18 identity and G0 were not run.
- **The VM timing:** measured on this Mac only. The window copy and the per-part work would be about 3x slower on the Tokyo VM.
