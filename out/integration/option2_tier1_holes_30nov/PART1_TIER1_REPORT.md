# Part 1: Tier 1 consistency (B01, B02, B06, OWN)

Written 30 Nov 2026 for the owner's order "Option 2 sizing, Tier 1 consistency, book-hole policy".

**This is a report with draft tests. Nothing in `src/`, `tests/` or `profiles/` was changed.** Paths are relative to `crypto_MFT_arb_platform/src/crypto_stat_arb/` unless they say otherwise.

**Evidence:**
- `scripts/part1_walk_compare.py`: an in-memory comparison. Its output is in `scripts/part1_walk_compare.out`.
- `scripts/float_bound_sweep.py`: a sweep of the float band bound over many touch prices. Output in `scripts/float_bound_sweep.out`.
- Draft tests in `test_drafts/` (16 pass, 1 expected failure, run from the drafts folder).

All books in the evidence are SYNTHETIC. No profit figure is involved.

## 0. The two implementations

| | Strategy (entry, quote validity, repricing) | OMS (hedge cap) |
|---|---|---|
| Book object | Float view book `simulation/order_book.OrderBook`. On the session path this is `SessionReplay.views` (`new_backtest/session_replay.py:235`, passed in at `:323`). Without views, a fresh `float_mirror` of the core book is built per decision (`strategies/arb_strategy.py:1613-1621`). | Core Decimal book `orderbook.OrderBook`: the session's `self._books`. The OMS calls it the bot's "view" (`oms.py:5029`, and `test_session_replay.py::SizeAwareCapInTheReplay` asserts it). |
| Walk for price | `_hedge_vwap_view` → `OrderBook.walk(side, qty)`, unbounded (`arb_strategy.py:694-702`; `order_book.py:552-599`). Returns filled, VWAP, levels, exhausted and the worst price. | `_size_aware_cap` → `OrderBook.reach(side, qty)`: deepest level, covered quantity, number of levels (`oms.py:5028-5055`; `orderbook.py:373-384`). `walk(side, qty, limit)` is used only under `cap_basis: size_vwap` (`oms.py:5086-5089`), which v1_18 does not use. |
| Depth for size | `_tradeable_depth` = `depth_within(touch ∓ touch·2 bps)` × 0.5 (`arb_strategy.py:781-788`) | none: the OMS caps the price, never the size |
| Depth check (C3) | `_hedge_depth_at_cap` = `depth_within(touch·(1 ∓ cap_bps/1e4))` (`arb_strategy.py:790-803`). OFF in v1_18. | none |
| Bound | float multiplication (C3) or subtraction (sizing) | Decimal `touch_slack_price` (`hedge_lifecycle.py:80-83`), placed on the price grid without loosening it (`ems/layer.py:126-146`) |

v1_18's effective values were read through `apply_profile` on 30 Nov: `max_walk_bps` 2.0, `depth_utilisation` 0.5, `max_clip_notional` 25,000, `min_clip_notional` 50, `entry_hedge_price` vwap, `stale_quote_rule` off, `entry_hedge_depth_check` off. Hedge cap: `size_aware`, floor 5 bps, `max_slip_bps` 15, `vol_k` 0.

## 1. B01: same book state, several levels, both sides

**Result: on identical levels the two agree on filled quantity, VWAP and the worst marginal price, on both sides.**
- The view walk's `worst_price` equals `reach`'s deepest level.
- The VWAPs differ by at most 1.4e-14, the float error.
- The hedge IOC at the OMS cap fills exactly what the strategy priced.
- Evidence: D1 in `part1_walk_compare.out`. Drafts `B01SameBookSameAnswer::test_filled_vwap_and_worst_price_agree_on_both_sides_across_levels` and `::test_the_hedge_ioc_at_the_oms_cap_fills_what_the_strategy_priced`.

**Differences found, with their causes:**

