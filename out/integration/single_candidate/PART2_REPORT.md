# Single-candidate order, PART 2 (owner answers of 21 Nov): what is built, what waits for you

EXPLORATORY throughout. Nothing is committed yet; nothing pushed. Gates are in the last section.

## Built now

| Answer | What | Where |
|---|---|---|
| 1 | The 13 core documents restored (`git checkout`, core repo); they are no longer deleted in the working tree | core root |
| 1c (iii) | Repointed to the live core: the 4 core tests (subprocess `PYTHONPATH` = the directory holding the live packages), the 7 scripts (plus the printed commands in `build_maker_report.py`), `pyproject.toml` `wheel.packages` | core `tests/`, `scripts/`, `pyproject.toml` |
| 2 | Lifecycle registry `PROFILE_LIFECYCLE` (CANDIDATE v1_18; FROZEN_BASELINE v1_2, v1_9; ARCHIVED the other 18 arb files, the case file included; OUT_OF_SCOPE legacy_v0 and the two spot profiles). REFERENCE_PROFILES and CONTROL_PROFILES untouched; v1_1 stays CONTROL | core `config.py` |
| 2 | Every run's `release_identity` carries `profile_lifecycle`; an ARCHIVED one also `lifecycle_flag: ARCHIVED_PROFILE`, and the replay prints `ARCHIVED_PROFILE: ...` at start | `new_backtest/profiles.py`, `session_replay.py` |
| 3 | VENUE_TESTNET (paper with sends, testnet) refuses any profile that is not CANDIDATE, in `TradingSession` itself, so every order-sending path passes it once. Paper without sends runs any profile; its `paper_summary.json` gains `profile_lifecycle` with `candidate_evidence: false` for a non-candidate. Mainnet: no path exists (no ExecutionMode), so nothing to enforce yet | core `session.py`, `paper_live.py`, `cli.py`; `live_paper_setup` |
| 4 | `python -m new_backtest.batch_backtest session PROFILE OUT ...` (scope below). `--set` needs `--case LABEL`. `profiles.apply_overrides` is the one override parser; `effective_settings_sha256` (canonical JSON of the document after overrides) lands, with the overrides and the case label, in `release_identity` and in the run record (`profile` block). The profile FILE hash is unchanged. `compare_sessions` compares the effective hash when BOTH manifests carry it, so a run with overrides never equals a plain run; runs from before 21 Nov carry none and their comparisons are unchanged. `require_runtime(..., engine="session")` refuses a profile whose runtime is another engine (existing callers unchanged) | `batch_backtest.py`, `profiles.py`, `session_replay.py` |
| 4 | `out/integration/day1/run_day.py` is now a wrapper: it names the 29 Oct recording, the date and the data labels and calls the command; no copy of `--set`. `n_order/item9/run_mpa.py` runs through it unchanged | `out/integration/day1/run_day.py` |
| 5 | Economics in the session replay: profile key `session_economics` (default false). On: the core's `write_economic_artifacts` (economic_events.jsonl, economic_reconciliation.json, funding_report.json, borrow_report.json, transfers_report.json) and `economics_gate` (economics_gate.json). No file is named `session_*`. A failed gate is written and printed, it does not stop the run. **On in v1_18 only** (v1_18 file hash now `3405ab03...`) | `backtester.py` (config field), `session_replay.write_economics`, v1_18 |
| 5 | Paper and real-order: they already write the economics files (core runner `write_session_artifacts`); nothing changed there | |
| 5, guard A | 26 on/off and mode fields registered (including `maker.postonly_amend_cross`, `arb.block_on_toxic`); 118 switches now. Every other field of the nested blocks (90) carries a label in `PARAMETER_LABELS`: 5 APPROVED, 3 MEASURED, 82 ASSUMED. The test fails on a field that is neither registered nor labelled. The `do_not_quote` note is corrected (no profile file carries the block, v1_7 included) | `profiles.py`, `tests/test_single_candidate.py` |
| tests | New `tests/test_single_candidate.py` (12 tests). Updated for the CANDIDATE rule: `test_safe_config` (v1_6 now refused, v1_18 accepted), `test_forward_testnet_calibration` (origin `profile:test` refused, the candidate accepted), `test_paper_queue_sim` (real-order sessions built from the candidate; the account start-up checks are left out of that view test, they have their own tests), `test_core_accounting` (the case profile also differs in `session_economics`) | `tests/` |

