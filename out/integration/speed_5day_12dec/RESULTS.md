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

## State
Waiting for the N6 walks to end (another session; Mac, Singapore and Tokyo). No run has started.

## Added in this order
- New files: `PREREGISTRATION.md`, `RESULTS.md`, `list_vm.txt`, `list_mac.txt`, and `queue_5day.sh` (a run wrapper: the G2 settings for any host; no logic).
- New functions: none. New classes: none.
