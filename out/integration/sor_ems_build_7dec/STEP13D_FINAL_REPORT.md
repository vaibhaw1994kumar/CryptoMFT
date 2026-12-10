# Step 13d: final report, one page per phase (build instructions of 7 Dec 2026)

Written 7 Dec 2026, about 19:00 UTC, while runs were still in progress; Phase 3 updated at about 20:40 UTC with Step 8b, Phase 2 at about 22:00 UTC with the 3 Dec held-out day. Rows marked PENDING name the run folder and its expected finish. They are filled in, and this file is committed again, when those runs end.

**Update of 9 Dec 2026, about 06:00 UTC.** Step 2 (29 Oct all arms, 30 Oct all but four), Step 8a (9 of 17 arms), S3 (29 and 30 Oct) and 13c are filled in below. A Tokyo disk-guard stop on 8 Dec and a crash found in Step 8a (fixed, core e27b510) sent the rest into one requeue, Tokyo `~/cmft_step8fix_20261209T053424`, started 05:35 UTC 9 Dec and running into 10 Dec UTC (table at the end). Details: `STEP2_STEP8A_RESULTS.md`, `speed_s3/SPEED_RESULTS.md`, `step13c/STEP13C_RESULTS.md`, `entry_delay_8dec/RESULTS.md`, `GAPS_8DEC_RESULTS.md`.

Every P&L or cost figure here is EXPLORATORY: simulated fills, recorded books, profile and size as stated in each step's results file, fees Bybit Supreme 0 / 3.0 bps and Binance VIP 9 0 / 1.7 bps unless a step says otherwise. Aggregates only: no order id, no raw venue response, no host address.

Candidate: `perp_perp_maker_taker_v1_20`, PINNED (sha256 ce1f11d9…, outer 8f4e728). It was not edited by this build. Every switch built here is off unless set per run.

Gates on every commit (owner rule, 1 Dec): the 99 gate test files, the v1_18 3-hour identity (26 of 26 equal at every gate), and G0. G1 and G3 were not run. The recorder rotation timing test (`test_live_feed_a9.py`) failed under the full parallel suite at some gates; it passes alone every time (33 passed). Since Step 9f the gate tests and G0 also run on GitHub on every push (first runs: 2,906 passed, 189 skipped, 0 failed; the recording-based tests skip there).

## Summary of the gates

| Phase | Steps | Gate | Status |
|---|---|---|---|
| 0 | 1, 2 | no open defect in order state, accounting, duplicate orders or risk bypass | NOT YET MET: Step 1 MET; Step 2 29 Oct done, every switch identical in orders, fills and equity, run twice identical; 30 Oct done but run-twice, thin_book and VWAP sessions (requeued); a crash in the plan record found by Step 8a, fixed (e27b510) |
| 1 | 3, 4 | differences explained by fee and lot rounding only; zero double use | double use MET; "fee and lot only" NOT MET as worded (arrival cost explains all of it) |
| 2 | 5, 6 | coverage at stated rates on held-out data | NOT MET: INSUFFICIENT on both held-out days (largest cell 90 rows against 456) |
| 3 | 7, 8 | zero duplicates, zero double use, bounded residual; cost and completion with intervals | NOT MET: 8b done; zero duplicates and double use, but a one-lot residual no venue could close latched the kill switch (30 Oct w2, enforce); fix built (OFF) and verified on that window; no cost advantage; breaker hold built (OFF, owner 8 Dec) and verified: no slice after a trip; Step 8a done in 9 of 17 arms (enforce = fixed on 29 Oct; 30 Oct thin book enforce cheaper, one window), rest requeued; S3: no speed arm beats twapING |
| Ops | 9, 10 | each item delivered or blocked with reason; conformance table with fixes or named items | MET, with 9a BLOCKED (owner: alert destination) and six named testnet items |
| 4 | 11 | improvement on own fills | NOT MET: no own fills (built as shadow only) |
| 5 | 12, 13 | one frozen candidate, robust net improvement on held-out data, bounded live evidence | NOT MET: no live evidence; 13c done: throughput 6.75 to 7.55 × the busiest second; each record switch adds 7 to 19 ms median to the hedge path against the 1 ms budget (NOT MET with them on; they are off in v1_20) |

