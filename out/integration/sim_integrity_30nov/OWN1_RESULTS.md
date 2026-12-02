# OWN-1: one own-take rule for the decisions and the execution walk (built 2 Dec; `own_take_decisions` OFF)

**Owner.**
- "Approve, build later" (the OWN-1 proposal as written, with its §7 recommendations); then "start OWN-1 build now" (2 Dec, relayed).
- The commit was approved by "yes" typed in this chat, once the checks pass.
- **Spec:** `out/integration/option2_tier1_holes_30nov/OWN1_PROPOSAL.md`.
- **Not part of this build:** T0, the event-driven refresh. It is a separate switch, for later.
- **Gates:** per batch, the targeted tests, G0 and the v1_18 3-hour identity. **G1 is deferred to the next group of batches; G3 to before a push** (owner).

**Status:** committed 2 Dec on the owner's "yes" typed in this chat (core `ba66764`). Not pushed.

## What was built
| Piece | Where | What |
|---|---|---|
| **The query** | core `execution.py`: `DeterministicVenueAdapter.withheld(book, side)` | {price: quantity} the NEXT walk on `book` would withhold on `side`. The adapter's own rule (`own_take_release`: `reflected` or `provably_gone`) runs on a **copy** of the takes and markers. It is **pure**: no state, counter or timing of the adapter changes. `_refresh_provably_gone` takes an optional copy. A `_take_version` counter (bumped on a take, a refresh and a release) lets a reader cache the result. |
| **The net views** | core `orderbook.NetBook` (Decimal), core `simulation/order_book.NetView` (float) | Read-only wrappers. Each level reads max(0, shown − withheld), and a level that nets to zero is gone, so **a fully taken touch moves the touch**. `NetView` matches Decimal takes to float levels in whole ticks. Everything else delegates to the public book. |
| **The frame** | core `simulation/queue_adapter.withheld_in_frame` | The takes are kept in the raw frame (A1). A shifted view (Level 3), or the core book under A5's one market state, adds the venue's current shift. |
| **The OMS** | core `oms.py`: `net_book` (None by default) and `_decision_book` | Read at three places: the hedge dispatch's touch and size-aware cap (`reach`), the dust sendability probe, and the residual unwind's book (its touch, reference price and limit). None = the public book, as today. |
| **The replay** | outer `session_replay.py` | With the switch on, the strategy's `view_books` returns `NetView`s, and the OMS gets `net_book` = a `NetBook` per venue. Both read the adapter's takes on the book it walks (its raw copy under A5), cached on the adapter's version and the book's state. A config note in the manifest says it is on. |
| **The switch and refusals** | outer `backtester.py` (`ArbBacktestConfig.own_take_decisions`), `profiles.py` (switch table, `LEGACY_COMPAT`), `session_replay.py` | Off and absent in every profile. **Refused:** with `own_impact: refill`, or with any adapter's `consume_liquidity` off; on the old `backtester.py` engine; and in `live_paper_setup` (paper is not wired in this build, so it would silently read public depth). |

**An implementation choice, stated plainly.** The proposal put an `own_takes` provider *inside* both book classes. On the session path, though, the view books are also read by the maker fill engine and the queue model, and the core books by PostOnly, the gate and valuation. A provider inside the books would have changed those too, against the proposal's own rule that execution must not change. So this build uses separate read-only wrappers handed only to the readers named in the proposal:
- the strategy (sizing, C3, the edge's VWAP walk and the touch), through `view_books`;
- the OMS's hedge cap and the residual unwind, through `net_book`.

The execution walk, the maker fill engine, PostOnly, the gate and valuation read the public books, exactly as before. The strategy's code is unchanged. The OMS gains one hook, read at three places.

## Tests, written first (`tests/test_impact_model.py`: `OwnTakeDecisions` 9, `OwnTakeDecisionsReplay` 2)
- **Before the build:** the OWN-1 tests failed (`own1/own1_tests_before_build.log`).
- **After the build:** 11/11 pass.
- **Revert check:** with the old code put back, 11/11 fail (`own1/own1_revert_check.log`).

| §5 item | Test |
|---|---|
| 1, 7 | At every step of both draft sequences (`provably_gone` 0 → 50, `reflected` 20 → 50), `withheld` equals what a walk-equivalent read leaves at that moment. **1,000 reads** leave the takes, markers and counters unchanged. Reading `withheld` between the two events leaves the "no read" outcome at 20: **OWN-1 changes no execution timing.** |
| 2 | One take of 30 at 100.00, and every reader agrees: sizing 0.5 × 120 (net); C3 fits 120 and not 130 (the public depth of 150 would fit 130); the edge's VWAP for 50 equals the execution walk's; the cap's deepest level (`reach`) equals the walk's worst price. |
| 3 | After a second sell takes the rest of 100.00, the core and view touches are 99.99, the public book still shows 100.00, and the execution walk's next fill is 99.99. |
| 4 | A sell print through 100.00 releases the take, and every reader sees the full 50 on the same event. |
| 5 | A take at raw 100.00 under a +1 tick shift is withheld at 100.01. |
| 6 | Float levels made by arithmetic match Decimal takes on the 0.01 and 0.001 grids. |
| 8 | With no takes, every net reader equals the public book. Replay: switch off is identical to absent (fills, orders, signals, positions, cash, ledger counts); switch on runs with net views and a net OMS book, and says so. |
| 10 | Refused on the old engine, and in the replay with `own_impact` refill. |
| unwind | The net touch after a hedge took the whole bid is 99.99 (public 100.00). In H04 case A the residual unwind reads its BYBIT book through `net_book`. |

- **The two read-timing drafts** (`option2_tier1_holes_30nov/test_drafts/test_draft_own1.py`): **2 passed** after the build (`own1/own1_drafts.log`).
- **§5 item 9 ("a real venue gets no provider"):** the paper setup refuses the switch, and a real venue never gets `net_book`. Wiring paper on a simulated venue is not built.
- **Related test files:** 24 files, 1,007 passed plus the 4 known xfails (`own1/own1_related_tests.log`).

## Gates (frozen copy, `own1/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal** to `identity_baselines_28nov`.
- **G0:** **PASS 31/31**.
- **G1** is deferred to the next group of batches; **G3** to before a push (owner).

## Not done, and open
- **T0** (an event-driven refresh): not built, a separate switch. Without it, `provably_gone` misses an emptying that no walk or read saw. The pure query does not fix that; it only removes the decision-against-execution mismatch.
- **Paper on a simulated venue:** not wired, and the paper setup refuses the switch.
- **No run with the switch on.** The §6 measurement (how often a decision read a non-zero withheld depth, and the edge-against-fill VWAP mismatch it removes) waits for the owner.
- **Hot-path cost:** not measured. The net views are rebuilt per read, and the withheld query is cached on the adapter's version and the book's state.
- **PostOnly at arrival:** unchanged (the owner's §7 item 4).

## Files changed
- **Core:** `execution.py`, `orderbook.py`, `simulation/order_book.py`, `simulation/queue_adapter.py`, `oms.py`.
- **Outer:** `new_backtest/session_replay.py`, `new_backtest/backtester.py`, `new_backtest/profiles.py`, `tests/test_impact_model.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/own1_20261202_153110/`.
