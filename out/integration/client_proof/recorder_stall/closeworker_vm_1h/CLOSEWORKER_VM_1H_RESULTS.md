# RECORDER STALL: one hour on the Tokyo VM with the close worker on (4 Dec 2026)

**Owner, 4 Dec:** "yes restart the recorder three venue with the new fix on the VM, recorde for 1 hour on the VM for OKX, Bybit and Binance, test the mechanics then".

**What ran:**

| | |
|---|---|
| Session | `cw1h`, Tokyo VM, 14:56:29–15:56:54 UTC |
| Folder | `~/cmft_cw_rec_20261204/` |
| Code | frozen copy of outer 0219546 / core 0617b77 (`git archive`, 822 files sha256-checked; no `._` files) |
| Wrapper | `run_cw_record.py`: the committed `run_three_venue_record.py` "three" mode with one change, `recorder_close_worker=True`, importing from the frozen copy |
| Data | public only, no keys: BINANCE, BYBIT and OKX SOL perps; books, trades, mark/index/funding |
| Settings | arrival stamps, feed-health block, durable on, 8 MB parts (as the rec3v baseline) |
| Process | pid 887316 at nice 10, about 15% CPU |

**Conditions:**
- **The run shared Tokyo with two other sessions' replays.** They were CPU-bound, at nice 10, load about 1–2 on 8 cores, and ran throughout. This goes against the 3 Dec lesson that replays and recordings should not share Tokyo, because I/O contention caused a recording stall that day.
  - Nothing was harmed: the replays are deterministic, and the recording came out clean (0 silences, resyncs and backlog resyncs).
  - But the close numbers carry that load.
- 15:00 UTC is a quiet hour: about 56 Bybit, 63 Binance and 24 OKX frames a second.
- The baseline is rec3v, the inline close on the same host, 2 Dec, in its first hours. Market hours differ.

**How it ended:** cleanly (`DONE 237210`), with an empty stderr.
- 248 parts and 545,188 wire frames: 237,210 books, 239,476 trades, 68,465 derivatives and 37 control frames.
- Frame accounting consistent, 0 unresolved, 0 rejected.

**Scripts:** `check_integrity.py` (new, in this folder), `../scripts/window_fit.py`, `../scripts/rot_delay.py` (now also reads uncompressed parts) and `../scripts/stall_measure.py`. Outputs are in `results/`, sha256 checked against the VM copies.

## 1. Integrity: PASS

`results/integrity_cw1h.json`. The close worker writes the manifests off the feed path, so this checks that what it writes is still right.

| Check | Result |
|---|---|
| A manifest in every part | 248 / 248 |
| `stage_counts.consistent` (recorded = lines on disk) | 248 / 248 |
| sha256 in the manifest = file on disk (every file re-hashed) | 0 mismatches |
| Wire hash chain inside each part (starts at 64 zeros in every part, as the inline recorder does: checked on rec3v) | 0 breaks over 545,188 records |
| Last `record_hash` = the manifest's `terminal_wire_record_hash` | 248 / 248 |
| Feed-health block with p50/p95 for all three venues (computed in the worker) | 248 / 248 |
| Part numbers contiguous | yes |

**A part's start can fall a few ms before the previous part's close stamp.** This happened in 247 parts. It is by design: a part's start is its first frame's receive stamp, and that frame arrives just before the previous close is stamped. rec3v shows the same, so it is not a failure.

## 2. The stall at a part close: from 71–187 ms to at most about 13 ms

`results/stall_cw1h.json`, `fit_cw1h.json` and `control_mid_part_cw1h.json`.

**The clean comparison: the same window fill, same host.** Median `close_total` in ms, by how full the latency windows were (in units of full 200k windows):

| Window fill | 0 | 0.25 | 0.5 | 0.75 | 1.0 |
|---|---|---|---|---|---|
| rec3v, inline close | 71.3 | 87.9 | 120.9 | 149.4 | 187.3 |
| **cw1h, close worker** | **16.7** | **15.8** | **15.7** | **17.1** | **17.6** |

**The distributions this hour.** The rec3v rows below differ from this hour in more than the close: a quiet hour fills the windows more slowly, the market hours are different (15 UTC here, 18–19 UTC on 2 Dec), and the host load was different (rec3v saw load 7–16 at times). So read them as context only.

| ms per close | p50 | p90 | p99 | max |
|---|---|---|---|---|
| **This hour, close worker:** `close_pre` (loop-side flush and close, up to the close stamp) | **13.3** | 14.2 | 15.1 | 18.6 |
| **This hour, close worker:** `close_total` (trigger row to the next processing-stamped row) | 16.4 | 53.1 | 92.6 | 125.7 |
| **Control, same hour:** the same measure at a book row in the middle of each part, with no close | 11.5 | 57.2 | 91.7 | 132.8 |
| rec3v inline, its first hour: `close_total` | 81.6 | 163.8 | 197.1 | 197.1 |
| rec3v inline, its second hour: `close_total` | 152.3 | 203.2 | 214.8 | 234.1 |
| rec3v inline, at three full windows (from 6–8 h on) | 755 (median) | | | |

