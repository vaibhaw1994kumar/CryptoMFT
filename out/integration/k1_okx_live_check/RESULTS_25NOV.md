# K1 OKX live public check, 25 Nov (market data only; no keys, no orders)

There were two bounded runs of the K1 code on live OKX `books` and `trades` for SOL-USDT-SWAP, using the core `LiveOrderBookService` through `run_okx_check.py`. Neither run was committed. Summaries: `okx_live_check.json` (Mac) and `vm1h_fetched/okx_vm_1h_check.json` (VM). The VM recording (251 MB) stays on the VM, at `~/cmft2/out/integration/k1_okx_live_check/okx_vm_1h/`.

The instrument came from the live public endpoint: ctVal 1 SOL, tick 0.01, lot 0.01, min 0.01, state live. With ctVal 1, contracts and SOL are the same.

| | Mac, 600 s | Tokyo VM, 3,600 s (production host, owner-named 25 Nov) |
|---|---|---|
| Book events (1 snapshot + updates) | 5,883 | 35,554 |
| Trades | 2,766 | 13,272 |
| Disconnects / resyncs | 0 / 0 | 0 / 0 |
| Continuity breaks (gap, reset, out of order, duplicate) | 0 | 0 |
| Parse / normalisation / validation errors | 0 / 0 / 0 | 0 / 0 / 0 |
| Subscribe acks / rejections | 2 / 0 | 2 / 0 |
| Book state | VALID throughout | VALID throughout |
| Depth seen | 400 a side | 400 a side |
| Keepalives (empty, prevSeqId == seqId) | 0 | 0 |
| seqId step: 1 / 2-10 / >10 | 41 / 921 / 4,920 | 211 / 4,567 / 30,775 |
| Trades within the touch ±1 tick | 2,571 (93.0%) | 12,073 (91.0%) |
| Trade side matches the touch | 2,479 (89.6%) | 12,549 (94.6%) |
| Largest trade distance from the mid | 12.4 bps | 21.3 bps |

What this shows:
- **The seqId/prevSeqId chain held for all 41,435 updates.** The steps are not contiguous: nearly all are bigger than 1. This confirms that continuity must use prevSeqId, not seq+1, which is how K1 is built.
- **No reset happened.** No maintenance fell inside the runs, so the reset policy (resync, as built) was not exercised.
- **No keepalive happened.** SOL never went 60 s without a change.
- **Trades against the book look sane.** About 9% of VM trades print outside the touch ±1 tick, and 5% are on the "wrong" side. This is expected: `books` is batched every 100 ms, while trades arrive one by one, so a trade can sweep a level before the book shows it. The largest distance was 21 bps. One trade came in before the first snapshot (`book_not_valid`).

## Latency from the Tokyo VM (p1 / p50 / p90 / p99 / max, ms)
| | p1 | p50 | p90 | p99 | max | n |
|---|---|---|---|---|---|---|
| Book: receive − book ts (raw) | 5.6 | 6.8 | 9.0 | 15.2 | 319 | 35,554 |
| Trade: receive − fill ts (raw) | 4.8 | 6.1 | 12.8 | 214.9 | 453 | 13,272 |
| REST `/api/v5/public/time` round trip | 30.8 | 37.6 | 46.3 | 56.2 | 61.6 | 359 |
| OKX clock − VM clock (REST midpoint) | 9.0 | 12.1 | 15.1 | 19.4 | 21.5 | 359 |

- **Read the raw figures as the result.** The VM clock is chrony-synced, 1.4 µs off the Amazon time source when checked after the run. The Bybit and Binance hostmeasure figures are made the same way: exchange ts against the synced host clock. So raw compares with raw: OKX book **6.8 ms p50**, Bybit 8.1 ms, Binance 7.2 ms (24 h hostmeasure). **On this reading OKX is about as close from Tokyo as the other two.**
- **The "+12 ms" was the probe, not OKX's clock.** The 1 h wrapper opened a new connection on every call, so each round trip included the TCP and TLS handshakes, and OKX stamps its time late in that interval.
- **Clock probe, Tokyo VM, 25 Nov, 2 min** (`probe_okx_clock.py`, `vm1h_fetched/clock_probe_vm.json`):
  - One persistent HTTPS connection per venue, first call discarded, 424 samples each, 0 errors.
  - Binance and Bybit were run alongside as controls with the same method.

| Venue | REST round trip p50 / p99 (ms) | Clock offset, low-RTT median (ms) | Hard bound over all samples (ms) |
|---|---|---|---|
| OKX (www.okx.com) | 18.7 / 37.5 | **+2.5** | [−5.2, +8.6] |
| Binance (fapi) | 3.9 / 14.5 | −0.2 | [−2.6, +2.0] |
| Bybit (api) | 7.3 / 18.3 | +0.9 | [−1.5, +3.2] |

  - The hard bound assumes each venue stamps its time between our send and our receive. The controls sit near 0, which confirms the method.
- **Corrected OKX book delay** (raw + offset): **about 9 ms p50** (6.8 + 2.5), and between 1.7 and 15.4 ms by the hard bound. That is about half OKX's persistent REST round trip (9.3 ms), so the two agree.
- **OKX against the others:** slightly further than Bybit (8.1 ms) and Binance (7.2 ms) from Tokyo, but in the same range, not 2–3x. The Binance and Bybit offsets (−0.2 and +0.9 ms) are small enough that their hostmeasure figures need no venue-clock correction.
- The book delay also includes OKX's 100 ms batching of `books`. The trade p99 tail (215 ms) is not explained yet.
- The Mac figures (raw p50 67 ms, Mac clock about +135 ms against OKX by the same biased probe) are **not meaningful** as latency.

## Owner decisions (unchanged from K1_RESULTS.md, now with data)
1. **Reset policy, in one line:** after maintenance OKX may send seqId < prevSeqId as a legal continuation. K1 **resyncs** on it (built, conservative), and the docs say to **continue**. No reset was seen in 70 minutes, so the choice costs nothing today either way.
2. An OKX server-time probe in `time_integrity` (Binance and Bybit only today). The 2-minute probe above settled today's offset at about +2.5 ms. Wiring it into core needs one persistent connection with the first call discarded (a fresh connection biases it by about one round trip). This is only needed if OKX delays are to feed the feed-health rule.
3. How ctVal enters a live run. These runs fetched it at start-up in the wrapper, and core does not.
4. Channel: `books` (100 ms batches). The tick-by-tick channels need VIP4.
