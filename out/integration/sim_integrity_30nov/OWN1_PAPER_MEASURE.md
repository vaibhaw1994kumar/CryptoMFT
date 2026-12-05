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

## Added in this order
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
- **The edge's hedge VWAP against the hedge fill VWAP:** not changed by OWN-1, because the decisions are identical. The mismatch OWN-1 was meant to remove does not come from withheld takes on this day.
