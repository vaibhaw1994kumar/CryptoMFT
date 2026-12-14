# C5, orders D0 to D6 (14 December)

**Limit found later on 14 December: the files were in memory, not on disk.** In every Tokyo run in this file the harness kept its files in a temporary folder that is memory on that host. The times, live ones and the timing lists made from them, leave out what it costs to save to disk: one save of the order journal takes 0.16 ms in memory and 1.5 ms on that host's disk (`HEDGE_PATH_14DEC.md`). The live half and the lists leave it out alike, so the comparison between live and replay stands as a comparison. The lists do not describe a process that writes to a real disk, and C5 has not been run that way. The numbers are kept as they were measured.

## Reuse note 1: the rest of the slowdown (D0), written before any code

Searched: every loop over `oms.plans`, `hedge_chains` and `ledger.events`, every write of an order, plan or chain state, the profiles of 14 Dec (early against late in one run).

- EXISTS: `Ledger.recalculate_account_state` and `funding_received_by_venue` (read every event), `RiskEngine._exposure_values` (every plan and every event), `RiskEngine.reconcile`, `OMS.residual_risk_snapshot` (counts over every event), and the loops over every plan in the breaker, the hedge timers, the quote
  checks and the margin step. `Ledger.audit_order_fills` already reads only new events (17 Nov), and `oms.pair_positions` already keeps the pairs' legs (14 Dec): the same pattern is used here.
- CHANGE: the body of each sum stays as it is; it is moved into one function that can start from a kept position. The loops that only look for unfinished plans ask for the list of unfinished plans.
- NEW: functions only. `Ledger._fold_events`, `Ledger._sums`, `Ledger.count_events`; `RiskEngine._exposure_sums`; `OMS.live_plans`, `OMS._plan_settled`, `OMS._plans_with` (one lookup in place of six copies), `OMS._live_chain_plans`, `ledger._checked_total` and `RiskEngine._add_fill` (small helpers of the above). One setting, `oms.running_totals`: absent or `recompute` (today), `incremental`, `check` (both, stops on a
  difference). The marks of `oms.pair_positions` (`_pair_touch`) are used, with a few more places. No class, no file.

## The slowdown test, fixed before any run it judges (D0b)

- **Runs:** Tokyo, idle, one at a time, the calibration part (8 November run 2, seconds 2 to 1370, 22.8 minutes, the same length as the earlier run), seed 41, with `oms.pair_positions=incremental` and `oms.running_totals=incremental`. One run with the requests on the loop, one through the gateway. The same two runs give the
  calibration timings of D3, so no H1 timer is on in them.
- **Cut:** ten equal parts of the run's time.
- **Two numbers per part and run:** (1) the median handling time of a book message that sends no request; (2) for the plain path (a fill of a quote that was never amended), the median time from the start of the fill's message to its hedge request. The wait before the message is taken up is shown beside it and not tested, because it
  depends on how close together the fills come.
- **Test:** Mann-Kendall on the ten medians, one-sided (upward), exact. **PASS = p is 0.05 or more in all four rows.** The medians, the Theil-Sen slope and last part against first part are shown whatever the outcome.
- With four rows, pure chance gives at least one false "trend" in about one campaign in five. If a row fails, the cause is looked for and named first; the run is not simply repeated.
- **Attempt 1** (14 December, pair fix only): NOT passed. The plain path rose from 9.3 to 21.0 ms over the run.

## D0a: the change, its tests and gates (setting off in every profile)

- **What it does:** the account sums, the exposure sums, the counts of ledger rows and the list of unfinished plans are kept and only new rows and touched plans are read. Order lookups look at the unfinished plans first.
- **Same answers:** 12 random sessions of 60 steps (entries, part fills, amended quotes, closes, failed and part-filled hedges, unwinds, late fills, a restart), run three ways: every answer read after every step, and every ledger row, is the same. A second pass forces `check` on every order manager built in 49 test files: 1,923 of them,
  compared at 236,907 points, no difference. 13 tests could not run that way because they use a stand-in order manager or set a plan's state by hand; 8 of those stand-ins were given the new call, no expected value was changed.
