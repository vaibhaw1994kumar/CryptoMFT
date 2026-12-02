# A2 (OWN-1): one own-take rule for sizing, C3, the edge, the hedge cap and the execution walk. Proposal only (2 Dec)

**Owner's order (2 Dec, item 5):** "A2 (OWN-1): propose how sizing, C3, the edge and the hedge cap apply the same own-take rule as the execution walk. Report first."

**Status:**
- This is a proposal only. No file under `src/`, `tests/`, `profiles/` or `config/` changed, and nothing was run besides two draft tests on fake books.
- The build session is the core's only writer and would build this after your yes.
- It is read against the committed code: A2 option 2 (core `2c86ebd`) and A5 (core `93577f2`).

## 1. Today: four decisions read public depth, and only the execution walk withholds our takes

| Reader | Code | Book | Own takes withheld? |
|---|---|---|---|
| **Sizing** | `ArbStrategy._tradeable_depth`: `depth_within(touch ∓ 2 bps) × 0.5` (`arb_strategy.py:781-788`) | strategy view (float, shifted under Level 3) | **No.** `depth_within` never reads the overlay (`order_book.py:525-538`). |
| **C3** | `_hedge_depth_at_cap`: the touch and `depth_within(touch ∓ cap bps)` (`:790-803`) | strategy view | **No.** |
| **Edge and quote price** | `_hedge_vwap_view` → `walk` (`:694-702`) | strategy view | **No** on the session path. `walk` subtracts the overlay, but only the old engine's `TakerExecutor` ever fills it. |
| **Hedge cap** | `OMS._size_aware_cap`: the core book's touch and `reach(side, qty)` (`oms.py:5028-5055`) | OMS core book (Decimal; raw + shift with `one_market_state`) | **No.** The core book has no notion of our takes. |
| **Execution walk** | `DeterministicVenueAdapter._walk` / `_consume` / `_refresh` (`execution.py:654-800`), reached through `QueueAwareVenueAdapter._taker_fill` | the core book, or its raw copy (A5) | **Yes:** `own_take_release` `reflected` (v1_18) or `provably_gone` (A2). Under `own_impact: refill` the `OwnTakeLedger` is used instead. |

This repeats `PART1_TIER1_REPORT.md` §4 and `A2_PREBUILD_REPORT.md` §1, checked again on the committed tree.

## 2. Found first: the execution rule depends on WHEN it is read, not only on the events

**What happens:**
- The adapter updates its withheld takes only when something reads them: a taker walk, or `available()` (`execution.py:731, 744`).
- On the session path, nothing reads them on a book event. The queue adapter is `driver_fed`, so its `on_book_update` returns at once (`queue_adapter.py:577-579`).
- So what a take becomes depends on whether a walk happened between two book events.

