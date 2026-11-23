# Follow-up to the T3/T6/T8 drills, items 1 and 2 (report only; owner order 23 Nov)

Read from the code at core 5499f30 / outer 997168a; the residual value checked at run time. Nothing built for these two items.

## 1. Late fill after a breaker trip

**a. The owner is right; my note 4 was wrong.**
- Every hedge chain opens with the residual policy's age limit: `oms.py:4250-4253` (`_hedge_open_chain`: `max_residual_age_s=self.residual_policy.max_residual_age_ns / 1e9`).
- For v1_18 that is 5 s: `config.py:314-315` (`oms.residual.max_residual_age_ms`, default 5,000 when the profile does not set it; the OMS fallback is the same, `oms.py:293-296`); checked at run time on the v1_18 config: 5,000,000,000 ns.
- `_fill_triggered_settle` (`oms.py:4946-4962`) escalates any open chain past it (`oms.py:4957`), a HELD one included (the held dispatch is retried first, then the age test), and then moves it to UNWINDING once no child is in an unknown state.
- My note looked only at `HedgePolicy` (which has no age field) and at the breaker's first-step escalation (`session.py:1090`). It was wrong to say a late-fill chain is never escalated: the residual clock does it, 5 s after the chain opens.

**b. What drives `_fill_triggered_settle` in a live session after a trip.**
- It runs only from `_hedge_progress_all` (`oms.py:4936`). That is called by:
  - `OMS.advance_time` (`oms.py:2564`, `2570`);
  - `on_book_update` (`2580`);
  - `on_trade` (`2588`);
  - `escalate_open_chains` (`1272`).
- `advance_time` steps to the breach time exactly, because `_hedge_timer_candidates` (`oms.py:4929-4933`) puts each open chain's age deadline on the timer list.
- The live session calls:
  - `advance_time` and `on_book_update` on every book event (`session.py:544`, `555`);
  - `advance_time` and `on_trade` on every trade (`session.py:733-734`);
  - `session.tick` (`session.py:1753-1755`, which also runs the breaker step).
- The paper/testnet runner calls `tick`:
  - before every event (`paper_live.py:377-378`);
  - from a ticker task every 0.05 s (`paper_live.py:513-517`, `tick_seconds` default `paper_live.py:86`).
- So after a trip it is driven both by every market event and by a 50 ms timer.
- What can stop it:
  - **(i)** the re-entry guard: it returns at once while `_hedge_dispatching` or `_hedge_finalizing` is set (`oms.py:4937`). Both are set and cleared in `try/finally` within one call, so this only defers it to the next event or tick.
  - **(ii)** shutdown: the ticker loop ends with `stop_event`.
  - **(iii)** a stalled event loop. The testnet adapters make SYNCHRONOUS REST calls inside the loop (`sdk.py` `TestnetVenueAdapter.handle` / `query_order`), so every venue call delays the next tick by its round trip. Tokyo testnet: Binance about 80-100 ms, Bybit about 110-280 ms (`option_iii/DRILL_RESULTS_23NOV.md`). Read from the code, not measured as loop stalls.
- Nothing in the trip path stops it. The trip blocks new signals (`breaker.allow_signal`, `session.py:624`), not the OMS timers. This is read from the code; the fake-venue test of 1c will show it.

