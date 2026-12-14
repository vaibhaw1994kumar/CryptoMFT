# The basic speed controller against TWAP on five recorded days: pre-registration (12 Dec 2026)

Written and committed before any run of this test. Owner, 12 Dec: "Yes, after N6". Nothing below changes after a result is seen; a change gets a dated note and the old text stays. EXPLORATORY: simulated fills, fill model unvalidated, v1_22 TEST profile.

## Question
Does the basic adaptive controller (Step S1, `sor.parent.algo.adaptive: enforce`, delta 1) buy a parent more cheaply than the fixed TWAP schedule, on more days than the three tested so far?

## Arms: two, unchanged settings
- `twap`: the fixed schedule, 12 slices. The baseline.
- `adaptive`: `run_speed.sh` arm `adaptive` as committed at outer 3ec988b: gap risk, T0 1800 s, eta0 0.0009567 and sigma0 0.0041384 (medians of 29 Oct w1), delta 1.

Nothing is tuned for this test. The liquidity-timing arms (`uz_lt`, `mr_lt`) are not in it: they are Block G's G2.

## Parent
As S3 and G2: buy USD 500,000 of SOLUSDT on Bybit (rests), hedge on Binance, 3,600 s, 12 slices, cost band 15 bps, 735 SOL strategy size, own takes refill in 3.5 s (ASSUMED). Margin tiers as N5: Bybit public table read 9 Dec, Binance ASSUMED. Fees: Bybit Supreme 0.00 / 3.00 bps, Binance VIP 9.

## Days and order times
| Day label | Recording | Role |
|---|---|---|
| 29 | 29 Oct 2026, 09:57 to 24:00 UTC (catalogued REJECTED, waiver: mechanics and validation) | fit day of eta0 and sigma0 |
| 30 | 30 Oct 2026 | not used by the settings; S3 and N5 results on it already seen |
| 03 | Tokyo, 2 Dec 19:32 to 3 Dec 17:56 UTC | not used by the settings; S3 results on two windows already seen |
| 04 | Singapore, 3 Dec 18:01 to 4 Dec 18:01 UTC | no speed test has used it |
| 07 | Singapore, 7 Dec 07:34 to 8 Dec 07:34 UTC | no speed test has used it |

Each day has the same eight parents, each in its own replay. The lookback starts 7,200, 10,800, 18,000, 21,600, 28,800, 36,000, 39,600 and 43,200 s after the recording's first print; the parent opens 900 s later. These are the two S3 windows and the six starts fixed on 10 Dec for N2's extension E. The parents' hours do not overlap within a day. Total: 40 pairs of runs. 34 of the 40 windows have never been run with a speed controller.

Coverage limit: only the first 13.3 hours of each recording are used, because a replay always starts at the recording's beginning and 29 Oct is 14 hours long.

## Code
One frozen copy on every host: core 085b6c6, outer = the commit that adds this file (the `run_speed.sh` settings are those of 3ec988b). The G2 cells `twap` and `adaptive` of 29 w1, 29 w2 and 30 w1 (same core, arms and settings) stand for those three windows and are not run again.

## Exclusions, decided without looking at any cost
- A window is dropped in BOTH arms if, between the parent's open and its deadline, the Bybit or the Binance book of the recording has a gap over 5 s or the stream reconnects. The lists come from the N6 walks.
- A pair is dropped if either run fails (rc not 0). It is counted and named; a failed run may be repeated once on the same code.
- An `adaptive` run counts only if it was exercised (the S3 rule: at least 50% of its slices decided and enforced, at most 50% at the clamp, at most 10% refused as ahead of schedule). Otherwise the window is reported as NOT EXERCISED and dropped.

## Measures
All in bps of target quantity times arrival mid, adaptive minus TWAP, so minus = the controller is cheaper.
- **Primary: implementation shortfall per parent, both legs, fees included, unfilled quantity marked at the end mid, WITHOUT funding** (`is_ex_funding_bps`). Funding is left out for every day because the settled rates for the two Singapore days are not complete on disk.
- Beside it: cost per completed unit, completion, p95 cost per increment, deadline misses, time-weighted unhedged quantity. The shortfall with funding is given for 29, 30 and 03.
- The unit is the DAY: the mean of its windows' differences, then a 95% t-interval over the days. The windows are listed too; they are not independent evidence.

