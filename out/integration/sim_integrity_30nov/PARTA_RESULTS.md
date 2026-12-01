# Part A: replay and accounting integrity (order of 30 Nov)

- **Approval:** the owner typed "Yes, start Part A" on 30 Nov, after reading Part 0 (`PART0_STATE.md`).
- **Owner decisions applied:**
  - A2: no count; fake-book tests instead.
  - A6: already done.
  - Level 3 stays refused at startup.
- **Simulator only:** no runs beyond the identity gates, and no profile edits. v1_18 is pinned and unchanged.
- **Commits:** committed 1 Dec on the owner's typed "Yes, commit; A2 first", after the duplicates clean-up (outer 7431ff4) and the OKX User-Agent (core 1c3463e / outer b529713) it builds on. Not pushed.
- **Logs** are in `partA/`. Each item got a failing test before its fix, and a revert check, where applicable.

## Summary
| Item | Status | Test written first, and its result before the fix | Files changed |
|---|---|---|---|
| A1: Level 3 sells the same liquidity more than once | **FIXED** (Level 3 is still refused at startup) | `Level3ConsumptionFrame` (6 tests) plus the R-1 test, which is no longer expected to fail. **Before:** 5 of 6 failed, and the R-1 case failed once its xfail was off (`a1_tests_before_fix.log`). **After:** 7/7 pass. **Revert check:** 6 fail again (`a1_revert_check.log`). | core `simulation/queue_adapter.py`; `tests/test_impact_model.py` |
| A2: when consumed liquidity counts as refilled | **RULE PROVEN BY TESTS, NOT CHANGED.** A proposal is below and needs the owner's decision. | `OwnTakeClearingRule` (6 tests). They pin today's rule case by case and pass. They are not a defect test. | `tests/test_impact_model.py` |
| A3: snapshot and resync must not restore consumed liquidity | **SWITCH BUILT AND TESTED, OFF BY DEFAULT** (v1_18 is unchanged) | `OwnTakeThroughResync` (2 tests): a take, a gap, a resync, then a snapshot. With the switch off, the take stays. The default releases it, which is today's rule. The existing B-2 default test stays expectedFailure by design. | `tests/test_impact_model.py` (the switch itself is in 75c00a5) |
| A4: duplicate `_book` | **DONE.** The replay's book events go through `SimulatedVenueFeeder.on_book`. | `ReplayBookPathIsTheSharedFeeder` (2 tests). **Before:** 2/2 fail with the old inline path (`a4_revert_check.log`). **After:** both pass. | core `simulation/queue_adapter.py` (the feeder); `new_backtest/session_replay.py`; `tests/test_session_replay.py` |
| A5: one causally consistent market state | **NOT FIXED: DESIGN FOR THE OWNER.** Tests are written. | `StrategyAndVenueSeeOneMarket`: 2 expectedFailure tests state the rule; 3 tests pin today's behaviour. | `tests/test_impact_model.py` |
| A6: funding in reconciliation | **DONE** (owner: "already handled") | Committed in c2e98a4 / b0d26c6 (Part 0). | — |
| A7: round-trip financial tests | **DONE, except as listed under "not covered"** | `RoundTripMoney` (6 tests), all passing. **Revert check:** with A1 put back, the Level-3 money test fails (`a7_revert_check.log`). | `tests/test_impact_model.py` |

**Gates for this batch:** G1 failure set = the 93 baseline, unchanged: 4,387 passed and 15 xfailed. That is 14, minus the R-1 test (fixed), plus the 2 A5 rule tests. G3 is 14/14; the v1_18 3-hour switch-off identity is 26/26; G0 is 31/31. Folders: `partA/gates`, `partA/a4_identity`. G1 ran on the working tree, which also holds the uncommitted duplicates clean-up and OKX User-Agent that this batch builds on.

## A1: cause, fix, and what it does not cover
**Cause.** Found with a scratch diagnostic before the fix, then pinned by the tests.
- **Where:** with Level 3 on, the taker walk ran on a shifted *copy* of the book (`_impact_shifted`). The adapter keyed each withheld take by the copy's price, the shifted one.
- **What went wrong:** the next walk refreshed those takes against whichever book it was given, so a change of frame read as a market event.
  - **Shift −1:** no level exists at the old key. The refresh read "level gone" and dropped the take, so 100.00 was sold again.
  - **Shift +1:** the key landed on another real level. The take was withheld there instead, at the wrong price.
  - **Real book with more than one snapshot:** its marker, say (2, 1), differs from the copy's (1, 0). So every switch between the real book and the copy counted as a snapshot and released every take. These releases were counted as B-2 releases.
