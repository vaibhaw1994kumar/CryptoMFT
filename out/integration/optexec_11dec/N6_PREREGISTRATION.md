# N6 and N3 held-out: pre-registration (11 Dec 2026, written and committed before any walk, fit or evaluation)

Research only. Nothing here is built into the core or read by any run. All N6 figures will be EXPLORATORY (offline simulated resting fills from recorded public prints, fill rule unvalidated); all N3 figures OBSERVATIONAL.

## 1. Split by date (owner 11 Dec: "Run with five days")

| Role | Day | Recording | Host clock |
|---|---|---|---|
| FIT | 29 Oct 2026 | e9b81728 (live_sessions), 09:57-24:00 UTC | the recording host's receive time |
| FIT | 30 Oct 2026 | 93e115d7 | as recorded |
| FIT | 2-3 Dec 2026 | Tokyo `rec3v` (three venues), 2 Dec 19:32 to 3 Dec 17:56 UTC | Tokyo receive time |
| HELD OUT | 3-4 Dec 2026 | Singapore `rec3v_sg`, 3 Dec 18:01 to 4 Dec 18:01 UTC | Singapore receive time |
| HELD OUT | 7-8 Dec 2026 | Singapore `rec3v_sg7`, 7 Dec 07:34 to 8 Dec 07:34 UTC (Bybit 502 reconnects: gaps reported and censored) | Singapore receive time |

