# P10 (F16/F17): alert channel and per-alarm failure disposition

**Report only. Read at core c57d616 / outer bf987c4** (`git rev-parse --short HEAD` in `crypto_MFT_arb_platform/src/crypto_stat_arb` and in `Newproject`). All code was read from committed HEAD with `git show HEAD:<file>`; the uncommitted edits of the other session were not read. No code was run. "C:" = core file, "O:" = outer file. Line numbers are HEAD line numbers.

## Summary

- **No alarm leaves the process to a person.** There is no email, webhook, Slack, Telegram, pager or HTTP sender in core or outer code. A grep for `smtplib|sendmail|webhook|slack|pagerduty|telegram|discord|opsgenie|twilio|notifier|pushover` finds only the hedge-cap name `touch_slack`. The one network call is `urlopen` in C:contract_master.py:428, which fetches contract specs. The prior note is **confirmed**: O:out/integration/w1/W1_RESULTS.md:13 says "No delivery channel (none exists; a network sender needs its own decision)", and :64 lists "A delivery channel for alerts" as an open owner item. The audit says the same (out/integration/audit/A1_feed_health.md:24, :153; DELIVERABLE_F_risk_register.md:46, R29).
- **`alerting.py` is an ownership table, not a sender.** It defines six alert types, each with an owner string, severity and response target (C:alerting.py:8-64). It classifies monitor breaches (:96-103) and adds an alert when the kill switch is ACTIVE or a job FAILED (:124-160). Its only consumer is `PipelineMonitor`, and the result is written to two local files: `pipeline_monitoring.json` and `pipeline_metrics.prom` (C:monitoring.py:370-461).
- **The live 1-second monitor has no strategy state.** The feed service's `_write_monitoring` (C:live_feed.py:1852-1920) passes no `strategy_execution`, so kill-switch, residual and order-reject metrics are absent while a session runs. The kill-switch/residual alerts appear only in the **end-of-session** `pipeline_monitoring.json` written by `runner.write_session_artifacts` (C:runner.py:428-478, called from C:paper_live.py:778). The core README says the opposite: "When a paper OMS is attached, the same envelope adds correlated strategy/execution and trading-control telemetry" (C:README.md:124).
- **Nothing reads the `.prom` file.** `prometheus-client` is a declared dependency (C:pyproject.toml:40), but no `start_http_server`, node_exporter textfile config, Alertmanager or Grafana config exists in either repo.
- **There are three local, out-of-band traces, and none notifies a person:**
  - The paper ledger stream `ledger_stream.jsonl` (C:paper_live.py:346-361).
  - Incident capture: a ledger alarm cuts a 90 s + 5 s recording window to `incidents/<id>/`. Rules are at C:live_feed.py:930-941, wiring at C:paper_live.py:345/361, and v1_18 sets `incident_capture.enabled: true` (profile line 245-246).
  - `scripts/paper_watcher.py` (outer), which writes `alerts.jsonl` and prints `ALERT` lines "meant to be streamed to an operator" (O:scripts/paper_watcher.py:24). The watcher only scans the child's stderr for `ERROR`/`WARNING`/`Traceback` (:159-163) and checks data growth. The OMS, session, risk, breaker and private-stream modules contain no `logger.` calls, and `ledger.record` does not log (C:ledger.py:115-127). So **no ledger alarm (kill switch, breaker, unwind, margin, limit) reaches the watcher while the session runs**. Only feed-service `LOGGER` lines do (e.g. `RECONNECT_STORM` C:live_feed.py:2006, watchdog :1846). **After each cycle**, the watcher runs `analyze-session` and raises one ALERT per audit issue (O:scripts/paper_watcher.py:268-302). The audit's dry-run component checks `kill_switch_inactive`, `no_open_residual`, `no_open_residual_breach` and `no_unresolved_order_states` against the paper summary (C:session_audit.py:517-560). So a kill switch still ACTIVE at session end, or a residual left open, does reach the watcher's `alerts.jsonl`/stdout, but only post-cycle, only in watcher runs (INTERNAL_PAPER `live-paper` cycles) and still only to a local file.
