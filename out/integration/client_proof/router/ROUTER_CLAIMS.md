# Client proof, step 5a: the router (status 3 Dec 2026)

**Label: mechanics only, inputs ASSUMED.** The pack may claim routing works mechanically on its inputs. It may NOT claim routing beats the fixed route.

| # | Claim | Status | Evidence |
|---|---|---|---|
| i | Given its inputs, the venue selector ranks every (rest, hedge) route over three venues correctly. That covers six ordered pairs and no self-pair, the eligibility checks, the cost total, the cheapest eligible route and the fixed route beside it. | **PROVEN** (on hand-made inputs) | `hand_worked/HAND_WORKED_EXAMPLE.md`; the code reproduces every hand number: `hand_worked/hand_worked_check.log`, 38/38 PASS |
| i.a | An ineligible venue is never chosen (out of message budget, feed not healthy). A check with no reader fails unless it is named as passed, and the record lists it. | **PROVEN** (same) | Examples 1b, 1c, 1d |
| i.b | Fallback: if the dynamic choice fails revalidation, the fixed route is used only when it is eligible now; otherwise new entries are blocked. | **PROVEN** (same) | Example 1c |
| i.c | Split hedge: the resting contract is never a hedge venue; pieces follow the cheapest venue after fees, within lot and minimum rules; one parent residual; correlated failures go to the unwind. | **PROVEN** (same; pure functions) | Example 2 |
| i.d | The route decision record is tamper-evident and reproduces its decision from its own inputs. | **PROVEN** (same) | Example 3 |
| ii | Shadow route vs fixed route, counted over the three-venue day | **BLOCKED** (core code; finding sent 3 Dec) | `crypto_stat_arb/session.py:421-424` sets the fixed pair and the shadow inputs provider only when the session has exactly two venues. With three venues `layer._routing` stays None and `ems/layer.py` `_shadow_route` returns at once: zero records, no error. Unblocking it is a core change (a fixed pair per decision from the K3B map), which waits for the core writer. When it runs, the summary reports records written, records dropped (ROUTE_RECORDS_MAX), route_record_errors, route_shadow_skipped_own_venue and the chain check, with "best differs" as a share of records written. |
| iii | dynamic_role and split hedge ON in a TEST profile on the replay | **PARTLY UNBLOCKED** (owner 3 Dec, decision (a)) | `new_backtest/session_replay.py` `replay_routing_mode_check`: a profile whose lifecycle is TEST may replay either mode, labelled `routing_test_mode` {mode, profile, lifecycle TEST, label "mechanics only, inputs ASSUMED"} in the run's result and manifest, and on stderr. Every other lifecycle (CANDIDATE, ARCHIVED, FROZEN_BASELINE, OUT_OF_SCOPE, UNREGISTERED) keeps both refusals; live sessions are not touched (`test_profile_lift/`). STILL NEEDED: (1) the TEST state and the test profile's entry in `config.PROFILE_LIFECYCLE` (core: waits for the core writer); (2) the test profile itself, after step 3's three-venue profile exists. It must turn arb.close_reservation off for split (`session_replay.py` refuses split with it) and carry execution.routing.maker_model_label for dynamic_role (`ems/config.py`). dynamic_role acts only under FILL_TRIGGERED dispatch (`session.py:849`). |
| x | Routing beats the fixed route | **NOT PROVEN, and not claimed** | See the scope note below |

## What (i) covers and does not cover
The check builds the cost rows itself, from the hand inputs. The hedge slippage uses the core `OrderBook.walk` with the formula copied from `session.route_inputs` for the check; it is not a second implementation. So (i) covers `rank_routes`, `route_fallback`, `split_hedge`, `settle_split_hedge` and the record chain on given inputs. It does NOT cover how a session builds those inputs (`session.route_inputs`). That builder is covered by the existing replay test `tests/test_phase3.py::B4B5ShadowRouting::test_route_inputs_fail_an_invalid_book_and_list_what_has_no_reader` (two venues, March 2024) and by the shadow replay tests in the same file.

## Scope of the score (applies to every routing number in this pack)
In a session, `session.route_inputs` fills three of the ten cost terms: the maker fee, the taker fee and the hedge-book walk for the size. The other seven are NOT_EVALUABLE and left out of the total:
- adverse selection, miss cost and latency drift;
- funding, capital, tail risk and residual risk.

`account_confirmed`, `position_mode_ok` and `margin_reserved` have no reader in a replay, so they are passed and listed in each record. A "best route differs from fixed" count in (ii) is therefore a count on fees plus depth only.

Existing tests rerun 3 Dec on current code: tests/test_venue_selector.py + tests/test_order_split.py 43 passed; tests/test_phase3.py::B4B5ShadowRouting 4 passed (two-venue shadow replay).
