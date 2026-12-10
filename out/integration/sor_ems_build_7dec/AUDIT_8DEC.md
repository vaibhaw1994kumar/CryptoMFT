# Audit, 8 Dec 2026: is everything built as the two documents ask?

Core 8420ac9, outer 6d9abde (both pushed). Profile: none run for this audit. Host: Mac, plus one read-only status check of Tokyo. Data: none replayed. Written about 01:00 UTC on 8 Dec.

Documents checked:
- "Build Instructions: Institutional SOR, EMS and Hedge-Cost Model" (7 Dec), Steps 0 to 13.
- "Institutional SOR, EMS and Hedge-Cost Model: Implementation Plan" (7 Dec, 33 pages).

## Verdict

**No.** The earlier claim "Steps 0 to 13 all built, committed and pushed" is false as stated.

- Three heavy runs have not finished: Step 2 on the pinned v1_20, Step 8a and Step 13c.
- Several items the build instructions name were left out or changed. The largest gaps:
  - 3a: the far-touch and consolidated-mid benchmark columns.
  - 3c: a gap class records, it does not refuse.
  - 5c: impact is always "missing", and the hedge reads only the regime "all".
  - 7: enforce never sends a split or chunks.
  - 4: one of the two three-venue days, at 1 SOL only.
- Against the Implementation Plan more is missing. Of the plan's nine named functions, none exists under its name. Four of its ten EMS rows are not built: one risk verdict, separate price budgets, named session states, and book identity in the record. Most fields of its result contract are absent.
- **No phase gate (0 to 5) is met.**

What is true: every step has code or a run behind it, each switch is off by default, the pinned v1_20 was not edited, and the results files state their own gate failures honestly.

Legend: BUILT = present and matches the text. DEVIATION = present but different from the text. PARTIAL = some parts missing. NOT BUILT. NOT RUN. PENDING = still running. BLOCKED = waits for the owner. "How checked": code = read in this audit; grep = searched; results = read from the step's results file only, not re-run.

## 1. Build instructions, step by step

