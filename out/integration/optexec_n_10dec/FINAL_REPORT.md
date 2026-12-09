# Final report: optimal execution N-block (N0-N7, D1-D5) and the restart fixes, 10 Dec 2026

The orders:
- the owner's NEXT STEPS N0-N7 (revised 9 Dec), with the paper "Optimal Execution Speed: Impact Against Waiting Risk, and Dynamic Control";
- OWNER DECISIONS D1-D5 (9 Dec);
- 10 Dec: "Implement all steps with your recommendation";
- later on 10 Dec: "fix the three restart defects", "close it" (N2), then "cut short N5 as well, accelerate", "Accelerate and cutshort N5" and "just cut them short".

Every replay figure is EXPLORATORY: simulated fills, the v1_22 TEST profile, SOLUSDT, Bybit Supreme 0.00/3.00 bps, Binance VIP 9. Every N3 figure is OBSERVATIONAL.

Details are in `N_RESULTS.md`, `n3/N3_RESULTS.md` and `../sor_ems_build_7dec/step24_restart/RESULTS.md`.

## Bottom line
- **Nothing is adopted.** Neither the paper's controller corrections (N4, tested in N5) nor hedge slicing (N2) beat the simple schedule on the data we have:
  - **N5:** no N4 arm is cheaper than twap per acquired unit in more than one window. Measured waiting risk gives the same result as no urgency at all.
  - **N2:** slicing a hedge below 1,500 SOL gains nothing (±0.1 bps). Above that, too few hedges were run to decide.
- **The one new effect is in completion, not cost.** On 30 Oct w1 the liquidity-timing arms bought 91-92% of the parent, against twap's 16%, at about 0.2 bps more per unit. It is one window and in-sample.
- **Everything buildable is built, tested and pushed, with every new switch OFF.** Pinned v1_20 is unchanged.
- **N6 and the N3 held-out test are blocked:** no seven recorded days exist (D3).

## Step by step
| Step | Status | Result | Commits |
|---|---|---|---|
| N0 preflight | DONE | Five differences between framework v2 and the code. The main one: Tier 2 fits the peak mid move, not an average cost (fixed in the N7 labels). | 28e1ebd |
| N1 re-measure of the 36 S3 runs | DONE | S3 verdict unchanged: no arm beats twap on both days. Fills reconcile exactly (36/36). The kill-switch latches were the ASSUMED tier table, which D1 removes. | 28e1ebd |
| N2 hedge size ladder | CUT by owner at 66 of 162 cells, all 29 Oct | NOT DECIDABLE. No gain below 1,500 SOL. Slices look cheaper only at 1,500 SOL and up (n = 4 and 1). The hedge-leg controller stays NOT BUILT. | 049746c |
| N3 measurements | DONE except the held-out test | Binance depth form b 2.90, δ 0.44. Gap half-life 9.6 s. Delay drift 0.23 / 0.83 / 1.00 bps at 0.1 / 1 / 10 s. Own refill NOT IDENTIFIED (3.5 s stays ASSUMED). | 04d6648 |
| N4 controller corrections | DONE, switches OFF | Liquidity timing, measured risk, delay drift, arrival depth, depth form, cross-venue record. 384 tests; v1_18 identity 26/26; G0; the 8 Dec runs reproduce 30/30 with the switches off. | core 1d2b768, outer bfae3ef |
| N5 replay of the N4 arms | CUT by owner 3 times; 12 cells | Nothing adopted (see Bottom line). | da075ea |
| N6 | BLOCKED | Needs at least 3 fit days and 2 held-out days of recording. | none |
| N7 cost dictionary labels | DONE | Framework v2 headings in `metrics.COST_DICTIONARY`; Tier 2 relabelled "peak mid move". | core 1ebf32a, outer 88049f0 |
| D1 margin tiers | DONE | Bybit public table read 9 Dec (35 tiers, pinned); Binance ASSUMED 3-tier. | 69a3f33 |
| D2 Tokyo disk | DONE, then stopped (D2d) | 3.70 GB of finished folders became 0.79 GB; 7 GB free, against about 70 GB needed for recording. | 69a3f33 |
| D3 recording | NOT STARTED | Singapore: the key is not loaded. Tokyo: no room. | none |
| D4 / D5 | DONE | D4 = N1 and N3 (no core change); D5 = N7. | as above |

