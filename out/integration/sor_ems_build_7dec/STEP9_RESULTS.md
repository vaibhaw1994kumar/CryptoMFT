# Step 9. Operations workstreams

Core commit and outer commit: given per item below (9c, 9d, 9e: core f5c69f7; outer: the commit that adds the 9c-9e sections of this file). Profile: none edited. Switches on: none added to any profile. Data window: none. Host: Mac.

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

## 9c and 9d. Replay hashes and the three accounting views

### Reuse note (written before any code)

**EXISTS** (searched `economics.py`, `economics_gate.py`, `metrics.py`, `ledger.py`, `new_backtest/session_replay.py` for `sha256`, `replay`, `reconcil`, `balances`, `by_venue`, `pair_ledger`, `compare_sessions`, `write_run_record`):

| Job | Where |
|---|---|
| Same inputs, same decisions, file by file | `session_replay.compare_sessions` (two run folders) |
| Input and output hashes of one run | `session_replay.write_run_record` (`session_run_record.json`: a sha256 per output file and one over all). The record is outside every identity comparison |
| One hash for the decisions of a run, one for its accounting | nothing. The VM rule ("each replay twice with equal decision hashes") is met today by hashing files by hand |
| Every economic event of a run, in booking order | `economic_events.jsonl` (`EconomicLedger.write_jsonl`) |
| Reading an event back and booking it | `economics.event_from_dict`, `EconomicLedger.apply`, `EconomicLedger.summary` (written for journal replay after a restart) |
| The accounting view by venue | `economics.reconcile` (`economic_reconciliation.json`: an exact identity per venue, cross-checks against the trade ledger) |
| The accounting view by pair | `metrics.pair_ledger` (manifest block `pair_ledger`): pairs plus named lines, reconciled to the equity bridge |
| The accounting view by order | nothing sums the events by order |
| A read-only check over a finished run folder, used by replay and paper alike | `economics_gate.economics_gate(run_dir)` |

**CHANGE**

| Where | What |
|---|---|
| `economics_gate.economics_gate` | optional argument `replay` (default False: the answer is exactly as before, so `economics_gate.json` and every identity are unchanged). With it the answer gains two blocks. `accounting_replay`: `economic_events.jsonl` is booked again from an empty `EconomicLedger`, event by event, and the balances are compared with the recorded ones (start plus every execution, fee, funding and transfer); `accounting_sha256` is the hash of the replayed balances and the event count. `accounting_views`: the events summed by venue, by order (events with no order are named rows, by event type) and the pair ledger's total; the differences between views, each zero or a named row. A balance that does not replay, or an order view that does not equal the venue view, is a failure of the gate |
| `session_replay.write_run_record` | the record gains `replay_hashes` (`decision_sha256` over the decision files of the run, the list of those files, `accounting_sha256`) and the two blocks above. No switch: the run record is outside every identity comparison and nothing reads it to decide (the same reasoning as the RPI switch row of 20 Nov in that record) |

**NEW**: no function, class or file. Constant `session_replay.DECISION_FILES` (which output files are decisions).

**Not built here:** paper sessions do not write a run record, so their folder gets the two blocks only when `economics_gate(run_dir, replay=True)` is called on it by hand.

## 9e. Venue conformance table and the OKX post-only amend rule

### Reuse note (written before any code)

**EXISTS** (searched `simulation/queue_adapter.py`, `simulation/fill_engine.py`, `simulation/postonly.py` for `amend`, `postonly_amend_cross`; `out/integration/` for the conformance table):

| Job | Where |
|---|---|
| The conformance table per venue and product (post-only reject, amend, reduce-only, partial fill, self-trade prevention, error codes), from the testnet and demo drills | `out/integration/code_gaps_7dec/RESULTS.md` (written 7 Dec by the code-gaps session; every cell marked testnet T or demo D). Not written a second time here |
| What the simulated venue does with a post-only amend to a crossing price | `QueueAwareVenueAdapter._replace_own`, read from `MakerConfig.postonly_amend_cross`: `reject_keep` (amend rejected, order rests unchanged) or `cancel_order` (amend rejected and the order ends: Bybit and Binance testnets, 17 Nov). One rule for every venue |
| A rule per venue | nothing |

**CHANGE**

| Where | What |
|---|---|
| `MakerConfig` | field `postonly_amend_cross_by_venue` (a mapping venue → one of the two existing rules; absent in every profile). Left out of the settings hash when absent, like the other late switches |
| `QueueAwareVenueAdapter._replace_own` | reads the venue's own rule when the mapping names this venue, else the general rule as before |
| `new_backtest/profiles.py` | one `Switch` row |

