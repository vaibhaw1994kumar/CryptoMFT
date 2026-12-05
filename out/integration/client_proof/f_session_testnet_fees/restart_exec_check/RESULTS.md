# Restart reconciliation: "execution for an unknown order" checked on every venue

4 Dec 2026. Found while explaining why the stage F 30-minute testnet session was blocked; the owner said "Yes, fix it here".

## The bug

- **Where:** core `oms.py`, `OMS.reconcile_account_after_restart`.
- **What went wrong:** the check that flags an execution for an order no plan knows (`execution_for_unknown_order`, which keeps the start-up gate closed) was meant to run once per venue snapshot. Core fd056d2 (23 Nov, "closed, unfilled stray is reported only") put its new loop between the per-venue loop and that check, so the check ended up inside the new loop:
  - it ran only for a venue that also had a closed, unfilled unknown order;
  - it read `snap`, which was left over from the loop before: the last venue's snapshot, filed under the wrong venue's name.
- **Effect:** with no closed unfilled stray anywhere, an execution for an unknown order did NOT close the gate, so new risk was admitted. With strays, executions could be missed or filed under the wrong venue.

## The fix

- The check gets its own `for name, snap in snapshots.items()` loop, one line added. The `RESTART_UNKNOWN_ORDER_REPORTED` ledger loop is unchanged.
- **The gate is now stricter (more fail-closed).** It does not change the stage F row: there, the drills' filled orders were already flagged as `unknown_venue_order`, which closed the gate.

## Tests

- New: `tests/test_restart_resilience.py::ExchangeSideRestartReconciliationTests::test_an_execution_for_an_unknown_order_holds_new_risk_on_its_own_venue_whatever_the_other_strays`. It has three cases:
  - an execution alone, with no stray;
  - an execution on BINANCE with a stray on BYBIT;
  - an execution on BYBIT with a stray on BINANCE.
- Each case checks that the gate is closed, that the problem is named once and under the right venue, that the stray is still reported only, and that the next quote is held.
- **Before the fix:** FAILED (the gate opened), see `tests_before_fix.log`.
- **After the fix:** `test_restart_resilience.py` + `test_paper_queue_sim.py`, 80 passed, see `tests_after_fix.log`.

## Gates

- **G0: PASS**, 31 pass / 0 fail (`gates/g0_hashes.txt`).
- **v1_18 3-hour identity: NOT RUN.** The owner said "accelerate, do what is necessary", so the replay was stopped part way through.
  - It cannot change. `reconcile_account_after_restart` is called only from `paper_live.py` (the start-up reconciliation of a live, paper or testnet session), and no replay path calls it.
  - The gate script is kept in `gates/run_gates.sh` if it is wanted later.
- **Not run:** G1, G3 (owner rule).

## Reuse note (owner rule of 5 Dec, added after the fix)

- **EXISTS:** core `oms.py` `OMS.reconcile_account_after_restart`, the one start-up reconciliation. Found from the `execution_for_unknown_order` problem in the stage F summary, then by grep. `paper_live.py` `_reconcile_after_restart` is its only caller.
- **CHANGE:** the existing check gets its own per-venue loop inside that function (one line).
- **NEW:** none in source. One test method in the existing `ExchangeSideRestartReconciliationTests`.

## Added in this order

- New files: none (this results folder only).
- New classes: none.
- New functions: none in source. One test method: `test_an_execution_for_an_unknown_order_holds_new_risk_on_its_own_venue_whatever_the_other_strays`, which pins the per-venue check.
