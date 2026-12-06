# Step 0. Preflight (read-only)

Core commit 2b75d78, outer commit 88deb99. Profile: none run in this step. Switches on: none added. Data window: none. Host: Mac (build session); both VMs queried read-only.

Owner, 7 Dec: "Implement all the entire set of instructions, go with your recommendations", with one change: no new three-day recording on the Tokyo VM (little disk); use the Singapore VM for more data or for runs.

The instructions are "Build Instructions: Institutional SOR, EMS and Hedge-Cost Model" (7 Dec) and the Implementation Plan they complete. This folder holds one results file per step.

## 1. Heads and working tree

- Core `consolidate-new-backtest` at 2b75d78, outer `integration-2026-11-01` at 88deb99. Both 0 ahead of their remotes.
- Uncommitted edits by other sessions (not touched by this build):

| File | Owner |
|---|---|
| core `metrics.py` (`partial_hedge_terms`), outer `src/new_backtest/session_replay.py`, `tests/test_shortfall_split.py`, `tests/test_session_replay.py`, `docs/metric_dictionary.md`, `out/integration/code_gaps_7dec/RESULTS.md` | the hedge-dust-carry session (pairs not fully hedged in the cost chain). It sends its commit hashes when pushed |
| `profiles/perp_perp_maker_taker_v1_20.yaml`, `src/new_backtest/profiles.py` (one line), `tests/test_feed_health.py`, `out/integration/GATES.md`, `CLAUDE.md`, `req_gaps_15oct/item6_v1_19/gates/run_gates.sh` | the c-calibration session (`maker.fill_lot_floor` on in v1_20, owner 7 Dec) |

- So Steps 5e, 5f and 9d (they need `metrics.py`) wait for the first session's commit, as the instructions say. `new_backtest/impact_fit.py` has no uncommitted edit now (the instructions expected one).

## 2. Gates on this HEAD

Run earlier on 7 Dec on the same two commits (`out/integration/exec_benchmarks_7dec/gates/`), not run again here:

- Tests, 99 files: 2,977 passed, 3 failed, 2 skipped, 13 xfailed. The 3 failures are recorder timing tests in `test_live_feed_a9.py` under machine load (five replays were running); that file alone: 32 passed, 1 failed under the same load, 33/33 on a quiet machine.
- v1_18 3-hour identity: 26/26 equal.
- G0: 31 pass, 0 fail.
- Not run: G1, G3.

## 3. Switch state

`STEP0_SWITCH_STATE.md`: all 180 registered switches for v1_18, v1_20, v1_21 and v1_22. v1_20, v1_21 and v1_22 differ in three: `operations`, `sor`, `maker.fill_lot_floor`.

## 4. The functions the steps name

Read at core 2b75d78. "Today" = what it returns now.

| Plan item | Function (file) | Today | Work |
|---|---|---|---|
| Multi-venue walk | `split_taker` (`ems/venue_selector.py:97`) | `SplitResult`: allocation, unfilled, average price after fee, each venue alone | CHANGE (Step 3a): per-venue average price and fee, the levels consumed |
| Split hedge | `split_hedge` (:700), `settle_split_hedge` (:728) | bounded pieces fitted to lot and minimum rules; settlement of the pieces | CHANGE (Step 7a): candidate plans and scores |
| Route ranking | `rank_routes` (:442), `route_score` (:433), `COST_TERMS` (:407) | every (rest, hedge) pair scored on the terms that have a value; 7 of 10 terms have none | CHANGE (Steps 5c, 7a) |
| Router step | `route_slice` (:487) | venue, size, limit and tactic of one slice | EXISTS |
| Eligibility | `eligible` (:389), `ELIGIBILITY_CHECKS` (:358) | 9 checks; `None` = not evaluable; 3 are passed unevaluated by the session | CHANGE (Step 1b) |
| Child caps | `PARENT_CHILD_CAPS` (:811), `CHILD_MARKET_SHARE` (:812), `session._sor_slice` (`session.py:2424`) | the slice takes the minimum over `obs.child_caps` (margin room, child ceiling, others) and records `binding_cap` | CHANGE (Step 1a): the three missing caps |
| Schedule | `hedge_schedule` (:829), `schedule_urgency` (:943) | fast, capped chunks, slices, parent, TWAP, VWAP | EXISTS |
| Volume profile | `volume_profile` (:963) | shares by time of day from prints | CHANGE (Step 1g). **Differs:** no caller in `src/`; only a results script calls it |
| Parent resize | `ExecutionLayer.retarget` (`ems/layer.py:747`) | re-targets an intent's price and size | CHANGE (Step 1g). **Differs:** it lives in `ems/layer.py`, not in the venue selector, and only the old engine (`backtester.py`, three places) calls it |
| Intents and parents | `open_intent` (`ems/layer.py:494`), `_open_parent` (:631), `leg_venue_rooms` (:715) | one parent per session from configuration | CHANGE (Step 13a, owner decision) |
| Delay-conditioned cap | `fit_dynamic_cap_table` (`ems/layer.py:201`), `hedge_cap_dynamic` (:233) | one quantile of the move by size; unfitted | CHANGE (Step 5b): arrival-cost table as a second output |
| Admission | `IntentObserver.admit` (:1079), `plan_opened` (:1183) | reservation and refusal reasons | EXISTS (Step 7c reads them) |
| Pre-trade estimate | `_decision_estimate` (`strategies/arb_strategy.py:1722`), `estimate_for_plan` (:1853) | the signal's cost terms; impact, delay, fill probability and opportunity cost are `{"missing": reason}` | CHANGE (Step 5c) |
| Walk and fill range | `DisplayedDepthImpact.walk_cost`, `.fill_range`, `fill_range_totals`, `OwnTakeLedger` (`simulation/impact.py`) | exact walk; three-case fill range; own takes not yet refilled | EXISTS (Step 3b tests the single depth source) |
| Flow and imbalance | `VenueState.signed_volume`, `signed_volume_within`, `depth_quality`, `flicker`, `cancel_to_trade` (`simulation/venue_state.py`); `imbalance(n)` (`simulation/order_book.py:559`) | signed trade flow and book imbalance | CHANGE (Step 5a). **Missing:** no order-flow imbalance (signed changes at the best quotes) |
| Cost analysis | `shortfall_split` (`metrics.py:691`), `_cost_chains` (:854), `hedge_completion_markouts` (:1121), `lifecycle_report` (:482), `implementation_shortfall` (:1180) | realised chain per hedge child; markouts; lifecycle counts | CHANGE (Step 5f), NEW (Step 5e, at most two functions), after the other session commits |
| Benchmarks | `BENCHMARK_TERMS`, `window_vwap`, `_chain_benchmarks` (`metrics.py`, core 2b75d78) | cost calculator, interval VWAP, pre-order VWAP per hedge child | EXISTS. Step 3a adds far touch and consolidated mid |
| IOC policy | `solve`, `choose`, `limit_price` (`ems/ioc_policy.py`), `ems/ioc_runtime.py` | the attempt programme from a flicker law | CHANGE in the session (Step 7d). Called only by `new_backtest/backtester.py`, `execution/offline_hedge.py` and `market_hedge_move.py` |
| Operator actions | `TradingSession.OPERATOR_ACTIONS` (`session.py:1416`) | `reset_kill_switch`, `reset_breaker`, `reset_unwind_exhausted_alarm` | CHANGE (Step 1d). Class attribute, as the instructions note |
| Unevaluated checks | `TradingSession.ROUTE_NOT_EVALUABLE_PASSES` (`session.py:2052`) | `account_confirmed`, `position_mode_ok`, `margin_reserved` | CHANGE (Step 1b) |

