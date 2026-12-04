# RECORDER STALL: cause test on existing recordings, and what v1_19 does during a stall (4 Dec 2026)

**What this is:**
- **Owner, 4 Dec:** "Yes, do it here". Test the cause with data we already have, instead of a new paper run.
- **The v1_19 paper-run order to the build session was withdrawn** (message sent 4 Dec).
- Read-only. No code or profile changed. No recorder touched: Singapore's pid 85619 was still running and was read at nice 19.

**Script:** `scripts/window_fit.py` (stdlib only). For each part it takes:
- the loop block `close_total` (as in `stall_measure.py`; only the head of `wire.jsonl` is read);
- each venue's latency window size at that close (`feed_health.venues[v].timing.latency_percentile_window`, which the recorder writes itself).

**Outputs:** `results/fit_rec3v.json`, `fit_recd.json`, `fit_rec3v_sg.json`, `rot_delay_rec3v.json` (from `scripts/rot_delay.py`). sha256 matched the VM copies.

## 1. Falsification test: does the stall follow the latency-window sort?

**The predictions.** If the sort in `time_integrity.report()` is the cause, then:
- (a) the block rises with how full the windows are;
- (b) a recorder with two venues levels off at about two-thirds of the three-venue level;
- (c) the fixed cost with empty windows is small.

**Median `close_total` (ms) by how full the windows were** (in units of full 200k windows):

| Full windows | 0 | 0.5 | 1.0 | 1.5 | 2.0 | 2.5 | 3.0 |
|---|---|---|---|---|---|---|---|
| Tokyo rec3v (3 venues; 4,861 parts, 22.4 h) | 71 | 121 | 187 | 270 | 393 | 538 | **755** (4,144 parts) |
| Tokyo recd (2 venues: Binance, Bybit; 1,141 parts, 11.0 h) | 69 | 122 | 192 | 293 | **475** (623 parts) | n/a | n/a |
| Singapore rec3v_sg (3 venues; 3,700 parts, 17.5 h) | 50 | 79 | 117 | 156 | 214 | 265 | **360** (2,355 parts) |

**Results:**
- **(a) PASS.** On all three recordings the block rises steadily with window fill, at every step.
- **(b) PASS.** The two-venue recorder levels off at 475 ms, against 755 ms for three venues on the same host and days. Without the fixed cost: (475 − 69) / (755 − 71) = **0.59**, against 2/3 predicted.
- **(c) PASS.** With empty windows the block is 50–71 ms: flush, close, line counts, sha256 and the manifest at 8 MB parts.

**Cost per full window:**

| Host | Cost per full window (ms) |
|---|---|
| Tokyo rec3v | (755 − 71) / 3 = **228** |
| Tokyo recd | (475 − 69) / 2 = **203** |
| Singapore rec3v_sg | (360 − 50) / 3 = **103** |

- The microbenchmark timed on Tokyo gave 171 ms per venue (two sorts of 200k). It sits between the two hosts.
- Tokyo was loaded by other sessions' replays (load average 7–16) and Singapore was not (load 0.5), so the sort cost depends on the host. Host load as the reason for the gap is **NOT PROVEN**.
- A straight line in n·log n fits only roughly (r² 0.89 / 0.84 / 0.74, negative intercepts). The cost rises faster than n·log n near full windows. The likely reason is copying `list(deque)` and memory effects, **NOT PROVEN**. The shape table above is the evidence; the line is not.

**Once the windows are full, the stall still creeps up** (median `close_total` in 3 h blocks, from `rows_every_10th`):

| Recording | 0–3 h | 3–6 h | 6–9 h | 9–12 h | 12–15 h | 15–18 h |
|---|---|---|---|---|---|---|
| Tokyo rec3v | 665 | 719 | 764 | 753 | 774 | 793 |
| Tokyo recd | 457 | 488 | n/a | n/a | n/a | n/a |
| Singapore rec3v_sg | 344 | 356 | 368 | 372 | 394 (1 row) | n/a |

