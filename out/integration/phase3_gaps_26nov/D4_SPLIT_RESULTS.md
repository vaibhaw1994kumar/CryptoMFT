# D4: the split hedge wired into the OMS and the session (26 Nov, built on the owner's typed "Yes, build D4")

Built to `D4_WIRING_PLAN.md`, with the four default choices: a full-size reservation on every split venue; no re-split after a restart; no mixing with 9B, dust carry or `dynamic_role`; correlation groups only when the profile names them.
**OFF in every profile.** No new source file. Committed on the owner's typed "Yes, commit both" (core 7d670b1; outer: the commit that adds this file). No VM, testnet or venue contact.

## What runs now
- **Switch:** `execution.routing.mode: split` with an explicit `execution.routing.split` block:
  - `hedge_venues: [{venue, instrument}, ...]`, at least two, no venue twice;
  - optional `correlation_groups: {venue: group}`.
- **Who runs it: no session can run it today.**
  - The OMS runs it, shown on three fake venues (the 14 tests).
  - The session wiring exists (layer flag, start checks, the paper/testnet setup passes the block). But every session config holds two venues (`AppConfig.venues` is typed for two, and `live_paper_setup` builds two), and the start check refuses any split venue that is not a session venue.
  - **So every paper and testnet session refuses split at start.**
  - Running it needs a session config with a third venue. That is separate work, beyond K3 (OKX trading). Nobody has checked yet that a three-venue session can be built.
  - The session start check is exercised only through a stand-in object (test 13).
  - A replay refuses split; the recordings have two venues. The old backtester loop refuses it through the layer guard (`oms_runs_split`).
- **At a maker fill:**
  - the parent target is floored to the coarsest lot among the split venues;
  - `split_hedge` cuts it across the split venues, and the maker's own contract is never one of them;
  - each piece is on its venue's lot and minimum; a piece under its minimum moves to the cheapest venue that can take it; a total under every minimum is not sent, and the next maker fill or the plan's unwind covers it.
- **Each piece is an ordinary hedge chain bound to its venue** (`HedgeLifecycle.venue`, `instrument_id`, `planned_limit`):
  - it has the same cap rule, re-taken from that venue's touch, and the same retries, query, unwind and alarm;
  - its residual clock starts at the maker fill.
- **One parent residual.** When every piece's chain has settled and at least one ran out of its own retries, `settle_split_hedge` decides:
  - **RETRY** the residual on the venues neither failed nor correlated with a failure. New chains open with the same residual clock; the failed piece is recorded `handed_to_split_retry_reconciled`, not as an unwind.
  - **UNWIND:** the plan's ordinary unwind.
  - **Correlation:** the same non-retryable label on two venues counts as correlated, using the labels the classifier puts on the chains.
- **Escalation as today:** any piece escalated (breaker, residual age) or FAILED (unknown and queries exhausted) settles the plan as today. While a piece is UNKNOWN, the split waits.
- **Restart:**
  - `HEDGE_SPEC` carries the split, and each `HEDGE_CHAIN` carries its venue.
  - `HEDGE_SPLIT_HANDED` and `HEDGE_SPLIT_UNWIND` are plan events and are restored.
  - A recovered split plan is never re-split: a RETRY decision becomes UNWIND (`HEDGE_SPLIT_SETTLED` records both).
  - A plan split before a restart refuses to load into an OMS without split.
- **Reservation (layer, enforce):** at execute, the hedge leg must fit at its full size on every split venue, all or none, or the package is refused (`LAYER_RISK_REFUSED`, maker never sent). It is held under its own key until the plan closes.
- **Breaker, cancel-all, UNKNOWN:** unchanged code paths; they walk every chain and every child on every venue (tests 7 to 9).
- **Session start:** split is refused unless all of these hold:
  - every split venue is a venue of the session, has capital and an instrument record, and has a margin section when margin is configured;
  - the dispatch is fill-triggered;
  - every venue the strategy can rest on leaves at least two usable split venues.

## Changes beyond the plan (named here for the owner)
1. **Split is refused together with `arb.close_reservation`.**
   - Why: the per-pair close reservation reads fills only on the opportunity's two venues, so a third venue's hedge fills would make its closable quantities wrong. v1_18 has it ON.
   - So **a split profile built from v1_18 needs an owner decision** on this.
   - Closing quotes (close-pair plans) keep the fixed hedge in any case.
2. **Split needs a hedge cap re-taken from the touch** (touch_slack, size_aware or dynamic).
   - Why: a piece's planned price is its venue's touch when the split is made. A fixed-limit cap (conditional_edge_breakeven, breakeven_plus_buffer) is priced from the opportunity's hedge venue only.
