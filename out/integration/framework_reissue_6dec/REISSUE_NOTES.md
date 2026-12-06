# Execution Cost & Liquidity Framework: reissue notes (version 2, 6 Dec 2026)

Owner, 6 Dec: "both" (start the PDF reissue lane). Documentation task. No code change. Nothing is sent to anyone.
Candidate profile: `perp_perp_maker_taker_v1_20` (outer ab87c17). All P&L and cost figures are EXPLORATORY.

## 1. Reuse note (written before the document)

- **EXISTS**
  - No reissue of this framework existed. I searched `out/integration/` and `out/integration/reports/` for "liquidity framework", "framework_reissue" and "execution_cost_liquidity" (grep -rIl, snap folders excluded). The only hits were test logs, two metric scripts and one sentence in `phase4_15oct/batch2_P3_P4_P9/BATCH2_RESULTS.md`. That sentence says the cost dictionary's "framework heading" column is PENDING until the owner supplies this framework's five headings.
  - The source of version 1 is `~/Downloads/Execution Cost & Liquidity Plan.html` (design report of 14 Nov, status updated 17 Nov). Confirmed: every number in both PDFs appears in its section 0.1 or in the step G file it points to. Its section 0.3 ("Corrections to the 14 Nov text") already held caveats the PDFs left out: T1 is partly a self-check, the cliff flag failed, the tests were biased to small sizes, the 24-fill sample is too small. The PDFs took the numbers from the plan, not its caveats.
  - Two prints of version 1 exist. The 6-page one (`Execution Cost & Liquidity Framework (1).pdf`, 17 Nov 14:21) is the one the 18 Nov review cites as D3. The 9-page one (`Execution Cost & Liquidity Framework.pdf`, 17 Nov 14:38) is the same text plus a "Supporting data" section (old pages 5–8). Version 2 is based on the 9-page text and gives page references for both prints.
- **CHANGE**: none in code. The existing cost dictionary (`crypto_stat_arb/metrics.py` `COST_DICTIONARY`, generated into `docs/metric_dictionary.md`) keeps "framework heading: PENDING". Version 2 gives the mapping as a proposal. Writing it into `COST_DICTIONARY` is a code change, so it is a follow-up for the owner.
- **NEW**: three files, all results/report files under `out/` (the task allows these; no source file, no class, no function):
  - `out/integration/framework_reissue_6dec/REISSUE_NOTES.md` (this file)
  - `out/integration/reports/execution_cost_liquidity_framework_v2.html`
  - `out/integration/reports/execution_cost_liquidity_framework_v2.pdf` (rendered from the HTML with the local Google Chrome, headless; nothing downloaded)

## 2. Evidence behind each number

Every number kept in version 2 has a file below. Paths are relative to `out/integration/` unless they start with `crypto_MFT_arb_platform/`.

