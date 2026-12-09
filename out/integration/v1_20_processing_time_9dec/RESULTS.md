# v1_20: measured processing time in the replay (9 Dec 2026)

Owner, 9 Dec: **"yes put measured processing time in v1_20"**. An approved exception to the 7 Dec pin (GATES.md section 6 step 3). It also supersedes the owner's 8 Nov note in the latency report ("ASSUMED_ZERO ... realistic values come later as a new profile version, once measured"): the values are now measured, and the owner chose v1_20 itself.

Label: EXPLORATORY. Profile v1_20 (CANDIDATE, PINNED). Replay only.

## Reuse note (written before any code)

How I searched: `grep -rn "processing_ns\|processing_ms"` over `src/crypto_stat_arb` and `src/new_backtest`, plus the latency report of the S3 30 Oct w2 twap run (`latency_report.json`, `model.zero_stages`).

- EXISTS:
  - `crypto_stat_arb/simulation/timing.py`: `TimingConfig.processing_ms` (owner 12 Nov; keys `strategy` and `risk`, constant ms, default empty = 0) and `TimelinesLatencyModel.processing_ns()`. These are the replay's latency model, and the only processing-time setting.
  - `crypto_stat_arb/execution.py` `ExecutionRouter._send_in_flight`: adds `processing_ns()` to the entry or cancel delay of EVERY order the router sends (quote, cancel, hedge).
  - `new_backtest/profiles.py` timing loader: passes the profile's `timing:` keys to `TimingConfig`, so `timing.processing_ms` can already be set in a profile.
  - `new_backtest/batch_backtest.py` `--processing-strategy-ms` / `--processing-risk-ms`: replace the setting for a labelled run.
  - `new_backtest/session_replay.py` `live_paper_setup`: the list of replay-only settings a paper session accepts and does not apply (`replay_only_settings_not_applied_in_paper`).
  - The measurement: `out/integration/sor_ems_build_7dec/step13c/STEP13C_RESULTS.md`, the stage timer on the Tokyo host, base arm (v1_22 TWAP parent, record switches off): `hedge_fill_to_submit` 5.12 ms p50 (84 hedges, largest 13.3); `feed_to_strategy` 0.19 ms p50 and `strategy_eval` 0.71 ms p50 (162,046 evaluations).
  - Older per-stage model `crypto_stat_arb/latency.py` (strategy 0.2 ms, risk 0.1 ms): used by `maker_sim.py` only, not by the session replay. Not touched.
- CHANGE:
  1. `TimingConfig.processing_ms` also takes `ioc`: the processing time of a taker order (SUBMIT, IOC, not PostOnly: the hedge, the unwind, the flatten, a desk child). Such an order gets `ioc` IN PLACE OF strategy + risk; every other order (quote submit, cancel, replace) keeps strategy + risk. Without `ioc` nothing changes. Reason: one constant on every order would put the 5.1 ms hedge path on every quote and cancel too, and make the maker side look slower than it is.
  2. `TimingConfig` gets a `processing_source` text (default empty): the label the latency report prints. Empty keeps today's label ("ASSUMED sensitivity value").
  3. `TimelinesLatencyModel.processing_ns(request=None)`: picks the value by the rule above and counts draws per kind (`ioc`, `strategy+risk`). `_send_in_flight` passes the request.
  4. `live_paper_setup`: a paper session runs on the wall clock, so its own processing time is already real; adding the constant would count it twice. It strips `timing.processing_ms` and lists it as replay-only, not applied (as `session_monotonic_clock`).
  5. `batch_backtest`: new flag `--processing-ioc-ms`. Any of the three flags REPLACES the whole setting (as today), so a sensitivity run says every value it uses.
  6. `profiles.py`: a Switch note for `timing.processing_ms`.
  7. v1_20 (pinned): `timing.processing_ms` and `timing.processing_source`, values after the hedge-path profile says how much of the 5.12 ms is replay-only work.
- NEW: no new file, class or function. One new dataclass field (`processing_source`), one new key value (`ioc`), one new CLI flag.


## Code, gates and commits (10 Dec)

