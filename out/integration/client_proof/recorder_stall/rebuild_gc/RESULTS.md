# End-of-session GC pauses under `events_from_recording` (5 Dec 2026)

**Owner, 5 Dec (recorded in outer a3d2b5f):** "freeze garbage collection during the rebuild, unfreeze after. Nothing else."

**Built:** core `paper_live.py`, in `finalize()`, on the `events_from_recording` branch only:
- `gc.freeze()` runs immediately before `self._events_from_recording(...)`;
- `gc.unfreeze()` runs in a `finally` after it, so it also runs when the strict rebuild raises.

Nothing else changed:
- the collector stays enabled;
- with the switch off nothing is frozen;
- no other code in `src/` calls `gc.freeze`.

The rebuild runs after trading, the flatten, the cancels and the feeds' stop. No decision or output byte depends on the change; the byte-identity retention test passes.

**Test:** `tests/test_recorded_replay_order.py::test_the_rebuild_runs_with_the_session_heap_frozen_only_with_the_switch`. It checks four things:
- the heap is frozen inside the rebuild;
- the freeze count is back to its starting value after the rebuild, including when the rebuild raises;
- with the switch off there is no freeze;
- the collector stays enabled throughout.

It fails on the old code.

## Measurement (Mac, EXPLORATORY)

**Command.** `scripts/stress_feed.py --rate 1000 --seconds 60 --trade-rate 500 --rotate-mb 8 --health-block on --close-worker on --io-thread on --events-from-recording on`, at nice 10. That is 120,001 session events per run.

**Harness changes (measurement only).** `stress_feed.py` now stamps the start and end of finalize and of the rebuild (`phase_at_second`), and reports every full collection by phase (`gc_gen2_by_phase`). It also gives the time of any pause over 20 ms in every generation (previously gen 2 only).

**Columns.** Cells under "Full GCs" read count / total ms / largest ms.
- *Full GCs during rebuild:* collections that started inside the rebuild.
- *Full GCs after rebuild:* collections that started between the end of the rebuild and the end of finalize.

| Run | Rebuild s | Full GCs during rebuild | Full GCs after rebuild | Largest young GC, ms | Peak RSS MB |
|---|---|---|---|---|---|
| before rep1 | 1.82 | 8 / 586 / 111 | 3 / 653 / 234 | 13.7 | 683 |
| before rep2 | 1.73 | 8 / 529 / 111 | 3 / 553 / 228 | 13.1 | 712 |
| **freeze rep1 (built)** | 1.49 | **7 / 292 / 80** | 3 / 531 / 215 | 4.7 | 644 |
| **freeze rep2 (built)** | 1.51 | **7 / 284 / 76** | 3 / 662 / 313 | 5.2 | 618 |

**What the freeze does:**
- It roughly halves the full-collection time inside the rebuild: about 290 ms against about 560 ms, largest pause about 78 ms against 111 ms.
- It does not remove those collections. `gc.freeze` stops nothing; it only takes the session heap out of the scans, so the rebuild's own growing list is still scanned.
- The rebuild itself got faster: 1.5 s against 1.8 s.

**Not covered, by "Nothing else".** The 3 full collections after the rebuild (up to 234–313 ms) are unchanged. They start inside `write_session_artifacts`, about 3–5 s after the rebuild ends. The Singapore VM's 834 ms pause at 1821.8 s is NOT ATTRIBUTED; it is LIKELY this same tail.

### A variant measured but NOT built

`gc.disable` over all of `finalize()` when the switch is on (`after_rep1..3.json`, kept for reference):
- no full collection at all in finalize;
- rebuild 1.13–1.16 s;
- one young collection of 103–118 ms when the collector is turned back on (measured at the end of finalize);
- peak RSS 535–723 MB.

The owner chose freeze, during the rebuild only, so this variant is not in the code. Making the 3 pauses after the rebuild go away needs a new owner decision: `gc.disable` around the rebuild, or a wider window.

## Gates

On a git archive of the committed heads, outer a3d2b5f and core bef5200, plus this batch. Run in parallel (owner: "accelerate gates"). See `gates/`. G1/G3 not run.

**Results:**
- Targeted tests: 515 passed, 0 failed, 140 skipped. The skips are tests that need the March data root, which the archived tree does not have.
- v1_18 3h identity: 26/26 equal.
- G0: PASS.