---

## Phase 0: wire existing controls, on/off matrix, fault drills (Steps 1 and 2)

**Gate:** no open defect in order state, accounting, duplicate orders or risk bypass.

**Evidence.**
- Step 1 (Mac, `STEP1_RESULTS.md`): seven items, each with its own switch (off by default), a test written first and its own commit.
  - The switches: 1a `sor.parent.child_caps`; 1b `sor.route_checks`; 1c `oms.order_purpose`; 1d the operator action `clear_liquidation_alarm`; 1e `oms.hedge_clock_venue_time`; 1f `oms.session_limits.loss_stop_abs_usdt`; 1g `sor.parent.amend` and `sor.parent.algo.profile_sessions`.
  - On/off pairs ran on 29 Oct, first 180 minutes. 1a: the largest Bybit child fell from USD 167,330 to USD 50,009 under the ASSUMED USD 50,000 cap. 1g: an amend to USD 300k stopped the parent at the new target. 1b, 1c and 1f: record-only differences. 1e: identity (no hedge on v1_20 in that window).
- Step 2 on the pinned v1_20 (queued 7 Dec as below; results 9 Dec, `STEP2_STEP8A_RESULTS.md`):
  - Tokyo `~/cmft_step2p_20261207T171734`: 27 full-day replays, 29 and 30 Oct × 13 arms, plus 30 Oct `p_vwap_sessions`. Started at 21:36 UTC on 7 Dec (8 replays on the host with Step 8a); the estimate is 8 to 9 Dec UTC.
  - Mac `~/cmft_mac_runs_20261207/step2f`: the six fault arms on 29 and 30 Oct (hedge venue down 30 s and 5 min, ghost hedge, unknown state, maker stream gap, hedge disconnect). They start after the Mac 8b windows.
  - Mac `s2s8`: the same matrix again, as a cross-host check.
  - The first, pre-pin Step 2 queue was stopped on the owner's word and is kept with `SUPERSEDED.txt`.

**Result (9 Dec, EXPLORATORY, 1 SOL strategy arms, USD 500k TWAP parent arms on v1_22).**
- No defect was found in Step 1.
- Step 2, 29 Oct, all 13 arms: every switch leaves orders, fills, chains and equity equal to off (276 / 88, +0.0420 USDT, flat, economics gate PASS). Purpose (1c) and the loss stop (1f) leave the decision file byte-identical; the other switches add record rows only. Run twice: identical (off, all_on). thin_book: 4 faulted chains, detected in a median 3.7 ms, new risk stopped 0.49 s after the escalation.
- Step 2, 30 Oct, ten arms (seven strategy, three parent): the same pattern (381 / 28, −0.1599 USDT, flat, gate PASS); 7 rejected hedges detected in a median 5.8 ms and retried.
- Parent arms, both days: child caps (1a) change nothing on 30 Oct; the amend retarget (1g) costs less (−112.60 against −179.20 on 30 Oct, −166.61 against −220.47 on 29 Oct). Parent equity is the cost of buying USD 500k in that window with simulated fills, not a strategy P&L.
- Still running: 30 Oct off_r2, all_on_r2, thin_book and `p_vwap_sessions` (stopped by the disk guard on 8 Dec, requeued).
- Defect found by Step 8a and fixed: the plan record crashed (`KeyError: 'reasons'`) when the risk checks refused the fixed hedge venue (core e27b510, test, gates passed). It is in the route record, not in order state or accounting.

**Gate status:** NOT YET MET. No open defect in order state, accounting, duplicate orders or risk bypass has been found, but the 30 Oct run-twice and thin-book arms are still running.

