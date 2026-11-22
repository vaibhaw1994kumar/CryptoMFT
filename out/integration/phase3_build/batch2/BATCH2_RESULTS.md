# Phase 3 batch 2: parts 2 to 5 (budget blocks, cap dynamic and schedule, route record file, C5) and the A2 parity command (21-22 Nov 2026)

EXPLORATORY. Every new switch OFF in the core and in v1_18. Snapshot: `snap/` (core 7672328 plus the batch diff, outer 34f1a02, profiles/ and config/ copied unchanged); every replay below read the snapshot, one job at a time; the suite ran on the working tree, which was not edited while it ran.

## Built (contract: "Phase 3, parts 2 to 5")
- Part 2, budget blocks:
  - `execution.budgets.hedge {retries, max_slippage_bps}` and `.emergency {unwind_attempts, max_slippage_bps}` (key path: coordinator 21 Nov), mapped one to one to `hedge_faults.max_retries`, `execution.hedge.max_slip_bps`, `hedge_faults.unwind_max_attempts`, `hedge_faults.unwind_band_bps`;
  - a disagreement with an old key refuses at load;
  - refused: the entry block, unknown blocks and fields (including `max_seconds`), bad values;
  - the manifest's `config_notes.budget_blocks` records each value's source and the governing deadlines (core `config.py`: `apply_budget_blocks`, `budget_load_problems`).
- Part 2, the shared residual clock: `oms.residual.max_residual_age_ms`, default 5,000 when absent; refused when longer than the breaker's `net_exposure_s`; every profile passes.
- Part 3, cap and schedule:
  - the cap list `CAP_RULES` (an unknown value is refused; no alias `fixed`);
  - `dynamic` needs both blocks' `max_slippage_bps` and the residual clock set, or the profile refuses to load;
  - `execution.hedge.schedule`: fast | capped_chunks | slices (fast absent from the hash);
  - **NOT DONE:** `cap: dynamic` at runtime (the quantile is not fitted; it needs A1 numbers from the production host). **NOT APPROVED:** non-fast schedules at runtime (no scheduled slices in the OMS). Both are refused by every runtime (`hedge_policy_fields`, `ExecutionLayer`).
- Part 4, the route record file: `session_route_decisions.jsonl` (shadow only), hash chain verified as read, hashed by the run record; at `ROUTE_RECORDS_MAX` a TRUNCATED last line, with `truncated` and `route_records_dropped` in the manifest; the paper writer writes it too.
- Part 5, C5:
  - `ems/venue_selector.py` `hedge_schedule` and `schedule_refusal` (pure);
  - `new_backtest/hedge_schedule_study.py`, the harness: reads one fast session run's own hedge decisions and the recorded hedge books, evaluates the arms OFFLINE, COUNTERFACTUAL.
- A2: `batch_backtest parity` (paper on the live public feeds with the queue simulator, then the session replay of its own recording, then `parity_report.json`); `live-paper --strategy-set/--strategy-case` for a labelled case (refused with venue_testnet).
- One existing test changed: `test_execution_layer` used `cap: "fixed"` (no such rule) for a cap fixed per intent; it now uses `conditional_edge_breakeven`.

## Gates
| Gate | Result | Cut used |
|---|---|---|
| G1, full suite against 93 | **UNCHANGED** (93; 4,119 passed, +23 new tests), working tree, run alone | one gate set for the batch |
| G3, v1_9 identity | **14/14 equal** (`runs/compare_G3.json`) | once for the batch |
| Switch-off identity, FULL 29 Oct day | v1_18 with the batch code, every new switch off = the Part 1 run `part1/runs/v118_off`: **26/26 equal** (`runs/compare_v118_off_vs_part1.json`) | the Part 1 run reused as the reference (cut 3) |
| Shadow ON against OFF | **FIRST 3 HOURS** of 29 Oct (cut 4, owner 22 Nov): only `session_route_decisions.jsonl` and `session_manifest.json` differ (`runs/compare_shadow_3h_on_vs_off.json`); every order, fill, position and ledger row equal. The 3 hours hold ONE route decision (1 signal, 0 fills): the chain verifies and the decision reproduces, but this is thin evidence | first 3 hours |
| G0 | no profile changed in this batch commit | |

