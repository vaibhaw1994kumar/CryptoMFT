# Client proof 5a: the TEST lifecycle and the dynamic_role TEST profile (3 Dec 2026)

**Label: mechanics only, inputs ASSUMED.**

## Built
- **Core `config.py`:**
  - the TEST lifecycle state, with a comment and the `profile_lifecycle` docstring;
  - the registry entry `perp_perp_test_routing_dynamic_role: TEST`.
  - A TEST profile is never the candidate. It never sends orders: `order_sending_lifecycle_problem` refuses it, as it refuses every lifecycle but CANDIDATE.
- **`profiles/perp_perp_test_routing_dynamic_role.yaml`:**
  - v1_19 with one change: `execution.routing` is `{mode: dynamic_role, maker_model_label: ASSUMED_SPOT_FIT_NOT_PERP_CALIBRATED}` instead of `{mode: shadow}`;
  - dispatch stays `fill_triggered`, as in v1_19;
  - v1_19 itself is unchanged.
- **The split TEST profile is not built.** A three-venue session in dynamic_role or split mode is refused at start: core `session.py` `n_venue_start_problems` needs `execution.routing.hedge_venue_of`, which `ems/config.py` accepts only in fixed or shadow mode. A split needs three venues, so it waits for the owner's design decision (sent to the coordinator 3 Dec). The draft is ready (`arb.close_reservation` false, `split.hedge_venues` BINANCE + OKX).

## Mechanics check: dynamic_role on two venues (the 4-minute three-venue sample)
- The input is the sample filtered to two venues: `--recording-venues BYBIT,BINANCE --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --date 2026-12-03 --dataset none`.
- The run starts and finishes, and the manifest carries `routing_test_mode` (`dyn2v_sample/session_manifest.json`, `stderr_label.txt`).
- The sample gave 0 signals, so no `DYNAMIC_ROUTE_DECISION` was exercised: the route decision itself is **NOT PROVEN** on data yet. It needs a longer window, from the full recording on the VM.

## Tests and gates
- Tests written first (`tests/test_single_candidate.py::TestLifecycleState`, 2): failed before (`../test_profile_lift/test_lifecycle_before_build.log`), pass after.
- Touched test files (single candidate, phase 3, profile config, wp7 profiles, paper queue sim): **176 passed** (`touched_tests.log`), rerun on the final file.
  - One failure on the first run was mine and is fixed: core files must not name `new_backtest`, and the comment did.
- Gates (`gates/`, frozen copy = outer 93124c1 + core 3884247 + config.py with the TEST state): v1_18 3-hour identity **26/26**, G0 **PASS 31/31**.
- G0 was rerun after adding the profile and its registry entry: PASS 31/31. The committed config.py differs from the gated copy only by the reworded comment and that one registry entry.
- Not run: full G1, G3 (owner rule of 1 Dec).

## The split TEST profile (4 Dec, after the owner's three-venue start rule (A), core b38b8ef)
- **Profile `perp_perp_test_routing_split`** (lifecycle TEST, core b8d5b57): v1_19 plus these labelled differences only:
  - venues bybit, binance, okx; `fee_presets.okx` okx_perp_regular (ASSUMED 2.0 / 5.0 bps); `oms.book_gate_rule` valid_pair; a margin section for okx (a copy of binance's, ASSUMED);
  - `execution.routing` split over BINANCE and OKX, with `hedge_venue_of {BYBIT: BINANCE}` as each decision's fallback pair;
  - `arb.close_reservation` false (split is refused with it, D4);
  - **forced, beyond the coordinator's list:** `hedge_faults.dust_carry` off, and its three dust-bound keys (`dust_max_notional_usdt`, `dust_max_age_s`, `dust_bound_rule`) commented out. The OMS refuses split with dust carry ("one switch at a time"), and the bound keys need dust carry.
- **Replay wiring (outer `session_replay.py`):** 93124c1 let a TEST profile past the replay's mode check, but the replay never handed the routing block to the OMS hedge policy, so the split venues were empty and the layer refused the start. The replay now passes it, as the paper path does, only for a TEST profile in split mode, with the same refusal of `arb.close_reservation`.
- **Core fix (`ems/layer.py`, report only):** the first split replay raised a KeyError in the layer report. A split hedge hold (key `<intent>:split_hedge@<venue>`) ends with its plan, and a plan still open at the end of data keeps it held; `leaked_reservations` read every held key as an intent id. It now skips those keys; the report adds `split_hedge_holds_open`. No decision reads it.
- **Tests (written first; `split_before_build.log`: 2 failed):** `tests/test_session_replay.py::SplitTestProfileReplay` (2). In its stream the strategy picks Bybit -> OKX (off the map: dispatched, `ROUTE_NOT_MAPPED_WAIVED` counted). The split rule puts the whole hedge on Binance (`HEDGE_SPLIT` pieces {BINANCE: 1.0}, reason ONE_VENUE): Binance's touch after its fee beats OKX's and holds the size. Positions Bybit +1.0 / Binance -1.0; no reservation leaked. Close reservation with split is still refused.
- **Touched tests:** 13 files, **645 passed** (`split_touched_tests.log`).
- **Gates** (`split_gates/`, frozen copy outer 603de55 + core b38b8ef + this batch): v1_18 3-hour identity **26/26**, G0 **PASS 31/31**. The frozen copy's `session_replay.py` also held another session's uncommitted `disconnect_windows` hunk (stressed faults, off in v1_18); the commit carries only this batch's hunk, and its tests were rerun on HEAD + this batch alone: 37 passed.
- Not run: full G1, G3 (owner rule).
