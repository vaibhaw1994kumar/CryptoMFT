# (A) three-venue dynamic_role / split start rule, and STRESSED faults on the session path

4 Dec 2026. The coordinator's recommendations (A) and (STRESSED), relayed on the owner's "run it and show the results".

**Rules followed:**
- Every new behaviour is OFF by default.
- Tests were written first: 13 failing before the build, in `tests_before_build.log`.
- No keys, no orders, no push, no VM.
- **No stressed P&L figure here is evidence.** The smoke runs show mechanics only, and their fast-move threshold is ASSUMED.

## (A) The three-venue start rule

| Piece | Where | Rule |
|---|---|---|
| **The map under every mode** | core `ems/config.py` | `execution.routing.hedge_venue_of` is read under `fixed`, `shadow`, `dynamic_role` and `split`. It was `fixed`/`shadow` only, so a three-venue `dynamic_role` or `split` session was refused at start: step 8 needs the map, and the config refused it. |
| **Fallback pair per decision** | core `session.py` `_dynamic_route` | With three or more venues, the D2 fallback is this decision's pair from the map: rest = the profile's maker venue in the opportunity, hedge = map[it]. With two venues it is the fixed pair, as before. |
| **Waiver: TEST profiles only** | core `session.py` `_route_not_mapped` (one rule for both dispatch branches); `ems/layer.py` `route_map_waived` | Under `dynamic_role` or `split`, in a profile whose lifecycle is TEST (read from the core config's `profile:<name>` origin): an unmapped pair is counted as `ROUTE_NOT_MAPPED_WAIVED` (ledger, first 200) and dispatched, and a hedge off the map is counted (`route_hedge_mismatch_waived`) instead of refused. **Every other lifecycle keeps the step 5 refusals**, now under `dynamic_role` too (before, that mode never checked the map). Fixed and shadow are unchanged. |
| **Route decisions** | core `ems/layer.py` `decide_route` | With the map under `dynamic_role`/`split`, rest and hedge decisions keep their own venue (`DYNAMIC_*` / `SPLIT_HEDGE`), not `MAPPED_*`. Two venues: unchanged (the map is set only with three or more). |

**Tests:** `tests/test_session_replay.py::ThreeVenueDynamicAndSplitStart` (4).
- The map is read under all four modes.
- A three-venue TEST `dynamic_role` session starts and trades the strategy's own pair (Bybit → OKX) with the map {BYBIT: BINANCE}. ROUTE_NOT_MAPPED is 0, waived is > 0, the hedge mismatch is waived and never refused, and each DYNAMIC_ROUTE_DECISION carries the fallback pair (BYBIT, BINANCE).
- The same profile with any other lifecycle: ROUTE_NOT_MAPPED, no order.
- When the map names the opportunity's pair, nothing is waived and the fallback is that pair.

My step 3 test that pinned "refused with dynamic_role" was replaced by one that the pairs must differ. The coordinator's rule supersedes it.

**Not built:**
- The split TEST profile is W7's.
- Whether split's pieces use the map as anything more than the fallback: split's venues come from its own `split.hedge_venues` block.

## STRESSED: the perp stressed preset on the session path

**Before:** `--hedge-faults` refused `fast_move_reject_prob`, `ack_unknown_prob`, `disconnects` and `reject_prob_by_venue`. `latency_scale` was accepted and silently ignored. So the stressed preset could not run on the session path (finding: `sprint3_fault_presets_session_path_3dec.md`).

| Fault | Where | How it is simulated |
|---|---|---|
| `reject_prob_by_venue` | core `simulation/queue_adapter.py` | A passive order on that venue is REJECTED at arrival (per-order hash draw). Hedges and retries are hit only with `venue_reject_applies_to_hedges` (the stressed preset: False, so hedges carry `reject_prob` once). Reduce-only unwinds are never hit. |
| `fast_move_reject_prob` / `fast_move_bps` / `fast_move_window_s` | same; the feeder feeds `observe_mid` | The backtester's rule: abs(last mid - first mid in the window) / that mid >= bps, judged at the hedge's ARRIVAL (the backtester judges at the send). Hedges and retries only. **A probability without a threshold is refused.** |
| `ack_unknown_prob` (scope hedge / maker / both) | same | **Hedge:** the order executes at the venue and every report of it is lost. The OMS's own ack timeout and status query find it (the venue state is kept), so `unknown_resolve_s` is not used. **Passive:** the order rests and its ACK is lost; fills still report. |
| `disconnects` | same | Gateway outages from the **backtester's generator and seeds** (`seed + 15_485_863 + 7919*i`, i over all specs), so a seed gives the old engine's windows. A hedge into a window: the outage policy. A maker venue's window: the maker-outage path (blackhole only: entry lost, fill reports held to the reconnect). Windows are listed in the manifest. |
| `latency_scale` | core `simulation/timing.py` `TimelinesLatencyModel.latency_scale`; set by the replay | Multiplies the **entry and cancel** draws (the backtester's rule). Drawn first, so the draw stream is unchanged. Only under `--hedge-faults`, and refused without a timing block. |
| still refused | `session_replay.py` | `delay_prob`, `partial_prob`, `restart_s`. |

**The preset on the command:**
- `--hedge-faults stressed` merges the perp stressed preset's faults over the profile's `hedge_faults` block. The response policy stays the profile's.
- It is applied **before** `--set`, so `--set hedge_faults.X` still wins.
- The builder is core `fault_presets.perp_session_block`, with the outer glue in `profiles.apply_session_fault_preset`.
- `--hedge-faults` alone works as before.
- YAML `disconnects` (a list of dicts) and `reject_prob_by_venue` (a dict) are now parsed. No profile carries them today.

**realistic vs clean:**
- **By the perp preset's own definition, realistic injects no fault.** reject_prob is 0 (0 rejects in the natural testnet orders) and there are no disconnects (no rate information). Both are MEASURED_TESTNET_MAC.
- Its only other difference from clean is the ack-latency grid: testnet, from the Mac, x1. Clean has the same grid. On the session path latency is the profile's timing block.
- **So realistic equals clean on the session path, as the preset defines it.** `--hedge-faults realistic|clean` says so and refuses, rather than run a copy of the base fold.
- Making realistic differ would need a new measured input, which is an owner decision.

**The fast-move threshold:**
- `config/fast_move_thresholds.json` has only 2022-01-05 and 2022-01-13.
- For any 2026 day the stressed block leaves `fast_move_bps` out, with source "NOT_FILED". **The run is refused until `--set hedge_faults.fast_move_bps=X` gives a value.**
- No number from another day is used. A measured p99 of that day's Binance 1 s mid move is needed for each walk-forward day; that is open.

**Tests:**
- `StressedFaultsOnTheSessionPath` (6).
- `StressedPresetFromTheCommand` (3).
- `tests/test_latency_model.py::TimelinesLatencyScale` (1).

## Smoke runs (v1_19, the 29 Oct recording, first 60 min, frozen tree; mechanics only)

`out/integration/day1/run_day.py perp_perp_maker_taker_v1_19 ... --hedge-faults stressed --case ...`, on the frozen tree; outputs in the scratchpad, not kept.

| Run | Result |
|---|---|
| stressed, no `fast_move_bps` | **Refused at start:** "fast_move_reject_prob needs hedge_faults.fast_move_bps (... none is filed for this day)". As intended. |
| stressed, `--set hedge_faults.fast_move_bps=5.0` (ASSUMED, case `stressed_smoke_fastmove5bps_ASSUMED`), first 3 h | Completes; economics RECONCILED, 0 gate failures. The manifest carries the preset's faults and sources: reject_prob 0.0233 on hedges, Bybit passive 0.0303, latency_scale 5, ack_unknown 0.002, fast move p 0.5 at 5 bps, and disconnects 2/day on both venues. Disconnect windows listed: Bybit 2, Binance 4 (up to the run's last event). |
| base (no faults), first 3 h | 1 signal, 1 order (a Bybit quote, CANCELLED), 0 fills. |
| stressed vs base | **The same 1 signal, 1 order, 0 fills.** The one quote passed the 3% Bybit draw and no hedge was ever sent, so **no fault met an order in these 3 hours**. Only a walk-forward over full days (W8) can show the preset's effect. |

**First 60 min:** 0 signals in both runs. That run showed `disconnect_windows` empty, because windows were generated only when an order reached a gateway. **Fixed:** the manifest now lists every window up to the run's last event (gates re-run, `gates2/`).

## Gates

On a frozen copy of the working tree (`gates/tree_frozen_at.txt`):
- **v1_18 3-hour identity** vs `identity_baselines_3dec`: **26/26 identical**, twice:
  - the batch: `gates/`;
  - with the disconnect-window listing: `gates2/`.
- **G0: PASS**, 31/0, both times.
- **Touched tests** (37 files) on the frozen tree: **1,447 passed**. 10 failed or errored only because `scripts/` was not in the copy; those two files (`test_okx_demo_k3`, `test_audit_decision_a`) pass in place, 73 passed.
- **Not run:** G1, G3 (owner rule).
