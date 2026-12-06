# Step 1. Wire the controls that exist but are not connected

Core commit and outer commit: given per item below. Profile: v1_20 for the on/off pairs (not edited: each switch is set per run). Host: Mac. Each item is one switch (off unless set), one test written first, one commit.

## 1a. Child caps at dispatch (switch `sor.parent.child_caps`)

### Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` for `child_caps`, `PARENT_CHILD_CAPS`, `CHILD_MARKET_SHARE`, `binding_cap`, `printed_volume`, `depth_in_cap`):

| Job | Where |
|---|---|
| The five cap names and the 10% share of the two market caps | `ems/venue_selector.PARENT_CHILD_CAPS`, `CHILD_MARKET_SHARE`. Read today only by `hedge_schedule` mode `parent`, which no session calls |
| The slice takes the smallest cap and records which one bound | `session._sor_slice`: `caps` = `obs.child_caps` (the session keeps `margin_room` there), `child_ceiling`, `live_volume` (VWAP), `venue_cap_room`; `binding_cap` in the `PARENT_SLICE` row |
| The admission check of an increment against the same caps | `ems/layer.IntentObserver._parent_refusal` (reads `obs.child_caps` and `child_ceiling`) |
| Depth inside a price limit | core `OrderBook.available(side, limit_price)` |
| Public prints reaching the parent code | `session.sor_note_trade` (a running total while the parent waits; the VWAP bucket volume while it is open) |

**CHANGE**

1. `session._sor_slice`: with the switch on, three entries are added to the slice's `caps` dictionary before the minimum is taken:
   - `band`: the desk's largest child in USD (`band_usd`) at the maker venue's touch on the parent's taking side;
   - `printed_volume`: 10% of the quantity printed on the parent's venues in the last `printed_window_s`;
   - `depth_in_cap`: 10% of the depth a child would take inside its price cap: the hedge venue's book on the hedge side within the parent's cost band of its touch and, for a behind child (an IOC on the maker venue), also the maker venue's book inside the parent's price cap; the smaller of the two. With the router (`per_slice`) the largest value over the parent's routes (the router then clips each route).
   The row gains `desk_caps` (the three values). The minimum, the lot floor and `binding_cap` are the existing lines.