- **Human reset exists only as a function. No runtime path calls it.** `oms.recover_kill_switch` (C:oms.py:1116), `session.reset_breaker` (C:session.py:1247) and `oms.reset_unwind_exhausted_alarm` (C:oms.py:1705) have no caller in `cli.py`, `paper_live.py` or `session.py`. The callers are tests, one testnet drill script (O:scripts/testnet_amend_drill.py:841) and the old backtester. No CLI subcommand resets anything (C:cli.py `add_parser` list). In practice the only way out of a latched stop is ending the process.
- **A restart clears the kill switch and the breaker, but restores the unwind-exhausted hold.** On a restart, OMS recovery restores only `UNWIND_EXHAUSTED_ALARM` from the plan store (C:oms.py:469-478). No persistence of the kill switch or breaker was found in C:plan_store.py or C:resilience.py (grep), so both start clear in a new process (inferred from code, not run). `kill_switch_status.json` is written at session end (C:runner.py:355-357), but nothing in paper_live.py, session.py, cli.py or runner.py reads it at start-up (grep). `UNWIND_NO_VENUE_ALARM` is persisted under its own name (C:oms.py:1667), but rehydration looks only for `UNWIND_EXHAUSTED_ALARM`, so it does **not** survive a restart.
- **Inventory: 62 alarm-type event names.**
  - 55 are ledger events: 49 with a row of their own, plus 6 clear/resume partners folded into a row's "latch / clear" cell (`MARGIN_PRICE_RESUME`, `CLOCK_CROSS_CHECK_AGREE`, `HEDGE_DUST_ALARM_CLEARED`, `DUST_BOUND_CLEARED`, `PRIVATE_STREAM_UP`, `PRIVATE_STREAM_GAP_CLOSED`).
  - 7 are not ledger events: 3 plan-store-only (`CLOSE_PAIR_ALARM`, `DUST_ALARM`, `DUST_ALARM_CLEARED`), 1 router trace (`SCOPED_RATE_LIMIT_EXCEEDED`), 2 structured log/stderr (`RECONNECT_STORM`, `RUNTIME_WATCHDOG_FORCED_STOP`) and 1 paper row (`OWNER_LEASE_LOST`).
  - Under the task's literal patterns alone the count is **21**:
    - 10 `*_ALARM`: 8 ledger plus the 2 plan-store `CLOSE_PAIR_ALARM` and `DUST_ALARM`.
    - 2 `KILL_SWITCH_*`.
    - 1 `LIMIT_STATE`.
    - 7 `BREAKER_*`, which include both `*_TRIP*` names.
    - `MARGIN_PRICE_PAUSE`.
    - With the three `*_ALARM_RESET` / `*_ALARM_CLEARED` partners added, it is 24.
  - 17 of the 49 ledger event names with their own row only record and count. None of the 62 notifies anyone.

## Inclusion rule and legend

Included: every event name matching `*_ALARM*`, `KILL_SWITCH_*`, `BREAKER_*`, `LIMIT_STATE`, `*_LIMIT_STATE_TRANSITION`, `MARGIN_*` (state/alert/pause), `NEW_RISK_HELD_*`, `RESIDUAL_LIMIT_BREACH`, `RESIDUAL_BREACH_KILL_ESCALATION`, `EXPOSURE_OPEN_NOT_FLATTENED`, `HEDGE_CHAINS_ESCALATED`, `DUST_BOUND_REACHED`, `DUST_AGE_REACHED`, `CLOSE_PAIR_*` (alarm/beyond-flat), `CANCEL_OWED_UNRESOLVED`, `FEED_HEALTH_STATE`, `FEED_CONTROL_STATE_TRANSITION`, `TIME_INTEGRITY_BLOCK`, `CLOCK_CROSS_CHECK_*`, `WALL_CLOCK_STEP`, `PRIVATE_STREAM_*` (down/up/gap closed/query owed/unknown order), `RECONCILIATION_DISAGREEMENT`, `RESTART_GAP_EXCEEDS_LOOKBACK`, `RECOVERY_RISK_RESERVATION_FAILED`, `RISK_GATE_WOULD_REFUSE`, `SCOPED_RATE_LIMIT_EXCEEDED`, `ORPHAN_ORDER_UPDATE_REJECTED` and `LATE_REPORT_FOR_CLOSED_PLAN` (both are kill-switch triggers), plus the structured-log `RECONNECT_STORM` / `RUNTIME_WATCHDOG_FORCED_STOP` and the paper row `OWNER_LEASE_LOST`. A clear/resume partner gets its own row only where it carries a disposition (an operator reset). Otherwise it is folded into its alarm's "latch / clear" cell. Enumeration method: an AST pass over every committed `.py` file (excluding the stale nested copy, `advanced_backtest/`, `runs/`, `reports/` and `tests/`) for `*.record("X"`, `_record("X"`, `_residual_event(plan, "X"`, `_persist(plan, ts, "X"` and `ledger_event="X"` (string literals only), plus targeted greps.

**Sink** (where the event lands): **L** = session ledger (in memory; in paper/live also appended to `ledger_stream.jsonl` when the journal is on, C:paper_live.py:346-361). **P** = plan store only (`_persist`, C:oms.py:580-588). **T** = router trace only. **S** = feed-service structured log plus Python `LOGGER` (stderr).
**Channel** (anything beyond the sink): **I** = raises an incident-capture window (C:live_feed.py:930-941, local files; v1_18 on). **E** = shows as an alert in the end-of-session `pipeline_monitoring.json` (kill switch ACTIVE → `RISK_BREACH`, C:alerting.py:135-137, C:monitoring.py:215-219; residual metric C:monitoring.py:185-196). **W** = reaches `paper_watcher` live through stderr. **W\*** = reaches `paper_watcher` only after the cycle, through the `analyze-session` audit of the paper summary (kill switch state, open/carried residual, residual breach, unresolved orders; C:session_audit.py:517-560). **A** = tagged "alert" in the stage metrics, a summary counter only (C:metrics.py:254-255). **none** = nothing beyond the sink. **No row has a channel that reaches a person.**

