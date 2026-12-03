# 15 Oct item 4: venue-fee normaliser, REPORT FIRST (3 Dec 2026)

Read-only report; no code changed. Sources: `crypto_stat_arb/testnet.py`, `private_stream.py`, `fees.py` (core HEAD 1ab3b97). Venue facts are as the code states them; where the code says UNVERIFIED it is repeated here.

## The platform's convention
`fees.FeeRule` / `FEE_TIERS`: maker_bps and taker_bps, positive = a cost, a rebate negative; one fee asset field (`QUOTE` by default). Account rates as read at start-up: a positive fraction = a cost (0.0002 = 2 bps).

## What each venue gives, and where it is normalised today
| Venue | Account rate (start-up check) | Per-fill fee (REST: userTrades / executions / fills; private stream) | Fee asset |
|---|---|---|---|
| Binance USD-M | `/fapi/v1/commissionRate` (path UNVERIFIED in the code's own note; confirmed in a testnet drill): makerCommissionRate, takerCommissionRate, positive fractions = cost. Used as is. | `commission` per trade (REST userTrades and the account snapshot): positive = paid, as the platform; summed per order in the snapshot (`testnet.py` ~:998). The private stream does NOT use it: the account's rate applies there (`private_stream.py` :20) | `commissionAsset`. Usually USDT, but **BNB when the account pays fees in BNB**: recorded (`venue_commission` rows) but **NOT checked** where the snapshot sums commissions |
| Bybit linear | `/v5/account/fee-rate`: makerFeeRate, takerFeeRate; the docs do not state the unit, read as fractions, a value >= 1 refused | `execFee` / `cumExecFee`: positive = paid, negative = a rebate (same sign as the platform). The private stream uses `cumExecFee` ONLY when `feeCurrency` is USDT (else 0: the modelled fee stays) | `feeCurrency`: checked on the private stream; recorded but not checked on the REST snapshot |
| OKX SWAP | `/api/v5/account/trade-fee` makerU / takerU: NEGATIVE = charged, positive = rebate (docs), NEGATED in the transport to the platform's sign; UNVERIFIED on demo | REST `fee`: NEGATIVE = charged, negated in the transport (`testnet.py` ~:1702, :1707). The private stream does NOT use it (per fill or cumulative is UNVERIFIED; the account's rate applies, `private_stream.py` :145) | `feeCcy`: not read |
| Private streams | - | Only Bybit's USDT cumExecFee is used; the merger never lowers a fee and never flips its sign (a venue fee of the other sign is recorded `VENUE_FEE_SIGN_CONFLICT`) | Bybit: USDT only |

## Findings
1. **Sign:** consistent today. Binance and Bybit use the platform's sign. OKX is negated in two places in the transport (rate and fill), both labelled UNVERIFIED on demo. There is no single function, so a new venue or endpoint could forget the negation.
2. **Fee asset (the real gap):** only the Bybit private stream checks the fee asset. The REST account snapshots never do: a Binance account with "pay fees in BNB" on would have BNB amounts summed as USDT in the snapshot's order fees (used by restart reconciliation), wrong by the BNB/USDT price. Bybit's REST `feeCurrency` and OKX's `feeCcy` are likewise unchecked. The economic ledger has fee-asset postings (`economics.py`, FEE_ASSET_UNPRICED gate reason), but the venue transports never tell it the asset.
3. **Units:** Bybit's fee-rate unit is not stated in its docs (read as a fraction, guarded by a value < 1 check). The others are fractions per their docs.
4. **Rebates:** representable everywhere (negative cost), never produced by the profile tiers in use (Bybit VIP 5 + Binance VIP 9 headline, PUBLIC_SCHEDULE_UNVERIFIED).

## Proposal (to build after the owner's yes; extends fees.py, no new file)
- `fees.normalise_venue_fee(venue, raw_amount, raw_asset, *, quote_asset, kind)` -> (cost in the quote asset as Decimal, asset, flags). ONE place for each venue's sign rule (OKX negated) and the asset rule.
  - A non-quote asset is never summed as quote: the fill is flagged `FEE_ASSET_NOT_QUOTE`, its amount kept in its own asset for the economic ledger (which already has FEE_ASSET_UNPRICED). The account start-up check refuses a real-order session whose account pays fees in another asset, unless the owner allows it.
- The three transports and the private-stream merger call it instead of their own sign handling, so the result is byte-identical for USDT fees.
- Tests: per venue, the sign (OKX negative charge -> positive cost), the rebate, a BNB commission flagged and not summed, and USDT fills unchanged.

## Owner decision needed
- Build the normaliser as proposed? And: may a real-order account pay fees in BNB / OKB (needs a price source for the fee asset), or should the start-up refuse it?
