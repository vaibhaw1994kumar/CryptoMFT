# Steps 2 and 8a on the pinned v1_20 (build instructions of 7 Dec)

Status 9 Dec 2026, 06:00 UTC:
- Step 2: 29 Oct DONE; 30 Oct DONE apart from four arms.
- Step 8a: DONE apart from seven arms.
- On 8 Dec 20:17 to 20:18 UTC, Tokyo's disk guard stopped the open runs (one run's 4.36 GB safety log filled the disk). They are requeued on 9 Dec, see below.

All results are EXPLORATORY: simulated fills, mechanics only.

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

**Step 2, 30 Oct (full day, v1_20, 1 SOL; collector of 9 Dec, `step2_tokyo/tokyo_step2p_collect_9dec.json`).**

| Arm | Decision hash | Orders / fills | Chains | Equity (USDT) | End | Economics gate |
|---|---|---|---|---|---|---|
| off | 9723e953 | 381 / 28 | 14; 7 rejected then retried (detect median 5.8 ms), all closed | -0.1599 | flat | PASS |
| on_1c (purpose) | 9723e953 (= off) | the same | the same | -0.1599 | flat | PASS |
| on_1f (loss stop) | 9723e953 (= off) | the same | the same | -0.1599 | flat | PASS |
| on_1e (hedge clock) | b05d9d18 | the same | the same | -0.1599 | flat | PASS |
| on_1b (route checks) | 7d15bdb2 | the same | the same | -0.1599 | flat | PASS |
| on_3 (full-book cost record) | d635b1fa | the same | the same | -0.1599 | flat | PASS |
| all_on | 913ceaab | the same | the same | -0.1599 | flat | PASS |
| p_off (v1_22 TWAP parent) | 24cc483a | 908 / 1,751 | 875; 11 rejected then retried | -179.20 | flat | PASS |
| p_1a (child caps) | 24cc483a (= p_off) | the same | the same | -179.20 | flat | PASS |
| p_1g_amend (retarget) | e9f11ede | 699 / 1,337 | 668; 11 rejected then retried | -112.60 | flat | PASS |
| off_r2, all_on_r2, thin_book, p_vwap_sessions | stopped by the disk guard (rc=143), requeued 9 Dec | | | | | |

Reading (30 Oct):
- As on 29 Oct, every on arm has the same orders, fills, chains and equity as off. Purpose and the loss stop leave the decision files byte-identical; the other switches add record rows only.
- The parent arms: child caps (1a) change nothing on 30 Oct (same hash as p_off). The amend retarget (1g) costs 66.6 USDT less than p_off (−112.60 against −179.20), as on 29 Oct (−166.61 against −220.47).
  - Over the two days, retarget is the only Step 1 switch that moves the parent's cost.
- The run-twice check for 30 Oct (off_r2, all_on_r2) is in the requeue.

**Step 8a (180-minute parent arms, v1_22; collector of 9 Dec, `step8_tokyo/tokyo_step8p_collect_9dec.json`).**

| Arm | Decision hash | Orders / fills | Chains | Faults | Equity (USDT) | End | Economics gate |
|---|---|---|---|---|---|---|---|
| 29 stressed fixed | 20b09f2d | 334 / 318 | 159; 3 rejected then unwound | detect median 19.6 ms | -186.19 | 0.0058 SOL carried | PASS |
| 29 stressed enforce, enforce_r2 | 20b09f2d (= fixed; r2 = first) | the same | the same | the same | -186.19 | the same | PASS |
| 29 thin_book fixed | | 590 / 559 | 277; 10 faulted, 1 escalated, breaker trip | detect median 3.6 ms | -189.70 | 0.0099 SOL carried | PASS |
| 29 thin_book enforce, enforce_r2 | 10101624 (r2 = first) | 590 / 559 | the same | the same | -189.70 | the same | PASS |
| 30 thin_book fixed | | 933 / 1,762 | 876; 30 faulted, 1 escalated, breaker trip | detect median 6.3 ms | -346.73 | flat | PASS |
| 30 thin_book enforce, enforce_r2 | a42fd717 (r2 = first) | 1,339 / 1,607 | 890; **375 faulted (355 rejected, 20 partial)**, 1 escalated | detect median 6.5 ms | **-280.89** | 0.0026 SOL carried | PASS |
| 30 stressed fixed | stopped (rc=143) | 356 / 596 at the stop | | | -51.17 at the stop | 0.01 SOL residual | none |
| 30 stressed enforce, enforce_r2 | **crashed (rc=1), KeyError 'reasons'**; fixed in core e27b510, rerun on the fixed tree 9 Dec | | | | | | |
| 29 / 30 s2_stressed, 3v rotation fixed / enforce / enforce_r2 | stopped by the disk guard, requeued 9 Dec | | | | | | |