Actions: **KILL** = kill switch (`risk.kill_switch`; refuses package reservations C:risk.py:1676 and releases of queued non-risk-reducing requests C:oms.py:2190-2191). **PAUSE** = no new risk/quotes, hedges/unwinds/cancels continue. **CANCEL** = withdraw resting quotes. **FLATTEN** = sends a reducing order. **LOG** = record (plus counter) only.

## Tables

### OMS residual, unwind and hedge

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `UNWIND_EXHAUSTED_ALARM` | oms.py:1628 (+P :1629) | L,P | every unwind attempt spent, residual still out of bound, no unwind working (:1612-1621) | PAUSE: `_new_risk_hold` refuses new risk (oms.py:3621-3628). Feeds breaker `on_failed_unwind` (session.py:1124-1125; v1_18 `trip_on_failed_unwind: true`) → TRIP. With `exhausted_flatten` (v1_18 true) the residual is flattened at the kill (oms.py:1596-1609) | latched, once per plan; survives restart (oms.py:469-478) | yes: `reset_unwind_exhausted_alarm` (oms.py:1705), named operator required; **no runtime caller** | I (`hedge_unfilled`), A |
| `UNWIND_EXHAUSTED_ALARM_RESET` | oms.py:1713 | L,P | the operator reset | clears the hold; "The residual itself is not touched" (:1706) | n/a | is the reset | none |
| `UNWIND_NO_VENUE_ALARM` | oms.py:1666 (+P :1667) | L,P | every unwind venue untradable for ≥ `max_residual_age` (:1670-1680), or at the residual kill (:2550-2553) | PAUSE (stored in `unwind_exhausted_alarms`, :1663-1664); breaker failed-unwind rule → TRIP (session.py:1124); "No order is sent" (:1656) | latched per episode; **not rehydrated after restart** (rehydration matches only `UNWIND_EXHAUSTED_ALARM`, :473) | same reset function; no runtime caller | none (not in `INCIDENT_RULES`). Switch `residual_policy.unwind_no_venue_alarm` default False (config.py:359); not set in v1_18 (grep) |
| `RESIDUAL_LIMIT_BREACH` | oms.py:2100 (`_residual_event`) | L,P | residual unwind not bounded (:2093-2106) | LOG; starts the breach clock behind `NEW_RISK_HELD_RESIDUAL_BREACH` and the optional kill escalation | once per episode with dust carry, else every tick (:2098) | no | none |
| `RESIDUAL_BREACH_KILL_ESCALATION` | oms.py:2546 | L | breach open longer than `kill_after_ns` (:2532-2536) | KILL (`OMS_RESIDUAL_BREACH`, :2538) + cancel non-reducing (:2542-2545) + exhausted flatten + no-venue alarm | latched (kill switch) | kill reset (see Kill switch) | via `KILL_SWITCH_STATE_TRANSITION`: I, E. **Off in v1_18**: `kill_after_ms` absent from the profile, default None (config.py:355-358) |
| `EXPOSURE_OPEN_NOT_FLATTENED` | oms.py:2560 | L | at the residual kill, every unwind venue down (:2554-2560) | LOG (statement with figures; "no order is sent", :2549) | once per plan | no | none |
| `HEDGE_ALARM` | oms.py:5402 | L | hedge status queries exhausted (UNKNOWN unresolved) (:5396-5400) | chain → FAILED; PAUSE (adds to `unwind_exhausted_alarms`, :5404); KILL `OMS_HEDGE_UNKNOWN` + cancel open orders (:5405-5407) | latched; the hold is set with `setdefault` in memory only (no `_persist` of this name), so **not rehydrated** by :469-478 | kill reset + `reset_unwind_exhausted_alarm`; no runtime caller | I (`hedge_unfilled`), A, E (via kill) |
| `HEDGE_CHAINS_ESCALATED` | oms.py:1328 | L | breaker trip escalates chains with nothing in flight (:1307-1330, called session.py:1175) | each chain → ESCALATED → its own unwind | one-shot | no | I (`unknown_order_state`) |
| `HEDGE_LOT_RESIDUAL_ALARM` | oms.py:4485, 4620 | L | carried sub-lot residual reaches one hedge lot | LOG. Shows as `execution_blocked_reason: lot_residual_alarm` in alert context (oms.py:1698-1699), but **`_new_risk_hold` does not test it** (oms.py:3592-3628), so nothing is held | "PERSISTENT ... there is no auto-clear" (oms.py:383); no setter back to None exists | **no reset path at all** | I (`hedge_unfilled`) |
| `HEDGE_DUST_ALARM` | oms.py:4881 (+P `DUST_ALARM` :4885) | L,P | carried dust older than `dust_alarm_after_s` (v1_18 60 s) (:4876) | LOG ("it blocks nothing", profile comment) | clears by itself when the dust clears (`HEDGE_DUST_ALARM_CLEARED` :4822, P `DUST_ALARM_CLEARED` :4823) | no | none |
| `DUST_BOUND_REACHED` | oms.py:4945, 5006 | L | aggregate carried dust ≥ `dust_max_notional_usdt` (v1_18 50, rule `aggregate`) | CANCEL non-reducing quotes (`DUST_BOUND_CANCEL`, :4946/:5008) + remedy hedges; PAUSE per POLICY_TABLE (ems/tactics/base.py:108, observe-only table) | clears by itself (`DUST_BOUND_CLEARED` :4962/:5021) | no | none |
| `DUST_AGE_REACHED` | oms.py:4990 | L | one dust balance older than `dust_max_age_s` (v1_18 300) | LOG: "alarm only: shown in the end-of-day report and the operator summary; no stop" (:4992) | once per balance; re-arms on clear (:4826) | no | none (end-of-session `operator_open_items`, paper_live.py:829) |
| `CLOSE_PAIR_BEYOND_FLAT` / `CLOSE_PAIR_ALARM` | oms.py:4459 (L); 4457 (P only) | L,P | a close-pair fill took the position past flat (:4454) | LOG ("persistent alarm on record", :4448) | once per plan, also across restart | no reset exists | none |
| `REJECT_AFTER_FILL_ALARM` | oms.py:3176 (+P :3180) | L,P | a REJECTED report for an order with fills | LOG (plus the re-query at :3166-3170) | once per order, across restarts (:462-466) | no | none |
| `CANCEL_OWED_UNRESOLVED` | oms.py:2512 | L | owed cancel re-sent `cancel_owed_resends` times, venue still shows the order (:2510-2514) | LOG (`alarm=True`); the order is dropped from the owed set | one-shot | no | none |
| `NEW_RISK_HELD_RESIDUAL_BREACH` | oms.py:3605 | L | new risk while a residual breach is open | PAUSE (plan closed REJECTED) | clears when the breach clears | no | none |
| `NEW_RISK_HELD_HEDGE_UNKNOWN` | oms.py:3618 | L | new risk while a chain is UNKNOWN/ESCALATED | PAUSE | clears when the chain resolves | no | I (`unknown_order_state`) |
| `NEW_RISK_HELD_UNWIND_EXHAUSTED` | oms.py:3622 | L | new risk while any unwind/hedge alarm is held | PAUSE | until the alarm reset | via alarm reset | none |
| `NEW_RISK_HELD_RESTART_RECONCILIATION` | oms.py:3597 | L | new risk with `restart_reconcile_gate` closed | PAUSE | clears on reconciliation (oms.py:5646-5713) | operator reconciles if gap > lookback (oms.py:5521) | none |

