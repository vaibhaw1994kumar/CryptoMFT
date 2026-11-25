# K1: OKX market data (built 25 Nov; K3 trading stays OFF)

Owner, 25 Nov: "then you can start with K1". This is **market data only**: no keys, no orders, no OKX account. Everything is tested on fake websockets and fixtures. **No live OKX connection has been made**, and no recorded OKX data has been read yet (it arrives tomorrow).

## Where the facts came from
OKX's v5 API docs, read on 25 Nov from `my.okx.com/docs-v5/en/`: the order book channel, the trades channel, "Get instruments" and the connection notes. The `www.okx.com` copy could not be fetched. **Two of the docs' facts change K1_PLAN.md:**

1. **The book checksum is deprecated.** The docs say: "its value is fixed to 0 and must no longer be used". **No CRC32 validator was built.** The adapter never passes a checksum to the book, so the book's checksum hook is not used for OKX. Continuity is `seqId`/`prevSeqId` only.
2. **A sequence reset is a legal continuation in the docs.** After maintenance, an update may carry `seqId` lower than `prevSeqId`, with `prevSeqId` still equal to the last `seqId`, and "subsequent messages will follow the regular sequencing rule". K1 **resyncs** on a reset instead, which is the conservative choice. **Owner decision:** keep the resync, or follow the docs and continue (one line in `orderbook.py`).

Smaller facts from the docs:
- Port 8443 is being retired ("Please migrate to port 443"), so the default is `wss://ws.okx.com/ws/v5/public`.
- The connection closes after 30 s with no data, and the keepalive is the text `ping` answered by the text `pong`.
- `books` sends 400 levels, then increments every 100 ms. The tick-by-tick channels `books-l2-tbt` and `books50-l2-tbt` need VIP4 or above.
- An idle book gets an empty update with `prevSeqId == seqId` about every 60 s.
- For SWAP, book and trade sizes are **contracts**. Linear `ctVal` is in the base asset.

## What was built (all in existing modules; no new source file)
| Piece | File | What it does |
|---|---|---|
| Book normalizer | `adapters.py` `normalize_okx_books` | Turns `books`/`books5` into a core BOOK_SNAPSHOT/BOOK_DELTA: price strings are kept, sizes are in the base asset, the sequence is `seqId`, and `native` carries `prevSeqId`. It refuses more than one data item, other channels, and unknown actions. |
| Contract conversion | `adapters.py` `okx_contracts_to_base` | The **one** place contracts become base (`size x ctVal`). A ctVal of 1 keeps the venue's string. The book, trade and instrument code all call it. |
| Sequence rule | `orderbook.py` `_apply_okx_delta` (**venue OKX only**) | `prevSeqId == last seqId` applies. The keepalive changes nothing. A gap, a reset, or a repeated seqId carrying levels sets GAP_DETECTED, and the live loop then resyncs from a new subscription snapshot. The rule runs **before** the generic "sequence <= last is out of order" drop, which would otherwise ignore a reset and leave the book VALID but frozen. Binance and Bybit events never reach it. |
| Trades | `market_data_output.py` `normalize_okx_trades` | Turns `trades` into TradeEvents, with sizes in the base asset. One OKX message may aggregate the matches of one taker order at one price (`count`); it is kept as one trade. |
| Instrument row | `contract_master.py` `normalize_okx`, `okx_base_units` | A contract-master row from the public instruments item (`tickSz`, `lotSz`, `minSz`, `ctVal`, `ctType`, `state`, ...), with base-unit step and minimum taken through the one conversion. Inverse contracts are refused. **Fees are not on the public endpoint** and need the account, so they are left empty and labelled. `dump_contract_master` does not fetch OKX, so no existing run fetches anything new. |
| Live connection | `live_feed.py` | `venues` may include `OKX`, as market data only: it needs an instrument row, not a strategy venue. There are separate book and trade connections, each subscribing and sending the text ping (`okx_ping_seconds` 20, refused at 30 or more). The text `pong` counts as liveness and is not parsed or recorded. A subscribe error raises SubscriptionRejected, so it cannot look like silence. The exchange time is read inside `data[0]`. Every venue branch is explicit, so an unknown venue raises instead of falling into Bybit code. |
| Refusals | `LiveFeedSettings.validate` | OKX is refused: without `okx_contract_value`; on any host outside {ws, wseea, wsus}.okx.com, a non-wss scheme, or a path other than `/ws/v5/public`; with a REST cross-check (none exists for OKX); with derivative streams (none for OKX); and with spot and a ctVal other than 1. |

**Off by default:** `venues` defaults to BINANCE and BYBIT, so nothing changes unless a config lists OKX.

## Tests (fakes and fixtures; no network)
- `test_orderbook.py` `OkxSequenceRuleTests` (7): a jump in seqId applies; keepalive; gap; reset; a repeated seqId with levels; an update buffered before the snapshot; Binance unaffected by a `prevSeqId` key.
- `test_adapters_pipeline.py` `OkxAdapterTests` (4): the documented snapshot shape; contracts to base; update and refusals; trades.
- `test_contract_master.py` `OkxInstrumentRowTests` (2): the row and base units; inverse refused.
- `test_live_feed.py` `OkxLiveFeedTests` (2) and `OkxSettingsTests` (1, 8 subtests). The first runs the service end to end: subscribe frames, snapshot, pong, update, keepalive and a trade, then the recorder round trip with `verify_wire_file`. Then a subscription error, and the settings refusals.
- **The fixture values (ctVal 0.1, tick 0.01, lot 0.01, BTC-USDT spot) are test values, not OKX facts.**

## NOT verified, until recorded data or a live connection
- the real field formats and string forms;
- whether a SOL-USDT-SWAP push ever carries more than one data item (refused today);
- the reset behaviour in practice;
- message rates;
- latency from the production host.

**OKX has no server-time probe** (`time_integrity.SERVER_TIME_URLS` holds Binance and Bybit only), so an OKX exchange-to-receive delay is **not clock-corrected**.

## Owner decisions
1. Reset policy: resync (built) or continue (the docs). **DECIDED 25 Nov: KEEP the resync.** Source: the owner's "it has my yes, close these open cases" in the coordinator's chat (relayed); the coordinator picked the recommended option. `orderbook.py` is unchanged. No reset was seen in the 70 minutes of live data (`k1_okx_live_check/RESULTS_25NOV.md`).
2. How `ctVal` enters a live run. Today the caller passes `okx_contract_value` from an instruments row. Nothing fetches it at start-up, so nothing is typed in by the code, but nothing checks it either.
3. Which book channel: `books` (400 levels every 100 ms, public) is built. `books5` is read by the adapter but not wired.
4. A server-time probe for OKX, if OKX delays are to feed the feed-health rule.

## Gates
One gate set with D4 and C1 (`gates_d4_c1_k1/`): G1 93 unchanged (4,258 passed), G3 14/14, v1_18 3-hour switch-off identity 26/26, G0 31/31. Not committed.
