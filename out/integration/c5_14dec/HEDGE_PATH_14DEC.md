# The hedge path, part by part (H1 to H6, 14 December 2026)

Order: the owner, 14 December: measure and propose only. **No trading code was written or changed.** Nothing is switched on, v1_20 is unchanged. EXPLORATORY: times only, no profit or loss is read.

## Result

1. **On a real disk a typical hedge takes 16.7 ms from "fill report taken up" to "handed to the gateway" (95% level 23.6, 99% level 25.6).** This is with the gateway, hedge first, `pair_positions` and `running_totals` on. With the files in memory, as in all our earlier Tokyo runs, it looks like 7.6 ms.
   **v1_20 as it is has all of these off: 22.5 ms typical (35.5 / 51.2), growing from 17.7 to 27.9 ms in 23 minutes.**
2. **Half of it is one thing: the order journal is saved to disk seven times, one after the other, before the hedge leaves.** About 9.0 ms of the 17.5 ms in the timed run, plus 1.7 ms to write the whole plan as text seven times. One save is needed before the send. Seven are not.
3. **The safety checks are not the problem.** All of them together, with the reservation and the exposure check, take about 0.7 ms.
4. **The proposals take the typical hedge from 17.5 to about 5.1 ms, and the 95% level from 24.3 to 6.3 ms.** This is worked out from the measured parts, hedge by hedge. It is not a measurement of changed code. One save instead of seven gives 9.2 ms of it.
5. **A second wait is rarer but much longer, and none of these proposals aims at it:** about one hedge in six queues in the gateway behind another hedge, typically 84 ms with files on disk (34 ms in memory). Proposal 1 should shorten it too, because the hedge in front also saves the journal several times when its answer is handled. By how much was not measured.

## How it was measured

- Tokyo host, nothing else running. Frozen copy with core `f9a7149`. The committed core `c9020b6` differs only in the replay's host model (`simulation/timing.py`, and one call to it in `oms.py` that a live run does not make). The harness script has changed since in how it collects and lists times and in the replay settings of fix 5; these runs use neither.
- v1_20's settings, except four that make it trade often enough to measure (clip 0.2, smallest clip 6, smallest edge -4.5 bps, no participation limit). So the number of hedges says nothing about v1_20.
- "Gateway" runs have `oms.pair_positions` and `oms.running_totals` on, unless it says "old sums". "Today" has both off, as v1_20.
- The 8 November recording, 1,368 seconds, seed 41, against stand-in exchanges on the same host. No order left the host, no keys.
- "Gateway" means one request queue per venue, with hedge first. "Today" means requests sent on the main loop, as v1_20 does.
- Every moment belongs to exactly one part: the innermost function on a fixed list. The parts add up to 100.0% of the path.
- Files: the main tables are on the host's disk. The first runs kept their files in memory, because the harness uses `/tmp` and that is memory on this host.
- The timers add 0.35 ms in memory and 0.8 ms on disk to the typical hedge.

## H1. Where the time goes

Milliseconds, typical / 95% / 99%. For "today" the path ends where the request starts on the loop.

| | Gateway, on disk | Gateway, in memory | Today, on disk | Today, in memory |
|---|---|---|---|---|
| Whole path, timers off | **16.7 / 23.6 / 25.6** (481 hedges) | 7.6 / 9.3 / 10.7 (492) | **22.5 / 35.5 / 51.2** (317) | not run |
| Whole path, timers on | 17.5 / 24.3 / 26.3 (471) | 8.0 / 9.8 / 11.3 (483) | not run | 14.0 / 21.3 / 36.5 (364) |

### By part (timers on)

Typical / 95% / 99% in ms. "Calls" is per hedge. "Share" is of the mean.