### Kill switch

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `KILL_SWITCH_STATE_TRANSITION` | risk.py:470 (ACTIVATED/REASSERTED), 517 (RESET) | L | see sources below | KILL. Cancels depend on the caller (below) | latched; `reconciliation_required_before_resume: True` (risk.py:466) | `oms.recover_kill_switch` (oms.py:1116) → `risk.reset_kill_switch` (risk.py:477-497): requires APPROVED latest reconciliation, no suspended venue, exposure NORMAL, no margin BREACH. **No runtime caller**; state not persisted, so a new process starts INACTIVE (inferred) | I (`kill_switch`, where `state=ACTIVE`), E and W\* (only at session end), A |
| `KILL_SWITCH_CANCEL_ALL_COMPLETE` | oms.py:915, 1049, 1093, 1101; `ledger_event` at 2544 | L | follows a kill: cancel-all done | records the cancel count | one per kill | n/a | none |

Kill-switch sources (`source=` / `operator_id=`). Every one ends in the same `KILL_SWITCH_STATE_TRANSITION`:

| Source | Site (C:) | Trigger | Cancel in the same path |
|---|---|---|---|
| `OMS_RECOVERY` | oms.py:517 (+`RECOVERY_RISK_RESERVATION_FAILED` :522) | a recovered plan's risk reservation cannot be rehydrated | none in that block (not checked further) |
| `OMS_LATE_REPORT` | oms.py:2254 | report on a CLOSED plan reveals a new fill (`LATE_REPORT_FOR_CLOSED_PLAN` :2251), once per plan | none in that block. Whether v1_18 `late_fill_after_close: reopen` bypasses this path: **not checked** |
| `OMS_RESIDUAL_BREACH` | oms.py:2538 | residual breach open past `kill_after_ns` (off in v1_18) | yes, non-reducing (:2542) |
| `OMS_ORDER_DEADLINE` | oms.py:2694 | venue report and queries unanswered (`kill_on_unresolved`, default True, execution.py:473) | yes, `cancel_open_orders` (:2698) |
| `OMS_ORDER_REDUCER` | oms.py:2927, 2945 (+`ORPHAN_ORDER_UPDATE_REJECTED` :2931/:2949) | update for an unknown parent or child | none; raises `ValueError` |
| `OMS_HEDGE_UNKNOWN` | oms.py:5406 | hedge status queries exhausted (with `HEDGE_ALARM`) | yes (:5407) |
| `RMS_MARGIN` | risk.py:743 | venue margin state → BREACH | yes, in `oms.evaluate_margin` (oms.py:1047-1050) |
| `RMS_EXPOSURE` | risk.py:1384 | exposure control state → BREACHED (`EXPOSURE_LIMIT_STATE_TRANSITION` risk.py:1374) | not checked |
| `RMS_RECONCILIATION` | risk.py:2298 | reconciliation REJECTED with a non-trade-break issue | yes, in `oms.reconcile_risk_state` (oms.py:912-916) |
| `LIMIT_DAILY_LOSS_STOP`, `LIMIT_MISSING_MARKS` | session.py:1453 via `_limit_trip` (:1445) | A2 daily loss ≤ limit (:1476); A5 margin price pause > `missing_marks_kill_s` (v1_18 60 s) (:1479) | yes, `keep_risk_reducing=True` (oms.py:1092-1099) |
| `LIQUIDATION` | session.py:2153 | liquidation stop | yes, full cancel-all (oms.py:1102) |
| `BORROW` | session.py:2308 | venue buy-in leaves a leg unhedged | yes, full cancel-all |
| `OWNER_LEASE` | paper_live.py:697 (+paper row `OWNER_LEASE_LOST` :695) | per-account owner lease lost or fenced (only with `--owner-lease`) | yes, `keep_risk_reducing=True` |

