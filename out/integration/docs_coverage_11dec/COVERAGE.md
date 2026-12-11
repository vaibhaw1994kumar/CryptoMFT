# What is built, even if off: the EMS/SOR document set against the code (11 Dec 2026)

User, 11 Dec: "please look at the entire set of documents, see what is built in our codebase, even it is off".

This is a reading of the code, profiles and committed results at core d318d11 / outer 636da24. No test, replay or venue order was run for it. Candidate v1_20 is pinned at 5545f5b0 (the 10 Dec switch-on). Every figure quoted is EXPLORATORY: simulated fills, no own mainnet fills.

## The six files are three documents and one review

| File | What it is |
|---|---|
| EMS and SOR Design Report_old.pdf | Design report (Vik, 6 Dec), 29-page version. Longer than the 26-page export the 10 Dec review read; section A lists the additions. |
| Institutional SOR, EMS and Hedge-Cost Model Implementation Plan.pdf and `_new.pdf` | One document (byte-identical copies, Vik, 7 Dec, 34 pages). |
| Optimal Execution Speed ... .pdf and `_old.pdf` | One document (Vik, 8 Dec, 38 pages). The text is the same; only spacing differs. |
| EMS_SOR_REVIEW_10Dec.pdf | Our own review of 10 Dec (`out/integration/ems_sor_review_10dec/`). Its claims were re-checked here, not taken as requirements. |

Not included: `Implementation Check Sizing, Book Holes, Impact Model and the 18 Nov EMS Review.pdf` (11 Dec), which is in Downloads but was not attached.

## Answer in short

| Document | Rows | ON | OFF | NOT RUN | PARTLY | NOT BUILT | NOT TRACED |
|---|---|---|---|---|---|---|---|
| A. Design report (29 pp) | 74 | 23 | 28 | 8 | 13 | 2 | 0 |
| B. Implementation plan | 103 | 20 | 19 | 6 | 45 | 9 | 4 |
| C. Optimal execution speed | 60 | 7 | 30 | 2 | 12 | 9 | 0 |

Status words, as in the 6 Dec status file:
- **ON**: on in v1_20, or always on.
- **OFF**: built, off in v1_20. That covers TEST profile only, set per run, shadow, or record only.
- **NOT RUN**: built, but unit tests only, or no value produced on recorded data.
- **PARTLY**: only part of the item is built.
- **NOT BUILT**.

The design-report table counts a row as OFF only if it ran at least once on recorded data. Otherwise that row is NOT RUN. The other two tables put such rows under OFF.

- **Most of what the documents describe is built:**
  - The EMS core is on in v1_20.
  - The SOR (parents, TWAP and VWAP, the router per slice, venue budgets, admission caps, child caps, route checks, parent resume) is built and off in v1_20. It runs only in TEST profile v1_22 or through per-run settings.
- **Nothing in the speed controller makes a decision in v1_20.** The adaptive pair-parent controller, the plan chooser and the IOC policy are all off. No `sor.parent.*` key is set in any of the three profiles.
- **Phase gates of the implementation plan:**
  - Gate 1 is MET, on thin evidence: one three-venue day at 1 SOL, 18 hedges, Binance only.
  - Gates 0, 2, 3, 4 and 5 are NOT MET.
- **Acceptance of the optimal-execution document:** no arm is adopted. The controller loses on 30 Oct, and the reinforcement-learning switch-on condition and the hedge-leg build condition are not met.
- **Largest gaps across the set:**
  1. No SOR parent has reached a venue, and there is no mainnet adapter.
  2. Six of the route cost terms the plan says to fill are still `None` in `session.route_inputs` (session.py about line 2475): adverse selection, missed hedge, latency drift, capital, tail and residual. The hedge-cost estimate is recorded beside them, not used in them. Re-checked.
  3. The hedge-leg controller (`execution.hedge.adaptive_schedule`) is NOT BUILT; the owner skipped N2. The reinforcement-learning capability (a learnt table behind a switch) is NOT BUILT.
  4. A replay keeps only counts of the PARENT_ROUTE_DECISION and PARENT_SLICE rows, never the rows themselves. So a parent's routing cannot be rebuilt from its run files. Re-checked: no committed results file holds these rows.
  5. v1_20 is outside the plan's 1 ms / 5 ms added-delay budget. The hedge-cost record switches cost about +7 and +8.5 ms median on the hedge path (owner accepted).
  6. The pinned cost table has a single regime ("all") and only p50/p75/p95. The regime cells, the arrival features and p90/p99 are built but never used in v1_20.
- **Claims of the 10 Dec review that are wrong or overstated** (section A.4):
  - "margin headroom only in v1_22": v1_20 runs a per-venue free-margin stop.
  - `route_fallback` "seen on data": its only contact with data was a crash.
  - "parents from strategies": a parent can carry a strategy id, but no strategy code opens one.
- **Five rows of the design report's "Every switch" table are out of date.** File alerts, the fee normaliser, the markout denominator, the open basis and the monotonic clock are now on in v1_20, v1_21 and v1_22. Re-checked in the profile files.
- **A stale note:** the SWITCHES note on `execution.hedge.schedule` still says the schedule is not built.

How this was checked:
- Three read-only passes, one per document, each re-checked at the current head and starting from the earlier audit where one existed:
  - the design report from our 10 Dec review;
  - the plan from `sor_ems_build_7dec/AUDIT_8DEC.md`;
  - the optimal-execution document from scratch, reusing `optexec_n_10dec/SRT_PROPOSAL_AUDIT.md` where the items overlap.
- I re-checked these claims against the profiles and code myself:
  - no `sor.parent` key is set in any profile;
  - the five switch-table rows are on;
  - the route cost terms are `None`;
  - the restart switches are absent from all three profiles;
  - no results file holds PARENT_* rows.
- I did not re-check every other row.

Working-tree note: the outer working tree shows 1,038 committed results files deleted and not committed: `sor_ems_build_7dec/` (812 files), `c4_30oct_fullday_funding/`, `phase3_build/` and `cost/`. They are not in `discarded/`. This audit read them from head and did not restore, move or commit anything about them.

# A. EMS and SOR Design Report


Read only. Nothing edited, run or committed. Code read at core d318d11 and outer 636da24. Since the 10 Dec review (core 7b36c3b), core has two commits: 7613d07 moved `TestnetVenueAdapter` from sdk.py to testnet.py, and d318d11 changed build files only (no .py file). Results were read from the working tree or from the HEAD copies of `sor_ems_build_7dec`.

Profiles checked by loading the YAML: v1_20 (CANDIDATE), v1_21 and v1_22 (TEST). The switch column gives v1_20 / v1_21 / v1_22; "-" means absent, which is off.

**Status rule** (applied the same way on every row):
- **ON**: on in v1_20, or always on (no switch).
- **OFF**: built and off in v1_20, with a session caller, and run at least once on recorded data. That run can be from a TEST profile, a run input (`--set`) or a shadow record.
- **NOT RUN**: built and off in v1_20, but tested by unit tests only. This also covers code with no session caller, and code whose only data run never exercised it.
- **PARTLY**: part of the item is built.
- **NOT BUILT**.

Proof level (unit tests, recorded day, testnet) goes in the evidence column, not in the status.

---

### 1. What the 29-page version adds or changes against the 26-page export

None of these were in the 6 Dec or 10 Dec review. The diff ignores whitespace.

The 29-page version is the revision made after the 6 Dec review. Items 3, 4, 7, 8, 9 and 13 take up that review's section 6 recommendations 1 to 5 and 7: the real risk-gate places, the adapter names, the code's state list, the Bybit names closed, and the restart latch and operator reset.

