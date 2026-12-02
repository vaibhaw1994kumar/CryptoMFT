# OKX phase 2, step 3: the circuit breaker watches every venue (2 Dec); plus a fix to step 1

- **Owner:** "Let's start building Okx as well" and the K3B answers; the plan check (`out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md` section 3) makes step 3 required. Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).
- **Built:**
  - core `circuit_breaker.py`: `CircuitBreaker(config, *venues)` takes a venue tuple (`CircuitBreaker(cfg, ("BYBIT", "BINANCE", "OKX"))`) or, as before, two arguments; one connectivity monitor per venue, in order; fewer than two venues, or a venue twice, refused. `venue_a` / `venue_b` stay (the first two).
  - core `session.py`: the breaker is built over `tuple(cfg.venues)`; fewer than two venues refused ("the circuit breaker needs at least two venues"), replacing "watches one venue pair".
  - core `config.py`: `AppConfig.venues: tuple[str, ...]` (type only).
  - **Two venues: the same two monitors in the same order** (the identity check below). Three venues are still refused at session start (step 0) until step 8.
  - `new_backtest/backtester.py:779` keeps the two-argument call (still accepted).
- **Tests** (`tests/test_session_breaker.py::Phase2Step3BreakerOverEveryVenue`, 3: one monitor per venue in order and the old call unchanged; a third venue down is seen by the breaker; fewer than two or a repeat refused):
  - before the build: 3/3 failed (`tests_before_build.log`); after: pass; revert check: 3/3 fail (`revert_check.log`).
  - the breaker files (`test_session_breaker`, `test_r12_breaker`, `test_deep_dive_tasks`): 158 passed.

## The step 1 fix (found by step 3's related tests)
- **The defect (committed in step 1, core `82025d5`):** `ArbSessionStrategy._hedge_feed_of` read `plan.opportunity.buy_venue` unconditionally, and the callers always passed `hedge_venue=`. `tests/test_funding_term.py::CloseWithdrawExemption::test_the_validity_withdrawal` failed: its plan carries no venues and its stub `quote_validity` takes no keyword. Any strategy whose `quote_validity` / `requote_target` does not take `hedge_venue` would have failed the same way. Step 1's related-test set did not include that file.
  - First seen: `related_tests_before_step1_fix.log` (1 failed, 1,252 passed).
- **The fix** (core `strategies/arb_strategy.py`): `_hedge_feed_of` returns None when the plan does not name both venues (or the other venue has no feed); the callers then pass no `hedge_venue` and use the pre-step-1 lookup. A real plan always names both venues, so the session path is unchanged.
- **After:** `test_funding_term.py` + `test_phase3.py` 102 passed.

## Related tests and gates (steps 1 and 3 together, frozen copy `treeP2S3b`)
- **Related test files** (every file naming the breaker, the session, the config loader or the arb strategy): **2,008 passed**, 3 skipped, 8 xfailed, **0 failed** (`related_tests.log`).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31** (`gates_with_step1_fix/`).
- G1 and G3: deferred (owner).
- The first gate run (`gates/`, step 3 without the step 1 fix): identity **26/26**, G0 **PASS 31/31**.

## Backups
- `crypto_MFT_arb_platform/_backups/okx_p2_step3_20261202_202948/`, `_backups/okx_p2_step1_fix_20261202_204248/`.