### Circuit breaker (session)

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `BREAKER_STATE_TRANSITION` | session.py:1145 | L | breaker state change OK/PAUSED/TRIPPED; trip causes: consecutive/rate hedge failures, failed unwind, net ≠ 0 > 5 s, UNKNOWN order > 2 s, gateway down (circuit_breaker.py:222-330; v1_18 values profile:205-214) | PAUSED or TRIPPED: new risk refused (ems/risk_gate.py:102-104) | PAUSED "resumes by itself" (circuit_breaker.py:301; only with `pause_on_gateway_down_when_flat`, default False :79). TRIPPED latched | `reset_breaker` (session.py:1247). `simulated_operator_reset_s` is "BACKTESTS ONLY" (circuit_breaker.py:81-83) | none (used by A2 parity, O:batch_backtest.py:877) |
| `BREAKER_TRIP` | session.py:1176 | L | first cycle in TRIPPED | escalate chains, CANCEL quotes, FLATTEN the unmanaged net (session.py:1166-1222) | latched: "A manual `reset_breaker` is the only way out" (:1167) | `reset_breaker`; **no runtime caller** (only O:scripts/testnet_amend_drill.py:841 and tests); not persisted, so restart clears it (inferred) | I (`breaker_trip`), A |
| `BREAKER_TRIP_CANCEL` | session.py:1205 (`ledger_event`) | L | trip plan has CANCEL steps | CANCEL non-reducing | per attempt | n/a | none |
| `BREAKER_FLATTEN` | session.py:1218 | L | trip plan FLATTEN step | FLATTEN (shadow flatten plan, :1219) | retried with backoff up to `tripped_unwind_retries` (v1_18 10) | n/a | none |
| `BREAKER_FLATTEN_DUST` | session.py:1244 | L | flatten remainder below venue minimum | LOG; not retried | "the trip stays latched until a manual reset" (:1244) | `reset_breaker` | none |
| `BREAKER_ALARM` | session.py:1225 | L | trip plan ALARM step (e.g. `VENUE_DOWN_CANNOT_FLATTEN`, `NO_AVAILABLE_VENUE_TO_FLATTEN_ON`) | LOG + backoff 1 s → 30 s (:1207-1213) | once per reason until reset (:1221-1222) | `reset_breaker` clears `_breaker_alarmed` (:1255) | none |
| `BREAKER_RESET` | session.py:1252 | L | operator reset | clears breaker, alarms, dust | n/a | is the reset | none |

