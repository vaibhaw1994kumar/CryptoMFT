# Market ticks and fill reports at the same time: does the ordering change the hedge? (8 Dec 2026)

User, 8 Dec: "market ticks and fill responses can be at the same time, which will affect hedging".

## Reuse note

- EXISTS:
  - `cross_venue_feed.py` merges the venues by receive time, then by venue name.
  - `simulation/timing.py` sets the equal-time policy for a timer against a market event.
  - `execution.py` (`_deliver_resting_fills`, `resting_fill_delivery_ns`) sets when the fill is known.
  - `queue_adapter.SimulatedVenueFeeder.on_book` / `on_trade` and `oms.advance_time` set the order of fill timers and ticks.
- CHANGE: none.
- NEW: one read-only measurement script, `tie_measure.py` (a run wrapper; it reads a finished run and the recording).

## How the replay orders them

1. **Fill report against a tick, same time.** A simulated maker fill is known at max(print received, exchange time + the fill-report timeline), as a timer.
   - With `timing.equal_time_policy: market_first` and `session_equal_time_policy: true`, as in v1_20 to v1_22, a tick stamped T is applied before a fill timer due at T. The hedge then sees the newer book.
   - With the policy off (`legacy_v0`, older profiles), the timer runs first.
2. **Two venues, same receive time.** `CrossVenueFeed` breaks the tie by venue name, so BINANCE goes before BYBIT. That is not physical.
3. **Decision book against execution book.** The hedge's size and price cap are decided on the book at decision time. The hedge FILLS against the recorded truth book when it arrives at Binance (`recorded_truth_books`, entry delay 5 ms ASSUMED on `tokyo_host_measured`). So a tick after the decision moves the price we pay. At the decision instant it changes only the cap and the size.

## Measured (`tie_29w1_twap.json`, `tie_30w2_twap.json`)

Setup: the S3 twap runs (v1_22 parent, USD 500k, Bybit buys, Binance sell hedges), against the recorded Binance book rebuilt from the deltas. Host receive times in ns. EXPLORATORY.

| | 29 Oct w1 | 30 Oct w2 |
|---|---|---|
| Hedge decisions | 538 | 969 |
| Exact same-time Binance tick | **0** | **0** |
| Binance tick within 0.1 / 1 / 5 ms | 0 / 8 / 63 | 0 / 13 / 69 |
| Gap to the nearest Binance tick, p5 / p50 / p95 (ms) | 2.3 / 28.3 / 62.6 | 3.7 / 29.0 / 87.1 |
| Best bid changed between just before the decision and +1 ms | 4 hedges, **all adverse**, mean 1.50 bps | 5, **all adverse**, 1.44 bps |
| The same, +5 ms | 17 hedges (3.2%), **all adverse**, mean 1.46 bps; -0.046 bps per hedge | 22 (2.3%), **all adverse**, 1.59 bps; -0.036 bps per hedge |
| Bybit prints at exactly the time of a Binance event (the venue-name rule acts) | 0 of 13,429 | 0 of 14,883 |

## Reading

- **Exact ties do not happen in these recordings.** At host-ns resolution, neither tie rule decided any of the 1,507 hedges or the 28,312 Bybit prints.
- **Near-ties matter, and they always go one way.**
  - 2 to 3% of hedges see the Binance bid drop within 5 ms of the decision, by about 1.5 bps each.
  - When our Bybit buy fills, Binance's bid tends to drop within milliseconds (lead-lag, adverse selection).
  - The replay charges this through the truth book at the hedge's arrival.
  - So the size of the charge rests on two modelled delays: the fill-report delay, and the entry delay (5 ms ASSUMED).
- **Live is not the recording.** In live, the private fill report arrives on its own socket and its order against the public tick is not recorded. The replay's fill-report time is a model.

What this changes:
- No code change is needed for exact ties.
- The real sensitivity is the hedge delay. The Step 13c hedge-path stage (`hedge_fill_to_submit_ns`, rerunning on Tokyo) gives the host part. The venue part (5 ms) is ASSUMED.
- A useful next check is the same replay with the entry delay at 1, 5 and 10 ms, measuring the hedge cost change.

## Added

- `tie_measure.py` (read-only run wrapper), two result files, this file. No source change.
