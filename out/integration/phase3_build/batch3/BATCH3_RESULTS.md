# Phase 3 batch 3: C3 entry refusal on hedge depth, B5 policy table, C4 book ages, parity report fix (owner 23 Nov: "complete phase3")

EXPLORATORY. Every behaviour switch OFF in the core and in v1_18 (f2f2f096, unchanged). The design session's batch of 22 Nov; one gate set for the four items. Snapshot: `snap/` (core cc37675 + the batch diff, outer bf7d989 + the batch diff, profiles/ and config/ copied unchanged; `snap/core_head.txt`). Replays read the snapshot, one at a time; the suite ran alone on the working tree, which was not edited while it ran.

Backup: `crypto_MFT_arb_platform/_backups/phase3_batch3_20261123_091319/`.

## Built
### C3, entry refusal on hedge depth (`arb.entry_hedge_depth_check`, OFF)
- Values: `off` (default, every profile) | `refuse_short` | `refuse_short_and_unknown`.
- The check (core `strategies/arb_strategy.py`, `_hedge_depth_at_cap` / `_entry_hedge_depth_refused`, both maker-taker entry paths, after the size is known): the depth on the recorded hedge book within the hedge cap's bound (touch -/+ `entry_hedge_depth_cap_bps`) against the entry's quantity.
  - fits: nothing counted;
  - **short** (the book shows a level past the cap price and holds less than the quantity inside it): refused, reject `hedge_depth_short_at_cap`;
  - **unknown** (the visible book ends inside the cap and holds less than the quantity: a captured or best-bid/ask-only book cannot say): `refuse_short` counts it (`hedge_depth_unknown_at_cap_admitted`) and admits; `refuse_short_and_unknown` refuses it (`hedge_depth_unknown_at_cap`).
- The bound: the size-aware cap never goes past the touch by more than `execution.hedge.max_slip_bps`; `apply_profile` copies it into `arb.entry_hedge_depth_cap_bps` when the check is on (one source of truth; an explicit value is allowed; no bound refuses the load). v1_18: 15 bps.
- No synthetic depth: the recorded book only.
- **Finding (by construction, then measured):** the entry already sizes the quote from the visible hedge depth: `qty <= depth_utilisation x depth within max_walk_bps of the touch` (v1_18 defaults: 0.5 x the depth within 2 bps). So:
  - with the cap bound (15 bps) wider than the walk band (2 bps), the hedge for the entry's size always fits: C3 cannot refuse in v1_18;
  - "unknown" cannot happen at entry with this sizing either (the size never exceeds the visible depth); it is reachable only through the function itself (unit-tested).
  - C3 binds only for a profile whose walk band is wider than the cap bound (or depth_utilisation above 1).
- Valid captures: books with real depth on the hedge venue (29 Oct 2026 capture). March 2024 Binance is best bid/ask only: every check there is "unknown" at most (and, with v1_18 sizing, fits at the top level); Oct 2024 Binance "book" is a trade copy: never a book.

### B5, the policy table (observe-only)
- Core `ems/tactics/base.py`: `POLICY_TABLE`, `POLICY_STATES`, `POLICY_ACTIONS` (maintain, amend, cancel, reduce, pause), `POLICY_STATUSES` (BUILT, BUILT_OFF, NO_CONSUMER). 32 states, one row each `(action, reason_code, component, status)`, reason_code = the string the component itself writes. Nothing reads the table at run time.
- BUILT_OFF: `QUOTE_FAILS_ENTRY_CHECK` (C4 off), `BOOK_TOXIC` (block_on_toxic false since v1_7). NO_CONSUMER: `BOOK_THINNING` (W3 not built), `VENUE_DISLOCATION` (W6 notify-only), `TOXIC_FLOW` (no VPIN).
- Tests (`tests/test_phase3.py::B5PolicyTable`, 4): one row per state; SOURCE check: every BUILT/BUILT_OFF reason string is found in its named function (AST); DRIVEN: 13 rows through the real component (quote validity x5, the S0 rule x4, the entry book checks x3, the skew check); the NO_CONSUMER rows fail loudly once a decider reads book_risk, VPIN or dislocation; the BUILT_OFF switches are off in v1_18.
- Not driven here (SOURCE check only; driven by their own suites): feed health, session limits, breaker, OMS new-risk holds, dust bound.