- **Cost:** once the sums are kept, a second read reads 0 old rows and looks at 0 finished plans, with 5 or with 20 pairs behind it.
- **Deliberate breaks:** 21 of 22 caught. The last one (a new hedge order does not mark its plan) changes nothing: a plan that gets a hedge is already in the list.
- **Found on the way, not from this work:** the first version of the random test filled an amended quote for more than its size, and the order manager stopped with an "illegal transition" error, with the setting off too. An exchange cannot do that, so the test was corrected.
- **Gates on the final code:** 19 targeted test files: 1,209 passed, 0 failed, 1 skipped, 6 expected failures, after the SDK pages were written again. `test_core_hedge_scenarios.py`: 182 tests. v1_18, 3 hours: 26 of 26 files the same. G0 PASS (32 pass, 0 fail). **Not run:** the full suite, G1, G3.

## D3, fixed before its runs (14 December, 01:50 UTC)

- **Live halves**, Tokyo, one at a time, core 92bc085 / outer 9d7b893, with the kept sums on: calibration part (8 November run 2, seconds 2 to 1370) and check part (seconds 2215 to 3265), each on the loop and through the gateway, seeds 41 and 42.
- **Timing lists:** from seed 41 of the part named, as `host_times` gives them. **Live side of every comparison:** both seeds put together, each grouped on its own first. **Replay side:** two replays (timing seeds 7 and 8) put together, session start at the second the live half started.
- **D3b:** each part with its own lists. **D3c:** the check part with the calibration part's lists. Rule, groups and limits of 13 December, unchanged.
- Each live file carries the host's label, both commits, the switches, the seconds of the recording, and load and other processes at its start and end.

## D0b, attempt 2 (14 December, core 92bc085 / outer 9d7b893, Tokyo, 8 cores, load 0.2 to 0.6, nothing else running): the test passes, but the fix was not complete

Each run 1,368 s (22 min 48 s), the length of the earlier run. Medians, ms, by tenth of the run:

| Row | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | Test |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Book message, on the loop | 2.53 | 2.39 | 2.62 | 2.41 | 2.49 | 2.17 | 2.33 | 2.29 | 2.32 | 2.28 | p 0.99, no trend |
| Plain hedge path, on the loop | 6.96 | 7.53 | 7.97 | 8.42 | 7.63 | 7.34 | 7.75 | 8.05 | 7.47 | 7.57 | p 0.36, no trend |
| Book message, gateway | 2.41 | 2.32 | 2.60 | 2.39 | 2.58 | 2.29 | 2.39 | 2.05 | 1.99 | 1.99 | p 1.00, no trend |
| Plain hedge path, gateway | 7.21 | 7.48 | 8.03 | 8.47 | 7.66 | 7.39 | 7.78 | none | none | none | p 0.28 on seven tenths (see below), no trend |
| **After a hedge's request, on the loop** (not in the test) | 11.5 | 12.6 | 13.3 | 14.1 | 14.4 | 15.3 | 15.1 | 15.7 | 15.8 | **16.3** | **grows** |
| **A report that sends nothing, on the loop** (not in the test) | 0.6 | 0.8 | 1.1 | 1.3 | 1.4 | 1.5 | 1.5 | 1.5 | 1.8 | **1.9** | **grows** |

- **Both fixed rows pass in both modes, yet two other kinds of work still grew.** So the fix was not complete, and the campaign was stopped after these two runs.
- **Cause, found by padding a session with 1,500 finished plans and by comparing the first and last fifth of a replay function by function:** after every order update the plan's state was worked out by walking **every hedge chain of the session**; after every closed plan the check of the ledger walked every order, and the carried residual every plan; and a venue's report of an order was looked up in every plan. The first version of this file called the last three small. They were not.
- **Fix:** the same switch, `oms.running_totals`, now keeps these up to date too. With 1,500 finished plans added, the work after a hedge is 5.2 then 5.4 ms and a report that sends nothing 0.15 then 0.17 ms (Mac, a development check, not a timing).
- **The gateway run stopped opening quotes after 903 s.** One opening quote was refused by the risk check (`PACKAGE_RISK_REJECTED` 1). This is the known fault in the committed code that waits for the owner, not a timing matter.

**The test for attempt 3, fixed before its runs:** as before, plus two rows in each mode: the work after a plain hedge's request, and a report that sends nothing. PASS = no upward trend (p at least 0.05) in all eight rows. A tenth with fewer than three messages of a kind is left out and said.