**Simulated only.** Every replay. The fault arms inject faults in the simulated adapter.

**Open.**
- 1f has no owner value (ASSUMED −50 USDT in the pair).
- `PARENT_SLICE` rows are written to no file, so a run cannot show which cap bound each slice.
- The positive case of 1g's VWAP profile needs a second day (Step 2, Tokyo, 30 Oct with the 29 Oct profile).
- Kill and restart at three points (2.4): covered by the restart-reconcile unit tests and the testnet `restart_reconcile` drill (PASS on all three pairs, Step 10). It has no replay arm of its own in the queues.

---

## Phase 1: one book walk across venues (Steps 3 and 4)

**Gate:** differences explained by fee and lot rounding only; zero double-use cases.

**Evidence.**
- Step 3 (Mac, `STEP3_RESULTS.md`): `split_taker` reports what it consumed. One depth source is pinned by tests. Refusals carry a reason. The switch is `execution.hedge.full_book_cost=record`; with it off, the identity holds.
- Step 4 (`step4_3v/RESULTS.md`): run on Tokyo, not Singapore. Singapore was busy with the owner's service and a recording. v1_21 TEST, 3 Dec three-venue recording, 1 SOL, two runs.

**Result.**
- Decision hashes EQUAL (r1 = r2).
- Consumed depth above displayed depth: 0. No hedge chain opened twice. No refusals.
- The calculator against realised cost (n = 18, bps): mean 2.36, median 1.52, p95 13.59.
- All of that difference is explained, to 0.0023 bps, by the book moving between the decision (view book) and arrival (truth book): routing drift plus the walk on the arrival book. Fee and lot rounding explain none of it.

**Gate status.**
- Double use: MET.
- "Fee and lot rounding only": NOT MET as worded. The difference is the arrival cost. Phase 2 predicts it as its own term, so it is not a calculator error. The calculator reconciles exactly against the book it read.

**Simulated only.** The realised cost is a simulated hedge fill on recorded books. The OKX fee and latency are ASSUMED.

**Open.**
- 18 rows at 1 SOL on one day. No larger size band was exercised.
- The calculator chose Binance alone on every row.

---

## Phase 2: features, the cost table, held-out calibration (Steps 5 and 6)

**Gate:** coverage at stated rates (p95 between 93% and 97% on at least 456 samples per cell) on held-out data, with errors by venue, size and regime.

**Evidence.**
- Step 5 (Mac, `STEP5_RESULTS.md`):
  - order-flow imbalance on the venue-state tracker (missing input = unknown);
  - the arrival-cost table from `fit_dynamic_cap_table`;
  - three predictions kept apart on each hedge (static walk, arrival, impact), each with a confidence;
  - the calibration block `metrics.prediction_calibration`;
  - predicted columns beside realised ones.
  - All record only (`execution.hedge.cost_estimate=record`), with identity when off.
- Step 6 (`STEP6_RESULTS.md`):
  - Fit on 29 Oct; held out 30 Oct and 2–3 Dec. No day is used in both.
  - Three tables:
    - the 5 ms delay (every quantile 0.0);
    - the replay's measured delays (p95 1.04 bps);
    - conditioned on rejections.
  - The held-out replays ran on the pinned v1_20 on Tokyo.

**Result.**
- In-sample (29 Oct), not an acceptance test: p95 coverage 85.6% (83 of 97).
- 30 Oct held-out: decision hashes EQUAL; the three tables score the same.
  - p95 coverage by size band, per row: 91.3% at up to 1 SOL, 100% at up to 5, 93.0% at up to 20, 81.3% at up to 100.
  - Per distinct hedge order: 77.8%, 100%, 77.8% and 75.0%.