**What this does and does not model.** The 7 Dec finding: on the OKX demo a post-only amend to a crossing price was ACCEPTED and the order stayed live; Bybit and Binance end the order. With `{OKX: reject_keep}` the simulated OKX order stays live after such an amend, which is the demo's end state. It stays at its OLD price. "Accepted and resting at the crossing price" is NOT built, for two reasons: the demo did not show that the price crossed at that instant, and a post-only order resting through the book would collect maker fills a real venue would not give. One more demo amend is needed before that is modelled (OWNER: demo keys).

**NEW**: no function, class or file.

## 9c, 9d, 9e. Results (7 Dec 2026)

**Gates** (tree: outer 406fc0c plus Step 7, Step 12.1 and these files; `gates/9cde/`):

- Tests (`gates/test_files.txt`, 99 files, `-n 4`, run while a 3-hour replay of the Step 7 pair was still running): 1 failed, 3062 passed, 4 skipped, 13 xfailed, 46 warnings, 159 subtests passed in 78.53s (0:01:18). Failed: `tests/test_live_feed_a9.py::RecorderCloseWorker::test_a_rotation_no_longer_blocks_the_feed_path_with_full_windows` (a recorder timing test). The recorder timing file alone, afterwards: 33 passed in 47.25s.
- v1_18 3-hour identity against `identity_baselines_3dec/v118_off_3h`: `v118_off_3h True 26 []` (26 files equal).
- G0: `SUMMARY pass=31 fail=0 not_checked=101 info=5 | goldens 0/101 checked | G0 PASS`.
- G1 and G3: NOT RUN.

**9c on a real replay** (v1_22 TEST profile, TWAP parent of USD 500k, 29 Oct first 180 minutes, run twice on one frozen tree; EXPLORATORY, mechanics only):

| | Run 1 | Run 2 | Equal |
|---|---|---|---|
| Decision hash | `595f80ea5ee52e89…` | `595f80ea5ee52e89…` | True |
| Accounting hash | `f80523cfb9d63650…` | `f80523cfb9d63650…` | True |
| Events booked again | 1110 | 1110 | |
| Balances follow from the events | True | True | |

- File-by-file compare of the two runs: `run_1 vs run_2 True 29 []`.
- Decision files hashed: 7 (`session_decision_events.jsonl`, `session_fills.jsonl`, `session_intent_journal.jsonl`, `session_orders.jsonl`, `session_route_decisions.jsonl`, `session_safety_events.jsonl`, `session_signals.jsonl`).
- `economics_gate.json` carries no new key in either run ([True, True]): the new blocks are in the run record only.

**9d on the same replay:** status RECONCILED in both runs.

| View | What it holds | Figure |
|---|---|---|
| By venue | change of each balance since the opening; equity P&L -210.4632 USDT | 4 balances |
| By order | the same events summed by order | 286 orders; rows without an order: none (no funding settled in this window) |
| By pair | the pair ledger: 273 pairs plus its named lines | total -210.4632 USDT |

| Difference | Value |
|---|---|
| Order view plus named rows, less venue view (exact, per venue and asset) | zero on every balance |
| Pair total less venue equity P&L | -1.663e-11 USDT (tolerance 1e-6: float arithmetic of the pair ledger) |

Named lines of the pair view (USDT): carried_dust 1.1818; not_in_a_pair -7.6387; positions_not_in_pairs_at_end_mid -1.0213; funding_and_other_cash_not_listed -0.0000.

**9e:** unit tests and one profile-loader smoke only. With the map absent the settings hash of every profile is unchanged (pinned by the existing hash test); the v1_18 identity above confirms it on a replay.


### What was run and what was only read

- Run: the 6 new tests; the related test files; `economics_gate(run_dir, replay=True)` on three existing run folders; the gate suite, the v1_18 3-hour identity, G0 and the recorder timing file on the gate tree; the same replay twice for the two hashes; one profile-loader smoke for the 9e key (set, default, bad value).
- Only read: the conformance table in `out/integration/code_gaps_7dec/RESULTS.md`.
- Order of work: the tests were written before the code in all three items.
- NOT RUN: G1, G3; any replay with `maker.postonly_amend_cross_by_venue` set (unit tests only); a paper session.

### Limits

- The by-order view and the by-venue view come from the same event file, so they can only disagree when the recorded balances do not follow from the events. The by-pair view is the independent one (it is built from fills and links).
- The pair ledger is float arithmetic. Its difference to the venue view is reported as a number with a tolerance of 1e-6 USDT, not as exact zero.
- The accounting replay starts from the opening balances the run configured. It proves the books follow from the events. It does not prove the events are what a venue would report: there is no venue statement in a replay.
- 9e keeps the order at its OLD price. The OKX demo's "amend accepted" at a crossing price is not modelled (reasons in the reuse note).
- Paper sessions write no run record, so they get the two blocks only when the gate is called on their folder by hand.

