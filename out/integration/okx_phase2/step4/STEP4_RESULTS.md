# OKX phase 2, step 4: the cross-venue monitors over every venue pair (2 Dec; switches OFF)

- **Owner:** the Phase 2 build order (`out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md` section 3, step 4: R4, M3): new behaviour behind a switch, OFF, observe-only. Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).
- **Today:** with three venues both monitors are silently not built (`session.py` `_init_dislocation`: `len(venues) != 2`; `live_feed.py`: `CrossVenueMonitor(...) if len(venues) == 2 else None`).

## What was built
| Piece | Where | Rule |
|---|---|---|
| Dislocation episodes per pair | core `cross_venue.py` `DislocationPairs`; `dislocation_policy` key `pairs: every_pair` (validated; present in the policy only when set) | With three or more venues and the key set: one `DislocationMonitor` per venue pair (listed order), behind the one monitor's interface (observe, finish, on_derivative, open, report). Each pair sees only its own two books and marks. The report is keyed by pair. NOTIFY-ONLY. |
| Session | core `session.py` `_init_dislocation` | Builds `DislocationPairs` only with three or more venues and the key set; two venues: the one monitor, as before; three venues without the key: nothing, as before. |
| Feed monitor per pair | core `cross_venue.py` `cross_venue_monitors(...)`; `live_feed.py` setting `LiveFeedSettings.cross_venue_every_pair` (False) | Two venues: the one monitor, as before. Three or more with the setting on: one per pair, each logged the same way (CROSS_VENUE_DIVERGENCE / CONVERGED), and `cross_venue_pairs` in the feed report (present only when built). |

**Both are observe-only:** nothing reads an episode or a divergence. Three-venue sessions are still refused at start (step 0).

## Tests, written first (`tests/test_cross_venue.py::Phase2Step4EveryVenuePair`, 5)
- The policy key is absent by default (the policy unchanged), accepted as `every_pair`, refused otherwise.
- Three pairs in listed order. **An OKX 20 bp jump** for 5 s opens episodes on BYBIT-OKX and BINANCE-OKX and none on BYBIT-BINANCE.
- An OKX mark reaches only the OKX pairs.
- The session builds the pairs only with the key and three venues; two venues give the one monitor; three without the key give nothing.
- The feed builds one monitor per pair only with the setting; two venues are unchanged; the setting is off by default.
- **Before the build:** 5/5 failed (`tests_before_build.log`). **After:** the file, 23 passed. **Revert check:** 5/5 fail with the old files (`revert_check.log`).

## Related tests and gates (frozen copy `treeP2S4`)
- **Related test files** (66: cross-venue, dislocation, the live feed, the session, the replay): **1,666 passed**, 3 xfailed, **0 failed** (`related_tests.log`).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31** (`gates/`). G1 and G3 deferred (owner).

## Not done
- The live feed setting is not read from a profile yet (no three-venue paper or live session exists before step 8).
- **Backup:** `crypto_MFT_arb_platform/_backups/okx_p2_step4_20261202_225858/`.
