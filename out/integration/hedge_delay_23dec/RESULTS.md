# F10. Reduce the hedge delay at both stages (23 December 2026)

Owner's order of 23 December, after F1. EXPLORATORY, mechanics only. Nothing is switched on in any profile and no trading code is changed in F10A.

## Header

| | |
|---|---|
| Core / outer commit | `264a310` / `2e38ce8` (with the F4 and F5 changes) |
| F1 (full suite, G1, G3) | passed on core `1ba0685`. On `264a310`: 2,661 targeted tests, the v1_18 3-hour identity and G0; the owner cut the full suite short |
| Profile, switches, host, fill rate | in each table |
| Committed (F11, 24 December, owner: "commit and push") | core `7bc897a`, outer: the commit that holds this file |

## F10A. Reuse note (written before the code)

**EXISTS** (searched `perf_counter_ns`, `request_hook`, `ORDER_REQUEST_TIMING`, `queue_wait`, `host_times` in `src/crypto_stat_arb` and `scripts`, and the timers of H1)
- `execution.StrategyDirectedRouter.request_hook`: per request the queue wait, the worker's start, the reply and its wait for the loop. It has no time for the handling of a reply and does not say which request was in front.
- `scripts/stress_feed.py --burst`: the recorded market at real speed against stand-in venues, with the arrival time of every fill.
- The H1 timers (outside the repository): the send path part by part, every journal save, every clean-up pause.
- Cost: the table in `docs/execution_realism.md`, and the direct move of the hedge venue's last trade as in `one_save_16dec`.

**CHANGE**
- The H1 timers (outside the repository): also the gateway's own steps per request, the handling of a reply part by part, and what each message on the loop did (saves, requests).
- `scripts/stress_feed.py`: one option, `--burst-fill-share`, default 1: the share of the recorded prints through a quote that fill it. Needed for a realistic fill rate; at 1 nothing changes.

**NEW:** none. No source file, class or function; no switch in the trading code.

## F10A. Measurement

**Gateway setup, 23 minutes, injected fills (25.8 a minute), 589 fills, all hedged once.** Milliseconds: median / 95% / 99% / largest. The ten steps are over the 563 hedges whose own fill report could be matched to one take-up; the last column is the slowest 5% of those (28).

| Step | All (563) | Slowest 5% (28) |
|---|---|---|
| Fill report received to taken up | 2.0 / 28.9 / 47.2 / 994.4 | 35.8 / 468.1 / 994.4 / 994.4 |
| Taken up to save starts (checks and hedge plan) | 5.1 / 8.2 / 12.8 / 43.4 | 4.9 / 7.9 / 11.9 / 11.9 |
| The save | 1.8 / 2.3 / 8.5 / 10.0 | 1.8 / 2.0 / 2.1 / 2.1 |
| Save completed to handed to the gateway | 0.3 / 0.9 / 11.7 / 41.2 | 0.3 / 0.4 / 0.7 / 0.7 |
| Handed over to eligible to send | 0 | 0 |
| Eligible to sent (the queue in the gateway) | 0.04 / 74.5 / 141.0 / 210.2 | 105.5 / 206.3 / 210.2 / 210.2 |
| Sent to leaving the worker | 1.8 / 2.7 / 19.1 / 30.8 | 1.9 / 25.0 / 30.1 / 30.1 |
| **Fill report received to request leaves** | **11.3 / 118.4 / 236.1 / 1,003.6** | 151.5 / 480.2 / 1,003.6 / 1,003.6 |
| At the venue (order, then the fee read) | 15.9 / 31.2 / 41.8 / 385.3 | 16.4 / 34.2 / 45.6 / 45.6 |
| Reply received to reply taken up | 3.5 / 33.9 / 60.4 / 336.4 | 0.4 / 45.3 / 69.1 / 69.1 |
| Reply handled | 18.2 / 25.5 / 28.7 / 34.3 | 18.6 / 26.8 / 27.1 / 27.1 |

- **Share of the mean delay:** gateway queue 36%, wait before take-up 30%, checks and plan 19%, save 7%, worker 6%, rest 2%. **In the slowest 5%:** gateway queue 54%, wait before take-up 40%.
- **Against the limits:** median 11.4 ms, inside 20; 95% level 118 ms, **outside 50**.
- **Cost, both estimates:** the cost table says 0.179 bps for all trades and 0.305 for 50 SOL or more; the direct move of Binance's last trade says 0.096 bps for all trades (0.048 to 0.149). **They disagree by about two to one.**

**F10A.3, the queue in the gateway.** 102 of 589 hedges waited over 1 ms: 40 / 141 / 206 / 210 ms. Of that time 26% is the earlier request at the venue, 27% its reply waiting for the loop, 45% its reply being handled, 2% the worker.

