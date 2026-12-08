# Steps 2 and 8a on the pinned v1_20 (build instructions of 7 Dec)

Status 8 Dec 2026, 07:25 UTC: 29 Oct Step 2 DONE; 30 Oct Step 2 and most of Step 8a RUNNING on Tokyo (results so far below). All results EXPLORATORY: simulated fills, mechanics only.

## Order

Owner, 7 Dec 2026, answering "Queue Step 2 and 8a again on the pinned v1_20 once the held-out days finish?": **"Yes, after held-out"**.

The first Step 2 queue (`cmft_step2_20261207T052812`, outer 5b498a5) and Step 8a queue (`cmft_step8_20261207T062015`, outer d30e3a3) ran v1_20 before the pin (no Bybit Supreme fee, no `maker.fill_lot_floor`). They were stopped at 09:57 UTC (owner: "Yes, stop them"; see `STEP6_RESULTS.md` 6.3) and are kept with `SUPERSEDED.txt`. Their outputs are not results for the pinned profile.

## Reuse note

- EXISTS: `step2_tokyo/run_step2.sh` and `launch.sh` (the Step 2 arms), `step8_tokyo/run_step8a.sh` and `launch8a.sh` (the Step 8a arms, already able to wait for other runs and to share a host-wide cap), and `step2_tokyo/collect.py` (aggregates). Found by listing `out/integration/sor_ems_build_7dec/`.
- CHANGE: `step2_tokyo/launch.sh` only (outer 4266138):
  - it takes a WAITFOR list and starts a replay only while fewer than N run on the whole host, the same way `launch8a.sh` does;
  - its list no longer has `faults_stressed` (it needs the day's own fast-move threshold, so it runs as Step 8a's `s2_stressed` arm) or `faults_realistic` (the session path refuses it because it is the base run, the `off` arm).
  - `run_step2.sh`, `run_step8a.sh` and `launch8a.sh` are unchanged.
- NEW: none.

## What is queued

The frozen package is built from the pushed heads, outer 4266138 and core f5c69f7. Its v1_20 is sha256 ce1f11d9…, the pinned file. Two new Tokyo folders, both checked against `manifest.sha256`:

| Folder | Queue | Waits for | Host cap |
|---|---|---|---|
| `~/cmft_step2p_20261207T171734` | Step 2: days 29 and 30 × off, all_on, on_1c, on_1e, on_1f, on_1b, on_3, p_off, p_1a, p_1g_amend, off_r2, all_on_r2, thin_book; then 30 p_vwap_sessions (27 full-day replays; p_vwap_shares skipped, no shares file) | `cmft_step6p_20261207T094606/all.done` | 8 replays on the host |
| `~/cmft_step8p_20261207T171734` | Step 8a: fast-move thresholds of 29 and 30 Oct measured again from the recordings; 12 parent arms of 180 minutes (29/30 × thin_book/stressed × fixed/enforce/enforce_r2); s2_stressed on both days (v1_20, full day); 3v rotation × fixed/enforce/enforce_r2 (v1_21) | the same file | 8 replays on the host |

- **Dry run before the launch, 17:19 UTC:** 2 minutes of data each, from the new folders' code, outputs `dry_*` beside the queues. All four ended with rc 0, RECONCILED, 0 gate failures:
  - Step 2 `29 p_1g_amend` (v1_22 parent);
  - Step 2 `30 all_on` (v1_20);
  - Step 8a `29 thin_book enforce` (v1_22);
  - Step 8a `3v rotation enforce` (v1_21).
- **Disk:** 11 GB free. One replay writes 15 to 60 MB, so the 44 replays need about 2 to 3 GB. Each run stops itself below 4 GB free or 3 GB of free memory.
- **Two queues share one cap.** Both check the host count every 15 s, so for a moment the host may run 9 replays. The memory guard covers that case.
- **Estimate** (7 Dec, from the earlier timings on this host): the queues start when the two three-venue held-out replays end, about 19:00 to 21:00 UTC on 7 Dec. With 8 at a time, everything ends around 8 to 9 Dec UTC.

## How to read the results

- Run `python collect.py <folder>` on the VM, in each folder. It prints aggregates only.
- The `_r2` arms must give the same decision hashes as their first runs.
- Write the results into this file.

## Results so far (8 Dec, 07:25 UTC; collector run on the VM, aggregates only)

Summaries: `step2_tokyo/tokyo_step2p_collect_8dec.json`, `step8_tokyo/tokyo_step8p_collect_8dec.json`, `step8_tokyo/fast_move_29.json`. Code: the frozen package, outer 4266138 and core f5c69f7 (7 Dec; v1_20 as pinned). EXPLORATORY: simulated fills, mechanics only.

