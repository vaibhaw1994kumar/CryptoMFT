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

---

# F14. Memory clean-up pauses (29 to 31 December; measured, nothing built)

**Python's memory clean-up stops the whole program, and the pause grows with the session: 0.07 s at the start, 1.7 s after 53 minutes, 4.4 s after 109 minutes (about 1 s of that last figure is our own test's).** One list causes it: every market message is kept in memory until the session ends. A switch that stops this already exists. It cuts the pause after an hour from about 1.6 s to 0.2 s. It is on in v1_21 and v1_22 and **off in v1_20**.

| | |
|---|---|
| Core / outer commit | `d4b3807` / `13de3b0` |
| Profile | the stress test's own set-up, gateway arrangement, both F10 switches off. No profile changed |
| Host | Tokyo, three runs side by side on separate processor cores, files **in memory** (the disk has no room for two hours) |
| Recording | the two-hour one, 7,300 s each, 8% of the prints fill a quote: 299 fills in the first run (2.5 a minute) |
| Runs | **keep**: as every run before. **drop**: the test's own records thrown away. **switch**: drop, plus `operations.paper_events_from_recording` |

**Reuse note.** EXISTS: `LivePaperSession._events_from_recording` (`paper_live.py`), the switch above, and the stress test. CHANGE: none. NEW: none in the repository; the measuring script stays outside it.

## A fault in our own test, found here

**From about 52 minutes on, the test itself disturbs the run.** When a book connection is rebuilt, the test re-reads the recording from its beginning, on the session's own loop. That blocks the loop for 0.35 s at 20 minutes and 1.3 s at 110. Beyond 0.5 s the other venue's book counts as stale, so it reconnects too, and the two take turns.

| | keep | drop | switch |
|---|---|---|---|
| Times a book was dropped | 503 | 579 | 807 |
| of these, caused by the turn before | 479 | 560 | 793 |
| **right after a clean-up** | **11** | **7** | **5** |
| after a real silence of Bybit, or a cause not traced | 13 | 12 | 9 |

- The test also keeps the unread messages of every old connection. Late in a run that adds about 1 s to each pause.
- **What it touches:** the later part of the two-hour runs of F9. "Pauses of 4 to 6 s after two hours" is too high by roughly a quarter, and their hundreds of reconnections are mostly the test's.
- **What it does not change:** F10's gateway runs of 23 and 45 minutes had 5 to 10 connections per venue, so no such chain. Each reconnection there still blocked the loop, by up to about 0.9 s near 45 minutes. The runs in today's arrangement had more (17 to 20 Binance, 49 to 60 Bybit in 23 minutes); why isn't traced.
- Real venues send a fresh book and don't re-read anything, so this can't happen in a live session.

## a. The full clean-ups

| Minutes into the run | keep | drop | switch |
|---|---|---|---|
| 0 to 5 | 67 to 184 ms | 65 to 156 ms | 67 ms |
| about 18 | 547 ms | 471 ms | 103 ms |
| about 35 | 1,080 ms | 969 ms | 153 ms |
| **about 53** | **1,659 ms** | **1,487 ms** | **196 ms** |
| about 109 (test's share about 1 s) | 4,438 ms | 4,155 ms (103 min) | 1,173 ms (nearly all the test's) |
| Objects walked at about 53 minutes | 3.1 million | 2.9 million | 0.11 million |
| Number, and total, in the first hour | 16, 8.5 s | 15, 7.4 s | 7, 0.9 s |

**Every full clean-up** (minute: length in ms, objects alive afterwards in millions; **\*** = a fill report was waiting; no answer and no hedge ever was):
- **keep:** 0: 67 (0.06) · 1: 89**\*** (0.12) · 2: 123 (0.19) · 3: 152 (0.26) · 5: 184 (0.32) · 6: 217 (0.39) · 7: 255 (0.49) · 9: 307 (0.60) · 12: 415 (0.74) · 15: 451 (0.91) · 18: 547 (1.12) · 23: 735 (1.38) · 29: 850 (1.69) · 35: 1,080 (2.08) · 43: 1,342 (2.56) · 53: 1,659 (3.15) · 64: 2,161 (3.86) · 77: 2,881 (4.75) · 89: 3,578 (5.83) · 109: 4,438**\*** (7.16)
- **drop** (fills not recorded): 0: 65 (0.06) · 1: 94 (0.13) · 3: 123 (0.21) · 4: 156 (0.28) · 5: 192 (0.35) · 7: 233 (0.44) · 9: 272 (0.55) · 11: 351 (0.68) · 14: 400 (0.84) · 18: 471 (1.03) · 23: 641 (1.28) · 28: 729 (1.57) · 34: 969 (1.93) · 42: 1,186 (2.38) · 52: 1,487 (2.93) · 63: 1,896 (3.60) · 73: 2,818 (4.44) · 87: 3,615 (5.46) · 103: 4,155 (6.71)
- **switch** (fills not recorded; from about 65 minutes nearly all the test's): 3: 67 (0.05) · 11: 85 (0.06) · 20: 103 (0.07) · 29: 133 (0.08) · 37: 153 (0.09) · 46: 163 (0.10) · 55: 196 (0.11) · 61: 209 (0.12) · 67: 263 (0.13) · 71: 388 (0.13) · 73: 452 (0.13) · 74: 525 (0.13) · 76: 595 (0.14) · 77: 689 (0.13) · 78: 851 (0.13) · 80: 807 (0.14) · 81: 842 (0.13) · 82: 1,094 (0.14) · 88: 964 (0.15) · 89: 1,226 (0.15) · 94: 1,069 (0.16) · 95: 1,006 (0.16) · 96: 1,001 (0.16) · 99: 1,150 (0.16) · 100: 1,093 (0.16) · 102: 1,172 (0.16) · 104: 1,157 (0.17) · 105: 1,119 (0.17) · 108: 1,213 (0.17) · 109: 1,173 (0.17) · 110: 1,291 (0.17) · 119: 1,276 (0.19)

About 0.44 ms for every 1,000 objects. The clean-ups **found almost nothing to free**: 5,300 to 7,000 objects per run in two hours.

**Was anything waiting?**

| | Pauses over 50 ms | With a fill report waiting | With an answer waiting | With a hedge asked but not sent |
|---|---|---|---|---|
| F10's runs | 133 | 16 (19 fills) | 5 | 0 |
| of these, the two at a realistic rate | 30 | 0 | 0 | 0 |
| **keep**, two hours | 20 | **2** (2 fills) | 0 | 0 |

- **The one bad case:** a fill at 109 minutes, and its hedge left after 6.07 s. **Our test's fault makes this figure too high:** 2.8 s was the rest of the clean-up (of whose 4.4 s about 1 s is the test's), 1.0 s the session's fixed wait before reconnecting, and **2.2 s the test re-reading its recording**. Without the test's part it would be roughly 3 s. The next largest wait in the run was 142 ms.
- Of the 15 hedges over 50 ms in this run, this is the only one a clean-up caused. **At a realistic rate the pauses set the worst case, not the 95% level.**
- The simulated exchanges stand still during a pause too, so live waits may be somewhat worse.

## b. What grows

