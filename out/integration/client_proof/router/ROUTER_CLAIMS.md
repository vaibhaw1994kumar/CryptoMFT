# Client proof, step 5a: the router (status 4 Dec 2026)

**Label: mechanics only, inputs ASSUMED.** The pack may claim routing works mechanically on its inputs. It may NOT claim routing beats the fixed route.

| # | Claim | Status | Evidence |
|---|---|---|---|
| i | Given its inputs, the venue selector ranks every (rest, hedge) route over three venues correctly. That covers six ordered pairs and no self-pair, the eligibility checks, the cost total, the cheapest eligible route and the fixed route beside it. | **PROVEN** (on hand-made inputs) | `hand_worked/HAND_WORKED_EXAMPLE.md`; the code reproduces every hand number: `hand_worked/hand_worked_check.log`, 38/38 PASS |
| i.a | An ineligible venue is never chosen (out of message budget, feed not healthy). A check with no reader fails unless it is named as passed, and the record lists it. | **PROVEN** (same) | Examples 1b, 1c, 1d |
| i.b | Fallback: if the dynamic choice fails revalidation, the fixed route is used only when it is eligible now; otherwise new entries are blocked. | **PROVEN** (same) | Example 1c |
| i.c | Split hedge: the resting contract is never a hedge venue; pieces follow the cheapest venue after fees, within lot and minimum rules; one parent residual; correlated failures go to the unwind. | **PROVEN** (same; pure functions) | Example 2 |
| i.d | The route decision record is tamper-evident and reproduces its decision from its own inputs. | **PROVEN** (same) | Example 3 |
| ii | Shadow route vs fixed route, counted over the three-venue day | **RUNS; observe-only PASS; 3 of 72 records (4.2%) have best ≠ fixed, all when the fixed route was ineligible** | `shadow_vs_fixed/RESULTS.md`. v1_19 with three venues and map BYBIT→BINANCE on all of rec3v (VM, frozen 117ed56/5002516), fixed and shadow. The trading outputs are byte-identical; 72 records written, 0 dropped, 0 errors, chain verifies, all inside the accepted window. In the 3 differing records the fixed route is ineligible with `rest:BYBIT:INVENTORY_NOT_AVAILABLE` (no inventory room for a Bybit rest), and the best eligible route was BINANCE→BYBIT. When the fixed route was eligible (69) it was always cheapest on fees plus depth. Not a claim that any route earns more. |
| iii | dynamic_role and split hedge ON in a TEST profile on the replay | dynamic_role: **RUNS (two and three venues); every decision equals the fixed route**. split: **RUNS (three venues); every split piece went whole to BINANCE (ONE_VENUE); OKX never got a piece** | `test_lifecycle/RESULTS.md`, `test_lifecycle/vm_dyn2v_rec3v/`, `test_lifecycle/vm_3v_rec3v/`. dynamic_role: two venues 57 decisions, three venues 50; all ROUTE / DYNAMIC_CHOICE on BYBIT→BINANCE = best = fixed; 0 fallbacks (the layer's `candidate_revalidation_breached` counts are a reservation recheck at fill time, count only, not a route fallback). Over three venues it trades exactly like fixed (fills and decision events equal apart from ledger ids). split (`perp_perp_test_routing_split`, outer 73e9627 / core b8d5b57): 10 HEDGE_SPLIT rows, all ONE_VENUE {BINANCE}. Binance's touch after its 1.7 bps taker fee always beat OKX's after the ASSUMED 5.0. The 3 closing hedges stayed on Binance unsplit, consistent with D4 (a closing quote's hedge stays on the fixed venue). ROUTE_NOT_MAPPED_WAIVED 0 (the strategy never chose an off-map pair). A piece on OKX, a two-venue SPLIT, a retry and an unwind are proven only on hand inputs (i.c); an off-map pair (ROUTE_NOT_MAPPED_WAIVED) only in the unit test `SplitTestProfileReplay`. |
| x | Routing beats the fixed route | **NOT PROVEN, and not claimed** | See the scope note below |

## What (i) covers and does not cover
The check builds the cost rows itself, from the hand inputs. The hedge slippage uses the core `OrderBook.walk` with the formula copied from `session.route_inputs` for the check; it is not a second implementation. So (i) covers `rank_routes`, `route_fallback`, `split_hedge`, `settle_split_hedge` and the record chain on given inputs. It does NOT cover how a session builds those inputs (`session.route_inputs`). That builder is covered by the existing replay test `tests/test_phase3.py::B4B5ShadowRouting::test_route_inputs_fail_an_invalid_book_and_list_what_has_no_reader` (two venues, March 2024) and by the shadow replay tests in the same file.

## Scope of the score (applies to every routing number in this pack)
In a session, `session.route_inputs` fills three of the ten cost terms: the maker fee, the taker fee and the hedge-book walk for the size. The other seven are NOT_EVALUABLE and left out of the total:
- adverse selection, miss cost and latency drift;
- funding, capital, tail risk and residual risk.

`account_confirmed`, `position_mode_ok` and `margin_reserved` have no reader in a replay, so they are passed and listed in each record. A "best route differs from fixed" count in (ii) is therefore a count on fees plus depth only.

Existing tests rerun 3 Dec on current code: tests/test_venue_selector.py + tests/test_order_split.py 43 passed; tests/test_phase3.py::B4B5ShadowRouting 4 passed (two-venue shadow replay).
