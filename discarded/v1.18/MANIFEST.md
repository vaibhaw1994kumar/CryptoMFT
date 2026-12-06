# discarded/v1.18: files retired at the v1_18 candidate

Nothing here is imported or run by the working copy. Files are moved, never deleted (owner 21 Nov, single-candidate order item 3: "do not delete. Move ... to discarded/<version>/ with a MANIFEST line each, in one commit of their own"). They came out of the core repo (`crypto_MFT_arb_platform/src/crypto_stat_arb`, branch consolidate-new-backtest, commit 2925298 removed them there); the full history stays in that repo. Pre-move copies: `crypto_MFT_arb_platform/_backups/items2to5_20261121_065625/` (tar archives and the file list).

| From (core repo) | To | Why |
|---|---|---|
| `src/` (171 tracked: `crypto_stat_arb`, `hft_platform_kit`, `new_backtest`, `trading_platform_poc`) | `discarded/v1.18/crypto_stat_arb/src/` | The `src/` of the snapshot that started the core repo (root commit d6d9369, 12 Oct), partly re-synced to 4 Nov; older than the live code in every file checked (PART 1 c). Nothing in the working platform imported it; the 4 core tests, the core scripts and pyproject that reached it were repointed to the live core in 9a1906e (core tests before = after). |
| `crypto_MFT_arb_platform/` (126 tracked: 99 tests, 25 `src/new_backtest`, 1 docs, 1 scripts) | `discarded/v1.18/crypto_stat_arb/crypto_MFT_arb_platform/` | A stale nested copy (CLAUDE.md: "do not edit"); its `src/new_backtest` is byte-identical to the inner snapshot's. |
| `tests/` (107 tracked: 60 files and `platform_kit/`) | `discarded/v1.18/crypto_stat_arb/tests/` | The core repo's own test copy: 63 identical copies and 44 older versions of `crypto_MFT_arb_platform/tests/` (authoritative, run by G1); none exists only here (out/integration/single_candidate/c1_file_lists.md). No gate ran them. The two core evidence scripts that put this folder on their path (`scripts/collect_maker_evidence.py`, `scripts/collect_inventory_residual_evidence.py`) no longer find it: reported, not changed. |
| 13 root documents (BACKTESTING_DEMO_PLAN, BUILD_STATUS, CHANGELOG, CHANGES_FROM_UNIFIED, CHANGES_SUMMARY, CLIENT_DELIVERY, CLIENT_DEMO_30MIN, CLIENT_DEMO_RUNBOOK, CLIENT_POC_OVERVIEW, CLIENT_TESTNET_TEST_PLAN, DEMO_GUIDE, DEMO_PLAN, HFT_VERIFICATION_MATRIX .md) | `discarded/v1.18/crypto_stat_arb/docs/` | Added in the same root commit and never changed; deleted in the working tree by an unknown hand, restored on 21 Nov (owner), now retired. Byte-identical copies remain in `crypto_MFT_arb_platform/` (all 13) and at the `Newproject/` root (12). The core `pyproject.toml` `sdist.include` still names 5 of them: packaging stays in the outer repo (owner 21 Nov). |

## Impact-fit code out of `out/` (order 30 Nov, Part C; owner approved the move 1 Dec)

Copied with `cp -p` (times kept) on 1 Dec 2026. The logic now lives in `crypto_MFT_arb_platform/src/new_backtest/impact_fit.py` and `impact_prep.py`. On the pinned 14 Nov grids the moved code reproduces `impact/impact_fit.json`, `impact/impact_fit_follow.json`, `impact_overlay_settings.json` and `impact_overlay_settings_upper.json` byte for byte (`out/integration/sim_integrity_30nov/partC/repro/compare.txt`).