**Reading:**

- **The close is no longer a pause you can see.**
  - `close_total` now looks like the control taken where there is no close; only the median is about 5 ms higher.
  - Its tail (p90 53 ms, max 126 ms) is the ordinary wait for the next processing-stamped frame. The control has the same tail.
  - So the loop block at a close is **at most** `close_pre`: **13 ms p50, 18.6 ms max.**
  - `close_pre` is an upper bound. `stall_measure` counts it from the trigger frame's stamp, which for a book is its arrival stamp. So it also contains that frame's wait in the arrival box, its parse and its own record writes.
- **It no longer grows as the latency windows fill.**
  - Median `close_total` by window fill, from empty to one full window: 16.7, 15.8, 15.7, 17.1, 17.6 ms. The fitted slope is 4.3 ms per full window, with r² 0.006.
  - The inline close over the same range rose from 71 to 187 ms.
  - This hour reached only about one full window in total. Three full windows were **NOT REACHED**. The worker's loop-side window copy grows with fill, but the flat line here suggests it stays small. Beyond one window it is NOT MEASURED.
- **13 ms on the VM against 3.9 ms on the Mac.**
  - The close worker still flushes the handles on the loop before the close. With durable on, each flush is an `fsync`, and on the VM's EBS disk that costs milliseconds.
  - This is the "VM fsync NOT MEASURED" item from step 1. This hour shows it is the largest piece left at a close. The cause is **LIKELY**, not split out by timers.
  - The planned I/O thread moves these flushes off the loop.

## 3. Book delays around a close

`results/rot_delay_cw1h.json`: arrival minus exchange time per book, in the 2 s after each part start ("rotation") and elsewhere.

| Venue | Books in the rotation window | over 500 ms | Books elsewhere | over 500 ms | rec3v inline, rotation window, over 500 ms |
|---|---|---|---|---|---|
| Bybit | 23,308 | **0** | 143,136 | 0 | 50,862 (11.8%) |
| OKX | 4,978 | **0** | 31,008 | 0 | 11,113 (11.5%) |
| Binance | 4,794 | 132 (2.8%) | 29,986 | 377 (1.3%) | 18,252 (19.5%) |

- **Bybit and OKX: no book over 500 ms at all.** Inline, 11–12% of their books in the rotation window were.
- **Binance: late books both inside and outside the window.** About 26% of its late books fall in the window, which covers about 14% of the time.
  - **Not our loop.** The arrival stamps of all three venues come from the same event loop, so a loop block would delay Bybit and OKX too, and they have none.
  - **A likely confounder:** parts rotate by bytes, so rotations come more often during Binance bursts, when Binance is late anyway. **NOT PROVEN.**
  - This matches the earlier finding: Binance's own delays in burst hours are a separate issue.

**Recorder counters at the end** (all three venues):
- 0 backlog resyncs;
- 0 resyncs;
- 0 book-stream silences;
- 0 stale-feed events.

Maximum arrival-to-processing time was 21 ms on Binance, 88 ms on Bybit and 34 ms on OKX. Binance had 84 FEED_DELAYED events, which are upstream delays (see the table above).

## Status

| Claim | Status |
|---|---|
| With the close worker, the recorder's files, hashes, chains, counts and health blocks are intact over one VM hour | **PROVEN** (248 parts) |
| The loop block at a close on the Tokyo VM is at most about 13 ms p50 and 18.6 ms max (`close_pre`, an upper bound), against 71–187 ms inline at the same window fill and 755 ms at full windows | **PROVEN** up to one full window; three full windows NOT REACHED |
| The block no longer grows with window fill | **PROVEN** up to one window (slope 4.3 ms per window, r² 0.006) |
| Bybit and OKX books are no longer late around a close | **PROVEN** (0 over 500 ms) |
| The remaining 13 ms is the loop-side flush with fsync on the VM disk | **LIKELY** (not split by timers); the I/O thread is the planned fix |
| Binance's late books are upstream, not our loop | **LIKELY** (Bybit and OKX share the loop and are clean); its link to rotations NOT PROVEN |

**What this does not cover:**
- one quiet hour only;
- a shared host;
- full windows;
- the paper session's own loop (strategy, OMS);
- a run longer than an hour.

**On the VM:**
- The recording, 2.3 GB uncompressed, is left in `~/cmft_cw_rec_20261204/cw1h`.
- Tokyo now has 7.6 GB free.
- Nothing else on the VM was touched: not `~/cmft`, the services or other folders.
