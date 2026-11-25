# C1: the fitting procedure, and a table fitted from the data that exists (25 Nov)

**Status of every table here: `FITTED_FROM_PRODUCTION_HOST_MARKET_DATA_AND_TESTNET_TIMINGS`.** The loader accepts only `FITTED`, so none of these tables turns `cap dynamic` on. That is deliberate: a fit from testnet timings is not mainnet send-to-fill. Turning the cap on is the owner's decision, and it needs a table fitted from production send-to-fill timings.

## Procedure
`ems/layer.py` `fit_dynamic_cap_table(moves_bps_by_size, quantile, status, source, delay_basis)` is pure. Each row's cap is the nearest-rank quantile of that size's measured adverse moves of the hedge touch over the delay. Nothing is interpolated or invented, and it refuses a size with no samples. The run wrappers are `measure_moves.py` (the measurement on the VM) and `fit_on_vm.py` (which applies the same function verbatim).

## Data (all real; each labelled by what it is)
- **Price moves:** the production host (Tokyo VM, owner-named 25 Nov), mainnet PUBLIC Binance USD-M bbo, 22 Nov 17:15 to 23 Nov 17:15 UTC. 13.6 M messages; 11.9 M "clean" (delay of 0.5 s or less). About 700,000 sample starts per size, evenly spaced, both hedge sides. **Touch only:** the depth walk is NOT included. Fewer than 0.2% of samples had a size beyond the touch (excluded, counted).
- **The delay the cap spans:**
  - feed: clean p50 5.9 ms (production host);
  - processing plus decision: fill to hedge send, 4.3 and 4.4 ms in the two **TESTNET** stream drills (Tokyo VM; two samples only);
  - routing: Binance REST round trip p99 12.9 ms (production host, 24 h).
  - Sum at the p50 feed: about 23 ms; at a typical tail, about 50 ms. The "clean" feed p99 is 310 ms, but that comes from the backlog episodes (see `tokyo_vm/hostmeasure_24h/BINANCE_TAIL_DIAGNOSIS.md`), during which v1_18's feed-health rule stops quoting.
  - **Mainnet send-to-ack and send-to-fill: NOT MEASURED.** There has been no mainnet order.

## Result (cap_bps; identical for 0.1, 1 and 5 SOL because SOL's Binance touch almost always holds 5 SOL)
| Delay | q 0.95 | q 0.99 | q 0.999 |
|---|---|---|---|
| 25 ms | 0.0 | 1.41 | 2.79 |
| 50 ms | 1.30 | 1.42 | 3.88 |
| 100 ms | 1.34 | 2.61 | 4.27 |

The moves come in whole ticks: one tick of 0.01 at a price of about 70 is about 1.4 bps.
For comparison, v1_18's cap today is `touch_slack` with a 5 bps floor. **At every delay and quantile measured, the fitted cap is below today's 5 bps.** A dynamic cap would therefore be tighter than today's, and would cause more IOC misses, then retries and unwinds. Only an ON-against-OFF run on the server recordings can say whether that costs or saves.

## NOT DONE, and why
- **A FITTED table:** needs mainnet send-to-fill timings from the production host, and no mainnet order exists.
- **The depth walk:** these are touch-only moves; the depth walk is not included.
- **A per-regime table:** the hedge path has no regime provider; the loader takes "all" only.
- **Choosing the quantile and delay:** the owner's. The quantiles 0.95, 0.99 and 0.999 above are shown, not chosen.
- **Turning the cap on:** the owner's decision, after an ON-against-OFF run on the server recordings (24 Nov run rule 6).