- This meets N6's own minimum (3 fit + 2 held-out days) and is BELOW the owner's 9 Dec rule D3 (at least seven full days, split fit / selection / holdout). There is no selection day: every setting below is fixed here, nothing is selected after a run.
- Embargo: 2-3 Dec ends 5 minutes before 3-4 Dec begins. Held-out episodes of 3-4 Dec starting in its first hour (before 19:01 UTC) are dropped.
- Only Bybit (the parent's venue) and, for N3, Binance are read; OKX events are skipped.

## 2. N6 setup

- Parent (as S4, 8 Dec): BUY 735 SOL on Bybit SOLUSDT perp within 3,600 s; one episode starts every 600 s (episodes overlap). 735 SOL is about 73k USD in October and about 49k USD in December; the quantity is kept, not the notional.
- Primary configuration (the one the decision reads): 8 decision points x 4 quantity levels. Secondary, reported only: 4 x 4. Cut: 8 quantity levels (8 Dec: 4 and 8 levels gave the same held-out cost to 0.02 bps at both step counts; that held-out day, 30 Oct, is now a fit day).
- Actions: -1, 0, +1, +2, +5 ticks from our own touch for all that is left; the rest at the end of the horizon is taken across the levels read (10 a side).
- State: decision points left, units left, spread bucket (1 tick / wider), take-cost bucket (cost of taking the units left now, IN TICKS from the mid, above or below the fit days' median at that quantity level).
- Reward: cost in bps of qty x arrival mid, fees in (+ = a cost). Fees: v1_20 `bybit_perp_supreme_vip`, maker 0.00, taker 3.00 bps. Delay 5.9 ms = 0.90 ms host processing (MEASURED, `timing.processing_ms` strategy, Tokyo 13c) + 5.0 ms order entry (ASSUMED, `tokyo_host_measured`). The feed delay is already in the receive-time tape and is not added.
- Shrinkage: each (state, action) mean is shrunk toward its parent (steps left, units left, action; pooled over the two market buckets at that step): (n x cell + k x parent) / (n + k), k = 20 episodes (ASSUMED), at every backward step before V is taken.
- Censoring: a resting order that does not fill is never counted as filled at its limit (it carries to the next state or the end take). An episode whose window [t0, t0 + 3,600 s + one step] holds a Bybit book-tape gap over 5 s, or a change of the Bybit stream's connection epoch, is censored in every arm, in the fit and in the evaluation, and counted.
- Arms on each held-out day, same episodes: the table; `twap_offline` (the due quantity of an even schedule rests at our touch each step); the formula (`venue_selector.adaptive_child` offline: sigma = 1 s changes of the Bybit mid over the 30 s before the decision (`AdverseFeatures.vol_abs`); eta = `book_eta` on the Bybit asks at the fixed child size 735 / steps; lambda = 3 eta0 / (sigma0^2 T0^2) with eta0 and sigma0 the MEDIANS over the fit days' decisions and T0 = 3,600 s (ASSUMED: at normal inputs the formula spreads over the whole hour); delta 1, discrete urgency; lot 0.1 and minimum notional 5 USD from `published_rules()` (current, not historical); the child rests at our touch for one step, as twap; a missing input falls back to twap's due quantity, counted); the best constant (the constant action with the lowest mean in-sample cost over the FIT days, chosen there, then reported held out); every constant and the sweep, reported only.
- Primary measure, N1a: implementation shortfall per parent, bps of qty x arrival mid, fees included, unfilled quantity marked at the end-of-horizon mid. By construction the end take completes every parent, so the unfilled term is 0 and completion is 1 in every arm; the quantity beyond the 10 levels read (priced at the last level read) is counted as "depth short" instead.
- Beside it: cost per completed unit (equal to the shortfall here), completion, p95 of the shortfall, fee bps, maker share, share taken at the end.
- Intervals: per held-out day, the paired difference table - arm per episode, percentile bootstrap resampling 2-hour blocks of episode start (episodes overlap by up to an hour), 10,000 resamples, seed 7. Pooled over the two held-out days: a two-stage bootstrap (days, then blocks within a day); 2 independent days, so the pooled interval is descriptive only.
- Decision rule (N6 condition, read on the primary configuration): MET only if, on EACH held-out day separately, against BOTH twap_offline and the formula: the mean of (table - arm) < 0, the upper end of its 95% interval < 0, and no guard loses (table p95 <= arm p95; table completion >= arm completion). Anything else: NOT MET. A gain on the primary with a loss on a guard is not a gain. Either way the core switch is not built in this order.

## 3. N3 held-out check (the 10 Dec FIT numbers against 3-4 Dec and 7-8 Dec)

Same code and settings as 10 Dec (`impact_fit` functions; dt 0.1 s, k 10 bps, every validity bit; 600 s blocks; 2,000 draws, 1,000 for `cross_venue_close`; seed 1), on 100 ms grids of the held-out days made by `impact_prep.prep_capture --validity` (the same walk that writes the N6 tape).

| Quantity | FIT (29 Oct) | Held-out number |
|---|---|---|
| Binance depth form, a = 0 | b 2.90 [2.07, 3.96], delta 0.44 [0.40, 0.48] | `fit_power` / `bootstrap_power` on each held-out day; plus the FIT curve scored on each held-out day against the null (`compare_forms`) |
| Delay drift after a Bybit print at our quote (Binance mid, "after") | 0.226 [0.188, 0.264] at 0.1 s; 0.829 [0.692, 0.951] at 1 s; 1.004 [0.878, 1.136] at 10 s | `print_moves` + `move_cell` |
| Gap half-life, 1 s bins | 9.6 s [3.4, 15.6] | `cross_venue_close(gap_decay=True)` |
| Own refill | NOT IDENTIFIED (missing share leaves [-0.1, 1.1]) | `sweep_refill_samples` + `refill_tau`, Q >= 100 SOL (a second walk; run last; cut to one day if time is short, and said so) |

Rule per quantity and day: HOLDS if the held-out point estimate lies inside the FIT 95% interval; CONSISTENT if not, but the two 95% intervals overlap; FAILS otherwise. Refill HOLDS if the held-out status is again NOT IDENTIFIED. A fit holds overall only if it holds on both held-out days. Caveat fixed in advance: the held-out days are on Singapore's receive clock and the FIT day was not; the 0.1 s drift and the gap half-life depend on each host's feed delays, so a failure at 0.1 s may be the host, not the market.