3. **A guard in the fill-triggered plan reducer, for split plans only:** hedges beyond the maker size keep the plan PARTIAL.
   - Found by test 14: a late fill of a piece whose residual was already hedged elsewhere left the plan FILLED with a residual. FILLED can only go to RECONCILED, so finalize raised.
   - With the guard, the extra is booked and the ordinary unwind closes it.
   - The guard applies only when the spec carries `split`, so nothing changes with split off.
4. **`HedgeLifecycle.planned_limit`** (the piece's planned price) joins venue and instrument. It is written to the snapshot and record only when set.

## Tests (three fake venues, no network): `tests/test_fill_triggered.py::SplitHedgeD4`, 14 tests
BYBIT rests the maker. BINANCE (shallow touch) and FAKE_C hedge; a second contract on BYBIT stands in for a different contract on the maker's venue.
1. Off by default: one chain on the fixed venue; nothing new in the snapshot, record or ledger.
2. Both venues fill (0.004 and 0.006): residual 0, plan closed; the maker's contract is listed and excluded.
3. A different contract on the maker's venue hedges.
4. B margin-rejects and C fills: the residual is retried on C with the same clock; B is never asked again and is recorded as handed on.
5. B and C in one group, B fails: C is excluded and the residual goes to the unwind.
6. The same non-retryable cause on both venues, through the OMS path: correlated, unwind.
7. B's piece is UNKNOWN: C's fill does not settle the plan; on query exhaustion B is FAILED, with the kill switch and the alarm.
8. Breaker trip mid-split: both pieces escalate, and the plan unwinds the whole.
9. Cancel-all cancels on both venues.
10. A piece under B's minimum moves on; a fill under every minimum is not sent, and the next fill covers it.
11. Layer: full-size reservation on both venues, released at close; refused all-or-none in enforce; no split without `oms_runs_split`.
12. Restart mid-split: chains come back on their own venues; RETRY becomes UNWIND; nothing is re-sent to C.
13. Load refusals:
    - config: one venue, a duplicate venue, groups naming an unlisted venue, split with a schedule, a split block without split;
    - cap rule;
    - OMS: one venue, with dust carry, with a schedule, with close reservation;
    - replay;
    - session start: no third venue, and a single usable venue.
14. Over-hedge:
    - booked, not hidden: hedged 0.012 against 0.010, `HEDGE_LATE_FILL`, unwind 0.002, residual 0;
    - a late fill after the plan closed is refused on record (`CLOSED_PLAN_UPDATE_REJECTED`, today's rule).

Plus `tests/test_venue_selector.py` (one rules test) and `tests/test_phase3.py::test_the_mode_key`. That test pinned "split refused"; it now pins "split needs its block".
- After G1, tests 6 and 7 were pinned to the single outcome each produces (they had accepted two). The three test files were rerun: 159 passed.
- **Checked by a one-off script, not by a committed test** (the outer `live_paper_setup` path):
  - v1_18 with a split block and `close_reservation` false reaches `HedgePolicy.split_venues` as written;
  - v1_18 as written (`close_reservation: true`) is refused with the close-reservation message.

## Gates (one set, `gates_d4_split/`)
- **G1:** full pytest, 4,296 passed (4,281 + 15 new), 92 failed + 1 collection error = baseline 93 → 93, **UNCHANGED**, no new failures.
- **G0:** file hashes **PASS** (31/31).
- **G3 (v1_9 identity): 14/14 files equal.**
- **The v1_18 3-hour switch-off identity: 26/26 files equal.**
- The first attempt at both could not start: the frozen source copy lacked `profiles/` and `config/`. Both were rerun from the same copy with those added (`rerun_identity.sh`); the code was unchanged between attempts.
- **Not run:**
  - G4: no profile version changes.
  - Full day: every change is behind the switch.
  - ON-vs-OFF: no third venue's recorded data (rule 6).
  - Any VM or testnet run.

## What testnet can and cannot show (unchanged from the plan)
- **It cannot show a split.** The testnet session has two venues, so the start check refuses split. A third venue means OKX trading (K3), which stays OFF.
- A testnet rerun of today's fixed route would be a regression check of the per-chain venue binding only. It needs the owner's typed yes.

## For a commit
- **Leave `gates_d4_split/snap/` out.** It holds about 80 MB of source plus a copy of `config/`, and it is NOT git-ignored. Keep it locally (delete only on the owner's word).
- Also leave out the untracked `sim_engine/*.so` in the core repo.

## Left as found
- **Stale text, not edited:**
  - the `execution.routing.mode` switch note in `new_backtest/profiles.py` still says "split refused until Part D". It is written into run outputs (switch table), so editing it could move identity files;
  - the dynamic_role lines listed in `DYNAMIC_ROLE_STATUS.md`.
- **The planned per-piece reservation release is not built:** the split reservation is held until the plan closes. Over-reserving is the safe side; it also counts against the layer's net ceiling while held.
