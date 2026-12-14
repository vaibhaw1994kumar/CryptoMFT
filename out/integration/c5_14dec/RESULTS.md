# C5: why the replay's host queue did not match the live run, and the fix (14 December 2026)

Order: the owner, 14 Dec: "yes, repeat the C5 check on Tokyo, what is the reason for the mismatch? fix it". Everything here is OFF in every profile (`timing.host_queue` is absent), nothing is committed, v1_20 is unchanged. EXPLORATORY: mechanics only, no profit or loss is read.

**Result: the cause is found and the replay is much closer, but by the rule of 13 Dec C5 is NOT PASSED.** On the part nobody had used, 5 of 8 numbers are inside the limits; the three outside miss by a little (+29% and +25.3% against 25%, +36% against 35%). The backlog rule stays not built.

**Limit found later on 14 December: the files were in memory, not on disk.** In every Tokyo run in this file the harness kept its files in a temporary folder that is memory on that host. The times, live ones and the timing lists made from them, leave out what it costs to save to disk: one save of the order journal takes 0.16 ms in memory and 1.5 ms on that host's disk (`HEDGE_PATH_14DEC.md`). The live half and the lists leave it out alike, so the comparison between live and replay stands as a comparison. The lists do not describe a process that writes to a real disk, and C5 has not been run that way. The numbers are kept as they were measured.

**A separate fault was found on the way, in the committed code: one quote refused by the risk check can stop v1_20 from opening new trades until it is restarted.** See the section near the end.

## Cause

1. **Handling an order gets slower as the session goes on, and the check mixed all ages in one list.** The work after an order left grows from 24 ms to 145 ms on average over 23 minutes (about 600 quotes), because the account state and the exposure check read the whole ledger again at every order event. The calibration run is longer than the test run, so its one list was too slow for the test part.
2. **The two sessions were not equally old.** The replay had traded for 37 minutes when the test part began; the live half had just started.
3. **With the gateway, handling the exchange's answer cost nothing in the replay.** Live it takes 11 ms for a quote and 68 ms for a hedge, the other streams get one turn before it, and the next hedge of that venue waits for all of it.

Proof of 1 and 2 (diagnosis only, never counted as a pass): the test part replayed with its **own** handling times by age, starting at the same second, has all four numbers inside the rule (15.1 to 15.8, 62.2 to 78.2, 97.8 to 108.4, 343.6 to 346.0 ms).

The three other places the order named:
- **Order of the messages (`_host_start`):** right for the streams; for the gateway's answers it was missing and is now in (cause 3).
- **Questions to the exchange before a hedge:** the replay's own part is right (about 21 to 27 ms); the long ones wait behind a book message that just sent an order, as they do live. 17 against 37 cases, too few for the rule.
- **Numbers drawn apart from each other:** within one fill report, the time before and after the order do go together live (correlation 0.57 to 0.82), and the replay draws them apart. It matters little: the spread of the sum is 9.7 ms live and 8.8 ms when drawn apart. Whether slow messages come in a row more than by chance was **not checked**.

## Result of the check

Fill to hedge in ms, live to replay. Calibration: seed 41 of seconds 2-1370, five stages by quotes sent. Two live seeds put together against two replays put together. Limits: 25% typical, 35% at the 95% level.

| Part | Requests | First fill in 200 ms: typical | 95% level | A fill soon after another: typical | 95% level | Rule |
|---|---|---|---|---|---|---|
| **Unused, run 2 s 1750-2203** | on the loop | 12.6 to 11.1 (-12%) | 44.0 to 54.1 (+23%) | 48.4 to 62.4 (**+29%**) | 199 to 130 (-35%) | **not passed** |
| **Unused, run 2 s 1750-2203** | gateway | 12.5 to 11.0 (-12%) | 63.7 to 86.8 (**+36%**) | 55.4 to 69.4 (**+25.3%**) | 180 to 162 (-10%) | **not passed** |
| Unused, run 1 s 10-1810 | both | 17 or 18 live hedges, 2 or 3 replay hedges | | | | not decided (too quiet) |
| Test part, s 2215-3265 | on the loop | 14.9 to 14.2 (-5%) | 59.3 to 60.2 (+1%) | 97.8 to 85.8 (-12%) | 344 to 188 (**-45%**) | **not passed** |
| Test part, s 2215-3265 | gateway | 15.3 to 15.6 (+2%) | 53.6 to 74.7 (**+39%**) | 86.1 to 99.3 (+15%) | 330 to 240 (-27%) | **not passed** |
| Calibration part on itself (not a test) | on the loop | 20.0 to 17.3 | 101.9 to 114.4 | 128 to 122 | 408 to 370 | inside |
| Calibration part on itself (not a test) | gateway | 21.9 to 18.1 | 141.3 to 138.1 | 185 to 149 | 584 to 403 | inside |