- Every cell has far fewer than 456 samples (the largest has 58 rows), so every cell is INSUFFICIENT. No cell passes or fails.
- 3 Dec three-venue held-out day: DONE (Tokyo `~/cmft_step6p_20261207T094606`, v1_21 TEST, decision hashes equal).
  - p95 coverage, per row: 93.5% for the 5 ms and rejection-rule tables, 97.6% for the replay-delay table (170 Binance rows).
  - Per distinct hedge order: 90.5% and 92.9% (42 orders).
  - 1 OKX hedge has no cell. Every prediction is labelled stale (fitted on 29 Oct).
  - The largest cell has 90 rows: INSUFFICIENT.
- Order flow (6.5):
  - Same window: the slope is small. R squared is 0.00 to 0.01 on Binance, and negative on Bybit.
  - Next window: order flow does not predict the next change of the cross-venue gap on this data.

**Gate status:** NOT MET (INSUFFICIENT). At 100 SOL a day gives about 100 to 150 hedge children. 456 per cell needs many more recorded days, or a larger clip.

**Simulated only.** The table is fitted from recorded public data. The coverage is scored against SIMULATED hedge fills.

**Open.**
- More recorded days (the owner decides on new recordings; none on Tokyo, per the owner).
- The misses are the hedges that arrive 250 to 518 ms after the decision (retries). A 5 ms table cannot cover them.

---

## Phase 3: the taking-plan chooser, stress and comparison (Steps 7 and 8)

**Gate:** zero duplicates, zero double use, bounded residual; cost and completion both reported with intervals.

**Evidence.**
- Step 7 (Mac, `STEP7_RESULTS.md`):
  - candidate plans scored with J = cost + tail + residual + deadline terms;
  - every candidate is kept in the hash-chained route record, and 277 of 277 were reproduced from the record;
  - the risk checks drop plans before scoring;
  - the latency-aware IOC cap is wired;
  - modes shadow and enforce, with enforce in TEST profiles only.
  - The weights and caps are ASSUMED (7 Dec, not fitted). Without a fitted table every tail is a bound, so the chooser picks the tightest cap that fills.
- Step 8a (stress, Tokyo `~/cmft_step8p_20261207T171734`; results 9 Dec in `STEP2_STEP8A_RESULTS.md`; the Mac `s2s8` copy was NOT RUN, disk):
  - Run twice is identical in every pair that finished.
  - 29 Oct, stressed and thin book: enforce equals fixed (orders, fills, equity −186.19 and −189.70).
  - 30 Oct thin book: enforce tightens the cap; 355 hedge IOCs refused against 30, the retries close every chain, and the parent ends 65.8 USDT cheaper (−280.89 against −346.73), 0.0026 SOL carried. One window, no claim beyond it.
  - 30 Oct stressed fixed: stopped by the disk guard; its safety log reached 4.36 GB repeating three rows on a 0.01 SOL residual (the 8b dust). NOT rerun (it would fill the disk again).
  - 30 Oct stressed enforce: crashed on the plan record (above); fixed and rerunning. s2_stressed and the three-venue rotation: requeued.
