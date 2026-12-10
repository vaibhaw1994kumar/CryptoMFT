# NEW SDK BUILD, 10 Dec 2026: results

Order: owner, 10 Dec, "remove that SDK, develop the one as I instructed", the NEW SDK BUILD block (T0 to T13, U1 to U21), then "Implement all instructions, go ahead with your recommendations, don't wait for my answer, accelerate and build the SDK" and "don't miss anything as mentioned in the pasted instruction".
Where the block says OWNER confirms (name, version, refactor list), this session decided under that go-ahead; each such decision is marked **DECIDED UNDER GO-AHEAD** and can be reversed.
The go-ahead does NOT cover (block, and CLAUDE.md): any change of trading behaviour, an edit to a pinned profile, deleting anything, publishing anything. T13 (retiring the old SDK) still needs T12 to pass first and the owner's yes typed after it.

Header (Block R rule 12): core 7327a6e, outer 54208db at start | profile: none (T0 is read-only) | switches on: none | data window: none | host: Mac (arm64, Python 3.12).

---

## T0. PREFLIGHT (read-only)

### T0a. Heads and status
- Outer `integration-2026-11-01` at 54208db; core `consolidate-new-backtest` at 7327a6e.
- Uncommitted edits by ANOTHER session (not mine; not touched):
  - outer: `profiles/perp_perp_maker_taker_v1_20.yaml`, `_v1_21.yaml`, `_v1_22.yaml` (owner 10 Dec "switch on all of the functionalities": `arb.cross_venue_skew_clock`, `oms.unwind_no_venue_alarm`, `oms.order_identity`, two `margin_warning` keys), `tests/test_core_hedge_scenarios.py`, `tests/test_depth_quality.py`, `tests/test_phase3.py`, `out/integration/req_gaps_15oct/item6_v1_19/gates/run_gates.sh` (mode), `out/integration/v1_20_closable_dedupe_9dec/done.txt`.
  - core: `ems/layer.py` (6 lines: `Path` import moved to the top; `load_dynamic_cap_table(..., Path(__file__).resolve().parents[3], ...)`); untracked `sim_engine/mm_matching_engine.cpython-312-darwin.so`.
  - That session was running `pytest tests --ignore=tests/platform_kit` (pid 16988) at 06:20.
- **None of `sdk.py`, `__init__.py`, `cli.py`, `paper_live.py`, `pyproject.toml` (outer or core) has uncommitted edits.** T0a's stop condition is not met.
- Consequence: **G0 FAILS on the working tree** (`v1_20.yaml pinned bcf3e9703dda, on disk 5545f5b0b2cb`), caused by the other session's uncommitted pinned-profile edit, not by this build. Every gate of this build therefore runs on a clean export of the committed heads (`git archive` of outer and core HEAD) plus this build's own files; each commit says so.

### T0b. Importers of the old SDK and the two old packages
Search: `grep` over `src/ scripts/ tests/ examples/ docs/`, the root `*.md` and `pyproject.toml` (stale nested copy and `advanced_backtest/` excluded). Code importers:

| Importer | Imports | On the session path? |
|---|---|---|
| `crypto_stat_arb/__init__.py` | `from .sdk import STRATEGY_SDK_VERSION, CrossVenueSDKStrategy, RuntimeMode, StrategyContext, StrategyProtocol, StrategyRunResult, StrategyRuntime, TestnetVenueAdapter` | **YES, all three (replay, paper, testnet), at import time**: every `import crypto_stat_arb.*` runs the package `__init__`, which loads `sdk.py` |
| `crypto_stat_arb/testnet.py:51` | `from .sdk import TestnetVenueAdapter` (used at 1809, 1839, 1977: the adapters of every testnet/demo session) | **YES (testnet), import time** |
| `crypto_stat_arb/cli.py:36` | `AdvancedBacktestSpec, BacktestAPI, RuntimeMode` | cli only (the `backtest` subcommand) |
| `sdk.py` itself | lazy: `new_backtest.backtester`, `batch_backtest`, `arb_strategy`, `virtual_clock`, `plan_store` (inside `BacktestAPI`) | reached through `sdk` from every entry (lazy edges) |
| `latency.py` | docstring only ("Ported from ... trading_platform_poc/minreq/latency.py") | not an import |
| tests | `test_strategy_sdk.py`, `test_sdk_advanced_backtest.py`, `test_new_backtest_preflight.py` (BacktestAPI); `TestnetVenueAdapter` in `test_account_fee_check, test_credentials, test_forward_testnet_calibration, test_fee_paths, test_okx_demo_k3, test_perpetual_path, test_paper_queue_sim, test_restart_resilience, test_safe_config, test_session_limits_startup, test_single_candidate`; `test_single_edge_formula.py` scans `trading_platform_poc`; `test_sbom.py` uses an `hft_platform_kit` wheel name as a fixture; `tests/platform_kit/` (49 files) and `tests/fixtures/custom_strategy_example.py` import `hft_platform_kit` / `trading_platform_poc` | tests |
| scripts | `scripts/build_record.py` (`NATIVE_MODULES = ("hft_platform_kit._ems",)`), `scripts/mutation_sweep.py` (path to `trading_platform_poc/execution_controls.py`), `scripts/build_maker_report.py` (text only); the same three under `src/crypto_stat_arb/scripts/` | no |
| examples (outer and core copies) | `strategy_sdk.py` (crypto_stat_arb.sdk), `custom_strategy.py`, `hft_market_making.py`, `native_ems.py`, `sdk_replay.py` (hft_platform_kit) | no |
| packaging | `pyproject.toml` scripts `trading-platform-poc`, `hft-platform-kit`; `wheel.packages` lists both; the `native_ems` marker and the build check import `hft_platform_kit._ems`; core `CMakeLists.txt` builds `hft_platform_kit_ems`; core `.github/workflows/image.yml` imports `trading_platform_poc.minreq.manifest` | build/CI |
| docs | `SDK_API.md`, `docs/strategy_sdk.md`, `docs/advanced_sdk_backtest.md`, `docs/strategy_contract*.md`, `docs/build_and_platform.md`, `docs/config_and_capabilities.md`, `docs/INTEGRATION_*.md`, `docs/audit/market_data_audit_phase1.md`, and 15 root `*.md` (client POC/demo docs) | docs |

`hft_platform_kit` and `trading_platform_poc` are **not reached** from any session entry (static graph below); `hft_platform_kit` imports `trading_platform_poc` (37 edges).

### T0b+ / U15a. The real import graph from the session entries
Static AST graph over `src/` (module-level AND in-function imports; `tests/ scripts/ examples/ docs/` and the stale nested copy excluded): 283 modules; entries replay = `new_backtest.batch_backtest` + `session_replay`, paper = `crypto_stat_arb.paper_live`, testnet = `crypto_stat_arb.testnet` + `session`, cli = `crypto_stat_arb.cli`.

| Entry | modules reached (all edges) | at import time |
|---|---|---|
| replay | 135 | 100 |
| paper | 139 | 69 |
| testnet | 135 | 56 |
| cli | 148 | 83 |
Union of replay, paper and testnet: **139 modules**; cli adds 9; 135 modules are reached by none (the old packages, research modules, the legacy engines).