| Number in version 1 | What it really is | Evidence file | Label |
|---|---|---|---|
| 212,399 "simulated hedges" | Hypothetical market-style orders on Bybit every 1 s, both sides, at random moments, not hedges after maker fills | `cost/G_RESULTS.md` (T1); `cost/G_RULES.md` line 11; `cost/t1/analysis_HOLDOUT.txt` (rows_all_predictions_defined 212,399) | EXPLORATORY, PROXY |
| 0.37 / 0.370 "accurate to 0.37 bps" | Mean absolute error (MAE) 0.3702 bps of the displayed-book walk (Tier 1, P0). Target: a walk of the same feed 0.1 s later. Bybit March 2024, HOLDOUT 03-13..15, 00:00–02:00 UTC only, size 5–100% of the displayed depth within 10 bps (D10), no fees | same | EXPLORATORY, PROXY; partly by construction (owner caveat 15 Nov in the file) |
| 0.372 | MAE 0.3715 with the measured survival discount (P1); +0.0013 bps (0.0011 to 0.0014) worse than 0.370 | same | EXPLORATORY |
| 0.665, +0.463 | MAE and signed error with survival x0.8 | same | EXPLORATORY |
| "survival raised by 20%" 0.370 / 0.000 | Equal to the displayed row by construction: survival x1.2 is capped at 1 | `cost/G_RULES.md` line 16; `cost/G_RESULTS.md` | not a sensitivity |
| p95 / p99 of the error | Not found in `cost/t1/` (analysis and result files hold MAE and signed error only) | none | NOT FOUND |
| 0.148 / 0.219 bps (Binance) | MAE displayed vs survival discount, 29 Oct 2026 capture (catalog REJECTED / CRITICAL; waiver 16 Nov for mechanics and validation only) | `cost/G_RESULTS.md` | EXPLORATORY |
| Cost by size, 10 March: 1.15 / 1.78 / 2.97 / 4.18 / 6.13 | One 2-hour window, 70,800 orders | `cost/t1/result_PARTIAL_03-10.json` (`mean_realised_cost_bps_by_f`) | EXPLORATORY, PROXY |
| (added) Cost by size, HOLDOUT: 1.16 / 1.76 / 2.91 / 4.22 / 6.20 | 212,399 orders | `cost/G_RESULTS.md`; `cost/t1/analysis_HOLDOUT.txt` | EXPLORATORY, PROXY |
| δ 0.53 (0.52–0.53), b 6.39 | Bybit March, all 15 two-hour windows, 1,061,999 orders, f up to 100% of D10 | `cost/G_RESULTS.md` | EXPLORATORY, OBSERVATIONAL |
| δ 0.76, b 5.72 (Bybit); 0.80, b 5.55 (Binance) | 29 Oct capture (REJECTED) | same | EXPLORATORY |
| (added) δ 0.69 / 0.88 / 0.90 | Same fit out to 400% of D10 | `cost/G_RESULTS.md` follow-up 1a | EXPLORATORY |
| Survival below 0.9: Bybit 1.1%, Binance 11.1% | Per-update measure, 29 Oct capture. Source of "ten times" | `cost/G_RESULTS.md` | EXPLORATORY; not comparable across update rates (docstring of `VenueState.survival`) |
| Median survival Bybit 0.97–0.99 | Bybit March per-update survival; the capture median is 0.982 | same | EXPLORATORY |
| Median survival Binance 0.966 | 29 Oct capture | same | EXPLORATORY |
| Gap flag 0.25 / 0.16 / 0.02% and 0.04 / 0.04 / 0.01% | 29 Oct capture, gap run 2 / 3 / 5 bps (3 bps ASSUMED) | same | EXPLORATORY |
| Market vs limit split 0.176 / 0.105 / 0.021, 12% / 7% / 1% | G T5 run. SUPERSEDED: the fill rule was optimistic; these are an UPPER BOUND | `cost/G_RESULTS.md` ("CORRECTION TO T5 ABOVE", follow-up 2) | EXPLORATORY; superseded |
| (added) price-aware rerun at maker-fill moments | 1 / 10 / 100 SOL, TRAIN 03-01..07 (2,035 fills) and SELECT 03-08..11 (692), simulated probe fills; risk weight 1: −0.053 / −0.050 / −0.046 bps, NO EFFECT or worse | `cost/G_RESULTS.md` follow-up 2 | EXPLORATORY; perp queue unvalidated |
| 1.74 bps all-market, 1.70 taker fee, 0.045 s | G T5 assumptions (taker 1.7, maker 0, v1_9 schedule; arrival 0.045 s) | `cost/G_RULES.md` lines 22–25 | ASSUMED fees |
| Venue table −0.62 / −6.18 / −4.69, 68 / 24 of 41 / 34 fills, 13 quotes | v1_9 replays, 29 Oct capture (REJECTED), 100 SOL, gross 500, participation limit OFF, 3 bursts | `cost/G_RESULTS.md` (T2); `cost/G_RULES.md` line 31; `cost/t2_arms_final.json` | EXPLORATORY |
| Taker 3.2 bps Bybit vs 1.7 Binance | Fee schedule used in T2 | `cost/G_RESULTS.md` (T2) | ASSUMED (public schedule) |
| "Capacity is set by maker fills" | Simulator result: v1_9, 29 Oct capture, `maker.participation_cap` on, fills capped at the printed volume at our level, hedge chunks about 1 SOL; acceptance test 5 NOT MET | `single_platform_plan.md` (step C large-size result); run folders `cost/impact_{100,1000,5000}_{on,off}` | EXPLORATORY; a property of the simulator setting |
| 3,732 passed, 92 failed + 1 error | Step G suite run (14–15 Nov) | Plan HTML section 0.1 only; the log file was not located | as stated in the plan |
| (added) 3,941 passed, 92 failed + 1 error | Full suite after W6 and W7, 17 Nov | `w7/W7_RESULTS.md` | MEASURED (regression only) |
| "Golden backtests reproduced exactly" | Identity gate with switches off. Today's gate: v1_18 3-hour identity, 26/26 equal | `identity_baselines_3dec/v118_off_3h`; e.g. `phase4_15oct/batch2_P3_P4_P9/BATCH2_RESULTS.md` | MEASURED (identity only) |
| (added) delay drift 8.32 bps of 8.79 shortfall | 1 SOL simulated probe fills, TRAIN 03-01..07, 2,035 fills, no hedge sent, no fees, hedge assumed at the Binance bid 45 ms after the fill; day-block intervals | `cost/probe_shortfall/probe_shortfall.md` | EXPLORATORY |
| 8.15 / 3.83 bps, 24 fills (plan, not PDF) | S0 sample; superseded as a result | `cost/shortfall/SUPERSEDED.md` | EXPLORATORY; too small |

