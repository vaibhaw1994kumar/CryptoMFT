# Event-retention fix: paper switch `events_from_recording` (4 Dec 2026)

**Owner, 4 Dec:** "fix the event retention first, then the I/O thread".

**Status:** EXPLORATORY. Measured on this Mac. The switch is OFF by default and is not in any profile.

## What changed

**Core `paper_live.py`** gets a new switch, `LivePaperSession(events_from_recording=False)`.
- **Off:** unchanged. Every delivered `MarketEvent` stays in `self.events`, up to `max_events_in_memory` = 2,000,000.
- **On:** the session keeps only each delivered event's row number in the recorder's `canonical.jsonl` parts.
  - The numbers sit in an `array("q")`, 8 bytes each. The cyclic GC never scans it.
  - At the end, `_events_from_recording` rebuilds the list from those files with `MarketEvent.from_dict`, in delivery order. The rebuilt list feeds `canonical_events.jsonl` and `write_session_artifacts`.
  - The same memory cap applies, and `events_dropped_from_memory` counts the same way.
  - A row number the files do not reach raises `RuntimeError`, so an event is never silently missed.
- **Why the row number is exact:** `_apply_and_record` writes the event to `canonical.jsonl` and counts it (`canonical_count`), then calls the session's listener. No other path reaches the listener.
- `self.events` is read only at the session end (checked by grep), so nothing during the session sees the difference.

## Checks

| Check | Result |
|---|---|
| OFF against ON, same deterministic feed and clock (`test_recorded_replay_order`): 2 interleavings, plus one with the memory cap hit | `canonical_events.jsonl` and every non-JSON file (the SQLite log included) are **byte-identical**. The JSON files are equal once the wall-clock keys are dropped. |
| Those wall-clock keys | OFF against OFF differs in **exactly the same keys** as OFF against ON: `created_at`, `approval_attestation_sha256`, `closed_at_utc`, `session_sha256`, `wall_clock_stages`, `recorder_write`, `record_write_ns`. |
| A row number the recording lacks | `RuntimeError` (test). |
| Round trip of real recorded lines, `from_dict` then the recorder's own encoder, against the line | **103,852 rows, 0 mismatches**, from Binance, Bybit and OKX (local `out/` and `data/live` recordings, read only). |
| W2b incident-seed rows (`out/integration/w2b/q3_dry_run`) | 7 mismatches. These are a test harness's seed rows, built with `None` for string fields (`checksum`, `raw_ref`, `schema_version`). Live adapters never do that. |

## GC and loop lag

**Load:** `stress_feed` through `scripts/gc_heap_probe.py`, books 1k + trades 500 per second per venue, 60 s, 8 MB parts, health block on, close worker on. Files: `gc_heap_books1000_trades500_events_{off,on}.json`.

| | OFF (today) | ON |
|---|---|---|
| GC-tracked objects at 10 / 30 / 60 s | 189k / 483k / 949k, growing | 55k / 57k / 78k, **flat** |
| Gen-2 pauses during the 60 s burst | 9, total 843 ms, **max 231 ms**, growing with the session | 2, total 65 ms, **max 43 ms** |
| End-to-end book lag p99 / max | 158 / 239 ms | 91 / 182 ms |
| Seconds with book lag over 100 ms | 9 of 61 | 4 of 60 |
| Harness verdict | fail (p99 over 100 ms) | **pass** |
| End-of-session rebuild (120,001 events) | none | 1.8 s, after trading has stopped |

**Reading the table:**
- The growth is gone. Under OFF, the pause grows with the session length. Extrapolated to the 2M cap, it would reach seconds (`../designA_rethink/RETHINK.md`). Under ON it stays bounded.
- The remaining spikes under ON (4 seconds over 100 ms) are not gen-2 pauses: none fall in those seconds. Their cause is NOT ATTRIBUTED. Candidates are the probe's own 10 s heap census, part closes and gen-0/1 pauses (max 24–27 ms).
- The rebuild takes about 15 µs per event. At the 2M cap that is about 30 s at session end, off the trading path.

## Not done

- Not measured on the VM.
- Not in any profile. Turning it on is a profile change and needs the owner's yes (for example with v1_21 and the I/O thread).

## Gates (4 Dec)

**Tree:** committed heads, outer 0219546 and core 0617b77, from git archive, plus this batch's 3 files (`gates/tree_frozen_at.txt`).

| Gate | Result |
|---|---|
| Targeted tests (the 16 files that import paper_live, plus test_live_feed and test_incident_capture) | 489 passed, 2 skipped, 36 subtests passed, **1 failed**: `RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows` (rotation 7.2 ms against its 5 ms bound) |
| That timing test, alone on a quiet CPU, same tree | **passed 3 of 3** (`gates/timing_test_alone.txt`). It is the committed close-worker test (core 0617b77); this batch does not touch `live_feed.py`. It failed because my I/O-thread tests ran at the same time. It is load-sensitive. |
| v1_18 3h identity | equal, 26/26 |
| G0 | PASS (31 pass, 0 fail) |
| G1, G3 | not run (owner rule) |

`gates/first_pass/` is the run before the persistence-failure fix: the same identity and G0 results, and one real failure, since fixed. That failure was `test_the_paper_row_carries_the_write_time_of_its_event`, where a stand-in session object lacked the new attribute.
