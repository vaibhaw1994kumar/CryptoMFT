# Step 3. One book walk across venues (full-book cost)

Core commit and outer commit: given per item below. Profile: none edited. Switches on: none (3a adds outputs to a pure function). Data window: none for 3a (unit tests). Host: Mac.

## 3a. `split_taker` says what it consumed

### Reuse note (written before any code)

**EXISTS** (searched `src/` for `split_taker(`, `SplitResult`, `BENCHMARK_TERMS`, `_chain_benchmarks`):

| Job | Where |
|---|---|
| The walk over several venues' books, cheapest unit first with the taker fee in, each venue's notional limit respected | `ems/venue_selector.split_taker` → `SplitResult` (allocation per venue, unfilled, average price after fee, each venue alone) |
| Its callers | `metrics._chain_benchmarks` (the cost calculator of 7 Dec), `venue_selector.route_slice` (a behind slice), `venue_selector.split_hedge` (the split hedge's pieces). None stores the whole `SplitResult`, so new fields with defaults change no record |
| The benchmarks | `metrics.BENCHMARK_TERMS` (cost calculator, interval VWAP, pre-order VWAP) |

**CHANGE**

`SplitResult` gains four fields, all with defaults, filled by `split_taker` from the walk it already does (inputs and the choice rule are unchanged):

| Field | Meaning |
|---|---|
| `per_venue` | venue → quantity, average price before fee, the fee in bps and in quote currency, average price after fee |
| `levels_consumed` | (venue, price, price after fee, quantity) for every level taken, in the order taken: the consolidated net-of-fee book the fill came from |
| `far_touch` | the best price on the consumed side over the available venues, before fee |
| `refusal` | empty when the whole size was filled; `NO_VENUE` when no available venue had a level; `DEPTH_SHORT` when the books could not fill the size. A caller can then refuse instead of taking a silent partial |

The unfilled remainder was already there (`unfilled`).

**NEW**: nothing.

**Not in this item:** the consolidated mid needs both sides of each book; `split_taker` is given one side only (inputs unchanged). It and the far-touch benchmark column belong in `metrics.BENCHMARK_TERMS`, which waits for the other session's `metrics.py` commit.

## 3c and 3d. The full-book cost of a hedge, with refusals, record only

### Reuse note (written before any code)

**EXISTS** (searched core for `split_taker(`, `_hedge_dispatch_refusal`, `_decision_book`, `gap_depth`, `_dq_class`, `depth_short_flag`, `hedge_policy_fields`):

| Job | Where |
|---|---|
| The walk across venues with fees, what it consumed, the remainder and `NO_VENUE` / `DEPTH_SHORT` | `ems/venue_selector.split_taker` (3a) |
| Is a hedge book usable now: missing, not VALID (stale, gap detected, checksum, anomaly), one-sided, older than the age limit | `OMS._hedge_dispatch_refusal` |
| The book a hedge decision reads, net of our own withheld takes when OWN-1 is on | `OMS._decision_book` (`orderbook.NetBook`). The hedge cap already reads it: this is the one depth source |
| The cap of one hedge attempt, without a ledger event (`record=False`) | `OMS._hedge_cap_value` |
| A hole on the consumed side: the size before it and the class of its age (`<1s`, `1-10s`, `10-60s`, `>60s`) | `simulation/venue_state.VenueState.gap_depth`, `_dq_class`. Read-only: the tracker is updated on book events, not on a read |
| A record-only switch of the hedge policy read from the profile's `execution.hedge` block | `execution.hedge.depth_short_flag` → `ems/layer.hedge_policy_fields` → `HedgePolicy.depth_short_flag` |
| The float view books and the per-venue trackers of a decision | the strategy runner in `strategies/arb_strategy.py` (`_floats`, `states`) |

**CHANGE**

| Where | What |
|---|---|
| `hedge_lifecycle.HedgePolicy` | field `full_book_cost: str = "off"` |
| `ems/config.py` (`_SECTION_KEYS["hedge"]`, the validation beside `depth_short_flag`) | the key `full_book_cost`, values `off` or `record` |
| `ems/layer.hedge_policy_fields` | passes `full_book_cost` to the policy only when it is `record` |
| `OMS._hedge_open_chain` | one branch: when the policy says `record`, one ledger row `HEDGE_CHAIN_BOOK_COST` per hedge chain |
| The strategy runner's `__init__` (`strategies/arb_strategy.py`) | when the policy says `record`, sets the OMS hook `depth_gap_of` to a read of its own trackers and view books |
| `new_backtest/profiles.py` | one `Switch` row |

What the row holds. Venues walked: for a split piece, its own venue; otherwise every venue with a book of the instrument except the maker's (the same set the cost calculator of 7 Dec uses). For each venue: its refusal reason if it is left out (missing, state, one-sided, stale, crossed, instrument unknown); its cap (`_hedge_cap_value`, no event); the displayed size inside the cap, read from `_decision_book`; the gap class when the tracker reports a hole. A hole older than 1 s (ASSUMED, 7 Dec, the hole rule's `hole_persistence_s`) cuts that venue's usable size to the size before the hole. Then one `split_taker` walk: expected quantity, remainder, average price after fee, per-venue quantity, price and fee, the levels consumed, the far touch, and each venue's quantity floored to its lot with the remainder on the lot grid. `refusal` is empty, `NO_VENUE` or `DEPTH_SHORT`: a size the books cannot fill inside the cap is said, never a silent partial.

