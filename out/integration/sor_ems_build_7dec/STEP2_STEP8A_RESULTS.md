# Steps 2 and 8a on the pinned v1_20 (build instructions of 7 Dec)

Status 7 Dec 2026, 17:20 UTC: QUEUED on Tokyo, waiting for the held-out Step 6 replays. No result yet. All results will be EXPLORATORY: simulated fills, mechanics only.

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

## Added in this order

- New files: this results file. No new source file, class or function.
- Changed: `step2_tokyo/launch.sh` (a run wrapper; WAITFOR and the host-wide cap, fault arms left to Step 8a).