| Part | Calls | Gateway, on disk | Share | Gateway, in memory | Share | Today, in memory | Share |
|---|---|---|---|---|---|---|---|
| **Order journal: save `HEDGE_CHAIN`** | 2 | 2.63 / 2.92 / 6.18 | 14.9% | 0.25 / 0.42 / 0.65 | 3.1% | 0.25 / 0.31 / 0.59 | 1.8% |
| **Order journal: plan to text, all rows** | 7 | 1.69 / 2.62 / 4.04 | 10.4% | 1.48 / 2.33 / 3.50 | 27.6% (a) | 1.53 / 2.10 / 2.47 | 11.1% |
| **Order journal: save `ORDER_LIFECYCLE`** | 1 | 1.32 / 1.63 / 5.25 | 7.8% | 0.15 / 0.43 / 0.56 | 2.1% | 0.15 / 0.33 / 0.45 | 1.1% |
| **Order journal: save `ORDER_STATE_UPDATE_APPLIED`** | 1 | 1.28 / 1.53 / 2.43 | 7.3% | 0.12 / 0.18 / 0.32 | 1.5% | 0.16 / 0.20 / 0.32 | 1.1% |
| **Order journal: save `DUST_ADJUST`** | 1 | 1.22 / 1.46 / 2.39 | 7.0% | 0.09 / 0.14 / 0.32 | 1.2% | 0.10 / 0.13 / 0.16 | 0.7% |
| **Order journal: save `PLAN_PARTIAL`** | 1 | 1.22 / 1.46 / 2.29 | 6.9% | 0.08 / 0.12 / 0.19 | 1.0% | 0.09 / 0.12 / 0.15 | 0.6% |
| **Order journal: save `CHILD_DISPATCH_STARTED`** | 1 | 1.19 / 1.38 / 2.43 | 6.9% | 0.09 / 0.13 / 0.26 | 1.1% | 0.09 / 0.12 / 0.14 | 0.6% |
| Open the hedge chain (mostly the two cost records) | 1 | 1.25 / 1.86 / 2.09 | 7.1% | 1.08 / 1.67 / 1.88 | 12.6% | 1.03 / 1.53 / 1.71 | 7.4% |
| Record: ledger rows to file | 11 | 0.60 / 4.93 / 7.22 (b) | 5.3% | 0.48 / 0.58 / 0.72 | 5.5% | 0.49 / 0.57 / 0.75 | 3.5% |
| Record: venue state for the routing row | 1 | 0.51 / 0.73 / 1.07 | 3.0% | 0.44 / 0.63 / 0.81 | 5.2% | 0.44 / 0.55 / 0.91 | 3.1% |
| Price cap of the hedge | 3 | 0.36 / 0.70 / 0.78 | 2.2% | 0.33 / 0.64 / 0.71 | 4.2% | 0.33 / 0.55 / 0.58 | 2.4% |
| Record: build the ledger rows | 11 | 0.39 / 0.48 / 0.58 | 2.2% | 0.31 / 0.36 / 0.43 | 3.5% | 0.33 / 0.40 / 0.51 | 2.3% |
| Plan economics (open quantity and profit figures) | 2 | 0.38 / 0.54 / 0.66 | 2.2% | 0.30 / 0.43 / 0.50 | 3.4% | 0.31 / 0.40 / 0.47 | 2.1% |
| Record: shadow route | 1 | 0.35 / 0.46 / 1.05 | 2.1% | 0.33 / 0.45 / 1.02 | 4.0% | 0.33 / 0.38 / 1.04 | 2.5% |
| Check: exposure after the booking | 2 | 0.27 / 0.41 / 0.51 | 1.6% | 0.26 / 0.39 / 0.42 | 3.0% | **5.47 / 11.66 / 12.62** (c) | 39.3% |
| Book the fill: order state | 2 | 0.25 / 0.32 / 0.42 | 1.4% | 0.20 / 0.25 / 0.31 | 2.4% | 0.40 / 0.63 / 0.73 | 2.8% |
| Book the fill: ledger | 2 | 0.24 / 0.30 / 0.58 | 1.4% | 0.20 / 0.26 / 0.58 | 2.4% | 0.19 / 0.23 / 0.41 | 1.5% |
| Record: intent rows to file | 4 | 0.15 / 0.19 / 6.49 (b) | 1.2% | 0.10 / 0.12 / 0.21 | 1.1% | 0.10 / 0.13 / 0.14 | 0.7% |
| Build the hedge order | 1 | 0.22 / 0.28 / 0.32 | 1.2% | 0.17 / 0.21 / 0.25 | 2.0% | 0.17 / 0.20 / 0.22 | 1.2% |
| Check: router's venue checks and choice | 1 | 0.14 / 0.19 / 0.71 | 0.9% | 0.13 / 0.15 / 0.37 | 1.5% | 0.19 / 0.21 / 0.58 | 1.4% |
| Carried dust | 2 | 0.14 / 0.21 / 0.24 | 0.8% | 0.11 / 0.17 / 0.24 | 1.3% | 0.12 / 0.18 / 0.18 | 0.9% |
| Execution layer: intent | 5 | 0.11 / 0.15 / 0.21 | 0.6% | 0.09 / 0.11 / 0.17 | 1.0% | 0.09 / 0.11 / 0.13 | 0.7% |
| Hedge chain state | 2 | 0.10 / 0.13 / 0.17 | 0.6% | 0.08 / 0.09 / 0.11 | 0.9% | 0.08 / 0.09 / 0.11 | 0.5% |
| Check: request rate limits | 3 | 0.09 / 0.12 / 0.15 | 0.5% | 0.08 / 0.09 / 0.15 | 0.9% | 0.08 / 0.09 / 0.11 | 0.6% |
| Match the report to its order | 1 | 0.08 / 0.15 / 0.18 | 0.5% | 0.08 / 0.14 / 0.17 | 1.0% | 0.08 / 0.10 / 0.12 | 0.6% |
| **Reservation and limits** | 2 | 0.09 / 0.11 / 0.16 | 0.5% | 0.07 / 0.09 / 0.12 | 0.9% | 0.07 / 0.09 / 0.11 | 0.5% |
| The order's own sending steps | 1 | 0.09 / 0.12 / 0.20 | 0.5% | 0.07 / 0.08 / 0.10 | 0.8% | 0.07 / 0.08 / 0.10 | 0.5% |
| Gateway: queue and pick | 2 | 0.08 / 0.09 / 0.14 | 0.4% | 0.07 / 0.08 / 0.12 | 0.8% | none | |
| Book the fill: money ledger | 1 | 0.07 / 0.09 / 0.13 | 0.4% | 0.06 / 0.07 / 0.11 | 0.7% | 0.06 / 0.08 / 0.10 | 0.4% |
| Timers due before the report | 1 | 0.05 / 0.09 / 0.16 | 0.3% | 0.05 / 0.09 / 0.13 | 0.6% | 0.18 / 0.38 / **17.29** | 4.6% |
| Decide the hedge size | 1 | 0.05 / 0.07 / 0.09 | 0.3% | 0.03 / 0.04 / 0.07 | 0.4% | 0.04 / 0.05 / 0.07 | 0.3% |
| **Parse the report** | 1 | 0.04 / 0.05 / 0.08 | 0.2% | 0.04 / 0.05 / 0.06 | 0.5% | 0.04 / 0.05 / 0.07 | 0.3% |
| **Build and sign the request** | 1 | 0.03 / 0.04 / 0.07 | 0.2% | 0.03 / 0.03 / 0.07 | 0.4% | 0.03 / 0.03 / 0.05 | 0.2% |
| Execution layer: route decision | 1 | 0.03 / 0.04 / 0.05 | 0.2% | 0.03 / 0.03 / 0.05 | 0.3% | 0.03 / 0.03 / 0.04 | 0.2% |
| Record: full-book cost, the function itself | 1 | 0.03 / 0.04 / 0.05 | 0.2% | 0.03 / 0.04 / 0.04 | 0.3% | 0.03 / 0.04 / 0.06 | 0.2% |
| Check: own resting order | 1 | 0.02 / 0.03 / 0.07 | 0.1% | 0.02 / 0.03 / 0.03 | 0.3% | 0.26 / 0.62 / 0.67 (c) | 2.0% |
| Book the fill: plan state | 1 | 0.02 / 0.03 / 0.04 | 0.1% | 0.01 / 0.02 / 0.02 | 0.2% | 0.02 / 0.02 / 0.03 | 0.1% |
| Checks: request complete; lot, tick, minimum; book fresh and tradable; reduces risk; reduce only | 1 to 2 each | 0.02 or less each | 0.1% or less each | 0.01 each | | 0.01 each | |
| Not covered by any part | | 0.01 | 0.0% | 0.01 | 0.1% | 0.01 | 0.1% |

