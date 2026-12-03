# v1_18 re-pin, 3 Dec 2026 (owner, typed in the build session: "Both: re-pin and VM")

EXPLORATORY. Profile v1_18, size 1 SOL, 29 Oct 2026 recording (recorder quality REJECTED, host clock UNKNOWN), --hedge-min-notional 5, VIP fees from the profile, funding as in the 28 Nov baselines.

## What changed in v1_18 (one profile change, file f2f2f096 -> 81a7e92d)
| Item | Key | Value |
|---|---|---|
| 1 | `arb_ticks_from_dataset` | true: the strategy rounds with the instruments' dated grid (0.01), not `arb.venue_ticks` (0.001). Paper sessions take the instruments' tick too (this batch; before, paper refused the switch) |
| 2 | `oms.aggressive_unwind_band_bps` | 30 (ASSUMED): after the residual clock the AGGRESSIVE unwind is a LIMIT IOC 30 bps through the touch, not an unbanded MARKET IOC |
| 3 | `oms.exhausted_flatten` | true: an unwind-exhausted residual joins the breaker's net flatten, or gets ONE flatten plan at the kill switch |
| 7 | `latency_preset`, `timing.from_latency_preset` | tokyo_host_measured (feed MEASURED 22 Nov, entry/cancel 5 ms ASSUMED); the 35 ms singapore Binance floors no longer apply |

The tables show all four changes TOGETHER (the owner asked for one re-pin); they are not separated one at a time.

## 3-hour window (first 180 min of 29 Oct)
Before = committed heads (outer 13d0ff4, core f0d1787) with the old v1_18: equal to the 28 Nov baseline, 26/26. After = the same + the edited v1_18 (+ the paper wiring, which no replay reads): differs in 8 files (`compare_before_after_3h.json`).

| Measure | Before (v1_18 f2f2f096) | After (v1_18 81a7e92d) |
|---|---|---|
| signals | 1 | 1 |
| orders | 1 | 1 |
| fills | 0 | 0 |
| fills_by_role | {} | {} |
| maker_orders | 1 | 1 |
| pairs | None | None |
| gross_usdt | None | None |
| net_usdt | None | None |
| unwind_orders | {} | {} |
| EXHAUSTED_RESIDUAL_FLATTEN | 0 | 0 |
| UNWIND_EXHAUSTED events | 0 | 0 |
| breaker trips | 0 | 0 |
| decision events | {'QUOTE_WITHDRAWN': 1} | {'QUOTE_WITHDRAWN': 1} |

Differences, by file: latency_report (the new preset's timelines), maker_observations / intent journal / orders (timestamps under the new latency: the single quote is withdrawn 1.2 ms earlier), session_limits_and_stops and session_s0_audit (3 S0 holds "inside band", counted on the 0.01 grid), the manifest (the tick-grid note, the effective-settings hash). No decision changed on this window: 1 signal, 1 maker order, withdrawn, no fill.

## Full 29 Oct day (wall time about 43 min each)
Before = the same committed heads with the old v1_18; after = the re-pinned v1_18. They differ in 25 of 28 compared entries (`compare_before_after_day.json`).

| Measure | Before (v1_18 f2f2f096) | After (v1_18 81a7e92d) |
|---|---|---|
| signals | 81 | 51 |
| orders | 102 | 79 |
| fills | 35 | 20 |
| fills_by_role | {'?': 35} | {'?': 20} |
| maker_orders | 84 | 69 |
| pair rows (gross / net) | (17, 16) | (10, 10) |
| pair gross USDT | 0.3252 | 0.292 |
| pair net USDT (after fees) | 0.1627 | 0.1338 |
| pair net bps mean | 3.339 | 2.338 |
| taker orders (limit/market, state) | {'taker / limit / CANCELLED': 1, 'taker / limit / FILLED': 17} | {'taker / limit / FILLED': 10} |
| positions at end | {'BYBIT:SOL-USDT-PERP': '2.000000000000', 'BINANCE:SOL-USDT-PERP': '-1.99'} | {'BYBIT:SOL-USDT-PERP': '2.0', 'BINANCE:SOL-USDT-PERP': '-2.0'} |
| markout 1s / 5s / 30s (qty-weighted bps) | [1.471, 0.822, 2.005] | [1.163, 1.232, 1.638] |
| unwind / flatten / kill events | {} | {} |
| EXHAUSTED_RESIDUAL_FLATTEN | 0 | 0 |
| UNWIND_EXHAUSTED events | 0 | 0 |
| breaker trips | 0 | 0 |
| decision events | {'QUOTE_WITHDRAWN': 68, 'HEDGE_CAP_SIZE_AWARE': 18} | {'QUOTE_WITHDRAWN': 40, 'HEDGE_CAP_SIZE_AWARE': 10} |

- **First difference:** signal row 2, buy_price 101.143 (before, the 0.001 grid) against 101.14 (after, the 0.01 grid). The tick grid (item 1) changes quote prices directly.
- **Fewer signals (81 -> 51), maker orders (84 -> 69) and fills (35 -> 20).** Net pair USDT +0.163 -> +0.134 over 16 -> 10 fully hedged rows; the mean net bps per row is 3.34 -> 2.34. Every hedge in both runs is a LIMIT IOC (no MARKET order).
- **Items 2 and 3 were inert on this day:** no unwind, flatten, exhausted or breaker event in either run (every hedge filled or was cancelled within its chain). So the day's delta is items 1 (grid) and 7 (latency) together. They were not separated: that needs one more full-day run with only one of them, which was not asked for. The earlier 3 h tick-switch measurement (outer 6f0caf4) showed equal decisions on the 3 h window only.
- **End positions:** both end with an open pair (Bybit +2, Binance -2 or -1.99). Before: a 0.01 SOL residual (one hedge CANCELLED); after: flat net.
- All of it is EXPLORATORY: one REJECTED recording day, size 1 SOL, VIP fees from the profile.

## Read with care
- **S1 table on the new grid:** the pinned S1 table's depth buckets (1, 2, 4, 8) were fitted in 0.001 ticks. With item 1 on, the strategy measures depth in 0.01 ticks, so a quote 1 tick behind the touch now falls in the bucket the table built for 1/1000 of a SOL price step, about 10 times shallower. That is now inside the pinned candidate and part of every delta here. A refit on the 0.01 grid (the walk-forward, item 4, fits with the dated tick) is the fix; not done here.
- Items 2 and 3 act only when a hedge fails and its unwind runs out; the 3-hour window has no fill, so they are inert there.

## Stale text (listed, not edited)
- CLAUDE.md "Latency preset is `singapore`" (the owner's re-pin moved v1_18 to tokyo_host_measured).
- `simulation/latency_model.py`: the comment "No profile uses this preset".
- `scripts/compare_baselines.py` line 134: "v1_18 ... PINNED at f2f2f096" (comment only; the pin block is the source).
- `profiles/perp_perp_maker_taker_v1_18_case_exit_triggers.yaml` header "= perp_perp_maker_taker_v1_18 + ...": the case profile was NOT re-pinned, so it now differs from v1_18 also in the four re-pin keys (test V118CandidatePairClose updated to say so). Owner: re-pin the case too, or leave it.
- `out/integration/day1/run_day.py` labels (unchanged; they do not name the preset).