## D0b, attempt 3 (14 December, core f9a7149 / outer 015f33c, Tokyo): PASSED, all eight rows

**Requests on the loop.** 1,368 s, live seed 41, load 0.4 at the start and 0.7 at the end, nothing else running. Median ms by tenth of the run:

| Row | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | Test |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Book message | 2.50 | 2.38 | 2.72 | 2.40 | 2.56 | 2.17 | 2.38 | 2.29 | 2.24 | 2.17 | p 0.99, PASS |
| Plain hedge path | 7.08 | 7.39 | 7.98 | 8.09 | 7.66 | 6.92 | 7.10 | 7.38 | 7.04 | 6.91 | p 0.95, PASS |
| After a hedge's request | 11.1 | 11.4 | 11.9 | 12.1 | 11.7 | 11.2 | 11.4 | 11.4 | 11.0 | 11.0 | p 0.89, PASS |
| A report that sends nothing | 0.50 | 0.54 | 0.62 | 0.68 | 0.62 | 0.42 | 0.55 | 0.40 | 0.58 | 0.60 | p 0.57, PASS |

**Requests through the gateway.** Same part, length and seed; load 0.7 at the start and 0.6 at the end. It quoted to the end of the part (last hedge at second 1,360; two refused opening quotes, neither stopped it this time).

| Row | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | Test |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Book message | 2.51 | 2.36 | 2.66 | 2.39 | 2.63 | 2.35 | 2.50 | 2.54 | 2.54 | 2.39 | p 0.57, PASS |
| Plain hedge path | 7.14 | 7.41 | 8.01 | 8.08 | 7.30 | 7.10 | 7.32 | 7.41 | 7.05 | 7.30 | p 0.85, PASS |
| After a hedge's request | 3.62 | 3.64 | 3.80 | 3.86 | 3.63 | 3.77 | 3.60 | 3.69 | 3.53 | 3.69 | p 0.76, PASS |
| A report that sends nothing | 1.81 | 1.80 | 1.86 | 1.94 | 1.93 | 1.78 | 1.80 | 1.84 | 1.89 | 2.04 | p 0.19, PASS |

In both runs every filled plan was hedged exactly (568 of 568, 582 of 582) and every book check matched.

## D0d: memory clean-ups (report only)

| | Loop: count, median, longest ms, total s | Gateway |
|---|---|---|
| Short (generation 0) | 5,229, 0.30, 11.9, 1.5 | 5,313, 0.29, 13.2, 1.5 |
| Middle (generation 1) | 475, 1.64, 14.9, 0.8 | 483, 1.62, 16.3, 0.8 |
| Full (generation 2) | 15, 325, **1,021**, 5.7 | 15, 270, **1,077**, 5.6 |

- Together about 0.6% of the run. Most fall in book messages; they are 10% (loop) and 17% (gateway) of the time of the slowest 5% of book messages.
- **The full ones still grow with the session**: 40 ms at second 3, about 220 at 223, 525 and 476 at 581, 1,021 and 1,077 at about 1,320. They follow what the process keeps in memory, not the pair code. While one runs the host does nothing, so a fill that arrives in it waits up to a second for its hedge.
- D0b does not see this: it tests medians, and there are 15 in 23 minutes. Nothing was changed at the source.

## D0c: the other work that grows with the session

Found by a profile of minutes 1 and 2 against the last two minutes of the old 23-minute run, and by reading every loop over plans, chains and ledger rows.

| Work | Where | Now |
|---|---|---|
| Account state, funding sums | `ledger.recalculate_account_state`, 3.6 ms to 25.6 ms per call (profiled) | kept |
| Exposure per strategy | `risk._exposure_values`, 3.4 to 25.6 ms | kept |
| Check after a plan closes | `risk.reconcile`, 13 to 104 ms (it did the first two again and read every row for a test that is mostly off) | kept, and the read is done only when asked for |
| State for an alert | `oms.residual_risk_snapshot`, 7 to 48 ms | kept counts |
| Breaker inputs, hedge timers, residual limits, quote withdrawal, live quotes, unfilled closes, margin step, order lookups | every plan of the session at every message or tick, 0.01 to 0.9 ms each | only the unfinished plans |
| **Found in attempt 2:** the plan's state after an order update | `oms._derive_execution_state`, every hedge chain of the session, several times per hedge | only the plan's own chains |
| **Found in attempt 2:** the check of a closed plan; the residual closed plans carry; the order a venue report belongs to | `ledger.audit_order_fills`, `risk.reconcile`; `oms.carried_residual_base`; `private_stream._lookup` | kept, compared with the full answer in check mode |
| Not changed, rare | the cancel-everything path, the flatten at a stop, a restart | still walk every plan, once per event |

