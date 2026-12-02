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


## Live check, 3 Dec (owner's yes in the Part C chat: "yes, run the 5-minute live check")

**How it was run.** From the owner's Mac, public data only, with no keys, no orders and no VM.
- 5 minutes of the OKX public WebSocket (`ws.okx.com`, books plus the three derivatives channels).
- Then one funding-history page and 3 mark-candle calls covering the last 24 h, plus the instruments call for the contract value (ctVal 1, tick 0.01).
- Scripts: `live_check/run_live_check.py`, `live_check/run_history_check.py`, `live_check/analyse.py`.
- Summaries: `live_check/live_check_summary.json`, `live_check/history_check_summary.json`.
- The raw stream (20 MB) stays local in `live_check/stream/` and is not committed.

**Two problems found and fixed:**
1. **`www.okx.com` does not answer from this Mac.** It resolves to a Jio address (49.44.79.236) and times out, which looks like an ISP block. `ws.okx.com` works through Cloudflare, and so does `my.okx.com`, OKX's other public host, which is already allowed for the clock probe.
   - Fix: `funding_history` now allows `my.okx.com` (`fetch_okx(api=...)`, `cli funding-history --okx-host my.okx.com`).
   - The default stays `www.okx.com`, which is right for the Tokyo VM.
2. **The REST call got HTTP 403, "error code: 1010".** OKX's Cloudflare front refuses Python's default User-Agent, which the 29 Nov demo drill also saw.
   - Fix: `funding_history.urllib_get` now sends `crypto-stat-arb-platform/0.1`, as the live feed's REST calls already do.
   - This also applies to the Binance and Bybit history calls, which is harmless.

**Each unverified item, checked against what OKX actually sent:**

| Item | Assumed (from ccxt) | Seen live | Verdict |
|---|---|---|---|
| Channel names and URL | `mark-price`, `funding-rate`, `index-tickers` on `/ws/v5/public` | all three accepted on `wss://ws.okx.com/ws/v5/public`: 4 acks (3 derivatives + books), **0 rejections, 0 errors** | **confirmed** |
| Index instId | the index, `SOL-USDT` | the ack and data carry `instId: "SOL-USDT"` | **confirmed** |
| Message shapes | `{"arg": {channel, instId}, "data": [ {...} ]}` | as assumed. mark: `instId, instType, markPx, ts`; index: `high24h, idxPx, instId, low24h, open24h, sodUtc0, sodUtc8, ts`; funding: the 17 fields in the row below | **confirmed**; the parser needed no change |
| Cadence | unknown | mark-price every **0.20 s** (max gap 0.21 s, 1,489 rows in 5 min); index every **0.5 s** median (max 2.0 s, 508 rows); funding-rate about every **60 s** (median 58.9 s, max 70 s, 6 rows) | **measured** |
| `fundingTime` / `nextFundingTime` | the upcoming settlement / the one after | `fundingTime` 1796256000000 lies after the row's `ts`, so it is the upcoming settlement. `nextFundingTime` is 8 h later. There is also `prevFundingTime`, the last settlement. | **confirmed**: `next_funding_ts_ns = fundingTime`, interval **8 h** |
| `nextFundingRate` | maybe empty | empty string (`""`) | **confirmed**: not used |
| Settled rate on the stream | not used | `settFundingRate` with `settState: "settled"` is the last settlement's rate. 0.0000974363151017 at 1796227200000 **equals** the REST `realizedRate` for that settlement. | consistent. Not used by the ticker: it is the PAST rate, and the ticker's `funding_rate` is the upcoming one, as on Binance and Bybit |
| Sign and units of `funding_rate` | a decimal fraction per settlement, positive = longs pay | 0.0000806 (about 0.81 bps per 8 h), with `premium` −0.00035, `interestRate` 0.0001 and `min`/`maxFundingRate` ±0.0075 | **decimal fraction per settlement**, same units as Binance `r` and Bybit `fundingRate`. The sign convention (positive = longs pay shorts) is OKX's standard and not separately checked here. |
| Mark vs index | `markPx` and `idxPx` separate | mark 71.99 against index 72.03 at the same moment: different values from different channels | **confirmed** |
| REST funding-rate-history | `code` `"0"` as a string; `fundingRate`, `realizedRate`, `fundingTime`; newest first | as assumed. Two rows 8 h apart, newest first, with `formulaType`, `method: "current_period"` | **confirmed**. `realizedRate` equalled `fundingRate` on all 3 settlements seen. |
| Paging (`after`), limit | rows earlier than the cursor; limit 100 | one page covered the 24 h window: 3 settlements, the pager stopped after 1 call | the `after` direction is consistent with the results; the limit maximum is still unknown (100 is used) |
| Settlement mark | the 1m `history-mark-price-candles` open at the settlement, with `after = ts + 1` | found for all 3 settlements: 72.44, 72.76, 72.20 | **works**, for recent settlements. How far back it reaches is not checked. |
| How far back the history goes; the rate limit | unknown | not checked: only the last 24 h was asked for | open, needs the bounded download (below) |
| Liveness | pongs could hide a silent channel | mark rows arrive every 0.2 s, so a 30 s `derivative_stale_seconds` with no data would show quickly. The pongs (every 20 s) still count as frames, though. | unchanged: reported, not fixed |

**Gates after the fixes** (frozen copy, outer HEAD + core HEAD + this batch's files; the build session's uncommitted files excluded):
- targeted tests **117 passed** (`tests_after_live_fix.log`);
- v1_18 3-hour identity **equal, 26/26**;
- G0 **PASS 31/31**.

The first gate run's records are in `gates/runs_3dec_first/`.

## Funding-history download, 3 Dec (owner's yes in the Part C chat: "Yes, download it")

**What was fetched.** SOL-USDT-SWAP only, public REST via `my.okx.com`, no keys.
- The window asked was 2019-01-01 to now.
- Paced at least 0.5 s between calls: 278 calls in 3 min, all HTTP 200.
  - 4 history pages;
  - 274 mark-candle calls;
  - one page-size probe.
- Script: `funding_history/run_download.py`.
- Output: `funding_history/okx_SOL-USDT-SWAP_funding.jsonl`, the rate-records format that `funding.rates_path` reads. Nothing was written under `data/`.

**Aggregates** (`funding_history/download_summary.json`):

| | |
|---|---|
| Settlements | **274** |
| First and last | **2026-09-02 16:00** to **2026-12-02 16:00 UTC** |
| How far back OKX serves | **about 3 months** (nothing earlier was returned for a 2019 start) |
| Schedule | **every gap exactly 8 h** (0 gaps); **0** off the 00/08/16 UTC boundaries |
| Rate (realised, per 8 h) | min **−0.000254**, max **+0.000100**, mean +0.0000271; **84 of 274 negative** |
| Realised against requested | **equal on all 274** |
| Settlement mark | found for **all 274** (the 1-minute mark candle's open at the settlement) |
| Loaded into `FundingRateBook` | **274 booked, 0 rejected** |

What this settles from the open items:
- **History depth:** about 3 months.
- **Page size:** a probe with `limit=400` returned **274 rows**, the whole history. So the maximum is at least 274; the true maximum is still not known.
- **Rate limit:** at 2 calls a second, no error or throttling was seen. OKX's stated limit is not verified.

**Note for use.** The maximum rate is exactly +0.0001 (0.01% per 8 h), and `interestRate` on the stream is 0.0001. That fits OKX capping or anchoring the rate at the interest rate when the premium is small. Positive values are therefore clustered there, which is a property of OKX's formula, not of the download.