Labels APPROVED: `arb.max_venue_imbalance_base` (owner 13 Nov production limits), `arb.fill_headroom_base` (v1_18 limits block says "now approved"; its `decision_status` still says DECISION_PENDING_CALIBRATION: please confirm), `arb.maker_venues` (strategy contract), `maker.dedupe_window_s` and `maker.evidence_window_ms` (owner-approved 7 Nov). MEASURED: `arb.expected_hedge_move_bps_ask`, `arb.adverse_table`, `arb.venue_ticks`. Everything else ASSUMED. The core-validated blocks (`oms.session_limits.*`, `hedge_faults.*`, `margin.*`, `breaker.*`, `feed_health.*`) are registered as whole blocks and their numbers are not yet labelled one by one: say if guard A should reach them.

## 1c report (deletion waits for your yes)

**(i) File lists:** `c1_file_lists.md` (generated by `c1_lists.py`, read-only). `src/` 171 tracked; nested `crypto_MFT_arb_platform/` 126 tracked (99 tests, 25 `src/new_backtest`, 1 docs, 1 scripts); core `tests/` 107 tracked files (61 top-level entries: 60 files and `platform_kit/`).

**(ii) Core `tests/` against the platform `tests/`:** 63 identical copies, 44 differ, 0 exist only in the core repo. The 44 are OLDER versions: fixture paths `data/samples/...` where the platform uses `tests/fixtures/...`, and assertions from before later changes (for example OMS02 `SENT` not `CREATED`, real orders only from a profile). **Authoritative: `crypto_MFT_arb_platform/tests/`** (G1 runs it; no gate runs the core tests).

**One-off core test runs** (logs in `core_tests/`):

