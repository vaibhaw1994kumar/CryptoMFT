# Part 3: book-hole policy by stage. Plan for the owner's yes (nothing built)

**Rules:**
- Every new behaviour sits behind `arb.hole_policy: off | size_to_gap`, OFF in v1_18, with the v1_18 hash unchanged.
- Thresholds without data are ASSUMED.
- The same gates as in Part 2.
- Report wording: no guaranteed flattening. State the confirmed exposure, the possible exposure, and the recovery step taken.

## What exists today (read 30 Nov)

**The gap record** is `VenueState.gap_depth` / `depth_quality` (`crypto_stat_arb/simulation/venue_state.py:343-525`). It is a scan from the touch outward, at most every 0.1 s.
- A gap is either:
  - m (3, ASSUMED) or more thin or absent ticks in a row;
  - or a jump of more than 3 bps (ASSUMED) between two displayed levels.
- **Fields today:**
  - `status`: GAP, NO_GAP_WITHIN_CAPTURE, FEED_FAULT or NOT_EVALUABLE;
  - `depth`: the size before the first gap;
  - `distance_bps`: from the touch to the gap's start;
  - `count_within_bps` (N = 10);
  - `persistence`: the age class <1s, 1-10s, 10-60s or >60s, tracked by the gap's start price;
  - `first_gap_age_s`;
  - `levels`;
  - `captured_depth`, when there is no gap.
- FEED_FAULT applies within 2 s (ASSUMED) after a sequence gap on the venue's feed, or while the float book is "recovering" (`_dq_faulty`, `:315-317`). The sequence gap reaches it from the core book through `session.feed_gap_hook` (`session.py:389, 569-573`), wired at `new_backtest/session_replay.py:356`.
- **Who reads it:**
  - only the replay, when `venue_state.depth_quality` is on (`session_replay.py:355-359`): routing evidence in the intent journal, and the observation-only order split;
  - `choose_tactic` with `gap_aware` (off; the arb hedge never calls `choose_tactic`).
- **Who does not:** `session.py`, `paper_live.py` and `live_feed.py` never set or read `depth_quality`. No arb decision reads a gap. v1_18 does not set `depth_quality`; it is a replay setting only (profile header).

## Items 1 to 3: the build plan

