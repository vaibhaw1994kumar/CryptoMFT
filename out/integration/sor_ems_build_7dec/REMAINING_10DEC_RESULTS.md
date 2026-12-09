# The six unbuilt items of the 7 Dec build (10 Dec 2026)

Owner, 10 Dec: **"Yes, build them"** (the six items left open in `AUDIT_8DEC.md` section 6.5: 1a, 1c, 5b, the plan score's residual and deadline terms, 13a, 2.4).
Source of each requirement: the build instructions (`Build Instructions Institutional SOR, EMS and Hedge-Cost Model.docx`, 7 Dec) and the Implementation Plan PDF they complete (gap table rows 2 and 3, "The decision objective", "Tier 2: the arrival table").
Rules: every item is its own switch, OFF in every profile (v1_20 untouched), own tests, gates (the gate test files, v1_18 3-hour identity, G0), own commit, pushed. EXPLORATORY for any figure.

## Reuse notes (written before any code)

How I searched: `grep -rn` over `src/crypto_stat_arb` and `src/new_backtest` for each item's names (child_caps, CHILD_MARKET_SHARE, purpose_of, order_purpose, stp_mode, self_cross, PLAN_WEIGHTS, unknown_term_bps, residual_risk_usd, REGIME_DIMS, row_for, arrival_samples, strategy_parents, _open_parent, _parent_holds_sync_all), then read each hit.

### 1a. Child caps per instrument and purpose (plan, gap row 2: "Caps are settings per instrument and purpose")
- EXISTS: `session.TradingSession._sor_slice` applies `sor.parent.child_caps` = {band_usd, printed_window_s} (Step 1a, 7 Dec): band, 10% of printed volume, 10% of depth inside the cap, at `ems.venue_selector.CHILD_MARKET_SHARE`; validated in `TradingSession.__init__` (session.py ~569). One setting for every instrument and purpose.
- CHANGE: `child_caps` also takes `printed_share` and `depth_share` (default CHILD_MARKET_SHARE, so the same numbers) and `overrides`: a list of {instrument?, purpose?, and any of the four values}. The most specific match wins (instrument and purpose, then purpose, then instrument, then the base). The record (`desk_caps`) says which setting applied. Absent keys = exactly as before.
- NEW: one function in session.py, `_child_caps_setting(desk, instrument, purpose)`, the resolution rule (pure). No file, no class.
  - As built: the rule is public, `child_caps_setting`, because the tests call `TradingSession._sor_slice` on a fake object. Two small helpers sit beside it: `child_caps_problem` (the validation, reused at session start) and `child_caps_window_s` (the longest printed window, which `sor_note_trade` keeps prints for). Also the constant `CHILD_CAP_VALUES`.

### 1c. Full order identity and an internal cross check for every flow (plan, gap row 3)
- EXISTS: purpose on every OMS order (`execution.order_purpose` / `residual_policy.order_purpose`, Step 1c; oms.py ~4271); the venue self-trade mode chosen by purpose (`capabilities.stp_mode`, used by `testnet.py`); a venue's self-trade cancel read once (`oms.self_trade_expired`, `private_stream.py` label stp_cancel); `sor.self_cross_preference` (D9): a desk parent's price prefers not to reach our own resting quote (`session._sor_self_cross_cap`). `CanonicalOrderRequest` carries purpose (empty = not in to_dict).
- CHANGE: `CanonicalOrderRequest` and `RoutingInstruction` gain `strategy_id` and `risk_class` (empty = not in to_dict: identity). New switch `oms.order_identity` (OFF): the OMS fills both on every order (strategy id from the opportunity; risk class reducing, increasing or emergency, from the same flags the purpose follows), and runs the internal cross check: a taker order that would reach our own resting order of ANOTHER plan on the same venue and instrument, opposite side, is handled by its risk class: a risk-increasing order is not sent (SELF_CROSS_REFUSED); a risk-reducing or emergency order cancels our conflicting resting order first and goes (SELF_CROSS_CANCELLED_RESTING). The venue mode stays the backstop.
- NEW: one OMS method, `_self_cross_check`. No file, no class.

### 5b. The arrival table's three missing buckets (plan, Tier 2: size over depth inside the cap, book age at decision, hour of day)
- EXISTS: `ems.layer.fit_dynamic_cap_table` (arrival cells "<dimension>:<bucket>" over `metrics.REGIME_DIMS`), `new_backtest.impact_prep.arrival_samples(..., regimes=True)` (the samples and their regime cells), `DynamicCapTable.row_for(..., fallback_to_all=True)` (thin cell -> "all", labelled extrapolated), `oms._estimate_regime_cells` (the decision's cells, record only).
- CHANGE: `metrics` gains the three features with the plan's fixed starting buckets (ASSUMED): size over depth inside the cap (<5%, 5-10%, 10-25%, >25%), book age (<50 ms, 50-200 ms, >200 ms), hour of day (six four-hour blocks, UTC). The fit validator accepts them as dimensions; `arrival_samples` labels each sample with them (new flag `--features`); `_estimate_regime_cells` looks them up at the decision. Record only, as the rest of the estimate. Without the flag and with a table that has no such cells: exactly as before.
- NEW: `metrics.ARRIVAL_FEATURES` (constant) and `metrics.arrival_feature_bucket` (function). No file, no class.

### Plan score: priced residual and an ageing deadline term (plan, "The decision objective")
- EXISTS: `ems.venue_selector.split_hedge(..., plans=...)` scores J = cost x expected + tail x tail + residual x residual_share + deadline x P(miss) (+ unknown_term_bps). The residual term is a SHARE (no price) and the deadline term is 0 or 1. The OMS's estimate already prices residual risk (`oms._decision_estimate`: z sigma sqrt(T) q P, sigma from `_vol_1s`).
- CHANGE: `plans` takes an optional `risk_pricing` {sigma_bps_per_sqrt_s, z, half_life_s, age_s}. With it, residual = residual_share x z x sigma x sqrt(deadline) (bps), and deadline = P(miss) x z x sigma x sqrt(deadline) x 2^(age / half_life) (the exposure's age raises completion's weight, Almgren-Chriss half-life). The OMS passes sigma from `_vol_1s` and the chain's age when `execution.hedge.plan` sets `risk_pricing` (z and half_life_s, ASSUMED). Absent = J exactly as before.
- NEW: none (a block inside split_hedge; a few lines where the OMS builds `plans`).

### 13a. Several parents at once, priority order and shared reservations (instructions 13a)
- EXISTS: `ExecutionLayer._open_parent` takes a `priority` and a strategy_id (`sor.strategy_parents`), places every parent's hold in priority order (`_parent_holds_sync_all`). The session runs ONE parent (`self._sor_parent_cfg`, one dict; the slice state is per session).
- Read (10 Dec): the session's parent state is about 25 fields on `TradingSession` itself.
  - The fields: `_sor_parent_cfg`, `_sor_parent_state`, `_sor_parent_id`, `_sor_volume`, `_sor_first_ns`, `_sor_amended`, `_sor_profile`, `_sor_algo`, `_sor_slice_k`, `_sor_expiring_since`, `_sor_last_send_ns`, `_sor_sends`, `_sor_adaptive_*` (5), `_sor_room_out`, `_sor_below_min`, `_sor_breaker_held`, `_sor_start_after_ns`, `_sor_anchor_ns`, `_sor_drifting` and `_sor_prints`.
  - The layer's observer also holds ONE `parent_order`, `schedule` and `schedule_t0`.
  - `_sor_step` opens, slices, amends and expires that one parent; `sor.parent` is one dict in the profile.
  - The layer already holds several parents: `_open_parent` takes a priority and a strategy id, and `_parent_holds_sync_all` places every parent's hold in priority order. What is missing is the session side.
- CHANGE (proposed, not built): `sor.parents`, a list of parent blocks (each with a priority and a strategy id). The session keeps one state object per parent instead of the fields above, and `_sor_step` loops over them in priority order. Shared over all parents: one print window, one margin room and one breaker hold. Each parent keeps its own schedule, slice count, amend and expiry. The observer's single `parent_order`/`schedule` becomes a map by parent id. With one parent (`sor.parent`, as today), the output is unchanged.
- NEW: one class, the per-parent state (a dataclass in session.py, e.g. `SorParentRun`). There is no existing object to put these fields in, because the layer's intent holds the order, not the session's pacing state. **A new class needs the owner's yes: asked.** Owner, 10 Dec: **"yes build 13a and 2.4 as proposed"**.
- As built (differs from the proposal in one place): each parent keeps its OWN print window (its lookback volume and its participation counts), not one shared window. The prints are a parent's own forecast of the volume it may take; a shared window would let one parent's lookback start another's. Shared over all parents: the margin room (`child_caps`), the breaker hold and the plan pairing. The observer's single parent fields are swapped in and out per parent (load, step, save), not made into a map, so the one-parent code path is unchanged.

### 2.4. Kill and restart at three points in a replay (instructions Step 2.4)
- EXISTS: restart reconciliation (`session` / `oms` restart path, E0 13 Nov), `operations.persist_stops`, the testnet `restart_reconcile` drill, unit tests.
- Read (10 Dec):
  - The OMS restart path is the live one. Plans are persisted to `ParentPlanStore` (sqlite). `OMS.reconcile_account_after_restart(venues, now)` asks each venue for `account_snapshot(since_ns)` (`sdk.py`, `plan_store.VenueAccountSnapshot`). It books what happened while the process was down once, and holds new risk until venue and OMS agree.
  - The unit tests restart an OMS over scripted venues: `test_fill_triggered.RecoveryAfterRestart`, three cases, a hedge awaiting its answer, a hedge filled while down, a hedge not filled while down; `test_core_hedge_scenarios` case 5 and the late-fill case; `test_financing_restart`. The testnet `restart_reconcile` drill (`paper_live.py`) is the venue-side evidence.
  - The replay has no restart: `session_replay` builds ONE `TradingSession` (no plan store by default) over `QueueAwareVenueAdapter`s, and the simulated adapter has no `account_snapshot`.
- CHANGE (proposed, not built): `batch_backtest session --restart-at before_send|after_send|fill_before_hedge:N`.
  - The replay runs with a plan store in the run folder.
  - At the N-th such point it stops the session:
    - before_send: the hedge intent is built, but the order is not handed to the venue;
    - after_send: the venue has the order, but its answer is not delivered;
    - fill_before_hedge: the venue's maker fill is not delivered.
  - It then builds a NEW `TradingSession` from the same settings and plan store over the SAME simulated venues, feeder and clock, and calls `reconcile_account_after_restart` with the simulated venues' own snapshots.
  - After that the replay goes on.
  - Report: recovered state against the uninterrupted run (duplicate orders 0, fills booked once, position = sum of executions, the hedge sent exactly once, residual and its age).
- NEW: no file and no class.
  - New functions: `QueueAwareVenueAdapter.account_snapshot` (from the simulator's own order and execution records), one restart driver in `session_replay.py`, and the three trigger hooks.
  - This is a STRUCTURAL design choice: the session, strategy, layer and observers are rebuilt mid-run, and the run's ledger files are split in two and joined. The 8 Dec audit called it structural. **Asked.** Owner, 10 Dec: **"yes build 13a and 2.4 as proposed"**.

## Results (10 Dec)

Every switch below is OFF or absent in every profile; v1_18, v1_20, v1_21 and v1_22 do not set any of them (each item has a test that says so). EXPLORATORY: no item produces a P&L figure.

### 1a. Child caps per instrument and purpose: BUILT
- `sor.parent.child_caps` also takes:
  - `printed_share` and `depth_share`, each in (0, 1]; the default is `CHILD_MARKET_SHARE`, 10% each, as before;
  - `overrides`, a list of {instrument?, purpose?, any of band_usd, printed_window_s, printed_share, depth_share}.
- The most specific override wins: instrument and purpose, then purpose, then instrument, then the base. A tie goes to the first listed.
- Refused at start: an override that names neither an instrument nor a purpose; a purpose outside `ems.intent.PURPOSES`; a pair given twice; a share above 1; an unknown key.
- `sor_note_trade` keeps prints for the LONGEST window of the base and the overrides, so each parent counts its own window.
- The slice record gains `desk_caps_setting` (the values used and which override) only when shares or overrides are given. The base alone writes the record exactly as before.
- No new config key at the top level: `sor.parent` is ANY in `config_schema`, and its keys are checked at session start.
- Test: `tests/test_phase3.py::SorPart7Fix::test_step1a_child_caps_per_instrument_and_purpose`. Same book as the Step 1a test, hand-calculated:
  - base: depth binds at 25;
  - depth_share 0.2: prints bind at 30;
  - instrument override: prints 5% x 300 = 15;
  - instrument and purpose (exit): depth 4% x 250 = 10;
  - purpose beats instrument: band 4000 / 200 = 20;
  - plus the tie rule, the window rule and eight refused settings.

### 1c. Full order identity and an internal cross check: BUILT
- `CanonicalOrderRequest` gains `strategy_id` and `risk_class`, and `RoutingInstruction` gains `risk_class`. Empty = not in `to_dict`, so the record is as before.
- Switch `oms.order_identity` (profile `oms.order_identity`, core `oms.residual.order_identity`, `config_schema` entry). When on:
  - Every order the OMS sends carries its strategy id and its risk class: emergency (a flatten plan), reducing (risk-reducing at routing or reduce-only: the flags the rate tier follows), else increasing.
  - Before a taker order goes, `OMS._self_cross_check` looks for our own resting orders of ANOTHER plan that the order's limit reaches: same venue and instrument, other side; no limit reaches every one.
    - Increasing: not sent. The order ends REJECTED with `self_cross_refused`, recorded as `SELF_CROSS_REFUSED`.
    - Reducing or emergency: each such resting order is cancelled first (`urgent_cancel`, its whole amend lineage), then the order goes (`SELF_CROSS_CANCELLED_RESTING`). The cancel may still be in flight when the taker arrives; the venue's self-trade mode stays the backstop.
  - Maker (post-only) legs are not checked: they cannot cross.
- Tests: `tests/test_core_hedge_scenarios.py::GapRow3OrderIdentityAndSelfCross` (4). Plan A's bid 2.0 @100.0 rests on BYBIT.
  - A risk-increasing taker sell capped at 99.0 is not sent, and plan A is untouched.
  - A flatten sell cancels plan A's bid (one cancel) and is sent, labelled emergency.
  - Off: no label and no check; both sells are sent as before.
  - The switch is off in every profile.

### 5b. The arrival table's three missing features: BUILT
- `metrics.ARRIVAL_FEATURES` holds the plan's fixed starting buckets (ASSUMED):
  - size over depth inside the cap: <5%, 5-10%, 10-25%, >25%; no depth counts as infinite;
  - book age at the decision: <50 ms, 50-200 ms, >200 ms;
  - UTC hour, in six 4-hour blocks.
- `metrics.arrival_feature_bucket` and `metrics.arrival_features` put a value in its bucket.
- `ems.layer.fit_dynamic_cap_table` accepts `<feature>:<bucket>` cells, with the feature's own bucket names only.
- `impact_prep.arrival_samples(features=True)` (CLI `--features`) labels each kept sample by its DECISION's buckets.
  - Size over depth needs `--reject-rule-from`, the only path with a cap. Without it that feature is unbucketed and counted.
  - The table document carries the cuts, labelled ASSUMED.
- `OMS._estimate_regime_cells` adds, when the table has feature cells, each venue's buckets at the hedge decision and their cells: its allocated size over its depth inside the cap; its book's age since the last local receive; the hour. Same fallback to "all", labelled extrapolated. Record only.
  - A table without feature cells gives the estimate as before. The tercile part moved, unchanged, into `_estimate_regime_tercile_cells`.
- Tests:
  - `tests/test_impact_fit.py`: two tests, the samples by hand under the reject rule, and the buckets and the fit's names.
  - `tests/test_core_hedge_scenarios.py::Step5HedgeCostEstimate::test_10dec_the_three_arrival_features_are_bucketed_per_venue_and_looked_up`: BINANCE 0.8 / 1.3 is gt25pct, 30 ms old; OKX 1.2 / 9.4 is 10to25pct, 150 ms old; a thin cell falls back.

### Plan score: priced residual and an ageing deadline term: BUILT
- `execution.hedge.plan.risk_pricing` {z, half_life_s, label} is optional; `ems.config` validates it. Absent = J exactly as before.
- When set:
  - The OMS passes sigma from the hedge venue's 1-second mid changes (`_vol_1s`, at least 10 samples; the once-a-second sampler then runs with the plan score too) and the exposure's age, measured from the plan's residual clock or the chain's opening.
  - `ems.venue_selector.plan_risk_pricing` sets unit = z x sigma x sqrt(deadline), in bps.
  - residual_bps = residual share x unit.
  - deadline_bps = P(miss) x unit x 2^(age / half_life).
  - J uses them in place of the bare share and the 0/1 miss. Each candidate records both terms; the choice records sigma, unit and the age factor.
  - No sigma yet: said (`missing`), and J is the unpriced score.
- With pricing, the weights `residual` and `deadline` are multipliers on bps (1 = as priced). Without pricing they stay bps per unit of share or probability, as before.
- Tests: `tests/test_core_hedge_scenarios.py::Step7PlanChoiceAtTheHedge`, two tests.
  - sigma 2.0 and z 1.645 over the 2 s deadline give unit 4.6528 bps. P(miss) = 1 at 3 s of latency. J by hand for the three eligible candidates: 37.7305, 43.4647 and 28.4974, and split@70 wins.
  - No sigma gives the unpriced J.
  - Age factor 4 at two half-lives.
  - The setting is refused unless z, half_life_s and label are given.
  - Absent in every profile.

### 13a. Several parents at once: BUILT (owner 10 Dec: "yes build 13a and 2.4 as proposed")
- Setting: `sor.parents`, a list of parent blocks, each with a `name` and an optional integer `priority`. OFF: no profile sets it, and `sor.parent` works as before.
- Refused at start (`session.sor_parents_problem`): `sor.parent` and `sor.parents` together; an empty list or a non-dict entry; a missing or repeated name; a priority that is not an integer. With more than one parent, also refused: a parent without an `algo`, and parents with different `child_rules`. Parents whose children keep different resting lives (`child_max_age_s`, default the slice interval) are refused too, because the OMS holds one child lifetime.
- Order of the steps: risk-reducing parents first, then priority (lower first), then the list order. The layer gets each parent's priority (`_parent_priority`), so the holds are placed in that order.
- One parent given as a one-element list behaves as `sor.parent`.
- Tests (written first, by hand): the setting rules; three parents (a priority 1, b priority 0 rebalance, c starting after 600 s) open in order b, a, with c still waiting, each on its own fields (USD 200k / 72.68 = 2751.79 -> 2751.7 and USD 500k / 72.68 = 6879.47 -> 6879.4, floored to the 0.1 lot; purposes rebalance / entry); the schema and that no profile sets the key. `tests/test_phase3.py`.
- Smoke (`step13a_smoke/SMOKE.md`, 29 Oct, first 30 min, v1_22, EXPLORATORY):

| Arm | Result |
|---|---|
| one (`sor.parent`) | 1 parent opened and ended; 8 slices; 121 orders; +997.4 / -997.4 SOL |
| one_as_list (`sor.parents: [a]`) | identical to `one` on all 28 output files; only the manifest differs |
| two, default lifetimes | refused at start: lifetimes 150 s and 225 s |
| two (b with `child_max_age_s` 150) | 2 parents opened and ended; 16 slices; 192 orders; +1496.1 / -1496.1 = 997.4 + 498.7 |

- Gate `gates/r6_13a`: v1_18 3h identity 26/26, G0 PASS, tests 3170 passed, 2 failed (`test_live_feed_a9` timing, host loaded; see below).

### 2.4. Kill and restart inside a replay: BUILT (owner 10 Dec: "yes build 13a and 2.4 as proposed")
- `batch_backtest session --restart-at before_send|after_send|fill_before_hedge:N|never`. Opt-in only: the CLI flag; no profile sets it, and absent it no plan store is opened (identical outputs).
- As built, against the proposal:
  - The kill points count maker (post-only) orders.
  - after_send kills before the step's reports go out, so every other arrival of that step still reaches its venue.
  - The event in hand at the kill goes to the new process when the dead process had not taken it in (found: without this, a dropped Binance diff left the copied book in a sequence gap).
  - Refused with `--restart-at`: own_take_decisions, an `--impact` level 3 overlay and the paper processing clock. They hold further references to the session that the driver does not rewire.
- The ledger split is in each killed process's `restart_process<k>/` (its ledger events and economics). The join: the second process re-books every order of the first from the plan store (one aggregate per order). The run's own files are therefore the joined ledger. Checked per order, it is exact; concatenating the two files would double-count.
- Results (29 Oct, 60 min, v1_22, one TWAP parent; `step24_restart/RESULTS.md`, EXPLORATORY):
  - No duplicate order ids.
  - Every fill booked once.
  - Ledger position = venue position = the sum of executions.
  - The recovered fill hedged once (hedge fill = maker fill, residual 0).
  - Up to the kill, the first process's ledger equals the uninterrupted run's ledger, less only the reports the kill dropped (and, at fill_before_hedge:3, the hedges the uninterrupted run made from them).
- **Three findings for the owner** (nothing changed for them):
  1. The SOR parent restarts from zero, so the run over-executes: 1329.3 SOL bought against a 997.4 target at after_send:3.
  2. Recovered resting maker orders are left at the venue after their plans close.
  3. An order the venue never saw (before_send) keeps new risk held to the end of the run.
- Gate `gates/r6_24`: v1_18 3h identity 26/26, G0 PASS; tests 3177 passed, 3 failed (`test_live_feed_a9` timing under load; the file passes alone, 33).

### 2.4 finding 1 fixed: the SOR parent resumes after a restart (owner 10 Dec: "Parent over-execution", "Resume the parent", "go with your recommendation, accelerate and close")
- Switch `sor.resume_after_restart`: absent = off in every profile, so pinned v1_20 is unchanged. It has a config_schema entry, a schema test and a smoke run (the step24_resume arms).
- How it works:
  - The plan store saves each parent (session_stops row `sor_parent:<name>`) whenever its state changes.
  - After a restart, no parent opens until the restart check has run.
  - The parent is then resumed under its own id, deadline and schedule.
  - Done = the venue-confirmed fills of its restored plans.
  - Its restored orders that are still live count as its increments again.
- Results (29 Oct, v1_22, one TWAP parent; EXPLORATORY; `step24_restart/RESULTS.md`):
  - after_send:3, fill_before_hedge:3 and fill_before_hedge:20 end at exactly 997.4 SOL (target 997.4; before: 1329.3 / 1046.9 / 1069.3).
  - Switch off: identical to before on all 31 files.
  - With the coordinator's fixes 2 and 3 on as well (25 min), before_send:3 also ends at 997.4. In every killed arm the gate is open at the end and nothing is left resting.
- Findings 2 and 3 were fixed by the coordinator session (core 25015f2, outer 18416b1).

### Commits (10 Dec, all pushed, 0 ahead)

| Item | Core | Outer | Gate folder | Tests (parallel run) | v1_18 3h identity | G0 |
|---|---|---|---|---|---|---|
| v1_20 processing-time values, re-pin bcf3e970 | (a4ec48c, 9 Dec) | a95aa96 | gates/v120pt | 3157 passed, 2 a9 timing | 26/26 | PASS after commit |
| 1a | 9488905 | b0adc97 | gates/r6_1a | 3156 passed, 4 a9 | 26/26 | PASS |
| 1c | f97605f | 0b05349 | gates/r6_1c | 3159 passed, 5 a9 | 26/26 | PASS |
| 5b | a245a06 | dd6c43a | gates/r6_5b | 3163 passed, 4 a9 (passes alone) | 26/26 | PASS |
| plan score | 33028e1 | 34fd196 | gates/r6_plan | 3167 passed, 2 a9 (passes alone) | 26/26 | PASS |
| 13a | bb00599 | 4d971cc | gates/r6_13a | 3170 passed, 2 a9 | 26/26 | PASS |
| 2.4 | 07095cc | bfeb36e | gates/r6_24 | 3177 passed, 3 a9 (passes alone, 33) | 26/26 | PASS |
| 2.4 fix 1 (parent resume) | 7327a6e | 295839b (swept into the coordinator's report commit; see step24_restart/RESULTS.md) | gates/r6_24p | 3225 passed, 3 a9 (passes alone, 33) | 26/26 | PASS |

- Every failure is in `test_live_feed_a9` (recorder timing and backlog thresholds). Two gates and the other session's replays ran at once, so the host was loaded.
  - 10 Dec control: the same tests fail on the committed heads.
  - For 5b and the plan score, the file passes alone (33 passed).
  - For 1a and 1c, the file also failed one timing test when run alone, under the same load.
- Smoke runs for the new keys: none run separately. Each key is exercised by its tests through the real config path. `oms.order_identity` goes through `apply_profile` and `config_schema` (the test that checks the switch is off in every profile loads every profile). `plan.risk_pricing` goes through `ems.config` validation. No replay was run with either key on: no profile sets them.
- Each item was committed from its own snapshot (`git update-index --cacheinfo`). Each item's tree had the earlier items' files as priors.

## Added in this order

- New files: none (this results file and the gate output folders are results).
- New classes: `session_replay.ProcessKilled` (2.4: an empty Exception subclass that carries the kill to the event loop; covered by the owner's yes for 2.4 as proposed). `session.SorParentRun` (13a; owner's yes 10 Dec): one parent's own state, loaded into and saved from the session around each step.
- New functions:
  - `session.child_caps_problem`, `child_caps_setting`, `child_caps_window_s` and the constant `CHILD_CAP_VALUES` (1a): the override rule, its validation and the print window.
  - `OMS._order_risk_class`, `OMS._self_cross_check` and the constant `ems.intent.ORDER_RISK_CLASSES` (1c): the label and the internal cross check.
  - `metrics.arrival_feature_bucket`, `metrics.arrival_features`, the constant `ARRIVAL_FEATURES` and `OMS._estimate_feature_cells`. `OMS._estimate_regime_tercile_cells` is the old body, moved (5b).
  - `ems.venue_selector.plan_risk_pricing` (plan score): the priced terms.
  - 2.4: `QueueAwareVenueAdapter.account_snapshot` (the simulated venue's account); `session_replay.parse_restart_at`, `write_restart_processes`, the constant `RESTART_POINTS`, the exception `ProcessKilled` (a bare Exception subclass, the kill signal), and the `SessionReplay` methods `_restart_arm`, `_restart_disarm`, `_restart_process`, `_restart_refeed` and `_restart_outcome`; CLI `--restart-at`. New fields: `DeterministicVenueAdapter.executions` / `order_meta`. Results reader `step24_restart/join_check.py` (reads output files only).
  - 13a: `session.sor_parents_problem` (the setting's rules); `TradingSession._sor_parent_setup` (the old one-parent setup block, moved unchanged); `_sor_load_front` (which parent's fields the session shows between steps); `_sor_step_one` and `_sor_note_trade_one` (the old `_sor_step` and `sor_note_trade`, renamed; the old names now loop over the parents); the constants `SOR_RUN_SESSION_FIELDS`, `SOR_RUN_OBSERVER_FIELDS`, `SOR_RUN_ACTIVE`.
- New fields:
  - `CanonicalOrderRequest.strategy_id` / `risk_class`, `RoutingInstruction.risk_class` and `ResidualPolicy.order_identity` (1c);
  - `impact_prep.arrival_samples(features=)` and CLI `--features` (5b).
- New config keys: `sor.parents` (13a; config_schema entry, test, smoke); `oms.order_identity` (with a config_schema entry); `execution.hedge.plan.risk_pricing` (checked in `ems.config`); keys inside `sor.parent.child_caps` (checked at session start).
- 2.4 fix 1 (parent resume): no new file, class or table. New functions:
  - `ExecutionLayer.parent_record`, `resume_parent` and `_parent_register` (the registration code of `_open_parent`, factored out unchanged);
  - `IntentObserver.resume_increment`;
  - `TradingSession._sor_persist`, `_sor_resume_all` and `_sor_resume_one`;
  - `session.sor_resume_problem`.
  - New parameter: `ExecutionLayer._create(intent_id=)`. New config key: `sor.resume_after_restart` (config_schema entry, test, smoke).