| From (outer repo) | To | Why |
|---|---|---|
| `out/integration/cost/impact_prep.py` | `discarded/v1.18/out_integration_cost/impact_prep.py` | Fit logic in `out/` (audit B-7). Now `new_backtest.impact_prep` (adds the C2 validity code and a window cut for `data/`). The `out/` file is a thin caller. |
| `out/integration/cost/impact_lib.py` | `discarded/v1.18/out_integration_cost/impact_lib.py` | Shared fit functions; its only importer was `impact_fit_follow.py`. Now in `new_backtest.impact_fit` (the random generator is an argument). Removed from `out/`. |
| `out/integration/cost/impact_fit.py` | `discarded/v1.18/out_integration_cost/impact_fit.py` | The 14 Nov step-C fit. Now `impact_fit.first_fit`. Thin caller kept. |
| `out/integration/cost/impact_fit_follow.py` | `discarded/v1.18/out_integration_cost/impact_fit_follow.py` | The 14 Nov follow-up. It overwrote `impact_overlay_settings.json` after the sweep's runs (audit P-1). Now `impact_fit.follow`, which writes new files only. Thin caller kept. |
| `out/integration/cost/cross_venue.py` | `discarded/v1.18/out_integration_cost/cross_venue.py` | Step D cross-venue regressions. Now `impact_fit.cross_venue`. Thin caller kept. Not re-run on 1 Dec. |
| `out/integration/cost/run_impact_sweep.sh` (as of 14 Nov) | `discarded/v1.18/out_integration_cost/run_impact_sweep.sh` | Pointed at the overwritten settings file. The `out/` copy now names `impact_overlay_settings_first_fit.json` (C4). |

## Part C cross-zero change of 2 Dec, rolled back (owner, 2 Dec)

On 2 Dec the Part C session applied item 2 of a 2 Dec order (relayed by another session): the Part C settings files carried cross 0 with a not-causal label, in a new folder `fit_2dec/`. The owner then had it rolled back to the 1 Dec state ("roll back to 1 dec state", typed in the Part C chat). The four changed files were restored from `crypto_MFT_arb_platform/_backups/partC_cross0_20261202_105156/` (the exact 1 Dec versions). Nothing was committed.

| From (outer repo) | To | Why |
|---|---|---|
| `crypto_MFT_arb_platform/src/new_backtest/impact_fit.py`, `tests/test_impact_fit.py`, `out/integration/cost/run_partc_fit.sh` (2 Dec versions) | `discarded/v1.18/partC_cross0_2dec/src/` | The cross-zero change (`settings_cross`, `cross_label`, `CROSS_RULE`, one test, output folder `fit_2dec/`). Rolled back. |
| `out/integration/sim_integrity_30nov/partC/fit_2dec/` | `discarded/v1.18/partC_cross0_2dec/results/fit_2dec/` | The 2 Dec re-run: identical to `fit/` except for cross 0 and the label in each settings file. Rolled back. |
| `out/integration/sim_integrity_30nov/partC/PARTC_RESULTS.md` (2 Dec version), `PARTC_FILES.md`, `fit/SUPERSEDED.md` | `discarded/v1.18/partC_cross0_2dec/results/` (as `PARTC_RESULTS_2dec.md`, `PARTC_FILES.md`, `fit_SUPERSEDED.md`) | The report, the file list for the cancelled item 6, and the note that marked `fit/` superseded. Rolled back. |

## identity_baselines_28nov_pre_pair_usdt/ (2 Dec 2026)
- `v118_off_3h/session_pair_economics.json` and `g3_v19_1sol/session_pair_economics.json`: the two identity baseline files as pinned on 28 Nov.
- Replaced when the owner added the USDT totals to the pair-economics summary ("Always on, re-pin"). The new files differ only by `summary.pair_usdt` (`out/integration/identity_baselines_28nov/PIN.md`, 2 Dec section).

## identity_baselines_28nov_pre_15oct_gaps/ (3 Dec 2026)
- `v118_off_3h/session_limits_and_stops.json` and `v118_off_3h/session_manifest.json`: the v1_18 identity baseline files before the 15 Oct gap order.
- Replaced on the owner's "Yes, re-pin it". The new files differ only by labels: the A3 Binance bucket status ASSUMED → DOCUMENTED, and the C4 `manifest.requirement_scope` (`out/integration/identity_baselines_28nov/PIN.md`, 3 Dec section).
- `g3_v19_1sol/session_limits_and_stops.json` and `g3_v19_1sol/session_manifest.json` (added later on 3 Dec): the G3 baseline files before the same two labels. G3 differed only by them on the committed heads (`PIN.md`, 3 Dec, the later section).

## out_integration_cross_venue_6dec/ (6 Dec 2026)
- `data_capture_2026-10-30.npz` (90,107,918 bytes, sha256 2a07dc2b27896a8368c3fe3aa08a6af908d1645487d5dead9f6ed118f2fb9e32), from `out/integration/cross_venue_6dec/`: the 100 ms grid of the 30 Oct recording, built on the Tokyo VM for the cross-venue study (outer efb8eb9) and read once there. Moved on the user's 6 Dec "move the npz to discarded" after the study was committed. It stays local and is NOT committed (a 90 MB data file in a public repo); the hash above and in `CROSS_VENUE_RESULTS.md` identifies it.