- (a) The 27.6% holds one memory clean-up of 393 ms inside one hedge. Without that hedge the share is 20%.
- (b) On disk these files are also forced to disk from time to time, from the same thread. About one hedge in twenty catches it and waits about 5 ms more.
- (c) Today's sums read the whole history again. `oms.pair_positions` and `oms.running_totals` (both off in v1_20) remove this.
- All journal saves together, without the text: 9.0 / 11.3 / 16.6 ms on disk, 0.8 / 1.2 / 1.5 in memory.
- Today with files on disk was run with the ends only, so it has no parts table. Its path is 22.5 ms.

### Early against late in the session

Typical ms, in five equal shares of the hedges:

| | 1st | 2nd | 3rd | 4th | 5th |
|---|---|---|---|---|---|
| Gateway, on disk | 16.7 | 17.1 | 17.1 | 16.3 | 16.1 |
| Gateway, in memory | 7.5 | 8.3 | 7.9 | 7.4 | 7.1 |
| Gateway with the old sums (both switches off), in memory | 9.0 | 12.9 | 16.0 | 18.9 | 22.3 |
| Today, on disk | 17.7 | 20.0 | 21.7 | 24.0 | 27.9 |

With `pair_positions` and `running_totals` on, the path no longer grows. With both off it more than doubles in 23 minutes in memory, and grows by about 10 ms on disk. The two were switched together here; `pair_positions` alone is in `../pair_positions_14dec/RESULTS.md`.