Before the fix, the same test part on the loop with Tokyo's numbers: first fills +36% typical and +115% at the 95% level.

The loop rows were run just before the gateway's part was finished; one was repeated on the final code (timing.py 863bd35a) and all its 78 hedges are the same to the nanosecond.

**How to read it:**
- The first fills are right on the loop: within 12% (typical) and 23% (95% level).
- What is left is fills that arrive right behind another one. Part of it is not the queue: the stand-in exchange fills a resting quote in full at the first trade through it, the replay fills by queue place and trade size. So the two do not get the same bunches of fills (test part with the gateway, third fills: 9 per live run, 7.5 per replay).
- **The rule is strict for this little data.** If the replay were perfect, it would still fail at least one of the four numbers in about half to three quarters of the cases at these counts (50% pass for the test part on the loop, 24% for the unused part with the gateway; drawn from the live hedges themselves, two seeds counted as one run). That does not turn a "not passed" into a pass.
  A fair decision needs more unused, busy minutes, and these recordings have none left.

**Limits:** stand-in exchanges, not real ones. One host. The unused part is only 453 seconds. The test part has been looked at several times. The calibration is one seed. The model holds its last stage for a session longer than its calibration (it reports how many quotes; here 0).

## Handling times by session age (Tokyo, mean ms, each a fifth of the quotes sent)

| | 1st | 2nd | 3rd | 4th | 5th |
|---|---|---|---|---|---|
| On the loop: start of a fill report to its hedge | 8.5 | 12.2 | 14.6 | 17.5 | 20.7 |
| On the loop: the rest of that report | 24.2 | 51.6 | 84.7 | 113.2 | 144.8 |
| Book message without an order | 3.0 | 3.7 | 4.3 | 5.0 | 6.1 |
| Gateway: the rest of that report | 6.3 | 12.1 | 19.2 | 26.3 | 33.8 |
| Gateway: handling a hedge's answer | 16.1 | 42.4 | 69.0 | 96.9 | 130.7 |

All with the pair fix on. It takes away the growth of the decision step, not this one (`../pair_positions_14dec/RESULTS.md`).

**How the growth is carried:** by the number of quotes sent, as measured, with no fitted factor. **Better is to remove it.** Proposal, NOT built: keep the account state and the exposure up to date with each new ledger row instead of reading all rows again (`ledger.recalculate_account_state`, `risk._exposure_values`), done as the pair fix was: a switch that is OFF, a check mode that compares old and new every
time, the same proofs. `audit_order_fills` was changed that way on 17 Nov. It is accounting and risk code, so it needs its own yes.

## One refused quote stops a session (committed code, not from this work, NOT fixed)

- **Seen again** with a slowed stand-in hedge exchange (1 of 9 short runs); the state after it showed every plan closed, no position and no quote.
- **Seen first:** 1 of the 22 live runs here (gateway, seed 42, calibration part) stopped quoting at second 407 and never started again, for 16 minutes. All its checks passed, the kill switch was off and the session state was RUNNING. **So the harness's pass checks do not see this.**
- **Cause:** when the risk check refuses a quote before it is sent, the plan closes but its order keeps the state `CREATED`. `pending_and_live_makers` counts `CREATED` as a live quote, and the strategy allows one live opening quote. So it waits for a quote that does not exist. `oms._close_without_exposure` had this fixed on 17 Nov for market-making plans
  only; its comment says arbitrage plans were left as they were, to keep an old baseline.
