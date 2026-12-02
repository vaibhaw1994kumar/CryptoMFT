# Tick grid switch `arb_ticks_from_dataset` (built 3 Dec, OFF): the strategy rounds with the run's dated grid

- **Owner:** "Yes, build the switch" (typed in the build chat, 3 Dec), on the verified finding (`out/integration/w12_findings_3dec/VERIFY_NOTES.md` section 1).
  - v1_18's `arb.venue_ticks` is the March-2024 grid (0.001); 2026 orders go out on 0.01.
  - The edge gate, the join/improve test and the S1 depth bucket are judged at a price that is never sent.
- **Built:**
  - Profile key `arb_ticks_from_dataset` (top level; `ArbBacktestConfig` field, default false; switch-table row).
  - On: `session_replay` builds the strategy from a COPY of `config.arb` whose `venue_ticks` are the run's dated ticks (the instruments' grid; 2026: 0.01). The run config is not changed. The manifest note names both grids and says the S1 table's depth buckets are then counted in these ticks.
  - Refused on the old engine and in paper (replay only, like the other session switches).
- **Not changed:** v1_18 (pinned; re-pinning or switching it on is the owner's decision).
- **Test, written first** (`tests/test_session_replay.py::TickGridFromTheDataset`): off keeps the profile's 0.001; on takes the dated 0.01; the run config stays untouched. It failed before the build (`tests_before_build.log`). Related tests: 25 passed (the W12 and tick classes).
- **Gates** (frozen copy `treeTick`, `gates/`): v1_18 3-hour identity **26/26** with the switch off; G0 **PASS 31/31**.

## Measurement: v1_18, 3-hour window, ON against OFF (`gates/runs/compare.log`, `compare_on_vs_off.json`)
- **Every decision file is equal:** the one signal (buy 100.42 / sell 100.47, net edge 1.032 bps) is the same, as are the orders, fills, ledger and pair economics. That signal was already on the 0.01 grid.
- **What differs** (besides the manifest, which records the switch): the S0 repricing controller's 3 holds change reason. Off: `hold_no_target_but_valid` (no target found on the 0.001 grid). On: `hold_inside_band` (a target inside the stickiness band). Both HOLD: nothing different is sent.
- **Reading:** thin evidence. The window has 1 signal and no fills, so it cannot show the effect on the edge gate. The design session counted 49 of 70 off-grid signals in `out/integration/v118/a1_v118`.
  - A day with fills is needed: `batch_backtest session perp_perp_maker_taker_v1_9 OUT --size 1 --gross 5 --recording <29 Oct> --date 2026-10-29 --dataset mar2024 --case tick_grid_on --set arb_ticks_from_dataset=true`, against `identity_baselines_28nov/g3_v19_1sol` (about 17 minutes), or the same with v1_18 on a full day.
- **Note:** the S1 adverse table was fitted on 0.001 ticks (depth buckets 1, 2, 4, 8 ticks). On the 0.01 grid a bucket means ten times the price distance. A refit on 2026 data (the recording input of W12 item F) is the clean follow-up.
- **Backup:** `crypto_MFT_arb_platform/_backups/tick_switch_20261203_005158/`.
