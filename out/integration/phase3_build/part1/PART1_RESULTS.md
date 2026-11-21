# Phase 3 Part 1: B4 shadow routing and B5 tests (21 Nov 2026)

EXPLORATORY. Core code; switch OFF in the core and in v1_18 (shadow goes ON in v1_18 with the route record file, Part 4, after its gates).

## Built
- `ems/config.py`: `execution.routing.mode` (`fixed` | `shadow`); `dynamic_role` refused (MAKER_MODEL_NOT_PERP_CALIBRATED), `split` refused (Part D); absent from the execution hash while fixed.
- `ems/layer.py`: `set_route_inputs_provider`, `_shadow_route` (called from `IntentObserver.route_venue` after the decision; the decision is unchanged), and a `routing` block in the layer report.
- `session.py`: `TradingSession.route_inputs` (B1 states and B2 costs from the session's own state), registered when the mode is shadow.
- `new_backtest/profiles.py`: switch row `execution.routing.mode`.
- Tests (`tests/test_phase3.py::B4B5ShadowRouting`, 4):
  - the mode key;
  - shadow changes nothing that trades, and every record verifies and reproduces;
  - a provider error is counted and never stops the run;
  - route inputs fail an invalid book and list what has no reader.

## DONE / NOT DONE
- B4 shadow mode: DONE (OFF in v1_18 until Part 4).
- B5:
  - DONE: an unhealthy venue is never chosen, a reproduced decision equals the recorded one, switch off is byte-identical, shadow gives the same orders, fills and positions.
  - NOT DONE: one action per market state with a reason code (the policy table).

## Gates (runs in `runs/`; each ran with other jobs at the same time, before the owner's one-job rule)
| Gate | Result |
|---|---|
| G1, full suite against 93 | UNCHANGED (93; 4,096 passed, +6: 2 environment-key tests and 4 Part 1 tests); `g1_serial.log`, `g1_compare.txt` |
| G3, v1_9 identity | 14/14 equal (`runs/compare_G3.json`) |
| Switch-off identity, full 29 Oct day | v1_18 with the Part 1 code (shadow off) = the item 6 run `single_candidate/item6/runs/v118`: 26/26 files equal (`runs/compare_v118_off_vs_item6.json`) |
| G0 | no profile changed (30/30 as after item 6) |

The suite run also covers the environment-key change (core 3979f40), which had only targeted tests before.

## ASSUMED
- None new. Not-evaluable eligibility checks are passed and listed, not assumed true.

## Switches left off
- `execution.routing.mode` shadow: OFF in v1_18 until the route record file (Part 4) is gated (21 Nov).
- `dynamic_role` and `split`: refused until Part D (owner decision 7, 21 Nov).

## Not run on this Mac
Shadow on live data (paper or production host): rung 8 of the ladder.
