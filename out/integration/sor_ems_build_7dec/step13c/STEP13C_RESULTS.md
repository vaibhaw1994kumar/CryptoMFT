# Step 13c: burst and hedge-path timing on the pinned v1_20 (Tokyo, 8 to 9 Dec 2026)

EXPLORATORY. Host wall-clock times of a replay, not venue latency. Profile `perp_perp_maker_taker_v1_20` (PINNED, not edited), 29 Oct 2026 full recording (50,401 recorded seconds with events), 100 SOL clip, 500 gross, 25,000 USDT per venue, fees Bybit Supreme 0 / 3.0 bps and Binance VIP 9 0 / 1.7 bps. Aggregates only.

## Reuse note

- EXISTS: `step13c/run_step13c.sh` (the five-arm idle-host queue) and `step13c/run_burst_timing.py` (keeps the core `session.StageTimer` samples, unbounded); the hedge-path stage is the core key `operations.hedge_path_timing` (batch 6, core 2c588f0 / outer 735d465, 4ed6082).
- CHANGE: none. This file only reports the run.
- NEW: this results file.

## How it ran

- Host: the Tokyo VM, 8 CPUs, code held at the commits named in `GAPS_8DEC_RESULTS.md` batch 6 (run wrapper outer 4ed6082).
- One replay at a time. Each arm started only when the 1-minute load was under 1.5; the load at each arm's end was 1.0 (the replay alone).
- Arms: base (v1_20 as pinned), fbc (`execution.hedge.full_book_cost=record`), est (`execution.hedge.cost_estimate=record` with the 29 Oct 5 ms table), plan (`execution.hedge.plan_choice=shadow`), all (the three). Every arm sets `operations.hedge_path_timing=true` (record only).
- All five ended rc 0. Same input in every arm: 2,182,874 events to the session.
- Raw per-arm files: `tokyo_9dec/stage_timing_<arm>.json`; the queue's summary lines: `tokyo_step13c_9dec.jsonl`.

## Result

Throughput (replayed back to back; the busiest recorded second holds 60 session events):

| Arm | Wall s | CPU s | Events / wall s | Multiple of the busiest second |
|---|---|---|---|---|
| base | 4,822 | 4,809 | 452.7 | 7.55 |
| fbc | 4,969 | 4,948 | 439.3 | 7.32 |
| est | 5,394 | 5,319 | 404.7 | 6.75 |
| plan | 5,195 | 5,158 | 420.2 | 7.00 |
| all | 5,213 | 5,173 | 418.8 | 6.98 |

Stage times, p50 / p99 / max in ms (counts: feed 2,135,473; strategy 162,046; route 226; hedge 84):

| Arm | feed_to_strategy | strategy_eval | route_decision | hedge_fill_to_submit |
|---|---|---|---|---|
| base | 0.19 / 2.89 / 225 | 0.71 / 4.30 / 305 | 97.7 / 114.6 / 116 | 5.12 / 13.32 / 13.3 |
| fbc | 0.20 / 3.00 / 321 | 0.77 / 4.56 / 303 | 104.2 / 122.6 / 131 | 12.27 / 22.56 / 22.6 |
| est | 0.25 / 3.56 / 361 | 0.87 / 4.81 / 315 | 105.9 / 130.6 / 135 | 13.63 / 277.16 / 277 |
| plan | 0.22 / 3.14 / 369 | 0.83 / 4.95 / 237 | 103.0 / 123.7 / 126 | 23.95 / 349.00 / 349 |
| all | 0.22 / 3.35 / 354 | 0.82 / 4.78 / 246 | 101.8 / 120.2 / 461 | 23.53 / 283.69 / 284 |

p99.9 for each stage is in the raw files. With 84 hedges, the hedge p99 is the largest of the 84 (one sample).

## Reading

1. Throughput: every arm keeps up with the busiest recorded second 6.75 to 7.55 times over. The record switches cost 3% (fbc) to 11% (est) of replay throughput. No burst limit is in sight on this host at this size.
2. Hedge path, against the plan's threshold ("added delay from fill to hedge, under 1 ms median and 5 ms p99"). The threshold is on what a switch adds, so the measure is each arm minus base (as the run wrapper defines it). With 84 hedges each "p99" is one sample, so the medians and the largest values are reported, not a p99:

   | Arm | Added median, ms | Largest, ms (base 13.3) |
   |---|---|---|
   | fbc | +7.15 | 22.6 |
   | est | +8.51 | 277.2 |
   | plan | +18.84 | 349.0 |
   | all | +18.42 | 283.7 |

   **NOT MET for every switch**: each adds 7 to 19 ms at the median against a 1 ms budget, and est, plan and all show single hedges of 277 to 349 ms. These switches are record or shadow only and are OFF in v1_20; this is the cost of turning them on in a session as built.
3. Base itself (the pinned v1_20, switches off) takes 5.12 ms at the median and 13.3 ms at the largest of 84. The plan sets no budget for base; this is context, and it is replay host time, which includes the replay's own record writing on that path, not a live measurement.
4. route_decision (the desk parent's route choice) takes about 100 ms at the median in every arm, including base. It is on the parent path, not the hedge path, but it is the largest single stage.
5. Not measured here: where inside the hedge path the time goes (no sub-stage timer), and whether the outliers are garbage collection. A hedge whose first send falls in a later event (timer or deferred schedule) is counted by the session, not timed; the stage files do not carry that count, so how many hedges the 84 leave out is not known.

## Gate

Step 13c's threshold (added delay) is NOT MET by any of the three record switches. The pinned v1_20, with them off, adds nothing by definition. Phase 5 stays NOT MET for the missing live evidence.

## Added in this order

- New files: this results file. New source files, classes or functions: none.