**What grows besides the windows.** The rise is about 15–20% over the session, against tenfold while the windows fill. Something else also grows with session time. Its cause is **NOT PROVEN**; candidates are the growing health block and the book writes, which get slower through the day (`STEP1_RESULTS.md`).

**Verdict:** the cause is no longer just LIKELY. **The health block's latency-percentile sort is the main cause of the rotation stall: PROVEN from three recordings on two hosts, with the two-venue control.**
- 50–70 ms per close is the inline flush, line counts, hashing and manifest at 8 MB parts.
- A smaller drift of 15–20% after the windows fill is not explained.

**Singapore's earlier result.** "No rotation stall so far on Singapore" (`singapore/SG_DATA_SANITY_RESULTS.md`, first 2 h) was early: its windows weren't full yet. Singapore stalls too, at about 360 ms rather than 755.

## 2. The stall shows up in the arrival stamps too

**Why the arrival stamp is late too.** The arrival stamp is taken by a reader task on the **same event loop**. While `_close_part` blocks, no task runs, the reader included. Frames that land during the block wait in the socket buffer and are stamped only after it ends. So for those frames, arrival − exchange time contains the stall.

**Measured on Tokyo rec3v** (`scripts/rot_delay.py`, `results/rot_delay_rec3v.json`): book receive (arrival) − exchange time, all 4,863 parts, inside the 2 s after a part starts and elsewhere.

| Venue | Books in the rotation window | over 500 ms | over 1,000 ms | over 2,000 ms | Books elsewhere | over 500 ms | over 1,000 ms | over 2,000 ms |
|---|---|---|---|---|---|---|---|---|
| Bybit | 430,152 | **50,862 (11.8%)** | 0 | 0 | 2,789,691 | **0** | 0 | 0 |
| OKX | 96,491 | **11,113 (11.5%)** | 0 | 0 | 695,508 | 7 | 0 | 0 |
| Binance | 93,417 | 18,252 (19.5%) | 7,776 | 6,497 | 677,609 | 16,651 | 14,482 | 12,468 |

- **Bybit and OKX: PROVEN.** Every book over 500 ms (barring 7 for OKX) falls in the 2 s after a part close. None reaches 1,000 ms.
- **Binance:**
  - It also has books delayed past 1–2 s **outside** rotations.
  - Its books over 1,000 ms cluster in the trade-burst hours of `STEP1_RESULTS.md` section 2 (UTC 09: 7,768; 12: 6,765; 10: 3,317; 14: 1,961; 05: 662), not in rotations alone.
  - That points at Binance books waiting behind the trade burst, or at Binance itself. Which one is **NOT TRACED**.

## 3. What a stall does to a v1_19 session (code reading, 4 Dec core HEAD e3e6a1b)

**Is v1_19 exposed? PROVEN by code.**
- Paper/live runs `LiveOrderBookService` inside the trading process and event loop (`paper_live.py:210`).
- v1_19 sets `recorder_health_block: true`, which `paper_live.py:157` turns into `feed_health_block=True`. So the sort runs at every part close.
- So does v1_18, and every profile from v1_11 to v1_20.

**Part size: 256 MB unless the operator passes one.**
- The paper command (`cli.py:291`) builds its feed settings with `_live_settings(args)`. Its defaults are `--rotate-bytes` 256 MB and `--rotate-seconds` 3600 (`cli.py:324-325`). Neither the profile nor `paper_live.py` sets a part size.
- On 2 Dec, 256 MB parts stalled the recorder for 2–3 s at each rotation **before** the windows had filled, with BOOK_STREAM_SILENCE + RESYNC on all three venues.

**v1_19 rules during a stall** (books stamped at arrival; the feed-health monitor gets the corrected arrival − exchange delay, `session.py:1724-1728`):

