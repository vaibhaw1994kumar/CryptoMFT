# Cost-chain split and incident risk state (user, 7 Dec: "Yes, build both")

Two items from the status count (`ems_sor_review_6dec/STATUS_AGAINST_DOCS_6DEC.md`, items 10 and 15). Started at core 59d4ac4 / outer 1988135.

## Reuse note (written BEFORE any code)

### Item A: split the unattributed part of the cost chain

- **EXISTS.** `crypto_stat_arb/metrics.py`, function `_cost_chains`: the one place the per-hedge-child chain is built. It computes `quote_price_rest_bps = quote_price_term_bps - quote_price_amend_bps`, described as "tick rounding, price improvement and the M0 / P basis". The same file holds `COST_DICTIONARY`, `FRAMEWORK_HEADING_OF` and `cost_dictionary_markdown` (which generates `docs/metric_dictionary.md`).
  - How I searched: grep for `CHAIN_TERMS`, `quote_price_rest_bps`, `_cost_chains` and `session_cost_chain` in the core, `new_backtest`, `tests` and `scripts`. One builder (`metrics.py`), one writer that writes the rows as given (`session_replay.py:2128`), tests in `tests/test_shortfall_split.py`. No second function does this job.
- **CHANGE.** In `_cost_chains` every chain row gains four parts that sum exactly to `quote_price_rest_bps`, plus a check term. Pair rows carry the same parts. `COST_DICTIONARY` and `FRAMEWORK_HEADING_OF` gain the rows (heading: none), the rest row's description names its parts, and `docs/metric_dictionary.md` is regenerated.
  - The algebra, with sgn = +1 for a maker buy, M0 the signal's quote price, P the maker fill price, H0 the signal's hedge price, k = 10,000 / P:
    - `quote_price_term = sgn x (H0 - M0) / M0 x 1e4 - sgn x (H0 - P) / P x 1e4`
    - `= sgn x (H0 - M0) x (1/M0 - 1/P) x 1e4` (the reference basis: the same gross edge in bps of M0 against bps of P)
    - `+ sgn x (placed limit - M0) x k` (placement: tick rounding and any adjustment between the signal's price and the limit sent)
    - `+ sgn x (filled limit - placed limit) x k` (the amends: already `quote_price_amend_bps`)
    - `+ sgn x (P - filled limit) x k` (price improvement: the fill price against the limit at the fill)
  - When the limits were not recorded the placement and improvement parts cannot be separated. They are then 0 and their sum, `sgn x (P - M0) x k`, goes to an explicit `quote_price_unattributed_bps`. With the limits recorded that term is 0.
- **NEW.** One tuple constant, `QUOTE_PRICE_REST_PARTS`. No function, class or file.
- **Not changed.** `CHAIN_TERMS`, every existing value, `residual_bps`, the shortfall, any decision. No switch: the columns are added to a report that is built after the run. `session_cost_chain.jsonl` rows gain keys on profiles with `cost_chain` on (v1_19 and later); v1_18 does not write that file.

### Item B: the risk state in an incident capture

- **EXISTS.**
  - `crypto_stat_arb/live_feed.py`: `IncidentCapture` (the ring: a mark every `mark_seconds` with the file sizes and a copy of each book; `_mark`, `_cut`, `_record`), `write_incident` (the manifest), `incident_policy` (the block's validation and defaults).
  - `crypto_stat_arb/session.py`: `TradingSession.monitor_state()` (kill switch, breaker, open residual, alarms held; P10 fix 4) and `alert_context()` (confirmed residual, pending hedge quantity, oldest exposure age, why execution is blocked).
  - `crypto_stat_arb/paper_live.py` line 399: where the paper session gives the ring its extra files and its ledger events.
  - How I searched: grep for `incident`, `monitor_state`, `alert_context`, `positions` in `live_feed.py`, `paper_live.py`, `session.py`, `oms.py`; read `tests/test_incident_capture.py` and `tests/test_session_breaker.py`.
- **CHANGE.**
  - `incident_policy`: one key, `risk_state`, default false.
  - `IncidentCapture._mark`: with the key on and a provider set, each mark also stores the provider's answer. A provider error is recorded in the mark and never stops it.
  - `IncidentCapture._cut` / `_record` and `write_incident`: the manifest gains `risk_state` with three samples (the mark at the window start, the last mark at or before the trigger, the mark at the window end) and their times. With the key off the manifest is unchanged.
  - `paper_live.py`: the paper session sets the provider when the key is on.
- **NEW.** One function, `TradingSession.incident_risk_state(now_ns)`: `monitor_state()` plus `alert_context()` plus the position per venue and the count of open orders per venue. Aggregates only, no order ids. One attribute, `IncidentCapture.risk_state` (the provider). No class, no file.
- **Limits, stated now.** The state is sampled at the ring's marks (every 5 s by default), not at every event. The offline cut of an old recording has no session and so no risk state. A replay of a window does not seed positions from it: that is not built here.
- **OFF by default.** Live sessions only (a replay never builds the ring). Setting `incident_capture.risk_state: true` in the candidate is the owner's decision.

## What was built

Tests were written first: 10 failed before the build (`tests_before_build.log`), all pass after.

### Item A: the cost chain

`crypto_stat_arb/metrics.py`, `_cost_chains`. Every chain row and every pair row now carries four parts that sum exactly to `quote_price_rest_bps`:

| New term | What it is |
|---|---|
| `quote_price_basis_bps` | The same gross edge counted in bps of the signal's quote price against bps of the fill price. A change of reference, not a trading cost. |
| `quote_price_placement_bps` | The signal's quote price to the limit sent: tick rounding and any adjustment at placement. |
| `quote_price_improvement_bps` | The fill price against the order's limit at the fill. Negative means filled better than the limit. |
| `quote_price_unattributed_bps` | What is left. About 0 when the limits were recorded. Without them it holds placement and improvement together, because they cannot be separated. |

Each row's `basis` says which case applies (`quote_price_split`: OBSERVED or ESTIMATED). The dictionary (`COST_DICTIONARY`, `docs/metric_dictionary.md`) has the four rows, each with framework heading "none".

### Item B: the incident risk state

- `incident_capture.risk_state` (default false). With it on, the ring keeps the session's risk state at every mark and takes one more sample when a trigger is raised.
- The incident manifest gains `risk_state`, also written as `risk_state.json`: the state at the window start, at the last mark at or before the trigger, at the trigger itself, and at the window end, each with its time.
- The state is `TradingSession.incident_risk_state(now_ns)`: kill switch, breaker, open residual, alarms held, the alert context (confirmed residual, pending hedge quantity, oldest exposure age, why execution is blocked), the position per venue, and the count of orders that may still be live per venue. No order ids.
- With the key on and no session behind the recorder, the manifest says `NO_PROVIDER`. A provider error is written into the sample and counted (`risk_state_errors`); it never stops a mark.

### Changes against the reuse note

- The note said three samples. There are four: the trigger itself is sampled as well, because the last mark can be up to `mark_seconds` (5 s) older than the trigger.
- The note mentioned a check term for item A. It is not needed: the unattributed term is defined as the remainder, so the sum is exact by construction.
- One bug found and fixed before the gates: my first version called `oms.order_may_be_live` with one argument. The empty-session test did not reach it, so I added a case with live, filled and never-sent orders.

## Not done here

- No profile was changed. `incident_capture.risk_state` is off in every profile, v1_20 included.
- The risk state was not exercised in a live paper session. The profile loader accepts the key on v1_20 and refuses a misspelt one (checked by a real profile load); the ring, the manifest and the session function are covered by unit tests on synthetic frames.
- A replay of an incident window does not seed positions from `risk_state`.
- The offline cut of an old recording has no session, so it writes no risk state.
- Placement is not split further into "tick rounding" and "other adjustment": the chain record does not carry the tick.

## The split on real replay rows

`real_rows_check.txt`: the new formulas applied to the inputs of chain rows that two earlier v1_20 replays of 29 Oct already wrote (91 rows; old code wrote the inputs, the check recomputes the parts from them). EXPLORATORY, simulated fills.

| Run | Rows | `quote_price_rest` largest | of which basis | placement | improvement | unattributed |
|---|---|---|---|---|---|---|
| `sim_integrity_30nov/own1_paper/measure/own1-on` | 80 | 0.0019 bps | all of it | 0 | 0 | 1e-15 |
| `tier3_onoff_6dec/off` | 11 | 0.0006 bps | all of it | 0 | 0 | 4e-16 |

Reading: in simulation the catch-all term was already tiny and is entirely the change of reference. The simulator places at the signal's price and fills at the limit, so placement and price improvement are exactly 0. They can only be non-zero on real fills. For scale, the amend term on the same rows averages -0.89 and -0.46 bps.

The gate's own smoke (v1_20, the 3-hour window, `cost_chain` on) ran to rc 0 but that window has no fill, so it wrote 0 chain rows and shows only that nothing breaks.

## Gates (`gates/`)

Tree: core 59d4ac4 and outer c6805ef plus this batch. **Another session's uncommitted work was in the same tree when the status was read after the run** (core `simulation/fill_engine.py`, `simulation/queue_adapter.py`; outer `new_backtest/profiles.py` and three test files). That session committed it before this batch (core 9f96308, outer eaaa9c7: `maker.fill_lot_floor`, OFF), so this batch sits on top of it. This batch was not gated on a tree without it.

| Gate | Result |
|---|---|
| Tests (99 files) | 2,958 passed, **4 failed**, 2 skipped, 13 xfailed |
| The 4 failures | All in `tests/test_live_feed_a9.py` (recorder timing: a 1 s arrival backlog, a 24 ms rotation against a 5 ms limit, a directory race). The Mac was at load 10 with a second gate run going. Alone: **33 of 33 pass** (`tests_a9_alone.out`), with this batch's `live_feed.py` in place. |
| v1_18 3-hour identity | 26 of 26 equal |
| G0 | PASS, 31 of 31 |
| G1, G3 | not run |
| Profile load with the new key | v1_20 as is: false; set true: accepted; misspelt: refused |

## Added in this order

- New files: none in the source tree. Results: this folder.
- New classes: none.
- New functions: `TradingSession.incident_risk_state` (the state an incident keeps; nothing existing returns positions and live-order counts together with the monitor state), `IncidentCapture._risk` and `IncidentCapture._risk_block` (the sample and the manifest block; kept inside the ring's own class).
- New constant: `metrics.QUOTE_PRICE_REST_PARTS`.
- New profile key: `incident_capture.risk_state` (default false, set in no profile).
- New attribute and keyword: `IncidentCapture.risk_state`, `write_incident(risk_state=)`.
- New output fields: four `quote_price_*_bps` terms and `basis.quote_price_split` on chain and pair rows; `risk_state` in an incident manifest and `risk_state.json`, only with the key on; `risk_state_errors` in the ring's counts.