Record only: no order, price, size, route or P&L figure reads the row.

**Switch.** The instructions name it `execution.full_book_cost record`. It is written `execution.hedge.full_book_cost: record`, because the hedge policy is built from the `execution.hedge` block by `hedge_policy_fields`, the one place every session constructor reads; a key one level up would need a second reader. Off in every profile.

**NEW**

- Field `HedgePolicy.full_book_cost`; attribute `OMS.depth_gap_of` (a hook, `None` unless the switch is on); ledger event type `HEDGE_CHAIN_BOOK_COST`. No new function, class or file.

## 3b. One depth source

### Reuse note (written before any code)

**EXISTS:** `OMS._decision_book` / `orderbook.NetBook` (decisions), `simulation/impact.OwnTakeLedger` and the simulated adapter's withheld takes (fills), `metrics._chain_benchmarks` (the cost chain, fed by `session_replay`). **CHANGE:** the 3c/3d row reads `_decision_book`, the same book the hedge cap reads. **NEW:** tests only.

---

# Results (7 Dec 2026)

| | |
|---|---|
| Core commit before | e677368 (Step 1g). Gated on f17ebb6 plus the seven Step 1 items plus this one |
| Outer commit before | 2e18359 (Step 1g). Gated on f5ef59b plus the same |
| Profile | `perp_perp_maker_taker_v1_22` (TEST, not edited) |
| Switches on | none in any profile. The on arm sets `execution.hedge.full_book_cost=record` for that run |
| Data window | the 29 Oct recording, first 180 minutes; a TWAP parent of USD 500k (the Step 1a arguments, because v1_20 has no hedge in this window) |
| Host | Mac |

EXPLORATORY: mechanics only, simulated fills, one window.

## What was run and what was only read

Run: the test suite, the v1_18 3-hour identity, G0, the recorder test file alone, and one replay (the on arm). The off arm is the Step 1a off run, made with the same arguments on the 1a tree. Read only: nothing. Not run: G1 and G3; the three-venue days (Step 4, Singapore).

## Gates

Frozen tree: the committed heads plus the seven Step 1 items plus Step 3.

| Tests | v1_18 3-hour identity | G0 | Recorder file alone |
|---|---|---|---|
| 3,014 passed, 3 failed | 26/26 | PASS 31/0 | 31 passed, 2 failed |

The three failures are recorder timing tests in `tests/test_live_feed_a9.py` (machine load): `ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing`, `RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, `RecorderIoThread::test_d_a_close_worker_failure_under_the_thread_is_loud`.

## The pair: the switch records and changes nothing else

| Check | Result |
|---|---|
| Orders file | equal |
| Fills (554), without `ledger_event_id` | equal |
| Decision events (277), without `ledger_event_id` | equal |
| Safety events with the new rows removed (2,457) | equal |
| Position and equity at the end | equal (3,310 SOL a side, −210.46 USDT at mids) |
| New rows | 277 `HEDGE_CHAIN_BOOK_COST`, one per hedge chain opened (277) |

What differs, and why:

- `ledger_event_id` in the fills and decision files. The id is built from the row's position in the ledger, so each added row moves the ids after it. Nothing else in those rows differs.
- `session_route_decisions.jsonl`: only `versions.execution_config_sha256` (the switch is part of the execution config) and therefore the chain hashes.
- The manifest: the switch, its hashes, the new event count, the run's own identity, and `cost_chain.partial_pairs`. That last block is another session's change (outer 160e5ec), present because the off arm was made on the earlier head. It is not an effect of this switch.

## What the rows say (aggregates over 277 chains)

| | |
|---|---|
| Filled in full inside the cap | 277 of 277 |
| Venues refused | 0 |
| Walk consumed more than was displayed inside the cap | 0 (the acceptance check) |
| Chains where the venue's book had a hole when the hedge was decided | 26: under 1 s 4, 1 to 10 s 14, 10 to 60 s 8 |
| Own earlier takes netted off the book | 0 of 277 (the own-take switch is off in this profile) |
| Hedge size, SOL | median 0.2, largest 1,115.1 |

## Limits of this evidence

1. One hedge venue. v1_22 on this recording hedges on Binance only, so the "walk across venues" is a walk of one book. The cross-venue walk is exercised by unit tests (hand-calculated) and has no replay evidence until Step 4.
2. The far-touch and consolidated-mid benchmark columns the plan lists beside this row are not added here; the row carries `far_touch` and the average price after fee, from which the walk in bps follows.
3. No hole changed a decision: the row records the gap class; it does not refuse.

## Added in this order

| Kind | Added | Reason |
|---|---|---|
| New source files, classes, functions | none | |
| New fields | `HedgePolicy.full_book_cost`; `SplitResult` fields (3a: per-venue quantity, average price before and after fee, levels consumed, remainder, refusal reason) | the instruction's result fields |
| New attribute | `OMS.depth_gap_of` (a hook, `None` unless the switch is on) | the OMS has no tracker of its own; the strategy runner sets it |
| New ledger event | `HEDGE_CHAIN_BOOK_COST` | the record |
| New config key | `execution.hedge.full_book_cost` (`off`, `record`), off in every profile | the switch |
| Tests | 12, hand-calculated | |
