# Item 4: close worker + retention + I/O thread, switch OFF then ON on the Tokyo VM (4 Dec 2026)

**Owner, 4 Dec ("WHAT IS LEFT", item 4, relayed by the coordinator):** "VM: close worker + retention + thread, switch OFF then ON on the same host, with the measured close times and garbage-collection pauses."

**What ran.** Two INTERNAL_PAPER sessions on the live public feeds (Binance and Bybit SOL perps; no keys, no orders to any venue), back to back on the Tokyo VM from one frozen copy.

| | |
|---|---|
| Code | outer d28aa81 / core bef5200 (`git archive`, 824 files sha256-checked), folder `~/cmft_offon_20261204/` |
| Launcher | the build session's committed acceptance-(g) wrapper (`v1_21/vm_test/run_vm_paper.py`: the parity command's paper config and live-paper argv, `gc.callbacks` and an `os.fsync` timer), **unchanged** |
| Added observer | through `run_paper_probe.py` here: an asyncio loop-lag sampler (sleeps 10 ms, records how late it wakes). It changes no decision. |
| Session settings | 30 min each, 8 MB parts, durable on, nice 10, size 1 SOL |
| **OFF** | `perp_perp_maker_taker_v1_20`, 16:31–17:01 UTC. Inline close; every MarketEvent kept in memory; recorder writes and fsync on the loop. |
| **ON** | `perp_perp_maker_taker_v1_21`, 17:01–17:32 UTC. `recorder_close_worker` + `recorder_io_thread` + `operations.paper_events_from_recording`; also `oms.unwind_maker_venue_first`, which changes no decision without an unwind. |

**How the runs ended:**
- both with exit code 0 and an empty error log;
- 2-minute v1_21 smoke first, also passed.

**Analysis scripts** (here and in `../scripts`): `check_integrity.py`, `window_fit.py`, `stall_measure.py`, `rot_delay.py` and `attribute_lags.py`, which sets each loop lag over 50 ms against part closes and full collections. All 21 result files in `results/` match their VM copies by sha256. Aggregates only, no order data.

**Limits:**
- **The arms ran in two different half-hours, not side by side,** so the market differed.
- **Another session's CPU-bound replays shared the host** (load about 1 on 8 cores).
- **The latency windows reached at most half a full window** in 30 minutes.
- **Strategy activity is EXPLORATORY and not comparable:** OFF had 8 signals and 0 fills; ON had 10 signals and 2 fills.

## 1. Results side by side

| | OFF (v1_20) | ON (v1_21) |
|---|---|---|
| **Integrity** (sha256, per-part hash chains, stage counts, health blocks) | PASS, 75 parts | PASS, 68 parts |
| **Close: `close_pre`**, the loop-side close up to its stamp (an upper bound on the block) | p50 **26.0 ms**, p99 / max 53.2 ms | p50 **0.25 ms**, p99 / max **5.8 ms** (n 67) |
| **Close: `close_total`**, to the next processing-stamped frame (includes the natural wait) | p50 92.9, max 198.4 ms | p50 30.3, max 210.1 ms |
| `close_total` by window fill: 0 / 0.25 / 0.5 windows | 68 / 98 / 132 ms | 31 / 30 / 35 ms |
| **No-close control:** the same measure from a mid-part book row (`results/control_mid_part.json`) | p50 45.6, p99 152.3, max 513.9 ms | p50 45.1, p99 190.6, max 313.6 ms |
| **Full (generation-2) GC pauses during trading** | 15 collections, growing **19 → 77 → 251 → 548 → 1,028 ms** (at 0, 74, 291, 730 and 1,548 s) | 5 collections: **21, 33, 44, 58, 63 ms** (at 0, 315, 618, 983 and 1,503 s) |
| Full GC pauses at the session end (after trading stopped) | 1 collection at 1,816 s: **1,255 ms** | 13 collections at 1,803–1,823 s, 76 → **828 ms** (the rebuild of the events from the recording) |
| **Loop lag** (10 ms sampler) | p50 0.54, p99 **14.8**, p99.9 52.2, max **1,403 ms** | p50 0.52, p99 **5.1**, p99.9 23.0, max **269 ms** |
| Loop lags over 100 ms / over 500 ms | **68 / 6** | **9 / 0** |
| Loop lags over 50 ms, by cause | 166: part close 74, full GC 13, neither 79 | 26: part close 1, full GC 3, neither 22 |
| **fsync** (every call in the process, all threads) | 61,147 calls, p50 2.08 / p99 2.54 / max 21.9 ms, **100.6 s in total** | 62,163 calls, p50 2.08 / p99 6.12 / max 34.0 ms, 112.1 s in total |
| Recorder I/O thread | n/a | max lag **81.8 ms** (soft bound 500), max backlog 456 KB, no error |
| New quotes held by recorder lag (`signals_blocked_by_recorder_lag`) | n/a | **0** |
| Feed health: DEGRADED episodes / quote-withdraw actions | **28 / 14** | **0 / 0** |
| Signals blocked: by feed health / by own lag | **1,253 / 156** | **0 / 5** |
| Book resyncs, book-stream silences, backlog resyncs (Binance + Bybit) | 13, 9, 2 (5 + 1 frames discarded) | **0, 0, 0** |
| Max arrival-to-processing (Binance / Bybit) | 485 / 507 ms | 62 / 109 ms |
| Books over 500 ms in the 2 s after a part start (Binance / Bybit) | 2 / 3 | 0 / 0 |
| Events kept in memory | every MarketEvent (92,489) | row numbers only; rebuilt at the end, 90,054 delivered, 0 missing |