1. **Extend the gap record** (`gap_depth`, one place). Add:
   - width in ticks and in bps;
   - side (already the call's argument; write it into the record);
   - distance from the touch in ticks as well as bps;
   - **missing notional** (the size a "normal" book would hold across the hole, from the median level size by distance that `_dq_update_medians` already keeps, × price; APPROXIMATE);
   - the persistence class (exists);
   - the data-quality status: the core book's `BookState` and `invalid_reason`, FEED_FAULT, and `captured_depth` reached.
   - One record per side per evaluation, journalled with each decision that reads it.
2. **Make it available to the live decision path.** The tracker lives on `VenueState`, which is core code that paper and live already build per venue.
   - Move the replay-only switch into the core config: `venue_state.depth_quality` read by `config_from_raw`, and set the feed gap hook in `session.py` itself, not in `session_replay.py`. Then replay and paper build it identically.
   - Cost: a scan per 0.1 s per venue. The hot-path cost needs measuring (W6 note 6: `best_bid` is O(levels)).
3. **Before a maker fill: `arb.hole_policy size_to_gap`.**
   - **H01:** a hole beyond the needed size or beyond the cap bound B does not veto the quote, and it is counted.
   - **H02:**
     - A **persistent** hole (class ≥ 1-10s, ASSUMED) inside the needed size: reduce the quote to the depth before the hole × `depth_utilisation`. Below `min_clip_notional`: withhold the quote (reject `hole_inside_size`).
     - **Transient** (<1s): count it only.
     - FEED_FAULT: never treated as a hole (item 5).
   - The size rule lives in `_tradeable_depth` beside Part 2's rule, one helper.

## Item 4: after a maker fill

**H03 (a hole or a thin book never holds the hedge).** True today.
- The hedge dispatch refuses only a book that is missing, not VALID, one-sided or stale (`oms.py:5014-5026`). A thin or holed book is sent as a capped IOC (`size_aware`, at most 15 bps). Then come retries, the unwind (MARKET_BANDED at 15 bps) and the alarm.
- Plan: record the hole (the item 1 record), the residual exposure and its deadline with each `HEDGE_SUBMIT`. Observation only.

**H04: the hedge IS held when the hedge book is missing, invalid, one-sided or stale.** What happens, exactly. Observed in memory on the core OMS (`scripts/h04_trace.py`, and the draft `test_drafts/test_draft_b06_h04.py`). The residual values are v1_18's, read through the profile loader on 30 Nov: `max_residual_age` 5 s, `kill_after` 30 s, `hedge_venue_priority` BINANCE then BYBIT, `max_unwind_attempts` 3, unwind band 15 bps.

**While held, from the maker fill at t0 to t0 + 5 s:**
- The chain is `HEDGE_PENDING`. One `HEDGE_DISPATCH_HELD` event is written with the reason (`hedge_book_syncing`, `_stale`, `_one_sided`, `_missing`), once per change of reason (`oms.py:5094-5101`).
- The hedge is re-tried on every book update and timer (`_fill_triggered_settle`, `oms.py:5315-5320`).
- **Confirmed exposure** = the maker fill, unhedged (+2.0 in the test). **Possible exposure:** the same. No order is out.
- The residual clock started at the maker fill (`chain.opened_ts`). A held hedge does not pause it, and a partial hedge does not restart it (B06 draft).

**At the residual deadline (t0 + 5 s):**
- ESCALATED, then UNWINDING (`oms.py:5319-5326`), unless a child is in an unknown state.
- The unwind walks `hedge_venue_priority` (`oms.py:1473-1482, 1626-1647`). BINANCE comes first. If its book is not tradable, `UNWIND_VENUE_SKIPPED` is written and BINANCE is retried after a backoff of 1 s, doubling to 30 s. Then BYBIT.
- **Case A (maker book valid, the usual H04 case).** A reduce-only MARKET_BANDED unwind on BYBIT closes the maker fill at t0 + 5 s. Flat; the chain is RECONCILED. **Bounded: 5 s plus the unwind's own time.** The cost is the maker venue's spread and band, not a hedge.
- **Case B (every unwind venue not tradable).** **Not bounded.**
  - No order is sent. `plan.unwind_attempts` stays 0, because a skipped venue `continue`s before the attempt is counted (`oms.py:1633-1647` against `:1675`). So the 3-attempt limit and the unwind-exhausted alarm **never** fire.
  - From t0 + 5 s, `RESIDUAL_LIMIT_BREACH` is recorded. About 30 s after the breach, at t0 + 35 s, the kill switch trips. It was observed at 40.5 s with t0 = 5 s, at the trace's 0.5 s step (`_escalate_residual_breach`, `oms.py:2407-2425`): new risk is blocked and non-reducing orders are cancelled. The unwind keeps retrying (risk-reducing orders are allowed under the stop).
  - **The full exposure stays open until a book returns.** In the test, +2.0 is still open at 300 s.
  - **Scope of this result.** It was traced on the OMS alone (the `Scenario` harness). The session's circuit breaker was read in the code and not traced:
    - With v1_18's breaker (`net_exposure_s` 5.0, built from the profile by `session_replay.profile_safety_values`, `:92-106`), it would trip about 5 s after the maker fill.
    - The trip escalates the chain, which the residual age does anyway, and cancels the passive quotes (`session.py:1109-1147`).
    - **Its flatten covers only the net that no open plan manages** (`:1125-1128`). Here the open plan manages the whole exposure, so no flatten is sent.
    - Even an unmanaged flatten checks that the book is VALID, and raises an ALARM instead when it is not (`:1131-1150`).
    - `trip_on_failed_unwind` can never fire, because no unwind attempt is ever counted.
  - **So, by code reading, the session adds an earlier stop on new risk (about 5 s, the breaker) but no bound on the exposure.** Confirming this on a replay needs a run.
- **Case C (a venue comes back).** The next retry after the backoff sends the unwind, and the pair goes flat (draft `test_the_exposure_closes_when_one_venue_comes_back`).
- **A side finding:** while in case B, `RESIDUAL_DETECTED` and `RESIDUAL_LIMIT_BREACH` are written twice per evaluation, and after the kill `RISK_REDUCING_STOP_OVERRIDE` is too. In the trace that was 479 breach rows in 125 s at a 0.5 s step. In a replay or live session this happens per event: a ledger-volume risk. Observed; not measured on a run.
- **A conditional finding:** the hedge refusal has its own `HedgePolicy.max_book_age_ns`. The unwind checks only the book state (`is_tradable`). v1_18 leaves `max_book_age_ns` unset (None), so both rely on the gate's STALE marking and agree. If a profile ever sets it below the gate's age, a hedge held as `hedge_book_stale` would be unwound on that same venue's VALID-but-old book.

**Existing tests:**
- `test_core_hedge_scenarios.py::HedgeOnANonValidBook::test_held_then_sent_when_the_book_is_valid`
- `::test_held_until_the_age_limit_then_unwound` (case A)
- `::HeldHedgeTimerConverges::test_the_age_timer_of_a_held_hedge_lands_where_the_breach_test_is_true`
- `::FailureCasesFromTheReportsNotInH01ToH40OrS1ToS19::test_u2_an_unwind_on_a_non_valid_book_is_recorded_as_skipped_and_goes_to_the_next_venue` (one venue down, the next valid)
- `::test_u4_every_unwind_lost_ends_in_the_alarm_no_new_risk_and_the_kill_switch_30_s_into_the_breach` (orders sent and lost, not venues down)

**Drafted** (`test_draft_b06_h04.py`): case B as a characterisation test, and case C.

**The proposed recovery step for case B (NOT built; the owner decides; every value ASSUMED):**
1. **R1: alarm.**
   - When every unwind venue has been skipped for longer than `max_residual_age`, raise the persistent `UNWIND_NO_VENUE_ALARM`, once.
   - It carries the confirmed exposure (base, USDT at the last valid mark), the possible exposure (open orders), the venues and reasons, and the time since the maker fill.
   - Count it as an unwind attempt for `unwind_exhausted_alarms`, so the existing operator reset path applies.
2. **R2: an operator-visible end state.** At `kill_after`, the kill switch (exists) plus R1. The report then says "exposure open, not flattened", with both figures.
3. **R3 (optional, separate switch, the owner's call): a blind reduce-only order.**
   - After the kill, send one reduce-only IOC on the maker venue, priced from the last valid mark ± the unwind band. Only when the venue's invalid reason is on our side of the feed (a sequence gap, a stale feed) rather than the venue's own state.
   - This trades the risk of an unpriced order against open exposure. Not recommended without testnet evidence.

## Item 5: before a fill, H04 (an invalid book blocks decisions)

The existing gate does this. `BookIntegrityGate.allow` (`crypto_stat_arb/book_gate.py:36-77`) blocks every decision while any required core book is not VALID, cancels resting orders once, and resumes on VALID. A core book goes:
- **GAP_DETECTED** on a sequence gap, invalid until the next snapshot (`orderbook.py:101-150`);
- **STALE** by age (`mark_stale`, called by the gate itself);
- **SYNCING** on a snapshot with an empty side (`_validate`, `orderbook.py:285-288`).

**Existing tests:**
- `test_book_gate.py::...::test_gap_suspends_cancels_and_fresh_snapshot_resumes`, `::test_stale_book_suspends_once_without_cancel_storm`, `::test_controlled_gap_blocks_backtest_strategy`, `::test_a_silent_book_is_stale_after_500_ms`
- `test_orderbook.py` (a snapshot with no asks gives SYNCING)
- `test_depth_quality.py::...::test_a_gap_that_coincides_with_a_sequence_gap_is_a_feed_fault_not_a_cliff`, `::test_a_recovering_book_is_a_feed_fault`

All were run read-only on 30 Nov and pass.

**Not covered:**
1. An **incomplete snapshot that still has both sides** (a truncated or captured-depth snapshot) is VALID today. Only `captured_depth_action: flag` marks it (MakerConfig), and the gate does not read it. Whether that should block is a question for the owner: Bybit's capture is 50 levels by design.
2. No end-to-end test runs a sequence gap from the core book through `session.feed_gap_hook` to a FEED_FAULT gap status while the gate blocks. Each half is tested separately:
   - the session half: `test_depth_quality.py::FeedGapHook::test_the_hook_fires_once_per_sequence_gap_with_the_time_in_seconds`;
   - the VenueState half: `::test_a_gap_that_coincides_with_a_sequence_gap_is_a_feed_fault_not_a_cliff`. Draft for the build session: a `SessionReplay` on a two-event synthetic stream (snapshot, delta with a skipped sequence) with `depth_quality` on. Assert that the gate suspends, that `gap_depth(...)["status"] == "FEED_FAULT"` within 2 s, and that no decision is taken. It needs the replay harness, so it is not drafted here.

## Decisions asked of the owner

1. Approve items 1 to 3 as planned.
2. H02's persistence threshold (ASSUMED 1-10s).
3. H04 case B: approve R1 and R2; R3 yes or no.
4. Item 5: should a truncated snapshot block decisions?

## Owner decisions, 30 Nov

The owner's words: "Approve R1 and R2; run the study as mechanics only".
- **R1 and R2 are approved; R3 is not.** Passed to the build session, which is the core's only writer.
- **The Part 2 step 4 study runs on 29 Oct, labelled MECHANICS ONLY.** The pair result is reported and used for no decision.
- **Still open, needed before the study can run:** the `hedge_cap` build choices: P2 (a)/(b), item 2 (2a/2b/2c), and whether `refuse_short_and_unknown` is allowed.
