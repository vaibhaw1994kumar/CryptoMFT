# W12 item 1: the session command's --dataset is required (2 Dec)

- **Source:** the W12 review session's batch, sent on the owner's "Yes, send them" (`out/integration/w12_phase3/BACKTESTER_STATUS_2DEC.html`). Gates: targeted tests, the v1_18 3-hour identity and G0.
- **Finding, re-checked in the code:** `batch_backtest session` defaulted `--dataset` to `mar2024`, so a run without the flag put March-2024 matching windows (dedupe 0.15 s, evidence 50 ms; v1_18's own values are 0.05 s and 20 ms) on a 2026 recording. Also found: `apply_profile` ignores an unknown dataset name silently.
- **Built (outer `new_backtest/batch_backtest.py`, `hedge_schedule_study.py`):**
  - `--dataset` is required on the session command; `none` applies no dataset_settings entry (the profile's own values); a name the profile does not define is refused (`session_dataset`).
  - The schedule study takes `--dataset` and passes it on; it is needed only when the study runs a replay (`--from-run` reads a finished run).
  - **No gated output changes:** `run_day.py` and every VM wrapper already pass `--dataset mar2024`.
- **Tests:** `tests/test_session_replay.py::W12Item1DatasetIsNamed` (3), written first (3/3 failed before, `tests_before_build.log`). Two existing tests that called the command without the flag now pass `--dataset mar2024` (`test_impact_model.py` PartDLevel3Gate, and the C5 harness through the study's `--from-run`, which no longer needs it).
- **Related tests** (9 files naming the session command or the study): 531 passed, 2 failed before the fix (the two callers above, `related_tests.log`); after the fix, the affected files: 122 passed.
- **Gates** (frozen copy `treeW1`, `gates/final/`): v1_18 3-hour identity **26/26**, G0 **PASS 31/31**.

## The identity effect (for the owner: should 2026 recordings run with mar2024 or none?)
- **v1_18, 3-hour window, `--dataset none` against the mar2024 baseline: all 26 files equal.** The window has **no fills at all** (session_fills.jsonl is empty in both), so the matching windows cannot act. It shows nothing either way.
- **v1_9 full day 29 Oct (the G3 day, which has fills), `--dataset none` against the G3 baseline (mar2024): 10 of 14 files differ, but the money does not.**
  - Fills: 16 in both runs. Pair rows: 8 gross and 7 net in both. Gross 0.11 USDT and net -0.0234 USDT in both.
  - Only **2 of the 16 fill rows** differ: one Bybit maker order (1.0 SOL at 100.57) fills in two pieces at the same two times. The first piece is 0.08762 SOL with mar2024 and 0.08817 SOL with none; the second piece makes up the rest.
  - The other differing files (maker observations, intent journal, markouts, pair rows, limits, safety events, manifest) carry the same split or the settings themselves.
  - Reading: on this day the 0.15 s vs 0.05 s dedupe and the 50 vs 20 ms evidence window change how one fill is split, not whether or when it fills. One day, 16 fills: thin evidence.
  - Files: `gates/runs/compare_g3.log`, `gates/runs/compare_g3_none_vs_mar2024.json`.
- **Not changed:** the identity baselines and `run_day.py` still use mar2024. Switching them is a re-pin: the owner's call.
