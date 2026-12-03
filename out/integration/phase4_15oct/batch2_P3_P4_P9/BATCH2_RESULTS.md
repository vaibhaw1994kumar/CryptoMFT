# Phase 4 batch 2: P3 cost chain, P4 pair ledger, P9 labels and cost dictionary (built 3 Dec 2026; all switches OFF)

EXPLORATORY. Mechanics only: v1_18, 1 SOL clip, hedge minimum 5 USDT, 29 Oct 2026 capture (recorder REJECTED / CRITICAL). No profit figure. Built to the owner's answers of 3 Dec (P3, P4, P9; they replace the earlier relayed recommendations).

## P3: cost chain (switch `cost_chain`)
- `metrics.shortfall_split` EXTENDED (no second function): new keyword `chains`; the plain split keeps its terms, with `hedge_impact_bps` renamed `execution_walk_bps` (owner). Two old callers under `out/integration/cost/` (`probe_shortfall.py`, `shortfall_report.py`) still read the old name: historical scripts, not edited.
- One chain per hedge child, quantity weighted to the pair (`chain_pairs`). M0, H0 = the signal's maker and hedge prices; H1 (maker fill), H2 (hedge intent created), H3 (the child's first fill booked) = the VWAP of the hedge venue's view book for the child's size, the touch beside each; He = the child's average fill.
- Terms (bps of the maker fill price, positive = cost): delay = size basis (H0 -> H0 recomputed at the child's size) + market; notification and processing drift (H1 -> H2); routing drift (H2 -> H3); execution walk (H3 -> He); fee_diff (the child's fee and its share of the maker fee); quote-price term = amend-driven (placed limit -> filled limit) + the rest (tick rounding, price improvement, the M0 / P basis); believed allowances without the expected funding; funding = actual (the pair's settlements by quantity, from P4) minus expected (the signal's estimate). The maker fill's venue time and message arrival time are recorded. Anything not observed is ESTIMATED and named in `basis`. The sum is exact (residual about 1e-9; tested per child and per pair).
- Session command: the view books are snapshotted at each OPPORTUNITY, FILL and HEDGE_CHAIN_OPENED ledger event (switch on only); `session_cost_chain.jsonl` and the manifest block.

## P4: pair ledger (switch `pair_ledger`)
- `metrics.pair_ledger`: one row per entry pair (maker fill + its hedge, carried dust excluded) with the four fees (close fees OBSERVED from the closing pair, else ESTIMATED at closeout) and funding per venue (each settlement split over the positions held then, by quantity, signed). close_pairs off: NOTHING closes, open pairs valued at executable closeout (a walk of the end core book at the pair's size, less ESTIMATED taker fees; UNKNOWN when the book is not VALID or cannot fill it). close_pairs reduce_only_quote (v1_18): closing plans and reverse entries close the oldest open pairs first, by quantity. Unwinds (one row per plan), carried dust, fills not in a pair and positions not in pairs are their own lines.
- Reconciliation: the total equals pair_equity_bridge's equity P&L EXACTLY (tested with both close modes and a stale book); `closeout_vs_end_mid_usdt` reports what valuing open pairs at closeout instead of the end mid changes. P8's finding (plan P&L nets positions at the average mid) is why the reconciliation is on total equity, not plan P&L.

## P9: labels and cost dictionary
- `simulation/impact.py`: `CURVE_LABEL = "OBSERVATIONAL_PUBLIC_FLOW"` on the fitted-curve report (Tier 2) with `TOTAL_COST_SCALING` (total cost ~ size ^ (1 + delta)); `impact_fit.py` reports carry the same label. v1_18 has no impact curve on, so no v1_18 output changes.
- `metrics.COST_DICTIONARY` (kept apart from DICTIONARY so `metrics_report.json` is unchanged): the review's five terms (M0-Ma, H1-H0, H2-H1, H3-H2, He-H3), the six shortfall_split terms and the P3 parts, every estimate_at_decision field; columns definition, unit, sign, timestamp; "framework heading" PENDING (the owner will supply the Execution Cost & Liquidity Framework's five headings). Generated into `docs/metric_dictionary.md` between markers; a test checks every emitted field is defined and the docs equal the generator.
- P9 tests were written after the code (not tests-first).

## Found on the way
- The pre-trade estimate keeps `funding_holding_bps` under `estimate.terms`; P3 and P7 read it there (P7's fix is in batch 1).

## Tests and gates
- P3 tests (2) and P4 tests (2) written first, failed before; P3/P4/P9 replay tests added. Touched test files: **437 passed, 3 xfailed** (`touched_tests.log`).
- v1_18 3-hour identity, switches OFF: **26/26 equal** to `identity_baselines_3dec/v118_off_3h`. G0: **PASS 31/31**. Peak RSS 160 MB.
- ON run (`cost_chain`, `pair_ledger` true): only `session_cost_chain.jsonl`, `session_pair_ledger.jsonl`, their manifest blocks and the settings hash differ. The 3-hour window has no fill, so the reconciliation is 0 = 0 there; full-day evidence with fills is the VM run.
- Not run: full G1, G3 (owner rule of 1 Dec).
