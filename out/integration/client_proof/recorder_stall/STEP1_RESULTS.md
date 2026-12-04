# RECORDER STALL, step 1: how much of the feed-latency tail is our recorder (rec3v, measured 4 Dec 2026)

**What this is:**
- **Task:** step 1 of the RECORDER STALL order (owner, "Yes, split it", 4 Dec): measure first, read-only.
- **Owners:** steps 2–5 (the fix, its tests, the restart, the capacity work) went to the build session. This file adds the step 5 numbers from the same recording.
- **Recording:** `~/cmft_okx_rec_20261202c/rec3v` on the Tokyo VM: 4,863 parts of 8 MB, 2 Dec 18:43 to 3 Dec 17:57 UTC, Binance + Bybit + OKX.
- **Recorder settings that matter here:** `arrival_stamp` and `trade_arrival_stamp` were on.
- **No code changed and no recorder touched.** Scripts ran at nice 19 in `~/cmft_stall_20261204/`; aggregates were copied to `results/` (sha256 matched).

**Scripts (stdlib, in `scripts/`):**
- `stall_measure.py`: per part and per frame, over every part.
- `manifest_costs.py`: the recorder's own cumulative counters in each part manifest, differenced per part.
- `burst_rates.py`: frames per second in hours 05, 09 and 12 UTC.

## What the recording can measure