| Step | Item | Verdict | How checked | What is wrong or missing |
|---|---|---|---|---|
| 0 | Preflight table | BUILT, one gap | results | Gates were not run again on the HEAD. A run from earlier the same day on the same two commits was reused. |
| 1a | Three child caps at dispatch | BUILT, two gaps | code (diff 34c3594) | `PARENT_SLICE` rows go to no file, so no run can show which cap bound. The depth cap takes the largest depth over the routes and relies on the router to clip each route. The plan's "caps per instrument and purpose" is not built: one band in USD and one window. |
| 1b | Eligibility checks evaluated | BUILT for the instructions; PARTIAL for the plan | code, grep | The plan's two health inputs (acknowledgement delay, recent reject rate) are not in `ELIGIBILITY_CHECKS`. In a replay there is no account, so with the switch on every venue is refused in the record. The check cannot be exercised in replay beyond that. |
| 1c | Purpose on every order | BUILT | code | The plan also asks for strategy id, parent id, risk class and self-trade policy on every order, plus an internal check between flows. The internal check exists only for SOR parents (`sor.self_cross_preference`); arbitrage orders have none. |
| 1d | `clear_liquidation_alarm` operator action | BUILT | grep | No on/off pair is possible in replay (stated in Step 1). |
| 1e | Hedge clock from venue time | BUILT | grep, results | The on/off pair showed identity only (no hedge in the 3-hour window). Its effect is unmeasured until Step 2. |
| 1f | Absolute loss stop | BUILT | code | The value is ASSUMED. The owner has set no figure. |
| 1g | `retarget` and `volume_profile` callers | DEVIATION | results | Only a reduction is applied; an increase is refused. The VWAP profile's positive case was NOT RUN (it needs a second day, queued in Step 2). |
| 2.1–2.2 | On/off matrix and all-on, 2 days | PENDING | Tokyo check 00:59 UTC 8 Dec: 8 replays running | No result on the pinned profile. "Identity when off equals the v1_20 baseline hash" is not reported anywhere yet. |
| 2.3 | Fault replays | PARTIAL | Mac runs collected in this audit, see section 3 | No replay arm exists for duplicate fill, late fill after cancel or rejected amend; these are covered by unit tests only. Recorder rotation is in Step 8a, not Step 2. |
| 2.4 | Kill and restart at three points | NOT RUN as a replay | results | Unit tests and the testnet `restart_reconcile` drill only. |
| 3a | `SplitResult` fields | PARTIAL | code, grep | Remainder, per-venue price and fee, levels and the far-touch field are present. **The far-touch and consolidated-mid benchmark columns were deferred "until the other session commits metrics.py" and never added.** `BENCHMARK_TERMS` has neither. The plan's arrival-mid benchmark is also absent. |
| 3b | One depth source; no double use | BUILT | results (tests not re-run here) | None found. |
| 3c | Refusals | DEVIATION | results | Stale, crossed, missing and one-sided books refuse. **A gap class from `_dq_class` is recorded, not refused** ("No hole changed a decision"). |
| 3d | Record only | BUILT | code | None found. |
| 4 | Three-venue check | PARTIAL | results | The instructions say "every recorded three-venue day". Only the Tokyo 3 Dec day ran; the Singapore 3–4 Dec day did not. 1 SOL only, n = 18, Binance alone on every row, so there is no breakdown by venue or size band. It ran on Tokyo, not Singapore. The "fee and lot only" gate is NOT MET. |
| 5a | Order-flow imbalance | BUILT (as a field, not a method) | grep | It is `VenueState._ofi` behind `venue_state.ofi_window_s`. The plan names a method `order_flow_imbalance`; there is none. |
| 5b | Arrival-cost table | BUILT | code | The plan's hour-of-day, book-age and size-over-depth buckets are not in it. It uses the existing `REGIME_DIMS` and size bands. |
| 5c | Estimate fields | PARTIAL | code (`oms.py` about lines 4876–4893) | **`impact_bps` is always `{"missing": ...}`**: the Step 12 fit is not read. Latency is the profile figure, labelled assumed. **The hedge reads the regime "all" only** (`row_for(qty, "all", venue)`), so regime cells are never used at the decision. |
| 5d | Record only | BUILT | code | None found. |
| 5e | Calibration block | BUILT | grep (`metrics.prediction_calibration`, in `lifecycle_report`) | None found. |
| 5f | Predicted columns | BUILT | grep | p50, p75 and p95 only; no p90 or p99. |
| 6 | Fit and held-out calibration | RUN; gate NOT MET | results | Every cell is INSUFFICIENT (largest 90 against 456). 30 Oct was used before this order, so by the plan's own rule it is debugging data, not a clean held-out day. |
| 7a–7c | Plan chooser with J, every candidate kept, risk first | BUILT, one deviation | code | **A risk term with no value counts as 0 in J.** The plan says an unavailable term carries an uncertainty penalty and that unknown is never zero. The weights are ASSUMED. |
| 7d | Latency-aware IOC cap on the session path | BUILT | grep | None found. |
| 7e | Shadow and enforce | PARTIAL | code, results | **Enforce only tightens the price cap at the fixed venue. A split or chunked plan is recorded, never sent.** The plan's shared capacity spent cheapest first and its spacing of children are not built. |
| 8a | Stress | PENDING | Tokyo check | Running. |
| 8b | Six windows, three arms | RUN; gate NOT MET | results | 30 Oct w2 enforce latched the kill switch. Two fixes are built (`oms.unwind_leave_closable`, `sor.parent.breaker_hold`), both off in every profile. No cost advantage. |
| 9a | Test alert | BLOCKED | results | Owner: destination and a yes. |
| 9b | Runbooks | BUILT | grep (`docs/operator_runbooks.md`) | Written as one file, not one page each. Key handling (trading-only keys, no withdrawal right) was not checked. |
| 9c–9e | Two replays, three views, conformance | BUILT | results | None found. |
| 9f | CI on pushed branches | BUILT | grep (`.github/workflows/sor_gates.yml`) | None found. |
| 10 | Testnet | RUN; MET as written | results | OKX STP is UNVERIFIED. Three cases were NOT RUN (no real maker fill). Six named open items. |
| 11a–11b | Fair value and the rest-or-take rule | BUILT as shadow only | results | Nothing is posted on the signal; `p` is ASSUMED. Allowed by "shadow first". |
| 11c | Signal against simulated fills | RUN | results | No finding (R² 0.016 held-out). |
| 12 | Impact form beside the existing curve | RUN on Mac, not Singapore | results | Two days only, so "stability across days" rests on one pair. The fit is not read by the hedge estimate (see 5c). |
| 13a | Parents from strategies | BUILT, OFF (10 Dec) | tests + smoke | `sor.parents`: several parents at once (core bb00599, outer 4d971cc). Off: no profile sets it. |
| 13b | Pin, then rerun Steps 2 and 10 | PARTIAL | results | Pinned. Step 10 rerun DONE. Step 2 rerun PENDING. |
| 13c | Burst test | PENDING, and cannot meet the plan's threshold as designed | results | No stage times the hedge path, so "added delay from fill to hedge, under 1 ms median and 5 ms p99" cannot be measured by this run. |
| 13d | Final report | DONE with PENDING rows | read | Superseded where this audit differs. |