- **Proof on the committed code** (replay, 22 minutes, v1_20 with the low edge, none of this work in it): with no refusal 475 packages were asked for; with ONE opening quote refused on purpose, **8**. A refused closing quote does no such harm (476 and 479).
- **How often:** the refusal here was "max legging exposure exceeded", which comes when several fills arrive at once and their hedges are slow. In the 210 earlier 150-second burst runs on Tokyo, 30 stopped early and all 30 had a refusal (61 runs had one; a refused closing quote does no harm). In the final set it was 11 of 40 with the gateway and no hedge first, 2 of 55 without the gateway, and 0 of 15 with
  both. These runs trade far more than a normal session, so this is not the rate to expect live.
- **Effect on results:** the calibration run used here (seed 41) and all test and unused-part runs had no refusal. The concurrency results did: see the note there.
- **Proposal:** mark the order as refused for arbitrage plans too, behind a switch that is OFF, then measure. It changes decisions after a refusal, so v1_20 needs the owner's yes. Also let the harness fail a run that stops quoting.

## Reuse note (written before the code)

Searched: `grep host_queue|host_times|service_ms` over `src/` and `scripts/`.

- EXISTS: the queue is `TimelinesLatencyModel` in `simulation/timing.py` (`host_queue`, `_host_draw`, `_host_finish`, `_host_send_ns`, `host_report`); its input lists come from `host_times` in `scripts/stress_feed.py`. Both are from the 12 Dec order and uncommitted.
- CHANGE: `timing.host_queue` takes an optional `stages`: the same three lists (`service_ms`, `submit_ms`, `after_ms`), each set valid from a number of quotes sent. The queue counts the quotes the session has sent and draws from the stage it is in. Without `stages` nothing changes. `host_times` also gives its lists in five stages.
- NEW: no file, no class. One small function in `timing.py` (which stage holds) and one in `stress_feed.py` at most.
- Why by quotes sent: the growth comes from code that reads the whole ledger again at every order event, so it follows the number of orders, not the clock. Both the live run and the replay can count it themselves, and nothing is fitted.

## The check, fixed before its runs were read (14 Dec, 03:35 India time)

- Live halves on Tokyo (`stress_feed.py --burst`, fills from recorded prints, `oms.pair_positions=incremental`, v1_20 with the low edge, code copy `c18`). Calibration: 8 Nov run 2, seconds 2-1370. Test: seconds 2215-3265. New part: 8 Nov run 1, seconds 900-2600, which no C5 run has used.
- Calibration from seed 41's live half, through the repository's `host_times`, five stages of quotes sent. No number is chosen by hand.
- The replay starts quoting at the second the live half started, with warm books, so both sessions are equally old. (Before, the replay had been trading for 37 minutes when the test part began and the live half for none.)
- Pass rule of 13 Dec, unchanged: median within 25% and 95% level within 35%, in "first fill in 200 ms" and "a fill soon after another", with at least 30 hedges a side, requests on the loop and through the gateway.
- The test part has been looked at (its result against seed 41 was known when this was written: three of four numbers inside, the 95% level of the second group outside, 188 against 344 ms). The new part had not been run or looked at. **The new part decides.** Repeat seeds are shown beside it.
- Change of the new part's window, before any result of it existed: seconds 900-2600 could not run (the recording reconnected at second 1822), so it is seconds 10-1810 of the same recording, with seeds 41 and 42 (longest stretch without a reconnection).
- That part is quiet (about 925 Bybit trade messages in 30 minutes, against about 5,600 in the first 30 minutes of run 2), so a second unused part is added, again before any result: 8 Nov run 2, seconds 1750-2203, between the calibration and the test part; no kept C5 result covers it. Each new part is compared on its own;
  the two live seeds of a part are put together (the same market minutes), against two replays with their own random seeds put together. A group with fewer than 30 hedges on either side is NOT DECIDED, not passed.

## Reuse note 2 (before the code, 14 Dec 04:10): the gateway's answer

