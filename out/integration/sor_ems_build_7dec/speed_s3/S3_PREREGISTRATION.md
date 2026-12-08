# S3 pre-registration: arms comparison of the speed controller

Optimal-execution note of 8 Dec, Step S3, amendment h. Written and committed on 8 Dec 2026, BEFORE any S3 run. Nothing below is changed after a result is seen. If something must change, it gets a dated note here and the old text stays.

## Parents and windows

The parent is the Step 8b parent:
- v1_22 (TEST profile), a pair parent: buy on Bybit (rests), hedge on Binance;
- USD 500k, 3600 s, cost band 15 bps;
- 735 SOL strategy size, so every hedge is a parent child's;
- dataset mar2024, two venues.

The windows are the six fixed on 7 Dec for Step 8b, before any 8b result: w1 and w2 on each of 29 Oct, 30 Oct and 3 Dec. On 3 Dec only Bybit and Binance are kept.

**In-sample window.** 29 Oct w1 is the fit window: eta0 and sigma0 are its S1 shadow medians. It is also an evaluation window. Every difference is reported twice: over all windows, and without 29 Oct w1.

## Arms

All arms run the same parent in the same window. Only the child schedule and the tactic differ.

| Arm | Schedule | Child tactic |
|---|---|---|
| sweep | everything at the first decision (adaptive enforce, dt_s at least the duration, so the first decision is the last) | capped IOC |
| chunks | the fixed TWAP sizes (12 slices) | capped IOC at every slice (`child_tactic: ioc`) |
| twap | the fixed TWAP (12 slices), today's parent | post-only at the touch; capped IOC only when behind |
| fixed_kappa | the adaptive formula with sigma and eta held at sigma0 and eta0 (`fixed_inputs: true`) | as twap |
| adaptive | the adaptive formula, re-solved at each slice from measured sigma and eta | as twap |

The baseline for every difference is **twap**.

Adaptive settings (ASSUMED, 8 Dec 2026):
- risk_basis gap (a pair parent, amendment a);
- T0 = 1800 s;
- eta0 and sigma0 = the medians of the S1 shadow run on 29 Oct window w1 (the fit day), recorded with their dates in the settings label;
- delta 1;
- kappa_tau_max 5, change_band 0.1;
- min_notional_usd 5;
- flow_y from the 29 Oct volume fit (record only).

Own trades deplete the book and refill: `own_impact: refill` with `own_refill_tau_s` 3.5 s (ASSUMED; the isolated-run fit, not identified well). No price shift: impact level 0, so review issue F11 is respected.

## Benchmark, primary measure and guards

**Benchmark:** the parent's arrival mid of each leg's venue, read at PARENT_OPENED, the mid of each venue at that event.

**Primary measure: cost per completed unit, fees included, in bps.**
- For each fill of the parent's plans: (fill price − that venue's arrival mid) / arrival mid × 1e4 × side sign (+1 buy, −1 sell), plus its fee in bps of its notional.
- These are summed over the fills weighted by notional, then divided by the completed notional of the parent leg (Bybit).
- Positive = a cost. Fees are counted here and reported apart as well.

**Guards.** A gain on the primary measure with a loss on any guard is NOT a gain:
1. completion % (higher is better): the parent's confirmed fills over its target;
2. p95 cost: the 95th percentile, over the parent's pairs, of the cost per pair. The summarizer gives it as `p95_cost_bps` = the 5th percentile of pair net bps, where **+ = a gain** (so higher is better);
3. time-weighted unhedged quantity (lower is better): the integral of |net base over both venues| dt over the parent's life, divided by its duration.

Signs in the summarizer: `arrival_cost_bps_fees_in`, `arrival_impact_bps`, `fee_bps`: **+ = a cost** (lower is better). `cost_per_unit_bps` (the mean pair net) and `p95_cost_bps`: **+ = a gain** (higher is better).

**Exercised rule.** An adaptive or fixed-kappa arm counts only when the rule actually decided. Over its PARENT_SLICE rows: at least 50% have status ok and are enforced, and at most 50% of the ok rows sit at the kappa_tau_max clamp. Otherwise the arm is reported as NOT EXERCISED (it was TWAP, or the clamp), with the fallback reasons, and no difference is claimed for it. The same holds for any arm whose run shows the switch never acted.

**Reported per arm, apart from impact (amendment i):**
- maker share: maker base over all base on the rest venue;
- fee paid, USD and bps;
- deadline misses: the parent expired with more than one lot unfilled;
- duplicates: fill ids seen twice;
- depth used twice: pairs closed beyond their quantity;
- the residual bound.

