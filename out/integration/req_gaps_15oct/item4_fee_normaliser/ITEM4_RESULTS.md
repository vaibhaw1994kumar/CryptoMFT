# 15 Oct item 4: the venue-fee normaliser (built 3 Dec 2026)

Owner 3 Dec: "build the fee normaliser as proposed" (proposal: `ITEM4_FEE_NORMALISER_REPORT.md`). Live and testnet account reads only; the replay never calls it.

## What was built (extends existing modules; no new source file)
- `fees.py`:
  - `normalise_venue_fee(venue, raw_amount, raw_asset="", *, quote_asset="USDT") -> VenueFee(cost_quote, amount_in_asset, asset, flags)`.
  - `normalise_venue_fee_rate(venue, raw_rate)`.
  - `VENUE_FEE_SIGN`: BINANCE +1, BYBIT +1, OKX −1. OKX reports a charge as negative (docs; UNVERIFIED on demo). An unknown venue raises.
  - The platform's convention: positive = a cost, a rebate negative, in the quote asset.
  - A fee in another asset (BNB, OKB, MNT...) gets `cost_quote` 0, keeps its amount in its own asset and is flagged `FEE_ASSET_NOT_QUOTE`. It is never summed as quote. A missing asset is taken as the quote, as before.
- `testnet.py` account snapshots now route every fee through it:
  - Binance per-order sum and per-trade rows (`commission` / `commissionAsset`).
  - Bybit order rows (`cumExecFee`) and execution rows (`execFee` / `feeCurrency`). Bybit `feeCurrency` was unchecked on REST before.
  - OKX order and fill rows (`fee` / `feeCcy`). `feeCcy` was unread before.
  - OKX `account_fee_rate`: the sign rule from `normalise_venue_fee_rate`.
- What a snapshot row carries:
  - A quote-asset fee gives exactly the old `{"fee": ...}`.
  - A non-quote fee gives `fee` "0" plus `fee_asset`, `fee_in_asset` and `fee_flags`.
  - A Binance order with a non-quote commission adds `fee_other_assets` {asset: amount} and `fee_flags`.
- `private_stream.py`: the Bybit order-topic fee goes through the same function. The behaviour is unchanged: a non-USDT `cumExecFee` counts 0, as before.
- Unchanged:
  - The raw `venue_commission` rows (they record the venue's own text and asset).
  - The Binance and Bybit rate readers. Their sign rule is the identity, and the strings are kept so the start-up fee check reads the same text.

## Not built
- A start-up refusal of an account that pays fees in another asset (for example Binance BNB fee burn ON). It needs the account-setting endpoints (Binance `feeBurn`, an OKX/Bybit equivalent), which are UNVERIFIED here. Today such a fee is flagged and kept out of the USDT fee. The OMS treats a venue fee of 0 as "not given" (`oms.py`, fees never regress), so the MODELLED fee at the account rate stays booked for that quantity; before this change the BNB amount was read as USDT. The BNB amount is kept on the row for the record. This is an owner call: refuse at start-up, or price the asset.
- `quote_asset` is USDT at every call site (correct for the SOLUSDT perps traded). A USDC-quoted instrument would need the instrument's quote passed in.
- Downstream: `sdk.TestnetVenueAdapter` reads named keys only, so the extra row keys are ignored, never an error.
- Bybit / OKX private-stream fees other than the Bybit order topic: not used before, still not used (the account rate applies).

## Tests and gates
- Written first: `tests/test_fee_paths.py::VenueFeeNormaliser`, 4 tests (two more added after the build: a Binance snapshot with one USDT and one BNB trade on one order, and the OKX row keys for an OKB fee). They failed before the build (`tests_before_build.log`) and pass after:
  - each venue's sign and a rebate (OKX negative becomes a positive cost);
  - BNB / OKB flagged and not summed;
  - the rate rule;
  - a Bybit snapshot with one USDT and one MNT execution, where the USDT row is byte-identical to before and the MNT row is flagged with fee "0".
- Touched test files (account fee check, fee paths, forward testnet calibration, OKX K3, perp venue semantics, private stream, reconciliation, REST reconcile, restart resilience, financing restart, core accounting, safe config, perpetual path): **376 passed** (`touched_tests.log`).
- G0: **PASS 31/31** (`gates/g0_hashes.txt`).
- v1_18 3-hour identity: **NOT RUN.** It was started and then stopped on the owner's word (3 Dec: "accelerate it, the identity run, cut it short"). Instead, `gates/replay_import_check.txt` shows that no `new_backtest` or simulation module imports `testnet` or `private_stream`, which are the only callers of the new functions; the `fees.py` change only adds functions.
- Not run: full G1, G3 (owner rule of 1 Dec); no testnet / demo read (needs keys and a yes).
