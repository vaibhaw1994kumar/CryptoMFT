# Audit: "Adaptive Optimal Execution for SRT" (proposal of 9 Dec 2026) against the code, 10 Dec 2026

Owner, 10 Dec: "Yes, audit it". The source is `~/Downloads/SRT_Adaptive_Optimal_Execution_Proposal.docx`, read in full: 11 sections and the sources.

- **Method:** each item was mapped to the code (core `src/crypto_stat_arb`, `src/new_backtest`), to the switch registry (`new_backtest/profiles.SWITCHES`), to `perp_perp_maker_taker_v1_20.yaml` and to the committed results files. No test or replay was run for this audit.
- **Status words:**
  - **ACTIVE**: the pinned candidate v1_20 uses it in decisions.
  - **BUILT**: in the code, behind a switch that is off in v1_20, or allowed only in TEST profiles.
  - **RECORD**: written to the records, no decision reads it.
  - **PARTIAL**: part of the item exists.
  - **NOT BUILT**: absent from the code.
  - **NOT MET**: built and run, but the evidence does not pass.
  - **BLOCKED**: needs data or the owner.
- Every figure quoted is EXPLORATORY: simulated fills, no own mainnet executions.

## Verdict
- **The proposal's building blocks are mostly built:**
  - the cost chain with its terms split;
  - a closed-loop (re-optimised every slice) Almgren–Chriss parent controller, with measured risk and liquidity terms;
  - a hedge plan chooser that compares feasible candidates;
  - shadow modes that log counterfactuals;
  - a safety layer outside every optimiser;
  - stress and fault replays;
  - the proposal's metric set.
- **Its central claim is not established, and the proposal's own acceptance gate (section 9) is not met.** The claim is that an adaptive policy beats the frozen baseline on untouched data, without worse tails or completion:
  - The adaptive parent controller gains on 29 Oct and on the held-out 3 Dec. It loses on 30 Oct, by IS, by cost per completed unit and by p95.
  - Only three days exist; the seven-day walk-forward is BLOCKED on recording (D3).
  - Nothing is adopted. v1_20 still executes with the fixed hedge and no parent controller.
- **Four items are NOT BUILT:**
  1. the time to the next action as a decision variable;
  2. a search over candidate horizons;
  3. one objective joining parent pacing, hedge and residual risk;
  4. regime probabilities (only discrete regime cells exist).
- **Two items cannot be done without new data or the owner:**
  - causal own impact, which needs own executions;
  - the bounded live test.
- **The zero-signal runs are traced (10 Dec), both run-setup defects:** the VWAP-sessions parent was declined by the look-ahead guard (its 29 Oct profile recording runs into 30 Oct), and the 20/100 SOL Step 4 arms latched the margin-warning stop at the first event (1,000 USDT capital per venue). The guards are right. Open: the replay writes neither stop to a file (`sor_ems_build_7dec/STEP2_STEP8A_RESULTS.md`).

## Item by item

### 1. Objective
| Proposal | Status | Where / evidence |
|---|---|---|
| Choose speed, child size, venue and tactic continuously | PARTIAL, BUILT (TEST only) | Speed and child size: `sor.parent.algo.adaptive` (S1) and the N4 corrections, which re-solve every slice. Venue: `execution.hedge.plan_choice` with `enforce_scope: plan` (Step 7e). Tactic: `passive_seek`, SHADOW only (Step 11). None is active in v1_20. |
| Balance immediate cost against waiting risk (drift, incompletion, residual, basis, hedge failure) | PARTIAL | The parent controller prices drift: kappa from lambda, sigma and eta; measured gap sigma; delay drift (N4). The hedge chooser's score J: unknown terms priced (`weights.unknown_term_bps`); residual and deadline terms via `execution.hedge.plan.risk_pricing`, absent in every profile. Basis and hedge-failure costs are ASSUMED placeholders in the cost chain. |
| A schedule is a starting plan; reassess on fills, liquidity, volatility, venue health, deadline | BUILT (TEST only) | `adaptive_child` takes the remaining quantity and time each slice. `liquidity_multiplier` uses eta against eta_normal, with a jump guard. The breaker hold (`sor.parent.breaker_hold`) and `sor.route_health` cover venue health. Signals (order flow) are not inputs: Step 12 found R² about 0. |
| No universal horizon, participation rate or speed | PARTIAL | No fixed four-minute horizon anywhere. But the S3/N5 parent runs use one fixed 1 h horizon in 12 slices; see 4 and 6. |

