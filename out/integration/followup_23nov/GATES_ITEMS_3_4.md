# Gates, follow-up items 3 and 4 (owner 23 Nov), uncommitted oms.py + tests

Code: core 5499f30 + `oms.py` (item 3: the unwind's routing instruction and UNWIND_INTENT record carry the child's own reduce-only flag; item 4: `reconcile_plan` applies the batch of venue states before the hedge timers judge the plan), outer 997168a + `tests/test_fill_triggered.py` (T8UnwindAfterRejectedHedge 2, RecoveryAfterRestart +2). Replays read the frozen snapshot `snap/` (equal to the working tree; `snap/core_head.txt`); G1 ran alone on the working tree, not edited while it ran.

| Gate | Result |
|---|---|
| G1 full suite against the 93 baseline | UNCHANGED (93; 4,194 passed), `g1_compare.txt` |
| G3 v1_9 identity | 14/14 equal, `runs/compare_G3.json` |
| v1_18 full 29 Oct day against batch 3's v1_18 full day (switches off) | 27/27 equal, `runs/compare_v118_full_vs_batch3.json` |
| G0 pins | PASS 31/31 (v1_18 pinned at f2f2f096 unchanged), `g0_hashes.txt` |

What the identity means: on the recorded day the replay never takes either changed path (no unwind on a venue without a position; no restart), so these gates show the changes are inert there, NOT that the new paths work; the new paths are covered by the fake-venue tests only.

Not checked: G5 legacy loop baselines (not in the order's gate list); the fixed unwind and the fixed restart labels on testnet (a T8/T3 rerun needs the owner's yes); a live session (none runs on testnet yet).