| Frame | Stamps recorded | Processing − arrival |
|---|---|---|
| Trade (all venues) | processing stamp (`receive_ts_ns`) + arrival stamp (`receive_mono_ns`, off the socket by a reader task) | **exact** |
| Book (all venues) | arrival stamp only (`receive_ts_ns` and `receive_mono_ns` are the same instant: wall − mono equals the trades' offset within 35 ns) | **bracketed**: lower bound = the processing stamp of the row written just before it (floored at 0); upper bound = the one just after |
| Tickers, mark/index/funding | processing stamp only | none |

**Rotation.** The frame that triggers a rotation is stamped before the old part is closed and written as the new part's first row.
- **`close_total`** = the first processing stamp after that row − its stamp. This is how long the feed loop was blocked.
- **`close_pre`** = the old part's `closed_ts_ns` − that stamp. It covers flush, close and line counts; `closed_ts_ns` is stamped before the sha256 pass and the health block.
- **The order's own wording** ("next part's first event − last event before close") is `literal_gap`. In this recorder it misses the stall, because the blocked time falls after the new part's first row.

## 1. Rotation: every part close blocks the feed loop

| UTC hour (2–3 Dec) | 19 | 20 | 21 | 22 | 23 | 00 | 01 | 02 | 03 | 05 | 08 | 12 | 15 | 17 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `close_total` p50 (ms) | 82 | 152 | 293 | 380 | 491 | 575 | 646 | 663 | 689 | 711 | 776 | 751 | 775 | 788 |

- **All 4,863 parts:** `close_total` p50 **748 ms**, p99 864, max **1,060**. 4,347 of the 4,863 closes blocked for more than 500 ms.
- **`close_pre`** is flat at **28 ms** (p99 35) all session. So flush, close and line counts cost about 28 ms. The rest, up to about 750 ms, comes after `closed_ts_ns`.
- **`literal_gap`** p50 4 ms, max 120: the order's wording does not see the stall.
- **PROVEN:** the rotation stall is ours, about 0.75 s at every part close, and it grew over the first 6–8 hours.

**Likely cause: the health block's percentile sort.** Timing agrees, but no in-process timer proves it.
- At each close, `_close_part` calls `health_provider` = `feed_health_snapshot` → `time_monitor.report()` (`time_integrity.py:297`).
- `report()` sorts each venue's full latency window twice (p50, p95). The window is `LATENCY_WINDOW = 200_000` (`time_integrity.py:113`), and each sort runs over `list(deque)`.
- **Timed on the Tokyo VM** (its Python 3.12.16, a 200k window): 171 ms per venue, **541 ms for three venues**.
- **The windows fill at the session's own rates:** Bybit about 45 book events/s fills in about 1.2–1.5 h; Binance and OKX about 10/s fill in about 6 h. `close_total` rises over the same period, from 82 ms to about 690 ms by 03 UTC, then levels off near 750.
- **Remaining time:** 28 ms + 541 ms leaves about 150–200 ms for the sha256 pass over the part's files, the manifest write, opening the new part, and whatever else ran on the host. The split is **NOT MEASURED**.
- **What this means for step 2:** moving only fsync, line count, sha256 and the manifest to a worker leaves most of the stall in place. The health snapshot also has to leave the feed path.
  - Copying the window at the close and sorting it in the worker would keep the manifest bytes the same.
  - Alternatively, percentiles could be kept incrementally.
  - This is the build session's design choice.

**Who is hit at a rotation** (frames processed within 2 s after the new part's first row):

| Venue | Trades: processing − arrival p50 / p99 / max (ms) | Books: lower bound p99 / max (ms) |
|---|---|---|
| Binance | 124 / 17,292 / 19,073 | 74 / 827 |
| Bybit | 13 / 2,107 / 3,356 | 186 / 905 |
| OKX | 30 / 5,949 / 7,589 | 76 / 834 |

The trade figures at a rotation include the bursts of section 2.

## 2. Outside rotations: the trade queues are ours too, and they are a capacity limit

**Processing − arrival outside the rotation window, all hours:**

| Venue | Trades p50 / p90 / p99 / max (ms) | Trades above 500 ms | Books: lower bound p99 / max (ms) |
|---|---|---|---|
| Binance | **10.7** / 102 / **9,868** / 18,946 | 131,972 of 3,193,651 | 1.4 / 147 |
| Bybit | 0.19 / 10 / 402 / 3,404 | 2,103 of 232,285 | 1.7 / 154 |
| OKX | 1.2 / 40 / 1,782 / 7,153 | 9,525 of 445,287 | 1.7 / 147 |

- **Books are processed promptly outside rotations: PROVEN.** The lower bound is at most 154 ms, and p99 is under 2 ms.
- **Trades queue: PROVEN.** Binance trades wait 10 ms at the median all day. In three hours, every venue's trades wait seconds:

**Trade queue, p99 by hour (ms):**

| Venue | 05 UTC | 09 UTC | 12 UTC | other hours |
|---|---|---|---|---|
| Binance | 8,641 | 17,348 | 17,360 | 117–2,482 |
| OKX | 1,625 | 6,530 | 3,563 | 19–689 |
| Bybit | 320 | 1,253 | 1,893 | 16–330 |

- **The Binance trade tail of the calibration report (section 3 there) is therefore OURS, not Binance's: PROVEN.** Arrival stamps, taken as frames come off the socket, are on time; the processing stamps are what lag.

**Step 5, events/s at the stall** (`results/rec3v_bursts.json`):

| Worst Binance trade delay (second, UTC) | Delay | Arrivals/s, 10 s before (all venues) | of which Binance / OKX / Bybit trades | Peak arrivals in one second | Rows processed/s, same 10 s |
|---|---|---|---|---|---|
| 09:39:43 | 19.1 s | 1,408 | 832 / 373 / 138 | 2,491 | 713 |
| 12:10:34 | 18.9 s | 953 | 663 / 148 / 75 | 1,606 | 708 |
| 12:09:31 | 10.5 s | 1,103 | 691 / 212 / 133 | 3,062 | 564 |
| 05:50:35 | 10.4 s | 1,010 | 769 / 110 / 61 | 4,749 | 473 |

- **PROVEN: arrivals outran processing.** In the stall hours the recorder never processed more than **1,230–1,300 rows in a second**. Arrivals peaked at 2,950–4,750 in one second, and sustained 950–1,400/s over 10 s while processing ran at 470–710 rows/s.
  - This agrees with the A9 stress harness (dbf0c56): 10,000 events/s per venue FAILED on the Mac.
- **The queue sizes, from the recorder's own counters (`results/rec3v_costs.json`):**
  - Binance trade backlog reached **10,630 frames** at 09 UTC and 6,246 at 05 UTC, with up to 19.1 s from arrival to processing.
  - OKX reached 2,021 frames (7.6 s), Bybit 744 (3.4 s).
- **Where the time goes:**
  - **Writes are measured** (the A1 write timer, e99f289): a Binance trade write costs 0.17–0.22 ms; a book write 0.15–0.62 ms, more as the books grow through the day.
  - Writes are 1–6% of wall time per hour on average. At the 09:39 stall, 832 Binance trades/s × 0.22 ms is about 0.18 s of writes per second.
  - At 713 rows/s the loop spends about 1.4 ms per row. So **writes are roughly 15–40% of the per-row cost**.
  - **Parse, normalisation, the raw/wire hash chain and the book update are NOT MEASURED:** the recorder has no timer for them. Their split needs an in-process timer (the build session's step 5).
- **Host load: NOT PROVEN.** Other sessions' replays ran on the same 8-CPU VM during the day; at 19:40 UTC on 3 Dec the load average was 16. The recorder is one Python process, so CPU contention may have lowered its rate in these hours. No CPU record for the recorder exists.

## 3. What this changes in earlier findings

- **The calibration report (step 6), section 3:**
  - The Bybit/OKX rotation tail: confirmed ours, now with its size per close (about 0.75 s).
  - **The Binance tail, which was "venue or host NOT PROVEN", is now PROVEN ours:** our trade processing queue.
  - That report is not edited here; this file is the correction. Its section 3 should point here when next touched.
- **Recorded replays** (they use the recorded receive times) carry both effects:
  - every book frame in the about 0.75 s after each part close;
  - every trade processed late in a burst.
  - Step 4's label ("receive times include recorder rotation stalls") is needed, and the trade queue belongs in it too: "and trade processing queues of up to 19 s in bursts".
- **A live bot in the same process as a recorder would see the same delays. NOT PROVEN** for the production design: not checked whether paper and live run the recorder in the trading process.

## Status

| Claim | Status |
|---|---|
| Every part close blocks the feed loop about 0.75 s (p50 748 ms, max 1,060) | **PROVEN** |
| It grew over the session's first 6–8 h, then levelled off | **PROVEN** |
| Most of it is the health block's percentile sort over three 200k windows (541 ms on the VM) | **LIKELY**: timing and growth match; no in-process timer, so NOT PROVEN |
| Flush, close and line counts cost about 28 ms | **PROVEN** (`closed_ts_ns` minus the trigger stamp) |
| The order's own gap measure misses the stall | **PROVEN** (p50 4 ms) |
| Book frames outside rotations are processed promptly (p99 < 2 ms) | **PROVEN** (lower bound) |
| The trade tails (Binance up to 19 s; OKX 7.6 s; Bybit 3.4 s) are our processing queue, not the venues | **PROVEN** |
| Queueing in the 05/09/12 UTC hours is a capacity limit: processing peaks at about 1,300 rows/s while arrivals reach 3,000–4,750 in a second | **PROVEN** |
| Where per-row time goes: writes about 15–40%, the rest not split | **Writes PROVEN; parse / book / hashing NOT MEASURED** |
| Host CPU contention contributed | **NOT PROVEN** |
