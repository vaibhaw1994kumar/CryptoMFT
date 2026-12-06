# Operator runbooks

Six procedures, one page each: kill, flatten, reconcile, restart, venue outage, key compromise. Each gives the exact command. The design behind each is in the document named at the top of its page.

Written 7 Dec 2026 (build instructions, Step 9b). The commands are the ones the code accepts, and the two new ones are covered by tests. No step here has been exercised against a venue; the venue-site steps are done by hand on the venue's own pages.

## Before you start

- Every command runs from `crypto_MFT_arb_platform/` and starts with `PYTHONPATH=src python3.12 -m crypto_stat_arb.cli`. Below this is written `cli`.
- `RUN` is the session's paper output folder: `<session_dir>/paper`.
- The operator commands act only on a session started from a profile with `operations.operator_control` on. v1_20 (the candidate) has it. v1_21 and v1_22 do not.
- The session reads the request folder at most once a second. A request file `RUN/control/<stamp>_<action>.json` becomes `.done` or `.refused`, with the result and the reason written inside. Read that file before the next step.
- Every operator command needs `--operator <your name>` and `--reason "<why>"`. Both are written to the ledger as `OPERATOR_ACTION`.
- The session's state is in `pipeline_monitoring.json` (block `strategy_execution`: kill switch, breaker, open residual, alarms held), refreshed every second when `operations.monitor_session_state` is on, and in `kill_switch_status.json` at the end of a run.

## 1. Kill

Design: `kill_switches.md`. Use when the session must take no new risk now: an unexplained position, a wrong price, a suspected fault.

1. Latch the kill switch. The session keeps running, monitored and recording.

   ```bash
   cli operator-reset activate_kill_switch RUN --operator <name> --reason "<why>"
   ```

   Effect: new risk is refused, resting orders are cancelled, queued requests are removed before they reach a venue, and open parents are reconciled into hedge, unwind or a terminal state.
2. Read `RUN/control/*_activate_kill_switch.done`. `refused: the kill switch is already active` means it was already latched.
3. Check `strategy_execution.kill_switch` in `pipeline_monitoring.json` says `ACTIVE`, and that the open residual is going to zero.
4. If the session does not answer within a few seconds, stop the process. A session that sends real orders flattens, cancels its quotes and drains for `--flatten-lead-seconds` (20 s by default); a second signal stops at once.

   ```bash
   kill -INT <pid>
   ```

5. If the process is dead, its orders may still rest on the venue. Cancel them on the venue's own page. On Binance, with `oms.cancel_on_disconnect` on, the venue cancels them itself after the window.

To resume: page 3 (reconcile), then

```bash
cli operator-reset reset_kill_switch RUN --operator <name> --reason "<why>"
```

The reset is refused until the reconciliation is approved, no venue is suspended, exposure is normal and no parent is incomplete. A kill switch latched before a restart comes back latched (`operations.persist_stops`).

## 2. Flatten

Design: `legging_controls.md`, `kill_switches.md`. Use to close the open position and stop opening new ones, with the session left running.

1. Ask the session to flatten.

   ```bash
   cli operator-reset flatten RUN --operator <name> --reason "<why>"
   ```

   Effect: entries stop and every strategy is asked once to close its stance. The `.done` file says how many closing orders were sent. Entries stay stopped until the session is restarted.
2. Watch `positions` and the open residual in the monitor until both legs are flat.
3. A remainder below the venue's minimum order cannot be sent. It is recorded once as dust and never retried. Close it by hand on the venue's page if it must go, and record that in the reason of the next reset.
4. If the circuit breaker tripped, it has already cancelled the resting quotes and sent its own flatten of the net position. Do not send a second one; go to step 2.

After a breaker trip, and only when the net position is zero and no order is unknown:

```bash
cli operator-reset reset_breaker RUN --operator <name> --reason "<why>"
```

It is refused with `net position ... still open: flatten first` or `order(s) still UNKNOWN` otherwise.

## 3. Reconcile

Design: `rms_reconciliation.md`, `economic_ledger.md`. Use after any kill, restart, outage or unexplained difference. The rule: what the venue says wins, and nothing resumes on a guess.

1. Compare the session's position per venue (`positions` in the monitor, or `session_manifest.json` after a run) with the position shown on each venue's page. They must agree to the lot.
2. Compare open orders the same way. An order the venue shows and the session does not know is foreign: cancel it on the venue's page.
3. Run the economics gate on the finished run. It checks that positions equal the start plus every execution, fee and funding.

   ```bash
   cli economics-gate --run-dir <run folder>
   ```

   It exits 1 on a failure and names what does not reconcile.