### What v1_20's record switches cost

The same fills, one group switched off at a time, the first 300 seconds, files in memory. Typical saving with its 95% range:

| Switched off | Saves |
|---|---|
| Both cost records (`full_book_cost` and `cost_estimate`) | **1.27 ms** (1.21 to 1.32) |
| Shadow route, with its venue state | **0.88 ms** (0.80 to 0.99) |
| `cost_estimate` alone | 0.21 ms (the two share the same sorting of the book) |
| `full_book_cost` alone | 0.18 ms |
| Order verdict record | 0.10 ms |
| Depth flag, session states, stage timer, cost-record block, order identity | nothing that can be told from noise (0.05 ms) |

## H2. The wait before the fill is taken up, and the rest of the way

Gateway, milliseconds, typical / 95% / 99%:

| Stage | On disk | In memory |
|---|---|---|
| Wait before the fill is taken up | 1.6 / 25.1 / 51.9 | 1.6 / 8.6 / 18.3 |
| Taken up to handed to the gateway (H1) | 16.7 / 23.6 / 25.6 | 7.6 / 9.3 / 10.7 |
| Worker starts | 0.5 / 0.6 / 1.2 | 0.4 / 0.6 / 1.2 |
| Worker start to bytes out | 0.1 / 0.1 / 0.1 | 0.1 / 0.1 / 0.2 |
| **Fill arrives to bytes out** | **19.3 / 43.1 / 71.1** | 10.1 / 17.2 / 27.6 |

What the loop was doing during the wait (share of all waiting):

| | On disk | In memory |
|---|---|---|
| A market message already in hand (book, trade, other) | 39.7% | 30.9% |
| Market messages ahead of it in line | 28.4% | 35.7% |
| Answers and fill reports, in hand or ahead | 16.0% | 3.0% |
| The loop's own steps and small tasks | 13.2% | 20.4% |
| Memory clean-up | 2.9% (the largest 57 ms) | 10.0% (the largest 132 ms) |

- The long waits are messages that themselves send orders and save the journal: one book message held the loop for 46 ms on disk, against 15 ms in memory. So fewer saves would shorten this wait too. By how much is not known.
- Memory clean-up is rare but long, and it differs a lot between runs (up to 378 ms in the timed disk run). The shares above move with it.