### Session limits and risk gate

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `LIMIT_STATE` `order_rate:<venue>` | session.py:1345/1348 → :1331 | L | A1 token bucket empty | skip the new quote/amend (never queued) | clears by itself on next token | no | I (`limit_stop`, where `state=ACTIVE`) |
| `LIMIT_STATE` `clock_offset` | session.py:1362 | L | A3 clock gate not ok (chrony/offset/uncertainty) | PAUSE new quotes | clears by itself | no | I |
| `LIMIT_STATE` `loss_stop_mid` | session.py:1435/1440 | L | no valid mid beyond the hold for a held venue | PAUSE new entries; loss evaluation skipped | clears by itself ("valid mid back") | no | I |
| `LIMIT_STATE` `margin_warning` | session.py:1521/1528 | L | A4 real margin WARNING or free margin < 10× | PAUSE new quotes | clears after `resume_hysteresis_s` (v1_18 5 s) | no | I |
| `LIMIT_STATE` `daily_loss_stop` | session.py:1476 → `_limit_trip` :1445 | L | A2 P&L since 00:00 UTC ≤ limit | KILL (`keep_risk_reducing`) | latched; CLEARED is logged with `reason="manual_reset"` when the kill switch is found reset (:1457-1462) | via kill reset; no runtime caller | I, E (via kill) |
| `LIMIT_STATE` `missing_marks` | session.py:1479 → :1445 | L | A5 price pause > 60 s | KILL (`keep_risk_reducing`) | latched, as above | via kill reset | I, E |
| `EXPOSURE_LIMIT_STATE_TRANSITION` | risk.py:1374 | L | exposure control state change | KILL on BREACHED (risk.py:1383-1387) | latched via kill | kill reset (blocked while exposure is not NORMAL, risk.py:491-492) | via kill: I, E |
| `RISK_GATE_WOULD_REFUSE` | session.py:1835 | L | a hedge child that the risk gate would refuse | LOG only: `never_blocked=True` | per child | no | none |
| `SCOPED_RATE_LIMIT_EXCEEDED` | execution.py:1858, 1890 | T | over-limit query/cancel sent (no latency model) | LOG in router trace; counted | per request | no | none |

### Margin

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `MARGIN_PRICE_PAUSE` (/ `MARGIN_PRICE_RESUME`) | session.py:2204 | L | a margin venue's mark price missing beyond `mark_max_age` | PAUSE new risk; "it never trips the kill switch" (:2197); its duration feeds A5 `missing_marks` | clears by itself when a fresh price returns | no | A. Not an incident rule |
| `MARGIN_STATE_TRANSITION` | risk.py:725 | L | venue margin state change | none by itself | follows the state | no | none |
| `MARGIN_BUFFER_ALERT` | risk.py:734 | L | state WARNING or BREACH | LOG. BREACH also → KILL `RMS_MARGIN` (risk.py:742-746) | per transition | kill reset blocked while any BREACH (risk.py:493-494) | via kill on BREACH |

### Feed, book and clock

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `FEED_HEALTH_STATE` | session.py:1616 | L | a stream changes HEALTHY/DEGRADED/UNSAFE | v1_18: CANCEL quotes on a worsening to DEGRADED+ and PAUSE new quotes while DEGRADED (profile:226-227; session.py:1618-1630) | clears by itself with hysteresis | no | I (`feed_unsafe`, only `state=UNSAFE`) |
| `FEED_CONTROL_STATE_TRANSITION` | oms.py:805 | L | live book-integrity gate (called C:paper_live.py:400) | venue RISK_REDUCING_ONLY + CANCEL non-reducing on that venue (`FEED_CONTROL_VENUE_CANCEL` :814) | clears by itself when valid | no | none |
| `TIME_INTEGRITY_BLOCK` | session.py:569 | L | timestamp anomaly on an event | no decision on that event (book still applied) | per event | no | none |
| `CLOCK_CROSS_CHECK_DISAGREE` (/ `_AGREE`) | paper_live.py:658 (661) | L | a venue's server offset differs from chrony beyond its probe uncertainty | LOG: "It does not stop quoting" (:645) | once per episode, clears on agree | no | none |
| `WALL_CLOCK_STEP` | paper_live.py:622 (+paper row :621) | L | wall clock stepped under the monotonic session clock | LOG; the gate's offset carries the gap (:618) | one-shot | no | none |
| `RECONNECT_STORM` | live_feed.py:2007 (+`LOGGER.error` :2006) | S | venue reconnecting repeatedly with no valid book | monitor metric `active_reconnect_storms` CRITICAL (monitoring.py:133-138) | not checked | no | W, live `pipeline_monitoring.json` |
| `RUNTIME_WATCHDOG_FORCED_STOP` | live_feed.py:1838 (+`LOGGER.error` :1846) | S | `max_runtime_seconds` overrun > 5 s | stops the session (`request_stop`, :1850) | terminal | no | W |

