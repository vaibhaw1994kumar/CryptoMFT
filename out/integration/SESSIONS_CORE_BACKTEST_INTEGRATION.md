# Sessions under "Core backtest integration prompt": tasks, operations and commits

Written 5 Dec 2026, about 00:45 UTC, by the coordinator session. It covers every session in this session's linked family: 10 working sessions and 5 side chats.

**How this was built (read-only):**
- From each session's own transcript: the owner's typed orders, the orders relayed between sessions, the first brief, and the commit commands.
- Plus the app's session records (created, archived, turns), both repos' `git log` since 4 Nov, and the coordinator's memory notes.

**Limits:**
- **Commit attribution.** 584 of the 635 commits (outer 412, core 223) are matched to the session whose `git commit` command carried that subject. The other 51 go to the session whose tools first showed that hash, so a few may be credited to the wrong session.
- **Wording.** Task lists are summaries, not the owner's verbatim words.
- **Left out on purpose:** key, secret and passphrase text, and VM addresses (`out/integration/tokyo_vm/` holds those).

## 1. Session tree

| Session (name) | Started by | Created (UTC) | State 5 Dec | Turns | Commits | Role |
|---|---|---|---|---|---|---|
| Core backtest integration prompt (coordinator) | owner | 4 Nov 20:14 | working | 1023 | 210 | Sole builder 4–16 Nov; from 16 Nov the coordinator: relays the owner's orders, checks sessions' claims, runs the VMs and drills |
| Hedge dust carry in OMS, then profile v1_10 (`hedge-dust-carry-in-oms`, "build session") | coordinator | 16 Nov 01:11 | archived | 500 | 274 | Main core writer and VM operator, 16 Nov – 5 Dec |
| C1–C4 calibration and fit-code move (`c-calibration`) | coordinator | 1 Dec 09:30 | working | 108 | 85 | Second core writer: impact fit, OKX derivatives, three-venue replay, EMS and routing, unwind rule, now the SOR order |
| Option 2 sizing, Tier 1, book holes (`option2-tier1-holes`) | coordinator | 29 Nov 20:14 | idle | 102 | 20 | Read-only studies, Phase 4 reports, calibration report, recorder stall measurements and VM tests |
| Design brief W7 + W5/W10 (`design-w7-w10`) | coordinator | 17 Nov 06:50 | idle | 71 | 34 | Design brief, then the Phase 4 build, v1_19, the fee normaliser, client proof 5a |
| Design brief W8 + W9 + W12 (`design-w8-w9-w12`) | coordinator | 17 Nov 06:50 | idle | 141 | 5 | Design brief and decisions, backtester audit, stale-mid fix, walk-forward |
| GATES.md and checker, deliverables D and E drafts (`gates-and-evidence`) | coordinator | 17 Nov 00:39 | archived | 11 | 3 | GATES.md, the G0 hashes checker, deliverables D and E |
| Fix restart execution-for-unknown-order check (`fix-restart-execution-fo`) | c-calibration | 3 Dec 19:08 | unread | 4 | 3 | Fix for the refused testnet session start |
| Three read-only traces (cancel fills, 2962 s, evals) (`three-read-only-traces-c`) | build session | 4 Dec 11:33 | idle | 5 | 1 | Three traces on existing runs; committed the 2a funding results |
| Hedge dust carry in OMS, then profile v1_10 (fork) (`hedge-dust-carry-in-o-5`) | coordinator | 2 Dec 10:16 | idle | 2 | 0* | Fork of the build session for the Step 4 VM study (it reports outer `a68aced`) |
| Side chats (5): "btw: explain", "btw: explain in detail", two "Side chat", "btw: I am unable to open" | build session / c-calibration | 30 Nov – 3 Dec | archived / idle | 1–3 | 0 | Owner questions: what the impact levels 1–3 mean, the own_impact overlay, Phase 2 step 5 routing, opening RESULTS.md |

\* The fork's report names `a68aced` (the Step 4 study). That commit is counted under the build session, whose transcript the fork shares.

## 2. Standing rules in force (owner)

- **No push to GitHub** (2 Dec; the repo is public). Local commits by path once the gates pass: targeted tests, the v1_18 3-hour identity (26/26) and G0. Full G1/G3 only when asked.
- **Extend, don't create** (CLAUDE.md). Since 5 Dec, a reuse note (EXISTS / CHANGE / NEW) comes before any code; a new source file or class needs the owner's yes; every results file ends with "Added in this order" (outer `7bc4f68`).
- **One code-writing session at a time.** Back up before editing. Every new behaviour behind a switch, OFF; frozen and pinned profiles unchanged. All P&L EXPLORATORY.
- **Keys** come only from environment variables. Testnet, demo or real orders, VM runs and syncs, deletions and new files need the owner's yes. Account data is aggregates only.
- **VMs.** Tokyo (AWS ap-northeast-1) is the production host. Singapore (Azure) runs the owner's `cryptomft.service`, which is never touched. VM code = committed local code, copied into new frozen folders.
- **Profiles.**
  - v1_18: pinned, 3-hour identity gate.
  - v1_19: the CANDIDATE.
  - v1_20 and v1_21: TEST.
  - v1_22: the number the owner gave on 5 Dec for the SOR order's runs.

## 3. Shared infrastructure and data (operations)

- **Tokyo VM** (set up 22 Nov; 8 vCPU, 31 GB RAM, disk raised to 50 GB; chrony on Amazon Time Sync).
  - **Runs there:** clock gate, A2 paper parity, testnet drills (T1–T8, proof 5b), hostmeasure, C4 30 Oct days, impact studies, stressed walk-forwards, OKX recordings 2–3 Dec (`rec3v`, the accepted day 3 Dec), the close-worker hour and the item 4 OFF/ON test.
  - **5 Dec:** compressed 6,968 JSONL files, every hash checked; disk went from 90% to 77% used.
- **Singapore VM** (from 3 Dec).
  - 24-hour three-venue SOL recording `rec3v_sg`, 3 Dec 18:01 → 4 Dec 18:01 UTC, ended normally.
  - Acceptance test (g), the 3 Dec funding download.
  - Older data: March 2024 and Jan 2022 SOLUSDT, 30 Oct 2026 (full day), 29 Oct derivatives only, fill-probe captures.
- **Azure blob archive** written by the owner's recorder: about 737 GiB (BTCUSDT 465 GiB, SOLUSDT 272 GiB), per an owner screenshot. Not listed yet; that needs the owner's yes.
- **Mac:** 29 Oct SOLUSDT recording, the March 2024 and Jan 2022 data, all gates and identity baselines.

## 4. Each session: tasks, operations, outcome

### 4.1 Core backtest integration prompt (coordinator), 4 Nov – now

**4–16 Nov: sole builder of the core integration** (`out/integration/core_backtest_integration_prompt.md`)
- **4–5 Nov, Phase 0:** precondition checks, baselines, determinism runs, the test-suite baseline, the step 0 feature map. Gate 1. Phase A re-exports (`new_backtest` → core).
- **5–7 Nov, Phases B0 and B:**
  - data checks;
  - the message-atomic book, the depletion ledger and the matching window;
  - through-print and the Step 2/3/8 re-checks;
  - the B2 gate tagged `phaseB2-gate`;
  - the reference-profile policy (legacy_v0, v1, v1_1 control, v1_2 frozen, v1_3, spot profiles).