**Gates of the second part of the fix, the host label (D6) and the separate list for a question that finds a fill (14 December, Mac):** v1_18 3-hour identity 26 of 26 files; G0 PASS; 26 targeted test files pass, no failure. With the setting forced to `check` in every order manager of 50 test files: 2,187 pass, 238,148 comparisons, 6 fail; all six are tests that write a plan's state directly or plant a stand-in plan, which no session does. Broken on purpose: every break was caught but three. Two of those (a residual changed after the plan closed, a plan left out of the sum) got a test of their own; the third (a new hedge order not marked) changes nothing, because the hedge chain's own move marks the same plan. The full test suite was not run (owner, 13 December).

## D1: where the mismatch sits (held data)

**Pairs.** A live and a replay hedge count as the same print when their fills are within 250 ms after taking out the fixed clock shift (10 ms). Every pair and every unpaired hedge is in `d1_pairs.json`.

| Run (part: seconds 2215 to 3265) | Pairs | Unpaired, live | Unpaired, replay | Replay minus live, all pairs: 5%, median, 95% (ms) |
|---|---|---|---|---|
| Failed check of 13 December, Mac, on the loop | 141 | 127 | 84 | -28, **+1.0**, +96 |
| Failed check, Mac, gateway | 147 | 111 | 81 | -11, **+3.1**, +44 |
| 14 December, Tokyo, on the loop | 106 | 160 | 122 | -116, **-1.4**, +62 |
| 14 December, Tokyo, gateway | 135 | 139 | 97 | -40, **-0.6**, +87 |

- **On the same print the replay is right in the middle.** The typical difference is 1 to 3 ms. What differs is the spread of single pairs, and **which fills happen at all**: about half of the hedges have no partner, because the two sessions do not hold the same quotes at the same moment.
- **The unpaired hedges carry the mismatch.** On Tokyo (loop) 37% of the replay's unpaired hedges come soon after another one, against 20% of the live ones; with the gateway 45% against 17%.

**By part, 14 December, Tokyo** (the failed check kept no per-message record, so its split is not possible; two of the replays were repeated with each delay split and gave the same hedges to the nanosecond). Mean ms:

| Group | Side | n | Waiting for the host | Message to request | The query | Behind another request |
|---|---|---|---|---|---|---|
| First in 200 ms, on the loop | live | 219 | 10.7 | 11.6 | 2.7 | 0.3 |
| | replay | 170 | 7.4 | 10.8 | 0.8 | 0.0 |
| Soon after another, on the loop | live | 47 | 94.5 | 13.2 | 2.1 | 1.5 |
| | replay | 58 | 81.5 | 10.8 | 1.8 | 0.0 |
| Asks the exchange first, on the loop | live | 37 | 21.3 | 12.6 | 16.5 | 0.0 |
| | replay | 20 | **64.9** | 10.7 | 11.7 | 0.0 |
| Soon after another, gateway | live | 41 | 23.3 | 25.7 | 6.6 | 37.0 |
| | replay | 59 | **41.8** | 11.8 | 5.6 | 46.5 |
| Asks the exchange first, gateway | live | 27 | 13.3 | 2.0 | 64.9 | 0.6 |
| | replay | 22 | **41.6** | 12.3 | 32.9 | 13.9 |

- **"Asks the exchange first" is too slow in the replay because of the wait, not the query.** The replay's query is even too short (below, D2c). Its queries fall on fills that already waited 40 to 65 ms; the live ones waited 13 to 21.
- **"A fill soon after another" on 13 December (66.6 against 37.4 ms):** 21 pairs, typical difference +45 ms. That replay had been trading for 37 minutes when the part began and the live run for none; the handling times grow with the session. With both sessions equally old (14 December) the pairs differ by -1.6 ms (loop) and -0.6 ms (gateway) in the middle.

