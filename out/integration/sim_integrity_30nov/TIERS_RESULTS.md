# Tiers (Tier 1 = the walk, Tier 2 = the response beyond it) and the refill-walk lot floor (built 2 Dec)

**Owner.**
- "Yes, approve all" (coordinator chat, 2 Dec) to `out/integration/impact_audit_29nov/TIER_DEFINITIONS.md`:
  1. **Mapping:** Tier 1 = Level 1 (the walk); Tier 2 = Levels 2 and 3 (the response beyond the walk).
  2. **Tier 1's reference stays the touch,** and the half-spread at arrival is reported as its own line.
  3. **No renaming of levels:** a `tier` field on the outputs, and a "Tiers" section in `docs/execution_realism.md`.
- **Decision 4, the handoff limit:** not decided by the owner (the question offered only "accept as flagged or fix"), so treated as **accepted as flagged, not fixed**. The depletion is subtracted once, for the shift's whole life; after a withheld take is released the response is under-charged, in the optimistic direction.
- **Gates:** targeted tests, the v1_18 3-hour identity and G0. G1 and G3 are deferred.

**Status:** committed 2 Dec under the owner's standing local-commit go-ahead, confirmed in this chat (core `699b9e5`). Not pushed.

## What was built
| Piece | Where | What |
|---|---|---|
| Tier 1 label | core `simulation/impact.py` | `WalkCost.tier = 1`. |
| Tier 1 per order | core `simulation/queue_adapter.py` (`_tier1_record`); `ImpactOverlay.record_tier1` | At every taker walk under Level 3, the walk on the sizes the order could take (our withheld takes removed), against the touch at arrival: average bps, extra USDT and the touch notional. The half-spread at arrival is a separate field. `_impact_levels` now always returns the levels, with a "withheld" flag, so Tier 1 is recorded with `consume_liquidity` off too. B2's depletion stays 0 then, as before. |
| Tier 2 per order | `ImpactOverlay.add_order` → `tier2` | The fitted peak, the depletion subtracted, the part used `max(0, peak − depletion_bps)`, split persistent (× `permanent_fraction`) and temporary (× 1 − `permanent_fraction`), in bps at the order. |
| Summary | `ImpactOverlay.tier_summary()` → `session_impact.json` `tiers` | Separate lines: Tier 1 (orders, touch notional, total USDT, average bps = total / notional); the half-spread (mean bps); Tier 2 (fitted peak, depletion subtracted, persistent and temporary parts, mean and sum). Also the mapping, the OBSERVATIONAL label and the handoff limit. |
| Tier 2 label | outer `session_replay.py` | The Level-2 journal record carries `tier: 2`. |
| Level-3 state on P&L | outer `session_replay.py` | When Level 3 is on, the run result (equity at book mids, cash, positions) and `session_pair_economics.json` carry `impact_level3`: the settings, the one-market-state flag, the cross-venue values and note, and "no with-versus-without difference is claimed from one run". Absent when off. |
| Docs | `docs/execution_realism.md` "Tiers" | The two tiers, the reference price, the handoff, the fields, and the known limit. |

**v1_18:** Level 3 is off, so none of these outputs is written, and the files are byte-identical (the identity check below).

## Tests, written first (`tests/test_impact_model.py`: `TierDefinitions` 3, `TierOutputsInTheReplay` 1)
- **Before the build:** 4/4 failed (`tiers/tiers_tests_before_build.log`).
- **After the build:** 4/4 pass.
- **Revert check:** 4/4 fail with the old code (`tiers/tiers_revert_check.log`).

**What the tests cover:**
- **The handoff boundary** (peak 8 bps, φ = 0.25):

  | Depletion | Tier 2 used | Persistent / temporary |
  |---|---|---|
  | 7.9 | 0.1 bps | 0.025 / 0.075 |
  | 8 − 1e-9 | 1e-9 bps (no jump) | scaled the same way |
  | 8.0 | **0** | 0 / 0 |
  | 8.1 | **0** | 0 / 0 |
  | 12 | **0** | 0 / 0 |

  Just below the boundary and at it differ by less than 1e-8: continuous.
- **Tier 1 on the B2 book:**
  - Book: bid 199.90; asks 200.00 × 40, 200.10 × 30, 200.20 × 30; buy 70.
  - Result: 2.142857 bps against the touch, 3.0 USDT, and the half-spread 2.5006 bps as its own line. The same with `consume_liquidity` off.