### 2. The trade-off and how to measure it
| Proposal | Status | Where / evidence |
|---|---|---|
| Cost against a defined reference (arrival), size-weighted, signed | ACTIVE as a measure | N1 `is_bps` against the raw arrival mid, signed by side, both legs marked at the end mid (`s3_report.py n1`). The cost chain `metrics.COST_DICTIONARY` (N7). |
| Separate observed book walk from causal own impact | PARTIAL; causal part BLOCKED | The book walk is a separate term (`execution_walk`; full-book cost record, Step 3). Own takes are tracked (OWN-1 ledger, `own_impact: overlay`). Causal own impact is NOT identified: there are no own executions, and N3 is labelled OBSERVATIONAL. |
| Per-unit vs total impact; no blanket convex/concave claim | DONE | N3a fits the per-unit average cost b(Q/D)^δ/(1+δ) (δ 0.44). Total cost is reported separately. N0 corrected framework v2's Tier 2 label to "peak mid move" (N7). |

### 3. What SRT already had (the proposal's own list)
| Proposal's note | Now |
|---|---|
| Hedge role split, escalation | ACTIVE (v1_20). |
| Cost chain; some terms assumed, causal impact not established | Still true. The terms are split in N1, and the unexplained term is about 1e-12 bps. |
| Tier 1 book walk is a snapshot | ACTIVE. Arrival depth vs decision depth is now measured: N3e, p05 0.994, and 0.82 for delays above 5.2 ms. `arrival_depth` scales by it (BUILT, off). |
| Tier 2 observational, off as a decision model | Still off. Refit with regime cells (5b) and the depth form (N3a); `depth_form_eta` is used only past the displayed book (BUILT, off). |
| Tier 3 price shift replay-only, not validated | Still replay-only and not used in v1_20. |
| Cost of waiting studied, feeds only an optional split study | Measured more: N3b delay drift 0.23/0.83/1.00 bps at 0.1/1/10 s; N3c gap half-life 9.6 s. It feeds `measured_waiting_sigma` and `delay_drift` (BUILT, off). |
| Dynamic hedge caps by size and regime, with separate budgets | PARTIAL. Separate budgets: `execution.budgets` (EMS #6). Size-aware cap: ACTIVE (`HEDGE_CAP_SIZE_AWARE`). Arrival-cost table by size and regime (Step 6, 5b): RECORD; its held-out gate is NOT MET (INSUFFICIENT cells). |
| Residual deadlines, bounded escalation, reconciliation, alarms, refuse entry if the hedge cannot fit | ACTIVE. Hedge lifecycle deadlines and escalation; reconciliation; `incident_capture` and `operations.monitor_session_state` (paper and live). Entry refusal: `arb.entry_hedge_depth_check refuse_short` with `arb.entry_size_rule hedge_cap`. |
| Almgren–Chriss designed, not integrated; slicing did not pay | Integrated as the S1 controller (closed loop), with the N4 corrections. Still does not pay on every day: S3 and N5. Hedge-leg slicing (N2): no gain below 1,500 SOL; NOT DECIDABLE above. |
| Cont–Kukanov allocation off | Still off. `passive_seek` (Step 11) is a SHADOW only; its gate is NOT MET because there are no own fills. |

### 4. Recommended architecture
| Proposal | Status | Where / evidence |
|---|---|---|
| **State estimator** (causal snapshot of depth, spread, volatility/regime, order flow, venue health, fees, queue, inventory, margin, remaining quantity, deadline) | PARTIAL | `ORDER_VERDICT` carries book identity (sequence, exchange and receive times; EMS #9). Also: `SESSION_STATE`, regime cells at decision (5b), `AdverseFeatures`, `sor.route_health`, queue v2, residual state, margin tiers (D1), and the parent's remaining quantity and deadline. **Regime PROBABILITIES: NOT BUILT** (discrete cells only). Order-flow signal: RECORD only (Step 12: no predictive power). |
| **Cost forecasts:** (a) book walk by quantity and venue | ACTIVE | Tier 1, `split_taker`, full-book cost (Step 3). |
| (b) adverse move over notification, processing and routing delay | BUILT / RECORD | `timing.processing_ms` is ACTIVE in v1_20 (it charges the delay). The forecast is the arrival-cost table (Step 6, RECORD). The delay drift (N3b) is measured; `delay_drift` record/use is BUILT, off. |
| (c) cost of waiting | BUILT (off) | `measured_waiting_sigma` (N4); J's residual term `risk_pricing` (absent). |
| (d) fill and completion probability | PARTIAL | `EmpiricalFillModel` drives the simulator. The result contract's probabilities are RECORD only. No decision reads a completion probability. |
| (e) fees, funding, basis, failure cost | PARTIAL | Fees and funding: ACTIVE (core ledger, economics gate). Basis and failure or recovery cost: ASSUMED placeholders. |
| **Decision variables:** child quantity | BUILT (TEST) | `adaptive_child`. |
| time to next action | **NOT BUILT** | Slices are on a fixed grid (e.g. 300 s). Only the size per slice adapts. |
| price limit / aggression | ACTIVE + BUILT | Price caps and `ioc_policy` are active. Parent escalation `behind_ioc` and enforce cap tightening are BUILT. |
| passive vs marketable | BUILT (SHADOW) | `passive_seek`. |
| venue or split | BUILT (TEST) | `enforce_scope: plan` sends the winner's pieces and chunks. |
| pause entries, escalate a hedge | ACTIVE | Breaker, `new_risk_hold`, kill switch, hedge escalation, and `breaker_hold` (BUILT). |
| **Objective:** expected cost + residual-risk penalty, subject to deadline, cap, margin, venue, rate and risk limits | PARTIAL | The parent and the hedge have two SEPARATE objectives. Parent: AC cost + lambda·variance. Hedge: J with `risk_pricing`. **One joint objective: NOT BUILT.** The constraints are enforced outside both objectives (good, per the next row). |
| **Rolling re-optimisation** (act, ingest, re-solve) | BUILT (TEST) | The adaptive controller re-solves on every slice with the remaining x and tau. S3 found and fixed the OMS reading the fixed schedule (`IntentObserver.adaptive_due`). |
| **Safety layer outside the optimiser** | ACTIVE | OMS and EMS risk reservation, price caps, margin, the kill switch and stale-book checks refuse independently. Enforce may only tighten a cap, never loosen it. |

### 5. Mathematical framing
| Proposal | Status |
|---|---|
| cost + λ₁ residual risk + λ₂ deadline penalty that rises as time shrinks | BUILT for the hedge (`execution.hedge.plan.risk_pricing`: a priced residual z·σ·√(T−t)·q·P and an ageing AC deadline weight), absent in every profile. For the parent, AC's lambda term plays λ₁; there is no separate λ₂. |
| Convex solver where convex; candidate comparison for discrete choices | Candidate comparison is BUILT: the plan chooser ranks feasible routes, splits and chunks. No convex solver; the parent uses AC's closed form. |

### 6. ML and optimisers
| Proposal | Status |
|---|---|
| ML to forecast inputs (adverse move, depth survival, impact, fill likelihood, cost of waiting), causal features | PARTIAL. Statistical fits, not ML: N3a–h, the Part C impact fit, Step 6 tables. S4's learnt table (in the spirit of Nevmyvaka, Feng and Kearns, `rlexec.pdf`) ran OFFLINE and was not adopted: it loses on held-out data and only cuts the tail. |
| Explicit constrained optimiser over a small feasible grid | BUILT (plan chooser). |
| No Adam or generic optimiser as the runtime policy | Complied: none is used. |
| Never train the policy on simulator P&L | Complied (standing rule: never train on the simulator's own fills). |
| Compare candidate horizons under the same constraints | **NOT BUILT.** S3/N5 compare pacing within one fixed 1 h horizon. S2/S3's fast, sweep and chunk arms are a crude speed comparison, not a horizon search. |

### 7. CoinRoutes ideas
| Idea | Status |
|---|---|
| Passive first, signal-aware pricing, rising aggression near the target | PARTIAL. Rising aggression: parent escalation (`sor.parent.algo.behind_ioc`). Passive first: `passive_seek` SHADOW. Signal-aware pricing: none (no signal has power, Step 12). |
| Crossing cost vs forecast waiting cost (Smart Post) | BUILT as `passive_seek` (SHADOW); gate NOT MET (no own fills). |
| Time pace, POV, scheduled, consolidated liquidity | Time pace: TWAP (ACTIVE in TEST parents). POV: participation caps (`arb.participation_max`, 1a child caps). **The VWAP-sessions parent sent nothing on 30 Oct: declined by the look-ahead guard, its profile recording holds 30 Oct prints (run setup, traced 10 Dec).** Consolidated liquidity: `consolidated_levels` BUILT. |
| Hedge clock starts at the maker execution, including notification delay | BUILT: `oms.hedge_clock_venue_time` (Step 1e) starts the deadline clock at the venue's execution time. **Off in v1_20**, so the clock still starts at local receipt. Turning it on in v1_20 needs the owner's exception to the pin. |
| Recreate on SRT data with untouched chronological holdouts | Done for 3 Dec only (see 9). |

### 9. Implementation plan
| Step | Status |
|---|---|
| Audit baseline: mark each feature decision-active, record-only or off | DONE: `STEP0_SWITCH_STATE.md` and the SWITCHES registry (every row says active, record or off). This file adds the proposal's view. |
| Fix cost attribution (walk, pre-arrival move, delay drift, fees, funding, opportunity, residual/unwind; mark unknowns) | DONE for parents: the N1 chain (walk, delay, quote rest, routing, notification, fees, opportunity, unexplained ~1e-12). Unknown terms are marked (J `unknown_term_bps`). Residual and unwind cost is in the paired lifecycle P&L, not a separate term. PARTIAL there. |
| Calibrate on synchronised book and lifecycle events; own executions if authorised; by size, venue, regime, delay; with uncertainty | PARTIAL / BLOCKED. Observational fits with intervals: N3, Part C, Step 6. No own executions (testnet drills only, Step 10). Step 6's held-out gate NOT MET (INSUFFICIENT cells). |
| Shadow optimiser logging counterfactuals vs TWAP and the fixed hedge | DONE: adaptive shadow (S3: shadow = twap to the last digit), plan-choice shadow (8b: shadow = fixed in all 6 windows), passive_seek shadow. |
| Walk-forward (chronological splits, day bootstrap, stress: liquidity loss, unknown acks, partials, outage, fast moves; frozen versions) | PARTIAL. Splits: fit 29 Oct, select 30 Oct, hold out 3 Dec. Frozen trees and pre-registrations (S3, N2, N5). Stress: thin book, stressed, venue down, Step 2.3 faults, 2.4 restarts, 8a fast moves. **A real walk-forward needs at least 7 days: BLOCKED (D3).** |
| Acceptance gates (better net cost without worse tails, unhedged time, completion, duplicates, recovery; separate evidence lanes) | Defined (Step 13d phases 0–5, the S3/N5 pre-registrations). **None met.** The lanes are separated: mechanics, calibration, economics. |
| Controlled rollout (replay → shadow → bounded live test with approval) | Replay and shadow DONE; testnet drills DONE (Step 10, MET as written). **Bounded live test: NOT STARTED (needs the owner's approval, keys and limits).** No dynamic splitting or Tier 3 shortcut is on in v1_20. |

### 10. Metrics
| Metric | Status |
|---|---|
| Arrival IS, bps and quote currency | DONE (N1: `is_bps`, `paired_lifecycle_pnl_usd`). |
| Book walk vs own incremental impact | Book walk DONE. Own impact BLOCKED (no own fills). |
| Cost of waiting and latency drift by delay, regime, liquidity, size, direction | PARTIAL: by delay, size and direction (N3b, N3e, Step 6). Regime cells exist, but most cells are INSUFFICIENT. |
| Completion, time to completion, maker/taker mix, partials, missed opportunity | DONE (N1: completion, escalation share, opportunity term). Time to completion is in the parent records. |
| Residual, amount-time unhedged, hedge completion time, tail exposure, escalation, unwind cost | DONE except unwind cost as its own term (N1: `amount_time_unhedged_base_s`; Step 8a collector: chains, detect and safe times). |
| p50/p95/p99, CVaR-style tail, intervals over independent days | DONE as measures (N1: p95, p99, `tail_mean_beyond_p95`). Intervals over 2–3 days only: descriptive, not informative. |
| Against frozen baselines on untouched data, with fees, funding and paired lifecycle P&L | 3 Dec only (S3; the N5 3 Dec windows NOT RUN). Funding is in the economics and the 30 Oct funding gate. |

### 11. Recommended decision
- The proposal says: do not replace execution with Adam, a generic solver or fixed-horizon slicing; first make the cost chain decision-useful and calibrated, then build a rolling constrained optimiser.
- **The code follows that order:**
  - the cost chain is split and labelled;
  - the optimisers are rolling and constrained, behind switches;
  - the safety layer is independent;
  - nothing replaced the fixed hedge in v1_20.
- **What remains is the evidence:** independent calibration (more days, own fills) and a held-out win on every day.

## Gaps, in the order I would close them
1. **Data (BLOCKED):** the D3 seven-day recording, then a walk-forward over the controller, `passive_seek` and the arrival table. Needs the owner: Tokyo disk or the Singapore key.
2. **Defect:** trace why the VWAP-sessions parent and the 20/100 SOL Step 4 arms produce no signal at all. Code read plus one short replay; no new feature.
3. **NOT BUILT, small:** time to the next action as a decision variable. One more output of `adaptive_child`, behind a switch.
4. **NOT BUILT, small:** a candidate-horizon comparison under the same constraints. A run setting plus a pre-registered S-run; no runtime change.
5. **NOT BUILT, larger:** one joint objective over parent pacing and hedge risk (λ₁, λ₂). A design choice for the owner.
6. **NOT BUILT, optional:** regime probabilities instead of cells. Only worth it once a regime shows power.
7. **Owner decisions:**
   - `oms.hedge_clock_venue_time` in v1_20 (an exception to the pin);
   - a bounded live test (approval, keys, limits).

## Added in this order
- New files: this audit (results only).
- No source file, class or function. No test or replay run.
