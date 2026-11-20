# Single-candidate order (owner 20 Nov), PART 1: report only, nothing changed

Written 21 Nov 2026 after the v1_18 order reported (outer `1a21a8f`). No file was moved, renamed, deleted or edited for this part. Sections a to c were surveyed by read-only agents and their key claims spot-checked by hand. The switch table for d is in `PART1_d_switches.md`.

## a. Profiles and their readers

`crypto_MFT_arb_platform/profiles/` holds **26 files: 24 YAML and 2 freeze records** (`v1_2.freeze.json`, `v1_9.freeze.json`). GATES.md section 4 still says "17 YAML or JSON files": that count is stale.

**Readers that cover every profile** (by pattern, not by name):
- `tests/test_core_accounting.py:709` and `:787` apply every YAML; `:787` also has a hard-coded list of the session-runtime profiles.
- `tests/test_safe_config.py:57`: `check_mandatory` on every YAML.
- `tests/test_execution_layer.py:463`: a text check on every YAML.
- `tests/test_requote.py:250`: concatenates the text of every YAML.
- `tests/test_session_replay.py:1670`: every `perp_perp_maker_taker_v1*.yaml`.
- `scripts/compare_baselines.py`: every path in GATES.md's PINS block, both freeze files' `reference_profiles_sha256`, and `MUST_BE_PINNED` for v1_11 to v1_15.
- `new_backtest/profiles.py`:
  - `load_profile` resolves any name;
  - `REFERENCE_PROFILES` names legacy_v0, v1, v1_1, v1_2, v1_3 and both spot profiles;
  - `CONTROL_PROFILES` names v1_1.
- `out/integration/day1/run_day.py:79`: a hard-coded name list (v1_9 to v1_18 and the case) that switches on the profile's own safety values.

**Arb perp profiles (21 YAML + 2 freeze files).** Mention counts from the survey; a count is a text occurrence, which can be a comment.

| Profile | Status | Readers by name |
|---|---|---|
| v1 | REFERENCE, PINNED (inputs) | 15 test files; scripts `perp_fault_run`, `hedge_sweep_offline` (load it); `profiles.py`; baselines wrappers; GATES; contract |
| v1_1 | CONTROL (`profiles.py`, CLAUDE.md), PINNED | 6 test files; 11 out wrappers (baselines, b0, phase_b); GATES |
| v1_2 + freeze.json | FROZEN (owner 7 Nov), PINNED | 6 test files (`test_audit_decision_a` loads the freeze file); b0 and phase_b wrappers; GATES |
| v1_3 | PINNED, reference | 3 test files; phase_b wrapper; GATES |
| v1_4 | PINNED (last backtester-runtime working profile) | 4 test files; phase_b wrappers; GATES |
| v1_5 | PINNED (first session runtime) | 7 test files (`test_profile_config` loads it); `cli.py` help text; 11 wrappers (paper `make_config`, `offline_strategy_check`, ...) |
| v1_6 | PINNED | 5 test files (`test_safe_config` default); `new_backtest/market_hedge_move.py` default `--profile`; s1 and s2 wrappers |
| v1_7, v1_8 | PINNED | 4 test files each; a few wrappers |
| v1_9 + freeze.json | FROZEN (owner 16 Nov) | 11 test files; **39 out wrappers** (the G3 identity in every order, `scenarios.py` 24 mentions); GATES; contract |
| v1_9s | PINNED (via the v1_9 freeze file) | 2 test files; `scenarios.py` |
| v1_10 | NOT_FROZEN (16 Nov testnet drill profile) | 7 test files; `scenarios.py` (38), paper parity wrappers; contract |
| v1_11 to v1_15 | PINNED (owner 18 Nov; `MUST_BE_PINNED`) | 1 to 7 test files each; `scripts/testnet_amend_drill.py` defaults to v1_15; wrappers |
| v1_16, v1_17 | NOT_FROZEN | `test_core_accounting`; phase1, phase2 and n_order wrappers |
| v1_18 | NOT_FROZEN, READY TO PIN, the candidate | `test_core_accounting` (4); v118 wrappers; `run_day`; GATES; contract |
| v1_18_case_exit_triggers | CASE (NOT_FROZEN in the pin block) | `test_core_accounting` (2); v118 wrappers; `run_day` |