Items 1 to 6 of CHANGE are built. Item 7 (the v1_20 values) waits on the evidence on/off timing (`~/cmft_mac_runs_20261208/evidence_ab/`). No profile sets `timing.processing_ms` yet, so every profile runs exactly as before.
- Gates (`out/integration/sor_ems_build_7dec/gates/proc/`):
  - Tests: 3157 passed, 4 skipped, 13 xfailed.
  - Two recorder timing tests in `test_live_feed_a9.py` fail, both when run alone (593 ms against a 200 ms bound; 9.1 ms against 5 ms). The same two tests fail the same way on the committed heads without this change, under the same host load (load average 9 to 10, with the other session's replays running). So the cause is the busy host, not this change. `live_feed` does not import the changed modules.
  - v1_18 3-hour identity: 26/26 equal.
  - G0: PASS.
- New tests: `tests/test_session_replay.py` class `ProcessingTimeIocValue` (4 tests).
- Commits: core a4ec48c; outer this commit.

## Added in this order
- New files: none (this results file and `run.sh` are results and a run wrapper under out/).
- New classes: none.
- New functions: none. Added instead: one dataclass field (`TimingConfig.processing_source`), one key value (`processing_ms.ioc`), one CLI flag (`--processing-ioc-ms`), and a `request` argument on `processing_ns`.

## v1_20 values and re-pin (10 Dec, CHANGE item 7)

The evidence on/off timing (`~/cmft_mac_runs_20261208/evidence_ab/{ev,noev}/stage_timing.json`) ran v1_20 on the full 29 Oct day, Mac, both arms at once. Busy host: the ratio is the measure, not the absolute times.

| stage, p50 | evidence on | evidence off |
|---|---|---|
| hedge_fill_to_submit (84 hedges) | 3.188 ms | 1.273 ms |
| strategy_eval (162,046) | 0.575 ms | 0.578 ms |
| feed_to_strategy | 0.182 ms | 0.183 ms |

- The live share of the hedge path is 1.273 / 3.188 = 0.399. The cProfile estimate was about 0.24, so the replay-only routing evidence is about 60% of the hedge path, not 76%.
- The evidence does not inflate the quote path: strategy_eval is unchanged.
- v1_20 `timing.processing_ms`:
  - strategy = 0.19 + 0.71 = 0.90 ms (Tokyo 13c, feed_to_strategy + strategy_eval, p50);
  - ioc = 5.12 x 0.399 = 2.04 ms (Tokyo 13c hedge_fill_to_submit p50, net of the replay-only evidence).
- `timing.processing_source` says this.
- Medians, a constant per order: the tail (13c largest 13.3 ms) is not modelled.
- v1_20 sha256 53d9761c -> bcf3e970 (GATES.md pin block and v1_20 row; CLAUDE.md candidate text).
- Tests updated: `test_feed_health` (v1_21 differs from v1_20 by the three timing keys too) and `test_single_candidate` (paper lists `timing.processing_ms` as replay only, not applied).
- Gates (`gates/v120pt/`):
  - Tests: 3157 passed, plus the same 2 host-load timing failures in test_live_feed_a9.
  - v1_18 3-hour identity: 26/26.
  - G0: FAIL only on the uncommitted v1_20 (disk matches the new pin, HEAD the old). Rerun after this commit.
- Re-measure: `run.sh` on a tree of this commit (29 Oct and 30 Oct, before = the closable/dedupe after-arm). EXPLORATORY.

## Full-day re-measure: STOPPED (owner 10 Dec: "cut short the v1_20 re-measure too")
- `run.sh`: full-day replays of v1_20 with the processing time on, 30 Oct then 29 Oct. Stopped about 2 h into the 30 Oct day; the replay writes only at the end, so no output exists. NOT RUN. The earlier results above stand.

## Full-day re-measure on the Tokyo VM: RUNNING (owner 10 Dec: "rerun the v1_20 re-measure on the Tokyo VM")
- Wrapper `run_tokyo.sh`, VM folder `~/cmft_v120pt_20261209T233342` (frozen copy of the VM tree synced from pushed tags b89a286 / 7327a6e), started 23:33 UTC 9 Dec: four full-day arms at once, nice 10.
- Arms: 29 and 30 Oct, each `after` (v1_20 as pinned) and `before` (the same code with `timing.processing_ms` emptied). Both sides run on one host, from one code tree.
- Why both sides again: the Mac `before` for 30 Oct (`v1_20_closable_dedupe_9dec/d30_after`) was STOPPED by the memory guard, so there was no 30 Oct baseline.
- Funding files: the same sha256 as the Mac's.
