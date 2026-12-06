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

## Fix A (owner 6 Dec: "Yes, build fix A"): OWN-1's query skips the marker test when it reads a book other than the one the takes were walked on

### Reuse note (written BEFORE the code; owner rule 5 Dec)
**Searched:** grep in core and `new_backtest` for `own_take_`, `_book_marker`, `withheld(`, `own_take_decision_books` and `core_book_from_float`, and the `profiles.SWITCHES` and `config_schema` entries of the `own_take_*` keys.

**EXISTS:**
- `execution.DeterministicVenueAdapter.withheld`: the one OWN-1 query (a pure copy of `_refresh_reflected`).
- `_refresh`: the one real refresh, called before every walk and availability read. It stores the marker in `_book_marker`.
- The run switches for the own-take rules all follow one pattern: a `BacktestConfig` field, set on the adapters in `SessionReplay.__init__`, refused on the old engine and in `live_paper_setup` where not wired, plus a `profiles.SWITCHES` line. The four are `own_take_release`, `own_take_refresh`, `own_take_snapshot_release` and `own_take_decisions`.
- The replay and paper OWN-1 wiring (`own_take_decision_books`, owner 5 Dec).

**CHANGE:**
1. `DeterministicVenueAdapter`:
   - one new attribute, `own_take_query_marker`: `"always"` (default, today) or `"same_book"`;
   - `_refresh` also remembers WHICH book object the stored marker came from (`_marker_book`, written only; execution never reads it);
   - `withheld`, with `"same_book"` on, when the query book is not that object, sets the copy's marker to the query book's own marker. So the marker test cannot release anything, and the level tests (level gone, published decrease) decide alone.
   - The real takes, the stored markers, the counters and every walk are unchanged.
2. `BacktestConfig.own_take_query_marker`:
   - set on the adapters in `SessionReplay.__init__` and in the paper OWN-1 wiring;
   - refused when `own_take_decisions` is off (it would have no reader), refused on the old engine, and an invalid value is refused;
   - noted in `config_notes`;
   - one `profiles.SWITCHES` line.
   - `config_schema` is not touched: the other `own_take_*` keys are replay-level `BacktestConfig` fields and are not in it either.

**NEW:**
- No function, class or file.
- One adapter attribute pair (`own_take_query_marker`, `_marker_book`) and one `BacktestConfig` field.
- **Amended during the build:** one module function, `session_replay.own_take_query_marker(config, own_take_decisions)`. It is the one validator, called by the replay and by paper, so the check is not written twice. No class or file.

### Built as noted
- **Core `execution.py`** (`DeterministicVenueAdapter`):
  - `own_take_query_marker = "always"`, plus `_marker_book`, which `_refresh` sets to the book it refreshes.
  - In `withheld`, with `"same_book"` on and a query book that is not that object, the copy's marker is set to the query book's own (snapshots, resyncs) before today's rule runs on the copy.
- **Outer `new_backtest/backtester.py`:** the `own_take_query_marker` field (default `"always"`). The old engine refuses any other value.
- **Outer `new_backtest/session_replay.py`:**
  - `own_take_query_marker(config, own_take_decisions)`: the one validator.
  - In the replay, with OWN-1 on and `same_book`, the value is set on the adapters, with a `config_notes` line.
  - In paper, it is set on the simulated venue's adapters in the OWN-1 wiring.
- **Outer `new_backtest/profiles.py`:** the `profiles.SWITCHES` line.
- **Backup:** `crypto_MFT_arb_platform/_backups/own1_fixA_20261206_104713/`.

### Tests (`tests/test_impact_model.py`, 7 new; `own1_paper/fixA/`)
1. `test_fixa_1`: today, a take walked on a truth copy is invisible on a session book at (2, 1), and seen at (1, 0). This documents the bug, so it passes before the build.
2. `test_fixa_2`:
   - with `same_book`, the take is seen (100 reads) and the adapter's state is unchanged;
   - the other side reads empty;
   - the next walk on a fresh truth copy gives the same fill, takes and markers in both modes (executions unchanged).
