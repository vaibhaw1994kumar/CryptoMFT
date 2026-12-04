# Design A, step 1: what a recorded row costs the loop, serialise/hash against write/flush (4 Dec 2026)

**Status:** EXPLORATORY. Measured on this Mac with `scripts/stress_feed.py`; outer 999f2b3 plus the new `--durable` and `--sink null` options, uncommitted.

**Load:** books 1k + trades 500 per s per venue, 30 s (90,000 rows), 256 MB parts (no rotation inside the window), close worker on, health block on.

**Design reference:** `out/integration/designs/RECORDER_PROCESS_SPLIT_DESIGN.md`, step 1: "If serialisation dominates, report it before going on."

## Result: serialisation dominates

Wall time on the loop thread, from class-level timers around the recorder's per-row calls (`scripts/designA_step1_timers.py`):

| Arm | Recorder time per row | `_flush` per row | fsync on the loop | Loop CPU per row |
|---|---|---|---|---|
| Real files, durable off | 111.1 µs | 2.0 µs | 16 calls, 0.5 ms in all | 324 µs |
| Real files, **durable on** (the live default) | 99.1 µs | 6.8 µs | **7,025 calls in 30 s, 450 ms in all, max 0.44 ms** | 287 µs |
| Null sink (lines built and hashed, nothing written), durable off | 107.9 µs | 1.7 µs | 16 calls | 316 µs |

**Per call** (files, durable off; µs): `append_payload` 45, `capture_wire` 28, `record_event` 35, `record_trade` 44.

**Reading.** Run-to-run noise is about ±10–15 µs per row; two repeats of the CPU arms are in `sink_*_rep*.json`.

| Work per row | Time | Under design A |
|---|---|---|
| Serialise and hash (line text, `wire_ref`, `record_hash` chain, `raw_ref`/uuid5, payload hash) | **about 95–105 µs** | **stays on the loop** (it determines the identities) |
| Write and flush | about 3 µs (files minus null) | moves |
| fsync (durable on) | about 5 µs on this Mac | moves |

**What this means for design A:**
- **The per-row cut is small.** Design A moves about 8 µs of about 100 µs of recorder time per row, about 3% of the loop's per-row CPU. It does not raise the feed's capacity: the Mac stays at about 2,000 events/s per venue with recording.
- **Its value is the stalls, and those are unchanged by this finding:**
  - the part close: 190–470 ms on the Mac and 755 ms on Tokyo, or 2–17 ms with the committed close worker;
  - the health percentile sort;
  - incident cuts;
  - fsync waits.
- **fsync on the VM is NOT MEASURED.**
  - macOS `fsync` does not force the disk's own cache; that would take `F_FULLFSYNC`. So 0.44 ms max here says little about a Linux cloud disk, where one fsync can take milliseconds or more, about 230 times a second, on the loop.
  - That is the strongest per-row case for design A, and it needs a VM measurement. The (g) test would show it.

## If capacity is wanted as well

The 95 µs that stays is mostly encoding the same data several times. The raw writer encodes each payload three times: for the payload hash, the record hash and the line.

There are two ways to cut it, and neither is part of design A:
- Keep the identities and make the encoding cheaper: one encode of each payload instead of three, or a faster JSON library (a new dependency). The lines stay byte-identical only if the encoder's output is identical, and that must be tested.
- Change the identities, so that encoding can move to the writer: the superseded `RECORDER_SPLIT_DESIGN.md`, option R3.

Both are owner decisions.
