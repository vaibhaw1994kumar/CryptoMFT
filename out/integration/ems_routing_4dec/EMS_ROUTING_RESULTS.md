# EMS and routing order, 4 Dec 2026: results

**Order:** the owner's two decisions, "yes and yes" (4 Dec).

**Rules followed:**
- Tests first.
- One core writer.
- No keys, no push, no tuning, nothing deleted.

**P&L:** every figure here is EXPLORATORY, with profile, size 1.0 SOL, day and fees stated per row.

| Step | What | Status | Evidence |
|---|---|---|---|
| 1 | `arb.respect_route_map` (OFF by default) | **done** (core e399bc2) | core `strategies/arb_strategy.py` (`_off_route_map`, the pair loop and the closing loop); outer `profiles.py` fills `route_map` from `execution.routing.hedge_venue_of`; `strategy_counters.pairs_skipped_off_map` |
| 2 | no other strategy change | done (the switch only filters which pairs are evaluated) | `strategies/arb_strategy.py` diff |
| 3 | tests first: 238 case, OFF gives the old result, two venues unchanged | done | `tests_before_build.log` (3 failed before), `touched_tests_step1.log` |
| 4 | gate: v1_18 3 h identity 26/26, G0 | **done: 26/26 identical, G0 PASS 31/0** | `gates/runs/compare.log`, `gates/g0_hashes.txt` |
| 5 | v1_20 = v1_19 + five switches; CANDIDATE; v1_19 ARCHIVED; not frozen or pinned | **done** (core e399bc2; outer, see the commit) | `profiles/perp_perp_maker_taker_v1_20.yaml` (sha db39d1d2…), `GATES.md` row. Two prerequisites the loader requires: `arb.entry_hedge_depth_check refuse_short` (hedge_cap; the less strict value, build session's choice) and `venue_state.depth_quality true` (hole_policy) |
| 6 | v1_20 with the five off byte-identical to v1_19 (3 h) | **done, with one labelled difference.** Five off: every file equal except the manifest (profile name, settings hash) and `session_intent_journal.jsonl`, whose rows gain a `depth_quality` observation field from the prerequisite; same rows, decisions, orders, fills, positions. Five and the two prerequisites off: only the manifest differs | `gates/runs/compare_v120_five_off_3h.json`, `compare_v120_all_off_3h.json` |
| 7 | v1_20 full day on 3 Dec beside v1_19 (VM, two venues) | not started | `vm/` |
| 8 | three-venue full day, v1_20 + map {BYBIT: BINANCE} | not started | `vm/` |
| 9 | shadow on the same day | not started | `vm/` |
| 10 | dynamic role TEST profile, full recording | W7's run on the VM (`~/cmft_cp5a_3v_20261204/out_dyn3v`) | pending |
| 11 | split hedge TEST profile, same day | W7's run on the VM (`~/cmft_cp5a_3v_20261204/out_split`) | pending |
| 12 | testnet three-venue start (keys) | NOT RUN: needs the owner's yes for keys | |
| 13 | stress: 10,000 events/s feed; stressed faults with a 3 Dec threshold | **feed burst NOT PROVEN.** `scripts/load_test.py` (now reads `wire.jsonl.gz`, `--max-parts`) on the Tokyo VM, recd4 3 Dec, 6 parts, 2 passes: Bybit 2,994 frames/s (p99 552 us), Binance 2,158 frames/s (p99 777 us), on a VM shared with about 10 replays at nice 10. **The book applied 0 deltas and 0 snapshots**, so the frames did not reach the book: the figure is not the feed path's throughput and nothing about 10,000/s is shown. Cause not found yet (likely the 3 Dec recorder's wire rows vs the load test's channel filter or config). Stressed faults: running (threshold measured from recd4 first) | `vm/load_BYBIT.json`, `vm/load_BINANCE.json` (to copy) |
| 14 | EMS01-EMS03 traceability, this file | in progress | |