3. `test_fixa_3`: on another book, the level tests still decide. A level that is gone, or shrunk by at least the take, reads empty; a level shrunk by 10 reads 20; an equal or grown level reads 30.
4. `test_fixa_4`: on the walk book itself, a new snapshot still releases everything in both modes (today's B-2 rule, unchanged). It passes before the build.
5. `test_fixa_5`: the old engine refuses the switch.
6. `OwnTakeDecisionsReplay::test_fixa_query_marker_wiring`:
   - the replay sets the value on the adapters only when it is on, with its note;
   - it is refused without OWN-1;
   - an invalid value is refused.
7. `OwnTakeDecisionsPaper::test_fixa_paper_sets_the_query_marker_on_the_simulated_venue`: paper sets `same_book` only when asked, and refuses it without OWN-1.

**Results:**
- **Before the build:** 5 fail and 2 pass (1 and 4, as designed) (`tests_before_build.log`).
  - Test 2 also had a bug of mine (an adapter unpacked where the book was meant). It was fixed during the build. Before the build it failed on its first assertion, before reaching that line.
- **After the build:** 7/7 pass. `test_impact_model.py` and `test_single_candidate.py` (GuardA, the switch registry): **167 passed, 3 xfailed** (`tests_after_build.log`).
- **Revert check** (old code, scratch copy): 4 fail and 2 pass; the replay test is skipped because the March slices cannot be reached from the copy (`revert_check.log`).
- **Whole suite** (run by accident: the file list came out empty, so pytest collected all of `tests/`): **4,997 passed, 92 failed, 1 error** (`full_suite_accidental.log`).
  - Every failure is in `tests/platform_kit`: `ModuleNotFoundError: hft_platform_kit._ems` (the native module is not built here), missing package metadata, and `uv build`.
  - The same folder fails on the old code too (106 failed in the scratch copy). Environmental and unrelated.

### What it will change
- **Nothing with the switch absent:** every profile today.
- **With `own_take_decisions` and `same_book` on, under truth arrival,** OWN-1's decisions will see the takes. On 29 Oct the takes were held for minutes (example releases: a median of 220 s), so sizing, C3, the edge's VWAP and the hedge cap may now read less depth. **The off/on measurement must be rerun** to know by how much. **Run 6 Dec:** see "Fix A measurement" below.

### Gates (frozen copy = outer 773b34b / core 7c65475 + this diff, `own1_paper/fixA/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_3dec/v118_off_3h`.
- **G0:** **PASS 31/31**.
- **Not run:** G1 (end of the group) and G3 (before a push).

## Fix A measurement (6 Dec; owner "Yes, rerun it"; `own1_paper/fixA/measure/`)

**Reuse note:** no code was written for this.
- **EXISTS:** the frozen run wrapper `measure/vm/run_vm.sh` with `run_day_vm.py` (committed 408d13f), and the results reader `hole_cost/compare_cache_runs.py` (HOLE RULE COST). Both were used as they are.
- **CHANGE:** none.
- **NEW:** none.

**Setup:**
- **Code:** the same frozen tree as the fix A gates (outer 773b34b / core 7c65475 + the fix A diff; package sha256 in `measure/vm/PKG_SHA256.txt`).
- **Day and size:** the full 29 Oct day, the 20k rung, as in "Measurement results".
- **Runs:**
  - **Mac:** own1-off.
  - **Tokyo, in parallel:** own1-off, and own1-on-samebook (`own_take_decisions=true`, `own_take_query_marker=same_book`).
- **Labels:** MECHANICS ONLY (29 Oct is REJECTED for economics), EXPLORATORY, singapore latency, profile fees.
- **Not committed:** the run folders, which stay local (`measure/own1-off`, `measure/vm/tokyo/`), and `host.txt`, which holds the VM's host name.
- **Comparisons:** `measure/vm/compare_mac_vs_tokyo_off.json`, `compare_tokyo_off_vs_on_samebook.json`.

**Cross-host check (Mac off against Tokyo off): IDENTICAL decisions.**
- Signals (103), orders (221), fills (170), the pair economics and pair ledger, positions (BYBIT +408.1 / BINANCE −408.1), cash, equity and every reject count are byte-equal or equal.
- The intent journal differs only in the last digit of a depth-quality statistic, written for observation only (for example a z-score ending ...676 against ...679), in 197 of 782 rows. This is a floating-point difference between the two platforms' maths libraries. No decision reads it.
- Both runs print "reconciliation FAIL, gate failures 2", the same on both hosts. It is in the OFF arm on both hosts, so the switch does not cause it. Its cause was not traced in this order.

**OWN-1 off against on with fix A (Tokyo):**

| | OWN-1 off | OWN-1 on, `same_book` |
|---|---|---|
| Decisions that read a NON-ZERO withheld depth | not counted (off) | **283,201 of 6,384,631 (4.4%)**; 0 before fix A |
| Withheld queries / cache hits | | 219,528,775 / 215,241,000 (98.0%) |
| Signals | 103 | 103; **27 with a different sizing record** |
| Sizing quantity | | **unchanged in all 27** |
| Orders, fills, pair economics and ledger, positions, rejects | | **byte-identical** |
| Edge at a quote withdrawal | | 2 of 152 decision events differ: −1.150 → −1.160 bps and −1.884 → −1.887 bps; both quotes were withdrawn (`edge_below_threshold`) in both runs |
| Wall time (Tokyo, shared and loaded host) | 16,218 s | 18,777 s (+15.8%; noisy) |

The 27 changed signals:
- Visible hedge depth falls by a median of 11.8 SOL (max 204.0).
- The hedge cap's depth limit falls by up to 102 SOL.
- The binding limit is participation in 24, the clip in 2 and inventory in 1, the same in both runs.
- The depth limit stays at least 6,955 SOL above the quantity, so it never binds.

**What it means:**
- **Fix A works:** OWN-1's decisions now see our own withheld takes under truth arrival, where before fix A they saw none.
- **On 29 Oct, at this size, it changes no decision.** The depth it removes is tens of SOL against hundreds of thousands visible, and sizing is bound by participation, the clip or inventory, never by depth. The two edge changes are about 0.01 bps, on quotes already withdrawn.
- **Cost:** about 16% more wall time on a loaded host, and 21.6% on the Mac before fix A.
- **Whether to turn OWN-1 on with `same_book` in a profile is the owner's decision.** Both switches stay OFF everywhere. A day or size where depth binds would show more; 29 Oct at the 20k rung cannot.

## Added in this order (fix A)
- **New files:** none in `src`. The results files are in `own1_paper/fixA/` (logs and gates).
- **New classes:** none.
- **New functions:** `new_backtest/session_replay.own_take_query_marker`, the one validator for the replay and paper.
- **New attributes:** `DeterministicVenueAdapter.own_take_query_marker` and `_marker_book`.
- **New config field:** `BacktestConfig.own_take_query_marker` (OFF), with a `profiles.SWITCHES` line.
