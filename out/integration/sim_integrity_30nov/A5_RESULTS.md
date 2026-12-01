# A5: one market state for the strategy, OMS, venue and valuation (built 1 Dec, switch OFF)

**Owner.**
- "A5 ... go ahead" (coordinator chat, 1 Dec).
- Choices typed in this chat on 1 Dec:
  - **Q-T1 stays 0:** our own shift is visible from the fill's arrival, as IOC fills are today.
  - **Before the clock aligner has a sample,** the shift is timed by receive time, counted.

**Switch.** `impact.one_market_state`, a field of `ImpactConfig`, default **false**. Level 3 stays refused at startup (Part D), so no profile run reaches it, and v1_18 is unchanged.

**Status:** committed 1 Dec on the owner's "Yes, commit A5" (core `93577f2`). Not pushed.

## What changed when the switch is on
| Component | Before (and with the switch off) | With the switch on |
|---|---|---|
| Strategy pricing (view books) | shifted | shifted (unchanged) |
| Eligibility policy, opportunity `source_event_ids` | **raw** core books | core books = raw + shift |
| OMS hedge touch and cap | **raw** core book | raw + shift |
| PostOnly at arrival | **raw** core book, or the truth book | raw + shift; the truth book's touch + shift |
| Venue fill walk | raw book, cap moved into the raw frame, prices reported + shift (A1) | the same, on a **raw copy** of the core book, so our takes stay at raw prices |
| Maker queue, prints | shifted views and prints | unchanged |
| Valuation at book mids, MARK_FROM_MID, gates | **raw** core books | raw + shift |
| Recorded exchange mark price stream | raw | **raw, not shifted** (open item, below) |
| Shift timing | the event's **receive** time (R-3) | the event's **exchange** time mapped to the host clock; receive time, counted, until the aligner has a sample |
| Market-data version | — | each core book's `last_event_id` carries `|shift<dp>`, so every decision that records `source_event_ids` records the shift it read. The router's book-moved check then also refuses a plan whose shift changed between decision and dispatch. |

**How it works.**
- **Two copies per venue.** The replay keeps a raw copy of each core book (`SessionReplay.raw_books`). The shared feeder, under the switch:
  1. asks for the shift first;
  2. applies the recorded event to the raw copy;
  3. applies the same event, moved by the shift, to the session's core book (`shifted_event`).
- **When the shift changes,** the core book is re-priced from its raw copy (`reprice_core_book`). No event is applied, so no snapshot or resync is counted and no withheld take is released (B-2).
- **The venue adapter** is given the core book by the OMS and walks its raw copy instead (`QueueAwareVenueAdapter.raw_books`). An untradable core book still refuses the order.

## Tests, written first (`tests/test_impact_model.py`, `OneMarketState`, 5 tests)
- **Before the build:** 5/5 failed (`a5/a5_tests_before_build.log`).
- **After the build:** 5/5 pass.
- **Revert check:** with the old code back, 5/5 fail (`a5/a5_revert_check.log`).

**What the tests cover:**
- **The order's case:** raw best ask 100 with a shift of +1 tick.
  - The core book, which the strategy, cap and PostOnly read, shows 101.
  - A buy priced at 101 fills at 101.
  - The take is withheld at the raw 100.
  - A post-only buy at 101 is refused; at 100 it is accepted.
- **Strategy view against simulator view while the overlay changes:** after **every** book event of a Level-3 replay with a real shift on, checked that core = raw + shift and core = view at the touch. The check ran while a shift was on.
- **Replay end state:** Binance core = raw − 100 ticks, equal to the view. Bybit is unshifted, since there is no cross term. The core `last_event_id` carries the shift.
- **Exchange-time timing:**
  - An event received after our order, but executed before it at the exchange, is not shifted.
  - An event executed after it is shifted.
  - With no clock sample, receive time is used and counted.
  - With the switch off, the timing is receive time, as today.
- **Off by default:** no raw copies exist.

**Test classes kept:**
- The two A5 rule tests in `StrategyAndVenueSeeOneMarket` stay expectedFailure. They are the **switch-off** case, where the adapter is given a raw core book.
- `ReplayOverlay` (switch off: the core books not shifted) is unchanged and passes.

## Checks
- **Related test files:** 317 passed, plus the 4 known xfails. The files are `test_impact_model`, `test_queue_adapter`, `test_session_replay`, `test_paper_queue_sim`, `test_profile_config`, `test_no_duplicate_definitions` and `test_execution_realism`.
- **v1_18 3-hour switch-off identity and G0:** **26/26 equal** to `identity_baselines_28nov` (frozen copy of this tree, `a5/gates`); **G0 PASS 31/31**.
- **G1 (the full suite), run once for the group on the frozen A5 tree (1 Dec, the owner's gate plan; this also covers A2):** the failure set equals the 93 baseline, unchanged; 4,405 passed, 15 xfailed (`a5/gates/g1_compare.txt`). G3 not run (owner: "just accelerate").

## Open items, not built
- **The recorded exchange mark price stream** (derivatives) is not shifted. With the switch on, a venue that has exchange marks is valued at the raw mark, while its book carries the shift. Whether a venue's mark price should move with our own impact is a modelling choice for the owner.
- **Funding** settles on the record's mark, so it is unchanged.
- **The maker view's re-seed on a shift change** (R-4) still moves queues with no data behind it. That is unchanged by A5.
- **The cross-venue response** is still the existing coefficient (B5, not causal yet).
- **Performance:** each book event is applied twice under the switch (raw and shifted). Not measured, and only relevant to Level-3 research runs.

## Files changed
- **Core:**
  - `simulation/impact.py`: the field and its check;
  - `simulation/queue_adapter.py`: `shift_tag`, `shifted_event`, `reprice_core_book`, the feeder's `raw_books` path, the adapter's raw walk and the PostOnly truth shift.
- **Outer:**
  - `new_backtest/session_replay.py`: raw copies, exchange-time timing with counters, the re-price, a config note, and `manifest.impact_one_market_state` when on;
  - `tests/test_impact_model.py`.
- **Backup:** `crypto_MFT_arb_platform/_backups/a5_one_state_20261201_145347/`.
