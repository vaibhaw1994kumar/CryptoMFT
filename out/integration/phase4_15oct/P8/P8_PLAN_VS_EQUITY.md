# Phase 4 P8: plan P&L against equity P&L, the parts and a tolerance (report only, 3 Dec 2026)

**What this is.**
- The mapping (`PHASE4_15OCT_MAPPING.md`) asks P8 to report the parts of the difference on existing run dirs (funding, fees, open mark, rounding) and to propose a tolerance of the form a + b × notional.
- **Report only:** no code changed and no run made.
- Code read at core `1b7536e`.
- Script: `scripts/p8_collect.py`. Output: `scripts/p8_rows.json` (one row per run) and `scripts/p8_collect.out`.

## The check today

`economics.reconcile` (`economics.py:631-650`):
- `difference = plan_net_pnl - (total_equity_pnl - carry)`. The carry is funding, borrow, liquidation, out-of-plan fees and transfer fees, so these are already taken out.
- It passes when `abs(difference) <= plan_tolerance`, and `plan_tolerance` defaults to `Decimal("1")`: **a fixed 1 USDT.**
- `plan_net_pnl` comes from `plan_total(session.oms.plans.values(), "net_pnl")` (`runner.py:184`).

**How a plan values itself** (`oms.py:1240-1282`):
- `net_pnl = gross_pnl + residual_mark_value - inherited_value - fees - unwind_cost`.
- `residual_mark_value = raw_residual × _residual_mark_price(plan)`. Here `raw_residual` is the plan's **net** quantity across venues, and the mark is **the average of the mids of every valid book** (`oms.py:1273-1282`).
- So a hedged pair (long on one venue, short on the other: net 0) has **no mark term at all** in the plan.

**How equity values the same position:** each venue's position at **that venue's own** mid.

**The difference therefore has an exact form, by reading** (rounding aside):

  `plan − equity = −Σ_v q_v × (mid_v − mean_mid)`, plus whatever the mids moved between the plan's last update and the end of the run.

- For a pair held open at the end (+Q on Bybit, −Q on Binance), this is −Q × (mid_Bybit − mid_Binance): **the closing cross-venue basis times the open hedged size.**
- It does not grow with traded notional.

## What the saved runs show (122 runs under `out/integration`, `snap*` excluded)

- **Every run passes** the 1 USDT check. 99 have a difference of exactly 0; 23 do not.
- **The difference follows the position open at the end:**

| | Flat at the end | Positions open at the end |
|---|---|---|
| difference = 0 | 98 | 1 (`a2_parity/vm_case_edge_m2_proc195/replay`, 2.8 SOL gross, net 0: not traced) |
| difference ≠ 0 | 1 (`paper_live/run2/d7d-run2/paper`, 0.02; its fills file was not found by the script, so its positions are unknown: not traced) | 22 |

- **The non-zero values:**

| Runs | Open at the end (per side) | Difference (USDT) | Per open SOL |
|---|---|---|---|
| v118 full 29 Oct day (13 runs: phase3_build, followup_23nov, single_candidate, the 3 Dec re-pin "before") | 1.99-2.0 SOL (net 0.01) | 0.06215 | ≈ 0.031 |
| v118 after the 3 Dec re-pin, full day | 2.0 | 0.06 | 0.03 |
| C4 30 Oct 3 h, B-2 30 Oct 3 h (4 runs) | 2.0 | 0.06 | 0.03 |
| C4 30 Oct full day, on (with and without funding) | 2.0 | 0.04 | 0.02 |
| C4 30 Oct full day, off (with and without funding) | 1.0 | 0.02 | 0.02 |

- **Size of the basis:** at SOL ≈ 95-98, 0.02-0.03 USDT per SOL is about 2-3 bps, a plausible closing cross-venue basis.
- **Not proven to the cent:** the runs do not save the closing mids per venue, so the identity could not be checked exactly on these runs. It is consistent on all 22 open-position runs.
- **The other parts:** funding is outside the check by construction (it is in `carry`). Fees are inside both sides equally (`plan.fees` and `fees_at_fill_time`). The identity residual is 0 on every run. None of these explains any of the differences.

## Why a + b × notional is the wrong form

- Traded notional does not predict the difference. Zero-difference runs reach 495.7 USDT of notional, while 382 USDT runs show 0.06.
- The driver is the **size left open at the end × the closing basis.**
- **The real risk of the fixed 1 USDT is at size.** At the F02 20k rung (204 SOL per side), the same 3 bps closing basis would give about 204 × 0.03 ≈ 6 USDT and FAIL the check, with nothing wrong in the books. This is arithmetic from the observed basis, not a run. The 20k runs on disk (the F02 ladder's `phase2/f02/ladder/i_20k` and the 2b study's `sim_integrity_30nov/step4/study/vm/*_20k`) wrote no `economic_reconciliation.json`, so it could not be checked on them.

## Proposal (for the owner; nothing built)

1. **Make the basis term a named part of the check:**
   - compute `open_basis = Σ_v q_v × (mid_v − mean_mid)` at the run's end, from the same mids the equity uses;
   - compare `difference + open_basis` with the tolerance;
   - report `open_basis` beside it, with the venues' closing mids and the positions.
   - Where: `economics.reconcile` (an argument), with the value from the session at the end (`runner.py:184`, next to `plan_net_pnl`). Behind a switch, OFF; with it off the check is unchanged.
2. **Tolerance on what remains:**
   - a = 1e-6 USDT (Decimal rounding of the plan sums);
   - plus b × Σ_v |q_v| for the mid move between a plan's last update and the run end, with **b = one tick per SOL (0.01), ASSUMED**;
   - the fixed 1 USDT stays as the default while the switch is off.
3. **Alternative if no code is wanted:** keep the check and document the cause in the report text (`economics.py:648` already says "plans mark residuals at close-time mids"); but a 20k-rung run should then be expected to fail it.

## Not checked
- The two exceptions in the first table (`a2_parity/.../replay`: open but 0; `paper_live/run2`: positions unknown).
- The exact identity to the cent (the closing mids per venue are not saved in the run outputs).
- Runs on the VM, and runs older than these folders.