**Where the two documents disagree, and what is done.** The plan lists nine new functions (`consolidated_levels`, `full_book_cost`, `hedge_cost_estimate`, `plan_hedge_actions`, `fit_arrival_cost_table`, `order_flow_imbalance`, `hedge_tca`, `model_monitor`, `submit_parent`). The build instructions say CHANGE for most of the same jobs and allow new functions only in `metrics.py` (at most two). The build instructions are later and stricter, so they are followed: a job is added to the named existing function where that function's callers can take it; a new function is written only where no existing function can carry the job, and each one is listed in that step's reuse note with the reason.

## 5. Recorded days (for Steps 4, 6 and 8)

| Day (UTC) | Venues | Where | Size |
|---|---|---|---|
| 29 Oct | Bybit, Binance | Mac and Tokyo | |
| 30 Oct | Bybit, Binance | Mac and Tokyo | |
| 2 Dec 18:43 to 3 Dec 17:57 | Bybit, Binance, OKX | Tokyo (`rec3v`) | 9.7 GB |
| 3 Dec 18:01 to 4 Dec 18:01 | Bybit, Binance, OKX | Singapore (`rec3v_sg`) | 11 GB |
| 3 Dec, with the mark, index and funding streams | three venues | Tokyo (derivs recording) | 5.5 GB |

That is four separate days, two of them with three venues. A split by date is possible now: fit on 29 and 30 Oct, hold out 3 and 4 Dec. Step 6's "two or more held-out days" is met without a new recording, for the two-venue pair; for OKX there is no earlier fit day.

**New recording: not started (recommendation).** Tokyo has 10 GB free and the owner said not to record there. Singapore has 11 GB free (84% used) and one three-venue day takes about 11 GB, so a recording there would fill the disk within a day. A multi-day recording needs disk first: a larger Singapore disk, or the owner's word to remove old run folders (deletions need it). Until then the four days above are the data.

**Hosts.** Tokyo: 8 CPUs, 31 GB RAM: the full-day and three-venue replays. Singapore: 2 CPUs, 3.8 GB RAM: fits on its own recording, one job at a time; a full three-venue session replay may not fit in its memory, so those run on Tokyo.

## 6. Already started

- Step 4 part 1 (the cost-calculator benchmark on a three-venue day, on the current commit): two replays of the 3 Dec day started on Tokyo at 21:24 UTC 6 Dec in a new folder, frozen `git archive` of 88deb99 / 2b75d78, hashes checked. Arms: 1 SOL and 735 SOL clips. A three-venue day takes about 12 hours there. Wrapper: `out/integration/exec_benchmarks_7dec/tokyo_3v/run_3v.sh`.
- The VMs hold files, not a git checkout, so "check out the commit" is done as a `git archive` of the pushed commit with a sha256 list, as every earlier VM run.

## Gate

Table delivered. Gates green on this HEAD apart from the recorder timing tests under load, named above. No code changed.

## Added in this order

None (read-only). Files: this report and `STEP0_SWITCH_STATE.md`.
