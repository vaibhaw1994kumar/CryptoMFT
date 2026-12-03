# Parity diagnosis: stage E paper run vs its own replay (4 Dec 2026)

Read-only on the paper run. Code: frozen outer 41f2783 / core dd2c6b3. Evidence files are in this folder; the VM copies are in `~/client_proof/parity_diag/`.

| Step | Finding | Evidence |
|---|---|---|
| 1. Settings | **The hashes are equal** (9a66d575… in both), and so are the latency models.<br>**One real difference:** the replay applied the `mar2024` dataset entry (`evidence_window_ms` 50, `dedupe_window_s` 0.15). Paper's `live_paper_setup` applies no dataset, so paper used v1_19's own 20 ms evidence window and the fill engine's default dedupe.<br>**Not the cause:** a replay with `--dataset none` gives identical signals, orders, fills and evaluations; only the fill-settings hash differs.<br>**Fix candidate:** `PARITY_DATASET` in my 9bd591d should be `none` for the replay. | `parity_report_dataset_none.json`, `compare_replay_mar2024_vs_none.json` |
| 2. Signal lifetime | 19 paper-only signals: median 37 ms, all within 153 ms, edge 1.35 bps.<br>22 matched signals: median 63 ms, max 8 s, edge 1.57 bps.<br>So the paper-only signals are shorter, but 15 of the 22 matched also last under 100 ms. This points to transient book states without proving it. | `step2_signal_lifetime.json` |
| 3. Evaluations | **Same input:** both runs got the same 194,912 book events.<br>**Paper:** 183,824 calls to the strategy wrapper, all eligible, and 183,783 core evaluations. Its non-evaluated events: about 5,243 at the live service's gate or time integrity, 5,843 feed health, 2 limits.<br>**Replay:** 185,737 wrapper calls, but only 178,543 core evaluations. About 7,150 were returned early by the cross-venue eligibility policy. Its own gate refused 996 and feed health 8,009.<br>**Located:** the replay's session gate (any message keeps a book fresh) lets through events whose book is too old, and the eligibility policy (age from the last book update) then rejects them. In paper the live service's gate suspends those moments first. Reasons per event: a run with the policy's reasons recorded is RUNNING (`step3b_*`). | `step3_replay_gate_counts.json` |
| 4. First divergence (0 s) | Paper signalled buy Bybit 67.98 / sell Binance 68.02, net edge 1.36 bps.<br>The replay held the same books from −26 ms. At that event the wrapper returned early (no evaluation, no reject), then "no_edge" from −5 ms. The eligibility reason for the −26 ms event comes from `step3b`. | `step4_replay_trace_paper_only_windows.json.gz` |
| Clock (owner's question) | **sim_clock.py is not on either path.** Its only user is the older `maker_sim.py`; its 3 tests pass.<br>**Paper's clock:** the host's wall clock (`MonotonicSessionClock`), lagging the events it acted on by a median of 26.5 ms at paper-only signals and 6.7 ms at matched ones (max 94 ms).<br>**Replay's clock:** the receive time.<br>**Event order:** identical in both runs (194,912 of 194,912 positions), so ordering is ruled out. | `clock_lag_at_paper_signals.json`, `delivery_order_vs_receive_order.json` |
| 5–8 | Not run. The order stops at the first step that names the cause, and step 3b named it. | |
| 9a. Rerun of the same recording | **Setup:** frozen outer c68e4c3 / core b3f40df on Tokyo, sha256 checked. Two replays of the stage E recording ran with paper's settings: dataset none, and the four switches re-pinned on 4 Dec, after the paper run (truth books, cancel-time, equal-time, RPI any case), OFF. The fix is OFF in one run and ON in the other.<br>**OFF (control):** 24 signals, 178,543 evaluations. This is identical to the original replay, so the code changes since 41f2783 changed nothing here.<br>**ON:** 37 signals, 185,135 evaluations (paper: 41 and 183,783). 11,244 clock regressions were absorbed.<br>**Time match:** 35 of paper's 41 signals have a replay signal within 1 s (OFF: 23), and 35 of the replay's 37 have a paper signal (OFF: 22 of 24).<br>**Still different:** paper's first signal (0 s); the replay's first is at +48.7 s in both runs. Fills: 4 against 4. The first pair is the same maker fill (Bybit buy 1.0 at 66.81, 2068.2 s), with paper's hedge 1 tick worse. Paper's second pair (0.9 SOL, 2525.6 s) does not occur in the replay; the replay's second pair is at 2280.7 s (1.0 SOL), the same in OFF and ON. | `step9/step9_match.json`, `step9/parity_report_clock_{off,on}.json`, `step9/clock_{off,on}.log` |
| 9b. Fresh 1-hour paper run | **The run:** `batch_backtest parity` on pinned v1_19 with no overrides and dataset none (the fix), 22:25–23:26 UTC 3 Dec on Tokyo, same frozen code. Host load at start was 15.9 on 8 cores (my four realism replays plus seven other sessions' runs). A quiet hour: paper had 3 signals, 5 orders and no fills.<br>**The command's own replay** (pinned v1_19, so truth books, cancel-time and equal-time are ON; fix OFF): 2 signals, 160,487 evaluations against paper's 163,024.<br>**Paper's settings, fix OFF:** 2 signals, 160,487 evaluations. Paper's third signal is missing.<br>**Paper's settings, fix ON:** 3 signals; signals and decision events are **equal on every compared field** (venues, prices, edge), each within 7–32 ms of paper's. 164,294 evaluations (+0.8 %), 6,291 clock regressions absorbed.<br>**Orders, fix ON:** 4 against 5; 3 match. In signal 1, paper repriced its Bybit quote from 69.23 to 69.22 33 ms after placing it, then withdrew it; the replay withdrew the 69.23 quote at +70 ms with no reprice. Not traced. Likely quote-timer timing on paper's wall clock, NOT PROVEN.<br>**No fills** in the hour, so this run does not test fill parity. | `step9/fresh/parity_report.json` (the command's own), `step9/fresh/parity_report_clock_{off,on}.json`, `step9/fresh/fresh_match.json`, `step9/fresh/paper_fresh.log` |

## Cause named (step 3b, 20:57 UTC 4 Dec): `step3b_replay_gate_counts_elig.json`, `step4b_replay_trace_elig.json.gz`

- **The refusals.** All 7,194 cross-venue eligibility refusals in the replay have the reason `future_book_timestamp`: Binance 6,982, Bybit 212.
- **The first divergence.** The event paper signalled on (Bybit, −26 ms) was refused in the replay with `BINANCE:future_book_timestamp`.
- **The mechanism.**
  - The replay reads events in the recorder's arrival order, the same order paper received them.
  - Its clock is the current event's receive time.
  - In 4,353 places a Bybit event arrived after a Binance event with a later receive time (Bybit backlog; `delivery_order_vs_receive_order.json`).
  - At such an event the replay's "now" is earlier than the Binance book's last receive time, so the policy calls that book "from the future" and skips the evaluation.
  - Paper's clock is the wall clock, which is never earlier than any receive time, so paper never refuses there.
- **Verdict: CAUSE NAMED.** The replay's clock can step backwards relative to a book it has already applied; paper's cannot. This is a replay clock-monotonicity defect, not a strategy difference.
- **Fix, BUILT behind a switch (OFF), committed outer c68e4c3:** `session_monotonic_clock`.
  - When ON, the replay session's "now" is the core `SimulationClock` (`sim_clock.py`), advanced to each event's receive time, so it never steps back below a book already applied. The regressions are counted in the manifest (`config_notes.session_monotonic_clock_regressions`).
  - Paper lists the switch as not applied: paper's own clock is already monotonic.
  - Tests first: `tests/test_session_replay.py::SessionMonotonicClock`.
    - OFF, an inverted receive time is refused as future.
    - ON, it is evaluated, with 1 regression counted.
    - ON with no inversion changes no signal, order, fill, position or cash.
- **Step 1's dataset fix:** `PARITY_DATASET` is now `none`, so the parity command's paper config and its replay apply no dataset entry (`tests/test_phase3.py::A2ParityCommand`).

## Verdict after step 9

- **PROVEN: the named cause explains most of the signal gap.** The replay's backward-stepping clock, refusing evaluations as `future_book_timestamp`, accounts for most of it.
  - **Stage E recording:** the matched paper signals rose from 23 to 35 of 41 (within 1 s) with the fix ON. The only change between the two runs is the switch: same code, same settings.
  - **Fresh hour:** with the fix ON, every signal and decision event is equal on the compared fields (3 of 3); with it OFF, one is missing.
- **NOT PROVEN: paper and replay make the same decisions.** Open differences with the fix ON:
  - Stage E: 6 of paper's 41 signals have no replay signal within 1 s, including paper's first (0 s). The replay's first signal is at +48.7 s.
  - Stage E: the evaluation count is now 0.7 % ABOVE paper's (185,135 against 183,783).
  - Stage E fills, 4 against 4: the first maker fill is the same, with paper's hedge 1 tick worse. The second pair differs in time (2525.6 s against 2280.7 s) and quantity (0.9 against 1.0 SOL), and is unchanged by the fix.
  - Fresh hour: one quote reprice that paper made and the replay did not.
  - The fresh hour had no fills, so fill parity is still untested after the fix.
- **Gap found: v1_19's `rpi_flag_any_case: true` has no effect in paper.** Paper's feeder (`paper_live.py`) never sets it, and paper's setup summary does not list it as not applied. A replay with it ON therefore does not match paper on recordings with upper-case RPI prints. Both step 9 comparisons ran it OFF. Not fixed (not part of this order).
- **What the switch covers, and what it does not:**
  - **Covers** only the session's clock (`TradingSession.clock_ns`): its "now" for evaluations, the gate and the timers it fires.
  - **Does not cover** the shared feeder's `on_book`, which still drives `oms.advance_time`, `resync_if_due` and the view books from each event's raw receive time. With the switch ON, those can still step back while the session's "now" does not. In paper, all of them run on one wall clock.
  - This is a known limitation and a **candidate cause (NOT PROVEN)** of two leftovers: the missing 33 ms reprice in the fresh hour, and the timing of stage E's second fill pair. Extending the switch to the feeder would be a second change, to be measured on its own.
  - **Side effect:** with the switch ON, the session's DECISION timestamp record takes `route_decision_ts_ns` from the clock, not from `dispatch_ts`, so it carries no simulated strategy or risk latency. Nothing else reads that value: the latency meter that uses it runs only on live data. The orders still take `dispatch_ts`, with its latency draws.
- **Two numbers, explained:**
  - **Regressions (11,244 on stage E) vs inversions (4,353).** The clock counts every event, book or trade, that arrives with a receive time behind the clock. The 4,353 counts only cross-venue book-event inversions.
  - **Evaluations above paper with the fix ON** (+0.7 % on stage E, +0.8 % in the fresh hour). Likely cause, NOT PROVEN: paper's live-only feed-control gate, which closed for about 183 s on stage E and 61.6 s in the fresh hour. The replay never closes that gate.
- **Not changed:** the switch stays OFF in every profile, and v1_19 stays pinned. Turning it on in a profile is the owner's decision.