- **7–9 Nov, Phases C and D:** core strategy and session runtime D1–D7.
  - March paper = replay parity.
  - Stale-venue cancel rule; Q-P1 (a print at the order's price fills).
  - Liveness age rule; golden replays.
  - Simulator-validation step added to the plan.
- **9–13 Nov:**
  - Phase 1-lite dropped (reverted); the CURRENT PLAN of 10 Nov; E0 decisions (unwind band 15 bps, ack deadline, carry bound).
  - MM-integration change requests: CR-B, CR-MQ parts 1–2, CR-LQ (liquidity-aware tactic), the markout tracker moved to the core.
  - Track A; the EMS layer's (d) venue selector; v1_9 EMS acceptance (24/32 rows, then fixes).
  - Breaker decisions; restart reconciliation.
- **13–15 Nov:**
  - Edge prices the hedge at its VWAP; funding and fees in the edge.
  - S0 repricing in the session runtime; MarketState fields.
  - Execution cost model (shortfall split on TRAIN/SELECT); large-size tests and probe; testnet key check.
- **16 Nov:** the SRT infrastructure audit, build and acceptance order (deliverables A–F, work packages W1–W12). From here the build session writes the core.

**16 Nov – now: coordinator**
- **Orders relayed to the build session:**
  - 17–18 Nov: W1 decisions, case 2i, go-live stage 1, GATES.md.
  - 19–21 Nov: Phase 1 F04–F07 (v1_16), Phase 2 F03/F02 (v1_17), N1/N2/RPI/depth, single candidate v1_18, Phase 3.
- **22–25 Nov, Tokyo VM** (with the owner):
  - instance, Elastic IP, 50 GB disk, filesystem grown;
  - VM session checks V1 clock;
  - K1 (OKX market data);
  - 24 Nov standing run rule; "the production host is the Tokyo VM".
- **26 Nov – 2 Dec:**
  - D4; K3/K3B OKX venue; C4 30 Oct full days with funding;
  - the impact audit (29 Nov) and the funding reconciliation fix;
  - the Option 2 / Tier 1 / book-hole order; sim-integrity Parts A–D, A2/A5, R1/R2, OWN-1, half-tick;
  - the standing local-commit yes and the no-push rule;
  - OKX derivatives handed to c-calibration.
- **3 Dec:**
  - open-items sweep of every session;
  - recordings stopped 17:57 UTC; Singapore VM access and the 24-hour recording;
  - client proof order and evidence sprint (steps assigned per session);
  - close-out and acceptance; v1_19 made the candidate.
- **4 Dec:**
  - proof 5b on testnet and demo (Binance, Bybit, OKX), built and run here:
    - drill script `scripts/testnet_amend_drill.py` (commits `1b02abb`, `506881e`, `71f9045`, `e50b39f`, `33e39b1`);
    - cases 1–10 PASS except case 5 Bybit (DCP, excluded);
    - results committed `dd48aa4`;
  - unwind design written, then SUPERSEDED by the owner's Part 1.1;
  - the "WHAT IS LEFT (21:30)" items 1–7 relayed; v1_21.
- **5 Dec:**
  - commits relayed and checked: item 4 `5826d52`, owner decisions `a3d2b5f`, GC freeze `5bb183f`/`1b9480c`, 2a funding `5e1671a`;
  - Tokyo disk compression (about 7 GB freed);
  - status of both VMs and the October data;
  - SOR and desk order relayed (profile v1_22);
  - reuse-note rule added to CLAUDE.md (`7bc4f68`).

**Open here:**
- listing the Azure archive (needs the owner's yes);
- enlarging the Tokyo disk before the recorder restarts;
- review of the Singapore 24-hour recording and the recorder decision;
- sprint item 6 (small fixes, then G1/G3).

`UNWIND_VENUE_RULE_DESIGN.md` stays uncommitted (superseded).

<details><summary>Commits made by coordinator: 210 (outer 139, core 71)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-11-04 20:10 | core | `8f93c89` | chore(snapshot): core package working state before core-backtest integration |
| 2026-11-04 20:10 | outer | `5755312` | docs: record the two git repos in CLAUDE.md and the integration brief |
| 2026-11-04 20:10 | outer | `84e5754` | chore(snapshot): working state before core-backtest integration |
| 2026-11-04 21:49 | outer | `05264fc` | chore: keep the order lifecycle logger; record the shared-core plan and integration instructions |
| 2026-11-05 08:49 | outer | `8ebd8e4` | test(integration): Phase 0 gate - scenarios, baseline scripts, updated prompt and plan |
| 2026-11-05 13:27 | outer | `91f6cc5` | test(integration): the 40-case hedge-failure catalogue, the Phase C acceptance list |
| 2026-11-05 15:48 | core | `87f5185` | refactor(phase A): add strategies/, simulation/ and ems/; move the shared engine code in; stop importing new_backtest |
| 2026-11-05 15:48 | outer | `cfddd75` | refactor(phase A): leave temporary re-exports in new_backtest; hash moved code in the release identity; import-direction and guard tests |
| 2026-11-06 00:25 | core | `60ad9ad` | feat(phase B0): frame-atomic engine book variants for the rebuild check; observation-only queue-position update counter |
| 2026-11-06 00:25 | outer | `feed6f9` | feat(phase B0): join-the-touch switch, v1_2 profile with pinned hedge move, runner defaults and --reference, probe and B0 evidence |
| 2026-11-06 02:30 | core | `359c368` | perf(B0 follow-up): install the queue-update counter only while observations are on |
| 2026-11-06 02:30 | outer | `4fa65ce` | feat(B0 follow-ups): 7-day TRAIN probe at 1 s and fixed delays, singapore/tokyo v1_2 slices, hedge-arrival breakdown, latency-preset option,… |
| 2026-11-06 12:04 | core | `032087a` | feat(phase B, core): message-atomic order book, timing floors, query-before-replace flag, arrival checks, SOL fee rows |
| 2026-11-06 12:05 | outer | `2906fbf` | docs(phase B): record the gate commit pair in the report |
| 2026-11-06 12:05 | outer | `ff6534b` | feat(phase B): message-atomic book, accounting shadow, data checks, v1_2 pin/floor/A9/query-before-replace, gate report |
| 2026-11-07 02:34 | core | `e45e431` | feat(phase B pass 2, core): depletion ledger, cancel-model feasibility clamp, through-print volume limit, cohort queue fixes (_clear_ahead, … |
| 2026-11-07 02:35 | outer | `d35878d` | feat(phase B pass 2): depletion ledger, override split, March stamps, trade/depth matching, cancel-model fixes, through-print (volume-limite… |
| 2026-11-07 04:08 | core | `3569d0b` | feat(phase B after pass 2, core): through-print fix (netted print reaches the rule, one print budget), cohort clear_ahead keeps own orders a… |
| 2026-11-07 04:08 | outer | `a0445e3` | feat(phase B after pass 2): dataset_settings (March windows), placement_book switch, through-print fix and gate, cohort clear_ahead tests, a… |
| 2026-11-07 05:13 | outer | `0804b28` | freeze(v1_2): perp_perp_maker_taker_v1_2 frozen as the simulator-correct baseline, strategy unchanged (owner approval 7 Nov) |
| 2026-11-07 09:39 | core | `c9a09db` | feat(S0, core): generic quote-repricing rule (decide_reprice, RepriceConfig) in the passive tactic; lc_amended for a repriced quote |
| 2026-11-07 09:39 | outer | `cffb339` | feat(S0): quote repricing, modular and off by default: requote_target, Requoter glue, execution.primary.reprice, profile v1_3, unused-settin… |
| 2026-11-07 09:51 | outer | `6bcab01` | feat(B2.1): accounting shadow marks the core ledger with the core's own common_timestamp_valuation; A2 resolved (equity gap 0.008 -> ~1e-14)… |
| 2026-11-07 10:05 | outer | `3025542` | feat(B2.2): accounting shadow runs the core FundingEngine beside funding_settler; January 01-13 agrees to 3.6e-18 USDT per settlement, run u… |
| 2026-11-07 10:06 | outer | `8a4c1cc` | docs: integration status report (phases, evidence, findings, B2 progress, open decisions) |
| 2026-11-07 14:28 | outer | `f6ee4b0` | feat(B2.3): accounting shadow runs the core RiskEngine margin beside margin_model; January 01-13 (84,018 checks) and March days agree on eve… |
| 2026-11-07 16:02 | core | `479d9c9` | feat(B2.4): FeeSource.PUBLIC_SCHEDULE_UNVERIFIED and named FEE_TIERS (bybit_perp_vip5, binance_perp_vip9, scenario bybit_perp_mm, binance_pe… |
| 2026-11-07 16:02 | outer | `6af71a5` | feat(B2.4): fees from the core FeeSchedule on profile v1_4 (fee_source core); identity cell byte-identical to v1_2, headline Bybit VIP 5 + B… |
| 2026-11-07 17:52 | core | `a2e9f0d` | feat(B2.5): FundingEngine flags FUNDING_MARK_FALLBACK (non-blocking) when the book mid stands in for the mark, and counts it in report() |
| 2026-11-07 17:52 | outer | `2cbf20c` | feat(B2.5): funding from the core FundingEngine (funding_source core, CoreFundingSettler, profile v1_4); January 01-13 equals the settler ru… |
| 2026-11-07 19:16 | outer | `3b41047` | feat(B2.6): margin decided by the core RiskEngine (margin_source core, CoreMarginModel, profile v1_4); March and January byte-identical to t… |
| 2026-11-07 21:13 | core | `c35e517` | feat(B2.7): MARK_MISSING flag in Ledger.recalculate_account_state carried into reconcile and the economics gate; economics.strict_bridge (th… |
| 2026-11-07 21:13 | outer | `24e829c` | feat(B2.7): ledger, strict bridge and economics gate from the core (ledger_source core), funding schedule, MARK_MISSING, liquidation booked … |
| 2026-11-07 23:09 | outer | `1272e82` | docs(B2.8): record step 8 hash and status |
| 2026-11-07 23:09 | outer | `a37977c` | feat(B2.8): reference-profile registry (REFERENCE_ONLY / CONTROL labels), working profiles refused at startup on any old accounting module, … |
| 2026-11-07 23:10 | outer | `b559e51` | docs(B2.8): status report row 8 |
| 2026-11-08 02:30 | outer | `09c9ecc` | docs(B2 gate): 13 + 4 replays byte-identical, full suite failing names equal Phase 0 (93), report section, status lines, Phase F label item,… |
| 2026-11-08 02:45 | outer | `3ffccac` | refactor(B2): rename new_backtest/core_shadow.py to core_accounting.py (the run's accounting adapter), tests/test_core_shadow.py to test_cor… |
| 2026-11-08 03:09 | outer | `3262d03` | docs(B2 gate approved): report C30-C32 (tags, rename identity, 2022-01-05 funding core vs settler, hedge execution and recovery audit), Phas… |
| 2026-11-08 05:36 | core | `b2ae96b` | feat(C): hedge lifecycle state machine, FILL_TRIGGERED in the OMS (deferred hedge chain per maker fill, retry before unwind, query before re… |
| 2026-11-08 05:37 | outer | `c4b85ea` | feat(C): tests for the hedge lifecycle, FILL_TRIGGERED (seven required tests, feed stall, non-valid book, H16, risk mutation), H01-H40 again… |
| 2026-11-08 05:37 | outer | `ea0161d` | docs(C gate): Phase C report C33-C36 (built, tests, scenarios with old results beside, not done, foreign strategy_mm folder), 13 + 4 replays… |
| 2026-11-08 06:48 | core | `1c123ad` | feat(C review): unwind band 15 bps and the 8 Nov decisions labelled DECISION_PENDING_CALIBRATION in the config (release artifact) and the po… |
| 2026-11-08 06:49 | outer | `02ebaba` | feat(C review): S01-S03 and the six report cases (U1-U6) through the core path, cash and fees compared with the old path's rates, concurrent… |
| 2026-11-08 06:49 | outer | `2013aa4` | docs(C review): report C37-C38 (strategy_mm test result, S01-S03, six report cases, fee parity, concurrent cap, decisions, identity), status… |
| 2026-11-08 09:17 | core | `1dcdb11` | feat(phase D, D2): on_trade hook beside on_book_update in the router, the OMS and the session; no consumer yet |
| 2026-11-08 09:17 | core | `617e3f6` | refactor(phase D, D1): move arb_strategy, venue_state, lambda_regime to the core (move only; two typing changes so the core imports nothing … |
| 2026-11-08 09:17 | core | `d2d3b1d` | feat(phase D, D3): QueueAwareVenueAdapter over MakerExecutor (fills only from prints, post-only resting orders, taker requests keep the dete… |
| 2026-11-08 09:17 | outer | `33336d2` | test+docs(phase D, D3): QueueAwareVenueAdapter tests; report C39-C42, prompt and plan status, D1/D2 identity script |
| 2026-11-08 09:17 | outer | `6e8febc` | test(phase D, D2): trade hook tests (router, OMS, session); March 03-11 identity held |
| 2026-11-08 09:17 | outer | `abac272` | refactor(phase D, D1): temporary re-exports for the moved strategy modules; unused-settings test also scans core strategies/ (March 03-11 id… |
| 2026-11-08 14:10 | core | `c68007c` | feat(phase D, D4): session runtime pieces in the core: ArbSessionStrategy (ledger inventory, OMS pending and live makers, Decimal-exact sign… |
| 2026-11-08 14:10 | outer | `a8613ee` | feat(phase D, D4): canonical feed converter, runtime switch (profile v1_5 = v1_4 + session runtime, reference profiles refuse it), shared me… |
| 2026-11-08 15:04 | core | `71465e8` | feat(phase D, C47): replay invalid-book policy on TradingSession (resubscribe after an ASSUMED delay, resync source), gate suspended-time ac… |
| 2026-11-08 15:04 | outer | `1074b35` | feat(phase D, C47): shared message-frame rule in the scan, resync_delay_s (ASSUMED) in v1_5, feed resync snapshot with no-later-information … |
| 2026-11-08 15:21 | core | `8bd5f0b` | feat(phase D, D5a): AppConfig from a run profile in the core (config_from_raw, raw_config_from_profile), strategy shim carries source event … |
| 2026-11-08 15:21 | outer | `1153112` | test(phase D, D5a): profile to core AppConfig |
| 2026-11-08 15:38 | core | `98ea03d` | feat(phase D, D5b): same timing on both runtimes: TimelinesLatencyModel, TruthBooks (moved from the backtester), router stage names for reje… |
| 2026-11-08 15:38 | outer | `5187842` | feat(phase D, D5b): session replay driver with the profile's timing and truth books, backtester delegates its truth-book rule to the core, p… |
| 2026-11-08 16:18 | core | `80aa99e` | feat(phase D, D5c): view books and driver-fed maker executor, resting-order lifetime timer in the OMS, touch_slack hedge cap per attempt (He… |
| 2026-11-08 16:18 | outer | `076d12c` | feat(phase D, D5c): session driver feeds persistent view books and the maker executor as the backtester loop does; tests for the lifetime, h… |
| 2026-11-08 16:30 | core | `84312db` | feat(phase D, D6): economics.reconcile takes a stated legacy_fee_tolerance (default exact) for a float-fed caller |
| 2026-11-08 16:30 | outer | `b5455e2` | feat(phase D, D6): _exec_reconcile reads the core ledger (positions, cash, fees) when ledger_source is core; trade_pnl_by_venue and legacy_f… |
| 2026-11-08 18:55 | core | `b16bc49` | feat(phase D, D5d): any-message book age (note_venue_message), silence as the resubscribe trigger, host-offset correction in the profile con… |
| 2026-11-08 18:55 | outer | `29f5858` | feat(phase D, D5d): session driver with the owner's answers (any-message age, no 5 s blocking gate, ASSUMED_ZERO, published lot rules, cover… |
| 2026-11-08 20:48 | outer | `66dd9d0` | docs(phase D gate): report C50 (identity, 13 baselines and 4 faulted runs identical, full suite equal to the Phase 0 list, the 82 against 12… |
| 2026-11-08 21:18 | core | `3594710` | feat(phase D, D7a/D7b): SimulatedVenueFeeder (per-event simulator feeding shared by replay and paper), build_queue_simulation, LivePaperSess… |
| 2026-11-08 21:18 | outer | `23ae9db` | docs: fix a stray tag in C51 |
| 2026-11-08 21:18 | outer | `d32f9d8` | feat(phase D, D7a to D7c): replay driver on the shared feeder (outputs byte-identical), paper queue-simulation test, D7c comparison script; … |
| 2026-11-08 21:33 | outer | `ac09006` | docs(D7c follow-up): report C52 (the early Binance fills traced to the fill rule after a level removed by a one-level snapshot; netting sett… |
| 2026-11-09 00:14 | core | `0ff572e` | feat(phase D, D7 Q-P2): book-stream liveness in the live service (any frame on the book connection, separate from trade flow; optional Bybit… |
| 2026-11-09 00:14 | outer | `acbe019` | feat(phase D, D7c): full 2 h comparison (paper equals replay, 0 differences; volume-limit check corrected; retired-engine dust fills removed… |
| 2026-11-09 03:09 | core | `7d0d1d4` | feat(phase D, D7d, F): tactic choice by market state (choose_tactic, the single off-by-default switch, MARKET_BANDED only for emergencies an… |
| 2026-11-09 03:09 | outer | `cf7d60a` | feat(phase D, D7d, E, F): D7d run 1 audit and live check (aggregates and scripts; recordings stay local), reduced gate and suite results, E … |
| 2026-11-09 04:45 | outer | `bac3642` | feat(phase C and D closed, D7d): v1_5 live-paper run 2 (54.7 min on the public feeds, one live trade, paper equal to replay on every economi… |
| 2026-11-09 21:56 | core | `89cbe1b` | feat(phase D, D7d): the session runtime evaluates the book gate on every event (gate_on_every_event, default off; set by the session replay … |
| 2026-11-09 21:57 | outer | `b7b6436` | feat(phase D, D7d accepted): the replay session evaluates the book gate on every event for v1_5 and later (offline both-wirings comparison o… |
| 2026-11-09 22:38 | core | `8d7b16b` | feat(S1): adverse-selection table in strategies/edge.py (AdverseTable, fit_adverse_table, reaching-depth lookup, AdverseFeatures), wired int… |
| 2026-11-09 22:38 | outer | `d1838be` | feat(S1): profile v1_6 (v1_5 plus the pinned adverse table, hedge move read at 50 ms), the frozen table (sha256 9c06b5c9...8854), profile lo… |
| 2026-11-09 23:29 | outer | `f06b59d` | feat(S2): hedge cap sweep with v1_6 on the SELECT days (touch-slack floor 2/3/5/8/12 bps, 2-hour slices, 20 replays), aggregate and wrappers… |
| 2026-11-10 01:09 | outer | `f0fd6e8` | feat(S2): hedge event study on market data replaces the replay sweep (9,999 TRAIN and 1,627 SELECT events where the v1_6 entry rule posts a … |
| 2026-11-10 07:50 | core | `f368da5` | feat(S3, markout port): venue-role markouts in the session runtime (MarkoutTracker.due, TradingSession markout_horizons_s, resolve_markouts)… |
| 2026-11-10 07:50 | outer | `bdbb925` | feat(S3, v1_7, markout port): profile v1_7 (v1_6 with block_on_toxic off, from the HOLDOUT gate score), S3 do-not-quote study and reconcilia… |
| 2026-11-11 06:58 | core | `8f95808` | feat(CR-MQ part 1, CR-B): order-state rule R5 (a cancel may be sent while the order is SUBMITTED) and MarkoutTracker decompose switch |
| 2026-11-11 06:58 | outer | `23f46f3` | test(CR-MQ part 1, CR-B): rule R5 cases (cancel before ack: confirm, reject, full fill booked once, partial fill then confirm, arrival-order… |
| 2026-11-11 14:38 | core | `191ca76` | feat(E0 steps a and b): the execution layer journals the session runtime's orders as intents (IntentObserver, observation only, TradingSessi… |
| 2026-11-11 14:38 | outer | `47d8cdb` | feat(E0 steps a and b): session replay turns the intent journal on (v1_5 and later) and writes its files, asks the layer for the hedge slack… |
| 2026-11-11 15:19 | core | `05c0b78` | feat(markout alignment with the 09 Nov markout note): MarkoutTracker decompose path gains the book-message age rule (mid_max_age_s, default … |
| 2026-11-11 15:19 | core | `3e42654` | feat(pair economics, statistics block): linked pair economics per maker fill (metrics.pair_economics) and the statistics every result carrie… |
| 2026-11-11 15:19 | outer | `80c2a62` | test(markout alignment with the 09 Nov markout note): the book-message age rule at both ends (stale_mid_at_fill, stale_mid), refusal on a ch… |
| 2026-11-11 15:19 | outer | `fb189cf` | feat(pair economics, statistics block): the session replay writes session_pair_economics.jsonl and .json (one row per maker fill, statistics… |
| 2026-11-11 15:20 | outer | `1ccdb0b` | docs(plan notes, report C68): the 09 Nov market-knowledge note and the CR-B / CR-MQ follow-ups recorded (S0 stays off, markout denominator k… |
| 2026-11-11 15:49 | core | `90d2838` | feat(E0 lot rounding): the OMS hedges a whole number of the hedge venue's lots; the cumulative target is floored to the lot, a part-lot resi… |
| 2026-11-11 15:49 | outer | `fd18591` | test(E0 lot rounding, E1 silent feed): hedge lot rounding cases (part-lot fill, carried residual, below one lot, on the lot) and the maker l… |
| 2026-11-11 16:21 | core | `76073d4` | feat(markouts): m_bps = captured + adverse (the 09 Nov note's M(h) = C + D, before fees) as its own field in the decompose rows, the summary… |
| 2026-11-11 16:21 | outer | `57b2d94` | test(markouts): m_bps = captured + adverse in rows, summary and statistics; net = m + fee |
| 2026-11-11 18:30 | outer | `2c9f196` | feat(day-1 replay, S1 label): streaming recorded-session reader and decomposed-markout output in the session replay, the 1-day end-to-end re… |
| 2026-11-11 19:33 | core | `80fcfb8` | feat(oms, D2): cancel while submitted counted and logged (CANCEL_WHILE_SUBMITTED, counter cancel_while_submitted); CANCEL_PENDING -> REJECTE… |
| 2026-11-11 19:33 | outer | `75aef31` | test(D1 lot residual vs residual limits, D2 cancel while submitted): HedgeLotResidualLimits (4), CancelWhileSubmitted (4), residual_at_end i… |
| 2026-11-11 20:05 | core | `bcf6e98` | feat(Track A item 1): circuit breaker and pre-send risk gate on TradingSession (off by default) |
| 2026-11-11 20:05 | outer | `3345167` | test(Track A item 1): breaker and risk gate on the session (11), the phase-e focused tests (62) with the touch-band cases added (2) |
| 2026-11-11 20:08 | core | `d4a99fe` | feat(Track A item 4): the mandatory-switch and safe-config rules live in the core config, once; the live and paper builder refuses what the … |
| 2026-11-11 20:08 | outer | `7fa14b0` | refactor(Track A item 4): profiles.py takes its MANDATORY rows, check_mandatory and the latency-preset rule from the core; tests that both r… |
| 2026-11-11 20:26 | core | `9ebd580` | feat(Track B item 1): hedge-fault injection in QueueAwareVenueAdapter |
| 2026-11-11 20:26 | outer | `a08614f` | test(Track B item 1): 14 tests for QueueAwareVenueAdapter fault injection |
| 2026-11-11 20:33 | core | `197e1e8` | feat(Track A day-1 follow-ups): exchange marks preferred by the margin check, venue cap option, HEDGE_TOUCH_PAST_PLANNED_LIMIT |
| 2026-11-11 20:33 | outer | `9eb14a7` | feat(Track A day-1 follow-ups): derivatives frames in the recorded-session reader, replay-only MARK_FROM_MID, per-venue cap option, wrapper … |
| 2026-11-11 20:34 | outer | `9db192d` | test(Track B item 2): restart-recovery E2E: open hedge recovered, alarm persists |
| 2026-11-11 20:37 | core | `4d65ef7` | feat(Track C item 2): one cross-venue edge formula: strategies/edge.py cross_gross_bps, used by CrossVenueSpreadStrategy and the mean-revers… |
| 2026-11-11 20:37 | outer | `15d3dcd` | docs(Track C): notes: worktree, spot validation step 0 (reused, stopped for review), single edge formula, spot labels, suite vs Phase 0 |
| 2026-11-11 20:37 | outer | `ccb3ed8` | test(Track C item 2): guard that no module outside crypto_stat_arb/strategies/edge.py computes a cross-venue edge |
| 2026-11-11 20:37 | outer | `cd85775` | chore(Track C item 3): spot profiles labelled 'old backtester only, mechanics' |
| 2026-11-11 20:42 | core | `571cdfb` | fix(fault injection): fall back to request.created_ts_ns when arrival_ts_ns is None |
| 2026-11-11 20:42 | outer | `07bb7b0` | test(Track B Item 3): ghost hedge / 1x ceiling — QueueAwareVenueAdapter session runtime |
| 2026-11-11 20:46 | core | `cc79e20` | feat(Track B Item 4): liquidation price and distance in core margin engine → risk gate |
| 2026-11-11 20:46 | outer | `2bacbd5` | test(Track B Item 4): liq_price_at, liq_distance_bps, liq_distance_bps_min gate |
| 2026-11-11 20:47 | outer | `64f19d5` | docs(Track B): e_faults_notes.md — base SHAs, suite counts, parity differences, what not done |
| 2026-11-11 21:40 | core | `81b9310` | merge(Track B): hedge-fault injection, restart recovery, ghost ceiling, liq distance gate |
| 2026-11-11 21:41 | outer | `d834656` | merge(Track B): hedge-fault injection, restart recovery, ghost ceiling, liq distance gate |
| 2026-11-11 22:17 | core | `1c11951` | merge(Track C): one cross-venue edge formula (strategies/edge.py cross_gross_bps) |
| 2026-11-11 22:17 | core | `5835bc0` | feat: margin price rule (5 s last good mark, missing price pauses new risk, never trips) and real orders only from a profile |
| 2026-11-11 22:17 | outer | `93d795b` | merge(Track C): single-edge-formula guard, spot profiles labelled, sim-validation notes |
| 2026-11-11 22:17 | outer | `ffd8ef5` | test: margin price rule and profile-only real orders |
| 2026-11-11 22:24 | outer | `093ca45` | docs(Track C, T4): T4 re-run on the worktree core (legacy identical to step 0, 26/28; delta_first 28/28), owner decisions on T4/T5/04-23 res… |
| 2026-11-11 22:24 | outer | `80e28a6` | feat(Track C, T4): non-default event_order="delta_first" in the loader (equal timestamps: delta, snapshot, trade); rebuild-acceptance script… |
| 2026-11-11 22:30 | core | `121c13e` | feat: real ghost hedge in the queue adapter (held during the gateway outage, executed at the reconnect), conditional outage at the first hed… |
| 2026-11-11 22:30 | outer | `a146e23` | feat: ghost hedge and partial hedge under faults in the session replay (opt-in), refreshed circuit-breaker manifest strings, tests |
| 2026-11-11 23:03 | outer | `2cbd9ea` | feat(Track C, step 1): maker_only scheduled orders take an optional cancel time (exact exchange time, no latency added) and record each orde… |
| 2026-11-11 23:14 | outer | `98a2238` | feat(Track C, steps 1-2): spot order replay runner (maker_only, real create and cancel times, event_order=delta_first in the run config only… |
| 2026-11-11 23:16 | outer | `edaf768` | feat(Track C, step 3): FillModelV2 fit on real outcomes (engine placement features, real labels and censoring, IPCW, chronological folds, Br… |
| 2026-11-11 23:26 | outer | `a0e0d71` | chore: January wrapper ghost modes (kwarg only when on), day-1 summary wrapper |
| 2026-11-12 01:41 | outer | `00ab7e6` | Track C steps 1-3 results and item 3: evaluator buckets (queue in order multiples, ticks from touch, not-placed); aggregates for 14 days x 3… |
| 2026-11-12 01:41 | outer | `eeb0733` | docs(Track C): 839 of 864 cancels is 97%, not 99% |
| 2026-11-12 02:43 | outer | `19450ae` | feat(Track C, step 5): perp taker check (8 real Market IOC orders on ADA/MNT 2026-04-29 through the core TakerExecutor on the converted arch… |
| 2026-11-12 02:47 | outer | `f00918b` | fix(Track C, steps 2-3): score with the TOLERANCES.md definitions fixed on 10 Nov (stale = last book message > 1 s at placement; queue in qu… |
| 2026-11-12 02:49 | outer | `869df79` | feat(Track C, step 4): report.html built from the committed aggregates (pre-registered verdicts, steps 0-3 and 5, March tie side check, limi… |
| 2026-11-12 03:04 | core | `f7b7cc3` | feat(CR-LQ): liquidity-aware tactic choice in choose_tactic (TacticChoiceConfig.liquidity_aware, default off; MarketState order_qty, executa… |
| 2026-11-12 03:04 | outer | `25f7879` | test(CR-LQ): liquidity-aware choose_tactic (off and None fields identical on the grid, one test per LQ reason, partial-depth residual, MARKE… |
| 2026-11-12 03:13 | outer | `d88a4be` | docs: report C73 and plan update (margin price rule, profile-only orders, Track C merge, day-1 rerun, ghost and partial hedge, CR-B check, C… |
| 2026-11-12 03:17 | outer | `122cd17` | Track C: 2c cause (amended orders: the export keeps the final price with the original create time; no amend flag in bybit_30d.zip), post-hoc… |
| 2026-11-12 03:26 | outer | `c468a9a` | Merge branch 'integration-2026-11-01' into sim-validation |
| 2026-11-12 03:37 | outer | `fe5ea27` | merge(Track C): sim-validation 80e28a6 (event_order delta_first, non-default) and 093ca45 (notes) |
| 2026-11-12 04:00 | outer | `84ac38a` | docs+fix: C74 (review of C73: Track C finish, day-1 cap mechanics, margin transition causes), owner decisions, stale E2 manifest line refres… |
| 2026-11-12 04:45 | outer | `0742985` | Track C: owner answers (TOLERANCES.md addendum 3, window 06:00-06:20), current-core re-run cut short (identical), fill rate incl. cancels an… |
| 2026-11-12 05:19 | outer | `7f80687` | docs(Track C): handoff for the integration session (what to merge, tests 2565 passed on the merged branch, results, rules, data facts, open … |
| 2026-11-12 06:05 | core | `977fcdb` | feat(E0 c, e, f, g): layer reservation gate before the OMS reserve with rollback (count default, enforce opt-in), hedge children observed by… |
| 2026-11-12 06:05 | outer | `60ddefc` | feat(E0 c, e, f, g): replay options layer_risk_mode, reconcile_mode, observations; exec_reconciliation and observation in the execution_laye… |
| 2026-11-12 06:37 | core | `6ee9d71` | feat(E0 d): the layer decides the venue (fixed assignment: first maker venue rests, the other hedges; route_venue, decide_route), StrategyDi… |
| 2026-11-12 06:37 | outer | `0e408e0` | merge(Track C): sim-validation 2cbd9ea..7f80687 (spot simulator validation: validation/ package, opt-in scheduled cancel in backtester.py, r… |
| 2026-11-12 06:37 | outer | `69cfe65` | feat(E0 d): replay option layer_route_mode, model_choices in the manifest (consume_liquidity deliberate), every-level own-fill invariant, ro… |
| 2026-11-12 14:13 | core | `abb61bf` | feat(EMS note round 2): quote validity (withdrawal), hedge cap basis and size_aware cap, grid rounding without loosening (unwind, planned he… |
| 2026-11-12 14:13 | core | `e9eff6e` | feat(amend): AMEND_PENDING lineage in the core OMS, off by default (OMS.amend_enabled) |
| 2026-11-12 14:13 | outer | `64320ff` | feat(EMS note round 2): v1_8 and v1_9 profiles, session replay (decision events file, cancel reasons, participation block), tests (quote val… |
| 2026-11-12 14:13 | outer | `a78ce5b` | test(amend): AMEND_PENDING invariants (fill during pending booked once and hedged once, accepted request confirms nothing, reject -> query a… |
| 2026-11-12 14:46 | core | `eb75f85` | feat(EMS note section 6): processing_ms (decision and risk processing time, default 0), lifecycle_report by regime, stage_trace, late-succes… |
| 2026-11-12 14:46 | outer | `4b615d9` | feat(EMS note section 6): lifecycle report option, regime sampler, stage-trace evidence files for the EMS cases, feed-gap and late-success t… |
| 2026-11-12 19:03 | core | `249f171` | fix(hedge chain, rate limits) and EMS path coverage: RETRYING -> HEDGED/PARTIALLY_FILLED on a late success (stale retry timer dropped); rate… |
| 2026-11-12 19:03 | outer | `5a75846` | feat(v1_9 EMS acceptance replays): scenario runner, clean March wrapper, matrix and report builders, regime boundaries (March training slice… |
| 2026-11-12 19:18 | outer | `6cd6738` | feat(v1_9 acceptance 2k, 2f): breaker on the replay (pause when flat resumes by itself; trip cancels quotes, flattens MARKET_BANDED, stays t… |
| 2026-11-13 03:55 | core | `91048f4` | feat(E0 owner decisions 13 Nov, core): maker ack deadline as a policy field, failed-hedge silent-carry bound from the profile, exchange-side… |
| 2026-11-13 03:55 | outer | `156dcf4` | feat(E0 owner decisions 13 Nov, outer): v1_9 ack deadline on and one-lot silent-carry bound, 2l/2c/2m/2h replays, thin-touch case, restart-r… |
| 2026-11-13 13:29 | core | `04195eb` | feat(CR-MQ part 2, core): ems-layer market-making quote (pairing none, execute_quote, per-pair inventory cap, one-leg reserve), observer bui… |
| 2026-11-13 13:29 | outer | `719c127` | feat(CR-MQ part 2, outer): pairing none refused for arb profiles, quote/cap/amend/restart/snapshot tests, contract sections, plan entry of 1… |
| 2026-11-13 15:34 | core | `4f1dbc4` | feat(restart reconciliation, core): a gap since the last persisted state longer than the lookback (24 h) is reported and keeps the gate clos… |
| 2026-11-13 15:34 | outer | `4ef6cd3` | feat(v1_9 profile safety, outer): SessionReplay profile_safety (layer gate enforce, profile breaker), all v1_9 cases rerun, attribution runs… |
| 2026-11-13 16:16 | core | `1509601` | feat(RPI switch, core): MakerConfig.exclude_rpi_trades (off by default), on_trade(..., rpi=False) passes rpi to _on_trade, the queue adapter… |
| 2026-11-13 16:16 | core | `fbe7c6d` | feat(breaker dust and flatten, core): net-exposure trigger ignores a residual below one hedge-venue lot (counted, shown); a flatten remainde… |
| 2026-11-13 16:17 | outer | `1b55fb6` | feat(breaker dust and flatten, outer): tests (dust trigger, flatten dust once, backoff, one event per state change), dust in the end-of-day … |
| 2026-11-13 16:17 | outer | `39bc6ff` | feat(RPI tests, native_ems marker, outer): RPI switch tests (default off byte-identical, on never fills, driver passes the flag); native_ems… |
| 2026-11-13 19:51 | core | `5612dd3` | fix(breaker trip, core): a trip escalates hedge chains with no order in flight (they unwind once) and flattens only the net no open plan man… |
| 2026-11-13 19:51 | outer | `008878f` | feat(rehearsal preparation, outer): approved production limits in v1_9 and the real-orders table, 2c rule rewritten to the breaker design (b… |
| 2026-11-13 20:41 | outer | `820d138` | feat(end-to-end rehearsal 2026-10-29): v1_9 with the approved limits twice (byte-identical) and v1_7 beside it, new report e2e_rehearsal_202… |
| 2026-11-13 22:54 | core | `f0a2871` | feat(CR-MQ part 3): session-level quote interface for market-making strategies |
| 2026-11-13 22:54 | outer | `819ca13` | feat(CR-MQ part 3 tests, outer): quote placed/amended/partly filled/cancelled, late fill booked once, inventory cap, exit IOC, blocked quote… |
| 2026-11-14 01:14 | outer | `99ba0f5` | test(fixtures, outer): tests read synthetic fixtures from tests/fixtures, not untracked data/, config.yaml or examples/ |
| 2026-11-14 02:27 | core | `e03cb37` | feat(edge calibration 13 Nov, items 1-3): entry hedge at the VWAP, account fee check at start-up, expected funding term (off) |
| 2026-11-14 02:27 | outer | `d925e2e` | feat(edge calibration 13 Nov, outer): v1_9 sets entry_hedge_price vwap and oms.account_fee_check, switch table, tests, v1_9 1 SOL before/aft… |
| 2026-11-14 03:22 | core | `e78a8bf` | feat(funding and fees 14 Nov): funding stop-quoting window, funding stream routing, real-order modes always read account fees |
| 2026-11-14 03:22 | outer | `dc00db7` | feat(funding and fees 14 Nov, outer): v1_9 funding values (8 h, floor_zero, 30 s window), production-limits list, replay labels, tests, 1 SO… |
| 2026-11-14 04:53 | core | `fc54c15` | feat(E3 participation limit, S0 repricing in the session runtime, layer escalate fix) |
| 2026-11-14 04:54 | outer | `af84a04` | feat(E3 participation limit, S0 repricing, outer): v1_9 limit and cap, new profile v1_9s, tests, sweep and 2i results, tolerances section O,… |
| 2026-11-14 07:26 | core | `4fcd51e` | fix(E3 participation limit): look the level volume up on the venue's own tick grid |
| 2026-11-14 07:26 | outer | `50db9e6` | fix(E3 participation limit, outer): corrected sweep and identity, supersedes the first sweep, plan correction with the dust finding, case 2i… |
| 2026-11-14 13:33 | core | `74b8af8` | feat(depth quality, core): gap depth and flicker per venue and side, choose_tactic gap rule, journal evidence; all off by default |
| 2026-11-14 13:33 | outer | `b2a4e25` | feat(depth quality, outer): tests, replay wiring, factor study rules and tables, identity run, plan entry |
| 2026-11-15 21:38 | core | `0436b3a` | feat(step 2, own consumption and refill, core): own_impact refill in the order book, queue adapter and fill engine, off by default |
| 2026-11-15 21:38 | core | `5a1f933` | feat(step 1, CR-LQ fill-range rule, core): fill_range in simulation/impact.py, choose_tactic reads it, off by default |
| 2026-11-15 21:38 | core | `977a050` | feat(earlier orders 14 Nov, core): shortfall split, Cont-Kukanov order split, market-state survival and evidence provider |
| 2026-11-15 21:39 | outer | `3e0f8bb` | docs(steps 3-9 and cost scripts, outer): large-size gap results and rules, probe plan, cost scripts and settings, contract and plan entries |
| 2026-11-15 21:39 | outer | `5c924be` | feat(step 10, mainnet probe, ollog): perp probe v2 (caps, kill switch, send-time log, amend, fast streams, paper mode), Keychain testnet-key… |
| 2026-11-15 21:39 | outer | `67eeac0` | feat(steps 1-2, replay wiring, outer): impact settings and own_impact refill in the session replay, run_day flags, impact model tests |
| 2026-11-15 21:39 | outer | `f5ac7a4` | feat(earlier orders 14 Nov, outer): tests for depth quality step B, order split and shortfall split; case 2 expected fill regenerated |
| 2026-11-17 15:30 | outer | `9eeb3fd` | docs(gates and queue, outer): GATES.md records v1_11 and v1_12 as NOT FROZEN with observed hashes; BUILD_QUEUE settled decisions, revised or… |
| 2026-11-18 14:34 | outer | `02d9f87` | chore(gates, outer): GATES.md lists v1_13 and v1_14 as NOT FROZEN; regenerate two case7 amend traces after the 2i fixes (amend confirms afte… |
| 2026-11-18 17:16 | outer | `006011e` | chore(tests, outer): test-only pin hypothesis==6.170.15 and sortedcontainers==2.4.0 (owner approved the download, 18 Nov); wheel hashes in p… |
| 2026-12-02 12:57 | outer | `d44012a` | docs(CLAUDE.md, impact audit, outer): Core map and run path checked against the code; audit R-2 corrected (strategy reads the shifted views) |
| 2026-12-02 12:58 | outer | `f358176` | docs(CLAUDE.md, outer): Core map rows updated for the Part C fit move and the A4 shared feeder |
| 2026-12-03 00:58 | outer | `82a0c4b` | chore(OKX recording wrapper, outer): run_three_venue_record.py (three-venue and derivs modes, 8 MB parts, OKX derivatives via core f8ae54d),… |
| 2026-12-03 10:45 | outer | `925f0bf` | chore(e3_sweep, outer): results moved to the Tokyo VM by the owner (~/out/integration/e3_sweep, 3 Dec 2026); removed from the Mac working tr… |
| 2026-12-03 11:01 | outer | `798eafd` | chore(s1, outer): S1 label/selection results and scripts moved to the Tokyo VM by the owner (~/out/integration/s1, 3 Dec 2026); removed from… |
| 2026-12-04 14:33 | core | `a2f8ff4` | fix+feat(coordinator 4 Dec, core): stale live-quote count; operator acknowledgement of testnet drill orders (OFF) |
| 2026-12-04 14:33 | outer | `c9d9410` | test(coordinator 4 Dec, outer): stale live-quote count and operator acknowledgement of testnet drill orders (core a2f8ff4) |
| 2026-12-04 14:38 | outer | `1b02abb` | feat(proof 5b, outer): testnet_amend_drill --steps P5B: forced cases on all three venues (owner 4 Dec) |
| 2026-12-04 16:42 | core | `cd47cd1` | fix(proof 5b, core): OKX REST rows 51006 price_band_reject and 51169 reduce_only_reject, observed on OKX demo 4 Dec (proof 5b run 1, both ca… |
| 2026-12-04 16:42 | outer | `506881e` | test+gates+drill(proof 5b fixes, outer): test for the OKX rows 51006/51169 (failed before core cd47cd1); drill: case 8 holds the hedge venue… |
| 2026-12-04 16:57 | outer | `71f9045` | drill+gates(proof 5b rerun, outer): venue_state retries a transient venue read error (5 tries, 15 s apart; Bybit testnet answered /v5/order/… |
| 2026-12-04 19:58 | outer | `e50b39f` | drill+test+gates(proof 5b open items, outer): the three-venue drill (build_three) now applies the candidate's close_reservation rule, the sa… |
| 2026-12-04 20:09 | outer | `33e39b1` | drill+test+gates(proof 5b case 8 forcing, outer): the case 8 hedge book-age limit is 1 ms (P5B_HOLD_AGE_NS; at 2 s rerun 2's Binance and OKX… |
| 2026-12-04 20:15 | outer | `dd48aa4` | results(proof 5b, outer): plan with its addenda (each written before its run) and results of run 1 and reruns 1-3 on Bybit testnet, Binance … |
| 2026-12-05 05:31 | outer | `7bc4f68` | docs(CLAUDE.md, outer): owner rule 5 Dec "Extend, don't create: how to show it" for every order in every session: a reuse note (EXISTS / CHA… |

</details>


### 4.2 Build session (`hedge-dust-carry-in-oms`), 16 Nov – 5 Dec, archived

- **16–18 Nov:**
  - hedge dust carry in the OMS and profile v1_10; orders 2–3; case 2i on v1_10;
  - A9 recorder fixes (per-frame cost);
  - W1 feed health and clock (`time_integrity.py`, `live_feed.py`); W2a;
  - queue items (c)–(f): one session builder for paper and replay, tier parser, testnet drill on v1_10;
  - go-live stage 1; v1_15 runs; one pinned test download.
- **19–21 Nov:**
  - Phase 1, real-order correctness F04–F07 (v1_16): testnet drill, amends, dust-bound latch;
  - Phase 2: F03 production time source (chrony offset and uncertainty), F02 envelope and the SOL size ladder (v1_17);
  - N1/N2/item 9/RPI/depth counter;
  - v1_18 with every built capability ON;
  - single-candidate order parts 1–2: lifecycle registry, session command, economics switch.
- **21–23 Nov, Phase 3:**
  - W12 timing and parity; dynamic hedging and routing (items 1–6);
  - testnet keys moved to environment variables;
  - on the Tokyo VM: clock gate, A2 paper parity, T1 testnet (Binance leverage), A1 follow-up, recorder timer and trade-arrival stamps;
  - C4 stale-quote rule, C3 entry refusal on hedge depth, B5 policy table;
  - cancel-owed fix; drills T2/T3/T6/T8; reject classifier fix; v1_18 pinned (`f2f2f096`);
  - private streams (new file `private_stream.py`, approved);
  - Mac disk cleanup.
- **24–26 Nov:**
  - four follow-up fixes; VM sync and testnet rerun;
  - D1–D4 (D4 split); K1 OKX market data; OKX time probe;
  - 9B; A2 CASE cause found (host processing about 1.95 ms).
- **27–29 Nov:**
  - K3 and K3B OKX venue (maker or hedge); OKX demo drill;
  - C4 on 30 Oct (3 hours, then the full day), funding rebooked;
  - funding reconciliation fix; small duplicates folded;
  - impact-audit build order items 1–5.
- **30 Nov – 2 Dec:**
  - sim integrity Part A (A1–A7), A2 refresh gap, A5 (one market state);
  - B2–B5 and Part D; R1/R2; Step 4; half-tick rounding; Part 3 book holes; OWN-1;
  - tiers and lot floor; G1/G3 gates;
  - the gap batch from the backtester audit; book sanity (OKX REST cross-check).
- **3 Dec:**
  - owner-decision queue; v1_18 re-pinned (`81a7e92d`); stale-mid checks;
  - the alarm/reconcile batch from the Phase 4 reports;
  - VM recorders (compression loop, stop at 19:32 UTC);
  - close-out and acceptance as core writer and VM operator; the accepted-day table (sprint 1);
  - proof 2c live capture; the 30-minute testnet session with testnet fees; stage E paper parity.
- **4 Dec:**
  - parity diagnosis (replay clock switch `c68e4c3`, RPI flag fix `7dbbf5f`); paper trade-processing timings;
  - recorder stall: close worker `0617b77`, event retention, I/O thread `0af3916`;
  - recorder process-split design; v1_21 (`d28aa81`); acceptance (g) on Singapore (INCONCLUSIVE);
  - plan-store and restart-recovery answers; the traces session started.
- **5 Dec:** end-of-session GC freeze during the rebuild (core `5bb183f`, outer `1b9480c`). Code edits on hold since the SOR order went to c-calibration.

<details><summary>Commits made by build session: 274 (outer 166, core 108)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-11-16 08:43 | core | `c24289c` | feat(hedge dust carry, core): a hedge chunk below the venue minimum is carried in one signed balance per venue and added to the next hedge, … |
| 2026-11-16 08:43 | outer | `fb94de8` | feat(hedge dust carry, outer): v1_10 profile, replay minimum option, tests, matrix row |
| 2026-11-17 03:16 | core | `8879905` | feat(profile v1_10 support, core): 1 s no-requote after a withdrawal, real-order amend guard, 5 s mark rule (mark_stamp), amend tick snap, p… |
| 2026-11-17 03:17 | outer | `27a838e` | feat(profile v1_10, outer): v1_10 completed, v1_9 freeze pin, replays and matrix rows, tests |
| 2026-11-17 04:45 | core | `bd8c8eb` | feat(Order 3 limits A1-A8, core): order-rate bucket, daily loss stop, clock-offset gate, margin WARNING stop, missing-marks kill, account ti… |
| 2026-11-17 04:48 | outer | `a28210d` | feat(Order 3 limits A1-A8, outer): v1_10 carries oms.session_limits, replay wiring, tests, injected cases, matrix rows, contract |
| 2026-11-17 04:48 | outer | `dbf0c56` | feat(Order 3 A9, outer): stress proof harness and its result (10,000 events/s per venue FAILED on this Mac: the recorder, not the session, i… |
| 2026-11-17 05:44 | core | `660dbec` | fix(A9, core): live recorder bounded flush, byte counters and no asdict copies; book frames stamped at arrival (switch), backlog resync |
| 2026-11-17 05:44 | outer | `f45fedf` | fix(A9, outer): tests for the recorder bytes and the arrival stamps, harness reconnect and ground-truth lag, rerun results, v1_10 turns arri… |
| 2026-11-17 06:39 | core | `22e41ba` | feat(Order 3 B, core): pair-close switch arb.close_pairs reduce_only_quote (off by default, not in v1_10) |
| 2026-11-17 06:39 | outer | `1ef06e5` | feat(Order 3 B, outer): tests, the 29 Oct on case and matrix row, contract for the pair-close switch |
| 2026-11-17 09:57 | core | `d6a1aba` | feat(Order 3 C, core): the daily loss stop's low point records when it was, the two mids and the positions |
| 2026-11-17 09:57 | outer | `0c0a338` | feat(Order 3 C, outer): rehearsal rerun on the 17 Nov code, a new report beside the 13 Nov one |
| 2026-11-17 11:02 | core | `3ec11c7` | feat(W1 feed health and clock, core): state model per venue, instrument and stream, clock reference, time fixes, live records; observation o… |
| 2026-11-17 11:02 | outer | `cc68e0a` | feat(W1 feed health and clock, outer): profile v1_11, replay wiring, sequence-reset records, tests, injected cases, historical verdicts, con… |
| 2026-11-17 11:51 | core | `931c554` | feat(W2a, core): journals on disk as they happen, journal cap flag |
| 2026-11-17 11:52 | outer | `bb62bbd` | feat(W2a, outer): one session builder, run record with input and output hashes, replay interlock, session compare, hygiene |
| 2026-11-17 12:58 | core | `fb8f931` | feat(W2b, core): incident capture in the live recorder, offline window cut, incident audit |
| 2026-11-17 12:58 | outer | `af7b980` | feat(W2b, outer): profile v1_12 (incident_capture block), incident tests, Q3 dry run, contract |
| 2026-11-17 13:43 | core | `c27a463` | fix(2i items 1-8, core): amend confirmed only when live at the venue, in-place amend, owed query after an amend timeout, lost amend as timeo… |
| 2026-11-17 13:43 | outer | `75c01d2` | fix(2i items 1-8, outer): tests for each item, contract section, identity and suite evidence |
| 2026-11-17 14:23 | outer | `acb1040` | feat(2i item 10, outer): the dense arb 2i case on v1_10 on real amends; the 2i audit reads the in-place amend and reports reasons, lost time… |
| 2026-11-17 15:14 | core | `aaabf01` | feat(queue item d, core): feed health in its own module (feed_health.py), the owner's actions of 16 Nov: hedge-venue scope for withdrawal, U… |
| 2026-11-17 15:14 | outer | `45d9c7e` | feat(queue item d, outer): v1_11 carries the owner's feed-health decisions (FEED_DELAYED 1000 ms, block on DEGRADED, withdraw on the hedge f… |
| 2026-11-17 15:14 | outer | `d6c17fa` | docs(queue item d, outer): contract section for the feed-health actions of 16 Nov (missed by 45d9c7e) |
| 2026-11-17 15:51 | core | `a6d2b23` | feat(queue item c, core): a real-order session takes its views from the live feed (build_live_views, the one view builder), no simulated ven… |
| 2026-11-17 15:51 | outer | `17da623` | feat(queue item c, outer): real_order_problems in the profile setup, tests for the live-feed views and the refusals, contract; (e) Bybit tie… |
| 2026-11-17 15:55 | core | `19e52f7` | feat(queue item e, core): a REPLACE on the perpetual testnet transports is an amend in place (Bybit amend-order, Binance modify-order), neve… |
| 2026-11-17 15:55 | outer | `fa2fe16` | test(queue item e, outer): the perpetual testnet amend on fake venues: one order before and after, a refused amend, an amend after a fill, n… |
| 2026-11-17 16:05 | core | `c9a7abd` | feat(queue item e, core): the capability matrix lets the two perpetual testnet transports replace (they amend in place); spot still cannot |
| 2026-11-17 16:05 | outer | `8a59620` | feat(queue item e, outer): the testnet amend drill on the platform OMS (testnet only, Keychain keys, aggregates only) and its results; capab… |
| 2026-11-17 16:07 | core | `b361f71` | chore(queue item f, core): config.testnet.example.yaml follows the config schema and loads; config.yaml moved to discarded (outer discarded/… |
| 2026-11-17 16:07 | outer | `8c793c5` | chore(queue item f, outer): config.yaml kept in discarded/v1.1 with a MANIFEST line; test that the testnet example loads and holds no secret |
| 2026-11-17 16:25 | outer | `723be0a` | chore(gates, outer): full suite after queue items c, e and f: UNCHANGED against the 93 baseline (3,927 passed) |
| 2026-11-17 18:37 | core | `1372767` | feat(W6, core): dislocation episodes, notify-only |
| 2026-11-17 18:37 | core | `ce48595` | feat(W7 7.D, core): the pre-trade estimate per order (switch off by default) |
| 2026-11-17 18:37 | outer | `92c35e2` | feat(W7 7.D, outer): profile v1_14 (pre-trade estimate per order), signal rows, tests, contract, gate results |
| 2026-11-17 18:37 | outer | `97f7708` | feat(W6, outer): profile v1_13 (dislocation, notify-only), replay outputs, tests, contract, gate results |
| 2026-11-17 18:54 | core | `c0d6885` | fix(W6, core): read the session's dislocation monitor through getattr |
| 2026-11-17 19:09 | outer | `20d8611` | chore(gates, outer): full suite after W6 and W7 7.D: UNCHANGED against the 93 baseline after the core getattr fix c0d6885 |
| 2026-11-18 16:58 | core | `9de0c40` | feat(v1_15, core): simulator rule: a post-only amend to a crossing price ends the order (switch off by default) |
| 2026-11-18 16:58 | outer | `f82f9ca` | feat(v1_15, outer): profile v1_15 (post-only amend to a crossing price ends the order), tests, case-2i audit counts, dense 2i case and rehea… |
| 2026-11-18 16:59 | outer | `6a48d1b` | chore(gates, outer): pin profiles v1_11 .. v1_15 (owner 18 Nov, go-live stage 1) |
| 2026-11-18 17:14 | outer | `f1b1598` | chore(gates, outer): full suite after v1_15 and the v1_11 .. v1_15 pins: UNCHANGED against the 93 baseline (3,946 passed) |
| 2026-11-20 03:54 | core | `4eeb9b6` | feat(F06, core): aggregate dust bound and late fills after a close (switches off by default) |
| 2026-11-20 03:55 | outer | `379662a` | feat(F06, outer): profile v1_16 (dust bound 50 USDT / 300 s ASSUMED, late fills after a close booked and hedged), tests, contract, Phase 1 r… |
| 2026-11-20 04:30 | core | `dafb82e` | feat(F05, core): per-pair close reservation and exit rules (switches off by default) |
| 2026-11-20 04:30 | outer | `1f2688e` | feat(F05, outer): v1_16 writes pair close and the reservation OFF explicitly with inert exit keys, profile switches, replay report keys, F05… |
| 2026-11-20 04:32 | core | `255816e` | feat(F07, core): account effective rules, start-up tier match, separate fee and risk snapshots (switch off by default) |
| 2026-11-20 04:33 | outer | `d1a6a72` | feat(F07, outer): v1_16 oms.session_limits.account_tier_check, account-rules / tier-match / reserved-margin tests, contract, Phase 1 results… |
| 2026-11-20 04:40 | core | `b00d80e` | feat(F04, core): an amend that ends the order is reported at once; the amend journal audit at the end of every real-order session |
| 2026-11-20 04:43 | outer | `67c9ab5` | feat(F04, outer): testnet drill rerun on v1_15 (all steps PASS, both venues, flat at the end), per-venue outcome table, F04b fake-venue faul… |
| 2026-11-20 05:23 | outer | `9465615` | chore(Phase 1, outer): v1_16 NOT_FROZEN in GATES.md, end-of-phase gates (G1 sharded: 93 baseline + 4 load-sensitive timing tests that pass a… |
| 2026-11-20 15:19 | core | `776c2a9` | feat(Phase 2, core): F06 aggregate dust rule, F03 clock offset limit / chrony source / monotonic session clock, F02 envelope filters and str… |
| 2026-11-20 15:19 | outer | `a415bbd` | feat(Phase 2, outer): v1_17 profile, F06 / F03 / F02 tests and contract, ollog hostmeasure, size-rung metrics, Phase 1 G1 rerun, G3 / G4 |
| 2026-11-20 16:31 | core | `027c111` | fix(N1, N2, core): one partial rule for every maker quote; a pairing-none quote never enters HEDGE_UNWIND; quantity amend; amend lineage sur… |
| 2026-11-20 16:31 | outer | `b9691c8` | test(N1, N2, outer): both pairings, scripted from the MM session's descriptions: partial then price / quantity amend, reject, timeout, fill … |
| 2026-11-20 16:33 | core | `6a82bad` | feat(item 4 RPI, core): a print whose quality flags carry RPI is RPI too (upstreamed from the MM session's 5201b34; the rest of that switch … |
| 2026-11-20 16:33 | outer | `5f52d7e` | feat(item 4 RPI, outer): the run record lists maker.exclude_rpi_trades in every run, on or off (outside every identity comparison and pinned… |
| 2026-11-20 16:38 | core | `306aa08` | feat(item 5, core): captured-depth counter, every strategy: resting orders placed beyond the capture, fills booked on them, taker walks that… |
| 2026-11-20 16:38 | outer | `3322ed4` | feat(item 5, outer): the manifest's captured_depth block (written when the switch is set or anything was counted, as the participation block… |
| 2026-11-20 16:56 | outer | `44a74e8` | docs(Phase 2, outer): results: F06 pair-close rerun (0 blocked, age alarm, open item 7,859.8 s), SOL size ladder series i (6 rungs PASS, ver… |
| 2026-11-20 19:10 | outer | `50d196e` | docs(N-order, outer): results: item 0 reproduction table (arb path: NO), N1 / N2 / RPI / captured-depth DONE, item 9 report (breach latches … |
| 2026-11-21 00:14 | outer | `1a21a8f` | feat(v1_18 candidate, outer): perp_perp_maker_taker_v1_18, the production candidate (NOT FROZEN, READY TO PIN): v1_17 + pair close and its r… |
| 2026-11-21 05:18 | core | `9a1906e` | feat(single-candidate PART 2, core): profile lifecycle registry (CANDIDATE v1_18, FROZEN_BASELINE v1_2 / v1_9, ARCHIVED, OUT_OF_SCOPE; REFER… |
| 2026-11-21 05:18 | outer | `cae4c99` | feat(single-candidate PART 2, outer): replay command `batch_backtest session` (run_day.py is a wrapper; --set needs --case; overrides, case … |
| 2026-11-21 06:55 | core | `623e9c1` | feat(Phase 3 batch 1, core): A5 event-order ambiguity (pure: offset-corrected exchange times, /t_a - t_b/ <= u_a + u_b PROPOSED, resolution … |
| 2026-11-21 06:56 | outer | `9833bac` | feat(Phase 3 batch 1, outer): causal_intervals switch (replay writes causal_intervals.json; ON in v1_18, owner 21 Nov: observe-only switches… |
| 2026-11-21 06:57 | core | `2925298` | chore(1c, core): move the stale trees out of the core repo, not deleted (owner 21 Nov, item 3): src/ (the 12 Oct snapshot, 171), the nested … |
| 2026-11-21 06:57 | outer | `a8af24d` | chore(1c, outer): discarded/v1.18/crypto_stat_arb/ receives the core repo's stale trees, moved not deleted (owner 21 Nov, item 3): src/ (171… |
| 2026-11-21 07:13 | outer | `650d92a` | feat(items 2, 4, 5, outer): the eight owner switch decisions recorded in profiles.SWITCH_DECISIONS (4 OFF BY DECISION, 2 inert, 2 scenario; … |
| 2026-11-21 20:09 | core | `2f21104` | feat(item 6, core): testnet command (owner 21 Nov, 6 a): `live-paper --execution-mode venue_testnet --real-orders-testnet` for the CANDIDATE… |
| 2026-11-21 20:09 | outer | `d3cc589` | feat(item 6, outer): testnet command tests with fake adapters only (9 refusals before any secret read, wrong leverage refused, armed CANDIDA… |
| 2026-11-21 20:30 | core | `3979f40` | feat(item 6 a, core): testnet keys from environment variables (owner 21 Nov): testnet.EnvironmentTestnetSecretManager (BYBIT_TESTNET_KEY / _… |
| 2026-11-21 20:30 | outer | `e8d091b` | feat(item 6 a, outer): environment-variable testnet keys: tests (default source is environment variables; missing keys refuse naming the var… |
| 2026-11-21 21:58 | core | `7672328` | feat(Phase 3 part 1, core): B4 shadow routing: execution.routing.mode fixed (absent; hash unchanged) / shadow; dynamic_role refused (MAKER_M… |
| 2026-11-21 21:58 | outer | `156a3c6` | feat(Phase 3 part 1, outer): B4/B5 tests (mode key, shadow = fixed on every trading output with records that verify and reproduce, provider … |
| 2026-11-21 21:58 | outer | `34f1a02` | docs(item 6 c, outer): arb.close_withdraw ON against OFF table, full 29 Oct day, CASE profile (EXPLORATORY; switch stays OFF) |
| 2026-11-22 09:49 | core | `aa3779e` | feat(Phase 3 parts 2-5 + A2, core): budget blocks execution.budgets.hedge {retries, max_slippage_bps} / .emergency {unwind_attempts, max_sli… |
| 2026-11-22 09:49 | outer | `23bf5c7` | feat(Phase 3 parts 2-5 + A2, outer): budget blocks applied in apply_profile (identity of the profile as written) with switch rows (oms.resid… |
| 2026-11-22 10:06 | outer | `d1b2961` | feat(Phase 3 B4, outer): shadow routing ON in v1_18 (observe-only; switch-off identity full day 26/26, on vs off first 3 hours only route fi… |
| 2026-11-23 02:09 | core | `042870a` | feat(Phase 3 C4, core): stale-quote rule arb.stale_quote_rule (off / entry_checks), OFF in every profile |
| 2026-11-23 02:09 | core | `0d02815` | feat(A3 T1, core): testnet fee case: testnet-only fee tiers, accepted by venue_testnet only with --strategy-case |
| 2026-11-23 02:09 | outer | `3c34b6b` | feat(Phase 3 C4, outer): switch row arb.stale_quote_rule, tests C4StaleQuoteRule (6), C4_RESULTS |
| 2026-11-23 02:10 | core | `e99f289` | feat(A1 follow-up, core): recorder write timer; trade arrival stamps (observe-only, off by default) |
| 2026-11-23 02:10 | outer | `3a73c34` | feat(A1 follow-up, outer): tests RecorderWriteTimerAndTradeArrival (5); A1 follow-up report; post-C4 suite results |
| 2026-11-23 02:10 | outer | `b4242b1` | feat(A3 T1, outer): tests TestnetFeeCase (3); Tokyo VM results report and aggregate evidence |
| 2026-11-23 09:11 | core | `3495e5f` | feat(cancel race, core): owed-cancel resend oms.cancel_owed_resends (0 = off in every profile) |
| 2026-11-23 09:11 | outer | `1b6e1f2` | feat(cancel race, outer): switch row oms.cancel_owed_resends, tests CancelOwedResend (8), cancel race finding and gates |
| 2026-11-23 09:12 | core | `cc37675` | feat(live fixes a+b, core): restart reconciliation at live start-up; SIGINT/SIGTERM cancel and drain resting quotes (venue_testnet only) |
| 2026-11-23 09:12 | outer | `88e933e` | feat(A3 T1 option iii, outer): testnet amend drill steps T1 and R, --keys env, Binance min-notional sizing; drill results |
| 2026-11-23 09:12 | outer | `bf7d989` | feat(live fixes a+b, outer): tests RestartReconciliationAtStart (4), GracefulStopCancelsQuotes (5); results |
| 2026-11-23 11:26 | core | `8095d4d` | feat(Phase 3 batch 3, core): C3 entry refusal on hedge depth arb.entry_hedge_depth_check (OFF); B5 policy table (observe-only); C4 book ages… |
| 2026-11-23 11:26 | outer | `a64c0ff` | feat(Phase 3 batch 3, outer): C3 switch rows and profile copy of the cap bound; parity report (strategy counters, closed-gate windows, NOT_E… |
| 2026-11-23 12:20 | core | `03b6f3e` | feat(Phase 3 batch 4, core): C1 cap dynamic mechanism (fitted table as explicit input, refused without one or outside the OMS); D1 candidate… |
| 2026-11-23 12:20 | outer | `950217b` | feat(Phase 3 batch 4, outer): tests C1DynamicCapMechanism (4), D1D2CandidateReservationsAndFallback (4); parity window offsets; contract sec… |
| 2026-11-23 12:50 | core | `fd056d2` | fix(restart reconciliation, core): Bybit snapshot reads the recent closed orders (openOnly=1); owner rule: a closed unknown order with no fi… |
| 2026-11-23 12:50 | outer | `458fb14` | fix(restart reconciliation, outer): tests for the owner's unknown-order rule and the Bybit recent-closed read; read-only Bybit testnet check… |
| 2026-11-23 14:11 | outer | `759e904` | feat(A3 T2, outer): testnet drill step T2 (restart with a resting quote, SIGKILL child, reconcile against the real accounts); T2 PASS on Byb… |
| 2026-11-23 16:28 | outer | `54d66d5` | chore(pin, outer): v1_18 PINNED at f2f2f096 (owner 23 Nov); added to MUST_BE_PINNED |
| 2026-11-23 17:25 | core | `5499f30` | fix(reject classifier, core): read the venue code out of the live transports' reject text; Binance -4024 row |
| 2026-11-23 17:25 | outer | `997168a` | feat(A3 T3/T6/T8 + reject classifier tests, outer): testnet drills at the OMS level (T3 PASS, T8 FAIL: reject unmapped, now fixed in core 54… |
| 2026-11-24 00:16 | core | `84c5dd6` | fix(unwind reduce-only + restart labels, core): follow-up items 3 and 4 (owner 23 Nov) |
| 2026-11-24 00:16 | outer | `498f2b3` | feat(follow-up items 1-5, outer): T8 unwind and T3 restart tests on fake venues; items 1-2 report; results and gates |
| 2026-11-24 02:33 | core | `d5fb446` | feat(private order streams, core): Bybit v5 private and Binance USD-M user-data streams behind a session switch (OFF) |
| 2026-11-24 02:34 | outer | `057a8f6` | feat(private order streams, outer): tests on fake venues and fake websockets, doc rows, gates (core d5fb446) |
| 2026-11-25 00:47 | core | `77cb7ee` | fix(venue fee, IOC unfilled, core): Bybit cumExecFee from the private stream; venue fee replaces the modelled fee without double counting; I… |
| 2026-11-25 01:40 | outer | `9ba31cd` | feat(drill + tests, outer): T6 check reworded, STREAM step, session.tick drive; 1c late fill after a trip; IOC-unfilled and venue-fee tests;… |
| 2026-11-25 13:49 | core | `f6760d6` | feat(D1-D3 dynamic_role, core): dynamic route with candidate reservations, per-order hedge checks, fixed-pair fallback |
| 2026-11-25 13:49 | outer | `f2efeea` | feat(D1-D3 dynamic_role, outer): replay refusal, D1D2 drill step, D3 tests; 25 Nov testnet results and gates (core f6760d6) |
| 2026-11-25 13:50 | core | `20746bf` | feat(D4 split, C1 fit, K1 OKX market data, core): split hedge with correlated failures (not wired); C1 fitting procedure; OKX public books a… |
| 2026-11-25 13:50 | outer | `2f62ca0` | feat(D4, C1, K1 tests and results, outer): split, fit and OKX tests on fakes; C1 fit from production-host data; Binance tail diagnosis; gate… |
| 2026-11-25 17:18 | outer | `ac4bb1f` | results(K1 OKX live check, outer): Mac 600 s + Tokyo VM 1 h public book/trades, clock probe |
| 2026-11-25 18:22 | core | `537e6d9` | feat(OKX server-time probe, core): persistent-connection clock probe, report-only, switch OFF |
| 2026-11-25 18:22 | core | `cfee35f` | feat(9B scheduled hedge slices, core): hedge schedule in the OMS, OFF in every profile |
| 2026-11-25 18:22 | outer | `52c66bd` | docs(9B, outer): note the commit hashes in 9B_RESULTS.md and the C5 row |
| 2026-11-25 18:22 | outer | `7563e55` | feat(OKX server-time probe, outer): tests on fakes, reset decision, gates (core 537e6d9) |
| 2026-11-25 18:22 | outer | `ab336a5` | feat(9B scheduled hedge slices, outer): breaker limit to the builders, tests, notes, gates (core cfee35f) |
| 2026-11-26 14:44 | core | `7d670b1` | feat(D4 split hedge, core): split wired into the OMS and the session, OFF in every profile |
| 2026-11-26 14:45 | outer | `7dcc1c4` | feat(D4 split hedge, outer): replay refusal, paper setup routing, tests, notes, gates (core 7d670b1) |
| 2026-11-26 16:29 | outer | `b384f06` | docs(A2 rerun, dynamic_role status, outer): 26 Nov notes |
| 2026-11-26 16:30 | outer | `c61ae8a` | results(A2 replay-only rerun, outer): R0 and R1 copies from the Tokyo VM, 26 Nov |
| 2026-11-27 22:33 | outer | `53cc2ee` | results(C4 30 Oct, outer): stale-quote rule ON vs OFF, 3-hour window, Tokyo VM, 27 Nov |
| 2026-11-27 22:37 | outer | `6d113ac` | docs(K3 plan, outer): OKX demo trading plan, 27 Nov |
| 2026-11-29 01:35 | core | `07a2836` | feat(K3 OKX demo, core): OKX v5 SWAP demo transport, private stream, hedge-only, OFF unless a config lists OKX |
| 2026-11-29 01:35 | outer | `d274fff` | feat(K3 OKX demo, outer): tests, notes, gates, identity baselines re-pinned 28 Nov (core 07a2836) |
| 2026-11-29 01:36 | core | `11dddb0` | feat(K3B phase 1 OKX maker, core): post-only, GTC, amend in place; OKX stream rule; still refused as a session venue |
| 2026-11-29 01:36 | outer | `896ecd6` | feat(K3B phase 1 OKX maker, outer): OKX demo drill, maker tests, plan, notes, gates (core 11dddb0) |
| 2026-11-30 01:50 | core | `75c00a5` | feat(impact audit items 1, 3, 5, core): impact units and names, unsafe levels refused, B-2 snapshot-release switch |
| 2026-11-30 01:51 | outer | `2031ac8` | feat(impact audit items 1, 3, 4, 5, outer): refusals wired, B-2 switch, scenario tests, B-2 measurements, gates (core 75c00a5) |
| 2026-11-30 03:18 | core | `91834d8` | feat(C4 funding option, core): settled funding-rate files into one book; funding.rates_path takes a path or a list |
| 2026-11-30 03:18 | outer | `4eadf52` | feat(C4 funding option, outer): --funding-rates run option, replay wiring, tests, C4 full-day funding rerun (core 91834d8) |
| 2026-11-30 03:19 | core | `c2e98a4` | fix(funding reconciliation, core): the execution reconciliation subtracts the ledger's booked funding |
| 2026-11-30 03:19 | outer | `b0d26c6` | test(funding reconciliation, outer): execution reconciliation with booked funding; gates (core c2e98a4) |
| 2026-12-01 14:26 | outer | `7431ff4` | refactor(SessionReplay duplicates, outer): remove 8 dead duplicate methods; guard test against defining a name twice |
| 2026-12-01 14:27 | core | `109944a` | fix(order 30 Nov Part A, core): Level 3 never sells the same liquidity twice (A1); the replay's book path on the shared feeder (A4) |
| 2026-12-01 14:27 | core | `1c3463e` | fix(OKX demo, core): send a User-Agent on OKX requests; Cloudflare refuses Python's default (403, error 1010) |
| 2026-12-01 14:27 | outer | `b529713` | fix(OKX demo, outer): User-Agent on the drill's public call, test, drill report, gates (core 1c3463e) |
| 2026-12-01 14:27 | outer | `f5ce9d5` | fix(order 30 Nov Part A, outer): replay book events through the shared feeder (A4); tests A1-A7; Part 0 and Part A reports (core 109944a) |
| 2026-12-01 14:44 | core | `2c86ebd` | feat(A2 option 2, core): withheld takes leave only when their orders are provably gone (switch own_take_release, OFF) |
| 2026-12-01 14:44 | outer | `338dd34` | feat(A2 option 2, outer): switch own_take_release (OFF) wired into the replay; tests; reports (core 2c86ebd) |
| 2026-12-01 22:53 | core | `93577f2` | feat(A5 one market state, core): core books = raw + own-impact shift under a switch (impact.one_market_state, OFF) |
| 2026-12-01 22:53 | outer | `bc0eeae` | feat(A5 one market state, outer): raw copies, exchange-time shift timing, manifest block; tests; report (core 93577f2) |
| 2026-12-02 11:11 | core | `737f10a` | feat(order 30 Nov B2-B5 + Part D, core): costs in USDT, no Level-1/Level-3 double charge, intercept, size range, cross per horizon; Level 3 … |
| 2026-12-02 11:11 | outer | `04698f7` | feat(order 30 Nov B2-B5 + Part D, outer): profile level-3 refusal, impact summary labels, tests, report and gates (core 737f10a) |
| 2026-12-02 11:54 | core | `bc10d97` | feat(step 1b, core): every Level 3 output names the cross-venue values and says they are not causal |
| 2026-12-02 11:54 | outer | `96f0cae` | feat(step 1a-c, outer): --impact needs --case and records the settings sha256; Level 3 outputs name the cross values; A7 reverse round trips… |
| 2026-12-02 11:55 | outer | `5f1dd0d` | feat(Part C, outer): the impact fit code moved into new_backtest (impact_fit, impact_prep) with its tests |
| 2026-12-02 11:55 | outer | `aaf93ca` | refactor(Part C, outer): out/integration/cost scripts become thin callers of new_backtest.impact_fit; originals and the 2 Dec cross-zero att… |
| 2026-12-02 11:55 | outer | `d3c4639` | docs(Part C, outer): results, reproduction check, fits and gates (1 Dec state, fitted cross kept) |
| 2026-12-02 12:21 | core | `b979c93` | feat(R1/R2, core): no-unwind-venue alarm and the "exposure open, not flattened" statement at the kill (switch oms.residual.unwind_no_venue_a… |
| 2026-12-02 12:21 | outer | `a24bd2b` | feat(R1/R2, outer): switch table entry, end-of-run statement, tests, report and gates (core b979c93) |
| 2026-12-02 13:11 | core | `38173e9` | feat(Step 4, core): Option 2 sizing behind switches (OFF): P1 grid bound, P3 sizing record, hedge_cap, 2b edge at final size |
| 2026-12-02 13:11 | outer | `581de3a` | feat(Step 4, outer): switch table, loader refusal, sizing key in signals, hedge_cap note, tests, contract section, report (core 38173e9) |
| 2026-12-02 13:15 | core | `5890605` | fix(Level 3, core): the shift in ticks rounds an exact half toward zero, the same for buys and sells |
| 2026-12-02 13:15 | outer | `4a2a895` | test(Level 3 half-tick, outer): 0.5/1.5/2.5 ticks in both signs and 0.49/0.51; report and gates (core 5890605) |
| 2026-12-02 15:18 | core | `dade37b` | feat(Part 3, core): book-hole policy behind arb.hole_policy (OFF); gap record extended; depth quality on the live decision path |
| 2026-12-02 15:18 | outer | `071973b` | feat(Part 3, outer): hole_policy switch entries and loader refusal, replay on the shared wiring, tests, report and gates (core dade37b) |
| 2026-12-02 15:39 | core | `ba66764` | feat(OWN-1, core): decisions read the books net of our own withheld takes (switch own_take_decisions, OFF) |
| 2026-12-02 15:39 | outer | `91c7687` | feat(OWN-1, outer): own_take_decisions switch, replay wiring (net views, OMS net_book), refusals, tests, report; final G1 record (core ba667… |
| 2026-12-02 16:46 | outer | `a68aced` | docs(Step 4 study, outer): 2b off against on at the 20k rung, 29 Oct, run on the Tokyo VM, MECHANICS ONLY |
| 2026-12-02 19:39 | core | `27570ac` | fix(A2 refresh gap, core): withheld takes re-checked on every book event (switch own_take_refresh, OFF) |
| 2026-12-02 19:39 | outer | `3927202` | fix(A2 refresh gap, outer): own_take_refresh switch, replay wiring and cost record, refusals, tests, report; pre-push G3 record (core 27570a… |
| 2026-12-02 19:59 | core | `699b9e5` | feat(tiers + refill lot floor, core): Tier 1 / Tier 2 records and summary; the refill walk fills whole lots |
| 2026-12-02 19:59 | outer | `fcf2560` | feat(tiers + refill lot floor, outer): tier outputs and Level-3 state on P&L, tests, Tiers doc, report; CLAUDE.md standing local-commit rule… |
| 2026-12-02 20:24 | core | `9620db2` | feat(pair economics, core): the summary carries USDT totals with their notional (summary.pair_usdt) |
| 2026-12-02 20:24 | outer | `46fe9cf` | feat(pair economics, outer): USDT-total test, identity baselines re-pinned (only summary.pair_usdt differs), report (core 9620db2) |
| 2026-12-02 20:28 | core | `25baef3` | feat(OKX phase 2 step 0, core): more than two strategy venues refused at start until phase 2 is complete |
| 2026-12-02 20:28 | outer | `7ca61e4` | test(OKX phase 2 step 0, outer): three strategy venues refused at session start and in the testnet factory; report and gates (core 25baef3) |
| 2026-12-02 20:34 | core | `82025d5` | feat(OKX phase 2 step 1, core): the maker-side filters read the plan's named hedge venue, not the first other book |
| 2026-12-02 20:34 | outer | `fcad643` | test(OKX phase 2 step 1, outer): hedge venue named explicitly; tests, report and gates (core 82025d5) |
| 2026-12-02 20:50 | core | `c5f98f4` | feat(OKX phase 2 step 3, core): the circuit breaker takes a venue tuple, one connectivity monitor per venue; fewer than two refused |
| 2026-12-02 20:50 | core | `f70aeac` | fix(OKX phase 2 step 1, core): pass hedge_venue only when the plan names both venues (a strategy without the keyword is called as before) |
| 2026-12-02 20:50 | outer | `6736961` | test(OKX phase 2 step 3 + step 1 fix, outer): breaker over every venue; tests, report, gates; OKX demo drill on the VM (aggregates only) (co… |
| 2026-12-02 20:55 | core | `86a39c9` | feat(OKX phase 2 step 2, core): three or more venues: unwind only on the plan's own venues, residual cap by the hedge venue's lot, builder l… |
| 2026-12-02 20:55 | outer | `accbf6a` | test(OKX phase 2 step 2, outer): unwind venues, cap and dust bound with three venues; report and gates (core 86a39c9) |
| 2026-12-02 21:50 | core | `616b66d` | feat(OKX phase 2 step 7, core): book_gate_rule valid_pair (hide an invalid book while two are valid; withdraw quotes hedged on a hidden venu… |
| 2026-12-02 21:50 | outer | `21086a6` | feat(OKX phase 2 step 7, outer): book_gate_rule profile key (replay only, refused in paper), tests, report and gates (core 616b66d) |
| 2026-12-02 21:56 | outer | `af6dae6` | feat(OKX demo drill, outer): read leverage (never set) and time place/amend/cancel/query and the stream's first message; aggregates only, sm… |
| 2026-12-02 22:57 | outer | `37f2875` | docs(OKX demo drill rerun, outer): the REST timings include a new TLS connection per request (urlopen, checked in the code) |
| 2026-12-02 22:57 | outer | `3b21d1a` | docs(OKX demo drill rerun, outer): VM rerun at af6dae6/616b66d, S1-S4 PASS, leverage 3x cross read, latency aggregates (small sample), flat |
| 2026-12-02 23:03 | core | `2ca9c7a` | feat(OKX phase 2 step 4, core): dislocation and feed cross-venue monitors over every venue pair with three or more venues (dislocation.pairs… |
| 2026-12-02 23:03 | outer | `a00dd17` | test(OKX phase 2 step 4, outer): every-pair monitors; tests, report and gates (core 2ca9c7a) |
| 2026-12-02 23:17 | core | `509c096` | feat(OKX phase 2 step 5, core): execution.routing.hedge_venue_of: fixed routing per maker venue with three or more venues; unmapped opportun… |
| 2026-12-02 23:17 | outer | `8b62381` | test(OKX phase 2 step 5, outer): mapped routing; tests, report and gates (core 509c096) |
| 2026-12-02 23:22 | core | `da54f9b` | feat(OKX phase 2 step 6, core): OKX contract values to the private-stream router (refused at start without them), OKX margin mode and instru… |
| 2026-12-02 23:22 | outer | `17eb233` | test(OKX phase 2 step 6, outer): OKX start-up wiring; tests, report and gates (core da54f9b) |
| 2026-12-02 23:46 | outer | `54eeb6e` | fix(W12 item 1, outer): batch_backtest session requires --dataset (none or a profile entry; unknown refused); the schedule study passes it o… |
| 2026-12-02 23:46 | outer | `722d0bf` | test(W12 item 3, outer): characterise the unbanded MARKET unwind after the residual clock (plan path; the chain path stays banded) and the o… |
| 2026-12-02 23:53 | outer | `11355e2` | docs(W12 item 1, outer): full-day v1_9 dataset none vs mar2024: same fills and USDT totals, one maker fill split differently |
| 2026-12-03 00:13 | core | `7d5f8fc` | feat(W12 items 2, 5, 7, core): held cancels on the exchange basis, market-first ties in the shared feeder, markout_resolve exact, RPI upper … |
| 2026-12-03 00:13 | outer | `f6cbad3` | feat(W12 items 2, 4, 5, 6, 7, outer): recorded-path switches, fault injection via --case, markout options, recording quality report, keepali… |
| 2026-12-03 00:22 | core | `b66f3fe` | feat(W12 batch 2 A, B, core): measured Tokyo latency preset (tokyo_host_measured, no profile uses it; per-timeline source labels) and the ac… |
| 2026-12-03 00:22 | outer | `ca7fc9e` | feat(W12 batch 2, outer): keyed A2 parity alignment, S1 labels from a recording, the preset's labels through the profile loader, report dela… |
| 2026-12-03 00:24 | outer | `fcc8ef5` | docs(findings 3 Dec, outer): tick grid mismatch VERIFIED (v1_18 arb.venue_ticks 0.001 vs the 0.01 instruments; edge not recomputed at the se… |
| 2026-12-03 00:29 | outer | `a93386f` | test+docs(W12 findings, outer): the first chain unwind IS an unbanded MARKET IOC with v1_18's dust carry on (correcting my 3 Dec note; chara… |
| 2026-12-03 00:58 | outer | `6f0caf4` | feat(tick grid, outer): arb_ticks_from_dataset (OFF): the strategy rounds with the run's dated grid, not the profile's March-2024 venue_tick… |
| 2026-12-03 01:09 | core | `d922b88` | feat(equity curve, core): TradingSession.equity_sample and metrics for drawdown, daily P&L and ratios (daily only, min days), 1-min VaR, exp… |
| 2026-12-03 01:09 | outer | `8be1d4d` | feat(equity curve, outer): equity_curve switch (OFF): session_equity_curve.jsonl and session_equity_risk.json from the session command; test… |
| 2026-12-03 01:11 | core | `d3b4343` | fix(commit hygiene, core): take the C session's uncommitted poll_share / poll_min_free lines (A2) back out of d922b88; they stay in its work… |
| 2026-12-03 01:50 | outer | `0170ede` | test+docs(book sanity items 2-3, outer): VM cross-check status (off everywhere) and 2 Dec gap/reconnect/resync counts; forced disconnect dri… |
| 2026-12-03 01:50 | outer | `181c7f4` | test(book sanity item 3, outer): OkxMaintenanceResetOnFakes alone (restored after 4d92563, whose reversal took both classes of the shared hu… |
| 2026-12-03 01:50 | outer | `4d92563` | fix(commit hygiene, outer): take another session's uncommitted AggressorSideFlagTests back out of 0170ede; it stays in that session's workin… |
| 2026-12-03 02:07 | core | `534d68f` | feat(book health, core): daily one-page book-health summary per venue from the recorder's manifests (BOOK SANITY item 4, owner 3 Dec) |
| 2026-12-03 02:08 | outer | `74095fd` | test+docs(book health, outer): BookHealthSummary tests (2), results, 29 Oct sample page, gates (core 534d68f) |
| 2026-12-03 02:11 | outer | `c0acfab` | docs(book health picks, outer): gates on the committed heads (56 passed, identity 26/26, G0 PASS) |
| 2026-12-03 10:54 | core | `212940f` | feat(book sanity item 1, core): the OKX REST book cross-check (seqId counter, contract sizes by ctVal, 1 s floor for the 40 per 2 s per-IP l… |
| 2026-12-03 10:54 | outer | `3c71d13` | test(book sanity item 1, outer): OKX REST cross-check tests on fakes, the old refusal case moved to the 1 s floor, report and gates (core 21… |
| 2026-12-03 11:08 | core | `a012e94` | feat(owner items 2-3, core): banded aggressive unwind (oms.aggressive_unwind_band_bps) and exhausted plans flattened (oms.exhausted_flatten)… |
| 2026-12-03 11:08 | outer | `13d0ff4` | feat(owner items 2-3, outer): switch rows for oms.aggressive_unwind_band_bps and oms.exhausted_flatten, tests, gate record (core a012e94) |
| 2026-12-03 11:21 | outer | `fe08b31` | feat(v1_18 re-pin, outer): items 1, 2, 3, 7 on in v1_18 (owner: "Both: re-pin and VM"); paper takes the dated tick grid; new 3 h identity ba… |
| 2026-12-03 11:41 | outer | `aeb8458` | feat(walk-forward, outer): batch_backtest session-wf, the walk-forward on the session path (owner 3 Dec, item 4) |
| 2026-12-03 11:54 | core | `14fb93d` | feat(coordinator queue items 2-5, core): hedge cap depth-short flag, clip counters, residual rows on change, OKX cancelSource 31 wiring; all… |
| 2026-12-03 11:54 | outer | `a52df19` | feat(coordinator queue items 2-5 and 8, outer): switch rows, tests, the Option 2 draft tests moved into tests/ (core 14fb93d) |
| 2026-12-03 12:10 | core | `e75b999` | feat(coordinator queue item 6, core): OKX risk-tier reader (position-tiers in base units, USDT at the mark read at start-up) |
| 2026-12-03 12:10 | outer | `5766b3c` | test(coordinator queue item 6, outer): OKX risk-tier reader on fakes, gate record (core e75b999) |
| 2026-12-03 12:50 | outer | `1655f4e` | docs(v1_18 re-pin, outer): full 29 Oct day before/after (signals 81 -> 51, fills 35 -> 20, net pair USDT +0.163 -> +0.134; items 2-3 inert, … |
| 2026-12-03 13:04 | outer | `3ea7c8c` | chore(case re-pin, outer): v1_18_case_exit_triggers takes v1_18's four 3 Dec re-pin values (owner: "repin") |
| 2026-12-03 13:08 | outer | `bf987c4` | docs(29 Oct checks, outer): item 3 reconciliation (run_day applies --dataset mar2024), plus the item 1/2 findings handed to the design sessi… |
| 2026-12-03 13:22 | core | `3ae5e7d` | feat(coordinator queue item 7 = K3B phase 2 step 8, core): three or more strategy venues start only with the N-venue rules |
| 2026-12-03 13:22 | outer | `6bb11b1` | docs(item 6 VM notes, outer): the recd4 restart missed its gzip loop; the coordinator added it (pid 611509) |
| 2026-12-03 13:22 | outer | `f118511` | test(step 8, outer): three venues start only with the N-venue rules (test_okx_demo_k3), gate record (core 3ae5e7d) |
| 2026-12-03 13:45 | core | `057f6dd` | feat(P10 fixes 3, 5, 6, core): stops and alarm holds survive a restart; the lot-residual alarm holds and clears (persist_stops, lot_residual… |
| 2026-12-03 13:45 | core | `2e1462f` | feat(P10 fix 1, core): outbound alerts: alerts.jsonl and a Telegram sink (operations.alerts_outbound, OFF) |
| 2026-12-03 13:45 | core | `3dfe164` | feat(P10 fixes 2, 3, 4, 8, core): operator resets with who/why and refusals, breaker restore, session state in the live monitor, unwind_no_v… |
| 2026-12-03 13:45 | core | `4f9fb50` | feat(P8, core): the open-basis term in the plan-vs-equity check (operations.economics_open_basis, OFF) |
| 2026-12-03 13:45 | core | `e785fff` | feat(P10/P8, core): the profile's operations block in the core config (AppConfig.operations; persist_stops and lot_residual_alarm_blocks int… |
| 2026-12-03 13:45 | outer | `d960ea8` | feat(P10 + P8, outer): operations profile block and switch row, size_rung_metrics real event names (fix 7), tests for every fix, report and … |
| 2026-12-03 13:46 | outer | `6983a01` | fix(P10 outer commit d960ea8): restore the Phase 4 batch 1-2 lines it reverted in session_replay.py, test_session_replay.py and profiles.py |
| 2026-12-03 13:49 | outer | `309e849` | chore(P10 + P8 gates, outer): re-gate on the committed heads after the 6983a01 correction: v1_18 3h identity vs identity_baselines_3dec 26/2… |
| 2026-12-03 14:09 | outer | `2e014c6` | chore(stale-mid pick, outer): gate on the committed heads after the pick (core d380b0f, outer d3fca64): v1_18 3h identity vs identity_baseli… |
| 2026-12-03 14:13 | outer | `f23690f` | fix(stale-mid, outer): the all-samples drawdown survives the INSUFFICIENT_VALID_DATA case (equity_curve_exclude_unsafe, OFF) |
| 2026-12-03 17:47 | core | `8f8518c` | feat(decision 1, core): the breaker counts hedge failures per maker order (breaker.count_per_maker_order, OFF) |
| 2026-12-03 17:47 | core | `fc55e01` | feat(decision 2, core): OKX account rules from the account tier read (operations.okx_account_tiers, OFF) |
| 2026-12-03 17:47 | outer | `518ecf5` | feat(decisions 1-2, outer): breaker.count_per_maker_order wired from the profile and kept out of the manifest when off; switch rows; tests; … |
| 2026-12-03 22:55 | core | `7ce0185` | feat(close-out Part 2 item 1, core): the fee normaliser behind a switch (operations.fee_normaliser, OFF) |
| 2026-12-03 22:55 | core | `a24fab0` | feat(close-out Part 2 item 2, core): plan-vs-equity tolerance 1e-6 + one tick x sum /q/ (operations.economics_plan_tolerance, OFF) |
| 2026-12-03 22:55 | core | `dd2c6b3` | feat(close-out Part 2 item 3, core): venue maximum sizes from a contract-master dump (operations.venue_max_size_from, OFF) |
| 2026-12-03 22:55 | outer | `41f2783` | feat(close-out Part 2 item 3, outer): venue max size test, the operations switch note for items 1-3, the Part 2 gate record (core 7ce0185..d… |
| 2026-12-03 22:55 | outer | `8ac514a` | test(close-out Part 2 item 1, outer): the fee normaliser snapshot tests run with the switch on; a test pins the switch-off rule |
| 2026-12-03 22:55 | outer | `8e72a76` | test(close-out Part 2 item 2, outer): plan_tolerance_ticks |
| 2026-12-03 23:22 | outer | `3748cfc` | feat(close-out stage C, outer): batch_backtest session --recording-instrument FROM:TO and --recording-venues A,B (both absent by default) |
| 2026-12-03 23:23 | outer | `adb3227` | fix(close-out stage C, outer): take another session's uncommitted ThreeVenueReplay test class back out of 3748cfc |
| 2026-12-04 00:32 | outer | `9bd591d` | fix(parity, outer): batch_backtest parity passes --dataset to its replay (PARITY_DATASET mar2024, the dataset of its paper config); W12 item… |
| 2026-12-04 03:38 | outer | `c68e4c3` | fix(parity diagnosis 4 Dec, outer): switch session_monotonic_clock (OFF): the replay session's clock is the core SimulationClock advanced to… |
| 2026-12-04 05:12 | outer | `51a04c1` | results(parity diagnosis 4 Dec, outer): stage E paper vs its own replay. Cause named at step 3b: the replay's clock steps back at cross-venu… |
| 2026-12-04 05:14 | outer | `5ddf004` | results(parity diagnosis 4 Dec, outer): PARITY_DIAGNOSIS.md: what the switch does not cover (the feeder's OMS and view timers still run on r… |
| 2026-12-04 10:12 | outer | `59c6056` | results(sprint 2a realism switches on 3 Dec, outer): four whole-recording replays of rec3v (BINANCE+BYBIT, v1_19, 1 SOL; every signal and fi… |
| 2026-12-04 12:59 | outer | `7dbbf5f` | fix(parity close-out 4 Dec, outer): a paper session now applies the profile's rpi_flag_any_case to its feeder and says so (setup summary fee… |
| 2026-12-04 13:18 | outer | `69bcda6` | results(parity close-out 4 Dec, outer): PARITY_DIAGNOSIS.md close-out. Steps 5-8 run against the clock-ON replay; every leftover traced to p… |
| 2026-12-04 13:23 | outer | `5f659b5` | fix(parity close-out 4 Dec, outer): correct what the RPI fix does. The RPI mark changes a fill only with the maker block's exclude_rpi_trade… |
| 2026-12-04 13:33 | core | `c1f7741` | feat(parity close-out option (c), core): paper_timestamps.jsonl gets a TRADE row per print paper handles (event id, venue, exchange/receive/… |
| 2026-12-04 13:33 | outer | `3fad092` | test+gates(parity close-out option (c), outer): PaperRecordsTradeProcessingTimes (a TRADE row per print with its processed time; bounded flu… |
| 2026-12-04 13:38 | outer | `1c78aac` | gates(parity close-out option (c), outer): rerun on committed heads only (outer 3fad092 + core c1f7741, git archive): v1_18 3h identity 26/2… |
| 2026-12-04 14:32 | core | `250da9c` | feat(parity close-out option (b), core): load_recorded_event_timing takes record_types (default ("EVENT",), unchanged); ("EVENT", "TRADE") a… |
| 2026-12-04 14:32 | outer | `994abc9` | feat(parity close-out option (b), outer): switch session_paper_processing_clock (OFF in every profile): the replay of a PAPER recording take… |
| 2026-12-04 14:52 | outer | `f4f7d33` | results(parity close-out option (b), outer): the replay on paper's processing times, measured on Tokyo (frozen 994abc9/250da9c). Fresh hour:… |
| 2026-12-04 15:14 | outer | `0749c52` | data(realism 2a funding, outer): settled SOLUSDT funding for 3 Dec, downloaded on the Singapore VM (owner 4 Dec: "yes, download the 3 Dec fu… |
| 2026-12-04 15:19 | outer | `eca583d` | run(realism 2a funding rerun, outer): run_realism.sh takes an optional FUNDING_DIR (the 3 Dec settled funding files, 0749c52) passed as --fu… |
| 2026-12-04 15:32 | core | `50d6035` | feat(paper idle ticker, core): paper_timestamps.jsonl gets a TICK row each time the idle ticker runs the session's timers on the wall clock … |
| 2026-12-04 15:32 | outer | `3cbf750` | feat(paper idle ticker, outer): with session_paper_processing_clock (OFF) the replay of a paper recording runs each recorded TICK as session… |
| 2026-12-04 19:57 | core | `0617b77` | feat(recorder close worker, core): switch recorder_close_worker (LiveFeedSettings, OFF; inline close byte-identical when off). On the feed p… |
| 2026-12-04 19:57 | outer | `999f2b3` | test+results(recorder close worker, outer): the measurements, harness and test for core 0617b77 (switch recorder_close_worker, OFF). |
| 2026-12-04 20:41 | core | `80c4b55` | feat(paper event retention, core): switch LivePaperSession(events_from_recording=False). On: the session keeps only each delivered event's r… |
| 2026-12-04 20:41 | outer | `b0725a3` | test+results(paper event retention, outer): test_recorded_replay_order checks the switch events_from_recording against the in-memory path on… |
| 2026-12-04 21:27 | core | `0af3916` | feat(recorder I/O thread, core): switch recorder_io_thread (OFF; owner 4 Dec "fix the event retention first, then the I/O thread"; replaces … |
| 2026-12-04 21:27 | outer | `6e84e64` | test+results(recorder I/O thread, outer): tests for core 0af3916 switch recorder_io_thread: test_live_feed_a9.RecorderIoThread (a: files, ha… |
| 2026-12-04 21:43 | core | `0971579` | feat(v1_21 recorder switches, core): profile keys feed_health.recorder_close_worker and feed_health.recorder_io_thread (owner 4 Dec: close w… |
| 2026-12-04 21:52 | core | `bef5200` | feat(v1_21 retention key, core): operations.paper_events_from_recording (owner 4 Dec item 7, profile number "v1_21"): the core config schema… |
| 2026-12-04 21:53 | outer | `d28aa81` | profile+tests+results(v1_21, outer): perp_perp_maker_taker_v1_21 (owner 4 Dec item 7, the owner typed "v1_21") = v1_20 + oms.unwind_maker_ve… |
| 2026-12-04 22:28 | outer | `ba0d466` | results(acceptance g, VM paper test with the recorder I/O thread, outer): owner 4 Dec "yes, run the VM test after the I/O thread". Singapore… |
| 2026-12-04 22:29 | outer | `5fd20cc` | results(acceptance g, wording, outer): the fsync figures are summed over the I/O thread and the close worker and were taken on a disk shared… |
| 2026-12-05 04:48 | core | `5bb183f` | fix(end-of-session GC pauses, core): owner 5 Dec "freeze garbage collection during the rebuild, unfreeze after. Nothing else." In LivePaperS… |
| 2026-12-05 04:49 | outer | `1b9480c` | test+results(end-of-session GC pauses, outer): owner 5 Dec "freeze garbage collection during the rebuild, unfreeze after. Nothing else." (co… |

</details>


### 4.3 `c-calibration`, 1 Dec – now

- **1–2 Dec:**
  - Part C impact fit C1–C4 and the fit-code move into `new_backtest`;
  - rolled back to the 1 Dec state on the owner's word; Part C2.
- **2–3 Dec:**
  - OKX mark, index and funding streams and funding history (5-minute live check, download);
  - OKX derivatives on the VM recorder;
  - G3 re-pin; the owner lease wired; the recorder-bytes test fixed.
- **3 Dec:**
  - Part 5 proof table (requirements traceability);
  - client proof step 3: three-venue replay, the N-venue shadow fix, the TEST lifecycle;
  - the full stressed fault preset on the session path;
  - diagnosis of the testnet session that never started (handed to `fix-restart-execution-fo`).
- **3–4 Dec:** the EMS and routing order, all 14 steps, with testnet keys on the owner's yes.
  - Step 10: OKX as third maker (mechanics only), fee cases side by side, capital-plan tiers (Bybit VIP supreme, Binance VIP 9, OKX VIP 9).
  - Steps 10–11 fixed; 445/445 decisions reproducible (`f67c775`).
- **4 Dec:**
  - REMAINING ORDER Part 1.1: `unwind_maker_venue_first` (core `a5fa925`);
  - item 1: entry plans only, closing plans keep their order (core `544df9a`, outer `84a0167`).
- **5 Dec (in progress):** SOR and desk order.
  - Plan sent.
  - Paused on new classes (ParentOrder, Purpose, child manager, MakerHedgeExecutor, TWAP/VWAP) until the owner approves them under the reuse-note rule.
  - The part 9 runs go on v1_22.

<details><summary>Commits made by c-calibration: 85 (outer 56, core 29)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-12-02 20:11 | outer | `a7b4b01` | docs(Part C2, outer): results, before/after reproduction, run wrappers, diagnostic (code c71e3f2) |
| 2026-12-02 20:11 | outer | `c71e3f2` | feat(Part C2, outer): impact fit stratification, model comparison and depth-band sensitivity (29 Nov brief, Instructions 3, 8, 2) |
| 2026-12-03 00:13 | core | `f8ae54d` | feat(OKX derivatives, core): OKX mark / index / funding stream (off by default) and settled funding history |
| 2026-12-03 00:13 | outer | `d573e60` | test+docs(OKX derivatives, outer): mocked tests, report and gate records (core f8ae54d) |
| 2026-12-03 00:27 | core | `ba2ba1a` | fix(OKX funding history, core): User-Agent on the public GET, my.okx.com allowed (3 Dec live check) |
| 2026-12-03 00:27 | outer | `4070f10` | test+docs(OKX derivatives, outer): live-check results, User-Agent and my.okx.com tests (core ba2ba1a) |
| 2026-12-03 00:55 | outer | `9ec1c51` | data(OKX funding history, outer): SOL-USDT-SWAP settled funding, 274 settlements 2026-09-02..2026-12-02 (owner's yes, 3 Dec) |
| 2026-12-03 02:09 | core | `5d689b6` | feat(15 Oct gaps A2 EMS02, core): polling in the lowest scoped-limiter tier (switch oms.rate_limits.poll_limited, OFF) |
| 2026-12-03 02:09 | outer | `8f40273` | test(15 Oct gaps A2 EMS02, outer): POLLING tier tests (core 5d689b6) |
| 2026-12-03 02:10 | core | `3486d0b` | feat(15 Oct gaps A3 REF05, core): cited Binance budgets, authentication and recovery-API fields per venue |
| 2026-12-03 02:10 | core | `81f489a` | feat(15 Oct gaps B1 REF03, core): when each instrument revision was learned (switch instrument_revisions.use_learned_time, OFF) |
| 2026-12-03 02:10 | core | `e104a5a` | feat(15 Oct gaps B2 REF02, core): mark and index price definitions per venue as reference data, with the source |
| 2026-12-03 02:10 | core | `fb35066` | feat(15 Oct gaps B3 OMS04, core): replace queue priority per venue; OKX cancelSource 31 = post-only reject (switch OFF) |
| 2026-12-03 02:10 | outer | `0ef4a6f` | test(15 Oct gaps B2 REF02, outer): perpetuals record mark and index definitions with a source (core e104a5a) |
| 2026-12-03 02:10 | outer | `118f9a2` | test(15 Oct gaps A3 REF05, outer): authentication, recovery API and cited Binance budgets (core 3486d0b) |
| 2026-12-03 02:10 | outer | `832dfe8` | test(15 Oct gaps B1 REF03, outer): learned-time tests, incl. revisions learned out of order (core 81f489a) |
| 2026-12-03 02:10 | outer | `ed331c6` | test(15 Oct gaps B3 OMS04, outer): OKX cancelSource 31 off and on; queue-priority field per venue (core fb35066) |
| 2026-12-03 02:11 | core | `2442c2a` | feat(15 Oct gaps B6 GAP02, core): decomposed markouts also on the fill-price denominator (switch, OFF) |
| 2026-12-03 02:11 | core | `becd56a` | feat(15 Oct gaps B5 DAT03, core): connection epoch and reference-data version on the event envelope (additive, 1.3.0) |
| 2026-12-03 02:11 | outer | `529c321` | test(15 Oct gaps B5 DAT03, outer): envelope fields, schema, and a recorded part read back by the replay reader (core becd56a) |
| 2026-12-03 02:11 | outer | `670bd5c` | feat(15 Oct gaps B6 GAP02, outer): markout_fill_price_denominator switch in the replay and the profile registry (core 2442c2a) |
| 2026-12-03 02:11 | outer | `d13efe0` | test(15 Oct gaps B4 DAT04, outer): raw trade flag to aggressor side, one test per venue, quoting the docs |
| 2026-12-03 02:12 | core | `7714a6e` | feat(15 Oct gaps B7 DAT07, core): cross-venue eligibility on corrected exchange time (arb.cross_venue_skew_clock, OFF) |
| 2026-12-03 02:12 | core | `bf5e91d` | feat(15 Oct gaps C1 SDK03, core): version and health commands |
| 2026-12-03 02:12 | core | `e42c280` | docs(15 Oct gaps C5, core): requirements traceability against the 15 Oct IDs |
| 2026-12-03 02:12 | outer | `2298d59` | feat(15 Oct gaps C4, outer): requirement scope labels in every session manifest; a delayed transfer that fails |
| 2026-12-03 02:12 | outer | `40afddf` | feat(15 Oct gaps C1 SDK03, outer): licences in the SBOM from installed metadata; version / health tests (core bf5e91d) |
| 2026-12-03 02:12 | outer | `418a263` | test(15 Oct gaps B7 DAT07, outer): exchange-time skew off/on, fallback, view-books decision path (core 7714a6e) |
| 2026-12-03 02:12 | outer | `61627ca` | docs(15 Oct gaps C5, outer): requirements traceability against the 15 Oct IDs (identical to core e42c280) |
| 2026-12-03 02:13 | outer | `49fbc5a` | docs(15 Oct gaps, outer): results, A1 report (SDK05: wire or retire, owner to choose), gate records per batch |
| 2026-12-03 10:48 | outer | `ac46669` | chore(identity re-pin, outer): v1_18 3h baseline takes the two 15 Oct gap labels (owner: "Yes, re-pin it") |
| 2026-12-03 11:08 | core | `aae29e1` | fix(15 Oct gaps B5 follow-up, core): write the envelope fields only when stamped (recorder bytes unchanged otherwise) |
| 2026-12-03 11:08 | core | `f0d1787` | fix(15 Oct gaps B7 follow-up, core): a config without cross_venue_skew_clock reads as "receive" |
| 2026-12-03 11:08 | outer | `3a3fcfd` | fix(15 Oct gaps B7 follow-up, outer): register arb.cross_venue_skew_clock in profiles.SWITCHES (core f0d1787) |
| 2026-12-03 11:09 | core | `8cc2595` | feat(15 Oct gaps A1 SDK05, core): the owner lease wired into the live session (--owner-lease, OFF by default) |
| 2026-12-03 11:09 | outer | `5233e13` | test(15 Oct gaps A1 SDK05, outer): owner lease: second owner refused, lost lease trips the kill switch once, release (core 8cc2595) |
| 2026-12-03 11:10 | outer | `4da2d07` | docs(15 Oct gaps, outer): results: A1 lease, B5 and B7 follow-ups, full-suite comparison |
| 2026-12-03 11:46 | outer | `7197375` | chore(identity re-pin, outer): G3 baseline takes the two 15 Oct gap labels (owner: "yes go ahead with all my decisions") |
| 2026-12-03 22:50 | core | `c441953` | docs(15 Oct acceptance PART 5, core): traceability gets evidence file / stage / proof columns, one row per ID; 6 BLOCKED with reasons, the r… |
| 2026-12-03 22:50 | outer | `de61d3d` | docs(15 Oct acceptance PART 5, outer): proof columns in the traceability table, proof_map.json + build_table.py, ACCEPTANCE_RESULTS.md (prep… |
| 2026-12-03 23:05 | core | `3884247` | docs(15 Oct acceptance PART 5, core): proof filled from acceptance_15oct evidence: 20 PROVEN (row tests), 8 NOT PROVEN, 6 BLOCKED (copy iden… |
| 2026-12-03 23:05 | outer | `3463b2c` | docs(15 Oct acceptance PART 5, outer): row tests run as evidence (part5_tests, 18 groups pass on 41f2783/dd2c6b3, cli version/health); proof… |
| 2026-12-03 23:46 | core | `5002516` | feat(client proof step 3, core): three-venue replay (Binance, Bybit, OKX) + N-venue shadow fix + testnet_three_venues switch (OFF) |
| 2026-12-03 23:46 | outer | `3dff886` | feat(client proof step 3, outer): three-venue replay (Binance, Bybit, OKX): OKX in make_venues, ticks and lots from the filed rules row, OKX… |
| 2026-12-03 23:48 | outer | `117ed56` | docs(client proof step 3, outer): full-suite result in THREE_VENUE_REPLAY_RESULTS (99 failures: 92 platform_kit native build missing, 4 load… |
| 2026-12-04 00:13 | core | `b38b8ef` | feat(coordinator 4 Dec, core): (A) three-venue dynamic_role/split start rule (map = per-decision fallback, ROUTE_NOT_MAPPED waived for TEST … |
| 2026-12-04 00:14 | outer | `603de55` | feat(coordinator 4 Dec, outer): STRESSED on the session path (--hedge-faults stressed merges the perp stressed preset over the profile's blo… |
| 2026-12-04 00:27 | core | `e09a612` | fix(coordinator 4 Dec STRESSED, core): disconnect_windows(upto_s) lists every window up to the run's last event (was only the windows an ord… |
| 2026-12-04 00:27 | outer | `45420ab` | fix(coordinator 4 Dec STRESSED, outer): the manifest lists the disconnect windows up to the run's last event; RESULTS: smoke runs (refusal w… |
| 2026-12-04 01:24 | core | `e399bc2` | feat(EMS and routing order 4 Dec, core): arb.respect_route_map (OFF by default): with the route map set, a maker venue is evaluated only aga… |
| 2026-12-04 01:24 | outer | `47c541b` | feat(EMS and routing order 4 Dec, outer): arb.respect_route_map glue (the map from execution.routing.hedge_venue_of, pairs_skipped_off_map i… |
| 2026-12-04 01:29 | outer | `a352b42` | feat(EMS 4 Dec step 13, outer): load_test reads wire.jsonl.gz and takes --max-parts (memory bound on a shared host); run_ems.sh fixes (thres… |
| 2026-12-04 01:41 | outer | `2bb1392` | feat(EMS 4 Dec step 12, outer): testnet_amend_drill --steps V3: the three-venue testnet drill (Bybit testnet, Binance futures testnet, OKX d… |
| 2026-12-04 01:46 | core | `b3f40df` | fix(EMS 4 Dec step 12, core): an OKX instrument's symbol in the raw config is OKX's own instId (BASE-QUOTE-SWAP), not the pair name; the tes… |
| 2026-12-04 01:46 | outer | `fad7f56` | test+gates(EMS 4 Dec step 12, outer): the OKX symbol is its instId, two venues unchanged (failed before core b3f40df); v1_18 3h identity 26/… |
| 2026-12-04 03:59 | outer | `e587126` | drill+results(EMS 4 Dec step 12, outer): three-venue testnet drill (owner yes for keys 4 Dec): one session from the testnet factory with tes… |
| 2026-12-04 12:50 | core | `e4a0b06` | docs(EMS 4 Dec step 14, core): EMS01 BLOCKED -> NOT PROVEN in the traceability table (copy identical to the outer one). |
| 2026-12-04 12:50 | outer | `77b9be6` | results+docs(EMS 4 Dec steps 7-11, 13, 14): v1_20 two-venue day (76 opps, 44 fills, +0.155 USDT EXPLORATORY; v1_19 side still running), thre… |
| 2026-12-04 13:05 | core | `0be280c` | fix(EMS 4 Dec step 13, core): the residual-age timer is offered only where the breach can act (plan not CLOSED, chain with a residual left) |
| 2026-12-04 13:05 | outer | `8aba918` | test+gates(EMS 4 Dec step 13, outer): the residual-age timer converges for a closed plan's open chain and for an open chain with no residual… |
| 2026-12-04 13:11 | outer | `7c8af8f` | results(EMS 4 Dec step 13, outer): the stressed crash's cause and fix (core 0be280c) written into the step 13 row; probe and fixed rerun run… |
| 2026-12-04 13:36 | core | `10a51b7` | feat(EMS 4 Dec steps 10-11, core): a dynamic route decision is reproducible from its record; a split venue may carry a notional limit |
| 2026-12-04 13:36 | outer | `3870e0b` | test+gates(EMS 4 Dec steps 10-11, outer): every reachable dynamic decision kind reproduced from its record (and a tampered input changes it)… |
| 2026-12-04 13:40 | outer | `5b53962` | results(EMS 4 Dec steps 10-11, outer): causes, the build (core 10a51b7) and the test proof in rows 10-11; the recording runs are running on … |
| 2026-12-04 14:23 | outer | `3f7eb3d` | fix+results(EMS 4 Dec step 13 burst, outer): the load test fed SOLUSDT frames to a BTCUSDT config and never fed Binance's REST snapshot, so … |
| 2026-12-04 14:24 | outer | `2afc935` | results(EMS 4 Dec step 7, outer): v1_19 beside v1_20 on recd4 (W7's 2b BEFORE finished): 74 vs 76 opportunities, 44 vs 44 fills, sizing reco… |
| 2026-12-04 14:44 | outer | `8981d00` | results(EMS 4 Dec step 11, outer): a real split on the rec3v books with the BINANCE 40 USDT TEST limit: 1.0 SOL hedge -> BINANCE 0.58 + OKX … |
| 2026-12-04 14:51 | outer | `ca38098` | results(EMS 4 Dec step 10, outer): the step 10 run restarted with OKX as a third maker venue (owner 4 Dec), fallback map OKX->BINANCE; the t… |
| 2026-12-04 14:57 | outer | `94f39ec` | results(EMS 4 Dec, fee cases, outer): step 9's 61 shadow records re-scored by fee table: as run Bybit->Binance 59/61, OKX never; all entry t… |
| 2026-12-04 15:12 | outer | `97fab78` | results(EMS 4 Dec, fee cases, outer): capital-plan tiers (Bybit Supreme VIP 0.0/3.0, Binance VIP 9 0.0/1.7, OKX VIP 9 -0.5/1.5): OKX rests /… |
| 2026-12-04 15:17 | core | `e3e6a1b` | feat(EMS 4 Dec fee cases, core): fee tiers bybit_perp_supreme_vip (0.0/3.0, Bybit Help Center 2026-11-20) and okx_perp_vip9 (-0.5/1.5, third… |
| 2026-12-04 15:17 | outer | `0ecafe1` | test+results(EMS 4 Dec fee cases, outer): capital-plan tier presets tested (failed before core); the as-booked reading (unread OKX rebate = … |
| 2026-12-04 15:23 | outer | `e6217bf` | results(EMS 4 Dec step 13, outer): the stressed rerun after the timer fix crashed again on a second cause (a RETRYING chain on a CLOSED plan… |
| 2026-12-04 15:31 | core | `89b5460` | fix(EMS 4 Dec step 13 second crash, core): a sibling retry is dropped into the plan's unwind when the plan settles on an escalation |
| 2026-12-04 15:31 | outer | `5847814` | test+gates+results(EMS 4 Dec step 13 second crash, outer): a sibling retry when the plan settles on an escalation (reproduced 'EMS timers di… |
| 2026-12-04 19:12 | outer | `0bbfecd` | results(EMS 4 Dec step 13, outer): the stressed rerun with both core fixes (0be280c, 89b5460) ran the full recd4 day to rc 0, no crash; the … |
| 2026-12-04 20:35 | outer | `2d53210` | results(EMS 4 Dec step 10, outer): OKX as third maker, as-run fees, full rec3v day: 134 dynamic decisions, all 134 reproduced from their rec… |
| 2026-12-04 20:43 | core | `a5fa925` | feat(REMAINING ORDER 4 Dec Part 1.1, core): residual_policy.unwind_maker_venue_first (OFF; profile key oms.unwind_maker_venue_first, passed … |
| 2026-12-04 20:43 | outer | `10ceaeb` | drill(REMAINING ORDER 4 Dec Part 1.4 prep, outer): testnet_amend_drill.py --unwind-maker-first turns residual_policy.unwind_maker_venue_firs… |
| 2026-12-04 20:43 | outer | `1bc0675` | results(REMAINING ORDER 4 Dec Part 1.3, outer): how a late-hedge fill is recorded today (v1_18..v1_20, close_reservation on, switch off): an… |
| 2026-12-04 20:43 | outer | `8c6906d` | test+gates(REMAINING ORDER 4 Dec Part 1.1/1.2, outer): tests for residual_policy.unwind_maker_venue_first (core a5fa925), written first (eac… |
| 2026-12-04 21:02 | outer | `6f93ff8` | drill results(REMAINING ORDER 4 Dec Part 1.4, outer): testnet proof 5b cases 7 and 8 with residual_policy.unwind_maker_venue_first ON (owner… |
| 2026-12-04 21:36 | core | `544df9a` | fix(REMAINING ORDER 4 Dec Part 1.1 follow-up, core): residual_policy.unwind_maker_venue_first applies to ENTRY plans only (owner 4 Dec 21:30… |
| 2026-12-04 21:36 | outer | `84a0167` | test+gates+results(REMAINING ORDER 4 Dec Part 1.1 follow-up, outer): closing plans keep the configured unwind order under unwind_maker_venue… |
| 2026-12-04 21:56 | outer | `f67c775` | results(EMS 4 Dec step 10, outer): capital-plan fee run (Bybit VIP supreme, Binance VIP 9, OKX VIP 9; unverified, OKX rebate booked 0) with … |

</details>


### 4.4 `option2-tier1-holes`, 29 Nov – now

- **29 Nov – 2 Dec:**
  - read-only order on Option 2 sizing, Tier 1 consistency and book holes;
  - R1/R2 approved; the 29 Oct mechanics-only study;
  - OWN-1 approved (build later); the 2b study moved to the VM; G1 run, G3 skipped until a push.
- **2 Dec:** read-only check of the OKX build plan (safety exits cover every venue).
- **3 Dec:**
  - dated correction note in the v1_9 acceptance report;
  - Phase 4 P8 and P10 reports; P3 answers; P10 alarm channel (Telegram);
  - client proof step 6 (calibration report); sprint item 5 (A2 trace rerun on the VM).
- **4 Dec:**
  - recorder stall measured on `rec3v` and split; question file for the owner's architect;
  - recorder process-split design;
  - one-hour close-worker run on Tokyo (`765d48b`);
  - plan-store commit time (`bb58749`);
  - item 4 OFF/ON on Tokyo (`5826d52`).
- **5 Dec:** the owner's three decisions recorded (`a3d2b5f`):
  - plan store left as it is, measured in the next testnet drill;
  - GC freeze around the rebuild;
  - acceptance (b) restated, and it PASSES.

<details><summary>Commits made by option2-tier1-holes: 20 (outer 20, core 0)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-12-02 23:51 | outer | `54f138b` | docs(Option 2 / Tier 1 / book holes, outer): read-only reports, OWN-1 proposal, clip_binding readers list, scripts and test drafts (19 pass … |
| 2026-12-02 23:51 | outer | `8615174` | docs(OKX phase 2 plan check, outer): two-venue places with file:line at core 27570ac / outer 3927202, build order, silent risks, the owner's… |
| 2026-12-03 11:11 | outer | `9b8622a` | docs(v1_9 acceptance report, outer): dated correction note on the 'not exercised' sizing paths (clip_binding false zeros) |
| 2026-12-03 13:24 | outer | `59958d3` | docs(Phase 4 P8 + P10, outer): plan-vs-equity tolerance report and alert channel / alarm disposition report (report only) |
| 2026-12-04 01:20 | outer | `49885c0` | docs(client proof step 6, outer): calibration report from recorded data against v1_19 |
| 2026-12-04 01:37 | outer | `22ea691` | docs(client proof step 6, outer): calibration report notes the recorder's known rotation stall (256 MB parts, 2 Dec); rec3v's 8 MB parts sti… |
| 2026-12-04 02:05 | outer | `7adf626` | results(client proof, Singapore second host (a), outer): the 15 Oct requirement row tests (part 5, 18 groups) on the Singapore VM's frozen h… |
| 2026-12-04 02:05 | outer | `c494b1d` | results(client proof, Singapore second host (b), outer): data sanity on rec3v_sg (parts 1-543, 18:01-20:04 UTC) with proof 2a/2b: 0 sequence… |
| 2026-12-04 02:05 | outer | `fe3f8f5` | results(client proof, evidence sprint item 5, outer): A2 trace. First difference +54 s = host processing (26 Nov, PROVEN); the 16 paper-only… |
| 2026-12-04 14:43 | outer | `ad39228` | results(recorder stall step 1, outer): how much of the feed tail is our recorder (rec3v, read-only) |
| 2026-12-04 16:53 | outer | `7b56ed5` | docs(recorder stall, outer): question for an outside architect on the recorder's rotation stall and trade-burst backlog (setup, the rec3v me… |
| 2026-12-04 17:27 | outer | `919921e` | results(recorder stall cause test, outer): the latency-percentile sort in the health block is the main cause of the rotation stall, PROVEN o… |
| 2026-12-04 19:51 | outer | `8aa87ba` | docs(recorder process split, outer): design A approved by the owner 4 Dec ("Approve, my picks"): a recorder writer process on the same host … |
| 2026-12-04 19:54 | outer | `ad97d22` | docs(recorder process split, outer): owner yes for acceptance (g), 4 Dec: "yes, run the VM paper test after build" (30-min v1_21 paper sessi… |
| 2026-12-04 20:17 | outer | `bf3f0c6` | docs(recorder process split, outer): owner 4 Dec changed the plan after the build session's rethink: "fix the event retention first, then th… |
| 2026-12-04 20:18 | outer | `0219546` | docs(recorder process split, outer): owner yes for the VM test with the I/O thread, 4 Dec: "yes, run the VM test after the I/O thread". Desi… |
| 2026-12-04 21:37 | outer | `765d48b` | results(recorder close worker on the Tokyo VM, outer): one hour, three venues (Binance, Bybit, OKX; books, trades, mark/index/funding), reco… |
| 2026-12-04 21:37 | outer | `bb58749` | results(plan store commit time, outer): owner item 5 (4 Dec): ParentPlanStore commits one SQLite transaction per plan event (WAL, synchronou… |
| 2026-12-05 04:29 | outer | `5826d52` | results(item 4, VM close worker + retention + I/O thread OFF then ON, outer): owner 4 Dec item 4 "VM: close worker + retention + thread, swi… |
| 2026-12-05 04:36 | outer | `a3d2b5f` | docs(owner decisions 5 Dec, outer): records the owner's three decisions of 5 Dec. (1) Plan store: "leave it as it is. Measure the fill-to-he… |

</details>


### 4.5 `design-w7-w10`, 17 Nov – now

- **17–22 Nov:** design brief for W7 and W5/W10 (read-only).
- **3 Dec:** Phase 4 build on what exists, P1–P10. These are observe-only records behind switches, OFF in v1_18:
  - quote record, markout views, opportunity report, pair ledger, cost chain, funding counterfactual.
- **3 Dec, also:**
  - 15 Oct items 3–6, including the fee normaliser (core `f659628`, outer `1bd60cf`);
  - built v1_19 as the CANDIDATE: Phase 4 switches, `oms.persistent_http`, Binance-only cancel-on-disconnect, `breaker.count_per_maker_order`;
  - CLAUDE.md updated.
- **3–4 Dec:**
  - client proof step 5a: router (i) hand-worked, (ii) shadow vs fixed, (iii) three-venue split and dynamic_role on a TEST profile;
  - sprint 2b before/after on `recd4`;
  - Tokyo runs; results committed with their row files;
  - four finished Tokyo run folders deleted on the owner's yes;
  - client proof results saved to memory.

<details><summary>Commits made by design-w7-w10: 34 (outer 22, core 12)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-12-03 13:00 | core | `c57d616` | feat(Phase 4 P1, core): quote_record, one row per maker quote (end state, time resting, censoring, mid path after the end); pure, observe-on… |
| 2026-12-03 13:00 | outer | `9bb6340` | feat(Phase 4 P1, outer): quote record in the session replay (switch quote_record, OFF in v1_18); tests, results, gate records (core c57d616) |
| 2026-12-03 13:09 | core | `1b7536e` | feat(Phase 4 P2, core): markout views: horizons supported per venue, hedge-completion markout, all-quotes view (pure, observe-only) |
| 2026-12-03 13:09 | outer | `5aecc93` | feat(Phase 4 P2, outer): markout views in the session replay (switch markout_views, OFF in v1_18, needs quote_record); tests, results, gate … |
| 2026-12-03 13:32 | core | `c94426d` | feat(Phase 4 batch 1, core): P5 opportunity report per parent, P6 funding horizon by settlements, P7 funding counterfactual (all OFF) |
| 2026-12-03 13:32 | outer | `27a956c` | feat(Phase 4 batch 1, outer): P5 opportunity report, P6 funding horizon, P7 funding counterfactual in the session replay (switches OFF); tes… |
| 2026-12-03 13:41 | core | `9ebe243` | feat(Phase 4 batch 2, core): P3 cost chain in shortfall_split, P4 pair ledger, P9 curve label and cost dictionary (all OFF) |
| 2026-12-03 13:41 | outer | `3d2b088` | feat(Phase 4 batch 2, outer): P3 cost chain, P4 pair ledger, P9 labels and cost dictionary in the session command (switches OFF); tests, res… |
| 2026-12-03 15:07 | core | `5adff1d` | fix(Phase 4 P1, core): quote_record counts an amend's "replaced by <id>" as one class amend_replaced (detail kept) |
| 2026-12-03 15:07 | outer | `ac1a8aa` | fix(Phase 4 P1, outer): test for the amend_replaced class; Phase 4 full-day evidence from the Tokyo VM (core 5adff1d) |
| 2026-12-03 16:31 | core | `ed8ea0b` | feat(15 Oct item 1, core): cancel on disconnect for three venues (oms.cancel_on_disconnect, OFF in every profile) |
| 2026-12-03 16:31 | outer | `d2a77e1` | feat(15 Oct item 1, outer): cancel on disconnect wired from the profile (switch row oms.cancel_on_disconnect, OFF); tests, results, gate rec… |
| 2026-12-03 16:37 | core | `1ab3b97` | feat(15 Oct item 2, core): persistent connection per venue host (oms.persistent_http, OFF in every profile) |
| 2026-12-03 16:37 | outer | `103ff9d` | feat(15 Oct item 2, outer): persistent http wired from the profile (switch row oms.persistent_http, OFF); tests, results, gate records (core… |
| 2026-12-03 16:40 | core | `b013bfa` | feat(15 Oct item 3, core): venue maximum size and price band on Instrument, checked in validate_order (absent = not checked) |
| 2026-12-03 16:40 | outer | `31f1faa` | feat(15 Oct item 3, outer): tests and results for the venue limits; item 4 fee-normaliser report; items 5 and 6 status (core b013bfa) |
| 2026-12-03 17:06 | core | `c6a6366` | feat(15 Oct item 6, core): v1_19 is the CANDIDATE, v1_18 ARCHIVED (owner 3 Dec: "v1_19 becomes CANDIDATE") |
| 2026-12-03 17:06 | outer | `51370f2` | feat(15 Oct item 6, outer): profile v1_19 (v1_18 + Phase 4 observation, persistent http, Binance cancel on disconnect), the CANDIDATE; paper… |
| 2026-12-03 18:04 | core | `f659628` | feat(15 Oct item 4, core): venue-fee normaliser in fees.py (each venue's sign, a non-quote fee asset flagged and never summed as quote); tes… |
| 2026-12-03 18:04 | outer | `1bd60cf` | feat(15 Oct item 4, outer): fee normaliser tests (written first), results; G0 PASS, the 3-hour identity cut short on the owner's word, the r… |
| 2026-12-03 18:14 | outer | `b1da8b1` | feat(v1_19, outer): breaker.count_per_maker_order true in the CANDIDATE (owner 3 Dec: "yes, turn it on in v1_19"); switch note, GATES.md has… |
| 2026-12-03 22:39 | outer | `e0201e8` | docs(CLAUDE.md): the v1_19 candidate line names breaker.count_per_maker_order and that it can change a decision (owner 3 Dec: "Yes, update i… |
| 2026-12-03 23:14 | outer | `83106f6` | docs(client proof 5a, outer): router hand-worked example (38/38 code checks PASS) and the claims table; (ii) shadow BLOCKED with three venue… |
| 2026-12-03 23:23 | outer | `93124c1` | feat(client proof 5a, outer): a TEST-lifecycle profile may replay routing modes dynamic_role and split, labelled "mechanics only, inputs ASS… |
| 2026-12-03 23:43 | core | `6614e7f` | feat(client proof 5a, core): the TEST profile lifecycle (mechanics-only profiles; never the candidate, never sends orders) and perp_perp_tes… |
| 2026-12-03 23:44 | outer | `a8e5686` | feat(client proof 5a, outer): TEST lifecycle tests, the dynamic_role TEST profile (v1_19 + routing dynamic_role, mechanics only, inputs ASSU… |
| 2026-12-03 23:44 | outer | `b488739` | docs(client proof 5a, outer): ROUTER_CLAIMS (iii) status after the TEST lifecycle and the dynamic_role TEST profile; split BLOCKED at three-… |
| 2026-12-03 23:53 | outer | `ddfa825` | fix(client proof 5a, outer): the TEST profile perp_perp_test_routing_dynamic_role joins two profile lists (tokyo_host_measured users, sessio… |
| 2026-12-04 00:21 | core | `b8d5b57` | feat(client proof 5a iii, core): perp_perp_test_routing_split registered as TEST; fix: ExecutionLayer.leaked_reservations skips split-hedge … |
| 2026-12-04 00:22 | outer | `73e9627` | feat(client proof 5a iii, outer): the split TEST profile (v1_19 + three venues + split over BINANCE/OKX; close_reservation and dust carry of… |
| 2026-12-04 00:31 | outer | `804fe5d` | feat(sprint 2b, outer): v1_19 re-pinned with the evidence set (recorded_truth_books, session_cancel_time_basis, session_equal_time_policy, r… |
| 2026-12-04 00:31 | outer | `e25b25e` | fix(sprint 2b, outer): restore 45420ab's disconnect_windows lines in session_replay.py that 804fe5d dropped (804fe5d's file was built on 73e… |
| 2026-12-04 10:22 | outer | `3e47049` | results(client proof 5a iii, outer): dynamic_role TEST profile on all of rec3v, BYBIT+BINANCE (VM Tokyo, frozen b488739/6614e7f): 57 decisio… |
| 2026-12-04 15:13 | outer | `69d9a8b` | results(client proof 5a ii/iii + sprint 2b, outer): Tokyo full-recording runs, rc 0. (ii) v1_19 three venues, map BYBIT->BINANCE, all of rec… |

</details>


### 4.6 `design-w8-w9-w12`, 17 Nov – now

- **17–22 Nov:**
  - design brief for W8, W9 and W12;
  - seven open questions answered by the owner: budget blocks, `max_residual_age_ms`, the D3 model, the refuse rules;
  - Phase 3 tracked with the build session;
  - EMS review and desk-answer PDFs read (left for a later phase).
- **2 Dec:**
  - backtester audit (functions, gaps, mechanics) → `BACKTESTER_STATUS_2DEC.html`;
  - gap batch and book-sanity order sent to the build session;
  - book-health work done in a worktree.
- **3 Dec:**
  - stale-mid drawdown fix (switch OFF; samples while a book is UNSAFE excluded);
  - breaker run;
  - client proof step 4 (walk-forward); sprint 1 cross-check and sprint 3 walk-forward on Tokyo.
- **4 Dec:** FULL stressed walk-forward. The crash ("illegal parent transition PARTIAL -> ACKNOWLEDGED") was fixed and rerun, and the results committed.

<details><summary>Commits made by design-w8-w9-w12: 5 (outer 3, core 2)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-12-03 14:03 | core | `d380b0f` | feat(stale-mid, core): equity curve UNSAFE-book exclusion (switch equity_curve_exclude_unsafe, OFF) |
| 2026-12-03 14:05 | outer | `d3fca64` | feat(stale-mid, outer): equity_curve_exclude_unsafe in the session replay (OFF), tests (core 4ab2060) |
| 2026-12-04 12:53 | core | `62fcd48` | fix(sprint 3 FULL stressed, core): a CANCEL_PENDING head keeps a part-filled lineage PARTIAL |
| 2026-12-04 12:53 | outer | `da6b611` | test(sprint 3 FULL stressed, outer): a quote withdrawal on an amended, part-filled quote with an acknowledged hedge keeps the plan PARTIAL |
| 2026-12-04 16:48 | outer | `01fadee` | results(sprint 3 FULL stressed rerun, outer): walk-forward v1_19 on rec3v (TRAIN 2 Dec piece, TEST 3 Dec), two venues, size 1, fees bybit_pe… |

</details>


### 4.7 `gates-and-evidence`, 17–22 Nov, archived

- `GATES.md` and its checker. G0 is a `hashes` subcommand; spot profiles stay out of the pin block; v1_9's sha256 is in the contract.
- Deliverables D and E drafts, and the audit folder, committed.
- Informed of W1 (v1_11) and of the Tokyo VM.

<details><summary>Commits made by gates-and-evidence: 3 (outer 3, core 0)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-11-17 06:30 | outer | `524cdb6` | feat(G0, outer): GATES.md with the pin block, compare_baselines hashes subcommand and its selftest, drafts of audit deliverables D and E |
| 2026-11-17 06:31 | outer | `7b792e1` | docs(audit, outer): Phase 0 SRT audit files A1-A6, matrix, brief, build queue, deliverables B, C and F |
| 2026-11-17 11:04 | outer | `4a7258f` | fix(G0, outer): GATES.md records v1_11 as NOT FROZEN (observed hash, not pinned); selftest uses a synthetic NOT_CREATED row |

</details>


### 4.8 `fix-restart-execution-fo`, 3–5 Dec

- Took over c-calibration's fix: the 30-minute testnet session first refused to start, then ran with no signals. The restart check for an execution on an unknown order was fixed.
- The owner said to accelerate it.

<details><summary>Commits made by fix-restart-execution-fo: 3 (outer 2, core 1)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-12-04 00:43 | core | `88a9a54` | fix(restart reconciliation, core): execution_for_unknown_order is checked on every venue's snapshot, under that venue's name |
| 2026-12-04 00:43 | outer | `3b407bb` | test+results(restart reconciliation, outer): an execution for an unknown order holds new risk on its own venue, whatever the other strays (3… |
| 2026-12-05 05:31 | outer | `6247866` | docs(restart reconciliation, outer): reuse note and 'Added in this order' section (owner rule 5 Dec) in restart_exec_check/RESULTS.md |

</details>


### 4.9 `three-read-only-traces-c`, 4–5 Dec

- Three read-only traces on existing runs: cancel fills, the 2,962 s gap, the last evaluations. Written in `TRACES_4DEC.md` (uncommitted; now ends with "Added in this order: none").
- Trace 3 needs a new traced replay. It is held until the owner says yes.
- Committed the 2a funding rerun results (`5e1671a`) on the owner's yes.

<details><summary>Commits made by three-read-only-traces-c: 1 (outer 1, core 0)</summary>

| Date (UTC) | Repo | Commit | Subject (first 140 characters) |
|---|---|---|---|
| 2026-12-05 04:45 | outer | `5e1671a` | results(client proof 2a funding rerun, outer): the four realism 2a runs (base, cancel_only, equal_only, both) rerun with settled funding (3 … |

</details>


### 4.10 Fork and side chats

- **`hedge-dust-carry-in-o-5`** (fork, 2 Dec): the Step 4 VM study. It reports results committed as outer `a68aced`.
- **Side chats (owner questions, no work items):**
  - impact levels 1–3 and how Level 3 avoids charging the depletion twice;
  - the own_impact overlay in plain words;
  - Phase 2 step 5 fixed three-venue routing;
  - a RESULTS.md that would not open.

## 5. Open across all sessions (5 Dec, about 00:45 UTC)

| Item | Where | Waiting on |
|---|---|---|
| SOR and desk order: reuse notes, then approval of the new classes and files | c-calibration | Owner's yes per new class or file |
| Part 9 testnet orders (one self-trade order per venue, one three-venue start) | c-calibration | Owner's typed yes when it gets there |
| Listing the Azure blob archive (about 737 GiB, BTC and SOL) | coordinator | Owner's yes (uses the VM's Azure identity) |
| Enlarge the Tokyo disk before the three-venue recorder restarts (about 10 GB a day even gzipped) | owner | Owner |
| Review the Singapore 24-hour recording, then the recorder decision | coordinator | Not started |
| Acceptance (g) INCONCLUSIVE (the control recorder showed too little stall) | build session | Owner: accept it, or rerun on Tokyo |
| Plan-store fill-to-hedge time | next testnet drill | Keys and the owner's yes |
| Trace 3 traced replay; `TRACES_4DEC.md` uncommitted | traces session | Owner |
| Mainnet probes | — | Owner |
| Bybit DCP (needs an institutional account) | — | Excluded by the owner |
| Full G1/G3 gates on the latest heads | coordinator, sprint item 6 | At the end |
| Push of any branch | — | Never, unless the owner says so (the repo is public) |
