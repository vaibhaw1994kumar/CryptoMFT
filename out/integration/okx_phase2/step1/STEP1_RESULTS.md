# OKX phase 2, step 1: the hedge venue named explicitly in the strategy (2 Dec)

- **Owner:** "Let's start building Okx as well" and the three K3B answers; the plan check (`out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md` section 3) puts this step second. Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).
- **The defect:** the maker-side filters found "the other book" as the first book that is not the maker's (`next(v for v in books if v != maker_venue)`). With two venues that is the hedge venue; with a third venue it could be any of them.
- **Built** (core `strategies/arb_strategy.py`):
  - `_hedge_of(maker_venue, books, hedge_venue)`: the named hedge venue when given, else the old "other book" lookup (two venues: unchanged);
  - `_dnq_skip`, `requote_target` and `quote_validity` take `hedge_venue`; the maker paths pass `hedge_venue=taker_venue`;
  - `ArbSessionStrategy._hedge_feed_of(plan, child)`: the feed of the plan's other leg (the opportunity's buy or sell venue); `quote_targets` and `quotes_to_withdraw` pass it;
  - `_stale_rule_book_ages_ms(..., hedge_feed=None)` reads the named hedge book.
  - **With two venues every lookup gives the same book as before** (the identity check below).
- **Tests** (`tests/test_phase3.py::Phase2Step1HedgeVenueExplicit`, 3; a third venue's book placed first so the old lookup picks the wrong one):
  - before the build: 3/3 failed (`tests_before_build.log`); after: pass; revert check: 3/3 fail (`revert_check.log`).
- **Related test files:** 673 passed, 1 skipped, 3 xfailed (`related_tests.log`).
- **Gates** (frozen copy, `gates/`): v1_18 3-hour identity **26/26**, G0 **PASS 31/31**. G1 and G3 deferred (owner).
- **Not done:** the session still refuses more than two strategy venues (step 0); that is lifted in step 8 with the owner's yes.
- **Backup:** `crypto_MFT_arb_platform/_backups/okx_p2_step1_20261202_202349/`.
