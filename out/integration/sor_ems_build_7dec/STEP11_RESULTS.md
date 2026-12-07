# Step 11: passive seeking, built as shadow only (build instructions of 7 Dec)

Status: 8 Dec 2026, 11a and 11b built as shadow (switch `sor.parent.algo.passive_seek`, absent = off); 11c DONE (the signal explains almost none of the simulated passive fill fraction); GATE NOT MET (no own fills).

Authority:
- The instruction: "Build in replay now; the gate cannot be passed on simulated fills".
- The owner, this session: "go with your recommendation for any question, without asking me ... complete the entire pipeline".

My recommendation, applied:
- Shadow only. No enforce mode is built. The step's OWNER decision (own perp fills) is not met: there are no mainnet probes. So the policy stays as it is today (post on schedule, take when behind), and the gate is reported NOT MET.

## Reuse note (written before any code)

**EXISTS:**
- `session.py`:
  - `_sor_slice` already decides a slice's tactic from `schedule_urgency`: on schedule, post at the maker venue's touch (PASSIVE); behind, take with a price-capped IOC.
  - `_sor_route_children` does the same per route.
  - `route_inputs` reads the session's books and fee schedule for every venue.
- `ems/venue_selector.py`: `hedge_schedule` (the TWAP and VWAP pieces) and `schedule_urgency` (pure).
- `simulation/venue_state.py`, `VenueState`: per-venue flow, imbalance and depth quality. It is owned by the replay feeder, not by the session, and the parent path in the session does not hold one. The fair value needs only the books and the fees, which the session holds.
- `fees.py`: `fee_schedule.raw_rate_bps(venue, instrument, Liquidity, ts)`.
- The queue model (`simulation/queue_v2/`) gives a fill probability only inside the simulated venue adapter. The session cannot read it per slice.
- Found by reading `_sor_slice`, `_sor_route_children`, `route_inputs`, `schedule_urgency`, `hedge_schedule` and `VenueState`, and by grepping for "fair", "consolidated" and "passive".

**CHANGE:**
- `session.py`, `_sor_slice`: when `sor.parent.algo.passive_seek` is set (mode `shadow`, the only mode), each slice that would be sent also writes one `PARENT_PASSIVE_SHADOW` row: the fair value, the signal, the three costs, what the rule would do, and the tactic actually used. Nothing that is sent changes.
- `session.py`, the algo block check at start: `passive_seek` is checked (keys, numbers, mode). Absent means off.

**NEW (functions inside existing modules; no new file or class):**
- `ems/venue_selector.py`:
  - `fair_value_signal`: the net-of-fee consolidated mid over the eligible venues, and the maker venue's mid against it, in bps. Pure.
  - `passive_seek_choice`: the rule, with E[C_rest] = p * C_passive + (1 - p) * C_take_later + C_wait. Pure.
  - Why venue_selector: it already holds the other pure parent rules (`schedule_urgency`, `hedge_schedule`, `route_slice`), and the session's books are the input. `VenueState` has no consolidated view.
- `session.py`, `TradingSession._sor_passive_shadow`: reads the books and fees and writes the row. One method, so the fixed path and the router path share it.

**Not built (named):**
- p does not come from the queue model. The session cannot reach that model per slice. p is a configured number labelled UNVALIDATED (ASSUMED, 7 Dec), as the instruction allows ("labelled UNVALIDATED until own fills exist").
- C_take_later is set equal to C_take now (no drift assumed). The arrival-cost table of Step 6 is all zeros at 5 ms, and has no horizon of a slice interval.
- Enforce mode: not built (see above).

## Result (7 Dec 2026)

The switch: `sor.parent.algo.passive_seek = {mode: shadow, fill_prob, wait_cost_bps, favour_bps, deadline_s}`.
- Every key is required. `shadow` is the only mode. `fill_prob` must be between 0 and 1. Anything else is refused at start.
- Smoke: `mode: enforce` was refused at start with that message.
- `sor.parent` is ANY in the config schema, so no schema change was needed. The check lives in the session's algo block.

Tests: `tests/test_phase3.py`, class `SorPart7Fix`, three new tests:
- `test_step11_fair_value_is_the_net_of_fee_consolidated_mid` (hand-calculated; a missing or crossed maker book gives unknown, never zero);
- `test_step11_rule_posts_only_when_the_signal_favours_waiting_and_resting_is_cheaper` (every branch);
- `test_step11_shadow_row_records_and_sends_nothing`.

On/off smoke (Mac, 29 Oct):
- Setup: v1_22 TEST profile, a 500k USD TWAP parent of 12 slices over 1,800 s, 300 s lookback; 45 minutes of replay through the observer wrapper.
- Both runs: rc 0, RECONCILED.
- `session_orders.jsonl` is byte-identical on and off.
- `session_fills`, `session_decision_events` and `session_pair_ledger` have equal row counts (942, 471, 464) and no differing row once ledger ids are ignored. The ids shift because the shadow adds ledger rows.
- So nothing sent or filled changes.
- 18 shadow rows, one per sent slice:

| would | why | actual | rows |
|---|---|---|---|
| TAKE | SIGNAL_AGAINST_WAITING | PASSIVE | 13 |
| TAKE | BEHIND_SCHEDULE | IOC_CAPPED | 4 |
| POST | SIGNAL_FAVOURS_WAITING | PASSIVE | 1 |

- Example row: fair value 100.255; Bybit at 100.25/100.26; take +3.50 bps, passive -0.50 bps; E[C_rest] 1.50 bps at p = 0.5 (ASSUMED, UNVALIDATED).

Reading: on these books the signal is near zero (the Bybit mid sits on the net-of-fee consolidated mid), so the rule mostly says take where today's policy posts. That is the size of the open question, not a finding: p is not measured, and the simulator's maker fills are not own fills.

Gates (`gates/11/`, laid on top of item 10):
- tests: 3,090 passed, 1 failed (the recorder rotation timing test under the full parallel suite; run alone, 33 passed);
- v1_18 3-hour identity: 26 of 26 equal;
- G0: PASS.

### 11c, the signal against simulated passive fill quality

DONE (Mac, 7 Dec 2026; all four runs rc 0). Read on 8 Dec with `step11/signal_vs_fills.py`, outputs `step11_results/signal_vs_fills_held.json` (30 Oct) and `signal_vs_fills_fit.json` (29 Oct, the Step 6 fit day, in-sample, reported apart). SIMULATED fills; EXPLORATORY; v1_22 TEST profile, TWAP parent USD 500k, fixed pair, p = 0.5 ASSUMED.

| Slices sent PASSIVE with a shadow row | 30 Oct (held-out) | 29 Oct (fit day, apart) |
|---|---|---|
| All | 19 | 42 |
| Signal favoured waiting | 0 | 3 (2 filled any; fill fraction 0.67; passive cost +0.50 bps) |
| Signal against waiting | 19 (15 filled any; fill fraction 0.78; passive cost −2.24 bps; take cost at decision +1.84 bps) | 39 (29 filled any; 0.59; −1.13 bps; +2.85 bps) |
| Fill fraction on side-signed signal (least squares) | slope −0.052 per bp, R² 0.016 | slope +0.113 per bp, R² 0.029 |

Sign: cost in bps against the shadow's fair value at decision, fees in, positive = a cost (the passive fills below fair value for a buyer show as negative = cheaper than fair).

Reading:
- The signal explains almost none of the simulated passive fill fraction (R² 0.016 held-out, 0.029 on the fit day, and the slopes have opposite signs).
- On the held-out day the signal never favoured waiting, so the rule's POST branch is not tested there at all. 3 slices on the fit day are too few for anything.
- Resting was cheaper than taking at decision in both groups, but these are simulated maker fills, which cannot pass this gate.
- No finding is claimed. The gate stays NOT MET (own fills needed).

Run (Mac, 7 Dec 2026), from the working copy at outer 062858d / core 3dd7f30:
- folder: `~/cmft_mac_runs_20261207/step11c/`;
- wrapper: `step11/run_step11c.sh`, the Step 8b TWAP parent (fixed pair) with the shadow on;
- reader: `step11/signal_vs_fills.py`.

Windows:
- 30 Oct w1 and w2: held-out. Nothing in the rule is fitted, but 30 Oct was not used by any fit.
- 29 Oct w1 and w2: 29 Oct is the Step 6 FIT day, so these two are in-sample for the arrival table, which the shadow does not read. They are reported apart and NOT called held-out.

Singapore was not used: it is busy with the owner's service and a recording until about 07:35 UTC on 8 Dec. Simulated fills cannot pass the gate in any case.

### GATE (Phase 4 exit): NOT MET

It needs own fills (mainnet probes or equivalent). There are none, so the policy stays as today: post on schedule, IOC when behind.

## Added in this order

- New files: none.
- New classes: none.
- New functions:
  - `ems/venue_selector.fair_value_signal`: the net-of-fee consolidated mid and the maker venue's signal (pure);
  - `ems/venue_selector.passive_seek_choice`: post or take with E[C_rest] (pure);
  - `session.TradingSession._sor_passive_shadow`: the shadow row, shared by the fixed path and the router path.
- New constant: `ems/venue_selector.PASSIVE_SEEK_KEYS`.
- Run wrapper and reader (in `out/`, no decision logic): `step11/run_step11c.sh` and `step11/signal_vs_fills.py`.
- New ledger row: `PARENT_PASSIVE_SHADOW`.