What it did not take up:
- Recommendation 6 (describe the candidate's route as fixed two-venue with shadow records) is only partly taken up: item 10 adds the three-venue route map.
- Recommendation 3 (the layer as a risk gate with its venue counted) appears only inside the new gates section.
- Whether the order-path figure was redrawn (recommendation 8): NOT TRACED. The text export has no figure.
- The liquidation-alarm operator clear (7 Dec) is still described as missing.

1. **New summary paragraph, "How this report counts a feature".** Every built switch counts as part of the design. The old line ("only in v1_22; v1_20 has no sor block") is gone.
2. **New results table.** It has three fixed-code rows: TWAP router step 95.2% / 68% maker / −5.25 bps; fixed pair 95.0% / 59% / −5.29; VWAP 88.4% / 71% / −4.56. The two pre-fix rows are kept. A new "How to read" note covers the Singapore run on 6 Dec at 22e6d9b, the 8,000 SOL cap, about −1.7 bps gross basis, and no impact.
3. **"What is not proven" gains two lines.** `ems/risk_gate.py` is off in every run, and the checks run inside the OMS. There is no mainnet adapter.
4. **Bybit self-trade and forced-deleverage names.** "Wrong in the code" becomes "corrected 6 Dec in 22e6d9b; none seen on a live response". This changes the summary, the state section, three coverage rows and the gaps list.
5. **VWAP.** "Never run" becomes "run once, OKX missing from its profile". This changes the summary, a coverage row (now Run in simulation), the not-run list and the gap list.
6. **A note on names.** The adapters are named as `sdk.py` plus the `testnet.py` transports, and `oms.py` is named as the guidance's child manager.
7. **Layer table, two rows rewritten.**
   - Pre-trade gate: `validate_pretrade` in `oms.execute`, the layer's `admit` and `plan_opened`, and the `_dispatch` stops; `risk_gate.py` sits behind `risk_gate_mode`.
   - Adapters: `QueueAwareVenueAdapter` in replay and paper; `sdk.TestnetVenueAdapter` on testnet; no mainnet adapter.
8. **Child state list.** Replaced by the code's `models.OrderState` list. A self-trade expiry is now "a reason on a final state".
9. **New section, "Gates and stops on the order path".** It covers:
   - the package gates;
   - separate checks for hedges and unwinds;
   - `layer_route_mode: enforce`;
   - an off-map hedge refused in any mode;
   - `persist_stops` with `operator_control`;
   - `unwind_maker_venue_first`.
10. **Mode 1 row.** Adds "with three venues the route map names each maker venue's hedge venue".
11. **New section, "Every switch, and where it is on today".** 19 rows, plus a new list of 5 "Switches that cannot be on together".
12. **Coverage totals restated.** Now 32 built and 3 not built; of the 32, 6 proven, 17 sim, 8 not wired or not run, 1 differs. It was 7 / 15 / 9 / 3 / 1.
13. **"Every order goes through the risk gate"** drops from Proven to Run in simulation. Hedges are now described as separate.
14. **"Algo never picks an exchange"** now cites the router step's 95.2%.
15. **New results section, "The same parent on the fixed code".** Four arms: router step, fixed pair, cancel sweep off, VWAP.
16. **Sources line.** The core changed twice while the report was written; heads 2645af8 / fb8b290.
17. **Not-run list, open-gap list, router limits and code gaps reworded** to match items 2, 5 and 15. For example, the router step cost the same as the fixed pair, and only one window ran on the fixed code.
18. **Layout.** 26 → 29 pages.

---

### 2. Coverage table

Columns:
- **chg** = changed since the 10 Dec review?
- **new** = the row is new in the 29-page version (never reviewed).

#### A. The document's 35 coverage rows, in its order

| # | Document item (short) | Status | Where (file:function) | Switch v1_20 / v1_21 / v1_22 | Evidence | chg |
|---|---|---|---|---|---|---|
| A1 | Every order goes through the risk gate | ON | `oms.py:OMS.execute` → `risk.py:validate_pretrade` (oms:4086), `ems/layer.py:IntentObserver.admit` (4124) and `plan_opened` (4163); `session.py:_dispatch_checked` stops. Hedges and unwinds: `oms.py:_hedge_dispatch_refusal`, size-aware cap, instrument rules, rate tier | `execution.risk_reservation` enforce / enforce / enforce | v1_20 recorded days; `ems_cases` (0 off-tick, which shows price discipline, not a gate) | no; row changed in the 29-page version (new) |
| A2 | One state machine per child; unknown blocks replacement; late fills booked | ON | `models.py:OrderState`, `oms.py`, `order_state_machine.py` | `hedge_faults.query_before_replace` true, `late_fill_after_close` reopen (all three) | 17 amend cases; testnet 4 Dec; Step 10 testnet 7 Dec: A, B, B2, T1 PASS (`sor_ems_build_7dec/STEP10_RESULTS.md`) | no |
| A3 | Hedge fires on the maker fill, no strategy round trip | ON | `oms.py:_hedge_open_chain` → `_hedge_try_dispatch` (5921) | `arb.dispatch_mode` fill_triggered (all) | recorded days, 1.4 to 7.7 ms in sim | no |
| A4 | Same code in replay and live; decisions recorded with inputs | ON | one `TradingSession`; `ems/venue_selector.py:route_record` (935) | `session_monotonic_clock` true / true / true | `ems_routing_4dec/EMS_ROUTING_RESULTS.md` (134/134, 311/311); Step 9c, two equal hashes. Open: paper-vs-replay fill parity 2 of 4. The document's "the clock fix is off" has been out of date since 7 Dec. | no |
| A5 | Algo and router as separate classes | PARTLY | separate pure functions in `ems/venue_selector.py` (owner's no-new-class rule) | - | - | no |
| A6 | Client order ids ≤ 36 characters, journaled before send | ON | `models.py:stable_id` (uuid5, 36 characters); `testnet.py:_okx_cl` about line 1552 (OKX: 32 hex); `plan_store.py` | - | Step 10 testnet orders accepted; no explicit length check | yes: the review cites testnet.py:1319-1325, which moved about +235 lines with 7613d07 |
| A7 | One positions service | PARTLY | `risk.py`, `margin.py`, `borrow.py`, `ems/risk.py:ReservationBook`: shared objects in one process, not one service | - | recorded days | no |
| A8 | Parent with the minimum fields; purpose on every child | OFF | `ems/intent.py:PARENT_FIELDS`, `PURPOSES`; `session.py:_sor_step_one`; purpose on non-parent orders via `oms.order_purpose` | `sor.parent` - / - / - (run input); `oms.order_purpose` - / - / - | `SorPart2ParentExecutor`; rec3v USD 500k parent (`sor_desk_5dec/SOR_DESK_RESULTS.md`); `order_purpose` on a v1_20 window with no trade, and the Step 10 testnet drill (Binance per-order modes) | no |
| A9 | Admission: symbol cap summed across venues, gross | OFF | `ems/layer.py:_open_parent` (810); `session.py:_sor_step_one` `admission_limits` | `sor.symbol_cap_usd` - / - / SOL 500,000; `admission_limits` run input | SOR_DESK reduce and pass verdicts | no |
| A10 | Reserve capacity at admission | OFF | `_open_parent` `reserve_at_admission`; `leg_venue_rooms` | run input | SOR_DESK (no leaked reservations); 13a smoke | no |
| A11 | Algo name and parameters on the parent | OFF | `ExecutionIntent.algo` | run input | `SorPart7TwapVwap`; rec3v | no |
| A12 | Feasibility: reduce or decline; USD 20k minimum for entries only | OFF | `venue_selector.py:schedule_refusal` (1417); `_open_parent` | run input (`entry_min_usd` default 20000) | `SorPart2ParentExecutor`; rec3v | no |
| A13 | Margin plan 50% and pause 60%; budget drift at 5 points | OFF | `session.py:_sor_margin_step` (~2113); `margin.py:initial_margin_use`, `margin_room_base`, `venue_budget_drift` | `sor.margin` - / - / {0.5, 0.6, drift 5}; `sor.venue_budgets` - / - / 40/30/20/10 | `SorPart4MarginCapital`; rec3v (margin room bound 98 slices); v1_22 vs v1_21 over 180 min (2 drift rows). v1_20 has its own per-venue free-margin stop (`oms.session_limits.margin_warning`) | no |
| A14 | A child takes ≤ 10% of the depth inside its cap (and ≤ 10% of printed volume, and the USD band) | OFF | `session.py:_sor_slice` `depth_cap` with `child_caps_setting`; `venue_selector.py:PARENT_CHILD_CAPS`, `CHILD_MARKET_SHARE`. `hedge_schedule` mode "parent" still has no caller | `sor.parent.child_caps` - / - / - (run input) | STEP1 1a: 29 Oct v1_22, largest child USD 167k → 50k; `SorPart7Fix` per instrument and purpose (10 Dec). The document's "Built, not wired" has been out of date since 7 Dec | no |
| A15 | At expiry: cancel, wait for final states, report | OFF | `session.py:_sor_step_one` (PARENT_EXPIRY_PENDING ~3050), `_sor_expiry_report` (PARENT_EXPIRED) | run input | rec3v: final states in 0.02 to 0.05 s | no |
| A16 | One-leg parent whose fills stand | NOT BUILT | `session.py:2636` refuses `hedge_ratio` ≠ −1 | - | - | no |
| A17 | A market-making quote as a standing parent, amended in place | PARTLY | `ems/layer.py:retarget` (950) is now called by `sor.parent.amend` (it reduces a desk parent only). The quote path (`_apply_quote_action`) builds no parent; the D14 design note is NOT BUILT | `sor.parent.amend` - / - / - | STEP1 1g: 29 Oct, USD 500k → 300k, one PARENT_AMENDED; `SOR_DESK_RESULTS.md` D14 | no |
| A18 | Mode 1, fixed exchanges | ON | fixed pair; v1_20 is two-venue, with no `hedge_venue_of` | `execution.routing.mode` shadow / shadow / shadow; route map is a run input | full recorded days; 3-venue v1_20 + map, 0 off-map (EMS_ROUTING_RESULTS) | no |
| A19 | Mode 2, hedge venue chosen at fill | OFF | split mode: `venue_selector.py:split_hedge` (778), `settle_split_hedge` (892); `dynamic_role`: `decide_dynamic_route` (685) | only in `perp_perp_test_routing_split` / `_dynamic_role` | EMS_ROUTING_RESULTS (4 Dec Tokyo); 4-arm desk day | no |
| A20 | Mode 3, best net cost | OFF | `rank_routes` (484), `route_score` (475), `session.py:route_inputs` (2369). In v1_20 it only writes shadow records | shadow (all) | `B4B5ShadowRouting`; 61 shadow records | no |
| A21 | Mode 4, split across venues | OFF | `split_hedge`, `split_taker` (102) | test_routing_split; router step behind path | 1 SOL → Binance 0.58 / OKX 0.42; rec3v taker slice split over Bybit and OKX | no |
| A22 | The algo never picks a venue | OFF | `session.py:_sor_route_children` (3504) → `route_slice` (544) | `sor.parent.algo.router` per_slice (run input) | SOR_DESK fixed-code arms (95.2%) | no |
| A23 | Behind means a price-capped IOC | OFF | `route_slice` behind → `split_taker`; fixed path in `_sor_slice`; `behind_ioc` default true; `behind_cost` and `behind_no_depth` (7 Dec, off) | run input | rec3v: 31 capped IOCs, none above the cap; `SorPart7Fix` | no |
| A24 | No hard-coded venue roles | OFF | `decide_dynamic_route`; `arb.respect_route_map`. v1_20 still sets `arb.maker_venues` [bybit] | `respect_route_map` true (all); `dynamic_role` test profile only | `D3DynamicRoleWired`; an OKX maker order filled 5 times (one arm) | no |
| A25 | Unhealthy inputs: stop, reduce, reconcile; fall back to mode 1 | OFF | `venue_selector.py:route_fallback` (637), from `decide_dynamic_route` and the `split_hedge` plan record; `sor.route_health` (ack delay, reject share) | `sor.route_health` - / - / - | `BATCH4` tests. On data only once, Tokyo 30 Oct stressed enforce: it took the NO_ROUTE branch and crashed (KeyError); fixed in e27b510; the rerun finished 10 Dec with no fallback count reported. `route_health` ran once with bounds no venue fails (gaps8b6) | no |
| A26 | A new rule runs report-only first | ON | `execution.routing.mode` shadow | shadow (all) | 61 records, 2 differ (3.3%) | no |
| A27 | Fees at the account's actual tier | PARTLY | start check `oms.account_fee_check` + `fees.verify_account_fee_rates`; `tier_table` read_at_start. Routing and booking use `fee_presets` | `account_fee_check` true (all); `fee_presets` bybit_perp_supreme_vip / binance_perp_vip9 | unit tests; never run with production keys | no |
| A28 | Do not trade against our own quote | PARTLY | Internal check: `oms.py:_self_cross_check` (3603), from `_dispatch_leg` (4319, taker legs and hedges) and the unwind (2001), ON. Venue STP: `capabilities.py:stp_mode` (227) and `testnet.py:_stp_fields` (517), OFF. Router preference `session.py:_sor_self_cross_cap`, NOT RUN | `oms.order_identity` true (all); `sor.stp` - / - / {}; `sor.self_cross_preference` - / - / - | Step 10 testnet (v1_20 + `sor.stp` override): Bybit PREVENTED, Binance PREVENTED but not labelled STP, OKX not exercised. `GapRow3OrderIdentityAndSelfCross`; `order_identity` not yet measured on a window with a trade. The document's "no order sent on a venue" has been out of date since 7 Dec | no |
| A29 | Rank on measured results by venue, size band and tactic | PARTLY | arrival-cost table (`ems/layer.py:fit_dynamic_cap_table`, `metrics.ARRIVAL_FEATURES`); `execution.hedge.cost_estimate` (record only) | `cost_estimate` record (all) | Step 6 fit, Step 13c. No own fills, no cut by tactic, not used to rank | no |
| A30 | TWAP with varied slice time and size | OFF | `venue_selector.py:hedge_schedule` twap, `jitter_seed` (1000-1060) | run input (jitter default true) | rec3v, 12 slices; `SorPart7Fix` | no |
| A31 | VWAP with a 5% live-volume cap | OFF | `hedge_schedule` vwap; `live_cap` in `_sor_slice`. The profile builder `volume_profile` (1369) is called through `sor.parent.algo.profile_sessions`, and that path is NOT RUN | run input | Singapore 6 Dec: 88.4% filled, pasted shares. Both `profile_sessions` runs were declined by the look-ahead guard (STEP1 1g; STEP2_STEP8A trace) | no |
| A32 | Self-trade expiry as a final state | OFF | `oms.py:3322` SELF_TRADE_EXPIRED; `venue_semantics_perp` BYBIT_SMP names | `sor.stp` - / - / {} | Step 10: Bybit `self_trade_expired` 1 event, and `EC_BySelfMatch` / `CancelBySmp` CONFIRMED on testnet. Binance 0 (an expiry is not told apart). OKX UNVERIFIED. The document's "Built, not run" and "names unconfirmed" are out of date | no |
| A33 | Position, balance and liquidation events forwarded | NOT RUN | `private_stream.py:PrivateStreamRouter` (`forward_account`); `paper_live.py:297` | `sor.private_account_events` - / - / true (live sessions only; v1_22 cannot send) | `test_private_stream`; never on a venue | no |
| A34 | Spot and spot margin with borrow | NOT RUN | `session.py:_sor_inventory_refusal` (2758), `borrow.py:BorrowEngine`, `borrow_bps` via `route_financing`. No OKX spot transport (testnet.py has `BinanceSpotTestnetTransport` only) | `route_financing` - / - / 3600 s | `SorPart3SpotBorrow`; no spot day | no |
| A35 | 40 underlyings | NOT BUILT | one `cfg.instrument_id` per session | - | 10k events/s burst failed (4 Dec); idle Tokyo 6.75 to 7.55x the busiest second (13c) | no |

#### B. Design-section items not in the coverage list

| # | Document item (short) | Status | Where (file:function) | Switch v1_20 / v1_21 / v1_22 | Evidence | chg |
|---|---|---|---|---|---|---|
| B1 | Purpose sets the gate permission and the rate tier | OFF | `ems/intent.py:purpose_reduces_risk`, `rate_limits.py:PURPOSE_TIER` (parent children only unless `oms.order_purpose`) | via `sor.parent` (run input) | `SorPart2ParentExecutor`; rec3v | no |
| B2 | Admission by venue room | OFF | `_open_parent` `admission_venue_room` (layer:747, 818) | run input | SOR_DESK reruns with D11 / D12 | no |
| B3 | Per-parent residual bound and hedge deadline (PARENT_RESIDUAL_BREACH) | OFF | `oms.py` parent residual check (2353-2390); `config.py:379` | `sor.parent_max_residual_base` - / - / 150; `parent_hedge_deadline_s` - / - / 5 | `SorPart2ParentExecutor`; set in every v1_22 parent run. Whether a breach fired on data: NOT TRACED | no |
| B4 | Leverage brackets re-read before admission | NOT RUN | `session.py:_sor_bracket_refusal` (2742). A replay writes PARENT_BRACKETS_NOT_REREAD | needs an account reader; no parent has run on testnet (Step 10 mismatch 1) | `SorPart4MarginCapital` | no |
| B5 | Inventory or loan check before a parent opens | NOT RUN | `session.py:_sor_inventory_refusal` | `sor.parent.inventory` (run input) | `SorPart3SpotBorrow` | no |
| B6 | Liquidation alarm latches; an operator clears it | PARTLY | latch: `private_stream.py` (needs `private_account_events`), NOT RUN. Clear: `private_stream.py:clear_liquidation_alarm` (344), `session.py:OPERATOR_ACTIONS` (1679, 6 actions), `paper_live.py:poll_operator_requests`, ON | `operations.operator_control` true / - / -; `private_account_events` - / - / true | unit tests (Step 1d). The document's "no operator command calls it" has been out of date since 7 Dec. In v1_20 the clear has nothing to clear | no |
| B7 | Hedges and unwinds have their own checks | ON | `oms.py:_hedge_dispatch_refusal` (5813); `execution.hedge.cap` size_aware; `instruments.validate_order`; the rate tier never refuses a hedge | always on (all) | recorded days | new |
| B8 | `layer_route_mode: enforce` (the layer's venue is enforced) | NOT RUN | `session.py:401/569` → `oms.route_mode`; `ems/layer.py:route_venue` (1344) | no profile key; the replay passes count | `test_session_replay` only | new |
| B9 | A hedge off the route map is refused in any mode | ON | `oms.py:_dispatch_leg` ROUTE_HEDGE_MISMATCH (~4276) | `respect_route_map` true (all). Does nothing in v1_20, which has no map | EMS_ROUTING_RESULTS 3-venue run: 0 off-map | new |
| B10 | Stops survive a restart; a named operator reset clears them | ON | `operations.persist_stops`, `operator_control`; `session.py:operator_action` | true / - / - (not in v1_21 / v1_22) | unit tests; `v1_20_promote_6dec`. Whether the 7 Dec testnet restart drill restored a latched kill switch was not settled | new |
| B11 | Unwind on the maker venue first | ON | `oms.unwind_maker_venue_first` | true / true / true | `v1_20_promote_6dec` | new |
| B12 | Tactics: PASSIVE (S0, 15 s), IOC_CAPPED, MARKET_BANDED | ON | `ems/tactics/passive.py:decide_reprice`; `execution.primary.reprice`; `execution.hedge.tactic`; `execution.unwind.tactic` | all on | recorded days | no |
| B13 | A parent's child follows the parent, not the arb quote rules | OFF | `session.py:2695-2702` (`child_rules`, `child_max_age_s`); `strategies/arb_strategy.py:2077` | run input (default parent) | fixed-code arms: 59 to 71% maker | no |
| B14 | Eligibility: 9 checks, 5 evaluated; nothing sent if none eligible | PARTLY | `venue_selector.py:ELIGIBILITY_CHECKS` and `eligible` (410); `session.py:route_inputs`. `sor.route_checks` (+4 checks) and `sor.route_health` (+2) are OFF | `route_checks` and `route_health` - / - / - | STEP1 1b: 29 Oct v1_20, every venue NOT_EVALUABLE (a replay has no account); gaps8b6 | no |
| B15 | Cost terms: 3 of 10 from data; a term with no data listed as not evaluable | PARTLY | `venue_selector.py:COST_TERMS` (11, including borrow); `session.py:route_inputs`. Adverse, miss, latency, capital, tail and residual are None | - | `B4B5ShadowRouting`; shadow records | no |
| B16 | Funding and borrow in the route cost | OFF | `session.py:_route_financing_bps` | `sor.route_financing` - / - / 3600 s | v1_22 parent runs | no |
| B17 | Router step: on-schedule post-only; behind `split_taker` IOCs; `behind_ioc: false` → PASSIVE_BEHIND_IOC_OFF; no depth → nothing sent | OFF | `venue_selector.py:route_slice` (544, 631) | run input | SOR_DESK R runs on rec3v; `SorPart7Fix` | no |
| B18 | `sor.self_cross_preference` | NOT RUN | `session.py:_sor_self_cross_cap` (3598) | - / - / - | unit tests only | no |
| B19 | PARENT_ROUTE_DECISION and PARENT_SLICE rows; the decision rebuilt from the record alone | PARTLY | `session.py:_sor_route_children` (3507, 3561); `venue_selector.py:reproduce_route_decision` (961) | run input | Reproduced in unit tests. A replay keeps these rows in the in-memory ledger only: `session_replay` writes no ledger file (STEP1 finding 4, still open at head). Paper writes `ledger_stream.jsonl` | no |
| B20 | Hash-chained shadow route records | ON | `venue_selector.py:route_record`; `session_route_decisions.jsonl` | shadow (all) | 61 records, 0 dropped | no |
| B21 | `ems/risk_gate.py` as a second gate (`risk_gate_mode`) | NOT RUN | `ems/risk_gate.py:evaluate` (85); `session.py:_risk_gate_allows` (2547) | no profile key; default off | `test_session_breaker`, `test_session_replay` only | no |
| B22 | Venue adapters (replay and testnet); mainnet adapter | PARTLY | `simulation/queue_adapter.py:QueueAwareVenueAdapter`; `testnet.py:TestnetVenueAdapter` (92, since 7613d07; the document says `sdk.`). `ALLOWED_HOSTS` are testnet and demo only (515, 1592). Mainnet: NOT BUILT | - | Step 10 drills | no (the move is already in the review's C4) |
| B23 | A strategy submits a parent; several parents | PARTLY | `sor.strategy_parents` admits a config parent that names a `strategy_id` (`ems/layer.py` ~823). No strategy code opens a parent (grep of `strategies/`). `sor.parents` (`session.py:SorParentRun`) runs several config parents | - / - / - | 13a smoke: 29 Oct, 30 min, v1_22 | no |
| B24 | A parent sent on a venue (SOR start on testnet) | NOT RUN | none: a parent opens only from the `sor.parent` config, and no drill path exists | - | Step 10 mismatch 1 | no |

#### C. The 29-page "Every switch" table: rows not covered above (all new rows)

| # | Switch in the document | Document says | Status | At head v1_20 / v1_21 / v1_22 | Evidence | chg vs document |
|---|---|---|---|---|---|---|
| C1 | Cancel sweep, recorder close worker, recorder I/O thread | v1_20 to v1_22 | ON | `cancel_sweep_live_only`, `recorder_close_worker`, `recorder_io_thread` true (all) | Tokyo full day off vs on: identical | agrees |
| C2 | `oms.cancel_on_disconnect` | v1_20 to v1_22, Binance only | ON | [BINANCE] (all) | Step 10 testnet: Binance PASS, OKX PASS, Bybit blocked (DCP inactive) | agrees |
| C3 | Impact-curve and split-evidence records | v1_21 | OFF | - / impact + split blocks / - | `v1_21` record-only pair: 2 of 32 files differ | agrees |
| C4 | `operations.economics_open_basis` | v1_22 (also v1_20 since 7 Dec) | ON | true / true / true | `v1_20_observe_switches_7dec` | out of date: now on in all three |
| C5 | `session_monotonic_clock` | "No profile" (on in v1_20 since 7 Dec) | ON | true / true / true | replay_clock_6dec; Step 9c | out of date: on in all three |
| C6 | `session_paper_processing_clock` | No profile | OFF | - / - / - (refused together with the monotonic clock) | parity close-out arms | agrees |
| C7 | `arb.stale_quote_rule`, `arb.funding_horizon` | No profile | OFF | - / - / - (owner: keep off) | `switch_before_after_6dec` (stale quote measured) | agrees |
| C8 | `operations.alerts_outbound` | No profile | ON (file only) | file / file / file | file sink on since 10 Dec; Telegram never sent; no acknowledgement or escalation | out of date |
| C9 | Fee normaliser; fill-price markout denominator | No profile | ON | `operations.fee_normaliser`, `markout_fill_price_denominator` true (all) | `v1_20_switch_on_10dec/RESULTS.md` | out of date |
| C10 | `operations.testnet_three_venues` | No profile | OFF | - / - / - | used as a drill override (proof 5b; Step 10) | agrees |

#### D. The 29-page "cannot be on together" rules (all new rows)

| # | Rule | Status | Where | Evidence |
|---|---|---|---|---|
| D1 | The router step is refused with `dynamic_role` (this row and D2 carry the router-step start rules) | ON | `session.py:2675` raises at start | unit tests |
| D2 | The router step needs 3 venues and a route map, with no venue that both rests and hedges; "not combined with split" | PARTLY | `session.py:2677-2683` enforces the first part. No check refuses the router step together with split mode; they have just never been run together | two-venue start refused (Mac) |
| D3 | Split mode refuses the pair-close reservation and dust carry | ON | `oms.py:386`, `oms.py:4597`; `perp_perp_test_routing_split` turns both off | unit tests |
| D4 | The impact price-shift level is refused in any profile | ON | `batch_backtest.py:758` `refuse_unsafe_impact` (an explicit `--impact` level 3 still runs, labelled EXPLORATORY) | `day29_parent/impact_refused_profile_set.log` |
| D5 | A TEST profile cannot send orders | ON | `session.py:423` `order_sending_lifecycle_problem` | Step 10: v1_22 refused at start |

---

### 3. Counts per status

All 74 rows above (A 35, B 24, C 10, D 5). Counted by script from the status column:

| Status | A | B | C | D | Total |
|---|---|---|---|---|---|
| ON | 7 | 6 | 6 | 4 | **23** |
| OFF | 18 | 6 | 4 | 0 | **28** |
| NOT RUN | 2 | 6 | 0 | 0 | **8** |
| PARTLY | 6 | 6 | 0 | 1 | **13** |
| NOT BUILT | 2 | 0 | 0 | 0 | **2** |
| NOT FOUND / NOT TRACED | 0 | 0 | 0 | 0 | 0 (one detail inside B3 is NOT TRACED) |

- The 35 coverage rows alone: 7 ON, 18 OFF, 2 NOT RUN, 6 PARTLY, 2 NOT BUILT.
- Three further parts are not built: the mainnet adapter (inside B22), the MM quote-as-parent wiring (inside A17) and strategy-submitted parents (inside B23).

---

### 4. Claims of the 10 Dec review that are wrong or overstated at the current head

1. **Margin headroom per venue "only in v1_22 (`sor.margin`)"** (section 4, pre-trade row): wrong. v1_20 runs a per-venue free-margin new-risk stop, `oms.session_limits.margin_warning` (free margin below 10x the hard-cap initial margin, stressed move 190 bps; STEP2 shows `BYBIT:free_margin` latching). Only the SOR's 50% / 60% initial-margin plan is v1_22-only.
2. **"route_fallback has now been seen on data (Step 8a Tokyo stress; fix e27b510)"**: overstated. The only contact on data was the NO_ROUTE branch crashing (KeyError) on 30 Oct stressed enforce. The rerun after the fix finished on 10 Dec, but no fallback decision is counted in any results file.
3. **"Parents from strategies: built"** (section 0 and the OMS layer row): overstated. `sor.strategy_parents` only admits a run-configuration parent that carries a `strategy_id`. No strategy code opens a parent, and there is no submit queue.
4. **"Self-cross check on every leg, hedges included"** (summary 3 and C1): imprecise. It covers taker legs (packages, hedges via `_dispatch_leg`, and unwinds). Post-only maker legs are exempt by design.
5. **Line references in testnet.py**: the OKX client-id mapping is cited at testnet.py:1319-1325. Since 7613d07 it is at about 1552-1558, and line 1319 is now Binance `leverageBracket` code. Only C4 was updated for the move.
6. **Not stated by the review (or the document)**: in a replay, the PARENT_ROUTE_DECISION and PARENT_SLICE rows are never written to a file. The "rebuilt from the record alone" claim holds only in unit tests and in paper (`ledger_stream.jsonl`).

Everything else re-checked in the review held at head: C1, C3, C6 to C13, and the section 0 switch states.

---


# B. Implementation Plan


Read-only audit, 11 Dec 2026. Core `d318d11`, outer `636da24`. Nothing was run, edited or committed.
- ON/OFF ground truth: `profiles/perp_perp_maker_taker_v1_20.yaml` (CANDIDATE, pinned 5545f5b0), v1_21 and v1_22 (TEST), `new_backtest/profiles.py` SWITCHES, `out/integration/v1_20_switch_on_10dec/RESULTS.md`.
- Earlier evidence: `sor_ems_build_7dec/*` results (from the scratchpad copy) and `optexec_n_10dec/FINAL_REPORT.md`. Results figures are taken from those files, not re-run.

Status words:
- **ON**: built, and on in v1_20 or always on.
- **OFF**: built, but off in v1_20 (TEST profile only, a run input, shadow or record only with no profile setting it, or no profile sets it).
- **NOT RUN**: built, with unit tests only; never run on recorded data, or never produced a value there.
- **PARTLY**: part of the requirement is built.
- **NOT BUILT**, **NOT FOUND**.
- **NOT TRACED**: not checked; no guess is made.

Other conventions:
- "v1_20 / 21 / 22": the switch value in each profile. "absent" = not set = off.
- "Changed?" compares with the verdicts in sections 1 and 2 of `AUDIT_8DEC.md`, written at core 8420ac9 before its section 6 updates.

**Fact that drives several rows.** The cost table v1_20 reads (`config/arrival_cost_table_2026-10-29_5ms.json`, sha 4e3baf5f) holds one regime only ("all"). Its quantiles are p50, p75 and p95. It has no regime cuts, no feature cells and no per-quantile minimums. So the regime cells, the arrival features, p90/p99 and the Tier 2 cell rule are built but not exercised in v1_20.

### 1. Requirements

#### A. Hedge-cost model (pp. 8–11)

| # | Plan item (section) | Status | Where (file:function) | v1_20 / 21 / 22 | Evidence | Changed since 8 Dec audit? |
|---|---|---|---|---|---|---|
| 1 | Three predictions kept apart, each its own field: walk, arrival, impact (Three predictions) | ON (record only) | `oms.py` hedge-chain block about line 5011, `_estimate_impact`, `_estimate_contract` | `execution.hedge.cost_estimate: record` / same / same | `test_core_hedge_scenarios.py::Step5HedgeCostEstimate`; STEP5_RESULTS | yes: on in v1_20 since 10 Dec |
| 2 | Static walk returns the unfilled remainder (Three predictions; Tier 1) | ON (record only) | `ems/venue_selector.py:split_taker` (SplitResult.unfilled); `HEDGE_CHAIN_*` full_book_cost row | `execution.hedge.full_book_cost: record` / same / same | `Step3FullBookCostRecord`; STEP3 | yes: on since 10 Dec |
| 3 | One walk shared by strategy, OMS and router, with our own unrefilled takes removed (Three predictions; Phase 1) | PARTLY | `OMS._decision_book` is the one depth source for the hedge cap, split and estimate. Own takes are netted only with OWN-1. Three own-take mechanisms remain (IMPACT_AUDIT). | `own_take_decisions` absent / absent / absent | STEP3 (3b); OWN-1 fix-A rerun pending | no |
| 4 | Arrival cost: a fitted quantile table by delay, size and market state (Three predictions; Phase 2) | PARTLY | `ems/layer.py:fit_dynamic_cap_table(arrival=…)`, `DynamicCapTable.row_for` | `execution.hedge.cost_table` 13c table / same / same. It has cells by size only. | `test_impact_fit.py::Step6ArrivalSamples`; STEP6 | yes: table on in v1_20 since 10 Dec; the regime refit (8 Dec) is not the pinned table |
| 5 | Incremental impact fitted from own orders; "unavailable", not zero, until then (Three predictions; Phase 5) | PARTLY | `OMS._estimate_impact` reads the public-trade curve peak with its range label, only when an `impact:` block is set. Otherwise it says missing. The route-record estimate always says impact missing (`session.py` about line 2488). No own-order fit. | no `impact` block / `impact` level 2 record / none | STEP12; tier2_split_v121_6dec | yes (8 Dec: always missing) |
| 6 | `hedge_cost_estimate`: one pure function in `venue_selector`; same inputs give the same output (result contract) | PARTLY | Not one pure function. It is `OMS._estimate_contract` plus the route-record key `hedge_cost_estimate` (`session.route_inputs`, `venue_selector.route_inputs_record`). It reads session state (failure share, vol buffer). Replayability is not proven for the estimate. | `cost_estimate: record` / same / same | `Step5HedgeCostEstimate` | yes: contract fields added 8 Dec |
| 7 | Expected arrival cost; p50, p90, p95, p99 where the sample supports them (result) | PARTLY | Fit supports any quantiles. The v1_20 table has p50, p75 and p95 only. | as #4 | STEP6; table file | yes |
| 8 | Completion probability (result) | PARTLY | `_estimate_contract`: static-walk share inside the caps, "assumed". No persistence term, no calibration. | `cost_estimate: record` | `Step5HedgeCostEstimate` | yes (8 Dec: absent) |
| 9 | Failure probability (result) | PARTLY | `_estimate_contract`: the session's empirical share of failed chains. Not by regime; no own-outcome fit. | same | same | yes |
| 10 | Fees: the account's rate, or the preset marked unverified (result) | PARTLY | Walk uses `inst.taker_fee_bps`; `oms.account_fee_check` true; preset labelled in `decision_status.fees`. Verified/preset status inside the estimate: NOT TRACED. | `fee_presets` (labelled unverified) | none | no |
| 11 | Residual-risk cost z·σ·√(T−t)·q·P (result; Model spec) | ON (record only) | `_estimate_contract` `residual_risk_usd` on the walk's unfilled quantity | `cost_estimate: record` | `Step5HedgeCostEstimate` | yes (8 Dec: not built) |
| 12 | Confidence status per field: validated, provisional, extrapolated, unavailable (result) | PARTLY | Each field carries `confidence` or `missing`, but in other words: assumed, session_empirical, insufficient, extrapolated, stale. | `cost_estimate: record` | same | yes |
| 13 | Capital cost: margin × desk rate × holding time (result; Model spec) | NOT RUN | `_estimate_contract` `capital_cost_usd` needs `execution.hedge.capital_rate_bps_per_day`, so it says "missing". Set once (rate 5) in the 8 Dec gaps pair, where every slice was held; no capital value is reported anywhere | absent / absent / absent | same | yes (built 8 Dec) |
| 14 | Funding and borrow in the route cost via `sor.route_financing`, switched on for the estimate (Model spec) | OFF | `session._route_financing_bps`. The estimate's `funding_usd` is "missing" by design. | absent / absent / `{holding_s: 3600}` | SOR desk 5 Dec | no |
| 15 | Request contract: side, qty, book identity, delay distribution, fees and status, restrictions, cap, deadline and age, residual, margin and eligibility, model version (Model spec) | PARTLY | `_estimate_contract["request"]`: books (seq, event id, exchange and receive times, age), deadline, model versions. Margin is "missing". Delay is the profile figure only (`execution.hedge.latency_s` 0, so missing). | `cost_estimate: record` | `Step5HedgeCostEstimate` | yes |
| 16 | Feature: size over depth inside the cap (features; Tier 2) | NOT RUN | `metrics.ARRIVAL_FEATURES` / `arrival_feature_bucket`, `OMS._estimate_feature_cells` | no profile table has feature cells; no table fitted with `--features` is cited in any results file | `test_impact_fit.py` (2 tests); `Step5HedgeCostEstimate::test_10dec_…` | yes (built 10 Dec) |
| 17 | Feature: order-flow imbalance over the last 1 s, labelled approximate (features; Phase 2) | ON (observation only) | `simulation/venue_state.py:VenueState.signed_volume_within(source="book")` over `_ofi`; documented APPROXIMATE. Not a cell of the arrival table. | `venue_state.ofi_window_s: 1.0` / same / same | `test_depth_quality.py::Step5aOrderFlowImbalance` | yes: on since 10 Dec |
| 18 | Features: depth persistence, cancel-to-trade, flicker, refill (features; Tier 2) | PARTLY | Measured in `venue_state.py` (depth_quality is on). Not dimensions of the arrival table. | `venue_state.depth_quality: true` | none for the table | no |
| 19 | Features: spread and short-horizon volatility regime buckets (features) | OFF | `metrics.REGIME_DIMS` cells, `OMS._estimate_regime_tercile_cells` | the v1_20 table has no regime cuts | GapsBatch5_8Dec; 6.1 refit | yes (built 8 Dec) |
| 20 | Feature: measured delay from fill to arrival (quartiles as a bucket) | PARTLY | One table per delay basis (v1_20: 5 ms). `arrival_samples` takes a delay list. Delay is not a cell dimension. | as #4 | STEP6 (3 tables) | no |
| 21 | Feature: hour of day (six 4-hour blocks) | NOT RUN | `ARRIVAL_FEATURES["hour_block"]` | no profile table | as #16 | yes |
| 22 | First version is an empirical nearest-rank table, no ML (features) | ON | `fit_dynamic_cap_table` | as #4 | STEP6 | no |
| 23 | Objective J = E[C] + λ_tail·R_tail + λ_res·R_res + λ_dl·R_dl; weights are labelled ASSUMED settings (Decision objective) | OFF | `venue_selector.split_hedge(plans=…)`; OMS plan choice | `execution.hedge.plan_choice` and `plan` absent / absent / absent (needs owner figures; enforce TEST only) | `Step7PlanChoiceAtTheHedge`; STEP7 (277/277 reproduced), STEP8B | no |
| 24 | An unavailable term carries an uncertainty penalty; unknown is never zero (objective; rule 3) | OFF | `plans.weights.unknown_term_bps` | absent everywhere | `Step7PlanChoiceAtTheHedge`; GAPS_8DEC smoke (29 Oct, v1_22): on 1,100 rows, cannot change the winner without a fitted table | yes (8 Dec: counted as 0) |
| 25 | Residual term priced; deadline term grows with age (Almgren–Chriss half-life) (objective) | NOT RUN | `venue_selector.plan_risk_pricing`: residual share × z·σ·√T; deadline uses P(miss) × 2^(age/half-life), not the sinh form | `execution.hedge.plan.risk_pricing` absent everywhere | `Step7PlanChoiceAtTheHedge` (2 tests); REMAINING_10DEC: no replay with the key on | yes (built 10 Dec) |
| 26 | Hard limits sit outside J; a low score never allows a prohibited order (objective) | OFF | `split_hedge` `plans["dropped"]` (risk checks run before scoring) | part of the chooser (off) | STEP7 (7c) | no |
| 27 | Fill the six empty route cost terms (adverse, missed hedge, latency drift, capital, tail, residual) from the estimate and the markout tables (objective; Phase 2) | NOT BUILT | `session.route_inputs` (`session.py:2471-2473`) builds every `RouteCost` with these six set to `None`. The estimate sits beside the terms, never in them. | n/a | none | no; the 8 Dec audit did not list it |

#### B. Execution policies (pp. 11–13)

| # | Plan item | Status | Where | v1_20 / 21 / 22 | Evidence | Changed? |
|---|---|---|---|---|---|---|
| 28 | Policy A: plan list (mapped venue; each other venue; a two-venue split by depth; part now plus a later decision), with winner and losers recorded | OFF | `split_hedge(plans)`: `single:<venue>` and `split` × 2–3 caps × n chunks. "Part now, decide later" is only approximated by equal chunks priced on today's book. Record: `hedge_plan` in the route record. | `plan_choice` absent everywhere | STEP7; STEP8B (shadow = fixed in 6/6 windows) | no |
| 29 | Policy A enforce sends the chosen split and chunks | OFF | `enforce_scope: plan`, `HEDGE_PLAN_DISPATCH` (OMS) | absent; enforce refused outside TEST | `test_core_hedge_scenarios.py`; GAPS_8DEC smoke: 550 decisions, all chose the fixed venue, 0 dispatch rows; the cross-venue split is unit-tested only | yes (8 Dec: never sent) |
| 30 | Over-hedge rules: quantities allocated before any send, sum ≤ unhedged less in flight; an unknown order counts as filled for allocation and unfilled for risk | ON | `execution.one_hedge_child: enforce`, `risk_reservation: enforce`, `hedge_faults.query_before_replace: true`, `arb.count_unknown_exposure: true` | on / on / on | `test_integration_scenarios.py::S05S18QueryBeforeReplace`, `S19LostAck…` | no |
| 31 | Policy B: liquidity-seeking hedge; `choose_tactic` fed p_fill and wait cost from own fills; small exposure only | NOT BUILT (for hedges) | `ems/config.py:159` refuses `execution.tactic_choice` with pairing `maker_taker` | refused | none | no |
| 32 | Policy C: adaptive controller for hedges (take if risk or deadline requires; else compare full outcomes; re-evaluate on every fill, timeout, depth change, venue fault; take-only near the deadline) | NOT BUILT (for hedges) | Hedge-leg controller NOT BUILT (N2, owner "skip N2"). A parent-only analogue exists and is OFF: `sor.parent.algo.adaptive` (S1) plus N4 `liquidity_timing` / `delay_drift` / `arrival_depth`. | absent everywhere | `SorPart7Fix`, `ControllerCorrectionsN4`; speed_s3, N5 (no arm beats twap) | parent analogue added 8–10 Dec |
| 33 | E[C_rest] = p·C_passive + (1−p)·C_take_later + C_wait | OFF (shadow, parent slices only) | `venue_selector.passive_seek_choice`, `session._sor_passive_shadow` (`PARENT_PASSIVE_SHADOW`); p ASSUMED | `sor.parent.algo.passive_seek` is a run input; absent | `SorPart7Fix`; STEP11 (R² 0.016 held out) | no |
| 34 | Policy D: shared hedge room spent cheapest first; the rest leg scored at the fee it will pay | OFF | `venue_selector.route_slice(behind_cost="route")` | no profile sets `behind_cost`; parent is a run input | SOR desk 7 Dec items 9, 11 | no |
| 35 | Policy D: split hedging allowed with the per-slice router step | NOT TRACED | No refusal of split + `per_slice` was found by grep; not proven to work together | — | none | — |
| 36 | Policy E: own price budget for residual and emergency, separate from the routine cap | PARTLY | Unwind band 15 bps and `oms.aggressive_unwind_band_bps` 30 are ON. `execution.budgets` (blocks hedge, emergency, unwind; entry absent by owner) is OFF. | budgets absent / absent / absent | `test_phase3.py::Part2BudgetBlocks` | no |
| 37 | Policy E: the no-unwind-venue alarm switched on | ON | `oms.unwind_no_venue_alarm` (not yet exercised on a trading window) | true / true / true | v1_20_switch_on_10dec | yes (on 10 Dec) |
| 38 | Operator command clears a liquidation alarm after reconciliation | ON (paper/live) | `session.OPERATOR_ACTIONS` `clear_liquidation_alarm`; `operations.operator_control` (named operator; refused while the trigger holds) | operator_control true / absent / absent | STEP1 (1d) | yes (operator_control on 6 Dec) |

#### C. EMS and order-management rows (pp. 13–16)

| # | Plan item | Status | Where | v1_20 / 21 / 22 | Evidence | Changed? |
|---|---|---|---|---|---|---|
| 39 | EMS #1: 9 eligibility checks, each eligible/ineligible/unknown; unknown not ranked; plus ack-delay and reject-rate inputs | OFF | `venue_selector.ELIGIBILITY_CHECKS`, `HEALTH_CHECKS`; `session.route_inputs`. Plan key `execution.routing.eligibility: strict` corresponds to `sor.route_checks` + `sor.route_health`. Without them, account, position mode, margin and pair owner PASS unevaluated (`ROUTE_NOT_EVALUABLE_PASSES`), against rule 3. In a replay every venue is refused when on (no account). | absent / absent / absent | `test_phase3.py::B4B5ShadowRouting`, `GapsBatch6_8Dec` | yes: health inputs 8 Dec |
| 40 | EMS #2: child caps computed from a fresh book at dispatch, smallest applied, binding cap recorded; settings per instrument and purpose | OFF | `session._sor_slice`, `child_caps_setting`, `child_caps_problem`. Three caps are built (band, printed share, depth share), not "all five". The base caps ran (Steps 1–2); the per-instrument/purpose overrides are unit-tested only. | `sor.parent.child_caps` is a run input; v1_20 runs no parent | `SorPart2ParentExecutor`; `SorPart7Fix::test_step1a_child_caps_per_instrument_and_purpose`; STEP1 | yes: per instrument/purpose 10 Dec |
| 41 | EMS #3: every order carries strategy id, parent id, purpose, risk class, self-trade policy; internal cross check between flows | PARTLY | `oms.order_identity` on: strategy id, risk class, `OMS._self_cross_check`. `oms.order_purpose` (the plan's own switch) is OFF. STP-by-purpose exists only in v1_22 `sor.stp` (testnet payloads). The cross check is on but not yet exercised on a trading window. | order_identity true / true / true; order_purpose absent everywhere; `sor.stp` v1_22 only | `GapRow3OrderIdentityAndSelfCross`, `Step1cAPurposeOnEveryOrder`; STEP10 STP drill | yes (10 Dec) |
| 42 | EMS #4: one risk verdict per order (allow, reduce, defer, reject, emergency-only; the deciding rule; the limits applied); no path reaches an adapter without one | PARTLY | `session._order_verdict` (`ORDER_VERDICT`). One row per strategy package, from a single call site (`session.py:1137`). Values are ALLOW/REFUSE only, with no positions or limits. Hedges, unwinds and parent children get no row. Plan key `oms.risk_verdict_record` corresponds to `operations.order_verdict_record`. | true / true / true | `GapsBatch5_8Dec` | yes (built 8 Dec, on 10 Dec) |
| 43 | EMS #5: absolute session and per-venue loss limit in USDT; new exposure stops at once on missing marks | PARTLY | `config.py:645` `loss_stop_abs_usdt {session, per_venue}` (no owner figure). The clip-scaled daily stop is ON. A missing margin price pauses new risk at once (core default `pause`, `session.py:3946`): ON. For parents: `sor.parent.new_risk_hold` OFF. | loss_stop_abs absent everywhere | `test_session_breaker.py`; `GapsBatch5_8Dec` | yes |
| 44 | EMS #6: separate price budgets for entry, routine hedge, emergency, unwind | NOT RUN | `config.py` `execution.budgets` (`BUDGET_BLOCKS`; an entry block is refused by owner decision) | absent / absent / absent | `Part2BudgetBlocks`; no replay with it on found in the results read | no; the 8 Dec "NOT BUILT" was wrong |
| 45 | EMS #7: `submit_parent`, admission queue with priority (a hedge outranks an entry), wired retarget, reservations shared across parents | OFF | `sor.parents` (`session.SorParentRun`, `sor_parents_problem`: risk-reducing parents first, then priority), `ExecutionLayer._open_parent(priority)`, `sor.strategy_parents`, `sor.parent.amend` (retarget; increase via `admit`). No separate queue; each parent keeps its own print window. | absent everywhere | `SorPart7Fix`; step13a_smoke | yes (13a, 10 Dec) |
| 46 | EMS #8: named session states (normal, degraded data, degraded venue, entries disabled, hedge only, reconciliation required, operator required, stopped), transitions recorded; a stop clears only after reconciliation and a named operator | PARTLY | `session._session_state_step`: five read-only states (STARTING, RUNNING, NEW_RISK_BLOCKED, FLATTENING, KILLED). `operations.persist_stops` and `operator_control` (paper/live) give "nothing clears on restart alone". | session_states true / true / true; persist_stops and operator_control true / absent / absent | `GapsBatch5_8Dec`; `test_restart_resilience.py` | yes |
| 47 | EMS #9: every routing and hedge decision carries book seq, exchange and receive times, feed health, expected arrival | PARTLY | `ORDER_VERDICT` (entries) and estimate `request.books` (hedges) carry book identity. Route records keep their own chain seq. The acceptance test (injected delays use only arrived states): NOT TRACED. | verdict true; cost_estimate record | `GapsBatch5_8Dec` | yes |
| 48 | EMS #10: mainnet adapter | NOT TRACED | The plan puts it out of scope | — | — | — |
| 49 | Verdict content: positions now and projected incl. pending and reservations; limits; venue health; the single rule; normal / reducing / emergency | PARTLY | The verdict row has the stop, books and feed health. The risk class is on orders (`order_identity`). Positions and limits are absent. | as #42 | as #42 | yes |
| 50 | A risk-reducing order keeps instrument validation, a price bound, a reconciled qty and its own loss budget | PARTLY | `execution.price_cap_required: true`, unwind bands, query-before-replace: ON. Own loss budget (`execution.budgets`): OFF. | as #36 | `Part2BudgetBlocks` | no |
| 51 | Reservations follow obligations; released on reconciliation, never on a cancel request | NOT TRACED | `ems/risk.py` ReservationBook not read for this rule | — | — | — |

#### D. Data programme and cost analysis (pp. 16–19)

| # | Plan item | Status | Where | v1_20 / 21 / 22 | Evidence | Changed? |
|---|---|---|---|---|---|---|
| 52 | One correlation id from the maker fill to every hedge child and the closeout | ON | `parent_id` / `chain_id` on `HEDGE_CHAIN_*` rows; `pair_ledger` | pair_ledger true | test_core_hedge_scenarios | no |
| 53 | Hedge decision record: every eligible venue, predicted cost by component, caps, delay estimate, chosen and rejected plans | PARTLY | Estimate per venue with caps: ON. Rejected plans: only with `plan_choice` (OFF). Shadow route ranks: `execution.routing.mode: shadow` (ON). | cost_estimate record; plan_choice absent | STEP5, STEP7 | yes |
| 54 | Market path after the decision: depth and refill after our trade | PARTLY | Markouts 0.05–30 s ON (`markout_horizons_s`). Depth and refill after our trade: not built (N3 own refill NOT IDENTIFIED). | markout_views true | N3_RESULTS | no |
| 55 | Three datasets never mixed; split by time; used dates registered as debugging data | PARTLY | The `impact_fit.py` date register; Step 6 fit and held-out split. 30 Oct was reused, so no clean held-out day exists. | — | STEP6 | no |
| 56 | Per-model error report: mean/median, p90/95/99, by venue, size, regime; completion calibration; tail underestimation; outside fitted range | PARTLY | `metrics.prediction_calibration` (coverage by venue, size band, regime) in `lifecycle_report`. Completion calibration and out-of-range behaviour: not built. | cost_estimate record + cost_chain true | `GapsBatch5_8Dec`; STEP6 | yes |
| 57 | Completion probability calibrated by tenths | NOT BUILT | No code found | — | none | no |
| 58 | Failure probability and failure loss fitted together, by regime | NOT BUILT | Only the session's empirical share (#9) | — | none | no |
| 59 | Five named measurements: execution shortfall, book-walk prediction error, markout, incremental impact, end-to-end hedge cost | PARTLY | `shortfall_split` / cost chains, `prediction_calibration` and routing drift, markouts, pair ledger: ON. Incremental impact against a comparison path: not built (needs own orders). | cost_chain, markout_views true | test_shortfall_split | no |
| 60 | `hedge_tca` five benchmarks: cost calculator, far touch, arrival mid, interval VWAP, prior-5-min VWAP | PARTLY | `metrics.BENCHMARK_TERMS`, `_chain_benchmarks`: calculator, interval and pre-window VWAP, far touch, consolidated mid. Arrival mid: only as the parent's `arrival_mids` record, and as the signal-mid split in `shortfall_split`. | cost_chain true | `test_shortfall_split.py`, `test_session_replay.py` | yes (far touch and consolidated mid, 8 Dec) |
| 61 | `hedge_tca` other columns: predicted vs realised by component; completion and time to hedge; p95/p99; unhedged notional-time; partial, timeout, reject rates; net cost by venue, size band, tactic; adverse markout; emergency-policy frequency | PARTLY | `predicted_columns` (p50/p75/p95). `lifecycle_report`: hedge_completion, unhedged_interval_s (time, not notional-time), chains by final state, adverse markouts. By tactic: NOT TRACED. | as #60 | STEP5 (5f) | yes |
| 62 | `model_monitor`: calibration and drift over a period | ON | `metrics.prediction_calibration` + `prediction_drift` in `lifecycle_report` (`session_replay._lifecycle`, when hedges carry an estimate) | cost_estimate record | `GapsBatch5_8Dec` | yes (drift added 8 Dec) |
| 63 | Policy comparisons on the same recordings and obligations; cost per completed unit beside completion | ON (practice) | `step8b/summarize.py`; S3, N5 collectors | — | STEP8B, SPEED_RESULTS, N_RESULTS | no |

#### E. Phase tasks not already covered above

| # | Plan item | Status | Where | v1_20 / 21 / 22 | Evidence | Changed? |
|---|---|---|---|---|---|---|
| 64 | Phase 0: turn on the own-take rule for decisions | OFF | `own_take_decisions` (OWN-1) | absent everywhere | OWN-1 fix A built; rerun pending | no |
| 65 | Phase 0: pin the candidate; classify the 93 known test failures | PARTLY | v1_20 pinned at 5545f5b0 (G0). Full suite outside `tests/platform_kit`: 4,500 pass, 0 fail (10 Dec). `platform_kit` fails for environment reasons. A classification of the 93: NOT TRACED. | — | v1_20_switch_on_10dec | yes |
| 66 | Phase 1: `consolidated_levels`, a net-of-fee merged ladder tagged with venue, lot, tick, minimum | OFF | `ems/venue_selector.py:consolidated_levels`. Its only caller is `fair_value_signal` (parent passive shadow). Tags per level: NOT TRACED. | passive_seek absent | `GapsBatch5_8Dec` | yes (8 Dec: not built) |
| 67 | Phase 1: `full_book_cost`, the cost calculator inside a cap, with remainder and reason | ON (record only) | `split_taker` + OMS `HEDGE_CHAIN_*` record; refusals carry reasons; a depth gap refuses (`DEPTH_GAP`) | full_book_cost record / same / same | `Step3FullBookCostRecord`; STEP3, step4_3v | yes (on 10 Dec; gap refuse 8 Dec) |
| 68 | Phase 1: the hedge cap reports a short book with two or more levels | ON | `execution.hedge.depth_short_flag` | true / true / true | `test_fill_triggered.py` | yes (on 10 Dec) |
| 69 | Phase 1: each hedge record stores the calculator's cost, the far-side touch, the arrival mid | PARTLY | Calculator and far touch: ON via the cost chain. Arrival mid for hedges: see #60. | cost_chain true | as #60 | yes |
| 70 | Tier 1: levels net of the taker fee on lot, tick and minimums; a stale book is not walked (venue unknown, not eligible) | ON | `split_hedge` rules, `_fit_split_to_rules`; `OMS._hedge_dispatch_refusal` (stale or crossed refused with a reason) | always | STEP3 (3c) | no |
| 71 | Tier 1: the remainder priced as residual risk until the deadline | ON (record only) | `residual_risk_usd` on `res.unfilled` | cost_estimate record | `Step5HedgeCostEstimate` | yes |
| 72 | Tier 1: fee asset handled in the walk | NOT TRACED | `fee_asset` exists in `fees.py` / risk reservation; not checked in the walk | — | — | — |
| 73 | Phase 2: shadow first; the estimate is recorded beside every hedge before any decision reads it | ON | `cost_estimate: record`; no decision reads it | record / record / record | 13c (+8.51 ms median, owner accepted) | yes |
| 74 | Phase 3: cap per attempt from the latency-aware limit (`ems/ioc_policy.py`) | NOT RUN | `execution.hedge.ioc_policy` on the session path | absent everywhere (needs a `flicker_model` file that does not exist) | `Step7dIocPolicyOnTheHedgePath`, `test_ioc_policy.py`; STEP7: NOT RUN on data | no |
| 75 | Phase 3: children spaced while the book refills (transient impact) | PARTLY | Hedge chunks assume "the book refills between chunks". Parent: N4 `liquidity_timing` (depth half-life) and a `dt_below_own_refill_tau` record. Own refill not measured. | absent everywhere | `ControllerCorrectionsN4`; N3 | yes (N4, 10 Dec) |
| 76 | Phase 3: hedge room on a shared venue reserved before dispatch | ON | `execution.risk_reservation: enforce` (spending cheapest first is #34, OFF) | enforce / enforce / enforce | layer tests | no |
| 77 | Phase 4: passive fill model for perps from own maker orders | NOT BUILT | No own fills (mainnet probes not decided) | — | — | no |
| 78 | Phase 4: wait cost from own markouts | NOT BUILT | as #77 | — | — | no |
| 79 | Phase 4: adaptive TWAP: slices worked passively against a consolidated-mid fair value, aggression rising through the interval | OFF | `sor.parent.algo.adaptive` (enforce TEST only), `schedule_urgency` behind leads to an IOC; `fair_value_signal` shadow | absent | speed_s3 (no arm beats twap) | yes (S1, 8 Dec) |
| 80 | Phase 4: re-plan from what filled | OFF | `IntentObserver.adaptive_due`; the adaptive controller's x_next from what filled | absent | `SorPart7Fix`; S3 fix | yes |
| 81 | Phase 5: incremental impact from own orders by venue and size band; outside range labelled a scenario | NOT BUILT | Needs own orders. The curve's `range_status` labels out-of-range (v1_21 record only). | — | STEP12 | no |
| 82 | Phase 5: four baselines (fixed pair, best static venue, taking optimiser, adaptive controller) on the same periods | PARTLY | Fixed, shadow and enforce (8b); twap and adaptive arms (S3, N5). Best static venue by walk and fees: NOT RUN. | — | STEP8B, SPEED_RESULTS | no |
| 83 | Phase 5: stress coverage (thin depth, high vol, fast moves, venue degradation) not averaged away | PARTLY | Step 8a arms (stressed, thin_book, outages); 30 Oct stressed fixed NOT RERUN (disk) | — | STEP2_STEP8A_RESULTS | yes (8a done 10 Dec) |
| 84 | Phase 3 finding: bounded residual (no remainder no venue can close) | PARTLY | `oms.unwind_leave_closable`: on in v1_20 only. Enforce runs only in TEST profiles, which lack it. 30 Oct stressed enforce on v1_22 ends with a 0.01 SOL open residual. | true / absent / absent | STEP8B; v1_20_closable_dedupe_9dec | yes |
| 85 | Phase 3 finding: parent slices held by the breaker and the new-risk stops | OFF | `sor.parent.breaker_hold`, `sor.parent.new_risk_hold` | absent everywhere | STEP8B; `GapsBatch5_8Dec` | yes |
| 86 | Fault drill "process restart" and its three fixes (parent resume, adopt resting orders, never-placed timeout) | OFF | `batch_backtest session --restart-at` (opt-in); `sor.resume_after_restart`, `oms.restart_adopt_resting_orders`, `oms.restart_never_placed_after_s` (owner: all three together) | absent everywhere | `test_restart_resilience.py` (RestartFixes10Dec); step24_restart | yes (built 10 Dec) |

#### F. Model specifications not covered above (pp. 27–30)

| # | Plan item | Status | Where | v1_20 / 21 / 22 | Evidence | Changed? |
|---|---|---|---|---|---|---|
| 87 | Tier 2 cell rule: p95 needs ≥200 samples and p99 ≥1,000; a thin cell falls back to its parent cell with one feature dropped, labelled extrapolated | PARTLY | `fit_dynamic_cap_table(quantile_min_samples=…)`: set by the caller, no default. `row_for(fallback_to_all=True)` falls back to "all", not to the parent cell. The v1_20 table has no per-quantile minimums. | as #4 | `GapsBatch5_8Dec` | yes |
| 88 | Tier 2 buckets missing: imbalance terciles, aggressive trade volume terciles, persistence / cancel-to-trade / refill terciles | NOT BUILT | Not in `ARRIVAL_FEATURES` or `REGIME_DIMS` | — | none | no |
| 89 | Imbalance enters as a bucket, is tested on held-out days, and is dropped if it adds nothing | PARTLY | Tested: Step 6.5 and Step 12 found R² about 0. Never a table bucket, so there is nothing to drop. No recorded drop decision. | ofi_window_s 1.0 (observation) | STEP6 (6.5), STEP12 | no |
| 90 | Tier 3 prior: mid moves ∝ our qty over depth at the touch (exponent 1), kept apart from the public-trade fit (0.5–0.8) | PARTLY | Step 12 imbalance form β(D) = c/D^λ fitted beside the curve, offline (`new_backtest/impact_fit.py`). The estimate never reads it. | — | STEP12; `Step12RecordedDays` | no |
| 91 | Deadline weight from Almgren–Chriss: κ = √(λσ²/η), with η from the Tier 1 walk | PARTLY | Parent controller: sinh path with η from the book walk (`venue_selector` about lines 1150–1200, `depth_form_eta`), OFF. Hedge J: 2^(age/half-life) only (#25), OFF. | absent everywhere | `ControllerCorrectionsN4` | yes |
| 92 | Fair value = net-of-fee consolidated mid; signal = venue mid minus fair value | OFF (shadow) | `venue_selector.fair_value_signal` | passive_seek absent | STEP11 (11c R² 0.016 / 0.029) | no |
| 93 | Acceptance thresholds fixed before testing (456 samples, 93–97% coverage, ±0.5 bps, 10 new days, optimiser CI, 1 ms / 5 ms) | ON (practice) | Used as written in Step 6, 8b and 13c | — | STEP6, STEP8B, STEP13C | no |

#### G. Workstreams added (pp. 31–32)

| # | Plan item | Status | Where | v1_20 / 21 / 22 | Evidence | Changed? |
|---|---|---|---|---|---|---|
| 94 | Venue conformance: every event injected, mapped to one canonical state, checked on the venue, raw payload kept | PARTLY | Step 9e conformance table; Step 10 testnet drills. OKX STP UNVERIFIED; three cases NOT RUN (no real maker fill). Raw payload kept: NOT TRACED. | — | STEP9, STEP10 | no |
| 95 | Fault drills (delayed ack, unknown outcome, partial fill, failed hedge, stale book, dropped private event, rate limit, disconnect, recorder stall, restart, liquidation, two venues down), each measured for residual, time to detect, time to safe state, duplicates, ledger | PARTLY | `simulation/hedge_faults.py`, `fault_presets.py`: reject, delay, partial, ack unknown, outages, disconnect, duplicate report, cancel race, amend reject; restart via #86. Collector for detect and safe-state times. Dropped private event, recorder stall in replay, liquidation, two venues down: NOT TRACED. | `hedge_faults` run settings | AUDIT §3/§6, STEP2_STEP8A | yes (3 fault kinds and the collector, 8 Dec) |
| 96 | Alerts delivered to a named person and acknowledged; runbooks; trading-only keys with no withdrawal right | PARTLY | `operations.alerts_outbound: file` ON. Delivery to a person BLOCKED (9a, owner). `docs/operator_runbooks.md`. Key rights not checked. | file / file / file | STEP9 | yes (on 10 Dec) |
| 97 | Two replays: decision replay and causal execution replay | ON (tool) | Step 9c (decision and accounting replay hashes); replays run twice are identical | — | STEP9 | no |
| 98 | Three accounting views reconciled | ON (tool) | Step 9d; `operations.economics_open_basis` | true / true / true | STEP9 | no |
| 99 | Throughput: stage latency p50/95/99/worst, idle and loaded; bounded queues; overload rule (stop entries, keep hedging); multi-symbol burst | PARTLY | `operations.hedge_path_timing` (ON); the 13c stage timer and a burst at 6.75–7.55× the busiest second (one symbol). `feed_health.own_lag: no_new_quotes` and the recorder I/O thread (lag >500 ms holds new quotes; 64 MB / 30 s fails closed): ON. Multi-symbol burst: NOT RUN. | hedge_path_timing true / true / true | `GapsBatch6_8Dec`; STEP13C | yes |
| 100 | Added delay from fill to hedge under 1 ms median and 5 ms p99 | PARTLY (threshold NOT MET in v1_20) | `full_book_cost` (+7.15 ms median) and `cost_estimate` (+8.51 ms) are ON in v1_20 since 10 Dec (owner accepted). `timing.processing_ms` was not re-measured with them on. | record / record / record | STEP13C; v1_20_switch_on_10dec caveat | yes |
| 101 | Execution request the algo hands the router: remaining qty, deadline, urgency, participation limit, price budget, allowed tactics, expiry, objective | PARTLY | `route_slice(urgency, size, side, limit, behind_ioc, …)` plus `PARENT_ROUTE_DECISION`; deadline and expiry on the parent intent. Participation limit and objective in the request: NOT TRACED. | parent is a run input | SorPart7Fix | no |
| 102 | VWAP: profile from verified healthy periods over every eligible venue; causal only; compared with TWAP at equal fill; a rule for live volume far below the profile | PARTLY | `volume_profile(sessions=…)` with refusal of a profile that holds its own day (causal); summed over venues. Equal-fill comparison: NOT RUN. Low-volume rule: NOT FOUND. `p_vwap_sessions` sent nothing (run-setup defect). | `sor.parent.algo.profile_sessions` run input | STEP1 (1g), STEP2_STEP8A | no |
| 103 | Impact-consistent comparisons: consumed liquidity held back, own-take rule on | PARTLY | `own_impact: overlay` ON; `own_take_decisions` OFF; Step 12.3 | overlay / overlay / overlay | STEP12 | no |

### 2. The ten proposed interfaces

| Interface | Home in the code now | Status |
|---|---|---|
| Book-walk cost model | `split_taker` / `SplitResult` (remainder), `OMS._decision_book`, `simulation/impact.py` `walk_cost` | ON (record only); own takes OFF |
| Arrival cost model | `ems/layer.fit_dynamic_cap_table(arrival=…)`, `DynamicCapTable.row_for`, `venue_state.py` | PARTLY (the v1_20 table is "all" cells only) |
| Market impact model | `simulation/impact.py` `CurveImpact`, `new_backtest/impact_fit.py` | PARTLY (public-trade curve; no own-order fit) |
| Hedge-cost service | `OMS._estimate_contract` and friends; route-record `hedge_cost_estimate` | PARTLY (record only; the six route terms stay empty) |
| Liquidity-taking policy | `split_hedge(plans=…)`, OMS plan choice | OFF |
| Liquidity-seeking policy | `choose_tactic` (refused with maker_taker); parent `passive_seek_choice` shadow | NOT BUILT for hedges; parent shadow OFF |
| Adaptive execution controller | parent `sor.parent.algo.adaptive` + N4; `hedge_lifecycle`; `ioc_policy` (OFF) | NOT BUILT for hedges; parent OFF |
| Shared capacity allocator | `ReservationBook` (ON), `route_slice(behind_cost="route")` (OFF), `leg_venue_rooms` | PARTLY |
| Execution cost analysis | `shortfall_split`, cost chains, `BENCHMARK_TERMS`, `predicted_columns`, `hedge_completion_markouts` | PARTLY (arrival mid for hedges; by tactic) |
| Model monitor | `prediction_calibration` + `prediction_drift` in `lifecycle_report` | ON |

### 3. Phase gates (the plan's own wording)

| Phase | Gate | Verdict | Evidence |
|---|---|---|---|
| 0 | No open defect in order state, accounting, duplicate orders or risk bypass; testnet drills pass on the pinned version | NOT MET | v1_20 was re-pinned three times after the 7 Dec Step 10 drills (53d9761c on 9 Dec, bcf3e970 and 5545f5b0 on 10 Dec, the last with 20 more switches on); the drills were not rerun on the current pin. Restart defects 2 and 3 are OMS-level, and their fixes are off in v1_20 (#86). The unknown-state accounting FAIL is fixed (3952666). Step 2 is done, but 30 Oct stressed fixed was never rerun. Decision-changing switches turned on 10 Dec were not measured on a trading window. OKX STP is UNVERIFIED. |
| 1 | Replay tests reconcile qty, average price, fees and remainder; no depth sold twice; the calculator uses the decision's book | MET (narrow evidence) | All three conditions hold. Step 3 deterministic tests reconcile; Step 4 replay: the calculator reconciles exactly against the decision book it read (0.0023 bps), consumed above displayed 0, no chain opened twice. Scope caveat: one three-venue day at 1 SOL, n = 18, Binance alone on every row, no non-zero remainder in replay; the 20 and 100 SOL runs sent nothing (run-setup defect). The build instructions' stricter "fee and lot only" wording is not met, but it is not this plan's gate. |
| 2 | On a later untouched period, predicted quantiles cover realised costs at their stated rates, incl. p95; errors by venue, size, regime | NOT MET | Every cell is INSUFFICIENT (largest 90 against 456). No clean held-out day exists (30 Oct reused). D3 recording is NOT STARTED. The 8 Dec refit (all cells FITTED) is book-state samples, not held-out coverage of realised hedges. |
| 3 | Under replayed stress: no duplicate hedge, no depth used twice, no unbounded residual; cost per completed unit and completion with intervals on several windows | NOT MET | Duplicates 0 and double use 0, and intervals are reported (8b, S3). But the residual fix is on only in v1_20, while enforce runs only in TEST profiles that lack it (30 Oct stressed enforce leaves 0.01 SOL open on v1_22). 30 Oct stressed fixed was not rerun. |
| 4 | Better total hedge cost without worse tails, residual time or completion, on own fills | NOT MET | No own fills; no mainnet probes. The hedge seeking controller is NOT BUILT. |
| 5 | A frozen candidate beats the fixed pair on held-out data and bounded live evidence | NOT MET | No live evidence, no held-out improvement. The 1 ms / 5 ms added-delay budget is exceeded by switches now on in v1_20 (#100). |

### 4. Counts per status (103 rows in section 1)

| Status | Rows | Count |
|---|---|---|
| ON (incl. record-only, practice and tool rows) | 1, 2, 11, 17, 22, 30, 37, 38, 52, 62, 63, 67, 68, 70, 71, 73, 76, 93, 97, 98 | 20 |
| OFF | 14, 19, 23, 24, 26, 28, 29, 33, 34, 39, 40, 45, 64, 66, 79, 80, 85, 86, 92 | 19 |
| NOT RUN (built; unit tests only, or no value ever produced on recorded data) | 13, 16, 21, 25, 44, 74 | 6 |
| PARTLY | 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 18, 20, 36, 41, 42, 43, 46, 47, 49, 50, 53, 54, 55, 56, 59, 60, 61, 65, 69, 75, 82, 83, 84, 87, 89, 90, 91, 94, 95, 96, 99, 100, 101, 102, 103 | 45 |
| NOT BUILT | 27, 31, 32, 57, 58, 77, 78, 81, 88 | 9 |
| NOT FOUND | none as a whole row (the VWAP low-volume rule inside #102) | 0 |
| NOT TRACED | 35, 48, 51, 72 | 4 |
| **Total** | | **103** |

### 5. The nine named functions

| Plan name | Exists under that name? | What does the job now | v1_20 |
|---|---|---|---|
| `consolidated_levels` | **Yes**: `ems/venue_selector.py:consolidated_levels` (8 Dec) | Its only caller is `fair_value_signal` (parent passive shadow) | OFF |
| `full_book_cost` | No (only as a setting name) | `split_taker` + OMS `HEDGE_CHAIN_*` record; key `execution.hedge.full_book_cost` | ON (record only) |
| `hedge_cost_estimate` | No function; it is a record key | `OMS._estimate_contract`, `_estimate_impact`, `_estimate_regime_cells`, `_estimate_feature_cells`; route-record key `hedge_cost_estimate`. The strategy keeps `_decision_estimate` / `estimate_for_plan` (`strategies/arb_strategy.py`). | ON (record only) |
| `plan_hedge_actions` | No | `venue_selector.split_hedge(plans=…)` + `plan_risk_pricing`; OMS plan choice | OFF |
| `fit_arrival_cost_table` | No | `ems/layer.py:fit_dynamic_cap_table(arrival=…)`; samples from `new_backtest/impact_prep.arrival_samples` | ON (the table it built is read) |
| `order_flow_imbalance` | No | `VenueState.signed_volume_within(source="book")` over `_ofi` (a method, not a field, contrary to the 8 Dec audit) | ON (observation only) |
| `hedge_tca` | No | `metrics.BENCHMARK_TERMS`, `_chain_benchmarks`, `predicted_columns` in `shortfall_split` / `_cost_chains` / `hedge_completion_markouts` | ON (cost_chain), PARTLY complete |
| `model_monitor` | No (named in a docstring) | `metrics.prediction_calibration` + `prediction_drift`, in `lifecycle_report` | ON |
| `submit_parent` | No | `sor.parents` (`session.SorParentRun`), `ExecutionLayer._open_parent(priority)`, `sor.strategy_parents`; retarget through `sor.parent.amend` | OFF |

Switch names the plan uses, and the keys that exist:
- `execution.routing.eligibility: strict` → `sor.route_checks` (+ `sor.route_health`)
- `sor.parent.child_caps: desk` → `sor.parent.child_caps {…}`
- `oms.order_purpose: all` → `oms.order_purpose` (+ `oms.order_identity`)
- `oms.risk_verdict_record` → `operations.order_verdict_record`
- `oms.session_limits.loss_stop_usdt` → `oms.session_limits.loss_stop_abs_usdt`
- `operations.session_states` → same name
- `execution.hedge.plan: scored` → `execution.hedge.plan_choice` + `execution.hedge.plan`
- `execution.tactic_choice: market_state` → same name (refused with maker_taker)
- `sor.parent.algo.router: per_slice` → same name
- `oms.unwind_no_venue_alarm` → same name


# C. Optimal Execution Speed


- Read-only audit, 11 Dec 2026. Nothing was edited, run or committed.
- Code: core `src/crypto_stat_arb` at d318d11; outer at 636da24.
- ON/OFF source: the three profile files (`perp_perp_maker_taker_v1_20/21/22.yaml`, parsed) and `new_backtest/profiles.SWITCHES`.
- Rows were extracted from the document text (`optexec_new.txt`).
- Earlier work was used only where re-checked in the code: `optexec_n_10dec/` (SRT_PROPOSAL_AUDIT, N_RESULTS, FINAL_REPORT) and `sor_ems_build_7dec/` (SPEED_RESULTS, GAPS_8DEC, STEP7, STEP11).
- **Status words:**
  - ON: built, and on in v1_20 or always on.
  - OFF: built, but off in v1_20 (TEST profile only, set per run, shadow or record only).
  - NOT RUN: built, but has unit tests only, or never executed on recorded data.
  - PARTLY: only part of the item is built.
  - NOT BUILT: absent from the code.
- **Profile facts behind the switch column:**
  - `sor` is absent in v1_20 and v1_21. v1_22 has a `sor` block with no `parent` key, so every `sor.parent.*` key is absent in all three profiles.
  - S2, S3 and N5 set those keys per run, through `--set` in `out/integration/sor_ems_build_7dec/speed_s3/run_speed.sh`. Below this is written as "absent x3, per run".
  - Also absent in all three profiles: `execution.hedge.plan_choice`, `execution.hedge.ioc_policy`, `execution.hedge.schedule` (so the hedge runs `fast`), `execution.budgets` and `oms.hedge_clock_venue_time`.
  - `own_impact` is `overlay` in all three, which means the refill mode is off.
- **Note:** the outer working tree shows `out/integration/sor_ems_build_7dec/` as deleted (812 files, ` D`). It is intact at head 636da24. The evidence was read from a copy of head. This audit did not touch it.

### Item table

| # | Document item (section) | Status | Where (file:function) | Switch: v1_20 / v1_21 / v1_22 | Evidence |
|---|---|---|---|---|---|
| **A. Cost model and maths (pp 9–13)** | | | | | |
| 1 | J(T) = A/T + B·T, with A = eta·X² and B = lambda·sigma²·X²/3. Closed form T* = sqrt(A/B) = sqrt(3·eta/(lambda·sigma²)) (p 9–11). | OFF | ems/venue_selector.py:adaptive_child | sor.parent.algo.adaptive absent x3, per run | `test_venue_selector.AdaptiveChildS1.test_s1_a` (the firm's case: kappa 0.433/min, T* 4.00 min) |
| 2 | Concave impact: T* = (3·delta·eta·X^(delta−1)/(lambda·sigma²))^(1/(1+delta)) (p 11). | OFF | adaptive_child (`delta`; the docstring says it is checked only at delta 1) | adaptive_settings.delta absent x3, per run | S3 arms d05 and d08 (SPEED_RESULTS); no hand test at delta < 1 |
| 3 | lambda is not typed in: lambda = 3·eta0/(sigma0²·T0²), from the normal horizon T0 (p 11, S1 step 9). | OFF | session.py:_sor_adaptive (normal_horizon_s, eta0, sigma0, label) | adaptive_settings absent x3, per run | GAPS_8DEC batch 4. One T0 only; "T0 per size band" (owner decision) is NOT BUILT |
| 4 | Units fixed, and discrete urgency cosh(k·dt) = 1 + kappa²·dt²/2 (p 11). | OFF | venue_selector.ADAPTIVE_UNITS, adaptive_child(discrete=True) | as #1 | AdaptiveChildS1 |
| 5 | Choice of risk measure: variance, or a loss quantile growing with sqrt(t) (p 11, decisions p 37). | NOT BUILT | variance only; p95 appears only in reports | none | Owner decision still open |
| 6 | Caps, lot step, minimum notional and the deadline clamp the closed form; no other optimiser (p 12). | OFF | adaptive_child (lot, min_child); session.py:_sor_slice caps | absent x3, per run | `test_s1_g`; S3 runs |
| **B. Which risk applies (p 12)** | | | | | |
| 7 | risk_basis setting: outright or gap. | OFF | session.py:_sor_adaptive / _sor_adaptive_check | adaptive_settings.risk_basis absent x3; S3 used gap | S2/S3 runs (SPEED_RESULTS) |
| 8 | Gap-volatility measure (rolling vol of the net cross-venue gap), record only (S1 step 11). | OFF | strategies/edge.py:AdverseFeatures.on_value / vol_abs, fed in session._sor_step | Only exists when adaptive is on; written to the record only as `sigma` under risk_basis gap; no standalone record | S2: sigma p50 0.0041–0.0064 $/sqrt s |
| 9 | Measured gap decay (half-life) as the pair-parent risk term; urgency zero until it is measured (correction 2, N4a). | OFF | venue_selector.py:measured_waiting_sigma (OU form); _sor_adaptive risk_source measured | adaptive_settings.risk_source absent x3, per run | N3c half-life 9.6 s [3.4, 15.6]; `ControllerCorrectionsN4.test_n4_gap_with_no_table…`, `test_n4_measured_gap_risk…`; N5 mr_lt ran |
| 10 | One-leg parent (outright risk, the firm's case) (p 12, ext 8). | NOT BUILT | session.py ~2636 refuses hedge_ratio ≠ −1 | none | Explicitly "not now" in the document |
| **C. Dynamic control (pp 12–13, 23)** | | | | | |
| 11 | Re-solve at every slice from remaining x and time left; send the first step only (receding horizon). | OFF | session.py:_sor_slice → _sor_adaptive → adaptive_child | adaptive absent x3, per run | S2/S3/N5 runs; `SorPart7Fix.test_s1_enforce_*` (test_phase3) |
| 12 | Catch-up after partial fills: due less filled and working. | OFF | session.py:_sor_slice; IntentObserver.adaptive_due | sor.parent absent x3 | S3 ahead-check fix; `test_s1_enforce_the_oms_ahead_check…` |
| 13 | Bound tau = min(T*, deadline, expiry); the deadline is a limit, never a cost. | OFF | adaptive_child (tau = min(T*, time left)); the last decision takes the rest | as #11 | `ControllerCorrectionsN4.test_n4_rescaled_children_finish_by_the_deadline` |
| **D. Crypto specifics (p 15)** | | | | | |
| 14 | Own takes stay out of the book until refilled; eta read net of our unrefilled takes. | PARTLY | Own-take overlay ON; OMS._decision_book is used by the controller; the refill mode (impact.own_refill_tau_s) is off | own_impact overlay / overlay / overlay; refill only per run (S3 tau 3.5 s ASSUMED) | N3g: own refill NOT IDENTIFIED |
| 15 | Slice interval kept at or above own_refill_tau. | PARTLY | _sor_adaptive only records `dt_below_own_refill_tau`; nothing enforces it | adaptive_settings.own_refill_tau_s absent x3 | none |
| 16 | Maker-or-taker rule: the resting share of each slice is "the controller's main lever"; post when waiting is cheaper, take when behind or near the deadline (p 15, loop step 6). | PARTLY | Rest/take comes from schedule_urgency + behind_ioc + child_tactic. venue_selector.passive_seek_choice and fair_value_signal are SHADOW only. adaptive_child outputs a size only | sor.parent.algo.passive_seek absent x3 (no SWITCHES row) | STEP11: shadow run 45 min on v1_22; gate NOT MET (no own fills) |
| 17 | Fee gap (about 3 bps a leg) inside the speed decision. | PARTLY | passive_seek_choice and the plan chooser J use fees; adaptive_child has no fee term | as #16 / #29 | S3: fees reported apart (adaptive −0.37 bps fees, +1.2 bps impact) |
| 18 | Speed and venue are one decision: eta on the consolidated reachable book; split before slowing. | PARTLY | _sor_adaptive merges the books of the route hedge venues (OFF). Venue split only in the hedge plan chooser (#29, OFF). The controller never splits | as #11 | none for "split before slow" |
| 19 | Slicing limits: minimum notional, lot, message budget, rate limits; a funding time inside the horizon is recorded. | OFF | _sor_adaptive (min_notional_usd, max_children, funding_in_horizon on an 8 h grid, ASSUMED) | adaptive_settings absent x3; oms.rate_limits ON in all three | none beyond the S1 tests |
| **E. Inputs learnt (pp 15–16, 24)** | | | | | |
| 20 | Volatility now: 30 s std of 1 s changes. | ON | strategies/edge.py:AdverseFeatures (built by arb_strategy when adverse_table is set) | adverse_table set in all three | in use on the edge path; the controller's own tracker is OFF |
| 21 | Impact fitted offline by regression (fit_a, fit_b, square-root family). | OFF | new_backtest/impact_fit.py:fit_a / fit_b / bootstrap_* (research). Simulator Tier 2 via the `impact` block | impact absent / level 2 volume form / absent | Part C; N3a; test_impact_fit |
| 22 | eta from the book walk (consolidated, net of own takes). | OFF | venue_selector.py:book_eta | as #11 | S2: eta from the book on every row |
| 23 | eta beyond displayed depth: fitted form converted peak to average (÷(1+delta)), used only past the book, never added to it (correction 4, N4c). | NOT RUN | venue_selector.py:depth_form_eta; eta_source book_fit | adaptive_settings.eta_source absent x3 | `test_n4_no_double_count_at_the_displayed_depth_boundary`; it "never fired" in the N4 smoke run (N_RESULTS) |
| 24 | eta_flow = Y·sigma·(q/V)^delta, fed the daily vol and daily volume it was fitted on (p 24, S1 step 8). | PARTLY | venue_selector.py:flow_cost_bps (record only; no ÷(1+delta)). session.py:3303–3308 sets V = _sor_volume/lookback × dt, the per-slice volume, not the daily one; and sigma = 30 s vol × sqrt(86400), scaled to a day, not the measured daily vol | adaptive_settings.flow_y absent x3 | This disagrees with the document's review line "The code uses the daily form correctly" |
| 25 | eta and the volume rate added as fields of the 7 Dec hedge-cost estimate. | PARTLY | eta lives only on the parent PARENT_SLICE adaptive record; HEDGE_CHAIN_BOOK_COST has no eta | cost_estimate record x3 (without eta) | GAPS_8DEC batch 4 reuse note |
| 26 | Fill probability: queue model, refined with own fills. | PARTLY | The queue model drives simulated fills (simulation/queue_v2, fill_engine, ON in replay). No decision reads it: passive_seek takes a typed fill_prob, UNVALIDATED | passive_seek absent x3 | STEP11: no own fills |
| 27 | Fitted volatility forecast model ("later"). | NOT BUILT | none | none | none |
| **F. Reinforcement learning as a capability (pp 16–19, S4, N6)** | | | | | |
| 28 | Learnt table by backward induction over steps left, quantity left, spread and take cost; reward with fees and delay; fitted on recorded days, held-out evaluation. | PARTLY | new_backtest/impact_prep.py:s4_learnt_table / s4_evaluate (research, CLI learnt-table). Action is a price offset for all that is left, not a fraction; no own-take ledger; no shrinkage | none (read by nothing) | `test_impact_fit.S4LearntTable8Dec`; speed_s3/s4_learnt_table_29oct_fit_30oct_heldout.json; held out loses to TWAP by +0.6 to +1.1 bps. It follows the ems/ioc_policy backward-induction pattern, the document's reuse point (#31 folded in here) |
| 29a | Core switch execution.hedge.learnt_policy off / shadow / enforce. | NOT BUILT | grep finds nothing | none | FINAL_REPORT: waits for N6 |
| 29b | Table pinned by sha256 and versioned; every decision records state, action and version. | NOT BUILT | grep finds nothing | none | none |
| 29c | Fallback to the formula controller. | NOT BUILT | grep finds nothing | none | none |
| 30 | N6 done properly: at least 3 fit and 2 held-out days, shrinkage of sparse cells, unfilled resting orders treated as censored. | NOT BUILT | none (blocked by D3 recording) | none | N_RESULTS: N6 BLOCKED |
| **G. What the platform has (pp 19–20)** | | | | | |
| 32 | hedge_schedule modes fast, capped_chunks, slices, parent, twap, vwap. | OFF | venue_selector.py:hedge_schedule; oms.py:_hedge_schedule_start / _hedge_schedule_open_due (9B) | execution.hedge.schedule absent x3 (= fast); twap/vwap via sor per run | `test_phase3.C5HedgeSchedule`, `NineBScheduleThroughTheSession`; `test_fill_triggered.ScheduledHedgeSlices`; N2 ran chunks and slices. The SWITCHES note "REFUSED … not built" is STALE |
| 33 | AC curve, slices mode: x_i = Q·sinh(kappa_h(1 − i/N))/sinh(kappa_h). | OFF | hedge_schedule("slices", kappa_h) | as #32 | `test_s1_c` (adaptive reproduces it to the lot) |
| 34 | Behind / on schedule / ahead: behind takes with a capped IOC, on schedule posts, ahead pauses. | OFF | venue_selector.py:schedule_urgency; session._sor_slice (behind_ioc defaults to true when a parent is on) | sor.parent.algo.behind_ioc absent x3 | `SorPart7Fix` |
| 35 | Per-child caps (margin room, venue room, child ceiling, live volume), binding cap recorded. | OFF | session.py:_sor_slice; sor.parent.child_caps | absent x3, per run | Step 1a; S3 refusals by reason |
| 36 | Risk checks decide over the controller: oms.execute, admit, plan_opened, breaker, price cap. | ON | oms.py; ems/risk.py; circuit_breaker.py | always on | `test_n4f_h_no_adaptive_child_exceeds_its_price_cap…` |
| 37 | Hard deadline: residual clock and signal expiry. | ON | oms residual policy (5,000 ms default); hedge_lifecycle deadlines | always on | — |
| 38 | schedule_refusal (a schedule that cannot finish in time is refused). | OFF | venue_selector.py:schedule_refusal, called by oms._hedge_schedule_start | only with a non-fast schedule (absent x3) | 9B tests |
| 39 | Plan chooser on the hedge path (shadow / enforce), with the latency-aware IOC cap. | OFF | venue_selector.py:split_hedge(plans=), plan_risk_pricing; oms; ems/layer | execution.hedge.plan_choice absent x3 | `test_venue_selector.Step7PlanChoice`, `test_core_hedge_scenarios.Step7PlanChoiceAtTheHedge`; STEP8B: shadow equals fixed in 6 windows |
| 40 | Dynamic-programming IOC policy. | NOT RUN | ems/ioc_policy.py:solve / choose; ems/ioc_runtime.IocRuntime; oms._hedge_cap_value | execution.hedge.ioc_policy absent x3; no fitted flicker-law file exists | `test_ioc_policy`; `Step7dIocPolicyOnTheHedgePath` (synthetic law only). STEP7: "NOT RUN on data" |
| 41 | Liquidity now: depth inside the cap, recent_volume, order-flow imbalance, gap class (record). | ON | simulation/venue_state.py; full_book_cost record | venue_state.ofi_window_s 1.0 x3; execution.hedge.full_book_cost record x3 | Step 5a / 3b; Step 12: OFI R² ≈ 0 |
| 42 | Cost of delay by size: arrival-cost quantiles in the dynamic cap table (record). | ON | execution.hedge.cost_estimate record + cost_table (pinned sha256) | record x3 | STEP6: held-out gate NOT MET (INSUFFICIENT cells) |
| **H. Controller corrections (9 Dec review, N4)** | | | | | |
| 43 | Liquidity timing m = clamp((eta_normal/eta)^g, m_min, m_max); m = 1 when the half-life ≥ time left, or when sigma and eta jump together; rescaled to finish by the deadline. | OFF | venue_selector.py:liquidity_multiplier; adaptive_child(m) | sor.parent.algo.liquidity_timing absent x3, per run | ControllerCorrectionsN4 (3 tests); N5 uz_lt and mr_lt |
| 44 | Arrival-depth estimate in place of the displayed book. | OFF | book_eta(ratio); sor.parent.algo.arrival_depth | absent x3, per run | N3e (p05 0.994); N5 mr_lt_dd_ad (29 Oct w1 only) |
| 45 | Delay-drift term (off / record / use) in the cost. | OFF | adaptive_child(drift); _sor_adaptive delay_drift | sor.parent.algo.delay_drift absent x3, per run | `test_n4_delay_drift_use_front_loads…`; N3b: 0.23 / 0.83 / 1.00 bps |
| 46 | Cross-venue response (record only). | OFF | _sor_adaptive cross_venue (adaptive_settings) | absent x3 | N3f (0.44 at once, 0.90 at 60 s) |
| 47 | Separate entry, hedge and emergency budgets (F13). | PARTLY | config: execution.budgets (hedge + emergency); the entry block is absent by owner decision of 21 Nov | execution.budgets absent x3 | `test_n4f_h…` (child never above its cap) |
| 48 | No reaction to the price path (Almgren and Lorenz). | OFF | adaptive_child and liquidity_multiplier read no price | as #11 | `test_n4_a_price_move_with_sigma_and_eta_unchanged…` (unit and session) |
| **I. Safety layer (pp 24–25)** | | | | | |
| 49 | Any input unknown gives fallback to the fixed schedule; unknown is never zero. | OFF | adaptive_child status fallback; book_eta "missing" | as #11 | `test_s1_e`; S2: 0 fallback. Input staleness is not checked apart from missing (NOT TRACED further) |
| 50 | Clamp kappa·tau; damp with a change band. | OFF | adaptive_child(kappa_tau_max, change_band, prev) | as #11 | `test_s1_clamp_and_change_band`; S2: 0 rows clamped |
| 51 | Off by default, shadow first, enforce in a TEST profile only; then the owner enables per venue and size band. | ON | session._sor_adaptive_check → _sor_require_test_profile | enforce refused outside TEST profiles | `test_s1_adaptive_settings_are_checked_and_enforce_is_for_test_profiles_only`. The owner's per-venue enable step has not been used |
| 52 | Per-slice record: inputs, kappa, T*, child asked, child sent, binding cap, each input's status. | OFF | PARENT_SLICE `adaptive` record (_sor_adaptive) | as #11 | `test_s1_shadow_records…`; S2 (210–546 rows a window) |
| **J. Hedge-leg scope (owner 8 Dec, pp 25, 34–35)** | | | | | |
| 53 | Hedge-leg controller: execution.hedge.adaptive_schedule, per-hedge replan in _hedge_schedule_start / _open_due; T* ≤ one slice gives one immediate capped IOC; large hedges sliced. | NOT BUILT | grep finds nothing; GAPS batch 4: "not built in S1" | none | N2 NOT DECIDABLE (no crossover), so the gate keeps it unbuilt |
| 54 | Hedge clock starts at the venue's maker execution time; the record says which clock. | OFF | config/oms: oms.hedge_clock_venue_time | absent x3 | Step 1e |
| **K. Measurement tooling (pp 26, ext 6, N1, N7)** | | | | | |
| 55 | Implementation shortfall per parent intent, unfilled marked at the end mid; tails; amount-time unhedged; escalation; missed opportunity; paired P&L. | PARTLY | Logic sits in `out/integration/sor_ems_build_7dec/speed_s3/s3_report.py` (n1, n1table), against the "no logic in out/" rule. The core holds labels only (metrics.COST_DICTIONARY parent_is_bps…) | n/a | N1: 36/36 runs reconcile exactly |
| 56 | Per-order split of realised cost into impact and timing (shortfall_split, cost chain, extra columns). | PARTLY | metrics.py:shortfall_split per hedge child (delay drift, execution walk…) ON through cost_chain; the per-parent split exists only in s3_report.py | cost_chain true x3 | N1c |
| 57 | Measure whether the chosen speed was right, against the speed the model would have chosen (ext 6). | NOT BUILT | Shadow records the would-be child, not its cost | none | none |
| 58 | Cost dictionary, framework v2 mapping (N7). | ON | metrics.py:COST_DICTIONARY, FRAMEWORK_HEADING_OF | no switch (labels) | core 1ebf32a; `test_metrics` |
| **L. Left out on purpose ("not now")** | | | | | |
| 59 | Cont–Kukanov limit/market split. | OFF | venue_selector.py:split_single_venue; tactics/base order_split off | split absent / evidence block (replay record only) / absent | Step E evidence |

### Counts (60 rows: #1–59 without #31, which is folded into #28; #29 is split into 29a, 29b and 29c)

| Status | Count | Rows |
|---|---|---|
| ON | 7 | 20, 36, 37, 41, 42, 51, 58 |
| OFF | 30 | 1–4, 6–9, 11–13, 19, 21, 22, 32–35, 38, 39, 43–46, 48–50, 52, 54, 59 |
| NOT RUN | 2 | 23, 40 |
| PARTLY | 12 | 14–18, 24–26, 28, 47, 55, 56 |
| NOT BUILT | 9 | 5, 10, 27, 29a, 29b, 29c, 30, 53, 57 |
| NOT FOUND / NOT TRACED | 0 | (#49 notes input staleness as not traced) |

- 21 of the 30 OFF rows are the pair-parent controller and its N4 corrections. Their keys are absent in all three profiles; they ran only through per-run `--set` on v1_22 (S2, S3, N5).
- The 7 ON rows are infrastructure or record-only. No part of the speed controller decides anything in v1_20.

### Acceptance criteria (the document's gates and success rules)

| Criterion (source) | Verdict | Evidence |
|---|---|---|
| S1 gate: tests pass, v1_18 identity 26/26, G0, shadow rows on a replay, v1_20 identical with the switch off | MET | GAPS_8DEC batch 4: 3,122 passed (1 known flake), 26/26, G0 PASS, 210/210 rows |
| S2: at least 6 windows over at least 3 days, chosen first | NOT MET | 4 windows, 2 days (29 and 30 Oct) |
| S2: fallback reasons explained; hashes identical on two runs | MET | 0 fallback; `_r2` runs identical |
| S2: the formula's rate rises with sigma and with depth | NOT MET | Rate against sigma: +0.52, −0.09, +0.57, +0.27. Rate against depth: +0.03, +0.34, −0.18, +0.16. Each has a negative window. (kappa itself rises: against sigma +0.69 to +0.81, against depth +0.46 to +0.71) |
| S3: results with bootstrap intervals; delta 0.5 / 0.8 and lambda ×½ / ×2 sensitivity | MET | SPEED_RESULTS: adaptive +0.86 bps [−0.47, +2.19]; sensitivity spread 0.43–0.93 bps |
| S3 stress: thin book, volatility spike, venue down; duplicates 0, depth used twice 0 | NOT MET | The runs made are valid (0 duplicates, 0 depth used twice). 30 Oct w1 venue down NOT RUN (the rule gave 0 windows) |
| S4 gate: table printed **and pinned**, **shadow rows recorded**, held-out comparison with intervals | NOT MET | Printed, and held out with intervals. No pin, no core switch, no shadow rows |
| S4 as a sixth S3 arm with the same measures | NOT MET | Compared only with an offline TWAP |
| RL switch-on: the table beats TWAP and the formula held out on more than one day | NOT MET | One fit day, one held-out day; loses by +0.6 to +1.1 bps |
| Controller adoption: a primary gain with no guard loss, on held-out data from several days | NOT MET | Gains on 29 Oct and 3 Dec, loses on 30 Oct (IS +2.84, p95 worse). Nothing adopted |
| Primary = IS per parent intent, unfilled marked at the end price (correction 1, F12) | MET (as a measure) | N1 over 36 runs; N5 |
| Reported apart: p50 / p95 / p99, CVaR-style tail, amount-time unhedged, escalation, missed opportunity, paired P&L, maker share and fees | MET | N1 json (`tail_mean_beyond_p95`, etc.) |
| Train / selection / holdout by date; day-clustered intervals; independent days stated | NOT MET | 2–3 days; days stated, but no informative day-clustered interval |
| Six arms: sweep, chunks, TWAP, fixed kappa, dynamic, learnt table | NOT MET | Five in S3; the learnt table offline only |
| N1: tables delivered; kill-switch latches traced | MET | The latches came from the ASSUMED tier table |
| N2: size ladder with intervals, crossover reported | NOT MET | Cut at 66 of 162 cells, 29 Oct only, NOT DECIDABLE |
| N3: eight tables, insufficient cells marked | MET | n3a–n3g json plus h (delta bootstrap, N3_RESULTS); g (own refill) marked NOT IDENTIFIED. The held-out test (D3) is NOT RUN, which is outside this gate |
| N4: tests, identity 26/26, G0, 8 Dec runs reproduce with switches off | MET | 384 tests; 30/30 files equal |
| N5: all arms, 3 Dec windows, sensitivity, stress, F11 round-trip / opposite / overlapping tests, day-clustered intervals | NOT MET | Cut to 12 cells; 3 Dec, sensitivity, stress and F11 cells NOT RUN |
| N6: learnt table on at least 3 + 2 days | NOT MET (BLOCKED) | D3 recording not started |
| N7: cost dictionary labels | MET | core 1ebf32a |
| Hedge-leg build condition: whole-size impact above the extra unhedged cost at some size | NOT MET | N2 shows no gain below 1,500 SOL; n = 4 and 1 above |
| D1 margin tiers | MET | Bybit public table pinned; Binance ASSUMED, labelled |
| D2 Tokyo disk | MET | Stopped as D2d requires: 7 GB free against about 70 GB needed |
| D3 recording | NOT MET | Not started (Singapore key, Tokyo room) |

### Top gaps
1. **Hedge-leg controller NOT BUILT.** `execution.hedge.adaptive_schedule` does not exist. It is gated on an N2 crossover that was never reached (cut, NOT DECIDABLE).
2. **The reinforcement-learning core capability is NOT BUILT:** no `learnt_policy` switch, pinned table, decision record or fallback. The research table loses held out, and N6 is blocked on D3 recording.
3. **No acceptance win.** The controller loses on 30 Oct. Only 2–3 days exist, so no day-clustered interval is possible. The S2 window rule, the S4 gate and the N2 and N5 gates are all NOT MET.
4. **The maker-or-taker lever is not in the controller.** adaptive_child sizes only. `passive_seek` is shadow-only with an unvalidated fill probability, and there is no fee term in the speed rule.
5. **Inputs only partly honoured:**
   - The flow-eta units do not match the fit (30 s vol scaled to a day, per-slice volume, no peak-to-average conversion).
   - The beyond-book fitted form never fired.
   - own_refill_tau is ASSUMED and only flagged, not enforced.
   - The DP IOC policy has no fitted flicker law (NOT RUN).
   - The per-parent IS measure lives in `out/` rather than in the core.


# Added in this order
- New files: this results file (results only, under out/).
- New classes: none.
- New functions: none.
