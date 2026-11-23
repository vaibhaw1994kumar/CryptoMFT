# A cancel the venue rejects as "not open" is never sent again (finding, 23 Nov)

Owner's question (23 Nov): arb quote withdrawals go through the same core cancel path; a withdrawal sent in the first milliseconds after placing could be lost, and the quote could stay up and fill after the arb thought it had pulled it. Checked by reading the code and two experiments on the core OMS (scratchpad run wrappers `e3_cancel_race.py` and `e4_oneshot_cancel_race.py`, built on the `tests/test_oms_amend.py` harness). No code changed.

## What the code does
1. **A withdrawal for an order still in flight or not yet acknowledged is never attempted by the arb.** The strategy offers only `ACKNOWLEDGED` or `PARTIAL` quotes (`_WITHDRAWABLE_STATES`, `strategies/arb_strategy.py:1438`), and `OMS.withdraw_quote` returns False for an order the router still holds (`has_pending_order`). It records nothing; the strategy offers it again at its next evaluation. **Not lost.**
2. **Latent, not reachable from the arb today:**
   - `withdraw_quote` treats `CREATED` as live: it records QUOTE_WITHDRAWN, marks the order cancel-requested and returns True.
   - But `_cancel_working_orders` skips `CREATED` orders and sends nothing (`oms.py:2268`).
   - `urgent_cancel` avoids marking a `CREATED` order; `withdraw_quote` does not.
   - The arb never calls it on a `CREATED` order (point 1). Another caller could.
3. **The real gap: the venue rejects the cancel as "not open" while the order is in fact resting.**
   - This happens when the cancel overtakes the order. Bybit's create reply means only "accepted", so a cancel right after it can get 110001 "order not exists"; on Binance, a cancel on another connection can overtake the order (-2011).
   - The OMS then re-queries (`CANCEL_REJECTED_ORDER_REQUERIED`, `oms.py:2190`), which is correct, but **nothing sends the cancel again**:
     - **E3, arb validity withdrawal:**
       - The cancel was rejected and the re-query 0.5 s later showed the quote resting; the state went back to ACKNOWLEDGED.
       - The strategy offers it again at its next evaluation, but only if the quote is still invalid then.
       - In between, the arb has already recorded QUOTE_WITHDRAWN, counted it and started its 1 s no-requote delay, while the quote is live and can fill (a fill is booked and hedged by the normal path).
     - **E4, the one-shot cancellers (`cancel_open_orders` for the book gate and the kill switch; `activate_kill_switch`):**
       - After the rejected cancel and the re-query, **the quote was still resting at the venue 5 s later**, with the kill switch ACTIVE, and no second cancel was sent.
       - A book-gate cancel happens exactly when the feed is bad, when the arb's validity check does not run.
   - **The simulator never rejects a cancel for an acknowledged order, so no replay can show this.**

4. **Found while building the fix (worse than point 3): a second cancel of the same order never reaches the venue.**
   - `_cancel_working_orders` gives every cancel of an order the same idempotency key (`close-working-cancel` + the order id).
   - The router caches results by that key and suppresses a repeat, returning the FIRST cancel's cached reply (`DUPLICATE_SUPPRESSED`, `execution.py:884`).
   - E3b: after the rejected cancel and the re-query, the arb offered the quote again and `withdraw_quote` returned True, but the venue received no second cancel; the cached REJECTED came back again. So even the arb's own re-offer path loops without effect, and the same holds for an urgent cancel or an S0 reprice cancel that follows an earlier cancel of the same order.

## The fix (owner 23 Nov, "Yes, both"): built, uncommitted, gates in `out/integration/phase3_build/cancel_owed/`
`oms.cancel_owed_resends` (profile key; absent or 0 = today's behaviour byte for byte; OFF in every profile; must be below the timeouts' `max_queries`, 3):
- **Fresh key per attempt:** the first cancel of an order keeps the old key, so a single cancel is byte-identical; each later attempt gets its own key (`_working_cancel_key`).
- **Owed cancel:** a cancel REJECTED while the order is not terminal is recorded as owed (`CANCEL_OWED`). This happens in the one branch every caller's cancel reply goes through (`_ingest_request_callback`): validity, funding window, feed health, S0, book gate, breaker, kill switch.
- **Resend:** when the re-query finds the order resting (ACKNOWLEDGED or PARTIAL) and nothing for it is in the router, the OMS marks it cancel-requested and re-sends (`CANCEL_OWED_RESENT`, attempt n), at most N times. Terminal by any route clears it (`CANCEL_OWED_RESOLVED`). When N is used up and the venue still shows the order: exactly one `CANCEL_OWED_UNRESOLVED` alarm and a counter; the existing max_queries escalation is unchanged.
- **A throttled cancel released later:** its reply now also goes through the cancel-reply branch, so a rejected cancel is not read as the order's own reject (switch on only).
- **`withdraw_quote` on a CREATED order:** returns False and records nothing (unconditional; no current caller reaches it).
- **Not built (owner's decision):** the simulator rule (c) and the arb counting a withdrawal only on the venue's confirmation (d). The key is not in REAL_ORDER_REQUIRED and not in v1_18; both need a new profile version or a re-pin.
- **Tests:** `tests/test_oms_amend.py::CancelOwedResend` (8):
  - off keeps today's behaviour, including the replayed reject;
  - on, the validity withdrawal is re-sent and the quote ends cancelled at the venue (two cancels received);
  - the book gate and the kill switch are re-sent too (E4);
  - a resting PARTIAL order is re-sent;
  - a legitimate reject (filled before the cancel) re-sends nothing and clears the owed cancel;
  - a venue that keeps rejecting gets exactly N resends and then one alarm;
  - a CREATED withdrawal reports nothing;
  - the key's validation and its absence from every profile.

## What a fix would need (the proposal before the build)
- **(a) A cancel intent that the OMS owns:** when a cancel is requested, the order carries "cancel owed" until the venue confirms the order terminal. A re-query that finds the order still live re-sends the cancel itself (bounded retries, a backoff, an alarm after N), for EVERY caller (validity, funding window, feed health, book gate, breaker, kill switch). It belongs in core `oms.py` (`_ingest_request_callback` and `check_order_deadlines`), extending the existing re-query; no new file.
- **(b) The CREATED case:** make `withdraw_quote` treat a `CREATED` order like `urgent_cancel` does (cancel it in the router before it is sent, or refuse), so it can never report success with nothing sent.
- **(c) A simulator rule, behind an OFF-by-default switch:** a cancel that reaches the simulated venue within an ASSUMED window of the order's own arrival is rejected "not open". That gives the fix a replay test.
- **(d) Optional, a behaviour change for the owner:** the arb counts a quote as withdrawn (and starts its no-requote delay) only on the venue's cancel confirmation, not on the request.
- Tests: E3 and E4 as unit tests (fake venue), plus the testnet T5-style check once a drill can run.
