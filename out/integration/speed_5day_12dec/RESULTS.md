# The basic speed controller against TWAP on five recorded days (12 Dec 2026)

Owner, 12 Dec: "i think we need to test on more number of days data available on Singapore VM"; then "Yes, after N6". Rules: `PREREGISTRATION.md`, committed before any run. Every figure will be EXPLORATORY: simulated fills, v1_22 TEST profile. No core change, no switch, no profile change.

## Reuse note (written before any code)
How I searched: read `sor_ems_build_7dec/speed_s3/` (`run_speed.sh`, `queue_mac.sh`, `queue_speed_tokyo.sh`, `s3_report.py`, `S3_PREREGISTRATION.md`), `step8b/run_step8b.sh`, `block_g_11dec/queue_g2_mac.sh`, `optexec_n_10dec/N2*` (extension E), `new_backtest/batch_backtest.py` (session options); grep for a replay start offset (none: a replay starts at the recording's first print) and for several parents in one session (`sor.parents` exists, but the parents would share one position and margin, so they would not be independent).

| Job | EXISTS | CHANGE | NEW |
|---|---|---|---|
| Run one arm on one order window | `speed_s3/run_speed.sh` over `step8b/run_step8b.sh` (any start: window `s<seconds>`) | `run_step8b.sh`: two more days, `04` (3-4 Dec) and `07` (7-8 Dec), the Singapore recordings. Days 29, 30 and 03 unchanged. `FUNDING_DIR` may be `none` (no settled funding files). | none |
| Queue on a VM | `speed_s3/queue_speed_tokyo.sh`, fixed to day 03, 8 replays, 4 GB disk guard | `DAY`, `SLOTS` and `GUARD_KB` from the environment; absent = as before | none |
| Queue on the Mac | `speed_s3/queue_mac.sh` | none | none |
| Margin tiers, eta0, sigma0 | `block_g_11dec/queue_g2_mac.sh` sets them | none | `queue_5day.sh`, a run wrapper: the same settings, then the host's queue. The G2 wrapper is the Mac queue only and belongs to Block G. |
| Cost per parent | `s3_report.py n1` (implementation shortfall, N1a) | none | none |
| Difference from TWAP, by day | `s3_report.py n1table`: per window, day means, a bootstrap over windows | `n1_table`: also the shortfall without funding, and a 95% t-interval over the DAY means. It gave none before because it had two days. | none |

New source files: none. New classes: none.

## Checks before the first run
- `n1table`: on the stored six-window file every field it had before is the same (130 rows). `day_t95` by hand: day means -2, 4 and 1 give mean 1, half-width 4.303 x 3 / sqrt(3) = 7.453; the function gives [-6.453, 8.453].
- `bash -n` on the changed wrappers: pass.
- No file under `src/` changed, so the v1_18 identity, G0 and the test suite were not run for this commit.

## The seven acceptance numbers (owner, 12 Dec: "run some experiments on the data to get an answer")
First pass, from the stored S3 runs (29 Oct, 30 Oct, 3 Dec; two parents a day; ASSUMED margin tiers; already read on 10 Dec). EXPLORATORY, simulated fills.

TWAP alone, per parent of USD 500,000:

| Window | Shortfall, bps | Cost per completed unit, bps | Increments | p95, bps | Completion |
|---|---|---|---|---|---|
| 29 w1 | 4.77 | 3.61 | 22 | 6.72 | 99.6% |
| 29 w2 | 4.35 | 4.16 | 13 | 9.52 | 100% |
| 30 w1 | 0.62 | 3.88 | 2 | 4.29 | 16.0% |
| 30 w2 | 5.31 | 5.18 | 13 | 8.52 | 100% |
| 03 w1 | 4.85 | 3.82 | 12 | 7.51 | 100% |
| 03 w2 | 6.12 | 4.80 | 34 | 8.24 | 100% |

- One parent has 2 to 43 increments, so its p95 is close to its worst increment. Tail limits need the increments of many parents together.
- TWAP itself fails to finish in one window of six (the cost band stops it). An absolute completion floor would fail both arms there, so the limit is relative.

Controller minus TWAP, how the difference varies:

| Measure | Spread between days (sd, 3 days) | Spread within a day (sd) | Days to find a true 1 bps saving | 2 bps |
|---|---|---|---|---|
| Shortfall per parent | 2.07 bps | 0.72 bps | 36 (12 if the true spread is at the low end) | 11 |
| Cost per completed unit | 0.78 bps | 0.15 bps | 7 (4) | 4 |

- 80% power, two-sided 5% t-test on day means. Three days give a very loose spread (95% range 1.1 to 13 bps for the shortfall), so this is a planning figure only.
- **The spread is between days, not within a day.** More orders in the same day add little; more days are what helps.

| # | Number | Proposal | Basis |
|---|---|---|---|
| 1 | Margin | 1.0 bps per parent | owner, 12 Dec |
| 2 | Completion | at most 2 points below TWAP | set 12 Dec on the owner's instruction |
| 3 | p95 / p99 | at most 1.0 / 2.0 bps above TWAP, pooled over increments | p95 set 12 Dec; p99 proposed |
| 4 | Missed deadlines | no more than TWAP | set 12 Dec |
| 5 | Independent days | planning figure 36 for the shortfall; at least 7 | the table above; worked out again from the five-day test |
| 6 | Stressed windows and sizes | the quarter most volatile, the quarter with the most volatile gap, the quarter with the thinnest book: the controller must not be dearer than TWAP there. Sizes USD 250k, 500k and 1M | windows from the market data after N6; sizes are a proposal, 250k and 1M have no runs |
| 7 | Final untouched days | only days recorded from now on; none of the five | all five will have been read |

Items 2 to 4 get absolute figures from the 40 TWAP cells (stage 1). Disk is the limit for 5 and 7: a day takes 8 to 11 GB compressed, and the hosts have 14 GB (Singapore), 3.5 GB (Tokyo) and 10 GB (Mac) free.

## State
Waiting for the N6 walks to end (another session; Mac, Singapore and Tokyo). No run has started.

## Added in this order
- New files: `PREREGISTRATION.md`, `RESULTS.md`, `list_vm.txt`, `list_mac.txt`, and `queue_5day.sh` (a run wrapper: the G2 settings for any host; no logic).
- New functions: none. New classes: none.
