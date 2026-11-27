# C4 ON against OFF, 30 Oct 2026 recording, 3-hour window (Tokyo VM, 27 Nov)

**EXPLORATORY.** Ran on the owner's typed "Yes, run it" (27 Nov).
- **Profile:** `perp_perp_maker_taker_v1_18` as written (OFF) against v1_18 + `arb.stale_quote_rule=entry_checks`, case `c4_stale_quote_rule_on_30oct` (ON).
- **Size:** 1 SOL; hedge minimum 5 USDT.
- **Data:** 30 Oct 2026 server recording `93e115d7...`, the first 180 minutes from 00:00:06 UTC (data span 10,800 s, both runs).
- **Fees:** v1_18's assumed tiers, Bybit VIP5 maker 1.0 bps, Binance VIP9 taker 1.7 bps. The account rates were not read.
- **Latency:** `singapore`. Regime boundaries fitted on 29 Oct, so they are out of sample here.
- **Fills:** simulated (no own orders on the venues), so they show mechanics only.
- **No catalog and no part manifests:** the files cannot be shown unchanged since recording. The parts have no `wire.jsonl`, so there are no keepalive notes.
- **Code:** VM outer 2f62ca0 / core 20746bf; nothing synced. Wrapper: `vm_c4_30oct.sh`. Both exited 0, 1,092 s wall time each, run side by side.

## Result: C4 changed nothing that reaches money in this window

| | OFF | ON |
|---|---|---|
| signals | 22 | 21 |
| maker orders sent (Bybit) | 24 | 23 |
| fills (2 maker + 2 hedge) | 4 | 4, same prices and fees |
| quotes withdrawn, edge below threshold | 13 | 11 |
| quotes withdrawn, stale rule (`cross_venue_skew`) | 0 | 1 |
| quotes withdrawn, feed health (Binance degraded) | 4 | 4 |
| PostOnly rejects | 2 | 2 |
| closing equity (from 2,000 USDT) | 1,999.9784 | 1,999.9784 |
| strategy equity P&L | -0.0216 USDT | -0.0216 USDT |
| of which trading / fees | +0.0300 / -0.0516 | same |
| pair net per maker fill (n=2) | 2.01 bps | 2.01 bps |
| end position | +2 Bybit / -2 Binance | same |
| reconciliation | RECONCILED, 0 gate failures | same |

- **Orders 1 to 19 are identical** (same intent, price, state, reason and time).
- **The one difference, at 00:28:10.46 UTC (window second 1,683.6):**
  - **ON:** at a new quote's entry, the hedge book was 214 ms old. The rule withdrew the resting sell quote at 93.11 (`stale_rule:cross_venue_skew`). The second quote that OFF opens at the same moment, also at 93.11, never opened.
  - **OFF:** both 93.11 quotes rested about 60 ms longer, then were withdrawn for edge below threshold. Neither filled.
  - After that, the rows are the same quotes shifted by one signal number.
- **Equity P&L and pair net differ in sign:**
  - The pair figures use the two fills' own prices: +0.05 and +0.04 USDT gross per SOL.
  - The equity values the open 2 SOL pair at the closing mids (perp margin is not modelled, ECO04), so it is about 0.06 USDT lower.
  - **The pair is still open at the window's end;** nothing closed it.
- **All 26 orders fall in the first 53 minutes.** No signal fired after window second 3,187, but the data runs the full 180 minutes. The edge stayed below the threshold.

## What this does and does not show
- **Too few events to say anything about money.** There are 2 maker fills, and both are the same with C4 on or off. One stale-quote case fired, on a quote that was withdrawn 60 ms later anyway.
- **Since the fills are identical, this window shows no harm from C4.** It also shows no benefit.
- **Not checked:** whether the 83 s Bybit book gap (part-000066) falls inside the window. Neither run shows a Bybit feed-health withdrawal; all four feed-health withdrawals are Binance.
- **Stopped here, per the request:** no full-day run.

## Files (copied back from the VM)
`off/`, `on/` (28 files each), `off.stdout`, `on.stdout`, `vm_c4_30oct.log`. Uncommitted.