**Reply handling, part by part** (a hedge's reply, 18.2 ms): 9 separate saves, 13.9 ms or 76%; everything else 4.3 ms. A quote's reply: 3 saves, 5.8 ms. A cancel's: 8 saves, 15.9 ms. An amend's: 9 saves, 17.1 ms.

**F10A.4, who is in front.** All 102 waited behind a hedge of a **different** plan: 97 on the same side, 5 on the opposite side. None behind its own order or hedge intent. 69 times a second hedge of the same side waited at the same moment.

**F10A.5, what the loop did before the slowest take-ups.** Clean-up pauses 57%, saves 18%, other fill reports ahead 17%, the rest 8%. **The two worst waits, 994 and 468 ms, are clean-up pauses that fell in a quoting market message.** The H2 lead holds: a market message that quotes takes 31.7 ms at the median, 20.3 of them in 14 to 15 saves, and such messages take 9.5% of the loop's busy time. But the clean-up pauses are larger in the slowest take-ups, and neither change below touches them.

**Reply handling part by part, with the part timers on** (second gateway run, 577 replies to hedges, 18.8 ms at the median; the timers add a little): 7.8 journal steps to the disk 11.4 ms (56% of all reply time), turning the plan into text 7.8 times 2.6 ms (15%), ledger rows 1.1 ms (9%), closing the plan with its margin and account checks 1.2 ms (7%), exposure check 0.6 ms (3%), booking and state 0.6 ms (4%), the rest 6%.

**The two gateway runs differ only in the part timers:** 11.4 / 118 / 236 ms and 12.1 / 122 / 231 ms; cost table 0.179 and 0.186 bps; direct move 0.096 and 0.125 bps. Differences of this size between runs are noise.

**Today's setup (v1_20, no gateway), 23 minutes, 412 fills, 18.1 a minute, all hedged once:** report received to request leaves 35.6 / 293 / 472 / 2,218 ms. The wait before take-up is 70% of the mean, mostly fill reports ahead whose own request blocks the loop. The queue in the gateway does not exist here. Cost table 0.308 bps for all trades and 0.502 for 50 SOL or more; direct move 0.127 bps (0.071 to 0.205). Two fills had no clean trace of their own report.

## F10B.1 What one message writes (from a 40-second run on the Mac, by row name)

Every line is one message on the loop. "Steps" are separate writes to the disk, about 1.5 ms each on Tokyo.

| Message | Rows | Steps today, with the single save on |
|---|---|---|
| A market message that sends an opening quote | 14 | **14** (8 before the send, 6 after) |
| A market message that sends a closing quote | 15 | **15** (9 before, 6 after) |
| A market message that amends a quote | 5 | 5 |
| A market message that cancels a quote | 5 | 5 |
| A fill report with its hedge | 12 | 2 (1 before the send, 1 after): the single save of 16 December |
| The answer to a hedge | 11 | **10** (9 to 10) |
| The answer to a quote, or a report without a fill | 3 | 3 |
| The answer to an amend | 9 | 9 |
| The answer to a cancel that ends the plan | 9 | 8 |

So `oms.fill_one_save` covers only the report that carries a fill. The answer to a hedge is mostly outside it: the stream usually books the hedge's fill first, and the answer then closes the plan row by row.

## F10C.1 Why the lane stays closed until the previous answer is handled (from the code)

`_gateway_done` frees the lane first, then handles the answer, and only then calls `_gateway_pump`, which sends the next request.

| Reason | Does it hold for a hedge of a different order? |
|---|---|
| The answer may end a question to the venue that still waits, so the question need not be sent | No. It concerns questions, and a hedge goes before them |
| The answer may bring a hedge, which must go before a waiting question or cancel | No. The waiting request is itself a hedge. Among hedges the oldest goes first, and a new one would go behind it anyway |
| One request per order id at a time (`keys`) | No: different order ids. For the same order it holds and stays |
| The rate-limit count | No: it is charged when the request is queued, before it waits |
| A request that waited is tested again before it leaves | No: a request that reduces risk is exempt today (`_revalidate_queued`) |
| One connection per lane carries one request at a time | **Yes**, until the answer has arrived. Not while it waits for the loop or is handled |

**Found while reading: a Binance hedge holds the lane for two trips, not one.** The transport sends the order and then reads its commission (`/fapi/v1/userTrades`) before it hands the answer back. The next hedge waits for both.

## What each change could save (estimate from the trace, before building)

The same hedges at the same moments with the lane run by another rule. The loop's own load is left as it was, so a change that also shortens the loop's work is understated here. The model gives back the measured run (118.4 against 118.4 at the 95% level).

| Rule | Median / 95% / 99% ms | Cost table, all / 50+ |
|---|---|---|
| As it is | 11.4 / 118.4 / 236.3 | 0.178 / 0.303 |
| One save per reply | 11.4 / 96.6 / 191.4 | 0.171 / 0.293 |
| **F10C step one: the lane opens when the reply reaches the loop** | 11.4 / 84.7 / 158.1 | 0.166 / 0.286 |
| The next hedge is handed to the lane's worker ahead | 11.4 / 57.5 / 107.7 | 0.156 / 0.270 |
| The fee is read outside the lane | 11.4 / 100.6 / 206.2 | 0.173 / 0.296 |
| Handed ahead, and the fee outside | 11.4 / 48.4 / 78.6 | 0.150 / 0.261 |
| Two / three requests at once | 11.4 / 65.0 / 117.9; 49.0 / 84.2 | 0.155 / 0.269; 0.150 / 0.261 |

**Expected before building: neither F10B nor F10C step one brings the 95% level inside 50 ms by itself.**

## Reuse note for the two changes (written before the code; owner 23 Dec: "cut short and go ahead")

**F10B, `oms.message_one_save`** (a list; absent = off)
- EXISTS: `OMS._one_save`, `_save_held`, `ParentPlanStore.together/flush` (16 and 18 December). Searched: `_one_save`, `together`, `_save_held`, every call of the router in `oms.py`.
- CHANGE: the session's four loop entries open the same block. `market` = `on_event` and `tick`; `venue` = `on_gateway_reply` and `on_private_stream_message`. Two names so that each is measured alone. Every door to the router already writes the held rows first (`route_order`, `route_strategy_order`, `process_throttled_routes`, the sweep, the unwind cancel, the amend, the child dispatch), so no save moves after its send.
- NEW: one decorator function in `session.py` for the four entries. No class, no file.

**F10C step one, `oms.hedge_lane_early`** (absent = off)
- EXISTS: `_gateway_done` and `_gateway_pump`.
- CHANGE: when a reply to a submit or a cancel arrives in the reserved lane, the oldest waiting hedge of a **different parent plan** leaves before the reply is handled. At most one. The order id alone is not enough: a second hedge of the same plan has another id and must wait for the first one's answer.
- NEW: none.
- Why it is safe: the rows of the waiting hedge were on the disk before it was queued. The rows of the answered one now land after the next send; a stop between the two leaves the answered order as SENT, which a restart settles by asking the venue, never by sending again.

## F10B and F10C step one: built, both off (23 December, not committed)

| Switch | What it does |
|---|---|
| `oms.message_one_save: [market, venue]` | The rows one message makes are written in one step, and before every hand-over of a request. `market`: a book, a trade, a timer tick. `venue`: a request's reply, a private stream message |
| `oms.hedge_lane_early: true` (only with `oms.order_gateway`) | When a reply to a submit or a cancel reaches the loop, the oldest waiting hedge of another plan leaves before the reply is handled |

**Tests:** every test of the gateway and of the single save runs again with the switches on, with and without the gateway: stops at every point followed by a restart, failed saves at every step, lost answers, outages, amends, partial fills, rate limits used up. New: the same rows in the same order on and off; what is at a venue is on the disk at every hand-over; a stop between the early hedge and the rows of the reply before it; a second hedge of the same plan waits; a question or a cancel never goes early; six plans with replies and lost answers in 25 random orders. Six deliberate breakages of the code were each caught.

**What is different with the switches on**
- A disk that has gone is noticed at the hand-over, not at the first row. The hedge then uses one retry of its chain, as it does today with `oms.fill_one_save`. With **no** retries allowed and an amend that was never confirmed, the fill stays open; the code of today does the same when the third step of the report fails. v1_20 allows two retries.
- After an early send the hedge is on the wire and no longer in the queue, so a sweep that wants it back sends a cancel and books the answer.

**Found on the way, older, not part of this order:** a stop between a part-filled hedge and its retry makes the restart raise (`illegal transition RETRYING -> RETRYING`) when two retries are allowed, **which v1_20 allows**. Seen on the committed core `264a310` with every new switch off, at 4 of the tested stop points; with one retry it does not happen, and the existing tests use one.

## Each change alone, then both (Tokyo, 23 December)

Gateway setup, the same 23 recorded minutes, injected fills at 24.7 to 26.4 a minute, one run each, one at a time. Every hedge sent once and every check passed in every run. Brackets: 95% range over the market minutes, each minute paired with the same minute of the base run.

| Run | Fills | Report to request leaves: median / 95% / 99% / largest, ms | 95% level against the base, ms | Over 50 ms |
|---|---|---|---|---|
| Base (both off) | 589 | 11.4 / 118 / 236 / 1,004 | | 14.4% |
| Base again, with part timers | 577 | 12.0 / 122 / 231 / 2,331 | -17 to +29 | 16.8% |
| F10B, `market` only | 601 | 11.7 / 117 / 251 / 2,207 | -18 to +35, **no gain** | 15.0% |
| F10B, `market` and `venue` | 592 | 11.6 / 105 / 168 / 276 | -31 to +16, not separated from noise | 12.8% |
| **F10C step one, `hedge_lane_early` only** | 563 | 11.5 / **74** / 131 / 1,032 | **-58 to -17** | 10.8% |
| **Both** | 583 | 11.3 / **77** / 132 / 1,337 | **-54 to -18** | 9.8% |

**Each bottleneck, before and after**

| Run | Before take-up: share of mean, 95% ms | Gateway queue: share of mean, 95% ms | Slowest 5%: take-up / gateway |
|---|---|---|---|
| Base | 30%, 28.9 | 36%, 74.5 | 40% / 54% |
| `market` only | 20%, 28.5 | 33%, 79.7 | 17% / 37% |
| `market` and `venue` | 26%, 31.4 | 35%, 62.8 | 31% / 57% |
| `hedge_lane_early` only | 29%, 30.2 | 23%, 40.0 | 26% / 42% |
| Both | 25%, 25.7 | 25%, 44.2 | 25% / 41% |

(The largest values and the shares of the mean move with the one to six hedges that a clean-up pause of about a second happens to hit in a run. The 95% level hardly does.)

**Cost, both estimates, bps**

| Run | Cost table: all / 50 SOL or more | Direct move of Binance's last trade: all | Direct move: 50 SOL or more (about 100 fills) |
|---|---|---|---|
| Today's setup, no gateway | 0.308 / 0.502 | 0.127 (0.070 to 0.211) | 0.088 (0.031 to 0.179) |
| Base | 0.179 / 0.305 | 0.096 (0.051 to 0.152) | 0.074 (-0.009 to 0.181) |
| Base again | 0.186 / 0.316 | 0.125 (0.083 to 0.178) | 0.090 (0.039 to 0.140) |
| `market` only | 0.182 / 0.309 | 0.087 (0.040 to 0.138) | 0.082 (0.012 to 0.148) |
| `market` and `venue` | 0.171 / 0.294 | 0.092 (0.050 to 0.140) | 0.033 (-0.026 to 0.122) |
| `hedge_lane_early` only | 0.165 / 0.284 | 0.111 (0.069 to 0.166) | 0.034 (-0.048 to 0.150) |
| Both | 0.159 / 0.276 | 0.089 (0.051 to 0.136) | 0.043 (-0.040 to 0.153) |

**The two estimates disagree.** The table is about twice the direct move for all trades, and three to nine times for 50 SOL or more, where it says large trades cost more and the direct move does not show that. The table falls with the delay because it is a function of the delay; the direct move cannot tell these runs apart. By the owner's rule (0.20 bps or less in both columns of the table) every gateway run passes for all trades and **fails for 50 SOL or more**.

**What this says**
- **F10C step one works.** It takes about 40 ms off the 95% level, more than the estimate before building (118 to 85), and is the only change that is clearly outside the noise.
- **F10B did what it was built to do and it does not shorten the wait before take-up.** A quoting market message went from 14 or 15 saves to 2 and from 31.7 to 13.8 ms. But few hedges wait for such a message: with it on, the wait is mostly **other fill reports in front** (27% to 34% of it, 47% in the slowest 5%), each of which sends its own hedge first and takes about 11 ms. `venue` cuts the handling of a hedge's reply from 18.2 to 5.8 ms (9 saves to 1), which shortens the queue a little when the lane is closed until then, and adds nothing at the 95% level once the lane opens early.
- **Not inside the limit:** median 11 ms is inside 20; the 95% level is 74 to 77 ms against 50.
- **Not touched by either change:** clean-up pauses (about 15 over 50 ms per run, the longest 1.0 to 1.3 s), which make the largest values, not the 95% level. *(Corrected 29 December, F13: this line also blamed the disk, for a save of 0.8 s. That was a clean-up pause too.)*

## F10C step two: report before anything is built

A material wait is left with both changes on (44 ms at the 95% level in the gateway), at this fill rate. Same method as before building, now from the run with both changes on. The model gives back the measured run (76.2 against 76.5).

| Rule | 95% / 99% ms | Cost table, all / 50+ | Requests in flight per venue |
|---|---|---|---|
| Both changes on, as measured | 76 / 131 | 0.158 / 0.274 | 1 |
| The next hedge waits at the lane's worker, not at the loop | 55 / 89 | 0.149 / 0.260 | 1 |
| The fee is read outside the hedge lane | 57 / 97 | 0.150 / 0.262 | 1, and the fee read beside it |
| **Both of these** | **38 / 54** | 0.141 / 0.247 | 1, and the fee read beside it |
| Two requests in flight | 53 / 81 | 0.145 / 0.253 | 2 |
| Three requests in flight | 36 / 65 | 0.140 / 0.247 | 3 |

**Recommended if a next step is wanted: the first two together, not several requests in flight.** They reach about the same delay with one order at a time per venue, so answers cannot arrive out of order. These are estimates; the loop's load is left as it was. No option brings 50 SOL or more under 0.20 bps by the table.

**Per venue, if several requests in flight were chosen**

| | Binance USD-M (the hedge venue of v1_20) | Bybit | OKX |
|---|---|---|---|
| How orders are counted | Orders per account, one count over all connections and shared by REST and WebSocket; request weight per IP | Per user and endpoint; per IP 600 requests in 5 s. Whether single orders share the count between REST and WebSocket is not stated | 60 in 2 s per user and instrument (read 27 Nov) |
| Pool of connections | Possible today with more workers per lane; the count does not change | The same | The same |
| Streaming order entry | `order.place`, matched by our own id; a connection lives 24 h. Not in our code | `order.create` on the trade stream, matched by `reqId`; testnet yes, demo no. An answer only says "accepted". Not in our code | Not checked: the docs did not answer on 23 Dec |
| Answers out of order | Not stated in the docs: must be assumed | Not stated: must be assumed | Not checked |

- **Our own counting would stay right in every option:** a request is charged on the loop before it is handed to the gateway, whichever connection it uses.
- **For a pool:** the smaller change, no new protocol. **For streaming:** a new connection to keep alive, reconnect and reconcile. A pool should come first.
- Sources: the venues' official pages (Binance general info and WebSocket API general info; Bybit rate limit and WebSocket trade guideline), read 23 December; `capabilities.py` for the numbers.

## F10D. Merging: nothing to build

In all six gateway runs every hedge that waited stood behind a hedge of a **different** plan (94 to 104 on the same side, 2 to 5 on the opposite side). None waited behind its own order. The case this step is for does not occur, so nothing is proposed.

## At a realistic fill rate (Tokyo, 45 minutes each, about 2 fills a minute)

The two-hour recording's first 45 minutes, gateway setup, 8% of the prints through a quote fill it. Reached: 2.1 and 2.2 fills a minute, against 2.2 in the busiest hour of 30 October at size 100. Every hedge sent once, every check passed. **Few fills: 94 and 99.**

| | Both changes off | Both on |
|---|---|---|
| Report to request leaves: median / 95% / 99%, largest, ms | 10.4 / 58 / 76 | 10.5 / 43 / 73 |
| 95% range of the 95% level | 21 to 66 | 22 to 52 |
| Over 50 ms | 5.3% | 2.0% |
| Hedges that waited over 1 ms in the gateway | 6 of 94 | 10 of 99 |
| Share of the mean: before take-up / checks and plan / gateway queue | 18% / 40% / 14% | 21% / 36% / 16% |
| Cost table, all / 50 SOL or more, bps | 0.135 / 0.237 | 0.130 / 0.229 |
| Direct move, all, bps | 0.073 (0.000 to 0.172) | 0.042 (-0.045 to 0.111) |
| Direct move, 50 SOL or more, bps | 0.095 (-0.095 to 0.287), 29 fills | 0.000, 26 fills |

- **The two runs cannot be told apart** (change of the 95% level: -36 to +23 ms). The gain measured at 25 fills a minute is not shown at 2 a minute.
- At this rate the queue is small, and the largest part is our own checks and plan (4.7 ms at the median), which neither change touches.
- The 95% level with both on, 43 ms, is inside 50, but its range reaches 52. Without them it is 58, with a range from 21 to 66.
- **By the table, 50 SOL or more still fails the 0.20 bps rule** in both. The direct move is lower and too uncertain at 26 to 29 fills. The two estimates disagree here too.
- No hedge waited behind its own order here either: F10D stands.

## Verdict on F10

| Question | Answer |
|---|---|
| Median within 20 ms | Yes, in every gateway run (10 to 12 ms) |
| 95% within 50 ms | No at 25 fills a minute (74 to 77 with the lane change). Not decided at 2 a minute (43, range 22 to 52) |
| F10C step one | Works under bursts, no harm seen at a normal rate |
| F10B | Shortens the loop's work, no gain in the hedge delay shown |
| F10C step two | Reported, not built |
| F10D | Nothing to build |

**Not run:** the full suite, G1 and G3 on this code (owner, 23 December). Run: 3,288 targeted tests passed and the one failure (generated SDK documents) fixed and rerun; v1_18 3-hour identity 26 of 26; G0 PASS on the uncommitted code.

## Added in this order

- New source files: none. New source classes: none.
- New function: `session._one_save_per_message`, the wrapper for the session's loop entries (one save per message); the OMS's own block cannot be opened around a whole message from inside the OMS.
- New switches, both off, in no profile: `oms.message_one_save`, `oms.hedge_lane_early`.
- New option of the existing harness: `scripts/stress_feed.py --burst-fill-share`.
- New test classes in the existing `tests/test_private_stream.py`: `OrderGatewayHedgeEarly`, `OneSavePerMessage`, `OneSavePerMessageOnTheLoop`; one test in `tests/test_core_hedge_scenarios.py` (off in every profile).

---

# F11. The commit of F10, switched off (24 December 2026)

| | |
|---|---|
| Core / outer commit | `7bc897a` / the commit that adds this section |
| Profile, switches | none: `oms.message_one_save` and `oms.hedge_lane_early` are OFF and in no profile |
| Host | the owner's Mac |

- Committed by path: the two switches, `--burst-fill-share`, their tests, the regenerated SDK documents and this file.
- Run on this code: 3,288 targeted tests and the v1_18 3-hour identity 26 of 26 (23 December); the closest tests again on 24 December (516 passed, 1 skipped); G0 PASS 32/0.
- Not run on this code before the commit: the full suite, G1 and G3. **Neither switch goes into a profile before they have passed.**

**Added in this order (F11):** none.

---

# F12. The restart fault (24 December 2026)

| | |
|---|---|
| Core / outer commit before | `7bc897a` / `9e871c3` (`oms.py` is the same in `264a310`) |
| Core / outer commit of the fix | `d4b3807` / the commit that adds this section |
| Profile, switches | no profile changed, no switch |
| Host, fill rate | the owner's Mac; scripted venues, no fill rate. No order left the machine |

## F12a. Reuse note (written before the code)

Searched: `RETRYING`, `_recover_hedge_state`, `_hedge_retry_due`, `reconcile_plan`, `_hedge_after_reject`, `retry_limit`, `max_retries` in `src/crypto_stat_arb`, `src/new_backtest` and `tests`.

**EXISTS**
- `OMS._recover_hedge_state` rebuilds each hedge chain from its last saved row (`HedgeLifecycle.restore`): state, quantity hedged, retries used, retry limit. A chain saved as RETRYING gets its retry timer back, due at once.
- `OMS.reconcile_account_after_restart` -> `reconcile_plan` -> `ingest_order_update` puts the venue's state of **every** order of the plan through the ordinary path again, also of orders whose end is on the disk already.
- `OMS._hedge_child_changed` decides what a hedge order's report means for its chain. `_hedge_after_reject` and `_hedge_after_query_not_found` decide on a retry or the unwind.
- The stop-at-every-point tests: `tests/test_private_stream.py`, `OneSavePerFill` and its three subclasses.

**States a restart may meet:** all of them. With an ended first hedge on the disk the chain can be SUBMITTED (the end is saved, the decision is not), PARTIALLY_FILLED or REJECTED (between the two rows of the decision), RETRYING (decided, the next hedge not sent), SUBMITTED again (the second hedge is out), or a finished state.

**Why RETRYING is entered twice:** `_hedge_child_changed` has no rule for a report that says again what was decided already. The restart repeats the first hedge's end, the chain is RETRYING, and `_hedge_after_reject` asks for RETRYING again. With one retry allowed the budget is used up, so nothing is asked for and nothing is raised: this is why the tests, which use one, did not show it.

**The same cause does more than raise** (all on the committed core `7bc897a`):
- The second hedge is on the disk: the repeated end of the **first** counts as the end of the second. A retry is used up for nothing, or, with no retry left, the chain goes to its unwind while the second hedge is out.
- **Without a restart:** the private stream repeats the end that the request's own reply gave. While the retry waits, the same error is raised and swallowed (`reducer_refused`). While the second hedge is out and unanswered for longer than the retry wait (250 ms), **a third order is sent and the position is over-hedged by it**. Needs the private streams and an answer that is slow to come (the gateway, or a lost answer). v1_20 does not set the gateway, and a session starts without private streams unless asked.

**CHANGE:** `OMS._hedge_child_changed`: the end of a hedge order is decided once. A report of an ended order changes nothing when the chain already waits for its retry, or when a later hedge of the chain was sent. A fill that such a report adds is still counted.

**NEW:** no source file, class or function. Tests go into the existing test files.

## F12b. Tests first

In `tests/test_private_stream.py`, class `OneSavePerFill`, so also in its three subclasses: with and without the gateway, `fill_one_save` off and on, and with the two F10 switches.

- **A stop at every point of part-filled hedges**, at 0, 1, 2 and 3 retries, one to three hedges filling in part (or finding nothing), restarted after 50 ms and after 30 s. After each restart: flat, no order id sent twice, everything booked once and equal to the venues, the plan closed, never more hedges than allowed, the retry count never lower than on the disk and exactly one per hedge sent after the first.
- **The second hedge is at the venue and the account does not list it yet:** no third hedge, no unwind beside it, no retry used.
- **The stream repeats a hedge's end** while the retry waits, and while the second hedge is out.
- **A repeat that adds a fill:** the next hedge is for what is left.

| Code | `test_private_stream.py` and `test_restart_resilience.py` |
|---|---|
| Before the fix | **872 failures** (stop points counted one by one), among them `RETRYING -> RETRYING`, retries used up for nothing, and the third order |
| With the fix | **0 failures** |
| Fix without "a later hedge was sent" | 378 failures |
| Fix without "the retry waits" | 338 failures |

"One hedge for the remainder" holds while a retry is left. With none left the remainder goes to the unwind, as before; the position is flat either way.

## F12c. The fix

`OMS._hedge_child_changed`, seven lines, no new function. A report of an **ended** hedge order that leaves the chain short of its exposure changes nothing when (1) the chain already waits for its retry, or (2) a later hedge of the chain was sent. If it adds a fill, `HEDGE_LATE_FILL` goes to the ledger and the next hedge is sent for what is left. A report that completes the hedge takes the old path. If the same late fill is told twice, it is counted and hedged once, but the `HEDGE_LATE_FILL` note is written twice (checked; a record only, no decision reads it).

**The exception (no switch). The owner's written yes: 25 December 2026 ("Yes, commit and push"):**
1. The old behaviour is an error at start, wrong use of the retry budget, or an order too many: nothing anyone could want to switch back to.
2. The rule acts only on a report of an ended hedge order whose end was decided already: after a restart, from a private stream, or from an answer to a query that comes after the order's own reply. The evidence is the tests. **No replay reaches the rule:** the 3-hour identity has one quote and no fill, and in the full day of G3 all 13 orders filled whole.
3. It applies to every profile, v1_20 included, without editing a profile. It covers the same fault in a running session, which goes beyond the restart named in the order.

## F12d. The general gap

**Done.** `pinned_hedge_settings` (in `tests/test_fill_triggered.py`) reads the pinned profiles from `GATES.md` and each profile's own `hedge_faults` block. 23 of the 24 pinned profiles share **four** different settings, all with two retries 250 ms apart; they differ in the carried-dust rules. `legacy_v0` is left out: its hedge never runs through the OMS.

- At all four settings: six classes of `test_private_stream.py`, eight of `test_restart_resilience.py`, and the restart and kill tests of `test_fill_triggered.py`, `test_core_hedge_scenarios.py` and `test_oms_amend.py`. At v1_20's settings: the three classes of the F10 switches. At the setting without carried dust: the restart in the middle of a split hedge (a split is refused together with carried dust).
- Left out: my four F12 tests, which set their own retries, and one test that is about a setting being off.
- One test was changed: `test_a_hedge_the_venue_did_not_fill_is_still_unwound_after_a_late_restart...` expected REJECTED to UNWINDING at once. With retries allowed the chain passes through RETRYING and ESCALATED; still no second hedge and one unwind, and the test now checks that count.
- Tried once and not kept: the whole classes these restart tests sit in, with `P10StopsPersistAndOperatorResets` (489 tests). 165 failed, all of three kinds: they expect an unwind at the first refusal (typed zero retries), they are about a setting being off or a split with carried dust, or the helper could not pass an argument (corrected). No fault of the code found.
- **All pass with the fix.** On the old code the *existing* test `test_a_stop_with_the_hedge_partly_filled_then_a_restart_hedges_the_rest_once` fails at every one of the four settings: with the profiles' own retry count the fault would have been found when the test was written.
- 1,080 first failures at the three settings with carried dust came from a stand-in of the tests whose argument name clashed with a name the dust rows use. Corrected in the tests; not a fault of the code.

**Other tests that type a value the candidate sets differently** (read from the test sources, literals only):

| Setting | v1_20 | Typed in tests |
|---|---|---|
| Retries (`HedgePolicy.retry_limit`) | 2 | **None by default:** `test_core_hedge_scenarios` 20 places, `test_fill_triggered` 22, `test_phase3` 8, `test_session_breaker` 2, `test_session_replay` 1. **1:** `test_oms_amend` 7, `test_fill_triggered` 8, `test_core_hedge_scenarios`, `test_ghost_hedge_ceiling`, `test_okx_demo_k3`, `test_perpetual_path`. **3 or 5:** `test_core_hedge_scenarios` 3, `test_fill_triggered` 2 |
| Wait before a retry | 250 ms | 10, 50, 100 ms, 5 s: `test_fill_triggered`, `test_core_hedge_scenarios`; 300 ms: `test_ghost_hedge_ceiling` |
| Retries in the old engine (`HedgeFaultConfig`) | 2 | 0: `test_wp6_risk_recovery` 6, `test_r12_breaker` 2, `test_perp_fault_presets` 2; 3: `test_execution_contract` |
| Unwind attempts | 3 | 1, 2 or 50: `test_oms`, `test_oms_unwind_alarm`, `test_execution_realism`, `test_core_hedge_scenarios`; 0: `test_restart_resilience` 2, `test_r12_breaker` |
| Unwind price band | 15 bps | 1, 10, 50: `test_r12_breaker`, `test_wp6_risk_recovery`, `test_oms` |
| Residual age limit | 5 s | 0 to 1 s: eight files, to make the limit act at once |
| Price cap slack | 5 bps | 1: `test_phase3` 3 |

Many of these are on purpose (the test is about that value). **The rows that are not are the 53 places with no retry at all** and the amend tests with one. The stop and restart tests among them now also run at the profiles' settings (above); the others are not changed. The switches v1_20 sets and these tests leave off (`unwind_maker_venue_first`, `unwind_leave_closable`, `size_aware` cap and others) have their own tests; the restart classes run without them, except `fill_one_save`.

## F12e. Gates

| Gate | Result |
|---|---|
| Closest tests (nine files) | 689 passed, 0 failed |
| The five changed test files | 1,571 passed, 0 failed |
| v1_18 3-hour identity | 26 of 26 files the same |
| **G1, the full suite** | **5,739 passed, 1 failed**, 4 skipped, 14 expected failures, 20 min 57 s |
| G3, v1_9 at 1 SOL over 29 October | 14 of 14 files the same |
| G0 | PASS, 32 passed, 0 failed (again after the core commit) |

- **The one failure of G1** is the check that `docs/sdk_capabilities.md` is current. The `hedge_faults.response` row now also names `test_fill_triggered.py`, which reads that block since F12d. The document was made again (one line changed) and its file then passed (19). The full suite was not run a second time.
- **After G1 only tests changed**, not the code: a description in `test_private_stream.py`, and the restart tests of three more files at the profiles' settings. The five files were run again (above).
- The suite is longer: 958 tests more than the last full run (4,800), most of them the classes at the profiles' settings.
- **This is also the full suite, G1 and G3 on the code that holds the two F10 switches, OFF.** It does not test a profile with a switch on; none sets one.

**Not tested:** a real venue; the restart after a hedge the venue *rejected* between "the order is saved" and "the retry is decided". The venue's list carries no reason for a refusal, so from reading the code it is treated as not to be retried and unwound: flat, but by the unwind.

## Added in this order (F12)

- New source files, classes, functions, switches: none.
- `docs/sdk_capabilities.md`: one line, made by its generator.
- New test helpers in `tests/test_fill_triggered.py`: `pinned_hedge_settings` (the pinned profiles' own settings, read and not typed) and `at_pinned_hedge_settings` (a test class, or some of its tests, again at each of them). Used at the end of five test files.
- New in `tests/test_private_stream.py`: four tests and the small helpers `part_fills`, `let_time_pass`, `chain_of`, `saved_chain`.

# F13. Status of the slow disk, the wait for the disk and the other files (29 December 2026)

| | |
|---|---|
| Core / outer commit | `d4b3807` / `13de3b0` |
| Profile, switches | none changed. The evidence: v1_20's rules on the replayed market, from F3, F7 and F8 of `../failed_save_18dec/RESULTS.md` (23 December) and the run files of F9 and F10 |
| Host, fill rate | live-speed hang tests: the owner's Mac. Save times: Tokyo, real disk, 2 to 26 fills a minute |

**No new run and no code.** Only the kept run files were read again. The journal's write path, the ledger file and the recorder are the same code as when F3, F7 and F8 were answered (checked: `1ba0685` to `d4b3807`).

| Question | Status | Result, in one line |
|---|---|---|
| **A save that blocks 0.5, 2 or 10 s** | **Tested. Not repaired** | Everything stands still for 0.65, 2.17 and 10.18 s: nothing is received, sent or cancelled. A fill stays unhedged for as long, then is hedged once. No alarm |
| **Is the wait for the disk needed?** | **Tested: yes** | If a hedge leaves unrecorded and the process stops, the restart hedges again, in all 24 cases: up to the whole fill open the other way |
| **Ledger file** | **Tested. Not repaired** | A write that fails can leave a fill **without a hedge and without an alarm** (seen: Bybit 2, Binance -1). A write that blocks freezes everything, as above |
| **Recorder** | **Tested. No repair needed for a short block** | It has its own thread: the loop goes on during 2 s. A failed write, or more than 30 s blocked, closes the session |
| **Financing journal** | **Failed write tested, blocked write only read from the code. Not repaired** | Funding booked while it can't write is right in the running session and lost at the next restart, without a warning |
| **All files on one full disk** | **Tested. Not repaired** | The ledger file fails first, so a fill can stay unhedged. The repair of 18 December covers only a journal that fails alone |

## The save of 0.8 s in F10: not the disk

**It was a memory clean-up.** It began 0.07 ms after the save began and took 787 of its 788 ms. The same holds for the other three saves over 50 ms (688, 260 and 176 ms).

| | F9 and F10 runs together |
|---|---|
| Saves, over about ten hours on Tokyo's disk | 262,405 |
| Saves over 50 ms as timed | 4, all of them clean-ups |
| Typical save, clean-up time taken out | 1.4 to 1.7 ms, by run |
| Slowest 1 in 100 | 2.5 to 3.7 ms, by run |
| **Longest time the disk itself took** | **30 ms** |

- **What the loop did in the 0.8 s: nothing.** No message was started. The save belonged to a book update that was placing a quote.
- **No hedge waited across any of the four.** That proves little: the simulated exchanges run in the same process, so they stood still too and could not send a fill.
- So a disk that hangs is a fault we have tested by force and **not seen** on Tokyo in these runs. The clean-up pauses happen in every run and grow (F14).

**What this means for the proposals**
- A writer beside the loop (F3's proposal, F16c) helps against a disk that hangs. **It does not help against a clean-up,** which stops every thread of the process.
- The ledger file is the open item with the worst result: a fill without a hedge and without an alarm.

## Added in this order (F13)

- Files, classes, functions, switches, tests: none.
- One line of the F10 section corrected (marked there).
