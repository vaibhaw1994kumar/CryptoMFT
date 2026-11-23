# Private order streams: build results (owner 23 Nov: "yes, build the private streams")

Built with fake venues and fake websockets only. No key was used, no testnet or mainnet connection was made, nothing was committed, pushed or sent to the VM.
Committed locally on the owner's word (24 Nov): core d5fb446, on top of items 3 and 4 (core 84c5dd6); outer: see the outer commit of the same day. Not pushed. The committed `private_stream.py` differs from the gated snapshot by one docstring line (the "one place" note), and `docs/order_api.md` by one line, both added after G1.

## What was built

| File | Change |
|---|---|
| `src/crypto_stat_arb/private_stream.py` (core, NEW) | Parsers (Bybit v5 `order.linear` + `execution.linear`; Binance USD-M `ORDER_TRADE_UPDATE`, `listenKeyExpired`), `PrivateStreamRouter` (dedupe, doorbell, gap rule, new-risk block, aggregates), async clients `BybitPrivateStream` (auth, subscribe, ping 20 s / pong 10 s) and `BinancePrivateStream` (listenKey POST, PUT keepalive every 30 min). Testnet hosts only (`check_stream_url`; a mainnet host raises before any connection). |
| `src/crypto_stat_arb/oms.py` (core) | `apply_private_stream_update` (the reducer, then the same follow-up as a venue query's answer) and `owe_venue_query` (an immediate query, not counted as an unknown-state order). Nothing else. |
| `src/crypto_stat_arb/session.py` (core) | `private_stream = None`; `attach_private_stream` (VENUE_TESTNET only); `on_private_stream_message` (OMS timers first, then the message, then closed plans and quote callbacks); `private_stream_up` / `private_stream_down`; `tick` closes a gap; new-risk block in `_dispatch` and `_quote_new_risk_block` (`NEW_RISK_HELD_PRIVATE_STREAM`, stop reason `private_stream`). Every new line is skipped while `private_stream` is None. |
| `src/crypto_stat_arb/paper_live.py` (core) | `private_streams=None` argument; with clients: the router is attached, messages are held until the restart reconciliation, one task per venue on the session's event loop, `private_streams` aggregates in the summary. None: nothing is built. |
| `tests/test_private_stream.py` (outer, NEW) | 23 tests (below). |
| `docs/strategy_contract.md` (outer) | The switch row (a paragraph before "Late maker fill after a kill"). |

The switch is a SESSION argument, not a profile key: v1_18 is pinned (no edit) and `venue_testnet` refuses overrides. Nothing attaches it today: the CLI does not pass it, and the drill script does not attach it yet.

## Rules as built

- **Dedupe.** `update_id = stable_id("private-stream", venue, order id, native status, reason, cumulative, venue time)`: an exact repeat is suppressed by the reducer. The order's fill is the largest cumulative over every source; the ledger books only the delta. So a fill reported by the stream and by REST is booked once (either order), and a late, lower cumulative never lowers it. The stream carries no fee (the query path carries none either); the maker flag comes from Binance `m` and Bybit's `execution` topic, else the post-only inference as today.
- **Doorbell** (not applied; the order is owed an immediate REST query, and the tested query path decides): an order of an amend lineage (the venue keeps the root client id, whose cumulative spans the old and the new order), an unmapped status, a cumulative outside 0..quantity, any update the reducer refuses (for a closed plan: on record with an alarm, nothing to query). A client id that no OMS order has is counted and never ingested (the reducer would trip the kill switch on it).
- **Gap.** DOWN until the venue accepts the login and the subscription (Binance has no acknowledgement: the socket on a fresh listenKey). Any drop is DOWN; new risk touching that venue is refused (hedges, unwinds and cancels never). On reconnect every live order on the venue is owed a query; GAP until each has answered, then UP. Fills made in the gap arrive through those queries' cumulative quantities, booked once.
- **Hold.** Messages that arrive before the restart reconciliation are kept in arrival order and applied after it.

## Tests (fake venues, fake websockets)

`tests/test_private_stream.py`: 23 passed. Covered:
- **Dedupe:** stream then REST, REST then stream, a late lower cumulative, an exact repeat, and a new fill on a closed plan (caught, alarm, not raised).
- **Labels:** the maker flag from Bybit's execution topic, and a PostOnly refusal classified.
- **Doorbell:** an unknown client id (no kill switch), an unmapped status, a cumulative out of range, and an amend lineage.
- **Gap:** a fill during a disconnect, booked once, with the block lifted only after the owed query answers; an unanswered query keeps the gap open; hold then release.
- **Session hooks:** attach refused outside VENUE_TESTNET, the new-risk block with its reason, and the timers running first.
- **Async clients (fake websockets):**
  - Bybit: login, subscribe, reconnect, auth refusal, and a missing pong. This found and fixed a real bug: every ping reset the pong clock.
  - Binance: listenKey, keepalive and expiry.
  - The secret, key and listenKey never appear in any reported text.
  - Mainnet hosts are refused.

## Gates (owner run rule of 24 Nov applied)

Which files are on the replay's trading path:
- `session.py`: on the path (`tick`, `_dispatch`, `_quote_new_risk_block` each gained a check that is skipped while `private_stream` is None).
- `oms.py`: on the path as a file (two new methods that no replay calls).
- `paper_live.py`, `private_stream.py`: live only, not on the replay path.

So identity was run, over 3 hours (rule 5: nothing touches closes, funding or end of day).

| Gate | Result |
|---|---|
| G1 full suite (working tree) | Unchanged against the 93 baseline, no new failures (`g1_compare.txt`).<br>The `out/queue_v2/slices_mar2024` folder had been removed by someone between 20:19 and 22:58 on 23 Nov, so 127 tests skipped in that run.<br>On the owner's word the slices were rebuilt for 2024-03-01 and 2024-03-11 with the original `out/queue_v2/make_slices.py` (121 MB). The 10 test files that need them then gave 314 passed. |
| G3 v1_9 identity | 14/14 EQUAL (`runs/compare_G3.json`) |
| v1_18 switch-off identity, 3 h of 29 Oct | 26/26 EQUAL against `phase3_build/batch4/runs/v118_off_3h` (`runs/compare_v118_off_3h_vs_batch4.json`). The reference predates the item 3 and 4 commit; those were shown inert on the full day in `followup_23nov`. |
| G0 pins | 31/31 PASS (`g0_hashes.txt`) |

Runs skipped under the rule:
- the v1_18 full-day identity: started, STOPPED by the owner after about 2 minutes, then not needed (rule 5);
- G5 legacy baselines;
- rule-on against rule-off economics (rule 6);
- a G1 rerun after the later doc and comment-only edits (`docs/order_api.md`, the `private_stream.py` docstring; rule 3).

## Not verified

- No testnet run: the stream host names, Bybit's auth payload and acknowledgement shapes, the real message field names, whether the venues keep the client id across an amend in the stream, the order between a stream message and the REST reply of the same order, reconnect behaviour, and the latency gain (target: fill to hedge decision under 1 s, against up to about 15.4 s today) are all UNVERIFIED. A run (T5 or a latency check) needs the owner's yes in chat.
- The drill script (`scripts/testnet_amend_drill.py`) does not attach the streams yet; a T5 run needs that small addition first.
- Fees: a fill first seen on the stream is priced at the account's rate, as on the query path; the venue's own fee for a resting quote's fill is still not read (unchanged from today).
- G5 (legacy baselines) not run.