Findings against U15 (the PDF's list was partly built from docstring mentions):
- `crypto_stat_arb.sdk`: reached by every entry at import time (package `__init__`). It cannot be moved out before T13a moves `TestnetVenueAdapter` and the `__init__` exports.
- `maker_sim` -> `maker_engine` ARE on the replay and paper path: `session_replay` (lazy, `amend_journal_audit`) and `paper_live` (lazy, `real_order_audit`) import `session_audit`, which imports `maker_sim` -> `maker_engine` at module level. `maker_engine.load_cpp_module()` inserts `sim_engine/` into `sys.path` and imports the compiled `mm_matching_engine` **only when called** (the audit's `simulation` component, `simulate-maker`), not on import.
- `new_backtest.backtester` (the old engine) is reached at import time by `batch_backtest` (replay) and lazily via `sdk.BacktestAPI` from paper/testnet.
- `latency.py`, `simulation/models.py`, `simulation/latency_model.py`, `cycle_report(s).py`, `release.py`, `cli.py` mention `sim_engine`, `altcoin_mm_v1` or `advanced_backtest` in docstrings, comments or report text only; `simulation/models.py` VENDORS its code ("Vendored rather than imported"). `release.py:418` only excludes `advanced_backtest` from a source-tree hash. **No module imports `advanced_backtest` or `altcoin_mm_v1`.** `sim_engine` is reached only dynamically through `maker_engine.load_cpp_module` (and `sim_engine/dry_run_core.py`'s own `sys.path` imports).
- A runtime check (the module list at exit of a real v1_18 3-hour replay) is in the gate runs: `gates/*/runtime_modules.json` (see T0 U16 below).
- Saved: `t0_import_graph.json` (edges, per-entry sets, module paths).

### T0c. Today's wheel, built in a scratch folder
- Built from a copy of the working tree (outer `data/ runs/ reports/ _backups/` left out of the copy, as the sdist excludes them) with `uv build --wheel --offline`, outer `pyproject.toml` (scikit-build-core 1.1.x and pybind11 from the local uv cache; **nothing downloaded**).
- **Mac build defect found:** Homebrew LLVM `clang++` (`/opt/homebrew/opt/llvm/bin/clang++`, picked by CMake) cannot compile a test program; the build fails in CMake configure. `CXX=/usr/bin/clang++ CC=/usr/bin/clang` builds.
- Result: `hft_platform_kit-0.3.0-cp312-cp312-macosx_15_0_arm64.whl`, 2,803,750 bytes, sha256 a48e5899...44ec22, **407 files, 9.50 MB uncompressed**; top level: crypto_stat_arb 254, new_backtest 73, trading_platform_poc 69, hft_platform_kit 6, dist-info 5. Listing: `t0_wheel_listing.txt`.
- Should NOT be inside, and is:
  - 2 compiled `.so`: `hft_platform_kit/_ems.cpython-312-darwin.so` (built by CMake), `crypto_stat_arb/sim_engine/mm_matching_engine.cpython-312-darwin.so` (the untracked prebuilt binary, installed by the core `CMakeLists.txt`).
  - `crypto_stat_arb/advanced_backtest/` (22 files) and `crypto_stat_arb/altcoin_mm_v1/fill_model.py`: legacy engines, not on the session path (see above), shipped anyway (the outer pyproject has no `wheel.exclude`; the core pyproject excludes them).
- Not inside, correctly: `runs/`, `data/`, `reports/`, `.git`, `.pytest_cache`, `__pycache__`, `tests/` (the gitignore filter of scikit-build-core).
- MISSING: `profiles/` (0 files) and the outer `config/` tables (the 6 `config` files in the wheel are the core's own `crypto_stat_arb/config/`). A wheel-only install cannot load a profile: `new_backtest.profiles.PROFILES_DIR = Path(__file__).parents[2] / "profiles"` points into `lib/python3.12/` (see the refactor list R1).

### T0d. Importing crypto_stat_arb: socket, key, file
Audit hook (`socket.*`, `open` with a write mode, `subprocess`/`os.system`) plus a traced `os.environ`/`os.getenv`, bytecode writes off:
- `import crypto_stat_arb`: 46 package modules loaded; **0 socket events, 0 file writes, 0 subprocesses, 0 environment reads.**
- `crypto_stat_arb` + `new_backtest.batch_backtest`, `session_replay`, `paper_live`, `testnet`, `session`, `cli`, `session_audit`: 132 modules; **0 sockets, 0 writes, 0 subprocesses**; environment names read: `GOTOBLAS_MAIN_FREE, HOME, NPY_PROMOTION_STATE, NUMPY_MADVISE_HUGEPAGE, OPENBLAS_MAIN_FREE, PYTHONUSERBASE, _PYTHON_PROJECT_BASE` (numpy and site; no key). The compiled engine is not loaded at import; numpy is the only third-party module loaded at import.

### T0e. Name and version: DECIDED UNDER GO-AHEAD
- Package name **`cryptomft_sdk`** (the working name), at `crypto_MFT_arb_platform/src/cryptomft_sdk/`, in the OUTER repo, beside `new_backtest`.
- Build definition: the **outer** `pyproject.toml` (U5). The core's `pyproject.toml` points at `../` paths, cannot build an sdist and must not make a second, different wheel (T10 handles it).
- Version source: ONE file, `src/cryptomft_sdk/_version.py`, read by the outer pyproject (T10) and by `cryptomft_sdk.__version__`. Number: first 0.4.0, then 0.3.0 on the cut plan; **0.4.0 and the distribution name `cryptomft-sdk` set by the owner on 10 Dec ("Yes, fix it")**, see "Wheel name and version" below. The number lives in that one file; the wheel metadata reads it (regex provider) and a test fails if they diverge.

### U1. Classes in `crypto_stat_arb/sdk.py` (788 lines): logic or wrapper
| Name (line) | Class | Where it goes |
|---|---|---|
| `RuntimeMode` (38) | (ii) enum used by `BacktestAPI` and `cli.py` | wrapper type; stays with the legacy backtest entry |
| `AdvancedBacktestSpec` (45), `BacktestAPI` (76) | (ii) wrapper: drives the OLD engine (`new_backtest.backtester`) | exposed only as `cryptomft_sdk.backtest.legacy` (labelled); retired with the file |
| `StrategyProtocol` (159), `StrategyContext` (593), `StrategyRunResult` (606), `StrategyRuntime` (621), `CrossVenueSDKStrategy` (746) | **(i) logic with no other home** (the strategy runtime the 17 Aug "Strategy SDK" row names) | exposed now by `cryptomft_sdk.strategy`; MOVED unchanged into the core at T13a |
| `TestnetTransport` (167), `_native_liquidity` (173), `TestnetVenueAdapter` (193), `immediate_fill_testnet_transport` (775) | **(i) logic; on the testnet session path** | exposed by `cryptomft_sdk.forward`; MOVED into `testnet.py` at T13a |
| `LookaheadError` (373), `FeatureDefinition` (378), `FeatureValue` (390), `FeatureAPI` (402) | **(i) logic** (feature store, as-of reads, the look-ahead guard) | exposed by `cryptomft_sdk.features` (U2); MOVED at T13a |
| `CanonicalDataAPI` (517), `PortfolioAPI` (540), `RiskAPI` (557), `OMSAPI` (572) | (ii) thin wrappers over `OrderBook`, `OMS`, `Ledger`, `RiskEngine` | exposed under their old names in `features`/`oms`/`risk` for the migration notes; retired at T13 |

### U5. Files and folders the first block did not name
- Core own project at `src/crypto_stat_arb/`: `pyproject.toml`, `uv.lock`, `Dockerfile`, `CMakeLists.txt`, `README.md`, `README_HFT_PLATFORM_KIT.md`, `SDK_API.md`, `docs/`, `examples/`, `scripts/` (13 files), `config/`, `cpp/`, `data/`, `runs/` (51 MB), `reports/` (20 MB), `.git` (79 MB). Decision (T0e): the outer pyproject is the SDK's build.
- CI: core `.github/workflows/wheels.yml`, `image.yml`, `.github/scripts/check_evidence.py`, `release_notes.py`; outer `.github/workflows/image.yml`, `sor_gates.yml`, `wheels.yml` (three outer workflows, not one).
- `profiles/`: 32 files (30 YAML incl. `legacy_v0`, two spot, two test routing, `v1_18_case_exit_triggers`; 2 freeze files).
- `tests/`: 197 `test_*.py`/files at the top level, plus `fixtures/`, `platform_kit/` (49 files) and `integration_hedge_failure_catalogue.json`.
- Re-exports: **34** files in `new_backtest` carry "Temporary re-export" (the PDF says 16 plus `queue_v2`): 15 top-level, 11 under `execution/` (incl. `tactics/`), 5 in `queue_v2/`, plus `models.py`, `order_book.py`, `venue_state.py`.
- Gates outside the package: `out/integration/GATES.md`, `crypto_MFT_arb_platform/scripts/compare_baselines.py` (G0), `out/integration/day1/run_day.py` + `identity_baselines_3dec/` (identity).
- Loose copies at the outer root (`oms.py`, `ledger.py`, `live_feed.py`, `session.py`, `risk.py` and others) and `FAST_MM/`, `AMM/`, `Bybit_MM/`, `SHFE_decoder/`: not part of the SDK; untouched.

### U10d. Raw files with SHA and identity: gaps against U10 b and c
- EXISTS: `raw_capture.RawCapture.close` writes `raw_manifest.json` with `raw_file_sha256`; under the deferred close (`recorder_close_worker`) the first manifest carries `raw_file_sha256: None` and the worker's second half (`raw_capture.py:236-249`) rewrites it with the hash. `live_feed` writes `live_part_manifest.json` per part and, at session close, `live_manifest.json` with `session_sha256` over the ordered parts (`live_feed.py:1300-1330`). `session_replay.input_rows` records `recorder_sha256` and `recorder_match` for every input file.
- GAP 1: a session that is killed (not closed) has **no `live_manifest.json` and no session-level hash**; a part whose close worker did not finish keeps `raw_file_sha256: None`.
- GAP 2: **neither normalize nor replay refuses** a part without a manifest or with a hash that does not recompute: `session_replay` records `recorder_match` (True/False/None) and goes on.
- GAP 3: the run manifest names input file hashes, not a dataset-manifest hash.
- Smallest fix, DECIDED UNDER GO-AHEAD and placed in the SDK, not in the core (no core behaviour changes): `cryptomft_sdk.quality.verify_recording()` calls the existing `verify_raw_file` / `verify_wire_file` and part manifests and returns a refusal; `cryptomft_sdk.backtest.run_session()` and `normalize` call it first and refuse unless the existing waiver argument is passed, and the waiver is recorded in the SDK's run record. A session-level hash for killed sessions (GAP 1) would need a recorder change: NOT BUILT (core behaviour; owner).

### U16. The compiled matching engine
- Loaded by: `maker_engine.load_cpp_module()` (inserts `src/crypto_stat_arb/sim_engine` into `sys.path`, imports `mm_matching_engine`), used by `maker_sim` (`simulate-maker`, `session_audit`'s `simulation` component). When absent: returns None, records `cpp_load_error()`; `maker_sim` falls back to `PYTHON_ENGINE_NAME = "python_queue_model"` unless the C++ engine was requested (then `maker_engine.py:314` raises "mm_matching_engine is not usable ... build it with cmake").
- The binary in the tree is **untracked in the core** (`?? sim_engine/mm_matching_engine.cpython-312-darwin.so`), macOS arm64 Python 3.12 only; the Linux VMs have none unless built there.
- Which engine the pinned identity used: the session replay path (queue v2 through `QueueAwareVenueAdapter`) does not call `maker_engine`; the runtime module list of the v1_18 3-hour run in this build's gate runs answers it (`mm_matching_engine` loaded or not): see the gate table below.
- Decision for the SDK (DECIDED UNDER GO-AHEAD, per GAP01/GAP03): the **Python queue model is the supported engine** of the SDK (queue v2 on the session path; `python_queue_model` for the old maker simulator); the C++ engine is optional, research only, never shipped prebuilt in the wheel without its hash and target.

### U18. Outside the package tree
- a. `order_lifecycle_logger/` and the fill-probe tooling at the outer root: sends mainnet orders, owner-run. NOT in the SDK; `research` only reads probe outputs.
- b. VM operations (`out/integration/tokyo_vm`, `okx_recording_2dec`, recorder start/rotation/disk-guard scripts): documented in the runbooks (T11, U9) without host addresses or key paths.
- c. The dataset catalogue (`catalog.json` next to the parts, read by `batch_backtest.py:1144-1160` and `cli.py`): exposed by `quality` and `backtest`; ships without data.

### U20. Dependencies the shipped code really imports (static, all edges)
- Session path (replay, paper, testnet): `certifi, numpy, sklearn, websockets, yaml`. All of `crypto_stat_arb` + `new_backtest`: adds `requests`.
- Declared but used only by the old packages: `aiohttp, fastapi, msgspec, prometheus-client, pydantic(-settings), structlog, tardis-dev, uvicorn`. Declared and imported by nothing in `src/`: `hftbacktest, numba, pyarrow, uvloop/winloop`.
- `scikit-learn` is reached on the session path but declared only in the `backtest` extra; `certifi` is not declared (comes with `requests`). T10: make `numpy, pyyaml, websockets, requests, certifi, scikit-learn` runtime dependencies of the new wheel; remove nothing until T13 (the old packages still ship until then).

### Refactor list (T1 asks for it; DECIDED UNDER GO-AHEAD, smallest behaviour-neutral changes)
- **R1 (blocks T12)**: repository-root path resolution. 16 sites on the session/cli path compute `profiles/` or `config/` from `Path(__file__).parents[N]`: `new_backtest/profiles.py:29-31, 771, 845, 855`; `new_backtest/session_replay.py:61`; `new_backtest/batch_backtest.py:1034`; `new_backtest/backtester.py:1216`; `new_backtest/market_hedge_move.py:807`; core `config.py:1195`, `release.py:400-401`, `ems/layer.py:104, 113, 131`. Smallest fix: one resolver (`new_backtest.profiles.PLATFORM_DIR` falls back to the installed SDK data folder when the checkout layout is absent), the other sites read it. In the checkout the value is unchanged, so identity cannot move. Core sites (`config.py`, `release.py`, `ems/layer.py`) wait: `ems/layer.py` has another session's uncommitted edit.
- **R1 was APPLIED later in this build** (after the coordinator released `ems/layer.py`, 10 Dec): see the refactor list at the end of `docs/sdk_surface.md`.
- R2: `TestnetVenueAdapter` and the U1 logic classes out of `sdk.py` (T13a; after T12).
- No stage was found whose logic exists only inside a CLI handler: `batch_backtest session` calls `batch_backtest.main` -> the session handler; the SDK calls the same `main` with the same arguments (see T7).

## T1 to T14 and U1 to U21: what was built, and where

Reuse note (owner 5 Dec rule), for the whole build:
- **EXISTS:** the logic of every stage, in `src/crypto_stat_arb` and `src/new_backtest` (the core map in CLAUDE.md). The old SDK `crypto_stat_arb/sdk.py` (U1). The command-line entries `crypto_stat_arb.cli.main` and `new_backtest.batch_backtest.main`. The recording checks `raw_capture.verify_raw_file`, `live_feed.verify_wire_file` and `session_replay.input_file_rows`. The override path `profiles.load_profile` / `apply_overrides` / `apply_profile`. The switch table `profiles.SWITCHES`, the schema `config_schema.SCHEMA`, the SBOM writer `scripts/sbom.py` and the wheel workflow. Searched with the import graph (T0b+), `grep -rn` over `src/` and `scripts/`, and the AST public-name scan (1316 names, 211 modules).
- **CHANGE:** R1 only (behaviour-neutral path resolution, see the refactor list): core `release.py` (new function `platform_dir`), `config.py`, `ems/layer.py`; `new_backtest/profiles.py`, `session_replay.py`. Packaging: the outer `pyproject.toml`, `CMakeLists.txt` (package-data install rule) and the platform's copy of `.github/workflows/wheels.yml` (the version check reads the one version source). `README.md` and `LICENSE` are now tracked (`git add -f`): the build needs them and they were gitignored, so a clean checkout could not build the wheel.
- **NEW:** the package `src/cryptomft_sdk/`. This was the owner's order ("develop the one as I instructed"); no existing package exposes the core under one path. Also three test files, `docs/sdk_guide.md`, three generated documents and `examples/sdk_end_to_end.py`. Every SDK function only calls a core function; the list is under "Added in this order".

| Item | State | Where / evidence |
|---|---|---|
| T0 preflight a-e | DONE | sections above |
| T1 surface document | DONE | `docs/sdk_surface.md` (generated). Every public name with its signature, layer, source module and modes, for 25 SDK modules (24 top-level + `backtest.legacy`), 1,246 names after R1; the file table; the coverage matrix; the refactor list |
| T2 skeleton, `__version__`, `__all__`, `py.typed`, surface-change test, import side-effect test | DONE | `src/cryptomft_sdk/__init__.py` (lazy modules: importing the package imports no core module), `_version.py`, `py.typed`; `tests/test_cryptomft_sdk_surface.py` (`--check`); `tests/test_cryptomft_sdk_import_safety.py` (fresh interpreter, audit hook: no socket, no write, no process, no credential read) |
| T3 data stages | DONE | `recording`, `reference`, `normalize`, `quality`, `books`, `features`; SDK functions `recording_identity`, `verify_recording`, `normalize_part` |
| T4 trading stages, no path around risk | DONE | `strategy`, `oms`, `risk`; test `NoPathAroundRisk` (the SDK's own code calls no order-sending method; no mainnet name is exposed; forward starts sessions only through `crypto-stat-arb live-paper`) |
| T5 books of record | DONE | `ledger`, `economics`, `funding`, `accounting` |
| T6 simulation | DONE | `simulation`. Its docstring says "a calibrated L2 queue model, never an L3 reconstruction". A test fails on "L3-aware" anywhere in the SDK or its documents. Every class and function the queue model v2 tests import is the same object as an SDK name (test) |
| T7 backtest and forward | DONE | `backtest.run_session` = `batch_backtest.main(["session", ...])` with the same options and refusals, plus the U10 recording check. `backtest.legacy` = the old engine. `forward.start_paper` / `core_cli` = `crypto-stat-arb live-paper` / any subcommand, through the existing transports only |
| T7c identity through the SDK equals the CLI | see Gates | `tests/test_cryptomft_sdk_entry.py::IdentityThroughTheSdk` (`CRYPTOMFT_SDK_IDENTITY=1`) |
| T8 ems, sor, costs; research EXPLORATORY; impact fit's dependent variable | DONE | `ems`, `sor`, `costs`, `research` (docstring EXPLORATORY); the guide states that the impact fit's dependent variable is the peak mid move |
| T9 reports, ops, config, cli (one subcommand per module) | DONE | `reports` (`release_evidence`), `ops`, `config` (`list_capabilities`, `build_override`), `cli` (`cryptomft-sdk`, test `CommandLine`) |
| T10 packaging | DONE except the lock | See T10 below. The package is in the wheel. One version source (regex provider). Runtime dependencies (U20). Exclusions. Profiles and config tables are package data (CMake install rule) and are found through R1. CI version check, wheel built and listed, secrets scan. NOT DONE: `uv.lock` is not refreshed: offline resolution fails on the `test` extra, which is not in the cache (a pre-existing gap); no download was made |
| T11 guide, example, stability note | DONE | `docs/sdk_guide.md` (install, modules, rules, stability, SDK02 migration, U21 venues, U9 runbooks, limits); `examples/sdk_end_to_end.py` (part 1 offline on the tracked fixtures, tested; part 2 with `--recording`) |
| T12 acceptance from the installed wheel on a VM | Mac install smoke DONE; VM DEFERRED | See "Install smoke from the wheel" below. The VM full days, paper, recording and suite from the wheel are deferred (cut plan, owner 10 Dec) |
| T13 retire the old SDK | DONE (the strategy runtime in `sdk.py` stays: owner, 10 Dec, "Keep it as is") | Owner 10 Dec ("Both", ahead of T12). See "T13" below |
| T14 / U8 requirements status update | NOT DONE | After T12 |
| U1 old SDK logic moved, not dropped | DONE (exposed) | Every `sdk.py` class is reachable through `features`, `strategy`, `forward` and `backtest.legacy` (guide, section 6); the move into the core is R2 (T13a) |
| U2 features module, U3 research module | DONE | `cryptomft_sdk.features`, `cryptomft_sdk.research` |
| U4 every .py file classified, with a test | DONE | `_inventory.classify_files` + `_layout.FILE_RULES`; test `EveryFileIsClassified` (0 UNCLASSIFIED) |
| U5 unnamed files, U6 importers, U15 import graph, U16 compiled engine, U18 outside tree | DONE | T0 sections above |
| U7 SDK01-05 | rows + tests | coverage matrix rows SDK01-07. SDK01: test `NoPathAroundRisk`. SDK02: guide section 6. SDK03: one version source, `cryptomft-sdk version`. SDK04: PARTLY (CI not run on current code; the active GitHub workflow at the outer root builds the older root `pyproject.toml`, not the platform). SDK05: PARTLY (`resilience.py` not wired) |
| U9 runbooks | runbook-lite DONE | guide section 8, "How to run each stage": exact command or SDK call per stage, with what needs keys and what is TEST-only. The full recorder and VM runbooks are deferred (cut plan) |
| U10 raw files, SHA, identity, refusal | DONE except T12f | `quality.verify_recording` (NO_PARTS, PART_WITHOUT_MANIFEST, RAW_SHA256_NONE; deep: HASH_DOES_NOT_RECOMPUTE, RAW_OR_WIRE_CHAIN_BROKEN), `recording.recording_identity`, the refusal in `run_session` with a recorded waiver, tests `RecordingRefusal`. The 29 Oct recording passes (1452 parts; raw and wire not present locally, listed as absent). T12f waits for T12 |
| U11 capability catalogue from the code, with a test | DONE | `docs/sdk_capabilities.md`: 443 rows (211 switches, 232 schema keys). Test: every switch and schema key has a row. "NO READER FOUND" (35) comes from a static search and is not a verdict of unwired |
| U12 coverage matrix with a test | DONE | `_requirements.ROWS` rendered in `docs/sdk_surface.md`; tests: every required ID and every ID in `docs/requirements_traceability.md` has a row, no duplicates |
| U13 generated data-flow document | DONE | `docs/sdk_dataflow.md`. Test: its run-file list equals the files of the pinned v1_18 3-hour run, both ways |
| U14 section-18 reports | DONE | `reports.release_evidence(run_dir)`: the five items with their source files, MISSING where absent; the missing joins are listed in the matrix (N18-E1..E5) |
| U17 extra requirement sources | DONE | 15 Oct, 18 Nov (sections 1-18, F01-F17, evidence items), 17 Aug MR v2.1 (MR, AT), 29 Oct demonstrations, 2 Nov L3 guide invariants. STR/CLK/SIM and SDK06-07: "text not available" |
| U19 CLI gaps | DONE | every SDK module has a subcommand (`names`, plus actions for the SDK functions); anything else of `crypto-stat-arb` goes through `forward core` / `cli core` |
| U20 dependencies | DONE in pyproject | `certifi`, `scikit-learn` added as runtime dependencies (numpy, pyyaml, websockets, requests already there); nothing removed before T13 |
| U21 products and venues | DONE | guide section 7; evidence levels in section 4 |

### T10. Packaging
- `pyproject.toml` (platform, outer repo): `dynamic = ["version"]` from `src/cryptomft_sdk/_version.py` (scikit-build-core regex provider); `src/cryptomft_sdk` in `wheel.packages`; script `cryptomft-sdk`; `certifi` and `scikit-learn` as runtime dependencies; `wheel.exclude` for `advanced_backtest`, `altcoin_mm_v1`, the stale nested copy, the core's `src/` snapshot, tests, scripts, data, runs, reports, `Documents`/`Documents.pub`, key-like files and bytecode.
- **DECIDED UNDER GO-AHEAD:** the two `.so` files stay in the wheel. CMake builds them from source in the build itself, with the source hash compiled in (`mm_matching_engine.__build_info__`), and the GAP03 target job requires them. T0c's prebuilt-binary concern is answered by building, not shipping, the binary. The distribution name was first kept as `hft-platform-kit`; **the owner renamed it `cryptomft-sdk` on 10 Dec** (see "Wheel name and version").
- `.github/workflows/wheels.yml` (platform copy): the release job compares the tag with `_version.py`. **Found:** the workflow GitHub runs is the outer root's `.github/workflows/wheels.yml`, which builds the root `pyproject.toml` (the older tree); the platform's workflow copy is not run by GitHub. Pointing CI at the platform build is an owner decision (SDK04 open).
- Package data: a CMake `install(DIRECTORY ...)` rule in `CMakeLists.txt` puts `profiles/` and `config/` (YAML, JSON, text, CSV, Markdown files only) into `cryptomft_sdk/_platform/`; `crypto_stat_arb.release.platform_dir()` (R1) finds them when no checkout is beside the package. The pinned sha256 checks run on those copies as on the checkout's.
- Secrets scan (grep for key, secret, token and password assignments, PEM headers, cloud and chat tokens, IP addresses and key paths) over every new and changed file and this results folder: no hits.

### Install smoke from the wheel (cut-down T12a, Mac, 10 Dec)
- **Final wheel (after T13): `cryptomft_sdk-0.4.0-cp312-cp312-macosx_15_0_arm64.whl`, 2,816,530 bytes, sha256 `beec63b63024a0d472a1d79c343a2a57f97b815f1b8797a67bca4572a52458ad`** (see T13). Before T13 (after the rename): 3,353,718 bytes, sha256 `c894653176a67ca44666dc6b344a8ea542d3f39dbca5cc14c87a8f72de9d3a6b`. Earlier builds of this order, now superseded: `hft_platform_kit-0.3.0-…`, sha256 `70381da3…65eb`, and `hft_platform_kit-0.4.0-…`, sha256 `37c4dd60…48ad`. All three gave the same smoke results. SBOM (after T13 and the lock refresh): `scripts/sbom.py` gives `pkg:pypi/cryptomft-sdk@0.4.0`, 85 components (`final_wheel_sbom.cdx.json`). Listing: `final_wheel_listing.txt`. Built from a clean export (outer 972ebbd + core 733db8a + this build's files) with `uv build --wheel --offline`, `CXX=/usr/bin/clang++` (Homebrew LLVM clang++ cannot build: T0c).
- Contents: 462 files, 11.13 MB uncompressed. crypto_stat_arb 218, cryptomft_sdk 91 (32 profiles and 24 config tables under `_platform/`), new_backtest 73, trading_platform_poc 69, hft_platform_kit 6, dist-info 5. Not inside: runs, data, reports, .git, caches, `__pycache__`, `.pyc`, advanced_backtest, altcoin_mm_v1, the nested stale copy, `Documents*`, key files. `.so`: the two CMake-built engines only. Secrets scan of every text file: no key material; the IP hits are the documented defaults 127.0.0.1, 0.0.0.0 and the multicast group 239.255.77.77. Entry points include `cryptomft-sdk`. 
- Fresh venv (Python 3.12.0), wheel installed with `--no-deps`, the repository NOT on the path. **Limit:** the full dependency set cannot be installed offline (aiohttp 3.14.x and others are not in the local uv cache; a download needs the owner's yes), so the venv reads the system Python's numpy, pyyaml, scikit-learn, websockets, requests and certifi (`--system-site-packages`; `crypto_stat_arb`, `new_backtest` and `cryptomft_sdk` are not importable from the system Python). With network, `pip install` of the wheel resolves the dependencies normally.
- Results (both wheels): all 25 SDK modules import (1,246 names) from site-packages; `platform_dir()` = `site-packages/cryptomft_sdk/_platform`; `cryptomft-sdk books names` works. `examples/sdk_end_to_end.py` part 1 runs (2 canonical records, both books VALID). A 10-minute session replay through `cryptomft_sdk.backtest.run_session` on the TEST profile v1_21 (29 Oct recording; recording check passes) gives exit 0, economics gate PASS, no input mismatch, decision sha256 `a7240334…4296`, accounting sha256 `6b73f59d…ba2afba`, 0 orders and 0 fills (no trade in that window). **The same run from the checkout gives identical files (compare_sessions 27/27 equal) and identical hashes.** EXPLORATORY; SIMULATED.

### Cut plan (owner 10 Dec, relayed by the coordinator: "keep the cut plan") and the follow-up list
Deferred, not built here: T12 on a VM (full days, paper, three-venue recording, suite from the wheel), T13 retire (owner's typed yes), T14 / U8 traceability updates, the full U9 runbooks (runbook-lite is in the guide), U14 report joins (the per-parent lifecycle join is NOT BUILT), U16 per-target CI builds (and the run manifest naming the engine and its binary hash: a manifest change, so it needs the owner's yes), U19 subcommands beyond those built, U20 dependency pruning, the `uv.lock` refresh (needs network), pointing the active GitHub workflow (outer root) at the platform build, U10 dataset-manifest and session-level hash gaps (T0 U10d), U13 following a paper session (the data-flow file list comes from a replay), U11 columns "default", "modes", "result file" and "requirement IDs" (the catalogue has key, origin, class, set in, readers, tests, SDK module, status and note).

### Wheel name and version (owner 10 Dec, "Yes, fix it")
Reuse note:
- **EXISTS:** the regex version provider already reads `src/cryptomft_sdk/_version.py` (T10c); `scripts/sbom.py._dynamic_version`; the "one version source" test in `tests/test_cryptomft_sdk_surface.py`; the distribution lookups in `hft_platform_kit/__init__.py` (`_package_version`), `trading_platform_poc/__init__.py` and `trading_platform_poc/minreq/manifest.py` (`DISTRIBUTION_NAMES`). Found with grep for `hft-platform-kit`, `hft_platform_kit-` and `version("` over src, tests, scripts, .github and the build files.
- **CHANGE:**
  - `pyproject.toml` `[project] name` set to `cryptomft-sdk`; the version stays dynamic. `_version.py` set to 0.4.0.
  - The three runtime lookups try `cryptomft-sdk` first, then `hft-platform-kit`. Their checkout fallbacks are unchanged, so nothing changes in a checkout, where neither distribution is installed. From the wheel, `hft_platform_kit.__version__` and `trading_platform_poc.__version__` now report 0.4.0; without this change they would have quietly reported their old fallback numbers. `trading_platform_poc` is out of scope in CLAUDE.md: this is the one change the rename forces there.
  - `scripts/sbom.py`: `uv.lock` still names the editable root `hft-platform-kit 0.3.0` and cannot be refreshed offline, so the SBOM takes the lock's editable root under the new name and writes the gap into the SBOM's metadata (`gap:lock-root`). `uv.lock` was not edited.
  - Tests: `test_sbom.py` expects `cryptomft-sdk@0.4.0` and has a new case for the lock root. `tests/platform_kit/test_packaging.py` uses the new globs and reads the version source; this test is environment-only and was not run on this Mac.
  - The new test `test_the_wheel_metadata_reads_the_one_version_source` checks four things:
    - the name is `cryptomft-sdk`;
    - there is no static version;
    - the regex provider's input is `_version.py`;
    - `sbom._dynamic_version` equals `cryptomft_sdk.__version__`.
  - Guide: the install line is now `cryptomft_sdk-0.4.0`, with a note to `pip uninstall hft-platform-kit` first, since both distributions own the same package folders. The guide also states that the shipped wheel is macOS arm64 only, and has a new "Building the wheel on Linux" section. Its build requirements are read from `CMakeLists.txt` (CMake 3.18, `cxx_std_20`, Python development headers) and from `[build-system]` (`scikit-build-core>=1.0.3`, `pybind11>=3.0.4`). The section also has the Homebrew `CXX=/usr/bin/clang++` note. These are instructions only: nothing was run on Linux.
  - Core docs `README_HFT_PLATFORM_KIT.md` and `PUBLISHING.md`: a rename note, the new wheel file names, and release step 1 pointing at `_version.py`.
- **NEW:** no file and no class. The functions are `sbom._lock_with_root` and two test methods.
- **Not changed:** the import packages, the `hft-platform-kit` and `crypto-stat-arb` commands, the old SDK (T13 still needs the owner's typed yes), pinned profiles and `uv.lock`.

Gates:
- **Wheel:** built from a clean export (outer f9a8952 + core 45c190e + these edits; README.md and LICENSE from HEAD), `uv build --wheel --offline`, `CXX=/usr/bin/clang++`.
  - `cryptomft_sdk-0.4.0-cp312-cp312-macosx_15_0_arm64.whl`, 3,353,718 bytes, sha256 `c894653176a67ca44666dc6b344a8ea542d3f39dbca5cc14c87a8f72de9d3a6b`.
  - 462 files, 5 of them in `cryptomft_sdk-0.4.0.dist-info`.
  - No forbidden paths. The two CMake-built `.so` files only. No secrets.
  - `_generate --check` passes in the export.
- **Fresh venv**, wheel installed alone (`--no-deps`):
  - `pip show cryptomft-sdk` reports **Version: 0.4.0**.
  - `hft-platform-kit` is not installed.
  - `cryptomft_sdk`, `hft_platform_kit` and `trading_platform_poc` all report 0.4.0.
  - All 25 modules import (1,246 names).
  - `platform_dir()` is the wheel's `_platform`.
  - **Limit, unchanged:** the full dependency set cannot be installed offline (`uv pip install --offline` with dependencies fails: aiohttp and others are not cached). The venv therefore reads the system Python's numpy stack (`--system-site-packages`).
- **10-minute v1_21 replay from the wheel:** exit 0, economics gate PASS. Decision `a7240334…4296` and accounting `6b73f59d…ba2afba`, the same as before. **compare_sessions against the checkout run: equal, 27 files, 0 different.** No trade in that window, so 0 orders and 0 fills. EXPLORATORY; SIMULATED.
- **Targeted tests** (working tree): 60 passed and 1 skipped (T7c needs `CRYPTOMFT_SDK_IDENTITY=1`) across the three SDK test files, `test_sbom.py` and `test_release.py`. `tests/platform_kit/test_minreq_hardening.py` and `test_minreq_data_plane.py`: 50 passed.
- **G0:** PASS (pass=32, fail=0).
- **`uv lock --check --offline`:** cannot resolve (hypothesis 6.170.15 is not cached). This is the pre-existing gap; the lock refresh needs network.
- **Not run:** the full suite and the v1_18 identity, because the rename touches no replay code and the 10-minute replay is identical; `tests/platform_kit/test_packaging.py`, because it needs a networked `uv build`.

### uv.lock refresh (owner 10 Dec, "Both": the yes for the download)
- Before: the lock still named the editable root `hft-platform-kit 0.3.0`, and `uv lock --check --offline` could not resolve (the `test` extra was not in the lock or the cache).
- **Download:** `uv lock` with network read package metadata from PyPI and resolved 102 packages. Nothing was installed. It was run once in a scratch copy to see the diff, then once in the repo; the two locks are byte-identical.
- **Diff:**
  - The root is renamed: `hft-platform-kit 0.3.0` became `cryptomft-sdk`, recorded with no version because the version is dynamic.
  - The root's dependency list gains `certifi` and `scikit-learn`, which the pyproject already declared; both were already in the lock.
  - The `test` extra resolves: `hypothesis 6.170.15` and `sortedcontainers 2.4.0` are added at their pyproject pins.
  - **No version of any existing package changed, so no runtime pin moved.**
  - uv warns that `polars 1.43.1` and `polars-runtime-32 1.43.1` are yanked. They are existing pins and were not changed.
- `uv lock --check --offline` now passes: "Resolved 102 packages".
- **`scripts/sbom.py`:**
  - The stale-name workaround and its `gap:lock-root` property are removed.
  - `_lock_with_root` now fills in the root's missing version from the one version source, which purls need. A lock without the root is a `KeyError` asking for `uv lock`.
  - The test `test_the_dynamic_root_version_is_filled_in` runs against the real lock.

### T13: the old SDK retired (owner 10 Dec, "Both": the typed yes for T13 ahead of T12, the VM acceptance)
Reuse note:
- **EXISTS:** `crypto_stat_arb.testnet`, the home of the transports, which T13a names. `discarded/<version>/` with its `MANIFEST.md`.
- **CHANGE:** the files listed below, the wheel's packages and commands, and the CMake targets.
- **NEW:** no source file and no class. One function: the package-level `crypto_stat_arb.__getattr__`, a lazy `TestnetVenueAdapter`. The move record `discarded/v1.20/MANIFEST.md` and `SHA256SUMS.txt` are records, not source.

**T13a. Moved into the core, unchanged:**
- **What moved:** `TestnetTransport`, `_native_liquidity`, `TestnetVenueAdapter` and `immediate_fill_testnet_transport`, from `crypto_stat_arb/sdk.py` into `crypto_stat_arb/testnet.py`. The text was checked to be verbatim.
- **Importers:** `testnet.py` no longer imports `.sdk`. The package `__init__` exports `TestnetVenueAdapter` lazily (`__getattr__`), so importing `crypto_stat_arb`, as every replay does, does not import the testnet transports. The v1_18 identity run loads exactly the same module set as before T13: none new, none gone, `crypto_stat_arb.testnet` not loaded.
- **Tests and SDK:** 12 tests now import from `crypto_stat_arb.testnet`. No test patched these names by string. `cryptomft_sdk.forward` sources them from `testnet`.

**T13b. Moved to `discarded/v1.20/sdk_t13_10dec/`:**
- Moved, never deleted; 138 files with a sha256 each.
- Outer tracked files used `git mv`. Core files were copied, their sha256 checked equal, then removed with `git rm`.
- Each item has a line in `discarded/v1.20/MANIFEST.md`.

| Moved | Reason |
|---|---|
| `src/hft_platform_kit/` (5 files) | The old SDK package. No session entry reaches it (T0b graph) |
| `src/trading_platform_poc/` (69 files) | The PoC behind it. No session entry reaches it. Its in-scope piece (`opportunity.py`) was ported into the core earlier; see the coverage check below |
| `cpp/ems.cpp`, and the `_ems` CMake target | The old SDK's native extension. The wheel now builds only `mm_matching_engine` |
| `tests/platform_kit/` (49 files), `tests/fixtures/custom_strategy_example.py` | The old SDK's own tests. They were never in the default gate (`--ignore=tests/platform_kit`) |
| `scripts/mutation_sweep.py` | Aims only at `trading_platform_poc/execution_controls.py` |
| platform `.github/workflows/image.yml`, `Dockerfile` (untracked) | The PoC container (`ENTRYPOINT trading-platform-poc`). GitHub did not run this workflow copy |
| `examples/{custom_strategy,hft_market_making,native_ems,sdk_replay}.py`, outer (untracked) and core copies | Examples of `hft_platform_kit` |
| core `SDK_API.md`, `README_HFT_PLATFORM_KIT.md` | The old SDK's API document and readme |

**Stayed, and why:**

| Stayed | Reason |
|---|---|
| The rest of `crypto_stat_arb/sdk.py` (570 lines): strategy runtime, feature store, the four API wrappers, `BacktestAPI`, `RuntimeMode` | The order's own rules stop it: `StrategyRuntime` depends on `BacktestAPI`, the four wrappers and `FeatureAPI`, so it is one block of logic (U1: never dropped). The package `__init__` and `cli.py` import it (T13c: not moved; reported). **OWNER'S DECISION (10 Dec, relayed by the coordinator): "Keep it as is".** The strategy runtime (`StrategyRuntime` and the wrappers it uses) stays in `crypto_stat_arb/sdk.py` as `crypto_stat_arb.sdk`, with no code change |
| `tests/test_strategy_sdk.py`, `tests/test_sdk_advanced_backtest.py`, `docs/strategy_sdk.md`, `docs/advanced_sdk_backtest.md`, `examples/strategy_sdk.py` | They cover the code that stays |
| Core repo's own project files: `cpp/ems.cpp`, `CMakeLists.txt`, `pyproject.toml`, `Dockerfile` (PoC entrypoint), `.github/workflows/image.yml` (imports `trading_platform_poc.minreq.manifest`), `uv.lock` | They belong to the core's separate project (U5). T0e chose the outer pyproject as the SDK's build. Excluded from the SDK wheel (`wheel.exclude`). **Then fixed on the owner's order (10 Dec, "fix the core build files too")**: see "Core repo's own build files" below |
| Core docs naming the old packages (`EXECUTION_CONTROLS.md`, `HFTBACKTEST_TUTORIAL_TEST_PLAN.md`, `MR_DEMO_GUIDE.md`, `PUBLISHING.md`, `docs/INTEGRATION_*.md` and others), and `docs/strategy_contract*.md` | Text only; they are history. `strategy_contract*.md` still names `trading_platform_poc/opportunity.py` as the PoC's concurrent dispatch |
| `binance_testnet` pytest marker | Unused now; harmless. Left for the U20 clean-up |
| The synthetic `hft_platform_kit/_ems…so` entry in the `test_sbom.py` fixture wheel | A made-up wheel that tests the SBOM's native-extension listing; it does not depend on the package |

**T13d. Packaging:**
- `wheel.packages` no longer lists the two packages, and the commands `hft-platform-kit` and `trading-platform-poc` are gone. The `native_ems` marker is removed.
- The cibuildwheel test-command imports `cryptomft_sdk` and resolves `platform_dir()`. `scripts/build_record.py` no longer lists `hft_platform_kit._ems`; it still records `mm_matching_engine`.
- The CMake project is renamed `cryptomft_sdk_engines`.
- `test_single_edge_formula.py` scans `crypto_stat_arb` and `new_backtest` only.
- The guide states the retirement.
- **Wheel:** 374 files, down from 462. Top level: crypto_stat_arb 205, cryptomft_sdk 91, new_backtest 73, dist-info 5.
  - No `hft_platform_kit/`, `trading_platform_poc/`, `ems.cpp`, Dockerfile or `.github`.
  - One `.so`, `mm_matching_engine`.
  - Entry points: `crypto-stat-arb` and `cryptomft-sdk` only.
  - The wheel still contains `crypto_stat_arb/sdk.py`, the runtime that stays.

### T13 check: the four `test_opportunity*` files moved with `trading_platform_poc` (coordinator, 10 Dec)
CLAUDE.md names `trading_platform_poc/opportunity.py` and its tests as the one PoC piece in scope, with the logic ported into the core rather than copied. The four files hold 76 tests: `test_opportunity.py` 30, `test_opportunity_hardening.py` 26, `test_opportunity_fill_triggered.py` 5 and `test_opportunity_demo.py` 15. They lived in `tests/platform_kit/`, which the default gate has always skipped (`--ignore=tests/platform_kit`), so they never ran in a gate before this move either.

The port already exists. Gate 1 decision 4 carried the hedge-of-a-maker-fill cases into the core OMS as `tests/test_fill_triggered.py::CarriedOverFromTheOpportunityTests`, and its docstring records that the package's own order store, fee currencies and message budget "are not hedge rules and are not carried". Each behaviour and the core tests that cover it:

| PoC behaviour (tests) | Core tests |
|---|---|
| Fill-triggered hedge: hedge only after the maker fill and only for the filled quantity; no fill means no hedge; a partial fill is hedged exactly (fill_triggered 1-3) | `test_fill_triggered.py`: `test_a_maker_fill_is_hedged_for_the_filled_quantity_and_the_chain_reconciles`, `test_maker_never_fills_no_hedge_order_is_ever_sent_and_the_package_is_released`, `test_execute_sends_only_the_maker_and_reserves_the_whole_package`, `test_total_exposure_across_concurrent_chains_never_exceeds_the_reservation` |
| Request validation and the dispatch-mode distinction (fill_triggered 4-5, `test_requests_reject_invalid_shapes`, `test_coordinator_requires_two_venues`) | `test_fill_triggered.py`: `test_the_request_must_name_the_maker_leg`, `test_refused_outside_a_fill_triggered_arb_package`, `test_the_deterministic_policy_is_untouched` |
| Reject classification, reject actions and the retry answer (`test_reject_classification_is_deterministic`, `_actions_cover_every_reason`, `test_retry_classification`, `test_reject_is_classified_and_never_retried`) | `test_perp_venue_semantics.py`: `test_every_reject_row_has_a_retry_answer_and_only_transient_refusals_are_retryable`, `test_classify_reject_finds_a_code_as_rest_or_stream_reason`, `test_an_unknown_reason_is_unclassified_and_never_retryable`; `test_hedge_lifecycle.py::test_a_retry_needs_a_reject_that_permits_it`; `test_fill_triggered.py::test_a_reject_that_does_not_permit_a_retry_goes_to_the_unwind_path` |
| Retry and backoff, rate-limited submission (`test_retryable_error_backs_off_then_succeeds`, `test_rate_limited_submission_delays_then_succeeds`) | `test_hedge_lifecycle.py::test_retries_are_bounded_and_the_intervals_are_recorded`; `test_fill_triggered.py`: `test_repeated_rejection_is_retried_within_the_budget_and_the_intervals_are_recorded`, `test_the_live_transports_reject_text_is_classified_by_its_code_rate_limit_retried_price_band_unwound`, `test_retry_exhaustion_unwinds_after_the_budget_and_never_resends_beyond_it`; `test_rate_limits.py::test_a_risk_reducing_order_at_a_full_window_is_queued_with_priority_never_refused` |
| Ack timeout, a late-landing order and ambiguous submission resolved by query, not resend (`test_ack_timeout_adopts_a_late_landing_order`, `test_ambiguous_submission_is_resolved_by_query_not_resend`, `test_duplicate_reject_adopts_the_existing_order`) | `test_fill_triggered.py`: `test_lost_acknowledgement_is_resolved_by_a_query_and_the_hedge_is_never_resent`, `test_a_maker_dispatch_that_fails_ambiguously_sends_no_hedge_and_keeps_the_reservation`; `test_hedge_lifecycle.py`: `test_a_live_order_found_by_the_query_goes_back_to_submitted_not_to_a_new_order`, `test_a_late_success_of_an_earlier_child_ends_a_waiting_retry`; `test_oms_order_tracking.py::test_an_exception_after_send_is_neither_a_rejection_nor_a_release`; `test_restart_resilience.py::test_a_get_on_a_dropped_connection_is_retried_once_and_a_post_is_never_resent` |
| Partial fill and failed leg unwind, unwind venue and priority, hard timeout (`test_partial_fill_triggers_deterministic_unwind`, `test_unwind_venue_selection_is_deterministic_and_priced`, `test_unwind_priority_overrides_price`, `test_unwind_without_a_quote_flags_reconciliation`, `test_hard_timeout_cancels_and_unwinds`, hardening `test_failed_dispatch_does_not_orphan_the_other_leg`) | `test_oms.py`: `test_failed_leg_dispatches_reduce_only_unwind_and_finishes_flat`, `test_residual_age_deadline_escalates_unwind_to_market`, `test_passive_unwind_is_cancelled_and_escalated_at_deadline`, `test_out_of_bound_residual_cannot_close_when_unwind_fails`; `test_fill_triggered.py`: `test_a_partly_filled_hedge_retries_only_the_remainder`, `test_a_delayed_hedge_report_breaches_the_residual_age_and_escalates`, `test_a_sibling_retry_is_dropped_into_the_plans_unwind_and_the_timers_converge`; `test_oms_unwind_alarm.py::test_exhausted_unwinds_raise_one_persistent_alarm_and_the_plan_is_not_a_success` |
| Idempotence: stable ids, no new orders on a replayed signal, fills booked once (`test_opportunity_id_is_stable_for_a_signal`, `test_client_order_ids_are_stable_across_attempts`, `test_replaying_a_closed_signal_creates_no_new_orders`, `test_fills_are_deduplicated_in_the_ledger`) | `test_oms.py`: `test_parent_idempotency_prevents_duplicate_orders`, `test_two_leg_dispatch_uses_stable_sequence_and_independent_timestamps`; `test_inflight_order_tracking.py::test_repeated_evaluations_cannot_generate_duplicates_while_the_first_order_is_in_flight`; `test_reconciliation.py::test_private_stream_partial_fills_are_incremental_and_idempotent`; `test_oms_amend.py::test_a_confirmed_amend_then_a_duplicate_filled_across_the_replacement_is_booked_once` |
| Write-ahead state, restart recovery and resume (`test_state_is_written_ahead_of_every_external_call`, `test_process_restart_recovers_and_flattens`, `test_recovery_is_idempotent`, hardening `test_resume_never_submits_a_second_order`, `test_inconclusive_resync_never_resubmits`, `test_unwind_indexes_never_collide_after_restart`) | `test_plan_store.py`: `test_restart_restores_dispatch_intent_and_reconciles_venue_state`, `test_partial_fill_state_and_residual_are_persisted`; `test_integration_scenarios.py`: `test_recovery_without_duplicate_send`, `test_today_kill_between_persist_and_send`, `test_reservation_held_and_venue_queried_before_any_replacement`; `test_fill_triggered.py::test_a_resumed_plan_never_submits_a_second_order_for_a_quantity_already_hedged`; `test_oms_order_tracking.py::test_changes_that_happened_while_disconnected_are_recovered_and_booked_once` |
| Risk reservation and release, aggregate limit, capacity (`test_aggregate_risk_limit_blocks_the_opportunity`, hardening `test_cancelled_execution_releases_the_reservation`, `test_risk_is_released_even_when_reconciliation_fails`, `test_capacity_is_released_when_the_opportunity_closes`, `test_an_opportunity_spends_only_what_it_reserved`, `test_two_legs_on_one_venue_reserve_for_both`, `test_refused_message_budget_transmits_nothing`) | `test_oms.py`: `test_package_risk_rejects_before_dispatch`, `test_package_reserves_and_releases_cash_margin_position_and_messages`, `test_message_limit_rejects_entire_plan_before_either_child_dispatches`, `test_throttled_package_stays_open_until_both_children_release`; `test_execution_contract.py`: `test_fills_consume_and_terminal_states_release_every_reservation`, `test_a_failed_unwind_or_hedge_leaves_no_reservation_behind`; `test_inflight_order_tracking.py::test_a_missed_arrival_releases_the_slot_exactly_once` |
| Kill switch and stale feed stop new legs but never an unwind (hardening `test_kill_switch_stops_legs_before_they_reach_a_venue`, `test_a_stale_feed_stops_legs_before_they_reach_a_venue`, `test_an_unwind_leg_is_never_blocked_by_a_saturated_control`) | `test_fill_triggered.py::test_the_kill_switch_stops_new_risk_but_never_the_hedge_of_a_fill_that_already_happened`; `test_oms.py`: `test_the_kill_switch_expires_new_risk_waiting_in_the_queue`, `test_invalid_feed_cancels_ordinary_risk_but_preserves_unwind`, `test_risk_reducing_unwind_continues_under_strategy_stop`; `test_rate_limits.py::test_a_cancel_waits_for_room_with_latency_and_is_never_refused` |
| Reconciliation of several views (`test_reconciliation_compares_four_views`, hardening `test_risk_view_is_not_derived_from_the_leg_table`, `test_closed_opportunity_reports_every_view`) | `test_reconciliation.py`: `test_complete_order_fill_ledger_reconciles_without_orphans`, `test_extra_fill_conflicting_state_and_incomplete_package_are_detected`, `test_orphan_and_account_mismatches_fail_closed`; `test_oms_order_tracking.py::test_unanswerable_venue_keeps_the_order_unresolved_trips_the_kill_switch_and_holds_the_reservation` |
| Fees in another currency (hardening `test_fees_are_reported_per_currency`, `test_a_base_asset_fee_does_not_block_closure`) | Not a hedge rule (Gate 1 decision 4). The core's own fee-asset path is tested in `test_fee_paths.py` (`FEE_ASSET_NOT_QUOTE`) |

Not covered by any core test, by design. These cases test machinery of the PoC that has no core counterpart, so there is nothing in the core to point them at:
- **The PoC's own SQLite opportunity store:** `test_store_refuses_to_reuse_a_client_order_id`, `test_rewriting_a_leg_identity_is_refused`, `test_reference_price_round_trips_through_the_store`, `test_a_ledger_without_the_new_column_is_migrated`, `test_resuming_a_different_signal_is_refused`, `test_signal_hash_covers_price_and_order_type`, `test_slippage_is_stable_across_a_restart`. The core persists plans in `plan_store`; the restart rows above cover it.
- **Its async coordinator's own API:** `test_legs_are_dispatched_concurrently`, `test_two_venue_happy_path_closes_flat` (concurrent dispatch is the PoC's mode; the arb is fill-triggered), `test_result_serialises_for_operators`, `test_timeouts_and_policies_are_validated`, `test_quote_currency_is_derived_from_the_symbol`, `test_absent_control_plane_leaves_behaviour_unchanged`, `test_a_malformed_reservation_is_translated_not_leaked`.
- **The whole of `test_opportunity_demo.py` (15):** the PoC's simulated-venue demo, its command line, the `hft_platform_kit` exports and the native-dependency block, all of which are retired with it.

No missing core rule was found, so no case was ported. The 76 PoC tests are kept, unchanged, in `discarded/v1.20/sdk_t13_10dec/platform/tests/platform_kit/`.


**T13e. Gates.** Run on a clean export: outer b3f4125 + core 7b36c3b + this batch's edits, **with the moved paths deleted from the export**, so the gates test the new tree.
- `_generate --check` passes.
- **G0:** PASS (32/32).
- **v1_18 3-hour identity:** equal, 26 files, 0 different. `mm_matching_engine` not loaded. The runtime module set is identical to the one before T13.
- **T7c**, the same identity through the SDK: PASSED.
- **Full suite** (outside `tests/platform_kit`, which has moved): **4537 passed, 1 failed, 10 skipped, 14 xfailed, 3557 subtests passed.**
  - The one failure is the known export-only test: `test_perp_arb_legs` reads `discarded/v1.0/...`, which the export does not hold. It fails the same way on a clean HEAD.
  - The last full run, before the rename batch, passed 4535. The rename batch added two tests: the version-source test, and an SBOM lock-root test that this batch replaced with `test_the_dynamic_root_version_is_filled_in`.
- **Fresh venv**, wheel installed alone (`--no-deps`, the system numpy stack as before):
  - `pip show cryptomft-sdk` reports 0.4.0.
  - `import hft_platform_kit` and `import trading_platform_poc` fail (absent).
  - All 25 SDK modules import (1,246 names). `crypto_stat_arb.TestnetVenueAdapter` resolves to `crypto_stat_arb.testnet`.
  - The example runs.
- **10-minute v1_21 replay from the wheel:** decision `a7240334…4296` and accounting `6b73f59d…ba2afba`, unchanged. **compare_sessions against the checkout: equal, 27 files, 0 different.** EXPLORATORY; SIMULATED.
- **Not run:** T12, the VM acceptance (the owner chose T13 first), and the core project's own build.

### Core repo's own build files (owner 10 Dec, "fix the core build files too")
Reuse note, written before any edit:
- **EXISTS:** the core repo's own project at `crypto_MFT_arb_platform/src/crypto_stat_arb/`, made of `pyproject.toml`, `uv.lock`, `CMakeLists.txt`, `cpp/ems.cpp`, `Dockerfile`, `.dockerignore`, `.github/workflows/{wheels,image}.yml` and `.github/scripts/{check_evidence,release_notes}.py`. Searched with `git ls-files` in the core repo and grep for `hft_platform_kit`, `trading_platform_poc`, `hft-platform-kit`, `trading-platform-poc`, `_ems` and `mr-acceptance`.
- **Found:**
  - `CMakeLists.txt` builds only `_ems` from `cpp/ems.cpp`. The core never built the sim_engine target; only the outer wheel builds it.
  - `Dockerfile`, `.dockerignore` and `image.yml` exist only for the PoC container (`ENTRYPOINT trading-platform-poc`, `import hft_platform_kit._ems`, `trading_platform_poc.minreq.manifest`).
  - `check_evidence.py` validates only the PoC's `mr-acceptance` bundle.
  - **Already broken before T13:** the core wheel did not build. scikit-build-core 1.1 refuses the `wheel.packages` table `crypto_stat_arb = "."` with "wheel.packages table must match in the last component of the paths". HEAD 733db8a fails the same way with the old packages put back.
- **CHANGE:**
  - Move to `discarded/v1.20/sdk_t13_10dec/core/`, with a MANIFEST line and sha256 each: `CMakeLists.txt`, `cpp/ems.cpp`, `Dockerfile`, `.dockerignore`, `.github/workflows/image.yml`, `.github/scripts/check_evidence.py`, and the parts of `wheels.yml` and `pyproject.toml` that serve only the retired packages (kept there as text).
  - `pyproject.toml`:
    - distribution `hft-platform-kit` becomes `crypto-stat-arb-platform`, the core project's own earlier name (`docs/original_pyproject_crypto_stat_arb.toml`);
    - the description no longer describes the old SDK;
    - the commands `trading-platform-poc` and `hft-platform-kit` are removed;
    - `wheel.packages` uses the list form of the same paths (`../crypto_stat_arb`, `../new_backtest`), with `wheel.cmake = false` because no C++ target is left;
    - `wheel.exclude` gains build output, binaries and the project's own files;
    - `sdist.include` loses `CMakeLists.txt`, `cpp/` and `SDK_API.md`;
    - the `[tool.cibuildwheel]` section goes, because cibuildwheel refuses a pure-Python wheel.
  - `wheels.yml`:
    - the `acceptance` job (PoC `mr-acceptance`) is removed;
    - the cibuildwheel matrix becomes one `uv build --wheel`;
    - the release job no longer needs or attaches the evidence bundle and the container note.
  - `uv.lock`: relocked offline. The root is renamed, and nothing else changes (checked below).
- **NEW:** no source file and no class. No function.
- **Not changed:**
  - Any rule, any profile, any `.py` file of the core.
  - The core's runtime dependencies: some were the PoC's (`hftbacktest`, `fastapi`, `tardis-dev`, `uvicorn`), but pruning them changes the lock and is U20, deferred.
  - `release_notes.py`, which reads `CHANGELOG.md` and is generic.

Done:
- **Moved:** the six files named in the reuse note are in `discarded/v1.20/sdk_t13_10dec/core/`, with the two "before" copies. The MANIFEST has a line for each, and `SHA256SUMS.txt` now lists 146 files.
- **`pyproject.toml` and `wheels.yml`:** edited as the reuse note says. Nothing in the core repo's build files names `hft_platform_kit`, `trading_platform_poc`, `_ems` or the old commands, except comments that record the removal. The `hftbacktest` dependency is a PyPI package, not the retired code.
- **`uv.lock`:** relocked offline. The only change is the root, `hft-platform-kit 0.3.0` → `crypto-stat-arb-platform 0.3.0`; its dependencies, metadata and dev group are equal, and no other package changed. `uv lock --check --offline` passes (100 packages).
- **Generated docs:** `docs/sdk_surface.md` was regenerated (one row fewer: the moved `check_evidence.py`). The SDK notes (R2, the `sdk.py` class) now record the owner's "Keep it as is".

Proof that it builds:
- **Core wheel:** built offline from a clean export (core 7613d07 with these edits and the moved files removed; outer 5f69aac beside it), `uv build --wheel --offline`.
  - The result is `crypto_stat_arb_platform-0.3.0-py3-none-any.whl`, 1,616,245 bytes, sha256 `8ef166ecad419c1f2f78d12aa41821c7a4ed88a3ee48e18799477e2ba0130098`. It is pure Python, so `CXX` is not used.
  - 205 files: crypto_stat_arb 127, new_backtest 73, dist-info 5.
  - **All 115 tracked core modules are in it.** No old-SDK file, no binary, no Dockerfile, no `.github`.
  - Its one command is `crypto-stat-arb`.
  - scikit-build-core warns that it found no `CMakeLists.txt` for the minimum CMake version and uses 3.15; this has no effect, because CMake is not run.
- **Before these edits the core wheel did not build at all,** with the error above. This build is the first one that works.
- **Fresh venv**, wheel installed alone (`--no-deps`, the system numpy stack as before):
  - `pip show crypto-stat-arb-platform` reports 0.3.0.
  - `session`, `oms`, `paper_live`, `testnet`, `sdk`, `ems.layer`, `simulation.queue_adapter`, `new_backtest.session_replay` and `batch_backtest` import.
  - `crypto_stat_arb.TestnetVenueAdapter` resolves to `testnet`.
  - `hft_platform_kit`, `trading_platform_poc` and `cryptomft_sdk` are absent.
  - `crypto-stat-arb --help` works.
- **Limit, not new:** the core wheel has never carried the profiles, so a profile run needs a checkout or the SDK wheel.
- **Dockerfile and `image.yml`:** moved, not rebuilt; nothing is left to build. No docker build, no download.
- **`wheels.yml`:** checked statically. It parses as YAML. Its jobs are `tests`, `wheels`, `sdist` and `release`, with `release` needing the other three. Every path it names exists (`.github/scripts/release_notes.py`). It needs the platform checkout beside the repository (`../new_backtest`), as before; it was not run on GitHub.
- **Tests:** no test reads these build files (grep over both `tests/` folders). The targeted tests in the export are the three SDK test files, `test_release.py`, `test_sbom.py` and `test_single_edge_formula.py`: 61 passed, 2 skipped, and 1 failed before the regeneration. That failure was the surface drift, `check_evidence.py` listed. After the regeneration, `test_cryptomft_sdk_surface.py` passes 19/19 in the working tree.
- **G0:** PASS (32/32).
- **Not rerun:** the v1_18 identity and the full suite. No `.py` file outside the SDK's notes changed.

## Gates of this build
Gated on a clean export: outer 972ebbd + core 733db8a + exactly this build's files (`$HOME/cmft_mac_runs_20261208/sdk_final_10dec`, outside the repository). The generated documents were regenerated inside the export: identical to the working tree's, so no other session's uncommitted state is in them.
- Baseline before any code (export of outer 54208db / core 7327a6e): G0 PASS 32/32; v1_18 3-hour identity 26/26 equal; suite 4308 passed, 3 failed (`test_data_checks` v1_2 flag, `live_feed_a9` rotation, `perp_arb_legs` fee presets), 192 skipped.
- **Final** (with R1, packaging and the SDK):
  - `cryptomft_sdk._generate --check`: checked.
  - G0: **PASS** (pass=32, fail=0).
  - v1_18 3-hour identity through the command line: **equal, 26 files, 0 different**; `mm_matching_engine` not loaded.
  - **T7c**, the same identity through `cryptomft_sdk.backtest.run_session` (`IdentityThroughTheSdk`): **PASSED**. It compares file for file with the pinned baseline and checks the decision and accounting sha256 against the command-line run of the same code.
  - Full suite (outside `tests/platform_kit`): **4535 passed, 1 failed, 10 skipped, 14 xfailed**. The failure is `test_perp_arb_legs::test_both_legs_are_priced_with_perpetual_fee_presets`: it reads `discarded/v1.0/scripts/run_sol_wf.py`, which the export does not hold. It fails the same way on a clean HEAD export without this build, and passes in the working tree.
  - An earlier full run on this code, before the version and `sbom.py` fix, had 10 failures: those 2 export-environment ones (the other was a timing test of `live_feed_a9` that changes from run to run) and 8 in `test_sbom.py` caused by the dynamic version. `scripts/sbom.py` now reads the one version source, and all 8 pass.
  - SDK tests in the working tree: 42 passed, 1 skipped (T7c, which needs `CRYPTOMFT_SDK_IDENTITY=1`).
- **Not run:** `tests/platform_kit` (environmental on this Mac, as today), G1/G3, T12 on a VM.

## Added in this order
- **New files**, all in the new package the order covers, each with a one-line reason:
  - `src/cryptomft_sdk/__init__.py`: the package (lazy modules), `__version__`, `__all__`, `MODULES`.
  - `src/cryptomft_sdk/_version.py`: the one version source (0.4.0, owner to confirm).
  - `src/cryptomft_sdk/py.typed`: typed-package marker.
  - `src/cryptomft_sdk/_layout.py`: the single map (SDK modules, what each exposes, layers, file classification rules).
  - `src/cryptomft_sdk/_inventory.py`: the AST and import-graph reader of the core (no imports of the core).
  - `src/cryptomft_sdk/_generate.py`: writes and checks the SDK modules and the three generated documents from the code.
  - `src/cryptomft_sdk/_requirements.py`: the coverage matrix rows (data).
  - `src/cryptomft_sdk/_entry.py`: the SDK's own functions; each only calls the core.
  - `src/cryptomft_sdk/_cli.py`, `__main__.py`: `cryptomft-sdk`.
  - The 25 generated module files `src/cryptomft_sdk/{recording,...,research}.py`, `backtest/__init__.py`, `backtest/legacy.py`: imports and `__all__` only (a test checks it).
  - Tests: `tests/test_cryptomft_sdk_surface.py`, `test_cryptomft_sdk_entry.py`, `test_cryptomft_sdk_import_safety.py`.
  - Docs: `docs/sdk_guide.md`; generated `docs/sdk_surface.md`, `sdk_capabilities.md`, `sdk_dataflow.md`.
  - Example: `examples/sdk_end_to_end.py`.
  - Results: this file, `t0_import_graph.json`, `t0_wheel_listing.txt`.
- **New classes:**
  - `cryptomft_sdk._entry.RecordingRefused`: the U10 refusal.
  - `cryptomft_sdk._entry.RunResult`: the T7 result object over a run folder.
- **Changed existing code (extend, not create):** `scripts/sbom.py` (new private functions `_dynamic_version`: the root version from the one version source; `_lock_with_root`: the un-refreshed lock's root under the new name, stated as a gap), R1 sites (see the refactor list), `pyproject.toml`, `CMakeLists.txt`, the platform `wheels.yml`.
- **New functions:**
  - `_entry`: `recording_identity`, `verify_recording`, `normalize_part`, `load_run`, `run_session`, `core_cli`, `start_paper`, `operator_request`, `list_capabilities`, `build_override`, `release_evidence` (and the private `_option`, `_argv`, `_read_json`). Each calls an existing core function; none decides anything about trading.
  - `_cli`: `build_parser`, `main`.
  - `_generate`: `exports`, `module_source`, `surface_markdown`, `capability_rows`, `capabilities_markdown`, `dataflow_markdown`, `targets`, `doc_targets`, `main`.
  - `_inventory`: `source_root`, `modules`, `import_graph`, `reach`, `modes_of`, `public_defs`, `classify_files`.
  - `_requirements`: `state_class`, `markdown`.
  - Core: `crypto_stat_arb.release.platform_dir` (R1: the one resolver of the platform root; behaviour-neutral in a checkout).
- **Wheel name and version order (10 Dec):** no new file or class. New function `scripts/sbom.py._lock_with_root`. New tests: `test_the_wheel_metadata_reads_the_one_version_source` (surface) and `test_an_unrefreshed_lock_root_is_stated` (sbom).
- **uv.lock refresh and T13 (10 Dec):** no new source file and no new class. New functions: the package-level `crypto_stat_arb.__getattr__` (lazy `TestnetVenueAdapter`). Changed: `scripts/sbom.py._lock_with_root` (now fills in the dynamic root version). New test: `test_sbom.py::test_the_dynamic_root_version_is_filled_in`; removed: `test_an_unrefreshed_lock_root_is_stated` (the gap it stated is gone). New records: `discarded/v1.20/MANIFEST.md` and `discarded/v1.20/sdk_t13_10dec/SHA256SUMS.txt`.
- **Core build files (10 Dec):** no new source file, class or function. Records: MANIFEST lines and sha256 entries for the moved files, and the two `.before_t13` copies in `discarded/`.
- **Second function for an existing job:** none. The override check uses the session command's own `load_profile` / `apply_overrides` / `apply_profile`; the recording check uses `verify_raw_file`, `verify_wire_file` and `input_file_rows`.
