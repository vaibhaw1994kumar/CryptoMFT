# Step 9. Operations workstreams

Core commit and outer commit: given per item below. Profile: none edited. Switches on: none added to any profile. Data window: none. Host: Mac.

Each item is delivered, or listed as blocked with the reason.

## 9b. Runbooks: kill, flatten, reconcile, restart, venue outage, key compromise

### Reuse note (written before any code)

**EXISTS** (searched `docs/` for runbook, kill, restart, reconcil, credential; `cli.py` for `add_parser`; `session.py` and `paper_live.py` for `OPERATOR_ACTIONS`, `enter_flatten`, `activate_kill_switch`, `request_stop`):

| Job | Where |
|---|---|
| What the kill switch is, how it is recovered | `docs/kill_switches.md` |
| Restart: lease, fencing token, reconcile before resume | `docs/restart_resilience.md` |
| Reconciliation rules | `docs/rms_reconciliation.md` |
| Credential storage, rotation, revocation | `docs/credential_security.md` |
| Who owns each alert | `docs/alert_ownership.md` |
| Installing and running locally | `docs/LOCAL_RUNBOOK.md` |
| The operator's command to a running session | `cli.py operator-reset <action> <run_dir> --operator --reason`, applied by `TradingSession.operator_action` (four actions, all of them RESETS) |
| Latching the kill switch | `OMS.activate_kill_switch`: called by the session's own stops only (loss stop, lease lost, cancel-on-disconnect). No operator command reaches it |
| Flattening | `TradingSession.enter_flatten`: called by the run-length bound and by SIGINT / SIGTERM only. No operator command reaches it |
| A one-page operator procedure with the exact command, per event | nothing: the documents above describe the design, not what the operator types |

**CHANGE**

| Where | What |
|---|---|
| `TradingSession.OPERATOR_ACTIONS`, `operator_action` | two more actions, `activate_kill_switch` and `flatten`, each recorded as `OPERATOR_ACTION` with who, when and why like the four resets. `activate_kill_switch` is refused when the switch is already active; `flatten` when the session is already flattening. They call the existing `OMS.activate_kill_switch` (source `OPERATOR`) and `enter_flatten` |
| `cli.py operator-reset` | the two names added to its choices (the command keeps its name) |

Why: a kill runbook and a flatten runbook need a command, and today the only way to do either from outside is to signal the process, which also stops it. With these two the operator can latch the kill switch, or flatten, and keep the session running, monitored and recording.

No switch of their own: like the four resets they act only in a session started with `operations.operator_control` (the existing switch) and only when an operator writes a request. A replay never reads the control folder.

**NEW**: one document, `docs/operator_runbooks.md`, six sections of one page each. It is a document, not a source file; the six existing documents stay as the design references and each section links to its own. No new function, class or source file.

Not claimed: no runbook step was exercised against a venue in this step. The commands are the ones the code accepts (tests below); the venue-side steps of the key-compromise page are done on the venue's own site and are named, not automated.

### Results (7 Dec 2026)

Core commit before: the Step 5 commit. Outer commit before: the Step 5 commit. Profile: none. Switches on: none. Data window: none. Host: Mac.

Run: the test suite, the v1_18 3-hour identity, G0, the recorder test file alone, on a frozen tree (the committed heads plus Steps 1, 3, 5 and 9b). No replay pair: a replay never reads the control folder. Not run: G1, G3, and any step against a venue.

| Tests | v1_18 3-hour identity | G0 | Recorder file alone |
|---|---|---|---|
| 3,035 passed, 3 failed | 26/26 | PASS 31/0 | 32 passed, 1 failed |

The failures are recorder timing tests in `tests/test_live_feed_a9.py` under machine load: `ArrivalStamp::test_a_processor_that_keeps_up_changes_nothing`, `RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows`, `RecorderIoThread::test_d_a_close_worker_failure_under_the_thread_is_loud`.

Two tests were added (`tests/test_session_breaker.py`): a named operator latches the kill switch and flattens a running session; the command writes the request and the session applies it. The tests and the code were written in one step.

### Added in this order (9b)

| Kind | Added | Reason |
|---|---|---|
| New source files, classes, functions | none | |
| New operator actions | `activate_kill_switch`, `flatten` | the kill and flatten runbooks need a command that leaves the session running |
| New document | `docs/operator_runbooks.md` | six one-page procedures with the exact commands |

## The other Step 9 items

| Item | Status | Reason |
|---|---|---|
| 9a. Alerts delivered to a person | BLOCKED, owner | needs the destination (who, which channel) and the owner's yes. Until then alerts are written to files and never delivered |
| 9c. Decision and accounting replay hashes | NOT STARTED | |
| 9d. Three accounting views | NOT STARTED | `metrics.py` is free now (the other session committed) |
| 9e. Venue conformance table; the OKX post-only amend rule behind a switch | NOT STARTED | the table of 7 Dec exists (`out/integration/code_gaps_7dec/`); the switch is not built |
| 9f. CI | NOT STARTED | |