**Settings of the failed check (D1c):** requests `on_loop` and `gateway`; order `turns`; ties `fill_first`; live seed 41; replay timing seed 7. Every timing list came from one live run on the Mac (`c1_idle/printcal_s41`, and `printcalgw_s41` for the gateway), 8 November, seconds 2 to 1370, load average 1.8 to 2.1, so the Mac was not idle.

## D2: what the timing samples hold (held data)

- **a) Other work inside a sample: no.** In 750,000 recorded messages no two handling intervals overlap, and a message is one call without a hand-over: the timed functions are not asynchronous. Only a memory clean-up or the system can be inside.
- **b) Memory clean-ups:** the held runs did not record them. Measured in the new runs (D0d below).
- **c) The query:** one list was used for all. It mixes two kinds:

| Query on Bybit | n | Round trips | Median ms | 95% ms |
|---|---|---|---|---|
| On the loop, finds a fill (after an amend, a cancel or an earlier query) | 116 | 2 in all but 2 | 15 to 18 | 22 to 26 |
| On the loop, finds no fill (after an amend, or the check that follows) | 140 | 1 in all but 3 | 8 | 13 to 18 |
| What the replay drew from (all together) | 256 | | 12.7 | 20 |

  With the gateway the same split holds, longer (24 to 57 against 11 to 18 ms). So the query before a hedge is drawn about 5 ms too short on the loop, and the other queries too long.
- **d) Requests per message.** A difference was found: the live code sends cancels from a **trade** message (a print moves the market, the quotes are withdrawn; 22 of 46 such messages) and the replay sends none there; its cancels come at the next timer. In the live code the query after a fill of an amended quote is made by the **next message of any kind**
  (trade 21, report 14, book and timer the rest); the replay makes it inside the fill's own report.
- **e) The parts are not independent.** Rank correlation of "to the first request" with "the rest of the message" for a fill report: +0.94 to +0.98; within one fifth of the run, where age plays no part, still +0.62 to +0.79. The requests' own time is nearly unrelated (+0.1).
- **f) Handling time against other things:** strongly with the number of orders so far (+0.4 to +0.9; this is the slowdown that D0 removes), weakly with seconds since a fill and with the message rate (under 0.25 in size), except for reports and answers, which are slow close to a fill.

## How D3 and D5 are read (14 December; corrected the same day)

**The replay as it is committed decides.** An earlier version of this section (commit bc00849, 03:52 UTC) made a clock-corrected reading the deciding one. That was wrong and is withdrawn:
- it was written after one live half had been seen;
- a clock correction is not on the owner's list of allowed fixes;
- it lives in a helper script, not in the code under test;
- the two readings do not agree. Fixes 1 to 3 pass as committed and fail with the correction (table in D3).

**What the clock matter is.** The 8 November recording was made on a machine whose clock was 78.8 ms behind the exchange's. The live half corrects for it (the clock is moved until the fastest message took 2 ms). The replay does not: it takes a resting fill as known at "exchange time plus the report delay", so on this recording a fill report comes 35 to 70 ms after the print that caused it, at a quieter moment than in the live half. With the correction the replay's report comes at exactly the print's moment, which is not the live picture either (there it comes 0.7 to 16 ms after).
- **Open for the owner:** the replay ignores `timing.clock.host_offset_ns` on this path (`resting_fill_delivery_ns`). Nothing was changed. Recordings made on the Tokyo host have a good clock.
- The corrected reading is shown beside the deciding one, as information only.

**Lists by age.** They were there only because handling grew with the session. Where D0b shows no growth, each timing file is one list per sort of work for the whole run. D0b has shown this for both request paths.

## D4: reuse note (before any code)