## 2. Implementation Plan items outside the build instructions

The build instructions narrowed the plan: at most two new functions, the rest as CHANGEs. Step 0 recorded that choice. The jobs below are judged by whether they exist at all, under any name.

| Plan item | Verdict | Where, or what is missing |
|---|---|---|
| `consolidated_levels` (net-of-fee merged ladder) | NOT BUILT | No merged ladder. `split_taker` walks the venues net of fee, but no consolidated view or consolidated mid exists. |
| `full_book_cost` | BUILT under another name | `split_taker` plus the `execution.hedge.full_book_cost` record row. |
| `hedge_cost_estimate` (the result contract) | PARTIAL | The `estimate` dict in the OMS record. Missing: p90 and p99, completion probability, failure probability, residual-risk cost, capital cost, a separate confidence per field, and the request contract (book identity, deadline, margin, model version). |
| `plan_hedge_actions` | BUILT under another name | `split_hedge(plans=...)`. |
| `fit_arrival_cost_table` | BUILT under another name | The second output of `fit_dynamic_cap_table`. |
| `order_flow_imbalance` | BUILT as a field | `VenueState._ofi`. |
| `hedge_tca`, `model_monitor` | PARTIAL | `prediction_calibration` and the predicted columns. There is no per-hedge TCA against all five benchmarks: far touch, arrival mid and consolidated mid are missing. There is no drift monitor over a period. |
| `submit_parent` | NOT BUILT | `sor.strategy_parents` opens one parent via the existing path. No queue. |
| EMS #1 (9 checks, unknown not ranked, 2 health inputs) | PARTIAL | See 1b. |
| EMS #2 (child caps) | BUILT, see 1a | |
| EMS #3 (full order identity, internal cross check) | PARTIAL | See 1c. |
| EMS #4 (one risk verdict per order) | NOT BUILT | No verdict record. `grep risk_verdict` finds nothing. |
| EMS #5 (absolute loss; stop new exposure at once on missing marks) | PARTIAL | The absolute stop is built. Missing marks still only kill on the `missing_marks_kill_s` timer. |
| EMS #6 (separate price budgets: entry, hedge, emergency, unwind) | NOT BUILT | No such settings in `hedge_lifecycle`. |
| EMS #7 (multi-parent queue, priority, shared reservations) | PARTIAL | See 13a. |
| EMS #8 (named session states, recorded transitions) | NOT BUILT | Only the operator clear (1d) and the existing breaker and kill states. |
| EMS #9 (book sequence, exchange and receive times, feed health, expected arrival in each decision record) | NOT BUILT | The route record has its own chain `seq`, not the book's. |
| Tier 1: lot, tick, minimum notional; stale book means "unknown"; remainder priced as residual risk | PARTIAL | Lot and minimums are applied and a stale book is refused. The remainder is reported but not priced. |
| Tier 2 cell rule (p95 needs 200 samples, p99 needs 1,000; a thin cell falls back to its parent cell, labelled extrapolated) | NOT BUILT | A thin cell is "insufficient", with no fallback. |
| Residual-risk term z·σ·√(T−t)·q·P; Almgren–Chriss deadline weight | NOT BUILT as specified | J's residual term is the unfilled share, and its deadline term is a miss cost. |
| Capital cost; funding in the estimate | NOT BUILT | |
| Workstreams: conformance (raw payload kept, out-of-order and late events) | PARTIAL | Testnet drills only. |
| Workstreams: fault drills with time to detect and time to safe state | PARTIAL | Residual and duplicates are measured. Time to detect and time to a safe state are not. |
| Workstreams: throughput (stage latency, bounded queues, overload rule, multi-symbol burst) | PARTIAL | See 13c. |
| Workstreams: VWAP profile quality, causality, equal-fill comparison with TWAP | PARTIAL | The causal look-ahead guard is built (1g). Equal-fill comparison: NOT RUN. |
| Four baselines (fixed, best static venue, optimiser, adaptive) | PARTIAL | Only fixed, shadow and enforce were compared (8b). |