**Shown by draft tests** (`test_drafts/test_draft_own1.py`, 2 tests, both pass on today's code). Fake books: bids 100.00 × 50 and 99.99 × 100; we sold 30 at 100.00.

| Rule | Events at 100.00 | Read between the two events | No read between them |
|---|---|---|---|
| `provably_gone` (A2) | 0, while 99.99 is shown (it emptied), then 50 | **50:** the take is released, as the A2 rule says | **20:** the emptying is never seen, so the take is kept |
| `reflected` (v1_18) | 20, then 50 | **50:** the drop is read as reflecting our 30 | **20:** it sees 50 → 50, so the take is kept |

**Why this matters for OWN-1:**
- **A read changes the state.** If the decision books read through `available()`, the extra reads would change the execution's fills. So the decision read must not call it (see the query below).
- **Under the A2 rule it is a defect on its own:** the rule says a take is released "when the level emptied", but an emptying that no walk saw is missed. That rule is OFF in every profile, so v1_18 is unaffected.
- **Under `reflected`, v1_18's fills can depend on walk timing.** This is shown only on fake books; how often it happens on a replay is not measured.

**OWN-1 does not need this fixed, so it is a separate item ("T0"):**
- **How OWN-1 avoids it.** The decision read runs the adapter's existing refresh on a **copy** of the takes and the book markers, against the current book, and nets against that. It leaves the adapter's own state untouched.
- **So a decision sees exactly what a taker walk would see if it ran at that moment,** and the execution's fills and timing do not change. OWN-1 on against off then differs only in decisions: one change.
- **T0, the timing fix, is its own switch.** The feeder would refresh the adapter on every book event (`SimulatedVenueFeeder.on_book`, on the raw copy under A5), for both `reflected` and `provably_gone`.
  - It changes fills whenever it is on, so it is measured on its own.
  - Off in every profile, so v1_18 stays bit-identical.
  - It is your call whether and when to build it.

## 3. The proposal: one rule, held by the venue adapter, read by every decision

**One owner of the rule.**
- The withheld takes stay where they are: in the adapter (`execution.py`), under the existing `own_take_release` switch (`reflected` or `provably_gone`).
- Nothing about the rule is copied into the strategy or the OMS.

**One read-only query.**
- A new adapter method, `withheld(book, side) -> {price: qty}`. It runs the existing refresh rule on a **copy** of the takes and markers against `book`, and returns the result. It never changes the adapter's state.
- So at any decision it gives what the next walk would see, if the walk ran now.
- Prices are in the **raw frame**, where A1 keeps the takes.
- **The cost is one small dict copy per read,** not measured.

**One "net" read, used by all four readers.**
- Both book classes get an optional `own_takes` provider. When it is set, and only then:
  - `depth_within`, `walk`, `levels` and `best_bid`/`best_ask` (float view), and `walk`, `reach` and the touch (Decimal core), read **max(0, shown − withheld)** per level;
  - a level that nets to zero is skipped, so **the touch moves to the next level** when our takes consumed all of it. The execution walk already skips it.
- No new source file: the provider is a callable the replay wires from the adapter onto `SessionReplay.views` and `session.books`.
- **On the view book**, the provider replaces the `own_overlay` dictionaries on this path. That is the third own-take rule (a public update of a level ends the take, `order_book.py:368-369`). The old engine keeps it, untouched.

**What each reader becomes (switch on):**

| Reader | Under OWN-1 |
|---|---|
| Sizing | 0.5 × net depth within (net touch ∓ 2 bps). Under `hedge_cap` the bound is net touch ∓ 15 bps. This is the order's "net of own unrefilled takes", option P2(a) in `PART2_PLAN.md`. |
| C3 | The net touch and net depth inside the same bound. |
| Edge and quote price | `_hedge_vwap_view` walks the net book. For the same size and limit, this is the VWAP the execution walk would give. |
| Hedge cap | `reach` on the net core book, from the net touch. `touch_covers` and the 1-level fallback read the net book. The ledger's `HEDGE_CAP_SIZE_AWARE` adds `withheld_qty` within the reach. |

**Frames and types:**
- **Level 3.** The takes are raw. The view and the core book carry the shift dp, so the provider adds the book's current dp before matching. Without Level 3, dp is 0.
- **Float against Decimal.** The view book keys levels by float, and the takes are Decimal. A take matches a float level when the two are equal on the tick grid, compared in whole ticks. This must be tested on a 0.01 and a 0.001 tick.

**Paper and live: one decision path, a different provider.**
- **A real venue** has no provider. The public feed already shows our takes once the venue publishes them, so every decision reads the feed as today.
- **Paper on a simulated venue** gets the same provider as the replay.
- This fits the platform target: the rule runs only behind the simulated adapter, and the core decision code is the same everywhere.
- **Not covered:** the window, live, between our fill and the feed showing it. That is a separate item.

**`own_impact: refill`** (the `OwnTakeLedger`; off in every profile) is a second source of withheld takes. For the first build, **refuse OWN-1 with `refill` at startup.** It can read the ledger's `missing_by_price(now)` later.

## 4. The switch

- **Name:** `own_take_decisions: false | true`. The name is ASSUMED. It is OFF and absent in every profile, so v1_18 is unchanged.
- **Off:**
  - no provider is set;
  - the books are as today;
  - v1_18 bit-identical.
- **On:** the provider is set on the views and the core books. The execution walk, and when it refreshes, are unchanged.
- **Refusals at startup:**
  - with `own_impact: refill` (first build);
  - on the old `backtester.py` engine;
  - with `consume_liquidity` off (there would be nothing to read).
- **Where the change lands:**
  - core: `execution.py` (the copy-based query), `simulation/order_book.py` and `orderbook.py` (the provider);
  - outer: `new_backtest/session_replay.py` (the wiring), `profiles.py` (the switch entry);
  - `docs/execution_realism.md`;
  - tests.
- **The strategy and the OMS do not change.** Their code reads the books as before.

## 5. Tests to write first (fake books)

1. **The query is what a walk would see:** at each step of the two `test_draft_own1.py` sequences, `withheld` equals what a walk run at that moment would leave, and the two drafts still pass. OWN-1 does not change the execution's timing.
2. **One rule, five readers.** With one take on the book, these all agree:
   - sizing's depth;
   - C3's verdict;
   - the edge VWAP, which equals the execution walk's VWAP for the same size and limit;
   - the cap's deepest level, which equals the execution walk's worst price;
   - what the execution walk fills.
3. **Touch fully taken:** every reader moves to the next level, and so does the execution walk.
4. **Release:** after a release (a trade through the price, or a level that emptied), every reader sees the full level again on the same event.
5. **Level 3:** a take at raw 100.00 with a shift of +1 tick is withheld at 100.01 in the view and in the core book.
6. **Float against Decimal:** matching on the 0.01 and the 0.001 grid.
7. **The query is pure:** 1,000 reads between events leave the adapter's takes, markers and fills unchanged.
8. **Switch off:** no provider, and the replay is identical. **Switch on with no takes:** decisions identical to switch off.
9. **A real venue gets no provider.**
10. **The refusals in §4.**

## 6. Gates and the run

- **Gates, as your 2 Dec order item 1 names them:** G1, G3, the v1_18 identity and G0.
- **Measure** (MECHANICS ONLY), on the 29 Oct study already approved for `hedge_cap`, with OWN-1 on against off:
  - how often a decision read a non-zero withheld depth;
  - the size, C3, edge and cap differences that caused;
  - the decision-against-execution mismatch it removes: the edge VWAP against the fill VWAP.
- **No run until you say yes.**

## 7. Decisions for you

1. **Approve OWN-1 as above:**
   - the rule stays in the adapter;
   - a pure query;
   - a `own_takes` provider on both book classes;
   - switch `own_take_decisions`, OFF.
2. **T0, the event-driven refresh:** a separate switch, measured on its own, after OWN-1 or not at all. Recommended: build it, because A2's `provably_gone` misses emptyings without it.
3. **A fully taken touch moves the touch for every decision.** Recommended yes: the execution walk already does this.
4. **PostOnly at arrival** (maker side) keeps reading the public touch. The hedges and unwinds that take liquidity are on Binance, and the makers are on Bybit, so they rarely meet. Recommended: no change now, listed as open.
5. **`refill` refused with OWN-1** in the first build.
6. **Order of work.** Your order puts R1/R2 next (item 7). OWN-1 would follow R1/R2, before or together with `hedge_cap`. With OWN-1 built, `hedge_cap` can take P2(a) instead of P2(b).

## A fifth reader: the residual unwind
- **The residual unwind does not use the hedge cap.**
  - It prices from the core book's touch through `_unwind_price` (`oms.py:1660-1673`).
  - It retries only when that book changes (`:1650-1655`).
- **Under OWN-1 it reads the net touch automatically,** because the provider sits on the core book. It is in no test of §5. Add one: after a hedge took the whole touch, an unwind on the same venue prices from the next level.

## Not checked
- **How many replay decisions today fall between a take and its release.** That needs the run in §6.
- **The hot-path cost** of netting per read. It is a small dict per side, not measured.

## Owner decision, 2 Dec

**The owner's words:** "Approve, build later". They were answering the question "Approve the OWN-1 proposal as written?"
- **Approved as written,** with the §7 recommendations. That includes T0 as its own switch.
- **Not built yet.** The build session builds it after Step 4 of the revised 2 Dec instructions. When it starts is still for the owner to say.
