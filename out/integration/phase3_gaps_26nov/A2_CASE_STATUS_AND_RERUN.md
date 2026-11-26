# A2 labelled CASE on the VM: status, the cause found today, and the proposed rerun (26 Nov)

## The CASE has already run (23 Nov); it was not left unrun
- `out/integration/a2_parity/vm_case_edge_m2/A2_PARITY_VM_FINDINGS.md`.
- Settings: v1_18 with `arb.min_net_edge_bps=-2.0`, case `a2_parity_vm_edge_m2`.
- Run: a 1-hour paper session on the live public feeds, then the replay of its own recording.
- Verdict: **DIFFERENT**.

| | Paper | Replay |
|---|---|---|
| Signals | 38 | 25 |
| Fills | 16 | 10 |

- The first difference was a cancel racing a trade print.
- Its root was open. The note guessed "one shared latency random stream shifted by live-only events".

## Cause found today (from files only: the local copies plus six replay files copied read-only from the VM; nothing was run)
- **It is not a shifted random stream. Checked draw by draw.** For the first 14 quote withdrawals, the cancel's effect delay (terminal minus request) is **identical to the nanosecond** in paper and the replay. Examples: 6.340159, 8.460645, 8.091516 and 5.859660 ms.
- **The cancel requests are what differ.** Paper's withdraw decisions are 2.1 to 3.7 ms later than the replay's.
- **The first difference, corrected.** The 23 Nov note said both runs withdrew at .392616; that time came from the paper ledger only.
  - The replay withdrew at .389466, 3.15 ms earlier.
  - With the same 5.86 ms delay, the replay's cancel took effect at .395326, before the print at .397001. Paper's took effect at .398476, after it, so 0.3 filled.
- **It is the host's processing time.**
  - Paper stamps every action with the host clock (`session.clock_ns`), so a decision lands after the frame's processing.
  - The replay stamps it with the recorded receive time and adds `timing.processing_ms`, which is empty (0) in v1_18.
- **Measured on this run:**
  - 16 of the 23 matched signals are 1.36 to 3.43 ms later in paper than in the replay, median **1.95 ms**.
  - The other 7 differ by 5 to 28 ms either way and are not traced.
  - The first five cancels land 2.1 to 3.1 ms later in paper, every one of them.
  - The first order's submit is 1.87 ms later.
- **That is the 23 Nov first difference.** The paper cancel lands later, so the trade print 4.4 ms after the request fills paper's quote but not the replay's.
- **What a run still has to show:** that the fix moves the replay the predicted way.
  - With 1.95 ms added, the replay's cancel would take effect at about .397276, after the print, so the fill appears.
  - The replay rerun below tests this.

## Proposed VM run: replay only, ~6 minutes (needs the owner's typed yes)
**This replaces a fresh CASE paper session.** A fresh 1-hour paper session plus its replay (about 65 minutes, the same CASE as 23 Nov) would show the same cause again without testing a fix. That alternative needs its own yes. It needs no sync either; if the owner wants it on the current heads, the sync would be the tracked files of outer 52c66bd / core cfee35f.
- **Purpose:** test whether adding the measured host processing time to the replay removes the 23 Nov first difference.
- **Where:** `~/cmft2` on the Tokyo VM, with the code already there (outer 2f62ca0, core 20746bf).
  - **Nothing is synced.** The later commits (OKX clock probe, 9B) are switched off and identity-gated.
  - No key, no order, no venue contact. Each run replays the existing 23 Nov recording (`vm_case_edge_m2/live/a2`).
- **R0, recheck (~2–3 min):** the same overrides as 23 Nov, case `a2_parity_vm_edge_m2_r0`.
  - Expected: the replay rows match 23 Nov's.
  - The 23 Nov run used outer 997168a / core 5499f30, so R0 checks that the code since then moved nothing.
- **R1, processing time (~2–3 min):** R0 plus `timing.processing_ms.strategy=1.95`, case `a2_parity_vm_edge_m2_proc195`.
  - The 1.95 ms is this session's own paper-minus-replay median, a diagnostic value. It is not for a profile.
  - Expected: the first difference (the 0.3 fill at 1795461459.397) appears in the replay too.
  - Not expected to be EQUAL. The lag varies from 1.4 to 3.4 ms, 7 signals sit outside that, and paper had 19 live-only stale-book windows.
- **The wrapper:** `vm_a2_replay_rerun.sh` in this folder. It is copied to the VM and run with nohup there.
  - It writes to `~/cmft2/out/integration/a2_parity/vm_case_edge_m2_r0/` and `.../vm_case_edge_m2_proc195/`.
  - Only the parity reports are copied back.

## What would close A2 (owner decision after R1)
- **(a) The replay adds a fixed processing time measured on the production host.** This becomes a new profile value: honest, and slightly more conservative. Expected: DIFFERENT, with each difference explained by the residual lag spread.
- **(b) An exact parity mode.** Paper writes each decision's host time into its recording, and the replay uses it. This is code work, and it is the only way to EQUAL.
- **(c) Paper uses the receive time.** Not recommended: it makes paper less real.
- **A fresh 1-hour paper and replay pair would need a replay-only override.** `parity --set` applies to both runs, and paper's router would add the processing time on top of the real one. Not built.