- **Searched:** every reader of `timing.host_queue` (`simulation/timing.py`, `oms.process_throttled`, `queue_adapter`, `session_replay`), and the list maker `host_times` in `scripts/stress_feed.py`.
- **EXISTS:** `TimelinesLatencyModel` (`host_message`, `_host_finish`, `host_fill_report`, `_host_send_ns`, `_host_lane`) is the one model of the host; `host_times` makes its lists; `TimingConfig._check_host_queue` checks them.
- **CHANGE, one at a time, D3b after each:** (1) the query that finds a fill gets its own reply list; (2) the time before a request and the time after it are drawn together, as one measured pair of that sort of request, in place of two independent lists by message kind; (3) the replay sends the query the live code sends when an amend is confirmed, and makes the query of an amended quote's fill after the report's own handling.
- **CHANGE (D6):** `TimingConfig.host` and a refusal in `TimingConfig.__post_init__`.
- **NEW:** no file, no class. One method, `host_amend_confirmed` (the report of a confirmed amend has no hook today).


## D4: what was built (all inside the replay's host model, `timing.host_queue`, OFF in every profile)

| Fix | Evidence | Change | Tests |
|---|---|---|---|
| 1. A question that finds a fill has its own reply list | D2c: 15 to 18 ms against 8 | `QUERY_FILL` beside `QUERY`; a question counts as one when it also read the trade list | 2 |
| 2. The time before a request and after it are drawn as one measured pair, by the sort of request | D2e: rank correlation 0.62 to 0.98; the time hardly depends on the message that carries the request | `request_ms` {quote, amend, cancel, hedge, hedge_asked, ask} takes the place of `submit_ms` and `after_ms`; a message with two requests pays both; messages with more than one are in no list | 3 |
| 2b. A request belongs to the message that made it | found while testing fix 2: with the gateway a request can leave while a later message is in hand, and the list maker gave it to that later one | `host_times` uses the moment it was made | 1 |
| 3. The replay asks the exchange as often as the live code, and when the live code does | D2d: the live code asks once when an amend is confirmed, the replay never did; the question after a fill goes out after the report's own handling | `host_amend_confirmed`, called from `oms.process_throttled_routes`; nothing with `oms.stream_amended_fills` | 2 |
| 4. Long memory clean-ups are events of their own | D0d: about 15 in 23 minutes, 40 to 1,020 ms. One of 989 ms sat in a list of 63 cancels and was drawn sixty times too often | `pauses`: rows of [seconds since the first order request, ms]; their time is moved out of the other lists, none is dropped | 3 |

- **After each fix, calibration part, its own lists, one live run (seed 41) against two replays** (live median or 95% level to replay; limits 25% and 35%):

| | Loop, first | Loop, soon after another | Gateway, first | Gateway, soon after another |
|---|---|---|---|---|
| Fix 1 | -12% / -11% | +3% / +10% | -14% / +3% | -14% / -18% |
| Fixes 1, 2 | -14% / -12% | +3% / +9% | -17% / +6% | -11% / -18% |
| Fixes 1 to 3 | -15% / -10% | +4% / +15% | -17% / +11% | -11% / -21% |
| Fixes 1 to 4 | -15% / -21% | +2% / +5% | -18% / -13% | -15% / **-37%, outside** |
| With the clock corrected (decides nothing): fix 1 | +4% / **+40%** | +14% / +15% | +6% / +21% | +1% / -7% |
| ... 1, 2 | +3% / **+35.4%** | +14% / +34.6% | 0% / +16% | -2% / +3% |
| ... 1 to 3 | +4% / **+46%** | +14% / +18% | +2% / +25% | -2% / +2% |
| ... 1 to 4 | +4% / +14% | +14% / +14% | 0% / +1% | 0% / -22% |

- **Fix 4 is kept although it makes the gateway's number worse** (decided 04:15 UTC, before any seed 42 run had ended). Without it a one-second clean-up is drawn again and again as if it were ordinary handling. That was hiding a real gap by accident.
- **The real gap, measured:** with the gateway each further hedge of a burst costs 35 to 45 ms live and 20 to 27 ms in the replay. A hedge that had to wait for the one before it (72 of 582) found the venue's answer slower than usual (95% level 45 ms against 30) and that answer waited longer for the loop (mean 4.0 ms against 0.7), because the host is busy in just those moments. The replay draws both without looking at the burst. The worker's own start (mean 1.4 ms) is not in the replay at all.
  Neither is on the owner's list of allowed fixes, so nothing was built for it.