2. `session.sor_note_trade`: with the switch on, keeps the prints of the last `printed_window_s` on the parent's venues.
3. `session.__init__`: validates the block: `sor.parent.child_caps` is a mapping with `band_usd` > 0 and `printed_window_s` > 0. Both must be given; neither has a default (the desk's numbers, ASSUMED by whoever sets them).
4. `tests/test_phase3.py`: one test, hand-calculated.

**NEW**: nothing. No file, class or function.

**Not changed:** `IntentObserver._parent_refusal` (the three caps are applied to the size before the child is built, so the admission check sees a child already inside them); `hedge_schedule`; every profile. A book that is missing gives no cap from that book: the slice's own "no two-sided book" refusal follows on the next lines.

## 1e. Hedge clock from the venue's execution time (switch `oms.hedge_clock_venue_time`)

### Reuse note

**Order of work, stated plainly:** this note was written after the code and its test, not before. CLAUDE.md asks for the note first. Nothing in the note was changed to fit the code: it lists what was searched and what was edited.

**EXISTS** (searched `oms.py` for `opened_ts`, `residual_since_ts_ns`, `residual_age`, `event_ts_ns`, `observed_ts_ns`; the code-gap review of 7 Dec, `out/integration/code_gaps_7dec/RESULTS.md`, found the clock starts at local receipt):

| Job | Where |
|---|---|
| The hedge chain's deadline clock | `HedgeLifecycle.opened_ts`, set in `oms._hedge_open_chain`; `residual_age_breached(now)` compares it with `max_residual_age_s` |
| The plan's residual clock | `plan.residual_since_ts_ns`, set in `oms._recompute_plan_economics` |
| The maker fill's two times | `oms.ingest_order_update(update)`: `update.event_ts_ns` (the venue's execution time) and `update.observed_ts_ns` (local receipt). Both clocks use the receipt time today |
| Where an OMS residual switch lives | `execution.ResidualPolicy` (fields read from `oms.residual` in `config.py`; a profile's `oms.<key>` is mapped there in `raw_config_from_profile`) |
| The record of a chain opening | the `HEDGE_CHAIN_OPENED` event written by `_hedge_open_chain` |

**CHANGE**

1. `execution.ResidualPolicy`: field `clock_from_venue_time: bool = False`.
2. `config.py`: the field is read from `oms.residual.clock_from_venue_time`; a profile's `oms.hedge_clock_venue_time` maps to it. `config_schema.py`: the key is allowed.
3. `oms.ingest_order_update`: with the switch on, the maker fill's (plan, receipt time, venue execution time) is kept for the two lines below. The venue time is used only when it is positive and earlier than the receipt; otherwise the receipt time stands.
4. `oms._recompute_plan_economics`: the residual clock starts at that venue time when the fill being booked is that maker fill.
5. `oms._hedge_open_chain`: the chain's `opened_ts` is that venue time, and `HEDGE_CHAIN_OPENED` gains `clock_basis` (`venue_execution_time` or `local_receipt`), `clock_start_ts_ns` and `notification_delay_ns`.
6. `new_backtest/profiles.py`: the switch is registered (LEGACY_COMPAT, absent in every profile).
7. `tests/test_core_hedge_scenarios.py`: four tests, hand-calculated (below).

**NEW**: nothing. No file, class or function. One attribute on the OMS (`_maker_exec`, the fill being booked).

**Not changed:** every profile; the off path (no extra keys in the record, both clocks at receipt).

### Tests (hand-calculated)

Maker fill executed on the venue at 5.0 s, received at 5.2 s, hedge deadline 5 s.

- On: chain opened at 5.0; residual clock at 5.0 s; record says `venue_execution_time`, delay 0.2 s; the deadline is breached at 10.1 s and not at 9.9 s (by arithmetic, with the switch off it falls at 10.2 s).
- Off: chain opened at 5.2; no clock keys in the record.
- On, but the update carries no venue time, or one later than the receipt: `local_receipt`, clock at 5.2.
- The switch reaches the policy from a profile key and is off in v1_18, v1_20, v1_21 and v1_22.

File: 121 passed.

## 1d. Operator command for the liquidation alarm

### Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` for `liquidation_alarm`, `clear_liquidation`, `OPERATOR_ACTIONS`, `operator_action`):

| Job | Where |
|---|---|
| The alarm and its latch | `private_stream.PrivateStreamRouter.liquidation_alarms` (venue to first time seen); `blocks_new_risk` refuses new risk on every venue while any is held |
| The clear | `PrivateStreamRouter.clear_liquidation_alarm(now_ns, operator)`: writes `LIQUIDATION_ALARM_CLEARED` and empties the latch. **No runtime caller**: only `tests/test_private_stream.py` calls it |
| The operator path | `session.TradingSession.OPERATOR_ACTIONS` and `operator_action` (who, why, result recorded as `OPERATOR_ACTION`; refused while the trigger holds); `paper_live.write_operator_request` / `poll_operator_requests` (the control folder, read only with `operations.operator_control`); `cli.py operator-reset` |
| The stream on the session | `session.private_stream`, attached by `attach_private_stream` (a `VENUE_TESTNET` session only) |

**CHANGE**

1. `session.OPERATOR_ACTIONS`: gains `clear_liquidation_alarm`.
2. `session.operator_action`: a branch for it. Refused when no private stream is attached, when no alarm is held, or while the instrument's net position across venues is not zero (the same rule the breaker reset uses; ASSUMED, build session 7 Dec: a liquidation leaves the pair one-legged, so the operator flattens first). Otherwise it calls the existing `clear_liquidation_alarm`.
3. `cli.py operator-reset`: the action is added to the choices.
4. `tests/test_session_breaker.py`: one test in `P10StopsPersistAndOperatorResets`.

**NEW**: nothing.

**Switch:** none added, and the reason: the command does nothing until an operator sends it. A running session reads operator requests only with the existing switch `operations.operator_control`, and a private stream exists only in a session that sends real orders. A replay has neither, so no replay can differ: there is no on/off pair to run for this item, and the v1_18 identity is the check that nothing else moved.

## 1c. A purpose on every order (switch `oms.order_purpose`)

### Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` for `purpose`, `purpose_of`, `PURPOSES`, `PURPOSE_TIER`, `RoutingInstruction(`, `order_role`):

| Job | Where |
|---|---|
| The purpose vocabulary and its "reduces risk" rule | `ems/intent.PURPOSES` (entry, exit, hedge, residual, rebalance, triangle, client_hedge), `PURPOSE_REDUCES_RISK`; `rate_limits.PURPOSE_TIER` is derived from it |
| The field on an order | `execution.RoutingInstruction.purpose`, copied to `CanonicalOrderRequest.purpose`; written in the request record only when set; `ExecutionRouter._request_tier` reads it first (the purpose sets the rate tier) |
| Where the OMS sets it | the two places a request is built: `oms.py` child dispatch and the unwind send. Both call the hook `oms.purpose_of(plan, order)`, which only a session with a parent order sets (`session._sor_purpose_of`): PRIMARY = the parent's purpose, HEDGE = hedge, anything else = residual. Every other order carries no purpose |
| What tells the kinds of order apart | `ChildOrder.order_role` (PRIMARY, HEDGE, UNWIND); a closing quote: `oms._close_pair_plans`; a flatten (breaker, kill switch, liquidation): the plan's strategy id is `OMS.FLATTEN_STRATEGY_ID` |

**CHANGE**

1. `execution.ResidualPolicy`: field `order_purpose: bool = False`; `config.py` reads it from `oms.residual.order_purpose`, and a profile's `oms.order_purpose` maps to it; `config_schema.py` allows the key; `new_backtest/profiles.py` registers the switch.
2. `oms.py`, the two request-building places: with the switch on and no purpose from a parent order, the order gets one from its kind:

   | Order | Purpose | The instructions' word |
   |---|---|---|
   | maker or first leg of an opening pair | `entry` | entry |
   | maker leg of a closing pair | `exit` | (entry of a closing pair) |
   | hedge | `hedge` | hedge |
   | unwind of a residual | `residual` | unwind |
   | any order of a flatten plan | `emergency` | emergency |

   "Unwind" is written `residual`: that name already exists for exactly this (an order that clears a residual; the parent path already labels unwind children so). A second name for one job is not added.
3. `ems/intent.PURPOSES` and `PURPOSE_REDUCES_RISK`: gain `emergency` (reduces risk). `ExecutionIntent` refuses it on a parent order: it is the OMS's own flatten, never a desk order.
4. **The purpose never moves the rate tier.** Today the tier comes from the order's flags (reduce-only, or risk-reducing at routing). A purpose would otherwise override them. So where the kind's purpose and the flags disagree, the flags win and the label follows them: an order whose flags say "adds risk" is labelled `entry` (for example the second leg of a pair sent at the same time as the first), and one whose flags say "reduces risk" is labelled `residual`. The test checks the tier of every order equals the tier without the switch.
5. `tests/test_core_hedge_scenarios.py`: tests, hand-set scripts.

**NEW**: nothing. No file, class, function or field. One new value (`emergency`) in an existing tuple.

**Expected effect:** request records gain `purpose`; no decision, fill or tier changes. The on/off pair checks that.

## 1f. Loss stop in absolute currency, per session and per venue (switch `oms.session_limits.loss_stop_abs_usdt`)

### Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` for `loss_stop`, `daily_loss`, `session_limits`, `_limit_trip`, `_equity_at_mids`):

| Job | Where |
|---|---|
| The per-SOL stop | `session._limits_step`: once a second, equity (`_equity_at_mids`, or `_loss_equity` with `loss_stop_last_mid_s`) minus the baseline taken at 00:00 UTC or the session start; at or below `daily_loss_stop.limit_usdt` (-5 USDT per SOL of clip) it calls `_limit_trip` |
| The latched stop | `session._limit_trip(name, now, reason, ...)`: a latched kill switch that keeps risk-reducing orders, one `LIMIT_STATE` record, a counter; cleared only by the operator's reset, seen in `_limits_step` |
| The block's reader | `config.session_limits_from_profile` (validates `oms.session_limits`, unknown keys refused), `SESSION_LIMIT_DEFAULT_KEYS` |
| The report | `session.limits_report()` (`daily_loss` block) |
| Cash and position per venue | `ledger.cash_deltas`, `ledger.positions`; the mids of the evaluation in `session._equity_mids` |

**CHANGE**

1. `config.py`: `SESSION_LIMIT_DEFAULT_KEYS` gains `loss_stop_abs_usdt`; `session_limits_from_profile` validates it: a mapping with `session` (a negative USDT figure) and/or `per_venue` (venue to a negative USDT figure). No default: absent = off.
2. `session._limits_step`, inside the existing once-a-second evaluation, using the same equity figure and mids:
   - session: equity minus the equity at the session's first evaluation. Unlike the per-SOL stop it is **not** taken again at 00:00 UTC; it is taken again only after an operator reset.
   - per venue: (that venue's cash + its position at its mid) minus the same figure at the first evaluation.
   - at or below its limit each calls the existing `_limit_trip` (`session_loss_stop`, `venue_loss_stop` with the venue): the same latched kill switch as the per-SOL stop.
3. `session._init_limits`: three attributes for the baseline and the low points. `session.limits_report`: an `absolute_loss` block, only when the key is set.
4. `new_backtest/profiles.py`: the switch is registered. `tests/test_session_breaker.py`: tests, hand-calculated.

**NEW**: nothing. No file, class or function.

**Values:** none is set anywhere. Any figure used in a test or in the on/off pair is ASSUMED (build session, 7 Dec) until the owner sets one.

**What a per-venue stop means for a hedged pair, stated before building:** one leg's loss is the other leg's gain, so a venue's figure moves with the price even when the pair's P&L is flat. A per-venue stop therefore trips on a large enough price move against the leg held on that venue. That is the loss the venue's own account sees (its collateral), which is the reason to watch it; the owner should size it with that in mind.

## 1b. Eligibility checks evaluated, not passed (switch `sor.route_checks`)

### Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` for `ROUTE_NOT_EVALUABLE_PASSES`, `not_evaluable_passes`, `route_inputs`, `eligible`, `account_checks`, `verify_account`, `pair_positions`, `evaluate_margin`):

| Job | Where |
|---|---|
| The nine checks and the rule for a check with no value | `ems/venue_selector.ELIGIBILITY_CHECKS`, `eligible`: a check that is `None` adds `<code>:NOT_EVALUABLE` and fails **unless** its name is in `not_evaluable_passes`. So `eligible` already refuses a missing input; it needs no change |
| Who fills the checks | `session.route_inputs` (`checks(v, r)`): it leaves `account_confirmed`, `position_mode_ok` and `margin_reserved` empty and returns `ROUTE_NOT_EVALUABLE_PASSES` naming the three; `pair_owner_ok` is set to True without reading anything |
| The account facts | read once at start by `paper_live` (`testnet.verify_accounts_for_start`: one row per venue with `position_mode`, margin mode, leverage; it refuses to start on a mismatch) and kept in the paper session's `account_checks`. The trading session does not see them. A replay has no account |
| Free margin per venue | the margin report of `session._evaluate_margin` (`available_margin`, `gross_notional` per venue) and the venue's tier table (`margin_config.venues[v].tiers`, `schedule.initial(notional)`). The report is not kept after the evaluation |
| The pair registry | `oms.pair_positions(instrument)`: every open pair's signed leg per venue |
| A routing switch read in `route_inputs` | `sor.route_financing` (the `sor` block of the config) |

**CHANGE**

1. `session.route_inputs`, with `sor.route_checks` on:
   - `account_confirmed`: True when the start-up verification row for the venue was handed to the session; no row = no value.
   - `position_mode_ok`: the row's `position_mode` is `ONE_WAY`; no row or no such field = no value.
   - `margin_reserved`: True for a leg that only reduces the venue's position; otherwise the venue's free margin at the last margin evaluation covers the extra initial margin of this leg at the touch (tier table). No report yet, margin not enabled, no tier table or no touch = no value. A size beyond the tier table = False.
   - `pair_owner_ok`: True for a leg that does not reduce the venue's position; for a reducing leg, True only when the open pairs hold at least that quantity on this venue on the side being reduced (else the position belongs to something else: dust, a flatten, a manual trade).
   - `not_evaluable_passes` is returned empty, so a check without a value refuses the venue (`eligible`'s existing rule), and the record says so.
2. `session.__init__`: attributes `account_facts` (None) and `_margin_last` (None). `session._evaluate_margin`: keeps the report when the switch is on.
3. `paper_live`: hands the verification rows to the session (next to `account_tier_readers`).
4. `config_schema.py`: the key `sor.route_checks`. `new_backtest/profiles.py`: the switch. `tests/test_phase3.py`: tests.

**NEW**: nothing. No file, class or function.

**Expected effect in a replay:** a replay has no account, so with the switch on `account_confirmed` and `position_mode_ok` have no value and every venue is refused in the route record. With routing mode `shadow` (v1_20) the fixed pair still trades, so orders and fills should not change; only `session_route_decisions.jsonl` should. With an enforcing routing mode the session would fall back to the fixed pair or stop (`route_fallback`). The on/off pair checks the first statement.

## 1g. `retarget` and `volume_profile` get runtime callers (switches `sor.parent.amend`, `sor.parent.algo.profile_sessions`)

### Reuse note (written before any code)

**EXISTS** (searched `src/` for `retarget(`, `volume_profile`, `profile_shares`, `parent_amends`, `trades.jsonl`):

| Job | Where |
|---|---|
| Amend a parent order in place (new target quantity, never below what is filled, and price cap; same parent id; journalled) | `ems/layer.ExecutionLayer.retarget` (the `is_parent` branch, owner 5 Dec). **No session calls it**: its only callers are three hedge and unwind retries in the old engine `new_backtest/backtester.py` |
| The parent's life in the session | `session._sor_step` (opens it, runs the slices, expires it); the slices are `intent_observer.schedule` = [(offset s, quantity)], read by `_sor_slice` |
| The VWAP profile from earlier days' prints | `ems/venue_selector.volume_profile(trades, bucket_s, funding_times_s)`. **No caller in `src/`**: `out/integration/sor_desk_5dec/tokyo_fix/vwap_profile.py` reads recorded days and calls it, and its result is pasted into the run as `sor.parent.algo.profile_shares` |
| The recorder's files | `part-*/trades.jsonl` (or `.gz`) per recorded session, canonical trade rows |

**CHANGE**

1. Parent size change (`sor.parent.amend: {at_s, target_usd}`; absent = off):
   - `session.__init__`: validates the block.
   - `session._sor_step`, parent open: once, `at_s` seconds after the parent opened, the new target is turned into a quantity at the mean mid then (floored to the parent's step) and handed to the existing `retarget`. The slices not yet due are rescaled so the schedule ends at the new quantity; slices already due are kept (capped at the new quantity). One `PARENT_AMENDED` row, or `PARENT_AMEND_REFUSED` with the reason.
   - **Limit, by design:** only a reduction is applied. An increase would need the admission checks a new parent passes (venue room, gross and symbol limits, participation, margin brackets); `retarget` does not run them, so an increase is refused and recorded, never applied.
2. VWAP profile load (`sor.parent.algo.profile_sessions: [recorded session folders]`; absent = `profile_shares` as before):
   - `volume_profile`: optional arguments `sessions` and `instrument_id`. With them it reads the TRADE rows of the instrument from each folder's `part-*/trades.jsonl(.gz)` itself, and the result also says which UTC days it saw and how many prints per venue. Without them it is unchanged.
   - `session.__init__`: for a VWAP parent given `profile_sessions`, calls it once at start and uses its shares. Giving both `profile_shares` and `profile_sessions` is refused.
   - `session._sor_step`, at the open: a parent whose profile holds prints of the parent's own UTC day or a later one is declined (`PARENT_DECLINED`, look-ahead). When it passes, one `PARENT_PROFILE_LOADED` row records the profile's days and print counts.
3. `new_backtest/profiles.py`: two switch rows. `tests/test_phase3.py`: tests, hand-calculated.

**NEW**: nothing. No file, class or function. Two attributes on the session (`_sor_amended`, `_sor_profile`).

**Left as it is:** the thin script in `out/` (results of 6 Dec depend on it); it now duplicates what `volume_profile(sessions=...)` does and can go to `discarded/` when the owner says.

---

# Results (7 Dec 2026)

| | |
|---|---|
| Core commit before | 2b75d78 (gates of 1a, 1e and the 1d to 1g group); f17ebb6 from Step 3 on (another session's commit, `metrics.py` only) |
| Outer commit before | 88deb99; f5ef59b from Step 3 on |
| Profiles | `perp_perp_maker_taker_v1_20` (candidate, not edited) and `perp_perp_maker_taker_v1_22` (TEST, not edited) |
| Switches on | none in any profile. Each on arm sets ONE switch for that run with `--set` |
| Data window | the 29 Oct recording, first 180 minutes |
| Host | Mac (load 10 to 15 from other sessions' replays) |

All P&L below is EXPLORATORY: mechanics only, simulated fills, one window.

## What was run and what was only read

Run: the test suite (99 files), the v1_18 3-hour identity, G0, `tests/test_live_feed_a9.py` alone, and the replays named below. Read only: nothing in this section.

Not run: G1 and G3 (owner, 1 Dec: skip the full gates). No testnet, no VM run. 1d has no replay (an operator command; a replay never reads the control folder).

## Gates

Each gate ran on a frozen tree: the committed heads plus the items named. 1d, 1c, 1f, 1b and 1g were gated once, together, on the tree that holds all seven (owner, 7 Dec: "Accelerate or cut short the gates"); each still has its own commit.

| Tree | Tests | v1_18 3-hour identity | G0 | Recorder file alone |
|---|---|---|---|---|
| 1a | 2,976 passed, 3 failed | 26/26 | PASS 31/0 | 30 passed, 3 failed |
| 1a + 1e | 2,980 passed, 3 failed | 26/26 | PASS 31/0 | 31 passed, 2 failed |
| all seven | 2,995 passed, 4 failed | 26/26 | PASS 31/0 | 32 passed, 1 failed |

Every failure is a recorder timing test in `tests/test_live_feed_a9.py`, which fails under machine load and fails the same way on the committed code:

- `ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing` (all three trees)
- `RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows` (all three)
- `RecorderIoThread::test_a_and_b_the_health_block_is_the_same_and_a_rotation_stays_under_5_ms` (1a, all seven)
- `W1LiveRecords::test_the_part_manifest_carries_the_feed_health_block_only_when_asked` (1a + 1e, all seven)

No other test failed.

Two things went wrong in the gate runs themselves, neither in the code under test:

- The first 1a suite ran in a tree without the data links: 5 failed, 2,790 passed, 188 skipped. It was rerun in the linked tree (`gates/1a/tests_rerun.out`); the table shows the rerun.
- `run_gates.sh 1a` ended with a shell parse error because the script was edited while it ran. Every gate step had already finished and written its output.

## On/off pairs

### 1a. Slice caps (`sor.parent.child_caps`), v1_22, TWAP parent of USD 500k behind IOC

On arm: `child_caps: {band_usd: 50000, printed_window_s: 60}` (ASSUMED values).

| | Off | On |
|---|---|---|
| Orders | 576 | 305 |
| Bybit IOC orders | 291 | 3 |
| Bybit post-only orders | 8 | 15 |
| Fills | 554 | 574 |
| Hedge chains | 277 | 287 |
| Largest Bybit child | USD 167,330 | USD 50,009 |
| `PARENT_SLICE` rows | 301 | 309 |
| `MARGIN_STATE_TRANSITION` rows | 596 | 36 |
| Position at the end, each side | 3,310 SOL | 3,310 SOL |
| Equity at mids, USDT | −210.46 | −179.83 |

The cap held: no child above USD 50,000 at the touch (the USD 9 over is the child's limit price against the touch the cap is applied at). 30 of the compared files differ, as expected when child sizes change.

Gap: `PARENT_SLICE` rows carry which cap bound each slice (`binding_cap`, `desk_caps`), but those rows are only counted in the manifest and written to no file. So this pair cannot show which cap bound each slice. Not fixed here.

### 1e. Hedge clock from the venue's time (`oms.hedge_clock_venue_time`), v1_20

Equal to the off arm in every file; only the settings hash differs. The window has no hedge chain on v1_20 (one signal, no fill), so this pair shows identity only. The measurement needs the full day (Step 2).

### 1c, 1f, 1b on v1_20 (one shared off arm)

| Switch | Files that differ from the off arm | What differs |
|---|---|---|
| `oms.order_purpose` | settings hash only | no order in the window carries a purpose that would change |
| `oms.session_limits.loss_stop_abs_usdt` (−50 USDT session and per venue, ASSUMED) | `session_limits_and_stops.json`, manifest | the new `absolute_loss` block: the limits, lowest P&L 0, labelled "limits ASSUMED until the owner sets them". No stop fired |
| `sor.route_checks` | `session_route_decisions.jsonl`, manifest (route chain head) | the fixed route is recorded as not eligible, with `ACCOUNT_NOT_CONFIRMED:NOT_EVALUABLE` and `POSITION_MODE_MISMATCH:NOT_EVALUABLE` (a replay has no account). Routing is `shadow`, so orders and fills are unchanged |

1c writes `unwind` where the session's existing purpose is `residual`; the instruction's word and the code's word name the same order.

### 1g. Parent amend (`sor.parent.amend`), v1_22, the 1a parent

On arm: the target cut from USD 500k to USD 300k, 1,200 s after the parent opened.

| | Off | On |
|---|---|---|
| Parent target, SOL | 4,989.5 | 2,998.6 (after the amend) |
| Parent filled, SOL | 3,310.0 | 2,998.56 |
| `PARENT_AMENDED` rows | 0 | 1 |
| `PARENT_SLICE` rows | 301 | 24 |
| Bybit IOC orders | 291 | 1 |
| Bybit post-only orders | 8 | 16 |
| Hedge chains | 277 | 435 |
| Position at the end, each side | 3,310.0 | 2,998.56 SOL |
| Equity at mids, USDT | −210.46 | −165.36 |

The amended parent stopped at its new target (0.035 SOL short, below the lot). With the smaller target the parent was no longer behind its schedule, so it stopped sending IOC children and filled passively. The rows before the amend are the same in both arms (the first differing economic event is row 1,015).

Only a reduction is applied. An increase is refused and recorded (`PARENT_AMEND_REFUSED`); the unit tests cover it, this pair does not.

### 1g. VWAP profile loaded from recordings (`sor.parent.algo.profile_sessions`)

A VWAP parent given the same day's recording as its profile was declined: `PARENT_DECLINED` 1 (look-ahead), 0 orders. This is the guard working. The positive case (a profile from an earlier day giving the same schedule as the pasted shares) needs two recorded days. Only 29 Oct is on this machine, so it is NOT RUN here; it belongs to Step 2 on the Tokyo host (30 Oct with the 29 Oct profile).

## Findings

1. The first 180 minutes of 29 Oct hold no v1_20 fill. Every v1_20 pair here shows identity or a record-only difference. The effect of 1c, 1e and 1f on trading is not measured until the full day runs (Step 2).
2. The absolute loss stop has no owner value. The pair used −50 USDT, ASSUMED (build session, 7 Dec). Owner decision open.
3. `out/integration/sor_desk_5dec/tokyo_fix/vwap_profile.py` now duplicates `volume_profile(sessions=...)`. It is left in place because the 6 Dec results name it; it moves to `discarded/` when the owner says.
4. `PARENT_SLICE` rows are written to no file (see 1a).

## Added in this order

| Kind | Added | Reason |
|---|---|---|
| New source files | none | |
| New classes | none | |
| New functions | none | every item changes an existing function |
| New value | `emergency` for `oms.order_purpose` | 1c: an order sent by a kill switch or breaker is told apart from a hedge |
| New operator action | `clear_liquidation_alarm` | 1d: the alarm had no named reset |
| New attributes | `OMS._maker_exec`; session `account_facts`, `_margin_last`, `_loss_abs_base`, `_loss_abs_min`, `_sor_amended`, `_sor_profile`, `_sor_prints` | state the changed functions need between calls |
| New config keys (all off by default) | `sor.parent.child_caps`, `oms.hedge_clock_venue_time`, `oms.order_purpose`, `oms.session_limits.loss_stop_abs_usdt`, `sor.route_checks`, `sor.parent.amend`, `sor.parent.algo.profile_sessions` | one switch per item; 1d has none |
| New ledger events | `PARENT_AMENDED`, `PARENT_AMEND_REFUSED`, `PARENT_PROFILE_LOADED` | 1g records |
| Tests | 20 (1a 1, 1e 4, 1d 1, 1c 4, 1f 5, 1b 1, 1g 4), hand-calculated | |

The `Switch` registry row for `sor.parent.child_caps` was missed in the 1a commit and is added with Step 5.