### C4 remainder, the two book ages on a stale-rule withdrawal (observe-only)
- A withdrawal whose reason starts `stale_rule:` carries `book_ages_ms {maker, hedge}` (ms since each view book's last update, 3 decimals; null for a book that never updated) on its `QUOTE_WITHDRAWN` ledger record (`OMS.withdraw_quote(..., detail=)`). Every other withdrawal: the record and the call are byte for byte the old ones. Matters only with `arb.stale_quote_rule` on.
- The re-check of resting quotes on risk changes: NOT BUILT (owner has not asked).
- Tests: `test_phase3.py::C4StaleQuoteRule::test_a_stale_rule_withdrawal_carries_both_book_ages_and_no_other_reason_does`, `test_oms_amend.py::C4WithdrawDetail` (2).

### Parity report fix (A2; needed before A2 runs again)
- `batch_backtest.parity_report` now also compares:
  - the strategy counters (`parity_strategy_counters`: evaluations, signals, each reject reason; replay minus paper);
  - the closed-gate windows (`parity_gate_windows`): per gate key, windows from closed to open (FEED_HEALTH_STATE not HEALTHY, BREAKER_STATE_TRANSITION not OK, LIMIT_STATE ACTIVE; the live book-integrity gate FEED_CONTROL_STATE_TRANSITION is listed as live-only, outside the verdict), and TIME_INTEGRITY_BLOCK counts; paper side from `ledger.jsonl`, replay side from `session_safety_events.jsonl`.
- `verdict`: **NOT_EVALUABLE** (and `equal` null) when neither side has a signal, an order or a fill; else EQUAL only if row files, counters and gate windows all agree, else DIFFERENT. `equal_by_part` shows each.
- On the 2-minute Mac smoke (`out/integration/a2_parity/smoke_2min`): NOT_EVALUABLE; counters equal; the breaker window starts 0.86 s earlier on the paper side (wall clock against recorded event time), which the old report could not show.
- Tests: `A2ParityCommand` (+2).

## Gates
| Gate | Result |
|---|---|
| G1, full suite against 93 | **UNCHANGED** (93: 92 failed + 1 error; 4,163 passed = 4,150 + 13 new), 952 s, run alone on the working tree; `g1_serial.log`, `g1_compare.txt` |
| G3, v1_9 identity, full 29 Oct day | **14/14 equal** (`runs/compare_G3.json`) |
| Switch-off identity, FULL 29 Oct day, v1_18 against `cancel_owed/runs/v118_off` | **27/27 equal** (`runs/compare_v118_off_vs_cancel_owed.json`). The reference predates fixes (a)/(b), so this is also their first full-day switch-off identity (they were checked on 3 hours before) |
| G5, legacy loop baselines | run once for batches 3 and 4 together, from the batch-4 snapshot (which holds batch 3): `../batch4/` |
| G0 | no pinned file touched |

## ON against OFF, C3 (full 29 Oct day, `arb.entry_hedge_depth_check=refuse_short`, CASE c3_refuse_short, bound 15 bps copied from `execution.hedge.max_slip_bps`)
- Every trading, ledger and economics file equal; only `session_manifest.json#effective_settings_sha256` differs (the labelled override): `runs/compare_c3_on_vs_off.json`.
- 0 refusals, 0 unknown cases; evaluations 2,099,136 and signals 96 on both sides.
- As expected by construction (the walk band, 2 bps, is inside the 15 bps bound). A tight-bound case (bound 1 bp, inside the walk band, first 3 hours) that shows the rule acting runs with batch 4: `../batch4/`.

## C4 book ages on real records
- The 3-hour C4-on run (`runs/v118_c4_on_3h`, CASE c4_entry_checks) made ONE withdrawal, `edge_below_threshold`, with no ages (correct); no stale-rule withdrawal happened in those 3 hours, so the ages were not exercised there.
- The full-day C4-on table of 22 Nov had 14 stale-rule withdrawals; a full-day C4-on run from the batch-4 snapshot is queued after batch 4's gates (`../batch4/runs/v118_c4_on_full`). Until it reports, the ages are covered by the unit tests only.

## Switches left off (23 Nov)
- `arb.entry_hedge_depth_check` (changes entries), `arb.stale_quote_rule` (changes cancels), and every earlier one.
