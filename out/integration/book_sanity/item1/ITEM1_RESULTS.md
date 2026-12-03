# BOOK SANITY item 1 (owner 3 Dec, "Yes, build it"): the OKX REST book cross-check

- **What it does:** the same cross-check Binance and Bybit have (`rest_reconcile.py`, driven by `live_feed._reconcile_forever`). It periodically fetches the venue's REST book and compares it with the live book at the REST book's sequence.
  - A best bid/ask mismatch forces a resync.
  - A deeper difference is reported (DEEP_DIFF).
  - It is OFF unless `rest_reconcile_seconds` is set.
- **OKX facts used, checked 3 Dec from the Tokyo VM** (the Mac's network blocks okx.com):
  - `GET https://www.okx.com/api/v5/market/books?instId=SOL-USDT-SWAP&sz=3` answered code 0, with a data item holding `asks`, `bids`, **`seqId`**, `ts`. The REST book is therefore on the stream's seqId counter, and the cross-sequence rule works as for Binance.
  - Rows are `[price, size, "0", orders]`, with sizes in contracts.
  - **Rate limit** (OKX v5 docs, read from the VM on 3 Dec): "Rate Limit: 40 requests per 2 seconds; Rate limit rule: IP" for `/api/v5/market/books`. `books-full` allows only 10 per 2 s, so it is not used.
  - Public market data is limited by IP, so the limit is the same at every account tier, the lowest included.
- **Built:**
  - core `rest_reconcile.py`: the OKX branch of `parse_rest_book` (code 0 required; sizes converted with the instrument's ctVal through the stream's own `okx_contracts_to_base`; a missing ctVal is refused). In `cross_sequence`, an OKX book event's sequence (its seqId) is the counter.
  - core `live_feed.py`:
    - the refusal "there is no OKX REST book cross-check yet" is gone;
    - a floor of **1 s** on `rest_reconcile_seconds` with OKX (one request per interval: at most 5% of the 40-per-2-s limit; the clock probe shares the IP budget);
    - refused for OKX demo (the check reads the production public book);
    - URL `https://www.okx.com/api/v5/market/books?instId=<inst>&sz=50`;
    - recorded raw as `okx-rest-books-v1`;
    - ctVal passed to the parser.
  - The fetch sends the service's own User-Agent (OKX's Cloudflare refuses Python's default, 29 Nov).
- **Not changed:** the running recorders. Turning the check on means restarting them with `rest_reconcile_seconds` set: the owner's call.

## Tests, written first (`tests/test_rest_reconcile.py::OkxReconcileTests`, 4, fake OKX frames and REST books; ctVal 0.1, a test value)
- **A match on the seqId counter** with contract sizes, while the feed has moved on.
- **A best bid/ask mismatch forces a resync** (GAP_DETECTED, `rest_reconcile_touch_mismatch`).
- **The parser:** contracts become base, a non-zero code is refused, a missing ctVal is refused, and the cross-sequence of an OKX event is its seqId.
- **Settings:** OKX with 5 s is allowed; 0.5 s is refused with the rate-limit reason; demo is refused; the URL.
- **Before the build:** 4/4 failed (`tests_before_build.log`). **After:** pass.
- **Changed existing test:** `tests/test_live_feed.py::OkxSettingsTests` expected 5 s to be refused (the old "no cross-check yet" rule); it now uses 0.5 s, refused by the floor.

## Gates
- **Gate copy:** the COMMITTED heads plus only this change's four files (no other session's uncommitted edits).
- **Feed tests** (rest_reconcile, live_feed, adapters_pipeline, okx*, feed_health, live_feed_a9): 131 passed, **2 failed**. The 2 are `test_live_feed_a9.py::RecorderBytes` (pinned recorder-output hashes). They fail **identically on the committed heads WITHOUT this change**: an existing mismatch between committed code and committed pins, not from this item. Reported to the coordinator.
- **v1_18 3-hour identity: 26/26; G0: PASS 31/31** (`gates/`).
- **Backup:** `crypto_MFT_arb_platform/_backups/okx_rest_reconcile_20261203_104732/`.
