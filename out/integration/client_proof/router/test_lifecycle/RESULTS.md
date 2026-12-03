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