- S3, the speed-controller comparison (Mac, 29 and 30 Oct w1 and w2, 36 runs, `speed_s3/SPEED_RESULTS.md`): no arm beats twap. Adaptive +0.86 bps against twap (95% CI over windows −0.47 to +2.19), +1.37 without the in-sample window; chunks and sweep clearly worse. Every enforce run is exercised (0 ahead refusals after the 8 Dec fix). Two windows are confounded by the ASSUMED margin tier table (it refused 89 to 99% of adaptive slices). Nothing is adopted. The 3 Dec windows are in the Tokyo requeue.
- Hedge entry delay (8 Dec, user's request, `entry_delay_8dec/RESULTS.md`): Binance entry 1, 5 (preset) and 10 ms on the twap parent. Against 5 ms, 1 ms is −0.006 bps and 10 ms +0.020 bps of arrival cost (about USD 1.3 on USD 500k from 1 to 10 ms). Every touch move during a delay was adverse (208 of 208), but the hedge's cost is mostly the depth it walks (0.1 to 0.95 bps), not the delay.
- Step 8b (six windows fixed before results: 29 Oct, 30 Oct and 3 Dec, at 2 h and 8 h into each recording; arms fixed, shadow and enforce; v1_22 TEST, TWAP parent USD 500k): DONE 7 Dec. Mac `~/cmft_mac_runs_20261207/step8b` (29 and 30 Oct); Tokyo `~/cmft_step8b_20261207T174734` (3 Dec).

**Result of Step 8b (six windows, 18 runs, all rc 0 and economics gate PASS; `STEP8B_RESULTS.md`, EXPLORATORY).**
- Shadow equals fixed in all six windows. Orders, fills and decisions are identical once ids are removed.
- Enforce against fixed:
  - equal in two windows, and within 0.17 bps in two more;
  - completion: mean −11.1 points, interval −33.6 to +0.2, which includes zero. One window explains it: 30 Oct w2, 32.8% against 100%.
  - the cost intervals exclude zero (+0.23 bps per unit, +0.52 bps p95, in our favour), but they rest on the two 30 Oct windows, where enforce traded fewer and different units. Not like-for-like, so NO cost advantage is claimed.
  - maker share: −8.2 points.
- Duplicate fill ids: 0 in all 18 runs. Pairs closed beyond their quantity: 0.
- FINDING (30 Oct w2, enforce):
  - An unwind on Bybit (lot 0.1) of a 3.71 SOL residual left 0.01 SOL. That is about USD 2, below Binance's 5 USDT minimum, so no venue could close it.
  - The breaker tripped after 5 s, and the kill switch latched at 30 s. The residual stayed open for 2,737 s, to the end of the run.
  - The mechanism does not depend on the chooser; enforce only made unwinds frequent (the fixed and shadow arms never unwound). The fix is an owner's design choice (three options in `STEP8B_RESULTS.md`).
- 30 Oct w1: every arm completed 16%. 542 capped IOC children went unfilled, most likely because the market ran above the 15 bps cost band (not checked against the book).

- Owner's fix, option (a): `oms.unwind_leave_closable` (core 3fc99ba / outer 2bde49b, OFF in every profile). The 30 Oct w2 enforce rerun with it on:
  - completes 100%, with no kill switch;
  - ends below one lot, the longest stretch at one lot or more being 0.55 s;
  - equity −272.94 USDT against −316.25 for the fixed pair (one window, no interval).
- Second finding in that rerun: a tripped breaker (3 consecutive hedge failures) blocked the strategy's signals, but the desk parent bought 2,704 SOL more. Parent slices passed the risk gate, the kill switch and the residual-breach hold, but not the breaker.
- Owner 8 Dec ("Yes, hold them"): built `sor.parent.breaker_hold` (core 8420ac9, outer 248ecf4; OFF unless a run sets it). Rerun with both fixes: the same path up to the trip, then 0 slices sent, 7 slice times held, 0 new parent fills (9.2 SOL from an order already resting), unwinds not held; the parent expired at 47.6% (the cost of the rule on this window). Open owner item: whether flattening, a missing margin price, the dust bound, feed health and recorder lag should also hold a parent's slices.

**Gate status:** NOT MET. Zero duplicates and zero double use hold, and cost and completion are reported with intervals. But the residual was not bounded in age in one run. The fix is built and works on that window; it is off in every profile, so the gate is met only once a profile turns it on. Step 8a is done in 9 of 17 arms; 7 are requeued and 1 is not rerun. S3 shows no cost advantage for any speed arm.

**Simulated only.** Everything.

**Open.**
- Enforce acts only on the hedge's price cap at the fixed venue. Splits and chunks are recorded, not sent.
- The weights are not fitted.

---

## Operations and testnet (Steps 9 and 10)

**Gate:** each item delivered or blocked with the reason. The conformance table is updated, and every mismatch has a fix or a named open item.

**Evidence.**
- Step 9 (`STEP9_RESULTS.md`):
  - 9b runbooks, with the operator commands `activate_kill_switch` and `flatten`;
  - 9c decision replay and accounting replay, each with its hash;
  - 9d three accounting views reconciled;
  - 9e venue conformance, with OKX's crossing post-only amend behind a switch;
  - 9f CI on pushed branches, verified on GitHub.
  - 9a is BLOCKED: it needs the owner's alert destination and a yes. Until then no alert is ever delivered.
- Step 10 (`STEP10_RESULTS.md`): Tokyo, 7 Dec 18:10 to 18:27 UTC. Pinned v1_20 plus per-run overrides. Bybit testnet, Binance testnet, OKX demo. No mainnet.

**Result.**
- STP was PREVENTED on Bybit (`EC_BySelfMatch` / `CancelBySmp` confirmed on the venue) and on Binance (`EXPIRE_TAKER`).
- OKX STP: UNVERIFIED.
- Amend A, B, B2 and T1: PASS on Bybit and Binance.
- P5B restart and reconcile: PASS on all three pairs.
- Every venue ended flat with no open order.

**Gate status:** MET as written.

**Open (named).**
- 1: no parent path on the candidate.
- 2: Binance's STP expiry is not told apart from an IOC that expired unfilled.
- 3: Binance gives no post-only reason.
- 4: OKX 51006 on a hedge is not retried (the owner chooses: a clipped retry, or keep the unwind).
- 5: Bybit DCP is inactive on the testnet account.
- 6: OKX STP needs a rerun.
- Three cases were NOT RUN for want of a real maker fill.

---

## Phase 4: passive seeking (Step 11)

**Gate:** total hedge cost improves without a material rise in residual time, tail cost or failed completion, on own fills.

**Evidence.**
- Built as shadow only (`STEP11_RESULTS.md`):
  - the fair value, i.e. the net-of-fee consolidated mid;
  - the rule E[C_rest] = p·C_passive + (1−p)·C_take_later + C_wait, with p ASSUMED and UNVALIDATED;
  - one `PARENT_PASSIVE_SHADOW` row per slice.
- On/off: nothing sent or filled changes.
- 11c, the signal against simulated passive fills: DONE (8 Dec). The signal explains almost none of the simulated passive fill fraction: R² 0.016 on 30 Oct (held-out, 19 passive slices, none where the signal favoured waiting) and 0.029 on 29 Oct (the fit day, reported apart, 42 slices, 3 favouring waiting). No finding is claimed. See STEP11_RESULTS.md.

**Gate status:** NOT MET. There are no own fills (no mainnet probes), so the policy stays as it is today.

**Simulated only.** Everything. Simulated fills cannot pass this gate.

---

## Phase 5: impact, parents from strategies, pin, burst test (Steps 12 and 13)

**Gate:** one frozen candidate with a robust net improvement in cost, tails and completion on held-out data and bounded live evidence. Without live evidence the gate is not met.

**Evidence.**
- Step 12 (`STEP12_RESULTS.md`), run on the Mac, not Singapore: the imbalance form beta(D) = c / D^lambda beside the existing curve, fitted on 29 Oct and scored on 30 Oct.
  - Its error is lowest on Bybit and equal on Binance, but within the intervals of `linear_depth` and `sqrt_depth`.
  - R squared is about 0 on Binance and negative on Bybit.
  - Beta at the median depth moves 1.6 to 2.0 times between the days.
  - 12.3 (impact-consistent comparison) and 12.4 (level 3 refused in profiles) already exist; they were read, not rebuilt.
- 13a: parents from strategies (`sor.strategy_parents`, off), with a priority order among parent holds. The session still works one parent at a time.
- 13b: v1_20 PINNED by the pin session. Step 10 was rerun on the pinned version. The Step 2 rerun on the pinned version is done apart from four 30 Oct arms (Phase 0).
- 13c (Tokyo, 8 to 9 Dec, idle host, `step13c/STEP13C_RESULTS.md`): five arms (base, full-book cost, cost estimate, plan shadow, all three) on 29 Oct, full day, 100 SOL clip, each with the hedge-path stage on (record only).
  - Throughput: 6.75 to 7.55 times the busiest recorded second; the record switches cost 3% (full-book cost) to 11% (cost estimate).
  - Hedge path (fill to first hedge send, host time, 84 hedges, so p99 is one sample): the threshold is on the ADDED delay, under 1 ms median and 5 ms p99. Each record switch adds about +7 ms median (full-book cost), +8.5 ms (estimate), +19 ms (plan, and all three), with single hedges of 277 to 349 ms with the estimate or the plan on: NOT MET for every switch. The switches are off in v1_20.
  - Base (v1_20 as pinned) takes 5.12 ms median, 13.3 ms at most; the plan sets no budget for it (context, replay host time).
  - The desk parent's route decision takes about 100 ms median in every arm.

**Gate status:** NOT MET. There is no live evidence, no robust improvement on held-out data (Phase 2 insufficient, Phase 3 no advantage), and every record switch exceeds the burst test's added-delay budget (they are off in v1_20).

**Simulated only.** All replay evidence. The only venue evidence is testnet and demo (Step 10).

---

## Pending runs (to fill in)

| Run | Host and folder | State at 06:00 UTC, 9 Dec | Fills in |
|---|---|---|---|
| Step 2, pinned matrix | Tokyo `~/cmft_step2p_20261207T171734` | DONE (10 Dec): run twice identical on both days; p_vwap_sessions sent nothing (traced 10 Dec: the look-ahead guard declined it; its profile recording holds 30 Oct prints); `STEP2_STEP8A_RESULTS.md`, requeue results | Phase 0 |
| Step 8a, pinned stress | Tokyo `~/cmft_step8p_20261207T171734` | DONE (10 Dec) except 30 Oct stressed fixed (NOT RERUN, disk). 30 Oct stressed enforce ends with a 0.01 SOL open residual (one-lot unwind; fix on in v1_20 only) | Phase 3 |
| S3, 3 Dec windows | Tokyo S3 queue | DONE (10 Dec): adaptive beats twap on 3 Dec in both windows; over 29 Oct, 30 Oct and 3 Dec no arm wins every day; nothing adopted (`speed_s3/SPEED_RESULTS.md`) | Phase 3 |
| Step 4 at 100 SOL | Tokyo step 4 folder | DONE (10 Dec): 0 orders, like 20 SOL (traced 10 Dec: the margin-warning stop latched at the first event; capital not scaled with the size) | Phase 1 |
| Step 13c | Tokyo `~/cmft_step13c_20261207T184155` | DONE | Phase 5 |
| Mac `step2f` fault arms | Mac | 10 of 12 DONE and collected (`AUDIT_8DEC.md` section 3; the unknown-state FAIL fixed, 3952666 / 49f029e) | Phase 0 |
| Mac `s2s8` cross-host copy | Mac | NOT RUN (Mac disk under the 4.5 GB guard) | Phase 0, 3 |

All requeued runs are in one wrapper, `tokyo_requeue_9dec.sh`, folder `~/cmft_step8fix_20261209T053424`, host cap 8, started 05:35 UTC 9 Dec. It finished at 19:11 UTC on 9 Dec; collected 10 Dec.

## Added in this order

- New files: this report (results only). No new source file, class or function for 13d.
- Changed for 13c and 8b (run wrappers in `out/`, no decision logic):
  - `step13c/run_step13c.sh`: the 100 SOL clip, a case label on the base arm, and the throughput-only label.
  - `step8b/summarize.py`: id-free hashes of orders, fills and decisions per run, the same-as-fixed table, duplicate fill ids, pairs closed beyond their quantity, and the residual path (largest net, longest time above one lot).
- 9 Dec: this update (results only), `step13c/STEP13C_RESULTS.md` (results only). No new source file, class or function for 13d.
