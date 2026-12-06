# Four observe-only switches ON in v1_20 (owner, 7 Dec: "Yes, all four")

Question put to the owner: "Turn on the incident risk state and the three observe-only switches in v1_20?" Answer: "Yes, all four".
The answer names v1_20 only. v1_21 and v1_22 (TEST profiles) are not changed.

## Reuse note (written before any change)

**EXISTS** (searched `src/crypto_stat_arb` and `src/new_backtest` for each key):

| Switch | Built | Read by | Acts in |
|---|---|---|---|
| `incident_capture.risk_state` | 7 Dec, core 0eb23ac | `live_feed.incident_policy`, `IncidentCapture._risk`; `paper_live.py` sets the provider `session.incident_risk_state` | paper and live only (a replay builds no incident ring) |
| `incident_capture.rules.unwind_no_venue` | 3 Dec, P10 fix 8 | `live_feed.INCIDENT_RULES` (in `INCIDENT_RULES_DEFAULT_OFF`) | paper and live only |
| `operations.monitor_session_state` | 3 Dec, P10 fix 4 | `paper_live.py` sets `service.monitor_state_provider = session.monitor_state` | paper and live only |
| `operations.economics_open_basis` | 3 Dec, P8 | `runner.py` adds `economics.open_basis_term` to the plan-against-equity check | replay and paper: the end-of-run check only |

All four are already accepted by `config_schema.py` (`operations` keys) and `incident_policy` (a non-boolean is refused). `economics_open_basis` is already on in v1_22.

**CHANGE**

1. `profiles/perp_perp_maker_taker_v1_20.yaml`: four lines (two under `incident_capture`, two under `operations`) and one header comment line.
2. Tests that pin v1_20's contents:
   - `tests/test_feed_health.py`: the v1_21-against-v1_20 difference set gains the four keys (v1_21 does not set them, as it does not set `persist_stops` or `operator_control`).
   - `tests/test_incident_capture.py`: `RiskState` asserted the candidate does not set `risk_state`; it now sets it.
   - `tests/test_single_candidate.py`: one new test function: the candidate's four switches reach a paper session (the two providers are set, the rule is on, the config carries the open-basis key).
3. `src/new_backtest/profiles.py`: the `operations` switch note says what v1_20 now sets.
4. `out/integration/GATES.md`: v1_20's observed sha256.
5. `CLAUDE.md`: the v1_20 line.

**NEW**: no file, no class, no function in `src/`. One test function.

## What was changed (as the note says, nothing more)