## 3. Platform state used in version 2 (checked 6 Dec in the code)

- Liquidity measures: `crypto_stat_arb/simulation/venue_state.py` (`VenueStateConfig` depth-quality fields, all ASSUMED; `survival`, `cancel_to_trade`/`flicker`, `spike`, `gap_depth`, `depth_quality`). Survival is appended when the next update arrives and read over a past 10 s window, so it uses only past data; its unit is one feed update.
- `venue_state.depth_quality` is in the core config since 2 Dec (`crypto_stat_arb/config.py` line 70) and wired in paper (`paper_live.py` lines 306, 323) and replay (`session_replay.py` line 700). v1_20 sets it true as the prerequisite of `arb.hole_policy size_to_gap`.
- Survival feeds no decision in v1_20: `TacticChoiceConfig.fill_range` is off and no caller sets `survival_mean` (grep found no `survival_mean=` caller).
- Routing evidence (depth measures in the intent journal): the evidence provider is installed only in `new_backtest/session_replay.py` line 707.
- Cost tiers: `crypto_stat_arb/simulation/impact.py`. Level 0 by default: nothing in the file is built or called, so all three levels are off as cost models in v1_20. The hedge uses the strategy/OMS walk of the displayed book (`hedge_walk_bps`, `size_aware` cap). With depth quality on, the replay calls `DisplayedDepthImpact.effective_depth_within_cap` only for its routing-evidence record (`session_replay.py` line 1248). v1_20 has no `impact:` block. Level 3 in a profile is refused (`LEVEL3_PROFILE_REFUSED`). Tier 2 carries `CURVE_LABEL = OBSERVATIONAL_PUBLIC_FLOW` and `TOTAL_COST_SCALING`.
- Cost chain: `metrics.shortfall_split(..., chains=...)`, columns listed in `COST_DICTIONARY` (`metrics.py` line 158). `residual_bps` checks the arithmetic only (about 1e-9). No unexplained-residual term exists.
- Opportunity report: `metrics.opportunity_cost` per parent (`phase4_15oct/batch1_P5_P7/BATCH1_RESULTS.md`).
- Gap threshold: v1_20's `venue_state` block sets only `depth_quality`; `config.py` passes the whole block to `VenueStateConfig`, so `dq_gap_min_bps` stays at its default 0 (off). The 3 bps figure in the study is the study's setting, not the candidate's.
- v1_20 switches (profile file): on: `cost_chain`, `opportunity_report`, `pair_ledger`, `quote_record`, `markout_views`, `cost_records.estimate_at_decision`, `arb.funding_counterfactual`, `venue_state.depth_quality`, `arb.hole_policy size_to_gap`, `arb.entry_size_rule hedge_cap`, `execution.routing.mode shadow`, hedge `IOC_CAPPED` with `size_aware` cap (5 bps floor, 15 bps limit, ASSUMED). Off: impact Tier 2 and Tier 3, fill-range rule, gap-aware tactic choice, Cont–Kukanov split, dynamic or split routing, `arb.block_on_toxic`, dislocation fail-closed (notify only), captured-depth refusal.
- Cross-venue: `crypto_stat_arb/cross_venue.py` has the cross-venue divergence monitor and the dislocation monitor (episode persistence against a baseline). No code found for a common/venue-specific flow split or for predicting how a gap closes.
- Open: perp calibration (`client_proof/calibration/ASSUMED_NEEDS_OWN_FILLS.md`: queue model `SPOT_PRIOR_PERP_UNVALIDATED`, cancel model ASSUMED for the perp, hedge move and S1 need our fills). Live calibration programme: plan `cost/PERP_QUEUE_VALIDATION_PLAN.md`; testnet hour done 15 Nov (`cost/LARGE_GAPS_RESULTS.md` step 10); mainnet probes wait for the owner's go or no-go (`OPEN_ITEMS_29NOV_6DEC.md` item 16).

