# A3 T1, option (iii): the direct-order drill on the testnets, 22 Nov 22:06-22:08 UTC (owner: "Yes, run the drill")

EXPLORATORY, mechanics only. Testnet books are thin and not representative of mainnet queues or fees; no P&L or edge claim.

- **Setup:** platform OMS (`scripts/testnet_amend_drill.py --keys env --steps T1,R --race-n 5 --profile perp_perp_maker_taker_v1_18`), from the AWS Tokyo VM. Testnet hosts only; keys from the owner's `~/.cmft_testnet.env`, never printed.
- **Orders:** post-only buys 20 ticks below the bid, at the venue minimum (Bybit 0.1 SOL; Binance at least 5 USDT at the order's price, 0.08 SOL).
- **Code:** core e99f289 with the uncommitted cancel-owed fix (gated: `out/integration/phase3_build/cancel_owed/RESULTS.md`). For step R the drill sets `oms.cancel_owed_resends = 2` on the OMS directly; no profile is changed.
- **Records:** aggregates only (no order ids, no raw responses); copies in `both/` and `binance/`.

## Results
| Venue | T1 rest one quote, withdraw it (arb's path), confirm at the venue | R place and withdraw at once, 5 times |
|---|---|---|
| Bybit testnet | **PASS**: rested (venue showed 1 open), `withdraw_quote` True, ended CANCELLED, venue showed 0 open. **Submit round trip 280.7 ms, cancel 112.4 ms** | **PASS**: 5 of 5 ended CANCELLED, 0 open at the venue. Place-then-cancel 224-243 ms. **0 cancels rejected "not open"**, so no owed cancel and no resend; 0 alarms |
| Binance testnet, first run | FAIL: rejected at submit, `-4164: notional must be no smaller than 5`. A DRILL-SCRIPT bug: 0.07 SOL was sized when SOL was ~72.6; at 70.3 it is 4.92 USDT. Nothing rested | FAIL for the same reason: 5 rejected at submit, nothing rested |
| Binance testnet, rerun after the size fix (Binance only, 22:08) | **PASS**: rested, withdrawn, CANCELLED, 0 open. **Submit round trip 81.8 ms, cancel 99.3 ms** | **PASS**: 5 of 5 CANCELLED, 0 open. Place-then-cancel 117-200 ms. **0 cancels rejected "not open"**; 0 resends; 0 alarms |

- **End state (venue queries before and after each run):** both accounts flat, no open order, no execution, position 0.
- **Cleanup step:** nothing to close.
- **Journal audit:** 0 two-live-orders, 0 fills booked twice.
- **Transport errors:** 0.

## What this shows and does not show
- **The real-order mechanics on both testnets work end to end** through the platform's OMS: rest, withdraw through the arb's own path, venue confirmation.
- **First real order round trips from Tokyo** (wall clock around the synchronous REST calls, OMS work included; one order each for T1, five for R): Binance about 80-100 ms, Bybit about 110-280 ms. The Bybit testnet endpoint is probably not in Tokyo, so these are testnet figures, NOT mainnet send-to-ack.
- **The cancel race was not seen** at about 120-240 ms between create and cancel (the synchronous REST create reply comes back first). So the cancel-owed resend never fired on a real venue: its venue-side behaviour is still covered by the unit tests only.
- **NOT a session test:** the strategy, the feed and the book gate were not involved (that is what option (iii) trades away).

## Found: Bybit's account snapshot misses the cancelled orders
- After the Bybit run, the testnet adapter's ACCOUNT_SNAPSHOT for the last 2 hours returned **0 orders** for Bybit, though 6 drill orders had been placed and cancelled there minutes before. The open-order list and the position were right.
- Binance's snapshot returned all 6 (CANCELLED).
- Cause UNVERIFIED: Bybit's `/v5/order/history` lag or retention for cancelled orders with no fill, or the window our snapshot asks for.
- **This matters for fix (a):** restart reconciliation reads this snapshot, so on Bybit it would not see an order that ended while the session was down. To be checked as part of (a).

## Drill-script changes (uncommitted; backup `crypto_MFT_arb_platform/_backups/drill_option_iii_20261123_031246/`)
- `--keys env` (the Keychain stays the default).
- `--steps` (default: the original A,B,B2,C,D,F07).
- `--race-n`, `--venues`.
- Steps T1 and R.
- Binance size from 5.5 USDT at the order's own price, rounded up to the 0.01 lot (also used by the old steps).
