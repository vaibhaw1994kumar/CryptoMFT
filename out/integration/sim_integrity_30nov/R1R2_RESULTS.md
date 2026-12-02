# R1/R2: no unwind venue alarm and the kill-switch statement (built 2 Dec, switch OFF)

**Owner.**
- 30 Nov: "Approve R1 and R2; run the study as mechanics only". R3, a blind reduce-only order, is NOT approved.
- R1's alarm also trips the breaker's failed-unwind rule (owner decision, relayed earlier).
- Step 2 of the revised 2 Dec instructions; "Yes, start R1/R2" typed in this chat.
- Source: `out/integration/option2_tier1_holes_30nov/PART3_PLAN.md`, H04 case B, and the draft `test_drafts/test_draft_b06_h04.py`.

**Status:** committed 2 Dec on the owner's "Yes, commit R1/R2" (core `b979c93`). Not pushed.

## The gap (H04 case B, today, unchanged with the switch off)
- A hedge is held because its book is not valid, and **every** unwind venue is untradable.
- An unwind venue that is skipped `continue`s before the attempt counter (`oms.py` unwind loop), so:
  - no attempt is ever counted;
  - the unwind-exhausted alarm never fires;
  - the exposure stays open, with only the kill switch 30 s into the breach.

## The switch
- **Profile:** `oms.unwind_no_venue_alarm`. **Config:** `oms.residual.unwind_no_venue_alarm`. **Policy:** `ResidualPolicy.unwind_no_venue_alarm`, default **false**.
- When a profile does not set it, the key is absent from the raw config, so v1_18 and every other profile are unchanged.
- Listed in the profile switch table as `LEGACY_COMPAT`.

## What happens with the switch on
**R1: the alarm.**
- When every unwind venue of a plan (`hedge_venue_priority`) has been untradable (no book, or not tradable) for longer than `max_residual_age`, a persistent `UNWIND_NO_VENUE_ALARM` is raised.
- It is raised once per episode. An episode ends when any unwind venue is tradable again.
- **It carries:**
  - the confirmed exposure: the plan's residual in base, plus USDT at the last mid of a book that still shows both sides, or None with a note when no book does;
  - the possible exposure: the quantity still working in the plan's live orders;
  - the venues and their reasons;
  - the seconds since the maker fill, and the seconds without an unwind venue.
- **What it does:**
  - it is held in `unwind_exhausted_alarms`, so it blocks new risk exactly like the unwind-exhausted alarm, and the existing operator reset (`reset_unwind_exhausted_alarm`) clears it;
  - an operator reset is honoured for the rest of the episode;
  - the session feeds it to the breaker's failed-unwind rule (`trip_on_failed_unwind`; v1_18 sets it true, but the switch is off).
- **Counter:** `unwind_no_venue_alarms`.

**R2: at `kill_after`.**
- The kill switch trips (existing behaviour), and if every unwind venue is still untradable:
  - R1 is raised with it (`raised_by: kill_switch`) when its own 5 s were not yet up;
  - one `EXPOSURE_OPEN_NOT_FLATTENED` record states **"exposure open, not flattened"**, with the confirmed and possible exposure and the venues.
- The replay's `residual_at_end` carries it as `exposure_open_not_flattened` (the key appears only when it happened).

**Not built:** no order is sent while the venues are down. R3 is not approved.

## Timeline (scenario harness, v1_18's residual values)
| | Fill at 5 s |
|---|---|
| Residual deadline, unwinding starts, both venues skipped | 10 s |
| R1 `UNWIND_NO_VENUE_ALARM` | 15 s (5 s with no venue) |
| Kill switch + `EXPOSURE_OPEN_NOT_FLATTENED` | 40 s (30 s after the breach at 10 s) |
| A venue comes back | the unwind is sent and the pair goes flat; the alarm stays until an operator resets it |

## Tests, written first
- **Files:**
  - `tests/test_core_hedge_scenarios.py`: `H04EveryUnwindVenueDown` (5) and `UnwindNoVenueAlarmConfig` (1);
  - `tests/test_session_breaker.py`: `FedFromTheHedgeEvents::test_a_no_unwind_venue_alarm_trips_the_failed_unwind_rule`.
- **Before the build:** 7/7 failed (`r1r2/r1r2_tests_before_build.log`).
- **After the build:** both files pass, 170 tests.
- **Revert check:** with the old code put back, 7/7 fail (`r1r2/r1r2_revert_check.log`).

**The draft's characterisation test is kept as the switch-off test** (`test_switch_off_is_todays_behaviour`), run with the key absent and with false. It checks:
- no order is sent and no attempt is counted;
- no alarm and no statement;
- the kill switch trips at 30 s after the breach;
- the exposure is still open at 300 s.

**Also tested:**
- the alarm's figures and its once-per-episode rule;
- the operator reset;
- the kill raising R1 when R1 is not yet due (`kill_after` 2 s);
- a venue coming back closes the exposure;
- the profile key reaches the policy and is absent from v1_18's raw config;
- the breaker trips on the alarm only when its failed-unwind rule is on.

## Checks
- **Related test files:** 17 files (`test_oms*`, `test_session*`, `test_config*`, `test_profile*`, `test_fill_triggered*`, `test_core_*`, `test_residual*`, `test_unwind*`, `test_ems*`, `test_deep_dive*`, `test_no_duplicate*`). Result: 654 passed, 0 failed (`r1r2/r1r2_related_tests.log`).

- **Gates, frozen copy (`r1r2/gates`):**
  - **G1** (`-n 8`, run alone): the failure set **equals the 93 baseline, unchanged**; 4,445 passed, 15 xfailed (`g1_compare.txt`).
  - **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov`.
  - **G0:** **PASS 31/31.**
  - G3 not run (owner).

## Not done, and open
- **No replay run.** The path is checked on the OMS scenario harness and in a breaker unit test.
- **The side finding is unchanged:** in case B, `RESIDUAL_DETECTED` and `RESIDUAL_LIMIT_BREACH` are written twice per evaluation, and `RISK_REDUCING_STOP_OVERRIDE` after the kill.
- **The USDT figure** uses the last mid of a book that still shows both sides. A book in resync may have cleared its levels, in which case the figure is None and the note says so.
- **Turning the switch on in a profile** is the owner's call.

## Files changed
- **Core:**
  - `execution.py` (`ResidualPolicy.unwind_no_venue_alarm`);
  - `config.py` (parse, and the profile → raw config path);
  - `config_schema.py` (the key);
  - `oms.py` (`_unwind_venues_down`, `_exposure_figures`, `_raise_no_unwind_venue_alarm`, `_check_no_unwind_venue`, R2 in `_escalate_residual_breach`, the state);
  - `session.py` (breaker feed).
- **Outer:**
  - `new_backtest/profiles.py` (switch table);
  - `new_backtest/session_replay.py` (`residual_at_end`);
  - `tests/test_core_hedge_scenarios.py`;
  - `tests/test_session_breaker.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/r1r2_20261202_115827/`.
