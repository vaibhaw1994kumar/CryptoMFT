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

## Outages and stressed windows: the one-off script
Run on each host over the N6 grid and tape of its day (arguments: day label, grid npz, tape json). The quartile labels and the run lists were then added on the Mac.
```python
# five-day test, 12 Dec: market state and outages of the eight parent hours, from the recorded market only (N6 grids). args: day label, grid npz, tape json
import sys, json, numpy as np, datetime as dt
lab, g, tj = sys.argv[1:4]
d = np.load(g); m = json.load(open(tj))
ts = lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp()
first = ts(m["first_book_utc"]); ep = [ts(x) for x in m["epoch_change_utc"]]; gp = [(ts(x["from_utc"]), x["seconds"]) for x in m["gaps_over_5s"]["largest"]]
tb, tn = d["bybit_t"], d["binance_t"]; mb, mn = d["bybit_mid"], d["binance_mid"]
at = lambda t, v, q: v[np.clip(np.searchsorted(t, q, "right") - 1, 0, len(t) - 1)]
out = []
for w in (7200, 10800, 18000, 21600, 28800, 36000, 39600, 43200):
    a = first + w + 900; b = a + 3600; q = np.arange(a, b + 1e-6, 30.0)
    x, y = at(tb, mb, q), at(tn, mn, q); gap = (x - y) / y * 1e4
    jb, jn = (tb >= a) & (tb < b), (tn >= a) & (tn < b)
    dn = d["binance_dbid"][jn] + d["binance_dask"][jn]
    mx = lambda t, j, age: max(float(age[j].max()) if j.any() else 9e9, float(np.diff(np.concatenate(([a], t[j], [b]))).max()))
    r = {"day": lab, "window": f"s{w}", "open_utc": dt.datetime.fromtimestamp(a, dt.timezone.utc).strftime("%d %b %H:%M"),
         "vol30_bps": float(np.sqrt(np.mean((np.diff(np.log(x)) * 1e4) ** 2))), "gapvol30_bps": float(np.sqrt(np.mean(np.diff(gap) ** 2))),
         "binance_depth_usd": [float(v) for v in (dn.mean(0) / 2 * np.median(mn[jn]))], "max_gap_s": {"bybit": mx(tb, jb, d["bybit_age"]), "binance": mx(tn, jn, d["binance_age"])},
         "bybit_reconnects": sum(a <= e <= b for e in ep), "tape_gaps": [s for t0, s in gp if a <= t0 <= b]}
    r["excluded"] = bool(r["bybit_reconnects"] or r["tape_gaps"] or max(r["max_gap_s"].values()) > 5)
    out.append(r)
print(json.dumps(out))
```

## State
12 Dec, 17:30 IST: the N6 walks have ended on all hosts. Exclusions and lists are fixed. A check run of one window outside the list (`s0`, Tokyo) was started; only its return codes are read.

## Added in this order
- New files: `PREREGISTRATION.md`, `RESULTS.md`, `list_mac.txt`, `list_03.txt`, `list_04.txt`, `list_07.txt`, `windows.json` (outages and stress labels), and `queue_5day.sh` (a run wrapper: the G2 settings for any host; no logic).
- New functions: none. New classes: none.

## Run log (no costs read)