Reading (Step 8a):
- Run twice is identical in every pair that finished.
- Enforce changes nothing on 29 Oct in either stress: the same orders, fills and equity as fixed, and in stressed the same decision hash.
- On 30 Oct with a thin book, enforce tightens the cap. Many more hedge IOCs are refused at the tighter cap: 355 rejects against 30. The retries still close the chains, and the parent ends 65.8 USDT cheaper (−280.89 against −346.73) with 0.0026 SOL carried. That is one window; no claim beyond it.
- **30 Oct stressed fixed** is the run whose safety log reached 4.36 GB:
  - It logged UNWIND_VENUE_SKIPPED / AVAILABLE and RESIDUAL_DETECTED on a 0.01 SOL residual, at every evaluation.
  - That residual is the one-lot dust of the 7 Dec 8b finding (`oms.unwind_leave_closable` is OFF).
  - It is NOT rerun: a rerun would fill the disk again. Its log is gzipped in place (sha checked), and `out_30_stressed_fixed.NOT_RERUN.txt` says why.
- **30 Oct stressed enforce** found a bug: the plan record crashed when the risk checks refused the fixed hedge venue. Fixed (core e27b510), gated, and rerun. See `GAPS_8DEC_RESULTS.md`, "Tokyo finding of 9 Dec".

Fast-move threshold on 29 Oct, measured again from the recording (Binance, bps of mid over 1 s): p50 0.0, p90 2.05, p99 6.16, p99.9 13.2, max 24.2.

**Requeue of 9 Dec (05:35 UTC, `tokyo_requeue_9dec.sh`, folder `~/cmft_step8fix_20261209T053424`).** The killed outputs were moved into `killed_disk_8dec/` and the crashed pair into `crashed_keyerror_8dec/`; nothing was deleted. Queued behind the cap of 8, on the same frozen trees as their first runs:
- first the 18 remaining 3 Dec S3 arms;
- then 30 Oct stressed enforce / enforce_r2 on the fixed tree (outer 84d82d7 / core e27b510);
- Step 8a s2_stressed 29 and 30, and the three 3v rotation arms;
- Step 2's four 30 Oct arms;
- Step 4 r1 at 100 SOL.

Full-day arms take 5 to 12 hours on Tokyo, so the queue runs well into 10 Dec UTC.

## Requeue results (collected 10 Dec; collector on Tokyo, aggregates only)
- Files:
  - `step2_tokyo/tokyo_step2p_collect_10dec.json`;
  - `step8_tokyo/tokyo_step8p_collect_10dec.json`;
  - `step8_tokyo/tokyo_step8fix_collect_10dec.json` (30 Oct stressed enforce on the fixed tree, outer 84d82d7 / core e27b510);
  - `step4_3v/tokyo_step4s_collect_10dec.json`.
- Every requeued run exited 0, and every economics gate PASSes.
- The "order_id" strings in the files are cost-chain column names, not ids.

| Run | Decision hash | Orders / fills | Chains (rejected, to unwind, failed) | Equity (USDT, EXPLORATORY) | End | Breaker trips |
|---|---|---|---|---|---|---|
| Step 2: 30 off_r2 | 9723e953 (= off) | 381 / 28 | 14 (7, 0, 0) | −0.1599 | flat | 0 |
| Step 2: 30 all_on_r2 | 913ceaab (= all_on) | 381 / 28 | 14 (7, 0, 0) | −0.1599 | flat | 0 |
| Step 2: 30 thin_book | 8656358f | 42 / 12 | 5 (4, 1, 0) | −0.0361 | flat | 1 |
| Step 2: 30 p_vwap_sessions | 157e5db1 | **0 / 0** | none | 0 | flat | 0 |
| Step 8a: 29 s2_stressed fixed | 9e65d50b | 226 / 70 | 37 (10, 7, 0) | −0.0798 | flat | 0 |
| Step 8a: 30 s2_stressed fixed | 1429a712 | 52 / 17 | 9 (5, 2, 0) | −0.0776 | flat | 1 |
| Step 8a: 3v rotation fixed | 8fbe0f6b | 346 / 68 | 34 (2, 0, 0) | +0.0514 | flat | 1 |
| Step 8a: 3v rotation enforce, enforce_r2 | 5e3ca3f4 (r2 = first) | 337 / 76 | 39 (15, 6, 0) | +0.0246 | flat | 1 |
| Step 8a: 30 stressed enforce, enforce_r2 (fixed tree) | 6cf57d72 (r2 = first) | 334 / 355 | 247 (202, 158, **10 failed**) | −51.64 | **0.01 SOL open residual, 15 limit breaches** | 1 |
| Step 4: r1 at 100 SOL (3 Dec three-venue day) | 16c4f54f (= the 20 SOL arms) | **0 / 0** | none | 0 | flat | 0 |