### Added in this order (9c, 9d, 9e)

- New files: none (results and one gate wrapper in `out/` only: `gates/pair_9cde.sh`).
- New classes: none.
- New functions: none.
- New argument: `economics_gate(replay=)`: the accounting replay and the three views live in the gate that already reads a run folder.
- New constant: `session_replay.DECISION_FILES`: which output files are decisions.
- New `MakerConfig` field: `postonly_amend_cross_by_venue`: a venue's own amend rule.
- New run-record keys: `replay_hashes`, `accounting_replay`, `accounting_views`.
- New `Switch` row: `maker.postonly_amend_cross_by_venue`.
- New tests: 6 (`Step9AccountingReplayAndViews` 4, `test_the_run_record_carries_one_decision_hash_and_one_accounting_hash`, `test_a_venue_named_in_the_per_venue_map_follows_its_own_rule`).

## 9f. CI: built 7 Dec 2026 (my recommendation, under the owner's "go with your recommendation for any question, without asking me")

The earlier status here was "BLOCKED, owner". It was overtaken by that instruction.

**EXISTS** (read `.github/workflows/wheels.yml` and `image.yml` at the repository root, and the copies under `crypto_MFT_arb_platform/.github/`):
- two workflows that run on pushes to `main`, on tags and on pull requests;
- `wheels.yml` runs `pytest` at the repository root, which is the older tree, not the working copy;
- nothing runs on `integration-2026-11-01` or `consolidate-new-backtest`.

**CHANGE / NEW:** one new workflow file, `.github/workflows/sor_gates.yml`. It is a configuration file, not a source file.
- Why not a job inside `wheels.yml`: adding the integration branch to that file's triggers would also start its release jobs (wheels on four platforms, sdist, acceptance) on every push. A separate file leaves the release pipeline unchanged.
- On a push to `integration-2026-11-01` (or by hand), it:
  1. checks out this branch (outer), and the core branch `consolidate-new-backtest` into `crypto_MFT_arb_platform/src/crypto_stat_arb`;
  2. installs the lock file (`uv export --frozen`, extra `backtest`, group `dev`, plus `pytest-xdist` and the two test pins, because the lock has no `test` extra yet);
  3. runs the 99 gate test files (`gates/test_files.txt`, `-n 4`);
  4. runs G0.
- The v1_18 3-hour identity replays a recording, which is not in the repository and is not uploaded. It stays a local gate (`gates/run_gates.sh`).

**Measured before pushing** (Mac, a tree with only the committed files of both repos, no data and no recordings, the 99 files with `-n 4`):
- 2,904 passed, 190 skipped (the tests that need recordings skip themselves), 1 failed.
- The one failure (`test_data_checks.py::ManifestOverrideIsSeparate::test_v1_2_runners_refuse_the_old_flag`) reads `out/queue_v2/qv2_march_run.py`. That file is in git; only the test tree lacked it. A full checkout has it.

**First runs on GitHub** (7 Dec, runs 47889101407, 47890937265, 47891849993, each about 1.5 minutes):
- The dependency install works.
- The gate tests: **2,906 passed, 189 skipped, 0 failed**.
- The job failed at G0: `pass=25 fail=7`. All seven are `inputs` pinned in `GATES.md` that live only on the build Mac (`out/queue_v2` fits and manifests, never committed), so on GitHub they are "pinned file is missing".
- This was reproduced on the Mac, on a tree holding exactly the tracked files: the same seven, `pass=25`.

**Fix:** the CI G0 step now fails on any FAIL line other than those seven named, missing, local-only inputs. A profile, freeze or pin drift still fails it. On the Mac, G0 stays the full check (`run_gates.sh`).

**Added in this order (9f):**
- New file: `.github/workflows/sor_gates.yml`, a CI configuration, not source. The reason: nothing ran on the working branches, and a job inside `wheels.yml` would also start the release jobs.
- New classes: none.
- New functions: none.

## The other Step 9 items

| Item | Status | Reason |
|---|---|---|
| 9a. Alerts delivered to a person | BLOCKED, owner | needs the destination (who, which channel) and the owner's yes. Until then alerts are written to files and never delivered |
| 9c. Decision and accounting replay hashes | DELIVERED | section above |
| 9d. Three accounting views | DELIVERED | section above |
| 9e. Venue conformance table; the OKX post-only amend rule behind a switch | DELIVERED IN PART | the table is the 7 Dec one in `out/integration/code_gaps_7dec/RESULTS.md`; the switch is built with the two existing rules; an amend accepted at the crossing price is not modelled |
| 9f. CI | DELIVERED (7 Dec), identity stays local | `.github/workflows/sor_gates.yml`: gate tests and G0 on every push of the integration branch, both repositories checked out; the 3-hour identity needs a recording and stays a local gate |
