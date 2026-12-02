# OKX phase 2, step 2: residual unwinds on the plan's own venues; cap and dust bound by the hedge venue (2 Dec)

- **Owner:** unwind only on the plan's own maker and hedge venues; keep the literal two-venue expressions; the cap and the dust bound read the plan's hedge venue by name; fix the `[names[-1], names[0]]` builder (plan check `out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md` section 3, step 2). Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).
- **Every change applies only with three or more venues. Two venues: the literal expressions, unchanged** (identity below). Three venues are still refused at session start (step 0) until step 8.

## What was built
| Piece | Where | Rule (three or more venues) |
|---|---|---|
| Unwind venues | core `oms.py` `_unwind_venues` | With more than two venues listed in `hedge_venue_priority`, a plan's residual is unwound only on its own two venues (the opportunity's buy and sell venues), in the configured order. No new position on a venue the plan never traded. Two or fewer listed: unchanged. |
| Residual cap per plan | core `oms.py` `_residual_cap` (read by `_residual_within_bound` and the residual events) | With a per-venue map: one lot of the plan's hedge venue by name (the venue of its HEDGE child). **A plan with no hedge child yet: the smaller of its own two venues' bounds (ASSUMED, the cautious side).** No map: the single `max_residual_base`, as before. |
| The map | core `execution.py` `ResidualPolicy.max_residual_base_by_venue` (empty by default); `config.py` loader; `config_schema.py` key `oms.residual.max_residual_base_by_venue` | Written by the builder only with three or more venues under `silent_carry_bound: below_one_lot`. The residual snapshot shows it only when set. |
| Profile builder | core `config.py` `raw_config_from_profile` | `hedge_venue_priority` lists every venue: the non-maker venues, then the maker venues (`arb.maker_venues`). **The single cap** (the risk engine's carried-residual check, and the fallback) **is the smallest hedge-venue lot (ASSUMED)**, with a note in the run notes. Two venues: `[names[-1], names[0]]` and the last venue's lot, unchanged. |
| Breaker dust bound | core `session.py` `_hedge_venue_lot` | The net is session-wide, so no single plan's hedge venue applies: **the smallest hedge-venue lot (ASSUMED)**. A net at or above it can still be sent on some hedge venue. Two venues: the first non-maker venue's lot, unchanged. |

**Owner check wanted:** the two ASSUMED values (the single session-wide cap and the dust bound, both the smallest hedge-venue lot; and the cap of a plan with no hedge child yet).

## Tests, written first (`tests/test_residual_exposure.py::Phase2Step2UnwindOnThePlansOwnVenues`, 5)
- A three-venue priority: a Bybit-OKX plan unwinds on (OKX, BYBIT), never BINANCE; the configured order is kept.
- Two-venue priorities (and one-venue and empty) are unchanged.
- The cap by the hedge venue: 0.05 is carried under an OKX hedge (lot 0.1) and unwound under a Binance hedge (lot 0.01); no hedge child gives the smaller own-venue lot; no map gives the single cap, and the snapshot has no map key.
- The dust bound: three venues give the smallest hedge lot; two venues are unchanged.
- The builder with three venues (an OKX fee tier patched in for the test only: there is no OKX tier in `fees.py` yet): every venue listed, non-makers first; the map; the single cap 0.01; the ASSUMED note; the policy read back. Two venues: unchanged, no map key.
- **Before the build:** 5/5 failed (`tests_before_build.log`). The "unchanged" test failed there only because the new policy field did not exist yet. One expectation of mine was wrong in that log: two venues with no maker venue give the first venue's lot (0.01), as today, not 0.1. I corrected the test, not the code.
- **After the build:** 12/12 in the file. **Revert check:** 5/5 fail with the old core files (`revert_check.log`).
- **Also needed:** the config schema refuses unknown keys, so the new key was added to `config_schema.py`.

## Related tests and gates
- **Related test files** (80 files naming the OMS, the residual policy, the config builder or loader, or the session): **2,251 passed**, 3 skipped, 13 xfailed, **0 failed** (`related_tests.log`).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31** (frozen copy `treeP2S2`, `gates/`). G1 and G3 deferred (owner).

## Not done
- No OKX fee tier in `fees.py`, so a real three-venue profile cannot be built yet (step 6 or Phase 4).
- The risk engine's carried-residual check (`risk.py`) keeps one global bound (the smallest hedge lot with three venues).

## Backup
- `crypto_MFT_arb_platform/_backups/okx_p2_step2_20261202_204351/`.
