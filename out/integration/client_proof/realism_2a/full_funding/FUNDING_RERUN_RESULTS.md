# Sprint 2a realism runs WITH settled funding (4 Dec 2026)

**Status:** EXPLORATORY.
- **Profile:** v1_19, size 1 SOL.
- **Data:** rec3v, 2 Dec 19:32 to 3 Dec 17:57 UTC, BINANCE + BYBIT.
- **Fees:** the v1_19 presets.
- **Funding:** the 3 Dec funding download (0749c52), Binance 4 and Bybit 5 settlements.

**The runs:**
- **Code:** frozen 3b407bb / 88a9a54, run by wrapper eca583d on the Tokyo VM in `~/client_proof/realism_2a/full_funding/runs`, launched 09:46 UTC and finished 14:41 UTC on 4 Dec. All four exited 0.
- **Owner:** "Yes, rerun them".

**Summary:** `realism_summary.json`, from `summarise_realism.py` run on the VM. Aggregates only.

| Run | Economics gate | Funding | Equity without funding (59c6056) | Equity with funding | Funding effect | Funding by venue (Binance / Bybit) | Decisions changed? |
|---|---|---|---|---|---|---|---|
| base | decision PASS, reconciliation RECONCILED | COMPLETE | 0.03311822 | 0.02751647 | −0.00560 | −0.02333 / +0.01773 | **no** |
| cancel_only | PASS, RECONCILED | COMPLETE | 0.03259150 | 0.03053459 | −0.00206 | −0.01432 / +0.01226 | **no** |
| equal_only | PASS, RECONCILED | COMPLETE | 0.03311822 | 0.02751647 | −0.00560 | −0.02333 / +0.01773 | **no** |
| both | PASS, RECONCILED | COMPLETE | 0.03259150 | 0.03053459 | −0.00206 | −0.01432 / +0.01226 | **no** |

Equity is USDT at book mids.

**How "no decision changed" was checked** (compare_sessions and a field-level diff against the no-funding run with the same switches):
- `session_orders.jsonl` and `session_signals.jsonl` are equal.
- Fills, decision events and safety events have the same row counts and kinds.
- Only two fields differ:
  - `ledger_event_id`, shifted by the funding ledger entries;
  - `liquidation_buffer` (34–72 safety rows), the margin now counting funding.
- equal_only matches base and both matches cancel_only, as in the no-funding runs.

**Not covered:**
- Borrow: NOT_CONFIGURED.
- One day only, so no standard error.
- Funding is the settled rate, applied to the simulated positions.

Commit only on the owner's yes.