## Restart defects (Step 2.4)
| Finding | Status | Switch (absent = off everywhere) | Commits |
|---|---|---|---|
| 1. The SOR parent over-executes after a restart | DONE (owner chose "resume the parent"; built in the SOR session). Combined run with all three switches on (v1_22, 25 min): after_send:3, before_send:3, fill_before_hedge:3 and :20 all end at exactly the 997.4 SOL target (was up to 1,489), gate open, nothing resting, no duplicate ids, booked fills = venue fills. | `sor.resume_after_restart` | core 7327a6e; outer files in 295839b (see fd65db0) |
| 2. Recovered resting orders are never cancelled | DONE: an adopted order keeps its original resting life | `oms.restart_adopt_resting_orders` | core 25015f2, outer 18416b1 |
| 3. Risk is held for an order the venue never saw | DONE: marked NEVER_PLACED after a wait, which opens the gate | `oms.restart_never_placed_after_s` | core 25015f2, outer 18416b1 |

- **Gates for 2 and 3:** 902 tests, v1_18 identity 26/26, G0 PASS.
- **Turn the three on together, never 2 or 3 alone.** Without 1, a restart in the middle of a parent over-buys more: 1,489 SOL against the 997.4 target.
- Turning any of the three on in v1_20 needs the owner's exception to the pin.

## Owner decisions open
1. **D3 room:**
   - Singapore: `ssh-add` of its key.
   - Tokyo: a larger disk or named deletions.
   - Without either, N6 and the N3 held-out test cannot run.
2. **The three N3 method choices:**
   - a redesign of the own-refill measure;
   - spread regimes in ticks rather than bps;
   - a bucket of its own for zero volatility.
3. ~~Whether to test the completion finding out of sample~~ **DECIDED (owner, 10 Dec: "test completion finding on 3 Dec later"):** twap against uz_lt on the 3 Dec windows, deferred until Tokyo has room. NOT STARTED.
4. ~~Whether to finish N2~~ **DECIDED (owner, 10 Dec: "skip N2"):** N2 is closed at 66 cells; its verdict stays NOT DECIDABLE, and the hedge-leg controller stays NOT BUILT.

## Not run, by the owner's cuts
- **N2:** 96 main cells (all of 30 Oct) and extension E (144 cells).
- **N5:**
  - the 30 Oct w2 window;
  - 29 w2 mr_lt_dd_ad, and 30 w1 adaptive and mr_lt_dd_ad;
  - the 3 Dec windows;
  - all sensitivity, stress and refill cells.

## Added in this order
- **New functions:**
  - core `ems/venue_selector.py`: `liquidity_multiplier`, `measured_waiting_sigma`, `depth_form_eta`;
  - core `session.py`: `_sor_adaptive_check_n4`;
  - core `oms.py`: `_restart_never_acknowledged`, `_restart_order_t0`, `_restart_adopt_open_orders`, `_restart_never_placed_settle`;
  - core `config.py`: `_restart_fix_timeouts`;
  - the N3 fits in `new_backtest/impact_fit.py` and `impact_prep.py`.
  - Each is listed with its reason in N_RESULTS.md, N3_RESULTS.md and step24_restart/RESULTS.md.
- **New files:** run wrappers and result files only (no logic).
- **New classes:** none in `src/`. Tests only: `RestartFixes10Dec`, `ControllerCorrectionsN4`.

## Commit note
- Outer 295839b (this report's first commit) also carried the SOR session's staged finding-1 files: 36 files, including the test class, `gates/r6_24p`, `step24_resume/` and the RESULTS, REMAINING and AUDIT rows. The cause: I ran a plain `git commit`, which takes everything staged.
- Its message calls finding 1 "pending"; that was true when written, and is superseded by the table above. Commit fd65db0 records the mix-up.
- History is not rewritten: no force-push.
- From now on, this session commits with `git commit -- <paths>`.