- `profiles/perp_perp_maker_taker_v1_20.yaml`: `incident_capture.risk_state: true`, `incident_capture.rules.unwind_no_venue: true`, `operations.monitor_session_state: true`, `operations.economics_open_basis: true`, and one header comment line. sha256 now `a6f85f70...00d9` (was `70084319...8b30`). v1_20 stays the CANDIDATE, NOT FROZEN, NOT PINNED.
- `tests/test_feed_health.py`, `tests/test_incident_capture.py`, `tests/test_single_candidate.py` (one new test function), `src/new_backtest/profiles.py` (note text only), `out/integration/GATES.md` (v1_20 hash), `CLAUDE.md`.
- v1_21 and v1_22 are unchanged (the owner's yes names v1_20). They now differ from v1_20 by these four keys as well; `test_feed_health` states it.
- No core change. Backup: `crypto_MFT_arb_platform/_backups/v1_20_observe_switches_20261206T*/`.

## What changes in behaviour

| Switch | Replay | Paper / testnet |
|---|---|---|
| `incident_capture.risk_state` | nothing (never read) | each incident manifest and `risk_state.json` carry the session's risk state at the window start, before the trigger, at the trigger and at the window end |
| `incident_capture.rules.unwind_no_venue` | nothing | an `UNWIND_NO_VENUE_ALARM` opens an incident window |
| `operations.monitor_session_state` | nothing | the 1 s monitor shows the kill switch, the breaker and the residual |
| `operations.economics_open_basis` | the check `plan_net_pnl_matches_equity_pnl` in `economic_reconciliation.json` gains `open_basis`, `open_basis_inputs` and `difference_plus_open_basis`, and passes or fails on the difference plus the open basis | the same check at session end |

No signal, order, fill or P&L figure reads any of the four.

## Before and after (v1_20, 29 Oct, first 3 hours, clip 1 SOL; mechanics only, no P&L claim)

Before = the v1_20 run made earlier on 7 Dec with the four off (`cost_chain_incident_7dec/gates/runs/v120_smoke_3h`). After = `gates/runs/v120_on_3h`.

- 32 files compared, 30 equal. Different: `economic_reconciliation.json` and the manifest's `effective_settings_sha256`.
- The one difference in `economic_reconciliation.json` is the detail of check 8: it now ends "open basis 0 (sum of each venue's open position x its mid minus the mean mid), difference + open basis 0.0". The check passes in both arms.
- **Limit of this run:** the window has no fill and ends flat, so the open-basis value is 0. It shows the term is computed and written and that nothing else moves. The value with an open position is covered by the unit tests (`test_economic_ledger.py`, P8), not by this run.

## Not done

- The three live-only switches were not run in a live paper session. The new test builds a paper session from the candidate's own setup (no feed started) and checks the two providers, the rule and the config key.
- G1 and G3 not run (owner's gate rule of 1 Dec).

## Gates

- Tests (`gates/test_files.txt`, 99 files, `-n 6`): 2,962 passed, 1 failed, 2 skipped, 13 xfailed. The failure is `test_live_feed_a9.py::RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, a recorder timing test under machine load; the file alone passes 33/33 (`gates/tests_a9_alone.out`). The same file failed under load in the two earlier gate runs of 7 Dec.
- v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h`: 26/26 equal.
- G0: PASS (31 pass, 0 fail).
- Another session had uncommitted work in the tree when the gates ended (core `fees.py`, `private_stream.py`, `testnet.py`; outer `tests/test_fee_paths.py`, `tests/test_private_stream.py`). Not part of this commit; the gates ran with whatever of it was present.

## Part 2: the same four in v1_21 and v1_22 (owner, 7 Dec: "Yes, both")

Question put to the owner: "Turn the same four switches on in v1_21 and v1_22 too?" Answer: "Yes, both". Both are TEST profiles and may never send orders.

### Reuse note (written before any change)

**EXISTS**: the four switches and their readers, as in the table at the top. v1_22 already sets `operations.economics_open_basis` (owner 5 Dec).

**CHANGE**

1. `profiles/perp_perp_maker_taker_v1_21.yaml`: four lines and one header comment line.
2. `profiles/perp_perp_maker_taker_v1_22.yaml`: three lines (it has the open-basis key already) and one header comment line.
3. Tests that pin the three profiles against each other:
   - `tests/test_feed_health.py`: v1_21 against v1_20 goes back to the five keys it had before Part 1.
   - `tests/test_phase3.py`: v1_22's `operations` block now equals v1_21's (the open-basis key was the one difference).
   - `tests/test_incident_capture.py`: v1_20, v1_21 and v1_22 set the key and the rule; v1_19 does not.
   - `tests/test_single_candidate.py`: no change (it reads the candidate and v1_19).
4. `src/new_backtest/profiles.py` (the `operations` note) and `CLAUDE.md` (the v1_20 line): say all three set them.

**NEW**: nothing. No file, class or function.

### What was changed (Part 2)

- `profiles/perp_perp_maker_taker_v1_21.yaml`: the four keys and one header line. `profiles/perp_perp_maker_taker_v1_22.yaml`: three keys (it had `economics_open_basis`) and one header line. Both stay TEST.
- `tests/test_feed_health.py`, `tests/test_phase3.py`, `tests/test_incident_capture.py`, `src/new_backtest/profiles.py` (note text), `CLAUDE.md`.
- v1_21 against v1_20 is back to the five keys it differed by before Part 1. The `operations` blocks of v1_21 and v1_22 are now equal.
- No core change. Backup: `crypto_MFT_arb_platform/_backups/v1_21_v1_22_observe_switches_20261206T*/`.

### Gates (Part 2), cut short at the owner's word ("Accelerate or cut short the gates")

- Tests (`gates_part2/test_files.txt`, 99 files, `-n 6`): 2,970 passed, 2 failed, 2 skipped, 13 xfailed. Both failures are recorder timing tests in `test_live_feed_a9.py` under machine load; the file alone passes 33/33 (`gates_part2/tests_a9_alone.out`).
- The 736 tests in every test file naming v1_21 or v1_22 pass.
- v1_18 3-hour identity: 26/26 equal. G0: PASS (31 pass, 0 fail).
- **Not run:** the 3-hour smoke runs of v1_21 and v1_22 (cut). The effect of the one key a replay reads (`economics_open_basis`) was shown on v1_20 in Part 1, and v1_22 has run with it since 5 Dec. G1 and G3 not run. No live paper session.

## Added in this order

- New files: none in `src/`. Results: this file, `gates/` and `gates_part2/`.
- New classes: none.
- New functions: one test, `tests/test_single_candidate.py::PaperAcceptsReplayFidelitySwitches::test_the_candidates_four_observe_switches_reach_a_paper_session` (the candidate's switches reach a paper session; a v1_19 session has none of them).
