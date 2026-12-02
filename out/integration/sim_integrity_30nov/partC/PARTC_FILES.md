# Part C: every file for the commit (1 Dec state; owner's revised 2 Dec order, STEP 1)

Everything is in the OUTER repo (`Newproject/`, branch `integration-2026-11-01`). Part C touched no file in the core repo.
The 1 Dec state stands: the settings in `fit/` carry the fitted cross values 0.78 / 0.22, and the 2 Dec cross-zero change is rolled back (it is in `discarded/`).
Nothing is committed. The build session commits Part C together with the B batch, one file at a time, after the owner's yes. No push.

Legend: `M` modified (tracked), `D` deleted (tracked), `??` new (untracked), `!!` ignored by `.gitignore` (`*.log`, line 29), so it needs `git add -f`.

## 1. Code: 2 files
```
??  crypto_MFT_arb_platform/src/new_backtest/impact_fit.py
??  crypto_MFT_arb_platform/src/new_backtest/impact_prep.py
```

## 2. Test: 1 file (22 tests, all pass)
```
??  crypto_MFT_arb_platform/tests/test_impact_fit.py
```

## 3. Run wrappers in `out/integration/cost/`: 7 files
```
M   out/integration/cost/impact_fit.py            thin caller
M   out/integration/cost/impact_fit_follow.py     thin caller
M   out/integration/cost/cross_venue.py           thin caller
M   out/integration/cost/impact_prep.py           thin caller
D   out/integration/cost/impact_lib.py            moved into impact_fit.py (copy in discarded/)
M   out/integration/cost/run_impact_sweep.sh      C4: points at impact_overlay_settings_first_fit.json
??  out/integration/cost/run_partc_fit.sh         preps the 3 windows and runs partc into fit/
```

## 4. Discarded: 16 files
```
M   discarded/v1.18/MANIFEST.md                   two sections: the 1 Dec move, and the 2 Dec rollback
??  discarded/v1.18/out_integration_cost/cross_venue.py
??  discarded/v1.18/out_integration_cost/impact_fit.py
??  discarded/v1.18/out_integration_cost/impact_fit_follow.py
??  discarded/v1.18/out_integration_cost/impact_lib.py
??  discarded/v1.18/out_integration_cost/impact_prep.py
??  discarded/v1.18/out_integration_cost/run_impact_sweep.sh
??  discarded/v1.18/partC_cross0_2dec/src/impact_fit.py
??  discarded/v1.18/partC_cross0_2dec/src/test_impact_fit.py
??  discarded/v1.18/partC_cross0_2dec/src/run_partc_fit.sh
??  discarded/v1.18/partC_cross0_2dec/results/PARTC_RESULTS_2dec.md
??  discarded/v1.18/partC_cross0_2dec/results/PARTC_FILES.md
??  discarded/v1.18/partC_cross0_2dec/results/fit_SUPERSEDED.md
??  discarded/v1.18/partC_cross0_2dec/results/fit_2dec/partc_fit.json
??  discarded/v1.18/partC_cross0_2dec/results/fit_2dec/impact_overlay_settings_partC.json
??  discarded/v1.18/partC_cross0_2dec/results/fit_2dec/impact_overlay_settings_partC_unfiltered.json
!!  discarded/v1.18/partC_cross0_2dec/results/fit_2dec/partc.log      optional
```

## 5. Results: `out/integration/sim_integrity_30nov/partC/`
```
??  PARTC_RESULTS.md
??  PARTC_FILES.md                                 this list
??  c4_sweep_settings_per_run.json
??  partc.done
??  run_partc_fit.out
!!  tests_before_build.log                         cited by the report: add -f
??  fit/partc_fit.json
??  fit/impact_overlay_settings_partC.json
??  fit/impact_overlay_settings_partC_unfiltered.json
!!  fit/partc.log                                  optional
??  repro/compare.txt
??  repro/inputs_and_originals.sha256
??  repro/impact_fit.json
??  repro/impact_fit_follow.json
??  repro/follow_settings_default_isolated.json
??  repro/follow_settings_upper_all_runs.json
??  repro/repro.done
!!  repro/first_fit.log                            optional
!!  repro/follow.log                               optional
??  gates/run_g1_frozen.sh
??  gates/g1_compare.txt
??  gates/g1.done
??  gates/run_g1.out
??  gates/frozen_at.txt
??  gates/frozen_core_status.txt
??  gates/frozen_outer_status.txt
??  gates/frozen_tree.sha256
!!  gates/g1_pytest.log                            cited by the report: add -f
!!  prep/prep_2024-03-01.log                       cited (crossed-book repair counts): add -f
!!  prep/prep_2024-03-08.log                       cited: add -f
!!  prep/prep_2024-03-11.log                       cited: add -f
??  prep/data_2024-03-01.npz                       8.1 MB   } OWNER'S CHOICE (see below)
??  prep/data_2024-03-08.npz                       5.6 MB   }
??  prep/data_2024-03-11.npz                       7.7 MB   }
??  attempt_80_levels/README.md                    the superseded 80-level attempt
??  attempt_80_levels/run_partc_fit.out
??  attempt_80_levels/fit/partc_fit.json
??  attempt_80_levels/fit/impact_overlay_settings_partC.json
??  attempt_80_levels/fit/impact_overlay_settings_partC_unfiltered.json
!!  attempt_80_levels/fit/partc.log                optional
!!  attempt_80_levels/prep/prep_2024-03-0{1,8}.log, prep_2024-03-11.log   optional
??  attempt_80_levels/prep/data_2024-03-01.npz     8.1 MB   } OWNER'S CHOICE
??  attempt_80_levels/prep/data_2024-03-08.npz     5.6 MB   }
??  attempt_80_levels/prep/data_2024-03-11.npz     7.7 MB   }
```

**The six `.npz` files (42 MB in all) are the owner's choice.** `partc_fit.json` pins each one by sha256, and `run_partc_fit.sh` rebuilds them from `data/`. My suggestion is to leave them out.

## Not Part C files: leave these out
- `discarded/v1.18/crypto_stat_arb/src/crypto_stat_arb/.vscode/settings.json`
- The other untracked files under `out/integration/cost/` (`agn/`, `f_window/`, `identity*`, `cross_venue/`, `*.done`): these come from earlier runs.
- `out/integration/cost/impact_overlay_settings_first_fit.json` is tracked and unchanged.

## Gate notes
- Part C's own G1 was run on 1 Dec on a frozen copy. It gave 93 failures, equal to the baseline (`gates/g1_compare.txt`). The owner's STEP 1 G1 run, with parallel workers, is the build session's job and should include these 3 files: `impact_fit.py`, `impact_prep.py` and `test_impact_fit.py`.
- Targeted check, 2 Dec after the rollback: `PYTHONPATH=src python3.12 -m pytest tests/test_impact_fit.py` gives 22 passed.
- I'm not editing any file on this list from now on. If I ever have to, I'll tell the build session first.