| v1_19 rule | Does a recorder stall trip it? | Evidence |
|---|---|---|
| Feed health DEGRADED (`delay_degraded_ms` 500) → `block_new_quotes_on: DEGRADED`, then `recover_s` 2.0 | **Yes, at most closes on Tokyo** (8 MB parts, full windows) | 11.8% of Bybit and 11.5% of OKX books in the rotation window are over 500 ms; 4,347 of 4,863 closes blocked over 500 ms. On Singapore (360 ms) mostly no: not counted. |
| FEED_DELAYED (`feed_delayed_ms` 1000) | **Not from rotations at 8 MB parts on Bybit or OKX** (0 over 1,000 ms). Yes on Binance in burst hours, inside and outside rotations | table above |
| Feed health UNSAFE (`delay_unsafe_ms` 2000) → `cancel_quotes_and_pause` (every resting quote cancelled) | Not at 8 MB parts on Bybit or OKX. **Likely at every rotation at 256 MB parts** (2–3 s blocks, 2 Dec) | 2 Dec recorder; not measured in a paper session |
| OWN_LAG (`own_lag_ms` 100) → `no_new_quotes` | Yes, for frames already queued before the block | code (`session.py:1767`). Frames stamped after the block show little own lag. |
| Backlog resync (a book frame waited longer than `max_book_age_ms`: 1,000 ms in every shipped config) | Rare at 8 MB parts (Tokyo rec3v: 1, Bybit; recd 0; Singapore 0) | recorder counters |
| Hedges, unwinds, cancels | Not held by any feed rule (profile: "never held by any of these") | They still can't run while the loop is frozen: one due during a block waits for it (asyncio runs one task at a time). |

**How much quoting time is lost (an estimate, NOT MEASURED in a paper session).**
- At 8 MB parts a close comes about every 17 s on both hosts.
- On Tokyo with full windows, a close takes the books past 500 ms (DEGRADED). New quotes are then held for the block plus the 2 s recovery: (0.75 + 2) / 17 ≈ **16% of the time**. A loop freeze alone would be about 4.4%.
- The size of the recovery hold depends on how `recover_s` applies, which is read from the profile comment ("a state improves only after this long of observations that are all better"), not traced through a run.
- On Singapore (360 ms) most closes would stay under 500 ms.

## Status

| Claim | Status |
|---|---|
| The health block's latency-percentile sort is the main cause of the rotation stall | **PROVEN** (three recordings, two hosts, the two-venue control) |
| Fixed close cost at 8 MB parts, empty windows | **PROVEN**: 50–71 ms |
| A 15–20% drift after the windows are full | **PROVEN**; cause NOT PROVEN |
| The stall's size depends on the host (Tokyo 755 ms, Singapore 360 ms at full windows) | **PROVEN**; that host load is the reason: NOT PROVEN |
| The stall is in the arrival stamps too: Bybit and OKX books over 500 ms only at rotations | **PROVEN** (Tokyo rec3v) |
| Binance books over 1–2 s in burst hours, outside rotations too | **PROVEN**; cause NOT TRACED |
| v1_18/v1_19 paper/live runs the sort on its own trading loop | **PROVEN** by code |
| On Tokyo with full windows, a v1_19 session would go DEGRADED and hold new quotes at most closes (about 16% of the time) | **LIKELY**: delays measured, rule read from code; not run as a paper session |
| At the default 256 MB parts, every rotation would trip UNSAFE (cancel all quotes) | **LIKELY** (2 Dec recorder evidence, same code); not measured |
| A hedge due during a stall waits up to the stall length | **PROVEN** by how asyncio works; how often: NOT MEASURED |

**What this means for the fix (owner's choice, recorder fix on hold):**
- Turning off `recorder_health_block`, or moving the snapshot off the loop as the parked close-worker patch does, removes the main part of the stall.
- Small parts, or hashing and line-counting as we write, remove most of the rest.
- Taking the reader off the trading loop (a separate thread or process) is what keeps the arrival stamps honest during any block.
- The trade-burst backlog (`STEP1_RESULTS.md` section 2) and the Binance burst delays are a separate capacity limit and stay either way.