## 4. Flagged phrases (coordinator's list) and where each is handled

All are in the change table of the v2 document (section 10).

| Phrase | Change table row |
|---|---|
| "The parts always add up exactly to the gap between expected and realised edge" | C3 |
| "Exact book walk … the cost is computed precisely" | C10 |
| "doubling an order costs less than twice as much" | C11 |
| "existing backtest results are reproduced exactly" | C25, C34 |
| "the cost estimate was accurate to 0.37 bps" (no label) | C26 |
| Sensitivity table rows 0.370 / 0.372 | C35 |
| "for exact replay" | C40 |

## 5. Not done here

- The cost dictionary still says "framework heading: PENDING" in `metrics.py` and `docs/metric_dictionary.md`. Writing the mapping in is a code change and needs the owner's yes.
- The review's FIX F09 asks for an explicit unexplained residual. The cost chain has none (the quote-price "rest" term absorbs tick rounding, price improvement and the M0/P basis). This is a design question for the owner.
- Tail errors (p95/p99) for T1 were never computed. Computing them is new analysis, not part of a reissue.
- The client register is not updated here. Its owner points it to version 2.

## Added in this order

- New files: `out/integration/framework_reissue_6dec/REISSUE_NOTES.md` (reuse note and evidence map), `out/integration/reports/execution_cost_liquidity_framework_v2.html` (the reissue), `out/integration/reports/execution_cost_liquidity_framework_v2.pdf` (its print).
- New classes: none.
- New functions: none.

---

# Order 2 (6 Dec): write the heading mapping into COST_DICTIONARY

Owner: "write the heading mapping into COST_DICTIONARY". The mapping is the one in section 2.1 of the v2 document.

## Reuse note (written before the code)

