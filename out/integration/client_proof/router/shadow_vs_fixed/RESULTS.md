# Client proof 5a (ii): shadow route vs fixed route over the three-venue day (4 Dec 2026)

**Label: mechanics only, inputs ASSUMED.** The OKX fee (okx_perp_regular, 2.0 / 5.0 bps) is ASSUMED. Seven of the ten cost terms are NOT_EVALUABLE in a session, so a "best route" is the cheapest on fees plus hedge-book depth only. Nothing here says routing beats the fixed route.

## Runs (Tokyo VM, `~/cmft_cp5a_shadow_20261203`, frozen outer 117ed56 / core 5002516, nice 10, in parallel)
- Profile and data: `perp_perp_maker_taker_v1_19` (as at 117ed56, before the sprint 2b re-pin) on all of rec3v (`--date 2026-12-03 --dataset none --recording-instrument SOL-USDT-SWAP:SOL-USDT-PERP`).
- Overrides: `venues [bybit, binance, okx]`, `fee_presets.okx okx_perp_regular`, `oms.book_gate_rule valid_pair`, `execution.routing {mode: fixed | shadow, hedge_venue_of: {BYBIT: BINANCE}}` (cases `three_venue_rec3v_fixed` / `_shadow`).
- Both finished rc 0 at about 05:40 UTC on 4 Dec (wall about 36,700 s). The command lines are in `start_after_capture.sh`.

## Observe-only check: PASS
- Fixed and shadow: 50 signals, 88 orders, 44 fills, flat at the end, 223,351 ledger events each.
- The orders, fills, signals, pair ledger, decision events, intent journal, economic events and safety events files are byte-identical (`identity_hashes.txt`).

## Shadow summary (`shadow_summary.json`; computed by `analyse_ii.py`)
| | Count |
|---|---|
| Route records written | 72 (one per primary and hedge intent: 50 + 22) |
| Records dropped (ROUTE_RECORDS_MAX) | 0 |
| route_record_errors | 0 |
| route_shadow_skipped_own_venue | 0 (the layer's counts are a Counter; the key appears only once incremented) |
| Chain check (`verify_route_chain`, local core) | **ok**, 72 records |
| Records inside the accepted window (3 Dec 00:00-17:57:24 UTC) | 72 of 72 (first 05:30:03, last 16:05:32); 2 Dec warm-up 0 |
| Best differs from fixed | **3 of 72 written (4.2%)** |

**The three differing records** (06:00:02, 12:55:11 and 14:47:01 UTC) are all records where the fixed route was NOT eligible, with the reason `rest:BYBIT:INVENTORY_NOT_AVAILABLE`: the inventory check found no room for a resting order on Bybit. The cheapest eligible route was then BINANCE -> BYBIT (3.2 bps). **When the fixed route was eligible (69 records), it was always the cheapest.** The next-cheapest eligible route cost 0.5 bps more (median; range 0.5-1.0) on these terms.

Ineligibility reasons over the 72 records: `rest:BINANCE:INVENTORY_NOT_AVAILABLE` 54, `hedge:BYBIT:INVENTORY_NOT_AVAILABLE` 44, `rest:BYBIT:INVENTORY_NOT_AVAILABLE` 6. No feed, budget or not-evaluable reasons appeared: the three checks without a reader are passed and listed in every record.

## P&L (EXPLORATORY: v1_19 before the 2b re-pin, three venues, 1 SOL, 3 Dec only, fees bybit_perp_vip5 / binance_perp_vip9 / okx_perp_regular ASSUMED, funding NOT included)
- Fixed = shadow: pair net +0.2967 USDT over 22 hedged maker fills (mean 4.48 bps); equity at book mids +0.2967.
- OKX never traded (it is in no mapped pair).
- Economics gate FAIL on missing funding data only (BINANCE/BYBIT 3 Dec settlements).
