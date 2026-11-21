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
