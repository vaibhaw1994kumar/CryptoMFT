# Client proof, step 5a: the router (status 4 Dec 2026)

**Label: mechanics only, inputs ASSUMED.** The pack may claim routing works mechanically on its inputs. It may NOT claim routing beats the fixed route.

| # | Claim | Status | Evidence |
|---|---|---|---|
| i | Given its inputs, the venue selector ranks every (rest, hedge) route over three venues correctly. That covers six ordered pairs and no self-pair, the eligibility checks, the cost total, the cheapest eligible route and the fixed route beside it. | **PROVEN** (on hand-made inputs) | `hand_worked/HAND_WORKED_EXAMPLE.md`; the code reproduces every hand number: `hand_worked/hand_worked_check.log`, 38/38 PASS |
| i.a | An ineligible venue is never chosen (out of message budget, feed not healthy). A check with no reader fails unless it is named as passed, and the record lists it. | **PROVEN** (same) | Examples 1b, 1c, 1d |
| i.b | Fallback: if the dynamic choice fails revalidation, the fixed route is used only when it is eligible now; otherwise new entries are blocked. | **PROVEN** (same) | Example 1c |
| i.c | Split hedge: the resting contract is never a hedge venue; pieces follow the cheapest venue after fees, within lot and minimum rules; one parent residual; correlated failures go to the unwind. | **PROVEN** (same; pure functions) | Example 2 |
| i.d | The route decision record is tamper-evident and reproduces its decision from its own inputs. | **PROVEN** (same) | Example 3 |
| ii | Shadow route vs fixed route, counted over the three-venue day | **BLOCKED** (core code; finding sent 3 Dec) | `crypto_stat_arb/session.py:421-424` sets the fixed pair and the shadow inputs provider only when the session has exactly two venues. With three venues `layer._routing` stays None and `ems/layer.py` `_shadow_route` returns at once: zero records, no error. Unblocking it is a core change (a fixed pair per decision from the K3B map), which waits for the core writer. When it runs, the summary reports records written, records dropped (ROUTE_RECORDS_MAX), route_record_errors, route_shadow_skipped_own_venue and the chain check, with "best differs" as a share of records written. |
| iii | dynamic_role and split hedge ON in a TEST profile on the replay | dynamic_role, two venues: **RUNS on a full day; every decision equals the fixed route** (a differing choice and the fallback are NOT exercised on data). split (three venues): **built; replay running** | dynamic_role: `test_lifecycle/RESULTS.md` and `test_lifecycle/vm_dyn2v_rec3v/`. On all of rec3v filtered to BYBIT,BINANCE (VM, frozen b488739/6614e7f), 57 decisions, all inside the accepted window, all ROUTE / DYNAMIC_CHOICE on BYBIT -> BINANCE = best = fixed; 0 fallbacks. On the configured fees the reverse route costs 0.5 bps more before slippage, which the book walk never made up. split: the owner's three-venue start rule (A) (core b38b8ef / outer 603de55) let a TEST profile start; `profiles/perp_perp_test_routing_split.yaml` (outer 73e9627, core b8d5b57) adds OKX, valid_pair, split over BINANCE + OKX with hedge_venue_of {BYBIT: BINANCE}, close_reservation off and dust carry off (labelled). The full-recording three-venue replays (split, and dynamic_role over three venues) are running on the VM. |
| x | Routing beats the fixed route | **NOT PROVEN, and not claimed** | See the scope note below |

## What (i) covers and does not cover
The check builds the cost rows itself, from the hand inputs. The hedge slippage uses the core `OrderBook.walk` with the formula copied from `session.route_inputs` for the check; it is not a second implementation. So (i) covers `rank_routes`, `route_fallback`, `split_hedge`, `settle_split_hedge` and the record chain on given inputs. It does NOT cover how a session builds those inputs (`session.route_inputs`). That builder is covered by the existing replay test `tests/test_phase3.py::B4B5ShadowRouting::test_route_inputs_fail_an_invalid_book_and_list_what_has_no_reader` (two venues, March 2024) and by the shadow replay tests in the same file.

## Scope of the score (applies to every routing number in this pack)
In a session, `session.route_inputs` fills three of the ten cost terms: the maker fee, the taker fee and the hedge-book walk for the size. The other seven are NOT_EVALUABLE and left out of the total:
- adverse selection, miss cost and latency drift;
- funding, capital, tail risk and residual risk.

`account_confirmed`, `position_mode_ok` and `margin_reserved` have no reader in a replay, so they are passed and listed in each record. A "best route differs from fixed" count in (ii) is therefore a count on fees plus depth only.

Existing tests rerun 3 Dec on current code: tests/test_venue_selector.py + tests/test_order_split.py 43 passed; tests/test_phase3.py::B4B5ShadowRouting 4 passed (two-venue shadow replay).
