# OWN-1: paper wiring and the on-against-off measurement (owner, 5 Dec: "wire OWN-1 for paper and run the measurement")

**Status:** the paper wiring is built, its gates passed and it is committed locally (hashes in the commit messages; not pushed). The measurement ran 5 Dec (below).

## Reuse note (written BEFORE the code; owner rule 5 Dec)

**Searched:** `grep` in core `src/crypto_stat_arb` and `src/new_backtest` for `own_take_decisions`, `withheld`, `NetView`, `NetBook`, `net_book`, `view_books`, `build_queue_simulation`, `router.adapters`, `live_paper_setup`.

**EXISTS:**
- `execution.DeterministicVenueAdapter.withheld` (the pure query).
- `orderbook.NetBook` and `simulation/order_book.NetView` (the read-only net wrappers).
- `simulation/queue_adapter.withheld_in_frame` (raw frame to the book's frame).
- `oms.OMS.net_book` and `_decision_book` (the OMS hook).
- In `new_backtest/session_replay.py`, the replay's OWN-1 provider: `SessionReplay._own_withheld` (cached query), `_decision_views` (the strategy's net views) and `_net_core_book` (the OMS's net book). These are replay-only methods.
- `live_paper_setup` (`session_replay.py`) builds the paper strategy (`view_books` over `paper._views`) and refuses `own_take_decisions`.
- Paper's simulated venue: `queue_adapter.build_queue_simulation` → `QueueAwareVenueAdapter` per venue, reachable as `paper.session.router.adapters`.

**CHANGE:**
1. **Move** the replay's provider logic (the cached query, the net views, the net core book) out of `SessionReplay` into **one** core function in `simulation/queue_adapter.py`, so the replay and paper call the same code. The replay methods become thin calls to it, and their behaviour is unchanged.
2. **`live_paper_setup`:**
   - drop the refusal;
   - when `own_take_decisions` is on and the session's adapters are simulated (they have `withheld`), the builder sets `session.oms.net_book` and gives the strategy net views through the same function;
   - with real venue adapters (no `withheld`), nothing is wired, because the public feed already shows our takes (proposal §3), and the paper setup records that.
3. **Observation counters** for the measurement, kept by that function:
   - decisions;
   - decisions that read a non-zero withheld depth on any venue;
   - queries and cache hits.

   The replay reports them in the manifest's `config_notes` only when the switch is on.

**NEW:**
- One module function, `simulation/queue_adapter.own_take_decision_books(...)`, which returns the two callables (net views for a decision, net book for the OMS). It replaces the three replay methods' bodies, so there is no second copy.
- No new class or file.

## Measurement plan
- **Profile:** the CANDIDATE v1_20 (hedge_cap, edge_size final, sizing_record and hole_policy on).
- **Runs:** two, OWN-1 off (absent) and on (`--set own_take_decisions=true --case own1-on`). Each is the full 29 Oct day at the F02 20k rung: 204.1 SOL, gross 408.2, capital 12,000 per venue, pair close on, as in the Step 4 study.
- **Labels:** MECHANICS ONLY (29 Oct is REJECTED for economics), EXPLORATORY, singapore latency, profile fees. `participation_max` 0.10 is ASSUMED.

**Per run:**
- how often a decision read a non-zero withheld depth (the new counters);
- signals and sizes (the sizing records' binding limits);
- C3 refusals (`hedge_depth_*_at_cap`);
- the hedge cap's touch and reach (`hedge_cap_abs_limit_binds`, `hedge_cap_depth_fallback`);
- the edge's hedge VWAP (signal estimate) against the hedge's fill VWAP;
- maker fills, hedge IOC full / partial / zero, unwinds.

**Where:** the Mac, serial (about 1 h each). Nothing on the VM.

## Built as noted
- **Core `simulation/queue_adapter.py`:** the new function `own_take_decision_books(adapters, core_books, instrument_id, ticks, *, walk_book_of, dp_of, stats)`. It holds the replay's old logic (the cached `withheld` query, the net views, the net core book) and the counters `decisions`, `decisions_nonzero`, `queries` and `cache_hits`.
- **Outer `session_replay.py`:**
  - `_own_withheld` is removed;
  - `_decision_views` and `_net_core_book` call the shared function;
  - with the switch on, the manifest's `config_notes.own_take_decisions_counts` carries the counters.
- **Outer `live_paper_setup`:**
  - the refusal is removed;
  - with the switch on and simulated adapters (they have `withheld`), it sets `session.oms.net_book` and gives the strategy net views from the same function;
  - a real venue adapter gets nothing.

## Tests (`tests/test_impact_model.py::OwnTakeDecisionsPaper`, 2 new; 13 OWN-1 tests in all)
- **Before the build:** the new tests fail (`own1_paper/tests_before_build.log`).
- **After the build:** the 13 OWN-1 tests pass.
- **Revert check:** with the old code put back, the 2 new tests fail (`own1_paper/revert_check.log`).
- **Related files:** 1288 passed and 2 failed (`own1_paper/related_tests.log`). Both failures are the known timing tests in `test_live_feed_a9` (ArrivalStamp, RecorderIoThread), which fail under parallel load. **Rerun alone, both pass** (`own1_paper/timing_rerun_alone.log`).

## Gates (frozen copy, `own1_paper/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_3dec/v118_off_3h`.
- **G0:** **PASS 31/31**.
- **Not run:** G1 (deferred to the end of the group) and G3 (before a push only), per the owner's rule.

## Added in this order (the wiring)
- **New files:** none.
- **New classes:** none.
- **New functions:** `simulation/queue_adapter.own_take_decision_books`. It is the one OWN-1 decision-book provider, shared by the replay and paper, and it replaces the replay-only `_own_withheld` body (no second copy).

## Measurement results (5–6 Dec, Mac; `own1_paper/measure/`)
**Setup:**
- **Profile and day:** v1_20, the full 29 Oct day, the 20k rung (204.1 SOL, gross 408.2, capital 12,000 per venue, pair close on).
- **Runs:** OWN-1 off (absent), then on (`--set own_take_decisions=true`), one after the other.
- **Code:** frozen at core 1188c67 / outer 8f081f6. The Part 3 live-path fix (f3f29f2) does not change a replay: the replay builds its own trackers, and v1_20's `venue_state` block is `depth_quality` alone.
- **Labels:** MECHANICS ONLY (29 Oct is REJECTED for economics), EXPLORATORY, singapore latency, profile fees.
- **Files:** `summary.json`, both run folders and logs.

| | OWN-1 off | OWN-1 on |
|---|---|---|
| Evaluations | 2,099,136 | 2,099,136 |
| Signals | 109 | 109 |
| Maker fills (BYBIT: trade / confirmed cross before / after) | 85 (61 / 5 / 19) | identical |
| Hedge orders (BINANCE): filled / cancelled | 85 / 8 | identical |
| Position at end | BYBIT +408.1 / BINANCE −408.1 (the gross cap) | identical |
| Reject counts | (14 reasons; `hole_beyond_size` 10,227, `no_edge` 2,596,513, …) | **identical, every reason** |
| C3 refusals (`hedge_depth_*_at_cap`) | 0 | 0 |
| **Decisions that read a NON-ZERO withheld depth** | not counted (off) | **0 of 6,384,631** |
| Withheld queries / cache hits | | 219,765,730 / 215,477,083 (98.1%) |
| Wall time | 2,792 s | 3,396 s (+21.6%) |

**Every output file is byte-identical** between off and on, except `session_manifest.json` and `session_run_record.json` (the counters, the case label, the wall time).

**What it means:**
- **On this day, at this size, OWN-1 changed nothing:** no decision ever saw one of our own takes still withheld. Sizing, C3, the edge, the hedge cap and the unwind all read the same depth as with it off.
- **Its cost is real:** about 600 s more wall time over the day, or about 95 µs per evaluation on the Mac. The 220 million withheld queries are 34 per decision.
- **Why zero: NOT VERIFIED.** There are two readings, and a trace would tell them apart:
  - **(a) Released in time:** every take is released before the next decision reads it, under the adapter's `reflected` rule (a public print through the price, or the level shrinking by the take).
  - **(b) A frame mismatch:** with `hedge_arrival_book: truth` (v1_20), the hedge walks the exchange-time truth book, while the query reads the receive-time book. A take recorded against one book may count as released at once on the other.

  The first hedge fill is about 10.6 h into the recording, so a trace means replaying most of the day with the adapter's takes logged at each decision (about 1 h on the Mac, or less on the VM).
  **Traced 6 Dec: it is (b), a marker mismatch.** See "Trace" below.
- **The edge's hedge VWAP against the hedge fill VWAP:** not changed by OWN-1, because the decisions are identical. The mismatch OWN-1 was meant to remove does not come from withheld takes on this day.

## Trace (6 Dec; owner: "Yes, trace it"; `own1_paper/trace/`)

**Note on the order:** this is an `out/` run wrapper with no `src` change, and the reuse note below was written after the wrapper, not before it.

**Reuse note:**
- **EXISTS:**
  - `measure_hotpath.py` (part3/livepath/hotpath) wraps methods with timers. That is a different job: it counts time, not take state.
  - The adapter's `release_stats` counts the real releases, but it does not record what a query saw.
- **CHANGE:** none.
- **NEW:** three run wrappers in `out/`:
  - `trace_own1.py`, observe only;
  - `marker_demo.py`, synthetic books;
  - `run_trace.sh`.

**Run:**
- The same run as the measurement's OWN-1-on run: v1_20, the full 29 Oct day, the 20k rung, pair close on.
- Frozen tree: core 1188c67 / outer 8f081f6.
- Wall time: 2,994 s on the Mac.
- The traced run's outputs are byte-identical to `measure/own1-on` (32 files), apart from `session_manifest.json` and `session_run_record.json`. So the wrapper changed nothing.
- MECHANICS ONLY, EXPLORATORY.

**What the trace logs:**
- Each take recorded by a hedge walk (`_consume`): the book it walked, that book's marker (snapshots, resyncs), and the level.
- Each OWN-1 query (`withheld`, on a cache miss): each take on that side, classified before the query runs, by the same tests as the adapter's `reflected` rule.
- Each real release (`_refresh`): which takes it dropped, and why.

**The cause:**
- With `hedge_arrival_book: truth`, every hedge walks a **throwaway copy** of the truth book (`core_book_from_float`: one snapshot, so its marker is (1, 0)).
- The walk stores that marker under the instrument (`_book_marker["SOLUSDT"] = (1, 0)`).
- OWN-1's query reads a **different book**: the session's core Binance book. Its marker on 29 Oct was (2, 1), then (3, 2), then (4, 3).
- The marker differs, so `release_withheld_on_snapshot` releases every take **in the query's copy** at once, and the query returns empty.
- The adapter's real takes are **not** released: they stay withheld for the next walk.

| Trace count, 29 Oct full day | |
|---|---|
| Hedge walks that took liquidity (all BINANCE) | 85 (86 levels) |
| Truth-book copies made | 93 |
| Walk-book marker | (1, 0) in **85 of 85** |
| `withheld` calls (cache misses) / with a take on that side | 4,288,647 / 118,775 |
| Per-take reads, by class | **marker_mismatch 122,987 of 122,987** (no level_absent, shrunk_out or kept) |
| Queries with a take that returned empty | **118,775 of 118,775** |
| Stored marker at query time | (1, 0) in every query with a take |
| Query-book markers | (3, 2) 106,693; (4, 3) 7,613; (2, 1) 4,469 |
| Real releases at the next walk (on a truth copy) | kept 93, level_absent 10, shrunk_out 5 (**none** by marker) |
| Takes still withheld at the end of the day | 1 |

**How long the takes really lived:**
- The trace keeps the first 40 takes as examples. 10 of them were released during the run.
- For those 10, the time from the take to its real release (exchange time) is a median of **220 s** and at most **774 s**. So the takes were withheld for minutes.
- Over that time OWN-1 read them up to 2,546 times, and each read saw nothing.
- Example: a 2.0 SOL take at 99.0, 20:33:04 UTC. The first query saw a session-book level of 1,270.55 against the walk's published 381.94. By its levels the take was kept, but the marker released it.
- In 10 of the 14 example takes that a query saw, the session book's level was at least the published level. With the markers set aside, those reads would have been non-zero (the examples only, not counted over the day).

**Synthetic check (`marker_demo.py`):**
- A 30 SOL take on a truth copy, queried on a session book with the same levels.
- Session-book marker (1, 0): **withheld {100.0: 30}**.
- Session-book marker (2, 1): **withheld {}**.

**What it means:**
1. **OWN-1 cannot see any take under `hedge_arrival_book: truth`** once the session book has had a second snapshot or a resync, which was always the case on 29 Oct. The measurement's "changed nothing" is **not** evidence that withheld depth does not matter on this day. OWN-1 was blind.
2. **A second finding: the snapshot release never fires on the real path under truth arrival.** Every walk book is a new copy with marker (1, 0), and the stored marker is (1, 0), so the B-2 rule (`release_withheld_on_snapshot`, today = on) never fires on a walk. The takes leave only when a later truth copy shows their level gone or shrunk, and only at the next walk (`own_take_refresh on_read`). The session book had 2 resyncs during the day while takes were held.
3. **The A2 refresh gap shows here too:** releases happen only at the next hedge walk, minutes later.

**Fix options: NOT BUILT, owner decision.** Each would be OFF by default, with tests first.
- **(A) Query side only:** when the query book is not the walk book (a truth-copy walk), OWN-1's `withheld` skips the marker test and applies the level tests to the query book. Execution is unchanged; only the decisions can change.
- **(B) Walk side:** the truth copy carries the truth book's own snapshot and resync counts, so the B-2 rule fires on the real path as designed. Executions can change. This needs the truth book to count its snapshots and resyncs.
- **(C) Query the truth book** (the frame the hedge will walk) at the decision's exchange time, not the session book. This is the heaviest option.
- **Recommendation:** (A) to make OWN-1 see its takes, then rerun the off/on measurement. (B) is a separate realism decision about B-2.

## Added in this order (the trace)
- **New files:** `own1_paper/trace/trace_own1.py`, `marker_demo.py` and `run_trace.sh`. They are run wrappers in `out/` (observe only). Nothing reusable belongs in `src`.
- **New classes:** none.
- **New functions:** none in `src`.