- EXISTS: `_host_send_ns` (a lane is busy until the answer is back), `_host_finish` (how a job is put among the waiting ones), `host_times` and the harness's timed handlers.
- FAULT: in the live code the answer is handled on the loop first (`_gateway_done`, then `on_gateway_reply`), and only then the lane takes its next request. In the model the lane was free the moment the answer arrived, and handling it cost nothing. Live, the next hedge in the lane left 71 to 81 ms (median) after the answer.
- CHANGE: with requests through the gateway, `service_ms` needs a sixth kind, `reply`: the time to handle one answer. The model puts that job on the host right after the message in hand, and the lane is free when it ends. The harness times `on_gateway_reply` as kind `reply`. With requests on the loop nothing changes.
- NEW: one function in `timing.py` (`_host_replies`). No file, no class.

## Note 3 (14 Dec, about 05:45 IST, written before the deciding gateway runs were compared)

Note 2's single kind `reply` was too coarse, and one rule in it was wrong. Both were found by running the replay on the **calibration part itself** against the live half it was measured on:

- Handling the answer to a hedge takes 67.7 ms on average, to a quote 11.2 ms, to an amend 29.9 ms, to a cancel 61.5 ms. They are now separate kinds: `reply_hedge`, `reply_quote`, `reply_amend`, `reply_cancel`.
- An answer is NOT handled right after the message in hand. It joins the end of the loop's waiting callbacks, so each other stream first gets one turn (one or more messages went first in 77% of the cases for hedges when a message was in hand; 17 ms on average). The model gives each waiting stream one message first.
  For a hedge that waits in its lane the replay cannot know which messages will come, so it draws that time from what was measured: `reply_turn`.

With these, the calibration part against itself passes on the loop and through the gateway. **The model is frozen here** (timing.py md5 863bd35af1133b2ff38f9e60332b2c1f).

What had been looked at by now: test part, loop and gateway (several times); s 1750-2203, loop, seed 41 (once; nothing in the loop's rules was changed after it); s 10-1810 of run 1, loop, seed 41 (once). **Not looked at: s 1750-2203 through the gateway, any of its seed-42 runs, run 1 through the gateway.**

## Tests and gates (switches off)

- New tests: `test_the_handling_times_follow_the_quotes_the_session_has_sent`, `test_the_gateway_handles_an_answer_before_its_lane_takes_the_next_request` (`test_session_replay.py`), `test_the_handling_times_are_also_given_by_the_quotes_sent`, `test_an_answer_is_timed_by_what_was_asked` (`test_phase3.py`).
- Deliberate breaks: 28 of 29 caught (13 of 13 for the stages, 15 of 16 for the gateway's answers). Not caught by a test: the harness no longer timing answers; such a run cannot be used, because the replay refuses a gateway queue without those times.
- Targeted tests, 19 files: 1,209 passed, 0 failed, 1 skipped, 6 expected failures. `test_core_hedge_scenarios.py`: 176 passed.
- v1_18, 3 hours: 26 of 26 files identical. G0 PASS (32 pass, 0 fail). SDK surface check passes.
- **Not run:** the full test suite, G1, G3.
- The 22 live runs passed all their own checks (books, hedges, order reports), including the one that stopped quoting.

## Files

Results only, in this folder: `host_queue_loop.json` and `host_queue_gateway.json` (the calibration, usable as `timing.host_queue`), `live_runs.json` (hedge delays per live run). Raw dumps are on the Mac (`~/cmft_conc/c5tk`, 41 MB) and on Tokyo (`~/cmft_pp_20261214`, 170 MB); not for a commit.

## Added in this order

**New files in the code: none. New classes: none.**

| File | New | Why |
|---|---|---|
| `simulation/timing.py` | `_host_lists` | which stage's times hold, by quotes sent |
| `simulation/timing.py` | `_host_job` | split out of `_host_finish`: puts a finished job among the waiting ones; answers need it too |
| `simulation/timing.py` | `_host_lane` | when a request leaves its lane; before, the same lines stood in three places |
| `simulation/timing.py` | `_host_replies` | the answers as jobs of the host |
| `scripts/stress_feed.py` | `lists`, `named` (inside `host_times`) | the lists per stage; answers by what was asked |
| setting `timing.host_queue` | `stages` (optional); `reply_hedge`, `reply_quote`, `reply_amend`, `reply_cancel`, `reply_turn` in `service_ms` (gateway only) | see above |