### Private stream

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `PRIVATE_STREAM_DOWN` | private_stream.py:321 | L | private stream disconnect | PAUSE new risk on that venue (`blocks_new_risk` :350-351, used session.py:2015-2025) | `PRIVATE_STREAM_UP` (:336) → GAP → `PRIVATE_STREAM_GAP_CLOSED` (:348) once owed queries are answered | no | none |
| `PRIVATE_STREAM_QUERY_OWED` | private_stream.py:272 | L | update not applicable (amend lineage, unmapped status, out-of-range cumulative, reducer refused) | owes an immediate REST query; `alarm=True` only when the plan is CLOSED | per update | no | none |
| `PRIVATE_STREAM_UNKNOWN_ORDER` | private_stream.py:280 | L | stream order id not ours | LOG; deliberately not ingested (:278) | per message | no | none |
| `NEW_RISK_HELD_PRIVATE_STREAM` | session.py:2023 | L | new risk on a venue whose stream is not UP | PAUSE | clears with the stream | no | none |

All `PRIVATE_STREAM_*` rows are capped at `_RECORD_LIMIT` = 200 per kind (private_stream.py:62, :210-213). `NEW_RISK_HELD_PRIVATE_STREAM` is capped at 200 rows (session.py:2022).

### Reconciliation and restart

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `RECONCILIATION_DISAGREEMENT` | oms.py:5711 | L | venue account disagrees with a recovered plan | PAUSE (plan stays in `_restart_unreconciled`, `gate_stays_closed=True`) | until a later reconciliation agrees | not checked | I (`reconciliation_mismatch`) |
| `RESTART_GAP_EXCEEDS_LOOKBACK` | oms.py:5525 | L | restart gap > default lookback | PAUSE (gate stays closed; "an operator reconciles", :5521) | latched for the session | yes in principle; no runtime path found | none |
| `RECOVERY_RISK_RESERVATION_FAILED` | oms.py:522 | L | see `OMS_RECOVERY` | KILL | latched | kill reset | via kill |
| `ORPHAN_ORDER_UPDATE_REJECTED` | oms.py:2931, 2949 | L | see `OMS_ORDER_REDUCER` | KILL + `ValueError` | latched | kill reset | via kill |
| `LATE_REPORT_FOR_CLOSED_PLAN` | oms.py:2251 | L | see `OMS_LATE_REPORT` | KILL when it reveals a fill | latched | kill reset | I (`ghost_hedge`), via kill |

### Other

| Event | Emitted (C:) | Sink | Trigger | Action | Latch / clear | Human reset | Channel |
|---|---|---|---|---|---|---|---|
| `REAL_ORDER_AUDIT_ALARM` | session_audit.py:909 (called paper_live.py:825) | L | end of a real-order session: any must-be-zero count non-zero (two live orders, fill booked twice, lineage overfill) | LOG, post-hoc (also in the printed summary, C:cli.py:270) | one-shot at session end | no | stdout summary only |
| `OWNER_LEASE_LOST` | paper_live.py:695 | paper row file | lease lost/fenced | KILL `OWNER_LEASE` | latched | kill reset | none |

## Gaps

1. **No notification for any alarm.** All 62 names end in local files at most. The only channel towards a person is `paper_watcher`'s stdout and `alerts.jsonl`. While a cycle runs it sees only feed-service stderr. After the cycle it sees the end state (kill switch, residual) through `analyze-session`, never the ledger alarm itself or its time. The owner decision "a delivery channel for alerts" is still open (W1_RESULTS.md:64; R29).
2. **Log-only alarms: 17 of the 49 ledger event names with a row of their own take no action beyond the record and a counter.**
   - The 17: `HEDGE_LOT_RESIDUAL_ALARM` (despite the "blocked" label in the alert context), `HEDGE_DUST_ALARM`, `DUST_AGE_REACHED`, `CLOSE_PAIR_BEYOND_FLAT`, `REJECT_AFTER_FILL_ALARM`, `CANCEL_OWED_UNRESOLVED`, `EXPOSURE_OPEN_NOT_FLATTENED`, `BREAKER_ALARM`, `BREAKER_FLATTEN_DUST`, `CLOCK_CROSS_CHECK_DISAGREE`, `WALL_CLOCK_STEP`, `RISK_GATE_WOULD_REFUSE`, `PRIVATE_STREAM_UNKNOWN_ORDER`, `PRIVATE_STREAM_QUERY_OWED` (alarm form), `MARGIN_STATE_TRANSITION`, `RESIDUAL_LIMIT_BREACH` (the hold and the kill escalation are separate events) and `REAL_ORDER_AUDIT_ALARM` (post-hoc).
   - Not counted: the clear/resume partners, which record a state change rather than raise one. `MARGIN_BUFFER_ALERT` is also left out, because it acts on BREACH through the kill switch.
   - Of the 17, only `HEDGE_LOT_RESIDUAL_ALARM` raises an incident window.