Note: the first run of the chain failed at start (the snapshot lacked `profiles/` and `config/`); fixed by copying them unchanged and rerunning; the overnight session restart stopped one full-day run, which was rerun.

## C5 harness result (EXPLORATORY, COUNTERFACTUAL; `c5_study/hedge_schedule_study.json`)
18 hedge decisions of v1_18 on the full 29 Oct day, 1 SOL each.
- Limits: residual clock 5 s and breaker net_exposure_s 5 s.
- Round trip: 38.6 ms, the hedge send-to-fill p50 of the run (MODEL_DERIVED).
- Arm parameters are harness arguments (ASSUMED).

| Arm | Refused | Cost vs decision touch, mean bps | p50 bps | Unhedged base-seconds, mean | Filled |
|---|---|---|---|---|---|
| fast | 0 | 0.00 | 0.00 | 0.00 | 100% |
| capped_chunks (0.5 SOL every 0.5 s) | 0 | 0.27 | 0.00 | 0.05 | 100% |
| slices (4 over 2 s, linear) | 0 | 1.02 | 1.17 | 0.24 | 100% |

- At the 1 SOL clip the touch holds the hedge, so splitting only waits: fast is cheapest and leaves no unhedged time.
- This covers the candidate's own hedges and does NOT reproduce the earlier study's 100/500/1000 SOL M-vs-P numbers.
- No own-consumption memory between pieces (ASSUMED).

## DONE / NOT DONE
- C1: load rules DONE; the fitted dynamic quantile NOT DONE (needs A1 from the production host).
- C2: hedge and emergency blocks, the residual clock and the one-source rule DONE; entry block absent (owner); escalation path is the existing core one.
- C3 entry refusal on hedge depth: NOT STARTED. C4 stale-quote rule: NOT STARTED.
- C5: function, refusal and harness DONE; a schedule in a live session NOT APPROVED.
- B3/Part 4 file: DONE. B5 policy table: NOT DONE.
- A2: command DONE; the 1-hour paper run on this Mac (labelled clock-gate case) comes next.

## ASSUMED
- Harness arm parameters, and no own-consumption memory between pieces.
- `kill_after_ms` 30,000 (FIXED_IN_CODE, as before).

## Switches left off (22 Nov)
- `execution.budgets` (changes behaviour once a value differs).
- `execution.hedge.cap: dynamic` (NOT DONE).
- `execution.hedge.schedule` non-fast (NOT APPROVED).
- `arb.close_withdraw` (owner 21 Nov).
- `execution.routing.mode: dynamic_role | split` (Part D).

## Not run on this Mac
- A1 real timings, A5 real numbers, the C1 fit: need the production host.
- A3 drills: need the production host and testnet keys.

## Shadow ON in v1_18 (22 Nov)
`execution.routing: {mode: shadow}` added to v1_18 (observe-only; owner rule: ON once its tests and the switch-off identity pass). File hash `7adcbeef` -> **`f2f2f096a402a8a318637816df2a0eeff74dc2c0e25a3bee0f3da3294b44e9ca`**, re-pinned in GATES.md. NOT FROZEN, READY TO PIN; the owner re-pins.
- G1 after the change: **UNCHANGED** (93; 4,119 passed), run alone (`g1_shadow_on_compare.txt`).
- G0: 30/30 PASS.
- One test updated: the CASE profile now also differs from v1_18 in `execution` (shadow is in the candidate only).
- v1_18 replays now write `session_route_decisions.jsonl`. Shadow on against off was checked on the first 3 hours (1 decision); a full-day shadow run is not done yet.