4. A testnet session reconciles by itself at start: it reads each venue's open orders and positions and holds all new risk until that is done. The result is `restart_reconciliation` in the session summary. Orders from a drill that the operator accepts are named in a file `{"reference": "<who and why>", "orders": [{"venue": "...", "order_id": "..."}]}` passed with `--restart-ack <file>`.
5. An unwind that ran out of attempts holds an alarm on its parent. When that parent's residual is closed:

   ```bash
   cli operator-reset reset_unwind_exhausted_alarm RUN --operator <name> --reason "<why>" --parent-id <parent>
   ```

6. A liquidation reported by the private stream blocks new risk on every venue. When the position is flat:

   ```bash
   cli operator-reset clear_liquidation_alarm RUN --operator <name> --reason "<why>"
   ```

Each reset is refused while its cause still holds, and says why.

## 4. Restart

Design: `restart_resilience.md`. Use after a crash, a host reboot or a planned stop.

1. Make sure the old process is gone: `ps -p <pid>`. Two owners of one account is the fault this procedure exists to prevent. With `--owner-lease`, a second process refuses to start while the first still holds the lease.
2. Start the session with the same `--output-dir`, so it finds the same plan store (`<output-dir>/plan_store.sqlite` unless `--plan-store` says otherwise), and a new `--session-id`. Use the command line the session was started with. Its shape:

   ```bash
   cli live-paper --config <config> --output-dir <dir> --session-id <new id> --strategy-setup new_backtest.session_replay:live_paper_setup --strategy-profile perp_perp_maker_taker_v1_20 --max-runtime-seconds <seconds> [the same remaining arguments]
   ```

3. A session that sends orders takes no new risk until its restart reconciliation is done (page 3, step 4). Read `restart_reconciliation` before leaving it alone.
4. Stops come back as they were: a latched kill switch, a tripped breaker and a held alarm are restored (`operations.persist_stops`). Only the named resets of pages 1 to 3 clear them.
5. Confirm in the monitor: books valid on every venue, kill switch as expected, no unknown order.

Not restored by a restart: the strategy's entry stop after a flatten (a restart quotes again), and anything a venue did while the session was down. Step 3 finds the second.

## 5. Venue outage

Design: `stale_invalid_feed_control.md`, `live_orderbook.md`. Use when a venue's feed, order entry or private stream is down or wrong.

What the session does by itself:

- A stale or invalid book withdraws the quotes that depend on it and refuses new quotes until a clean snapshot.
- A private order stream that is down blocks new risk.
- With `oms.cancel_on_disconnect` (Binance), no re-arm inside the window latches the kill switch, because the venue has cancelled our orders.
- A hedge that cannot be sent is retried, then unwound on the maker venue (`oms.unwind_maker_venue_first`). With no venue left it raises `UNWIND_NO_VENUE_ALARM` and holds.
- Three hedge failures in a row trip the breaker, which cancels the quotes and flattens the net.

What the operator does:

1. Read the venue's status page and the monitor. If only market data is affected and the position is flat, wait: the session resumes after a clean snapshot.
2. If a position is open on one leg only and its hedge venue is down, do not wait for the hedge. Flatten (page 2). If the session cannot reach the venue either, close the open leg on the reachable venue's page and record it.
3. If the outage is long, or order state is unknown, kill (page 1).
4. When the venue is back: reconcile (page 3), then clear what is held, in this order: `reset_unwind_exhausted_alarm`, `reset_breaker`, `reset_kill_switch`.
5. Keep the evidence. Cut the window around the event from the recording:

   ```bash
   cli incident-cut --session-dir <session_dir> --output-dir <incident_dir> --trigger-ns <receive time in ns> --rule manual --detail "<what happened>"
   ```

## 6. Key compromise

Design: `credential_security.md`. Use when an API key may have been seen by anyone else: a key in a log, a host you do not trust, an order you did not send.

1. Kill (page 1, step 1), then stop the process (`kill -INT <pid>`). Do not restart until step 6.
2. On the venue's own page, delete the API key. This is the step that removes the attacker's access; nothing in this platform can do it.
3. On the same page, check open orders, positions, the trade history since the key could have leaked, and the withdrawal whitelist. The platform's keys are created without withdrawal permission and the credential broker refuses that scope, so a withdrawal means the account itself is affected, not only the key: contact the venue.
4. Remove the old key from the host: the environment of the service that starts the session, and any credential store beside it. Keys are read from environment variables only and are never written to a config file, a log or a report.
5. Create a new key on the venue's page: trade and cancel only, no withdrawal, restricted to the host's address. Put it in the host's environment.
6. Reconcile by hand (page 3, steps 1 and 2), then restart (page 4). The session's own reconciliation runs at start.
7. Record what happened: who found it, when the key was deleted, what the venue's history showed. Cut the recording window (page 5, step 5) if the session was running.

The credential broker's audit file (`<output-dir>/testnet_credentials`) lists every access by credential id, time and scope, without any secret. Read it to see when the key was last used by this platform.