**Notes on the table:**
- `max_persistence_lag_ns` was 1.04 s OFF and 0.11 s ON. Under the thread it counts only up to the hand-over; the writer's own lag is the I/O thread's max lag row.
- The fsync timer covers every thread, so it cannot split the loop from the I/O thread.
  - OFF has no I/O thread and no close worker, so its fsyncs ran on the loop's thread: **about 100 s of 1,800 s, about 5.6% of the session**. This is **LIKELY**: the timer does not record the thread.
  - ON's fsyncs are the I/O thread's and the close worker's, plus the paper journals' own interval fsync, which stays on the loop in both arms.

## 2. What it shows

**1. The growing GC pause is the biggest stall without the fix, and the retention switch removes it from trading.**
- OFF: every full collection over about 100 ms has a loop lag of the same size, ending 0.1–1.1 s after the collection starts. Each is a real loop freeze.
- They grow with session time: 1.03 s by 26 minutes during trading, and 1.26 s at the session end (30 min). The claim that long sessions reach several seconds stays an extrapolation, **NOT MEASURED** past 30 minutes.
- ON: during trading the largest full collection was 63 ms.
- ON's pauses still grow slowly (21 → 63 ms in 25 minutes). Something else is retained. **NOT TRACED.**

**2. The close is off the loop.**
- `close_pre` went from 26 ms (p50) to 0.25 ms.
- `close_total` no longer rises with window fill: 31–35 ms, against 68–132 ms.
- **The no-close control** (the same measure taken mid-part) has a p50 of about 45 ms in both arms. That is the natural wait for the next processing-stamped frame in a two-venue paper session.
  - OFF's `close_total` (p50 93 ms) is about 48 ms above it.
  - ON's (p50 30 ms) is at or below it, so the close adds nothing measurable.
- **Acceptance (b), as the design wrote it:** "`close_total` p99 under 5 ms". **FAIL, and it can never pass,** because `close_total` includes that natural wait (control p99 152–191 ms). The build session's Singapore report also graded (b) on `close_total`.
- **(b) on `close_pre`,** the upper bound on the block itself: p50 0.25 ms, p99 = max = **5.8 ms** over 67 closes. That is one close over 5 ms; all others are far below.
- **Owner, 5 Dec:** "measure the loop-side close time. Pass = median under 1 ms, p99 under 10 ms. The VM run already passes. No rerun." On `close_pre`: p50 0.25 ms, p99 5.8 ms. **(b) PASSES.**

**3. The feed-health gates stopped firing.**
- OFF: 28 DEGRADED episodes, 14 quote withdrawals, 1,253 signals held by feed health and 156 by own lag, 13 book resyncs and 9 book-stream silences.
- ON: none, except 5 own-lag holds.
- With the two arms in different half-hours, part of this can be the market.
- OFF also had loop freezes of 0.5–1.4 s, and ON had none. Whether the freezes caused the DEGRADED episodes is **not checked by timestamp**: the summary counts episodes but gives no times.
- One thing points at the shared loop rather than one venue's market: OFF's episodes hit both venues equally (10 Binance and 10 Bybit book episodes, 4 and 4 trade episodes).