- 12 Dec: the check run (`s0`, Tokyo, both arms) ended rc 0; the controller decided and enforced 16 of its 16 slices.
- Day 03 (Tokyo): 14 of 14 cells ended rc 0, 12:39 to 15:26 UTC.
- 29 and 30 Oct (Mac): the Mac restarted at about 19:45 IST, after 2 of 24 cells had ended (rc 0). The 3 unfinished cells' files were moved to `~/cmft_5day_mac/stopped_by_restart/`. The queue was started again at 23:15 IST with the same code, list and settings; it skips the 2 finished cells and runs the 22 others from their start.
- Days 04 and 07 (Singapore): prepared, not started.
- 13 Dec: the Mac shut down overnight (it started again at 10:57 IST) with 20 of its 24 cells ended, all rc 0. The 4 left are `s43200` of 29 and 30 Oct, both arms. The 3 unfinished cells' files went to `~/cmft_5day_mac/stopped_by_shutdown_13dec/`. `wait_go.sh` starts the 4 once no timing test of the concurrency session has run on the Mac for 15 minutes.
- 13 Dec, Singapore: the check run started 08:47 UTC. `s0` adaptive of day 04 ended rc 0 in 13 minutes (18 of 18 slices decided and enforced). `s0` TWAP of day 04 was still running after 64 minutes at 1.7 to 2.2 GB: a 0.01 SOL residual older than the 5 s hedge deadline gave one `PARENT_RESIDUAL_BREACH`, after which every slice was refused (`oms:residual_breach_hold`) at 4,930.8 of 7,432.7 SOL. v1_22 has neither `oms.unwind_leave_closable` nor `oms.residual_events_on_change` (v1_20 has both since 9 Dec). The same residual rows written at every evaluation are the LIKELY cause of the memory and time (as on 8 Dec), not confirmed in this run. None of the 24 finished TWAP and adaptive cells looked at (10 Mac TWAP, 14 Tokyo) has a breach.
- 13 Dec, Singapore: the real cells now run one at a time (was two). A guard stops this test's newest replay under 300 MB of memory or 4 GB of disk and writes `guard.log`; a cell it stops is run again, not scored. The real cells start only if the three check cells end rc 0 and reconciled.
- 13 Dec, note for the reading, from the N6 session, received before any cost here was read; NO rule, limit or measure changes: the price fell on four of the five days (29 Oct -4.7%, 3 Dec -6.6%, 4 Dec -6.6%, 7 Dec -4.3%), and in N6's offline evaluation (post-hoc, `optexec_11dec/n6/N6_RESULTS.md`) TWAP's per-order cost moved about 0.45 bps and the formula's about 0.3 bps per bps of the hour's price move. Two arms that buy at different speeds therefore differ partly by the hour's direction. The report will show each window's price move beside the arm difference, as a description only.
- 13 Dec, Singapore check run: NOT passed (2 of 3 cells ended rc 0), so no real cell was started. Day 04 `s0` TWAP was stopped by the guard at 09:53 UTC (283 MB of memory left; another session's job shared the host) while it wrote its safety-event file: the replay itself had ended. Day 04 and day 07 `s0` adaptive ended rc 0 (13 and 17 minutes). Day 07's economics reads INCOMPLETE for one reason only, the missing 08:00 UTC funding rate (no funding files for these days, as registered; the primary measure leaves funding out); the check script's "reconciled" test was too strict for it.
- 13 Dec, owner "Yes, start them": the 22 Singapore cells run with `oms.residual_events_on_change=true` (through `EXTRA_5DAY` in `queue_5day.sh`), which changes log rows only (`OMS._residual_event`); the 38 other cells ran or run without it. First the day 04 `s0` TWAP check cell runs again with the switch and its orders and fills are compared with the stopped run's; the real cells start only if they are identical.
- 13 Dec, Mac: restarted again at about 17:27 IST, 40 minutes after the last 4 cells had started. The 3 unfinished cells' files went to `stopped_by_restart_13dec_1727/`; the 4 cells are queued again.
- 13 Dec, Mac: the last 4 cells ended rc 0 (12:49 to 13:20 UTC). All 24 Mac cells are done. None has a `PARENT_RESIDUAL_BREACH` (24 Mac and 14 Tokyo cells, from each manifest's event counts); 29 Oct `s21600` TWAP and `s39600` adaptive each have one `RESIDUAL_LIMIT_BREACH` on one plan, which did not become a parent breach.
- 13 Dec, Singapore check run with the log-only switch: rc 0 and RECONCILED in 26 minutes (the stopped run had taken 65). The first comparison held the real cells because `session_fills` differed. The only field that differs is `ledger_event_id`, which is built from the row's number in the ledger (`ledger.py` `record`), so it moves when repeated rows are skipped. Without that field, orders (945 rows), fills (1,320), intent fills (1,320), decision events (700), intent journal (2,782) and maker observations (1,358) are identical. The cause of the memory and time is now CONFIRMED: 4.7 million repeated ledger rows (`UNWIND_VENUE_SKIPPED` 1,577,292, `UNWIND_VENUE_AVAILABLE` 1,577,280, `RESIDUAL_DETECTED` 788,660, `RISK_REDUCING_STOP_OVERRIDE` 777,258) became 4. The comparison script was changed to leave that one field out, run again, and passed at 14:21 UTC; the 22 real cells started then, one at a time.
- 13 Dec, what the check cell shows for the reading (the cell itself, `s0`, is not scored): after the one `PARENT_RESIDUAL_BREACH`, 237 further sends were refused. If a scored cell has such a breach it stays in, as registered (no rule changes), and the report names it, because its completion and cost then reflect the hold.

- 14 Dec: all 60 new cells ended rc 0 (Mac 24, Tokyo 14, Singapore 22; the last at 04:04 UTC). With the 4 shared G2 cells: 32 windows, both arms. No run failed and none was repeated for a failure of its own. No cell has a `PARENT_RESIDUAL_BREACH`; three have a `RESIDUAL_LIMIT_BREACH` on one plan (29 Oct `s21600` TWAP, 29 Oct `s39600` adaptive, 4 Dec `s18000` adaptive). All 32 adaptive cells are EXERCISED: every slice decided and enforced, none at the clamp, none refused as ahead of schedule.

## Stage 1: TWAP alone (14 Dec, read before any adaptive cost)
EXPLORATORY. USD 500,000 parent, buys, 3,600 s, v1_22 TEST, simulated fills; Bybit Supreme 0.00 / 3.00 bps, Binance VIP 9; margin tiers ASSUMED on Binance. Costs in bps, + = a cost. Measured by `s3_report.py n1` (raw recorded mids). In all 32 cells the fills match the ledger exactly, the unexplained residual is 0.00 bps and no fill lacks a mid. The price move is Bybit's mid over the order's hour.

| Window | Shortfall without funding | Cost per completed unit | Increments | p95 | Completion | Deadline | Price move, bps | Stressed |
|---|---|---|---|---|---|---|---|---|
| 29 s10800 | 5.09 | 4.76 | 14 | 7.46 | 100.0% | no | +8 |  |
| 29 s18000 | 4.42 | 4.24 | 13 | 7.44 | 100.0% | no | +32 |  |
| 29 s21600 | 2.89 | 2.89 | 12 | 7.27 | 97.7% | no | -102 |  |
| 29 s28800 | 4.35 | 4.16 | 13 | 9.52 | 100.0% | no | -52 |  |
| 29 s39600 | 1.96 | 1.76 | 13 | 8.66 | 100.0% | no | +59 | yes |
| 29 s43200 | 4.90 | 4.29 | 16 | 6.76 | 100.0% | no | -73 | yes |
| 30 s7200 | 0.62 | 3.88 | 2 | 4.29 | 16.0% | MISSED, 4450.0 SOL left | +122 |  |
| 30 s10800 | 4.16 | 4.08 | 13 | 8.31 | 94.1% | MISSED, 311.1 SOL left | +178 |  |
| 30 s18000 | 5.88 | 5.58 | 13 | 10.08 | 100.0% | no | +40 |  |
| 30 s21600 | 1.43 | 1.34 | 14 | 5.49 | 100.0% | no | -17 |  |
| 30 s28800 | 5.31 | 5.18 | 13 | 8.52 | 100.0% | no | -15 |  |
| 30 s36000 | 3.12 | 3.06 | 13 | 6.10 | 100.0% | no | +54 |  |
| 30 s39600 | 4.18 | 4.15 | 13 | 7.42 | 100.0% | no | -24 |  |
| 30 s43200 | 5.24 | 4.63 | 16 | 9.46 | 100.0% | no | -25 |  |
| 03 s7200 | 4.85 | 3.82 | 12 | 7.51 | 100.0% | no | -13 |  |
| 03 s10800 | 2.28 | 2.53 | 23 | 5.65 | 100.0% | no | -118 | yes |
| 03 s18000 | 2.11 | 2.87 | 21 | 5.99 | 66.3% | MISSED, 2372.1 SOL left | +54 |  |
| 03 s28800 | 6.11 | 4.85 | 33 | 8.24 | 100.0% | no | -90 |  |
| 03 s36000 | 4.52 | 3.69 | 20 | 8.74 | 100.0% | no | -92 | yes |
| 03 s39600 | 5.51 | 4.85 | 18 | 10.28 | 100.0% | no | -134 | yes |
| 03 s43200 | 5.04 | 4.24 | 22 | 7.55 | 100.0% | no | -10 |  |
| 04 s7200 | 5.23 | 4.88 | 16 | 10.94 | 100.0% | no | +4 | yes |
| 04 s18000 | 4.77 | 3.88 | 16 | 10.77 | 100.0% | no | -91 | yes |
| 04 s21600 | 2.97 | 4.53 | 12 | 8.19 | 66.3% | MISSED, 2443.2 SOL left | +74 | yes |
| 04 s28800 | 6.18 | 5.66 | 15 | 8.87 | 100.0% | no | -41 | yes |
| 04 s36000 | 4.93 | 3.67 | 19 | 8.37 | 100.0% | no | -71 |  |
| 07 s7200 | 4.01 | 3.79 | 13 | 6.98 | 100.0% | no | -116 | yes |
| 07 s10800 | 5.75 | 5.02 | 15 | 9.17 | 99.3% | MISSED, 59.3 SOL left | +11 | yes |
| 07 s18000 | 3.49 | 3.63 | 12 | 11.27 | 98.3% | MISSED, 139.3 SOL left | -75 | yes |
| 07 s21600 | 7.49 | 7.68 | 12 | 12.47 | 97.6% | MISSED, 200.7 SOL left | -57 | yes |
| 07 s28800 | 6.82 | 6.71 | 13 | 13.93 | 98.3% | MISSED, 138.1 SOL left | -205 | yes |
| 07 s39600 | 5.38 | 5.42 | 12 | 10.51 | 96.3% | MISSED, 307.0 SOL left | -86 | yes |

| Set | Windows | Shortfall (day means) | Per completed unit | Completion | Misses | p95 (day means) | Pooled p50 / p95 / p99 |
|---|---|---|---|---|---|---|---|
| A, five days | 32 | 4.47 | 4.28 | 95.0% | 9 | 8.63 | 3.81 / 8.66 / 10.94 (n 482) |
| B, without 29 Oct | 26 | 4.60 | 4.43 | 93.9% | 9 | 8.83 | 3.86 / 8.87 / 10.94 (n 401) |
| C, Singapore days | 11 | 5.15 | 4.95 | 95.8% | 6 | 10.07 | 4.78 / 10.51 / 12.47 (n 155) |

- TWAP misses its deadline in 9 of 32 windows. Three orders stop far short (30 Oct `s7200` 16%, 3 Dec `s18000` and 4 Dec `s21600` 66%); in all three the price rose. The cost band is the LIKELY cause (as found for 30 Oct w1), not checked here for the other two.
- 29 Oct `s21600`: the parent ended with nothing left to buy, but 109.6 SOL of it was bought on neither leg net at the end; it is the cell with the residual limit breach. LIKELY an unwind, not checked. It counts as 97.7% complete and not as a miss.
- The limits for stage 2 are in `PREREGISTRATION.md`, sixth note.
