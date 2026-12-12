# Optimal execution, 11 Dec 2026: the hedge-leg controller and one-leg parent orders

Order (owner, 11 Dec 2026): "build the hedge-leg controller too, One-leg parent orders". Both were "NOT TO BUILD NOW" in the 9 Dec note; the owner overrode those conditions. Both are built behind switches that are absent (off) in every profile. Nothing is adopted or turned on.

Design source: "Optimal Execution Speed: Impact Against Waiting Risk, and Dynamic Control" (8-9 Dec): the loop once per slice; where each input comes from; the safety rules; the owner's scope of 8 Dec; what changes in the code; N4. Amendment (a) applies: hedge legs and one-leg parents use outright risk, pair parents use gap risk. The deadline is a hard limit, never a cost. Caps, budgets, pre-trade checks, the breaker and the deadline overrule the controller. The controller never reacts to the price path.

## 1. Reuse note (written before any code)

How I searched: the core map in CLAUDE.md; grep for `adaptive_child`, `hedge_schedule`, `_hedge_schedule_start`, `hedge_ratio`, `_quote_plans`, `quote_side`, `_parent_refusal`, `_risk_gate_allows`, `_SECTION_KEYS`, `AdverseFeatures`, `book_eta`, `schedule_refusal`, `SWITCHES`; and a read of the 9B schedule, 7e plan chunks, dust carry, the quote path and the S1 parent controller.

### Job A: the hedge-leg controller (per-hedge replan)