- **Which candidate:** this is the order's candidate 2: consumption recorded at shifted prices and looked up at other prices. It was not the order's candidate 1, a view rebuilt without its depletion. The view's re-seed is a separate issue (R-4, under A5).

**Fix** (`QueueAwareVenueAdapter._taker_fill`).
- **The walk:** it runs on the *raw* book (or the truth or thinned book, as before). The request's cap moves into the raw frame (`price − dp`), and the fill prices move back by +dp. The re-adjusted callbacks are remembered again.
- **Effect:** withheld takes stay keyed by raw prices, on the raw book's marker. So changing or reverting the shift never resets or moves them, and only a market event changes external liquidity.
- **Paths that are unchanged:**
  - With no overlay, or a zero shift, the request goes through unchanged.
  - `_own_record` still gets the original request, so it subtracts dp itself, as before.
  - `_impact_shifted` is no longer called by the walk. Two tests still exercise it as a helper.
- **No switch:** Level 3 is refused at startup, so no run can reach the change. The owner can ask for a switch.

**Tests** (all synthetic):
- The order's exact case: asks 100,000 × 0.50 / 100,001 × 0.80 / 100,002 × 1.50, buy 0.80.
  - It fills 0.50 at 100,000 and 0.30 at 100,001, leaving 0 / 0.50 / 1.50.
  - Under shift −1, and then 0, an order runs each time (the refresh only runs inside a walk). The amounts stay 0 / 0.50 / 1.50, and the next buy starts at 100,001.
  - A market delta then adds 0.40 at 100,000.
- Shift sequences in both directions and back, `[0,−1,0,0]` to `[2,−3,0,1]`, sell the same raw levels as no shift at all, with 0 releases.
- A real book with 3 snapshots keeps our takes through a shift.
- The buy side, and a partial fill (150 of 200), consume exactly what executed. Genuine new size at the same price is taken.
- The same sequence replayed gives the same fills.
- The reported price is the shifted one.

**Not covered by A1:**
- The maker view's re-seed under a shift (`_impact_sync`, R-4) still changes queues with no data behind it.
- The shift is timed by receive time (R-3).
- Both are A5 items.

## A2: the rule v1_18 runs, and a proposal
**What runs.** On the session runtime, v1_18's hedges use the core adapter's withheld takes (`DeterministicVenueAdapter._consume` / `_refresh`).
- **The rule `own_impact: overlay` names** (clearing at any public update) is the view book's overlay. Only the old engine's `TakerExecutor` (`backtester.py`, REFERENCE profiles) uses it. `queue_adapter.py` never calls `consume_overlay`; a test asserts this.
- **What the tests pin.** We sell 30 at 100.00, where 50 was shown, and then one market event arrives at 100.00:

| The venue then shows | Left for us | Reading today |
|---|---|---|
| the same 50 | 20 | not reflected: our 30 stay withheld |
| 80 | 50 | +30 read as new sellers; our 30 stay |
| 40 | 20 | −10 read as 10 of ours reflected |
| 20 | 20 | −30: all of ours read as reflected; the take is dropped |
| 5 | 5 | −45: dropped |
| level gone | 0 | the take is dropped |
| a snapshot with the same 50 (default) | 50 | released at once (B-2) |
| a snapshot with the same 50 (switch off) | 20 | kept; the ordinary rule applies |

**What the data can't tell.** Our recordings are aggregated L2, and a historical book never contains our simulated take.
- **A decrease** is always someone else's cancel or trade. Today's rule reads it as ours, so liquidity comes back early, an optimistic bias.
- **An increase** is genuinely new size. Today's rule handles it correctly.
- **A vanished level** means the original sellers are gone. Dropping the take is then harmless: nothing is left at that price to double-sell.

