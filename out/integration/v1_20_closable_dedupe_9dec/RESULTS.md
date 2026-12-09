# v1_20: oms.unwind_leave_closable and oms.residual_events_on_change ON (owner, 9 Dec 2026: "yes turn both switches on in v1_20")

v1_20 is PINNED (7 Dec). The owner's message is the approved exception of GATES.md section 6 step 3. v1_21 and v1_22 are unchanged: the yes names v1_20.

Why: the Step 8b finding (7 Dec) and the Tokyo disk-guard stop (8 Dec). An unwind on Bybit (lot 0.1) can leave 0.01 SOL, below every venue's minimum, which no venue can close; the kill switch latches, and the session writes UNWIND_VENUE_SKIPPED / AVAILABLE and RESIDUAL_DETECTED rows at every evaluation (one Step 8a run's safety log reached 4.36 GB and filled Tokyo's disk).
- `oms.unwind_leave_closable` (core 3fc99ba, owner's option (a) of 7 Dec): an unwind that would leave a remainder no other unwind venue can close is lowered one lot at a time until it can. It acts on arbitrage residuals, not on flattens.
- `oms.residual_events_on_change` (owner 3 Dec, queue item 4): a RESIDUAL_* / UNWIND_VENUE_* row only when the plan state, the residual, the unwind attempts or the open unwind orders change; repeats are counted (`residual_events_suppressed`).

## Reuse note (written before any change)

- EXISTS:
  - Both switches are built, tested and OFF in every profile: `config.py` reads `oms.unwind_leave_closable` and `oms.residual_events_on_change` only when a profile sets them; `oms.OMS._unwind_leave_closable` and `OMS._residual_event`; tests in `tests/test_core_hedge_scenarios.py`. Registry rows in `new_backtest/profiles.py`. Found by grep of both names in `src/` and `tests/`.
  - `profiles/perp_perp_maker_taker_v1_20.yaml`, block `oms:`.
  - `tests/test_feed_health.py`: pins the exact set of keys where v1_21 differs from v1_20.
  - `out/integration/GATES.md` (v1_20 row and pin block) and `CLAUDE.md` (the candidate's switch list), updated whenever v1_20 changes.
  - Re-measure: `out/integration/day1/run_day.py`, as `v1_20_lot_floor_7dec` ran v1_20; the Step 8a wrapper `sor_ems_build_7dec/step8_tokyo/run_step8a.sh` for the arm that flooded.
- CHANGE:
  - v1_20 `oms.unwind_leave_closable: true`, `oms.residual_events_on_change: true`, and a header line.
  - The two switch notes in `profiles.py` name v1_20 (text only).
  - The test's expected difference set gains both keys, with assertions that v1_20 sets them and v1_21 does not.
  - GATES.md v1_20 sha256 (row and pin block) and CLAUDE.md candidate text.
- NEW: no source file, class or function. This results folder and its run wrappers (no logic).

## Built as noted (outer f23dffa, pushed)

- `profiles/perp_perp_maker_taker_v1_20.yaml`: `oms.unwind_leave_closable: true`, `oms.residual_events_on_change: true`, and a header line. sha256 ce1f11d9… → 53d9761c… v1_21 and v1_22 unchanged.
- `new_backtest/profiles.py`: both switch notes name v1_20 (text only).
- `tests/test_feed_health.py`: v1_21 against v1_20 now differs by the two keys too; v1_20 sets them and v1_21 does not.
- `tests/test_core_hedge_scenarios.py`: `test_the_key_reaches_the_policy_and_only_v1_20_sets_it` (was "no profile sets it"; it failed on the first gate pass, kept in `sor_ems_build_7dec/gates/v120cd_pass1_testfail/`).
- `out/integration/GATES.md` (v1_20 row and pin block) and `CLAUDE.md` (the candidate's list).

Gates (`sor_ems_build_7dec/gates/v120cd/`, tree = outer f9e39a1 / core e27b510 + this order's four files): 3,155 passed, 0 failed; v1_18 3-hour identity 26/26; `test_live_feed_a9.py` alone 33 passed; G0 PASS after the commit (`g0_after_commit.txt`; before it, the one FAIL was the uncommitted v1_20 against HEAD). G1 and G3 not run.

## Re-measure 1: the run that flooded the disk, with both switches (Mac, 9 Dec, EXPLORATORY)

Arm: the Step 8a "30 Oct stressed fixed" run (v1_22 TEST, TWAP parent USD 500k, first 180 minutes, stressed faults with the day's own fast-move threshold 5.28 bps), with `--set oms.unwind_leave_closable=true --set oms.residual_events_on_change=true`. On Tokyo on 8 Dec the same arm without the switches (core f5c69f7) had a 4.36 GB safety log when the disk guard stopped it; no "off" arm was run on the Mac (it would fill the disk).

| | Tokyo 8 Dec, switches off | Mac 9 Dec, both on |
|---|---|---|
| End | stopped by the disk guard (rc 143) | rc 0, economics RECONCILED, gate PASS |
| Safety log | 4.36 GB at the stop | **5.3 MB** for the whole run |
| UNWIND_VENUE_SKIPPED / AVAILABLE, RESIDUAL_DETECTED rows | about 388k / 388k / 194k in the first 300 MB | 2 / 1 / 37; 78 repeats suppressed |
| A residual no venue could close | 0.01 SOL, open from the unwind on | none: one unwind rounded to the closable size (0.21 SOL residual: Bybit 0.2 sent, 0.11 left for Binance), `UNWIND_ROUNDED_TO_CLOSABLE` 1 |
| Kill switch | latched (the 8b mechanism) | not latched |
| Longest stretch at one lot or more | | 2.0 s; open residual at the end: none (net 0.00024 SOL, below every lot) |
| Orders / fills | 356 / 596 at the stop | 900 / 1,544 |
| Equity (USDT) | −51.17 at the stop | −289.62 (fees −135.68) |

Also in the run, as before: the breaker tripped (55% hedge failures in the last 20 under the stressed preset); `sor.parent.breaker_hold` is off in v1_22, so the parent kept buying after the trip (4,399 SOL of maker fills from orders sent after it). 0 duplicate fill ids, 0 pairs closed beyond their quantity.

Not recorded: the parent's completion. This run did not go through the observer wrapper (`sor_desk_5dec/tokyo_part9/run_obs_ems.py`) that writes the PARENT_* rows to `routing_events.jsonl`; the ledger counts show PARENT_OPENED 1, PARENT_SLICE 63, PARENT_EXPIRED 1.