Reading:
- **Run twice is now identical everywhere it was asked**, on 30 Oct (off, all_on), in the three-venue rotation and in 30 Oct stressed enforce. With 29 Oct, the Step 2 run-twice check is complete for both days.
- **The plan-record crash is fixed:** 30 Oct stressed enforce completes on the fixed tree, the crash of 8 Dec does not recur, and no chain id opens twice.
- **The one-lot residual is still open in that run:**
  - It ends with 0.01 SOL open, 15 residual-limit breaches and 10 FAILED chains.
  - This is the 8b one-lot unwind case. The fix (`oms.unwind_leave_closable`) is on in v1_20 only; this arm runs v1_22 TEST, where it is off.
  - Not rerun with the switch on.
- **Three-venue rotation:** enforce has more rejects (15 against 2) and 6 unwinds, and ends flat. Equity is +0.025 against fixed's +0.051 USDT, at 1 SOL, one day.
- **Two arms sent nothing at all: Step 4 at 20 and 100 SOL, and p_vwap_sessions.** Their signal, route and decision files are empty. First read (before the trace): nothing refused, cause not traced. Traced 10 Dec:
  - **p_vwap_sessions (traced 10 Dec): the parent was DECLINED at open by the look-ahead guard.** The ledger row: `PARENT_DECLINED` "VWAP profile look-ahead: it holds prints of UTC day 20756, the parent opens on day 20756" (20756 = 30 Oct). The 29 Oct recording used as `profile_sessions` runs past 00:00 UTC into 30 Oct, so the profile holds prints of the parent's own day; the guard (`session.py` `_sor_step_one`, `prof["day_last"] >= today`) is right. A run-setup defect, not a code defect: the profile needs sessions that end before the run's UTC day. Confirmed by a 60-minute Mac replay of the same command (10 Dec). Not rerun.
  - **Step 4 at 20 and 100 SOL (traced 10 Dec): the margin-warning stop latched at the first event and never cleared.** The ledger row: `LIMIT_STATE` margin_warning ACTIVE, venues `BYBIT:free_margin`. v1_21 gives each venue 1,000 USDT of capital; the wrapper raised `--size` and `arb.max_venue_imbalance_base` but not the capital, so free margin is below `free_margin_multiple` (10) times the size's need from the start. The 1 SOL run (7 Dec, 36 fills) has the same 157,195 TIME_INTEGRITY_BLOCK rows and the same feed-health counters, so those are not the cause. Confirmed by a 10-minute Tokyo replay at 20 SOL with a ledger dump (10 Dec). The guard is right; a run-setup defect. A rerun needs the capital scaled with the size (as Step 2 does). Not rerun.
  - **Shared reporting gap:** in both runs the stop that blocked the whole day is visible only in the in-memory session ledger. The replay writes no ledger file for the main process, and `session_limits_and_stops.json` carries only a `LIMIT_STATE` count, so the collector saw nothing. Open (code, not built).
- **Not rerun:** 30 Oct stressed fixed (it would fill the disk again).

## Added in this order

- New files: this results file. No new source file, class or function.
- 8 Dec: the collector summaries copied from the VM (above).
- 9 Dec: `step2_tokyo/tokyo_step2p_collect_9dec.json`, `step8_tokyo/tokyo_step8p_collect_9dec.json`, `step4_3v/tokyo_step4s_collect_9dec.json` (collector on the VM, aggregates only); the run wrapper `tokyo_requeue_9dec.sh`.
- Changed: `step2_tokyo/launch.sh` (a run wrapper; WAITFOR and the host-wide cap, fault arms left to Step 8a).