**Objects by type, every 10 minutes, in thousands (keep / drop):**

| Minute | All | Lists | Price levels | Tuples | Dictionaries | Market messages |
|---|---|---|---|---|---|---|
| start | 60 / 60 | 6 / 6 | 4 / 4 | 7 / 7 | 6 / 6 | 0 / 0 |
| 10 | 636 / 612 | 253 / 253 | 197 / 197 | 70 / 45 | 53 / 53 | 24 / 24 |
| 20 | 1,202 / 1,142 | 495 / 489 | 389 / 384 | 130 / 83 | 100 / 98 | 47 / 47 |
| 30 | 1,792 / 1,706 | 750 / 743 | 594 / 588 | 191 / 120 | 145 / 143 | 70 / 70 |
| 40 | 2,379 / 2,270 | 1,003 / 996 | 795 / 790 | 252 / 159 | 191 / 189 | 93 / 93 |
| 50 | 2,944 / 2,813 | 1,245 / 1,238 | 989 / 983 | 313 / 196 | 235 / 233 | 117 / 117 |
| 60 | 3,592 / 3,435 | 1,526 / 1,518 | 1,217 / 1,210 | 378 / 237 | 284 / 282 | 141 / 141 |
| 70 | 4,274 / 4,223 | 1,831 / 1,891 | 1,477 / 1,544 | 432 / 265 | 324 / 315 | 162 / 159 |
| 80 | 5,034 / 5,041 | 2,179 / 2,278 | 1,787 / 1,894 | 480 / 293 | 358 / 348 | 180 / 177 |
| 90 | 5,884 / 5,837 | 2,564 / 2,652 | 2,119 / 2,224 | 540 / 327 | 405 / 386 | 202 / 197 |
| 100 | 6,565 / 6,498 | 2,859 / 2,949 | 2,358 / 2,463 | 608 / 369 | 457 / 440 | 228 / 222 |
| 110 | 7,272 / 7,109 | 3,180 / 3,228 | 2,636 / 2,695 | 658 / 405 | 494 / 483 | 247 / 243 |
| 120 | 7,907 / 7,699 | 3,455 / 3,491 | 2,859 / 2,904 | 719 / 443 | 544 / 535 | 269 / 267 |

Every other type stays below 12,000 objects.

**What holds them:**

| Kept in memory (**keep** run) | After 1 hour | After 2 hours | Objects after 2 hours | Bounded? |
|---|---|---|---|---|
| **Market messages** (`paper.events`) | 141,014 | 269,311 | **7,436,000, 94% of all** | only at 2,000,000 messages |
| The test's own list of messages | 141,002 | 269,060 | 273,000 | test only |
| Ledger events | 21,911 | 49,612 | 44,400 | no |
| Route records | 457 | 975 | 19,100 | at 200,000 records |
| Router's trace and results | 4,136 and 931 | 8,660 and 1,941 | 24,600 | no |
| Markouts waiting (price after a fill) | 1,708 | 3,850 | 7,700 | **meant to empty after 30 s, never did: see below** |
| Plans, signals, money ledger postings | 335, 415, 368 | 700, 954, 827 | 16,300 | no |
| Order journal's copies | 2,086 | 4,436 | 2,000 | the layer's limit is 200,000 |
| All other tables, named below | up to 1,000 each | up to 2,000 each | about 20,000 | only grew |
| Timing samples | up to 141,014 | 200,000 | 0: plain numbers, not walked | yes, at 100,000 or 200,000 |

