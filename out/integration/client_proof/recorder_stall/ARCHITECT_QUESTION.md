# Question for an architect: our market-data recorder stalls its own feed loop

## Setup

**System.** A cross-venue crypto perp arbitrage system on SOL perps: Bybit quotes as maker, Binance hedges as taker, and OKX is also connected. It is Python 3.12 on one asyncio event loop per process.

**The recorder.** It is the market-data service that the paper and live bot also use for books.
- One websocket reader task per venue: books, trades, tickers and mark/index/funding.
- Each frame is parsed and normalised, then the in-memory order book is updated.
- Every frame is then written as JSON lines to four files (raw, wire, canonical, trace), with a hash chain.
- Every 8 MB the recorder rotates to a new "part" folder.

**What a rotation does today, inline on the event loop:**
- flush and close the files;
- count lines by re-reading them;
- sha256 every file;
- build a health snapshot, which computes latency p50 and p95 per venue by sorting a 200,000-sample window;
- write a manifest JSON.

**Host.** An 8-vCPU cloud VM in Tokyo, shared with batch jobs (load average up to 16 at times).

## What we measured (24 h, about 4,900 parts)

**1. Each rotation blocks the loop for about 0.75 s.**
- p50 748 ms, p99 864 ms, max 1,060 ms.
- It grew from 82 ms in the first hour to about 750 ms after 6–8 hours, then levelled off.
- Flush, close and line counting take 28 ms.
- A benchmark of the percentile sorts alone gave 171 ms per venue, 541 ms for three venues. The 200k windows fill in 1.5–6 h, which matches the growth.
- The remaining 150–200 ms (sha256, manifest) is not yet split.

**2. There is also a throughput limit, separate from rotation.**
- In busy hours, trade frames arrive at 950–1,400 per second sustained, with peaks of 2,950–4,750 in one second across the three venues.
- The loop never processed more than about 1,300 rows per second, and only 470–710 per second in the worst stretches.
- The Binance trade backlog reached 10,630 frames: up to 19 s from socket to processing.
- A write costs 0.15–0.6 ms per frame, which is 15–40% of the per-row time.
- Parse, book update and hashing are not timed yet.

**3. Outside rotations, book frames are processed promptly** (p99 under 2 ms).

**4. Our backtester replays these recordings with the recorded receive times,** so the stalls leak into the simulated latency.

## What we tried

- **Part size.** 256 MB parts gave stalls of 2–3 s; 8 MB parts give about 0.75 s, which is shorter but still there.
- **A patch, built but not merged:**
  - numpy ring buffers for the latency windows;
  - a background close-worker thread that does the fsync, line count, sha256 and manifest.
  - Rotation on the feed loop drops to about 1.3 ms p50, with identical manifest values.

## Questions

1. **Process split.** Should recording run in a separate process from the feed and trading loop, for example with frames handed over through shared memory, a pipe or a ring buffer to a writer process? Or is a writer thread in the same process enough, given the GIL? What do you run in production?
2. **Integrity at rotation.** Should we hash and count lines incrementally while writing (streaming sha256), so that closing a part costs almost nothing? And how do we keep a tamper-evident hash chain across parts when writes are asynchronous: ordering, and a crash between the last write and the manifest?
3. **Health statistics.** Is a sorted 200k window the wrong tool? Would you use a streaming quantile sketch (HDR histogram, t-digest, P²), or compute only on demand off the hot path?
4. **Capacity target and runtime.** What sustained and peak rate per venue should a recorder handle: 3 venues now, maybe about 40 symbols later? Is Python asyncio realistic here (orjson or msgspec, batched writes, uvloop)? Or should the hot path (parse, book, write) be C++ or Rust, with Python only for strategy?
5. **Isolating trading from recording.** Our paper/live bot does share its process and event loop with the recorder, and the candidate profile turns on the health block. So a 0.75 s stall delays quotes and hedges. Should a trading process ever write to disk on its event loop? What is the usual pattern: a separate recorder process, a separate host, packet-level capture?
6. **Recordings we already have.** They carry these stalls in their receive timestamps. Would you correct them (we have socket-arrival stamps for trades and books), label them, or exclude them from latency calibration?
7. **Storage layout.** Four files per frame (raw, wire, canonical, trace): should we store raw only, with sequence and arrival stamps, and derive the rest offline?
