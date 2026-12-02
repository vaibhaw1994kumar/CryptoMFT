# W12 batch 1, items 2, 4, 5, 6 and 7 (3 Dec): built behind switches that are OFF; v1_18 unchanged

- **Source:** the W12 review session's batch on the owner's "Yes, send them" (`out/integration/w12_phase3/BACKTESTER_STATUS_2DEC.html`); items 1 and 3 are in `item1/` and `item3/`.
- **The user (3 Dec):** "we need to accelerate without losing the functionalities, trim the batch with unnecessary steps". So:
  - one gate run for the five items;
  - tests written first, then only the directly touched test files;
  - no separate revert-check copies;
  - no on-vs-off measurements (the 3-hour window has no fills; full days take about 17 minutes each). The commands are listed at the end.
  - Stale text is listed with its location, not edited.
- Every finding below was re-checked in the code before the change.

## Item 2: the recorded path honours what the profile marks (three switches, OFF)
| Switch (profile key) | Finding (re-checked) | Built |
|---|---|---|
| `recorded_truth_books` | `session_replay.py`: the truth books were skipped when `recorded`. | The venue-truth books are built from the recorded events at their exchange times (`recorded_truth_stream` and `truth_apply_recorded`, a thin adapter of core events to the truth-book rule). Taker arrivals and PostOnly checks read them. |
| `session_cancel_time_basis` | `cancel_time_basis` was read only by the old engine; the session removed a cancelled order at the cancel's host arrival. | With `exchange`, the adapter holds the cancel. It takes effect before the first venue event stamped at or after its arrival time, as the old engine does. A print stamped before it still fills the order. The answer goes out with that event, and a cancel whose order filled meanwhile is dropped. |
| `session_equal_time_policy` | `equal_time_policy` was read only by the old engine; the session fired the timers due at an event's time first (cancel-first). | With `market_first`, the shared feeder runs the timers before the event's time, gives the venue the event, then runs the timers due at that time. |

- All three are refused on the old engine (it has its own rule) and in paper (not wired there).
- **Inert keys** (the session runtime reads none of them; re-checked): `valuation`, `equity_bridge`, `entry_guard`, `placement_book`, `data_manifest`, `calibration`, `postonly_reject_model`.
  - Labelled "OLD ENGINE ONLY" in the switch table and the mandatory-control notes. Those notes reach no output (`switch_table` has no caller; the mandatory notes appear only in refusal messages).
  - Listed in `profiles.SESSION_RUNTIME_IGNORES`, with a test that the session code reads none of them.
  - v1_18's own comments are pinned: see the owner list.

## Item 4: fault injection from the command
- `batch_backtest session --hedge-faults` and `--hedge-thin-book LEVELS:QTY,...` are opt-in and need `--case`. Without them the replay is called exactly as before.
- **A static outage of kind `full` is now refused** (it used to run as a gateway outage), when injection is on.
- **"Partial hedge":** the replay docstring now names the thinned hedge book (partial_prob is refused). The **manifest's** own sentence is written into every run, so changing it is a re-pin: owner list.

## Item 5: markouts (OFF or default-equal)
- `markout_resolve: exact`: the plain tracker resolves at each horizon, on the mids before the next event (the replay calls it before each event; the touch-change trigger is off then). Default `touch_change` is today's behaviour. Replay only; refused in paper.
- `markout_mid_max_age_s`: the decomposed tracker's age rule, measured from each venue's last book message of any kind. Its inputs are passed only when it is set, so outputs are unchanged when off; the report states the rule.
- **The horizons are already a profile key** (`markout_horizons_s`, top level): 0.05, 0.1 and 0.25 s reach the config (tested). Nothing was built for it.

## Item 6: recording data reports (report only)
- `--recording-quality` writes `session_recording_quality.json`; off, nothing is built or written.
- **Real sequence gaps per venue:**
  - Bybit: `sequence_start` = the last update id + 1.
  - Binance: native `pu` = the last `u`.
  - A snapshot restarts the chain.
- The preflight's book checks run over the recorded books (`quality_preflight._BookAccumulator`), plus crossed-after-a-delta-message and the recorded quality flags. Nothing is blocked.
- The manifest's `sequence_numbers: SYNTHETIC` line is not touched (identity).

