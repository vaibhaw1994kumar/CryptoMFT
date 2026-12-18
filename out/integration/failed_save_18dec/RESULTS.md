# A failed save, and a restart between the last two saves of a plan (18 Dec 2026)

Owner, 18 Dec: "Yes, fix it" (both faults of `../one_save_16dec/RESULTS.md`, section "Found on the way, not repaired").

## Reuse note (written before the code)

How searched: the core map in CLAUDE.md, then grep for every call of `plan_store.save`, `flush`, `save_stop`, `_save_held` and the router, and for the existing "not sent" and "held" paths.

EXISTS
- `plan_store.ParentPlanStore`: `together`, `flush`, `save`: rows held back, written in order in one step, kept when the step fails (only with `oms.fill_one_save`).
- `OMS._persist`, `OMS._save_held`: every row, and the save before every hand-over to the router.
- `OMS._hedge_dispatch_refusal` and `_hedge_held`: a hedge that can't leave now waits and is tried again on every timer and book update.
- `OMS._dispatch_leg`: an order refused before it is sent is ended REJECTED through the one reducer (`self_cross_refused`); `venue_semantics_perp._ENGINE_REJECTS`: the engine's own refusals and whether a retry is allowed.
- `OMS._new_risk_hold`: the one place that holds new risk. `alerting.ALARM_EVENT_TYPES`: the alarms that leave the process.
- `OMS._release_and_close`, `OMS.__init__`: the close of a plan and the loading of the plans after a restart.

CHANGE
- The store keeps a row, or a stop, whose save failed, also with `fill_one_save` off. They are written, in order, by the next `flush`.
- `_persist` no longer raises in the middle of a report. The report is booked to its end in memory (ledger, exposure, hedge decision). Nothing is sent until every row is on the disk: that rule is unchanged.
- A hedge or quote caught by the failure just before its send ends REJECTED `journal_save_failed` (it was never sent). The hedge is tried again with a fresh price limit once the disk works. Unwinds, cancels and timers that send wait in the same way. Cancels that were asked for are sent afterwards.
- While rows wait, no new risk is taken. `JOURNAL_SAVE_FAILED` is an alarm and `JOURNAL_SAVE_RECOVERED` ends it.
- RECONCILED and CLOSED are saved in one step. A plan that an older journal left at RECONCILED is closed when it is loaded.

NEW (functions in existing modules; no file, no class)
- `OMS._journal_failed`, `OMS.journal_ready`, `OMS._one_save`, `OMS._send_owed_cancels`, `OMS.save_stop`: nothing existing knows that the journal is behind, or tries it again.

NO SWITCH. Nothing here acts unless a save fails or a journal holds a plan at RECONCILED. In both cases the old code stopped halfway or raised, so there is no old behaviour to keep. No profile file is edited.

## The two faults, reproduced before the change

1. **Failed save.** The fill was booked on the order and the save then raised, before the ledger, the exposure and the hedge decision.
   - With one save per row, the fill was never in the ledger and never hedged (60 s watched), with no alarm. A second report of the same fill was ignored as a repeat.
   - With the single save (v1_20's setting), the hedge had been decided but not sent. It was asked for at the venue after the deadline, given up and unwound: 7.2 s.
2. **Restart.** A journal that stops at RECONCILED made the restart raise `illegal parent transition RECONCILED -> FILLED`.

The open question of 16 December (does a live session go on after such an error?) is answered by the runs below: it either ends or stays up with dead price feeds.

## What happens now

- The report is booked to its end in memory. Nothing is sent until every waiting row is on the disk.
- The disk is tried again every 100 ms (ASSUMED, the interval of the residual check). When it works, the rows go first, in order, then the hedge, at a fresh price limit.
- Meanwhile: `JOURNAL_SAVE_FAILED` (an outbound alarm), no new risk, unwinds use up none of their attempts, cancels are kept and sent afterwards. The kill switch latches in memory at once and its row is written later.
- A position that outlives the 5 s residual clock is unwound once the disk is back, as with any hedge that could not go.
- Not changed, the owner's to decide: no hedge and no cancel is sent while the journal can't be written. A fill stays unhedged for as long as the disk is away.

## Checks

**Tests.** The disk fails at each save in turn, for 0.1, 3 and 12 s, with the switch off and on, with and without the order gateway; also at each save of a quote, an amend and a refused hedge. Each time: flat at the venues, each order there once, the ledger, the disk and the venues agree. Every new test fails on the old core (checked one by one, except the one added last: a start on a disk that refuses).

**Live speed, 45 s, v1_20, stand-in venues, injected fills, lowered edge and size limits.** The disk is taken away for 2 s at the save of a fill. Mac. EXPLORATORY, mechanics only.

| code | fills | hedged exactly | what happened |
|---|---|---|---|
| old | 8 | 7 | one fill never hedged (Bybit +0.4, Binance -0.2), no kill switch; both price feeds stopped and did not come back; the run had to be interrupted |
| new, v1_20 | 26 | 26 | 2 hedges waited, the journal was back after 2.1 s, all checks pass |
| new, `fill_one_save` off | 22 | 22 | 1 hedge waited, back after 2.1 s, all checks pass |

With the disk away for 8 s at a fixed time (no fill in it): the old process ended with the error; the new one went on, 17 of 17 hedged. The price feeds stayed connected in all three new runs. The numbers of fills differ because these runs use the real clock.

**Gates (frozen copy of this code):** 83 targeted test files, 2,869 passed, 0 failed (212 skipped, 13 expected failures). v1_18 3-hour identity 26 of 26; it keeps no journal, so it shows only that nothing else moved. G0: after the commit, before the push. Not run: the full suite, G1, G3, Tokyo, any paper or testnet session.

## Known limits

- Rows that wait are in memory only: a process that dies meanwhile loses them. A restart then takes the fills from the venues' account (tested).
- A session does not start on a journal it can't write: it stops with the disk's error, nothing sent and nothing lost, and the next start works (tested). Kept on purpose.
- The recorder and the financing journal write their own files. Their errors are not covered here.
- A profile without `oms.unsent_orders_final` (v1_21, v1_22) still stops quoting if an opening quote is refused before its send, for this reason as for any other.

## Added in this order

- New source files: none. New classes in the source: none.
- New functions in `oms.py`: `_journal_failed` (alarm and state), `journal_ready` (try again, or not yet), `_one_save` (rows in one step, a failure contained), `_send_owed_cancels`, `save_stop` (one door for the three kinds of stop).
- New in `plan_store.py`: `waiting` and `_held_stops` (two attributes). New reject label: `journal_save_failed`, retry allowed.
- No new setting. `JOURNAL_RETRY_NS` is a constant.
- New tests in `test_private_stream.py`: 11; changed: 2 there, 2 in `test_phase3.py`, 2 stand-ins in `test_restart_resilience.py`.
- This results file. The run wrapper is not in the repository.
