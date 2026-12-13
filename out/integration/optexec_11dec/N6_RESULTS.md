# N6 learnt table on several days, and the N3 held-out check (11 Dec 2026)

Owner, 11 Dec: "The multi-day fit and held-out test (N6) and the N3 held-out check, we can do it on singapore vm as it already has multiple days data for Binance and Bybit"; then "Run with five days". Research only: nothing in the core, no switch, nothing adopted. Every figure is EXPLORATORY (offline, simulated resting fills from recorded public prints; fill rule unvalidated) or OBSERVATIONAL (N3).

## Reuse note (written before any code)

How I searched: read `new_backtest/impact_prep.py` (S4: `book_tape`, `s4_period`, `_s4_buckets`, `s4_learnt_table`, `s4_evaluate`, CLI `learnt-table`; `prep_capture`, `arrival_samples`, `sweep_refill_samples`) and the N3 part of `new_backtest/impact_fit.py` (`n3_walks`, `n3_tables`, `runs_of`, `fit_power`, `bootstrap_power`, `compare_forms`, `print_moves`, `move_cell`, `cross_venue_close(gap_decay=)`, `refill_tau`, `shrunk_cells`); core `ems/venue_selector.py` (`adaptive_child`, `book_eta`), core `session._sor_adaptive` (how the formula's inputs are built), core `strategies/edge.AdverseFeatures` (the 30 s volatility), `simulation/latency_model.py` (what is measured), `new_backtest/session_replay.iter_recorded_events` / `_feed_venue` / `dated_ticks` / `published_rules`; `git show HEAD:` the 8 Dec S4 wrapper and results. `grep` for importers of `impact_prep` / `impact_fit`: none on the replay path (only `tests/test_impact_fit.py`), so the v1_18 identity is not touched. A trial `book_tape` on six parts of the 3-4 Dec three-venue recording failed: `prep_capture` raises `StopIteration` on the first OKX event (`SessionReplay._feed_venue` has no OKX name).

| Job | EXISTS | CHANGE | NEW |
|---|---|---|---|
| Walk a three-venue recording (OKX events present) | `impact_prep.prep_capture` (the one walk every research reader uses) | Events of a venue the replay does not feed are skipped before the samplers tick, and counted (`skipped_other_venue`). A two-venue recording has none, so its output is unchanged (tested). | none |
| One walk per day giving both the S4 tape and the N3 100 ms grid | `book_tape` (observer of `prep_capture`), `prep_capture(out_npz, validity=True)` | `book_tape(capture_npz=None)`: when given, the same walk also writes the validity grid. `book_tape` also records the times at which the tape venue's stream changed `connection_epoch` (`epoch_t`), for censoring. Without the argument the tape is the same (plus the new key). | none |
| Fit on several days | `s4_learnt_table(tape, ...)`: one tape | `tape` may be a list of tapes (one per recording); an episode never spans two. Opt-ins, each off by default so the 8 Dec numbers reproduce (tested): `shrink_k` (sparse cells shrunk toward the parent cell), `censor_gap_s` (censoring, below), `cost_unit="ticks"` (take-cost bucket in ticks, below). | none |
| Shrink sparse cells | `impact_fit.shrunk_cells` and core `fit_adverse_table` shrink (n x cell + k x parent) / (n + k), but only over the adverse table's own dimensions (vol, flow, spread) of a print sample; it cannot take a (state, action) value of a backward induction. | The same formula inside `s4_learnt_table`, applied at each backward step before V is taken; parent = (steps left, units left, action) pooled over the two market buckets at that step. | none (a few lines in the existing function) |
| Unfilled resting orders censored, never filled at their limit | `s4_period` already never credits an unfilled rest (fills need a recorded print through the price, or at it after the queue ahead; cancels ahead never credited); the remainder carries to the next state or the end take. Not handled: a recording outage, where no print looks like "not filled". | `censor_gap_s`: an episode whose window holds a book-tape gap longer than that, or a change of the venue stream's connection epoch, is censored in every arm (excluded, counted), in the fit and in the evaluation. | function `_s4_episodes` (the episode list with the censoring and the embargo; used by fit and evaluation, so the rule is written once) |
| Take-cost bucket | `_s4_buckets`: cost of taking the units left now, in bps | opt-in `cost_unit="ticks"`: the same walk in ticks from the mid. SOL is about 99 USD in October and about 66 in December (one tick 1.0 vs 1.5 bps), so a bps cut pooled over both puts December in "high" (N3 recorded the same failure for its spread regime). | none |
| Fees and measured delay in the reward | `s4_period` / `s4_learnt_table` take maker / taker bps and one delay | none; the run gives the v1_20 fees and the delay 0.90 ms host processing (MEASURED, `timing.processing_ms` strategy, Tokyo 13c) + 5.0 ms order entry (ASSUMED, `tokyo_host_measured`). The feed delay is already in the receive-time tape, so it is not added. | none |
| The formula arm | core `venue_selector.adaptive_child` and `book_eta`, built from inputs by `session._sor_adaptive` (sigma: `AdverseFeatures.vol_abs`, 1 s changes over 30 s; eta: `book_eta` at the fixed child size; lambda = 3 eta0 / (sigma0^2 T0^2)) | `s4_evaluate(formula=...)`: a policy "formula" that calls `adaptive_child` offline at each decision with inputs built as `_sor_adaptive` builds them (one-leg: the Bybit mid and the side the child takes), resting the child at our touch for dt as `twap_offline` does; a fallback takes twap's due quantity, counted. Also: censoring and embargo through `_s4_episodes`, a depth-short count. Core functions are called, not copied. | function `s4_formula_inputs` (eta0 and sigma0: medians over the fit days' decisions) |
| Day-clustered intervals | the hour-block bootstrap inside the `learnt-table` CLI (`block_boot`, a closure) | moved to module level as `s4_block_boot` with a block length and an optional day key (two-stage: days, then blocks); the `learnt-table` CLI calls it with its old settings (same numbers). | function `s4_block_boot` (moved code) |
| Several days through one entry point; tapes saved | CLI `learnt-table` (one fit day, one held-out day, walks both each run) | none to it | CLI `n6-tape` (one walk of one day: the tape npz and the grid) and `n6` (fit on the fit tapes, evaluate on each held-out tape, the decision rule) in `impact_prep.main`; function `n6_run` |
| N3 held-out check | `n3_tables` (FIT / SELECT only), `runs_of`, `_rows8`, `fit_power`, `bootstrap_power`, `compare_forms`, `print_moves`, `move_cell`, `cross_venue_close(gap_decay=True)`, `sweep_refill_samples`, `refill_tau`; the sweep finding inside `n3_walks` | the sweep finding moves out of `n3_walks` into `_n3_sweeps` (same code, same numbers) so the held-out walk does not write it twice | functions `n3_holdout` (the same quantities on the held-out days with the same functions and settings) and `n3_holdout_verdict` (fit vs held-out against the pre-registered rule); CLI `impact_fit n3-holdout` |

