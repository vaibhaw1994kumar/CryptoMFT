# Phase 3 build results (W12, W8, W9), started 21 Nov 2026

EXPLORATORY. Core code only; every new switch OFF; no profile edited (the v1_19 versus "no new numbered profile" question is with the owner: `PHASE3_DIFFERENCES.md` section 1). Differences report: `PHASE3_DIFFERENCES.md`; claim check: `VERIFY_DESIGN_CLAIMS.md`.

## Built in this batch

| Part | What | Where | Switch |
|---|---|---|---|
| A5 | Event-order ambiguity, owner decision 5. AMBIGUOUS when abs(t_a - t_b) <= u_a + u_b, labelled PROPOSED. The rule is applied to exchange timestamps corrected by each venue's own measured offset; u = that measurement's uncertainty + the venue timestamp resolution. Resolution not recorded: NOT_RECORDED and the window is a lower bound. Only a server-time probe of the same venue counts; chrony bounds the host against UTC, not one venue against another, so with chrony alone, or in a replay, the result is NOT_EVALUABLE, never a number. Own-host pairs are ordered exactly by the monotonic clock, in a separate section. The report gives host and network path (NOT_RECORDED unless given) and says NOT_REPRESENTATIVE unless the caller states a production host | core `time_integrity.py` (`venue_time_uncertainty`, `ordering_window_ns`, `exchange_order`, `own_host_order`, `ordering_ambiguity_report`) | none (pure; nothing calls it yet) |
| A1 | Per-chain causal intervals, joined from the router trace (`order_timestamps`), the ledger's OPPORTUNITY and HEDGE_CHAIN_OPENED events and the OMS hedge chains: decision to maker send, send to ack, ack to fill, fill to hedge send and hedge send to last hedge fill (LOCAL); send to venue match, maker and hedge (CROSS). Count, p50, p99, min and max in ms. Clock: a replay says MODEL_DERIVED; host and path are NOT_RECORDED | core `session.py` `TradingSession.causal_intervals`; replay writes `causal_intervals.json` | `causal_intervals` (top-level, default false) |
| B1 | Eligibility, N venues: 9 checks in order, each with a reason code. A check with no reader is NOT_EVALUABLE and fails unless the caller names it as passing (the record says which) | core `ems/venue_selector.py` (`ELIGIBILITY_CHECKS`, `VenueRoleState`, `eligible`) | none (pure) |
| B2 | Cost score with a table of 10 terms, each naming where it already lives, so no term is counted twice. The hedge slippage is the VWAP walk for the size, so no separate impact term. An unknown term is refused; a None term is listed as not evaluable. `rank_routes` covers every ordered (rest, hedge) pair with rest != hedge; the best route is COUNTERFACTUAL, the fixed route trades | same (`COST_TERMS`, `RouteCost`, `route_score`, `rank_routes`) | none (pure) |
| B3 | Route record with as-of inputs and a sha256 hash chain. It is TAMPER-EVIDENT, not tamper-proof: a changed, removed or reordered record fails `verify_route_chain`. A TRUNCATED marker is allowed only last. `reproduce_route_decision` rebuilds the decision from the record alone | same (`route_record`, `verify_route_chain`, `reproduce_route_decision`) | none (pure; the file writer comes with B4) |

`assign_rest_hedge` and its two-venue tests are unchanged.

Not built yet:
- **B4, B5:** shadow mode in the session's observer path, the `execution.routing.mode` key (absent = fixed; `dynamic_role` and `split` refused), and the `session_route_decisions.jsonl` writer with the TRUNCATED marker and the run-record hash.
- **C5:** the hedge schedule and its harness.
- **The residual clock key, the cap list with `dynamic`, and the budget blocks.** Point 4 answered by the owner (21 Nov): the hedge `max_slippage_bps` replaces `max_slip_bps` (15.0), per attempt from the touch; `slack_bps_floor` stays its own key.

## Tests
`tests/test_time_integrity.py` (4 A5 tests), `tests/test_phase3.py` (2 A1, 4 B). All pass; `tests/test_venue_selector.py` unchanged and passing.

## Gates (this batch; runs in `runs/`, compares `runs/compare_*.json`)

| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93; 4,076 passed, +10 new tests); `g1_serial.log`, `g1_compare.txt` |
| G3, v1_9 identity | **14/14 equal** (`runs/g3_a1`) |
| Switch-off identity, full 29 Oct day | v1_18 (`ebd077e3`) with the new code and A1 off = the reference run `runs/base_v118` (started before A1 was written): **24/24 equal** |
| A1 on against off, full day | differs only in `causal_intervals.json` (new) and the effective-settings hash; every order, fill, position, ledger and economics file equal |
| G0 pinned hashes | **30/30 PASS** after the v1_18 re-pin |

