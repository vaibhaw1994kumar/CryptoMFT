# v1_20 switch-on (owner 10 Dec: "switch on all of the functionalities which are required", then "Everything built" and "v1_20, re-pin")

**Status:** DONE 10 Dec. v1_20 RE-PINNED at 5545f5b0 (was bcf3e970). Gates passed (below). EXPLORATORY: simulated fills; v1_20, size 100 SOL, the first 180 minutes of 29 Oct and 30 Oct 2026; fees Bybit Supreme 0.00 / 3.00 bps and Binance VIP 9.

## Reuse note (written before the code)
- **EXISTS:**
  - Every switch below is already built and registered in `new_backtest/profiles.py` `SWITCHES`. Nothing new was built for the switch-on.
  - The classification of all 211 registry rows (scratch, read-only) found: 136 already on, 7 to turn on, 17 not applicable, 15 test or run only, 36 conflict or owner choice.
  - The cap-table loader `crypto_stat_arb/ems/layer.py` `load_dynamic_cap_table(spec, base_dir=None)` already takes a base folder. The flicker file in the same function already resolves from the platform root (`Path(__file__).resolve().parents[3]`).
- **CHANGE:**
  - `perp_perp_maker_taker_v1_20.yaml`, mirrored in the TEST profiles v1_21 and v1_22: the keys listed below, inserted into the existing blocks.
  - `ems/layer.py`: both cap-table calls (`execution.hedge.cost_table`, `execution.hedge.dynamic_table`) pass the platform root, so a relative `config/...` path no longer depends on the working folder. Found by the switch-on: `tests/test_order_split.py` starts a replay from `/` and failed. `Path` moved to the module imports.
  - Seven tests that said "set in no profile" or "v1_22 = v1_21 + margin flags" now say "on in v1_20, v1_21 and v1_22" (owner 10 Dec). Two refusal tests strip the new hedge keys from their base block first.
- **NEW:** none (no file, class or function in the code; this results file only).

## What was switched on (v1_20)
| Key | Value | Kind |
|---|---|---|
| `arb.cross_venue_skew_clock` | `exchange_corrected` | can change entries (in a replay an unmeasured venue clock offset counts 0) |
| `oms.unwind_no_venue_alarm` | true | can change decisions; makes the 7 Dec `incident_capture.rules.unwind_no_venue` live (it had nothing to watch) |
| `oms.order_identity` | true | can change decisions: the self-cross check before a taker order (built 10 Dec) |
| `oms.session_limits.margin_warning.resting_live_only`, `.beyond_tiers_reason` | true | can change the margin new-risk stop; the v1_22 SOR open items 5 and 6 |
| `operations.lot_residual_alarm_blocks` | true | can change decisions: HEDGE_LOT_RESIDUAL_ALARM holds new risk |
| `venue_state.dq_scan_cache` | true | no record or decision change (HOLE RULE COST proof, 3 Dec) |
| `venue_state.ofi_window_s` | 1.0 (ASSUMED, the Step 5 value) | observation only |
| `execution.hedge.depth_short_flag` | true | record only |
| `execution.hedge.full_book_cost` | record | record only; Step 13c: +7.15 ms median on the hedge path (owner accepted) |
| `execution.hedge.cost_estimate` + `cost_table` (the 13c table, sha256 4e3baf5f) | record | record only; Step 13c: +8.51 ms median (owner accepted) |
| `operations.alerts_outbound` | file | `<run_dir>/alerts.jsonl` only |
| `operations.fee_normaliser`, `economics_plan_tolerance`, `session_states`, `order_verdict_record`, `hedge_path_timing` | true | testnet snapshots, end-of-run check, record only |
| `markout_fill_price_denominator` | true | observation only |

## Left off, and why
- **Restart switches** (`sor.resume_after_restart`, `oms.restart_adopt_resting_orders`, `oms.restart_never_placed_after_s`):
  - The owner's rule is all three together, never one alone.
  - `sor.resume_after_restart` refuses every start without a plan store and a parent, and v1_20 runs no parent.
- **`operations.paper_events_from_recording`:**
  - It was in the first edit and then removed.
  - A v1_20 paper session without durable recorder files fails at finalize, as test GuardB shows. It stays in v1_21 (TEST), as set on 4 Dec.
- **`execution.hedge.plan_choice` shadow:** it needs an `execution.hedge.plan` block with no defaults (owner figures). Enforce is refused outside TEST profiles.
- **`execution.hedge.ioc_policy`:** it needs a `flicker_model` file that does not exist.
- **Owner decisions to keep off:**
  - `maker.level_creator_trade_only`, `do_not_quote`, `trace_rejects` and `arb.end_of_session_utc_s`.
  - `arb.block_on_toxic`, which failed holdout.
  - The through-print pair and `captured_depth_action refuse`.
  - `arb.stale_quote_rule`, measured 6 Dec with the verdict "leave it off".
  - `arb.funding_horizon` / `planned_holding_s`: "do not enable".
  - The undecided queue-model items, and `agent_flow` (synthetic flow).