New source files: none. New classes: none.

Added while coding, inside the jobs above (named here after the code, before any run): `_s4_formula_sigma_eta` (the formula's sigma and eta at one decision, shared by `s4_formula_inputs` and the formula arm), `n6_save_tape` / `n6_load_tape` (the tape npz and its meta: hours, gaps, reconnects), `_n6_summary` (the measures per arm), constant `N6_LABEL`; in `impact_fit.py`: `_n3_refill_classes` (the per-class refill summary as `n3_tables` computes it), `_n3_classify` and constants `N3_HOLDOUT_H`, `N3_HOLDOUT_RULE` (the pre-registered rule). `s4_period`'s take-all result gains a `depth_short` key (the quantity beyond the levels read). The SDK's generated files (`src/cryptomft_sdk/costs.py`, `docs/sdk_surface.md`) were regenerated with `python -m cryptomft_sdk._generate`, as the SDK surface test requires for new public names.

## Changes made before any evaluation (12 Dec)

1. **Memory.** `impact_prep.Sampler` keeps flat typed arrays instead of Python lists. A full day took 2.4 GB or more, over the free memory of the Singapore host; it now takes about 0.7 GB. Checked on the whole 2-3 Dec recording, old code against new, on Tokyo: 10 tape arrays and 34 grid arrays, none differ.
2. **Order of the tape (a defect in `book_tape`).** The three-venue recordings are not in receive-time order across venues: 2-3 Dec steps back 12,989 times at second boundaries, median 0.10 s, p99 0.26 s, largest 0.90 s. `book_tape` took a snapshot whenever the second DIFFERED from the last one, so that tape held 106,664 rows for 80,686 seconds, out of order, and the fit and the evaluation look rows up by time. It now takes a snapshot only when a new second is reached. `n6_load_tape` keeps the same rows of a tape already written (tested; the 29 Oct tape, which is in order, is unchanged, so the 8 Dec S4 numbers are not affected).
3. **What stays.** The 100 ms grid is written on a rising clock and is in order. At a grid time a late event of the other venue is not yet in the book, so on the three-venue days the grid's short horizons (0.1 s) carry that extra error; the pre-registration already says a failure at 0.1 s may be the host, not the market.
4. **Where the days were read.** 29 and 30 Oct on the Mac, 2-3 Dec on Tokyo (its copy to Singapore stopped in a Mac reboot), the two held-out days on Singapore. Same code, checked by sha256. No setting of the pre-registration changed.

## Data read

| Day | Role | Host | Hours | Bybit reconnects | Bybit book gaps over 5 s | Episodes censored / embargoed / used |
|---|---|---|---|---|---|---|
| 29 Oct | fit | Mac | 14.05 | 0 | 6 | 12 / 0 / 66 |
| 30 Oct | fit | Mac | 24.00 | 0 | 3 | 9 / 0 / 129 |
| 2-3 Dec | fit | Tokyo | 22.41 | 0 | 0 | 0 / 0 / 128 |
| 3-4 Dec | held out | Singapore | 24.00 | 8 | 0 | 39 / 6 / 93 |
| 7-8 Dec | held out | Singapore | 24.00 | 7 | 1 (16.4 s) | 33 / 0 / 105 |

Files fetched to the Mac were checked by sha256. The 2-3 Dec tape is the re-walk with the fixed code; the repaired old tape is identical to it. Tape hashes: `n6/tapes.sha256`.

## N6 verdict: NOT MET (13 Dec 2026)

EXPLORATORY: offline, simulated resting fills from recorded public prints, fill rule unvalidated. BUY 735 SOL on Bybit SOLUSDT in one hour, fees maker 0.00 / taker 3.00 bps (v1_20), delay 5.9 ms. Fit on three days, read on two. Command: `run_n6.sh`; code: impact_prep at outer 5a61d84, the rest outer e3e5fd1 / core 085b6c6. Full output: `n6/n6_result.json`.

Primary configuration (8 decision points x 4 quantity levels), shortfall per parent in bps of the arrival mid, fees in (+ = a cost):

| Arm | 3-4 Dec mean | p95 | 7-8 Dec mean | p95 |
|---|---|---|---|---|
| learnt table | 3.13 | 9.9 | 3.30 | 28.8 |
| TWAP (offline) | -13.57 | 91.8 | -9.94 | 50.9 |
| formula | -10.31 | 63.7 | -7.81 | 50.8 |
| best constant on the fit days (+1 tick) | 3.93 | 5.0 | 2.98 | 3.9 |
| take it all at once | 4.41 | 5.4 | 4.38 | 5.3 |

| Table minus | 3-4 Dec | 7-8 Dec | Pooled (2 independent days, descriptive) |
|---|---|---|---|
| TWAP | +16.70 [-0.11, +29.35] | +13.23 [+0.70, +26.85] | +14.86 [+5.03, +24.62] |
| formula | +13.43 [+2.85, +22.41] | +11.10 [+0.06, +22.77] | +12.20 [+4.67, +19.70] |
| best constant | -0.80 [-2.26, +1.27] | +0.32 [-1.53, +2.30] | -0.21 [-1.64, +1.30] |
| take at once | -1.28 [-3.68, +1.44] | -1.08 [-2.96, +0.87] | -1.17 [-2.77, +0.42] |

The table fails the first check (a lower mean) against both arms on both days. It passes the p95 guard everywhere, and completion is 1 in every arm by construction. The secondary configuration (4 x 4) gives the same verdict. **The core switch `learnt_policy` is not built.** The table is also not told apart from a fixed "+1 tick" rule or from taking the whole order at once.

### How much of this is the price move (POST-HOC, written after the verdict; decides nothing)

The price fell on four of the five days (2-3 Dec -6.6%, 3-4 Dec -6.6%, 7-8 Dec -4.3%, 29 Oct -4.7%). A buyer who waits gains in a falling market. In the held-out hours used, the mean hourly move was -34.0 and -24.2 bps, and 70% and 60% of the hours fell. The table trades almost at once, so it took none of that; TWAP and the formula took about half and a third of each hour's move.

| | 3-4 Dec, falling hours | rising hours | at zero move (line fit, no interval) | 7-8 Dec, falling | rising | at zero move |
|---|---|---|---|---|---|---|
| table | 3.05 | 3.30 | 3.30 | 2.19 | 4.95 | 3.95 |
| TWAP | -36.8 | +40.4 | 1.83 | -30.9 | +21.5 | 1.12 |
| formula | -26.6 | +27.4 | -0.16 | -23.8 | +16.2 | 0.28 |

- So the 11 to 17 bps gaps above are mostly the direction of these two days, NOT evidence that TWAP or the formula executes 11 to 17 bps better. In rising hours both lose to the table by 11 to 37 bps.
- With the hour's move taken out, the table still costs more than both (about 1.5 to 3.7 bps), so it does not win that way either. That figure has no interval.
- The formula trades ahead of TWAP and carries less of the move: p95 63.7 against 91.8 on 3-4 Dec, the same on 7-8 Dec.
- **For the five-day TWAP test:** the same days and the same per-order measure are used there, so a difference between two arms that buy at different speeds will be led by the hour's price move. Script: `n6/n6_posthoc_price_move.py`; output: `n6/n6_posthoc_price_move.json`.

## N3 held-out check (OBSERVATIONAL; `n6/n3_verdict.json`, all parts)

| Quantity | FIT 29 Oct | 3-4 Dec | 7-8 Dec | Verdict by the registered rule |
|---|---|---|---|---|
| Binance depth form, b | 2.90 [2.07, 3.96] | 2.94 [2.40, 6.09] | 3.63 [2.82, 6.40] | HOLDS, both days |
| Binance depth form, delta | 0.44 [0.40, 0.48] | 0.37 [0.33, 0.55] | 0.49 [0.43, 0.67] | CONSISTENT, both days |
| Delay drift at 0.1 s, bps | 0.23 [0.19, 0.26] | 0.51 [0.48, 0.54] | 0.47 [0.43, 0.51] | FAILS, both days |
| Delay drift at 1 s | 0.83 [0.69, 0.95] | 1.50 [1.41, 1.59] | 1.40 [1.29, 1.52] | FAILS, both days |
| Delay drift at 10 s | 1.00 [0.88, 1.14] | 1.67 [1.55, 1.80] | 1.38 [1.27, 1.50] | FAILS, both days |
| Gap half-life, 1 s bins | 9.6 s [3.4, 15.6] | 2.0 s [1.4, 2.6] | 1.9 s [1.7, 2.2] | FAILS, both days |
| Own refill, Q >= 100 SOL | NOT IDENTIFIED (34,041 sweeps used) | NOT IDENTIFIED (81,022) | NOT IDENTIFIED (57,260) | HOLDS, both days: again no refill time can be read |

- The depth form carries over. The 29 Oct curve, unchanged, beats the null on both days, but by little: mean absolute error 0.715 against 0.749, and 0.538 against 0.558 bps.
- The delay drift is 1.4 to 2.3 times the 29 Oct value. **The 29 Oct numbers understate the cost of a late hedge.** One possible part of it, not tested: SOL went from about 99 to about 66 USD, so one tick is about 1.5 times as many bps. The registered caveat (another host's clock) covers 0.1 s, not 1 s and 10 s.
- The gap between the venues closes about five times faster than on 29 Oct. The registered caveat applies: this also depends on each host's feed delays.

## Cut or not done

- 8 quantity levels (cut in the pre-registration). Five days, not the seven of the 9 Dec rule D3. No selection day.
- Own refill: ended on Singapore 13 Dec 10:28 UTC, both days rc 0, files checked by sha256. "HOLDS" means only that it is again NOT IDENTIFIED: after a large sweep the depth in the band moves for other reasons (price moves) more than it refills, so public data gives no refill time on any of the three days.
- Gates for 5a61d84: tests/test_impact_fit.py 90 passed and 1 skipped on the committed state; G0 PASS. impact_prep is not on the replay path, so the v1_18 identity was not run. The full suite, G1 and G3 were not run.

## Added in this order

- New files: `N6_PREREGISTRATION.md`, `N6_RESULTS.md`, `run_n6.sh` (the fixed command), `n6/` (outputs, and the post-hoc script `n6_posthoc_price_move.py`, used once). New classes: none.
- New functions, `impact_prep.py`: `s4_formula_inputs` and `_s4_formula_sigma_eta` (the formula's inputs offline), `n6_run`, `n6_save_tape`, `n6_load_tape`, `_n6_summary` (several days through one entry), `s4_block_boot` (moved out of the CLI), `_ks_row`, `_np1` (flat arrays for memory).
- New functions, `impact_fit.py`: `n3_holdout`, `n3_holdout_verdict` and their small helpers (the held-out check), `_n3_sweeps` (moved out of `n3_walks`).
- Changed on 12 Dec: `book_tape` (one snapshot per second, in order) and `Sampler` (memory), with one new test.

