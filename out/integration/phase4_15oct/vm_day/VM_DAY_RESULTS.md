# Phase 4 on the full 29 Oct day, Tokyo VM (3 Dec 2026)

EXPLORATORY. v1_18, 1 SOL clip, hedge minimum 5 USDT, full 29 Oct 2026 capture (recorder REJECTED / CRITICAL, host clock UNKNOWN), no derivatives (funding not observed), latency per v1_18 (tokyo_host_measured). Simulated fills: mechanics only, no profit claim. Owner 3 Dec: "run on the VM".

## Run
- Tokyo VM, own folder `~/cmft_phase4_20261203_0812` (41 MB; removable, results copied here), from a hash-checked `git archive` of outer 3d2b088 / core 9ebe243, `nice -n 10`; df 18 GB free before, 17 GB after. Started 08:12 UTC, ended about 09:30 UTC.
- ON: every Phase 4 observe switch on (`quote_record`, `markout_views` with horizons 0.05 / 0.1 / 0.25 / 0.5 / 1 / 5 / 30 s, `opportunity_report`, `pair_ledger`, `cost_chain`, `arb.funding_counterfactual`); P6 left linear.
- The OFF half did NOT run (my script: `set -u` with a shifted empty argument). The coordinator then held new VM runs until ~19:32 UTC (an OKX recording stalled once at 08:21 UTC, 9 minutes into this run; IO contention likely). Instead, ON was compared with the build session's full-day OFF run `owner_items_3dec/repin/runs_ok/after_day`.

## Decisions unchanged on the full day
`compare_on_day_vs_repin_after_day.json`: signals, orders, fills, intent journal and fills, pair economics, safety events, limits, decision events, maker observations and the rest are EQUAL (51 signals, 79 orders, 20 fills). Differences: the six new files, the manifest blocks and the settings hash, and the markout / lifecycle files, which differ only because the horizons were extended (decomposed rows 60 -> 140 = 20 fills x 7 horizons).

## What the new outputs show on real (simulated) fills
| Item | Result |
|---|---|
| P4 pair ledger | 10 pairs: 6 CLOSING, 2 CLOSED (v1_18 has close_pairs on: oldest first), 2 OPEN with an EXECUTABLE closeout. Total 0.0737746 USDT = the bridge's equity P&L (difference 1.4e-17). Open pairs at closeout instead of the end mid: -0.114 USDT. No funding listed (not observed). |
| P3 cost chain | 10 chains, max residual 2.2e-16, every H observed. Quantity-weighted bps: shortfall -0.70, delay market +1.28, size basis 0.00, notification 0.00, routing 0.00, execution walk 0.00, fee_diff +0.10, quote-price amend -0.66, rest 0.00, funding -0.19 (actual ESTIMATED 0 minus expected), allowances ex funding 1.23. The zero notification / routing / walk terms and the 0 s fill-message delay are the replay's MODEL (processing time ASSUMED zero, the hedge fills at the book it arrives on), not measurements. |
| P2 markout views | Bybit: 50 ms PARTIAL, 100 ms and up SUPPORTED (gap p50 20 ms); Binance: 50 / 100 ms NOT_SUPPORTED, 250 ms and up SUPPORTED (gap p50 104 ms). Hedge completion: 10 rows. |
| P1 quote record | 69 quotes: 6 filled, 1 partly filled then ended, 57 cancelled, 5 rejected; 62 censored. Found: amend replacements were counted per replacement order ("replaced by <id>"); fixed to one class `amend_replaced` (detail kept), item P1_reason_fix. |
| P5 opportunity report | 51 parents: 39 cancelled, 6 filled, 1 partly filled, 5 rejected (post-only would take liquidity); observed fill probability 0.118 of parents. |
| P7 funding counterfactual | 2,897 evaluations refused by the funding window (edge not computed), 101 by the funding term, 32 signals shrunk by it. |