**Spot (left alone):** `spot_perp_basis_v1`, `spot_spot_maker_taker_v1`. Old backtester only, mechanics only. Read by 3 test files each and `profiles.py` `REFERENCE_PROFILES`; `spot_spot` also by `validation/spot_order_replay.py`.

**Legacy (left alone):** `legacy_v0`. Exempt by name in `crypto_stat_arb/config.py:720` and `:738`; 13 test files; baselines wrappers.

**MM profiles:** none under `profiles/`.

## b. Runtimes

**Nothing dispatches on the `runtime:` key.** The engine is whatever wrapper the caller runs; each engine only refuses the value it does not handle:
- the backtester raises `NotImplementedError` for `runtime: session` (`backtester.py:624`);
- `SessionReplay` refuses anything but `session` (`session_replay.py:139`);
- `live_paper_setup` refuses anything but `session` (`:1411`).

| | 1 Older backtester | 2 Session replay | 3 Core runner | 4 Paper (INTERNAL_PAPER) | 5 Real-order (VENUE_TESTNET) |
|---|---|---|---|---|---|
| Started by | scripts that call `apply_profile` then `CrossVenueArbBacktester(cfg).run()` (`backtester.main`, `batch_backtest` take no profile) | **no command under src/**: wrappers in `out/` (`run_day.py`, `run_c.py`, `clean_march.py`) | `crypto-stat-arb backtest` (`cli.py:509`) | `crypto-stat-arb live-paper --queue-sim --strategy-setup new_backtest.session_replay:live_paper_setup --strategy-profile NAME`, config from `out/integration/paper_live/make_config.py` | **no supported path**: `cli.py:113` refuses `venue_testnet`; reachable only from Python (tests with fake adapters); `scripts/testnet_amend_drill.py` sends orders with no strategy |
| Profiles | `runtime: backtester` (reference profiles, v1_4 and earlier) | `runtime: session` (v1_5 and later) | none: a plain core config, no profile strategy | `runtime: session` | `runtime: session` + `check_real_order_profile` + the amend guard flags + account checks |
| `session_signals` / `orders` / `fills` / `manifest` | no | yes | no | **no** | **no** |
| `session_run_record.json` | no | when the wrapper calls `write_run_record` (`run_day`, `run_c`: yes; `clean_march`: no) | no | no | no |
| `session_*` evidence (safety events, limits and stops, participation) | no | when the wrapper calls `write_evidence` | no | no | no |
| intent journal | no | yes (journal on) | no | when journal streaming is on | same as paper |
| `funding_report.json` | when core ledger + funding dir | **no (gap)** | yes | yes | yes |
| `economic_reconciliation.json` | when `ledger_source: core` | **no (gap)** | yes | yes | yes |
| `economic_events.jsonl` | no | **no (gap)** | yes | yes | yes |
| `ledger.jsonl`, `account_state`, `margin_status`, `kill_switch_status`, `tca_report`, `summary.json` | no | no | yes | yes | yes |
| `manifest.json` + `dataset_manifest.json` | no | no | yes | no | no |
| `paper_summary.json`, `paper_timestamps.jsonl` | no | no | no | yes | yes |
| `real_order_audit`, `operator_open_items` (in `paper_summary`) | no | no | no | no | yes |
| `trades.jsonl`, `fill_events.jsonl`, `model_settings.json` | yes | no | no | no | no |
| `maker_observations.jsonl` | when `record_maker_obs` | when observations are on | no | no | no |

**Which runtime v1_18 goes through:**
- **Replay of a recorded day:** session replay only, through an `out/` wrapper.
- **Paper without sends:** `LivePaperSession` (INTERNAL_PAPER); the only mode in which v1_18 writes the economics files (through the core runner's `write_session_artifacts`).
- **Paper with sends or testnet:** no supported path today (CLI refusal; Python-only branch exercised by tests with fake adapters).
- **Mainnet:** no path. `ExecutionMode` has `INTERNAL_SIMULATION`, `INTERNAL_PAPER` and `VENUE_TESTNET` only; the testnet adapter refuses non-testnet hosts.

**Gaps:**
1. The replay, which produces every v1_18 day result, writes no economics files. The v1_18 profile's own comment at `:90` ("run directory: economic_reconciliation.json, funding_report.json") describes the backtester, which v1_18 cannot run on.
2. Paper and real-order runs write none of the replay's `session_*` order, fill and manifest files and no run record, so a replay and a paper run of the same profile cannot be compared file by file (`compare_sessions` assumes `session_*` files). This is what PART 2 item 7 (guard test B) will hit.

## c. The duplicate core tree `src/crypto_stat_arb/src/`

**What it is.** The `src/` directory of the platform snapshot that started the core repo (root commit `d6d9369`, 12 Oct, 676 files). It holds four packages:

| Package | Files | Tracked |
|---|---|---|
| `crypto_stat_arb` | 73 | 72 (one untracked `.vscode/settings.json`) |
| `hft_platform_kit` | 5 | 5 |
| `new_backtest` | 25 | 25 |
| `trading_platform_poc` | 69 | 69 |

It was partly re-synced afterwards (`aadcd39`, `c4df5b8` 22 Oct, `8f93c89` 4 Nov). `479d9c9` (7 Nov, titled about fees) deleted its `advanced_backtest/`.

**How it differs.** It is older than the live core in every way checked:
- 63 `.py` files in common: 25 identical, 38 different.
- 10 files exist only in the live core: capabilities, circuit_breaker, config_schema, feed_health, hedge_lifecycle, metrics, order_state_machine, rate_limits, valuation, venue_semantics_perp.
- 705 lines only in the inner copy against 8,556 only in the live core (`oms` 2,732 against 5,102 lines; `session` 748 against 2,005).
- The inner `runner.py`, `cli.py`, `session_audit.py` and `economics_gate.py` lack every feature added since: `real_order_audit`, `amend_journal_audit`, the incident subcommands, `MARK_MISSING`.

**Who imports it.**
- Nothing in the working platform: `PYTHONPATH=crypto_MFT_arb_platform/src` resolves to the core root, and so do `crypto_MFT_arb_platform/tests` and every non-snapshot `out/` wrapper.
- It IS reached from inside the core repo:
  - 4 of the core repo's own tests start subprocesses with `PYTHONPATH=<core root>/src` (`tests/test_economics_gate.py:94`, `test_dataset_manifest.py:99`, `test_data_quality_enforcement.py:21`, `test_tardis_compare.py:136`), when run from the core root;
  - 7 core-repo scripts (`load_test.py`, `rebuild_raw_from_wire.py`, `maker_sensitivity.py`, `run_all_local.py`, `paper_watcher.py`, `collect_maker_evidence.py`, `collect_inventory_residual_evidence.py`) put it on the path;
  - a wheel built from the core root (`pyproject.toml` `wheel.packages = ["src/..."]`) would ship the stale copy.
- The stale nested copy `crypto_stat_arb/crypto_MFT_arb_platform/` holds only docs, scripts, tests and a `src/new_backtest` byte-identical to the inner one.

**The 13 deleted core-root documents:**
- **Which:** BACKTESTING_DEMO_PLAN, BUILD_STATUS, CHANGELOG, CHANGES_FROM_UNIFIED, CHANGES_SUMMARY, CLIENT_DELIVERY, CLIENT_DEMO_30MIN, CLIENT_DEMO_RUNBOOK, CLIENT_POC_OVERVIEW, CLIENT_TESTNET_TEST_PLAN, DEMO_GUIDE, DEMO_PLAN, HFT_VERIFICATION_MATRIX (.md).
- **Origin:** all were added in the same root commit as the inner tree and never changed. So yes, they belong to the same original snapshot.
- **State:** they are deleted only in the working tree (uncommitted).
- **Copies:** byte-identical copies of all 13 exist in `crypto_MFT_arb_platform/`, and of 12 at the `Newproject/` root (all but HFT_VERIFICATION_MATRIX); none inside the inner tree. The core `pyproject.toml` `sdist.include` still lists 5 of them.
- **Who deleted them:** not shown by anything on disk.
- Nothing was deleted or restored.

## d. Switches

Full table: `PART1_d_switches.md`, generated from the code.
- **92 registered switches** (`new_backtest.profiles.SWITCHES`): 80 ON (every MANDATORY control among them), 4 OFF BY DECISION (vanish_clears_queue, book_tape_repair, fill_through_prints, through_print_volume_limited: owner steps of v1.1 and 7 Nov), 8 UNDECIDED:
  - `do_not_quote`;
  - `trace_rejects`;
  - `maker.level_creator_trade_only`;
  - `arb.end_of_session_utc_s`;
  - `arb.max_pair_hold_s` and `arb.funding_close_lead_s` (inert until a trigger is decided);
  - `arb.p_fail` and `arb.loss_fail_bps` (SCENARIO_NOT_CALIBRATED).
- `arb.close_triggers` is ON for edge, and the other triggers are UNDECIDED.
- **116 accepted but NOT registered** (fields of the `arb`, `maker`, `venue_state`, `agent_flow` and `ack_latency` blocks; 20 of them set in v1_18):
  - 90 are numeric parameters, 10 ON, 1 OFF BY DECISION (`arb.block_on_toxic`), 14 UNDECIDED, 1 replay setting (`venue_state.depth_quality`).
  - Among the unregistered keys: `maker.postonly_amend_cross`, `maker.exclude_rpi_trades`, `maker.captured_depth_action`, `agent_flow.enabled`, `maker.queue_model`.
  - The `impact` and `split` blocks are absent (OFF BY DECISION).
  - The core-validated sub-keys (`oms.session_limits.*`, `feed_health.*`, `dislocation.*`, `incident_capture.*`, `execution.*`, `hedge_faults.*`, `margin.*`, `breaker.*`) are registered only as whole blocks.
- **Finding:** the registry note for `do_not_quote` says v1_7 pins a filter, but no profile file contains the key.

## e. Overrides

- **Where `--set` lives:** only in `out/integration/day1/run_day.py` (`--set a.b=value`, repeatable: edits the loaded profile document before `apply_profile`), and in its copy `out/integration/n_order/item9/run_mpa.py`.
- **What `apply_profile(doc, dataset, **overrides)` accepts:** top-level `ArbBacktestConfig` field names only (run fields: pair, dates, `output_dir`, ...), applied by `cfg_kw.update(overrides)` (`profiles.py:319`). There are no dotted keys and nothing nested.
  - `batch_backtest` has its own `arb_overrides` for `ArbConfig` fields.
  - A `--set` on a key the loader turns into a typed object fails late: item 9's `margin.missing_price_action` gave a TypeError.
- **Whether a run records its overrides:** only partly.
  - The wrapper writes them into the manifest's `run.profile_overrides` (seen in the v1_18 G4 run).
  - `release_identity` is identical for a plain run and an override run: `profile_sha256` is the hash of the file on disk, not of the profile after overrides.
  - The run record (`session_run_record.json`) has no overrides field.
  - `compare_sessions` excludes the manifest's `run` section.
  - So an override run is not distinguishable by its identity or fingerprint, which is what PART 2 item 4 asks to fix.

## f. Mode

- **No profile carries an execution mode.**
  - `runtime:` (`backtester` | `session`) chooses the replay engine family.
  - `arb.mode` (`maker_taker`) and `execution.pairing` are strategy settings.
  - The execution mode (`INTERNAL_SIMULATION` | `INTERNAL_PAPER` | `VENUE_TESTNET`) is chosen at run time by the command or the `LivePaperSession` argument; there is no mainnet mode.
- **Keys that act only in replay:**
  - every `maker.*` simulator rule (queue, fill evidence, cancel model, `postonly_amend_cross`, `exclude_rpi_trades`, `captured_depth_action`, through prints);
  - `latency_preset` and `timing.*` delays;
  - `hedge_arrival_book`, `own_impact`, `book_tape_repair`, `trust_local_ts`, `placement_book`, `message_atomic_book`;
  - `adverse_table` and `hedge_move_calibration` as fitted inputs;
  - `venue_state.depth_quality`, `trace_rejects`;
  - the `impact` and `split` blocks;
  - `seed`, `hedge_faults.seed`.
- **Keys that act only in live modes:**
  - `oms.session_limits.account_tier_check`, `tier_table`, `verify_account`;
  - `oms.account_fee_check`;
  - `clock_offset.source` and `monotonic_clock` (a replay is "not evaluable");
  - `feed_arrival_stamp`;
  - `incident_capture`;
  - the amend guard (`decision_status` flags);
  - the real-order amend audit;
  - `oms.maker_ack_deadline` (live watch; the replay simulates acks).
- **Keys that act in both:**
  - every `arb.*` strategy rule (edge, withdrawal, participation, close pairs and triggers, funding window and term);
  - `execution.*` (pairing, hedge cap, S0 reprice, risk reservation);
  - `hedge_faults.*` dust and unwind rules;
  - `oms.session_limits` order rate, daily loss, margin warning, missing marks;
  - `feed_health`, `breaker`, `margin`, `dislocation`, `cost_records`, fees.

## Questions for the owner before PART 2

1. **1c, the duplicate tree:** leave it; move `src/crypto_stat_arb/src/` (and the nested `crypto_MFT_arb_platform/` copy) to `discarded/` with a MANIFEST line; or something else? If moved, the 4 core-repo tests and 7 core-repo scripts that point at it, and the core `pyproject.toml` `wheel.packages`, need repointing in the same change. **The 13 deleted documents:** restore them in the core repo (copies exist), or commit the deletion?
2. **Registry (item 1):** the order lists REFERENCE = v1_2 and v1_9 only, so v1, v1_1 (today's CONTROL in `profiles.py` and CLAUDE.md), v1_3 and legacy_v0 would be ARCHIVED.
   - Confirm that v1_1 stops being the CONTROL, and whether legacy_v0 and the two spot profiles are in the registry at all (the order says leave them alone).
3. **"Live modes refuse any profile that is not CANDIDATE":** confirm paper WITHOUT sends is not a live mode. The paper parity runs and `make_config.py` use v1_5 and v1_10 today, and the order's A2 parity needs paper on the candidate only.
4. **Item 4, the replay command under src/:** there is no replay command under `src/` today; the replay is started only by `out/` wrappers. CLAUDE.md says the runners merge into `batch_backtest.py`, so the proposal is a `session` command in `new_backtest/batch_backtest.py` (not in `crypto_stat_arb/cli.py`: the core must not import `new_backtest`). No new source file. Agree?
5. **Item 6, guard test A, scope:** "every capability key the config schema accepts" is either the 92 registered switches, or those plus the 116 accepted-but-unregistered fields (90 of them numeric parameters).
   - Proposal: register the on/off and mode fields (about 26) in `SWITCHES`, and have the test cover registered switches plus every on/off or mode field. Numeric parameters stay outside the test, with a value and a label.
6. **Item 7, guard test B:** replay and paper write different file sets by design (`session_*` against the core runner's artifacts), so the "difference listed with a reason" list will be long unless paper also writes the `session_*` files. Is the list enough, or do you want paper to write the `session_*` set too? The second is a code change beyond this order.
