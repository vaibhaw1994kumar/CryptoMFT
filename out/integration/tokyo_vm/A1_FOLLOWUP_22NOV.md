# A1 follow-up: report only (owner's six questions, 22 Nov)

EXPLORATORY. Source: the A2 paper session on the AWS Tokyo VM (v1_18, public mainnet feeds, no orders). Host labelled NOT_REPRESENTATIVE until the owner names the production host. Nothing in the profile, the code or the presets was changed. Numbers from `a1_followup.json` (this folder), computed on the VM by a run wrapper (`~/cmft/a3/a1_followup.py`) over the session's own files: `paper_timestamps.jsonl` (book frames), recording parts 1-3 (`canonical.jsonl`, `trades.jsonl`) and `latency_report.json`.

## 1. Clock over the same hour
60 chrony reads by the session itself, Amazon Time Sync, stratum 4, leap Normal:

| | p50 | p99 | max |
|---|---|---|---|
| abs(offset) | 0.0017 ms | 0.011 ms | 0.011 ms |
| root delay | 0.431 ms | 0.534 ms | 0.534 ms |
| root dispersion | 0.319 ms | 0.422 ms | 0.422 ms |
| **root distance = root delay / 2 + root dispersion (owner's rule)** | **0.541 ms** | **0.689 ms** | **0.689 ms** |
| combined bound = abs(offset) + root distance (the gate's uncertainty) | 0.541 ms | 0.689 ms | 0.689 ms |

- Root distance stays at or below 5 ms all hour: PASS for this hour. The 24 h PASS comes from hostmeasure (ends 23 Nov ~17:15 UTC).
- Clock gate: 148,284 evaluations, all `ok` (worst checked offset 0.045 ms, worst uncertainty 0.69 ms), 0 quotes blocked.

## 2. Sample
- **Window:** 2026-11-22 16:15:03 to 17:15:03 UTC (60 min). One clock hour is not available, so the split below is 16:15-17:00 (45 min) against 17:00-17:15 (15 min). Hour-by-hour figures over 24 h come with hostmeasure.
- **Messages per venue and stream:**

  | stream | messages |
  |---|---|
  | Binance book (depth@100ms) | 33,171 |
  | Binance trades | 55,512 |
  | Bybit book (orderbook.50) | 118,138 |
  | Bybit trades | 14,174 |

- **Exchange time to our receive, by part of the hour** (ms, n / p50 / p99 / max):

  | stream | 16:15-17:00 | 17:00-17:15 |
  |---|---|---|
  | Binance book | 24,874 / 2.22 / 17.0 / 403 | 8,297 / 2.19 / 24.8 / 158 |
  | Bybit book | 87,889 / 3.79 / 16.6 / 509 | 30,249 / 5.12 / 16.6 / 251 |
  | Binance trades | 38,377 / 13.1 / 625 / 1,307 | 17,135 / 12.7 / 136 / 1,329 |
  | Bybit trades | 10,290 / 6.9 / 402 / 1,308 | 3,884 / 7.0 / 54 / 1,163 |

## 3. Which timestamps, their step, and the plus-or-minus
- **Which venue field is "exchange time":**
  - Binance book: `E` (event time); the match time `T` is kept as the source time.
  - Bybit book: `ts` (publish time); the matching-engine time `cts` is the source time.
  - Trades on both venues: `T` (trade time).
- **Resolution:** every exchange timestamp of every venue and stream is a whole millisecond, so the resolution is **1 ms**.
- **Smallest non-zero difference between successive values:** Bybit book 1 ms, both trade streams 1 ms. Binance book 19 ms (`E`) and 22 ms (`T`): that is the stream's 100 ms batching, not its resolution.
- **Our receive stamps** are nanosecond wall-clock readings. Smallest observed difference: 6-8 µs on book frames (arrival stamps), 0.31-0.35 ms on trades (one processing stamp per frame, so several trades can share it).
- **The plus-or-minus around each figure,** summed:
  - (a) 1 ms of exchange-timestamp resolution. If the venue truncates, the true delay is up to 1 ms LESS than shown; if it rounds, ±0.5 ms. Which one each venue does is UNVERIFIED.
  - (b) our host clock: ±0.69 ms at most (root distance above).
  - (c) the venue's own clock against ours, from A5: Binance ±1.6 ms around an offset of +0.21 ms; Bybit ±2.3 ms around -0.85 ms (best probe).
  - Not removed: (c) is the largest. Offset-corrected values would be Binance 0.21 ms lower and Bybit 0.85 ms higher.
- **Book p50, restated:**
  - Binance 2.21 ms; truncation makes it 1.2-2.2 ms, ±0.7 ms host, ±1.6 ms venue clock.
  - Bybit 4.16 ms; 3.2-4.2 ms, ±0.7 host, ±2.3 venue clock.
  - **At p50 the error terms are as large as the figures; only the p90 and above are firm.**

## 4. What "our processing" measures (code read: `live_feed.py` `_apply_and_record`, `paper_live.py` `_on_book`)
- **Starts:** at the book frame's ARRIVAL stamp (v1_18 `feed_arrival_stamp: true`: a reader task per connection stamps each frame when it takes it off the socket).
- **Ends:** at the start of the paper session's handler for that frame (`processed_ts_ns`), BEFORE the session and strategy work on it.
- **Includes:**
  - the wait in our queue;
  - JSON parse and normalise;
  - **the recorder's write** (buffered: flushed every 200 writes or 0.25 s);
  - the session's timers;
  - the book update and its checks.
- **Excludes** the session and strategy work for the frame. That work is timed separately (wall-clock stage timers, ms p50 / p99 / max):

  | stage | p50 | p99 | max |
  |---|---|---|---|
  | session work per frame | 0.68 | 2.2 | 1,347 |
  | strategy evaluation | 0.28 | 0.45 | 1,347 |
  | feed to strategy | 0.20 | 1.55 | 10.6 |

- **With and without the recorder's write: NOT MEASURED.** No timer wraps the write alone; giving it needs one stage timer around `recorder.record_event` (a small code change, not made).
- **Receive to processed** (book frames, ms):

  | | p50 | p90 | p99 | p99.9 | max | > 50 | > 100 | > 500 |
  |---|---|---|---|---|---|---|---|---|
  | Binance | 1.48 | 2.49 | 14.5 | 18.5 | 601 | 3 | 2 | 1 |
  | Bybit | 0.98 | 1.25 | 14.1 | 24.6 | 540 | 13 | 5 | 1 |

## 5. Maxima and the tail (ms; counts of messages above each limit)
| stream | basis | p50 | p90 | p99 | p99.9 | max | > 50 ms | > 100 ms | > 500 ms |
|---|---|---|---|---|---|---|---|---|---|
| Binance book | exchange `E` to arrival | 2.21 | 4.14 | 18.0 | 81.8 | 403 | 73 | 25 | 0 |
| Binance book | match `T` to arrival | 7.70 | 17.5 | 31.0 | 84.3 | 408 | 79 | 25 | 0 |
| Bybit book | publish `ts` to arrival | 4.16 | 5.88 | 16.6 | 113 | 509 | 236 | 129 | 2 |
| Bybit book | match `cts` to arrival | 12.1 | 22.3 | 27.3 | 117 | 533 | 265 | 137 | 3 |
| Binance trades | trade `T` to processing stamp | 12.9 | 52.2 | 613 | 749 | 1,329 | 5,887 | 2,664 | 897 |
| Bybit trades | trade `T` to processing stamp | 6.98 | 43.5 | 397 | 578 | 1,308 | 1,190 | 846 | 20 |

**The trade rows are not feed latency alone:**
- Trade frames are NOT arrival-stamped (only book frames are), so their receive time is taken when our process gets to them. Their tail (Binance 897 trades above 500 ms, max 1.33 s) most likely includes our own queueing behind book processing in busy bursts.
- This is UNVERIFIED: separating venue delay from our backlog needs arrival stamps on trade frames, a small code change not made.
- It matters because simulated fills need a real trade, so trade timing feeds the queue simulator.

## 6. Preset and floor values these numbers would suggest: for the owner's approval after the full 24 h; NOT applied
Today: `latency_preset: singapore`, labelled ASSUMED and pre-migration.

| | feed (ms) | entry (ms) | cancel (ms) | jitter (ms) | floor (ms) |
|---|---|---|---|---|---|
| Bybit, today | 2.0 | 6.0 | 6.0 | 2.5 | none |
| Binance, today | 36.0 | 40.0 | 40.0 | 8.0 | entry 35, cancel 35 |

The preset's feed term is "exchange match to our process sees it", so the comparable measurement is match time to processed: match-to-arrival plus arrival-to-processed.

| | measured match to processed, p50 / p90 / p99 (ms) | candidate feed (p50) | candidate jitter |
|---|---|---|---|
| Bybit | ~13 / ~24 / ~41 | ~13 ms (today 2.0: too LOW) | ~10 ms |
| Binance | ~9 / ~20 / ~45 | ~9 ms (today 36: too HIGH) | ~10 ms |

- These p50 + p90 sums are approximate: percentiles of two stages do not add exactly. The 24 h run gives the distribution end to end.
- **Entry and cancel: NOT MEASURED.** No order was sent: paper uses the simulator, and T1 placed none. Public REST round trips from the VM give only a lower bound for a one-way send (p50: Binance 4.1-4.3 ms, Bybit 6.5-8.9 ms). The real values need A3 send-to-ack.
- **The 35 ms Binance floor** assumes a host far from Binance. From Tokyo, Binance REST is about 4 ms round trip, so the floor is probably too high. Keep it until send-to-ack is measured.
- The code's `tokyo` preset (Binance near, Bybit far at 36 ms) predates Bybit's 12 Nov move to Tokyo and matches neither venue now.
- For the owner after 24 h:
  - a new preset name (for example `tokyo_measured_2026_11`) built from hostmeasure;
  - entry and cancel left ASSUMED until A3;
  - a decision on the Binance floor.
  - Changing the profile means a new profile version, not an edit of v1_18 (the owner's rule).
