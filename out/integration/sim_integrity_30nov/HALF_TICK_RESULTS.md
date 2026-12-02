# Half-tick rounding of the Level 3 shift (built 2 Dec)

**Owner.** "yes go ahead" and "Half-tick rounding: accepted as proposed" (2 Dec, coordinator chat). It was committed on its own, not with Part 3, because the owner asked in this chat.

**Status:** committed 2 Dec on the owner's "we should commit it too" (core `5890605`). Not pushed.

## The change (core `simulation/impact.py`, `ImpactOverlay.shift_ticks`)
- **Before:** Python's `round()` sent an exact half to the **even** tick: 0.5 → 0, 1.5 → 2, 2.5 → 2. The docstring promised only "half a tick or less rounds to zero".
- **Now:** one rule, **round half toward zero**, the same for buys and sells.
  - 0.5, 1.5 and 2.5 ticks give 0, 1 and 2;
  - −0.5, −1.5 and −2.5 give 0, −1 and −2;
  - 0.49 / 0.51 give 0 / 1, mirrored for sells.
  - A 1e-9 tick tolerance keeps a float-exact half a half.
- **Why toward zero:** it keeps the documented "half a tick or less is no shift" case. Rounding half away from zero would give the larger, more conservative shift; it was not chosen (the owner accepted toward zero).
- **Scope:** Level 3 is used only through `--impact`, so no profile run changes.

## Tests (`tests/test_impact_model.py::UnitsAndNames::test_level_three_exactly_half_a_tick_is_no_shift`)
- **Before the change:** it failed with `[0, 2, 2] != [0, 1, 2]` (`half_tick/tests_before_build.log`). That log doubles as the revert check: it is the old code.
- **After the change:** it passes.
- **Related files:** `test_impact_model`, `test_queue_adapter`, `test_session_replay` and `test_paper_queue_sim` give 300 passed plus the 4 known xfails (`half_tick/related_tests.log`).

## Gates (frozen copy: the tree with Step 4 committed plus this fix, `half_tick/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov`.
- **G0:** **PASS 31/31**.
- **Full gates (G1, G3): deferred to the end of all changes** (owner).

## Files
- **Core:** `simulation/impact.py`.
- **Outer:** `tests/test_impact_model.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/half_tick_20261202_130502/`.
