# A2 option 2: report before building (1 Dec)

This is the owner's decision of 1 Dec: option 2, behind a new switch that is OFF in v1_18. The order asks for this report first. No code has changed.

## 1. Which book views apply the own-take rule today (session runtime, v1_18)
I checked this against the code. It agrees with the Option 2 session's Part 1 report (`out/integration/option2_tier1_holes_30nov/PART1_TIER1_REPORT.md`, section 4, finding OWN).

| View | Used for | Own takes withheld today? |
|---|---|---|
| **Strategy view:** the replay's float view books (`SessionReplay.views`; `ArbSessionStrategy.view_books`) | sizing (`_tradeable_depth` → `depth_within`), C3 (`_hedge_depth_at_cap`), the edge, quote price, quote validity and S0 (`_hedge_vwap_view` → `walk`) | **No.** The views are built with `own_overlay=True`, but on this path nothing writes the overlay. Only the old engine's `TakerExecutor` calls `consume_overlay`. Separately, `depth_within` never subtracts the overlay. |
| **Queue adapter's taker walk:** the simulated venue's IOC fill (`DeterministicVenueAdapter._walk` / `_consume` / `_refresh`, via `QueueAwareVenueAdapter`) | the hedge's actual fill | **Yes.** This is today's rule, the table in `PARTA_RESULTS.md` A2. Under `own_impact: refill` the `OwnTakeLedger` is used instead (off in every profile). |
| **OMS core book:** used for the hedge touch and cap (`oms.py` `_hedge_try_dispatch`, `_hedge_cap_value`, `reach`) | the hedge limit | **No.** A core book has no notion of our own takes. |

**So only execution sees our takes; every decision reads public depth.** "Both views must use the same rule" therefore means two separate changes:
- **(a) The execution walk:** option 2 replaces today's `_refresh` rule behind the new switch. This is what A2 decided.
- **(b) The decision path:** the strategy view and the OMS cap read the same withheld takes. This is the Option 2 session's OWN-1.
  - It changes decisions, not only fills: sizing, C3, the edge and the hedge cap.
  - It needs its own switch, OFF.
  - **Proposed:** build (a) now. Build (b) only after the owner says yes to it as a separate item, with the rule kept in one place, the adapter, and read by the decision books.

## 2. Recorded depth per stream
**29 Oct** (`data/live_sessions/solusdt/2026-10-29/SOLUSDT/e9b81728...`). Read-only scan of the whole recording (`a2_depth_29oct.json`):

| Venue | Book stream | Snapshots (levels per side) | Deltas |
|---|---|---|---|
| Bybit | `orderbook.50.SOLUSDT` | 3, every one with 50 bids and 50 asks | 1,711,851 |
| Binance | REST snapshot plus `depthUpdate` diffs | 4, every one with 1,000 bids and 1,000 asks | 479,739 |

- **This confirms the earlier fit rules:** Bybit 50 levels, Binance 1,000.
- **Binance has no fixed window after its snapshot.** The diffs update any level. A level beyond the 1,000 of the snapshot shows up only when it changes.
- **Bybit has a 50-level window.** A level can leave it when the price moves. Whether Bybit sends size 0 for a level pushed out of the 50 is **UNVERIFIED** here. The owner's rule handles both cases: a zero counts as "emptied" only while a deeper level on the same side is still shown.

**30 Oct:** the recording is only on the Tokyo VM (`~/data/live_sessions/solusdt/2026-10-30/93e115d7...`). It was not read: reading it means an SSH session on the VM, which needs the owner's yes. A scan like the one above would answer it.

## 3. Where trades must be wired in ("a trade THROUGH the price")
- **Today:** the withheld-take logic (`_refresh`) reads only book updates.
- **Where trades already go:** prints reach the simulated venue through `SimulatedVenueFeeder.on_trade` → `QueueAwareVenueAdapter.feed_trade`, which feeds the maker executor.
- **Proposed wiring:** in `feed_trade`, before the maker executor, the adapter records each print per side.
  - A sell print at price p releases our withheld takes on the bid side at prices **above** p.
  - A buy print at p releases our withheld ask takes **below** p.
  - A print **at** our price releases nothing.
- **Under Level 3** the print arrives shifted, so it is compared in the raw frame (minus dp), the same frame A1 put the takes in.
- **Trades reach the adapter** on the replay and on paper; on paper this only matters for a simulated venue.

## 4. The rule, as it will be tested (fake books; switch on)
**Per venue, side and price:** our view = max(0, recorded size − outstanding take). Size above the recorded level counts as new and adds on top.

**Releases:**
- a trade through the price;
- the level shows zero while a deeper level on the same side is still shown.

**Not releases:**
- a size drop;
- a trade at the price;
- a level leaving the captured window (zero with no deeper level shown);
- a snapshot;
- a resync after a gap.

**Tests to be written first:**
- every row of the A2 table under the new rule;
- a trade at the price (no release);
- a trade through the price (release);
- a level that empties with a deeper level visible (release);
- a level that leaves the window and returns (no release);
- a resync (no release).

**Observe-only figure:** per hedge walk, the size today's rule would have left, so the per-hedge range shows. In memory, and written only when the sizing study's run asks for it.

## 5. Not done
- No code yet. The working tree still holds Part A, uncommitted, and the owner has not said whether to commit it.
- **Order of work:** the owner hasn't said whether A2 comes before or after R1/R2.
- **No runs:** the headline run belongs to the option-2 sizing study, whose design is still open.