- **The summary:** each line separate; the Tier 1 average = total / notional; the labels.
- **Replay:** Level 3 on carries `impact_level3` and the tiers; off adds nothing.

**Related test files:** 24 files, 1,017 passed plus the 4 known xfails (`tiers/tiers_related_tests.log`).

## Instruction 9, scenario 8: the refill walk fills whole lots (same batch, owner 2 Dec "close all open items of 29th Nov")
- **The defect:** the refill ledger removes a fractional size (50 e^-1 = 18.3939...), so the walk filled 31.60602... at 100.00 and 8.39397... at 99.99. No venue would print those pieces.
- **The fix** (core `simulation/queue_adapter.py`, `_own_consumed`): with `adapter.lot_size` set (the venue's quantity step), a level our refilling take reduced keeps whole lots only. The walk carries the remainder to the next level, so the order's total is unchanged.
  - `lot_size` None (default) = today.
  - The replay sets it from `quantity_steps()` for every venue (outer `session_replay.py`). It is read only by the refill walk (`own_impact: refill`), which is off in every profile.
- **The test** (`ValidationScenarios.test_8_each_level_of_a_refill_walk_fills_a_whole_number_of_lots`): flipped from expected failure to passing.
  - It checks: 40 filled (unchanged), 31.606 at 100.00 and 8.394 at 99.99, both lot multiples.
  - With no lot set, the old fractional walk is unchanged.
  - Before the fix: failed, piece 31.6060279... (`lot_floor/tests_before_build.log`). Revert check: fails again (`lot_floor/revert_check.log`).
- **Related test files:** 1,018 passed, 3 xfailed (was 4: scenario 8 now passes; the A5 and B-2 xfails stay, by design) (`lot_floor/related_tests.log`).
- **Not added:** the same-nanosecond ordering test already exists (`RoundTripMoney.test_two_parent_orders_at_the_same_instant_cannot_use_the_same_liquidity`).

## Gates (one frozen copy for the tiers and the lot floor, `tiers/gates`)
- **v1_18 3-hour switch-off identity:** **26/26 equal**.
- **G0:** **PASS 31/31**.
- **G1 and G3:** deferred (owner).

## Instruction 1: are impact-run P&L and capacity figures in USDT? (checked 2 Dec)
| Output | Unit | Verdict |
|---|---|---|
| Run result: `equity_at_book_mids`, `cash_by_venue` | USDT | yes |
| `session_impact.json` → `tiers.tier_1` | total USDT, plus average bps WITH its touch notional (`reference_notional_usdt`) | yes |
| `tiers.tier_2` (persistent, temporary) | bps | a price **shift** on later prices, not a cost or P&L; no notional applies |
| `session_impact.json` `mean_peak_bps` / `max_peak_bps` (older fields) | bps | fitted peaks, not costs |
| `session_pair_economics.json` **summary** (`pair_gross_bps`, `pair_net_bps`: mean, median, p5, p95) | **bps only, no notional beside it** | **NOT in USDT.** The rows (`session_pair_economics.jsonl`) carry each fill's `qty` and `maker_price`, so a USDT total can be derived, but the summary does not show one. Adding a USDT total or notional to the summary changes v1_18's output (that file is in the identity set), so it waits for the owner. |
| `walk_cost` / `total_cost_usdt` | USDT | no other caller outside `impact.py`; the tier lines are the USDT report |

## Not done, and open
- **No with-versus-without Tier 2 P&L.** It needs a paired run, which was not ordered.
- **The Level-3 state** is on the run result and pair economics. The economics gate, reconciliation and run-record files do not carry it yet.
- **Decision 4** (fix the handoff limit) remains open for the owner, recorded as accepted as flagged.

## Files changed
- **Core:** `simulation/impact.py`, `simulation/queue_adapter.py`.
- **Outer:** `new_backtest/session_replay.py`, `tests/test_impact_model.py`, `docs/execution_realism.md` (ignored path: `git add -f`).
- **Backups:** `crypto_MFT_arb_platform/_backups/tiers_20261202_194800/`, `_backups/lot_floor_20261202_195056/`.
- **A stopped gate run:** `tiers/gates_superseded` (the tiers-only copy, stopped by PID to gate both batches together; not a result).