**Intervals:** the difference of each arm from twap, per window, with a percentile bootstrap over the windows (10,000 resamples, seed 7). If an interval includes zero, it says so. With 4 to 6 windows the bootstrap interval is close to the smallest and largest difference: it is descriptive only, never a test.

**Baseline run.** twap is rerun on the same committed tree as the other arms. A 7 Dec Step 8b `fixed` run is reused only if its id-free orders hash equals the new twap run's.

## Sensitivity and stress

**Sensitivity:** adaptive with delta 0.5 and 0.8, and with lambda at half and double (eta0 × 0.5 and × 2, the only place eta0 enters). Report the spread.

**Stress** (Tokyo when it is free, else the Mac):
- thin book: the hedge book thinned, `--hedge-thin-book 1:0.5,0:0`;
- venue down: the rule-placed hedge-venue outages of `step2_tokyo/disconnect_windows_rule_8dec.json`;
- volatility spike: window w2 of the day with the largest 30 s volatility in the S2 shadow runs.

Each stress run reports duplicates 0, depth used twice 0, and whether the residual stayed bounded.

**Dated note, 8 Dec 2026, written before any S3 run started (no S3 result exists; S2 shadow runs only).** The venue-down stress above cannot run as written: every window in `step2_tokyo/disconnect_windows_rule_8dec.json` lies outside the parent's hour (29 Oct w1 opens at host second 1793275914, the first 29 Oct window starts at 1793284606; 30 Oct w1 opens at 1793326506, its windows are at 1793318406, 1793320044 and after 1793370705), so it would inject nothing, which that file itself names as an invalid arm. The old text stays; the venue-down stress uses this rule instead, fixed now: from the S3 `twap` run of the same day and window (the no-fault equivalent), four 60 s Binance gateway outages, each starting 1 s before the first Binance order sent at or after the parent's open + 600, 1500, 2400 and 3300 s (`speed_s3/outages_s3.py`, written to `speed_s3/outages_s3_<day>_<window>.json` before the stress runs). The same windows apply to every arm of that day and window. An arm with 0 injected is reported invalid, not as a result. Stress arms: `twap` and `adaptive`, on 29 Oct w1 and 30 Oct w1, for thin book and venue down (8 runs). The volatility-spike stress is the S3 primary runs of the w2 window of the day whose S2 shadow records show the larger 30 s volatility (the records' `sigma`, median over the window): no extra run, reported as its own row.

**Dated note, 8 Dec 2026, about 07:45 UTC, written after 28 of the 36 primary runs had finished.** The summarizer had been run over those 28 runs and their per-run measures (costs included) were printed while checking the mechanics; no difference against twap and no interval was computed. Reading the per-run slice rows then showed that the OMS refused most enforced adaptive children: `PARENT_AHEAD_OF_SCHEDULE` on 166 to 452 slices per run in every adaptive, fixed_kappa, sweep and sensitivity run (75 to 95% of their slices). The OMS ahead check (`IntentObserver._parent_refusal`) compared the parent's fills with the FIXED TWAP schedule, while S1 enforce had replaced that schedule with the adaptive path. So the controller's decisions were recorded as enforced but most were never sent, and the parent ran close to TWAP. The exercised rule above counted records only and could not see this. Those runs are not evidence about the controller; they are kept apart (moved, not deleted) and labelled as such.
- Fix (core, committed with its gates): the observer reads the adaptive path's due (`IntentObserver.adaptive_due`, set by the session at each enforced decision; a fallback clears it, so the fixed schedule's check applies as before). Absent adaptive enforce nothing changes.
- **Rule added now: an enforce arm counts as exercised only if, in addition to the rule above, at most 10% of its slices are refused by an ahead-of-schedule check.** It is reported with its refusal counts by reason.
- Rerun on the fixed committed tree: every enforce arm (adaptive, fixed_kappa, sweep and the four sensitivity arms) in all four windows. twap and chunks do not enforce: they are kept if the gate pair shows twap's orders, fills, signals and routing rows equal on the old and new trees (29 Oct w1); otherwise they are rerun too.
- The stress arms run on the fixed tree.
- Settings, arms, windows, measures, guards and the baseline are unchanged.

## Labels

Every table: EXPLORATORY, simulated fills only, fill model unvalidated. No arm is promoted from replay alone.
