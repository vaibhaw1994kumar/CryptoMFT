# A2 option 2: built behind a switch, OFF (1 Dec)

- **Owner's decision (1 Dec):** option 2, behind a new switch, OFF; v1_18 unchanged. "A2 first", before R1/R2.
- **Report before building:** `A2_PREBUILD_REPORT.md` (views that apply the rule, recorded depth, where trades are wired).
- **Status:** committed 1 Dec on the owner's "commit A2 when the gates pass" and "just accelerate" (G1 and G3 not run). Not pushed.
- **Before this batch, committed 1 Dec on "Yes, commit; A2 first"** (each gated on its own tree: G1 = baseline, G3 14/14, v1_18 26/26, G0):
  - the duplicates clean-up: outer `7431ff4`;
  - the OKX User-Agent: core `1c3463e`, outer `b529713`;
  - Part A: core `109944a`, outer `f5ce9d5`.

## The switch
`own_take_release`. It is absent in every profile, which means `reflected`, today's rule, bit for bit. Option 2 is `provably_gone`.
- **Where it is honoured:** the session runtime only. The old engine refuses it at startup, because it has no withheld-take rule.
- **An invalid value** is refused when the replay is built.
- **Profiles:** listed in the switch table as `LEGACY_COMPAT`.

## The rule (core `execution.py`, `DeterministicVenueAdapter`; execution walk only)
- **What we may take, per venue, side and price** = max(0, shown size − our outstanding take). Size above the shown level counts as new and adds on top.
- **Released only:**
  - by a trade **through** the price (`release_traded_through`). A sell print below a bid we took from, or a buy print above an ask we took from. It is wired in `QueueAwareVenueAdapter.feed_trade` and compared in the raw frame under Level 3, the same frame A1 put the takes in.
  - when the level shows **zero while a deeper level on the same side is still shown**: the level emptied (`_refresh_provably_gone`).
- **Not released:** a size drop, a trade at the price, a level leaving the captured window (zero with no deeper level shown), a snapshot, a resync after a gap. A snapshot or resync is only counted (`own_take_stats.kept_through_marker_change`).
- **Today's rule** (`_refresh_reflected`) is the old code, moved into a function. With the switch off, the code path is the same.
- **The decision books are unchanged.** Sizing, C3, the edge and the hedge cap still read public depth. Changing them is a separate item for the owner (the Option 2 session's OWN-1).

**Observe-only figure.** With the switch on, today's rule runs on its own copy of the takes. Every taker walk records:
- `filled` and `average_price` under option 2, which the run uses;
- `filled_today_rule` and `average_price_today_rule`, what today's rule would have left.

The replay writes these to `manifest.own_take_release`, with the release counters per venue, **only when the switch is on**. With it off, nothing is written.

## Tests (`tests/test_impact_model.py`, `OwnTakeProvablyGone`, 13 tests, fake books)
- **Before the build:** 7 of the 10 rule tests failed (`a2/a2_tests_before_build.log`). The other 3 pass under today's rule too, as expected:
  - a trade at the price;
  - a level that empties with a deeper level shown;
  - the switch-off case.
- **After the build:** 13/13 pass.
- **Revert check:** with the old core put back, the same 7 fail (`a2/a2_revert_check.log`).

| Case (bids 100.00 × 50 and 99.99 × 100; we sold 30 at 100.00) | Today | Option 2 |
|---|---|---|
| 100.00 then shows 50 | 20 | 20 |
| shows 80 | 50 | 50 |
| shows 40 | 20 | **10** |
| shows 20 | 20 | **0** |
| shows 5 | 5 | **0** |
| snapshot with the same 50 (B-2 default) | 50 | **20** |
| resync after a gap | 50 | **20** |
| sell print at 100.00 | 20 | 20 |
| sell print at 99.99 (through) | 20 | **50** |
| 100.00 shows 0 while 99.99 is shown, then 50 again | 50 | 50 (released when it emptied) |
| 100.00 is the deepest bid, shows 0, then 50 again | 50 | **20** (it left the window; not released) |

**Also tested:**
- the ask side mirrored: a buy print at the price releases nothing, a buy print through it releases;
- Level 3: a shifted print is compared in the raw frame;
- the observe-only row: option 2 fills 10 where today's rule would have filled 20;
- the profile key reaches every adapter, is off by default, and an invalid value is refused;
- a replay writes `own_take_release` only with the switch on (one hedge on the synthetic stream; the same fills under both rules there);
- the old engine's config has the field, defaulting to `reflected`.

## Gates (one set for the batch, frozen copy of this tree)
- **Ran:** the v1_18 3-hour switch-off identity is **26/26 equal** to `identity_baselines_28nov`, on a frozen copy of this tree. **G0 PASS 31/31.**
- **Not run: G1 (the full suite) and G3 (v1_9 full day).** The owner stopped them on 1 Dec ("these are unnecessary steps, just accelerate"). They were stopped by PID: G1 at about 20%, G3 about 10 minutes in. Neither is a result (`a2/gates/STOPPED_G1_G3.txt`).
- **Tests run instead, in the working tree:**
  - `OwnTakeProvablyGone` 13/13;
  - `tests/test_impact_model.py`, `test_queue_adapter.py`, `test_session_replay.py`, `test_profile_config.py`, `test_no_duplicate_definitions.py` and `test_execution_realism.py`: 275 passed, with 4 xfailed (the known ones).

The first attempt is in `a2/gates_aborted_incomplete_copy`. It was stopped by PID after about 20 s because the frozen copy lacked `src/crypto_stat_arb/data`, `runs` and `reports` (an rsync exclude). It is not a result.

## Files changed
- **Core:**
  - `execution.py`: the rule, the observe copy, `release_traded_through`, and `_walk` taking another set of takes;
  - `simulation/queue_adapter.py`: the `feed_trade` hook.
- **Outer:**
  - `new_backtest/session_replay.py`: the switch onto the adapters, a config note, and the manifest block when on;
  - `new_backtest/backtester.py`: the field, plus the refusal on the old engine;
  - `new_backtest/profiles.py`: the switch table entry;
  - `tests/test_impact_model.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/a2_option2_20261201_142811/`.

## Not done, and not checked
- **No run.** The headline run, with the observe-only figure, belongs to the option-2 sizing study, whose design is still open.
- **The 30 Oct recorded depth:** not read (VM only; it needs the owner's yes).
- **Whether Bybit sends size 0 for a level pushed out of its 50:** UNVERIFIED. The rule works either way.
- **Resting GTC orders of `DeterministicVenueAdapter`** (`on_book_update`) consume liquidity too, but are not recorded in the observe-only rows. On the arb path the queue adapter's maker executor handles resting quotes, so this path isn't used for v1_18's makers.
- **Option 4** (with tau) waits for tau fitted on real hedges, per the owner.
- **The decision path (OWN-1)** is not built and waits for the owner.
