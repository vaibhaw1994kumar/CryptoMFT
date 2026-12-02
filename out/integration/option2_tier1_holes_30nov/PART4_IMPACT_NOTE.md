# Part 4: impact curve and market reaction. A written note only (no build)

This note does not redo the 30 Nov order the build session holds. Where an item overlaps, it is cited:
- **A1:** level 3 sells the same liquidity more than once.
- **A2:** when consumed liquidity counts as refilled under `own_impact: overlay`.
- **A7:** round-trip financial tests.
- **B2:** one place for the total-USDT cost, and level 3 never re-charges the level 1 walk.
- **C2:** the definition of D recorded with every fit.

Source of the facts below: `out/integration/impact_audit_29nov/IMPACT_AUDIT.md` (sections 0 and 3), re-read against the code on 30 Nov.

## 1. IC01: what our curve targets, and its reference and D

| Field | Today | Where |
|---|---|---|
| Target, level 2 (`CurveImpact`) | **The peak side-signed mid move** in bps, from just before a run of prints to its last print. It is not an execution cost. It is now named `peak_mid_move_bps` (the build session's 29 Nov change; `cost_bps` stays as the old alias). | `crypto_stat_arb/simulation/impact.py:259-298`; `out/integration/cost/IMPACT_FIT_RULES.md:14`; audit U-1 |
| Target, level 1 (`DisplayedDepthImpact`) | **The average execution cost per unit** against the touch: \|VWAP − touch\| / touch, from the walk on displayed × survival depth (`avg_exec_cost_bps`). | `impact.py:205-257` |
| Total USDT | Exists as a conversion only: `total_cost_usdt(notional, avg_bps)` and its inverse. Nothing in a run charges it yet. That is **B2**. | `impact.py:149-165` |
| Reference price | Level 2: the mid just before the run (100 ms grid). Level 1: the touch on the consumed side. **The two reference prices differ.** | audit U-5, K-9 |
| D | `depth_k` = displayed depth within k bps of the touch, on the side the order consumes, in base SOL. The fit chose k = 10; the config default is 5 (`impact.py:30`); audit K-5. | |
| D by venue | Form (a) was fitted on Bybit only. Y and δ come from Bybit March runs; phi, tau, σ and volume come from Binance and the 29 Oct capture. One config is applied to both venues. | audit K-3 |
| D by side | Buys and sells are pooled. | audit K-8 |
| D by band | k ∈ {2, 5, 10} was tried, on SELECT only. | audit §5, Instruction 2 |
| D by time | Read **before** the first print in the fit, but **after** the fill in the overlay. Exchange time was used in March and receive time on the capture. | audit R-5, K-9 |
| Units | Q, D and V are all base SOL, and the outputs are bps. Consistent. | audit U-5 |

**What this order needs beyond C2.** C2 records D with every fit. IC01 asks for the definition to be stated once, so that Part 2's `hedge_cap` and Part 3's hole record use the same D:
- side-specific;
- the band in bps, from the touch on the consumed side;
- displayed size in base units;
- read at decision time, before our order;
- net or gross of our own unrefilled takes, stated. Today it is gross on every decision path (Part 1 §4).

Proposal: one helper `depth_in_band(book, side, band_bps, net_of_own)` on the price grid (Part 1, B01-1). `_tradeable_depth`, C3, `hedge_cap` and the fit's D would all call it. It would be built with Part 2's P1, if the owner approves.

## 2. MR05: the handover rule

**Rule (proposed):** the book walk is charged once, as Tier 1: spread, walk and fee on the current simulated book, with our own takes withheld. A curve may charge only what lies **beyond** the walk.

**Today:**
- No curve charges anything in any profile. Level 2 is only journalled, level 3 is refused at start, and no profile sets `impact:`. So there is no double charge in v1_18 results.
- The double charge is possible only under `own_impact: refill` plus level 3 (audit T-2).
- The rule itself is **B2**'s second half ("level 3 never re-charges the level 1 walk"). This note adds one condition for when a curve comes back. Today's peak mid move already contains the levels the run ate. So charging the walk and the peak together counts that depletion twice. Before any curve is charged, it must be re-fitted as **the move beyond the walk**, using the same D and the same reference price as the walk.
- Until then a curve's output is a **cost overlay** (see 3), not a book change.

## 3. Level 3 stays OFF. MR06, our position

- Level 3 (`ImpactOverlay`, the feed price shift) stays refused at start. It is refused today: `refuse_unsafe_impact`, `impact.py:176-185`, with tests in `test_impact_model.py::...refuses_impact_level_3...`.
- **MR06, our position:**
  - Market reaction is represented only as **cost overlays** (bps or USDT added to a result, labelled PROXY and observational);
  - and as **stressed capacity bands** (Part 2's `hedge_cap` run at reduced `depth_utilisation`, or a widened walk, as labelled sensitivities).
  - **We make no interactive-market claim:** the simulator does not model other traders reacting to our orders. Audit findings R-1 to R-4 and T-4 are why.

## 4. MR02 and MR04 for what is ON: two overlapping own orders cannot consume the same depth

**What is ON in v1_18:**
- `own_impact: overlay`. On the session path this is the simulated venue's withheld takes (`execution.py:645-716`). The view overlay is never filled there (Part 1 §4).
- No refill ledger, and no level 3.

**The two book classes the taker walk reads:**
- **R:** the real core book. This is the recorded live sessions' path: no truth books, `session_replay.py:229`.
- **T:** a fresh venue-truth copy per arrival. This is the research data with `hedge_arrival_book: truth` (`queue_adapter.py` `_truth_book` → `core_book_from_float`). Its `(snapshots, resyncs)` marker is always (1, 0), so `_refresh` never releases on it (audit B-2).
- **T1:** class T with a best-bid/ask-only book, as March 2024 Binance. Added for completeness.

**Existing:** `test_impact_model.py::OwnConsumptionTakerWalk::test_two_orders_in_a_row_cannot_take_the_same_liquidity`. It covers class R, sequential orders on the same book object.

**Drafted** in `test_drafts/test_draft_mr02_mr04.py` (3 tests, all pass read-only on 30 Nov):
1. Two parents in the same nanosecond, partly overlapping levels, on R and T. Each unit is filled once: 30 @ 100.00, then 20 @ 100.00 + 20 @ 99.99, then 80 @ 99.99 + 20 @ 99.80.
2. Eight 40-lot IOCs on R, T and T1. The total filled equals the displayed depth inside the limit exactly (250, 250, 50).
3. Neither the real book nor a copy is ever mutated; the shadow lives in the adapter.

**Not covered here:**
- When a withheld take counts as refilled (a published level shrinks, a snapshot or resync arrives, a level vanishes): that is **A2** and audit B-2.
- Level 3 under the shadow: **A1**.

## 5. Survival: the existing figure

- **What it is.** `VenueState.survival(side, now)` (`simulation/venue_state.py:404-416`) gives the median, mean and 10th percentile, over a rolling window, of `min(size now, size at the next update at the same price) / size now` on the best levels of one side. Any decrease counts: a cancel, a print, or the level leaving. It exists only with `depth_quality` on.
- **Unit.** A ratio per **feed update interval** of that venue. It is not per second.
- **Why it is not comparable across venues.** The interval is each feed's own update rate. On the 29 Oct capture the Bybit book updated every 30 ms on average and Binance every 105 ms (`DQ_APPROX`, `venue_state.py:171`). The same per-second depletion therefore gives a higher survival on the faster feed. Its own docstring says so (APPROXIMATE).
- **Who reads it today:**
  - the level 1 `DisplayedDepthImpact` (displayed × survival, routing evidence only);
  - the observation-only order split (`session_replay.py:610-627`);
  - `fill_range` (off, and not wired: audit R-7).
- **No decision reads it**, as the order says.

## 6. The fit waits for server recordings

The fit (F10-A to G, IC02 to IC06) waits for server recordings, as the order says. Nothing was run. The holdout question in audit §6 item 4 still stands: both candidate holdouts are already spent.
