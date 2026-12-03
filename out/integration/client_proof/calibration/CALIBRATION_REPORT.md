# Client proof step 6: calibration report, recorded data against v1_19 (3 Dec 2026)

**Scope.**
- This is a report only: no code or profile was changed.
- It compares what the recorded public data shows with the values in `profiles/perp_perp_maker_taker_v1_19.yaml`.
- Every claim is marked **PROVEN**, **NOT PROVEN** or **BLOCKED**.
- Parameters that only our own orders or fills can calibrate are listed separately in `ASSUMED_NEEDS_OWN_FILLS.md`. They stay ASSUMED.

## 1. Sources and method

| Recording | Where | Venues | Span | Parts |
|---|---|---|---|---|
| **rec3v**: the three-venue recording of 2–3 Dec | Tokyo VM (the production host), `~/cmft_okx_rec_20261202c/rec3v` | Binance, Bybit, OKX (SOLUSDT / SOL-USDT-SWAP perps) | 22.41 h | 4,863 |
| **29 Oct** | Mac copy of `data/live_sessions/solusdt/2026-10-29/…/e9b81728…` (hash-identical to the VM copy) | Binance, Bybit | 14.05 h | 1,452 |
| **30 Oct** | Tokyo VM, `~/data/live_sessions/solusdt/2026-10-30` | Binance, Bybit | 24.00 h | 2,152 |

**Scripts** (stdlib only, read-only, nice 10 / 19, outputs in `~/cmft_calib_20261203/` on the VM, copied to `aggregates/`, sha256 matched):
- **`scripts/calib_stats.py`**
  - Rebuilds each venue's book from the recorded snapshots and deltas.
  - Samples it once per exchange-second, giving spread, touch size, depth within 2 / 5 / 15 bps, and the VWAP walk for 1 / 25 / 100 / 300 SOL.
  - Per event: book and trade latency (receive − exchange time), and the gap between book messages.
  - Trades per minute, the funding and mark rows, and the mid basis between venues at common seconds.
- **`scripts/calib_followup.py`** (rec3v only): price range from the trade prints; latency above 500 / 2000 ms by UTC hour and by position in the recorder's part; late episodes; the recorder's clock block.

**Clock basis.** In rec3v every part manifest (4,862 of 4,862) records the host clock as `SYNCED`, with source `EXCHANGE_TIMESTAMP_LOW_QUANTILE`. The host offset correction is on, with an estimate of **0 in every part**.
- So the receive times are raw host stamps: nothing was shifted during the recording.
- The latencies below therefore include each venue's clock offset from the host (about 1–3 ms by A5, 22 Nov). chrony is not recorded in the manifests.
- **The October recordings were made before Bybit moved to Tokyo** (12 Nov). Binance's 35 ms floor in them (p1 35.0–35.1 ms) is that older geography, and their host clock state is UNKNOWN.
  - **Their latency is NOT COMPARABLE with v1_19's Tokyo preset.**
  - Their spread, depth, trade and funding figures are still market structure, at a price near 100 rather than 68.

**What a recorded replay uses.** `session_replay` replays a recorded session at the **receive times as recorded** (`_markout_views`: "receive time as recorded (the recorder's host clock)"). The latency preset's feed delay is used only for data whose local stamps are not trusted (`trust_local_ts: false`), meaning the March-2024 runs.

## 2. Feed latency (v1_19 `latency_preset: tokyo_host_measured`; OKX from `OKX_LATENCY`)

**Book latency, receive − exchange time (ms):**

| Venue | v1_19 feed (mean / jitter) | Fit it was built from (22 Nov, 1 h) | rec3v p10 / p50 / p90 / p99 / max | 30 Oct p50 / p99 (older geography) |
|---|---|---|---|---|
| Binance | 3.31 / 3.72 | p50 2.2, p99 18.0 | 1.81 / **2.14** / 35.0 / **20,294** / 44,020 | 36.0 / 195 |
| Bybit | 5.00 / 3.23 | p50 4.2, p99 16.6 | 3.25 / **4.11** / 7.8 / **596** / 978 | 3.6 / 126 |
| OKX | 9.0 / 3.0 (K1, 25 Nov, about 9 ms p50) | — | 5.70 / **7.12** / 14.7 / **576** / 920 | — |