A1 on the full day (MODEL_DERIVED, the replay's latency model; EXPLORATORY): 18 chains; maker send to ack p50 3.7 ms, p99 15.3 ms; maker ack to fill p50 143 ms, p99 2,063 ms; maker fill to hedge send p50 0.000006 ms, p99 5.9 ms; hedge send to hedge fill p50 38.6 ms, p99 52.0 ms; decision to send 0.000001 ms (no processing time is modelled: `processing_ms` ASSUMED_ZERO).

## v1_18 after this batch
`causal_intervals: true` (observe-only, owner 21 Nov: no v1_19). File hash `ebd077e3` -> **`ec2cd611`**; its effective-settings hash `f222a30f` equals the A1-on run's. NOT FROZEN, READY TO PIN; the owner re-pins.

Switches by kind:
- **Observe-only, ON in v1_18:** `causal_intervals` (A1).
- **Observe-only, nothing to switch yet:** A5 (pure functions, no session call); B1 to B3 (pure functions; shadow mode B4 and its record file come next).
- **Change behaviour, stay OFF in the core and in v1_18:** `execution.routing.mode` dynamic_role and split (Part D); `execution.hedge.cap: dynamic`; the budget blocks; the C3 entry refusal; the C4 stale-quote rule; the hedge schedule (anything but `fast`). Each needs an ON-against-OFF table before the owner turns it on.


## Phase 3 status across parts A to D, after batches 3 and 4 (23 Nov 2026)

Owner 23 Nov: "keep doing what is correct and complete phase3". The build order of 20-21 Nov (`out/integration/w12_phase3/BUILD_ORDER_AND_SWITCHES.md`) and the design session's batch of 22 Nov. "NOT RUN" = needs the production host, a testnet run or the owner's yes; "NOT DONE" = not built, with the reason.

| Part | Item | Status | Where / why |
|---|---|---|---|
| A1 | per-chain causal intervals | DONE (ON in v1_18); real host numbers MEASURED for feed and processing only (VM 22 Nov); send-to-ack, ack-to-fill, hedge timings NOT MEASURED (no order on mainnet) | batch 1; `tokyo_vm/VM_RESULTS_22NOV.md` |
| A1 follow-up | recorder write timer, trade arrival stamps | DONE (observe-only) | core e99f289 |
| A2 | paper-vs-replay command | DONE; first VM hour MECHANICS ONLY (0 signals); the parity report fix (counters, gate windows, NOT_EVALUABLE, offsets) DONE in batches 3-4; the labelled CASE rerun NOT RUN (VM, owner) | `batch_backtest parity` |
| A3 | testnet drills | T1 (option iii, direct orders) PASS on both testnets; T1 as a session test, T2-T8 NOT RUN (owner; T2 waited for fix (a), now committed) | `tokyo_vm/option_iii/` |
| A3 follow-ups | cancel-owed resend; restart reconciliation (a); signal cancel and drain (b) | DONE, committed; resend covered by unit tests only; (a) not verified on Bybit (snapshot gap); (b) not run on a testnet session | core 3495e5f, cc37675 |
| A4 | written plan | DONE | `w12_phase3/A3_A4_PLAN.md` |
| A5 | event-order ambiguity, clock report | DONE; VM clock gate PASS | batch 1; `tokyo_vm/` |
| B1-B3 | eligibility, cost score, route record (hash chain) | DONE (pure) | batch 1 |
| B4 | shadow routing | DONE, ON in v1_18 (observe-only) | B4 commit d1b2961 |
| B5 | tests | DONE (part 1) | `test_phase3.py::B4B5ShadowRouting` |
| B5 | policy table | DONE (observe-only), batch 3 | `ems/tactics/base.py` POLICY_TABLE |
| C1 | cap dynamic: load rules | DONE | batch 2 |
| C1 | cap dynamic: mechanism (fitted table as explicit input, refusals) | DONE, batch 4; **the fitted table NOT DONE** (needs A1 send/fill timings from the production host) | `ems/layer.py` |
| C2 | budget blocks, residual clock | DONE (blocks off) | batch 2 |
| C3 | entry refusal on hedge depth | DONE, OFF; cannot refuse in v1_18 by construction (walk band 2 bps inside the 15 bps bound); the tight-bound 3 h case (1 signal) did not show it acting: unit tests only | batch 3 |
| C4 | stale-quote rule; book ages | DONE, OFF; the re-check on risk changes NOT BUILT (owner has not asked) | C4 commit 042870a; batch 3 |
| C5 | schedule function, refusal, harness | DONE; a schedule in a live session NOT APPROVED | batch 2 |
| D1 | candidate reservations, all or none, release of the unchosen, fill-time revalidation | DONE on fake venues, batch 4; NOT WIRED (dynamic_role and split refused) | `ems/risk.py` |
| D2 | fallback only when the fixed pair is eligible now; per-order hedge checks | DONE on fake venues, batch 4; NOT WIRED | `ems/venue_selector.py` |
| D3 | dynamic_role (spot-fit maker model labelled ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED) | NOT DONE: owner decision 7 (replays refused until Part D is decided); the design session's order did not include it | |
| D4 | split with correlated failures, parent residual across venues | NOT DONE: not in the design session's order ("NOT a go ... to build dynamic_role, split or a schedule in the live hedge path"); the allocation functions exist (`split_taker`, `split_multi_venue`) | |
| D5 | tests: same-venue hedge refused, reservation all or none, fallback only when qualified, unknown child never free capacity | three DONE in batch 4 (`D1D2CandidateReservationsAndFallback`); the fourth is the existing chain rule, tested by `test_core_hedge_scenarios::test_u3` (no new package while a hedge is UNKNOWN) | |

Owner items still open: re-pin v1_18 (f2f2f096); the 24 h unknown-closed-order rule of (a); the Bybit `openOnly=1` read-only testnet check; the A2 CASE rerun on the VM; hostmeasure-derive after 23 Nov 17:15 UTC and the preset candidates; the remaining A3 drills; D3 and D4 go/no-go; turning any OFF switch on.
