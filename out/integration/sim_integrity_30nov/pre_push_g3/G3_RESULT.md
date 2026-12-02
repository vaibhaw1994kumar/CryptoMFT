# Pre-push G3 (2 Dec): v1_9 full day against identity_baselines_28nov/g3_v19_1sol: PASS 14/14

- **Owner:** "Run G3, then push" (relayed); later "don't push to github". G3 kept as its own order, and nothing was pushed.
- **Frozen tree:** core `ba66764`, outer `a68aced` (`a68aced` differs from `91c7687` only by results files). Copied from the working tree, which was clean against both HEADs for every tracked file (`FROZEN_AT.txt`).
- **Run alone** on the Mac: wall time 1,005 s, against 971 s for the 28 Nov baseline.
- **Result:** `equal: true`, 14 files compared, none different (`runs/compare_g3.json`):

| File | Status |
|---|---|
| maker_observations.jsonl | EQUAL |
| session_decision_events.jsonl | EQUAL |
| session_fills.jsonl | EQUAL |
| session_intent_fills.jsonl | EQUAL |
| session_intent_journal.jsonl | EQUAL |
| session_limits_and_stops.json | EQUAL |
| session_manifest.json | EQUAL except the excluded `run` and `manifest.release_identity` (wall time, paths, code hash) |
| session_markouts_decomposed.jsonl | EQUAL |
| session_orders.jsonl | EQUAL |
| session_pair_economics.json | EQUAL |
| session_pair_economics.jsonl | EQUAL |
| session_participation_audit.json | EQUAL |
| session_safety_events.jsonl | EQUAL |
| session_signals.jsonl | EQUAL |

- `session_run_record.json` is skipped by design (wall clock, paths).
- **G1:** not rerun. The final G1 passed on `dade37b` / `071973b`, before OWN-1. A G1 covering OWN-1 was recommended to the owner and has not been started.