- **EXISTS**: `crypto_stat_arb/metrics.py` holds `COST_DICTIONARY` (6-tuples: name, group, definition, unit, sign, timestamp), `FRAMEWORK_HEADING_PENDING` (the placeholder) and `cost_dictionary_markdown()` (writes the table into `docs/metric_dictionary.md` with a "Framework heading" column that prints PENDING on every row). Test: `tests/test_shortfall_split.py` `CostDictionaryP9`. Search: grep for COST_DICTIONARY, FRAMEWORK_HEADING and cost_dictionary over src/, tests/, docs/; no other user.
- **CHANGE**:
  - `metrics.py`: replace `FRAMEWORK_HEADING_PENDING` with `FRAMEWORK_HEADINGS` (the five headings) and `FRAMEWORK_HEADING_OF` (name → heading or "none"); `cost_dictionary_markdown()` prints the mapped heading per row and a note on what "none" and the pre-trade rows mean. `COST_DICTIONARY` keeps its 6-tuple shape, so nothing that unpacks it changes. `metrics_report.json` reads `DICTIONARY`, not this, so no run output changes.
  - `docs/metric_dictionary.md`: regenerated block between the markers.
  - `tests/test_shortfall_split.py` `CostDictionaryP9`: every row has a heading from the allowed set; the chain columns map as in the v2 document; the PENDING check is replaced.
- **NEW**: two module-level constants (`FRAMEWORK_HEADINGS`, `FRAMEWORK_HEADING_OF`). No new file, class or function.

## Mapping rules

- Realised cost chain: H0→H1 (delay terms) = Delay drift; H1→H2 and H2→H3 = Hedge latency drift; H3→He (`execution_walk_bps`, `He-H3`) = Market impact (the book walk at arrival, not a causal impact); `fee_diff_bps` = Fees.
- No heading ("none"): the quote-price terms (`M0-Ma`, amend, rest), funding, believed allowances, `residual_bps` (arithmetic check).
- Pre-trade estimate fields carry the heading of the realised term they forecast: fee fields = Fees; `expected_hedge_move_bps` and `delay_estimate_s` = Hedge latency drift (the move from the fill to hedge arrival); `expected_hedge_slippage_bps`, `hedge_walk_bps`, `impact_bps` = Market impact; `p_fill`, `opportunity_cost_bps` = Opportunity. Everything else = none.
- Opportunity has no realised column in this dictionary: its realised measure is the per-parent opportunity report (`session_opportunity_report.jsonl`).

## Gates (order 2)
- Targeted tests: `tests/test_shortfall_split.py`, `tests/test_metrics.py`, `tests/test_phase3.py`: **197 passed** (14 subtests). `test_session_replay.py` not run (it imports metrics but no dictionary name; the identity run covers the replay).
- v1_18 3-hour identity, switches off, frozen copy (outer baa9527 + core a7d630a + this metrics.py): **26/26 equal** to `identity_baselines_3dec/v118_off_3h`. G0: **PASS 31/31**. Peak RSS 160 MB. Script and outputs: `framework_reissue_6dec/gates/`. Full G1/G3 not run (owner rule of 1 Dec).

## Added in this order (order 2)
- New files: none in src/ (gate script and outputs under `out/integration/framework_reissue_6dec/gates/`).
- New classes: none.
- New functions: none. New module-level constants in `metrics.py`: `FRAMEWORK_HEADINGS`, `FRAMEWORK_HEADING_NONE`, `FRAMEWORK_HEADING_OF` (the mapping); `FRAMEWORK_HEADING_PENDING` removed (no other user). One test method renamed, one added.

## Correction, 6 Dec (later): Tier 3 paragraph

A side chat re-checked Tier 3 for the user and found the v2 paragraph out of date: it gave only the 18 Nov F11 objection. Checked here against `out/integration/sim_integrity_30nov/PARTA_RESULTS.md` (A1 FIXED, A7 DONE, the frame table) and `A5_RESULTS.md` (one market state). Section 4's Tier 3 paragraph now says what was fixed and what is still open; change row C44 added; PDF re-rendered. Tier 3 stays refused in profiles (owner "Keep both refusals"); no run was made.