## Results of the rerun (26 Nov, run on the owner's typed yes "Yes, run it")
- **What ran:** on the Tokyo VM, `~/cmft2` at outer 2f62ca0 / core 20746bf. Started 07:59:54 UTC; R0 finished 08:03:56, R1 08:07:54. Both overrides loaded on the VM's own code before either run.
  - Nothing was synced. No key, no order, no venue contact.
  - Copied back: both `parity_report.json`, both `.stdout` and the wrapper log.
  - Also R1's `replay/` folder (612 KB, simulated output only, no account data), for tracing. This goes beyond the plan, which said only the parity reports.
  - The VM keeps the outputs in `~/cmft2/out/integration/a2_parity/vm_case_edge_m2_{r0,proc195}/`, plus the wrapper and its log.
- **R0: the same as 23 Nov.** `parity_report.json` is identical to the 23 Nov report in every key except `case_label`. The code changes from outer 997168a / core 5499f30 to outer 2f62ca0 / core 20746bf moved nothing in this replay.
- **R1: the prediction holds.** The 0.3 fill at 1795461459.397 now appears in the replay, at the same nanosecond as in paper, and the first difference moves well down the hour:

| File (paper rows) | 23 Nov / R0: replay rows, first difference | R1: replay rows, first difference |
|---|---|---|
| orders (46) | 30, row 5 | 27, row 26 |
| fills (16) | 10, row 2 | 10, row 7 |
| signals (38) | 25, row 14 | 22, row 21 |
| decision events (37) | 24, row 5 | 21, row 20 |

  - Signals 0–20 match paper on venue, side and prices, at the same signal times as R0.
  - The R0 replay had 3 signals paper did not (t+210, t+245 and t+257 s, after the missed fill). R1 has none: every R1 replay signal is a paper signal.
  - Verdict still **DIFFERENT**, as expected.
- **New first difference (R1 fill row 6/7, t+1247 s):** the replay's Bybit maker SELL fill at 72.55 lands 235 ms after paper's. Its Binance hedge then fills at 72.56 against paper's 72.53. Quantities match.
  - This is signal 16 (paper −5.0 ms from the replay), right before signals 17 and 18 (28 and 17 ms). Those are 3 of the 7 lag outliers that were not traced.
  - It sits next to a Binance book DEGRADED window (paper t+1247.5–1255.2 s) and a live-only paper feed-control window at t+1252 s.
  - Not traced further.
- **Found by the rerun: the processing time over-corrects the hedge.**
  - In paper, the hedge after a simulated maker fill is sent exactly at the hedge latency draw: fill to hedge fill 35.000 ms.
  - In R1 it is 36.950 ms; for every hedge the gap is exactly 1.95 ms.
  - So paper adds no host processing to a reaction to a simulated fill, while `processing_ms.strategy` adds it to every replay decision.
  - No row changed because of this here, but a parity fix must apply the processing time only to decisions driven by market data.
  - On live, a real fill report does cost host processing, so paper under-states it there.
- **R1 has 3 fewer signals than R0 (22 against 25).** Those 3 are exactly the R0 replay-only signals, which disappear once the fill is caught.
- **Remaining gap, not traced, and the same in R0 and 23 Nov:** paper has 16 signals the R1 replay lacks, all late in the hour.
  - They are rows 21–31 (t+2748 to t+3122 s), rows 34–37, and one of rows 32 and 33. Paper has two signals 14 ms apart at t+3494.8 s; the replay has one, matching both.
  - The R0 replay lacks the same rows. So this is a separate gap that the processing time neither causes nor touches.
  - The replay's only hold in t+2700–3490 s is a feed DEGRADED window, t+2975.4 to t+2983.8 s, which paper also has. No paper signal falls inside it: the nearest are t+2939.2 and t+2993.1.
  - The replay has no stop or breaker event in that span, and no route decision between t+2682 and t+3494.8. So its edge stayed below −2.0 there.
  - Paper's first one (t+2748.25) is a close-pair quote that filled and hedged.
  - Paper's signal edges in this cluster are −1.88 to −1.97 bps, within 0.12 bps of the −2.0 threshold. So small book or quote-state differences flip them.
  - Tracing it needs the replay's book and quote state at t+2748.25. That means another run with extra output; not done.
- **Strategy counters, paper minus replay:** `rejects.maker_limit` −857 in R0, −1779 in R1; `rejects.no_edge` +819 in R0, +1736 in R1. Evaluations are unchanged (−82).

## What this means for closing A2
- Confirmed by a run: the 23 Nov first difference came from paper's host processing time, not from the random draws.
- Option (a), a fixed processing time, moves the first row-level difference far down the hour, from order row 5 to row 26.
  - **It is not a clean improvement.** Both strategy-counter gaps roughly doubled: `maker_limit` from −857 to −1779, and `no_edge` from +819 to +1736. This is not explained.
- It still leaves:
  - the per-signal spread of the lag (1.4–3.4 ms, and 7 outliers of 5–28 ms);
  - the hedge over-correction above;
  - the late-hour cluster.
- Option (b), an exact parity mode, is still the only way to EQUAL. It would record paper's decision times, separately for market-data decisions and simulated-fill reactions.

## Not run
- No fresh paper session.
- No other thresholds or processing values.
- No trace run of the late-hour cluster or of the 235 ms maker-fill difference.
