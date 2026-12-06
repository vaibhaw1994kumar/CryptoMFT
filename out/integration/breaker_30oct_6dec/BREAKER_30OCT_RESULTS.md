# Hedge breaker on the 30 Oct recording, v1_20 (6–7 Dec 2026)

User asked: "Yes, check 30 Oct" (does the hedge breaker trip on 30 Oct as it does on 29 Oct?), then "report the 30 Oct breaker result when ready".

EXPLORATORY. Profile `perp_perp_maker_taker_v1_20`, recording 30 Oct 2026 (SOLUSDT, Bybit maker / Binance hedge), full day (1440 min), `recorded_truth_books` on, latency `tokyo_host_measured`, fees: Bybit VIP 5 / Binance VIP 9 (ASSUMED tiers, as in the profile), no funding file. Run once each on the Tokyo host from a frozen copy (outer 305a8bc, core 2645af8), in parallel, 6 Dec 17:04 UTC. Wall time 4.8 h (1 SOL) and 5.9 h (50 SOL).

| run | size | extra settings |
|---|---|---|
| `v120_1sol` | 1 SOL | `--hedge-min-notional 5` |
| `v120_50sol` | 50 SOL | `--gross 250`, both venues' initial capital 25,000, `--case breaker_check_50sol_30oct` |

## Reuse note

- EXISTS: `batch_backtest session` (the run), `session_safety_events.jsonl` (HEDGE_STATE, BREAKER_STATE_TRANSITION), `circuit_breaker.py` (the rules), the 30 Oct capture npz built by `impact_fit` for the cross-venue study (`discarded/v1.18/out_integration_cross_venue_6dec/data_capture_2026-10-30.npz`, sha256 2a07dc2b…).
- CHANGE: none.
- NEW: none. One-off reads in the shell; no code.

## Result: the breaker does not trip on 30 Oct, in either run

No `BREAKER_STATE_TRANSITION` in either run.

| | 1 SOL | 50 SOL |
|---|---|---|
| signals / orders / fills | 48 / 76 / 20 | 97 / 213 / 140 |
| maker parents hedged (breaker outcomes) | 4 | 15 |
| hedge chains (one per maker partial fill) | 10 | 69 |
| first try missed (parent) | 2 | 2 |
| first try missed (chain) | 8 | 21 |
| order of first outcomes | S S F F | 13×S, F F |
| breaker trip | none | none |
| end position | +2.0 Bybit / −2.0 Binance | +226.4 / −226.4 |
| equity at book mids (USDT) | −0.083 | −5.875 |

Every missed chain was fully hedged on its one retry (all 10 and 69 chains reach HEDGED and RECONCILED); no chain was left open, and the residual at the end is FLAT_NET in both runs.

### Why it did not trip: too few maker orders, not better hedges

The day was quiet. The best edge seen was 2.06 bps (1 SOL) and 2.07 bps (50 SOL), and almost every evaluation was rejected as `no_edge`. Maker fills came at three moments: 00:00–00:07, 15:19:48 and 19:59:59. Nothing filled between 00:07 and 15:19.

With `count_per_maker_order` on, the breaker counts one outcome per maker parent. The rules, from `circuit_breaker.py:373-381` and the profile:

- **Three first-try misses in a row.** Both runs end with two in a row (15:19:48 and 19:59:59). One more would have tripped.
- **failed/n > 5% over the last 20 parents.** The window never filled: there were only 4 and 15 parents. In the 50 SOL run, five more first-try successes with no further miss would have tripped it at 2/20 = 10%.

So the rate of first-try misses per parent is not better than on 29 Oct. It is 2 of 4 and 2 of 15, against the 2-in-20 the rule allows. 30 Oct simply had too few parents to reach either limit.

## The two misses: the same mechanism as 29 Oct

Both misses appear in both runs: the same maker order, at the same time and price. Each IOC was capped on the wrong side of the maker fill and found nothing. The retry, priced off the next view, filled within a tick of the maker price.

