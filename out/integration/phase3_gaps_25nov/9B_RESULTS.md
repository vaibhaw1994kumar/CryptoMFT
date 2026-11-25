# 9B: scheduled hedge slices in the OMS (built 25 Nov; OFF in every profile; committed core cfee35f / outer ab336a5)

Source: the owner's "it has my yes, close these open cases" in the coordinator's chat, relayed. The design is `designs/W8_W9_W12_design.md` §2.1 row 9B. There is **no new source file**.

## What it does (only when `execution.hedge.schedule` is `capped_chunks` or `slices`; absent = `fast` = today)
- The hedge of each maker fill is cut by `ems.venue_selector.hedge_schedule`, the existing pure function. Each piece then opens as an **ordinary hedge chain** when it is due, with the same cap, retries, unwind and alarm path. The hedge state machine (`hedge_lifecycle.TRANSITIONS`) is unchanged.
- **The residual clock starts at the maker fill for every piece** (`opened_ts` = the schedule's start), so slicing never resets the exposure's age.
- **Refusal before the first send:** the last piece's offset plus `schedule_round_trip_s` must fit inside min(the residual clock, the breaker's `net_exposure_s`). If it doesn't, the fill is hedged fast and the ledger records `HEDGE_SCHEDULE_REFUSED`. The same happens for an invalid schedule.
- **A piece is not requested until it opens**: `requested_qty` grows only as each piece opens. A later maker fill subtracts the pieces already scheduled, so nothing is hedged twice.
- **Dropped, and closed through the plan's ordinary unwind (`HEDGE_SCHEDULE_CANCELLED`)**, are the pieces not yet sent when:
  - a chain escalates, unwinds or fails;
  - the breaker trips (`escalate_open_chains`);
  - a cancel-all happens (kill switch, RMS breach, unconfirmed order state, unresolved hedge status);
  - the plan closes by another path.
- **The shutdown quote sweep keeps the pieces**, because hedges finish on a shutdown.
- **After a restart, pieces are not resumed**: they were never requested. The plan's residual then goes to the ordinary unwind.
- **The package risk reservation taken at execute covers the unsent pieces** until the plan closes (tested).
- **Only the session runtime's OMS runs a schedule.**
  - `ExecutionLayer` refuses one unless the session tells it the OMS runs it.
  - `hedge_policy_fields` refuses one unless the caller passes the breaker limit, which both session_replay builders now do (paper setup computes the profile's safety values first; that line moved up unchanged).
  - The old backtester loop still refuses.

## Profile keys (`execution.hedge`, all absent in every profile)
`schedule_round_trip_s` (required), plus:
- capped_chunks: `schedule_chunk_qty`, `schedule_chunk_interval_s`;
- slices: `schedule_slices`, `schedule_horizon_s`, `schedule_kappa_h` (0 = linear).

A key without a non-fast schedule is refused at load. Absent keys don't move `as_dict` or the hash.

## Files
- Core: `hedge_lifecycle.py` (HedgePolicy fields), `oms.py` (`_hedge_schedule_*`, timers, settle, cancel paths), `ems/config.py` (keys and validation), `ems/layer.py` (`hedge_policy_fields`, the layer refusal), `session.py` (one kwarg).
- Outer: `new_backtest/session_replay.py` (the breaker limit is passed to both builders), tests.
- Backups: `_backups/9b_sched_slices_20261125_174915/`.

## Tests (fakes and the recorded TEST capture only)
- `test_fill_triggered.py` `ScheduledHedgeSlices` (12):
  - off by default;
  - pieces open on time as chains while the plan waits;
  - refusal by the residual clock, and by the breaker limit;
  - no double hedge on a later fill;
  - escalation, breaker trip and cancel-all each drop the unsent pieces into the unwind;
  - the shutdown sweep keeps them;
  - a closed plan's pieces are dropped and the timers converge;
  - the reservation is held between pieces;
  - the refusals.
- `test_phase3.py`:
  - `test_the_schedule_key` was rewritten from "NOT APPROVED" to the 9B contract;
  - `NineBScheduleThroughTheSession` (1): v1_18 with dust carry off, on the test capture. Fast gives 1 chain. Slices gives 1 schedule, 3 pieces and 3 chains, with every plan closed. Mechanism only, no result figure.

## Replay path
With the switch off (every profile), nothing changes: every new branch is behind `OMS.sched_on`, and the policy fields are empty when the schedule is fast. This is checked by G3 and the v1_18 3-hour switch-off identity in `gates_9b/`.

## Limits and owner items
1. **C5 is still not switchable on the current profiles.** A schedule with dust carry (`hedge_faults.dust_carry next_hedge`) is refused, not mixed, and v1_18 carries dust. A C5 run needs either a profile with dust carry off (itself a behaviour change) or schedule + dust carry built.
2. **Overlapping schedules.** The refusal checks each schedule on its own. Two plans' overlapping schedules can keep the session's net non-zero past the breaker's 5 s even when each passes. This fails safe (the breaker trips), but will show in any C5 measurement.
3. **Choices taken under the relayed "recommended":**
   - no "wait" mode;
   - `kappa_h` set by hand (an AC-shaped trajectory, not Almgren-Chriss fitted);
   - schedules only inside the limits, with no relaxed breaker (design O-W9-1, O-W9-2, O-W9-4).
4. **Measurement:** ON against OFF waits for the server's recorded data (24 Nov run rule 6).

## Gates
One gate set in `gates_9b/`. The tree also holds the gated, uncommitted OKX probe batch; the two batches touch different files, so their commits split cleanly.
