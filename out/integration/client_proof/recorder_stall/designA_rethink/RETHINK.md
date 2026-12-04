# Design A: falsification and a rethink of the scope (4 Dec 2026)

**Owner, 4 Dec:** "Rethink the scope as well, falsify and rethink". Step 2 was stopped before any code was written.

**Status:** EXPLORATORY. All measurements are on this Mac. The scripts are in `../scripts/`: `gil_probe` (in the session scratchpad), `close_path_timers.py`, `gc_heap_probe.py` and `designA_step1_timers.py`.

## Premises tested

| Design A premise | Test | Result |
|---|---|---|
| 1. Disk work is a large share of the loop's per-row cost | Step 1: null sink against real files, durable on and off (`../designA_step1/STEP1_SPLIT.md`) | **FALSIFIED on the Mac.** Write + flush about 3 µs and fsync about 5 µs, against 95–105 µs of serialising and hashing, which stays on the loop under A. STEP1's VM "write" timer (0.15–0.62 ms) times the whole `record_event` call, which is mostly serialisation, so it agrees. VM fsync is NOT MEASURED. |
| 2. The moved work needs a **process** (it would hold the GIL in a thread) | A thread runs each moved operation while the main thread ticks; the main thread's worst gap is measured | **FALSIFIED.** numpy partition of the windows 0.35 ms, sha256 of 64 MB 1.07 ms, 64 MB of file writes 1.19 ms, fsync 0.09 ms. Only pure-Python CPU work holds the GIL (`sorted()` 28 ms, `json.dumps` 6.5 ms), and A keeps that in the trading process anyway. **A thread gives the same isolation as A's process, without the IPC, the spawn or the new failure modes.** |
| 3. The part close is still a large stall | `close_path_timers.py`, with the committed close worker (0617b77) and full windows | **Mostly fixed already.** close_total p50 3.9 ms (max 8.8) at 8 MB, and 9.8 ms (max 12.5) at 256 MB, against 190–470 ms inline. The rest is the handles' flush and close, about 1.5 ms of raw close and about 0.5–0.8 ms of health capture. A's target is p99 under 5 ms; moving the writes to a thread closes the gap. |
| 4. Disk and statistics are the stalls that matter | `gc_heap_probe.py`: GC-tracked heap and gen-2 pauses over 70 s | **A bigger stall source, which A does not touch.** `LivePaperSession.events` keeps **every MarketEvent** (with its `Level` objects) in memory, up to `max_events_in_memory` = 2,000,000, only for the end-of-session `canonical_events.jsonl` dump. The tracked objects grow about 15k per second, and each gen-2 pause grows with them: 25 → 231 ms in 64 s. At about 2,000 events/s the cap is reached in about 17 min; extrapolated, gen-2 pauses would reach **seconds**, on the trading loop, plus memory growth. That is NOT PROVEN on the VM: the paper processing backlog seen on Tokyo (30–113 ms) fits it, but it was not measured. |

## Rethought scope (for the owner)

1. **Replace A's process with an in-process I/O thread.**
   - The loop keeps building the lines and the identities, exactly as A. It appends the ready lines to a queue.
   - One I/O thread does the writes, flush, fsync, rotation close and manifests, using the committed `_finish_part`.
   - A's bounds and fail-closed rules stay as approved: a soft hold at 500 ms of lag, a hard limit at 64 MB or 30 s, and a thread death or OSError means fail closed.
   - The same acceptance (a)–(f) applies.
   - No new process, no pipe protocol, no spawn. Probably no new file either: it extends the close worker in `live_feed.py`.
   - Smaller, and the GIL measurements say it is just as effective.
2. **Fix the event retention first.** It is the larger and growing stall, and it is a much smaller change than A. Options:
   - stream `canonical_events.jsonl` while the session runs, or derive it from the recorder's own `canonical.jsonl`, which already holds the same events;
   - keep only what the end-of-session writer needs;
   - or `gc.freeze()` the retained events (a stopgap).
   - Measure gen-2 pauses before and after with `gc_heap_probe.py`.
3. **Settle fsync on the VM** with the existing stress_feed arms, as a VM run (needs the owner's yes). If fsync is slow there, the I/O thread is justified on that alone. If not, the close worker plus fix 2 may be enough.
4. **The (g) VM paper test** (approved for v1_21 with the process) would then run with the I/O-thread switch instead. The owner's yes was for a v1_21 test, so the switch name would change and a new yes is needed.

**What stays true:** design A does not raise capacity. Serialising is the per-row cost: about 95 µs per row on the Mac, and more on the VM as the books grow.
