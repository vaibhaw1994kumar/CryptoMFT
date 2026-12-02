# OKX phase 2, step 5: fixed routing with N venues (2 Dec; OFF when the key is absent)

**Owner decisions (typed in the build chat, 2 Dec):**
- "Refuse at dispatch (Recommended)": an opportunity whose venues are not a mapped maker-to-hedge pair is refused before any order and recorded (ROUTE_NOT_MAPPED).
- "Refuse and alarm (Recommended)": a hedge child on another venue than its maker venue's mapped hedge venue is refused with an alert (ROUTE_HEDGE_MISMATCH). The residual is left to the normal unwind on the plan's own venues (step 2). Never re-routed.
- Gates: targeted tests, the v1_18 3-hour identity and G0; G1 and G3 deferred (owner).

**Today (T1):** the fixed pair is set only with two venues (`session.py`: `len(cfg.venues) == 2`); with three venues `layer._routing` stays None, silently.

## What was built
| Piece | Where | Rule |
|---|---|---|
| Config key | core `ems/config.py`: `execution.routing.hedge_venue_of` (maker venue -> hedge venue) | Fixed mode only; non-empty; names only; no venue hedging itself. In the execution hash only when set (`as_dict` writes `routing` then); absent = every profile unchanged. |
| Two venues | core `session.py` | The key must agree with today's pair (the first maker venue rests, the other hedges), else the session refuses to start. Nothing else changes: the same single fixed pair. |
| Three or more venues | core `session.py`, `ems/layer.py` `set_routing_map` | The session keeps the map; the layer routes a passive primary leg on its own venue (MAPPED_REST) and a hedge on its own venue (MAPPED_HEDGE). Every venue in the map must be a venue of the session, every key a maker venue. |
| Refuse at dispatch | core `session.py` `_dispatch` (FILL_TRIGGERED, fixed) | The opportunity's other leg must be the maker venue's mapped hedge venue; otherwise `ROUTE_NOT_MAPPED` (maker venue, hedge venue, mapped venue), counted `route_not_mapped`, no plan. |
| Refuse and alarm | core `ems/layer.py` `route_venue`; `oms.py` | A HEDGE child whose venue is not the mapped hedge venue of its plan's PRIMARY venue: the layer answers `REFUSED:ROUTE_HEDGE_MISMATCH:<mapped>` (counted, journaled); the OMS records `ROUTE_HEDGE_MISMATCH` with the alert context and rejects the child, **whatever the layer's route mode** (count included). |

**T7 (checked, no change needed):** `ems/layer.py` `note_filled` takes `intent.venues[0]` as the chosen venue on the first fill. A primary intent is opened with `venues=(c.venue,)`, one venue: the child's own (`plan_opened`). The child rests on the venue chosen before it was built, so the first fill is always on `intent.venues[0]`.

## Tests, written first (`tests/test_phase3.py::Phase2Step5MappedRouting`, 5)
- The config key is validated (self-map, non-string, list, empty and non-fixed mode refused) and in the hash only when set.
- Two venues: the key must agree with today's pair and changes nothing (the same `_routing`, no map); a venue the session does not trade is refused.
- An unmapped opportunity is refused at dispatch (`ROUTE_NOT_MAPPED` with the three venues, no plan); a mapped one goes through. The three-venue map is set after the start, test only, since step 0 refuses three venues at start.
- The layer routes by the map (MAPPED_REST, MAPPED_HEDGE) and refuses a hedge on another venue.
- The OMS in **count** mode: the maker fills, the hedge on Binance (mapped: OKX) is refused, `ROUTE_HEDGE_MISMATCH` is recorded once with the venues, the hedge child is REJECTED, and every child of the plan stays on the plan's own two venues.
- **Before the build:** 5/5 failed (`tests_before_build.log`); one fixture fix after it (the test opportunity needed the eligibility fingerprint, as the existing routing tests set it). **After:** 5/5. **Revert check:** 5/5 fail with the old files (`revert_check.log`).

## Related tests and gates (frozen copy `treeP2S5`)
- **Related test files** (70: the session, the execution config and layer, the OMS, the replay, routing): **2,003 passed**, 2 skipped, 13 xfailed, **0 failed** (`related_tests.log`).
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31** (`gates/`). G1 and G3 deferred (owner).

## Not done
- `hedge_venue_of` with the dynamic_role or split modes: refused (fixed mode only).
- **Backup:** `crypto_MFT_arb_platform/_backups/okx_p2_step5_20261202_231137/`.
