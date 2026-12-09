# N2 size ladder: pre-registration (written 10 Dec 2026, before any N2 run)

Order: the owner's NEXT STEPS block of 9 Dec (late), item N2, in "Optimal Execution Speed: Impact Against Waiting Risk, and Dynamic Control" (pages 27-30), with the owner's decisions D1 to D5.
Host: **Tokyo**, not Singapore. The Singapore key is not loaded on the Mac ("The agent has no identities"), and loading it needs the owner's passphrase. The owner allowed both VMs on 10 Dec. Tree: a new folder holding a frozen archive of the PUSHED heads (outer and core, named in heads.txt). Never ~/cmft, the recorders, or anything a running job reads.
Existing code only. Every switch named below exists and is OFF in v1_20. TEST profile: perp_perp_maker_taker_v1_22. All results are EXPLORATORY, from simulated fills.

## The question
At what hedge size, if any, does a sliced hedge cost less than an immediate one, once both the impact of the whole size and the cost of the extra unhedged time are counted (the "crossover")? Below the crossover the answer stays immediate. The hedge-leg controller is NOT built unless a crossover exists.

## How a hedge of a given size is made (existing code)
- The setup is the S3 / Step 8b pair parent: v1_22; run_step8b.sh with ARM fixed; Bybit leg, hedged on Binance; cost band 15 bps.
- Its slices are sent as capped IOC children on Bybit (`sor.parent.algo.child_tactic=ioc`, the S3 chunks arm), so each filled child at once makes one Binance hedge of the filled size, on the OMS hedge path.
- **Hedge (child) size X:** 100, 250, 500, 1,000, 2,000 and 5,000 SOL. The notional is set by `target_usd` = 95 × SOL count, so the realised size moves with the price; the realised hedge sizes are reported and binned by what was actually hedged.
- **Parent size, raised separately from the child size:**
  - (S) single: the parent is one child (P = X), `algo.slices` = 1;
  - (R) repeated: the parent is USD 500,000 (about 5,300 SOL), with slices = ceil(P / X), each X, spread over the 3,600 s parent;
  - (B) burst: as R, but over 120 s. Buy side only, at X = 250, 1,000 and 5,000.
- **Direction:** a buy parent (the hedge sells) and a sell parent (the hedge buys).
- **Entry and exit:** the parent purpose is `entry` in this pass. An exit parent needs an opening position that both venues and the ledger accept. A smoke run checks that first; if it fails, exit is NOT RUN and the report says so.

## Hedge arms (execution.hedge.schedule, the OMS 9B scheduled hedge; settings ASSUMED 10 Dec 2026, not tuned)
1. **immediate capped IOC:** `fast`, the v1_20 hedge.
2. **capped IOC chunks:** `capped_chunks`, chunk = X / 5 (rounded to the lot), 0.5 s apart; `schedule_round_trip_s` 0.1.
3. **bounded schedule:** `slices`, 5 slices over 2.0 s, `schedule_kappa_h` 1.0 (front-loaded Almgren-Chriss), `schedule_round_trip_s` 0.1.

A schedule that cannot finish inside min(residual clock, breaker net-exposure 5 s) is refused by the existing rule and hedged fast. Such refusals are counted.

## Fixed settings
- Own takes deplete and refill: `own_impact=refill`, `impact.level 0`, `own_refill_tau_s` 3.5 (ASSUMED; N3g has not measured it yet). No price shift (review F11).
- **Margin tiers (owner decision D1):**
  - Bybit: the public table read on 9 Dec (`crypto_MFT_arb_platform/data/margin_tiers/bybit_risk_limit_SOLUSDT_linear_20261209.json`, sha256 074f6ff7..., 35 tiers; "public table, read 2026-12-09; not the account's own").
  - Binance: the ASSUMED three-tier table of the 9 Dec diagnostic (50k: 2% / 1%; 500k: 5% / 2.5%; 1M: 10% / 5%).
  - Capital: 300k on Bybit and 400k on Binance, as in S3.
- `sor.symbol_cap_usd` SOL 1,000,000, so that P = X = 5,000 SOL (about USD 475k) is admitted on either side, with room for the price.

- **Dated note, 10 Dec 2026, 19:15 UTC (smoke run, before any ladder result):** the OMS refuses a hedge schedule together with `hedge_faults.dust_carry next_hedge` (v1_22): "hedge schedule with dust_carry next_hedge is not built (9B)". Every arm, the immediate one included, therefore runs with `hedge_faults.dust_carry=off`, so the arms differ only in the schedule. (Second smoke, 19:16 UTC: the dust keys `dust_alarm_after_s`, `dust_max_notional_usdt`, `dust_max_age_s` and `dust_bound_rule` are refused without next_hedge, so the wrapper passes v1_22's `hedge_faults` block whole, without its `dust_*` keys. Nothing else in the block changes.) At X ≥ 100 SOL no hedge chunk (≥ 20 SOL) is below Binance's minimum, so the carry has nothing to do in this ladder.

## Windows (fixed now, by rule)
- 29 Oct w1 and 30 Oct w2, one window on each of the two days; the S3 / Step 8b windows.
- 30 Oct w1 is left out because of a fact known before this ladder: in S3 the cost band cancelled every capped IOC child there after the run-up (twap completed 16%), so it would make few hedges.
- So there are 2 independent days. A day-clustered interval with two clusters says little; per-day results are shown side by side.
- Run count: S and R: 6 sizes × 2 parent kinds × 3 hedge arms × 2 sides × 2 windows = 144. B: 3 sizes × 3 arms × 2 windows = 18. Total **162**.

## Measures per cell (fixed before any run)
- **Benchmark:** the Binance mid at the hedge's trigger, i.e. the fill of the Bybit child that made it, read from the raw recorded book (s3_report.py `book_mids_at`).
- **Per hedge:**
  - whole-size impact = the sum over its fills of (fill price − Binance mid at that piece's send) × q, signed;
  - cost of the extra unhedged time = the sum over its pieces of (Binance mid at the piece's send − mid at the trigger) × q, signed. Zero for an immediate hedge, apart from the send delay;
  - fees;
  - total = the sum of the three.
  - All in bps of the hedge notional at the trigger mid; + = a cost.
- **Per cell:**
  - mean, p50, p95, p99 and the tail mean beyond p95 of the per-hedge total;
  - completion (hedged base / triggered base);
  - deadline misses (`RESIDUAL_*` breaches and schedule refusals);
  - margin refusals and kill-switch latches;
  - throughput (hedged base per second of the hedge's life);
  - time-weighted unhedged base.
- **Crossover rule:** the smallest X at which a sliced arm's mean total is below immediate's on BOTH days, with the per-hedge bootstrap interval (resampled within a day) of the difference excluding zero on both days, and the p95 not worse. If no X meets the rule: **no crossover**. The answer stays immediate, and the hedge-leg controller is not built.
- Guards (as in S3): a gain on the mean with a loss on p95 or completion is not a gain.

## Not in this pass
Exit parents, if the smoke fails. One-leg parents (an owner decision). Anything that reacts to the price path.