Three sets, always shown together:
- A: all five days.
- B: four days, without 29 Oct (the fit day).
- C: the two Singapore days (no speed test has used them).

## Verdict, read on set B
- **CHEAPER**: the mean is at or below minus M, the upper end of the interval is below zero, and completion, deadline misses and p95 are inside the owner's tolerances. M and the tolerances: **owner, not set**.
- **DEARER**: the lower end of the interval is above zero.
- **NOT DECIDABLE**: anything else.

**No cost is read before the owner has set M.** Only return codes, exclusions and the exercised rule are checked until then.

## What this test cannot do
- It cannot adopt the controller. Block G's holdout rule needs a final holdout day that nothing has used, and there is none yet. CHEAPER means "worth recording more days"; it does not mean "switch it on".
- From the three days already seen, the day-to-day spread of the difference is about 2.1 bps in shortfall and 0.8 bps per completed unit. With four days the interval is then about plus or minus 3.3 bps and 1.2 bps. A smaller true difference will come out as NOT DECIDABLE. More windows per day may narrow this.
- One recording host per day, one market regime per day, one size, buys only.

## Dated notes
**12 Dec 2026, before any run of this test started and before any N6 number was reported.** The owner set the margin: "1 bps per order counts as a win". So **M = 1.0 bps** of implementation shortfall per parent (the primary measure). On a USD 500,000 parent that is USD 50.
- The tolerances for completion, deadline misses and p95 are still not set. Until they are, the verdict CHEAPER cannot be given: a run that meets M with the interval below zero is reported as "meets the margin, risk limits not set", with those three figures beside it.
- With M set, the costs may be read once all cells have finished and the exclusions are fixed. No partial reading.

**12 Dec 2026, second note, still before any run and before any N6 number.** The owner on the risk limits: "go with your recommendation for the risk limits". The limits below are the session's recommendation, set on that instruction. All are read on set B, controller against TWAP, and the day is the unit (day means, then their mean).

| Limit | CHEAPER needs | Why this value |
|---|---|---|
| Completion | Mean completion at most 2 percentage points below TWAP's | USD 10,000 of a 500,000 order |
| Deadline misses (the parent expires with more than one lot unfilled) | No more misses than TWAP, counted over the same windows | Finishing on time is the parent's job; a saving must not come from missing it |
| p95 cost per increment | At most 1.0 bps above TWAP's | The same size as the margin: an average saving must not be bought with a larger loss in the tail |

- They are relative to TWAP, not absolute, because the cost band alone can stop both arms from finishing (30 Oct w1: TWAP bought 16%).
- They come from the margin and the order size, not from a fit to earlier runs. They are for this test; they are not a limit for live trading.
- p99 is reported and has no limit: one parent has too few increments to estimate it.
- This replaces "owner, not set" for the tolerances in the Verdict section and in the first note. CHEAPER can now be given, and still cannot adopt the controller.

**12 Dec 2026, third note, still before any run and before any N6 number.** The owner listed the seven open acceptance numbers and wrote: "I think u need to run some experiments on the data to get an answer". So the runs are read in two stages:
1. **TWAP cells alone, first**, once every cell has finished and the exclusions are fixed: completion, deadline misses, p50 / p95 / p99 cost (pooled over all increments of all windows) and cost per parent. They say nothing about the controller. They turn the relative limits above into absolute figures, which are committed before stage 2.
2. **Controller against TWAP**, as written above. The arms, windows, margin and verdict rule do not change.

Added before any run, for the report only (none of it changes the verdict):
- **Stressed windows**, labelled from the recorded market alone, before stage 1: a window is stressed if it is in the top quarter of the 40 by 30-second volatility of the Bybit mid, or by volatility of the cross-venue gap, or in the bottom quarter by depth within 10 bps on the Binance book. The difference from TWAP is shown apart for these windows.
- **p99** is pooled over all increments, so it can be estimated. Its proposed limit for G7 is 2.0 bps above TWAP's.
- **Days needed** is worked out again from the day-to-day spread measured here.