**Every other list or table of the session that only grew:**
- **Order manager** (`oms`): `_pair_used`, `_chain_of_child`, `dispatch_measurements`, `_residual_event_last`, `hedge_records`, `_close_alloc`, `_hedge_specs`, `_chain_children`, `hedge_chains`, `_plan_of_order`, `_lineage_of`, `_live_seq`, `_pair_seq`, `_carried_places`, `_amend_seq`, `_fee_priced`, `_requery_orders`, `_close_pair_plans`, `_close_released`, `_order_liquidity`, `_chain_seq`, `_chain_first_result`, `risk.reservations`
- **Router and venue adapters:** `_requests_by_idempotency`, `_last_delivery_ts`, `_risk_reducing_requests`, and per venue `timings`, `_submits`, `requests`
- **Execution layer:** `_by_signal`, `_live`, `_child_cap`, `_child_intent`, `intent_of_origin`, `_serial`, `intents`, `fills`; its observer's `_by_order`, `_by_chain`, `_closed`, `_first_child`, `_admitted`, `_signal`, `_filled`, `_spec_price`
- **Ledger:** `_audit` (`id_counts` 49,572, `orders`, `fill_totals`, `fill_ids`), the four cumulative fill and fee tables, `economics._by_key`, `close_pair_ids`
- **Session:** `_reprice_states`, `_breaker_parents`, `_breaker_chains`, `private_stream._index`, `private_stream.first_fill_seen_ns`, `book_gate.suspension_intervals` (1,491, mostly the test's reconnections), `feed_health.transitions` (stops at 2,000). With the switch on also `_delivered_rows`: plain numbers, not walked

"Only grew" means it never shrank in 13 counts, one every 10 minutes. The limits in the table are read from the code; I did not read every table's code for a limit. Tables of 150 entries or fewer are not listed.

- **Does a long session bound it? In practice, no.** The limit of 2,000,000 messages is reached after about 15 hours. By then the list would hold about 14 GB and a pause would last about 24 s (estimate).
- **The test's own records are not the cause:** dropping them shortens the pause at 53 minutes by about 10%.
- **With the switch on,** everything else grows by about 66,000 objects an hour at this fill rate. The pause would pass 0.4 s after about 13 hours (estimate).

**A separate fault, seen here: in a paper session the markouts are never worked out.** v1_20 sets `markout_resolve: exact`, and only the replay carries that out (`session_replay.py`); `paper_live.py` has no such call. All 3,850 were still waiting after two hours. It touches records only, no order. Not repaired.

## c. Why a hedge is held after a long pause

1. The pause is longer than the 500 ms a book may be silent. **Before the test's own fault set in, every clean-up over about 500 ms in the keep and drop runs lost at least one book, and so did two shorter ones (415 and 451 ms).** With the switch on, none did.
2. The session drops the connection, waits a fixed 1 s, reconnects and asks for a new book. Each book was out for 1.2 to 2.0 s. **That is the pause, the fixed 1 s, and the test's own rebuild (0.35 s or more).** A live session has a real connection and snapshot instead of the rebuild.
3. A hedge that falls into this time is held. Seen for 18 hedges in ten earlier runs, usually sent after 1.0 to 1.8 s, and once here. The test's rebuild is inside those times too.

| Question | Answer |
|---|---|
| Were the messages still in the connection? | **Yes: 4 to 62 of them,** each time |
| Was the new book needed? | **Not to be correct.** The waiting messages were complete and in order. The session judges silence by the clock before it reads what has arrived |
| What does `oms.hedge_lag_cap` do? | **Nothing here.** It is in no profile, and it only acts when the book still counts as valid. It can't free a hedge held for a stale book |

Reading the waiting messages first would avoid the 1 to 2 s. That changes when a book counts as stale, so it is a separate decision and not part of this order.

## d. Proposals (none built)

| | What it would do | Memory | What can go wrong |
|---|---|---|---|
| **1. Stop keeping the messages** | **Pause at 53 minutes 1.6 s to 0.2 s; first hour's total 8.5 s to 0.9 s.** No book lost to a clean-up in the first hour | at two hours 2.9 GB to 1.0 GB | Needs the recorder's files. If recording fails, the end-of-session files miss those messages, and the session counts them. At the end everything is read back: **the peak was the same 3.4 GB**, and pauses of up to 3.4 s came then, after trading had stopped |
| 2. Set the start-up objects aside | 20 to 30 ms per pause, the same at any time | none | The end of the session already uses the same mechanism and would undo it |
| **3. A full clean-up only when nothing waits** | Removes the remaining 0.1 to 0.2 s from the path of a hedge | slightly more: only 5,000 to 7,000 objects in two hours needed it | A session that is never idle must still clean up at a limit. A fill can arrive just after it starts. **Without proposal 1 it only delays a pause of several seconds** |
| 4. Fewer short-lived objects on the fill path | about 0.2 ms per hedge on average, 2.8 ms at most | none | Many small changes in the most delicate code, for almost nothing |

**Recommendation: 1, then 3. Not 2 or 4.**
- Proposal 1 needs no code. In v1_20 it needs the owner's exception and a new pin.
- For sessions of more than about half a day, the ledger events and route records would also have to leave memory. That is later work.

## Before F15 can run

| Obstacle | What it needs |
|---|---|
| **The test's fault above** would spoil everything after 52 minutes | A small repair in `scripts/stress_feed.py` (test code only): prepare the recorded books before the start, and let go of old connections |
| **Disk:** a two-hour run needs about 2.9 GB and stops below 2 GB free; 4.1 GB is free | About 1.5 GB more on Tokyo, for one run at a time |

## Not covered

- One run per arrangement, on one recording. The runs shared the machine, and their files were in memory, so their hedge times are not a disk result.
- The switch's pauses after about 60 minutes can't be read directly, because the test's share hides them.
- No live venue. No tests, identity run or gate: no code changed.

## Added in this order (F14)

- Files, classes, functions, switches, tests in the repository: none.

---

# F15, preparation. The stress test repaired (31 December; test code only)

**Reuse note (written before the code).**
- **EXISTS:** `burst_run` in `scripts/stress_feed.py`: its inner `book_at` (folds the recording from its beginning at every reconnection) and `paced` (copies the rest of the stream for every connection); `_fold`; `recorded_window`. Searched `scripts/`, `tests/` and `src/` for `book_at`, `PacedSocket`, `burst_run`: no other user of them.
- **CHANGE:** `book_at` starts from the nearest book prepared before the run, not from the beginning. `paced` cuts a connection's lists down to what it handed over, once the next connection of that stream opens. The test's list of finished frames holds the connection's number, not the connection.
- **NEW:** one function, `book_marks`, in the same file: the recorded books, one a minute, prepared before the start. Nothing existing keeps a book at more than one time. `book_at` moves out of `burst_run`, so that it can be tested. No new file, class or switch; nothing in `src/` changes.
- Added while writing the tests: `PacedSocket.let_go`, a method on the existing class, which does the cutting down.

**The stress test no longer disturbs a long run through its reconnections. Rebuilding a book takes 3 to 8 ms at any point of the recording; before, it took longer the later it came (0.15 s at 22 minutes on the Mac, 1.3 s at 110 on Tokyo).**

| | |
|---|---|
| Core / outer commit | `d4b3807` / `a750d22` plus this change |
| Profile, switches | v1_20 with F14's trading settings and gateway arrangement, both F10 switches off. No profile changed |
| Host, recording | Mac, `run2` (8 November), 22 minutes for the books, 110 s for the two runs |
| Fill rate | every print through a quote fills it: 66 and 64 fills in 110 s. Mechanics only, not a hedge-time result |

| Check | Before | After |
|---|---|---|
| Same book and same next message, at 30 times on each venue | | **60 of 60** |
| Time to rebuild a book, Binance / Bybit, longest of the 30 | 128 / 152 ms | **7.7 / 8.1 ms** |
| Four forced cuts of both book connections: connections | 5 / 5 | 5 / 5 |
| Books right at the check points | 17 of 17 | 17 of 17 |
| Fills hedged exactly | 64 of 64 | 66 of 66 |
| Messages the test still holds for its connections | 51,045 | 22,795 |

- **Preparing** the books takes about 0.3 s for 22 minutes, before the session starts. It holds one book a minute.
- **One more difference:** at the very end of a recording the old code handed the last message over a second time. The new code doesn't.
- **Tests:** two new ones, both failed on the old code. `tests/test_phase3.py` passes in full.

**Tokyo disk, 31 December (owner: "Go for Tokyo disk clean up").** 17 unpacked `code/` folders in old run folders deleted, each compared with the `code.tgz` beside it just before: same files, none extra. The archives, results and recordings stay. Free space 4.1 to **5.6 GB**; a two-hour run needs about 2.9 GB and stops below 2.

**Not covered:** no two-hour run with the repaired test yet, so its remaining share of the clean-up pauses isn't measured. F15's first run shows it. No identity run, G1 or G3: nothing in `src/` changed.

## Added in this order (F15, preparation)

- **Functions:** `book_marks` (books prepared before the start) and `PacedSocket.let_go` (a replaced connection keeps only what it handed over). `book_at` moved out of `burst_run`.
- **Tests:** `test_a_rebuilt_book_is_the_same_from_a_prepared_mark_and_reads_at_most_a_minute`, `test_an_old_connection_keeps_only_what_it_handed_over_and_the_checks_read_the_same`.
- **Files, classes, switches:** none.

---

# F15. Longer runs at a realistic fill rate (31 December 2026)

**At 3 to 4 fills a minute on Tokyo the median hedge leaves in 11 ms, within the 20 ms check. "95% within 50 ms" is NOT DECIDED over both days: 60 ms with the switches off (560 fills, range 49 to 67) and 47 ms with `oms.hedge_lane_early` (531 fills, range 36 to 57). On day A alone, with the switches off, it is NOT MET.**

**Reuse note.** EXISTS: the repaired stress test; F10's outside timers and tables (`f10.py`, `show.py`, `ci.py`, outside the repository). CHANGE: none. NEW: none in the repository.

| | |
|---|---|
| Core / outer commit | `d4b3807` / `b08fae5` |
| Profile | v1_20 with F10's trading settings and gateway arrangement, 8% of the prints through a quote fill it. No profile changed |
| Host | Tokyo, files on the real disk, a separate copy of the code, one run at a time |
| Day A | 2 December, 19:32 to 21:34 UTC: the two-hour recording (491,000 messages in the window, estimate) |
| Day B | 3 December, 05:52 to 06:42 UTC, 50 minutes: no silence over 0.4 s on either venue, no reconnection. About twice as busy as day A, so two hours of it would not fit the disk. 2% of the prints fill a quote (8% gave 10.8 fills a minute in a five-minute trial). Rejected: 3 December from 00:00 UTC (the recorder stalled, both venues silent together 254 times) and 2 December from 22:43 UTC (68 or more silences over 0.5 s in any two hours) |
| Runs, in this order | A with both F10 switches off; A with `oms.hedge_lane_early`; then the same two on B, if a usable day exists |

## Day A: two hours, 2 December

Fill report received to request leaves. Every hedge sent once and exact, every check passed, our books the same as the venue's.

| | Both switches off | `oms.hedge_lane_early` on |
|---|---|---|
| Fills, all hedged | 353 (2.9 a minute) | 333 (2.7 a minute) |
| Median | 11.4 ms | 11.0 ms |
| 95% level (range) | 60.5 ms (53 to 96) | 55.2 ms (39 to 87) |
| 99% level | 118 ms | 132 ms |
| Largest | 207 ms | **1,637 ms** |
| Over 50 ms (range) | 30 = 8.5% (5.8 to 11.9%) | 19 = 5.7% (3.5 to 8.8%) |
| Cost table, all / 50 SOL or more | 0.154 / 0.267 bps | 0.147 / 0.256 bps |
| Direct move, all (range) | 0.086 bps (0.034 to 0.142) | 0.066 bps (-0.005 to 0.122) |
| Direct move, 50 SOL or more (range) | 0.061 bps (0.000 to 0.132), 114 fills | 0.038 bps (-0.129 to 0.158), 111 fills |

- **The switch's effect is not shown on day A.** Paired by market minute, the 95% level changes by -27 to +10 ms and the cost by -0.017 to +0.004 bps: both ranges contain zero.
- **The two cost estimates disagree**, most for large trades: 0.26 to 0.27 bps by the table, 0.04 to 0.06 by the direct move, whose range contains or touches zero. By the table the limit of 0.20 bps is kept for all trades and not for 50 SOL or more.

**What the slowest 5% waited for** (18 and 17 hedges, by their largest wait):

| | Off | On |
|---|---|---|
| Waiting for another hedge to finish | 14 | 11 |
| Report waiting for the loop | 3 | 2 |
| Memory clean-up pause | 0 | 2 |
| Checks and plan | 0 | 1 |
| Fill found by asking the venue; its parts are not separable | 1 | 1 |

- **The slow hedges come from fills close together.** About one fill in four has another within 0.2 s. Fills on their own: median 10.9 and 10.6 ms, 95% level **27 and 30 ms**. 36 hedges in each run waited in the queue for more than 1 ms.
- The save and the start of the worker were never the largest wait.

**Memory clean-ups over 50 ms, by quarter of the run** (number, longest):

| | 1st | 2nd | 3rd | 4th |
|---|---|---|---|---|
| Off | 13, 0.75 s | 4, 1.56 s | 2, 2.31 s | 1, 2.81 s |
| On | 13, 0.74 s | 4, 1.61 s | 2, 2.36 s | 1, 2.88 s |

They get rarer and longer. Together they take 0.27% of the time and hit 2 of the 686 hedges: one waited 1.6 s, one 118 ms. The 4 to 6 s of F9 came partly from the old stress test.

**Verdict, day A: the median is within 20 ms. "95% within 50 ms" is NOT MET with the switches off (353 fills; the whole range is above 50 ms) and NOT DECIDED with `oms.hedge_lane_early` (333 fills; the range runs from 39 to 87 ms).**

## Day B: 50 minutes, 3 December, about twice as busy

Every hedge sent once and exact, every check passed, our books the same as the venue's.

| | Both switches off | `oms.hedge_lane_early` on |
|---|---|---|
| Fills, all hedged | 207 (4.1 a minute) | 198 (4.0 a minute) |
| Median | 11.6 ms | 11.5 ms |
| 95% level (range) | 49.4 ms (31 to 78) | 32.3 ms (27 to 57) |
| 99% level / largest | 118 / 153 ms | 153 / 167 ms |
| Over 50 ms (range) | 10 = 4.8% (2.3 to 8.7%) | 4 = 2.0% (0.6 to 5.1%) |
| Cost table, all / 50 SOL or more | 0.144 / 0.252 bps | 0.141 / 0.247 bps |
| Direct move, all (range) | 0.241 bps (0.144 to 0.341) | 0.148 bps (0.062 to 0.225) |
| Direct move, 50 SOL or more (range) | 0.210 bps (0.074 to 0.344), 91 fills | 0.174 bps (0.079 to 0.273), 76 fills |

- **Slowest 5%, by largest wait** (11 and 10 hedges). Off: 9 waited for another hedge, 2 were found by asking the venue. On: 4 waited for another hedge, 4 for the loop, 2 for a clean-up pause.
- Fills on their own (181 and 171): 95% level 26 ms in both.
- **Clean-ups over 50 ms, by quarter** (number, longest). Off: 14, 0.86 s · 3, 1.51 s · 2, 2.26 s · 1, 2.82 s. On: 14, 0.86 s · 3, 1.52 s · 2, 2.23 s · 1, 2.71 s. The pause reaches 2.8 s in 50 minutes here, against two hours on day A: **it grows with the number of messages, not with time.** Together 0.52% of the time; they hit 2 of 405 hedges, by 138 ms.
- A book was dropped 20 and 21 times.

## Both days together

| | Both switches off | `oms.hedge_lane_early` on |
|---|---|---|
| Fills | 560 | 531 |
| Median | 11.4 ms | 11.1 ms |
| 95% level (range) | 60.0 ms (49.4 to 67.2) | 47.4 ms (36.0 to 57.0) |
| Over 50 ms (range) | 40 = 7.1% (4.7 to 9.7%) | 23 = 4.3% (2.1 to 6.8%) |
| 99% level / largest | 119 / 207 ms | 132 / 1,637 ms |
| Cost table, all / 50 SOL or more | 0.149 / 0.260 bps | 0.144 / 0.252 bps |

**Paired by market minute, `oms.hedge_lane_early` changes** the 95% level by -25 to +0.2 ms, the share over 50 ms by -5.9 to +0.3 points and the cost by -0.014 to +0.003 bps. All three point the right way and all three still contain zero: a gain is likely, not shown.

**Verdict**

| 95% within 50 ms | Day A | Day B | Together |
|---|---|---|---|
| Both switches off | **NOT MET** (353 fills) | NOT DECIDED (207) | **NOT DECIDED**, more likely not met (560) |
| `oms.hedge_lane_early` | NOT DECIDED (333) | NOT DECIDED (198) | **NOT DECIDED**, more likely met (531) |

- The median is within 20 ms in every run.
- **By cost, the owner's rule (0.20 bps):** by the table, kept for all trades and not for 50 SOL or more, on both days. **The two estimates disagree, and not in the same direction:** the direct move is below the table on day A. On day B it is above it for all trades with the switches off (0.24 against 0.14) and below it for 50 SOL or more.
- **What would shorten the tail:** hedges waiting for each other are still the largest part of it. F16b step 1 (no fee read) shortens that wait; its timed run on Tokyo is queued.

**Limits.** Simulated venues: no order left the host. One run per cell. The runs of a day share the market but not the fills (131 hedges of day A fall at the same moment). Day B is 50 minutes, not two hours, and at 4 fills a minute, not 2. In the first four minutes of the first run I read recording files on the same host. F16b step 1 and F16a are not in these runs.

## Added in this order (F15)
- Files, classes, functions, switches, tests in the repository: none.

---

# F16. Three reports, nothing built (31 December 2026)

**By cost, which is the owner's rule, writing the records after the send (a) gains most: 2.6 ms off every hedge. The fee read behind every Binance hedge (b) is not needed: nothing in our books uses what it brings. Leaving it out is the smallest change and mainly shortens the slowest 5%. Moving the save off the loop (c) is a large change; not recommended now.**

| | |
|---|---|
| Core / outer commit | `d4b3807` / `b08fae5`. No code changed |
| Profile, switches | Traces of F10 (23 December): v1_20 with F10's trading settings and gateway arrangement. "Both on" = `oms.message_one_save` and `oms.hedge_lane_early` |
| Host, venues | Tokyo, real disk. Recorded market data, **simulated venues** |
| Fill rate | 24.7 to 26.4 fills a minute (589, 577 and 583 fills), and about 2 a minute (94 and 99 fills) |
| Kind of number | **Every gain here is an estimate**: the same hedges at the same moments, with one part left out. Not a run |

**Reuse note.** EXISTS: F10's traces, part timers and lane model (`show.py`, `whatif.py`, `direct50.py`, outside the repository); proposals 2 to 4 of `HEDGE_PATH_14DEC.md`. CHANGE: none. NEW: none in the repository. What each proposal would reuse is stated with it.

## The three side by side (estimates)

Fill report received to request leaves, ms. "3 in front" = median of the hedges with three or more other fills in front (15 hedges with both off, 19 with both on; none at 2 a minute).

| | 25 a minute, both off: median / 95% / 3 in front | 25 a minute, both on | 2 a minute, both off: median / 95% | 2 a minute, both on |
|---|---|---|---|---|
| As it is | 11.4 / 118 / 186 | 11.3 / 76 / 112 | 10.2 / 58 | 10.4 / 43 |
| **a.** Records after the send | 8.7 / 115 / 183 | 8.6 / 74 / 109 | 7.8 / 55 | 7.8 / 41 |
| **b.** No fee read in the lane | 11.4 / 101 / 167 | 11.3 / 57 / 79 | 10.2 / 47 | 10.4 / 32 |
| **a and b** | 8.7 / 97 / 164 | 8.6 / 55 / 76 | 7.8 / 45 | 7.8 / 29 |
| **c.** Save off the loop, **at best** | 11.4 / 88 / 139 | 11.3 / 65 / 96 | 10.3 / 38 | 10.3 / 39 |

**The delay cost, both estimates, bps (all trades / 50 SOL or more)**

| | Cost table, 25 a minute, both off | Both on | Cost table, 2 a minute, both off | Both on | Direct move, 25 a minute, both off | Both on |
|---|---|---|---|---|---|---|
| As it is | 0.178 / 0.303 | 0.158 / 0.274 | 0.135 / 0.236 | 0.129 / 0.227 | 0.096 / 0.074 | 0.089 / 0.043 |
| a | 0.157 / 0.267 | 0.137 / 0.237 | 0.113 / 0.197 | 0.107 / 0.188 | 0.089 / 0.074 | 0.072 / 0.043 |
| b | 0.173 / 0.296 | 0.150 / 0.262 | 0.133 / 0.233 | 0.124 / 0.219 | 0.092 / 0.074 | 0.087 / 0.043 |
| a and b | 0.152 / 0.259 | 0.128 / 0.224 | 0.111 / 0.194 | 0.101 / 0.179 | 0.085 / 0.074 | 0.070 / 0.043 |
| c, at best | 0.165 / 0.284 | 0.154 / 0.267 | 0.130 / 0.229 | 0.127 / 0.224 | not worked out | not worked out |

(Row c starts from the measured runs, the others from the lane model. Differences of 0.1 ms between them mean nothing.)

- **The two estimates disagree.** The table says 50 SOL or more costs most and gains most. The direct move of Binance's last trade shows no change for those trades with any option, and its ranges (for example 0.053 to 0.154 for all trades) are wider than every difference here.
- **By the table, a gains most of the single changes in all four setups**: it shortens every hedge, b and c only those that wait. For all trades the direct move leans the same way, inside its ranges.
- By the table, 50 SOL or more comes under the owner's 0.20 bps at 2 fills a minute with **a**: narrowly, on 94 and 99 fills. At 25 a minute no option does.
- The median is inside 20 ms already. The 95% level at 25 fills a minute stays over 50 ms, with 55 as the best estimate.

## a. Records after the send

**Which parts are records**, measured on 478 hedges with part timers:

| Part | Median / 95% / 99% ms | Can it move? |
|---|---|---|
| The two cost records (full-book cost, cost estimate) | 1.09 / 1.67 / 2.09 | Yes. Includes the small step of opening the hedge chain, which stays, so slightly too high |
| The shadow route and the venue state it reads | 0.80 / 1.43 / 2.57 | Yes |
| Ledger and intent rows to their files | 0.61 / 0.89 / 7.44 | The write to the file, yes. The row in memory, no |
| **Together** | **2.57 / 3.84 / 9.66** | |

**Two corrections to the list of 14 December:**
- **"Plan economics" (0.28 ms) can't move as a whole.** It also sets the plan's open quantity, which the risk checks before the send read. Only its profit figures are records.
- **A ledger row stays where it is in memory.** The circuit breaker counts failed hedges from those rows, in order. Only the write to the file can wait. The function that writes the file also starts the incident capture, which has to stay where it is.

**Can the inputs be kept before the send and the record written after it, in the same message?** Yes.
- **With the gateway:** the hand-over returns at once and no market message is handled in between, so the books are still the same. To be kept before: the room left in the rate limit, the state of the hedge chain, and the count of earlier results.
- **Without the gateway (v1_20 today):** the hand-over includes the venue's answer. By then our fill is booked, the position has changed and our own take is out of the book. Both books' levels, the positions and the counts must be copied first. That copy is not timed; it comes off the gain.
- **Not possible** with `plan_choice: enforce`: the cost record then sets the hedge's price limit and is a decision. With `oms.hedge_lag_cap` the book can change inside the message, so the books must be copied there too. Both are off in every profile.
- The rows get a later place and number in the ledger. The route records stay chained in the same order. No decision reads either.

**What is lost if the process stops in between:** that hedge's cost record, and the rows not yet written to the files. The order itself is safe: its journal rows are on the disk before the send, and a restart rebuilds money and positions from the journal, not from these files. The route records are kept in memory until the end of the session today, so a stop loses them already.

**The gain:** 2.6 ms at the median, and about the same, 2 to 3 ms, for a fill behind three others. The loop does the same work in total, so nobody behind is taken up sooner. **One more reason for it:** an error inside the cost record stops the hedge today (from the code; not tested). After the send it could not.

**If built:** EXISTS `_hedge_open_chain`, `_shadow_route`, `route_inputs`, `_ledger_row`, `_intent_row`. CHANGE: split each into "keep the inputs" and "write", and write after the hand-over, also when the hand-over raises. NEW: no file or class; one switch. No check, reservation or journal row moves.

## b. The fee read

**Why it is there.** Binance's answer to an order carries no commission and does not say maker or taker (documentation below). So the transport sends the order, reads the account's trades (`/fapi/v1/userTrades`), and only then hands the answer back. The hedge lane is held for both trips.

**What becomes of it, from the code:**
- **Maker or taker:** used to choose the fee rate. A hedge is an IOC order, which can only be a taker. Since 8 December the order manager derives that by itself (`LIQUIDITY_FROM_IOC`).
- **The commission and its asset:** stored in the answer's raw text. **Nothing reads them**, except one test. The fee in our books comes from our own fee table.
- **It can also do harm:** if the read times out or gets a server error, the whole call counts as unanswered, although the order's answer was already here. The hedge then waits for the stream or for a question to the venue (from the code; not tested).

**Does the private stream carry it?**

| Venue | Documentation | Read on 31 December |
|---|---|---|
| Binance, `ORDER_TRADE_UPDATE` | Yes: `n` commission, `N` its asset, `t` trade id, `l` last filled, `z` filled in total, `m` maker. Page last changed 30 December 2026 | Official page, opened in a browser |
| Binance, `TRADE_LITE` | No commission field. Described as faster, with fewer fields | The same page |
| Binance, answer to a new order | No commission field in the listed answer | Official page |
| Binance, `userTrades` | `commission`, `commissionAsset`; costs 5 request weight per call | Official page |
| Bybit, private order topic | `cumFeeDetail`, the order's total fee per currency; `cumExecFee` is deprecated for linear contracts | Official page |
| OKX | **Not read:** the site did not answer, four tries | |

- **Per trade or in total?** The Binance page lists `n` beside the last fill and does not say. Our code takes it as per trade: assumed, to be confirmed on testnet.
- To use it, the amounts are added up per trade id, so that a repeated message counts once, and taken only when the trades add up to the filled total. Our parser reads this message today and leaves `n` and `N` out.
- With fees paid in BNB the asset is not USDT; `normalise_venue_fee` already keeps such a fee apart.

**What the lane gains:** one of its two trips. In the traces the order takes 8.5 ms and the fee read 6.0 ms at the median (6.9 at 2 fills a minute). The venues are simulated, so Binance's real time will differ. A hedge that waits for nobody gains nothing. The 95% level falls by 17 to 19 ms at 25 fills a minute.

**If built, two separate steps:**
1. **No fee read for IOC orders** in the Binance futures transport. EXISTS `_with_fills`, `LIQUIDITY_FROM_IOC`. CHANGE: one condition, behind a switch. NEW: none. Resting orders and questions keep the read. The fee in the books stays the same; only the note on its source changes.
2. **The real commission from the stream**, to compare with our fee table. EXISTS `parse_binance`, `normalise_venue_fee`. This adds a check we don't have today, and needs a testnet run to confirm the field.

## c. The save off the loop

**What it takes.** Today the loop writes the journal itself: about 1.5 ms a step, 1.7 ms with both switches on. In the proposal a single writer thread does it:

1. The loop makes the rows **and their text** (0.27 ms, stays on the loop: a plan can change while the writer works), numbers them and gives them to the writer.
2. The writer writes everything that waits in one step, in order, and reports "on the disk up to number N".
3. A request is handed over only when N has reached the last row made before it. Requests leave in their order. A cancel would not wait: that is **new**. Today a cancel writes the waiting rows first, and leaves without them only when the write fails or the journal is already down.

**One writer, rows in order:** holds if everything that uses the journal's connection goes through the writer. That includes the financing journal, which shares the connection, the saved stops (kill switch, breaker), and every read, which first waits for the writer to be empty. The database connection belongs to one thread, so it moves there as a whole.

**What the loop may do meanwhile**

| Allowed | Not allowed |
|---|---|
| Read market data and fill reports, book fills, make the next decisions and rows | Hand over any order or amend whose rows are not confirmed |
| Send cancels, and act on a kill switch or breaker stop at once: a failed or late save never holds the stop itself, as today | Send new risk after such a stop |
| Prepare the next hedge | Take new risk after a failed save: the repair of 18 December, now started by the writer's message |

- **A new state is needed:** an order that is decided, reserved and waiting for its save. A cancel-all must be able to take it back, the reservation has to hold it, and it should be checked against the book again before it leaves. Today decision, save and hand-over can't be interrupted.

**What a stop in between leaves**

| The process stops | On the disk | At the restart |
|---|---|---|
| Before the save is done | Neither the fill nor the hedge. The hedge was not sent | As today: the venue is asked about the quote, the fill is found and hedged once |
| After the save, before the hand-over | The hedge, never sent | As today: the venue is asked and does not know it. This window grows by the way back to the loop |
| While other messages were handled meanwhile | Their rows are missing too | Nothing of them had left, except cancels. The ledger file can be ahead of the journal, as it can today for a moment, but for longer and by more messages |

**What it would gain.** The hedge itself does not get faster: it waits for its own save either way (1.8 ms at the median) and for two hand-overs between threads. Only those behind it gain. The table's row **c** takes away every save that stood in front of a hedge, so it is an upper limit. Saves are 12% of the loop's busy time at 25 fills a minute, and 4% with `message_one_save`, which already takes most of the save time (F10 did not show that this shortens the hedge delay).

**If built:** EXISTS `ParentPlanStore.together`, `flush`, `_save_held`, `_journal_failed`, and the gateway's way of reporting back to the loop. CHANGE: the store, every hand-over, every read, the financing journal. NEW: a writer and the waiting state, probably a class, which needs the owner's yes. All tests with stops and failed saves would have to run again in both ways.

## Recommendation

1. **a** gains most by cost, and an error in a record can no longer hold a hedge. It is a medium-sized change.
2. **b, step 1** gains less by cost and more at the 95% level (76 to 57 ms at 25 fills a minute with both F10 switches on). It is one condition, so it can be built first for that reason alone.
3. **c** not now: the largest change, in the part that protects us at a restart, for less than **a** by cost even at best.

**Suggested: b step 1, then a, each behind its own switch and measured alone.** F15's longer runs show how often hedges wait for each other at a normal rate.

## Not covered

- No run, no code, no tests. Gains don't simply add up, and **c** together with a and b was not estimated.
- "3 in front" rests on only 15 and 19 hedges.
- The direct move was not worked out for the runs at 2 fills a minute.
- The part sizes come from one run with timers and are drawn at random for the others.
- The time to copy the books for **a** without the gateway.
- Setups without the gateway: the estimates are all with it, and v1_20 today has none. There the fee read holds the whole loop, not only the lane.

## Added in this order (F16)

- Files, classes, functions, switches, tests in the repository: none.

---

# F16b, step 1. No fee read after an IOC order (31 December 2026; built, OFF)

**Reuse note (written before the code).**
- **EXISTS:** `BinanceFuturesTestnetTransport._with_fills` (sends the fee read) and its two callers, `submit` and `query`; `OMS._price_fills` with the mark `LIQUIDITY_FROM_IOC` (8 December); the way `operations.fee_normaliser` goes from the profile to the connection (`environment_testnet_adapters`, `build_testnet_adapters`). Searched `src/`, `scripts/`, `tests/` for `_with_fills`, `_fill_details`, `userTrades`, `venue_commission`, `fee_normaliser`.
- **CHANGE:** `submit` leaves the read out when the switch is on and the order is IOC and not post-only. The switch, `operations.skip_ioc_fee_read`, takes the same way as `fee_normaliser`. The stress test passes it on, so that it can be measured. Absent = off, in no profile.
- **NEW:** none. No function, class or file; one switch.
- Not touched: resting orders, FOK orders (the order manager derives the taker side for IOC only), questions to the venue, Bybit, OKX, the read of the account at a restart.

| | |
|---|---|
| Core commit | the one named "Order F16b, step 1", on top of `d4b3807` |
| Outer commit | the one that holds this section, on top of `49d96c8` |
| Switch | `operations.skip_ioc_fee_read`: absent = off, in no profile. Must be true or false, anything else is refused at the start |
| Profile, host, fill rate | v1_20 for the off and on runs, on the Mac, about 36 hedges a minute |

**What it does.** With the switch on, a Binance USD-M order that is IOC and not post-only sends one request instead of two: the order, and no question for the fee afterwards. The hedge lane is free one round trip sooner.

**What the tests show** (seen failing first, for want of the switch):
- The reports of the order are the same but for the maker/taker word and the commission, for an order filled in full and in part.
- From the maker's fill to the books: quantity, price, fee, fee rate, positions and profit are the same, on and off. One field differs: the fee's source ends with `LIQUIDITY_FROM_IOC`, which the economics gate does not count as a fallback.
- **One fault less.** Today, when the venue has answered "filled" and the fee read then times out or cannot be read, that answer is lost and the hedge stays unanswered until it is asked for again. With the switch on there is no such read.
- Kept as before: post-only, GTC and FOK orders, and questions to the venue. A maker fill found by a question leaves nothing behind for the next hedge on the same connection.

**The same 110-second burst, off and on** (recorded data, stand-in venues, no order left the Mac):

| | Off | On |
|---|---|---|
| Hedges, exact | 66 of 66 | 66 of 66 |
| Binance orders sent | 66 | 66 |
| Binance fee reads | 68 | 2 (not from an order: the account questions of the run) |
| Our books against the venue's | no difference | no difference |
| Repeated order updates ignored | 6 | 26 |

The last row is the answer and the private message arriving in another order; both are booked once.

**Not a speed result.** The gain is still F16's estimate, from a model: 95% level 76 to 57 ms at 25 fills a minute and 43 to 32 at 2 a minute. A timed Tokyo run has to wait for F15 to end and needs the owner's yes.

**What is given up with the switch on.** The venue's own taker word and commission are no longer read for an IOC order as it is sent. The fee booked is the schedule's taker rate, as today. The true commission from the private message is step 2 (needs a testnet run).

**Checks**

| Check | Result |
|---|---|
| Eleven closest test files | 1,722 passed, 1 failed: the generated SDK documents were out of date. Made again (one new line, two changed lines and the row count); that file then passed, 19 |
| Seven more files (profiles, schema, phase 3, session replay) | 637 passed, 1 skipped |
| v1_18 3-hour identity | 26 of 26 files the same |
| G0 | PASS, 32 passed, 0 failed |
| Full suite, G1, G3 | not run |
| A real venue | not tested |

## Timed on Tokyo (31 December; the owner: "time the fee read switch on Tokyo after F15")

**The reply of a Binance hedge is back about 7 ms sooner, but the hedge delay itself doesn't measurably change: the 95% level can't be told apart.** Same market off and on, in turn (off, on, on, off), then two hours each. Recorded market, stand-in venues, v1_20's rules with F11's settings; no order left the host. Every hedge sent once and exact, every check passed, our books the same as the venue's.

| | Busy, off | Busy, on | Two hours, off | Two hours, on |
|---|---|---|---|---|
| Fills, all hedged | 1,157 (25.4 a minute) | 1,191 (26.1) | 325 (2.7) | 347 (2.9) |
| Hedge order at the venue, median | 15.6 ms | 8.9 ms | 16.7 ms | 9.1 ms |
| Median delay | 11.4 ms | 11.3 ms | 11.2 ms | 11.2 ms |
| **95% level (range)** | 117 ms (95 to 144) | 116 ms (92 to 151) | 66 ms (48 to 112) | 53 ms (38 to 87) |
| 99% level | 226 ms | 228 ms | 183 ms | 126 ms |
| Over 50 ms | 183 = 15.8% | 161 = 13.5% | 27 = 8.3% | 23 = 6.6% |
| Hedges that waited for another one over 1 ms | 17.5% | 17.9% | 11.1% | 10.4% |
| Their wait, mean | 58.7 ms | 58.0 ms | 56.1 ms | 37.5 ms |
| Cost table, all / 50 SOL or more | 0.181 / 0.308 bps | 0.177 / 0.303 | 0.155 / 0.268 | 0.149 / 0.259 |
| Direct move, all | 0.103 and 0.133 bps | 0.131 and 0.114 | 0.068 | 0.064 |
| Direct move, 50 SOL or more | 0.067 and 0.079 bps | 0.100 and 0.066 | 0.014 | 0.071 |

**Change, on minus off, paired by market minute (95% range)**

| | Busy | Two hours |
|---|---|---|
| Median | -0.5 to +0.2 ms | -0.5 to +0.4 ms |
| 95% level | -17 to +19 ms | -54 to +18 ms |
| Share over 50 ms | **-4.1 to -0.5 points** | -6.6 to +3.3 points |
| Cost by the table | -0.009 to +0.003 bps | -0.024 to +0.010 bps |

- **Shown:** the shorter reply, and in the busy runs fewer hedges over 50 ms. That is one of four measures, so weak evidence. **Not shown:** any change of the 95% level, the median or the cost.
- **F16's estimate was wrong:** it said 76 to 57 ms at 25 fills a minute. Waiting for another hedge got no shorter in the busy runs. What fills that wait is the handling of the reply on the loop (46 to 51% of it) and the reply waiting for the loop (24 to 35%). The time at the venue was 29% and is now 16 to 19%.
- **"Median within 20 ms, 95% within 50 ms":** median met in all runs. 95%: NOT MET in the busy runs; NOT DECIDED in two hours, off and on.
- **Cost (the owner's rule, 0.20 bps):** by the table kept for all trades and not for 50 SOL or more, off and on. By the direct move kept for both. The two estimates disagree: the direct move is lower, and for 50 SOL or more its ranges contain zero.
- **Limits:** the two-hour runs are one each. Runs of a pair share the market, not the fills. Simulated venues.

## Added in this order (F16b, step 1)
- New files, classes, functions: none.
- One switch: `operations.skip_ioc_fee_read`, off.
- Three tests, in `test_perpetual_path.py` (2) and `test_fill_triggered.py` (1).

---

# F16a. Records after the send (31 December 2026; built, OFF)

| | |
|---|---|
| Built on | core `ceb552a`, outer `78fde64` |
| Switch | `oms.hedge_records_after_send`: absent = off, in no profile |
| Profile, host, fill rate | v1_20 for the off and on runs, on the Mac, about 46 hedges a minute (31 in 40 seconds) |

**Reuse note (written before the code).**
- **EXISTS:** `OMS._hedge_open_chain` (makes the cost record), `EmsLayer._shadow_route` and `TradingSession.route_inputs` (the shadow route), `LivePaperSession._ledger_row` and `_intent_row` (rows to the files), `OMS._dispatch_leg` (hands the order over), `_one_save` (the pattern of holding rows for one report). Searched `src/`, `scripts/`, `tests/` for every reader of `HEDGE_CHAIN_BOOK_COST`, `route_records`, `event_sink` and `sink`.
- **CHANGE:** the cost record and the hedge's shadow route run right after the hand-over, before any answer is booked, so positions, counts and books are still those of the decision. The room left in the rate limit changes with the send: it is kept from before. The rows of a report with a fill go to their files when the report is done. The rows in memory, the circuit breaker's listeners and the incident capture stay where they are.
- **The cost record keeps its place** when its inputs can change in the hand-over or a decision reads it: `plan_choice` not off, `ioc_policy` not off, `oms.hedge_lag_cap`, or the decision book net of our own takes (simulated venues with OWN-1).
- **NEW:** no file, no class. One switch, `oms.hedge_records_after_send`, absent = off, in no profile. Functions: the body of the cost record taken out of `_hedge_open_chain` unchanged, one that writes the waiting records, and the hold of rows in the paper session.

**What it does.** With the switch on, a hedge leaves first. Its cost record, its shadow route record and the rows for the session's files are written afterwards, from the inputs of the decision.

**What the tests show** (the tests of the switch were seen failing first, for want of it):
- In a recorded replay the shadow route records are the same, hash for hash. The ledger rows have the same content; only the cost rows move. Orders, fills and route files are the same byte for byte.
- A hedge that is filled in part, rejected, left without an answer, held for a stale book or refused by our own checks writes the same record as before, and nothing stays waiting.
- **An error inside the cost record no longer stops the hedge.** Off, as today: the error stops it and no hedge is sent. On: the hedge leaves and a row `HEDGE_RECORD_FAILED` says what failed.
- **Two faults of the first version, found in review and repaired, each with a test seen failing.** (1) When neither a record nor the row about its failure could be written (disk full), the error reached the hand-over and the venue's answer to the hedge was lost; it is now counted and the answer is booked. (2) An error in the question for the rate limit's room, asked before the send, could stop the hedge; it is now counted, as it is with the switch off.
- Rows held for a report reach the files at its end, in order. An incident capture in between writes them first, so it does not miss them.

**A fault in the first version, found by timing it.** With the gateway, a worker thread sends the request, and Python runs one thread at a time. Records written straight after the hand-over kept the worker waiting about 3 ms (0.15 ms before), so the gain was lost. The loop now waits until the worker has started on the request, for at most 2 ms (an assumed bound). A test covers this; it fails when the wait is taken out. F16's estimate had not foreseen it.

**Fill report to request sent, off and on** (three pairs of 40-second runs per row, pooled; recorded data, stand-in venues, no order left the Mac):

| | Off: median / 95% / largest | On: median / 95% / largest | Hedges off, on |
|---|---|---|---|
| First version, with the gateway | 8.41 / 32.56 / 59.27 ms | 8.68 / 33.85 / 60.50 ms | 93, 93 |
| **Final version, with the gateway** | 8.65 / 32.91 / 60.48 ms | **5.37 / 28.98 / 103.29 ms** | 93, 93 |
| **Final version, without the gateway (v1_20 today)** | 8.37 / 62.38 / 114.13 ms | **5.83 / 60.48 / 111.01 ms** | 93, 93 |

- **The median falls by 3.3 ms with the gateway and 2.5 ms without.** Each of the three "on" medians is below each of the three "off" medians, in both setups.
- **At the 95% level no change is shown.** It rests on about five hedges per column, and the slowest ones wait for each other, which this switch does not change.
- **One hedge took 103 ms with the switch on.** It was third in line: the first one's venue time was 32.5 ms (about 16 in the other runs looked at) and its answer was taken up 16 ms late, behind two book messages, one of which took 10 ms. No memory clean-up of that length ran then. A slow moment of the Mac is the likely reason; one case does not prove it.
- All hedges are exact in all 24 runs (12 of each version). The final version was timed before the two repairs of error paths described above; they add nothing to the path without an error.

**What these times do not contain.** "Sent" is the moment the worker starts; the call of the (stand-in) http client comes 0.1 ms later, off and on. A stand-in has no socket and no encryption: on a real connection the loop may go on with the records while the request is still being encrypted, so part of the gain may be missing there. A Binance order has no body and goes out in one write.

**Not a Tokyo result.** Tokyo's times are F16's estimate, from a model that left the thread effect out. Median 11.3 to 8.6 ms. 95% level 76 to 74 ms at 25 fills a minute and 43 to 41 at 2 a minute. Delay cost by the cost table 0.158 to 0.137 bps for all trades and 0.274 to 0.237 for 50 SOL or more. A timed Tokyo run has to wait for F15 to end and needs the owner's yes.

**What is given up with the switch on.**
- If the process is killed between the send and the records, the cost record, the shadow route record and the held file rows of that one report are lost. The plan store, from which a restart recovers, is saved before the send as today.
- If a file cannot be written, that error now shows after the hedge has left instead of before.
- **The cost record keeps its place in runs with `own_take_decisions`** (decision book net of our own takes; replay and paper with simulated venues) and with the other settings named in the reuse note, so part of the gain is missing there. In the timed runs it does move.

**Checks**

| Check | Result |
|---|---|
| Twenty closest test files (all checks here were run again after the two repairs) | 2,470 passed, 1 skipped |
| v1_18 3-hour identity (switch off) | 26 of 26 files the same |
| G0 | PASS, 32 passed, 0 failed |
| The moved cost record | the same 117 lines as before, compared by script |
| Full suite, G1, G3 | not run |
| Tokyo, a real venue | not tested |

## Added in this order (F16a)
- New files, classes: none.
- One switch: `oms.hedge_records_after_send`, off.
- `oms.py`: `_hedge_cost_record` (the old lines, moved out so that they can run later), `_cost_record_can_wait` (when they may), `_write_after_send` (writes what waits; an error stops nothing).
- `execution.py`: `wait_for_worker` (lets the worker thread take the request first).
- `ems/layer.py`: `_note_route_record_error` (the count of a failed route record, now needed in two places).
- `paper_live.py`: `_row_to_file` and `_write_waiting_rows` (one way to the files for both kinds of row, replacing the two copies), `_hold_rows` (the hold for one report), `_flush_for_incident` (an incident capture misses no row).
- Tests: in `test_fill_triggered.py`, `test_private_stream.py`, `test_phase3.py`, `test_paper_queue_sim.py` and one line in `test_core_hedge_scenarios.py`; two of them as new test classes, `RecordsAfterTheSend` and `RecordsAfterTheSendWithTheGateway`.