**c. The fake-venue test:** NOT BUILT, as ordered (after the owner's reply). The plan:
- `test_fill_triggered`-style fixture with a session breaker: trip, then a maker fill with a stale hedge book (`max_book_age_ns` set).
- Expect: the chain opens, the hedge is held, ESCALATED at 5 s on `session.tick`, an unwind on the maker venue, and an end flat or `UNWIND_EXHAUSTED_ALARM` with the exposure stated.

**d. Why T6 run 2 showed 40 s with no action.** The drill, not the platform:
- The drill drove the OMS by hand with `oms.check_order_deadlines` only. That function does not call `_hedge_progress_all`.
- It applied the REST books straight into `session.books` without `oms.on_book_update`.
- It never called `oms.advance_time` or `session.tick`.
- So neither the residual clock nor the held-hedge retry ever ran. A live session would have run them on every event and every 50 ms, and escalated the held chain 5 s after the fill.
- The breaker's own one-time escalation found nothing. Most likely it had tripped on gateway-down before the fill, because the drill did not feed heartbeats in that run. The trip cause was not recorded in run 2, so this part is inferred.
- The fix for the rerun: drive with `session.tick(now)` (the live session's own timer path) instead of `check_order_deadlines` plus a hand-run breaker step. Not done until the owner replies.

## 2. How a live session learns of fills

**a. Nothing feeds `OMS.ingest_private_stream_update`** (`oms.py:3347`). There is no caller anywhere in `src/` (core or `new_backtest`).
- No private websocket client exists. `testnet.py` and `sdk.py` have REST only; `live_feed.py` is the PUBLIC book and trade service.
- Mainnet: there is no mainnet ORDER path at all. `ExecutionMode` stops at `VENUE_TESTNET` (`session.py:47-50`), the transports refuse non-testnet hosts (`testnet.py:56`), and the mainnet hosts in the core serve public data only. The planned mainnet path would use the same OMS, so it has the same gap until a private stream is built.

**b. How a fill on a resting quote is detected today (testnet), and the worst case.**
- The REST submit reply reports what the venue did AT the submit, so an immediate (taker) fill is seen at once (the hedge IOC in T3/T8).
- A resting GTC quote is NOT queried periodically: `check_order_deadlines` drops a resting GTC order from the deadline list unless it is marked for a re-query (`oms.py:2459-2465`).
- Its fill becomes known only when something touches the order:
  - (1) quote validity withdraws it (`arb.quote_withdraw`, on book updates) or the S0 repricing amends it. The venue answers "cancel target is not open" / "replace target is not open", the OMS records `CANCEL_REJECTED_ORDER_REQUERIED` and queries at once (`oms.py:2217`, `2235`), and the query shows FILLED and starts the hedge;
  - (2) the maker order lifetime: v1_18 `arb.maker_max_age_s` 15 s, set on the live session by `session_replay.py:1577-1578`, expiry in `oms.py:2537-2547`, then the same cancel, rejected, query sequence;
  - (3) a restart reconciliation.
- **Worst case from the venue's fill to our hedge decision ≈ the quote's remaining lifetime (up to 15 s) + one cancel round trip + one query round trip + up to one 50 ms tick.** That is about 15.4 s on Bybit testnet from Tokyo, with an unhedged position for that whole time.
- The usual case is shorter, when validity or repricing touches the quote sooner, but nothing bounds it below the lifetime.
- **The simulator does not have this delay.** The fill is delivered to the OMS when the queue model fills it. So backtests and paper runs assume a hedge seconds earlier than a live session would send it.
- My drills polled the maker every 0.5 s by hand (`drive`), which a live session does not do. **The T3/T8 timings are therefore faster than a live session's.**

**c. What T5 needs to be runnable.**
- A private stream per venue, feeding `ingest_private_stream_update`:
  - Bybit v5 private websocket, `order` and `execution` topics;
  - Binance USD-M user data stream, a listenKey with keepalive, `ORDER_TRADE_UPDATE`.
- Mapped through `venue_semantics_perp.map_stream_update`, which exists and is tested.
- Fills de-duplicated between the stream and the REST replies (the OMS books cumulative quantity once per delta; this needs checking with two sources).
- On a disconnect: the venue marked degraded, and every live order owed a query on reconnect, with fills that arrived in the gap booked once.
- Then T5 can cut that stream on testnet. Until then T5 stays NOT RUN (nothing to cut).
- This is new code in the live path (core), so the owner decides it. It would also remove the 15 s worst case of 2b.
