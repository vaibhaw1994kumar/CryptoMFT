# OKX mark / index / funding (2 Dec work order): report

Built on 2–3 Dec 2026 by the Part C session, at the coordinator's request (the owner: "run the build ... on any of the parallel idle session").

Everything was tested with **mocked frames and mocked HTTP only**. There was no OKX connection, no download, no VM action, no keys and no orders. The VM recorders were not touched.

## What was built (extends existing modules; no new source file)

| Item | Where | What |
|---|---|---|
| OKX derivatives stream | core `derivatives.py` | `OkxDerivativeMerger`, `okx_index_inst_id`, `OKX_DERIVATIVE_CHANNELS` |
| Feed connection and switch | core `live_feed.py` | the switch and the OKX connection (detail below) |
| Settled funding history | core `funding_history.py` | `fetch_okx` (detail below) |
| CLI | core `cli.py` | `cli funding-history --venue OKX --symbol SOL-USDT-SWAP ...` |
| Tests | outer `tests/test_perpetual_path.py`, `tests/test_live_feed.py` | 14 new tests (detail below) |

**The stream (`derivatives.py`).** `OkxDerivativeMerger` merges three OKX public channels into the same canonical `DerivativeTicker` rows that Binance and Bybit write to `derivatives.jsonl`:
- `mark-price` (`markPx`) on the SWAP instId;
- `funding-rate` (`fundingRate`, `fundingTime`, `nextFundingTime`) on the SWAP instId;
- `index-tickers` (`idxPx`) on the index instId, which is the SWAP id without `-SWAP`, so SOL-USDT.

How the rows are built:
- Each pushed row yields one ticker carrying the merged state, flagged `CHANNEL_<name>` and, when it carries values from the other channels, `MERGED_CHANNELS`.
- The ticker's fields: `next_funding_ts_ns = fundingTime`, the settlement the rate applies to; `funding_interval_hours = (nextFundingTime − fundingTime) / 1 h`.
- Nothing is emitted until a mark or a funding rate is known. An index-only first frame is kept as a control frame.

**The switch and connection (`live_feed.py`).**
- **Switch:** `okx_derivatives` (default **False**) and `okx_derivative_channels` (default all three).
- **With the switch off,** derivative streams with OKX listed stay refused, as before; only the message is reworded.
- **With the switch on,** it needs `derivative_streams_enabled`, OKX in `venues`, `okx_market` linear, and the mainnet public host. The demo host is refused because nothing shows it carries these channels.
- **Connection:** one more OKX public connection subscribes the chosen channels. It has the text ping and pong, and the merger resets on every reconnect. A rejected subscription reconnects and is counted.
- **Binance and Bybit:** their branches are now explicit, and their adapter strings are unchanged.

**The funding history (`funding_history.py`).** `fetch_okx` reads `GET /api/v5/public/funding-rate-history` and writes the same rate-records JSONL that `funding.rates_path` / `FundingRateBook.load_jsonl` reads.
- **Rate:** the booked `rate` is **`realizedRate`**, the rate actually settled. `fundingRate` is kept as `requested_rate`. A row without a realised rate is skipped and counted, never booked.
- **Paging:** backwards with `after`. Rows are sorted here, so either order works, and a cursor that doesn't move stops the pager.
- **Mark:** the open of the 1-minute candle from `history-mark-price-candles` that opens at the settlement.
- **Host:** `www.okx.com` was added to the public-host allow-list.

**The tests.** 14 new tests:
- the merger: merging, the index-first case, several rows per frame, a wrong instrument or channel, reset;
- the service's frame path: pong, ack, pending frame, tickers, trace;
- one connection with the three-channel subscribe;
- a rejection that reconnects;
- the switch's refusals;
- funding history: paging, range, realised versus requested rate, a missing realised rate, a cursor that doesn't move, an error code, and loading into `FundingRateBook` with snapping to the 8 h schedule.

**Default unchanged.** With the switch off, every existing configuration behaves as before. The v1_18 3-hour identity below is equal.

## Gates

Run on a frozen copy: outer HEAD + core HEAD + this batch's 4 core files, plus the working tree's `profiles/` and `config/`. The build session's uncommitted `config.py` and `simulation/queue_adapter.py` are **excluded**.

| Gate | Result |
|---|---|
| Targeted tests: `test_perpetual_path`, `test_live_feed`, `test_funding_term`, `test_funding_settler`, `test_capabilities`, `test_adapters_pipeline` | **115 passed**, 0 failed (`tests_after_build.log`). Before the build: 14 failed, all new, as expected (`tests_before_build.log`). |
| v1_18 3-hour identity against `identity_baselines_28nov/v118_off_3h` | **equal, 26/26 files** (`gates/runs/compare.log`) |
| G0 | **PASS 31/31** (`gates/g0_hashes.txt`) |
| G1, G3 | not run (the owner's current gate rule) |

The first gate run failed to start the identity replay because the frozen copy had no `profiles/` folder. It was rerun after copying `profiles/` and `config/` in. That was a test-setup error, not a code fault.

## NOT verified: needs the owner's yes for a live check

OKX's v5 docs could not be read from here: the fetch failed, and the in-app browser could not open okx.com. Shapes and names follow **ccxt's OKX source code** (read 2 Dec) and memory. Each item below is unverified:

1. **Channel URL.** All three channels are on `/ws/v5/public`, not `/business`; ccxt routes them to public.
2. **Index instId.** `index-tickers` takes the **index** instId (`SOL-USDT`), not the swap. ccxt didn't show it. If OKX refuses it, the whole subscribe is rejected and the connection reconnects forever. The recorder can then drop `index-tickers` from `okx_derivative_channels` without a code change.
3. **Push cadence** of each channel: unknown. The 20 s pongs also keep `derivative_stale_seconds` from firing, so a silent data channel would look alive. This is reported, not fixed.
4. **Field meaning.** `fundingTime` is the upcoming settlement and `nextFundingTime` the one after; this is from a ccxt summary. Whether `nextFundingRate` is still populated is unknown; it isn't used.
5. **Funding-history REST:**
   - the `limit` maximum (100 is used; ccxt pages at 400);
   - the row order (the pager works either way);
   - the `after` direction (rows earlier than the cursor);
   - how far back history goes;
   - the rate limit.
6. **Settlement mark:**
   - whether `/api/v5/market/history-mark-price-candles` covers recent settlements;
   - the row format `[ts, o, h, l, c, …]`;
   - the `after = ts + 1` trick for picking the candle that opens at the settlement.

   With no candle, a record has no mark (`FUNDING_MARK_MISSING` downstream). There is one call per settlement: about 270 for 3 months, against an unknown rate limit.
7. **The demo host** is refused rather than guessed.

**Proposed live check (needs the owner's yes; the coordinator asks):**
- a 5-minute public-only connection with the three channels, to confirm the ack, the frame shapes and the cadence;
- one funding-history call and one mark-candle call;
- no keys and no orders.

## Not checked

- Replaying a recording that carries OKX derivatives. The replay passes each ticker to `session.on_derivative`, which stores the mark per venue. Whether every strategy hook copes with an `OKX` ticker when OKX isn't a configured venue was not tested.
- The VM recorder script `out/integration/okx_recording_2dec/run_three_venue_record.py` was not changed. To use the stream it would set `derivative_streams_enabled=True, okx_derivatives=True` with OKX listed. That is a VM action, which needs the owner's yes.