**12 Dec 2026, fourth note, still before any run.** Block G fixed its own acceptance rule (outer b6c40f4) with the same margin and limits for whole orders, before any cost of the shared G2 cells was read. Those six cells (`twap` and `adaptive` on 29 w1, 29 w2 and 30 w1) are **not unseen evidence**: the 10 Dec N5 cells of the same arms and windows were already read. The windows 30 w2, 03 w1 and 03 w2 were read in S3 with other margin tiers. So the report also shows the verdict figures over the 34 windows that no speed test has read; the verdict rule itself does not change.

**12 Dec 2026, fifth note, after the N6 walks and still before any run.** The exclusions and the stressed windows are fixed here, from the recorded market only (`windows.json`; the script is in RESULTS.md).
- **8 of the 40 windows are dropped in both arms**, because a book is older than 5 s or the Bybit stream reconnects inside the parent's hour:

| Window | Opens (UTC) | Longest book gap | Bybit reconnects |
|---|---|---|---|
| 29 s7200 | 29 Oct 12:11 | 6.4 s | 0 |
| 29 s36000 | 29 Oct 20:11 | 9.3 s | 0 |
| 03 s21600 | 03 Dec 01:47 | 5.3 s | 0 |
| 04 s10800 | 03 Dec 21:16 | 5.4 s | 1 |
| 04 s39600 | 04 Dec 05:16 | 5.5 s | 1 |
| 04 s43200 | 04 Dec 06:16 | 4.5 s | 1 |
| 07 s36000 | 07 Dec 17:49 | 4.5 s | 1 |
| 07 s43200 | 07 Dec 19:49 | 0.5 s | 1 |

- They are not run at all. 32 windows remain: 6 on day 29, 8 on day 30, 7 on day 03, 5 on day 04, 6 on day 07. `list_vm.txt` is replaced by one list per day.
- 29 s7200 is S3's w1. So four shared G2 cells are used (29 s28800 and 30 s7200), not six. 29 s7200 and 03 s21600 were dropped on the grid's book age (6.4 s on Binance, 5.3 s on Bybit), although N6's own Bybit list has no gap there: the stricter reading of the rule is applied.
- Limit: Binance reconnects are not recorded in the N6 files, only Binance book gaps.
- **Stressed windows** (quartiles over all 40): 30-second volatility of the Bybit mid at or above 9.94 bps; 30-second change of the venue gap at or above 1.20 bps; mean Binance depth within 10 bps at or below USD 0.99m. 15 of the 32 remaining windows meet at least one.

**14 Dec 2026, sixth note: all 60 cells have ended (rc 0), stage 1 (TWAP alone) is read, and NO `adaptive` cost has been read.** No rule changes. The relative limits become these figures, fixed here before stage 2. All on set B (30 Oct, 3, 4 and 7 Dec; 26 windows).

| Measure | TWAP | CHEAPER needs the controller at |
|---|---|---|
| Shortfall without funding, mean of the day means | 4.60 bps | 3.60 bps or less, and the upper end of the interval of the difference below zero |
| Completion, mean of the day means | 93.9% | 91.9% or more |
| Deadline misses | 9 of 26 | 9 or fewer |
| p95 cost per increment, mean of the day means | 8.83 bps | 9.83 bps or less |
| p95 pooled over the 401 increments (shown beside it) | 8.87 bps | no separate limit |
| p99 pooled (reported only) | 10.94 bps | no limit; the figure proposed for G7 would be 12.94 |

- **Which p95 decides:** the day means, as the second note says. The pooled figure is shown; if the two disagree, the report says so.
- **Deadline miss:** `PARENT_EXPIRED` with more than the parent's own lot (0.1 SOL) left, the definition already in `step8b/summarize.py`. Remainders under one lot (0.01 to 0.09 SOL) cannot be sent on Bybit and are not misses.
- **Known weakness of the primary measure, written before stage 2:** the unfilled part of a pair order is marked on both legs, so it costs only the change of the venue gap, which is close to zero. An order that stops early therefore looks cheap (30 Oct `s7200`: 16% bought, 0.62 bps). The completion limit and the cost per completed unit are read beside the shortfall for this reason.