## Item 7: small fixes
- **RPI** (`rpi_flag_any_case`, OFF): `trade_is_rpi` reads native `rpi` only; the recorder writes Bybit's `RPI` in upper case. Part 1 of 29 Oct has 125 Bybit prints, all `RPI: false`. A recording with true values would change fills, so it stays behind the switch.
- **`load_keepalive_notes`** (`--keepalive-notes`, OFF): the book connections' control frames reach the session as feed-alive messages before the next event, as the live service applies them. This can change book-age blocks.
- **`effective_seeds.latency_seed`:** NOT changed. It reports `config.seed` (7) while the draws use `timing.seed` (11, re-checked), and the note is written into every run's manifest, so correcting it is a re-pin: owner list.
- **`queue_hold` is dead code (report only):** `ArbSessionStrategy.quote_targets` hard-codes `"queue_ahead": 0.0` (re-checked), and `decide_reprice` holds only when queue_ahead > 0. Not changed.

## For the owner: edits that change v1_18 output or pinned files (not made)
1. The manifest's "partial hedge" sentence (`session_replay.py`, the E2 line of `differences_from_backtester_loop`).
2. `effective_seeds.latency_seed` (`session_replay.py`, config_notes): report `timing.seed` for the latency draws.
3. The manifest's "STILL MISSING E1/E3" text (same list).
4. v1_18's yaml: `decision_status.requote` and the line-52 "S0 off" comment; the comments on the seven old-engine-only keys.
5. The `--dataset` default for the identity baselines (item 1): mar2024 today.

**Stale text not edited** (W12 report, not re-checked line by line): the SWITCHES notes for reprice, `hedge.schedule` and `feed_health`; the `runner.py:231` "margin not modelled" comment; the FUNDING_MARK_FALLBACK comment; the `docs/execution_realism.md` maker section (the old maker_sim); the B5 row QUOTE_NO_TARGET marked BUILT; the private_stream docstring.

## Owner decisions from item 3 (no change made)
- The unbanded MARKET unwind after the residual clock, on the plan-level path.
- The open unwind-exhausted plan that the breaker's flatten leaves alone.

## Tests and gates (one run for the five items, frozen copy `treeW2`, `gates_items_2_4_5_6_7/`)
- **Tests, written first:** `tests/test_session_replay.py` W12Item2 (4 + the inert-key check), W12Item4 (3), W12Item5 (3), W12Item6 (2), W12Item7 (2). The before-build logs are in each `itemN/tests_before_build.log` (all failed before, except today's-behaviour subtests).
  - Three test mistakes of mine were corrected on the way (a wrong expected count; a fixture without decomposed markouts; a test inheriting a slow class).
- **Directly touched test files:** test_session_replay, test_queue_adapter and test_session_breaker: **242 passed, 0 failed**.
- **v1_18 3-hour identity: 26/26 equal; G0: PASS 31/31.**
- **Smoke (not a measurement):** 30 minutes of 29 Oct with EVERY new switch on (`runs/smoke_all_on`, case `w12_all_switches_on_smoke`) ran to the end (exit 0). The manifest shows the switches on.
  - The recording report checked 16,749 Binance and 44,848 Bybit deltas: **0 real sequence gaps**.
  - `--keepalive-notes` fed **0 control frames**: the 29 Oct recording has no `wire.jsonl`, so the option is a no-op there.
- **Not run:** G1 and G3 (deferred, owner); full-day on-vs-off measurements (trimmed, user 3 Dec).
  - To measure one switch: `batch_backtest session perp_perp_maker_taker_v1_9 OUT --size 1 --gross 5 --recording <29 Oct> --date 2026-10-29 --dataset mar2024 --case <name> --set <switch>=true` against `identity_baselines_28nov/g3_v19_1sol`.

## Files
- **Core:** `simulation/queue_adapter.py` (held cancels, market-first ties, `trade_is_rpi(any_case)`), `session.py` (`markout_resolve`), `config.py` (old-engine labels).
- **Outer:** `new_backtest/session_replay.py`, `batch_backtest.py`, `backtester.py`, `profiles.py`, `tests/test_session_replay.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/w12_item2_20261203_000031/` (and the `*_before_item*` copies there).
