# Testnet on the Tokyo VM, 24 Nov 2026: T6 rerun and the private-stream check (owner's yes in chat)

The run started on 24 Nov (VM clock 23 Nov, about 21:30 UTC).
- **Code** (in `~/cmft2`):
  - outer 057a8f6 and core d5fb446;
  - plus the uncommitted drill (`session.tick`, the STREAM step) and the 1c tests, copied by rsync.
  - The 9 key files matched the Mac byte for byte, and the 132 offline tests passed on the VM.
- **Keys:** read from the VM's `~/.cmft_testnet.env`. Testnet hosts only.
- **Profile:** v1_18 rules (the FILL_TRIGGERED session rules from `live_paper_setup`). Size: the venue minimums, 0.1 SOL on Bybit.
- **Totals:** 9 orders sent in all (T6 3, STREAM 6), within the drill budget.
- **Both accounts flat before and after. The drill's own cleanup was not needed.**
- Aggregates only: no order ids, no raw responses. Report: `testnet_stream_drill.json`.

## STREAM: PASS

| Check | Result |
|---|---|
| Hosts | Bybit `stream-testnet.bybit.com/v5/private`: auth and subscribe accepted.<br>Binance `stream.binancefuture.com/ws/<listenKey>` came up on the first try; `fstream` was not needed. |
| Field names | The documented ones, as the parsers assume:<br>Bybit `orderLinkId`, `orderStatus`, `cumExecQty`, `avgPrice`, `updatedTime`, `rejectReason`, `timeInForce`; execution `isMaker`, `execFee`.<br>Binance `c`, `X`, `z`, `ap`, `l`, `m`, `f`, `T`.<br>The full lists are in the report. |
| Fill detection | The real Bybit maker fill was first seen on the **stream** (source PRIVATE_STREAM); the drill did not poll the maker. |
| Fill to hedge | Venue fill to stream arrival: **7.4 ms**. Arrival to hedge send: **4.4 ms**. Venue fill to hedge send: **11.8 ms**.<br>Before this, it was up to about 15 s.<br>The venue stamp is compared with the VM clock, offset not removed. One sample. |
| Client id across an amend | Bybit kept the **root** client id. After the amend, 1 stream row (`New`) came under the root id and none under another id. The router did not apply it and owed a query (the doorbell), as designed. Binance was not amended in this run. |
| T5 | The Bybit stream was cut with a quote resting. Then:<br>DOWN, new risk blocked;<br>reconnect (backoff 1 s);<br>the owed query answered, gap closed, UP. |
| Unknown client ids | 0 |

## T6: the drill's check says FAIL; the platform did what item 1 says

What happened, on a real Bybit maker fill with the Binance book held stale (the drill's override):
1. The hedge was **HELD** (`hedge_book_stale`).
2. It was **ESCALATED** by the residual clock, which the session's own tick drives. This is the item 1d fix: in run 2 the drill never ran the timers.
3. It was **UNWOUND**: the first unwind, on Binance, was refused (-2022); the second, on Bybit, FILLED.
4. Net 0 at the venues, with no cleanup.

The FAIL is in the checks. They expect the circuit breaker to trip (`net_exposure_s` 5). The residual clock (5 s) closed the exposure first, so the breaker never needed to act. Writing the T6 check as "the exposure is closed within the bound, by the residual clock or the breaker" would pass. That needs the owner's word, because it changes what T6 asks.

## Findings (reported, nothing changed)
1. **An IOC hedge that found nothing at the venue is not retried.**
   - The Binance testnet transport reports a submit-time IOC expiry as REJECTED "expired without fill".
   - `classify_reject` does not know that text, so it is UNCLASSIFIED, not retryable, and the chain went straight to the unwind.
   - The venue table has `ioc_unfilled` as retryable.
   - This happened in the STREAM fill (hedge IOC SELL capped, no fill on testnet).
   - A one-line mapping would fix it; the owner decides.
2. **The drill sessions run the reference reduce-only rule.**
   - Both runs sent a reduce-only unwind on Binance first (refused, -2022).
   - `close_reservation` (v1_18: true) is set by the strategy shim, which the drill session does not build. So the drill ran the reference behaviour, not v1_18's.
   - A live v1_18 session would not send that order (item 3, core 84c5dd6).
3. **Late messages for a closed plan raise alarms.**
   - 2 stream messages were refused by the reducer (`query_owed_reducer_refused` 2), probably a venue end state that differs from the REST reply's after the plan closed (for example a REST "REJECTED expired" against a stream EXPIRED, which maps to CANCELLED).
   - Each is recorded with an alarm on a closed plan. Harmless to the position, but alarm noise; not traced to rows (aggregates only).
4. **The fee path is simpler than planned.** Bybit's `order.linear` rows carry `cumExecFee` (cumulative), so the fee can come from the order topic. The execution topic is not needed for it.

## Still unverified
- The order of Bybit's order and execution topics: the execution rows carry no cumulative, so the drill did not order them.
- Stream against REST for the hedge: the hedge did not fill.
- Binance listenKey keepalive: the run was shorter than 30 minutes.
- A Binance amend.
- A fill during a stream cut.
- More than one latency sample.