3. **No reset path:**
   - (a) **None at all**: `HEDGE_LOT_RESIDUAL_ALARM` (never set back to None, oms.py:383), and `CLOSE_PAIR_ALARM` / `REJECT_AFTER_FILL_ALARM` (once per plan/order, no reset).
   - (b) **Reset only as an uncalled function**: the kill switch (`recover_kill_switch`), the breaker (`reset_breaker`) and the unwind/hedge holds (`reset_unwind_exhausted_alarm`). No CLI command or paper/live hook calls them. A latched session stops only by ending the process, and in a new process the kill switch and breaker start clear without the reconciliation that `reset_kill_switch` demands (inferred; `restart_reconcile_gate` covers open plans only, oms.py:457-460).
   - (c) **Inconsistent restart survival**: `UNWIND_EXHAUSTED_ALARM` survives a restart. `UNWIND_NO_VENUE_ALARM` and the `HEDGE_ALARM` hold do not: oms.py:478 is the only write into `unwind_exhausted_alarms` on recovery (grep of every use), and `_recover_hedge_state` (oms.py:4159) restores only `CLOSE_PAIR_ALARM` among the alarms.
4. **Duplicates / near-duplicates:**
   - `UNWIND_EXHAUSTED_ALARM`, `UNWIND_NO_VENUE_ALARM` and the `HEDGE_ALARM` hold share one dict and one reset (`unwind_exhausted_alarms`), but differ in persistence (above).
   - Dust: `HEDGE_DUST_ALARM` (ledger) and `DUST_ALARM` (plan store) are one condition under two names. `DUST_AGE_REACHED` and `DUST_BOUND_REACHED` (reasons may include `age` in the non-aggregate rule, oms.py:4938-4939) overlap on age.
   - `CLOSE_PAIR_BEYOND_FLAT` (ledger) and `CLOSE_PAIR_ALARM` (plan store) are one condition under two names.
   - Kill switch: one event type, 14 sources. A margin BREACH writes `MARGIN_STATE_TRANSITION` + `MARGIN_BUFFER_ALERT` + `KILL_SWITCH_STATE_TRANSITION` + `KILL_SWITCH_CANCEL_ALL_COMPLETE` for one cause.
   - The breaker and the kill switch are two independent latches with two reset functions. A failed unwind can raise both (breaker via `on_failed_unwind`; kill only through other paths).
   - The `PipelineMonitor` metrics `open_residual_base` and `total_residual_base` use the same threshold (monitoring.py:185-196).
5. **Stale consumers (outer):**
   - O:session_replay.py:2120 (`size_rung_metrics` `risk_events`) counts `KILL_SWITCH_ACTIVATED`, `RESIDUAL_BREACH`, `HEDGE_UNWIND_SENT`, `UNWIND_SUBMIT` and `PARTICIPATION_LIMIT_BOUND`. Core HEAD never emits any of these as a literal (grep), so these counters are always 0. The real names are `KILL_SWITCH_STATE_TRANSITION`, `RESIDUAL_LIMIT_BREACH` and the `UNWIND_*` family.
   - `UNWIND_NO_VENUE_ALARM` is missing from `INCIDENT_RULES.hedge_unfilled` (C:live_feed.py:935), although the breaker treats it as a failed unwind.
6. **Doc versus code:** the core README.md:124 claims live strategy/kill-switch telemetry in the 1-second envelope; `_write_monitoring` passes none (C:live_feed.py:1861-1915; no `strategy_execution` in live_feed.py). The `POLICY_TABLE` (C:ems/tactics/base.py:67-113) is labelled "OBSERVE-ONLY ... nothing reads it at run time", so it was used here as a cross-check, not as the disposition.

## Not checked

- Whether `logging.basicConfig` in C:cli.py:747/753 sends to stderr at the level the watcher reads (`--log-level WARNING`). The `LOGGER` calls were read, but the handler setup was not.
- Whether `paper_watcher.py` is run anywhere (local or the Tokyo VM), and what `config/paper_watch.json` points at. The watcher always runs `live-paper` as an INTERNAL_PAPER dry run (O:scripts/paper_watcher.py:4-6), so it would not cover a testnet or real-order session.
- Runtime behaviour: nothing was run. "Restart clears the kill switch/breaker" is inferred from the absence of persistence in `plan_store.py`/`resilience.py`, not tested.
- Whether `RMS_EXPOSURE` and `OMS_RECOVERY` kills are followed by a cancel elsewhere in their callers.
- Whether v1_18 `late_fill_after_close: reopen` bypasses the `OMS_LATE_REPORT` kill path.
- Events built with f-strings or variables (the enumeration covers string literals only), the old engine C:advanced_backtest/ and O:backtester.py emission (out of scope), and every `record_type` row written to paper row files other than `WALL_CLOCK_STEP` and `OWNER_LEASE_LOST` (e.g. `CLOCK_SOURCE_UNAVAILABLE`, which invalidates the clock gate, paper_live.py:631-634).
- Pause/trip details inside `circuit_breaker.py` beyond the lines cited (hedge-failure window arithmetic).
