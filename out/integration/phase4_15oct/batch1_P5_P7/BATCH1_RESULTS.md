# Phase 4 batch 1: P5 opportunity report, P6 funding horizon, P7 funding counterfactual (built 3 Dec 2026; all switches OFF)

EXPLORATORY. Mechanics only: v1_18, 1 SOL clip, hedge minimum 5 USDT, 29 Oct 2026 capture (recorder REJECTED / CRITICAL), first 3 hours. No profit figure. Batched for speed (owner, 3 Dec: "accelerate and finish fast"; "Yes, commit when green").

## P5: opportunity report per parent (switch `opportunity_report`, needs `quote_record`)
- `metrics.opportunity_cost` extended (old keys unchanged): one row per parent (signal) with outcome (filled, partly filled, the last quote's end state, or no_quote with the refusing ledger event), quotes, cancels, expiries, rejects by reason, the OBSERVED fill probability (descriptive, never a model; simulated fills in a replay), capital occupied (quantity x limit price x time resting). Summary beside: by outcome, fill probability (parents and quantity weighted), rejects by reason, quotes with no parent, and the strategy's evaluation rejects (no parent yet).
- Session replay: `session_opportunity_report.jsonl` and the manifest block.
- Tests written first (3, failed before); P5-only gates of 3 Dec: identity 26/26, G0 PASS; ON run: 1 parent (cancelled), evaluation rejects beside it (no_edge 388,334; cross_venue_skew 5,266; funding_term_unavailable 14; ...).

## P6: funding horizon (key `arb.funding_horizon`: linear | settlements, with `arb.planned_holding_s`, ASSUMED)
- `settlements` counts each venue's OWN settlements inside the planned holding from its own interval and next funding time (a next time just passed rolls on by its interval); `funding_expected_holding_s` (v1_18's fixed 8 h) is then not read. A venue with no interval on its tick, no next time, or a next time more than one interval old is NOT_EVALUABLE: counted `funding_horizon_not_evaluable`, constant only, never an 8 h default. `linear` (default) is today's rule, unchanged.
- Tests written first (5, failed before), in `tests/test_funding_term.py`.

## P7: funding counterfactual (key `arb.funding_counterfactual`)
- Record only, the decision unchanged (tested: rejects and signals equal with it on and off). Three kinds, all labelled COUNTERFACTUAL:
  - `refused_by_funding_term` at the edge check (the edge without the term, above the constant, would have passed) and at the quote-limit check (the limit without the term would have been inside the touch; before tick rounding);
  - `refused_by_funding_window` (the edge is NOT computed: the window refuses before any edge exists; computing it would need a second evaluation);
  - `shrunk_by_funding_term`: signals whose estimate carries a funding term above the constant (read from `estimate.terms.funding_holding_bps`).
- `session_funding_counterfactual.jsonl` and the manifest block. Capped at 100,000 records with a drop counter.
- Tests written AFTER the code (not tests-first); a fix found by the P3 work (the estimate keeps the funding term under `terms`) is in this batch with its own test.

## Gates (one batch gate)
- Touched test files: 251 passed (before the fix; the fix's test passes, funding + shortfall 36 passed).
- v1_18 3-hour identity, switches OFF: **26/26 equal** to `identity_baselines_3dec/v118_off_3h` (frozen copy = outer 5aecc93 + core 1b7536e + this batch's files). G0: **PASS 31/31**.
- The P7 estimate fix (2 lines in `session_replay._funding_counterfactual`, reached only with the switch on) was applied after the identity run; it cannot move a switch-off output.
- ON run (all three switches + `quote_record`, `funding_horizon settlements`, `planned_holding_s` 28800): see `gates/on.out` and `gates/runs/compare_v118_on_3h.json`.
- Not run: full G1, G3 (owner rule of 1 Dec). Full-day evidence with fills: the VM, after commit (owner 3 Dec: "run on the VM").