- **Owner figures needed:**
  - `oms.cancel_owed_resends`.
  - `arb.max_net_base_hard`, `max_gross_long_base` / `max_gross_short_base` and `mark_inventory_venue`.
  - `operations.venue_max_size_from` (its dump folder is untracked).
  - `operations.alerts_outbound telegram` (keys).
- **Alternatives to a rule already on:**
  - `session_paper_processing_clock` (refused with `session_monotonic_clock`).
  - `execution.hedge.schedule` (refused with dust carry `next_hedge`).
  - The own-take release variants; `own_take_decisions` (its fix-A rerun is pending).
- **Test or run settings only:**
  - Fault injection, `timing.overrides_ms`, `oms.hedge_clock_venue_time`, `oms.order_purpose`, `sor.route_checks` and the absolute loss stop.
  - Their notes say "per run or in a TEST profile only". `hedge_clock_venue_time` has only an identity check (no hedge chain in its window).
  - The `equity_curve` keys: a paper session refuses them.
- **Not applicable to v1_20:** the desk parent (`sor.*`), three-venue routing, spot and old-engine keys.

## Gates
- **Targeted tests** (the 19 files that name v1_20, v1_21 or v1_22): the first run had 10 failures, all from the edit. Each was checked against the original profiles (65/65 pass there):
  - 7 were "set in no profile" and "v1_22 = v1_21 + margin flags" pins. Updated to the owner's 10 Dec choice.
  - 2 were real defects:
    - the cost table read from the working folder: fixed in `ems/layer.py`;
    - `paper_events_from_recording` failing a paper session without durable recorder files: removed from v1_20.
  - 1 was a refusal test whose base block now had the switch.
  - After the fixes: 65/65 pass.
- **Full suite outside `tests/platform_kit`:** 4,500 passed, 0 failed (3 skipped, 14 xfailed).
- **`tests/platform_kit`:** fails as before this change (`hft-platform-kit` not installed, native `_ems` not built on this Mac): environmental.
- **v1_18 3-hour identity:** equal, 0 differing files (`identity_baselines_3dec/v118_off_3h`, with the edited `ems/layer.py`).
- **G0:** before the commit, fail=1, the expected one: v1_20 on disk equals the new pin and HEAD holds bcf3e970. Re-run after the commit; see the commit report.

## Re-measure: before (pin bcf3e970) vs after (switch-on)
Settings: 29 Oct 2026, the first 180 minutes, size 100, capital 25,000 USDT per venue, the same code (outer b89a286 / core 7327a6e plus the `layer.py` path fix), on the Mac. 30 Oct, Tokyo: STOPPED by the owner ("close 30 oct v1_20 run on Tokyo"); no output.

| | pinned v1_20 (bcf3e970) | switched on |
|---|---|---|
| Orders / fills / signals | 0 / 0 / 0 | 0 / 0 / 0 |
| Time-integrity blocks / feed-health states / feed-control venue cancels | 294 / 163 / 40 | 294 / 163 / 40 |
| SESSION_STATE rows | 0 | 3 (the `operations.session_states` record) |
| Files that differ | | `session_safety_events.jsonl` (the 3 rows), manifest, limits, latency report, reconciliation (settings and records only) |

- **What this proves:**
  - On this window the switch-on changes no decision and no feed handling.
  - The window has NO trade at 100 SOL, so the switches that can change decisions are NOT measured on a trading window: the skew clock, the unwind alarm, order identity, the lot-residual hold and the margin flags.
  - That measurement is open: a 30 Oct window, or a 29 Oct window after 20:02 UTC.
- **A false lead, recorded:**
  - The first comparison used the SOR session's Tokyo arm (`v1_20_processing_time_9dec/tokyo/d29_after`) as "before". It showed 0 blocks against 294.
  - That arm covers only the first 60 minutes (`minutes_limit` 60; 132,675 book events against 395,948).
  - Two bisect rounds (7 arms) found every variant, including the pinned v1_20, at 294 on 180 minutes.
- **Hedge-path time:** not measured in a replay (see the caveat). EXPLORATORY.

## Caveat on processing time
The replay charges `timing.processing_ms` {strategy 0.90, ioc 2.04}, measured on Tokyo with the record switches OFF. Step 13c measured these record switches at 7–19 ms more per hedge on the host. The replay does not see that cost, so the after-arm numbers are optimistic on hedge timing until `processing_ms` is re-measured with the new set.

## Added in this order
- New files: this results file. No source file.
- New classes: none.
- New functions: none.
