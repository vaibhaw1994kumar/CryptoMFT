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
| 13a | Parents from strategies | PARTIAL | grep | Off. One parent at a time. The admission queue and shared reservations across parents are not built. |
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

## Added in this order

- New files: this report (results only).
- New source files, classes or functions: none.