1. **Float bound against Decimal cap at a bound that lands on the grid (a real difference; conservative in direction).**
   - C3 computes its bound as `touch * (1.0 - cap_bps / 1e4)` (`arb_strategy.py:797`). At touch 100.00 and 15 bps that is `99.85000000000001`, so `depth_within` (`order_book.py:525-538`: `p < limit → break`) drops the 99.85 level.
   - The OMS cap is exactly 99.85, and the hedge IOC takes that level.
   - So C3 says "short" (refuse) while the hedge would fill in full. Evidence: D2, and the draft `test_c3_and_the_oms_cap_agree_at_a_bound_that_lands_on_the_grid` (expected failure, pinning the difference).
   - How often: over touches 80.00–130.00 on the 0.01 grid, the 15 bps bound lands on the grid at only 3 touches (80, 100, 120), and the float form drops the bid level at all 3. At 5 bps, 2 of 3 on each side. The subtraction form that sizing uses (2 bps, and 15 bps as Option 2 would use it) dropped nothing in this sweep (`float_bound_sweep.out`).
   - So it is rare on SOL's 0.01 tick. It will be commoner on a finer tick.
   - It matters for Part 2: there, `hedge_cap` makes C3 mandatory.
2. **Which book is read (NOT CHECKED, possibly larger).**
   - B01 says "same book state". At runtime the two read **different objects fed separately**: `SessionReplay.views` (float, message-atomic, cross repaired at message end, `book_tape_repair: false` in v1_18, fed by the inline `_book`, see audit B-1) and `session.books` (core, Decimal, a crossed book becomes `CHECKSUM_FAILED` and is not repaired).
   - Agreement of the algorithms (shown above) does not show agreement of the books at each decision. No level-by-level comparison was run.
   - Proposed later check (a run, so it needs the owner's yes): at every maker-taker decision, compare the hedge side's levels within 15 bps between the view and the core book, and count the decisions where they differ.
3. **Minor, no effect found:**
   - The view walk stops at a remaining size below 1e-12; Decimal is exact.
   - The view book trims beyond `2 × max_levels` = 400 levels (`order_book.py:389-390, 462-477`); the core book does not trim. That is far outside 15 bps for SOL.
   - The view walk skips a non-positive level (after the overlay) before it checks the limit (`order_book.py:575-584`). It gives the same result.

## 2. B02: size above the visible depth

**No path gives a full-fill price for a size the book cannot fill, and nothing books a completion.** Where each stands:

| Where | Behaviour | Evidence |
|---|---|---|
| Entry | Size is at most 0.5 × `depth_within(2 bps)`, so it is never above visible depth (`arb_strategy.py:1187-1197, 1353-1363`). The VWAP walk returns None when the book is short, and the entry is refused with `no_depth` (`:1124-1127, 1162-1166`). This can happen today only where the walk sees less than `depth_within`, i.e. the OWN case below. | draft `OwnUnrefilledTakes::test_an_entry_sized_on_depth_within_is_refused_by_its_own_walk` |
| Quote validity | With `stale_quote_rule` off (v1_18), a resting quote whose remaining size cannot be priced is **kept, unpriced**: `(True, None, "hedge_depth_unknown")` (`arb_strategy.py:636-638`). With `entry_checks` it is withdrawn. No full-fill edge is computed in either case. **This is the one place close to assuming completion:** v1_18 keeps a quote whose hedge is known to be short, so a fill on it produces a known partial hedge (B06). The existing fix, `entry_checks`, is off in v1_18. | existing `test_phase3.py::C4StaleQuoteRule::test_the_unmeasurable_cases_keep_the_quote_off_and_withdraw_it_on`; draft `B02...::test_quote_validity_never_returns_a_full_fill_edge_for_a_size_above_depth` |
| Repricing (S0) | `requote_target` returns `(None, "no_hedge_price")` (`arb_strategy.py:585-589`) | read only |
| Hedge cap, 2+ levels | `reach` returns `covered < qty`. The cap is the deepest level minus the slack, bounded at 15 bps. **There is no insufficient-depth flag or counter**; only `covered_qty` in the `HEDGE_CAP_SIZE_AWARE` event (`oms.py:5034-5055`). The IOC takes what is there and the OMS tracks the rest (B06). | D3; draft `test_the_oms_cap_on_a_short_multi_level_book_is_not_flagged_and_the_one_level_book_is` |
| Hedge cap, 1 level (best bid/ask only) | Falls back to `touch_slack`, counted as `hedge_cap_depth_fallback`, and the ledger says so | existing `test_session_replay.py::SizeAwareCapInTheReplay::test_best_bid_ask_only_falls_back_to_touch_slack_and_says_so` |
| C3 on a book that ends inside the cap | `"unknown"`. `refuse_short` admits it (counted); `refuse_short_and_unknown` refuses it | existing `test_phase3.py::C3EntryHedgeDepth::test_the_modes_refuse_count_or_admit` |

**The asymmetry to report:** a short book with 2 or more levels gets no flag; a short 1-level book gets a flag. Proposed fix (owner's yes, behind a switch or as an observation-only counter): count `hedge_cap_depth_short` whenever `covered < qty`, whatever the number of levels.

## 3. B06: an IOC that fills only part

**Today's behaviour (all observed in memory):**
- The partial is booked once.
- The remainder is the chain's open exposure (`exposure_qty − hedged_qty`) on the **same** residual clock, which opened at the maker fill. The partial does not reset it.
- A retry is sent for the remainder only. If the retry is held (the hedge book is not valid), the remainder escalates at 5 s from the maker fill and only the remainder is unwound.
- A submission alone books nothing: chain `SUBMITTED`, `hedged_qty` 0, no position.

**Existing tests:**
- `test_fill_triggered.py::...::test_a_partly_filled_hedge_retries_only_the_remainder`: asserts the retry quantity only.
- `test_core_hedge_scenarios.py::FailureCasesFromTheReportsNotInH01ToH40OrS1ToS19::test_u1_a_partly_filled_unwind_is_completed_not_dropped`: covers the unwind, not the hedge.
- `test_oms_amend.py::...::test_a_fill_during_amend_pending_is_booked_once_and_the_residual_hedged_once`: covers the maker side.
- `test_fill_triggered.py::...::test_lost_acknowledgement_is_resolved_by_a_query_and_the_hedge_is_never_resent`: no answer is not taken as failed or filled.

**Missing, now drafted** (`test_drafts/test_draft_b06_h04.py`):
- `test_the_partial_is_booked_once_and_the_remainder_keeps_the_makers_clock`: one ledger FILL for the hedge, and position −1.2. The remainder is 0.8. The clock is unchanged by the partial, and escalation comes 5 s after the maker fill. Only 0.8 is unwound, on BYBIT, because BINANCE is not valid.
- `test_a_submission_alone_books_nothing`.

The F02 ladder never exercised this path: `hedge_ioc_partial: 0` in `ladder/i_10k/session_ems_path_coverage.json`.

## 4. OWN: our own unrefilled takes

**The order's premise holds for the view book's own methods:**
- `walk` subtracts the shadow overlay (`order_book.py:566-578`).
- `depth_within` does not (`:525-538`).
- So sizing and C3 (`depth_within`) can admit a size that the edge walk (`walk`) then cannot price. Evidence: D4, and drafts `test_walk_subtracts_our_takes_and_depth_within_does_not`, `test_sizing_and_c3_read_depth_within_and_the_edge_reads_the_walk` and `test_an_entry_sized_on_depth_within_is_refused_by_its_own_walk`.

**But on the working path (`batch_backtest session`) that mechanism is dormant:**
- The only writer of the view overlay is `consume_overlay`, called only by `simulation/fill_engine.TakerExecutor` (`fill_engine.py:127`). That class is used only by the old engine (`new_backtest/backtester.py:693`).
- `session_replay.py:235` builds the views with `own_overlay=True`, but nothing fills them.
- `session_replay.py:241` sets `own_overlay` on the `MakerExecutor`, which writes a different structure (`print_overlay`, maker queue).
- Draft `test_the_session_path_never_fills_the_view_overlay` pins this.

**Where each use reads, on the session path (v1_18, `own_impact: overlay`):**

| Use | Reads | Own takes subtracted? |
|---|---|---|
| Sizing (`_tradeable_depth`) | view `depth_within` | no |
| C3 (`_hedge_depth_at_cap`) | view `depth_within` | no |
| Edge / quote price / quote validity / S0 (`_hedge_vwap_view`) | view `walk` | no (overlay empty) |
| Hedge cap (`reach`) | core book | no (a core book has no own-take notion) |
| **Execution**: the simulated venue's IOC walk | core book, or a venue-truth copy | **yes**: `execution.py:685-716` (`_consumed`, withheld until the published level shrinks or a snapshot or resync arrives, `:645-673`). Under `own_impact: refill`: `OwnTakeLedger` (`queue_adapter.py:279-281, 316-356`). |

**So on the working path, the difference is between decision and execution,** not between `walk` and `depth_within`. Every decision (size, C3, edge, cap) reads the public depth. Only the simulated fill sees that our earlier hedge took liquidity.
- After our own hedge, the next decision can size, price and cap on depth we have already taken. The fill then comes out worse, or short (a partial, B06).
- In live trading the venue's public feed shows our take after a delay, so the decision books there do subtract it, late.
- When a take counts as refilled is the 30 Nov order's **A2**, and the snapshot release is audit B-2. Both are cited here, not redone.

**Proposed fixes (none built; each needs the owner's yes and a switch OFF in v1_18):**
1. **OWN-1.** On the session path, give the decision books the same own-take view as the execution:
   - either let the adapter feed its withheld takes (or the refill ledger) into the view overlay;
   - or give `_tradeable_depth`, `_hedge_depth_at_cap` and `reach` an optional "net of own takes" input.
   - The rule for when a take counts as gone must be A2's, kept in one place.
2. **OWN-2.** Make `depth_within` and `walk` agree by construction: add `net_of_own` to `depth_within`, so sizing, C3 and the edge read one quantity. This matters for the old engine today and for the session path once OWN-1 exists.
3. **B01-1.** Compare the band bounds on the price grid, the way the OMS does, or with a sub-tick tolerance. This is a prerequisite of Part 2's `hedge_cap`.
4. **B02-1.** Add the counter `hedge_cap_depth_short` (observation only).
5. **B01-2.** The view-against-core book comparison per decision, as a measured check. This is a run, so it waits for the owner and the build session.

## 5. Coverage map

| Item | Existing tests (file::name, what it asserts) | Missing, drafted here |
|---|---|---|
| B01 | `test_phase3.py::C3EntryHedgeDepth::test_short_unknown_and_fit_are_told_apart` (C3 verdicts on one book); `test_session_replay.py::SizeAwareCapRule::test_a_size_spanning_levels_moves_the_cap_to_the_deepest_level_and_the_absolute_limit_binds` (cap formula); `::SizeAwareCapInTheReplay::test_a_size_spanning_levels_lowers_the_sell_cap_and_the_view_book_is_the_one_read` (the OMS reads the session core book). **None compares the strategy walk with the OMS walk or reach.** | `test_draft_part1_tier1.py::B01SameBookSameAnswer` (3 tests, 1 expected failure) |
| B02 | `test_phase3.py::C4StaleQuoteRule::test_the_unmeasurable_cases_keep_the_quote_off_and_withdraw_it_on`; `test_session_replay.py::SizeAwareCapInTheReplay::test_best_bid_ask_only_falls_back_to_touch_slack_and_says_so`; `test_phase3.py::C3EntryHedgeDepth::test_the_modes_refuse_count_or_admit`. **Missing: the multi-level short cap, and the entry refusal when the walk is short.** | `B02SizeAboveVisibleDepth` (3 tests), `OwnUnrefilledTakes::test_an_entry_sized_on_depth_within_is_refused_by_its_own_walk` |
| B06 | listed in section 3 | `test_draft_b06_h04.py::B06PartialIocBookedOnceRemainderOnTheClock` (2 tests) |
| OWN | `test_impact_model.py::OwnConsumptionTakerWalk::test_two_orders_in_a_row_cannot_take_the_same_liquidity` (execution side); `::test_float_orderbook_refill_survives_a_public_update_and_the_overlay_does_not` (the view mechanism). **None covers decision against execution, or the dormant overlay.** | `OwnUnrefilledTakes` (4 tests) |

The existing tests cited were run read-only on 30 Nov against the working tree, which includes the build session's uncommitted edits: **161 passed, 0 failed**.
