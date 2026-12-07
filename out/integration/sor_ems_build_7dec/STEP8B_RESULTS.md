# Step 8b: the plan chooser against the fixed pair over six windows (build instructions of 7 Dec)

Status: being built, 7 Dec 2026. All results will be EXPLORATORY (simulated fills).

## Order

Build instructions, Step 8b: "Pick at least six separate windows across at least three days before looking at results. Print them. Arms: fixed pair; chooser shadow; chooser enforce. Same parent sizes. Caps as run settings, labelled ASSUMED. Per arm and window: completion %, cost per completed unit in bps, p95 cost, residual time, maker share. Then the difference chooser minus fixed pair with a bootstrap interval across windows. Say plainly if the interval includes zero."

Owner 7 Dec 2026: "go with your recommendation for any question, without asking me, don't stop until all steps are not finished, complete the entire pipeline".

## Reuse note (written before any code)

- **EXISTS:**
  - The parent is the TEST-only `sor.parent` block: `session.py`, `TradingSession.sor_note_trade`, `_sor_step` and `_open_parent` in `ems/layer.py`.
  - The parent waits `lookback_s` from the first public print the session sees, then opens. So a replay can place a parent only at the start of a recording. The session command takes the first MINUTES of a recording and has no start time.
  - The arms already exist:
    - `execution.hedge.plan_choice` off / shadow / enforce (Step 7);
    - the Step 8a wrapper `step8_tokyo/run_step8a.sh` (the TWAP parent of USD 500k at 735 SOL, v1_22);
    - `collect.py` (aggregates, including hedge stress and routing).
  - Found by reading `session.py` (`_sor_step`, `sor_note_trade`), `config_schema.py` (`sor.parent` is ANY) and the Step 8a wrapper.
- **CHANGE:**
  - In `session.py`, add one optional key, `sor.parent.start_after_s`. Absent or 0 keeps today's behaviour, byte for byte.
  - With it, the parent ignores the prints of the first `start_after_s` seconds after the first print it sees. Its lookback starts then, so it opens at `start_after_s + lookback_s`.
  - The value must be a finite number of 0 or more; anything else refuses the start.
  - `sor` is a TEST-profile block, so no candidate profile can read it.
  - No schema entry is needed: `sor.parent` is ANY in `config_schema.py`.
- **NEW:** no new file or class in the code. One new test in `tests/test_phase3.py` (class `SorPart7Fix`).
  - The window list and the bootstrap are a run wrapper and a read-only summary in `out/integration/sor_ems_build_7dec/step8b/`. There is no logic in `out/` beyond composing committed functions and arithmetic over the collected aggregates.
