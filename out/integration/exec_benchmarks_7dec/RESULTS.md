# Three execution benchmarks in the cost chain (owner, 7 Dec: "Yes, add them")

Question put to the owner: "Add CoinRoutes' cost-calculator and two VWAP benchmarks to our cost chain?" Answer: "Yes, add them".

Source of the three definitions: CoinRoutes' public article "HOW You Trade Crypto MATTERS" (3 Feb 2023), read on 7 Dec. It lists five benchmarks. Three are added here:

| Benchmark | CoinRoutes' definition (summarised) | Here |
|---|---|---|
| Cost calculator | a snapshot of every exchange's full book when the order is sent; the cost of taking the best-priced liquidity optimally | the books of every venue of the session except the maker venue, when the hedge intent is created (H2); fee-aware walk for the hedge child's size |
| Interval VWAP | volume-weighted price of all reported trades while the order was active, without fees | public prints on each leg's venue from the signal to the pair's last hedge fill |
| Pre-order VWAP | the same over the 5 minutes before the order | public prints on each leg's venue in the 300 s before the signal |

The other two (far side, mid) are not added: the chain already measures the hedge against the hedge venue's touch (H3) and the signal's prices.

## Reuse note (written before any code)

**EXISTS** (searched `src/crypto_stat_arb` and `src/new_backtest` by name for `vwap`, `cbbo`, `consolidated`, `arrival`, `far_side`, `benchmark`, `split_`, `prints`, and read the cost chain end to end):

| Job | Where it already is |
|---|---|
| One chain per hedge child, written to `session_cost_chain.jsonl` | `metrics._cost_chains` (called by `metrics.shortfall_split(..., chains=)`); the switch `cost_chain` (on in v1_19 to v1_22, off in v1_18) |
| The books of **every** ready venue at each OPPORTUNITY, FILL and HEDGE_CHAIN_OPENED event, 50 levels | `session_replay._cost_chain_after` (`_cc_snaps`). The chain reads only the hedge venue's side today |
| Fee-aware walk over several venues' books, cheapest unit first, with what each venue alone would do | `ems/venue_selector.split_taker` (`TakerVenue`, `SplitResult.average_effective_price`, `.alternatives`). Called by the hedge split in `oms.py`; **no second walk is written** |
| Walk of one book for a size | `metrics._vwap_levels` (stays as it is) |
| Public prints reaching the replay | `session_replay._trade` (after `SimulatedVenueFeeder.on_trade`). Nothing keeps a tape of them: `session._sor_volume` is one running total for the parent schedule, `_participation` keeps volume by price level |
| The dictionary every chain field must be in | `metrics.COST_DICTIONARY`, generated into `docs/metric_dictionary.md`, pinned by `tests/test_shortfall_split.py::CostDictionaryP9` |
| An existing VWAP-over-a-window function | none found (`volume_profile` in `venue_selector` is volume shares by time of day, not a price) |

**CHANGE**

1. `src/crypto_stat_arb/metrics.py`
   - `_cost_chains`: when a chain carries `benchmarks` inputs, each child row gains six fields (below) and a `benchmarks` detail block; the pair row gains the six, quantity weighted. `CHAIN_TERMS`, every existing value and `residual_bps` are unchanged (the benchmarks are comparisons, not parts of the shortfall).
   - `COST_DICTIONARY`: six rows, group "execution benchmarks (7 Dec)", framework heading none.
2. `src/new_backtest/session_replay.py`
   - `_trade`: with `cost_chain` on, each delivered public print is added to a per-venue running tape (time, cumulative quantity, cumulative notional).
   - `_cost_chain`: passes each chain the H2 snapshot's hedge-side levels of every venue except the maker venue with its taker fee, and the four window VWAPs; the manifest's `cost_chain` block gains a `benchmarks` summary.