- **Not changed:** the order of the queue (no evidence against it), and the clean-ups at their source.
- **Broken on purpose:** 21 breaks; 18 caught at once, the other three after three tests got one more case each. The same was finished for the slowdown fix of core f9a7149: five of its breaks had no test. Two were covered by a test added late in that batch, three got a new case (a doubled row that is not a fill, a new fill of a plan nothing else touched, an order the kept list does not have). All are caught now; the code was right.
- **Gates (Mac, frozen copy of the final code):** v1_18 3-hour identity 26 of 26 files; G0 PASS; 25 targeted test files pass, nothing fails (the two changed test files and the SDK pages were run again in the working tree). With `oms.running_totals` forced to `check` in 50 test files: the same six tests as before, and the known 5 ms recorder timing test, which passes when run alone.

## Found in D3 before D5 was started (14 December, 04:50 UTC): the two halves do not fill quotes by the same rule

- **Live half:** the stand-in exchange fills a quote in full at the first recorded trade AT its price or through it, as if it were first in the queue.
- **Replay:** the queue model fills it when the queue ahead is gone or the price goes through. Several quotes are then often filled by one and the same trade.
- **Effect on the group "a fill soon after another"**, check part, hedges per run by the time since the fill before, and their median and 95% level:

| Time since the fill before | Loop: live | Loop: replay | Gateway: live | Gateway: replay |
|---|---|---|---|---|
| 0 to 2 ms | 14; 37, 91 ms | 43; 40, 106 ms | 17; 35, 100 ms | 46; 33, 91 ms |
| 2 to 30 ms | 8; 33, 59 | 11; 39, 75 | 9; 35, 124 | 13; 33, 72 |
| 30 to 200 ms | 32; 10, 68 | 9; 18, 95 | 37; 9, 50 | 10; 11, 70 |

- For two fills at almost the same moment, the case the group was made for, the replay's median is within 7% and its 95% level within 17%. The group fails because it holds other hedges on the two sides, not mainly because a hedge gets the wrong time.
- The groups, the limits and the fill rules stay as they are: changing any of them is not on the owner's list. Written before the owner added fix 5 (below); D5 was then put on hold.

## D4, fix 5: both sides fill a quote by the same rule (the owner's addition of 14 December: "Yes, fix first")

**Which side changes: the replay's run settings, only in the C5 test.** The live half cannot take over the queue model: it would have to run in the process whose times are measured, and would change them. Nothing in `src/` changes, so no new switch is needed; no profile is edited, and v1_20's queue model stays as it is.

**Reuse note (before any code)**
- EXISTS: the stand-in's rule (`stand_in_venue`, `advance`, in `scripts/stress_feed.py`); every part of the same rule as a setting of the simulator (`MakerConfig`: `queue_stress_multiplier`, `unknown_queue_model`, `min_queue_ahead`, `trade_fill_share`, `fill_through_prints`, `participation_cap`, the three `opposite_cross` settings). Searched: `fill_engine.py`, `queue_adapter.py`, the switch list.
- CHANGE: `scripts/stress_feed.py` gets the list of these settings as one constant, next to the rule it copies.
- NEW: no file, no class, no function. One constant, `SAME_FILL_RULE`, and one test.
- The two mandatory controls (one print is spent once over own orders; a trade and its book change count once) stay on. With them off the run is refused, and they are not needed: with nothing ahead in the queue and "any print fills in full" neither changes a fill (the test covers both).

**Limit, to be read with every C5 number from here on:** with a shared fill rule C5 tests the TIMING model only. It says nothing about whether the queue model's fills are right.

**Test (written first, failed without the settings):** 120 quotes, 720 prints at, through and off the price, smaller and larger than the quote, with the book change before the trade, crossed books and unknown queues. With the settings the simulator and the stand-in agree after every print; with v1_20's own settings they do not. Taking out any one of the nine settings fails the test.

**The settings** (given with `--set`, in no profile): `maker.queue_stress_multiplier` 0, `maker.unknown_queue_model` legacy, `maker.min_queue_ahead` 0, `maker.trade_fill_share` 1000000, `maker.fill_through_prints` true, `maker.participation_cap` false, `maker.opposite_cross_fills` false, `maker.opposite_cross_confirm_ms` 0, `maker.opposite_cross_cap_to_print` false.

## D3, the result (14 December): not passed, so D5 was NOT started

