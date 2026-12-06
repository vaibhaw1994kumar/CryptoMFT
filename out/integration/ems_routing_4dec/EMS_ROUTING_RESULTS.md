# EMS and routing order, 4 Dec 2026: results

**Order:** the owner's two decisions, "yes and yes" (4 Dec).

**Rules followed:**
- Tests first.
- One core writer.
- No push, no tuning, nothing deleted. Keys only for step 12, on the owner's yes (4 Dec).

**Status 4 Dec 16:40 UTC: done 1-14. 13: stressed faults PASS (two core fixes, rerun reconciles to the end); feed burst FAIL (measured, 10,000 events/s not reached on this host). 10: fixed and proven in tests; both full-day runs COMPLETED (as-run 134/134, capital-plan 311/311 reproduced; one kind produced, the other three in tests only).** **Every step of the order is done.**

**P&L:** every figure here is EXPLORATORY, with profile, size 1.0 SOL, day and fees stated per row.

| Step | What | Status | Evidence |
|---|---|---|---|
| 1 | `arb.respect_route_map` (OFF by default) | **done** (core e399bc2) | core `strategies/arb_strategy.py` (`_off_route_map`, the pair loop and the closing loop); outer `profiles.py` fills `route_map` from `execution.routing.hedge_venue_of`; `strategy_counters.pairs_skipped_off_map` |
| 2 | no other strategy change | done (the switch only filters which pairs are evaluated) | `strategies/arb_strategy.py` diff |
| 3 | tests first: 238 case, OFF gives the old result, two venues unchanged | done | `tests_before_build.log` (3 failed before), `touched_tests_step1.log` |
| 4 | gate: v1_18 3 h identity 26/26, G0 | **done: 26/26 identical, G0 PASS 31/0** | `gates/runs/compare.log`, `gates/g0_hashes.txt` |
| 5 | v1_20 = v1_19 + five switches; CANDIDATE; v1_19 ARCHIVED; not frozen or pinned | **done** (core e399bc2; outer, see the commit) | `profiles/perp_perp_maker_taker_v1_20.yaml` (sha db39d1d2…), `GATES.md` row. Two prerequisites the loader requires: `arb.entry_hedge_depth_check refuse_short` (hedge_cap; the less strict value, build session's choice) and `venue_state.depth_quality true` (hole_policy) |
| 6 | v1_20 with the five off byte-identical to v1_19 (3 h) | **done, with one labelled difference.** Five off: every file equal except the manifest (profile name, settings hash) and `session_intent_journal.jsonl`, whose rows gain a `depth_quality` observation field from the prerequisite; same rows, decisions, orders, fills, positions. Five and the two prerequisites off: only the manifest differs | `gates/runs/compare_v120_five_off_3h.json`, `compare_v120_all_off_3h.json` |
| 7 | v1_20 full day on 3 Dec beside v1_19 (VM, two venues) | **done.** recd4 (3 Dec 05:42-17:57 UTC), 1.0 SOL, Bybit vip5 / Binance vip9, funding not in P&L, same arguments; v1_19 = W7's 2b BEFORE (as committed). v1_19 | v1_20: evaluations 2,053,903 | same; signals 78 | 80; opportunities 74 | 76; quote size 1.0 on all | 1.0 on all; binding limit none recorded (no sizing record) | clip 50, clip+inventory 26; hole cuts none | `hole_beyond_size` 60, `hole_transient_counted` 1 (and `no_depth` 60 from the hedge-depth check); quotes 117 | 119 (filled 12 | 13, cancelled 101 | 101, rejected 2 | 3); fills 44 | 44; hedge submits 22 | 24; classified venue rejects 2 | 5; layer risk refusals, violations, leaked reservations 0 | 0; participation rejects 32 | 6; end positions +2/-2 | +1/-1 (FLAT_NET both); pair = bridge in both; equity at mids **+0.327 | +0.155 USDT, EXPLORATORY** (one day, one end-of-day open pair each; not a verdict on the switches) | `vm/step7_v119_v120_recd4.json`, `vm/full_day_summaries_4dec.json` |
| 8 | three-venue full day, v1_20 + map {BYBIT: BINANCE} | **done** (equity-curve check not possible: the session writes no equity-curve file). rec3v 3 Dec, three venues by overrides (OKX fee okx_perp_regular, latency ASSUMED), 1.0 SOL: **ROUTE_NOT_MAPPED 0**; `pairs_skipped_off_map` bybit->okx 3,691,114 evaluations; opportunities traded 46 (all Bybit maker, Binance hedge; OKX never traded); signals 70; fills 26; hedge submits 15; hole cuts 52; binding limit clip 33, clip+inventory 12, clip+participation 1. **Pair ledger vs bridge: difference 1e-17 USDT (PASS); execution reconciliation ok; residual FLAT_NET.** Equity at mids +0.023 USDT EXPLORATORY. Beside it, v1_19 on the same day with the same map (`out_fixed`): 50 opportunities, 44 fills, +0.297 USDT; v1_20's sizing switches (hedge_cap, hole cuts) are the difference, not measured one at a time | `vm/full_day_summaries_4dec.json` (VM `~/cmft_ems_20261204`, `~/cmft_cp5a_3v_20261204`, `~/cmft_cp5a_shadow_20261203/out_fixed`) |
| 9 | shadow on the same day | **done** (same run as step 8, routing mode shadow). Label: **fees and depth only (3 of 10 cost terms)**; the other 7 are listed `not_evaluable` in every record. Records written 61, dropped 0, errors 0, not truncated; best differs from fixed in **2 of 61 (3.3%)**. Two venues (step 7 run): 100 records, 0 dropped, 0 errors, 2 differ (2.0%) | `session_route_decisions.jsonl` in both runs; `vm/full_day_summaries_4dec.json` (VM `~/cmft_ems_20261204`, `~/cmft_cp5a_3v_20261204`, `~/cmft_cp5a_shadow_20261203/out_fixed`) |
| 10 | dynamic role TEST profile, full recording | **mechanism built and proven in tests; the recording run is RUNNING.** First run (W7, 4 Dec): 50 decisions, one kind, and not reproducible. Two causes found: (1) the TEST profile carries `arb.maker_venues: [bybit]`, so the role was never free to choose (its results equal v1_19's fixed run to the cent); (2) the record kept the choice, not the inputs. Fixed (core 10a51b7, outer 3870e0b): the decision is one pure function (`ems.venue_selector.decide_dynamic_route`) of record-form inputs; DYNAMIC_ROUTE_DECISION now carries them (`inputs`, schema dynamic_route_inputs/1) and the session decides FROM that copy; `reproduce_dynamic_route(record)` rebuilds it from the record alone. Reachable final kinds: ROUTE/DYNAMIC_CHOICE, SKIP (fixed pair healthy, signal priced for the other direction), NO_ROUTE/FIXED_NOT_HEALTHY, NO_ROUTE (no maker venue); ROUTE/FALLBACK_FIXED_HEALTHY is never final (the fixed pair is consulted only as this opportunity's pair). Test: all four kinds forced on fake venues, each reproduced from its record; a tampered input in a record changes the reproduced decision. Run (owner 4 Dec: "add OKX as third maker in step 10 run"; **MECHANICS ONLY**: it shows the decision kinds and their reproduction, not whether OKX should rest quotes): full rec3v, maker venues Bybit, Binance AND OKX by override, fixed fallback map {BYBIT: BINANCE, BINANCE: BYBIT, OKX: BINANCE} (OKX->BINANCE: OKX's cheapest route on 3 Dec, 3.70 bps mean in the step 9 shadow records), OKX fee okx_perp_regular ASSUMED (`~/cmft_ems_20261204/s1011/out_dyn3m`). **As-run fees: COMPLETED** (rc 0, 5.6 h wall): **134 decisions, 134 reproduced from their records alone (0 mismatches)**; one kind produced, ROUTE/DYNAMIC_CHOICE 134; routes (rest->hedge) BINANCE->BYBIT 75, BYBIT->BINANCE 43, BINANCE->OKX 6, OKX->BINANCE 6, OKX->BYBIT 4 (all three venues rest quotes; the 10 outside the fixed map are ROUTE_NOT_MAPPED_WAIVED, as the dynamic role allows); EXPLORATORY: 8 maker fills (Bybit 6, OKX 2, Binance 0), 8 hedges, residual FLAT_NET, pair ledger = bridge, equity at book mids +0.096 USDT, size 1.0 SOL, fees vip5/vip9/okx_perp_regular ASSUMED, no funding file (gate FAIL only on missing funding). **Capital-plan fees run: COMPLETED** (`out_dyn3m_cap`, rc 0, 6.6 h wall; Bybit VIP supreme / Binance VIP 9 / OKX VIP 9, public schedules unverified, OKX's -0.5 bps rebate booked 0): **311 decisions, 311 reproduced (0 mismatches)**; one kind, ROUTE/DYNAMIC_CHOICE 311; routes OKX->BINANCE 81, BINANCE->BYBIT 60, BYBIT->OKX 51, BINANCE->OKX 48, OKX->BYBIT 43, BYBIT->BINANCE 28 (142 outside the fixed map, waived); EXPLORATORY: 11 maker fills (Bybit 6, OKX 4, Binance 1), 11 hedges, residual FLAT_NET, pair ledger = bridge, equity at book mids +0.103 USDT, no funding file. At these tiers the opportunities more than double (311 vs 134) and OKX becomes the most used resting and hedge venue; 1 SOL, one day: no conclusion about OKX (owner 4 Dec, point 4). **Step 10 result:** every decision of both full-day runs (445) is reproducible from its record; the recording produced ONE decision kind; SKIP, NO_ROUTE/FIXED_NOT_HEALTHY and NO_ROUTE (no maker venue) are shown in tests only. The earlier two-maker run (Bybit, Binance) was stopped for it after 9 events (5 decisions, all reproduced from their records, all ROUTE/DYNAMIC_CHOICE Bybit rests, Binance hedges), kept in `s1011/stopped_two_makers/`. Kinds the recording does not produce stay shown in tests only | `tests/test_phase3.py` (D3DynamicRoleWired, every reachable kind), VM `s1011/` |
| 11 | split hedge TEST profile, same day | **done.** First run (W7): 10 splits, all ONE_VENUE (at 1.0 SOL a deep Binance at VIP9 is always cheaper than OKX). Built (core 10a51b7): `execution.routing.split.hedge_venues[].max_notional` (USDT, optional; absent = no limit). Run on the real rec3v books (no depth changed), TEST case BINANCE limit 40 USDT (ASSUMED), stopped at its first split once the plan closed: the maker filled 1.0 SOL on Bybit; **HEDGE_SPLIT 1.0 -> BINANCE 0.58 + OKX 0.42** (reason SPLIT, unplaced 0); both pieces FILLED (0.58, 0.42); **parent residual 0.00** at PLAN_CLOSED; a second split of the same shape in the same run. Mechanics only | `vm/step11_split_evidence.json`; test `tests/test_fill_triggered.py` (SplitHedgeD4 2b); VM `s1011/early_stop.json` |
| 12 | testnet three-venue start (keys; owner's yes 4 Dec, "Yes, use the keys") | **done for the forced drill; proposing it ON in v1_20 is NOT PROPOSED yet (gap below).** `scripts/testnet_amend_drill.py --steps V3` on the Tokyo VM: Bybit testnet, Binance futures testnet and OKX demo as venues of ONE `TradingSession` from the testnet factory (`environment_testnet_adapters`) with `operations.testnet_three_venues` ON, v1_20 plus drill overrides (three venues, `book_gate_rule valid_pair`, map {maker: hedge}), FILL_TRIGGERED, accounts verified flat at start. Per pair BYBIT->BINANCE, BYBIT->OKX, BINANCE->OKX: (a) forced post-only quote 20 ticks below the bid rested at the venue (1) and was cancelled through the OMS (0 open): **PASS x3**; (b) quote joining the bid, a REAL maker fill of 0.1 SOL, the arb's own FILL_TRIGGERED hedge on the mapped venue filled 0.1, chain MAKER_FILLED->HEDGE_PENDING->SUBMITTED->HEDGED->RECONCILED, residual 0, net 0: **PASS x3**; ROUTE_NOT_MAPPED 0; 3 submits per pair (cap 6), 0 refused. Every account flat after cleanup. Fixes on the way: OKX instrument symbol = its instId (core b3f40df); the drill feeds all three books (the eligibility policy needs every session venue VALID unless the gate has hidden one); the drill's OKX reduce-only cleanup order needs a UUID id (run 8 left OKX -0.1, closed by `--v3-flatten-first` before run 9). **Gap (why not proposed ON):** the real testnet command builds its session through `live_paper_setup`, which refuses `oms.book_gate_rule valid_pair` for paper (`session_replay.py:2245`, "replay only"), and a three-venue session needs valid_pair; the drill passes it directly to `TradingSession`. Wiring valid_pair into the paper/testnet session is a build item for the owner to order. SMALL SAMPLE: one fill per pair, testnet/demo, not production | `testnet_three_venue_drill_run8.json` (BYBIT->BINANCE, BYBIT->OKX), `testnet_three_venue_flatten.json`, `testnet_three_venue_drill_run9.json` (BINANCE->OKX); aggregates only, no order ids |
| 13 | stress: 10,000 events/s feed; stressed faults with a 3 Dec threshold | **feed burst: FAIL (measured, not reached).** The first run's book applied nothing: `config/perp_research.json` is a BTCUSDT config and the frames are SOLUSDT (every frame failed normalisation), and Binance's recorded REST snapshot was never fed. Fixed in `scripts/load_test.py` (`--instrument-rules` moves the config to the recorded symbol with the fetched SOL rules; the Binance REST snapshot row is fed; `book_fed` in the report). Rerun on the Tokyo VM, recd4 3 Dec, first 6 parts, 2 passes, nice 10 beside 4 replays (8 cores, load 6): **Bybit 1,308 frames/s** (p50 0.68 ms, p99 1.85 ms per frame; 8,226 deltas + 2 snapshots applied, 0 gaps), **Binance 441 frames/s** (p50 2.10 ms, p99 4.01 ms; 1,682 deltas + 2 snapshots, 0 gaps). The recorded live rates were 47.3 and 9.7 frames/s, so the path keeps up with 3 Dec about 28x and 45x over, but **10,000 events/s is not reached on this host by about 8x (Bybit) and 23x (Binance)**. **Stressed faults: PASS after two core fixes (first two runs FAILED, history below).** The 3 Dec threshold was measured and filed: p99 of the Binance 1 s mid move from recd4 = **9.36 bps** (p50 1.49, p99.9 18.43, 44,083 s; `config/fast_move_thresholds.json` in the VM copy, source `recording:recd4`). The v1_20 `--hedge-faults stressed` run with it crashed about 3 h in with `RuntimeError: EMS timers did not converge` (`oms.advance_time` hit its 1,000,000-step limit from `queue_adapter.on_trade`). **Cause found and fixed (core 0be280c, outer 8aba918):** `_hedge_timer_candidates` offered the residual-age timer for every open chain past its age, but the breach is acted on only for a plan that is not CLOSED and a chain with a residual above zero; for an open chain of a closed plan, or an open chain whose residual is already 0, the timer stayed due, and as the earliest timer it kept every later timer from running. Both cases reproduce the exact error in tests (failed before, pass after); the candidate now carries the breach test's own conditions; no decision changes elsewhere (v1_18 3 h identity 26/26, G0 PASS). Which of the two cases occurred on 3 Dec: a probe rerun of the old code with a timer dump is running on the VM (`~/cmft_ems_20261204/probe`). **Stressed rerun with the fix: CRASHED AGAIN, a second cause** (same error, later: about 9.5 h into recd4, 09:49 UTC run time). The timer dump: a hedge chain in RETRYING on a plan already CLOSED; its retry timer was due, but `_hedge_progress_all` acts only on plans not CLOSED, so it never ran. `_finalize_plan` refuses to close a plan with an open chain, so either another path closed it or a late report moved a settled chain back to RETRYING after the close (stressed faults delay reports). Not patched blind: a closed plan with a hedge still owed could be unhedged exposure. **Cause found in the code and fixed (core, see below):** `_fill_triggered_settled` settles a plan as soon as ONE chain unwinds or escalates; a sibling chain (a plan has one per maker partial fill) still waiting for its retry kept the timer on the closed plan. No exposure was left: the plan's unwind covers the whole residual. Fix: the sibling's unsent retry is dropped, counted and recorded (`HEDGE_RETRY_DROPPED_PLAN_SETTLED`), the chain handed to the plan's unwind. Test reproduced the exact error first. The diagnostic rerun was stopped (not needed); crash folder kept as `stressed_fix_crash2`. **Stressed rerun with both fixes: COMPLETED, rc 0, no crash** (`~/cmft_ems_20261204/stressed_v3`, full recd4, 3.6 h wall). EXPLORATORY, v1_20, size 1.0 SOL, fees bybit_perp_vip5 / binance_perp_vip9 (ASSUMED), no funding file: 91 opportunities, 39 fills, 20 hedge chains, 21 hedge submits, 19 classified rejects, 2 residual-limit breaches closed by 2 unwinds; **the second fix's branch ran once** (HEDGE_RETRY_DROPPED_PLAN_SETTLED 1); residual at end FLAT_NET 0.00, 0 open residual plans; equity at book mids **+0.0025 USDT**; pair ledger = bridge (difference -6e-15); exec reconciliation OK; every trade/fee/identity check passes. The economics gate says FAIL only for missing funding data (4 settlement rates, Bybit and Binance, at the two 3 Dec settlements; the run had no funding file), so funding is not in this P&L. One day, no SE. Step 13: stressed faults PASS (runs to the end and reconciles); feed burst FAIL stands | `vm/step13_stressed_v3_summary.json`, `vm/load_BYBIT_sol_fed.json`, `vm/load_BINANCE_sol_fed.json`; VM `run_v120_stressed.err`, `threshold.log`, `stressed_fix/`, `probe/` |
| 14 | EMS01-EMS03 traceability, this file | **done.** EMS01: BLOCKED -> **NOT PROVEN** (the two blockers are gone: the three-venue replay runs a full day and the testnet factory starts three venues; what is still missing: more than one dynamic decision kind, a real split across venues, decisions reproducible from their records). EMS02 and EMS03 stay PROVEN by their tests (unchanged); EMS02's burst stress is NOT PROVEN (step 13). Counts in ACCEPTANCE_RESULTS.md: EMS 2/1/0, all 20/9/5 | `docs/requirements_traceability.md` (core and outer copies, identical), `req_gaps_15oct/acceptance_proof/proof_map.json`, `acceptance_15oct/ACCEPTANCE_RESULTS.md` (rows edited by hand: `build_table.py` appends a new set of proof columns at each run) |

## Fee cases (owner 4 Dec): how much of the route ranking is fees alone

The 61 recorded shadow route records of step 9 (rec3v, 3 Dec, three venues, 1.0 SOL) re-scored under each fee table: eligibility, slippage and every other recorded term unchanged, only maker(rest) + taker(hedge) replaced. File: `fee_cases/rescore_rec3v_3dec.json`.

| Case | Fee tables (maker / taker bps) and source | Best route over 61 records | OKX in the best route | Ties at the best cost |
|---|---|---|---|---|
| As run | Bybit VIP5 1.0/3.2, Binance VIP9 0.0/1.7 (owner-confirmed tiers, public schedule, account not read); OKX Regular 2.0/5.0 (ASSUMED) | Bybit->Binance 59, Binance->Bybit 2 | 0 | 0 |
| All entry tier | Bybit VIP0 2.0/5.5, Binance VIP0 2.0/5.0 (repo presets, ASSUMED); OKX Regular 2.0/5.0 (coingree.com OKX guide, third party, secondhand) | **every record a three-way tie at 7.0 bps** (Bybit->Binance, Bybit->OKX, Binance->OKX); the counts shown in the file are the alphabetical tie rule, not a preference | tie | 61 |
| Capital-plan tiers AS A REPLAY BOOKS THEM | as above, but the unverified OKX VIP 9 rebate is not credited (`fees.py` conservative_unverified: an unread rebate books 0): Bybit 0.0/3.0, Binance 0.0/1.7, OKX 0.0/1.5 | Binance->OKX 39, Bybit->OKX 21 (tied at 1.5), Bybit->Binance 1; OKX resting ties Bybit->Binance at 1.7 | **60 of 61** (as the HEDGE venue) | 38 |
| All VIP 3 | Bybit 1.4/3.5, Binance 1.2/3.2 (public schedules as remembered, UNVERIFIED); OKX 1.0/2.8 (coingree.com, secondhand) | Binance->OKX 39, Bybit->OKX 21, OKX->Binance 1 | **61 of 61** | 21 |
| Capital-plan tiers (owner 4 Dec) | Bybit Supreme VIP 0.0/3.0 (bybit.com Help Center Trading-Fee-Structure, updated 2026-11-20, base rates, may vary by region; its VIP 5 row matches the repo's 1.0/3.2), Binance VIP 9 0.0/1.7 (repo preset, owner-given public schedule), OKX VIP 9 -0.5/1.5 (coingree.com, secondhand; maker is a rebate) | **OKX->Binance 61 of 61** (fee-only cost 1.2 bps; next Bybit->OKX and Binance->OKX 1.5, Bybit->Binance 1.7) | **61 of 61** (as the resting venue) | 0 |

**Reading:** at 1.0 SOL the ranking is fees alone. With the tiers as run, Binance VIP9 makes Bybit->Binance the cheapest route every time; at equal entry tiers nothing separates the routes; at VIP 3 everywhere, OKX's taker rate (2.8) makes an OKX hedge cheapest every time (about 0.53 bps below the fixed route on average). **At the capital-plan tiers, OKX's VIP 9 maker rebate (-0.5) makes OKX the cheapest RESTING venue (OKX rests, Binance hedges) in every record, 0.5 bps below the fixed Bybit->Binance route.** The step 10 run (OKX as third maker) uses the as-run fees (OKX Regular), so it does not show this; **Credited or not decides OKX's role:** with the rebate credited OKX rests; as the replay books an unread rebate (0), OKX is the cheapest HEDGE and resting on OKX only ties the fixed route. Presets added (core: `bybit_perp_supreme_vip`, `okx_perp_vip9`, both PUBLIC_SCHEDULE_UNVERIFIED, conservative); step 10 at the capital-plan tiers is RUNNING (`~/cmft_ems_20261204/s1011/out_dyn3m_cap`, mechanics only).

**Real rates: NOT READ.** The reader exists (`crypto_stat_arb.fees.verify_account_fee_rates`, each venue transport's `account_fee_rate`: Binance `/fapi/v1/commissionRate`, Bybit and OKX equivalents; the start-up check `oms.account_fee_check`). It needs production READ-ONLY keys; the VM holds testnet and demo keys only, whose rates are not the accounts' tiers. OKX's rates also depend on the OKX entity that holds the account (okx.com, my.okx.com or a local entity: the guide says local entities have their own schedules), an open owner decision. Needs: the owner's read-only production keys (or the owner runs the read) and the entity.

**Limit of all of this:** nothing here says anything about OKX at the desk's order sizes. At 1.0 SOL no hedge walks the book, so the cost score is fees (slippage 0 in the records); OKX's value at size is extra depth for the split (step 11 shows the mechanism), which the route cost score does not measure yet.

## Owner 6 Dec: "close these in simple steps" (the open items of this order)

**The steps, in order.** "Owner" marks a step only the owner can close.

1. **valid_pair through the normal paper/testnet factory** (P1, code). Built in this pass; reuse note below.
2. **Funding in the dynamic-role full-day P&L** (P1, run).
   - Rerun step 10's two runs (as-run and capital-plan fees) on rec3v with the 3 Dec settled funding files for Binance, Bybit and OKX, which already sit on Tokyo from the SOR order.
   - Then rerun the economics gate.
   - No code change.
3. **Cost terms** (P1, run plus owner).
   - The funding term already has a reader: `sor.route_financing` (SOR part 3, OFF). Turning it on in the shadow rerun makes 4 of the 10 terms measured.
   - The other six terms (adverse, miss cost, latency drift, capital, tail risk, residual risk) have no reader on this path. Each needs a model the owner chooses: owner decision.
4. **Three-venue equity curve** (run).
   - The replay already writes one: the `equity_curve` switch, P1-P5, 3 Dec. Step 8's run did not set it.
   - Turn it on in the rerun of step 2. No code change.
5. **Feed burst, 10,000 events/s** (P0, owner, then a run).
   - Owner: is 10,000/s a hard requirement, or is it replaced by the measured peak plus headroom?
   - Before any optimisation, re-measure on an idle host. The 4 Dec figure ran at nice 10 beside 4 replays on 8 cores, and it counts frames, not events: one Bybit frame carries many level updates.
6. **Production fee rates and the OKX entity** (P1, owner).
   - This needs read-only production keys, which only the owner can supply, plus the owner's answer on which OKX legal entity holds the account. Not doable here.
7. **EMS01 recorded evidence** (P0, run plus owner).
   - Realistic SKIP and NO_ROUTE decisions need a day where the fixed pair goes unhealthy, such as a feed gap or an invalid book. rec3v produced none.
   - The owner picks the day, or accepts the test-forced kinds.
   - Split at a larger size is already on record: the SOR Part 9 `split_cap` arm on 3 Dec (735 SOL clips) hedged on Binance and OKX, 10 OKX hedges, 208.4 SOL; EXPLORATORY, `sor_desk_5dec/SOR_DESK_RESULTS.md`.
   - Partial fills and venue failures under split: a `--hedge-faults stressed` split run, proposed and not run.

### Step 1 reuse note (written BEFORE the code)

**How I searched.** I grepped `valid_pair`, `book_gate_rule`, `BookIntegrityGate(` and `min_valid_books` in core and `new_backtest`. I read `live_paper_setup`, `profile_session_rules`, `LivePaperSession.__init__`, `LiveOrderBookService.__init__` and `TradingSession.on_event` (gate and hidden venues).

- **EXISTS:**
  - `book_gate.BookIntegrityGate(min_valid_books=)`: the valid_pair gate rule, already used by the replay session.
  - `TradingSession(book_gate_rule=)`: hidden venues, the strategy's and the OMS's visible books.
  - `profile_session_rules`: it already puts the profile's `book_gate_rule` into the paper session's arguments.
  - The paper session's gate is NOT the session's own. `LivePaperSession` passes `gate_allowed` from the live feed service's `BookIntegrityGate`, which is built without `min_valid_books`, so every venue must be valid.
- **CHANGE:**
  1. `live_paper_setup`: drop the refusal ("valid_pair is not wired for paper sessions").
  2. `LiveOrderBookService.__init__` gains one keyword, `min_valid_books=None`, passed to its `BookIntegrityGate`. None means today's gate.
  3. `LivePaperSession.__init__` passes `min_valid_books=2` to the service when its session arguments carry `book_gate_rule: valid_pair`. Otherwise it passes nothing.
- **NEW:** none: no function, class or file. One keyword argument on an existing constructor.
- **Identity.** No profile sets `oms.book_gate_rule` in paper today (it was refused), so nothing that runs today changes.
- **Proof.**
  - Test: a paper session from `live_paper_setup` with `oms.book_gate_rule=valid_pair` starts; its feed gate has `min_valid_books` 2; its session has the rule; with one of three books invalid, the feed gate stays open and hides that venue.
  - Without the key: the gate as today.
- **Not proven by this step:** a three-venue testnet session through the normal command. That needs the keys and the owner's yes for a testnet run.

### Step 1 build (owner 6 Dec)

- **Core `live_feed.py`:** `LiveOrderBookService(min_valid_books=None)`, passed to its `BookIntegrityGate`. None means today's gate.
- **Core `paper_live.py`:** `LivePaperSession` passes `min_valid_books=2` to the service when its session arguments carry `book_gate_rule: valid_pair`.
- **Outer `session_replay.py`:** the `live_paper_setup` refusal is dropped.
- **Outer `tests/test_paper_queue_sim.py`:** `test_valid_pair_reaches_the_paper_feed_gate_and_the_session`.
  - Before the change it failed on the refusal; after, it passes.
  - With the key: feed gate `min_valid_books` 2, session rule `valid_pair`, and one of three books invalid leaves the gate open with that venue hidden.
  - Without the key: as before.
- **Gates** (`gates_paper_valid_pair/`; tree: heads core f795d18 / outer ab87c17 plus this diff):
  - tests (99 files): **2932 pass, 0 fail**;
  - v1_18 3h identity: **26/26**;
  - G0: **PASS 31/31**;
  - G1/G3: not run.
- **What this closes:** the factory gap. The normal paper / testnet command can now start a session whose profile sets valid_pair.
- **What it does not:** a three-venue testnet session started through the normal command has not run. It needs the keys and the owner's yes for a testnet run. Turning valid_pair and three venues ON in v1_20 is still an owner decision.
- **Added in this order:**
  - New keyword: `LiveOrderBookService(min_valid_books=)`.
  - New functions, classes, files: none.
  - New results: `gates_paper_valid_pair/`.

### Steps 2 and 4: run note (written BEFORE the run)

- **What runs:** step 10's two dynamic-role runs, rerun with three changes and nothing else:
  - `--funding-rates` with the 3 Dec settled files: Binance, Bybit, OKX history, and OKX 3 Dec (the corrected 3 Dec settlements, as in the SOR funding rerun `~/cmft_sor_funding_20261206T062102`).
  - `--set equity_curve=true`, which writes `session_equity_curve.jsonl` and `session_equity_risk.json`; observe-only.
  - A new case label.
- Same frozen code as step 10 (core 10a51b7 / outer 3870e0b), copied from `~/cmft_ems_20261204/s1011/code` and `code_cap` into a new folder `~/cmft_ems_funding_<ts>`. Same profile (`perp_perp_test_routing_dynamic_role`), same `--set` lines, same recording (rec3v, full day).
- Arms: `dyn3m_funding` (as-run fees) and `dyn3m_cap_funding` (capital-plan fees).
- **Expected:**
  - every decision and fill equal to step 10's run (134 / 311 decisions), because funding and the curve change no decision;
  - P&L now including funding;
  - the economics gate no longer failing on missing funding.
  - Any decision difference is a finding.
- **Labels:** EXPLORATORY, 1.0 SOL, fees ASSUMED as in step 10. Mechanics only for routing.
- **Load:** Tokyo had 7 other runs going (load 9 on 8 cores) at launch, so the runs are niced.

### Steps 3 and 4b: cost-term shadow run note (owner 6 Dec "go ahead with the cost-term shadow run"; written BEFORE the run)

- **Setup:** step 8/9's shadow setup (v1_20, three venues by overrides, OKX fee `okx_perp_regular`, `book_gate_rule valid_pair`, routing shadow with map {BYBIT→BINANCE}, rec3v full day, `--recording-quality`).
- Code: one frozen copy, outer 61b1b1e / core f795d18 (the hash-checked 06:35 sync package), in `~/cmft_ems_cost_<ts>`.
- Both arms get the 3 Dec settled funding files and `equity_curve=true`.
- **Arms** (one change between them):
  - `shadow_base`: as step 9.
  - `shadow_fin`: plus `sor.route_financing={"holding_s": 3600}`, the SOR part 3 reader. The funding term (and borrow, which is 0 for perps) then enters every route's cost. The holding time is ASSUMED.
- **Expected:**
  - Identical trades in both arms (shadow never trades its best route).
  - The route records of `shadow_fin` carry `funding_bps`, so 4 of 10 terms are measured. The count of best ≠ fixed may change; that change is the measurement.
  - The base arm differs from step 9's run only by the code (5 Dec–6 Dec changes) and the funding files. The comparison that counts is base against fin.
  - The two curves give the three-venue equity curve, drawdown and exposure the step 8 report could not show.
- **Not closed by this run:** adverse, miss cost, latency drift, capital, tail risk and residual risk stay `not_evaluable`. Each needs a model: owner decision.
- **Labels:** EXPLORATORY, 1.0 SOL, fees ASSUMED.

### Step 5: owner's answer and the re-measure (reuse note written BEFORE the code)

- **Owner, 6 Dec (verbatim):** "10,000 events/s is not a hard target; re-measure on an idle host". EMS02's burst row becomes a measurement with headroom against the recorded peak, not a pass/fail at 10,000.
- **Reuse note:**
  - EXISTS: `scripts/load_test.py` (`run`, `load_frames`, `config_for_rules`). It feeds recorded wire frames through `LiveOrderBookService` and counts FRAMES. No function counts the level updates in a frame.
  - CHANGE: `run` adds `level_updates_per_pass`, `level_updates_per_second` and `level_updates_per_frame` to its report. The count is taken once, from the frames, outside the timed loop, so the timings do not move.
  - NEW: one function, `frame_levels(frame)`, in `scripts/load_test.py`: the bid plus ask entries of one book frame (Bybit `data.b`/`data.a`, Binance depth `b`/`a`, snapshot `bids`/`asks`).
- **Hosts:**
  - (a) The Mac now: 8 cores; load 2.5 at the start, from other sessions' interactive work; no replay running. It is not the production host.
  - (b) Tokyo, the production host: a queued job that waits until the 1-minute load is below 1.0, then runs the same command. Tokyo is busy for several hours with runs.
  - Same input on both: recd4, first 6 parts (copied read-only to the Mac scratchpad, sha256 equal to the VM files). 20 passes, not 2.

### Step 5 results: Mac (Tokyo queued)

**Mac**, 6 Dec about 07:23 UTC. 8 cores; load 2.1 → 2.4 (other sessions' interactive work, no replay). recd4 first 6 parts, 20 passes, books fed, 0 gaps. Output: `burst_6dec/mac_BYBIT.json`, `mac_BINANCE.json`.

| Venue | Frames/s | Level updates/s | Levels per frame | Per frame p50 / p99 / p99.9 (µs) | Recorded live frames/s | Headroom (frames) |
|---|---|---|---|---|---|---|
| Bybit | 5,102 | **63,245** | 12.4 | 159 / 526 / 1,770 (max 452,500: one stall in 82,280 frames, cause NOT CHECKED) | 47.3 | ~108× |
| Binance | 1,790 | **95,036** | 53.1 | 492 / 1,179 / 11,378 | 9.7 | ~185× |

**Reading:**
- Counted as level updates (each a book event the path applies), the Mac path takes 6–9× the old 10,000/s figure.
- Counted as frames, it does not reach 10,000/s.
- Against the 3 Dec recorded rates, the frame headroom is about 100–190×.
- The 4 Dec Tokyo figures (1,308 / 441 frames/s) were taken at nice 10 beside 4 replays. They are not the host's capacity.
- The Mac is not the production host. The Tokyo measurement waits for an idle host (`~/cmft_burst_<ts>`, queued), and its row goes here when it runs.
- EMS02 burst: owner 6 Dec, not a hard target. It is reported as a measurement with headroom, not as PASS or FAIL.

**Build:**
- `scripts/load_test.py`: `frame_levels`, plus `level_updates_*` in the report.
- `tests/test_load_degradation.py`: `LoadTestLevelCountTests`, covering the three frame shapes and a non-JSON frame.

**Gates** (`gates_burst_count/`):
- targeted tests (`test_load_degradation`, `test_live_feed`): 24 pass;
- v1_18 3h identity: 26/26;
- G0: PASS 31/31;
- the full 99-file list was not run (only a script and its test changed).

**Added in this order:**
- New function: `frame_levels` in `scripts/load_test.py`.
- New classes or files: none. The test class `LoadTestLevelCountTests` is in an existing test file.
- New results: `burst_6dec/`, `gates_burst_count/`.
