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

## dynamic_role on the full recording, two venues (VM Tokyo, 3-4 Dec)
- **Run:** `perp_perp_test_routing_dynamic_role` on all of rec3v filtered to BYBIT,BINANCE (`--recording-venues BYBIT,BINANCE --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP --date 2026-12-03 --dataset none`), frozen code outer b488739 / core 6614e7f, nice 10. It started after the capture and testnet processes exited (19:23 UTC 3 Dec) and ended 04:49 UTC 4 Dec, rc 0, wall 33,838 s. Disk free 11 GB before, 7.6 GB after; other sessions' runs were also writing.
- **Wrapper:** `run_dyn.py` (observation only) writes every `DYNAMIC_ROUTE_DECISION` ledger row; the replay itself writes only their count. Files: `vm_dyn2v_rec3v/` (run log and stderr, manifest, economics gate, pair economics, `dynamic_route_decisions.jsonl`, `decision_counts.json`).
- **Counts:**
  - 57 signals, 57 `DYNAMIC_ROUTE_DECISION` rows (one per opportunity), 57 `ROUTE_ELIGIBILITY`; all 57 are inside the accepted window (3 Dec 00:00-17:57:24 UTC; first 05:30:03, last 17:54:32). None in the 2 Dec warm-up.
  - Every decision: ROUTE, reason DYNAMIC_CHOICE, chosen BYBIT -> BINANCE, which is also `best` and the fixed pair. Fallbacks 0, NO_ROUTE 0, chosen differs from fixed 0.
  - 103 orders, 42 fills (21 maker, 21 hedge); positions at end BYBIT +1.1 / BINANCE -1.1 (hedged).
  - The layer's `route_decisions` count is 78, which equals `CHILD_DISPATCH_STARTED` (57 maker + 21 hedge children); the ledger's 57 is per opportunity.
- **What this shows:** the dynamic_role path runs on a full day of real data, writes one decision per opportunity, and trades on the route it records. With two venues the only other route is BINANCE -> BYBIT. On the configured fees that route costs 3.2 bps before slippage against 2.7 bps for the fixed route, so the fixed route wins unless Binance's book walk for 1 SOL is at least 0.5 bps worse than Bybit's. That never happened on this day. A dynamic choice that DIFFERS from the fixed route, and the fallback, are **not exercised on data**; they stay proven only on hand inputs (claim i.b).
- **P&L (EXPLORATORY; TEST profile = v1_19 as at b488739, before the sprint 2b re-pin; 1 SOL; fees binance_perp_vip9 / bybit_perp_vip5 ASSUMED; funding NOT included):** pair net +0.395 USDT over 21 fully hedged maker fills (mean 4.69 bps). Economics gate FAIL on missing funding data only (BINANCE/BYBIT rates for the two 3 Dec settlements). Not a routing result: the route equals the fixed one.

## Three venues on the full recording: split and dynamic_role (VM Tokyo, 3-4 Dec)
- **Runs** (`~/cmft_cp5a_3v_20261204`, frozen outer 73e9627 / core b8d5b57, nice 10, in parallel; all of rec3v, `--date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP`). Both use `run_obs.py`, which writes the DYNAMIC_ROUTE_DECISION, HEDGE_SPLIT and ROUTE_NOT_MAPPED* ledger rows to `routing_events.jsonl`; it is observation only.
  - split: `perp_perp_test_routing_split`. rc 0 at 05:19 UTC 4 Dec, wall 35,637 s.
  - dyn3v: `perp_perp_test_routing_dynamic_role` with the three-venue keys as overrides (case `dyn_role_three_venues`: venues, okx fee, valid_pair, `hedge_venue_of {BYBIT: BINANCE}`). rc 0 at 05:42 UTC, wall 37,011 s.
  - Both TEST profiles predate the sprint 2b re-pin, so they do not carry its six switches.
- Files: `vm_3v_rec3v/` (logs, start script, `run_obs.py`, per run: manifest, economics gate, pair economics, `routing_events.jsonl`).

| | split | dynamic_role, three venues | fixed (from 5a ii, same data) |
|---|---|---|---|
| Signals / orders / fills | 33 / 60 / 26 | 50 / 88 / 44 | 50 / 88 / 44 |
| Route rows (all inside the accepted window; 2 Dec warm-up 0) | 10 HEDGE_SPLIT | 50 DYNAMIC_ROUTE_DECISION | n/a |
| ROUTE_NOT_MAPPED_WAIVED | 0 | 0 | 0 |
| Positions at end | BYBIT +1.0 / BINANCE -1.0 (net flat) | flat | flat |
| Pair net, USDT (EXPLORATORY) | +0.1649 (13 pairs, 5.08 bps) | +0.2967 (22, 4.48 bps) | +0.2967 (22, 4.48 bps) |

- **dynamic_role over three venues:**
  - All 50 decisions are ROUTE / DYNAMIC_CHOICE on BYBIT -> BINANCE, which is both best and fixed. 0 fallbacks.
  - It trades exactly like fixed. Orders, signals, intent journal, pair ledger and economic events are byte-identical; fills and decision events differ only in `ledger_event_id` (the ledger sequence moves by the 50 extra rows). See `../shadow_vs_fixed/identity_hashes.txt`.
  - The layer counted 8 `candidate_revalidation_breached` and 4 `candidate_revalidation_passed` (two venues: 7 and 6). This is the Phase 3 D1 reservation check at an intent's first fill (`ems/layer.py` `note_filled`): it rechecks the chosen venue's candidate reservation against the limits and releases the other venues' holds. It is a count only. It does not feed `route_fallback` and changes no decision, so it does not contradict "0 fallbacks". Why it found a breach is NOT TRACED.
- **split:**
  - 13 maker fills on Bybit. 10 opening fills were split: every HEDGE_SPLIT has pieces {BINANCE: all}, reason ONE_VENUE, nothing unplaced, nothing excluded (4 x 0.1, 3 x 0.2, 3 x 1.0 SOL). Binance's touch after its 1.7 bps taker fee always beat OKX's after the ASSUMED 5.0 bps, so OKX never got a piece.
  - The 3 closing SELL fills (09:24:24, 13:00:01, 16:05:32 UTC) were hedged on Binance without a split. This is consistent with D4 (`oms._hedge_register`: a closing quote's hedge stays on the fixed venue, reduce-only): they are the only Bybit SELL fills, and each reduces the Bybit position. The outputs carry no close marker to confirm it.
  - The layer counted 1 `split_hedge_reservation_refusals` (also 1 LAYER_RISK_REFUSED safety event); no split hold was open at the end.
  - The split run trades less than fixed (33 vs 50 signals). Its profile also differs in `arb.close_reservation` off and dust carry off, and the split reservation holds both hedge venues. **Which of these causes the difference is NOT TRACED.**
- **Not exercised on data:** a piece on OKX, a split across two venues, a retry or an unwind after a failed piece, an off-map pair. These are covered only by the hand-worked example (claim i.c) and the unit test.
- **P&L label:** EXPLORATORY. TEST profiles at 1 SOL, 3 Dec only; fees bybit_perp_vip5 / binance_perp_vip9 / okx_perp_regular, all ASSUMED; funding NOT included. Economics gate FAIL in both on missing funding data only. Not a routing result.