**Proposal, for the owner to choose. No change was made.**
1. **Keep today's rule** (mechanism 2, as tabled).
2. **"Withheld until justified":**
   - A decrease no longer reduces our take, because a historical book cannot reflect it.
   - The take leaves only when the level vanishes, when a trade print at or through that price shows the queue there executing, or through a refill rule.
   - An increase adds size on top, as today. A snapshot keeps the take (B-2 off).
   - This is the conservative option. It needs a new switch, OFF, and fake-book tests like the ones above.
3. **The existing refill mode** (`own_impact: refill`, `OwnTakeLedger`): the take returns as 1 − exp(−t / τ), with τ 3.5 s ASSUMED and not fitted. A public update doesn't reset it. Every profile has it off today.
4. **2 combined with 3:** the take leaves by whichever comes first, a justified market event or the refill curve.

The count of how often each case happens on real data belongs to the option-2 sizing study, per the owner.

## A3
- **Built:** the switch `own_take_snapshot_release: false` keeps our takes through a historical snapshot and through a resync. It is off by default, so v1_18 is unchanged.
- **Record:** no snapshot fell near the C4 hedges of 30 Oct; the VM run showed 0 releases. It stays a stress case for larger orders and more frequent hedging.
- **Seen in the code while working on A1** (from reading the code, not tested; not changed, owner's call): on March data with `hedge_arrival_book: truth`, a walk that falls back from a fresh truth copy (marker (1, 0)) to the real book also changes the marker, and so releases our takes. The B-2 switch covers this as well, when off.

## A4
**Three `_book` functions?**
- In `HEAD` there are two, both `SessionReplay._book`, at lines 737 and 798. The later one ran: the inline copy.
- The working tree has one, since the duplicates clean-up, which is still uncommitted.
- There is no third on the book path. The other `_book` methods are unrelated economic-event bookers: `funding.py`, `periodic.py`, `borrow.py`.

**Change.**
- `SessionReplay._book` keeps only the replay's own counts (the events count and the venue span) and the book-change-age reading. Everything else is `self.feeder.on_book(event)`.
- The feeder gained three options:
  - `price_shift_of`: the Level 3 hook, set with the overlay.
  - `seed_view_from_core`: True for paper; the replay passes False, as it never seeded.
  - `mark_from_mid`: moved from the replay, with the same 100 ms rule and the same `mark_ticks` counter.
- The replay's `_synth_mark` is removed.

**Impact.** As the falsification pass found, it is narrower than first claimed, and it does not explain the A2 parity difference (host processing time).

**Identity:** Both runs were made on a frozen copy (`snapA`) of this exact tree; `diff -r` against `src` showed no difference.
- **v1_18 3-hour switch-off:** 26/26 equal to `identity_baselines_28nov`.
- **G3 (v1_9, full day 29 Oct):** 14/14.

**Measurement copy** (`snapSeed`: the replay passes `seed_view_from_core=True`, so the feeder's not-ready seeding is on):
- v1_18 3 h is 26/26, and G3 is 14/14.
- The seeding **never fired** in either run: its log files were never created.
- So on these two datasets the replay's `False` and paper's `True` give the same result.
- **Owner's call:** the replay could drop its own setting and use the one feeder rule. The March data was not measured.

The first `snapSeed` G3 line in `compare.log` is an error: its first attempt died on a syntax slip in the measurement copy's debug line, and the comparison ran before the rerun finished. The rerun is in `compare_seed.log`.

## A5: market state per component (from the code; Level 3 refused, so nothing runs this today)
| Component | Market state it reads | Timestamp |
|---|---|---|
| Strategy signal: quote and hedge prices (`ArbSessionStrategy.evaluate` → `view_books`) | the replay's **view books**, which under Level 3 carry the **shifted** prices (`_impact_sync` re-seeds them) | receive time |
| Eligibility policy, and the opportunity's `source_event_ids` | **raw** core books (`session.books`) | receive time |
| OMS hedge touch and cap (`oms.py` `_hedge_try_dispatch`, `_hedge_cap_value`) | **raw** core book | receive time; the OMS acts at the arrival |
| Planned hedge limit | from the strategy's signal, so **shifted** | decision time |
| Taker fill (venue) | raw book walked with the cap moved into the raw frame; prices reported **shifted** (after A1) | arrival (the latency model); the truth book at the arrival's exchange time when `hedge_arrival_book: truth` |
| PostOnly at arrival (`_place_check`) | **raw** core book, or the truth book | arrival |
| Maker queue position and maker fills | **shifted** view and **shifted** prints (`_trade` moves the print price) | receive time of the event (R-3) |
| Valuation, marks, margin, economics | **raw** core books, exchange marks, or MARK_FROM_MID from the **raw** core book | receive time |

**The audit's R-2 needs one correction.** The strategy's own pricing reads the *shifted* view books, not the raw books. The raw books are read by the eligibility policy, the hedge cap, PostOnly, valuation and the gates. So under Level 3 a single hedge mixes frames: its planned limit is shifted, its touch and cap are raw, and the venue fills it shifted.

**Today, by order type and side** (raw ask 100 and bid 99; shift +1 = one tick up):
- An IOC buy at the 100 ask the strategy sees **expires**, because the shifted ask is 101.
- An IOC sell at the 99 bid the strategy sees fills at **100**, a price it never saw.
- With a shift of −1, the mirror image happens.
- A market buy fills at 101.
- PostOnly is judged on the raw book: a sell at 100 passes there, but would rest crossed against the shifted bid of 100.

**Proposed definition, for the owner. Not built.**
1. One reference frame per venue. The venue's state is the raw book plus the overlay shift, and the shift is an event in that venue's own history, stamped with the time it applies.
2. The strategy sees a shift only once it could have seen it. The shift of our own fill becomes visible after the fill report's latency (the IOC report stage, owner question Q-T1), and after the venue's next market event for anything that moves later prices.
3. The core books, and so the eligibility policy, hedge cap, PostOnly, valuation and gates, read the same shifted state as the venue. Equivalently, the overlay is applied in the core book layer once, not in two separate places.
4. Every component records the market-data version it read (the last event id plus the overlay version) in its decision record.
5. The shift is timed by exchange time, not receive time (R-3).
6. Binance and Bybit keep separate states. The cross-venue response is only the calibrated rule (B5).

This touches `session.py`, `oms.py` and the replay. It needs the owner's approval of the design before any build, as with S0.

## A7: what is covered and what is not
**Covered** (`RoundTripMoney`). These run through the session runtime's taker walk, are booked in the core `Ledger`, and check position, cash, fees, funding, realised and unrealised P&L and equity against the execution records:
- buy then sell, with a funding settlement between the legs;
- sell then buy, staying inside a 60-lot position path;
- a partial fill, 50 of 200, where only the executed quantity moves;
- two parent orders at the same nanosecond, where the second gets nothing;
- liquidity comes back only through a market event;
- a Level-3 round trip whose money doesn't depend on shift changes. This is the A1 double sale; it fails when A1 is reintroduced.

**Not covered:**
- The *risk engine's* position-limit refusal, which is covered in `tests/test_pending_exposure_limits.py` and the risk tests; the round trip here only checks the path stays inside the limit.
- The refill rule's recovery, covered by `ValidationScenarios` test 5 and `OwnConsumptionTakerWalk`.
- The cross-venue response, covered by `ValidationScenarios` test 7.
- Maker fills in a round trip.
- Funding with more than one venue in one round trip.

**Existing files:**
- `test_core_hedge_scenarios.py` (80 tests) covers hedge, retry and unwind lifecycles with positions, per-venue cash and fees. It has no book depletion, no realised P&L and no funding.
- `test_close_pairs.py` (15 tests) covers close-quote decisions only.

## Runs skipped under the run rule
- **None made beyond the A4 identity gates.** These were v1_18 3 h and G3, on a frozen copy of this tree. A measurement copy with the feeder's not-ready seeding on ran the same two runs.
- **Not made:**
  - any economics on/off run;
  - the A2 count (owner: not to be made);
  - the C4 sweep rerun (owner: not to be made);
  - any full-day run, since no close, funding or end-of-day handling changed.

## Not checked
- **A5's proposed design** is not built or tested.
- **A2 options 2 to 4** are not built.
- **Level 3 end to end in a replay:** it is refused, so A1 is proven at the adapter, not in a replay run.
- **The paper path (`paper_live.py`)** uses the same feeder with its defaults unchanged. Its tests are in G1; no live or paper run was made.
