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