**Not in the tables above: hedges that queue behind another hedge.** The request of 97 of 579 hedges (17%) waited more than 1 ms in the gateway: 84 ms typical, 244 ms at the 95% level on disk. In memory 102 of 594: 34 and 97 ms. The gateway sends one request per venue at a time, and the next one waits for the answer and its handling. Handling an answer takes 12.1 ms typical on disk and 4.2 in memory (95%: 29.6 and 9.6), so the saves lengthen this wait as well. With them the whole way from fill to request over all hedges is 19.9 / 217 / 365 ms on disk and 10.4 / 88 / 147 ms in memory.

## H3. What must come before the hedge

Nothing moves from the first list.

**MUST PRECEDE**

| Part | Why |
|---|---|
| Parse, match to the order, book the fill once (order state, ledger, money ledger, plan state) | The hedge size is the booked quantity. Skipping the "once" check could hedge a repeated report twice. |
| Open quantity of the plan (inside "plan economics") | Read right after by the check whether the order reduces risk. Only the profit figures in that function are free to move. |
| Carried dust, size, price cap, build the order, chain state | They decide what is sent. |
| Every check by name: book fresh and tradable, lot and minimum, own resting order, reduce only, rate limits, router's venue check, reservation and limits | The point of a check is to come first. |
| Gateway queue, build and sign | The request itself. |
| **One save of the journal that holds the booked fill, the chain and the new hedge order** | If the process dies after the send and the order was never saved, a restart does not know the hedge exists and could send a second one. |

**MAY FOLLOW**

| Part | What a crash in between would lose |
|---|---|
| Both cost records inside "open the chain" | That hedge's cost estimate. Nothing reads it to decide: no profile lets it choose the hedge (`plan_choice` is set in none). If that is ever on, this part moves to the first list. |
| Shadow route and its venue state | One record of what another route would have done. |
| Ledger rows and intent rows **to file** | The last rows of two record files. A restart rebuilds its state from the order journal, not from these files. Building the row in memory stays where it is, and so does the incident rule that reads each row: it only marks a recording window and sets no stop. |
| The profit figures inside "plan economics" | Nothing: they are worked out again at the next event. |

The inputs must be kept as they were at the time of the decision (the book before our own take), or the records change. Keeping them costs a little and was not measured.

**The six other journal saves** are neither: their content must be on disk before the send, but not in six steps of their own. See proposal 1.

**UNCLEAR**

| Part | Why |
|---|---|
| Exposure check after the booking | It can set the stop. A hedge still goes out under a stop, because it reduces risk. But if the check came after, a hedge would leave before a breach is known, and a crash in between would leave the breach unrecorded until the restart checks again. It costs 0.27 ms with `running_totals`. My advice: leave it. |
| Timers due before the report | A timer may act on the same plan. Running it after the fill could change the order of events. 0.05 ms. Leave it. |

## H4. Slow parts of the first list whose inputs could be kept ready

| Part | What would be kept | Test that it is equal | At most |
|---|---|---|---|
| Plan to text for the one save left | The text of each order of the plan that has not changed | Kept text equals the full text, on every save of a test session | 0.2 ms now; more for long plans |
| Price cap | The running total of size per price level on the hedge side | Equals a full walk of the book after every book message | 0.36 ms; part of the cost would move to every book message |
| Exposure check | Already kept by `oms.running_totals` | Already tested: same answers step by step | 5.2 ms against today, in memory |
| Own resting order | Already kept by the same switch | Same | 0.24 ms against today |

The first two are small. I do not recommend them now.

## H5. Proposals and what each would save

Worked out per hedge from the timed disk run (471 hedges). Typical / 95%, in ms. **Estimates, not measurements of changed code.**

| | Proposal | Saves on disk | Saves in memory |
|---|---|---|---|
| **1** | **One journal save before the send instead of seven.** All rows of the fill and its hedge go into one database step, with the plan written as text once, just before the request is handed over. | **9.2 / 12.6** | 2.0 / 3.0 |
| 2 | Both cost records after the send | 1.3 / 1.9 | 1.1 / 1.7 |
| 3 | Shadow route and its venue state after the send | 0.9 / 1.3 | 0.8 / 1.1 |
| 4 | Ledger and intent rows to file after the send | 0.8 / 6.4 | 0.6 / 0.7 |
| | **All four** | **12.3 / 18.5** | 4.6 / 5.9 |
| | **What is left of the path** | **5.1 / 6.3** (99%: 7.3) | 3.3 / 4.1 (99%: 4.5) |