**4. The recorder-lag hold did not fire on Tokyo** (max writer lag 82 ms against the 500 ms bound). It did fire on Singapore (751 ms, 47 holds; the build session's `v1_21/VM_TEST_G.md`). Tokyo's fsync was p50 2.08 ms and max 34 ms; the build session reports Singapore at p50 3.4 ms and max 537 ms. The hold depends on the host's disk.

**5. Loop lags with no cause found.**
- OFF: 79 lags over 50 ms, up to 1.4 s.
- ON: 22, up to 269 ms.
- Several OFF ones end within 0.25 s **before** a part start, so they may be closes that the 50 ms window missed. The rest, including the 1.4 s at 763 s and ON's 269 ms at 708 s, are **NOT TRACED**. Candidates: strategy/OMS work, generation-1 collections, the paper journals' fsync on the loop.

**6. A longer end of session with retention on.**
- OFF's end of session had 1 full collection of 1.26 s.
- In ON, rebuilding the events from the recording at the end set off 13 full collections, 76 to 828 ms each, about 4.1 s in total over about 20 s.
- This is after trading stopped, so it does not touch quotes or hedges.
- **Checked in the code** (core bef5200, `paper_live.py`): the rebuild runs in `finalize()` (line 888), after `service.run()` has returned (line 861).
  - By then the feeds are stopped and the recorder is closed.
  - A real-order session's graceful flatten and cancel happen inside the run, before the stop.
  - The build session confirmed the same, and added that the OMS drain and the journal seal also come first.
  - So the pauses delay only the writing of the session artifacts.
- **Owner, 5 Dec:** "freeze garbage collection during the rebuild, unfreeze after. Nothing else." A core change in `finalize()`, passed to the build session. **Not built yet.**

## Status

| Claim | Status |
|---|---|
| ON removes the loop-side close (26 → 0.25 ms p50) and its growth with window fill | **PROVEN** (Tokyo, up to half a window) |
| Without retention, full GC pauses grow with session time (1.03 s at 26 min of trading, 1.26 s at the end) and each freezes the loop for as long | **PROVEN** (30 min) |
| With retention on, full GC pauses during trading stay under 65 ms in 30 min | **PROVEN** (30 min); a slow growth remains, cause NOT TRACED |
| Loop lag p99 14.8 → 5.1 ms, max 1,403 → 269 ms; over 500 ms: 6 → 0 | **PROVEN** for these two half-hours (different market windows) |
| Feed-health blocks, resyncs and silences gone with ON | **PROVEN** for these windows; how much is the fix and how much the market: LIKELY mostly the fix (both venues degraded equally in OFF, which points at the shared loop; not matched by timestamp) |
| Acceptance (b) as first written, `close_total` p99 under 5 ms | **FAIL, unpassable by construction** (it includes the natural wait: control p99 152–191 ms); replaced on 5 Dec |
| **Acceptance (b) as the owner restated it on 5 Dec:** loop-side close time (`close_pre`), median under 1 ms, p99 under 10 ms | **PASS**: p50 0.25 ms, p99 = max 5.8 ms over 67 closes; no rerun (owner) |
| OFF spends about 5.6% of the session in fsync on the loop | **LIKELY** (the timer is process-wide; OFF has no writer thread) |
| End of session: OFF 1 full GC of 1.26 s; ON's retention rebuild 13 full GCs, up to 828 ms each, about 4.1 s in total | **PROVEN**; it runs after the feeds stop and after any flatten and cancel (code, `finalize()`), so it delays only the artifacts. Owner, 5 Dec: freeze GC during the rebuild, unfreeze after; for the build session, **not built yet**. |
| v1_21's `oms.unwind_maker_venue_first` changed nothing here | **PROVEN**: 0 unwind children in both arms |

**On the VM:**
- `~/cmft_offon_20261204` holds both sessions (2.1 GB, uncompressed).
- Tokyo has 5.4 GB free (90% used). Earlier test folders: `~/cmft_cw_rec_20261204` (2.3 GB) and `~/cmft_planstore_20261204` (small).
- Nothing else on the VM was touched.