- **The medians: PROVEN to match on the production host.**
  - Binance: 2.14 ms recorded against the fit's 2.2.
  - Bybit: 4.11 against 4.2.
  - OKX: 7.1 against the assumed 9.0, slightly faster.
  - That is 22.4 h of data against the 1 h the preset was fitted on.
- **The tail: PROVEN not to match.**
  - The lognormal preset reaches about 17–18 ms at p99.
  - Recorded p99s are 0.6 s (Bybit, OKX) and 20 s (Binance).
  - What causes the tail: see section 3.
- **Effect on results.**
  - The mismatch moves no recorded-session replay, because those use the recorded receive times, tail included.
  - It does affect runs on untrusted-stamp data (March 2024): their simulated feed has no stalls. **NOT PROVEN** that March results are representative of feed stalls.
- **Trade latency, rec3v p50 / p99 (ms):** Binance 25.7 / 19,262; Bybit 10.6 / 1,082; OKX 11.0 / 3,349. Trades arrive later than book updates on every venue; the preset has one feed figure per venue.

## 3. Where the latency tail comes from (rec3v)

**Source:** `aggregates/rec3v_followup.json`, from `calib_followup.py` over all 4,863 parts. The recorder rotates parts about every 16.6 s.

**Late book events, receive − exchange time:**

| Venue | Above 500 ms | Above 2,000 ms | Late events in the **first second of a part** | Late events later in the part | Longest run of late events |
|---|---|---|---|---|---|
| Bybit | 50,876 (1.58%) | 0 | **50,876 (100%)** | 0 | 0.08 s |
| OKX | 11,123 (1.40%) | 0 | **11,109 (99.9%)** | 14 | 0.02 s |
| Binance | 34,906 (4.53%) | **18,965 (2.46%)** | 16,239 (47%) | **18,667 (53%)** | **10.5 s** (116 events) |