**Step 2, 29 Oct (full day, v1_20, 1 SOL): every arm finished.**

| Arm | Decision hash | Orders / fills | Chains | Equity at book mids (USDT) | End | Economics gate |
|---|---|---|---|---|---|---|
| off | 24a3e60b | 276 / 88 | 44, 2 rejected then retried, all closed | 0.0420 | flat | PASS |
| off_r2 | **24a3e60b (= off)** | 276 / 88 | the same | 0.0420 | flat | PASS |
| on_1c (purpose) | 24a3e60b (= off) | the same | the same | 0.0420 | flat | PASS |
| on_1f (loss stop, ASSUMED -50) | 24a3e60b (= off: the stop never came near) | the same | the same | 0.0420 | flat | PASS |
| on_1e (hedge clock from venue time) | 74686658 | the same | the same | 0.0420 | flat | PASS |
| on_1b (route checks) | bb092868 | the same | the same | 0.0420 | flat | PASS |
| on_3 (full-book cost record) | 796d5c7b | the same | the same | 0.0420 | flat | PASS |
| all_on | 05ddcf86 | the same | the same | 0.0420 | flat | PASS |
| all_on_r2 | **05ddcf86 (= all_on)** | the same | the same | 0.0420 | flat | PASS |
| thin_book | 73b0412b | 124 / 21 | 9; 4 faulted (3 partial, 1 rejected), 1 escalated to an unwind, breaker trip | -0.0041 | flat | PASS |
| p_off (v1_22 TWAP parent, USD 500k) | bd6f2365 | 576 / 554 | 277, all closed | -220.47 | 0.0099 SOL carried (below one Binance lot) | PASS |
| p_1a (child caps) | 157d354b | 305 / 574 | 287, all closed | -187.22 | the same carry | PASS |
| p_1g_amend (retarget) | 38f4d96b | 452 / 870 | 435, all closed | -166.61 | 0.0047 SOL carried | PASS |

Reading:
- Run twice gives the same hash (off, all_on). Every on arm has the same orders, fills, chains and equity as off. The hashes that differ do so where the switch adds record rows (route checks, hedge clock, full-book cost). Purpose and the loss stop leave the decision files byte-identical.
- "Identity when off equals the v1_20 baseline hash": off = off_r2 on the pinned profile. No earlier full-day hash of the pinned v1_20 exists to compare with; this run is that baseline.
- Fault-drill timing (collector, batch 6): the two rejects of the base day are detected in 3 to 5 ms and safe at the retry. thin_book: 4 faulted chains, detect median 3.7 ms, new risk stopped 0.49 s after the escalation (breaker).
- The parent arms' equity is the cost of buying USD 500k through a TWAP parent in that hour, with simulated fills. It is not a strategy P&L.

**Step 2, 30 Oct: RUNNING.** Seven arms are running (off, all_on, on_1b, on_1c, on_1e, on_1f, on_3). Still queued: p_off, p_1a, p_1g_amend, off_r2, all_on_r2, thin_book and p_vwap_sessions. Each takes several hours at load 9.

**Step 8a (180-minute parent arms, v1_22, fixed mode).**

| Arm | Orders / fills | Chains | Faults | Equity (USDT) | End | Economics gate |
|---|---|---|---|---|---|---|
| 29 stressed | 334 / 318 | 159; 3 rejected then unwound | detect median 19.6 ms | -186.19 | 0.0058 SOL carried | PASS |
| 29 thin_book | 590 / 559 | 277; 10 faulted, 1 escalated, breaker trip, flatten dust | detect median 3.6 ms; new risk stopped 0.26 s | -189.70 | 0.0099 SOL carried | PASS |
| 30 thin_book | 933 / 1,762 | 876; 30 faulted, 1 escalated, breaker trip | detect median 6.3 ms; new risk stopped 0.27 s | -346.73 | flat | PASS |
| 30 stressed | RUNNING | | | | | |

Fast-move threshold on 29 Oct, measured again from the recording (Binance, bps of mid over 1 s): p50 0.0, p90 2.05, p99 6.16, p99.9 13.2, max 24.2.

Still queued for Step 8a: the enforce and enforce_r2 arms (8), s2_stressed on both days, and the three-venue rotation (3 arms). With the 3 Dec speed runs and Step 4 at larger sizes sharing the 8-replay cap, the queue ends late on 8 Dec or on 9 Dec UTC.

## Added in this order

- New files: this results file. No new source file, class or function.
- 8 Dec: the collector summaries copied from the VM (above).
- Changed: `step2_tokyo/launch.sh` (a run wrapper; WAITFOR and the host-wide cap, fault arms left to Step 8a).