3. `docs/metric_dictionary.md`: the generated table. `src/new_backtest/profiles.py`: the `cost_chain` switch note.
4. Tests: `tests/test_shortfall_split.py` (hand-calculated benchmarks, both sides; the dictionary carries the six), `tests/test_session_replay.py` (the replay's chain rows carry them).

**No new switch.** They are columns in a post-run report that the `cost_chain` switch already governs (the same choice as the quote-price split of 7 Dec, core 0eb23ac). Effect on profiles: v1_18 (chain off) is untouched, so the 3-hour identity is unaffected; in v1_19 to v1_22 `session_cost_chain.jsonl` rows and the manifest's `cost_chain` block gain fields. No signal, order, fill or P&L figure reads them.

**NEW**

- Function `metrics.window_vwap(ts, cum_qty, cum_notional, t0, t1)`: the VWAP, quantity and print count of the prints in (t0, t1] from a running tape. Nothing existing computes a price over a time window.
- Function `metrics._chain_benchmarks(bench, ...)`: the six fields of one hedge child from the inputs above. It calls `split_taker` for the walk and holds only the comparisons; kept out of `_cost_chains` so that function's loop stays readable.
- Tuple `metrics.BENCHMARK_TERMS` (the six names).
- No new file, no new class.

**The six fields** (bps of the maker fill price P; positive = cost to us; sgn = +1 for a maker buy):

| Field | Definition |
|---|---|
| `vs_cost_calculator_bps` | sgn x (cost-calculator price - our hedge price), both moved by the taker fee: what a perfect router over all hedge-side books at H2 would have got, against what the hedge child got |
| `cost_calculator_routing_gain_bps` | sgn x (cost-calculator price - the routed venue alone on the same books): what splitting across venues would add; 0 by construction when the session has one hedge venue |
| `maker_vs_interval_vwap_bps` | sgn x (P - maker venue's interval VWAP) |
| `hedge_vs_interval_vwap_bps` | sgn x (hedge venue's interval VWAP - hedge average fill) |
| `maker_vs_pre_vwap_bps` | sgn x (P - maker venue's pre-order VWAP) |
| `hedge_vs_pre_vwap_bps` | sgn x (hedge venue's pre-order VWAP - hedge average fill) |

The four VWAP fields are before fees, as CoinRoutes defines them. A window with no print gives no value (null), never 0.

**Known limits, stated before building**

- With one hedge venue (Bybit maker, Binance hedge: every run on 29 Oct) the cost calculator walks one book, so `vs_cost_calculator_bps` equals `routing_drift_bps + execution_walk_bps` plus the fee difference of the hedge leg. It carries new information only with three venues (3 Dec, v1_22).
- Our hedge is an immediate IOC, so the "interval" is the life of the pair (signal to last hedge fill), not the life of the hedge order: a window of the hedge order alone is a few milliseconds and would hold no print.
- Times are the replay's arrival times (the clock the chain already uses). A print that arrives with an earlier time than the one before it is placed at the later time, and counted.

## What was built (as the note says)

- Core `metrics.py`: `BENCHMARK_TERMS`, `window_vwap`, `_chain_benchmarks`; `_cost_chains` adds the six fields and a `benchmarks` detail block to a child row whose chain carries the inputs, the six to the pair row (only when every child has a value), and `chain_benchmarks` (children with a value, their quantity, the quantity-weighted mean) to the result; six `COST_DICTIONARY` rows.
- Outer `session_replay.py`: the print tape in `_trade` (with `cost_chain` on), the inputs in `_cost_chain`, a `benchmarks` block in the manifest's `cost_chain`; `profiles.py` (the `cost_chain` note); `docs/metric_dictionary.md` (the generated table: 54 rows to 60).
- Tests: `tests/test_shortfall_split.py` (3 new in `CostChainP3`, one assertion in `CostDictionaryP9`), `tests/test_session_replay.py` (1 new).
- Backup: `crypto_MFT_arb_platform/_backups/exec_benchmarks_20261206T210202/`.

## Gates

- Tests (`gates/test_files.txt`, 99 files, `-n 4`, five full-day replays running beside them): 2,977 passed, 3 failed, 2 skipped, 13 xfailed. The three failures are recorder timing tests in `test_live_feed_a9.py`. That file alone, still under the same load: 32 passed, 1 failed (`RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`). The same test failed under load in the three earlier gate runs of 7 Dec and passes on a quiet machine; this change does not touch the recorder.
- The 14 chain tests pass (`test_shortfall_split.py`, the chain tests of `test_session_replay.py`).
- v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h`: 26/26 equal (v1_18 has the chain off).
- G0: PASS (31 pass, 0 fail).
- G1 and G3 not run (owner's gate rule of 1 Dec).
- Another session's uncommitted work was in the tree during the gates (v1_20 with `maker.fill_lot_floor: true`, `tests/test_feed_health.py`, `CLAUDE.md`, `GATES.md`, one line of `profiles.py`). Not part of this commit.

## Before and after (v1_20, full 29 Oct day, 1 SOL clip)

EXPLORATORY. v1_20 (profile sha 9ee95a23, `maker.fill_lot_floor` held off in both), 29 Oct full day, 1 SOL clip, fees maker 1.0 / taker 1.7 bps (Binance hedge), Mac. Simulated fills.

- Before = `out/integration/time_stop_close_7dec/runs/off`, started on the old code. After = `runs/after` (`run_after.sh`), started with the benchmark code in the working tree (heads 1577bb9 / 879bb95 plus the then uncommitted change, now core 2b75d78 / outer 88deb99). Run once each, not twice.
- `compare_sessions` over 33 files: 31 equal. `session_cost_chain.jsonl` and `session_manifest.json` differ, and the settings hash (the case label).
- The 11 cost-chain rows are the same in every field the before run has; the after rows add seven fields (the six benchmark terms and the `benchmarks` detail block). The manifest differs by the benchmark block, the cost-chain pair rows that carry the new terms, and the run identity.
- Same end state: 0.4 SOL a side, −0.0837 USDT at mids, 50,986 ledger events.

The benchmarks on this day (11 hedge children, 4.4 SOL, quantity weighted, bps of the maker fill price, positive = cost):

| Benchmark | Mean (bps) | Children with a value |
|---|---|---|
| Hedge fill against the cost calculator at the hedge decision, both after the taker fee | 2.91 | 11 of 11 |
| Routing gain of the cost calculator over the routed venue | 0.00 | 11 of 11 (one hedge venue: 0 by construction) |
| Maker fill against the interval VWAP | 0.00 | 11 of 11 |
| Hedge fill against the interval VWAP | 1.93 | 11 of 11 |
| Maker fill against the pre-order VWAP (300 s before the signal) | −26.28 | 11 of 11 |
| Hedge fill against the pre-order VWAP | 26.42 | 11 of 11 |

Reading: the two pre-order figures are the price move between the 300 s window and the trade, with opposite signs on the two legs; their sum (0.15 bps) is what is left for the pair. Eleven children on one day is a mechanics check, not a measurement.

Prints on the tape: Binance 2,187,529, Bybit 544,531; none placed at a later time. The after run began before the partly hedged pairs change (core f17ebb6), so its manifest has no `partial_pairs` block.

Aggregates: `compare_before_after.json`.

## Three-venue day (3 Dec recording, Tokyo host)

Core 2b75d78, outer 88deb99 (frozen archive). Profile: `perp_perp_maker_taker_v1_21` with three venues by per-run settings. Switches on: `cost_chain`. Data window: the 3 Dec three-venue recording. Host: Tokyo. Each run once (not the twice-with-equal-hashes of the later VM rule). EXPLORATORY, mechanics only: 3 Dec carries the recorder's rotation stall (5% of the day).

| Run | Orders | Fills | Hedge children | Hedged SOL | End position | Equity (USDT) |
|---|---|---|---|---|---|---|
| 1 SOL clip | 207 | 36 | 18 | 15.2 | flat | −0.0392 |
| 735 SOL clip | 0 | 0 | 0 | 0 | flat | 0 |

1 SOL clip, quantity-weighted means, in bps of the maker fill price (positive = cost):

| Benchmark | Maker leg | Hedge leg |
|---|---|---|
| Against the cost calculator | | 2.55 |
| Routing gain of the cost calculator | | 0.00 |
| Against the interval VWAP | −0.07 | 1.97 |
| Against the pre-order VWAP | −4.80 | 1.79 |

- The routing gain is 0.00 on real three-venue books: Binance was the cheaper hedge book for every child (taker fee 1.7 bps against OKX's 5.0 bps), so the calculator's best venue was the venue used.
- 18 children is too few for any conclusion on size.
- The 735 SOL clip never entered: no order and no fill.

## Not done

- Paper sessions do not write the chain (as before), so they have no benchmarks.
- The two three-venue runs were not repeated for a decision-hash check.

## Added in this order

- New files: none in `src/`. Results: this file, `run_after.sh`, `gates/`.
- New classes: none.
- New functions: `metrics.window_vwap` (VWAP of the prints in a time window: nothing existing prices a window); `metrics._chain_benchmarks` (the six comparisons of one hedge child; the walk itself is `split_taker`). Tests: `test_benchmarks_are_hand_calculated_for_a_buy_maker_with_two_hedge_side_books`, `test_with_one_hedge_venue_the_cost_calculator_is_the_chain_from_h2_and_the_signs_hold_for_a_sell_maker`, `test_books_that_cannot_fill_the_size_give_no_cost_calculator_value_and_window_vwap_keeps_its_edges`, `test_cost_chain_rows_carry_the_execution_benchmarks`.
- New constant: `metrics.BENCHMARK_TERMS`.
