# Client proof order STEP 3: the three-venue replay (Binance, Bybit, OKX), and the testnet factory switch (step 5b)

3 Dec 2026. Owner's client proof order, relayed by the coordinator. The plan check (`out/integration/okx_phase2_plan/PHASE2_PLAN_CHECK.md`, Phase 3 rows P1-P4) named what was missing: OKX in `make_venues`, `DATED_TICKS` and the published rules, and an OKX maker queue. No strategy change.

**Rules followed:**
- Every new behaviour needs OKX in the run's venues, or a switch, which is OFF.
- Tests were written first, and a revert check was run.
- No keys, no orders, no push, no VM.
- **No three-venue P&L figure is evidence.** OKX's fee, latency and queue are ASSUMED.

## What was built

| Piece | Where | Rule |
|---|---|---|
| **OKX latency** | core `simulation/latency_model.py`: `OKX`, `OKX_LATENCY`, `OKX_LATENCY_SOURCES`, `preset_with_okx` | Kept apart from `LATENCY_PRESETS`, because a two-venue timing block is built from the whole preset. **Tokyo feed:** from K1 (about 9 ms p50). **Everything else is ASSUMED:** Singapore and neutral copy Binance's Tokyo-side figures. |
| **OKX fee tier** | core `fees.py`: `FEE_TIERS["okx_perp_regular"]` | Maker 2.0, taker 5.0 bps. ASSUMED: no OKX account rate has been read. |
| **OKX venue spec** | outer `new_backtest/config.py`: `make_venues(..., okx_fee_preset=None)`, `core_fee_specs(..., okx_tier=None)` | OKX is added only when its fee is given. Its book updates carry absolute sizes, as the OKX books channel does. Two venues: the same dict as before. |
| **Fee preset field** | outer `backtester.py`: `ArbBacktestConfig.okx_fee_preset` (None) | Config only; read from the profile's `fee_presets.okx`. |
| **OKX tick and lot** | outer `session_replay.py`: `venue_ticks`, `quantity_steps(venues)`; `config/instrument_rules_solusdt_perp.json` row `okx` | OKX's tick and lot come from the filed rules file, never typed in. A run with OKX is refused when the row is missing, and before 2026. **Filed 3 Dec:** tick 0.01, lot 0.01, minimum 0.01, ctVal 1. Source: OKX's public instruments endpoint, read 2 Dec ~19:29 UTC by the three-venue recorder wrapper (smoke run s4). Only the normalised values were saved, not the raw tickSz/lotSz/minSz/ctVal; the source line says so. The other venues' rows are unchanged. |
| **OKX timing** | `SessionReplay.__init__` | When OKX is a venue and the timing block lacks it, OKX's timelines are added, labelled `ASSUMED:okx_latency`. |
| **Fee requirement** | `SessionReplay.__init__` | A run with OKX needs `fee_presets.okx`; there is no default. |
| **Run notes** | `config_notes["three_venue"]` | Every OKX input is labelled: fee, latency, rules source, and the queue (ASSUMED, not calibrated on OKX). It also states what is not built. |
| **Manifest** | `quantity_step` | Values and sources are filtered to the run's venues, so a two-venue manifest is unchanged even once OKX is filed. |
| **Recording quality** | `RecordingQuality` (report only) | OKX's sequence rule: a delta's `prevSeqId` equals the last `seqId`. The rule label names OKX only when OKX is seen. |
| **OKX order types (bug fix)** | core `capabilities.py`: `_VENUE_ORDER_TYPE` adds OKX's `limit` / `market` | **Before:** every OKX route had no order type, and the router refused every OKX order (`order_type_unsupported`). That covered the simulator and the demo adapter alike. The 2 Dec demo drill sent its orders through the transport directly, so it never met this. |
| **Hidden books in the OMS (bug fix)** | core `oms.py`: `OMS.hidden_venues`; `session.py` sets it under `valid_pair` | The OMS's eligibility re-check now leaves out the books the strategy did not see. It does so with the same `exclude` the strategy already used (step 7). **Before:** a plan on OKX and Binance was refused because Bybit's book was still syncing. Under `every_venue` (every profile) the hook is not set. |
| **Hidden books in the strategy (bug fix)** | core `strategies/arb_strategy.py`: `evaluate`, `_close_pair_signal` | A venue hidden by `valid_pair` is absent from `books`. It now counts as not tradeable; **before, it raised KeyError**. With two venues both books are always present. |
| **Shadow routing with three venues (W7's finding)** | core `ems/config.py` (`hedge_venue_of` read with mode `shadow` too); `ems/layer.py` `_shadow_route(fixed=...)` and `route_venue`; `session.py` (the inputs provider is set with the map in shadow mode) | **Before:** with three venues `layer._routing` stayed None, and shadow wrote ZERO records, silently. A shadow session could not even start, because the map was read only in `fixed` mode. **Now:** each decision's fixed pair comes from the map (rest = the maker venue, hedge = map[maker]), and every venue is scored. Observe-only: the orders, fills and positions equal the fixed run's (test). Two venues: the single fixed pair, as before. |
| **Testnet factory switch (step 5b)** | core `testnet.py` `environment_testnet_adapters`; `config_schema.py`; outer `profiles.py` (switch note) | `operations.testnet_three_venues` (OFF) lifts the factory's own two refusals: more than two venues, and OKX by name. The session's step 8 start rules (`valid_pair`, explicit strategies, `hedge_venue_of`) and the key check still apply. Off or absent: refused as before. |

**How a three-venue replay runs (CLI):**
```
python -m new_backtest.batch_backtest session <profile> <out> --recording <dir> --date <day> --case <label> \
  --set 'venues=["bybit","binance","okx"]' --set fee_presets.okx=okx_perp_regular --set oms.book_gate_rule=valid_pair \
  --set 'execution.routing={"mode":"fixed","hedge_venue_of":{"BYBIT":"BINANCE"}}' --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP
```
The OKX row must be filed in the rules file first.

## Tests (`tests/test_session_replay.py::ThreeVenueReplay`, 7; `tests/test_capabilities.py::ThreeVenueOkxOrderTypes`, 1; `tests/test_okx_demo_k3.py::...three_venues_switch...`, 1)

| Test | Shows |
|---|---|
| two venues unchanged | No OKX in any preset. The two-venue fee rows, venues, ticks and lots are the same. |
| OKX needs its fee tier, its filed rules and a 2026 date | Each missing input is refused, never defaulted. |
| a Bybit maker fill by a print is hedged on OKX | Bybit 1.0 / OKX -1.0. The fill came from the print, and the hedge is an OKX IOC, FILLED. The notes, the OKX tick and the OKX timing source are labelled. |
| an OKX maker quote is filled only by an OKX print, hedged on Binance | **The OKX maker queue:** an OKX print fills the OKX quote. With no print, no fill (depth alone never fills). |
| an opportunity off the route map is refused before any order | **Finding** (below). |
| the recorded path takes OKX rows | Core events, BYBIT/BINANCE/OKX, through `run_recorded`: the same positions as the synthetic run. |
| the recording quality reads OKX prevSeqId | 2 deltas checked, 1 gap found. |
| shadow with three venues writes route records and trades as fixed | Route records for the maker quote and its hedge, each with the fixed pair (BYBIT, OKX). 0 provider errors. Orders, fills, positions and signals equal the fixed run's. Fixed mode writes no record. |
| the route map is read with shadow, still refused with dynamic_role | The config rule. |
| the filed OKX row is OKX's public instruments read | Source and values. |
| OKX order types | LIMIT and MARKET on OKX, on the simulator and the demo adapter. Bybit and Binance unchanged. |
| testnet three-venue switch | Off: refused as before. On: the factory goes on to its key check, which names OKX. |

**Results:**
- **Revert check:** the 8 replay and capability tests on the committed HEAD: **8/8 fail** (`gates/revert_check.log`). The switch test failed before its build.
- **Related files:** 14 files, **619 passed, 1 failed**. The failure is the known timing test (`test_live_feed_a9 ... keeps_up_changes_nothing`), which fails under parallel load while the gate replay ran.
- **After the switch:** `test_okx_demo_k3`, `test_single_candidate` and `test_config_schema`: 75 passed.

## The recorded three-venue sample (the coordinator's 245 s cut, 3 Dec 06:04:35-06:08:41 UTC, parts 1500-1519)

Run with the CLI command above (v1_19, case `three_venue_sample_mechanics`; output in the scratchpad, not kept):
- **It completes.** 16,628 book and 27,611 trade events. Economics RECONCILED, 0 gate failures.
- **Recording quality, report only:** BYBIT 11,784, BINANCE 2,385 and OKX 2,456 deltas checked, **0 gaps on each**. OKX was checked by its own `prevSeqId` rule.
- **No snapshot of any venue falls inside the cut** (it starts mid-session), so no book becomes VALID. The strategy never evaluates: 0 signals, 0 orders. That is correct, and it shows nothing about trading.
- **For a trading recorded run,** a cut that includes the session's first parts (the subscription snapshots) is needed.
- **OKX sizes:** the recorded OKX book and trade quantities equal OKX's native sizes (contracts) x ctVal 1, i.e. SOL.

## Finding: the strategy does not read the route map

With three venues the strategy picks the hedge venue itself. Every pair is quoted at the edge it requires (placement `deep`, `conditional_edge`), so the pick depends on the event order, not on a price rule.

Under `execution.routing.hedge_venue_of` (step 5), an opportunity whose hedge venue is not the mapped one is refused at dispatch (ROUTE_NOT_MAPPED, the owner's step 5 rule).

**Example:** with Bybit mapped to Binance, one synthetic stream gave 238 opportunities, all Bybit -> OKX, all refused, and no order.

So a fixed-route three-venue session trades only when the strategy happens to pick the mapped pair. **Making the strategy read the route map is a strategy change, so it is not made here.** The owner decides it.

## Gates

On a frozen copy of the working tree (`gates/tree_frozen_at.txt`):
- **What the copy holds:** this batch, plus the 5a session's TEST lifecycle code: `replay_routing_mode_check` (committed in outer 93124c1) and the uncommitted TEST constant in core `config.py`. Both are OFF for every registered profile.
- **v1_18 3-hour identity** vs `identity_baselines_3dec`: **26/26 identical** (`gates/runs/compare.log`).
- **G0: PASS**, 31 pass / 0 fail (`gates/g0_hashes.txt`).
- **Touched tests on the staged trees** (18 files): **791 passed, 0 failed.** Two failures seen first came from the 5a session's then-uncommitted `perp_perp_test_routing_dynamic_role.yaml` in the working `profiles/`. Without it, both pass. The YAML was since committed in outer a8e5686, so the two tests now fail on that commit, not on this batch:
  - `test_session_replay.py::W12B_A_MeasuredTokyoPreset::test_the_timing_block_labels_each_timeline`: the list of profiles allowed `tokyo_host_measured`.
  - `test_core_accounting.py::SessionRuntimeSwitch`: the list of session-runtime profiles.
- **Full suite (-n 8, the working tree while the gates ran):** 4,784 passed, 99 failed, 1 error. None comes from this batch:
  - **92 in `tests/platform_kit/`:** `ModuleNotFoundError: hft_platform_kit._ems`, a native build missing on this Mac. That kit is out of scope and not touched here.
  - **The other 4** (`test_safe_config` and `test_profile_config` "core never imports the backtester", two `test_live_feed_a9`) pass when rerun serially on the committed HEAD: 17 passed. They time out under parallel load.
- **Not run:** G1 and G3 (owner rule).

## Open

- **The raw OKX instruments row** (tickSz, lotSz, minSz, ctVal as OKX returns them) was not saved. The filed values are the recorder's normalised ones. One public GET from the VM would file the raw row; that needs the owner's yes.
- **A cut with the session's first parts,** for a recorded three-venue run that trades.
- **The strategy and the route map** (the finding above): an owner decision.
- **Not built:**
  - split and dynamic_role in a replay. The 5a session's TEST lifecycle covers that.
  - a per-venue regime sample (`lifecycle_report` reads the first maker venue only).
  - OKX latency figures beyond K1's Tokyo feed.
