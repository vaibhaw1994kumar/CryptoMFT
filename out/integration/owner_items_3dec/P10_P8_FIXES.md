# P10 alarm fixes + P8 open basis (owner 3 Dec), one batch

Orders: the owner's "fix all the P10 alarm issues, accelerate" (relayed by the Option 2 session) and the coordinator's ALARM / RECONCILE batch, built once as their union. The owner chose **Telegram** as the alert destination.
Source reports: out/integration/phase4_15oct/P10/P10_ALERTS_REPORT.md and P8/P8_PLAN_VS_EQUITY.md (outer 59958d3).

**Every switch is OFF.** The new profile block `operations:` is absent in every profile, and the raw config, v1_18 and the identity runs are unchanged.

**Tests first.** p10_tests_before_build.log: 16 failed before the build, plus 1 test of today's behaviour that passed.

## Each finding checked in the code before its fix
| # | Finding | Check | Fix | Switch |
|---|---|---|---|---|
| 1 | No alarm leaves the process | VERIFIED: no sender anywhere | `alerting.py` (extended, no new file): `ALARM_EVENT_TYPES`, `alert_record`, `FileAlertSink` (`<run_dir>/alerts.jsonl`), `TelegramAlertSink` and `OutboundAlerts`, a ledger listener (`Ledger.extra_event_listeners`, a new list, empty by default). Details below the table. | `operations.alerts_outbound: false \| file \| telegram` |
| 2 | The resets have no runtime caller | VERIFIED: tests and one drill script only | `TradingSession.operator_action` (the three resets), `paper_live.write_operator_request` / `poll_operator_requests` (the control folder), `cli.py operator-reset ACTION RUN_DIR --operator --reason [--parent-id]`. Details below the table. | `operations.operator_control` |
| 3 | A restart clears the kill switch and the breaker | VERIFIED by code (no persistence) | A new `session_stops` table in the plan store (`save_stop` / `load_stops`). The kill switch and breaker states are saved on every change and restored latched at start (source `RESTART_RESTORE`, plus `STOP_RESTORED_AFTER_RESTART`), so only a reconciled operator reset resumes. | `operations.persist_stops` |
| 4 | The live 1 s monitor has no session state | VERIFIED: `_write_monitoring` passes no `strategy_execution` | `TradingSession.monitor_state()` (kill switch, breaker, open/total residual, lot alarm, alarms held) feeds `LiveOrderBookService.monitor_state_provider`. It lands in `pipeline_monitoring.json`'s `strategy_execution`, so the `active_kill_switches` and residual metrics are live. | `operations.monitor_session_state` |
| 5 | Restart restores only UNWIND_EXHAUSTED_ALARM | VERIFIED (`oms.py` recovery loop) | Restored with the switch: `UNWIND_EXHAUSTED_ALARM` (always), `UNWIND_NO_VENUE_ALARM`, the `HEDGE_ALARM` hold (now written to the plan store), the kill switch and the breaker. | `operations.persist_stops` |
| 6 | HEDGE_LOT_RESIDUAL_ALARM is labelled blocking but holds nothing and never clears | VERIFIED (`_new_risk_hold` does not test it; nothing sets it back) | The new-risk check holds while it stands (`NEW_RISK_HELD_LOT_RESIDUAL`, plan REJECTED). It clears, ledgered as `HEDGE_LOT_RESIDUAL_ALARM_CLEARED`, once the carried residual is below one lot. | `operations.lot_residual_alarm_blocks` |
| 7 | size_rung_metrics counts names the core never emits | VERIFIED (all 5 read 0; reproduced on a hand-built folder) | Now `KILL_SWITCH_STATE_TRANSITION`, `RESIDUAL_LIMIT_BREACH`, `UNWIND_INTENT`. `PARTICIPATION_LIMIT_BOUND` is dropped (a participation cut is a strategy counter, not a ledger event). The old names (`KILL_SWITCH_ACTIVATED`, `RESIDUAL_BREACH`, `HEDGE_UNWIND_SENT`, `UNWIND_SUBMIT`, `PARTICIPATION_LIMIT_BOUND`) are gone. A post-run function, not in any identity file. | none needed |
| 8 | UNWIND_NO_VENUE_ALARM is not in the incident rules | VERIFIED (`hedge_unfilled` lists three other alarms) | A new rule `unwind_no_venue`, OFF by default (`INCIDENT_RULES_DEFAULT_OFF`; every other rule keeps its default) | `incident_capture.rules.unwind_no_venue: true` |
| P8 | The plan-vs-equity check ignores the closing cross-venue basis | VERIFIED by the report's derivation and the code (`economics.reconcile`) | `economics.open_basis_term(positions, mids)` = Σ_v q_v × (mid_v − mean mid). `reconcile(open_basis=…)` compares difference + open_basis with the tolerance and reports the term, its mids and positions. `runner.write_session_artifacts` passes it from the closing marks. The tolerance proposal (P8 item 2) is NOT built: owner. | `operations.economics_open_basis` |

**Item 1 in detail:**
- The Telegram sink posts to `https://api.telegram.org/bot<token>/sendMessage`. The token and chat id are read ONLY from `CMFT_TELEGRAM_BOT_TOKEN` and `CMFT_TELEGRAM_CHAT_ID`; a start with either missing is refused. Neither is ever logged or reported, and only that host is allowed.
- The message carries the event, venue, UTC time and a short reason. Order, parent and account ids are never included.
- A failed send is counted and never raised.
- One message per alarm name per 60 s (ASSUMED); repeats are counted and kept in the file.
- Tests use a fake HTTP call only.

**Item 2 in detail:**
- Every request is ledgered as `OPERATOR_ACTION` with who, when, why and the result.
- A request is REFUSED while its trigger holds:
  - a breaker reset while a net position or an UNKNOWN order is open;
  - an unwind-alarm reset while that plan's residual is open;
  - a kill-switch reset that fails `risk.reset_kill_switch`'s own reconciliation checks.
- The session polls the control folder at most once a second; each file is renamed `.done` or `.refused` with the result written in.

## Open (owner)
- **A real Telegram message.** It needs the owner's bot token and chat id set by the owner in the environment, plus a yes at run time. Nothing was sent.
- **Not restored after a restart (listed):**
  - `HEDGE_LOT_RESIDUAL_ALARM`: in memory only. The carried residual it watches is derived from the plans, so it re-raises on the next lot residual.
  - `NEW_RISK_HELD_RESIDUAL_BREACH`: re-derived while the residual stays open.
  - The dust alarms: they clear by themselves.
  - `CLOSE_PAIR_ALARM` and `REJECT_AFTER_FILL_ALARM`: already once per plan or order across restarts.
- **P8 item 2** (tolerance = 1e-6 + one tick × Σ|q|) is not built.

## Gates
One batch run on the committed heads plus this batch's files; the shared outer files, `profiles.py`, `session_replay.py` and `test_session_replay.py`, as HEAD plus this batch's hunks:
- v1_18 3 h identity against `identity_baselines_3dec`: see `gates_p10/`;
- G0;
- the touched and related tests.

G1 and G3 were not run.
