# CryptoMFT SDK guide (distribution `cryptomft-sdk` 0.4.0, import `cryptomft_sdk`)

NEW SDK BUILD, owner 10 Dec 2026. One package and one import path over the whole platform, in pipeline order. The SDK exposes the core and
holds no trading logic: every name is the core's own object (`crypto_stat_arb`, `new_backtest`), or a small SDK function that only calls the
core. Trading behaviour stays in `src/crypto_stat_arb` and `src/new_backtest`.

Generated reference (regenerated from the code, checked by `tests/test_cryptomft_sdk_surface.py`):
- `docs/sdk_surface.md`: every public name with its signature, layer, source module and modes, per SDK module; every source file's class
  (U4); the requirement coverage matrix (U12, U17); the refactor list.
- `docs/sdk_capabilities.md`: every switch and config key, with its class, where it is set, what reads it, its tests and its status (U11).
- `docs/sdk_dataflow.md`: the twelve stages, from recording to reports, and every file a session replay writes (U13).

Regenerate after a core change: `PYTHONPATH=src python3.12 -m cryptomft_sdk._generate` (from `crypto_MFT_arb_platform/`). Use `--check`
to compare without writing.

## Compiled engine: what runs on Linux, or on any host without the macOS binary (U16)

The session path (replay, paper, testnet) never loads the compiled matching engine. Maker fills come from queue model v2 in Python
(`simulation.QueueAwareVenueAdapter`). In the pinned v1_18 3-hour identity run on this build's code, `mm_matching_engine` was **not loaded**
(the gate's runtime module list). The compiled engine (`crypto_stat_arb/sim_engine`, loaded by `maker_engine.load_cpp_module`) serves only the
old maker simulator (`crypto-stat-arb simulate-maker`, the session audit's simulation component). There, if the binary is absent, the loader
returns None and `maker_sim` falls back to the Python queue model (`python_queue_model`); it fails only if the C++ engine was requested
explicitly. A wheel built on a host compiles the engine for that host (CMake, with the source hash compiled in). A wheel built on macOS
arm64 installs only on macOS arm64. On Linux, build the wheel on Linux; nothing on the session path needs the binary.

**The shipped wheel is macOS arm64, CPython 3.12 only** (`cryptomft_sdk-0.4.0-cp312-cp312-macosx_15_0_arm64.whl`). No Linux or Windows
wheel has been built or tested in this build; CI per-target builds are deferred.

### Building the wheel on Linux (instructions only: not run in this build)
What the build needs, read from the build files:
- CPython 3.12 with its development headers (CMake asks for `Python Development.Module`; on Debian/Ubuntu the `python3.12-dev` package).
- A C++20 compiler: `CMakeLists.txt` asks for `cxx_std_20` for the matching engine (`crypto_stat_arb/sim_engine/mm_matching_engine`; the old `hft_platform_kit/_ems` was retired at T13).
  GCC 10+ or Clang 10+ are the usual first versions with enough C++20 for this; the exact minimum has not been tested.
- CMake 3.18 or newer (`cmake_minimum_required(VERSION 3.18)`). scikit-build-core uses a system CMake if it is new enough, else it installs the
  `cmake` wheel into the build environment.
- The build requirements in `pyproject.toml`: `scikit-build-core>=1.0.3` and `pybind11>=3.0.4`. The build frontend installs them into an
  isolated environment, so the build host needs network or a package cache holding them.

Steps, from `crypto_MFT_arb_platform/` in a checkout (README.md and LICENSE must be present: the build reads them):
```
python3.12 -m venv .venv-build && . .venv-build/bin/activate
pip install --upgrade pip build
python -m build --wheel --outdir dist          # or: uv build --wheel -o dist
ls dist/cryptomft_sdk-0.4.0-cp312-cp312-linux_x86_64.whl
```
The result is tagged `linux_x86_64`: installable on the build host and hosts with the same or newer glibc, not a portable `manylinux` wheel
(that needs auditwheel or cibuildwheel, which this build does not do). Then install it as in section 1 and check it:
```
python3.12 -m venv /tmp/sdk && /tmp/sdk/bin/pip install dist/cryptomft_sdk-0.4.0-*.whl
/tmp/sdk/bin/pip show cryptomft-sdk                   # Version: 0.4.0
cd /tmp && /tmp/sdk/bin/python -I -c "import cryptomft_sdk as s; [getattr(s, m) for m in s.MODULES]; print(s.__version__)"
/tmp/sdk/bin/cryptomft-sdk books names
```

**macOS with Homebrew LLVM:** Homebrew's `clang++` cannot build the engines on this Mac (T0c). Build with Apple's compiler:
`CXX=/usr/bin/clang++ CC=/usr/bin/clang uv build --wheel -o dist`.

## 1. Install and first run

From a checkout, nothing to install: `PYTHONPATH=src python3.12 -c "import cryptomft_sdk; print(cryptomft_sdk.__version__)"`.

From the wheel, in a fresh Python 3.12 venv: `pip install cryptomft_sdk-0.4.0-*.whl`, then `pip show cryptomft-sdk` reports 0.4.0. The
distribution is `cryptomft-sdk` (owner, 10 Dec); the wheel holds the import packages `cryptomft_sdk`, `crypto_stat_arb` and `new_backtest`. The old SDK packages
`hft_platform_kit` and `trading_platform_poc` and their commands `hft-platform-kit` and `trading-platform-poc` were retired at T13 (owner,
10 Dec; files in `discarded/v1.20/sdk_t13_10dec/`); the `crypto-stat-arb` and `cryptomft-sdk` commands stay. The one version source is
`src/cryptomft_sdk/_version.py`; the wheel metadata reads it (a test fails if they diverge). **If an older `hft-platform-kit` wheel is
installed in the same environment, `pip uninstall hft-platform-kit` first**: both distributions own the same package folders. The wheel carries the profiles and the
config tables as package data (`cryptomft_sdk/_platform/`). `crypto_stat_arb.release.platform_dir()` (refactor R1) finds them when no
checkout is beside the package, so profiles load from an installed wheel. Recordings are not in the wheel: pass their folder with `--recording`.

Command line: `cryptomft-sdk` (or `python -m cryptomft_sdk`). There is one subcommand per SDK module, and each module has `names`:

```
cryptomft-sdk version
cryptomft-sdk books names
cryptomft-sdk quality verify data/live_sessions/solusdt/2026-10-29/SOLUSDT/<SESSION_ID>
cryptomft-sdk backtest session perp_perp_maker_taker_v1_18 out/x 180 --recording <SESSION_DIR> --date 2026-10-29 --dataset mar2024
cryptomft-sdk config override perp_perp_maker_taker_v1_20 arb.net_ceiling_multiple=1.0 --case ceiling_1x
cryptomft-sdk reports evidence out/x
cryptomft-sdk forward paper --help
```

Offline example: `PYTHONPATH=src python3.12 examples/sdk_end_to_end.py`. With `--recording SESSION_DIR`, it also runs a short replay.

## 2. Modules, in pipeline order

| Module | What it covers | Layer |
|---|---|---|
| `recording` | live public recording of three venues, raw and wire capture, part manifests, recording identity | STABLE |
| `reference` | instruments, contract master, fees, venue capabilities | STABLE |
| `normalize` | raw to canonical events, envelope, alignment, pipeline orchestration | STABLE |
| `quality` | sanity and integrity checks: recording verification (U10), dataset manifest, time integrity, feed health, book gate | STABLE |
| `books` | the L2 book per venue, the float view book, venue state | STABLE |
| `features` | as-of feature reads with a look-ahead guard | STABLE |
| `strategy` | the arbitrage strategy and `strategies/edge.py` (the one place an edge is computed); strategy runtime | STABLE |
| `oms` | session, OMS, order state machine, hedge lifecycle, plan store | STABLE (resilience RESEARCH, not wired) |
| `risk` | pre-trade risk, rate limits, circuit breaker, reservations | STABLE |
| `ledger`, `economics`, `funding`, `accounting` | books of record: positions, economic ledger and gate, funding, margin, borrow, transfers | STABLE |
| `simulation` | the simulated venue: **queue model v2, a calibrated L2 queue model, never an L3 reconstruction**; fill engine, latency, timing, post-only, faults | STABLE |
| `backtest` | the session replay (`batch_backtest session`) and its run folder | STABLE |
| `backtest.legacy` | the old replay engine, for REFERENCE profiles only | LEGACY |
| `forward` | paper, testnet and OKX demo sessions, through the existing transports only | STABLE |
| `ems`, `sor`, `costs` | execution layer and tactics, router, book-walk cost, impact levels 1 and 2 | STABLE (fits RESEARCH) |
| `reports`, `ops`, `config`, `cli` | metrics, TCA, audits, release identity; monitoring, logs, alerts; profiles, schema, overrides; the command line | STABLE |
| `research` | fill-model fits, queue sensitivity, studies, calibration, downloads | RESEARCH (EXPLORATORY) |

The impact fit (`costs`, RESEARCH) uses the **peak mid move** as its dependent variable. Every RESEARCH result is EXPLORATORY.

## 3. Rules the SDK keeps

- **No path around risk (SDK01).** No SDK name sends an order. Orders are sent only by a session (strategy, then execution layer, then risk,
  then OMS) started by the core commands. There is no mainnet adapter. Keys come only from environment variables and are never printed.
- **Simulated against real.** Every run record the SDK writes (`OUTPUT/sdk/sdk_run_record.json`) states its capability, e.g. "SIMULATED
  (replay of a recording: fills from queue model v2, not the venue)". A fill needs a real trade; depth changes never fill.
- **Recording identity (U10).** `backtest.run_session` refuses a recording that does not pass `quality.verify_recording`: no parts, a part
  without `live_part_manifest.json`, or an unfinished raw hash. With `deep=True`, files are also hashed against their manifests, and raw and
  wire chains are checked. It also refuses after the run if the replay's own input rows show a recorder hash mismatch or a missing input.
  `recording_waiver="reason"` runs anyway and records the reason.
  - **Difference from the command line:** `run_session` refuses a run that has no `--recording`. The command line accepts one. This is
    deliberate (U10c), not a bug; pass a waiver to run without a recording.
- **Same arguments, same refusals.** `run_session(profile, out, *options)` passes the command's own options unchanged to
  `batch_backtest session`. TEST profiles, pinned hashes, `--set` without `--case`, and impact level 3 are refused by the core exactly as on
  the command line. The SDK writes its own record in the `sdk/` subfolder, so the replay's files stay byte-identical (T7c).
- **Overrides never edit a profile.** `config.build_override(profile, settings, case=...)` checks the override with the session command's own
  path (`load_profile`, `apply_overrides`, `apply_profile`) and returns the `--set` / `--case` options.

## 4. Evidence levels

| Level | Meaning | What has it |
|---|---|---|
| SIMULATED | replay of a recording or paper on live public books; fills from queue model v2 (a calibrated L2 queue model), never from a venue | every replay and paper figure; every P&L, EXPLORATORY |
| TESTNET / DEMO-PROVEN | exercised with real orders on Bybit testnet, Binance futures testnet or OKX demo (drills of 15 Oct to 7 Dec) | order lifecycle, post-only, amend and cancel, restart reconcile, private streams, unknown chain, kill switch |
| NO EVIDENCE | built, never exercised against a venue | mainnet anything (no adapter); auto-deleveraging; fencing (`resilience.py`, not wired); native L3; perp fill probes |

A spot adapter is not perp evidence. Testnet timings are testnet timings, not production.

## 5. Stability

- **STABLE** names keep their import path and signature within a minor version (0.4.x). A change to one appears in the surface diff
  (`--check` fails until it is regenerated and reviewed).
- **RESEARCH** names may change in any version and their results are EXPLORATORY.
- **LEGACY** names (`backtest.legacy`, `OMSAPI`, `RiskAPI`, `PortfolioAPI`, `BacktestAPI`) exist for the reference profiles and for
  migration. They go in Phase F.
- Collisions are exposed as `<core module>_<name>` (e.g. `books.order_book_OrderBook`).

## 6. Migration from `crypto_stat_arb/sdk.py` (SDK02)

T13 (owner 10 Dec) moved the testnet adapter into `crypto_stat_arb.testnet` (import it from there, or from `cryptomft_sdk.forward`). The rest of
`crypto_stat_arb.sdk` stays for now: it is one connected strategy runtime, and the owner decides its final place. Every name is reachable through
the new SDK:

| Old (`crypto_stat_arb.sdk`) | New |
|---|---|
| `FeatureAPI`, `FeatureDefinition`, `FeatureValue`, `LookaheadError`, `CanonicalDataAPI` | `cryptomft_sdk.features` |
| `StrategyRuntime`, `StrategyContext`, `StrategyRunResult`, `StrategyProtocol`, `CrossVenueSDKStrategy`, `STRATEGY_SDK_VERSION` | `cryptomft_sdk.strategy` |
| `TestnetVenueAdapter`, `TestnetTransport`, `immediate_fill_testnet_transport` | `cryptomft_sdk.forward` |
| `RuntimeMode`, `AdvancedBacktestSpec`, `BacktestAPI` | `cryptomft_sdk.backtest.legacy` (LEGACY) |
| `OMSAPI` / `RiskAPI` / `PortfolioAPI` | `cryptomft_sdk.oms` / `.risk` / `.ledger` (LEGACY) |

Configuration validation exits nonzero on an unknown key (`crypto_stat_arb.config_schema`; profiles: `new_backtest.profiles`). Refactor R2
(T13a) moved the testnet classes; the remaining classes wait on the owner's decision.

## 7. Venues and products (U21)

| Venue | Product | Market data | Paper (simulated fills) | Testnet / demo orders | Mainnet orders |
|---|---|---|---|---|---|
| Bybit | linear perpetual (SOLUSDT) | live public recording | yes | Bybit testnet (`BybitV5LinearTestnetTransport`) | no adapter |
| Binance | USD-M perpetual | live public recording | yes | Binance futures testnet (`BinanceFuturesTestnetTransport`) | no adapter |
| OKX | perpetual swap (net mode, size in contracts) | live public recording; mark, index and funding stream (switch off) | yes | OKX demo (`OkxV5SwapDemoTransport`) | no adapter |
| Bybit, Binance | spot | normalizers; reference profiles `spot_perp_basis_v1`, `spot_spot_maker_taker_v1` | reference only | spot testnet transports | no adapter |
| Binance | options | normalizer only | no | no | no |

Per-venue order types, post-only, reduce-only, amend, self-trade prevention, rate limits, and mark and index definitions, each marked
DOCUMENTED or ASSUMED with its source: `reference.report()` (REF05). Bybit authentication and per-UID limits are ASSUMED. OKX mark and index
definitions are NOT RECORDED.

## 8. How to run each stage (runbook-lite)

Each runbook uses SDK names or the core commands they call. Nothing here starts on a VM, uses keys or sends an order without the owner's yes.

Needs keys: only item 6. TEST-only: item 6 (v1_20 is the only profile a session that sends orders may start from; v1_21, v1_22 and the
test routing profiles are TEST profiles that never send). Everything else is offline or public data.

1. **Record** (public streams, no key). Bybit and Binance: `crypto-stat-arb live-orderbook --config config.yaml --output-dir DIR
   --rotate-seconds 300 --max-runtime-seconds 600` (rotation and sha256 per part as the recorder does today). The three-venue recorder
   (with OKX) runs as the recorder service on the production host (the Tokyo VM), not through the SDK. Check a finished session with
   `cryptomft-sdk recording identity SESSION_DIR` (parts, manifest hashes, one sha256) and `cryptomft-sdk quality verify SESSION_DIR
   [--deep]`. The disk guard, rotation and restart procedures are in the recorder's own notes (`out/integration/okx_recording_2dec`,
   `tokyo_vm`). They give no host addresses or key paths.
2. **Verify, normalise, quality gate.** `crypto-stat-arb verify-raw --raw PART/raw.jsonl` and `crypto-stat-arb verify-wire --wire
   PART/wire.jsonl`, or `cryptomft-sdk quality verify SESSION_DIR --deep` for the whole session. Then
   `cryptomft-sdk normalize part CONFIG PART_DIR OUTPUT` (refused unless the part's raw hash recomputes; a waiver needs a reason) or
   `crypto-stat-arb pipeline-run`. The replay's own quality preflight and dataset manifest run inside step 3.
2b. **Build books.** `cryptomft_sdk.books.OrderBook(venue, instrument)` and `.apply(cryptomft_sdk.config.MarketEvent.from_dict(row))` per
   canonical row (as in `examples/sdk_end_to_end.py`); `crypto-stat-arb book-health` reports a recording's book states.
3. **Replay.** `cryptomft-sdk backtest session PROFILE OUT [MINUTES] --recording SESSION_DIR --date D --dataset LABEL [--set a.b=v --case C]`.
   In Python: `cryptomft_sdk.backtest.run_session(PROFILE, OUT, "10", "--recording", SESSION_DIR, "--date", D, "--dataset", LABEL)`.
   Read the result with `backtest load OUT`, `economics gate OUT` and `reports evidence OUT`; `crypto-stat-arb economics-gate --run-dir
   OUT` re-checks it. Label every P&L EXPLORATORY, with profile, size, days and fees.
4. **Identity check (gate).** Run the v1_18 3-hour identity through the SDK:
   `CRYPTOMFT_SDK_IDENTITY=1 PYTHONPATH=src python3.12 -m pytest tests/test_cryptomft_sdk_entry.py -k IdentityThroughTheSdk`.
   It is compared file for file with `out/integration/identity_baselines_3dec/v118_off_3h`.
5. **Paper.** `cryptomft-sdk forward paper --config config.yaml --strategy-profile perp_perp_maker_taker_v1_20 ...` (exactly
   `crypto-stat-arb live-paper`). Fills are SIMULATED on live public books.
6. **Testnet or OKX demo** (owner's yes each time; v1_20 is the only profile a session that sends orders may start from). Same command with
   `--real-orders-testnet`. Keys are read from the environment: `BYBIT_TESTNET_KEY/_SECRET`, `BINANCE_FUT_TESTNET_KEY/_SECRET`,
   `OKX_DEMO_API_KEY/_SECRET/_PASSPHRASE`. Never print them.
7. **Operator control of a running session.**
   `cryptomft-sdk ops operator-request RUN_DIR ACTION --operator-id ID --reason TEXT`. `ACTION` is one of `activate_kill_switch`,
   `flatten`, `reset_kill_switch`, `reset_breaker`, `reset_unwind_exhausted_alarm`, `clear_liquidation_alarm`. A latched kill switch
   survives a restart; only a named operator reset clears it.
8. **Release.** Run `crypto-stat-arb version` / `health` / `reproduce`, the gates in `out/integration/GATES.md` (G0, identity, suite), and
   `scripts/sbom.py`. Roll back with `crypto-stat-arb rollback`.
9. **VM sync** (the coordinator, after commits). The VM gets committed code from a pushed tag (git archive, hash, rsync without delete). It is
   never edited on the VM.

## 9. Known limits (from the coverage matrix)

- T12 (acceptance from the wheel on a VM, full days) is deferred. The Mac install smoke is in `out/integration/sdk_build_10dec/SDK_BUILD_RESULTS.md`.
- The STR, CLK and SIM requirement ranges, and SDK06-07, are named by the 29 Oct review but are not in the project's copy of the 15 Oct text:
  "text not available".
- `resilience.py` (SDK05, fencing) is exposed as RESEARCH and is not wired. Native L3 reconstruction is NOT BUILT; queue model v2 is a
  calibrated L2 queue model.
- The capability catalogue's "NO READER FOUND" rows come from a static search. Confirm each before calling it unwired.