## 3. New results found in this audit: the Mac fault arms

Ten of the twelve Mac fault arms of Step 2 item 3 had finished, uncollected. They are collected here with `step2_tokyo/collect.py`.

Setup: pinned v1_20 with every Step 1 switch on. Full days, 29 and 30 Oct. Simulated faults. EXPLORATORY.

| Arm | 29 Oct | 30 Oct |
|---|---|---|
| hedge venue down 30 s | 3 chains, all rejected then unwound, breaker trip, flat | 4 chains, the same |
| hedge venue down 5 min | **same decision hash as 30 s** | **same decision hash as 30 s** |
| ghost hedge | 1 chain ends FAILED, kill switch, 2 flatten unwinds, flat | the same |
| unknown order state | 8 chains UNKNOWN then HEDGED, flat; **economics gate FAIL** | 4 chains; **economics gate FAIL** |
| maker stream gap (Bybit) | 44 chains, flat; **same decision hash as the Binance disconnect arm** | still running |
| hedge disconnect (Binance) | 44 chains, flat | still running |

Every finished arm ends flat (net 0), with every residual closed. Every chain ends closed except the ghost hedge's FAILED chain.

Findings:
1. **Unknown order state: the economics gate FAILs on both days.** The reason is `INCOMPLETE FEE_RULE_FALLBACK: BINANCE:LIQUIDITY_INFERRED` on 8 and 4 fills. A hedge fill learned through the query after an unknown state carries no maker/taker flag, so its fee is booked on an inferred liquidity. This is an accounting item in the Phase 0 gate's list. It is open until it is fixed or the owner accepts it.
2. **Two disconnect arms gave the same decision hash on 29 Oct**: the Bybit stream gap and the Binance disconnect. Their ledgers show no disconnect event. Either the injected disconnects never reached the session path, or neither changed a decision. This is unverified. The disconnect fault arms are not evidence until it is checked.
3. **The 5-minute outage gives the same hash as the 30-second one.** The breaker trips at the first failures and trading stops, so the outage length is never exercised. Not a defect, but the 5-minute arm proves nothing beyond the 30-second one.

## 4. Phase gates

| Phase | Gate met? | Why not |
|---|---|---|
| 0 | No | Step 2 is unfinished. The unknown-state accounting FAIL above. The kill switch latch of 8b is fixed only behind switches that are off. |
| 1 | No | "Fee and lot only" is not met. One three-venue day at 1 SOL. The benchmark columns are missing. |
| 2 | No | Every cell INSUFFICIENT. |
| 3 | No | A residual was unbounded in one run (fix off). Enforce never splits. 8a is pending. No cost advantage. |
| 4 | No | No own fills. |
| 5 | No | No live evidence. 13c is pending and cannot measure the hedge path. |

## 5. What this audit ran and what it only read

- **Ran:**
  - `collect.py` over the Mac fault-arm folders (read-only aggregation);
  - one read-only status check on Tokyo: load 8.0, 8 replays running at 00:59 UTC;
  - `grep` and code reading in core.
- **Not run:** no test, no replay, no gate. Every "results" row above takes the step's results file at its word; those were not re-run.
- **Not checked:**
  - the tests named in the results files (not re-run);
  - Step 9c–9e outputs beyond their results files;
  - key withdrawal rights;
  - whether the disconnect injection works (finding 2).

## 6. Update, 8 Dec 2026 (after the owner's order "Run and close all gaps ...")

Details, reuse notes and gates per batch: `GAPS_8DEC_RESULTS.md`. S2/S3/S4: `speed_s3/SPEED_RESULTS.md`. Steps 2 and 8a: `STEP2_STEP8A_RESULTS.md`. Every new switch is OFF in every profile. The pinned v1_20 is not edited. Each batch passed:
- the tests (one file of wall-clock tests passes alone, quiet);
- the v1_18 3-hour identity, 26/26;
- G0;
- its own pair script.

G1 and G3 were not run (owner rule of 1 Dec).

### 6.1 Gaps closed, with commits (core / outer)

