# D4: split hedge with correlated failures (built 25 Nov; NOT wired, `split` stays refused)

Owner, 25 Nov: build D4, the split with correlated failures and one parent residual across venues. Every switch is OFF, and the tests use fake venues.

## Built (pure functions in `ems/venue_selector.py`; nothing calls them in a run)
- `split_hedge(maker_venue, maker_instrument, side, quantity, venues, instruments)`:
  - Splits one hedge across the hedge venues by the existing `split_taker` rule: each next unit goes to the venue where it is cheapest after the taker fee, within that venue's notional limit.
  - The resting venue's **own contract** is never a hedge venue, because the pair would net on one book. A different contract on the same venue may hedge.
  - Returns the pieces, the quantity no venue could take, and the venues excluded, with the reason.
- `settle_split_hedge(parent_qty, outcomes, correlation_groups, hedge_venues)`:
  - Keeps **one parent residual**: the parent less every venue's fill. The maker fill is hedged as a whole, not venue by venue.
  - A failed venue takes its whole correlation group out of the retry.
  - Two venues failing for the **same non-retryable cause** count as correlated even without groups. The causes: margin, reduce-only, position mode, minimum order value, other reject, unclassified, venue down.
  - When nothing is left to retry, the residual goes to the **unwind**.
  - An over-hedge is reported, not hidden.

## Tests (`tests/test_venue_selector.py`, 7 new, on three fake venues)
- the split never uses the resting venue;
- a different contract on the resting venue may hedge;
- one residual, with a retry only where nothing failed;
- a failure removes its group and the residual goes to the unwind;
- the same cause on two venues counts as correlated;
- fully hedged and over-hedged cases;
- no hedge venue left means the quantity is unplaced.

## Why it is not wired
- The OMS holds **one hedge venue per chain**, so wiring D4 means changing the OMS hedge chain.
- The testnets have only two venues, Bybit and Binance. With two venues, a hedge may never go to the resting venue, so a split cannot happen there.

So `execution.routing.mode split` is still refused at start-up. Turning it on needs:
1. the OMS change;
2. a third venue with trading, which means K3;
3. an ON-against-OFF run on recorded data (24 Nov run rule 6).

## Gates
D4 is gated together with C1 and K1 in `gates_d4_c1_k1/`: G1 93 unchanged (4,258 passed), G3 14/14, 3-hour identity 26/26, G0 31/31. Not committed.
