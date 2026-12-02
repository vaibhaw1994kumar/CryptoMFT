# OKX phase 2, step 0: more than two strategy venues refused at start (2 Dec)

- **Owner:** "Let's start building Okx as well". The three K3B answers were approved, and the plan check (`out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md` section 3) puts this step first, on its own.
- **Built:**
  - core `session.py`: `PHASE2_NOT_COMPLETE`, refused in `TradingSession.__init__` right after the `hedge_venues` refusal, when `strategy.venues` has more than two venues;
  - core `testnet.py`: the same refusal in `environment_testnet_adapters`, before any request and before the OKX-by-name refusal.
  - **It never fires with two venues.** It is lifted in step 8, with the owner's yes.
- **Tests** (`tests/test_okx_demo_k3.py::Phase2Step0MoreThanTwoVenuesRefused`, 2):
  - before the build: 2/2 failed; after: pass; revert check: 2/2 fail (`tests_before_build.log`, `revert_check.log`);
  - the whole OKX test file: 36 passed;
  - no existing test builds a three-venue session (checked by search).
- **Related test files:** 19 files, 660 passed and 1 failed. The failure was `test_live_feed_a9.py::ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing`, the known timing test under parallel load; it passes alone (`timing_rerun_alone.log`).
- **Gates** (frozen copy, `gates/`): v1_18 3-hour identity **26/26**, G0 **PASS 31/31**. G1 and G3 deferred (owner).