| Run | Path | Result |
|---|---|---|
| before, stale | core root, `PYTHONPATH=src` (the stale tree, the core repo's documented command) | 94 failed, 1,335 passed, 1 error |
| before, live | core root, `PYTHONPATH=..` (the live packages) | 108 failed, 1,322 passed, 1 error |
| after repoint, live | same | 108 failed, 1,322 passed, 1 error: **the same failure set** |

The 4 repointed tests pass in all three runs. Of the 109 live failures, 95 are `tests/platform_kit` (the native `_ems` extension is not built here); the other 14 are older core copies that disagree with the live code (`test_fill_label_and_calibration` 6, `test_sdk_advanced_backtest` 3, `test_forward_testnet_calibration` 2, 3 single tests). Their platform versions pass in G1.

**pyproject:** `wheel.packages` now maps `crypto_stat_arb = "."` (this repo's root IS the package, with the stale trees and non-package folders excluded) and the three siblings to `../hft_platform_kit`, `../trading_platform_poc`, `../new_backtest` (outside this repo). **Not verified by a build**: scikit-build-core is not installed and nothing was downloaded; checked by parsing and by every mapped path having an `__init__.py`. An sdist cannot carry paths outside the repository, and `tests/platform_kit/test_packaging.py` still requires `src/hft_platform_kit/...` in the sdist (it fails before and after: no build backend). Where the packaging belongs (core repo or outer repo) is your decision. `sdist.include` lists two files that do not exist (`INTEGRATION.md`, `README_CRYPTO_STAT_ARB.md`).

**The delete commit, on your yes:** one core-repo commit of its own removing `src/` (171) and the nested `crypto_MFT_arb_platform/` (126). Two questions:
- CLAUDE.md says "Never delete; move to `discarded/<version>/` with a MANIFEST line". You wrote delete. `git rm` keeps them in history. Which?
- Should the core `tests/` (63 copies, 44 older) go too, or stay as the core repo's own suite?
- The 13 restored documents: keep, or remove with that commit (copies exist in `crypto_MFT_arb_platform/` and 12 of them at the `Newproject/` root)?

## 4. How much of `batch_backtest.py` the session command touches

- `main()`: 4 new lines at the top. `["session", ...]` goes to `session_main`; anything else parses exactly as before. The old parser has no positional argument, so `session` was never a valid first argument and no existing invocation changes.
- Added: `build_session_arg_parser()` (run_day's options, moved as they were, plus `--recording`, `--date`, `--dataset`, `--case`, `--label`, `--profile-safety default|on|off`) and `session_main()` (about 90 lines: run_day's body).
- Nothing else in the file is edited; the two-pass runner, `run_pair`, `run_batch` and the summaries are untouched.
- **One behaviour difference:** run_day chose "profile safety" from a hard-coded name list; the command uses the core rule `profile_safety_default` (v1_9 and later by `silent_carry_bound: below_one_lot`). They agree for every profile file except **v1_9s (ARCHIVED)**, which now replays with its own safety values, as its paper session already does. `--profile-safety off` restores the old choice.
- `run_c.py` and `clean_march.py` (no `--set`) still build their own replays. Running run_day with `--src` pointing at a frozen snapshot no longer works, because a snapshot's `batch_backtest` has no session command.

## 5, guard B: what each runtime lacks (paper NOT changed yet)

Required common set, as you listed it:

| Required | Replay (v1_18, economics on) | Paper (`LivePaperSession`) |
|---|---|---|
| orders | `session_orders.jsonl` | **missing** (orders only inside `ledger.jsonl` / `ledger_stream.jsonl`, `order_trace.jsonl`) |
| fills | `session_fills.jsonl` | **missing** (inside the ledger files) |
| signals | `session_signals.jsonl` | **missing** (the strategy's signals are not written) |
| decision events | `session_decision_events.jsonl` (written only when the run has any) | **missing** (QUOTE_WITHDRAWN only inside the ledger) |
| intent journal | `session_intent_journal.jsonl` | `session_intent_journal.jsonl` (journal streaming on) |
| pair economics | `session_pair_economics.json` / `.jsonl` | **missing** |
| economic_reconciliation | yes (economics on) | yes |
| funding_report | yes (economics on) | yes |
| latency report | **missing as a file**: the session-replay path writes neither `latency_report.json` nor `order_timestamps.jsonl` (only the manifest's `timing.latency_model` section); those two come from the core's `write_session_artifacts` (run_backtest, paper) | `latency_report.json`, `order_timestamps.jsonl` |
| manifest | `session_manifest.json` | **missing** (`summary.json`, `paper_summary.json` instead) |

**What the paper change would be (not built):**
- The replay's records come from `SessionReplay.result()`, which also reads replay-only objects (the queue executor, the simulated adapters, the markout decomposition).
- Proposal, all additive:
  1. Move the session-only part of `result()` (orders, fills, signals, decision events, pair economics) into one function over `(session, strategy)`.
  2. The replay calls it; the paper session calls it through a writer handed in by `live_paper_setup`, the way `strategy_builder` is today, so the core still imports no backtester.
  3. The paper session writes `session_orders`, `session_fills`, `session_signals`, `session_decision_events`, `session_pair_economics` and a paper `session_manifest.json` (no replay-only sections).
  4. The replay also writes `latency_report.json` (the core's `session.latency_report()`).
  5. Guard B then checks both sets.
- One choice for you: `session_decision_events.jsonl` exists only when a run has events. Should guard B accept "absent = none"? Writing an empty file instead would add a file to every old replay's set and break the frozen identity comparisons.

## 6. A supported command to run the strategy on testnet with the candidate (design only; no key use)

What exists:
- The real-order wiring in `LivePaperSession`: views from the live feed, `real_order_strategy=True`, `real_order_problems`, and the CANDIDATE refusal now in `TradingSession`.
- `testnet.build_testnet_adapters(CredentialBroker, ...)` (testnet hosts only; it verifies accounts).
- The account start-up checks A3, A6 and A8.
- The amend guard flags.
- `scripts/testnet_amend_drill.py`, which reads keys through the broker's callback and sends orders with no strategy.

What is needed:
1. **CLI path.** `crypto-stat-arb live-paper --execution-mode venue_testnet --strategy-setup new_backtest.session_replay:live_paper_setup --strategy-profile perp_perp_maker_taker_v1_18` (no `--queue-sim`). It builds adapters with `build_testnet_adapters` and a `CredentialBroker` over the environment-variable secret manager the drill uses. Credentials never come from the command line (the current refusal text already says so).
2. **Explicit arming flag**, for example `--real-orders-testnet`. It sets `real_order_strategy=True`. Without it, refused as today.
3. **Refusals before any order:**
   - not CANDIDATE (now in the core);
   - `real_order_problems` not empty;
   - amend guard flags false;
   - account checks failing, including Binance testnet leverage, which must be 10 first (still open);
   - no clock source (A3);
   - any host that is not testnet (the adapter refuses already).
4. **Session bounds from the profile:** the daily loss stop, the order rate limit and a maximum session length. Flatten and cancel-all at the end; the kill switch on any breach.
5. **Outputs:** the paper set plus `real_order_audit` and `operator_open_items`, aggregates only (no order IDs or raw responses in reports), and guard B's common set once paper writes it.
6. **Tests** with fake adapters (no network): arming flag, every refusal, CANDIDATE only, nothing sent without the flag. Then a testnet drill plan with pass rules before the first run, on your word only. W12 Phase 3 (design-w8-w9-w12) is designing the A3 drill plan and the A4 ladder.

Files it would touch (extend, no new source file): `cli.py`, `paper_live.py`, `testnet.py` (environment-variable secret manager, if the drill's is not reusable), tests in `tests/test_paper_queue_sim.py`.

## 8. The smallest rule change so quote withdrawal stops undoing a non-edge close (not built)

- **Today:** `ArbSessionStrategy.quotes_to_withdraw` (core `strategies/arb_strategy.py:1564`) tests every resting PRIMARY post-only quote with `quote_validity`. That is the entry-edge threshold minus the hysteresis.
  - A time_stop closing quote rests at the maker touch whatever its edge, so it fails at once (`edge_below_threshold`) and is re-placed: 2,468 cycles in run D.
- **Change:** in that loop, skip a child whose plan's signal (`self.signals[plan.opportunity.opportunity_id]`) has a `close_trigger` other than `edge`, and count the skip.
  - Put it behind an off-by-default key, for example `arb.close_withdraw: edge_closes_only`.
  - It is about 4 lines in one place. The closing quote then lives until its order lifetime (`maker_max_age_s`, 15 s) and `close_unfilled_after_s` reports it.
- **Also affected:** the funding-window blanket withdrawal in the same function (window "blocked") withdraws every resting PRIMARY quote. A `funding` trigger's closing quote fires inside that window, so the same exemption is needed there, or the funding trigger can never rest.
- time_stop stays off in v1_18.

## The 8 UNDECIDED registered switches (one line each)

1. `do_not_quote`: absent in every profile; the S3 filter (TRAIN-day ridge of the 50 ms hedge move) exists as code but no profile pins it. Pin it or leave it out?
2. `trace_rejects`: diagnostic per-evaluation reject trace, observation only, off. On in the candidate or leave as a run option?
3. `maker.level_creator_trade_only`: an opt-in simulator rule (only a trade can create our level's queue), off. Keep off?
4. `arb.end_of_session_utc_s`: -1, the end_of_session close trigger off. Set a time or leave off?
5. `arb.max_pair_hold_s`: 3600 ASSUMED, inert until time_stop is on (it stays off, item 8).
6. `arb.funding_close_lead_s`: 300 ASSUMED, inert until the funding close trigger is on (needs the item 8 exemption to work).
7. `arb.p_fail`: 0.07, SCENARIO_NOT_CALIBRATED (no execution logs). Keep as a scenario number?
8. `arb.loss_fail_bps`: 7.8, SCENARIO_NOT_CALIBRATED (from a simulated hedge-failure study). Keep as a scenario number?

## Gates (runs in `runs/`, compares `runs/compare_*.json`)

| Gate | Result |
|---|---|
| G1, full suite, against 93 | **UNCHANGED**: 93 (92 failed + 1 error), no new failure, none fixed; 4,066 passed (+12: the new guard tests). `g1_serial.log`, `g1_compare.txt`. One line changed after G1 (`write_economics` writes `run_dir: "."`); `test_single_candidate` and `test_session_replay` rerun after it: 115 passed |
| G0, pinned hashes | **30/30 PASS**, v1_18 re-pinned at `ebd077e3` (NOT FROZEN, READY TO PIN); v1_9 to v1_17 and the case file unchanged |
| G3, v1_9 through `batch_backtest session` | **14/14 equal** to `w1d/identity_1sol_v19` |
| v1_18 unchanged with the switch off | v1_18 (file `c99a7962`, before `session_economics`) through the new command = last night's `v118/a1_v118`: **18/18 equal** (full day) |
| A repeat, economics on | **23/23 equal**, FIRST 3 HOURS of 29 Oct only (your speed-up; the full-day pair was stopped). First attempt differed only in `economics_gate.json` `run_dir` (the directory path); fixed, rerun equal |
| Economics on, 3 h | economic_reconciliation **RECONCILED**, economics gate **0 failures**, no funding settlement in this run (0 processed), 2 warnings (the ASSUMED fee tiers of both venues); 1 signal, 0 fills in the 3 hours (mechanics only, EXPLORATORY) |

Not run: a full-day economics-on v1_18 (the 3-hour pair replaced it).

## DONE / NOT DONE

- 1c report: DONE. Repoint: DONE (core tests before = after). Delete: NOT DONE, waits for your yes (and the three questions above).
- 1 restore the 13 documents: DONE.
- 2 registry: DONE. 3 mode refusals: DONE (mainnet: no path to enforce on).
- 4 session command, effective hash, case label, runtime check: DONE; the out/ wrapper `run_day.py` calls it. `run_c.py`, `clean_march.py` not moved (no `--set`).
- 5 economics switch: DONE, on in v1_18. Guard A: DONE (scope: the nested blocks; the core-validated blocks not labelled per number). Guard B: NOT DONE, the paper change waits for your OK (gap table above). The 8 UNDECIDED: listed above.
- 6 testnet command: design above, NOT BUILT.
- 7 pin v1_18: READY TO PIN at `ebd077e3`; you pin it.
- 8 time_stop rule: reported above, NOT BUILT; time_stop stays off.
- Design session handoff (owner instruction): the one_hedge_child wording (profile comment, contract), the `retries` counter wording (contract), the F02 ladder wording (`phase2/PHASE2_RESULTS.md`): DONE. `refuse` not added (not approved).
