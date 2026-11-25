# K1: OKX market data into the platform (market data only; K3 trading stays OFF)

Owner, 25 Nov: "then you can start with K1, we will get recorded exchange data by tomorrow". The production host is the Tokyo VM.
The only earlier note is the 21 Nov one-page summary ("the core has no OKX adapter, so OKX can appear only as a fake or replayed venue"). This plan is written fresh, from OKX's documented v5 public API. Nothing about the venue is verified until we have recorded data or a live connection.

## Pieces, each in an existing module (no new source file)
1. **`adapters.py`: `normalize_okx_books(payload, ...)`.** OKX v5 `books` channel (400 levels) or `books5`, `action` snapshot or update.
   - Read `seqId`, `prevSeqId` and `checksum`.
   - Each level is `[px, sz, liquidated_orders, num_orders]`, and the original strings are kept.
   - Returns a core `MarketEvent` (`BOOK_SNAPSHOT` / `BOOK_DELTA`) carrying the sequence pair and the checksum.
2. **`orderbook.py`: an `okx_crc32` checksum validator** on the existing `checksum_validator` hook.
   - It takes the top 25 bids and asks, interleaved as `bid_px:bid_sz:ask_px:ask_sz`, and when one side is shorter it continues with the other side alone. It computes the CRC32 of that string, compares it as a signed 32-bit integer, and uses the venue's original price and size strings.
   - **It does not exist today.** A book event carrying a checksum with no validator currently marks the book invalid.
   - Tested first on OKX's documented example; then on recorded messages when they arrive.
3. **Sequence rule** (in the normalizer and the book's sequence check):
   - An update is applied only when its `prevSeqId` equals the last `seqId`.
   - `prevSeqId == seqId` is a no-change keepalive.
   - A gap, or a sequence going backwards (OKX documents a reset on maintenance), means resync: a new snapshot, and the book stays invalid until then.
   - A checksum failure also means resync.
4. **`live_feed.py`: the OKX public connection.**
   - `wss://ws.okx.com:8443/ws/v5/public` (mainnet public; no keys). Subscribe to `books` and `trades` for `SOL-USDT-SWAP`.
   - The documented text ping and pong.
   - The recorder's existing layout; feed health and the arrival stamp as for the other venues.
   - The host is refused unless it is in an allow-list (public OKX hosts only).
5. **Instrument master:** a row for `OKX:SOL-USDT-SWAP` with its tick size, lot size, contract value (OKX swaps trade in CONTRACTS: 1 SOL-USDT-SWAP contract = `ctVal` SOL) and fees.
   - The values come from OKX's public instruments endpoint at start-up, never typed in.
   - Contract-to-base conversion happens in ONE place, the normalizer.
6. **Off by default:** a venue is added only when a config lists it. Nothing else changes, so replays stay identical (G3, 3-hour identity).

## Tests (fake websockets and fixtures; no network)
- checksum on the documented example;
- snapshot, then update, then checksum OK;
- a gap means resync;
- a sequence reset means resync;
- a no-change keepalive;
- contract-to-base sizes;
- a refused non-allow-listed host;
- the recorder round trip.

## Unverified until recorded data or a live connection
- the real field formats;
- that the checksum matches on real books (the string forms of prices with trailing zeros);
- the sequence behaviour around maintenance;
- the message rates;
- latency from the production host.
