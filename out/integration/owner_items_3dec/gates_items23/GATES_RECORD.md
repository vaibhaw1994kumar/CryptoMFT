# Owner items 2 and 3 (3 Dec): gate record

Frozen tree: the committed heads (outer 798eafd, core 212940f via `git archive`) plus only this change's files (core config.py, config_schema.py, execution.py, oms.py, session.py; outer src/new_backtest/profiles.py) and the working profiles.

| Gate | Result |
|---|---|
| v1_18 3-hour switch-off identity vs `identity_baselines_28nov/v118_off_3h` | 26/26 equal (`runs/compare.log`) |
| G0 pins | 31 PASS, 0 FAIL (`g0_hashes.txt`) |
| Targeted tests | the 20 test files that touch the unwind, residual policy or switch rows: 716 passed, 2 failed, both from another session's uncommitted `arb.cross_venue_skew_clock` (GuardA field registry; V1_10Rules validity withdrawal), not this change |
| G1, G3 | not run (owner: targeted tests + 3 h identity + G0) |

Tests written first: `../tests_before_build.log` (the 4 new tests failed before the build).