| Part | EXISTS | CHANGE | NEW |
|---|---|---|---|
| The urgency, horizon and child | `ems/venue_selector.adaptive_child` (S1, pure), `book_eta`, `depth_form_eta` | none: called as is, with risk basis outright | none |
| Lambda from T0, eta0 and sigma0 | `session._sor_adaptive`: lambda = 3 eta0 / (sigma0^2 T0^2) | none: same formula in the OMS caller | none |
| The 30 s sigma of the hedge venue's mid | `strategies/edge.AdverseFeatures(30)` | `OMS.on_book_update` feeds one instance per OMS, only when the switch is on | none (an attribute, not a class) |
| Eta from the live book | `book_eta` on `OMS._decision_book` (net of our own unrefilled takes) | called on the side the hedge takes | none |
| The scheduled hedge path | `OMS._hedge_schedule_start`, `_hedge_schedule_open_due` (9B rows), `_hedge_open_chain` (each piece is an ordinary capped IOC chain) | one branch each (the note's "CHANGE, one branch each"); `_hedge_for_maker_fill` and `_hedge_for_maker_fill_dust` reach `_hedge_schedule_start` when the switch is on | `OMS._hedge_adaptive_decide`: one function that solves the child of one decision and writes its record. Nothing existing solves a hedge child from sigma and eta |
| The deadline and its limits | `schedule_refusal` (residual clock and breaker net-exposure limit, minus a round trip); `ResidualPolicy.parent_hedge_deadline_ns`; `OMS._maker_exec` (venue execution time) | read, not changed | none |
| Price cap and retries | `_hedge_try_dispatch`, `_hedge_cap_value` | none: every adaptive piece is an ordinary chain | none |
| Settings and switch | `ems/config._SECTION_KEYS["hedge"]` (the key list of execution.hedge; `config_schema.SCHEMA` has no `execution` entry, so this list is the schema of that section), `ExecutionConfig.__post_init__`, `ems/layer.hedge_policy_fields`, `HedgePolicy` | two keys, validation, two HedgePolicy fields with "off" defaults | none |
| Enforce in TEST profiles only | session.py, the `plan_choice` / `ioc_policy` enforce check at start | one more condition in it | none |
| Switch registry | `new_backtest/profiles.SWITCHES` | rows for the new keys | none |

### Job B: one-leg parent orders

| Part | EXISTS | CHANGE | NEW |
|---|---|---|---|
| A plan with one child, no hedge, no unwind, fills kept as position | `OMS.execute(quote_side=...)` and `_quote_plans` (pairing none quotes): no hedge spec, one-leg risk reservation, closes when its order ends, never an arb residual | `execute(..., one_leg=True)`: the quote path, allowed under the arb pairing for a one-leg parent child only; the behind child is a PRIMARY IOC at the parent's cap (not reduce-only). A label set `_one_leg_plans` beside `_quote_plans`, persisted with the quote marker | none (a set attribute) |
| The parent and its admission | `session._sor_parent_setup` (the hedge_ratio refusal), `ExecutionLayer._open_parent` / `_parent_caps` / `_parent_hold_sync` (already handle hedge_ratio 0: one leg) | the refusal is lifted only when `sor.parent.one_leg` is true and hedge_ratio is 0 | none |
| Increments | `IntentObserver._parent_refusal` | a one-leg parent refuses any increment that is not a one-leg child (a strategy's hedged package would otherwise be hedged and roll into it) | none |
| Slices | `session._sor_slice`, `_sor_step_one`, `_sor_adaptive` | one-leg branches: maker book only, no hedge venue, sigma and eta from the execution venue on the side the child takes | none |
| The dispatch guards | `session._dispatch` / `_dispatch_checked`, `_risk_gate_allows`, `_route_not_mapped` | a `one_leg_side` argument: the risk gate gets the side, the route map is not asked (there is no pair) | none |
| Records | PARENT_OPENED, PARENT_SCHEDULE, PARENT_SLICE, PARENT_EXPIRED | `one_leg: true` and `hedge_venue: ""` | none |

Duplicates found: none added. Two hedge-schedule paths already exist (9B rows and 7e plan chunks, which share one row list); the adaptive rows go in the same list, so there is still one scheduled-row mechanism.

New source files: none. New classes: none.

## 2. Design choices and reasons

### Hedge-leg controller (`execution.hedge.adaptive_schedule`)

- **Name.** `execution.hedge.adaptive_schedule` plus `adaptive_schedule_settings`. The owner's scope of 8 Dec names the hedge-leg controller this way. A `schedule_*` name would collide with the 9B `schedule` keys.
- **Inputs.** Risk basis is outright only (amendment a); `risk_basis: gap` is refused.
  - sigma: the 30 s standard deviation of 1 s changes in the hedge venue's mid, from `AdverseFeatures(30)`. The OMS feeds it from `on_book_update`, only when the switch is on.
  - eta: `book_eta` on the hedge side of the decision book (a BUY hedge walks asks, a SELL hedge walks bids), with q the quantity still to hedge. `eta_source: book_fit` uses `depth_form_eta` past the displayed book, as in S1.
  - lambda = 3 eta0 / (sigma0^2 T0^2), the S1 formula.
  - The child: `venue_selector.adaptive_child`, unchanged.
- **Deadline as a limit.** The deadline is the minimum of three limits, less `round_trip_s`:
  - the residual clock (`max_residual_age_ns`);
  - the breaker's net-exposure limit, when passed (the session passes it; a caller that does not is refused, as with 9B);
  - the parent's hedge deadline, for a parent's child.

  Time left is measured from the maker fill: the venue execution time when `clock_from_venue_time` is on, else local receipt. A decision with no time left, or with less than one interval left, sends everything left. The deadline never enters a cost.
- **Shadow.** One `HEDGE_ADAPTIVE` row per maker fill's hedge decision, holding what the controller would send beside `sent_fixed`, the quantity actually sent, plus `differs`. Shadow adds no row, timer, spec change or order; the test compares every other ledger row with off.
- **Enforce.**
  - The first child is sent at once; the rest is kept as a scheduled row in the existing `_hedge_sched` list, re-solved every `dt_s` from what is left.
  - Each child is an ordinary capped IOC chain, so the cap, retries, unwind, the residual clock (started at the maker fill) and the breaker are unchanged and overrule it.
  - A chain escalation or cancel-all drops what is left into the unwind, through the existing 9B logic (tested).
  - Fallback (sigma unknown, an empty book, `adaptive_child` fallback) is everything now, today's single hedge. The same holds when T* is within one interval and for the last of `max_pieces`.
- **Refused combinations.**
  - enforce with a 9B schedule: two schedulers on one hedge. Shadow beside a 9B schedule is allowed and records beside it.
  - split venues, and plan `enforce_scope plan`.
  - enforce outside a TEST profile, refused at session start (the same check as plan_choice and ioc_policy).
- **Dust carry (on in v1_20/v1_22).** The dust-included hedge goes through the controller with the "already requested" flag, so `requested_qty` is not counted twice.
- **No price-path reaction.** Inputs are sigma (changes of the mid), eta (book shape) and time. The test shifts every price by 100 and gets the same children.

### One-leg parent (`sor.parent.one_leg`)

- **Switch.** `sor.parent.one_leg: true` with `hedge_ratio: 0` and an `algo` (twap or vwap). When absent or false, today's refusal stands, word for word (tested). `one_leg` with hedge_ratio -1, without an algo, or not a boolean is refused.
- **Children.** Each child goes through `OMS.execute(quote_side=side, one_leg=True)`, the quote path: one child, no hedge spec, no hedge, no unwind, never an arb residual; the plan closes when its order ends.
  - On schedule: a post-only GTC child at the touch.
  - Behind: a PRIMARY taker IOC at the parent's cap, never reduce-only.
  - The `QUOTE_PLAN` marker carries `one_leg` and survives a restart (tested).
- **Admission and caps.** Unchanged code paths: `_open_parent`, `_parent_caps` and `_parent_hold_sync` already book one leg at hedge_ratio 0 (tested: the hold is on the maker leg only).
  - The pre-send risk gate reads the child's side (`one_leg_side`); before, it inferred the side from buy_venue, which is wrong when both venues are the same.
  - The route map is not asked, since there is no pair.
- **Increments.** While a one-leg parent is open, a strategy's hedged package is refused (`PARENT_ONE_LEG`), and a one-leg child joins only a one-leg parent. Otherwise a hedged package would be hedged and roll into an outright parent.
- **Controller.** The S1 controller (`sor.parent.algo.adaptive`) works on a one-leg parent with risk_basis outright only (gap refused): sigma from the execution venue's mid, eta from the side the child takes (a buy walks asks). twap and vwap need no change.
- **Records.** PARENT_OPENED, PARENT_SCHEDULE, PARENT_SLICE and PARENT_EXPIRED/ENDED carry `one_leg: true`; PARENT_SLICE carries `hedge_venue: ""`; QUOTE_PLAN_CLOSED carries `one_leg: true`.
- **Residual and expiry.** At expiry the remainder is the unfilled outright quantity. There is no hedge residual, so `parent_max_residual_base` and `parent_hedge_deadline_s` never bind on it.
- **Not exempted (owner question).** A one-leg parent's fills are real net exposure. The breaker's net-exposure clock (`breaker.net_exposure_s`, 5 s in v1_22) and the risk limits still apply, unchanged. See section 6.

## 3. Switches (absent in every profile)

| Key | Values | Where read | Profiles |
|---|---|---|---|
| `execution.hedge.adaptive_schedule` | off (absent) / shadow / enforce (TEST only) | `ems/config.py` (validation), `ems/layer.hedge_policy_fields` -> `HedgePolicy.adaptive_schedule`, `oms.py`, `session.py` (enforce check) | absent in all; `as_dict` drops "off", so the execution hash is unchanged |
| `execution.hedge.adaptive_schedule_settings` | normal_horizon_s, eta0, sigma0, dt_s, round_trip_s, label (+ optional risk_basis outright, kappa_tau_max, change_band, delta, eta_source, depth_form, fixed_inputs, max_pieces) | same | absent in all |
| `sor.parent.one_leg` | false (absent) / true | `session._sor_parent_setup`, `_sor_step_one`, `_sor_slice`, `_sor_adaptive`, `_dispatch_checked`; `ems/layer.IntentObserver._parent_refusal`; `oms.execute(one_leg=...)` | absent in all (`sor.parent` is a run input) |

All three are registered in `new_backtest/profiles.SWITCHES` (LEGACY_COMPAT, built, off). The SDK docs `docs/sdk_surface.md` and `docs/sdk_capabilities.md` were regenerated, because the generated-files test reads HedgePolicy's signature and the switch table.

## 4. Tests

The new tests are hand-calculated where possible: 25 tests in three files.

`tests/test_fill_triggered.py::HedgeLegControllerOrder11Dec` (11 tests, OMS level; the maker sells 0.01 BTC on BYBIT, the hedge buys on BINANCE):
- **Off is byte-identical.** Off by default; "off" written is the same as absent: no tracker, no rows, one hedge of 0.01.
- **Enforce, hand-calculated** (sigma 0, so kappa 0; deadline 5 s clock less 0.5 s round trip = 4.5 s). Each child is what is left x dt / time left, on the lot:
  - 0.01/4.5 -> 0.002; 0.008/3.5 -> 0.002; 0.006/2.5 -> 0.002; 0.004/1.5 -> 0.003; then the rest, 0.001.
  - Sent at +0..+4 s, all by the deadline. Every child's residual clock starts at the maker fill. The plan closes with residual 0.
- **Cap.** On a static book every child's price is at or below the chain's cap, and every child is an IOC. Each child is an ordinary chain whose cap is re-taken from the touch at its send (the existing 9B chunk and retry rule; owner question 4).
- **Breaker limit.** A breaker limit of 2 s shortens the deadline to 1.5 s: children 0.007, then 0.003.
- **High urgency.** sigma0 tiny against the measured sigma puts T* under one interval: one IOC of 0.01, as today.
- **Shadow.** The same orders as off, and every non-HEDGE_ADAPTIVE ledger row identical (row ids aside). One row: send 0.002, sent_fixed 0.01, differs True. No scheduled row.
- **No price-path reaction.** Book and mids shifted by +100 give the same children, sigma and eta.
- **Fallback.** With no sigma yet, the whole hedge goes now; the row says why.
- **max_pieces 2.** 0.002, then the rest, 0.008.
- **Escalation.** An escalated chain drops what is left into the unwind (HEDGE_SCHEDULE_CANCELLED).
- **Settings.** Absent in every profile. The v1_20 execution hash is unchanged with "off" written. Nine bad settings are refused. `hedge_policy_fields` needs the breaker limit. Enforce plus a 9B schedule is refused; shadow plus a 9B schedule is allowed.

`tests/test_fill_triggered.py::OneLegParentChildOrder11Dec` (5 tests, OMS level):
- A resting one-leg child fills with no hedge order, no chain, no unwind and no HEDGE_ row. The plan closes QUOTE_FILLED with `one_leg`. The carried residual is 0.
- The behind child is a PRIMARY IOC at the cap, never reduce-only.
- Without `one_leg`, a side in an arb OMS is refused as today ("pairing none"). `one_leg` without a side, or with close_pair, is refused.
- The one-leg marker survives a restart.
- The end-of-run mark: the Bybit mid moves +100 after close, so the mark moves +0.50 on 0.01. An OMS without a one-leg plan re-marks nothing.

`tests/test_phase3.py` (7 tests):
- A one-leg slice rests on one venue with no hedge leg: buy and sell venue BYBIT, at the bid, side passed.
- Behind, it takes as an IOC at the parent's cap (200.03).
- The adaptive controller on a one-leg parent: outright, sigma from the BYBIT mid, eta from the asks a buy takes (hand-checked against `book_eta`). Shadow sends the fixed child; enforce sends the controller's.
- Setup: absent `one_leg` gives today's refusal word for word. `one_leg` with hedge_ratio -1, without an algo, or not a boolean is refused.
- Increments: a hedged package is refused by a one-leg parent, and a one-leg child by a parent that is not one-leg (PARENT_ONE_LEG). Nothing changes when no one-leg parent exists.
- A one-leg admission hold books the maker leg only.
- Replay (the v1_5 recorded fixture): shadow gives the same plans and orders as off, with one HEDGE_ADAPTIVE row per hedge chain. Enforce on the non-TEST profile is refused ("TEST profile only"). Enforce in a TEST profile (patched lifecycle) ends with no scheduled row left.

`tests/test_core_hedge_scenarios.py::HedgeDustCarry::test_adaptive_shadow_with_dust_carry_changes_no_order_and_enforce_counts_the_dust_once` (follow-up, 1 test, also run by its two DustBound subclasses), with dust carry on as in v1_20 and v1_22:
- A carried 0.04, then a fill whose hedge takes it in (own 0.26 + 0.04 = 0.30).
- Shadow: the same submits and the same other rows as off. The row reads send 0.067 beside sent_fixed 0.30.
- Enforce: split into more than one child, the first 0.067. Total 0.30, so the dust is counted once. Dust balance, residual and net all 0.
- Hand calculation: fixed_inputs give kappa = sqrt(3)/T0 and T* = 60 s; with 4.5 s left, 0.30 x 1/4.5 = 0.067.
- Follow-up core fix: a dust-inclusive hedge (`requested=True`) stays one chain in shadow even beside a 9B schedule. The 9B schedule already refuses dust carry, so the case cannot happen today; the guard keeps shadow from ever changing it.

`tests/test_config_schema.py::OptexecKeys11Dec` (2 tests): the new keys are known and a misspelling is refused; `adaptive_schedule` and `one_leg` appear in no profile file.

Targeted runs (from `crypto_MFT_arb_platform/`, `PYTHONPATH=src python3.12 -m pytest`):
- **Run 1: 1500 passed, 2 skipped, 4 xfailed, 0 failed.** Files: test_config_schema, test_core_hedge_scenarios, test_fill_triggered, test_oms, test_oms_amend, test_oms_order_tracking, test_oms_unwind_alarm, test_phase3, test_profile_config, test_session_* (6 files), test_venue_selector, test_audit_decision_a, test_cryptomft_sdk_surface, test_d5c_rules, test_depth_quality, test_execution_contract, test_execution_layer, test_hedge_fixed_cap, test_integration_scenarios, test_ioc_engine, test_ioc_policy, test_monitoring, test_requote, test_restart_resilience, test_single_candidate, test_wp7_profiles.
- **Run 2: 670 passed, 0 failed.** The runner's callers, after the end-of-run mark: test_book_gate, test_borrow, test_credentials, test_data_quality_enforcement, test_dataset_manifest, test_economic_ledger, test_economics_gate, test_execution_realism, test_forward_testnet_calibration, test_funding, test_margin_tiers, test_metrics, test_monitoring, test_perp_status_poll, test_perpetual_path, test_quality, test_recorded_replay_order, test_reproducibility, test_session_replay, test_sqlite_handles, test_strategy_sdk, test_structured_logging, test_tca, test_transfers, test_fill_triggered.
- **The SDK generated-files test** failed once, because the new HedgePolicy fields and switch rows change the generated docs. Fixed by regenerating `docs/sdk_surface.md` and `docs/sdk_capabilities.md` (`python -m cryptomft_sdk._generate`); it now passes.
- **Not run:** the full suite.

## 5. Smoke runs (EXPLORATORY, SIMULATED fills)

Settings:
- **Profile and window.** v1_22 (TEST), 29 Oct recording, first 20 minutes, `--dataset mar2024 --size 1`, the 29 Oct funding files.
- **Fees.** Bybit `bybit_perp_supreme_vip` 0.0/3.0 bps and Binance `binance_perp_vip9` 0.0/1.7 bps, both ASSUMED tiers.
- **Parent.** The strategy alone sends almost nothing in this window (the v1_18 3 h baseline has one order). So every arm works a TWAP parent: USD 25,000 buy (249.3 SOL), 5 slices, opening 2 min in and working 10 min.
- **Controller settings.** ASSUMED: eta0 0.0009567 and sigma0 0.0041384 (29 Oct w1 S1 shadow medians), T0 2 s (or 60 s in the `_t60` arms), dt 0.5 s, round trip 0.1 s.
- **Wrapper.** `smoke/run_smoke.sh`, through the committed observer wrapper `sor_desk_5dec/tokyo_part9/run_obs_ems.py`. The summary is in `smoke/smoke_summary.txt`.

| Arm | Orders | Result |
|---|---|---|
| hedge_off (hedged parent) | 7 (Bybit buy 1, Binance sell 2) | gate PASS; P&L -0.0341 USD (fees) |
| hedge_shadow (T0 2 s) | 7 | orders identical to off (byte for byte); fills identical except the ledger row id; 2 HEDGE_ADAPTIVE rows, T* 0.23 s < dt, so the controller also says "all now" (differs 0) |
| hedge_enforce (T0 2 s) | 7 | identical to off (one shot: high urgency) |
| hedge_shadow_t60 | 7 | identical to off; 2 rows, differs 2 (would send 0.07 of 0.50 and 0.21 of 1.50 first; T* 7.0 s) |
| hedge_enforce_t60 | 25 (Binance sell 20) | 10 decisions per hedge, 4.9 s to 0.4 s left. The last takes the rest. All 2.00 SOL hedged; the last hedge fill at +4.506 s, inside the 4.9 s deadline (min of residual clock 5, breaker 5, parent hedge deadline 5, less 0.1). Each child within its chain's cap (limits 100.21/100.22, fills 100.26/100.27 on sells). Gate PASS. P&L -0.0424 USD (fees -0.0341, trading -0.0083: the later children sold lower) |
| one_leg | 22 (Bybit buy 12, Bybit sell 10) | 0 Binance orders. The breaker's 5 s net-exposure clock trips once and flattens 10 times (each one-leg fill sold back). Filled 21.5 of 249.3, expired. Gate PASS. P&L -1.3921 USD |
| one_leg_breaker_wide (diagnostic: `breaker.net_exposure_s` 100000) | 1 | after 2.0 SOL `VENUE_CAP_NOTHING_LEFT` binds (the venue cap overrules); gate PASS |
| one_leg_room (diagnostic: + Step 8b's imbalance 8000 and capital) | 56 (Bybit buy only) | 146.3 of 249.3 filled with no hedge order. Then the **daily loss stop** latched the kill switch and the remaining 53 children were rejected ("strategy kill switch active"). The parent expired with remainder 103.0. Gate PASS. P&L -21.22 USD (an outright 146 SOL position marked down) |
| one_leg_complete (diagnostic: one_leg_room + `oms.session_limits.daily_loss_stop_usdt_per_sol_of_clip` -100000) | 6 (Bybit buy only: 5 post-only, 1 IOC) | **PARENT_ENDED: 249.3 of 249.3 filled** (remainder 5.7e-14, float noise in the parent's sum), 0 Binance orders, no hedge row. Gate PASS. P&L -43.36 USD (fees -1.54; an outright 249 SOL position marked at the run's closing mid) |
| one_leg_adaptive (S1 shadow, outright) | 22 | 17 slice records, all `ok` / `outright`, sigma from the BYBIT mid; orders as one_leg |
| v1_20 + adaptive_schedule enforce | none | refused at start: "... adaptive_schedule enforce is allowed in a TEST profile only ...". v1_20 + shadow starts (1 min, rc 0) |

**Marked 12 Dec 2026 (Block G, G8f): T0 NOT ON THE ETA BASIS.** This applies to `hedge_shadow`, `hedge_enforce`, `hedge_shadow_t60` and `hedge_enforce_t60`.
- Their eta0 and sigma0 came from a pair-parent shadow: dt 300 s, the fixed child of about 855 SOL, and the sigma of the cross-venue gap. The hedge leg solves at dt 0.5 s, over the whole hedge left, with the sigma of the Binance mid.
- `book_eta` is proportional to dt, so T* came out at 0.117 of T0: 0.23 s for T0 2 s and 7.0 s for T0 60 s. Their T0 is therefore not the normal horizon. The order and fill mechanics stand.
- `one_leg_adaptive` has the same fault (dt 120 s, Bybit asks, outright risk).
- The two t60 arms were rerun on the hedge leg's own basis: `../block_g_11dec/RESULTS.md`, G8f.

**Smoke finding, fixed.** The first one-leg runs failed the economics gate check `plan_net_pnl_matches_equity_pnl` (difference 0.28 USD). A one-leg child keeps its fills as the parent's position after it closes, so the plan marked it at the mid of its close, while equity marks at the run's closing books.
- Fix: `OMS.mark_one_leg_plans`, called by `runner.write_economic_artifacts` before the plan total. When the run had a one-leg plan, it re-marks every plan carrying a residual or an inherited base (including a breaker flatten plan that took the position over) on the closing books. Without a one-leg plan it does nothing.
- After the fix every arm's gate PASSes. A unit test covers it.

The first attempt (no parent, no ledger rows; and a USD 3,000 parent refused as `BELOW_BUSINESS_MINIMUM`, under 20,000) is kept in `smoke/try1_no_ledger_rows/`.

## 6. Gates

- **Targeted tests:** 1500 passed, then 670 passed; 0 failed (section 4).
- **v1_18 3-hour identity:** `out/integration/day1/run_day.py perp_perp_maker_taker_v1_18 ... 180 --size 1 --hedge-min-notional 5 --regime-boundaries ... --s0-audit` into `gates/v118_3h`, compared with `compare_sessions` against `identity_baselines_3dec/v118_off_3h`: **26/26 EQUAL** (`gates/compare_v118_off_3h.json`). The run started after the core edits. Its runner.py had the end-of-run mark without the later `getattr` guard; the behaviour is the same (the OMS has the method, and it returns 0 without a one-leg plan).
- **G0 after the core commit** (`scripts/compare_baselines.py hashes`): **PASS** (pass 32, fail 0). v1_20 is 5545f5b0b2cb... (disk and HEAD match); v1_18 matches; v1_2 and legacy_v0 match on disk (`gates/g0_hashes.txt`).
- **Not run:** G1, G3, the full suite.

## 7. Commits and push

- Core (`consolidate-new-backtest`): 509f61b. Files: ems/config.py, ems/layer.py, hedge_lifecycle.py, oms.py, runner.py, session.py. Follow-up c3c7f51: the dust guard in oms.py. After it, the v1_18 3 h identity was rerun (26/26, `gates/compare_v118_off_3h_fix.json`) and G0 was rerun (PASS, `gates/g0_hashes_fix.txt`).
- Outer (`integration-2026-11-01`): f725f60. Files: the three test files, new_backtest/profiles.py, docs/sdk_surface.md, docs/sdk_capabilities.md, and this folder's results, wrapper, summary and gate files. Follow-up: the dust test, the `one_leg_complete` arm, and this section.
- Pushed: core 509f61b and outer f725f60, 0 ahead in both. The smoke output folders stay local.

## 8. Not done, and questions for the owner

1. **The breaker versus a one-leg parent.** A one-leg parent's fills are net exposure on purpose. v1_22's `breaker.net_exposure_s` (5 s) trips about 5 s after the first fill and flattens each fill (smoke `one_leg`: 1 trip, 10 flattens, 21.5 of 249.3 filled). I did not exempt the parent. Should the breaker's net-exposure clock count a one-leg parent's position, or exclude what the parent has filled, up to its target?
2. **The risk limits versus a one-leg parent.**
   - The venue cap stops it at 2 SOL with v1_22's values (`VENUE_CAP_NOTHING_LEFT`).
   - With Step 8b's room, the daily loss stop latches the kill switch at 146 SOL.
   - Both overrule the parent as the rules say. Which limits should a one-leg desk order be sized against?
3. **Strategy entries while a one-leg parent is open.** Every hedged package is refused (`PARENT_ONE_LEG`), so the strategy does not trade until the parent ends. The alternative is to let hedged packages run beside the parent as ordinary plans, not increments. That would change the observer's parent-mode rule for every parent, so I did not build it.
4. **The hedge-leg children's cap.** Each child is a new chain whose cap is taken from the touch at its own send time (the 9B chunk and retry rule). The cap is not frozen at the maker fill's price. In `hedge_enforce_t60` the later children's limit moved one tick (100.22 to 100.21) and the later fills sold lower (-0.0083 USD). Should the first child's cap bind the later children (tighten only)? That could leave a child unfilled, so it goes to the unwind sooner.
5. **The settings are ASSUMED.** T0 for the hedge leg (2 s gives one shot on 29 Oct, 60 s gives ten pieces), dt, round trip, eta0 and sigma0 have no fit. The controller's value on the hedge leg is not measured (one 20-minute window, 2 maker fills).
6. **A one-leg parent with router per_slice is refused,** since the router's routes are pairs.
7. **Not run:** the full test suite, G1/G3, a VM run, any testnet run.

## Added in this order

New source files: none. New classes: none.

New functions:
- `crypto_stat_arb/ems/config.py: _validate_hedge_adaptive(hedge)`: checks the hedge-leg controller's switch and settings at load. Nothing existing checked execution.hedge keys of this shape; S1's check is for `sor.parent.algo` and reads different keys.
- `crypto_stat_arb/oms.py: OMS._hedge_adaptive_decide(...)`: solves one hedge child (inputs, deadline, `adaptive_child`) and writes its HEDGE_ADAPTIVE row. Nothing existing solves a hedge child from sigma and eta.
- `crypto_stat_arb/oms.py: OMS.mark_one_leg_plans(ts_ns=None)`: the end-of-run mark of plans in a run with a one-leg plan. `_recompute_plan_economics` does the work; nothing called it at the run's end.

New constants: `ems/config.HEDGE_ADAPTIVE_MODES`, `HEDGE_ADAPTIVE_REQUIRED` and `HEDGE_ADAPTIVE_OPTIONAL` (the key lists of the new settings).

New attributes, no new class:
- `HedgePolicy`: `adaptive_schedule`, `adaptive_settings`, `adaptive_breaker_net_exposure_s`.
- `OMS`: `adaptive_on`, `adaptive_enforce`, `_adaptive_vol`, `_adaptive_prev`, `adaptive_stats`, `_one_leg_plans`.
- `IntentObserver.one_leg_parents`.

New arguments:
- `OMS.execute(one_leg=False)`.
- `OMS._hedge_schedule_start(dust_included=None, requested=False)`.
- `TradingSession._dispatch` / `_dispatch_checked(one_leg_side=None)`.
- `TradingSession._risk_gate_allows(side=None)`.

New switch rows (`new_backtest/profiles.SWITCHES`): `execution.hedge.adaptive_schedule`, `execution.hedge.adaptive_schedule_settings`, `sor.parent.one_leg`.

New run wrapper (out/, no logic): `smoke/run_smoke.sh`.