- **PROVEN: the 0.6 s tail on Bybit and OKX comes from the recorder, not the venues.**
  - Every late Bybit book event, and all but 14 of OKX's, arrives within the first second of a new part.
  - That is the moment the recorder closes one part and opens the next.
  - None lasts longer than 0.08 s as a run, and none passes 1 s.
  - **Why** the rotation delays receive stamps, and why it grows through the recording, is **NOT PROVEN**. The late counts per hour rise from 0 in the first four hours (19:00–22:59 UTC on 2 Dec) to 2,500–5,000 an hour on Bybit from 05:00 UTC on 3 Dec.
  - Candidates: the growing part folder, or load from other jobs on the VM (other sessions' replays ran there during the day). Neither is checked.
  - **Known before:** the recording wrapper (`okx_recording_2dec/run_three_venue_record.py`, `rotate_bytes`) notes that 256 MB parts "stall the feeds for seconds at each rotation (seen 2 Dec)", and that small parts are "the fix under test".
    - rec3v ran with 8 MB parts.
    - So the smaller parts cut the stall from seconds to under 1 s, but did not remove it.
- **Binance has a second, separate tail: PROVEN that it is concentrated in a few hours.**
  - Events above 2 s: 7,319 at 09 UTC, 2,992 at 10 UTC, 6,571 at 12 UTC, 1,529 at 14 UTC, 397 at 15 UTC. At most 109 in any other hour, and 0 in most.
  - In the same hours, trade prints were late on Binance (above 2 s: 124,424 at 09 UTC, 81,052 at 12 UTC) and also on OKX (6,554 / 4,636) and Bybit (3,042 at 12 UTC).
  - The price fell from 72.9 to 62.3 over the recording.
  - **Whether the stalls are Binance's (heavy-traffic hours) or our host's (backlog in those hours): NOT PROVEN.** That late trades show up on all three venues at 09 and 12 UTC points to the host or the market rather than to Binance alone.
- **What this means for v1_19 (a caveat, no fix proposed):**
  - **Recorded replays inherit the recorder's stalls.** Any recorded-session replay of rec3v uses these receive times, rotation stalls included, through `feed_health` and `max_book_age_s`. That includes the v1_19 runs other sessions have on the Tokyo VM.
  - Whether a live bot would see the rotation stalls is **NOT PROVEN**: the bot is a separate process from the recorder.
  - The hours with Binance stalls would put `feed_health` in DEGRADED and UNSAFE (above 500 / 2,000 ms) on the hedge venue, which withdraws every maker quote.
- **The traded price range** (used in section 5): Binance 62.29–72.87, Bybit 62.27–72.87, OKX 62.27–72.86.

## 4. Book update spacing and silence (v1_19 `feed_health`, `max_book_age_s` 0.5)

**Gap between book messages on one venue (ms), rec3v:**

| Venue | p10 | p50 | p90 | p99 | p99.9 | max |
|---|---|---|---|---|---|---|
| Binance | 91.7 | **102.4** | 115.1 | 148.7 | 855 | 4,232 |
| Bybit | 17.7 | **20.0** | 39.8 | 119.8 | 740 | 5,305 |
| OKX | 94.2 | **99.9** | 103.6 | 210.2 | 856 | 2,704 |

- **PROVEN: the hedge venue's book (Binance) updates about every 100 ms; OKX's does too; Bybit's about every 20 ms.**
  - So the Binance view book is up to about 100 ms old between updates by construction.
  - `max_book_age_s` 0.5 and `silence_degraded_ms` 500 sit well above that spacing: a normal Binance book is never "old".
  - The 50 ms markout horizon in v1_19 is finer than Binance's and OKX's update spacing. P2's `markout_support` already reports horizons below the spacing.
- **PROVEN: `silence_degraded_ms` 500 will trigger.**
  - At least 0.1% of book gaps exceed 500 ms on every venue (p99.9 740–856 ms).
  - Bybit was silent for 5.3 s once (above `silence_unsafe_ms` 5,000 and `dead_feed_s` 5).
  - Binance's and OKX's longest silences were 4.2 s and 2.7 s.
  - **How often in time** (episodes per hour): **NOT PROVEN**. The script records the distribution, not episodes.
- **The book resyncs and their quality: PROVEN clean in rec3v.**
  - Book snapshots: Binance 18, Bybit 4, OKX 13 in 22.4 h.
  - Crossed samples: 0 of 80,651 / 80,685 / 80,677 one-second samples.
  - October: 29 Oct Binance 3 crossed samples, 30 Oct Binance 30 (of 86,297).

## 5. Spread, depth and walk (v1_19 `placement: deep`, `max_walk_bps` 2.0, `depth_utilisation` 0.5 (strategy defaults, not overridden), clip 1 SOL, `max_venue_imbalance_base` 2.0, `execution.hedge.max_slip_bps` 15, `unwind_band_bps` 15, `aggressive_unwind_band_bps` 30)

| rec3v, one sample per second | Binance | Bybit | OKX |
|---|---|---|---|
| Spread p1 / p50 / p99 (bps) | 1.375 / 1.460 / 1.585 | 1.375 / 1.460 / 1.585 | 1.375 / 1.461 / 1.585 |
| Touch size p1 / p50 (SOL), bid | 54 / 1,180 | 4.8 / 561 | 14 / 1,077 |
| Depth within 2 bps p50 (SOL), bid / ask | 3,297 / 3,436 | 2,637 / 2,385 | 3,179 / 3,315 |
| Walk to buy 1 SOL, every percentile and max (bps) | 0 | 0 | 0 |
| Walk to buy 25 SOL p99 / max (bps) | 0 / 1.57 | 1.26 / 3.09 | 0.63 / 4.05 |
| Walk to buy 300 SOL p99 / max (bps) | 1.19 / 2.81 | 1.50 / 3.73 | 1.41 / 4.71 |
| Visible book shorter than 300 SOL | never | never | never |

- **PROVEN (derived): the spread is one tick (0.01) on all three venues.**
  - The spread percentiles are the same on the three venues to three decimals.
  - Converted with the traded price range (section 3), they equal 0.01 from p1 to p99.
  - October shows the same: 0.996 bps p50 at a price near 100. The script stored bps, not ticks, so "one tick" is derived.
  - **Consequence:**
    - With `placement: deep` there is no price inside the spread.
    - Every quote rounds onto the touch (`join_touch_on_tick_rounding: true`) and joins the back of the touch queue.
    - On Bybit that queue is 561 SOL at p50 (p10 126) against a 1 SOL clip.
    - The queue position is market data. How fast a quote at the back of it fills is the ASSUMED queue model (`ASSUMED_NEEDS_OWN_FILLS.md`).
- **PROVEN: the walk never binds at our size.**
  - A 1 SOL hedge never walks past the touch at any sampled second on any venue.
  - A 25 SOL hedge stays at the touch at p99 on Binance.
  - So `max_walk_bps` 2.0 × `depth_utilisation` 0.5 never limits a 1–2 SOL hedge on visible depth.
  - Neither do `max_slip_bps` 15, `unwind_band_bps` 15 or `aggressive_unwind_band_bps` 30: even 300 SOL needs at most 4.7 bps.
- **Hedge slippage, NOT PROVEN.** This checks depth only, sampled once a second. A hedge is sent right after our maker fill, the moment of adverse selection, and slips by the price move during its latency. That move is not measured here; the own-fill part stays ASSUMED.

## 6. Funding (v1_19 `funding_window_s` 30, `funding_expected_holding_s` 28800, `funding_credit: floor_zero`; funding booked by the core `FundingEngine`)

| | Binance | Bybit | OKX |
|---|---|---|---|
| Interval | 8 h (**derived**: the stream has no interval field; its next-funding times are 28,800 s apart) | 8 h (field, every row) | 8 h (field, every row) |
| Next-funding time present | yes | yes | yes |
| Derivative rows in 22.4 h | 80,691 (about 1 per s) | 630,692 | 654,350 |
| Funding rate p10 / p50 / p90 (bps per 8 h), rec3v | −2.00 / −1.14 / 1.00 | −1.04 / −0.35 / 1.00 | −1.28 / −0.69 / 0.71 |
| Mark − index p50 (bps), rec3v | −6.1 | −5.9 | −7.3 |

- **PROVEN: the 30 s funding window can be evaluated on all three venues.** Every venue sends the next funding time, and all three settle on the same 8-hourly schedule (00:00 / 08:00 / 16:00 UTC).
- **PROVEN: funding is large next to the edge threshold.**
  - For long Bybit / short Binance (the v1_19 maker side, bid), the 8 h charge is the Bybit rate minus the Binance rate.
  - Taking a **difference of the two medians** (not the median of a per-second paired difference, which was not computed): 2–3 Dec: −0.35 − (−1.14) = **+0.79 bps**, a cost close to `min_net_edge_bps` 1.0.
  - 29 Oct (+0.73 − 1.00) and 30 Oct (−0.67 − 0.53) give a credit, which `floor_zero` counts as 0.
  - So the funding term changes from day to day between 0 and about 1 bp. Its size depends on `funding_expected_holding_s` (8 h), an ASSUMED holding time that only our own fills can measure.
- 29 Oct Binance p50 is 1.00 bps, its base rate, unchanged most of the day.

## 7. Trades and participation (v1_19 `participation_max` 0.10 over `participation_window_s` 60, at the quote's price level)

| | Binance | Bybit | OKX |
|---|---|---|---|
| Trades per minute p10 / p50 / p90, rec3v | 578 / 2,288 / 6,112 | 110 / 529 / 1,863 | 60 / 278 / 942 |
| Volume per minute p10 / p50 (SOL), rec3v | 3,847 / 23,781 | 737 / 5,951 | 1,293 / 9,718 |
| Trade size p50 / p90 (SOL) | 0.39 / 27 | 0.6 / 38 | 3.0 / 96 |
| Bybit volume per minute p10, 29 Oct / 30 Oct | — | 638 / 702 | — |

- **NOT MEASURED: whether the participation cap binds.** The cap counts the volume printed **at the quote's price level** in the last 60 s; this script measured volume per venue, not per level. Venue-wide, 10% of a quiet minute on Bybit is about 74 SOL, far above a 1 SOL clip, but that does not show the per-level figure.
- **OKX trade sizes are larger** (p50 3.0 SOL against 0.4–0.6). This is consistent with OKX's trade channel reporting one row per taker order rather than per fill. **NOT PROVEN.**
  - `config/instrument_rules_solusdt_perp.json` records OKX `contract_value` 1 (read from OKX's instruments endpoint, 2 Dec), so the quantities are already in SOL.
  - The raw `ctVal` was not saved, so that value is **PROVEN by the record only**.

## 8. Cross-venue basis (context for `min_net_edge_bps` 1.0, fees about 2.7 bps per maker-hedge pair, `dislocation.open_bps` 10)

**Mid basis (bps), at seconds where both venues had a sample:**

| | p1 | p10 | p50 | p90 | p99 | p99.9 | max |
|---|---|---|---|---|---|---|---|
| Binance − Bybit, rec3v | −3.12 | −1.55 | 0.00 | 1.48 | 2.99 | 4.48 | 14.24 |
| Binance − OKX, rec3v | −1.57 | −1.41 | 0.00 | 2.94 | 4.42 | 5.89 | 15.82 |
| Bybit − OKX, rec3v | −1.50 | 0.00 | 1.40 | 2.92 | 4.38 | 5.81 | 7.29 |
| Binance − Bybit, 30 Oct | −1.06 | 0.00 | 2.09 | 4.13 | 5.25 | 6.34 | 8.57 |

- **PROVEN (derived):** with a one-tick spread (1.46 bps), every mid lies on the half-tick grid, so the mid basis moves in steps of about 0.73 bps. The percentiles sit on that grid: 1.48, 2.94 and 4.42 bps are 2, 4 and 6 steps.
- **PROVEN: a mid basis beyond fees plus the threshold (about 3.7 bps) is rare.** On 2–3 Dec:
  - Binance − Bybit: under 1% of seconds on each side (p99 2.99, p1 −3.12).
  - The two OKX pairs: between 1% and 10% on the positive side (p90 about 2.9, p99 about 4.4).
  - This is context only: the strategy's edge also counts the maker's position in the spread, the expected hedge move and funding, so the mid basis is not the edge.
- **NOT PROVEN:** how often `dislocation.open_bps` 10 opens. The monitor measures deviation from a 1-hour baseline at the clip's executable price, not the raw mid basis. The raw basis passed 10 bps only at its extremes (max 14–16 bps).

## 9. Not checked

- `margin_warning.stressed_move_bps` 190: the largest 60 s move was not recomputed on rec3v. **NOT MEASURED.**
- Volume at a price level (the participation cap): **NOT MEASURED** (section 7).
- The price move over the hedge latency (hedge slippage, `hedge_move_calibration` market part): **NOT MEASURED** (section 5).
- Late episodes per hour for book SILENCE (section 4 has the distribution only).
- chrony state during rec3v: not in the manifests. The recorder's own clock block says SYNCED with offset 0 (section 1).
- Paired per-second funding difference (section 6 uses a difference of medians).

## 10. Status

| Claim | Status |
|---|---|
| Tokyo preset feed **medians** match 22.4 h of production-host data (Binance, Bybit; OKX slightly faster than assumed) | **PROVEN** |
| Tokyo preset feed **tail** matches the data | **NOT PROVEN**, contradicted: the data's p99 is 0.6–20 s, the preset's about 17 ms |
| The Bybit / OKX tail (0.6 s) is the recorder's part rotation, not the venue | **PROVEN** (100% / 99.9% of late book events in the first second of a part); why rotation delays stamps NOT PROVEN |
| The Binance tail (up to 44 s) comes from a few hours (09, 10, 12, 14 UTC) | **PROVEN**; venue or host cause NOT PROVEN |
| Recorded replays of rec3v include these stalls | **PROVEN** (they use the recorded receive times); whether a live bot sees them NOT PROVEN |
| October latency comparable with v1_19 | **NOT COMPARABLE**: older geography, clock UNKNOWN |
| Book spacing: Binance and OKX about 100 ms, Bybit about 20 ms | **PROVEN** |
| `feed_health` silence and delay thresholds are crossed in a day of data | **PROVEN**; frequency in time NOT PROVEN |
| Spread is one tick on all three venues; quotes join the touch queue | **PROVEN** (derived from bps and the price range) |
| Visible depth never limits a 1–2 SOL hedge (walk 0 bps), nor the 15 / 30 bps bands | **PROVEN** (one sample per second) |
| Hedge slippage at the moment of our fill | **NOT PROVEN** (move over latency not measured; own-fill part ASSUMED) |
| Funding interval 8 h and next-funding time on all venues (funding window evaluable) | **PROVEN** (Binance interval derived) |
| Funding charge at 8 h holding is 0 to about 1 bp a day, comparable to `min_net_edge_bps` | **PROVEN** as a difference of medians; holding time ASSUMED |
| Participation cap binds | **NOT MEASURED** |
| OKX contract value 1 | **PROVEN by the 2 Dec record**; raw ctVal not saved |
| Parameters that need our own fills | **ASSUMED**: `ASSUMED_NEEDS_OWN_FILLS.md` |