| miss | maker | first IOC (limit) | retry limit | retry fill | 5 s move before | Binance print lag, 2 s before (median / max) | Bybit print lag (median / max) |
|---|---|---|---|---|---|---|---|
| 15:19:48.9 | SELL @ 95.78, rested 0.6 s | BUY ≤ 95.76, expired unfilled | 95.82 / 95.83 | 95.78 (0 bps against the maker) | +9.4 bps on both venues | 254 / 534 ms (444 prints) | 388 / 626 ms |
| 19:59:59.4 | BUY @ 94.65, rested 0.4 s | SELL ≥ 94.67, expired unfilled | 94.60 | 94.64 (1 tick, ~1.1 bps) | −13.7 bps Binance, −14.8 bps Bybit | 186 / 331 ms (1,073 prints) | 450 / 478 ms |

For comparison, the day's print lag on Binance was p50 59 ms, p90 216 ms and p99 18.3 s; on Bybit p50 12 ms, p90 198 ms and p99 5.8 s. The p99 comes from the 00:15–00:25 backlog.

- **What happened.** At both moments price ran fast in one direction, and the maker quote was filled by that run. The hedge cap was set from the strategy's view of Binance, which lagged by a few hundred ms during the burst. The cap sat 2 ticks on the wrong side of the maker price: a BUY limited to 95.76 after selling at 95.78, and a SELL limited to 94.67 after buying at 94.65. The true Binance touch had already moved past it.
- **What it cost.** The cost of the miss is the breaker count, not money. The retry fills landed at 0 and about 1 bp against the maker price.
- **The same as 29 Oct.** There, each miss was likewise an IOC capped off the lagging view, with the retry filling at once: SELL limit 95.55 missed, retry filled at 95.52; BUY limit 95.83 missed, retry filled at 95.86. The Binance lag at those misses was median 104–286 ms, max 317–639 ms. The 30 Oct lags (186–389 ms median, 331–590 ms max) are in the same range.
- **Not dislocation.** Neither miss has a dislocation episode within 60 s. The day has 57 episodes (48 DATA, 9 TRADEABLE), the same in both runs.
- **Not the 00:15–00:25 backlog.** `TIME_INTEGRITY_BLOCK` (FEED_DELAYED) covered 00:18:44–00:24:22. No maker order filled during it, and the last early parent was at 00:07:09.

## Economics gates printed at the end (not breaker-related)

- **1 SOL: INCOMPLETE.** Funding is INCOMPLETE because no funding file was passed (0 settlements booked). All nine ledger checks pass.
- **50 SOL: FAIL, two gate failures.** The same funding INCOMPLETE, plus `plan_net_pnl_matches_equity_pnl`: plans −1.347 against equity −5.875 USDT, a difference of 4.528 against a tolerance of 1. The cause is the 226.4 SOL of pairs still open at the end. Plans mark them at close-time mids; equity marks them at the end mids.
- **This is not a breaker or ledger fault.** The 7 Dec switch `operations.economics_open_basis` exists for exactly this end-of-run check. The frozen 6 Dec copy (305a8bc) predates it. The execution-layer reconciliation is ok in both runs: journal against ledger per venue, fees, and cash P&L.

## What this means for the breaker question

The breaker trips on 29 Oct and survives 30 Oct for the same reason: how many maker parents the day produces, against a rule that allows at most 2 consecutive first-try misses and at most 1 in 20. The per-parent miss mechanism is the same on both days, and it is size-independent: the 1 SOL and 50 SOL runs miss at the same two moments. It is a hedge IOC capped off a view that lags a few hundred ms in a fast move, with the retry filling within about a tick.

Options, all for the owner. The breaker values are DECISION_PENDING_CALIBRATION.

1. **Count a quick retry fill within N ticks of the maker price as a slip, not a failure.** It still counts toward a slippage limit.
2. **Widen the hedge cap's 5 bps slack floor in fast markets,** for example scaled to the recent move or the view's age. This turns these misses into first-try fills at a slightly worse limit.
3. **Loosen the rate rule** (2-in-20 at 5%), or the consecutive rule (3).

No option has been built or measured.

## Not done

- No funding file was passed.
- No three-venue run.
- The runs used the 6 Dec frozen copy, so they lack the 7 Dec v1_20 switches (`session_monotonic_clock`, the observe switches, `maker.fill_lot_floor`).
- No gate was run: no code, profile or test changed.

## Files

- `v120_1sol/`, `v120_50sol/`: session outputs copied from Tokyo, plus `economic_reconciliation.json`.
- `*.stdout`: the run summaries.
- `mem_guard.log`: empty. The memory guard never fired.

## Added in this order

none (no new files in `src/`, no new classes, no new functions).
