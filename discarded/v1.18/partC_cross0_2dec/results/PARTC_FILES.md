# Part C: the file list (owner's 2 Dec order, item 6)

Everything is in the OUTER repo (`Newproject/`, branch `integration-2026-11-01`). Part C touched no file in the core repo.
Nothing is committed. Item 6 says: the build session gates this together with the B batch, and each file is committed only after the owner's yes.

## 1. Code (new)
| File | State | Content |
|---|---|---|
| `crypto_MFT_arb_platform/src/new_backtest/impact_fit.py` | new (untracked) | The fits moved from `out/`, plus Part C (C1 date register, C2 D definition, C3 bootstrap, B3/B4 settings). 2 Dec: cross = 0 in the settings (`settings_cross`, `cross_label`, `CROSS_RULE`). |
| `crypto_MFT_arb_platform/src/new_backtest/impact_prep.py` | new (untracked) | The prep moved from `out/`, plus the C2 book-validity codes. March depth uses every held level (`MARCH_DEPTH_LEVELS=None`). |

## 2. Test (new)
| File | State | Content |
|---|---|---|
| `crypto_MFT_arb_platform/tests/test_impact_fit.py` | new (untracked) | 23 tests: C4 repeat on fake books, C2, C1, C3, B3/B4, and the 2 Dec cross-zero test. All pass (2 Dec). |

## 3. Run wrappers in `out/integration/cost/`
| File | State | Content |
|---|---|---|
| `out/integration/cost/impact_fit.py` | modified | Thin caller of `new_backtest.impact_fit` |
| `out/integration/cost/impact_fit_follow.py` | modified | Thin caller |
| `out/integration/cost/cross_venue.py` | modified | Thin caller |
| `out/integration/cost/impact_prep.py` | modified | Thin caller |
| `out/integration/cost/impact_lib.py` | deleted | Its functions are now in `impact_fit.py`; a copy is in `discarded/`. |
| `out/integration/cost/run_impact_sweep.sh` | modified | C4: points at `impact_overlay_settings_first_fit.json`. |
| `out/integration/cost/run_partc_fit.sh` | new (untracked) | Preps the three windows and runs partc into `fit_2dec/`. |

Not changed: `out/integration/cost/impact_overlay_settings_first_fit.json` (cross 0.247 / 0.16), because it records what the 30 Nov sweep used. All the other untracked files under `out/integration/cost/` (`agn/`, `f_window/`, `identity*`, …) belong to earlier runs, not to Part C.

## 4. Discarded originals
| File | State |
|---|---|
| `discarded/v1.18/MANIFEST.md` | modified (new Part C section) |
| `discarded/v1.18/out_integration_cost/{cross_venue,impact_fit,impact_fit_follow,impact_lib,impact_prep}.py`, `run_impact_sweep.sh` | new (untracked), `cp -p` copies of the originals |

`discarded/v1.18/crypto_stat_arb/src/crypto_stat_arb/.vscode/settings.json` is untracked too, but it is NOT a Part C file.

## 5. Results: `out/integration/sim_integrity_30nov/partC/`
| Path | Content | Size |
|---|---|---|
| `PARTC_RESULTS.md`, `PARTC_FILES.md` | The report and this list | small |
| `fit_2dec/` | **Current**: `partc_fit.json` and the two settings files (cross 0) | 52 KB |
| `fit/` | SUPERSEDED 2 Dec (cross 0.78 / 0.22), with `SUPERSEDED.md` | 56 KB |
| `repro/` | The byte-for-byte reproduction of 14 Nov | 40 KB |
| `c4_sweep_settings_per_run.json` | C4: the settings of each sweep run | 8 KB |
| `gates/` | G1 of 1 Dec on a frozen copy (93 = baseline) | 330 KB |
| `prep/*.npz` | The three prepared windows with validity flags | **21 MB** |
| `attempt_80_levels/` | SUPERSEDED attempt, with a README; includes 3 npz | **21 MB** |
| `*.done`, `*.out` | Run markers | small |

**Owner's choice on the npz files (42 MB in all).** `partc_fit.json` pins each one by sha256, and `run_partc_fit.sh` rebuilds them from `data/`. My suggestion is to commit everything except the six `.npz` files. `*.log` files are already ignored by `.gitignore`.

## Suggested commits, one group at a time, after the owner's yes
1. Code and test: groups 1 and 2.
2. Moving the fits out of `out/`: group 3 together with group 4, so that each removed file has its copy in `discarded/`.
3. Results: group 5, without the npz unless the owner says otherwise.