- After proposal 1 alone the path is 8.1 / 13.7 ms on disk.
- All of these include part of the cost of the timers (0.8 ms over the whole path on disk), so what is left is between 4.3 and 5.1 ms.
- The profit figures of "plan economics" could save up to 0.4 ms more. How that part splits was not measured, so it is not in the total.
- Proposal 2 takes the whole "open the chain" part as the saving. Opening the chain itself stays, but the switch test above saved slightly more (1.27 ms) than the whole part takes in memory (1.08 ms), so the figure is not too high.
- Work moved behind the send is not gone. It still holds the loop, so the next message waits for it.

**Proposal 1 and a crash.** Today a crash between two saves leaves a half-written story: for example the fill saved, the hedge not. With one save there are two cases:
- The crash comes before the save: the journal does not know the fill. No hedge has left either, because the save comes first. At the restart the venue's own account of the order brings the fill in once and the hedge is sent then. That path exists (`reconcile_plan`). Today it is used when a fill arrives while the process is down.
- The crash comes after the save: the same as today.

What would need tests before anything is trusted: a stop at each point between the booking and the send; a save that fails (disk full), where the hedge must not leave unsaved; and a fill that leads to no hedge, which must still be saved at the end of its message.

**Another way to the same saving, with a different price.** The journal's database is set to force every save to the disk (`synchronous=FULL`).
- A softer setting (`NORMAL`) writes each save but forces the disk only now and then. By the database's own rules it loses nothing when the process dies. When the whole host loses power, the last saves can be lost, a hedge's own order among them.
- I did not measure `NORMAL`. With forcing switched off completely, one save took 0.17 ms instead of 1.5, and seven took 0.5 instead of 9.0.
- It is a smaller change, but it weakens what "saved before the send" means. Proposal 1 does not. I do not recommend it over proposal 1. It is the owner's choice.

**The owner decides which of these are built.** My recommendation: proposal 1 first and alone, measured on disk, then 2 to 4 together.

## H6. No second process

I do not propose a separate hedging process or a second holder of position or risk state, as ordered. With all four proposals the floor of the present design is about 5 ms for the path (4.3 without the timers), and about 7.3 ms typical (6.5 without the timers) from the fill's arrival to the bytes leaving (with 1.6 ms of waiting and 0.6 ms for the worker). No limit has been set that says whether that is too slow, so I do not judge it and stop here.

## What else came out

1. **The earlier Tokyo figures leave out the disk.** That holds for C1, C2 and C5. Notes are in both results files. The C1 burst (30.8 to 10.5 ms) has not been repeated on disk: open item.
2. **v1_20's replay setting for processing time (`timing.processing_ms`, 2.04 ms for a hedge) does not contain the order journal.** A replay makes no journal unless it tests a restart. So it is probably too low for a live process that saves to disk. Nothing was changed.
3. **The disk itself:** one save takes 0.16 ms in memory and 1.5 ms on Tokyo's disk (95% level 2.6). Seven saves 0.4 and 9.0 ms. Seven rows in one save 0.2 and 1.5 ms. This separate test agrees with the runs.

## Limits

- One host, one recording, one seed, one run per setting. Stand-in exchanges on the same host, so the trip over the network is not in any figure.
- The disk is this cloud host's disk. Another disk gives other figures.
- Runs on disk and in memory do not have the same hedges, because the timing changes which quotes are filled.
- The path ends at the hand-over to the gateway. Hedges that queue behind another one are handed over later and are not in the H1 tables.
- All but one of the 471 hedges had exactly seven saves; that one had 12.

## Added in this order

- **New files:** this one (results only). No source file.
- **New classes, functions, settings:** none. The timing was done from outside the code, with scripts that are not part of the repository.