| Audit row | Now | Commit |
|---|---|---|
| 3a far-touch and consolidated-mid benchmark columns | BUILT | 57434e4 / 5b2538f |
| 3c a gap class refuses | BUILT (`DEPTH_GAP`, `gap_refused`) | 57434e4 / 5b2538f |
| 5b/5c regime cells; impact in the estimate | BUILT (regime cells at the decision, record only; the fitted curve's peak per venue) | 57434e4 / 5b2538f |
| 7e enforce never splits or chunks | BUILT (`enforce_scope: plan` sends the winner's venue pieces and chunks) | f1c94cd / de6a779 |
| 7a-c unknown risk term counted as 0 | BUILT (`weights.unknown_term_bps`) | f1c94cd / de6a779 |
| 1g increase refused | BUILT (`amend.increase: admit` re-runs the start checks) | f1c94cd / de6a779 |
| 2.3 fault kinds (duplicate fill, late fill after cancel, rejected amend) | BUILT and injected in replay | 3952666 / 49f029e |
| Section 3 finding 1: unknown-state economics FAIL | FIXED (an unreported IOC fill is `LIQUIDITY_FROM_IOC`): gate PASS | 3952666 / 49f029e |
| Section 3 finding 2: the disconnect arms injected nothing | EXPLAINED AND FIXED: seed-placed windows fell where nothing was sent; static `outages` are parsed now and placed by a rule fixed before the runs (3 injected in the gate) | 3952666 / 49f029e |
| EMS #4 risk verdict, EMS #9 book identity | BUILT (`ORDER_VERDICT`) | 3952666 / 49f029e |
| EMS #8 named session states | BUILT (`SESSION_STATE`, read only) | 3952666 / 49f029e |
| EMS #5 stop new exposure at once | WAS BUILT for strategies (audit wrong); a desk parent now honours the same stops (`new_risk_hold`) | 3952666 / 49f029e |
| EMS #6 separate price budgets | WAS BUILT (`execution.budgets`, entry absent by owner decision); audit row wrong | none |
| Result contract (p90/p99, probabilities, residual-risk and capital cost, request) | BUILT (record only) | 3952666 / 49f029e |
| Tier 2 cell rule | BUILT (`quantile_min_samples`, fallback to "all" labelled extrapolated) | 3952666 / 49f029e |
| `consolidated_levels` | BUILT; the consolidated mid already existed (audit wrong) | 3952666 / 49f029e |
| `hedge_tca` all benchmarks | BUILT since 3a | 57434e4 |
| `model_monitor` drift | BUILT (`prediction_drift`) | 3952666 / 49f029e |
| EMS #1 health inputs (acknowledgement delay, reject rate) | BUILT (`sor.route_health`) | 2c588f0 / 735d465 |
| 13c no hedge-path stage | BUILT (`operations.hedge_path_timing`, stage `hedge_fill_to_submit_ns`); the 13c rerun sets it on every arm | 2c588f0 / 735d465, 4ed6082 |
| Workstreams: time to detect and to a safe state | BUILT (collector) and measured on the Mac fault arms and the Tokyo Step 2/8a runs | 735d465 |
| 5b refit with regime cells and Tier 2 | RUN: every cell FITTED (smallest 3,907 samples) | 49f029e |
| 4 larger sizes | RUNNING on Tokyo (20 and 100 SOL) | bd9ca33 |
| Optimal-execution S1 (speed controller) | BUILT, gated | 6c75f1f / eaaabb7 |
| Optimal-execution S4 (learnt table) | BUILT and RUN offline: not adopted (loses held out, cuts the tail) | 735d465 |
| S1 enforce blocked by the OMS ahead check (6.3) | FIXED (`IntentObserver.adaptive_due`) | ee73028 / 715071a |
| Optimal-execution S3 (arms comparison, 29 and 30 Oct) | RUN: no arm beats twap; nothing adopted (6.4) | 84d82d7 |
| Hedge entry delay sensitivity (user, 8 Dec) | BUILT (`timing.overrides_ms`, a run setting) and RUN at 1, 5, 10 ms (6.4) | e7a8520 / 779edef |
| Tokyo finding: the plan record crashed when the fixed hedge venue was refused | FIXED (`split_hedge` gives the fixed-pair entry its reasons) | e27b510 / 84d82d7 |
| 13c burst test | RUN (6.4): added-delay threshold NOT MET by any record switch (off in v1_20) | this update |

### 6.2 Corrections to this audit

- EMS #5 and EMS #6 were already built (rows above).
- "No consolidated mid exists" was wrong: Step 11a and Step 3a had one.
- The `hedge_tca` row was partly wrong after 3a.

### 6.3 New finding: the S1 enforce path was blocked by the OMS

The first S3 runs showed the OMS refusing 75 to 95% of the enforced adaptive children:
- The OMS ahead check (`IntentObserver._parent_refusal`) still read the fixed TWAP schedule.
- The S1 gate counted enforced decisions, not refused sends, so it passed.
- The S1 smoke's enforce figures (completion 94.1%) were affected.

Fixed (`IntentObserver.adaptive_due`); details in `GAPS_8DEC_RESULTS.md`, "S3 finding". The S3 enforce arms are being rerun, and the first runs are kept apart, not as results.

### 6.4 Results of 8 to 9 Dec (EXPLORATORY)

- S3 (`speed_s3/SPEED_RESULTS.md`): no arm beats twap on arrival cost. Adaptive +0.86 bps (95% CI over windows −0.47 to +2.19), +1.37 without the in-sample window; chunks +1.45, sweep +5.07. Every enforce run is exercised (0 ahead refusals). Confound: the ASSUMED margin tier table (last tier USD 500k) refused 89 to 99% of the adaptive slices in 29 Oct w2 and 30 Oct w1; a labelled diagnostic with a USD 1M tier brings adaptive level with twap in 29 Oct w2 (4.24 against 4.35 bps). In 30 Oct w1 the 15 bps cost band stops twap at 16% completion. The kill-switch trips seen in several enforce runs (refused shares in `SPEED_RESULTS.md`) are not traced.
- Entry delay (`entry_delay_8dec/RESULTS.md`): 1 ms −0.006 bps, 10 ms +0.020 bps against the 5 ms preset; every touch move during a delay was adverse (208 of 208); the hedge's cost is mostly depth walked. Ticks and fills at the same instant (`tie_order_8dec/RESULTS.md`): 0 exact ties in host ns; the tie rule never acts.
- Steps 2 and 8a (`STEP2_STEP8A_RESULTS.md`): every Step 1 switch leaves orders, fills and equity equal to off on 29 and 30 Oct; run twice identical; enforce equals fixed on 29 Oct; 30 Oct thin book enforce is 65.8 USDT cheaper in one window.
- 13c (`step13c/STEP13C_RESULTS.md`): throughput 6.75 to 7.55 times the busiest recorded second; the threshold is on the ADDED hedge-path delay (under 1 ms median, 5 ms p99): each record switch adds 7 to 19 ms at the median, with single hedges of 277 to 349 ms: NOT MET (the switches are off in v1_20). Base takes 5.12 ms median, 13.3 ms at most (84 hedges; context, no budget).
- Tokyo disk guard, 8 Dec 20:17 UTC: one run's safety log (30 Oct stressed fixed) reached 4.36 GB, repeating UNWIND_VENUE_SKIPPED / AVAILABLE and RESIDUAL_DETECTED on a 0.01 SOL residual at every evaluation, and the guard stopped every open run. The flood log is gzipped in place; the run is not repeated; the rest is requeued (`tokyo_requeue_9dec.sh`, Tokyo `~/cmft_step8fix_20261209T053424`, from 05:35 UTC 9 Dec).

### 6.5 Still open, with the reason

| Item | Why open |
|---|---|
| 2.4 kill and restart in replay | A second session over the same adapters, with the feeder, shim and clock re-wired: structural, no S-step depends on it. Unit tests and the testnet drill remain the evidence. 10 Dec: the restart path has been read and a design proposed (`--restart-at`, a simulated `account_snapshot`; REMAINING_10DEC_RESULTS.md). Asked the owner; owner 10 Dec "yes build 13a and 2.4 as proposed". **BUILT** (core 07095cc, outer bfeb36e; opt-in flag only): no duplicate ids, fills booked once, position = venue's, the recovered fill hedged once, ledger split and join exact. Three findings for the owner (the SOR parent restarts from zero and over-executes; recovered resting maker orders left at the venue; an order the venue never saw holds new risk to the end): `step24_restart/RESULTS.md`. | 10 Dec: the three restart findings are fixed behind switches that are off: finding 1 (parent resume, `sor.resume_after_restart`) by the SOR session, findings 2 and 3 (`oms.restart_adopt_resting_orders`, `oms.restart_never_placed_after_s`) by the coordinator. With all three on, every killed arm ends at the 997.4 target with the gate open (`step24_restart/RESULTS.md`).
| `submit_parent` queue, shared reservations (EMS #7, 13a) | Structural (priorities and shared reservations across parents). One parent at a time today. 10 Dec: read; this needs one new per-parent state class in session.py (proposed in REMAINING_10DEC_RESULTS.md). Owner 10 Dec "yes build 13a and 2.4 as proposed". **BUILT** (core bb00599, outer 4d971cc; OFF): `sor.parents`, class `SorParentRun`, steps in risk-reducing / priority / list order, shared margin room and breaker hold. The admission queue across parents is the layer's existing priority order; no separate queue was added. |
| 5b hour-of-day, book-age and size-over-depth buckets | CLOSED 10 Dec: built, record only (core a245a06, outer dd6c43a). No profile uses it. |
| 1a caps per instrument and purpose | CLOSED 10 Dec: built, absent in every profile (core 9488905, outer b0adc97). |
| 1c full order identity on arbitrage orders (strategy id, risk class, self-trade policy) and an internal cross check between flows | CLOSED 10 Dec: built, `oms.order_identity` OFF in every profile (core f97605f, outer 0b05349). |
| J's residual term and the Almgren-Chriss deadline weight | CLOSED 10 Dec: built as `execution.hedge.plan.risk_pricing`, absent in every profile (core 33028e1, outer 34fd196). J is unchanged until a profile sets it. |
| 9a test alert | BLOCKED: the owner's destination and a yes. |
| 9b key withdrawal rights | Not checked (needs the keys; owner). |
| 6 held-out calibration gate | Data-limited: one clean held-out day does not exist (30 Oct was used before). |
| Step 2 (30 Oct: run twice, thin_book, VWAP sessions), Step 8a (30 Oct stressed enforce, s2_stressed, three-venue rotation), Step 4 at 100 SOL, S3 on 3 Dec | DONE 10 Dec (collected; `STEP2_STEP8A_RESULTS.md` requeue results, `speed_s3/SPEED_RESULTS.md` 3 Dec). p_vwap_sessions and Step 4 at 20/100 SOL send nothing: TRACED 10 Dec, both run-setup defects (VWAP profile holds its own day, declined by the look-ahead guard; Step 4 capital 1,000 USDT per venue latches the margin-warning stop at 20/100 SOL), see `STEP2_STEP8A_RESULTS.md`; 30 Oct stressed enforce ends with a 0.01 SOL open residual on v1_22 (fix on in v1_20 only). |
| 30 Oct stressed fixed (Step 8a) | NOT RERUN: it would fill the disk again (safety log 4.36 GB). |
| Safety rows repeated at every evaluation, with no rate limit, on an unclosable residual | No new code needed: the existing switch `oms.residual_events_on_change` (owner 3 Dec, queue item 4; tested in `test_core_hedge_scenarios.py`) writes a RESIDUAL_* or UNWIND_VENUE_* row only when the plan state, residual, attempts or open unwind orders change, and counts the repeats. It is OFF in v1_20, v1_21 and v1_22. The residual itself is prevented by `oms.unwind_leave_closable` (also OFF). Recommendation: turn both on in v1_20; v1_20 is PINNED, so this needs the owner's exception (GATES.md section 6 step 3). |
| Step 4 at 20 SOL made 0 orders and 0 fills | TRACED 10 Dec: the margin-warning stop latched at the first event (capital 1,000 USDT per venue not scaled with the size); run setup, not code. Open: the replay does not write the stop to any file. |
| Mac cross-host copy of the Tokyo fault arms (s2s8) | NOT RUN: the disk guard needs 4.5 GB free, the Mac had 4.3 GB. |
| Phase gates 0 to 5 | None is met yet. 0: Step 2 30 Oct and 8a pending (the unknown-state FAIL is fixed). 1: one three-venue day. 2: Step 6 data-limited. 3: S3 done on 29 and 30 Oct, no arm beats twap; 3 Dec windows and part of 8a requeued. 4: no own fills. 5: no live evidence; 13c: every record switch exceeds the added-delay budget. |

## Added in this order

- New files: this report (results only).
- New source files, classes or functions: none.
- 8 Dec update: section 6 (results only).
- 9 Dec update: rows added to 6.1 and 6.5, section 6.4 (results only).
- 10 Dec update: six rows of 6.5 updated (results only). The code is listed in REMAINING_10DEC_RESULTS.md.
