# discarded/v1.20

## sdk_t13_10dec/ (10 Dec 2026): the old SDK, retired at NEW SDK BUILD T13
Owner's order (10 Dec, relayed by the coordinator: the owner answered "Both", the typed yes for T13 ahead of T12, the VM acceptance).
Moved, never deleted. Per-file sha256 in `sdk_t13_10dec/SHA256SUMS.txt` (138 files). The replacement is `cryptomft_sdk` (distribution `cryptomft-sdk`).
Results: `out/integration/sdk_build_10dec/SDK_BUILD_RESULTS.md`, section "T13".

- `platform/src/hft_platform_kit/` (5 files): the old SDK's public package (`hft-platform-kit` command). Not reached by any session entry (T0b graph).
- `platform/src/trading_platform_poc/` (69 files): the PoC platform behind hft_platform_kit (`trading-platform-poc` command, `mr-acceptance`). Not reached by any session entry. Its logic that the arb needs was already ported into the core (`opportunity.py`, latency).
- `platform/cpp/ems.cpp` (1 file): the C++ source of `hft_platform_kit._ems`. The CMake target is removed; the wheel still builds `mm_matching_engine`.
- `platform/tests/platform_kit/` (49 files): the old SDK's own tests (never in the default gate; ENVIRONMENT_ONLY.md inside).
- `platform/tests/fixtures/custom_strategy_example.py`: used only by `tests/platform_kit/test_public_sdk.py`.
- `platform/scripts/mutation_sweep.py`: mutation tool aimed only at `trading_platform_poc/execution_controls.py`.
- `platform/.github/workflows/image.yml`, `platform/Dockerfile` (Dockerfile was untracked): the container image of the PoC (`ENTRYPOINT trading-platform-poc`). This platform workflow copy was not run by GitHub.
- `platform/examples/{custom_strategy,hft_market_making,native_ems,sdk_replay}.py` (untracked): examples of hft_platform_kit.
- `core/SDK_API.md`, `core/README_HFT_PLATFORM_KIT.md`, `core/examples/{custom_strategy,hft_market_making,native_ems,sdk_replay}.py`: from the core repo (`crypto_MFT_arb_platform/src/crypto_stat_arb/`). Copied here, sha256 checked equal, then `git rm` in the core repo.