**How:** live halves on Tokyo, idle host, seeds 41 and 42 put together (core f9a7149 for seed 41, c9020b6 for seed 42; no difference in live code: the one new line in the order manager needs the replay's host model). Lists of handling times from seed 41, one list for the whole run. Replays with timing seeds 7 and 8 on c9020b6. Limits unchanged: 25% at the median, 35% at the 95% level.

Replay against live, median / 95% level:

| | Hedges live, replay (two runs each) | Fixes 1 to 4 | **Fixes 1 to 5 (decides)** | Fixes 1 to 5, clock corrected (decides nothing) |
|---|---|---|---|---|
| **D3b, own times** | | | | |
| Loop, calibration, first | 835, 829 | -14% / -20% | -15% / -14% | -7% / +4% |
| Loop, calibration, soon after another | 304, 247 | +5% / +6% | -1% / -9% | +4% / -11% |
| Loop, check, first | 421, 405 | +3% / +5% | -7% / +24% | -4% / +22% |
| Loop, check, soon after another | 107, 95 | **+33% / +55%** | -4% / **+36%** | +22% / +21% |
| Gateway, calibration, first | 846, 826 | -17% / -14% | -21% / -24% | -11% / +2% |
| Gateway, calibration, soon after another | 314, 245 | -20% / **-41%** | **-27% / -36%** | -25% / **-38%** |
| Gateway, check, first | 440, 403 | -3% / +11% | -11% / +13% | -10% / +8% |
| Gateway, check, soon after another | 122, 95 | **+100%** / -9% | **+32%** / -31% | **+80%** / -26% |
| **D3c, calibration times on the check part** | | | | |
| Loop, first | 421, 410 | +11% / +32% | -2% / +32% | not run |
| Loop, soon after another | 107, 94 | **+36% / +70%** | -11% / +34% | not run |
| Gateway, first | 440, 405 | +7% / -19% | -4% / +20% | not run |
| Gateway, soon after another | 122, 97 | **+122%** / +1% | **+28%** / -26% | not run |

Bold is outside the limit.

**What fix 5 did**
- The number of hedges now matches: 415 a run against 418 live on the calibration part in the first group (290 before).
- The loop is inside every limit but one: the 95% level of the second group on the check part, +36% against 35%. That number rests on the five slowest of about 100 hedges.
- For two fills within 2 ms the loop's replay is within 7% at the median and 6% at the 95% level, on both parts.

**What remains, all in the gateway**
- A hedge that follows another closely is 27% (median) and 36% (95% level) too quick on the calibration part. Split by the time since the fill before: 0 to 2 ms -41% / -31%, 2 to 30 ms -39% / -46%, 30 to 200 ms -20% / -7%.
- Measured cause: such a hedge waits for the one in front of it 32 ms on average live and 17 ms in the replay. When hedges queue up, the venue's answer takes longer (mean 19 and 26 ms in the two runs; 95% level 45 and 39, against 30 over all hedges), it waits 4 ms for the busy loop (0.7 in the replay), and the worker starts 1.4 to 2.2 ms late (not in the replay). The replay draws each of these without looking at the burst.
- On the check part the second group has few hedges and a mix in which fills 30 to 200 ms apart are the majority, so its median moves a lot.

**Reading, by the owner's own rule:** D3b does not pass, so the model is still wrong, for requests through the gateway. Nothing that is left is on the allowed list. D5 was not started and the locked windows were not used.

## Added in this order (so far)

- **New files:** none in the source. `out/integration/c5_14dec/`: this file, `D5_PART_LOCKED.md`, `d1_pairs.json` (results only).
- **New classes:** none.
- **New functions:** `economics.events_from` (read the list from a position without copying it); `ledger.audited_orders`; `oms._release_check` (the check after a plan closes, for the plans touched since the last one), `oms._carried_residual_full` (the full sum, for check mode), `oms._plan_kept_for` (the plan of an order from the kept list).
  In `scripts/stress_feed.py` one constant, `SAME_FILL_RULE` (fix 5). In the replay's host model: `_host_row`, `host_amend_confirmed`. In `scripts/stress_feed.py`: `_collector_pauses` (moved out of `one_run`, now also used by the burst run).
- **New settings, all OFF:** `timing.host` (replay only). Inside `timing.host_queue`: `request_ms` (in place of `submit_ms` and `after_ms`), `pauses`.
