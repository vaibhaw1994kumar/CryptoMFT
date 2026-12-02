# The A2 refresh gap: withheld takes re-checked on every book event (built 2 Dec; `own_take_refresh` OFF)

**Owner.**
- "After this fix A2 gap" (relayed); then "commit it when done", typed in this chat.
- **Found by the OWN-1 work:** the adapter re-checks its withheld takes only when a taker walk or an availability read happens, never on a book event. The replay's book-update handler returns at once (`driver_fed`). So what a take becomes depends on WHEN the next walk happens:
  - under today's rule, a level going 50 → 20 → 50 between two of our orders keeps our take;
  - under `own_take_release: provably_gone`, a level that empties and refills is not released.
  - Draft tests: `option2_tier1_holes_30nov/test_drafts/test_draft_own1.py`.
- **Gates** (owner): targeted tests, the v1_18 3-hour identity and G0.

**Status:** committed 2 Dec on the owner's "commit it when done" (core `27570ac`). Not pushed.

## What was built
- **The switch:** `own_take_refresh: on_read | on_book_event`, a profile top-level key and `ArbBacktestConfig` field. `on_read` is the default in every profile, today's behaviour, bit-identical.
- **Core `execution.py`:**
  - `DeterministicVenueAdapter.refresh_on_book(book)` re-checks the withheld takes on `book` by the same rule a walk applies (`own_take_release`).
  - It does nothing under `on_read`, with `consume_liquidity` off, or when no take is outstanding on that instrument.
  - Counted and timed in `refresh_stats`.
- **Core `simulation/queue_adapter.py`:** the shared `SimulatedVenueFeeder.on_book` calls it on every book event, right after the event is applied, on the book the adapter walks (the raw copy under A5's one market state, else the core book). The replay and paper share this path.
- **Outer `session_replay.py`:**
  - validates the switch, sets it on the adapters, and adds a config note;
  - with the switch on, writes `manifest.own_take_refresh` with each venue's re-check count and seconds;
  - the paper setup refuses the switch, because it is not wired for paper in this build.
- **Outer `backtester.py`:** the field, plus a refusal on the old engine.
- **Outer `profiles.py`:** the switch table entry (`LEGACY_COMPAT`).

## Tests, written first (`tests/test_impact_model.py`: `OwnTakeRefreshOnBookEvent` 5, `OwnTakeRefreshReplay` 1, fake books)
- **Before the build:** 6/6 failed (`t0/t0_tests_before_build.log`).
- **After the build:** 6/6 pass.
- **Revert check:** with the old code put back, 6/6 fail (`t0/t0_revert_check.log`).

**What the tests cover:**
- **Today's rule, 50 → 20 → 50, no walk between the events:** under `on_book_event` the take is released at 20, so 50 is available after, as if a read had happened at 20. One re-check runs: after the take is released, nothing is left to re-check at 50.
- **`provably_gone`, 0 → 50, no walk between:** released at the emptying; 50 is available after.
- **`on_read`:** both cases keep the drafts' "no read" value, 20, and no re-check runs.
- **No take:** no re-check.
- **Refusals:** the old engine and an invalid value.
- **Replay:** off is identical to absent; on sets the adapters and writes the note.

**Also:**
- **The two drafts:** still pass (`t0/t0_drafts.log`).
- **Related test files:** 24 files, 1,013 passed plus the 4 known xfails (`t0/t0_related_tests.log`).

## Gates and measurements (frozen copy `treeT0`, `t0/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal**, wall time 162 s.
- **G0:** **PASS 31/31**.
- **Would this as the default change v1_18? On the evidence run, no; but that evidence is thin.**
  - **v1_18 3-hour window, switch on:** every decision file is equal to the baseline. Only `session_manifest.json` differs: the switch and the effective-settings hash. Wall time 163 s. But this window has no taker fill of ours, so **0 re-checks ran**, and it shows nothing either way.
  - **v1_9 full day of 29 Oct, switch on** (the G3 day, which has hedges), against `identity_baselines_28nov/g3_v19_1sol`: **all 14 decision files equal**, only the manifest differs. **17 re-checks on Binance, 45 µs in total**; 0 on Bybit. Wall time 1,022 s, against 1,005 s for the pre-push G3 off run: within run-to-run noise.
  - **So on these two windows the switch changed no order or fill.** No take was in a state where the re-check timing mattered. A day with more of our taker fills could differ. A v1_18 full day with the switch on was not run.
- **Hot-path cost:** about 2.6 µs per re-check (45 µs over 17 calls), run only while a take is outstanding. That is negligible against a 1,000 s replay.

## Not done, and open
- **Paper:** not wired; the paper setup refuses the switch.
- **Making it the default:** the owner's call. The measured windows give no difference, but they are thin.
- **G1 and G3** for this batch: deferred, per the owner.

## Files changed
- **Core:** `execution.py`, `simulation/queue_adapter.py`.
- **Outer:** `new_backtest/session_replay.py`, `new_backtest/backtester.py`, `new_backtest/profiles.py`, `tests/test_impact_model.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/t0_refresh_20261202_191432/`.
